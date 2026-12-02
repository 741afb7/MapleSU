package dev.maplesu.manager.runtime.ultra

import android.content.Context
import dev.maplesu.manager.runtime.HookRootExecutor
import dev.maplesu.manager.workmode.*
import dev.maplesu.manager.workmode.superuser.LiteImplantQuiesceGate
import dev.maplesu.manager.workmode.ui.WorkModeSwitchSession
import java.util.concurrent.CancellationException
import org.junit.Assert.*
import org.junit.Before
import org.junit.Test

class DirectSdkEntryRegression {
    private val context: Context get() = Fixture.context

    private fun boot(value: String = "boot-1") {
        Fixture.boot = value
        UltraEnvironmentAutoSetup::class.java.getDeclaredField("processBootId").apply {
            isAccessible = true
            set(null, value)
        }
    }

    @Before fun reset() {
        Fixture.reset()
        Fixture.probeFailure = null
        context.getSharedPreferences("maplesu-ultra", 0).values.clear()
        ModeRuntime.latestDetection = null
        boot()
    }

    private fun installs() = Fixture.calls.count { it == "install" }
    private fun auto() = UltraEnvironmentAutoSetup.ensureForBoot(context, "boot-1") { true }

    @Test fun automaticFaultEntersSdkWithoutCachedOwnerOrRootProof() {
        Fixture.probeState = UltraEnvironmentProbe.State.Fault
        Fixture.state = "Fault"
        assertTrue(auto().installed)
        assertEquals(1, installs())
    }

    @Test fun automaticUnknownEntersSdkWithoutCachedOwnerOrRootProof() {
        Fixture.probeState = UltraEnvironmentProbe.State.Unknown
        Fixture.state = "Unknown"
        assertTrue(auto().installed)
        assertEquals(1, installs())
    }

    @Test fun automaticNoKeyEntersSdkAndPreservesTheActualSdkFailure() {
        Fixture.probeState = UltraEnvironmentProbe.State.NoKey
        Fixture.state = "NoKey"
        Fixture.outcome = UltraEnvironmentInstaller.Outcome(false, "REAL_COMMIT_EACCES", sdkErrorCode = -19933)
        val result = auto()
        assertTrue(result.attempted)
        assertFalse(result.installed)
        assertEquals("SDK_ERROR_REAL_COMMIT_EACCES", result.reason)
        assertEquals(1, installs())
    }

    @Test fun failedObservationDoesNotPreventAutomaticSdkEntry() {
        Fixture.probeFailure = IllegalStateException("OBSERVATION_FAILED")
        Fixture.onCall = { operation, _ -> if (operation == "state") throw Fixture.probeFailure!! }
        assertTrue(auto().installed)
        assertEquals(1, installs())
    }

    @Test fun retiredForeignSuObservationDoesNotPreventAutomaticSdkEntry() {
        ModeRuntime.latestDetection = Detection(ModeState.FOREIGN_SU, listOf(Trace("S1", true)))
        Fixture.probeState = UltraEnvironmentProbe.State.NotInstalled
        Fixture.state = "NotInstalled"
        assertTrue(auto().installed)
        assertEquals(1, installs())
    }

    @Test fun automaticRunningReusesTheExistingInstallation() {
        assertEquals("ALREADY_RUNNING", auto().reason)
        assertEquals(listOf("state"), Fixture.calls)
        assertEquals(0, installs())
    }

    @Test fun legacyRunningWithMissingCurrentSdkStillSubmitsTheActualInstall() {
        Fixture.verifiedRecord()
        Fixture.probeState = UltraEnvironmentProbe.State.Running
        Fixture.stateOk = false
        Fixture.outcome = UltraEnvironmentInstaller.Outcome(false, "ERR_MODULE_NO_BOOT", sdkErrorCode = -19998)
        val result = auto()
        assertTrue(result.attempted)
        assertFalse(result.installed)
        assertEquals("SDK_ERROR_ERR_MODULE_NO_BOOT", result.reason)
        assertEquals(1, installs())
        assertFalse(Fixture.calls.contains("refresh"))
        assertTrue(Fixture.clients.all { it.second.legacyCredentialFingerprint == null })
    }

    @Test fun retiredRunningSnapshotCannotSuppressCurrentUnknownSdkInstallation() {
        Fixture.probeState = UltraEnvironmentProbe.State.Running
        Fixture.state = "Unknown"
        assertTrue(auto().attempted)
        assertEquals(1, installs())
        assertEquals("state", Fixture.calls.first())
        assertTrue(Fixture.calls.indexOf("install") < Fixture.calls.indexOf("refresh"))
    }

