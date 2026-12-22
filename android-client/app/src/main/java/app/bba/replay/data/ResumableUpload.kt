package app.bba.replay.data

import com.squareup.moshi.Json
import java.io.IOException
import java.security.MessageDigest
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicInteger
import javax.net.ssl.SSLException
import kotlin.random.Random
import kotlinx.coroutines.*
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.Semaphore
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.sync.withPermit
import okhttp3.HttpUrl
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.RequestBody
import okhttp3.RequestBody.Companion.toRequestBody
import okio.ByteString.Companion.toByteString
import retrofit2.Response
import retrofit2.http.*

internal const val DEFAULT_UPLOAD_CAP = 2L * 1024 * 1024 * 1024
internal const val MAX_CHUNK_BYTES = 8 * 1024 * 1024
internal fun preparationPollDelay(attempt: Int) = if (attempt < 5) 1000L else 5000L
internal data class UploadPolicy(val resumable: Boolean, val cap: Long)

internal fun uploadPolicy(health: Health?, available: Boolean = true): UploadPolicy {
    val size = health?.maxResumableBytes
    val chunk = health?.chunkBytes
    return if (available && size != null && size > 0 && chunk != null && chunk in 1..MAX_CHUNK_BYTES &&
        (size - 1) / chunk < Int.MAX_VALUE) UploadPolicy(true, size)
    else UploadPolicy(false, health?.maxBytes ?: DEFAULT_UPLOAD_CAP)
}

internal data class UploadResume(
    val name: String,
    val size: Long,
    val sha256: String,
    val transferId: String? = null,
    val cacheName: String? = null,
) {
    override fun toString() = "UploadResume(size=$size)"
}

internal data class TransferRequest(
    @param:Json(name = "file_name") val name: String,
    @param:Json(name = "size_bytes") val size: Long,
    val sha256: String,
)

internal data class VideoTransfer(
    @param:Json(name = "transfer_id") val id: String,
    @param:Json(name = "file_name") val name: String,
    @param:Json(name = "size_bytes") val size: Long,
    @param:Json(name = "chunk_bytes") val chunk: Int,
    @param:Json(name = "received_bytes") val receivedBytes: Long,
    @param:Json(name = "verified_sha256") val verified: String? = null,
    @param:Json(name = "error_code") val error: String? = null,
    @param:Json(name = "expires_at") val expires: Long? = null,
    val parts: Int,
    val received: List<Int>,
    val sha256: String,
    val state: String,
    val upload: UploadInfo? = null,
    @param:Json(name = "edge_permit") val edgePermit: String? = null,
    val parallelism: Int = 3,
) {
    fun resume() = UploadResume(name, size, sha256, id)
    override fun toString() = "VideoTransfer(state=$state, receivedBytes=$receivedBytes)"
}

internal data class PartReceipt(val index: Int, val sha256: String, val duplicate: Boolean)
internal data class UploadProgress(
    val stage: String, val sent: Long, val total: Long,
    val confirmedBytes: Long? = null, val sessionSent: Long? = null,
)

/** Authorization is evaluated after reading the server state and before preparing/sending file data. */
internal data class UploadAction(
    val saved: UploadResume, val row: VideoTransfer? = null, val restartExpired: Boolean = false,
) {
    val needsFileData get() = restartExpired ||
        (row?.state == "receiving" && row.received.toSet().size < row.parts)
}
internal fun partOffset(index: Int, chunk: Int) = index.toLong() * chunk
internal fun partLength(size: Long, chunk: Int, index: Int) =
    minOf(chunk.toLong(), size - partOffset(index, chunk)).toInt()

internal fun VideoTransfer.validate(saved: UploadResume): VideoTransfer {
    if (id.isBlank() || (saved.transferId != null && id != saved.transferId) ||
        size <= 0 || size != saved.size || sha256 != saved.sha256 ||
        !sha256.matches(Regex("[a-f0-9]{64}")) || chunk !in 1..MAX_CHUNK_BYTES ||
        (size - 1) / chunk + 1 != parts.toLong() || received.any { it !in 0 until parts } ||
        receivedBytes !in 0..size) throw ProtocolFailure()
    if (state == "receiving" && received.toSet().sumOf { partLength(size, chunk, it).toLong() } != receivedBytes)
        throw ProtocolFailure()
    return this
}

