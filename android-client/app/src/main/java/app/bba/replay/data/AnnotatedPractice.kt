package app.bba.replay.data

import com.squareup.moshi.Json
import okhttp3.HttpUrl
import okhttp3.OkHttpClient
import retrofit2.Response
import retrofit2.http.*

internal enum class PracticeSlot { A, B }
internal enum class AnnotatedChoice { A, B, UNSURE }
internal data class AnnotatedPreview(
    val slot: PracticeSlot,
    @param:Json(name = "preview_url") val url: String,
    @param:Json(name = "first_two_ms") val firstTwoMs: List<Long>,
)
internal data class AnnotatedReveal(
    val slot: PracticeSlot,
    @param:Json(name = "replay_url") val url: String,
    @param:Json(name = "match_id") val matchId: String = "",
    @param:Json(name = "source_id") val sourceId: String = "",
    @param:Json(name = "rally_id") val rallyId: String = "",
    @param:Json(name = "source_frames") val sourceFrames: List<Long?> = emptyList(),
    @param:Json(name = "clip_ms") val clipMs: List<Long?> = emptyList(),
    val levels: List<String?> = emptyList(),
    val strokes: List<String?> = emptyList(),
)
internal data class AnnotatedResult(
    val choice: AnnotatedChoice, val answer: PracticeSlot, val correct: Boolean?, val clips: List<AnnotatedReveal>,
)
internal data class AnnotatedQuestion(
    val id: String,
    @param:Json(name = "player_id") val playerId: String,
    @param:Json(name = "opponent_id") val opponentId: String,
    val side: String,
    val clips: List<AnnotatedPreview>,
    val result: AnnotatedResult? = null,
)
internal data class AnnotatedScorecard(
    @param:Json(name = "bank_id") val bankId: String,
    val method: String,
    val players: Map<String, String>,
    val questions: List<AnnotatedQuestion>,
    val correct: Int, val counted: Int, val skipped: Int,
) {
    val accuracy get() = if (counted > 0) correct.toDouble() / counted else null
}

internal data class MatchSource(
    @param:Json(name = "match_id") val matchId: String,
    @param:Json(name = "source_id") val sourceId: String,
    val day: String, val event: String,
)
internal data class BaselineRecord(
    val id: String, val kind: String, val k: String, val day: String, val player: String,
    @param:Json(name = "player_id") val playerId: String,
    @param:Json(name = "match_id") val matchId: String,
    val scene: String, val total: Int, val success: Int,
) {
    val ratio get() = if (total > 0 && success in 0..total) success.toDouble() / total else null
}
internal data class MatchBaselines(
    @param:Json(name = "bank_id") val bankId: String,
    val dataset: String, val revision: String, val players: Map<String, String>,
    val sources: List<MatchSource>, val records: List<BaselineRecord>,
) {
    fun forPlayer(id: String) = records.baselineByMatch(id)
    fun source(matchId: String) = sources.singleOrNull { it.matchId == matchId }
}

internal fun List<BaselineRecord>.baselineByMatch(id: String) = filter { it.playerId == id && it.kind == "match" &&
    it.k in setOf("keep", "create", "escape") && it.total >= 0 && it.success in 0..it.total }.groupBy { it.matchId }

internal data class ReportIdentity(
    @param:Json(name = "analysis_id") val analysisId: String,
    val revision: Int,
    @param:Json(name = "identity_confirmed") val confirmed: Boolean = false,
    @param:Json(name = "scoring_allowed") val scoringAllowed: Boolean = false,
    val players: Map<String, String> = emptyMap(),
    val rallies: List<RallyIdentity> = emptyList(),
    val changes: List<IdentityChange> = emptyList(),
    @param:Json(name = "unresolved_rallies") val unresolved: List<String> = emptyList(),
    @param:Json(name = "match_id") val matchId: String? = null,
    @param:Json(name = "source_id") val sourceId: String? = null,
    val fps: Double? = null,
    val method: String = "unavailable",
    @param:Json(name = "profile_version") val profileVersion: Int = 0,
    @param:Json(name = "match_confirmed") val matchConfirmed: Boolean = false,
) {
    fun matches(report: ReplayReport) = report.scope == "dual_side" && analysisId == report.id &&
        revision == report.revision && confirmed
    fun names(report: ReplayReport, rallyId: String): Pair<String, String>? {
        if (!matches(report) || rallyId in unresolved || report.rallies.none { it.id == rallyId }) return null
        val row = rallies.singleOrNull { it.rallyId == rallyId } ?: return null
        if (row.near == row.far) return null
        val near = row.near?.let(players::get)?.takeIf(String::isNotBlank) ?: return null
        val far = row.far?.let(players::get)?.takeIf(String::isNotBlank) ?: return null
        return near to far
    }
    fun observedChanges(report: ReplayReport): List<IdentityChange> =
        if (!matches(report)) emptyList() else changes.filter {
            it.beforeEndFrame >= 0 && it.afterStartFrame >= it.beforeEndFrame &&
                it.nearBefore != it.nearAfter && !players[it.nearBefore].isNullOrBlank() &&
                !players[it.nearAfter].isNullOrBlank()
        }
}
internal data class RallyIdentity(
    @param:Json(name = "rally_id") val rallyId: String,
    val near: String? = null, val far: String? = null,
    @param:Json(name = "raw_start_frame") val startFrame: Long? = null,
    @param:Json(name = "raw_end_frame") val endFrame: Long? = null,
)
internal data class IdentityChange(
    @param:Json(name = "before_end_frame") val beforeEndFrame: Long,
    @param:Json(name = "after_start_frame") val afterStartFrame: Long,
    @param:Json(name = "near_before") val nearBefore: String,
    @param:Json(name = "near_after") val nearAfter: String,
)

