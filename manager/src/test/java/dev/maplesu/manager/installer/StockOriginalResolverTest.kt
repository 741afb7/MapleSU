package dev.maplesu.manager.installer

import dev.maplesu.manager.ultrakernel.*
import java.io.File
import java.io.ByteArrayOutputStream
import java.nio.ByteBuffer
import java.nio.ByteOrder
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import org.junit.Assert.*
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder

class StockOriginalResolverTest {
    @get:Rule val temporary = TemporaryFolder()
    private val release = "6.6.89-android15-stock-fixture"

    @Test fun directInstallUsesAnUnpatchedCurrentImageWithoutAStockDigestPin() {
        val f = fixture()
        f.receipts.listFiles()!!.filter { it.extension == "json" }.forEach { it.delete() }
        val current = File(temporary.newFolder(), "boot.img").apply {
            writeBytes(f.stock.readBytes().also { it[4096 + 2048] = 1 })
        }
        val snapshot = InstallerSnapshot(release, "firmware", "_a", "Enforcing", f.snapshot.partitions + ("boot" to
            f.snapshot.partitions.getValue("boot").copy(sha256 = UltraKernelSpec.sha256(current))))
        val result = directInstall(StockOriginalResolver(f.assets, f.receipts, alternate = {
            error("The unpatched current image must be used before reading another slot")
        }), snapshot, mapOf("boot" to current))
        assertEquals("_a", result.sourceSlot)
        assertArrayEquals(current.readBytes(), result.originals.getValue("boot").readBytes())
    }

    @Test fun directInstallUsesAnUnpatchedAlternateWithoutAStockDigestPin() {
        val f = markedFixture()
        f.receipts.listFiles()!!.filter { it.extension == "json" }.forEach { it.delete() }
        val other = File(temporary.newFolder(), "boot.img").apply {
            writeBytes(f.stock.readBytes().also { it[4096 + 2048] = 1 })
        }
        var calls = 0
        val result = directInstall(StockOriginalResolver(f.assets, f.receipts, alternate = {
            calls++; AlternateSlotImages("_b", mapOf("boot" to other))
        }), f.snapshot, mapOf("boot" to f.live))
        assertEquals(1, calls)
        assertEquals("_b", result.sourceSlot)
        assertEquals("_a", f.snapshot.slotSuffix)
        assertArrayEquals(other.readBytes(), result.originals.getValue("boot").readBytes())
        assertEquals(f.snapshot.partitions.getValue("boot").sha256, UltraKernelSpec.sha256(f.live))
    }

    @Test fun directBootInstallDoesNotRequireAnUnrelatedInitBootBackup() {
        val f = markedFixture()
        f.receipts.listFiles()!!.filter { it.extension == "json" }.forEach { it.delete() }
        val companion = File(temporary.newFolder(), "init_boot.img").apply { writeText("unrelated-backup-mismatch") }
        val snapshot = InstallerSnapshot(release, "firmware", "_a", "Enforcing", f.snapshot.partitions + ("init_boot" to
            BootPartitionSnapshot("init_boot", "", "", companion.length(), UltraKernelSpec.sha256(companion))))
        val result = directInstall(StockOriginalResolver(f.assets, f.receipts, alternate = {
            AlternateSlotImages("_b", mapOf("boot" to f.stock))
        }), snapshot, mapOf("boot" to f.live, "init_boot" to companion))
        assertEquals(setOf("boot"), result.originals.keys)
        assertArrayEquals(f.stock.readBytes(), result.originals.getValue("boot").readBytes())
        assertEquals("unrelated-backup-mismatch", companion.readText())
    }

