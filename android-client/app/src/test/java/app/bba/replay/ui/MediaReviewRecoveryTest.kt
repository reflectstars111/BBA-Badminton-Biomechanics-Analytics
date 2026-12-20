package app.bba.replay.ui

import app.bba.replay.data.*
import app.bba.replay.player.*
import java.io.IOException
import java.util.concurrent.TimeUnit
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.withTimeout
import okhttp3.OkHttpClient
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import org.junit.Assert.*
import org.junit.Test

class MediaReviewRecoveryTest {
    private val source = "https://example.invalid/api/v1/media/source"
    private val analysis = "https://example.invalid/api/v1/media/analysis"
    private val shot = Shot(250, "near", "发球", "confirmed", "主动", 10, "近端主动")
    private val second = Shot(750, "far", "吊球", "candidate", "被动", 30, "未标注")
    private val rally = Rally("001", 4000, 2000, 1000, 1080, 40.0, listOf(shot, second))
    private val report = ReplayReport("sample", 1, "dual_side", source, emptyList(), listOf(rally),
        emptyList(), emptyList(), analysisVideoUrl = analysis)
    private val bookmark = ReplayBookmark(VideoTrack.ANALYSIS, 4250, 320, .75f, true)

    @Test fun mediaRefreshRetainsSeparateTracksAndNeverPreparesBlockedAddress() {
        assertEquals(MediaFailure.AUTHENTICATION, mediaFailure(401))
        assertEquals(MediaFailure.FORBIDDEN, mediaFailure(403))
        assertEquals(MediaFailure.EXPIRED, mediaFailure(404))
        assertEquals(MediaFailure.EXPIRED, mediaFailure(410))
        assertEquals(MediaFailure.TEMPORARY, mediaFailure(null))
        val previous = MediaAddresses(source, analysis)
        val same = planMediaUpdate(previous, previous, bookmark.track, bookmark, true, setOf(analysis))
        assertTrue(same.unavailable)
        assertFalse(same.prepare)
        assertEquals(bookmark, same.bookmark)
        val fresh = planMediaUpdate(previous, previous.copy(analysis = "$analysis-new"), bookmark.track, bookmark, true, setOf(analysis))
        assertTrue(fresh.prepare)
        assertFalse(fresh.unavailable)
        assertEquals(bookmark, fresh.bookmark)
        val fallback = planMediaUpdate(previous, previous.copy(analysis = null), bookmark.track, bookmark, true, setOf(analysis))
        assertEquals(VideoTrack.SOURCE, fallback.bookmark.track)
        assertEquals(4250L, fallback.bookmark.sourceMs)
        assertEquals(320L, fallback.bookmark.analysisMs)
        val changed = planMediaUpdate(previous, previous, bookmark.track, bookmark, false, emptySet())
        assertEquals(0L, changed.bookmark.sourceMs)
        assertEquals(0L, changed.bookmark.analysisMs)
        assertEquals(VideoTrack.SOURCE, changed.bookmark.track)
    }

    @Test fun fiveOperationsSerializeOnlyContractFieldsAndRejectInvalidFrames() {
        val existing = requireNotNull(ReviewDraft.existing(report, "001", 10))
        assertEquals("近端主动", existing.pressure)
        val confirm = requireNotNull(existing.check(report).action)
        val pressure = requireNotNull(existing.copy(op = ReviewOp.PRESSURE, pressure = "均势").check(report).action)
        val exclude = requireNotNull(existing.copy(op = ReviewOp.EXCLUDE).check(report).action)
        val add = requireNotNull(ReviewDraft.add(report, "001")).copy(frameInput = "40", side = "near", stroke = "挑球")
        val addAction = requireNotNull(add.check(report).action)
        val undo = requireNotNull(ReviewDraft(ReviewOp.UNDO).check(report).action)
        val adapter = moshi.adapter(ReviewAction::class.java)
        val maps = listOf(confirm, addAction, pressure, exclude, undo).map { action ->
            moshi.adapter(Map::class.java).fromJson(adapter.toJson(action))!!
        }
        val base = setOf("revision", "op")
        assertEquals(base + setOf("rally_id", "frame", "side", "stroke", "pressure"), maps[0].keys)
        assertEquals(maps[0].keys, maps[1].keys)
        assertEquals(base + setOf("rally_id", "frame", "pressure"), maps[2].keys)
        assertEquals(base + setOf("rally_id", "frame"), maps[3].keys)
        assertEquals(base, maps[4].keys)
        assertEquals(listOf("confirm", "add", "pressure", "exclude", "undo"), maps.map { it["op"] })
        assertEquals("001", maps[0]["rally_id"])
        assertEquals(10L, confirm.frame)
        assertEquals(40L, addAction.frame)
        for (invalid in listOf("-1", "80", "10", "3", "1000", "")) assertNull(add.copy(frameInput = invalid).check(report).action)
        assertNull(add.copy(stroke = "发球").check(report).action)
        assertNull(existing.copy(stroke = null).check(report).action)
        assertNull(existing.copy(pressure = null).check(report).action)
        val partial = report.copy(rallies = listOf(rally.copy(events = null)), evidence = listOf(Evidence("e", "001", "experimental", listOf(shot))))
        assertNull(ReviewDraft.existing(partial, "001", 10)); assertNull(ReviewDraft.add(partial, "001"))
        assertNull(add.copy(side = "far").check(report.copy(scope = "near_only")).action)
    }

