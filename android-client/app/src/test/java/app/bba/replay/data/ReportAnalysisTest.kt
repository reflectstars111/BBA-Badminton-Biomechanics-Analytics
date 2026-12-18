package app.bba.replay.data

import org.junit.Assert.*
import org.junit.Test

class ReportAnalysisTest {
    @Test fun pressureIsDenominatorAndUnusableRatiosStayMissing() {
        val metrics = Initiative("experimental", null, 8, 3, 2, 3, 4)
        assertEquals(.375, initiativeFractions(metrics)?.get(TurnOutcome.KEPT))
        assertEquals(.25, initiativeFractions(metrics)?.get(TurnOutcome.EVEN))
        assertNull(initiativeFractions(metrics.copy(pressure = 0)))
        assertNull(initiativeFractions(metrics.copy(pressure = 12)))
        assertNull(initiativeFractions(metrics.copy(kept = null)))
        assertNull(initiativeFractions(metrics.copy(eligibility = "not_eligible")))
        assertEquals("0 m", metricText(0.0, "m"))
        assertEquals("缺失", metricText(null, "m"))
    }

    @Test fun usesServerClockAndDoesNotHighlightBeforeFirstShotOrBetweenRallies() {
        val shot = Shot(750, "near", "杀球", "confirmed", "主动", frame = 45)
        val first = Rally("r1", 1200, 2000, fps = 50.0, events = listOf(shot))
        val second = Rally("r2", 4000, 1000, events = emptyList())
        val rallies = listOf(first, second)
        val report = report(rallies)
        val events = report.timeline(first)
        assertEquals(1950L, events.single().ms)
        assertEquals("r1", playingRally(rallies, 3199)?.id)
        assertNull(playingRally(rallies, 3200))
        assertNull(currentEvent(events, "r1", 1949))
        assertEquals(shot, currentEvent(events, "r1", 1950)?.shot)
        assertNull(currentEvent(events, null, 3600))
        assertEquals(RallyStats(2, 3000L, 1500L, 2000L), rallyStats(rallies))
        assertTrue(report.copy(scope = "far_only").timeline(first).isEmpty())
    }

    @Test fun usesSuppliedContiguousClipsWithoutJoiningAcrossOtherEvents() {
        val shots = listOf(
            Shot(0, "near", "吊球", "confirmed", "半主动", 0),
            Shot(700, "far", "挑球", "candidate", "半被动", 20),
            Shot(1400, "near", "杀球", "candidate", "主动", 40),
            Shot(2110, "far", "平抽", "candidate", "均势", 60),
        )
        val contiguous = Evidence("good", "r1", "experimental", shots.take(3))
        val broken = Evidence("broken", "r1", "experimental", listOf(shots[0], shots[1], shots[2].copy(offsetMs = 1600)))
        val skip = Evidence("skip", "r1", "experimental", shots.take(3))
        val rnd = Shot(400, null, null, "unknown", null, 12)
        val rally = Rally("r1", 0, 3000, events = shots)
        val report = report(listOf(rally)).copy(evidence = listOf(contiguous, broken))
        assertEquals(TurnOutcome.KEPT, report.turnEvidence().single().outcome)
        assertTrue(report.copy(rallies = listOf(rally.copy(events = shots + rnd)), evidence = listOf(skip)).turnEvidence().isEmpty())
        assertTrue(report.copy(scope = "near_only").turnEvidence().isEmpty())
    }

    @Test fun scopeAndExactFindingEvidenceControlOpponentAndChartVisibility() {
        val shots = listOf(
            Shot(0, "near", "吊球", "confirmed", "主动", 0),
            Shot(700, "far", "挑球", "confirmed", "被动", 20),
            Shot(1400, "near", "杀球", "candidate", "主动", 40),
        )
        val entry = Evidence("good", "r1", "experimental", shots)
        val card = CoachCard("吊球", "", "练习", listOf("good"), "near", 1, "experimental")
        val dual = report(listOf(Rally("r1", 0, 3000, events = shots))).copy(
            evidence = listOf(entry), cards = listOf(card, card.copy(evidenceIds = listOf("missing"))),
            charts = listOf(ReportChart("near_guess", null), ReportChart("explicit", null, side = "near")),
        )
        assertTrue(dual.canReviewOpposition())
        assertEquals(listOf(entry), dual.findingEvidence(card))
        assertEquals(shots[1], dual.opponentReply(entry))
        assertTrue(dual.findingEvidence(card.copy(evidenceIds = listOf("missing"))).isEmpty())
        assertNull(dual.opponentReply(entry.copy(events = listOf(shots[0], shots[2]))))
        val single = dual.copy(scope = "near_only")
        assertFalse(single.canReviewOpposition())
        assertTrue(single.visibleFindings().isEmpty())
        assertEquals(listOf("explicit"), single.visibleCharts().map { it.name })
        assertNull(single.opponentReply(entry))
        assertFalse(dual.copy(scope = "far_only").canReviewOpposition())
    }

    private fun report(rallies: List<Rally>) =
        ReplayReport("a1", 1, "dual_side", "", emptyList(), rallies, emptyList(), emptyList())
}
