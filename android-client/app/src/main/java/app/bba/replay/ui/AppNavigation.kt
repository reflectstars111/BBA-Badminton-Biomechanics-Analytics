package app.bba.replay.ui

import android.app.Activity
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.ScrollState
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Home
import androidx.compose.material.icons.filled.Person
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.navigation.NavGraph.Companion.findStartDestination
import android.net.Uri
import androidx.navigation.NavType
import androidx.navigation.compose.NavHost
import androidx.navigation.compose.composable
import androidx.navigation.compose.currentBackStackEntryAsState
import androidx.navigation.compose.rememberNavController
import androidx.navigation.navArgument
import app.bba.replay.BuildConfig
import app.bba.replay.data.*
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.launch
import kotlinx.coroutines.flow.collect

// Owned by the current offline navigation composition, never by account recovery.
internal class DemoReplayHistory private constructor(private val exampleIds: Set<String>) {
    var recent by mutableStateOf<ReportResume?>(null)
        private set

    fun save(snapshot: ReportResume) {
        if (snapshot.taskId in exampleIds) recent = snapshot
    }

    fun resume(id: String): ReportResume? = recent?.takeIf { it.taskId == id && id in exampleIds }

    fun clear(id: String) {
        if (recent?.taskId == id) recent = null
    }

