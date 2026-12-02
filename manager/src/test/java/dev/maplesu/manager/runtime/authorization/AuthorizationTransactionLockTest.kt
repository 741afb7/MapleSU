package dev.maplesu.manager.runtime.authorization

import dev.maplesu.manager.litehidden.SuAuthOutcome
import dev.maplesu.manager.litehidden.UltraEnvSuAuth
import dev.maplesu.manager.runtime.PageReadDeadline
import dev.maplesu.manager.runtime.SU_AUTH_LOCK_DEADLINE_EXCEEDED
import dev.maplesu.manager.runtime.SU_AUTH_LOCK_INTERRUPTED
import dev.maplesu.manager.runtime.ultra.NativeReceipt
import dev.maplesu.manager.runtime.ultra.SuAuthPort
import dev.maplesu.manager.runtime.ultra.SuExecResult
import dev.maplesu.manager.runtime.ultra.SuUidProfile
import dev.maplesu.manager.runtime.ultra.UltraAuthorizationState
import dev.maplesu.manager.runtime.ultra.UltraSelfWhitelist
import dev.maplesu.manager.runtime.ultra.suAuthAdmissionLock
import dev.maplesu.manager.runtime.ultra.suAuthTransactionLock
import dev.maplesu.manager.runtime.withPageDeadline
import java.io.File
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicInteger
import java.util.concurrent.atomic.AtomicReference
import java.util.concurrent.locks.ReentrantLock
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test

/** Actual transaction methods execute; Android and the held Root/UID IO boundaries are fixtures. */
class AuthorizationTransactionLockTest {
    private val context get() = ManagerGrantFailureFixture.context()

    private class HeldCall(val action: (CountDownLatch, CountDownLatch) -> Unit) : AutoCloseable {
        private val entered = CountDownLatch(1)
        private val release = CountDownLatch(1)
        private val failure = AtomicReference<Throwable?>()
        val thread = Thread({
            try { action(entered, release) } catch (error: Throwable) { failure.set(error) }
        }, "authorization-fixture-holder")

        init {
            thread.start()
            if (!entered.await(2, TimeUnit.SECONDS)) {
                release.countDown()
                thread.join(2000)
                throw AssertionError("Holder did not enter production IO", failure.get())
            }
        }

        override fun close() {
            release.countDown()
            thread.join(2000)
            assertFalse("Holder leaked", thread.isAlive)
            failure.get()?.let { throw AssertionError("Holder failed", it) }
        }
    }

    private fun heldAuthority(): HeldCall = HeldCall { entered, release ->
        val client = ManagerGrantFailureFixture.client {
            entered.countDown()
            check(release.await(14, TimeUnit.SECONDS))
            SuExecResult(-1, "controlled holder timeout", timedOut = true)
        }
        val result = SuperuserControl.grant(context, 110123, ManagerGrantFailureFixture.scope(client))
        assertEquals("ULTRA_ROOT_FAILED:MAPLESU_ROOT_COMMAND_TIMEOUT;sdkCode=-1001", result.detail)
    }

    private fun heldUidRead(state: UltraAuthorizationState = UltraAuthorizationState()): HeldCall =
        HeldCall { entered, release ->
            val port = object : NoIoPort() {
                override fun uidProfiles(): List<SuUidProfile> {
                    entered.countDown()
                    check(release.await(14, TimeUnit.SECONDS))
                    return listOf(SuUidProfile(110123, true, "fixture.existing"))
                }
            }
            assertTrue(state.refreshDetailed(port).succeeded)
        }

    private open class NoIoPort : SuAuthPort {
        override val supportsUidProfiles = true
        override fun uidProfiles(): List<SuUidProfile>? = error("Queue rejection submitted a UID read")
        override fun snapshot(): List<String>? = error("Queue rejection submitted a package read")
        override fun add(packageName: String): NativeReceipt = error("Queue rejection submitted add")
        override fun remove(packageName: String): NativeReceipt = error("Queue rejection submitted remove")
        override fun setUidProfile(uid: Int, packageName: String, allow: Boolean): NativeReceipt =
            error("Queue rejection submitted a profile write")
    }

