package app.bba.replay.data

import com.squareup.moshi.Json
import okhttp3.MultipartBody
import okhttp3.OkHttpClient
import retrofit2.Response
import retrofit2.http.*

enum class InputKind(val wire: String, val label: String) {
    UNCUT("uncut", "完整录像"), CLIPPED("clipped", "剪辑片段");
}

enum class ViewKind(val wire: String, val label: String) {
    OVERHEAD("overhead", "俯视机位"), LOW("low", "低机位");
}

data class CaptureOptions(val input: InputKind = InputKind.CLIPPED, val view: ViewKind = ViewKind.OVERHEAD)

data class UploadInfo(
    @param:Json(name = "upload_id") val id: String,
    @param:Json(name = "file_name") val name: String,
    val width: Int,
    val height: Int,
    val fps: Double,
    @param:Json(name = "frame_count") val frameCount: Int,
    @param:Json(name = "duration_ms") val durationMs: Long,
    @param:Json(name = "retention_days") val retentionDays: Int? = null,
    @param:Json(name = "preparation_method") val preparationMethod: String? = null,
    @param:Json(name = "gpu_count") val gpuCount: Int? = null,
    @param:Json(name = "preparation_ms") val preparationMs: Long? = null,
)

data class CourtPreview(
    @param:Json(name = "upload_id") val uploadId: String,
    @param:Json(name = "preview_id") val id: String,
    @param:Json(name = "input_kind") val inputKind: String? = null,
    @param:Json(name = "view_kind") val viewKind: String? = null,
    val frame: Int,
    val width: Int,
    val height: Int,
    @param:Json(name = "image_url") val imageUrl: String? = null,
    @param:Json(name = "media_url") val mediaUrl: String,
    @param:Json(name = "capture_check") val captureCheck: String? = null,
    @param:Json(name = "reference_points") val reference: List<Double>?,
    val warnings: List<String>,
)

data class AnalysisRequest(
    @param:Json(name = "upload_id") val uploadId: String,
    @param:Json(name = "preview_id") val previewId: String,
    @param:Json(name = "input_kind") val inputKind: String,
    @param:Json(name = "view_kind") val viewKind: String,
    @param:Json(name = "reference_points") val reference: List<Double>,
    @param:Json(name = "enable_shot_speed") val enableShotSpeed: Boolean = true,
    @param:Json(name = "net_top_points") val netTopPoints: List<Double>? = null,
) {
    constructor(preview: CourtPreview, options: CaptureOptions, points: List<Double>) : this(
        preview.uploadId, preview.id, options.input.wire, options.view.wire, points.toList(),
    )
}

data class AnalysisTask(
    @param:Json(name = "analysis_id") val id: String,
    val status: String,
    val stage: String?,
    @param:Json(name = "progress_pct") val progress: Double?,
    @param:Json(name = "eta_s") val etaSeconds: Long?,
    val reason: String?,
    @param:Json(name = "report_ready") val reportReady: Boolean,
    @param:Json(name = "file_name") val fileName: String? = null,
    @param:Json(name = "created_at") val createdAt: Long? = null,
    val parameters: AnalysisRequest? = null,
    val revision: Int? = null,
) {
    val active: Boolean get() = status == "queued" || status == "running"
    val canOpenReport: Boolean get() = reportReady && status in setOf("success", "partial")
}

data class TaskPage(val items: List<AnalysisTask>, @param:Json(name = "next_cursor") val cursor: String?)

internal fun AnalysisTask.calibrationRecovery(request: AnalysisRequest?): CaptureOptions? {
    if (status != "rejected" || stage !in setOf("court", "calibration", "court_calibration") ||
        request == null || request.uploadId.isBlank()) return null
    val input = InputKind.entries.firstOrNull { it.wire == request.inputKind } ?: return null
    val view = ViewKind.entries.firstOrNull { it.wire == request.viewKind } ?: return null
    return CaptureOptions(input, view)
}

