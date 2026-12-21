package app.bba.replay.ui

import androidx.compose.runtime.*
import app.bba.replay.data.*
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.ensureActive

private data class PersonalPending(val scope: PersonalTrainingScope, val bank: String, val question: String, val choice: PersonalChoice)

internal fun personalFailure(problem: Exception): String = when {
    problem is ApiFailure && problem.code == "TRAINING_CHANGED" -> "报告或站位映射已更新，请重新核对练习。"
    problem is ApiFailure && problem.code == "MAPPING_LOCKED" -> "当前比赛的身份映射为只读。"
    problem is ApiFailure && problem.code == "INVALID_PLAYERS" -> "请输入两个不同且不超过 40 字的昵称。"
    problem is ApiFailure && problem.code == "INVALID_RALLY" -> "回合编号已失效，请核对最新站位。"
    problem is ApiFailure && problem.status in setOf(404, 405, 501) -> "当前环境或报告的个人比赛训练暂不可用。"
    else -> failureText(problem)
}

// Scoped to the current authenticated report composition. Only server responses set the score.
internal class PersonalTrainingSession(private val repository: PersonalTrainingRepository, main: String) {
    val singleScope = PersonalTrainingScope(main)
    var scope by mutableStateOf(singleScope)
        private set
    var data by mutableStateOf<PersonalTraining?>(null)
        private set
    var single by mutableStateOf<PersonalTraining?>(null)
        private set
    var questionId by mutableStateOf<String?>(null)
        private set
    var slot by mutableStateOf(PracticeSlot.A)
        private set
    var watched by mutableStateOf(emptySet<PracticeSlot>())
        private set
    var choice by mutableStateOf<PersonalChoice?>(null)
        private set
    var loading by mutableStateOf(false)
        private set
    var writing by mutableStateOf(false)
        private set
    var error by mutableStateOf<String?>(null)
        private set
    var started by mutableStateOf(false)
        private set
    private var generation by mutableIntStateOf(0)
    private var requestGeneration = 0
    private var pending by mutableStateOf<PersonalPending?>(null)
    private var replayLocked by mutableStateOf(false)
    private var mappingLocked by mutableStateOf(false)

    val busy get() = loading || writing
    val awaitingConfirmation get() = pending != null
    val question get() = data?.questions?.singleOrNull { it.id == questionId }
    val canSwitch get() = !writing && pending == null
    val canEdit get() = !busy && !awaitingConfirmation && scope == singleScope && !mappingLocked && data?.editable == true
    val canSubmit get() = !busy && data?.bankId?.isNotBlank() == true && question != null && question?.result == null &&
        (pending != null || (watched == scope.slots && choice in scope.choices))
    val clipKey get(): PracticeClipKey? {
        val current = question ?: return null
        if (!started || replayLocked) return null
        return PracticeClipKey(requireNotNull(data).bankId, current.id, slot, generation, current.result != null, scope)
    }
    val clipUrl get(): String? {
        val current = question ?: return null
        if (clipKey == null) return null
        return if (current.result == null) current.clips.singleOrNull { it.slot == slot }?.url
        else current.result.clips.singleOrNull { it.slot == slot }?.url
    }

    private fun resetQuestion(id: String?) {
        questionId = id
        slot = PracticeSlot.A
        watched = emptySet()
        choice = null
        replayLocked = false
        generation++
    }

    private fun dropTraining() {
        data = null
        pending = null
        started = false
        resetQuestion(null)
    }

    private fun accept(value: PersonalTraining, preferred: String? = questionId) {
        if (!value.matches(scope)) throw ProtocolFailure()
        val old = data
        val sameBank = old != null && old.bankId == value.bankId && old.settings.sameVersion(value.settings) &&
            old.peer?.revision == value.peer?.revision && old.peer?.profileVersion == value.peer?.profileVersion
        val hadResult = question?.result != null
        data = value
        if (scope == singleScope) single = value
        else if (single?.settings?.sameVersion(value.settings) == false) single = null
        val next = preferred?.takeIf { sameBank && value.questions.any { q -> q.id == it } }
            ?: value.questions.firstOrNull { it.result == null }?.id
        if (!sameBank || next != questionId) {
            pending = null
            resetQuestion(next)
        }
        if (question?.result != null) {
            pending = null
            choice = null
            if (!hadResult) generation++
        }
        replayLocked = false
    }

