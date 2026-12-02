package dev.maplesu.manager.runtime.ultra

import android.content.SharedPreferences
import java.lang.reflect.Proxy
import java.util.concurrent.CancellationException
import org.junit.Assert.*
import org.junit.Test

/** The observed Android contract: commit mutates memory first; disk failure does not undo it. */
class UltraKnownUnsubmittedGuardTest {
    private val key = "submittedBootId"
    private val boot = "fixture-boot"
    private val code = "INSTALL_GUARD_CLEAR_FAILED"

    private class Preferences(initial: Map<String, String> = emptyMap()) {
        val memory = initial.toMutableMap()
        val disk = initial.toMutableMap()
        var writable = true
        var writeFailure: Exception? = null
        var commits = 0
        var memoryGeneration = 0
        var diskGeneration = 0
        val value = Proxy.newProxyInstance(SharedPreferences::class.java.classLoader,
            arrayOf(SharedPreferences::class.java)) { _, method, arguments ->
            when (method.name) {
                "getAll" -> memory.toMap()
                "getString" -> memory[arguments!![0]] ?: arguments[1]
                "edit" -> editor()
                else -> error("Unexpected preferences method ${method.name}")
            }
        } as SharedPreferences

        private fun editor(): SharedPreferences.Editor {
            val edits = linkedMapOf<String, String?>()
            lateinit var proxy: SharedPreferences.Editor
            proxy = Proxy.newProxyInstance(SharedPreferences.Editor::class.java.classLoader,
                arrayOf(SharedPreferences.Editor::class.java)) { _, method, arguments ->
                when (method.name) {
                    "putString" -> { edits[arguments!![0] as String] = arguments[1] as String?; proxy }
                    "remove" -> { edits[arguments!![0] as String] = null; proxy }
                    "commit" -> {
                        commits++
                        val old = memory.toMap()
                        for ((name, value) in edits) {
                            if (value == null) memory.remove(name) else memory[name] = value
                        }
                        if (old != memory) memoryGeneration++
                        writeFailure?.let { throw it }
                        if (!writable) false else {
                            if (diskGeneration < memoryGeneration) {
                                disk.clear(); disk.putAll(memory); diskGeneration = memoryGeneration
                            }
                            true
                        }
                    }
                    else -> error("Unexpected editor method ${method.name}")
                }
            } as SharedPreferences.Editor
            return proxy
        }
    }

    private fun failure(block: () -> Unit): Exception = try {
        block(); throw AssertionError("expected cleanup failure")
    } catch (error: Exception) { error }

    @Test fun pendingRecoveryKeepsCancellationAndCleanupDetailsAcrossScopeLoss() {
        for (prefix in listOf("INSTALL_GUARD_CLEAR_FAILED", "IDLE_GUARD_CLEAR_FAILED")) {
            for (recovery in listOf("$prefix:IllegalStateException", "${prefix}_GUARD_CHANGED")) {
                val original = "EXCEPTION:CancellationException;recovery=$recovery"
                val result = UltraEnvironmentAutoSetup.Result(false, false, original)
                val converted = result.copy(reason = checkNotNull(result.guardCleanupScopeReason()))
                assertEquals("$original;scope=SDK_IDENTITY_SCOPE_CHANGED", converted.reason)
                assertFalse(converted.attempted)
                assertFalse(converted.installed)
                assertEquals(converted.reason, converted.guardCleanupScopeReason())
            }
        }
    }

    @Test fun unrelatedOrIncompleteRecoveryKeepsItsExistingScopeBranch() {
        for (recovery in listOf("OTHER_FAILED:IllegalStateException", "INSTALL_GUARD_CLEAR_FAILED",
            "IDLE_GUARD_CLEAR_FAILED", "INSTALL_GUARD_CLEAR_FAILED_GUARD_CHANGED_OTHER")) {
            assertNull(UltraEnvironmentAutoSetup.Result(false, false,
                "EXCEPTION:CancellationException;recovery=$recovery").guardCleanupScopeReason())
        }
    }

    private fun failedCleanup(preferences: Preferences, guard: UltraKnownUnsubmittedGuard): UltraKnownUnsubmittedGuard.Reservation {
        val reservation = guard.attempt(preferences.value, key, boot)
        assertTrue(reservation.markSubmitted())
        preferences.writable = false
        assertEquals(code, failure { reservation.clearUnsubmitted() }.message)
        assertNull(preferences.memory[key])
        assertEquals(boot, preferences.disk[key])
        return reservation
    }

