package dev.maplesu.manager.jailbreak

import org.junit.Assert.*
import org.junit.Test

class ProviderStageFailureTest {
    private val verify = "patch: crash_dump64 verification failed"
    private val unsupported = "patch: DEVICE NOT VULNERABLE"
    private val patch = "patch: ERROR - failed to patch files"

    @Test fun originalPatchFailurePrecedesTheMissingBackendReceipt() {
        val lines = mutableListOf("=== exploit (patching files) ===", verify, unsupported, patch,
            "restore: /apex/com.android.runtime/bin/crash_dump64 verified (1408 bytes @ 0)",
            "maplesu-restore: failures=0")
        val failure = ProviderStageFailure.from(lines, 67, true)!!
        assertEquals("DIRTYFRAG_PATCH_VERIFICATION_FAILED", failure.code)
        assertEquals("patch", failure.stage)
        assertEquals(67, failure.exitCode)
        assertEquals(listOf(verify, unsupported, patch), failure.rawLines)
        assertTrue(failure.detail.contains("exitCode=67"))
        assertTrue(failure.detail.contains("handover/restore effects unconfirmed"))
        assertFalse(failure.detail.contains("maplesu-restore: failures=0"))
        lines.clear()
        assertEquals(listOf(verify, unsupported, patch), failure.rawLines)
    }

    @Test fun aLiveProcessOrIncompleteOutputDoesNotInventATerminalFailure() {
        assertNull(ProviderStageFailure.from(listOf(verify), null, true))
        assertNull(ProviderStageFailure.from(listOf(verify), 67, false))
    }

    @Test fun aRealZeroExitDoesNotEraseTheSourcesExplicitFailure() {
        assertEquals(0, ProviderStageFailure.from(listOf(verify), 0, true)?.exitCode)
    }

    @Test fun aDifferentNativeFailureKeepsItsOwnReason() {
        assertEquals("DIRTYFRAG_DEVICE_NOT_VULNERABLE",
            ProviderStageFailure.from(listOf(unsupported, patch), 1, true)?.code)
        assertEquals("DIRTYFRAG_PATCH_FAILED",
            ProviderStageFailure.from(listOf(patch), 1, true)?.code)
    }

    @Test fun unrelatedOrQuotedLogTextDoesNotBecomeAPatchVerdict() {
        for (line in listOf("", "another stage failed", "quoted: $verify", "$verify extra")) {
            assertNull(ProviderStageFailure.from(listOf(line), 64, true))
        }
    }
}
