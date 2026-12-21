package app.bba.replay.data

import android.content.Context
import android.util.AtomicFile
import java.io.File
import java.io.FileNotFoundException
import java.io.IOException
import java.util.UUID
import kotlinx.coroutines.*
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock

internal data class TaskSubmission(
    val key: String,
    val request: AnalysisRequest,
    val analysisId: String? = null,
    val draftId: String? = null,
    val conflict: Boolean = false,
)

internal interface SubmissionStorage {
    suspend fun read(): TaskSubmission?
    suspend fun save(value: TaskSubmission)
    suspend fun clear()
}

internal class AccountData {
    private var discarded = false

    @Synchronized fun <T> access(block: () -> T): T {
        if (discarded) throw CancellationException("Account data discarded")
        return block()
    }

    @Synchronized fun discard() { discarded = true }
}

internal class AccountFiles(context: Context, owner: String, val access: AccountData = AccountData(), recoveryOwner: String = owner) {
    private val key = localKey(owner)
    val journal = TaskJournal(context, owner, access)
    val recovery = AccountRecovery(context, recoveryOwner, access)
    private val cache = File(context.cacheDir, "account-$key")
    private val resumeCache = File(context.noBackupFilesDir, "transfer-${localKey(recoveryOwner)}")

    fun newResumeFile(retain: String?): File = access.access {
        if (!resumeCache.isDirectory && !resumeCache.mkdirs()) throw IOException("Cannot create upload cache")
        // A killed process may leave an incomplete copy before its fingerprint was stored.
        resumeCache.listFiles().orEmpty().filter { it.name != retain && it.name.startsWith("video-") && it.name.endsWith(".tmp") }
            .forEach { it.delete() }
        File.createTempFile("video-", ".tmp", resumeCache)
    }

    fun resumeFile(name: String?): File? = name?.takeIf { it.matches(Regex("video-[a-zA-Z0-9_-]+\\.tmp")) }
        ?.let { File(resumeCache, it) }?.takeIf { it.isFile }

    fun removeResumeFile(name: String?) { resumeFile(name)?.delete() }

    fun temporaryUpload() = access.access {
        if (!cache.isDirectory && !cache.mkdirs()) throw IOException("Cannot create upload cache")
        File.createTempFile("upload-", ".tmp", cache).let { it to it.outputStream() }
    }

    fun discard() = access.discard()

    fun clear() {
        journal.delete()
        recovery.clear()
        val cacheCleared = !cache.exists() || cache.deleteRecursively()
        val resumeCleared = !resumeCache.exists() || resumeCache.deleteRecursively()
        if (!cacheCleared || !resumeCleared) throw IOException("Cannot clear account cache")
    }
}

internal class TaskJournal(
    context: Context,
    owner: String,
    private val access: AccountData = AccountData(),
) : SubmissionStorage {
    private val file = AtomicFile(File(context.noBackupFilesDir, "analysis-${localKey(owner)}"))
    private val adapter = moshi.adapter(TaskSubmission::class.java)

    override suspend fun read() = withContext(Dispatchers.IO) {
        access.access {
            val bytes = try { file.readFully() } catch (_: FileNotFoundException) { return@access null }
            adapter.fromJson(bytes.decodeToString()) ?: throw IOException("Submission journal is empty")
        }
    }

    override suspend fun save(value: TaskSubmission) = withContext(Dispatchers.IO) {
        access.access {
            val stream = file.startWrite()
            try {
                stream.write(adapter.toJson(value).encodeToByteArray())
                file.finishWrite(stream)
            } catch (error: Exception) {
                file.failWrite(stream)
                throw error
            }
        }
    }

    override suspend fun clear() = withContext(Dispatchers.IO) { access.access { file.delete() } }

    fun delete() = file.delete()
}

internal class PendingSubmission : IOException()

internal class SubmissionCoordinator(
    private val repository: WorkflowRepository,
    private val journal: SubmissionStorage,
    private val submitted: suspend (TaskSubmission) -> Unit = {},
) {
    suspend fun latest(): TaskSubmission? = mutex.withLock { journal.read() }

    suspend fun submit(
        request: AnalysisRequest,
        restartFrom: String? = null,
        draftId: String? = null,
    ): AnalysisTask = mutex.withLock {
        val prior = journal.read()
        val current = when {
            prior == null -> newEntry(request, draftId)
            prior.analysisId == null && prior.conflict -> throw PendingSubmission()
            prior.analysisId == null && prior.request != request -> throw PendingSubmission()
            prior.analysisId == null -> prior
            prior.request != request || restartFrom == prior.analysisId ||
                (draftId != null && draftId != prior.draftId) -> newEntry(request, draftId)
            else -> prior
        }
        finish(current)
    }

    suspend fun resume(): AnalysisTask? = mutex.withLock { journal.read()?.let { finish(it) } }

    suspend fun abandonConflict(key: String): Boolean = mutex.withLock {
        val entry = journal.read()
        if (entry?.key != key || entry.analysisId != null || !entry.conflict) return@withLock false
        journal.clear()
        true
    }

    private suspend fun newEntry(request: AnalysisRequest, draftId: String?) =
        TaskSubmission(UUID.randomUUID().toString(), request, draftId = draftId).also { journal.save(it) }

    private suspend fun finish(entry: TaskSubmission): AnalysisTask {
        entry.analysisId?.let { submitted(entry); return repository.task(it) }
        if (entry.conflict) throw PendingSubmission()
        val task = try {
            repository.create(entry.key, entry.request)
        } catch (error: ApiFailure) {
            // A validated rejection cannot have created a task for this request.
            if (error.status == 422 || error.status == 404) withContext(NonCancellable) { journal.clear() }
            else if (error.status == 409 && error.code == "IDEMPOTENCY_CONFLICT") {
                withContext(NonCancellable) { journal.save(entry.copy(conflict = true)) }
            }
            throw error
        }
        withContext(NonCancellable) {
            val saved = entry.copy(analysisId = task.id)
            journal.save(saved)
            submitted(saved)
        }
        return task
    }

    private companion object { val mutex = Mutex() }
}
