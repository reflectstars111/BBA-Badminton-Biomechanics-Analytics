package app.bba.replay.ui

import app.bba.replay.data.ReportChart
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class ChartTitleTest {
    @Test fun heatmapTitleOnlyUsesExplicitSide() {
        assertEquals("球场热力图", chartTitle(ReportChart("near_heatmap", null)))
        assertEquals("球场热力图", chartTitle(ReportChart("far_heatmap", null)))
        assertEquals("远端 · 球场热力图", chartTitle(ReportChart("near_heatmap", null, side = "far")))
        assertEquals("近端 · 球场热力图", chartTitle(ReportChart("heatmap", null, side = "near")))
    }

    @Test fun knownChartAttributionAndSingleSideMetricScale() {
        assertEquals("回合 001", chartAttribution(ReportChart("chart", null, rallyId = "001")))
        assertEquals("报告级图表 · 端别未标明", chartAttribution(ReportChart("far_guess", null)))
        assertNull(movementBarScale(listOf("near"), listOf(4.5), false))
        assertNull(movementBarScale(listOf("near", "far"), listOf(4.5, null), false))
        assertEquals(4.5, movementBarScale(listOf("near", "far"), listOf(4.5, 0.0), false))
        assertEquals(0.0, movementBarScale(listOf("near", "far"), listOf(0.0, 0.0), false))
        assertEquals(1.0, movementBarScale(listOf("near"), listOf(0.6), true))
    }
}
