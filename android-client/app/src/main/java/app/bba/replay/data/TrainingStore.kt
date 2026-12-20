package app.bba.replay.data

import android.content.Context
import android.util.AtomicFile
import java.io.File
import java.io.FileNotFoundException
import java.io.IOException
import java.util.concurrent.atomic.AtomicBoolean
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext

internal fun trainingFileName(mode: RunMode, service: String, userId: String): String {
    require(mode.isReal)
    return "training-${localKey(recoveryOwner(mode, service, userId))}"
}

internal interface TrainingStorage {
    fun read(): TrainingDiary
    fun write(value: TrainingDiary, beforeCommit: () -> Unit)
}

internal class AtomicTrainingStorage(context: Context, mode: RunMode, service: String, userId: String) : TrainingStorage {
    private val file = AtomicFile(File(context.noBackupFilesDir, trainingFileName(mode, service, userId)))
    private val adapter = moshi.adapter(TrainingDiary::class.java)

    override fun read(): TrainingDiary {
        val bytes = try { file.readFully() } catch (_: FileNotFoundException) { return TrainingDiary() }
        return adapter.fromJson(bytes.decodeToString()) ?: throw IOException("Invalid training file")
    }

    override fun write(value: TrainingDiary, beforeCommit: () -> Unit) {
        val bytes = adapter.toJson(value).encodeToByteArray()
        val stream = file.startWrite()
        try {
            stream.write(bytes)
            beforeCommit()
            file.finishWrite(stream)
        } catch (error: Exception) {
            file.failWrite(stream)
            throw error
        }
        if (read() != value) throw IOException("Training file was not committed")
    }
}

internal class MemoryTrainingStorage(initial: TrainingDiary = TrainingDiary()) : TrainingStorage {
    private var diary = initial
    override fun read() = diary
    override fun write(value: TrainingDiary, beforeCommit: () -> Unit) {
        beforeCommit()
        diary = value
    }
}

// One lease per authenticated session or offline demo. Serialize read-modify-write across leases;
// a fresh revision also prevents a delayed edit/import from restoring deleted records.
internal class TrainingRepository(private val storage: TrainingStorage, val demonstration: Boolean = false) {
    private val active = AtomicBoolean(true)
    val isOpen get() = active.get()
    fun close() { active.set(false) }
    fun requireOpen() { if (!isOpen) throw CancellationException("Training session closed") }

    suspend fun read(): TrainingDiary = withContext(Dispatchers.IO) {
        lock.withLock { requireOpen(); storage.read().also { requireOpen() } }
    }

    suspend fun update(revision: Long, change: (TrainingDiary) -> TrainingDiary): TrainingDiary = withContext(Dispatchers.IO) {
        lock.withLock {
            requireOpen()
            val current = storage.read()
            if (current.revision != revision) throw TrainingChanged()
            val next = change(current).copy(revision = current.revision + 1)
            val context = currentCoroutineContext()
            fun check() { context.ensureActive(); requireOpen() }
            check()
            storage.write(next, ::check)
            next
        }
    }

    suspend fun applyImport(plan: TrainingImport): TrainingDiary {
        require(!demonstration)
        if (plan.additions.isEmpty()) return read()
        return update(plan.revision) { diary ->
            diary.changeAthlete(plan.athleteId) { athlete ->
                if (athlete.nickname != plan.player) throw TrainingChanged()
                athlete.copy(rows = athlete.rows + plan.additions)
            }
        }
    }

    private companion object { val lock = Mutex() }
}
