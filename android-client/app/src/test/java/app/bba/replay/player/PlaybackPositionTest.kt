package app.bba.replay.player

import org.junit.Assert.assertEquals
import org.junit.Test

class PlaybackPositionTest {
    @Test fun capsKnownDurationAndPreservesPositionsWhileDurationIsUnknown() {
        assertEquals(14_200L, boundedPlaybackPosition(14_201L, 14_200L))
        assertEquals(12_567L, boundedPlaybackPosition(12_567L, 14_200L))
        assertEquals(1_600L, boundedPlaybackPosition(1_600L, androidx.media3.common.C.TIME_UNSET))
        assertEquals(0L, boundedPlaybackPosition(-1L, 14_200L))
    }
}
