package app.bba.replay.ui

import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import app.bba.replay.data.*
import app.bba.replay.player.clockText
import java.time.Instant
import java.time.ZoneOffset
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.launch

@Composable
internal fun PersonalTrainingScreen(
    report: ReplayReport, repository: PersonalTrainingRepository, history: WorkflowRepository,
    back: () -> Unit, openPeerReport: (String) -> Unit,
) {
    val session = remember(repository, report.id, report.revision) { PersonalTrainingSession(repository, report.id) }
    val work = rememberCoroutineScope()
    var picking by remember { mutableStateOf(false) }
    var editing by remember { mutableStateOf<PersonalTraining?>(null) }
    var peerTitle by remember { mutableStateOf<String?>(null) }
    LaunchedEffect(session) { session.load() }
    FlowPage("用本场练习", false, back) {
        Text("个人比赛第三拍练习", style = MaterialTheme.typography.titleLarge)
        Text("与系统估计一致 · 个人比赛成绩独立记录", color = Muted)
        val current = session.data
        Text(if (session.scope.against == null) "本场单片练习" else "跨场 A/B 对照 · ${peerTitle ?: "另一场比赛"}",
            style = MaterialTheme.typography.titleMedium)
        if (current != null) {
            Card(colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surfaceContainerLow)) {
                Column(Modifier.fillMaxWidth().padding(14.dp), verticalArrangement = Arrangement.spacedBy(5.dp)) {
                    Text("有效三拍窗口 ${current.windows} · 练习题 ${current.questions.size}")
                    val answered = current.questions.count { it.result != null }
                    Text("已答 $answered / ${current.questions.size}")
                    if (current.questions.isNotEmpty()) {
                        Text("一致 ${current.correct} / ${current.counted} · 待核 ${current.skipped}")
                        Text(current.accuracy?.let { "一致率 ${percentage(it)}" } ?: "尚无计分题", color = CourtGreen)
                        if (!session.started) Button(session::start, Modifier.fillMaxWidth(), enabled = !session.busy) {
                            Text(if (answered == 0) "开始练习" else if (answered == current.questions.size) "查看成绩" else "继续练习")
                        }
                    }
                }
            }
        }
        if (session.busy) LinearProgressIndicator(Modifier.fillMaxWidth())
        session.error?.let { MessageCard(it) }
        current?.reasons?.forEach { Text(it, color = Muted) }
        if (current != null && current.questions.isEmpty()) Text("当前没有可作答的题目。", color = Muted)
        BbaOutlinedButton({ picking = true }, Modifier.fillMaxWidth(), enabled = session.canSwitch) { Text("选择另一场比赛") }
        if (session.scope.against != null) {
            TextButton({ work.launch { session.load(session.singleScope) } }, enabled = session.canSwitch) { Text("返回本场单片练习") }
            TextButton({ session.scope.against?.let(openPeerReport) }, enabled = !session.busy && !session.awaitingConfirmation) {
                Text("前往对照报告确认设置")
            }
        }
        if (current == null || session.error != null) {
            TextButton({ work.launch { session.load() } }, enabled = !session.busy && !session.awaitingConfirmation) { Text("刷新练习") }
        }
        if (current != null && session.started && current.questions.isNotEmpty()) {
            PersonalQuestionContent(session, repository)
        }
        val profile = current?.profile ?: session.single?.profile
        if (profile != null) {
            PersonalIdentityPanel(profile, current?.settings ?: session.single?.settings,
                if (session.canEdit) ({ editing = current }) else null)
            current?.peer?.let { peer ->
                Text("对照场站位", style = MaterialTheme.typography.titleMedium)
                PersonalIdentityPanel(peer, null, null)
            }
        }
        val baseline = current?.takeIf { it.records.isNotEmpty() } ?: session.single
        if (baseline != null) {
            PersonalBaselineContent(baseline, fallback = baseline !== current)
        }
    }
    if (picking) PeerPicker(history, report.id, session.data?.candidates ?: session.single?.candidates.orEmpty(),
        dismiss = { picking = false }, select = { task ->
            picking = false
            peerTitle = task.fileName?.takeIf(String::isNotBlank) ?: "另一场比赛"
            work.launch { session.load(PersonalTrainingScope(report.id, task.id)) }
        })
    editing?.let { original ->
        IdentityEditorDialog(original, session.writing, session.error, dismiss = { editing = null },
            save = { draft -> work.launch {
                if (session.saveIdentity(original.settings, draft)) editing = null
            } })
    }
}