    private fun tenSecondQueue(name: String, holder: HeldCall, call: () -> Unit) {
        holder.use {
            val started = System.nanoTime()
            val deadline = started + TimeUnit.SECONDS.toNanos(10)
            val done = CountDownLatch(1)
            val failure = AtomicReference<Throwable?>()
            var finished = 0L
            val waiter = Thread({
                try { PageReadDeadline.onWorker(deadline) { call() } }
                catch (error: Throwable) { failure.set(error) }
                finally { finished = System.nanoTime(); done.countDown() }
            }, "authorization-$name-waiter")
            waiter.start()
            // This is observation/cleanup scheduling allowance, never a new production deadline.
            val returnedWhileHeld = done.await(11, TimeUnit.SECONDS)
            if (!returnedWhileHeld) waiter.interrupt()
            waiter.join(2000)
            val document = JSONObject().put("name", name).put("qualification", "host transaction queue only")
                .put("deadlineNanos", deadline.toString()).put("startedNanos", started.toString())
                .put("finishedNanos", finished.toString()).put("elapsedNanos", (finished - started).toString())
                .put("deadlineOverrunNanos", (finished - deadline).toString())
                .put("returnedBeforeHolderRelease", returnedWhileHeld).put("holderStillAlive", holder.thread.isAlive)
                .put("waiterAlive", waiter.isAlive).put("exception", failure.get()?.toString() ?: JSONObject.NULL)
            System.getProperty("maplesu.lock.evidence")?.let { path ->
                File(path).apply { check(isDirectory || mkdirs()) }.resolve("$name.json").writeText(document.toString(2))
            }
            assertTrue("Queue retained the waiter past the inherited deadline", returnedWhileHeld)
            assertFalse("Waiter leaked", waiter.isAlive)
            failure.get()?.let { throw AssertionError("Waiter failed", it) }
            assertTrue("Timed admission should consume the existing budget", finished >= deadline)
        }
    }

    @Test fun authorityQueueReturnsWithoutReleasingItsHolderOrSubmittingRoot() {
        val calls = AtomicInteger()
        tenSecondQueue("authority-commit", heldAuthority()) {
            val client = ManagerGrantFailureFixture.client { calls.incrementAndGet(); error("Unexpected Root") }
            val result = SuperuserControl.grant(context, 110124, ManagerGrantFailureFixture.scope(client))
            assertEquals(SU_AUTH_LOCK_DEADLINE_EXCEEDED, result.code)
            assertFalse(result.ok)
            assertFalse(result.pendingApply)
            assertEquals(0L, result.rev)
            assertTrue(result.rejectedBeforeSubmission)
            assertEquals(0, calls.get())
        }
    }

    @Test fun uidReadQueueReturnsWithoutAnInventedSdkReceipt() {
        tenSecondQueue("uid-read", heldUidRead()) {
            val client = ManagerGrantFailureFixture.client { error("UID read submitted Root") }
            val result = UltraAuthorizationState().refreshDetailed(UltraSelfWhitelist.clientPort(client))
            assertEquals(SU_AUTH_LOCK_DEADLINE_EXCEEDED, result.error)
            assertNull(result.readReceipt)
        }
    }

    @Test fun expiredControlGrantMigrationAndReconcileLeaveThePendingMarkerIntact() {
        SuperuserControl.markPending(context)
        val marker = File(context.dataDir, "superuser-pending-apply")
        val before = marker.readBytes()
        val client = ManagerGrantFailureFixture.client { error("Expired admission submitted Root") }
        val scope = ManagerGrantFailureFixture.scope(client)
        PageReadDeadline.onWorker(System.nanoTime() - 1) {
            assertEquals(SU_AUTH_LOCK_DEADLINE_EXCEEDED, SuperuserControl.grant(context, 110124, scope).code)
            assertEquals(SU_AUTH_LOCK_DEADLINE_EXCEEDED, SuperuserControl.migrate(context, scope).code)
            assertFalse(SuperuserControl.reconcilePending(context, scope, force = true))
        }
        assertArrayEquals(before, marker.readBytes())
        marker.delete()
    }

