package app.bba.replay.ui

import android.app.Activity
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewmodel.compose.viewModel
import androidx.lifecycle.ViewModelStore
import androidx.lifecycle.ViewModelStoreOwner
import androidx.lifecycle.viewmodel.compose.LocalViewModelStoreOwner
import app.bba.replay.BuildConfig
import app.bba.replay.availableModes
import app.bba.replay.buildDemoEnvironment
import app.bba.replay.data.*
import okhttp3.HttpUrl.Companion.toHttpUrlOrNull

@Composable
internal fun BbaRoot(activity: Activity) {
    var storedMode by rememberSaveable { mutableStateOf(availableModes.first()) }
    val mode = storedMode.takeIf { it in availableModes } ?: availableModes.first()
    val switch: (RunMode) -> Unit = { if (it in availableModes) storedMode = it }
    key(mode) {
        if (mode.isReal) {
            SessionViewModels {
                RealRoot(activity, mode, switch)
            }
        } else {
            val environment = remember(mode) { requireNotNull(buildDemoEnvironment(mode)) }
            val files = remember(environment) {
                environment.workflow?.let { AccountFiles(activity.applicationContext, "mock|${environment.mockEndpoint}") }
            }
            val coordinator = remember(environment, files) {
                environment.workflow?.let { SubmissionCoordinator(it, requireNotNull(files).journal) }
            }
            SessionViewModels {
                AppNavigation(environment, activity, coordinator, files, null, null, null,
                    availableModes, switch, null, {})
            }
        }
    }
}

@Composable
private fun SessionViewModels(content: @Composable () -> Unit) {
    val owner = remember { object : ViewModelStoreOwner {
        override val viewModelStore = ViewModelStore()
    } }
    DisposableEffect(owner) { onDispose { owner.viewModelStore.clear() } }
    CompositionLocalProvider(LocalViewModelStoreOwner provides owner, content = content)
}

@Composable
private fun RealRoot(activity: Activity, mode: RunMode, switch: (RunMode) -> Unit) {
    val base = remember { BuildConfig.REAL_API_URL.toHttpUrlOrNull() }
    val manager: SessionManager = viewModel { SessionManager(activity.applicationContext, base) }
    val account by manager.state.collectAsStateWithLifecycle()
    val session = account.session
    val realFiles = remember(session, account.generation) { session?.let(manager::files) }
    val connection = remember(base, session, account.generation) {
        if (base == null || session == null) null else RealConnection(base,
            { realFiles?.access?.access { session.token } }, manager::expired)
    }
    DisposableEffect(connection) {
        onDispose { connection?.cancelCalls() }
    }
    val real = remember(connection) {
        connection?.let { AppEnvironment(mode, RealReportRepository(it), workflow = RealWorkflowRepository(it)) }
    }
    if (real != null && session != null && realFiles != null) key(session.userId, account.generation) {
        val coordinator = remember(real, realFiles) {
            SubmissionCoordinator(requireNotNull(real.workflow), realFiles.journal)
        }
        SessionViewModels {
            AppNavigation(real, activity, coordinator, realFiles, account.health,
                session.username, base?.host, availableModes, switch, manager::logout, manager::refreshHealth)
        }
    } else {
        LoginScreen(account, mode, base?.host, availableModes, switch, manager::login)
    }
}

@Composable
internal fun LoginScreen(
    account: AccountState,
    mode: RunMode,
    host: String?,
    modes: List<RunMode>,
    switch: (RunMode) -> Unit,
    login: (String, String) -> Unit,
) {
    var username by rememberSaveable { mutableStateOf("") }
    var password by remember { mutableStateOf("") }
    val validUser = username.trim().matches(Regex("[A-Za-z0-9_.-]{3,48}"))
    Column(
        Modifier.fillMaxSize().safeDrawingPadding().imePadding()
            .verticalScroll(rememberScrollState()).padding(24.dp),
        verticalArrangement = Arrangement.spacedBy(16.dp),
    ) {
        Text("BBA 羽毛球复盘", style = MaterialTheme.typography.headlineLarge)
        Text(mode.label, color = Lime)
        if (host != null) {
            Text("登录 $host", style = MaterialTheme.typography.titleLarge)
            OutlinedTextField(username, { username = it }, Modifier.fillMaxWidth(),
                label = { Text("用户名") }, singleLine = true, enabled = !account.busy)
            OutlinedTextField(password, { password = it }, Modifier.fillMaxWidth(),
                label = { Text("密码") }, singleLine = true, enabled = !account.busy,
                visualTransformation = PasswordVisualTransformation(),
                keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Password))
            Button(
                onClick = {
                    login(username, password)
                    password = ""
                },
                enabled = !account.busy && validUser && password.length in 12..128,
                modifier = Modifier.fillMaxWidth(),
            ) { Text(if (account.busy) "正在连接" else "登录") }
            Text("用户名为 3–48 位字母、数字、点、下划线或短横线。密码为 12–128 个字符。", color = Muted)
        } else {
            MessageCard("此安装包尚未配置 HTTPS 服务地址。")
        }
        account.message?.let { MessageCard(it) }
        ModeChoices(mode, modes, switch)
    }
}
