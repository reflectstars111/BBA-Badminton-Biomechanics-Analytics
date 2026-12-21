package app.bba.replay.data

// Drop into the Android client's data package. Reuses HttpContract.kt and UploadInfo.
// Use an account-scoped, immutable file while the transfer is in progress.
import com.squareup.moshi.Json
import java.io.File
import java.io.IOException
import java.io.RandomAccessFile
import java.security.MessageDigest
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicInteger
import javax.net.ssl.SSLHandshakeException
import javax.net.ssl.SSLPeerUnverifiedException
import kotlin.random.Random
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.delay
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.Semaphore
import kotlinx.coroutines.sync.withPermit
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext
import okhttp3.HttpUrl
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.RequestBody
import okhttp3.RequestBody.Companion.toRequestBody
import okio.ByteString.Companion.toByteString
import retrofit2.Response
import retrofit2.http.Body
import retrofit2.http.DELETE
import retrofit2.http.GET
import retrofit2.http.Header
import retrofit2.http.POST
import retrofit2.http.PUT
import retrofit2.http.Path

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
    @param:Json(name = "verified_sha256") val verified: String?,
    @param:Json(name = "error_code") val error: String?,
    @param:Json(name = "expires_at") val expires: Long?,
    val parts: Int,
    val received: List<Int>,
    val sha256: String,
    val state: String,
    val upload: UploadInfo?,
    @param:Json(name = "edge_permit") val edgePermit: String? = null,
    val parallelism: Int = 3,
) {
    override fun toString() = "VideoTransfer(state=$state, receivedBytes=$receivedBytes)"
}

internal data class PartReceipt(val index: Int, val sha256: String, val duplicate: Boolean)

internal interface TransferApi {
    @POST("transfers")
    suspend fun start(@Body request: TransferRequest): Response<VideoTransfer>

    @GET("transfers")
    suspend fun pending(): Response<List<VideoTransfer>>

    @GET("transfers/{id}")
    suspend fun status(@Path("id") id: String): Response<VideoTransfer>

    @PUT("transfers/{id}/parts/{index}")
    suspend fun put(
        @Path("id") id: String,
        @Path("index") index: Int,
        @Header("X-Part-SHA256") sha256: String,
        @Body bytes: RequestBody,
    ): Response<PartReceipt>

    @PUT("fast-parts/{id}/{index}")
    suspend fun fastPut(
        @Path("id") id: String,
        @Path("index") index: Int,
        @Header("X-Part-SHA256") sha256: String,
        @Header("X-BBA-Permit") permit: String,
        @Body bytes: RequestBody,
    ): Response<PartReceipt>

    @POST("transfers/{id}/complete")
    suspend fun complete(@Path("id") id: String, @Body body: RequestBody): Response<VideoTransfer>

    @DELETE("transfers/{id}")
    suspend fun cancel(@Path("id") id: String): Response<Unit>
}

internal class TransferFailed(val reason: String) : IOException(reason)

internal class ResumableUpload(base: HttpUrl, authenticated: OkHttpClient) {
    private val client = authenticated.newBuilder()
        .callTimeout(200, TimeUnit.SECONDS)
        .writeTimeout(165, TimeUnit.SECONDS)
        .readTimeout(165, TimeUnit.SECONDS)
        .followRedirects(false).followSslRedirects(false)
        .retryOnConnectionFailure(false).build()
    private val api = retrofit(base, client).create(TransferApi::class.java)
    // Keep the authenticated dispatcher so the account cleanup still cancels active calls.
    private val fastApi = retrofit(base, client.newBuilder().callTimeout(75, TimeUnit.SECONDS)
        .readTimeout(70, TimeUnit.SECONDS).build()).create(TransferApi::class.java)
    private val normalSlots = Semaphore(3)
    private val emptyJson = "{}".toRequestBody("application/json".toMediaType())

    suspend fun pending() = retry { api.pending() }
    suspend fun status(id: String) = retry { api.status(id) }

    // Call only on explicit discard. Cancelling the coroutine preserves progress.
    suspend fun discard(id: String) {
        val response = api.cancel(id)
        if (!response.isSuccessful && response.code() != 404) response.bodyOrThrow()
        response.errorBody()?.close()
    }

    private suspend fun <T : Any> retry(tries: Int = 8, request: suspend () -> Response<T>): T {
        for (attempt in 0 until tries) {
            currentCoroutineContext().ensureActive()
            try {
                return request().bodyOrThrow()
            } catch (e: IOException) {
                currentCoroutineContext().ensureActive()
                if (attempt == tries - 1 || e is ProtocolFailure || e is SSLHandshakeException ||
                    e is SSLPeerUnverifiedException) throw e
                val server = e as? ApiFailure
                if (server != null && (server.retryable == false ||
                        server.status !in setOf(408, 425, 429, 500, 502, 503, 504))) throw e
                val jitter = Random.nextLong(250L, minOf(30_000L, 1000L shl attempt))
                delay(maxOf(jitter, (server?.retryAfterSeconds ?: 0L) * 1000L))
            }
        }
        throw ProtocolFailure()
    }

