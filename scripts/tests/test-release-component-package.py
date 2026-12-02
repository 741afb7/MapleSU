"""Exercise Release component verification with the production ELF/catalog path."""
import contextlib
import importlib.util
import io
import json
from pathlib import Path
import shutil
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[2]


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


M = load('release_component_verifier', ROOT / 'scripts/verify-release-apk.py')
F = load('release_component_fixture',
         ROOT / 'runtime/ultra/boot/init-bridge/tests/test_package_components.py')
L = load('release_component_apk_fixture', ROOT / 'scripts/tests/test-release-apk.py')


class ReleaseComponentTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='maplesu-release-component-')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.inputs = F.Inputs(self.root)
        self.component = self.inputs.publish()
        self.plan = self.root / 'component-plan.json'
        self.plan.write_bytes(F.catalog.encoded(dict(
            schema='maplesu-init-bridge-catalog-plan/2',
            components=[self.inputs.row(self.component)])))
        self.assets = self.root / 'assets'
        F.catalog.package(self.plan, self.assets)
        self.package_receipt = self.root / 'package-receipt.json'
        inspected = F.catalog.inspect_component(self.inputs.row(self.component), self.root)
        dependencies = [self.plan, *[path for path, _ in inspected['dependencies']]]
        self.package = dict(schema='maplesu-init-bridge-package/1', status='PACKAGED',
            exitCode=0, componentCatalogExitCode=0, packageMode='component-catalog-only',
            targetArguments={}, missingInputs=[], artifactQualified=False,
            source=self.identity(ROOT / 'runtime/ultra/boot/init-bridge/package.py'),
            inputs=[self.identity(path) for path in dict.fromkeys(dependencies)],
            componentCatalogCommand=['python',
                str(ROOT / 'runtime/ultra/boot/init-bridge/package_catalog.py'),
                '--plan', str(self.plan), '--output', str(self.assets), '--append-to-default'])
        self.refresh_package()
        self.index = 0

    @staticmethod
    def identity(path):
        value = M.record(path)
        return dict(path=value['path'], bytes=value['size'], sha256=value['sha256'])

    def refresh_package(self):
        self.package['files'] = [self.identity(path) for path in sorted(self.assets.rglob('*'))
                                 if path.is_file()]
        self.package_receipt.write_text(json.dumps(self.package), encoding='utf-8')

    def rebind_package_inputs(self):
        self.package['inputs'] = [self.identity(Path(row['path'])) for row in self.package['inputs']]
        self.refresh_package()

    def rejected(self, expected):
        code, receipt = self.execute()
        self.assertEqual(code, 1)
        self.assertFalse(receipt['passed'])
        self.assertIn(expected, receipt['failure'])

    def execute(self, root=None):
        self.index += 1
        output = self.root / ('verification-' + str(self.index))
        with contextlib.redirect_stdout(io.StringIO()):
            code = M.main(['--root', str(root or ROOT), '--component-plan', str(self.plan),
                '--component-package-receipt', str(self.package_receipt),
                '--component-assets', str(self.assets), '--output', str(output)])
        return code, M.load(output / 'APK-VERIFICATION.json')

    def test_current_component_catalog_passes_the_release_gate_cli(self):
        code, receipt = self.execute()
        self.assertEqual(code, 0, receipt.get('failure'))
        self.assertTrue(receipt['passed'])
        self.assertFalse(receipt['deviceAcceptance'])

    def test_apk_root_override_does_not_replace_the_production_catalog_verifier(self):
        code, receipt = self.execute(root=self.root)
        self.assertEqual(code, 0, receipt.get('failure'))
        self.assertEqual({Path(row['path']).parent for row in receipt['componentPackage']['producerSources']},
                         {ROOT / 'runtime/ultra/boot/init-bridge'})

    def test_failed_pending_and_non_component_package_receipts_are_rejected(self):
        for key, value in (('status', 'RUNNING'), ('exitCode', 1),
                           ('componentCatalogExitCode', 1), ('componentCatalogExitCode', False),
                           ('packageMode', 'exact-catalog-only'),
                           ('targetArguments', {'bridge': 'unbound'}),
                           ('missingInputs', ['missing']), ('artifactQualified', True)):
            with self.subTest(field=key, value=value):
                previous = self.package[key]
                self.package[key] = value
                self.refresh_package()
                self.rejected('COMPONENT_PACKAGE_NOT_SUCCESSFUL')
                self.package[key] = previous

    def test_empty_component_plan_is_rejected_even_with_a_success_receipt(self):
        self.plan.write_bytes(F.catalog.encoded(dict(
            schema='maplesu-init-bridge-catalog-plan/2', components=[])))
        self.rebind_package_inputs()
        self.rejected('COMPONENT_PLAN_NONEMPTY_REQUIRED')

    def test_plan_not_consumed_by_the_package_is_rejected(self):
        self.package['inputs'] = [row for row in self.package['inputs']
                                  if Path(row['path']) != self.plan]
        self.refresh_package()
        self.rejected('COMPONENT_PACKAGE_INPUT_SET')

    def test_wrong_package_command_plan_is_rejected(self):
        self.package['componentCatalogCommand'][3] = str(self.root / 'other-plan.json')
        self.refresh_package()
        self.rejected('COMPONENT_PACKAGE_COMMAND_BINDING')

    def test_unrecorded_missing_and_duplicate_files_are_rejected(self):
        self.package['files'].pop()
        self.package_receipt.write_text(json.dumps(self.package), encoding='utf-8')
        self.rejected('COMPONENT_PACKAGE_FILE_SET')
        self.refresh_package()
        self.package['files'].append(self.package['files'][0])
        self.package_receipt.write_text(json.dumps(self.package), encoding='utf-8')
        self.rejected('COMPONENT_PACKAGE_FILE_SET')

    def test_extra_asset_is_rejected_even_if_the_package_receipt_records_it(self):
        (self.assets / 'extra.bin').write_bytes(b'unselected asset')
        self.refresh_package()
        self.rejected('COMPONENT_PACKAGE_REPLAY_FILE_SET')

    def test_asset_digest_drift_is_rejected(self):
        bridge = next(self.assets.rglob('bridge.ko'))
        bridge.write_bytes(bridge.read_bytes() + b'changed')
        self.rejected('SOURCE_IDENTITY_MISMATCH')

    def test_forged_catalog_generation_is_rejected_with_updated_receipt_hashes(self):
        catalog = self.assets / 'catalog-kmi.json'
        value = M.load(catalog)
        value['sourceGenerationSha256'] = '0' * 64
        catalog.write_bytes(F.catalog.encoded(value))
        self.refresh_package()
        self.rejected('SOURCE_IDENTITY_MISMATCH')

    def test_source_drift_and_missing_source_closure_are_rejected(self):
        body = self.inputs.source.read_bytes()
        self.inputs.source.write_bytes(b'changed selected source')
        self.rejected('SOURCE_IDENTITY_MISMATCH')
        self.inputs.source.write_bytes(body)
        self.package['inputs'] = [row for row in self.package['inputs']
                                  if Path(row['path']) != self.inputs.source]
        self.refresh_package()
        self.rejected('COMPONENT_PACKAGE_SOURCE_CLOSURE')

    def test_failed_strict_build_is_rechecked_even_with_updated_receipt_hashes(self):
        strict = M.load(self.inputs.strict)
        strict['exitCode'] = 1
        self.inputs.strict.write_bytes(F.catalog.encoded(strict))
        self.rebind_package_inputs()
        self.rejected('ULTRA_CATALOG_COMPONENT_ORIGINAL_CHANGED:strict_build')

    def test_forged_cfi_and_source_generation_are_rechecked_from_real_elf_and_sources(self):
        manifest_file = self.component / 'manifest.json'
        original = manifest_file.read_bytes()
        for field, value, expected in (
                ('cfiMode', 'kcfi', 'ULTRA_CATALOG_COMPONENT_CFI_CLASSIFICATION'),
                ('sourceGenerationSha256', '0' * 64, 'ULTRA_CATALOG_COMPONENT_GENERATION')):
            with self.subTest(field=field):
                manifest = json.loads(original)
                manifest[field] = value
                manifest_file.write_bytes(F.catalog.encoded(manifest))
                self.rebind_package_inputs()
                self.rejected(expected)
        manifest_file.write_bytes(original)

    def test_package_receipt_changed_during_verification_is_rejected(self):
        from unittest.mock import patch
        previous = M.record
        changed = False

        def read_then_change(path):
            nonlocal changed
            result = previous(path)
            if Path(path).resolve() == self.plan.resolve() and not changed:
                changed = True
                self.package_receipt.write_bytes(self.package_receipt.read_bytes() + b'\n')
            return result

        with patch.object(M, 'record', side_effect=read_then_change):
            self.rejected('COMPONENT_PACKAGE_INPUT_CHANGED')

    def test_asset_added_after_initial_binding_is_rejected(self):
        from unittest.mock import patch
        previous = M.record
        changed = False

        def read_then_add(path):
            nonlocal changed
            result = previous(path)
            if Path(path).resolve() == self.package_receipt.resolve() and not changed:
                changed = True
                (self.assets / 'late.bin').write_bytes(b'late unbound member')
            return result

        with patch.object(M, 'record', side_effect=read_then_add):
            self.rejected('COMPONENT_PACKAGE_ASSET_SET_CHANGED')

    def test_final_apk_does_not_adopt_assets_added_after_component_binding(self):
        from unittest.mock import patch
        apk = self.setup_component_apk()
        previous = L.M.verify_component_package

        def verify_then_add(*args):
            result = previous(*args)
            path = apk.bundle / 'late.bin'
            path.write_bytes(b'late unbound member')
            apk.entries['assets/ultra-init-bridge/late.bin'] = path.read_bytes()
            apk.repack()
            return result

        with patch.object(L.M, 'verify_component_package', side_effect=verify_then_add):
            code, receipt = apk.execute()
        self.assertEqual(code, 1)
        self.assertTrue(any(code in receipt['failure'] for code in
                            ('APK_INPUT_CHANGED', 'INIT_BOOT_BRIDGE_ASSET_SET_MISMATCH',
                             'COMPONENT_PACKAGE_ASSET_SET_CHANGED')))

    def setup_component_apk(self):
        apk = L.ReleaseApkTest()
        apk.setUp()
        self.addCleanup(apk.doCleanups)
        shutil.rmtree(apk.bundle)
        shutil.copytree(self.assets, apk.bundle)
        apk.entries = {name: data for name, data in apk.entries.items()
                       if not name.startswith('assets/ultra-init-bridge/')}
        for path in apk.bundle.rglob('*'):
            if path.is_file():
                apk.entries['assets/ultra-init-bridge/' + path.relative_to(apk.bundle).as_posix()] = path.read_bytes()
        self.assets = apk.bundle
        self.package['componentCatalogCommand'][-2] = str(self.assets)
        self.refresh_package()
        apk.execution.pop('bridgeBindings')
        apk.execution.pop('bridgeInputs')
        apk.execution['componentPlan'] = M.record(self.plan)
        apk.execution['componentPackageReceipt'] = M.record(self.package_receipt)
        apk.refresh_release()
        apk.repack()
        return apk

    def test_final_apk_accepts_the_same_component_plan_and_package_receipt(self):
        apk = self.setup_component_apk()
        code, receipt = apk.execute()
        self.assertEqual(code, 0, receipt.get('failure'))
        self.assertTrue(receipt['passed'])

    def test_retained_old_claim_bytes_are_bound_without_current_claim_qualification(self):
        apk = self.setup_component_apk()
        body = b'{"schemaVersion":1,"oldClaimFixture":true}'
        apk.write('manager/src/main/assets/ultra-manager-claim/manifest.json', body)
        apk.entries['assets/ultra-manager-claim/manifest.json'] = body
        apk.repack()
        code, receipt = apk.execute()
        self.assertEqual(code, 0, receipt.get('failure'))
        self.assertFalse(receipt['retainedClaimAssets']['legacyClaimQualified'])
        self.assertNotIn('claimManifest', receipt)
        apk.entries['assets/ultra-manager-claim/manifest.json'] = body + b'changed'
        apk.repack()
        code, receipt = apk.execute()
        self.assertEqual(code, 1)
        self.assertIn('RETAINED_CLAIM_ASSET_DRIFT', receipt['failure'])

    def test_retained_claim_source_change_before_final_success_is_rejected(self):
        from unittest.mock import patch
        apk = self.setup_component_apk()
        body = b'{"schemaVersion":1,"oldClaimFixture":true}'
        source = apk.write('manager/src/main/assets/ultra-manager-claim/manifest.json', body)
        apk.entries['assets/ultra-manager-claim/manifest.json'] = body
        apk.repack()
        previous = L.M.record

        def record_then_change(path):
            result = previous(path)
            if Path(path).name == 'ModuleWebUIActivity.class':
                source.write_bytes(body + b'changed')
            return result

        with patch.object(L.M, 'record', side_effect=record_then_change):
            code, receipt = apk.execute()
        self.assertEqual(code, 1)
        self.assertIn('RETAINED_CLAIM_ASSET_CHANGED', receipt['failure'])

    def test_component_execution_requires_both_bound_receipts_and_no_legacy_route(self):
        apk = self.setup_component_apk()
        original = dict(apk.execution)
        for key in ('componentPlan', 'componentPackageReceipt'):
            with self.subTest(missing=key):
                apk.execution = {name: value for name, value in original.items() if name != key}
                apk.refresh_release()
                code, receipt = apk.execute()
                self.assertEqual(code, 1)
                self.assertIn('COMPONENT_RELEASE_EXECUTION_BINDING', receipt['failure'])
        apk.execution = dict(original, bridgeInputs=[])
        apk.refresh_release()
        code, receipt = apk.execute()
        self.assertEqual(code, 1)
        self.assertIn('COMPONENT_RELEASE_EXECUTION_BINDING', receipt['failure'])


if __name__ == '__main__':
    unittest.main()
