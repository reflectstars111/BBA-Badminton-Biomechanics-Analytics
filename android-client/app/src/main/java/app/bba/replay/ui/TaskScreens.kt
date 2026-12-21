package app.bba.replay.ui

import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.Alignment
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.compose.LocalLifecycleOwner
import androidx.lifecycle.repeatOnLifecycle
import app.bba.replay.data.*
import java.time.Instant
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import kotlinx.coroutines.*

@OptIn(ExperimentalMaterial3Api::class)
@Composable
internal fun FlowPage(title: String, mock: Boolean, back: () -> Unit, content: @Composable ColumnScope.() -> Unit) {
    Scaffold(topBar = {
        TopAppBar(
            title = { Text(title) },
            navigationIcon = { IconButton(back) { Icon(Icons.AutoMirrored.Filled.ArrowBack, "返回") } },
            actions = { if (mock) MockLabel(Modifier.padding(end = 16.dp)) },
        )
    }) { padding ->
        Column(Modifier.fillMaxSize().padding(padding).verticalScroll(rememberScrollState()).padding(16.dp),
            verticalArrangement = Arrangement.spacedBy(8.dp), content = content)
    }
}

@Composable
internal fun TaskHistory(
    repository: WorkflowRepository,
    coordinator: SubmissionCoordinator,
    onLatest: (TaskSubmission?) -> Unit = {},
    open: (String) -> Unit,
) {
    var tasks by remember { mutableStateOf(emptyList<AnalysisTask>()) }
    var cursor by remember { mutableStateOf<String?>(null) }
    var latest by remember { mutableStateOf<TaskSubmission?>(null) }
    var loading by remember { mutableStateOf(false) }
    var resuming by remember { mutableStateOf(false) }
    var issue by remember { mutableStateOf<String?>(null) }
    var conflictToAbandon by remember { mutableStateOf<String?>(null) }
    val scope = rememberCoroutineScope()

    suspend fun refresh(first: Boolean) {
        if (loading) return
        loading = true
        issue = null
        try {
            if (first) { latest = coordinator.latest(); onLatest(latest) }
            val page = repository.history(if (first) null else cursor)
            tasks = (if (first) page.items else tasks + page.items).distinctBy(AnalysisTask::id)
            cursor = page.cursor
        } catch (cancelled: CancellationException) {
            throw cancelled
        } catch (error: Exception) {
            issue = failureText(error)
        } finally {
            loading = false
        }
    }

    LaunchedEffect(repository) { refresh(true) }
    TaskHistoryContent(tasks, cursor, latest, loading, resuming, issue, open,
        refresh = { scope.launch { refresh(true) } },
        more = { scope.launch { refresh(false) } },
        resume = {
            resuming = true
            issue = null
            scope.launch {
                try {
                    val task = coordinator.resume()
                    latest = coordinator.latest()
                    onLatest(latest)
                    if (task != null) open(task.id)
                } catch (cancelled: CancellationException) {
                    throw cancelled
                } catch (error: Exception) {
                    latest = coordinator.latest()
                    onLatest(latest)
                    issue = failureText(error)
                } finally {
                    resuming = false
                }
            }
        }, abandonConflict = { conflictToAbandon = latest?.takeIf { it.conflict && it.analysisId == null }?.key })
    conflictToAbandon?.let { key ->
        AlertDialog(onDismissRequest = { conflictToAbandon = null }, title = { Text("放弃冲突的提交记录？") },
            text = { Text("请先核对比赛历史。确认放弃只清除这条冲突的本机记录，不会修改服务器任务。") },
            confirmButton = { TextButton({
                conflictToAbandon = null
                resuming = true
                scope.launch {
                    try {
                        if (!coordinator.abandonConflict(key)) issue = "提交记录已变化，请重新核对历史。"
                        else issue = null
                        latest = coordinator.latest()
                        onLatest(latest)
                    } catch (cancelled: CancellationException) { throw cancelled }
                    catch (error: Exception) { issue = failureText(error) }
                    finally { resuming = false }
                }
            }) { Text("已核对，确认放弃") } },
            dismissButton = { TextButton({ conflictToAbandon = null }) { Text("取消") } })
    }
}

