package app.bba.replay.ui

import app.bba.replay.data.ReportChart
import org.junit.Assert.assertEquals
import org.junit.Test

class ChartTitleTest {
    @Test fun heatmapTitleOnlyUsesExplicitSide() {
        assertEquals("球场热力图", chartTitle(ReportChart("near_heatmap", null)))
        assertEquals("球场热力图", chartTitle(ReportChart("far_heatmap", null)))
        assertEquals("远端 · 球场热力图", chartTitle(ReportChart("near_heatmap", null, side = "far")))
        assertEquals("近端 · 球场热力图", chartTitle(ReportChart("heatmap", null, side = "near")))
    }
}
