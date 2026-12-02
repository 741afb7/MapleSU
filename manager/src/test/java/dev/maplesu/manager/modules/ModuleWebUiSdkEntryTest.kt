package dev.maplesu.manager.modules

import dev.maplesu.manager.modules.webui.HttpReadyProbe
import dev.maplesu.manager.modules.webui.HttpReadyResult
import dev.maplesu.manager.modules.webui.SdkOpenOutcome
import dev.maplesu.manager.modules.webui.SdkOpenRunner
import dev.maplesu.manager.modules.webui.WebUiCompatibilityCheck
import dev.maplesu.manager.modules.webui.WebUiFailureReason
import dev.maplesu.manager.modules.webui.WebUiGateVerdict
import dev.maplesu.manager.modules.webui.WebUiOpenCoordinator
import dev.maplesu.manager.modules.webui.WebUiOpenSpec
import dev.maplesu.manager.modules.webui.WebUiRoute
import kotlinx.coroutines.runBlocking
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Test

/** Exercises the launcher's real default callback without Android or SDK transport. */
class ModuleWebUiSdkEntryTest {
    private fun defaultGate(): WebUiCompatibilityCheck =
        ModuleWebUiLauncher::class.java.getDeclaredMethod("defaultCompatibilityCheck").let {
            it.isAccessible = true
            it.invoke(ModuleWebUiLauncher) as WebUiCompatibilityCheck
        }

    @Test
    fun defaultGateSubmitsTheExplicitRequestWithUnknownCompatibility() {
        val verdict = defaultGate().evaluate("module-with-no-catalog-record")

        assertFalse(verdict.blocked)
        assertNull(verdict.failure)
        assertEquals(WebUiGateVerdict.DECISION_UNKNOWN, verdict.decision)
        assertEquals(emptyList<String>(), verdict.reasonCodes)
        assertEquals("sdk=user_requested", verdict.detail)
    }

    @Test
    fun defaultGatePreservesSdkNotReadyAndAlreadyRunningResults() = runBlocking {
        for ((code, error, reason) in listOf(
            Triple(-19999, "SDK_RUNTIME_NOT_READY", WebUiFailureReason.SDK_REJECTED),
            Triple(-19918, "SERVER_RUNNING", WebUiFailureReason.ALREADY_RUNNING),
        )) {
            var calls = 0
            val coordinator = WebUiOpenCoordinator(
                sdkOpen = SdkOpenRunner {
                    calls++
                    SdkOpenOutcome(false, sdkError = error, sdkErrorCode = code)
                },
                probe = HttpReadyProbe { error("Failed SDK calls must not be probed") },
                gate = defaultGate(),
            )

            val result = coordinator.open(WebUiOpenSpec("sdk-entry", WebUiRoute.ULTRA_SDK))

            assertEquals(1, calls)
            assertEquals(reason, result.failure?.reason)
            assertEquals(error, result.failure?.detail)
        }
    }

    @Test
    fun defaultGatePreservesTheSdkExceptionClass() = runBlocking {
        val coordinator = WebUiOpenCoordinator(
            sdkOpen = SdkOpenRunner { throw IllegalStateException("native transport fixture") },
            probe = HttpReadyProbe { HttpReadyResult.readyAt(it) },
            gate = defaultGate(),
        )

        val result = coordinator.open(WebUiOpenSpec("sdk-exception", WebUiRoute.ULTRA_SDK))

        assertEquals(WebUiFailureReason.SDK_REJECTED, result.failure?.reason)
        assertEquals("IllegalStateException", result.failure?.detail)
    }
}
