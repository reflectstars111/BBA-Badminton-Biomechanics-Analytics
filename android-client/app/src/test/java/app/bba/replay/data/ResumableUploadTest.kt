package app.bba.replay.data

import java.util.concurrent.atomic.AtomicInteger
import java.util.concurrent.atomic.AtomicReference
import app.bba.replay.ui.AnalysisDraft
import app.bba.replay.ui.Transfer
import app.bba.replay.ui.UploadStop
import app.bba.replay.ui.needsUploadTrafficConfirmation
import app.bba.replay.ui.uploadStop
import kotlinx.coroutines.*
import okhttp3.mockwebserver.Dispatcher
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import okhttp3.mockwebserver.RecordedRequest
import okhttp3.mockwebserver.SocketPolicy
import org.junit.Assert.*
import org.junit.Test

class ResumableUploadTest {
    private val chunk = 1_048_576
    private val bytes = ByteArray(2_500_000) { (it % 251).toByte() }
    private val saved = UploadResume("fake.mp4", bytes.size.toLong(), sha256(bytes), "transfer-test")
    private val upload = UploadInfo("existing-upload", "fake.mp4", 1280, 720, 30.0, 60, 2000)
    private fun row(received: List<Int>, state: String = "receiving", permit: String? = "synthetic-permit") =
        VideoTransfer(saved.transferId!!, saved.name, saved.size, chunk,
            received.distinct().sumOf { partLength(saved.size, chunk, it).toLong() },
            verified = saved.sha256.takeIf { state == "ready" },
            parts = 3, received = received, sha256 = saved.sha256, state = state,
            upload = upload.takeIf { state == "ready" }, edgePermit = permit, parallelism = 12)

    private fun response(row: VideoTransfer) = MockResponse().setBody(moshi.adapter(VideoTransfer::class.java).toJson(row))
    private fun receipt(request: RecordedRequest, index: Int, partSize: Int = chunk): MockResponse {
        val payload = request.body.readByteArray()
        assertEquals(partLength(saved.size, partSize, index), payload.size)
        assertEquals(payload.size.toLong(), request.getHeader("Content-Length")!!.toLong())
        assertEquals("application/octet-stream", request.getHeader("Content-Type"))
        val expected = bytes.copyOfRange(partOffset(index, partSize).toInt(), partOffset(index, partSize).toInt() + payload.size)
        assertArrayEquals(expected, payload)
        val digest = sha256(payload)
        assertEquals(digest, request.getHeader("X-Part-SHA256"))
        return MockResponse().setBody(moshi.adapter(PartReceipt::class.java).toJson(PartReceipt(index, digest, true)))
    }

    private fun source() = PreparedUpload(saved) { offset, length ->
        bytes.copyOfRange(offset.toInt(), offset.toInt() + length)
    }

    @Test fun healthCapabilitiesAndLongPartOffsets() {
        val old = moshi.adapter(Health::class.java).fromJson("""{"max_upload_bytes":94371840,"retention_days":7}""")!!
        assertEquals(UploadPolicy(false, 94_371_840), uploadPolicy(old))
        val newer = old.copy(maxResumableBytes = 10L * 1024 * 1024 * 1024, chunkBytes = chunk)
        assertTrue(uploadPolicy(newer).resumable)
        assertEquals(old.maxBytes, uploadPolicy(newer, false).cap)
        assertFalse(uploadPolicy(newer.copy(chunkBytes = 0)).resumable)
        assertEquals(2_148_532_224L, partOffset(2049, chunk))
        assertEquals(402_848, partLength(saved.size, chunk, 2))
        assertEquals(1_451_424L, row(listOf(0, 2)).validate(saved).receivedBytes)
        assertEquals(saved, moshi.adapter(UploadResume::class.java).fromJson(moshi.adapter(UploadResume::class.java).toJson(saved)))
    }

    @Test fun sparseResumeForbiddenFastFallsBackAndLostCompletionChecksState() = runBlocking {
        MockWebServer().use { server ->
            server.enqueue(response(row(listOf(0, 2))))
            server.enqueue(MockResponse().setResponseCode(403))
            // Simulate a repeated part receipt after the previous response was lost.
            server.enqueue(MockResponse().setBody(moshi.adapter(PartReceipt::class.java).toJson(
                PartReceipt(1, sha256(bytes.copyOfRange(chunk, 2 * chunk)), true))))
            server.enqueue(MockResponse().setResponseCode(503))
            server.enqueue(response(row(listOf(0, 1, 2), "ready")))
            val progress = mutableListOf<UploadProgress>()
            val result = ResumableUpload(server.url("/api/v1/"), httpClient().build()).upload(
                saved, { source() }, { assertEquals(saved, it) }, { progress += it })
            assertEquals(upload, result)
            assertEquals(1_451_424L, progress.first().sent)
            assertEquals(saved.size, progress.last().sent)
            assertTrue(progress.all { it.sent <= saved.size })
            assertEquals("/api/v1/transfers/transfer-test", server.takeRequest().path)
            val fast = server.takeRequest()
            assertEquals("/api/v1/fast-parts/transfer-test/1", fast.path)
            assertEquals("synthetic-permit", fast.getHeader("X-BBA-Permit"))
            receipt(fast, 1)
            val normal = server.takeRequest()
            assertEquals("/api/v1/transfers/transfer-test/parts/1", normal.path)
            assertNull(normal.getHeader("X-BBA-Permit"))
            receipt(normal, 1)
            assertEquals("/api/v1/transfers/transfer-test/complete", server.takeRequest().path)
            assertEquals("GET", server.takeRequest().method)
            assertEquals(5, server.requestCount)
        }
    }

