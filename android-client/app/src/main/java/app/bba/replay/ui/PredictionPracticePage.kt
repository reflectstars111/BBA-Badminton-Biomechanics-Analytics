package app.bba.replay.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.PlayArrow
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.unit.dp
import app.bba.replay.data.*
import app.bba.replay.player.*

@Composable
internal fun PredictionPracticePage(
    report: ReplayReport, questions: List<PracticeQuestion>, progress: PracticeProgress,
    session: ReplaySession, landscape: Boolean, update: (PracticeProgress) -> Unit,
    back: () -> Unit, surface: @Composable () -> Unit,
) {
    val question = questions.getOrNull(progress.index)
    if (question == null) {
        Column(Modifier.fillMaxSize().padding(16.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
            MessageCard("当前报告没有满足连续三拍、有效端别、可靠来源和时间定位条件的证据。", "返回逐拍复盘", back)
        }
        return
    }
    key(progress.index) {
        val choice = progress.choices[progress.index]
        val seen = progress.seen[progress.index].orEmpty()
        var selected by remember { mutableStateOf<Int?>(null) }
        var observing by remember { mutableStateOf(false) }
        val currentProgress by rememberUpdatedState(progress)
        val latestUpdate by rememberUpdatedState(update)
        fun observe(index: Int) {
            val clip = question.clips[index]
            session.pause()
            selected = index
            observing = true
            session.playObservation(clip.observation) {
                if (session.canSeekSource(clip.replay.endMs)) latestUpdate(currentProgress.watched(index))
            }
        }

        val video: @Composable (Modifier) -> Unit = { modifier ->
            Box(modifier.background(Color.Black), contentAlignment = Alignment.Center) {
                if (selected != null || (session.track == VideoTrack.SOURCE && session.failed)) {
                    surface()
                    if (!session.failed && (session.buffering || !session.videoRendered)) {
                        Box(Modifier.fillMaxSize().background(Color.Black), contentAlignment = Alignment.Center) {
                            CircularProgressIndicator()
                        }
                    }
                }
                else Text("选择片段开始观察", color = Color.White, style = MaterialTheme.typography.bodyMedium)
            }
        }
        val content: @Composable () -> Unit = {
            Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(14.dp),
                verticalArrangement = Arrangement.spacedBy(10.dp)) {
                Text(when (question.kind) {
                    PracticeKind.TEACHING -> "教学示例 · 构造标注 · 不计分"
                    PracticeKind.OBSERVATION -> "单组观察 · 不计分"
                    PracticeKind.STRICT -> "对照练习"
                }, color = CourtGreen, style = MaterialTheme.typography.labelLarge)
                if (questions.size > 1) Text("第 ${progress.index + 1} / ${questions.size} 组", color = Muted)
                Text(if (question.clips.size == 2) "哪一段里，起手方第三拍更主动？" else "预判起手方第三拍的处境",
                    style = MaterialTheme.typography.titleLarge)
                Text("留意对手触球时，起手方有没有回到准备位置。先回放前两拍，在第二拍停下后选择。",
                    color = Muted, style = MaterialTheme.typography.bodyMedium)
                if (question.kind == PracticeKind.OBSERVATION) {
                    Text("同一场地端的观察 · 当前报告未提供可核实的身份、换边和独立片源映射。",
                        color = Muted, style = MaterialTheme.typography.bodySmall)
                }
                question.clips.forEachIndexed { index, clip ->
                    val name = if (question.clips.size == 2) if (index == 0) "片段 A" else "片段 B" else "观察片段"
                    val available = session.canSeekSource(clip.replay.endMs)
                    val reviewing = selected == index && observing && session.stopAt != null
                    OutlinedCard(Modifier.fillMaxWidth()) {
                        Column(Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(5.dp)) {
                            Text("$name · ${sideLabel(clip.side)}", style = MaterialTheme.typography.titleMedium)
                            Text(eligibilityLabel(clip.eligibility) +
                                if (clip.replay.shots.any { it.shot.source == "candidate" }) " · 含候选标注" else "",
                                color = Muted, style = MaterialTheme.typography.bodySmall)
                            Text(if (reviewing) "正在观察，第二拍自动暂停" else if (index in seen) "已完成前两拍观察"
                                else if (!available) "原片暂不可定位" else "等待观察", color = Muted,
                                style = MaterialTheme.typography.bodySmall)
                            if (selected == index && observing) session.observationNotice?.let {
                                Text(it, color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodySmall)
                            }
                            Button({ if (reviewing) session.pause() else observe(index) }, Modifier.fillMaxWidth(),
                                enabled = available) {
                                if (!reviewing) {
                                    Icon(Icons.Default.PlayArrow, contentDescription = null, Modifier.size(20.dp))
                                    Spacer(Modifier.width(4.dp))
                                }
                                Text(if (reviewing) "暂停观察" else if (index in seen ||
                                    (selected == index && session.observationNotice != null)) "重看前两拍" else "播放前两拍")
                            }
                            if (choice != null) {
                                val last = clip.replay.shots.last()
                                Text("第三拍处境 · ${last.shot.level}", style = MaterialTheme.typography.titleSmall)
                                Text("${eligibilityLabel(clip.eligibility)} · ${sourceLabel(last.shot.source)}",
                                    color = Muted, style = MaterialTheme.typography.bodySmall)
                                val fullPlaying = selected == index && !observing && session.stopAt != null
                                OutlinedButton({
                                    session.pause()
                                    if (!fullPlaying) {
                                        selected = index
                                        observing = false
                                        session.playSourceWindow(clip.replay)
                                    }
                                }, Modifier.fillMaxWidth(), enabled = available) {
                                    Icon(Icons.Default.PlayArrow, contentDescription = null, Modifier.size(20.dp))
                                    Spacer(Modifier.width(4.dp))
                                    Text(if (fullPlaying) "暂停完整回放" else "回放完整三拍")
                                }
                                clip.replay.shots.forEachIndexed { number, shot ->
                                    TextButton({
                                        selected = index
                                        observing = false
                                        session.seekSource(shot.positionMs)
                                    }, enabled = available) {
                                        Text("定位第 ${number + 1} 拍 · ${shot.shot.stroke ?: "待核"} · ${clockText(shot.positionMs)}")
                                    }
                                }
                            }
                        }
                    }
                }
                if (choice == null) {
                    val ready = question.clips.indices.all { it in seen }
                    Text(if (ready) "选择你的预判" else "完成所有片段的前两拍观察后可以选择。",
                        style = MaterialTheme.typography.titleSmall)
                    question.choices.forEach { option ->
                        OutlinedButton({
                            session.pause()
                            update(progress.choose(question, option))
                        }, Modifier.fillMaxWidth(), enabled = ready) { Text(option.label) }
                    }
                } else {
                    Text("你的选择 · ${choice.label}", style = MaterialTheme.typography.titleMedium)
                    Text(if (question.kind == PracticeKind.TEACHING)
                        "教学标注 · ${question.answer.label}。两段第二拍分别为 " +
                            question.clips.joinToString("、") { it.replay.shots[1].shot.stroke ?: "待核" } +
                            "，回球不同。时间与处境均为教学构造。"
                    else "当前证据判断 · ${question.answer.label}。请结合完整片段核对第三拍处境。",
                        style = MaterialTheme.typography.bodyMedium)
                    val ids = question.clips.map { it.replay.id }.toSet()
                    report.visibleFindings().filter { card ->
                        card.drill.isNotBlank() && report.findingEvidence(card).any { it.id in ids }
                    }.map { it.drill }.distinct().forEach { drill ->
                        Text("已关联训练建议 · $drill", color = Muted)
                    }
                    if (questions.size > 1 && progress.index < questions.lastIndex) Button({
                        session.pause()
                        update(progress.copy(index = progress.index + 1))
                    }, Modifier.fillMaxWidth()) { Text("下一组") }
                }
                val score = progress.score(questions)
                Text(if (score != null) "与模型判断一致 ${score.first} / ${score.second} 组"
                    else if (question.kind == PracticeKind.TEACHING) "构造教学不计入模型一致性统计。"
                    else "暂无符合正式计分资格的已答题目。", color = Muted, style = MaterialTheme.typography.bodySmall)
                TextButton(back, Modifier.fillMaxWidth()) { Text("返回复盘") }
            }
        }
        if (landscape) Row(Modifier.fillMaxSize().padding(horizontal = 12.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            video(Modifier.weight(1f).fillMaxHeight())
            Box(Modifier.weight(1f)) { content() }
        } else Column(Modifier.fillMaxSize()) {
            video(Modifier.fillMaxWidth().aspectRatio(16f / 9))
            Box(Modifier.weight(1f)) { content() }
        }
    }
}
