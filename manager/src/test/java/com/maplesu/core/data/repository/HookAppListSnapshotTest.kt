package com.maplesu.core.data.repository

import dev.maplesu.manager.runtime.authorization.ApplicationIdentity
import dev.maplesu.manager.runtime.authorization.AuthorizationSnapshot
import dev.maplesu.manager.runtime.authorization.StoredSuProfile
import dev.maplesu.manager.runtime.authorization.SuProfile
import dev.maplesu.manager.runtime.authorization.SuperuserTomb
import org.junit.Assert.*
import org.junit.Test

class HookAppListSnapshotTest {
    private fun identity(uid: Int = 10123, updated: Long = 2, installed: Long = 1) = ApplicationIdentity(
        uid, "example.$uid", listOf("example.$uid"), setOf("a".repeat(64)), installed, updated, "/data/app/$uid/base.apk",
    )
    private fun authority(enabled: Boolean = true) = AuthorizationSnapshot(
        enabled, listOf(identity(), identity(10456)).associateBy { it.uid },
    )

    @Test fun hundredsOfRowsUseOneAuthorityReadAndOnlyValidateGrantedIdentities() {
        var reads = 0
        val identities = mutableListOf<Int>()
        val list = HookAppListSnapshot.read({ reads++; authority() }) { identities += it; identity(it) }
        repeat(500) { list.isGranted("example.${10000 + it}", 10000 + it); list.isStale("example.${10000 + it}", 10000 + it) }
        assertEquals(1, reads)
        assertEquals(listOf(10123, 10456), identities)
        assertTrue(list.isGranted("example.10123", 10123))
        assertFalse(list.isStale("example.10123", 10123))
    }

    @Test fun aNewPageAlwaysReadsANewRevision() {
        var reads = 0
        val before = HookAppListSnapshot.read({ reads++; authority() }, ::identity)
        val after = HookAppListSnapshot.read({ reads++; AuthorizationSnapshot.empty() }, ::identity)
        assertTrue(before.isGranted("example.10123", 10123))
        assertFalse(after.isGranted("example.10123", 10123))
        assertEquals(2, reads)
    }

    @Test fun unavailableOrCorruptAuthorityNeverBecomesASuccessfulEmptyList() {
        for (authority in listOf(null, AuthorizationSnapshot.unreadable())) {
            val failure = runCatching { HookAppListSnapshot.read({ authority }) { error("No identity reads") } }
            assertTrue(failure.isFailure)
            assertTrue(failure.exceptionOrNull()?.message?.startsWith("HOOK_AUTHORITY_") == true)
        }
    }

    @Test fun failedSdkMirrorIsVisibleWhileTheAuthorityGrantIsRetained() {
        val snapshot = authority().copy(rev = 3, applied = listOf(
            dev.maplesu.manager.runtime.authorization.SuperuserApplied("ULTRA_ALLOWLIST", 3, 1000, false),
        ))
        val list = HookAppListSnapshot.read({ snapshot }, ::identity)
        assertTrue(list.isGranted("example.10123", 10123))
        assertTrue(list.pendingApply)
    }

    @Test fun masterSwitchDoesNotEraseStoredGrantsFromDisplay() {
        val list = HookAppListSnapshot.read({ authority(false) }, ::identity)
        assertTrue(list.isGranted("example.10123", 10123))
    }

    @Test fun tombstonesNeverResurrectARevokedGrant() {
        val tombs = listOf(SuperuserTomb(10123, "example.10123", 3, 10))
        val list = HookAppListSnapshot.read({ authority().copy(tombs = tombs) }) {
            check(it != 10123); identity(it)
        }
        assertFalse(list.isGranted("example.10123", 10123))
        assertFalse(list.isStale("example.10123", 10123))
    }

    @Test fun sameSignerUpdateKeepsInstalledUidGrant() {
        val list = HookAppListSnapshot.read({ authority() }) { identity(it, updated = 3) }
        assertTrue(list.isGranted("example.10123", 10123))
        assertFalse(list.isStale("example.10123", 10123))
    }

