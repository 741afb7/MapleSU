package dev.maplesu.manager.runtime

import org.junit.Assert.*
import org.junit.After
import org.junit.Test
import java.util.concurrent.TimeUnit

class SuSessionRegistryDeadlineTest {
    @After fun clearInterrupt() { Thread.interrupted() }
    private fun registry(events: MutableList<String>, sleep: (Long) -> Unit = { events += "sleep:$it" }) =
        SuSessionRegistry(sleep = sleep)
    private fun admit(registry: SuSessionRegistry, events: MutableList<String>, retain: Boolean = true,
                      terminate: () -> Unit = { events += "TERM" }): SuSessionRegistry.Session =
        (registry.admit(10123, 7, terminate, { events += "KILL" }, retain) as SuSessionRegistry.Admission.Admitted).session
    private fun sleeps(events: List<String>) = events.filter { it.startsWith("sleep:") }.map { it.substringAfter(':').toLong() }

    @Test fun sharedDeadlineClampsExistingGrace() {
        val events = mutableListOf<String>(); val registry = registry(events); admit(registry, events)
        val deadline = System.nanoTime() + TimeUnit.MILLISECONDS.toNanos(250)
        PageReadDeadline.onWorker(deadline) {
            assertEquals(1, registry.killUid(10123))
            assertEquals(deadline, PageReadDeadline.currentNanos())
        }
        assertTrue(events.toString(), sleeps(events).all { it <= 250 })
        assertEquals("TERM", events.first()); assertEquals("KILL", events.last())
    }
    @Test fun expiredBudgetSkipsGraceAndSignals() {
        val events = mutableListOf<String>(); val registry = registry(events); admit(registry, events)
        PageReadDeadline.onWorker(System.nanoTime() - 1) { assertEquals(1, registry.killUid(10123)) }
        assertEquals(listOf("TERM", "KILL"), events)
        assertEquals(1, registry.activeForUid(10123))
    }
    @Test fun interruptedCallerSkipsGraceAndPreservesFlag() {
        val events = mutableListOf<String>(); val registry = registry(events); admit(registry, events)
        Thread.currentThread().interrupt()
        PageReadDeadline.onWorker(System.nanoTime() + TimeUnit.SECONDS.toNanos(1)) { registry.killUid(10123) }
        assertEquals(listOf("TERM", "KILL"), events)
        assertTrue(Thread.currentThread().isInterrupted)
    }
    @Test fun interruptedSleepPreservesFlagAndStillKills() {
        val events = mutableListOf<String>(); val registry = registry(events) { events += "sleep"; throw InterruptedException("fixture") }
        admit(registry, events)
        PageReadDeadline.onWorker(System.nanoTime() + TimeUnit.SECONDS.toNanos(1)) { registry.killUid(10123) }
        assertEquals(listOf("TERM", "sleep", "KILL"), events)
        assertTrue(Thread.currentThread().isInterrupted)
        assertEquals(1, registry.activeForUid(10123))
    }
    @Test fun realExitOwnsPendingAfterSignals() {
        val events = mutableListOf<String>(); val registry = registry(events); val session = admit(registry, events)
        PageReadDeadline.onWorker(System.nanoTime() - 1) { registry.killUid(10123) }
        assertEquals(1, registry.activeForUid(10123))
        registry.release(session.id)
        assertEquals(0, registry.activeForUid(10123))
    }
    @Test fun exhaustedDuringTerminateSkipsGrace() {
        val events = mutableListOf<String>(); val registry = registry(events)
        val deadline = System.nanoTime() + TimeUnit.MILLISECONDS.toNanos(5)
        admit(registry, events, terminate = { events += "TERM"; while (deadline - System.nanoTime() > 0) Thread.onSpinWait() })
        PageReadDeadline.onWorker(deadline) { registry.killUid(10123) }
        assertEquals(listOf("TERM", "KILL"), events)
    }
    @Test fun inheritedEarlierScopeIsNeverExtended() {
        val events = mutableListOf<String>(); val registry = registry(events); admit(registry, events)
        val deadline = System.nanoTime() + TimeUnit.MILLISECONDS.toNanos(200)
        PageReadDeadline.onWorker(deadline) {
            PageReadDeadline.onWorker(System.nanoTime() + TimeUnit.SECONDS.toNanos(5)) { registry.killUid(10123) }
            assertEquals(deadline, PageReadDeadline.currentNanos())
        }
        assertTrue(events.toString(), sleeps(events).all { it <= 200 })
        assertNull(PageReadDeadline.currentNanos())
    }
}
