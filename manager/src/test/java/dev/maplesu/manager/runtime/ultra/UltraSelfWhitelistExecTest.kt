package dev.maplesu.manager.runtime.ultra

import org.junit.Assert.*
import org.junit.Test

class UltraSelfWhitelistExecTest {
    @Test fun workingOrdinaryUidNeedsNoSdkWrite() {
        assertTrue(UltraSelfWhitelist.verifyExec(current = { true }, probe = { true },
            refresh = { error("unexpected refresh") }))
    }

    @Test fun staleUidRequiresOneActualRefreshBeforeReprobe() {
        val calls = mutableListOf<String>()
        var probes = 0
        assertTrue(UltraSelfWhitelist.verifyExec(current = { true },
            probe = { calls += "exec"; ++probes == 2 },
            refresh = { calls += "refresh"; true }))
        assertEquals(listOf("exec", "refresh", "exec"), calls)
    }

    @Test fun failedSuStillUsesTheActualWhitelistRefreshResult() {
        var refreshed = false
        assertTrue(UltraSelfWhitelist.verifyExec(current = { true }, probe = { refreshed },
            refresh = { refreshed = true; true }))
    }

    @Test fun failedRefreshDoesNotRetryTheWriteOrTheExec() {
        var probes = 0
        var writes = 0
        assertFalse(UltraSelfWhitelist.verifyExec(current = { true }, probe = { probes++; false },
            refresh = { writes++; false }))
        assertEquals(1, probes)
        assertEquals(1, writes)
    }

    @Test fun successfulWriteStillNeedsAnActualSuccessfulExec() {
        var probes = 0
        var writes = 0
        assertFalse(UltraSelfWhitelist.verifyExec(current = { true }, probe = { probes++; false },
            refresh = { writes++; true }))
        assertEquals(2, probes)
        assertEquals(1, writes)
    }

    @Test fun changedScopeStopsAtTheNextBoundary() {
        for (changedAt in listOf("initial", "exec", "refresh", "reprobe")) {
            var current = changedAt != "initial"
            var probes = 0
            var writes = 0
            assertFalse(changedAt, UltraSelfWhitelist.verifyExec(current = { current },
                probe = {
                    probes++
                    if (changedAt == "exec" || changedAt == "reprobe" && probes == 2) current = false
                    probes == 2
                },
                refresh = { writes++; if (changedAt == "refresh") current = false; true }))
            assertEquals(changedAt, if (changedAt in listOf("refresh", "reprobe")) 1 else 0, writes)
        }
    }
}
