package app.bba.replay.data

import app.bba.replay.player.ReplayWindow
import app.bba.replay.player.resolveEvidence

internal enum class ShotBand(val label: String) {
    ACTIVE("主动"), EVEN("均势"), PRESSURED("受压");

    companion object {
        fun from(level: String?) = when (level) {
            "主动", "半主动" -> ACTIVE
            "均势" -> EVEN
            "被动", "半被动" -> PRESSURED
            else -> null
        }
    }
}

internal data class PracticeClip(val rallyId: String, val eligibility: String, val replay: ReplayWindow) {
    val side get() = requireNotNull(replay.shots.first().shot.side)
    val thirdBand get() = requireNotNull(ShotBand.from(replay.shots[2].shot.level))
    val observation get() = replay.copy(shots = replay.shots.take(2))
}

// Only explicit server evidence with a matching consecutive raw event sequence is usable.
// The current API does not report continuity for arbitrary adjacent raw events.
internal fun ReplayReport.practiceClips(): List<PracticeClip> {
    if (scope != "dual_side" || sourceUrl.isBlank()) return emptyList()
    return evidence.mapNotNull { clip ->
        if (clip.events.size != 3 || clip.eligibility !in setOf("eligible", "experimental")) return@mapNotNull null
        val (a, b, c) = clip.events
        if (a.side !in availableSides() || b.side !in availableSides() || a.side == b.side || a.side != c.side ||
            b.stroke == "发球" || c.stroke == "发球" || clip.events.any {
                it.frame == null || it.frame < 0 || it.source !in setOf("confirmed", "candidate")
            } || ShotBand.from(c.level) == null ||
            !clip.events.zipWithNext().all { (first, next) -> first.frame!! < next.frame!! }) return@mapNotNull null
        val rally = rallies.singleOrNull { it.id == clip.rallyId } ?: return@mapNotNull null
        if (rally.quality?.grade in setOf("poor", "unavailable") || rally.quality?.calibrationOk == false) return@mapNotNull null
        val raw = rally.events?.sortedBy { it.offsetMs } ?: return@mapNotNull null
        // Evidence levels can incorporate the previous shot's reviewed pressure. Match the event
        // identity and provenance, rather than replacing the evidence level with the raw level.
        fun key(shot: Shot) = listOf(shot.frame, shot.offsetMs, shot.side, shot.stroke, shot.source)
        val index = raw.indexOfFirst { key(it) == key(a) }
        if (index < 0 || raw.drop(index).take(3).map(::key) != clip.events.map(::key) ||
            raw.count { it.frame in clip.events.map(Shot::frame) } != 3) return@mapNotNull null
        val replay = resolveEvidence(clip, rallies) ?: return@mapNotNull null
        PracticeClip(rally.id, clip.eligibility, replay)
    }.distinctBy { it.rallyId to it.replay.shots.map { shot -> shot.shot.frame } }
        .sortedWith(compareBy({ it.replay.preRollMs }, { it.replay.id }))
}

internal enum class PredictionChoice(val label: String) {
    A("A 更主动"), B("B 更主动"), ACTIVE("主动"), EVEN("均势"), PRESSURED("受压"), UNSURE("待核")
}

internal enum class PracticeKind { TEACHING, OBSERVATION, STRICT }

internal data class PracticeQuestion(
    val clips: List<PracticeClip>, val kind: PracticeKind, val scoreEligible: Boolean = false,
) {
    val choices: List<PredictionChoice> get() = if (clips.size == 2)
        listOf(PredictionChoice.A, PredictionChoice.B, PredictionChoice.UNSURE)
    else listOf(PredictionChoice.ACTIVE, PredictionChoice.EVEN, PredictionChoice.PRESSURED, PredictionChoice.UNSURE)

    val answer: PredictionChoice get() = if (clips.size == 2) {
        if (clips[0].thirdBand == ShotBand.ACTIVE) PredictionChoice.A else PredictionChoice.B
    } else when (clips.single().thirdBand) {
        ShotBand.ACTIVE -> PredictionChoice.ACTIVE
        ShotBand.EVEN -> PredictionChoice.EVEN
        ShotBand.PRESSURED -> PredictionChoice.PRESSURED
    }
}

