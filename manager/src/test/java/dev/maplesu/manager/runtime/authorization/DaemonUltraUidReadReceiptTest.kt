package dev.maplesu.manager.runtime.authorization

import dev.maplesu.manager.litehidden.RecoveryIdentity
import dev.maplesu.manager.liteweb.daemon.DaemonBootSuperuserAuthority
import dev.maplesu.manager.liteweb.daemon.DaemonShell
import dev.maplesu.manager.runtime.ultra.UltraRuntimeClient
import java.io.File
import java.nio.file.Files
import org.junit.Assert.*
import org.junit.Test

class DaemonUltraUidReadReceiptTest {
    @Test fun actualDaemonAdapterKeepsEachFailedReadReceipt() {
        val root = Files.createTempDirectory("maplesu-daemon-receipt-").toFile()
        val identityFile = File(root, "identity.json")
        try {
            val pkg = "dev.maplesu.manager"
            identityFile.writeText(requireNotNull(
                RecoveryIdentity.of("0123456789abcdef", pkg, 10123),
            ).toJson())
            val client = ManagerGrantFailureFixture.client()
            UltraRuntimeClient::class.java.getDeclaredField("loadFailure")
                .apply { isAccessible = true }.set(client, "PRIVATE_DAEMON_BRIDGE_OFFLINE")
            val authority = requireNotNull(DaemonBootSuperuserAuthority.production(
                DaemonShell { error("Unexpected daemon shell") }, root.path, pkg, client,
            ))
            val mirror = authority.javaClass.getDeclaredField("mirror").apply { isAccessible = true }
                .get(authority) as UltraAllowlistMirror
            val port = UltraAllowlistMirror::class.java.getDeclaredField("port").apply { isAccessible = true }
                .get(mirror) as UltraAllowlistPort
            val first = port.uidProfilesRead()
            assertNull(first.profiles)
            val receipt = requireNotNull(first.receipt)
            assertEquals("get_su_uid_profiles", receipt.operation)
            assertEquals("MAPLESU_BRIDGE_UNAVAILABLE", receipt.sdkError)
            assertEquals(-1001, receipt.sdkErrorCode)
            assertFalse(receipt.succeeded)
            val second = port.uidProfilesRead()
            assertNull(second.profiles)
            assertNotNull(second.receipt)
            assertNotSame(first.receipt, second.receipt)
            assertNull(port.uidProfiles())
            assertEquals(setOf("identity.json"), root.listFiles()!!.map { it.name }.toSet())
        } finally {
            assertTrue(!identityFile.exists() || identityFile.delete())
            assertTrue(root.delete())
        }
    }
}