    @Test fun changedOrMissingIdentityStaysVisibleAsStaleRatherThanWired() {
        for (live in listOf(identity(updated = 3, installed = 2), null)) {
            val list = HookAppListSnapshot.read({ authority() }) { if (it == 10123) live else identity(it) }
            assertTrue(list.isStale("example.10123", 10123))
            assertFalse(list.isGranted("other.package", 10123))
            assertFalse(list.isStale("other.package", 10123))
        }
    }

    private fun custom(identity: ApplicationIdentity, allow: Boolean) = StoredSuProfile(identity,
        SuProfile.legacy(identity.packageName, identity.uid, allow).copy(
            rootUseDefault = false, rootTemplate = "saved-template", uid = 2000, gid = 2001,
            groups = listOf(1001, 1002), capabilities = listOf(1, 21), context = "u:r:shell:s0",
            namespace = 2, nonRootUseDefault = false, umountModules = false, flags = 0,
        ))

    @Test fun completeProfilesUseTheSameRevisionAndIncludeProfileOnlyIdentities() {
        val root = identity()
        val nonRoot = identity(110123)
        val stored = listOf(custom(root, true), custom(nonRoot, false)).associateBy { it.identity.uid }
        val snapshot = AuthorizationSnapshot(true, mapOf(root.uid to root), rev = 7,
            profiles = stored, profileRev = stored.keys.associateWith { 7L })
        var reads = 0
        val identityReads = mutableListOf<Int>()
        val list = HookAppListSnapshot.read({ reads++; snapshot }) {
            identityReads += it; if (it == root.uid) root else nonRoot
        }
        for (identity in listOf(root, nonRoot)) {
            val profile = list.profile(identity.packageName, identity.uid)
            assertEquals(identity.uid, profile.currentUid)
            assertEquals(identity == root, profile.allowSu)
            assertFalse(profile.rootUseDefault)
            assertEquals("saved-template", profile.rootTemplate)
            assertEquals(2000, profile.uid)
            assertEquals(2001, profile.gid)
            assertEquals(listOf(1001, 1002), profile.groups)
            assertEquals(listOf(1, 21), profile.capabilities)
            assertEquals("u:r:shell:s0", profile.context)
            assertEquals(2, profile.namespace)
            assertFalse(profile.nonRootUseDefault)
            assertFalse(profile.umountModules)
            assertEquals(0L, profile.flags)
            assertFalse(list.isStale(identity.packageName, identity.uid))
        }
        assertEquals(1, reads)
        assertEquals(listOf(root.uid, nonRoot.uid), identityReads)
    }

    @Test fun changedProfileOnlyInstallationKeepsItsSavedFieldsVisibleAsStale() {
        val saved = identity()
        val record = custom(saved, false)
        for (live in listOf(identity(installed = 2, updated = 3), null)) {
            val snapshot = AuthorizationSnapshot(true, emptyMap(), profiles = mapOf(saved.uid to record),
                profileRev = mapOf(saved.uid to 1L))
            val list = HookAppListSnapshot.read({ snapshot }) { live }
            assertFalse(list.profile(saved.packageName, saved.uid).nonRootUseDefault)
            assertTrue(list.isStale(saved.packageName, saved.uid))
            assertFalse(list.profile("other.package", saved.uid).allowSu)
            assertTrue(list.profile("other.package", saved.uid).nonRootUseDefault)
            assertFalse(list.isStale("other.package", saved.uid))
        }
    }

    @Test fun profileRevisionMismatchRemainsARealFailure() {
        val saved = identity()
        val record = custom(saved, false)
        for (snapshot in listOf(
            AuthorizationSnapshot(true, emptyMap(), profiles = mapOf(saved.uid to record)),
            AuthorizationSnapshot(true, emptyMap(), profileRev = mapOf(saved.uid to 1L)),
        )) {
            val list = HookAppListSnapshot.read({ snapshot }, ::identity)
            val failure = runCatching { list.profile(saved.packageName, saved.uid) }
            assertEquals("AUTH_STORE_PROFILE_MISSING", failure.exceptionOrNull()?.message)
        }
    }
}
