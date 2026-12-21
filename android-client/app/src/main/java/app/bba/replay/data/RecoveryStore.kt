package app.bba.replay.data

import android.content.Context
import android.content.Intent
import android.net.Uri
import android.util.AtomicFile
import app.bba.replay.player.VideoTrack
import app.bba.replay.player.ReplayBookmark
import com.squareup.moshi.JsonAdapter
import com.squareup.moshi.JsonDataException
import java.io.File
import java.io.FileNotFoundException
import kotlinx.coroutines.*
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.map

internal fun recoveryOwner(mode: RunMode, service: String, userId: String) = "${mode.name}|$service|$userId"

// Shared by the existing review UI and the per-account bookmark; all values are plain data.
internal data class RallyReviewContext(
    val panel: Int = 0, val rallyId: String? = null, val side: String? = null,
    val turnSide: String? = null, val opener: String? = null, val outcome: TurnOutcome? = null,
) {
    fun withTurnFilters(
        turns: List<TurnEvidence>, side: String? = turnSide,
        opener: String? = this.opener, outcome: TurnOutcome? = this.outcome,
    ): RallyReviewContext = copy(
        turnSide = side,
        opener = opener?.takeIf { it in turns.openerChoices(side) },
        outcome = outcome,
    )

    fun forReport(report: ReplayReport): RallyReviewContext {
        val sides = report.availableSides()
        val opposition = report.canReviewOpposition()
        val validTurnSide = turnSide?.takeIf { opposition && it in sides }
        val context = if (opposition) withTurnFilters(report.turnEvidence(), side = validTurnSide)
            else copy(turnSide = null, opener = null, outcome = null)
        return context.copy(
            panel = if (panel == 1 && opposition) 1 else 0,
            rallyId = rallyId?.takeIf { id -> report.rallies.singleOrNull { it.id == id }?.endMs() != null },
            side = side?.takeIf { it in sides },
        )
    }
}

internal fun TurnEvidence.openerLabel() = opener ?: "待核"

internal fun List<TurnEvidence>.openerChoices(side: String?): List<String> =
    filter { side == null || it.side == side }.map { it.openerLabel() }.distinct().filterNot { it == "全部" }

internal data class ReportResume(
    val taskId: String,
    val revision: Int,
    val track: VideoTrack,
    val sourceMs: Long,
    val analysisMs: Long,
    val tab: Int,
    val side: String? = null,
    val scope: String? = null,
    val rally: RallyReviewContext? = null,
) {
    fun matches(report: ReplayReport) = taskId == report.id && revision == report.revision &&
        (scope == null || scope == report.scope) && report.sourceUrl.isNotBlank()

    fun forReport(report: ReplayReport): ReportResume? = takeIf { matches(report) }?.copy(
        track = track.takeIf { report.analysisVideoUrl?.isNotBlank() == true } ?: VideoTrack.SOURCE,
        sourceMs = sourceMs.coerceAtLeast(0),
        analysisMs = if (report.analysisVideoUrl.isNullOrBlank()) 0 else analysisMs.coerceAtLeast(0),
        tab = tab.coerceIn(0, 2),
        side = side?.takeIf { it in report.availableSides() },
        rally = rally?.forReport(report),
    )
}

internal fun ReplayReport.resumeSnapshot(bookmark: ReplayBookmark, tab: Int, side: String?, rally: RallyReviewContext) =
    ReportResume(id, revision, bookmark.track, bookmark.sourceMs, bookmark.analysisMs, tab,
        side ?: availableSides().firstOrNull(), scope, rally)

internal data class DraftRecord(
    val id: String,
    val options: CaptureOptions,
    val selected: Boolean = false,
    val localUri: String? = null,
    val upload: UploadInfo? = null,
    val frame: Int? = null,
    val previewId: String? = null,
    val reference: List<Double>? = null,
    val transfer: UploadResume? = null,
) {
    private fun matchesUploadAndOptions(preview: CourtPreview) =
        upload?.id == preview.uploadId &&
            (preview.inputKind == null || preview.inputKind == options.input.wire) &&
            (preview.viewKind == null || preview.viewKind == options.view.wire)

    fun pointsFor(preview: CourtPreview): List<Double>? = reference.takeIf {
        matchesUploadAndOptions(preview) && previewId == preview.id && frame == preview.frame
    }

    fun withOptions(value: CaptureOptions) = if (options == value) this
        else copy(options = value, frame = null, previewId = null, reference = null)

    fun withPreview(preview: CourtPreview, coordinates: List<Double>): DraftRecord? =
        takeIf { matchesUploadAndOptions(preview) }?.copy(frame = preview.frame, previewId = preview.id,
            reference = coordinates.toList())

    fun wasSubmitted(entry: TaskSubmission?) = entry?.analysisId != null && entry.draftId == id
}

