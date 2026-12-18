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
import app.bba.replay.buildMockEnvironment
import app.bba.replay.data.*
import okhttp3.HttpUrl.Companion.toHttpUrlOrNull

@Composable
internal fun BbaRoot(activity: Activity) {
    val mock = remember { buildMockEnvironment() }
    val base = remember { BuildConfig.REAL_API_URL.toHttpUrlOrNull() }
    val manager: SessionManager = viewModel { SessionManager(activity.applicationContext, base) }
    val account by manager.state.collectAsStateWithLifecycle()
    var useMock by rememberSaveable { mutableStateOf(mock != null) }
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
        connection?.let { AppEnvironment(RealReportRepository(it), workflow = RealWorkflowRepository(it)) }
    }
    val active = if (useMock) mock else real
    val switch: (() -> Unit)? = if (mock == null) null else { { useMock = !useMock } }
    val owner = if (useMock && mock != null) "mock|${mock.mockEndpoint}" else if (session != null) {
        "real|$base|${session.userId}"
    } else null

    if (active != null && owner != null) key(owner, if (useMock) 0 else account.generation) {
        val files = if (useMock) remember(owner) { AccountFiles(activity, owner) } else requireNotNull(realFiles)
        val coordinator = remember(active, files) {
            SubmissionCoordinator(requireNotNull(active.workflow), files.journal)
        }
        val viewModels = remember { object : ViewModelStoreOwner {
            override val viewModelStore = ViewModelStore()
        } }
        DisposableEffect(viewModels) { onDispose { viewModels.viewModelStore.clear() } }
        CompositionLocalProvider(LocalViewModelStoreOwner provides viewModels) {
            AppNavigation(active, activity, coordinator, files, account.health.takeUnless { useMock },
                session?.username.takeUnless { useMock }, base?.host.takeUnless { useMock },
                switch, if (useMock) null else manager::logout, manager::refreshHealth)
        }
    } else {
        LoginScreen(
            account, if (mock == null) "正式环境" else "测试环境", base?.host, switch, manager::login,
        )
    }
}

@Composable
private fun LoginScreen(
    account: AccountState,
    environment: String,
    host: String?,
    switch: (() -> Unit)?,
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
        Text(environment, color = Lime)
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
        if (switch != null) OutlinedButton(switch) { Text("进入模拟体验") }
    }
}
