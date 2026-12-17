package app.bba.replay.data

import okhttp3.HttpUrl.Companion.toHttpUrl
import org.junit.Assert.*
import org.junit.Test

class ReportMappingTest {
    private val base = "https://example.org/api/v1/".toHttpUrl()

    @Test fun mapsReportMediaStatsAndExactRallyFields() {
        val json = """
            {
              "analysis_id":"a1","revision":4,"scope":"dual_side","identity_confirmed":false,
              "calibration":"validated","media_url":"/api/v1/media/source",
              "analysis_video_url":"/api/v1/media/analysis",
              "charts":{"near_heatmap":"/api/v1/media/chart","bad":"https://untrusted.org/chart"},
              "players":[{"side":"near","distance_m":0,"avg_speed_mps":null,"max_speed_mps":2.5,
                          "coverage":0.72,"eligibility":"eligible","reason":null}],
              "strokes":[{"side":"near","label":"吊球","confirmed":1,"pending":0}],
              "initiative":{"eligibility":"experimental","reason":null,"pressure":1,"kept":0,"even":1,"lost":0,"pending":2},
              "initiative_by_side":{"near":{"eligibility":"experimental","reason":null,
                                           "pressure":1,"kept":0,"even":1,"lost":0,"pending":2}},
              "shuttle_avg_px_s":123.5,
              "rallies":[{"rally_id":"r1","source_start_frame":100,"source_end_frame":200,
                         "source_start_ms":2050,"duration_ms":1990,"fps":50.0,
                         "events":[{"frame":18,"time_ms":341,"side":"near","stroke":"吊球","source":"confirmed",
                                    "level":"主动","pressure":"近端主动","angles_2d_deg":{"candidate_left_elbow_angle_deg":115.5}}],
                         "phases":[{"phase":"contact_window","side":"near","start_frame":17,"end_frame":20}],
                         "estimated_speeds":[{"frame":18,"side":"near","speed_kmh":167.3,"eligibility":"experimental"}]}],
              "evidence":[{"id":"w1","rally_id":"r1","eligibility":"experimental",
                           "events":[{"frame":18,"time_ms":341,"side":"near","stroke":"吊球","source":"confirmed","level":"主动"}]}],
              "coach_cards":[{"side":"near","title":"吊球衔接","detail":"观察回位","drill":"吊球后启动",
                              "sample_size":1,"evidence_ids":["w1"],"eligibility":"experimental","tendencies":["控网"]}]
            }
        """.trimIndent()
        val dto = requireNotNull(moshi.adapter(RealReport::class.java).fromJson(json))
        val report = dto.model(base, "a1")
        assertEquals(4, report.revision)
        assertEquals(false, report.identityConfirmed)
        assertEquals("validated", report.calibration)
        assertEquals("https://example.org/api/v1/media/source", report.sourceUrl)
        assertEquals("https://example.org/api/v1/media/analysis", report.analysisVideoUrl)
        assertEquals("https://example.org/api/v1/media/chart", report.charts.first().url)
        assertNull(report.charts.last().url)
        assertEquals(0.0, report.players.single().distance)
        assertNull(report.players.single().averageSpeed)
        assertEquals(2.5, report.players.single().maximumSpeed)
        assertEquals(.72, report.players.single().coverage)
        assertEquals(123.5, report.shuttleAvgPxS)
        assertEquals(0, report.strokes.single().pending)
        assertEquals(report.initiative, report.initiativeBySide["near"])
        val rally = report.rallies.single()
        assertEquals(100L, rally.startFrame)
        assertEquals(200L, rally.endFrame)
        assertEquals(50.0, rally.fps)
        assertEquals(2391L, report.timeline(rally).single().ms)
        val event = requireNotNull(rally.events).single()
        assertEquals(18L, event.frame)
        assertEquals("近端主动", event.pressure)
        assertEquals(115.5, event.angles?.get("candidate_left_elbow_angle_deg"))
        assertEquals(MotionPhase("contact_window", "near", 17, 20), rally.phases?.single())
        assertEquals(EstimatedSpeed(18, "near", 167.3, "experimental"), rally.estimatedSpeeds?.single())
        assertEquals(listOf("控网"), report.cards.single().tendencies)
        assertEquals(1, report.cards.single().sampleSize)
        assertEquals("w1", report.evidence.single().id)
        assertThrows(ProtocolFailure::class.java) { dto.model(base, "a2") }
    }

    @Test fun usesInlineAnswerEvidenceBeforeSameRevisionReportFallback() {
        val oldShot = Shot(500, "near", "吊球", "candidate", null)
        val old = Evidence("w1", "r1", "experimental", listOf(oldShot))
        val fallback = old.copy(id = "w2")
        val report = ReplayReport("a1", 2, "dual_side", "", emptyList(), listOf(Rally("r1", 0, 1800)),
            listOf(old, fallback), emptyList())
        val presented = EvidenceDto("w1", "r1", "experimental", listOf(EventDto(700, "near", "吊球", "confirmed", null)))
        val reply = RealAnswer("样例", "coach", 10, 2, listOf("w1", "w2", "w1", "missing"), listOf(presented))
        val result = reply.model(report)
        assertEquals(10, result.sampleSize)
        assertEquals(2, result.revision)
        assertEquals(listOf("w1", "w2"), result.evidence.map(Evidence::id))
        assertEquals(700L, result.evidence.first().events.single().offsetMs)
        assertEquals(500L, result.evidence.last().events.single().offsetMs)
        assertThrows(RevisionFailure::class.java) { reply.copy(revision = 3).model(report) }
    }
}
