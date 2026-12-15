"""Compile the production boot Service against narrow Android boundary fixtures."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--out', type=Path, required=True)
parser.add_argument('--service-source', type=Path)
args = parser.parse_args()
root = Path(__file__).resolve().parents[5]
fixtures = Path(__file__).resolve().parent
out = args.out.resolve()
out.mkdir(parents=True, exist_ok=True)
cache = Path(os.environ.get('GRADLE_USER_HOME', Path.home() / '.gradle')) / 'caches/modules-2/files-2.1'
def jar(group, artifact, version):
    paths = sorted((cache / group / artifact / version).glob('*/*.jar'))
    if not paths:
        raise RuntimeError('MISSING_JVM_DEPENDENCY:' + artifact)
    return str(paths[0])
java = shutil.which('java')
if os.environ.get('JAVA_HOME'):
    java = str(Path(os.environ['JAVA_HOME']) / 'bin' / ('java.exe' if os.name == 'nt' else 'java'))
libs = [jar('org.jetbrains.kotlin', 'kotlin-stdlib', '2.4.20'),
        jar('org.jetbrains', 'annotations', '13.0'),
        jar('org.jetbrains.kotlinx', 'kotlinx-coroutines-core-jvm', '1.11.0'),
        jar('junit', 'junit', '4.13.2'), jar('org.hamcrest', 'hamcrest-core', '1.3')]
compiler = jar('org.jetbrains.kotlin', 'kotlin-compiler-embeddable', '2.4.20')
sources = [root / ('manager/src/main/java/dev/maplesu/manager/modules/' + name) for name in (
    'LiteModuleBootService.kt', 'LiteModuleBootDispatch.kt', 'LiteModuleModePolicy.kt', 'ModuleBootDeadline.kt')]
if args.service_source:
    sources[0] = args.service_source.resolve()
sources += sorted((fixtures / 'fixtures').glob('*.kt')) + [fixtures / 'Lifecycle.kt']
sources += [root / ('manager/src/test/java/dev/maplesu/manager/modules/' + name) for name in (
    'ModuleBootDeadlineTest.kt', 'ModuleLifecycleRegressionTest.kt')]
inputs = sources + [Path(__file__), root / 'manager/src/main/java/com/maplesu/core/ui/viewmodel/ModuleViewModel.kt']
hashes = {str(path): hashlib.sha256(path.read_bytes()).hexdigest() for path in inputs}
classpath = os.pathsep.join(libs)
exe = out / 'lifecycle.jar'
commands = [('compile', [java, '-Xmx512m', '-cp', os.pathsep.join([compiler, *libs]),
    'org.jetbrains.kotlin.cli.jvm.K2JVMCompiler', '-no-stdlib', '-no-reflect', '-nowarn', '-jvm-target', '17',
    '-classpath', classpath, '-d', str(exe), *map(str, sources)])]
for scenario in ('normal-request', 'deferred-start', 'legacy-notification', 'cold-start', 'restart-before-destroy', 'request-before-destroy', 'active-duplicate',
                 'mode-changed', 'preparation-failure-retry', 'cancellation', 'deadline'):
    commands.append((scenario, [java, '-cp', str(exe) + os.pathsep + classpath,
        'dev.maplesu.manager.modules.LifecycleKt', scenario]))
commands.append(('existing-regressions', [java, '-cp', str(exe) + os.pathsep + classpath,
    'org.junit.runner.JUnitCore', 'dev.maplesu.manager.modules.ModuleBootDeadlineTest',
    'dev.maplesu.manager.modules.ModuleLifecycleRegressionTest']))
results = []
for label, command in commands:
    done = subprocess.run(command, cwd=root / 'manager', capture_output=True, timeout=60)
    (out / (label + '.log')).write_bytes(done.stdout + done.stderr)
    results.append(dict(label=label, exitCode=done.returncode, argv=command))
    print(label, done.returncode)
    print((done.stdout + done.stderr).decode('utf8', errors='replace')[-4000:])
    if label == 'compile' and done.returncode:
        break
stable = all(hashlib.sha256(Path(path).read_bytes()).hexdigest() == value for path, value in hashes.items())
passed = len(results) == len(commands) and stable and all(row['exitCode'] == 0 for row in results)
(out / 'RESULT.json').write_text(json.dumps(dict(passed=passed, sourceInputsStable=stable,
    scope='Production Service/dispatch/deadline, real JVM workers; Android foreground/lifecycle and root/module effects are explicit boundary fixtures.',
    sourceSha256=hashes, commands=results, deviceAccess=False), indent=2) + '\n', encoding='utf8')
sys.exit(0 if passed else 1)
