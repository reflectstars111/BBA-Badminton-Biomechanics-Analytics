package app.bba.replay.data

import app.bba.replay.buildDemoEnvironment
import app.bba.replay.player.ReplayBookmark
import app.bba.replay.ui.DemoReplayHistory
import kotlinx.coroutines.runBlocking
import org.junit.Assert.*
import org.junit.Test

class DemoReplayResumeTest {
    @Test fun offlineBookmarkLivesOnlyInCurrentDemoSessionAndMatchesSample() = runBlocking {
        val environment = requireNotNull(buildDemoEnvironment(RunMode.OFFLINE_DEMO))
        val history = requireNotNull(DemoReplayHistory.create(environment.mode, environment.localReportExamples.keys))
        val dual = environment.repository.report(DUAL_EXAMPLE)
        val single = environment.repository.report(NEAR_EXAMPLE)
        val turn = dual.turnEvidence().first()
        val context = RallyReviewContext(panel = 1, rallyId = dual.rallies.first().id)
            .withTurnFilters(dual.turnEvidence(), side = turn.side, opener = turn.openerLabel(), outcome = turn.outcome)
        val saved = dual.resumeSnapshot(ReplayBookmark(sourceMs = 3500), 1, "near", context)
        val realRecord = saved.copy(taskId = "test-report")
        var disk: ReportResume? = realRecord
        val account = RecoverySlot(AccountData(), { disk }, { disk = it })
        assertNull(history.recent)
        history.save(saved)
        assertEquals(saved, history.resume(DUAL_EXAMPLE)?.forReport(dual))
        assertNull(history.resume(NEAR_EXAMPLE))
        assertNull(saved.forReport(single))
        history.save(realRecord)
        assertEquals(saved, history.recent)
        val singleSaved = single.resumeSnapshot(ReplayBookmark(sourceMs = 900), 1, "near", RallyReviewContext())
        history.save(singleSaved)
        assertNull(history.resume(DUAL_EXAMPLE))
        assertEquals(singleSaved, history.resume(NEAR_EXAMPLE)?.forReport(single))
        assertNull(DemoReplayHistory.create(RunMode.HTTP_MOCK, environment.localReportExamples.keys))
        assertNull(DemoReplayHistory.create(RunMode.TEST, environment.localReportExamples.keys))
        assertNull(DemoReplayHistory.create(RunMode.RELEASE, environment.localReportExamples.keys))
        assertNull(DemoReplayHistory.create(RunMode.OFFLINE_DEMO, environment.localReportExamples.keys)?.recent)
        assertNull(DemoReplayHistory.create(RunMode.OFFLINE_DEMO, setOf(DUAL_EXAMPLE))?.resume(NEAR_EXAMPLE))
        assertEquals(realRecord, account.read())
        assertEquals(realRecord, disk)
    }
}
