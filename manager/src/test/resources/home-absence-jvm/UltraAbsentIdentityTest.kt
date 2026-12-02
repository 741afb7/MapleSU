package dev.maplesu.manager.runtime.ultra

import android.os.Process
import dev.maplesu.manager.runtime.BoundedPageRead
import dev.maplesu.manager.workmode.ModeRuntime
import dev.maplesu.manager.workmode.ModeActivation
import dev.maplesu.manager.workmode.ActivationSource
import kotlinx.coroutines.runBlocking
import com.maplesu.core.KernelVersion
import com.maplesu.core.ui.screen.home.*
import com.maplesu.core.ui.util.module.LatestVersionInfo
import dev.maplesu.manager.workmode.WorkMode
import dev.maplesu.manager.workmode.detect.*
import dev.maplesu.manager.workmode.detect.probes.UltraEnvironmentAdapter
import java.io.File
import java.util.concurrent.CancellationException
import org.junit.Assert.*
import org.junit.Test

/** Explicit absent receipts traverse the real identity, resolver and home projection. */
class UltraAbsentIdentityTest {
    private val owner = UltraRuntimeClient.ManagerOwnerIdentity(Process.myUid(), 7, "ab".repeat(16))
    private fun receipt(error: String = "ERR_MODULE_NO_BOOT", code: Int = -19998, ok: Boolean = false) =
        requireNotNull(NativeReceipt.parse("""{"schemaVersion":1,"backend":"maplesu_ultra","bridgeVersion":1,"operation":"query_manager_owner_identity","ok":$ok,"sdkError":"$error","sdkErrorCode":$code,"data":{}}"""))
    private fun observe(native: NativeReceipt = receipt(), identity: UltraRuntimeClient.ManagerOwnerIdentity? = null) =
        UltraEnvironmentProbe.observeFreshIdentity({ true }, { UltraRuntimeClient.ManagerOwnerIdentityResult(native, identity) })
    private fun fingerprint(observed: UltraEnvironmentProbe.Snapshot) = UltraEnvironmentProbe.recoveryFingerprint(
        observed.state, false, observed.kernelRootVerified, observed.kernelChannelAbsent,
        observed.detail, observed.managerOwnerIdentity != null)
    private fun resolve(observed: UltraEnvironmentProbe.Snapshot): Pair<EnvironmentCheckOutcome, EnvironmentStateStore> {
        val store = EnvironmentStateStore(InMemoryEnvironmentStatePersistence())
        val probes = object : EnvironmentProbes {
            override fun ksuNormal() = false
            override fun suReadiness() = SuReadiness.UNKNOWN
            override fun suPresent(): Boolean = error("Use the tri-state read")
            override fun currentUltraIdentity() = UltraIdentityObservation(fingerprint(observed), observed.managerOwnerIdentity)
            override fun ultraFingerprint() = fingerprint(observed)
            override fun ultraIdentity() = currentUltraIdentity()
        }
        return EnvironmentResolver(probes, store, allowInheritance = false).resolve("boot-current") to store
    }
    private fun state() = HomeUiState(
        kernelVersion = KernelVersion(6, 12, 58), ksuVersion = null, managerUAPIVersion = 7,
        kernelUAPIVersion = null, lkmMode = null, isLkmBundled = false, isManager = false,
        isManagerPrBuild = false, isKernelPrBuild = false, requiresNewKernel = false,
        requiresNewManager = false, isRootAvailable = false, isSafeMode = false,
        isLateLoadMode = false, checkUpdateEnabled = false, latestVersionInfo = LatestVersionInfo(),
        currentManagerVersionCode = 50201, systemInfo = SystemInfo("6.12.58", "5.2.1", "PD2505", "fixture", "Enforcing", 2))

    @Test fun explicitNoBootSettlesImmediatelyWithExactlyOneOwnerRead() {
        var reads = 0
        val observed = UltraEnvironmentProbe.observeFreshIdentity({ true }, {
            reads++; UltraRuntimeClient.ManagerOwnerIdentityResult(receipt(), null)
        })
        assertEquals(1, reads)
        assertEquals(UltraEnvironmentProbe.State.NotInstalled, observed.state)
        assertTrue(observed.kernelChannelAbsent)
        assertNull(observed.managerOwnerIdentity)
        assertFalse(observed.rootAvailable)
        assertFalse(observed.sdkChannelAvailable)
        assertTrue(observed.detail!!.contains("sdkError=ERR_MODULE_NO_BOOT;sdkErrorCode=-19998"))
    }

