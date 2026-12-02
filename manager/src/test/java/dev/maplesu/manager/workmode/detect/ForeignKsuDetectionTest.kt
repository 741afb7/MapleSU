package dev.maplesu.manager.workmode.detect

import kotlinx.coroutines.runBlocking
import org.junit.Assert.*
import org.junit.Test

class ForeignKsuDetectionTest {
    private fun detect(uapi: Int, root: RootEvidenceReader = UnavailableRootEvidenceReader) = runBlocking {
        DefaultModeDetector(
            ksuProbe = KsuKernelProbe { KsuFacts(true, 40000, uapi, isManager = true) },
            rootEvidenceReader = root,
            bootIdSource = BootIdSource { "current-boot" },
        ).detect(DetectionRequest(DetectionOrigin.AFTER_ROOT_GRANTED,
            allowRootProbe = true, allowLiteExecutor = true))
    }

    @Test fun foreignDynamicManagerDoesNotSelectTheNormalRootChannel() {
        val root = object : RootEvidenceReader {
            override fun open(channel: RootChannelKind): RootEvidenceSession? = error("Unexpected internal root channel")
        }
        for (uapi in listOf(6, 8)) {
            val result = detect(uapi, root)
            assertEquals(ModeState.FOREIGN_SU, result.state)
            assertEquals(DetectionRules.Rule.R4_FOREIGN_KSU, result.rule)
            assertNull(result.rootChannel)
            assertEquals(true, result.trace.single { it.id == "S2" }.ok)
        }
    }

    @Test fun matchingNormalBranchStillUsesItsNativeChannel() {
        val opened = mutableListOf<RootChannelKind>()
        val root = object : RootEvidenceReader {
            override fun open(channel: RootChannelKind): RootEvidenceSession? {
                opened += channel
                return null
            }
        }
        val result = detect(7, root)
        assertEquals(ModeState.MODE_B_KERNEL_ONLY, result.state)
        assertEquals(listOf(RootChannelKind.KSU_NATIVE), opened)
    }

    @Test fun missingBranchDoesNotTurnManagerPermissionIntoNormalIdentity() {
        for (uapi in listOf(-1, 0)) {
            val result = detect(uapi)
            assertEquals(ModeState.INDETERMINATE, result.state)
            assertNull(result.rootChannel)
        }
    }

    @Test fun legacyBranchStillQueriesTheCurrentUltraOwner() = runBlocking {
        var ownerQueries = 0
        val ultra = object : UltraEnvironmentPort {
            override fun state() = UltraState.UNKNOWN
            override fun observe(allowRefresh: Boolean, allowOwnerQuery: Boolean): UltraEnvironmentObservation {
                assertFalse(allowRefresh)
                assertTrue(allowOwnerQuery)
                ownerQueries++
                return UltraEnvironmentObservation(UltraState.UNKNOWN, managerOwnerBound = true)
            }
        }
        val result = DefaultModeDetector(
            ksuProbe = KsuKernelProbe { KsuFacts(true, 10940, 0, isManager = true) },
            ultraPort = ultra,
            bootIdSource = BootIdSource { "current-boot" },
        ).detect(DetectionRequest(DetectionOrigin.STARTUP, allowRootProbe = false, allowLiteExecutor = false))
        assertEquals(1, ownerQueries)
        assertEquals(DetectionRules.Rule.R6_A_ULTRA_OWNER_ONLY, result.rule)
        assertNull(result.rootChannel)
    }
}
