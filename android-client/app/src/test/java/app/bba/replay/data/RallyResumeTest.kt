package app.bba.replay.data

import app.bba.replay.player.VideoTrack
import app.bba.replay.player.ReplayBookmark
import kotlinx.coroutines.runBlocking
import org.junit.Assert.*
import org.junit.Test

class RallyResumeTest {
    private val first = Rally("001", 1000, 3000)
    private val second = Rally("002", 5000, 3000)
    private fun three(id: String, rally: String, side: String, opener: String?, third: String) = Evidence(
        id, rally, "experimental", listOf(
            Shot(100, side, opener, "confirmed", "主动", frame = 1),
            Shot(650, if (side == "near") "far" else "near", "挑球", "candidate", "半被动", frame = 2),
            Shot(1300, side, "杀球", "candidate", third, frame = 3),
        )
    )
    private val report = ReplayReport("sample", 3, "dual_side", "source", emptyList(), listOf(first, second),
        listOf(three("near", "001", "near", "吊球", "主动"),
            three("far", "002", "far", "杀球", "被动"),
            three("shared", "002", "far", "吊球", "均势"),
            three("unknown", "002", "far", null, "均势")), emptyList(), analysisVideoUrl = "analysis")
    private val context = RallyReviewContext(1, "001", "near", "far", "杀球", TurnOutcome.LOST)
    private val resume = ReportResume("sample", 3, VideoTrack.ANALYSIS, 6200, 1700, 1, "far", "dual_side", context)

    @Test fun sameReportKeepsIndependentVideoPositionRallyAndFilters() {
        val adapter = moshi.adapter(ReportResume::class.java)
        val restored = requireNotNull(adapter.fromJson(adapter.toJson(resume))).forReport(report)
        assertEquals(resume, restored)
        assertEquals("001", restored?.rally?.rallyId)
        assertEquals("near", restored?.rally?.side)
        assertEquals("far", restored?.side)
        assertEquals(6200L, restored?.sourceMs)
        assertEquals(1700L, restored?.analysisMs)
        // "待核" is the same unknown-opener label used by the attack/defence menu.
        val pending = context.copy(opener = "待核", outcome = TurnOutcome.EVEN)
        assertEquals(pending, pending.forReport(report))
    }

    @Test fun oldBookmarksAndChangedReportFallBackOnlyWhereAllowed() {
        val old = """{"taskId":"sample","revision":3,"track":"SOURCE","sourceMs":1200,"analysisMs":0,"tab":1,"side":"near"}"""
        val legacy = requireNotNull(moshi.adapter(ReportResume::class.java).fromJson(old))
        assertNull(legacy.rally)
        assertNotNull(legacy.forReport(report))
        assertNull(resume.forReport(report.copy(id = "other")))
        assertNull(resume.forReport(report.copy(revision = 4)))
        assertNull(resume.forReport(report.copy(scope = "near_only")))

        val invalid = context.copy(rallyId = "777", turnSide = "near", opener = "杀球", outcome = TurnOutcome.LOST)
        val cleaned = invalid.forReport(report)
        assertNull(cleaned.rallyId)
        assertEquals(1, cleaned.panel)
        assertEquals("near", cleaned.side)
        assertEquals("near", cleaned.turnSide)
        assertNull(cleaned.opener)
        assertEquals(TurnOutcome.LOST, cleaned.outcome)
        val onlyOutcome = context.copy(turnSide = "near", opener = "吊球", outcome = TurnOutcome.LOST).forReport(report)
        assertEquals("001", onlyOutcome.rallyId)
        assertEquals("吊球", onlyOutcome.opener)
        assertEquals(TurnOutcome.LOST, onlyOutcome.outcome)
        val unknownSide = context.copy(turnSide = "other", opener = "不存在").forReport(report)
        assertNull(unknownSide.turnSide)
        assertNull(unknownSide.opener)
        assertEquals(TurnOutcome.LOST, unknownSide.outcome)
        val single = context.forReport(report.copy(scope = "near_only"))
        assertEquals(RallyReviewContext(0, "001", "near"), single)
        assertEquals(context.copy(rallyId = null), context.forReport(report.copy(rallies = listOf(second))))
    }

    @Test fun latestPausedFilterSnapshotIsAvailableBeforeDebouncedDiskWrite() = runBlocking {
        var disk: ReportResume? = null
        val slot = RecoverySlot(AccountData(), { disk }, { disk = it })
        slot.save(resume)
        val turns = report.turnEvidence()
        var selection = RallyReviewContext().copy(panel = 1, rallyId = "001", side = "near")
        val playback = ReplayBookmark(VideoTrack.ANALYSIS, 6200, 1400)
        fun select(next: RallyReviewContext) {
            selection = next
            slot.saveAsync(report.resumeSnapshot(playback, 1, "far", selection), debounceMs = 250)
        }
        select(selection.withTurnFilters(turns, side = "far"))
        select(selection.withTurnFilters(turns, opener = "杀球"))
        select(selection.withTurnFilters(turns, outcome = TurnOutcome.LOST))
        assertTrue(turns.any { it.side == selection.turnSide && it.openerLabel() == selection.opener && it.outcome == selection.outcome })
        assertEquals(context, selection)
        assertEquals(context, slot.read()?.rally)
        // A final playback callback must carry the same current selection and new track position.
        val final = report.resumeSnapshot(playback.copy(analysisMs = 1700), 1, "far", selection)
        slot.save(final)
        assertEquals(final, disk)
        val adapter = moshi.adapter(ReportResume::class.java)
        val restored = adapter.fromJson(adapter.toJson(requireNotNull(slot.read())))?.forReport(report)
        assertEquals(resume, restored)
        assertEquals("001", restored?.rally?.rallyId)
        assertEquals(1, restored?.rally?.panel)
        assertEquals("near", restored?.rally?.side)
        assertEquals("far", restored?.side)
    }

    @Test fun sideChangeKeepsAvailableOpenerAndZeroResultAndClearIsAtomic() {
        val turns = report.turnEvidence()
        val near = context.withTurnFilters(turns, side = "near", opener = "吊球", outcome = TurnOutcome.LOST)
        assertFalse(turns.any { it.side == "near" && it.openerLabel() == "吊球" && it.outcome == TurnOutcome.LOST })
        assertEquals(near, near.forReport(report))
        assertEquals(near, near.withTurnFilters(turns, side = "near"))
        val far = near.withTurnFilters(turns, side = "far")
        assertEquals("吊球", far.opener)
        assertEquals(TurnOutcome.LOST, far.outcome)
        val changed = context.withTurnFilters(turns, side = "near")
        assertNull(changed.opener)
        assertEquals(TurnOutcome.LOST, changed.outcome)
        val unknown = far.withTurnFilters(turns, opener = "待核", outcome = TurnOutcome.EVEN)
        assertEquals(unknown, unknown.forReport(report))
        assertNull(unknown.withTurnFilters(turns, opener = "全部").opener)
        val cleared = unknown.withTurnFilters(turns, side = null, opener = null, outcome = null)
        assertEquals(context.copy(turnSide = null, opener = null, outcome = null), cleared)
        val adapter = moshi.adapter(ReportResume::class.java)
        val restored = adapter.fromJson(adapter.toJson(resume.copy(rally = cleared)))?.forReport(report)
        assertEquals(cleared, restored?.rally)
    }
}
