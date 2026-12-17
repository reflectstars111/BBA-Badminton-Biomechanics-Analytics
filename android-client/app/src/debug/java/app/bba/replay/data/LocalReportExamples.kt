package app.bba.replay.data

import okhttp3.HttpUrl
import kotlin.math.roundToLong

internal const val DUAL_EXAMPLE = "demo_report_dual"
internal const val NEAR_EXAMPLE = "demo_report_near"

internal class LocalReportExamples(
    private val remote: ReportRepository,
    private val base: HttpUrl,
) : ReportRepository {
    override val mediaClient get() = remote.mediaClient

    override suspend fun report(id: String): ReplayReport = when (id) {
        DUAL_EXAMPLE -> sampleReport(base, single = false)
        NEAR_EXAMPLE -> sampleReport(base, single = true)
        else -> remote.report(id)
    }

    override suspend fun ask(report: ReplayReport, side: String, query: String): CoachAnswer {
        if (report.id != DUAL_EXAMPLE && report.id != NEAR_EXAMPLE) return remote.ask(report, side, query)
        val clips = report.evidence.filter { it.events.firstOrNull()?.side == side }
        val sample = when {
            query == "吊球后为什么转为被动？" -> clips.filter { it.id == "demo-lost" }
            "对手策略" in query -> clips.map { it.copy(events = it.events.take(2)) }
            "优缺点" in query -> clips.map { it.copy(events = it.events.take(1)) }
            listOf("怎么练", "如何改进", "打法倾向", "攻防转折").any { it in query } -> clips
            else -> emptyList()
        }
        val text = when {
            sample.isEmpty() -> "本地演示中没有匹配的样例回答。"
            query == "吊球后为什么转为被动？" -> "这组模拟标注中，起手端第三拍处于受压。可回看对端回应，并与仍主动的模拟片段对照。"
            else -> "本地演示提供 ${sample.size} 组构造片段。训练页可查看对应的模拟练习建议。"
        }
        return CoachAnswer(text, sample.size, sample, "mock", report.revision)
    }
}

internal fun sampleReport(base: HttpUrl, single: Boolean): ReplayReport {
    val rallies = listOf(
        exampleRally("r1", 600, 2650, "near", listOf("吊球", "网前小球", "挑球"), "被动"),
        exampleRally("r2", 3800, 2700, "near", listOf("吊球", "挑球", "杀球"), "半主动"),
        exampleRally("r3", 7300, 3000, "far", listOf("杀球", "挡小球", "平抽"), "均势"),
        exampleRally("r4", 11100, 2700, "near", listOf("高远球", "吊球", null), null),
    ).map { rally ->
        if (!single) rally else rally.copy(
            events = rally.events.orEmpty().filter { it.side == "near" }.map { it.copy(level = null, pressure = null) },
            phases = rally.phases.orEmpty().filter { it.side == "near" },
            estimatedSpeeds = emptyList(),
        )
    }
    val evidence = if (single) emptyList() else listOf("demo-lost", "demo-kept", "demo-even", "demo-pending")
        .zip(rallies) { id, rally -> Evidence(id, rally.id, "experimental", rally.events.orEmpty()) }
    val counts = rallies.flatMap { it.events.orEmpty() }.groupBy { it.side to it.stroke }.map { (key, events) ->
        StrokeCount(key.first, key.second, events.count { it.source == "confirmed" },
            events.count { it.source != "confirmed" })
    }
    val cards = if (single) emptyList() else listOf(
        CoachCard("近端吊球后的第三拍", "两组构造片段展示了转受压和仍主动的不同处境。",
            "模拟练习 · 吊球后随机接放网或挑深，观察回位节奏。", listOf("demo-lost", "demo-kept"),
            "near", 2, "experimental", listOf("吊球后衔接")),
        CoachCard("远端杀球后的衔接", "演示片段的第三拍处境为均势。",
            "模拟练习 · 杀球后判断挡网方向，练习不同方向的启动。", listOf("demo-even"),
            "far", 1, "experimental", listOf("杀球后回位")),
    )
    val charts = if (single) emptyList() else listOf(
        ReportChart("near_heatmap · 模拟", null, "report-demo/heatmap.png"),
        ReportChart("trajectory · 模拟", null, "report-demo/trajectory.png"),
    )
    return ReplayReport(
        if (single) NEAR_EXAMPLE else DUAL_EXAMPLE, 1, if (single) "near_only" else "dual_side",
        mediaUrl(base, "/api/v1/media/demo.mp4"),
        listOf(
            PlayerMetric("near", 14.8, 1.27, "eligible", null, 3.6, .88),
            if (single) PlayerMetric("far", null, null, "not_eligible", "构造样例中缺少远端观测")
            else PlayerMetric("far", 12.1, 1.11, "eligible", null, null, .81),
        ),
        rallies, evidence, cards, identityConfirmed = false, calibration = "validated", charts = charts,
        strokes = counts, initiative = if (single) Initiative("not_eligible", "单端观测", null, null, null, null, null)
            else Initiative("experimental", null, 3, 1, 1, 1, 1),
        initiativeBySide = if (single) emptyMap() else mapOf(
            "near" to Initiative("experimental", null, 2, 1, 0, 1, 1),
            "far" to Initiative("experimental", null, 1, 0, 1, 0, 0),
        ),
        shuttleAvgPxS = if (single) null else 241.7,
        title = if (single) "本地样例 · 仅近端" else "本地样例 · 双端单打",
        demoNotice = "构造统计及教学时间点 · 播放仓库演示素材",
    )
}

private fun exampleRally(id: String, start: Long, duration: Long, side: String, labels: List<String?>, third: String?): Rally {
    val other = if (side == "near") "far" else "near"
    val first = startFrame(start)
    val events = listOf(400L, 1000L, 1800L).zip(labels).mapIndexed { index, (offset, label) ->
        Shot(offset, if (index == 1) other else side, label,
            if (label == null) "unknown" else if (index == 0) "confirmed" else "candidate",
            listOf("主动", "半被动", third)[index], startFrame(offset),
            if (index == 0) (if (side == "near") "近端主动" else "远端主动") else "未标注",
            if (index == 0) mapOf("candidate_left_elbow_angle_deg" to 124.0) else emptyMap(),
        )
    }
    return Rally(id, start, duration, first, startFrame(start + duration), 30.0, events,
        listOf(MotionPhase("preparation", side, 3, 10), MotionPhase("follow_through", side, 13, 19)),
        if (id == "r3") listOf(EstimatedSpeed(events.first().frame, side, 183.0, "experimental")) else emptyList())
}

private fun startFrame(ms: Long) = (ms * 30 / 1000.0).roundToLong()
