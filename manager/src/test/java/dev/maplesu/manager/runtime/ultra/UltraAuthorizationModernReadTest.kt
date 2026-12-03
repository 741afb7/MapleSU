package dev.maplesu.manager.runtime.ultra

import java.util.concurrent.CountDownLatch
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit
import java.util.concurrent.TimeoutException
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.atomic.AtomicInteger
import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test

class UltraAuthorizationModernReadTest {
    private val first = SuUidProfile(10123, true, "example.first")
    private val second = SuUidProfile(10124, true, "example.second")

    private fun receipt(operation: String = "get_su_uid_profiles", code: Int = 0): NativeReceipt {
        val detail = JSONObject().put("schemaVersion", 1).put("operationResultAvailable", true)
            .put("operation", 1).put("resultCode", code.toString()).put("diagnosticsComplete", true)
            .put("commitState", 2).put("restoreState", 1).put("deliveryState", 2)
            .put("primaryErrorCode", code.toString()).put("primaryPhase", 0)
            .put("recoveryCount", 0).put("recoveryTotal", 0).put("recovery", JSONArray())
            .put("transport", JSONObject().put("status", 1).put("errno", 0)
                .put("childWaitStatus", 0).put("valid", true))
        return NativeReceipt(1, "maplesu_ultra", 1, operation, code == 0,
            if (code == 0) "OK" else "ERR_TEST_UID_READ", code, "original reason",
            JSONObject().put("authorizationResult", detail), "raw-$operation-$code")
    }

    private open class Port : SuAuthPort {
        override val supportsUidProfiles = true
        @Volatile var profiles: List<SuUidProfile>? = emptyList()
        var readReceipt: NativeReceipt? = null
        override fun uidProfiles() = profiles
        override fun uidProfileReadReceipt() = readReceipt
        override fun uidProfileReadError() = readReceipt?.sdkError
        override fun snapshot(): List<String>? = error("modern read used legacy snapshot")
        override fun add(packageName: String): NativeReceipt = error("unexpected legacy add")
        override fun remove(packageName: String): NativeReceipt = error("unexpected legacy remove")
    }

    @Test fun modernReadDispatchesDuringAnActualPendingWriteAndReturnsItsReceipt() {
        val state = UltraAuthorizationState()
        val writeEntered = CountDownLatch(1)
        val releaseWrite = CountDownLatch(1)
        val readEntered = CountDownLatch(1)
        val original = receipt(code = -19999)
        val reader = object : Port() {
            override fun uidProfiles(): List<SuUidProfile>? { readEntered.countDown(); return null }
        }.apply { readReceipt = original }
        val writer = object : Port() {
            override fun setUidProfile(uid: Int, packageName: String, allow: Boolean): NativeReceipt {
                writeEntered.countDown()
                check(releaseWrite.await(5, TimeUnit.SECONDS))
                profiles = listOf(first)
                return receipt("set_su_uid_profile")
            }
        }
        val pool = Executors.newFixedThreadPool(2)
        try {
            val write = pool.submit<UltraAuthorizationAttempt> {
                state.setUidGranted(writer, first.uid, first.packageName, true)
            }
            assertTrue(writeEntered.await(2, TimeUnit.SECONDS))
            val read = pool.submit<UltraAuthorizationState.RefreshResult> { state.refreshDetailed(reader) }
            assertTrue("modern UID read waited for the pending write", readEntered.await(500, TimeUnit.MILLISECONDS))
            val result = read.get(1, TimeUnit.SECONDS)
            assertFalse(write.isDone)
            assertEquals("ERR_TEST_UID_READ", result.error)
            assertSame(original, result.readReceipt)
            assertEquals(-19999, result.readReceipt!!.sdkErrorCode)
            assertEquals(original.raw, result.readReceipt!!.raw)
            releaseWrite.countDown()
            assertTrue(write.get(2, TimeUnit.SECONDS).succeeded)
        } finally { releaseWrite.countDown(); pool.shutdownNow(); pool.awaitTermination(2, TimeUnit.SECONDS) }
    }

    @Test fun readStartedBeforeWriteNeverOverwritesItsCompletedReadback() {
        checkLateReadAgainstWrite(readBeforeWrite = true)
    }

    @Test fun readStartedDuringWriteNeverOverwritesItsCompletedReadback() {
        checkLateReadAgainstWrite(readBeforeWrite = false)
    }

