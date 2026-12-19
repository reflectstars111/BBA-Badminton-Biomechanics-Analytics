package app.bba.replay.ui

import org.junit.Assert.assertEquals
import org.junit.Test

class ChartInteractionTest {
    @Test fun fitsEntireImageAndBoundsPanToZoomedContent() {
        val portrait = fitChart(1600, 1800, 320f, 600f)
        assertEquals(320f, portrait.width, .001f)
        assertEquals(360f, portrait.height, .001f)
        assertEquals(0f, portrait.panLimit(320f, 600f, 1f).x, .001f)
        assertEquals(0f, portrait.panLimit(320f, 600f, 1f).y, .001f)
        assertEquals(160f, portrait.panLimit(320f, 600f, 2f).x, .001f)
        assertEquals(60f, portrait.panLimit(320f, 600f, 2f).y, .001f)
        val landscape = fitChart(1600, 1800, 760f, 200f)
        assertEquals(200f, landscape.height, .001f)
        assertEquals(177.7778f, landscape.width, .001f)
    }

    @Test fun distinguishesSingleThreeAndOtherEvidenceCounts() {
        assertEquals("定位第1组单拍", evidencePlaybackLabel(0, 1))
        assertEquals("回放第1组三拍", evidencePlaybackLabel(0, 3))
        assertEquals("回放第2组 · 2拍", evidencePlaybackLabel(1, 2))
    }
}
