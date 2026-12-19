"""Bound the shipped AArch64 UID-sync frames before filesystem/OEM calls.

This inspects compiled production functions, including their inlined callees;
it does not infer a kernel-stack budget from source-level local declarations.
"""
import argparse
import hashlib
from io import BytesIO
import json
from pathlib import Path
import struct

from elftools.dwarf.descriptions import describe_form_class
from elftools.elf.elffile import ELFFile


UID_SYNC_TRACE = (
    'sdk_execve', 'msu_manager_resident_dispatch', 'msu_owner_request',
    'msu_management_dispatch', 'msu_management_runtime_uid_sync',
    'msu_su_runtime_sync_held', 'msu_su_observed_sync', 'msu_observed_scan',
    'msu_observed_scan_one', 'msu_su_registry_refresh', 'msu_observed_read_grant',
    'msu_durable_grant', 'msu_su_modern_authority_grant',
    'msu_auth_modern_read', 'msu_auth_one_store', 'msu_auth_read',
    'msu_kernel_read_protected_document', 'msu_open_protected',
)
# Capture and authority reads occur sequentially in scan_one. Bound each real
# nesting separately, including the native path walker before its VFS call.
UID_SYNC_TRACES = {
    'authority': UID_SYNC_TRACE,
    'capture_document': UID_SYNC_TRACE[:9] + (
        'msu_observed_capture', 'msu_kernel_read_protected_document', 'msu_open_protected'),
    'capture_apk': UID_SYNC_TRACE[:9] + (
        'msu_observed_capture', 'msu_observed_open_apk', 'msu_kernel_stat_protected_path',
        'msu_open_protected'),
}
# The failing device has a 16 KiB task stack. Leave at least 12 KiB for the
# syscall entry, VFS/F2FS/block I/O, scheduler and its OEM vendor hooks.
UID_SYNC_BUDGET = 4096


def signed(value, bits):
    return value - (1 << bits) if value & (1 << (bits - 1)) else value


def a64_stack_change(word):
    """Positive is a reservation; unsupported SP writes remain real failures."""
    if word & 31 == 31 and not word & (1 << 29):
        if word & 0x1f000000 == 0x11000000:  # ADD/SUB immediate, not flags
            if not word & (1 << 31) or (word >> 5) & 31 != 31:
                raise ValueError(f'Unsupported SP base/width: {word:08x}')
            size = ((word >> 10) & 0xfff) << (12 if word & (1 << 22) else 0)
            return size if word & (1 << 30) else -size
        if word & 0x1f000000 == 0x0b000000:
            raise ValueError(f'Unsupported dynamic SP arithmetic: {word:08x}')
    if word & 31 == 31 and word & 0x1f800000 == 0x12000000 and (word >> 29) & 3 != 3:
        raise ValueError(f'Unsupported logical SP write: {word:08x}')
    if word & 0x3a0003e0 == 0x280003e0 and (word >> 23) & 3 in (1, 3):
        if word & (1 << 26):
            raise ValueError('SIMD stack write is outside the kernel frame contract')
        return -signed((word >> 15) & 127, 7) * (8 if word & (1 << 31) else 4)
    if word & 0x3b2003e0 == 0x380003e0 and (word >> 10) & 3 in (1, 3):
        return -signed((word >> 12) & 511, 9)  # STR/LDR immediate writeback
    return 0


