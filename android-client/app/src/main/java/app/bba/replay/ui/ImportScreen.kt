package app.bba.replay.ui

import android.content.Context
import android.net.ConnectivityManager
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.PickVisualMediaRequest
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.Image
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import app.bba.replay.data.*
import app.bba.replay.player.LocalVideoPlayer
import app.bba.replay.player.clockText
import java.util.Locale
import kotlinx.coroutines.*

internal class AnalysisDraft(record: DraftRecord? = null, private val recovery: AccountRecovery? = null) {
    val id: String = record?.id ?: java.util.UUID.randomUUID().toString()
    var local by mutableStateOf<LocalVideo?>(null)
    var upload by mutableStateOf(record?.upload)
    var options by mutableStateOf(record?.options ?: CaptureOptions())
    var touched by mutableStateOf(record != null)
        private set
    var selected by mutableStateOf(record?.selected == true)
        private set
    private var persistedUri = record?.localUri
    var frame: Int? = record?.frame
        private set
    private var previewId = record?.previewId
    private var reference = record?.reference

    fun snapshot() = DraftRecord(id, options, selected, persistedUri, upload, frame, previewId, reference)

    suspend fun restoreLocal(context: Context) {
        if (local == null && selected && upload == null) local = recovery?.restoreLocal(context, snapshot())
    }

    suspend fun selectVideo(video: LocalVideo) = withContext(NonCancellable) {
        val saved = recovery?.saveSelection(DraftRecord(id, options, selected = true), video.uri)
        persistedUri = saved?.localUri
        selected = true
        local = video
        upload = null
        clearPreview(null)
        touched = true
    }

    fun selectOptions(value: CaptureOptions) {
        if (options == value) return
        val updated = snapshot().withOptions(value)
        options = updated.options
        frame = updated.frame
        previewId = updated.previewId
        reference = updated.reference
        save()
    }

    fun clearPreview(target: Int?) {
        frame = target
        previewId = null
        reference = null
    }

    fun requireReselect() {
        local = null
        upload = null
        selected = true
        persistedUri = null
        clearPreview(null)
        save()
    }

    fun acceptPreview(preview: CourtPreview, coordinates: List<Double>): Boolean {
        val updated = snapshot().withPreview(preview, coordinates) ?: return false
        frame = updated.frame
        previewId = updated.previewId
        reference = updated.reference
        save()
        return true
    }

    fun editPoints(coordinates: List<Double>) {
        reference = coordinates.toList()
        save(debounceMs = 150)
    }

    fun save(debounceMs: Long = 0) {
        touched = true
        recovery?.draft?.saveAsync(snapshot(), debounceMs)
    }

    suspend fun persist() {
        touched = true
        recovery?.draft?.save(snapshot())
    }
}

internal const val DEFAULT_UPLOAD_CAP = 2L * 1024 * 1024 * 1024
private const val LARGE_UPLOAD = 50L * 1024 * 1024
internal data class Transfer(val sent: Long, val total: Long)

