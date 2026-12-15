"""Regression for the exact compiled 48->56 workqueue candidate graph."""
from pathlib import Path
import struct
import json
import copy
import hashlib
import lzma
import subprocess
from types import SimpleNamespace
from unittest.mock import patch
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'scripts'))
from claim_work_layout import CompiledWorkContract, overlay_bytes, install_overlay, publish_variant, VARIANT, named_index
from policy_btf_abi import Btf
import claim_work_layout as work


def fixture(oem=False, bad_offset=False, bad_tail=False, missing=False):
    strings, types = bytearray(b'\0'), bytearray()
    def name(value):
        at = len(strings)
        strings.extend(value.encode() + b'\0')
        return at
    def record(label, kind, value, extra=b'', count=0):
        types.extend(struct.pack('<III', name(label), (kind << 24) | count, value) + extra)
    def word(*values):
        return struct.pack('<' + 'I' * len(values), *values)
    def aggregate(label, size, fields):
        record(label, 4, size, b''.join(word(name(n), i, off * 8) for n, i, off in fields), len(fields))
    record('long unsigned int', 1, 8, word(64))                         # 1
    aggregate('atomic_long_t', 8, [('counter', 1, 0)])                 # 2
    aggregate('list_head', 16, [('next', 4, 0), ('prev', 4, 8)])        # 3
    record('', 2, 3)                                                  # 4
    record('', 13, 0, word(name('work'), 6), 1)                       # 5
    record('', 2, 7)                                                  # 6
    fields = [('data', 2, 0), ('entry', 3, 8), ('func', 8, 24),
              ('android_kabi_reserved1', 1, 32), ('android_kabi_reserved2', 1, 40)]
    if oem:
        fields.append(('wrong_tail' if bad_tail else 'android_oem_data1', 1, 48))
    aggregate('work_struct', 56 if oem else 48, fields)               # 7
    record('', 2, 5)                                                  # 8
    aggregate('timer_list', 56, [('timer_field', 1, 0)])               # 9
    delta = 8 if oem else 0
    aggregate('delayed_work', 136 + delta, [('work', 7, 0), ('timer', 9, 48 + delta),
        ('wq', 4, 104 + delta), ('cpu', 1, 112 + delta),
        ('android_kabi_reserved1', 1, 120 + delta), ('android_kabi_reserved2', 1, 128 + delta)]) # 10
    aggregate('user_namespace', 656 + delta, [('uid_map', 1, 0), ('work', 7, 368),
        ('tail', 1, 648 + delta + (8 if bad_offset else 0))])           # 11
    aggregate('missing_srcu' if missing else 'srcu_struct', 480 + delta,
        [('before', 1, 0), ('work', 10, 344), ('dep_map', 13, 480 + delta)]) # 12
    aggregate('lockdep_map', 0, [])                                   # 13
    record('init_user_ns', 14, 11, word(1))                           # 14
    record('tracepoint_srcu', 14, 12, word(1))                        # 15
    return Btf(struct.pack('<HBBIIIII', 0xeb9f, 1, 0, 24, 0, len(types), len(types), len(strings)) + types + strings)


class CompiledGraphTest(unittest.TestCase):
    def test_compiled_candidate_moves_full_work_closure(self):
        stock, compiler = fixture(), fixture(True)
        candidate = CompiledWorkContract(stock, compiler)
        for name, size in [('work_struct', 56), ('delayed_work', 144), ('user_namespace', 664), ('srcu_struct', 488)]:
            self.assertEqual(candidate.named_structure_members(name), compiler.named_structure_members(name))
            self.assertEqual(candidate.named_structure_members(name)['bytes'], size)
        self.assertEqual(candidate.variable('init_user_ns'), compiler.variable('init_user_ns'))
        self.assertEqual(candidate.variable('tracepoint_srcu'), compiler.variable('tracepoint_srcu'))
        self.assertEqual(stock.named_structure_members('work_struct')['bytes'], 48)
        self.assertEqual(candidate.signature(6), stock.signature(6))

    def test_wrong_vendor_tail_is_not_an_equivalent_candidate(self):
        with self.assertRaisesRegex(ValueError, 'OEM tail'):
            CompiledWorkContract(fixture(), fixture(True, bad_tail=True))

    def test_unrelated_field_movement_is_rejected(self):
        with self.assertRaisesRegex(ValueError, 'unproved member offset'):
            CompiledWorkContract(fixture(), fixture(True, bad_offset=True))

    def test_missing_compiled_srcu_does_not_inherit_stock_size(self):
        with self.assertRaisesRegex(ValueError, 'srcu_struct'):
            CompiledWorkContract(fixture(), fixture(True, missing=True))

    def test_stock_compilation_is_not_relabelled_as_oem(self):
        with self.assertRaisesRegex(ValueError, '48 to 56'):
            CompiledWorkContract(fixture(), fixture())

    def test_partial_size_only_change_is_rejected(self):
        raw = bytearray(fixture(True).data)
        btf = Btf(raw)
        work = next(row for row in btf.types if row and row[1] == 4 and btf.name(row[0]) == 'work_struct')
        struct.pack_into('<I', raw, work[5] - 4, 64)
        with self.assertRaisesRegex(ValueError, '48 to 56'):
            CompiledWorkContract(fixture(), Btf(raw))