@Composable
private fun PersonalQuestionContent(session: PersonalTrainingSession, repository: PersonalTrainingRepository) {
    val work = rememberCoroutineScope()
    val data = session.data ?: return
    var menu by remember { mutableStateOf(false) }
    Box {
        BbaOutlinedButton({ menu = true }, enabled = !session.busy && !session.awaitingConfirmation) { Text("选择题目 / 复看已答题") }
        DropdownMenu(expanded = menu, onDismissRequest = { menu = false }, modifier = Modifier.heightIn(max = 340.dp)) {
            data.questions.forEachIndexed { index, q ->
                DropdownMenuItem(text = { Text("第 ${index + 1} 题 · ${if (q.result == null) "未答" else "已答"}") },
                    onClick = { menu = false; session.selectQuestion(q.id) })
            }
            if (data.questions.all { it.result != null }) DropdownMenuItem(text = { Text("查看成绩") },
                onClick = { menu = false; session.selectQuestion(null) })
        }
    }
    val question = session.question
    if (question == null) {
        Text(if (data.questions.all { it.result != null }) "全部题目已完成" else "请选择题目", style = MaterialTheme.typography.titleLarge)
        return
    }
    val comparison = session.scope.against != null
    val index = data.questions.indexOfFirst { it.id == question.id } + 1
    Text("第 $index 题 · ${data.players[question.playerId] ?: "指定选手"}", style = MaterialTheme.typography.titleMedium)
    Text("${sideLabel(question.side)} · 对手 ${data.players[question.opponentId] ?: "待确认"}", color = Muted)
    Text(if (comparison) "哪段中，指定选手第三拍更主动？" else "这名选手第三拍处于什么局面？")
    val result = question.result
    if (comparison) Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        session.scope.slots.forEach { slot ->
            FilterChip(session.slot == slot, { session.selectSlot(slot) }, enabled = !session.busy,
                label = { Text("$slot · ${if (result != null) "完整回放" else if (slot in session.watched) "已看完" else "前两拍"}") })
        }
    }
    val reveal = result?.clips?.singleOrNull { it.slot == session.slot }
    val preview = question.clips.singleOrNull { it.slot == session.slot }
    val key = session.clipKey
    val url = session.clipUrl
    if (key != null && url != null) {
        PracticeClipPlayer(key, url, repository.mediaClient, reveal?.clipMs.orEmpty(),
            onEnded = session::watchedToEnd, onAnswerRequired = { clip -> work.launch {
                session.mediaProblem(clip, "ANSWER_REQUIRED", 403)
            } }, onMediaProblem = { clip, code, status -> work.launch { session.mediaProblem(clip, code, status) } })
        if (result == null) {
            Text(preview?.firstTwoMs.orEmpty().mapIndexed { n, ms -> "第 ${n + 1} 拍 ${clockText(ms)}" }.joinToString(" · "), color = Muted)
            Text(if (session.slot in session.watched) "本段已看完，可从头重播。" else "请播放至结尾。", color = Muted)
        } else if (reveal != null) {
            val source = listOfNotNull(data.profile, data.peer).singleOrNull {
                it.matchId == reveal.matchId && it.sourceId == reveal.sourceId
            }
            val title = when {
                source?.analysisId == data.profile.analysisId -> "本场比赛"
                source != null && source.analysisId == data.peer?.analysisId -> "对照比赛"
                else -> "来源待核"
            }
            Text("${reveal.slot} · $title · 回合 ${reveal.rallyId.ifBlank { "缺失" }}", color = Muted)
            repeat(3) { n ->
                val stroke = reveal.strokes.getOrNull(n)?.takeIf(String::isNotBlank) ?: "缺失"
                val level = reveal.levels.getOrNull(n)?.takeIf(String::isNotBlank) ?: "缺失"
                val time = reveal.clipMs.getOrNull(n)?.let(::clockText) ?: "缺失"
                val frame = reveal.sourceFrames.getOrNull(n)?.toString() ?: "缺失"
                Text("第 ${n + 1} 拍 · $stroke · $level · 片内 $time · 原片帧 $frame")
            }
        }
    } else if (result != null) TextButton({ work.launch { session.load() } }, enabled = !session.busy) { Text("刷新完整片段") }
    if (result == null) {
        Text("首次提交即锁定答案，待核也会揭晓且不计分。", color = Muted)
        Row(Modifier.horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
            session.scope.choices.forEach { value ->
                FilterChip(session.choice == value, { session.choose(value) }, label = { Text(value.label) },
                    enabled = session.watched == session.scope.slots && !session.busy && !session.awaitingConfirmation)
            }
        }
        if (session.watched != session.scope.slots) Text("看完所需片段后可选择答案。", color = Muted)
        Button({ work.launch { session.submit() } }, Modifier.fillMaxWidth(), enabled = session.canSubmit) {
            Text(if (session.awaitingConfirmation) "核对并重试原选项" else "确认提交")
        }
    } else {
        Card(colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surfaceContainerLow)) {
            Column(Modifier.fillMaxWidth().padding(12.dp)) {
                Text(when (result.correct) { true -> "与系统估计一致"; false -> "与系统估计不同"; null -> "待核 · 不计分" },
                    style = MaterialTheme.typography.titleLarge)
                Text("本人选择 ${result.choice.label} · 系统估计 ${result.answer.label}")
            }
        }
        Button(session::next, Modifier.fillMaxWidth(), enabled = !session.busy) {
            Text(if (data.questions.all { it.result != null }) "查看成绩" else "下一题")
        }
    }
}