    @Test fun unauthorizedFastStopsAndRebuiltSessionReadsReadyWithoutSource() = runBlocking {
        MockWebServer().use { server ->
            server.enqueue(response(row(listOf(0, 2))))
            server.enqueue(MockResponse().setResponseCode(401))
            try {
                ResumableUpload(server.url("/api/v1/"), httpClient().build()).upload(saved, { source() }, {}, {})
                fail("Expected unauthorized")
            } catch (error: ApiFailure) { assertEquals(401, error.status) }
            assertEquals(2, server.requestCount)
            server.enqueue(response(row(listOf(0, 1, 2), "ready")))
            val restored = ResumableUpload(server.url("/api/v1/"), httpClient().build()).upload(
                saved, { error("Source not needed for ready") }, {}, {})
            assertEquals(upload, restored)
            assertEquals(3, server.requestCount)
            repeat(3) { assertNotEquals("DELETE", server.takeRequest().method) }
        }
    }

    @Test fun transientFastFailureUsesSamePartAndNormalConcurrencyIsBounded() = runBlocking {
        MockWebServer().use { server ->
            val partSize = 256 * 1024
            val parts = ((saved.size - 1) / partSize + 1).toInt()
            val fastCount = AtomicInteger()
            val active = AtomicInteger()
            val peak = AtomicInteger()
            val normalCount = AtomicInteger()
            server.dispatcher = object : Dispatcher() {
                override fun dispatch(request: RecordedRequest): MockResponse {
                    val path = request.path!!
                    return when {
                        request.method == "GET" -> response(row(emptyList()).copy(chunk = partSize, parts = parts))
                        path.contains("/fast-parts/") -> {
                            fastCount.incrementAndGet()
                            MockResponse().setResponseCode(503)
                        }
                        path.contains("/parts/") -> {
                            normalCount.incrementAndGet()
                            val running = active.incrementAndGet()
                            peak.updateAndGet { maxOf(it, running) }
                            try {
                                Thread.sleep(40)
                                receipt(request, path.substringAfterLast('/').toInt(), partSize)
                            } finally { active.decrementAndGet() }
                        }
                        path.endsWith("/complete") -> response(row(listOf(0, 1, 2), "ready").copy(
                            chunk = partSize, parts = parts, received = (0 until parts).toList()))
                        else -> MockResponse().setResponseCode(400)
                    }
                }
            }
            val result = ResumableUpload(server.url("/api/v1/"), httpClient().build()).upload(saved, { source() }, {}, {})
            assertEquals(upload, result)
            assertEquals(parts, normalCount.get())
            assertTrue(peak.get() in 1..3)
            assertTrue(fastCount.get() in 1..(parts * 2))
        }
    }

    @Test fun newTransferIsStoredBeforePartsAndPauseKeepsSessionForRestart() = runBlocking {
        MockWebServer().use { server ->
            val persisted = AtomicReference<UploadResume>()
            val putStarted = CompletableDeferred<Unit>()
            server.dispatcher = object : Dispatcher() {
                override fun dispatch(request: RecordedRequest): MockResponse = when (request.method) {
                    "POST" -> {
                        assertEquals("/api/v1/transfers", request.path)
                        assertEquals(TransferRequest(saved.name, saved.size, saved.sha256),
                            moshi.adapter(TransferRequest::class.java).fromJson(request.body.readUtf8()))
                        response(row(listOf(0, 2), permit = null))
                    }
                    "PUT" -> {
                        assertEquals(saved, persisted.get())
                        putStarted.complete(Unit)
                        MockResponse().setSocketPolicy(SocketPolicy.NO_RESPONSE)
                    }
                    "GET" -> response(row(listOf(0, 1, 2), "ready"))
                    else -> MockResponse().setResponseCode(400)
                }
            }
            val running = async {
                ResumableUpload(server.url("/api/v1/"), httpClient().build()).upload(
                    null, { PreparedUpload(saved.copy(transferId = null), source().read) },
                    { persisted.set(it) }, {})
            }
            withTimeout(5000) { putStarted.await() }
            running.cancelAndJoin()
            assertEquals(saved, persisted.get())
            val result = ResumableUpload(server.url("/api/v1/"), httpClient().build()).upload(
                persisted.get(), { error("Ready must not read local video") }, {}, {})
            assertEquals(upload, result)
            assertEquals(3, server.requestCount)
            assertEquals(listOf("POST", "PUT", "GET"), List(3) { server.takeRequest().method })
        }
    }

