package dev.maplesu.manager.runtime.ultra

import dev.maplesu.manager.workmode.*
import dev.maplesu.manager.workmode.detect.*
import dev.maplesu.manager.runtime.PageReadDeadline
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicInteger
import kotlinx.coroutines.*
import org.junit.Assert.*
import org.junit.Test

/** Executes the complete production Home presence function, including its bounded read. */
class HomePresenceSessionTest {
    private fun outcome(verdict: EnvironmentVerdict = EnvironmentVerdict.UNKNOWN, detail: String = "PROBE_FAILED:CHANNEL_REPLY_UNKNOWN") =
        EnvironmentCheckOutcome(verdict, null, null, EnvironmentCheckTrigger.NO_STATE, detail, "boot-current", 1)

    @Test fun oneAutomaticSessionContinuesPastThreeUnknownsAndSettlesAtTheFifthRead() = runBlocking {
        var reads = 0
        val absent = outcome(EnvironmentVerdict.NOT_INSTALLED, "KSU_PROBE_NEGATIVE")
        val session = HomePresenceSessionHarness { if (++reads <= 4) outcome() else absent }
        val result = session.readWithinDeadline(2_000)
        assertEquals(5, reads)
        assertSame(absent, result)
    }

    @Test fun aDecisiveFirstReadDoesNotWaitForAnyRetry() = runBlocking {
        for (verdict in listOf(EnvironmentVerdict.NOT_INSTALLED, EnvironmentVerdict.ULTRA, EnvironmentVerdict.KSU_NORMAL)) {
            var reads = 0
            val decisive = outcome(verdict)
            val result = HomePresenceSessionHarness { reads++; decisive }.readWithinDeadline(1_000)
            assertEquals(1, reads)
            assertSame(decisive, result)
        }
    }

    @Test fun everyQueryUsesTheRemainingOriginalDeadlineAndCannotRestartTheBudget() = runBlocking {
        val budgets = mutableListOf<Long>()
        val inherited = mutableListOf<Long>()
        val session = HomePresenceSessionHarness { remaining ->
            budgets += remaining
            inherited += requireNotNull(PageReadDeadline.currentNanos())
            Thread.sleep(10)
            outcome()
        }
        val started = System.nanoTime()
        val result = session.readWithinDeadline(420)
        val elapsedMillis = TimeUnit.NANOSECONDS.toMillis(System.nanoTime() - started)
        assertTrue(budgets.size >= 3)
        assertTrue(budgets.zipWithNext().all { (before, after) -> after < before })
        assertTrue(inherited.all { it <= session.lastOriginalDeadlineNanos })
        assertTrue("One deadline must bound the entire session: $elapsedMillis", elapsedMillis < 1_200)
        assertTrue(result == null || result.verdict == EnvironmentVerdict.UNKNOWN)
    }

    @Test fun terminalCodesStopTheSessionEvenWhenTheyContainTimeout() = runBlocking {
        for (code in listOf("SCOPE_CHANGED", "IDENTITY_CHANGED", "OWNER_CHANGED", "SESSION_CLOSED",
            "QUARANTINED", "INTERRUPTED", "CANCELLED")) {
            var reads = 0
            val stopped = outcome(detail = "PROBE_FAILED:$code:TIMEOUT")
            val result = HomePresenceSessionHarness { reads++; stopped }.readWithinDeadline(2_000)
            assertEquals(code, 1, reads)
            assertSame(stopped, result)
        }
    }

    @Test fun activationChangesEndTheOldSessionWithoutAnotherQuery() = runBlocking {
        val field = ModeRuntime::class.java.getDeclaredField("current").apply { isAccessible = true }
        val previous = field.get(null)
        var reads = 0
        try {
            val result = HomePresenceSessionHarness {
                reads++
                field.set(null, ModeActivation.Active(WorkMode.KSU, "new-boot", ActivationSource.TEST_OVERRIDE,
                    ModeState.MODE_B_KERNEL_ONLY, 2))
                outcome()
            }.readWithinDeadline(2_000)
            assertEquals(1, reads)
            assertTrue(result == null || result.verdict == EnvironmentVerdict.UNKNOWN)
        } finally { field.set(null, previous) }
    }

