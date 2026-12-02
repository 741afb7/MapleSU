"""Verify real multi-KMI payload loading and reject corrupted ABI/support metadata."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[2]


def identity(path):
    path = Path(path).resolve(strict=True)
    with path.open('rb') as stream:
        digest = hashlib.file_digest(stream, 'sha256').hexdigest()
    return dict(path=str(path), bytes=path.stat().st_size, sha256=digest)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--runtime-receipt', type=Path, required=True)
    parser.add_argument('--assets', type=Path, required=True)
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    built = json.loads(args.runtime_receipt.read_bytes())
    assert built['status'] == 'PASS' and built['inputsUnchanged']
    runtime = built['runtime']
    references = [runtime['jar'], runtime['java'], *built['sourceInputs'], *built['dependencies'], *built['compilerDependencies']]
    for row in references:
        assert identity(row['path']) == row, row['path']
    fixture = ROOT / 'scripts/fixtures/current-claim/CurrentClaimMetadataTest.kt'
    asset_refs = [identity(path) for path in sorted(args.assets.rglob('*')) if path.is_file()]
    sources = [identity(fixture), identity(__file__)]
    args.out.mkdir(parents=True, exist_ok=False)
    jar = args.out / 'test.jar'
    cp = runtime['jar']['path'] + os.pathsep + runtime['classpath']
    commands = [
        [runtime['java']['path'], '-Xmx768m', '-cp', os.pathsep.join(row['path'] for row in built['compilerDependencies']),
         'org.jetbrains.kotlin.cli.jvm.K2JVMCompiler', '-no-stdlib', '-no-reflect', '-jvm-target', '17',
         '-Xfriend-paths=' + runtime['jar']['path'], '-classpath', cp, '-d', str(jar), str(fixture)],
        [runtime['java']['path'], '-Xmx768m', '-cp', str(jar) + os.pathsep + cp,
         'dev.maplesu.manager.ultrakernel.CurrentClaimMetadataTestKt', str(args.assets.resolve())],
    ]
    record = dict(runtimeReceipt=identity(args.runtime_receipt), sources=sources, assets=asset_refs,
                  commands=[], deviceExecuted=False, sourceEdits=False)
    for index, command in enumerate(commands):
        result = subprocess.run(command, capture_output=True, timeout=240)
        log = args.out / ('step-%d.log' % index)
        log.write_bytes(result.stdout + result.stderr)
        record['commands'].append(dict(argv=command, exitCode=result.returncode, log=identity(log)))
        print(log.read_text(encoding='utf-8', errors='replace'), end='', flush=True)
        if result.returncode:
            break
    record['inputsUnchanged'] = all(identity(row['path']) == row for row in references + sources + asset_refs)
    record['passed'] = len(record['commands']) == 2 and all(row['exitCode'] == 0 for row in record['commands']) and record['inputsUnchanged']
    (args.out / 'RESULT.json').write_text(json.dumps(record, indent=2) + '\n', encoding='utf-8')
    return 0 if record['passed'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
