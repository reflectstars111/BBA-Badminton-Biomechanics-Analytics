package app.bba.replay.data

import com.squareup.moshi.Json

internal data class PlayerDto(
    val side: String,
    @param:Json(name = "distance_m") val distance: Double?,
    @param:Json(name = "avg_speed_mps") val speed: Double?,
    val eligibility: String,
    val reason: String?,
    @param:Json(name = "max_speed_mps") val maximumSpeed: Double? = null,
    val coverage: Double? = null,
) {
    fun model() = PlayerMetric(side, distance, speed, eligibility, reason, maximumSpeed, coverage)
}

internal data class RallyDto(
    @param:Json(name = "rally_id") val id: String,
    @param:Json(name = "source_start_ms") val startMs: Long,
    @param:Json(name = "duration_ms") val durationMs: Long,
    @param:Json(name = "source_start_frame") val startFrame: Long? = null,
    @param:Json(name = "source_end_frame") val endFrame: Long? = null,
    val fps: Double? = null,
    val events: List<EventDto>? = null,
    val phases: List<PhaseDto>? = null,
    @param:Json(name = "estimated_speeds") val estimatedSpeeds: List<SpeedDto>? = null,
    val quality: RallyQuality? = null,
) {
    fun model() = Rally(id, startMs, durationMs, startFrame, endFrame, fps,
        events?.map(EventDto::model), phases?.map(PhaseDto::model), estimatedSpeeds?.map(SpeedDto::model), quality)
}

internal data class PhaseDto(
    val phase: String? = null,
    val side: String? = null,
    @param:Json(name = "start_frame") val start: Long? = null,
    @param:Json(name = "end_frame") val end: Long? = null,
) {
    fun model() = MotionPhase(phase, side, start, end)
}

internal data class SpeedDto(
    val frame: Long? = null,
    val side: String? = null,
    @param:Json(name = "speed_kmh") val speed: Double? = null,
    val eligibility: String? = null,
) {
    fun model() = EstimatedSpeed(frame, side, speed, eligibility)
}

internal data class EvidenceDto(
    val id: String,
    @param:Json(name = "rally_id") val rallyId: String,
    val eligibility: String,
    val events: List<EventDto>,
) {
    fun model() = Evidence(id, rallyId, eligibility, events.map(EventDto::model))
}

internal data class EventDto(
    @param:Json(name = "time_ms") val timeMs: Long,
    val side: String?,
    val stroke: String?,
    val source: String,
    val level: String?,
    val frame: Long? = null,
    val pressure: String? = null,
    @param:Json(name = "angles_2d_deg") val angles: Map<String, Double>? = null,
) {
    fun model() = Shot(timeMs, side, stroke, source, level, frame, pressure, angles)
}

internal data class CardDto(
    val title: String,
    val detail: String,
    val drill: String,
    @param:Json(name = "evidence_ids") val evidenceIds: List<String>,
    val side: String? = null,
    @param:Json(name = "sample_size") val sampleSize: Int? = null,
    val eligibility: String? = null,
    val tendencies: List<String> = emptyList(),
) {
    fun model() = CoachCard(title, detail, drill, evidenceIds, side, sampleSize, eligibility, tendencies)
}
