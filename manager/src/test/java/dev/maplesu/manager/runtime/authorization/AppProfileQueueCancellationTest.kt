package dev.maplesu.manager.runtime.authorization

import android.content.ContentResolver
import android.content.Context
import android.content.ContextWrapper
import android.content.pm.ApplicationInfo
import com.maplesu.core.ui.screen.appprofile.runAppProfileOperation
import dev.maplesu.manager.runtime.PageReadDeadline
import dev.maplesu.manager.runtime.SU_AUTH_LOCK_INTERRUPTED
import dev.maplesu.manager.runtime.ultra.UltraAuthorizationState
import dev.maplesu.manager.runtime.ultra.UltraSelfWhitelist
import dev.maplesu.manager.runtime.ultra.suAuthAdmissionLock
import java.io.File
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicInteger
import java.util.concurrent.atomic.AtomicReference
import java.util.concurrent.locks.ReentrantLock
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.withTimeout
import kotlinx.coroutines.withTimeoutOrNull
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test
import sun.misc.Unsafe

/** Real page IO boundary and real transaction queues; no native or device invocation is required. */
class AppProfileQueueCancellationTest {
    private class NoIoContext private constructor() : ContextWrapper(null) {
        var resolverCalls = 0
        var contextReads = 0

        override fun getContentResolver(): ContentResolver {
            resolverCalls++
            error("Queue cancellation reached session IPC")
        }

        override fun getApplicationContext(): Context {
            contextReads++
            error("Queue cancellation reached transport resolution")
        }

        override fun getApplicationInfo(): ApplicationInfo {
            contextReads++
            error("Queue cancellation reached transport identity")
        }
    }

    private fun noIoContext(): NoIoContext {
        val unsafe = Unsafe::class.java.getDeclaredField("theUnsafe")
            .apply { isAccessible = true }.get(null) as Unsafe
        return unsafe.allocateInstance(NoIoContext::class.java) as NoIoContext
    }

    private class HeldLock(private val lock: ReentrantLock) : AutoCloseable {
        private val entered = CountDownLatch(1)
        private val release = CountDownLatch(1)
        private val failure = AtomicReference<Throwable?>()
        val thread = Thread({
            lock.lock()
            try {
                entered.countDown()
                check(release.await(14, TimeUnit.SECONDS)) { "Holder fixture timed out" }
            } catch (error: Throwable) {
                failure.set(error)
            } finally {
                lock.unlock()
            }
        }, "app-profile-queue-holder")

        init {
            thread.start()
            if (!entered.await(2, TimeUnit.SECONDS)) {
                release.countDown()
                thread.join(2000)
                throw AssertionError("Holder fixture did not acquire the real lock", failure.get())
            }
        }

        override fun close() {
            release.countDown()
            thread.join(2000)
            assertFalse("Holder fixture leaked", thread.isAlive)
            failure.get()?.let { throw AssertionError("Holder fixture failed", it) }
        }
    }

    private class Trace {
        val worker = AtomicReference<Thread?>()
        val failure = AtomicReference<Throwable?>()
        val observedDeadline = AtomicReference<Long?>()
        val afterDeadline = AtomicReference<Long?>()
        val interrupted = AtomicReference(false)
        val cleanup = AtomicInteger()
        val cancelled = AtomicInteger()
        val published = AtomicInteger()
        val rootCalls = AtomicInteger()
        val identityChecks = AtomicInteger()
        val uidReads = AtomicInteger()
        val authority = AtomicReference<SuperuserControl.Result?>()
        val uidRead = AtomicReference<UltraAuthorizationState.RefreshResult?>()
    }

