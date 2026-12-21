package app.bba.replay.data

import android.content.Context
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import android.util.AtomicFile
import java.io.File
import java.io.FileNotFoundException
import java.security.KeyStore
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

internal class SessionStore(context: Context, private val scope: String) {
    private val file = AtomicFile(File(context.noBackupFilesDir, "session-${localKey(scope)}"))
    private val json = moshi.adapter(Session::class.java)

    fun read(): Session? = synchronized(fileLock) { readLocked() }

    private fun readLocked(): Session? {
        val blob = try { file.readFully() } catch (_: FileNotFoundException) { return null }
        check(blob.size > 12)
        val cipher = cipher()
        val key = keys().getKey(ALIAS, null) as? SecretKey ?: error("Session key missing")
        cipher.init(Cipher.DECRYPT_MODE, key, GCMParameterSpec(128, blob, 0, 12))
        cipher.updateAAD(scope.encodeToByteArray())
        return json.fromJson(cipher.doFinal(blob, 12, blob.size - 12).decodeToString())
    }

    fun save(session: Session, attempt: SessionAttempt) = synchronized(fileLock) {
        attempt.requireActive()
        val key = keys().getKey(ALIAS, null) as? SecretKey ?: KeyGenerator
            .getInstance(KeyProperties.KEY_ALGORITHM_AES, "AndroidKeyStore").apply {
                init(KeyGenParameterSpec.Builder(ALIAS, KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT)
                    .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
                    .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE).build())
            }.generateKey()
        val cipher = cipher()
        cipher.init(Cipher.ENCRYPT_MODE, key)
        cipher.updateAAD(scope.encodeToByteArray())
        check(cipher.iv.size == 12)
        val encrypted = cipher.iv + cipher.doFinal(json.toJson(session).encodeToByteArray())
        val stream = file.startWrite()
        try {
            stream.write(encrypted)
            attempt.requireActive()
            file.finishWrite(stream)
        } catch (error: Exception) {
            file.failWrite(stream)
            throw error
        }
    }

    fun clear(attempt: SessionAttempt) = synchronized(fileLock) {
        attempt.requireActive()
        file.delete()
    }

    fun clearMatching(token: String) = synchronized(fileLock) {
        if (readLocked()?.token == token) file.delete()
    }
    private fun keys() = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }
    private fun cipher() = Cipher.getInstance("AES/GCM/NoPadding")

    private companion object {
        const val ALIAS = "bba-session-aes"
        val fileLock = Any()
    }
}

internal fun localKey(scope: String): String =
    java.security.MessageDigest.getInstance("SHA-256").digest(scope.encodeToByteArray())
        .joinToString("") { "%02x".format(it) }
