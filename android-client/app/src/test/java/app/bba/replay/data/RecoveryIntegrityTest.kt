package app.bba.replay.data

import app.bba.replay.player.VideoTrack
import app.bba.replay.ui.activeStageLabel
import app.bba.replay.ui.shouldPollAfterFailure
import app.bba.replay.ui.stageLabel
import app.bba.replay.ui.uploadLimitText
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.delay
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.withTimeout
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.ResponseBody.Companion.toResponseBody
import org.junit.Assert.*
import org.junit.Test
import retrofit2.Response
import java.util.concurrent.ConcurrentHashMap

class RecoveryIntegrityTest {
    private val bookmark = ReportResume("example", 3, VideoTrack.ANALYSIS, 1200, 500, 2, "far")
    private val report = ReplayReport("example", 3, "dual_side", "source", emptyList(), emptyList(),
        emptyList(), emptyList(), analysisVideoUrl = "analysis")

    @Test fun reportRecoveryIsScopedAndDiscardRejectsLateWrites() = runBlocking {
        val disk = ConcurrentHashMap<String, ReportResume>()
        fun key(mode: RunMode = RunMode.TEST, service: String = "service", user: String = "user-a") =
            localKey(recoveryOwner(mode, service, user))
        fun slot(key: String, access: AccountData) = RecoverySlot(access, { disk[key] }, {
            if (it == null) disk.remove(key) else disk[key] = it
        })
        val access = AccountData()
        val original = slot(key(), access)
        original.save(bookmark)
        original.saveAsync(bookmark.copy(sourceMs = 1500), debounceMs = 50)
        assertEquals(1500L, original.read()?.sourceMs)
        withTimeout(2000) { while (disk[key()]?.sourceMs != 1500L) delay(10) }
        assertEquals(1500L, slot(key(), AccountData()).read()?.sourceMs)
        assertNull(slot(key(user = "user-b"), AccountData()).read())
        assertNull(slot(key(service = "another-service"), AccountData()).read())
        assertNull(slot(key(mode = RunMode.HTTP_MOCK), AccountData()).read())
        original.saveAsync(bookmark, debounceMs = 50)
        access.discard()
        disk.remove(key())
        delay(100)
        assertNull(slot(key(), AccountData()).read())
        assertTrue(runCatching { original.read() }.exceptionOrNull() is CancellationException)
    }

    @Test fun freshReportMustMatchRevisionTaskAndAvailableTrack() {
        assertEquals(bookmark, bookmark.forReport(report))
        assertNull(bookmark.forReport(report.copy(revision = 4)))
        assertNull(bookmark.forReport(report.copy(id = "other")))
        assertNull(bookmark.forReport(report.copy(sourceUrl = "")))
        val sourceOnly = requireNotNull(bookmark.forReport(report.copy(analysisVideoUrl = null, scope = "near_only")))
        assertEquals(VideoTrack.SOURCE, sourceOnly.track)
        assertEquals(1200L, sourceOnly.sourceMs)
        assertEquals(0L, sourceOnly.analysisMs)
        assertNull(sourceOnly.side)
    }

    @Test fun draftRoundTripAndSubmissionReconciliation() = runBlocking {
        val options = CaptureOptions(InputKind.UNCUT, ViewKind.LOW)
        val upload = UploadInfo("upload", "video.mp4", 1280, 720, 30.0, 60, 2000)
        val corners = listOf(-.1, .2, .6, .2, 1.1, .9, -.2, .9)
        val saved = DraftRecord("draft", options, selected = true, upload = upload,
            frame = 10, previewId = "preview", reference = corners)
        val adapter = moshi.adapter(DraftRecord::class.java)
        val restored = requireNotNull(adapter.fromJson(adapter.toJson(saved)))
        assertEquals(saved, restored)
        val preview = CourtPreview("upload", "preview", "uncut", "low", 10, 1280, 720,
            mediaUrl = "media", reference = null, warnings = emptyList())
        assertEquals(corners, restored.pointsFor(preview))
        assertNull(restored.pointsFor(preview.copy(frame = 11)))
        assertNull(restored.pointsFor(preview.copy(id = "other")))
        assertNull(restored.pointsFor(preview.copy(viewKind = "overhead")))
        val request = AnalysisRequest(preview, options, corners)
        val pending = TaskSubmission("key", request, draftId = saved.id)
        assertFalse(restored.wasSubmitted(pending))
        assertFalse(restored.wasSubmitted(pending.copy(draftId = "other", analysisId = "task")))
        var disk: DraftRecord? = saved
        val slot = RecoverySlot(AccountData(), { disk }, { disk = it })
        assertFalse(slot.clearIf { it.wasSubmitted(pending) })
        assertTrue(slot.clearIf { it.wasSubmitted(pending.copy(analysisId = "task")) })
        assertNull(slot.read())
        assertNull(disk)
        val revoked = AccountData()
        val revokedSlot = RecoverySlot(revoked, { disk }, { disk = it })
        revoked.discard()
        var grantAttempted = false
        assertTrue(runCatching { revokedSlot.saveComputed(Any()) { grantAttempted = true; saved } }
            .exceptionOrNull() is CancellationException)
        assertFalse(grantAttempted)
    }

    @Test fun serviceLimitsAndStagesUseKnownFacts() {
        val unknown = uploadLimitText(null, HealthStatus.FAILED)
        assertTrue(unknown.contains("暂未获取服务器上传上限"))
        assertFalse(unknown.contains("GiB"))
        assertTrue(uploadLimitText(null, HealthStatus.FETCHING).contains("正在获取"))
        assertTrue(uploadLimitText(Health(90L * 1024 * 1024, 7), HealthStatus.FAILED).contains("90.0 MiB"))
        assertTrue(uploadLimitText(Health(1000L, 7), HealthStatus.FAILED).contains("上次已知值"))
        val stages = listOf("main_view", "rally_segmentation", "court_calibration", "player_tracking", "shuttle_tracking",
            "trajectory_smoothing", "visualization", "tactical_analysis", "biomechanics_analysis", "shuttle_reconstruction_3d", "demo_rendering")
        assertEquals(11, stages.map(::stageLabel).distinct().size)
        assertFalse(stageLabel("internal_stage").contains("internal_stage"))
        val task = AnalysisTask("task", "running", "demo_rendering", 100.0, 0, null, false)
        assertEquals("生成分析视频", activeStageLabel(task))
        assertEquals("等待服务器调度", activeStageLabel(task.copy(status = "queued")))
        for (status in listOf("success", "partial", "empty", "rejected", "failed")) {
            assertNull(activeStageLabel(task.copy(status = status)))
        }
    }

    @Test fun errorBodyDoesNotExposeServerTextAndHonorsRetryable() {
        val body = """{"error":{"code":"SERVICE_FAILURE","request_id":"request_1","message":"internal path /private/media","retryable":false}}"""
        val response = Response.error<Health>(503, body.toResponseBody("application/json".toMediaType()))
        val failure = runCatching { response.bodyOrThrow() }.exceptionOrNull() as ApiFailure
        assertEquals(false, failure.retryable)
        assertFalse(shouldPollAfterFailure(failure))
        assertFalse(failureText(failure).contains("/private/media"))
        assertTrue(failureText(failure).contains("request_1"))
        val legacy = Response.error<Health>(503, """{"error":{"code":"SERVER_ERROR","request_id":"req"}}"""
            .toResponseBody("application/json".toMediaType()))
        assertTrue(shouldPollAfterFailure(runCatching { legacy.bodyOrThrow() }.exceptionOrNull() as ApiFailure))
    }
}
