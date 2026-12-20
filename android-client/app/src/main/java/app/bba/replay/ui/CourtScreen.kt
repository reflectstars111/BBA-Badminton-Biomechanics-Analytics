package app.bba.replay.ui

import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.media.MediaMetadataRetriever
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Modifier
import androidx.compose.ui.Alignment
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.unit.dp
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleEventObserver
import androidx.lifecycle.compose.LocalLifecycleOwner
import app.bba.replay.court.*
import app.bba.replay.data.*
import kotlinx.coroutines.*
import okhttp3.OkHttpClient
import okhttp3.ResponseBody
import retrofit2.Response
import retrofit2.http.GET
import retrofit2.http.Url
import retrofit2.http.Streaming
import okhttp3.HttpUrl.Companion.toHttpUrl
import java.io.IOException
import java.io.File
import java.util.Locale

@Composable
internal fun CourtScreen(
    draft: AnalysisDraft,
    repository: WorkflowRepository,
    coordinator: SubmissionCoordinator,
    mock: Boolean,
    back: () -> Unit,
    recovery: CalibrationRecovery? = null,
    reselect: () -> Unit = back,
    openTask: (String) -> Unit,
) {
    val context = LocalContext.current.applicationContext
    val upload = draft.upload
    val uploadId = recovery?.request?.uploadId ?: upload?.id
    if (uploadId == null) {
        FlowPage("球场标定", mock, back) { MessageCard("请先选择并上传录像。", "返回", back) }
        return
    }
    val options = recovery?.options ?: draft.options
    val scope = rememberCoroutineScope()
    val frameState = if (recovery == null) remember(uploadId, options) { mutableStateOf(draft.frame) }
        else rememberSaveable(uploadId, options) { mutableStateOf<Int?>(null) }
    var frame by frameState
    var inputFrame by rememberSaveable(uploadId, options) { mutableStateOf("") }
    var request by remember { mutableIntStateOf(0) }
    var retrying by remember { mutableStateOf(true) }
    var preview by remember { mutableStateOf<CourtPreview?>(null) }
    var bitmap by remember { mutableStateOf<Bitmap?>(null) }
    var points by remember { mutableStateOf(emptyList<Point>()) }
    var reset by remember { mutableIntStateOf(0) }
    var confirmed by remember { mutableStateOf(false) }
    var editing by remember { mutableStateOf<Int?>(null) }
    var loadingError by remember { mutableStateOf<String?>(null) }
    var expiredUpload by remember { mutableStateOf(false) }
    var submitError by remember { mutableStateOf<String?>(null) }
    var submitting by remember { mutableStateOf(false) }
    var dialog by remember { mutableStateOf(false) }
    val owner = LocalLifecycleOwner.current
    val canSave by rememberUpdatedState(recovery == null && !submitting && draft.touched)
    DisposableEffect(owner, draft) {
        val observer = LifecycleEventObserver { _, event ->
            if (event == Lifecycle.Event.ON_STOP && canSave) draft.save()
        }
        owner.lifecycle.addObserver(observer)
        onDispose { owner.lifecycle.removeObserver(observer) }
    }

    fun load(target: Int?) {
        if (recovery == null && target != draft.frame) {
            draft.clearPreview(target)
            draft.save()
        }
        frame = target
        confirmed = false
        preview = null
        bitmap = null
        points = emptyList()
        loadingError = null
        expiredUpload = false
        submitError = null
        retrying = true
        request += 1
    }

    LaunchedEffect(uploadId, options, request) {
        try {
            val current = repository.preview(uploadId, options, if (mock) null else frame)
            if (current.width <= 0 || current.height <= 0) throw ProtocolFailure()
            val image = if (mock) mockFrame(context.cacheDir, current, upload?.fps ?: 30.0, repository.mediaClient)
                else loadPreviewImage(current, repository.mediaClient)
            preview = current
            bitmap = image
            val savedPoints = if (recovery == null) draft.snapshot().pointsFor(current) else null
            points = if (savedPoints != null) savedPoints.chunked(2).filter { it.size == 2 }
                .map { Point(it[0], it[1]) }.takeIf { it.size <= 4 && it.all(Point::insideContract) }.orEmpty()
            else courtPoints(recovery?.request?.takeIf { it.previewId == current.id }?.reference ?: current.reference)
            inputFrame = current.frame.toString()
            confirmed = false
            if (recovery == null) draft.acceptPreview(current, points.coordinates())
        } catch (cancelled: CancellationException) {
            throw cancelled
        } catch (error: Exception) {
            expiredUpload = error is ApiFailure && error.status in setOf(403, 404, 410)
            loadingError = if (expiredUpload) {
                "原上传已失效或不可访问，请重新选择录像。"
            } else failureText(error)
        } finally {
            retrying = false
        }
    }

    val current = preview
    val ready = !retrying && !submitting && current != null && bitmap != null
    CourtForm(
        upload?.name ?: recovery?.name ?: uploadId, options, upload?.frameCount, recovery, mock,
        frame, inputFrame, current, bitmap, points, request, reset, confirmed, retrying, submitting,
        loadingError, submitError, back, { if (recovery == null) draft.requireReselect(); reselect() }, ::load,
        onFrameInput = { inputFrame = it },
        onPoints = {
            points = it
            if (recovery == null) draft.editPoints(points.coordinates())
            confirmed = false
            submitError = null
        },
        resetView = { reset++ }, editPoint = { editing = it },
        confirm = { confirmed = true }, submit = { dialog = true },
        expiredUpload = expiredUpload,
    )

    val editAt = editing
    if (editAt != null && editAt in points.indices) {
        CoordinateDialog(CORNER_LABELS[editAt], points[editAt], { editing = null }) {
            points = points.toMutableList().apply { this[editAt] = it }
            if (recovery == null) draft.editPoints(points.coordinates())
            confirmed = false
            submitError = null
            editing = null
        }
    }

    if (dialog && current != null && ready && confirmed) {
        AlertDialog(
            onDismissRequest = { dialog = false },
            title = { Text("确认提交分析") },
            text = { Text("将使用当前素材、机位和已确认的四角创建任务。") },
            confirmButton = {
                Button({
                    dialog = false
                    submitting = true
                    submitError = null
                    val body = recovery?.request?.copy(
                        previewId = current.id,
                        reference = points.coordinates(),
                        netTopPoints = recovery.request.netTopPoints.takeIf { recovery.request.previewId == current.id },
                    ) ?: AnalysisRequest(current, options, points.coordinates())
                    scope.launch {
                        try {
                            if (recovery == null) draft.persist()
                            openTask(coordinator.submit(body, restartFrom = recovery?.taskId, draftId = draft.id).id)
                        } catch (cancelled: CancellationException) {
                            throw cancelled
                        } catch (error: Exception) {
                            if (error is ApiFailure && error.code == "PREVIEW_MISMATCH") load(null)
                            submitError = failureText(error)
                        } finally {
                            submitting = false
                        }
                    }
                }) { Text("确认提交") }
            },
            dismissButton = { TextButton({ dialog = false }) { Text("返回检查") } },
        )
    }
}

