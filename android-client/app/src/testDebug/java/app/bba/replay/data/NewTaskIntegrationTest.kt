package app.bba.replay.data

import app.bba.replay.court.coordinates
import app.bba.replay.court.courtIssue
import app.bba.replay.court.courtPoints
import app.bba.replay.player.resolveEvidence
import app.bba.replay.ui.shouldPollAfterFailure
import java.awt.BasicStroke
import java.awt.Color
import java.awt.Font
import java.awt.RenderingHints
import java.awt.image.BufferedImage
import java.io.File
import java.io.IOException
import java.nio.file.Files
import java.nio.file.StandardCopyOption.*
import java.time.Instant
import java.util.zip.ZipFile
import javax.imageio.ImageIO
import kotlinx.coroutines.delay
import kotlinx.coroutines.runBlocking
import okhttp3.MultipartBody
import okhttp3.OkHttpClient
import okhttp3.Request
import org.junit.Assume.assumeTrue
import org.junit.Test

/**
 * Explicitly authorized, single new task. The private run directory is reused for recovery.
 * A confirmed calibration file is required after inspection of the actual server frame.
 */
class NewTaskIntegrationTest {
    @Test fun singleTask() = runBlocking {
        val credentials = System.getenv("BBA_INTEGRATION_CREDENTIALS")
        val archive = System.getenv("BBA_INTEGRATION_ARCHIVE")
        val folder = System.getenv("BBA_UPLOAD_RUN_DIR")
        assumeTrue("Explicit upload acceptance inputs required",
            !credentials.isNullOrBlank() && !archive.isNullOrBlank() && !folder.isNullOrBlank())
        val files = UploadRunFiles(File(requireNotNull(folder)))
        var step = "local inputs"
        try {
            ZipFile(requireNotNull(archive)).use { zip ->
                val handoff = readHandoff(File(requireNotNull(credentials)), zip)
                val account = handoff.accounts.last()
                val auth = AuthRepository(handoff.base)
                var session: Session? = null
                try {
                    step = "health and B login"
                    val health = auth.health()
                    session = auth.login(account.username, account.password)
                    check(session.username == account.username)
                    files.log("B login/me success; max_bytes=${health.maxBytes} retention_days=${health.retentionDays}")
                    val connection = RealConnection(handoff.base, { session?.token })
                    val workflow = RealWorkflowRepository(connection)
                    val options = CaptureOptions(InputKind.CLIPPED, ViewKind.OVERHEAD)
                    step = "upload"
                    val upload = files.read<UploadInfo>("upload.json") ?: run {
                        val video = requireNotNull(zip.getEntry("demo.mp4"))
                        check(video.size in 1..health.maxBytes)
                        files.markOnce("upload-attempted")
                        val started = System.nanoTime()
                        var sentAll = false
                        val body = StreamingVideoBody(video.size, { zip.getInputStream(video) }) { sent ->
                            if (sent == video.size && !sentAll) {
                                sentAll = true
                                files.log("Upload body sent bytes=$sent; waiting for server transcode")
                            }
                        }
                        workflow.upload(MultipartBody.Part.createFormData("file", "demo.mp4", body)).also {
                            files.save("upload.json", it)
                            files.log("UPLOAD success seconds=${secondsSince(started)} width=${it.width} height=${it.height} " +
                                "fps=${it.fps} frames=${it.frameCount} duration_ms=${it.durationMs} retention_days=${it.retentionDays}")
                        }
                    }
                    step = "representative frame"
                    val preview = files.read<CourtPreview>("preview.json") ?: workflow.preview(upload.id, options, null).also {
                        files.save("preview.json", it)
                    }
                    check(preview.uploadId == upload.id && preview.inputKind == "clipped" && preview.viewKind == "overhead")
                    val originalFile = files.file("representative-frame.png")
                    val frame = if (originalFile.isFile) requireNotNull(ImageIO.read(originalFile))
                        else loadImage(workflow.mediaClient, requireNotNull(preview.imageUrl)).also {
                            check(ImageIO.write(it, "png", originalFile))
                        }
                    val suggested = courtPoints(preview.reference)
                    val recommendationValid = courtIssue(suggested) == null
                    drawOverlay(frame, suggested.coordinates(), files.file("calibration-overlay.png"))
                    files.log("PREVIEW ready frame=${preview.frame} declared=${preview.width}x${preview.height} " +
                        "image=${frame.width}x${frame.height} corners=${suggested.size} geometry_ok=$recommendationValid " +
                        "capture_check=${safeWord(preview.captureCheck)} warnings=${preview.warnings.size}")
                    step = "calibration confirmation"
                    val confirmed = waitForCalibration(files, preview)
                    drawOverlay(frame, confirmed, files.file("calibration-confirmed.png"))
                    files.log("CALIBRATION confirmed; source=${if (confirmed == preview.reference) "recommended" else "adjusted"}")
                    val request = AnalysisRequest(preview, options, confirmed)
                    files.save("confirmed-request.json", request)

                    step = "single submission"
                    val storage = RunSubmissionStorage(files)
                    val coordinator = SubmissionCoordinator(workflow, storage)
                    val initial = submitOnce(files, workflow, coordinator, storage, request)
                    check(handoff.accounts.none { it.taskId == initial.id })
                    step = "poll existing task"
                    val terminal = pollExisting(files, workflow, initial)
                    files.log("TERMINAL status=${safeWord(terminal.status)} report_ready=${terminal.reportReady} " +
                        "elapsed_seconds=${(System.currentTimeMillis() - files.file("submission-started").readText().toLong()) / 1000.0} " +
                        "reason_present=${!terminal.reason.isNullOrBlank()}")
                    if (terminal.status !in setOf("success", "partial") || !terminal.reportReady) {
                        files.log("No usable report; terminal task preserved")
                        verifyHistory(files, workflow, terminal.id, account.taskId)
                        error("Terminal task has no usable report")
                    }

                    step = "new report"
                    val api = retrofit(handoff.base, connection.api).create(RealReportApi::class.java)
                    val raw = files.read<RealReport>("report.json") ?: api.report(terminal.id).bodyOrThrow().also {
                        files.save("report.json", it)
                    }
                    val report = raw.model(handoff.base, terminal.id)
                    check(terminal.revision == null || terminal.revision == report.revision)
                    describeReport(files, raw, report, upload.durationMs)

                    step = "report media"
                    probeRange(files, workflow.mediaClient, "source", report.sourceUrl)
                    report.analysisVideoUrl?.let { probeRange(files, workflow.mediaClient, "analysis", it) }
                        ?: files.log("MEDIA analysis missing")
                    report.charts.firstNotNullOfOrNull { it.url }?.let { url ->
                        try {
                            val chart = loadImage(workflow.mediaClient, url)
                            files.log("MEDIA chart decoded width=${chart.width} height=${chart.height}")
                        } catch (problem: Exception) {
                            files.log("MEDIA chart incomplete: ${safeFailure(problem)}")
                        }
                    } ?: files.log("MEDIA no usable chart URL")

                    step = "report timeline"
                    val timeline = report.videoTimeline
                    val segment = timeline?.segments?.firstOrNull { timeline.mapTime(true, it.sourceStartMs).mapped }
                    if (segment != null && report.analysisVideoUrl != null) {
                        val source = segment.sourceStartMs + (segment.sourceEndMs - segment.sourceStartMs) / 2
                        val analysis = segment.analysisStartMs + (segment.analysisEndMs - segment.analysisStartMs) / 2
                        checkSeek(files, api, report, "source", source, timeline.mapTime(true, source))
                        checkSeek(files, api, report, "analysis", analysis, timeline.mapTime(false, analysis))
                    } else files.log("SEEK skipped: verified media segment unavailable")

                    step = "one coach question"
                    val side = report.availableSides().firstOrNull()
                    if (side != null) {
                        val answer = files.read<RealAnswer>("coach.json") ?: if (!files.file("coach-attempted").exists()) {
                            files.markOnce("coach-attempted")
                            try {
                                api.ask(report.id, QuestionBody(side, "怎么练？")).bodyOrThrow().also { files.save("coach.json", it) }
                            } catch (problem: Exception) {
                                files.log("COACH incomplete: ${safeFailure(problem)}")
                                null
                            }
                        } else null
                        answer?.let { describeAnswer(files, it, report, side) }
                    } else files.log("COACH skipped: no available side")

                    step = "history"
                    verifyHistory(files, workflow, report.id, account.taskId)
                    files.log("ACCEPTANCE completed")
                } finally {
                    session?.let {
                        try {
                            auth.logout(it.token)
                            files.log("B logout success")
                        } catch (problem: Exception) {
                            files.log("B logout incomplete: ${safeFailure(problem)}")
                            throw IllegalStateException("Logout incomplete")
                        }
                    }
                }
            }
        } catch (problem: Exception) {
            files.log("STOP step=$step failure=${safeFailure(problem)}")
            throw AssertionError("New task stopped at $step (${safeFailure(problem)}); private recovery preserved")
        }
    }

