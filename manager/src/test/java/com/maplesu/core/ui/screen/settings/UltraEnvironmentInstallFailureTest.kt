package com.maplesu.core.ui.screen.settings

import com.maplesu.core.R
import dev.maplesu.manager.runtime.ultra.UltraEnvironmentInstallReadiness
import dev.maplesu.manager.runtime.ultra.UltraEnvironmentProbe
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class UltraEnvironmentInstallFailureTest {
    @Test fun upgradeRequiresAProtectedInstalledCarrierAndAnActualUpdate() {
        for (mode in listOf(null, dev.maplesu.manager.workmode.WorkMode.LITE)) {
            assertFalse(installedUltraUpgradeVisible(mode, false, true, false, false))
            assertFalse(installedUltraUpgradeVisible(mode, true, false, false, false))
            assertTrue(installedUltraUpgradeVisible(mode, true, true, false, false))
            assertFalse(installedUltraUpgradeVisible(mode, true, true, true, false))
            assertFalse(installedUltraUpgradeVisible(mode, true, true, false, true))
        }
        assertFalse(installedUltraUpgradeVisible(dev.maplesu.manager.workmode.WorkMode.KSU,
            true, true, false, false))
    }

    @Test fun explicitInstallationEntryDoesNotDependOnHistoricalEnvironmentFacts() {
        for (state in UltraEnvironmentProbe.State.entries) {
            assertTrue(environmentInstallVisible(true, state, false))
            assertTrue(environmentInstallVisible(true, state, true))
            assertFalse(environmentInstallVisible(false, state, true))
        }
    }

    @Test fun uncheckedSummaryOffersAnSdkRequestWithoutClaimingAReadyChannel() {
        assertEquals(R.string.ultra_sdk_install_summary, environmentReadinessSummaryResId(UltraEnvironmentInstallReadiness.NotChecked))
        assertEquals(R.string.ultra_sdk_install_summary, environmentReadinessSummaryResId(UltraEnvironmentInstallReadiness.Ready))
        assertEquals(R.string.ui_d_env_install_kernel_channel, environmentReadinessSummaryResId(UltraEnvironmentInstallReadiness.NeedsImage))
        assertEquals(R.string.ui_d_env_install_failed, environmentReadinessSummaryResId(UltraEnvironmentInstallReadiness.Unavailable))
    }

    @Test
    fun `missing kernel channel has a specific recovery message`() {
        assertEquals(
            R.string.ui_d_env_install_kernel_channel,
            environmentInstallFailureResId("ERR_MODULE_NO_BOOT"),
        )
    }

    @Test
    fun `retired credential errors retain the generic failure message`() {
        assertEquals(
            R.string.ui_d_env_install_failed,
            environmentInstallFailureResId("ERR_MODULE_ROOT_KEY"),
        )
    }

    @Test
    fun `unknown failures keep the generic message`() {
        assertEquals(
            R.string.ui_d_env_install_failed,
            environmentInstallFailureResId("ERR_MODULE_OTHER"),
        )
    }

    private fun source() = listOf(
        java.io.File("src/main/java/com/maplesu/core/ui/screen/settings/UltraEnvironmentSettings.kt"),
        java.io.File("manager/src/main/java/com/maplesu/core/ui/screen/settings/UltraEnvironmentSettings.kt"),
    ).first { it.isFile }.readText().replace("\r\n", "\n")

    @Test fun diagnosticsPreserveTheOriginalRootAndSdkResultsAndMarkHistorySeparately() {
        val root = "operation=root; sdkCode=-19914; childExit=256\r\nERR_READ_CHILD_ERRCODE"
        val component = "operation=get_maplesu_environment_state; ready=false"
        val history = "SDK:POLICY_BACKEND_PREPARATION_FAILED:MODULE_TOOLS_TRANSPORT"
        assertEquals("$root\n$component\nlastFailure=$history",
            environmentDiagnosticDetail(root, component, history))
        assertEquals(root, environmentDiagnosticDetail(root, root))
        assertEquals("lastFailure=$history", environmentDiagnosticDetail(null, " ", history))
        assertNull(environmentDiagnosticDetail(null, "\n", " "))
    }

    @Test fun historicalFailureNeverBecomesTheCurrentInstallationResult() {
        val panel = source().substringAfter("class UltraEnvironmentInstallPanel")
        val refresh = panel.substringAfter("fun refresh(").substringBefore("fun install()")
        assertFalse(refresh.contains("UltraEnvironmentUpgrade.persistedFailure(context)"))
        assertFalse(refresh.contains("UltraEnvironmentUpgrade.lastFailureReason"))
        val install = panel.substringAfter("fun install()").substringBefore("internal fun environmentInstallVisible")
        assertTrue(install.contains("result to UltraEnvironmentUpgrade.lastFailureReason"))
        assertTrue(install.contains("detail = failureReason.takeUnless"))
        assertTrue(install.contains("OperationErrors.report(\"SDK安装\", UltraSdkLogging.redact("))
        assertFalse(install.contains("message = summary"))
        assertTrue(install.substringAfter("finally {").contains("refresh(homeMode, homeConfirmedAbsent)"))
    }

    @Test fun environmentRowsKeepErrorsInTheSharedDialog() {
        val code = source()
        for (name in listOf("UltraEnvironmentSectionMiuix", "UltraEnvironmentRowMaterial")) {
            val row = code.substringAfter("fun $name(").substringBefore("\n@Composable")
            val header = row.substringBefore("if (panel.canShowRepair)")
            assertTrue(header.contains("if (panel.showVersion)"))
            assertTrue(header.contains("StatusTag(stringResource(envStateLabelRes(panel))"))
            assertTrue(header.contains("IconButton(onClick = panel::refresh, enabled = !panel.busy)"))
            assertTrue(header.contains("if (panel.busy) ThemeProgress()"))
            assertTrue(header.indexOf("StatusTag(") > header.indexOf("if (panel.showVersion)"))
            assertFalse(row.contains("panel.detail"))
            assertTrue(row.contains("rememberFaultRepairAction(panel)"))
        }
        val install = code.substringAfter("class UltraEnvironmentInstallPanel").substringBefore("internal fun environmentInstallVisible")
        assertTrue(install.contains("OperationErrors.report("))
        assertFalse(install.contains("Toast.makeText"))
    }

    @Test fun anUnknownOwnerlessSettingsTargetCanReadOnlyItsSavedInstallFailure() {
        val policy = dev.maplesu.manager.workmode.ui.SettingsModePolicy.forMode(null)
        val snapshot = UltraEnvironmentProbe.Snapshot(UltraEnvironmentProbe.State.Unknown, managerOwnerIdentity = null)
        assertFalse(policy.shows(dev.maplesu.manager.workmode.ui.SettingsSection.ULTRA_ULTRA_ENV))
        assertFalse(policy.mayRead(dev.maplesu.manager.workmode.ui.SettingsDataSource.ULTRA_ENVIRONMENT))
        assertNull(snapshot.managerOwnerIdentity)
        val original = "INSTALL_FIXTURE_ERR:original detail\r\nchildExit=256"
        var reads = 0
        val detail = savedUltraInstallFailureDiagnostic(enabled = true, mode = policy.mode,
            hidden = false, pending = false) { reads++; original }
        assertEquals(1, reads)
        assertEquals("lastFailure=$original", detail)
        assertNull(policy.mode)
        assertFalse(snapshot.rootAvailable)
    }

    @Test fun disabledResolvedHiddenAndPendingDiagnosticTargetsDoNotEvenReadSavedFailure() {
        fun assertClosed(enabled: Boolean = true, mode: dev.maplesu.manager.workmode.WorkMode? = null,
            hidden: Boolean = false, pending: Boolean = false) {
            var reads = 0
            assertNull(savedUltraInstallFailureDiagnostic(enabled, mode, hidden, pending) {
                reads++
                "INSTALL_FIXTURE_ERR:original detail"
            })
            assertEquals(0, reads)
        }
        // The caller disables this path for appearance pages and either existing environment panel.
        assertClosed(enabled = false)
        assertClosed(mode = dev.maplesu.manager.workmode.WorkMode.KSU)
        assertClosed(mode = dev.maplesu.manager.workmode.WorkMode.LITE)
        assertClosed(hidden = true)
        assertClosed(pending = true)
        assertNull(savedUltraInstallFailureDiagnostic(true, null, false, false) { null })
        assertNull(savedUltraInstallFailureDiagnostic(true, null, false, false) { " \n" })
    }

    @Test fun neitherSettingsSkinProjectsSavedFailuresIntoCurrentStatus() {
        for (skin in listOf("Material", "Miuix")) {
            val path = "com/maplesu/core/ui/screen/settings/Settings$skin.kt"
            val code = listOf(java.io.File("src/main/java/$path"), java.io.File("manager/src/main/java/$path"))
                .first { it.isFile }.readText().replace("\r\n", "\n")
            assertFalse(code.contains("rememberSavedUltraInstallFailureDiagnostic("))
            assertFalse(code.contains("SavedUltraInstallFailureDiagnostic$skin(detail)"))
            assertFalse(code.contains("HomeUltraComponentDiagnostic$skin(detail)"))
            assertFalse(code.contains("policy.error"))
            assertTrue(code.contains("modePolicy.mode != WorkMode.KSU && !uiState.hiddenMasked"))
        }
    }

}
