package app.bba.replay.data

import kotlinx.coroutines.runBlocking
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import org.junit.Assert.*
import org.junit.Test

class VideoPreparationTest {
    @Test fun preparationIntervalsAndLegacyUploadInfo() {
        assertEquals(listOf(1000L, 1000L, 1000L, 1000L, 1000L, 5000L, 5000L),
            (0..6).map(::preparationPollDelay))
        val json = """{"upload_id":"u","file_name":"demo.mp4","width":100,"height":100,"fps":30,"frame_count":60,"duration_ms":2000}"""
        val adapter = moshi.adapter(UploadInfo::class.java)
        val old = requireNotNull(adapter.fromJson(json))
        assertNull(old.preparationMethod)
        val newer = requireNotNull(adapter.fromJson(json.dropLast(1) + ""","preparation_method":"remux","gpu_count":0,"preparation_ms":610}"""))
        assertEquals("remux", newer.preparationMethod)
        assertEquals(610L, newer.preparationMs)
        assertTrue(AnalysisTask("t", "partial", null, 100.0, null, "reason", true).canOpenReport)
        assertFalse(AnalysisTask("t", "running", null, 99.0, null, null, true).canOpenReport)
        assertFalse(AnalysisTask("t", "success", null, 100.0, null, null, false).canOpenReport)
    }

    @Test fun readyTransferReturnsWithoutReadingSourceOrPollingAgain() = runBlocking {
        MockWebServer().use { server ->
            val hash = sha256(byteArrayOf(1, 2, 3))
            val saved = UploadResume("demo.mp4", 3, hash, "resume")
            val upload = UploadInfo("u", "demo.mp4", 100, 100, 30.0, 60, 2000, preparationMethod = "remux")
            val row = VideoTransfer("resume", saved.name, saved.size, 3, 3, verified = hash,
                parts = 1, received = listOf(0), sha256 = hash, state = "ready", upload = upload)
            server.enqueue(MockResponse().setBody(moshi.adapter(VideoTransfer::class.java).toJson(row)))
            val result = ResumableUpload(server.url("/api/v1/"), httpClient().build()).upload(
                saved, { error("Ready transfer must not read source") }, {}, {})
            assertEquals(upload, result)
            assertEquals(1, server.requestCount)
            assertEquals("GET", server.takeRequest().method)
        }
    }

    @Test fun jpegFallsBackOnlyWhenParameterExplicitlyRejected() = runBlocking {
        MockWebServer().use { server ->
            val api = retrofit(server.url("/api/v1/"), httpClient().build()).create(TaskApi::class.java)
            val preview = """{"upload_id":"u","preview_id":"p","frame":0,"width":1920,"height":1080,"image_url":"/api/v1/media/p.png","media_url":"/api/v1/media/v","reference_points":null,"warnings":[]}"""
            server.enqueue(MockResponse().setResponseCode(422).setBody(
                """{"detail":[{"loc":["query","image_format"],"msg":"unknown parameter"}]}"""))
            server.enqueue(MockResponse().setBody(preview))
            assertEquals("p", api.preferredPreview("u", CaptureOptions(), null).id)
            assertTrue(server.takeRequest().path!!.endsWith("&image_format=jpeg"))
            assertFalse(server.takeRequest().path!!.contains("image_format"))
            server.enqueue(MockResponse().setResponseCode(401))
            try { api.preferredPreview("u", CaptureOptions(), null); fail("Expected 401") }
            catch (problem: ApiFailure) { assertEquals(401, problem.status) }
            assertEquals(3, server.requestCount)
        }
    }
}