    private fun checkLateReadAgainstWrite(readBeforeWrite: Boolean) {
        val state = UltraAuthorizationState()
        val readEntered = CountDownLatch(1)
        val releaseRead = CountDownLatch(1)
        val writeEntered = CountDownLatch(1)
        val releaseWrite = CountDownLatch(1)
        val original = receipt()
        val reader = object : Port() {
            override fun uidProfiles(): List<SuUidProfile> {
                readEntered.countDown(); check(releaseRead.await(5, TimeUnit.SECONDS)); return listOf(first)
            }
        }.apply { readReceipt = original }
        val writer = object : Port() {
            override fun setUidProfile(uid: Int, packageName: String, allow: Boolean): NativeReceipt {
                writeEntered.countDown(); check(releaseWrite.await(5, TimeUnit.SECONDS))
                profiles = listOf(second); return receipt("set_su_uid_profile")
            }
        }
        val pool = Executors.newFixedThreadPool(2)
        try {
            val read = if (readBeforeWrite) pool.submit<UltraAuthorizationState.RefreshResult> { state.refreshDetailed(reader) } else null
            if (readBeforeWrite) assertTrue(readEntered.await(2, TimeUnit.SECONDS))
            val write = pool.submit<UltraAuthorizationAttempt> { state.setUidGranted(writer, second.uid, second.packageName, true) }
            assertTrue("write must proceed while modern read is in flight", writeEntered.await(500, TimeUnit.MILLISECONDS))
            val finalRead = read ?: pool.submit<UltraAuthorizationState.RefreshResult> { state.refreshDetailed(reader) }
            assertTrue(readEntered.await(500, TimeUnit.MILLISECONDS))
            releaseWrite.countDown(); assertTrue(write.get(2, TimeUnit.SECONDS).succeeded)
            assertEquals(setOf(second.packageName), state.snapshot.packages)
            releaseRead.countDown()
            assertSame(original, finalRead.get(2, TimeUnit.SECONDS).readReceipt)
            assertEquals(setOf(second.packageName), state.snapshot.packages)
        } finally { releaseRead.countDown(); releaseWrite.countDown(); pool.shutdownNow(); pool.awaitTermination(2, TimeUnit.SECONDS) }
    }

    @Test fun aReadCanPublishDuringWriteAndWriteReadbackStillWins() {
        val state = UltraAuthorizationState()
        val entered = CountDownLatch(1)
        val release = CountDownLatch(1)
        val writer = object : Port() {
            override fun setUidProfile(uid: Int, packageName: String, allow: Boolean): NativeReceipt {
                entered.countDown(); check(release.await(5, TimeUnit.SECONDS))
                profiles = listOf(second); return receipt("set_su_uid_profile")
            }
        }
        val pool = Executors.newFixedThreadPool(2)
        try {
            val write = pool.submit<UltraAuthorizationAttempt> { state.setUidGranted(writer, second.uid, second.packageName, true) }
            assertTrue(entered.await(2, TimeUnit.SECONDS))
            val reader = Port().apply { profiles = listOf(first) }
            val read = pool.submit<UltraAuthorizationState.RefreshResult> { state.refreshDetailed(reader) }
            assertTrue(read.get(500, TimeUnit.MILLISECONDS).succeeded)
            assertEquals(setOf(first.packageName), state.snapshot.packages)
            release.countDown(); assertTrue(write.get(2, TimeUnit.SECONDS).succeeded)
            assertEquals(setOf(second.packageName), state.snapshot.packages)
        } finally { release.countDown(); pool.shutdownNow(); pool.awaitTermination(2, TimeUnit.SECONDS) }
    }

    @Test fun theLatestReadWinsWhenTheEarlierReadCompletesFirst() = checkTwoReads(olderCompletesFirst = true)
    @Test fun theLatestReadWinsWhenTheEarlierReadCompletesLast() = checkTwoReads(olderCompletesFirst = false)

    private fun checkTwoReads(olderCompletesFirst: Boolean) {
        val state = UltraAuthorizationState()
        val entered = Array(2) { CountDownLatch(1) }
        val release = Array(2) { CountDownLatch(1) }
        val receipts = arrayOf(receipt(), receipt())
        val readers = Array(2) { index -> object : Port() {
            override fun uidProfiles(): List<SuUidProfile> {
                entered[index].countDown(); check(release[index].await(5, TimeUnit.SECONDS))
                return listOf(if (index == 0) first else second)
            }
        }.apply { readReceipt = receipts[index] } }
        val pool = Executors.newFixedThreadPool(2)
        try {
            val old = pool.submit<UltraAuthorizationState.RefreshResult> { state.refreshDetailed(readers[0]) }
            assertTrue(entered[0].await(2, TimeUnit.SECONDS))
            val new = pool.submit<UltraAuthorizationState.RefreshResult> { state.refreshDetailed(readers[1]) }
            assertTrue(entered[1].await(500, TimeUnit.MILLISECONDS))
            if (olderCompletesFirst) {
                release[0].countDown(); assertSame(receipts[0], old.get(2, TimeUnit.SECONDS).readReceipt)
                release[1].countDown(); assertSame(receipts[1], new.get(2, TimeUnit.SECONDS).readReceipt)
            } else {
                release[1].countDown(); assertSame(receipts[1], new.get(2, TimeUnit.SECONDS).readReceipt)
                release[0].countDown(); assertSame(receipts[0], old.get(2, TimeUnit.SECONDS).readReceipt)
            }
            assertEquals(setOf(second.packageName), state.snapshot.packages)
        } finally { release.forEach { it.countDown() }; pool.shutdownNow(); pool.awaitTermination(2, TimeUnit.SECONDS) }
    }

