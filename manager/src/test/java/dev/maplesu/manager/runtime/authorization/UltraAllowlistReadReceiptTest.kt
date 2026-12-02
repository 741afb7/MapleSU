package dev.maplesu.manager.runtime.authorization

import dev.maplesu.manager.runtime.ultra.NativeReceipt
import dev.maplesu.manager.runtime.ultra.SuUidProfile
import dev.maplesu.manager.runtime.ultra.UltraAuthorizationAttempt
import dev.maplesu.manager.runtime.ultra.UltraRuntimeClient
import dev.maplesu.manager.workmode.superuser.SuperuserMirrors
import java.util.concurrent.Callable
import java.util.concurrent.CyclicBarrier
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicInteger
import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test

/** The complete mirror and actual Android wiring execute; no shared last-read slot is used. */
class UltraAllowlistReadReceiptTest {
    private val uid = 10123
    private val name = "com.example.host"
    private fun identity() = ApplicationIdentity(uid, name, listOf(name), setOf("a".repeat(64)),
        1000, 2000, "/data/app/host/base.apk")
    private fun authority() = AuthorizationSnapshot(true, mapOf(uid to identity()), rev = 4,
        uidRev = mapOf(uid to 4L))

    private fun receipt(status: Int = -11, code: Int = -19999): NativeReceipt {
        val read = JSONObject().put("schemaVersion", 1).put("operationResultAvailable", true)
            .put("resultCode", code.toString()).put("primaryPhase", 5).put("primaryErrno", 0)
            .put("authMode", 3).put("recordCount", 0)
            .put("transport", JSONObject().put("status", 1).put("errno", 0)
                .put("childWaitStatus", 0).put("valid", true))
        for (step in listOf("root", "read", "close")) read.put(step,
            JSONObject().put("code", if (step == "read") code.toString() else "0")
                .put("systemErrno", 0).put("completed", true).put("raw", "PRIVATE_STEP"))
        read.put("readback", JSONObject().put("code", code.toString()).put("systemErrno", 0)
            .put("phase", 5).put("capabilities", "253943").put("revision", "0")
            .put("count", 0).put("schema", 0)
            .put("management", JSONObject().put("command", 23).put("status", status)
                .put("result", "0").put("effects", 0).put("completed", true)
                .put("hasHandle", false).put("handle", "PRIVATE_HANDLE")))
        return NativeReceipt(1, UltraRuntimeClient.BACKEND, 1, "get_su_uid_profiles", false,
            "ERR_MODULE_TEST_CHANNEL", code, "PRIVATE_REASON",
            JSONObject().put("uidReadResult", read).put("command", "PRIVATE_COMMAND"), "PRIVATE_RAW")
    }

    private fun writeAttempt(): UltraAuthorizationAttempt {
        val result = JSONObject().put("schemaVersion", 1).put("operationResultAvailable", true)
            .put("operation", 1).put("resultCode", "0").put("primaryErrorCode", "0")
            .put("primaryPhase", 0).put("diagnosticsComplete", true).put("commitState", 2)
            .put("restoreState", 1).put("deliveryState", 2).put("recoveryCount", 0)
            .put("recoveryTotal", 0).put("recovery", JSONArray())
            .put("transport", JSONObject().put("status", 1).put("errno", 0)
                .put("childWaitStatus", 0).put("valid", true))
        return UltraAuthorizationAttempt.from(NativeReceipt(1, UltraRuntimeClient.BACKEND, 1,
            "set_su_uid_profile", true, "OK", 0, "PRIVATE_WRITE_REASON",
            JSONObject().put("authorizationResult", result), "PRIVATE_WRITE_RAW")).withReadback(true)
    }

    private class Port(vararg reads: UltraAllowlistUidRead) : UltraAllowlistPort {
        private val results = reads.toList()
        override val supportsUidProfiles = true
        var readCount = 0
        var reconciliationCount = 0
        var reconcile = false
        var reconcileFinished: () -> Unit = {}
        var identities: Map<Int, ApplicationIdentity> = emptyMap()
        var write = UltraAuthorizationAttempt.local().withReadback(true)
        val writes = mutableListOf<SuUidProfile>()
        private fun next(): UltraAllowlistUidRead = results[readCount++]
        override fun uidProfiles(): Map<Int, SuUidProfile>? = next().profiles
        override fun uidProfilesRead(): UltraAllowlistUidRead = next()
        override fun reconcileUidMapping(): Boolean {
            reconciliationCount++
            reconcileFinished()
            return reconcile
        }
        override fun identity(uid: Int): ApplicationIdentity? = identities[uid]
        override fun setAllowed(uid: Int, packageName: String, allowed: Boolean): UltraAuthorizationAttempt {
            writes += SuUidProfile(uid, allowed, packageName)
            return write
        }
        override fun packages(): Set<String> = error("Unexpected legacy list")
        override fun setAllowed(packageName: String, allowed: Boolean): UltraAuthorizationAttempt =
            error("Unexpected legacy write")
    }