    @Test fun explicitAbsenceReachesResolverAndHomeWithoutManualConfirmation() {
        val (outcome, store) = resolve(observe())
        assertEquals(EnvironmentVerdict.NOT_INSTALLED, outcome.verdict)
        assertNull(store.snapshot()?.mode)
        val detection = EnvironmentDetectionProjection.override(outcome)
        assertEquals(ModeState.NOT_INSTALLED, detection?.state)
        val home = state().copy(environmentConfirmedAbsent = outcome.verdict == EnvironmentVerdict.NOT_INSTALLED)
            .afterEnvironmentCheck(false, true, null, detection?.state)
        assertTrue(home.environmentConfirmedAbsent)
        assertFalse(home.environmentUnknown)
        assertFalse(home.environmentNeedsConfirmation)
        assertFalse(home.environmentChecking)
        assertFalse(home.litePending)
    }

    @Test fun malformedBusyTimeoutAndUnmatchedNoBootStayUnknown() {
        for (native in listOf(receipt("ERR_MODULE_TEST_CHANNEL", -19999), receipt("MAPLESU_SDK_BUSY", -19914),
            receipt("MAPLESU_SDK_DEADLINE_EXCEEDED", -19914), receipt("JNI_NOT_LOADED", -1),
            receipt("ERR_MODULE_NO_BOOT", -1), receipt("OK", 0, true))) {
            val observed = observe(native)
                        assertEquals(UltraEnvironmentProbe.State.Unknown, observed.state)
            assertFalse(observed.kernelChannelAbsent)
            assertEquals(EnvironmentVerdict.UNKNOWN, resolve(observed).first.verdict)
        }
    }

    @Test fun aCurrentSignedOwnerStillResolvesInstalledWithoutRoot() {
        val observed = observe(receipt("OK", 0, true), owner)
        assertEquals(owner, observed.managerOwnerIdentity)
        assertEquals(EnvironmentVerdict.ULTRA, resolve(observed).first.verdict)
        assertFalse(observed.rootAvailable)
    }

    @Test fun retiredScopeNeverPublishesAbsenceOrQueriesAgain() {
        var reads = 0
        val before = UltraEnvironmentProbe.observeFreshIdentity({ false }, {
            reads++; UltraRuntimeClient.ManagerOwnerIdentityResult(receipt(), null)
        })
        assertEquals(0, reads)
        assertEquals(UltraEnvironmentProbe.State.Unknown, before.state)
        var current = true
        val after = UltraEnvironmentProbe.observeFreshIdentity({ current }, {
            reads++; current = false; UltraRuntimeClient.ManagerOwnerIdentityResult(receipt(), null)
        })
        assertEquals(1, reads)
        assertEquals(UltraEnvironmentProbe.State.Unknown, after.state)
        assertFalse(after.kernelChannelAbsent)
        assertEquals("ULTRA_PROBE_SCOPE_CHANGED", after.detail)
    }

    @Test fun cancellationPropagatesAndInterruptNeverClaimsAbsence() {
        val cancellation = CancellationException("fixture")
        assertSame(cancellation, assertThrows(CancellationException::class.java) {
            UltraEnvironmentProbe.observeFreshIdentity({ true }, { throw cancellation })
        })
        try {
            val observed = UltraEnvironmentProbe.observeFreshIdentity({ true }, { throw InterruptedException("fixture") })
            assertEquals(UltraEnvironmentProbe.State.Unknown, observed.state)
            assertFalse(observed.kernelChannelAbsent)
            assertTrue(Thread.currentThread().isInterrupted)
        } finally { Thread.interrupted() }
    }

    @Test fun identityAbsenceSurvivesAdapterWithoutAHealthOrRootGate() {
        var reads = 0
        val adapter = UltraEnvironmentAdapter(readSnapshot = { error("No retained state") },
            refreshSnapshot = { error("Identity absence needs no Root probe") }, hookActive = { false },
            readManagerOwnerIdentity = { reads++; UltraEnvironmentProbe.Snapshot(UltraEnvironmentProbe.State.NotInstalled,
                kernelChannelAbsent = true) })
        val observed = adapter.observe(false, true)
        assertEquals(1, reads)
        assertEquals(UltraState.NOT_INSTALLED, observed.state)
        assertFalse(observed.managerOwnerBound)
        assertFalse(observed.kernelRootVerified)
    }

