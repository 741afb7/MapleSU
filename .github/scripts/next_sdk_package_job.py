"""Consume the completed r7 SDK handoff; create a candidate, never acceptance."""
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import subprocess
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / '.build/next-sdk-package-job'
PRODUCT = ROOT / '.build/zygisk-next-sdk-r7'
NEGATIVES = ROOT / '.build/zygisk-next-sdk-r7-negatives'
RUN = '50534240084'
SOURCE = '5800ae9a9013812b2d47d0be36aceb22288d54d1'
REPO = 'repos/FengQiuFQ/MapleSU/'
CALLS = []


def api(path):
    return json.loads(subprocess.check_output(['gh', 'api', REPO + path]))


def checked(path, row):
    path = Path(path)
    assert path.is_file() and not path.is_symlink()
    with path.open('rb') as stream:
        digest = hashlib.file_digest(stream, 'sha256').hexdigest()
    assert path.stat().st_size == row['size'] and digest == row['sha256'], str(path)


def command(name, argv):
    argv = list(map(str, argv))
    with (OUT / (name + '.log')).open('xb') as stream:
        result = subprocess.run(argv, cwd=ROOT, stdout=stream, stderr=subprocess.STDOUT)
    CALLS.append(dict(name=name, argv=argv, exitCode=result.returncode))
    assert result.returncode == 0, name + ': ' + (OUT / (name + '.log')).read_text(errors='replace')[-6000:]


def artifact(role, name, directory, members=None):
    rows = [row for row in api('actions/runs/' + RUN + '/artifacts?per_page=100')['artifacts']
            if row['name'] == name]
    assert len(rows) == 1
    row = rows[0]
    assert not row['expired'] and row['workflow_run']['id'] == int(RUN)
    assert row['workflow_run']['head_sha'] == SOURCE
    (OUT / (role + '-artifact.json')).write_text(json.dumps(row, indent=2) + '\n')
    packed_path = OUT / (role + '.zip')
    with packed_path.open('xb') as stream:
        result = subprocess.run(['gh', 'api', REPO + f"actions/artifacts/{row['id']}/zip"],
                                stdout=stream, stderr=subprocess.PIPE)
    (OUT / (role + '-download.stderr')).write_bytes(result.stderr)
    assert result.returncode == 0
    checked(packed_path, dict(size=row['size_in_bytes'], sha256=row['digest'].removeprefix('sha256:')))
    with zipfile.ZipFile(packed_path) as packed:
        names = packed.namelist()
        assert len(names) == len(set(names)) and packed.testzip() is None
        for item in packed.infolist():
            path = PurePosixPath(item.filename.rstrip('/'))
            assert item.orig_filename == item.filename and path.as_posix() == item.filename.rstrip('/')
            assert not path.is_absolute() and '..' not in path.parts
            assert ':' not in item.filename and '\\' not in item.filename
            assert item.external_attr >> 16 & 0o170000 != 0o120000
        selected = names if members is None else members
        assert set(selected) <= set(names) and not directory.exists()
        directory.mkdir(parents=True)
        for name in selected:
            item = packed.getinfo(name)
            assert not item.is_dir() and name == PurePosixPath(name).name
            with (directory / name).open('xb') as stream:
                stream.write(packed.read(item))


