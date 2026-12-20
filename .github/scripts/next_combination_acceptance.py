"""Run the unchanged final native delivery gates for the new SDK combination."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / '.build/next-combination-job'
PACKAGE = ROOT / '.build/native-input-package'
RUN = '50566307092'
SOURCE = '2c6e5a433e10be5f2724b39130cb37b13cfe2a4c'
REPO = 'repos/FengQiuFQ/MapleSU/'
CALLS = []


def api(path):
    return json.loads(subprocess.check_output(['gh', 'api', REPO + path]))


def digest(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def command(name, argv):
    argv = list(map(str, argv))
    with (OUT / (name + '.log')).open('xb') as log:
        result = subprocess.run(argv, cwd=ROOT, stdout=log, stderr=subprocess.STDOUT)
    CALLS.append(dict(name=name, command=argv, exitCode=result.returncode))
    if result.returncode:
        print((OUT / (name + '.log')).read_text(errors='replace')[-8000:], flush=True)
        raise RuntimeError(name + ' failed: ' + str(result.returncode))


def artifact(number, role, expected_name):
    row = api('actions/artifacts/' + number)
    assert not row['expired'] and row['name'] == expected_name
    assert row['workflow_run']['id'] == int(RUN) and row['workflow_run']['head_sha'] == SOURCE
    (OUT / (role + '-artifact.json')).write_text(json.dumps(row, indent=2) + '\n')
    target = OUT / (role + '.zip')
    with target.open('xb') as stream:
        result = subprocess.run(['gh', 'api', REPO + 'actions/artifacts/' + number + '/zip'],
                                stdout=stream, stderr=subprocess.PIPE)
    (OUT / (role + '-download.stderr')).write_bytes(result.stderr)
    assert result.returncode == 0
    assert target.stat().st_size == row['size_in_bytes']
    assert 'sha256:' + digest(target) == row['digest']
    return target


def extract(packed, name, target):
    item = packed.getinfo(name)
    assert item.filename == item.orig_filename and not item.is_dir()
    assert item.external_attr >> 16 & 0o170000 != 0o120000
    with target.open('xb') as stream:
        stream.write(packed.read(item))


def main():
    assert sys.platform == 'linux' and os.environ.get('GITHUB_ACTIONS') == 'true'
    assert os.environ['GITHUB_REPOSITORY'] == 'FengQiuFQ/MapleSU'
    assert os.environ['GITHUB_EVENT_NAME'] == 'workflow_dispatch'
    assert os.environ['GITHUB_REF_NAME'].startswith('main-next-combination-')
    assert subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip() == os.environ['GITHUB_SHA']
    assert subprocess.run(['git', 'merge-base', '--is-ancestor', SOURCE, 'HEAD'], cwd=ROOT).returncode == 0
    producer = api('actions/runs/' + RUN)
    assert producer['status'] == 'completed' and producer['conclusion'] == 'success'
    assert producer['head_sha'] == SOURCE and producer['path'] == '.github/workflows/source.yml'
    (OUT / 'PACKAGING-RUN.json').write_text(json.dumps(producer, indent=2) + '\n')
    metadata = artifact('17342055022', 'metadata', 'next-sdk-package-metadata-' + SOURCE)
    archives = artifact('17341228262', 'archives', 'next-sdk-package-archives-' + SOURCE)
    PACKAGE.mkdir(parents=True, exist_ok=False)
    with zipfile.ZipFile(metadata) as packed:
        assert len(packed.namelist()) == len(set(packed.namelist())) and packed.testzip() is None
        for name in ('PACKAGE.json', 'PACKAGE-CANDIDATE.json', 'release-inputs.json', 'retained-sdk-lineage.json'):
            extract(packed, 'native-input-package/' + name, PACKAGE / name)
    assert (PACKAGE / 'retained-sdk-lineage.json').read_bytes() == (ROOT / '.github/retained-sdk-lineage.json').read_bytes()
    package = json.loads((PACKAGE / 'PACKAGE.json').read_bytes())
    lock = json.loads((PACKAGE / 'release-inputs.json').read_bytes())
    assert package['status'] == 'PACKAGED' and package['deliverableAccepted'] is False
    assert package['sdkRecompiled'] is True and package['inheritedKernelRecompiled'] is False
    assert lock['asset'] == 'MapleSU-5.2.1-manager-inputs-r49.zip'
    assert lock['bytes'] == 44236981 and lock['sha256'] == 'f27930961d6d15cd9e58dd479eecdde96529a7aaa198868ab6bd00b338452e84'
    with zipfile.ZipFile(archives) as packed:
        assert len(packed.namelist()) == len(set(packed.namelist())) and packed.testzip() is None
        extract(packed, lock['asset'], PACKAGE / lock['asset'])
    assert (PACKAGE / lock['asset']).stat().st_size == lock['bytes'] and digest(PACKAGE / lock['asset']) == lock['sha256']
    with zipfile.ZipFile(PACKAGE / lock['asset']) as packed:
        sdk = json.loads(packed.read('sdk/SDK-RELEASE.json'))
    paths = ['.github/workflows/source.yml', '.github/retained-sdk-lineage.json',
             '.github/scripts/next_combination_acceptance.py', '.github/scripts/restore_next_native_assets.py']
    actual = {row['path'] for row in sdk['sourceBuild']['inputs']}
    assert not set(paths) & actual, 'COMBINATION_TOOL_INTERSECTS_SDK_INPUTS'
    (OUT / 'SDK-INPUT-INTERSECTIONS.json').write_text(json.dumps(dict(
        checkedPaths=paths, actualInputIntersection=[]), indent=2) + '\n')
    command('restore-inherited-native', [sys.executable, ROOT / '.github/scripts/restore_next_native_assets.py',
        '--archive', PACKAGE / lock['asset'], '--lock', PACKAGE / 'release-inputs.json',
        '--publication', ROOT / '.inputs/next-native-r48/NATIVE-PUBLICATION.json'])
    command('final-native-delivery', [sys.executable, ROOT / '.github/scripts/verify_native_delivery.py'])
    command('cleanup', [sys.executable, ROOT / '.github/scripts/test_su_cleanup.py', '--out', ROOT / '.build/su-cleanup'])
    command('accept-combination', [sys.executable, ROOT / '.github/scripts/accept_ultra_native_inputs.py'])
    accepted_lock = json.loads((PACKAGE / 'release-inputs.json').read_bytes())
    receipt = PACKAGE / accepted_lock['acceptance']['asset']
    assert receipt.stat().st_size == accepted_lock['acceptance']['bytes']
    assert digest(receipt) == accepted_lock['acceptance']['sha256']
    accepted = json.loads(receipt.read_bytes())
    assert accepted['status'] == 'ACCEPTED' and accepted['sourceCommit'] == os.environ['GITHUB_SHA']


if __name__ == '__main__':
    OUT.mkdir(parents=True, exist_ok=False)
    failure = None
    try:
        main()
    except BaseException as error:
        failure = repr(error)
        raise
    finally:
        (OUT / 'RESULT.json').write_text(json.dumps(dict(passed=failure is None, failure=failure,
            packagingRun=RUN, packagingSource=SOURCE, acceptanceRun=os.environ.get('GITHUB_RUN_ID'),
            acceptanceSource=os.environ.get('GITHUB_SHA'), calls=CALLS,
            inheritedNativeRecompiled=False, deviceAccepted=False, mainChanged=False, published=False), indent=2) + '\n')