    private fun cancelQueued(name: String, lock: ReentrantLock, call: (Trace) -> Unit): Trace = runBlocking {
        val trace = Trace()
        val previousDeadline = PageReadDeadline.currentNanos()
        val nextDeadline = System.nanoTime() + TimeUnit.SECONDS.toNanos(10)
        val requestedDeadline = previousDeadline?.let { minOf(it, nextDeadline) } ?: nextDeadline
        val deadline = PageReadDeadline.onWorker(requestedDeadline) { PageReadDeadline.context(10_000L) }
        var fixtureQueued = false
        var returnedWhileHeld = false
        var holderStillHeld = false
        var leftQueueWhileHeld = false
        var cancelNanos = 0L
        var completedNanos = 0L
        val holder = HeldLock(lock)
        val job = launch(Dispatchers.Default) {
            try {
                runAppProfileOperation(deadline, if (name == "authority") Mutex() else null) {
                    trace.worker.set(Thread.currentThread())
                    trace.observedDeadline.set(PageReadDeadline.currentNanos())
                    call(trace)
                    trace.interrupted.set(Thread.currentThread().isInterrupted)
                }
                trace.published.incrementAndGet()
            } catch (_: CancellationException) {
                trace.cancelled.incrementAndGet()
            } catch (error: Throwable) {
                trace.failure.set(error)
            } finally {
                trace.afterDeadline.set(PageReadDeadline.currentNanos())
                trace.cleanup.incrementAndGet()
            }
        }
        try {
            val fixtureUntil = System.nanoTime() + TimeUnit.SECONDS.toNanos(2)
            while (System.nanoTime() < fixtureUntil && !job.isCompleted) {
                val worker = trace.worker.get()
                if (worker != null && lock.hasQueuedThread(worker)) {
                    fixtureQueued = true
                    break
                }
                delay(1)
            }
            if (fixtureQueued) {
                cancelNanos = System.nanoTime()
                job.cancel()
                returnedWhileHeld = withTimeoutOrNull(1000L) { job.join(); true } == true
                if (returnedWhileHeld) completedNanos = System.nanoTime()
                holderStillHeld = holder.thread.isAlive && lock.isLocked
                leftQueueWhileHeld = trace.worker.get()?.let { !lock.hasQueuedThread(it) } == true
            }
        } finally {
            job.cancel()
            try { holder.close() } finally { withTimeout(2000L) { job.join() } }
        }
        System.getProperty("maplesu.cancellation.evidence")?.let { directory ->
            val folder = File(directory)
            check(folder.isDirectory || folder.mkdirs())
            File(folder, "queue-$name.json").writeText(JSONObject()
                .put("qualification", "host page cancellation to actual JVM queue only")
                .put("fixtureQueued", fixtureQueued)
                .put("requestedDeadlineNanos", requestedDeadline.toString())
                .put("observedDeadlineNanos", trace.observedDeadline.get()?.toString() ?: JSONObject.NULL)
                .put("cancelNanos", cancelNanos.toString())
                .put("completedNanos", completedNanos.takeIf { it != 0L }?.toString() ?: JSONObject.NULL)
                .put("returnedWhileHolderHeld", returnedWhileHeld)
                .put("holderStillHeldAtObservation", holderStillHeld)
                .put("leftQueueBeforeHolderRelease", leftQueueWhileHeld)
                .put("workerInterruptedAtReturn", trace.interrupted.get())
                .put("cleanupCount", trace.cleanup.get()).put("cancelledCount", trace.cancelled.get())
                .put("publishedCount", trace.published.get()).put("rootCalls", trace.rootCalls.get())
                .put("identityChecks", trace.identityChecks.get()).put("uidReadCallbacks", trace.uidReads.get())
                .put("authorityCode", trace.authority.get()?.code ?: JSONObject.NULL)
                .put("uidReadCode", trace.uidRead.get()?.error ?: JSONObject.NULL)
                .put("exception", trace.failure.get()?.javaClass?.name ?: JSONObject.NULL)
                .put("holderAliveAfterCleanup", holder.thread.isAlive)
                .put("jobCompletedAfterCleanup", job.isCompleted).toString(2))
        }
        assertTrue("Fixture must establish the actual lock queue before cancel", fixtureQueued)
        trace.failure.get()?.let { throw AssertionError("Queued production operation failed", it) }
        assertTrue("Cancelled page retained the transaction queue", returnedWhileHeld)
        assertTrue("Cancellation must not terminate or release the holder", holderStillHeld)
        assertTrue("Waiter must leave before the holder releases", leftQueueWhileHeld)
        assertEquals(requestedDeadline, trace.observedDeadline.get())
        assertEquals(previousDeadline, trace.afterDeadline.get())
        assertEquals(previousDeadline, PageReadDeadline.currentNanos())
        assertTrue("Queue interruption must reach the real synchronous consumer", trace.interrupted.get())
        assertEquals(1, trace.cleanup.get())
        assertEquals(1, trace.cancelled.get())
        assertEquals(0, trace.published.get())
        assertEquals(0, trace.rootCalls.get())
        assertEquals(0, trace.identityChecks.get())
        assertEquals(0, trace.uidReads.get())
        assertFalse(holder.thread.isAlive)
        assertTrue(job.isCompleted)
        assertFalse(lock.isLocked)
        trace
    }

    @Test fun pageCancellationInterruptsTheAuthorityQueueBeforeAnyRootOrSessionIo() {
        val context = noIoContext()
        val trace = cancelQueued("authority", superuserTransactionLock) { observation ->
            val client = ManagerGrantFailureFixture.client {
                observation.rootCalls.incrementAndGet()
                error("Cancelled authority submitted Root")
            }
            // Authority cleanup rejects on this scope guard after the holder releases.
            val scope = ManagerGrantFailureFixture.scope(client) {
                observation.identityChecks.incrementAndGet()
                false
            }
            observation.authority.set(SuperuserControl.grant(context, 110124, scope))
        }
        val result = requireNotNull(trace.authority.get())
        assertEquals(SU_AUTH_LOCK_INTERRUPTED, result.code)
        assertTrue(result.rejectedBeforeSubmission)
        assertFalse(result.ok)
        assertFalse(result.pendingApply)
        assertEquals(0L, result.rev)
        assertEquals("", result.detail)
        assertEquals(0, context.resolverCalls)
        assertEquals(0, context.contextReads)
    }

    @Test fun pageCancellationInterruptsTheUidQueueBeforeTheActualClientPortReads() {
        val state = UltraAuthorizationState()
        val before = state.snapshot
        val trace = cancelQueued("uid", suAuthAdmissionLock) { observation ->
            // Old/red admission can reach the UID-read bridge after release; retain its read error.
            val client = ManagerGrantFailureFixture.client(current = {
                observation.identityChecks.incrementAndGet()
                false
            }) {
                observation.rootCalls.incrementAndGet()
                error("Cancelled UID query submitted Root")
            }
            val port = UltraSelfWhitelist.clientPort(client) { observation.uidReads.incrementAndGet() }
            observation.uidRead.set(state.refreshDetailed(port))
        }
        val result = requireNotNull(trace.uidRead.get())
        assertEquals(SU_AUTH_LOCK_INTERRUPTED, result.error)
        assertNull(result.readReceipt)
        assertEquals(before, state.snapshot)
    }
}
