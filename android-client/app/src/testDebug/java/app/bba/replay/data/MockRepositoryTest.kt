package app.bba.replay.data

import app.bba.replay.player.resolveEvidence
import kotlinx.coroutines.runBlocking
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import org.junit.Assert.*
import org.junit.Test
import java.io.File

class MockRepositoryTest {
    @Test fun repositoryUsesFixtureUrlsAndUtf8Question() = runBlocking {
        MockWebServer().use { server ->
            val fixtures = fixture()
            server.enqueue(mockResponse(requireNotNull(fixtures["report"])))
            server.enqueue(mockResponse(requireNotNull(fixtures["answer"])))
            server.enqueue(mockResponse(mapOf(
                "answer" to "没有匹配的连续三拍。",
                "sample_size" to 0,
                "evidence_ids" to emptyList<String>(),
                "mode" to "mock",
            )))
            val repository = MockRepository(server.url("/api/v1/"))
            val report = repository.report("a_demo")
            val question = "吊球后为什么转为被动？"
            val answer = repository.ask(report, "near", question)
            val window = requireNotNull(resolveEvidence(answer.evidence.single(), report.rallies))
            assertEquals(1, answer.sampleSize)
            assertEquals(listOf(3000L, 3600L, 4400L), window.shots.map { it.positionMs })
            assertEquals(server.url("/api/v1/media/demo.mp4").toString(), report.sourceUrl)
            assertTrue(repository.ask(report, "near", "这场比赛怎么练？").evidence.isEmpty())
            assertEquals("/api/v1/analyses/a_demo/report", server.takeRequest().path)
            val sent = server.takeRequest()
            assertEquals("POST", sent.method)
            assertEquals("/api/v1/analyses/a_demo/questions", sent.path)
            assertNull(sent.getHeader("Authorization"))
            assertEquals(QuestionBody("near", question),
                moshi.adapter(QuestionBody::class.java).fromJson(sent.body.readUtf8()))
        }
    }

    @Test fun mockClientRequiresServerMarkerAndRealClientRequiresHttps() = runBlocking {
        MockWebServer().use { server ->
            server.enqueue(MockResponse().setBody("{}"))
            val base = server.url("/api/v1/")
            assertTrue(runCatching { MockRepository(base).report("a_demo") }.exceptionOrNull() is ProtocolFailure)
            assertTrue(runCatching { RealReportRepository(base) { null } }.exceptionOrNull() is IllegalArgumentException)
        }
    }

    @Test fun mediaResolutionKeepsApiPrefixAndRejectsOtherOrigins() {
        val server = MockWebServer()
        server.use {
            val base = it.url("/api/v1/")
            assertEquals(it.url("/api/v1/media/id").toString(), mediaUrl(base, "/api/v1/media/id"))
            assertThrows(ProtocolFailure::class.java) { mediaUrl(base, "https://example.org/api/v1/media/id") }
            assertThrows(ProtocolFailure::class.java) { mediaUrl(base, "/api/v1/analyses/id") }
        }
    }

    private fun fixture(): Map<*, *> = requireNotNull(
        moshi.adapter(Map::class.java).fromJson(File(requireNotNull(System.getProperty("bba.fixtures"))).readText())
    )

    private fun mockResponse(body: Any?) = MockResponse()
        .addHeader("Content-Type", "application/json; charset=utf-8")
        .addHeader("X-BBA-Mock", "true")
        .setBody(moshi.adapter(Any::class.java).toJson(body))
}
