package app.bba.replay.ui

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import app.bba.replay.data.CoachAnswer
import app.bba.replay.data.ReplayReport
import app.bba.replay.data.ReportRepository
import app.bba.replay.data.failureText
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Job
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

internal const val DROP_QUESTION = "吊球后为什么转为被动？"
internal const val TRAINING_QUESTION = "这场比赛怎么练？"

internal data class ReportState(
    val report: ReplayReport? = null,
    val loading: Boolean = true,
    val error: String? = null,
    val question: String? = null,
    val asking: Boolean = false,
    val answer: CoachAnswer? = null,
    val answerError: String? = null,
)

internal class ReportViewModel(private val id: String, private val repository: ReportRepository) : ViewModel() {
    private val mutable = MutableStateFlow(ReportState())
    val state = mutable.asStateFlow()
    private var loadJob: Job? = null
    private var questionJob: Job? = null

    init { refresh() }

    fun refresh() {
        if (loadJob?.isActive == true) return
        questionJob?.cancel()
        mutable.update { ReportState(report = it.report) }
        loadJob = viewModelScope.launch {
            try {
                val report = repository.report(id)
                mutable.value = ReportState(report = report, loading = false)
            } catch (cancelled: CancellationException) {
                throw cancelled
            } catch (error: Exception) {
                mutable.update { it.copy(loading = false, error = failureText(error)) }
            }
        }
    }

    fun ask(query: String) {
        val current = mutable.value
        val report = current.report ?: return
        if (current.loading) return
        questionJob?.cancel()
        mutable.update { it.copy(question = query, asking = true, answer = null, answerError = null) }
        questionJob = viewModelScope.launch {
            try {
                val side = if (report.scope == "far_only") "far" else "near"
                val answer = repository.ask(report, side, query)
                mutable.update { it.copy(asking = false, answer = answer) }
            } catch (cancelled: CancellationException) {
                throw cancelled
            } catch (error: Exception) {
                mutable.update { it.copy(asking = false, answerError = failureText(error)) }
            }
        }
    }
}