    @Test fun failedDeleteIsRetriedEvenThoughMemoryNoLongerHasTheGuard() {
        val preferences = Preferences()
        val guard = UltraKnownUnsubmittedGuard(code)
        failedCleanup(preferences, guard)
        preferences.writable = true
        val commits = preferences.commits
        assertNull(guard.retryPendingCleanup())
        assertEquals(commits + 1, preferences.commits)
        assertNull(preferences.disk[key])
    }

    @Test fun failedRetryBlocksANewReservationAndRetainsOriginalFailure() {
        val preferences = Preferences()
        val guard = UltraKnownUnsubmittedGuard(code)
        failedCleanup(preferences, guard)
        val primary = "SDK_IDENTITY_SCOPE_CHANGED;cleanup=$code:IllegalStateException"
        guard.rememberFailure(primary)
        assertEquals("$primary;recovery=$code:IllegalStateException", guard.retryPendingCleanup())
        assertEquals("${code}_PENDING", failure { guard.attempt(preferences.value, key, boot) }.message)
        assertEquals(boot, preferences.disk[key])
    }

    @Test fun failedReserveMemoryMutationAlsoOwnsDeferredCleanup() {
        val preferences = Preferences().apply { writable = false }
        val guard = UltraKnownUnsubmittedGuard(code)
        val reservation = guard.attempt(preferences.value, key, boot)
        assertFalse(reservation.markSubmitted())
        assertEquals(boot, preferences.memory[key])
        assertNull(preferences.disk[key])
        failure { reservation.clearUnsubmitted() }
        assertNull(preferences.memory[key])
        preferences.writable = true
        val commits = preferences.commits
        assertNull(guard.retryPendingCleanup())
        assertEquals(commits + 1, preferences.commits)
        assertNull(preferences.disk[key])
    }

    @Test fun changedGuardIsPreservedWithoutWritingOrStartingAnotherAttempt() {
        val preferences = Preferences()
        val guard = UltraKnownUnsubmittedGuard(code)
        failedCleanup(preferences, guard)
        preferences.writable = true
        assertTrue(preferences.value.edit().putString(key, "another-boot").commit())
        val commits = preferences.commits
        assertEquals("KNOWN_UNSUBMITTED_CLEANUP_PENDING;recovery=${code}_GUARD_CHANGED", guard.retryPendingCleanup())
        assertEquals(commits, preferences.commits)
        assertEquals("another-boot", preferences.disk[key])
        failure { guard.attempt(preferences.value, key, boot) }
    }

    @Test fun newProcessDoesNotInferHistoricalGuardWasUnsubmitted() {
        val preferences = Preferences(mapOf(key to boot))
        val restarted = UltraKnownUnsubmittedGuard(code)
        assertNull(restarted.retryPendingCleanup())
        assertEquals(0, preferences.commits)
        assertEquals(boot, preferences.disk[key])
    }

    @Test fun reservedButNotKnownUnsubmittedDoesNotBecomePendingCleanup() {
        val preferences = Preferences()
        val guard = UltraKnownUnsubmittedGuard(code)
        assertTrue(guard.attempt(preferences.value, key, boot).markSubmitted())
        assertNull(guard.retryPendingCleanup())
        assertEquals(1, preferences.commits)
        assertEquals(boot, preferences.disk[key])
    }

    @Test fun retiredReservationDoesNotClearANewerSameBootSubmission() {
        val preferences = Preferences()
        val guard = UltraKnownUnsubmittedGuard(code)
        val old = guard.attempt(preferences.value, key, boot)
        assertTrue(old.markSubmitted())
        old.clearUnsubmitted()
        assertTrue(guard.attempt(preferences.value, key, boot).markSubmitted())
        val commits = preferences.commits
        old.clearUnsubmitted()
        assertEquals(commits, preferences.commits)
        assertEquals(boot, preferences.disk[key])
    }

    @Test fun skippedReservationOwnsNoHistoricalKey() {
        val preferences = Preferences(mapOf(key to boot))
        val guard = UltraKnownUnsubmittedGuard(code)
        guard.attempt(preferences.value, key, boot).clearUnsubmitted()
        assertEquals(0, preferences.commits)
        assertEquals(boot, preferences.disk[key])
    }

