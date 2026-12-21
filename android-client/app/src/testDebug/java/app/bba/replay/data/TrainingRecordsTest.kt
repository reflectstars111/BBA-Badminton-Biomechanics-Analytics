package app.bba.replay.data

import app.bba.replay.demoTraining
import java.io.ByteArrayInputStream
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.runBlocking
import org.junit.Assert.*
import org.junit.Test

class TrainingRecordsTest {
    private val nickname = "练习者甲"
    private fun row(id: String, day: String = "2026-12-19", success: Long = 6, total: Long = 10,
        k: String = "keep", kind: String = "practice", scene: String = "网前多球") =
        TrainingRow(id, nickname, kind, k, day, scene, total, success)

    @Test fun exportOrdinaryFileStaysSingleAndUsesExistingSerializer() {
        val athlete = TrainingAthlete("a", nickname, listOf(row("one"), row("match", kind = "match"),
            row("two", success = 0, k = "create")))
        val files = prepareTrainingExport(athlete)
        assertEquals(1, files.size)
        assertArrayEquals(encodeTraining(athlete), files.single())
        assertEquals(athlete.rows.filter { it.kind == "practice" }, decodeTraining(files.single(), nickname).rows)
        assertTrue(decodeTraining(prepareTrainingExport(athlete.copy(rows = emptyList())).single(), nickname).rows.isEmpty())
    }

    @Test fun exportLargeChineseTrainingFileSplitsAndRestoresEveryRowInOrder() = runBlocking {
        val rows = List(2100) { index ->
            row("log-${index.toString().padStart(6, '0')}", success = (index % 11).toLong(),
                k = TrainingGoal.entries[index % 3].key, scene = "球".repeat(140))
        }
        val athlete = TrainingAthlete("a", nickname, rows)
        val original = encodeTraining(athlete)
        assertTrue(original.size > TRAINING_IMPORT_LIMIT)
        assertTrue(runCatching { decodeTraining(original, nickname) }.exceptionOrNull() is TrainingInputError)
        val files = prepareTrainingExport(athlete)
        assertEquals(2, files.size)
        assertTrue(files.all { it.size in 1..TRAINING_IMPORT_LIMIT })
        val decoded = files.map { decodeTraining(it, nickname) }
        assertTrue(decoded.all { it.format == TRAINING_FORMAT && it.player == nickname && it.rows.isNotEmpty() })
        assertEquals(rows, decoded.flatMap { it.rows })

        val storage = MemoryTrainingStorage(TrainingDiary(athletes = listOf(athlete.copy(rows = emptyList()))))
        val repository = TrainingRepository(storage)
        var restored = repository.read()
        for (exchange in decoded) {
            val plan = prepareTrainingImport(restored, athlete.id, exchange)
            assertEquals(0, plan.duplicates)
            assertEquals(0, plan.conflicts)
            restored = repository.applyImport(plan)
        }
        assertEquals(rows, restored.athlete(athlete.id).rows)
        assertEquals(rows.size, restored.athlete(athlete.id).rows.map { it.id }.distinct().size)
        val repeated = prepareTrainingImport(restored, athlete.id, decoded.last())
        assertTrue(repeated.additions.isEmpty())
        assertEquals(decoded.last().rows.size, repeated.duplicates)
        println("Synthetic export: ${original.size} bytes, parts ${files.map { it.size }}, rows ${decoded.map { it.rows.size }}")
    }

    @Test fun exportAcceptsExactLimitButRejectsAnOversizedSingleRow() {
        // The player name occurs in both the file envelope and the row.
        val small = TrainingAthlete("a", "a", listOf(row("r").copy(player = "a")))
        val extra = TRAINING_IMPORT_LIMIT - encodeTraining(small).size
        val name = "a".repeat(1 + extra / 2)
        val exactRow = small.rows.single().copy(id = "r" + "x".repeat(extra % 2), player = name)
        val exact = small.copy(nickname = name, rows = listOf(exactRow))
        val file = prepareTrainingExport(exact).single()
        assertEquals(TRAINING_IMPORT_LIMIT, file.size)
        assertEquals(listOf(exactRow), decodeTraining(file, name).rows)
        val oversized = exact.copy(rows = listOf(exactRow.copy(id = exactRow.id + "x")))
        val failure = runCatching { prepareTrainingExport(oversized) }.exceptionOrNull()
        assertTrue(failure is TrainingInputError && failure.messageForUser.contains("单独导出"))
    }

