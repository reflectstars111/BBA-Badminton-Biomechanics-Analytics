package app.bba.replay.data

import app.bba.replay.player.sourceMs
import com.squareup.moshi.Json

internal enum class ReviewOp(val wire: String, val label: String) {
    CONFIRM("confirm", "确认或修改"), ADD("add", "补拍"), PRESSURE("pressure", "仅标拍后主动权"),
    EXCLUDE("exclude", "排除该拍"), UNDO("undo", "撤销上次复核"),
}

internal val reviewStrokes = listOf("吊球", "高远球", "网前小球", "平抽", "挑球", "杀球", "扑球", "推球", "挡小球", "发球", "无法判定")
internal val reviewPressures = listOf("未标注", "近端主动", "远端主动", "均势", "无法判断")

data class ReviewAction(
    val revision: Int,
    val op: String,
    @param:Json(name = "rally_id") val rallyId: String? = null,
    val frame: Long? = null,
    val side: String? = null,
    val stroke: String? = null,
    val pressure: String? = null,
)

interface ReportReviewRepository {
    suspend fun review(report: ReplayReport, action: ReviewAction): ReplayReport
}

internal fun Rally.reviewFrameCount(): Long? {
    val start = startFrame ?: return null
    val end = endFrame ?: return null
    return (end - start).takeIf { start >= 0 && end > start }
}

internal fun ReplayReport.reviewRally(id: String?): Rally? = rallies.singleOrNull {
    it.id == id && it.id.isNotBlank() && it.startMs >= 0 && it.durationMs > 0 && it.reviewFrameCount() != null && it.events != null
}

internal fun ReplayReport.reviewShot(rallyId: String?, frame: Long?): Shot? {
    val rally = reviewRally(rallyId) ?: return null
    val at = frame?.takeIf { it in 0 until requireNotNull(rally.reviewFrameCount()) } ?: return null
    return rally.events?.singleOrNull { it.frame == at }
        ?.takeIf { sourceMs(rally.startMs, it.offsetMs, rally.durationMs) != null }
}

internal fun ReplayReport.canAddShot(id: String): Boolean {
    val rally = reviewRally(id) ?: return false
    val frames = requireNotNull(rally.events).map(Shot::frame)
    return frames.all { it != null && it in 0 until requireNotNull(rally.reviewFrameCount()) } && frames.distinct().size == frames.size
}

internal data class ReviewDraft(
    val op: ReviewOp,
    val rallyId: String? = null,
    val targetFrame: Long? = null,
    val frameInput: String = "",
    val side: String? = null,
    val stroke: String? = null,
    val pressure: String? = null,
) {
    fun check(report: ReplayReport): ReviewCheck {
        if (report.revision < 1) return ReviewCheck(issue = "报告版本不可用。")
        if (op == ReviewOp.UNDO) return ReviewCheck(ReviewAction(report.revision, op.wire))
        val rally = report.reviewRally(rallyId) ?: return ReviewCheck(issue = "该回合缺少可靠帧边界或原始事件。")
        val frame = (if (op == ReviewOp.ADD) frameInput.toLongOrNull() else targetFrame)
            ?.takeIf { it in 0 until requireNotNull(rally.reviewFrameCount()) }
            ?: return ReviewCheck(issue = "请输入有效的回合内帧号。")
        val events = requireNotNull(rally.events)
        if (op == ReviewOp.ADD) {
            if (!report.canAddShot(rally.id)) return ReviewCheck(issue = "部分原始击球缺少可靠帧号，暂不能补拍。")
            if (events.any { it.frame == frame }) return ReviewCheck(issue = "该帧已有击球，请选择空帧。")
        } else if (report.reviewShot(rally.id, frame) == null) {
            return ReviewCheck(issue = "该拍已移除或帧号不可核对，请重新选择。")
        }
        if (op == ReviewOp.EXCLUDE) return ReviewCheck(ReviewAction(report.revision, op.wire, rally.id, frame))
        val marked = pressure?.takeIf { it in reviewPressures } ?: return ReviewCheck(issue = "请选择拍后主动权。")
        if (op == ReviewOp.PRESSURE) return ReviewCheck(ReviewAction(report.revision, op.wire, rally.id, frame, pressure = marked))
        val playerSide = side?.takeIf { it in report.availableSides() } ?: return ReviewCheck(issue = "请选择当前分析范围内的场地端。")
        val label = stroke?.takeIf { it in reviewStrokes } ?: return ReviewCheck(issue = "请选择球种，无法确定时选择无法判定。")
        if (label == "发球" && (events.any { it.frame == null || it.frame < frame }))
            return ReviewCheck(issue = "发球须位于可核对的回合首拍。")
        val first = events.filter { it.frame != null }.minByOrNull { requireNotNull(it.frame) }
        if (op == ReviewOp.ADD && first?.stroke == "发球" && frame < requireNotNull(first.frame))
            return ReviewCheck(issue = "请先复核原首拍的发球标签。")
        return ReviewCheck(ReviewAction(report.revision, op.wire, rally.id, frame, playerSide, label, marked))
    }

    companion object {
        fun existing(report: ReplayReport, rallyId: String, frame: Long): ReviewDraft? =
            report.reviewShot(rallyId, frame)?.let { shot -> ReviewDraft(ReviewOp.CONFIRM, rallyId, frame,
                side = shot.side?.takeIf { it in report.availableSides() }, stroke = shot.stroke?.takeIf { it in reviewStrokes },
                pressure = shot.pressure?.takeIf { it in reviewPressures }) }

        fun add(report: ReplayReport, rallyId: String): ReviewDraft? = ReviewDraft(ReviewOp.ADD, rallyId,
            pressure = "未标注").takeIf { report.canAddShot(rallyId) }
    }
}

internal data class ReviewCheck(val action: ReviewAction? = null, val issue: String? = null)
