package app.bba.replay.player

import androidx.media3.common.AudioAttributes
import androidx.media3.common.C
import androidx.media3.common.Player
import androidx.media3.common.Tracks

internal enum class PlaybackAudio { UNKNOWN, ABSENT, AVAILABLE, UNAVAILABLE }

internal fun playbackAudio(tracks: Tracks): PlaybackAudio = classifyPlaybackAudio(
    !tracks.isEmpty, tracks.containsType(C.TRACK_TYPE_AUDIO), tracks.isTypeSelected(C.TRACK_TYPE_AUDIO),
)

internal fun classifyPlaybackAudio(hasTracks: Boolean, hasAudio: Boolean, audioSelected: Boolean): PlaybackAudio = when {
    !hasTracks -> PlaybackAudio.UNKNOWN
    !hasAudio -> PlaybackAudio.ABSENT
    audioSelected -> PlaybackAudio.AVAILABLE
    else -> PlaybackAudio.UNAVAILABLE
}

internal fun movieAudioAttributes(): AudioAttributes = AudioAttributes.Builder()
    .setUsage(C.USAGE_MEDIA).setContentType(C.AUDIO_CONTENT_TYPE_MOVIE).build()

internal data class PlaybackDiagnosticsSnapshot(
    val firstFrameMs: Long?,
    val bufferCount: Int,
    val bufferMs: Long,
    val droppedFrames: Long,
    val codec: String?,
    val width: Int?,
    val height: Int?,
    val audio: PlaybackAudio,
    val lastSeekReadyMs: Long?,
    val seekPending: Boolean,
    val recentLocations: List<LocationSample> = emptyList(),
)

/** Event-driven counters. Only read by the Debug report information panel. */
internal class PlaybackDiagnostics(private val now: () -> Long) {
    val locations = LocationDiagnostics(now)
    private var preparedAt: Long? = null
    private var firstFrameMs: Long? = null
    private var bufferingAt: Long? = null
    private var bufferedMs = 0L
    private var bufferCount = 0
    private var droppedFrames = 0L
    private var codec: String? = null
    private var width: Int? = null
    private var height: Int? = null
    private var seekAt: Long? = null
    private var lastSeekReadyMs: Long? = null

    fun beginTrack() {
        locations.beginMedia()
        finishBuffer()
        preparedAt = now()
        firstFrameMs = null
        codec = null
        width = null
        height = null
        seekAt = null
        lastSeekReadyMs = null
    }

    fun state(state: Int) {
        if (state == Player.STATE_BUFFERING) {
            if (bufferingAt == null) {
                bufferingAt = now()
                bufferCount++
            }
        } else {
            val wasBuffering = bufferingAt != null
            finishBuffer()
            if (state == Player.STATE_READY && wasBuffering) finishSeek()
        }
    }

    fun firstFrame() {
        if (firstFrameMs == null) firstFrameMs = preparedAt?.let { now() - it }
        finishSeek()
    }

    fun seekRequested() {
        seekAt = now()
        lastSeekReadyMs = null
    }

    fun videoFormat(mime: String?, width: Int, height: Int) {
        codec = mime?.takeIf { it.matches(Regex("video/[A-Za-z0-9.+_-]{1,32}")) }
        this.width = width.takeIf { it > 0 }
        this.height = height.takeIf { it > 0 }
    }

    fun dropped(count: Int) { droppedFrames += count.toLong() }

    fun interrupted() {
        locations.interrupt()
        finishBuffer()
        seekAt = null
    }

    private fun finishBuffer() {
        bufferingAt?.let { bufferedMs += now() - it }
        bufferingAt = null
    }

    private fun finishSeek() {
        seekAt?.let { if (now() - it < LOCATION_DIAGNOSTIC_TIMEOUT_MS) lastSeekReadyMs = now() - it }
        seekAt = null
    }

    fun snapshot(audio: PlaybackAudio): PlaybackDiagnosticsSnapshot {
        if (seekAt?.let { now() - it >= LOCATION_DIAGNOSTIC_TIMEOUT_MS } == true) seekAt = null
        return PlaybackDiagnosticsSnapshot(firstFrameMs, bufferCount,
            bufferedMs + (bufferingAt?.let { now() - it } ?: 0), droppedFrames, codec, width, height,
            audio, lastSeekReadyMs, seekAt != null, locations.recent())
    }
}
