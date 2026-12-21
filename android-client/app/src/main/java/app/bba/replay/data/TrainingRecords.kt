package app.bba.replay.data

import java.io.ByteArrayOutputStream
import java.io.IOException
import java.io.InputStream
import java.time.LocalDate
import java.util.UUID
import kotlin.math.roundToInt

internal enum class TrainingGoal(val key: String, val title: String, val hint: String, val criterion: String) {
    KEEP("keep", "连续施压", "主动起手，陪练随机挡网或挑深，观察对手接球姿态。",
        "本方主动起手且对方受压，第三拍仍主动"),
    CREATE("create", "创造机会", "从均势或受压开始，交替调动前后场，观察对方回球选择。",
        "本方均势或受压起手，对方下一拍受压"),
    ESCAPE("escape", "守转攻", "陪练向两侧下压，随机挡网或挑深，回位后接下一拍。",
        "本方受压起手，第三拍转主动");

    companion object {
        fun fromKey(key: String) = entries.firstOrNull { it.key == key }
    }
}

internal const val TRAINING_FORMAT = "BBA-drills-v1"
internal const val TRAINING_IMPORT_LIMIT = 1_000_000
internal const val TRAINING_COUNT_LIMIT = 9_007_199_254_740_991L // Exact integers in Web JSON.
internal const val TRAINING_RETENTION = "训练记录只保存在本机，退出后保留，同账号登录可见，卸载前请导出。"

// The exchange row uses the Web field names. Local account and athlete IDs never travel in JSON.
internal data class TrainingRow(
    val id: String, val player: String, val kind: String, val k: String,
    val day: String, val scene: String, val total: Long, val success: Long,
) {
    val rate get() = success.toDouble() / total
    val percent get() = (rate * 100).roundToInt()
}

internal data class TrainingAthlete(val id: String, val nickname: String, val rows: List<TrainingRow> = emptyList())
internal data class TrainingDiary(val revision: Long = 0, val athletes: List<TrainingAthlete> = emptyList()) {
    fun athlete(id: String) = athletes.singleOrNull { it.id == id } ?: throw TrainingChanged()
    fun changeAthlete(id: String, change: (TrainingAthlete) -> TrainingAthlete): TrainingDiary {
        val current = athlete(id)
        return copy(athletes = athletes.map { if (it.id == id) change(current) else it })
    }
}

internal class TrainingChanged : IOException("Training records changed")
internal class TrainingInputError(val messageForUser: String) : IOException(messageForUser)

internal fun validTrainingDay(value: String): Boolean =
    value.matches(Regex("[0-9]{4}-[0-9]{2}-[0-9]{2}")) &&
        runCatching { LocalDate.parse(value).year > 0 }.getOrDefault(false)

internal fun validTrainingRow(row: TrainingRow, nickname: String): Boolean =
    row.id.isNotBlank() && row.id.length <= 220 && row.player == nickname &&
        row.kind in setOf("practice", "match") && TrainingGoal.fromKey(row.k) != null &&
        validTrainingDay(row.day) && row.scene.isNotBlank() && row.scene.length <= 140 &&
        row.total in 1..TRAINING_COUNT_LIMIT && row.success in 0..row.total

internal data class TrainingDraft(
    val goal: TrainingGoal, val day: String = LocalDate.now().toString(), val scene: String = "",
    val total: String = "", val success: String = "",
) {
    fun row(nickname: String, id: String): TrainingRow? {
        val attempts = total.trim().toLongOrNull() ?: return null
        val achieved = success.trim().toLongOrNull() ?: return null
        return TrainingRow(id, nickname, "practice", goal.key, day.trim(), scene.trim(), attempts, achieved)
            .takeIf { validTrainingRow(it, nickname) }
    }

    companion object {
        fun from(row: TrainingRow) = TrainingDraft(requireNotNull(TrainingGoal.fromKey(row.k)), row.day, row.scene,
            row.total.toString(), row.success.toString())
    }
}

internal fun TrainingAthlete.history(goal: TrainingGoal): List<TrainingRow> =
    rows.filter { it.k == goal.key && it.kind == "practice" && it.player == nickname }
        .sortedByDescending { it.day } // Stable sort preserves the stored same-day order.

internal data class TrainingProgress(val latest: TrainingRow?, val previous: TrainingRow?) {
    val points: Int? get() = if (latest != null && previous != null)
        ((latest.rate - previous.rate) * 100).roundToInt() else null
}

internal fun TrainingAthlete.progress(goal: TrainingGoal): TrainingProgress {
    val history = history(goal)
    return TrainingProgress(history.getOrNull(0), history.getOrNull(1))
}

internal data class TrainingExchange(val format: String, val player: String, val rows: List<TrainingRow>)
internal data class TrainingImport(
    val athleteId: String, val revision: Long, val player: String,
    val additions: List<TrainingRow>, val duplicates: Int, val conflicts: Int, val skippedMatches: Int,
)

internal fun readTrainingBytes(stream: InputStream): ByteArray {
    val result = ByteArrayOutputStream()
    val buffer = ByteArray(8192)
    while (true) {
        val n = stream.read(buffer)
        if (n < 0) break
        if (result.size() + n > TRAINING_IMPORT_LIMIT) throw TrainingInputError("文件超过 1,000,000 字节导入上限。")
        result.write(buffer, 0, n)
    }
    return result.toByteArray()
}

internal fun encodeTraining(athlete: TrainingAthlete): ByteArray =
    moshi.adapter(TrainingExchange::class.java).toJson(
        TrainingExchange(TRAINING_FORMAT, athlete.nickname, athlete.rows.filter { it.kind == "practice" })
    ).encodeToByteArray()

