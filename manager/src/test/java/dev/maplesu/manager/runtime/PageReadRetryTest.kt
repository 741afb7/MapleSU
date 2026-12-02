package dev.maplesu.manager.runtime

import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import java.util.concurrent.TimeoutException
import java.util.concurrent.atomic.AtomicInteger
import kotlinx.coroutines.*
import org.junit.Assert.*
import org.junit.Test

class PageReadRetryTest {
    @Test fun timeoutThenBusyThenSuccessUsesTheThirdRead() = runBlocking {
        val reads = BoundedPageRead<String>(900)
        var calls = 0
        assertEquals("ready", reads.read("activation") {
            when (++calls) {
                1 -> throw TimeoutException("native timeout")
                2 -> error("MAPLESU_SDK_BUSY")
                else -> "ready"
            }
        })
        assertEquals(3, calls)
    }
    @Test fun threeTransientFailuresPreserveTheFinalOriginalException() = runBlocking {
        val reads = BoundedPageRead<String>(900)
        val failures = List(3) { TimeoutException("native-original-$it") }
        var calls = 0
        val actual = runCatching { reads.read(null) { throw failures[calls++] } }.exceptionOrNull()
        assertEquals(3, calls)
        assertSame(failures[2], actual)
    }
    @Test fun returnedResultFailuresAlsoRetryExactlyTwice() = runBlocking {
        val reads = BoundedPageRead<Result<String>>(900)
        var calls = 0
        val result = reads.readResult(null) {
            if (++calls < 3) Result.failure(IllegalStateException("MAPLESU_SDK_DEADLINE_EXCEEDED"))
            else Result.success("ready")
        }
        assertEquals("ready", result.getOrThrow())
        assertEquals(3, calls)
    }
    @Test fun finalReturnedFailurePreservesItsOriginalInstance() = runBlocking {
        val reads = BoundedPageRead<Result<String>>(900)
        val failures = List(3) { IllegalStateException("MAPLESU_SDK_BUSY:$it") }
        var calls = 0
        val result = reads.readResult(null) { Result.failure(failures[calls++]) }
        assertEquals(3, calls)
        assertSame(failures[2], result.exceptionOrNull())
    }
    @Test fun permanentBackendFailureIsNotRetried() = runBlocking {
        val reads = BoundedPageRead<String>(900)
        val failure = IllegalStateException("MODULE_LIST:EACCES:-13")
        var calls = 0
        assertSame(failure, runCatching { reads.read(null) { calls++; throw failure } }.exceptionOrNull())
        assertEquals(1, calls)
    }
    @Test fun changedActivationIsNotRetried() = runBlocking {
        val reads = BoundedPageRead<String>(900)
        var calls = 0
        val failure = runCatching { reads.read("old") { calls++; error("PAGE_QUERY_CONTEXT_CHANGED") } }.exceptionOrNull()
        assertEquals("PAGE_QUERY_CONTEXT_CHANGED", failure?.message)
        assertEquals(1, calls)
    }
    @Test fun ambiguousNumericSdkFailureIsNotAssumedTransient() = runBlocking {
        val reads = BoundedPageRead<String>(900)
        var calls = 0
        assertEquals("MODULE_POLICY_ROOT:-19999", runCatching {
            reads.read(null) { calls++; error("MODULE_POLICY_ROOT:-19999") }
        }.exceptionOrNull()?.message)
        assertEquals(1, calls)
    }
    @Test fun pendingCommitAndClosedSessionAreNotRetried() = runBlocking {
        for (code in listOf("EINPROGRESS", "PENDING", "SDK_IDENTITY_SCOPE_CHANGED", "SESSION_CLOSED", "QUARANTINED")) {
            val reads = BoundedPageRead<String>(900)
            var calls = 0
            assertEquals(code, runCatching { reads.read(null) { calls++; error(code) } }.exceptionOrNull()?.message)
            assertEquals(1, calls)
        }
    }
    @Test fun socketTimeoutMayRetryARead() = runBlocking {
        val reads = BoundedPageRead<String>(900)
        var calls = 0
        assertEquals("ready", reads.read(null) {
            if (++calls < 3) throw java.net.SocketTimeoutException("socket timeout") else "ready"
        })
        assertEquals(3, calls)
    }
    @Test fun callerCancellationDuringRetryDelayStopsFurtherDispatch() = runBlocking {
        val reads = BoundedPageRead<String>(3_000)
        val entered = CompletableDeferred<Unit>()
        var calls = 0
        val caller = launch(start = CoroutineStart.UNDISPATCHED) {
            runCatching { reads.read(null) { calls++; entered.complete(Unit); error("MAPLESU_SDK_BUSY") } }
        }
        entered.await()
        delay(20)
        caller.cancelAndJoin()
        delay(150)
        assertEquals(1, calls)
        assertTrue(caller.isCancelled)
    }
    @Test fun aNativeReadStillInFlightIsNotDispatchedAgainOnTimeout() = runBlocking {
        val reads = BoundedPageRead<String>(180)
        val release = CountDownLatch(1)
        val calls = AtomicInteger()
        try {
            assertTrue(runCatching {
                reads.read(null) { calls.incrementAndGet(); release.await(2, TimeUnit.SECONDS); "late" }
            }.exceptionOrNull() is TimeoutException)
            assertEquals(1, calls.get())
        } finally { release.countDown() }
    }
    @Test fun externalTimeoutRetainsCancellationAndDoesNotRestartTheWorker() = runBlocking {
        val reads = BoundedPageRead<String>(900)
        val release = CompletableDeferred<Unit>()
        var calls = 0
        try {
            val error = runCatching { withTimeout(40) { reads.read(null) { calls++; release.await(); "late" } } }.exceptionOrNull()
            assertTrue(error is TimeoutCancellationException)
            assertEquals(1, calls)
        } finally { release.complete(Unit) }
    }
    @Test fun callerDeadlineIsNeverRenewedByRetries() = runBlocking {
        val reads = BoundedPageRead<String>(900)
        val start = System.nanoTime()
        val error = withContext(PageReadDeadline.context(70)) {
            runCatching { reads.read(null) { delay(1_000); "late" } }.exceptionOrNull()
        }
        assertTrue(error is TimeoutException)
        assertTrue(TimeUnit.NANOSECONDS.toMillis(System.nanoTime() - start) < 300)
    }
    @Test fun successNeedsOnlyOneDispatch() = runBlocking {
        val reads = BoundedPageRead<String>(900)
        var calls = 0
        assertEquals("ready", reads.read(null) { calls++; "ready" })
        assertEquals(1, calls)
    }
    @Test fun returnedPermanentFailureNeedsOnlyOneDispatch() = runBlocking {
        val reads = BoundedPageRead<Result<String>>(900)
        val failure = IllegalArgumentException("INVALID_UID")
        var calls = 0
        assertSame(failure, reads.readResult(null) { calls++; Result.failure(failure) }.exceptionOrNull())
        assertEquals(1, calls)
    }
    @Test fun anExpiredInheritedDeadlineDispatchesNoRead() = runBlocking {
        val reads = BoundedPageRead<String>(900)
        var calls = 0
        val error = withContext(PageReadDeadline.context(0)) {
            runCatching { reads.read(null) { calls++; "late" } }.exceptionOrNull()
        }
        assertTrue(error is TimeoutException)
        assertEquals(0, calls)
    }
    @Test fun aLateReadCompletesWithinTheSameFlightDuringTheRetryBudget() = runBlocking {
        val reads = BoundedPageRead<String>(600)
        var calls = 0
        val result = reads.read(null) { calls++; delay(250); "ready" }
        assertEquals("ready", result)
        assertEquals(1, calls)
    }

