package dev.maplesu.manager.runtime.ultra

import com.maplesu.core.ui.screen.settings.UltraEnvironmentPanel
import com.maplesu.core.ui.screen.settings.UltraEnvironmentRecoveryAction
import com.maplesu.core.ui.screen.settings.confirmRecovery
import com.maplesu.core.ui.screen.settings.openRecovery
import com.maplesu.core.ui.screen.settings.confirmPendingRecovery
import com.maplesu.core.ui.util.FlashOutcome
import com.maplesu.core.ui.util.FlashResult
import org.junit.Assert.*
import org.junit.Before
import org.junit.Test

/** Complete production dispatch/upgrade; only Android and SDK boundaries are fixtures. */
class UltraRestoreFullInstallTest {
    private val context get() = Fixture.context
    private val prefs get() = context.getSharedPreferences("ultra-env-upgrade", 0)
    private fun saved(key: String) = prefs.getString(key, null)
    private fun setOwner() {
        Fixture.owner = UltraRuntimeClient.ManagerOwnerIdentity(10123, 7, "fixture-host")
        Fixture.snapshotOwner = Fixture.owner
    }
    private fun oldMarkers() {
        prefs.edit().putString("fullInstallCarrierBoot", "historic-carrier")
            .putString("fullInstallEnvironmentBoot", "historic-unknown-sdk").commit()
    }
    private fun confirm(action: UltraEnvironmentRecoveryAction) =
        confirmRecovery(UltraEnvironmentPanel(context, action))
    private fun nextBoot() { Fixture.boot = "boot-2"; Fixture.kernelRequired = false; setOwner(); Fixture.calls.clear() }
    private fun assertHistory() {
        assertEquals("historic-unknown-sdk", saved("fullInstallEnvironmentBoot"))
    }
    private fun assertNoReplay() {
        assertFalse(Fixture.calls.contains("install")); assertFalse(Fixture.calls.contains("kernel-install"))
    }

    @Before fun reset() = Fixture.reset()

    @Test fun currentOwnerRestoresBundledCarrierBeforeTheSinglePostBootSdkInstall() {
        oldMarkers(); setOwner(); Fixture.kernelRequired = true
        confirm(UltraEnvironmentRecoveryAction.RESTORE)
        println("OWNER_RESTORE phase=${saved("lastPhase")} calls=${Fixture.calls}")
        assertEquals("kernel_verified", saved("lastPhase"))
        assertEquals(1, Fixture.calls.count { it == "carrier" })
        assertEquals(1, Fixture.calls.count { it == "kernel-install" })
        assertFalse(Fixture.calls.contains("install")); assertNotNull(Fixture.rebootTask)
        assertEquals("INSTALL", saved("fullInstallStage")); assertHistory()
        assertNull(UltraEnvironmentUpgrade.resumeFullInstall(context))
        nextBoot()
        assertEquals(UltraEnvironmentUpgrade.Result.SUBMITTED, UltraEnvironmentUpgrade.resumeFullInstall(context))
        assertEquals(1, Fixture.calls.count { it == "carrier" })
        assertEquals(1, Fixture.calls.count { it == "install" })
        assertFalse(Fixture.calls.contains("kernel-install"))
        assertNull(UltraEnvironmentUpgrade.resumeFullInstall(context))
        assertEquals(1, Fixture.calls.count { it == "install" })
    }

    @Test fun currentOwnerWithMatchingCarrierReadsOnePreflightAndInstallsOnlySdk() {
        oldMarkers(); setOwner(); Fixture.kernelRequired = false
        assertEquals(UltraEnvironmentUpgrade.Result.SUBMITTED, UltraEnvironmentUpgrade.installBundled(context))
        assertEquals(1, Fixture.calls.count { it == "carrier" })
        assertEquals(1, Fixture.calls.count { it == "kernel-observe" })
        assertEquals(1, Fixture.calls.count { it == "install" })
        assertFalse(Fixture.calls.contains("kernel-install")); assertNull(Fixture.rebootTask)
    }

    @Test fun explicitRepairRefreshesAMatchingButFaultedCarrierBeforeSdkContinuation() {
        oldMarkers(); setOwner(); Fixture.kernelRequired = false
        confirm(UltraEnvironmentRecoveryAction.REPAIR)
        assertEquals(1, Fixture.calls.count { it == "carrier" })
        assertEquals(1, Fixture.calls.count { it == "kernel-install" })
        assertFalse(Fixture.calls.contains("install")); assertNotNull(Fixture.rebootTask)
        assertEquals("INSTALL", saved("fullInstallStage")); assertHistory()
        assertNull(UltraEnvironmentUpgrade.resumeFullInstall(context))
        nextBoot()
        assertEquals(UltraEnvironmentUpgrade.Result.SUBMITTED, UltraEnvironmentUpgrade.resumeFullInstall(context))
        assertEquals(1, Fixture.calls.count { it == "install" })
        assertFalse(Fixture.calls.contains("kernel-install"))
        assertNull(UltraEnvironmentUpgrade.resumeFullInstall(context))
        assertEquals(1, Fixture.calls.count { it == "install" })
    }

