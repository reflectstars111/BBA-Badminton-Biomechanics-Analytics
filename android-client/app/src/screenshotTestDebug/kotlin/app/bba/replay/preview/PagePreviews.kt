package app.bba.replay.preview

import android.content.res.Configuration
import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.Paint
import android.graphics.Path
import android.net.Uri
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.remember
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.tooling.preview.Preview
import androidx.compose.ui.unit.dp
import app.bba.replay.availableModes
import app.bba.replay.buildDemoEnvironment
import app.bba.replay.data.*
import app.bba.replay.court.courtPoints
import app.bba.replay.player.*
import app.bba.replay.ui.*
import com.android.tools.screenshot.PreviewTest

@Preview(widthDp = 393, heightDp = 852, uiMode = Configuration.UI_MODE_NIGHT_YES, showBackground = true)
annotation class PhonePreview

@Composable
private fun PreviewFrame(content: @Composable () -> Unit) {
    BbaTheme {
        Surface(Modifier.fillMaxSize(), color = MaterialTheme.colorScheme.background, content = content)
    }
}

@PreviewTest
@PhonePreview
@Composable
fun Page01Matches() = PreviewFrame {
    val environment = remember { requireNotNull(buildDemoEnvironment(RunMode.OFFLINE_DEMO)) }
    MainTabScaffold(environment, "matches", {}) { padding ->
        Box(Modifier.padding(padding)) {
            MatchesScreen(true, null, environment.localReportExamples.values.map { it to {} },
                newAnalysis = null, history = {})
        }
    }
}

@PreviewTest
@PhonePreview
@Composable
fun Page02Profile() = PreviewFrame {
    val environment = remember { requireNotNull(buildDemoEnvironment(RunMode.OFFLINE_DEMO)) }
    MainTabScaffold(environment, "profile", {}) { padding ->
        Box(Modifier.padding(padding)) {
            ProfileScreen(environment, null, null, availableModes, {}, null)
        }
    }
}

@PreviewTest
@PhonePreview
@Composable
fun Page03Login() = PreviewFrame {
    LoginScreen(AccountState(busy = false), RunMode.TEST, "test.example.invalid",
        availableModes, {}, { _, _ -> })
}

@PreviewTest
@PhonePreview
@Composable
fun Page04Import() = PreviewFrame {
    val draft = remember {
        AnalysisDraft().apply {
            local = LocalVideo(Uri.parse("content://preview/video"), "演示录像.mp4", 48L * 1024 * 1024,
                14_200L, 1280, 720, null)
        }
    }
    ImportForm(draft, false, "test.example.invalid", null,
        selecting = false, uploading = true, transfer = Transfer(18L * 1024 * 1024, 48L * 1024 * 1024),
        error = null, playing = false, back = {}, pick = {}, togglePreview = {}, cancelUpload = {}, continueUpload = {})
}

@PreviewTest
@PhonePreview
@Composable
fun Page05Calibration() = PreviewFrame {
    val coords = listOf(.34, .22, .66, .22, .88, .86, .12, .86)
    val preview = remember {
        CourtPreview("preview_upload", "preview_frame", "clipped", "overhead", 45, 1280, 720,
            mediaUrl = "", reference = coords, warnings = listOf("构造代表帧 · 静态球场示意"))
    }
    val bitmap = remember { schematicFrame() }
    CourtForm("演示录像.mp4", CaptureOptions(), 426, null, false, null, "45", preview, bitmap,
        courtPoints(coords), 0, 0, confirmed = false, retrying = false, submitting = false,
        loadingError = null, submitError = null, back = {}, reselect = {}, load = {},
        onFrameInput = {}, onPoints = {}, resetView = {}, editPoint = {}, confirm = {}, submit = {})
}

private fun schematicFrame(): Bitmap = Bitmap.createBitmap(1280, 720, Bitmap.Config.ARGB_8888).apply {
    val canvas = Canvas(this)
    canvas.drawColor(0xFF14241D.toInt())
    val paint = Paint(Paint.ANTI_ALIAS_FLAG).apply { color = 0xFF3A785D.toInt() }
    val court = Path().apply {
        moveTo(435f, 158f); lineTo(845f, 158f); lineTo(1126f, 619f); lineTo(154f, 619f); close()
    }
    canvas.drawPath(court, paint)
    paint.color = android.graphics.Color.WHITE
    paint.style = Paint.Style.STROKE
    paint.strokeWidth = 5f
    canvas.drawPath(court, paint)
    canvas.drawLine(640f, 158f, 640f, 619f, paint)
    canvas.drawLine(300f, 389f, 980f, 389f, paint)
    canvas.drawLine(363f, 286f, 907f, 286f, paint)
    canvas.drawLine(219f, 512f, 1061f, 512f, paint)
}

