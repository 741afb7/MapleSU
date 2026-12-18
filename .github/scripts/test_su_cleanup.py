"""Fault-inject actual factory upload/start and management abort/revoke bodies."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[2]
KERNEL = ROOT / 'runtime/ultra/identity/kernel'


def body(text, signature):
    begin = text.index(signature)
    at = text.index('{', begin) + 1
    depth = 1
    while depth:
        depth += (text[at] == '{') - (text[at] == '}')
        at += 1
    return text[begin:at]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=False)
    paths = [KERNEL / 'manager_su_runtime_factory.c', KERNEL / 'manager_management.c',
             Path(__file__).with_name('su_cleanup_fixture.cpp')]
    before = {str(p.relative_to(ROOT)): hashlib.sha256(p.read_bytes()).hexdigest() for p in paths}
    factory, management, fixture = [p.read_text(encoding='utf-8') for p in paths]
    selections = {
        '// MANAGEMENT_REVOKE': body(management, 'int msu_runtime_service_revoke('),
        '// MANAGEMENT_ABORT': body(management, 'int msu_runtime_service_abort_unexposed('),
        '// FACTORY_UPLOAD': body(factory, 'static int upload_entries('),
        '// FACTORY_START': body(factory, 'static int msu_su_runtime_start(bool resume)\n{'),
    }
    if 'static int drain_entries(' in factory:
        selections['// FACTORY_DRAIN'] = body(factory, 'static int drain_entries(')
    else:
        selections['// FACTORY_DRAIN'] = ''
    for marker, code in selections.items():
        assert fixture.count(marker) == 1, marker
        fixture = fixture.replace(marker, code)
    generated = args.out / 'fixture.cpp'
    generated.write_text(fixture, encoding='utf-8')
    binary = args.out / 'cleanup'
    command = ['g++', '-std=c++20', '-O1', '-g', '-Wall', '-Wextra', '-Werror',
               '-Wno-unused-parameter', '-Wno-unused-variable', '-Wno-unused-function',
               '-I' + str(ROOT / 'runtime/ultra/authorization'), str(generated), '-o', str(binary)]
    compile_result = subprocess.run(command, capture_output=True)
    (args.out / 'compile.log').write_bytes(compile_result.stdout + compile_result.stderr)
    print((compile_result.stdout + compile_result.stderr).decode(errors='replace'))
    result = subprocess.run([str(binary)], capture_output=True) if not compile_result.returncode else None
    if result:
        (args.out / 'run.log').write_bytes(result.stdout + result.stderr)
        print((result.stdout + result.stderr).decode(errors='replace'))
    unchanged = all(hashlib.sha256((ROOT / p).read_bytes()).hexdigest() == digest for p, digest in before.items())
    receipt = dict(passed=unchanged and result is not None and result.returncode == 0,
        compileExit=compile_result.returncode, exitCode=result.returncode if result else None,
        inputs=before, inputsUnchanged=unchanged, compileCommand=command,
        scope='Actual factory upload/start and management abort/revoke; deterministic kernel I/O/workqueue fixtures')
    (args.out / 'RESULT.json').write_text(json.dumps(receipt, indent=2)+'\n')
    return 0 if receipt['passed'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
