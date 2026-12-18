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
import app.bba.replay.data.*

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
) {
    val workflow = environment.workflow
    val reports = environment.repository
    var draft by remember { mutableStateOf(AnalysisDraft()) }
    val currentHealth by rememberUpdatedState(health)
    val nav = rememberNavController()
    val entry by nav.currentBackStackEntryAsState()
    val route = entry?.destination?.route ?: "matches"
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
                    newAnalysis = if (workflow == null) null else {
                        {
                            draft = AnalysisDraft()
                            if (!environment.isMock) refreshHealth()
                            nav.navigate("import")
                        }
                    },
                    history = {
                        if (workflow != null && coordinator != null) {
                            TaskHistory(workflow, coordinator) { id -> nav.navigate("task/${Uri.encode(id)}") }
                        }
                    },
                )
            }
            composable("profile") { ProfileScreen(environment, username, host, modes, switchMode, logout) }
            if (workflow != null && coordinator != null && files != null) {
                composable("import") {
                    ImportScreen(draft, workflow, files, environment.isMock, host, currentHealth,
                        back = { nav.popBackStack() },
                        next = { nav.navigate("court") { launchSingleTop = true } })
                }
                composable("court") {
                    CourtScreen(draft, workflow, coordinator, environment.isMock, { nav.popBackStack() }) { id ->
                        nav.navigate("task/${Uri.encode(id)}") { popUpTo("matches") }
                    }
                }
                composable("court/recover/{id}", arguments = listOf(navArgument("id") { type = NavType.StringType })) {
                    val id = requireNotNull(it.arguments?.getString("id"))
                    RecoverCourtScreen(id, workflow, coordinator, environment.isMock, { nav.popBackStack() },
                        reselect = {
                            draft = AnalysisDraft()
                            if (!environment.isMock) refreshHealth()
                            nav.navigate("import") { popUpTo("matches") }
                        },
                        openTask = { newId -> nav.navigate("task/${Uri.encode(newId)}") { popUpTo("matches") } })
                }
                composable("task/{id}", arguments = listOf(navArgument("id") { type = NavType.StringType })) {
                    val id = requireNotNull(it.arguments?.getString("id"))
                    TaskDetailScreen(id, workflow, coordinator, environment.isMock,
                        back = { nav.popBackStack() },
                        openReport = { nav.navigate("report/${Uri.encode(id)}") },
                        openImport = {
                            draft = AnalysisDraft()
                            if (!environment.isMock) refreshHealth()
                            nav.navigate("import")
                        },
                        recoverCalibration = { nav.navigate("court/recover/${Uri.encode(id)}") },
                        replaceTask = { newId ->
                            nav.navigate("task/${Uri.encode(newId)}") {
                                popUpTo("task/{id}") { inclusive = true }
                            }
                        },
                    )
                }
            }
            composable("report/{id}", arguments = listOf(navArgument("id") { type = NavType.StringType })) {
                val id = requireNotNull(it.arguments?.getString("id"))
                ReportScreen(id, reports, environment.isMock || environment.offline, activity) { nav.popBackStack() }
            }
        }
    }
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
                NavigationBar {
                    listOf("matches" to "比赛", "profile" to "我的").forEach { (destination, label) ->
                        NavigationBarItem(
                            selected = route == destination,
                            label = { Text(label) },
                            icon = { Icon(if (destination == "matches") Icons.Default.Home else Icons.Default.Person, null) },
                            onClick = { onTab(destination) },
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
            style = MaterialTheme.typography.labelMedium, color = Lime)
    }
}