internal interface TransferApi {
    @POST("transfers") suspend fun start(@Body request: TransferRequest): Response<VideoTransfer>
    @GET("transfers") suspend fun pending(): Response<List<VideoTransfer>>
    @GET("transfers/{id}") suspend fun status(@Path("id") id: String): Response<VideoTransfer>
    @PUT("transfers/{id}/parts/{index}") suspend fun put(
        @Path("id") id: String, @Path("index") index: Int,
        @Header("X-Part-SHA256") sha256: String, @Body bytes: RequestBody,
    ): Response<PartReceipt>
    @PUT("fast-parts/{id}/{index}") suspend fun fastPut(
        @Path("id") id: String, @Path("index") index: Int,
        @Header("X-Part-SHA256") sha256: String, @Header("X-BBA-Permit") permit: String,
        @Body bytes: RequestBody,
    ): Response<PartReceipt>
    @POST("transfers/{id}/complete") suspend fun complete(
        @Path("id") id: String, @Body body: RequestBody,
    ): Response<VideoTransfer>
    @DELETE("transfers/{id}") suspend fun cancel(@Path("id") id: String): Response<Unit>
}

internal class UploadProblem(val reason: String) : IOException()
internal fun uploadFailureText(error: Exception): String = when ((error as? UploadProblem)?.reason ?: (error as? ApiFailure)?.code) {
    "SOURCE_REQUIRED" -> "请重新选择原录像，核对文件大小和 SHA-256 后继续。"
    "SOURCE_CHANGED" -> "所选录像与原上传文件不一致，请选择原录像。"
    "LOCAL_SPACE", "507" -> "存储空间不足，请释放空间后继续。"
    "TRANSFER_EXPIRED" -> "上传会话已过期，可重新建立上传会话。"
    "TRANSFER_LIMIT" -> "未完成的上传会话已达上限，请先处理已有上传。"
    "PART_CONFLICT", "PART_HASH", "PART_LENGTH", "FILE_HASH" -> "文件校验未通过，请核对原录像或放弃本次上传。"
    "PROCESSING_FAILED" -> "服务器校验或转码失败，可继续上传以重试处理。"
    "INVALID_VIDEO" -> "服务器无法处理该视频，请检查格式、时长或分辨率。"
    "CANNOT_DISCARD" -> "服务器正在处理或已完成，请继续查看上传结果。"
    "LOCAL_UPLOAD_CAP" -> "视频超过当前上传上限。"
    "DRAFT_REPLACEMENT_FAILED" -> "无法保存替换后的草稿，已保留原草稿。请检查本机存储后重试。"
    else -> if (error is ApiFailure && error.status == 507) "服务器存储空间不足，请稍后继续。"
        else failureText(error)
}

internal fun sha256(bytes: ByteArray) = MessageDigest.getInstance("SHA-256").digest(bytes).toByteString().hex()
internal class PreparedUpload(val resume: UploadResume, val read: (Long, Int) -> ByteArray)

internal class ResumableUpload(base: HttpUrl, authenticated: OkHttpClient) {
    private val api = retrofit(base, authenticated.newBuilder().retryOnConnectionFailure(false).build())
        .create(TransferApi::class.java)
    private val client = authenticated.newBuilder().callTimeout(200, TimeUnit.SECONDS)
        .writeTimeout(165, TimeUnit.SECONDS).readTimeout(165, TimeUnit.SECONDS)
        .retryOnConnectionFailure(false).build()
    private val normalApi = retrofit(base, client).create(TransferApi::class.java)
    private val fastApi = retrofit(base, client.newBuilder().callTimeout(75, TimeUnit.SECONDS)
        .readTimeout(70, TimeUnit.SECONDS).writeTimeout(70, TimeUnit.SECONDS).build()).create(TransferApi::class.java)
    private val normalSlots = Semaphore(3)
    private val emptyJson = "{}".toRequestBody("application/json".toMediaType())
    private val runLock = Mutex()

    suspend fun pending() = retry { api.pending() }.map { it.validate(it.resume()) }
    private suspend fun status(id: String): VideoTransfer = try {
        retry { api.status(id) }
    } catch (e: ApiFailure) {
        if (e.status == 404 || e.status == 410) throw UploadProblem("TRANSFER_EXPIRED")
        throw e
    }

    suspend fun discard(saved: UploadResume) = runLock.withLock {
        val id = saved.transferId ?: pending().firstOrNull {
            it.size == saved.size && it.sha256 == saved.sha256
        }?.id ?: return@withLock
        val row = try { status(id).validate(saved.copy(transferId = id)) } catch (e: UploadProblem) {
            if (e.reason == "TRANSFER_EXPIRED") return@withLock
            throw e
        }
        if (row.state !in setOf("receiving", "queued", "failed")) throw UploadProblem("CANNOT_DISCARD")
        val response = api.cancel(id)
        if (!response.isSuccessful && response.code() !in setOf(404, 410)) response.bodyOrThrow()
        response.errorBody()?.close()
    }

