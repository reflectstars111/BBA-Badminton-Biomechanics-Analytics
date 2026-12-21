package app.bba.replay.preview

import android.content.res.Configuration
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.graphics.Canvas
import android.graphics.Paint
import android.graphics.Path
import android.net.Uri
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.remember
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.tooling.preview.Preview
import androidx.compose.ui.unit.dp
import app.bba.replay.availableModes
import app.bba.replay.buildDemoEnvironment
import app.bba.replay.data.*
import app.bba.replay.court.courtPoints
import app.bba.replay.player.*
import app.bba.replay.ui.*
import com.android.tools.screenshot.PreviewTest

@Preview(widthDp = 393, heightDp = 852, uiMode = Configuration.UI_MODE_NIGHT_NO, showBackground = true)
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
    LoginScreen(AccountState(phase = AccountPhase.INPUT), RunMode.TEST, "test.example.invalid",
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
fun Page05Calibration() = CalibrationPreview(false)

@Composable
private fun CalibrationPreview(numbersExpanded: Boolean) = PreviewFrame {
    val coords = listOf(.34, .22, .66, .22, .88, .86, .12, .86)
    val preview = remember {
        CourtPreview("preview_upload", "preview_frame", "clipped", "overhead", 45, 1280, 720,
            mediaUrl = "", reference = coords, warnings = listOf("构造代表帧 · 静态球场示意"))
    }
    val bitmap = remember { schematicFrame() }
    CourtForm("演示录像.mp4", CaptureOptions(), 426, null, false, null, "45", preview, bitmap,
        courtPoints(coords), 0, 0, confirmed = false, retrying = false, submitting = false,
        loadingError = null, submitError = null, back = {}, reselect = {}, load = {},
        onFrameInput = {}, onPoints = {}, resetView = {}, editPoint = {}, confirm = {}, submit = {},
        initialNumbersExpanded = numbersExpanded)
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
    fileName = "演示录像.mp4", createdAt = 1_766_052_000L)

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
                    runningTask.copy(id = "preview_partial", fileName = "演示近端录像.mp4", status = "partial", reportReady = true, createdAt = null),
                    runningTask.copy(id = "preview_failed", fileName = "演示失败录像.mp4", status = "failed", createdAt = null),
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
fun Page09RallyReview() = PreviewReport(tab = 1, collapsed = true)

@PreviewTest
@PhonePreview
@Composable
fun Page10Initiative() = PreviewReport(tab = 1, initialPanel = 1, collapsed = true)

@PreviewTest
@PhonePreview
@Composable
fun Page11Coach() = PreviewReport(tab = 2, collapsed = true)

@PreviewTest
@PhonePreview
@Composable
fun Page12SingleSide() = PreviewReport(tab = 0, single = true, collapsed = true)

@PreviewTest
@PhonePreview
@Composable
fun Page13SingleSideSummary() = PreviewReport(tab = 2, single = true, summary = true, collapsed = true)

@PreviewTest
@PhonePreview
@Composable
fun Page14MovementDetails() = PreviewReport(tab = 0, initialItem = 1, collapsed = true)

@PreviewTest
@PhonePreview
@Composable
fun Page15ShotDetails() = PreviewReport(tab = 1, initialItem = 1, collapsed = true)

@PreviewTest
@PhonePreview
@Composable
fun Page16CoachFinding() = PreviewReport(tab = 2, initialItem = 2, collapsed = true,
    initialClip = "近端吊球后的第三拍/demo-kept", coachOffsetDp = 145)

@PreviewTest
@PhonePreview
@Composable
fun Page17SingleSideCharts() = PreviewReport(tab = 0, single = true, summary = true, initialItem = 5, collapsed = true)

@PreviewTest
@PhonePreview
@Composable
fun Page18OnlineCoach() = PreviewReport(tab = 2, online = true)

@PreviewTest
@PhonePreview
@Composable
fun Page19AnsweredThreeShots() = PreviewReport(tab = 2, online = true, answered = true, initialItem = 1, collapsed = true)

@PreviewTest
@PhonePreview
@Composable
fun Page20Heatmap() = HeatmapPreview()

@Composable
private fun HeatmapPreview() = PreviewFrame {
    val context = LocalContext.current
    val chart = remember { sampleReport(false).charts.first { it.demoAsset?.endsWith("heatmap.png") == true } }
    val image = remember(chart) {
        context.assets.open(requireNotNull(chart.demoAsset)).use { requireNotNull(BitmapFactory.decodeStream(it)) }
    }
    Box(Modifier.fillMaxSize().padding(16.dp), contentAlignment = Alignment.Center) {
        ChartViewer(chart, image, null, retry = {}, close = {})
    }
}

@PreviewTest
@Preview(widthDp = 360, heightDp = 800, uiMode = Configuration.UI_MODE_NIGHT_NO, showBackground = true)
@Composable
fun Page21SmallCalibration() = CalibrationPreview(true)

@PreviewTest
@Preview(widthDp = 852, heightDp = 393, uiMode = Configuration.UI_MODE_NIGHT_NO, showBackground = true)
@Composable
fun Page22LandscapeReview() = PreviewReport(tab = 1, initialItem = 1)

@PreviewTest
@PhonePreview
@Composable
fun Page23RallyQuality() = PreviewReport(tab = 1, initialItem = 1, collapsed = true, metadata = true)

@PreviewTest
@Preview(widthDp = 852, heightDp = 393, uiMode = Configuration.UI_MODE_NIGHT_NO, showBackground = true)
@Composable
fun Page24LandscapeHeatmap() = HeatmapPreview()

@PreviewTest
@PhonePreview
@Composable
fun Page25PlaybackDiagnostics() = PreviewFrame {
    Surface(Modifier.fillMaxWidth().padding(16.dp), shape = MaterialTheme.shapes.large,
        color = MaterialTheme.colorScheme.surfaceContainer) {
        Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Text("报告信息", style = MaterialTheme.typography.titleLarge)
            Text("静态预览 · 未播放 · 无实测性能数据", color = Muted)
            PlaybackDiagnosticsPanel(snapshot = {
                PlaybackDiagnosticsSnapshot(null, 0, 0, 0, null, null, null, PlaybackAudio.UNKNOWN, null, false)
            }, initiallyExpanded = true)
            TextButton({}) { Text("关闭") }
        }
    }
}