@Composable
internal fun CourtForm(
    name: String, options: CaptureOptions, uploadFrameCount: Int?, recovery: CalibrationRecovery?, mock: Boolean,
    frame: Int?, inputFrame: String, current: CourtPreview?, image: Bitmap?, points: List<Point>,
    request: Int, reset: Int, confirmed: Boolean, retrying: Boolean, submitting: Boolean,
    loadingError: String?, submitError: String?, back: () -> Unit, reselect: () -> Unit, load: (Int?) -> Unit,
    onFrameInput: (String) -> Unit, onPoints: (List<Point>) -> Unit, resetView: () -> Unit,
    editPoint: (Int) -> Unit, confirm: () -> Unit, submit: () -> Unit,
    initialNumbersExpanded: Boolean = false, expiredUpload: Boolean = false,
) {
    val issue = courtIssue(points)
    val ready = !retrying && !submitting && current != null && image != null
    var numbersExpanded by rememberSaveable(current?.id) { mutableStateOf(initialNumbersExpanded) }
    FlowPage("球场标定", mock, back) {
        Text(name, style = MaterialTheme.typography.titleMedium)
        Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
            Text("${options.input.label} / ${options.view.label}", Modifier.weight(1f), color = Muted,
                style = MaterialTheme.typography.bodySmall)
            current?.let { Text("代表帧 ${it.frame}", color = CourtGreen, style = MaterialTheme.typography.labelLarge) }
        }
        if (recovery != null) {
            MessageCard(recovery.reason ?: "原任务未通过球场标定，请重新确认四角。")
            BbaOutlinedButton(reselect, enabled = !submitting) { Text("更换录像") }
        }
        if (retrying) LinearProgressIndicator(Modifier.fillMaxWidth())
        loadingError?.let {
            if (expiredUpload) MessageCard(it, "重新选择录像", reselect)
            else {
                MessageCard(it, "重试此帧") { load(frame) }
                if (!mock && frame != null) BbaOutlinedButton({ load(null) }) { Text("使用服务器推荐帧") }
            }
        }
        if (current != null && image != null) {
            if (recovery != null && current.id != recovery.request.previewId) {
                Text("已获取新代表帧，请在当前画面重新核对四角。", color = Muted)
            }
            current.captureCheck?.let { Text(it, color = Muted) }
            current.warnings.forEach { Text(it, color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodySmall) }
            if (mock) Text("模拟服务使用固定代表帧，换帧与拍摄质量检查由真实服务提供。", color = Muted)
            if (!mock) {
                val frameCount = uploadFrameCount?.takeIf { it > 0 }
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    OutlinedTextField(
                        inputFrame, { onFrameInput(it.filter(Char::isDigit).take(9)) },
                        Modifier.weight(1f), label = { Text(frameCount?.let { "帧号 0–${it - 1}" } ?: "帧号（从 0 开始）") }, singleLine = true,
                        enabled = !submitting, keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number),
                    )
                    val selected = inputFrame.toIntOrNull()?.takeIf { it >= 0 && (frameCount == null || it < frameCount) }
                    BbaOutlinedButton({ selected?.let(load) },
                        enabled = !submitting && selected != null && selected != current.frame) { Text("使用此帧") }
                }
            }
            BoxWithConstraints(Modifier.fillMaxWidth()) {
                val canvasHeight = (maxWidth * .68f).coerceIn(190.dp, 320.dp)
                key(current.id, request, submitting) {
                    val courtImage = remember(image) { image.asImageBitmap() }
                    CourtEditor(courtImage, current.width, current.height, points, reset, canvasHeight) {
                        if (!submitting) onPoints(it)
                    }
                }
            }
            Text("轻点添角 · 拖动微调 · 双指缩放 · 空白处平移", color = Muted, style = MaterialTheme.typography.bodySmall)
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
                TextButton(resetView, enabled = !submitting, contentPadding = PaddingValues(horizontal = 4.dp)) { Text("重置视图") }
                TextButton({ onPoints(courtPoints(current.reference)) }, enabled = current.reference != null && !submitting,
                    contentPadding = PaddingValues(horizontal = 4.dp)) { Text("恢复推荐") }
                TextButton({ onPoints(emptyList()) }, enabled = !submitting,
                    contentPadding = PaddingValues(horizontal = 4.dp)) { Text("清空重画") }
            }
            if (!mock && frame != null) TextButton({ load(null) }, enabled = !submitting) { Text("使用推荐帧") }
            Text(if (confirmed) "四角已确认" else issue ?: "已标出 ${points.size}/4 个角点，请核对外边线。",
                color = if (issue != null) MaterialTheme.colorScheme.error else CourtGreen,
                style = MaterialTheme.typography.bodySmall)
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                if (confirmed) {
                    BbaOutlinedButton(confirm, Modifier.weight(1f), enabled = false) { Text("四角已确认") }
                    Button(submit, Modifier.weight(1f), enabled = ready && issue == null) { Text("提交分析") }
                } else {
                    Button(confirm, Modifier.weight(1f), enabled = ready && issue == null) { Text("确认四角") }
                    BbaOutlinedButton(submit, Modifier.weight(1f), enabled = false) { Text("提交分析") }
                }
            }
            submitError?.let { MessageCard(it) }
            if (submitting) LinearProgressIndicator(Modifier.fillMaxWidth())
            TextButton({ numbersExpanded = !numbersExpanded }, Modifier.fillMaxWidth()) {
                Text(if (numbersExpanded) "收起角点数值" else "数值微调 · ${points.size} 个角点")
            }
            if (numbersExpanded) {
                Card(colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surfaceContainerLow)) {
                    Column(Modifier.fillMaxWidth().padding(6.dp)) {
                        points.chunked(2).forEachIndexed { row, values ->
                            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(4.dp)) {
                                values.forEachIndexed { column, point ->
                                    val index = row * 2 + column
                                    TextButton({ editPoint(index) }, Modifier.weight(1f), enabled = !submitting,
                                        contentPadding = PaddingValues(horizontal = 4.dp, vertical = 4.dp)) {
                                        Column(horizontalAlignment = Alignment.CenterHorizontally) {
                                            Text("${CORNER_LABELS[index]} · 编辑", style = MaterialTheme.typography.labelMedium)
                                            Text("${decimal(point.x)}, ${decimal(point.y)}", style = MaterialTheme.typography.labelSmall)
                                        }
                                    }
                                }
                                if (values.size == 1) Spacer(Modifier.weight(1f))
                            }
                        }
                        if (points.isEmpty()) Text("请轻点画布依次添加四角。", Modifier.padding(8.dp), color = Muted)
                    }
                }
            }
        }
    }
}

