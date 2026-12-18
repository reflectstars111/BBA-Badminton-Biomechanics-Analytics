package app.bba.replay.data

import app.bba.replay.ui.chartAttribution
import app.bba.replay.ui.coachEngineLabel
import app.bba.replay.ui.coachFallbackLabel
import okhttp3.HttpUrl.Companion.toHttpUrl
import org.junit.Assert.*
import org.junit.Test

class NewReportMetadataTest {
    @Test fun mapsStructuredFieldsAndKeepsOldChartsNeutral() {
        val base = "https://example.org/api/v1/".toHttpUrl()
        val dto = requireNotNull(moshi.adapter(RealReport::class.java).fromJson("""
            {
              "analysis_id":"sample","revision":2,"scope":"near_only","identity_confirmed":false,
              "calibration":"validated","media_url":"/api/v1/media/source",
              "analysis_video_url":"/api/v1/media/analysis",
              "charts":{"player_near_standardized_halfcourt_heatmap":"/api/v1/media/old",
                        "rally_chart":"/api/v1/media/rally","ball":"/api/v1/media/ball",
                        "unknown":"/api/v1/media/unknown","legacy_near_guess":"/api/v1/media/legacy",
                        "unsafe":"/api/v1/media/safe"},
              "chart_metadata":[
                {"key":"player_near_standardized_halfcourt_heatmap","url":"/api/v1/media/new","side":"far","scope":"match","metric":"heatmap"},
                {"key":"rally_chart","url":"/api/v1/media/rally","side":"both","scope":"rally","rally_id":"007","metric":"trajectory"},
                {"key":"ball","url":"/api/v1/media/ball","side":"none","scope":"match","metric":"ball"},
                {"key":"unknown","url":"/api/v1/media/unknown","side":"unknown","scope":"unknown"},
                {"key":"unsafe","url":"https://other.invalid/chart","side":"near","scope":"match"}
              ],
              "players":[],"strokes":[],
              "initiative":{"eligibility":"not_eligible","reason":null,"pressure":null,"kept":null,"even":null,"lost":null,"pending":null},
              "initiative_by_side":{},"shuttle_avg_px_s":null,"evidence":[],"coach_cards":[],
              "rallies":[{"rally_id":"007","source_start_ms":1000,"duration_ms":4000,
                "quality":{"score":0,"grade":"poor","confidence":"low","coverage":{"near":0.0,"far":null,"shuttle":0.8},
                           "reasons":["synthetic observation"],"calibration_ok":true}}],
              "timeline":{"status":"verified","reason":null,"source_fps":30.0,"analysis_fps":25.0,
                "segments":[{"rally_id":"007","source_start_ms":1000,"source_end_ms":5000,
                    "analysis_start_ms":0,"analysis_end_ms":4000,"source_start_frame":30,"source_end_frame":150,
                    "analysis_start_frame":0,"analysis_end_frame":100}]}
            }
        """.trimIndent()))
        val report = dto.model(base, "sample")
        val chart = report.charts.first()
        assertEquals("far", chart.side)
        assertEquals("https://example.org/api/v1/media/new", chart.url)
        assertEquals("007", report.charts[1].rallyId)
        assertEquals("双端 · 回合 007", chartAttribution(report.charts[1]))
        assertEquals(listOf("rally_chart", "ball", "unknown", "unsafe"), report.visibleCharts().map { it.name })
        assertTrue(report.hasUnassignedCharts())
        assertNull(report.charts.last().url)
        val quality = requireNotNull(report.rallies.single().quality)
        assertEquals(0, quality.score)
        assertEquals(0.0, quality.coverage?.get("near"))
        assertNull(quality.coverage?.get("far"))
        assertEquals(listOf("synthetic observation"), quality.reasons)
        assertEquals(true, quality.calibrationOk)
        val timeline = requireNotNull(report.videoTimeline)
        assertEquals(25.0, timeline.analysisFps)
        assertEquals(30L, timeline.segments.single().sourceStartFrame)
        assertEquals(1000L, timeline.mapTime(true, 2000).analysisMs)
        assertEquals(2000L, timeline.mapTime(false, 1000).sourceMs)
        val answer = requireNotNull(moshi.adapter(RealAnswer::class.java).fromJson("""
            {"answer":"synthetic","mode":"report","revision":2,"sample_size":0,
             "evidence_ids":[],"evidence":[],"engine":"rules","model":null,"fallback_reason":"invalid_output"}
        """.trimIndent())).model(report)
        assertEquals("report", answer.mode)
        assertEquals("规则检索回答", coachEngineLabel(answer.engine))
        assertTrue(coachFallbackLabel(answer.fallbackReason)?.contains("未通过检查") == true)
        assertTrue(answer.evidence.isEmpty())
        assertEquals("模型辅助回答", coachEngineLabel("llm"))
        assertEquals("教练回答", coachEngineLabel(null))
        assertNull(coachFallbackLabel(null))
    }

    @Test fun mapsBothDirectionsUsingHalfOpenSegmentsAndTiesToEven() {
        val mapping = VideoTimeline("verified", segments = listOf(
            TimelineSegment("001", 1000, 1004, 0, 2),
            TimelineSegment("002", 7000, 7004, 2, 8),
            TimelineSegment("invalid", 9000, 9000, 8, 9),
        ))
        assertEquals(0L, mapping.mapTime(true, 1001).analysisMs)
        assertEquals(1L, mapping.mapTime(true, 1003).analysisMs) // rounded endpoint is clamped
        assertEquals(1002L, mapping.mapTime(false, 1).sourceMs)
        assertEquals("002", mapping.mapTime(false, 2).rallyId)
        assertEquals(4L, mapping.mapTime(true, 7001).analysisMs)
        assertEquals(6L, mapping.mapTime(true, 7003).analysisMs)
        assertFalse(mapping.mapTime(true, 1004).mapped)
        assertFalse(mapping.mapTime(true, 6000).mapped)
        assertFalse(mapping.mapTime(false, 8).mapped)
        assertFalse(mapping.mapTime(true, 9000).mapped)
        assertFalse(mapping.copy(status = "unavailable").mapTime(true, 1000).mapped)
        assertFalse((null as VideoTimeline?).mapTime(false, 0).mapped)
    }
}
