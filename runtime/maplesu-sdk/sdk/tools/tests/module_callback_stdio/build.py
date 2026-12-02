"""Build a real Bionic fork regression using the current production redirector.

This only builds an arm64 executable. Device execution belongs to the caller.
"""
import argparse
import datetime
import hashlib
import json
from pathlib import Path
import subprocess

HERE = Path(__file__).resolve().parent
SDK = HERE.parents[2]
SOURCE = SDK / 'src/maplesu/module/callback.cpp'
NDK = Path(r'D:\Maple_Env\Android\Sdk\ndk\26.1.10909125\toolchains\llvm\prebuilt\windows-x86_64')


def identity(path):
    data = path.read_bytes()
    return {'path': str(path), 'bytes': len(data), 'sha256': hashlib.sha256(data).hexdigest()}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=False)
    inputs = [identity(path) for path in [SOURCE, HERE / 'fork_test.cpp', Path(__file__)]]
    source = SOURCE.read_text(encoding='utf-8')
    start = source.index('class RedirectStdToFile {')
    end = source.index('\nnamespace random_utils {', start)
    (out / 'production_redirect.inc').write_text(source[start:end], encoding='utf-8')
    executable = out / 'callback-stdio-fork-test'
    command = [str(NDK / 'bin/clang++.exe'), '--target=aarch64-linux-android29',
               '--sysroot=' + str(NDK / 'sysroot'), '-std=c++20', '-O1', '-g',
               '-Wall', '-Wextra', '-Werror', '-fno-rtti', '-static-libstdc++',
               '-I' + str(out), str(HERE / 'fork_test.cpp'), '-o', str(executable)]
    done = subprocess.run(command, capture_output=True, timeout=120)
    (out / 'compile.stdout').write_bytes(done.stdout)
    (out / 'compile.stderr').write_bytes(done.stderr)
    report = {'schema': 'maplesu-callback-stdio-fork-build/1',
              'utc': datetime.datetime.now(datetime.timezone.utc).isoformat(),
              'command': command, 'inputs': inputs, 'exitCode': done.returncode,
              'productionClassExtractedWithoutEdits': True,
              'inputsStable': inputs == [identity(Path(row['path'])) for row in inputs],
              'deviceOperations': 0, 'productionWrites': 0,
              'qualification': 'NDK compilation only; execute on Bionic for fork/FILE lock behavior.'}
    if done.returncode == 0:
        report['executable'] = identity(executable)
    (out / 'BUILD-RESULT.json').write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(report, indent=2))
    return done.returncode or (0 if report['inputsStable'] else 1)


if __name__ == '__main__':
    raise SystemExit(main())
