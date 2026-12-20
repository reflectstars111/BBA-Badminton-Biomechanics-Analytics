package app.bba.replay.data

import app.bba.replay.player.ObservationStopAction
import app.bba.replay.player.OBSERVATION_CONFIRM_TIMEOUT_MS
import app.bba.replay.player.observationStopAction
import org.junit.Assert.*
import org.junit.Test

class PredictionPracticeTest {
    private val demo = sampleReport(single = false)

    @Test fun observationStopsAtSecondShotEvenWithoutReadyMediaAndOnlyConfirmsExactReadyPause() {
        val end = teachingQuestions(demo).single().clips[0].observation.endMs
        fun action(position: Long, duration: Long = 14_200, ready: Boolean = true,
            ended: Boolean = false, settling: Boolean = false, playing: Boolean = true, elapsed: Long = 0) =
            observationStopAction(position, end, duration, ready, ended, settling, playing, elapsed)
        assertEquals(ObservationStopAction.WAIT, action(end - 1))
        assertEquals(ObservationStopAction.SEEK_AND_VERIFY, action(end + 10))
        assertEquals(ObservationStopAction.SEEK_UNCONFIRMED, action(end, ready = false))
        assertEquals(ObservationStopAction.SEEK_UNCONFIRMED, action(end, duration = -1))
        assertEquals(ObservationStopAction.WAIT, action(end, ready = false, settling = true, playing = false))
        assertEquals(ObservationStopAction.WAIT, action(end + 1, settling = true, playing = false))
        assertEquals(ObservationStopAction.WAIT, action(end + 1, settling = true, playing = false,
            elapsed = OBSERVATION_CONFIRM_TIMEOUT_MS - 1))
        assertEquals(ObservationStopAction.TIMEOUT, action(end + 1, settling = true, playing = false,
            elapsed = OBSERVATION_CONFIRM_TIMEOUT_MS))
        assertEquals(ObservationStopAction.COMPLETE, action(end, settling = true, playing = false,
            elapsed = OBSERVATION_CONFIRM_TIMEOUT_MS))
        assertEquals(ObservationStopAction.WAIT, action(end - 1, elapsed = OBSERVATION_CONFIRM_TIMEOUT_MS * 10))
        assertEquals(ObservationStopAction.WAIT, action(end, settling = true, playing = true))
        assertEquals(ObservationStopAction.COMPLETE, action(end, settling = true, playing = false))
        assertEquals(ObservationStopAction.CANCEL, action(end, duration = end))
        assertEquals(ObservationStopAction.CANCEL, action(end - 1, ended = true))
        assertEquals(ObservationStopAction.SEEK_UNCONFIRMED, action(end + 50, ended = true))
    }

    @Test fun teachingUsesActualEvidenceTimesAndCanReverseOrder() {
        val question = teachingQuestions(demo).single()
        assertEquals(PracticeKind.TEACHING, question.kind)
        assertEquals(listOf(1000L, 1600L, 2400L), question.clips[0].replay.shots.map { it.positionMs })
        assertEquals(listOf(4200L, 4800L, 5600L), question.clips[1].replay.shots.map { it.positionMs })
        assertEquals(listOf(1600L, 4800L), question.clips.map { it.observation.endMs })
        assertEquals(listOf(600L, 3800L), question.clips.map { it.observation.preRollMs })
        assertEquals(listOf(2, 2), question.clips.map { it.observation.shots.size })
        assertEquals(listOf(ShotBand.PRESSURED, ShotBand.ACTIVE), question.clips.map { it.thirdBand })
        assertEquals(PredictionChoice.B, question.answer)
        assertEquals(PredictionChoice.A, teachingQuestions(demo, reverse = true).single().answer)
        assertFalse(question.scoreEligible)
        assertTrue(teachingQuestions(demo.copy(localDemo = false)).isEmpty())
        assertTrue(teachingQuestions(sampleReport(single = true)).isEmpty())
    }

