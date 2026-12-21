package app.bba.replay.data

import app.bba.replay.ui.PersonalTrainingSession
import kotlinx.coroutines.*
import okhttp3.HttpUrl.Companion.toHttpUrl
import okhttp3.Request
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import org.junit.Assert.*
import org.junit.Test
import java.util.concurrent.TimeUnit

class PersonalTrainingTest {
    private val main = PersonalTrainingScope("job-one")
    private val paired = PersonalTrainingScope(main.main, "job-two")
    private val names = mapOf("p1" to "选手 1", "p2" to "选手 2")
    private val original = IdentityEdit(1, 0, null, "", mapOf("003" to 2))
    private fun profile(id: String, settings: IdentityEdit = original) = ReportIdentity(
        id, settings.revision, confirmed = settings.players != null, scoringAllowed = false,
        players = settings.players?.let { mapOf("p1" to it[0], "p2" to it[1]) } ?: names,
        rallies = listOf(RallyIdentity("001", "p1", "p2", 0, 60), RallyIdentity("003", "p2", "p1", 90, 150)),
        changes = listOf(IdentityChange(60, 90, "p1", "p2")), unresolved = listOf("004"),
        matchId = "match-$id", sourceId = "source-$id", method = if (settings.players == null) "appearance" else "user",
        profileVersion = settings.profileVersion, matchConfirmed = settings.match.isNotBlank(),
    )
    private fun url(scope: PersonalTrainingScope, q: String, slot: PracticeSlot, type: String) =
        "/api/v1/analyses/${scope.main}/training/$q/clips/$slot/$type" +
            (scope.against?.let { "?against=$it" } ?: "")
    private fun card(
        scope: PersonalTrainingScope = main, bank: String = "bank-1",
        edit: IdentityEdit = original, resultChoice: PersonalChoice? = null,
        questionId: String = "q-one", empty: Boolean = false,
    ): PersonalTraining {
        val primary = profile(scope.main, edit)
        val peer = scope.against?.let { profile(it, edit) }
        val slots = scope.slots.toList().reversed()
        val clips = slots.map { AnnotatedPreview(it, url(scope, questionId, it, "preview"), listOf(100, 500)) }
        val answer = if (scope.against == null) PersonalChoice.ACTIVE else PersonalChoice.B
        val outcome = resultChoice?.let { choice ->
            PersonalOutcome(choice, answer, if (choice == PersonalChoice.UNSURE) null else choice == answer,
                slots.map {
                    val source = if (scope.against != null && it == PracticeSlot.A) requireNotNull(peer) else primary
                    AnnotatedReveal(it, url(scope, questionId, it, "replay"), source.matchId.orEmpty(), source.sourceId.orEmpty(),
                        "001", listOf(200, 240, 270), listOf(100, 500, 1100), listOf("主动", "受压", "主动"), listOf("吊球", "挑球", "杀球"))
                })
        }
        return PersonalTraining(bankId = bank, profile = primary, settings = edit, peer = peer,
            players = primary.players, records = listOf(
                BaselineRecord("r1", "match", "keep", "2024-01-01", "甲", "p1", requireNotNull(primary.matchId), "场一", 4, 0),
                BaselineRecord("r2", "match", "create", "2024-01-01", "甲", "p1", primary.matchId, "场一", 0, 0)),
            windows = 3, questions = if (empty) emptyList() else listOf(PersonalDrill(questionId, "p1", "p2", "near", clips, outcome)),
            correct = if (outcome?.correct == true) 1 else 0, counted = if (outcome?.correct != null) 1 else 0,
            skipped = if (resultChoice == PersonalChoice.UNSURE) 1 else 0,
            reasons = if (empty) listOf("两场尚未确认独立场次") else emptyList())
    }
    private fun response(card: PersonalTraining) = MockResponse().setBody(moshi.adapter(PersonalTraining::class.java).toJson(card))
    private fun repository(server: MockWebServer): RealPersonalTrainingRepository {
        val client = httpClient().build()
        return RealPersonalTrainingRepository(server.url("/api/v1/"), client, client)
    }

