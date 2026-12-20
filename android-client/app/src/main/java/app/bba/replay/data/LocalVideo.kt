package app.bba.replay.data

import android.content.ContentResolver
import android.content.Context
import android.graphics.Bitmap
import android.media.MediaMetadataRetriever
import android.net.Uri
import android.os.Build
import android.provider.OpenableColumns
import java.io.File
import java.io.IOException
import java.io.InputStream
import java.util.Locale
import kotlinx.coroutines.*
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.MultipartBody
import okhttp3.RequestBody
import okio.BufferedSink

internal data class LocalVideo(
    val uri: Uri,
    val name: String,
    val bytes: Long?,
    val durationMs: Long?,
    val width: Int?,
    val height: Int?,
    val thumbnail: Bitmap?,
)

internal suspend fun readLocalVideo(context: Context, uri: Uri): LocalVideo = withContext(Dispatchers.IO) {
    source(context.contentResolver, uri).use { if (it.read() < 0) throw IOException("Video source is empty") }
    var name = uri.lastPathSegment?.substringAfterLast('/') ?: "录像"
    var bytes: Long? = null
    context.contentResolver.query(uri, arrayOf(OpenableColumns.DISPLAY_NAME, OpenableColumns.SIZE), null, null, null)
        ?.use { row ->
            if (row.moveToFirst()) {
                if (!row.isNull(0)) name = row.getString(0)
                if (!row.isNull(1)) bytes = row.getLong(1).takeIf { it >= 0 }
            }
        }
    val reader = MediaMetadataRetriever()
    try {
        reader.setDataSource(context, uri)
        val width = reader.extractMetadata(MediaMetadataRetriever.METADATA_KEY_VIDEO_WIDTH)?.toIntOrNull()
        val height = reader.extractMetadata(MediaMetadataRetriever.METADATA_KEY_VIDEO_HEIGHT)?.toIntOrNull()
        val rotation = reader.extractMetadata(MediaMetadataRetriever.METADATA_KEY_VIDEO_ROTATION)?.toIntOrNull()
        val rotated = rotation == 90 || rotation == 270
        val duration = reader.extractMetadata(MediaMetadataRetriever.METADATA_KEY_DURATION)?.toLongOrNull()
        val thumbnail = runCatching {
            if (Build.VERSION.SDK_INT >= 27) {
                reader.getScaledFrameAtTime(0, MediaMetadataRetriever.OPTION_CLOSEST_SYNC, 400, 225)
            } else {
                reader.getFrameAtTime(0, MediaMetadataRetriever.OPTION_CLOSEST_SYNC)?.let { frame ->
                    val scale = minOf(400.0 / frame.width, 225.0 / frame.height, 1.0)
                    Bitmap.createScaledBitmap(frame, (frame.width * scale).toInt().coerceAtLeast(1),
                        (frame.height * scale).toInt().coerceAtLeast(1), true)
                        .also { if (it !== frame) frame.recycle() }
                }
            }
        }.getOrNull()
        LocalVideo(uri, name, bytes, duration, if (rotated) height else width, if (rotated) width else height, thumbnail)
    } catch (_: RuntimeException) {
        // Some containers can be transcoded by the server even when Android cannot open them.
        LocalVideo(uri, name, bytes, null, null, null, null)
    } finally {
        reader.release()
    }
}

internal fun supportedVideo(name: String) = name.substringAfterLast('.').lowercase(Locale.ROOT) in
    setOf("mp4", "mov", "mkv", "avi")

internal suspend fun uploadVideo(
    context: Context,
    repository: WorkflowRepository,
    files: AccountFiles,
    video: LocalVideo,
    cap: Long,
    onProgress: (Long, Long) -> Unit,
): UploadInfo = withContext(Dispatchers.IO) {
    val resolver = context.contentResolver
    val job = currentCoroutineContext().job
    val known = resolver.openAssetFileDescriptor(video.uri, "r")?.use { it.length }?.takeIf { it >= 0 }
    if ((known ?: video.bytes ?: 0) > cap) throw ApiFailure(413, null, "LOCAL_UPLOAD_CAP")
    var temporary: File? = null
    try {
        val size = known ?: run {
            val (cache, output) = files.temporaryUpload()
            temporary = cache
            output.use { sink ->
                source(resolver, video.uri).use { input ->
                    val buffer = ByteArray(DEFAULT_BUFFER_SIZE)
                    var total = 0L
                    while (true) {
                        job.ensureActive()
                        val count = input.read(buffer)
                        if (count < 0) break
                        total += count
                        if (total > cap) throw ApiFailure(413, null, "LOCAL_UPLOAD_CAP")
                        sink.write(buffer, 0, count)
                    }
                    total
                }
            }
        }
        if (size <= 0) throw ApiFailure(422, null)
        val body = StreamingVideoBody(size, {
            temporary?.inputStream() ?: source(resolver, video.uri)
        }, { sent ->
            job.ensureActive()
            onProgress(sent, size)
        })
        val safeName = video.name.substringAfterLast('/').substringAfterLast('\\')
            .replace(Regex("[\\r\\n]"), "_")
        files.access.access { job.ensureActive() }
        repository.upload(MultipartBody.Part.createFormData("file", safeName, body))
    } finally {
        temporary?.delete()
    }
}

private fun source(resolver: ContentResolver, uri: Uri): InputStream =
    resolver.openInputStream(uri) ?: throw IOException("Video source unavailable")

internal class StreamingVideoBody(
    private val size: Long,
    private val input: () -> InputStream,
    private val onProgress: (Long) -> Unit,
) : RequestBody() {
    override fun contentType() = "application/octet-stream".toMediaType()
    override fun contentLength() = size
    override fun isOneShot() = true

    override fun writeTo(sink: BufferedSink) {
        onProgress(0)
        input().use { stream ->
            val buffer = ByteArray(64 * 1024)
            var sent = 0L
            while (sent < size) {
                val count = stream.read(buffer, 0, minOf(buffer.size.toLong(), size - sent).toInt())
                if (count < 0) throw IOException("Video ended before its declared length")
                sink.write(buffer, 0, count)
                sent += count
                onProgress(sent)
            }
            if (stream.read() != -1) throw IOException("Video length changed")
        }
    }
}
