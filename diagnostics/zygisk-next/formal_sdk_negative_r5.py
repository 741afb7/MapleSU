"""Run every delivery negative against restored same-generation original paths."""
import json
import os
from pathlib import Path
import subprocess
import sys

from sdk_corpus import digest, identity

ROOT = Path(__file__).resolve().parents[2]
PRODUCT = ROOT / '.build/zygisk-next-sdk-r5'
OUT = ROOT / '.build/zygisk-next-sdk-r5-negatives'
OUT.mkdir(parents=True, exist_ok=False)
calls, error, handoff = [], None, None


def read(name):
    return json.loads((PRODUCT / name).read_bytes())


try:
    producer = read('RESULT.json')
    assert producer['passed'] is True and producer['workflowCommit'] == os.environ['GITHUB_SHA']
    evidence = read('EVIDENCE.json')
    marker = OUT / 'DISPOSABLE-CORPUS.json'
    restore_command = [sys.executable, ROOT / 'diagnostics/zygisk-next/sdk_corpus.py',
        '--root', ROOT, '--archive', PRODUCT / 'SDK-BUILD-CLOSURE.zip',
        '--evidence', PRODUCT / 'EVIDENCE.json', '--producer-run', os.environ['GITHUB_RUN_ID'],
        '--producer-commit', os.environ['GITHUB_SHA'], '--marker', marker]
    restore_log = OUT / 'restore-original-corpus.log'
    with restore_log.open('xb') as target:
        restored = subprocess.run(list(map(str, restore_command)), cwd=ROOT, stdout=target,
            stderr=subprocess.STDOUT, timeout=1800)
    calls.append(dict(argv=list(map(str, restore_command)), exitCode=restored.returncode, log=identity(restore_log)))
    assert restored.returncode == 0, restore_log.read_text(errors='replace')[-6000:]
    corpus = json.loads(marker.read_bytes())
    output = OUT / 'SOURCE-SDK-DELIVERY-TESTS.json'
    command = [sys.executable, ROOT / 'scripts/tests/test-source-sdk-delivery.py',
        '--candidate', PRODUCT / 'sdk', '--isolated-corpus', marker, '--output', output]
    log = OUT / 'source-sdk-delivery-tests.log'
    with log.open('xb') as target:
        result = subprocess.run(list(map(str, command)), cwd=ROOT, stdout=target,
            stderr=subprocess.STDOUT, timeout=7200)
    calls.append(dict(argv=list(map(str, command)), exitCode=result.returncode, log=identity(log)))
    if result.returncode:
        print(log.read_text(errors='replace')[-6000:], flush=True)
        raise RuntimeError('source-sdk-delivery-tests original exit ' + str(result.returncode))
    tests = json.loads(output.read_bytes())
    assert tests['passed'] and tests['isolatedCorpus'] and tests['isolatedCorpusBytesPreserved']
    assert tests['originalInputsPreserved'] and tests['optionalInputStatesPreserved']
    plan = json.loads((ROOT / '.inputs/zygisk-next-sdk-r5/BUILD-PLAN.json').read_bytes())
    actual_cases = [row['name'] for row in tests['results']]
    assert len(actual_cases) == len(set(actual_cases))
    assert set(plan['requiredDeliveryCases']) <= set(actual_cases), 'original delivery cases were removed'
    assert all(row['passed'] for row in tests['results']) and 'isolated-candidate' in actual_cases
    release_path = PRODUCT / 'sdk/SDK-RELEASE.json'
    release = json.loads(release_path.read_bytes())
    products = read('PRODUCTS.json')
    candidate = Path(products['candidate']['path'])
    if not candidate.is_absolute():
        candidate = ROOT / candidate
    assert candidate.stat().st_size == products['candidate']['size']
    assert digest(candidate) == products['candidate']['sha256']
    selection_path = ROOT / '.inputs/zygisk-next-sdk-r5/SDK-SOURCE-SELECTION.json'
    selection = json.loads(selection_path.read_bytes())
    selected = {row['path']: row for row in selection['files']}
    actual = {row['path']: row for row in release['sourceBuild']['inputs']}
    names = ['.github/workflows/source.yml', '.github/retained-sdk-lineage.json',
        '.github/release-inputs.json',
        'diagnostics/zygisk-next/package_sdk_inputs.py',
        'diagnostics/zygisk-next/test_packaging_contract.py',
        '.github/scripts/package_next_sdk_inputs.py',
        '.github/scripts/test_package_next_sdk_inputs.py',
        '.github/scripts/accept_ultra_native_inputs.py',
        '.github/scripts/restore_next_sdk_closure.py',
        '.github/scripts/next_acceptance_inputs.py',
        '.github/scripts/test_next_acceptance_inputs.py',
        '.github/scripts/zygisk_callback/callback.cpp',
        '.github/scripts/zygisk_callback/zygisk.hpp',
        '.github/scripts/restore_next_native_assets.py',
        '.github/scripts/test_restore_next_native_assets.py',
        '.github/workflows/next-acceptance.yml']
    intersection = [dict(path=name, present=(ROOT / name).is_file(),
        selectionStatus='registered' if name in selected else 'not-registered',
        selectedSource=selected.get(name), actualInput=actual.get(name),
        actualRoles=actual.get(name, {}).get('roles', [])) for name in names]
    handoff = dict(schema='maplesu-next-complete-sdk-handoff/1', status='COMPLETE_CLOUD_SDK_ONLY',
        producerRun=int(os.environ['GITHUB_RUN_ID']), producerCommit=os.environ['GITHUB_SHA'],
        productCommit=plan['productCommit'], producerResult=producer,
        PRODUCTS=products, EVIDENCE=evidence, DELIVERY=read('DELIVERY.json'),
        sourceSdkZip=identity(candidate), closureZip=identity(PRODUCT / 'SDK-BUILD-CLOSURE.zip'),
        stageDirectory=str(PRODUCT / 'sdk'), sdkRelease=identity(release_path),
        fullSourceReport=release['sourceBuild']['buildReport'],
        buildDirectory=release['sourceBuild']['buildDirectory'], sourceSelection=identity(selection_path),
        actualRestoreCommand=calls[0], originalProducerRoot=corpus['root'],
        restoredCorpusReceipt=identity(marker),
        restoredStageFiles=[row for row in corpus['files'] if Path(row['path']).is_relative_to(PRODUCT / 'sdk')],
        canonicalSdkExistsAfterRestore=(ROOT / '.build/manager-inputs/sdk').exists(),
        restoredCanonicalSdkInputs=[row for row in corpus['files']
            if Path(row['path']).is_relative_to(ROOT / '.build/manager-inputs/sdk')],
        helperPairTests=read('HELPER-PAIR-TESTS.json'), fullDeliveryTests=identity(output),
        passedDeliveryCases=len(actual_cases), originalDeliveryCasesRetained=plan['requiredDeliveryCases'],
        sourceSelectionIntersections=intersection, inheritedR48Native=plan['inheritedNative'],
        originalPolicyCapsule=plan['policyCapsule'], actualPolicyInputs=3701,
        helperSourceSha256=plan['helperSourceSha256'], originalNextBytesModified=False,
        deviceAcceptance=False, nextPayloadLoaded=False, nativeRecompiled=False,
        mainUpdated=False, published=False)
    (OUT / 'HANDOFF.json').write_text(json.dumps(handoff, indent=2) + '\n')
except BaseException as failure:
    error = repr(failure)
    raise
finally:
    (OUT / 'RESULT.json').write_text(json.dumps(dict(passed=handoff is not None and error is None,
        error=error, calls=calls, producerRun=os.environ.get('GITHUB_RUN_ID'),
        producerCommit=os.environ.get('GITHUB_SHA'), deviceActions=0), indent=2) + '\n')
