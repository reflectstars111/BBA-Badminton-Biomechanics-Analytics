package app.bba.replay.ui

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import app.bba.replay.data.*
import app.bba.replay.BuildConfig
import app.bba.replay.player.ReplayBookmark
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

internal const val DROP_QUESTION = "吊球后为什么转为被动？"
internal const val TRAINING_QUESTION = "这场比赛怎么练？"
internal const val TURN_QUESTION = "这场比赛的攻防转折表现如何？"

internal data class CoachTurn(
    val id: Long, val side: String, val question: String,
    val waiting: Boolean = true, val answer: CoachAnswer? = null, val error: String? = null,
)

internal data class ReportState(
    val report: ReplayReport? = null,
    val loading: Boolean = true,
    val error: String? = null,
    val turns: List<CoachTurn> = emptyList(),
    val retryAllowed: Boolean = true,
    val unavailable: Boolean = false,
    val update: ReportUpdate? = null,
    val review: ReviewEditor? = null,
    val reviewing: Boolean = false,
    val reviewCheckRequired: Boolean = false,
    val reviewMinimumRevision: Long? = null,
    val reviewUnavailable: String? = null,
    val reviewNotice: String? = null,
)

internal enum class ReportUpdateKind { REFRESH, MEDIA, REVIEW, REVIEW_CHECK }
internal data class ReportUpdate(val sequence: Long, val kind: ReportUpdateKind,
    val bookmark: ReplayBookmark? = null, val expiredAddress: String? = null)

internal data class ReviewEditor(val draft: ReviewDraft, val previewOnly: Boolean,
    val confirming: Boolean = false, val needsCheck: Boolean = false,
    val message: String? = null)