// Moshi's compact JSON adds only a comma between row objects in the rows array.
// Measure each row once, then encode and check each completed independent file.
internal fun prepareTrainingExport(athlete: TrainingAthlete): List<ByteArray> {
    val rows = athlete.rows.filter { it.kind == "practice" }
    val envelopeSize = encodeTraining(athlete.copy(rows = emptyList())).size.toLong()
    if (envelopeSize > TRAINING_IMPORT_LIMIT) {
        throw TrainingInputError("训练昵称过长，JSON 文件头已超过 1,000,000 字节，无法导出。")
    }
    val rowAdapter = moshi.adapter(TrainingRow::class.java)
    val files = mutableListOf<ByteArray>()
    var start = 0
    var size = envelopeSize

    fun finish(end: Int) {
        val bytes = encodeTraining(athlete.copy(rows = rows.subList(start, end)))
        if (bytes.size > TRAINING_IMPORT_LIMIT) throw TrainingInputError("训练 JSON 超过导入上限，无法导出。")
        files.add(bytes)
    }

    rows.forEachIndexed { index, row ->
        val rowSize = rowAdapter.toJson(row).encodeToByteArray().size.toLong()
        if (envelopeSize + rowSize > TRAINING_IMPORT_LIMIT) {
            throw TrainingInputError("第 ${index + 1} 条自记单独导出仍超过 1,000,000 字节，请核对训练昵称及记录内容。")
        }
        val separator = if (index > start) 1 else 0
        if (size + separator + rowSize > TRAINING_IMPORT_LIMIT) {
            finish(index)
            start = index
            size = envelopeSize
        }
        size += rowSize + if (index > start) 1 else 0
    }
    finish(rows.size)
    return files
}

internal fun decodeTraining(bytes: ByteArray, nickname: String): TrainingExchange {
    if (bytes.size > TRAINING_IMPORT_LIMIT) throw TrainingInputError("文件超过 1,000,000 字节导入上限。")
    fun invalid(): Nothing = throw TrainingInputError("请使用 BBA-drills-v1 训练 JSON，核对字段、日期和次数。")
    val json = try { moshi.adapter(Any::class.java).fromJson(bytes.decodeToString(throwOnInvalidSequence = true)) }
        catch (_: Exception) { invalid() }
    val root = json as? Map<*, *> ?: invalid()
    if (root["format"] != TRAINING_FORMAT) invalid()
    if (root["player"] != nickname) throw TrainingInputError("文件训练昵称与当前训练者不一致，请先选择对应训练者。")
    val rows = root["rows"] as? List<*> ?: invalid()
    val decoded = rows.map { item ->
        val row = item as? Map<*, *> ?: invalid()
        fun string(key: String) = row[key] as? String ?: invalid()
        fun integer(key: String): Long {
            val number = row[key] as? Double ?: invalid()
            if (!number.isFinite() || number < 0 || number > TRAINING_COUNT_LIMIT.toDouble() ||
                number != number.toLong().toDouble()) invalid()
            return number.toLong()
        }
        val value = TrainingRow(string("id"), string("player"), string("kind"), string("k"),
            string("day"), string("scene"), integer("total"), integer("success"))
        if (!validTrainingRow(value, nickname)) invalid()
        value
    }
    return TrainingExchange(TRAINING_FORMAT, nickname, decoded)
}

internal fun prepareTrainingImport(diary: TrainingDiary, athleteId: String, exchange: TrainingExchange): TrainingImport {
    val athlete = diary.athlete(athleteId)
    if (exchange.player != athlete.nickname) throw TrainingInputError("请选择与文件昵称一致的训练者。")
    val existing = athlete.rows.associateBy { it.id }
    val additions = mutableListOf<TrainingRow>()
    var duplicates = 0
    var conflicts = 0
    for ((id, rows) in exchange.rows.filter { it.kind == "practice" }.groupBy { it.id }) {
        val old = existing[id]
        if (old != null) {
            duplicates += rows.count { it == old }
            conflicts += rows.count { it != old }
        } else if (rows.distinct().size == 1) {
            additions += rows.first()
            duplicates += rows.size - 1
        } else {
            conflicts += rows.size
        }
    }
    return TrainingImport(athlete.id, diary.revision, athlete.nickname, additions, duplicates, conflicts,
        exchange.rows.count { it.kind == "match" })
}

internal fun TrainingDiary.newAthlete(nickname: String): TrainingDiary {
    val name = nickname.trim()
    if (name.isEmpty() || athletes.any { it.nickname.equals(name, ignoreCase = true) }) {
        throw TrainingInputError("请填写未使用的训练昵称。")
    }
    return copy(athletes = athletes + TrainingAthlete(UUID.randomUUID().toString(), name))
}

internal fun TrainingDiary.savePractice(athleteId: String, existingId: String?, draft: TrainingDraft): TrainingDiary =
    changeAthlete(athleteId) { athlete ->
        val row = draft.row(athlete.nickname, existingId ?: "log-${UUID.randomUUID()}")
            ?: throw TrainingInputError("请核对日期、场景及尝试、达成次数。")
        if (existingId != null && athlete.rows.none { it.id == existingId }) throw TrainingChanged()
        athlete.copy(rows = if (existingId == null) listOf(row) + athlete.rows
            else athlete.rows.map { if (it.id == existingId) row else it })
    }

internal fun TrainingDiary.deletePractices(confirmed: TrainingAthlete, rowId: String?): TrainingDiary =
    changeAthlete(confirmed.id) { athlete ->
        if (athlete != confirmed) throw TrainingChanged()
        athlete.copy(rows = if (rowId == null) emptyList() else athlete.rows.filterNot { it.id == rowId })
    }
