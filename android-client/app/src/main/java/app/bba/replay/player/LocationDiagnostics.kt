package app.bba.replay.player

internal const val LOCATION_DIAGNOSTIC_TIMEOUT_MS = 5000L

internal enum class LocationOperation(val label: String) {
    PREVIOUS_SHOT("上一拍"), NEXT_SHOT("下一拍"), RALLY_SHOT("回合单拍"),
    EVIDENCE_SHOT("证据单拍"), RALLY_START("回合起点"), GROUP_END("整组末拍"), THREE_SHOT_END("三拍末拍"),
    MANUAL("手动拖动"), LINKED_TRACK("已验证联动切轨"), INDEPENDENT_TRACK("独立切轨"),
    MAPPING_GAP("映射空档"),
}

internal data class LocationContext(
    val operation: LocationOperation, val rallyId: String? = null, val shotLabel: String? = null,
    val sourceFps: Double? = null,
)
internal enum class LocationStatus(val label: String) {
    WAITING_READY("等待就绪"), WAITING_FRAME("等待候选帧"), POSITION_ONLY("仅验证播放器位置"),
    CANDIDATE("候选帧级"), INTERRUPTED("已中断"), UNCONFIRMED("未确认就绪"),
    DEDUPLICATED("未重新定位"), UNMAPPED("无对应画面"), UNAVAILABLE("目标不可用"),
}
internal enum class CandidateStatus(val label: String) {
    WAITING("待确认"), CAPTURED("已取待渲染候选帧"),
    NOT_OBSERVED("未获取本次候选帧"), AMBIGUOUS("无法确认本次帧"),
    TIME_BASE_UNKNOWN("媒体时间基准未确认"), MEDIA_CHANGED("换轨或准备媒体，无法确认本次帧"),
    NOT_REQUESTED("未取样"), INTERRUPTED("已中断"),
}
internal data class LocationToken(val sequence: Long, val mediaGeneration: Long, val attempt: Int = 0)
internal data class LocationSample(
    val sequence: Long, val mediaGeneration: Long, val track: VideoTrack, val context: LocationContext,
    val targetMs: Long?, val sentMs: Long?, val positionMs: Long? = null, val readyMs: Long? = null,
    val candidateUs: Long? = null, val status: LocationStatus = LocationStatus.WAITING_READY,
    val frameStatus: CandidateStatus = CandidateStatus.WAITING,
) {
    val positionDeltaMs get() = if (positionMs != null && targetMs != null) positionMs - targetMs else null
    val candidateMs get() = candidateUs?.div(1000.0)
    val candidateDeltaMs get() = if (candidateMs != null && targetMs != null) requireNotNull(candidateMs) - targetMs else null
}

/** The playback thread only arms a matching request after the queued seek and records a bounded sample. */
private class CandidateGate {
    private class Capture(val token: LocationToken, var enabled: Boolean) {
        var armed = false
        var pts: Long? = null
        var ambiguous = false
    }
    data class Reading(val armed: Boolean, val pts: Long?, val ambiguous: Boolean)
    @Volatile private var capture: Capture? = null

    @Synchronized fun begin(token: LocationToken, enabled: Boolean) { capture = Capture(token, enabled) }
    @Synchronized fun arm(token: LocationToken) {
        capture?.takeIf { it.token == token }?.armed = true
    }
    @Synchronized fun discardFrames(token: LocationToken) {
        capture?.takeIf { it.token == token }?.let {
            it.enabled = false
            it.pts = null
            it.ambiguous = false
        }
    }
    fun frame(presentationTimeUs: Long) {
        if (capture?.enabled != true) return
        synchronized(this) {
            val current = capture?.takeIf { it.enabled && it.armed } ?: return
            if (presentationTimeUs < 0 || (current.pts != null && current.pts != presentationTimeUs))
                current.ambiguous = true
            else current.pts = presentationTimeUs
        }
    }
    @Synchronized fun read(token: LocationToken): Reading {
        val current = capture?.takeIf { it.token == token } ?: return Reading(false, null, false)
        return Reading(current.armed, current.pts, current.ambiguous)
    }
    @Synchronized fun seal(token: LocationToken): Reading {
        val result = read(token)
        capture = null
        return result
    }
    @Synchronized fun clear() { capture = null }
}

/** Main-thread location state; no media addresses or business task identifiers are stored. */
internal class LocationDiagnostics(private val now: () -> Long) {
    private data class Pending(
        val token: LocationToken, val startedAt: Long, var captureFrame: Boolean, var sample: LocationSample,
    )
    private val gate = CandidateGate()
    private val finished = ArrayDeque<LocationSample>()
    private var pending: Pending? = null
    private var sequence = 0L
    private var generation = 0L
    val capturingFrame get() = pending?.captureFrame == true
    val hasPending get() = pending != null

    fun beginMedia() {
        interrupt()
        generation++
    }

