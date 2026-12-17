package app.bba.replay.ui

import android.app.Activity
import android.content.pm.ActivityInfo
import android.content.res.Configuration
import androidx.activity.compose.BackHandler
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.platform.LocalConfiguration
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewmodel.compose.viewModel
import app.bba.replay.data.ReplayReport
import app.bba.replay.data.ReportRepository
import app.bba.replay.player.*
import java.util.Locale

@OptIn(ExperimentalMaterial3Api::class)
@Composable
internal fun ReportScreen(
    id: String, repository: ReportRepository, mock: Boolean, activity: Activity, back: () -> Unit,
) {
    val model: ReportViewModel = viewModel(key = id) { ReportViewModel(id, repository) }
    val state by model.state.collectAsStateWithLifecycle()
    var tab by rememberSaveable { mutableIntStateOf(0) }
    var fullscreen by rememberSaveable { mutableStateOf(false) }
    var position by rememberSaveable(id) { mutableLongStateOf(0) }
    val report = state.report
    val landscape = LocalConfiguration.current.orientation == Configuration.ORIENTATION_LANDSCAPE

    BackHandler(fullscreen) { fullscreen = false }
    DisposableEffect(activity, fullscreen) {
        val previous = activity.requestedOrientation
        if (fullscreen) activity.requestedOrientation = ActivityInfo.SCREEN_ORIENTATION_SENSOR_LANDSCAPE
        onDispose { if (fullscreen) activity.requestedOrientation = previous }
    }

    Column(Modifier.fillMaxSize().navigationBarsPadding()) {
        if (!fullscreen) {
            TopAppBar(
                title = { Text(if (mock) "示例比赛报告" else "比赛报告", fontWeight = FontWeight.Bold) },
                navigationIcon = {
                    IconButton(back) { Icon(Icons.AutoMirrored.Filled.ArrowBack, "返回比赛") }
                },
                actions = { if (mock) MockLabel(Modifier.padding(end = 16.dp)) },
            )
        }
        if (report == null) {
            Box(Modifier.fillMaxSize().padding(20.dp), contentAlignment = Alignment.Center) {
                if (state.loading) CircularProgressIndicator()
                else MessageCard(state.error ?: "暂无报告", "重试", model::refresh)
            }
        } else {
            val session = rememberReplaySession(report.sourceUrl, repository.mediaClient, position) { position = it }
            val scroll = rememberScrollState()
            LaunchedEffect(tab) { scroll.scrollTo(0) }
            val body: @Composable () -> Unit = {
                Column(Modifier.fillMaxWidth()) {
                    val labels = listOf("数据概览", "回合复盘", "AI 教练")
                    PrimaryTabRow(selectedTabIndex = tab) {
                        labels.forEachIndexed { index, text ->
                            Tab(selected = tab == index, onClick = { tab = index }, text = { Text(text) })
                        }
                    }
                    Column(Modifier.verticalScroll(scroll).padding(16.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
                        state.error?.let { MessageCard(it, "刷新", model::refresh) }
                        when (tab) {
                            0 -> Overview(report) { tab = 2 }
                            1 -> Rallies(report, session)
                            2 -> CoachPanel(state, session, model::ask)
                        }
                    }
                }
            }
            when {
                fullscreen -> Column(Modifier.fillMaxSize().statusBarsPadding()) {
                    if (mock) MockLabel(Modifier.align(Alignment.End).padding(end = 12.dp))
                    ReplayPlayer(session, true) { fullscreen = false }
                }
                landscape -> Row(Modifier.fillMaxSize().padding(horizontal = 12.dp),
                    horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                    Box(Modifier.weight(1f)) { ReplayPlayer(session, false) { fullscreen = true } }
                    Box(Modifier.weight(1f)) { body() }
                }
                else -> {
                    Box(Modifier.padding(horizontal = 12.dp).clip(RoundedCornerShape(16.dp))) {
                        ReplayPlayer(session, false) { fullscreen = true }
                    }
                    body()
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

@Composable
private fun Overview(report: ReplayReport, openCoach: () -> Unit) {
    val first = report.cards.firstOrNull { card ->
        report.evidence.any { it.id in card.evidenceIds && resolveEvidence(it, report.rallies) != null }
    }
    if (first != null) {
        Card(Modifier.fillMaxWidth(), colors = CardDefaults.cardColors(containerColor = CourtGreen)) {
            Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                Text(first.title, style = MaterialTheme.typography.titleLarge, fontWeight = FontWeight.Bold)
                Text(first.detail, color = Muted)
                OutlinedButton(openCoach) { Text("打开 AI 教练") }
            }
        }
    }
    val scope = when (report.scope) {
        "dual_side" -> "双端观测"
        "near_only" -> "仅近端可用"
        "far_only" -> "仅远端可用"
        else -> "无可用球员观测"
    }
    Text(scope, style = MaterialTheme.typography.titleMedium)
    if (report.players.isEmpty()) MessageCard("暂无运动数据")
    report.players.forEach { metric ->
        val values = if (metric.eligibility == "not_eligible") {
            metric.reason ?: "观测不足"
        } else {
            val distance = metric.distance?.let { String.format(Locale.ROOT, "%.1f m", it) } ?: "缺失"
            val speed = metric.averageSpeed?.let { String.format(Locale.ROOT, "%.1f m/s", it) } ?: "缺失"
            "移动距离 $distance    平均速度 $speed"
        }
        MessageCard("${sideName(metric.side)}\n$values")
    }
}

@Composable
private fun Rallies(report: ReplayReport, session: ReplaySession) {
    if (report.rallies.isEmpty()) MessageCard("暂无可用回合")
    report.rallies.sortedBy { it.startMs }.forEachIndexed { index, rally ->
        val end = sourceMs(rally.startMs, rally.durationMs - 1, rally.durationMs)?.plus(1)
        MessageCard(
            "第 ${index + 1} 回合\n${clockText(rally.startMs)} – ${end?.let(::clockText) ?: "缺失"}",
            "定位回合".takeIf { rally.startMs >= 0 && rally.startMs < session.duration && !session.failed },
        ) { session.seekPaused(rally.startMs) }
    }
}

@Composable
private fun CoachPanel(state: ReportState, session: ReplaySession, ask: (String) -> Unit) {
    val report = state.report ?: return
    var activeWindow by rememberSaveable(state.question, state.answer?.text, report.revision) {
        mutableStateOf<String?>(null)
    }
    Text(if (report.scope == "far_only") "复盘远端" else "复盘近端", style = MaterialTheme.typography.titleMedium)
    OutlinedButton({ ask(DROP_QUESTION) }, Modifier.fillMaxWidth(), enabled = !state.loading) {
        Text(DROP_QUESTION)
    }
    OutlinedButton({ ask(TRAINING_QUESTION) }, Modifier.fillMaxWidth(), enabled = !state.loading) {
        Text(TRAINING_QUESTION)
    }
    if (state.asking) LinearProgressIndicator(Modifier.fillMaxWidth())
    state.answerError?.let { error -> MessageCard(error, "重试提问") { state.question?.let(ask) } }
    state.answer?.let { answer ->
        val mediaLength = session.duration.takeIf { it > 0 }
        val windows = answer.evidence.mapNotNull { resolveEvidence(it, report.rallies, mediaLength) }
        MessageCard(answer.text.ifBlank { "暂无教练回答。" } + "\n样本数 ${answer.sampleSize}")
        if (windows.isEmpty()) {
            Text("暂无可回看的证据。", color = Muted)
        }
        windows.forEachIndexed { index, window ->
            val canSeek = mediaLength != null && !session.failed
            Button(
                onClick = {
                    activeWindow = window.id
                    session.playWindow(window)
                },
                modifier = Modifier.fillMaxWidth(),
                enabled = canSeek,
            ) { Text("回看第 ${index + 1} 组") }
            if (activeWindow == window.id) {
                Shots(window, session, canSeek)
            }
        }
        val drill = report.cards.firstOrNull { card ->
            card.drill.isNotBlank() && windows.any { it.id in card.evidenceIds }
        }?.drill
        if (drill != null) MessageCard("训练建议\n$drill")
    }
}

@Composable
private fun Shots(window: ReplayWindow, session: ReplaySession, enabled: Boolean) {
    val activeShot = if (session.position <= window.endMs) {
        window.shots.indexOfLast { session.position >= it.positionMs }
    } else -1
    window.shots.forEachIndexed { index, (shot, time) ->
        val label = when {
            index == 0 -> "第一拍"
            index == 1 -> "第二拍"
            index == 2 -> "第三拍"
            else -> "第 ${index + 1} 拍"
        }
        val source = when (shot.source) {
            "confirmed" -> "已确认"
            "candidate" -> "候选"
            else -> "待核"
        }
        val detail = "${sideName(shot.side)}  ${shot.stroke ?: "球种待核"}  $source  ${shot.level ?: "处境待核"}"
        OutlinedButton(
            onClick = { session.seekPaused(time) },
            modifier = Modifier.fillMaxWidth().testTag("shot-${index + 1}"),
            enabled = enabled,
            colors = ButtonDefaults.outlinedButtonColors(
                containerColor = if (index == activeShot) MaterialTheme.colorScheme.primaryContainer
                    else MaterialTheme.colorScheme.surface,
            ),
        ) {
            Column(Modifier.weight(1f)) {
                Text("$label  ${clockText(time)}", fontWeight = FontWeight.SemiBold)
                Text(detail, style = MaterialTheme.typography.bodySmall)
            }
        }
    }
}

private fun sideName(side: String?): String = when (side) {
    "near" -> "近端"
    "far" -> "远端"
    else -> "端别待核"
}