@Composable
internal fun ImportScreen(
    draft: AnalysisDraft,
    repository: WorkflowRepository,
    files: AccountFiles,
    mock: Boolean,
    host: String?,
    health: Health?,
    back: () -> Unit,
    next: () -> Unit,
    healthStatus: HealthStatus = HealthStatus.CURRENT,
    refreshHealth: () -> Unit = {},
) {
    val context = LocalContext.current
    val scope = rememberCoroutineScope()
    var readJob by remember { mutableStateOf<Job?>(null) }
    var uploadJob by remember { mutableStateOf<Job?>(null) }
    var selecting by remember { mutableStateOf(false) }
    var uploading by remember { mutableStateOf(false) }
    var transfer by remember { mutableStateOf<Transfer?>(null) }
    var error by remember { mutableStateOf<String?>(null) }
    var confirm by remember { mutableStateOf(false) }
    var playing by remember { mutableStateOf(false) }
    var editUploaded by remember { mutableStateOf(false) }
    LaunchedEffect(draft.id) {
        if (draft.selected && draft.local == null && draft.upload == null) {
            selecting = true
            try {
                draft.restoreLocal(context)
                if (draft.local == null) error = "原录像读取权限已失效，请重新选择；已保留素材类型和机位。"
            } finally { selecting = false }
        }
    }
    val picker = rememberLauncherForActivityResult(ActivityResultContracts.PickVisualMedia()) { uri ->
        if (uri != null) {
            readJob?.cancel()
            readJob = scope.launch {
                selecting = true
                playing = false
                error = null
                try {
                    val video = readLocalVideo(context, uri)
                    draft.selectVideo(video)
                } catch (cancelled: CancellationException) {
                    throw cancelled
                } catch (_: Exception) {
                    error = "无法读取所选视频，请重新选择。"
                } finally {
                    selecting = false
                }
            }
        }
    }
    val local = draft.local
    val cap = health?.maxBytes ?: DEFAULT_UPLOAD_CAP

    fun begin() {
        if (uploading || selecting) return
        if (draft.upload != null) {
            next()
            return
        }
        if (!mock && local == null) return
        uploading = true
        error = null
        transfer = null
        playing = false
        uploadJob = scope.launch {
            try {
                var lastUpdate = 0L
                val expected = coroutineContext.job
                val result = if (mock) repository.upload(null) else uploadVideo(
                    context, repository, files, requireNotNull(local), cap,
                ) { sent, total ->
                    val now = android.os.SystemClock.elapsedRealtime()
                    if (sent == 0L || sent == total || now - lastUpdate >= 150) {
                        lastUpdate = now
                        scope.launch { if (expected.isActive) transfer = Transfer(sent, total) }
                    }
                }
                draft.upload = result
                withContext(NonCancellable) { draft.persist() }
                next()
            } catch (cancelled: CancellationException) {
                throw cancelled
            } catch (problem: Exception) {
                error = if (problem is ApiFailure && problem.code == "LOCAL_UPLOAD_CAP") uploadLimitExceeded(health)
                    else failureText(problem) + if (mock) "" else " 如已传完，服务器可能已经收到视频。"
            } finally {
                uploading = false
                transfer = null
            }
        }
    }

    ImportForm(draft, mock, host, health, selecting, uploading, transfer, error, playing,
        back = back, pick = { picker.launch(PickVisualMediaRequest(ActivityResultContracts.PickVisualMedia.VideoOnly)) },
        togglePreview = { playing = !playing },
        cancelUpload = {
            uploadJob?.cancel()
            error = if (mock) "已取消。" else "已停止等待，已发送到服务器的数据可能仍在处理中。"
        },
        continueUpload = {
            when {
                mock || draft.upload != null -> begin()
                local == null -> Unit
                !supportedVideo(local.name) -> error = "请选择 MP4、MOV、MKV 或 AVI 视频。"
                (local.bytes ?: 0L) > cap -> error = uploadLimitExceeded(health)
                else -> confirm = true
            }
        }, healthStatus = healthStatus, refreshHealth = refreshHealth,
        editUploadedOptions = {
            scope.launch {
                try {
                    val pending = files.journal.read()
                    if (pending != null && pending.analysisId == null) error = "请先返回比赛历史处理待确认的提交。"
                    else editUploaded = true
                } catch (cancelled: CancellationException) { throw cancelled }
                catch (problem: Exception) { error = failureText(problem) }
            }
        })

    if (editUploaded) CaptureOptionsDialog(draft.options, { editUploaded = false }) {
        draft.selectOptions(it)
        editUploaded = false
    }

    if (confirm) {
        val metered = context.getSystemService(ConnectivityManager::class.java)?.isActiveNetworkMetered == true
        val large = local?.bytes?.let { it >= LARGE_UPLOAD } ?: true
        AlertDialog(
            onDismissRequest = { confirm = false },
            title = { Text(if (metered && large) "当前网络可能产生较多流量" else "确认上传录像") },
            text = { Text("将所选录像传输至 $host 并等待服务器转码。") },
            confirmButton = { Button({ confirm = false; begin() }) { Text("开始上传") } },
            dismissButton = { TextButton({ confirm = false }) { Text("取消") } },
        )
    }
}

