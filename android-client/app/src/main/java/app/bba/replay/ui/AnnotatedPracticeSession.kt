package app.bba.replay.ui

import androidx.compose.runtime.*
import app.bba.replay.data.*
import kotlinx.coroutines.CancellationException

internal data class PracticeClipKey(
    val bank: String, val question: String, val slot: PracticeSlot, val generation: Int, val reveal: Boolean,
    val personalScope: PersonalTrainingScope? = null,
)
private data class PendingVote(val bank: String, val question: String, val choice: AnnotatedChoice)

internal fun practiceFailure(error: Exception) = when {
    error is ApiFailure && (error.code == "PRACTICE_UNAVAILABLE" || error.status in setOf(404, 405, 501)) ->
        "当前环境的标注题库暂不可用，可继续使用训练自记及原有教学。"
    else -> failureText(error)
}

// One instance belongs to one account's navigation entry. The server remains the score authority.
internal class AnnotatedPracticeSession(private val repository: AnnotatedPracticeRepository) {
    var card by mutableStateOf<AnnotatedScorecard?>(null)
        private set
    var questionId by mutableStateOf<String?>(null)
        private set
    var slot by mutableStateOf(PracticeSlot.A)
        private set
    var watched by mutableStateOf(emptySet<PracticeSlot>())
        private set
    var choice by mutableStateOf<AnnotatedChoice?>(null)
        private set
    var busy by mutableStateOf(false)
        private set
    var error by mutableStateOf<String?>(null)
        private set
    private var generation by mutableIntStateOf(0)
    private var pending by mutableStateOf<PendingVote?>(null)
    private var replayLocked by mutableStateOf(false)
    val question get() = card?.questions?.singleOrNull { it.id == questionId }
    val awaitingConfirmation get() = pending != null
    val canSubmit get() = !busy && question?.result == null && question != null &&
        (pending != null || (watched.size == 2 && choice != null))
    val clipKey: PracticeClipKey? get() {
        val current = question ?: return null
        if (replayLocked) return null
        return PracticeClipKey(requireNotNull(card).bankId, current.id, slot, generation, current.result != null)
    }
    val clipUrl: String? get() {
        val current = question ?: return null
        if (replayLocked) return null
        return if (current.result == null) current.clips.singleOrNull { it.slot == slot }?.url
        else current.result.clips.singleOrNull { it.slot == slot }?.url
    }

    private fun resetSelection(id: String?) {
        questionId = id
        watched = emptySet()
        slot = PracticeSlot.A
        choice = null
        replayLocked = false
        generation++
    }

    private fun accept(updated: AnnotatedScorecard, preferred: String? = questionId) {
        val sameBank = card?.bankId == updated.bankId
        val oldResult = question?.result
        card = updated
        val next = preferred?.takeIf { sameBank && updated.questions.any { q -> q.id == it } }
            ?: updated.questions.firstOrNull { it.result == null }?.id
        if (!sameBank || next != questionId) resetSelection(next)
        if (question?.result != null && oldResult == null) {
            pending = null
            choice = null
            generation++
        }
        if (!sameBank || pending?.question != questionId) pending = null
        replayLocked = false
    }

    suspend fun load() {
        if (busy) return
        busy = true
        error = null
        try { accept(repository.scorecard()) }
        catch (cancelled: CancellationException) { throw cancelled }
        catch (problem: Exception) {
            if (problem is ApiFailure && problem.status in setOf(404, 405, 501)) {
                card = null; pending = null; resetSelection(null)
            }
            error = practiceFailure(problem)
        } finally { busy = false }
    }

    fun selectQuestion(id: String?) {
        if (busy || pending != null || (id != null && card?.questions?.none { it.id == id } != false)) return
        if (id == questionId) return
        error = null
        resetSelection(id)
    }

