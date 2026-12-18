package app.bba.replay

import app.bba.replay.data.AppEnvironment
import app.bba.replay.data.RunMode

internal val availableModes = listOf(RunMode.RELEASE)

internal fun buildDemoEnvironment(mode: RunMode): AppEnvironment? = null