    @Test fun detectionRevisionChangesEndTheOldSessionWithoutAnotherQuery() = runBlocking {
        val field = ModeRuntime::class.java.getDeclaredField("_detectionRevision").apply { isAccessible = true }
        @Suppress("UNCHECKED_CAST")
        val revision = field.get(null) as kotlinx.coroutines.flow.MutableStateFlow<Long>
        val previous = revision.value
        var reads = 0
        try {
            val result = HomePresenceSessionHarness {
                reads++
                revision.value = previous + 1
                outcome()
            }.readWithinDeadline(2_000)
            assertEquals(1, reads)
            assertTrue(result == null || result.verdict == EnvironmentVerdict.UNKNOWN)
        } finally { revision.value = previous }
    }

    @Test fun simultaneousReadersShareTheCompletePresenceFlightWithoutOverlap() = runBlocking {
        val entered = CompletableDeferred<Unit>()
        val release = CountDownLatch(1)
        val reads = AtomicInteger()
        val active = AtomicInteger()
        val maximum = AtomicInteger()
        val absent = outcome(EnvironmentVerdict.NOT_INSTALLED)
        val session = HomePresenceSessionHarness {
            val now = active.incrementAndGet()
            maximum.updateAndGet { old -> maxOf(old, now) }
            try {
                val number = reads.incrementAndGet()
                if (number == 1) { entered.complete(Unit); check(release.await(1, TimeUnit.SECONDS)) }
                if (number <= 4) outcome() else absent
            } finally { active.decrementAndGet() }
        }
        val first = async(Dispatchers.Default) { session.readWithinDeadline(2_000) }
        entered.await()
        val second = async(Dispatchers.Default) { session.readWithinDeadline(2_000) }
        delay(25)
        release.countDown()
        assertSame(absent, first.await())
        assertSame(absent, second.await())
        assertEquals(5, reads.get())
        assertEquals(1, maximum.get())
    }

    @Test fun aTimedOutNativeReadKeepsOwnershipUntilItExits() = runBlocking {
        val entered = CompletableDeferred<Unit>()
        val release = CountDownLatch(1)
        val reads = AtomicInteger()
        val active = AtomicInteger()
        val maximum = AtomicInteger()
        val absent = outcome(EnvironmentVerdict.NOT_INSTALLED)
        val session = HomePresenceSessionHarness {
            maximum.updateAndGet { old -> maxOf(old, active.incrementAndGet()) }
            try {
                if (reads.incrementAndGet() == 1) {
                    entered.complete(Unit)
                    while (true) try { release.await(); break } catch (_: InterruptedException) { }
                    outcome()
                } else absent
            } finally { active.decrementAndGet() }
        }
        val first = async(Dispatchers.Default) { session.readWithinDeadline(100) }
        entered.await()
        val initial = first.await()
        assertTrue(initial == null || initial.verdict == EnvironmentVerdict.UNKNOWN)
        val second = async(Dispatchers.Default) { session.readWithinDeadline(1_000) }
        delay(50)
        assertEquals(1, reads.get())
        release.countDown()
        assertSame(absent, second.await())
        assertEquals(2, reads.get())
        assertEquals(1, maximum.get())
    }

    @Test fun cancellationEndsTheCallerAndStartsNoFollowupProbe() = runBlocking {
        val entered = CompletableDeferred<Unit>()
        val reads = AtomicInteger()
        val session = HomePresenceSessionHarness { reads.incrementAndGet(); entered.complete(Unit); outcome() }
        val job = async(Dispatchers.Default) { session.readWithinDeadline(2_000) }
        entered.await()
        job.cancelAndJoin()
        val afterCancel = reads.get()
        delay(150)
        assertTrue(job.isCancelled)
        assertEquals(afterCancel, reads.get())
    }
}
