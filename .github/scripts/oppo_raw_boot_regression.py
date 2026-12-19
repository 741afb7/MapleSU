"""Replay an identity-pinned boot fixture through the actual production raw-kernel generator."""
import argparse
import gzip
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]



def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--fixture', type=Path, required=True)
    parser.add_argument('--fixture-id', default='oppo-pad5pro-20261218')
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=False)
    identity = json.loads((ROOT / ".github/boot-regression-inputs.json").read_bytes())[args.fixture_id]
    boot_sha = identity["image"]["sha256"]
    packed = args.fixture.read_bytes()
    if len(packed) != identity["bytes"] or hashlib.sha256(packed).hexdigest() != identity["sha256"]:
        raise ValueError('OPPO_BOOT_COMPRESSED_INPUT_CHANGED')
    raw = gzip.decompress(packed)
    if len(raw) != identity["image"]["bytes"] or hashlib.sha256(raw).hexdigest() != boot_sha:
        raise ValueError('OPPO_BOOT_INPUT_CHANGED')
    boot = out / 'input-boot.img'
    boot.write_bytes(raw)
    sys.path.insert(0, str(ROOT / 'tools/specgen'))
    from specgen import product
    product.HOST_CACHE = out / 'host-cache'
    from specgen.bootimg import kernel as decode_kernel
    target = decode_kernel(boot)
    start = target.find(b'IKCFG_ST')
    if start < 0:
        raise ValueError('OPPO_BOOT_COMPILED_CONFIG_MISSING')
    stop = target.index(b'IKCFG_ED', start)
    config = gzip.decompress(target[start + 8:stop]).decode()
    facts = {key: key + '=y' in config for key in ['CONFIG_CFI_CLANG', 'CONFIG_ARM64_PTR_AUTH',
        'CONFIG_ARM64_PTR_AUTH_KERNEL', 'CONFIG_ARM64_BTI_KERNEL', 'CONFIG_LTO_NONE']}
    (out / 'TARGET-CONFIG.json').write_text(json.dumps(facts, indent=2) + '\n')
    print('Actual input embedded configuration:', facts, flush=True)
    del target
    java, host, dependencies = product._host_runtime()
    compiler = product.cached_jar('org.jetbrains.kotlin', 'kotlin-compiler-embeddable', '2.4.20')
    coroutines = product.cached_jar('org.jetbrains.kotlinx', 'kotlinx-coroutines-core-jvm', '1.11.0')
    cp = str(host) + os.pathsep + dependencies
    jar = out / 'fragment-tests.jar'
    subprocess.run([java, '-Xmx768m', '-cp', os.pathsep.join([str(compiler), str(coroutines), cp]),
                    'org.jetbrains.kotlin.cli.jvm.K2JVMCompiler', *product.JVM_FLAGS,
                    '-Xfriend-paths=' + str(host), '-classpath', cp, '-d', str(jar),
                    str(Path(__file__).with_name('FragmentedSupportTest.kt')),
                    str(Path(__file__).with_name('RawBootRecoveryTest.kt'))], check=True)
    subprocess.run([java, '-Xmx768m', '-cp', str(jar) + os.pathsep + cp,
                    'dev.maplesu.manager.ultrakernel.FragmentedSupportTestKt',
                    'manager/src/main/assets', str(out / 'fragment-tests')], check=True)
    subprocess.run([sys.executable, str(Path(__file__).with_name('fragmented_support_emulation.py')),
                    str(out / 'fragment-tests')], check=True)
    command = [sys.executable, 'tools/specgen/make_spec.py', '--boot', str(boot),
               '--assets', 'manager/src/main/assets', '--out', str(out / 'patch.spec'),
               '--receipt', str(out / 'production.json'), '--patched-kernel', str(out / 'candidate.Image'),
               '--patched-boot', str(out / 'candidate-boot.img')]
    result = subprocess.run(command, cwd=ROOT, capture_output=True, text=True)
    (out / 'PROCESS.log').write_text(result.stdout + result.stderr)
    receipt = dict(schema='maplesu-oppo-raw-boot-regression/1', command=command, exitCode=result.returncode,
                   sourceCommit=subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip(),
                   fixtureId=args.fixture_id, inputSha256=boot_sha, inputUnchanged=hashlib.sha256(boot.read_bytes()).hexdigest() == boot_sha,
                   productionGenerator=True, usesResidentKo=False, deviceExecuted=False)
    (out / 'RECEIPT.json').write_text(json.dumps(receipt, indent=2) + '\n')
    if result.returncode == 0:
        subprocess.run([java, '-Xmx1400m', '-cp', str(jar) + os.pathsep + cp,
                        'dev.maplesu.manager.ultrakernel.RawBootRecoveryTestKt', str(boot),
                        str(out / 'candidate-boot.img'), 'manager/src/main/assets', str(out / 'recovery-check')], check=True)
    boot.unlink()
    print(result.stdout + result.stderr)
    return result.returncode


if __name__ == '__main__':
    raise SystemExit(main())
