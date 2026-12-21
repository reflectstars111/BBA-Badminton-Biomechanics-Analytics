package app.bba.replay.data

import app.bba.replay.ui.AnnotatedPracticeSession
import kotlinx.coroutines.runBlocking
import okhttp3.HttpUrl.Companion.toHttpUrl
import okhttp3.Request
import okhttp3.Protocol
import okhttp3.Response
import okhttp3.ResponseBody.Companion.toResponseBody
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import org.junit.Assert.*
import org.junit.Test

class AnnotatedPracticeTest {
    private val questionId = "q-test"
    private val players = mapOf("p1" to "甲", "p2" to "乙")
    private fun preview(slot: PracticeSlot) = AnnotatedPreview(slot, "/api/v1/practice/$questionId/clips/$slot/preview", listOf(100, 500))
    private fun replay(slot: PracticeSlot) = AnnotatedReveal(slot, "/api/v1/practice/$questionId/clips/$slot/replay",
        "match-$slot", "source-$slot", "001", listOf(10, 22, 40), listOf(100, 500, 1100), listOf("主动", "受压", "主动"),
        listOf("吊球", "挑球", "杀球"))
    private fun score(result: AnnotatedResult? = null) = AnnotatedScorecard("bank-test", "annotated_three_shot_v1", players,
        listOf(AnnotatedQuestion(questionId, "p1", "p2", "near", listOf(preview(PracticeSlot.B), preview(PracticeSlot.A)), result)),
        correct = if (result?.correct == true) 1 else 0, counted = if (result?.correct != null) 1 else 0,
        skipped = if (result?.choice == AnnotatedChoice.UNSURE) 1 else 0)
    private fun response(value: AnnotatedScorecard) = MockResponse().setBody(moshi.adapter(AnnotatedScorecard::class.java).toJson(value))

    @Test fun bothActualEndEventsRequiredAndUncertainAnswerReconcilesServerScore() = runBlocking {
        MockWebServer().use { server ->
            server.enqueue(response(score()))
            val result = AnnotatedResult(AnnotatedChoice.UNSURE, PracticeSlot.B, null,
                listOf(replay(PracticeSlot.B), replay(PracticeSlot.A)))
            // The answer may have committed despite a failed gateway response.
            server.enqueue(MockResponse().setResponseCode(503))
            server.enqueue(response(score(result)))
            server.enqueue(response(score(result)))
            val client = httpClient().build()
            val repository = RealAnnotatedPracticeRepository(server.url("/api/v1/"), client, client)
            val session = AnnotatedPracticeSession(repository)
            session.load()
            assertEquals(questionId, session.questionId)
            assertTrue(session.clipUrl!!.endsWith("/A/preview"))
            session.choose(AnnotatedChoice.A)
            assertFalse(session.canSubmit)
            val old = requireNotNull(session.clipKey)
            session.selectSlot(PracticeSlot.B)
            session.watchedToEnd(old)
            assertTrue(session.watched.isEmpty())
            session.watchedToEnd(requireNotNull(session.clipKey))
            assertFalse(session.canSubmit)
            session.selectSlot(PracticeSlot.A)
            session.watchedToEnd(requireNotNull(session.clipKey))
            session.choose(AnnotatedChoice.UNSURE)
            assertTrue(session.canSubmit)
            session.submit()
            assertEquals(result.choice, session.question?.result?.choice)
            assertEquals(1, session.card?.skipped)
            assertEquals(0, session.card?.counted)
            assertNull(session.card?.accuracy)
            assertTrue(session.clipUrl!!.endsWith("/A/replay"))
            session.submit()
            assertEquals(3, server.requestCount)
            val rebuilt = AnnotatedPracticeSession(repository)
            rebuilt.load()
            assertNull(rebuilt.questionId)
            rebuilt.selectQuestion(questionId)
            assertEquals(result.choice, rebuilt.question?.result?.choice)
            assertTrue(rebuilt.clipUrl!!.endsWith("/A/replay"))
            assertEquals("GET", server.takeRequest().method)
            val post = server.takeRequest()
            assertEquals("/api/v1/practice/$questionId/answer", post.path)
            assertEquals(AnnotatedVote(AnnotatedChoice.UNSURE), moshi.adapter(AnnotatedVote::class.java).fromJson(post.body.readUtf8()))
            assertEquals("GET", server.takeRequest().method)
            assertEquals("GET", server.takeRequest().method)
            assertEquals(4, server.requestCount)
        }
    }

    @Test fun practicePathValidationDoesNotRelaxReportMediaOrAuthentication() {
        val base = "https://bba.example/api/v1/".toHttpUrl()
        val value = practiceMediaUrl(base, preview(PracticeSlot.A).url, questionId, PracticeSlot.A, false)
        val connection = RealConnection(base, { "synthetic-token" })
        var calls = 0
        val transport = connection.media.newBuilder().addInterceptor { chain ->
            calls++
            assertEquals("Bearer synthetic-token", chain.request().header("Authorization"))
            assertEquals("bytes=0-31", chain.request().header("Range"))
            Response.Builder().request(chain.request()).protocol(Protocol.HTTP_1_1).code(206)
                .message("Partial").body("sample".toResponseBody()).build()
        }.build()
        transport.newCall(Request.Builder().url(value).header("Range", "bytes=0-31").build()).execute().close()
        assertEquals(1, calls)
        listOf("https://outside.example/api/v1/practice/$questionId/clips/A/preview",
            "/api/v1/practice/other/clips/A/preview", preview(PracticeSlot.B).url, replay(PracticeSlot.A).url,
            "/api/v1/media/demo").forEach { invalid ->
            assertThrows(ProtocolFailure::class.java) { practiceMediaUrl(base, invalid, questionId, PracticeSlot.A, false) }
        }
        assertThrows(ProtocolFailure::class.java) { mediaUrl(base, value) }
        assertTrue(mediaUrl(base, "/api/v1/media/demo").endsWith("/media/demo"))
        assertThrows(ProtocolFailure::class.java) {
            transport.newCall(Request.Builder().url("https://outside.example/api/v1/practice/x/clips/A/preview").build()).execute().close()
        }
        assertEquals(1, calls)
    }

