package dev.maplesu.manager.modules

import dev.maplesu.manager.runtime.ultra.*
import java.io.File
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder

class ModuleInstallObservationTest {
    @get:Rule val temporary = TemporaryFolder()
    private val id = "11111111-2222-4333-8444-555555555555"
    private val hash = "ab".repeat(32)
    private val windowsDirectorySync = System.getProperty("os.name").startsWith("Windows")
    private fun assertJournalWrite(result: Result<Unit>) {
        // Windows rejects opening a directory FileChannel; retain that real durability failure.
        if (windowsDirectorySync) assertTrue(result.exceptionOrNull() is java.nio.file.AccessDeniedException)
        else result.getOrThrow()
    }
    private fun receipt(known: Boolean) = UltraReceipt.of(id, "install_module",
        NativeReceipt.parse(JSONObject().put("backend", "maplesu_ultra").put("operation", "install_module")
            .put("ok", known).put("sdkError", if (known) "OK" else "COMMIT_UNKNOWN")
            .put("sdkErrorCode", if (known) 0 else -115)
            .put("data", JSONObject().put("installCommitted", known)).toString()),
        if (known) UltraPhase.HOST_COMMITTED_CATALOG_PENDING else UltraPhase.HOST_CALLED,
        UltraOutcome.NEEDS_RECONCILIATION, moduleId = "fixture", packageSha256 = hash)

    @Test fun exactOperationIdentityAndOriginalReceiptSurvivePageRecreation() {
        val file = File(temporary.root, "operations.jsonl")
        val original = receipt(false)
        assertJournalWrite(UltraOperationLog(file).appendDurably(original, "token"))
        val restored = journalInstallReceipt(UltraOperationLog(file).installEntry(id, hash)!!)
        assertEquals(original.toJson().toString(), restored.toJson().toString())
        assertEquals(UltraOutcome.NEEDS_RECONCILIATION, restored.outcome)
    }

    @Test fun onlyKnownHostCommitAndDurableCatalogCompletionFinishPending() {
        val file = File(temporary.root, "operations.jsonl")
        val original = receipt(true)
        val log = UltraOperationLog(file)
        assertJournalWrite(log.appendDurably(original, "token"))
        assertEquals(UltraOutcome.NEEDS_RECONCILIATION, journalInstallReceipt(log.installEntry(id, hash)!!).outcome)
        assertEquals(!windowsDirectorySync, log.markReconciled(id))
        val result = journalInstallReceipt(UltraOperationLog(file).installEntry(id, hash)!!)
        assertEquals(UltraOutcome.COMPLETED, result.outcome)
        assertEquals(UltraPhase.CATALOG_COMMITTED, result.phase)
        assertEquals(original.raw, result.raw)
        assertEquals(original.sdkErrorCode, result.sdkErrorCode)
    }

    @Test fun markerOrModulePresenceNeverConfirmsAnUnknownHostCommit() {
        val entry = receipt(false).toJson().put("reconciled", true)
        assertEquals(UltraOutcome.NEEDS_RECONCILIATION, journalInstallReceipt(entry).outcome)
    }

    @Test fun anotherPackageDigestCannotClaimTheOriginalOperation() {
        val file = File(temporary.root, "operations.jsonl")
        val log = UltraOperationLog(file)
        assertJournalWrite(log.appendDurably(receipt(true), "token"))
        val failure = runCatching { log.installEntry(id, "cd".repeat(32)) }.exceptionOrNull()
        assertEquals("MODULE_OPERATION_IDENTITY_CHANGED", failure?.message)
    }

    @Test fun unknownOperationRemainsUnknownWithoutCreatingAJournalOrInstall() {
        val file = File(temporary.root, "operations.jsonl")
        assertNull(UltraOperationLog(file).installEntry(id, hash))
        assertFalse(file.exists())
    }
}
