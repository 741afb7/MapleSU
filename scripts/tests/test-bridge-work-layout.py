"""Cross-language selector graph checks; no module loading or kernel execution."""
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'scripts'))
from bridge_work_layout import SELECTOR_TYPES, type_graphs, variant_section
from policy_btf_abi import Btf


def fixture(tail='android_oem_data1', nested='expires', encoding=64,
            work_bytes=56, duplicate=None):
    strings = bytearray(b'\0')

    def name(text):
        offset = len(strings)
        strings.extend(text.encode() + b'\0')
        return offset

    def header(label, kind, size, count=0):
        return struct.pack('<III', name(label), kind << 24 | count, size)

    def aggregate(label, size, members):
        return header(label, 4, size, len(members)) + b''.join(
            struct.pack('<III', name(field), target, offset) for field, target, offset in members)

    work = [('data', 1, 0), ('func', 5, 192), (tail, 1, 384)]
    if work_bytes == 48:
        work = work[:-1]
    rows = [header('long unsigned int', 1, 8) + struct.pack('<I', encoding),
        header('', 2, 3),
        aggregate('work_struct', work_bytes, work),
        header('', 13, 0, 1) + struct.pack('<II', name('work'), 2),
        header('', 2, 4),
        aggregate('delayed_work', 144, [('work', 3, 0), ('timer', 7, 448)]),
        aggregate('timer_list', 56, [(nested, 1, 0), ('function', 5, 64)]),
        aggregate('user_namespace', 664, [('release', 6, 0)]),
        aggregate('srcu_struct', 488, [('work', 6, 0)])]
    if duplicate is not None:
        rows.append(aggregate('work_struct', duplicate, work))
    types = b''.join(rows)
    return struct.pack('<HBBIIIII', 0xeb9f, 1, 0, 24, 0, len(types), len(types), len(strings)) + types + strings


def elf(payload=None, duplicate=False, flags=0):
    labels = b'\0.shstrtab\0.msu.bridge.work56\0'
    data = bytearray(64) + labels
    rows = [(0,) * 10, (1, 3, 0, 0, 64, len(labels), 0, 0, 1, 0)]
    if payload is not None:
        rows.append((11, 1, flags, 0, len(data), len(payload), 0, 0, 1, 0))
        if duplicate:
            rows.append(rows[-1])
        data.extend(payload)
    data.extend(bytes(-len(data) % 8))
    at = len(data)
    for row in rows:
        data.extend(struct.pack('<IIQQQQIIQQ', *row))
    data[:64] = struct.pack('<16sHHIQQQIHHHHHH', b'\x7fELF\x02\x01\x01' + bytes(9),
        1, 183, 1, 0, 0, at, 0, 64, 0, 0, 64, len(rows), 1)
    return bytes(data)


