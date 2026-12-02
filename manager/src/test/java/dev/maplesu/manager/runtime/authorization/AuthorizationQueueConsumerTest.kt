package dev.maplesu.manager.runtime.authorization

import android.content.ContentResolver
import android.content.Context
import android.content.ContextWrapper
import android.content.pm.ApplicationInfo
import dev.maplesu.manager.runtime.PageReadDeadline
import dev.maplesu.manager.runtime.SU_AUTH_LOCK_DEADLINE_EXCEEDED
import java.io.File
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test
import sun.misc.Unsafe

class AuthorizationQueueConsumerTest {
    private class NoIoContext private constructor() : ContextWrapper(null) {
        var resolverCalls = 0
        var transportReads = 0
        override fun getContentResolver(): ContentResolver {
            resolverCalls++
            error("Queue rejection reached the session provider")
        }
        override fun getApplicationContext(): Context {
            transportReads++
            error("Queue rejection reached transport resolution")
        }
        override fun getApplicationInfo(): ApplicationInfo {
            transportReads++
            error("Queue rejection reached transport identity")
        }
    }

    private fun noIoContext(): NoIoContext {
        val unsafe = Unsafe::class.java.getDeclaredField("theUnsafe").apply { isAccessible = true }.get(null) as Unsafe
        return unsafe.allocateInstance(NoIoContext::class.java) as NoIoContext
    }

    private fun reject(name: String, call: (Context) -> SuperuserControl.Result) {
        val context = noIoContext()
        var value: SuperuserControl.Result? = null
        val error = runCatching {
            PageReadDeadline.onWorker(System.nanoTime() - 1) { value = call(context) }
        }.exceptionOrNull()
        System.getProperty("maplesu.lock.evidence")?.let { path ->
            File(path).apply { check(isDirectory || mkdirs()) }.resolve("$name.json").writeText(
                JSONObject().put("name", name).put("resolverCalls", context.resolverCalls)
                    .put("transportReads", context.transportReads).put("result", value?.toString() ?: JSONObject.NULL)
                    .put("exception", error?.toString() ?: JSONObject.NULL).toString(2))
        }
        if (error != null) throw AssertionError("Rejected operation continued into transport", error)
        assertEquals(SU_AUTH_LOCK_DEADLINE_EXCEEDED, value?.code)
        assertFalse(value!!.pendingApply)
        assertEquals(0L, value!!.rev)
        assertEquals(0, context.resolverCalls)
        assertEquals(0, context.transportReads)
    }

    @Test fun rejectedRevokeDoesNotDrainExistingSessions() = reject("queue-revoke") {
        SuperuserControl.revoke(it, 110123)
    }

    @Test fun rejectedDenyProfileDoesNotDrainExistingSessions() = reject("queue-profile-deny") {
        SuperuserControl.saveProfile(it, SuProfile.legacy("fixture.existing", 110123, false))
    }

    @Test fun rejectedGlobalDisableDoesNotReadOrDrainExistingState() = reject("queue-disable") {
        SuperuserControl.setEnabled(it, false)
    }

    @Test fun sdkQueueDecisionDoesNotReachTheSharedSessionDrainConsumer() = reject("queue-sdk-drain") {
        SuperuserControl.completeSessionRevocation(it, 110123,
            SuperuserControl.Result.failure(SU_AUTH_LOCK_DEADLINE_EXCEEDED))
    }

    @Test fun aGenuinelyUnknownSubmissionKeepsTheOriginalSessionDrain() {
        val context = noIoContext()
        val original = SuperuserControl.Result.failure(SuCodes.SU_TRANSPORT_UNAVAILABLE, "original transport detail")
        val result = SuperuserControl.completeSessionRevocation(context, 110123, original)
        assertEquals(1, context.resolverCalls)
        assertEquals(SuCodes.SU_TRANSPORT_UNAVAILABLE, result.code)
        assertTrue(result.pendingApply)
        assertTrue(result.detail.contains(original.detail))
        assertFalse(result.rejectedBeforeSubmission)
    }

    @Test fun anAlreadyCommittedDecisionKeepsItsRevisionAndPendingDrain() {
        val context = noIoContext()
        val original = SuperuserControl.Result(true, 42, SuCodes.SU_AUTH_APPLY_PENDING, true, "original mirror detail")
        val result = SuperuserControl.completeSessionRevocation(context, 110123, original)
        assertEquals(1, context.resolverCalls)
        assertTrue(result.ok)
        assertEquals(42L, result.rev)
        assertEquals(SuCodes.SU_AUTH_APPLY_PENDING, result.code)
        assertTrue(result.pendingApply)
        assertTrue(result.detail.contains(original.detail))
        assertFalse(result.rejectedBeforeSubmission)
    }
}
