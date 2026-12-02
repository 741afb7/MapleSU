package com.maplesu.core.ui.screen.appprofile

import android.content.Context
import android.content.ContextWrapper
import com.maplesu.core.Natives
import dev.maplesu.manager.ksu.BlockedNativesFacadePort
import dev.maplesu.manager.ksu.NativesFacade
import dev.maplesu.manager.ksu.NativesFacadePort
import dev.maplesu.manager.ksu.NativesFacadeTarget
import dev.maplesu.manager.runtime.PageReadDeadline
import dev.maplesu.manager.workmode.WorkMode
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicInteger
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.TimeoutCancellationException
import kotlinx.coroutines.launch
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.withTimeout
import kotlinx.coroutines.withTimeoutOrNull
import org.junit.After
import org.junit.Assert.*
import org.junit.Test
import sun.misc.Unsafe

class AppProfileOperationCancellationTest {
    private class Port(val write: () -> Boolean) : NativesFacadePort by BlockedNativesFacadePort {
        val writes = AtomicInteger()
        val reads = AtomicInteger()
        val enabledReads = AtomicInteger()
        override fun setAppProfile(profile: Natives.Profile?): Boolean {
            writes.incrementAndGet()
            return write()
        }
        override fun getAppProfile(key: String?, uid: Int): Natives.Profile {
            reads.incrementAndGet()
            return Natives.Profile(requireNotNull(key), uid, allowSu = false).apply { currentReadCode = 0 }
        }
        override fun isSuEnabled(): Boolean {
            enabledReads.incrementAndGet()
            return true
        }
    }

    @After fun reset() {
        NativesFacade.resetForTest()
        Thread.interrupted()
    }

    private fun context(): Context {
        val unsafe = Unsafe::class.java.getDeclaredField("theUnsafe").apply { isAccessible = true }.get(null) as Unsafe
        return unsafe.allocateInstance(ContextWrapper::class.java) as Context
    }

    private fun profile() = Natives.Profile("fixture.target", 110123, allowSu = true)
    private fun install(port: Port) = NativesFacade.installForTest(NativesFacadeTarget.KSU, port)

    @Test fun pageCancellationInterruptsTheActualWriteAndSkipsReadback() = runBlocking {
        val entered = CountDownLatch(1)
        val release = CountDownLatch(1)
        val interrupts = AtomicInteger()
        val cleanups = AtomicInteger()
        val progress = AppProfileWriteProgress()
        val mutex = Mutex()
        val port = Port {
            entered.countDown()
            try { release.await() } catch (interrupted: InterruptedException) { interrupts.incrementAndGet() }
            true
        }
        install(port)
        val before = PageReadDeadline.currentNanos()
        val deadline = PageReadDeadline.context(10_000L)
        val job = launch(Dispatchers.Default) {
            try {
                runAppProfileOperation(deadline, mutex) { operation ->
                    performAppProfileWrite(context(), profile(), false, WorkMode.KSU, { true }, operation, progress)
                }
            } finally { cleanups.incrementAndGet() }
        }
        var stopped = false
        try {
            assertTrue("Actual write entered", entered.await(2, TimeUnit.SECONDS))
            job.cancel()
            stopped = withTimeoutOrNull(1_000L) { job.join(); true } == true
        } finally {
            release.countDown()
            withTimeout(2_000L) { job.join() }
        }
        assertTrue("Page cancellation promptly leaves the interruptible worker", stopped)
        assertEquals(1, interrupts.get())
        assertEquals(1, port.writes.get())
        assertTrue(progress.written!!.decisionCommitted)
        assertFalse(progress.written!!.commitUnknown)
        assertNull(progress.observed)
        assertNull(progress.enabled)
        assertEquals(0, port.reads.get())
        assertEquals(0, port.enabledReads.get())
        assertEquals(1, cleanups.get())
        assertFalse(mutex.isLocked)
        assertEquals(before, PageReadDeadline.currentNanos())
    }

    @Test fun theOriginalDeadlineInterruptsTheActualWriteWithoutReplacingItsReceipt() = runBlocking {
        val entered = CountDownLatch(1)
        val release = CountDownLatch(1)
        val interrupts = AtomicInteger()
        val timeouts = AtomicInteger()
        val cleanups = AtomicInteger()
        val progress = AppProfileWriteProgress()
        val mutex = Mutex()
        val port = Port {
            entered.countDown()
            try { release.await() } catch (interrupted: InterruptedException) { interrupts.incrementAndGet() }
            true
        }
        install(port)
        val before = PageReadDeadline.currentNanos()
        val deadline = PageReadDeadline.context(500L)
        val job = launch(Dispatchers.Default) {
            try {
                runAppProfileOperation(deadline, mutex) { operation ->
                    performAppProfileWrite(context(), profile(), false, WorkMode.KSU, { true }, operation, progress)
                }
            } catch (timeout: TimeoutCancellationException) { timeouts.incrementAndGet() }
            finally { cleanups.incrementAndGet() }
        }
        var stopped = false
        try {
            assertTrue("Actual write entered before the shared deadline", entered.await(2, TimeUnit.SECONDS))
            stopped = withTimeoutOrNull(1_200L) { job.join(); true } == true
        } finally {
            release.countDown()
            withTimeout(2_000L) { job.join() }
        }
        assertTrue("Original deadline must interrupt the synchronous worker", stopped)
        assertEquals(1, interrupts.get())
        assertEquals(1, timeouts.get())
        assertTrue(progress.submitted)
        assertTrue(progress.written!!.decisionCommitted)
        assertFalse(progress.written!!.commitUnknown)
        assertEquals(0, port.reads.get())
        assertEquals(0, port.enabledReads.get())
        assertNull(progress.observed)
        assertNull(progress.enabled)
        assertEquals(1, cleanups.get())
        assertFalse(mutex.isLocked)
        assertEquals(before, PageReadDeadline.currentNanos())
    }