@Composable
internal fun ImportForm(
    draft: AnalysisDraft, mock: Boolean, host: String?, health: Health?,
    selecting: Boolean, uploading: Boolean, transfer: Transfer?, error: String?, playing: Boolean,
    back: () -> Unit, pick: () -> Unit, togglePreview: () -> Unit, cancelUpload: () -> Unit, continueUpload: () -> Unit,
    healthStatus: HealthStatus = HealthStatus.CURRENT, refreshHealth: () -> Unit = {},
    editUploadedOptions: (() -> Unit)? = null,
) {
    val local = draft.local
    FlowPage("新建分析", mock, back) {
        Text(when {
            uploading -> "正在准备分析素材"
            draft.upload != null -> "已上传的录像"
            else -> "选择比赛录像"
        }, style = MaterialTheme.typography.headlineSmall)
        if (mock) Text("模拟分析使用固定演示素材；所选录像仅在本机预览。", color = Muted)
        if (!uploading) BbaOutlinedButton(
            pick, Modifier.fillMaxWidth(), enabled = !selecting,
        ) { Text(if (draft.upload != null) "更换录像" else if (local == null) "从相册选择视频" else "重新选择视频") }
        if (selecting) LinearProgressIndicator(Modifier.fillMaxWidth())
        if (local == null) draft.upload?.let { uploaded ->
            Text(uploaded.name, style = MaterialTheme.typography.titleMedium)
            Text("已上传 · ${clockText(uploaded.durationMs)} · ${uploaded.width} × ${uploaded.height}", color = Muted)
        }
        if (local != null) {
            Card(colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surfaceContainerLow)) {
                Column(Modifier.fillMaxWidth().padding(14.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                    Text(local.name, style = MaterialTheme.typography.titleMedium)
                    val size = local.bytes?.let(::formatBytes) ?: "大小未知"
                    val duration = local.durationMs?.let(::clockText) ?: "时长未知"
                    val dimensions = if (local.width != null && local.height != null) "${local.width} × ${local.height}" else "分辨率未知"
                    Text("$duration · $size · $dimensions", color = Muted, style = MaterialTheme.typography.bodySmall)
                    if (!uploading) {
                        if (playing) LocalVideoPlayer(local.uri)
                        else local.thumbnail?.let { bitmap ->
                            Image(bitmap.asImageBitmap(), "所选视频缩略图", Modifier.fillMaxWidth().height(160.dp),
                                contentScale = ContentScale.Fit)
                        }
                        TextButton(togglePreview) { Text(if (playing) "关闭本机预览" else "预览所选视频") }
                    } else {
                        HorizontalDivider()
                        Text("素材 · ${draft.options.input.label}  /  ${draft.options.view.label}", color = Muted)
                    }
                    if (local.durationMs == null) Text("手机未能读出视频信息，服务器仍可尝试转码支持的格式。", color = Muted)
                }
            }
        }
        if (uploading && local == null) Text("素材 · ${draft.options.input.label} / ${draft.options.view.label}", color = Muted)
        if (!uploading) {
            if (draft.upload == null) CaptureOptionsFields(draft.options, draft::selectOptions)
            else {
                Text("分析参数 · ${draft.options.input.label} / ${draft.options.view.label}")
                editUploadedOptions?.let { BbaOutlinedButton(it, enabled = !selecting) { Text("修改分析参数") } }
                Text("继续时复用已上传的有效录像。", color = Muted)
            }
        }
        if (!mock) {
            Text(if (draft.upload == null) "视频将上传至 $host，用于转码、球场标定和比赛分析。仅上传你有权处理的录像。"
                else "已上传素材将用于球场标定和比赛分析。", color = Muted)
            Text(uploadLimitText(health, healthStatus, draft.upload?.retentionDays), color = Muted)
            if (healthStatus != HealthStatus.CURRENT || health == null) {
                TextButton(refreshHealth, enabled = healthStatus != HealthStatus.FETCHING && !uploading) { Text("刷新服务限制") }
            }
        }
        error?.let { MessageCard(it) }
        if (uploading) {
            val current = transfer
            val progress = current?.takeIf { it.total > 0 && it.sent >= 0 }?.let {
                (it.sent.toDouble() / it.total).coerceIn(0.0, 1.0)
            }
            Card(Modifier.fillMaxWidth(), colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surfaceContainer)) {
                Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(9.dp)) {
                    Text(when {
                        mock -> "正在获取模拟素材"
                        current == null -> "正在读取视频，准备上传"
                        progress == 1.0 -> "已传输，等待服务器转码"
                        else -> "正在上传录像"
                    }, style = MaterialTheme.typography.titleMedium)
                    if (progress != null) {
                        Text(percentage(progress), color = CourtGreen, style = MaterialTheme.typography.headlineMedium)
                        Text("${formatBytes(current.sent)} / ${formatBytes(current.total)}", color = Muted)
                    }
                    if (progress != null && progress < 1) {
                        LinearProgressIndicator({ progress.toFloat() }, Modifier.fillMaxWidth())
                    } else LinearProgressIndicator(Modifier.fillMaxWidth())
                    BbaOutlinedButton(cancelUpload, Modifier.fillMaxWidth()) { Text("取消上传") }
                }
            }
        } else {
            Button(
                continueUpload,
                modifier = Modifier.fillMaxWidth(),
                enabled = !selecting && (mock || local != null || draft.upload != null),
            ) { Text(when {
                draft.upload != null -> "继续球场标定"
                mock -> "使用演示素材进行标定"
                error != null -> "重新尝试上传"
                else -> "上传并准备标定"
            }) }
        }
    }
}

