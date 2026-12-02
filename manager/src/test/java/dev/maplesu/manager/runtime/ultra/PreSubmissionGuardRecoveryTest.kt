package dev.maplesu.manager.runtime.ultra

import java.util.concurrent.CancellationException
import org.junit.Assert.*
import org.junit.Test

/** Complete attempt implementations are compiled in each lane; ports replace only external effects. */
class PreSubmissionGuardRecoveryTest {
    private class AutoPort : UltraAutoSetupAttempt.Port {
        var guard = false
        var blockedAfterMark = false
        var falseAfterMark = false
        var throwDuringMark = false
        var throwAfterMark = false
        var throwDuringInstall = false
        var preparationCancelled = false
        var marks = 0
        var clears = 0
        var installs = 0
        val cancellation = CancellationException("fixture cancellation")
        var cleanupFailure: RuntimeException? = null
        override fun blockedReason(): String? {
            if (marks > 0 && throwAfterMark) throw cancellation
            return if (marks > 0 && blockedAfterMark) "SDK_IDENTITY_SCOPE_CHANGED" else null
        }
        override fun state() = UltraEnvironmentProbe.State.NotInstalled
        override fun recordAttempt() = Unit
        override fun alreadySubmitted() = guard
        override fun markSubmitted(): Boolean {
            marks++
            guard = true
            if (throwDuringMark) throw cancellation
            return !falseAfterMark
        }
        override fun clearUnsubmitted() {
            clears++
            cleanupFailure?.let { throw it }
            guard = false
        }
        override fun install(): UltraEnvironmentInstaller.Outcome {
            installs++
            if (preparationCancelled) throw UltraInstallPreparationCancelled(cancellation)
            if (throwDuringInstall) throw cancellation
            return UltraEnvironmentInstaller.Outcome(true, "OK")
        }
        override fun refresh() = Unit
        fun run() = UltraAutoSetupAttempt.run(this)
    }

    @Test fun autoScopeLossAfterMarkReleasesKnownUnsubmittedGuardAndAllowsNextEvent() {
        val port = AutoPort().apply { blockedAfterMark = true }
        val result = port.run()
        assertEquals("SDK_IDENTITY_SCOPE_CHANGED", result.reason)
        assertFalse(result.attempted)
        assertEquals(0, port.installs)
        assertEquals(1, port.clears)
        assertFalse(port.guard)
        port.blockedAfterMark = false
        assertTrue(port.run().installed)
        assertEquals(1, port.installs)
    }

    @Test fun autoPartiallyStoredGuardReturningFalseIsStillKnownUnsubmitted() {
        val port = AutoPort().apply { falseAfterMark = true }
        assertEquals("INSTALL_GUARD_STORE_FAILED", port.run().reason)
        assertEquals(0, port.installs)
        assertFalse(port.guard)
        port.falseAfterMark = false
        assertTrue(port.run().installed)
    }

    @Test fun autoCancellationBeforeInstallReleasesOnlyKnownUnsubmittedGuard() {
        for (duringMark in listOf(true, false)) {
            val port = AutoPort().apply { throwDuringMark = duringMark; throwAfterMark = !duringMark }
            assertSame(port.cancellation, assertThrows(CancellationException::class.java) { port.run() })
            assertEquals(0, port.installs)
            assertFalse(port.guard)
            assertEquals(1, port.clears)
        }
    }

    @Test fun autoCleanupFailurePreservesOriginalCancellationAndRetainedGuard() {
        val cleanup = IllegalStateException("fixture cleanup failure")
        val port = AutoPort().apply { throwAfterMark = true; cleanupFailure = cleanup }
        assertSame(port.cancellation, assertThrows(CancellationException::class.java) { port.run() })
        assertTrue(port.guard)
        assertArrayEquals(arrayOf(cleanup), port.cancellation.suppressed)
    }

    @Test fun autoActualSubmissionCancellationKeepsGuardAndNeverReplays() {
        val port = AutoPort().apply { throwDuringInstall = true }
        assertSame(port.cancellation, assertThrows(CancellationException::class.java) { port.run() })
        assertTrue(port.guard)
        assertEquals(0, port.clears)
        port.throwDuringInstall = false
        assertEquals("INSTALL_RECONCILIATION_REQUIRED", port.run().reason)
        assertEquals(1, port.installs)
    }

