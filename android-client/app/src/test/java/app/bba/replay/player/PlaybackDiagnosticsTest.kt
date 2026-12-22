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

    @Test fun separateTargetPositionCandidateAndMonotonicReadinessWait() {
        var time = 0L
        val stats = PlaybackDiagnostics { time }
        stats.beginTrack()
        val location = stats.locations
        val token = location.start(VideoTrack.SOURCE, LocationContext(LocationOperation.RALLY_SHOT, "003", "回合第 2 拍", 50.0),
            3600, 3600, captureFrame = true)
        // The player's optimistic position and renderer callback before the playback fence
        // are insufficient to attribute a candidate or a paused position to this seek.
        location.frame(3_000_000)
        location.observe(VideoTrack.SOURCE, true, 3600, true, true)
        assertNull(location.recent().first().positionMs)
        location.playbackFence(token)
        location.frame(3_620_000)
        time = 450
        location.observe(VideoTrack.SOURCE, true, 3600, true, true)
        val sample = location.recent().first()
        assertEquals(LocationStatus.CANDIDATE, sample.status)
        assertEquals("003", sample.context.rallyId)
        assertEquals(0L, sample.positionDeltaMs)
        assertEquals(3620.0, sample.candidateMs)
        assertEquals(20.0, sample.candidateDeltaMs)
        assertEquals(450L, sample.readyMs)
        // Finished samples are immutable, even if normal playback resumes.
        time = 900
        location.frame(4_000_000)
        location.observe(VideoTrack.SOURCE, false, 4500, true, true)
        assertEquals(sample, location.recent().first())
    }

    @Test fun replacesOldFenceAndCancelsAmbiguousOrMissingFramesWithoutGuessing() {
        var time = 100L
        val location = LocationDiagnostics { time }
        val first = location.start(VideoTrack.SOURCE, LocationContext(LocationOperation.PREVIOUS_SHOT, sourceFps = 30.0),
            3000, 3000, true)
        location.playbackFence(first)
        location.frame(3_000_000)
        val second = location.start(VideoTrack.SOURCE, LocationContext(LocationOperation.NEXT_SHOT, sourceFps = 29.97),
            3600, 3600, true)
        location.playbackFence(first) // queued acknowledgement from the former seek
        location.frame(3_000_000)
        location.observe(VideoTrack.SOURCE, true, 3600, true, true)
        assertNull(location.recent().first().positionMs)
        location.playbackFence(second)
        location.frame(3_600_001)
        location.frame(3_620_001)
        time += 200
        location.observe(VideoTrack.SOURCE, true, 3600, true, true)
        val latest = location.recent()
        assertEquals(LocationStatus.POSITION_ONLY, latest[0].status)
        assertEquals(CandidateStatus.AMBIGUOUS, latest[0].frameStatus)
        assertNull(latest[0].candidateUs)
        assertEquals(LocationStatus.INTERRUPTED, latest[1].status)
        val zero = location.start(VideoTrack.SOURCE, LocationContext(LocationOperation.RALLY_SHOT),
            0, 0, true)
        location.playbackFence(zero)
        time += 10
        location.observe(VideoTrack.SOURCE, true, 0, true, true)
        assertEquals(0L, location.recent().first().positionMs)
        assertEquals(LocationStatus.WAITING_FRAME, location.recent().first().status)
        time += LOCATION_DIAGNOSTIC_TIMEOUT_MS
        val noFrame = location.recent().first()
        assertEquals(LocationStatus.POSITION_ONLY, noFrame.status)
        assertEquals(CandidateStatus.NOT_OBSERVED, noFrame.frameStatus)
        assertNull(noFrame.candidateDeltaMs)
        assertNull(noFrame.context.sourceFps)
    }

    @Test fun mediaGenerationBoundaryRetargetAndUnconfirmedReadinessAreIsolated() {
        var time = 0L
        val stats = PlaybackDiagnostics { time }
        val location = stats.locations
        stats.beginTrack()
        val old = location.start(VideoTrack.ANALYSIS, LocationContext(LocationOperation.MANUAL), 100, 100, false)
        stats.beginTrack()
        val request = location.start(VideoTrack.SOURCE, LocationContext(LocationOperation.EVIDENCE_SHOT, "003", sourceFps = 30.0),
            14_300, 14_300, false, CandidateStatus.MEDIA_CHANGED)
        val bounded = requireNotNull(location.retarget(VideoTrack.SOURCE, 14_200))
        location.playbackFence(old)
        location.playbackFence(request)
        location.frame(14_200_000)
        location.observe(VideoTrack.SOURCE, true, 14_200, true, true)
        assertNull(location.recent().first().positionMs)
        location.playbackFence(bounded)
        time = 350
        location.observe(VideoTrack.SOURCE, true, 14_200, true, true)
        val latest = location.recent().first()
        assertTrue(latest.mediaGeneration > old.mediaGeneration)
        assertEquals(14_300L, latest.targetMs)
        assertEquals(14_200L, latest.sentMs)
        assertEquals(-100L, latest.positionDeltaMs)
        assertEquals(CandidateStatus.MEDIA_CHANGED, latest.frameStatus)
        assertNull(latest.candidateUs)
        location.unissued(VideoTrack.ANALYSIS, LocationContext(LocationOperation.MAPPING_GAP), null, LocationStatus.UNMAPPED)
        assertNull(location.recent().first().targetMs)
        assertNull(location.recent().first().positionMs)
        location.unissued(VideoTrack.SOURCE, LocationContext(LocationOperation.RALLY_SHOT), 0, LocationStatus.DEDUPLICATED)
        assertNull(location.recent().first().sentMs)
        stats.seekRequested()
        location.start(VideoTrack.SOURCE, LocationContext(LocationOperation.MANUAL), 1000, 1000, false)
        time += LOCATION_DIAGNOSTIC_TIMEOUT_MS
        val timedOut = stats.snapshot(PlaybackAudio.UNKNOWN)
        assertFalse(timedOut.seekPending)
        assertEquals(LocationStatus.UNCONFIRMED, timedOut.recentLocations.first().status)
        assertNull(timedOut.recentLocations.first().positionMs)
        repeat(12) { location.unissued(VideoTrack.SOURCE, LocationContext(LocationOperation.MANUAL), it.toLong(), LocationStatus.DEDUPLICATED) }
        assertEquals(10, location.recent().size)
    }

    @Test fun misalignedOrMismatchedMediaCannotProduceFrameDifference() {
        val location = LocationDiagnostics { 0L }
        val token = location.start(VideoTrack.SOURCE, LocationContext(LocationOperation.EVIDENCE_SHOT), 1200, 1200, true)
        location.playbackFence(token)
        location.frame(1_220_000)
        location.observe(VideoTrack.SOURCE, true, 1200, false, false)
        assertNull(location.recent().first().positionMs)
        // A subsequent matching timeline still cannot validate the earlier candidate.
        location.frame(1_200_000)
        location.observe(VideoTrack.SOURCE, true, 1200, true, true)
        val sample = location.recent().first()
        assertEquals(LocationStatus.POSITION_ONLY, sample.status)
        assertEquals(CandidateStatus.TIME_BASE_UNKNOWN, sample.frameStatus)
        assertNull(sample.candidateDeltaMs)
    }
}