    private suspend fun waitForCalibration(files: UploadRunFiles, preview: CourtPreview): List<Double> {
        val confirmation = files.file("calibration-confirmation.txt")
        val deadline = System.currentTimeMillis() + 30 * 60_000L
        while (!confirmation.isFile) {
            check(System.currentTimeMillis() < deadline) { "Calibration confirmation timeout" }
            delay(1000)
        }
        val choice = confirmation.readText().trim()
        val values = if (choice == "recommended") preview.reference
            else choice.split(',').map { it.trim().toDouble() }
        val points = courtPoints(values)
        check(courtIssue(points) == null) { "Invalid confirmed calibration" }
        return points.coordinates()
    }

    private suspend fun submitOnce(files: UploadRunFiles, workflow: WorkflowRepository, coordinator: SubmissionCoordinator,
        storage: RunSubmissionStorage, request: AnalysisRequest): AnalysisTask {
        check(!files.file("submission-rejected").exists())
        val prior = storage.read()
        check(prior == null || prior.request == request)
        if (prior == null) files.markOnce("submission-started", System.currentTimeMillis().toString())
        val initial = if (prior == null) {
            try {
                coordinator.submit(request)
            } catch (failure: IOException) {
                if (storage.read() == null ||
                    (failure is ApiFailure && failure.status !in setOf(408, 429) && failure.status < 500)) throw failure
                files.markOnce("same-key-attempted")
                files.log("SUBMIT response uncertain; one same-key recovery")
                delay((failure as? ApiFailure)?.retryAfterSeconds?.coerceIn(1, 300)?.times(1000) ?: 3000L)
                requireNotNull(coordinator.resume())
            }
        } else if (prior.analysisId == null) {
            files.markOnce("same-key-attempted")
            requireNotNull(coordinator.resume())
        } else workflow.task(prior.analysisId)
        files.save("task.json", initial)
        files.log("SUBMIT task received; status=${safeWord(initial.status)}; one logical request persisted")
        val stored = requireNotNull(storage.read())
        check(stored.analysisId == initial.id)
        if (files.file("same-key-attempted").exists()) return initial
        files.markOnce("same-key-attempted")
        val duplicate = try {
            workflow.create(stored.key, stored.request)
        } catch (problem: Exception) {
            files.log("IDEMPOTENCY check incomplete: ${safeFailure(problem)}; continue existing task")
            return initial
        }
        check(duplicate.id == initial.id) { "Same-key task mismatch" }
        files.log("IDEMPOTENCY same key/body returned identical task")
        return duplicate
    }

