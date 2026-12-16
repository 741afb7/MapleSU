package com.maplesu.core.ui.screen.flash

/** Keep the exported log intact when stderr already contains the terminal receipt. */
internal fun flashLogText(log: String, result: String): String {
    if (result.isBlank()) return log
    val receipt = result.trimEnd('\r', '\n')
    if (log.trimEnd('\r', '\n').let { it == receipt || it.endsWith("\n$receipt") }) return log
    return log + (if (log.isEmpty() || log.endsWith("\n")) "" else "\n") +
        result + (if (result.endsWith("\n")) "" else "\n")
}
