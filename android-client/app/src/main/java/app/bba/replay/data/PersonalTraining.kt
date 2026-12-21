package app.bba.replay.data

import com.squareup.moshi.Json
import okhttp3.HttpUrl
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.RequestBody
import okhttp3.RequestBody.Companion.toRequestBody
import okio.BufferedSink
import retrofit2.Response
import retrofit2.http.*

internal data class PersonalTrainingScope(val main: String, val against: String? = null) {
    init { require(main.isNotBlank() && (against == null || (against.isNotBlank() && against != main))) }
    val slots get() = if (against == null) setOf(PracticeSlot.A) else PracticeSlot.entries.toSet()
    val choices get() = if (against == null)
        listOf(PersonalChoice.ACTIVE, PersonalChoice.EVEN, PersonalChoice.PRESSURED, PersonalChoice.UNSURE)
        else listOf(PersonalChoice.A, PersonalChoice.B, PersonalChoice.UNSURE)
}

internal enum class PersonalChoice(val label: String) {
    A("A"), B("B"), ACTIVE("主动"), EVEN("均势"), PRESSURED("受压"), UNSURE("待核"),
}

internal data class PersonalOutcome(
    val choice: PersonalChoice, val answer: PersonalChoice, val correct: Boolean?, val clips: List<AnnotatedReveal>,
)
internal data class PersonalDrill(
    val id: String,
    @param:Json(name = "player_id") val playerId: String,
    @param:Json(name = "opponent_id") val opponentId: String,
    val side: String,
    val clips: List<AnnotatedPreview>,
    val result: PersonalOutcome? = null,
)
internal data class IdentityEdit(
    val revision: Int,
    @param:Json(name = "profile_version") val profileVersion: Int,
    val players: List<String>? = null,
    val match: String = "",
    @param:Json(name = "near_by_rally") val nearByRally: Map<String, Int> = emptyMap(),
) {
    fun sameSettings(other: IdentityEdit) =
        players == other.players && match == other.match && nearByRally == other.nearByRally
    fun sameVersion(other: IdentityEdit) = revision == other.revision && profileVersion == other.profileVersion
    fun normalized() = copy(players = players?.map(String::trim), match = match.trim())
    fun withNear(rally: String, value: Int?) =
        copy(nearByRally = if (value == null) nearByRally - rally else nearByRally + (rally to value))
    fun anonymous() = copy(players = null, match = "", nearByRally = emptyMap())
    fun problem(validRallies: Set<String>): String? = when {
        players != null && (players.size != 2 || players.any { it.isBlank() || it.codePointCount(0, it.length) > 40 } ||
            players[0].equals(players[1], ignoreCase = true)) -> "请输入两个不同且不超过 40 字的昵称。"
        match.codePointCount(0, match.length) > 64 -> "场次名称最多 64 字。"
        nearByRally.size > 1000 || nearByRally.any { (id, value) -> id !in validRallies || value !in 1..2 } ->
            "回合修正与当前回合不匹配，请重新核对。"
        else -> null
    }
}
internal data class PersonalCompanion(
    @param:Json(name = "analysis_id") val analysisId: String,
    val status: String,
    @param:Json(name = "reversed_ends") val reversedEnds: Boolean? = null,
)
internal data class PersonalTraining(
    val method: String = "upload_estimate_v1",
    @param:Json(name = "bank_id") val bankId: String,
    val profile: ReportIdentity,
    val settings: IdentityEdit,
    val peer: ReportIdentity? = null,
    val candidates: List<PersonalCompanion> = emptyList(),
    val players: Map<String, String>,
    val records: List<BaselineRecord>,
    val windows: Int,
    val questions: List<PersonalDrill>,
    val correct: Int, val counted: Int, val skipped: Int,
    val reasons: List<String>,
) {
    val accuracy get() = if (counted > 0) correct.toDouble() / counted else null
    val editable get() = profile.method in setOf("appearance", "user") &&
        profile.revision == settings.revision && profile.profileVersion == settings.profileVersion
    val rallyIds get() = (profile.rallies.map { it.rallyId } + profile.unresolved).toSet()
    fun matches(scope: PersonalTrainingScope) = profile.analysisId == scope.main && peer?.analysisId == scope.against
}

internal fun ReportIdentity.personalNames(rallyId: String): Pair<String, String>? {
    if (rallyId in unresolved) return null
    val row = rallies.singleOrNull { it.rallyId == rallyId } ?: return null
    if (row.near == row.far) return null
    val near = row.near?.let(players::get)?.takeIf(String::isNotBlank) ?: return null
    val far = row.far?.let(players::get)?.takeIf(String::isNotBlank) ?: return null
    return near to far
}

