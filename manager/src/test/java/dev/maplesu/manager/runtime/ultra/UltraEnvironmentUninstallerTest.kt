package dev.maplesu.manager.runtime.ultra

import org.junit.Assert.*
import org.junit.Test

class UltraEnvironmentUninstallerTest {
    private fun receipt(ok: Boolean) = NativeReceipt(1, "maplesu_ultra", 1, "uninstall", ok,
        if (ok) "OK" else "SDK_FAILED", if (ok) 0 else -1, null, null, "")

    @Test fun temporaryRemovalKeepsImagesAndPersistsIntentBeforeSdkReboot() {
        val events = mutableListOf<String>()
        val result = UltraEnvironmentUninstaller.uninstall(false,
            restoreStock = { error("temporary removal must retain boot") },
            persistRemoval = { events += "persist" },
            removeSdk = { events += "sdk"; receipt(true) })
        assertTrue(result.ok)
        assertFalse(result.stockRestored)
        assertEquals(listOf("persist", "sdk"), events)
    }

    @Test fun committedRemovalInvalidatesTheCarrierObservationBeforeSdkTeardown() {
        val before = UltraEnvironmentUpgrade.installedKernelRevision.value
        UltraEnvironmentUninstaller.uninstall(false,
            restoreStock = { error("temporary removal must retain boot") },
            persistRemoval = { assertEquals(before, UltraEnvironmentUpgrade.installedKernelRevision.value) },
            removeSdk = {
                assertEquals(before + 1, UltraEnvironmentUpgrade.installedKernelRevision.value)
                receipt(true)
            })
        assertEquals(before + 1, UltraEnvironmentUpgrade.installedKernelRevision.value)
    }

    @Test fun failedStockRestorationDoesNotInvalidateTheCarrierObservation() {
        val before = UltraEnvironmentUpgrade.installedKernelRevision.value
        val result = UltraEnvironmentUninstaller.uninstall(true,
            restoreStock = { UltraEnvironmentUninstaller.Restoration(false, false) },
            persistRemoval = { error("failed restoration must preserve the installed environment") },
            removeSdk = { error("failed restoration must preserve the installed environment") })
        assertFalse(result.ok)
        assertEquals(before, UltraEnvironmentUpgrade.installedKernelRevision.value)
    }

    @Test fun permanentRemovalRestoresImagesAndRebootsWithoutDependingOnSdkRemoval() {
        val events = mutableListOf<String>()
        val result = UltraEnvironmentUninstaller.uninstall(true,
            restoreStock = { events += "restore"; UltraEnvironmentUninstaller.Restoration(true, true) },
            persistRemoval = { events += "disable" },
            removeSdk = { error("restored stock images do not require SDK removal") },
            rebootStock = { events += "reboot-stock"; true })
        assertTrue(result.ok)
        assertTrue(result.stockRestored)
        assertEquals(listOf("restore", "disable", "reboot-stock"), events)
    }

    @Test fun failedStockRestorationRetainsEnvironmentAndNeverRunsSdkTeardown() {
        for (throws in listOf(false, true)) {
            val events = mutableListOf<String>()
            val result = UltraEnvironmentUninstaller.uninstall(true,
                restoreStock = { if (throws) error("missing backup") else UltraEnvironmentUninstaller.Restoration(false, false) },
                persistRemoval = { events += "persist" },
                removeSdk = { events += "sdk"; receipt(true) },
                rebootStock = { events += "reboot"; true })
            assertFalse(result.ok)
            assertFalse(result.stockRestored)
            assertEquals("ULTRA_STOCK_RESTORE_FAILED", result.sdkError)
            assertTrue(events.isEmpty())
        }
    }

    @Test fun restoredImagesRemainVisibleWhenTheRebootRequestFails() {
        val events = mutableListOf<String>()
        val result = UltraEnvironmentUninstaller.uninstall(true,
            restoreStock = { UltraEnvironmentUninstaller.Restoration(true, true) }, persistRemoval = { events += "persist" },
            removeSdk = { events += "sdk"; receipt(true) }, rebootStock = { false })
        assertFalse(result.ok)
        assertTrue(result.stockRestored)
        assertEquals("ULTRA_STOCK_REBOOT_FAILED", result.sdkError)
        assertEquals(listOf("persist"), events)
    }

