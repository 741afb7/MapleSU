package dev.maplesu.manager.modules

import android.content.ContentResolver
import android.content.ContextWrapper
import dev.maplesu.manager.ModuleArchiveInspector
import java.io.File
import java.security.MessageDigest
import java.util.Properties
import java.util.zip.ZipEntry
import java.util.zip.ZipOutputStream
import org.json.JSONArray
import org.junit.Assert.*
import org.junit.Assume.assumeTrue
import org.junit.Before
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import sun.misc.Unsafe

/** Real backend -> Root snapshot/marker boundary -> private catalog -> page inventory. */
class ScriptModuleUninstallReconciliationTest {
    @get:Rule val temporary = TemporaryFolder()
    private val type = LiteScriptModuleBackend::class.java
    private val unsafe = Unsafe::class.java.getDeclaredField("theUnsafe").apply { isAccessible = true }
        .get(null) as Unsafe
    private class TestContext private constructor() : ContextWrapper(null) {
        override fun getContentResolver(): ContentResolver = error("No framework boot counter on the host")
    }

    @Before fun requireLinuxFilesystem() {
        // Directory fsync and /proc boot_id are the actual Linux/Android contracts.
        assumeTrue(File("/proc/sys/kernel/random/boot_id").isFile)
    }

    private inner class Fixture {
        val catalog = ModuleCatalog(temporary.newFolder())
        val receipts = temporary.newFolder()
        val revisions = temporary.newFolder()
        val earlyRevisions = temporary.newFolder()
        val archive = temporary.newFile("${System.nanoTime()}.zip").apply {
            ZipOutputStream(outputStream()).use { zip ->
                zip.putNextEntry(ZipEntry("module.prop"))
                zip.write("id=uninstall_fixture\nname=Uninstall fixture\nversionCode=1\n".toByteArray())
                zip.closeEntry()
            }
        }
        val report = ModuleArchiveInspector.inspect(archive)
        var entry = catalog.commit(catalog.stage(archive, report.type, report.sha256).token)
        val key = MessageDigest.getInstance("SHA-256").digest(
            "${report.type}\n${report.id}\n${report.sha256}".toByteArray()).joinToString("") { "%02x".format(it.toInt() and 255) }
        val receipt = File(receipts, "$key.properties")
        var present = true
        var removed = false
        var pending = false
        var readCode = 0
        var readOutput: String? = null
        val writes = mutableListOf<String>()
        val boot = "00000000-0000-0000-0000-000000000001"

        init { LiteModuleRuntimeState(boot).save(receipt) }

        fun backend(): LiteScriptModuleBackend {
            val backend = unsafe.allocateInstance(type) as LiteScriptModuleBackend
            fun field(name: String, value: Any) = type.getDeclaredField(name).apply { isAccessible = true }.set(backend, value)
            field("context", unsafe.allocateInstance(TestContext::class.java))
            field("catalog", catalog)
            field("receipts", receipts)
            field("revisions", revisions)
            field("earlyRevisions", earlyRevisions)
            field("diskEntries", emptyMap<String, Any>())
            field("rootSnapshot", emptyMap<String, RootModuleTree.Snapshot>())
            field("inventoryReadAt", Long.MIN_VALUE)
            field("rootTrees", RootModuleTree(ModuleScriptRunner { script ->
                if (script.contains("MAPLESU_SNAPSHOT_OK")) {
                    val rows = buildString {
                        if (present) {
                            append("D\tuninstall_fixture\nI\tuninstall_fixture\t1:300\n")
                            append("R\tuninstall_fixture\t$key\nF\tuninstall_fixture\tmodule.prop\n")
                            if (removed) append("F\tuninstall_fixture\tremove\n")
                        }
                        if (pending) append("PD\tuninstall_fixture\nPR\tuninstall_fixture\t$key\n")
                        append("MAPLESU_SNAPSHOT_OK\n")
                    }
                    ModuleScriptOutput(readCode, readOutput ?: rows, if (readCode == 0) "" else "ROOT_READ_FAILED")
                } else {
                    writes += script
                    if (script.contains(": > 'remove'")) removed = true
                    if (script.contains("rm -f -- 'remove'")) removed = false
                    ModuleScriptOutput(0)
                }
            }))
            return backend
        }

        fun boundRemoval(token: String = entry.revisionToken) {
            LiteModuleRuntimeState(boot, remove = true, removeRequestedBootId = boot).save(receipt)
            val values = Properties().apply { receipt.inputStream().use { load(it) } }
            values.setProperty("removalCatalogToken", token)
            receipt.outputStream().use { values.store(it, null) }
        }

        fun rows(backend: LiteScriptModuleBackend = backend()) = JSONArray(backend.listJson())
    }