def main():
    assert sys.platform == 'win32' and os.environ.get('GITHUB_ACTIONS') == 'true'
    assert os.environ['GITHUB_REPOSITORY'] == 'FengQiuFQ/MapleSU'
    assert os.environ['GITHUB_EVENT_NAME'] == 'workflow_dispatch'
    assert os.environ['GITHUB_REF_NAME'].startswith('main-next-sdk-package-')
    assert subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip() == os.environ['GITHUB_SHA']
    assert subprocess.run(['git', 'merge-base', '--is-ancestor', SOURCE, 'HEAD'], cwd=ROOT).returncode == 0
    producer = api('actions/runs/' + RUN)
    assert producer['status'] == 'completed' and producer['conclusion'] == 'success'
    assert producer['head_sha'] == SOURCE and producer['path'] == '.github/workflows/source.yml'
    (OUT / 'PRODUCER-RUN.json').write_text(json.dumps(producer, indent=2) + '\n')
    artifact('producer', 'zygisk-next-complete-sdk-' + SOURCE, PRODUCT)
    artifact('negatives', 'zygisk-next-complete-sdk-delivery-' + SOURCE, NEGATIVES,
             ['HANDOFF.json', 'RESULT.json', 'SOURCE-SDK-DELIVERY-TESTS.json', 'DISPOSABLE-CORPUS.json'])
    read = lambda path: json.loads(path.read_bytes())
    handoff = read(NEGATIVES / 'HANDOFF.json')
    assert handoff['schema'] == 'maplesu-next-complete-sdk-handoff/1'
    assert handoff['status'] == 'COMPLETE_CLOUD_SDK_ONLY'
    assert handoff['producerRun'] == int(RUN) and handoff['producerCommit'] == SOURCE
    assert read(NEGATIVES / 'RESULT.json')['passed'] is True
    assert handoff['producerResult'] == read(PRODUCT / 'RESULT.json')
    assert handoff['producerResult']['passed'] is True
    for name in ('PRODUCTS', 'EVIDENCE', 'DELIVERY'):
        assert handoff[name] == read(PRODUCT / (name + '.json'))
    for name in ('sourceSdkZip', 'closureZip', 'fullDeliveryTests', 'restoredCorpusReceipt'):
        path = Path(handoff[name]['path'])
        assert path.resolve().is_relative_to(ROOT)
        checked(path, handoff[name])
    tests = read(NEGATIVES / 'SOURCE-SDK-DELIVERY-TESTS.json')
    assert all(tests[key] is True for key in ('passed', 'isolatedCorpus',
        'isolatedCorpusBytesPreserved', 'originalInputsPreserved', 'optionalInputStatesPreserved'))
    cases = [row['name'] for row in tests['results']]
    assert len(cases) == len(set(cases)) == handoff['passedDeliveryCases'] == 111
    assert set(cases) == set(handoff['originalDeliveryCasesRetained'])
    assert all(row['passed'] for row in tests['results'])
    assert Path(handoff['originalProducerRoot']).resolve() == ROOT
    assert not handoff['canonicalSdkExistsAfterRestore'] and not handoff['restoredCanonicalSdkInputs']
    marker = OUT / 'RESTORED-CORPUS.json'
    command('restore-original-producer', [sys.executable, ROOT / 'diagnostics/zygisk-next/sdk_corpus.py',
        '--root', ROOT, '--archive', PRODUCT / 'SDK-BUILD-CLOSURE.zip',
        '--evidence', PRODUCT / 'EVIDENCE.json', '--producer-run', RUN,
        '--producer-commit', SOURCE, '--marker', marker])
    stage = Path(handoff['stageDirectory'])
    assert stage.resolve().is_relative_to(ROOT)
    for name in ('sdkRelease', 'fullSourceReport', 'sourceSelection'):
        checked(ROOT / handoff[name]['path'], handoff[name])
    for row in handoff['restoredStageFiles']:
        assert Path(row['path']).is_relative_to(stage)
        checked(row['path'], row)
    sdk = read(stage / 'SDK-RELEASE.json')
    selected = {row['path'] for row in read(ROOT / handoff['sourceSelection']['path'])['files']}
    actual = {row['path']: row for row in sdk['sourceBuild']['inputs']}
    tool_paths = ['.github/workflows/source.yml', '.github/scripts/next_sdk_package_job.py',
                  '.github/scripts/package_next_sdk_inputs.py']
    assert not set(tool_paths) & (selected | set(actual)), 'PACKAGE_TOOL_INTERSECTS_FROZEN_SDK'
    (OUT / 'SOURCE-INTERSECTIONS.json').write_text(json.dumps(dict(
        checkedPaths=tool_paths, selectedIntersection=[], actualInputIntersection=[]), indent=2) + '\n')
    plan = read(ROOT / '.inputs/zygisk-next-sdk-r7/BUILD-PLAN.json')
    inputs = ROOT / '.inputs/zygisk-next-sdk-r7'
    command('package', [sys.executable, ROOT / '.github/scripts/package_next_sdk_inputs.py',
        '--base', inputs / plan['baseline']['asset'], '--acceptance', inputs / plan['baseline']['acceptance']['asset'],
        '--sdk', stage, '--output', ROOT / '.build/native-input-package', '--revision', '49',
        '--run', RUN, '--producer-source', SOURCE])
    package = read(ROOT / '.build/native-input-package/PACKAGE.json')
    assert package['status'] == 'PACKAGED' and package['deliverableAccepted'] is False
    assert package['sdkRecompiled'] is True and package['inheritedKernelRecompiled'] is False
    assert package['strictDeliveryBefore'] == package['strictDeliveryAfter']
    assert package['strictDeliveryAfter']['passed'] is True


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
            producerRun=RUN, producerSource=SOURCE, packagingRun=os.environ.get('GITHUB_RUN_ID'),
            packagingSource=os.environ.get('GITHUB_SHA'), calls=CALLS,
            deliverableAccepted=False, mainUpdated=False, published=False, deviceActions=0), indent=2) + '\n')
