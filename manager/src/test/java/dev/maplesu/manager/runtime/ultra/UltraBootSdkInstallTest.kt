package dev.maplesu.manager.runtime.ultra

import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test

class UltraBootSdkInstallTest {
    private companion object {
        fun receipt(error: String = "OK", code: Int = 0): NativeReceipt = requireNotNull(
            NativeReceipt.parse(JSONObject().put("backend", "maplesu_ultra")
                .put("operation", "install_maplesu_environment").put("ok", error == "OK")
                .put("sdkError", error).put("sdkErrorCode", code).toString()),
        )
    }

    private class Port : UltraBootSdkInstall.Port {
        val calls = mutableListOf<String>()
        var valid = true
        var state: String? = "NotInstalled"
        var prepareOk = true
        var guardOk = true
        var guardStored = false
        var submissions = 0
        var stateAfterSubmit: String? = "Running"
        var submitError: Exception? = null
        var submitReceipt = receipt()
        var root = true
        var whitelist = true
        var managerSu = true
        var modules = true
        var after: (String) -> Unit = {}
        private fun <T> observed(name: String, value: T): T = value.also {
            calls += name
            after(name)
        }
        override fun current() = valid && !Thread.currentThread().isInterrupted
        override fun environmentState() = observed("state", state)
        override fun prepare() = observed("prepare", prepareOk)
        override fun markSubmitted(): Boolean {
            if (guardOk) guardStored = true
            return observed("guard", guardOk)
        }
        override fun clearUnsubmitted(): String? { guardStored = false; return null }
        override fun submit(): NativeReceipt {
            assertTrue("The guard must be durable before submitting", guardStored)
            submissions++
            state = stateAfterSubmit
            observed("submit", Unit)
            submitError?.let { throw it }
            return submitReceipt
        }
        override fun rootVerified() = observed("root", root)
        override fun whitelistVerified() = observed("whitelist", whitelist)
        override fun managerSuVerified() = observed("manager-su", managerSu)
        override fun moduleListVerified() = observed("modules", modules)
        fun run() = UltraBootSdkInstall.ensure(guardStored, this)
    }

    @Test fun cancelledPreparationKeepsTheOriginalCancellationAndNeverSubmits() {
        val port = Port()
        val cancelled = java.util.concurrent.CancellationException("publication cancelled")
        port.after = { if (it == "prepare") throw cancelled }
        assertSame(cancelled, assertThrows(java.util.concurrent.CancellationException::class.java) { port.run() })
        assertFalse(port.guardStored)
        assertEquals(0, port.submissions)
    }

    @Test fun hotLoadIsGuardedAndAllReadbacksAreRequired() {
        val port = Port()
        val result = port.run()
        assertTrue(result.ready)
        assertTrue(result.submitted)
        assertEquals("RUNNING_VERIFIED", result.reason)
        assertTrue(requireNotNull(result.submission).succeeded)
        assertEquals(listOf("prepare", "guard", "submit",
            "state", "root", "whitelist", "manager-su", "modules"), port.calls)
        assertTrue(port.run().ready)
        assertEquals(1, port.submissions)
    }

    @Test fun initialRunningStillSubmitsOnceBeforeActualReadbacks() {
        val port = Port().apply { state = "Running" }
        val result = port.run()
        assertTrue(result.ready)
        assertTrue(result.submitted)
        assertTrue(port.guardStored)
        assertEquals(1, port.submissions)
        assertEquals("prepare", port.calls.first())
    }

    @Test fun faultAndUnknownStatesAllowOneActualHotload() {
        for (state in listOf("Fault", "Unknown", null)) {
            val port = Port().apply { this.state = state }
            val result = port.run()
            assertTrue(result.ready)
            assertTrue(result.submitted)
            assertTrue(port.guardStored)
            assertEquals(1, port.submissions)
            assertEquals(listOf("prepare", "guard", "submit", "state", "root",
                "whitelist", "manager-su", "modules"), port.calls)
        }
    }

    @Test fun installationDoesNotRunCapabilityProbesOrInitialStateReads() {
        val port = Port()
        assertTrue(port.run().ready)
        assertFalse(port.calls.contains("channel"))
        assertFalse(port.calls.contains("metadata"))
        assertEquals(1, port.calls.count { it == "state" })
        assertTrue(port.calls.indexOf("submit") < port.calls.indexOf("state"))
        assertEquals(1, port.submissions)
    }

