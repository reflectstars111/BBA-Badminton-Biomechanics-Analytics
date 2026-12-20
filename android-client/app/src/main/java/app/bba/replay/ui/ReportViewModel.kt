package app.bba.replay.ui

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import app.bba.replay.data.*
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Job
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
)

internal class ReportViewModel(private val id: String, private val repository: ReportRepository) : ViewModel() {
    private val mutable = MutableStateFlow(ReportState())
    val state = mutable.asStateFlow()
    private var loadJob: Job? = null
    private var activeQuestion: Job? = null
    private var nextTurn = 0L

    init { refresh() }

    fun refresh() {
        if (loadJob?.isActive == true) return
        activeQuestion?.cancel()
        mutable.update { current ->
            current.copy(loading = true, error = null, retryAllowed = true, unavailable = false, turns = current.turns.map {
                if (it.waiting) it.copy(waiting = false, error = "已取消，可重新发送。") else it
            })
        }
        loadJob = viewModelScope.launch {
            try {
                val report = repository.report(id)
                mutable.update {
                    it.copy(report = report, loading = false,
                        turns = it.turns.takeIf { _ -> it.report?.revision == report.revision && it.report.scope == report.scope }.orEmpty())
                }
            } catch (cancelled: CancellationException) {
                throw cancelled
            } catch (error: Exception) {
                val unavailable = error is ApiFailure && error.status in setOf(403, 404, 410)
                val retryAllowed = !unavailable && (error !is ApiFailure || error.retryable != false)
                mutable.update { it.copy(loading = false, error = failureText(error), retryAllowed = retryAllowed,
                    unavailable = unavailable, report = it.report.takeUnless { unavailable },
                    turns = if (unavailable) emptyList() else it.turns) }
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
        if (report.localDemo || report.usesSingleSideSummary() || current.loading || current.turns.any(CoachTurn::waiting) || turn.side !in report.availableSides()) return
        mutable.update { state ->
            state.copy(turns = if (retry) state.turns.map { if (it.id == turn.id) turn else it } else state.turns + turn)
        }
        activeQuestion = viewModelScope.launch {
            val result = try {
                turn.copy(waiting = false, answer = repository.ask(report, turn.side, turn.question))
            } catch (cancelled: CancellationException) {
                throw cancelled
            } catch (error: Exception) {
                turn.copy(waiting = false, error = failureText(error))
            }
            mutable.update { state ->
                if (state.report?.revision != report.revision) state else
                    state.copy(turns = state.turns.map { if (it.id == turn.id && it.waiting) result else it })
            }
        }
    }
}

internal fun validQuestion(text: String) = text.codePointCount(0, text.length) in 1..500