    @Test fun ratiosZeroAndStablePerAthleteGoalHistory() {
        val old = row("old")
        val latest = row("latest", "2026-12-20", 8)
        val zero = row("zero", "2026-12-20", 0, k = "escape")
        val athlete = TrainingAthlete("a", nickname, listOf(latest, zero, old, row("match", kind = "match")))
        assertEquals(listOf(latest, old), athlete.history(TrainingGoal.KEEP))
        val progress = athlete.progress(TrainingGoal.KEEP)
        assertEquals(60, progress.previous?.percent)
        assertEquals(80, progress.latest?.percent)
        assertEquals(20, progress.points)
        assertEquals(0, athlete.progress(TrainingGoal.ESCAPE).latest?.percent)
        assertNull(athlete.progress(TrainingGoal.ESCAPE).points)
        assertNull(athlete.progress(TrainingGoal.CREATE).latest)
        assertNull(TrainingAthlete("b", "乙").progress(TrainingGoal.KEEP).latest)
        val thirds = athlete.copy(rows = listOf(row("2", success = 2, total = 3), row("1", success = 1, total = 3)))
        assertEquals(33, thirds.progress(TrainingGoal.KEEP).points) // Raw ratios, not 67 - 33.
    }

    @Test fun calendarSceneAndIntegerValidation() {
        val draft = TrainingDraft(TrainingGoal.CREATE, "2024-02-29", "  多球  ", "10", "0")
        val record = requireNotNull(draft.row(nickname, "log-valid"))
        assertEquals("多球", record.scene)
        assertEquals(0L, record.success)
        assertNull(draft.copy(day = "2025-02-29").row(nickname, "log"))
        assertNull(draft.copy(day = "2026-2-09").row(nickname, "log"))
        assertNull(draft.copy(scene = " ").row(nickname, "log"))
        assertNull(draft.copy(scene = "球".repeat(141)).row(nickname, "log"))
        assertNull(draft.copy(total = "0").row(nickname, "log"))
        assertNull(draft.copy(total = "1.5").row(nickname, "log"))
        assertNull(draft.copy(success = "11").row(nickname, "log"))
    }

    @Test fun webExchangeRoundTripDuplicatesConflictsAndSkippedMatch() {
        val original = row("log-example-01")
        val sample = """{"format":"BBA-drills-v1","player":"练习者甲","rows":[{"id":"log-example-01","player":"练习者甲","kind":"practice","k":"keep","day":"2026-12-19","scene":"网前多球","total":10,"success":6}]}"""
        assertEquals(listOf(original), decodeTraining(sample.encodeToByteArray(), nickname).rows)
        val athlete = TrainingAthlete("a", nickname, listOf(original))
        val bytes = encodeTraining(athlete)
        val decoded = decodeTraining(bytes, nickname)
        assertEquals(TrainingExchange(TRAINING_FORMAT, nickname, listOf(original)), decoded)
        val root = moshi.adapter(Any::class.java).fromJson(bytes.decodeToString()) as Map<*, *>
        assertEquals(setOf("format", "player", "rows"), root.keys)
        val fields = (root["rows"] as List<*>).single() as Map<*, *>
        assertEquals(setOf("id", "player", "kind", "k", "day", "scene", "total", "success"), fields.keys)

        val added = row("log-new", success = 0)
        val clash = row("clash")
        val exchange = decoded.copy(rows = listOf(original, original.copy(success = 5), added, added,
            clash, clash.copy(success = 4), row("baseline", kind = "match")))
        val diary = TrainingDiary(athletes = listOf(athlete))
        val plan = prepareTrainingImport(diary, athlete.id, exchange)
        assertEquals(listOf(added), plan.additions)
        assertEquals(2, plan.duplicates)
        assertEquals(3, plan.conflicts)
        assertEquals(1, plan.skippedMatches)
        assertTrue(prepareTrainingImport(diary, athlete.id, decoded.copy(rows = listOf(row("match", kind = "match")))).additions.isEmpty())
        assertTrue(runCatching { decodeTraining(bytes, "其他昵称") }.exceptionOrNull() is TrainingInputError)
        assertTrue(runCatching { decodeTraining(sample.replace("\"total\":10", "\"total\":\"10\"").encodeToByteArray(), nickname) }
            .exceptionOrNull() is TrainingInputError)
        assertTrue(runCatching { readTrainingBytes(ByteArrayInputStream(ByteArray(TRAINING_IMPORT_LIMIT + 1))) }
            .exceptionOrNull() is TrainingInputError)
    }

