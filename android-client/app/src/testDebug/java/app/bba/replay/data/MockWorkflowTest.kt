package app.bba.replay.data

import kotlinx.coroutines.runBlocking
import okhttp3.MultipartBody
import okhttp3.RequestBody.Companion.toRequestBody
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import org.junit.Assert.*
import org.junit.Test

class MockWorkflowTest {
    @Test fun demoUploadUsesEmptyJsonAndRefusesRealFile() = runBlocking {
        MockWebServer().use { server ->
            val repository = MockWorkflowRepository(server.url("/api/v1/"))
            val real = MultipartBody.Part.createFormData("file", "match.mp4", "video bytes".toRequestBody())
            assertTrue(runCatching { repository.upload(real) }.exceptionOrNull() is IllegalArgumentException)
            assertEquals(0, server.requestCount)

            server.enqueue(MockResponse().setResponseCode(201).addHeader("X-BBA-Mock", "true")
                .setBody("""{"upload_id":"u_demo","file_name":"demo.mp4","width":1280,"height":720,"fps":30,"frame_count":426,"duration_ms":14200}"""))
            assertEquals("u_demo", repository.upload(null).id)
            val sent = server.takeRequest()
            assertEquals("/api/v1/uploads", sent.path)
            assertEquals("{}", sent.body.readUtf8())
        }
    }
}
