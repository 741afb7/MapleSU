package dev.maplesu.manager.runtime.ultra

import org.junit.Assert.*
import org.junit.Test

/** The same conversion is used by outer setup, boot setup, and idle scope exits. */
class GuardScopeReceiptTest {
    @Test fun autoAndIdleCleanupReasonsSurviveScopeLossWithoutChangingAttemptFacts() {
        for (reason in listOf(
            "SDK_IDENTITY_SCOPE_CHANGED;cleanup=INSTALL_GUARD_CLEAR_FAILED:IllegalStateException",
            "INSTALL_GUARD_STORE_FAILED;cleanup=INSTALL_GUARD_CLEAR_FAILED:IllegalStateException",
            "IDLE_SCOPE_CHANGED;cleanup=IDLE_GUARD_CLEAR_FAILED:IllegalStateException",
            "IDLE_GUARD_STORE_FAILED;cleanup=IDLE_GUARD_CLEAR_FAILED:IllegalStateException",
        )) {
            val result = UltraEnvironmentAutoSetup.Result(false, false, reason)
            val converted = result.copy(reason = checkNotNull(result.guardCleanupScopeReason()))
            assertEquals("$reason;scope=SDK_IDENTITY_SCOPE_CHANGED", converted.reason)
            assertFalse(converted.attempted)
            assertFalse(converted.installed)
        }
    }

    @Test fun nestedSetupScopeExitsKeepOneScopeSuffixAndTheOriginalSdkFailure() {
        for (original in listOf(
            "SDK_ERROR_ORIGINAL_FAILURE;cleanup=INSTALL_GUARD_CLEAR_FAILED:IllegalStateException",
            "SDK:POLICY_BACKEND_PREPARATION_FAILED:ORIGINAL;cleanup=INSTALL_GUARD_CLEAR_FAILED:IllegalStateException",
        )) {
            val result = UltraEnvironmentAutoSetup.Result(true, false, original)
            val first = result.copy(reason = checkNotNull(result.guardCleanupScopeReason()))
            val second = first.copy(reason = checkNotNull(first.guardCleanupScopeReason()))
            assertEquals(first, second)
            assertTrue(second.attempted)
            assertFalse(second.installed)
            assertEquals("$original;scope=SDK_IDENTITY_SCOPE_CHANGED", second.reason)
        }
    }

    @Test fun unrelatedAndIncompleteReasonsKeepTheirExistingScopeBranches() {
        for (reason in listOf("INSTALLED", "INSTALL_RECONCILIATION_REQUIRED", "AUTHORIZATION_SYNC_PENDING",
            "SDK:POLICY_BACKEND_PREPARATION_FAILED:ORIGINAL", "IDLE_EXCEPTION:IllegalStateException",
            "INSTALL_GUARD_CLEAR_FAILED", ";cleanup=OTHER_FAILED:IllegalStateException")) {
            assertNull(UltraEnvironmentAutoSetup.Result(true, false, reason).guardCleanupScopeReason())
        }
    }
}
