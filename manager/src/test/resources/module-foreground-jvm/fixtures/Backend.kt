package dev.maplesu.manager.modules
import android.content.Context
import java.util.concurrent.CountDownLatch
object Work {
    var entered = CountDownLatch(1)
    var release = CountDownLatch(0)
    @Volatile var failure = false
    @Volatile var rootCalls = 0
    @Volatile var prepared = 0
    @Volatile var cancelled = 0
}
class LiteScriptModuleBackend {
    data class BootTask(val id: String, val stage: String)
    fun prepareBootTasks(): List<BootTask> { Work.prepared++; return emptyList() }
    fun hasScheduledBootTasks() = false
    fun runBootTask(task: BootTask, out: (String) -> Unit, error: (String) -> Unit) = Unit
    fun abandonBootTask(task: BootTask) = Unit
    fun cancelBootTasks() { Work.cancelled++ }
    companion object { fun get(context: Context) = LiteScriptModuleBackend() }
}
object UltraModulePolicyRepository { fun prepareHook(context: Context) = Unit }