internal class ReportViewModel(private val id: String, private val repository: ReportRepository,
    private val mode: RunMode = RunMode.TEST, private val testScope: CoroutineScope? = null) : ViewModel() {
    private val mutable = MutableStateFlow(ReportState())
    val state = mutable.asStateFlow()
    private var loadJob: Job? = null
    private var activeQuestion: Job? = null
    private var nextTurn = 0L
    private var nextUpdate = 0L
    private val tasks get() = testScope ?: viewModelScope

    init { refresh() }

    fun refresh() { startLoad(ReportUpdateKind.REFRESH) }

    fun refreshMedia(bookmark: ReplayBookmark, expiredAddress: String): Boolean =
        mode.isReal && mutable.value.report != null && !mutable.value.loading &&
            startLoad(ReportUpdateKind.MEDIA, bookmark, expiredAddress)

    fun checkReview(bookmark: ReplayBookmark): Boolean = mutable.value.reviewCheckRequired &&
        startLoad(ReportUpdateKind.REVIEW_CHECK, bookmark)

    private fun startLoad(kind: ReportUpdateKind, bookmark: ReplayBookmark? = null, expiredAddress: String? = null): Boolean {
        if (loadJob?.isActive == true || mutable.value.reviewing ||
            (mutable.value.review != null && kind != ReportUpdateKind.REVIEW_CHECK)) return false
        activeQuestion?.cancel()
        mutable.update { current ->
            current.copy(loading = true, error = null, retryAllowed = true, unavailable = false, turns = current.turns.map {
                if (it.waiting) it.copy(waiting = false, error = "已取消，可重新发送。") else it
            })
        }
        loadJob = tasks.launch { loadReport(kind, bookmark, expiredAddress) }
        return true
    }

    private suspend fun loadReport(kind: ReportUpdateKind, bookmark: ReplayBookmark?, expiredAddress: String? = null) {
        try {
            val report = repository.report(id)
            kotlinx.coroutines.currentCoroutineContext().ensureActive()
            val before = mutable.value.report
            if (report.id != id || report.revision < 1 || (before != null && report.revision < before.revision)) throw ProtocolFailure()
            mutable.update { state ->
                val tooOld = state.reviewMinimumRevision?.let { minimum -> report.revision < minimum } == true
                val editor = if (state.reviewCheckRequired) state.review?.let {
                    it.copy(confirming = false, needsCheck = tooOld, message = if (tooOld)
                        "服务端报告尚未更新，请刷新后再核对。" else "已刷新报告，请核对当前拍次与输入后重新确认。")
                } else state.review
                state.copy(report = report, loading = false, error = null, unavailable = false,
                    turns = state.turns.takeIf { before?.revision == report.revision && before.scope == report.scope }.orEmpty(),
                    update = ReportUpdate(++nextUpdate, kind, bookmark, expiredAddress), review = editor,
                    reviewCheckRequired = state.reviewCheckRequired && tooOld,
                    reviewMinimumRevision = state.reviewMinimumRevision.takeIf { tooOld })
            }
        } catch (cancelled: CancellationException) {
            throw cancelled
        } catch (error: Exception) {
            val unavailable = error is ApiFailure && error.status in setOf(403, 404, 410)
            val retryAllowed = !unavailable && (error !is ApiFailure || error.retryable != false)
            mutable.update { state -> state.copy(loading = false, error = failureText(error), retryAllowed = retryAllowed,
                unavailable = unavailable, report = state.report.takeUnless { unavailable },
                turns = if (unavailable) emptyList() else state.turns,
                review = if (unavailable) null else state.review?.let {
                    if (kind == ReportUpdateKind.REVIEW_CHECK) it.copy(needsCheck = true, confirming = false,
                        message = "暂未取得新版报告。${failureText(error)}") else it
                }) }
        }
    }

    fun openReview(op: ReviewOp, rallyId: String? = null, frame: Long? = null) {
        val state = mutable.value
        val report = state.report ?: return
        val preview = BuildConfig.DEBUG && mode == RunMode.OFFLINE_DEMO && report.localDemo && report.scope == "dual_side"
        if (state.loading || state.reviewing || state.review != null || state.reviewUnavailable != null || state.reviewCheckRequired ||
            (!preview && (!mode.isReal || report.localDemo || repository !is ReportReviewRepository))) return
        val draft = when (op) {
            ReviewOp.CONFIRM -> ReviewDraft.existing(report, rallyId ?: return, frame ?: return)
            ReviewOp.ADD -> ReviewDraft.add(report, rallyId ?: return)
            ReviewOp.UNDO -> ReviewDraft(ReviewOp.UNDO)
            else -> null
        } ?: return
        mutable.update { it.copy(review = ReviewEditor(draft, preview), reviewNotice = null) }
    }

    fun editReview(draft: ReviewDraft) = mutable.update { state ->
        val editor = state.review ?: return@update state
        if (state.reviewing || state.loading || editor.confirming) state
        else state.copy(review = editor.copy(draft = draft))
    }

    fun confirmReview(value: Boolean) = mutable.update { state ->
        val editor = state.review ?: return@update state
        val report = state.report ?: return@update state
        if (state.loading || state.reviewing || editor.needsCheck || state.reviewUnavailable != null || state.reviewCheckRequired) state
        else if (value && editor.draft.check(report).action == null) state
        else state.copy(review = editor.copy(confirming = value))
    }

    fun closeReview() = mutable.update { if (it.reviewing || it.loading) it else it.copy(review = null) }

    fun submitReview(bookmark: ReplayBookmark) {
        val state = mutable.value
        val editor = state.review ?: return
        val report = state.report ?: return
        if (state.loading || state.reviewing || !editor.confirming || editor.needsCheck || state.reviewUnavailable != null || state.reviewCheckRequired) return
        val action = editor.draft.check(report).action ?: return
        if (editor.previewOnly) { mutable.update { it.copy(review = null) }; return }
        val writer = repository as? ReportReviewRepository ?: return
        if (!mode.isReal || report.localDemo) return
        activeQuestion?.cancel()
        mutable.update { current -> current.copy(reviewing = true, review = editor.copy(confirming = false, message = null),
            turns = current.turns.map { if (it.waiting) it.copy(waiting = false, error = "已取消，可重新发送。") else it }) }
        tasks.launch {
            try {
                val updated = writer.review(report, action)
                ensureActive()
                if (updated.id != report.id || updated.revision.toLong() != report.revision.toLong() + 1) throw RevisionFailure()
                mutable.update { it.copy(report = updated, turns = emptyList(), review = null, error = null,
                    update = ReportUpdate(++nextUpdate, ReportUpdateKind.REVIEW, bookmark),
                    reviewNotice = "复核已保存，报告数据已更新。分析成片和既有图表沿用服务端返回的资源。") }
            } catch (cancelled: CancellationException) {
                throw cancelled
            } catch (error: Exception) {
                when {
                    error is ApiFailure && error.status == 409 && error.code == "REVISION_CONFLICT" -> {
                        mutable.update { it.copy(loading = true, reviewCheckRequired = true,
                            reviewMinimumRevision = report.revision.toLong() + 1,
                            review = it.review?.copy(needsCheck = true, message = "复核版本冲突，正在刷新报告。")) }
                        loadReport(ReportUpdateKind.REVIEW_CHECK, bookmark)
                    }
                    error is ApiFailure && error.status == 422 && error.code == "INVALID_ACTION" -> {
                        val message = if (action.op == "undo") "可能没有可撤销的复核记录或记录已变化。${failureText(error)}"
                            else failureText(error)
                        mutable.update { it.copy(review = it.review?.copy(message = message)) }
                    }
                    error is ApiFailure && (error.status in setOf(401, 403, 404, 405, 410, 501) || error.code == "REPORT_UNAVAILABLE") -> {
                        val message = failureText(error) + " 可继续浏览已取得的报告。"
                        mutable.update { it.copy(reviewUnavailable = message, review = it.review?.copy(message = message)) }
                    }
                    else -> mutable.update { it.copy(reviewCheckRequired = true, reviewMinimumRevision = null,
                        review = it.review?.copy(needsCheck = true,
                        message = "写入结果尚未确认，请先刷新报告核对。${failureText(error)}")) }
                }
            } finally {
                mutable.update { it.copy(reviewing = false) }
            }
        }
    }

    fun ask(side: String, query: String) {
        val text = query.trim()
        if (!validQuestion(text)) return
        send(CoachTurn(++nextTurn, side, text), retry = false)
    }

    fun retry(turn: CoachTurn) = send(turn.copy(waiting = true, answer = null, error = null), retry = true)

    fun changeSide() {
        activeQuestion?.cancel()
        mutable.update { current ->
            current.copy(turns = current.turns.map {
                if (it.waiting) it.copy(waiting = false, error = "已切换场地端，可重新发送。") else it
            })
        }
    }

    private fun send(turn: CoachTurn, retry: Boolean) {
        val current = mutable.value
        val report = current.report ?: return
        if (report.localDemo || report.usesSingleSideSummary() || current.loading || current.reviewing || current.review != null ||
            current.turns.any(CoachTurn::waiting) || turn.side !in report.availableSides()) return
        mutable.update { state ->
            state.copy(turns = if (retry) state.turns.map { if (it.id == turn.id) turn else it } else state.turns + turn)
        }
        activeQuestion = tasks.launch {
            val result = try {
                turn.copy(waiting = false, answer = repository.ask(report, turn.side, turn.question))
            } catch (cancelled: CancellationException) {
                throw cancelled
            } catch (error: Exception) {
                turn.copy(waiting = false, error = failureText(error))
            }
            mutable.update { state ->
                if (state.report?.revision != report.revision || state.report.scope != report.scope || state.reviewing) state else
                    state.copy(turns = state.turns.map { if (it.id == turn.id && it.waiting) result else it })
            }
        }
    }
}

internal fun validQuestion(text: String) = text.codePointCount(0, text.length) in 1..500
