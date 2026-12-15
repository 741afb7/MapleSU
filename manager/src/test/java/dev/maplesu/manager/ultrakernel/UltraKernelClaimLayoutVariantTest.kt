package dev.maplesu.manager.ultrakernel

import java.io.ByteArrayOutputStream
import kotlinx.serialization.json.*
import org.junit.Assert.*
import org.junit.Test

class UltraKernelClaimLayoutVariantTest {
    private class Symbols(override val imageSize: Int) : UltraKernelSymbols {
        override val summary = "issue51-oem-layout-fixture"
        override fun offsetOf(name: String) = if (name == "__start_BTF") 0 else null
        override fun isSymbolStart(value: Int) = false
        override fun nextOffset(offset: Int): Int? = null
    }
    private val family = "android14-6.1"
    private val id = "android-oem-work56"
    private val types = setOf("work_struct", "delayed_work", "user_namespace", "srcu_struct")
    private fun layouts(raw: ByteArray) = requireNotNull(UltraKernelBtf.typeSignatures(raw, Symbols(raw.size), types))
    private fun json(layouts: Map<String, String>) = JsonObject(layouts.mapValues { JsonPrimitive(it.value) })
    private fun members(raw: ByteArray): JsonObject {
        val queries = mapOf("work_struct" to setOf("data", "entry", "func", "android_kabi_reserved1", "android_kabi_reserved2", "android_oem_data1"),
            "delayed_work" to setOf("work", "timer", "wq", "cpu", "android_kabi_reserved1", "android_kabi_reserved2"),
            "user_namespace" to setOf("uid_map", "work", "tail"), "srcu_struct" to setOf("before", "work"))
        val parsed = UltraKernelBtf.selectedStructures(raw, Symbols(raw.size), queries)!!
        return JsonObject(parsed.mapValues { (_, layout) -> JsonObject(layout.members.mapValues { (_, field) ->
            buildJsonObject { put("offset", field.offset); put("bytes", field.bytes); put("signature", field.signature) }
        }) })
    }
    private fun candidate(raw: ByteArray) = buildJsonObject {
        put("id", id); put("assetFamily", "$family/variants/$id")
        put("targetLayouts", json(layouts(raw)))
        put("targetMembers", members(raw))
        put("payload", buildJsonObject { put("sha256", "candidate-native") })
    }
    private fun manifest(candidate: JsonObject) = buildJsonObject {
        put("schemaVersion", 2)
        put("payloads", buildJsonObject {
            put(family, buildJsonObject { put("sha256", "standard-native"); put("layoutVariants", JsonArray(listOf(candidate))) })
            put("android15-6.6", buildJsonObject { put("sha256", "six-six-native") })
        })
    }
    private fun select(raw: ByteArray, candidate: JsonObject = candidate(fixture(true))) =
        UltraKernelClaimLayoutVariant.select(manifest(candidate), family, raw, Symbols(raw.size))

    @Test fun `OEM target selects complete compiler contract before resolving data imports`() {
        val stock = fixture(false); val target = fixture(true)
        val standard = layouts(stock)
        val error = assertThrows(UltraKernelGenerateException::class.java) {
            UltraKernelBtf.dataObjectSizes(target, Symbols(target.size), mapOf("init_user_ns" to standard.getValue("user_namespace")))
        }
        assertTrue(error.message!!.contains("BTF_ABI_VARIABLE_OBJECT_AMBIGUOUS:init_user_ns"))
        val selection = select(target)
        assertEquals("$family/variants/$id", selection.family)
        val contract = selection.candidate!!.getValue("targetLayouts").jsonObject
        val data = UltraKernelBtf.dataObjectSizes(target, Symbols(target.size), mapOf(
            "init_user_ns" to contract.getValue("user_namespace").jsonPrimitive.content,
            "tracepoint_srcu" to contract.getValue("srcu_struct").jsonPrimitive.content))!!
        assertEquals(664L, data.getValue("init_user_ns")); assertEquals(488L, data.getValue("tracepoint_srcu"))
    }

    @Test fun `standard work48 and other series retain their original payloads`() {
        val stock = fixture(false)
        assertEquals(family, select(stock).family)
        val manifest = manifest(candidate(fixture(true)))
        val selection = UltraKernelClaimLayoutVariant.select(manifest, "android15-6.6", stock, Symbols(stock.size))
        assertEquals("android15-6.6", selection.family); assertNull(selection.candidate)
    }

