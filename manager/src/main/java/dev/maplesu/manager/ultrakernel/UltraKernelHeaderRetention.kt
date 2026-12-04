package dev.maplesu.manager.ultrakernel

/** The EFI tail is usable at late boot only when the Image mapping and reservation retain it. */
internal object UltraKernelHeaderRetention {
    private data class Address(val at: Int, val bytes: Int, val register: Int, val value: Int)

    fun plan(kernel: ByteArray, symbols: UltraKernelSymbols,
             occupied: List<UltraKernelPlan.PatchRecord>, headerEnd: Int): List<UltraKernelPlan.PatchRecord> {
        fun fail(detail: String): Nothing = throw UltraKernelGenerateException(
            UltraKernelGenerateCodes.CAVE_UNAVAILABLE, "MANAGER_CLAIM:header_retention:$detail")
        fun symbol(name: String) = symbols.memoryOffsetOf(name) ?: fail("symbol=$name")
        val text = symbol("_text")
        val start = symbol("_stext")
        val end = symbol("_end")
        if (text != 0 || start != headerEnd || start <= text || start % 4096 != 0)
            fail("range=$text..$start:$headerEnd")
        fun body(name: String): IntRange {
            val first = symbols.offsetsOf(name).singleOrNull() ?: fail("function=$name")
            val last = symbols.nextOffset(first) ?: fail("function_end=$name")
            if (first < 0 || first % 4 != 0 || last % 4 != 0 || last <= first ||
                last > kernel.size || last - first > 65536) fail("function_range=$name")
            return first until last
        }
        fun word(at: Int) = UltraKernelA64.le32Bits(kernel, at)
        fun call(at: Int, target: Int) = UltraKernelA64.isBl(word(at)) &&
            at.toLong() + UltraKernelA64.signExtend((word(at) and 0x03ffffff).toLong(), 26) * 4 == target.toLong()
        fun addresses(range: IntRange, stop: Int) = (range.first until stop step 4).mapNotNull { at ->
            address(kernel, at, minOf(stop, range.last + 1))
        }
        fun reference(range: IntRange, stop: Int, register: Int, values: Set<Int>): Address? =
            addresses(range, stop).filter { it.register == register && it.value in values &&
                held(kernel, register, it.at + it.bytes, stop) &&
                dominates(kernel, range, it.at, stop) }.singleOrNull()

        val mappingStarts = if (symbols.offsetOf("map_kernel_segment") == null &&
            symbols.offsetOf("__pi_map_kernel") != null) {
            val mapping = body("__pi_map_kernel")
            val mapper = symbol("__pi_map_range")
            val mapCall = (mapping step 4).firstOrNull { call(it, mapper) } ?: fail("pi_map_call")
            val first = reference(mapping, mapCall, 3, setOf(text)) ?: fail("pi_map_start")
            val last = addresses(mapping, mapCall).filter { it.value == start }.singleOrNull()
                ?: fail("pi_map_end")
            // PI maps the header separately, before the text remap. Both virtual bounds
            // must use the same relocation and physical-address mask at this actual call.
            fun bound(origin: Address, argument: Int): Pair<Int, Int> {
                val add = (origin.at + origin.bytes until mapCall step 4).filter { at ->
                    val w = word(at)
                    w and 0xffe0fc00.toInt() == 0x8b000000.toInt() &&
                        ((w ushr 16) and 31) == origin.register &&
                        held(kernel, origin.register, origin.at + origin.bytes, at) &&
                        dominates(kernel, mapping, origin.at, at)
                }.singleOrNull() ?: fail("pi_map_add=$argument")
                val value = word(add) and 31
                val relocation = (word(add) ushr 5) and 31
                val mask = (add + 4 until mapCall step 4).filter { at ->
                    val w = word(at)
                    // AND Xarg, Xvalue, #(2^VA_BITS-1), VA_BITS 39..52.
                    w and 0xffc00000.toInt() == 0x92400000.toInt() &&
                        ((w ushr 16) and 63) == 0 && ((w ushr 10) and 63) in 38..51 &&
                        (w and 31) == argument && ((w ushr 5) and 31) == value &&
                        held(kernel, value, add + 4, at) && held(kernel, argument, at + 4, mapCall) &&
                        dominates(kernel, mapping, add, at) && dominates(kernel, mapping, at, mapCall)
                }.singleOrNull() ?: fail("pi_map_mask=$argument")
                return relocation to (word(mask) and 0xfffffc00.toInt())
            }
            val relocation = bound(first, 1)
            if (relocation != bound(last, 2) ||
                !held(kernel, relocation.first, minOf(first.at, last.at), mapCall)) fail("pi_map_relocation")
            emptyList()
        } else {
            val mapping = body(if (symbols.offsetOf("map_kernel") != null) "map_kernel" else "paging_init")
            val segment = symbol("map_kernel_segment")
            val mapCall = (mapping step 4).firstOrNull { call(it, segment) } ?: fail("map_call")
            val mapStart = reference(mapping, mapCall, 1, setOf(text, start)) ?: fail("map_start")
            reference(mapping, mapCall, 2, setOf(symbol("_etext"))) ?: fail("map_end")
            if ((mapStart.at + mapStart.bytes until mapCall step 4).any { branches(word(it)) })
                fail("map_control_flow")
            listOf("mapping" to mapStart)
        }

        val reservation = body("arm64_memblock_init")
        val reserve = symbol("memblock_reserve")
        val voffset = symbol("kimage_voffset")
        val reserveStarts = (reservation step 4).filter { call(it, reserve) }.mapNotNull { at ->
            if (at < reservation.first + 12) return@mapNotNull null
            val size = word(at - 8)
            val physical = word(at - 4)
            // Existing arguments must be (base-kimage_voffset, _end-base), base = _text or _stext.
            if (size and 0xffe0fc1f.toInt() != 0xcb000001.toInt() ||
                physical and 0xffe0fc1f.toInt() != 0xcb000000.toInt()) return@mapNotNull null
            val baseRegister = (size ushr 16) and 31
            if (((physical ushr 5) and 31) != baseRegister) return@mapNotNull null
            val base = reference(reservation, at - 8, baseRegister, setOf(text, start))
                ?: return@mapNotNull null
            val endRegister = (size ushr 5) and 31
            if (endRegister !in 19..28 || reference(reservation, at - 8, endRegister, setOf(end)) == null)
                return@mapNotNull null
            val loadAt = if (base.at + base.bytes == at - 8) base.at - 4 else at - 12
            if (loadAt < reservation.first) return@mapNotNull null
            val load = word(loadAt)
            if (load and 0xffc00000.toInt() != 0xf9400000.toInt() ||
                (load and 31) != ((physical ushr 16) and 31)) return@mapNotNull null
            val pageRegister = (load ushr 5) and 31
            val displacement = ((load ushr 10) and 4095) * 8
            reference(reservation, loadAt, pageRegister, setOf(voffset - displacement))
                ?: return@mapNotNull null
            base
        }
        val reserveStart = reserveStarts.singleOrNull() ?: fail("kernel_reservation")
        return (mappingStarts + ("reservation" to reserveStart)).mapNotNull { (role, old) ->
            if (old.value == text) return@mapNotNull null
            if (occupied.any { it.offset < old.at + old.bytes && old.at < it.offset + it.length })
                fail("occupied=$role")
            val replacement = kernel.copyOfRange(old.at, old.at + old.bytes)
            UltraKernelA64.writeLe32(replacement, 0, (if (old.bytes == 8)
                UltraKernelA64.encodeAdrp(old.at.toLong(), text.toLong(), old.register)
            else UltraKernelA64.encodeAdr(old.at.toLong(), text.toLong(), old.register)).toLong())
            if (old.bytes == 8) UltraKernelA64.writeLe32(replacement, 4,
                UltraKernelA64.addImm(old.register, old.register, text and 4095).toLong())
            UltraKernelPlan.PatchRecord("manager_claim:header_$role", old.at.toLong(),
                kernel.copyOfRange(old.at, old.at + old.bytes), replacement)
        }
    }

