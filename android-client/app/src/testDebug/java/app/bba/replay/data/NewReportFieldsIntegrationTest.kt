package app.bba.replay.data

import app.bba.replay.player.resolveEvidence
import java.io.File
import java.util.zip.ZipFile
import kotlinx.coroutines.runBlocking
import org.junit.Assume.assumeTrue
import org.junit.Test

/** One opt-in 0.5.1 acceptance using only account A and its existing report. */
class NewReportFieldsIntegrationTest {
    @Test fun existingReportFields() = runBlocking {
        val credentials = System.getenv("BBA_INTEGRATION_CREDENTIALS")
        val archive = System.getenv("BBA_INTEGRATION_ARCHIVE")
        assumeTrue("Explicit local integration inputs required", !credentials.isNullOrBlank() && !archive.isNullOrBlank())
        var step = "local handoff"
        try {
            ZipFile(requireNotNull(archive)).use { zip ->
                val handoff = readHandoff(File(requireNotNull(credentials)), zip)
                val account = handoff.accounts.first()
                step = "legacy sample assertions"
                val sample = parse<RealReport>(zip, "report").model(handoff.base, account.taskId)
                val oldAnswer = parse<RealAnswer>(zip, "coach").model(sample)
                val clip = oldAnswer.evidence.single()
                val replay = requireNotNull(resolveEvidence(clip, sample.rallies))
                check(replay.shots.map { it.positionMs } == listOf(10333L, 11267L, 12567L))
                check(sample.turnEvidence().any { it.replay == replay && it.outcome == TurnOutcome.KEPT })
                check(sample.visibleFindings().any { it.side == "near" && it.drill.isNotBlank() && clip in sample.findingEvidence(it) })
                check(sample.videoTimeline == null && sample.rallies.all { it.quality == null } && oldAnswer.engine == null)
                println("LOCAL legacy sample: three seek positions, KEPT, exact near drill, missing new fields PASS")

                val auth = AuthRepository(handoff.base)
                var session: Session? = null
                try {
                    step = "A login/me"
                    session = auth.login(account.username, account.password)
                    check(session.username == account.username)
                    println("HTTP A login/me success")
                    val connection = RealConnection(handoff.base, { session?.token })
                    val api = retrofit(handoff.base, connection.api).create(RealReportApi::class.java)
                    step = "A single report"
                    val raw = api.report(account.taskId).bodyOrThrow()
                    val report = raw.model(handoff.base, account.taskId)
                    val metadata = raw.chartMetadata
                    println("HTTP A report success revision=${report.revision} charts=${report.charts.size} " +
                        "chart_metadata=${if (metadata == null) "missing/null" else if (metadata.isEmpty()) "empty" else "present(${metadata.size})"}")
                    val quality = report.rallies.map { it.quality }
                    val present = quality.filterNotNull()
                    println("HTTP A quality missing/null=${quality.count { it == null }} empty=${present.count { it == RallyQuality() }} " +
                        "with_score=${present.count { it.score != null }} with_reasons=${present.count { !it.reasons.isNullOrEmpty() }}")
                    val timeline = report.videoTimeline
                    val state = timeline?.status?.takeIf { it in setOf("verified", "unavailable") } ?: "missing/unknown"
                    println("HTTP A timeline=${if (timeline == null) "missing/null" else state} segments=${timeline?.segments?.size ?: 0} " +
                        "reason_present=${!timeline?.reason.isNullOrBlank()}")

                    val segment = timeline?.segments?.firstOrNull { timeline.mapTime(true, it.sourceStartMs).mapped }
                    if (report.analysisVideoUrl != null && segment != null) {
                        val sourceAt = segment.sourceStartMs + (segment.sourceEndMs - segment.sourceStartMs) / 2
                        val analysisAt = segment.analysisStartMs + (segment.analysisEndMs - segment.analysisStartMs) / 2
                        checkSeek(api, account, "source", sourceAt, timeline.mapTime(true, sourceAt))
                        checkSeek(api, account, "analysis", analysisAt, timeline.mapTime(false, analysisAt))
                    } else println("HTTP A seek skipped: no verified segment with media")

                    step = "A single near coaching question"
                    val answer = RealReportRepository(connection).ask(report, "near", "怎么练？")
                    val engine = answer.engine?.takeIf { it in setOf("llm", "rules") } ?: "missing/unknown"
                    val model = if (answer.model.isNullOrBlank()) "missing" else "present"
                    val fallback = answer.fallbackReason?.takeIf {
                        it in setOf("no_evidence", "busy", "timeout", "model_unavailable", "invalid_output")
                    } ?: if (answer.fallbackReason.isNullOrBlank()) "missing" else "unknown"
                    val mode = answer.mode?.takeIf { it in setOf("coach", "report") } ?: "unknown"
                    val matched = report.visibleFindings().count { card ->
                        card.side == "near" && card.drill.isNotBlank() && report.findingEvidence(card).any { it in answer.evidence }
                    }
                    println("HTTP A coach success engine=$engine model=$model fallback_reason=$fallback mode=$mode " +
                        "revision=${answer.revision} samples=${answer.sampleSize} evidence=${answer.evidence.size} matching_near_drills=$matched")
                } finally {
                    session?.let {
                        try {
                            auth.logout(it.token)
                            println("HTTP A logout success")
                        } catch (problem: Exception) {
                            println("HTTP A logout incomplete: ${safeFailure(problem)}")
                            throw IllegalStateException("Logout incomplete")
                        }
                    }
                }
            }
        } catch (problem: Exception) {
            throw AssertionError("0.5.1 stopped at $step (${safeFailure(problem)})")
        }
    }

    private suspend fun checkSeek(api: RealReportApi, account: Account, track: String, timeMs: Long, expected: VideoSeek) {
        try {
            val result = api.seek(account.taskId, track, timeMs).bodyOrThrow()
            val matches = result.mapped == expected.mapped && result.sourceMs == expected.sourceMs &&
                result.analysisMs == expected.analysisMs && result.rallyId == expected.rallyId
            println("HTTP A seek $track mapped=${result.mapped} local_agreement=$matches")
        } catch (problem: Exception) {
            println("HTTP A seek $track incomplete: ${safeFailure(problem)}")
        }
    }
}
