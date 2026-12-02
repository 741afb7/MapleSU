package dev.maplesu.manager.runtime.ultra

import dev.maplesu.manager.workmode.WorkMode
import org.junit.Assert.*
import org.junit.Before
import org.junit.Test

/** Real healthy warmup and complete Upgrade; external SDK/Android boundaries use the existing fixture. */
class RecoveryVerifySettlementRegression {
    private val prefs get() = Fixture.context.getSharedPreferences("ultra-env-upgrade", 0)
    private val originalFailure = "UNVERIFIED:AUTHORITY:SU_AUTH_APPLY_PENDING:SDK_UID_LIST_UNREADABLE code=-19997 errno=116"

    @Before fun reset() {
        Fixture.reset()
        Fixture.owner = UltraRuntimeClient.ManagerOwnerIdentity(10123, 7, "fixture-host")
        Fixture.snapshotOwner = Fixture.owner
    }

    private fun pending(stage: String = "VERIFY", environment: String? = "previous-boot") {
        prefs.edit().putString("fullInstallStage", stage)
            .putString("fullInstallCarrierBoot", "previous-carrier")
            .putString("fullInstallEnvironmentBoot", environment)
            .putString("lastPhase", "verify").putString("lastBoot", "previous-boot")
            .putString("lastFailure", originalFailure).commit()
    }

    private fun assertNoSubmission() {
        assertFalse(Fixture.calls.contains("install"))
        assertFalse(Fixture.calls.contains("kernel-install"))
        assertNull(Fixture.rebootTask)
    }

    @Test fun healthyForegroundRechecksTheOriginalFailedVerifyAndConsumesIt() {
        pending()
        Fixture.verify = false
        assertEquals(UltraEnvironmentUpgrade.Result.FAILED,
            UltraEnvironmentUpgrade.reconcileCompletedFullInstall(Fixture.context))
        assertEquals(originalFailure, prefs.getString("lastFailure", null))
        Fixture.verify = true
        Fixture.calls.clear()
        val events = mutableListOf<String>()
        val result = UltraStartupWarmup.run(UltraStartupWarmup.Input(
            activeMode = WorkMode.LITE, detectionSettled = true, ksuResponded = false,
            pendingInstall = false, suspended = false, quiescing = false,
            switchPending = false, conflictingRoot = false, liveEnvironmentReady = true),
            setupEnvironment = { error("Healthy VERIFY must never enter installation") },
            pairEnvironment = { events += "pair"; true },
            retryDetection = { error("Selected Ultra needs no extra detection") },
            reconcileInstallation = {
                events += "verify"
                assertEquals(UltraEnvironmentUpgrade.Result.SUBMITTED,
                    UltraEnvironmentUpgrade.reconcileCompletedFullInstall(Fixture.context))
            })
        assertTrue(result.paired)
        assertEquals(listOf("pair", "verify"), events)
        assertTrue(Fixture.calls.contains("verify"))
        assertTrue(Fixture.calls.contains("persist"))
        assertNull(prefs.getString("fullInstallStage", null))
        assertNull(prefs.getString("fullInstallCarrierBoot", null))
        assertNull(prefs.getString("fullInstallEnvironmentBoot", null))
        assertEquals("verified", prefs.getString("lastPhase", null))
        assertNoSubmission()
        Fixture.calls.clear()
        assertNull(UltraEnvironmentUpgrade.reconcileCompletedFullInstall(Fixture.context))
        assertTrue(Fixture.calls.isEmpty())
    }

    @Test fun healthyReconciliationNeverCreatesOrResumesAnInstall() {
        for (stage in listOf<String?>(null, "INSTALL", "FAILED")) {
            Fixture.calls.clear()
            if (stage != null) pending(stage, environment = null)
            assertNull(UltraEnvironmentUpgrade.reconcileCompletedFullInstall(Fixture.context))
            assertTrue(Fixture.calls.isEmpty())
            assertNoSubmission()
            prefs.edit().remove("fullInstallStage").remove("fullInstallCarrierBoot")
                .remove("fullInstallEnvironmentBoot").remove("lastPhase").remove("lastBoot")
                .remove("lastFailure").commit()
        }
    }

    @Test fun sameBootUnknownSubmissionKeepsItsWaitMarkerWithoutReadsOrReplay() {
        pending(environment = Fixture.boot)
        assertNull(UltraEnvironmentUpgrade.reconcileCompletedFullInstall(Fixture.context))
        assertEquals("VERIFY", prefs.getString("fullInstallStage", null))
        assertEquals(originalFailure, prefs.getString("lastFailure", null))
        assertTrue(Fixture.calls.isEmpty())
        assertNoSubmission()
    }

    @Test fun failedCurrentReadKeepsTheOriginalVerifyAndCanBeObservedAgain() {
        pending()
        Fixture.moduleListOk = false
        repeat(2) {
            assertEquals(UltraEnvironmentUpgrade.Result.FAILED,
                UltraEnvironmentUpgrade.reconcileCompletedFullInstall(Fixture.context))
        }
        assertEquals(2, Fixture.calls.count { it == "verify" })
        assertEquals(2, Fixture.calls.count { it == "modules" })
        assertEquals("VERIFY", prefs.getString("fullInstallStage", null))
        assertEquals("previous-boot", prefs.getString("fullInstallEnvironmentBoot", null))
        assertEquals(originalFailure, prefs.getString("lastFailure", null))
        assertFalse(Fixture.calls.contains("persist"))
        assertNoSubmission()
    }