    private suspend fun pollExisting(files: UploadRunFiles, workflow: WorkflowRepository, initial: AnalysisTask): AnalysisTask {
        var task = initial
        var previous: Triple<String, String?, Double?>? = null
        val start = System.nanoTime()
        var backoff = 3000L
        while (true) {
            files.save("task.json", task)
            val state = Triple(task.status, task.stage, task.progress)
            if (state != previous) {
                files.log("TASK status=${safeWord(task.status)} stage=${safeWord(task.stage)} progress=${task.progress} eta_s=${task.etaSeconds}")
                previous = state
            }
            if (!task.active) return task
            check(secondsSince(start) < 1800) { "Task polling timeout" }
            delay(backoff)
            try {
                task = workflow.task(initial.id)
                backoff = 3000
            } catch (problem: Exception) {
                if (!shouldPollAfterFailure(problem)) throw problem
                files.log("TASK polling delayed: ${safeFailure(problem)}")
                backoff = (problem as? ApiFailure)?.retryAfterSeconds?.coerceIn(1, 300)?.times(1000)
                    ?: (backoff * 2).coerceAtMost(30_000)
            }
        }
    }

    private suspend fun verifyHistory(files: UploadRunFiles, workflow: WorkflowRepository, newId: String, baselineId: String) {
        var cursor: String? = null
        var newFound = false
        var baselineFound = false
        do {
            val page = workflow.history(cursor)
            newFound = newFound || page.items.any { it.id == newId }
            baselineFound = baselineFound || page.items.any { it.id == baselineId }
            cursor = page.cursor
        } while (cursor != null && (!newFound || !baselineFound))
        files.log("HISTORY new_present=$newFound baseline_B_present=$baselineFound")
        check(newFound && baselineFound)
    }

