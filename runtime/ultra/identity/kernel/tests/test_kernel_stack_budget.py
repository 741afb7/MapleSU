"""Bound the shipped AArch64 UID-sync frames before filesystem/OEM calls.

This inspects compiled production functions, including their inlined callees;
it does not infer a kernel-stack budget from source-level local declarations.
"""
import argparse
import hashlib
import json
from pathlib import Path
import struct

from elftools.elf.elffile import ELFFile


UID_SYNC_TRACE = (
    'sdk_execve', 'msu_manager_resident_dispatch', 'msu_owner_request',
    'msu_management_dispatch', 'msu_management_runtime_uid_sync',
    'msu_su_runtime_sync_held', 'msu_su_observed_sync', 'msu_observed_scan',
    'msu_durable_grant', 'msu_su_modern_authority_grant',
    'msu_auth_modern_read', 'msu_auth_one_store', 'msu_auth_read',
    'msu_kernel_read_protected_document',
)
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


def inspect(bridge):
    rows = []
    with bridge.open('rb') as stream:
        elf = ELFFile(stream)
        if elf['e_machine'] != 'EM_AARCH64' or not elf.little_endian:
            raise ValueError('Expected a little-endian AArch64 production ELF')
        symbols = elf.get_section_by_name('.symtab')
        if symbols is None:
            raise ValueError('Production function symbol table is required')
        build_id = None
        for section in elf.iter_sections():
            if section['sh_type'] == 'SHT_NOTE':
                for note in section.iter_notes():
                    if note['n_type'] == 'NT_GNU_BUILD_ID':
                        build_id = note['n_desc']
        for name in UID_SYNC_TRACE:
            found = [symbol for symbol in symbols.get_symbol_by_name(name) or []
                     if symbol['st_info']['type'] == 'STT_FUNC' and symbol['st_size']]
            if len(found) != 1:
                raise ValueError('Expected one compiled trace function: ' + name)
            symbol = found[0]
            section = elf.get_section(symbol['st_shndx'])
            start = symbol['st_value'] - section['sh_addr']
            size = symbol['st_size']
            tails = {relocation['r_offset'] - start
                     for relocations in elf.iter_sections()
                     if relocations['sh_type'] in ('SHT_RELA', 'SHT_REL') and
                     relocations['sh_info'] == symbol['st_shndx']
                     for relocation in relocations.iter_relocations()
                     if relocation['r_info_type'] == 282}  # R_AARCH64_JUMP26
            try:
                frame, prologue = a64_entry_stack(section.data()[start:start + size], tails)
            except ValueError as error:
                raise ValueError(f'{name}: {error}') from error
            rows.append(dict(function=name, frameBytes=frame, prologue=prologue))
    total = sum(row['frameBytes'] for row in rows)
    return dict(schema='maplesu-native-stack-budget/1',
                bridge=dict(path=str(bridge), bytes=bridge.stat().st_size,
                            sha256=hashlib.sha256(bridge.read_bytes()).hexdigest(), buildId=build_id),
                route='UID sync -> protected authority read -> kernel_read',
                frames=rows, nativeBytes=total, budgetBytes=UID_SYNC_BUDGET,
                passed=total <= UID_SYNC_BUDGET,
                scope='Compiled native-frame bound; Android kernel execution is separate')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--bridge', type=Path, required=True)
    parser.add_argument('--report', type=Path, required=True)
    args = parser.parse_args()
    report = inspect(args.bridge)
    args.report.parent.mkdir(parents=True, exist_ok=True)
    with args.report.open('x', encoding='utf-8') as stream:
        stream.write(json.dumps(report, indent=2) + '\n')
    print(json.dumps(report, indent=2), flush=True)
    if not report['passed']:
        raise SystemExit('UID_SYNC_NATIVE_STACK_BUDGET_EXCEEDED')


if __name__ == '__main__':
    main()
