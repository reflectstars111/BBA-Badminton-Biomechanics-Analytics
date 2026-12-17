package app.bba.replay.data

import okhttp3.HttpUrl
import okhttp3.MultipartBody
import retrofit2.Response
import retrofit2.http.Body
import retrofit2.http.POST

internal class MockWorkflowRepository(private val base: HttpUrl) : WorkflowRepository {
    override val mediaClient = httpClient().build()
    private val network = retrofit(base, httpClient().addInterceptor { chain ->
        val response = chain.proceed(chain.request())
        if (response.header("X-BBA-Mock") != "true") {
            response.close()
            throw ProtocolFailure()
        }
        response
    }.build())
    private val tasks = network.create(TaskApi::class.java)
    private val uploads = network.create(MockUploadApi::class.java)

    override suspend fun upload(file: MultipartBody.Part?): UploadInfo {
        require(file == null)
        return uploads.upload(emptyMap()).bodyOrThrow()
    }

    override suspend fun preview(upload: UploadInfo, options: CaptureOptions, frame: Int?): CourtPreview {
        val result = tasks.preview(upload.id, options.input.wire, options.view.wire, null).bodyOrThrow()
        if (result.uploadId != upload.id) throw ProtocolFailure()
        return result.copy(mediaUrl = mediaUrl(base, result.mediaUrl))
    }

    override suspend fun create(key: String, body: AnalysisRequest) = tasks.create(key, body).bodyOrThrow()
    override suspend fun task(id: String) = tasks.task(id).bodyOrThrow()
    override suspend fun history(cursor: String?) = tasks.history(cursor).bodyOrThrow()
}

internal interface MockUploadApi {
    @POST("uploads") suspend fun upload(@Body body: Map<String, String>): Response<UploadInfo>
}
