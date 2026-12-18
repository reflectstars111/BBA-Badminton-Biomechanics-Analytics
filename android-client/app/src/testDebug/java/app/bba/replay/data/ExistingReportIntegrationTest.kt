package app.bba.replay.data

import app.bba.replay.player.resolveEvidence
import java.io.File
import java.util.zip.ZipFile
import kotlinx.coroutines.runBlocking
import okhttp3.HttpUrl
import okhttp3.HttpUrl.Companion.toHttpUrl
import okhttp3.OkHttpClient
import okhttp3.Request
import org.junit.Assume.assumeTrue
import org.junit.Test

/**
 * Explicit, read-only handoff acceptance. The two local file paths are the only inputs.
 * Never log credentials, URLs, IDs, response text or underlying exception messages.
 */
class ExistingReportIntegrationTest {
    private class Account(val alias: String, val username: String, val password: String, val taskId: String)
    private class Handoff(val base: HttpUrl, val accounts: List<Account>)

    @Test fun existingReports() = runBlocking {
        val credentials = System.getenv("BBA_INTEGRATION_CREDENTIALS")
        val archive = System.getenv("BBA_INTEGRATION_ARCHIVE")
        assumeTrue("Explicit local integration inputs required", !credentials.isNullOrBlank() && !archive.isNullOrBlank())
        var step = "read local handoff"
        try {
            ZipFile(requireNotNull(archive)).use { zip ->
                val handoff = readHandoff(File(requireNotNull(credentials)), zip)
                val accountA = handoff.accounts.first()
                step = "parse supplied sample with production Moshi"
                val sampleTask = parse<AnalysisTask>(zip, "task")
                val sample = parse<RealReport>(zip, "report").model(handoff.base, accountA.taskId)
                val sampleAnswer = parse<RealAnswer>(zip, "coach").model(sample)
                verifyTask(sampleTask, sample, accountA)
                describeReport("LOCAL ZIP A", sample)
                describeAnswer("LOCAL ZIP A", sample, sampleAnswer)

                val auth = AuthRepository(handoff.base)
                val sessions = mutableListOf<Pair<Account, Session>>()
                var failure: String? = null
                try {
                    step = "health"
                    val health = auth.health()
                    check(health.maxBytes > 0 && health.retentionDays > 0)
                    println("HTTP health success max_upload_bytes=${health.maxBytes} retention_days=${health.retentionDays}")
                    for (account in handoff.accounts) {
                        step = "${account.alias} login and me"
                        val session = auth.login(account.username, account.password)
                        sessions.add(account to session)
                        check(session.username == account.username)
                        println("HTTP ${account.alias} login/me success")
                    }
                    check(sessions.map { it.second.userId }.distinct().size == 2)
                    val connections = sessions.map { (_, session) -> RealConnection(handoff.base, { session.token }) }
                    val workflows = connections.map(::RealWorkflowRepository)
                    val reports = connections.map(::RealReportRepository)
                    val confirmedReports = mutableListOf<ReplayReport>()
                    for ((index, pair) in sessions.withIndex()) {
                        val (account, _) = pair
                        val other = sessions[1 - index].first
                        step = "${account.alias} own task and report"
                        val task = workflows[index].task(account.taskId)
                        val report = reports[index].report(account.taskId)
                        verifyTask(task, report, account)
                        confirmedReports.add(report)
                        println("HTTP ${account.alias} own task/report success report_ready=true")
                        describeReport("ONLINE KOTLIN ${account.alias}", report)

                        step = "${account.alias} history isolation"
                        var cursor: String? = null
                        var found = false
                        do {
                            val page = workflows[index].history(cursor)
                            check(page.items.none { it.id == other.taskId })
                            found = found || page.items.any { it.id == account.taskId }
                            cursor = page.cursor
                        } while (cursor != null)
                        check(found)
                        println("HTTP ${account.alias} history own present / other absent")

                        step = "${account.alias} cross-account task"
                        expectStatus(404) { workflows[1 - index].task(account.taskId) }
                        step = "${account.alias} cross-account report"
                        expectStatus(404) { reports[1 - index].report(account.taskId) }
                        println("HTTP ${account.alias} other identity task/report 404")

                        val media = listOf(
                            "source" to report.sourceUrl,
                            "analysis" to requireNotNull(report.analysisVideoUrl),
                            "chart" to requireNotNull(report.charts.firstNotNullOfOrNull { it.url }),
                        )
                        val anonymous = httpClient().build()
                        for ((kind, url) in media) {
                            step = "${account.alias} $kind own Range"
                            range(workflows[index].mediaClient, url, 206)
                            step = "${account.alias} $kind other identity Range"
                            range(workflows[1 - index].mediaClient, url, 404)
                            step = "${account.alias} $kind anonymous Range"
                            range(anonymous, url, 401)
                            println("HTTP ${account.alias} $kind own 206 (20 bytes), other 404, anonymous 401")
                        }
                    }
                    val onlineA = confirmedReports.first()
                    println("ONLINE KOTLIN A matches supplied report=${onlineA == sample}")
                    step = "A near coach question"
                    val answer = reports.first().ask(onlineA, "near", "攻防转折")
                    describeAnswer("ONLINE KOTLIN A", onlineA, answer)
                    println("HTTP A near coach question success (one request)")
                } catch (problem: Exception) {
                    failure = "$step: ${safeFailure(problem)}"
                    println("HTTP INCOMPLETE $failure")
                } finally {
                    for ((account, session) in sessions) {
                        try {
                            auth.logout(session.token)
                            expectStatus(401) { auth.identify(session) }
                            println("HTTP ${account.alias} logout success / old token 401")
                        } catch (problem: Exception) {
                            val issue = "${account.alias} logout/revocation: ${safeFailure(problem)}"
                            println("HTTP INCOMPLETE $issue")
                            failure = failure ?: issue
                        }
                    }
                }
                check(failure == null) { "See sanitized integration steps" }
            }
        } catch (problem: Exception) {
            // Test runners may publish exception messages. Never attach the original throwable.
            throw AssertionError("Integration stopped at $step (${safeFailure(problem)}); see sanitized steps")
        }
    }

