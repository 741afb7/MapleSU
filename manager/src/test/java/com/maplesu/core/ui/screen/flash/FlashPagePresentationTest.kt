package com.maplesu.core.ui.screen.flash

import com.maplesu.core.R
import com.maplesu.core.ui.util.FlashOutcome
import com.maplesu.core.ui.util.InstallStage
import org.junit.Assert.*
import org.junit.Test

class FlashPagePresentationTest {
    private fun state() = FlashUiState(showRebootAction = false,
        flashingStatus = FlashingStatus.FAILED, showJailbreakWarning = false,
        rebootLabelRes = R.string.reboot, stage = InstallStage.WRITING,
        installFlow = FlashInstallFlow.DIRECT, outcome = FlashOutcome.RECOVERY_REQUIRED)

    @Test fun recoveryQueryHasOnePendingConclusionInsteadOfPrematureFailure() {
        val querying = state().copy(canQuery = true, querying = true)
        assertEquals(R.string.installer_recovery_querying, querying.titleRes)
        assertFalse(installProgressUi(querying)!!.failed)
    }

    @Test fun lostReplyStillAwaitingQueryDoesNotBecomeARollbackFailure() {
        val pending = state().copy(canQuery = true)
        assertEquals(R.string.installer_recovery_querying, pending.titleRes)
        assertFalse(installProgressUi(pending)!!.failed)
    }
}
