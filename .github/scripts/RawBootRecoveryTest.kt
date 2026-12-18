package dev.maplesu.manager.ultrakernel

import dev.maplesu.image.BootImageInspector
import dev.maplesu.image.RamdiskInspector
import java.io.File
import kotlinx.serialization.json.*

fun main(args: Array<String>) {
    val source = File(args[0]); val candidate = File(args[1]); val assets = UltraKernelFileAssets(File(args[2]))
    val out = File(args[3]).also { check(it.mkdirs()) }
    val originalHash = UltraKernelSpec.sha256(source)
    val before = BootImageInspector.inspect(source); val after = BootImageInspector.inspect(candidate)
    check(before.headerVersion == after.headerVersion && before.ramdiskSize == after.ramdiskSize)
    fun ramdisk(image: File, offset: Long, length: Long) = image.inputStream().use { input ->
        var skipped = 0L
        while (skipped < offset) { val count = input.skip(offset - skipped); check(count > 0); skipped += count }
        ByteArray(length.toInt()).also { bytes -> var read = 0
            while (read < bytes.size) { val count = input.read(bytes, read, bytes.size - read); check(count > 0); read += count }
        }
    }
    check(ramdisk(source, before.ramdiskOffset, before.ramdiskSize).contentEquals(
        ramdisk(candidate, after.ramdiskOffset, after.ramdiskSize))) { "RAW_KERNEL_CHANGED_RAMDISK" }
    check(RamdiskInspector.inspect(candidate).entries.none { it.path == ".maplesu_ultra/bridge.ko" })
    val restored = requireNotNull(UltraKernelOriginalRecovery(assets).recoverImageBoundExactInput(candidate, File(out, "restored")))
    check(restored.image.readBytes().contentEquals(source.readBytes())) { "RAW_KERNEL_EXACT_RECOVERY_DIFFERS" }
    val kernel = UltraKernelPlan.readKernel(candidate)
    val symbols = UltraKernelKallsymsTable.decode(UltraKernelPlan.readKernel(source))
    val textStart = requireNotNull(symbols.offsetOf("_stext")); val textEnd = requireNotNull(symbols.offsetOf("_etext"))
    val report = Json.parseToJsonElement(File(candidate.parentFile, "production.json").readText()).jsonObject
    val code = report.getValue("records").jsonArray.map { it.jsonObject }.filter {
        val role = it.getValue("role").jsonPrimitive.content
        listOf("bootstrap", "materializer", "permissions", "continuation").any { name ->
            role == "manager_claim:$name" || role.startsWith("manager_claim:$name:")
        }
    }
    check(code.isNotEmpty() && code.all {
        val offset = it.getValue("offset").jsonPrimitive.int; val length = it.getValue("length").jsonPrimitive.int
        offset >= textStart && offset + length <= textEnd
    }) { "RAW_KERNEL_CODE_IS_NOT_PERMANENT_TEXT" }
    File(out, "RESULT.json").writeText(buildJsonObject {
        put("passed", true); put("originalSha256", originalHash); put("candidateSha256", UltraKernelSpec.sha256(candidate))
        put("candidateKernelSha256", UltraKernelSpec.sha256(kernel)); put("restoredSha256", UltraKernelSpec.sha256(restored.image))
        put("ramdiskUnchanged", true); put("residentKoAdded", false); put("allSupportInPermanentText", true)
        put("supportFragments", code.size); put("deviceExecuted", false)
    }.toString())
    check(restored.image.delete())
    println("PASS exact raw-boot recovery, unchanged ramdisk, no resident bridge, permanent .text support")
}
