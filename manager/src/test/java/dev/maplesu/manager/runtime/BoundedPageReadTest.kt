package dev.maplesu.manager.runtime

import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import java.util.concurrent.TimeoutException
import java.util.concurrent.atomic.AtomicInteger
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.CoroutineStart
import kotlinx.coroutines.async
import kotlinx.coroutines.cancelAndJoin
import kotlinx.coroutines.launch
import kotlinx.coroutines.runBlocking
import org.junit.Assert.*
import org.junit.Test

class BoundedPageReadTest {
    @Test fun localMetadataDoesNotAcquireAnSdkDeadlineOrReplayItsFailure() = runBlocking {
        val queue = BoundedPageRead<String>(10)
        var calls = 0
        val expected = IllegalStateException("SDK_ROOT_DENIED:-19997")
        val failure = runCatching { queue.readLocal("LITE") {
            calls++
            assertNull(PageReadDeadline.currentNanos())
            kotlinx.coroutines.delay(30)
            throw expected
        } }.exceptionOrNull()
        // Coroutine stack-trace recovery may wrap the same original exception.
        assertTrue(failure === expected || failure?.cause === expected)
        assertEquals(expected.message, failure?.message)
        assertEquals(1, calls)
    }

    @Test fun cancellingOneLocalReaderLeavesTheOtherReaderOnTheSameScan() = runBlocking {
        val queue = BoundedPageRead<String>()
        val entered = CompletableDeferred<Unit>()
        val release = CompletableDeferred<Unit>()
        var calls = 0
        val first = launch(start = CoroutineStart.UNDISPATCHED) {
            queue.readLocal("LITE") { calls++; entered.complete(Unit); release.await(); "ready" }
        }
        entered.await()
        val second = async(start = CoroutineStart.UNDISPATCHED) {
            queue.readLocal("LITE") { error("duplicate scan") }
        }
        first.cancelAndJoin()
        release.complete(Unit)
        assertEquals("ready", second.await())
        assertEquals(1, calls)
    }

    @Test fun theLastLocalReaderCancelsItsScanAndTheNextRequestReadsFresh() = runBlocking {
        val queue = BoundedPageRead<String>()
        val entered = CompletableDeferred<Unit>()
        val retired = CompletableDeferred<Unit>()
        val first = launch(start = CoroutineStart.UNDISPATCHED) {
            queue.readLocal("LITE") {
                entered.complete(Unit)
                try { kotlinx.coroutines.awaitCancellation() } finally { retired.complete(Unit) }
            }
        }
        entered.await()
        first.cancelAndJoin()
        retired.await()
        assertEquals("fresh", queue.readLocal("LITE") { "fresh" })
    }

    @Test fun aFreshLocalReadWaitsForItsRetiringBlockingWorker() = runBlocking {
        val queue = BoundedPageRead<String>()
        val entered = CountDownLatch(1)
        val release = CountDownLatch(1)
        val first = launch(start = CoroutineStart.UNDISPATCHED) {
            queue.readLocal("LITE") {
                entered.countDown()
                check(release.await(5, TimeUnit.SECONDS))
                "retired"
            }
        }
        check(entered.await(5, TimeUnit.SECONDS))
        first.cancelAndJoin()
        var freshCalls = 0
        val next = async(start = CoroutineStart.UNDISPATCHED) {
            queue.readLocal("LITE") { freshCalls++; "fresh" }
        }
        try {
            assertEquals(0, freshCalls)
        } finally {
            release.countDown()
        }
        assertEquals("fresh", next.await())
        assertEquals(1, freshCalls)
    }

    @Test fun mutationInvalidationDiscardsAnEarlierReadAndQueriesAgainBeforePublishing() = runBlocking {
        val queue = BoundedPageRead<String>(2_000)
        val entered = CompletableDeferred<Unit>()
        val release = CompletableDeferred<Unit>()
        var calls = 0
        val result = async(start = CoroutineStart.UNDISPATCHED) {
            queue.read("LITE") {
                if (++calls == 1) { entered.complete(Unit); release.await(); "before-mutation" }
                else "after-mutation"
            }
        }
        entered.await()
        queue.invalidate()
        release.complete(Unit)
        assertEquals("after-mutation", result.await())
        assertEquals(2, calls)
    }

    @Test fun aCancelledPageCannotPublishAnObservationFromBeforeTheUpgrade() = runBlocking {
        val queue = BoundedPageRead<String>(2_000)
        val entered = CompletableDeferred<Unit>()
        val release = CompletableDeferred<Unit>()
        var calls = 0
        val first = launch(start = CoroutineStart.UNDISPATCHED) {
            queue.read("LITE") { calls++; entered.complete(Unit); release.await(); "before-upgrade" }
        }
        entered.await()
        first.cancelAndJoin()
        queue.invalidate()
        val refreshed = async(start = CoroutineStart.UNDISPATCHED) {
            queue.read("LITE") { calls++; "after-upgrade" }
        }
        release.complete(Unit)
        assertEquals("after-upgrade", refreshed.await())
        assertEquals(2, calls)
    }