// Reserved for a contract with verified player/opponent/end and independent source mapping.
// No mobile report currently supplies this mapping, even if identity_confirmed is true.
internal data class VerifiedPracticeIdentity(val player: String, val opponent: String, val sourceId: String)
internal data class PairCandidate(
    val clip: PracticeClip, val identity: VerifiedPracticeIdentity?,
    val modelVerified: Boolean = false, val riskFree: Boolean = false, val manuallyReviewed: Boolean = true,
) {
    fun shotKeys(): Set<Pair<String, Long>> = identity?.let { mapping ->
        clip.replay.shots.map { mapping.sourceId to it.positionMs }.toSet()
    }.orEmpty()
}

internal fun strictPracticePair(a: PairCandidate, b: PairCandidate, used: Set<Pair<String, Long>>,
    reverse: Boolean): PracticeQuestion? {
    val left = a.identity ?: return null
    val right = b.identity ?: return null
    if (listOf(left.player, left.opponent, left.sourceId, right.sourceId).any(String::isBlank) ||
        left.player == left.opponent || left.player != right.player || left.opponent != right.opponent ||
        left.sourceId == right.sourceId || a.clip.side != b.clip.side) return null
    val first = a.clip.replay.shots
    val second = b.clip.replay.shots
    if ((first + second).any { ShotBand.from(it.shot.level) == null } ||
        ShotBand.from(first[0].shot.level) != ShotBand.from(second[0].shot.level) ||
        setOf(a.clip.thirdBand, b.clip.thirdBand) != setOf(ShotBand.ACTIVE, ShotBand.PRESSURED) ||
        (a.shotKeys() + b.shotKeys()).any { it in used }) return null
    val intervals = first.zipWithNext { x, y -> y.positionMs - x.positionMs }
    val other = second.zipWithNext { x, y -> y.positionMs - x.positionMs }
    if (intervals.zip(other).any { (x, y) -> x <= 0 || y <= 0 || kotlin.math.abs(x - y) > 200 }) return null
    fun known(stroke: String?) = stroke?.takeUnless { it.isBlank() || it in setOf("无法判定", "待核", "未知") }
    if (first.take(2).zip(second.take(2)).any { (x, y) ->
            val sx = known(x.shot.stroke)
            val sy = known(y.shot.stroke)
            sx != null && sy != null && sx != sy
        }) return null
    val clips = listOf(a.clip, b.clip).let { if (reverse) it.reversed() else it }
    val score = listOf(a, b).all { candidate ->
        candidate.modelVerified && candidate.riskFree && !candidate.manuallyReviewed &&
            candidate.clip.replay.shots.all { it.shot.source != "confirmed" && it.shot.pressure in setOf(null, "", "未标注") }
    }
    return PracticeQuestion(clips, PracticeKind.STRICT, score)
}

internal data class PracticeReportKey(val id: String, val revision: Int, val scope: String) {
    constructor(report: ReplayReport) : this(report.id, report.revision, report.scope)
}

internal data class PracticeProgress(
    val reportKey: PracticeReportKey,
    val seen: Map<Int, Set<Int>> = emptyMap(),
    val choices: Map<Int, PredictionChoice> = emptyMap(),
    val index: Int = 0,
) {
    fun forReport(key: PracticeReportKey) = if (reportKey == key) this else PracticeProgress(key)
    fun watched(clipIndex: Int) = copy(seen = seen + (index to (seen[index].orEmpty() + clipIndex)))
    fun choose(question: PracticeQuestion, choice: PredictionChoice): PracticeProgress =
        if (index in choices || choice !in question.choices ||
            !question.clips.indices.all { it in seen[index].orEmpty() }) this
        else copy(choices = choices + (index to choice))

    fun score(questions: List<PracticeQuestion>): Pair<Int, Int>? {
        val counted = choices.mapNotNull { (index, choice) ->
            val question = questions.getOrNull(index) ?: return@mapNotNull null
            if (question.kind != PracticeKind.STRICT || !question.scoreEligible || choice == PredictionChoice.UNSURE)
                null else choice == question.answer
        }
        return if (counted.isEmpty()) null else counted.count { it } to counted.size
    }
}

internal fun ReplayReport.observationQuestions() = practiceClips().map {
    PracticeQuestion(listOf(it), PracticeKind.OBSERVATION)
}
