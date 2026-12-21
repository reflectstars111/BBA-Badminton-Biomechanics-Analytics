package app.bba.replay.ui

import app.bba.replay.data.*
import app.bba.replay.player.TrackSelection
import app.bba.replay.player.VideoTrack
import app.bba.replay.player.trackSelection
import kotlinx.coroutines.CancellationException
import org.junit.Assert.*
import org.junit.Test

class ClientExperienceTest {
    private val first = Rally("001", 2800, 10700, quality = RallyQuality(score = 81, grade = "good"))
    private val second = Rally("002", 15000, 4000, quality = RallyQuality(score = 87, grade = "good"))
    private val report = ReplayReport("constructed", 1, "dual_side", "https://example.invalid/source",
        emptyList(), listOf(first, second), emptyList(), emptyList())

    @Test fun abandonedRestorationCannotPublishOrClearAfterNewAttempt() {
        val old = SessionAttempt()
        var account = AccountState()
        assertEquals(AccountPhase.RESTORING, account.phase)
        old.cancel()
        val current = SessionAttempt()
        account = account.copy(phase = AccountPhase.INPUT)
        current.publish { account = account.copy(phase = AccountPhase.SIGNING_IN) }
        // Simulates a late restore result and its finally block after a new attempt starts.
        old.publish { account = account.copy(phase = AccountPhase.SIGNED_IN) }
        old.publish { account = account.copy(phase = AccountPhase.INPUT) }
        assertEquals(AccountPhase.SIGNING_IN, account.phase)
        assertTrue(runCatching { old.requireActive() }.exceptionOrNull() is CancellationException)
        current.publish { account = account.copy(phase = AccountPhase.SIGNED_IN) }
        assertFalse(account.busy)
    }

    @Test fun visibleChartGroupsCountKeysAndKeepLeadingZeroes() {
        val overview = (1..10).map { ReportChart("chart-$it", null, side = "near", scope = "match") }
        val trajectory = ReportChart("rally-trajectory", null, side = "near", rallyId = "001", scope = "rally",
            metric = "trajectory")
        val sample = report.copy(charts = overview + trajectory + trajectory)
        val groups = sample.chartGroups()
        assertEquals(11, groups.total)
        assertEquals(10, groups.overview.size)
        assertEquals(1, groups.rallyTotal)
        assertEquals(listOf(trajectory), groups.byRally["001"])
        assertEquals("第 1 回合 · 编号 001", rallyDisplayLabel(0, "001"))
        assertEquals(81, sample.rallies.first().quality?.score)
        val badRally = trajectory.copy(name = "wrong", rallyId = "999")
        val unassigned = ReportChart("unassigned", null)
        val far = trajectory.copy(name = "far", side = "far", rallyId = "002")
        val single = sample.copy(scope = "near_only", charts = sample.charts + listOf(badRally, unassigned, far))
        val filtered = single.chartGroups()
        assertEquals(12, filtered.total)
        assertEquals(1, filtered.rallyTotal)
        val orphan = filtered.overview.single { it.name == "wrong" }
        assertNull(orphan.rallyId)
        assertEquals("rally", orphan.scope)
        assertTrue(chartAttribution(orphan).contains("回合归属未确认"))
        assertFalse(chartAttribution(orphan).contains("全场"))
        assertTrue(single.hasUnassignedCharts())
    }

    @Test fun twoPublicReferencesOnSameLineAndStructuredEvidenceStaySeparate() {
        val bwf = "https://sfbadminton.tenniscity.org/wp-content/uploads/sites/29/2020/03/bwf_coach_education_coaches_manual_l1-2nd-edition-midres.pdf#page=161"
        val lift = "https://www.badminton.org.au/wp-content/uploads/2022/11/1.-BWF-ST-Teachers-Manual_Inclusivity_ENGLISH.pdf#page=58"
        val answer = "判断依据：存在断拍，不能确认因果关系。下方可回看原片。\n**建议练习**　网前回位。\n参考　[一级教练手册]($bwf)；[挑球教学]($lift)"
        val content = coachText(answer)
        assertEquals(listOf(bwf, lift), content.references.map { it.url })
        assertEquals(listOf("161", "58"), content.references.map { it.page })
        assertTrue(content.body.contains("存在断拍，不能确认因果关系"))
        assertTrue(content.body.contains("建议练习"))
        assertFalse(content.body.contains(bwf))
        assertNull(publicCoachReference("私有", "https://example.invalid/api/v1/media/source"))
        assertNull(publicCoachReference("假站点", bwf.replace("sfbadminton.tenniscity.org", "sfbadminton.tenniscity.org.example.invalid")))
        assertNull(publicCoachReference("带认证", bwf.replace("https://", "https://user@")))
        assertTrue(coachText("参考　未能识别的资料").body.contains("未能识别的资料"))
        val shots = listOf(Shot(100, "near", "吊球", "candidate", "主动"),
            Shot(600, "far", "挑球", "candidate", "被动"), Shot(1200, "near", "杀球", "candidate", "半主动"))
        val a = Evidence("a", "001", "experimental", shots)
        val b = Evidence("b", "002", "experimental", shots.take(2))
        val unknown = Evidence("missing", "999", "experimental", shots)
        val windows = coachReplayWindows(report, CoachAnswer(answer, 2, listOf(a, b, unknown)), 45000)
        assertEquals(listOf(3, 2), windows.map { it.second.shots.size })
        assertEquals(listOf(4000L, 15600L), windows.map { it.second.endMs })
        assertEquals("原片回放 · 2 组，点击下方绿色按钮。", coachReplayGuidance(2, 2, 3))
        assertTrue(coachReplayGuidance(0, 2, 3).contains("暂不可定位"))
        assertTrue(coachReplayGuidance(0, 0, 0).contains("暂无结构化"))
    }

    @Test fun verifiedMappingGapRequiresChoiceAndHitLinksActualTime() {
        val timeline = VideoTimeline("verified", segments = listOf(
            TimelineSegment("001", 2800, 13500, 0, 10700),
            TimelineSegment("002", 15000, 19000, 10700, 14700)))
        assertEquals(TrackSelection.MissingMapping, trackSelection(timeline, VideoTrack.SOURCE, 0))
        assertEquals(TrackSelection.MissingMapping, trackSelection(timeline, VideoTrack.SOURCE, 14000))
        assertEquals(TrackSelection.Linked(2200), trackSelection(timeline, VideoTrack.SOURCE, 5000))
        assertEquals(TrackSelection.Linked(2800), trackSelection(timeline, VideoTrack.ANALYSIS, 0))
        assertEquals(TrackSelection.MissingMapping, trackSelection(timeline, VideoTrack.ANALYSIS, 14700))
        assertEquals(TrackSelection.Independent, trackSelection(null, VideoTrack.SOURCE, 5000))
    }
}
