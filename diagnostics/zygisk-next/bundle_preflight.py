"""Restore only a frozen compiler-proof whitelist and call the real bundle consumer."""
import hashlib
import json
from pathlib import Path
import sys
import tarfile

ROOT = Path(__file__).resolve().parents[2]
INPUT = ROOT / '.inputs/zygisk-next-bundle-proof'
OUT = ROOT / '.build/zygisk-next-bundle-preflight'
OUT.mkdir(parents=True, exist_ok=False)
LOCK = json.loads((INPUT / 'CAPSULE.json').read_bytes())
ALLOWED = [Path(r'D:\Maple_Workflow\MapleSU'),
    Path(r'C:\Users\Maple\.codex\worktrees\safemode-initboot-20261211\MapleSU'),
    Path(r'C:\Users\Maple\.codex\worktrees\issue50-policy-actions-20261213\MapleSU'),
    Path(r'D:\MapleSU-Beta-20261207\.tmp\p1-kernel-six-source-r1'),
    Path(r'D:\MapleSU-Beta-20261207\.tmp\main-sdk-device-current-20261120'),
    Path(r'D:\Maple_Env')]
sha = lambda raw: hashlib.sha256(raw).hexdigest()
archive = OUT / 'bundle-proof.tar.xz'
hasher = hashlib.sha256()
with archive.open('xb') as output:
    for row in LOCK['chunks']:
        raw = (INPUT / row['name']).read_bytes()
        assert len(raw) == row['bytes'] and sha(raw) == row['sha256']
        output.write(raw)
        hasher.update(raw)
assert archive.stat().st_size == LOCK['bytes'] and hasher.hexdigest() == LOCK['sha256']
restored, checked_source, failure, selected = 0, 0, None, []
try:
    with tarfile.open(archive, 'r:xz') as packed:
        members = packed.getmembers()
        assert len(members) == len({item.name for item in members}) and all(item.isfile() for item in members)
        raw = packed.extractfile('FROZEN-PROOF-INPUTS.json').read()
        assert sha(raw) == LOCK['sourceManifestSha256']
        manifest = json.loads(raw)
        assert manifest['passed'] is True and not manifest['failures']
        objects = {item.name: packed.extractfile(item).read() for item in members
                   if item.name.startswith('objects/')}
        for row in manifest['files']:
            if row['sourceTree']:
                path = (ROOT / row['sourceRelativePath']).resolve()
                assert path.is_relative_to(ROOT) and not path.is_symlink()
                actual = path.read_bytes()
                assert len(actual) == row['size'] and sha(actual) == row['sha256']
                checked_source += 1
                continue
            path = Path(row['resolved'])
            assert path.is_absolute() and path.resolve() == path
            assert any(path.is_relative_to(prefix) for prefix in ALLOWED)
            assert (ROOT / row['path']).resolve() == path
            assert not path.is_symlink() and all(not p.is_symlink() for p in path.parents)
            actual = objects['objects/' + row['sha256']]
            assert len(actual) == row['size'] and sha(actual) == row['sha256']
            if path.exists():
                assert path.is_file() and path.read_bytes() == actual
            else:
                path.parent.mkdir(parents=True, exist_ok=True)
                with path.open('xb') as output:
                    output.write(actual)
            assert path.read_bytes() == actual
            restored += 1
        for name in ('policy-bundles.cpp', 'policy-bundles.json'):
            raw = packed.extractfile(name).read()
            expected = manifest['bundleSha256' if name.endswith('.cpp') else 'bundleManifestSha256']
            assert sha(raw) == expected
            (OUT / name).write_bytes(raw)
        del objects
    sys.path.insert(0, str(ROOT / 'runtime/maplesu-sdk/sdk/tools'))
    import source_backend
    selected = source_backend.bundle_inputs(OUT / 'policy-bundles.cpp')
except Exception as error:
    failure = repr(error)
    raise
finally:
    result = dict(passed=failure is None and bool(selected), failure=failure,
        restoredFrozenFiles=restored, sourceFilesChecked=checked_source, actualConsumerInputs=len(selected),
        consumer='source_backend.bundle_inputs', capsuleSha256=LOCK['sha256'],
        rawReceiptBytesUnchanged=True, originalAbsolutePathsPreserved=True,
        nativeCompilation=False, formalSdkBuild=False, deviceActions=0)
    (OUT / 'RESULT.json').write_text(json.dumps(result, indent=2) + '\n')
    print(json.dumps(result, indent=2), flush=True)
