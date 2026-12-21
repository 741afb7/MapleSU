"""Synthetic compiler receipts exercise real OEM proof, ELF and catalog validation.

These fixtures execute no compiler, module loader or device operations.
"""
import copy
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).parent))
from test_package_components import Inputs, load, module_bytes, package, catalog

ROOT = Path(__file__).resolve().parents[5]
graph = load('native_work_graph_fixture', ROOT / 'scripts/tests/test-claim-work-layout-graph.py')
native = package.native_work_layout_api()
RELEASE = '6.1.160-android14-fixture'


class ProofFixture:
    def __init__(self, root):
        self.inputs = Inputs(root)
        self.folder = root / 'work56'
        self.folder.mkdir()
        header = self.folder / 'workqueue.h'
        header.write_bytes(graph.HeaderOverlayTest.header)
        graph.install_overlay(header, self.folder)
        self.inner = self.folder / 'module.ko'
        self.inner.write_bytes(module_bytes(release=RELEASE))
        baseline = self.folder / 'reference.btf'
        baseline.write_bytes(graph.fixture().data)
        original_source = Path(native.__file__).with_name('native_work_layout_facts.c')
        staged_source = self.folder / original_source.name
        staged_source.write_bytes(original_source.read_bytes())
        objects = {}
        for index, name in enumerate(('native_work_layout_facts',) + native.CONSUMERS):
            obj = self.folder / (str(index) + '.o')
            obj.write_bytes(module_bytes(release=RELEASE, extra=(('.BTF', graph.fixture(True).data, 1, 0),)))
            command = obj.with_suffix('.cmd')
            command.write_text('deps_fixture := ' + header.resolve().as_posix() + '\n')
            objects[name] = dict(original=native.identity(obj), analysis=native.identity(obj),
                                 command=native.identity(command))
        selection = self.folder / 'SOURCE-SELECTION.json'
        selection.write_bytes(self.inputs.selection.read_bytes())
        strict = self.folder / 'BUILD.json'
        receipt = dict(exitCode=0, inputsUnchanged=True,
            command=['make', '-C', '/opt/ddk/kdir/android14-6.1', 'modules'],
            sources=[native.identity(p) for p in (header, selection, staged_source)],
            artifacts=[native.identity(self.inner)])
        strict.write_bytes(catalog.encoded(receipt))
        facts_build = self.folder / 'FACTS-BUILD.json'
        facts_build.write_bytes(catalog.encoded(dict(receipt, nativeComponentsOnly=True,
            artifacts=[objects['native_work_layout_facts']['original']])))
        graphs = native.type_graphs(graph.fixture(True).data)
        contract = graph.CompiledWorkContract(graph.fixture(), graph.fixture(True))
        section = self.folder / 'section.bin'
        section.write_bytes(native.variant_section(self.inner.read_bytes(), graphs))
        self.proof = dict(schema='maplesu-native-work-layout/1', id=graph.VARIANT,
            kernelFamily='android14-6.1', status='COMPILED',
            commands=[dict(command=['synthetic-fixture-no-compiler-executed'], exitCode=0)],
            overlay=native.identity(self.folder / 'work-layout-variant.json'),
            beforeHeader=native.identity(self.folder / 'layout-variant/workqueue.before.h'),
            afterHeader=native.identity(self.folder / 'layout-variant/workqueue.after.h'),
            baselineBtf=native.identity(baseline), factsSource=native.identity(original_source),
            stagedFactsSource=native.identity(staged_source), sourceSelection=native.identity(selection),
            strictBuild=native.identity(strict), factsBuild=native.identity(facts_build),
            module=native.identity(self.inner), compilerObjects=objects, namedGraphs=graphs,
            section=native.identity(section),
            targetLayouts={name: contract.named_structure_members(name) for name in graphs})
        self.path = self.folder / 'PROOF.json'
        self.path.write_bytes(catalog.encoded(self.proof))
        self.inputs.bridge.write_bytes(module_bytes(release=RELEASE,
            extra=(('.msu.bridge.work56', section.read_bytes(), 1, 0),)))
        (self.inputs.build / 'include/generated/utsrelease.h').write_bytes(
            ('#define UTS_RELEASE "' + RELEASE + '"\n').encode())
        self.inputs.rebind()


