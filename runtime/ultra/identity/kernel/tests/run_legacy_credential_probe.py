#!/usr/bin/env python3
"""Exercise raw legacy credential probes through the real producer/session bodies."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
KERNEL = HERE.parent
PRODUCER = ROOT / 'jailbreak-providers/root-loader/module/maplesu_boot_sdk.c'


def extract(source, signature):
    start = source.index(signature)
    brace = source.index('{', start)
    depth, end = 1, brace + 1
    while depth:
        depth += (source[end] == '{') - (source[end] == '}')
        end += 1
    return source[start:end]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', required=True, type=Path)
    parser.add_argument('--management-source', type=Path, default=KERNEL / 'manager_management.c')
    parser.add_argument('--producer-source', type=Path, default=PRODUCER)
    args = parser.parse_args()
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    source = args.management_source.read_text(encoding='utf-8')
    names = ('static bool msu_management_task_matches(',
             'static bool msu_management_root_current(',
             'static int msu_management_check_expected_cred(',
             'static int msu_management_check(',
             'static int msu_management_legacy_adopt(',
             'int msu_management_legacy_packet_begin(',
             'int msu_management_legacy_packet_end(',
             'int msu_management_legacy_resource_capture(')
    (out / 'legacy_management.inc').write_text('\n\n'.join(extract(source, n) for n in names), encoding='utf-8')
    producer = args.producer_source.read_text(encoding='utf-8')
    (out / 'legacy_producer.inc').write_text('\n\n'.join(extract(producer, n) for n in
        ('static int native_legacy_root_current(', 'static long native_legacy_request(')), encoding='utf-8')
    fixture = HERE / 'legacy_credential_probe_fixture.c'
    compiler = Path('C:/msys64/ucrt64/bin/gcc.exe')
    env = dict(os.environ, PATH=str(compiler.parent) + os.pathsep + os.environ.get('PATH', ''))
    command = [str(compiler), '-std=gnu11', '-O1', '-Wall', '-Wextra', '-Werror',
               '-Wno-unused-function', '-I' + str(out), str(fixture), '-o', str(out / 'probe.exe')]
    built = subprocess.run(command, capture_output=True, text=True, env=env)
    (out / 'compile.log').write_text(built.stdout + built.stderr, encoding='utf-8')
    cases = ('probe-restore-root', 'probe-restore-owner', 'euid-probe-restore', 'unchanged-clone',
             'unknown-cred', 'different-task', 'different-mm', 'exec-changed', 'cancelled',
             'owner-revoked', 'owner-rebound', 'overridden-cred', 'key-only-nonroot',
             'root-no-session', 'cancel-during-dispatch', 'allocation-failed',
             'compat-disabled', 'helper-session', 'gateway-nonroot', 'generation-stopped',
             'private-userns', 'typed-outside-packet', 'packet-private-userns')
    results = []
    if not built.returncode:
        for case in cases:
            ran = subprocess.run([str(out / 'probe.exe'), case], capture_output=True, text=True, env=env, timeout=10)
            (out / (case + '.log')).write_text(ran.stdout + ran.stderr, encoding='utf-8')
            results.append({'case': case, 'exitCode': ran.returncode, 'output': ran.stdout + ran.stderr})
    receipt = {'compileExit': built.returncode, 'command': command, 'cases': results,
        'passed': not built.returncode and len(results) == len(cases) and all(not v['exitCode'] for v in results),
        'sourceSha256': {str(p): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in (args.management_source, args.producer_source, fixture, Path(__file__))},
        'scope': 'Exact production raw request, task/session/owner validation, legacy begin/end/adopt and resource authority functions. Kernel credentials, locks and native allocation/dispatch are fixtures. Dispatch reproduces frozen520 candidate-offset write and restore, not arbitrary old ELF execution. No device, CFI, concurrency, or final APK qualification.',
        'deviceOperations': False}
    (out / 'receipt.json').write_text(json.dumps(receipt, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(receipt))
    return 0 if receipt['passed'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
