package app.bba.replay.data

import android.content.Context
import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import kotlinx.coroutines.*
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import okhttp3.HttpUrl

internal data class AccountState(
    val session: Session? = null,
    val health: Health? = null,
    val busy: Boolean = true,
    val message: String? = null,
    val generation: Int = 0,
    val healthStatus: HealthStatus = HealthStatus.FETCHING,
)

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

    override fun onCleared() {
        training?.close()
        backend?.closeAsync()
        super.onCleared()
    }

    fun files(session: Session): AccountFiles = accounts.getOrPut(session.userId) {
        AccountFiles(context, "real|$base|${session.userId}", recoveryOwner = recoveryOwner(mode, base.toString(), session.userId))
    }

    private fun authenticated(session: Session) {
        files(session)
        training?.close()
        training = TrainingRepository(AtomicTrainingStorage(context, mode, requireNotNull(base).toString(), session.userId))
        mutable.update { it.copy(session = session, generation = it.generation + 1) }
    }

    init {
        viewModelScope.launch {
            try {
                val saved = withContext(Dispatchers.IO) { storage?.read() }
                if (saved != null && notExpired(saved)) {
                    val verified = try {
                        requireNotNull(backend).identify(saved)
                    } catch (error: ApiFailure) {
                        if (error.status == 401) throw error
                        saved
                    } catch (error: ProtocolFailure) {
                        throw error
                    } catch (_: java.io.IOException) {
                        saved
                    }
                    if (notExpired(verified)) authenticated(verified)
                    else withContext(Dispatchers.IO) { storage?.clear() }
                } else if (saved != null) {
                    withContext(Dispatchers.IO) { storage?.clear() }
                    mutable.update { it.copy(message = "会话已过期，请重新登录。") }
                }
            } catch (cancelled: CancellationException) {
                throw cancelled
            } catch (_: Exception) {
                withContext(Dispatchers.IO) { storage?.clear() }
                mutable.update { it.copy(message = "无法恢复会话，请重新登录。") }
            } finally {
                mutable.update { it.copy(busy = false) }
            }
            refreshHealth()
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
        if (mutable.value.busy || mutable.value.session != null) return
        mutable.update { it.copy(busy = true, message = null) }
        viewModelScope.launch {
            try {
                val session = api.login(username.trim(), password)
                if (!notExpired(session)) throw ApiFailure(401, null)
                withContext(Dispatchers.IO) { requireNotNull(storage).save(session) }
                authenticated(session)
                refreshHealth()
            } catch (cancelled: CancellationException) {
                throw cancelled
            } catch (error: Exception) {
                mutable.update { it.copy(message = if (error is ApiFailure && error.status == 401)
                    "用户名或密码不正确，或会话已过期。" else failureText(error)) }
            } finally {
                mutable.update { it.copy(busy = false) }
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
        val generation = mutable.value.generation
        training?.close()
        training = null
        val discarded = if (revoke) accounts.remove(session.userId)?.also { it.discard() } else null
        mutable.update { it.copy(session = null, busy = true, message = message) }
        viewModelScope.launch {
            try {
                withContext(NonCancellable + Dispatchers.IO) {
                    storage?.clear()
                    discarded?.clear()
                }
                mutable.update { it.copy(busy = false) }
            } catch (error: java.io.IOException) {
                mutable.update { it.copy(busy = false, message = "已退出登录，但部分私有缓存清理失败。") }
            }
            if (revoke) {
                try {
                    backend?.logout(session.token)
                } catch (cancelled: CancellationException) {
                    throw cancelled
                } catch (error: Exception) {
                    if (!(error is ApiFailure && error.status == 401)) mutable.update {
                        if (it.session == null && !it.busy && it.generation == generation &&
                            it.message in setOf(message, "已退出登录，但部分私有缓存清理失败。")) {
                            it.copy(message = if (it.message == message) "已在此设备退出，服务器撤销尚未确认。"
                                else "${it.message} 服务器撤销尚未确认。")
                        } else it
                    }
                }
            }
        }
    }

    private fun notExpired(session: Session) = session.expiresAt > System.currentTimeMillis() / 1000
}
