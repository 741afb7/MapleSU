"""Machine-code regressions for the compiled UID-sync frame inspection."""
from io import BytesIO
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch

from elftools.elf.elffile import ELFFile

from test_kernel_stack_budget import a64_entry_stack, inspect


def code(*words):
    return struct.pack('<' + 'I' * len(words), *words)


def elf_fixture(sites=(('caller', 0, 0, 4),), *, debug=True, caller_word=0xd10043ff,
                duplicate=False, build_note=None, cu_base=None, dwarf_version=4):
    """Two real A64 frames and relocated DWARF4; no compiler or host ELF needed."""
    sections = [dict(name='', type=0, data=b'', flags=0, align=1)]

    def add(name, kind, data, flags=0, align=1, link=0, info=0, entsize=0):
        sections.append(dict(name=name, type=kind, data=data, flags=flags,
                             align=align, link=link, info=info, entsize=entsize))
        return len(sections) - 1

    text = add('.text', 1, code(caller_word, 0xd65f03c0, 0xd10083ff, 0xd65f03c0), 6, 4)
    rodata = add('.rodata', 1, bytes(8), 2, 8)
    strings = add('.strtab', 3, b'\0caller\0leaf\0')
    symbols = add('.symtab', 2, b'', align=8, link=strings, entsize=24)
    entries = [bytes(24), struct.pack('<IBBHQQ', 0, 3, 0, text, 0, 0),
               struct.pack('<IBBHQQ', 0, 3, 0, rodata, 0, 0)]
    if debug and dwarf_version == 5:
        def uleb(value):
            result = bytearray()
            while value >= 128:
                result.append((value & 127) | 128)
                value >>= 7
            result.append(value)
            return bytes(result)

        abbrev = bytes((1, 0x11, 1, 0x11, 0x1b, 0x73, 0x17, 0x74, 0x17, 0, 0,
                        2, 0x2e, 1, 3, 8, 0x11, 0x1b, 0x12, 6, 0, 0,
                        3, 0x1d, 0, 0x31, 0x13, 0x55, 0x23, 0, 0,
                        4, 0x2e, 0, 3, 8, 0x20, 0x0b, 0, 0, 0))
        add('.debug_abbrev', 1, abbrev)
        addr = add('.debug_addr', 1, struct.pack('<IHBB', 28, 5, 8, 0) + bytes(24))
        offsets, lists = [], bytearray()
        for _, _, first, last in sites:
            offsets.append(len(sites) * 4 + len(lists))
            lists += b'\x04' + uleb(first) + uleb(last) + b'\0'
        rng = add('.debug_rnglists', 1, struct.pack('<IHBBI', 8 + len(sites) * 4 + len(lists),
            5, 8, 0, len(sites)) + b''.join(struct.pack('<I', offset) for offset in offsets) + lists)
        entries.extend((struct.pack('<IBBHQQ', 0, 3, 0, addr, 0, 0),
                        struct.pack('<IBBHQQ', 0, 3, 0, rng, 0, 0)))
        info = bytearray(bytes(4) + struct.pack('<HBBI', 5, 1, 8, 0) + b'\x01\0')
        info_relocations = [(len(info), (3 << 32) | 258, 8), (len(info) + 4, (4 << 32) | 258, 12)]
        info += bytes(8)
        references = []
        for parent in dict.fromkeys(site[0] for site in sites) or ('caller',):
            info += b'\x02' + parent.encode() + b'\0' + bytes([2 if parent == 'leaf' else 1]) + struct.pack('<I', 8)
            for index, (candidate, origin, _, _) in enumerate(sites):
                if candidate != parent:
                    continue
                info += b'\x03'
                references.append((len(info), origin))
                info += bytes(4) + uleb(index)
            info += b'\0'
        abstract = {}
        for origin in dict.fromkeys(site[1] for site in sites):
            abstract[origin] = len(info)
            info += b'\x04missing\0\x01'
        info += b'\0'
        for offset, origin in references:
            struct.pack_into('<I', info, offset, abstract[origin])
        struct.pack_into('<I', info, 0, len(info) - 4)
        debug_info = add('.debug_info', 1, bytes(info))
        add('.rela.debug_info', 4, b''.join(struct.pack('<QQq', *row) for row in info_relocations),
            align=8, link=symbols, info=debug_info, entsize=24)
        add('.rela.debug_addr', 4, b''.join(struct.pack('<QQq', offset, (1 << 32) | 257, value)
            for offset, value in ((8, 0), (16, 0), (24, 8))), align=8, link=symbols, info=addr, entsize=24)
    elif debug:
        cu_attributes = (0x11, 1) if cu_base is not None else ()
        abbrev = bytes((1, 0x11, 1, *cu_attributes, 0, 0, 2, 0x2e, 1, 3, 8, 0x11, 1, 0x12, 6, 0, 0,
                        3, 0x1d, 0, 0x31, 0x13, 0x55, 0x17, 0, 0,
                        4, 0x2e, 0, 3, 8, 0x20, 0x0b, 0, 0, 0))
        add('.debug_abbrev', 1, abbrev)
        info = bytearray(bytes(4) + struct.pack('<HIB', 4, 0, 8) + b'\x01')
        info_relocations, range_relocations, references, ranges = [], [], [], bytearray()
        if cu_base is not None:
            info_relocations.append((len(info), (1 << 32) | 257, cu_base))
            info += bytes(8)
        for parent in dict.fromkeys(site[0] for site in sites) or ('caller',):
            first = 8 if parent == 'leaf' else 0
            info += b'\x02' + parent.encode() + b'\0'
            info_relocations.append((len(info), (1 << 32) | 257, first))
            info += bytes(8) + struct.pack('<I', 8)
            for candidate, origin, start, end in sites:
                if candidate != parent:
                    continue
                info += b'\x03'
                references.append((len(info), origin))
                info += bytes(4)
                info_relocations.append((len(info), (3 << 32) | 258, len(ranges)))
                info += bytes(4)
                if cu_base is None:
                    range_relocations.extend(((len(ranges), (1 << 32) | 257, start),
                                              (len(ranges) + 8, (1 << 32) | 257, end)))
                    ranges += bytes(32)  # A relocated pair followed by its terminator.
                else:
                    ranges += struct.pack('<QQ', start - cu_base, end - cu_base) + bytes(16)
            info += b'\0'
        abstract = {}
        for origin in dict.fromkeys(site[1] for site in sites):
            abstract[origin] = len(info)
            info += b'\x04missing\0\x01'
        info += b'\0'
        for offset, origin in references:
            struct.pack_into('<I', info, offset, abstract[origin])
        struct.pack_into('<I', info, 0, len(info) - 4)
        debug_info = add('.debug_info', 1, bytes(info))
        debug_ranges = add('.debug_ranges', 1, bytes(ranges))
        entries.append(struct.pack('<IBBHQQ', 0, 3, 0, debug_ranges, 0, 0))
        info_relocations.append((0, 0, 0))  # The real 5.10 debug ELF contains R_AARCH64_NONE.
        add('.rela.debug_info', 4, b''.join(struct.pack('<QQq', *row) for row in info_relocations),
            align=8, link=symbols, info=debug_info, entsize=24)
        add('.rela.debug_ranges', 4, b''.join(struct.pack('<QQq', *row) for row in range_relocations),
            align=8, link=symbols, info=debug_ranges, entsize=24)
    sections[symbols]['info'] = len(entries)
    entries += [struct.pack('<IBBHQQ', 1, 0x12, 0, text, 0, 8),
                struct.pack('<IBBHQQ', 8, 0x12, 0, text, 8, 8)]
    if duplicate:
        entries.append(entries[-2])
    sections[symbols]['data'] = b''.join(entries)
    if build_note is not None:
        add('.note.gnu.build-id', 7, struct.pack('<III', 4, 4, 3) + b'GNU\0' + build_note, align=4)
    shstrings = add('.shstrtab', 3, b'')
    names = bytearray()
    for section in sections:
        section['nameOffset'] = len(names)
        names += section['name'].encode() + b'\0'
    sections[shstrings]['data'] = bytes(names)
    result = bytearray(64)
    for section in sections[1:]:
        result += bytes((-len(result)) % section['align'])
        section['offset'] = len(result)
        result += section['data']
    result += bytes((-len(result)) % 8)
    shoff = len(result)
    result += bytes(64)
    for section in sections[1:]:
        result += struct.pack('<IIQQQQIIQQ', section['nameOffset'], section['type'], section['flags'],
                              0, section['offset'], len(section['data']), section['link'], section['info'],
                              section['align'], section['entsize'])
    result[:64] = struct.pack('<16sHHIQQQIHHHHHH', b'\x7fELF\x02\x01\x01' + bytes(9),
                              1, 183, 1, 0, 0, shoff, 0, 64, 0, 0, 64, len(sections), shstrings)
    return bytes(result)


