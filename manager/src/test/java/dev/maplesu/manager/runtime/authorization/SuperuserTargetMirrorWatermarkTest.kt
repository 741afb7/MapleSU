package dev.maplesu.manager.runtime.authorization
import org.junit.Assert.*
import org.junit.Test

class SuperuserTargetMirrorWatermarkTest {
    private val target = 10553
    private val backend = "ULTRA_ALLOWLIST"
    private fun mark(rev: Long, ok: Boolean, source: String = backend) = SuperuserApplied(source, rev, 1000, ok, "receipt-$rev-$ok")
    private fun snapshot() = AuthorizationSnapshot(true, emptyMap(), rev=28,
        uidRev=mapOf(target to 28L), applied=listOf(mark(27,true)), pendingApplyRev=28)
    private fun apply(snapshot: AuthorizationSnapshot, targetUid: Int? = target, decisionRev: Long=28,
                      result: MirrorOutcome=MirrorOutcome(true,"native target readback complete")) =
        SuperuserControl.targetMirrorWatermark(snapshot,backend,targetUid,decisionRev,result)
    @Test fun continuousSingleTargetCanAdvanceGlobalWatermark() {
        assertTrue(apply(snapshot()).ok)
    }
    @Test fun missingEarlierCompleteWatermarkPreservesGlobalDebt() {
        val outcome=apply(snapshot().copy(applied=emptyList()))
        assertFalse(outcome.ok)
        assertTrue(outcome.detail,outcome.detail.startsWith("SDK_UID_TARGET_APPLIED_GLOBAL_PENDING:10553"))
    }
    @Test fun previousUnknownOrFailedWatermarkPreservesGlobalDebt() {
        assertFalse(apply(snapshot().copy(applied=listOf(mark(27,false)))).ok)
        assertFalse(apply(snapshot().copy(applied=listOf(mark(26,true)))).ok)
    }
    @Test fun anotherBackendMarkDoesNotCoverThisBackend() {
        assertFalse(apply(snapshot().copy(applied=listOf(mark(27,true,"KSU_ALLOWLIST")))).ok)
    }
    @Test fun retryOfSameSavedDecisionCanUsePriorCompleteWatermarkWithoutNewGrant() {
        val retried=snapshot().copy(profileRev=mapOf(target to 28L),
            applied=listOf(mark(27,true),mark(28,false)))
        assertTrue("same decision retry still pending despite prior complete revision",apply(retried).ok)
        assertEquals(28L,retried.rev)
        assertEquals(28L,retried.profileRev[target])
    }
    @Test fun scopeRevisionAndGlobalSwitchFactsStayPending() {
        assertFalse(apply(snapshot().copy(rev=29),decisionRev=28).ok)
        assertFalse(apply(snapshot().copy(switchPending=true)).ok)
        assertFalse(apply(snapshot().copy(pendingApplyRev=27)).ok)
        assertFalse(apply(snapshot().copy(uidRev=mapOf(target to 27L))).ok)
    }
    @Test fun tombstoneRevisionCoversAnExplicitTargetRevoke() {
        assertTrue(apply(snapshot().copy(uidRev=mapOf(target to 26L),
            tombs=listOf(SuperuserTomb(target,"target",28,1000)))).ok)
    }
    @Test fun failedNativeReceiptIsReturnedUnchanged() {
        val native=MirrorOutcome(false,"SDK_UID_APPLY_FAILED:10553 sdk=ERR_READ_CHILD_ERRCODE code=-19914 errno=110")
        assertSame(native,apply(snapshot(),result=native))
    }
    @Test fun fullReconcilePreservesExistingReceiptSemantics() {
        val full=MirrorOutcome(true,"full snapshot readback complete")
        assertSame(full,apply(snapshot().copy(applied=emptyList()),targetUid=null,result=full))
    }
}
