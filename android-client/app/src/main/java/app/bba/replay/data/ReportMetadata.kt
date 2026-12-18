package app.bba.replay.data

import com.squareup.moshi.Json
import kotlin.math.round

data class RallyQuality(
    val score: Int? = null,
    val grade: String? = null,
    val confidence: String? = null,
    val coverage: Map<String, Double?>? = null,
    val reasons: List<String>? = null,
    @param:Json(name = "calibration_ok") val calibrationOk: Boolean? = null,
)

internal data class ChartMetadataDto(
    val key: String,
    val url: String? = null,
    val metric: String? = null,
    val scope: String? = null,
    val side: String? = null,
    @param:Json(name = "rally_id") val rallyId: String? = null,
)

data class TimelineSegment(
    @param:Json(name = "rally_id") val rallyId: String,
    @param:Json(name = "source_start_ms") val sourceStartMs: Long,
    @param:Json(name = "source_end_ms") val sourceEndMs: Long,
    @param:Json(name = "analysis_start_ms") val analysisStartMs: Long,
    @param:Json(name = "analysis_end_ms") val analysisEndMs: Long,
    @param:Json(name = "source_start_frame") val sourceStartFrame: Long? = null,
    @param:Json(name = "source_end_frame") val sourceEndFrame: Long? = null,
    @param:Json(name = "analysis_start_frame") val analysisStartFrame: Long? = null,
    @param:Json(name = "analysis_end_frame") val analysisEndFrame: Long? = null,
)

data class VideoTimeline(
    val status: String? = null,
    val reason: String? = null,
    val segments: List<TimelineSegment> = emptyList(),
    @param:Json(name = "source_fps") val sourceFps: Double? = null,
    @param:Json(name = "analysis_fps") val analysisFps: Double? = null,
)

data class VideoSeek(
    val mapped: Boolean,
    @param:Json(name = "source_ms") val sourceMs: Long? = null,
    @param:Json(name = "analysis_ms") val analysisMs: Long? = null,
    @param:Json(name = "rally_id") val rallyId: String? = null,
    val reason: String? = null,
)

internal fun VideoTimeline?.mapTime(fromSource: Boolean, timeMs: Long): VideoSeek {
    if (this?.status != "verified") return VideoSeek(false, reason = this?.reason ?: "未提供已验证的时间映射")
    for (segment in segments) {
        if (segment.rallyId.isBlank() || segment.sourceStartMs < 0 || segment.sourceEndMs <= segment.sourceStartMs ||
            segment.analysisStartMs < 0 || segment.analysisEndMs <= segment.analysisStartMs) continue
        if (segment.sourceStartFrame != null && segment.sourceEndFrame != null &&
            (segment.sourceStartFrame < 0 || segment.sourceEndFrame <= segment.sourceStartFrame)) continue
        if (segment.analysisStartFrame != null && segment.analysisEndFrame != null &&
            (segment.analysisStartFrame < 0 || segment.analysisEndFrame <= segment.analysisStartFrame)) continue
        val start = if (fromSource) segment.sourceStartMs else segment.analysisStartMs
        val end = if (fromSource) segment.sourceEndMs else segment.analysisEndMs
        if (timeMs < start || timeMs >= end) continue
        val targetStart = if (fromSource) segment.analysisStartMs else segment.sourceStartMs
        val targetEnd = if (fromSource) segment.analysisEndMs else segment.sourceEndMs
        val span = targetEnd - targetStart
        // Kotlin round, like Python round, rounds exact halves to the even integer.
        val offset = round((timeMs - start).toDouble() * span / (end - start)).toLong()
        val target = targetStart + offset.coerceIn(0L, span - 1)
        return VideoSeek(true, if (fromSource) timeMs else target, if (fromSource) target else timeMs, segment.rallyId)
    }
    return VideoSeek(false, reason = reason ?: "此时间点没有对应画面")
}