    @Test fun ownerChangeDuringVerificationDoesNotConsumeTheOriginalSubmission() {
        pending()
        var owners = 0
        Fixture.onCall = { operation, _ ->
            if (operation == "owner" && ++owners == 2)
                Fixture.owner = UltraRuntimeClient.ManagerOwnerIdentity(10123, 8, "changed-host")
        }
        assertEquals(UltraEnvironmentUpgrade.Result.FAILED,
            UltraEnvironmentUpgrade.reconcileCompletedFullInstall(Fixture.context))
        assertEquals("VERIFY", prefs.getString("fullInstallStage", null))
        assertEquals(originalFailure, prefs.getString("lastFailure", null))
        assertFalse(Fixture.calls.contains("persist"))
        assertNoSubmission()
    }

    @Test fun interruptedVerificationKeepsItsTransactionAndOriginalCancellation() {
        pending()
        val cancelled = java.util.concurrent.CancellationException("ORIGINAL_CANCELLATION")
        Fixture.onCall = { operation, _ -> if (operation == "owner") throw cancelled }
        assertTrue(runCatching { UltraEnvironmentUpgrade.reconcileCompletedFullInstall(Fixture.context) }
            .exceptionOrNull() === cancelled)
        assertEquals("VERIFY", prefs.getString("fullInstallStage", null))
        assertEquals(originalFailure, prefs.getString("lastFailure", null))
        assertNoSubmission()
    }

    @Test fun scopeChangingAtTheFinalReadDoesNotConsumeTheOriginalSubmission() {
        for (changeBoot in listOf(true, false)) {
            reset()
            pending()
            var owners = 0
            Fixture.onCall = { operation, _ ->
                if (operation == "owner" && ++owners == 7) {
                    if (changeBoot) Fixture.boot = "replacement-boot"
                    else dev.maplesu.manager.workmode.ModeRuntime.activation =
                        dev.maplesu.manager.workmode.ModeActivation.Active(WorkMode.LITE)
                }
            }
            assertEquals(UltraEnvironmentUpgrade.Result.FAILED,
                UltraEnvironmentUpgrade.reconcileCompletedFullInstall(Fixture.context))
            assertEquals("VERIFY", prefs.getString("fullInstallStage", null))
            assertEquals(originalFailure, prefs.getString("lastFailure", null))
            assertNoSubmission()
        }
    }

    @Test fun replacementTransactionIsRetainedByTheOriginalVerification() {
        pending()
        var owners = 0
        Fixture.onCall = { operation, _ ->
            if (operation == "owner" && ++owners == 7) {
                prefs.edit().putString("fullInstallCarrierBoot", "replacement-carrier")
                    .putString("fullInstallEnvironmentBoot", "replacement-environment")
                    .putString("fullInstallStage", "INSTALL").commit()
            }
        }
        assertEquals(UltraEnvironmentUpgrade.Result.FAILED,
            UltraEnvironmentUpgrade.reconcileCompletedFullInstall(Fixture.context))
        assertEquals("INSTALL", prefs.getString("fullInstallStage", null))
        assertEquals("replacement-carrier", prefs.getString("fullInstallCarrierBoot", null))
        assertEquals("replacement-environment", prefs.getString("fullInstallEnvironmentBoot", null))
        assertNoSubmission()
    }

    @Test fun competingInstallationWaitsForOriginalVerificationSettlement() {
        pending()
        val attempted = java.util.concurrent.CountDownLatch(1)
        val workerFailure = java.util.concurrent.atomic.AtomicReference<Throwable?>()
        var contender: Thread? = null
        Fixture.onCall = { operation, _ ->
            if (operation == "owner" && contender == null) {
                contender = Thread {
                    val acquired = environmentUpgradeTransactionLock.tryLock()
                    if (!acquired) attempted.countDown()
                    try {
                        if (!acquired) environmentUpgradeTransactionLock.lock()
                        prefs.edit().putString("fullInstallCarrierBoot", "next-carrier")
                            .putString("fullInstallEnvironmentBoot", "next-environment")
                            .putString("fullInstallStage", "VERIFY").commit()
                    } catch (error: Throwable) {
                        workerFailure.set(error)
                    } finally {
                        environmentUpgradeTransactionLock.unlock()
                        attempted.countDown()
                    }
                }.also { it.start() }
                assertTrue(attempted.await(3, java.util.concurrent.TimeUnit.SECONDS))
            }
        }
        val result = try {
            UltraEnvironmentUpgrade.reconcileCompletedFullInstall(Fixture.context)
        } finally {
            contender?.join(3_000)
        }
        assertEquals(UltraEnvironmentUpgrade.Result.SUBMITTED, result)
        assertFalse(contender?.isAlive == true)
        assertNull(workerFailure.get())
        assertEquals("VERIFY", prefs.getString("fullInstallStage", null))
        assertEquals("next-carrier", prefs.getString("fullInstallCarrierBoot", null))
        assertEquals("next-environment", prefs.getString("fullInstallEnvironmentBoot", null))
        assertNoSubmission()
    }

    @Test fun missingInstallationDisplayUsesOnlyTheExactSdkAbsenceReceipt() {
        val operation = "get_installed_maplesu_environment_version"
        val missing = NativeReceipt(operation, false, "ERR_MAPLESU_ENV_UNPREPARED", -19916)
        val bundled = NativeReceipt("get_maplesu_version", fields = mapOf("version" to "5.2.1"))
        assertTrue(UltraEnvironmentUpgrade.versionFacts("Running", missing, bundled).installationMissing)
        for (receipt in listOf<NativeReceipt?>(null, missing.copy(sdkErrorCode = -19999),
            missing.copy(operation = "state"), missing.copy(ok = true), missing.copy(schemaVersion = 2))) {
            assertFalse(UltraEnvironmentUpgrade.versionFacts("Unknown", receipt, bundled).installationMissing)
        }
    }
}