    @Test fun explicitRepairWithUnknownCarrierWriteDoesNotReplayOrSubmitSdk() {
        oldMarkers(); setOwner(); Fixture.kernelRequired = false
        Fixture.onKernelInstall = { error("REPAIR_CARRIER_REPLY_LOST") }
        assertEquals(UltraEnvironmentUpgrade.Result.FAILED, UltraEnvironmentUpgrade.repairEnvironment(context))
        assertEquals(1, Fixture.calls.count { it == "kernel-install" })
        assertEquals("boot-1", saved("submittedBootId")); assertEquals("VERIFY", saved("fullInstallStage"))
        assertFalse(Fixture.calls.contains("install")); assertHistory()
        nextBoot(); Fixture.verify = false
        assertEquals(UltraEnvironmentUpgrade.Result.FAILED, UltraEnvironmentUpgrade.resumeFullInstall(context))
        assertTrue(Fixture.calls.contains("verify")); assertNoReplay()
    }

    @Test fun currentOwnerCarrierReplyLossRetainsUnknownAndOnlyVerifiesAfterBoot() {
        oldMarkers(); setOwner(); Fixture.kernelRequired = true
        Fixture.onKernelInstall = { error("OWNER_CARRIER_REPLY_LOST") }
        assertEquals(UltraEnvironmentUpgrade.Result.FAILED, UltraEnvironmentUpgrade.installBundled(context))
        assertEquals("boot-1", saved("submittedBootId")); assertEquals("VERIFY", saved("fullInstallStage")); assertHistory()
        assertFalse(Fixture.calls.contains("install"))
        nextBoot(); Fixture.verify = false
        assertEquals(UltraEnvironmentUpgrade.Result.FAILED, UltraEnvironmentUpgrade.resumeFullInstall(context))
        assertTrue(Fixture.calls.contains("verify")); assertNoReplay()
    }

    @Test fun currentOwnerCarrierPreflightStillRejectsAChangedBootBeforeWriting() {
        oldMarkers(); setOwner(); Fixture.kernelRequired = true
        Fixture.onCarrier = { Fixture.boot = "changed-before-carrier-submit" }
        assertEquals(UltraEnvironmentUpgrade.Result.REFUSED, UltraEnvironmentUpgrade.installBundled(context))
        assertEquals("KERNEL_PREFLIGHT_BOOT_CHANGED", UltraEnvironmentUpgrade.lastFailureReason)
        assertNoReplay(); assertHistory()
        assertEquals("historic-carrier", saved("fullInstallCarrierBoot")); assertNull(saved("fullInstallStage"))
    }

    @Test fun confirmationKeepsTheRestoreSelectionWhenBackgroundFactsChangeToRepair() {
        oldMarkers(); Fixture.kernelRequired = true
        val panel = UltraEnvironmentPanel(context, UltraEnvironmentRecoveryAction.RESTORE)
        openRecovery(panel)
        panel.recoveryAction = UltraEnvironmentRecoveryAction.REPAIR
        confirmPendingRecovery()
        assertEquals(1, Fixture.calls.count { it == "kernel-install" })
        assertEquals("boot-1", saved("fullInstallCarrierBoot")); assertHistory()
    }

    @Test fun confirmationStopsWhenThePanelBecomesBusy() {
        val panel = UltraEnvironmentPanel(context, UltraEnvironmentRecoveryAction.RESTORE)
        openRecovery(panel)
        panel.busy = true
        confirmPendingRecovery()
        assertTrue(Fixture.calls.isEmpty())
    }

    @Test fun diagnosticFactsDoNotBlockTheSelectedRecovery() {
        val panel = UltraEnvironmentPanel(context, UltraEnvironmentRecoveryAction.RESTORE)
        openRecovery(panel)
        panel.diagnosticsOnly = true
        confirmPendingRecovery()
        assertEquals(1, Fixture.calls.count { it == "install" })
        assertFalse(Fixture.calls.contains("kernel-install"))
    }

