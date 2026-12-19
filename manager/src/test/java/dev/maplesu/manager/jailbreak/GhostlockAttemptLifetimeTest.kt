package dev.maplesu.manager.jailbreak

import java.io.ByteArrayInputStream
import java.io.ByteArrayOutputStream
import java.nio.ByteBuffer
import java.nio.ByteOrder
import org.junit.Assert.*
import org.junit.Test

/** Actual parent-output adapter; no native provider or Android socket is started. */
class GhostlockAttemptLifetimeTest {
    private class Parent(output: String, var exit: Int?) : Process() {
        val input = ByteArrayInputStream(output.toByteArray())
        val output = ByteArrayOutputStream()
        override fun getInputStream() = input
        override fun getOutputStream() = output
        override fun getErrorStream() = ByteArrayInputStream(byteArrayOf())
        override fun waitFor() = exit ?: error("parent still running")
        override fun exitValue() = exit ?: throw IllegalThreadStateException("parent still running")
        override fun destroy() = error("reading output must not destroy the provider")
    }

    private fun attempt(parent: Parent): GhostlockAttempt = GhostlockAttempt::class.java
        .getDeclaredConstructor(RootShellLease.PendingLease::class.java, Process::class.java)
        .apply { isAccessible = true }.newInstance(null, parent)

    private fun consume(attempt: GhostlockAttempt, parent: Parent) {
        val release = "6.12.69-fixture"
        val name = release.toByteArray(Charsets.US_ASCII)
        val profile = ByteBuffer.allocate(18 + name.size).order(ByteOrder.LITTLE_ENDIAN)
            .putInt(0x0d000721).putShort(2.toShort()).putShort(1.toShort()).putShort(1.toShort())
            .putShort(1.toShort()).putShort(name.size.toShort()).putShort(0.toShort())
            .put(name).putShort(0.toShort()).array()
        val wire = GhostlockWire(profile, release, parent.output)
        wire.writeProfile()
        GhostlockAttempt::class.java.getDeclaredMethod("readProvider",
            GhostlockWire::class.java, GhostlockAttempt.Progress::class.java)
            .apply { isAccessible = true }.invoke(attempt, wire, null)
    }

    @Test fun exitedParentDoesNotWinBeforeItsDispatchOutputIsConsumed() {
        val parent = Parent("\u001eGLK_STATUS maplesu_dispatch completed\n", 0)
        val attempt = attempt(parent)
        assertNull(attempt.failureBeforeHandover())
        consume(attempt, parent)
        assertNull(attempt.failureBeforeHandover())
        assertEquals("maplesu_dispatch completed", attempt.providerStage())
        assertTrue(parent.output.toString(Charsets.US_ASCII.name()).endsWith("\u001eGLK_STATUS_ACK\n"))
    }

    @Test fun failedParentAfterOutputEofEndsTheOriginalWaitWithItsExitCode() {
        val parent = Parent("", 64)
        val attempt = attempt(parent)
        assertNull(attempt.failureBeforeHandover())
        consume(attempt, parent)
        assertEquals("GHOSTLOCK_PROVIDER_EXIT_BEFORE_HANDOVER:64", attempt.failureBeforeHandover())
    }

    @Test fun eofWithoutParentExitKeepsTheOriginalWaitAlive() {
        val parent = Parent("", null)
        val attempt = attempt(parent)
        consume(attempt, parent)
        assertNull(attempt.failureBeforeHandover())
        parent.exit = 73
        assertEquals("GHOSTLOCK_PROVIDER_EXIT_BEFORE_HANDOVER:73", attempt.failureBeforeHandover())
    }

    @Test fun eofAndExitZeroWithoutDispatchDoNotClaimAWorkerExists() {
        val parent = Parent("", 0)
        val attempt = attempt(parent)
        consume(attempt, parent)
        assertEquals("GHOSTLOCK_PROVIDER_EXIT_BEFORE_HANDOVER:0", attempt.failureBeforeHandover())
    }
}