@Composable
internal fun TaskHistoryContent(
    tasks: List<AnalysisTask>, cursor: String?, latest: TaskSubmission?, loading: Boolean, resuming: Boolean,
    issue: String?, open: (String) -> Unit, refresh: () -> Unit, more: () -> Unit, resume: () -> Unit,
    abandonConflict: () -> Unit = {},
) {
    Row {
        Text("比赛历史", Modifier.weight(1f), style = MaterialTheme.typography.titleLarge)
        TextButton(refresh, enabled = !loading && !resuming) { Text("刷新历史") }
    }
    latest?.let { saved ->
        if (saved.conflict && saved.analysisId == null) {
            MessageCard("待确认提交发生幂等冲突。请刷新并核对历史任务，再决定是否放弃本机冲突记录。")
            BbaOutlinedButton(abandonConflict, enabled = !loading && !resuming) { Text("放弃冲突记录") }
        } else if (saved.analysisId == null || tasks.none { it.id == saved.analysisId }) {
            Button(
                { saved.analysisId?.let(open) ?: resume() },
                enabled = !resuming && !loading, modifier = Modifier.fillMaxWidth(),
            ) { Text(if (saved.analysisId == null) "恢复未确认的提交" else "查看最近任务") }
        }
    }
    if (loading || resuming) LinearProgressIndicator(Modifier.fillMaxWidth())
    issue?.let { MessageCard(it) }
    if (tasks.isEmpty() && !loading && issue == null) Text("暂无比赛任务。", color = Muted)
    tasks.forEach { task ->
        OutlinedCard(onClick = { open(task.id) }, modifier = Modifier.fillMaxWidth(),
            colors = CardDefaults.outlinedCardColors(containerColor = MaterialTheme.colorScheme.surfaceContainerLow)) {
            Column(Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    Text(task.fileName?.takeIf(String::isNotBlank) ?: task.id, Modifier.weight(1f),
                        style = MaterialTheme.typography.titleMedium, maxLines = 2, overflow = TextOverflow.Ellipsis)
                    TaskStatusLabel(task.status)
                }
                task.createdAt?.let { time ->
                    Text(Instant.ofEpochSecond(time).atZone(ZoneId.systemDefault()).format(DATE),
                        color = Muted, style = MaterialTheme.typography.bodySmall)
                }
            }
        }
    }
    if (cursor != null) BbaOutlinedButton(more, enabled = !loading) { Text("加载更多") }
}