    private fun assertReadFailure(result: MirrorOutcome, status: Int, code: Int = -19999) {
        assertFalse(result.ok)
        for (value in listOf("readReceipt=[", "code=$code", "uidRead=true", "phase=5",
                "readCode=$code", "readbackPhase=5", "capabilities=253943", "managementCommand=23",
                "managementStatus=$status", "managementCompleted=true", "rootCode=0", "closeCode=0"))
            assertTrue("Missing $value: ${result.detail}", result.detail.contains(value))
        assertFalse(result.detail, result.detail.contains("PRIVATE"))
    }

    @Test fun initialEagainRetainsTheSameTypedReadWithoutGrantOrAnotherMirrorRead() {
        val original = receipt()
        val port = Port(UltraAllowlistUidRead(null, original))
        val result = UltraAllowlistMirror(port).apply(authority())
        assertTrue(result.detail, result.detail.startsWith("SDK_UID_LIST_UNREADABLE "))
        assertReadFailure(result, -11)
        assertEquals(1, port.readCount)
        assertEquals(1, port.reconciliationCount)
        assertTrue(port.writes.isEmpty())
    }

    @Test fun failedReadAfterExistingReconcileKeepsItsOwnReceiptAndOriginalBusinessCode() {
        val port = Port(UltraAllowlistUidRead(null, receipt(-11)),
            UltraAllowlistUidRead(null, receipt(-5, -19934))).apply { reconcile = true }
        val result = UltraAllowlistMirror(port).apply(authority())
        assertTrue(result.detail, result.detail.startsWith("SDK_UID_LIST_UNREADABLE_AFTER_RECONCILE "))
        assertReadFailure(result, -5, -19934)
        assertFalse(result.detail, result.detail.contains("managementStatus=-11"))
        assertEquals(2, port.readCount)
        assertEquals(1, port.reconciliationCount)
        assertTrue(port.writes.isEmpty())
    }

    @Test fun postWriteReadFailureKeepsBothTheWriteAndIndependentTypedRead() {
        val port = Port(UltraAllowlistUidRead(emptyMap()), UltraAllowlistUidRead(null, receipt())).apply {
            identities = mapOf(uid to identity())
            write = writeAttempt()
        }
        val result = UltraAllowlistMirror(port).apply(authority())
        assertTrue(result.detail, result.detail.startsWith("SDK_UID_READBACK_UNREADABLE "))
        assertReadFailure(result, -11)
        assertTrue(result.detail, result.detail.contains("commit=2"))
        assertTrue(result.detail, result.detail.contains("decisionCommitted=true"))
        assertEquals(listOf(SuUidProfile(uid, true, name)), port.writes)
        assertEquals(2, port.readCount)
        assertEquals(0, port.reconciliationCount)
    }

    @Test fun scopeInvalidatedDuringReconciliationDoesNotAttachThePreviousScopeReceipt() {
        var current = true
        val port = Port(UltraAllowlistUidRead(null, receipt(), { current })).apply {
            reconcileFinished = { current = false }
        }
        val result = UltraAllowlistMirror(port).apply(authority())
        assertEquals("SDK_UID_LIST_UNREADABLE", result.detail)
        assertFalse(result.ok)
        assertEquals(1, port.readCount)
        assertTrue(port.writes.isEmpty())
    }

    @Test fun defaultPortMethodPreservesExistingUnreadableSemanticsAndReadCount() {
        var reads = 0
        val port = object : UltraAllowlistPort {
            override val supportsUidProfiles = true
            override fun uidProfiles(): Map<Int, SuUidProfile>? { reads++; return null }
            override fun packages(): Set<String> = error("Unexpected legacy read")
            override fun identity(uid: Int): ApplicationIdentity? = null
            override fun setAllowed(packageName: String, allowed: Boolean): UltraAuthorizationAttempt =
                error("Unexpected mutation")
        }
        val result = UltraAllowlistMirror(port).apply(authority())
        assertEquals("SDK_UID_LIST_UNREADABLE", result.detail)
        assertFalse(result.ok)
        assertEquals(1, reads)
    }

