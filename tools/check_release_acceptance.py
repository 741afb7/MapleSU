"""Verify that a packaged native archive has a completed cloud acceptance receipt."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import zipfile

ROOT = Path(__file__).resolve().parents[1]
REPOSITORY = 'FengQiuFQ/MapleSU'
SCHEMA = 'maplesu-native-release-acceptance/1'


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def require(value, reason):
    if not value:
        raise ValueError(reason)


def successful_run(run_id):
    require(isinstance(run_id, str) and run_id.isdigit(), 'ACCEPTANCE_RUN_ID')
    return json.loads(subprocess.check_output(['gh', 'api',
        f'repos/{REPOSITORY}/actions/runs/{run_id}']))


def verify(archive, acceptance_path, lock, root=ROOT, lookup=successful_run):
    raw = Path(acceptance_path).read_bytes()
    bound = lock.get('acceptance', {})
    require(bound.get('bytes') == len(raw) and bound.get('sha256') == digest(raw),
            'ACCEPTANCE_RECEIPT_IDENTITY')
    accepted = json.loads(raw)
    require(accepted.get('schema') == SCHEMA and accepted.get('status') == 'ACCEPTED',
            'ACCEPTANCE_STATUS')
    actual = Path(archive).read_bytes()
    identity = {key: lock[key] for key in ('asset', 'bytes', 'sha256')}
    require(accepted.get('inputArchive') == identity and len(actual) == lock['bytes'] and
            digest(actual) == lock['sha256'], 'ACCEPTANCE_ARCHIVE_IDENTITY')
    require(accepted.get('coverage') == dict(finalBootFlow=True, exactRecovery=True,
        stockAndPatchedQemuInit=True, finalBridgeLoaded=True, factoryCleanup=True),
        'ACCEPTANCE_REQUIRED_COVERAGE')
    inputs = accepted.get('codeInputs', {})
    required = {'runtime/ultra/identity/kernel/manager_su_gate.c',
                'runtime/ultra/identity/kernel/manager_su_runtime_factory.c',
                'runtime/ultra/identity/kernel/manager_management.c'}
    require(required <= inputs.keys(), 'ACCEPTANCE_NATIVE_SOURCE_CLOSURE')
    root = Path(root).resolve()
    for name, expected in inputs.items():
        path = (root / name).resolve()
        require(not Path(name).is_absolute() and path.is_relative_to(root) and
                not path.is_symlink() and path.is_file() and digest(path.read_bytes()) == expected,
                'ACCEPTANCE_SOURCE_CHANGED:' + name)
    with zipfile.ZipFile(archive) as packed:
        require(len(packed.namelist()) == len(set(packed.namelist())) and packed.testzip() is None,
                'ACCEPTANCE_ZIP_INTEGRITY')
        native = packed.read('assets/ultra-manager-claim/manifest.json')
        require(digest(native) == accepted['nativeManifestSha256'], 'ACCEPTANCE_NATIVE_MANIFEST')
        manifest = json.loads(native)
        for name, expected in manifest['inputs'].items():
            if not name.startswith('.'):
                require(inputs.get(name.replace('\\', '/')) == expected,
                        'ACCEPTANCE_COMPILED_SOURCE_BINDING:' + name)
    runs = accepted.get('runs', [])
    require(len(runs) == 3 and {r['role'] for r in runs} == {'acceptance', 'native-modules', 'native-raw-oem'},
            'ACCEPTANCE_RUN_CLOSURE')
    for row in runs:
        run = lookup(row['id'])
        require(run.get('status') == 'completed' and run.get('conclusion') == 'success' and
                run.get('head_sha') == row['commit'] and run.get('path') == '.github/workflows/source.yml',
                'ACCEPTANCE_RUN_NOT_SUCCESSFUL:' + row['role'])
        if row['role'] == 'acceptance':
            require(row['commit'] == accepted['sourceCommit'], 'ACCEPTANCE_SOURCE_COMMIT')
    return dict(passed=True, archiveSha256=lock['sha256'], acceptanceSha256=digest(raw),
                sourceCommit=accepted['sourceCommit'], coverage=accepted['coverage'], runs=runs)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--archive', type=Path, required=True)
    parser.add_argument('--acceptance', type=Path, required=True)
    parser.add_argument('--lock', type=Path, default=ROOT / '.github/release-inputs.json')
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    result = verify(args.archive, args.acceptance, json.loads(args.lock.read_bytes()))
    ancestor = subprocess.run(['git', 'merge-base', '--is-ancestor', result['sourceCommit'], 'HEAD'], cwd=ROOT)
    require(ancestor.returncode == 0, 'ACCEPTANCE_SOURCE_NOT_IN_RELEASE_HISTORY')
    if args.output:
        args.output.write_text(json.dumps(result, indent=2)+'\n', encoding='utf-8')
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    main()
