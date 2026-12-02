"""Replay legacy ABI receipt checks through a checkout directory alias."""
import argparse
import copy
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'scripts'))
import source_sdk_delivery as delivery


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--manifest', type=Path, required=True)
    args = parser.parse_args()
    manifest = json.loads(args.manifest.read_text(encoding='utf-8-sig'))
    build_dir = (ROOT / manifest['sourceBuild']['buildDirectory']).resolve()
    build = json.loads(delivery.checked(manifest['sourceBuild']['buildReport'], ROOT, build_dir).read_text())
    public = build['keyless_public_abi']
    tools = ROOT / 'runtime/maplesu-sdk/sdk/tools'
    spec = importlib.util.spec_from_file_location('receipt_paths_keyless', tools / 'keyless_gate.py')
    keyless = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(keyless)
    archive = delivery.checked(build['source_validation']['archive'], ROOT, build_dir)
    members = delivery.parse_ar(str(archive))['members']
    symbols = json.loads(delivery.checked(build['source_validation']['symbols'], ROOT, build_dir).read_text())
    raw = set().union(*(set(symbols[name]) for name in ('defined', 'undefined', 'weak_defined', 'weak_undefined')))
    ndk = (ROOT / build['provenance']['toolchain']['ndk_root']).resolve()

    def tool_input(item):
        path = (ROOT / item['path']).resolve()
        assert path.is_relative_to(ndk) and delivery.record(path, ROOT) == {
            key: item[key] for key in ('path', 'size', 'sha256')}
        return path

    def validate(value):
        delivery.verify_explicit_legacy_abi(value, build, ROOT, build_dir, tools,
                                            archive, members, keyless, raw, tool_input)

    class ReceiptPathTest(unittest.TestCase):
        def test_original_receipt_passes(self):
            validate(public)

        def test_checkout_alias_preserves_exact_include_identity(self):
            with tempfile.TemporaryDirectory(prefix='sdk-receipt-alias-') as temporary:
                alias = Path(temporary) / 'checkout'
                if os.name == 'nt':
                    environment = dict(os.environ, MAPLESU_TEST_ALIAS=str(alias), MAPLESU_TEST_SOURCE=str(ROOT))
                    subprocess.run(['pwsh', '-NoProfile', '-NonInteractive', '-Command',
                                    'New-Item -ItemType Junction -Path $env:MAPLESU_TEST_ALIAS '
                                    '-Target $env:MAPLESU_TEST_SOURCE | Out-Null'], check=True, env=environment)
                else:
                    alias.symlink_to(ROOT, target_is_directory=True)
                try:
                    candidate = copy.deepcopy(public)
                    for probe in candidate['explicit_legacy_abi']['probes']:
                        command = probe['compile_argv']
                        index = command.index('-I') + 1
                        command[index] = str(alias / Path(command[index]).resolve().relative_to(ROOT))
                    validate(candidate)
                finally:
                    alias.rmdir() if os.name == 'nt' else alias.unlink()

        def test_different_include_directory_is_rejected(self):
            candidate = copy.deepcopy(public)
            command = candidate['explicit_legacy_abi']['probes'][0]['compile_argv']
            command[command.index('-I') + 1] = str(ROOT / 'manager')
            with self.assertRaisesRegex(AssertionError, 'SOURCE_SDK_EXPLICIT_ABI_PROBE_INCLUDE'):
                validate(candidate)

    result = unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(ReceiptPathTest))
    return 0 if result.wasSuccessful() else 1


if __name__ == '__main__':
    raise SystemExit(main())
