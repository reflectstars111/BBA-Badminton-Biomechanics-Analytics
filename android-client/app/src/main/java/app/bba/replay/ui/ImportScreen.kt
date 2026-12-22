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
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleEventObserver
import androidx.lifecycle.compose.LocalLifecycleOwner
import app.bba.replay.data.*
import app.bba.replay.player.LocalVideoPlayer
import app.bba.replay.player.clockText
import java.util.Locale
import kotlinx.coroutines.*

internal class AnalysisDraft(
    record: DraftRecord? = null, private val recovery: AccountRecovery? = null,
    private val draftStore: RecoverySlot<DraftRecord>? = recovery?.draft,
) {
    val id: String = record?.id ?: java.util.UUID.randomUUID().toString()
    var local by mutableStateOf<LocalVideo?>(null)
    var upload by mutableStateOf(record?.upload)
    var options by mutableStateOf(record?.options ?: CaptureOptions())
    var touched by mutableStateOf(record != null)
        private set
    var selected by mutableStateOf(record?.selected == true)
        private set
    private var persistedUri = record?.localUri
    var resume by mutableStateOf(record?.transfer)
        private set
    var reselected by mutableStateOf(false)
        private set
    var frame: Int? = record?.frame
        private set
    private var previewId = record?.previewId
    private var reference = record?.reference

    fun snapshot() = DraftRecord(id, options, selected, persistedUri, upload, frame, previewId, reference, resume)

    suspend fun restoreLocal(context: Context) {
        if (local == null && selected && upload == null) local = recovery?.restoreLocal(context, snapshot())
    }

    suspend fun selectVideo(video: LocalVideo) = withContext(NonCancellable) {
        if (resume != null) {
            local = video
            reselected = true
            return@withContext
        }
        val saved = recovery?.saveSelection(DraftRecord(id, options, selected = true), video.uri)
        persistedUri = saved?.localUri
        selected = true
        local = video
        upload = null
        clearPreview(null)
        touched = true
    }

    suspend fun saveTransfer(value: UploadResume?) {
        draftStore?.save(snapshot().copy(transfer = value))
        resume = value
        touched = true
    }

    suspend fun attachSource(value: UploadResume) {
        if (reselected) {
            val video = requireNotNull(local)
            val saved = recovery?.saveSelection(snapshot().copy(transfer = value, selected = true), video.uri)
            persistedUri = saved?.localUri
            selected = true
            reselected = false
        }
        saveTransfer(value)
    }

    suspend fun finishTransfer(result: UploadInfo) {
        draftStore?.save(snapshot().copy(upload = result, transfer = null))
        upload = result
        resume = null
        reselected = false
        touched = true
    }

    fun sameTransfer(value: UploadResume) = value.transferId != null && resume?.transferId == value.transferId

    fun replacementConflict(value: UploadResume): Boolean = !sameTransfer(value) &&
        (selected || local != null || upload != null || options != CaptureOptions() ||
            frame != null || previewId != null || reference != null || resume != null)

    suspend fun adoptTransfer(value: UploadResume) = withContext(NonCancellable) {
        if (sameTransfer(value)) return@withContext
        // Store the replacement atomically before clearing any usable local state.
        draftStore?.save(DraftRecord(id, options, transfer = value))
        local = null
        persistedUri = null
        selected = false
        upload = null
        reselected = false
        clearPreview(null)
        resume = value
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
        draftStore?.saveAsync(snapshot(), debounceMs)
    }

    suspend fun persist() {
        touched = true
        draftStore?.save(snapshot())
    }
}

private const val LARGE_UPLOAD = 50L * 1024 * 1024
internal fun needsUploadTrafficConfirmation(metered: Boolean, size: Long?) =
    metered && (size == null || size >= LARGE_UPLOAD)

internal data class Transfer(
    val sent: Long, val total: Long, val stage: String = "receiving",
    val confirmedBytes: Long? = null, val sessionSent: Long? = null,
) {
    val fraction get() = if (stage == "receiving" && total > 0 && sent >= 0)
        (sent.toDouble() / total).coerceIn(0.0, 1.0) else null
}