@Composable
private fun PersonalIdentityPanel(profile: ReportIdentity, settings: IdentityEdit?, edit: (() -> Unit)?) {
    var expanded by remember(profile.analysisId, profile.profileVersion) { mutableStateOf(false) }
    Card(colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surfaceContainerLow)) {
        Column(Modifier.fillMaxWidth().padding(14.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
            Text("选手与站位 · " + when (profile.method) {
                "appearance" -> "自动外观关联"
                "user" -> "用户设置"
                "catalog" -> "已核验资料"
                else -> "不可用"
            }, style = MaterialTheme.typography.titleMedium)
            Text(profile.players.values.joinToString(" / ").ifBlank { "身份待确认" })
            Text("首回合建立匿名参考，外观关联不识别真实姓名。机位变化也可能改变画面站位。", color = Muted)
            if (settings != null) Text("场次 ${settings.match.ifBlank { "待确认" }}", color = Muted)
            Text("已关联 ${profile.rallies.size} 个回合 · 待核 ${profile.unresolved.size} 个回合", color = Muted)
            if (edit != null) BbaOutlinedButton(edit, Modifier.fillMaxWidth()) { Text("编辑选手与站位") }
            else if (profile.method in setOf("catalog", "unavailable")) Text("当前映射只读。", color = Muted)
            TextButton({ expanded = !expanded }) { Text(if (expanded) "收起回合站位" else "查看回合站位") }
            if (expanded) {
                profile.rallies.forEach { row ->
                    val names = profile.personalNames(row.rallyId)
                    Text("回合 ${row.rallyId} · ${names?.let { "近端 ${it.first} / 远端 ${it.second}" } ?: "待确认"}")
                }
                profile.unresolved.filter { id -> profile.rallies.none { it.rallyId == id } }.forEach { Text("回合 $it · 待确认") }
                profile.changes.forEach { change ->
                    Text("观察到的站位变化 · 帧 ${change.beforeEndFrame} 至 ${change.afterStartFrame} · 近端 ${profile.players[change.nearBefore] ?: "待核"} → ${profile.players[change.nearAfter] ?: "待核"}",
                        color = Muted, style = MaterialTheme.typography.bodySmall)
                }
            }
        }
    }
}

