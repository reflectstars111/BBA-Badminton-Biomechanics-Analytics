package app.bba.replay.data

import java.io.ByteArrayInputStream
import kotlinx.coroutines.runBlocking
import okhttp3.HttpUrl.Companion.toHttpUrl
import okhttp3.MultipartBody
import okhttp3.Protocol
import okhttp3.Request
import okhttp3.Response
import okhttp3.ResponseBody.Companion.toResponseBody
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import org.junit.Assert.*
import org.junit.Test

class WorkflowTransportTest {
    @Test fun uploadsFixedLengthMultipartAndReportsBytesSent() = runBlocking {
        MockWebServer().use { server ->
            server.enqueue(MockResponse().setResponseCode(201).setBody(
                """{"upload_id":"u1","file_name":"clip.mp4","width":1280,"height":720,"fps":30,"frame_count":120,"duration_ms":4000,"retention_days":8}"""
            ))
            val api = retrofit(server.url("/api/v1/"), httpClient().build()).create(UploadApi::class.java)
            val payload = ByteArray(128 * 1024) { 'X'.code.toByte() }
            val progress = mutableListOf<Long>()
            val file = StreamingVideoBody(payload.size.toLong(), { ByteArrayInputStream(payload) }, { progress += it })
            val uploaded = api.upload(MultipartBody.Part.createFormData("file", "clip.mp4", file)).bodyOrThrow()
            val call = server.takeRequest()
            assertEquals("u1", uploaded.id)
            assertEquals("/api/v1/uploads", call.path)
            assertNull(call.getHeader("Transfer-Encoding"))
            assertEquals(call.bodySize, call.getHeader("Content-Length")?.toLong())
            assertTrue(call.body.readUtf8().contains("name=\"file\"; filename=\"clip.mp4\""))
            assertEquals(0L, progress.first())
            assertEquals(payload.size.toLong(), progress.last())
        }
    }

    @Test fun authenticatedClientDeliversBearerOnlyToTrustedOriginAndSignals401() {
        val base = "https://bba.example/api/v1/".toHttpUrl()
        val invalidated = mutableListOf<String>()
        val connection = RealConnection(base, { "test-session" }, { invalidated += it })
        val client = connection.media.newBuilder().addInterceptor { chain ->
            val request = chain.request()
            assertEquals("Bearer test-session", request.header("Authorization"))
            assertEquals("bytes=0-1023", request.header("Range"))
            Response.Builder().request(request).protocol(Protocol.HTTP_1_1).code(401)
                .message("Unauthorized").body("".toResponseBody()).build()
        }.build()
        val request = Request.Builder().url(base.resolve("media/a")!!).header("Range", "bytes=0-1023").build()
        client.newCall(request).execute().use { assertEquals(401, it.code) }
        assertEquals(listOf("test-session"), invalidated)
        for (url in listOf("https://other.example/api/v1/media/a", "http://bba.example/api/v1/media/a")) {
            assertThrows(ProtocolFailure::class.java) {
                client.newCall(request.newBuilder().url(url).build()).execute().close()
            }
        }
    }

    @Test fun previewAndSubmissionUseAllFourParameterCombinations() = runBlocking {
        MockWebServer().use { server ->
            val api = retrofit(server.url("/api/v1/"), httpClient().build()).create(TaskApi::class.java)
            InputKind.entries.forEach { kind ->
                ViewKind.entries.forEach { view ->
                    val options = CaptureOptions(kind, view)
                    server.enqueue(MockResponse().setBody(
                        """{"upload_id":"u1","preview_id":"p1","input_kind":"${kind.wire}","view_kind":"${view.wire}","frame":45,"width":1280,"height":720,"media_url":"/api/v1/media/demo","reference_points":[0.3,0.2,0.7,0.2,1.1,1.1,-0.1,1.1],"warnings":[]}"""
                    ))
                    val preview = api.preview("u1", kind.wire, view.wire, 45).bodyOrThrow()
                    val request = AnalysisRequest(preview, options, requireNotNull(preview.reference))
                    assertEquals("/api/v1/uploads/u1/preview?input_kind=${kind.wire}&view_kind=${view.wire}&frame=45",
                        server.takeRequest().path)
                    server.enqueue(MockResponse().setResponseCode(202).setBody(
                        """{"analysis_id":"a1","status":"queued","stage":null,"progress_pct":null,"eta_s":null,"reason":null,"report_ready":false}"""
                    ))
                    assertEquals("a1", api.create("saved-key", request).bodyOrThrow().id)
                    val submitted = server.takeRequest()
                    assertEquals("saved-key", submitted.getHeader("Idempotency-Key"))
                    assertEquals(request, moshi.adapter(AnalysisRequest::class.java).fromJson(submitted.body.readUtf8()))
                }
            }
        }
    }
}
