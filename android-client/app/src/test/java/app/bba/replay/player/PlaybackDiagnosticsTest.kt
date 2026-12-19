package app.bba.replay.player

import androidx.media3.common.Player
import org.junit.Assert.*
import org.junit.Test

class PlaybackDiagnosticsTest {
    @Test fun recordsBufferAndSeekEventsWithoutUiPolling() {
        var time = 0L
        val stats = PlaybackDiagnostics { time }
        stats.beginTrack()
        stats.state(Player.STATE_BUFFERING)
        time = 100
        stats.state(Player.STATE_BUFFERING)
        time = 300
        stats.state(Player.STATE_READY)
        time = 450
        stats.firstFrame()
        stats.videoFormat("video/avc", 1280, 720)
        stats.dropped(2)
        time = 1000
        stats.seekRequested()
        stats.state(Player.STATE_BUFFERING)
        time = 1120
        assertEquals(420L, stats.snapshot(PlaybackAudio.ABSENT).bufferMs)
        assertTrue(stats.snapshot(PlaybackAudio.ABSENT).seekPending)
        time = 1250
        stats.state(Player.STATE_READY)
        val result = stats.snapshot(PlaybackAudio.ABSENT)
        assertEquals(450L, result.firstFrameMs)
        assertEquals(2, result.bufferCount)
        assertEquals(550L, result.bufferMs)
        assertEquals(250L, result.lastSeekReadyMs)
        assertEquals(2L, result.droppedFrames)
        assertEquals("video/avc", result.codec)
        assertFalse(result.seekPending)
        stats.beginTrack()
        val next = stats.snapshot(PlaybackAudio.UNKNOWN)
        assertNull(next.firstFrameMs)
        assertNull(next.codec)
        assertEquals(550L, next.bufferMs)
    }

    @Test fun distinguishesUnrecognizedSilentAndSelectedAudioTracks() {
        assertEquals(PlaybackAudio.UNKNOWN, classifyPlaybackAudio(false, false, false))
        assertEquals(PlaybackAudio.ABSENT, classifyPlaybackAudio(true, false, false))
        assertEquals(PlaybackAudio.AVAILABLE, classifyPlaybackAudio(true, true, true))
        assertEquals(PlaybackAudio.UNAVAILABLE, classifyPlaybackAudio(true, true, false))
    }
}
