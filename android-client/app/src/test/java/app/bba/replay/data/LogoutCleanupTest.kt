package app.bba.replay.data

import java.io.IOException
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicReference
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.async
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.withTimeout
import okhttp3.Call
import okhttp3.EventListener
import okhttp3.HttpUrl.Companion.toHttpUrl
import okhttp3.Protocol
import okhttp3.Request
import okhttp3.Response
import okhttp3.ResponseBody.Companion.toResponseBody
import org.junit.Assert.*
import org.junit.Test

class LogoutCleanupTest {
    @Test fun cleanupIsAsynchronousIdempotentAndIsolatedToOldSession() = runBlocking {
        val base = "https://example.invalid/api/v1/".toHttpUrl()
        val old = RealConnection(base, { "old-session" })
        val new = RealConnection(base, { "new-session" })
        assertSame(old.api.dispatcher, old.media.dispatcher)
        assertSame(old.api.connectionPool, old.uploads.connectionPool)
        assertNotSame(old.api.dispatcher, new.api.dispatcher)
        assertNotSame(old.api.connectionPool, new.api.connectionPool)

        val caller = Thread.currentThread()
        val canceledThread = AtomicReference<Thread>()
        val oldEntered = CompletableDeferred<Unit>()
        val newEntered = CompletableDeferred<Unit>()
        val cancelEntered = CompletableDeferred<Unit>()
        val releaseCalls = CountDownLatch(1)
        val releaseCancel = CountDownLatch(1)
        val request = Request.Builder().url(base.resolve("media/sample")!!).build()
        fun fakeResponse(request: Request) = Response.Builder().request(request).protocol(Protocol.HTTP_1_1)
            .code(200).message("OK").body("".toResponseBody()).build()
        val oldClient = old.media.newBuilder().eventListener(object : EventListener() {
            override fun canceled(call: Call) {
                canceledThread.set(Thread.currentThread())
                cancelEntered.complete(Unit)
                check(releaseCancel.await(5, TimeUnit.SECONDS))
            }
        }).addInterceptor { chain ->
            oldEntered.complete(Unit)
            check(releaseCalls.await(5, TimeUnit.SECONDS))
            fakeResponse(chain.request())
        }.build()
        val newClient = new.uploads.newBuilder().addInterceptor { chain ->
            assertEquals("Bearer new-session", chain.request().header("Authorization"))
            newEntered.complete(Unit)
            check(releaseCalls.await(5, TimeUnit.SECONDS))
            fakeResponse(chain.request())
        }.build()
        val oldCall = oldClient.newCall(request)
        val newCall = newClient.newCall(request)
        val oldResult = async(Dispatchers.IO) { runCatching { oldCall.execute().use { it.code } } }
        val newResult = async(Dispatchers.IO) { newCall.execute().use { it.code } }
        try {
            withTimeout(5000) { oldEntered.await(); newEntered.await() }
            val cleanup = old.closeAsync()
            withTimeout(5000) { cancelEntered.await() }
            assertNotSame(caller, canceledThread.get())
            assertFalse(cleanup.isCompleted)
            assertSame(cleanup, old.closeAsync())
            assertTrue(oldCall.isCanceled())
            assertFalse(newCall.isCanceled())
            releaseCancel.countDown()
            withTimeout(5000) { cleanup.join() }
            assertFalse(cleanup.isCancelled)
            releaseCalls.countDown()
            assertTrue(oldResult.await().exceptionOrNull() is IOException)
            assertEquals(200, newResult.await())
            // A disposed connection rejects subsequent requests before network IO.
            val late = old.api.newBuilder().addInterceptor { fakeResponse(it.request()) }.build()
            assertTrue(runCatching { late.newCall(request).execute().close() }.exceptionOrNull() is IOException)
        } finally {
            releaseCancel.countDown()
            releaseCalls.countDown()
            old.closeAsync().join()
            new.closeAsync().join()
        }
    }
}
