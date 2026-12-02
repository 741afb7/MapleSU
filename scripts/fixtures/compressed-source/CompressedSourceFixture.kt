package dev.maplesu.manager.ultrakernel

import java.io.File
import java.nio.ByteBuffer
import java.nio.ByteOrder
import kotlinx.serialization.json.*

fun main(args: Array<String>) {
    val out = File(args.single()).apply { check(isDirectory) }
    val image = ByteArray(69632)
    val b = ByteBuffer.wrap(image).order(ByteOrder.LITTLE_ENDIAN)
    b.putShort(0, 0x5a4d); b.putInt(56, 0x644d5241); b.putInt(60, 64)
    b.putInt(64, 0x4550); b.putShort(68, 0xaa64.toShort()); b.putShort(70, 1)
    b.putShort(84, 160); b.putShort(88, 0x20b); b.putInt(104, 65536)
    b.putInt(148, 65536); b.putInt(196, 6)
    b.putInt(260, 65536); b.putInt(264, 4096); b.putInt(268, 65536)
    for (at in 288 until 65536 step 4) b.putInt(at, UltraKernelA64.NOP)
    fun symbols(occupied: Boolean = false) = object : UltraKernelSymbols {
        override val imageSize = image.size
        override fun offsetOf(name: String) = when (name) { "_text" -> 0; "_stext" -> 65536; else -> null }
        override fun isSymbolStart(value: Int) = value == 0 || value == 65536
        override fun nextOffset(offset: Int): Int? = null
        override fun hasSymbolIn(start: Int, end: Int) = occupied
        override val summary = "static EFI header fixture"
    }
    check(UltraKernelCompressedSource.headerPadding(image, symbols()) == 288 until 65536)
    check(UltraKernelCompressedSource.headerPadding(image, symbols(true)) == null)
    val mutations = listOf(200 to 512, 76 to 512, 260 to 0, 268 to 0, 288 to 0xd65f03c0.toInt(),
        148 to 0, 196 to Int.MAX_VALUE, 60 to Int.MAX_VALUE)
    for ((offset, value) in mutations) {
        val copy = image.copyOf()
        ByteBuffer.wrap(copy).order(ByteOrder.LITTLE_ENDIAN).putInt(offset, value)
        check(UltraKernelCompressedSource.headerPadding(copy, symbols()) == null) { "HEADER_MUTATION:$offset" }
    }
    val initImage = ByteArray(196608)
    val initNames = mapOf("__initdata_begin" to 65536, "__rela_start" to 120000, "__rela_end" to 120168,
        "__relr_start" to 120168, "__relr_end" to 126976, "__initdata_end" to 131072,
        "__init_end" to 131072, "_data" to 131072)
    fun initSymbols(names: Map<String, Int> = initNames, occupied: Boolean = false) = object : UltraKernelSymbols {
        override val imageSize = initImage.size
        override fun offsetOf(name: String) = names[name]
        override fun isSymbolStart(value: Int) = value in names.values
        override fun nextOffset(offset: Int): Int? = null
        override fun hasSymbolIn(start: Int, end: Int) = occupied
        override val summary = "init relocation tail fixture"
    }
    check(UltraKernelCompressedSource.initDataPadding(initImage, initSymbols()) == 126976 until 131072)
    check(UltraKernelCompressedSource.initDataPadding(initImage, initSymbols(occupied = true)) == null)
    for (name in listOf("__relr_end", "__init_end", "__initdata_end", "_data"))
        check(UltraKernelCompressedSource.initDataPadding(initImage, initSymbols(initNames - name)) == null)
    check(UltraKernelCompressedSource.initDataPadding(initImage,
        initSymbols(initNames + ("__relr_end" to 120000))) == null)
    initImage[130000] = 1
    check(UltraKernelCompressedSource.initDataPadding(initImage, initSymbols()) == null)
    val sections = listOf(ByteArray(24579) { ((it * 13) xor (it / 17)).toByte() }, ByteArray(513) { (it % 9).toByte() })
    for (at in 0 until sections[0].size - 4 step 28)
        UltraKernelA64.writeLe32(sections[0], at, (0x94000000L or ((at * 7) and 0x03ffffff).toLong()))
    val encoded = UltraKernelCompressedSource.encode(sections)
    val original = ByteArray(encoded.bytes)
    sections.forEachIndexed { index, bytes -> bytes.copyInto(original, encoded.offsets[index]) }
    File(out, "encoded.xz").writeBytes(encoded.encoded)
    File(out, "original.bin").writeBytes(original)
    val api = UltraKernelCompressedSource.Api(0x22000, 0x23000, 0x24000, 0x25000, 0x26000, 0x27000, 0x28000)
    val code = UltraKernelCompressedSource.bootStart(0x10000, 0x20000, 0x21000, 0x7000, 0x8000,
        3, encoded.encoded.size, encoded.bytes, 12, api)
    check(code.size % 4 == 0 && (code.indices step 4).all {
        UltraKernelA64Verify.isInstruction(UltraKernelA64.le32Bits(code, it))
    })
    val another = UltraKernelCompressedSource.bootStart(0x18000, 0x30000, 0x31000, 0x7770, 0x8880,
        256, 1, 1048576, 16, api)
    check(another.size == code.size)
    File(out, "boot-start.bin").writeBytes(code)
    File(out, "FIXTURE.json").writeText(buildJsonObject {
        put("encodedBytes", encoded.encoded.size); put("sourceBytes", encoded.bytes)
        put("codeBytes", code.size); put("headerAssertions", 10); put("initTailAssertions", 8)
        put("sectionOffsets", JsonArray(encoded.offsets.map(::JsonPrimitive)))
    }.toString() + "\n")
    println("COMPRESSED_SOURCE_FIXTURE_PASS headerAssertions=10 codeBytes=${code.size} encodedBytes=${encoded.encoded.size}")
}
