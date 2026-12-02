package dev.maplesu.manager.workmode.ui

import dev.maplesu.manager.litehidden.HiddenCardPhase
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * 隐藏设置页 UI 状态的三态行为（纯 JVM）：
 *  - 只有**明确 ON** 才让整页消失（[LiteHiddenPageUi.hidden]）；
 *  - UNKNOWN 保留实际启用和解除入口；
 *  - 实际操作结果由后端回执决定。
 */
class LiteHiddenPageUiStatusTest {

    @Test
    fun offAllowsEnable() {
        val ui = LiteHiddenPageUi(status = LiteHiddenStatus.OFF)
        assertTrue("OFF 可开启", ui.enableButtonEnabled)
        assertFalse("OFF 不触发整页消失", ui.hidden)
    }

    @Test
    fun stateRefreshDoesNotBlockAnExplicitOperation() {
        val ui = LiteHiddenPageUi(status = LiteHiddenStatus.OFF, checkingState = true)
        assertTrue(ui.enableButtonEnabled)
        assertTrue(ui.copy(checkingState = false).enableButtonEnabled)
    }

    @Test
    fun unknownKeepsPageOpenAndAllowsEnable() {
        val ui = LiteHiddenPageUi(status = LiteHiddenStatus.UNKNOWN)
        assertFalse("UNKNOWN 不得让整页消失（否则用户看不到读取失败原因）", ui.hidden)
        assertTrue("未知观察允许实际操作", ui.enableButtonEnabled)
    }

    @Test
    fun onClosesPageAndDisablesEnable() {
        val ui = LiteHiddenPageUi(status = LiteHiddenStatus.ON, hidden = true)
        assertTrue("明确 ON 才让整页消失", ui.hidden)
        assertFalse(ui.enableButtonEnabled)
    }

    @Test
    fun enablingPhaseDisablesButtonEvenWhenOff() {
        val ui = LiteHiddenPageUi(status = LiteHiddenStatus.OFF, phase = HiddenCardPhase.ENABLING)
        assertFalse("执行中按钮必须禁用", ui.enableButtonEnabled)
    }

    @Test
    fun deactivateEntryRemainsAvailableWhenObservationIsUnknown() {
        assertTrue(
            LiteHiddenPageUi(status = LiteHiddenStatus.OFF, activeHost = "com.example.host").showDeactivate,
        )
        assertTrue(
            "未知观察保留解除入口",
            LiteHiddenPageUi(status = LiteHiddenStatus.UNKNOWN, activeHost = "com.example.host").showDeactivate,
        )
        assertFalse(
            LiteHiddenPageUi(status = LiteHiddenStatus.ON, activeHost = "com.example.host").showDeactivate,
        )
    }
}