    suspend fun load(target: PersonalTrainingScope = scope) {
        if (writing || pending != null || target.main != singleScope.main) return
        val request = ++requestGeneration
        if (target != scope) {
            scope = target
            dropTraining()
        }
        loading = true
        error = null
        try {
            val value = repository.get(target)
            currentCoroutineContext().ensureActive()
            if (request == requestGeneration && scope == target) accept(value)
        } catch (cancelled: CancellationException) { throw cancelled }
        catch (problem: Exception) {
            if (request == requestGeneration) {
                if (problem is ApiFailure && problem.status in setOf(404, 405, 501)) dropTraining()
                error = personalFailure(problem)
            }
        } finally {
            if (request == requestGeneration) loading = false
        }
    }

    fun start() {
        if (!busy && data?.questions?.isNotEmpty() == true) started = true
    }

    fun selectQuestion(id: String?) {
        if (busy || pending != null || (id != null && data?.questions?.none { it.id == id } != false)) return
        started = true
        if (questionId != id) resetQuestion(id)
    }

    fun next() {
        val questions = data?.questions.orEmpty()
        val index = questions.indexOfFirst { it.id == questionId }
        selectQuestion((questions.drop(index + 1).firstOrNull { it.result == null }
            ?: questions.firstOrNull { it.result == null })?.id)
    }

    fun selectSlot(value: PracticeSlot) {
        if (busy || value !in scope.slots || value == slot) return
        slot = value
        generation++
    }

    fun watchedToEnd(key: PracticeClipKey) {
        if (key == clipKey && !key.reveal) watched = watched + key.slot
    }

    fun choose(value: PersonalChoice) {
        if (!busy && pending == null && watched == scope.slots && question?.result == null && value in scope.choices)
            choice = value
    }

    private suspend fun reconcile(vote: PersonalPending): Boolean {
        accept(repository.get(vote.scope), vote.question)
        if (scope != vote.scope || data?.bankId != vote.bank || questionId != vote.question) {
            pending = null
            error = "练习已更新，请使用最新题目。"
            return true
        }
        if (question?.result != null) {
            pending = null
            error = null
            return true
        }
        return false
    }

    private suspend fun reloadChanged(message: String) {
        dropTraining()
        single = null
        try {
            accept(repository.get(scope))
            error = message
        } catch (cancelled: CancellationException) { throw cancelled }
        catch (problem: Exception) { error = "$message ${personalFailure(problem)}" }
    }

    suspend fun submit() {
        if (!canSubmit) return
        val previous = pending
        val vote = previous ?: PersonalPending(scope, requireNotNull(data).bankId, requireNotNull(questionId), requireNotNull(choice))
        pending = vote
        writing = true
        error = null
        var checking = previous != null
        try {
            if (checking) {
                if (reconcile(vote)) return
                checking = false
            }
            accept(repository.answer(vote.scope, vote.question, vote.choice), vote.question)
            if (data?.bankId != vote.bank || questionId != vote.question) {
                pending = null
                error = "练习已更新，请使用最新题目。"
            } else if (question?.result == null) {
                checking = true
                if (!reconcile(vote)) error = "作答尚未确认，可核对并重试原选项。"
            }
        } catch (cancelled: CancellationException) { throw cancelled }
        catch (problem: Exception) {
            val failure = problem as? ApiFailure
            when {
                failure?.code == "TRAINING_CHANGED" || failure?.status == 404 ->
                    reloadChanged("报告、站位或题目已变化，旧答案已清除。")
                checking -> error = personalFailure(problem)
                failure?.code == "PREVIEW_REQUIRED" -> {
                    pending = null; watched = emptySet(); choice = null; generation++
                    error = "服务器尚未确认预览，请重新播放所需片段至结尾。"
                }
                failure?.status == 401 -> { pending = null; error = personalFailure(problem) }
                failure == null || failure.code == "ALREADY_ANSWERED" ||
                    failure.status in setOf(408, 425, 429, 500, 502, 503, 504) -> {
                    try {
                        if (!reconcile(vote)) error = "作答尚未确认，可核对并重试原选项。"
                    } catch (cancelled: CancellationException) { throw cancelled }
                    catch (read: Exception) {
                        if (read is ApiFailure && (read.code == "TRAINING_CHANGED" || read.status == 404)) {
                            dropTraining(); single = null
                        }
                        error = personalFailure(read)
                    }
                }
                else -> { pending = null; error = personalFailure(problem) }
            }
        } finally { writing = false }
    }