    @Test fun `work56 alone does not admit unrelated user namespace layout changes`() {
        val target = fixture(true, userTailShift = 8)
        val selection = select(target)
        assertEquals(family, selection.family); assertNull(selection.candidate)
        val standard = layouts(fixture(false))
        assertThrows(UltraKernelGenerateException::class.java) {
            UltraKernelBtf.dataObjectSizes(target, Symbols(target.size), mapOf("init_user_ns" to standard.getValue("user_namespace")))
        }
    }

    @Test fun `delayed work timer must move with its real work prefix`() {
        assertNull(select(fixture(true, timerShift = -8)).candidate)
    }

    @Test fun `same width named field swap is rejected even when full canonical signatures match`() {
        val target = fixture(true, userSameWidthSwap = true)
        assertEquals(layouts(fixture(true)), layouts(target))
        assertNull(select(target).candidate)
    }

    @Test fun `missing target does not choose a candidate from release text`() {
        val selected = UltraKernelClaimLayoutVariant.select(manifest(candidate(fixture(true))), family, null, null)
        assertEquals(family, selected.family); assertNull(selected.candidate)
    }

    @Test fun `candidate path duplication and selector size spoof are rejected`() {
        val target = fixture(true)
        val row = candidate(target)
        val duplicate = buildJsonObject { put("payloads", buildJsonObject {
            put(family, buildJsonObject { put("layoutVariants", JsonArray(listOf(row, row))) })
        }) }
        assertThrows(IllegalArgumentException::class.java) {
            UltraKernelClaimLayoutVariant.select(duplicate, family, target, Symbols(target.size))
        }
        val wrong = JsonObject(row + ("targetLayouts" to json(layouts(fixture(false)))))
        assertThrows(IllegalArgumentException::class.java) { select(target, wrong) }
    }

    private fun abi(row: JsonObject, elf: ByteArray): JsonObject {
        fun identity() = buildJsonObject { put("bytes", 128); put("sha256", "a".repeat(64)) }
        val layouts = row.getValue("targetLayouts").jsonObject
        val proof = buildJsonObject {
            put("schema", "maplesu-claim-work-layout-variant/1"); put("id", id); put("kernelFamily", family)
            put("claimSha256", UltraKernelSpec.sha256(elf))
            put("interpretation", "compiled-candidate-expected-layout-not-reference-kernel")
            put("targetLayouts", layouts); put("targetMembers", row.getValue("targetMembers"))
            put("targetQualified", false); put("deviceQualified", false)
            put("baselineBtfSha256", "b".repeat(64))
            put("objectIdentity", identity()); put("commandIdentity", identity()); put("dependencyReceiptIdentity", identity())
            put("consumerObjects", JsonObject(listOf("manager_management", "manager_uid_snapshot", "manager_resident_host",
                "manager_su_runtime_factory", "su_nonroot_mount_source", "su_observed_install_source").associateWith { buildJsonObject {
                    put("workSignature", layouts.getValue("work_struct"))
                    put("objectIdentity", identity()); put("commandIdentity", identity()); put("dependencyReceiptIdentity", identity())
                } }))
            put("overlay", buildJsonObject {
                put("schema", "maplesu-claim-work-layout-variant/1"); put("id", id); put("kernelFamily", family)
                put("operation", "append-u64-android_oem_data1-to-work_struct")
                put("before", identity()); put("generator", identity())
                put("after", buildJsonObject { put("bytes", 160); put("sha256", "c".repeat(64)) })
            })
        }
        val variables = mapOf("init_user_ns" to "user_namespace", "tracepoint_srcu" to "srcu_struct")
        return buildJsonObject {
            put("layoutVariant", proof); put("source", buildJsonObject { put("btfSha256", "b".repeat(64)) })
            put("dataAbi", JsonObject(variables.mapValues { layouts.getValue(it.value) }))
            put("declarationAbi", JsonObject(variables.mapValues { (name, type) -> buildJsonObject {
                put("method", "compiled-work-layout-candidate-typed-address"); put("signature", layouts.getValue(type))
                put("objectIdentity", identity()); put("commandIdentity", identity()); put("dependencyReceiptIdentity", identity())
                put("expectedCandidateObjectBytes", if (name == "init_user_ns") 664 else 488)
            } }))
        }
    }

