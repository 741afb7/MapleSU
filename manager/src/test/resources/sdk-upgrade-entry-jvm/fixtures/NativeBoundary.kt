package dev.maplesu.manager.runtime.ultra
object UltraRuntimeClient { const val BACKEND = "maplesu-ultra" }
data class SuExecResult(val output: String = "", val exitCode: Int = 0, val timedOut: Boolean = false,
 val failure: String? = null, val cleanupPending: Boolean = false, val cleanupFailure: String? = null)
object UltraInstalledIdentityProbe { fun normalizeSha(value: String?) = value?.trim()?.lowercase() }