    @Test fun autoKnownPreparationCancellationKeepsItsOriginalExceptionIfCleanupFails() {
        val cleanup = IllegalStateException("fixture cleanup failure")
        val port = AutoPort().apply { preparationCancelled = true; cleanupFailure = cleanup }
        assertSame(port.cancellation, assertThrows(CancellationException::class.java) { port.run() })
        assertArrayEquals(arrayOf(cleanup), port.cancellation.suppressed)
        assertTrue(port.guard)
    }

    @Test fun autoPreexistingGuardNeverEntersCleanupOrInstall() {
        val port = AutoPort().apply { guard = true }
        assertEquals("INSTALL_RECONCILIATION_REQUIRED", port.run().reason)
        assertTrue(port.guard)
        assertEquals(0, port.marks)
        assertEquals(0, port.clears)
        assertEquals(0, port.installs)
    }

    @Test fun idleScopeLossAfterMarkIsZeroSubmissionAndAllowsNextEvent() {
        val port = IdleGuardPort().apply { blockedAfterMark = true }
        val result = checkNotNull(UltraIdleRecoveryAttempt.run(port))
        assertEquals("IDLE_SCOPE_CHANGED", result.reason)
        assertFalse(result.attempted)
        assertEquals(0, port.submits)
        assertFalse(port.guard)
        assertEquals(1, port.clears)
        port.blockedAfterMark = false
        assertTrue(checkNotNull(UltraIdleRecoveryAttempt.run(port)).installed)
        assertEquals(1, port.submits)
    }

    @Test fun idleCommitFollowedByFalseStillReleasesKnownUnsubmittedGuard() {
        val port = IdleGuardPort().apply { falseAfterMark = true }
        assertEquals("IDLE_GUARD_STORE_FAILED", checkNotNull(UltraIdleRecoveryAttempt.run(port)).reason)
        assertFalse(port.guard)
        assertEquals(0, port.submits)
        port.falseAfterMark = false
        assertTrue(checkNotNull(UltraIdleRecoveryAttempt.run(port)).installed)
    }

    @Test fun idleCancellationBeforeSubmitReleasesOnlyKnownUnsubmittedGuard() {
        for (duringMark in listOf(true, false)) {
            val port = IdleGuardPort().apply { throwDuringMark = duringMark; throwAfterMark = !duringMark }
            assertSame(port.cancellation, assertThrows(CancellationException::class.java) {
                UltraIdleRecoveryAttempt.run(port)
            })
            assertFalse(port.guard)
            assertEquals(0, port.submits)
            assertEquals(1, port.clears)
        }
    }

    @Test fun idleCleanupFailurePreservesOriginalCancellationAndRetainedGuard() {
        val cleanup = IllegalStateException("fixture cleanup failure")
        val port = IdleGuardPort().apply { throwAfterMark = true; cleanupFailure = cleanup }
        assertSame(port.cancellation, assertThrows(CancellationException::class.java) {
            UltraIdleRecoveryAttempt.run(port)
        })
        assertTrue(port.guard)
        assertArrayEquals(arrayOf(cleanup), port.cancellation.suppressed)
    }

    @Test fun idleActualSubmissionCancellationKeepsGuardAndNeverReplays() {
        val port = IdleGuardPort().apply { throwDuringSubmit = true }
        assertSame(port.cancellation, assertThrows(CancellationException::class.java) {
            UltraIdleRecoveryAttempt.run(port)
        })
        assertTrue(port.guard)
        assertEquals(0, port.clears)
        port.throwDuringSubmit = false
        assertEquals("IDLE_RECOVERY_ALREADY_SUBMITTED", checkNotNull(UltraIdleRecoveryAttempt.run(port)).reason)
        assertEquals(1, port.submits)
    }

    @Test fun idlePreexistingGuardNeverEntersCleanupOrSubmit() {
        val port = IdleGuardPort().apply { guard = true }
        assertEquals("IDLE_RECOVERY_ALREADY_SUBMITTED", checkNotNull(UltraIdleRecoveryAttempt.run(port)).reason)
        assertTrue(port.guard)
        assertEquals(0, port.marks)
        assertEquals(0, port.clears)
        assertEquals(0, port.submits)
    }
}
