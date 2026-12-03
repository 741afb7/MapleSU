package com.maplesu.core.ui.viewmodel

import dev.maplesu.manager.runtime.PageReadDeadline
import dev.maplesu.manager.workmode.WorkMode
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.TimeoutCancellationException
import kotlinx.coroutines.awaitCancellation
import kotlinx.coroutines.cancelAndJoin
import kotlinx.coroutines.launch
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.withContext
import org.junit.Assert.*
import org.junit.Test

/** Executes the real loader and deadline with real coroutines; no Android or device access. */
class SuperuserDeadlineLifecycleTest {
    @Test fun localWorkWithoutAnSdkScopeDoesNotCreateAPageDeadline() = runBlocking {
        val seen = mutableListOf<Long?>()
        val loader = SuperuserStartupLoader { WorkMode.LITE }
        assertTrue(loader.load {
            seen += PageReadDeadline.currentNanos()
            withContext(Dispatchers.IO) { seen += PageReadDeadline.currentNanos() }
        })
        assertEquals(listOf(null, null), seen)
    }

    @Test fun anExpiredQueuedRequestNeverEntersItsResolvedBackend() = runBlocking {
        var loads = 0
        val loader = SuperuserStartupLoader { WorkMode.LITE }
        val failure = withContext(PageReadDeadline.context(0L)) {
            runCatching { loader.load { loads++ } }.exceptionOrNull()
        }
        assertEquals(0, loads)
        assertTrue(failure is TimeoutCancellationException)
    }

    @Test fun anExpiredQueuedRequestDoesNotReadTheModeOrBackend() = runBlocking {
        var modeReads = 0
        var loads = 0
        val loader = SuperuserStartupLoader { modeReads++; null }
        val failure = withContext(PageReadDeadline.context(0L)) {
            runCatching { loader.load { loads++ } }.exceptionOrNull()
        }
        assertEquals(0, modeReads)
        assertEquals(0, loads)
        assertTrue(failure is TimeoutCancellationException)
    }

    @Test fun modeReadListAndSettingsChildKeepTheSameEarlierAbsoluteDeadline() = runBlocking {
        withContext(PageReadDeadline.context(9_000L)) {
            val original = PageReadDeadline.currentNanos()
            assertNotNull(original)
            val seen = mutableListOf<Long?>()
            val loader = SuperuserStartupLoader {
                seen += PageReadDeadline.currentNanos()
                null
            }
            assertTrue(loader.load {
                seen += PageReadDeadline.currentNanos()
                withContext(Dispatchers.IO) { seen += PageReadDeadline.currentNanos() }
            })
            assertEquals(listOf(original, original, original), seen)
        }
    }

    @Test fun cancellingTheUnknownModeReadPreservesItsCleanupDeadline() = runBlocking {
        val entered = CompletableDeferred<Unit>()
        var laterStages = 0
        var cleanup: Long? = null
        var original: Long? = null
        val loader = SuperuserStartupLoader { null }
        val job = launch(PageReadDeadline.context(9_000L)) {
            original = PageReadDeadline.currentNanos()
            loader.load {
                entered.complete(Unit)
                try { awaitCancellation() } finally { cleanup = PageReadDeadline.currentNanos() }
                @Suppress("UNREACHABLE_CODE")
                laterStages++
            }
        }
        entered.await()
        job.cancelAndJoin()
        assertTrue(job.isCancelled)
        assertEquals(0, laterStages)
        assertEquals(original, cleanup)
    }

    @Test fun cancellingAResolvedReadSkipsTheNextStageAndRetainsItsCleanupDeadline() = runBlocking {
        val entered = CompletableDeferred<Unit>()
        var settingsReads = 0
        var original: Long? = null
        var cleanup: Long? = null
        val loader = SuperuserStartupLoader { WorkMode.KSU }
        val job = launch(PageReadDeadline.context(9_000L)) {
            original = PageReadDeadline.currentNanos()
            loader.load {
                try { entered.complete(Unit); awaitCancellation() }
                finally { cleanup = PageReadDeadline.currentNanos() }
                @Suppress("UNREACHABLE_CODE")
                settingsReads++
            }
        }
        entered.await()
        job.cancelAndJoin()
        assertTrue(job.isCancelled)
        assertEquals(0, settingsReads)
        assertEquals(original, cleanup)
    }

    @Test fun coalescedExplicitPassesUseTheOriginalDeadline() = runBlocking {
        withContext(PageReadDeadline.context(9_000L)) {
            val original = PageReadDeadline.currentNanos()
            val seen = mutableListOf<Long?>()
            val loader = SuperuserStartupLoader { WorkMode.LITE }
            repeat(2) { assertTrue(loader.load { seen += PageReadDeadline.currentNanos() }) }
            assertEquals(listOf(original, original), seen)
        }
    }

    @Test fun laterExplicitRetryCanRunAfterTheExpiredRequest() = runBlocking {
        var calls = 0
        val loader = SuperuserStartupLoader { null }
        withContext(PageReadDeadline.context(0L)) { runCatching { loader.load { calls++ } } }
        assertEquals(0, calls)
        assertTrue(loader.load { calls++ })
        assertEquals(1, calls)
    }

    @Test fun aBackendFailureRetainsTheOriginalFailureAndNoSuccess() = runBlocking {
        val expected = IllegalStateException("SDK_UID_READ:ERR_MODULE_TEST_CHANNEL:-19999")
        val loader = SuperuserStartupLoader { null }
        val failure = runCatching { loader.load { throw expected } }.exceptionOrNull()
        assertSame(expected, failure)
    }
}
