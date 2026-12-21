package app.bba.replay.data

import okhttp3.HttpUrl
import okhttp3.OkHttpClient
import java.io.IOException
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.TimeUnit
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.launch

// Each session owns its dispatcher and pool. The cleanup job outlives the Compose
// destination and is started once; both cancellation and TLS teardown run on IO.
internal class ClientCleanup(private val client: OkHttpClient) {
    private val closing = AtomicBoolean(false)
    val isClosing: Boolean get() = closing.get()
    private val job by lazy {
        closing.set(true)
        scope.launch {
            val dispatcher = client.dispatcher
            // HTTP/2 calls can release their connection after cancelAll returns.
            // Evict any such idle connection on IO when the old dispatcher drains.
            dispatcher.idleCallback = Runnable {
                scope.launch {
                    try { client.connectionPool.evictAll() }
                    finally { dispatcher.idleCallback = null }
                }
            }
            try { dispatcher.cancelAll() }
            finally {
                client.connectionPool.evictAll()
                if (dispatcher.runningCallsCount() == 0) dispatcher.idleCallback = null
            }
        }
    }

    fun closeAsync(): Job = job

    private companion object { val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO) }
}

internal class RealConnection(
    val base: HttpUrl,
    private val token: () -> String?,
    private val expired: (String) -> Unit = {},
) {
    init {
        require(base.isHttps && base.encodedPath.endsWith("/api/v1/"))
        require(sameOrigin(base, base) && base.query == null && base.fragment == null)
    }

    val api: OkHttpClient = client().build().also { it.dispatcher.maxRequestsPerHost = 16 }
    val media: OkHttpClient = api.newBuilder().callTimeout(0, TimeUnit.SECONDS)
        .readTimeout(30, TimeUnit.SECONDS).build()
    val uploads: OkHttpClient = api.newBuilder().callTimeout(0, TimeUnit.SECONDS)
        .readTimeout(65, TimeUnit.MINUTES).writeTimeout(60, TimeUnit.SECONDS)
        .retryOnConnectionFailure(false).build()
    private val cleanup = ClientCleanup(api)

    fun closeAsync(): Job = cleanup.closeAsync()

    private fun client() = httpClient().addInterceptor { chain ->
        if (cleanup.isClosing) throw IOException("Session connection closed")
        val request = chain.request()
        if (!sameOrigin(base, request.url) || !request.url.encodedPath.startsWith(base.encodedPath)) {
            throw ProtocolFailure()
        }
        val bearer = try { token()?.takeIf(String::isNotBlank) }
            catch (_: kotlinx.coroutines.CancellationException) { throw java.io.IOException("Session discarded") }
        if (bearer == null) throw ApiFailure(401, null)
        val response = chain.proceed(request.newBuilder().header("Authorization", "Bearer $bearer").build())
        if (response.header("X-BBA-Mock") != null) {
            response.close()
            throw ProtocolFailure()
        }
        if (response.code == 401) expired(bearer)
        response
    }
}