    @Test fun previewRequiredResetsViewingThenServerCountsConfirmedAnswerOnce() = runBlocking {
        MockWebServer().use { server ->
            val result = AnnotatedResult(AnnotatedChoice.B, PracticeSlot.B, true,
                listOf(replay(PracticeSlot.A), replay(PracticeSlot.B)))
            server.enqueue(response(score()))
            server.enqueue(MockResponse().setResponseCode(409).setBody("""{"error":{"code":"PREVIEW_REQUIRED"}}"""))
            server.enqueue(response(score(result)))
            val client = httpClient().build()
            val session = AnnotatedPracticeSession(RealAnnotatedPracticeRepository(server.url("/api/v1/"), client, client))
            session.load()
            fun watchBoth() {
                session.selectSlot(PracticeSlot.A)
                session.watchedToEnd(requireNotNull(session.clipKey))
                session.selectSlot(PracticeSlot.B)
                session.watchedToEnd(requireNotNull(session.clipKey))
                session.choose(AnnotatedChoice.B)
            }
            watchBoth()
            session.submit()
            assertTrue(session.watched.isEmpty())
            assertFalse(session.canSubmit)
            assertNull(session.question?.result)
            watchBoth()
            session.submit()
            assertEquals(1, session.card?.correct)
            assertEquals(1, session.card?.counted)
            assertEquals(1.0, session.card?.accuracy)
            assertEquals(AnnotatedChoice.B, session.question?.result?.choice)
            session.choose(AnnotatedChoice.A)
            session.submit()
            assertEquals(3, server.requestCount)
        }
    }

    @Test fun malformedAnswerResponseKeepsOriginalChoiceUntilCheckedAndRetried() = runBlocking {
        MockWebServer().use { server ->
            val result = AnnotatedResult(AnnotatedChoice.A, PracticeSlot.A, true,
                listOf(replay(PracticeSlot.A), replay(PracticeSlot.B)))
            server.enqueue(response(score()))
            server.enqueue(MockResponse().setBody("""{"invalid":true}"""))
            server.enqueue(response(score()))
            server.enqueue(response(score()))
            server.enqueue(response(score(result)))
            val client = httpClient().build()
            val session = AnnotatedPracticeSession(RealAnnotatedPracticeRepository(server.url("/api/v1/"), client, client))
            session.load()
            session.watchedToEnd(requireNotNull(session.clipKey))
            session.selectSlot(PracticeSlot.B)
            session.watchedToEnd(requireNotNull(session.clipKey))
            session.choose(AnnotatedChoice.A)
            session.submit()
            assertTrue(session.awaitingConfirmation)
            assertEquals(3, server.requestCount)
            session.choose(AnnotatedChoice.B)
            assertEquals(AnnotatedChoice.A, session.choice)
            session.submit()
            assertEquals(AnnotatedChoice.A, session.question?.result?.choice)
            assertEquals(1, session.card?.counted)
            val requests = List(5) { server.takeRequest() }
            assertEquals(listOf("GET", "POST", "GET", "GET", "POST"), requests.map { it.method })
            assertEquals(requests[1].body.readUtf8(), requests[4].body.readUtf8())
        }
    }

    @Test fun baselineAndIdentityUsePlayerMatchRevisionAndExactRallyId() {
        val records = listOf(
            BaselineRecord("1", "match", "keep", "2024-01-01", "甲", "p1", "m1", "场一", 39, 20),
            BaselineRecord("2", "match", "keep", "2024-02-01", "甲", "p1", "m2", "场二", 8, 4),
            BaselineRecord("3", "match", "escape", "2024-02-01", "乙", "p2", "m2", "场二", 0, 0))
        val baseline = MatchBaselines("bank", "dataset", "rev", players,
            listOf(MatchSource("m1", "s1", "2024-01-01", "赛事一")), records)
        assertEquals(20.0 / 39, baseline.forPlayer("p1").getValue("m1").single().ratio)
        assertEquals(4.0 / 8, baseline.forPlayer("p1").getValue("m2").single().ratio)
        assertNull(baseline.forPlayer("p2").getValue("m2").single().ratio)
        assertEquals("赛事一", baseline.source("m1")?.event)
        val report = ReplayReport("report", 2, "dual_side", "source", emptyList(),
            listOf(Rally("001", 0, 1000), Rally("1", 2000, 1000)), emptyList(), emptyList())
        val identity = ReportIdentity("report", 2, true, false, players,
            listOf(RallyIdentity("001", "p1", "p2", 0, 30), RallyIdentity("1", "p2", "p1", 60, 90)),
            listOf(IdentityChange(30, 60, "p1", "p2")))
        assertEquals("甲" to "乙", identity.names(report, "001"))
        assertEquals("乙" to "甲", identity.names(report, "1"))
        assertNull(identity.names(report, "01"))
        assertNull(identity.copy(unresolved = listOf("001")).names(report, "001"))
        assertNull(identity.copy(confirmed = false).names(report, "001"))
        assertNull(identity.names(report.copy(revision = 3), "001"))
        assertNull(identity.names(report.copy(scope = "near_only"), "001"))
        assertEquals(1, identity.observedChanges(report).size)
        assertFalse(identity.scoringAllowed)
    }
}
