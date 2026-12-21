package app.bba.replay.data

import app.bba.replay.player.ReplayWindow
import app.bba.replay.player.resolveEvidence
import app.bba.replay.player.sourceMs

internal fun ReplayReport.availableSides(): List<String> = when (scope) {
    "dual_side" -> listOf("near", "far")
    "near_only" -> listOf("near")
    "far_only" -> listOf("far")
    else -> emptyList()
}

internal fun sideLabel(side: String?): String = when (side) {
    "near" -> "近端"
    "far" -> "远端"
    else -> "端别待核"
}

internal fun scopeLabel(scope: String) = when (scope) {
    "dual_side" -> "双端观测"
    "near_only" -> "仅近端可用"
    "far_only" -> "仅远端可用"
    else -> "无可用球员观测"
}

internal fun sourceLabel(source: String) = when (source) {
    "confirmed" -> "已确认"
    "candidate" -> "候选"
    else -> "待核"
}

internal fun eligibilityLabel(eligibility: String?) = when (eligibility) {
    "eligible" -> "可用"
    "not_eligible" -> "不可分析"
    "experimental" -> "实验估计"
    else -> "数据资格未知"
}

internal fun Rally.endMs(): Long? =
    if (startMs >= 0 && durationMs > 0 && startMs <= Long.MAX_VALUE - durationMs) startMs + durationMs else null

internal data class RallyStats(val count: Int, val totalMs: Long?, val averageMs: Long?, val longestMs: Long?)

internal fun rallyStats(rallies: List<Rally>): RallyStats {
    val valid = rallies.filter { it.endMs() != null }.map(Rally::durationMs)
    val total = if (valid.size == rallies.size || valid.isNotEmpty()) {
        valid.fold(0L) { sum, time ->
            if (time > Long.MAX_VALUE - sum) return RallyStats(valid.size, null, null, valid.maxOrNull())
            sum + time
        }
    } else null
    return RallyStats(valid.size, total, if (valid.isEmpty()) null else total?.div(valid.size), valid.maxOrNull())
}

internal fun ReplayReport.eventsFor(rally: Rally): List<Shot> =
    rally.events ?: evidence.asSequence().filter { it.rallyId == rally.id }.flatMap { it.events.asSequence() }
        .distinctBy { it.frame ?: it.offsetMs }.sortedBy(Shot::offsetMs).toList()

internal data class TimedEvent(val rallyId: String, val shot: Shot, val ms: Long)

internal fun ReplayReport.timeline(rally: Rally): List<TimedEvent> =
    eventsFor(rally).filter { scope == "dual_side" || it.side in availableSides() }.mapNotNull { event ->
        sourceMs(rally.startMs, event.offsetMs, rally.durationMs)?.let { TimedEvent(rally.id, event, it) }
    }.sortedBy(TimedEvent::ms)

internal fun playingRally(rallies: List<Rally>, position: Long): Rally? =
    rallies.lastOrNull { rally -> rally.endMs()?.let { position >= rally.startMs && position < it } == true }

internal fun currentEvent(events: List<TimedEvent>, rallyId: String?, position: Long) =
    events.lastOrNull { it.rallyId == rallyId && it.ms <= position }

internal enum class TurnOutcome(val label: String) {
    KEPT("仍主动"), EVEN("回均势"), LOST("转受压"),
}

internal fun initiativeFractions(value: Initiative): Map<TurnOutcome, Double>? {
    val pressure = value.pressure?.takeIf { it > 0 } ?: return null
    if (value.eligibility !in setOf("eligible", "experimental")) return null
    val counts = listOf(value.kept, value.even, value.lost).map { it?.takeIf { n -> n >= 0 } ?: return null }
    if (counts.sumOf(Int::toLong) != pressure.toLong()) return null
    return TurnOutcome.entries.zip(counts.map { it.toDouble() / pressure }).toMap()
}

private val active = setOf("主动", "半主动")
private val pressured = setOf("被动", "半被动")

