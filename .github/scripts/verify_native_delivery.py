"""Exercise the full production boot Flow using the freshly built native assets."""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
BASE = ROOT / '.build/ultra-native-cloud'
OUT = ROOT / '.build/native-delivery-regression'


def run(name, command):
    with (OUT / (name + '.log')).open('xb') as log:
        result = subprocess.run(list(map(str, command)), cwd=ROOT, stdout=log, stderr=subprocess.STDOUT)
    (OUT / (name + '.command.json')).write_text(json.dumps(dict(command=list(map(str, command)), exitCode=result.returncode), indent=2)+'\n')
    if result.returncode:
        print((OUT / (name + '.log')).read_text(errors='replace')[-16000:])
        raise RuntimeError(name + ' failed: ' + str(result.returncode))


def main():
    OUT.mkdir(parents=True, exist_ok=False)
    spec = importlib.util.spec_from_file_location('native_cloud', Path(__file__).with_name('ultra_native_cloud.py'))
    cloud = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cloud)
    family = 'android14-6.1'
    image = 'ghcr.io/ylarod/ddk-min@sha256:' + cloud.IMAGES[family]
    run('pull', ['docker', 'pull', image])
    run('reference-image', ['docker', 'run', '--rm', '--user', f'{os.getuid()}:{os.getgid()}',
        '--network', 'none', '--cap-drop', 'ALL', '--mount', f'type=bind,source={OUT},target=/output',
        '--entrypoint', 'sh', image, '-c',
        f'llvm-objcopy -O binary -R .note -R .note.gnu.build-id -R .comment -S /opt/ddk/kdir/{family}/vmlinux /output/reference.Image'])
    kernel = (OUT / 'reference.Image').read_bytes()
    if kernel[56:60] != b'ARM\x64':
        raise ValueError('DDK kernel extraction has no arm64 header')
    header = bytearray(4096)
    header[:8] = b'ANDROID!'
    struct.pack_into('<I', header, 8, len(kernel))
    struct.pack_into('<I', header, 20, 1584)
    struct.pack_into('<I', header, 40, 4)
    boot = OUT / 'reference-boot.img'
    boot.write_bytes(header + kernel + bytes((-len(kernel)) % 4096))
    assets = BASE / 'assets'
    shutil.copytree(BASE / 'catalog', assets / 'ultra-init-bridge')
    sys.path.insert(0, str(ROOT / 'tools/specgen'))
    from specgen import product
    product.HOST_CACHE = OUT / 'host-cache'
    java, host, dependencies = product._host_runtime()
    compiler = product.cached_jar('org.jetbrains.kotlin', 'kotlin-compiler-embeddable', '2.4.20')
    coroutines = product.cached_jar('org.jetbrains.kotlinx', 'kotlinx-coroutines-core-jvm', '1.11.0')
    cp = str(host) + os.pathsep + dependencies
    jar = OUT / 'full-boot.jar'
    run('compile', [java, '-Xmx768m', '-cp', os.pathsep.join([str(compiler), str(coroutines), cp]),
        'org.jetbrains.kotlin.cli.jvm.K2JVMCompiler', *product.JVM_FLAGS,
        '-Xfriend-paths=' + str(host), '-classpath', cp, '-d', jar,
        Path(__file__).with_name('FullBootDelivery.kt')])
    run('full-boot', [java, '-Xmx1400m', '-cp', str(jar) + os.pathsep + cp,
        'dev.maplesu.manager.ultrakernel.FullBootDeliveryKt', boot, assets, OUT / 'flow'])
    report = json.loads((OUT / 'flow/RESULT.json').read_bytes())
    report.update(referenceKind='DDK-vmlinux-objcopy-kernel-in-host-boot-container',
                  ddkImage=image, kernelSha256=hashlib.sha256(kernel).hexdigest(),
                  nativePublication=cloud.identity(BASE / 'NATIVE-PUBLICATION.json'))
    (OUT / 'RESULT.json').write_text(json.dumps(report,indent=2)+'\n')
    print(json.dumps(report,indent=2))


if __name__ == '__main__':
    main()