    private fun describeReport(files: UploadRunFiles, raw: RealReport, report: ReplayReport, duration: Long) {
        val events = report.rallies.flatMap { report.timeline(it) }
        val windows = report.evidence.mapNotNull { resolveEvidence(it, report.rallies, duration) }
        files.log("REPORT scope=${safeWord(report.scope)} revision=${report.revision} calibration=${safeWord(report.calibration)} " +
            "players=${report.players.size} rallies=${report.rallies.size} duration_ms=${rallyStats(report.rallies).totalMs} " +
            "events=${events.size} confirmed=${events.count { it.shot.source == "confirmed" }}")
        report.players.forEach { player ->
            files.log("PLAYER side=${safeWord(player.side)} eligibility=${safeWord(player.eligibility)} distance_m=${player.distance} " +
                "avg_mps=${player.averageSpeed} max_mps=${player.maximumSpeed} coverage=${player.coverage}")
        }
        files.log("REPORT strokes_confirmed=${report.strokes.sumOf { it.confirmed }} strokes_pending=${report.strokes.sumOf { it.pending }} " +
            "phases=${report.rallies.sumOf { it.phases.orEmpty().size }} speeds=${report.rallies.sumOf { it.estimatedSpeeds.orEmpty().size }} " +
            "evidence=${report.evidence.size} resolved=${windows.size} cards=${report.cards.size} turns=${report.turnEvidence().size}")
        val initiative = report.initiative
        files.log("INITIATIVE pressure=${initiative?.pressure} kept=${initiative?.kept} even=${initiative?.even} lost=${initiative?.lost}")
        report.rallies.forEachIndexed { index, rally ->
            val quality = rally.quality
            files.log("QUALITY rally_index=${index + 1} score=${quality?.score} grade=${safeWord(quality?.grade)} " +
                "confidence=${safeWord(quality?.confidence)} calibration_ok=${quality?.calibrationOk} " +
                "near=${quality?.coverage?.get("near")} far=${quality?.coverage?.get("far")} shuttle=${quality?.coverage?.get("shuttle")} " +
                "reasons=${quality?.reasons?.size ?: 0}")
        }
        files.log("CHARTS count=${report.charts.size} metadata=${raw.chartMetadata?.size} usable_urls=${report.charts.count { it.url != null }} " +
            "rally_charts=${report.charts.count { it.rallyId != null }}")
        val timeline = report.videoTimeline
        files.log("TIMELINE status=${safeWord(timeline?.status)} segments=${timeline?.segments?.size} source_fps=${timeline?.sourceFps} " +
            "analysis_fps=${timeline?.analysisFps} source_media=true analysis_media=${report.analysisVideoUrl != null}")
        windows.forEachIndexed { index, window ->
            files.log("EVIDENCE window=${index + 1} positions_ms=${window.shots.map { it.positionMs }}")
        }
    }

    private fun describeAnswer(files: UploadRunFiles, raw: RealAnswer, report: ReplayReport, side: String) {
        val answer = raw.model(report)
        val matching = report.visibleFindings().count {
            it.side == side && it.drill.isNotBlank() && report.findingEvidence(it).any { clip -> clip in answer.evidence }
        }
        val model = when (answer.model) {
            null, "" -> "missing"
            "Qwen2.5-VL-3B-Instruct" -> "Qwen2.5-VL-3B-Instruct"
            else -> "present"
        }
        files.log("COACH engine=${safeWord(answer.engine)} model=$model mode=${safeWord(answer.mode)} fallback_reason=${safeWord(answer.fallbackReason)} " +
            "sample_size=${answer.sampleSize} revision=${answer.revision} evidence_ids=${raw.evidenceIds.size} " +
            "resolved=${answer.evidence.count { resolveEvidence(it, report.rallies) != null }} matching_drills=$matching")
    }

    private suspend fun checkSeek(files: UploadRunFiles, api: RealReportApi, report: ReplayReport, track: String,
        time: Long, expected: VideoSeek) {
        try {
            val result = api.seek(report.id, track, time).bodyOrThrow()
            val equal = result.mapped == expected.mapped && result.sourceMs == expected.sourceMs &&
                result.analysisMs == expected.analysisMs && result.rallyId == expected.rallyId
            files.log("SEEK track=$track mapped=${result.mapped} local_agreement=$equal")
        } catch (problem: Exception) { files.log("SEEK $track incomplete: ${safeFailure(problem)}") }
    }

    private fun probeRange(files: UploadRunFiles, client: OkHttpClient, kind: String, url: String) {
        try {
            client.newCall(Request.Builder().url(url).header("Range", "bytes=0-31").build()).execute().use { response ->
                val valid = response.code == 206 && response.header("Content-Range")?.matches(Regex("bytes 0-31/[0-9]+")) == true &&
                    response.body?.source()?.let { it.readByteArray(32).size == 32 && it.exhausted() } == true
                files.log("MEDIA $kind range_http=${response.code} length_and_range_ok=$valid")
            }
        } catch (problem: Exception) { files.log("MEDIA $kind incomplete: ${safeFailure(problem)}") }
    }

