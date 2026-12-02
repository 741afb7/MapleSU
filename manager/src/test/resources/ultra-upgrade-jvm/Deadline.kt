package dev.maplesu.manager.runtime

import java.util.concurrent.locks.ReentrantLock
import kotlin.concurrent.withLock

const val SU_AUTH_LOCK_DEADLINE_EXCEEDED = "SU_AUTH_LOCK_DEADLINE_EXCEEDED"
fun <T> ReentrantLock.withPageDeadline(onUnavailable: (String) -> T, block: () -> T): T = withLock(block)
object PageReadDeadline { fun context(timeout: Long) = kotlin.coroutines.EmptyCoroutineContext }