 @Test fun aKsuSourceWithNoSdkPatchDoesNotRequireItsHistoricalBackup() {
  val archive=ByteArrayOutputStream()
  fun entry(name:String, data:ByteArray) {
   val n=(name+"\u0000").toByteArray()
   val fields=intArrayOf(0,0x81ed,0,0,1,0,data.size,0,0,0,0,n.size,0)
   archive.write(("070701"+fields.joinToString(""){"%08x".format(it)}).toByteArray());archive.write(n)
   while(archive.size()%4!=0)archive.write(0)
   archive.write(data);while(archive.size()%4!=0)archive.write(0)
  }
  entry("init", "fixture init".toByteArray());entry("init.real", "fixture init".toByteArray())
  entry("kernelsu.ko", "fixture ko".toByteArray());entry("maplesu_id", byteArrayOf())
  entry("stock_image.sha1", "a".repeat(40).toByteArray());entry("TRAILER!!!", byteArrayOf())
  val ramdisk=archive.toByteArray();val raw=ByteArray(8192)
  "ARMd".toByteArray().copyInto(raw,56);"Linux version 6.12.69-android16-fixture".toByteArray().copyInto(raw,128)
  val image=File(temporary.newFolder(),"boot.img").apply {writeBytes(ByteArray(16384).also { bytes ->
   ByteBuffer.wrap(bytes).order(ByteOrder.LITTLE_ENDIAN).apply {put("ANDROID!".toByteArray());putInt(8,raw.size);putInt(12,ramdisk.size);putInt(20,1584);putInt(40,4)}
   raw.copyInto(bytes,4096);ramdisk.copyInto(bytes,12288)
  })}
  assertFalse(dev.maplesu.image.RamdiskInspector.inspect(image).malformed)
  assertTrue(dev.maplesu.image.RamdiskInspector.inspect(image).hasMaplesuId)
  assertFalse(dev.maplesu.image.UltraInitBootProducer.recognizes(image))
  val snapshot=InstallerSnapshot("6.12.69-android16-fixture","firmware","_a","Enforcing",mapOf("boot" to BootPartitionSnapshot("boot","","",image.length(),UltraKernelSpec.sha256(image))))
  val result=StockOriginalResolver(UltraKernelMemoryAssets(emptyMap()),null,alternate={error("KSU input must not require a historical backup or another slot")})
   .resolveForInstall(snapshot,mapOf("boot" to image),temporary.newFolder(),"boot")
  assertArrayEquals(image.readBytes(),result.originals.getValue("boot").readBytes())
 }

    @Test fun directInstallSkipsAnOwnedImageWithADamagedInverse() = damagedOwnedInputUsesOtherSlot(false)

    @Test fun directInstallSkipsAnOwnedImageWithADamagedRegionChecksum() = damagedOwnedInputUsesOtherSlot(true)

    private fun damagedOwnedInputUsesOtherSlot(damageRegion: Boolean) {
        val f = fixture()
        val kernel = File(temporary.newFolder(), "kernel.raw").apply { writeBytes(UltraKernelPlan.readKernel(f.live)) }
        val damaged = File(temporary.newFolder(), "boot.img")
        dev.maplesu.image.BootImageRebuilder.rebuild(f.stock, kernel, damaged, ByteArray(256))
        java.io.RandomAccessFile(damaged, "rw").use { file ->
            file.setLength(f.live.length())
            if (damageRegion) {
                val header = dev.maplesu.image.BootImageInspector.inspect(damaged)
                val end = ((header.kernelOffset + header.kernelSize + header.pageSize - 1) / header.pageSize) * header.pageSize
                file.seek(end + 56); file.write(1)
            }
        }
        val before = UltraKernelSpec.sha256(damaged)
        val snapshot = InstallerSnapshot(release, "firmware", "_a", "Enforcing", f.snapshot.partitions + ("boot" to
            f.snapshot.partitions.getValue("boot").copy(sha256 = before)))
        var calls = 0
        val result = directInstall(StockOriginalResolver(f.assets, f.receipts, alternate = {
            calls++; AlternateSlotImages("_b", mapOf("boot" to f.stock))
        }), snapshot, mapOf("boot" to damaged))
        assertEquals(1, calls)
        assertEquals("_b", result.sourceSlot)
        assertArrayEquals(f.stock.readBytes(), result.originals.getValue("boot").readBytes())
        assertEquals(before, UltraKernelSpec.sha256(damaged))
    }

