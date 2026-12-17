package app.bba.replay

import app.bba.replay.data.AppEnvironment
import app.bba.replay.data.MockRepository
import okhttp3.HttpUrl.Companion.toHttpUrl

internal fun buildEnvironment(): AppEnvironment {
    val base = BuildConfig.MOCK_API_URL
    return AppEnvironment(MockRepository(base.toHttpUrl()), "a_demo", base)
}
