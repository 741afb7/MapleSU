package dev.maplesu.manager.runtime.ultra

import dev.maplesu.manager.runtime.BoundedPageRead
import dev.maplesu.manager.runtime.PageReadDeadline
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import java.util.concurrent.TimeoutException
import java.util.concurrent.atomic.AtomicInteger
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.runInterruptible
import kotlinx.coroutines.withTimeout
import org.junit.Assert.*
import org.junit.Test

class UltraEnvironmentActionTest {
    @Test fun directWorkerDoesNotCreateAnInstallationDeadline() {
        assertNull(PageReadDeadline.currentNanos())
        val original = Any()
        assertSame(original, environmentActionOnWorker {
            assertNull(PageReadDeadline.currentNanos())
            original
        })
        assertNull(PageReadDeadline.currentNanos())
    }

    @Test fun installationActionHasNoDefaultDeadline() = runBlocking {
        val original = Any()
        assertSame(original, runUltraEnvironmentAction {
            assertNull(PageReadDeadline.currentNanos())
            delay(40L)
            runInterruptible(Dispatchers.IO) {
                environmentActionOnWorker {
                    assertNull(PageReadDeadline.currentNanos())
                    original
                }
            }
        })
        assertNull(PageReadDeadline.currentNanos())
    }

    @Test fun dispatchQueueTimeCannotRestartTheCapturedBudget() = runBlocking {
        val deadline = PageReadDeadline.context(20L)
        delay(40L)
        val calls = AtomicInteger()
        val error = runCatching {
            runUltraEnvironmentAction(deadline) { calls.incrementAndGet() }
        }.exceptionOrNull()
        assertTrue(error.toString(), error is TimeoutException)
        assertEquals(0, calls.get())
        assertNull(PageReadDeadline.currentNanos())
    }

    @Test fun workerRetainsAnExplicitCallerDeadlineWithoutReplacingIt() = runBlocking {
        val limit = System.nanoTime() + TimeUnit.SECONDS.toNanos(1)
        val context = PageReadDeadline.onWorker(limit) {
            PageReadDeadline.context(ULTRA_ENVIRONMENT_ACTION_TIMEOUT_MILLIS)
        }
        var receipt: Any? = null
        val original = Any()
        runUltraEnvironmentAction(context) {
            receipt = runInterruptible(Dispatchers.IO) {
                assertEquals(limit, PageReadDeadline.currentNanos())
                environmentActionOnWorker {
                    assertEquals(limit, PageReadDeadline.currentNanos())
                    original
                }
            }
            runInterruptible(Dispatchers.IO) { assertEquals(limit, PageReadDeadline.currentNanos()) }
        }
        assertSame(original, receipt)
        assertNull(PageReadDeadline.currentNanos())
    }

    @Test fun theFinalReadTimeoutPreservesTheReturnedWriteReceipt() = runBlocking {
        val original = Any()
        var written: Any? = null
        var published = false
        val interrupts = AtomicInteger()
        val error = runCatching {
            runUltraEnvironmentAction {
                written = runInterruptible(Dispatchers.IO) {
                    assertNull(PageReadDeadline.currentNanos())
                    original
                }
                runUltraEnvironmentAction(PageReadDeadline.context(100L)) {
                    runInterruptible(Dispatchers.IO) {
                        try { CountDownLatch(1).await() }
                        catch (cancelled: InterruptedException) { interrupts.incrementAndGet(); throw cancelled }
                    }
                }
                published = true
            }
        }.exceptionOrNull()
        assertTrue(error.toString(), error is TimeoutException)
        assertSame(original, written)
        assertEquals(1, interrupts.get())
        assertFalse(published)
    }

