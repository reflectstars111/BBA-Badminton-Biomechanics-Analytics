package app.bba.replay.player

import app.bba.replay.data.Evidence
import app.bba.replay.data.Rally
import app.bba.replay.data.Shot

data class ReplayShot(val shot: Shot, val positionMs: Long)
data class ReplayWindow(val id: String, val preRollMs: Long, val shots: List<ReplayShot>) {
    val endMs: Long get() = shots.last().positionMs
}

fun sourceMs(start: Long, offset: Long, duration: Long): Long? {
    if (start < 0 || duration <= 0 || offset !in 0 until duration || start > Long.MAX_VALUE - offset) {
        return null
    }
    return start + offset
}

fun resolveEvidence(evidence: Evidence, rallies: List<Rally>, videoDurationMs: Long? = null): ReplayWindow? {
    if (evidence.eligibility == "not_eligible" || evidence.events.isEmpty()) return null
    val rally = rallies.singleOrNull { it.id == evidence.rallyId } ?: return null
    val shots = evidence.events.map { shot ->
        val target = sourceMs(rally.startMs, shot.offsetMs, rally.durationMs) ?: return null
        if (videoDurationMs != null && target >= videoDurationMs) return null
        ReplayShot(shot, target)
    }
    if (shots.zipWithNext().any { (first, second) -> first.positionMs >= second.positionMs }) return null
    return ReplayWindow(evidence.id, maxOf(rally.startMs, shots.first().positionMs - 500), shots)
}