@Composable
private fun IdentityEditorDialog(
    original: PersonalTraining, saving: Boolean, error: String?, dismiss: () -> Unit, save: (IdentityEdit) -> Unit,
) {
    val initial = original.settings
    var useNames by remember(initial) { mutableStateOf(initial.players != null) }
    var first by remember(initial) { mutableStateOf(initial.players?.getOrNull(0).orEmpty()) }
    var second by remember(initial) { mutableStateOf(initial.players?.getOrNull(1).orEmpty()) }
    var match by remember(initial) { mutableStateOf(initial.match) }
    var overrides by remember(initial) { mutableStateOf(initial.nearByRally) }
    var reset by remember { mutableStateOf(false) }
    var confirm by remember { mutableStateOf(false) }
    val draft = initial.copy(players = if (useNames) listOf(first, second) else null,
        match = match, nearByRally = overrides).normalized()
    val problem = draft.problem(original.rallyIds)
    AlertDialog(onDismissRequest = { if (!saving) dismiss() }, title = { Text("编辑选手与站位") },
        text = {
            Column(Modifier.heightIn(max = 440.dp).verticalScroll(rememberScrollState()), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                Text("昵称按首回合选手编号填写。同名不同人请使用不同昵称，同场剪辑使用相同场次名。", color = Muted)
                Row { Checkbox(useNames, { useNames = it }, enabled = !saving); Text("设置昵称", Modifier.padding(top = 12.dp)) }
                if (useNames) {
                    OutlinedTextField(first, { first = it }, label = { Text("选手 1 · 最多 40 字") }, singleLine = true, enabled = !saving)
                    OutlinedTextField(second, { second = it }, label = { Text("选手 2 · 最多 40 字") }, singleLine = true, enabled = !saving)
                }
                OutlinedTextField(match, { match = it }, label = { Text("比赛场次 · 最多 64 字") }, singleLine = true, enabled = !saving)
                Text("逐回合近端修正", style = MaterialTheme.typography.titleMedium)
                original.rallyIds.forEach { id ->
                    val names = original.profile.personalNames(id)
                    Text("回合 $id · ${names?.let { "近端 ${it.first}" } ?: "待确认"}")
                    Row(Modifier.horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(4.dp)) {
                        listOf(null to "自动", 1 to "选手 1", 2 to "选手 2").forEach { (value, text) ->
                            FilterChip(overrides[id] == value, {
                                overrides = initial.copy(nearByRally = overrides).withNear(id, value).nearByRally
                            }, enabled = !saving, label = { Text(text) })
                        }
                    }
                }
                (overrides.keys - original.rallyIds).forEach { id ->
                    Text("回合 $id 已不存在，请清除旧修正。", color = MaterialTheme.colorScheme.error)
                    TextButton({ overrides = overrides - id }, enabled = !saving) { Text("清除该回合修正") }
                }
                TextButton({ reset = true }, enabled = !saving) { Text("恢复匿名并清空全部修正") }
                problem?.let { Text(it, color = MaterialTheme.colorScheme.error) }
                error?.let { Text(it, color = MaterialTheme.colorScheme.error) }
            }
        }, confirmButton = { Button({ confirm = true }, enabled = !saving && problem == null && !draft.sameSettings(initial)) {
            Text("核对并保存")
        } }, dismissButton = { TextButton(dismiss, enabled = !saving) { Text("取消") } })
    if (reset) AlertDialog(onDismissRequest = { reset = false }, title = { Text("恢复匿名设置？") },
        text = { Text("清空两位昵称、场次名称及全部手动近端修正，恢复自动关联。修改仍需确认保存。") },
        confirmButton = { Button({
            val anonymous = initial.anonymous()
            useNames = false; first = ""; second = ""; match = anonymous.match; overrides = anonymous.nearByRally
            reset = false
        }) { Text("确认恢复匿名") } }, dismissButton = { TextButton({ reset = false }) { Text("取消") } })
    if (confirm) {
        val changed = (initial.nearByRally.keys + draft.nearByRally.keys).count { initial.nearByRally[it] != draft.nearByRally[it] }
        AlertDialog(onDismissRequest = { if (!saving) confirm = false }, title = { Text("确认身份与站位变更") },
            text = {
                Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    Text("昵称 ${initial.players?.joinToString(" / ") ?: "匿名"} → ${draft.players?.joinToString(" / ") ?: "匿名"}")
                    Text("场次 ${initial.match.ifBlank { "未设置" }} → ${draft.match.ifBlank { "未设置" }}")
                    Text("修改 $changed 个回合近端覆盖，保存后共 ${draft.nearByRally.size} 项手动修正。")
                    Text("保存会重新计算本场训练，清除与这份报告关联的单场和跨场答题进度。",
                        color = MaterialTheme.colorScheme.error)
                }
            }, confirmButton = { Button({ confirm = false; save(draft) }, enabled = !saving) { Text("确认保存并清除进度") } },
            dismissButton = { TextButton({ confirm = false }, enabled = !saving) { Text("取消") } })
    }
}