    private fun address(kernel: ByteArray, at: Int, stop: Int): Address? {
        val word = UltraKernelA64.le32Bits(kernel, at)
        if (!UltraKernelA64.isAdr(word) && !UltraKernelA64.isAdrp(word)) return null
        val immediate = (((word ushr 5) and 0x7ffff).toLong() shl 2) or ((word ushr 29) and 3).toLong()
        val delta = UltraKernelA64.signExtend(immediate, 21)
        val register = word and 31
        if (UltraKernelA64.isAdr(word)) return Address(at, 4, register, Math.toIntExact(at + delta))
        var value = (at.toLong() and -4096L) + (delta shl 12)
        var bytes = 4
        if (at + 8 <= stop) {
            val add = UltraKernelA64.le32Bits(kernel, at + 4)
            if (add and 0xffc003ff.toInt() == (0x91000000.toInt() or (register shl 5) or register)) {
                value += (add ushr 10) and 4095
                bytes = 8
            }
        }
        // A lone ADRP is a page address; an ADRP+ADD is the complete Image address.
        return Address(at, bytes, register, Math.toIntExact(value))
    }

    private fun branches(word: Int): Boolean = word and 0x7c000000 == 0x14000000 ||
        word and 0xff000010.toInt() == 0x54000000 || word and 0x7e000000 == 0x34000000 ||
        word and 0x7e000000 == 0x36000000 || word and 0xfe000000.toInt() == 0xd6000000.toInt()

