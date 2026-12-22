package app.bba.replay.player

import app.bba.replay.data.Evidence
import app.bba.replay.data.Rally
import app.bba.replay.data.Shot
import org.junit.Assert.*
import org.junit.Test

class EvidenceResolverTest {
    private val rallies = listOf(Rally("r1", 2000, 5000))
    private val evidence = Evidence("w1", "r1", "experimental", listOf(1000L, 1600L, 2400L).map {
        Shot(it, "near", null, "unknown", null)
    })

    @Test fun resolvesThreeShotsAndPreRoll() {
        val window = requireNotNull(resolveEvidence(evidence, rallies, 14200))
        assertEquals(listOf(3000L, 3600L, 4400L), window.shots.map { it.positionMs })
        assertEquals(2500L, window.preRollMs)
        assertEquals(4400L, window.endMs)
    }

    @Test fun rejectsInvalidTimestamps() {
        assertNull(sourceMs(2000, -1, 5000))
        assertNull(sourceMs(2000, 5000, 5000))
        assertNull(sourceMs(Long.MAX_VALUE, 1, 5000))
        assertNull(resolveEvidence(evidence, rallies, 4400))
        assertNull(resolveEvidence(evidence.copy(events = evidence.events.reversed()), rallies))
    }

    @Test fun rejectsUnknownRalliesAndIneligibleEvidence() {
        assertNull(resolveEvidence(evidence.copy(rallyId = "missing"), rallies))
        assertNull(resolveEvidence(evidence.copy(eligibility = "not_eligible"), rallies))
        assertNull(resolveEvidence(evidence.copy(events = emptyList()), rallies))
        assertNull(resolveEvidence(evidence, rallies + rallies))
    }

    @Test fun preRollNeverStartsBeforeRally() {
        val early = evidence.copy(events = listOf(evidence.events.first().copy(offsetMs = 1)))
        assertEquals(2000L, requireNotNull(resolveEvidence(early, rallies)).preRollMs)
    }

    @Test fun diagnosticMetadataUsesExactRallyAndLastShotAcrossActualOrUnknownFps() {
        val events = evidence.events.mapIndexed { i, shot -> shot.copy(frame = i.toLong() + 10) }
        listOf(30.0, 50.0, 29.97, null).forEach { fps ->
            val rally = Rally("003", 2000, 5000, fps = fps, events = events)
            val window = requireNotNull(resolveEvidence(evidence.copy(rallyId = "003", events = events), listOf(rally)))
            assertEquals(4400L, window.endMs)
            assertEquals(2500L, window.preRollMs)
            val final = window.locationContext(window.shots.lastIndex, LocationOperation.THREE_SHOT_END)
            assertEquals("003", final.rallyId)
            assertEquals(fps, final.sourceFps)
            assertEquals("回合第 3 拍", final.shotLabel)
            assertEquals("回合第 2 拍", rally.locationContext(events[1], LocationOperation.RALLY_SHOT).shotLabel)
            assertNull(rally.exactShotNumber(events[1].copy(offsetMs = events[1].offsetMs + 1)))
        }
    }
}
