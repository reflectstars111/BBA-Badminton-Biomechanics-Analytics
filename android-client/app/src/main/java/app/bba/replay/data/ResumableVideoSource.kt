package app.bba.replay.data

import android.content.ContentResolver
import android.content.Context
import android.content.Intent
import android.net.Uri
import java.io.File
import java.io.IOException
import java.io.InputStream
import java.io.RandomAccessFile
import java.security.MessageDigest
import kotlinx.coroutines.*
import okio.ByteString.Companion.toByteString

private fun fileReader(file: File): (Long, Int) -> ByteArray = { offset, length ->
    RandomAccessFile(file, "r").use {
        it.seek(offset)
        ByteArray(length).also(it::readFully)
    }
}

private fun uriReader(resolver: ContentResolver, uri: Uri): (Long, Int) -> ByteArray = { offset, length ->
    val afd = resolver.openAssetFileDescriptor(uri, "r") ?: throw UploadProblem("SOURCE_REQUIRED")
    afd.createInputStream().use { input ->
        input.channel.position(afd.startOffset + offset)
        val data = ByteArray(length)
        val target = java.nio.ByteBuffer.wrap(data)
        while (target.hasRemaining()) {
            if (input.channel.read(target) <= 0) throw UploadProblem("SOURCE_CHANGED")
        }
        data
    }
}

private fun seekableLength(resolver: ContentResolver, uri: Uri): Long? {
    if (resolver.persistedUriPermissions.none { it.uri == uri && it.isReadPermission }) return null
    return try {
        val afd = resolver.openAssetFileDescriptor(uri, "r") ?: return null
        afd.createInputStream().use { input ->
            val size = afd.length
            input.channel.position(afd.startOffset)
            size.takeIf { size > 0 && size <= input.channel.size() - afd.startOffset }
        }
    } catch (_: IOException) { null }
    catch (_: SecurityException) { null }
}

// Copy only when the provider cannot give a durable, seekable descriptor. Hash the exact bytes
// while reading; never trust the display name or provider's declared size to identify a file.
internal suspend fun prepareUploadSource(
    context: Context, files: AccountFiles, video: LocalVideo?, expected: UploadResume?,
    cap: Long, reselected: Boolean, save: suspend (UploadResume) -> Unit,
): PreparedUpload = withContext(Dispatchers.IO) {
    val existing = if (reselected) null else files.resumeFile(expected?.cacheName)
    val resolver = context.contentResolver
    if (existing == null && video == null) throw UploadProblem("SOURCE_REQUIRED")
    val candidate = video?.uri?.takeIf { reselected && it.scheme == "content" &&
        resolver.persistedUriPermissions.none { grant -> grant.uri == it && grant.isReadPermission } }
    var copy: File? = null
    var saved = false
    try {
        candidate?.let {
            try { resolver.takePersistableUriPermission(it, Intent.FLAG_GRANT_READ_URI_PERMISSION) }
            catch (_: RuntimeException) { /* A temporary grant still permits a private streamed copy. */ }
        }
        val directSize = if (existing == null && video != null) seekableLength(resolver, video.uri) else null
        val known = existing?.length() ?: directSize ?: video?.bytes
        if (known != null && known > cap) throw UploadProblem("LOCAL_UPLOAD_CAP")
        if (expected != null && known != null && known != expected.size) throw UploadProblem("SOURCE_CHANGED")
        copy = if (existing == null && directSize == null) files.newResumeFile(expected?.cacheName) else null
        if (copy != null && known != null && copy.usableSpace < known) throw UploadProblem("LOCAL_SPACE")
        val hash = MessageDigest.getInstance("SHA-256")
        var total = 0L
        val input: InputStream = existing?.inputStream() ?: resolver.openInputStream(requireNotNull(video).uri)
            ?: throw UploadProblem("SOURCE_REQUIRED")
        input.use { stream ->
            copy?.outputStream().use { output ->
                val buffer = ByteArray(256 * 1024)
                while (true) {
                    currentCoroutineContext().ensureActive()
                    val count = stream.read(buffer)
                    if (count < 0) break
                    if (count == 0) continue
                    total += count
                    if (total > cap) throw UploadProblem("LOCAL_UPLOAD_CAP")
                    if (expected != null && total > expected.size) throw UploadProblem("SOURCE_CHANGED")
                    if (copy != null && copy.usableSpace < count.toLong()) throw UploadProblem("LOCAL_SPACE")
                    output?.write(buffer, 0, count)
                    hash.update(buffer, 0, count)
                }
            }
        }
        val digest = hash.digest().toByteString().hex()
        if (total <= 0 || (directSize != null && directSize != total) ||
            (expected != null && (total != expected.size || digest != expected.sha256)))
            throw UploadProblem("SOURCE_CHANGED")
        val name = expected?.name ?: requireNotNull(video).name.substringAfterLast('/').substringAfterLast('\\')
            .replace(Regex("[\\r\\n]"), "_")
        val cached = existing ?: copy
        val resume = UploadResume(name, total, digest, expected?.transferId, cached?.name)
        currentCoroutineContext().ensureActive()
        save(resume)
        saved = true
        if (expected?.cacheName != resume.cacheName) files.removeResumeFile(expected?.cacheName)
        val read = cached?.let(::fileReader) ?: uriReader(resolver, requireNotNull(video).uri)
        PreparedUpload(resume) { offset, length ->
            try { read(offset, length) }
            catch (_: SecurityException) { throw UploadProblem("SOURCE_REQUIRED") }
            catch (_: java.io.FileNotFoundException) { throw UploadProblem("SOURCE_REQUIRED") }
            catch (_: java.io.EOFException) { throw UploadProblem("SOURCE_CHANGED") }
        }
    } catch (error: SecurityException) {
        throw UploadProblem("SOURCE_REQUIRED")
    } catch (error: java.io.FileNotFoundException) {
        throw UploadProblem("SOURCE_REQUIRED")
    } finally {
        if (!saved) {
            copy?.delete()
            candidate?.let(files.recovery::releaseCandidate)
        }
    }
}