    @Test fun cancelledNonInterruptibleWriteStaysInFlightUntilItReallyReturns() = runBlocking {
        val entered = CountDownLatch(1)
        val interrupted = CountDownLatch(1)
        val release = CountDownLatch(1)
        val progress = AppProfileWriteProgress()
        val mutex = Mutex()
        val cleanups = AtomicInteger()
        val port = Port {
            entered.countDown()
            var done = false
            while (!done) {
                try { release.await(); done = true }
                catch (cancelled: InterruptedException) { interrupted.countDown() }
            }
            true
        }
        install(port)
        val job = launch(Dispatchers.Default) {
            try {
                runAppProfileOperation(PageReadDeadline.context(10_000L), mutex) { operation ->
                    performAppProfileWrite(context(), profile(), false, WorkMode.KSU, { true }, operation, progress)
                }
            } finally { cleanups.incrementAndGet() }
        }
        var held = false
        try {
            assertTrue(entered.await(2, TimeUnit.SECONDS))
            job.cancel()
            interrupted.await(500, TimeUnit.MILLISECONDS)
            held = mutex.isLocked && !job.isCompleted && cleanups.get() == 0
        } finally {
            release.countDown()
            withTimeout(2_000L) { job.join() }
        }
        assertTrue("The real synchronous write retains serial ownership", held)
        assertEquals(1, port.writes.get())
        assertTrue(progress.written!!.decisionCommitted)
        assertNull(progress.observed)
        assertEquals(0, port.reads.get())
        assertEquals(0, port.enabledReads.get())
        assertEquals(1, cleanups.get())
        assertFalse(mutex.isLocked)
    }

    @Test fun theCapturedAbsoluteBudgetCoversSerialQueueWaiting() = runBlocking {
        val mutex = Mutex(locked = true)
        val entered = CountDownLatch(1)
        val calls = AtomicInteger()
        val expired = AtomicInteger()
        val cleanups = AtomicInteger()
        val deadline = PageReadDeadline.context(80L)
        val before = PageReadDeadline.currentNanos()
        val job = launch(Dispatchers.Default) {
            entered.countDown()
            try {
                runAppProfileOperation(deadline, mutex) { calls.incrementAndGet() }
            } catch (timeout: TimeoutCancellationException) { expired.incrementAndGet() }
            finally { cleanups.incrementAndGet() }
        }
        var stopped = false
        try {
            assertTrue(entered.await(2, TimeUnit.SECONDS))
            stopped = withTimeoutOrNull(700L) { job.join(); true } == true
        } finally {
            mutex.unlock()
            withTimeout(2_000L) { job.join() }
        }
        assertTrue("Queue wait consumes the original budget", stopped)
        assertEquals(0, calls.get())
        assertEquals(1, expired.get())
        assertEquals(1, cleanups.get())
        assertEquals(before, PageReadDeadline.currentNanos())
    }

    @Test fun anExpiredCapturedBudgetNeverStartsTheBackend() = runBlocking {
        var calls = 0
        val before = PageReadDeadline.currentNanos()
        var expired = false
        try {
            runAppProfileOperation(PageReadDeadline.context(0L)) { calls++ }
        } catch (timeout: TimeoutCancellationException) { expired = true }
        assertTrue(expired)
        assertEquals(0, calls)
        assertEquals(before, PageReadDeadline.currentNanos())
    }

    @Test fun aNormalWriteKeepsItsReadbackAndEnabledChecks() = runBlocking {
        val progress = AppProfileWriteProgress()
        val port = Port { true }
        install(port)
        val before = PageReadDeadline.currentNanos()
        runAppProfileOperation(PageReadDeadline.context(10_000L), Mutex()) { operation ->
            performAppProfileWrite(context(), profile(), false, WorkMode.KSU, { true }, operation, progress)
        }
        assertTrue(progress.submitted)
        assertTrue(progress.written!!.succeeded)
        assertNotNull(progress.observed)
        assertEquals(true, progress.enabled)
        assertEquals(1, port.writes.get())
        assertEquals(1, port.reads.get())
        assertEquals(1, port.enabledReads.get())
        assertEquals(before, PageReadDeadline.currentNanos())
    }
}
