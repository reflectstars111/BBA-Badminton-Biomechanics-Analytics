package app.bba.replay

import app.bba.replay.data.*
import okhttp3.HttpUrl.Companion.toHttpUrl

internal val availableModes = listOf(RunMode.OFFLINE_DEMO, RunMode.HTTP_MOCK, RunMode.TEST)

internal fun demoTraining(mode: RunMode): TrainingRepository? {
    if (mode != RunMode.OFFLINE_DEMO) return null
    val nickname = "离线教学练习者"
    val today = java.time.LocalDate.now()
    val rows = listOf(
        TrainingRow("demo-training-2", nickname, "practice", "keep", today.toString(), "网前多球教学", 10, 8),
        TrainingRow("demo-training-1", nickname, "practice", "keep", today.minusDays(1).toString(), "网前多球教学", 10, 6),
    )
    return TrainingRepository(MemoryTrainingStorage(TrainingDiary(athletes =
        listOf(TrainingAthlete("demo-athlete", nickname, rows)))), demonstration = true)
}

internal fun buildDemoEnvironment(mode: RunMode): AppEnvironment? = when (mode) {
    RunMode.OFFLINE_DEMO -> AppEnvironment(
        mode, LocalReportExamples(),
        localReportExamples = mapOf(DUAL_EXAMPLE to "进入双端复盘", NEAR_EXAMPLE to "查看单端样例"),
    )
    RunMode.HTTP_MOCK -> {
        val base = BuildConfig.MOCK_API_URL.toHttpUrl()
        AppEnvironment(mode, MockRepository(base), "a_demo", base.toString(), MockWorkflowRepository(base))
    }
    else -> null
}
