"""Stage a fully verified new SDK with byte-identical r48 native assets; never publish."""
import argparse
import copy
import hashlib
import importlib.util
import json
from pathlib import Path, PurePosixPath
import shutil
import subprocess
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / 'scripts'), str(ROOT / 'tools')]
from check_release_acceptance import verify as verify_native
from check_retained_sdk_lineage import verify as verify_lineage
from source_sdk_delivery import record, verify_source_delivery


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def read_members(path):
    with zipfile.ZipFile(path) as packed:
        names = packed.namelist()
        assert len(names) == len(set(names)) and packed.testzip() is None
        result = {}
        for name in names:
            assert packed.getinfo(name).orig_filename == name, 'ZIP filename was normalized by the host'
            leaf = PurePosixPath(name)
            assert not leaf.is_absolute() and '..' not in leaf.parts and ':' not in name and '\\' not in name
            assert not name.endswith('/') and (packed.getinfo(name).external_attr >> 16) & 0o170000 != 0o120000
            result[name] = packed.read(name)
        return result


def rebase_stage(value, old, new):
    # One explicit path-prefix mapping, never chained replacement of host paths.
    if isinstance(value, str):
        return new + value[len(old):] if value == old or value.startswith(old + '/') else value
    if isinstance(value, dict):
        return {key: rebase_stage(child, old, new) for key, child in value.items()}
    if isinstance(value, list):
        return [rebase_stage(child, old, new) for child in value]
    return value


def compile_lineage(manifest, raw_manifest, build):
    proof = build['provenance']
    assert proof['schema'] == 'maplesu-sdk-source-provenance/2'
    assert proof['closure_complete'] is True and not proof['incomplete_reasons']
    original = {row['path']: row for row in manifest['sourceBuild']['inputs']}
    assert len(original) == len(manifest['sourceBuild']['inputs'])
    dependencies = {}
    units = proof['translation_units']
    assert units
    for unit in units:
        for step in [unit, *unit.get('compile_steps', [])]:
            assert step['precompile_complete'] is True and not step['precompile_errors']
            for name in step['dependencies']:
                bound = original[name if isinstance(name, str) else name['path']]
                row = {key: bound[key] for key in ('path', 'size', 'sha256')}
                if isinstance(name, dict):
                    assert row == {key: name[key] for key in row}
                dependencies[row['path']] = row
            for name in ('source', 'build_source'):
                if step.get(name):
                    bound = original[step[name]]
                    dependencies[bound['path']] = {key: bound[key] for key in ('path', 'size', 'sha256')}
    assert dependencies
    return dict(schema='maplesu-retained-sdk-compile-lineage/1',
        baselineManifestSha256=digest(raw_manifest), baselineReport=manifest['sourceBuild']['buildReport'],
        archive=manifest['archive'], sdkBuildId=manifest['sdkBuildId'], helper=manifest['helper']['sha256'],
        backend=manifest['environmentPolicyBoot']['backend']['sha256'], translationUnits=len(units),
        compileDependencies=[dependencies[name] for name in sorted(dependencies)],
        compileDependencyCount=len(dependencies), sourceReportClosureComplete=True)


