package com.maplesu.core.ui.screen.home

import com.maplesu.core.ui.navigation3.Route
import com.maplesu.core.ui.screen.settings.UltraComponentDiagnosticRequests
import dev.maplesu.manager.runtime.ultra.UltraSdkUpgradeRequirement
import dev.maplesu.manager.workmode.*
import dev.maplesu.manager.workmode.detect.ModeState
import org.junit.Assert.*
import org.junit.After
import org.junit.Before
import org.junit.Test

/** Executes the exact HomeActions construction and its dispatch-time requirement reads. */
class HomeSdkFeatureEntryTest {
    @Before @After fun reset() {
        UltraSdkUpgradeRequirement.hostRequirement.value = null
        UltraComponentDiagnosticRequests.opened = 0
    }

    private fun requireUpgrade(activation: ModeActivation = ModeRuntime.activation) {
        UltraSdkUpgradeRequirement.hostRequirement.value = UltraSdkUpgradeRequirement.Requirement("4.9.0", "5.3.0", activation)
    }

    @Test fun aConfirmedLegacySdkKeepsFilePatchingAndInstallationReachable() {
        requireUpgrade()
        val home = HomeSdkActionHost()
        home.actions.onInstallClick()
        assertEquals(listOf(Route.Install), home.navigator.backStack)
        assertEquals(0, home.upgradeRequests)
        assertEquals(0, home.viewModel.calls)
        assertEquals(0, home.ultraEnvironment.calls)
    }

    @Test fun legacyBusinessActionsAllLeadToTheHomeUpgrade() {
        requireUpgrade()
        val home = HomeSdkActionHost()
        home.actions.onManageModules()
        home.actions.onJailbreakClick()
        home.actions.onOpenEnvironmentSettings()
        assertEquals(3, home.upgradeRequests)
        assertTrue(home.navigator.backStack.isEmpty())
        assertFalse(home.showJailbreakSelection)
        assertEquals(0, UltraComponentDiagnosticRequests.opened)
    }

    @Test fun aNewRequirementAlsoRetiresAlreadyCapturedBusinessCallbacks() {
        val home = HomeSdkActionHost()
        val moduleClick = home.actions.onManageModules
        requireUpgrade()
        moduleClick()
        assertEquals(1, home.upgradeRequests)
        assertTrue(home.navigator.backStack.isEmpty())
    }

    @Test fun unknownEnvironmentWithoutLegacyEvidenceDoesNotBlockBusinessDispatch() {
        val home = HomeSdkActionHost()
        home.actions.onManageModules()
        home.actions.onJailbreakClick()
        assertEquals(listOf(Route.Module), home.navigator.backStack)
        assertTrue(home.showJailbreakSelection)
        assertEquals(0, home.upgradeRequests)
    }

    @Test fun anOldActivationCannotBlockTheCurrentHome() {
        requireUpgrade(ModeActivation.Active(WorkMode.LITE, "old-boot", ActivationSource.TEST_OVERRIDE,
            ModeState.MODE_A_ACTIVE, 1))
        val home = HomeSdkActionHost()
        home.actions.onManageModules()
        assertEquals(listOf(Route.Module), home.navigator.backStack)
        assertEquals(0, home.upgradeRequests)
    }

    @Test fun requiredUpgradeDoesNotDisableFreshEnvironmentObservation() {
        requireUpgrade()
        val home = HomeSdkActionHost()
        home.actions.onEnvironmentRetry()
        assertEquals(1, home.viewModel.calls)
        assertEquals(1, home.ultraEnvironment.calls)
        assertEquals(0, home.upgradeRequests)
    }
}
