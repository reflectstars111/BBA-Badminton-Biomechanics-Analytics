package app.bba.replay.data

import com.squareup.moshi.Json
import okhttp3.HttpUrl
import retrofit2.Response
import retrofit2.http.Body
import retrofit2.http.GET
import retrofit2.http.POST
import retrofit2.http.Path

class RealReportRepository internal constructor(private val connection: RealConnection) : ReportRepository {
    constructor(base: HttpUrl, token: () -> String?) : this(RealConnection(base, token))

    private val base get() = connection.base
    override val mediaClient get() = connection.media
    private val api = retrofit(base, connection.api).create(RealReportApi::class.java)

    override suspend fun report(id: String): ReplayReport = api.report(id).bodyOrThrow().model(base, id)

    override suspend fun ask(report: ReplayReport, side: String, query: String): CoachAnswer =
        api.ask(report.id, QuestionBody(side, query)).bodyOrThrow().model(report)
}

internal interface RealReportApi {
    @GET("analyses/{id}/report")
    suspend fun report(@Path("id") id: String): Response<RealReport>
    @POST("analyses/{id}/questions")
    suspend fun ask(@Path("id") id: String, @Body request: QuestionBody): Response<RealAnswer>
}

internal data class RealReport(
    @param:Json(name = "analysis_id") val id: String,
    val revision: Int,
    val scope: String,
    @param:Json(name = "identity_confirmed") val identityConfirmed: Boolean,
    val calibration: String,
    @param:Json(name = "media_url") val media: String,
    @param:Json(name = "analysis_video_url") val analysisVideo: String?,
    val charts: Map<String, String>,
    val players: List<PlayerDto>,
    val strokes: List<StrokeCount>,
    val initiative: Initiative,
    @param:Json(name = "initiative_by_side") val initiativeBySide: Map<String, Initiative>,
    @param:Json(name = "shuttle_avg_px_s") val shuttleAvgPxS: Double?,
    val rallies: List<RallyDto>,
    val evidence: List<EvidenceDto>,
    @param:Json(name = "coach_cards") val cards: List<CardDto>,
) {
    fun model(base: HttpUrl, expectedId: String): ReplayReport {
        if (id != expectedId || revision < 1) throw ProtocolFailure()
        return ReplayReport(
            id, revision, scope, mediaUrl(base, media), players.map(PlayerDto::model), rallies.map(RallyDto::model),
            evidence.map(EvidenceDto::model), cards.map(CardDto::model), identityConfirmed, calibration,
            analysisVideo?.let { optionalMedia(base, it) },
            charts.map { (name, url) ->
                // Only these two legacy keys have an explicit meaning in the integration handoff.
                ReportChart(name, optionalMedia(base, url),
                    side = "near".takeIf { name == "player_near_standardized_halfcourt_heatmap" },
                    rallyId = "001".takeIf { name == "player_rally_001_topdown_trajectory" && rallies.any { it.id == "001" } })
            },
            strokes, initiative, initiativeBySide, shuttleAvgPxS,
        )
    }
}

internal data class RealAnswer(
    val answer: String,
    val mode: String,
    @param:Json(name = "sample_size") val sampleSize: Int,
    val revision: Int,
    @param:Json(name = "evidence_ids") val evidenceIds: List<String>,
    val evidence: List<EvidenceDto>,
) {
    fun model(report: ReplayReport): CoachAnswer {
        if (revision != report.revision) throw RevisionFailure()
        if (mode == "mock" || sampleSize < 0) throw ProtocolFailure()
        return CoachAnswer(answer, sampleSize, answerEvidence(evidenceIds, evidence.map(EvidenceDto::model), report), mode, revision)
    }
}

private fun optionalMedia(base: HttpUrl, path: String): String? =
    try { mediaUrl(base, path) } catch (_: ProtocolFailure) { null }
