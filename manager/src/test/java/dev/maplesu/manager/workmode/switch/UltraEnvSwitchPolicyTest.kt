package dev.maplesu.manager.workmode.switch

import dev.maplesu.manager.workmode.WorkMode
import dev.maplesu.manager.workmode.detect.UltraState
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * P0-1 第 2 项：Ultra 环境 × 双模式切换互操作策略矩阵 + 生命周期执行器（host）。
 *
 * 新语义（2026-11-01 / wave4）：
 * - A→B：RUNNING/FAULT/UNKNOWN/NOT_INSTALLED 全部 `Allowed`（写回 stock boot 即停 Ultra 内核）；
 * - B→A：缺 Ultra 资产不阻断，改走安装/修补流程（actions 仅说明性）；
 * - 旧 NO_KEY 观测按未知处理；实际根通道由 preflight 核实；
 * - `beforeSwitch` 不再调 `suspend()`；
 * - `afterVerified` 在真实模式验证和提交之后继续 SDK 授权协调，不读取缓存健康状态；
 *   最终结果仍由 facade 后续的真实 `reconcileAfterBoot` 决定。
 */
class UltraEnvSwitchPolicyTest {

    private fun code(decision: UltraSwitchDecision): String = when (decision) {
        is UltraSwitchDecision.Block -> decision.blocker.code
        is UltraSwitchDecision.MustSuspendUltraFirst -> decision.blocker.code
        is UltraSwitchDecision.MustPrepareUltraRestore -> decision.blocker.code
        is UltraSwitchDecision.Allowed -> ""
    }

    private fun actions(decision: UltraSwitchDecision): List<UltraSwitchAction> =
        (decision as? UltraSwitchDecision.Allowed)?.actions.orEmpty()

    // ------------------------------------------------------------------ 策略矩阵

    @Test
    fun aToBWithUltraRunningIsAllowedBecauseStockBootStopsPro() {
        val decision = UltraEnvSwitchPolicy.evaluate(WorkMode.LITE, WorkMode.KSU, UltraState.RUNNING)
        assertTrue("RUNNING 必须放行（写回 stock boot 即停 Ultra 内核）: $decision",
            decision is UltraSwitchDecision.Allowed)
        assertTrue(UltraSwitchAction.ULTRA_STOP_VIA_STOCK_BOOT in actions(decision))
    }

    @Test
    fun aToBWithUltraNotInstalledIsAllowed() {
        val decision = UltraEnvSwitchPolicy.evaluate(WorkMode.LITE, WorkMode.KSU, UltraState.NOT_INSTALLED)
        assertTrue(decision is UltraSwitchDecision.Allowed)
        assertTrue(actions(decision).isEmpty())
    }

    @Test
    fun aToBNeverBlocksOnFaultOrUnknown() {
        for (state in listOf(UltraState.FAULT, UltraState.UNKNOWN)) {
            val decision = UltraEnvSwitchPolicy.evaluate(WorkMode.LITE, WorkMode.KSU, state)
            assertTrue("$state 不得前置阻断（交给 preflight 实际失败）: $decision",
                decision is UltraSwitchDecision.Allowed)
        }
    }

    @Test
    fun retiredNoKeyObservationUsesTheUnknownPolicy() {
        val decision = UltraEnvSwitchPolicy.evaluate(WorkMode.LITE, WorkMode.KSU, UltraState.NO_KEY)
        assertEquals(UltraEnvSwitchPolicy.evaluate(WorkMode.LITE, WorkMode.KSU, UltraState.UNKNOWN), decision)
    }

    @Test
    fun bToAWithUltraRunningIsAllowedAndRequiresVerify() {
        val decision = UltraEnvSwitchPolicy.evaluate(WorkMode.KSU, WorkMode.LITE, UltraState.RUNNING)
        assertTrue(decision is UltraSwitchDecision.Allowed)
        assertTrue(UltraSwitchAction.RESTORE_ULTRA_AFTER_VERIFY in actions(decision))
    }

