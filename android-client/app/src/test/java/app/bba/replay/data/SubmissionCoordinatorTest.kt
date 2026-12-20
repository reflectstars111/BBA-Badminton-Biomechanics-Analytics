package app.bba.replay.data

import app.bba.replay.ui.shouldPollAfterFailure
import java.io.IOException
import kotlinx.coroutines.async
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.runBlocking
import okhttp3.MultipartBody
import okhttp3.OkHttpClient
import org.junit.Assert.*
import org.junit.Test

class SubmissionCoordinatorTest {
    private val request = AnalysisRequest("u1", "p1", "uncut", "low",
        listOf(.3, .2, .7, .2, .9, .9, .1, .9))

    @Test fun responseLossReusesPersistedKeyAndKnownIdOnlyQueries() = runBlocking {
        val journal = Journal()
        val server = Tasks(journal, dropFirstResponse = true)
        val first = SubmissionCoordinator(server, journal)
        assertTrue(runCatching { first.submit(request) }.exceptionOrNull() is IOException)
        assertNotNull(journal.entry)
        assertNull(journal.entry?.analysisId)

        val restored = SubmissionCoordinator(server, journal)
        assertEquals("a1", restored.resume()?.id)
        assertEquals("a1", restored.resume()?.id)
        assertEquals(2, server.keys.size)
        assertEquals(1, server.keys.distinct().size)
        assertEquals(listOf("a1"), server.queries)
    }

    @Test fun duplicateSubmissionsShareOneCreateAndConfirmedRetryUsesNewKey() = runBlocking {
        val journal = Journal()
        val server = Tasks(journal)
        val coordinator = SubmissionCoordinator(server, journal)
        val one = async { coordinator.submit(request, draftId = "draft1") }
        val two = async { coordinator.submit(request, draftId = "draft1") }
        assertEquals(one.await().id, two.await().id)
        assertEquals(1, server.keys.size)
        val retry = coordinator.submit(request, restartFrom = "a1")
        assertEquals("a2", retry.id)
        assertEquals("a3", coordinator.submit(request, draftId = "draft2").id)
        assertEquals(3, server.keys.distinct().size)
    }

    @Test fun lifecycleOnlyPollsActiveTasksAndTransientFailures() {
        val active = setOf("queued", "running")
        (active + setOf("success", "partial", "empty", "rejected", "failed")).forEach { status ->
            assertEquals(status in active, AnalysisTask("id", status, null, 0.0, null, null, false).active)
        }
        assertTrue(shouldPollAfterFailure(IOException()))
        assertTrue(shouldPollAfterFailure(ApiFailure(429, null)))
        assertFalse(shouldPollAfterFailure(ApiFailure(401, null)))
        assertFalse(shouldPollAfterFailure(ApiFailure(404, null)))
    }

    @Test fun expiredSessionRetainsPendingKeyButDiscardBlocksLateWrite() = runBlocking {
        val journal = Journal()
        val server = Tasks(journal, dropFirstResponse = true, failure = ApiFailure(401, null))
        val coordinator = SubmissionCoordinator(server, journal)
        assertEquals(401, (runCatching { coordinator.submit(request) }.exceptionOrNull() as ApiFailure).status)
        val key = journal.entry?.key
        assertNotNull(key)
        assertEquals("a1", coordinator.resume()?.id)
        assertEquals(listOf(key, key), server.keys)

        val privateJournal = Journal()
        val otherJournal = Journal()
        otherJournal.save(TaskSubmission("other-account", request))
        val entered = CompletableDeferred<Unit>()
        val received = CompletableDeferred<Unit>()
        val delayed = Tasks(privateJournal, beforeResponse = { entered.complete(Unit); received.await() })
        val work = async { runCatching { SubmissionCoordinator(delayed, privateJournal).submit(request) } }
        entered.await()
        privateJournal.access.discard()
        privateJournal.entry = null
        received.complete(Unit)
        assertTrue(work.await().exceptionOrNull() is CancellationException)
        assertNull(privateJournal.entry)
        assertEquals("other-account", otherJournal.entry?.key)
    }