    companion object {
        fun create(mode: RunMode, exampleIds: Set<String>): DemoReplayHistory? =
            if (BuildConfig.DEBUG && mode == RunMode.OFFLINE_DEMO) DemoReplayHistory(exampleIds.toSet()) else null
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
internal fun AppNavigation(
    environment: AppEnvironment,
    activity: Activity,
    coordinator: SubmissionCoordinator?,
    files: AccountFiles?,
    health: Health?,
    username: String?,
    host: String?,
    modes: List<RunMode>,
    switchMode: (RunMode) -> Unit,
    logout: (() -> Unit)?,
    refreshHealth: () -> Unit,
    healthStatus: HealthStatus = HealthStatus.CURRENT,
    training: TrainingRepository? = null,
    sessionNotice: String? = null,
) {
    val workflow = environment.workflow
    val reports = environment.repository
    val annotated = if (environment.mode.isReal) (reports as? RealReportRepository)?.annotatedPractice else null
    val recovery = files?.recovery
    var draft by remember { mutableStateOf(AnalysisDraft(recovery = recovery)) }
    var recent by remember { mutableStateOf<ReportResume?>(null) }
    val demoHistory = remember(environment) {
        DemoReplayHistory.create(environment.mode, environment.localReportExamples.keys)
    }
    var latest by remember { mutableStateOf<TaskSubmission?>(null) }
    var ready by remember { mutableStateOf(files == null) }
    var recoveryError by remember { mutableStateOf<String?>(null) }
    var loadAttempt by remember { mutableIntStateOf(0) }
    var abandon by remember { mutableStateOf(false) }
    val scope = rememberCoroutineScope()
    fun updateLatest(entry: TaskSubmission?) {
        latest = entry
        if (draft.snapshot().wasSubmitted(entry)) draft = AnalysisDraft(recovery = recovery)
    }
    LaunchedEffect(files, loadAttempt) {
        if (recovery != null) try {
            val entry = coordinator?.latest()
            val saved = recovery.draft.read()
            if (saved?.wasSubmitted(entry) == true) recovery.draft.clearIf { it.id == saved.id }
            draft = AnalysisDraft(saved?.takeUnless { it.wasSubmitted(entry) }, recovery)
            latest = entry
            recent = if (environment.mode.isReal) recovery.report.read() else null
            ready = true
        } catch (cancelled: CancellationException) {
            throw cancelled
        } catch (_: Exception) {
            recoveryError = "无法读取本机恢复记录，请重试。"
        }
    }
    if (!ready) {
        Box(Modifier.fillMaxSize().padding(20.dp), contentAlignment = Alignment.Center) {
            if (recoveryError == null) CircularProgressIndicator()
            else Column {
                MessageCard(requireNotNull(recoveryError), "重试") { recoveryError = null; loadAttempt++ }
                logout?.let { TextButton(it) { Text("退出登录") } }
            }
        }
        return
    }
    val currentHealth by rememberUpdatedState(health)
    val currentHealthStatus by rememberUpdatedState(healthStatus)
    LaunchedEffect(recovery, environment.mode) {
        if (environment.mode.isReal && recovery != null) recovery.report.changes.collect {
            try { recent = recovery.report.read() }
            catch (cancelled: CancellationException) { throw cancelled }
            catch (_: Exception) { recoveryError = "无法读取上次复盘记录。" }
        }
    }
    val nav = rememberNavController()
    var openingResume by remember { mutableStateOf<ReportResume?>(null) }
    fun openResume(snapshot: ReportResume) {
        openingResume = snapshot
        nav.navigate("report/${Uri.encode(snapshot.taskId)}?resume=true") { launchSingleTop = true }
    }
    val entry by nav.currentBackStackEntryAsState()
    val route = entry?.destination?.route ?: "matches"
    var trainingAthlete by remember(training) { mutableStateOf<String?>(null) }
    var trainingGoal by remember(training) { mutableStateOf(TrainingGoal.KEEP) }
    val pending = latest?.let { it.analysisId == null } == true
    LaunchedEffect(route) {
        if (route == "matches" && recovery != null) {
            try {
                updateLatest(coordinator?.latest())
            } catch (cancelled: CancellationException) { throw cancelled }
            catch (_: Exception) { recoveryError = "无法读取本机恢复记录，请刷新历史。" }
        }
    }
    fun openImport() {
        scope.launch {
            try {
                val entry = coordinator?.latest()
                updateLatest(entry)
                if ((entry != null && entry.analysisId == null) || draft.touched) {
                    if (route != "matches") nav.popBackStack("matches", false)
                } else {
                    if (!environment.isMock) refreshHealth()
                    nav.navigate("import") { launchSingleTop = true }
                }
            } catch (cancelled: CancellationException) { throw cancelled }
            catch (_: Exception) { recoveryError = "无法读取待确认提交，请刷新历史。" }
        }
    }
    MainTabScaffold(environment, route, onTab = { destination ->
        nav.navigate(destination) {
            popUpTo(nav.graph.findStartDestination().id) { saveState = true }
            restoreState = true
            launchSingleTop = true
        }
    }) { padding ->
        NavHost(nav, "matches", modifier = Modifier.padding(padding)) {
            composable("matches") {
                MatchesScreen(
                    offline = environment.offline,
                    openExample = environment.exampleId?.let { id -> { nav.navigate("report/${Uri.encode(id)}") } },
                    localExamples = environment.localReportExamples.map { (id, title) ->
                        title to { nav.navigate("report/${Uri.encode(id)}") }
                    },
                    newAnalysis = if (workflow == null || pending || draft.touched) null else ::openImport,
                    recoveryContent = {
                        if (environment.mode.isReal && username != null) {
                            Text("当前账号 · $username", color = CourtGreen, style = MaterialTheme.typography.titleSmall)
                            sessionNotice?.let { Text(it, color = Muted, style = MaterialTheme.typography.bodySmall) }
                            logout?.let { TextButton(it) { Text("使用其他账号") } }
                        }
                        if (environment.mode.isReal && recent != null) {
                            Button({
                                scope.launch {
                                    try {
                                        val latest = recovery?.report?.read()
                                        if (nav.currentDestination?.route != "matches") return@launch
                                        if (latest != null) {
                                            recent = latest
                                            openResume(latest)
                                        } else recent = null
                                    } catch (cancelled: CancellationException) { throw cancelled }
                                    catch (_: Exception) { recoveryError = "无法读取上次复盘记录。" }
                                }
                            }, Modifier.fillMaxWidth()) {
                                Text("继续上次复盘")
                            }
                        }
                        if (demoHistory?.recent != null) {
                            Button({
                                val saved = demoHistory.recent
                                if (saved != null) demoHistory.resume(saved.taskId)?.let(::openResume)
                            }, Modifier.fillMaxWidth()) { Text("继续上次复盘（本次演示）") }
                        }
                        if (draft.touched && !pending) {
                            Button({
                                if (!environment.isMock) refreshHealth()
                                nav.navigate(if (draft.upload != null) "court" else "import")
                            }, Modifier.fillMaxWidth()) { Text("继续上次分析") }
                            if (draft.upload != null) Text("已上传录像 · 标定页可修改分析参数。", color = Muted,
                                style = MaterialTheme.typography.bodySmall)
                            if (draft.resume == null) TextButton({ abandon = true }) { Text("放弃分析草稿") }
                            else Text("未完成上传 · 继续分析可恢复服务器确认进度。", color = Muted,
                                style = MaterialTheme.typography.bodySmall)
                        } else if (pending && draft.touched) {
                            Text("请先处理下方待确认的提交，草稿已保留。", color = Muted)
                        } else if (!pending && workflow is RealWorkflowRepository && uploadPolicy(currentHealth).resumable) {
                            TextButton(::openImport) { Text("未完成上传") }
                        }
                        recoveryError?.let { Text(it, color = MaterialTheme.colorScheme.error) }
                    },
                    history = {
                        if (workflow != null && coordinator != null) {
                            TaskHistory(workflow, coordinator, onLatest = ::updateLatest) { id -> nav.navigate("task/${Uri.encode(id)}") }
                        }
                    },
                )
            }
            composable("profile") { ProfileScreen(environment, username, host, modes, switchMode, logout,
                openTraining = training?.let { { nav.navigate("training") { launchSingleTop = true } } },
                sessionNotice = sessionNotice,
                openAnnotatedPractice = annotated?.let { { nav.navigate("annotated-practice") { launchSingleTop = true } } },
                openMatchBaseline = annotated?.let { { nav.navigate("match-baseline") { launchSingleTop = true } } }) }
            if (annotated != null) {
                composable("annotated-practice") { AnnotatedPracticeScreen(annotated) { nav.popBackStack() } }
                composable("match-baseline") { MatchBaselineScreen(annotated) { nav.popBackStack() } }
            }
            if (training != null) composable("training") {
                TrainingScreen(training, trainingAthlete, { trainingAthlete = it }, trainingGoal, { trainingGoal = it },
                    back = { nav.popBackStack() })
            }
            if (workflow != null && coordinator != null && files != null) {
                composable("import") {
                    if (pending) FlowPage("新建分析", environment.isMock, { nav.popBackStack() }) {
                        MessageCard("请先恢复或处理待确认的提交。", "比赛历史") { nav.popBackStack("matches", false) }
                    } else ImportScreen(draft, workflow, files, environment.isMock, host, currentHealth,
                        back = { nav.popBackStack() },
                        next = { nav.navigate("court") { launchSingleTop = true } },
                        healthStatus = currentHealthStatus, refreshHealth = refreshHealth)
                }
                composable("court") {
                    if (pending) FlowPage("球场标定", environment.isMock, { nav.popBackStack() }) {
                        MessageCard("请先恢复或处理待确认的提交。", "比赛历史") { nav.popBackStack("matches", false) }
                    } else CourtScreen(draft, workflow, coordinator, environment.isMock, { nav.popBackStack() },
                        reselect = { nav.navigate("import") { popUpTo("matches") } }) { id ->
                        draft = AnalysisDraft(recovery = recovery)
                        nav.navigate("task/${Uri.encode(id)}") { popUpTo("matches") }
                    }
                }
                composable("court/recover/{id}", arguments = listOf(navArgument("id") { type = NavType.StringType })) {
                    val id = requireNotNull(it.arguments?.getString("id"))
                    RecoverCourtScreen(id, workflow, coordinator, environment.isMock, { nav.popBackStack() },
                        reselect = {
                            if (draft.touched || pending) nav.popBackStack("matches", false)
                            else {
                                if (!environment.isMock) refreshHealth()
                                nav.navigate("import") { popUpTo("matches") }
                            }
                        },
                        openTask = { newId -> nav.navigate("task/${Uri.encode(newId)}") { popUpTo("matches") } })
                }
                composable("task/{id}", arguments = listOf(navArgument("id") { type = NavType.StringType })) {
                    val id = requireNotNull(it.arguments?.getString("id"))
                    TaskDetailScreen(id, workflow, coordinator, environment.isMock,
                        back = { nav.popBackStack() },
                        openReport = { nav.navigate("report/${Uri.encode(id)}") },
                        openImport = ::openImport,
                        recoverCalibration = { nav.navigate("court/recover/${Uri.encode(id)}") },
                        replaceTask = { newId ->
                            nav.navigate("task/${Uri.encode(newId)}") {
                                popUpTo("task/{id}") { inclusive = true }
                            }
                        },
                    )
                }
            }
            composable("report/{id}?resume={resume}", arguments = listOf(
                navArgument("id") { type = NavType.StringType },
                navArgument("resume") { type = NavType.BoolType; defaultValue = false },
            )) { reportEntry ->
                val id = requireNotNull(reportEntry.arguments?.getString("id"))
                val resumeSnapshot = remember(reportEntry) {
                    if (reportEntry.arguments?.getBoolean("resume") == true) {
                        val chosen = openingResume?.takeIf { saved -> saved.taskId == id }
                        if (demoHistory != null) demoHistory.resume(id)?.let { chosen ?: it }
                        else if (environment.mode.isReal) chosen ?: recent?.takeIf { saved -> saved.taskId == id }
                        else null
                    } else null
                }
                ReportScreen(id, reports, environment.mode, activity,
                    restored = resumeSnapshot,
                    personalHistory = workflow?.takeIf { environment.mode.isReal },
                    openRelatedReport = { peer -> nav.navigate("report/${Uri.encode(peer)}") },
                    onResumeSaved = { snapshot, debounceMs ->
                        // A departing destination may still receive an ON_STOP or onDispose callback.
                        // Its explicit back action has already saved the latest selection.
                        if (nav.currentBackStackEntry == reportEntry) {
                            if (demoHistory != null) demoHistory.save(snapshot)
                            else if (environment.mode.isReal) {
                                recovery?.report?.saveAsync(snapshot, debounceMs)
                                recent = snapshot
                            }
                        }
                    },
                    onResumeUnavailable = {
                        if (nav.currentBackStackEntry == reportEntry) {
                            demoHistory?.clear(id)
                            if (environment.mode.isReal) recovery?.report?.clearIf { it.taskId == id }
                        }
                    }) {
                    nav.popBackStack()
                }
            }
        }
    }
    if (abandon) AlertDialog(
        onDismissRequest = { abandon = false }, title = { Text("放弃分析草稿？") },
        text = { Text("清除本机未提交的草稿和录像读取权限。已经上传的素材由服务按保留期限处理。") },
        confirmButton = { TextButton({
            abandon = false
            val id = draft.id
            scope.launch {
                try {
                    val entry = coordinator?.latest()
                    updateLatest(entry)
                    if (entry?.analysisId == null && entry != null) return@launch
                    recovery?.draft?.clearIf { it.id == id }
                    if (draft.id == id) draft = AnalysisDraft(recovery = recovery)
                } catch (cancelled: CancellationException) { throw cancelled }
                catch (_: Exception) { recoveryError = "无法清除分析草稿，请重试。" }
            }
        }) { Text("确认放弃") } },
        dismissButton = { TextButton({ abandon = false }) { Text("取消") } },
    )
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
internal fun MainTabScaffold(
    environment: AppEnvironment, route: String, onTab: (String) -> Unit,
    content: @Composable (PaddingValues) -> Unit,
) {
    val tabs = route == "matches" || route == "profile"
    Scaffold(
        topBar = {
            if (tabs) {
                TopAppBar(
                    title = { Text("BBA 羽毛球复盘", fontWeight = FontWeight.Bold) },
                    actions = {
                        if (environment.offline) MockLabel(Modifier.padding(end = 12.dp), "离线演示")
                        else if (environment.isMock) MockLabel(Modifier.padding(end = 12.dp), "HTTP Mock")
                    },
                )
            }
        },
        bottomBar = {
            if (tabs) {
                NavigationBar(containerColor = MaterialTheme.colorScheme.surface, tonalElevation = 0.dp) {
                    listOf("matches" to "比赛", "profile" to "我的").forEach { (destination, label) ->
                        NavigationBarItem(
                            selected = route == destination,
                            label = { Text(label) },
                            icon = { Icon(if (destination == "matches") Icons.Default.Home else Icons.Default.Person, null) },
                            onClick = { onTab(destination) },
                            colors = NavigationBarItemDefaults.colors(
                                selectedIconColor = MaterialTheme.colorScheme.primary,
                                selectedTextColor = MaterialTheme.colorScheme.primary,
                            ),
                        )
                    }
                }
            }
        },
        contentWindowInsets = if (tabs) ScaffoldDefaults.contentWindowInsets else WindowInsets(0, 0, 0, 0),
        content = content,
    )
}

@Composable
internal fun MockLabel(modifier: Modifier = Modifier, label: String = "模拟数据") {
    Surface(modifier, RoundedCornerShape(50), color = MaterialTheme.colorScheme.primaryContainer) {
        Text(label, Modifier.padding(horizontal = 10.dp, vertical = 5.dp),
            style = MaterialTheme.typography.labelMedium, color = CourtGreen)
    }
}

@Composable
internal fun MatchesScreen(
    offline: Boolean,
    openExample: (() -> Unit)?,
    localExamples: List<Pair<String, () -> Unit>>,
    newAnalysis: (() -> Unit)?,
    scrollState: ScrollState = rememberScrollState(),
    recoveryContent: @Composable () -> Unit = {},
    history: @Composable () -> Unit,
) {
    Column(
        Modifier.fillMaxSize().verticalScroll(scrollState).padding(20.dp),
        verticalArrangement = Arrangement.spacedBy(14.dp),
    ) {
        Text(if (offline) "比赛复盘" else "我的比赛", style = MaterialTheme.typography.headlineMedium, fontWeight = FontWeight.Bold)
        if (newAnalysis != null) Button(newAnalysis, Modifier.fillMaxWidth()) { Text("新建分析") }
        recoveryContent()
        if (offline) {
            Text("内置演示数据 · 无需联网。上传、分析和在线问答请切换环境。", color = Muted)
        }
        if (openExample != null || localExamples.isNotEmpty()) Card(shape = RoundedCornerShape(24.dp), colors = CardDefaults.cardColors(containerColor = HomeMint, contentColor = MaterialTheme.colorScheme.onSurface)) {
            Canvas(Modifier.fillMaxWidth().height(142.dp).background(
                Brush.horizontalGradient(listOf(HomeMint, Color(0xFFEAF8F0)))
            )) {
                val x = size.width * .17f
                val y = size.height * .17f
                val width = size.width * .66f
                val height = size.height * .66f
                val paint = CourtGreen.copy(alpha = .75f)
                drawRect(paint, Offset(x, y), Size(width, height), style = Stroke(1.2.dp.toPx()))
                listOf(.12f, .38f, .5f, .62f, .88f).forEach { fraction ->
                    val line = x + width * fraction
                    drawLine(paint, Offset(line, y), Offset(line, y + height), 1.dp.toPx())
                }
                drawLine(paint, Offset(x, y + height / 2), Offset(x + width * .38f, y + height / 2), 1.dp.toPx())
                drawLine(paint, Offset(x + width * .62f, y + height / 2), Offset(x + width, y + height / 2), 1.dp.toPx())
                drawCircle(CourtGreen, 4.dp.toPx(), Offset(x + width * .25f, y + height * .72f))
                drawCircle(FarColor, 4.dp.toPx(), Offset(x + width * .75f, y + height * .32f))
            }
            Column(Modifier.padding(20.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                Text(if (offline) "从一拍开始复盘" else "单打示例报告", style = MaterialTheme.typography.headlineSmall, fontWeight = FontWeight.Bold)
                Text(if (offline) "回看吊球后的连续三拍，了解对端回应与衔接练习。" else "播放比赛原片，跟随教练回看吊球后的连续三拍。", color = Muted)
                if (openExample != null) Button(openExample, modifier = Modifier.fillMaxWidth()) { Text("查看示例报告") }
                localExamples.forEachIndexed { index, (title, open) ->
                    if (offline && index == 0) Button(open, Modifier.fillMaxWidth()) { Text(title) }
                    else BbaOutlinedButton(open, Modifier.fillMaxWidth()) { Text(title) }
                }
            }
        }
        if (!offline) history()
    }
}

@Composable
internal fun ProfileScreen(
    environment: AppEnvironment,
    username: String?,
    host: String?,
    modes: List<RunMode>,
    switchMode: (RunMode) -> Unit,
    logout: (() -> Unit)?,
    openTraining: (() -> Unit)? = null,
    sessionNotice: String? = null,
    openAnnotatedPractice: (() -> Unit)? = null,
    openMatchBaseline: (() -> Unit)? = null,
) {
    Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(20.dp),
        verticalArrangement = Arrangement.spacedBy(18.dp)) {
        Text("我的", style = MaterialTheme.typography.headlineMedium, fontWeight = FontWeight.Bold)
        Card(colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surfaceContainer)) {
            Column(Modifier.fillMaxWidth().padding(18.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                Text(if (environment.mode.isReal) "账号" else "当前模式", style = MaterialTheme.typography.labelMedium, color = Muted)
                Text(if (environment.mode.isReal) username ?: "已登录" else environment.mode.label,
                    color = CourtGreen, style = MaterialTheme.typography.titleLarge, fontWeight = FontWeight.SemiBold)
                when (environment.mode) {
                    RunMode.OFFLINE_DEMO -> Text("内置构造数据 · 无需网络或账号。上传、分析和在线问答在其他环境使用。", color = Muted)
                    RunMode.HTTP_MOCK -> {
                        Text("连接 ${environment.mockEndpoint}", style = MaterialTheme.typography.bodyMedium)
                        Text("服务提供固定样例，供开发验收。", color = Muted)
                    }
                    else -> {
                        Text(environment.mode.label, color = Muted)
                        host?.let { Text(it, color = Muted) }
                    }
                }
                sessionNotice?.let { Text(it, color = Muted, style = MaterialTheme.typography.bodySmall) }
                if (logout != null) {
                    BbaOutlinedButton(logout) { Text("退出登录") }
                    TextButton(logout) { Text("使用其他账号") }
                }
            }
        }
        if (openTraining != null) Card(colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surfaceContainerLow)) {
            Column(Modifier.fillMaxWidth().padding(16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                Text("训练记录", style = MaterialTheme.typography.titleMedium, fontWeight = FontWeight.SemiBold)
                Text(if (environment.offline) "离线教学 · 临时训练自记" else "本机训练自记 · 观察训练达成率变化", color = Muted)
                Button(openTraining, Modifier.fillMaxWidth()) { Text("进入训练记录") }
            }
        }
        if (openAnnotatedPractice != null && openMatchBaseline != null) Card(
            colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surfaceContainerLow)) {
            Column(Modifier.fillMaxWidth().padding(16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                Text("标注比赛练习", style = MaterialTheme.typography.titleMedium)
                Text("独立第三拍对照题与跨场标注基线", color = Muted)
                Button(openAnnotatedPractice, Modifier.fillMaxWidth()) { Text("真实对照") }
                BbaOutlinedButton(openMatchBaseline, Modifier.fillMaxWidth()) { Text("比赛基线") }
            }
        }
        ModeChoices(environment.mode, modes, switchMode)
    }
}

@Composable
internal fun ModeChoices(current: RunMode, modes: List<RunMode>, onSelect: (RunMode) -> Unit) {
    if (modes.size <= 1) return
    Card(colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surfaceContainerLow)) {
        Column(Modifier.fillMaxWidth().padding(12.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
            Text("开发环境", style = MaterialTheme.typography.titleMedium, color = Muted)
            modes.filterNot { it == current }.forEach { mode ->
                TextButton({ onSelect(mode) }, Modifier.fillMaxWidth(),
                    contentPadding = PaddingValues(horizontal = 4.dp)) {
                    Text(mode.label, Modifier.weight(1f))
                    Text("切换", style = MaterialTheme.typography.labelMedium, color = Muted)
                }
            }
        }
    }
}
