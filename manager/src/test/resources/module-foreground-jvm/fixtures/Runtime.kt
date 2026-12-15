package dev.maplesu.manager.runtime
import android.content.Context
import dev.maplesu.manager.modules.Work
import kotlin.coroutines.EmptyCoroutineContext
object PageReadDeadline { fun context(timeoutMillis: Long) = EmptyCoroutineContext }
object RootExec {
    data class Reply(val ok: Boolean = true, val output: String = "0", val backend: String = "fixture", val code: Int = 0, val detail: String = "")
    suspend fun execute(context: Context, command: String): Reply {
        Work.rootCalls++
        Work.entered.countDown()
        Work.release.await()
        if (Work.failure) error("fixture preparation failed")
        return Reply()
    }
}