    @Test fun onlyRecoverableCalibrationRejectionUsesOriginalCaptureOptions() {
        val task = AnalysisTask("a1", "rejected", "court_calibration", null, null, "四角", false)
        assertEquals(CaptureOptions(InputKind.UNCUT, ViewKind.LOW), task.calibrationRecovery(request))
        assertNull(task.calibrationRecovery(null))
        assertNull(task.copy(status = "empty").calibrationRecovery(request))
        assertNull(task.copy(stage = "player_tracking").calibrationRecovery(request))
    }

    @Test fun explicitConflictCanOnlyBeAbandonedByItsOwnKey() = runBlocking {
        val journal = Journal()
        val server = Tasks(journal, dropFirstResponse = true, failure = ApiFailure(409, null, "IDEMPOTENCY_CONFLICT"))
        val coordinator = SubmissionCoordinator(server, journal)
        assertTrue(runCatching { coordinator.submit(request, draftId = "draft") }.exceptionOrNull() is ApiFailure)
        val conflict = requireNotNull(journal.entry)
        assertTrue(conflict.conflict)
        assertFalse(coordinator.abandonConflict("different-key"))
        assertTrue(runCatching { coordinator.resume() }.exceptionOrNull() is PendingSubmission)
        assertEquals(1, server.keys.size)
        assertTrue(coordinator.abandonConflict(conflict.key))
        assertNull(journal.entry)
        coordinator.submit(request, draftId = "draft")
        assertEquals(2, server.keys.distinct().size)

        for (failure in listOf(ApiFailure(409, null, "PREVIEW_LIMIT"), ApiFailure(409, null), ApiFailure(401, null),
            ApiFailure(429, null), ApiFailure(503, null, retryable = false), IOException())) {
            val pending = Journal()
            val other = SubmissionCoordinator(Tasks(pending, dropFirstResponse = true, failure = failure), pending)
            runCatching { other.submit(request) }
            val entry = requireNotNull(pending.entry)
            assertFalse(entry.conflict)
            assertFalse(other.abandonConflict(entry.key))
            assertEquals(entry, pending.entry)
        }
    }

    private class Journal : SubmissionStorage {
        val access = AccountData()
        var entry: TaskSubmission? = null
        override suspend fun read() = access.access { entry }
        override suspend fun save(value: TaskSubmission) { access.access { entry = value } }
        override suspend fun clear() { access.access { entry = null } }
    }

    private class Tasks(
        private val journal: Journal, private val dropFirstResponse: Boolean = false,
        private val failure: IOException = IOException("Response lost"),
        private val beforeResponse: suspend () -> Unit = {},
    ) : WorkflowRepository {
        override val mediaClient = OkHttpClient()
        private val ids = mutableMapOf<String, String>()
        val keys = mutableListOf<String>()
        val queries = mutableListOf<String>()

        override suspend fun create(key: String, body: AnalysisRequest): AnalysisTask {
            assertEquals(key, journal.entry?.key)
            assertEquals(body, journal.entry?.request)
            assertNull(journal.entry?.analysisId)
            keys += key
            val id = ids.getOrPut(key) { "a${ids.size + 1}" }
            if (dropFirstResponse && keys.size == 1) throw failure
            beforeResponse()
            return AnalysisTask(id, "queued", null, null, null, null, false)
        }

        override suspend fun task(id: String): AnalysisTask {
            queries += id
            return AnalysisTask(id, "running", "pose", 30.0, 2, null, false)
        }

        override suspend fun upload(file: MultipartBody.Part?) = error("Unexpected upload")
        override suspend fun preview(uploadId: String, options: CaptureOptions, frame: Int?) = error("Unexpected preview")
        override suspend fun history(cursor: String?) = error("Unexpected history")
    }
}