interface WorkflowRepository {
    val mediaClient: OkHttpClient
    suspend fun upload(file: MultipartBody.Part?): UploadInfo
    suspend fun preview(uploadId: String, options: CaptureOptions, frame: Int?): CourtPreview
    suspend fun create(key: String, body: AnalysisRequest): AnalysisTask
    suspend fun task(id: String): AnalysisTask
    suspend fun history(cursor: String?): TaskPage
}

internal interface TaskApi {
    @GET("uploads/{id}/preview")
    suspend fun preview(
        @Path("id") id: String,
        @Query("input_kind") input: String,
        @Query("view_kind") view: String,
        @Query("frame") frame: Int?,
        @Query("image_format") imageFormat: String? = "jpeg",
    ): Response<CourtPreview>

    @POST("analyses")
    suspend fun create(@Header("Idempotency-Key") key: String, @Body body: AnalysisRequest): Response<AnalysisTask>
    @GET("analyses/{id}")
    suspend fun task(@Path("id") id: String): Response<AnalysisTask>
    @GET("analyses")
    suspend fun history(@Query("cursor") cursor: String?, @Query("limit") limit: Int = 20): Response<TaskPage>
}

internal interface UploadApi {
    @Multipart
    @POST("uploads")
    suspend fun upload(@Part file: MultipartBody.Part): Response<UploadInfo>
}

internal suspend fun TaskApi.preferredPreview(id: String, options: CaptureOptions, frame: Int?): CourtPreview {
    val response = preview(id, options.input.wire, options.view.wire, frame, "jpeg")
    if (response.code() in setOf(400, 415, 422)) {
        val detail = response.errorBody()?.source()?.peek()?.readUtf8().orEmpty()
        val rejected = runCatching {
            val json = moshi.adapter(Map::class.java).fromJson(detail)
            val error = json?.get("error") as? Map<*, *>
            val code = error?.get("code") as? String
            val message = error?.get("message") as? String ?: ""
            val validation = json?.get("detail") as? List<*>
            code in setOf("BAD_IMAGE_FORMAT", "UNSUPPORTED_IMAGE_FORMAT", "INVALID_IMAGE_FORMAT") ||
                (code in setOf("UNKNOWN_PARAMETER", "INVALID_PARAMETER", "UNSUPPORTED_FORMAT") &&
                    (message.contains("image_format") || message.contains("jpeg", ignoreCase = true))) ||
                validation.orEmpty().any { item ->
                    val loc = (item as? Map<*, *>)?.get("loc") as? List<*>
                    loc == listOf("query", "image_format")
                }
        }.getOrDefault(false)
        if (rejected) {
            response.errorBody()?.close()
            return preview(id, options.input.wire, options.view.wire, frame, null).bodyOrThrow()
        }
    }
    return response.bodyOrThrow()
}

internal class RealWorkflowRepository(private val connection: RealConnection) : WorkflowRepository {
    val resumable = ResumableUpload(connection.base, connection.api)
    override val mediaClient get() = connection.media
    private val tasks = retrofit(connection.base, connection.api).create(TaskApi::class.java)
    private val uploads = retrofit(connection.base, connection.uploads).create(UploadApi::class.java)

    override suspend fun upload(file: MultipartBody.Part?): UploadInfo =
        uploads.upload(requireNotNull(file)).bodyOrThrow()

    override suspend fun preview(uploadId: String, options: CaptureOptions, frame: Int?): CourtPreview {
        val preview = tasks.preferredPreview(uploadId, options, frame)
        if (preview.uploadId != uploadId || preview.inputKind != options.input.wire ||
            preview.viewKind != options.view.wire || preview.imageUrl == null ||
            (frame != null && preview.frame != frame)
        ) throw ProtocolFailure()
        return preview.copy(imageUrl = mediaUrl(connection.base, preview.imageUrl))
    }

    override suspend fun create(key: String, body: AnalysisRequest) = tasks.create(key, body).bodyOrThrow()
    override suspend fun task(id: String) = tasks.task(id).bodyOrThrow().also {
        if (it.id != id) throw ProtocolFailure()
    }
    override suspend fun history(cursor: String?) = tasks.history(cursor).bodyOrThrow()
}