    @Test fun anUnmarkedLegacyPatchedImageIsForwardedWithoutSdkAssetProof() {
        val f = fixture()
        f.receipts.listFiles()!!.filter { it.extension == "json" }.forEach { it.delete() }
        val result = directInstall(StockOriginalResolver(f.assets, f.receipts, alternate = {
            error("A legacy asset proof must not become an input prerequisite")
        }), f.snapshot, mapOf("boot" to f.live))
        assertEquals("_a", result.sourceSlot)
        assertArrayEquals(f.live.readBytes(), result.originals.getValue("boot").readBytes())
    }

    private fun directInstall(resolver: StockOriginalResolver, snapshot: InstallerSnapshot,
                              live: Map<String, File>) =
        resolver.resolveForInstall(snapshot, live, temporary.newFolder(), "boot")

    @Test fun directInstallChoosesTheActualOtherSlotInputWithoutRequiringTheRunningBuildBanner() {
        val f = markedFixture()
        f.receipts.listFiles()!!.filter { it.extension == "json" }.forEach { it.delete() }
        val other = File(temporary.newFolder(), "boot.img").apply {
            writeBytes(f.stock.readBytes().also {
                "Linux version ${release.replace("6.6.89", "6.6.66")}".toByteArray().copyInto(it, 4096 + 128)
            })
        }
        val result = directInstall(StockOriginalResolver(f.assets, f.receipts, alternate = {
            AlternateSlotImages("_b", mapOf("boot" to other))
        }), f.snapshot, mapOf("boot" to f.live))
        assertArrayEquals(other.readBytes(), result.originals.getValue("boot").readBytes())
        assertEquals("_b", result.sourceSlot)
    }

    @Test fun directInstallForwardsTheCurrentSdkImageWhenBothSlotsArePatched() {
        val f = markedFixture()
        f.receipts.listFiles()!!.filter { it.extension == "json" }.forEach { it.delete() }
        val result = directInstall(StockOriginalResolver(f.assets, f.receipts, alternate = {
            AlternateSlotImages("_b", mapOf("boot" to f.live))
        }), f.snapshot, mapOf("boot" to f.live))
        assertEquals("_a", result.sourceSlot)
        assertArrayEquals(f.live.readBytes(), result.originals.getValue("boot").readBytes())
    }

    @Test fun directInstallKeepsCancellationInsteadOfReplayingAnotherSourceRead() {
        val f = markedFixture()
        f.receipts.listFiles()!!.filter { it.extension == "json" }.forEach { it.delete() }
        var calls = 0
        assertThrows(java.util.concurrent.CancellationException::class.java) {
            directInstall(StockOriginalResolver(f.assets, f.receipts, alternate = {
                calls++; throw java.util.concurrent.CancellationException("cancelled")
            }), f.snapshot, mapOf("boot" to f.live))
        }
        assertEquals(1, calls)
    }

    @Test fun directInstallRejectsAChangedCurrentPreimage() {
        val f = fixture()
        f.receipts.listFiles()!!.filter { it.extension == "json" }.forEach { it.delete() }
        assertError("INSTALLER_IMAGE_CHANGED") {
            directInstall(StockOriginalResolver(f.assets, f.receipts), f.snapshot, mapOf("boot" to f.stock))
        }
    }

    @Test fun directInstallCanReadTheOtherSlotWhenTheCurrentContainerIsNotAPatchInput() {
        val f = fixture()
        val damaged = File(temporary.newFolder(), "boot.img").apply { writeBytes(ByteArray(f.live.length().toInt())) }
        val snapshot = InstallerSnapshot(release, "firmware", "_a", "Enforcing", f.snapshot.partitions +
            ("boot" to f.snapshot.partitions.getValue("boot").copy(sha256 = UltraKernelSpec.sha256(damaged))))
        val result = directInstall(StockOriginalResolver(f.assets, f.receipts, alternate = {
            AlternateSlotImages("_b", mapOf("boot" to f.stock))
        }), snapshot, mapOf("boot" to damaged))
        assertEquals("_b", result.sourceSlot)
        assertArrayEquals(f.stock.readBytes(), result.originals.getValue("boot").readBytes())
    }