internal data class CalibrationRecovery(
    val taskId: String, val request: AnalysisRequest, val options: CaptureOptions,
    val name: String?, val reason: String?,
)

@Composable
internal fun RecoverCourtScreen(
    id: String, repository: WorkflowRepository, coordinator: SubmissionCoordinator,
    mock: Boolean, back: () -> Unit, reselect: () -> Unit, openTask: (String) -> Unit,
) {
    var recovery by remember(id) { mutableStateOf<CalibrationRecovery?>(null) }
    var error by remember(id) { mutableStateOf<String?>(null) }
    val draft = remember(id) { AnalysisDraft() }
    var attempt by remember { mutableIntStateOf(0) }
    LaunchedEffect(id, attempt) {
        try {
            val task = repository.task(id)
            val request = task.parameters ?: coordinator.latest()?.takeIf { it.analysisId == id }?.request
            val options = task.calibrationRecovery(request)
            if (request != null && options != null) {
                recovery = CalibrationRecovery(id, request, options, task.fileName, task.reason)
            } else error = "原任务没有可恢复的标定参数，请重新选择录像。"
        } catch (cancelled: CancellationException) {
            throw cancelled
        } catch (problem: Exception) {
            error = failureText(problem)
        }
    }
    val current = recovery
    if (current != null) CourtScreen(draft, repository, coordinator, mock, back, current, reselect, openTask)
    else FlowPage("恢复球场标定", mock, back) {
        if (error == null) LinearProgressIndicator(Modifier.fillMaxWidth())
        else {
            MessageCard(requireNotNull(error), "重试") { error = null; attempt++ }
            BbaOutlinedButton(reselect) { Text("重新选择录像") }
        }
    }
}

