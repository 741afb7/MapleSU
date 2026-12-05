package dev.maplesu.manager.ultrakernel

import dev.maplesu.image.BootImageInspector
import dev.maplesu.image.BootImageRebuilder
import dev.maplesu.manager.compat.UltraStateStorage
import java.io.File
import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.nio.file.Files
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import org.junit.Assert.*
import org.junit.Assume.assumeFalse
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder

class UltraFlashWorkspaceTest {
    @get:Rule val temporary = TemporaryFolder()
    private val assets = UltraKernelMemoryAssets(emptyMap())

    @Test fun appOutputSelectsNewDirectoryWithoutMovingHistoricalReceipts() {
        val root = temporary.newFolder()
        val old = File(root, "ultra-flash").apply { mkdir() }
        val retained = File(old, "record.json").apply { writeText("unchanged") }
        val output = UltraStateStorage.flash(root)
        assertEquals(File(root, "ultra-flash-app"), output)
        assertFalse(output.exists())
        assertEquals("unchanged", retained.readText())
        assertEquals(output, UltraStateStorage.file(root, "ultra-flash"))
    }

    @Test fun legacyReadDirectoriesRemainInPlaceAndUncreated() {
        val root = temporary.newFolder()
        val current = File(root, "ultra-flash-app")
        assertEquals(listOf(current, File(root, "ultra-flash"), File(root, "pro-flash")),
            UltraStateStorage.flashReceiptDirectories(current))
        assertTrue(root.listFiles()!!.isEmpty())
    }

    @Test fun unrelatedWorkspaceIsNotExpandedIntoSiblingDirectories() {
        val workspace = File(temporary.newFolder(), "custom")
        assertEquals(listOf(workspace), UltraStateStorage.flashReceiptDirectories(workspace))
    }

    @Test fun outputLinkIsRejectedAndHistoricalLinksAreNotTraversed() {
        assumeFalse(System.getProperty("os.name").startsWith("Windows"))
        val root = temporary.newFolder()
        val outside = temporary.newFolder()
        val output = File(root, "ultra-flash-app")
        Files.createSymbolicLink(output.toPath(), outside.toPath())
        val error = assertThrows(java.io.IOException::class.java) { UltraStateStorage.flash(root) }
        assertEquals("MAPLESU_STATE_INPUT_LINK", error.message)
        Files.delete(output.toPath())
        Files.createSymbolicLink(File(root, "ultra-flash").toPath(), outside.toPath())
        assertEquals(listOf(output, File(root, "pro-flash")),
            UltraStateStorage.flashReceiptDirectories(output))
    }

    @Test fun recoveryObservationDoesNotCreateAppWorkspace() {
        val root = temporary.newFolder()
        val output = UltraStateStorage.flash(root)
        val boot = original(File(root, "current.img"))
        assertNull(UltraKernelOriginalRecovery(assets).generatedKernelWithDeployment(boot, output))
        assertFalse(output.exists())
    }

    @Test fun generatedReceiptIsReadFromEitherHistoricalDirectory() {
        for (name in listOf("ultra-flash", "pro-flash")) {
            val f = fixture(name)
            val before = snapshot(f.legacy)
            val recovery = UltraKernelOriginalRecovery(assets)
            assertNotNull(name, recovery.installedSpec(f.image, f.current))
            assertArrayEquals(UltraKernelPlan.readKernel(f.base), recovery.generatedKernel(f.image, f.current))
            val restored = recovery.recover(f.image, f.current, emptyList(), File(f.root, "restored"), true)
            assertNotNull(name, restored)
            assertArrayEquals(UltraKernelPlan.readKernel(f.base), UltraKernelPlan.readKernel(restored!!.image))
            assertEquals(before, snapshot(f.legacy))
            assertFalse(f.current.exists())
        }
    }

    @Test fun retainedOriginalFromHistoricalDirectoryIsStillPreferred() {
        val f = fixture("ultra-flash")
        f.base.copyTo(File(f.legacy, "boot-current.img"))
        val restored = UltraKernelOriginalRecovery(assets).recover(f.image, f.current, emptyList(), File(f.root, "restored"))
        assertNotNull(restored)
        assertEquals(UltraKernelOriginalRecovery.Source.LOCAL_PREIMAGE, restored!!.source)
        assertEquals(UltraKernelSpec.sha256(f.base), UltraKernelSpec.sha256(restored.image))
    }