    @Test fun thrownStorageFailureAlsoRetainsPendingOwnership() {
        val preferences = Preferences()
        val guard = UltraKnownUnsubmittedGuard(code)
        val reservation = guard.attempt(preferences.value, key, boot)
        assertTrue(reservation.markSubmitted())
        val error = UnsupportedOperationException("fixture write error")
        preferences.writeFailure = error
        assertSame(error, failure { reservation.clearUnsubmitted() })
        assertNull(preferences.memory[key])
        preferences.writeFailure = null
        assertNull(guard.retryPendingCleanup())
        assertNull(preferences.disk[key])
    }

    @Test fun cancellationDuringCleanupRetryKeepsTheOriginalCancellationAndPendingWork() {
        val preferences = Preferences()
        val guard = UltraKnownUnsubmittedGuard(code)
        failedCleanup(preferences, guard)
        val cancelled = CancellationException("fixture cancellation")
        preferences.writeFailure = cancelled
        assertSame(cancelled, failure { guard.retryPendingCleanup() })
        preferences.writeFailure = null
        preferences.writable = true
        assertNull(guard.retryPendingCleanup())
        assertNull(preferences.disk[key])
    }

    @Test fun autoHelperPreSubmitCancellationPreservesSuppressedCleanupAndThenRecovers() {
        val preferences = Preferences()
        val guard = UltraKnownUnsubmittedGuard(code)
        val reservation = guard.attempt(preferences.value, key, boot)
        val cancelled = CancellationException("fixture cancellation")
        var marked = false
        var submits = 0
        val port = Proxy.newProxyInstance(UltraAutoSetupAttempt.Port::class.java.classLoader,
            arrayOf(UltraAutoSetupAttempt.Port::class.java)) { _, method, _ ->
            when (method.name) {
                "blockedReason" -> { if (marked) throw cancelled; null }
                "state" -> UltraEnvironmentProbe.State.NotInstalled
                "alreadySubmitted" -> false
                "recordAttempt", "refresh" -> Unit
                "markSubmitted" -> reservation.markSubmitted().also { marked = true; preferences.writable = false }
                "clearUnsubmitted" -> reservation.clearUnsubmitted()
                "install" -> { submits++; UltraEnvironmentInstaller.Outcome(true, "OK") }
                else -> error("Unexpected auto method ${method.name}")
            }
        } as UltraAutoSetupAttempt.Port
        assertSame(cancelled, failure { UltraAutoSetupAttempt.run(port) })
        assertEquals(1, cancelled.suppressed.size)
        assertEquals(code, cancelled.suppressed.single().message)
        assertEquals(0, submits)
        assertNull(preferences.memory[key])
        assertEquals(boot, preferences.disk[key])
        preferences.writable = true
        assertNull(guard.retryPendingCleanup())
        assertNull(preferences.disk[key])
    }

    @Test fun idleHelperKeepsActualOrUnknownSubmissionOutOfPendingCleanup() {
        val preferences = Preferences()
        val idleCode = "IDLE_GUARD_CLEAR_FAILED"
        val guard = UltraKnownUnsubmittedGuard(idleCode)
        val reservation = guard.attempt(preferences.value, key, boot)
        var submits = 0
        val port = Proxy.newProxyInstance(UltraIdleRecoveryAttempt.Port::class.java.classLoader,
            arrayOf(UltraIdleRecoveryAttempt.Port::class.java)) { _, method, _ ->
            when (method.name) {
                "blockedReason", "prepare" -> null
                "alreadySubmitted" -> false
                "idleVerified", "helperVerified", "channelVerified", "running", "functionalityVerified" -> true
                "markSubmitted" -> reservation.markSubmitted()
                "clearUnsubmitted" -> reservation.clearUnsubmitted()
                "submit" -> { submits++; false }
                else -> error("Unexpected idle method ${method.name}")
            }
        } as UltraIdleRecoveryAttempt.Port
        assertEquals("IDLE_START_FAILED", UltraIdleRecoveryAttempt.run(port)!!.reason)
        assertEquals(1, submits)
        val commits = preferences.commits
        assertNull(guard.retryPendingCleanup())
        assertEquals(commits, preferences.commits)
        assertEquals(boot, preferences.disk[key])
    }
}
