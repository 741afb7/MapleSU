package com.maplesu.core.ui.navigation3
import top.yukonga.miuix.kmp.nav.core.NavKey
import com.maplesu.core.ui.screen.flash.FlashIt
sealed interface Route: NavKey {
 data object Main: Route
 data object Home: Route
 data object Install: Route
 data object Module: Route
 data object Settings: Route
 data object SuperUser: Route
 data class Flash(val flashIt: FlashIt): Route
 data class Recovery(val task: String): Route
}