private val runningTask = AnalysisTask("preview_task", "running", "player_tracking", 46.0, 95, null, false,
    fileName = "演示录像.mp4")

@PreviewTest
@PhonePreview
@Composable
fun Page06TaskProgress() = PreviewFrame {
    TaskDetailContent(runningTask.id, runningTask, null, null, null, false, true,
        back = {}, openReport = {}, openImport = {}, recoverCalibration = {}, retry = {}, refresh = {})
}

@PreviewTest
@PhonePreview
@Composable
fun Page07History() = PreviewFrame {
    val environment = remember { requireNotNull(buildDemoEnvironment(RunMode.HTTP_MOCK)) }
    MainTabScaffold(environment, "matches", {}) { padding ->
        Box(Modifier.padding(padding)) {
            val initial = with(LocalDensity.current) { 460.dp.roundToPx() }
            MatchesScreen(false, {}, emptyList(), newAnalysis = {}, scrollState = rememberScrollState(initial), history = {
                TaskHistoryContent(listOf(
                    runningTask,
                    runningTask.copy(id = "preview_completed", fileName = "演示双端录像.mp4", status = "success", reportReady = true),
                    runningTask.copy(id = "preview_partial", fileName = "演示近端录像.mp4", status = "partial", reportReady = true),
                ), null, null, false, false, null, {}, {}, {}, {})
            })
        }
    }
}

@PreviewTest
@PhonePreview
@Composable
fun Page08Overview() = PreviewReport(tab = 0)

@PreviewTest
@PhonePreview
@Composable
fun Page09RallyReview() = PreviewReport(tab = 1)

@PreviewTest
@PhonePreview
@Composable
fun Page10Initiative() = PreviewReport(tab = 1, initialPanel = 1)

@PreviewTest
@PhonePreview
@Composable
fun Page11Coach() = PreviewReport(tab = 2)

@PreviewTest
@PhonePreview
@Composable
fun Page12SingleSide() = PreviewReport(tab = 0, single = true)

@PreviewTest
@PhonePreview
@Composable
fun Page13SingleSideSummary() = PreviewReport(tab = 2, single = true, summary = true)

@PreviewTest
@PhonePreview
@Composable
fun Page14MovementDetails() = PreviewReport(tab = 0, initialItem = 1)

@PreviewTest
@PhonePreview
@Composable
fun Page15ShotDetails() = PreviewReport(tab = 1, initialItem = 1)

@PreviewTest
@PhonePreview
@Composable
fun Page16CoachFinding() = PreviewReport(tab = 2, initialItem = 2)

@PreviewTest
@PhonePreview
@Composable
fun Page17SingleSideCharts() = PreviewReport(tab = 0, single = true, summary = true, initialItem = 5)

@Composable
private fun PreviewReport(
    tab: Int, single: Boolean = false, initialPanel: Int = 0, summary: Boolean = false, initialItem: Int = 0,
) = PreviewFrame {
    val repository = remember { LocalReportExamples() }
    val report = remember(single, summary) {
        val sample = sampleReport(single)
        if (summary) sample.copy(
            id = "preview_single", localDemo = false, cards = emptyList(),
            charts = listOf(ReportChart("chart", "https://test.example.invalid/api/v1/media/chart.png")),
            title = "单端报告 · 构造预览", demoNotice = "预览构造数据 · 单端真实报告字段形状",
        ) else sample
    }
    val playback = remember { StaticPlayback() }
    ReportPage(ReportState(report = report, loading = false), repository.mediaClient, playback,
        mock = !summary, tab = tab, selectTab = {}, fullscreen = false, toggleFullscreen = {},
        back = {}, ask = { _, _ -> }, retry = {}, switch = {}, refresh = {}, initialRallyPanel = initialPanel, initialBodyItem = initialItem) {
        Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
            Column(horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.spacedBy(6.dp)) {
                Text("视频静态占位", style = MaterialTheme.typography.titleMedium)
                Text("Compose 预览 · 未播放", color = Muted, style = MaterialTheme.typography.bodySmall)
            }
        }
    }
}

private class StaticPlayback : ReplayControls {
    override val track = VideoTrack.SOURCE
    override val sourceDuration = 14_200L
    override val sourcePosition = 1600L
    override val hasAnalysis = false
    override val position = sourcePosition
    override val duration = sourceDuration
    override val isPlaying = false
    override val hasPlaybackIntent = false
    override val failed = false
    override val speed = 1f
    override fun selectTrack(target: VideoTrack) = Unit
    override fun seekSource(target: Long) = Unit
    override fun playSourceWindow(window: ReplayWindow) = Unit
    override fun canSeekSource(target: Long) = target in 0 until sourceDuration
    override fun pause() = Unit
    override fun seekPaused(target: Long) = Unit
    override fun togglePlayback() = Unit
    override fun changeSpeed(value: Float) = Unit
}
