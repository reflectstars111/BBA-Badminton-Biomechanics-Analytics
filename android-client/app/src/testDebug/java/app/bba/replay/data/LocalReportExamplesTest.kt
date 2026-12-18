package app.bba.replay.data

import org.junit.Assert.*
import org.junit.Test

class LocalReportExamplesTest {
    @Test fun debugTimelineFitsDemoMediaAndDerivedCountsAgreeWithSample() {
        val dual = sampleReport(single = false)
        assertEquals("asset:///report-demo/demo.mp4", dual.sourceUrl)
        assertTrue(dual.localDemo)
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

        val single = sampleReport(single = true)
        assertEquals(listOf("near"), single.availableSides())
        assertTrue(single.rallies.all { rally -> single.timeline(rally).all { it.shot.side == "near" } })
        assertTrue(single.turnEvidence().isEmpty())
        assertNull(single.players.first { it.side == "far" }.distance)
        assertFalse(single.canReviewOpposition())
        assertEquals("near", single.visibleCharts().single().side)
        assertEquals("demo-near", single.findingEvidence(single.cards.single()).single().id)
    }
}
