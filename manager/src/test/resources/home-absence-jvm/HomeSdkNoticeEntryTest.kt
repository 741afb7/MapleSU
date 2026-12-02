package com.maplesu.core.ui.screen.home

import com.maplesu.core.ui.component.dialog.HostConfirmDialogs
import com.maplesu.core.ui.screen.settings.UltraEnvironmentInstallPanel
import com.maplesu.core.ui.screen.settings.UltraEnvironmentUpdatePanel
import dev.maplesu.manager.runtime.ultra.UltraEnvUpgrade
import dev.maplesu.manager.runtime.ultra.UltraSdkUpgradeRequirement
import dev.maplesu.manager.workmode.ModeActivation
import org.junit.Assert.*
import org.junit.Before
import org.junit.Test

/** Complete production notice decision/click flow, with a confirmation and SDK write boundary. */
class HomeSdkNoticeEntryTest {
    private val required = UltraSdkUpgradeRequirement.Requirement("4.9.0", "5.3.0", ModeActivation.Unresolved)

    @Before fun reset() { HostConfirmDialogs.reset() }

    @Test fun legacyNoneDecisionShowsUpgradeAndReachesTheExistingInstallerAfterConfirmation() {
        val panel = UltraEnvironmentUpdatePanel(UltraEnvUpgrade.None)
        val notice = rememberHomeSdkNotice(panel, UltraEnvironmentInstallPanel(), false, required)
        assertNotNull(notice)
        assertTrue(notice!!.requiresUpgrade)
        assertTrue(notice.enabled)
        assertFalse(notice.rebootPending)
        assertTrue(notice.message.contains("4.9.0"))
        assertTrue(notice.message.contains("5.3.0"))
        assertEquals(0, panel.upgrades)
        notice.onClick()
        assertEquals(1, HostConfirmDialogs.shown)
        assertEquals(0, panel.upgrades)
        HostConfirmDialogs.confirmLatest()
        assertEquals(1, panel.upgrades)
    }

    @Test fun anUnverifiedHealthPanelDoesNotDisableConfirmedLegacyMigration() {
        val panel = UltraEnvironmentUpdatePanel(UltraEnvUpgrade.Unverified("OWNER_UNKNOWN"), checking = true)
        val notice = rememberHomeSdkNotice(panel, UltraEnvironmentInstallPanel(), true, required)!!
        assertTrue(notice.enabled)
        notice.onClick()
        HostConfirmDialogs.confirmLatest()
        assertEquals(1, panel.upgrades)
    }

    @Test fun realUpgradeWritesKeepTheirExistingInFlightExclusion() {
        for (installBusy in listOf(false, true)) {
            val panel = UltraEnvironmentUpdatePanel(UltraEnvUpgrade.None, busy = !installBusy)
            val notice = rememberHomeSdkNotice(panel, UltraEnvironmentInstallPanel(busy = installBusy), true, required)!!
            assertFalse(notice.enabled)
            assertTrue(notice.requiresUpgrade)
            assertEquals(0, panel.upgrades)
        }
    }

    @Test fun aSubmittedUpgradeKeepsRebootAvailableAndSubmitsNoSecondUpgrade() {
        val panel = UltraEnvironmentUpdatePanel(UltraEnvUpgrade.Rebooting("5.3.0"))
        val notice = rememberHomeSdkNotice(panel, UltraEnvironmentInstallPanel(), false, required)!!
        assertTrue(notice.requiresUpgrade)
        assertTrue(notice.rebootPending)
        assertFalse(notice.enabled)
        notice.onClick()
        assertEquals(0, HostConfirmDialogs.shown)
        assertEquals(0, panel.upgrades)
        assertTrue(HomeSdkNoticeHost.showMaterialReboot(notice, installed = false))
        assertTrue(HomeSdkNoticeHost.showMiuixReboot(notice, installed = false))
    }

    @Test fun ordinaryBusinessRebootIsDeferredWhileTheLegacyUpgradeIsRequired() {
        val panel = UltraEnvironmentUpdatePanel(UltraEnvUpgrade.None)
        val notice = rememberHomeSdkNotice(panel, UltraEnvironmentInstallPanel(), true, required)!!
        assertFalse(HomeSdkNoticeHost.showMaterialReboot(notice, installed = true))
        assertFalse(HomeSdkNoticeHost.showMiuixReboot(notice, installed = true))
        assertTrue(HomeSdkNoticeHost.showMaterialReboot(null, installed = true))
        assertTrue(HomeSdkNoticeHost.showMiuixReboot(null, installed = true))
    }

    @Test fun unknownWithoutAConfirmedLegacyVersionDoesNotCreateAnUpgradeRequirement() {
        val panel = UltraEnvironmentUpdatePanel(UltraEnvUpgrade.Unverified("UNKNOWN", "5.3.0"))
        assertNull(rememberHomeSdkNotice(panel, UltraEnvironmentInstallPanel(), true))
        assertEquals(0, panel.upgrades)
    }
}