    @Test fun identicalProofAcrossOldAndNewPathsIsDeduplicated() {
        val f = fixture("ultra-flash")
        f.legacy.copyRecursively(f.current)
        assertNotNull(UltraKernelOriginalRecovery(assets).installedSpec(f.image, f.current))
    }

    @Test fun conflictingProofAcrossOldAndNewPathsIsNotSelected() {
        val f = fixture("ultra-flash")
        f.legacy.copyRecursively(f.current)
        val copy = File(f.current, f.receipt.name)
        val json = Json.parseToJsonElement(copy.readText()) as JsonObject
        copy.writeText(buildJsonObject {
            json.forEach { (key, value) -> put(key, value) }
            put("baseBootSha256", "0".repeat(64))
        }.toString())
        assertNull(UltraKernelOriginalRecovery(assets).installedSpec(f.image, f.current))
    }

    private fun snapshot(directory: File) = directory.walkTopDown().filter { it.isFile }
        .associate { it.relativeTo(directory).path to UltraKernelSpec.sha256(it) }

    private fun original(file: File): File {
        val raw = ByteArray(8192).apply {
            "ARMd".toByteArray().copyInto(this, 56)
            "Linux version 6.6.89-android15-workdir-fixture (fixture)".toByteArray().copyInto(this, 128)
        }
        val bytes = ByteArray(12288)
        ByteBuffer.wrap(bytes).order(ByteOrder.LITTLE_ENDIAN).apply {
            put("ANDROID!".toByteArray()); putInt(8, raw.size); putInt(20, 1584); putInt(40, 4)
        }
        raw.copyInto(bytes, 4096)
        file.writeBytes(bytes)
        return file
    }

    private fun fixture(name: String): Fixture {
        val root = temporary.newFolder()
        val base = original(File(root, "base.img"))
        val raw = UltraKernelPlan.readKernel(base)
        val credential = UltraKernelCredential.of("Aa1".repeat(16))
        val plan = UltraKernelPlan.fromRecords(UltraKernelSpec.releaseOf(raw), listOf(
            UltraKernelPlan.PatchRecord("fixture", 1024, ByteArray(48), credential.copySecret()),
            UltraKernelPlan.PatchRecord("path", 2048, ByteArray(UltraKernelCredential.INIT_PATH_FIELD),
                credential.initPathField(UltraKernelCredential.INIT_PATH_FIELD))), credential,
            baseKernelSha256 = UltraKernelSpec.sha256(raw)).let { it.withDerived(it.apply(raw).derived) }
        val text = plan.specText()
        val asset = UltraKernelGeneratedAsset.of(plan, base.length(), 0, text)
        val legacy = File(root, name)
        val candidate = UltraKernelBuilder(legacy).generate(base, asset, UltraKernelSpec.parse(text))
        // Keep the receipt-only compatibility branch distinct from image-owned recovery.
        val component = File(root, "component").apply { writeBytes(UltraKernelPlan.readKernel(candidate.image)) }
        val replacement = File(root, "legacy.img")
        BootImageRebuilder.rebuild(candidate.image, component, replacement, null)
        replacement.copyTo(candidate.image, overwrite = true)
        val receipt = File(legacy, "candidate-${asset.id}.json")
        val json = Json.parseToJsonElement(receipt.readText()) as JsonObject
        receipt.writeText(buildJsonObject {
            json.forEach { (key, value) -> put(key, value) }
            put("candidateBootSha256", UltraKernelSpec.sha256(candidate.image))
            put("candidateImageBytes", candidate.image.length())
        }.toString())
        assertNull(BootImageRebuilder.readRecoveryRecord(candidate.image))
        return Fixture(root, base, legacy, File(root, "ultra-flash-app"), candidate.image, receipt)
    }

    private data class Fixture(val root: File, val base: File, val legacy: File, val current: File,
        val image: File, val receipt: File)
}