    @Test fun mediaRefreshIsSingleExplicitReadAndCarriesLiveBookmark() = runBlocking {
        val repo = Controlled(report)
        val model = ReportViewModel(report.id, repo, RunMode.TEST, this)
        withTimeout(5000) { model.state.first { !it.loading && it.report != null } }
        val result = CompletableDeferred<ReplayReport>()
        repo.nextRead = result
        assertTrue(model.refreshMedia(bookmark, analysis))
        assertFalse(model.refreshMedia(bookmark, analysis))
        result.complete(report.copy(analysisVideoUrl = "$analysis-new"))
        val state = withTimeout(5000) { model.state.first { !it.loading && it.update?.kind == ReportUpdateKind.MEDIA } }
        assertEquals(2, repo.readCount)
        assertEquals(bookmark, state.update?.bookmark)
        assertEquals(analysis, state.update?.expiredAddress)
        assertEquals("$analysis-new", state.report?.analysisVideoUrl)
        assertEquals(0, repo.writeCount)
    }

    @Test fun reviewSuccessReplacesCompleteReportAndSerializesWrite() = runBlocking {
        val repo = Controlled(report)
        val model = ReportViewModel(report.id, repo, RunMode.TEST, this)
        withTimeout(5000) { model.state.first { !it.loading && it.report != null } }
        model.ask("near", "这场怎么练？")
        withTimeout(5000) { model.state.first { it.turns.any { turn -> turn.answer != null } } }
        model.openReview(ReviewOp.CONFIRM, "001", 10)
        model.confirmReview(true)
        val response = CompletableDeferred<ReplayReport>()
        repo.writeResult = { response.await() }
        model.submitReview(bookmark)
        model.submitReview(bookmark)
        val newReport = report.copy(revision = 2, rallies = listOf(rally.copy(events = listOf(shot.copy(pressure = "均势"), second))),
            strokes = listOf(StrokeCount("near", "发球", 1, 0)), cards = listOf(CoachCard("new", "detail", "drill", emptyList())))
        response.complete(newReport)
        val state = withTimeout(5000) { model.state.first { !it.reviewing && it.report?.revision == 2 } }
        assertEquals(newReport, state.report)
        assertNull(state.review)
        assertTrue(state.turns.isEmpty())
        assertEquals(ReportUpdateKind.REVIEW, state.update?.kind)
        assertEquals(bookmark, state.update?.bookmark)
        assertEquals(1, repo.writeCount)
    }

