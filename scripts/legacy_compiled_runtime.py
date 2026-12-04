"""Read raw runtime slots from actual LTO DWARF and matching final ELF bytes.

These are compiled representation facts. Target Image operations and address
projections remain independent evidence; DWARF is never presented as target BTF.
"""
from pathlib import Path
import hashlib
import re
import struct

from elftools.elf.elffile import ELFFile
from policy_reference_abi import _name, _type, _resolve


def _identity(path):
    path = Path(path)
    data = path.read_bytes()
    return dict(path=str(path.resolve()), bytes=len(data), sha256=hashlib.sha256(data).hexdigest())


def _size(die):
    die = _resolve(die)
    if die is None:
        raise ValueError("Compiled DWARF void object")
    attr = die.attributes.get("DW_AT_byte_size")
    if attr is not None:
        return attr.value
    if die.tag == "DW_TAG_pointer_type":
        return die.cu["address_size"]
    if die.tag == "DW_TAG_array_type":
        count = 1
        for child in die.iter_children():
            if child.tag == "DW_TAG_subrange_type":
                attrs = child.attributes
                if attrs.get("DW_AT_lower_bound") and attrs["DW_AT_lower_bound"].value != 0:
                    raise ValueError("Compiled DWARF array lower bound")
                count *= attrs["DW_AT_count"].value if "DW_AT_count" in attrs else attrs["DW_AT_upper_bound"].value + 1 if "DW_AT_upper_bound" in attrs else 0
        return count * _size(_type(die))
    raise ValueError("Compiled DWARF object size: " + die.tag)


def _location(die, union=False):
    attrs = die.attributes
    if "DW_AT_data_bit_offset" in attrs:
        return attrs["DW_AT_data_bit_offset"].value
    location = attrs.get("DW_AT_data_member_location")
    at = location.value * 8 if location and isinstance(location.value, int) else 0 if union else None
    if at is None:
        raise ValueError("Compiled DWARF member location")
    if "DW_AT_bit_offset" in attrs:
        at += _size(_type(die)) * 8 - attrs["DW_AT_bit_offset"].value - attrs["DW_AT_bit_size"].value
    return at


def _signature(die, pointer=False, depth=0):
    die = _resolve(die)
    if die is None:
        return "v"
    if depth >= 32:
        raise ValueError("Compiled DWARF type cycle")
    tag, attrs = die.tag, die.attributes
    def nested(child, indirect=False):
        return _signature(child, indirect, depth + 1)
    if tag == "DW_TAG_base_type":
        width, encoding = _size(die), attrs["DW_AT_encoding"].value
        flags = 1 if encoding in (5, 6) else 4 if encoding == 2 else 0
        if encoding not in (2, 5, 6, 7, 8):
            raise ValueError("Compiled DWARF noninteger scalar")
        return "i%d:%d" % (width, flags << 24 | width * 8)
    if tag == "DW_TAG_pointer_type":
        return "*" + nested(_type(die), True)
    if tag == "DW_TAG_array_type":
        result, dimensions = nested(_type(die)), []
        for child in die.iter_children():
            if child.tag == "DW_TAG_subrange_type":
                bounds = child.attributes
                if bounds.get("DW_AT_lower_bound") and bounds["DW_AT_lower_bound"].value != 0:
                    raise ValueError("Compiled DWARF array lower bound")
                dimensions.append(bounds["DW_AT_count"].value if "DW_AT_count" in bounds else bounds["DW_AT_upper_bound"].value + 1 if "DW_AT_upper_bound" in bounds else 0)
        for count in reversed(dimensions):
            result = "a%d:" % count + result
        return result
    if tag in ("DW_TAG_structure_type", "DW_TAG_union_type"):
        label = ("s" if tag == "DW_TAG_structure_type" else "u") + _name(die)
        if pointer and _name(die) or "DW_AT_byte_size" not in attrs:
            return label
        fields = []
        for child in die.iter_children():
            if child.tag != "DW_TAG_member":
                continue
            at, bits = _location(child, tag == "DW_TAG_union_type"), child.attributes.get("DW_AT_bit_size")
            if bits:
                at |= bits.value << 24
            fields.append(str(at) + "=" + nested(_type(child)) + ";")
        return label + ":" + str(_size(die)) + "{" + "".join(fields) + "}"
    if tag in ("DW_TAG_subroutine_type", "DW_TAG_subprogram"):
        parameters = [nested(_type(child)) + ";" for child in die.iter_children()
                      if child.tag in ("DW_TAG_formal_parameter", "DW_TAG_unspecified_parameters")]
        return "f" + nested(_type(die)) + "(" + "".join(parameters) + ")"
    if tag == "DW_TAG_enumeration_type":
        width, base = _size(die), _resolve(_type(die))
        encoding = base.attributes.get("DW_AT_encoding") if base is not None else None
        signed = encoding is not None and encoding.value in (5, 6)
        fields = [_name(child) + "=" + str(child.attributes["DW_AT_const_value"].value & ((1 << (width * 8)) - 1)) + ";"
                  for child in die.iter_children() if child.tag == "DW_TAG_enumerator"]
        return "e%d" % width + ("s{" if signed else "u{") + "".join(fields) + "}"
    raise ValueError("Unsupported compiled DWARF: " + tag)


