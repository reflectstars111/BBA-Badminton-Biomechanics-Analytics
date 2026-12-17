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
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewmodel.compose.viewModel
import app.bba.replay.data.*
import app.bba.replay.player.*

@OptIn(ExperimentalMaterial3Api::class)
@Composable
internal fun ReportScreen(
    id: String, repository: ReportRepository, mock: Boolean, activity: Activity, back: () -> Unit,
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
    val landscape = LocalConfiguration.current.orientation == Configuration.ORIENTATION_LANDSCAPE
    val savedTabs = rememberSaveableStateHolder()

    BackHandler(fullscreen) { fullscreen = false }
    DisposableEffect(activity, fullscreen) {
        val previous = activity.requestedOrientation
        if (fullscreen) activity.requestedOrientation = ActivityInfo.SCREEN_ORIENTATION_SENSOR_LANDSCAPE
        onDispose { if (fullscreen) activity.requestedOrientation = previous }
    }

    Column(Modifier.fillMaxSize().navigationBarsPadding()) {
        if (!fullscreen) {
            TopAppBar(
                title = {
                    Column {
                        Text(report?.title ?: if (mock) "示例比赛报告" else "比赛报告", fontWeight = FontWeight.Bold,
                            maxLines = 1, overflow = androidx.compose.ui.text.style.TextOverflow.Ellipsis)
                        if (report != null) Text("${report.id} · 版本 ${report.revision}",
                            style = MaterialTheme.typography.labelSmall, color = Muted, maxLines = 1)
                    }
                },
                navigationIcon = { IconButton(back) { Icon(Icons.AutoMirrored.Filled.ArrowBack, "返回比赛") } },
                actions = { if (mock) MockLabel(Modifier.padding(end = 12.dp)) },
            )
        }
        if (report == null) {
            Box(Modifier.fillMaxSize().padding(20.dp), contentAlignment = Alignment.Center) {
                if (state.loading) CircularProgressIndicator()
                else MessageCard(state.error ?: "暂无报告", "重试", model::refresh)
            }
        } else {
            val session = rememberReplaySession(report.sourceUrl, report.analysisVideoUrl, repository.mediaClient,
                ReplayBookmark(if (analysisSelected) VideoTrack.ANALYSIS else VideoTrack.SOURCE, sourceMs, analysisMs, speed)) {
                sourceMs = it.sourceMs
                analysisMs = it.analysisMs
                analysisSelected = it.track == VideoTrack.ANALYSIS
                speed = it.speed
            }
            val rallies = remember(report) { report.rallies.sortedBy(Rally::startMs) }
            val timeline = remember(report) { rallies.flatMap(report::timeline).sortedBy(TimedEvent::ms) }
            val previous by remember(timeline, session) {
                derivedStateOf { timeline.lastOrNull { it.ms < session.sourcePosition }?.ms }
            }
            val next by remember(timeline, session) {
                derivedStateOf { timeline.firstOrNull { it.ms > session.sourcePosition }?.ms }
            }
            val finding = remember(report) {
                report.cards.firstNotNullOfOrNull { card ->
                    if (card.eligibility == "not_eligible" ||
                        (card.side != null && card.side !in report.availableSides())
                    ) null else report.evidence.firstNotNullOfOrNull { clip ->
                        if (clip.id in card.evidenceIds && report.canShowEvidence(clip)) resolveEvidence(clip, rallies)?.let { card to it } else null
                    }
                }
            }
            val video: @Composable (Boolean) -> Unit = { full ->
                Column(Modifier.fillMaxWidth()) {
                    if (session.hasAnalysis) {
                        Row(Modifier.padding(horizontal = 8.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                            FilterChip(session.track == VideoTrack.SOURCE, { session.selectTrack(VideoTrack.SOURCE) },
                                label = { Text("原片") })
                            FilterChip(session.track == VideoTrack.ANALYSIS, { session.selectTrack(VideoTrack.ANALYSIS) },
                                label = { Text("分析成片") })
                        }
                    }
                    Box(if (full) Modifier.weight(1f) else Modifier.clip(RoundedCornerShape(14.dp))) {
                        ReplayPlayer(session, full,
                            previous?.takeIf(session::canSeekSource)?.let { at -> { session.seekSource(at) } },
                            next?.takeIf(session::canSeekSource)?.let { at -> { session.seekSource(at) } }) {
                            fullscreen = !fullscreen
                        }
                    }
                }
            }
            val body: @Composable () -> Unit = {
                Column(Modifier.fillMaxSize()) {
                    if (report.demoNotice != null) {
                        Text(report.demoNotice, Modifier.padding(horizontal = 14.dp, vertical = 6.dp),
                            style = MaterialTheme.typography.labelMedium, color = Lime)
                    }
                    if (finding != null) {
                        val (card, replay) = finding
                        TextButton(
                            { session.playSourceWindow(replay) },
                            Modifier.fillMaxWidth().padding(horizontal = 10.dp),
                            enabled = session.canSeekSource(replay.endMs),
                        ) {
                            Column(Modifier.fillMaxWidth()) {
                                Text(card.title, fontWeight = FontWeight.SemiBold)
                                Text("回看重点片段", style = MaterialTheme.typography.labelSmall)
                            }
                        }
                    }
                    PrimaryTabRow(selectedTabIndex = tab) {
                        listOf("数据概览", "回合复盘", "AI 教练").forEachIndexed { index, title ->
                            Tab(selected = tab == index, onClick = { tab = index }, text = { Text(title) })
                        }
                    }
                    if (state.error != null) {
                        TextButton(model::refresh) { Text("${state.error}  重试") }
                    } else if (state.loading) {
                        LinearProgressIndicator(Modifier.fillMaxWidth())
                    }
                    savedTabs.SaveableStateProvider(tab) {
                        when (tab) {
                            0 -> ReportOverview(report, session.sourceDuration, repository.mediaClient)
                            1 -> RallyReview(report, rallies, session)
                            2 -> CoachTab(report, state, session, model::ask, model::retry, model::changeSide, model::refresh)
                        }
                    }
                }
            }
            when {
                fullscreen -> Column(Modifier.fillMaxSize().statusBarsPadding()) {
                    if (mock) MockLabel(Modifier.align(Alignment.End).padding(end = 12.dp))
                    Box(Modifier.weight(1f)) { video(true) }
                }
                landscape -> Row(Modifier.fillMaxSize().padding(horizontal = 12.dp),
                    horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                    Box(Modifier.weight(1f)) { video(false) }
                    Box(Modifier.weight(1f)) { body() }
                }
                else -> {
                    Box(Modifier.padding(horizontal = 12.dp)) { video(false) }
                    Box(Modifier.weight(1f)) { body() }
                }
            }
        }
    }
}

@Composable
internal fun MessageCard(text: String, action: String? = null, onAction: () -> Unit = {}) {
    Card(Modifier.fillMaxWidth()) {
        Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Text(text, color = MaterialTheme.colorScheme.onSurfaceVariant)
            if (action != null) OutlinedButton(onAction) { Text(action) }
        }
    }
}
