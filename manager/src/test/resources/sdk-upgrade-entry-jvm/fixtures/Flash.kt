package com.maplesu.core.ui.screen.flash
sealed interface FlashIt {
 data class FlashModules(val uris: List<Any>): FlashIt
 data object FlashBoot: FlashIt
 data object DownloadBoot: FlashIt
}
