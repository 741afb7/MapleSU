"""Compile the actual product generator and exercise OEM payload selection plus strict BTF data imports."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'tools/specgen'))
from specgen import product


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    graph = subprocess.run([sys.executable, str(ROOT / 'scripts/tests/test-claim-work-layout-graph.py'), '-v'],
        capture_output=True, text=True, encoding='utf-8', errors='replace')
    (out / 'graph.log').write_text(graph.stdout + graph.stderr, encoding='utf-8')
    if graph.returncode:
        print(graph.stdout + graph.stderr)
        return graph.returncode
    product.HOST_CACHE = out / 'product-cache'
    java, host, dependencies = product._host_runtime()
    compiler = product.cached_jar('org.jetbrains.kotlin', 'kotlin-compiler-embeddable', '2.4.20')
    jars = [product.cached_jar(*item) for item in [('junit', 'junit', '4.13.2'),
        ('org.hamcrest', 'hamcrest-core', '1.3'), ('org.jetbrains.kotlinx', 'kotlinx-coroutines-core-jvm', '1.11.0')]]
    classpath = os.pathsep.join([str(host), dependencies, *map(str, jars)])
    sources = [ROOT / 'manager/src/test/java/dev/maplesu/manager/ultrakernel' / name for name in
               ('UltraKernelClaimLayoutVariantTest.kt', 'UltraKernelBtfDataObjectTest.kt')]
    jar = out / 'tests.jar'
    commands = [[java, '-Xmx768m', '-cp', str(compiler) + os.pathsep + classpath,
        'org.jetbrains.kotlin.cli.jvm.K2JVMCompiler', *product.JVM_FLAGS, '-Xfriend-paths=' + str(host),
        '-classpath', classpath, '-d', str(jar), *map(str, sources)],
        [java, '-Dfile.encoding=UTF-8', '-cp', str(jar) + os.pathsep + classpath, 'org.junit.runner.JUnitCore',
         'dev.maplesu.manager.ultrakernel.UltraKernelClaimLayoutVariantTest',
         'dev.maplesu.manager.ultrakernel.UltraKernelBtfDataObjectTest']]
    for index, command in enumerate(commands):
        result = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=180)
        log = result.stdout + result.stderr
        (out / ('compile.log' if index == 0 else 'regression.log')).write_text(log, encoding='utf-8')
        print(log)
        if result.returncode:
            break
    (out / 'verification.json').write_text(json.dumps(dict(passed=result.returncode == 0,
        exitCode=result.returncode, graphTests=26, deviceAccess=False,
        hostProduct=str(host), commands=commands,
        sourceSha256={p.relative_to(ROOT).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() for p in sources}), indent=2) + '\n', encoding='utf-8')
    return result.returncode


if __name__ == '__main__':
    raise SystemExit(main())