    @Test fun anonymousSingleClipUnlocksOnlySingleChoicesAndRevealsUncountedAnswer() = runBlocking {
        MockWebServer().use { server ->
            server.enqueue(response(card()))
            server.enqueue(response(card(resultChoice = PersonalChoice.UNSURE)))
            val session = PersonalTrainingSession(repository(server), main.main)
            session.load()
            assertFalse(requireNotNull(session.data).profile.scoringAllowed)
            assertFalse(requireNotNull(session.data).profile.confirmed)
            assertEquals("选手 1" to "选手 2", session.data?.profile?.personalNames("001"))
            assertNull(session.data?.profile?.personalNames("004"))
            assertEquals(3, session.data?.windows)
            assertNull(session.clipKey)
            session.start()
            assertTrue(session.clipUrl!!.endsWith("/A/preview"))
            session.choose(PersonalChoice.ACTIVE)
            assertFalse(session.canSubmit)
            session.watchedToEnd(requireNotNull(session.clipKey))
            session.choose(PersonalChoice.A)
            assertFalse(session.canSubmit)
            session.choose(PersonalChoice.UNSURE)
            assertTrue(session.canSubmit)
            session.submit()
            assertEquals(1, session.data?.skipped)
            assertNull(session.data?.accuracy)
            assertEquals(PersonalChoice.ACTIVE, session.question?.result?.answer)
            assertTrue(session.clipUrl!!.endsWith("/A/replay"))
            assertEquals(1100L, session.question?.result?.clips?.first()?.clipMs?.last())
            assertEquals(270L, session.question?.result?.clips?.first()?.sourceFrames?.last())
            assertEquals(2, server.requestCount)
            assertEquals("/api/v1/analyses/job-one/training", server.takeRequest().path)
            val submitted = server.takeRequest()
            assertEquals("/api/v1/analyses/job-one/training/q-one/answer", submitted.path)
            assertEquals(PersonalVote(PersonalChoice.UNSURE), moshi.adapter(PersonalVote::class.java).fromJson(submitted.body.readUtf8()))
        }
    }

    @Test fun comparisonWatchesBothClipsAndReconcilesAgainstAfterUncertainAnswer() = runBlocking {
        MockWebServer().use { server ->
            server.enqueue(response(card()))
            server.enqueue(response(card(paired)))
            server.enqueue(MockResponse().setResponseCode(206).setBody("A-preview"))
            server.enqueue(MockResponse().setResponseCode(206).setBody("B-preview"))
            server.enqueue(MockResponse().setResponseCode(503))
            server.enqueue(response(card(paired, resultChoice = PersonalChoice.B)))
            server.enqueue(MockResponse().setResponseCode(206).setBody("B-replay"))
            val repository = repository(server)
            val session = PersonalTrainingSession(repository, main.main)
            fun requestClip() {
                repository.mediaClient.newCall(Request.Builder().url(requireNotNull(session.clipUrl))
                    .header("Range", "bytes=0-31").build()).execute().use { assertEquals(206, it.code) }
            }
            session.load()
            session.start()
            val stale = requireNotNull(session.clipKey)
            session.load(paired)
            session.start()
            assertTrue(session.clipUrl!!.endsWith("/A/preview?against=job-two"))
            session.watchedToEnd(stale)
            assertTrue(session.watched.isEmpty())
            val a = requireNotNull(session.clipKey)
            requestClip()
            session.watchedToEnd(a)
            session.choose(PersonalChoice.B)
            assertFalse(session.canSubmit)
            session.selectSlot(PracticeSlot.B)
            session.watchedToEnd(a)
            assertEquals(setOf(PracticeSlot.A), session.watched)
            requestClip()
            session.watchedToEnd(requireNotNull(session.clipKey))
            session.choose(PersonalChoice.PRESSURED)
            assertFalse(session.canSubmit)
            session.choose(PersonalChoice.B)
            session.submit()
            assertEquals(1, session.data?.counted)
            assertEquals(1, session.data?.correct)
            assertTrue(session.clipUrl!!.endsWith("/B/replay?against=job-two"))
            requestClip()
            assertEquals("source-job-two", session.question?.result?.clips?.single { it.slot == PracticeSlot.A }?.sourceId)
            assertEquals("source-job-one", session.question?.result?.clips?.single { it.slot == PracticeSlot.B }?.sourceId)
            val requests = List(7) { server.takeRequest() }
            assertEquals(listOf("GET", "GET", "GET", "GET", "POST", "GET", "GET"), requests.map { it.method })
            assertTrue(requests.drop(1).all { it.path!!.endsWith("?against=job-two") })
            assertTrue(requests[2].path!!.contains("/A/preview"))
            assertTrue(requests[3].path!!.contains("/B/preview"))
            assertTrue(requests[6].path!!.contains("/B/replay"))
            assertTrue(listOf(2, 3, 6).all { requests[it].getHeader("Range") == "bytes=0-31" })
            assertEquals(7, server.requestCount)
        }
    }

