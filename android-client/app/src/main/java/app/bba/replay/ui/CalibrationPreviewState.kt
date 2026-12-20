package app.bba.replay.ui

import app.bba.replay.court.Point
import app.bba.replay.data.CourtPreview

internal data class FrameRequest(val target: Int?, val sequence: Int = 0)

internal data class LoadedCalibration<T>(
    val preview: CourtPreview,
    val image: T,
    val points: List<Point>,
    val sequence: Int,
    val confirmed: Boolean = false,
)

// A requested frame and the last complete preview are independent. Only matching
// successful image loads can replace the displayed frame and its coordinates.
internal data class CalibrationPreviewState<T>(
    val request: FrameRequest,
    val loaded: LoadedCalibration<T>? = null,
    val loading: Boolean = true,
    val error: String? = null,
    val expiredUpload: Boolean = false,
    val invalidated: Boolean = false,
) {
    val canUse: Boolean get() = !loading && loaded != null && !expiredUpload && !invalidated

    fun begin(target: Int?, invalidateCurrent: Boolean = false) = copy(
        request = FrameRequest(target, request.sequence + 1), loading = true, error = null,
        invalidated = invalidated || invalidateCurrent,
    )

    fun accept(completed: FrameRequest, preview: CourtPreview, image: T, points: List<Point>) =
        if (loading && request == completed) copy(
            loaded = LoadedCalibration(preview, image, points.toList(), completed.sequence),
            loading = false, error = null, expiredUpload = false, invalidated = false,
        ) else this

    fun fail(completed: FrameRequest, reason: String, expired: Boolean = false) =
        if (loading && request == completed) copy(loading = false, error = reason,
            expiredUpload = expiredUpload || expired) else this

    fun keepCurrent() = if (canUse) copy(error = null) else this

    fun edit(points: List<Point>) = if (canUse) copy(loaded = loaded?.copy(points = points.toList(), confirmed = false)) else this

    fun confirm() = if (canUse) copy(loaded = loaded?.copy(confirmed = true)) else this
}
