package dev.maplesu.manager.ultrakernel

import java.io.File

/** Keep the production raw recipe's patched exec entry and continuation bytes. */
fun main(args: Array<String>) {
    val kernel = File(args[0]).readBytes()
    val plan = UltraKernelSpecGenerator().generate(kernel)
    val patched = plan.apply(kernel).kernel
    val hook = plan.records.single { it.role == "do_execveat_common+0x0" }
    check(hook.offset >= 4 && hook.length == 4)
    val entry = hook.offset.toInt()
    check(UltraKernelA64.le32Bits(patched, entry - 4) == UltraKernelA64.PACIA1716)
    check(UltraKernelA64.le32Bits(patched, entry) and 0xfc000000.toInt() == 0x14000000)
    File(args[1]).writeBytes(patched)
    File(args[2]).writeText("$entry\n")
}