    @Test
    fun bToAWithoutUltraIsAllowedAndSchedulesRestore() {
        for (state in listOf(UltraState.NOT_INSTALLED, UltraState.FAULT, UltraState.UNKNOWN, UltraState.NO_KEY)) {
            val decision = UltraEnvSwitchPolicy.evaluate(WorkMode.KSU, WorkMode.LITE, state)
            assertTrue("$state 缺资产不得弹阻断，改走安装/修补流程: $decision",
                decision is UltraSwitchDecision.Allowed)
            assertTrue("$state", UltraSwitchAction.PREPARE_ULTRA_RESTORE_BEFORE_SWITCH in actions(decision))
            assertTrue("$state", UltraSwitchAction.RESTORE_ULTRA_AFTER_VERIFY in actions(decision))
        }
    }

    @Test
    fun bToAWithNoKeyPreparesFirstUltraCredential() {
        val decision = UltraEnvSwitchPolicy.evaluate(WorkMode.KSU, WorkMode.LITE, UltraState.NO_KEY)
        assertTrue(decision is UltraSwitchDecision.Allowed)
        assertTrue(UltraSwitchAction.PREPARE_ULTRA_RESTORE_BEFORE_SWITCH in actions(decision))
        assertTrue(UltraSwitchAction.RESTORE_ULTRA_AFTER_VERIFY in actions(decision))
    }

    @Test
    fun sameModeIsInvalidInput() {
        assertEquals(UltraSwitchCodes.ULTRA_INPUT_INVALID,
            code(UltraEnvSwitchPolicy.evaluate(WorkMode.LITE, WorkMode.LITE, UltraState.RUNNING)))
        assertEquals(UltraSwitchCodes.ULTRA_INPUT_INVALID,
            code(UltraEnvSwitchPolicy.evaluate(WorkMode.KSU, WorkMode.KSU, UltraState.NOT_INSTALLED)))
    }

    @Test
    fun allCrossModeObservationsDelegateToTheRealPreflight() {
        for ((from, to) in listOf(WorkMode.LITE to WorkMode.KSU, WorkMode.KSU to WorkMode.LITE)) {
            for (state in UltraState.entries) {
                assertTrue("$from→$to $state", UltraEnvSwitchPolicy.evaluate(from, to, state) is UltraSwitchDecision.Allowed)
            }
        }
    }

    @Test
    fun policyIsIndependentOfHiddenStateMatrix() {
        // Ultra 判定不读取隐藏（隐藏由 facade 的 HiddenSwitchCoordinator 单独追加阻断码）；
        // P0-1 后两者都不再对 Ultra 状态产生阻断。
        val aToBRunning = UltraEnvSwitchPolicy.evaluate(WorkMode.LITE, WorkMode.KSU, UltraState.RUNNING)
        val bToANotInstalled = UltraEnvSwitchPolicy.evaluate(WorkMode.KSU, WorkMode.LITE, UltraState.NOT_INSTALLED)
        assertTrue(aToBRunning is UltraSwitchDecision.Allowed)
        assertTrue(bToANotInstalled is UltraSwitchDecision.Allowed)
    }

    // ------------------------------------------------------------------ 执行器

    private class FakePort(var state: UltraState = UltraState.RUNNING) : UltraEnvironmentPort {
        var kernelRoot = false
        var stateReads = 0
        var rootReads = 0
        var componentReads = 0
        override fun kernelRootVerified(): Boolean { rootReads++; return kernelRoot }
        override fun componentFailure(): HookResult? {
            componentReads++
            return HookResult.failed("FIXTURE_COMPONENT_FAILURE", "cached observation")
        }
        var suspendResult: HookResult = HookResult.OK
        var restoreResult: HookResult = HookResult.OK
        val calls = mutableListOf<String>()
        override fun state(): UltraState { stateReads++; return state }
        override fun suspend(): HookResult {
            calls += "suspend"
            return suspendResult
        }
        override fun restore(): HookResult {
            calls += "restore"
            return restoreResult
        }
    }

    @Test
    fun beforeSwitchNeverCallsSuspendForAnyUltraState() {
        for (state in UltraState.entries) {
            val port = FakePort(state)
            val result = UltraEnvSwitchCoordinator(port).beforeSwitch(WorkMode.LITE, WorkMode.KSU)
            assertTrue("$state 不得再调 suspend(): ${port.calls}", port.calls.isEmpty())
            assertTrue("$state delegates to the real preflight: $result", result.ok)
        }
    }

