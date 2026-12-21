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
import app.bba.replay.demoTraining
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
            val training = remember(environment) { demoTraining(mode) }
            DisposableEffect(training) { onDispose { training?.close() } }
            val files = remember(environment) {
                environment.workflow?.let { AccountFiles(activity.applicationContext, "mock|${environment.mockEndpoint}") }
            }
            val coordinator = remember(environment, files) {
                environment.workflow?.let { workflow ->
                    val accountFiles = requireNotNull(files)
                    SubmissionCoordinator(workflow, accountFiles.journal) { entry ->
                        accountFiles.recovery.draft.clearIf { it.wasSubmitted(entry) }
                    }
                }
            }
            SessionViewModels {
                AppNavigation(environment, activity, coordinator, files, null, null, null,
                    availableModes, switch, null, {}, training = training)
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
    val manager: SessionManager = viewModel { SessionManager(activity.applicationContext, base, mode) }
    val account by manager.state.collectAsStateWithLifecycle()
    val session = account.session
    val realFiles = remember(session, account.generation) { session?.let(manager::files) }
    val connection = remember(base, session, account.generation) {
        if (base == null || session == null) null else RealConnection(base,
            { realFiles?.access?.access { session.token } }, manager::expired)
    }
    DisposableEffect(connection) {
        onDispose { connection?.closeAsync() }
    }
    val real = remember(connection) {
        connection?.let { AppEnvironment(mode, RealReportRepository(it), workflow = RealWorkflowRepository(it)) }
    }
    if (real != null && session != null && realFiles != null) key(session.userId, account.generation) {
        val coordinator = remember(real, realFiles) {
            SubmissionCoordinator(requireNotNull(real.workflow), realFiles.journal) { entry ->
                realFiles.recovery.draft.clearIf { it.wasSubmitted(entry) }
            }
        }
        SessionViewModels {
            AppNavigation(real, activity, coordinator, realFiles, account.health,
                session.username, base?.host, availableModes, switch, manager::logout, manager::refreshHealth, account.healthStatus,
                training = manager.training, sessionNotice = account.sessionNotice)
        }
    } else {
        LoginScreen(account, mode, base?.host, availableModes, switch, manager::login, manager::useOtherAccount)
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
    useOtherAccount: () -> Unit = {},
) {
    var username by rememberSaveable { mutableStateOf("") }
    var password by remember { mutableStateOf("") }
    val validUser = username.trim().matches(Regex("[A-Za-z0-9_.-]{3,48}"))
    val validPassword = password.length in 12..128
    Column(
        Modifier.fillMaxSize().safeDrawingPadding().imePadding()
            .verticalScroll(rememberScrollState()).padding(24.dp),
        verticalArrangement = Arrangement.spacedBy(16.dp),
    ) {
        Text("BBA 羽毛球复盘", color = CourtGreen, style = MaterialTheme.typography.titleMedium)
        Text(when (account.phase) {
            AccountPhase.RESTORING -> "正在恢复上次登录…"
            AccountPhase.SIGNING_OUT -> "正在退出登录…"
            else -> "登录账号"
        }, style = MaterialTheme.typography.headlineMedium)
        Text(mode.label, color = Muted, style = MaterialTheme.typography.labelLarge)
        if (account.phase == AccountPhase.RESTORING || account.phase == AccountPhase.SIGNING_OUT) {
            LinearProgressIndicator(Modifier.fillMaxWidth())
            account.message?.let { Text(it, color = Muted) }
            if (account.phase == AccountPhase.RESTORING) BbaOutlinedButton(useOtherAccount, Modifier.fillMaxWidth()) {
                Text("使用其他账号")
            }
        } else if (host != null) {
            Card(colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surfaceContainerLow)) {
                Column(Modifier.fillMaxWidth().padding(16.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                    Text(host, color = Muted, style = MaterialTheme.typography.bodySmall)
                    OutlinedTextField(username, { username = it }, Modifier.fillMaxWidth(),
                        label = { Text("用户名") }, singleLine = true, enabled = !account.busy,
                        isError = username.isNotEmpty() && !validUser,
                        supportingText = { Text("3–48 位字母、数字、点、下划线或短横线") })
                    OutlinedTextField(password, { password = it }, Modifier.fillMaxWidth(),
                        label = { Text("密码") }, singleLine = true, enabled = !account.busy,
                        isError = password.isNotEmpty() && !validPassword, supportingText = { Text("12–128 个字符") },
                        visualTransformation = PasswordVisualTransformation(),
                        keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Password))
                    account.message?.let { Text(it, color = Muted) }
                    Button(
                        onClick = {
                            login(username, password)
                            password = ""
                        },
                        enabled = !account.busy && validUser && validPassword,
                        modifier = Modifier.fillMaxWidth(),
                    ) { Text(if (account.phase == AccountPhase.SIGNING_IN) "正在登录…" else "登录") }
                }
            }
        } else {
            MessageCard("尚未配置此环境的 HTTPS 服务地址。")
            if (RunMode.OFFLINE_DEMO in modes) {
                Button({ switch(RunMode.OFFLINE_DEMO) }, Modifier.fillMaxWidth()) { Text("返回离线演示") }
            }
            account.message?.let { MessageCard(it) }
        }
        if (account.phase != AccountPhase.SIGNING_OUT)
            ModeChoices(mode, if (host == null) modes.filterNot { it == RunMode.OFFLINE_DEMO } else modes, switch)
    }
}
