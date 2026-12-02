package dev.maplesu.manager.ultrakernel

import kotlinx.serialization.json.*
import java.io.ByteArrayInputStream
import java.io.ByteArrayOutputStream
import java.io.File
import java.io.FileNotFoundException
import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.util.zip.GZIPOutputStream
import org.junit.Assert.*
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder

class UltraInitBootVariantSelectionTest {
    @get:Rule val temp = TemporaryFolder()
    private val producer = Class.forName("dev.maplesu.image.UltraInitBootProducerTest")
    @Suppress("UNCHECKED_CAST")
    private fun component(page: Int = 4096, cfi: String = "kcfi"): Map<String, ByteArray> {
        val source = producer.getDeclaredMethod("kmiBundle").apply { isAccessible = true }
            .invoke(null) as Map<String, ByteArray>
        return source.toMutableMap().apply {
            this["manifest.json"] = getValue("manifest.json").decodeToString()
                .replace("\"pageSize\":4096", "\"pageSize\":$page")
                .replace("\"cfiMode\":\"kcfi\"", "\"cfiMode\":\"$cfi\"")
                .replace("\"metadataDisplacement\":4064", "\"metadataDisplacement\":${page-32}").toByteArray()
        }
    }
    private fun assets(vararg bundles: Map<String, ByteArray>): MutableMap<String, ByteArray> {
        val files = linkedMapOf<String, ByteArray>()
        val rows = bundles.map { bundle ->
            val encoded = bundle.getValue("manifest.json")
            val fields = Json.parseToJsonElement(encoded.decodeToString()).jsonObject
            val hash = UltraKernelSpec.sha256(encoded)
            val prefix = "components/$hash/"
            bundle.forEach { (name, bytes) -> files["ultra-init-bridge/$prefix$name"] = bytes }
            buildJsonObject {
                listOf("kmi", "architecture", "pageSize", "cfiMode").forEach { put(it, fields.getValue(it)) }
                put("manifestSha256", hash); put("prefix", prefix)
            }
        }
        files["ultra-init-bridge/catalog-kmi.json"] = buildJsonObject {
            put("schema", "maplesu-init-bridge-catalog/2"); put("sourceGenerationSha256", "a".repeat(64))
            put("components", JsonArray(rows))
        }.toString().toByteArray()
        return files
    }
    private fun kernel(page: Int = 4096, config: String? = null, legacy: Boolean = false,
        release: String = "6.6.1-android15-1-fixture"): ByteArray {
        val symbols = if (legacy) mapOf(1000 to ("__cfi_check" to 0xe000), 1001 to ("__cfi_slowpath" to 0xe100)) else emptyMap()
        val type = UltraKernelKallsymsLayoutTest::class.java
        val method = type.getDeclaredMethod("fixture", Boolean::class.javaPrimitiveType,
            Int::class.javaPrimitiveType, Int::class.javaPrimitiveType, Int::class.javaPrimitiveType, Map::class.java)
            .apply { isAccessible = true }
        val raw = (method.invoke(type.getDeclaredConstructor().newInstance(), false, 1025, 0xf000, 0, symbols) as ByteArray)
            .copyOf(0x12000)
        ByteBuffer.wrap(raw).order(ByteOrder.LITTLE_ENDIAN).putLong(24, when(page) {4096 -> 2L; 16384 -> 4L; 65536 -> 6L; else -> 0L})
        "Linux version $release (fixture)\n".toByteArray().copyInto(raw, 0x10000)
        if (config != null) {
            val compressed = ByteArrayOutputStream().also { bytes -> GZIPOutputStream(bytes).use { it.write(config.toByteArray()) } }.toByteArray()
            ("IKCFG_ST".toByteArray() + compressed + "IKCFG_ED".toByteArray()).copyInto(raw, 0x10100)
        }
        return raw
    }
    private fun boot(kernel: ByteArray): File {
        val bytes = producer.getDeclaredMethod("image", ByteArray::class.java, ByteArray::class.java)
            .apply { isAccessible = true }.invoke(null, kernel, ByteArray(0)) as ByteArray
        return temp.newFile().apply { writeBytes(bytes) }
    }
    private fun select(page: Int, files: Map<String, ByteArray>, config: String? = null, legacy: Boolean = false) =
        UltraKernelFlow.artifactForKernelBoot(temp.newFolder(), { name ->
            ByteArrayInputStream(files[name] ?: throw FileNotFoundException(name))
        }, boot(kernel(page, config, legacy)))
    private fun cfiConfig(enabled: Boolean) = if(enabled) "CONFIG_CFI=y\n" else "# CONFIG_CFI is not set\n# CONFIG_CFI_CLANG is not set\n"