    @Test fun mediaPathsAndIneligibleEmptyBankAreBoundToCurrentScope() = runBlocking {
        val base = "https://bba.example/api/v1/".toHttpUrl()
        val valid = url(paired, "q-one", PracticeSlot.A, "preview")
        assertEquals("job-two", personalMediaUrl(base, valid, paired, "q-one", PracticeSlot.A, false).toHttpUrl().queryParameter("against"))
        listOf(valid.replace("job-two", "other"), "$valid&against=job-two", valid.replace("job-one", "other"),
            valid.replace("q-one", "other"), valid.replace("preview", "replay"),
            "https://outside.example$valid", valid.substringBefore('?')).forEach {
            assertThrows(ProtocolFailure::class.java) { personalMediaUrl(base, it, paired, "q-one", PracticeSlot.A, false) }
        }
        assertThrows(ProtocolFailure::class.java) { personalMediaUrl(base, valid, main, "q-one", PracticeSlot.A, false) }
        assertThrows(ProtocolFailure::class.java) { practiceMediaUrl(base, "/api/v1/practice/q-one/clips/A/preview?against=job-two", "q-one", PracticeSlot.A, false) }
        MockWebServer().use { server ->
            server.enqueue(response(card()))
            server.enqueue(response(card(paired, bank = "", empty = true)))
            val session = PersonalTrainingSession(repository(server), main.main)
            session.load()
            session.load(paired)
            assertEquals("", session.data?.bankId)
            assertTrue(session.data?.questions.orEmpty().isEmpty())
            assertEquals(listOf("两场尚未确认独立场次"), session.data?.reasons)
            assertNotNull(session.single)
            assertFalse(session.canSubmit)
            session.submit()
            assertEquals(2, server.requestCount)
        }
    }

    @Test fun switchingComparisonIgnoresLateResponseAndOldQuestionEvents() = runBlocking {
        MockWebServer().use { server ->
            val right = PersonalTrainingScope(main.main, "job-three")
            server.enqueue(response(card(paired)).setBodyDelay(400, TimeUnit.MILLISECONDS))
            server.enqueue(response(card(right, bank = "new-bank")))
            val session = PersonalTrainingSession(repository(server), main.main)
            val old = async { session.load(paired) }
            withContext(Dispatchers.IO) { assertNotNull(server.takeRequest(3, TimeUnit.SECONDS)) }
            session.load(right)
            old.await()
            assertEquals(right, session.scope)
            assertEquals("new-bank", session.data?.bankId)
            assertEquals("job-three", session.data?.peer?.analysisId)
        }
    }

