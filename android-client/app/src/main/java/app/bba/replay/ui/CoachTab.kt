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
import app.bba.replay.player.ReplaySession
import app.bba.replay.player.resolveEvidence
import kotlinx.coroutines.launch

private val quickQuestions = listOf(
    DROP_QUESTION, TRAINING_QUESTION, "这场比赛的打法倾向是什么？", "这一端有哪些优缺点？",
    "对手策略主要是什么？", TURN_QUESTION, "这一端可以如何改进？",
)

@Composable
internal fun CoachTab(
    report: ReplayReport, state: ReportState, session: ReplaySession,
    ask: (String, String) -> Unit, retry: (CoachTurn) -> Unit, switch: () -> Unit, refresh: () -> Unit,
) {
    val sides = report.availableSides()
    var side by rememberSaveable(report.revision) { mutableStateOf(sides.firstOrNull().orEmpty()) }
    val selected = side.takeIf { it in sides }
    var question by rememberSaveable { mutableStateOf("") }
    var more by rememberSaveable { mutableStateOf(false) }
    var openClip by rememberSaveable { mutableStateOf<String?>(null) }
    val list = rememberLazyListState()
    val scope = rememberCoroutineScope()
    val ready = !state.loading && state.turns.none(CoachTurn::waiting) && selected != null
    LaunchedEffect(state.turns.lastOrNull()?.id) {
        if (state.turns.isNotEmpty()) list.animateScrollToItem(state.turns.size)
    }
    val suggestions = report.cards.filter { it.side == selected && it.eligibility != "not_eligible" }

    LazyColumn(state = list, contentPadding = PaddingValues(14.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
        item("ask") {
            SectionTitle("本场 AI 教练")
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
                Text("问题发送给当前比赛的教练服务。记录保留在本次报告会话。", color = Muted,
                    style = MaterialTheme.typography.bodySmall)
                OutlinedTextField(question, { question = it }, Modifier.fillMaxWidth().padding(top = 8.dp),
                    label = { Text("输入复盘问题") }, supportingText = {
                        Text("${question.trim().codePointCount(0, question.trim().length)} / 500")
                    }, maxLines = 4)
                Button({ ask(selected, question); question = "" }, enabled = ready && validQuestion(question.trim()),
                    modifier = Modifier.fillMaxWidth()) { Text("发送") }

                quickQuestions.take(if (more) quickQuestions.size else 2).forEach { query ->
                    OutlinedButton({ ask(selected, query) }, Modifier.fillMaxWidth(), enabled = ready) { Text(query) }
                }
                TextButton({ more = !more }) { Text(if (more) "收起快捷问题" else "更多快捷问题") }
            }
        }
        items(state.turns, key = CoachTurn::id) { turn ->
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
                        val windows = answer.evidence.filter(report::canShowEvidence).mapNotNull { resolveEvidence(it, report.rallies, session.sourceDuration) }
                        if (windows.isEmpty()) Text("暂无可回看的证据。", color = Muted)
                        windows.forEachIndexed { index, window ->
                            val key = "${turn.id}/${window.id}"
                            EvidenceCard(window, index, session, openClip == key, { openClip = if (openClip == key) null else key })
                        }
                    }
                }
            }
        }
        if (suggestions.isNotEmpty()) {
            item("session-drills") { SectionTitle("本场训练建议") }
            items(suggestions) { card ->
                OutlinedCard(Modifier.fillMaxWidth()) {
                    Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                        Text(card.title, fontWeight = FontWeight.SemiBold)
                        card.sampleSize?.let {
                            Text("样本数 $it · ${eligibilityLabel(card.eligibility)}", color = Muted)
                        }
                        if (card.tendencies.isNotEmpty()) Text("打法倾向 ${card.tendencies.joinToString("、")}")
                        if (card.detail.isNotBlank()) Text(card.detail)
                        if (card.drill.isNotBlank()) Text(card.drill, color = Lime)
                        report.evidence.asSequence().filter { it.id in card.evidenceIds && report.canShowEvidence(it) }
                            .mapNotNull { resolveEvidence(it, report.rallies, session.sourceDuration) }
                            .forEachIndexed { index, window ->
                                val key = "${card.title}/${window.id}"
                                EvidenceCard(window, index, session, openClip == key, {
                                    openClip = if (openClip == key) null else key
                                }, playLabel = "查看建议片段 ${index + 1}")
                            }
                    }
                }
            }
        }
        if (state.turns.isNotEmpty()) item("ask-top") {
            TextButton({ scope.launch { list.animateScrollToItem(0) } }) { Text("继续提问") }
        }
    }
}

private fun plainCoachText(text: String): String = text.lineSequence().joinToString("\n") {
    it.replace(Regex("^#{1,6}\\s+"), "").replace("**", "").replace("&#x27;", "'")
        .replace("&quot;", "\"").replace("&lt;", "<").replace("&gt;", ">").replace("&amp;", "&")
}
