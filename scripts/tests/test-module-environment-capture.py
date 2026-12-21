"""Compile the full production capture and storage scope, then exercise real fork and bounded OS-failure cases."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--out', type=Path, required=True)
parser.add_argument('--source', type=Path)
args = parser.parse_args()
root = Path(__file__).resolve().parents[2]
out = args.out.resolve()
out.mkdir(parents=True, exist_ok=True)
sources = {
    'capture': args.source or root / 'runtime/ultra/bridge/module_environment_capture.cpp',
    'worker': root / 'runtime/maplesu-sdk/sdk/include/maplesu_storage_worker_private.h',
    'environment': root / 'runtime/maplesu-sdk/sdk/include/maplesu_module_environment_private.h',
    'task_environment': root / 'runtime/src/module_task_environment.h',
}
fixture = root / 'runtime/tests/module_environment_capture_fixture.cpp'
inputs = [*sources.values(), fixture, Path(__file__)]
hashes = {str(path): hashlib.sha256(path.read_bytes()).hexdigest() for path in inputs}
for name, path in sources.items():
    # Keep complete production definitions. Their project includes are replaced
    # by the fixture's explicit SDK/kernel boundary, not by copied algorithms.
    text = re.sub(r'^\s*#(?:include|pragma once)[^\n]*\n', '', path.read_text(encoding='utf-8'), flags=re.MULTILINE)
    (out / (name + '.inc')).write_text(text, encoding='utf-8')
exe = out / 'capture-test'
command = ['c++', '-std=c++17', '-O1', '-g', '-UNDEBUG', '-Wall', '-Wextra', '-Werror',
           '-pthread', '-I' + str(out), str(fixture), '-o', str(exe)]
built = subprocess.run(command, capture_output=True, timeout=60)
(out / 'compile.log').write_bytes(built.stdout + built.stderr)
print('compile', built.returncode, (built.stdout + built.stderr).decode(errors='replace')[-6000:], flush=True)
cases = []
if built.returncode == 0:
    for case in ('normal', 'hotload', 'receive-eintr', 'wait-eintr', 'admission-error', 'auth-error',
                 'root-error', 'capture-error', 'cleanup-error', 'primary-cleanup-error',
                 'pipe-error', 'fork-error', 'receive-timeout-reaped', 'bad-frame', 'frame-error',
                 'child-exit', 'wait-first-echild', 'wait-second-echild', 'wait-first-eio',
                 'wait-second-eio', 'kill-error', 'budget-fallback', 'budget-thread'):
        directory = out / case
        directory.mkdir(exist_ok=True)
        mode = 'invalid' if case in ('capture-error', 'primary-cleanup-error') else 'hotload' if case == 'hotload' else 'boot'
        (directory / 'install.mode').write_text(mode, encoding='ascii')
        argv = [str(exe), case, str(directory)]
        ran = subprocess.run(argv, capture_output=True, timeout=12)
        log = ran.stdout + ran.stderr
        (out / (case + '.log')).write_bytes(log)
        cases.append(dict(case=case, argv=argv, exitCode=ran.returncode))
        print(case, ran.returncode, log.decode(errors='replace').strip(), flush=True)
stable = all(hashlib.sha256(Path(path).read_bytes()).hexdigest() == digest for path, digest in hashes.items())
passed = not built.returncode and len(cases) == 23 and stable and all(not row['exitCode'] for row in cases)
(out / 'RESULT.json').write_text(json.dumps(dict(passed=passed, compileExit=built.returncode,
    compileCommand=command, sourceSha256=hashes, sourceInputsStable=stable, cases=cases,
    scope='Full production capture, WorkerScope, install.mode filesystem reads and final environment parser. Normal cases fork real Linux children. SDK authority/kernel compatibility and fault/timeout OS calls are explicit fixtures; no Android device acceptance.'), indent=2) + '\n', encoding='utf-8')
sys.exit(0 if passed else 1)