    @Test fun identityWholeEditPreservesOverridesAndConflictRequiresNewDraft() = runBlocking {
        MockWebServer().use { server ->
            val remoteEdit = original.copy(profileVersion = 1, match = "其它场次")
            val desired = remoteEdit.copy(players = listOf("甲", "乙"), match = "本场", nearByRally = mapOf("003" to 2, "001" to 1))
            val saved = desired.copy(profileVersion = 2)
            server.enqueue(response(card()))
            server.enqueue(MockResponse().setResponseCode(409).setBody("""{"error":{"code":"TRAINING_CHANGED"}}"""))
            server.enqueue(response(card(edit = remoteEdit, bank = "updated-bank")))
            server.enqueue(response(card(edit = saved, bank = "saved-bank")))
            val session = PersonalTrainingSession(repository(server), main.main)
            session.load()
            assertTrue(session.canEdit)
            assertTrue(session.saveIdentity(original, original))
            assertEquals(1, server.requestCount)
            val oldDraft = original.copy(players = listOf("甲", "乙")).withNear("001", 1)
            assertEquals(mapOf("003" to 2, "001" to 1), oldDraft.nearByRally)
            assertTrue(session.saveIdentity(original, oldDraft))
            assertEquals(remoteEdit, session.data?.settings)
            assertTrue(session.saveIdentity(original, oldDraft))
            assertEquals(3, server.requestCount)
            assertTrue(session.saveIdentity(remoteEdit, desired))
            assertEquals(saved, session.data?.settings)
            assertEquals("saved-bank", session.data?.bankId)
            assertEquals(1, session.data?.profile?.revision)
            assertEquals(2, session.data?.profile?.profileVersion)
            assertTrue(session.watched.isEmpty())
            assertFalse(session.started)
            val requests = List(4) { server.takeRequest() }
            assertEquals(listOf("GET", "PUT", "GET", "PUT"), requests.map { it.method })
            val adapter = moshi.adapter(IdentityEdit::class.java)
            assertEquals(oldDraft, adapter.fromJson(requests[1].body.readUtf8()))
            assertEquals(desired, adapter.fromJson(requests[3].body.readUtf8()))
            assertEquals("/api/v1/analyses/job-one/training/identity", requests[3].path)
        }
    }

    @Test fun anonymousResetUsesExplicitNullAndChecksUncertainIdentityResponse() = runBlocking {
        MockWebServer().use { server ->
            val named = original.copy(profileVersion = 2, players = listOf("甲", "乙"), match = "场次")
            val reset = named.anonymous()
            server.enqueue(response(card(edit = named, bank = "prior")))
            server.enqueue(MockResponse().setResponseCode(503))
            server.enqueue(response(card(edit = reset.copy(profileVersion = 3), bank = "new")))
            val session = PersonalTrainingSession(repository(server), main.main)
            session.load()
            assertTrue(session.saveIdentity(named, reset))
            assertEquals(reset.copy(profileVersion = 3), session.data?.settings)
            assertEquals(3, server.requestCount)
            val calls = List(3) { server.takeRequest() }
            val body = calls[1].body.readUtf8()
            assertTrue(body.contains("\"players\":null"))
            assertEquals(reset, moshi.adapter(IdentityEdit::class.java).fromJson(body))
            assertEquals(listOf("GET", "PUT", "GET"), calls.map { it.method })
        }
    }

    @Test fun revisionChangeClearsOldAnswerAndBaselineDoesNotCombineMatches() = runBlocking {
        MockWebServer().use { server ->
            server.enqueue(response(card()))
            server.enqueue(MockResponse().setResponseCode(409).setBody("""{"error":{"code":"TRAINING_CHANGED"}}"""))
            server.enqueue(response(card(bank = "new", edit = original.copy(revision = 2))))
            val session = PersonalTrainingSession(repository(server), main.main)
            session.load()
            session.start()
            val old = requireNotNull(session.clipKey)
            session.watchedToEnd(old)
            session.choose(PersonalChoice.ACTIVE)
            session.submit()
            assertEquals("new", session.data?.bankId)
            session.start()
            session.watchedToEnd(old)
            assertFalse(session.canSubmit)
            assertTrue(session.watched.isEmpty())
            assertEquals(3, server.requestCount)
            val grouped = requireNotNull(session.data).records.baselineByMatch("p1")
            assertEquals(0.0, grouped.values.single().single { it.k == "keep" }.ratio)
            assertNull(grouped.values.single().single { it.k == "create" }.ratio)
            assertTrue(requireNotNull(session.data).records.baselineByMatch("p2").isEmpty())
            val one = grouped.values.single().first()
            assertEquals(2, (listOf(one, one.copy(matchId = "other", id = "other"))).baselineByMatch("p1").size)
        }
    }
}
