package app.bba.replay.data

import app.bba.replay.availableModes
import app.bba.replay.buildDemoEnvironment
import kotlinx.coroutines.runBlocking
import okhttp3.Request
import org.junit.Assert.*
import org.junit.Test

class RunModeAndSummaryTest {
    @Test fun offlineUsesOnlyLocalReportsAndHasNoWorkflow() = runBlocking {
        assertEquals(RunMode.OFFLINE_DEMO, availableModes.first())
        val offline = requireNotNull(buildDemoEnvironment(RunMode.OFFLINE_DEMO))
        assertNull(offline.workflow)
        assertNull(offline.exampleId)
        assertNull(offline.mockEndpoint)
        assertEquals(setOf(DUAL_EXAMPLE, NEAR_EXAMPLE), offline.localReportExamples.keys)
        for (id in offline.localReportExamples.keys) {
            val report = offline.repository.report(id)
            assertTrue(report.localDemo)
            assertEquals("asset:///report-demo/demo.mp4", report.sourceUrl)
            assertTrue(runCatching { offline.repository.ask(report, "near", "test") }.exceptionOrNull() is ProtocolFailure)
        }
        assertTrue(runCatching { offline.repository.report("http_mock") }.exceptionOrNull() is ProtocolFailure)
        val request = Request.Builder().url("http://127.0.0.1:8787/").build()
        val error = runCatching { offline.repository.mediaClient.newCall(request).execute().close() }.exceptionOrNull()
        assertEquals("Offline demo has no network access", error?.message)
        val mock = requireNotNull(buildDemoEnvironment(RunMode.HTTP_MOCK))
        assertNotNull(mock.workflow)
        assertNotNull(mock.exampleId)
        assertTrue(mock.localReportExamples.isEmpty())
    }

    @Test fun singleSideSummaryUsesOnlyActualScopedFieldsAndUnknownChartsStayUnassigned() {
        val single = sampleReport(single = true).copy(
            localDemo = false,
            charts = listOf(ReportChart("near_heatmap", "https://example.invalid/chart")),
            players = listOf(PlayerMetric("near", 0.0, null, "eligible", null),
                PlayerMetric("far", 20.0, 4.0, "eligible", null)),
            strokes = listOf(StrokeCount("near", "吊球", 0, 2), StrokeCount("far", "杀球", 99, 100)),
            cards = emptyList(),
        )
        assertTrue(single.usesSingleSideSummary())
        assertTrue(single.hasUnassignedCharts())
        assertTrue(single.visibleCharts().isEmpty())
        val lines = single.singleSideSummary("near")
        assertTrue(lines.any { it.contains("0 m") })
        assertTrue(lines.none { it.contains("平均速度") || it.contains("20 m") })
        assertTrue(lines.any { it.contains("已确认 0 次") && it.contains("候选与待核 2 次") })
        assertTrue(single.singleSideSummary("far").isEmpty())
        assertFalse(single.copy(localDemo = true).usesSingleSideSummary())
    }
}
