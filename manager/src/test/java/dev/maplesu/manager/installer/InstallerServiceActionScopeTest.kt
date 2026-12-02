package dev.maplesu.manager.installer

import java.util.concurrent.CancellationException
import java.util.concurrent.CyclicBarrier
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit
import java.util.concurrent.TimeoutException
import java.util.concurrent.atomic.AtomicInteger
import java.util.concurrent.locks.ReentrantLock
import kotlin.concurrent.withLock
import org.junit.Assert.*
import org.junit.Test

class InstallerServiceActionScopeTest {
    private data class Route(val persistent: Boolean = false, val target: String? = null,
                             val launch: String = "runtime")

    private class Fixture {
        val scope = InstallerServiceActionScope<Route, Int>()
        val opened = AtomicInteger()
        val closed = AtomicInteger()
        val dispatched = AtomicInteger()

        fun open(): InstallerServiceActionScope.Binding<Int> {
            val id = opened.incrementAndGet()
            return InstallerServiceActionScope.Binding(id) { closed.incrementAndGet(); Unit }
        }

        fun rpc(route: Route = Route()): Int = scope.withBinding(route, ::open) { binding ->
            dispatched.incrementAndGet()
            binding
        }
    }

    @Test fun sixSequentialRpcsShareOneBindingUntilTheActionEnds() {
        val fixture = Fixture()
        val observed = fixture.scope.run {
            List(6) { fixture.rpc() }.also {
                assertEquals(1, fixture.opened.get())
                assertEquals(0, fixture.closed.get())
            }
        }
        assertEquals(List(6) { 1 }, observed)
        assertEquals(6, fixture.dispatched.get())
        assertEquals(1, fixture.closed.get())
    }

    @Test fun nestedScopesRetainTheOuterBindingUntilItsFinally() {
        val fixture = Fixture()
        fixture.scope.run {
            val outer = fixture.rpc()
            fixture.scope.run { assertEquals(outer, fixture.rpc()) }
            assertEquals(0, fixture.closed.get())
            assertEquals(outer, fixture.rpc())
        }
        assertEquals(1, fixture.opened.get())
        assertEquals(1, fixture.closed.get())
    }

    @Test fun aLaterExplicitActionEstablishesItsOwnBinding() {
        val fixture = Fixture()
        val first = fixture.scope.run { fixture.rpc() }
        val second = fixture.scope.run { fixture.rpc() }
        assertNotEquals(first, second)
        assertEquals(2, fixture.opened.get())
        assertEquals(2, fixture.closed.get())
    }

    @Test fun callsOutsideAnExplicitScopeKeepTheirIndependentLifetime() {
        val fixture = Fixture()
        assertNotEquals(fixture.rpc(), fixture.rpc())
        assertEquals(2, fixture.opened.get())
        assertEquals(2, fixture.closed.get())
    }

    @Test fun daemonPromotionAndTargetOrLaunchChangesKeepSeparateBindings() {
        val fixture = Fixture()
        val ordinary = Route()
        val daemon = ordinary.copy(persistent = true)
        val ultra = daemon.copy(target = "ULTRA")
        val hook = ultra.copy(launch = "hook")
        fixture.scope.run {
            val bindings = listOf(ordinary, daemon, ultra, hook).map(fixture::rpc)
            assertEquals(4, bindings.toSet().size)
            listOf(ordinary, daemon, ultra, hook).forEachIndexed { index, route ->
                assertEquals(bindings[index], fixture.rpc(route))
            }
            assertEquals(0, fixture.closed.get())
        }
        assertEquals(4, fixture.opened.get())
        assertEquals(4, fixture.closed.get())
        assertEquals(8, fixture.dispatched.get())
    }

    @Test fun anActionFailureIsPropagatedWithoutReplayingItsRpc() {
        val fixture = Fixture()
        val original = IllegalStateException("lost IPC reply")
        val failure = assertThrows(IllegalStateException::class.java) {
            fixture.scope.run {
                fixture.scope.withBinding(Route(), fixture::open) {
                    fixture.dispatched.incrementAndGet()
                    throw original
                }
            }
        }
        assertSame(original, failure)
        assertEquals(1, fixture.opened.get())
        assertEquals(1, fixture.dispatched.get())
        assertEquals(1, fixture.closed.get())
        fixture.scope.run { fixture.rpc() }
        assertEquals(2, fixture.opened.get())
    }

