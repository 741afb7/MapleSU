package dev.maplesu.manager.ultrakernel

import java.io.ByteArrayOutputStream
import java.io.File
import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.util.zip.CRC32
import org.tukaani.xz.XZInputStream

/** Inspect the actual generator's materializer input, not its intermediate verified ELF. */
fun main(args: Array<String>) {
    require(args.size == 3)
    val input = File(args[0])
    val kernel = input.readBytes()
    val originalHash = UltraKernelSpec.sha256(kernel)
    val assets = UltraKernelFileAssets(File(args[1]))
    val profileSymbols = UltraKernelKallsymsTable.decode(kernel)
    val symbols = UltraKernelExecveEntry.resolve(profileSymbols, kernel)
    val payload = UltraKernelManagerClaimPayload.load(assets, UltraKernelSpec.releaseOf(kernel), kernel, symbols)
    val facts = requireNotNull(payload.referenceAbi?.taskProfile)
    val implementation = requireNotNull(facts.implementation)
    check(implementation.present)
    val elfHash = UltraKernelSpec.sha256(payload.elf)
    val proof = UltraKernelTaskProfileTarget.derive(kernel, profileSymbols, facts)
    check(proof.complete) { "TASK_PROFILE_FIXTURE_PROOF:${proof.missing}" }
    val plan = UltraKernelSpecGenerator(managerClaimAssets = assets).generate(kernel)
    fun record(role: String) = plan.records.single { it.role == "manager_claim:$role" }.replacement
    fun word(bytes: ByteArray, at: Int) = ByteBuffer.wrap(bytes).order(ByteOrder.LITTLE_ENDIAN).getInt(at)
    val descriptor = record("descriptor")
    check(word(descriptor, 0) == 0x4355534d)
    val compressed = word(descriptor, 4) == 4
    val source = if (compressed) {
        val encoded = ByteArrayOutputStream()
        plan.records.filter { it.role.startsWith("manager_claim:compressed_source:") }
            .forEach { encoded.write(it.replacement) }
        XZInputStream(encoded.toByteArray().inputStream()).use { it.readBytes() }.apply {
            check(size == word(descriptor, 52))
            for (at in indices step 4) {
                val instruction = word(this, at)
                if (instruction and 0xfc000000.toInt() == 0x94000000.toInt())
                    ByteBuffer.wrap(this).order(ByteOrder.LITTLE_ENDIAN).putInt(at,
                        0x94000000.toInt() or ((instruction - at / 4) and 0x03ffffff))
            }
        }
    } else null
    val table = record("chunk_table")
    val memory = ByteArray(word(descriptor, 16))
    val applied = plan.apply(kernel).kernel
    val crc = CRC32()
    var chunk = 0
    repeat(word(descriptor, 24)) { index ->
        val at = (if (compressed) 56 else 52) + index * 16
        val destination = word(descriptor, at)
        val size = word(descriptor, at + 4)
        var copied = 0
        while (copied < size) {
            val offset = word(table, chunk * 8)
            val bytes = word(table, chunk * 8 + 4)
            check(bytes > 0 && bytes <= size - copied)
            (source ?: applied).copyInto(memory, destination + copied, offset, offset + bytes)
            copied += bytes
            chunk++
        }
        crc.update(memory, destination, size)
    }
    check(chunk == word(descriptor, 28) && crc.value.toInt() == word(descriptor, 40))
    val expected = listOf(implementation.target to UltraKernelTaskProfileTarget.targetBytes(proof),
        implementation.marker to UltraKernelTaskProfileTarget.markerBytes(proof))
    for ((binding, bytes) in expected) {
        val delivered = memory.copyOfRange(binding.offset, binding.offset + bytes.size)
        println("${binding.symbol}: bound=${word(delivered, 12)} expected=1")
        check(delivered.contentEquals(bytes)) { "BOOT_PAYLOAD_TASK_PROFILE_UNBOUND_OR_CHANGED:${binding.symbol}" }
    }
    check(UltraKernelSpec.sha256(payload.elf) == elfHash && UltraKernelSpec.sha256(kernel) == originalHash &&
        UltraKernelSpec.sha256(input) == originalHash)
    File(args[2]).writeText("PASS kernel=$originalHash compressed=$compressed chunks=$chunk " +
        "target=${UltraKernelSpec.sha256(expected[0].second)} marker=${UltraKernelSpec.sha256(expected[1].second)}\n")
    println("PASS final-materializer-task-profile-delivery; input-and-packaged-elf-unchanged")
}