    @Test fun directHealthAbsenceSurvivesAdapterWithoutRoot() {
        val adapter = UltraEnvironmentAdapter(readSnapshot = { error("No retained state") },
            refreshSnapshot = { UltraEnvironmentProbe.Snapshot(UltraEnvironmentProbe.State.NotInstalled) },
            hookActive = { false })
        val observed = adapter.observe(true, false)
        assertEquals(UltraState.NOT_INSTALLED, observed.state)
        assertFalse(observed.kernelRootVerified)
    }

    @Test fun installedCarrierCannotBecomeNotInstalledFromAnUnavailableOwnerChannel() {
        val adapter = UltraEnvironmentAdapter(readSnapshot = { error("No retained state") },
            refreshSnapshot = { error("No health read") }, hookActive = { false },
            readManagerOwnerIdentity = { UltraEnvironmentProbe.Snapshot(UltraEnvironmentProbe.State.NotInstalled,
                kernelChannelAbsent = true) }, readInstalledCarrier = { true })
        val observed = adapter.observe(false, true)
        assertEquals(UltraState.UNKNOWN, observed.state)
        assertTrue(observed.installedCarrierVerified)
        assertFalse(observed.kernelRootVerified)
    }

    @Test fun automaticUnknownObservationRetriesAndSettlesOnTheNextExplicitAbsence() = runBlocking {
        val unknown = resolve(observe(receipt("ERR_MODULE_TEST_CHANNEL", -19999))).first
        val absent = EnvironmentCheckOutcome(EnvironmentVerdict.NOT_INSTALLED, null, null,
            EnvironmentCheckTrigger.NO_STATE, "KSU_PROBE_NEGATIVE", "boot-current", 1)
        var reads = 0
        val activation = ModeRuntime.activation
        val result = BoundedPageRead<EnvironmentCheckOutcome?>(1_000).read("automatic-home",
            retryIf = { homePresenceRetry(activation, it) }) { if (++reads == 1) unknown else absent }
        assertEquals(2, reads)
        assertSame(absent, result)
    }

    @Test fun explicitAbsenceNeverWaitsForTheRetryLimit() = runBlocking {
        val absent = EnvironmentCheckOutcome(EnvironmentVerdict.NOT_INSTALLED, null, null,
            EnvironmentCheckTrigger.NO_STATE, "KSU_PROBE_NEGATIVE", "boot-current", 1)
        var reads = 0
        val activation = ModeRuntime.activation
        val result = BoundedPageRead<EnvironmentCheckOutcome?>(1_000).read("automatic-home",
            retryIf = { homePresenceRetry(activation, it) }) { reads++; absent }
        assertEquals(1, reads)
        assertSame(absent, result)
    }

    @Test fun automaticUnknownRetryStopsForRetiredActivationAndScopeChanges() {
        val unknown = EnvironmentCheckOutcome(EnvironmentVerdict.UNKNOWN, null, null,
            EnvironmentCheckTrigger.NO_STATE, "PROBE_FAILED:ULTRA_PROBE_SCOPE_CHANGED", "boot-current", 1)
        assertFalse(homePresenceRetry(ModeRuntime.activation, unknown))
        val retired = ModeActivation.Active(WorkMode.LITE, "old", ActivationSource.TEST_OVERRIDE,
            ModeState.MODE_A_ACTIVE, 1)
        assertFalse(homePresenceRetry(retired, unknown.copy(detail = "PROBE_FAILED:OTHER")))
    }

    @Test fun anExistingCarrierOrInFlightInstallKeepsAnUnavailableChannelUnknown() {
        val calls = mutableListOf<String>()
        val observed = UltraEnvironmentProbe.observeFreshIdentity({ true }, {
            calls += "query"; UltraRuntimeClient.ManagerOwnerIdentityResult(receipt(), null)
        }, installationKnown = { calls += "known"; true })
        assertEquals(listOf("query", "known"), calls)
        assertEquals(UltraEnvironmentProbe.State.Unknown, observed.state)
        assertTrue(observed.kernelChannelAbsent)
        assertFalse(observed.rootAvailable)
        assertFalse(observed.sdkChannelAvailable)
        assertEquals(EnvironmentVerdict.UNKNOWN, resolve(observed).first.verdict)
    }