    suspend fun mediaProblem(key: PracticeClipKey, code: String?, status: Int?) {
        if (busy || key != clipKey) return
        if (code != "ANSWER_REQUIRED" && code != "TRAINING_CHANGED" && status != 404) return
        writing = true
        try {
            if (code == "ANSWER_REQUIRED") {
                replayLocked = true
                try {
                    accept(repository.get(scope))
                    if (question?.result == null) {
                        resetQuestion(questionId)
                        error = "完整片段尚未解锁，请重新观看预览并作答。"
                    } else {
                        replayLocked = true
                        error = "完整片段暂不可用，请刷新练习。"
                    }
                } catch (cancelled: CancellationException) { throw cancelled }
                catch (problem: Exception) { error = personalFailure(problem) }
            } else reloadChanged("题目已变化，请按最新练习继续。")
        } finally { writing = false }
    }

    // Called only by the explicit confirmation action. Keep the original versions in the PUT.
    // Returns true when the editor should close and use a newly read state.
    suspend fun saveIdentity(original: IdentityEdit, draft: IdentityEdit): Boolean {
        if (!canEdit) return false
        val current = requireNotNull(data)
        val desired = draft.normalized()
        if (!original.sameVersion(current.settings) || !original.sameSettings(current.settings) ||
            !desired.sameVersion(original)) {
            error = "设置已更新，请重新打开编辑页。"
            return true
        }
        if (original.sameSettings(desired)) return true
        desired.problem(current.rallyIds)?.let { error = it; return false }
        writing = true
        error = null
        try {
            val updated = repository.edit(singleScope.main, desired)
            dropTraining(); single = null
            accept(updated)
            error = if (updated.settings.sameSettings(desired)) "已保存，训练已重新计算。"
                else "服务器设置已变化，请重新核对。"
            return true
        } catch (cancelled: CancellationException) { throw cancelled }
        catch (problem: Exception) {
            val failure = problem as? ApiFailure
            if (failure?.code in setOf("INVALID_PLAYERS", "INVALID_RALLY")) {
                error = personalFailure(problem)
                return false
            }
            if (failure?.status == 401) { error = personalFailure(problem); return true }
            if (failure?.code == "MAPPING_LOCKED") mappingLocked = true
            // The write may have committed. Read the current settings without re-sending the draft.
            dropTraining(); single = null
            try {
                val latest = repository.get(singleScope)
                accept(latest)
                error = when {
                    latest.settings.sameSettings(desired) && !latest.settings.sameVersion(original) ->
                        "已核对保存结果，训练已重新计算。"
                    failure?.code == "MAPPING_LOCKED" -> personalFailure(problem)
                    else -> "保存未确认或设置已更新，请核对最新设置后重新编辑。"
                }
            } catch (cancelled: CancellationException) { throw cancelled }
            catch (read: Exception) { error = "保存结果尚未确认，请刷新后核对。 ${personalFailure(read)}" }
            return true
        } finally { writing = false }
    }
}
