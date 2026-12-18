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
        assertEquals(R.string.installer_recovery_awaiting_query, pending.titleRes)
        assertFalse(installProgressUi(pending)!!.failed)
    }

    @Test fun pendingSuppressesPreviousFailureBannerAndUsesNeutralColor() {
        val pending = state().copy(canQuery = true, querying = true)
        assertEquals(FlashingStatus.PENDING, pending.displayStatus)
        assertEquals(R.string.installer_recovery_querying, pending.outcomeRes)
        assertFalse(pending.positive)
    }

    @Test fun restoreSuccessAndRollbackAfterFailureHaveDistinctResults() {
        val restored = state().copy(flashingStatus = FlashingStatus.SUCCESS, outcome = FlashOutcome.RESTORED)
        assertTrue(restored.positive)
        assertEquals(R.string.install_boot_outcome_restore_complete, restored.outcomeRes)
        val rolledBack = restored.copy(flashingStatus = FlashingStatus.FAILED)
        assertFalse(rolledBack.positive)
        assertEquals(R.string.install_boot_outcome_restored, rolledBack.outcomeRes)
    }

    @Test fun exportedImageIsPositiveAndOnlyShowsItsOutputPath() {
        val saved = state().copy(flashingStatus = FlashingStatus.SUCCESS, outcome = FlashOutcome.SAVED_ONLY,
            message = "/Download/patched.img", generatedOnDevice = true)
        assertTrue(saved.positive)
        assertNull(saved.outcomeRes)
        assertEquals("/Download/patched.img", saved.message)
    }
    @Test fun confirmedRollbackFailureRemainsFailureEvenWhenQueryIsAvailable() {
        val failed = state().copy(canQuery = true, resultConfirmed = true)
        assertEquals(FlashingStatus.FAILED, failed.displayStatus)
        assertEquals(R.string.flash_failed, failed.titleRes)
        assertEquals(R.string.install_boot_outcome_recovery_required, failed.outcomeRes)
        assertTrue(installProgressUi(failed)!!.failed)
    }
}