class HeaderOverlayTest(unittest.TestCase):
    header = b'''#include <linux/android_kabi.h>\nstruct work_struct {\n atomic_long_t data;\n struct list_head entry;\n work_func_t func;\n ANDROID_KABI_RESERVE(1);\n ANDROID_KABI_RESERVE(2);\n};\nstruct delayed_work { struct work_struct work; struct timer_list timer; };\n'''

    def test_overlay_changes_only_one_explicit_tail(self):
        after = overlay_bytes(self.header)
        self.assertEqual(after.replace(b'\tu64 android_oem_data1;\n', b''), self.header)
        self.assertEqual(after.count(b'android_oem_data1'), 1)

    def test_overlay_cli_runs_without_site_packages(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            header, target = root / 'workqueue.h', root / 'candidate'
            header.write_bytes(self.header)
            result = subprocess.run([sys.executable, '-S', str(ROOT / 'scripts/claim_work_layout.py'),
                'overlay', '--header', str(header), '--target', str(target)],
                capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertEqual(header.read_bytes(), overlay_bytes(self.header))
            receipt = json.loads((target / 'work-layout-variant.json').read_text())
            self.assertEqual(receipt['after']['sha256'], hashlib.sha256(header.read_bytes()).hexdigest())
            self.assertEqual((target / 'layout-variant/workqueue.before.h').read_bytes(), self.header)

    def test_existing_oem_header_and_different_kabi_prefix_fail(self):
        for data in (overlay_bytes(self.header), self.header.replace(b'ANDROID_KABI_RESERVE(2)', b'other_field')):
            with self.assertRaises(ValueError):
                overlay_bytes(data)

    def test_same_compile_phase_receipt_rechecks_original_bytes(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            header = root / 'workqueue.h'
            header.write_bytes(self.header)
            first = install_overlay(header, root / 'out')
            header.write_bytes(self.header)
            self.assertEqual(install_overlay(header, root / 'out'), first)
            header.write_bytes(self.header + b'/* changed input */')
            with self.assertRaisesRegex(ValueError, 'changed between'):
                install_overlay(header, root / 'out')


class PublicationPackagingTest(unittest.TestCase):
    """Packaging-only fixture; native/object verification is invoked, not simulated as device acceptance."""
    def prepare(self, root):
        out, assets = root / 'out', root / 'assets'
        target = out / 'android14-6.1'
        target.mkdir(parents=True); assets.mkdir()
        data = fixture(True)
        layouts = {name: data.named_structure_members(name)['signature'] for name in
            ('work_struct', 'delayed_work', 'user_namespace', 'srcu_struct')}
        proof = dict(targetLayouts=layouts, targetMembers={name: {field: fact for field, fact in
            data.named_structure_members(name)['members'].items() if fact['bytes'] > 0} for name in layouts})
        signatures = {name: data.variable(name) for name in ('init_user_ns', 'tracepoint_srcu')}
        declarations = {name: dict(fixture=name) for name in signatures}
        abi = dict(source=dict(kernelFamily='android14-6.1'), layoutVariant=proof,
                   dataAbi=signatures, declarationAbi=declarations)
        native, bootstrap = b'native-fixture', b'bootstrap-fixture'
        sha = lambda raw: hashlib.sha256(raw).hexdigest()
        payload = dict(bytes=len(native), sha256=sha(native), referenceAbi=abi,
                       support=dict(bootstrap=dict(path='android14-6.1/bootstrap.bin', bytes=len(bootstrap), sha256=sha(bootstrap))))
        inputs = {'source.c': 'frozen-fixture'}
        (out / 'results.json').write_text(json.dumps(dict(results=[dict(kernel='android14-6.1', payload=payload)])))
        (target / 'reference-symbol-extents.json').write_text('{}')
        (target / 'reference.btf').write_bytes(fixture().data)
        support = dict(bootstrap=dict(bytes=len(bootstrap), sha256=sha(bootstrap)))
        families = {name: dict(sha256='standard-' + name) for name in
                    ('android12-5.10', 'android13-5.15', 'android14-6.1', 'android15-6.6', 'android16-6.12', 'android17-6.18')}
        manifest = dict(schemaVersion=2, inputs=inputs, support=support, payloads=families,
                        moduleRoutes={'unchanged': 'fixture-route'})
        (assets / 'manifest.json').write_text(json.dumps(manifest))
        def identity(path):
            raw = Path(path).read_bytes()
            return dict(path=str(path), bytes=len(raw), sha256=sha(raw))
        builder = SimpleNamespace(WORK_LAYOUT_VARIANT=VARIANT, MODULE_ROUTE_BINDING=None,
            object_provenance=None, object_btf=None, identity=identity)
        def checked_publication(globals_, checked_out, checked_assets, checked_inputs):
            self.assertEqual(globals_['KERNELS'], ['android14-6.1'])
            self.assertEqual(checked_out, out); self.assertEqual(checked_inputs, inputs)
            (checked_assets / 'android14-6.1').mkdir(parents=True)
            (checked_assets / 'android14-6.1/claim.so').write_bytes(native)
            (checked_assets / 'android14-6.1/bootstrap.bin').write_bytes(bootstrap)
            (checked_assets / 'manifest.json').write_text(json.dumps(dict(inputs=inputs, support=support)))
            (target / 'runtime-payload-metadata.full.json').write_text(json.dumps(payload))
            return 0
        selected = SimpleNamespace(variable=lambda name: signatures[name], evidence=declarations)
        return out, assets, inputs, builder, manifest, selected, proof, checked_publication

    def test_nested_candidate_keeps_six_families_routes_and_native_identity(self):
        with tempfile.TemporaryDirectory() as directory:
            out, assets, inputs, builder, original, selected, proof, checker = self.prepare(Path(directory))
            with patch('claim_work_layout.reference_abi', return_value=(selected, proof)), \
                    patch('policy_payload_publish.publish_existing', side_effect=checker) as validator:
                self.assertEqual(publish_variant(builder, out, assets, inputs), 0)
                validator.assert_called_once()
            published = json.loads((assets / 'manifest.json').read_text())
            self.assertEqual(published['moduleRoutes'], original['moduleRoutes'])
            self.assertEqual(set(published['payloads']), set(original['payloads']))
            for family in original['payloads']:
                self.assertEqual(published['payloads'][family]['sha256'], original['payloads'][family]['sha256'])
            row = published['payloads']['android14-6.1']['layoutVariants'][0]
            descriptor = row['payload']
            encoded = b''.join((assets / chunk['path']).read_bytes() for chunk in descriptor['chunks'])
            decoded = lzma.decompress(encoded)
            payload = json.loads(decoded)
            self.assertEqual(hashlib.sha256(encoded).hexdigest(), descriptor['xzSha256'])
            self.assertEqual(hashlib.sha256(decoded).hexdigest(), descriptor['decodedSha256'])
            self.assertEqual(payload['support']['bootstrap']['path'], row['assetFamily'] + '/bootstrap.bin')
            self.assertEqual(hashlib.sha256((assets / row['assetFamily'] / 'claim.so').read_bytes()).hexdigest(), descriptor['sha256'])
            with self.assertRaisesRegex(ValueError, 'already contains'):
                publish_variant(builder, out, assets, inputs)

    def test_different_frozen_generation_stops_before_publication(self):
        with tempfile.TemporaryDirectory() as directory:
            out, assets, inputs, builder, original, selected, proof, checker = self.prepare(Path(directory))
            before = (assets / 'manifest.json').read_bytes()
            with patch('policy_payload_publish.publish_existing') as validator:
                with self.assertRaisesRegex(ValueError, 'same frozen'):
                    publish_variant(builder, out, assets, dict(inputs, other='drift'))
                validator.assert_not_called()
            self.assertEqual((assets / 'manifest.json').read_bytes(), before)


def aligned_fixture(oem=False, padded=False, old_lock=64, new_lock=128, renamed=False, scalar_changed=False, extent=None, bitfield=False):
    btf = fixture(oem)
    types = bytearray(btf.data[24:24 + struct.unpack_from('<I', btf.data, 16)[0]])
    strings = bytearray(btf.strings)
    def name(text):
        index = len(strings); strings.extend(text.encode() + b'\0'); return index
    def words(*values): return struct.pack('<' + 'I' * len(values), *values)
    types.extend(words(name('unsigned int'), 1 << 24, 4) + words(16777248 if oem and scalar_changed else 32))
    if padded:
        fields = [('work', 7, 0), ('tail', 1, 64)]
        size = 128
    else:
        lock = new_lock if oem else old_lock
        fields = [('work', 7, 0), ('changed' if oem and renamed else 'count', 1, 56 if oem else 48),
                  ('depth', 16, 64 if oem else 56), ('lock', 16, lock), ('tail', 1, lock + 8)]
        size = 192 if oem else 128
    if extent is not None: size = extent
    types.extend(words(name('aligned_container'), (int(bitfield) << 31) | 4 << 24 | len(fields), size))
    types.extend(b''.join(words(name(n), kind, (3 << 24 | offset * 8 + 1) if bitfield and n == 'depth' else offset * 8)
                         for n, kind, offset in fields))
    data = struct.pack('<HBBIIIII', 0xeb9f, 1, 0, 24, 0, len(types), len(types), len(strings)) + types + strings
    return Btf(data)

def alignment_facts(compiled, padded=False, width=64):
    return {named_index(compiled, 'aligned_container'):
            dict(alignment=64, members=[1, width] if padded else [1, 1, 1, width, 1])}

class AlignmentGraphTest(unittest.TestCase):
    def test_unchanged_bitfield_geometry_does_not_require_byte_alignment(self):
        a, b = aligned_fixture(bitfield=True), aligned_fixture(True, bitfield=True)
        c = CompiledWorkContract(a, b, alignment_facts(b))
        self.assertEqual(c.signature(named_index(a, 'aligned_container')), b.signature(named_index(b, 'aligned_container')))

    def test_same_declared_cacheline_proves_old_new_offsets_and_extent(self):
        a, b = aligned_fixture(), aligned_fixture(True)
        c = CompiledWorkContract(a, b, alignment_facts(b))
        self.assertEqual(c.named_structure_members('aligned_container'), b.named_structure_members('aligned_container'))

    def test_padding_can_absorb_work_growth_and_preserves_compiled_signature(self):
        a, b = aligned_fixture(padded=True), aligned_fixture(True, padded=True)
        c = CompiledWorkContract(a, b, alignment_facts(b, padded=True))
        self.assertEqual(c.named_structure_members('aligned_container'), b.named_structure_members('aligned_container'))
        self.assertEqual(c.named_structure_members('aligned_container')['bytes'], 128)
        self.assertNotEqual(c.named_structure_members('aligned_container')['signature'], a.named_structure_members('aligned_container')['signature'])

    def test_missing_declared_alignment_rejects_nonlinear_movement(self):
        c = CompiledWorkContract(aligned_fixture(), aligned_fixture(True))
        with self.assertRaisesRegex(ValueError, 'unproved member offset'):
            c.named_structure_members('aligned_container')

    def test_different_alignment_does_not_explain_the_same_offsets(self):
        b = aligned_fixture(True)
        c = CompiledWorkContract(aligned_fixture(), b, alignment_facts(b, width=32))
        with self.assertRaisesRegex(ValueError, 'unproved member offset'):
            c.named_structure_members('aligned_container')

    def test_baseline_misalignment_is_rejected(self):
        b = aligned_fixture(True)
        c = CompiledWorkContract(aligned_fixture(old_lock=72), b, alignment_facts(b))
        with self.assertRaisesRegex(ValueError, 'contradicts declared alignment'):
            c.named_structure_members('aligned_container')

    def test_baseline_nonminimal_padding_is_rejected(self):
        b = aligned_fixture(True)
        c = CompiledWorkContract(aligned_fixture(old_lock=128, extent=192), b, alignment_facts(b))
        with self.assertRaisesRegex(ValueError, 'unproved member offset'):
            c.named_structure_members('aligned_container')

    def test_new_offset_must_follow_the_same_rounding(self):
        b = aligned_fixture(True, new_lock=192, extent=256)
        c = CompiledWorkContract(aligned_fixture(), b, alignment_facts(b))
        with self.assertRaisesRegex(ValueError, 'unproved member offset'):
            c.named_structure_members('aligned_container')

    def test_same_width_rename_remains_a_real_failure(self):
        b = aligned_fixture(True, renamed=True)
        c = CompiledWorkContract(aligned_fixture(), b, alignment_facts(b))
        with self.assertRaisesRegex(ValueError, 'member name/bitfield changed'):
            c.named_structure_members('aligned_container')

    def test_unrelated_scalar_encoding_change_remains_a_real_failure(self):
        b = aligned_fixture(True, scalar_changed=True)
        c = CompiledWorkContract(aligned_fixture(), b, alignment_facts(b))
        with self.assertRaisesRegex(ValueError, 'unrelated scalar'):
            c.named_structure_members('aligned_container')

    def test_root_extent_must_follow_actual_declared_alignment(self):
        b = aligned_fixture(True, extent=256)
        c = CompiledWorkContract(aligned_fixture(), b, alignment_facts(b))
        with self.assertRaisesRegex(ValueError, 'unproved aggregate extent'):
            c.named_structure_members('aligned_container')



class PublicationProofStabilityTest(unittest.TestCase):
    def test_reference_proof_stays_identical_after_lazy_aligned_type_queries(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory)
            before = HeaderOverlayTest.header
            after = overlay_bytes(before)
            (target / 'layout-variant').mkdir()
            (target / 'layout-variant/workqueue.before.h').write_bytes(before)
            (target / 'layout-variant/workqueue.after.h').write_bytes(after)
            generator = Path(work.__file__)
            overlay = dict(schema=work.SCHEMA, id=VARIANT,
                before=dict(bytes=len(before), sha256=work.digest(before)),
                after=dict(bytes=len(after), sha256=work.digest(after)),
                generator=dict(bytes=generator.stat().st_size, sha256=work.digest(generator.read_bytes())))
            (target / 'work-layout-variant.json').write_text(json.dumps(overlay))
            (target / 'reference-symbol-extents.json').write_text('{}')
            original, compiled = aligned_fixture(), aligned_fixture(True)
            provenance = lambda *_: dict(dependencies=[dict(path='include/linux/workqueue.h', sha256=work.digest(after))])
            identity = lambda path: dict(path=str(path), bytes=1, sha256='identity-fixture')
            arguments = (original, target, dict(kernelFamily='android14-6.1'), {}, provenance,
                lambda _: compiled, identity, VARIANT, 'claim-fixture')
            with patch('claim_work_layout.explicit_dwarf_alignments', return_value=alignment_facts(compiled)):
                selected, proof = work.reference_abi(*arguments)
                frozen = json.dumps(proof, sort_keys=True)
                expected = compiled.named_structure_members('aligned_container')
                self.assertEqual(selected.base.named_structure_members('aligned_container'), expected)
                self.assertEqual(json.dumps(proof, sort_keys=True), frozen)
                self.assertNotIn('explicitAlignment', proof)
                self.assertEqual(work.reference_abi(*arguments)[1], proof)

    def test_changed_consumer_provenance_is_rejected_before_publication(self):
        for identity in ('objectIdentity', 'commandIdentity', 'dependencyReceiptIdentity', 'sourceIdentity'):
            with self.subTest(identity=identity), tempfile.TemporaryDirectory() as directory:
                setup = PublicationPackagingTest()
                out, assets, inputs, builder, _, selected, proof, _ = setup.prepare(Path(directory))
                proof['consumerObjects'] = {'manager_management': {identity: {'sha256': 'frozen'}}}
                report = json.loads((out / 'results.json').read_text())
                report['results'][0]['payload']['referenceAbi']['layoutVariant'] = copy.deepcopy(proof)
                (out / 'results.json').write_text(json.dumps(report))
                changed = copy.deepcopy(proof)
                changed['consumerObjects']['manager_management'][identity]['sha256'] = 'changed'
                original = (assets / 'manifest.json').read_bytes()
                with patch('claim_work_layout.reference_abi', return_value=(selected, changed)), \
                        patch('policy_payload_publish.publish_existing') as validator:
                    with self.assertRaisesRegex(ValueError, 'receipt changed'):
                        publish_variant(builder, out, assets, inputs)
                    validator.assert_not_called()
                self.assertEqual((assets / 'manifest.json').read_bytes(), original)

    def test_changed_layout_proof_is_rejected_before_publication(self):
        for field in ('targetLayouts', 'targetMembers'):
            with self.subTest(field=field), tempfile.TemporaryDirectory() as directory:
                setup = PublicationPackagingTest()
                out, assets, inputs, builder, _, selected, proof, _ = setup.prepare(Path(directory))
                changed = copy.deepcopy(proof)
                changed[field]['work_struct'] = 'changed'
                original = (assets / 'manifest.json').read_bytes()
                with patch('claim_work_layout.reference_abi', return_value=(selected, changed)), \
                        patch('policy_payload_publish.publish_existing') as validator:
                    with self.assertRaisesRegex(ValueError, 'receipt changed'):
                        publish_variant(builder, out, assets, inputs)
                    validator.assert_not_called()
                self.assertEqual((assets / 'manifest.json').read_bytes(), original)

if __name__ == '__main__':
    unittest.main()

