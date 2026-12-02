package com.maplesu.core.ui.screen.settings

import java.util.concurrent.TimeoutException
import org.junit.Assert.*
import org.junit.Test

class UltraEnvironmentRepairActionFailureTest {
    @Test fun aRepairTimeoutIsVisibleBesideTheEarlierFailureBeforeAnInstallResultExists() {
        val previous = "lastFailure=ULTRA_KERNEL_INIT_BOOT_ARTIFACT_REQUIRED"
        val timeout = TimeoutException("ULTRA_ENVIRONMENT_ACTION_DEADLINE_EXCEEDED")
        val action = environmentRepairActionFailure(timeout, completed = false)
        assertEquals("repairAction=$timeout", action)
        assertEquals("$previous\nrepairAction=$timeout",
            environmentDiagnosticDetail(previous, componentFailureDetail = action))
    }

    @Test fun aFailureAfterTheInstallResultKeepsTheReadbackLabel() {
        val error = IllegalStateException("SDK_READBACK_UNAVAILABLE;stage=readback;code=-19999")
        assertEquals("repairReadback=$error", environmentRepairActionFailure(error, completed = true))
    }

    @Test fun theExistingDetailConsumerRedactsActionErrorsAndRetainsTheirOriginalCode() {
        val secret = "A1".repeat(24)
        val error = IllegalStateException("stage=management;code=-19999;key=$secret")
        val detail = environmentDiagnosticDetail(null,
            componentFailureDetail = environmentRepairActionFailure(error, completed = false))
        assertEquals("repairAction=java.lang.IllegalStateException: stage=management;code=-19999;key=<REDACTED-KEY>", detail)
        assertFalse(detail.orEmpty().contains(secret))
    }

    @Test fun theRepairCatchPublishesItsOwnDetailBeforeTheOriginalErrorPropagates() {
        val file = listOf(
            java.io.File("src/main/java/com/maplesu/core/ui/screen/settings/UltraEnvironmentSettings.kt"),
            java.io.File("manager/src/main/java/com/maplesu/core/ui/screen/settings/UltraEnvironmentSettings.kt"),
        ).first { it.isFile }
        val text = file.readText().replace("\r\n", "\n")
        val panel = text.substringAfter("class UltraEnvironmentPanel internal constructor(")
            .substringBefore("private data class Facts(")
        val detail = panel.substringAfter("val detail: String? get()").substringBefore("internal val recoveryAction")
        assertTrue(detail.contains("componentFailureDetail = actionFailureDetail"))
        val repair = panel.substringAfter("fun repairEnvironment(").substringBefore("fun removeEnvironment()")
        assertTrue(repair.indexOf("actionFailureDetail = null") < repair.indexOf("var completed:"))
        val caught = repair.substringAfter("catch (error: Exception)")
        assertTrue(caught.indexOf("actionFailureDetail = environmentRepairActionFailure(error, completed != null)") <
            caught.indexOf("if (completed == null) throw error"))
        val observation = panel.substringAfter("internal suspend fun observeDiagnostic()").substringBefore("private fun captureObservation()")
        assertFalse(observation.contains("actionFailureDetail ="))
        assertTrue(repair.contains("OperationErrors.report(\"SDK安装／恢复 · 结果读回\""))
        assertTrue(repair.contains("UltraSdkLogging.redact(actionFailureDetail.orEmpty())"))
        assertFalse(text.contains("panel.detail?.takeIf(String::isNotBlank)?.let { detail ->"))
    }
}