    @Test fun directInitBootInstallSelectsOnlyInitBootAndDoesNotInspectBootRecovery() {
        val f = fixture()
        val trailer = ("070701" + "00000000".repeat(11) + "0000000b00000000" + "TRAILER!!!\u0000")
            .toByteArray().copyOf(124)
        val init = File(temporary.newFolder(), "init_boot.img").apply {
            writeBytes(ByteArray(8192).also { image ->
                ByteBuffer.wrap(image).order(ByteOrder.LITTLE_ENDIAN).apply {
                    put("ANDROID!".toByteArray()); putInt(12, trailer.size); putInt(20, 1584); putInt(40, 4)
                }
                trailer.copyInto(image, 4096)
            })
        }
        val snapshot = InstallerSnapshot(release, "firmware", "_a", "Enforcing", f.snapshot.partitions +
            ("init_boot" to BootPartitionSnapshot("init_boot", "", "", init.length(), UltraKernelSpec.sha256(init))))
        val result = StockOriginalResolver(f.assets, f.receipts, alternate = {
            error("An unpatched current init_boot is already available")
        }).resolveForInstall(snapshot, mapOf("boot" to f.live, "init_boot" to init), temporary.newFolder(), "init_boot")
        assertEquals(setOf("init_boot"), result.originals.keys)
        assertArrayEquals(init.readBytes(), result.originals.getValue("init_boot").readBytes())
    }

    @Test fun exactReceiptRestoresBeforeTryingAnotherSlotAndKeepsTheLivePreimage() {
        val f = fixture()
        val before = UltraKernelSpec.sha256(f.live)
        var alternateCalls = 0
        val resolved = StockOriginalResolver(f.assets, f.receipts, alternate = {
            alternateCalls++; error("alternate slot should not be read")
        }).resolve(f.snapshot, mapOf("boot" to f.live), temporary.newFolder())
        assertEquals("maplesu-receipt", resolved.family)
        assertEquals(ImageRestorationKind.EXACT_STOCK, resolved.kind)
        assertEquals("_a", resolved.sourceSlot)
        assertEquals(UltraKernelSpec.sha256(f.stock), UltraKernelSpec.sha256(resolved.originals.getValue("boot")))
        assertEquals(before, UltraKernelSpec.sha256(f.live))
        assertEquals(0, alternateCalls)
    }

    @Test fun explicitBootRestoreDoesNotRequireOrInspectTheNonTargetInitBoot() {
        val f = fixture()
        val companion = File(temporary.newFolder(), "third-party-init.img").apply { writeText("third-party-marker") }
        val snapshot = InstallerSnapshot(release, "firmware", "_a", "Enforcing", f.snapshot.partitions +
            ("init_boot" to BootPartitionSnapshot("init_boot", "", "", companion.length(), UltraKernelSpec.sha256(companion))))
        val result = StockOriginalResolver(f.assets, f.receipts).resolveForRestore(snapshot,
            mapOf("boot" to f.live, "init_boot" to companion), temporary.newFolder(), setOf("boot"))
        assertEquals(setOf("boot"), result.originals.keys)
        assertEquals(ImageRestorationKind.EXACT_STOCK, result.kind)
        assertArrayEquals(f.stock.readBytes(), result.originals.getValue("boot").readBytes())
        assertEquals("third-party-marker", companion.readText())
    }

    @Test fun explicitRestoreRejectsEmptyTargetsAndMissingTargetProof() {
        val f = fixture()
        assertError("INSTALLER_STOCK_TARGETS_INVALID") {
            StockOriginalResolver(f.assets, f.receipts).resolveForRestore(f.snapshot,
                mapOf("boot" to f.live), temporary.newFolder(), emptySet())
        }
        assertError("INSTALLER_STOCK_BACKUP_UNAVAILABLE") {
            StockOriginalResolver(null, null).resolveForRestore(f.snapshot,
                mapOf("boot" to f.stock), temporary.newFolder(), setOf("boot"))
        }
    }