    @Test fun allSharedUidLockConsumersRejectBeforeIoAndKeepAnExistingObservation() {
        val state = UltraAuthorizationState()
        val existing = listOf(SuUidProfile(110123, true, "fixture.existing"))
        assertTrue(state.refreshDetailed(object : NoIoPort() {
            override fun uidProfiles() = existing
        }).succeeded)
        val before = state.snapshot
        heldUidRead().use {
            PageReadDeadline.onWorker(System.nanoTime() + TimeUnit.MILLISECONDS.toNanos(100)) {
                val read = state.refreshDetailed(NoIoPort())
                val legacy = state.setGranted(NoIoPort(), "fixture.new", true)
                val uid = state.setUidGranted(NoIoPort(), 110124, "fixture.new", true, durableDecisionCommitted = true)
                val self = UltraSelfWhitelist.ensure(NoIoPort(), "fixture.manager", force = true)
                assertEquals(SU_AUTH_LOCK_DEADLINE_EXCEEDED, read.error)
                assertNull(read.readReceipt)
                for (attempt in listOf(legacy, uid)) {
                    assertEquals(SU_AUTH_LOCK_DEADLINE_EXCEEDED, attempt.error)
                    assertNull(attempt.receipt)
                    assertNull(attempt.readReceipt)
                    assertFalse(attempt.decisionCommitted)
                    assertFalse(attempt.commitUnknown)
                }
                assertEquals(SU_AUTH_LOCK_DEADLINE_EXCEEDED, self.failure)
                assertFalse(self.attempted)
                assertNull(self.receipt)
                assertEquals(before, state.snapshot)
            }
        }
    }

    private fun interruptQueued(lock: ReentrantLock, call: () -> String?) {
        val done = CountDownLatch(1)
        val failure = AtomicReference<Throwable?>()
        var code: String? = null
        var interrupted = false
        val waiter = Thread({
            try { code = call(); interrupted = Thread.currentThread().isInterrupted }
            catch (error: Throwable) { failure.set(error) }
            finally { done.countDown() }
        }, "authorization-interrupted-waiter")
        waiter.start()
        val until = System.nanoTime() + TimeUnit.SECONDS.toNanos(2)
        while (!lock.hasQueuedThread(waiter) && done.count != 0L && System.nanoTime() < until) Thread.yield()
        assertTrue("Waiter did not enter actual lock queue", lock.hasQueuedThread(waiter))
        waiter.interrupt()
        assertTrue("Interrupted waiter retained the queue", done.await(2, TimeUnit.SECONDS))
        waiter.join(2000)
        failure.get()?.let { throw AssertionError("Waiter failed", it) }
        assertEquals(SU_AUTH_LOCK_INTERRUPTED, code)
        assertTrue("Interrupted status was lost", interrupted)
        assertFalse(waiter.isAlive)
    }

    @Test fun interruptingAnAuthorityWaiterWithoutADeadlineDoesNotCancelTheHolder() {
        heldAuthority().use {
            interruptQueued(superuserTransactionLock) {
                val client = ManagerGrantFailureFixture.client { error("Interrupted queue submitted Root") }
                SuperuserControl.grant(context, 110124, ManagerGrantFailureFixture.scope(client)).also {
                    assertTrue(it.rejectedBeforeSubmission)
                    assertFalse(it.pendingApply)
                }.code
            }
        }
    }

    @Test fun interruptingATimedUidWaiterDoesNotReadOrChangeTheHolder() {
        heldUidRead().use {
            interruptQueued(suAuthAdmissionLock) {
                PageReadDeadline.onWorker(System.nanoTime() + TimeUnit.SECONDS.toNanos(10)) {
                    UltraAuthorizationState().refreshDetailed(NoIoPort()).also { assertNull(it.readReceipt) }.error
                }
            }
        }
    }