    @Test fun alreadySubmittedNonRunningStatesNeverReplay() {
        for (state in listOf("NotInstalled", "Fault", "Unknown", null)) {
            val port = Port().apply { this.state = state; guardStored = true }
            assertEquals("HOTLOAD_RECONCILIATION_REQUIRED", port.run().reason)
            assertTrue(port.guardStored)
            assertEquals(0, port.submissions)
            assertFalse(port.calls.contains("prepare"))
        }
    }

    @Test fun preparationAndGuardFailurePreventSubmission() {
        for (failure in listOf("prepare", "guard")) {
            val port = Port().apply {
                prepareOk = failure != "prepare"
                guardOk = failure != "guard"
            }
            assertFalse(port.run().ready)
            assertEquals(0, port.submissions)
            assertFalse(port.guardStored)
        }
    }

    @Test fun lostReplyIsReconciledWithoutReplayingTheInstall() {
        val port = Port().apply { submitError = IllegalStateException("reply lost") }
        assertTrue(port.run().ready)
        assertTrue(port.guardStored)
        assertTrue(port.run().ready)
        assertEquals(1, port.submissions)
    }

    @Test fun unresolvedLostReplyRetainsTheGuardAcrossReload() {
        val port = Port().apply {
            submitError = IllegalStateException("reply lost")
            stateAfterSubmit = "NotInstalled"
        }
        assertEquals("HOTLOAD_RECONCILIATION_REQUIRED", port.run().reason)
        assertEquals("HOTLOAD_RECONCILIATION_REQUIRED", port.run().reason)
        assertEquals(1, port.submissions)
        val reloaded = Port().apply { guardStored = port.guardStored }
        assertEquals("HOTLOAD_RECONCILIATION_REQUIRED", reloaded.run().reason)
        assertEquals(0, reloaded.submissions)
    }

    @Test fun failedHotLoadKeepsTheSdkOperationAndErrorWithoutRetrying() {
        val port = Port().apply {
            submitReceipt = receipt("ERR_MODULE_NO_BOOT", -19998)
            stateAfterSubmit = "NotInstalled"
        }
        val result = port.run()
        assertFalse(result.ready)
        assertTrue(result.submitted)
        assertEquals("HOTLOAD_RECONCILIATION_REQUIRED:install_maplesu_environment:ERR_MODULE_NO_BOOT:-19998",
            result.reason)
        val submission = requireNotNull(result.submission)
        assertFalse(submission.succeeded)
        assertEquals("install_maplesu_environment", submission.operation)
        assertEquals("ERR_MODULE_NO_BOOT", submission.sdkError)
        assertEquals(-19998, submission.sdkErrorCode)
        assertEquals("HOTLOAD_RECONCILIATION_REQUIRED", port.run().reason)
        assertEquals(1, port.submissions)
        assertTrue(port.guardStored)
    }

    @Test fun failedReceiptStillReconcilesARunningEnvironment() {
        val port = Port().apply { submitReceipt = receipt("MAPLESU_SDK_PROCESS_ERROR", -1006) }
        val result = port.run()
        assertTrue(result.ready)
        assertEquals("RUNNING_VERIFIED", result.reason)
        assertEquals("MAPLESU_SDK_PROCESS_ERROR", requireNotNull(result.submission).sdkError)
        assertTrue(port.run().ready)
        assertEquals(1, port.submissions)
    }

    @Test fun acceptedHotLoadStillNeedsRunningAndDoesNotReplay() {
        val port = Port().apply { stateAfterSubmit = "Unknown" }
        val result = port.run()
        assertFalse(result.ready)
        assertEquals("HOTLOAD_RECONCILIATION_REQUIRED", result.reason)
        assertTrue(requireNotNull(result.submission).succeeded)
        assertFalse(port.run().ready)
        assertEquals(1, port.submissions)
    }

