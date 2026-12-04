"""Generate a raw legacy-CFI owner's inputs from the image that will be patched."""
from pathlib import Path
import hashlib
import json
import struct
import sys

from legacy_cfi_image import canonical_binding
from legacy_raw_owner_facts import analyze_discoverability, analyze_mutex, analyze_owner

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools/specgen"))
from specgen import bootimg
from specgen.kallsyms import decode


def identity(path):
    path = Path(path)
    data = path.read_bytes()
    return {"path": str(path.resolve()), "bytes": len(data),
            "sha256": hashlib.sha256(data).hexdigest()}


def generate(image_path, output, claim_elf=None, compiled_native=None):
    image_path, output = Path(image_path), Path(output)
    if compiled_native is not None and claim_elf is None:
        raise ValueError("LEGACY_RAW_NATIVE_REQUIRES_FINAL_ELF")
    source = bootimg._load(image_path)
    source_identity = {"path": str(image_path.resolve()), "bytes": len(source),
                       "sha256": hashlib.sha256(source).hexdigest()}
    if source[:8] == b"ANDROID!":
        container = bootimg._inspect(source)
        first, size = container["kernelOffset"], container["kernelSize"]
        if size == 0:
            raise ValueError("LEGACY_RAW_TARGET_KERNEL_MISSING")
        image = bootimg.decode(source[first:first + size])
    else:
        container = None
        image = bootimg.decode(source)
    symbols = decode(image)
    owner = analyze_owner(image, symbols)
    discovery = analyze_discoverability(image, symbols)
    mutex = analyze_mutex(image, symbols)
    kernel_sha = hashlib.sha256(image).hexdigest()
    from legacy_image_selected_abi import selected_layout
    physical = selected_layout(image, symbols, "pt_regs", ("regs", "sp", "pstate", "syscallno"))
    if owner["kernelSha256"] != kernel_sha or discovery["kernelSha256"] != kernel_sha:
        raise ValueError("LEGACY_RAW_TARGET_IMAGE_IDENTITY")
    fields, owner_fields = discovery["fields"], owner["ownerFields"]
    for name in ("coreBase", "coreSize", "initBase", "initSize"):
        if fields[name] != owner_fields[name]["offset"]:
            raise ValueError("LEGACY_RAW_TARGET_OWNER_FIELD:" + name)

    def one(name):
        hits = set(symbols.all_offsets(name))
        if len(hits) != 1:
            raise ValueError("LEGACY_RAW_TARGET_SYMBOL:" + name)
        at = hits.pop()
        if at < 0 or at > len(image) - 4:
            raise ValueError("LEGACY_RAW_TARGET_SYMBOL_BOUNDS:" + name)
        return at

    definitions = {
        "STATE": fields["state"], "LIST": fields["list"], "NAME": fields["name"],
        "CHECKER": owner_fields["checker"]["offset"],
        "CORE_BASE": fields["coreBase"], "CORE_SIZE": fields["coreSize"],
        "CORE_TEXT": owner_fields["coreTextSize"]["offset"],
        "CORE_MTN": fields["coreMtnMod"], "CORE_RB0": fields["coreRbNodes"][0],
        "CORE_RB1": fields["coreRbNodes"][1], "INIT_BASE": fields["initBase"],
        "INIT_SIZE": fields["initSize"], "INIT_MTN": fields["initMtnMod"],
        "KALLSYMS": fields["kallsymsPointer"], "REFCNT": fields["refcount"],
        "EXTABLE_COUNT": fields["exceptionCount"], "EXTABLE": fields["exceptionTable"],
        "JUMP_ENTRIES": fields["jumpEntries"], "JUMP_COUNT": fields["jumpEntryCount"],
        "TREE_MIN": discovery["globals"]["minimum"] - discovery["globals"]["tree"],
        "TREE_MAX": discovery["globals"]["maximum"] - discovery["globals"]["tree"],
        "KERNEL_BYTES": len(image), "LOOKUP_NAME_OFFSET": one("kallsyms_lookup_name"),
        "MUTEX_BYTES": mutex["requiredBytes"], "MUTEX_ALIGNMENT": mutex["requiredAlignment"],
    }
    binding = canonical_binding(image, symbols, "proc_pid_attr_write")
    aliases = []
    for alias, logical, kind in (
        ("msu_raw_target_mod_tree_insert", "__mod_tree_insert", "function"),
        ("msu_raw_target_mod_tree_remove", "mod_tree_remove", "function"),
        ("msu_raw_target_module_address", "__module_address", "function"),
        ("msu_raw_target_mod_tree", "mod_tree", "data"),
        ("msu_raw_target_lookup_name", "kallsyms_lookup_name", "function"),
        ("msu_raw_target_lookup_size_offset", "kallsyms_lookup_size_offset", "function"),
    ):
        at = one(logical)
        end = symbols.next_offset(at)
        if end is None or not at < end <= len(image):
            raise ValueError("LEGACY_RAW_TARGET_SYMBOL_EXTENT:" + logical)
        aliases.append({"alias": alias, "logical": logical, "kind": kind,
                        "offset": at, "bytes": end - at,
                        "sha256": hashlib.sha256(image[at:end]).hexdigest(),
                        "canonicalIdentitySupplied": False})
    words = {}
    for proof in owner["proofs"] + discovery["proofs"] + [{"instructions": mutex["instructions"]}]:
        for row in proof["instructions"]:
            at = row["offset"]
            raw = bytes.fromhex(row["bytes"])
            if len(raw) != 4 or image[at:at + 4] != raw:
                raise ValueError("LEGACY_RAW_TARGET_INSTRUCTION_CHANGED")
            words[at] = struct.unpack("<I", raw)[0]
    header = "/* Generated from the current input Image. */\n"
    header += "#ifndef MSU_LEGACY_RAW_OWNER_TARGET_H\n#define MSU_LEGACY_RAW_OWNER_TARGET_H\n"
    header += "".join("#define MSU_RAW_TARGET_" + key + " " + str(value) + "U\n"
                      for key, value in definitions.items())
    header += "static const struct msu_raw_target_word msu_raw_target_words[] = {\n"
    header += "".join("    { " + hex(at) + "UL, " + hex(word) + "U },\n"
                      for at, word in sorted(words.items()))
    header += "};\n"
    header += "static const struct msu_raw_symbol_binding msu_raw_symbol_bindings[] = {\n"
    strings = (binding.logical_symbol, binding.actual_body_symbol, binding.actual_canonical_symbol)
    header += "    { " + ", ".join(json.dumps(value) for value in strings) + ", "
    header += hex(binding.body_offset) + "UL, " + hex(binding.canonical_offset) + "UL },\n};\n#endif\n"
    output.mkdir(parents=True, exist_ok=False)
    target_header = output / "raw_owner_target.h"
    target_header.write_text(header, encoding="utf-8", newline="\n")
    record = {"schema": "maplesu-legacy-raw-target-inputs/1", "input": source_identity,
              "container": container, "kernelSha256": kernel_sha, "kernelBytes": len(image),
              "definitions": definitions, "header": identity(target_header),
              "selectedPhysicalLayouts": [physical], "targetBtfAvailable": False,
              "owner": owner, "discovery": discovery, "mutex": mutex, "symbolBindings": [binding.record()],
              "importAliases": aliases,
              "tools": [identity(Path(__file__)), identity(Path(__file__).with_name("legacy_cfi_image.py")),
                        identity(Path(__file__).with_name("legacy_raw_owner_facts.py")),
                        identity(Path(__file__).with_name("legacy_image_selected_abi.py"))],
              "stage": "image-derived-owner-inputs", "completeAbiQualified": False,
              "producerIntegrated": False, "fullSupport": False}
    if claim_elf is not None:
        from legacy_raw_elf import materialize
        claim_elf = Path(claim_elf)
        native = claim_elf.read_bytes()
        carrier = ROOT / "manager/src/main/java/dev/maplesu/manager/ultrakernel/UltraKernelManagerClaimCarrier.kt"
        shaped, facts = materialize(native, image, carrier.read_text(encoding="utf-8-sig"))
        result_path = output / "claim.shaped.cfi.so"
        result_path.write_bytes(shaped)
        if hashlib.sha256(claim_elf.read_bytes()).hexdigest() != hashlib.sha256(native).hexdigest():
            raise ValueError("LEGACY_RAW_ELF_SOURCE_CHANGED")
        record["runtimeShape"] = {"source": identity(claim_elf), "output": identity(result_path),
                                  "carrier": identity(carrier), "facts": facts}
        record["tools"].append(identity(Path(__file__).with_name("legacy_raw_elf.py")))
        record["stage"] = "image-derived-owner-inputs-and-runtime-shape"
        if compiled_native is not None:
            from legacy_compiled_runtime import runtime_layout, source_slots
            header = ROOT / "runtime/ultra/identity/kernel/manager_dynamic_layout.h"
            layout = runtime_layout(result_path, compiled_native, source_slots(header))
            layout["slotHeaderIdentity"] = identity(header)
            layout["sourceDependencyClosureQualified"] = False
            layout_path = output / "runtime-layout.json"
            layout_path.write_text(json.dumps(layout, indent=2) + "\n", encoding="utf-8", newline="\n")
            record["compiledRuntimeLayout"] = identity(layout_path)
            record["tools"].append(identity(Path(__file__).with_name("legacy_compiled_runtime.py")))
            record["stage"] = "image-derived-owner-runtime-shape-and-compiled-layout"
    receipt = output / "target-inputs.json"
    receipt.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8", newline="\n")
    return {"receipt": str(receipt), "header": record["header"],
            "kernelSha256": kernel_sha, "stage": record["stage"], "fullSupport": False}
