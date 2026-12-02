package com.maplesu.core.ui.navigation3

import com.maplesu.core.ui.screen.flash.FlashIt
import dev.maplesu.manager.runtime.ultra.*
import dev.maplesu.manager.workmode.*
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Before
import org.junit.Test
import top.yukonga.miuix.kmp.nav.core.NavBackStack

class SdkUpgradeEntryJvmTest {
    private fun receipt(operation: String, version: String? = "5.2.1", ok: Boolean = true) =
        NativeReceipt(1, "maplesu-ultra", 1, operation, ok, if (ok) "OK" else "ERR_MODULE_NO_BOOT",
            if (ok) 0 else -19998, null, version?.let { JSONObject().put("version", it) }, "original-receipt")
    private fun installed(version: String? = "5.2.1", ok: Boolean = true) =
        receipt("get_installed_maplesu_environment_version", version, ok)
    private fun bundled() = receipt("get_sdk_version")
    private fun publish(version: String? = "5.2.1", ok: Boolean = true) =
        UltraSdkUpgradeRequirement.observe(UltraSdkUpgradeRequirement.beginObservation(), installed(version, ok), bundled())
    @Before fun reset() { ModeRuntime.activation = ModeActivation(); publish() }
    @Test fun confirmedOlderVersionLocksBusinessNavigation() {
        publish("5.1.0")
        val navigator = Navigator(NavBackStack().apply { add(Route.Main) })
        navigator.push(Route.Module)
        assertEquals(listOf(Route.Main), navigator.backStack)
        navigator.replace(Route.Settings)
        assertEquals(listOf(Route.Main), navigator.backStack)
        navigator.replaceAll(listOf(Route.Main, Route.SuperUser))
        assertEquals(listOf(Route.Main), navigator.backStack)
    }
    @Test fun upgradeAndImagePreparationRemainReachable() {
        publish("5.1.0")
        val navigator = Navigator(NavBackStack().apply { add(Route.Main) })
        navigator.push(Route.Install)
        assertEquals(Route.Install, navigator.current())
        assertTrue(SdkUpgradeNavigationPolicy.allows(Route.Flash(FlashIt.FlashBoot)))
        assertTrue(SdkUpgradeNavigationPolicy.allows(Route.Flash(FlashIt.DownloadBoot)))
        assertTrue(SdkUpgradeNavigationPolicy.allows(Route.Recovery("existing-task")))
        assertFalse(SdkUpgradeNavigationPolicy.allows(Route.Flash(FlashIt.FlashModules(emptyList()))))
    }
    @Test fun failedOrUnknownVersionDoesNotCreateAnUpgradeRequirement() {
        for (version in listOf(null, "", "Unknown", "5.1")) { publish(version); assertNull(UltraSdkUpgradeRequirement.current()) }
        publish("5.1.0", ok = false)
        assertNull(UltraSdkUpgradeRequirement.current())
        val navigator = Navigator(NavBackStack().apply { add(Route.Main) })
        navigator.push(Route.Module)
        assertEquals(Route.Module, navigator.current())
    }
    @Test fun aFailedReadReleasesAConfirmedRequirement() {
        publish("5.1.0")
        publish(null, ok = false)
        assertNull(UltraSdkUpgradeRequirement.current())
    }
    @Test fun currentDeviceVersionUnlocksBusinessNavigation() {
        publish("5.1.0"); publish()
        assertNull(UltraSdkUpgradeRequirement.current())
        val navigator = Navigator(NavBackStack().apply { add(Route.Main) })
        navigator.push(Route.Module)
        assertEquals(Route.Module, navigator.current())
    }
    @Test fun versionReadWithoutModernIdentityUnlocksBusinessNavigation() {
        publish("5.1.0")
        assertTrue(UltraSdkUpgradeRequirement.observe(UltraSdkUpgradeRequirement.beginObservation(), installed(), bundled()))
        assertNull(UltraSdkUpgradeRequirement.current())
        val navigator = Navigator(NavBackStack().apply { add(Route.Main) })
        navigator.push(Route.Module)
        assertEquals(Route.Module, navigator.current())
        navigator.push(Route.Install)
        assertEquals(Route.Install, navigator.current())
    }
    @Test fun aNewVersionObservationImmediatelyReleasesThePreviousLock() {
        publish("5.1.0")
        val observation = UltraSdkUpgradeRequirement.beginObservation()
        assertNull(UltraSdkUpgradeRequirement.current())
        assertTrue(UltraSdkUpgradeRequirement.observe(observation, installed("5.1.0"), bundled()))
        assertNotNull(UltraSdkUpgradeRequirement.current())
    }
    @Test fun missingOrUnknownVersionReleasesThePreviousLock() {
        for (version in listOf(null, "", "Unknown", "5.1")) {
            publish("5.1.0")
            publish(version)
            assertNull(UltraSdkUpgradeRequirement.current())
        }
    }
    @Test fun aLateFailedObservationDoesNotReleaseTheNewConfirmedOldVersion() {
        val old = UltraSdkUpgradeRequirement.beginObservation()
        publish("5.1.0"); val required = UltraSdkUpgradeRequirement.current()
        assertFalse(UltraSdkUpgradeRequirement.observe(old, installed(null, ok = false), bundled()))
        assertSame(required, UltraSdkUpgradeRequirement.current())
    }
    @Test fun sameCurrentVersionDoesNotRequireUpgrade() {
        publish()
        assertNull(UltraSdkUpgradeRequirement.current())
    }
    @Test fun lateOldReadCannotRelockAnUpgradedInstallation() {
        val old = UltraSdkUpgradeRequirement.beginObservation()
        publish()
        assertFalse(UltraSdkUpgradeRequirement.observe(old, installed("5.1.0"), bundled()))
        assertNull(UltraSdkUpgradeRequirement.current())
    }
    @Test fun oldActivationAndCancelledReadsDoNotPublish() {
        val old = UltraSdkUpgradeRequirement.beginObservation()
        ModeRuntime.activation = ModeActivation()
        assertFalse(UltraSdkUpgradeRequirement.observe(old, installed("5.1.0"), bundled()))
        assertFalse(UltraSdkUpgradeRequirement.observe(UltraSdkUpgradeRequirement.beginObservation(),
            installed("5.1.0"), bundled(), current = { false }))
        assertNull(UltraSdkUpgradeRequirement.current())
    }
    @Test fun currentRequirementNeverLeaksToAnotherActivation() {
        publish("5.1.0")
        assertNotNull(UltraSdkUpgradeRequirement.current())
        ModeRuntime.activation = ModeActivation()
        assertNull(UltraSdkUpgradeRequirement.current())
    }
    @Test fun equalModeActivationsStillPublishTheirOwnRequirement() {
        publish("5.1.0")
        val old = UltraSdkUpgradeRequirement.current()
        ModeRuntime.activation = ModeActivation()
        assertNull(UltraSdkUpgradeRequirement.current())
        publish("5.1.0")
        assertNotNull(UltraSdkUpgradeRequirement.current())
        assertNotSame(old, UltraSdkUpgradeRequirement.current())
    }
    @Test fun replacingAnExistingBusinessPageReturnsToTheUpgradeHome() {
        val navigator = Navigator(NavBackStack().apply { add(Route.Main); add(Route.Settings) })
        publish("5.1.0")
        navigator.enforceSdkUpgrade()
        assertEquals(listOf(Route.Main), navigator.backStack)
    }
    @Test fun anAlreadyOpenInteractiveActivityClosesOnConfirmedLegacyObservation() {
        val activity = androidx.activity.ComponentActivity()
        assertFalse(activity.observeSdkUpgradeRequirement())
        assertFalse(activity.finished)
        publish("5.1.0")
        assertTrue(activity.finished)
        assertEquals(com.maplesu.core.ui.MainActivity::class.java, activity.activities.single().target)
        assertEquals(android.content.Intent.FLAG_ACTIVITY_CLEAR_TOP or android.content.Intent.FLAG_ACTIVITY_SINGLE_TOP,
            activity.activities.single().flags)
        activity.scope.coroutineContext[kotlinx.coroutines.Job]?.cancel()
    }
    @Test fun aKnownOldSdkRedirectsBeforeInteractiveActivitySetup() {
        publish("5.1.0")
        val activity = androidx.activity.ComponentActivity()
        assertTrue(activity.observeSdkUpgradeRequirement())
        assertTrue(activity.finished)
        assertEquals(1, activity.activities.size)
        activity.scope.coroutineContext[kotlinx.coroutines.Job]?.cancel()
    }
    @Test fun unknownVersionNeverClosesAnInteractiveActivity() {
        val activity = androidx.activity.ComponentActivity()
        assertFalse(activity.observeSdkUpgradeRequirement())
        publish(null, ok = false)
        assertFalse(activity.finished)
        assertTrue(activity.activities.isEmpty())
        activity.scope.coroutineContext[kotlinx.coroutines.Job]?.cancel()
    }
    @Test fun backNavigationNeverExposesRetainedBusinessPagesWhileUpgradeIsRequired() {
        for (popUntil in listOf(false, true)) {
            val navigator = Navigator(NavBackStack().apply { add(Route.Main); add(Route.Settings); add(Route.Install) })
            publish("5.1.0")
            if (popUntil) navigator.popUntil { it == Route.Settings } else navigator.pop()
            assertEquals(listOf(Route.Main), navigator.backStack)
        }
    }
    @Test fun unrelatedOrUnsuccessfulReceiptsLeaveBusinessUnlocked() {
        assertFalse(UltraSdkUpgradeRequirement.observe(UltraSdkUpgradeRequirement.beginObservation(),
            receipt("get_sdk_version", "5.1.0"), bundled()))
        assertNull(UltraSdkUpgradeRequirement.current())
        publish("5.1.0")
        assertFalse(UltraSdkUpgradeRequirement.observe(UltraSdkUpgradeRequirement.beginObservation(),
            installed(), receipt("get_sdk_version", ok = false)))
        assertNull(UltraSdkUpgradeRequirement.current())
    }
}
