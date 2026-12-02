"""Revalidate the current host loader while retaining exact prior kernel payloads."""
import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'runtime/maplesu-sdk/sdk/tools'))
import source_backend as SB


def read(path):
    return json.loads(path.read_text(encoding='utf-8-sig'))


def record(path):
    return SB.P.file_record(Path(path).resolve(), ROOT)


def checked(row):
    path = (ROOT / row['path']).resolve()
    observed = record(path)
    if any(observed[key] != row[key] for key in ('size', 'sha256')):
        raise ValueError('retained kernel input changed: ' + str(path))
    return path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--bundle', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    bundle, output = args.bundle.resolve(), args.output.resolve()
    targets = [output, output.with_suffix('.json'), *(output.parent / name for name in (
        'loader-host.json', 'loader-host.stdout.log', 'loader-host.stderr.log',
        'host-revalidation.json', 'temp', 'REVALIDATION-OWNER.json'))]
    if len(set(targets)) != len(targets) or any(path.exists() for path in targets):
        raise ValueError('fresh noncolliding host revalidation outputs required')
    output.parent.mkdir(parents=True, exist_ok=True)
    with (output.parent / 'REVALIDATION-OWNER.json').open('x', encoding='utf-8') as stream:
        json.dump(dict(producer=str(Path(__file__).resolve()), output=str(output)), stream)
    metadata = bundle.with_suffix('.json')
    data = read(metadata)
    if 'hostRevalidation' in data or SB.S.sha256_file(bundle) != data['generatedSourceSha256']:
        raise ValueError('original generator bundle required')
    built = read(checked(data['kernelBuildReceipt']))
    contracts = read(checked(data['kernelContractReceipt']))
    dependencies = read(checked(contracts['dependencyReceipt']))
    protected = {(ROOT / row['path']).resolve() for row in contracts['inputs'] + dependencies['inputs']}
    protected.update((ROOT / name).resolve() for name in data['kernelSourceSha256'])
    current = {name: SB.S.sha256_file(ROOT / name) for name in built['sourceSha256']}
    changes = {name for name, sha in current.items() if sha != built['sourceSha256'][name]}
    if not changes or not changes <= set(SB.BUNDLE_HOST_REVALIDATABLE_SOURCES):
        raise ValueError('only covered host-loader source changes may inherit kernel builds')
    if any((ROOT / name).resolve() in protected for name in changes):
        raise ValueError('kernel compiler input changed; rebuild the affected payload')
    retained = [checked(row) for row in contracts['inputs'] + dependencies['inputs']]
    for name, sha in data['kernelSourceSha256'].items():
        if current.get(name) != sha or built['sourceSha256'].get(name) != sha:
            raise ValueError('retained kernel source changed: ' + name)
    for row in data['bundles']:
        directory = Path(row['directory']).resolve()
        retained += [directory / name for name in row['sourceSha256']]
        for name, sha in row['sourceSha256'].items():
            if SB.S.sha256_file(directory / name) != sha:
                raise ValueError('retained bundle artifact changed')
    producer = ROOT / 'scripts/tests/test-ultra-policy-loader.py'
    paths = list(dict.fromkeys([bundle, metadata, Path(__file__).resolve(), Path(SB.__file__).resolve(),
        producer, Path(sys.executable).resolve(),
        *(ROOT / data[key]['path'] for key in ('kernelBuildReceipt', 'kernelContractReceipt')),
        ROOT / contracts['dependencyReceipt']['path'],
        *(ROOT / name for name in built['sourceSha256']),
        *(ROOT / name for name in SB.BUNDLE_HOST_TEST_SOURCES), *retained]))
    before = [record(path) for path in paths]
    report = output.parent / 'loader-host.json'
    stdout, stderr = output.parent / 'loader-host.stdout.log', output.parent / 'loader-host.stderr.log'
    command = [str(Path(sys.executable).resolve()), '-B', '-X', 'utf8', str(producer),
               '--payloads', str(bundle.parent), '--output', str(report)]
    temp = output.parent / 'temp'
    temp.mkdir()
    environment = dict(os.environ, TEMP=str(temp), TMP=str(temp), TMPDIR=str(temp))
    result = subprocess.run(command, capture_output=True, text=True, encoding='utf-8', errors='replace',
                            cwd=ROOT, env=environment, timeout=240)
    with stdout.open('x', encoding='utf-8') as stream:
        stream.write(result.stdout)
    with stderr.open('x', encoding='utf-8') as stream:
        stream.write(result.stderr)
    receipt_path = output.parent / 'host-revalidation.json'
    receipt = dict(schema='maplesu-policy-bundle-host-revalidation/1',
        recordedAt=datetime.now(timezone.utc).isoformat(), originalBundle=record(bundle),
        originalMetadata=record(metadata), kernelBuildReceipt=data['kernelBuildReceipt'],
        kernelContractReceipt=data['kernelContractReceipt'], dependencyReceipt=contracts['dependencyReceipt'],
        sourceSha256=current, producer=record(__file__), testProducer=record(producer),
        python=record(sys.executable), command=command, exitCode=result.returncode,
        stdout=record(stdout), stderr=record(stderr),
        inputsUnchanged=before == [record(path) for path in paths],
        inheritedKernelBuilds=6, kernelBuildsPerformed=0, deviceAccess=False)
    if report.is_file():
        receipt['hostReport'] = record(report)
    with receipt_path.open('x', encoding='utf-8') as stream:
        stream.write(json.dumps(receipt, indent=2) + '\n')
    if result.returncode or not receipt['inputsUnchanged']:
        raise ValueError('current host replay failed; original bundle remains unchanged')
    shutil.copyfile(bundle, output)
    updated = dict(data, hostRevalidation=record(receipt_path))
    with output.with_suffix('.json').open('x', encoding='utf-8') as stream:
        stream.write(json.dumps(updated, indent=2) + '\n')
    closure = SB.bundle_inputs(output)
    print(json.dumps(dict(status='CURRENT_HOST_REVALIDATED_KERNEL_PAYLOADS_RETAINED',
        bundle=record(output), metadata=record(output.with_suffix('.json')), receipt=record(receipt_path),
        closureRows=len(closure), kernelBuildsPerformed=0, deviceAccess=False)))


if __name__ == '__main__':
    main()
