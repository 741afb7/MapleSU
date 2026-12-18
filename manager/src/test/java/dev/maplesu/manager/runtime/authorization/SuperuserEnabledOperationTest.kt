package dev.maplesu.manager.runtime.authorization

import kotlinx.coroutines.runBlocking
import org.junit.Assert.*
import org.junit.Test

class SuperuserEnabledOperationTest {
    private val pending = SuperuserControl.Result(true, 42, "SU_AUTH_APPLY_PENDING", pendingApply = true, detail = "errno=11 effects=4")
    private fun read(rev: Long = 42, enabled: Boolean = true) =
        SuperuserControl.SnapshotReadResult(AuthorizationSnapshot(enabled, emptyMap(), rev = rev))

    @Test fun pendingFinishesTheSameRevisionWithOneSubmissionAndRealReadback() = runBlocking {
        var submits = 0
        var reconciles = 0
        var reads = 0
        val result = SuperuserEnabledOperation.await({ submits++; pending }, { rev ->
            assertEquals(42L, rev)
            if (++reconciles == 1) pending else SuperuserControl.Result(true, rev)
        }, { reads++; read() }, true, { true }, {}, System.nanoTime() + 5_000_000_000L)
        assertTrue(result.succeeded)
        assertEquals(1, submits)
        assertEquals(2, reconciles)
        assertEquals(2, reads)
        assertTrue(result.detail.contains("errno=11 effects=4"))
    }

    @Test fun unknownSubmissionIsNotResubmittedOrMirrored() = runBlocking {
        val unknown = SuperuserControl.Result(false, 42, "COMMIT_UNKNOWN", pendingApply = true)
        val result = SuperuserEnabledOperation.await({ unknown }, { error("unknown replay") },
            { error("unknown read") }, true, { true }, {}, Long.MAX_VALUE)
        assertSame(unknown, result)
        assertFalse(result.rejectedBeforeSubmission)
    }

    @Test fun explicitUnsubmittedFailureCanRevertButCommittedPendingCannot() = runBlocking {
        val rejected = SuperuserControl.Result(false, code = "SU_AUTH_LOCK_INTERRUPTED", submissionPrevented = true)
        val result = SuperuserEnabledOperation.await({ rejected }, { error("reconcile") },
            { error("read") }, true, { true }, {}, Long.MAX_VALUE)
        assertTrue(result.rejectedBeforeSubmission)
        assertFalse(pending.rejectedBeforeSubmission)
    }

    @Test fun anotherRevisionStopsWithoutOverwritingTheNewDecision() = runBlocking {
        var reconciles = 0
        val result = SuperuserEnabledOperation.await({ pending }, { reconciles++; SuperuserControl.Result(true, 43) },
            { error("new revision read") }, true, { true }, {}, Long.MAX_VALUE)
        assertEquals("SU_AUTH_REVISION_CHANGED", result.code)
        assertTrue(result.pendingApply)
        assertEquals(42L, result.rev)
        assertEquals(1, reconciles)
    }

    @Test fun activationChangesAfterSubmissionStopContinuation() = runBlocking {
        var active = true
        val result = SuperuserEnabledOperation.await({ active = false; pending }, { error("old activation") },
            { error("old activation") }, true, { active }, {}, Long.MAX_VALUE)
        assertEquals("SU_AUTH_SCOPE_CHANGED", result.code)
        assertTrue(result.pendingApply)
    }

    @Test fun successStillRequiresSameRevisionActualValue() = runBlocking {
        val result = SuperuserEnabledOperation.await({ SuperuserControl.Result(true, 42) }, { error("extra mirror") },
            { read(enabled = false) }, true, { true }, {}, Long.MAX_VALUE)
        assertFalse(result.succeeded)
        assertEquals("SU_AUTH_REVISION_CHANGED", result.code)
    }

    @Test fun expiredContinuationRetainsCommittedReceiptAndNeverReplays() = runBlocking {
        var now = 0L
        val result = SuperuserEnabledOperation.await({ now = 2L; pending }, { error("expired continuation") },
            { error("read") }, true, { true }, {}, 1L, { now })
        assertTrue(result.pendingApply)
        assertFalse(result.rejectedBeforeSubmission)
    }
}
