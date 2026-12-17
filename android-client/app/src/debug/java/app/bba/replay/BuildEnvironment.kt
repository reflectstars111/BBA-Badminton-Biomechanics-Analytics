package app.bba.replay

import app.bba.replay.data.*
import okhttp3.HttpUrl.Companion.toHttpUrl

internal fun buildMockEnvironment(): AppEnvironment? {
    val base = BuildConfig.MOCK_API_URL.toHttpUrl()
    return AppEnvironment(
        LocalReportExamples(MockRepository(base), base), "a_demo", base.toString(), MockWorkflowRepository(base),
        mapOf(DUAL_EXAMPLE to "查看本地双端样例", NEAR_EXAMPLE to "查看本地单端样例"),
    )
}
