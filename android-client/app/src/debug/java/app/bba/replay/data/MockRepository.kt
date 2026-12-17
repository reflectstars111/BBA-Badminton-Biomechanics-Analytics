package app.bba.replay.data

import com.squareup.moshi.Json
import okhttp3.HttpUrl
import retrofit2.Response
import retrofit2.http.Body
import retrofit2.http.GET
import retrofit2.http.POST
import retrofit2.http.Path

class MockRepository(private val base: HttpUrl) : ReportRepository {
    override val mediaClient = httpClient().build()
    private val api = retrofit(base, httpClient().addInterceptor { chain ->
        val response = chain.proceed(chain.request())
        if (response.header("X-BBA-Mock") != "true") {
            response.close()
            throw ProtocolFailure()
        }
        response
    }.build()).create(MockApi::class.java)

    override suspend fun report(id: String): ReplayReport {
        val dto = api.report(id).bodyOrThrow()
        if (dto.id != id || dto.revision < 1) throw ProtocolFailure()
        return ReplayReport(dto.id, dto.revision, dto.scope, mediaUrl(base, dto.media),
            dto.players.map(PlayerDto::model), dto.rallies.map(RallyDto::model),
            dto.evidence.map(EvidenceDto::model), dto.cards.map(CardDto::model), dto.identityConfirmed,
            dto.calibration, strokes = dto.strokes, initiative = dto.initiative)
    }

    override suspend fun ask(report: ReplayReport, side: String, query: String): CoachAnswer {
        val dto = api.ask(report.id, QuestionBody(side, query)).bodyOrThrow()
        if (dto.mode != "mock" || dto.sampleSize < 0) throw ProtocolFailure()
        val lookup = report.evidence.associateBy(Evidence::id)
        return CoachAnswer(dto.answer, dto.sampleSize, dto.evidenceIds.distinct().mapNotNull(lookup::get))
    }
}

internal interface MockApi {
    @GET("analyses/{id}/report")
    suspend fun report(@Path("id") id: String): Response<MockReport>

    @POST("analyses/{id}/questions")
    suspend fun ask(@Path("id") id: String, @Body request: QuestionBody): Response<MockAnswer>
}

internal data class MockReport(
    @param:Json(name = "analysis_id") val id: String,
    val revision: Int,
    val scope: String,
    @param:Json(name = "media_url") val media: String,
    val players: List<PlayerDto>,
    @param:Json(name = "identity_confirmed") val identityConfirmed: Boolean? = null,
    val calibration: String? = null,
    val strokes: List<StrokeCount> = emptyList(),
    val initiative: Initiative? = null,
    val rallies: List<RallyDto>,
    val evidence: List<EvidenceDto>,
    @param:Json(name = "coach_cards") val cards: List<CardDto>,
)
internal data class MockAnswer(
    val answer: String,
    @param:Json(name = "sample_size") val sampleSize: Int,
    @param:Json(name = "evidence_ids") val evidenceIds: List<String>,
    val mode: String,
)