    @Test fun conflictKeepsInputAndUnknownResultRequiresReadBeforeAnyFurtherWrite() = runBlocking {
        val repo = Controlled(report)
        val model = ReportViewModel(report.id, repo, RunMode.TEST, this)
        withTimeout(5000) { model.state.first { !it.loading && it.report != null } }
        model.openReview(ReviewOp.CONFIRM, "001", 10)
        val draft = requireNotNull(model.state.value.review).draft.copy(stroke = "高远球")
        model.editReview(draft)
        model.confirmReview(true)
        repo.current = report.copy(revision = 2, rallies = listOf(rally.copy(events = listOf(second))))
        repo.writeResult = { throw ApiFailure(409, null, "REVISION_CONFLICT") }
        model.submitReview(bookmark)
        val conflict = withTimeout(5000) { model.state.first { !it.reviewing && !it.loading && it.report?.revision == 2 } }
        assertEquals(draft, conflict.review?.draft)
        assertFalse(conflict.review!!.confirming)
        assertNull(draft.check(requireNotNull(conflict.report)).action)
        assertEquals(2, repo.readCount)
        model.submitReview(bookmark)
        assertEquals(1, repo.writeCount)
        model.closeReview()
        model.openReview(ReviewOp.UNDO)
        model.confirmReview(true)
        repo.writeResult = { throw IOException("local test timeout") }
        model.submitReview(bookmark)
        withTimeout(5000) { model.state.first { !it.reviewing && it.review?.needsCheck == true } }
        assertEquals(2, repo.readCount)
        model.submitReview(bookmark)
        assertEquals(2, repo.writeCount)
        model.closeReview()
        model.openReview(ReviewOp.UNDO)
        assertNull(model.state.value.review)
        assertTrue(model.state.value.reviewCheckRequired)
        assertTrue(model.checkReview(bookmark))
        withTimeout(5000) { model.state.first { !it.loading && !it.reviewCheckRequired } }
        assertEquals(3, repo.readCount)
        model.openReview(ReviewOp.UNDO)
        assertFalse(model.state.value.review!!.confirming)
        assertEquals(2, repo.writeCount)
    }

    @Test fun reviewTransportCannotAutomaticallyRepeatPost() = runBlocking {
        MockWebServer().use { server ->
            server.enqueue(MockResponse().setResponseCode(503).setHeader("Retry-After", "0"))
            server.enqueue(MockResponse().setResponseCode(503))
            val client = httpClient().retryOnConnectionFailure(false).build()
            val api = retrofit(server.url("/api/v1/"), client).create(RealReviewApi::class.java)
            val response = api.review("sample", reviewRequestBody(ReviewAction(2, "undo")))
            assertEquals(503, response.code())
            response.errorBody()?.close()
            assertEquals(1, server.requestCount)
            val received = requireNotNull(server.takeRequest(2, TimeUnit.SECONDS))
            assertEquals("/api/v1/analyses/sample/review-actions", received.path)
            assertEquals("POST", received.method)
            assertEquals(ReviewAction(2, "undo"), moshi.adapter(ReviewAction::class.java).fromJson(received.body.readUtf8()))
        }
    }

    @Test fun offlinePreviewNeverWritesAndMockCannotOpenReview() = runBlocking {
        val local = report.copy(localDemo = true, sourceUrl = "asset:///report-demo/demo.mp4")
        val previewRepo = Controlled(local)
        val preview = ReportViewModel(local.id, previewRepo, RunMode.OFFLINE_DEMO, this)
        withTimeout(5000) { preview.state.first { !it.loading && it.report != null } }
        preview.openReview(ReviewOp.CONFIRM, "001", 10)
        assertTrue(preview.state.value.review!!.previewOnly)
        preview.confirmReview(true)
        preview.submitReview(bookmark)
        assertNull(preview.state.value.review)
        assertEquals(local, preview.state.value.report)
        assertEquals(0, previewRepo.writeCount)
        val mockRepo = Controlled(report)
        val mock = ReportViewModel(report.id, mockRepo, RunMode.HTTP_MOCK, this)
        withTimeout(5000) { mock.state.first { !it.loading && it.report != null } }
        mock.openReview(ReviewOp.UNDO)
        assertNull(mock.state.value.review)
        assertEquals(0, mockRepo.writeCount)
    }

    private class Controlled(var current: ReplayReport) : ReportRepository, ReportReviewRepository {
        override val mediaClient = OkHttpClient()
        var nextRead: CompletableDeferred<ReplayReport>? = null
        var readCount = 0
        var writeCount = 0
        var writeResult: suspend () -> ReplayReport = { error("Unexpected write") }
        override suspend fun report(id: String): ReplayReport { readCount++; return nextRead?.await() ?: current }
        override suspend fun ask(report: ReplayReport, side: String, query: String) =
            CoachAnswer("constructed", 1, emptyList(), revision = report.revision)
        override suspend fun review(report: ReplayReport, action: ReviewAction): ReplayReport { writeCount++; return writeResult() }
    }
}
