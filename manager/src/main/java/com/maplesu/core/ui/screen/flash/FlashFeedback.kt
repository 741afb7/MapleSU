package com.maplesu.core.ui.screen.flash

/** Keep the exported log intact when stderr already contains the terminal receipt. */
internal fun flashLogText(log: String, result: String): String {
    val receipt = result.trim()
    if (receipt.isEmpty() || log.trimEnd().let { it == receipt || it.endsWith("\n$receipt") }) return log
    return log + (if (log.isEmpty() || log.endsWith("\n")) "" else "\n") + receipt + "\n"
}
