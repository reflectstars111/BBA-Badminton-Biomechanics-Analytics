package app.bba.replay.ui

import android.net.Uri
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import app.bba.replay.data.*
import java.io.IOException
import kotlinx.coroutines.*

private data class TrainingEdit(val athleteId: String, val goal: TrainingGoal, val row: TrainingRow? = null)
private data class TrainingDelete(val athlete: TrainingAthlete, val row: TrainingRow? = null)
private data class ImportRequest(val diary: TrainingDiary, val athlete: TrainingAthlete)
private data class ExportBatch(val athleteId: String, val files: List<ByteArray>, val saved: Int = 0) {
    val nextNumber get() = saved + 1
    val fileName get() = if (files.size == 1) "BBA-training.json"
        else "BBA-training-part-$nextNumber-of-${files.size}.json"
}

private fun trainingError(error: Exception): String = when (error) {
    is TrainingInputError -> error.messageForUser
    is TrainingChanged -> "训练记录已变化，请核对最新记录后重试。"
    else -> "本机训练记录或文件操作失败，请重试。"
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
internal fun TrainingScreen(
    repository: TrainingRepository, selectedId: String?, selectAthlete: (String?) -> Unit,
    goal: TrainingGoal, selectGoal: (TrainingGoal) -> Unit, back: () -> Unit,
) {
    val resolver = LocalContext.current.contentResolver
    val scope = rememberCoroutineScope()
    var diary by remember(repository) { mutableStateOf<TrainingDiary?>(null) }
    var busy by remember(repository) { mutableStateOf(true) }
    var error by remember(repository) { mutableStateOf<String?>(null) }
    var notice by remember(repository) { mutableStateOf<String?>(null) }
    var newAthlete by remember(repository) { mutableStateOf(false) }
    var editor by remember(repository) { mutableStateOf<TrainingEdit?>(null) }
    var deletion by remember(repository) { mutableStateOf<TrainingDelete?>(null) }
    var importRequest by remember(repository) { mutableStateOf<ImportRequest?>(null) }
    var importPreview by remember(repository) { mutableStateOf<TrainingImport?>(null) }
    var exportConfirm by remember(repository) { mutableStateOf<TrainingAthlete?>(null) }
    var exportBatch by remember(repository) { mutableStateOf<ExportBatch?>(null) }
    var exportRequest by remember(repository) { mutableStateOf<ExportBatch?>(null) }
    var fileFeedback by remember(repository, selectedId) { mutableStateOf<String?>(null) }
    val currentSelectedId by rememberUpdatedState(selectedId)
    val selected = diary?.athletes?.singleOrNull { it.id == selectedId }
    val listState = rememberLazyListState()

    suspend fun load() {
        busy = true
        error = null
        try {
            val loaded = repository.read()
            diary = loaded
            if (repository.demonstration && selectedId == null) selectAthlete(loaded.athletes.firstOrNull()?.id)
        } catch (cancelled: CancellationException) {
            throw cancelled
        } catch (failure: Exception) {
            error = trainingError(failure)
        } finally {
            busy = false
        }
    }
    LaunchedEffect(repository) { load() }

    fun change(action: suspend () -> TrainingDiary, success: String, fileExchange: Boolean = false,
        done: (TrainingDiary) -> Unit = {}) {
        if (busy || !repository.isOpen) return
        busy = true
        notice = null
        error = null
        if (fileExchange) fileFeedback = null
        scope.launch {
            try {
                val updated = action()
                diary = updated
                done(updated)
                if (fileExchange) fileFeedback = success
                else notice = if (repository.demonstration) "演示记录已更新" else success
            } catch (cancelled: CancellationException) {
                throw cancelled
            } catch (failure: Exception) {
                error = trainingError(failure)
                if (fileExchange) fileFeedback = error
                if (failure is TrainingChanged) {
                    try { diary = repository.read() }
                    catch (cancelled: CancellationException) { throw cancelled }
                    catch (_: Exception) { /* Preserve the current form and report the failed change. */ }
                }
            } finally {
                busy = false
            }
        }
    }

    val importPicker = rememberLauncherForActivityResult(ActivityResultContracts.OpenDocument()) { uri: Uri? ->
        val request = importRequest
        importRequest = null
        if (request == null || uri == null || !repository.isOpen) {
            if (request != null && uri == null) fileFeedback = "导入已取消。"
            busy = false
            return@rememberLauncherForActivityResult
        }
        scope.launch {
            try {
                val preview = withContext(Dispatchers.IO) {
                    repository.requireOpen()
                    val bytes = resolver.openInputStream(uri)?.use(::readTrainingBytes) ?: throw IOException()
                    val exchange = decodeTraining(bytes, request.athlete.nickname)
                    prepareTrainingImport(request.diary, request.athlete.id, exchange)
                }
                repository.requireOpen()
                importPreview = preview
            } catch (cancelled: CancellationException) {
                throw cancelled
            } catch (failure: Exception) {
                fileFeedback = trainingError(failure)
            } finally {
                busy = false
            }
        }
    }
    fun stopExport(batch: ExportBatch, reason: String) {
        if (exportBatch !== batch) return
        exportBatch = null
        exportRequest = null
        busy = false
        fileFeedback = "$reason 已保存 ${batch.saved}/${batch.files.size} 份。"
    }

    LaunchedEffect(selectedId) {
        val batch = exportBatch
        if (batch != null && batch.athleteId != selectedId && exportRequest == null && !busy) {
            stopExport(batch, "训练者已切换，导出已取消。")
        }
    }

    val exportPicker = rememberLauncherForActivityResult(ActivityResultContracts.CreateDocument("application/json")) { uri: Uri? ->
        val request = exportRequest
        exportRequest = null
        if (request == null || exportBatch !== request) return@rememberLauncherForActivityResult
        if (uri == null || !repository.isOpen || currentSelectedId != request.athleteId) {
            stopExport(request, "导出已取消。")
            return@rememberLauncherForActivityResult
        }
        scope.launch {
            try {
                withContext(Dispatchers.IO) {
                    val bytes = request.files[request.saved]
                    ensureActive()
                    repository.requireOpen()
                    if (currentSelectedId != request.athleteId) throw TrainingChanged()
                    val stream = resolver.openOutputStream(uri, "wt") ?: throw IOException()
                    stream.use {
                        repository.requireOpen()
                        ensureActive()
                        if (currentSelectedId != request.athleteId) throw TrainingChanged()
                        it.write(bytes)
                    }
                }
                repository.requireOpen()
                if (currentSelectedId != request.athleteId || exportBatch !== request) {
                    stopExport(request, "导出已取消。")
                    return@launch
                }
                val next = request.copy(saved = request.saved + 1)
                if (next.saved == next.files.size) {
                    exportBatch = null
                    fileFeedback = "已完成全部 ${next.files.size} 份训练 JSON 导出。"
                } else {
                    exportBatch = next
                    fileFeedback = "已保存 ${next.saved}/${next.files.size} 份，可继续保存下一份。"
                }
            } catch (cancelled: CancellationException) {
                stopExport(request, "导出已取消。")
                throw cancelled
            } catch (failure: Exception) {
                stopExport(request, "第 ${request.nextNumber} 份保存失败，已停止后续导出。")
            } finally {
                busy = false
            }
        }
    }

    fun saveExportPart(batch: ExportBatch) {
        if (busy || exportBatch !== batch) return
        if (!repository.isOpen || repository.demonstration || currentSelectedId != batch.athleteId) {
            stopExport(batch, "导出已取消。")
            return
        }
        fileFeedback = "正在保存第 ${batch.nextNumber}/${batch.files.size} 份…"
        exportRequest = batch
        busy = true
        try { exportPicker.launch(batch.fileName) }
        catch (_: Exception) { stopExport(batch, "无法打开另存文件选择器。") }
    }

    fun prepareExport(athlete: TrainingAthlete) {
        if (busy || !repository.isOpen || repository.demonstration || currentSelectedId != athlete.id) return
        exportConfirm = null
        notice = null
        error = null
        fileFeedback = "正在准备导出文件…"
        busy = true
        scope.launch {
            val files = try {
                withContext(Dispatchers.IO) {
                    repository.requireOpen()
                    prepareTrainingExport(athlete)
                }
            } catch (cancelled: CancellationException) {
                throw cancelled
            } catch (failure: Exception) {
                fileFeedback = trainingError(failure)
                return@launch
            } finally {
                busy = false
            }
            if (!repository.isOpen || currentSelectedId != athlete.id) return@launch
            val batch = ExportBatch(athlete.id, files)
            exportBatch = batch
            if (files.size == 1) saveExportPart(batch)
            else fileFeedback = "训练记录超过单份上限，需分 ${files.size} 份导出。"
        }
    }

    Scaffold(topBar = {
        TopAppBar(title = { Text("训练记录") },
            navigationIcon = { IconButton(back) { Icon(Icons.AutoMirrored.Filled.ArrowBack, "返回我的") } },
            actions = {
                if (selected != null && !repository.demonstration) TextButton({
                    // The status and trainer items precede the single file exchange card.
                    scope.launch { listState.scrollToItem(2) }
                }) { Text("文件交换") }
            })
    }) { padding ->
        LazyColumn(Modifier.fillMaxSize().padding(padding).imePadding(), state = listState, contentPadding = PaddingValues(16.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp)) {
            item {
                if (repository.demonstration) Text("演示记录 · 仅本次体验", color = CourtGreen,
                    style = MaterialTheme.typography.titleMedium, fontWeight = FontWeight.Bold)
                else Text(TRAINING_RETENTION, color = Muted, style = MaterialTheme.typography.bodySmall)
                error?.let { Text(it, color = MaterialTheme.colorScheme.error) }
                notice?.let { Text(it, color = CourtGreen) }
                if (busy) LinearProgressIndicator(Modifier.fillMaxWidth())
            }
            if (diary == null) {
                if (!busy) item { MessageCard("暂时无法读取本机训练记录。", "重试") { scope.launch { load() } } }
            } else {
                item {
                    Card(Modifier.fillMaxWidth()) {
                        Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                            Text("当前训练者", style = MaterialTheme.typography.titleMedium)
                            Text("训练昵称仅用于手动记录，不代表已确认比赛中的选手身份。", color = Muted,
                                style = MaterialTheme.typography.bodySmall)
                            var choosing by remember { mutableStateOf(false) }
                            Box {
                                OutlinedButton({ choosing = true }, Modifier.fillMaxWidth(),
                                    enabled = !busy && diary?.athletes?.isNotEmpty() == true) {
                                    Text(selected?.nickname ?: "选择训练者", maxLines = 1, overflow = TextOverflow.Ellipsis)
                                }
                                DropdownMenu(choosing, { choosing = false }) {
                                    diary?.athletes.orEmpty().forEach { athlete ->
                                        DropdownMenuItem(text = { Text(athlete.nickname) }, onClick = {
                                            selectAthlete(athlete.id)
                                            choosing = false
                                            notice = null
                                            error = null
                                        })
                                    }
                                }
                            }
                            TextButton({ newAthlete = true; error = null }, enabled = !busy) { Text("新建训练者") }
                            if (selected == null) Text("先新建或选择一位训练者。", color = Muted)
                        }
                    }
                }
                if (selected != null) {
                    val athlete = selected
                    val history = athlete.history(goal)
                    val progress = athlete.progress(goal)
                    item {
                        OutlinedCard(Modifier.fillMaxWidth()) {
                            Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                                Text("文件交换", style = MaterialTheme.typography.titleMedium)
                                if (repository.demonstration) {
                                    Text("演示记录仅在本次会话中使用，文件导入与导出不可用。", color = Muted)
                                } else {
                                    Text("全部目标 ${athlete.rows.count { it.kind == "practice" }} 条 · 当前目标 ${history.size} 条",
                                        style = MaterialTheme.typography.labelLarge, color = CourtGreen)
                                    Text("导入导出范围为当前训练者的全部训练目标。", color = Muted,
                                        style = MaterialTheme.typography.bodySmall)
                                    Text("训练自记仅在本机保存。Web 端须先确认选手身份，选手名与训练昵称需完全一致，且不能为“对手”。文件交换仅包含训练自记。",
                                        color = Muted, style = MaterialTheme.typography.bodySmall)
                                    Text("BBA-drills-v1 JSON · 每份最多 1,000,000 字节，超限分批导出。",
                                        color = Muted, style = MaterialTheme.typography.bodySmall)
                                    fileFeedback?.let { Text(it, color = Muted, style = MaterialTheme.typography.bodyMedium) }
                                    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                                        OutlinedButton({
                                            importRequest = ImportRequest(requireNotNull(diary), athlete)
                                            error = null
                                            notice = null
                                            fileFeedback = null
                                            busy = true
                                            try { importPicker.launch(arrayOf("application/json", "text/*", "application/octet-stream")) }
                                            catch (_: Exception) {
                                                importRequest = null
                                                busy = false
                                                fileFeedback = "无法打开文件选择器。"
                                            }
                                        }, Modifier.weight(1f), enabled = !busy) { Text("导入 JSON") }
                                        OutlinedButton({ exportConfirm = athlete; error = null }, Modifier.weight(1f),
                                            enabled = !busy) { Text("导出 JSON") }
                                    }
                                }
                            }
                        }
                    }
                    item {
                        Text("训练目标", style = MaterialTheme.typography.titleMedium)
                        TrainingGoalPicker(goal, !busy, selectGoal)
                        Card(Modifier.fillMaxWidth()) {
                            Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                                Text(goal.title, style = MaterialTheme.typography.titleMedium, color = CourtGreen)
                                Text(goal.hint)
                                Text("达标条件 · ${goal.criterion}", fontWeight = FontWeight.SemiBold)
                            }
                        }
                    }
                    item {
                        OutlinedCard(Modifier.fillMaxWidth()) {
                            Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(5.dp)) {
                                Text("最近训练达成率", style = MaterialTheme.typography.titleMedium)
                                val latest = progress.latest
                                val previous = progress.previous
                                if (latest == null) Text("还没有该目标的训练记录。", color = Muted)
                                else {
                                    Text("${latest.percent}% · ${latest.success} / ${latest.total}",
                                        style = MaterialTheme.typography.headlineSmall, color = CourtGreen)
                                    Text("${latest.day} · ${latest.scene}", color = Muted)
                                    if (previous != null) {
                                        val points = requireNotNull(progress.points)
                                        val difference = when {
                                            points > 0 -> "增加 $points 个百分点"
                                            points < 0 -> "减少 ${-points} 个百分点"
                                            else -> "变化 0 个百分点"
                                        }
                                        Text("${previous.percent}% → ${latest.percent}% · $difference")
                                        if (previous.scene != latest.scene) Text("两次训练场景不同，比较时请留意条件差异。",
                                            color = Muted, style = MaterialTheme.typography.bodySmall)
                                    } else Text("再记录一次相同目标的训练即可比较。", color = Muted)
                                }
                                Text(if (repository.demonstration) "演示达成率来自临时训练自记。"
                                    else "本页达成率来自手动记录。标注比赛数据见“我的 → 比赛基线”，个人比赛数据见符合条件的双端报告“回合复盘 → 用本场练习”。",
                                    style = MaterialTheme.typography.bodySmall, color = Muted)
                            }
                        }
                    }
                    item {
                        Button({ editor = TrainingEdit(athlete.id, goal); error = null }, Modifier.fillMaxWidth(),
                            enabled = !busy) { Text("记录一次训练") }
                        Text("历史记录 · ${goal.title}", style = MaterialTheme.typography.titleMedium)
                        if (history.isEmpty()) Text("记录第一次训练后会在这里显示。", color = Muted)
                    }
                    items(history, key = { it.id }) { row ->
                        OutlinedCard(Modifier.fillMaxWidth()) {
                            Column(Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                                Text(row.day, color = Muted, style = MaterialTheme.typography.labelMedium)
                                Text(row.scene, style = MaterialTheme.typography.titleMedium)
                                Text("达成 ${row.success} / ${row.total} · ${row.percent}%")
                                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                                    TextButton({ editor = TrainingEdit(athlete.id, goal, row); error = null },
                                        enabled = !busy) { Text("修改") }
                                    TextButton({ deletion = TrainingDelete(athlete, row); error = null },
                                        enabled = !busy) { Text("删除") }
                                }
                            }
                        }
                    }
                    item {
                        HorizontalDivider(Modifier.padding(vertical = 8.dp))
                        TextButton({ deletion = TrainingDelete(athlete); error = null },
                            enabled = !busy && athlete.rows.isNotEmpty()) {
                            Text("删除该训练者的本机记录", color = if (athlete.rows.isNotEmpty()) MaterialTheme.colorScheme.error else Muted)
                        }
                    }
                }
            }
        }
    }

    if (newAthlete) {
        var nickname by remember { mutableStateOf("") }
        AlertDialog(onDismissRequest = { if (!busy) newAthlete = false }, title = { Text("新建训练者") },
            text = {
                Column(Modifier.verticalScroll(rememberScrollState()), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    OutlinedTextField(nickname, { nickname = it }, label = { Text("训练昵称") }, singleLine = true,
                        enabled = !busy, modifier = Modifier.fillMaxWidth())
                    Text("仅用于手动记录，不代表比赛中已确认的选手身份。", color = Muted)
                    if (!repository.demonstration) Text(TRAINING_RETENTION, color = Muted)
                    error?.let { Text(it, color = MaterialTheme.colorScheme.error) }
                }
            },
            confirmButton = {
                TextButton({
                    val revision = requireNotNull(diary).revision
                    change({ repository.update(revision) { it.newAthlete(nickname) } }, "训练者已保存。") {
                        selectAthlete(it.athletes.last().id)
                        newAthlete = false
                    }
                }, enabled = !busy && nickname.isNotBlank()) { Text("保存") }
            },
            dismissButton = { TextButton({ newAthlete = false }, enabled = !busy) { Text("取消") } })
    }

    editor?.let { edit ->
        val athlete = diary?.athletes?.singleOrNull { it.id == edit.athleteId }
        if (athlete != null) key(edit) {
            TrainingEditor(athlete.nickname, edit, repository.demonstration, busy, error,
                dismiss = { editor = null; error = null }, save = { draft ->
                    val revision = requireNotNull(diary).revision
                    change({ repository.update(revision) { it.savePractice(athlete.id, edit.row?.id, draft) } }, "训练记录已保存。") {
                        selectGoal(draft.goal)
                        editor = null
                    }
                })
        }
    }

    deletion?.let { target ->
        AlertDialog(onDismissRequest = { if (!busy) deletion = null },
            title = { Text(if (target.row == null) "删除训练者的本机记录？" else "删除这条训练记录？") },
            text = {
                Column {
                    Text(if (target.row == null) "训练者 ${target.athlete.nickname} · ${target.athlete.rows.size} 条记录。确认后删除该训练者全部目标的自记，保留昵称。"
                    else "${target.athlete.nickname} · ${target.row.day} · ${target.row.scene}")
                    error?.let { Text(it, color = MaterialTheme.colorScheme.error) }
                }
            }, confirmButton = {
                TextButton({
                    val revision = requireNotNull(diary).revision
                    change({ repository.update(revision) { current ->
                        current.deletePractices(target.athlete, target.row?.id)
                    } }, "本机记录已删除。") { deletion = null }
                }, enabled = !busy) { Text("确认删除", color = MaterialTheme.colorScheme.error) }
            }, dismissButton = { TextButton({ deletion = null; error = null }, enabled = !busy) { Text("取消") } })
    }

    importPreview?.let { plan ->
        fun cancelImport() { importPreview = null; error = null; fileFeedback = "导入已取消。" }
        AlertDialog(onDismissRequest = { if (!busy) cancelImport() }, title = { Text("确认导入训练记录") },
            text = {
                Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
                    Text("即将导入给 ${plan.player}")
                    Text("新增 ${plan.additions.size} 条 · 重复 ${plan.duplicates} 条")
                    Text("同 ID 内容冲突 ${plan.conflicts} 条 · 跳过比赛基线 ${plan.skippedMatches} 条")
                    if (plan.conflicts > 0) Text("冲突记录将跳过，保留原有内容。", color = Muted)
                    Text("文件交换只导入训练自记。比赛基线可单独查看。", color = Muted)
                    if (plan.additions.isEmpty()) Text("没有可新增的训练自记，原数据保持不变。", color = Muted)
                    error?.let { Text(it, color = MaterialTheme.colorScheme.error) }
                }
            },
            confirmButton = {
                TextButton({
                    if (plan.additions.isEmpty()) {
                        importPreview = null
                        fileFeedback = "没有新增训练自记，重复 ${plan.duplicates} 条，跳过比赛基线 ${plan.skippedMatches} 条。"
                    } else change({ repository.applyImport(plan) }, "已导入 ${plan.additions.size} 条训练自记。",
                        fileExchange = true) { importPreview = null }
                }, enabled = !busy && selectedId == plan.athleteId) { Text(if (plan.additions.isEmpty()) "关闭" else "确认导入") }
            }, dismissButton = { TextButton(::cancelImport, enabled = !busy) { Text("取消") } })
    }

    exportConfirm?.let { athlete ->
        AlertDialog(onDismissRequest = { exportConfirm = null }, title = { Text("导出训练 JSON") },
            text = { Text("将导出 ${athlete.nickname} 的 ${athlete.rows.count { it.kind == "practice" }} 条训练自记。文件包含训练昵称和场景，超出单份上限时会分批保存。") },
            confirmButton = {
                TextButton({ prepareExport(athlete) }, enabled = !busy) { Text("继续导出") }
            }, dismissButton = { TextButton({ exportConfirm = null }) { Text("取消") } })
    }

    exportBatch?.takeIf { it.files.size > 1 && !busy }?.let { batch ->
        AlertDialog(onDismissRequest = { stopExport(batch, "已取消剩余导出。") },
            title = { Text("训练记录需分批导出") },
            text = { Text("共 ${batch.files.size} 份，已保存 ${batch.saved}/${batch.files.size} 份。每份均为可独立导入的标准训练 JSON，请依次选择保存位置。") },
            confirmButton = { TextButton({ saveExportPart(batch) }) {
                Text("保存第 ${batch.nextNumber}/${batch.files.size} 份")
            } },
            dismissButton = { TextButton({ stopExport(batch, "已取消剩余导出。") }) { Text("取消导出") } })
    }
}