    @Test fun restoreWithOldUnknownAndWrittenCarrierResumesSdkInsteadOfFailedOldVerify() {
        oldMarkers(); Fixture.kernelRequired = true
        confirm(UltraEnvironmentRecoveryAction.RESTORE)
        assertEquals(1, Fixture.calls.count { it == "kernel-install" })
        assertEquals("kernel_verified", saved("lastPhase")); assertHistory()
        nextBoot(); Fixture.verify = false
        Fixture.outcome = UltraEnvironmentInstaller.Outcome(false, "TRANSPORT_REPLY_LOST", submissionUnknown = true)
        assertEquals(UltraEnvironmentUpgrade.Result.FAILED, UltraEnvironmentUpgrade.resumeFullInstall(context))
        println("RESTORE_REPLAY carrier=${saved("fullInstallCarrierBoot")} environment=${saved("fullInstallEnvironmentBoot")} phase=${saved("lastPhase")} boot=${Fixture.boot} calls=${Fixture.calls}")
        assertEquals(1, Fixture.calls.count { it == "install" })
        assertFalse("Historical VERIFY must not suppress this user's SDK install", Fixture.calls.contains("verify"))
        assertNull(UltraEnvironmentUpgrade.resumeFullInstall(context))
        assertEquals(1, Fixture.calls.count { it == "install" })
        Fixture.boot = "boot-3"; Fixture.calls.clear()
        assertEquals(UltraEnvironmentUpgrade.Result.FAILED, UltraEnvironmentUpgrade.resumeFullInstall(context))
        assertEquals(listOf("owner", "refresh", "verify"), Fixture.calls)
        assertEquals("boot-2", saved("fullInstallEnvironmentBoot")); assertNoReplay()
    }

    @Test fun repairUpdatesTheCarrierAndResumesTheSelectedFullInstall() {
        oldMarkers(); Fixture.kernelRequired = true
        confirm(UltraEnvironmentRecoveryAction.REPAIR)
        assertEquals(1, Fixture.calls.count { it == "kernel-install" })
        assertEquals("kernel_verified", saved("lastPhase"))
        assertEquals("boot-1", saved("fullInstallCarrierBoot")); assertHistory()
        assertEquals("INSTALL", saved("fullInstallStage"))
        assertNull(UltraEnvironmentUpgrade.resumeFullInstall(context))
        nextBoot()
        assertEquals(UltraEnvironmentUpgrade.Result.SUBMITTED, UltraEnvironmentUpgrade.resumeFullInstall(context))
        assertEquals(1, Fixture.calls.count { it == "install" })
        assertFalse(Fixture.calls.contains("kernel-install"))
        assertNull(saved("fullInstallCarrierBoot")); assertNull(saved("fullInstallEnvironmentBoot")); assertNull(saved("fullInstallStage"))
    }

    @Test fun historyWithoutANewSelectionOnlyVerifiesAndPreservesFailure() {
        oldMarkers(); setOwner(); Fixture.verify = false
        repeat(2) { assertEquals(UltraEnvironmentUpgrade.Result.FAILED, UltraEnvironmentUpgrade.resumeFullInstall(context)) }
        assertEquals(2, Fixture.calls.count { it == "verify" }); assertNoReplay(); assertHistory()
    }

    @Test fun newCarrierSelectionWaitsDuringItsOwnBoot() {
        oldMarkers(); Fixture.kernelRequired = true
        assertEquals(UltraEnvironmentUpgrade.Result.SUBMITTED, UltraEnvironmentUpgrade.installBundled(context))
        Fixture.calls.clear()
        assertNull(UltraEnvironmentUpgrade.resumeFullInstall(context)); assertTrue(Fixture.calls.isEmpty()); assertHistory()
    }

    @Test fun knownCarrierFailureRestoresPriorHistoryAndDoesNotAuthorizeSdkReplay() {
        oldMarkers(); Fixture.kernelRequired = true
        Fixture.kernelOutcome = FlashResult(37, "ORIGINAL_CARRIER_FAILURE", outcome = FlashOutcome.NOT_WRITTEN)
        assertEquals(UltraEnvironmentUpgrade.Result.FAILED, UltraEnvironmentUpgrade.installBundled(context))
        assertEquals("historic-carrier", saved("fullInstallCarrierBoot")); assertHistory()
        assertNull(saved("fullInstallStage")); assertNull(saved("submittedBootId"))
        nextBoot(); Fixture.verify = false
        assertEquals(UltraEnvironmentUpgrade.Result.FAILED, UltraEnvironmentUpgrade.resumeFullInstall(context)); assertNoReplay()
    }

    @Test fun unknownCarrierReplyOnlyVerifiesOnAnotherBoot() {
        oldMarkers(); Fixture.kernelRequired = true; Fixture.onKernelInstall = { error("CARRIER_REPLY_LOST") }
        assertEquals(UltraEnvironmentUpgrade.Result.FAILED, UltraEnvironmentUpgrade.installBundled(context))
        assertEquals("boot-1", saved("submittedBootId")); assertHistory()
        nextBoot(); Fixture.verify = false
        assertEquals(UltraEnvironmentUpgrade.Result.FAILED, UltraEnvironmentUpgrade.resumeFullInstall(context))
        assertTrue(Fixture.calls.contains("verify")); assertNoReplay()
    }

