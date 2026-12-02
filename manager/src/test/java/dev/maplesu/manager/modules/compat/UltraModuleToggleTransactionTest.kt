package dev.maplesu.manager.modules.compat

import dev.maplesu.manager.ultra.model.MapleSuModInstalledItem
import dev.maplesu.manager.runtime.ultra.NativeReceipt
import dev.maplesu.manager.runtime.ultra.UltraOutcome
import dev.maplesu.manager.runtime.ultra.UltraPhase
import org.junit.Assert.*
import org.junit.Test
import org.json.JSONObject

class UltraModuleToggleTransactionTest {
    private val id = "touch_boost_oplus_1021_000000000"
    private fun receipt(enabled: Boolean, reboot: Boolean = true, supported: Boolean = true,
                        runtime: String = "Running", moduleId: String = id, abiVersion: Int = 1,
                        operation: String = "get_module_control") = NativeReceipt.parse(
        """{"schemaVersion":1,"backend":"maplesu_ultra","operation":"$operation","ok":true,"sdkError":"OK","sdkErrorCode":0,
            "data":{"abiVersion":$abiVersion,"id32":${JSONObject.quote(moduleId)},"enabled":$enabled,"needsReboot":$reboot,
            "supportsEnableToggle":$supported,"runtimeState":"$runtime"}}""",
    )!!
    private inner class Host : UltraModuleHost {
        var state = true
        var writes = 0
        var reads = 0
        var read: (() -> NativeReceipt)? = null
        var change: (() -> NativeReceipt)? = null
        var changed: NativeReceipt? = null
        override fun moduleControl(id32: String): NativeReceipt { reads++; return read?.invoke() ?: receipt(state, moduleId=id32) }
        override fun setModuleEnabled(id32: String, enabled: Boolean): NativeReceipt {
            writes++
            return (change?.invoke() ?: run {
                state = enabled; receipt(state, moduleId=id32, operation="set_module_enabled")
            }).also { changed = it }
        }
        override fun environmentState(): NativeReceipt = error("unused")
        override fun parseModuleDescriptor(zipPath: String): NativeReceipt = error("never execute descriptor callbacks")
        override fun installModule(zipPath: String, devRunOnce: Boolean): NativeReceipt = error("never reinstall")
        override fun uninstallModule(id32: String): NativeReceipt = error("never uninstall")
        override fun modules(): List<MapleSuModInstalledItem> = error("never flatten SDK receipts")
        override fun openModuleWebUI(id32: String): NativeReceipt = error("never execute module entry")
        fun run(enabled: Boolean = false) = UltraModuleToggleTransaction(this).setEnabled(id, enabled)
    }