internal data class TurnEvidence(val side: String, val opener: String?, val outcome: TurnOutcome, val replay: ReplayWindow)

internal fun ReplayReport.turnEvidence(): List<TurnEvidence> {
    if (scope != "dual_side") return emptyList()
    return evidence.mapNotNull { entry ->
        if (entry.events.size != 3 || entry.eligibility !in setOf("eligible", "experimental")) return@mapNotNull null
        val (first, reply, third) = entry.events
        val side = first.side?.takeIf { it in availableSides() } ?: return@mapNotNull null
        if (third.side != side || reply.side !in availableSides() || reply.side == side ||
            first.level !in active || reply.level !in pressured ||
            reply.stroke == "发球" || third.stroke == "发球"
        ) return@mapNotNull null
        val outcome = when (third.level) {
            in active -> TurnOutcome.KEPT
            in pressured -> TurnOutcome.LOST
            "均势" -> TurnOutcome.EVEN
            else -> return@mapNotNull null
        }
        val rally = rallies.firstOrNull { it.id == entry.rallyId } ?: return@mapNotNull null
        val observed = rally.events?.sortedBy(Shot::offsetMs)
        // The report pools turn windows and coaching clips. Check adjacency where full events are supplied.
        if (observed != null) {
            val index = observed.indexOfFirst { it.frame == first.frame && it.offsetMs == first.offsetMs }
            if (index < 0 || index + 2 >= observed.size) return@mapNotNull null
            val expected = entry.events.map { it.frame to it.offsetMs }
            if (observed.subList(index, index + 3).map { it.frame to it.offsetMs } != expected) return@mapNotNull null
        }
        val replay = resolveEvidence(entry, rallies) ?: return@mapNotNull null
        TurnEvidence(side, first.stroke, outcome, replay)
    }.distinctBy { it.replay.id }
}

internal fun metricText(value: Double?, unit: String): String =
    value?.takeIf(Double::isFinite)?.let { "${decimal(it)} $unit" } ?: "缺失"

internal fun decimal(value: Double): String =
    String.format(java.util.Locale.ROOT, "%.1f", value).removeSuffix(".0")

internal fun percentage(fraction: Double): String = "${decimal(fraction * 100)}%"

internal fun ReplayReport.canShowEvidence(entry: Evidence): Boolean =
    scope == "dual_side" || (availableSides().isNotEmpty() && entry.events.all { it.side in availableSides() })

internal fun ReplayReport.visibleCharts(): List<ReportChart> =
    if (scope == "dual_side") charts else charts.filter {
        it.side in availableSides() || (it.scope != null &&
            it.side in setOf("both", "none", "unknown"))
    }

internal fun ReplayReport.hasUnassignedCharts(): Boolean =
    availableSides().size == 1 && charts.any { it.scope == null && it.side !in listOf("near", "far") }

internal data class VisibleChartGroups(val overview: List<ReportChart>, val byRally: Map<String, List<ReportChart>>) {
    val total get() = overview.size + byRally.values.sumOf { it.size }
    val rallyTotal get() = byRally.values.sumOf { it.size }
}

internal fun ReplayReport.chartGroups(): VisibleChartGroups {
    val validIds = rallies.groupBy(Rally::id).filterValues { it.size == 1 && it.single().endMs() != null }.keys
    val visible = visibleCharts().distinctBy(ReportChart::name)
    val (rally, overview) = visible.partition { it.rallyId in validIds }
    return VisibleChartGroups(overview.map {
        if (it.rallyId != null || it.scope == "rally") it.copy(rallyId = null, scope = "rally") else it
    }, rally.groupBy { requireNotNull(it.rallyId) })
}

internal fun rallyDisplayLabel(index: Int, id: String) = "第 ${index + 1} 回合 · 编号 $id"

internal fun ReplayReport.usesSingleSideSummary(): Boolean = !localDemo && availableSides().size == 1

