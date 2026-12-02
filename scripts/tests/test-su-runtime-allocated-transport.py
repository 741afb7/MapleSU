"""Exercise complete production UID sync wire validators on a small host syscall seam."""
import argparse
import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess

ROOT = Path(__file__).resolve().parents[2]
SDK = ROOT / 'runtime/maplesu-sdk/sdk'
SCENARIOS = ['allocated-pending', 'allocated-committed', 'allocated-committed-pending',
    'unchanged-success', 'nonzero-valid-commit', 'nonzero-allocated-commit',
    'nonzero-allocated-pending', 'private-handle', 'unconsumed-commit', 'unknown-effect',
    'unknown', 'wrong-request', 'identity-after-completion']
SIGNATURES = ['static int64_t dispatch_kernel_request(', 'KModErr owner_raw_exchange(',
    'KModErr management_status(', 'bool management_error_shape(',
    'bool runtime_uid_sync_receipt_valid(', 'KModErr management_exchange(']

def body(text, signature):
    start = text.index(signature)
    opening = text.index('{', start)
    tokens = re.compile(r'//[^\n]*|/\*[\s\S]*?\*/|"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'|[{}]')
    depth = 0
    for token in tokens.finditer(text, opening):
        if token[0] == '{': depth += 1
        elif token[0] == '}':
            depth -= 1
            if depth == 0: return text[start:token.end()]
    raise AssertionError(signature)

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--source', type=Path, help='Replay the captured production request source')
    parser.add_argument('--cxx', default=os.environ.get('CXX'))
    args = parser.parse_args()
    out = args.out.resolve(); out.mkdir(parents=True, exist_ok=False)
    source = args.source.resolve() if args.source else SDK / 'src/kernel_request/module_base_kernel_request.cpp'
    fixture = ROOT / 'runtime/tests/ultra_su_sync_allocated_transport_test.cpp'
    paths = [source, fixture, Path(__file__), SDK / 'include/maplesu_request_private.h',
        ROOT / 'runtime/maplesu-sdk/include/module_err_def.h',
        ROOT / 'runtime/ultra/authorization/request_protocol.h',
        ROOT / 'runtime/ultra/authorization/kernel_read_metadata.h']
    def hashes(): return {str(path): hashlib.sha256(path.read_bytes()).hexdigest() for path in paths}
    before = hashes()
    text = source.read_text(encoding='utf-8-sig')
    bodies = {signature: body(text, signature) for signature in SIGNATURES}
    (out / 'transport-production.inc').write_text('\n\n'.join(bodies.values()) + '\n', encoding='utf-8')
    cxx = args.cxx or shutil.which('g++')
    if not cxx and os.name == 'nt': cxx = r'C:\msys64\ucrt64\bin\g++.exe'
    if not cxx or not Path(cxx).is_file(): raise SystemExit('Set CXX or pass --cxx')
    env = os.environ.copy(); env['PATH'] = str(Path(cxx).parent) + os.pathsep + env.get('PATH', '')
    for name in ['TMP', 'TEMP', 'TMPDIR']: env[name] = str(out)
    exe = out / ('allocated-transport.exe' if os.name == 'nt' else 'allocated-transport')
    command = [cxx, '-std=c++17', '-Os', '-s', '-Wall', '-Wextra', '-Werror', '-Wno-unused-function',
        '-I' + str(out), '-I' + str(ROOT / 'runtime/maplesu-sdk/include'), '-I' + str(SDK / 'include'),
        '-I' + str(ROOT / 'runtime/ultra/authorization'), str(fixture), '-o', str(exe)]
    compiled = subprocess.run(command, cwd=ROOT, env=env, capture_output=True, text=True, timeout=55)
    (out / 'compile.log').write_text(compiled.stdout + compiled.stderr, encoding='utf-8')
    results = []
    if compiled.returncode == 0:
        for scenario in SCENARIOS:
            done = subprocess.run([str(exe), scenario], env=env, capture_output=True, text=True, timeout=5)
            results.append(dict(scenario=scenario, exitCode=done.returncode, output=done.stdout + done.stderr))
    stable = before == hashes()
    result = dict(utc=datetime.datetime.now(datetime.timezone.utc).isoformat(), compileExit=compiled.returncode,
        inputs=before, inputsUnchanged=stable, compileCommand=command, results=results,
        extractedBodies={name: hashlib.sha256(value.encode()).hexdigest() for name, value in bodies.items()},
        passed=compiled.returncode == 0 and len(results) == len(SCENARIOS) and
            all(row['exitCode'] == 0 for row in results) and stable,
        scope='Exact complete production packet dispatch, owner_raw_exchange, management_exchange, '
            'error-shape, status and runtime receipt validators. Current identity and syscall response '
            'are host fixtures; no typed sync stub, native kernel, SDK artifact or device effect.')
    (out / 'RESULT.json').write_text(json.dumps(result, indent=2) + '\n', encoding='utf-8')
    print('compile', compiled.returncode, compiled.stderr, flush=True)
    for row in results: print(row['output'].strip(), flush=True)
    raise SystemExit(0 if result['passed'] else 1)

if __name__ == '__main__': main()
