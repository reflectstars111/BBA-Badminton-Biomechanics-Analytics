package app.bba.replay.ui

import app.bba.replay.data.CourtPreview
import org.junit.Assert.*
import org.junit.Test

class CaptureCheckPresentationTest {
    private fun preview(summary: String?, warnings: List<String>, frame: Int = 20) =
        CourtPreview("upload", "preview", frame = frame, width = 1280, height = 720,
            mediaUrl = "media", captureCheck = summary, reference = null, warnings = warnings)

    @Test fun headingIsRemovedWithoutChangingMeasurementsOrUnknownText() {
        val metrics = "1280 × 720，30.0 fps，抽取 12 帧。亮度中位数 108/255，清晰度参考值 42。"
        val summary = captureCheckPresentation(preview("**试拍自检**　试拍自检：$metrics", emptyList()), true)
        assertEquals(metrics, summary.summary)
        assertTrue(summary.suggestions.isEmpty())
        assertNull(captureCheckPresentation(preview("**试拍自检**", emptyList()), true).summary)
        assertEquals("未知补充说明 **保留**", captureCheckPresentation(preview("未知补充说明 **保留**", emptyList()), true).summary)
    }

    @Test fun suggestionsStayNonBlockingAndIdentifyDisplayedFrame() {
        val saved = preview("**试拍自检**　采样说明", listOf("请检查底线", " ", "亮度较低，建议补光"), frame = 20)
        val usable = captureCheckPresentation(saved, true)
        assertEquals("拍摄建议，可继续标定", usable.suggestionLabel)
        assertEquals("对应代表帧 20", usable.frameLabel)
        assertEquals(listOf("请检查底线", "亮度较低，建议补光"), usable.suggestions)
        val unavailable = captureCheckPresentation(saved, false)
        assertEquals("拍摄建议", unavailable.suggestionLabel)
        assertFalse(unavailable.canContinue)
        assertEquals(usable.suggestions, unavailable.suggestions)
        assertEquals(usable.frameLabel, unavailable.frameLabel)
    }
}