def replace_section_value(payload, name, offset, fmt, *values):
    section = ELFFile(BytesIO(payload)).get_section_by_name(name)
    result = bytearray(payload)
    struct.pack_into(fmt, result, section['sh_offset'] + offset, *values)
    return bytes(result)


class EntryStackTest(unittest.TestCase):
    def test_fixed_sub_and_pair_reservations(self):
        frame, _ = a64_entry_stack(code(0xd503233f, 0xa9ba7bfd, 0xd10cc3ff, 0x94000000))
        self.assertEqual(frame, 912)

    def test_parameter_check_before_real_compiled_prologue(self):
        # The rebuilt modern-authority grant returns EINVAL without a frame,
        # and reserves 16 bytes only on its valid-input path.
        frame, evidence = a64_entry_stack(code(
            0xb40000e0, 0xd503233f, 0xa9bf7bfd, 0x910003fd,
            0x94000000, 0xa8c17bfd, 0xd50323bf, 0xd65f03c0))
        self.assertEqual(frame, 16)
        self.assertIn('0008: a9bf7bfd', evidence)

    def test_taken_branch_reservation(self):
        frame, _ = a64_entry_stack(code(0xb4000040, 0xd65f03c0, 0xd10083ff, 0x94000000))
        self.assertEqual(frame, 32)

    def test_alternative_frames_use_maximum(self):
        frame, _ = a64_entry_stack(code(
            0xb4000060, 0xd10083ff, 0x94000000, 0xd10103ff, 0x94000000))
        self.assertEqual(frame, 64)

    def test_direct_branch_to_prologue(self):
        self.assertEqual(a64_entry_stack(code(0x14000002, 0xd65f03c0, 0xd10083ff, 0x94000000))[0], 32)

    def test_external_tail_relocation(self):
        self.assertEqual(a64_entry_stack(code(0x14000000), {0})[0], 0)

    def test_flags_do_not_change_sp(self):
        self.assertEqual(a64_entry_stack(code(0xf100001f, 0xd65f03c0))[0], 0)

    def test_single_register_writeback(self):
        self.assertEqual(a64_entry_stack(code(0xf81f0ffe, 0x94000000))[0], 16)

    def test_dynamic_sp_is_rejected(self):
        with self.assertRaisesRegex(ValueError, 'dynamic SP'):
            a64_entry_stack(code(0xcb2063ff, 0x94000000))

    def test_late_reservation_is_rejected(self):
        with self.assertRaisesRegex(ValueError, 'outside the inspected entry paths'):
            a64_entry_stack(code(0x94000000, 0xd10083ff, 0xd65f03c0))

    def test_growing_stack_loop_is_rejected(self):
        with self.assertRaisesRegex(ValueError, 'growing entry stack'):
            a64_entry_stack(code(0xd10083ff, 0x17ffffff))

    def test_conditional_branch_outside_function_is_rejected(self):
        with self.assertRaisesRegex(ValueError, 'leaves the function'):
            a64_entry_stack(code(0xb4000100, 0xd65f03c0))


