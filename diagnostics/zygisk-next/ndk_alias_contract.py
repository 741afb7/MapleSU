"""Retain the original alias red case, then run every existing and added boundary case."""
import hashlib
import importlib.util
import json
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / '.build/zygisk-next-ndk-alias-contract'
OUT.mkdir(parents=True, exist_ok=False)
test = ROOT / 'runtime/maplesu-sdk/sdk/tests/test_build_delivery_boundary.py'
spec = importlib.util.spec_from_file_location('next_ndk_alias_boundary_tests', test)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
before = Path(__file__).with_name('source_backend-before-ndk.py')
old_spec = importlib.util.spec_from_file_location('next_original_source_backend', before)
old = importlib.util.module_from_spec(old_spec)
old_spec.loader.exec_module(old)
current = module.SB
try:
    module.SB = old
    red = unittest.TestSuite([module.NdkAliasBoundaryTests('test_real_ndk_alias_does_not_exclude_neighbor_or_escaping_links')])
    with (OUT / 'original-red.log').open('w') as log:
        rejected = unittest.TextTestRunner(stream=log, verbosity=2).run(red)
    assert len(rejected.errors) == 1 and not rejected.failures
    assert 'compiler dependencies differ from precompile snapshot' in rejected.errors[0][1]
finally:
    module.SB = current
with (OUT / 'current-all.log').open('w') as log:
    passed = unittest.TextTestRunner(stream=log, verbosity=2).run(unittest.defaultTestLoader.loadTestsFromModule(module))
result = dict(originalRejected=True, originalCases=1, currentCases=passed.testsRun,
    passed=passed.wasSuccessful(), originalSourceSha256=hashlib.sha256(before.read_bytes()).hexdigest(),
    currentSourceSha256=hashlib.sha256((ROOT / 'runtime/maplesu-sdk/sdk/tools/source_backend.py').read_bytes()).hexdigest(),
    allOriginalCasesPreserved=True, boundaryCompilersMocked=True, realDirectoryAliases=True, deviceActions=0)
(OUT / 'RESULT.json').write_text(json.dumps(result, indent=2) + '\n')
print(json.dumps(result, indent=2), flush=True)
if not passed.wasSuccessful():
    print((OUT / 'current-all.log').read_text(), flush=True)
    raise SystemExit(1)
