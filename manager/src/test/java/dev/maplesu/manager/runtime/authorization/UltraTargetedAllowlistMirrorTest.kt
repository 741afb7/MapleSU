package dev.maplesu.manager.runtime.authorization

import dev.maplesu.manager.runtime.ultra.NativeReceipt
import dev.maplesu.manager.runtime.ultra.SuUidProfile
import dev.maplesu.manager.runtime.ultra.UltraAuthorizationAttempt
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test

class UltraTargetedAllowlistMirrorTest {
    private val shell = 2000
    private val target = 10553
    private val targetPackage = "dev.maplesu.acceptance.su.arm64"
    private fun identity(uid: Int) = ApplicationIdentity(uid,
        if (uid == shell) "com.android.shell" else targetPackage,
        listOf(if (uid == shell) "com.android.shell" else targetPackage), setOf("a".repeat(64)),
        1000L, 2000L, "/data/app/$uid/base.apk")
    private fun snapshot(allow: Boolean = true): AuthorizationSnapshot {
        val grants = linkedMapOf(shell to identity(shell))
        if (allow) grants[target] = identity(target)
        return AuthorizationSnapshot(true, grants, rev = 28,
            uidRev = mapOf(shell to 27L, target to if (allow) 28L else 26L),
            tombs = if (allow) emptyList() else listOf(SuperuserTomb(target, targetPackage, 28, 3000)))
    }
    private fun timeout() = UltraAuthorizationAttempt.from(NativeReceipt.parse(JSONObject()
        .put("schemaVersion",1).put("backend","maplesu_ultra").put("bridgeVersion",1)
        .put("operation","set_su_uid_profile").put("ok",false)
        .put("sdkError","ERR_READ_CHILD_ERRCODE").put("sdkErrorCode",-19914)
        .put("data", JSONObject().put("authorizationResult", JSONObject()
            .put("schemaVersion",1).put("operationResultAvailable",false).put("operation",1)
            .put("resultCode","-19914").put("diagnosticsComplete",false)
            .put("commitState",0).put("restoreState",0).put("deliveryState",0)
            .put("transport",JSONObject().put("status",4).put("errno",110)
                .put("childWaitStatus",0).put("valid",false)))).toString())!!)
    private inner class Port : UltraAllowlistPort {
        override val supportsUidProfiles = true
        var profiles: Map<Int, SuUidProfile>? = linkedMapOf(
            shell to SuUidProfile(shell, true, identity(shell).packageName),
            target to SuUidProfile(target, false, targetPackage))
        var rejectedUid: Int? = null
        var mutateTarget = true
        val writes = mutableListOf<SuUidProfile>()
        var reads = 0
        override fun beginIdentityRead(revision: Long) = revision == 28L
        override fun uidProfiles(): Map<Int, SuUidProfile>? { reads++; return profiles }
        override fun identity(uid: Int) = this@UltraTargetedAllowlistMirrorTest.identity(uid)
        override fun setAllowed(uid: Int, packageName: String, allowed: Boolean): UltraAuthorizationAttempt {
            val row = SuUidProfile(uid,allowed,packageName)
            writes += row
            if (uid == rejectedUid) return timeout()
            if (uid != target || mutateTarget) profiles = profiles.orEmpty() + (uid to row)
            return UltraAuthorizationAttempt.local().withReadback(true)
        }
        override fun packages(): Set<String>? = error("Unexpected package projection")
        override fun setAllowed(packageName: String, allowed: Boolean): UltraAuthorizationAttempt =
            error("Unexpected package write")
    }
    private fun mirror(port: Port) = UltraAllowlistMirror(port, targetUid = target)
    @Test fun changing10553DoesNotReplay2000BeforeTheTarget() {
        val port = Port().apply { rejectedUid = shell }
        val outcome = mirror(port).apply(snapshot())
        assertEquals("unrelated UID preceded explicit target", listOf(target), port.writes.map { it.uid })
        assertTrue(outcome.detail, outcome.ok)
        assertEquals(true, port.profiles?.get(target)?.allow)
        assertEquals(2,port.reads)
    }
    @Test fun sameAllowedProjectionStillMaterializesExplicitTarget() {
        val port = Port().apply {
            profiles = profiles.orEmpty() + (target to SuUidProfile(target,true,targetPackage))
        }
        assertTrue(mirror(port).apply(snapshot()).ok)
        assertEquals(listOf(SuUidProfile(target,true,targetPackage)),port.writes)
    }
    @Test fun explicitDenyEvenWhenAlreadyDeniedStillReachesTarget() {
        val port = Port()
        assertTrue(mirror(port).apply(snapshot(false)).ok)
        assertEquals(listOf(SuUidProfile(target,false,targetPackage)),port.writes)
    }
    @Test fun targetRevokeDoesNotRewriteTheUnrelatedGrant() {
        val port = Port().apply {
            profiles = profiles.orEmpty() + (target to SuUidProfile(target,true,targetPackage))
        }
        assertTrue(mirror(port).apply(snapshot(false)).ok)
        assertEquals(listOf(SuUidProfile(target,false,targetPackage)),port.writes)
        assertEquals(true,port.profiles?.get(shell)?.allow)
    }
    @Test fun targetUnknownNativeFailurePreservesReceiptWithoutReplay() {
        val port = Port().apply { rejectedUid = target }
        val outcome = mirror(port).apply(snapshot())
        assertFalse(outcome.ok)
        assertTrue(outcome.detail,outcome.detail.contains("SDK_UID_APPLY_FAILED:10553"))
        assertTrue(outcome.detail,outcome.detail.contains("sdk=ERR_READ_CHILD_ERRCODE code=-19914"))
        assertTrue(outcome.detail,outcome.detail.contains("errno=110"))
        assertTrue(outcome.detail,outcome.detail.contains("commitUnknown=true"))
        assertEquals(listOf(target),port.writes.map { it.uid })
    }
    @Test fun targetSuccessRequiresActualFinalReadback() {
        val port = Port().apply { mutateTarget = false }
        val outcome = mirror(port).apply(snapshot())
        assertFalse(outcome.ok)
        assertTrue(outcome.detail,outcome.detail.startsWith("SDK_UID_READBACK_MISMATCH"))
        assertEquals(listOf(target),port.writes.map { it.uid })
    }
    @Test fun unrelatedDriftDoesNotBlockTargetSubmissionOrBecomeWholeMirrorSuccess() {
        val port = Port().apply {
            profiles = profiles.orEmpty() + (shell to SuUidProfile(shell,false,identity(shell).packageName))
        }
        val outcome = mirror(port).apply(snapshot())
        assertEquals(listOf(target),port.writes.map { it.uid })
        assertEquals(true,port.profiles?.get(target)?.allow)
        assertFalse("unrelated authority debt was cleared",outcome.ok)
    }
}