    @Test fun changedActivationReturnsScopeFailureAndRetainsTheActualReadReceipt() {
        val state = UltraAuthorizationState()
        val active = AtomicBoolean(true)
        val original = receipt(code = -19998)
        val reader = object : Port() {
            override fun uidProfiles(): List<SuUidProfile>? { active.set(false); return null }
        }.apply { readReceipt = original }
        val result = state.refreshDetailed(reader, active::get)
        assertEquals("SU_AUTH_SCOPE_CHANGED", result.error)
        assertSame(original, result.readReceipt)
        assertFalse(state.snapshot.loaded)
    }

    @Test fun retiredCacheReadReturnsItsReceiptWithoutPublishingItsProfile() {
        val state = UltraAuthorizationState()
        val original = receipt()
        val reader = Port().apply { profiles = listOf(first); readReceipt = original }
        val result = state.refreshDetailed(reader, current = { true }, cacheCurrent = { false })
        assertTrue(result.succeeded)
        assertSame(original, result.readReceipt)
        assertFalse(state.snapshot.loaded)
    }

    @Test fun writesAndTheirReadbacksRemainSerialized() {
        val state = UltraAuthorizationState()
        val entered = CountDownLatch(1)
        val release = CountDownLatch(1)
        val secondEntered = CountDownLatch(1)
        val active = AtomicInteger(0)
        val maximum = AtomicInteger(0)
        val writer = object : Port() {
            override fun setUidProfile(uid: Int, packageName: String, allow: Boolean): NativeReceipt {
                maximum.accumulateAndGet(active.incrementAndGet(), ::maxOf)
                if (uid == first.uid) { entered.countDown(); check(release.await(5, TimeUnit.SECONDS)) }
                else secondEntered.countDown()
                profiles = listOf(SuUidProfile(uid, allow, packageName))
                active.decrementAndGet(); return receipt("set_su_uid_profile")
            }
        }
        val pool = Executors.newFixedThreadPool(2)
        try {
            val one = pool.submit<UltraAuthorizationAttempt> { state.setUidGranted(writer, first.uid, first.packageName, true) }
            assertTrue(entered.await(2, TimeUnit.SECONDS))
            val two = pool.submit<UltraAuthorizationAttempt> { state.setUidGranted(writer, second.uid, second.packageName, true) }
            assertFalse(secondEntered.await(150, TimeUnit.MILLISECONDS))
            release.countDown(); assertTrue(one.get(2, TimeUnit.SECONDS).succeeded)
            assertTrue(two.get(2, TimeUnit.SECONDS).succeeded)
            assertEquals(1, maximum.get())
            assertEquals(setOf(second.packageName), state.snapshot.packages)
        } finally { release.countDown(); pool.shutdownNow(); pool.awaitTermination(2, TimeUnit.SECONDS) }
    }

    @Test fun legacyReadStillWaitsForTheWriteTransaction() {
        val state = UltraAuthorizationState()
        val entered = CountDownLatch(1)
        val release = CountDownLatch(1)
        val legacyEntered = CountDownLatch(1)
        val writer = object : Port() {
            override fun setUidProfile(uid: Int, packageName: String, allow: Boolean): NativeReceipt {
                entered.countDown(); check(release.await(5, TimeUnit.SECONDS)); profiles = listOf(first)
                return receipt("set_su_uid_profile")
            }
        }
        val legacy = object : Port() {
            override val supportsUidProfiles = false
            override fun snapshot(): List<String> { legacyEntered.countDown(); return listOf(first.packageName) }
        }
        val pool = Executors.newFixedThreadPool(2)
        try {
            val write = pool.submit<UltraAuthorizationAttempt> { state.setUidGranted(writer, first.uid, first.packageName, true) }
            assertTrue(entered.await(2, TimeUnit.SECONDS))
            val read = pool.submit<UltraAuthorizationState.RefreshResult> { state.refreshDetailed(legacy) }
            assertFalse(legacyEntered.await(150, TimeUnit.MILLISECONDS))
            release.countDown(); assertTrue(write.get(2, TimeUnit.SECONDS).succeeded)
            assertTrue(read.get(2, TimeUnit.SECONDS).succeeded)
            assertEquals(0L, legacyEntered.count)
        } finally { release.countDown(); pool.shutdownNow(); pool.awaitTermination(2, TimeUnit.SECONDS) }
    }
}
