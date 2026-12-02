package com.maplesu.core.ui.viewmodel

import dev.maplesu.manager.runtime.PageReadDeadline
import dev.maplesu.manager.workmode.WorkMode
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.withContext
import kotlinx.coroutines.withTimeout

internal const val SUPERUSER_PAGE_TIMEOUT_MILLIS = 10_000L

/** Loads through the repository with the current mode observation, including unresolved mode. */
internal class SuperuserStartupLoader(
    private val currentMode: () -> WorkMode?,
) {
    /** The caller's earlier deadline covers every stage of the actual repository load. */
    suspend fun load(
        load: suspend (WorkMode?) -> Unit,
    ): Boolean = withContext(PageReadDeadline.context(SUPERUSER_PAGE_TIMEOUT_MILLIS)) {
        val remaining = ((requireNotNull(PageReadDeadline.currentNanos()) - System.nanoTime()) / 1_000_000L)
            .coerceAtLeast(0L)
        withTimeout(remaining) {
            currentCoroutineContext().ensureActive()
            load(currentMode())
            currentCoroutineContext().ensureActive()
            true
        }
    }
}
