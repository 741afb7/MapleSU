package dev.maplesu.manager.installer

import com.maplesu.core.ui.util.OperationErrorText
import org.junit.Assert.*
import org.junit.Test

class InstallerPreparationFailureTest {
    @Test fun preparationWrapperKeepsTheActualCause() {
        val error = IllegalStateException("INSTALLER_PREPARE_FAILED",
            IllegalStateException("INSTALLER_SOURCE_READ_FAILED"))
        assertEquals("INSTALLER_SOURCE_READ_FAILED", installerFailureDiagnostic(error))
    }

    @Test fun persistedPreparationCauseSurvivesBinderCauseLoss() {
        assertEquals("INSTALLER_UNPATCHED_SOURCE_UNAVAILABLE", installerFailureDiagnostic(
            IllegalStateException("INSTALLER_PREPARE_FAILED"), "INSTALLER_UNPATCHED_SOURCE_UNAVAILABLE"))
    }

    @Test fun eachInstallPhaseHasASpecificChineseReason() {
        val expected = mapOf(
            "PREPARE" to "准备安装失败", "SOURCE" to "读取修补源镜像失败",
            "PRODUCE" to "生成修补镜像失败", "VALIDATE" to "修补镜像核对失败",
            "BEFORE_COMMIT" to "准备写入分区失败", "COMMIT" to "提交分区写入失败")
        expected.forEach { (phase, label) ->
            val code = "INSTALLER_" + phase + "_FAILED"
            assertEquals(code, label, OperationErrorText.description(code))
            assertEquals("$label（原始码：$code）", OperationErrorText.localize(code))
        }
    }

    @Test fun terminalFailureIsNotAppendedTwiceToTheActualScreenLog() {
        val error = "镜像修补失败，请保存日志\nINSTALLER_PREPARE_FAILED"
        val log = "目标：boot\n$error\n"
        assertEquals(log, screenLog(log, error))
    }

    @Test fun missingTerminalFailureIsIncludedAndRealRepeatedEventsRemain() {
        val error = "INSTALLER_SOURCE_READ_FAILED"
        val log = "读取 boot\n读取 boot\n"
        assertEquals(2, screenLog(log,error).split("读取 boot").size-1)
        assertEquals(1, screenLog(log,error).split(error).size-1)
    }
}