    @Test fun knownSdkFailureAfterCarrierDoesNotAutomaticallyRetryOrEraseOldUnknown() {
        oldMarkers(); Fixture.kernelRequired = true
        assertEquals(UltraEnvironmentUpgrade.Result.SUBMITTED, UltraEnvironmentUpgrade.installBundled(context))
        nextBoot(); Fixture.outcome = UltraEnvironmentInstaller.Outcome(false, "ORIGINAL_SDK_FAILURE")
        assertEquals(UltraEnvironmentUpgrade.Result.FAILED, UltraEnvironmentUpgrade.resumeFullInstall(context))
        assertEquals(1, Fixture.calls.count { it == "install" }); assertHistory()
        Fixture.calls.clear()
        repeat(2) { assertEquals(UltraEnvironmentUpgrade.Result.FAILED, UltraEnvironmentUpgrade.resumeFullInstall(context)) }
        assertTrue(Fixture.calls.isEmpty())
        Fixture.boot = "boot-3"
        assertEquals(UltraEnvironmentUpgrade.Result.FAILED, UltraEnvironmentUpgrade.resumeFullInstall(context)); assertNoReplay()
    }

    @Test fun anotherExplicitUserInstallCanFollowAKnownSdkFailure() {
        oldMarkers(); setOwner(); Fixture.outcome = UltraEnvironmentInstaller.Outcome(false, "ORIGINAL_SDK_FAILURE")
        assertEquals(UltraEnvironmentUpgrade.Result.FAILED, UltraEnvironmentUpgrade.installBundled(context))
        Fixture.outcome = UltraEnvironmentInstaller.Outcome(true, "OK", verified = true)
        assertEquals(UltraEnvironmentUpgrade.Result.SUBMITTED, UltraEnvironmentUpgrade.installBundled(context))
        assertEquals(2, Fixture.calls.count { it == "install" })
        assertNull(saved("fullInstallCarrierBoot")); assertNull(saved("fullInstallEnvironmentBoot")); assertNull(saved("fullInstallStage"))
    }

    @Test fun successfulPostBootVerificationConsumesAllCurrentIntent() {
        oldMarkers(); setOwner(); Fixture.outcome = UltraEnvironmentInstaller.Outcome(true, "OK", verified = false)
        assertEquals(UltraEnvironmentUpgrade.Result.FAILED, UltraEnvironmentUpgrade.installBundled(context))
        nextBoot()
        assertEquals(UltraEnvironmentUpgrade.Result.SUBMITTED, UltraEnvironmentUpgrade.resumeFullInstall(context))
        assertTrue(Fixture.calls.contains("modules")); assertTrue(Fixture.calls.contains("persist")); assertNoReplay()
        assertNull(saved("fullInstallCarrierBoot")); assertNull(saved("fullInstallEnvironmentBoot")); assertNull(saved("fullInstallStage"))
        Fixture.calls.clear(); assertNull(UltraEnvironmentUpgrade.resumeFullInstall(context)); assertTrue(Fixture.calls.isEmpty())
    }

    @Test fun successfulResumedSdkInstallConsumesAllCurrentIntent() {
        oldMarkers(); Fixture.kernelRequired = true
        assertEquals(UltraEnvironmentUpgrade.Result.SUBMITTED, UltraEnvironmentUpgrade.installBundled(context))
        nextBoot()
        assertEquals(UltraEnvironmentUpgrade.Result.SUBMITTED, UltraEnvironmentUpgrade.resumeFullInstall(context))
        assertEquals(1, Fixture.calls.count { it == "install" }); assertFalse(Fixture.calls.contains("verify"))
        assertNull(saved("fullInstallCarrierBoot")); assertNull(saved("fullInstallEnvironmentBoot")); assertNull(saved("fullInstallStage"))
    }

    @Test fun failedPostBootModuleReadPreservesUnknownWithoutReplay() {
        oldMarkers(); setOwner(); Fixture.outcome = UltraEnvironmentInstaller.Outcome(false, "REPLY_LOST", submissionUnknown = true)
        assertEquals(UltraEnvironmentUpgrade.Result.FAILED, UltraEnvironmentUpgrade.installBundled(context))
        nextBoot(); Fixture.moduleListOk = false
        assertEquals(UltraEnvironmentUpgrade.Result.FAILED, UltraEnvironmentUpgrade.resumeFullInstall(context))
        assertTrue(Fixture.calls.contains("verify")); assertTrue(Fixture.calls.contains("modules")); assertNoReplay()
        assertEquals("boot-1", saved("fullInstallEnvironmentBoot"))
    }
}
