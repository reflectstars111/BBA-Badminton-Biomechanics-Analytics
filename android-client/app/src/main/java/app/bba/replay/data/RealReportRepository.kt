package app.bba.replay.data

import com.squareup.moshi.Json
import okhttp3.HttpUrl
import retrofit2.Response
import retrofit2.http.Body
import retrofit2.http.GET
import retrofit2.http.POST
import retrofit2.http.Path

class RealReportRepository(private val base: HttpUrl, token: () -> String?) : ReportRepository {
    init {
        require(base.isHttps && base.encodedPath.endsWith("/api/v1/"))
        require(sameOrigin(base, base) && base.query == null && base.fragment == null)
    }

    override val mediaClient = httpClient().addInterceptor { chain ->
        val request = chain.request()
        if (!sameOrigin(base, request.url) || !request.url.encodedPath.startsWith(base.encodedPath)) {
            throw ProtocolFailure()
        }
        val bearer = token()?.takeIf(String::isNotBlank) ?: throw ApiFailure(401, null)
        val response = chain.proceed(request.newBuilder().header("Authorization", "Bearer $bearer").build())
        if (response.header("X-BBA-Mock") != null) {
            response.close()
            throw ProtocolFailure()
        }
        response
    }.build()

    private val api = retrofit(base, mediaClient).create(RealReportApi::class.java)

    override suspend fun report(id: String): ReplayReport {
        val dto = api.report(id).bodyOrThrow()
        if (dto.id != id || dto.revision < 1) throw ProtocolFailure()
        return ReplayReport(dto.id, dto.revision, dto.scope, mediaUrl(base, dto.media),
            dto.players.map(PlayerDto::model), dto.rallies.map { Rally(it.id, it.startMs, it.durationMs) },
            dto.evidence.map(EvidenceDto::model), dto.cards.map(CardDto::model))
    }

    override suspend fun ask(report: ReplayReport, side: String, query: String): CoachAnswer {
        val dto = api.ask(report.id, QuestionBody(side, query)).bodyOrThrow()
        if (dto.revision != report.revision) throw RevisionFailure()
        if (dto.mode == "mock" || dto.sampleSize < 0) throw ProtocolFailure()
        val lookup = (report.evidence + dto.evidence.map(EvidenceDto::model)).associateBy(Evidence::id)
        return CoachAnswer(dto.answer, dto.sampleSize, dto.evidenceIds.distinct().mapNotNull(lookup::get))
    }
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
    @param:Json(name = "media_url") val media: String,
    @param:Json(name = "analysis_video_url") val analysisVideo: String?,
    val charts: Map<String, String>,
    val players: List<PlayerDto>,
    val rallies: List<RealRally>,
    val evidence: List<EvidenceDto>,
    @param:Json(name = "coach_cards") val cards: List<CardDto>,
)
internal data class RealRally(
    @param:Json(name = "rally_id") val id: String,
    @param:Json(name = "source_start_ms") val startMs: Long,
    @param:Json(name = "duration_ms") val durationMs: Long,
    val events: List<EventClockDto>,
)
internal data class RealAnswer(
    val answer: String,
    val mode: String,
    @param:Json(name = "sample_size") val sampleSize: Int,
    val revision: Int,
    @param:Json(name = "evidence_ids") val evidenceIds: List<String>,
    val evidence: List<EvidenceDto>,
)