    @Test fun historicalGeneratedBaselineIsRecoveredWithoutMutatingEitherPermanentCopy() {
        val f = fixture()
        val control = temporary.newFolder()
        val mirrors = temporary.newFolder()
        val clean = BaselineCleanlinessPort { images, _, _ ->
            BaselineCleanReport(true, dev.maplesu.manager.workmode.switch.PatchMarkers(),
                images.keys.associateWith { true }, emptyList(), "")
        }
        val directory = NativeStockBaseline.publish(f.snapshot, mapOf("boot" to f.live), control, mirrors, clean)!!
        val before = UltraKernelSpec.sha256(f.live)
        val restored = NativeStockBaseline.originals(f.snapshot, temporary.newFolder(), control, mirrors,
            clean, f.assets, receipts = f.receipts)!!
        assertEquals(UltraKernelSpec.sha256(f.stock), UltraKernelSpec.sha256(restored.getValue("boot")))
        assertEquals(before, UltraKernelSpec.sha256(File(directory, "boot.img")))
        assertEquals(before, UltraKernelSpec.sha256(File(mirrors, "${File(directory).name}/boot.img")))
        assertEquals(before, UltraKernelSpec.sha256(f.live))
    }

    @Test fun missingReceiptTriesTheOtherSlotWithoutChangingTheTargetSlot() {
        val f = fixture()
        f.receipts.listFiles()!!.filter { it.extension == "json" }.forEach { it.delete() }
        var calls = 0
        val result = StockOriginalResolver(f.assets, f.receipts, alternate = {
            calls++; AlternateSlotImages("_b", mapOf("boot" to f.stock))
        }).resolve(f.snapshot, mapOf("boot" to f.live), temporary.newFolder())
        assertEquals(1, calls)
        assertEquals("alternate-slot", result.family)
        assertEquals("_b", result.sourceSlot)
        assertEquals("_a", f.snapshot.slotSuffix)
        assertEquals(UltraKernelSpec.sha256(f.stock), UltraKernelSpec.sha256(result.originals.getValue("boot")))
    }

    @Test fun provenCurrentSlotOriginalDoesNotDependOnTheInactiveSlot() {
        val f = fixture()
        f.receipts.listFiles()!!.filter { it.extension == "json" }.forEach { it.delete() }
        val snapshot = InstallerSnapshot(release, "firmware", "_a", "Enforcing", mapOf(
            "boot" to f.snapshot.partitions.getValue("boot").copy(sha256 = UltraKernelSpec.sha256(f.stock))))
        var calls = 0
        val result = StockOriginalResolver(f.assets, f.receipts, alternate = {
            calls++; error("INSTALLER_STOCK_SLOT_MISMATCH")
        }).resolve(snapshot, mapOf("boot" to f.stock), temporary.newFolder())
        assertEquals(0, calls)
        assertEquals("current-slot", result.family)
        assertEquals("_a", result.sourceSlot)
        assertArrayEquals(f.stock.readBytes(), result.originals.getValue("boot").readBytes())
        assertEquals(snapshot.partitions.getValue("boot").sha256, UltraKernelSpec.sha256(f.stock))
    }

    @Test fun aMarkerlessCurrentKernelStillNeedsAnOriginalProof() {
        val f = fixture()
        f.receipts.listFiles()!!.filter { it.extension == "json" }.forEach { it.delete() }
        val changed = File(temporary.newFolder(), "boot.img").apply {
            writeBytes(f.stock.readBytes().also { it[4096 + 2048] = 1 })
        }
        val snapshot = InstallerSnapshot(release, "firmware", "_a", "Enforcing", mapOf(
            "boot" to f.snapshot.partitions.getValue("boot").copy(sha256 = UltraKernelSpec.sha256(changed))))
        assertError("INSTALLER_STOCK_BACKUP_UNAVAILABLE") {
            StockOriginalResolver(f.assets, f.receipts).resolve(snapshot,
                mapOf("boot" to changed), temporary.newFolder())
        }
    }