def package(base, acceptance, source_sdk, out, revision, run, producer_source):
    base, acceptance, source_sdk, out = map(lambda path: Path(path).resolve(), (base, acceptance, source_sdk, out))
    assert revision.isdigit() and out.is_relative_to(ROOT) and not out.exists()
    canonical = ROOT / '.build/manager-inputs/sdk'
    assert not canonical.exists(), 'use a fresh independent packaging checkout'
    old_lock = json.loads((ROOT / '.github/release-inputs.json').read_bytes())
    assert old_lock['sha256'] == 'c241f6124e7cf0d8d2d4b366f438bf3f0e64bb8d9b5807970d787acef2374b49'
    inherited = verify_native(base, acceptance, old_lock, ROOT)
    assert subprocess.run(['git', 'merge-base', '--is-ancestor', inherited['sourceCommit'], 'HEAD'], cwd=ROOT).returncode == 0
    observed = json.loads(subprocess.check_output(['gh', 'api', f'repos/FengQiuFQ/MapleSU/actions/runs/{run}']))
    assert observed['head_sha'] == producer_source
    assert observed['status'] == 'completed' and observed['conclusion'] == 'success'
    assert observed['path'] == '.github/workflows/source.yml'
    producer_raw = (source_sdk / 'SDK-RELEASE.json').read_bytes()
    producer = json.loads(producer_raw)
    delivery_before = verify_source_delivery(producer, ROOT)
    old = source_sdk.relative_to(ROOT).as_posix()
    new = canonical.relative_to(ROOT).as_posix()
    manifest = rebase_stage(copy.deepcopy(producer), old, new)
    assert manifest['sourceBuild']['inputs'] == producer['sourceBuild']['inputs']
    shutil.copytree(source_sdk, canonical)
    (canonical / 'SDK-RELEASE.json').write_text(json.dumps(manifest, indent=2) + '\n')
    spec = importlib.util.spec_from_file_location('new_sdk_identity', ROOT / 'scripts/sync-ultra-sdk-identity.py')
    identity = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(identity)
    (canonical / 'SDK-IDENTITY.cmake').write_text(identity.generated_identity(canonical / 'SDK-RELEASE.json'), newline='\n')
    delivery_after = verify_source_delivery(manifest, ROOT)
    assert delivery_before == delivery_after
    build = json.loads((ROOT / manifest['sourceBuild']['buildReport']['path']).read_bytes())
    final_manifest_raw = (canonical / 'SDK-RELEASE.json').read_bytes()
    lineage = compile_lineage(manifest, final_manifest_raw, build)
    changed_registered, states = verify_lineage(final_manifest_raw, lineage, ROOT)
    assert not changed_registered
    previous = read_members(base)
    assert all(name.startswith(('sdk/', 'normal/', 'assets/ultra-manager-claim/', 'assets/ultra-init-bridge/')) for name in previous)
    products = {name: raw for name, raw in previous.items() if not name.startswith('sdk/')}
    inherited_names = set(products)
    for path in sorted(canonical.rglob('*')):
        if path.is_file():
            assert not path.is_symlink()
            products['sdk/' + path.relative_to(canonical).as_posix()] = path.read_bytes()
    # Actual six-family policy CPP/JSON are inherited, while backend and Helper relink.
    for name in ('sdk/backend/policy-bundles.cpp', 'sdk/backend/policy-bundles.json'):
        assert products[name] == previous[name]
    assert products['sdk/helper/autorun_bootstrap'] != previous['sdk/helper/autorun_bootstrap']
    assert products['sdk/lib/arm64-v8a/libkernel_module_kit_static.a'] != previous['sdk/lib/arm64-v8a/libkernel_module_kit_static.a']
    out.mkdir(parents=True)
    archive = out / f'MapleSU-5.2.1-manager-inputs-r{revision}-candidate.zip'
    with zipfile.ZipFile(archive, 'x', zipfile.ZIP_DEFLATED, compresslevel=6) as packed:
        for name, raw in sorted(products.items()):
            item = zipfile.ZipInfo(name, (2026, 12, 19, 0, 0, 0))
            item.compress_type = zipfile.ZIP_DEFLATED
            packed.writestr(item, raw)
    packed = read_members(archive)
    assert packed == products
    assert {name: packed[name] for name in inherited_names} == {name: previous[name] for name in inherited_names}
    receipt = dict(status='PACKAGED_CANDIDATE', deliverableAccepted=False,
        sdkRecompiled=True, sdkHelperBackendUnchanged=False, inheritedKernelRecompiled=False,
        producerRun=run, producerCommit=observed['head_sha'], originalLock=old_lock,
        newArchive=record(archive, ROOT), producerManifestSha256=digest(producer_raw),
        deliveryManifestSha256=digest(final_manifest_raw), sdkBuildId=manifest['sdkBuildId'],
        sdkArchive=manifest['archive'], helper=manifest['helper'], backend=manifest['environmentPolicyBoot']['backend'],
        stagedPathMapping=dict(source=old, destination=new), strictDeliveryBefore=delivery_before,
        strictDeliveryAfter=delivery_after, inheritedNativeAcceptance=inherited,
        inheritedNativeMembers=[dict(path=name, size=len(previous[name]), sha256=digest(previous[name])) for name in sorted(inherited_names)],
        inheritedPolicyBytesUnchanged=True, sourceClosureComplete=True,
        nextStep='new Manager Carrier/QEMU, release-variant tests and signed-package/upgrade/device acceptance',
        deviceActions=0, mainUpdated=False, officialLockUpdated=False, published=False)
    for name, value in [('PACKAGE.json', receipt), ('retained-sdk-lineage.json', lineage),
                        ('SDK-DELIVERY-INPUT-STATES.json', states)]:
        (out / name).write_text(json.dumps(value, indent=2) + '\n')
    print(json.dumps(receipt, indent=2), flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--base', type=Path, required=True)
    parser.add_argument('--acceptance', type=Path, required=True)
    parser.add_argument('--sdk', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--revision', required=True)
    parser.add_argument('--run', required=True)
    parser.add_argument('--producer-source', required=True)
    args = parser.parse_args()
    package(args.base, args.acceptance, args.sdk, args.output, args.revision, args.run, args.producer_source)
