package app.bba.replay.ui

import androidx.compose.foundation.ExperimentalFoundationApi
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.relocation.BringIntoViewRequester
import androidx.compose.foundation.relocation.bringIntoViewRequester
import androidx.compose.foundation.rememberScrollState
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.focus.onFocusChanged
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import app.bba.replay.data.*
import app.bba.replay.player.ReplayControls
import app.bba.replay.player.resolveEvidence
import kotlinx.coroutines.launch

private val quickQuestions = listOf(
    DROP_QUESTION, TRAINING_QUESTION, "这场比赛的打法倾向是什么？", "这一端有哪些优缺点？",
    "对手策略主要是什么？", TURN_QUESTION, "这一端可以如何改进？",
)

@OptIn(ExperimentalFoundationApi::class)
@Composable
internal fun CoachTab(
    report: ReplayReport, state: ReportState, session: ReplayControls,
    ask: (String, String) -> Unit, retry: (CoachTurn) -> Unit, switch: () -> Unit, refresh: () -> Unit,
    initialItem: Int = 0, initialOpenClip: String? = null, initialScrollOffsetPx: Int = 0,
    initialSide: String? = null, onSideSelected: (String?) -> Unit = {},
) {
    val sides = report.availableSides()
    var side by rememberSaveable(report.revision) { mutableStateOf(initialSide?.takeIf { it in sides } ?: sides.firstOrNull().orEmpty()) }
    val selected = side.takeIf { it in sides }
    LaunchedEffect(selected) { onSideSelected(selected) }
    var question by rememberSaveable { mutableStateOf("") }
    var more by rememberSaveable { mutableStateOf(false) }
    var openClip by rememberSaveable { mutableStateOf(initialOpenClip) }
    val list = rememberLazyListState(initialFirstVisibleItemIndex = initialItem, initialFirstVisibleItemScrollOffset = initialScrollOffsetPx)
    val scope = rememberCoroutineScope()
    val singleSummary = report.usesSingleSideSummary()
    val ready = !report.localDemo && !singleSummary && !state.loading && state.turns.none(CoachTurn::waiting) && selected != null
    val opposition = remember(report) { report.hasOppositionData() }
    val questions = when {
        report.canReviewOpposition() -> quickQuestions
        opposition -> quickQuestions.filter { it != DROP_QUESTION && it != TURN_QUESTION }
        else -> listOf("这一端有哪些可用数据？", "这一端可以如何改进？")
    }
    val lastTurn = state.turns.lastOrNull()?.id
    var seenTurn by rememberSaveable { mutableStateOf(lastTurn) }
    LaunchedEffect(lastTurn) {
        if (!singleSummary && lastTurn != null && lastTurn != seenTurn) list.animateScrollToItem(state.turns.size)
        seenTurn = lastTurn
    }
    val suggestions = remember(report, selected) { report.visibleFindings().filter { it.side == selected || it.side == null } }

    LazyColumn(modifier = Modifier.testTag("coach-list"), state = list, contentPadding = PaddingValues(12.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
        item("ask") {
            SectionTitle(if (singleSummary) "本场数据摘要" else if (report.localDemo) "预置讲解" else "本场 AI 教练")
            if (selected == null) {
                Text("本场缺少可供教练复盘的场地端。", color = Muted)
            } else {
                if (sides.size > 1) {
                    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        sides.forEach { value ->
                            FilterChip(side == value, {
                                if (side != value) {
                                    side = value
                                    onSideSelected(value)
                                    switch()
                                }
                            }, label = { Text("复盘${sideLabel(value)}") })
                        }
                    }
                } else {
                    Text("复盘${sideLabel(selected)}", color = CourtGreen, style = MaterialTheme.typography.labelLarge)
                }
                if (singleSummary) {
                    Text("单端观测 · 摘要来自报告字段。当前服务未提供有效单端教练问答。", color = Muted,
                        style = MaterialTheme.typography.bodySmall)
                    val summary = report.singleSideSummary(selected)
                    if (summary.isEmpty()) Text("当前端暂无可汇总的运动或击球指标。", color = Muted)
                    else Card(Modifier.fillMaxWidth().padding(top = 8.dp),
                        colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surfaceContainerLow)) {
                        Column(Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                            if (summary.any { it.endsWith(" · 可用") }) Text("已有可用运动观测", color = CourtGreen,
                                style = MaterialTheme.typography.labelMedium)
                            summary.forEach { value -> Text(value.removeSuffix(" · 可用")) }
                        }
                    }
                    report.players.filter { (it.side == selected || it.side !in sides) && !it.reason.isNullOrBlank() }.forEach {
                        val status = if (it.side in sides) eligibilityLabel(it.eligibility) else "不可分析"
                        Text("${sideLabel(it.side)} · $status · ${it.reason}", color = Muted, style = MaterialTheme.typography.bodySmall)
                    }
                    if (suggestions.isEmpty()) Text("暂无可关联的练习，可回看已有拍次。", color = Muted, style = MaterialTheme.typography.bodySmall)
                } else if (!report.localDemo) {
                    Text("发送给当前比赛的教练服务。", color = Muted, style = MaterialTheme.typography.bodySmall)
                    val requester = remember { BringIntoViewRequester() }
                    var focused by remember { mutableStateOf(false) }
                    val keyboardVisible = WindowInsets.ime.getBottom(LocalDensity.current) > 0
                    LaunchedEffect(focused, keyboardVisible) {
                        if (focused && keyboardVisible) requester.bringIntoView()
                    }
                    Row(Modifier.fillMaxWidth().bringIntoViewRequester(requester), verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        OutlinedTextField(question, { question = it },
                            Modifier.weight(1f).onFocusChanged { focused = it.isFocused },
                            label = { Text("输入复盘问题") }, maxLines = 3,
                            supportingText = { Text("${question.trim().codePointCount(0, question.trim().length)} / 500") })
                        Button({ ask(selected, question); question = "" },
                            enabled = ready && validQuestion(question.trim())) { Text("发送") }
                    }
                    Text("快捷提问", style = MaterialTheme.typography.labelMedium, color = Muted)
                    if (more) {
                        questions.forEach { query ->
                            BbaOutlinedButton({ ask(selected, query) }, Modifier.fillMaxWidth(), enabled = ready) { Text(query) }
                        }
                    } else {
                        Row(Modifier.horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                            questions.take(2).forEach { query ->
                                BbaOutlinedButton({ ask(selected, query) }, enabled = ready,
                                    contentPadding = PaddingValues(horizontal = 8.dp)) { Text(query) }
                            }
                        }
                    }
                    if (questions.size > 2) TextButton({ more = !more }) { Text(if (more) "收起快捷问题" else "更多快捷问题") }
                }
            }
        }
        items(if (singleSummary) emptyList() else state.turns, key = CoachTurn::id) { turn ->
            Card(Modifier.fillMaxWidth().testTag("coach-turn-${turn.id}"),
                colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surfaceContainerLow)) {
                Column(Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    Text("${sideLabel(turn.side)} · 你的问题", color = CourtGreen, style = MaterialTheme.typography.labelMedium)
                    Text(turn.question, fontWeight = FontWeight.SemiBold)
                    if (turn.waiting) {
                        LinearProgressIndicator(Modifier.fillMaxWidth())
                        Text("正在查询本场数据")
                    }
                    turn.error?.let { issue ->
                        Text(issue, color = MaterialTheme.colorScheme.error)
                        Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                            BbaOutlinedButton({ retry(turn) }, enabled = ready && turn.side == selected) { Text("重试提问") }
                            if (issue.contains("报告已更新")) TextButton(refresh) { Text("刷新报告") }
                        }
                    }
                    turn.answer?.let { answer ->
                        Text("${sideLabel(turn.side)} · ${coachEngineLabel(answer.engine)} · 样本数 ${answer.sampleSize}",
                            color = Muted, style = MaterialTheme.typography.labelMedium)
                        if (answer.engine == "llm" && !answer.model.isNullOrBlank()) {
                            Text("模型 · ${answer.model}", color = Muted, style = MaterialTheme.typography.labelSmall)
                        }
                        coachFallbackLabel(answer.fallbackReason)?.let {
                            Text(it, color = Muted, style = MaterialTheme.typography.bodySmall)
                        }
                        val content = remember(answer.text) { coachText(answer.text) }
                        val windows = coachReplayWindows(report, answer, session.sourceDuration)
                        val playable = windows.count { session.canSeekSource(it.second.endMs) }
                        CoachAnswerText(content, coachReplayGuidance(playable, windows.size, answer.evidence.size))
                        val matchingDrills = windows.associate { (clip, _) ->
                            clip.id to report.visibleFindings().filter { card ->
                                report.findingEvidence(card).any { it == clip } && card.drill.isNotBlank()
                            }
                        }
                        if (windows.isNotEmpty() && matchingDrills.values.any { it.isEmpty() } &&
                            listOf("建议练习", "训练建议", "建议训练").any { it in content.body }) {
                            Text("上方建议适用于本次回答，未单独绑定到每组片段。", color = Muted,
                                style = MaterialTheme.typography.bodySmall)
                        }
                        if (windows.isNotEmpty() && windows.size < answer.evidence.size) Text(
                            "另有 ${answer.evidence.size - windows.size} 组证据缺少可定位时间或不在当前分析范围。", color = Muted)
                        windows.forEachIndexed { index, (clip, window) ->
                            HorizontalDivider()
                            if (opposition) OpponentReply(report, clip)
                            val key = "${turn.id}/${window.id}"
                            EvidenceCard(window, index, session, openClip == key, { openClip = if (openClip == key) null else key },
                                tactical = report.copy(evidence = listOf(clip)).turnEvidence().isNotEmpty(), showPressure = opposition,
                                rallyId = clip.rallyId)
                            matchingDrills[clip.id].orEmpty().forEach {
                                PracticeBlock("对应练习", it.drill, report.localDemo)
                            }
                        }
                    }
                }
            }
        }
        if (suggestions.isEmpty() && report.localDemo) item("no-findings") { Text("本样例暂无当前端的发现。", color = Muted) }
        if (suggestions.isNotEmpty()) {
            item("session-drills") { SectionTitle("本场发现与训练建议") }
            items(suggestions) { card ->
                val clips = remember(report, card) { report.findingEvidence(card) }
                val dropExample = report.localDemo && report.turnEvidence().any { turn ->
                    turn.outcome == TurnOutcome.LOST && turn.opener == "吊球" && clips.any { it.id == turn.replay.id }
                }
                var expanded by rememberSaveable(card.title, card.side) { mutableStateOf(true) }
                OutlinedCard(Modifier.fillMaxWidth(),
                    colors = CardDefaults.outlinedCardColors(containerColor = MaterialTheme.colorScheme.surfaceContainerLow)) {
                    Column(Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                        if (report.localDemo) {
                            Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                                Text(if (dropExample) DROP_QUESTION else card.title, Modifier.weight(1f),
                                    fontWeight = FontWeight.SemiBold, style = MaterialTheme.typography.titleMedium)
                                TextButton({ expanded = !expanded }, contentPadding = PaddingValues(horizontal = 6.dp)) {
                                    Text(if (expanded) "收起" else "展开")
                                }
                            }
                        } else Text(card.title, fontWeight = FontWeight.SemiBold, style = MaterialTheme.typography.titleMedium)
                        Text("样本数 ${card.sampleSize ?: "缺失"} · ${eligibilityLabel(card.eligibility)}",
                            color = Muted, style = MaterialTheme.typography.labelMedium)
                        if (!report.localDemo || expanded) {
                            if (card.tendencies.isNotEmpty()) Text("打法倾向 · ${card.tendencies.joinToString("、")}", color = Muted)
                            if (card.detail.isNotBlank()) Text(card.detail)
                            if (clips.isEmpty()) Text("可关联片段缺失", color = Muted)
                            clips.forEachIndexed { index, clip ->
                                HorizontalDivider()
                                if (opposition) OpponentReply(report, clip)
                                val window = resolveEvidence(clip, report.rallies, session.sourceDuration)
                                if (window != null) {
                                    val key = "${card.title}/${window.id}"
                                    EvidenceCard(window, index, session, openClip == key, {
                                        openClip = if (openClip == key) null else key
                                    }, tactical = report.copy(evidence = listOf(clip)).turnEvidence().isNotEmpty(),
                                        showPressure = opposition, rallyId = clip.rallyId)
                                } else Text("片段暂无法定位到原片。", color = Muted)
                            }
                            if (card.drill.isNotBlank()) {
                                val label = when (clips.size) {
                                    0 -> "通用练习"
                                    1 -> "对应练习"
                                    else -> "以上 ${clips.size} 组片段的对应练习"
                                }
                                PracticeBlock(label, card.drill, report.localDemo)
                            } else Text("练习建议缺失", color = Muted)
                        }
                    }
                }
            }
        }
        if (!singleSummary && state.turns.isNotEmpty()) item("ask-top") {
            TextButton({ scope.launch { list.animateScrollToItem(0) } }) { Text("继续提问") }
        }
    }
}

