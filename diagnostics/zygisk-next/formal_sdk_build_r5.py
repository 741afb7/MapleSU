"""One immutable Windows SDK generation, using the production builder and delivery gates."""
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import subprocess
import sys
import time
import zipfile

ROOT = Path(__file__).resolve().parents[2]
INPUT = ROOT / '.inputs/zygisk-next-sdk-r5'
PLAN = json.loads((INPUT / 'BUILD-PLAN.json').read_bytes())
OUT = ROOT / PLAN['output']
OUT.mkdir(parents=True, exist_ok=False)
BUILD = OUT / 'build'
CANDIDATE = OUT / 'sdk'
BASE_SDK = OUT / 'base/sdk'
sha = lambda raw: hashlib.sha256(raw).hexdigest()
commands, phase, failure, delivery = [], 'preflight', None, None


def record(path, role=None):
    path = Path(path).resolve()
    value = dict(path=path.relative_to(ROOT).as_posix() if path.is_relative_to(ROOT) else str(path),
                 size=path.stat().st_size, sha256=sha(path.read_bytes()))
    if role is not None:
        value['role'] = role
    return value


def run(name, command):
    start = time.monotonic()
    log = OUT / (name + '.log')
    with log.open('xb') as output:
        completed = subprocess.run(list(map(str, command)), cwd=ROOT, stdout=output,
            stderr=subprocess.STDOUT, timeout=7200)
    commands.append(dict(name=name, argv=list(map(str, command)), exitCode=completed.returncode,
        seconds=round(time.monotonic() - start, 3), log=record(log)))
    print(name, completed.returncode, 'seconds', commands[-1]['seconds'], flush=True)
    if completed.returncode:
        print(log.read_text(errors='replace')[-5000:], flush=True)
        raise RuntimeError(name + ' failed with original exit ' + str(completed.returncode))


def verify_selection():
    raw = (INPUT / 'SDK-SOURCE-SELECTION.json').read_bytes()
    assert (len(raw), sha(raw)) == (PLAN['sourceSelection']['size'], PLAN['sourceSelection']['sha256'])
    selection = json.loads(raw)
    assert selection['schema'] == 'maplesu-sdk-source-selection/1'
    names = [row['path'] for row in selection['files']]
    assert len(names) == len(set(names)) == PLAN['selectedCurrentInputs']
    for row in selection['files']:
        path = ROOT / row['path']
        assert not path.is_symlink() and path.resolve().is_relative_to(ROOT)
        assert record(path) == row, row['path']
    assert sha((ROOT / 'runtime/maplesu-sdk/sdk/src/helper/helper_boot.cpp').read_bytes()) == PLAN['helperSourceSha256']
    return selection


