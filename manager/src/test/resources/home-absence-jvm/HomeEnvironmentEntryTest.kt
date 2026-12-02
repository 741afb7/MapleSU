package com.maplesu.core.ui.screen.home

import com.maplesu.core.KernelVersion
import com.maplesu.core.ui.util.module.LatestVersionInfo
import dev.maplesu.manager.runtime.ultra.HomePresenceSessionHarness
import dev.maplesu.manager.workmode.ModeActivation
import dev.maplesu.manager.workmode.ModeRuntime
import dev.maplesu.manager.workmode.WorkMode
import dev.maplesu.manager.workmode.detect.*
import kotlinx.coroutines.runBlocking
import org.junit.Assert.*
import org.junit.Test

/** The host harness compiles the production final publication and both themes' click callbacks. */
class HomeEnvironmentEntryTest {
    private fun state() = HomeUiState(
        kernelVersion = KernelVersion(6, 1, 141), ksuVersion = null,
        managerUAPIVersion = 1, kernelUAPIVersion = null, lkmMode = null,
        isLkmBundled = false, isManager = false, isManagerPrBuild = false,
        isKernelPrBuild = false, requiresNewKernel = false, requiresNewManager = false,
        isRootAvailable = false, isSafeMode = false, isLateLoadMode = false,
        checkUpdateEnabled = false, latestVersionInfo = LatestVersionInfo(),
        currentManagerVersionCode = 1,
        systemInfo = SystemInfo("6.1.141", "fixture", "fixture", "fixture", "Unknown", 0),
    )

    private fun outcome(verdict: EnvironmentVerdict = EnvironmentVerdict.UNKNOWN) = EnvironmentCheckOutcome(
        verdict, null, null, EnvironmentCheckTrigger.NO_STATE,
        "PROBE_FAILED:operation=environment;sdkError=ERR_MODULE_NO_BOOT;sdkErrorCode=-19998",
        "boot-current", 1,
    )

    private fun assertInstallEntry(current: HomeUiState) {
        for (theme in listOf(HomeEnvironmentEntryHarness::clickMaterial, HomeEnvironmentEntryHarness::clickMiuix)) {
            var opened = 0
            theme(current, HomeActions(onInstallClick = { opened++ }, onOpenUrl = {}))
            assertEquals("The status card must open Install on the first tap", 1, opened)
        }
    }

    @Test fun unknownCheckingStillOpensInstallWithoutAnotherProbe() {
        val checking = state().copy(environmentChecking = true, litePending = true)
        assertTrue(checking.showEnvironmentUnknown)
        assertInstallEntry(checking)
    }

    @Test fun threeSilentRetriesFinishWithInstallPresentationAndAnUnchangedUnknownReceipt() = runBlocking {
        var reads = 0
        val unknown = outcome()
        val receipt = HomePresenceSessionHarness { reads++; unknown }.readWithinDeadline(2_000)
        val completed = HomeEnvironmentEntryHarness(state().copy(environmentChecking = true, litePending = true))
            .finish(receipt)
        assertEquals(4, reads)
        assertSame(unknown, receipt)
        assertEquals(EnvironmentVerdict.UNKNOWN, receipt?.verdict)
        assertEquals(unknown.detail, receipt?.detail)
        assertTrue(completed.environmentUnknown)
        assertFalse(completed.environmentConfirmedAbsent)
        assertFalse(completed.environmentChecking)
        assertFalse(completed.litePending)
        assertFalse(completed.manualEnvironmentChecking)
        assertFalse(completed.showEnvironmentUnknown)
        assertFalse(completed.showInstalledStatus)
        assertInstallEntry(completed)
    }

    @Test fun deadlineCompletionReleasesAllCheckingFieldsAndKeepsInstallAvailable() = runBlocking {
        val completed = HomeEnvironmentEntryHarness(state().copy(
            environmentChecking = true, litePending = true, manualEnvironmentChecking = true,
        )).finish(null, deadlineExceeded = true)
        assertFalse(completed.environmentChecking)
        assertFalse(completed.litePending)
        assertFalse(completed.manualEnvironmentChecking)
        assertFalse(completed.showEnvironmentUnknown)
        assertFalse(completed.environmentConfirmedAbsent)
        assertInstallEntry(completed)
    }

    @Test fun explicitAbsenceImmediatelyUsesTheExistingUninstalledProjection() = runBlocking {
        var reads = 0
        val absent = outcome(EnvironmentVerdict.NOT_INSTALLED)
        val receipt = HomePresenceSessionHarness { reads++; absent }.readWithinDeadline(2_000)
        val completed = HomeEnvironmentEntryHarness(state().copy(environmentChecking = true)).finish(receipt)
        assertEquals(1, reads)
        assertTrue(completed.environmentConfirmedAbsent)
        assertFalse(completed.showEnvironmentUnknown)
        assertFalse(completed.showInstalledStatus)
        assertInstallEntry(completed)
    }

    @Test fun confirmedKernelIdentitySurvivesHealthFailureWithoutClaimingRoot() = runBlocking {
        for ((verdict, mode) in listOf(EnvironmentVerdict.ULTRA to WorkMode.LITE,
            EnvironmentVerdict.KSU_NORMAL to WorkMode.KSU)) {
            val completed = HomeEnvironmentEntryHarness(state().copy(environmentChecking = true))
                .finish(outcome(verdict))
            assertTrue(completed.showInstalledStatus)
            assertEquals(mode, completed.environmentMode)
            assertFalse(completed.environmentConfirmedAbsent)
            assertFalse(completed.showEnvironmentUnknown)
            assertFalse(completed.isRootAvailable)
            assertFalse(completed.sdkRootAvailable)
        }
    }

    @Test fun unknownKernelVersionStillHasTheSameInstallEntry() {
        assertInstallEntry(state().copy(kernelVersion = KernelVersion(-1, -1, -1), environmentChecking = true))
        assertInstallEntry(state().copy(kernelVersion = KernelVersion(-1, -1, -1)))
    }

    @Test fun anUnconfirmedLateLoadFlagDoesNotSuppressFileRepair() {
        assertInstallEntry(state().copy(isLateLoadMode = true, environmentChecking = true))
    }

    @Test fun anUnconfirmedSafeModeFlagDoesNotReplaceFileRepairWithModuleManagement() {
        assertInstallEntry(state().copy(isSafeMode = true, environmentChecking = true))
    }
}