@Composable
private fun OpponentReply(report: ReplayReport, clip: Evidence) {
    val reply = report.opponentReply(clip)
    Text(reply?.let { "对手回应 · ${it.stroke} · ${sourceLabel(it.source)}" } ?: "对手回应缺少可靠证据",
        color = sideColor(reply?.side), style = MaterialTheme.typography.bodyMedium)
}

@Composable
private fun PracticeBlock(label: String, detail: String, local: Boolean) {
    Surface(Modifier.fillMaxWidth(), shape = MaterialTheme.shapes.small,
        color = MaterialTheme.colorScheme.primaryContainer, contentColor = MaterialTheme.colorScheme.onSurface) {
        Column(Modifier.padding(10.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
            Text(label, style = MaterialTheme.typography.titleSmall, color = CourtGreen)
            Text(if (local) detail.removePrefix("模拟练习 · ") else detail, style = MaterialTheme.typography.bodyMedium)
        }
    }
}

internal fun coachEngineLabel(engine: String?): String = when (engine) {
    "llm" -> "模型辅助回答"
    "rules" -> "规则检索回答"
    else -> "教练回答"
}

internal fun coachFallbackLabel(reason: String?): String? = when (reason) {
    "no_evidence" -> "没有匹配证据"
    "busy" -> "模型服务繁忙，已返回可用检索内容"
    "timeout" -> "模型响应超时，已返回可用检索内容"
    "model_unavailable" -> "模型暂不可用，已返回可用检索内容"
    "invalid_output" -> "模型输出未通过检查，已返回可用检索内容"
    else -> null
}
