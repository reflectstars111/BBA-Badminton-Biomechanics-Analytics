package app.bba.replay.data

import com.squareup.moshi.Json
import okhttp3.HttpUrl
import okhttp3.OkHttpClient
import okhttp3.RequestBody.Companion.toRequestBody
import retrofit2.Response
import retrofit2.http.*

internal data class Health(
    @param:Json(name = "max_upload_bytes") val maxBytes: Long,
    @param:Json(name = "retention_days") val retentionDays: Int,
    @param:Json(name = "max_resumable_bytes") val maxResumableBytes: Long? = null,
    @param:Json(name = "chunk_bytes") val chunkBytes: Int? = null,
)

internal data class Credentials(val username: String, val password: String)
internal data class Login(
    @param:Json(name = "access_token") val token: String,
    @param:Json(name = "token_type") val tokenType: String,
    @param:Json(name = "user_id") val userId: String,
    @param:Json(name = "expires_at") val expiresAt: Long,
)
internal data class Identity(
    @param:Json(name = "user_id") val userId: String,
    val username: String,
    @param:Json(name = "expires_at") val expiresAt: Long,
)
internal data class Session(val userId: String, val username: String, val token: String, val expiresAt: Long)

internal interface PublicAuthApi {
    @GET("health") suspend fun health(): Response<Health>
    @POST("auth/login") suspend fun login(@Body body: Credentials): Response<Login>
}
internal interface PrivateAuthApi {
    @GET("auth/me") suspend fun me(): Response<Identity>
    @POST("auth/logout") suspend fun logout(@Body empty: okhttp3.RequestBody): Response<Unit>
}

internal class AuthRepository(private val base: HttpUrl) {
    private val publicClient: OkHttpClient = buildPublicClient()
    private val publicCleanup = ClientCleanup(publicClient)
    private val public = retrofit(base, publicClient).create(PublicAuthApi::class.java)

    private fun buildPublicClient(): OkHttpClient = httpClient().addInterceptor { chain ->
        if (publicCleanup.isClosing) throw java.io.IOException("Authentication connection closed")
        val response = chain.proceed(chain.request())
        if (response.header("X-BBA-Mock") != null) {
            response.close()
            throw ProtocolFailure()
        }
        response
    }.build()

    fun closeAsync() = publicCleanup.closeAsync()

    suspend fun health() = public.health().bodyOrThrow()
    suspend fun login(username: String, password: String): Session {
        val result = public.login(Credentials(username, password)).bodyOrThrow()
        if (result.tokenType != "bearer" || result.token.isBlank()) throw ProtocolFailure()
        return identify(Session(result.userId, username, result.token, result.expiresAt))
    }

    suspend fun identify(saved: Session): Session {
        val actual = authenticated(saved.token) { it.me().bodyOrThrow() }
        if (actual.userId != saved.userId) throw ProtocolFailure()
        return saved.copy(username = actual.username, expiresAt = actual.expiresAt)
    }

    suspend fun logout(token: String) {
        authenticated(token) { api ->
            val response = api.logout(ByteArray(0).toRequestBody())
            if (!response.isSuccessful) response.bodyOrThrow()
        }
    }

    private suspend fun <T> authenticated(token: String, action: suspend (PrivateAuthApi) -> T): T {
        val connection = RealConnection(base, { token })
        return try { action(retrofit(base, connection.api).create(PrivateAuthApi::class.java)) }
        finally { connection.closeAsync() }
    }
}
