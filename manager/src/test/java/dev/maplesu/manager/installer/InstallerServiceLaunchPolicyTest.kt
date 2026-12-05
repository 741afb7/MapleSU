package dev.maplesu.manager.installer

import dev.maplesu.manager.workmode.WorkMode
import org.junit.Assert.assertEquals
import org.junit.Test

class InstallerServiceLaunchPolicyTest {
    @Test
    fun persistentUltraInstallationUsesItsStandardSuChannel() {
        assertEquals(InstallerServiceLaunchRoute.SHELL,
            installerServiceLaunchRoute(WorkMode.LITE, InstallTargetMode.ULTRA, true, verifiedUltraIdentity = true))
    }

    @Test
    fun cachedUltraDoesNotChooseTheInstallationAuthority() {
        assertEquals(InstallerServiceLaunchRoute.SHELL,
            installerServiceLaunchRoute(WorkMode.LITE, InstallTargetMode.ULTRA, true))
    }

    @Test
    fun normalInstallationKeepsTheKsuShell() {
        assertEquals(InstallerServiceLaunchRoute.SHELL,
            installerServiceLaunchRoute(WorkMode.KSU, InstallTargetMode.NORMAL, true))
    }

    @Test
    fun existingKsuInstallationKeepsItsGrantedSuChannel() {
        assertEquals(InstallerServiceLaunchRoute.SHELL,
            installerServiceLaunchRoute(WorkMode.KSU, InstallTargetMode.ULTRA, true))
    }

    @Test
    fun anUnrelatedServiceRequestDoesNotTakeOverTheHook() {
        assertEquals(InstallerServiceLaunchRoute.SHELL,
            installerServiceLaunchRoute(WorkMode.KSU, null, true))
    }

    @Test
    fun anExpiredHookDoesNotChooseTheHookTransport() {
        assertEquals(InstallerServiceLaunchRoute.SHELL,
            installerServiceLaunchRoute(WorkMode.KSU, InstallTargetMode.ULTRA, false))
    }

    @Test
    fun anExplicitFirstUltraInstallUsesSuBeforeModeActivation() {
        assertEquals(InstallerServiceLaunchRoute.SHELL,
            installerServiceLaunchRoute(null, InstallTargetMode.ULTRA, true))
    }

    @Test
    fun aVerifiedIdentityDoesNotGateExplicitInstallation() {
        assertEquals(InstallerServiceLaunchRoute.SHELL,
            installerServiceLaunchRoute(null, InstallTargetMode.ULTRA, false, verifiedUltraIdentity = true))
    }

    @Test
    fun aVerifiedIdentityDoesNotChooseTheInstallationTransport() {
        assertEquals(InstallerServiceLaunchRoute.SHELL,
            installerServiceLaunchRoute(null, InstallTargetMode.ULTRA, true, verifiedUltraIdentity = true))
    }
    @Test fun ordinaryUltraManagementKeepsItsCurrentSdkRoute() {
        assertEquals(InstallerServiceLaunchRoute.ROOT_EXEC,
            installerServiceLaunchRoute(WorkMode.LITE, null, false, verifiedUltraIdentity = true))
    }
}