@Composable
private fun CaptureOptionsFields(options: CaptureOptions, change: (CaptureOptions) -> Unit) {
    Text("素材类型", style = MaterialTheme.typography.titleMedium)
    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        InputKind.entries.forEach { kind ->
            FilterChip(options.input == kind, { change(options.copy(input = kind)) }, label = { Text(kind.label) })
        }
    }
    Text("拍摄机位", style = MaterialTheme.typography.titleMedium)
    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        ViewKind.entries.forEach { kind ->
            FilterChip(options.view == kind, { change(options.copy(view = kind)) }, label = { Text(kind.label) })
        }
    }
}

@Composable
internal fun CaptureOptionsDialog(options: CaptureOptions, dismiss: () -> Unit, apply: (CaptureOptions) -> Unit) {
    var selected by remember(options) { mutableStateOf(options) }
    AlertDialog(
        onDismissRequest = dismiss, title = { Text("修改分析参数") },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                Text("复用已上传录像。应用新参数后会重新获取代表帧，并要求重新确认四角。", color = Muted)
                CaptureOptionsFields(selected) { selected = it }
            }
        },
        confirmButton = { Button({ apply(selected) }, enabled = selected != options) { Text("应用参数") } },
        dismissButton = { TextButton(dismiss) { Text("取消") } },
    )
}

internal fun uploadLimitText(health: Health?, status: HealthStatus, uploadRetention: Int? = null): String {
    val details = if (health == null) "暂未获取服务器上传上限。" +
        (uploadRetention?.let { " 本次上传返回保留约 $it 天。" } ?: " 暂未获取服务保留期限。")
    else "上传上限 ${formatBytes(health.maxBytes)}，服务保留约 ${health.retentionDays} 天。"
    val note = when (status) {
        HealthStatus.FETCHING -> if (health == null) "正在获取服务限制。" else "正在刷新，显示上次已知值。"
        HealthStatus.FAILED -> if (health == null) "获取失败，可手动刷新。" else "刷新失败，显示上次已知值。"
        HealthStatus.CURRENT -> ""
    }
    return listOf(details, note).filter(String::isNotBlank).joinToString("\n")
}

private fun uploadLimitExceeded(health: Health?) = if (health == null)
    "视频超过本地保护上限 ${formatBytes(DEFAULT_UPLOAD_CAP)}，服务器上传上限尚未获取。"
    else "视频超过已知服务器上传上限 ${formatBytes(health.maxBytes)}。"

internal fun formatBytes(bytes: Long): String = when {
    bytes < 1024 -> "$bytes B"
    bytes < 1024 * 1024 -> String.format(Locale.ROOT, "%.1f KiB", bytes / 1024.0)
    bytes < 1024L * 1024 * 1024 -> String.format(Locale.ROOT, "%.1f MiB", bytes / (1024.0 * 1024))
    else -> String.format(Locale.ROOT, "%.2f GiB", bytes / (1024.0 * 1024 * 1024))
}