    @Test fun cancellationClosesTheScopeWithoutReplayingItsRpc() {
        val fixture = Fixture()
        val original = CancellationException("cancelled action")
        val failure = assertThrows(CancellationException::class.java) {
            fixture.scope.run {
                fixture.scope.withBinding(Route(), fixture::open) {
                    fixture.dispatched.incrementAndGet()
                    throw original
                }
            }
        }
        assertSame(original, failure)
        assertEquals(1, fixture.opened.get())
        assertEquals(1, fixture.dispatched.get())
        assertEquals(1, fixture.closed.get())
    }

    @Test fun aFailedOpenDoesNotDispatchOrPopulateTheScope() {
        val fixture = Fixture()
        val original = IllegalStateException("connect failed")
        fixture.scope.run {
            val failure = assertThrows(IllegalStateException::class.java) {
                fixture.scope.withBinding(Route(), { throw original }) {
                    fixture.dispatched.incrementAndGet()
                }
            }
            assertSame(original, failure)
            assertEquals(0, fixture.dispatched.get())
            assertEquals(1, fixture.rpc())
            assertEquals(1, fixture.rpc())
        }
        assertEquals(1, fixture.opened.get())
        assertEquals(1, fixture.closed.get())
    }

    @Test fun failureClosesEveryEstablishedRoute() {
        val fixture = Fixture()
        val original = IllegalArgumentException("producer failed")
        val failure = assertThrows(IllegalArgumentException::class.java) {
            fixture.scope.run {
                fixture.rpc()
                fixture.rpc(Route(persistent = true))
                throw original
            }
        }
        assertSame(original, failure)
        assertEquals(2, fixture.opened.get())
        assertEquals(2, fixture.closed.get())
    }

    @Test fun concurrentWorkersDoNotShareBindings() {
        val fixture = Fixture()
        val barrier = CyclicBarrier(2)
        val executor = Executors.newFixedThreadPool(2)
        try {
            val workers = List(2) {
                executor.submit<Int> {
                    fixture.scope.run {
                        val first = fixture.rpc()
                        barrier.await(2, TimeUnit.SECONDS)
                        assertEquals(first, fixture.rpc())
                        first
                    }
                }
            }
            val bindings = workers.map { it.get(5, TimeUnit.SECONDS) }
            assertEquals(2, bindings.toSet().size)
            assertEquals(2, fixture.opened.get())
            assertEquals(2, fixture.closed.get())
            assertEquals(4, fixture.dispatched.get())
        } finally { executor.shutdownNow() }
    }

    @Test fun aFailedScopedActionReleasesItsTransactionLockForTheNextAction() {
        val fixture = Fixture()
        val lock = ReentrantLock()
        val original = IllegalStateException("action failed under transaction lock")
        assertSame(original, assertThrows(IllegalStateException::class.java) {
            lock.withLock {
                fixture.scope.run {
                    fixture.rpc()
                    throw original
                }
            }
        })
        assertFalse(lock.isLocked)
        assertEquals(1, fixture.closed.get())
        lock.withLock { fixture.scope.run { assertEquals(2, fixture.rpc()) } }
        assertFalse(lock.isLocked)
        assertEquals(2, fixture.opened.get())
        assertEquals(2, fixture.closed.get())
    }

    @Test fun aParentDeadlineLimitsTheLocalConnectionWait() {
        val now = 1_000_000_000L
        val remaining = TimeUnit.MILLISECONDS.toNanos(3)
        assertEquals(remaining, installerServiceWaitNanos(5_000L, now + remaining, now))
    }

    @Test fun aLaterParentDeadlineDoesNotExtendTheLocalWait() {
        val now = 1_000_000_000L
        assertEquals(TimeUnit.MILLISECONDS.toNanos(20),
            installerServiceWaitNanos(20L, now + TimeUnit.SECONDS.toNanos(5), now))
    }

    @Test fun anUnscopedWaitKeepsItsOriginalLocalLimit() {
        assertEquals(TimeUnit.SECONDS.toNanos(5), installerServiceWaitNanos(5_000L, null, 1L))
    }

    @Test fun anExpiredDeadlineStopsBeforeDispatch() {
        val dispatched = AtomicInteger()
        assertThrows(TimeoutException::class.java) {
            installerServiceWaitNanos(5_000L, 10L, 10L)
            dispatched.incrementAndGet()
        }
        assertEquals(0, dispatched.get())
    }

    @Test fun anInterruptedWorkerStopsBeforeDispatchAndKeepsItsFlag() {
        val dispatched = AtomicInteger()
        try {
            Thread.currentThread().interrupt()
            assertThrows(InterruptedException::class.java) {
                installerServiceWaitNanos(5_000L, null, 1L)
                dispatched.incrementAndGet()
            }
            assertTrue(Thread.currentThread().isInterrupted)
            assertEquals(0, dispatched.get())
        } finally { Thread.interrupted() }
    }
}