class NamedGraphChecks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory(prefix='bridge-work-graphs-')
        cls.addClassCleanup(cls.temp.cleanup)
        cls.output = Path(cls.temp.name)
        source = cls.output / 'probe.cpp'
        source.write_text(r'''
#include "work_graph.h"
#include <fstream>
#include <iostream>
#include <iterator>
int main(int argc, char **argv) {
    if (argc != 2) return 64;
    try {
        std::ifstream input(argv[1], std::ios::binary);
        if (!input) return 65;
        std::vector<uint8_t> bytes{std::istreambuf_iterator<char>(input), {}};
        for (const auto& item : maplesu::early_init::work_type_graphs(bytes,
                {"work_struct", "delayed_work", "user_namespace", "srcu_struct"}))
            std::cout << item.name << '\t' << item.signature << '\n';
        return 0;
    } catch (const std::exception& error) {
        std::cerr << error.what() << '\n'; return 1;
    }
}
''')
        cc = os.environ.get('CXX', 'C:/msys64/ucrt64/bin/g++.exe' if os.name == 'nt' else 'g++')
        cls.binary = cls.output / 'probe.exe'
        cls.env = dict(os.environ, PATH=str(Path(cc).parent) + os.pathsep + os.environ.get('PATH', ''))
        subprocess.run([cc, '-std=c++17', '-O2', '-Wall', '-Wextra', '-Werror',
                        '-I' + str(ROOT / 'runtime/ultra/policy'),
                        '-I' + str(ROOT / 'runtime/ultra/boot/ultra-init'),
                        str(ROOT / 'runtime/ultra/policy/kernel_layout.cpp'), str(source),
                        str(ROOT / 'runtime/ultra/boot/ultra-init/work_graph.cpp'),
                        '-o', str(cls.binary)], check=True, env=cls.env, timeout=40)
        selector = cls.output / 'select.cpp'
        selector.write_text(r'''
#include "work_layout.h"
#include <fstream>
#include <iostream>
#include <iterator>
#include <vector>
static std::vector<unsigned char> read(const char *path) {
    std::ifstream input(path, std::ios::binary);
    return {std::istreambuf_iterator<char>(input), {}};
}
int main(int argc, char **argv) {
    if (argc != 4) return 64;
    auto module = read(argv[1]); auto btf = read(argv[2]);
    size_t bytes = module.size();
    int status = msu_bridge_variant_select(module.data(), &bytes,
        btf.empty() ? nullptr : btf.data(), btf.size());
    std::ofstream output(argv[3], std::ios::binary);
    output.write(reinterpret_cast<const char *>(module.data()), bytes);
    std::cout << status << '\n'; return output ? 0 : 65;
}
''')
        cls.selector = cls.output / 'select.exe'
        subprocess.run([cc, '-std=c++17', '-O2', '-Wall', '-Wextra', '-Werror',
                        '-I' + str(ROOT / 'runtime/ultra/boot/ultra-init'),
                        str(ROOT / 'runtime/ultra/policy/kernel_layout.cpp'),
                        str(ROOT / 'runtime/ultra/boot/ultra-init/work_graph.cpp'),
                        str(ROOT / 'runtime/ultra/boot/ultra-init/work_layout.cpp'), str(selector),
                        '-o', str(cls.selector)], check=True, env=cls.env, timeout=40)

    def run_graphs(self, raw, accepted=True):
        path = self.output / 'input.btf'
        path.write_bytes(raw)
        result = subprocess.run([str(self.binary), str(path)], env=self.env,
                                capture_output=True, text=True, timeout=5)
        if not accepted:
            self.assertNotEqual(result.returncode, 0)
            return result.stderr
        self.assertEqual(result.returncode, 0, result.stderr)
        graphs = dict(line.split('\t', 1) for line in result.stdout.splitlines())
        self.assertEqual(graphs, type_graphs(raw))
        self.assertEqual(tuple(graphs), SELECTOR_TYPES)
        return graphs

    def test_full_graphs_agree_and_named_pointer_cycles_stop(self):
        graphs = self.run_graphs(fixture())
        self.assertIn('*fv(*swork_struct;)', graphs['work_struct'])

    def test_same_width_top_and_nested_member_renames_remain_distinct(self):
        baseline = fixture()
        original = self.run_graphs(baseline)
        for changed in (fixture(tail='android_oem_data2'), fixture(nested='elapsed')):
            self.assertEqual(Btf(changed).signature(3), Btf(baseline).signature(3))
            self.assertNotEqual(original, self.run_graphs(changed))

    def test_scalar_encoding_and_aggregate_extent_are_bound(self):
        original = self.run_graphs(fixture())
        for changed in (fixture(encoding=0x1000040), fixture(work_bytes=48)):
            self.assertNotEqual(original, self.run_graphs(changed))

    def test_duplicate_definitions_must_agree(self):
        self.assertEqual(self.run_graphs(fixture()), self.run_graphs(fixture(duplicate=56)))
        with self.assertRaisesRegex(ValueError, 'ambiguous'):
            type_graphs(fixture(duplicate=48))
        self.assertIn('AMBIGUOUS:work_struct', self.run_graphs(fixture(duplicate=48), False))

    def test_malformed_btf_is_rejected(self):
        raw = fixture()
        for bad in (raw[:20], b'broken' + raw[6:], raw[:-10]):
            self.run_graphs(bad, False)

    def selection(self, image, btf):
        path, target, output = [self.output / name for name in ('module.ko', 'target.btf', 'selected.ko')]
        path.write_bytes(image); target.write_bytes(btf)
        result = subprocess.run([str(self.selector), str(path), str(target), str(output)],
            check=True, capture_output=True, text=True, env=self.env, timeout=5)
        return int(result.stdout), output.read_bytes()

    def test_real_selector_copies_only_a_matching_oem_module(self):
        inner = elf()
        outer = elf(variant_section(inner, type_graphs(fixture())))
        self.assertEqual(self.selection(outer, fixture()), (1, inner))
        self.assertEqual(self.selection(outer, fixture(work_bytes=48)), (0, outer))
        self.assertEqual(self.selection(inner, fixture()), (0, inner))
        self.assertEqual(self.selection(outer, b''), (0, outer))

    def test_real_selector_rejects_named_graph_changes_without_mutation(self):
        outer = elf(variant_section(elf(), type_graphs(fixture())))
        for target in (fixture(tail='android_oem_data2'), fixture(nested='elapsed'),
                       fixture(encoding=0x1000040), fixture(work_bytes=64), fixture()[:-10]):
            status, after = self.selection(outer, target)
            self.assertLess(status, 0)
            self.assertEqual(after, outer)

    def test_real_selector_rejects_corrupt_or_allocated_sections(self):
        blob = variant_section(elf(), type_graphs(fixture()))
        broken = bytearray(blob); broken[24] = 1
        for outer in (elf(blob, duplicate=True), elf(blob, flags=2), elf(blob[:30]),
                      elf(b'broken!!' + blob[8:]), elf(bytes(broken)), elf(blob + b'extra')):
            status, after = self.selection(outer, fixture())
            self.assertLess(status, 0)
            self.assertEqual(after, outer)


if __name__ == '__main__':
    unittest.main()
