package app.bba.replay.data

import okhttp3.HttpUrl
import okhttp3.OkHttpClient
import java.util.concurrent.TimeUnit

internal class RealConnection(
    val base: HttpUrl,
    private val token: () -> String?,
    private val expired: (String) -> Unit = {},
) {
    init {
        require(base.isHttps && base.encodedPath.endsWith("/api/v1/"))
        require(sameOrigin(base, base) && base.query == null && base.fragment == null)
    }

    val api: OkHttpClient = client().build()
    val media: OkHttpClient = api.newBuilder().callTimeout(0, TimeUnit.SECONDS)
        .readTimeout(30, TimeUnit.SECONDS).build()
    val uploads: OkHttpClient = api.newBuilder().callTimeout(0, TimeUnit.SECONDS)
        .readTimeout(65, TimeUnit.MINUTES).writeTimeout(60, TimeUnit.SECONDS)
        .retryOnConnectionFailure(false).build()

    fun cancelCalls() {
        api.dispatcher.cancelAll()
        api.connectionPool.evictAll()
    }

    private fun client() = httpClient().addInterceptor { chain ->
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
