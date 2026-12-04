"""Original kernel data pointers, backed by the input Image's relocation loop.

Only the three namespace objects borrowed by pointer are represented here. A
next-symbol boundary is retained as an upper bound, never as a C object size.
"""
import hashlib
import re
import struct

from legacy_image_selected_abi import _Image, _signed

SCHEMA = "maplesu-image-opaque-data/1"
NAMES = frozenset(("init_cred", "init_pid_ns", "mntns_operations"))
_MASK = (1 << 64) - 1


def _need(value, code):
    if not value:
        raise ValueError("LEGACY_IMAGE_OPAQUE_DATA:" + code)


class Facts:
    def __init__(self, image, symbols):
        self.image, self.symbols = image, symbols
        self.view = _Image(image, symbols)
        _need(len(image) >= 64 and image[56:60] == b"ARMd", "IMAGE_HEADER")
        self.kernel_sha256 = hashlib.sha256(image).hexdigest()
        self.text_offset = struct.unpack_from("<Q", image, 8)[0]
        start = self.view.symbol("__relocate_kernel")
        rows = self.view.function("__relocate_kernel")
        _need(len(rows) == 18, "RELOCATE_ROUTINE_EXTENT")
        words = [self.view.word(at) for at, _ in rows]
        literals = []

        def literal(index, register):
            word = words[index]
            _need(word & 0xff00001f == 0x18000000 | register, "RELOCATE_LITERAL")
            at = start + index * 4 + _signed((word >> 5) & 0x7ffff, 19) * 4
            value = self.view.word(at)
            literals.append(dict(offset=at, value=value))
            return value

        table_offset, table_bytes = literal(0, 9), literal(1, 10)
        constants = {}
        for word in words[2:5]:
            register, shift = word & 31, ((word >> 21) & 3) * 16
            immediate = ((word >> 5) & 0xffff) << shift
            if word & 0xff800000 == 0x92800000:
                constants[register] = ~immediate & _MASK
            elif word & 0xff800000 == 0xf2800000 and register in constants:
                constants[register] = (constants[register] & ~(0xffff << shift)) | immediate
            else:
                _need(False, "RELOCATE_LINK_BASE_CONSTANT")
        _need(set(constants) == {11}, "RELOCATE_LINK_BASE_REGISTER")
        for index, expected in enumerate((
                0x8b17016b, 0x8b0b0129, 0x8b0a012a, 0xeb0a013f,
                0x54000102, 0xa8c1b52c, 0xf85f812e, 0x71100dbf,
                0x54ffff61, 0x8b1701ce, 0xf837698e, 0x17fffff8, 0xd65f03c0), 5):
            _need(words[index] == expected, "RELOCATE_ACTUAL_LOOP:" + str(index))
        self.link_base = (constants[11] + self.text_offset) & _MASK
        self.table_start, self.table_bytes = table_offset - self.text_offset, table_bytes
        _need(self.table_start >= 0 and table_bytes > 0 and table_bytes % 24 == 0 and
              self.table_start + table_bytes <= len(image), "RELOCATION_TABLE_BOUNDS")
        self.table = dict(fileOffset=self.table_start, bytes=table_bytes, entryBytes=24,
                          relativeRecords=sum(1 for _ in self._relative()),
                          sha256=hashlib.sha256(image[self.table_start:self.table_start + table_bytes]).hexdigest(),
                          textOffset=self.text_offset, linkedTextAddress=hex(self.link_base),
                          kimageAddress=hex(constants[11]))
        self.routine = dict(fileOffset=start, decisiveInstructions=[dict(offset=at, word=word)
                            for at, word in zip((at for at, _ in rows), words)], literals=literals)
        self.records = {}

    def _relative(self):
        for at in range(self.table_start, self.table_start + self.table_bytes, 24):
            location, info, addend = struct.unpack_from("<QQQ", self.image, at)
            if info == 1027:
                yield at, (location - self.link_base) & _MASK, addend, (addend - self.link_base) & _MASK

    def _region(self, name, start, end):
        text_end, ro_start, ro_end, data_start = map(self.view.symbol,
            ("_etext", "__start_rodata", "__end_rodata", "_sdata"))
        _need(0 < text_end <= ro_start < ro_end <= data_start < len(self.image), "DATA_BOUNDARIES")
        if name == "mntns_operations":
            _need(ro_start <= start < end <= ro_end, "RODATA_SYMBOL_RANGE")
            return dict(kind="read-only-data", beginSymbol="__start_rodata", beginOffset=ro_start,
                        endOffset=ro_end, endSource="__end_rodata")
        _need(data_start <= start < end <= len(self.image), "DATA_SYMBOL_RANGE")
        return dict(kind="loaded-post-init-data", beginSymbol="_sdata", beginOffset=data_start,
                    endOffset=len(self.image), endSource="input-file-boundary")

    def _callbacks(self):
        result = {}
        text_start, text_end = map(self.view.symbol, ("_stext", "_etext"))
        for logical in ("mntns_get", "mntns_put", "mntns_install", "mntns_owner"):
            pattern = re.compile(re.escape(logical) + r"(?:\$[0-9a-f]{32})?\Z")
            names = sorted({name for _, _, name in self.symbols.rows if pattern.fullmatch(name)})
            _need(len(names) == 1, "CALLBACK_BODY_NAME:" + logical)
            body_name = names[0]
            body, canonical = self.view.symbol(body_name), self.view.symbol(body_name + ".cfi_jt")
            word = self.view.word(canonical)
            _need(text_start <= body < text_end and text_start <= canonical < text_end and
                  word & 0xfc000000 == 0x14000000 and
                  canonical + _signed(word & 0x3ffffff, 26) * 4 == body,
                  "CALLBACK_CANONICAL_BRANCH:" + logical)
            _need(canonical not in result, "CALLBACK_CANONICAL_ALIAS")
            result[canonical] = dict(logicalName=logical, canonicalName=body_name + ".cfi_jt",
                canonicalOffset=canonical, canonicalJumpWord=word, bodyName=body_name, bodyOffset=body)
        return result

    def selected(self, name):
        _need(name in NAMES, "UNSUPPORTED_SYMBOL:" + name)
        if name in self.records:
            return self.records[name]
        start = self.view.symbol(name)
        end = self.symbols.next_offset(start)
        _need(end is not None and 0 <= start < end <= len(self.image) and start % 8 == 0,
              "DATA_SYMBOL_BOUNDARY:" + name)
        region = self._region(name, start, end)
        callbacks = self._callbacks() if name == "mntns_operations" else {}
        data_targets = {}
        for target in (("init_task", "init_user_ns") if name == "init_pid_ns" else
                       ("root_user", "init_user_ns", "init_groups") if name == "init_cred" else ()):
            values = set(self.symbols.all_offsets(target))
            if len(values) == 1:
                data_targets[values.pop()] = target
        relocations, slots, bound_callbacks = [], set(), set()
        for record, slot, addend, target in self._relative():
            if not start <= slot < end:
                continue
            _need(slot % 8 == 0 and slot + 8 <= end and slot not in slots, "DATA_RELOCATION_SLOT")
            slots.add(slot)
            row = dict(recordOffset=record, targetOffset=slot, slotOffset=slot - start, info=1027,
                       linkedTargetAddress=hex((self.link_base + slot) & _MASK), linkedAddendAddress=hex(addend),
                       addendOffset=target, raw=self.image[record:record + 24].hex())
            if target in callbacks:
                row["callback"] = callbacks[target]
                bound_callbacks.add(target)
            elif target in data_targets:
                row["targetSymbol"] = data_targets[target]
            elif name == "mntns_operations" and slot == start:
                _need(target < len(self.image), "DATA_NAME_BOUNDS")
                stop = self.image.find(b"\0", target, min(len(self.image), target + 64))
                _need(stop >= target and all(32 <= byte <= 126 for byte in self.image[target:stop]), "DATA_NAME_STRING")
                row["targetText"] = self.image[target:stop].decode("ascii")
            relocations.append(row)
        _need(bool(relocations), "DATA_RELOCATIONS:" + name)
        _need(not callbacks or bound_callbacks == set(callbacks), "DATA_CALLBACK_BINDINGS")
        source = self.image[start:end]
        result = dict(schema=SCHEMA, origin="input-image-relocations", name=name,
            consumption="borrow-original-target-pointer", kernelBytes=len(self.image),
            kernelSha256=self.kernel_sha256, fileOffset=start, uniqueSymbol=True, dataRegion=region,
            boundaryUpperBound=dict(kind="next-symbol-start", bytes=end - start, nextSymbolOffset=end,
                                    completeCType=False, boundaryIsCSize=False),
            sourceBytesSha256=hashlib.sha256(source).hexdigest(), sourceBytes=source.hex(),
            relocationTable=self.table, relocateRoutine=self.routine, relocations=relocations)
        self.records[name] = result
        return result


def derive(image, symbols):
    return Facts(image, symbols)


def selected_data(image, symbols, name):
    return derive(image, symbols).selected(name)
