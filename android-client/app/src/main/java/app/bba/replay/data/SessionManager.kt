package app.bba.replay.data

import android.content.Context
import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import kotlinx.coroutines.*
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import okhttp3.HttpUrl
import java.util.concurrent.atomic.AtomicBoolean

internal enum class AccountPhase { RESTORING, INPUT, SIGNING_IN, SIGNED_IN, SIGNING_OUT }

internal class SessionAttempt {
    private val active = AtomicBoolean(true)
    val isActive get() = active.get()
    fun cancel() { active.set(false) }
    fun requireActive() { if (!isActive) throw CancellationException("Session attempt superseded") }
    fun publish(action: () -> Unit) { if (isActive) action() }
}

internal data class AccountState(
    val session: Session? = null,
    val health: Health? = null,
    val phase: AccountPhase = AccountPhase.RESTORING,
    val message: String? = null,
    val sessionNotice: String? = null,
    val generation: Int = 0,
    val healthStatus: HealthStatus = HealthStatus.FETCHING,
) {
    val busy get() = phase != AccountPhase.INPUT && phase != AccountPhase.SIGNED_IN
}

internal enum class HealthStatus { FETCHING, CURRENT, FAILED }

internal class SessionManager(private val context: Context, private val base: HttpUrl?, private val mode: RunMode) : ViewModel() {
    private val backend = base?.let(::AuthRepository)
    private val storage = base?.let { SessionStore(context, it.toString()) }
    private val mutable = MutableStateFlow(AccountState())
    val state = mutable.asStateFlow()
    private val accounts = mutableMapOf<String, AccountFiles>()
    var training: TrainingRepository? = null
        private set
    private var healthJob: Job? = null
    private var authenticationJob: Job? = null
    private var attempt = SessionAttempt()

    override fun onCleared() {
        attempt.cancel()
        authenticationJob?.cancel()
        training?.close()
        backend?.closeAsync()
        super.onCleared()
    }

    fun files(session: Session): AccountFiles = accounts.getOrPut(session.userId) {
        AccountFiles(context, "real|$base|${session.userId}", recoveryOwner = recoveryOwner(mode, base.toString(), session.userId))
    }

    private fun authenticated(session: Session, notice: String? = null) {
        files(session)
        training?.close()
        training = TrainingRepository(AtomicTrainingStorage(context, mode, requireNotNull(base).toString(), session.userId))
        mutable.update { it.copy(session = session, generation = it.generation + 1,
            phase = AccountPhase.SIGNED_IN, sessionNotice = notice, message = null) }
    }

    init {
        val restoring = attempt
        authenticationJob = viewModelScope.launch {
            try {
                val saved = withContext(Dispatchers.IO) { storage?.read() }
                restoring.requireActive()
                if (saved != null && notExpired(saved)) {
                    var verifiedByServer = true
                    val verified = try {
                        requireNotNull(backend).identify(saved)
                    } catch (error: ApiFailure) {
                        if (error.status == 401) throw error
                        verifiedByServer = false
                        saved
                    } catch (error: ProtocolFailure) {
                        throw error
                    } catch (_: java.io.IOException) {
                        verifiedByServer = false
                        saved
                    }
                    restoring.requireActive()
                    if (notExpired(verified)) restoring.publish {
                        authenticated(verified, if (verifiedByServer) "已恢复上次登录。" else "使用本机保存的登录状态，尚未核验服务器。")
                    }
                    else withContext(Dispatchers.IO) { storage?.clear(restoring) }
                } else if (saved != null) {
                    withContext(Dispatchers.IO) { storage?.clear(restoring) }
                    restoring.publish { mutable.update { it.copy(message = "会话已过期，请重新登录。") } }
                }
            } catch (cancelled: CancellationException) {
                throw cancelled
            } catch (_: Exception) {
                try { withContext(Dispatchers.IO) { storage?.clear(restoring) } }
                catch (cancelled: CancellationException) { throw cancelled }
                catch (_: Exception) { /* Login remains available after a local storage failure. */ }
                restoring.publish { mutable.update { it.copy(message = "无法恢复会话，请重新登录。") } }
            } finally {
                restoring.publish { mutable.update {
                    if (it.phase == AccountPhase.RESTORING) it.copy(phase = AccountPhase.INPUT) else it
                } }
            }
            restoring.publish { refreshHealth() }
        }
    }

    private fun begin(phase: AccountPhase, message: String? = null): SessionAttempt {
        attempt.cancel()
        authenticationJob?.cancel()
        attempt = SessionAttempt()
        mutable.update { it.copy(phase = phase, message = message, sessionNotice = null) }
        return attempt
    }