    @Test fun disablePersistsAndReadsDesiredStateWithoutClaimingImmediateStop() {
        val h = Host();val r = h.run()
        assertEquals(UltraOutcome.PENDING_REBOOT,r.outcome);assertTrue(r.needsReboot)
        assertFalse(r.data!!.getBoolean("enabled"));assertEquals("Running",r.data.getString("runtimeState"))
        assertEquals(1,h.writes);assertEquals(1,h.reads)
        assertEquals(h.changed!!.raw,r.raw)
    }
    @Test fun reenableNotRunningWaitsForBootLifecycle() {
        val h = Host();h.state = false;h.read = { receipt(h.state, runtime="NotRunning") }
        assertEquals(UltraOutcome.PENDING_REBOOT,h.run(true).outcome);assertEquals(1,h.writes)
    }
    @Test fun alreadyDesiredStateStillReceivesTheRequestedNativeMutation() {
        val h = Host();h.state = false;assertEquals(UltraOutcome.PENDING_REBOOT,h.run().outcome)
        assertEquals(1,h.writes);assertEquals(1,h.reads)
        assertEquals(UltraOutcome.PENDING_REBOOT,h.run().outcome)
        assertEquals(2,h.writes);assertEquals(2,h.reads)
    }
    @Test fun disabledAfterBootCanBeCompleted() {
        val h = Host();h.read = { receipt(false, reboot=false, runtime="NotRunning") }
        val r = h.run();assertEquals(UltraOutcome.COMPLETED,r.outcome);assertFalse(r.needsReboot)
    }
    @Test fun readFailureDoesNotPreemptMutationAndLeavesConfirmationUnknown() {
        val h = Host();h.read = { NativeReceipt.bridgeFailure("get_module_control","MISSING","old SDK") }
        val result = h.run()
        assertEquals(UltraOutcome.NEEDS_RECONCILIATION,result.outcome)
        assertEquals(1,h.writes);assertEquals(1,h.reads)
        assertEquals(h.changed!!.raw,result.raw)
        assertEquals("old SDK",result.unknowns["moduleControl"])
    }
    @Test fun postReadExceptionPreservesMutationReceiptAndMarksConfirmationUnknown() {
        val h = Host();h.read = { throw IllegalStateException("post read failed") }
        val result = h.run()
        assertEquals(UltraOutcome.NEEDS_RECONCILIATION,result.outcome)
        assertEquals(h.changed!!.raw,result.raw);assertEquals(h.changed!!.sdkErrorCode,result.sdkErrorCode)
        assertTrue(result.unknowns.getValue("moduleControl").contains("post read failed"))
        assertEquals(1,h.writes);assertEquals(1,h.reads)
    }
    @Test fun cancelledPostReadPropagatesWithoutReplayingMutation() {
        val h = Host();val cancelled = java.util.concurrent.CancellationException("cancelled post read")
        h.read = { throw cancelled }
        assertSame(cancelled,assertThrows(java.util.concurrent.CancellationException::class.java) { h.run() })
        assertEquals(1,h.writes);assertEquals(1,h.reads)
    }
    @Test fun interruptedPostReadPropagatesAndRestoresThreadFlag() {
        val h = Host();val interrupted = InterruptedException("interrupted post read")
        h.read = { throw interrupted }
        try {
            assertSame(interrupted,assertThrows(InterruptedException::class.java) { h.run() })
            assertTrue(Thread.currentThread().isInterrupted)
            assertEquals(1,h.writes);assertEquals(1,h.reads)
        } finally {
            Thread.interrupted()
        }
    }
    @Test fun capabilityAbiAndRuntimeDoNotGateNativeMutationOrValidConfirmation() {
        for (post in listOf(receipt(false,supported=false),receipt(false,abiVersion=99),
            receipt(false,runtime="RemovedPendingReboot"))) {
            val h = Host();h.read = { post }
            val result = h.run()
            assertEquals(UltraOutcome.PENDING_REBOOT,result.outcome)
            assertEquals(1,h.writes);assertEquals(1,h.reads)
            assertEquals(h.changed!!.raw,result.raw)
        }
    }
    @Test fun aReturnCodeAloneDoesNotConfirmDesiredState() {
        val h = Host();h.change = { receipt(false) }
        assertEquals(UltraOutcome.NEEDS_RECONCILIATION,h.run().outcome);assertEquals(1,h.writes)
    }
    @Test fun concurrentUninstallIsReconciledWithoutReplay() {
        val h = Host();h.read = { if(h.writes==0) receipt(true) else NativeReceipt.bridgeFailure("get_module_control","NOT_FOUND","removed") }
        assertEquals(UltraOutcome.NEEDS_RECONCILIATION,h.run().outcome);assertEquals(1,h.writes)
    }
    @Test fun interruptedReceiptStaysUncertainEvenIfDesiredStateCommitted() {
        val h = Host();h.change = { h.state=false;NativeReceipt.bridgeFailure("set_module_enabled","MAPLESU_MODULE_CONTROL_IO","interrupted") }
        val result = h.run()
        assertEquals(UltraOutcome.NEEDS_RECONCILIATION,result.outcome);assertEquals(1,h.writes)
        assertEquals(0,h.reads);assertEquals(h.changed!!.raw,result.raw)
    }
    @Test fun failedNativeMutationPreservesReceiptAndSkipsStateReads() {
        val h = Host()
        val failed = NativeReceipt.parse("""{"backend":"maplesu_ultra","operation":"set_module_enabled",
            "ok":false,"sdkError":"ERR_MODULE_CONTROL","sdkErrorCode":-19999,
            "reason":"native mutation failed","data":{"nativeStatus":-11}}""")!!
        h.change = { failed };h.read = { error("failed mutation must not query state") }
        val result = h.run()
        assertEquals(UltraOutcome.FAILED,result.outcome)
        assertEquals(failed.raw,result.raw);assertEquals(failed.sdkError,result.sdkError)
        assertEquals(failed.sdkErrorCode,result.sdkErrorCode);assertEquals(failed.reason,result.reason)
        assertEquals(-11,result.data!!.getInt("nativeStatus"))
        assertEquals(1,h.writes);assertEquals(0,h.reads)
    }
    @Test fun modeChangeBeforeMutationStopsWrite() {
        val h = Host();var allowed=true
        val r = UltraModuleToggleTransaction(h,mutationAllowed={allowed},beforeMutation={allowed=false}).setEnabled(id,false)
        assertEquals(UltraOutcome.CONDITION_UNMET,r.outcome);assertEquals(0,h.writes);assertEquals(0,h.reads)
    }
    @Test fun inactiveModeDoesNotPrepareOrCallNative() {
        val h = Host()
        val result = UltraModuleToggleTransaction(h,mutationAllowed={false},
            beforeMutation={error("inactive mode must not prepare a mutation")}).setEnabled(id,false)
        assertEquals(UltraOutcome.CONDITION_UNMET,result.outcome)
        assertEquals(0,h.writes);assertEquals(0,h.reads)
    }
    @Test fun modeChangeAfterMutationRequiresReconciliation() {
        val h = Host();var allowed=true;h.change = { allowed=false;h.state=false;receipt(false) }
        assertEquals(UltraOutcome.NEEDS_RECONCILIATION,UltraModuleToggleTransaction(h,{allowed}).setEnabled(id,false).outcome)
        assertEquals(1,h.writes)
    }
    @Test fun malformedPostStateBooleansRequireReconciliationAfterMutation() {
        for (bad in listOf(receipt(false).raw.replace("\"enabled\":false","\"enabled\":\"false\""),
            receipt(false).raw.replace("\"needsReboot\":true","\"needsReboot\":\"true\""))) {
            val h = Host();h.read={ NativeReceipt.parse(bad)!! }
            val result = h.run()
            assertEquals(UltraOutcome.NEEDS_RECONCILIATION,result.outcome)
            assertEquals(1,h.writes);assertEquals(1,h.reads);assertEquals(h.changed!!.raw,result.raw)
        }
    }
    @Test fun invalidIdsDoNotCallNative() {
        val h = Host()
        for(bad in listOf("../bad", "", ".", "..", "a/b", "a\u0000b", "a".repeat(1024), "中".repeat(342), "😀".repeat(256)))
            assertEquals(UltraOutcome.CONDITION_UNMET,UltraModuleToggleTransaction(h).setEnabled(bad,false).outcome)
        assertEquals(0,h.reads);assertEquals(0,h.writes)
    }
    @Test fun wrongPostStateIdentityRequiresReconciliationWithoutReplay() {
        val h = Host();h.read={receipt(false,moduleId="a".repeat(32))}
        val result = h.run()
        assertEquals(UltraOutcome.NEEDS_RECONCILIATION,result.outcome)
        assertEquals(1,h.writes);assertEquals(1,h.reads);assertEquals(h.changed!!.raw,result.raw)
    }
    @Test fun descriptorIdsUseSingleComponentsAndUtf8ByteBounds() {
        for (valid in listOf("a", "p0_probe", "z".repeat(32), "a".repeat(33), "a".repeat(1023),
            "中".repeat(341), "😀".repeat(255), "module with space", "module:colon", "module\\backslash")) {
            val h = Host()
            assertEquals(valid, UltraOutcome.PENDING_REBOOT, UltraModuleToggleTransaction(h).setEnabled(valid, false).outcome)
            assertEquals(valid, 1, h.writes)
            assertEquals(valid, 1, h.reads)
        }
    }
    @Test fun journalIsPreparedBeforeTheOnlyMutation() {
        val h = Host();var prepared=false
        h.change={assertTrue(prepared);h.state=false;receipt(false)}
        val r=UltraModuleToggleTransaction(h,beforeMutation={
            assertEquals(UltraPhase.PREPARED,it.phase)
            assertNull(it.raw);assertNull(it.data);assertEquals(0,h.reads);prepared=true
        }).setEnabled(id,false)
        assertEquals(UltraOutcome.PENDING_REBOOT,r.outcome);assertEquals(1,h.writes)
    }
    @Test fun failedJournalPreventsNativeMutationAndAnyStateRead() {
        val h = Host()
        val result = UltraModuleToggleTransaction(h,beforeMutation={throw IllegalStateException("journal unavailable")})
            .setEnabled(id,false)
        assertEquals(UltraOutcome.FAILED,result.outcome)
        assertEquals("MAPLESU_OPERATION_LOG_WRITE_FAILED",result.sdkError)
        assertEquals("journal unavailable",result.unknowns["operationLog"])
        assertEquals(0,h.writes);assertEquals(0,h.reads)
    }

