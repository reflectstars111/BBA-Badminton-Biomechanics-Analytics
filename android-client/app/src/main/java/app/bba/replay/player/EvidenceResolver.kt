package app.bba.replay.player

import app.bba.replay.data.Evidence
import app.bba.replay.data.Rally
import app.bba.replay.data.Shot
import app.bba.replay.BuildConfig

data class ReplayShot(val shot: Shot, val positionMs: Long, val rallyShotNumber: Int? = null)
data class ReplayWindow(val id: String, val preRollMs: Long, val shots: List<ReplayShot>,
    val rallyId: String? = null, val sourceFps: Double? = null) {
    val endMs: Long get() = shots.last().positionMs
    internal fun locationContext(index: Int, operation: LocationOperation) = LocationContext(
        operation, rallyId, shots[index].rallyShotNumber?.let { "回合第 ${it} 拍" } ?: "片段第 ${index + 1} 拍", sourceFps,
    )
}

internal fun Rally.exactShotNumber(shot: Shot): Int? = events?.sortedBy(Shot::offsetMs)?.withIndex()
    ?.singleOrNull { (_, event) ->
        if (shot.frame != null) event.frame == shot.frame && event.offsetMs == shot.offsetMs && event.side == shot.side
        else event == shot
    }?.index?.plus(1)

internal fun Rally?.locationContext(shot: Shot, operation: LocationOperation, fallbackId: String? = null) =
    LocationContext(operation, this?.id ?: fallbackId, this?.exactShotNumber(shot)?.let { "回合第 ${it} 拍" }, this?.fps)

internal inline fun ReplayControls.seekReportedShot(target: Long, context: () -> LocationContext) {
    if (BuildConfig.DEBUG) seekEvidence(target, context()) else seekSource(target)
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
        ReplayShot(shot, target, if (BuildConfig.DEBUG) rally.exactShotNumber(shot) else null)
    }
    if (shots.zipWithNext().any { (first, second) -> first.positionMs >= second.positionMs }) return null
    return ReplayWindow(evidence.id, maxOf(rally.startMs, shots.first().positionMs - 500), shots, rally.id, rally.fps)
}