    fun useOtherAccount() {
        if (mutable.value.session != null) { logout(); return }
        if (mutable.value.phase != AccountPhase.RESTORING) return
        val switching = begin(AccountPhase.SIGNING_OUT, "正在清理上次登录…")
        authenticationJob = viewModelScope.launch {
            var saved: Session? = null
            var message = "请输入其他账号。"
            try {
                saved = try { withContext(Dispatchers.IO) { storage?.read() } }
                    catch (cancelled: CancellationException) { throw cancelled }
                    catch (_: Exception) { null }
                switching.requireActive()
                val discarded = saved?.let { files(it); accounts.remove(it.userId)?.also(AccountFiles::discard) }
                withContext(Dispatchers.IO) {
                    try { storage?.clear(switching) }
                    finally { discarded?.clear() }
                }
            } catch (cancelled: CancellationException) {
                throw cancelled
            } catch (_: Exception) {
                message = "上次登录已取消，部分本机清理未完成。"
            } finally {
                switching.publish {
                    authenticationJob = null
                    mutable.update { it.copy(phase = AccountPhase.INPUT, message = message) }
                }
            }
            saved?.let { previous ->
                try { backend?.logout(previous.token) }
                catch (cancelled: CancellationException) { throw cancelled }
                catch (_: Exception) { switching.publish {
                    mutable.update { it.copy(message = "$message 服务器撤销尚未确认。") }
                } }
            }
        }
    }

    fun refreshHealth() {
        if (healthJob?.isActive == true) return
        val api = backend ?: run { mutable.update { it.copy(healthStatus = HealthStatus.FAILED) }; return }
        mutable.update { it.copy(healthStatus = HealthStatus.FETCHING) }
        healthJob = viewModelScope.launch {
            try {
                val health = api.health()
                if (health.maxBytes <= 0 || health.retentionDays < 0) throw ProtocolFailure()
                mutable.update { it.copy(health = health, healthStatus = HealthStatus.CURRENT) }
            } catch (cancelled: CancellationException) {
                throw cancelled
            } catch (_: Exception) {
                mutable.update { it.copy(healthStatus = HealthStatus.FAILED) }
            }
        }
    }

    fun login(username: String, password: String) {
        val api = backend ?: return
        if (mutable.value.phase != AccountPhase.INPUT) return
        val signingIn = begin(AccountPhase.SIGNING_IN)
        authenticationJob = viewModelScope.launch {
            try {
                val session = api.login(username.trim(), password)
                if (!notExpired(session)) throw ApiFailure(401, null)
                withContext(Dispatchers.IO) { requireNotNull(storage).save(session, signingIn) }
                signingIn.publish { authenticated(session); refreshHealth() }
            } catch (cancelled: CancellationException) {
                throw cancelled
            } catch (error: Exception) {
                signingIn.publish { mutable.update { it.copy(message = if (error is ApiFailure && error.status == 401)
                    "用户名或密码不正确，或会话已过期。" else failureText(error)) } }
            } finally {
                signingIn.publish { mutable.update { if (it.phase == AccountPhase.SIGNING_IN)
                    it.copy(phase = AccountPhase.INPUT) else it } }
            }
        }
    }

    fun logout() {
        val session = mutable.value.session ?: return
        clear(session, "已退出登录。", revoke = true)
    }

    fun expired(token: String) {
        viewModelScope.launch {
            val session = mutable.value.session ?: return@launch
            if (session.token == token) clear(session, "会话已过期，请重新登录。", revoke = false)
        }
    }

    private fun clear(session: Session, message: String, revoke: Boolean) {
        val signingOut = begin(AccountPhase.SIGNING_OUT, message)
        training?.close()
        training = null
        val discarded = if (revoke) accounts.remove(session.userId)?.also { it.discard() } else null
        mutable.update { it.copy(session = null) }
        authenticationJob = viewModelScope.launch {
            try {
                withContext(NonCancellable + Dispatchers.IO) {
                    try { storage?.clearMatching(session.token) }
                    finally { discarded?.clear() }
                }
                signingOut.publish { mutable.update { it.copy(phase = AccountPhase.INPUT) } }
            } catch (cancelled: CancellationException) {
                throw cancelled
            } catch (_: Exception) {
                signingOut.publish { mutable.update { it.copy(phase = AccountPhase.INPUT, message = "已退出登录，但部分私有缓存清理失败。") } }
            }
            signingOut.publish { authenticationJob = null }
            if (revoke) {
                try {
                    backend?.logout(session.token)
                } catch (cancelled: CancellationException) {
                    throw cancelled
                } catch (error: Exception) {
                    if (!(error is ApiFailure && error.status == 401)) signingOut.publish { mutable.update {
                        if (it.session == null && it.phase == AccountPhase.INPUT &&
                            it.message in setOf(message, "已退出登录，但部分私有缓存清理失败。")) {
                            it.copy(message = if (it.message == message) "已在此设备退出，服务器撤销尚未确认。"
                                else "${it.message} 服务器撤销尚未确认。")
                        } else it
                    } }
                }
            }
        }
    }

    private fun notExpired(session: Session) = session.expiresAt > System.currentTimeMillis() / 1000
}