class InlineStackTest(unittest.TestCase):
    def inspect_fixture(self, debug_payload, *, bridge_payload=None, use_debug=True,
                        trace=('caller', 'missing', 'leaf')):
        with tempfile.TemporaryDirectory() as directory:
            bridge, debug = Path(directory) / 'bridge.ko', Path(directory) / 'debug.ko'
            bridge.write_bytes(bridge_payload if bridge_payload is not None else elf_fixture(debug=False))
            debug.write_bytes(debug_payload)
            traces = trace if isinstance(trace, dict) else {'fixture': trace}
            with patch('test_kernel_stack_budget.UID_SYNC_TRACES', traces):
                report = inspect(bridge, debug if use_debug else None)
            if 'fixture' in report['routes']:
                report['frames'] = report['routes']['fixture']['frames']
            return report

    def test_relocated_inline_range_is_covered_by_the_compiled_frame(self):
        report = self.inspect_fixture(elf_fixture())
        self.assertTrue(report['passed'])
        self.assertEqual(report['nativeBytes'], 48)
        inline = report['frames'][1]
        self.assertEqual(inline['coveredBy'], 'caller')
        self.assertEqual(inline['inlineEvidence'][0]['ranges'], [(0, 4)])
        self.assertNotIn('frameBytes', inline)
        self.assertEqual(report['debugBridge']['matchingExecutableSections'][0]['section'], '.text')

    def test_multiple_sites_with_the_same_origin_and_physical_parent(self):
        report = self.inspect_fixture(elf_fixture((('caller', 0, 0, 4), ('caller', 0, 4, 8))))
        self.assertEqual(len(report['frames'][1]['inlineEvidence']), 2)
        self.assertEqual(report['nativeBytes'], 48)

    def test_no_debug_elf_does_not_make_a_missing_function_zero_bytes(self):
        with self.assertRaisesRegex(ValueError, 'Expected one compiled trace function: missing'):
            self.inspect_fixture(elf_fixture(), use_debug=False)

    def test_compiled_trace_still_runs_without_a_debug_elf(self):
        report = self.inspect_fixture(elf_fixture(), use_debug=False, trace=('caller', 'leaf'))
        self.assertEqual(report['nativeBytes'], 48)
        self.assertIsNone(report['debugBridge'])

    def test_different_debug_machine_code_is_rejected(self):
        with self.assertRaisesRegex(ValueError, 'executable sections differ'):
            self.inspect_fixture(elf_fixture(caller_word=0xd10083ff))

    def test_extra_debug_executable_section_is_rejected(self):
        payload = bytearray(elf_fixture())
        elf = ELFFile(BytesIO(payload))
        index = next(index for index, section in enumerate(elf.iter_sections()) if section.name == '.rodata')
        struct.pack_into('<Q', payload, elf['e_shoff'] + index * elf['e_shentsize'] + 8, 6)
        with self.assertRaisesRegex(ValueError, 'executable sections differ'):
            self.inspect_fixture(bytes(payload))

    def test_different_debug_function_extent_is_rejected(self):
        payload = elf_fixture()
        symbols = ELFFile(BytesIO(payload)).get_section_by_name('.symtab')
        index = next(index for index, symbol in enumerate(symbols.iter_symbols()) if symbol.name == 'caller')
        payload = replace_section_value(payload, '.symtab', index * 24 + 16, '<Q', 4)
        with self.assertRaisesRegex(ValueError, 'trace symbols/build ID differ'):
            self.inspect_fixture(payload)

    def test_different_debug_build_id_is_rejected(self):
        with self.assertRaisesRegex(ValueError, 'trace symbols/build ID differ'):
            self.inspect_fixture(elf_fixture(build_note=b'1234'))

    def test_duplicate_compiled_function_is_rejected(self):
        with self.assertRaisesRegex(ValueError, 'Expected one compiled trace function: caller'):
            self.inspect_fixture(elf_fixture(), bridge_payload=elf_fixture(debug=False, duplicate=True))

    def test_missing_inline_site_is_rejected(self):
        with self.assertRaisesRegex(ValueError, 'Expected one verified inline origin and compiled ancestor'):
            self.inspect_fixture(elf_fixture(()))

    def test_matching_machine_code_without_dwarf_does_not_prove_inlining(self):
        with self.assertRaisesRegex(ValueError, 'matching unstripped ELF DWARF'):
            self.inspect_fixture(elf_fixture(debug=False))

    def test_unrelated_parent_does_not_prove_trace_coverage(self):
        with self.assertRaisesRegex(ValueError, 'Expected one verified inline origin and compiled ancestor'):
            self.inspect_fixture(elf_fixture((('outside', 0, 0, 4),)))

    def test_parent_must_be_an_earlier_compiled_trace_frame(self):
        with self.assertRaisesRegex(ValueError, 'not an earlier compiled trace frame'):
            self.inspect_fixture(elf_fixture((('leaf', 0, 8, 12),)))

    def test_conflicting_physical_parents_are_rejected(self):
        with self.assertRaisesRegex(ValueError, 'Expected one verified inline origin and compiled ancestor'):
            self.inspect_fixture(elf_fixture((('caller', 0, 0, 4), ('leaf', 0, 8, 12))),
                                 trace=('caller', 'leaf', 'missing'))

    def test_conflicting_abstract_origins_are_rejected(self):
        with self.assertRaisesRegex(ValueError, 'Expected one verified inline origin and compiled ancestor'):
            self.inspect_fixture(elf_fixture((('caller', 0, 0, 4), ('caller', 1, 4, 8))))

    def test_inline_range_must_stay_in_its_compiled_parent(self):
        with self.assertRaisesRegex(ValueError, 'range leaves its compiled ancestor'):
            self.inspect_fixture(elf_fixture((('caller', 0, 0, 12),)))

    def test_dwarf_parent_must_match_the_actual_compiled_function_extent(self):
        payload = replace_section_value(elf_fixture(), '.debug_info', 28, '<I', 12)
        with self.assertRaisesRegex(ValueError, 'ancestor does not match its compiled function'):
            self.inspect_fixture(payload)

    def test_inline_range_must_be_instruction_aligned(self):
        with self.assertRaisesRegex(ValueError, 'Invalid inline DWARF code range'):
            self.inspect_fixture(elf_fixture((('caller', 0, 1, 4),)))

    def test_debug_range_must_relocate_to_the_same_executable_section(self):
        payload = replace_section_value(elf_fixture(), '.rela.debug_ranges', 8, '<Q', (2 << 32) | 257)
        with self.assertRaisesRegex(ValueError, 'matching executable section relocations'):
            self.inspect_fixture(payload)

    def test_unsupported_debug_relocation_is_rejected(self):
        payload = replace_section_value(elf_fixture(), '.rela.debug_info', 8, '<Q', (1 << 32) | 259)
        with self.assertRaisesRegex(ValueError, 'Unsupported DWARF relocation: 259'):
            self.inspect_fixture(payload)

    def test_debug_address_relocation_requires_the_full_aarch64_address_width(self):
        payload = replace_section_value(elf_fixture(), '.rela.debug_info', 8, '<Q', (1 << 32) | 258)
        with self.assertRaisesRegex(ValueError, 'matching executable section relocation'):
            self.inspect_fixture(payload)

    def test_out_of_bounds_debug_relocation_is_rejected(self):
        payload = elf_fixture()
        size = ELFFile(BytesIO(payload)).get_section_by_name('.debug_info')['sh_size']
        payload = replace_section_value(payload, '.rela.debug_info', 0, '<Q', size)
        with self.assertRaisesRegex(ValueError, 'Invalid DWARF relocation extent/value'):
            self.inspect_fixture(payload)

    def test_overlapping_debug_relocations_are_rejected(self):
        payload = replace_section_value(elf_fixture(), '.rela.debug_info', 24, '<Q', 24)
        with self.assertRaisesRegex(ValueError, 'Overlapping DWARF relocations'):
            self.inspect_fixture(payload)

    def test_relative_ranges_use_the_verified_compilation_unit_base(self):
        report = self.inspect_fixture(elf_fixture(sites=(('caller', 0, 4, 8),), cu_base=4))
        site = report['frames'][1]['inlineEvidence'][0]
        self.assertEqual(site['ranges'], [(4, 8)])

    def test_relative_ranges_reject_a_base_in_a_different_section(self):
        payload = elf_fixture(sites=(('caller', 0, 4, 8),), cu_base=4)
        payload = replace_section_value(payload, '.rela.debug_info', 8, '<Q', (2 << 32) | 257)
        with self.assertRaisesRegex(ValueError, 'base has no matching executable section relocation'):
            self.inspect_fixture(payload)

    def test_relative_ranges_require_a_relocated_base(self):
        payload = elf_fixture(sites=(('caller', 0, 4, 8),), cu_base=4)
        payload = replace_section_value(payload, '.rela.debug_info', 8, '<Q', 0)
        with self.assertRaisesRegex(ValueError, 'range has no matching executable section relocations'):
            self.inspect_fixture(payload)

    def test_dwarf5_indexed_address_and_range_lists_are_bound(self):
        report = self.inspect_fixture(elf_fixture(dwarf_version=5))
        self.assertTrue(report['passed'])
        self.assertEqual(report['frames'][1]['inlineEvidence'][0]['ranges'], [(0, 4)])

    def test_dwarf5_parent_address_requires_a_relocation_to_the_same_code(self):
        payload = replace_section_value(elf_fixture(dwarf_version=5), '.rela.debug_addr', 32, '<Q', (2 << 32) | 257)
        with self.assertRaisesRegex(ValueError, 'indexed address has no matching executable section relocation'):
            self.inspect_fixture(payload)

    def test_dwarf5_cu_address_requires_a_relocation_to_the_same_code(self):
        payload = replace_section_value(elf_fixture(dwarf_version=5), '.rela.debug_addr', 8, '<Q', (2 << 32) | 257)
        with self.assertRaisesRegex(ValueError, 'indexed address has no matching executable section relocation'):
            self.inspect_fixture(payload)

    def test_dwarf5_address_table_header_is_verified(self):
        payload = replace_section_value(elf_fixture(dwarf_version=5), '.debug_addr', 4, '<H', 4)
        with self.assertRaisesRegex(ValueError, 'Invalid DWARF5 address-table contribution'):
            self.inspect_fixture(payload)

    def test_dwarf5_range_table_header_is_verified(self):
        payload = replace_section_value(elf_fixture(dwarf_version=5), '.debug_rnglists', 4, '<H', 4)
        with self.assertRaisesRegex(ValueError, 'Invalid DWARF5 range-list contribution'):
            self.inspect_fixture(payload)

    def test_dwarf5_range_index_is_bounded_by_the_contribution(self):
        payload = replace_section_value(elf_fixture(dwarf_version=5), '.debug_rnglists', 12, '<I', 0xffff)
        with self.assertRaisesRegex(ValueError, 'range-list index leaves its contribution'):
            self.inspect_fixture(payload)

    def test_dwarf5_unknown_range_entries_remain_failures(self):
        payload = replace_section_value(elf_fixture(dwarf_version=5), '.debug_rnglists', 16, '<B', 7)
        with self.assertRaisesRegex(ValueError, 'Unsupported DWARF5 range entry'):
            self.inspect_fixture(payload)

    def test_dwarf5_range_still_has_to_fit_the_compiled_parent(self):
        with self.assertRaisesRegex(ValueError, 'range leaves its compiled ancestor'):
            self.inspect_fixture(elf_fixture(sites=(('caller', 0, 0, 12),), dwarf_version=5))

    def test_real_compiled_frames_still_exceed_the_4096_budget(self):
        report = self.inspect_fixture(elf_fixture(caller_word=0xd14007ff),
                                      bridge_payload=elf_fixture(debug=False, caller_word=0xd14007ff))
        self.assertEqual(report['nativeBytes'], 4128)
        self.assertEqual(report['budgetBytes'], 4096)
        self.assertFalse(report['passed'])

    def test_sequential_routes_use_the_maximum_instead_of_adding_frames(self):
        report = self.inspect_fixture(elf_fixture(), trace={
            'short': ('caller', 'missing'), 'long': ('caller', 'missing', 'leaf')})
        self.assertEqual(report['routes']['short']['nativeBytes'], 16)
        self.assertEqual(report['routes']['long']['nativeBytes'], 48)
        self.assertEqual(report['nativeBytes'], 48)
        self.assertEqual(report['limitingRoute'], 'long')


if __name__ == '__main__':
    unittest.main()