    private fun selectRaw(raw: ByteArray, files: Map<String, ByteArray>) = UltraKernelFlow.artifactForKernelBoot(
        temp.newFolder(), { name -> ByteArrayInputStream(files[name] ?: throw FileNotFoundException(name)) }, boot(raw))
    @Test fun vendorReleaseWithoutAndroidBannerSelectsItsActualSeries() {
        val artifact = selectRaw(kernel(release="6.6.237-vendor-fixture"), assets(component()))!!
        assertEquals("android15-6.6", artifact.component.kmi)
    }
    @Test fun vendorSeriesSelectionStillMatchesTheActualPage() {
        assertNull(selectRaw(kernel(page=16384, release="6.6.237-vendor-fixture"), assets(component())))
    }
    @Test fun explicitAndroidKmiDoesNotFallBackToAnotherGeneration() {
        assertNull(selectRaw(kernel(release="6.6.237-android16-1-fixture"), assets(component())))
    }
    @Test fun corruptOptionalConfigDoesNotCreateANewGate() {
        val raw=kernel().apply { ("IKCFG_ST".toByteArray()+byteArrayOf(1,2,3)+"IKCFG_ED".toByteArray()).copyInto(this,0x10100) }
        assertEquals(4096,selectRaw(raw,assets(component()))!!.component.pageSize)
    }
    @Test fun corruptOptionalConfigRetainsCfiAmbiguity() {
        val raw=kernel().apply { ("IKCFG_ST".toByteArray()+byteArrayOf(1,2,3)+"IKCFG_ED".toByteArray()).copyInto(this,0x10100) }
        assertEquals("ULTRA_INIT_KMI_COMPONENT_AMBIGUOUS:android15-6.6",runCatching {selectRaw(raw,assets(component(),component(cfi="none")))}.exceptionOrNull()?.message)
    }
    @Test fun unreadableOptionalKallsymsDoesNotCreateANewGate() {
        val raw=kernel(config=cfiConfig(true)).apply { java.util.Arrays.fill(this,4096,0xf000,0.toByte()) }
        assertEquals(4096,selectRaw(raw,assets(component()))!!.component.pageSize)
    }

    @Test fun paired4kSelects4kAmongPageVariants() { assertEquals(4096, select(4096, assets(component(), component(16384)))!!.component.pageSize) }
    @Test fun paired16kSelects16kAmongPageVariants() { assertEquals(16384, select(16384, assets(component(), component(16384)))!!.component.pageSize) }
    @Test fun paired64kSelects64kAmongPageVariants() { assertEquals(65536, select(65536, assets(component(), component(65536)))!!.component.pageSize) }
    @Test fun onlyWrongPageIsUnavailable() { assertNull(select(16384, assets(component()))) }
    @Test fun actualDisabledCfiSelectsNone() { assertEquals("none", select(4096, assets(component(), component(cfi="none")), cfiConfig(false))!!.component.cfiMode) }
    @Test fun actualKcfiSelectsKcfi() { assertEquals("kcfi", select(4096, assets(component(), component(cfi="none")), cfiConfig(true))!!.component.cfiMode) }
    @Test fun actualLegacySymbolsSelectLegacy() { assertEquals("legacy-lto-cfi", select(4096, assets(component(), component(cfi="legacy-lto-cfi")), cfiConfig(true), true)!!.component.cfiMode) }
    @Test fun onlyWrongCfiIsUnavailable() { assertNull(select(4096, assets(component()), cfiConfig(false))) }
    @Test fun missingConfigRetainsRealCfiAmbiguity() {
        assertEquals("ULTRA_INIT_KMI_COMPONENT_AMBIGUOUS:android15-6.6", runCatching {select(4096,assets(component(),component(cfi="none")))}.exceptionOrNull()?.message)
    }
    @Test fun unspecifiedPageRetainsRealPageAmbiguity() {
        assertEquals("ULTRA_INIT_KMI_COMPONENT_AMBIGUOUS:android15-6.6", runCatching {select(0,assets(component(),component(16384)))}.exceptionOrNull()?.message)
    }
    @Test fun onlySelectedVariantAssetsAreRead() {
        val wrong=component(16384); val files=assets(component(),wrong)
        val prefix="ultra-init-bridge/components/${UltraKernelSpec.sha256(wrong.getValue("manifest.json"))}/"
        files.keys.filter {it.startsWith(prefix)}.toList().forEach {files.remove(it)}
        assertEquals(4096,select(4096,files)!!.component.pageSize)
    }
}
