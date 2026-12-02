package com.maplesu.core.ui.screen.home

import dev.maplesu.manager.runtime.ultra.UltraEnvUpgrade
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class HomeSdkNoticeTest {
    @Test
    fun newerSdkVersionKeepsTheActualVersionPair() {
        val available = UltraEnvUpgrade.Available("5.2.1", "5.3.0")
        assertEquals(available, homeSdkVersionUpdate(available))
    }

    @Test
    fun sameVersionBuildUpdateDoesNotClaimANewVersion() {
        assertNull(homeSdkVersionUpdate(UltraEnvUpgrade.Available("5.2.1", "5.2.1")))
    }

    @Test
    fun olderBundledSdkDoesNotPromptADowngrade() {
        assertNull(homeSdkVersionUpdate(UltraEnvUpgrade.Available("5.3.0", "5.2.1")))
    }

    @Test
    fun unknownAndSubmittedStatesDoNotBecomeUpdatePrompts() {
        listOf(
            UltraEnvUpgrade.None,
            UltraEnvUpgrade.Unverified("IDENTITY_UNKNOWN", "5.3.0"),
            UltraEnvUpgrade.Rebooting("5.3.0"),
        ).forEach { assertNull(homeSdkVersionUpdate(it)) }
    }

    @Test
    fun unreadableVersionDoesNotBecomeAnUpdatePrompt() {
        assertNull(homeSdkVersionUpdate(UltraEnvUpgrade.Available("", "5.3.0")))
        assertNull(homeSdkVersionUpdate(UltraEnvUpgrade.Available("5.2.1", "unknown")))
    }
}