    @Test fun runningSdkReplyNeedsNoRepeatedRootOrOwnerProof() {
        Fixture.probeState = UltraEnvironmentProbe.State.Unknown
        assertEquals("ALREADY_RUNNING", auto().reason)
        assertEquals(listOf("state"), Fixture.calls)
        assertEquals(0, installs())
    }

    @Test fun explicitRepairRunningStillCallsSdkWithoutHealthAdmission() {
        assertEquals(UltraEnvironmentUpgrade.Result.SUBMITTED, UltraEnvironmentUpgrade.repairEnvironment(context))
        assertEquals(1, installs())
        assertFalse(Fixture.calls.takeWhile { it != "install" }
            .any { it in setOf("owner", "refresh", "state", "helper", "sdk-version") })
        assertFalse(Fixture.calls.contains("owner"))
        assertFalse(Fixture.calls.contains("state"))
    }

    @Test fun explicitUpgradeDoesNotRequireCachedOwnerOrHealthObservation() {
        Fixture.stateOk = false
        Fixture.probeFailure = IllegalStateException("NO_HEALTH_REPLY")
        assertEquals(UltraEnvironmentUpgrade.Result.SUBMITTED, UltraEnvironmentUpgrade.upgrade(context))
        assertEquals(1, installs())
        assertFalse(Fixture.calls.contains("owner"))
        assertFalse(Fixture.calls.contains("refresh"))
    }

    @Test fun explicitSdkFailureRetainsItsCodeAndDoesNotBecomeAComponentRefusal() {
        Fixture.outcome = UltraEnvironmentInstaller.Outcome(false, "REAL_COMMIT_EACCES", sdkErrorCode = -19933)
        assertEquals(UltraEnvironmentUpgrade.Result.FAILED, UltraEnvironmentUpgrade.repairEnvironment(context))
        assertEquals(1, installs())
        assertTrue(UltraEnvironmentUpgrade.lastFailureReason!!.contains("REAL_COMMIT_EACCES"))
        assertTrue(UltraEnvironmentUpgrade.lastFailureReason!!.contains("-19933"))
    }

    @Test fun hookAvailabilityDoesNotRefuseExplicitSdkInstallation() {
        HookRootExecutor.active = true
        assertEquals(UltraEnvironmentUpgrade.Result.SUBMITTED, UltraEnvironmentUpgrade.repairEnvironment(context))
        assertEquals(1, installs())
    }

    @Test fun unresolvedModeWithCurrentCarrierStillEntersSdk() {
        ModeRuntime.activation = ModeActivation.Unresolved
        assertEquals(UltraEnvironmentUpgrade.Result.SUBMITTED, UltraEnvironmentUpgrade.installBundled(context))
        assertEquals(1, installs())
        assertFalse(Fixture.calls.contains("kernel-install"))
    }

    @Test fun installContinuationDoesNotRequireOwnerObservationOrForceKernelRewrite() {
        context.getSharedPreferences("ultra-env-upgrade", 0).edit()
            .putString("fullInstallCarrierBoot", "boot-before")
            .putString("fullInstallStage", "INSTALL").commit()
        assertEquals(UltraEnvironmentUpgrade.Result.SUBMITTED, UltraEnvironmentUpgrade.resumeFullInstall(context))
        assertEquals(1, installs())
        assertFalse(Fixture.calls.contains("owner"))
        assertFalse(Fixture.calls.contains("kernel-install"))
    }

    @Test fun repairCarrierUpdateBindsItsSdkContinuationAcrossReboot() {
        Fixture.kernelRequired = true
        assertEquals(UltraEnvironmentUpgrade.Result.SUBMITTED, UltraEnvironmentUpgrade.repairEnvironment(context))
        val prefs = context.getSharedPreferences("ultra-env-upgrade", 0)
        assertEquals("boot-1", prefs.all["fullInstallCarrierBoot"])
        assertEquals("INSTALL", prefs.all["fullInstallStage"])
        assertEquals(0, installs())
        boot("boot-2")
        Fixture.kernelRequired = false
        Fixture.calls.clear()
        assertEquals(UltraEnvironmentUpgrade.Result.SUBMITTED, UltraEnvironmentUpgrade.resumeFullInstall(context))
        assertEquals(1, installs())
        assertFalse(Fixture.calls.contains("verify"))
    }