    @Test fun anExactlyProvenCompactOriginalIsZeroPaddedToTheActualPartitionSize() {
        val f = fixture(sourceSize = 12_288, partitionSize = 16_384)
        val result = StockOriginalResolver(f.assets, f.receipts).resolve(f.snapshot,
            mapOf("boot" to f.live), temporary.newFolder())
        assertEquals("maplesu-receipt", result.family)
        assertArrayEquals(f.stock.readBytes().copyOf(16_384), result.originals.getValue("boot").readBytes())
        assertEquals(UltraKernelSpec.sha256(f.live), f.snapshot.partitions.getValue("boot").sha256)
    }

    @Test fun previousOtaInTheOtherSlotIsRejectedEvenWhenTheSeriesAndSizeMatch() {
        val f = fixture()
        val old = File(temporary.newFolder(), "boot.img").apply {
            writeBytes(f.stock.readBytes().also { bytes ->
                val banner = "Linux version $release".toByteArray()
                val replacement = "Linux version ${release.replace("6.6.89", "6.6.66")}".toByteArray()
                replacement.copyInto(bytes, 4096 + 128)
                assertEquals(banner.size, replacement.size)
            })
        }
        assertError("INSTALLER_STOCK_SLOT_MISMATCH") {
            resolverWithoutReceipt(f, AlternateSlotImages("_b", mapOf("boot" to old)))
                .resolve(f.snapshot, mapOf("boot" to f.live), temporary.newFolder())
        }
    }

    @Test fun sameBannerAndMarkerlessRamdiskDoNotProveAnUnrecognisedKernelOriginal() {
        val f = fixture()
        val changed = File(temporary.newFolder(), "boot.img").apply {
            writeBytes(f.stock.readBytes().also { it[4096 + 2048] = 1 })
        }
        assertError("INSTALLER_STOCK_SLOT_UNVERIFIED") {
            resolverWithoutReceipt(f, AlternateSlotImages("_b", mapOf("boot" to changed)))
                .resolve(f.snapshot, mapOf("boot" to f.live), temporary.newFolder())
        }
    }

    @Test fun anotherSlotMayNotSupplyAnAlreadyPatchedKernel() {
        val f = fixture()
        assertError("INSTALLER_STOCK_SLOT_UNVERIFIED") {
            resolverWithoutReceipt(f, AlternateSlotImages("_b", mapOf("boot" to f.live)))
                .resolve(f.snapshot, mapOf("boot" to f.live), temporary.newFolder())
        }
    }

    @Test fun anotherSlotMustActuallyBeTheOppositeSlot() {
        val f = fixture()
        for (slot in listOf("_a", "", "_c")) assertError("INSTALLER_STOCK_SLOT_MISMATCH") {
            resolverWithoutReceipt(f, AlternateSlotImages(slot, mapOf("boot" to f.stock)))
                .resolve(f.snapshot, mapOf("boot" to f.live), temporary.newFolder())
        }
    }

    @Test fun slotlessDeviceDoesNotReadAnInventedSlot() {
        val f = fixture()
        val snapshot = InstallerSnapshot(release, "firmware", "", "Unknown", f.snapshot.partitions)
        var called = false
        f.receipts.listFiles()!!.filter { it.extension == "json" }.forEach { it.delete() }
        assertError("INSTALLER_STOCK_BACKUP_UNAVAILABLE") {
            StockOriginalResolver(f.assets, f.receipts, alternate = { called = true; null })
                .resolve(snapshot, mapOf("boot" to f.live), temporary.newFolder())
        }
        assertFalse(called)
    }

    @Test fun wrongPartitionSizeAndMissingCompanionCannotBecomeOriginals() {
        val f = fixture()
        val truncated = File(temporary.newFolder(), "boot.img").apply { writeBytes(f.stock.readBytes().copyOf(8192)) }
        assertError("INSTALLER_STOCK_SLOT_MISMATCH") {
            resolverWithoutReceipt(f, AlternateSlotImages("_b", mapOf("boot" to truncated)))
                .resolve(f.snapshot, mapOf("boot" to f.live), temporary.newFolder())
        }
        val snapshot = InstallerSnapshot(release, "firmware", "_a", "Unknown", f.snapshot.partitions +
            ("init_boot" to BootPartitionSnapshot("init_boot", "", "", 4096, "a".repeat(64))))
        assertError("INSTALLER_STOCK_SLOT_MISMATCH") {
            resolverWithoutReceipt(f, AlternateSlotImages("_b", mapOf("boot" to f.stock)))
                .resolve(snapshot, mapOf("boot" to f.live), temporary.newFolder())
        }
    }