private val CORNER_LABELS = listOf("左上", "右上", "右下", "左下")
private fun decimal(value: Double) = String.format(Locale.ROOT, "%.4f", value)

@Composable
private fun CoordinateDialog(label: String, point: Point, close: () -> Unit, submit: (Point) -> Unit) {
    var x by remember(point) { mutableStateOf(decimal(point.x)) }
    var y by remember(point) { mutableStateOf(decimal(point.y)) }
    val result = x.toDoubleOrNull()?.let { value -> y.toDoubleOrNull()?.let { Point(value, it) } }
        ?.takeIf(Point::insideContract)
    AlertDialog(
        onDismissRequest = close, title = { Text("编辑${label}角") },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                Text("归一化坐标范围 −2 至 3，允许画外角点。")
                OutlinedTextField(x, { x = it }, label = { Text("横坐标 x") }, singleLine = true,
                    keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Ascii))
                OutlinedTextField(y, { y = it }, label = { Text("纵坐标 y") }, singleLine = true,
                    keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Ascii))
            }
        },
        confirmButton = { Button({ result?.let(submit) }, enabled = result != null) { Text("应用坐标") } },
        dismissButton = { TextButton(close) { Text("取消") } },
    )
}

internal interface PreviewImageApi {
    @Streaming
    @GET suspend fun get(@Url url: String): Response<ResponseBody>
}

private suspend fun download(url: String, client: OkHttpClient): ResponseBody {
    val api = retrofit(url.toHttpUrl().newBuilder().encodedPath("/").build(), client).create(PreviewImageApi::class.java)
    return api.get(url).bodyOrThrow()
}

private suspend fun loadPreviewImage(preview: CourtPreview, client: OkHttpClient): Bitmap =
    download(requireNotNull(preview.imageUrl), client).use { body ->
        withContext(Dispatchers.IO) {
            var sample = 1
            while (maxOf(preview.width, preview.height) / sample > 2048) sample *= 2
            BitmapFactory.decodeStream(body.byteStream(), null, BitmapFactory.Options().apply { inSampleSize = sample })
                ?: throw IOException("Preview could not be decoded")
        }
    }

private suspend fun mockFrame(cache: File, preview: CourtPreview, fps: Double, client: OkHttpClient): Bitmap =
    download(preview.mediaUrl, client).use { body ->
        withContext(Dispatchers.IO) {
            if (fps <= 0 || !fps.isFinite()) throw ProtocolFailure()
            val demo = File.createTempFile("bba-demo-", ".mp4", cache)
            try {
                demo.outputStream().use { body.byteStream().copyTo(it) }
                val retriever = MediaMetadataRetriever()
                try {
                    retriever.setDataSource(demo.absolutePath)
                    retriever.getFrameAtTime((preview.frame * 1_000_000.0 / fps).toLong(), MediaMetadataRetriever.OPTION_CLOSEST)
                        ?: throw IOException("Mock frame unavailable")
                } finally {
                    retriever.release()
                }
            } finally {
                demo.delete()
            }
        }
    }