    @Test fun repositoryTimeoutRemainsAResultFailure() = runBlocking {
        val queue = BoundedPageRead<Result<String>>(50)
        val release = CompletableDeferred<Unit>()
        try {
            val result = queue.readResult("LITE") { release.await(); Result.success("late") }
            assertTrue(result.exceptionOrNull() is TimeoutException)
        } finally { release.complete(Unit) }
    }

    @Test fun repositoryWrapperPreservesCallerCancellation() = runBlocking {
        val queue = BoundedPageRead<Result<String>>()
        val entered = CompletableDeferred<Unit>()
        val release = CompletableDeferred<Unit>()
        val request = launch(start = CoroutineStart.UNDISPATCHED) {
            queue.readResult("LITE") { entered.complete(Unit); release.await(); Result.success("late") }
            fail("Cancelled caller must not receive a failure Result")
        }
        try { entered.await(); request.cancelAndJoin(); assertTrue(request.isCancelled) }
        finally { release.complete(Unit) }
    }

    @Test fun nativeReadDoesNotKeepThePageWaitingAndRetriesDoNotMultiplyWorkers() = runBlocking {
        val queue = BoundedPageRead<String>(100)
        val entered = CountDownLatch(1)
        val release = CountDownLatch(1)
        val calls = AtomicInteger()
        try {
            repeat(3) {
                try {
                    queue.read("LITE") {
                        calls.incrementAndGet(); entered.countDown()
                        check(release.await(5, TimeUnit.SECONDS)); "result"
                    }
                    fail("A stuck backend must time out the page")
                } catch (_: TimeoutException) { }
            }
            assertEquals(1, calls.get())
            assertEquals(0L, entered.count)
        } finally { release.countDown() }
    }

    @Test fun concurrentReadersShareTheActualResultAndLaterRefreshReadsAgain() = runBlocking {
        val queue = BoundedPageRead<String>(2_000)
        val release = CompletableDeferred<Unit>()
        var calls = 0
        val first = async(start = CoroutineStart.UNDISPATCHED) { queue.read("LITE") { calls++; release.await(); "ready" } }
        val second = async(start = CoroutineStart.UNDISPATCHED) { queue.read("LITE") { error("duplicate") } }
        release.complete(Unit)
        assertEquals("ready", first.await())
        assertEquals("ready", second.await())
        assertEquals("fresh", queue.read("LITE") { calls++; "fresh" })
        assertEquals(2, calls)
    }

    @Test fun cancellationOfOnePageDoesNotCancelOrReplayTheSharedQuery() = runBlocking {
        val queue = BoundedPageRead<String>(2_000)
        val entered = CompletableDeferred<Unit>()
        val release = CompletableDeferred<Unit>()
        val first = launch(start = CoroutineStart.UNDISPATCHED) {
            queue.read("LITE") { entered.complete(Unit); release.await(); "ready" }
        }
        entered.await()
        first.cancelAndJoin()
        val second = async(start = CoroutineStart.UNDISPATCHED) { queue.read("LITE") { error("replayed") } }
        release.complete(Unit)
        assertEquals("ready", second.await())
        assertTrue(first.isCancelled)
    }

    @Test fun modeChangesNeverInheritAnotherBackendsPendingResult() = runBlocking {
        val queue = BoundedPageRead<String>(2_000)
        val entered = CompletableDeferred<Unit>()
        val release = CompletableDeferred<Unit>()
        val first = async { queue.read("LITE") { entered.complete(Unit); release.await(); "lite" } }
        entered.await()
        var nextCalls = 0
        val next = async(start = CoroutineStart.UNDISPATCHED) {
            runCatching { queue.read("KSU") { nextCalls++; "ksu" } }
        }
        assertEquals(0, nextCalls)
        release.complete(Unit)
        assertEquals("lite", first.await())
        assertEquals("ksu", next.await().getOrThrow())
        assertEquals(1, nextCalls)
        assertEquals("ksu", queue.read("KSU") { "ksu" })
    }

    @Test fun resumedPanelWithANewOwnerScopeWaitsThenReadsItsOwnFacts() = runBlocking {
        val queue = BoundedPageRead<String>(2_000)
        val activation = Any()
        val entered = CompletableDeferred<Unit>()
        val release = CompletableDeferred<Unit>()
        val first = launch(start = CoroutineStart.UNDISPATCHED) {
            queue.read(activation to "owner-before") { entered.complete(Unit); release.await(); "stale-facts" }
        }
        entered.await()
        first.cancelAndJoin()
        var freshReads = 0
        val resumed = async(start = CoroutineStart.UNDISPATCHED) {
            runCatching { queue.read(activation to "owner-after") { freshReads++; "current-facts" } }
        }
        assertEquals(0, freshReads)
        release.complete(Unit)
        assertEquals("current-facts", resumed.await().getOrThrow())
        assertEquals(1, freshReads)
        assertTrue(first.isCancelled)
    }

