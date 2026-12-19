package app.bba.replay

import androidx.compose.ui.test.*
import androidx.compose.ui.test.junit4.createAndroidComposeRule
import androidx.test.ext.junit.runners.AndroidJUnit4
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith

@RunWith(AndroidJUnit4::class)
class MockPlaybackTest {
    @get:Rule val compose = createAndroidComposeRule<MainActivity>()

    @OptIn(ExperimentalTestApi::class)
    @Test fun coachPlaysGroupAndEachShotPauses() {
        compose.onNodeWithText("我的").performClick()
        compose.onNodeWithText("HTTP Mock 本机模拟").performClick()
        compose.onNodeWithText("查看示例报告").performClick()
        compose.waitUntilExactlyOneExists(hasTestTag("video-rendered"), 45_000)
        compose.onNodeWithText("收起视频").performClick()
        compose.onNodeWithText("展开视频").assertIsDisplayed()
        compose.onNodeWithText("AI 教练").performClick()
        compose.onNodeWithText("吊球后为什么转为被动？").performClick()
        val firstTurn = hasAnyAncestor(hasTestTag("coach-turn-1"))
        val firstGroup = hasText("回放第1组三拍") and firstTurn
        compose.waitUntilExactlyOneExists(firstGroup, 15_000)
        compose.onNode(firstGroup).performScrollTo().performClick()
        assertPausedAt("0:04.400")
        listOf("0:03.000", "0:03.600", "0:04.400").forEachIndexed { index, timestamp ->
            compose.onNode(hasTestTag("shot-${index + 1}") and firstTurn).performScrollTo().performClick()
            assertPausedAt(timestamp)
        }
        compose.onNodeWithText("全屏").performClick()
        compose.waitUntilExactlyOneExists(hasText("退出全屏"), 10_000)
        assertPausedAt("0:04.400")
        compose.onNodeWithText("退出全屏").performClick()
        compose.waitUntilExactlyOneExists(hasText("AI 教练"), 10_000)
        compose.onNodeWithTag("coach-list").performScrollToNode(hasText("这场比赛怎么练？"))
        compose.onNodeWithText("这场比赛怎么练？").performScrollTo().performClick()
        val latestTurn = hasAnyAncestor(hasTestTag("coach-turn-2"))
        compose.waitUntilExactlyOneExists(hasText("暂无可回看的证据。") and latestTurn, 15_000)
        compose.onNode(hasText("回放第1组三拍") and latestTurn).assertDoesNotExist()
    }

    @OptIn(ExperimentalTestApi::class)
    private fun assertPausedAt(timestamp: String) {
        val position = hasTestTag("video-position") and hasText(timestamp)
        compose.waitUntilExactlyOneExists(position, 20_000)
        compose.onNodeWithText("播放").assertIsDisplayed()
        compose.onNode(position).assertIsDisplayed()
    }
}