    @Test fun transferDraftRoundTripAndDiscardedAccountCannotWriteToNewAccount() = runBlocking {
        val adapter = moshi.adapter(DraftRecord::class.java)
        val draft = DraftRecord("test-draft", CaptureOptions(), transfer = saved)
        assertEquals(draft, adapter.fromJson(adapter.toJson(draft)))
        val oldAccount = AccountData()
        val newAccount = AccountData()
        var old: DraftRecord? = draft
        var fresh: DraftRecord? = null
        val oldSlot = RecoverySlot(oldAccount, { old }, { old = it })
        val newSlot = RecoverySlot(newAccount, { fresh }, { fresh = it })
        oldAccount.discard()
        try {
            oldSlot.save(draft.copy(transfer = saved.copy(transferId = "late")))
            fail("Discarded account accepted stale write")
        } catch (_: CancellationException) { }
        assertNull(newSlot.read())
        newSlot.save(DraftRecord("different-draft", CaptureOptions()))
        assertNull(newSlot.read()?.transfer)
        assertEquals(draft, old)
    }

    @Test fun meteredResumeDeclineThenConfirmKeepsConfirmedPartsAndCheckingIndeterminate() = runBlocking {
        MockWebServer().use { server ->
            val large = saved.copy(size = 50L * 1024 * 1024)
            val largeChunk = MAX_CHUNK_BYTES
            val partial = VideoTransfer(large.transferId!!, large.name, large.size, largeChunk,
                6L * largeChunk, parts = 7, received = (0..5).toList(), sha256 = large.sha256, state = "receiving")
            val ready = partial.copy(received = (0..6).toList(), receivedBytes = large.size,
                state = "ready", verified = large.sha256, upload = upload)
            val client = ResumableUpload(server.url("/api/v1/"), httpClient().build())
            var persisted = large
            server.enqueue(response(partial))
            try {
                client.upload(large, { error("Declined before local source") }, { error("Declined before save") }, {},
                    authorize = {
                        assertTrue(it.needsFileData)
                        assertTrue(needsUploadTrafficConfirmation(true, it.saved.size))
                        throw CancellationException("Declined")
                    })
                fail("Expected cancellation")
            } catch (_: CancellationException) { }
            assertEquals(large, persisted)
            assertEquals(1, server.requestCount)
            assertEquals("GET", server.takeRequest().method)
            assertTrue(needsUploadTrafficConfirmation(true, null))
            assertFalse(needsUploadTrafficConfirmation(true, large.size - 1))
            assertFalse(needsUploadTrafficConfirmation(false, large.size))

            val missing = ByteArray((large.size - partial.receivedBytes).toInt())
            server.enqueue(response(partial))
            server.enqueue(MockResponse().setBody(moshi.adapter(PartReceipt::class.java).toJson(PartReceipt(6, sha256(missing), false))))
            server.enqueue(response(ready))
            val progress = mutableListOf<UploadProgress>()
            var approvals = 0
            val result = client.upload(large, { PreparedUpload(large) { offset, length ->
                assertEquals(partial.receivedBytes, offset)
                assertEquals(missing.size, length)
                missing
            } }, { persisted = it }, { progress += it }, authorize = { approvals++ })
            assertEquals(upload, result)
            assertEquals(1, approvals)
            assertEquals(large, persisted)
            assertEquals(listOf("receiving", "checking", "receiving", "receiving", "ready"), progress.map { it.stage })
            val checking = progress[1]
            val checkingUi = Transfer(checking.sent, checking.total, checking.stage, checking.confirmedBytes, checking.sessionSent)
            assertNull(checkingUi.fraction)
            assertEquals(partial.receivedBytes, checkingUi.confirmedBytes)
            assertEquals(UploadStop.CHECK, uploadStop(false, true, checkingUi))
            assertEquals(missing.size.toLong(), progress.last().sessionSent)
            assertEquals(listOf("GET", "PUT", "POST"), List(3) { index ->
                server.takeRequest().also { if (index == 1) assertTrue(it.path!!.endsWith("/parts/6")) }.method
            })
        }
    }