@Composable
internal fun TaskDetailScreen(
    id: String,
    repository: WorkflowRepository,
    coordinator: SubmissionCoordinator,
    mock: Boolean,
    back: () -> Unit,
    openReport: () -> Unit,
    openImport: () -> Unit,
    recoverCalibration: () -> Unit,
    replaceTask: (String) -> Unit,
) {
    val owner = LocalLifecycleOwner.current
    val scope = rememberCoroutineScope()
    var task by remember(id) { mutableStateOf<AnalysisTask?>(null) }
    var issue by remember(id) { mutableStateOf<String?>(null) }
    var request by remember(id) { mutableIntStateOf(0) }
    var retry by remember(id) { mutableStateOf(false) }
    var retryError by remember(id) { mutableStateOf<String?>(null) }
    var creating by remember(id) { mutableStateOf(false) }
    var parameters by remember(id) { mutableStateOf<AnalysisRequest?>(null) }
    var pollBlocked by remember(id, request) { mutableStateOf(false) }

    LaunchedEffect(id, request, owner, creating) {
        if (!creating) owner.lifecycle.repeatOnLifecycle(Lifecycle.State.STARTED) {
            if (pollBlocked) return@repeatOnLifecycle
            var delayMs = 2000L
            while (true) {
                val received = try {
                    repository.task(id).also {
                        task = it
                        issue = null
                        delayMs = 2000
                    }
                } catch (cancelled: CancellationException) {
                    throw cancelled
                } catch (error: Exception) {
                    issue = failureText(error)
                    if (!shouldPollAfterFailure(error)) { pollBlocked = true; break }
                    val wait = (error as? ApiFailure)?.retryAfterSeconds
                        ?.coerceIn(1, 300)?.times(1000) ?: delayMs
                    delay(wait)
                    delayMs = (delayMs * 2).coerceAtMost(30_000)
                    continue
                }
                if (!received.active) {
                    parameters = received.parameters ?: coordinator.latest()?.takeIf { it.analysisId == id }?.request
                    break
                }
                delay(delayMs)
            }
        }
    }
    TaskDetailContent(id, task, parameters, issue, retryError, creating, mock, back,
        openReport, openImport, recoverCalibration, retry = { retry = true }, refresh = { request++ })

    val body = parameters
    if (retry && body != null) AlertDialog(
        onDismissRequest = { retry = false },
        title = { Text("重新分析") },
        text = { Text("将使用原素材和标定参数创建一次新的分析。") },
        confirmButton = {
            Button({
                retry = false
                creating = true
                retryError = null
                scope.launch {
                    try {
                        replaceTask(coordinator.submit(body, restartFrom = id).id)
                    } catch (cancelled: CancellationException) {
                        throw cancelled
                    } catch (error: Exception) {
                        retryError = failureText(error)
                    } finally {
                        creating = false
                    }
                }
            }) { Text("确认重新分析") }
        },
        dismissButton = { TextButton({ retry = false }) { Text("取消") } },
    )
}

@Composable
internal fun TaskDetailContent(
    id: String, state: AnalysisTask?, parameters: AnalysisRequest?, issue: String?, retryError: String?,
    creating: Boolean, mock: Boolean, back: () -> Unit, openReport: () -> Unit, openImport: () -> Unit,
    recoverCalibration: () -> Unit, retry: () -> Unit, refresh: () -> Unit,
) {
    FlowPage("任务详情", mock, back) {
        Text(state?.fileName?.takeIf(String::isNotBlank) ?: id, style = MaterialTheme.typography.headlineSmall)
        if (state == null && issue == null) LinearProgressIndicator(Modifier.fillMaxWidth())
        if (state != null) {
            Card(colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surfaceContainer)) {
                Column(Modifier.fillMaxWidth().padding(16.dp), verticalArrangement = Arrangement.spacedBy(9.dp)) {
                    TaskStatusLabel(state.status)
                    activeStageLabel(state)?.let { Text(it, style = MaterialTheme.typography.titleLarge) }
                    val percent = state.progress?.takeIf { it.isFinite() && it in 0.0..100.0 }
                    if (state.active && percent != null) {
                        Text("${percent.toInt()}%", style = MaterialTheme.typography.headlineLarge,
                            fontWeight = FontWeight.SemiBold, color = CourtGreen)
                        LinearProgressIndicator({ (percent / 100).toFloat() }, Modifier.fillMaxWidth())
                        if (percent >= 99) Text("等待服务器完成校验与报告整理。", color = Muted)
                    } else if (state.active) {
                        LinearProgressIndicator(Modifier.fillMaxWidth())
                        if (state.status == "running") Text("进度待服务端更新", color = Muted)
                    }
                    if (state.status == "running") {
                        Text(state.etaSeconds?.takeIf { it >= 0 }?.let {
                            if (it >= 60) "预计剩余 ${it / 60} 分 ${it % 60} 秒" else "预计剩余 $it 秒"
                        } ?: "剩余时间正在估算", color = Muted)
                    }
                }
            }
            state.reason?.takeIf(String::isNotBlank)?.let { MessageCard(it) }
            if (state.canOpenReport) Button(openReport, Modifier.fillMaxWidth()) { Text("查看报告") }
            if (state.status == "rejected") {
                if (state.calibrationRecovery(parameters) != null) {
                    Button(recoverCalibration, Modifier.fillMaxWidth()) { Text("返回标定并修正") }
                } else {
                    Text("该任务没有可恢复的标定参数，请重新选择录像。", color = Muted)
                }
                BbaOutlinedButton(openImport) { Text("重新选片并标定") }
            }
            if (state.status == "empty") {
                BbaOutlinedButton(openImport) { Text("更换录像") }
            }
            if (state.status == "failed") {
                if (parameters != null) BbaOutlinedButton(retry, enabled = !creating) { Text("重新分析") }
                else BbaOutlinedButton(openImport) { Text("新建分析") }
            }
        }
        issue?.let { MessageCard(it) }
        retryError?.let { MessageCard(it) }
        if (state?.active == true) Text("可返回比赛历史，稍后查看服务端任务进度。", color = Muted)
        BbaOutlinedButton(back, Modifier.fillMaxWidth(), enabled = !creating) { Text("返回比赛历史") }
        TextButton(refresh, enabled = !creating) { Text("刷新任务") }
    }
}

