"""Replay the real backend with the exact failed-r3 core SDK; log the unchanged comparison."""
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / '.build/zygisk-next-backend-trace-green-r1'
OUT.mkdir(parents=True, exist_ok=False)
INPUT = ROOT / '.inputs/zygisk-next-sdk-r3-artifact'
artifact = INPUT / 'zygisk-next-sdk-r3/SDK-BUILD-CLOSURE.zip'
if not artifact.is_file():
    found = list(INPUT.rglob('SDK-BUILD-CLOSURE.zip'))
    assert len(found) == 1
    artifact = found[0]
sha = lambda raw: hashlib.sha256(raw).hexdigest()
assert artifact.stat().st_size == 20839164 and sha(artifact.read_bytes()) == 'a8ce03ed841cf2ae12a65ab5b403c48fbd4ac97155bf81b99c9d4a8884d22896'
events, error, report = [], None, None
try:
    with zipfile.ZipFile(artifact) as packed:
        original = json.loads(packed.read('.build/zygisk-next-sdk-r3/build/report/build-report.json'))
        assert original['failure']['exit_code'] == 9
        assert 'compiler dependencies differ from precompile snapshot' in original['failure']['message']
        prefix = '.build/zygisk-next-sdk-r3/build/bootstrap/sdk/'
        for name in packed.namelist():
            if name.startswith(prefix):
                path = PurePosixPath(name)
                assert not path.is_absolute() and '..' not in path.parts and ':' not in name and '\\' not in name
                target = ROOT / name
                assert target.resolve().is_relative_to(ROOT) and not target.exists()
                target.parent.mkdir(parents=True, exist_ok=True)
                with target.open('xb') as output:
                    output.write(packed.read(name))
    inputs = {row['path']: row for row in original['provenance']['inputs']}
    for name in ('source_backend.py', 'source_provenance.py', 'sdk_common.py'):
        relative = 'runtime/maplesu-sdk/sdk/tools/' + name
        raw = (ROOT / relative).read_bytes()
        if name == 'source_backend.py':
            assert sha(raw) == 'b988b281f7cfbb22d570f74b0ab047e94e292dd4e4b23b2043e1ae2eb27b3bac'
        else:
            assert (len(raw), sha(raw)) == (inputs[relative]['size'], inputs[relative]['sha256'])
    sdk = ROOT / '.build/zygisk-next-sdk-r3/build/bootstrap/sdk'
    archive = sdk / 'lib/arm64-v8a/libkernel_module_kit_static.a'
    identity = original['bootstrap']['pack']
    assert archive.stat().st_size == identity['bytes'] and sha(archive.read_bytes()) == identity['sha256']
    sys.path.insert(0, str(ROOT / 'runtime/maplesu-sdk/sdk/tools'))
    import sdk_common as S
    import source_backend as SB
    import source_provenance as P
    compare = P.precompile_comparison

    def observed(before, source, obj, after, root):
        result = compare(before, source, obj, after, root)
        left = {row['path']: row for row in (before or {}).get('inputs', [])}
        right = {row['path']: row for row in after}
        events.append(dict(source=str(source), object=str(obj),
            before=before, after=after, result=result,
            beforeOnly=[left[name] for name in sorted(left.keys() - right.keys())],
            afterOnly=[right[name] for name in sorted(right.keys() - left.keys())]))
        return result

    P.precompile_comparison = observed
    tc = S.resolve_toolchain(str(Path(os.environ['ANDROID_HOME']) / 'ndk/26.1.10909125'))
    report = SB.build_backend(tc, sdk,
        ROOT / '.build/zygisk-next-bundle-preflight/policy-bundles.cpp', OUT / 'backend',
        cmake=Path(os.environ['ANDROID_HOME']) / 'cmake/3.22.1/bin/cmake.exe', jobs=4)
except Exception as failure:
    error = repr(failure)
finally:
    mismatches = [event for event in events if event['beforeOnly'] or event['afterOnly']]
    (OUT / 'COMPARISONS.json').write_text(json.dumps(events, indent=2) + '\n')
    result = dict(originalRun=50502922437, originalSource='0724e7585f2844b6ce339afdbfe2dfd272d8182f',
        originalFailure=original.get('failure') if 'original' in globals() else None,
        replayError=error, originalComparisonPreserved=True, comparisonEvents=len(events),
        mismatches=mismatches, backendPassed=report is not None,
        kernelRecompiled=False, sdkCoreRecompiled=False, helperLinked=False, deviceActions=0)
    (OUT / 'RESULT.json').write_text(json.dumps(result, indent=2) + '\n')
    print(json.dumps({key: value for key, value in result.items() if key != 'mismatches'}, indent=2), flush=True)
    for event in mismatches:
        print(json.dumps({key: event[key] for key in ('source', 'beforeOnly', 'afterOnly')}, indent=2), flush=True)
if error is not None:
    raise SystemExit(1)