    @Test fun malformedTypedPayloadIsNotCoercedIntoReadFactsOrRawText() {
        val malformed = receipt()
        malformed.data!!.getJSONObject("uidReadResult").put("primaryPhase", "5")
        val result = UltraAllowlistMirror(Port(UltraAllowlistUidRead(null, malformed))).apply(authority())
        assertFalse(result.ok)
        assertTrue(result.detail, result.detail.contains("code=-19999"))
        assertTrue(result.detail, result.detail.contains("uidRead=false"))
        assertFalse(result.detail, result.detail.contains("managementStatus="))
        assertFalse(result.detail, result.detail.contains("PRIVATE"))
    }

    @Test fun simultaneousFailuresOnTheSameMirrorKeepEachCallsLocalReceipt() {
        val statusForThread = ThreadLocal<Int>()
        val barrier = CyclicBarrier(2)
        val reads = AtomicInteger()
        val reconciliations = AtomicInteger()
        val port = object : UltraAllowlistPort {
            override val supportsUidProfiles = true
            private fun read(): UltraAllowlistUidRead {
                reads.incrementAndGet()
                val local = UltraAllowlistUidRead(null, receipt(statusForThread.get()))
                barrier.await(3, TimeUnit.SECONDS)
                return local
            }
            override fun uidProfiles(): Map<Int, SuUidProfile>? = read().profiles
            override fun uidProfilesRead(): UltraAllowlistUidRead = read()
            override fun reconcileUidMapping(): Boolean { reconciliations.incrementAndGet(); return false }
            override fun identity(uid: Int): ApplicationIdentity? = null
            override fun packages(): Set<String> = error("Unexpected legacy read")
            override fun setAllowed(packageName: String, allowed: Boolean): UltraAuthorizationAttempt =
                error("Unexpected mutation")
        }
        val mirror = UltraAllowlistMirror(port)
        val pool = Executors.newFixedThreadPool(2)
        try {
            val results = listOf(-11, -5).map { status -> status to pool.submit(Callable {
                statusForThread.set(status)
                mirror.apply(AuthorizationSnapshot.empty())
            }) }.map { (status, future) -> status to future.get(4, TimeUnit.SECONDS) }
            for ((status, result) in results) {
                assertReadFailure(result, status)
                assertFalse(result.detail, result.detail.contains("managementStatus=${if (status == -11) -5 else -11}"))
            }
            assertEquals(2, reads.get())
            assertEquals(2, reconciliations.get())
        } finally { pool.shutdownNow() }
    }

    private fun actualPort(current: () -> Boolean = { true }): UltraAllowlistPort {
        val client = ManagerGrantFailureFixture.client(current)
        UltraRuntimeClient::class.java.getDeclaredField("loadFailure").apply { isAccessible = true }
            .set(client, "PRIVATE_BRIDGE_OFFLINE")
        val mirror = SuperuserMirrors.forSdkScope(ManagerGrantFailureFixture.context(),
            ManagerGrantFailureFixture.scope(client, current))
        return UltraAllowlistMirror::class.java.getDeclaredField("port").apply { isAccessible = true }
            .get(mirror) as UltraAllowlistPort
    }

    @Test fun actualProductionAdapterExposesItsDetailedRefreshReceipt() {
        val read = actualPort().uidProfilesRead()
        assertNull(read.profiles)
        assertNotNull(read.receipt)
        val original = requireNotNull(read.receipt)
        assertEquals("get_su_uid_profiles", original.operation)
        assertEquals("MAPLESU_BRIDGE_UNAVAILABLE", original.sdkError)
        assertEquals(-1001, original.sdkErrorCode)
        assertFalse(original.succeeded)
        assertTrue(read.current())
    }

    @Test fun actualProductionAdapterBindsEachResultToItsScopeAndClearsInvalidReads() {
        var current = true
        val port = actualPort { current }
        val first = port.uidProfilesRead()
        assertNotNull(first.receipt)
        val second = port.uidProfilesRead()
        assertNotSame(first.receipt, second.receipt)
        current = false
        assertFalse(first.current())
        assertFalse(second.current())
        val expired = port.uidProfilesRead()
        assertNull(expired.profiles)
        assertNull(expired.receipt)
        assertFalse(expired.current())
    }
}