def a64_entry_stack(code, external_branches=()):
    """Bound every entry path through the first call, including shrink wrapping.

    Follow local conditional/direct branches instead of treating an early
    parameter check as a zero-byte frame. Every fixed reservation in the whole
    function must be covered by these entry paths. Later/dynamic reservations
    and inconsistent SP states fail, rather than silently understating usage.
    """
    words = [word for (word,) in struct.iter_unpack('<I', code)]
    changes = {4 * i: a64_stack_change(word) for i, word in enumerate(words)}
    pending, seen, boundaries, maximum = [(0, 0)], {}, 0, 0
    while pending:
        offset, depth = pending.pop()
        if offset < 0 or offset >= len(code) or offset % 4:
            raise ValueError(f'Entry branch leaves the function: {offset}')
        if offset in seen:
            if seen[offset] != depth:
                raise ValueError('Inconsistent or growing entry stack')
            continue
        seen[offset] = depth
        depth += changes[offset]
        if depth < 0:
            raise ValueError('Entry stack released beyond its reservation')
        maximum = max(maximum, depth)
        word = words[offset // 4]
        if word & 0xfc000000 == 0x94000000 or word & 0xfe000000 == 0xd6000000:
            boundaries += 1  # BL, register call/branch or return
            continue
        if word & 0xfc000000 == 0x14000000:
            target = offset + signed(word & 0x3ffffff, 26) * 4
            if offset in external_branches or target < 0 or target >= len(code):
                boundaries += 1  # tail call
            else:
                pending.append((target, depth))
            continue
        if word & 0xff000010 == 0x54000000 or word & 0x7e000000 == 0x34000000:
            pending.append((offset + signed((word >> 5) & 0x7ffff, 19) * 4, depth))
        elif word & 0x7e000000 == 0x36000000:
            pending.append((offset + signed((word >> 5) & 0x3fff, 14) * 4, depth))
        pending.append((offset + 4, depth))
    if not boundaries:
        raise ValueError('No bounded entry call or return')
    if any(change > 0 and offset not in seen for offset, change in changes.items()):
        raise ValueError('Stack reservation outside the inspected entry paths')
    return maximum, [f'{offset:04x}: {words[offset // 4]:08x}' for offset in sorted(seen)]


def trace_functions(elf, trace):
    if elf['e_machine'] != 'EM_AARCH64' or not elf.little_endian or elf['e_type'] != 'ET_REL':
        raise ValueError('Expected a little-endian AArch64 relocatable production ELF')
    symbols = elf.get_section_by_name('.symtab')
    if symbols is None:
        raise ValueError('Production function symbol table is required')
    functions = {}
    for name in trace:
        named = symbols.get_symbol_by_name(name) or []
        found = [symbol for symbol in named
                 if symbol['st_info']['type'] == 'STT_FUNC' and symbol['st_size']]
        if not named:
            continue
        if len(found) != 1 or not isinstance(found[0]['st_shndx'], int):
            raise ValueError('Expected one compiled trace function: ' + name)
        symbol = found[0]
        section = elf.get_section(symbol['st_shndx'])
        start, size = symbol['st_value'] - section['sh_addr'], symbol['st_size']
        if not section['sh_flags'] & 4 or start < 0 or start % 4 or size % 4 or start + size > len(section.data()):
            raise ValueError('Invalid executable trace extent: ' + name)
        functions[name] = dict(section=section.name, sectionIndex=symbol['st_shndx'],
                               address=symbol['st_value'], offset=start, bytes=size)
    return functions


def build_id(elf):
    found = [note['n_desc'] for section in elf.iter_sections()
             if section['sh_type'] == 'SHT_NOTE' for note in section.iter_notes()
             if note['n_type'] == 'NT_GNU_BUILD_ID']
    if len(found) > 1:
        raise ValueError('Ambiguous production build ID')
    return found[0] if found else None


def bind_debug(elf, debug, functions, trace):
    def executable_sections(source):
        sections = {}
        for section in source.iter_sections():
            if not section['sh_flags'] & 4:
                continue
            if section.name in sections:
                raise ValueError('Ambiguous executable section: ' + section.name)
            sections[section.name] = (tuple(section[key] for key in (
                'sh_type', 'sh_flags', 'sh_addr', 'sh_size', 'sh_addralign', 'sh_entsize')), section.data())
        return sections
    expected, actual = executable_sections(elf), executable_sections(debug)
    if expected != actual:
        raise ValueError('Debug ELF executable sections differ from the production ELF')
    debug_functions = trace_functions(debug, trace)
    facts = lambda values: {name: {key: value for key, value in row.items() if key != 'sectionIndex'}
                            for name, row in values.items()}
    if facts(functions) != facts(debug_functions) or build_id(elf) != build_id(debug):
        raise ValueError('Debug ELF trace symbols/build ID differ from the production ELF')
    return [dict(section=name, bytes=len(value[1]), sha256=hashlib.sha256(value[1]).hexdigest())
            for name, value in sorted(expected.items())]


def relocated_dwarf(elf):
    if elf.get_section_by_name('.debug_info') is None:
        raise ValueError('Inline coverage requires the matching unstripped ELF DWARF')
    dwarf = elf.get_dwarf_info(relocate_dwarf_sections=False, follow_links=False)
    origins, extents = {}, {}
    for relocations in elf.iter_sections():
        if relocations['sh_type'] not in ('SHT_RELA', 'SHT_REL'):
            continue
        target = elf.get_section(relocations['sh_info'])
        if not target.name.startswith('.debug_'):
            continue
        descriptor = getattr(dwarf, target.name[1:] + '_sec', None)
        if descriptor is None or relocations['sh_type'] != 'SHT_RELA':
            raise ValueError('Unsupported DWARF relocation section: ' + target.name)
        symbols = elf.get_section(relocations['sh_link'])
        for relocation in relocations.iter_relocations():
            kind = relocation['r_info_type']
            if kind == 0:  # R_AARCH64_NONE is a real no-op, including in the shipped 5.10 ELF.
                continue
            if kind not in (257, 258):  # R_AARCH64_ABS64 / ABS32
                raise ValueError(f'Unsupported DWARF relocation: {kind}')
            symbol = symbols.get_symbol(relocation['r_info_sym'])
            offset, width = relocation['r_offset'], 8 if kind == 257 else 4
            value = symbol['st_value'] + relocation['r_addend']
            key = (target.name, offset)
            if offset < 0 or offset + width > descriptor.size or not 0 <= value < 1 << (8 * width) or key in origins:
                raise ValueError('Invalid DWARF relocation extent/value')
            descriptor.stream.seek(offset)
            descriptor.stream.write(value.to_bytes(width, 'little'))
            section = elf.get_section(symbol['st_shndx']).name if isinstance(symbol['st_shndx'], int) else symbol['st_shndx']
            origins[key] = (section, width)
            extents.setdefault(target.name, []).append((offset, offset + width))
    for ranges in extents.values():
        ordered = sorted(ranges)
        if any(first[1] > second[0] for first, second in zip(ordered, ordered[1:])):
            raise ValueError('Overlapping DWARF relocations')
    return dwarf, origins


def die_name(die):
    seen = set()
    while die is not None:
        if die.offset in seen:
            raise ValueError('Cyclic DWARF abstract origin/specification')
        seen.add(die.offset)
        if 'DW_AT_name' in die.attributes:
            return die.attributes['DW_AT_name'].value.decode('utf-8')
        link = next((key for key in ('DW_AT_abstract_origin', 'DW_AT_specification') if key in die.attributes), None)
        die = die.get_DIE_from_attribute(link) if link else None
    return None


def dwarf_bytes(descriptor, offset, size):
    if descriptor is None or offset < 0 or offset + size > descriptor.size:
        raise ValueError('DWARF read leaves its section')
    descriptor.stream.seek(offset)
    data = descriptor.stream.read(size)
    if len(data) != size:
        raise ValueError('Incomplete DWARF section read')
    return data


def dwarf_address(attribute, die, dwarf, origins, section):
    if attribute.form == 'DW_FORM_addr':
        if origins.get(('.debug_info', attribute.offset)) != (section, 8):
            raise ValueError('Inline DWARF address has no matching executable section relocation')
        return attribute.value
    if die.cu['version'] != 5 or attribute.form not in (
            'DW_FORM_addrx', 'DW_FORM_addrx1', 'DW_FORM_addrx2', 'DW_FORM_addrx3', 'DW_FORM_addrx4'):
        raise ValueError('Unsupported inline DWARF address form')
    base = die.cu.get_top_DIE().attributes.get('DW_AT_addr_base')
    if base is None or origins.get(('.debug_info', base.offset)) != ('.debug_addr', 4):
        raise ValueError('DWARF5 address base has no matching table relocation')
    start = base.value - 8
    length, version, width, segment = struct.unpack('<IHBB', dwarf_bytes(dwarf.debug_addr_sec, start, 8))
    end = start + 4 + length
    if (version != 5 or width != 8 or segment or length < 4 or
            end > dwarf.debug_addr_sec.size or (end - base.value) % 8):
        raise ValueError('Invalid DWARF5 address-table contribution')
    offset = base.value + attribute.raw_value * 8
    if attribute.raw_value < 0 or offset + 8 > end or origins.get(('.debug_addr', offset)) != (section, 8):
        raise ValueError('DWARF5 indexed address has no matching executable section relocation')
    address = int.from_bytes(dwarf_bytes(dwarf.debug_addr_sec, offset, 8), 'little')
    if address != attribute.value:
        raise ValueError('DWARF5 indexed address value differs')
    return address


def dwarf5_ranges(die, dwarf, origins, section):
    attribute = die.attributes['DW_AT_ranges']
    base = die.cu.get_top_DIE().attributes.get('DW_AT_rnglists_base')
    if (attribute.form != 'DW_FORM_rnglistx' or base is None or
            origins.get(('.debug_info', base.offset)) != ('.debug_rnglists', 4)):
        raise ValueError('Unsupported DWARF5 range-list table binding')
    descriptor = dwarf.debug_rnglists_sec
    start = base.value - 12
    length, version, width, segment, count = struct.unpack('<IHBBI', dwarf_bytes(descriptor, start, 12))
    end, table_end = start + 4 + length, base.value + 4 * count
    if (version != 5 or width != 8 or segment or length < 8 or end > descriptor.size or
            table_end > end or not 0 <= attribute.raw_value < count):
        raise ValueError('Invalid DWARF5 range-list contribution')
    offset = base.value + int.from_bytes(dwarf_bytes(descriptor, base.value + attribute.raw_value * 4, 4), 'little')
    if offset != attribute.value or not table_end <= offset < end:
        raise ValueError('DWARF5 range-list index leaves its contribution')
    pc = die.cu.get_top_DIE().attributes.get('DW_AT_low_pc')
    if pc is None:
        raise ValueError('DWARF5 offset pairs require a verified compilation-unit base')
    address = dwarf_address(pc, die, dwarf, origins, section)
    data = dwarf_bytes(descriptor, offset, end - offset)
    if any(name == '.debug_rnglists' and offset <= at < end for name, at in origins):
        raise ValueError('Unexpected relocation in DWARF5 offset-pair range data')
    position = 0

    def uleb():
        nonlocal position
        value = 0
        for shift in range(0, 70, 7):
            if position >= len(data):
                raise ValueError('Truncated DWARF5 range offset')
            byte = data[position]
            position += 1
            value |= (byte & 127) << shift
            if not byte & 128:
                if value >= 1 << 64:
                    break
                return value
        raise ValueError('DWARF5 range offset overflow')

    ranges = []
    while position < len(data):
        kind = data[position]
        position += 1
        if kind == 0:  # DW_RLE_end_of_list
            return ranges
        if kind != 4:  # The shipped Clang contributions use DW_RLE_offset_pair.
            raise ValueError('Unsupported DWARF5 range entry')
        first, last = address + uleb(), address + uleb()
        if first >= 1 << 64 or last >= 1 << 64:
            raise ValueError('DWARF5 absolute range overflow')
        ranges.append((first, last))
    raise ValueError('Unterminated DWARF5 range list')


def die_ranges(die, dwarf, origins, section):
    if die.cu['version'] not in (4, 5) or die.cu['address_size'] != 8 or die.cu.structs.dwarf_format != 32:
        raise ValueError('Unsupported inline DWARF address/range format')
    low, high = die.attributes.get('DW_AT_low_pc'), die.attributes.get('DW_AT_high_pc')
    if low is not None and high is not None:
        start = dwarf_address(low, die, dwarf, origins, section)
        high_class = 'address' if high.form.startswith('DW_FORM_addr') else describe_form_class(high.form)
        if high_class not in ('constant', 'address'):
            raise ValueError('Unsupported inline DWARF end address')
        ranges = [(start, start + high.value if high_class == 'constant' else dwarf_address(high, die, dwarf, origins, section))]
    elif 'DW_AT_ranges' in die.attributes and die.cu['version'] == 5:
        ranges = dwarf5_ranges(die, dwarf, origins, section)
    elif 'DW_AT_ranges' in die.attributes:
        attribute = die.attributes['DW_AT_ranges']
        base = die.cu.get_top_DIE().attributes.get('DW_AT_low_pc')
        if origins.get(('.debug_info', attribute.offset)) != ('.debug_ranges', die.cu.structs.dwarf_format // 8):
            raise ValueError('Unsupported inline DWARF range base/section')
        base_origin = origins.get(('.debug_info', base.offset)) if base is not None else None
        if base is not None and (base.value or base_origin) and base_origin != (section, 8):
            raise ValueError('Inline DWARF base has no matching executable section relocation')
        ranges = []
        for entry in dwarf.range_lists().get_range_list_at_offset(attribute.value, cu=die.cu):
            if not hasattr(entry, 'begin_offset'):
                raise ValueError('Unsupported inline DWARF range base entry')
            pair = [origins.get(('.debug_ranges', entry.entry_offset + delta)) for delta in (0, 8)]
            if pair == [(section, 8), (section, 8)] and (base is None or not base.value):
                adjustment = 0
            elif pair == [None, None] and base is not None and base_origin == (section, 8):
                adjustment = base.value
            else:
                raise ValueError('Inline DWARF range has no matching executable section relocations')
            ranges.append((entry.begin_offset + adjustment, entry.end_offset + adjustment))
    else:
        raise ValueError('Inline DWARF code range is required')
    if not ranges or any(start < 0 or start % 4 or end % 4 or start >= end for start, end in ranges):
        raise ValueError('Invalid inline DWARF code range')
    return sorted(ranges)


def inline_frames(debug, functions, missing, trace):
    dwarf, origins = relocated_dwarf(debug)
    evidence = {name: [] for name in missing}
    for cu in dwarf.iter_CUs():
        for die in cu.iter_DIEs():
            if die.tag != 'DW_TAG_inlined_subroutine' or die_name(die) not in evidence:
                continue
            name, parent = die_name(die), die.get_parent()
            while parent is not None and parent.tag != 'DW_TAG_subprogram':
                parent = parent.get_parent()
            ancestor = die_name(parent) if parent is not None else None
            if ancestor not in functions:
                continue  # Other callers do not prove this trace's missing frame.
            if trace.index(ancestor) >= trace.index(name) or 'DW_AT_abstract_origin' not in die.attributes:
                raise ValueError('Inline DWARF ancestor/origin is not an earlier compiled trace frame: ' + name)
            origin = die.get_DIE_from_attribute('DW_AT_abstract_origin')
            if origin.tag != 'DW_TAG_subprogram' or die_name(origin) != name or origin.attributes.get('DW_AT_inline') is None or origin.attributes['DW_AT_inline'].value not in (1, 3):
                raise ValueError('Inline DWARF abstract subprogram is required: ' + name)
            function = functions[ancestor]
            start, end = function['address'], function['address'] + function['bytes']
            if die_ranges(parent, dwarf, origins, function['section']) != [(start, end)]:
                raise ValueError('Inline DWARF ancestor does not match its compiled function: ' + name)
            ranges = die_ranges(die, dwarf, origins, function['section'])
            if any(first < start or last > end for first, last in ranges):
                raise ValueError('Inline DWARF range leaves its compiled ancestor: ' + name)
            evidence[name].append(dict(dieOffset=die.offset, abstractDieOffset=origin.offset,
                                       ancestorDieOffset=parent.offset, coveredBy=ancestor,
                                       section=function['section'], ranges=ranges))
    rows = {}
    for name, sites in evidence.items():
        if not sites or len({(site['coveredBy'], site['ancestorDieOffset'], site['abstractDieOffset']) for site in sites}) != 1:
            raise ValueError('Expected one verified inline origin and compiled ancestor: ' + name)
        rows[name] = dict(function=name, kind='inlined', coveredBy=sites[0]['coveredBy'], inlineEvidence=sites)
    return rows


def inspect_trace(bridge, debug_bridge, trace):
    payload = bridge.read_bytes()
    elf = ELFFile(BytesIO(payload))
    functions, debug_receipt = trace_functions(elf, trace), None
    missing = [name for name in trace if name not in functions]
    if missing and debug_bridge is None:
        raise ValueError('Expected one compiled trace function: ' + missing[0])
    inline = {}
    if debug_bridge is not None:
        debug_payload = debug_bridge.read_bytes()
        debug = ELFFile(BytesIO(debug_payload))
        sections = bind_debug(elf, debug, functions, trace)
        debug_receipt = dict(path=str(debug_bridge), bytes=len(debug_payload),
                             sha256=hashlib.sha256(debug_payload).hexdigest(), buildId=build_id(debug),
                             matchingExecutableSections=sections)
        if missing:
            inline = inline_frames(debug, functions, missing, trace)
    rows = []
    for name in trace:
        if name in inline:
            rows.append(inline[name])
            continue
        function = functions[name]
        start, size = function['offset'], function['bytes']
        section = elf.get_section(function['sectionIndex'])
        tails = {relocation['r_offset'] - start
                 for relocations in elf.iter_sections()
                 if relocations['sh_type'] in ('SHT_RELA', 'SHT_REL') and
                 relocations['sh_info'] == function['sectionIndex']
                 for relocation in relocations.iter_relocations()
                 if relocation['r_info_type'] == 282}  # R_AARCH64_JUMP26
        try:
            frame, prologue = a64_entry_stack(section.data()[start:start + size], tails)
        except ValueError as error:
            raise ValueError(f'{name}: {error}') from error
        rows.append(dict(function=name, kind='compiled', frameBytes=frame, prologue=prologue,
                         section=section.name, address=function['address'], bytes=size))
    total = sum(row['frameBytes'] for row in rows if row['kind'] == 'compiled')
    return dict(schema='maplesu-native-stack-budget/2',
                bridge=dict(path=str(bridge), bytes=len(payload), sha256=hashlib.sha256(payload).hexdigest(), buildId=build_id(elf)),
                debugBridge=debug_receipt,
                route='UID sync -> protected read/open -> kernel_read/VFS',
                frames=rows, nativeBytes=total, budgetBytes=UID_SYNC_BUDGET,
                passed=total <= UID_SYNC_BUDGET,
                counting='Sum compiled trace frames; verified inline sites are covered by their compiled ancestor. '
                         'Retained standalone functions remain in this conservative bound even when also inlined at a call site.',
                scope='Compiled native-frame bound; Android kernel execution is separate')


def inspect(bridge, debug_bridge=None):
    reports = {name: inspect_trace(bridge, debug_bridge, trace) for name, trace in UID_SYNC_TRACES.items()}
    first = next(iter(reports.values()))
    if any(report['bridge'] != first['bridge'] or report['debugBridge'] != first['debugBridge']
           for report in reports.values()):
        raise ValueError('Production/debug ELF changed between inspected routes')
    result = {key: value for key, value in first.items() if key not in ('frames', 'nativeBytes', 'passed')}
    result['routes'] = {name: {key: report[key] for key in ('frames', 'nativeBytes', 'passed')}
                        for name, report in reports.items()}
    result['nativeBytes'] = max(report['nativeBytes'] for report in reports.values())
    result['limitingRoute'] = max(reports, key=lambda name: reports[name]['nativeBytes'])
    result['passed'] = all(report['passed'] for report in reports.values())
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--bridge', type=Path, required=True)
    parser.add_argument('--debug-bridge', type=Path)
    parser.add_argument('--report', type=Path, required=True)
    args = parser.parse_args()
    report = inspect(args.bridge, args.debug_bridge)
    args.report.parent.mkdir(parents=True, exist_ok=True)
    with args.report.open('x', encoding='utf-8') as stream:
        stream.write(json.dumps(report, indent=2) + '\n')
    print(json.dumps(report, indent=2), flush=True)
    if not report['passed']:
        raise SystemExit('UID_SYNC_NATIVE_STACK_BUDGET_EXCEEDED')


if __name__ == '__main__':
    main()
