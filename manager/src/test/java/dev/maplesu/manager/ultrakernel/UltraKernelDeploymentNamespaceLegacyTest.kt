package dev.maplesu.manager.ultrakernel

import java.security.SecureRandom
import org.junit.Assert.*
import org.junit.Test

class UltraKernelDeploymentNamespaceLegacyTest {
    private val alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567"
    private val legacyAlphabet = "0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"
    private val fallback = "AH" + "A".repeat(14)

    @Test fun firstCharacterPairsKeepOnlyLegacyLocatorWidths() {
        var acceptedPairs = 0
        for (first in alphabet) for (second in alphabet) {
            val candidate = "$first$second" + "A".repeat(14)
            val width = (legacyAlphabet.indexOf(second) - legacyAlphabet.indexOf(first) + 62) % 62
            val accepted = width in 7..34
            if (accepted) acceptedPairs++
            assertCandidate(candidate, accepted)
        }
        assertEquals(357, acceptedPairs)
    }

    @Test fun tailParityKeepsPositiveLocatorSignAcrossEveryAlignedResidue() {
        var acceptedPairs = 0
        for (third in alphabet) for (last in alphabet) {
            val candidate = "AH$third" + "A".repeat(12) + last
            val thirdIndex = legacyAlphabet.indexOf(third)
            val lastIndex = legacyAlphabet.indexOf(last)
            val accepted = thirdIndex % 2 == lastIndex % 2
            assertCandidate(candidate, accepted)
            if (accepted) {
                acceptedPairs++
                for (residue in 0..60 step 2) {
                    val sign = (thirdIndex - lastIndex + residue - 1 + 124) % 62
                    assertTrue("Positive aligned locator sign for $candidate residue=$residue", sign != 0)
                }
            }
        }
        assertEquals(512, acceptedPairs)
    }

    @Test fun newRecordUsesExistingAbiAndReturnsCopies() {
        val namespace = UltraKernelDeploymentNamespace.create(Candidates(fallback))
        assertEquals(fallback, namespace.name())
        assertEquals(24, namespace.record().size)
        assertEquals(fallback, UltraKernelDeploymentNamespace.decode(namespace.record()).name())
        val copy = namespace.record().apply { this[8] = 'Z'.code.toByte() }
        assertNotEquals(fallback, UltraKernelDeploymentNamespace.decode(copy).name())
        assertEquals(fallback, namespace.name())
    }

    @Test fun existingAndRecoveredNamesKeepOriginalBytesRegardlessOfLocatorShape() {
        for (name in listOf("P7J7CUM2FUJNUWAP", "A".repeat(16), "a0".repeat(8))) {
            val namespace = UltraKernelDeploymentNamespace.fromDirectoryName(name)
            assertEquals(name, namespace.name())
            assertArrayEquals(namespace.record(), UltraKernelDeploymentNamespace.decode(namespace.record()).record())
            val recovered = UltraKernelDeploymentNamespace.fromLegacyInitPaths(
                sequenceOf("prefix/data/$name/init\u0000suffix".toByteArray(Charsets.US_ASCII)))
            assertArrayEquals(namespace.record(), requireNotNull(recovered).record())
        }
    }

    private fun assertCandidate(candidate: String, accepted: Boolean) {
        val random = Candidates(candidate, fallback)
        val namespace = UltraKernelDeploymentNamespace.create(random)
        assertEquals("candidate=$candidate", if (accepted) candidate else fallback, namespace.name())
        assertEquals("random draws for $candidate", if (accepted) 16 else 32, random.calls)
        assertTrue(namespace.name().all { it in alphabet })
        assertEquals(namespace.name(), UltraKernelDeploymentNamespace.decode(namespace.record()).name())
    }

    private inner class Candidates(vararg names: String) : SecureRandom() {
        private val values = names.joinToString("")
        var calls = 0
            private set

        override fun nextInt(bound: Int): Int {
            assertEquals(alphabet.length, bound)
            assertTrue("Candidate stream exhausted", calls < values.length)
            return alphabet.indexOf(values[calls++])
        }
    }
}