    @Test fun realRemovalMarkerBindsTheCatalogInstallationAndSdkPruneSettlesItsPage() {
        val f = Fixture()
        assertTrue(f.backend().markRemove(f.report.id, true))
        assertTrue("A real remove marker was committed", f.removed)
        val values = Properties().apply { f.receipt.inputStream().use { load(it) } }
        assertEquals("The removal must name this installation, not only its ZIP", f.entry.revisionToken,
            values.getProperty("removalCatalogToken"))
        f.present = false // SDK boot prune has already removed the executable tree.
        f.writes.clear()
        assertEquals("The removed module must not reappear as a disabled stored card", 0, f.rows().length())
        assertNull(f.catalog.get(f.report.type, f.report.id))
        assertFalse(f.entry.archive.exists())
        assertTrue("Keep the original mutation receipt", f.receipt.isFile)
        assertTrue("Do not replay uninstall.sh, root removal or an SDK commit", f.writes.isEmpty())
    }

    @Test fun matchingCommittedRemovalSettlesAfterAProcessRestartWithoutReplayingScripts() {
        val f = Fixture().apply { boundRemoval(); present = false }
        assertEquals(0, f.rows().length())
        assertTrue(f.catalog.list().isEmpty())
        assertTrue(f.writes.isEmpty())
    }

    @Test fun explicitRemovalOfAStoredArchiveNeedsNoMissingTreeOwnershipOrRootMutation() {
        val f = Fixture().apply { present = false }
        assertEquals("stored", f.rows().getJSONObject(0).getString("runtimeStatus"))
        assertTrue(f.backend().markRemove(f.report.id, true))
        assertEquals(0, f.rows().length())
        assertTrue(f.writes.isEmpty())
    }

    @Test fun archiveOnlyAndCancelledRemovalAreNotInferredToBeCompletedUninstalls() {
        val f = Fixture().apply { present = false }
        assertEquals(1, f.rows().length())
        f.boundRemoval()
        val values = Properties().apply { f.receipt.inputStream().use { load(it) } }
        values.setProperty("remove", "false")
        f.receipt.outputStream().use { values.store(it, null) }
        assertEquals(1, f.rows().length())
        assertTrue(f.entry.archive.isFile)
    }

    @Test fun aPendingUpdateIsNotDiscardedWhenTheLiveTreeIsAbsent() {
        val f = Fixture().apply { boundRemoval(); present = false; pending = true }
        assertEquals(1, f.rows().length())
        assertTrue(f.entry.archive.isFile)
    }

    @Test fun oldRemovalNeverClearsAReinstalledCopyOfTheSameZip() {
        val f = Fixture().apply { boundRemoval(); present = false }
        val old = f.entry.revisionToken
        f.entry = f.catalog.commit(f.catalog.stage(f.archive, f.report.type, f.report.sha256).token)
        assertNotEquals(old, f.entry.revisionToken)
        assertEquals(1, f.rows().length())
        assertTrue(f.entry.archive.isFile)
    }

    @Test fun failedOrIncompleteRootReadIsNotAProofOfRemoval() {
        val f = Fixture().apply { boundRemoval(); present = false }
        for ((code, output) in listOf(1 to "", 0 to "partial")) {
            f.readCode = code; f.readOutput = output
            assertThrows(IllegalStateException::class.java) { f.rows() }
            assertNotNull(f.catalog.get(f.report.type, f.report.id))
            assertTrue(f.entry.archive.isFile)
        }
    }

    @Test fun explicitRemovalAfterPruneCompletesTheSameEntryWithoutAListRefreshFirst() {
        val f = Fixture().apply { boundRemoval(); present = false }
        assertTrue(f.backend().markRemove(f.report.id, true))
        assertNull(f.catalog.get(f.report.type, f.report.id))
        assertTrue(f.writes.isEmpty())
    }

    @Test fun liveTreeAndNonDirectoryPathsAreNeverAutomaticallyPrunedFromTheCatalog() {
        val f = Fixture().apply { boundRemoval() }
        assertEquals(1, f.rows().length())
        f.present = false
        for (row in listOf("E", "L", "PE", "PL")) {
            val value = if (row.endsWith("L")) "\t/missing-target" else ""
            f.readOutput = "$row\tuninstall_fixture$value\nMAPLESU_SNAPSHOT_OK\n"
            assertEquals("A $row path is not a missing executable tree", 1, f.rows().length())
            assertNotNull(f.catalog.get(f.report.type, f.report.id))
            assertTrue(f.writes.isEmpty())
        }
    }

    @Test fun oldUnboundReceiptNeedsAnExplicitRemoveAndNeverDeletesAnArchiveByInference() {
        val f = Fixture().apply { present = false }
        LiteModuleRuntimeState(f.boot, remove = true, removeRequestedBootId = f.boot).save(f.receipt)
        assertEquals(1, f.rows().length())
        assertTrue(f.backend().markRemove(f.report.id, true))
        assertEquals(0, f.rows().length())
        assertTrue(f.writes.isEmpty())
    }

    @Test fun actualCancelClearsTheInstallationTokenAndSurvivesLaterTreeAbsence() {
        val f = Fixture()
        val backend = f.backend()
        assertTrue(backend.markRemove(f.report.id, true))
        assertEquals(f.entry.revisionToken, LiteModuleRuntimeState.read(f.receipt).removalCatalogToken)
        assertTrue(backend.markRemove(f.report.id, false))
        val saved = LiteModuleRuntimeState.read(f.receipt)
        assertFalse(saved.remove)
        assertNull(saved.removalCatalogToken)
        f.present = false
        assertEquals(1, f.rows().length())
    }

}