    fun next() {
        val questions = card?.questions.orEmpty()
        val index = questions.indexOfFirst { it.id == questionId }
        val next = questions.drop(index + 1).firstOrNull { it.result == null }
            ?: questions.firstOrNull { it.result == null }
        selectQuestion(next?.id)
    }

    fun selectSlot(value: PracticeSlot) {
        if (busy || value == slot) return
        slot = value
        generation++
    }

    fun watchedToEnd(key: PracticeClipKey) {
        if (key == clipKey && !key.reveal && question?.result == null) watched = watched + key.slot
    }

    fun choose(value: AnnotatedChoice) {
        if (!busy && pending == null && watched.size == 2 && question?.result == null) choice = value
    }

    // After uncertain delivery, GET first. Only the original bank/question/choice may be retried.
    private suspend fun reconcile(vote: PendingVote): Boolean {
        accept(repository.scorecard(), vote.question)
        if (card?.bankId != vote.bank || questionId != vote.question) {
            pending = null
            error = "题库已更新，请按当前题目继续。"
            return true
        }
        if (question?.result != null) {
            pending = null
            error = null
            return true
        }
        return false
    }

    suspend fun submit() {
        if (!canSubmit) return
        val previous = pending
        val vote = previous ?: PendingVote(requireNotNull(card).bankId, requireNotNull(questionId), requireNotNull(choice))
        pending = vote
        busy = true
        error = null
        var checking = previous != null
        try {
            if (checking) {
                if (reconcile(vote)) return
                checking = false
            }
            val updated = repository.answer(vote.question, vote.choice)
            accept(updated, vote.question)
            if (updated.bankId != vote.bank || questionId != vote.question) {
                pending = null
                error = "题库已更新，请按当前题目继续。"
            } else if (question?.result == null) {
                checking = true
                if (!reconcile(vote)) error = "尚未确认作答结果，可使用原答案重试。"
            }
        } catch (cancelled: CancellationException) { throw cancelled }
        catch (problem: Exception) {
            val server = problem as? ApiFailure
            when {
                server?.code == "PRACTICE_UNAVAILABLE" || (checking && server?.status in setOf(404, 405, 501)) -> {
                    card = null; pending = null; resetSelection(null)
                    error = practiceFailure(problem)
                }
                // A failed status lookup must not trigger another answer or a second lookup.
                checking -> { error = practiceFailure(problem) }
                server?.code == "PREVIEW_REQUIRED" -> {
                    pending = null
                    watched = emptySet()
                    choice = null
                    generation++
                    error = "服务器尚未确认两段预览，请重新播放 A、B 至结尾。"
                }
                server?.status == 401 -> { pending = null; error = practiceFailure(problem) }
                server?.code == "ALREADY_ANSWERED" || server?.status == 404 ||
                    server == null || server.status in setOf(408, 425, 429, 500, 502, 503, 504) -> {
                    try {
                        if (!reconcile(vote)) error = "尚未确认作答结果，可使用原答案重试。"
                    } catch (cancelled: CancellationException) { throw cancelled }
                    catch (refresh: Exception) {
                        if (refresh is ApiFailure && refresh.status in setOf(404, 405, 501)) {
                            card = null; pending = null; resetSelection(null)
                        }
                        error = practiceFailure(refresh)
                    }
                }
                else -> { pending = null; error = practiceFailure(problem) }
            }
        } finally { busy = false }
    }

    suspend fun replayRequiresAnswer(key: PracticeClipKey) {
        if (key != clipKey || !key.reveal || busy) return
        replayLocked = true
        busy = true
        try {
            val latest = repository.scorecard()
            accept(latest)
            if (question?.result == null) {
                resetSelection(questionId)
                error = "完整片段尚未解锁，请重新观看预览并作答。"
            } else {
                replayLocked = true
                error = "完整片段暂不可用，可刷新题库后重试。"
            }
        } catch (cancelled: CancellationException) { throw cancelled }
        catch (problem: Exception) { error = practiceFailure(problem) }
        finally { busy = false }
    }
}