internal fun ReplayReport.singleSideSummary(side: String): List<String> {
    if (side !in availableSides() || availableSides().size != 1) return emptyList()
    val player = players.singleOrNull { it.side == side && it.eligibility != "not_eligible" }
    val counts = strokes.filter { it.side == side }
    val result = mutableListOf<String>()
    if (player != null) {
        fun addMetric(label: String, value: Double?, unit: String) {
            val valid = value?.takeIf { it.isFinite() && it >= 0 }
            if (valid != null) result.add("$label ${metricText(valid, unit)} · ${eligibilityLabel(player.eligibility)}")
        }
        addMetric("移动距离", player.distance, "m")
        addMetric("平均速度", player.averageSpeed, "m/s")
        addMetric("最高速度", player.maximumSpeed, "m/s")
        player.coverage?.takeIf { it.isFinite() && it in 0.0..1.0 }?.let {
            result.add("追踪覆盖率 ${percentage(it)} · ${eligibilityLabel(player.eligibility)}")
        }
    }
    if (counts.isNotEmpty() && counts.all { it.confirmed >= 0 && it.pending >= 0 }) {
        result.add("球种统计 · 已确认 ${counts.sumOf { it.confirmed.toLong() }} 次 · 候选与待核 ${counts.sumOf { it.pending.toLong() }} 次")
    }
    return result
}

internal fun ReplayReport.canReviewOpposition(): Boolean =
    scope == "dual_side" && (turnEvidence().isNotEmpty() ||
        (listOfNotNull(initiative) + initiativeBySide.values).any {
            it.eligibility in setOf("eligible", "experimental") &&
                (it.pressure == 0 || initiativeFractions(it) != null)
        })

internal fun ReplayReport.findingEvidence(card: CoachCard): List<Evidence> {
    if (card.eligibility == "not_eligible" || (card.side != null && card.side !in availableSides())) return emptyList()
    return card.evidenceIds.distinct().mapNotNull { id ->
        evidence.singleOrNull { it.id == id }?.takeIf { clip ->
            canShowEvidence(clip) && clip.eligibility in setOf("eligible", "experimental") && clip.events.isNotEmpty() &&
                (card.side == null || clip.events.first().side == card.side) &&
                resolveEvidence(clip, rallies) != null
        }
    }
}

internal fun ReplayReport.visibleFindings(): List<CoachCard> = cards.filter { card ->
    card.eligibility != "not_eligible" && (card.side == null || card.side in availableSides()) &&
        (canReviewOpposition() || findingEvidence(card).any { clip ->
            opponentReply(clip) != null ||
            clip.events.all { it.side == card.side && it.level == null && it.pressure == null }
        })
}

internal fun ReplayReport.hasOppositionData(): Boolean = canReviewOpposition() || evidence.any { opponentReply(it) != null }

internal fun ReplayReport.opponentReply(clip: Evidence): Shot? {
    if (scope != "dual_side" || clip.eligibility !in setOf("eligible", "experimental") ||
        clip.events.size < 2 || resolveEvidence(clip, rallies) == null) return null
    val first = clip.events[0]
    val second = clip.events[1]
    if (first.side !in availableSides() || second.side !in availableSides() || first.side == second.side ||
        second.stroke.isNullOrBlank() || second.source !in setOf("confirmed", "candidate")) return null
    val observed = rallies.singleOrNull { it.id == clip.rallyId }?.events?.sortedBy(Shot::offsetMs)
    if (observed != null) {
        val index = observed.indexOfFirst { it.frame == first.frame && it.offsetMs == first.offsetMs && it.side == first.side }
        val reply = observed.getOrNull(index + 1)
        if (index < 0 || reply == null || reply.frame != second.frame || reply.offsetMs != second.offsetMs ||
            reply.side != second.side || reply.stroke != second.stroke) return null
    } else {
        // A supplied three-shot window explicitly identifies the alternating sequence.
        if (clip.events.size != 3 || clip.events[2].side != first.side) return null
    }
    return second
}
