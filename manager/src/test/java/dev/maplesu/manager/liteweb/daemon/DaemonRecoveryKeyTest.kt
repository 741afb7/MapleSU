package dev.maplesu.manager.liteweb.daemon

import dev.maplesu.manager.litehidden.RecoveryIdentity
import dev.maplesu.manager.liteweb.LiteWebUnhideCodes
import java.io.File
import java.nio.file.Files
import java.util.zip.ZipEntry
import java.util.zip.ZipOutputStream
import org.junit.Assert.*
import org.junit.Test

/** Historical key recovery uses protected identity; actual SDK receipts are tested separately. */
class DaemonRecoveryKeyTest {
    private val pkg = "dev.maplesu.manager"
    private val appAndroidId = "0123456789abcdef"
    private val systemAndroidId = "fedcba9876543210"
    private fun identity(androidId: String = appAndroidId, packageName: String = pkg) =
        requireNotNull(RecoveryIdentity.of(androidId, packageName, 10_123))

    @Test fun protectedAppIdentityDoesNotNeedTheSystemAndroidIdOrAStoredSecret() {
        var calls = 0
        val readiness = DaemonManagerRecoveryReadiness { calls++; identity().toJson() }
        assertTrue(readiness.ready())
        assertEquals(1, calls)
        assertNotEquals(appAndroidId, systemAndroidId)
    }

    @Test fun identityReadinessDoesNotDependOnEitherAndroidIdAsADecryptionKey() {
        for (androidId in listOf(appAndroidId, systemAndroidId)) {
            assertTrue(DaemonManagerRecoveryReadiness { identity(androidId).toJson() }.ready())
        }
    }

    @Test fun staleProtectedIdentityNeverFallsBackToAnotherPackage() {
        var reads = 0
        val readiness = DaemonManagerRecoveryReadiness { reads++; identity(packageName = "other.manager").toJson() }
        assertFalse(readiness.ready())
        assertEquals(1, reads)
    }

    @Test fun renamedPackageDoesNotBorrowTheFixedManagersRecoveryAuthority() {
        val renamed = "dev.maplesu.manager.beta"
        assertFalse(DaemonManagerRecoveryReadiness { identity(packageName = renamed).toJson() }.ready())
    }

    @Test fun unavailableSdkDoesNotGateIdentityReadinessOrPublishIdentityMaterial() {
        val missing = DaemonUltraSdkResult.Unavailable("SU_AUTH_BACKEND_UNAVAILABLE", "sdk_channel")
        assertTrue(DaemonManagerRecoveryReadiness { identity().toJson() }.ready())
        assertFalse(missing.toString().contains(appAndroidId))
        assertFalse(missing.toString().contains(systemAndroidId))
    }

    @Test fun absentAndMalformedIdentityFailWithoutAnSdkReadinessProbe() {
        var calls = 0
        for (text in listOf(null, "   ", "bm90LW91cnM=", "{}")) {
            assertFalse(DaemonManagerRecoveryReadiness { calls++; text }.ready())
        }
        assertEquals(4, calls)
    }

    @Test fun missingBootObservationStillLoadsAndReturnsTheActualSdkReceipt() {
        var loads = 0
        val root = Files.createTempDirectory("maplesu-daemon-sdk-").toFile()
        try {
            ZipOutputStream(File(root, "manager.apk").outputStream()).use { zip ->
                zip.putNextEntry(ZipEntry("lib/arm64-v8a/libmaplesu_ultra_bridge.so"))
                zip.write(byteArrayOf(1, 2, 3, 4))
                zip.closeEntry()
            }
            val access = DaemonUltraSdkAccess(
                DaemonShell { error("SDK access must not run a shell readiness probe") },
                recoveryRoot = root.absolutePath, loadSdk = { loads++; true }, bootId = { null })
            val opened = access.open() as DaemonUltraSdkResult.Ready
            assertEquals(1, loads)
            val receipt = opened.client.environmentState()
            assertEquals("get_maplesu_environment_state", receipt.operation)
            assertTrue(receipt.raw.isNotEmpty())
        } finally { root.deleteRecursively() }
    }

    @Test fun corruptedIdentityIsRejectedInsteadOfUsingASystemValueFallback() {
        assertNull(RecoveryIdentity.parse("{\"v\":1,\"androidId\":\"$appAndroidId\"}"))
        assertFalse(DaemonManagerRecoveryReadiness { "garbage" }.ready())
    }

    // ── 回读判定（remove_su_auth 之后） ───────────────────────────────────

    @Test
    fun readbackWithoutHostPackageIsSuccess() {
        val result = SuAuthReadbackPolicy.verify(
            hostPackage = "com.example.host",
            packages = listOf("bin.mt.plus"),
            listReadable = true,
            remaining = 1,
            source = "current-task",
        )
        assertTrue(result.ok)
        assertTrue("回执要能区分用的是 identity 还是系统值：${result.detail}", result.detail.contains("id=current-task"))
        assertTrue(result.detail.contains("remaining=1"))
    }

    @Test
    fun readbackStillListingHostIsFailure() {
        val result = SuAuthReadbackPolicy.verify(
            hostPackage = "com.example.host",
            packages = listOf("com.example.host", "bin.mt.plus"),
            listReadable = true,
            remaining = 2,
            source = "current-task",
        )
        assertFalse("宿主还在授权列表里绝不能报成功", result.ok)
        assertEquals(LiteWebUnhideCodes.SU_AUTH_REVOKE_FAILED, result.code)
        assertTrue(result.detail.contains("still_listed"))
    }

    @Test
    fun unparsableReadbackIsFailureNotSuccess() {
        assertFalse(
            SuAuthReadbackPolicy.verify(
                hostPackage = "com.example.host",
                packages = emptyList(),
                listReadable = false,
                remaining = 0,
                source = "current-task",
            ).ok,
        )
        val nullPackages = SuAuthReadbackPolicy.verify(
            hostPackage = "com.example.host",
            packages = null,
            listReadable = true,
            remaining = 0,
            source = "current-task",
        )
        assertFalse("读不到列表 ≠ 已撤销", nullPackages.ok)
        assertEquals(SuAuthReadbackPolicy.READBACK_UNPARSABLE, nullPackages.detail)
    }
}