    /** Reject local entries that bypass construction, including back edges from after the call. */
    private fun dominates(kernel: ByteArray, range: IntRange, origin: Int, stop: Int): Boolean {
        for (at in range step 4) {
            val w = UltraKernelA64.le32Bits(kernel, at)
            val target = when {
                UltraKernelA64.isBl(w) -> continue
                w and 0xfc000000.toInt() == 0x14000000 ->
                    at + UltraKernelA64.signExtend((w and 0x03ffffff).toLong(), 26) * 4
                w and 0xff000010.toInt() == 0x54000000 || w and 0x7e000000 == 0x34000000 ->
                    at + UltraKernelA64.signExtend(((w ushr 5) and 0x7ffff).toLong(), 19) * 4
                w and 0x7e000000 == 0x36000000 ->
                    at + UltraKernelA64.signExtend(((w ushr 5) and 0x3fff).toLong(), 14) * 4
                else -> continue
            }
            if ((at < origin || at >= stop) && target > origin && target <= stop) return false
        }
        return true
    }

    /** Calls preserve the existing callee-saved address registers; all other writes must classify. */
    private fun held(kernel: ByteArray, register: Int, from: Int, stop: Int): Boolean {
        for (at in from until stop step 4) {
            val w = UltraKernelA64.le32Bits(kernel, at)
            val rd = w and 31
            val rn = (w ushr 5) and 31
            when {
                UltraKernelA64.isBl(w) -> if (register !in 19..28) return false
                branches(w) || w and 0xfffff01f.toInt() == 0xd503201f.toInt() ||
                    w and 0xffe0001f.toInt() == 0xd4200000.toInt() -> Unit
                w and 0x3a000000 == 0x28000000 -> {
                    if (w and (1 shl 22) != 0 && (rd == register || ((w ushr 10) and 31) == register)) return false
                    if (((w ushr 23) and 3) in setOf(1, 3) && rn == register) return false
                }
                w and 0x3b000000 == 0x39000000 -> if (w and (3 shl 22) != 0 && rd == register) return false
                w and 0x3b200c00 == 0x38200800 -> if (w and (3 shl 22) != 0 && rd == register) return false
                w and 0x3b200000 == 0x38000000 -> {
                    if (w and (3 shl 22) != 0 && rd == register) return false
                    if (((w ushr 10) and 3) in setOf(1, 3) && rn == register) return false
                }
                UltraKernelA64.isAdr(w) || UltraKernelA64.isAdrp(w) ||
                    w and 0x1c000000 == 0x10000000 || w and 0x0e000000 == 0x0a000000 ||
                    w and 0xfff00000.toInt() == 0xd5300000.toInt() -> if (rd == register) return false
                else -> return false
            }
        }
        return true
    }
}