def _member(root, wanted):
    found = []
    def visit(die, base, active):
        die = _resolve(die)
        if die is None or die.offset in active:
            raise ValueError("Compiled DWARF anonymous aggregate cycle")
        for child in die.iter_children():
            if child.tag != "DW_TAG_member":
                continue
            at = base + _location(child, die.tag == "DW_TAG_union_type")
            if _name(child) == wanted:
                if at % 8 or "DW_AT_bit_size" in child.attributes:
                    raise ValueError("Compiled DWARF bitfield slot: " + wanted)
                found.append(dict(offset=at // 8, bytes=_size(_type(child)), signature=_signature(_type(child)), dieOffset=child.offset))
            elif not _name(child):
                visit(_type(child), at, active | {die.offset})
    visit(root, 0, set())
    if len(found) != 1:
        raise ValueError("Compiled DWARF member missing/ambiguous: " + _name(root) + "." + wanted)
    return found[0]


def _object(elf, name, section_name, flags):
    if elf.elfclass != 64 or not elf.little_endian or elf["e_machine"] != "EM_AARCH64":
        raise ValueError("Compiled runtime ELF architecture")
    table = elf.get_section_by_name(".symtab")
    found = table.get_symbol_by_name(name) if table else None
    if not found or len(found) != 1 or found[0]["st_info"]["type"] != "STT_OBJECT" or not isinstance(found[0]["st_shndx"], int):
        raise ValueError("Compiled runtime object missing/ambiguous: " + name)
    item = found[0]
    section = elf.get_section(item["st_shndx"])
    at, size = item["st_value"] - section["sh_addr"], item["st_size"]
    if section.name != section_name or section["sh_type"] != "SHT_PROGBITS" or section["sh_flags"] & 7 != flags or at < 0 or size <= 0 or at + size > section["sh_size"] or sum(s.name == section_name for s in elf.iter_sections()) != 1:
        raise ValueError("Compiled runtime object section/bounds: " + name)
    return item, section, section.data()[at:at + size]


def source_slots(header):
    text = Path(header).read_text(encoding="utf-8-sig")
    text = re.sub(r"/\*.*?\*/|//[^\n]*", "", text, flags=re.S)
    macro = re.search(r"^#define MSU_RUNTIME_LAYOUT_FIELDS\(X\)\s+\\\s*\n((?:[^\n]*\\\s*\n)*[^\n]*)", text, re.M)
    slots = re.findall(r"\bX\(([A-Za-z_]\w*),\s*([A-Za-z_]\w*)\)", macro.group(1)) if macro else []
    if not slots or len(slots) != len(set(slots)):
        raise ValueError("Compiled runtime source slot names")
    return slots


def runtime_layout(final_path, native_path, slots):
    """Read one actual runtime table; source/dependency provenance stays with its producer."""
    final_path, native_path = Path(final_path), Path(native_path)
    if not slots or len(slots) != len(set(slots)):
        raise ValueError("Compiled runtime duplicate/missing slot names")
    with final_path.open("rb") as final_stream, native_path.open("rb") as native_stream:
        final, native = ELFFile(final_stream), ELFFile(native_stream)
        symbol, section, raw = _object(final, "msu_runtime_layout", ".msu.runtime.layout", 3)
        _, native_section, native_raw = _object(native, "msu_runtime_layout", ".msu.runtime.layout", 3)
        if raw != native_raw or len(raw) != 24 + 12 * len(slots) or section["sh_addralign"] < 4 or native_section["sh_addralign"] < 4 or symbol["st_value"] % 4:
            raise ValueError("Compiled runtime final/native table bytes/schema differ")
        words = list(struct.unpack("<" + "I" * (len(raw) // 4), raw))
        if words[:6] != [0x4d53554c, 1, len(raw), len(slots), 0, 0]:
            raise ValueError("Compiled runtime table initial state")
        _, _, alignment_raw = _object(native, "msu_runtime_layout_alignments", ".msu.runtime.alignment", 2)
        if len(alignment_raw) != 4 * len(slots):
            raise ValueError("Compiled runtime independent alignment count")
        alignments = struct.unpack("<" + "I" * len(slots), alignment_raw)
        _, _, alias_raw = _object(native, "msu_runtime_layout_aliases", ".msu.runtime.aliases", 2)
        if not alias_raw.endswith(b"\0\0"):
            raise ValueError("Compiled runtime alias terminator")
        aliases = {}
        for entry in alias_raw[:-2].split(b"\0"):
            match = re.fullmatch(rb"([A-Za-z_]\w*)\.([A-Za-z_]\w*)=([A-Za-z_]\w*)\.([A-Za-z_]\w*)", entry)
            if match is None:
                raise ValueError("Compiled runtime alias encoding")
            owner, key, actual_owner, member = (s.decode("ascii") for s in match.groups())
            if owner != actual_owner or (owner, key) not in slots or (owner, key) in aliases or not (
                    (owner, key) == ("vfsmount", "mnt_user_ns") and member == "mnt_userns" or
                    (owner, key) == ("mm_struct", "mmap_lock") and member in ("mmap_lock", "mmap_sem")):
                raise ValueError("Compiled runtime alias source contract")
            aliases[(owner, key)] = member
        dwarf = native.get_dwarf_info()
        units = [cu for cu in dwarf.iter_CUs() if Path(_name(cu.get_top_DIE())).name == "manager_dynamic_layout.c"]
        if len(units) != 1:
            raise ValueError("Compiled runtime DWARF compilation unit missing/ambiguous")
        types = {}
        for die in units[0].iter_DIEs():
            if die.tag == "DW_TAG_structure_type" and "DW_AT_byte_size" in die.attributes:
                types.setdefault(_name(die), []).append(die)
        fields = []
        for slot, (owner, key) in enumerate(slots):
            at, actual_member = 6 + slot * 3, aliases.get((owner, key), key)
            start, width, owner_bytes = words[at:at + 3]
            alignment, signature = alignments[slot], None
            if (start, width, owner_bytes) == (0xffffffff, 0, 0):
                if alignment:
                    raise ValueError("Compiled runtime absent slot alignment")
            else:
                if not width or not owner_bytes or start > owner_bytes or width > owner_bytes - start or not alignment or alignment > 4096 or alignment & (alignment - 1) or start % alignment:
                    raise ValueError("Compiled runtime slot bounds/alignment")
                matches = [dict(_member(root, actual_member), ownerBytes=_size(root)) for root in types.get(owner, [])]
                matches = [row for row in matches if (row["offset"], row["bytes"], row["ownerBytes"]) == (start, width, owner_bytes)]
                if not matches or len({row["signature"] for row in matches}) != 1:
                    raise ValueError("Compiled runtime table/DWARF member mismatch: " + owner + "." + key)
                signature = matches[0]["signature"]
            fields.append(dict(slot=slot, key=owner + "." + key, type=owner, member=actual_member,
                offsetIndex=at, widthIndex=at + 1, ownerSizeIndex=at + 2, compiledOffset=start,
                compiledBytes=width, compiledOwnerBytes=owner_bytes, signature=signature, alignment=alignment))
        return dict(schemaVersion=1, symbol="msu_runtime_layout", offset=symbol["st_value"], bytes=len(raw),
            section=section.name, sectionFlags=section["sh_flags"], values=words, fields=fields,
            compiledSha256=hashlib.sha256(raw).hexdigest(), claimSha256=_identity(final_path)["sha256"],
            compiledTypeSource="same-lto-native-DWARF", nativeIdentity=_identity(native_path),
            alignmentSha256=hashlib.sha256(alignment_raw).hexdigest(), aliasSha256=hashlib.sha256(alias_raw).hexdigest(),
            compilationUnit="manager_dynamic_layout.c", targetNominalTypesQualified=False)