    @Test fun completedMutationPreservesItsDiagnosticAndUsesExistingReadback() {
        val h = Host()
        val completed = NativeReceipt.parse("""{"backend":"maplesu_ultra","operation":"set_module_enabled",
            "ok":false,"sdkError":"SDK_CREDENTIAL_SCOPE_CHANGED","sdkErrorCode":-1001,
            "operationCompleted":true,"reason":"scope restore failed"}""")!!
        h.change = { h.state = false; completed }
        val result = h.run()
        assertEquals(UltraOutcome.PENDING_REBOOT, result.outcome)
        assertEquals(completed.raw, result.raw)
        assertEquals(completed.sdkErrorCode, result.sdkErrorCode)
        assertEquals(1, h.writes)
        assertEquals(1, h.reads)
    }

    @Test fun completedMutationDoesNotOverrideFailedPostStateOrWrongOperation() {
        val h = Host()
        val completed = NativeReceipt.parse("""{"backend":"maplesu_ultra","operation":"set_module_enabled",
            "ok":false,"sdkError":"SDK_CREDENTIAL_SCOPE_CHANGED","sdkErrorCode":-1001,
            "operationCompleted":true}""")!!
        h.change = { completed }
        h.read = { if (h.writes == 0) receipt(true) else
            NativeReceipt.bridgeFailure("get_module_control", "READ_FAILED", "post-state") }
        val pending = h.run()
        assertEquals(UltraOutcome.NEEDS_RECONCILIATION, pending.outcome)
        assertEquals(completed.raw, pending.raw)
        assertTrue(pending.unknowns.containsKey("moduleControl"))
        val wrongOperation = Host()
        wrongOperation.change = { completed.copy(operation = "install_module") }
        val rejected = wrongOperation.run()
        assertEquals(UltraOutcome.FAILED, rejected.outcome)
        assertEquals(completed.raw,rejected.raw)
        assertEquals(1,wrongOperation.writes);assertEquals(0,wrongOperation.reads)
    }
}
