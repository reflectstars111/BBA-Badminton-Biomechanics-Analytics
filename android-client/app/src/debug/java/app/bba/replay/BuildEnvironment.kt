package app.bba.replay

import app.bba.replay.data.*
import okhttp3.HttpUrl.Companion.toHttpUrl

internal val availableModes = listOf(RunMode.OFFLINE_DEMO, RunMode.HTTP_MOCK, RunMode.TEST)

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
