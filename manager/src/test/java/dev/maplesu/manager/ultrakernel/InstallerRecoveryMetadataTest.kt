package dev.maplesu.manager.ultrakernel

import dev.maplesu.image.BootImageRebuilder
import dev.maplesu.image.UltraInitBootProducer
import dev.maplesu.manager.workmode.service.ModeSwitchCandidateInput
import java.io.File
import java.io.IOException
import java.net.URLClassLoader
import org.junit.Assert.*
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder

class InstallerRecoveryMetadataTest {
    @get:Rule val temporary = TemporaryFolder()
    private val assets = UltraKernelMemoryAssets(emptyMap())
    private val policy = BootImageRebuilder.OutputPolicy.DISCARD_INVALID_AVB_IF_ZERO_TAIL

    @Test fun publicNamespaceUsesTheActualPayloadWithoutRequiringAnInverse() {
        val f = fixture()
        val record = File(temporary.newFolder(), "record.bin")
        assertTrue(BootImageRebuilder.extractRecoveryRecord(f.installed, record, policy))
        record.writeBytes(record.readBytes().apply { this[lastIndex] = (this[lastIndex].toInt() xor 1).toByte() })
        val image = File(temporary.newFolder(), "damaged-record.img")
        BootImageRebuilder.rebuildRamdiskWithRecoveryFile(f.installed, f.ramdisk, image, record, policy)
        val before = image.readBytes()
        val failed = File(temporary.newFolder(), "restore.img")
        assertEquals("ULTRA_INIT_BOOT_RECOVERY_CHECKSUM",
            assertThrows(IOException::class.java) { UltraInitBootProducer.restore(image, failed) }.message)
        assertArrayEquals(f.namespace.record(), requireNotNull(ModeSwitchCandidateInput(assets,
            temporary.newFolder()).readSource(image)).record())
        assertArrayEquals(before, image.readBytes())
        assertFalse(failed.exists())
    }

    @Test fun aStaleRecordWithoutSdkPayloadDoesNotBlockTheActualPatcher() {
        for (withKernel in listOf(false, true)) {
        val f = fixture(withKernel)
        val record = File(temporary.newFolder(), "record.bin")
        assertTrue(BootImageRebuilder.extractRecoveryRecord(f.installed, record, policy))
        val stockRamdisk = File(temporary.newFolder(), "stock.cpio").apply { writeBytes(f.stockRamdisk) }
        val image = File(temporary.newFolder(), "stale-record.img")
        BootImageRebuilder.rebuildRamdiskWithRecoveryFile(f.installed, stockRamdisk, image, record, policy)
        val before = image.readBytes()
        assertNull(UltraInitBootProducer.readDeploymentNamespaceForInstall(image))
        assertNull(ModeSwitchCandidateInput(assets, temporary.newFolder()).readSource(image))
        val next = File(temporary.newFolder(), "patched.img")
        UltraInitBootProducer.produce(image, next, f.artifact)
        assertTrue(UltraInitBootProducer.recognizes(next))
        assertArrayEquals(f.namespace.record(), UltraInitBootProducer.readDeploymentNamespace(next))
        val restored = File(temporary.newFolder(), "restored.img")
        UltraInitBootProducer.restore(next, restored)
        assertArrayEquals(before, restored.readBytes())
        assertArrayEquals(before, image.readBytes())
        }
    }

    @Test fun anOwnedPayloadWithBrokenInverseStillFailsTheRealRestoreAndRepatch() {
        val f = fixture()
        val record = File(temporary.newFolder(), "record.bin")
        assertTrue(BootImageRebuilder.extractRecoveryRecord(f.installed, record, policy))
        record.writeBytes(record.readBytes().apply { this[lastIndex] = (this[lastIndex].toInt() xor 1).toByte() })
        val image = File(temporary.newFolder(), "owned-record.img")
        BootImageRebuilder.rebuildRamdiskWithRecoveryFile(f.installed, f.ramdisk, image, record, policy)
        val output = File(temporary.newFolder(), "patched.img")
        assertEquals("ULTRA_INIT_BOOT_RECOVERY_CHECKSUM",
            assertThrows(IOException::class.java) { UltraInitBootProducer.produce(image, output, f.artifact) }.message)
        assertFalse(output.exists())
    }

    private data class Fixture(val installed: File, val ramdisk: File, val stockRamdisk: ByteArray,
        val artifact: UltraInitBootProducer.Artifact, val namespace: UltraKernelDeploymentNamespace)

    private fun fixture(withKernel: Boolean = false): Fixture {
        val classes = listOf(File("../image-core/build/classes/java/test"),
            File("image-core/build/classes/java/test")).first { it.isDirectory }
        return URLClassLoader(arrayOf(classes.toURI().toURL()), javaClass.classLoader).use { loader ->
        val directory = temporary.newFolder()
        val helper = loader.loadClass("dev.maplesu.image.UltraInitBootProducerTest")
        fun bytes(name: String, vararg args: Any): ByteArray {
            val types = args.map { when (it) {
                is Boolean -> java.lang.Boolean.TYPE
                else -> it.javaClass
            } }.toTypedArray()
            return helper.getDeclaredMethod(name, *types).apply { isAccessible = true }
                .invoke(null, *args) as ByteArray
        }
        @Suppress("UNCHECKED_CAST")
        val bundle = helper.getDeclaredMethod("kmiBundle").apply { isAccessible = true }
            .invoke(null) as Map<String, ByteArray>
        bundle.forEach { (name, value) -> File(directory, name).writeBytes(value) }
        val namespace = UltraKernelDeploymentNamespace.create()
        val artifact = UltraInitBootProducer.readArtifact(File(directory, "manifest.json"))
            .withDeploymentNamespace(namespace.record())
        val stockRamdisk = bytes("stock", false, false)
        val source = File(directory, "source.img").apply { writeBytes(bytes("image", if (withKernel) bytes("kernel") else ByteArray(0), stockRamdisk)) }
        val installed = File(directory, "installed.img")
        UltraInitBootProducer.produce(source, installed, artifact)
        val ramdisk = File(directory, "installed.cpio")
        val layout = dev.maplesu.image.BootImageInspector.inspect(installed)
        java.io.RandomAccessFile(installed, "r").use { input ->
            input.seek(layout.ramdiskOffset)
            ramdisk.writeBytes(ByteArray(layout.ramdiskSize.toInt()).also(input::readFully))
        }
        Fixture(installed, ramdisk, stockRamdisk, artifact, namespace)
        }
    }
}
