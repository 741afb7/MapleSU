package dev.maplesu.manager.liteweb.daemon

import dev.maplesu.manager.litehidden.RecoveryIdentity
import org.junit.Assert.*
import org.junit.Test

class DaemonManagerRecoveryReadinessTest {
    private val pkg = DaemonManagerUninstall.PACKAGE
    private val identity = requireNotNull(RecoveryIdentity.of("0123456789abcdef", pkg, 10489))
    private var identityText: String? = identity.toJson()
    private var identityFailure: java.io.IOException? = null
    private var reads = 0

    private fun readiness() = DaemonManagerRecoveryReadiness {
        reads++
        identityFailure?.let { throw it }
        identityText
    }

    @Test fun protectedIdentityNeedsNoStoredSecretOrSdkReadiness() {
        assertTrue(readiness().ready())
        assertEquals(1, reads)
    }

    @Test fun identityReadFailureDoesNotClaimRecoveryReady() {
        identityFailure = java.io.IOException("identity read failed")
        assertFalse(readiness().ready())
        assertEquals(1, reads)
    }

    @Test fun identityReadFailurePreservesTheCurrentIdentityAndCanBeRetried() {
        val readiness = readiness()
        identityFailure = java.io.IOException("identity read failed")
        assertFalse(readiness.ready())
        identityFailure = null
        assertTrue(readiness.ready())
        assertEquals(identity.toJson(), identityText)
        assertEquals(2, reads)
    }

    @Test fun missingMalformedOrWrongManagerIdentityIsRejected() {
        for (text in listOf(null, "corrupt", requireNotNull(RecoveryIdentity.of(identity.androidId, "dev.other.manager", 10489)).toJson())) {
            identityText = text
            assertFalse(readiness().ready())
        }
        assertEquals(3, reads)
    }

    @Test fun protectedIdentityIsReadAgainForEachRequest() {
        val readiness = readiness()
        assertTrue(readiness.ready())
        identityText = null
        assertFalse(readiness.ready())
        identityText = identity.toJson()
        assertTrue(readiness.ready())
        assertEquals(3, reads)
    }
}