    @Test fun submissionDiagnosticsExcludeRawDetailsAndCredentialPaths() {
        val secret = "Aa1".repeat(16)
        val source = receipt("ERR_MODULE_NO_BOOT", -19998)
        val port = Port().apply {
            submitReceipt = source.copy(reason = secret,
                data = JSONObject().put("path", "/data/${secret.take(16)}/${secret}"), raw = secret)
            stateAfterSubmit = "NotInstalled"
        }
        val result = port.run()
        assertFalse(result.toString().contains(secret))
        assertFalse(result.toString().contains(secret.take(16)))
        assertEquals(-19998, requireNotNull(result.submission).sdkErrorCode)
    }

    @Test fun sessionOrAdmissionChangesDuringProbesAbortBeforeMutation() {
        for (boundary in listOf("prepare")) {
            val port = Port().apply { after = { if (it == boundary) valid = false } }
            assertEquals(boundary, "SESSION_CHANGED", port.run().reason)
            assertFalse(port.guardStored)
            assertEquals(0, port.submissions)
        }
    }

    @Test fun sessionChangeAfterGuardReleasesOnlyTheUnenteredSubmission() {
        val port = Port().apply { after = { if (it == "guard") valid = false } }
        assertEquals("SESSION_CHANGED", port.run().reason)
        assertFalse(port.guardStored)
        assertEquals(0, port.submissions)
        port.valid = true
        port.after = {}
        assertTrue(port.run().ready)
        assertEquals(1, port.submissions)
    }

    @Test fun sessionChangesDuringReadyReadbacksNeverReportReady() {
        for (boundary in listOf("state", "root", "whitelist", "manager-su", "modules")) {
            val port = Port().apply {
                state = "Running"
                guardStored = true
                after = { if (it == boundary) valid = false }
            }
            val result = port.run()
            assertEquals(boundary, "SESSION_CHANGED", result.reason)
            assertFalse(result.ready)
            assertEquals(0, port.submissions)
        }
    }

    @Test fun missingRootWhitelistOrModulesNeverReportsReady() {
        for (boundary in listOf("root", "whitelist", "manager-su", "modules")) {
            val port = Port().apply {
                state = "Running"
                guardStored = true
                root = boundary != "root"
                whitelist = boundary != "whitelist"
                managerSu = boundary != "manager-su"
                modules = boundary != "modules"
            }
            assertFalse(port.run().ready)
            assertEquals(0, port.submissions)
        }
    }

    @Test fun interruptedSubmissionDoesNotContinueIntoOtherSdkOperations() {
        val port = Port().apply { submitError = InterruptedException("cancelled") }
        try {
            assertEquals("SESSION_CHANGED", port.run().reason)
            assertTrue(Thread.currentThread().isInterrupted)
            assertEquals(1, port.submissions)
            assertFalse(port.calls.contains("root"))
            assertFalse(port.calls.contains("whitelist"))
        } finally {
            Thread.interrupted()
        }
    }

    @Test fun cancelledSubmissionPropagatesAndRetainsTheGuardWithoutReadbacks() {
        val cancelled = java.util.concurrent.CancellationException("installation cancelled")
        val port = Port().apply { submitError = cancelled }
        assertSame(cancelled, assertThrows(java.util.concurrent.CancellationException::class.java) { port.run() })
        assertTrue(port.guardStored)
        assertEquals(1, port.submissions)
        assertEquals(0, port.calls.count { it == "state" })
        assertFalse(port.calls.contains("root"))
        assertFalse(port.calls.contains("whitelist"))
    }
    @Test fun committedHotloadReplyLossDoesNotRollbackOrResubmitAcrossRefreshes() {
        val port = Port().apply {
            submitReceipt = receipt("HOTLOAD_REPLY_LOST", -21002)
            stateAfterSubmit = "Unknown"
        }
        val pending = port.run()
        assertFalse(pending.ready)
        assertTrue(pending.submitted)
        assertEquals(-21002, pending.submission?.sdkErrorCode)
        repeat(3) { assertFalse(port.run().ready) }
        assertEquals(1, port.submissions)
        port.state = "NotInstalled"
        assertEquals("HOTLOAD_RECONCILIATION_REQUIRED", port.run().reason)
        assertEquals(1, port.submissions)
        port.state = "Running"
        assertTrue(port.run().ready)
        assertEquals(1, port.submissions)
    }

}