    private fun loadImage(client: OkHttpClient, url: String): BufferedImage =
        client.newCall(Request.Builder().url(url).build()).execute().use { response ->
            if (!response.isSuccessful) throw ApiFailure(response.code, null)
            requireNotNull(response.body?.byteStream()?.use(ImageIO::read))
        }

    private fun drawOverlay(image: BufferedImage, values: List<Double>, file: File) {
        val canvas = BufferedImage(image.width, image.height, BufferedImage.TYPE_INT_RGB)
        val graphics = canvas.createGraphics()
        try {
            graphics.drawImage(image, 0, 0, null)
            graphics.setRenderingHint(RenderingHints.KEY_ANTIALIASING, RenderingHints.VALUE_ANTIALIAS_ON)
            val points = courtPoints(values)
            val pixels = points.map { (it.x * image.width).toInt() to (it.y * image.height).toInt() }
            graphics.color = Color(255, 70, 220)
            graphics.stroke = BasicStroke(3f, BasicStroke.CAP_ROUND, BasicStroke.JOIN_ROUND, 10f, floatArrayOf(12f, 7f), 0f)
            if (pixels.size == 4) pixels.indices.forEach { i ->
                val (x, y) = pixels[i]
                val (nextX, nextY) = pixels[(i + 1) % 4]
                graphics.drawLine(x, y, nextX, nextY)
            }
            graphics.stroke = BasicStroke(2f)
            graphics.font = Font(Font.SANS_SERIF, Font.BOLD, 16)
            pixels.forEachIndexed { index, (x, y) ->
                graphics.color = Color(255, 70, 220)
                graphics.drawOval(x - 6, y - 6, 12, 12)
                graphics.color = Color.YELLOW
                graphics.drawString(listOf("1 TL", "2 TR", "3 BR", "4 BL")[index], x + 8, y - 8)
            }
        } finally { graphics.dispose() }
        check(ImageIO.write(canvas, "png", file))
    }
}

private class UploadRunFiles(private val directory: File) {
    init { check(directory.isDirectory || directory.mkdirs()) }
    fun file(name: String) = File(directory, name)
    fun markOnce(name: String, text: String = "true") {
        val marker = file(name)
        check(marker.createNewFile()) { "Attempt already recorded" }
        marker.writeText(text)
    }
    fun log(message: String) {
        file("progress.log").appendText("${Instant.now()} $message\n")
        println(message)
    }
    inline fun <reified T> read(name: String): T? = file(name).takeIf(File::isFile)?.let {
        requireNotNull(moshi.adapter(T::class.java).fromJson(it.readText()))
    }
    inline fun <reified T> save(name: String, value: T) {
        val target = file(name)
        val temporary = file("$name.tmp")
        temporary.writeText(moshi.adapter(T::class.java).toJson(value))
        Files.move(temporary.toPath(), target.toPath(), ATOMIC_MOVE, REPLACE_EXISTING)
    }
}

private class RunSubmissionStorage(private val files: UploadRunFiles) : SubmissionStorage {
    override suspend fun read(): TaskSubmission? =
        if (files.file("submission-rejected").exists()) null else files.read("submission.json")
    override suspend fun save(value: TaskSubmission) = files.save("submission.json", value)
    override suspend fun clear() = files.markOnce("submission-rejected")
}

private fun secondsSince(start: Long): Double = (System.nanoTime() - start) / 1_000_000_000.0

// Only known public wire values may be written to the progress log.
private fun safeWord(value: String?): String = when (value) {
    null -> "missing"
    "near", "far", "dual_side", "near_only", "far_only", "unavailable", "validated",
    "queued", "running", "success", "partial", "empty", "rejected", "failed",
    "court", "calibration", "court_calibration", "tracking", "rallies", "report", "render", "done",
    "detect", "pose", "shuttle", "preprocess", "analysis", "upload", "coach", "transcode",
    "main_view", "segments", "segment", "rally_segmentation", "player", "player_tracking", "shuttle_tracking",
    "demo_rendering", "shot_speed", "smoothing", "action_recognition",
    "eligible", "not_eligible", "experimental", "good", "review", "poor", "high", "medium", "low", "unknown",
    "verified", "rules", "llm", "no_evidence", "busy", "timeout", "model_unavailable", "invalid_output",
    "ok", "warning", "suspect", "passed" -> value
    else -> "other"
}