    private fun retryable(e: IOException) = when (e) {
        is SSLException, is ProtocolFailure, is UploadProblem -> false
        is ApiFailure -> e.retryable != false && e.status in setOf(408, 425, 429, 500, 502, 503, 504)
        else -> true
    }

    private suspend fun backoff(e: IOException, attempt: Int) {
        val wait = (e as? ApiFailure)?.retryAfterSeconds?.coerceIn(0, Long.MAX_VALUE / 1000) ?: 0
        delay(maxOf(Random.nextLong(250L, minOf(30_000L, 1000L shl attempt)), wait * 1000))
    }

    private suspend fun <T : Any> retry(tries: Int = 8, request: suspend () -> Response<T>): T {
        repeat(tries) { attempt ->
            currentCoroutineContext().ensureActive()
            try { return request().bodyOrThrow() }
            catch (e: IOException) {
                currentCoroutineContext().ensureActive()
                if (attempt == tries - 1 || !retryable(e)) throw e
                backoff(e, attempt)
            }
        }
        throw ProtocolFailure()
    }

    private suspend fun sendMissing(
        source: PreparedUpload, row: VideoTransfer, fastFailures: AtomicInteger,
        sessionSent: Long,
        progress: (UploadProgress) -> Unit,
    ) = coroutineScope {
        val confirmed = row.received.toSet()
        val todo = (0 until row.parts).asSequence().filterNot { it in confirmed }.iterator()
        val lock = Mutex()
        var sent = row.receivedBytes
        val ticket = row.edgePermit?.takeIf { it.isNotBlank() }
        val lanes = if (ticket != null && fastFailures.get() < 3) row.parallelism.coerceIn(1, 12) else 3
        val workers = minOf(lanes, (24 * 1024 * 1024 / row.chunk).coerceAtLeast(1))
        suspend fun send(index: Int, sha: String, body: RequestBody): PartReceipt {
            if (ticket != null && fastFailures.get() < 3) {
                try {
                    val receipt = retry(2) { fastApi.fastPut(row.id, index, sha, ticket, body) }
                    fastFailures.updateAndGet { if (it < 3) 0 else it }
                    return receipt
                } catch (e: IOException) {
                    currentCoroutineContext().ensureActive()
                    if (e is ApiFailure && e.status in setOf(403, 404, 405)) fastFailures.set(3)
                    else if (!retryable(e)) throw e
                    else fastFailures.incrementAndGet()
                }
            }
            return normalSlots.withPermit { retry { normalApi.put(row.id, index, sha, body) } }
        }
        List(workers) {
            launch {
                while (true) {
                    currentCoroutineContext().ensureActive()
                    val index = lock.withLock { if (todo.hasNext()) todo.next() else null } ?: break
                    val data = source.read(partOffset(index, row.chunk), partLength(row.size, row.chunk, index))
                    if (data.size != partLength(row.size, row.chunk, index)) throw UploadProblem("SOURCE_CHANGED")
                    val sha = sha256(data)
                    val receipt = send(index, sha, data.toRequestBody("application/octet-stream".toMediaType()))
                    if (receipt.index != index || receipt.sha256 != sha) throw ProtocolFailure()
                    lock.withLock {
                        sent += data.size
                        progress(UploadProgress("receiving", sent, row.size, sent,
                            sessionSent + sent - row.receivedBytes))
                    }
                }
            }
        }.joinAll()
        sessionSent + sent - row.receivedBytes
    }

    private suspend fun complete(row: VideoTransfer): VideoTransfer {
        return try { api.complete(row.id, emptyJson).bodyOrThrow() }
        catch (e: IOException) {
            currentCoroutineContext().ensureActive()
            if ((e as? ApiFailure)?.code !in setOf("MISSING_PARTS", "PART_DAMAGED") && !retryable(e)) throw e
            if (retryable(e)) backoff(e, 0)
            // The response might have been lost after queuing. Read before sending another completion.
            status(row.id)
        }
    }

