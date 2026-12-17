package app.bba.replay.data

import okhttp3.OkHttpClient

data class ReplayReport(
    val id: String,
    val revision: Int,
    val scope: String,
    val sourceUrl: String,
    val players: List<PlayerMetric>,
    val rallies: List<Rally>,
    val evidence: List<Evidence>,
    val cards: List<CoachCard>,
)

data class PlayerMetric(val side: String, val distance: Double?, val averageSpeed: Double?, val eligibility: String, val reason: String?)
data class Rally(val id: String, val startMs: Long, val durationMs: Long)
data class Evidence(val id: String, val rallyId: String, val eligibility: String, val events: List<Shot>)
data class Shot(val offsetMs: Long, val side: String?, val stroke: String?, val source: String, val level: String?)
data class CoachCard(val title: String, val detail: String, val drill: String, val evidenceIds: List<String>)
data class CoachAnswer(val text: String, val sampleSize: Int, val evidence: List<Evidence>)

interface ReportRepository {
    val mediaClient: OkHttpClient
    suspend fun report(id: String): ReplayReport
    suspend fun ask(report: ReplayReport, side: String, query: String): CoachAnswer
}

data class AppEnvironment(
    val repository: ReportRepository?,
    val exampleId: String? = null,
    val mockEndpoint: String? = null,
    val workflow: WorkflowRepository? = null,
) {
    val isMock: Boolean get() = exampleId != null
}
