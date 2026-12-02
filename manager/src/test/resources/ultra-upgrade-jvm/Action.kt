package dev.maplesu.manager.runtime.ultra

import android.content.Context
import java.util.concurrent.locks.ReentrantLock
import kotlin.coroutines.CoroutineContext

internal val environmentUpgradeTransactionLock = ReentrantLock()
internal fun <T> environmentActionOnWorker(block: () -> T): T = block()
internal suspend fun <T> runUltraEnvironmentAction(deadline: CoroutineContext? = null, block: suspend () -> T): T = block()
internal const val ULTRA_ENVIRONMENT_ACTION_TIMEOUT_MILLIS = 10000L
class UltraInstallPreparationCancelled(val cancellation: java.util.concurrent.CancellationException) : RuntimeException()
object UltraAuthorization { class Scope(val client: UltraRuntimeClient, val current: () -> Boolean, val cacheCurrent: () -> Boolean) }
object UltraSelfWhitelist {
    fun onEnvironmentInstalled(context: Context, client: UltraRuntimeClient, current: () -> Boolean) = NativeReceipt("whitelist")
}
class UltraSuChannel { fun rootUid() = Fixture.rootUid }
object UltraSdkSession {
    fun bootstrap(context: Context, boot: String) {}
    fun current(context: Context): String? = null
    fun ensure(context: Context, session: String, current: () -> Boolean) {}
}
