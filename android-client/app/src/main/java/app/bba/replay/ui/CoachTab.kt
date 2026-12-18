package app.bba.replay.ui

import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Modifier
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

@Composable
internal fun CoachTab(
    report: ReplayReport, state: ReportState, session: ReplayControls,
    ask: (String, String) -> Unit, retry: (CoachTurn) -> Unit, switch: () -> Unit, refresh: () -> Unit,
    initialItem: Int = 0,
) {
    val sides = report.availableSides()
    var side by rememberSaveable(report.revision) { mutableStateOf(sides.firstOrNull().orEmpty()) }
    val selected = side.takeIf { it in sides }
    var question by rememberSaveable { mutableStateOf("") }
    var more by rememberSaveable { mutableStateOf(false) }
    var openClip by rememberSaveable { mutableStateOf<String?>(null) }
    val list = rememberLazyListState(initialFirstVisibleItemIndex = initialItem)
    val scope = rememberCoroutineScope()
    val singleSummary = report.usesSingleSideSummary()
    val ready = !report.localDemo && !singleSummary && !state.loading && state.turns.none(CoachTurn::waiting) && selected != null
    val opposition = report.hasOppositionData()
    val questions = when {
        report.canReviewOpposition() -> quickQuestions
        opposition -> quickQuestions.filter { it != DROP_QUESTION && it != TURN_QUESTION }
        else -> listOf("这一端有哪些可用数据？", "这一端可以如何改进？")
    }
    LaunchedEffect(state.turns.lastOrNull()?.id) {
        if (!singleSummary && state.turns.isNotEmpty()) list.animateScrollToItem(state.turns.size)
    }
    val suggestions = report.visibleFindings().filter { it.side == selected || it.side == null }

    LazyColumn(state = list, contentPadding = PaddingValues(14.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
        item("ask") {
            SectionTitle(if (singleSummary) "本场数据摘要" else "本场 AI 教练")
            if (selected == null) {
                Text("本场缺少可供教练复盘的场地端。", color = Muted)
            } else {
                if (sides.size > 1) {
                    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        sides.forEach { value ->
                            FilterChip(side == value, {
                                if (side != value) {
                                    side = value
                                    switch()
                                }
                            }, label = { Text("复盘${sideLabel(value)}") })
                        }
                    }
                } else {
                    Text("复盘${sideLabel(selected)}", color = Lime)
                }
                if (report.localDemo) {
                    Text("演示数据 · 以下是固定样例解释与练习。可点选片段和拍次回看。", color = Lime)
                } else if (singleSummary) {
                    Text("当前报告为单端观测，服务端暂未提供有效的单端教练问答。以下摘要直接来自已提供的报告字段。", color = Muted)
                    val summary = report.singleSideSummary(selected)
                    if (summary.isEmpty()) Text("当前端暂无可汇总的运动或击球指标。", color = Muted)
                    else OutlinedCard(Modifier.fillMaxWidth()) {
                        Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                            summary.forEach { Text(it) }
                        }
                    }
                    if (suggestions.isEmpty()) Text("暂无可关联的训练建议，请在回合复盘中查看已有拍次。", color = Muted)
                } else {
                    Text("问题发送给当前比赛的教练服务。记录保留在本次报告会话。", color = Muted,
                        style = MaterialTheme.typography.bodySmall)
                    OutlinedTextField(question, { question = it }, Modifier.fillMaxWidth().padding(top = 8.dp),
                        label = { Text("输入复盘问题") }, supportingText = {
                            Text("${question.trim().codePointCount(0, question.trim().length)} / 500")
                        }, maxLines = 4)
                    Button({ ask(selected, question); question = "" }, enabled = ready && validQuestion(question.trim()),
                        modifier = Modifier.fillMaxWidth()) { Text("发送") }

                    questions.take(if (more) questions.size else 2).forEach { query ->
                        OutlinedButton({ ask(selected, query) }, Modifier.fillMaxWidth(), enabled = ready) { Text(query) }
                    }
                    if (questions.size > 2) TextButton({ more = !more }) { Text(if (more) "收起快捷问题" else "更多快捷问题") }
                }
            }
        }
        items(if (singleSummary) emptyList() else state.turns, key = CoachTurn::id) { turn ->
            Card {
                Column(Modifier.fillMaxWidth().padding(14.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    Text("${sideLabel(turn.side)} · 你的问题", color = Lime, style = MaterialTheme.typography.labelMedium)
                    Text(turn.question, fontWeight = FontWeight.SemiBold)
                    if (turn.waiting) {
                        LinearProgressIndicator(Modifier.fillMaxWidth())
                        Text("正在查询本场数据")
                    }
                    turn.error?.let { issue ->
                        Text(issue, color = MaterialTheme.colorScheme.error)
                        Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                            OutlinedButton({ retry(turn) }, enabled = ready && turn.side == selected) { Text("重试提问") }
                            if (issue.contains("报告已更新")) TextButton(refresh) { Text("刷新报告") }
                        }
                    }
                    turn.answer?.let { answer ->
                        Text(plainCoachText(answer.text).ifBlank { "暂无教练回答。" })
                        Text("样本数 ${answer.sampleSize}", color = Muted)
                        val applicableEvidence = answer.evidence.filter(report::canShowEvidence)
                        val windows = applicableEvidence.mapNotNull { clip ->
                            resolveEvidence(clip, report.rallies, session.sourceDuration)?.let { clip to it }
                        }
                        if (windows.isEmpty()) Text("暂无可回看的证据。", color = Muted)
                        windows.forEachIndexed { index, (clip, window) ->
                            if (opposition) {
                                val reply = report.opponentReply(clip)
                                Text(reply?.let { "对手回应 · ${it.stroke} · ${sourceLabel(it.source)}" }
                                    ?: "对手回应缺少可靠证据", color = Muted)
                            }
                            val matching = report.visibleFindings().filter { card ->
                                report.findingEvidence(card).any { it == clip } && card.drill.isNotBlank()
                            }
                            matching.forEach { Text("${it.title} · 对应练习 · ${it.drill}", color = Lime) }
                            if (matching.isEmpty()) Text("此片段暂无可准确关联的练习。", color = Muted)
                            val key = "${turn.id}/${window.id}"
                            EvidenceCard(window, index, session, openClip == key, { openClip = if (openClip == key) null else key },
                                showPressure = opposition)
                        }
                    }
                }
            }
        }
        if (suggestions.isEmpty() && report.localDemo) item("no-findings") { Text("本样例暂无当前端的发现。", color = Muted) }
        if (suggestions.isNotEmpty()) {
            item("session-drills") { SectionTitle("本场发现与训练建议") }
            items(suggestions) { card ->
                OutlinedCard(Modifier.fillMaxWidth()) {
                    Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                        Text(card.title, fontWeight = FontWeight.SemiBold)
                        Text("样本数 ${card.sampleSize ?: "缺失"} · ${eligibilityLabel(card.eligibility)}", color = Muted)
                        if (card.tendencies.isNotEmpty()) Text("打法倾向 ${card.tendencies.joinToString("、")}")
                        if (card.detail.isNotBlank()) Text(card.detail)
                        val clips = report.findingEvidence(card)
                        if (card.drill.isNotBlank()) {
                            Text(if (clips.isEmpty()) "通用练习 · ${card.drill}" else "对应练习 · ${card.drill}", color = Lime)
                        } else Text("练习建议缺失", color = Muted)
                        if (clips.isEmpty()) Text("可关联片段缺失", color = Muted)
                        clips.forEachIndexed { index, clip ->
                            val window = resolveEvidence(clip, report.rallies, session.sourceDuration)
                            if (opposition) {
                                val reply = report.opponentReply(clip)
                                Text(reply?.let { "对手回应 · ${it.stroke} · ${sourceLabel(it.source)}" }
                                    ?: "对手回应缺少可靠证据", color = Muted)
                            }
                            if (window != null) {
                                val key = "${card.title}/${window.id}"
                                EvidenceCard(window, index, session, openClip == key, {
                                    openClip = if (openClip == key) null else key
                                }, playLabel = "查看建议片段 ${index + 1}", showPressure = opposition)
                            }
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

private fun plainCoachText(text: String): String = text.lineSequence().joinToString("\n") {
    it.replace(Regex("^#{1,6}\\s+"), "").replace("**", "").replace("&#x27;", "'")
        .replace("&quot;", "\"").replace("&lt;", "<").replace("&gt;", ">").replace("&amp;", "&")
}