    @Test fun legacyVerifiedKernelRepairSupersedesTheHistoricalVerifyStage() {
        for (phase in listOf("kernel_verified", "kernel_awaiting_reboot")) {
            reset()
            val prefs = context.getSharedPreferences("ultra-env-upgrade", 0)
            prefs.edit().putString("fullInstallCarrierBoot", "historical-carrier")
                .putString("fullInstallEnvironmentBoot", "historical-environment")
                .putString("lastPhase", phase).putString("lastBoot", "boot-1").commit()
            boot("boot-2")
            assertEquals(phase, UltraEnvironmentUpgrade.Result.SUBMITTED, UltraEnvironmentUpgrade.resumeFullInstall(context))
            assertEquals(phase, 1, installs())
            assertFalse(phase, Fixture.calls.contains("verify"))
        }
    }

    @Test fun legacyUnknownSdkAndUnverifiedKernelSubmissionsAreOnlyReconciled() {
        for (phase in listOf("install", "kernel")) {
            reset()
            val prefs = context.getSharedPreferences("ultra-env-upgrade", 0)
            prefs.edit().putString("fullInstallCarrierBoot", "historical-carrier")
                .putString("fullInstallEnvironmentBoot", "historical-environment")
                .putString("lastPhase", phase).putString("lastBoot", "boot-1")
                .putString("lastFailure", "SDK:REPLY_LOST").commit()
            boot("boot-2")
            assertEquals(phase, UltraEnvironmentUpgrade.Result.FAILED, UltraEnvironmentUpgrade.resumeFullInstall(context))
            assertEquals(phase, 0, installs())
            assertEquals("historical-environment", prefs.all["fullInstallEnvironmentBoot"])
        }
    }

    @Test fun explicitUnknownSubmissionIsNeverReplayed() {
        Fixture.outcome = UltraEnvironmentInstaller.Outcome(false, "REPLY_LOST", submissionUnknown = true)
        assertEquals(UltraEnvironmentUpgrade.Result.FAILED, UltraEnvironmentUpgrade.repairEnvironment(context))
        assertEquals(UltraEnvironmentUpgrade.Result.REFUSED, UltraEnvironmentUpgrade.repairEnvironment(context))
        assertEquals(1, installs())
    }

    @Test fun automaticUnknownSubmissionIsNeverReplayed() {
        Fixture.probeState = UltraEnvironmentProbe.State.Unknown
        Fixture.state = "Unknown"
        Fixture.outcome = UltraEnvironmentInstaller.Outcome(false, "REPLY_LOST", submissionUnknown = true)
        assertEquals("INSTALL_RECONCILIATION_REQUIRED", auto().reason)
        assertEquals("INSTALL_RECONCILIATION_REQUIRED", auto().reason)
        assertEquals(1, installs())
    }

    @Test fun successfulReplyWithoutVerificationRemainsFailed() {
        Fixture.outcome = UltraEnvironmentInstaller.Outcome(true, "OK", verified = false)
        assertEquals(UltraEnvironmentUpgrade.Result.FAILED, UltraEnvironmentUpgrade.repairEnvironment(context))
        assertEquals(1, installs())
    }

    @Test fun lifecycleStopsBeforeSdkEntry() {
        for (boundary in listOf("ksu", "removal", "quiesce", "switch")) {
            reset()
            when (boundary) {
                "ksu" -> ModeRuntime.activation = ModeActivation.Active(WorkMode.KSU)
                "removal" -> context.getSharedPreferences("maplesu-ultra", 0).edit().putString("environmentRemoval", "removed").commit()
                "quiesce" -> LiteImplantQuiesceGate.blocked = true
                "switch" -> WorkModeSwitchSession.executing = true
            }
            assertEquals(boundary, UltraEnvironmentUpgrade.Result.REFUSED, UltraEnvironmentUpgrade.repairEnvironment(context))
            assertFalse(boundary, auto().attempted)
            assertEquals(boundary, 0, installs())
        }
    }

    @Test fun automaticCallerCancellationRemainsTheSameObjectAndDoesNotInstall() {
        val cancelled = CancellationException("CALLER_CANCELLED")
        Fixture.probeFailure = cancelled
        Fixture.onCall = { operation, _ -> if (operation == "state") throw cancelled }
        try { auto(); fail("cancellation must propagate") }
        catch (caught: CancellationException) { assertSame(cancelled, caught) }
        assertEquals(0, installs())
    }

    @Test fun preparationCancellationClearsKnownUnsubmittedMarkerAndKeepsOriginalCancellation() {
        val cancelled = CancellationException("PREPARATION_CANCELLED")
        Fixture.onInstall = { throw UltraInstallPreparationCancelled(cancelled) }
        try { UltraEnvironmentUpgrade.repairEnvironment(context); fail("cancellation must propagate") }
        catch (caught: CancellationException) { assertSame(cancelled, caught) }
        assertNull(context.getSharedPreferences("ultra-env-upgrade", 0).all["submittedBootId"])
        assertEquals(1, installs())
    }
}
