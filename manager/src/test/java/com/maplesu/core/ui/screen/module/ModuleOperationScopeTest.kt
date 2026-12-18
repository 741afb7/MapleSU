package com.maplesu.core.ui.screen.module

import kotlinx.coroutines.*
import org.junit.Assert.*
import org.junit.Test

class ModuleOperationScopeTest {
    @Test fun queuedRequestsRecheckTheirOriginalLifetimeBeforeDispatch() = runBlocking {
        supervisorScope {
            for (changed in listOf("activation", "owner", "install-generation")) {
                val queue = PendingModuleOperations()
                val entered = CompletableDeferred<Unit>()
                val release = CompletableDeferred<Unit>()
                var current = true
                var writes = 0
                val first = async { queue.execute { entered.complete(Unit); release.await() } }
                entered.await()
                val second = async(start = CoroutineStart.UNDISPATCHED) {
                    runCatching { queue.execute({ current }) { writes++ } }
                }
                val third = async(start = CoroutineStart.UNDISPATCHED) {
                    runCatching { queue.execute({ current }) { writes++ } }
                }
                current = false
                release.complete(Unit)
                first.await()
                assertTrue(changed, second.await().exceptionOrNull() is CancellationException)
                assertTrue(changed, third.await().exceptionOrNull() is CancellationException)
                assertEquals(changed, 0, writes)
            }
        }
        Unit
    }
}