    @Test fun pageCancellationInterruptsTheActualWorkerAndSkipsReadback() = runBlocking {
        val entered = CountDownLatch(1)
        val release = CountDownLatch(1)
        val interrupted = AtomicInteger()
        val reads = AtomicInteger()
        val cleanups = AtomicInteger()
        val job = launch(Dispatchers.Default) {
            try {
                runUltraEnvironmentAction {
                    runInterruptible(Dispatchers.IO) {
                        entered.countDown()
                        try { release.await() }
                        catch (cancelled: InterruptedException) { interrupted.incrementAndGet(); throw cancelled }
                    }
                    reads.incrementAndGet()
                }
            } finally { cleanups.incrementAndGet() }
        }
        try {
            assertTrue(entered.await(2, TimeUnit.SECONDS))
            job.cancel(CancellationException("page left"))
            withTimeout(2000L) { job.join() }
        } finally {
            release.countDown()
            withTimeout(2000L) { job.join() }
        }
        assertEquals(1, interrupted.get())
        assertEquals(0, reads.get())
        assertEquals(1, cleanups.get())
    }

    @Test fun anUninterruptibleWriteRetainsRealOwnershipUntilItReturns() = runBlocking {
        val entered = CountDownLatch(1)
        val interrupted = CountDownLatch(1)
        val release = CountDownLatch(1)
        val cleanups = AtomicInteger()
        val reads = AtomicInteger()
        val job = launch(Dispatchers.Default) {
            try {
                runUltraEnvironmentAction {
                    runInterruptible(Dispatchers.IO) {
                        entered.countDown()
                        var done = false
                        while (!done) {
                            try { release.await(); done = true }
                            catch (_: InterruptedException) { interrupted.countDown() }
                        }
                    }
                    reads.incrementAndGet()
                }
            } finally { cleanups.incrementAndGet() }
        }
        var held = false
        try {
            assertTrue(entered.await(2, TimeUnit.SECONDS))
            job.cancel()
            assertTrue(interrupted.await(2, TimeUnit.SECONDS))
            held = !job.isCompleted && cleanups.get() == 0
        } finally {
            release.countDown()
            withTimeout(2000L) { job.join() }
        }
        assertTrue("Worker lifetime was replaced by early UI completion", held)
        assertEquals(1, cleanups.get())
        assertEquals(0, reads.get())
    }

    @Test fun aRealFailureKeepsItsIdentityAcrossTheDeadlineWrapper() = runBlocking {
        val original = IllegalStateException("first failure")
        val error = runCatching {
            runUltraEnvironmentAction {
                runInterruptible(Dispatchers.IO) { throw original }
            }
        }.exceptionOrNull()
        assertSame(original, error)
        assertNull(PageReadDeadline.currentNanos())
    }

    @Test fun explicitReadDeadlineLimitsWaitingForAnExistingSharedWorker() = runBlocking {
        val reader = BoundedPageRead<Int>(10_000L)
        val entered = CountDownLatch(1)
        val release = CountDownLatch(1)
        val finished = CountDownLatch(1)
        val calls = AtomicInteger()
        val first = launch(Dispatchers.Default) {
            reader.read("same") {
                calls.incrementAndGet()
                entered.countDown()
                try { release.await(); 1 } finally { finished.countDown() }
            }
        }
        try {
            assertTrue(entered.await(2, TimeUnit.SECONDS))
            first.cancel()
            withTimeout(2000L) { first.join() }
            val raw = launch(Dispatchers.Default + PageReadDeadline.context(40L)) {
                reader.read("same") { error("must reuse existing worker") }
            }
            delay(100L)
            assertFalse("The old page watchdog unexpectedly used the action deadline", raw.isCompleted)
            raw.cancel()
            withTimeout(2000L) { raw.join() }
            val error = runCatching {
                runUltraEnvironmentAction(PageReadDeadline.context(40L)) {
                    reader.read("same") { error("must reuse existing worker") }
                }
            }.exceptionOrNull()
            assertTrue(error.toString(), error is TimeoutException)
            assertEquals(1, calls.get())
            assertEquals(1L, finished.count)
        } finally {
            release.countDown()
            withTimeout(2000L) { first.join() }
            assertTrue(finished.await(2, TimeUnit.SECONDS))
        }
    }

}
