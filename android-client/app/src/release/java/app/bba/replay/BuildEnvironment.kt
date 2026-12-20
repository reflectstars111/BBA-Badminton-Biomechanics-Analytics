package app.bba.replay

import app.bba.replay.data.AppEnvironment
import app.bba.replay.data.RunMode
import app.bba.replay.data.TrainingRepository

internal val availableModes = listOf(RunMode.RELEASE)

internal fun buildDemoEnvironment(mode: RunMode): AppEnvironment? = null
internal fun demoTraining(mode: RunMode): TrainingRepository? = null