internal fun personalMediaUrl(base: HttpUrl, value: String, scope: PersonalTrainingScope,
    question: String, slot: PracticeSlot, reveal: Boolean): String {
    if (listOf(scope.main, question).any { it.isBlank() || it in setOf(".", "..") ||
            it.any { c -> c == '/' || c == '\\' || c == '%' } } || slot !in scope.slots) throw ProtocolFailure()
    val expected = base.newBuilder().addPathSegment("analyses").addPathSegment(scope.main)
        .addPathSegment("training").addPathSegment(question).addPathSegment("clips").addPathSegment(slot.name)
        .addPathSegment(if (reveal) "replay" else "preview").build()
    val url = base.resolve(value) ?: throw ProtocolFailure()
    val queryMatches = if (scope.against == null) url.query == null else
        url.querySize == 1 && url.queryParameterNames == setOf("against") && url.queryParameter("against") == scope.against
    if (!sameOrigin(base, url) || url.encodedPath != expected.encodedPath || url.fragment != null || !queryMatches)
        throw ProtocolFailure()
    return url.toString()
}

internal data class PersonalVote(val choice: PersonalChoice)
internal interface PersonalTrainingApi {
    @GET("analyses/{id}/training") suspend fun get(
        @Path("id") id: String, @Query("against") against: String?,
    ): Response<PersonalTraining>
    @PUT("analyses/{id}/training/identity") suspend fun edit(
        @Path("id") id: String, @Body body: RequestBody,
    ): Response<PersonalTraining>
    @POST("analyses/{id}/training/{qid}/answer") suspend fun answer(
        @Path("id") id: String, @Path("qid") qid: String,
        @Query("against") against: String?, @Body body: RequestBody,
    ): Response<PersonalTraining>
}

internal interface PersonalTrainingRepository {
    val mediaClient: OkHttpClient
    suspend fun get(scope: PersonalTrainingScope): PersonalTraining
    suspend fun edit(main: String, body: IdentityEdit): PersonalTraining
    suspend fun answer(scope: PersonalTrainingScope, question: String, choice: PersonalChoice): PersonalTraining
}

private fun oneShotTrainingBody(json: String): RequestBody {
    val body = json.toRequestBody("application/json".toMediaType())
    return object : RequestBody() {
        override fun contentType() = body.contentType()
        override fun contentLength() = body.contentLength()
        override fun writeTo(sink: BufferedSink) = body.writeTo(sink)
        override fun isOneShot() = true
    }
}

internal class RealPersonalTrainingRepository(
    private val base: HttpUrl, client: OkHttpClient, override val mediaClient: OkHttpClient,
) : PersonalTrainingRepository {
    private val api = retrofit(base, client.newBuilder().retryOnConnectionFailure(false).build())
        .create(PersonalTrainingApi::class.java)
    override suspend fun get(scope: PersonalTrainingScope) =
        api.get(scope.main, scope.against).bodyOrThrow().validated(base, scope)
    override suspend fun edit(main: String, body: IdentityEdit) = api.edit(main,
        oneShotTrainingBody(moshi.adapter(IdentityEdit::class.java).serializeNulls().toJson(body)))
        .bodyOrThrow().validated(base, PersonalTrainingScope(main))
    override suspend fun answer(scope: PersonalTrainingScope, question: String, choice: PersonalChoice): PersonalTraining {
        require(choice in scope.choices)
        return api.answer(scope.main, question, scope.against,
            oneShotTrainingBody(moshi.adapter(PersonalVote::class.java).toJson(PersonalVote(choice))))
            .bodyOrThrow().validated(base, scope)
    }
}

internal fun PersonalTraining.validated(base: HttpUrl, scope: PersonalTrainingScope): PersonalTraining {
    if (method != "upload_estimate_v1" || !matches(scope) || profile.revision != settings.revision ||
        profile.profileVersion != settings.profileVersion || (questions.isNotEmpty() && bankId.isBlank()) ||
        windows < 0 || correct !in 0..counted || skipped < 0 ||
        questions.map { it.id }.distinct().size != questions.size) throw ProtocolFailure()
    fun slots(values: List<PracticeSlot>) = values.size == scope.slots.size && values.toSet() == scope.slots
    return copy(questions = questions.map { q ->
        if (!slots(q.clips.map { it.slot }) || q.side !in setOf("near", "far") ||
            q.playerId !in players || q.opponentId !in players || q.playerId == q.opponentId) throw ProtocolFailure()
        q.copy(clips = q.clips.map { it.copy(url = personalMediaUrl(base, it.url, scope, q.id, it.slot, false)) },
            result = q.result?.let { result ->
                if (!slots(result.clips.map { it.slot }) || result.choice !in scope.choices ||
                    result.answer !in scope.choices || result.answer == PersonalChoice.UNSURE) throw ProtocolFailure()
                result.copy(clips = result.clips.map {
                    it.copy(url = personalMediaUrl(base, it.url, scope, q.id, it.slot, true))
                })
            })
    })
}