    @Test fun actualOkHttpTimeoutRetriesWithoutChangingTheOriginalError() = runBlocking {
        val reads = BoundedPageRead<String>(900)
        val errors = List(3) { java.io.InterruptedIOException(if (it == 1) "deadline reached" else "timeout") }
        var calls = 0
        assertSame(errors[2], runCatching { reads.read(null) { throw errors[calls++] } }.exceptionOrNull())
        assertEquals(3, calls)
    }
    @Test fun plainInterruptedIoDoesNotBecomeATimeoutRetry() = runBlocking {
        val reads = BoundedPageRead<String>(900)
        val error = java.io.InterruptedIOException("interrupted")
        var calls = 0
        assertSame(error, runCatching { reads.read(null) { calls++; throw error } }.exceptionOrNull())
        assertEquals(1, calls)
    }

    @Test fun terminalFailureDoesNotRetryEvenWithATimeoutCause() = runBlocking {
        for (code in listOf("SDK_IDENTITY_SCOPE_CHANGED", "PAGE_QUERY_CONTEXT_CHANGED", "SESSION_CLOSED", "QUARANTINED", "PENDING")) {
            val reads = BoundedPageRead<String>(900)
            val error = IllegalStateException(code, TimeoutException("TIMEOUT"))
            var calls = 0
            assertSame(error, runCatching { reads.read(null) { calls++; throw error } }.exceptionOrNull())
            assertEquals(1, calls)
        }
    }
    @Test fun terminalReceiptWinsOverBusyDetail() = runBlocking {
        for (code in listOf("SDK_IDENTITY_SCOPE_CHANGED", "PAGE_QUERY_CONTEXT_CHANGED", "SESSION_CLOSED", "QUARANTINED", "EINPROGRESS")) {
            val reads = BoundedPageRead<Result<String>>(900)
            val error = IllegalStateException("$code:MAPLESU_SDK_BUSY")
            var calls = 0
            assertSame(error, reads.readResult(null) { calls++; Result.failure(error) }.exceptionOrNull())
            assertEquals(1, calls)
        }
    }
    @Test fun interruptedReadKeepsItsOriginalFailureWithoutRetries() = runBlocking {
        val reads = BoundedPageRead<String>(900)
        val error = InterruptedException("MAPLESU_SDK_BUSY")
        var calls = 0
        assertSame(error, runCatching { reads.read(null) { calls++; throw error } }.exceptionOrNull())
        assertEquals(1, calls)
    }
    @Test fun backendLocalTimeoutMayRetryButCallerRemainsActive() = runBlocking {
        val reads = BoundedPageRead<String>(900)
        var calls = 0
        assertEquals("ready", reads.read(null) {
            if (++calls < 3) withTimeout(10) { delay(500); "late" } else "ready"
        })
        assertEquals(3, calls)
        currentCoroutineContext().ensureActive()
    }

}
