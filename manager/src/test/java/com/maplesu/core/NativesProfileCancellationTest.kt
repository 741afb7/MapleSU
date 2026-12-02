package com.maplesu.core

import dev.maplesu.manager.ksu.BlockedNativesFacadePort
import dev.maplesu.manager.ksu.NativesFacade
import dev.maplesu.manager.ksu.NativesFacadePort
import dev.maplesu.manager.ksu.NativesFacadeTarget
import java.io.IOException
import kotlinx.coroutines.CancellationException
import org.junit.After
import org.junit.Assert.*
import org.junit.Test

class NativesProfileCancellationTest {
    @After fun reset() {
        NativesFacade.resetForTest()
        Thread.interrupted()
    }

    private fun failRead(error: Throwable) {
        NativesFacade.installForTest(NativesFacadeTarget.KSU,
            object : NativesFacadePort by BlockedNativesFacadePort {
                override fun getAppProfile(key: String?, uid: Int): Natives.Profile? = throw error
            })
    }

    @Test fun freshReadPreservesTheOriginalCancellation() {
        val cancelled = CancellationException("fixture-page-disposed")
        failRead(cancelled)
        assertSame(cancelled, assertThrows(CancellationException::class.java) {
            Natives.getAppProfileFreshDetailed("fixture.target", 110123)
        })
    }

    @Test fun freshReadRestoresInterruptAndPreservesItsCause() {
        val interrupted = InterruptedException("fixture-read-interrupted")
        failRead(interrupted)
        val cancelled = assertThrows(CancellationException::class.java) {
            Natives.getAppProfileFreshDetailed("fixture.target", 110123)
        }
        assertSame(interrupted, cancelled.cause)
        assertTrue(Thread.currentThread().isInterrupted)
    }

    @Test fun genuineReadFailureKeepsTheExistingProductResult() {
        failRead(IOException("fixture-read-io"))
        val read = Natives.getAppProfileFreshDetailed("fixture.target", 110123)
        assertNull(read.profile)
        assertEquals("PROFILE_READ_EXCEPTION", read.code)
        assertEquals("IOException: fixture-read-io", read.detail)
        assertFalse(Thread.currentThread().isInterrupted)
    }
}
