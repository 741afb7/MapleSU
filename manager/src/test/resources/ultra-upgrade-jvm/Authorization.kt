package dev.maplesu.manager.runtime.authorization

import android.content.Context
import dev.maplesu.manager.runtime.ultra.NativeReceipt
import dev.maplesu.manager.runtime.ultra.UltraAuthorization

object SuperuserControl {
    fun initializeForInstallationIfAbsent(context: Context, scope: UltraAuthorization.Scope) = NativeReceipt("initialize")
    fun migrate(context: Context, scope: UltraAuthorization.Scope) = NativeReceipt("migrate")
}
