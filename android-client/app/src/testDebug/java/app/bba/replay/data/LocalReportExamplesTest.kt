package app.bba.replay.data

import okhttp3.HttpUrl.Companion.toHttpUrl
import org.junit.Assert.*
import org.junit.Test

class LocalReportExamplesTest {
    @Test fun debugTimelineFitsDemoMediaAndDerivedCountsAgreeWithSample() {
        val base = "http://127.0.0.1:8787/api/v1/".toHttpUrl()
        val dual = sampleReport(base, single = false)
        assertEquals("http://127.0.0.1:8787/api/v1/media/demo.mp4", dual.sourceUrl)
        assertTrue(dual.rallies.all { requireNotNull(it.endMs()) <= 14_200L })
        val turns = dual.turnEvidence()
        val initiative = requireNotNull(dual.initiative)
        assertEquals(initiative.pressure, turns.size)
        assertEquals(initiative.kept, turns.count { it.outcome == TurnOutcome.KEPT })
        assertEquals(initiative.even, turns.count { it.outcome == TurnOutcome.EVEN })
        assertEquals(initiative.lost, turns.count { it.outcome == TurnOutcome.LOST })
        assertEquals(initiative.pending, dual.evidence.size - turns.size)
        assertEquals(dual.rallies.sumOf { it.events.orEmpty().size }, dual.strokes.sumOf { it.confirmed + it.pending })
        assertNotNull(dual.demoNotice)
        assertTrue(dual.charts.all { it.demoAsset != null })

        val single = sampleReport(base, single = true)
        assertEquals(listOf("near"), single.availableSides())
        assertTrue(single.rallies.all { rally -> single.timeline(rally).all { it.shot.side == "near" } })
        assertTrue(single.turnEvidence().isEmpty())
        assertNull(single.players.first { it.side == "far" }.distance)
    }
}