    @Test fun sdkFailureRemainsVisible() {
        val result = UltraEnvironmentUninstaller.uninstall(false, { UltraEnvironmentUninstaller.Restoration(false, false) }, {}, { receipt(false) })
        assertFalse(result.ok)
        assertEquals("SDK_FAILED", result.sdkError)
    }

    @Test fun ownedRemovalPersistsIntentAfterVerifiedWriteAndDoesNotClaimStock() {
        val events = mutableListOf<String>()
        val result = UltraEnvironmentUninstaller.uninstall(true,
            restoreStock = { events += "remove-owned"; UltraEnvironmentUninstaller.Restoration(true, false) },
            persistRemoval = { events += "persist" },
            removeSdk = { error("the image write removed the startup entry") },
            rebootStock = { events += "reboot"; true })
        assertTrue(result.ok)
        assertFalse(result.stockRestored)
        assertEquals(listOf("remove-owned", "persist", "reboot"), events)
    }

    @Test fun failedOwnedWriteDoesNotDisableTheEnvironmentOrTearDownTheSdk() {
        val events = mutableListOf<String>()
        val result = UltraEnvironmentUninstaller.uninstall(true,
            restoreStock = { UltraEnvironmentUninstaller.Restoration(false, false) },
            persistRemoval = { events += "persist" }, removeSdk = { events += "sdk"; receipt(true) },
            rebootStock = { events += "reboot"; true })
        assertFalse(result.ok)
        assertFalse(result.stockRestored)
        assertTrue(events.isEmpty())
    }

    @Test fun removedOwnedWritesRemainDistinctWhenRebootRequestFails() {
        val result = UltraEnvironmentUninstaller.uninstall(true,
            restoreStock = { UltraEnvironmentUninstaller.Restoration(true, false) }, persistRemoval = {},
            removeSdk = { error("unexpected teardown") }, rebootStock = { false })
        assertFalse(result.ok)
        assertFalse(result.stockRestored)
        assertEquals("ULTRA_STOCK_REBOOT_FAILED", result.sdkError)
    }

    @Test fun retiredScopeAtEntryStopsAllWritesAndRestoration() {
        for (permanent in listOf(false, true)) {
            val events = mutableListOf<String>()
            val before = UltraEnvironmentUpgrade.installedKernelRevision.value
            val result = UltraEnvironmentUninstaller.uninstall(permanent,
                restoreStock = { events += "restore"; UltraEnvironmentUninstaller.Restoration(true, true) },
                persistRemoval = { events += "persist" }, removeSdk = { events += "sdk"; receipt(true) },
                rebootStock = { events += "reboot"; true }, isCurrent = { false })
            assertTrue(events.isEmpty())
            assertEquals(before, UltraEnvironmentUpgrade.installedKernelRevision.value)
            assertFalse(result.ok)
            assertTrue(result.scopeChanged)
            assertFalse(result.restorationCompleted)
            assertNull(result.receipt)
            assertEquals("ULTRA_UNINSTALL_SCOPE_CHANGED", result.sdkError)
        }
    }

    @Test fun restoredImagesKeepCompletedEffectsWhenScopeRetiresBeforePersistence() {
        for (stockRestored in listOf(false, true)) {
            var current = true
            val events = mutableListOf<String>()
            val before = UltraEnvironmentUpgrade.installedKernelRevision.value
            val result = UltraEnvironmentUninstaller.uninstall(true,
                restoreStock = {
                    events += "restore"
                    current = false
                    UltraEnvironmentUninstaller.Restoration(true, stockRestored)
                },
                persistRemoval = { events += "persist" }, removeSdk = { events += "sdk"; receipt(true) },
                rebootStock = { events += "reboot"; true }, isCurrent = { current })
            assertEquals(listOf("restore"), events)
            assertEquals(before, UltraEnvironmentUpgrade.installedKernelRevision.value)
            assertFalse(result.ok)
            assertTrue(result.scopeChanged)
            assertTrue(result.restorationCompleted)
            assertEquals(stockRestored, result.stockRestored)
            assertEquals("ULTRA_UNINSTALL_SCOPE_CHANGED", result.sdkError)
            assertNull(result.receipt)
        }
    }