    private fun sample(track: VideoTrack, context: LocationContext, targetMs: Long?, sentMs: Long?) =
        LocationSample(++sequence, generation, track,
            context.copy(sourceFps = context.sourceFps?.takeIf { track == VideoTrack.SOURCE && it.isFinite() && it > 0 }),
            targetMs, sentMs)

    fun start(track: VideoTrack, context: LocationContext, targetMs: Long, sentMs: Long,
        captureFrame: Boolean, unavailable: CandidateStatus = CandidateStatus.NOT_REQUESTED): LocationToken {
        interrupt()
        if (finished.size == 10) finished.removeLast()
        val sample = sample(track, context, targetMs, sentMs).copy(
            frameStatus = if (captureFrame) CandidateStatus.WAITING else unavailable)
        val token = LocationToken(sample.sequence, sample.mediaGeneration)
        pending = Pending(token, now(), captureFrame, sample)
        gate.begin(token, captureFrame)
        return token
    }

    fun unissued(track: VideoTrack, context: LocationContext, targetMs: Long?, status: LocationStatus) {
        interrupt()
        retain(sample(track, context, targetMs, null).copy(status = status, frameStatus = CandidateStatus.NOT_REQUESTED))
    }

    // The newly prepared source can reveal a duration boundary after the original start was sent.
    fun retarget(track: VideoTrack, sentMs: Long): LocationToken? {
        val old = pending?.takeIf { it.sample.track == track } ?: return null
        val token = old.token.copy(attempt = old.token.attempt + 1)
        pending = old.copy(token = token, captureFrame = false, sample = old.sample.copy(
            sentMs = sentMs, positionMs = null, readyMs = null, candidateUs = null,
            status = LocationStatus.WAITING_READY, frameStatus = CandidateStatus.MEDIA_CHANGED))
        gate.begin(token, false)
        return token
    }

    fun playbackFence(token: LocationToken) = gate.arm(token)
    fun frame(presentationTimeUs: Long) = gate.frame(presentationTimeUs)

    // Called only on the player application thread from existing state updates.
    fun observe(track: VideoTrack, pausedReady: Boolean, positionMs: Long?, mediaMatches: Boolean, aligned: Boolean) {
        expire()
        val current = pending ?: return
        if (track != current.sample.track) { interrupt(); return }
        val reading = gate.read(current.token)
        if (current.captureFrame && reading.armed && (!mediaMatches || !aligned)) {
            // A later matching timeline cannot retroactively prove a frame collected
            // across a mismatched time base. The position acknowledgement remains usable.
            gate.discardFrames(current.token)
            current.captureFrame = false
            current.sample = current.sample.copy(frameStatus = CandidateStatus.TIME_BASE_UNKNOWN)
        }
        if (current.sample.positionMs == null && reading.armed && pausedReady && mediaMatches &&
            positionMs != null && positionMs >= 0) {
            current.sample = current.sample.copy(positionMs = positionMs, readyMs = now() - current.startedAt,
                status = LocationStatus.WAITING_FRAME)
        }
        if (current.sample.positionMs != null) {
            when {
                !current.captureFrame -> finish(current.sample.copy(status = LocationStatus.POSITION_ONLY))
                reading.ambiguous -> finish(current.sample.copy(status = LocationStatus.POSITION_ONLY,
                    frameStatus = CandidateStatus.AMBIGUOUS))
                reading.pts != null && pausedReady -> {
                    val sealed = gate.seal(current.token)
                    if (sealed.ambiguous || sealed.pts == null) finish(current.sample.copy(status = LocationStatus.POSITION_ONLY,
                        frameStatus = CandidateStatus.AMBIGUOUS))
                    else finish(current.sample.copy(status = LocationStatus.CANDIDATE,
                        candidateUs = sealed.pts, frameStatus = CandidateStatus.CAPTURED))
                }
            }
        }
        expire()
    }

    fun interrupt() {
        pending?.let { finish(it.sample.copy(status = LocationStatus.INTERRUPTED,
            frameStatus = CandidateStatus.INTERRUPTED, candidateUs = null)) }
    }

    fun recent(): List<LocationSample> {
        expire()
        return (listOfNotNull(pending?.sample) + finished).take(10)
    }

    private fun expire() {
        val current = pending ?: return
        if (now() - current.startedAt < LOCATION_DIAGNOSTIC_TIMEOUT_MS) return
        finish(current.sample.copy(
            status = if (current.sample.positionMs != null) LocationStatus.POSITION_ONLY else LocationStatus.UNCONFIRMED,
            frameStatus = if (current.captureFrame) CandidateStatus.NOT_OBSERVED else current.sample.frameStatus,
        ))
    }

    private fun finish(sample: LocationSample) {
        gate.clear()
        pending = null
        retain(sample)
    }

    private fun retain(sample: LocationSample) {
        finished.addFirst(sample)
        if (finished.size > 10) finished.removeLast()
    }
}
