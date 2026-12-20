package app.bba.replay.ui

import app.bba.replay.court.Point
import app.bba.replay.court.coordinates
import app.bba.replay.data.*
import org.junit.Assert.*
import org.junit.Test

class CalibrationRecoveryTest {
    private val options = CaptureOptions(InputKind.CLIPPED, ViewKind.OVERHEAD)
    private val points = listOf(Point(.2, .2), Point(.8, .2), Point(1.1, .9), Point(-.1, .9))
    private val otherPoints = listOf(Point(.3, .1), Point(.7, .1), Point(.9, .9), Point(.1, .9))
    private val upload = UploadInfo("upload", "clip.mp4", 1280, 720, 30.0, 120, 4000)

    private fun preview(id: String, frame: Int, capture: CaptureOptions = options) = CourtPreview(
        upload.id, id, capture.input.wire, capture.view.wire, frame, 1280, 720,
        mediaUrl = "media", reference = otherPoints.coordinates(), warnings = emptyList(),
    )

    private fun original() = CalibrationPreviewState<String>(FrameRequest(20))
        .accept(FrameRequest(20), preview("original", 20), "original-image", points).confirm()

    @Test fun uploadedParameterEditKeepsUploadAndInvalidatesOnlyOldCalibration() {
        val saved = DraftRecord("draft-id", options, true, "content://example/clip", upload,
            20, "original", points.coordinates())
        val draft = AnalysisDraft(saved)
        val staged = options.copy(input = InputKind.UNCUT, view = ViewKind.LOW)
        // Dialog edits a separate value until the user applies it.
        assertEquals(saved, draft.snapshot())
        assertEquals(saved, saved.withOptions(options))
        draft.selectOptions(staged)
        val updated = draft.snapshot()
        assertEquals(saved.id, updated.id)
        assertEquals(saved.localUri, updated.localUri)
        assertEquals(upload, updated.upload)
        assertEquals(staged, updated.options)
        assertNull(updated.frame)
        assertNull(updated.previewId)
        assertNull(updated.reference)
        assertFalse(draft.acceptPreview(preview("original", 20), points.coordinates()))
        assertNull(draft.snapshot().pointsFor(preview("original", 20)))
        val replacement = preview("replacement", 25, staged)
        assertTrue(draft.acceptPreview(replacement, otherPoints.coordinates()))
        assertEquals(upload.id, draft.snapshot().upload?.id)
        assertEquals(otherPoints.coordinates(), draft.snapshot().pointsFor(replacement))
    }

    @Test fun frameFailurePreservesImageIdFrameManualPointsAndConfirmation() {
        val original = original()
        val loading = original.begin(70)
        assertSame(original.loaded, loading.loaded)
        assertFalse(loading.canUse)
        assertSame(loading, loading.edit(otherPoints))
        assertSame(loading, loading.confirm())
        for (reason in listOf("network", "PREVIEW_FAILED", "BAD_FRAME", "PREVIEW_LIMIT")) {
            val failed = loading.fail(loading.request, reason)
            assertEquals(reason, failed.error)
            assertTrue(failed.canUse)
            assertSame(original.loaded, failed.loaded)
            val retained = requireNotNull(failed.loaded)
            assertTrue(retained.confirmed)
            assertEquals(20, retained.preview.frame)
            assertEquals("original", retained.preview.id)
            assertEquals(points, retained.points)
            assertNull(failed.keepCurrent().error)
        }
    }

    @Test fun latestCompletedFrameReplacesStateAndRequiresReconfirmation() {
        val first = original().begin(40)
        val latest = first.begin(60)
        assertSame(latest, latest.accept(first.request, preview("stale", 40), "stale-image", otherPoints))
        assertSame(latest, latest.fail(first.request, "old failure"))
        val success = latest.accept(latest.request, preview("latest", 60), "new-image", otherPoints)
        assertTrue(success.canUse)
        assertEquals("latest", success.loaded?.preview?.id)
        assertEquals(60, success.loaded?.preview?.frame)
        assertEquals("new-image", success.loaded?.image)
        assertEquals(otherPoints, success.loaded?.points)
        assertFalse(success.loaded!!.confirmed)
        assertTrue(success.confirm().loaded!!.confirmed)
    }

    @Test fun expiredOrRejectedOldPreviewRemainsReadOnlyUntilNewSuccess() {
        val loading = original().begin(40)
        val expired = loading.fail(loading.request, "upload expired", expired = true)
        assertNotNull(expired.loaded)
        assertFalse(expired.canUse)
        val invalid = original().begin(null, invalidateCurrent = true)
        val failed = invalid.fail(invalid.request, "temporary network failure")
        assertSame(invalid.loaded, failed.loaded)
        assertFalse(failed.canUse)
        val retry = failed.begin(40)
        val accepted = retry.accept(retry.request, preview("new", 40), "image", otherPoints)
        assertTrue(accepted.canUse)
        assertFalse(accepted.loaded!!.confirmed)
    }
}