internal fun shouldPollAfterFailure(error: Exception): Boolean = when (error) {
    is ApiFailure -> error.retryable != false && (error.status == 429 || error.status >= 500)
    is ProtocolFailure -> false
    is java.io.IOException -> true
    else -> false
}

@Composable
private fun TaskStatusLabel(status: String) {
    val color = when (status) {
        "success", "running" -> CourtGreen
        "failed" -> MaterialTheme.colorScheme.error
        "partial", "rejected", "empty", "queued" -> MaterialTheme.colorScheme.tertiary
        else -> Muted
    }
    val background = when (status) {
        "success", "running" -> MaterialTheme.colorScheme.primaryContainer
        "failed" -> MaterialTheme.colorScheme.errorContainer
        "partial", "rejected", "empty", "queued" -> MaterialTheme.colorScheme.tertiaryContainer
        else -> MaterialTheme.colorScheme.surfaceContainerHighest
    }
    Surface(color = background, shape = MaterialTheme.shapes.small) {
        Text(taskStatus(status), Modifier.padding(horizontal = 8.dp, vertical = 5.dp),
            style = MaterialTheme.typography.labelMedium, color = color)
    }
}

internal fun taskStatus(status: String): String = when (status) {
    "queued" -> "排队中"
    "running" -> "分析中"
    "success" -> "分析完成"
    "partial" -> "部分结果可用"
    "empty" -> "未找到可分析内容"
    "rejected" -> "未通过质量检查"
    "failed" -> "分析失败"
    else -> "等待状态更新"
}

internal fun activeStageLabel(task: AnalysisTask): String? = when (task.status) {
    "queued" -> "等待服务器调度"
    "running" -> stageLabel(task.stage)
    else -> null
}

internal fun stageLabel(stage: String?): String = when (stage) {
    "upload", "transcode" -> "准备视频"
    "main_view" -> "识别比赛主视角"
    "court", "calibration", "court_calibration" -> "标定球场"
    "segments", "segment", "rally_segmentation" -> "切分回合"
    "pose", "player", "player_tracking" -> "追踪球员"
    "shuttle", "shuttle_tracking" -> "追踪羽毛球"
    "trajectory_smoothing" -> "平滑运动轨迹"
    "visualization" -> "绘制分析图表"
    "tactical_analysis" -> "分析战术"
    "biomechanics_analysis" -> "分析击球动作"
    "shuttle_reconstruction_3d" -> "重建羽毛球三维轨迹"
    "demo_rendering" -> "生成分析视频"
    "report", "coach" -> "生成分析报告"
    else -> "正在处理比赛"
}

private val DATE = DateTimeFormatter.ofPattern("yyyy-MM-dd HH:mm")