// The latest value is immediately available after a 401, even while the disk write is queued.
// Disk work is serialized by AccountData, and a discarded account cannot flush a late callback.
internal class RecoverySlot<T : Any>(
    private val access: AccountData,
    private val readDisk: () -> T?,
    private val writeDisk: (T?) -> Unit,
) {
    private class Value<T>(val value: T?)
    private val latest = MutableStateFlow<Value<T>?>(null)
    val changes = latest.map { Unit }
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)

    private fun current(): T? {
        val saved = latest.value
        return if (saved != null) saved.value else readDisk()
    }

    suspend fun read(): T? = withContext(Dispatchers.IO) { access.access { current() } }

    fun saveAsync(value: T?, debounceMs: Long = 0) {
        val update = Value(value)
        latest.value = update
        scope.launch {
            if (debounceMs > 0) delay(debounceMs)
            try {
                access.access { if (latest.value === update) writeDisk(value) }
            } catch (_: CancellationException) {
                // A logout revoked this account before the queued write.
            } catch (_: java.io.IOException) {
                // Keep the in-process value available for the next attempt.
            }
        }
    }

    suspend fun save(value: T?) = withContext(NonCancellable + Dispatchers.IO) {
        access.access { store(value) }
    }

    suspend fun saveComputed(lock: Any, create: () -> T): T = withContext(NonCancellable + Dispatchers.IO) {
        access.access { synchronized(lock) { create().also(::store) } }
    }

    private fun store(value: T?) {
        val previous = latest.value
        val update = Value(value)
        latest.value = update
        try { writeDisk(value) }
        catch (error: Exception) {
            latest.compareAndSet(update, previous)
            throw error
        }
    }

    suspend fun clearIf(matches: (T) -> Boolean): Boolean = withContext(NonCancellable + Dispatchers.IO) {
        access.access {
            if (current()?.let(matches) != true) return@access false
            store(null)
            true
        }
    }
}

private fun <T> readRecord(file: AtomicFile, adapter: JsonAdapter<T>): T? = try {
    adapter.fromJson(file.readFully().decodeToString())
} catch (_: FileNotFoundException) {
    null
} catch (_: JsonDataException) {
    throw java.io.IOException("Cannot read recovery record")
}

private fun <T> writeRecord(file: AtomicFile, adapter: JsonAdapter<T>, value: T?) {
    if (value == null) { file.delete(); return }
    val stream = file.startWrite()
    try {
        stream.write(adapter.toJson(value).encodeToByteArray())
        file.finishWrite(stream)
    } catch (error: Exception) {
        file.failWrite(stream)
        throw error
    }
}

internal class AccountRecovery(context: Context, owner: String, private val access: AccountData) {
    private val directory = context.noBackupFilesDir
    private val resolver = context.contentResolver
    private val reportFile = AtomicFile(File(directory, "report-${localKey(owner)}"))
    private val draftFile = AtomicFile(File(directory, "draft-${localKey(owner)}"))
    private val reportAdapter = moshi.adapter(ReportResume::class.java)
    private val draftAdapter = moshi.adapter(DraftRecord::class.java)
    val report = RecoverySlot(access, { readRecord(reportFile, reportAdapter) }, { writeRecord(reportFile, reportAdapter, it) })
    val draft = RecoverySlot(access, { readRecord(draftFile, draftAdapter) }, ::writeDraft)

    suspend fun saveSelection(record: DraftRecord, uri: Uri): DraftRecord = draft.saveComputed(draftFilesLock) {
        val persisted = if (uri.scheme != "content") null else {
            try { resolver.takePersistableUriPermission(uri, Intent.FLAG_GRANT_READ_URI_PERMISSION) }
            catch (_: RuntimeException) { /* The picker/provider may grant only temporary access. */ }
            uri.toString().takeIf { resolver.persistedUriPermissions.any { it.uri == uri && it.isReadPermission } }
        }
        record.copy(localUri = persisted)
    }

    suspend fun restoreLocal(context: Context, record: DraftRecord): LocalVideo? = withContext(Dispatchers.IO) {
        val uri = record.localUri?.let(Uri::parse) ?: return@withContext null
        if (resolver.persistedUriPermissions.none { it.uri == uri && it.isReadPermission }) return@withContext null
        try {
            readLocalVideo(context, uri)
        } catch (cancelled: CancellationException) {
            throw cancelled
        } catch (_: Exception) {
            null
        }
    }

    private fun writeDraft(value: DraftRecord?) = synchronized(draftFilesLock) {
        val previous = if (value == null) runCatching { readRecord(draftFile, draftAdapter)?.localUri }.getOrNull()
            else readRecord(draftFile, draftAdapter)?.localUri
        try { writeRecord(draftFile, draftAdapter, value) }
        catch (error: Exception) {
            val added = value?.localUri
            if (added != null && added != previous) releaseUnused(added)
            throw error
        }
        if (previous != null && previous != value?.localUri) releaseUnused(previous)
    }

    private fun releaseUnused(value: String) {
        val retained = directory.listFiles().orEmpty().any { file ->
            val baseName = file.name.removeSuffix(".bak")
            baseName.matches(Regex("draft-[0-9a-f]{64}")) &&
                runCatching { readRecord(AtomicFile(File(directory, baseName)), draftAdapter)?.localUri == value }.getOrDefault(true)
        }
        if (!retained) try {
            resolver.releasePersistableUriPermission(Uri.parse(value), Intent.FLAG_GRANT_READ_URI_PERMISSION)
        } catch (_: RuntimeException) { /* Permission already expired or revoked by the provider. */ }
    }

    fun releaseCandidate(uri: Uri) = synchronized(draftFilesLock) { releaseUnused(uri.toString()) }

    fun clear() {
        reportFile.delete()
        writeDraft(null)
    }

    private companion object { val draftFilesLock = Any() }
}