    @Test fun installationObservationIsReadOnlyAfterTheActualAbsenceReceipt() {
        for (native in listOf(receipt("OK", 0, true), receipt("ERR_MODULE_TEST_CHANNEL", -19999),
            receipt("ERR_MODULE_NO_BOOT", -1))) {
            var reads = 0
            UltraEnvironmentProbe.observeFreshIdentity({ true }, {
                reads++; UltraRuntimeClient.ManagerOwnerIdentityResult(native, null)
            }, installationKnown = { error("An installation hint must not gate this SDK operation") })
            assertEquals(1, reads)
        }
    }

    @Test fun aScopeChangeDuringCarrierReadCannotPublishTheEarlierAbsence() {
        var current = true
        val observed = UltraEnvironmentProbe.observeFreshIdentity({ current }, {
            UltraRuntimeClient.ManagerOwnerIdentityResult(receipt(), null)
        }, installationKnown = { current = false; false })
        assertEquals(UltraEnvironmentProbe.State.Unknown, observed.state)
        assertFalse(observed.kernelChannelAbsent)
        assertEquals("ULTRA_PROBE_SCOPE_CHANGED", observed.detail)
    }

    @Test fun carrierReadFailuresAndCancellationPreserveTheirRealSemantics() {
        val observed = UltraEnvironmentProbe.observeFreshIdentity({ true }, {
            UltraRuntimeClient.ManagerOwnerIdentityResult(receipt(), null)
        }, installationKnown = { error("CARRIER_LOOKUP_FAILED") })
        assertEquals(UltraEnvironmentProbe.State.Unknown, observed.state)
        assertTrue(observed.detail!!.contains("CARRIER_LOOKUP_FAILED"))
        val cancelled = CancellationException("carrier cancelled")
        assertSame(cancelled, assertThrows(CancellationException::class.java) {
            UltraEnvironmentProbe.observeFreshIdentity({ true }, {
                UltraRuntimeClient.ManagerOwnerIdentityResult(receipt(), null)
            }, installationKnown = { throw cancelled })
        })
    }

    @Test fun contradictoryIdentityFieldsCannotEstablishAbsenceOrOwnerReadiness() {
        for (identity in listOf(owner, owner.copy(fullUid = owner.fullUid + 100000))) {
            val observed = observe(receipt(), identity)
            assertEquals(UltraEnvironmentProbe.State.Unknown, observed.state)
            assertNull(observed.managerOwnerIdentity)
            assertFalse(observed.kernelChannelAbsent)
            assertFalse(observed.rootAvailable)
        }
    }

    @Test fun aConfirmedAbsenceSurvivesRefreshAndAReadFailureWithoutFlicker() {
        val absent = state().copy(environmentConfirmedAbsent = true)
        val checking = absent.copy(environmentChecking = true, litePending = true).mergedOver(absent)
        assertTrue(checking.environmentConfirmedAbsent)
        assertFalse(checking.environmentUnknown)
        assertFalse(checking.environmentNeedsConfirmation)
        val failure = checking.afterEnvironmentProbeFailure(absent)
        assertTrue(failure.environmentConfirmedAbsent)
        assertFalse(failure.environmentUnknown)
        assertFalse(failure.environmentChecking)
        assertFalse(failure.litePending)
    }

    @Test fun automaticUnknownRetriesStopOnEveryTerminalLifecycleReceipt() {
        for (code in listOf("SCOPE_CHANGED", "IDENTITY_CHANGED", "OWNER_CHANGED", "SESSION_CLOSED",
            "QUARANTINED", "INTERRUPTED", "CANCELLED")) {
            val original = EnvironmentCheckOutcome(EnvironmentVerdict.UNKNOWN, null, null,
                EnvironmentCheckTrigger.NO_STATE, "PROBE_FAILED:$code:TIMEOUT", "boot-current", 1)
            assertFalse("$code must end this read instead of being retried for the embedded timeout",
                homePresenceRetry(ModeRuntime.activation, original))
        }
    }

    @Test fun materialHasNoManualEnvironmentCheckCardFallback() = noManualCardFallback("HomeMaterial.kt")
    @Test fun miuixHasNoManualEnvironmentCheckCardFallback() = noManualCardFallback("HomeMiuix.kt")

    private fun noManualCardFallback(name: String) {
        val text = File("src/main/java/com/maplesu/core/ui/screen/home/$name").readText()
        assertFalse("$name still sends an unknown card tap to manual confirmation",
            text.contains("state.environmentUnknown -> actions.onEnvironmentRetry()"))
        assertFalse("$name still asks the user to confirm environment",
            text.contains("state.environmentNeedsConfirmation"))
    }
}
