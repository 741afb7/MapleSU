package dev.maplesu.manager.installer

import dev.maplesu.manager.workmode.WorkMode
import org.junit.Assert.*
import org.junit.Test

class UltraDirectInstallPolicyTest {
    @Test fun sameModeUltraPreservesModulesAndOtherModesKeepTheirChoice() {
        assertFalse(UltraDirectInstallPolicy.requiresModuleChoice(InstallTargetMode.ULTRA, WorkMode.LITE))
        assertTrue(UltraDirectInstallPolicy.requiresModuleChoice(InstallTargetMode.ULTRA, WorkMode.KSU))
        assertTrue(UltraDirectInstallPolicy.requiresModuleChoice(InstallTargetMode.ULTRA, null))
        assertFalse(UltraDirectInstallPolicy.requiresModuleChoice(InstallTargetMode.NORMAL, WorkMode.LITE))
    }
}
