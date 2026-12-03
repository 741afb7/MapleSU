package dev.maplesu.manager.runtime.authorization

import org.junit.Assert.*
import org.junit.Test
import dev.maplesu.manager.runtime.ultra.NativeReceipt
import dev.maplesu.manager.runtime.ultra.SuUidProfile
import dev.maplesu.manager.runtime.ultra.UltraRuntimeClient

class ManagerProfilePendingIsolationTest {
    private val identity = ApplicationIdentity(10498, "dev.maplesu.manager", listOf("dev.maplesu.manager"),
        setOf("a".repeat(64)), 1000, 2000, "/fixture/manager.apk")
    private val other = ApplicationIdentity(10553, "fixture.other", listOf("fixture.other"),
        setOf("b".repeat(64)), 1000, 2000, "/fixture/other.apk")

    private fun pending(): AuthorizationSnapshot = AuthorizationSnapshot(
        enabled = true, grants = mapOf(identity.uid to identity, other.uid to other), rev = 28,
        uidRev = mapOf(identity.uid to 27L, other.uid to 28L), pendingApplyRev = 28,
        applied = listOf(SuperuserApplied("ULTRA_ALLOWLIST", 27, 1, true),
            SuperuserApplied("ULTRA_ALLOWLIST", 28, 2, false, "other-uid-apply-failed")))

    private fun current(allow: Boolean = true, name: String = identity.packageName,
                        ok: Boolean = true, current: () -> Boolean = { true }): ManagerAuthorizations.CurrentDeliveryRead =
        ManagerAuthorizations.CurrentDeliveryRead(UltraRuntimeClient.SuUidProfilesSnapshot(
            NativeReceipt(1, UltraRuntimeClient.BACKEND, 1, "get_su_uid_profiles", ok,
                if (ok) "OK" else "ERR_FIXTURE_TRANSPORT", if (ok) 0 else -19914,
                null, null, "original-uid-result"), listOf(SuUidProfile(identity.uid, allow, name))), current = current)

    private fun read(snapshot: AuthorizationSnapshot = pending(), proof: ManagerAuthorizations.CurrentDeliveryRead = current()) =
        ManagerAuthorizations.profileDetailed(snapshot, identity.packageName, identity, proof)

    private fun assertPending(snapshot: AuthorizationSnapshot, proof: ManagerAuthorizations.CurrentDeliveryRead = current()) {
        val result = read(snapshot, proof)
        assertEquals(false, result.deliveryConfirmed)
        assertNotNull(result.code)
    }

    @Test fun anotherUidPendingDoesNotInvalidateThisAppliedProfile() {
        val snapshot = pending()
        val result = read(snapshot)
        assertEquals(true, result.deliveryConfirmed)
        assertNull(result.code)
        assertTrue(result.profile!!.allowSu)
        assertTrue(snapshot.pendingApply())
        assertEquals(28L, snapshot.pendingApplyRev)
        assertEquals(false, snapshot.applied.last().ok)
    }

    @Test fun unchangedCustomProfileRetainsItsOwnCompleteApplication() {
        val profile = SuProfile.legacy(identity.packageName, identity.uid, true).copy(
            rootUseDefault = false, groups = listOf(1007), context = "u:r:fixture:s0")
        val snapshot = pending().copy(profiles = mapOf(identity.uid to StoredSuProfile(identity, profile)),
            profileRev = mapOf(identity.uid to 27L))
        val result = read(snapshot)
        assertEquals(profile, ManagerSuProfiles.fromNative(result.profile!!))
        assertEquals(true, result.deliveryConfirmed)
        assertNull(result.code)
        assertTrue(snapshot.pendingApply())
    }

    @Test fun otherUidRevokeOrProfileChangeKeepsThisProfileReadable() {
        val base = pending()
        for (snapshot in listOf(
            base.copy(uidRev = mapOf(identity.uid to 27L), tombs = listOf(SuperuserTomb(other.uid, other.packageName, 28, 2))),
            base.copy(uidRev = mapOf(identity.uid to 27L),
                profiles = mapOf(other.uid to StoredSuProfile(other, SuProfile.legacy(other.packageName, other.uid, true))),
                profileRev = mapOf(other.uid to 28L)))) {
            assertEquals(true, read(snapshot).deliveryConfirmed)
            assertNull(read(snapshot).code)
        }
    }

    @Test fun ownPendingDecisionRemainsPendingEvenWhenAllowMatches() {
        assertPending(pending().copy(uidRev = mapOf(identity.uid to 28L, other.uid to 28L)))
        val profile = SuProfile.legacy(identity.packageName, identity.uid, true)
        assertPending(pending().copy(profiles = mapOf(identity.uid to StoredSuProfile(identity, profile)),
            profileRev = mapOf(identity.uid to 28L)))
        assertPending(pending().copy(tombs = listOf(SuperuserTomb(identity.uid, identity.packageName, 28, 2))), current(false))
    }

    @Test fun unknownOwnRevisionDoesNotBorrowAnotherUidReceipt() {
        assertPending(pending().copy(uidRev = mapOf(other.uid to 28L)))
    }

    @Test fun missingFailedOrOlderCompleteWatermarkRemainsPending() {
        val base = pending()
        for (marks in listOf(base.applied.drop(1),
            listOf(base.applied[0].copy(ok = false), base.applied[1]),
            listOf(base.applied[0].copy(rev = 26), base.applied[1]),
            listOf(base.applied[0], base.applied[0].copy(ok = false), base.applied[1])))
            assertPending(base.copy(applied = marks))
    }

    @Test fun anotherBackendCannotConfirmThisSdkProfile() {
        assertPending(pending().copy(applied = pending().applied.map { it.copy(backend = "KSU_ALLOWLIST") }))
        assertPending(pending().copy(applied = listOf(pending().applied[0].copy(backend = "KSU_ALLOWLIST"), pending().applied[1])))
        assertPending(pending().copy(applied = listOf(pending().applied[0],
            pending().applied[0].copy(backend = "KSU_ALLOWLIST"), pending().applied[1])))
    }

    @Test fun switchAndUnattributedGlobalDecisionRemainPending() {
        assertPending(pending().copy(switchPending = true))
        assertPending(pending().copy(enabled = false))
        assertPending(pending().copy(uidRev = mapOf(identity.uid to 27L, other.uid to 26L)))
        assertPending(pending().copy(pendingApplyRev = 27))
    }

    @Test fun realSdkFailureOrMismatchedReadbackStillFails() {
        for (proof in listOf(current(false), current(name = "fixture.wrong"), current(ok = false)))
            assertPending(pending(), proof)
        assertEquals("ERR_FIXTURE_TRANSPORT", read(proof = current(ok = false)).code)
        assertTrue(read(proof = current(ok = false)).detail.contains("original-uid-result"))
    }

    @Test fun scopeChangePreservesOriginalFailure() {
        val result = read(proof = current(current = { false }))
        assertEquals(false, result.deliveryConfirmed)
        assertEquals("SU_AUTH_SCOPE_CHANGED", result.code)
    }
}