internal enum class UploadStop(val label: String, val notice: String) {
    CHECK("停止核对", "已停止本机核对。已有上传记录保持不变。"),
    QUERY("停止等待", "已停止查询。返回后可查看原上传记录。"),
    PAUSE("暂停上传", "已暂停上传。继续时将查询服务器实际确认的分片。"),
    WAIT("停止等待", "已停止本机等待。服务器仍会继续准备视频，可稍后查询原上传记录。"),
    LEGACY("取消上传", "已取消本机上传或等待。服务器可能已收到部分或全部视频。"),
    MOCK("取消", "已取消。"),
}

internal fun uploadStop(mock: Boolean, resumable: Boolean, current: Transfer?): UploadStop = when {
    mock -> UploadStop.MOCK
    current?.stage == "checking" -> UploadStop.CHECK
    !resumable -> UploadStop.LEGACY
    current?.stage in setOf("queued", "processing", "ready") -> UploadStop.WAIT
    current?.stage == "receiving" -> UploadStop.PAUSE
    else -> UploadStop.QUERY
}

private data class UploadConfirmation(
    val title: String, val message: String, val button: String,
    val answer: CompletableDeferred<Boolean> = CompletableDeferred(),
)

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
    var confirmation by remember { mutableStateOf<UploadConfirmation?>(null) }
    var playing by remember { mutableStateOf(false) }
    var editUploaded by remember { mutableStateOf(false) }
    val resumable = (repository as? RealWorkflowRepository)?.resumable
    var legacyOnly by remember { mutableStateOf(false) }
    var activeResumable by remember { mutableStateOf(false) }
    val policy = uploadPolicy(health, resumable != null && !legacyOnly)
    var expired by remember { mutableStateOf(false) }
    var askDiscard by remember { mutableStateOf(false) }
    var pendingUploads by remember { mutableStateOf<List<VideoTransfer>?>(null) }
    val lifecycle = LocalLifecycleOwner.current.lifecycle
    fun stopUpload() {
        if (!uploading) return
        val notice = if (confirmation != null) null else uploadStop(mock, activeResumable, transfer).notice
        uploadJob?.cancel()
        error = notice
    }
    DisposableEffect(lifecycle) {
        val observer = LifecycleEventObserver { _, event ->
            if (event == Lifecycle.Event.ON_STOP && uploading) stopUpload()
        }
        lifecycle.addObserver(observer)
        onDispose { lifecycle.removeObserver(observer) }
    }
    LaunchedEffect(draft.id) {
        if (draft.resume == null && draft.selected && draft.local == null && draft.upload == null) {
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
    val cap = policy.cap

    fun begin(restartExpired: Boolean = false, adopt: UploadResume? = null, fresh: Boolean = false) {
        if (uploading || selecting || uploadJob?.isActive == true) return
        if (adopt == null && draft.upload != null) {
            next()
            return
        }
        if (!mock && draft.local == null && draft.resume == null && adopt == null) return
        val initial = if (adopt != null && !draft.sameTransfer(adopt)) adopt else draft.resume
        var adopting = adopt != null && !draft.sameTransfer(adopt)
        val previousExpired = expired
        uploading = true
        error = null
        transfer = null
        playing = false
        activeResumable = resumable != null && (policy.resumable || initial != null)
        uploadJob = scope.launch {
            val useResumable = activeResumable
            var restarting = false
            suspend fun ask(title: String, message: String, button: String) {
                val request = UploadConfirmation(title, message, button)
                confirmation = request
                try {
                    if (!request.answer.await()) throw CancellationException("Upload confirmation declined")
                    ensureActive()
                } finally {
                    if (confirmation === request) confirmation = null
                }
            }
            fun metered(size: Long?) = needsUploadTrafficConfirmation(
                context.getSystemService(ConnectivityManager::class.java)?.isActiveNetworkMetered == true, size)
            try {
                if (fresh) {
                    val traffic = metered(draft.local?.bytes)
                    ask(if (traffic) "当前网络可能产生较多流量" else "确认上传录像",
                        "将所选录像传输至 $host 并等待服务器准备视频。", "开始上传")
                }
                var lastUpdate = 0L
                var lastStage = ""
                val expected = coroutineContext.job
                fun update(value: Transfer) {
                    val now = android.os.SystemClock.elapsedRealtime()
                    if (value.stage != lastStage || value.sent == 0L || value.sent == value.total || now - lastUpdate >= 150) {
                        lastUpdate = now
                        lastStage = value.stage
                        scope.launch(Dispatchers.Main.immediate) { if (expected.isActive) transfer = value }
                    }
                }
                val result = if (mock) repository.upload(null) else if (useResumable) {
                    try {
                        requireNotNull(resumable).upload(initial, source = { prior ->
                            val video = withContext(Dispatchers.Main.immediate) {
                                if (draft.local == null && files.resumeFile(prior?.cacheName) == null) draft.restoreLocal(context)
                                draft.local
                            }
                            prepareUploadSource(context, files, video, prior, prior?.size ?: cap, draft.reselected) { record ->
                                withContext(NonCancellable + Dispatchers.Main.immediate) { draft.attachSource(record) }
                            }
                        }, save = { record ->
                            withContext(NonCancellable + Dispatchers.Main.immediate) {
                                if (draft.resume != record) draft.saveTransfer(record)
                            }
                        }, progress = { update(Transfer(it.sent, it.total, it.stage, it.confirmedBytes, it.sessionSent)) },
                            restartExpired = restartExpired && !adopting, authorize = { action ->
                                withContext(Dispatchers.Main.immediate) {
                                    if (action.restartExpired) restarting = true
                                    val replace = adopting && draft.replacementConflict(action.saved)
                                    val traffic = !fresh && action.needsFileData && metered(action.saved.size)
                                    if (replace || traffic || action.restartExpired) {
                                        val message = buildList {
                                            if (replace) add("将替换本机当前分析草稿的录像及标定，保留当前分析参数。服务器原上传记录会保留。")
                                            if (action.restartExpired) add("原上传会话已过期。继续将核对原录像并重新建立上传会话。")
                                            if (traffic) add("当前网络可能计费，需继续发送录像数据（录像大小 ${formatBytes(action.saved.size)}）。")
                                            if (adopting && action.needsFileData) add("需要补传时，请重新选择原录像并通过文件校验。")
                                        }.joinToString("\n")
                                        ask(when {
                                            replace -> "替换当前分析草稿？"
                                            action.restartExpired -> "重新建立上传会话？"
                                            else -> "当前网络可能产生较多流量"
                                        }, message, if (replace) "确认替换并继续" else "继续")
                                    }
                                    if (adopting) {
                                        val oldCache = draft.resume?.cacheName
                                        try { draft.adoptTransfer(action.saved) }
                                        catch (cancelled: CancellationException) { throw cancelled }
                                        catch (_: Exception) { throw UploadProblem("DRAFT_REPLACEMENT_FAILED") }
                                        adopting = false
                                        expired = false
                                        withContext(Dispatchers.IO) { files.removeResumeFile(oldCache) }
                                    }
                                }
                            })
                    } catch (problem: UploadProblem) {
                        if (problem.reason != "UNSUPPORTED_TRANSFER") throw problem
                        // Only a definitive unsupported first POST can select the legacy route.
                        val saved = draft.resume
                        draft.saveTransfer(null)
                        withContext(Dispatchers.IO) { files.removeResumeFile(saved?.cacheName) }
                        legacyOnly = true
                        activeResumable = false
                        val legacy = uploadPolicy(health, false)
                        val video = draft.local
                        if (video == null || (saved?.size ?: video.bytes ?: 0L) > legacy.cap)
                            throw UploadProblem("LOCAL_UPLOAD_CAP")
                        uploadVideo(context, repository, files, video, legacy.cap) { sent, total ->
                            update(Transfer(sent, total))
                        }
                    }
                } else uploadVideo(
                    context, repository, files, requireNotNull(draft.local), cap,
                ) { sent, total ->
                    update(Transfer(sent, total))
                }
                val cache = draft.resume?.cacheName
                withContext(NonCancellable) {
                    draft.finishTransfer(result)
                    withContext(Dispatchers.IO) { files.removeResumeFile(cache) }
                }
                ensureActive()
                expired = false
                next()
            } catch (cancelled: CancellationException) {
                throw cancelled
            } catch (problem: Exception) {
                expired = if (adopting) previousExpired else
                    problem is UploadProblem && problem.reason == "TRANSFER_EXPIRED" ||
                        (restarting && draft.resume?.transferId == initial?.transferId)
                error = if (problem is ApiFailure && problem.code == "LOCAL_UPLOAD_CAP" ||
                    problem is UploadProblem && problem.reason == "LOCAL_UPLOAD_CAP") uploadLimitExceeded(health, uploadPolicy(health, resumable != null && !legacyOnly))
                    else if (activeResumable) uploadFailureText(problem) +
                        if (adopting && (problem as? UploadProblem)?.reason != "DRAFT_REPLACEMENT_FAILED") " 原草稿已保留，可重新查看未完成上传。" else ""
                    else failureText(problem) + if (mock) "" else " 如已传完，服务器可能已经收到视频。"
            } finally {
                uploading = false
                transfer = null
                confirmation = null
            }
        }
    }

    ImportForm(draft, mock, host, health, selecting, uploading, transfer, error, playing,
        back = back, pick = { picker.launch(PickVisualMediaRequest(ActivityResultContracts.PickVisualMedia.VideoOnly)) },
        togglePreview = { playing = !playing },
        cancelUpload = ::stopUpload,
        continueUpload = {
            when {
                mock || draft.upload != null -> begin()
                draft.resume != null -> begin(expired)
                local == null -> Unit
                !supportedVideo(local.name) -> error = "请选择 MP4、MOV、MKV 或 AVI 视频。"
                (local.bytes ?: 0L) > cap -> error = uploadLimitExceeded(health, policy)
                else -> begin(fresh = true)
            }
        }, healthStatus = healthStatus, refreshHealth = refreshHealth,
        policy = policy, expired = expired, activeResumable = activeResumable,
        abandonUpload = if (draft.resume != null) ({ askDiscard = true }) else null,
        findUploads = if (policy.resumable || draft.resume != null) ({
            if (!selecting && !uploading) {
                selecting = true
                scope.launch {
                    error = null
                    try { pendingUploads = requireNotNull(resumable).pending() }
                    catch (cancelled: CancellationException) { throw cancelled }
                    catch (problem: Exception) { error = uploadFailureText(problem) }
                    finally { selecting = false }
                }
            }
        }) else null,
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

    pendingUploads?.let { rows ->
        AlertDialog(onDismissRequest = { pendingUploads = null }, title = { Text("未完成上传") },
            text = {
                Column(Modifier.heightIn(max = 320.dp).verticalScroll(rememberScrollState())) {
                    if (rows.isEmpty()) Text("当前账号没有未完成的上传。")
                    rows.forEach { row ->
                        TextButton({
                            pendingUploads = null
                            begin(adopt = row.resume())
                        }) { Text("${row.name}\n${formatBytes(row.receivedBytes)} / ${formatBytes(row.size)} · ${transferStage(row.state)}") }
                    }
                }
            }, confirmButton = { TextButton({ pendingUploads = null }) { Text("关闭") } })
    }

    if (askDiscard) AlertDialog(onDismissRequest = { askDiscard = false }, title = { Text("放弃本次上传？") },
        text = { Text("可取消的上传会话及本地续传副本将被清理。服务器正在处理的会话会保留。") },
        confirmButton = { Button({
            askDiscard = false
            scope.launch {
                val saved = draft.resume ?: return@launch
                selecting = true
                try {
                    requireNotNull(resumable).discard(saved)
                    draft.saveTransfer(null)
                    withContext(Dispatchers.IO) { files.removeResumeFile(saved.cacheName) }
                    draft.requireReselect()
                    expired = false
                    error = null
                } catch (cancelled: CancellationException) { throw cancelled }
                catch (problem: Exception) { error = uploadFailureText(problem) }
                finally { selecting = false }
            }
        }) { Text("放弃上传") } }, dismissButton = { TextButton({ askDiscard = false }) { Text("继续保留") } })

    if (editUploaded) CaptureOptionsDialog(draft.options, { editUploaded = false }) {
        draft.selectOptions(it)
        editUploaded = false
    }

    confirmation?.let { request ->
        AlertDialog(
            onDismissRequest = { request.answer.complete(false) },
            title = { Text(request.title) },
            text = { Text(request.message) },
            confirmButton = { Button({ request.answer.complete(true) }) { Text(request.button) } },
            dismissButton = { TextButton({ request.answer.complete(false) }) { Text("取消") } },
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
    policy: UploadPolicy = uploadPolicy(health),
    expired: Boolean = false,
    abandonUpload: (() -> Unit)? = null,
    findUploads: (() -> Unit)? = null,
    activeResumable: Boolean = policy.resumable || draft.resume != null,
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
        ) { Text(if (draft.resume != null) "重新选择原录像" else if (draft.upload != null) "更换录像" else if (local == null) "从相册选择视频" else "重新选择视频") }
        if (!uploading) findUploads?.let { TextButton(it, enabled = !selecting) { Text("查看未完成上传") } }
        if (selecting) LinearProgressIndicator(Modifier.fillMaxWidth())
        if (local == null) draft.upload?.let { uploaded ->
            Text(uploaded.name, style = MaterialTheme.typography.titleMedium)
            Text("已上传 · ${clockText(uploaded.durationMs)} · ${uploaded.width} × ${uploaded.height}", color = Muted)
        }
        draft.resume?.let { saved ->
            Text("未完成上传 · ${saved.name} · ${formatBytes(saved.size)}", style = MaterialTheme.typography.titleSmall)
            Text("继续时会核对服务器状态；需要原录像时按提示重新选择。", color = Muted)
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
            Text(if (draft.upload == null) "视频将上传至 $host，用于视频准备、球场标定和比赛分析。仅上传你有权处理的录像。"
                else "已上传素材将用于球场标定和比赛分析。", color = Muted)
            Text(uploadLimitText(health, healthStatus, draft.upload?.retentionDays, policy), color = Muted)
            if (healthStatus != HealthStatus.CURRENT || health == null) {
                TextButton(refreshHealth, enabled = healthStatus != HealthStatus.FETCHING && !uploading) { Text("刷新服务限制") }
            }
        }
        error?.let { MessageCard(it) }
        if (uploading) {
            val current = transfer
            val progress = current?.fraction
            Card(Modifier.fillMaxWidth(), colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surfaceContainer)) {
                Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(9.dp)) {
                    Text(when {
                        mock -> "正在获取模拟素材"
                        current == null -> if (activeResumable && draft.resume != null) "正在查询上传状态" else "正在读取视频，准备上传"
                        current.stage != "receiving" -> transferStage(current.stage)
                        progress == 1.0 -> if (current.confirmedBytes != null) "分片已确认，等待视频准备" else "文件已发送，等待服务器准备视频"
                        else -> "正在上传录像"
                    }, style = MaterialTheme.typography.titleMedium)
                    if (current != null && progress != null) {
                        Text(percentage(progress), color = CourtGreen, style = MaterialTheme.typography.headlineMedium)
                        if (current.confirmedBytes == null) Text("本次发送 ${formatBytes(current.sent)} / ${formatBytes(current.total)}", color = Muted)
                    }
                    if (current != null && current.stage in setOf("checking", "receiving")) {
                        current.confirmedBytes?.let { Text("服务器已确认 ${formatBytes(it)} / ${formatBytes(current.total)}", color = Muted) }
                        current.sessionSent?.takeIf { current.stage == "receiving" }?.let { Text("本次分片发送并获确认 ${formatBytes(it)}", color = Muted) }
                        if (current.stage == "receiving" && progress == null && current.sent >= 0 && current.confirmedBytes == null)
                            Text("本次发送 ${formatBytes(current.sent)} · 总量未知", color = Muted)
                    }
                    if (current?.stage in setOf("queued", "processing", "ready"))
                        Text("分片已传完。视频准备完成后可标定，停止等待不会中止服务器处理。", color = Muted)
                    if (progress != null && progress < 1) {
                        LinearProgressIndicator({ progress.toFloat() }, Modifier.fillMaxWidth())
                    } else LinearProgressIndicator(Modifier.fillMaxWidth())
                    BbaOutlinedButton(cancelUpload, Modifier.fillMaxWidth()) { Text(uploadStop(mock, activeResumable, current).label) }
                }
            }
        } else {
            Button(
                continueUpload,
                modifier = Modifier.fillMaxWidth(),
                enabled = !selecting && (mock || local != null || draft.upload != null || draft.resume != null),
            ) { Text(when {
                draft.upload != null -> "继续球场标定"
                mock -> "使用演示素材进行标定"
                expired -> "重新建立上传会话"
                draft.resume != null -> "继续上传"
                error != null -> "重新尝试上传"
                else -> "上传并准备标定"
            }) }
            abandonUpload?.let { TextButton(it, enabled = !selecting) { Text("放弃本次上传") } }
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

internal fun uploadLimitText(health: Health?, status: HealthStatus, uploadRetention: Int? = null, policy: UploadPolicy = uploadPolicy(health)): String {
    val details = if (health == null) "暂未获取服务器上传上限。" +
        (uploadRetention?.let { " 本次上传返回保留约 $it 天。" } ?: " 暂未获取服务保留期限。")
    else "${if (policy.resumable) "分片上传" else "上传"}上限 ${formatBytes(policy.cap)}，服务保留约 ${health.retentionDays} 天。"
    val note = when (status) {
        HealthStatus.FETCHING -> if (health == null) "正在获取服务限制。" else "正在刷新，显示上次已知值。"
        HealthStatus.FAILED -> if (health == null) "获取失败，可手动刷新。" else "刷新失败，显示上次已知值。"
        HealthStatus.CURRENT -> ""
    }
    return listOf(details, note).filter(String::isNotBlank).joinToString("\n")
}

private fun uploadLimitExceeded(health: Health?, policy: UploadPolicy) = if (health == null)
    "视频超过本地保护上限 ${formatBytes(DEFAULT_UPLOAD_CAP)}，服务器上传上限尚未获取。"
    else "视频超过已知服务器上传上限 ${formatBytes(policy.cap)}。"

private fun transferStage(state: String) = when (state) {
    "checking" -> "正在核对原录像"
    "receiving" -> "正在上传录像"
    "queued" -> "文件已传完，等待服务器处理"
    "processing" -> "文件已传完，正在准备视频"
    "ready" -> "可进行球场标定"
    "failed" -> "处理未完成"
    else -> "等待上传"
}

internal fun formatBytes(bytes: Long): String = when {
    bytes < 1024 -> "$bytes B"
    bytes < 1024 * 1024 -> String.format(Locale.ROOT, "%.1f KiB", bytes / 1024.0)
    bytes < 1024L * 1024 * 1024 -> String.format(Locale.ROOT, "%.1f MiB", bytes / (1024.0 * 1024))
    else -> String.format(Locale.ROOT, "%.2f GiB", bytes / (1024.0 * 1024 * 1024))
}