    @Test fun `compiled contract is paired with native identity and both changed data declarations`() {
        val row = candidate(fixture(true)); val elf = byteArrayOf(1, 2, 3)
        val abi = abi(row, elf)
        UltraKernelClaimLayoutVariant.verify(row, abi, elf)
        val data = JsonObject(abi.getValue("dataAbi").jsonObject + ("init_user_ns" to JsonPrimitive(layouts(fixture(false)).getValue("user_namespace"))))
        assertThrows(IllegalArgumentException::class.java) {
            UltraKernelClaimLayoutVariant.verify(row, JsonObject(abi + ("dataAbi" to data)), elf)
        }
        assertThrows(IllegalArgumentException::class.java) { UltraKernelClaimLayoutVariant.verify(row, abi, byteArrayOf(4)) }
        assertThrows(IllegalArgumentException::class.java) { UltraKernelClaimLayoutVariant.verify(null, abi, elf) }
        val proof = abi.getValue("layoutVariant").jsonObject
        val incomplete = JsonObject(proof + ("consumerObjects" to JsonObject(
            proof.getValue("consumerObjects").jsonObject - "su_nonroot_mount_source")))
        assertThrows(IllegalArgumentException::class.java) {
            UltraKernelClaimLayoutVariant.verify(row, JsonObject(abi + ("layoutVariant" to incomplete)), elf)
        }
    }

    private fun fixture(oem: Boolean, userTailShift: Int = 0, timerShift: Int = 0,
        userSameWidthSwap: Boolean = false): ByteArray {
        val strings = ByteArrayOutputStream().also { it.write(0) }
        fun name(value: String): Int { val at = strings.size(); strings.write(value.toByteArray()); strings.write(0); return at }
        val records = ByteArrayOutputStream()
        fun word(value: Int) { repeat(4) { records.write(value ushr (it * 8) and 255) } }
        fun struct(label: String, size: Int, fields: List<Triple<String, Int, Int>>) {
            word(name(label)); word((4 shl 24) or fields.size); word(size)
            for ((field, type, at) in fields) { word(name(field)); word(type); word(at * 8) }
        }
        word(name("unsigned long")); word(1 shl 24); word(8); word(64) // 1
        struct("atomic_long_t", 8, listOf(Triple("counter", 1, 0))) // 2
        struct("list_head", 16, listOf(Triple("next", 4, 0), Triple("prev", 4, 8))) // 3
        word(0); word(2 shl 24); word(3) // 4
        word(0); word((13 shl 24) or 1); word(0); word(name("work")); word(6) // 5
        word(0); word(2 shl 24); word(7) // 6
        struct("work_struct", if (oem) 56 else 48, listOf(Triple("data", 2, 0), Triple("entry", 3, 8),
            Triple("func", 8, 24), Triple("android_kabi_reserved1", 1, 32), Triple("android_kabi_reserved2", 1, 40)) +
            if (oem) listOf(Triple("android_oem_data1", 1, 48)) else emptyList()) // 7
        word(0); word(2 shl 24); word(5) // 8
        struct("timer_list", 56, listOf(Triple("timer_field", 1, 0))) // 9
        val delta = if (oem) 8 else 0
        struct("delayed_work", 136 + delta, listOf(Triple("work", 7, 0), Triple("timer", 9, 48 + delta + timerShift),
            Triple("wq", 4, 104 + delta), Triple("cpu", 1, 112 + delta),
            Triple("android_kabi_reserved1", 1, 120 + delta), Triple("android_kabi_reserved2", 1, 128 + delta))) // 10
        struct("user_namespace", 656 + delta, listOf(Triple(if (userSameWidthSwap) "tail" else "uid_map", 1, 0),
            Triple("work", 7, 368), Triple(if (userSameWidthSwap) "uid_map" else "tail", 1, 648 + delta + userTailShift))) // 11
        struct("srcu_struct", 480 + delta, listOf(Triple("before", 1, 0), Triple("work", 10, 344),
            Triple("dep_map", 13, 480 + delta))) // 12
        struct("lockdep_map", 0, emptyList()) // 13
        val body = records.toByteArray(); val text = strings.toByteArray()
        return ByteArray(24 + body.size + text.size).also { raw ->
            listOf(0x0001EB9F, 24, 0, body.size, body.size, text.size).forEachIndexed { index, value ->
                UltraKernelA64.writeLe32(raw, index * 4, value.toLong())
            }
            body.copyInto(raw, 24); text.copyInto(raw, 24 + body.size)
        }
    }
}
