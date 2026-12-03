package dev.maplesu.manager.runtime.authorization

import java.io.File
import java.util.concurrent.CountDownLatch
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit
import java.util.concurrent.TimeoutException
import org.junit.Assert.*
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder

/** Startup ensures use the current locked authority and preserve interrupted switch commits. */
class SuperuserManagerEnsureTest {
    @Rule @JvmField val folder = TemporaryFolder()
    private val uid = 10123
    private fun identity() = ApplicationIdentity(uid, "dev.maplesu.manager", listOf("dev.maplesu.manager"),
        setOf("ab".repeat(32)), 1000, 2000, "/fixture/manager/base.apk")

    private class Store(private val delegate: FileSuperuserStorePort) : SuperuserStorePort {
        var saves = 0
        var beforeSave: (() -> Unit)? = null
        override fun load() = delegate.load()
        override fun save(state: SuperuserStoreState) {
            beforeSave?.invoke()
            delegate.save(state)
            saves++
        }
    }

    private fun bytes(directory: File) = directory.listFiles()!!.filter {
        it.isFile && it.name != SuperuserJournalStore.LOCK
    }.associate { it.name to it.readBytes().toList() }

    @Test fun ensureAfterAnInFlightRevokePreservesTheCommittedTombstone() {
        val directory = folder.newFolder("revoke")
        val path = File(directory, "authorizations.bin").toPath()
        FileAuthorizationStore(path).save(FileAuthorizationStore.State(true, emptyMap(), emptyMap()))
        val journalFile = File(directory, SuperuserJournalStore.FILE)
        SuperuserJournalStore.write(journalFile, SuperuserJournal.fresh())
        val store = Store(FileSuperuserStorePort(path))
        val transaction = SuperuserTransaction(directory, store, journalFile)
        val revokePrepared = CountDownLatch(1)
        val finishRevoke = CountDownLatch(1)
        val ensureStarted = CountDownLatch(1)
        store.beforeSave = {
            revokePrepared.countDown()
            check(finishRevoke.await(5, TimeUnit.SECONDS)) { "Revoke was not released" }
        }
        val workers = Executors.newFixedThreadPool(2)
        try {
            val revoke = workers.submit<SuperuserTransaction.Outcome> { transaction.revoke(uid, identity().packageName) }
            assertTrue("Revoke never prepared its tombstone", revokePrepared.await(5, TimeUnit.SECONDS))
            val ensure = workers.submit<SuperuserTransaction.Outcome> {
                ensureStarted.countDown()
                transaction.ensureManagerGrant(identity())
            }
            assertTrue(ensureStarted.await(5, TimeUnit.SECONDS))
            assertThrows(TimeoutException::class.java) { ensure.get(200, TimeUnit.MILLISECONDS) }
            finishRevoke.countDown()
            assertTrue(revoke.get(5, TimeUnit.SECONDS).ok)
            val result = ensure.get(5, TimeUnit.SECONDS)
            val after = AuthorizationsSnapshot.load(path, journalFile)
            assertFalse(result.ok)
            assertEquals(SuCodes.AUTH_NOT_GRANTED, result.code)
            assertEquals(1L, result.rev)
            assertEquals(1L, after.rev)
            assertTrue(after.revoked(uid))
            assertNull(after.grantOf(uid))
            assertEquals("Ensure must not write a second decision", 1, store.saves)
        } finally {
            finishRevoke.countDown()
            workers.shutdownNow()
            assertTrue(workers.awaitTermination(5, TimeUnit.SECONDS))
        }
    }

    @Test fun anAlreadyCurrentGrantIsAnExactDurableAndMirrorNoOp() {
        val directory = folder.newFolder("current")
        val path = File(directory, "authorizations.bin").toPath()
        FileAuthorizationStore(path).save(FileAuthorizationStore.State(true, emptyMap(), emptyMap()))
        val journalFile = File(directory, SuperuserJournalStore.FILE)
        var mirrors = 0
        val mirror = object : SuperuserMirror {
            override val backend = "FIXTURE"
            override fun apply(snapshot: AuthorizationSnapshot): MirrorOutcome {
                mirrors++
                return MirrorOutcome.success()
            }
        }
        val store = Store(FileSuperuserStorePort(path))
        val transaction = SuperuserTransaction(directory, store, journalFile, mirror)
        assertTrue(transaction.grant(identity()).ok)
        val before = bytes(directory)
        val saves = store.saves
        mirrors = 0
        val result = transaction.ensureManagerGrant(identity())
        assertTrue(result.ok)
        assertEquals(1L, result.rev)
        assertEquals("manager-grant-current", result.detail)
        assertEquals(before, bytes(directory))
        assertEquals(saves, store.saves)
        assertEquals(0, mirrors)
    }

    @Test fun allPendingSwitchCombinationsOnlyCompleteTheExistingJournalIntent() {
        for (target in listOf(false, true)) for (enabled in listOf(false, true)) {
            val directory = folder.newFolder("switch-$target-$enabled")
            val path = File(directory, "authorizations.bin").toPath()
            FileAuthorizationStore(path).save(FileAuthorizationStore.State(true, emptyMap(), emptyMap()))
            val journalFile = File(directory, SuperuserJournalStore.FILE)
            val store = Store(FileSuperuserStorePort(path))
            val transaction = SuperuserTransaction(directory, store, journalFile)
            assertTrue(transaction.grant(identity()).ok)
            val current = FileAuthorizationStore(path).load()
            FileAuthorizationStore(path).save(FileAuthorizationStore.State(enabled, current.grants, current.profiles))
            val prepared = SuperuserJournalStore.read(journalFile)!!.preparedSwitch(target)
            SuperuserJournalStore.write(journalFile, prepared)
            val before = path.toFile().readBytes()
            val saves = store.saves
            val result = transaction.ensureManagerGrant(identity())
            assertEquals(prepared.completedSwitch(), SuperuserJournalStore.read(journalFile))
            assertArrayEquals(before, path.toFile().readBytes())
            assertEquals("Recovery must never replay setEnabled", saves, store.saves)
            assertEquals(enabled, FileAuthorizationStore(path).load().enabled)
            assertEquals(2L, result.rev)
            assertEquals(enabled, result.ok)
            assertEquals(if (enabled) null else SuCodes.AUTH_DISABLED, result.code)
        }
    }
}