    private suspend fun fingerprint(file: File): String {
        val hash = MessageDigest.getInstance("SHA-256")
        file.inputStream().use { input ->
            val buffer = ByteArray(256 * 1024)
            while (true) {
                currentCoroutineContext().ensureActive()
                val n = input.read(buffer)
                if (n < 0) break
                hash.update(buffer, 0, n)
            }
        }
        return hash.digest().toByteString().hex()
    }

    private suspend fun sendMissing(
        file: File,
        row: VideoTransfer,
        workers: Int,
        progress: (String, String, Long, Long) -> Unit,
    ) = coroutineScope {
        val confirmed = row.received.toSet()
        val todo = (0 until row.parts).filterNot { it in confirmed }.iterator()
        val lock = Mutex()
        var sent = row.receivedBytes
        val failures = AtomicInteger(0)
        val ticket = row.edgePermit?.takeIf { it.isNotBlank() }
        val lanes = if (ticket != null) row.parallelism.coerceIn(1, 12) else 3
        suspend fun send(index: Int, sha: String, body: RequestBody): PartReceipt {
            if (ticket != null && failures.get() < 3) {
                try {
                    val receipt = retry(2) { fastApi.fastPut(row.id, index, sha, ticket, body) }
                    failures.compareAndSet(1, 0)
                    failures.compareAndSet(2, 0)
                    return receipt
                } catch (e: IOException) {
                    currentCoroutineContext().ensureActive()
                    if (e is SSLHandshakeException || e is SSLPeerUnverifiedException || e is ProtocolFailure) throw e
                    if (e is ApiFailure && e.status in setOf(403, 404, 405)) failures.set(3)
                    else if (e is ApiFailure && (e.retryable == false ||
                        e.status !in setOf(408, 425, 429, 500, 502, 503, 504))) throw e
                    else failures.incrementAndGet()
                }
            }
            return normalSlots.withPermit { retry { api.put(row.id, index, sha, body) } }
        }
        repeat(minOf(workers, lanes)) {
            launch {
                RandomAccessFile(file, "r").use { input ->
                    while (true) {
                        currentCoroutineContext().ensureActive()
                        val index = lock.withLock { if (todo.hasNext()) todo.next() else null } ?: break
                        val offset = index.toLong() * row.chunk
                        val data = ByteArray(minOf(row.size - offset, row.chunk.toLong()).toInt())
                        input.seek(offset)
                        input.readFully(data)
                        val sha = MessageDigest.getInstance("SHA-256").digest(data).toByteString().hex()
                        val body = data.toRequestBody("application/octet-stream".toMediaType())
                        val receipt = send(index, sha, body)
                        if (receipt.index != index || receipt.sha256 != sha) throw ProtocolFailure()
                        lock.withLock {
                            sent += data.size
                            progress(row.id, row.state, sent, row.size)
                        }
                    }
                }
            }
        }
    }

    // progress(transferId, state, acknowledgedBytes, totalBytes) runs on Dispatchers.IO.
    suspend fun upload(
        file: File,
        displayName: String,
        workers: Int = 12,
        progress: (String, String, Long, Long) -> Unit = { _, _, _, _ -> },
    ): UploadInfo = withContext(Dispatchers.IO) {
        require(workers in 1..12 && file.isFile && file.length() > 0)
        val request = TransferRequest(displayName, file.length(), fingerprint(file))
        var row = retry { api.start(request) }
        val id = row.id
        var rounds = 0
        var polls = 0
        var retryProcessing = row.state == "failed" && row.error == "PROCESSING_FAILED"
        while (true) {
            if (row.id != id || row.size != request.size || row.sha256 != request.sha256 ||
                row.chunk !in 1..(8 * 1024 * 1024) || (row.size - 1) / row.chunk + 1 != row.parts.toLong() ||
                row.received.any { it !in 0 until row.parts } || row.receivedBytes !in 0..row.size)
                throw ProtocolFailure()
            progress(id, row.state, row.receivedBytes, row.size)
            when (row.state) {
                "ready" -> break
                "receiving" -> {
                    if (++rounds > 3) throw TransferFailed("REPEATED_MISSING_PARTS")
                    sendMissing(file, row, workers, progress)
                    row = try {
                        retry { api.complete(id, emptyJson) }
                    } catch (e: ApiFailure) {
                        if (e.code != "MISSING_PARTS") throw e
                        status(id)
                    }
                }
                "queued", "processing" -> {
                    delay(if (polls++ < 5) 1000L else 5000L)
                    row = status(id)
                }
                "failed" -> {
                    if (!retryProcessing) throw TransferFailed(row.error ?: "UNKNOWN")
                    retryProcessing = false
                    row = retry { api.complete(id, emptyJson) }
                }
                else -> throw ProtocolFailure()
            }
        }
        if (row.verified != request.sha256) throw ProtocolFailure()
        row.upload ?: throw ProtocolFailure()
    }
}