    @Test fun aDifferentScopesFailedWorkerDoesNotReplaceTheCurrentQuery() = runBlocking {
        val queue = BoundedPageRead<String>(2_000)
        val entered = CompletableDeferred<Unit>()
        val release = CompletableDeferred<Unit>()
        val previous = async(start = CoroutineStart.UNDISPATCHED) {
            runCatching { queue.read("old-owner") { entered.complete(Unit); release.await(); error("OLD_SCOPE_FAILURE") } }
        }
        entered.await()
        val current = async(start = CoroutineStart.UNDISPATCHED) {
            runCatching { queue.read("new-owner") { "fresh-after-failed-owner" } }
        }
        release.complete(Unit)
        assertEquals("OLD_SCOPE_FAILURE", previous.await().exceptionOrNull()?.message)
        assertEquals("fresh-after-failed-owner", current.await().getOrThrow())
    }

    @Test fun aDifferentScopeWaitKeepsThePageBudgetAndDoesNotMultiplyWorkers() = runBlocking {
        val queue = BoundedPageRead<String>(60)
        val entered = CompletableDeferred<Unit>()
        val release = CompletableDeferred<Unit>()
        val previous = launch(start = CoroutineStart.UNDISPATCHED) {
            runCatching { queue.read("old-owner") { entered.complete(Unit); release.await(); "late" } }
        }
        entered.await()
        previous.cancelAndJoin()
        var currentCalls = 0
        try {
            val error = runCatching { queue.read("new-owner") { currentCalls++; "new" } }.exceptionOrNull()
            assertTrue("Unexpected failure: $error", error is TimeoutException)
            assertEquals(0, currentCalls)
        } finally { release.complete(Unit) }
    }

    @Test fun cancellingADifferentScopeWaitDoesNotCancelTheOldWorkerOrStartANewOne() = runBlocking {
        val queue = BoundedPageRead<String>(2_000)
        val entered = CompletableDeferred<Unit>()
        val release = CompletableDeferred<Unit>()
        val previous = async(start = CoroutineStart.UNDISPATCHED) {
            queue.read("old-owner") { entered.complete(Unit); release.await(); "old" }
        }
        entered.await()
        var currentCalls = 0
        val cancelled = launch(start = CoroutineStart.UNDISPATCHED) {
            runCatching { queue.read("new-owner") { currentCalls++; "new" } }
        }
        cancelled.cancelAndJoin()
        assertEquals(0, currentCalls)
        release.complete(Unit)
        assertEquals("old", previous.await())
        assertTrue(cancelled.isCancelled)
        assertEquals("fresh", queue.read("new-owner") { currentCalls++; "fresh" })
        assertEquals(1, currentCalls)
    }

    @Test fun failureDoesNotPoisonLaterRefreshes() = runBlocking {
        val queue = BoundedPageRead<String>()
        try { queue.read(null) { error("root temporarily unavailable") }; fail() }
        catch (_: IllegalStateException) { }
        assertEquals("retried", queue.read(null) { "retried" })
    }

    @Test fun aCompositeReadCanSubmitItsSecondStageWithinTheOriginalPageBudget() = runBlocking {
        val queue = BoundedPageRead<String>(1_500)
        var calls = 0
        assertEquals("current-uid-profiles", queue.read("current-installation") {
            calls++
            // Authority snapshot, provider handoff and installed identity reads precede SDK UID lookup.
            kotlinx.coroutines.delay(600)
            check(requireNotNull(PageReadDeadline.currentNanos()) - System.nanoTime() > 0) {
                "MAPLESU_SDK_DEADLINE_EXCEEDED"
            }
            "current-uid-profiles"
        })
        assertEquals(1, calls)
    }
    @Test fun invalidatedSameKeyFailureCannotPoisonTheNewRead() = runBlocking {
        repeat(30) {
        kotlinx.coroutines.supervisorScope {
            val queue = BoundedPageRead<String>(2_000)
            val entered = CompletableDeferred<Unit>()
            val release = CompletableDeferred<Unit>()
            var freshCalls = 0
            val first = async(start = CoroutineStart.UNDISPATCHED) {
                runCatching { queue.read("K") { entered.complete(Unit); release.await(); error("OLD_ERROR") } }
            }
            entered.await()
            queue.invalidate()
            val next = async(start = CoroutineStart.UNDISPATCHED) {
                queue.read("K") { freshCalls++; "fresh" }
            }
            release.complete(Unit)
            assertEquals("fresh", next.await())
            first.await()
            assertTrue(freshCalls > 0)
        }
        }
        Unit
    }
}