    @Test fun repositoryWritesDeletesAndAccountLeaseIsolation() = runBlocking {
        val storage = MemoryTrainingStorage()
        val repository = TrainingRepository(storage)
        val created = repository.update(0) { it.newAthlete(nickname) }
        val athlete = created.athletes.single()
        assertTrue(runCatching { repository.update(created.revision) { it.newAthlete(" $nickname ") } }
            .exceptionOrNull() is TrainingInputError)
        val saved = repository.update(created.revision) {
            it.savePractice(athlete.id, null, TrainingDraft(TrainingGoal.KEEP, "2026-12-19", "训练", "10", "6"))
        }
        val savedAthlete = saved.athlete(athlete.id)
        val savedRow = savedAthlete.rows.single()
        val edited = repository.update(saved.revision) {
            it.savePractice(athlete.id, savedRow.id, TrainingDraft.from(savedRow).copy(success = "8"))
        }
        assertEquals(savedRow.id, edited.athlete(athlete.id).rows.single().id)
        assertEquals(8L, edited.athlete(athlete.id).rows.single().success)
        assertEquals(edited, moshi.adapter(TrainingDiary::class.java).let { it.fromJson(it.toJson(edited)) })
        val plan = prepareTrainingImport(edited, athlete.id, TrainingExchange(TRAINING_FORMAT, nickname, listOf(row("new"))))
        val imported = repository.applyImport(plan)
        assertEquals(2, imported.athlete(athlete.id).rows.size)
        val singleDeleted = repository.update(imported.revision) {
            it.deletePractices(imported.athlete(athlete.id), savedRow.id)
        }
        assertEquals(listOf("new"), singleDeleted.athlete(athlete.id).rows.map { it.id })
        val cleared = repository.update(singleDeleted.revision) { it.deletePractices(singleDeleted.athlete(athlete.id), null) }
        assertTrue(cleared.athlete(athlete.id).rows.isEmpty())
        assertTrue(runCatching { repository.applyImport(plan) }.exceptionOrNull() is TrainingChanged)
        repository.close()
        assertTrue(runCatching { repository.update(cleared.revision) { it.newAthlete("迟到") } }.exceptionOrNull() is CancellationException)
        assertEquals(cleared, TrainingRepository(storage).read())
        assertTrue(TrainingRepository(MemoryTrainingStorage()).read().athletes.isEmpty())
        val service = "https://example.invalid/api/v1/"
        val key = trainingFileName(RunMode.TEST, service, "account-a")
        assertNotEquals(key, trainingFileName(RunMode.TEST, service, "account-b"))
        assertNotEquals(key, trainingFileName(RunMode.RELEASE, service, "account-a"))
        assertNotEquals(key, trainingFileName(RunMode.TEST, "https://other.invalid/api/v1/", "account-a"))
    }

    @Test fun closedSessionCannotCommitAndDemoRemainsTemporary() = runBlocking {
        lateinit var repository: TrainingRepository
        val original = TrainingDiary()
        val backing = MemoryTrainingStorage(original)
        val storage = object : TrainingStorage {
            override fun read() = backing.read()
            override fun write(value: TrainingDiary, beforeCommit: () -> Unit) {
                repository.close() // Session invalidated after a write started, before commit.
                backing.write(value, beforeCommit)
            }
        }
        repository = TrainingRepository(storage)
        assertTrue(runCatching { repository.update(0) { it.newAthlete(nickname) } }.exceptionOrNull() is CancellationException)
        assertEquals(original, backing.read())

        val demo = requireNotNull(demoTraining(RunMode.OFFLINE_DEMO))
        val first = demo.read()
        assertTrue(demo.demonstration)
        assertEquals(20, first.athletes.single().progress(TrainingGoal.KEEP).points)
        demo.update(first.revision) { it.deletePractices(first.athletes.single(), null) }
        assertTrue(demo.read().athletes.single().rows.isEmpty())
        demo.close()
        assertEquals(2, requireNotNull(demoTraining(RunMode.OFFLINE_DEMO)).read().athletes.single().rows.size)
        assertNull(demoTraining(RunMode.HTTP_MOCK))
        assertNull(demoTraining(RunMode.TEST))
    }
}