    @Test fun scopeRetiredAfterPersistenceStopsSdkWithoutLosingRemovalIntent() {
        var current = true
        val events = mutableListOf<String>()
        val before = UltraEnvironmentUpgrade.installedKernelRevision.value
        val result = UltraEnvironmentUninstaller.uninstall(false,
            restoreStock = { error("temporary removal must retain boot") },
            persistRemoval = { events += "persist"; current = false },
            removeSdk = { events += "sdk"; receipt(true) }, isCurrent = { current })
        assertEquals(listOf("persist"), events)
        assertEquals(before, UltraEnvironmentUpgrade.installedKernelRevision.value)
        assertFalse(result.ok)
        assertTrue(result.scopeChanged)
        assertNull(result.receipt)
        assertEquals("ULTRA_UNINSTALL_SCOPE_CHANGED", result.sdkError)
    }

    @Test fun completedSdkReceiptRemainsOriginalWhenScopeRetiresAfterDispatch() {
        var current = true
        var calls = 0
        val original = NativeReceipt(1, "maplesu_ultra", 1, "uninstall", true, "OK", 0,
            "native-completed", null, "{\"effects\":[\"removed\"],\"operationCompleted\":true}", operationCompleted = true)
        val result = UltraEnvironmentUninstaller.uninstall(false,
            restoreStock = { error("temporary removal must retain boot") }, persistRemoval = {},
            removeSdk = { calls += 1; current = false; original }, isCurrent = { current })
        assertEquals(1, calls)
        assertSame(original, result.receipt)
        assertTrue(result.ok)
        assertTrue(result.scopeChanged)
        assertEquals("OK", result.sdkError)
        assertEquals(0, result.sdkErrorCode)
        assertEquals("native-completed", result.reason)
        assertEquals(original.raw, result.receipt?.raw)
        assertEquals(true, result.receipt?.operationCompleted)
    }

    @Test fun pendingAndUnknownSdkReceiptsKeepDetailsWithoutReplay() {
        for ((error, code) in listOf("PENDING" to -115, "UNKNOWN" to -11)) {
            for (retire in listOf(false, true)) {
                var current = true
                var calls = 0
                val original = NativeReceipt(1, "maplesu_ultra", 1, "uninstall", false, error, code,
                    "native-detail", null, "{\"handle\":\"txn-7\",\"errno\":${-code},\"effects\":[\"submitted\"]}")
                val result = UltraEnvironmentUninstaller.uninstall(false,
                    restoreStock = { error("temporary removal must retain boot") }, persistRemoval = {},
                    removeSdk = { calls += 1; current = !retire; original }, isCurrent = { current })
                assertEquals(1, calls)
                assertSame(original, result.receipt)
                assertFalse(result.ok)
                assertEquals(retire, result.scopeChanged)
                assertEquals(error, result.sdkError)
                assertEquals(code, result.sdkErrorCode)
                assertEquals("native-detail", result.reason)
                assertEquals(original.raw, result.receipt?.raw)
            }
        }
    }

    @Test fun rebootResultKeepsCompletedRestorationAfterScopeRetires() {
        for (rebooted in listOf(false, true)) {
            var current = true
            var reboots = 0
            val result = UltraEnvironmentUninstaller.uninstall(true,
                restoreStock = { UltraEnvironmentUninstaller.Restoration(true, true) }, persistRemoval = {},
                removeSdk = { error("restored stock images do not require SDK removal") },
                rebootStock = { reboots += 1; current = false; rebooted }, isCurrent = { current })
            assertEquals(1, reboots)
            assertEquals(rebooted, result.ok)
            assertEquals(if (rebooted) "OK" else "ULTRA_STOCK_REBOOT_FAILED", result.sdkError)
            assertTrue(result.scopeChanged)
            assertTrue(result.stockRestored)
            assertTrue(result.restorationCompleted)
        }
    }
}
