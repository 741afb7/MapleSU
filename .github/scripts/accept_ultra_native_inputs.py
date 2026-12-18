"""Accept only the archive whose final boot and native lifecycle checks completed."""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[2]
BASE = ROOT / '.build'
PACKAGE = BASE / 'native-input-package'


def load(path):
    return json.loads(path.read_bytes())


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def run(run_id):
    row = json.loads(subprocess.check_output(['gh', 'api',
        'repos/FengQiuFQ/MapleSU/actions/runs/' + run_id]))
    if row['status'] != 'completed' or row['conclusion'] != 'success':
        raise ValueError('Compilation run has not completed successfully: ' + run_id)
    return dict(id=run_id, commit=row['head_sha'])


def main():
    package = load(PACKAGE / 'PACKAGE.json')
    boot = load(BASE / 'native-delivery-regression/RESULT.json')
    cleanup = load(BASE / 'su-cleanup/RESULT.json')
    native = load(BASE / 'ultra-native-cloud/NATIVE-PUBLICATION.json')
    if (package['status'] != 'PACKAGED' or package['deliverableAccepted'] or
            not all(boot.get(key) is True for key in ('passed', 'exactRecoveryMatchesInput',
                'originalUnchanged', 'stockAndPatchedQemuInitReached', 'finalBootBridgeLoadedInQemu')) or
            not cleanup['passed'] or not cleanup['inputsUnchanged']):
        raise ValueError('Final archive checks did not all complete')
    lock = load(PACKAGE / 'release-inputs.json')
    archive = PACKAGE / lock['asset']
    if archive.stat().st_size != lock['bytes'] or sha(archive) != lock['sha256']:
        raise ValueError('Checked archive changed before acceptance')
    raw_run = run(os.environ['NATIVE_PUBLICATION_RUN'])
    module_run = run(native['moduleSourceRun'])
    if native['commit'] != raw_run['commit']:
        raise ValueError('Native publication source commit differs')
    manifest_path = BASE / 'ultra-native-cloud/assets/ultra-manager-claim/manifest.json'
    manifest = load(manifest_path)
    inputs = {name.replace('\\', '/'): digest for name, digest in manifest['inputs'].items()
              if not name.startswith('.')}
    for name in ('tools/check_release_acceptance.py', 'tools/check_retained_sdk_lineage.py', 'tools/publish_nightly.py',
                 '.github/retained-sdk-lineage.json', '.github/scripts/package_ultra_native_inputs.py'):
        inputs[name] = sha(ROOT / name)
    for name, expected in inputs.items():
        if sha(ROOT / name) != expected:
            raise ValueError('Accepted source changed: ' + name)
    accepted = dict(schema='maplesu-native-release-acceptance/1', status='ACCEPTED',
        sourceCommit=os.environ['GITHUB_SHA'],
        inputArchive={k: lock[k] for k in ('asset', 'bytes', 'sha256')},
        nativeManifestSha256=sha(manifest_path), codeInputs=inputs,
        coverage=dict(finalBootFlow=True, exactRecovery=True, stockAndPatchedQemuInit=True,
                      finalBridgeLoaded=True, factoryCleanup=True),
        runs=[dict(role='acceptance', id=os.environ['GITHUB_RUN_ID'], commit=os.environ['GITHUB_SHA']),
              dict(role='native-modules', **module_run), dict(role='native-raw-oem', **raw_run)],
        evidence=dict(bootResultSha256=sha(BASE / 'native-delivery-regression/RESULT.json'),
                      cleanupResultSha256=sha(BASE / 'su-cleanup/RESULT.json'),
                      packageReceiptSha256=sha(PACKAGE / 'PACKAGE.json')),
        runtimeScope='Module boot Flow + QEMU bridge load; factory/management fault injection uses kernel fixtures. Android Helper/independent-UID standard SU is a separate acceptance scope.')
    path = PACKAGE / (lock['asset'].removesuffix('.zip') + '-ACCEPTED.json')
    path.write_text(json.dumps(accepted, indent=2)+'\n', encoding='utf-8')
    lock['acceptance'] = dict(asset=path.name, bytes=path.stat().st_size, sha256=sha(path))
    (PACKAGE / 'release-inputs.json').write_text(json.dumps(lock, indent=2)+'\n', encoding='utf-8')
    print(json.dumps(dict(status='ACCEPTED', lock=lock, coverage=accepted['coverage']), indent=2))


if __name__ == '__main__':
    main()