@Composable
internal fun MatchesScreen(
    offline: Boolean,
    openExample: (() -> Unit)?,
    localExamples: List<Pair<String, () -> Unit>>,
    newAnalysis: (() -> Unit)?,
    scrollState: ScrollState = rememberScrollState(),
    history: @Composable () -> Unit,
) {
    Column(
        Modifier.fillMaxSize().verticalScroll(scrollState).padding(20.dp),
        verticalArrangement = Arrangement.spacedBy(18.dp),
    ) {
        Text("我的比赛", style = MaterialTheme.typography.headlineLarge, fontWeight = FontWeight.Bold)
        if (newAnalysis != null) Button(newAnalysis, Modifier.fillMaxWidth()) { Text("新建分析") }
        if (offline) {
            MessageCard("离线演示 · 使用内置录像和构造统计。可直接浏览报告；上传、实际分析和在线问答请切换运行环境。")
        }
        if (openExample != null || localExamples.isNotEmpty()) Card(shape = RoundedCornerShape(24.dp), colors = CardDefaults.cardColors(containerColor = CourtGreen)) {
            Canvas(Modifier.fillMaxWidth().height(148.dp).background(
                Brush.horizontalGradient(listOf(Color(0xFF183F30), Color(0xFF102720)))
            )) {
                val x = size.width * .17f
                val y = size.height * .17f
                val width = size.width * .66f
                val height = size.height * .66f
                val paint = Lime.copy(alpha = .48f)
                drawRect(paint, Offset(x, y), Size(width, height), style = Stroke(1.2.dp.toPx()))
                listOf(.12f, .38f, .5f, .62f, .88f).forEach { fraction ->
                    val line = x + width * fraction
                    drawLine(paint, Offset(line, y), Offset(line, y + height), 1.dp.toPx())
                }
                drawLine(paint, Offset(x, y + height / 2), Offset(x + width * .38f, y + height / 2), 1.dp.toPx())
                drawLine(paint, Offset(x + width * .62f, y + height / 2), Offset(x + width, y + height / 2), 1.dp.toPx())
                drawCircle(Lime, 4.dp.toPx(), Offset(x + width * .25f, y + height * .72f))
                drawCircle(Color.White, 4.dp.toPx(), Offset(x + width * .75f, y + height * .32f))
            }
            Column(Modifier.padding(20.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                Text(if (offline) "内置演示报告" else "单打示例报告", style = MaterialTheme.typography.headlineSmall, fontWeight = FontWeight.Bold)
                Text(if (offline) "选择双端或单端样例，查看演示录像、统计和复盘解释。" else "播放比赛原片，跟随教练回看吊球后的连续三拍。", color = Muted)
                if (openExample != null) Button(openExample, modifier = Modifier.fillMaxWidth()) { Text("查看示例报告") }
                localExamples.forEach { (title, open) ->
                    OutlinedButton(open, Modifier.fillMaxWidth()) { Text(title) }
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
) {
    Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(20.dp),
        verticalArrangement = Arrangement.spacedBy(18.dp)) {
        Text("我的", style = MaterialTheme.typography.headlineLarge, fontWeight = FontWeight.Bold)
        Card {
            Column(Modifier.padding(20.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                Text("运行环境", style = MaterialTheme.typography.titleLarge)
                Text(environment.mode.label, color = Lime)
                when (environment.mode) {
                    RunMode.OFFLINE_DEMO -> Text("内置构造数据 · 无需网络或账号。上传、分析和在线问答在其他环境使用。", color = Muted)
                    RunMode.HTTP_MOCK -> {
                        Text("连接 ${environment.mockEndpoint}", style = MaterialTheme.typography.bodyMedium)
                        Text("服务提供固定样例，供开发验收。", color = Muted)
                    }
                    else -> {
                        Text(username ?: "已登录", color = Lime)
                        host?.let { Text(it, color = Muted) }
                    }
                }
            }
        }
        ModeChoices(environment.mode, modes, switchMode)
        if (logout != null) OutlinedButton(logout) { Text("退出登录") }
    }
}

@Composable
internal fun ModeChoices(current: RunMode, modes: List<RunMode>, onSelect: (RunMode) -> Unit) {
    if (modes.size <= 1) return
    Text("切换运行环境", style = MaterialTheme.typography.titleMedium)
    modes.filterNot { it == current }.forEach { mode ->
        OutlinedButton({ onSelect(mode) }, Modifier.fillMaxWidth()) { Text(mode.label) }
    }
}
