package dev.maplesu.manager.modules

import com.maplesu.core.data.model.Module
import com.maplesu.core.data.repository.ModuleRepositoryImpl
import com.maplesu.core.ui.screen.module.*
import com.maplesu.core.ui.util.moduleMutationResult
import dev.maplesu.manager.modules.compat.*
import dev.maplesu.manager.runtime.ultra.*
import dev.maplesu.manager.ultra.model.MapleSuModInstalledItem
import dev.maplesu.manager.workmode.WorkMode
import kotlinx.coroutines.runBlocking
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test
import java.io.File

class ModuleMutationFlowTest {
    private val module = Module("maplesu:fixture", "Fixture", "MapleSU", "1", 1, "", true, false,
        false, "", false, false, false, null, null)
    private fun native(operation: String, data: JSONObject? = null) = NativeReceipt.parse(JSONObject()
        .put("backend", "maplesu_ultra").put("operation", operation).put("ok", true)
        .put("sdkError", "OK").put("sdkErrorCode", 0).put("data", data).toString())!!

    @Test fun realToggleReceiptSurvivesRouterRepositoryAndUiWithoutBooleanCollapse() = runBlocking {
        for (reboot in listOf<Boolean?>(null, false, true)) {
            var writes = 0
            val host = object : UltraModuleHost {
                override fun setModuleEnabled(id32: String, enabled: Boolean): NativeReceipt {
                    writes++; return native("set_module_enabled")
                }
                override fun moduleControl(id32: String): NativeReceipt {
                    if (reboot == null) error("READBACK_FAILED errno=5")
                    return native("get_module_control", JSONObject().put("id32", id32)
                        .put("enabled", false).put("needsReboot", reboot))
                }
                override fun environmentState(): NativeReceipt = error("preflight")
                override fun parseModuleDescriptor(zipPath: String): NativeReceipt = error("descriptor")
                override fun installModule(zipPath: String, devRunOnce: Boolean): NativeReceipt = error("install replay")
                override fun uninstallModule(id32: String): NativeReceipt = error("uninstall")
                override fun modules(): List<MapleSuModInstalledItem> = error("list inference")
                override fun openModuleWebUI(id32: String): NativeReceipt = error("webui")
            }
            val original = UltraModuleToggleTransaction(host).setEnabled("fixture", false)
            val receipt = original.moduleMutationResult()
            val port = object : ModuleOpsPort {
                override fun isAvailable() = true
                override fun listJson() = "[]"
                override fun toggle(id: String, enable: Boolean): Boolean = error("Boolean-only path")
                override fun toggleResult(id: String, enable: Boolean, current: () -> Boolean) = receipt
                override fun uninstall(id: String) = false
                override fun undoUninstall(id: String) = false
                override fun install(zip: File) = false
            }
            val repository = ModuleRepositoryImpl(mode = { WorkMode.LITE }, litePort = port)
            val result = repository.toggleModuleResult(module.id, false).getOrThrow()
            assertSame(receipt, result)
            assertEquals(original.toJson().toString(), result.receiptJson)
            assertEquals(original.operationId, result.operationId)
            assertEquals(reboot == null, result.pending)
            val ui = ModuleUiState(modules = listOf(module)).withModuleToggleRequest(module.id, false)
                .finishModuleToggle(module.id, result.succeeded, result.needsReboot, result.pending)
            assertFalse(ui.modules.single().enabled)
            assertEquals(reboot == true, ui.modules.single().needsReboot)
            assertEquals(1, writes)
        }
        Unit
    }
    @Test fun expiredRequestIsRejectedAtTheRealRepositoryDispatchWithoutANativeWrite() = runBlocking {
        var writes = 0
        val port = object : ModuleOpsPort {
            override fun isAvailable() = true
            override fun listJson() = "[]"
            override fun toggle(id: String, enable: Boolean): Boolean { writes++; return true }
            override fun uninstall(id: String): Boolean { writes++; return true }
            override fun undoUninstall(id: String): Boolean { writes++; return true }
            override fun install(zip: File) = false
        }
        val repository = ModuleRepositoryImpl(mode = { WorkMode.LITE }, litePort = port)
        val failure = runCatching { repository.toggleModuleResult(module.id, false) { false } }.exceptionOrNull()
        assertTrue(failure is kotlinx.coroutines.CancellationException)
        assertEquals(0, writes)
    }
}
