package app.bba.replay.ui

import android.app.Activity
import android.content.pm.ActivityInfo
import android.content.res.Configuration
import androidx.activity.compose.BackHandler
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.saveable.rememberSaveableStateHolder
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.platform.LocalConfiguration
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.platform.LocalFocusManager
import androidx.compose.ui.platform.LocalSoftwareKeyboardController
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewmodel.compose.viewModel
import app.bba.replay.data.*
import app.bba.replay.player.*
import okhttp3.OkHttpClient

@Composable
internal fun ReportScreen(
    id: String, repository: ReportRepository, mode: RunMode, activity: Activity, back: () -> Unit,
) {
    val model: ReportViewModel = viewModel(key = id) { ReportViewModel(id, repository) }
    val state by model.state.collectAsStateWithLifecycle()
    var tab by rememberSaveable { mutableIntStateOf(0) }
    var fullscreen by rememberSaveable { mutableStateOf(false) }
    var sourceMs by rememberSaveable(id) { mutableLongStateOf(0) }
    var analysisMs by rememberSaveable(id) { mutableLongStateOf(0) }
    var analysisSelected by rememberSaveable(id) { mutableStateOf(false) }
    var speed by rememberSaveable(id) { mutableFloatStateOf(1f) }
    val report = state.report
    val session = if (report != null) rememberReplaySession(
        report.sourceUrl, report.analysisVideoUrl, repository.mediaClient,
        ReplayBookmark(if (analysisSelected) VideoTrack.ANALYSIS else VideoTrack.SOURCE, sourceMs, analysisMs, speed),
        localDemo = report.localDemo,
        timeline = report.videoTimeline,
    ) {
        sourceMs = it.sourceMs
        analysisMs = it.analysisMs
        analysisSelected = it.track == VideoTrack.ANALYSIS
        speed = it.speed
    } else null

    BackHandler(fullscreen) { fullscreen = false }
    DisposableEffect(activity, fullscreen) {
        val previous = activity.requestedOrientation
        if (fullscreen) activity.requestedOrientation = ActivityInfo.SCREEN_ORIENTATION_SENSOR_LANDSCAPE
        onDispose { if (fullscreen) activity.requestedOrientation = previous }
    }
    ReportPage(state, repository.mediaClient, session, mode, tab, { tab = it },
        fullscreen, { fullscreen = !fullscreen }, back,
        model::ask, model::retry, model::changeSide, model::refresh) {
        if (session != null) ReplayVideoSurface(session)
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
internal fun ReportPage(
    state: ReportState,
    mediaClient: OkHttpClient,
    playback: ReplayControls?,
    mode: RunMode,
    tab: Int,
    selectTab: (Int) -> Unit,
    fullscreen: Boolean,
    toggleFullscreen: () -> Unit,
    back: () -> Unit,
    ask: (String, String) -> Unit,
    retry: (CoachTurn) -> Unit,
    switch: () -> Unit,
    refresh: () -> Unit,
    initialRallyPanel: Int = 0,
    initialBodyItem: Int = 0,
    initialCollapsed: Boolean = false,
    initialCoachClip: String? = null,
    initialCoachOffsetPx: Int = 0,
    videoSurface: @Composable () -> Unit,
) {
    val report = state.report
    val landscape = LocalConfiguration.current.orientation == Configuration.ORIENTATION_LANDSCAPE
    val keyboardVisible = WindowInsets.ime.getBottom(LocalDensity.current) > 0
    val focus = LocalFocusManager.current
    val keyboard = LocalSoftwareKeyboardController.current
    var collapsed by rememberSaveable(report?.id) { mutableStateOf(initialCollapsed) }
    var info by rememberSaveable(report?.id) { mutableStateOf(false) }
    val savedTabs = rememberSaveableStateHolder()
    val modeText = when (mode) {
        RunMode.OFFLINE_DEMO -> "演示数据 · 构造统计与讲解"
        RunMode.HTTP_MOCK -> "HTTP Mock · 模拟数据"
        else -> mode.label + if (report?.demoNotice != null) " · 构造预览" else ""
    }

    Column(Modifier.fillMaxSize().navigationBarsPadding().imePadding()) {
        if (!fullscreen) {
            TopAppBar(
                title = {
                    Column {
                        Text(report?.title ?: if (mode.isReal) "比赛报告" else "示例比赛报告",
                            style = MaterialTheme.typography.titleMedium, fontWeight = FontWeight.SemiBold,
                            maxLines = 1, overflow = TextOverflow.Ellipsis)
                        Text(modeText, style = MaterialTheme.typography.labelSmall, color = if (mode.isReal) Muted else Lime,
                            maxLines = 1, overflow = TextOverflow.Ellipsis)
                    }
                },
                navigationIcon = { IconButton(back) { Icon(Icons.AutoMirrored.Filled.ArrowBack, "返回比赛") } },
                actions = { if (report != null) TextButton({ info = true }) { Text("报告信息") } },
            )
        }
        if (report == null || playback == null) {
            Box(Modifier.fillMaxSize().padding(20.dp), contentAlignment = Alignment.Center) {
                if (state.loading) CircularProgressIndicator()
                else MessageCard(state.error ?: "暂无报告", "重试", refresh)
            }
        } else {
            val reveal by rememberUpdatedState<() -> Unit>({
                collapsed = false
                focus.clearFocus()
                keyboard?.hide()
            })
            val session = remember(playback, report.id) {
                object : ReplayControls by playback {
                    override fun seekSource(target: Long) {
                        if (playback.canSeekSource(target)) {
                            reveal()
                            playback.seekSource(target)
                        }
                    }

                    override fun playSourceWindow(window: ReplayWindow) {
                        if (playback.canSeekSource(window.endMs)) {
                            reveal()
                            playback.playSourceWindow(window)
                        }
                    }
                }
            }
            LaunchedEffect(keyboardVisible, playback) {
                if (keyboardVisible && playback.hasPlaybackIntent) playback.pause()
            }
            val rallies = remember(report) { report.rallies.sortedBy(Rally::startMs) }
            val timeline = remember(report) { rallies.flatMap(report::timeline).sortedBy(TimedEvent::ms) }
            val previous by remember(timeline, session) {
                derivedStateOf { timeline.lastOrNull { it.ms < session.sourcePosition }?.ms }
            }
            val next by remember(timeline, session) {
                derivedStateOf { timeline.firstOrNull { it.ms > session.sourcePosition }?.ms }
            }
            val finding = remember(report, session.sourceDuration) {
                report.visibleFindings().firstNotNullOfOrNull { card ->
                    if (card.title.isBlank()) null else report.findingEvidence(card).firstNotNullOfOrNull { clip ->
                        resolveEvidence(clip, rallies, session.sourceDuration)?.let { card to it }
                    }
                }
            }
            val video: @Composable (Boolean, Boolean) -> Unit = { full, bounded ->
                Column(Modifier.fillMaxWidth().then(if (bounded) Modifier.fillMaxHeight() else Modifier)) {
                    if (session.hasAnalysis) {
                        val mapping = report.videoTimeline
                        val linked by remember(mapping, session) {
                            derivedStateOf { mapping.mapTime(session.track == VideoTrack.SOURCE, session.position).mapped }
                        }
                        Row(Modifier.padding(horizontal = 8.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                            FilterChip(session.track == VideoTrack.SOURCE, { session.selectTrack(VideoTrack.SOURCE) },
                                label = { Text("原片") })
                            FilterChip(session.track == VideoTrack.ANALYSIS, { session.selectTrack(VideoTrack.ANALYSIS) },
                                label = { Text("分析成片") })
                            if (mapping?.status == "verified") {
                                TextButton({
                                    session.selectTrackIndependently(if (session.track == VideoTrack.SOURCE)
                                        VideoTrack.ANALYSIS else VideoTrack.SOURCE)
                                }, contentPadding = PaddingValues(horizontal = 4.dp)) { Text("独立切换") }
                            }
                        }
                        val mappingText = when {
                            linked -> "已验证联动 · 切换定位对应画面"
                            mapping?.status == "verified" -> "${mapping.reason ?: "此时间点没有对应画面"} · 保留当前位置"
                            else -> "${mapping?.reason ?: "未提供已验证的时间映射"} · 各轨独立播放"
                        }
                        Text(mappingText, Modifier.padding(horizontal = 12.dp, vertical = 2.dp),
                            style = MaterialTheme.typography.labelSmall, color = Muted)
                    } else if (report.videoTimeline != null) {
                        Text(report.videoTimeline.reason ?: "当前没有可用分析成片", Modifier.padding(horizontal = 12.dp),
                            color = Muted, style = MaterialTheme.typography.labelSmall)
                    }
                    Box(if (bounded) Modifier.weight(1f) else Modifier.clip(RoundedCornerShape(12.dp))) {
                        ReplayPlayer(session, full,
                            previous?.takeIf(session::canSeekSource)?.let { at -> { session.seekSource(at) } },
                            next?.takeIf(session::canSeekSource)?.let { at -> { session.seekSource(at) } },
                            surface = videoSurface, fitAvailableHeight = bounded,
                            onCollapse = if (full || landscape) null else {
                                { playback.pause(); collapsed = true }
                            },
                            onFullscreen = toggleFullscreen)
                    }
                }
            }
            val body: @Composable () -> Unit = {
                Column(Modifier.fillMaxSize()) {
                    if (finding != null && !keyboardVisible) {
                        val (card, replay) = finding
                        TextButton(
                            { session.playSourceWindow(replay) },
                            Modifier.fillMaxWidth().padding(horizontal = 8.dp),
                            enabled = session.canSeekSource(replay.endMs),
                            contentPadding = PaddingValues(horizontal = 8.dp, vertical = 4.dp),
                        ) {
                            Text("回看 · ${card.title}" + (card.sampleSize?.let { "（样本 $it）" }.orEmpty()),
                                Modifier.weight(1f), maxLines = 2, overflow = TextOverflow.Ellipsis,
                                style = MaterialTheme.typography.labelLarge)
                        }
                    }
                    PrimaryTabRow(selectedTabIndex = tab) {
                        listOf("数据概览", "回合复盘", if (report.usesSingleSideSummary()) "数据摘要" else "AI 教练")
                            .forEachIndexed { index, title ->
                                Tab(selected = tab == index, onClick = { selectTab(index) }, text = { Text(title) })
                            }
                    }
                    if (state.error != null) {
                        TextButton(refresh) { Text("${state.error}  重试") }
                    } else if (state.loading) {
                        LinearProgressIndicator(Modifier.fillMaxWidth())
                    }
                    Box(Modifier.weight(1f)) {
                        savedTabs.SaveableStateProvider("${report.id}/${report.revision}/${report.scope}/$tab") {
                            when (tab) {
                                0 -> ReportOverview(report, session.sourceDuration, mediaClient, initialBodyItem)
                                1 -> RallyReview(report, rallies, session, mediaClient, initialRallyPanel, initialBodyItem)
                                2 -> CoachTab(report, state, session, ask, retry, switch, refresh, initialBodyItem,
                                    initialCoachClip, initialCoachOffsetPx)
                            }
                        }
                    }
                }
            }
            when {
                fullscreen -> Column(Modifier.fillMaxSize().statusBarsPadding()) {
                    if (!mode.isReal) MockLabel(Modifier.align(Alignment.End).padding(end = 12.dp),
                        if (report.localDemo) "演示数据" else "模拟数据")
                    Box(Modifier.weight(1f)) { video(true, true) }
                }
                landscape && !keyboardVisible -> Row(Modifier.fillMaxSize().padding(horizontal = 12.dp),
                    horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                    Box(Modifier.weight(1f).fillMaxHeight()) { video(false, true) }
                    Box(Modifier.weight(1f)) { body() }
                }
                else -> {
                    Box(Modifier.padding(horizontal = 12.dp)) {
                        if (collapsed || keyboardVisible) CompactReplayPlayer(session, reveal)
                        else video(false, false)
                    }
                    Box(Modifier.weight(1f)) { body() }
                }
            }
        }
    }

    if (info && report != null) {
        AlertDialog(
            onDismissRequest = { info = false },
            title = { Text("报告信息") },
            text = {
                Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    Text(mode.label, color = Lime)
                    Text("报告 ID  ${report.id}")
                    Text("版本 ${report.revision} · ${scopeLabel(report.scope)}")
                    report.demoNotice?.let { Text(it, color = Muted) }
                }
            },
            confirmButton = { TextButton({ info = false }) { Text("关闭") } },
        )
    }
}

@Composable
internal fun MessageCard(text: String, action: String? = null, onAction: () -> Unit = {}) {
    Card(Modifier.fillMaxWidth(), colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surfaceContainer)) {
        Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Text(text, color = MaterialTheme.colorScheme.onSurfaceVariant)
            if (action != null) OutlinedButton(onAction) { Text(action) }
        }
    }
}
