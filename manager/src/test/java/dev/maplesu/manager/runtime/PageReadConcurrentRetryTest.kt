package dev.maplesu.manager.runtime

import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicInteger
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.CoroutineStart
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.async
import kotlinx.coroutines.cancelAndJoin
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.runBlocking
import org.junit.Assert.*
import org.junit.Test

class PageReadConcurrentRetryTest {
    @Test fun concurrentReadersShareTheEntireRetryBudgetAndFinalOriginalError() = runBlocking {
        val reads = BoundedPageRead<Result<String>>(3_000)
        val entered = CompletableDeferred<Unit>()
        val release = CompletableDeferred<Unit>()
        val firstFinished = CountDownLatch(1)
        val calls = AtomicInteger()
        val failures = List(6) { IllegalStateException("MAPLESU_SDK_BUSY:original-$it") }
        val query: suspend () -> Result<String> = {
            val call = calls.incrementAndGet()
            if (call == 1) { entered.complete(Unit); release.await() }
            Result.failure(failures[(call - 1).coerceAtMost(failures.lastIndex)])
        }
        val first = async(Dispatchers.Default, start = CoroutineStart.UNDISPATCHED) {
            reads.read("same-owner", retryIf = { it.isFailure }, query = query)
        }
        entered.await()
        val secondPredicateCalls = AtomicInteger()
        val second = async(Dispatchers.Default, start = CoroutineStart.UNDISPATCHED) {
            reads.read("same-owner", retryIf = {
                // A per-caller retry implementation lets the second caller resume
                // after the first caller has exhausted all three real dispatches.
                // A shared retry flight uses only its original owner's predicate.
                if (secondPredicateCalls.incrementAndGet() == 1) {
                    check(firstFinished.await(2, TimeUnit.SECONDS))
                }
                it.isFailure
            }, query = query)
        }
        release.complete(Unit)
        val firstResult = try { first.await() } finally { firstFinished.countDown() }
        val secondResult = second.await()
        assertEquals("One shared read owns the first dispatch and two retries", 3, calls.get())
        assertSame(failures[2], firstResult.exceptionOrNull())
        assertSame("Both readers receive the same final native error", failures[2], secondResult.exceptionOrNull())
    }

    @Test fun cancellingTheLastReaderLetsTheOldQueryFinishWithoutDispatchingARetry() = runBlocking {
        val reads = BoundedPageRead<Result<String>>(3_000)
        val entered = CompletableDeferred<Unit>()
        val finished = CompletableDeferred<Unit>()
        val release = CountDownLatch(1)
        val calls = AtomicInteger()
        val caller = launch(start = CoroutineStart.UNDISPATCHED) {
            reads.readResult("same-owner") {
                calls.incrementAndGet()
                entered.complete(Unit)
                try {
                    check(release.await(2, TimeUnit.SECONDS))
                    Result.failure<String>(IllegalStateException("MAPLESU_SDK_BUSY"))
                } finally { finished.complete(Unit) }
            }
        }
        try {
            entered.await()
            caller.cancelAndJoin()
            assertTrue(caller.isCancelled)
            release.countDown()
            finished.await()
            delay(300)
            assertEquals("A detached completed query must not start another SDK read", 1, calls.get())
        } finally { release.countDown() }
    }

    @Test fun cancellingOneReaderPreservesTheOtherReadersSharedRetryChain() = runBlocking {
        val reads = BoundedPageRead<Result<String>>(3_000)
        val entered = CompletableDeferred<Unit>()
        val release = CompletableDeferred<Unit>()
        val calls = AtomicInteger()
        val failures = List(3) { IllegalStateException("MAPLESU_SDK_BUSY:original-$it") }
        val query: suspend () -> Result<String> = {
            val call = calls.incrementAndGet()
            if (call == 1) { entered.complete(Unit); release.await() }
            Result.failure(failures[(call - 1).coerceAtMost(failures.lastIndex)])
        }
        val first = launch(start = CoroutineStart.UNDISPATCHED) {
            reads.readResult("same-owner", query)
        }
        entered.await()
        val second = async(start = CoroutineStart.UNDISPATCHED) {
            reads.readResult("same-owner", query)
        }
        first.cancelAndJoin()
        release.complete(Unit)
        val result = second.await()
        assertTrue(first.isCancelled)
        assertEquals(3, calls.get())
        assertSame(failures[2], result.exceptionOrNull())
    }
}
