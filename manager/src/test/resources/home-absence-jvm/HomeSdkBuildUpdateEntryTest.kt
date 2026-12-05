package com.maplesu.core.ui.screen.home

import androidx.compose.ui.res.stringResource
import com.maplesu.core.R
import com.maplesu.core.ui.component.dialog.HostConfirmDialogs
import com.maplesu.core.ui.screen.settings.UltraEnvironmentInstallPanel
import com.maplesu.core.ui.screen.settings.UltraEnvironmentUpdatePanel
import com.maplesu.core.ui.screen.settings.ultraEnvironmentLabel
import com.maplesu.core.ui.screen.settings.ultraUpdateConfirmMessage
import dev.maplesu.manager.runtime.ultra.UltraEnvFacts
import dev.maplesu.manager.runtime.ultra.UltraEnvUpgrade
import dev.maplesu.manager.runtime.ultra.UltraEnvUpgradePolicy
import dev.maplesu.manager.runtime.ultra.UltraSdkUpgradeRequirement
import dev.maplesu.manager.workmode.ModeActivation
import org.junit.Assert.*
import org.junit.Before
import org.junit.Test

/** Existing policy decisions enter the existing Home confirmation and SDK boundary. */
class HomeSdkBuildUpdateEntryTest {
    @Before fun reset() { HostConfirmDialogs.reset() }

    @Test fun sameVersionHelperDifferenceShowsBuildNoticeAndReachesExistingUpgradeAfterConfirmation() {
        val decision = UltraEnvUpgradePolicy.decide(UltraEnvFacts(
            running = true, installedVersion = "5.2.1", bundledVersion = "5.2.1", identityKnown = true,
            installedHelperSha256 = "a".repeat(64), bundledHelperSha256 = "b".repeat(64),
        ))
        val panel = UltraEnvironmentUpdatePanel(decision, checking = true)
        val notice = rememberHomeSdkNotice(panel, UltraEnvironmentInstallPanel(), true)!!
        assertTrue(notice.enabled)
        assertFalse(notice.requiresUpgrade)
        assertEquals(stringResource(R.string.ultra_env_build_update_available,
            ultraEnvironmentLabel("5.2.1")), notice.message)
        assertEquals(0, panel.upgrades)
        notice.onClick()
        assertEquals(1, HostConfirmDialogs.shown)
        assertEquals(0, panel.upgrades)
        assertEquals(stringResource(R.string.ultra_env_build_update_confirm,
            ultraEnvironmentLabel("5.2.1")), ultraUpdateConfirmMessage(decision))
        HostConfirmDialogs.confirmLatest()
        assertEquals(1, panel.upgrades)
    }

    @Test fun identicalHelperWithOnlyNewBuildLabelDoesNotInventAnUpgrade() {
        val decision = UltraEnvUpgradePolicy.decide(UltraEnvFacts(
            running = true, installedVersion = "5.2.1", bundledVersion = "5.2.1", identityKnown = true,
            installedHelperSha256 = "a".repeat(64), bundledHelperSha256 = "a".repeat(64),
            installedBuildId = "old-manager-label", bundledBuildId = "new-manager-label",
        ))
        val panel = UltraEnvironmentUpdatePanel(decision)
        assertNull(rememberHomeSdkNotice(panel, UltraEnvironmentInstallPanel(), true))
        assertEquals(0, HostConfirmDialogs.shown)
        assertEquals(0, panel.upgrades)
    }

    @Test fun newerSdkVersionDoesNotRequireAnIdentityProbeToReachUpgrade() {
        val decision = UltraEnvUpgradePolicy.decide(UltraEnvFacts(
            running = true, installedVersion = "5.2.0", bundledVersion = "5.2.1",
        ))
        val panel = UltraEnvironmentUpdatePanel(decision)
        val notice = rememberHomeSdkNotice(panel, UltraEnvironmentInstallPanel(), true)!!
        assertTrue(notice.enabled)
        assertFalse(notice.requiresUpgrade)
        assertEquals(stringResource(R.string.home_sdk_update_notice, "5.2.0", "5.2.1"), notice.message)
        notice.onClick()
        assertEquals(0, panel.upgrades)
        HostConfirmDialogs.confirmLatest()
        assertEquals(1, panel.upgrades)
    }

    @Test fun sameVersionWithoutExistingDifferenceEvidenceDoesNotInventAnUpgrade() {
        val decision = UltraEnvUpgradePolicy.decide(UltraEnvFacts(
            running = true, installedVersion = "5.2.1", bundledVersion = "5.2.1",
        ))
        val panel = UltraEnvironmentUpdatePanel(decision)
        assertNull(rememberHomeSdkNotice(panel, UltraEnvironmentInstallPanel(), true))
        assertEquals(0, HostConfirmDialogs.shown)
        assertEquals(0, panel.upgrades)
    }

    @Test fun buildNoticeKeepsOnlyTheExistingInFlightExclusion() {
        for (installBusy in listOf(false, true)) {
            val panel = UltraEnvironmentUpdatePanel(
                UltraEnvUpgrade.Available("5.2.1", "5.2.1"), busy = !installBusy,
            )
            val notice = rememberHomeSdkNotice(panel,
                UltraEnvironmentInstallPanel(busy = installBusy), true)!!
            assertFalse(notice.enabled)
            assertFalse(notice.requiresUpgrade)
            assertEquals(0, panel.upgrades)
        }
    }

}