    private fun readHandoff(credentials: File, zip: ZipFile): Handoff {
        val text = credentials.readText()
        val base = Regex("""https://[A-Za-z0-9.-]+(?::[0-9]+)?/api/v1/""")
            .find(text)?.value?.toHttpUrl() ?: error("Missing base")
        val script = entry(zip, "check_api.py")
        val rows = text.lineSequence().filter { it.startsWith("|") }.drop(2).map {
            it.trim('|').split('|').map { cell -> cell.trim().trim('`') }
        }.toList()
        check(rows.size == 2 && rows.all { it.size == 2 })
        val accounts = rows.mapIndexed { index, fields ->
            val username = fields[0]
            val id = Regex("""["']${Regex.escape(username)}["']\s*:\s*["']([^"']+)["']""")
                .find(script)?.groupValues?.get(1) ?: error("Missing account mapping")
            Account(if (index == 0) "A" else "B", username, fields[1], id)
        }
        check(script.contains("${base.scheme}://${base.host}") && accounts.map { it.taskId }.distinct().size == 2)
        return Handoff(base, accounts)
    }

    private fun entry(zip: ZipFile, name: String): String =
        zip.getInputStream(requireNotNull(zip.getEntry(name))).bufferedReader().use { it.readText() }

    private inline fun <reified T> parse(zip: ZipFile, name: String): T =
        requireNotNull(moshi.adapter(T::class.java).fromJson(entry(zip, "A-真实任务/$name.json")))

    private fun verifyTask(task: AnalysisTask, report: ReplayReport, account: Account) {
        check(task.id == account.taskId && report.id == account.taskId)
        check(task.status == "success" && task.reportReady && report.revision > 0)
        check(task.revision == null || task.revision == report.revision)
    }

    private fun describeReport(label: String, report: ReplayReport) {
        val events = report.rallies.flatMap { report.timeline(it) }
        val confirmed = events.count { it.shot.source == "confirmed" }
        val phases = report.rallies.sumOf { it.phases.orEmpty().size }
        val speeds = report.rallies.sumOf { it.estimatedSpeeds.orEmpty().size }
        val stats = report.initiative
        check(report.charts.all { it.url != null })
        check(report.evidence.all { resolveEvidence(it, report.rallies) != null })
        check(report.rallies.all { rally ->
            report.timeline(rally).all { it.ms == rally.startMs + it.shot.offsetMs && it.ms < requireNotNull(rally.endMs()) }
        })
        println("$label scope=${report.scope} revision=${report.revision} rallies=${report.rallies.size} " +
            "duration_ms=${rallyStats(report.rallies).totalMs} fps=${report.rallies.singleOrNull()?.fps} " +
            "events=${events.size} confirmed=$confirmed pending=${events.size - confirmed} first_ms=${events.firstOrNull()?.ms}")
        println("$label charts=${report.charts.size} phases=$phases speeds=$speeds evidence=${report.evidence.size} cards=${report.cards.size} " +
            "pressure=${stats?.pressure} kept=${stats?.kept} even=${stats?.even} lost=${stats?.lost}")
        println("$label near card clips=${report.visibleFindings().filter { it.side == "near" }.flatMap(report::findingEvidence).map { it.events.size }} " +
            "far card clips=${report.visibleFindings().filter { it.side == "far" }.flatMap(report::findingEvidence).map { it.events.size }}")
    }

    private fun describeAnswer(label: String, report: ReplayReport, answer: CoachAnswer) {
        check(answer.revision == report.revision)
        val windows = answer.evidence.map { requireNotNull(resolveEvidence(it, report.rallies)) }
        val matching = report.visibleFindings().filter { card ->
            card.side == "near" && card.drill.isNotBlank() && report.findingEvidence(card).any { it in answer.evidence }
        }
        val outcomes = report.turnEvidence().filter { turn -> windows.any { it == turn.replay } }.map { it.outcome }
        println("$label answer_mode=${answer.mode} revision=${answer.revision} samples=${answer.sampleSize} " +
            "windows=${windows.size} matching_near_drills=${matching.size} outcomes=$outcomes")
        println("$label answer_positions_ms=${windows.map { window -> window.shots.map { it.positionMs } }}")
    }

    private suspend fun expectStatus(expected: Int, action: suspend () -> Unit) {
        try {
            action()
            error("Expected denied response")
        } catch (failure: ApiFailure) {
            check(failure.status == expected) { "Unexpected HTTP status" }
        }
    }

    private fun range(client: OkHttpClient, url: String, expected: Int) {
        val request = Request.Builder().url(url).header("Range", "bytes=10-29").build()
        client.newCall(request).execute().use { response ->
            if (response.code != expected) throw ApiFailure(response.code, null)
            if (expected == 206) {
                check(response.header("Content-Range")?.matches(Regex("""bytes 10-29/[0-9]+""")) == true)
                val source = requireNotNull(response.body).source()
                check(source.readByteArray(20).size == 20 && source.exhausted())
            }
        }
    }

    private fun safeFailure(problem: Exception): String =
        if (problem is ApiFailure) "HTTP ${problem.status}" else problem.javaClass.simpleName
}
