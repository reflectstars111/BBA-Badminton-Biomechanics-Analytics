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
    val identityConfirmed: Boolean? = null,
    val calibration: String? = null,
    val analysisVideoUrl: String? = null,
    val charts: List<ReportChart> = emptyList(),
    val strokes: List<StrokeCount> = emptyList(),
    val initiative: Initiative? = null,
    val initiativeBySide: Map<String, Initiative> = emptyMap(),
    val shuttleAvgPxS: Double? = null,
    val title: String? = null,
    val demoNotice: String? = null,
    val localDemo: Boolean = false,
    val videoTimeline: VideoTimeline? = null,
)

data class PlayerMetric(
    val side: String, val distance: Double?, val averageSpeed: Double?, val eligibility: String, val reason: String?,
    val maximumSpeed: Double? = null, val coverage: Double? = null,
)

data class Rally(
    val id: String,
    val startMs: Long,
    val durationMs: Long,
    val startFrame: Long? = null,
    val endFrame: Long? = null,
    val fps: Double? = null,
    val events: List<Shot>? = null,
    val phases: List<MotionPhase>? = null,
    val estimatedSpeeds: List<EstimatedSpeed>? = null,
    val quality: RallyQuality? = null,
)

data class Shot(
    val offsetMs: Long, val side: String?, val stroke: String?, val source: String, val level: String?,
    val frame: Long? = null, val pressure: String? = null, val angles: Map<String, Double>? = null,
)
data class MotionPhase(val phase: String?, val side: String?, val startFrame: Long?, val endFrame: Long?)
data class EstimatedSpeed(val frame: Long?, val side: String?, val kmh: Double?, val eligibility: String?)
data class Evidence(val id: String, val rallyId: String, val eligibility: String, val events: List<Shot>)
data class CoachCard(
    val title: String, val detail: String, val drill: String, val evidenceIds: List<String>,
    val side: String? = null, val sampleSize: Int? = null, val eligibility: String? = null,
    val tendencies: List<String> = emptyList(),
)
data class StrokeCount(val side: String?, val label: String?, val confirmed: Int, val pending: Int)
data class Initiative(
    val eligibility: String, val reason: String?, val pressure: Int?, val kept: Int?,
    val even: Int?, val lost: Int?, val pending: Int?,
)
data class ReportChart(
    val name: String, val url: String?, val demoAsset: String? = null,
    val side: String? = null, val rallyId: String? = null,
    val scope: String? = null, val metric: String? = null,
)
data class CoachAnswer(
    val text: String, val sampleSize: Int, val evidence: List<Evidence>,
    val mode: String? = null, val revision: Int? = null,
    val engine: String? = null, val model: String? = null, val fallbackReason: String? = null,
)

internal fun answerEvidence(ids: List<String>, supplied: List<Evidence>, report: ReplayReport): List<Evidence> {
    val inline = supplied.associateBy(Evidence::id)
    val fallback = report.evidence.associateBy(Evidence::id)
    return ids.distinct().mapNotNull { inline[it] ?: fallback[it] }
}

interface ReportRepository {
    val mediaClient: OkHttpClient
    suspend fun report(id: String): ReplayReport
    suspend fun ask(report: ReplayReport, side: String, query: String): CoachAnswer
}

enum class RunMode(val label: String) {
    OFFLINE_DEMO("独立离线演示"),
    HTTP_MOCK("HTTP Mock 本机模拟"),
    TEST("Test 测试环境"),
    RELEASE("Release 正式环境");

    val isReal: Boolean get() = this == TEST || this == RELEASE
}

data class AppEnvironment(
    val mode: RunMode,
    val repository: ReportRepository,
    val exampleId: String? = null,
    val mockEndpoint: String? = null,
    val workflow: WorkflowRepository? = null,
    val localReportExamples: Map<String, String> = emptyMap(),
) {
    val isMock: Boolean get() = mode == RunMode.HTTP_MOCK
    val offline: Boolean get() = mode == RunMode.OFFLINE_DEMO
}