try:
    assert sys.platform == 'win32', 'the production SDK builder selects the Windows NDK toolchain'
    assert PLAN['productCommit'] == '0b36fbf6b7777f4fcf800bcc37d4e21ce70016fa'
    selection = verify_selection()
    archive = INPUT / PLAN['baseline']['asset']
    assert (archive.stat().st_size, sha(archive.read_bytes())) == (PLAN['baseline']['bytes'], PLAN['baseline']['sha256'])
    accepted = INPUT / PLAN['baseline']['acceptance']['asset']
    assert record(accepted)['sha256'] == PLAN['baseline']['acceptance']['sha256']
    assert accepted.stat().st_size == PLAN['baseline']['acceptance']['bytes']
    extracted = []
    canonical = ROOT / '.build/manager-inputs/sdk'
    assert not canonical.exists()
    with zipfile.ZipFile(archive) as packed:
        names = packed.namelist()
        assert len(names) == len(set(names)) and packed.testzip() is None
        baseline = json.loads(packed.read('sdk/SDK-RELEASE.json'))
        assert len(baseline['sourceBuild']['inputs']) == 6599
        for name in names:
            path = PurePosixPath(name)
            assert not path.is_absolute() and '..' not in path.parts and ':' not in name and '\\' not in name
            if not name.startswith('sdk/') or name.endswith('/'):
                continue
            info = packed.getinfo(name)
            assert (info.external_attr >> 16) & 0o170000 != 0o120000
            target = BASE_SDK.parent / name
            target.parent.mkdir(parents=True, exist_ok=True)
            with target.open('xb') as output:
                output.write(packed.read(name))
            extracted.append(dict(zipEntry=name, restored=record(target)))
    assert not canonical.exists()
    (OUT / 'BASELINE-EXTRACTION.json').write_text(json.dumps(dict(
        originalArchive=record(archive), actualBaseDirectory=str(BASE_SDK), files=extracted,
        rawBaselineManifest=record(BASE_SDK / 'SDK-RELEASE.json'),
        historicalHelperPath=baseline['helper']['path'], currentCanonicalUntouched=True), indent=2) + '\n')
    sys.path.insert(0, str(ROOT / 'runtime/maplesu-sdk/sdk/tools'))
    import source_backend
    bundle = ROOT / '.build/zygisk-next-bundle-preflight/policy-bundles.cpp'
    inputs = source_backend.bundle_inputs(bundle)
    assert len(inputs) == 3701
    (OUT / 'POLICY-CONSUMER-INPUTS.json').write_text(json.dumps(
        [record(path, role) for path, role in inputs], indent=2) + '\n')
    sdk = Path(os.environ['ANDROID_HOME'])
    ndk = (sdk / 'ndk/26.1.10909125').resolve()
    cmake = sdk / 'cmake/3.22.1/bin/cmake.exe'
    assert ndk.is_dir() and cmake.is_file() and cmake.with_name('ninja.exe').is_file()
    py = sys.executable
    builder = ROOT / 'runtime/maplesu-sdk/sdk/build.py'
    # The check uses its own directory; the complete build is never a resume.
    run('toolchain-consumer-check', [py, builder, '--check', '--ndk', ndk,
        '--build-dir', OUT / 'toolchain-check', '--json'])
    phase = 'complete-source-build'
    command = [py, builder, '--all', '--source-payloads', '--capture-source-validation',
        '--source-selection', INPUT / 'SDK-SOURCE-SELECTION.json', '--build-dir', BUILD,
        '--manifest', BUILD / 'manifest.jsonl', '--coverage', BUILD / 'coverage.md',
        '--catalog', BUILD / 'catalog.md', '--ndk', ndk, '--cmake', cmake,
        '--policy-bundle-source', bundle, '--jobs', '4', '--gate-scope', 'full', '--json']
    (OUT / 'EXACT-COMMAND.json').write_text(json.dumps(command and list(map(str, command)), indent=2) + '\n')
    run('sdk-all', command)
    phase = 'stage-production-delivery'
    run('stage-source-sdk', [py, ROOT / 'scripts/stage-source-sdk.py', '--build-dir', BUILD,
        '--output', CANDIDATE, '--base', BASE_SDK, '--backend-bundle', bundle.with_suffix('.json'),
        '--app-version', '5.2.1', '--version-code', '50201'])
    sys.path.insert(0, str(ROOT / 'scripts'))
    from source_sdk_delivery import verify_source_delivery
    manifest = json.loads((CANDIDATE / 'SDK-RELEASE.json').read_bytes())
    delivery = verify_source_delivery(manifest, ROOT)
    assert delivery['passed'] is True
    (OUT / 'DELIVERY.json').write_text(json.dumps(delivery, indent=2) + '\n')
    compiled = json.loads((BUILD / 'report/build-report.json').read_bytes())
    canonical_inputs = [row for row in [*manifest['sourceBuild']['inputs'], *compiled['provenance']['inputs']]
        if (ROOT / row['path']).resolve().is_relative_to(canonical)]
    (OUT / 'CANONICAL-SDK-INPUT-INTERSECTION.json').write_text(json.dumps(dict(
        currentRoot=str(ROOT), canonical=str(canonical), actualBase=str(BASE_SDK),
        canonicalExists=canonical.exists(), matchedInputs=canonical_inputs,
        historicalRetainedHelperPath=baseline['helper']['path']), indent=2) + '\n')
    assert not canonical.exists() and not canonical_inputs
    phase = 'source-helper-pair-regressions'
    helper = ROOT / manifest['helper']['path']
    report = ROOT / manifest['sourceBuild']['helperBuildReport']['path']
    run('source-helper-pair-tests', [py, ROOT / 'scripts/tests/test-source-helper-pair.py',
        '--helper', helper, '--helper-report', report, '--build-root', BUILD,
        '--json', OUT / 'HELPER-PAIR-TESTS.json'])
    verify_selection()
    phase = 'package-private-candidate'
    products = {}
    for path in sorted(CANDIDATE.rglob('*')):
        if path.is_file():
            assert not path.is_symlink()
            products['sdk/' + path.relative_to(CANDIDATE).as_posix()] = path.read_bytes()
    private = OUT / 'MapleSU-5.2.1-source-sdk-next-r5.zip'
    with zipfile.ZipFile(private, 'x', zipfile.ZIP_DEFLATED, compresslevel=6) as packed:
        for name, raw in products.items():
            item = zipfile.ZipInfo(name, (2026, 12, 19, 0, 0, 0))
            item.compress_type = zipfile.ZIP_DEFLATED
            packed.writestr(item, raw)
    (OUT / 'PRODUCTS.json').write_text(json.dumps(dict(candidate=record(private),
        sdkBuildId=manifest['sdkBuildId'], archive=manifest['archive'], helper=manifest['helper'],
        backend=manifest['environmentPolicyBoot']['backend'], payloads=manifest['sourceBuild']['payloads'],
        originalBundleSha256=sha(bundle.read_bytes()), inheritedKernelPolicy=True,
        nativeR48Recompiled=False, nativeR48AcceptanceUnchanged=True), indent=2) + '\n')
    phase = 'PASSED'
except BaseException as error:
    failure = repr(error)
    raise
finally:
    result = dict(passed=phase == 'PASSED' and failure is None, phase=phase, failure=failure,
        productCommit=PLAN['productCommit'], workflowCommit=os.environ.get('GITHUB_SHA'),
        helperSourceSha256=PLAN['helperSourceSha256'], commands=commands, delivery=delivery,
        timeUtc=datetime.now(timezone.utc).isoformat(), nativeRecompiled=False,
        localCompilation=False, deviceActions=0, mainUpdated=False, published=False,
        scope='Actual complete producer only; independent restored-corpus negative job still required',
        fullDeliveryNegativeJobRequired=True)
    (OUT / 'RESULT.json').write_text(json.dumps(result, indent=2) + '\n')
    print(json.dumps(result, indent=2), flush=True)