@Composable
private fun PreviewReport(
    tab: Int, single: Boolean = false, initialPanel: Int = 0, summary: Boolean = false, initialItem: Int = 0,
    collapsed: Boolean = false, online: Boolean = false, answered: Boolean = false,
    initialClip: String? = null, coachOffsetDp: Int = 0, metadata: Boolean = false,
) = PreviewFrame {
    val repository = remember { LocalReportExamples() }
    val report = remember(single, summary, online, answered, metadata) {
        val sample = sampleReport(single)
        when {
            metadata -> sample.copy(
                title = "回合质量 · 构造预览",
                demoNotice = "构造数据 · 未连接线上服务",
                rallies = sample.rallies.map { rally -> rally.copy(quality = RallyQuality(
                    68, "review", "medium", mapOf("near" to 0.91, "far" to 0.68, "shuttle" to 0.83),
                    listOf("构造示例：远端有效观测覆盖率为 68%"), true,
                )) },
                charts = sample.charts + ReportChart("preview_rally_trajectory", null, side = "both",
                    rallyId = sample.rallies.first().id, scope = "rally", metric = "trajectory"),
            )
            summary -> sample.copy(
                id = "preview_single", localDemo = false, cards = emptyList(),
                charts = listOf(ReportChart("chart", "https://test.example.invalid/api/v1/media/chart.png")),
                title = "单端报告 · 构造预览", demoNotice = "预览构造数据 · 单端真实报告字段形状",
            )
            online -> sample.copy(
                id = "preview_dual", localDemo = false,
                sourceUrl = "https://test.example.invalid/api/v1/media/source.mp4",
                analysisVideoUrl = "https://test.example.invalid/api/v1/media/analysis.mp4",
                title = "双端比赛 · 构造预览", demoNotice = "构造数据 · 未连接线上服务",
                cards = if (answered) listOf(sample.cards.first().copy(
                    evidenceIds = listOf("demo-lost"), sampleSize = 1,
                    detail = "构造片段展示第三拍转受压。",
                    drill = sample.cards.first().drill.removePrefix("模拟练习 · "),
                )) else emptyList(),
            )
            else -> sample
        }
    }
    val turns = remember(report, answered) {
        if (answered) listOf(CoachTurn(1L, "near", DROP_QUESTION, waiting = false, answer = CoachAnswer(
            "构造讲解：近端吊球后，远端以网前小球回应，第三拍转为受压。",
            1, listOf(report.evidence.first { it.id == "demo-lost" }), mode = "preview", revision = report.revision,
            engine = "rules", fallbackReason = "invalid_output",
        ))) else emptyList()
    }
    val playback = remember(report) { StaticPlayback(report.analysisVideoUrl != null) }
    ReportPage(ReportState(report = report, loading = false, turns = turns), repository.mediaClient, playback,
        mode = if (report.localDemo) RunMode.OFFLINE_DEMO else RunMode.TEST,
        tab = tab, selectTab = {}, fullscreen = false, toggleFullscreen = {},
        back = {}, ask = { _, _ -> }, retry = {}, switch = {}, refresh = {},
        initialRallyPanel = initialPanel, initialBodyItem = initialItem, initialCollapsed = collapsed,
        initialCoachClip = if (answered) "1/demo-lost" else initialClip,
        initialCoachOffsetPx = with(LocalDensity.current) { coachOffsetDp.dp.roundToPx() }) {
        Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
            Column(horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.spacedBy(6.dp)) {
                Text("视频静态占位", color = Color.White, style = MaterialTheme.typography.titleMedium)
                Text("Compose 预览 · 未播放", color = Color.LightGray, style = MaterialTheme.typography.bodySmall)
            }
        }
    }
}

private class StaticPlayback(override val hasAnalysis: Boolean = false) : ReplayControls {
    override val track = VideoTrack.SOURCE
    override val sourceDuration = 14_200L
    override val sourcePosition = 1600L
    override val position = sourcePosition
    override val duration = sourceDuration
    override val isPlaying = false
    override val hasPlaybackIntent = false
    override val failed = false
    override val speed = 1f
    override val audio = if (hasAnalysis) PlaybackAudio.UNKNOWN else PlaybackAudio.ABSENT
    override fun selectTrack(target: VideoTrack) = Unit
    override fun seekSource(target: Long) = Unit
    override fun playSourceWindow(window: ReplayWindow) = Unit
    override fun canSeekSource(target: Long) = target in 0 until sourceDuration
    override fun pause() = Unit
    override fun seekPaused(target: Long) = Unit
    override fun togglePlayback() = Unit
    override fun changeSpeed(value: Float) = Unit
}
