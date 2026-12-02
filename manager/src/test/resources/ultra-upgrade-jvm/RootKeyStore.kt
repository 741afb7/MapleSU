package dev.maplesu.manager.modules
import android.content.Context
object UltraRootKeyStore {
    fun allowEnvironmentInstall(context: Context) {}
    fun clearLegacy(context: Context) { dev.maplesu.manager.runtime.ultra.Fixture.calls += "clear-legacy" }
    fun isSuspended(context: Context) = context.getSharedPreferences("maplesu-ultra", 0).getString("environmentRemoval", null) != null
    fun captureOwnerMarker(context: Context): () -> Boolean {
        val prefs = context.getSharedPreferences("maplesu-ultra", 0)
        val observed = prefs.values.toMap()
        return { observed == prefs.values }
    }
}
