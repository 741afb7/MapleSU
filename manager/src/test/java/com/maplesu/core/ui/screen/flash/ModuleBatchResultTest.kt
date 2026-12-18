package com.maplesu.core.ui.screen.flash

import dev.maplesu.manager.runtime.ultra.UltraOutcome
import org.junit.Assert.*
import org.junit.Test

class ModuleBatchResultTest {
    @Test fun onePendingModuleFinishingDoesNotCompleteUnsubmittedModules() {
        assertEquals(FlashingStatus.PARTIAL, moduleBatchStatus(UltraOutcome.COMPLETED, 2))
        assertEquals(FlashingStatus.PARTIAL, moduleBatchStatus(UltraOutcome.PENDING_REBOOT, 1))
        assertEquals(FlashingStatus.SUCCESS, moduleBatchStatus(UltraOutcome.COMPLETED, 0))
        assertEquals(FlashingStatus.PENDING, moduleBatchStatus(UltraOutcome.NEEDS_RECONCILIATION, 2))
    }
    @Test fun batchIdentityIsSavedBeforeTheNativeInstallStarts() {
        val file = listOf(java.io.File("src/main/java/com/maplesu/core/ui/screen/flash/FlashUtils.kt"),
            java.io.File("manager/src/main/java/com/maplesu/core/ui/screen/flash/FlashUtils.kt")).first { it.isFile }
        val source = file.readText()
        assertTrue(source.contains("onModuleOperation(id, sha, uris.size - index - 1, index, needsReboot)"))
        val callback = source.substringAfter("onModuleOperation = { id, sha, remaining, completed, priorReboot ->")
            .substringBefore("}).apply")
        assertTrue(callback.contains("moduleBatchRemaining = remaining"))
        assertTrue(callback.contains("moduleBatchCompleted = completed"))
        assertTrue(callback.contains("moduleBatchPriorReboot = priorReboot"))
    }
}
