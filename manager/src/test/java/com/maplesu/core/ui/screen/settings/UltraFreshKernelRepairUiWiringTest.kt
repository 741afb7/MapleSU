package com.maplesu.core.ui.screen.settings

import java.io.File
import org.junit.Assert.*
import org.junit.Test

class UltraFreshKernelRepairUiWiringTest {
    private fun source(path: String): String = listOf(File("src/main/java/$path"), File("manager/src/main/java/$path"))
        .first { it.isFile }.readText()

    private fun settings() = source("com/maplesu/core/ui/screen/settings/UltraEnvironmentSettings.kt")

    @Test fun versionDisplayReadsTheSdkWithoutAHealthAdmissionProbe() {
        val text = settings()
        val panel = text.substringAfter("class UltraEnvironmentPanel").substringBefore("fun rememberUltraEnvironmentPanel")
        val read = panel.substringAfter("private suspend fun readFacts()").substringBefore("private fun applyFacts(")
        assertTrue(read.contains("val client = UltraSdkCredentials.client(context, current)"))
        assertTrue(read.contains("client.installedEnvironmentVersion()"))
        assertTrue(read.contains("client.environmentState()"))
        assertFalse(read.contains("UltraEnvironmentProbe.observeFresh("))
        assertFalse(read.contains("HookRootExecutor"))
        assertTrue(read.contains("versionReadCompleted = completed"))
        assertTrue(panel.contains("if (!facts.current()) return"))
        assertTrue(panel.contains("environmentVersionForDisplay(version, facts.version, facts.versionReadCompleted)"))
        val recovery = text.substringAfter("internal fun environmentRecoveryAction(")
            .substringBefore("/** Keep complete errors")
        assertTrue(recovery.contains("else -> UltraEnvironmentRecoveryAction.RESTORE"))
        assertTrue(recovery.contains("currentEvidence && (state == UltraEnvironmentProbe.State.Fault"))
    }

    @Test fun bothThemesConfirmTheSelectedProductionRecoveryAction() {
        val text = settings()
        for (name in listOf("UltraEnvironmentSectionMiuix", "UltraEnvironmentRowMaterial")) {
            val row = text.substringAfter("fun $name(").substringBefore("\n@Composable")
            assertTrue("$name must use shared visibility", row.contains("if (panel.canShowRepair)"))
            assertTrue("$name must use shared confirmation", row.contains("rememberFaultRepairAction(panel)"))
            assertTrue("$name keeps a neutral manual recovery entry", row.contains("R.string.ui_d_env_restore_title"))
            assertTrue("$name keeps the recovery action", row.contains("R.string.ui_d_env_restore_action"))
        }
        val confirmation = text.substringAfter("private fun rememberFaultRepairAction(")
            .substringBefore("private val UltraEnvironmentPanel.canShowRepair")
        assertTrue(confirmation.contains("UltraEnvironmentRecoveryAction.RESTORE -> panel.repairEnvironment(fullInstall = true)"))
        assertTrue(confirmation.contains("UltraEnvironmentRecoveryAction.REPAIR -> panel.repairEnvironment()"))
        assertTrue(confirmation.contains("UltraEnvironmentRecoveryAction.NONE -> Unit"))
        val action = text.substringAfter("fun repairEnvironment(").substringBefore("/** Permanent removal")
        assertTrue(action.contains("if (fullInstall) UltraEnvironmentUpgrade.installBundled(context)"))
        assertTrue(action.contains("else UltraEnvironmentUpgrade.repairEnvironment(context)"))
    }

    @Test fun precomposedSettingsOnlyClearsTheDiagnosticItActuallyHeld() {
        val screen = source("com/maplesu/core/ui/screen/settings/SettingsScreen.kt")
        assertTrue(screen.contains("val heldDiagnostic = if (isCurrentPage && !appearanceOnly)"))
        assertTrue(screen.contains("DisposableEffect(heldDiagnostic)"))
        assertTrue(screen.contains("UltraComponentDiagnosticRequests.clear(heldDiagnostic)"))
        assertFalse(screen.contains("UltraComponentDiagnosticRequests.clear()"))
    }

    @Test fun ultraPatchingAndRepairUseTheSharedImageProducer() {
        val caller = source("com/maplesu/core/ui/util/KsuCli.kt")
        val patching = caller.substringBefore("/** Explicit environment repair")
            .substringAfterLast("return installStockTarget(")
        assertTrue(patching.contains("selectedImageOnly = !downloaded"))
        val repair = caller.substringAfter("internal fun installUltraKernelUpdate(")
            .substringBefore("/** A builder can stop before any write")
        assertTrue(repair.contains("= installStockTarget("))
        assertTrue(repair.contains("target = InstallTargetMode.ULTRA, partition = selected, bootUri = null"))
        assertTrue(repair.contains("selectedImageOnly = false"))
        val shared = caller.substringAfter("private fun installStockTarget(")
        assertTrue(shared.contains("dev.maplesu.manager.exportSelectedImage("))
        assertTrue(shared.contains("FlashOutcome.SAVED_ONLY, outputPath = saved"))
        assertTrue(shared.contains("StockInstallFlow.install("))
        assertTrue(shared.contains("produce = ::buildPatched"))
    }
}
