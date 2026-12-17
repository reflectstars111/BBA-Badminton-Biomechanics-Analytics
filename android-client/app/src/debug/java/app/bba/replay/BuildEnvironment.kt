package app.bba.replay

import app.bba.replay.data.*
import okhttp3.HttpUrl.Companion.toHttpUrl

internal fun buildMockEnvironment(): AppEnvironment? {
    val base = BuildConfig.MOCK_API_URL.toHttpUrl()
    return AppEnvironment(MockRepository(base), "a_demo", base.toString(), MockWorkflowRepository(base))
}