    private fun resolverWithoutReceipt(f: Fixture, source: AlternateSlotImages): StockOriginalResolver {
        f.receipts.listFiles()!!.filter { it.extension == "json" }.forEach { it.delete() }
        return StockOriginalResolver(f.assets, f.receipts, alternate = { source })
    }

    private fun assertError(code: String, body: () -> Unit) {
        assertEquals(code, assertThrows(IllegalStateException::class.java, body).message)
    }

    /** Source preference uses a public image marker, not a catalog-dependent patch proof. */
    private fun markedFixture(): Fixture {
        val f = fixture()
        val live = File(temporary.newFolder(), "marked-live.img").apply { writeBytes(f.live.readBytes()) }
        val header = dev.maplesu.image.BootImageInspector.inspect(live)
        val end = ((header.kernelOffset + header.kernelSize + header.pageSize - 1) / header.pageSize) * header.pageSize
        java.io.RandomAccessFile(live, "rw").use { file ->
            file.seek(end); file.write(byteArrayOf(77, 83, 85, 82, 82, 69, 71, 0))
        }
        val row = f.snapshot.partitions.getValue("boot").copy(sha256 = UltraKernelSpec.sha256(live))
        return Fixture(f.stock, live, f.assets, f.receipts, InstallerSnapshot(release, "firmware", "_a", "Enforcing", mapOf("boot" to row)))
    }

    private fun fixture(sourceSize: Int = 16_384, partitionSize: Int = sourceSize): Fixture {
        val directory = temporary.newFolder()
        val raw = ByteArray(8192).apply {
            "ARMd".toByteArray().copyInto(this, 56)
            "Linux version $release (fixture)".toByteArray().copyInto(this, 128)
        }
        val text = "#kernel=$release\n1024|00|01"
        val spec = UltraKernelSpec.parse(text)
        val assetPath = "ultra-kernels/releases/$release"
        val meta = buildJsonObject {
            put("schema", 1); put("kernelRelease", release); put("id", "fixture")
            put("spec", "fixture.spec"); put("specSha256", UltraKernelSpec.sha256(text.toByteArray()))
            put("patchCount", 1); put("baseKernelSha256", UltraKernelSpec.sha256(raw))
            put("expectedKernelSha256", UltraKernelSpec.sha256(spec.apply(raw).kernel))
            put("expectedImageSize", 16_384); put("verification", "experimental"); put("source", "model")
        }
        val assets = UltraKernelMemoryAssets(mapOf("$assetPath/meta.json" to meta.toString().toByteArray(),
            "$assetPath/fixture.spec" to text.toByteArray()))
        val stock = File(directory, "stock.img").apply {
            val image = ByteArray(sourceSize)
            ByteBuffer.wrap(image).order(ByteOrder.LITTLE_ENDIAN).apply {
                put("ANDROID!".toByteArray()); putInt(8, raw.size); putInt(20, 1584); putInt(40, 4)
            }
            raw.copyInto(image, 4096)
            writeBytes(image)
        }
        val receipts = File(directory, "receipts")
        val asset = UltraKernelReleaseCatalog.load(assets).assetsFor(release).single()
        val candidate = UltraKernelBuilder(receipts).generate(stock, asset, spec)
        val live = File(directory, "live.img").apply { writeBytes(candidate.image.readBytes().copyOf(partitionSize)) }
        return Fixture(stock, live, assets, receipts, InstallerSnapshot(release, "firmware", "_a", "Enforcing", mapOf(
            "boot" to BootPartitionSnapshot("boot", "/dev/block/by-name/boot_a", "/dev/block/boot", live.length(), UltraKernelSpec.sha256(live)))))
    }

    private class Fixture(val stock: File, val live: File, val assets: UltraKernelAssetSource,
        val receipts: File, val snapshot: InstallerSnapshot)
}
