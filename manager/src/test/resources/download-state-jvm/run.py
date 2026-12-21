"""Run the production download state owner with real JVM concurrency and flows."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--out', required=True, type=Path)
parser.add_argument('--manager-source', type=Path)
args = parser.parse_args()
here = Path(__file__).resolve().parent
root = here.parents[4]
out = args.out.resolve()
out.mkdir(parents=True, exist_ok=True)
cache = Path(os.environ.get('GRADLE_USER_HOME', Path.home() / '.gradle')) / 'caches/modules-2/files-2.1'


def jar(group, name, version):
    files = sorted((cache / group / name / version).glob('*/*.jar'))
    if not files:
        raise RuntimeError('MISSING_JVM_DEPENDENCY:' + name)
    return str(files[0])


java = str(Path(os.environ['JAVA_HOME']) / 'bin' / ('java.exe' if os.name == 'nt' else 'java')) if os.environ.get('JAVA_HOME') else shutil.which('java')
libs = [jar('org.jetbrains.kotlin', 'kotlin-stdlib', '2.4.20'),
        jar('org.jetbrains', 'annotations', '13.0'),
        jar('org.jetbrains.kotlinx', 'kotlinx-coroutines-core-jvm', '1.11.0')]
compiler = jar('org.jetbrains.kotlin', 'kotlin-compiler-embeddable', '2.4.20')
sources = [args.manager_source or root / 'manager/src/main/java/com/maplesu/core/ui/util/DownloadManager.kt',
           root / 'manager/src/main/java/me/weishu/kernelsu/data/registry/DownloadIntegrity.kt',
           root / 'manager/src/main/java/me/weishu/kernelsu/data/registry/RegistryUrls.kt',
           here / 'DownloadState.kt', *sorted((here / 'fixtures').glob('*.kt'))]
inputs = [*sources, Path(__file__)]
hashes = {str(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in inputs}
classpath = os.pathsep.join(libs)
exe = out / 'download-state.jar'
commands = [('compile', [java, '-Xmx512m', '-cp', os.pathsep.join([compiler, *libs]),
    'org.jetbrains.kotlin.cli.jvm.K2JVMCompiler', '-no-stdlib', '-no-reflect', '-nowarn', '-jvm-target', '17',
    '-classpath', classpath, '-d', str(exe), *map(str, sources)])]
commands += [(case, [java, '-cp', str(exe) + os.pathsep + classpath,
    'com.maplesu.core.ui.util.DownloadStateKt', case]) for case in (
        'provider-release', 'provider-disowned', 'shared-file', 'deferred-failed', 'deferred-completed', 'late-results')]
results = []
for name, argv in commands:
    ran = subprocess.run(argv, capture_output=True, cwd=root, timeout=60)
    log = ran.stdout + ran.stderr
    (out / (name + '.log')).write_bytes(log)
    results.append(dict(case=name, argv=argv, exitCode=ran.returncode))
    print(name, ran.returncode, log.decode(errors='replace')[-3000:], flush=True)
    if name == 'compile' and ran.returncode:
        break
stable = all(hashlib.sha256(Path(p).read_bytes()).hexdigest() == digest for p, digest in hashes.items())
passed = len(results) == len(commands) and stable and all(x['exitCode'] == 0 for x in results)
(out / 'RESULT.json').write_text(json.dumps(dict(passed=passed, sourceInputsStable=stable,
    sourceSha256=hashes, commands=results, deviceAccess=False,
    scope='Production DownloadManager, registry identity/URL rules and coroutines; Android URI, main-handler and Service-start boundaries are fixtures. MediaStore blocking is represented by a handshake.'), indent=2) + '\n', encoding='utf-8')
sys.exit(0 if passed else 1)
