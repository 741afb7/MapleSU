// SPDX-License-Identifier: GPL-3.0-or-later
package com.maplesu.core.ui.screen.flash

import com.maplesu.core.R
import com.maplesu.core.ui.util.FlashOutcome
import com.maplesu.core.ui.util.InstallStage
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class InstallProgressUiTest {
    private fun state(
        flow: FlashInstallFlow?,
        stage: InstallStage? = null,
        status: FlashingStatus = FlashingStatus.FLASHING,
        outcome: FlashOutcome? = null,
    ) = FlashUiState(
        flashingStatus = status,
        showRebootAction = false,
        showJailbreakWarning = false,
        rebootLabelRes = R.string.reboot,
        stage = stage,
        outcome = outcome,
        installFlow = flow,
    )

    @Test
    fun moduleRestoreAndDownloadKeepTheirExistingFeedback() {
        assertNull(installProgressUi(state(null, InstallStage.PATCHING)))
    }

    @Test
    fun directInstallAdvancesOnlyAtReportedStageBoundaries() {
        listOf(null, InstallStage.PATCHING, InstallStage.WRITING, InstallStage.AWAITING_REBOOT)
            .forEachIndexed { index, stage ->
                val ui = installProgressUi(state(FlashInstallFlow.DIRECT, stage))!!
                assertEquals(index + 1, ui.currentStep)
                assertEquals(4, ui.totalSteps)
                assertEquals(index / 4f, ui.fraction, 0.0001f)
                assertEquals(ProgressPhaseStatus.ACTIVE, ui.phases[index].status)
                assertTrue(ui.phases.take(index).all { it.status == ProgressPhaseStatus.DONE })
                assertTrue(ui.phases.drop(index + 1).all { it.status == ProgressPhaseStatus.PENDING })
            }
    }

    @Test
    fun writtenResultStillAwaitsTheActualRestart() {
        val ui = installProgressUi(state(FlashInstallFlow.DIRECT, InstallStage.WRITING,
            FlashingStatus.SUCCESS, FlashOutcome.WRITTEN))!!
        assertEquals(R.string.install_progress_step_reboot, ui.headerTitleRes)
        assertEquals(R.string.install_progress_hint_reboot, ui.headerHintRes)
        assertEquals(ProgressPhaseStatus.DONE, ui.phases[2].status)
        assertEquals(ProgressPhaseStatus.ACTIVE, ui.phases.last().status)
        assertTrue(ui.fraction < 1f)
    }

    @Test
    fun selectedImageExportHasItsOwnReportedActivePhase() {
        val patching = installProgressUi(state(FlashInstallFlow.PATCH, InstallStage.PATCHING))!!
        assertEquals(ProgressPhaseStatus.PENDING, patching.phases[2].status)
        val exporting = installProgressUi(state(FlashInstallFlow.PATCH, InstallStage.EXPORTING))!!
        assertEquals(3, exporting.currentStep)
        assertEquals(R.string.install_progress_step_export, exporting.headerTitleRes)
        assertEquals(ProgressPhaseStatus.ACTIVE, exporting.phases[2].status)
        assertTrue(exporting.fraction < 1f)
        val saved = installProgressUi(state(FlashInstallFlow.PATCH, InstallStage.EXPORTING,
            FlashingStatus.SUCCESS, FlashOutcome.SAVED_ONLY))!!
        assertEquals(1f, saved.fraction, 0f)
        assertTrue(saved.phases.all { it.status == ProgressPhaseStatus.DONE })
    }

    @Test
    fun candidateOnlyResultNeverClaimsPartitionWritingOrRestart() {
        val ui = installProgressUi(state(FlashInstallFlow.DIRECT, InstallStage.PATCHING,
            FlashingStatus.SUCCESS, FlashOutcome.SAVED_ONLY))!!
        assertEquals(3, ui.totalSteps)
        assertEquals(R.string.install_progress_step_export, ui.phases.last().titleRes)
        assertFalse(ui.phases.any { it.titleRes == R.string.install_progress_step_write ||
            it.titleRes == R.string.install_progress_step_reboot })
        assertEquals(1f, ui.fraction, 0f)
    }

    @Test
    fun environmentUpgradeDoesNotClaimImagePatchingOrWriting() {
        val updating = installProgressUi(state(FlashInstallFlow.DIRECT,
            InstallStage.UPGRADING_ENVIRONMENT))!!
        assertEquals(1, updating.totalSteps)
        assertEquals(R.string.install_progress_step_environment, updating.headerTitleRes)
        assertEquals(ProgressPhaseStatus.ACTIVE, updating.phases.single().status)
        val updated = installProgressUi(state(FlashInstallFlow.DIRECT,
            InstallStage.UPGRADING_ENVIRONMENT, FlashingStatus.SUCCESS,
            FlashOutcome.ENVIRONMENT_UPDATED))!!
        assertEquals(1, updated.totalSteps)
        assertEquals(R.string.ultra_env_update_complete, updated.headerHintRes)
        assertEquals(ProgressPhaseStatus.DONE, updated.phases.single().status)
    }

    @Test
    fun alreadyPatchedResultDoesNotClaimAnExportOrWrite() {
        val ui = installProgressUi(state(FlashInstallFlow.DIRECT, InstallStage.PATCHING,
            FlashingStatus.SUCCESS, FlashOutcome.ALREADY_PATCHED))!!
        assertEquals(1, ui.totalSteps)
        assertEquals(R.string.install_progress_step_existing, ui.headerTitleRes)
        assertEquals(ProgressPhaseStatus.DONE, ui.phases.single().status)
    }

    @Test
    fun aSuccessfulExitCodeWithoutAnOutcomeDoesNotCompleteTheFlow() {
        val ui = installProgressUi(state(FlashInstallFlow.DIRECT, InstallStage.PATCHING,
            FlashingStatus.SUCCESS))!!
        assertEquals(ProgressPhaseStatus.ACTIVE, ui.phases[1].status)
        assertEquals(ProgressPhaseStatus.PENDING, ui.phases[2].status)
        assertTrue(ui.fraction < 1f)
    }

    @Test
    fun failuresRemainAtTheReportedStageIncludingExport() {
        listOf(
            Triple(FlashInstallFlow.DIRECT, InstallStage.PATCHING, 1),
            Triple(FlashInstallFlow.DIRECT, InstallStage.WRITING, 2),
            Triple(FlashInstallFlow.PATCH, InstallStage.EXPORTING, 2),
        ).forEach { (flow, stage, index) ->
            val ui = installProgressUi(state(flow, stage, FlashingStatus.FAILED,
                FlashOutcome.FAILED))!!
            assertTrue(ui.failed)
            assertEquals(R.string.install_progress_hint_failed, ui.headerHintRes)
            assertEquals(ProgressPhaseStatus.FAILED, ui.phases[index].status)
            assertTrue(ui.phases.drop(index + 1).all { it.status == ProgressPhaseStatus.PENDING })
            assertTrue(ui.fraction < 1f)
        }
    }

    @Test
    fun pendingAndRequestedImagesDoNotBecomeCompletionOrFailure() {
        listOf(
            FlashingStatus.PENDING to R.string.install_progress_hint_pending,
            FlashingStatus.WAITING_INPUT to R.string.install_progress_hint_waiting,
        ).forEach { (status, hint) ->
            val ui = installProgressUi(state(FlashInstallFlow.DIRECT, InstallStage.PATCHING,
                status))!!
            assertFalse(ui.failed)
            assertEquals(hint, ui.headerHintRes)
            assertEquals(ProgressPhaseStatus.ACTIVE, ui.phases[1].status)
            assertTrue(ui.fraction < 1f)
        }
    }

    @Test
    fun reconciliationPreservesTheErrorWithoutClaimingTheOperationStopped() {
        val original = state(FlashInstallFlow.DIRECT, InstallStage.WRITING,
            FlashingStatus.FAILED, FlashOutcome.RECOVERY_REQUIRED).copy(errorCode = "INSTALLER_INTERRUPTED")
        listOf(original.copy(querying = true), original.copy(canQuery = true)).forEach { state ->
            val ui = installProgressUi(state)!!
            assertFalse(ui.failed)
            assertEquals(R.string.install_progress_hint_pending, ui.headerHintRes)
            assertEquals(ProgressPhaseStatus.ACTIVE, ui.phases[2].status)
            assertTrue(ui.fraction < 1f)
            assertEquals(FlashingStatus.FAILED, state.flashingStatus)
            assertEquals(FlashOutcome.RECOVERY_REQUIRED, state.outcome)
            assertEquals("INSTALLER_INTERRUPTED", state.errorCode)
        }
    }

    @Test
    fun completedRestoreUsesItsResultBannerButAnAutomaticallyRestoredFailedWriteKeepsItsStage() {
        assertNull(installProgressUi(state(FlashInstallFlow.DIRECT, InstallStage.WRITING,
            FlashingStatus.SUCCESS, FlashOutcome.RESTORED)))
        val failedWrite = installProgressUi(state(FlashInstallFlow.DIRECT, InstallStage.WRITING,
            FlashingStatus.FAILED, FlashOutcome.RESTORED))!!
        assertTrue(failedWrite.failed)
        assertEquals(ProgressPhaseStatus.FAILED, failedWrite.phases[2].status)
        assertEquals(ProgressPhaseStatus.PENDING, failedWrite.phases[3].status)
    }
}
