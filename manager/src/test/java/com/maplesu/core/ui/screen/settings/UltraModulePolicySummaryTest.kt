package com.maplesu.core.ui.screen.settings

import com.maplesu.core.R
import dev.maplesu.manager.modules.UltraModulePolicyState
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File

class UltraModulePolicySummaryTest {
    private val summaries = listOf(R.string.ultra_module_policy_load_summary, R.string.ultra_module_policy_hide_summary)

    @Test fun pendingEnableAndDisableUseRebootCopy() {
        for ((requested, effective) in listOf(3 to 1, 1 to 3, 1 to 0, 0 to 1)) {
            val state = UltraModulePolicyState.fromBackend(requested, effective, 3)
            for (summary in summaries) {
                assertEquals(R.string.ultra_module_policy_pending, state.pendingSummaryRes(summary))
            }
        }
    }

    @Test fun appliedAndUnknownStatesKeepTheExistingDescription() {
        val states = listOf(UltraModulePolicyState(),
            UltraModulePolicyState.fromBackend(0, 0, 3),
            UltraModulePolicyState.fromBackend(1, 1, 3),
            UltraModulePolicyState.fromBackend(3, 3, 3),
            UltraModulePolicyState.fromBackend(3, null, 0),
            UltraModulePolicyState.fromBackend(3, null, 0, unverifiedHide = true))
        for (state in states) for (summary in summaries) {
            assertEquals(summary, state.pendingSummaryRes(summary))
        }
    }

    @Test fun hideFailureTakesPriorityWithoutAnInlineError() {
        val state = UltraModulePolicyState.fromBackend(3, 1, 3, hideFailed = true)
        assertTrue(state.pendingReboot)
        for (summary in summaries) assertEquals(summary, state.pendingSummaryRes(summary))
    }

    @Test fun bothThemesWireLoadingAndHidingToThePendingSummary() {
        val root = File(System.getProperty("maplesu.repo", ".."))
        for (theme in listOf("SettingsMiuix.kt", "SettingsMaterial.kt")) {
            val file = File(root, "manager/src/main/java/com/maplesu/core/ui/screen/settings/$theme")
            assertTrue("Missing production theme: $file", file.isFile)
            val source = file.readText()
            for (row in listOf("load", "hide")) {
                assertTrue("$theme must show the $row request's pending reboot state",
                    source.contains("summary = stringResource(policy.pendingSummaryRes(R.string.ultra_module_policy_${row}_summary))"))
            }
        }
    }
}
