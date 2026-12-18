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
}
