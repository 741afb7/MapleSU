package dev.maplesu.manager.runtime.ultra

import java.lang.reflect.Proxy
import org.junit.Assert.*
import org.junit.Test

/** Preserve the original failure result when guard cleanup itself reports a failure. */
class GuardCleanupReceiptTest {
    private class Port {
        var marked = false
        var guard = false
        var blocks = false
        var markReturns = true
        var markFailure: RuntimeException? = null
        var installs = 0
        val cleanup = IllegalStateException("fixture storage failed")
        var outcome = UltraEnvironmentInstaller.Outcome(true, "OK")
        fun proxy(type: Class<*>): Any = Proxy.newProxyInstance(type.classLoader, arrayOf(type)) { _, method, _ ->
            when (method.name) {
                "blockedReason" -> if (marked && blocks) "SDK_IDENTITY_SCOPE_CHANGED" else null
                "state" -> UltraEnvironmentProbe.State.NotInstalled
                "kernelRootVerified", "alreadySubmitted" -> guard
                "recordAttempt", "refresh" -> Unit
                "idleVerified", "helperVerified", "channelVerified", "running", "functionalityVerified" -> true
                "prepare" -> null
                "markSubmitted" -> {
                    marked = true
                    guard = true
                    markFailure?.let { throw it }
                    markReturns
                }
                "clearUnsubmitted" -> throw cleanup
                "install" -> { installs++; outcome }
                "submit" -> { installs++; true }
                else -> error("Unexpected fixture method ${method.name}")
            }
        }
        fun auto() = UltraAutoSetupAttempt.run(proxy(UltraAutoSetupAttempt.Port::class.java) as UltraAutoSetupAttempt.Port)
        fun idle() = UltraIdleRecoveryAttempt.run(proxy(UltraIdleRecoveryAttempt.Port::class.java) as UltraIdleRecoveryAttempt.Port)!!
    }

    @Test fun autoKnownSdkFailureKeepsTheOriginalReasonAndCleanupFailure() {
        val port = Port().apply { outcome = UltraEnvironmentInstaller.Outcome(false, "ORIGINAL_SDK_FAILURE") }
        val result = port.auto()
        assertEquals("SDK_ERROR_ORIGINAL_SDK_FAILURE;cleanup=INSTALL_GUARD_CLEAR_FAILED:IllegalStateException", result.reason)
        assertTrue(result.attempted)
        assertFalse(result.installed)
        assertTrue(port.guard)
        assertEquals(1, port.installs)
    }

    @Test fun autoScopeLossKeepsTheOriginalReasonAndCleanupFailure() {
        val port = Port().apply { blocks = true }
        val result = port.auto()
        assertEquals("SDK_IDENTITY_SCOPE_CHANGED;cleanup=INSTALL_GUARD_CLEAR_FAILED:IllegalStateException", result.reason)
        assertFalse(result.attempted)
        assertFalse(result.installed)
        assertTrue(port.guard)
        assertEquals(0, port.installs)
    }

    @Test fun autoMarkFailureKeepsTheOriginalReasonAndCleanupFailure() {
        val port = Port().apply { markReturns = false }
        assertEquals("INSTALL_GUARD_STORE_FAILED;cleanup=INSTALL_GUARD_CLEAR_FAILED:IllegalStateException", port.auto().reason)
        assertTrue(port.guard)
        assertEquals(0, port.installs)
    }

    @Test fun idleZeroSubmissionKeepsTheOriginalReasonAndCleanupFailure() {
        for (scopeLoss in listOf(true, false)) {
            val port = Port().apply { blocks = scopeLoss; markReturns = scopeLoss }
            val result = port.idle()
            assertEquals((if (scopeLoss) "IDLE_SCOPE_CHANGED" else "IDLE_GUARD_STORE_FAILED") +
                ";cleanup=IDLE_GUARD_CLEAR_FAILED:IllegalStateException", result.reason)
            assertFalse(result.attempted)
            assertFalse(result.installed)
            assertTrue(port.guard)
            assertEquals(0, port.installs)
        }
    }

    @Test fun idleMarkExceptionKeepsItsPrimaryFailureAndCleanupCode() {
        val port = Port().apply { markFailure = UnsupportedOperationException("fixture mark failed") }
        assertEquals("IDLE_EXCEPTION:UnsupportedOperationException;cleanup=IDLE_GUARD_CLEAR_FAILED:IllegalStateException", port.idle().reason)
        assertTrue(port.guard)
        assertEquals(0, port.installs)
        assertArrayEquals(arrayOf(port.cleanup), port.markFailure!!.suppressed)
    }
}
