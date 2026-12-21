"""Execute complete production JNI methods in a real JVM, with deterministic Linux cleanup failure seams."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--out', type=Path, required=True)
parser.add_argument('--source', type=Path)
args = parser.parse_args()
root = Path(__file__).resolve().parents[2]
out = args.out.resolve()
out.mkdir(parents=True, exist_ok=True)
source = args.source or root / 'manager/src/main/cpp/maplesu_su.c'
fixtures = root / 'runtime/tests/native-su-jvm'
java_home = Path(os.environ['JAVA_HOME'])
inputs = [source, Path(__file__), *sorted(fixtures.glob('*'))]
hashes = {str(path): hashlib.sha256(path.read_bytes()).hexdigest() for path in inputs}
(out / 'production.c').write_bytes(source.read_bytes())
library = out / 'libnative-su-fixture.so'
classes = out / 'classes'
classes.mkdir(exist_ok=True)
commands = [('compile-native', ['cc', '-std=gnu11', '-O1', '-g', '-Wall', '-Wextra', '-Werror',
    '-shared', '-fPIC', '-pthread', '-I' + str(java_home / 'include'), '-I' + str(java_home / 'include/linux'),
    '-I' + str(out), str(fixtures / 'cleanup_fixture.c'), '-o', str(library)]),
    ('compile-java', [str(java_home / 'bin/javac'), '-d', str(classes), *map(str, sorted(fixtures.glob('*.java')))])]
commands += [(case, [str(java_home / 'bin/java'), '-cp', str(classes),
    'dev.maplesu.manager.runtime.CleanupTest', str(library), case]) for case in (
        'normal', 'echild', 'wait-error', 'fallback', 'attr-failure', 'detach-failure',
        'threaded', 'kill-failure', 'concurrent-admission', 'fork-failure', 'pipe-failure')]
results = []
for case, argv in commands:
    ran = subprocess.run(argv, capture_output=True, timeout=60)
    log = ran.stdout + ran.stderr
    (out / (case + '.log')).write_bytes(log)
    results.append(dict(case=case, argv=argv, exitCode=ran.returncode))
    print(case, ran.returncode, log.decode(errors='replace')[-4500:], flush=True)
    if case.startswith('compile-') and ran.returncode:
        break
stable = all(hashlib.sha256(Path(path).read_bytes()).hexdigest() == digest for path, digest in hashes.items())
passed = len(results) == len(commands) and stable and all(not row['exitCode'] for row in results)
(out / 'RESULT.json').write_text(json.dumps(dict(passed=passed, sourceSha256=hashes,
    sourceInputsStable=stable, commands=results, deviceAccess=False,
    scope='Complete production JNI translation unit invoked through real Java/JNI and Bundle marshalling. Normal fork/exec/output and zero-token rejection run on Linux; kernel prctl and timeout/wait/thread failures are explicit OS fixtures.'), indent=2) + '\n', encoding='utf-8')
sys.exit(0 if passed else 1)