    @Test fun controlAndHiddenKeepSameThreadReentrancyAndTheOriginalRootFailure() {
        val calls = AtomicInteger()
        val observed = AtomicReference<SuperuserControl.Result?>()
        val writeFailure = AtomicReference<Throwable?>()
        var readsHeldLock = true
        val detail = "stage=mirror primary=-19934\noriginal receipt"
        val client = ManagerGrantFailureFixture.client { command ->
            calls.incrementAndGet()
            ManagerGrantFailureFixture.reply(command,
                ManagerGrantFailureFixture.failureLine(SuCodes.SU_AUTH_APPLY_PENDING, 42, true, detail))
        }
        val hidden = UltraEnvSuAuth(read = {
            readsHeldLock = readsHeldLock && superuserTransactionLock.isHeldByCurrentThread
            false
        }, write = { _, _ ->
            try {
                assertTrue(superuserTransactionLock.isHeldByCurrentThread)
                SuperuserControl.grant(context, 110124, ManagerGrantFailureFixture.scope(client))
                    .also { observed.set(it) }.succeeded
            } catch (error: Throwable) {
                writeFailure.set(error)
                false
            }
        })
        // Positive-deadline JNI propagation is a separate boundary from this injected Root runner.
        val result = hidden.grant("fixture.new")
        assertTrue(result is SuAuthOutcome.Failed)
        writeFailure.get()?.let { throw AssertionError("Reentrant Root failed", it) }
        assertTrue(readsHeldLock)
        assertNotNull(observed.get())
        val original = observed.get()!!
        assertEquals(original.toString(), 42L, original.rev)
        assertEquals(detail, original.detail)
        assertTrue(original.pendingApply)
        assertFalse(original.rejectedBeforeSubmission)
        assertEquals(1, calls.get())
        assertFalse(superuserTransactionLock.isLocked)
    }

    @Test fun hiddenGrantAndRevokeRejectBeforeTheirFirstRead() {
        val hidden = UltraEnvSuAuth(read = { error("Expired hidden read") }, write = { _, _ -> error("Expired hidden write") })
        PageReadDeadline.onWorker(System.nanoTime() - 1) {
            assertEquals(SuAuthOutcome.Failed(SU_AUTH_LOCK_DEADLINE_EXCEEDED), hidden.grant("fixture.new"))
            assertEquals(SuAuthOutcome.Failed(SU_AUTH_LOCK_DEADLINE_EXCEEDED), hidden.revoke("fixture.new"))
        }
    }

    @Test fun nestedWorkerCannotExtendTheExistingQueueDeadline() {
        heldUidRead().use {
            val deadline = System.nanoTime() + TimeUnit.MILLISECONDS.toNanos(100)
            PageReadDeadline.onWorker(deadline) {
                PageReadDeadline.onWorker(deadline + TimeUnit.SECONDS.toNanos(10)) {
                    assertEquals(deadline, PageReadDeadline.currentNanos())
                    assertEquals(SU_AUTH_LOCK_DEADLINE_EXCEEDED, UltraAuthorizationState().refresh(NoIoPort()))
                }
            }
        }
    }

    @Test fun anExceptionReleasesEveryReentrantHoldAndKeepsItsIdentity() {
        val lock = ReentrantLock()
        val expected = IllegalStateException("original failure")
        val failure = PageReadDeadline.onWorker(System.nanoTime() + TimeUnit.SECONDS.toNanos(2)) {
            runCatching {
                lock.withPageDeadline({ error(it) }) {
                    lock.withPageDeadline({ error(it) }) { throw expected }
                }
            }
        }.exceptionOrNull()
        assertSame(expected, failure)
        assertFalse(lock.isLocked)
        assertEquals("next", lock.withPageDeadline({ error(it) }) { "next" })
    }

    @Test fun theOriginalObjectAccessorAndTypedAdmissionUseTheSameLock() {
        assertSame(suAuthTransactionLock, suAuthAdmissionLock)
    }

    @Test fun onlyKnownQueueRejectionsChangeTheConservativeUnknownClassification() {
        assertTrue(SuperuserControl.Result.failure(SU_AUTH_LOCK_DEADLINE_EXCEEDED).rejectedBeforeSubmission)
        assertTrue(SuperuserControl.Result.failure(SU_AUTH_LOCK_INTERRUPTED).rejectedBeforeSubmission)
        for (code in listOf(SuCodes.SU_TRANSPORT_UNAVAILABLE, "SU_AUTH_SCOPE_CHANGED", SuCodes.SU_STORE_WRITE_FAILED))
            assertFalse(SuperuserControl.Result.failure(code).rejectedBeforeSubmission)
        assertFalse(SuperuserControl.Result(true, 42, pendingApply = true).rejectedBeforeSubmission)
        assertFalse(SuperuserControl.Result(false, 42, code = SU_AUTH_LOCK_DEADLINE_EXCEEDED).rejectedBeforeSubmission)
        assertFalse(SuperuserControl.Result(false, code = SU_AUTH_LOCK_INTERRUPTED, pendingApply = true).rejectedBeforeSubmission)
    }
}