    @Test fun realObservationRequiresUsableContinuousRawAndEvidenceEvents() {
        val real = demo.copy(localDemo = false, identityConfirmed = true)
        val questions = real.observationQuestions()
        assertEquals(3, questions.size)
        assertTrue(questions.all { it.kind == PracticeKind.OBSERVATION && !it.scoreEligible })
        assertEquals(PredictionChoice.PRESSURED, questions.first().answer)
        assertEquals(PredictionChoice.ACTIVE, questions[1].answer)
        assertEquals(PredictionChoice.EVEN, questions[2].answer)
        assertTrue(real.copy(scope = "near_only").observationQuestions().isEmpty())
        val rally = real.rallies.first()
        val events = requireNotNull(rally.events)
        val interrupted = rally.copy(events = listOf(events[0], events[0].copy(offsetMs = 700, frame = 21), events[1], events[2]))
        val firstOnly = real.copy(rallies = listOf(rally), evidence = listOf(real.evidence.first()))
        assertTrue(firstOnly.copy(rallies = listOf(interrupted)).practiceClips().isEmpty())
        assertTrue(firstOnly.copy(rallies = listOf(rally.copy(events = null))).practiceClips().isEmpty())
        assertTrue(firstOnly.copy(evidence = listOf(real.evidence.first().copy(eligibility = "not_eligible"))).practiceClips().isEmpty())
        assertTrue(firstOnly.copy(rallies = listOf(rally.copy(quality = RallyQuality(grade = "unavailable")))).practiceClips().isEmpty())
    }

    @Test fun strictPairRequiresVerifiedIndependentSourcesCompatibleTimingAndNoRiskForScore() {
        val (passive, active) = teachingQuestions(demo).single().clips
        val left = PairCandidate(passive, VerifiedPracticeIdentity("player", "opponent", "source-1"))
        val right = PairCandidate(active, VerifiedPracticeIdentity("player", "opponent", "source-2"))
        assertNull(strictPracticePair(left, right, emptySet(), false)) // Different return strokes.
        assertNull(strictPracticePair(left.copy(identity = null), right, emptySet(), false))
        // Synthetic contract-only inputs exercise the future eligibility rule. Never supplied by a mobile report.
        fun modelClip(clip: PracticeClip): PracticeClip = clip.copy(replay = clip.replay.copy(
            shots = clip.replay.shots.mapIndexed { index, shot ->
                shot.copy(shot = shot.shot.copy(source = "candidate", pressure = null,
                    stroke = if (index == 1) "挑球" else shot.shot.stroke))
            }))
        val a = left.copy(clip = modelClip(passive), modelVerified = true, riskFree = true, manuallyReviewed = false)
        val b = right.copy(clip = modelClip(active), modelVerified = true, riskFree = true, manuallyReviewed = false)
        val question = requireNotNull(strictPracticePair(a, b, emptySet(), false))
        assertTrue(question.scoreEligible)
        assertEquals(PredictionChoice.B, question.answer)
        assertEquals(PredictionChoice.A, strictPracticePair(a, b, emptySet(), true)?.answer)
        assertNull(strictPracticePair(a, b.copy(identity = a.identity), emptySet(), false))
        assertNull(strictPracticePair(a, b, a.shotKeys(), false))
        val delayed = b.clip.replay.shots.mapIndexed { index, shot ->
            if (index == 2) shot.copy(positionMs = shot.positionMs + 201) else shot
        }
        assertNull(strictPracticePair(a, b.copy(clip = b.clip.copy(replay = b.clip.replay.copy(shots = delayed))), emptySet(), false))
        assertFalse(requireNotNull(strictPracticePair(a, b.copy(riskFree = false), emptySet(), false)).scoreEligible)
        assertFalse(requireNotNull(strictPracticePair(a, b.copy(manuallyReviewed = true), emptySet(), false)).scoreEligible)
    }

    @Test fun firstChoiceRequiresObservationAndVersionScopeChangeClearsResults() {
        val teaching = teachingQuestions(demo).single()
        val initial = PracticeProgress(PracticeReportKey(demo))
        assertEquals(initial, initial.choose(teaching, PredictionChoice.B))
        val half = initial.watched(0)
        assertEquals(half, half.choose(teaching, PredictionChoice.B))
        val ready = half.watched(1)
        val selected = ready.choose(teaching, PredictionChoice.B)
        assertEquals(PredictionChoice.B, selected.choices[0])
        assertEquals(selected, selected.choose(teaching, PredictionChoice.A))
        assertNull(selected.score(listOf(teaching)))
        val strict = teaching.copy(kind = PracticeKind.STRICT, scoreEligible = true)
        assertEquals(1 to 1, selected.score(listOf(strict)))
        val unsure = ready.choose(strict, PredictionChoice.UNSURE)
        assertNull(unsure.score(listOf(strict)))
        assertEquals(unsure, unsure.choose(strict, PredictionChoice.B))
        assertEquals(selected, selected.forReport(PracticeReportKey(demo)))
        for (changed in listOf(demo.copy(revision = 2), demo.copy(scope = "near_only"), demo.copy(id = "another"))) {
            val cleared = selected.forReport(PracticeReportKey(changed))
            assertTrue(cleared.choices.isEmpty())
            assertTrue(cleared.seen.isEmpty())
            assertEquals(0, cleared.index)
        }
    }
}
