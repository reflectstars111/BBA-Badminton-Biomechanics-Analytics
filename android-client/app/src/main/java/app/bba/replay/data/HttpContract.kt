package app.bba.replay.data

import com.squareup.moshi.Json
import com.squareup.moshi.JsonDataException
import com.squareup.moshi.JsonEncodingException
import com.squareup.moshi.Moshi
import com.squareup.moshi.kotlin.reflect.KotlinJsonAdapterFactory
import okhttp3.HttpUrl
import okhttp3.OkHttpClient
import retrofit2.Response
import retrofit2.Retrofit
import retrofit2.converter.moshi.MoshiConverterFactory
import java.io.IOException
import java.util.concurrent.TimeUnit

internal val moshi: Moshi = Moshi.Builder().addLast(KotlinJsonAdapterFactory()).build()

internal fun retrofit(base: HttpUrl, client: OkHttpClient): Retrofit = Retrofit.Builder()
    .baseUrl(base).client(client).addConverterFactory(MoshiConverterFactory.create(moshi)).build()

internal fun httpClient() = OkHttpClient.Builder()
    .followRedirects(false).followSslRedirects(false).callTimeout(20, TimeUnit.SECONDS)

internal fun mediaUrl(base: HttpUrl, value: String): String {
    val url = base.resolve(value) ?: throw ProtocolFailure()
    if (!sameOrigin(base, url) || !url.encodedPath.startsWith(base.encodedPath + "media/")) {
        throw ProtocolFailure()
    }
    return url.toString()
}

internal fun sameOrigin(base: HttpUrl, url: HttpUrl): Boolean =
    base.scheme == url.scheme && base.host == url.host && base.port == url.port &&
        url.username.isEmpty() && url.password.isEmpty()

internal data class QuestionBody(val side: String, val query: String)
internal data class FailureEnvelope(val error: FailureBody)
internal data class FailureBody(val code: String, @param:Json(name = "request_id") val requestId: String)

internal fun <T : Any> Response<T>.bodyOrThrow(): T {
    if (isSuccessful) return body() ?: throw ProtocolFailure()
    val error = errorBody()?.use {
        runCatching { moshi.adapter(FailureEnvelope::class.java).fromJson(it.source()) }.getOrNull()?.error
    }
    throw ApiFailure(code(), error?.requestId)
}

class ProtocolFailure : IOException()
class RevisionFailure : IOException()
class ApiFailure(val status: Int, val requestId: String?) : IOException()

fun failureText(error: Exception): String {
    if (error is ApiFailure) {
        val message = when (error.status) {
            401 -> "登录已失效，请重新登录。"
            403 -> "当前账号无法访问此内容。"
            404 -> "资源不可用，可能已过期。"
            409 -> "当前任务没有可用报告。"
            429 -> "请求过于频繁，请稍后重试。"
            in 500..599 -> "服务暂时不可用，请稍后重试。"
            else -> "请求失败，请重试。"
        }
        val id = error.requestId?.takeIf { it.matches(Regex("[a-zA-Z0-9_-]{1,80}")) }
        return if (id == null) message else "$message\n请求编号 $id"
    }
    return when (error) {
        is RevisionFailure -> "报告已更新，请刷新报告后重新提问。"
        is ProtocolFailure, is JsonDataException, is JsonEncodingException -> "服务响应格式不匹配，请检查联调环境。"
        is IOException -> "无法连接服务，请检查网络后重试。"
        else -> "加载失败，请重试。"
    }
}

internal data class PlayerDto(
    val side: String,
    @param:Json(name = "distance_m") val distance: Double?,
    @param:Json(name = "avg_speed_mps") val speed: Double?,
    val eligibility: String,
    val reason: String?,
) {
    fun model() = PlayerMetric(side, distance, speed, eligibility, reason)
}

internal data class RallyClockDto(
    @param:Json(name = "rally_id") val id: String,
    @param:Json(name = "source_start_ms") val startMs: Long,
    @param:Json(name = "duration_ms") val durationMs: Long,
) {
    fun model() = Rally(id, startMs, durationMs)
}

internal data class EvidenceDto(
    val id: String,
    @param:Json(name = "rally_id") val rallyId: String,
    val eligibility: String,
    val events: List<EventClockDto>,
) {
    fun model() = Evidence(id, rallyId, eligibility, events.map(EventClockDto::model))
}

internal data class EventClockDto(
    @param:Json(name = "time_ms") val timeMs: Long,
    val side: String?,
    val stroke: String?,
    val source: String,
    val level: String?,
) {
    fun model() = Shot(timeMs, side, stroke, source, level)
}

internal data class CardDto(
    val title: String,
    val detail: String,
    val drill: String,
    @param:Json(name = "evidence_ids") val evidenceIds: List<String>,
) {
    fun model() = CoachCard(title, detail, drill, evidenceIds)
}