@Composable
private fun PeerPicker(
    repository: WorkflowRepository, main: String, candidates: List<PersonalCompanion>, dismiss: () -> Unit,
    select: (AnalysisTask) -> Unit,
) {
    var tasks by remember { mutableStateOf(emptyList<AnalysisTask>()) }
    var cursor by remember { mutableStateOf<String?>(null) }
    var loading by remember { mutableStateOf(false) }
    var error by remember { mutableStateOf<String?>(null) }
    val work = rememberCoroutineScope()
    suspend fun load(first: Boolean) {
        if (loading) return
        loading = true; error = null
        try {
            val page = repository.history(if (first) null else cursor)
            tasks = (if (first) page.items else tasks + page.items).distinctBy(AnalysisTask::id)
            cursor = page.cursor
        } catch (cancelled: CancellationException) { throw cancelled }
        catch (problem: Exception) { error = personalFailure(problem) }
        finally { loading = false }
    }
    LaunchedEffect(repository) { load(true) }
    val hints = candidates.filter { it.analysisId != main }.associateBy { it.analysisId }
    AlertDialog(onDismissRequest = dismiss, title = { Text("选择另一场比赛") }, text = {
        Column(Modifier.heightIn(max = 440.dp).verticalScroll(rememberScrollState()), verticalArrangement = Arrangement.spacedBy(6.dp)) {
            Text("同名组合与外观相似仅供选择，独立场次及题目资格由服务器核验。", color = Muted)
            if (loading) LinearProgressIndicator(Modifier.fillMaxWidth())
            error?.let { MessageCard(it, "刷新") { work.launch { load(true) } } }
            val eligible = tasks.filter { it.id != main && it.canOpenReport }.sortedByDescending { it.id in hints }
            eligible.forEach { task ->
                val hint = hints[task.id]
                OutlinedCard(Modifier.fillMaxWidth()) {
                    Column(Modifier.padding(10.dp)) {
                        Text(task.fileName?.takeIf(String::isNotBlank) ?: "未命名比赛")
                        task.createdAt?.let { Text("任务建立 ${Instant.ofEpochSecond(it).atZone(ZoneOffset.UTC).toLocalDate()} UTC", color = Muted) }
                        hint?.let {
                            Text(if (it.status == "confirmed_pair") "同名组合候选" else "外观相似候选", color = CourtGreen)
                            if (it.reversedEnds == true) Text("参考外观在近远端相反，需核对实际站位。", color = Muted)
                        }
                        TextButton({ select(task) }, enabled = !loading) { Text("选择这场比赛") }
                    }
                }
            }
            hints.values.filter { hint -> tasks.none { it.id == hint.analysisId } }.forEachIndexed { index, hint ->
                TextButton({
                    work.launch {
                        loading = true
                        try {
                            val task = repository.task(hint.analysisId)
                            if (task.id == hint.analysisId) tasks = (tasks + task).distinctBy(AnalysisTask::id)
                        } catch (cancelled: CancellationException) { throw cancelled }
                        catch (problem: Exception) { error = personalFailure(problem) }
                        finally { loading = false }
                    }
                }, enabled = !loading) { Text("读取候选比赛 ${index + 1} 信息") }
            }
            if (eligible.isEmpty() && !loading) Text("当前已加载历史暂无可选报告。", color = Muted)
            if (cursor != null) TextButton({ work.launch { load(false) } }, enabled = !loading) { Text("加载更多历史比赛") }
        }
    }, confirmButton = { TextButton(dismiss) { Text("关闭") } })
}

@Composable
private fun PersonalBaselineContent(data: PersonalTraining, fallback: Boolean) {
    val players = data.players + data.peer?.players.orEmpty()
    var selected by remember(data.profile.analysisId, data.peer?.analysisId, data.bankId) { mutableStateOf(players.keys.firstOrNull()) }
    var expanded by remember { mutableStateOf(false) }
    Text(if (fallback) "本场已有基线" else "个人比赛基线", style = MaterialTheme.typography.titleLarge)
    Text("按选手及场次分别统计有效窗口。日期为任务建立 UTC 日期。", color = Muted)
    Box {
        BbaOutlinedButton({ expanded = true }) { Text(players[selected] ?: "选择选手") }
        DropdownMenu(expanded = expanded, onDismissRequest = { expanded = false }) {
            players.forEach { (id, name) -> DropdownMenuItem(text = { Text(name) }, onClick = { selected = id; expanded = false }) }
        }
    }
    val groups = selected?.let(data.records::baselineByMatch).orEmpty()
    if (groups.isEmpty()) Text("当前选手无有效基线样本。", color = Muted)
    groups.forEach { (_, rows) ->
        OutlinedCard(Modifier.fillMaxWidth()) {
            Column(Modifier.fillMaxWidth().padding(12.dp), verticalArrangement = Arrangement.spacedBy(5.dp)) {
                Text(rows.first().scene, style = MaterialTheme.typography.titleMedium)
                Text("任务建立 ${rows.first().day} UTC", color = Muted)
                TrainingGoal.entries.forEach { goal ->
                    val row = rows.singleOrNull { it.k == goal.key }
                    Text("${goal.title} · " + when {
                        row == null -> "无样本"
                        row.ratio == null -> "${row.success} / ${row.total} · 无样本"
                        else -> "${row.success} / ${row.total} · ${percentage(requireNotNull(row.ratio))}"
                    })
                    row?.ratio?.let { LinearProgressIndicator({ it.toFloat() }, Modifier.fillMaxWidth()) }
                }
            }
        }
    }
}