    @Test fun expiredRestartRequiresApprovalBeforeSourceOrNewSession() = runBlocking {
        MockWebServer().use { server ->
            val client = ResumableUpload(server.url("/api/v1/"), httpClient().build())
            server.enqueue(MockResponse().setResponseCode(410))
            try {
                client.upload(saved, { error("No local source before approval") }, { error("Original ID must remain") }, {},
                    restartExpired = true, authorize = {
                        assertTrue(it.restartExpired && it.needsFileData)
                        assertEquals(saved, it.saved)
                        throw CancellationException("Declined")
                    })
                fail("Expected cancellation")
            } catch (_: CancellationException) { }
            assertEquals(1, server.requestCount)
            assertEquals("GET", server.takeRequest().method)

            server.enqueue(MockResponse().setResponseCode(410))
            server.enqueue(response(row(listOf(0, 1, 2), "ready").copy(id = "replacement")))
            var persisted = saved
            var approvals = 0
            assertEquals(upload, client.upload(saved, {
                assertEquals(saved, it)
                assertEquals(saved, persisted)
                source()
            }, { persisted = it }, {}, restartExpired = true, authorize = { approvals++ }))
            assertEquals(1, approvals)
            assertEquals("replacement", persisted.transferId)
            assertEquals(listOf("GET", "POST"), List(2) { server.takeRequest().method })
        }
    }

    @Test fun listReplacementDeclineOrSaveFailureLeavesDraftUntilConfirmed() = runBlocking {
        MockWebServer().use { server ->
            val original = DraftRecord("draft", CaptureOptions(), true, localUri = "content://synthetic/video",
                upload = upload, frame = 7, previewId = "preview", reference = listOf(1.0, 2.0))
            var stored = original
            var failSave = true
            val slot = RecoverySlot(AccountData(), { stored }, {
                if (failSave) throw java.io.IOException("Synthetic disk failure")
                stored = requireNotNull(it)
            })
            val draft = AnalysisDraft(original, draftStore = slot)
            val client = ResumableUpload(server.url("/api/v1/"), httpClient().build())
            val ready = row(listOf(0, 1, 2), "ready")
            repeat(3) { server.enqueue(response(ready)) }
            assertTrue(draft.replacementConflict(saved))
            try {
                client.upload(saved, { error("Ready") }, { error("Declined") }, {}, authorize = {
                    assertFalse(it.needsFileData)
                    throw CancellationException("Declined")
                })
                fail("Expected cancellation")
            } catch (_: CancellationException) { }
            assertEquals(original, draft.snapshot())
            try {
                client.upload(saved, { error("Ready") }, { error("Replacement failed") }, {}, authorize = { draft.adoptTransfer(it.saved) })
                fail("Expected save failure")
            } catch (_: java.io.IOException) { }
            assertEquals(original, draft.snapshot())
            assertEquals(original, slot.read())
            failSave = false
            assertEquals(upload, client.upload(saved, { error("Ready") }, {}, {}, authorize = { draft.adoptTransfer(it.saved) }))
            assertEquals(saved, draft.resume)
            assertFalse(draft.replacementConflict(saved))
            assertFalse(draft.selected)
            assertNull(draft.snapshot().reference)
            assertNull(draft.snapshot().previewId)
            assertEquals(draft.snapshot(), slot.read())
            assertEquals(listOf("GET", "GET", "GET"), List(3) { server.takeRequest().method })
        }
    }

    @Test fun stoppingPreparationKeepsIdAndReadyNeedsNoSourceOrTrafficConfirmation() = runBlocking {
        MockWebServer().use { server ->
            val client = ResumableUpload(server.url("/api/v1/"), httpClient().build())
            server.enqueue(response(row(listOf(0, 1, 2), "queued")))
            val queued = CompletableDeferred<Unit>()
            var persisted = saved
            val job = launch {
                client.upload(saved, { error("Queued must not read source") }, { persisted = it }, {
                    if (it.stage == "queued") queued.complete(Unit)
                }, authorize = { assertFalse(it.needsFileData) })
            }
            withTimeout(5000) { queued.await() }
            job.cancelAndJoin()
            assertEquals(saved, persisted)
            server.enqueue(response(row(listOf(0, 1, 2), "ready")))
            assertEquals(upload, client.upload(persisted, { error("Ready must not read source") }, {}, {},
                authorize = { assertFalse(it.needsFileData) }))
            for (stage in listOf("queued", "processing")) {
                val state = Transfer(saved.size, saved.size, stage, saved.size, 0)
                assertNull(state.fraction)
                assertEquals(UploadStop.WAIT, uploadStop(false, true, state))
            }
            assertEquals(UploadStop.LEGACY, uploadStop(false, false, Transfer(3, saved.size)))
            assertEquals(UploadStop.PAUSE, uploadStop(false, true, Transfer(3, saved.size)))
            assertNull(Transfer(3, 0).fraction)
            assertEquals(listOf("GET", "GET"), List(2) { server.takeRequest().method })
        }
    }
}
