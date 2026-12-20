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
internal data class FailureBody(
    val code: String? = null,
    @param:Json(name = "request_id") val requestId: String? = null,
    val message: String? = null,
    val retryable: Boolean? = null,
)

internal fun <T : Any> Response<T>.bodyOrThrow(): T {
    if (isSuccessful) return body() ?: throw ProtocolFailure()
    val error = errorBody()?.use {
        runCatching { moshi.adapter(FailureEnvelope::class.java).fromJson(it.source()) }.getOrNull()?.error
    }
    throw ApiFailure(code(), error?.requestId, error?.code, headers()["Retry-After"]?.toLongOrNull(),
        error?.retryable, error?.message)
}

class ProtocolFailure : IOException()
class RevisionFailure : IOException()
class ApiFailure(
    val status: Int,
    val requestId: String?,
    val code: String? = null,
    val retryAfterSeconds: Long? = null,
    val retryable: Boolean? = null,
    val serverMessage: String? = null,
) : IOException()

fun failureText(error: Exception): String {
    if (error is ApiFailure) {
        val message = when (error.status) {
            401 -> "登录已失效，请重新登录。"
            403 -> "当前账号无法访问此内容。"
            404, 410 -> "资源不可用，可能已过期。"
            409 -> when (error.code) {
                "REVISION_CONFLICT" -> "复核记录已更新，请重新核对报告。"
                "REPORT_UNAVAILABLE" -> "当前任务没有可用报告。"
                "IDEMPOTENCY_CONFLICT" -> "已有提交与当前参数冲突，请先核对历史任务。"
                "PREVIEW_LIMIT" -> "可保存的代表帧已达上限，请使用已生成的帧。"
                else -> "当前任务没有可用报告或资源状态已变化。"
            }
            411 -> "服务要求视频请求包含完整长度。"
            413 -> "视频超过上传大小限制。"
            415 -> "服务不支持此视频格式。"
            422 -> when (error.code) {
                "INVALID_ACTION" -> "服务端拒绝复核，请核对回合、帧号和操作内容。"
                "INVALID_COURT" -> "服务器未能确认四角，请调整外边线。"
                "PREVIEW_MISMATCH", "BAD_FRAME" -> "代表帧已失效，请重新获取。"
                "INVALID_VIDEO" -> "服务器无法解码该视频，或素材超过允许的时长、尺寸或帧率。"
                else -> "服务无法处理这些参数，请检查输入。"
            }
            429 -> if (error.retryable == false) "请求过于频繁，请稍后查看任务状态。" else "请求过于频繁，请稍后重试。"
            in 500..599 -> if (error.retryable == false) "服务暂时无法完成此请求。" else "服务暂时不可用，请稍后重试。"
            else -> if (error.retryable == false) "请求失败，请检查资源状态。" else "请求失败，请重试。"
        }
        val id = error.requestId?.takeIf { it.matches(Regex("[a-zA-Z0-9_-]{1,80}")) }
        return if (id == null) message else "$message\n请求编号 $id"
    }
    return when (error) {
        is PendingSubmission -> "有一笔尚未确认的提交，请先从比赛首页恢复。"
        is RevisionFailure -> "报告已更新，请刷新报告后重新提问。"
        is ProtocolFailure, is JsonDataException, is JsonEncodingException -> "服务响应格式不匹配，请检查联调环境。"
        is IOException -> "无法连接服务，请检查网络后重试。"
        else -> "加载失败，请重试。"
    }
}
