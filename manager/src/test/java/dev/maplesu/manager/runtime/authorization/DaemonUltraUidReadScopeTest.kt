package dev.maplesu.manager.runtime.authorization

import dev.maplesu.manager.litehidden.RecoveryIdentity
import dev.maplesu.manager.liteweb.daemon.DaemonBootSuperuserAuthority
import dev.maplesu.manager.liteweb.daemon.DaemonShell
import java.io.File
import java.nio.file.Files
import org.junit.Assert.*
import org.junit.Test

class DaemonUltraUidReadScopeTest {
    @Test fun actualDaemonAdapterKeepsEachIndependentBridgeFailureReceipt() {
        val root = Files.createTempDirectory("maplesu-daemon-scope-").toFile()
        val identityFile = File(root, "identity.json")
        try {
            val pkg = "dev.maplesu.manager"
            identityFile.writeText(requireNotNull(
                RecoveryIdentity.of("0123456789abcdef", pkg, 10123),
            ).toJson())
            val client = ManagerGrantFailureFixture.client()
            dev.maplesu.manager.runtime.ultra.UltraRuntimeClient::class.java.getDeclaredField("loadFailure").apply {
                isAccessible = true
            }.set(client, "fixture bridge offline")
            val authority = requireNotNull(DaemonBootSuperuserAuthority.production(
                DaemonShell { error("Unexpected daemon shell") }, root.path, pkg, client,
            ))
            val mirror = authority.javaClass.getDeclaredField("mirror").apply { isAccessible = true }
                .get(authority) as UltraAllowlistMirror
            val port = UltraAllowlistMirror::class.java.getDeclaredField("port").apply { isAccessible = true }
                .get(mirror) as UltraAllowlistPort
            val read = port.uidProfilesRead()
            assertNull(read.profiles)
            val receipt = requireNotNull(read.receipt)
            assertEquals("get_su_uid_profiles", receipt.operation)
            assertEquals("MAPLESU_BRIDGE_UNAVAILABLE", receipt.sdkError)
            assertEquals(-1001, receipt.sdkErrorCode)
            assertEquals("fixture bridge offline", receipt.reason)
            assertFalse(receipt.succeeded)
            val next = port.uidProfilesRead()
            assertNull(next.profiles)
            assertNotSame(receipt, next.receipt)
            assertEquals(receipt.operation, next.receipt?.operation)
            assertEquals(receipt.sdkError, next.receipt?.sdkError)
            assertEquals(receipt.sdkErrorCode, next.receipt?.sdkErrorCode)
            assertEquals(setOf("identity.json"), root.listFiles()!!.map { it.name }.toSet())
        } finally {
            assertTrue(!identityFile.exists() || identityFile.delete())
            assertTrue(root.delete())
        }
    }
}
