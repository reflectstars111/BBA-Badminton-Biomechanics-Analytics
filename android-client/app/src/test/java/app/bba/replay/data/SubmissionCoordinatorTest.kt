package app.bba.replay.data

import app.bba.replay.ui.shouldPollAfterFailure
import java.io.IOException
import kotlinx.coroutines.async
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

    private class Journal : SubmissionStorage {
        var entry: TaskSubmission? = null
        override suspend fun read() = entry
        override suspend fun save(value: TaskSubmission) { entry = value }
        override suspend fun clear() { entry = null }
    }

    private class Tasks(private val journal: Journal, private val dropFirstResponse: Boolean = false) : WorkflowRepository {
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
            if (dropFirstResponse && keys.size == 1) throw IOException("Response lost")
            return AnalysisTask(id, "queued", null, null, null, null, false)
        }

        override suspend fun task(id: String): AnalysisTask {
            queries += id
            return AnalysisTask(id, "running", "pose", 30.0, 2, null, false)
        }

        override suspend fun upload(file: MultipartBody.Part?) = error("Unexpected upload")
        override suspend fun preview(upload: UploadInfo, options: CaptureOptions, frame: Int?) = error("Unexpected preview")
        override suspend fun history(cursor: String?) = error("Unexpected history")
    }
}