@Composable
private fun TrainingGoalPicker(goal: TrainingGoal, enabled: Boolean, select: (TrainingGoal) -> Unit) {
    Row(Modifier.horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
        TrainingGoal.entries.forEach {
            FilterChip(selected = goal == it, onClick = { select(it) }, enabled = enabled, label = { Text(it.title) })
        }
    }
}

@Composable
private fun TrainingEditor(
    nickname: String, edit: TrainingEdit, demonstration: Boolean, busy: Boolean, error: String?,
    dismiss: () -> Unit, save: (TrainingDraft) -> Unit,
) {
    var draft by remember { mutableStateOf(edit.row?.let { TrainingDraft.from(it) } ?: TrainingDraft(edit.goal)) }
    val valid = draft.row(nickname, "validation") != null
    AlertDialog(onDismissRequest = { if (!busy) dismiss() },
        title = { Text(if (edit.row == null) "记录一次训练" else "修改训练记录") },
        text = {
            Column(Modifier.verticalScroll(rememberScrollState()), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                Text(nickname, style = MaterialTheme.typography.titleMedium)
                TrainingGoalPicker(draft.goal, !busy) { draft = draft.copy(goal = it) }
                Text(draft.goal.criterion, color = Muted, style = MaterialTheme.typography.bodySmall)
                OutlinedTextField(draft.day, { draft = draft.copy(day = it) }, Modifier.fillMaxWidth(), singleLine = true,
                    enabled = !busy, label = { Text("日期 yyyy-MM-dd") }, isError = !validTrainingDay(draft.day.trim()))
                OutlinedTextField(draft.scene, { draft = draft.copy(scene = it) }, Modifier.fillMaxWidth(),
                    enabled = !busy, label = { Text("训练场景（必填）") }, maxLines = 3,
                    supportingText = { Text("${draft.scene.trim().length}/140") },
                    isError = draft.scene.trim().length > 140)
                OutlinedTextField(draft.total, { draft = draft.copy(total = it) }, Modifier.fillMaxWidth(),
                    enabled = !busy, singleLine = true, label = { Text("尝试次数") },
                    keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number))
                OutlinedTextField(draft.success, { draft = draft.copy(success = it) }, Modifier.fillMaxWidth(),
                    enabled = !busy, singleLine = true, label = { Text("达成次数") },
                    keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number),
                    supportingText = { Text("0 至尝试次数的整数") })
                if (!demonstration) Text(TRAINING_RETENTION, color = Muted, style = MaterialTheme.typography.bodySmall)
                error?.let { Text(it, color = MaterialTheme.colorScheme.error) }
            }
        },
        confirmButton = { TextButton({ save(draft) }, enabled = valid && !busy) { Text(if (busy) "保存中" else "保存") } },
        dismissButton = { TextButton(dismiss, enabled = !busy) { Text("取消") } })
}