class NativeWorkChecks(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='native-work-proof-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.fixture = ProofFixture(self.root)

    def publish(self):
        return self.fixture.inputs.publish(kmi='android14-6.1', work_proof=self.fixture.path)

    def replace_inner(self, raw):
        fixture = self.fixture
        fixture.inner.write_bytes(raw)
        fixture.proof['module'] = native.identity(fixture.inner)
        build = Path(fixture.proof['strictBuild']['path'])
        receipt = catalog.read_json(build)
        receipt['artifacts'] = [native.identity(fixture.inner)]
        build.write_bytes(catalog.encoded(receipt))
        fixture.proof['strictBuild'] = native.identity(build)
        section = Path(fixture.proof['section']['path'])
        section.write_bytes(native.variant_section(raw, fixture.proof['namedGraphs']))
        fixture.proof['section'] = native.identity(section)
        fixture.path.write_bytes(catalog.encoded(fixture.proof))
        fixture.inputs.bridge.write_bytes(module_bytes(release=RELEASE,
            extra=(('.msu.bridge.work56', section.read_bytes(), 1, 0),)))
        fixture.inputs.rebind()

    def test_full_proof_and_embedded_bytes_publish_and_catalog(self):
        self.assertEqual(native.verify(copy.deepcopy(self.fixture.proof)), self.fixture.proof)
        self.assertEqual(native.verify_embedded(self.fixture.inputs.bridge.read_bytes(), self.fixture.proof),
                         self.fixture.inner.read_bytes())
        bundle = self.publish()
        sources = catalog.read_json(bundle / 'BUNDLE-SOURCES.json')
        self.assertEqual(sources['workLayoutVariant'], self.fixture.proof)
        checked = catalog.inspect_component(self.fixture.inputs.row(bundle), self.root)
        self.assertFalse(checked['proof']['deviceQualified'])
        self.assertGreaterEqual(len(checked['dependencies']), 40)

    def test_embedded_variant_requires_its_original_proof_before_publish(self):
        with self.assertRaisesRegex(ValueError, 'COMPONENT_PROOF_REQUIRED'):
            self.fixture.inputs.publish(kmi='android14-6.1')
        self.assertFalse((self.root / 'bundle/manifest.json').exists())

    def test_proof_is_not_accepted_for_a_module_without_variant(self):
        self.fixture.inputs.bridge.write_bytes(module_bytes(release=RELEASE))
        self.fixture.inputs.rebind()
        with self.assertRaisesRegex(ValueError, 'COMPONENT_PROOF_REQUIRED'):
            self.publish()

    def test_original_objects_commands_and_analysis_are_bound(self):
        for field in ('original', 'analysis', 'command'):
            with self.subTest(field=field):
                proof = copy.deepcopy(self.fixture.proof)
                proof['compilerObjects']['boot_events'][field]['sha256'] = '0' * 64
                with self.assertRaisesRegex(ValueError, 'ARCHIVED_IDENTITY'):
                    native.verify(proof)

    def test_missing_consumer_graph_or_build_receipt_fails(self):
        for change in ('consumer', 'graph', 'build', 'facts'):
            with self.subTest(change=change):
                proof = copy.deepcopy(self.fixture.proof)
                if change == 'consumer':
                    del proof['compilerObjects']['host/manager_management']
                elif change == 'graph':
                    proof['targetLayouts']['srcu_struct']['bytes'] += 8
                elif change == 'build':
                    proof['strictBuild']['sha256'] = '0' * 64
                else:
                    proof['stagedFactsSource']['sha256'] = '0' * 64
                with self.assertRaises(ValueError):
                    native.verify(proof)

    def test_legacy_reap_and_abandon_work_object_is_required(self):
        proof = copy.deepcopy(self.fixture.proof)
        self.assertIn('producer/module/maplesu_boot_sdk', proof['compilerObjects'])
        del proof['compilerObjects']['producer/module/maplesu_boot_sdk']
        with self.assertRaisesRegex(ValueError, 'CONSUMER_SET'):
            native.verify(proof)

    def test_rebound_command_must_still_consume_the_actual_overlay(self):
        proof = copy.deepcopy(self.fixture.proof)
        row = proof['compilerObjects']['producer/module/maplesu_boot_sdk']
        path = Path(row['command']['path'])
        path.write_text('deps_fixture := /other-kernel/include/linux/workqueue.h\n')
        row['command'] = native.identity(path)
        with self.assertRaisesRegex(ValueError, 'COMPILED_WORKQUEUE_HEADER'):
            native.verify(proof)

    def test_changed_inner_bytes_fail_even_when_outer_build_is_rebound(self):
        raw = self.fixture.inputs.bridge.read_bytes()
        embedded = native.inspect_embedded(raw)
        changed = embedded['data'][:-1] + bytes([embedded['data'][-1] ^ 1])
        self.fixture.inputs.bridge.write_bytes(module_bytes(release=RELEASE,
            extra=(('.msu.bridge.work56', changed, 1, 0),)))
        self.fixture.inputs.rebind()
        with self.assertRaisesRegex(ValueError, 'EMBEDDED_PROOF'):
            self.publish()

    def test_mixed_common_source_is_rejected(self):
        changed = self.root / 'different-source.c'
        changed.write_text('different-generation')
        self.fixture.inputs.select['inputs'][0]['selected'] = package.file_identity(changed)
        self.fixture.inputs.rebind()
        with self.assertRaisesRegex(ValueError, 'COMPONENT_SOURCE_GENERATION'):
            self.publish()

    def test_inner_actual_producers_are_validated(self):
        self.replace_inner(module_bytes(release=RELEASE, producers=('init_module',)))
        with self.assertRaisesRegex(ValueError, 'RUNTIME_PRODUCERS'):
            self.publish()

    def test_inner_release_and_cfi_must_match_outer_build(self):
        self.replace_inner(module_bytes(release='6.1.159-different'))
        with self.assertRaisesRegex(ValueError, 'BUILD_RELEASE'):
            self.publish()
        from test_package_components import PRODUCERS
        self.replace_inner(module_bytes(release=RELEASE, producers=(*PRODUCERS, '__kcfi_typeid_init_module')))
        with self.assertRaisesRegex(ValueError, 'COMPONENT_ABI_CFI'):
            self.publish()

    def test_catalog_rechecks_original_compiler_objects_after_publication(self):
        bundle = self.publish()
        path = Path(self.fixture.proof['compilerObjects']['boot_events']['original']['path'])
        path.write_bytes(path.read_bytes() + b'changed')
        with self.assertRaisesRegex(ValueError, 'ARCHIVED_IDENTITY'):
            catalog.inspect_component(self.fixture.inputs.row(bundle), self.root)

    def test_duplicate_allocated_and_corrupt_sections_fail(self):
        payload = Path(self.fixture.proof['section']['path']).read_bytes()
        for extra in ((('.msu.bridge.work56', payload, 1, 2),),
                      (('.msu.bridge.work56', payload, 1, 0),) * 2,
                      (('.msu.bridge.work56', payload[:-1], 1, 0),)):
            with self.subTest(extra=tuple(row[3] for row in extra)), self.assertRaises(ValueError):
                native.inspect_embedded(module_bytes(release=RELEASE, extra=extra))


if __name__ == '__main__':
    unittest.main()