internal fun practiceMediaUrl(base: HttpUrl, value: String, question: String, slot: PracticeSlot, reveal: Boolean): String {
    if (question.isBlank() || question.any { it == '/' || it == '\\' || it == '%' } || question in setOf(".", ".."))
        throw ProtocolFailure()
    val expected = base.newBuilder().addPathSegment("practice").addPathSegment(question)
        .addPathSegment("clips").addPathSegment(slot.name).addPathSegment(if (reveal) "replay" else "preview").build()
    val resolved = base.resolve(value) ?: throw ProtocolFailure()
    if (!sameOrigin(base, resolved) || resolved.encodedPath != expected.encodedPath ||
        resolved.query != null || resolved.fragment != null) throw ProtocolFailure()
    return resolved.toString()
}

internal data class AnnotatedVote(val choice: AnnotatedChoice)
internal interface AnnotatedPracticeApi {
    @GET("practice") suspend fun scorecard(): Response<AnnotatedScorecard>
    @POST("practice/{qid}/answer") suspend fun answer(@Path("qid") id: String, @Body vote: AnnotatedVote): Response<AnnotatedScorecard>
    @GET("practice/baselines") suspend fun baselines(): Response<MatchBaselines>
    @GET("analyses/{id}/identity") suspend fun identity(@Path("id") id: String): Response<ReportIdentity>
}

internal interface AnnotatedPracticeRepository {
    val mediaClient: OkHttpClient
    suspend fun scorecard(): AnnotatedScorecard
    suspend fun answer(id: String, choice: AnnotatedChoice): AnnotatedScorecard
    suspend fun baselines(): MatchBaselines
    suspend fun identity(id: String): ReportIdentity
}

internal class RealAnnotatedPracticeRepository(
    private val base: HttpUrl, client: OkHttpClient, override val mediaClient: OkHttpClient,
) : AnnotatedPracticeRepository {
    private val api = retrofit(base, client.newBuilder().retryOnConnectionFailure(false).build())
        .create(AnnotatedPracticeApi::class.java)
    override suspend fun scorecard() = api.scorecard().bodyOrThrow().validated(base)
    override suspend fun answer(id: String, choice: AnnotatedChoice) = api.answer(id, AnnotatedVote(choice)).bodyOrThrow().validated(base)
    override suspend fun baselines() = api.baselines().bodyOrThrow()
    override suspend fun identity(id: String) = api.identity(id).bodyOrThrow()
}

internal fun AnnotatedScorecard.validated(base: HttpUrl): AnnotatedScorecard {
    if (method != "annotated_three_shot_v1" || bankId.isBlank() || correct !in 0..counted ||
        skipped < 0 || questions.map { it.id }.distinct().size != questions.size) throw ProtocolFailure()
    fun slots(values: List<PracticeSlot>) = values.size == 2 && values.toSet() == PracticeSlot.entries.toSet()
    return copy(questions = questions.map { q ->
        if (!slots(q.clips.map { it.slot }) || q.side !in setOf("near", "far") ||
            q.playerId !in players || q.opponentId !in players || q.playerId == q.opponentId) throw ProtocolFailure()
        q.copy(clips = q.clips.map {
            it.copy(url = practiceMediaUrl(base, it.url, q.id, it.slot, false))
        }, result = q.result?.let { result ->
            if (!slots(result.clips.map { it.slot })) throw ProtocolFailure()
            result.copy(clips = result.clips.map {
                it.copy(url = practiceMediaUrl(base, it.url, q.id, it.slot, true))
            })
        })
    })
}