    suspend fun upload(
        initial: UploadResume?,
        source: suspend (UploadResume?) -> PreparedUpload,
        save: suspend (UploadResume) -> Unit,
        progress: (UploadProgress) -> Unit,
        restartExpired: Boolean = false,
        authorize: suspend (UploadAction) -> Unit = {},
    ): UploadInfo = runLock.withLock {
        withContext(Dispatchers.IO) {
            var prepared: PreparedUpload? = null
            if (initial == null) progress(UploadProgress("checking", 0, 0))
            var saved = initial ?: source(null).also { prepared = it }.resume
            if (initial == null) save(saved)
            var first = initial == null
            var dataAuthorized = false
            val existing = if (saved.transferId != null) try {
                status(requireNotNull(saved.transferId)).validate(saved)
            } catch (problem: UploadProblem) {
                if (!restartExpired || problem.reason != "TRANSFER_EXPIRED") throw problem
                authorize(UploadAction(saved, restartExpired = true))
                dataAuthorized = true
                progress(UploadProgress("checking", 0, saved.size))
                val input = source(saved).also { prepared = it }
                if (input.resume.sha256 != saved.sha256 || input.resume.size != saved.size)
                    throw UploadProblem("SOURCE_CHANGED")
                // Keep the original ID until a confirmed replacement has been returned.
                saved = input.resume.copy(transferId = null)
                null
            } else null
            var row = existing ?: retry {
                val allowFallback = first
                first = false
                val response = api.start(TransferRequest(saved.name, saved.size, saved.sha256))
                if (allowFallback && response.code() in setOf(404, 405, 501)) {
                    response.errorBody()?.close()
                    throw UploadProblem("UNSUPPORTED_TRANSFER")
                }
                response
            }
            row.validate(saved)
            saved = saved.copy(transferId = row.id)
            // Reject unusable list records before replacing the current draft.
            when (row.state) {
                "ready" -> readyUpload(row, saved)
                "receiving", "queued", "processing" -> Unit
                "failed" -> if (row.error != "PROCESSING_FAILED") throw UploadProblem(row.error ?: "UNKNOWN")
                else -> throw ProtocolFailure()
            }
            val action = UploadAction(saved, row)
            if (!dataAuthorized) {
                authorize(action)
                dataAuthorized = action.needsFileData
            }
            save(saved)
            val fastFailures = AtomicInteger()
            var rounds = 0
            var preparationPolls = 0
            var sessionSent = 0L
            var retryProcessing = row.state == "failed" && row.error == "PROCESSING_FAILED"
            while (true) {
                row.validate(saved)
                val confirmed = if (row.state in setOf("queued", "processing", "ready")) row.size else row.receivedBytes
                progress(UploadProgress(row.state, confirmed, row.size, confirmed, sessionSent))
                when (row.state) {
                    "ready" -> return@withContext readyUpload(row, saved)
                    "receiving" -> {
                        if (++rounds > 3) throw UploadProblem("REPEATED_MISSING_PARTS")
                        if (row.received.toSet().size < row.parts) {
                            if (!dataAuthorized) {
                                authorize(UploadAction(saved, row))
                                dataAuthorized = true
                            }
                            val input = prepared ?: run {
                                progress(UploadProgress("checking", row.receivedBytes, row.size, row.receivedBytes, sessionSent))
                                source(saved).also {
                                    prepared = it
                                    progress(UploadProgress("receiving", row.receivedBytes, row.size, row.receivedBytes, sessionSent))
                                }
                            }
                            if (input.resume.sha256 != saved.sha256 || input.resume.size != saved.size)
                                throw UploadProblem("SOURCE_CHANGED")
                            saved = saved.copy(cacheName = input.resume.cacheName)
                            save(saved)
                            sessionSent = sendMissing(input, row, fastFailures, sessionSent, progress)
                        }
                        row = complete(row)
                    }
                    "queued", "processing" -> {
                        delay(preparationPollDelay(preparationPolls++))
                        row = status(row.id)
                    }
                    "failed" -> {
                        if (!retryProcessing) throw UploadProblem(row.error ?: "UNKNOWN")
                        retryProcessing = false
                        row = complete(row)
                    }
                    else -> throw ProtocolFailure()
                }
            }
            @Suppress("UNREACHABLE_CODE")
            throw ProtocolFailure()
        }
    }

    private fun readyUpload(row: VideoTransfer, saved: UploadResume): UploadInfo {
        val result = row.upload ?: throw ProtocolFailure()
        if (row.verified != saved.sha256 || result.id.isBlank() || result.width <= 0 ||
            result.height <= 0 || !result.fps.isFinite() || result.fps <= 0 ||
            result.frameCount <= 0 || result.durationMs <= 0) throw ProtocolFailure()
        return result
    }
}