    @Test
    fun beforeSwitchIgnoresUnsupportedSuspendPort() {
        // 生产实现恒返回 ULTRA_SUSPEND_UNSUPPORTED：修复前它会阻断 A→B，现在根本不会被调用。
        val port = object : UltraEnvironmentPort {
            override fun state() = UltraState.RUNNING
            override fun suspend() = HookResult.failed(UltraSwitchCodes.ULTRA_SUSPEND_UNSUPPORTED, "not wired")
            override fun restore() = HookResult.OK
        }
        val result = UltraEnvSwitchCoordinator(port).beforeSwitch(WorkMode.LITE, WorkMode.KSU)
        assertTrue("A→B 不得再被 suspend 未接线挡住: $result", result.ok)
        assertFalse(result.recoveryRequired)
    }

    @Test
    fun coordinatorAllowsAToBWithoutUltraAndSkipsSuspend() {
        val port = FakePort(UltraState.NOT_INSTALLED)
        val result = UltraEnvSwitchCoordinator(port).beforeSwitch(WorkMode.LITE, WorkMode.KSU)
        assertTrue(result.ok)
        assertTrue(port.calls.isEmpty())
    }

    @Test
    fun coordinatorAllowsBToAWithoutUltraAndDoesNotTouchPort() {
        for (state in listOf(UltraState.NOT_INSTALLED, UltraState.FAULT, UltraState.UNKNOWN)) {
            val port = FakePort(state)
            val result = UltraEnvSwitchCoordinator(port).beforeSwitch(WorkMode.KSU, WorkMode.LITE)
            assertTrue("$state 不得阻断反向切换: $result", result.ok)
            assertTrue("$state: ${port.calls}", port.calls.isEmpty())
        }
    }

    @Test
    fun afterVerifiedContinuesSdkReconciliationForEveryCachedState() {
        for (toMode in WorkMode.entries) {
            for (state in UltraState.entries) {
                val port = FakePort(state)
                val result = UltraEnvSwitchCoordinator(port).afterVerified(toMode)
                assertEquals("$toMode/$state must reach the later SDK reconciliation", UltraSwitchResult.OK, result)
                assertEquals("The cached observation stays diagnostic", state, port.state)
            }
        }
    }

    @Test
    fun afterVerifiedDoesNotReadCachedStateRootOrComponentHealth() {
        for (toMode in WorkMode.entries) {
            for (state in UltraState.entries) {
                for (root in listOf(false, true)) {
                    val port = FakePort(state).apply { kernelRoot = root }
                    UltraEnvSwitchCoordinator(port).afterVerified(toMode)
                    assertEquals("$toMode/$state/$root state reads", 0, port.stateReads)
                    assertEquals("$toMode/$state/$root root reads", 0, port.rootReads)
                    assertEquals("$toMode/$state/$root component reads", 0, port.componentReads)
                }
            }
        }
    }

    @Test
    fun afterVerifiedDoesNotRequestAnAdditionalProbe() {
        for (toMode in WorkMode.entries) {
            for (cached in UltraState.entries) {
                for (observed in UltraState.entries) {
                    var probes = 0
                    val port = FakePort(cached)
                    val result = UltraEnvSwitchCoordinator(port, freshProbe = { probes++; observed })
                        .afterVerified(toMode)
                    assertTrue("$toMode/$cached/$observed: $result", result.ok)
                    assertEquals("Post-verification probe duplicates the actual SDK result", 0, probes)
                    assertEquals(0, port.stateReads)
                }
            }
        }
    }

    @Test
    fun afterVerifiedDoesNotFallbackThroughAThrowingLegacyProbe() {
        for (toMode in WorkMode.entries) {
            var probes = 0
            val port = FakePort(UltraState.FAULT)
            val result = UltraEnvSwitchCoordinator(port, freshProbe = { probes++; error("fixture probe") })
                .afterVerified(toMode)
            assertTrue(result.ok)
            assertEquals(0, probes)
            assertEquals(0, port.stateReads)
        }
    }

    @Test
    fun afterVerifiedNeverReplaysSuspendOrRestore() {
        for (toMode in WorkMode.entries) {
            for (state in UltraState.entries) {
                val port = FakePort(state).apply {
                    suspendResult = HookResult.failed("ULTRA_SUSPEND_REJECTED", "denied")
                    restoreResult = HookResult.failed("ULTRA_RESTORE_REJECTED", "denied")
                }
                assertTrue(UltraEnvSwitchCoordinator(port).afterVerified(toMode).ok)
                assertTrue("$toMode/$state 不得调 suspend/restore: ${port.calls}", port.calls.isEmpty())
            }
        }
    }
}
