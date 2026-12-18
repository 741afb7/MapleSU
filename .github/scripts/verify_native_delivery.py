"""Exercise the full production boot Flow using the freshly built native assets."""
import hashlib
import gzip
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
    family = 'android16-6.12'
    image = 'ghcr.io/ylarod/ddk-min@sha256:' + cloud.IMAGES[family]
    run('pull', ['docker', 'pull', image])
    run('reference-image', ['docker', 'run', '--rm', '--user', f'{os.getuid()}:{os.getgid()}',
        '--network', 'none', '--cap-drop', 'ALL', '--mount', f'type=bind,source={OUT},target=/output',
        '--entrypoint', 'sh', image, '-c',
        f'llvm-objcopy -O binary -R .note -R .note.gnu.build-id -R .comment -S /opt/ddk/kdir/{family}/vmlinux /output/reference.Image'])
    kernel = (OUT / 'reference.Image').read_bytes()
    if kernel[56:60] != b'ARM\x64':
        raise ValueError('DDK kernel extraction has no arm64 header')
    def cpio_archive(entries):
        data = bytearray()
        for name, mode, raw in [*entries, ('TRAILER!!!', 0, b'')]:
            encoded = name.encode() + b'\0'
            fields = [1, mode, 0, 0, 1, 0, len(raw), 0, 0, 0, 0, len(encoded), 0]
            data.extend(b'070701' + b''.join(('%08x' % value).encode() for value in fields) + encoded)
            data.extend(bytes((-len(data)) % 4)); data.extend(raw); data.extend(bytes((-len(data)) % 4))
        return gzip.compress(data, mtime=0)
    stock_ramdisk = cpio_archive([('init', 0o100755, b'stock-init-fixture')])
    header = bytearray(4096)
    header[:8] = b'ANDROID!'
    struct.pack_into('<I', header, 8, len(kernel))
    struct.pack_into('<I', header, 12, len(stock_ramdisk))
    struct.pack_into('<I', header, 20, 1584)
    struct.pack_into('<I', header, 40, 4)
    boot = OUT / 'reference-boot.img'
    boot.write_bytes(header + kernel + bytes((-len(kernel)) % 4096) +
                     stock_ramdisk + bytes((-len(stock_ramdisk)) % 4096))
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
    run('compile-init', ['docker', 'run', '--rm', '--user', f'{os.getuid()}:{os.getgid()}',
        '--network', 'none', '--cap-drop', 'ALL', '--mount', f'type=bind,source={ROOT},target=/source,readonly',
        '--mount', f'type=bind,source={OUT},target=/output', '--entrypoint', 'sh', image, '-c',
        'clang --target=aarch64-linux-gnu -fuse-ld=lld -nostdlib -static -Wl,-e,_start '
        '/source/.github/scripts/qemu_boot_init.S -o /output/init'])
    cpio = bytearray()
    def member(name, mode, raw=b'', major=0, minor=0):
        encoded = name.encode() + b'\0'
        fields = [1, mode, 0, 0, 1, 0, len(raw), 0, 0, major, minor, len(encoded), 0]
        cpio.extend(b'070701' + b''.join(('%08x' % value).encode() for value in fields) + encoded)
        cpio.extend(bytes((-len(cpio)) % 4))
        cpio.extend(raw)
        cpio.extend(bytes((-len(cpio)) % 4))
    member('dev', 0o40755)
    member('dev/console', 0o20600, major=5, minor=1)
    member('init', 0o100755, (OUT / 'init').read_bytes())
    member('TRAILER!!!', 0)
    packed_ramdisk = (OUT / 'flow/candidate.ramdisk').read_bytes()
    ramdisk = gzip.decompress(packed_ramdisk) if packed_ramdisk.startswith(b'\x1f\x8b') else packed_ramdisk
    cursor, bridge, deployment = 0, None, None
    while cursor + 110 <= len(ramdisk):
        if ramdisk[cursor:cursor+6] not in (b'070701', b'070702'):
            raise ValueError('Candidate ramdisk CPIO format differs')
        length = int(ramdisk[cursor+54:cursor+62], 16)
        namesize = int(ramdisk[cursor+94:cursor+102], 16)
        name = ramdisk[cursor+110:cursor+110+namesize-1].decode()
        start = (cursor + 110 + namesize + 3) & -4
        if name == '.maplesu_ultra/bridge.ko':
            bridge = ramdisk[start:start+length]
        elif name == '.maplesu_ultra/deployment':
            deployment = ramdisk[start:start+length]
        cursor = (start + length + 3) & -4
        if name == 'TRAILER!!!':
            break
    if not bridge or not bridge.startswith(b'\x7fELF') or not deployment or len(deployment) != 24:
        raise ValueError('Final boot bridge bytes missing')
    initrd = OUT / 'initramfs.cpio.gz'
    initrd.write_bytes(gzip.compress(cpio, mtime=0))
    patched_initrd = OUT / 'patched-initramfs.cpio.gz'
    trailer = bytes(cpio).rfind(b'070701')
    del cpio[trailer:]
    member('bridge.ko', 0o100600, bridge)
    member('parameters', 0o100600, b'deployment_namespace=' + deployment[8:24])
    member('TRAILER!!!', 0)
    patched_initrd.write_bytes(gzip.compress(cpio, mtime=0))
    for name, target in (('stock', OUT / 'reference.Image'), ('patched', OUT / 'flow/candidate.kernel')):
        command = ['qemu-system-aarch64', '-machine', 'virt,gic-version=3', '-cpu', 'max',
            '-m', '2048', '-smp', '2', '-nographic', '-no-reboot', '-kernel', str(target),
            '-initrd', str(patched_initrd if name == 'patched' else initrd), '-append', 'console=ttyAMA0 earlycon=pl011,0x9000000 '
            'nokaslr rdinit=/init panic=-1']
        with (OUT / ('qemu-' + name + '.log')).open('xb') as log:
            result = subprocess.run(command, stdout=log, stderr=subprocess.STDOUT, timeout=180)
        data = (OUT / ('qemu-' + name + '.log')).read_bytes()
        (OUT / ('qemu-' + name + '.command.json')).write_text(json.dumps(dict(command=command,
            exitCode=result.returncode, initReached=b'MAPLESU_QEMU_INIT_REACHED' in data), indent=2)+'\n')
        if (result.returncode or b'MAPLESU_QEMU_INIT_REACHED' not in data or
                name == 'patched' and b'MAPLESU_QEMU_MODULE_LOADED' not in data):
            print(data[-18000:].decode(errors='replace'))
            raise RuntimeError('Kernel did not reach test init: ' + name)
    report = json.loads((OUT / 'flow/RESULT.json').read_bytes())
    report.update(stockAndPatchedQemuInitReached=True, finalBootBridgeLoadedInQemu=True,
                  finalBootBridgeSha256=hashlib.sha256(bridge).hexdigest(), referenceKind='DDK-vmlinux-objcopy-kernel-in-host-boot-container',
                  ddkImage=image, kernelSha256=hashlib.sha256(kernel).hexdigest(),
                  nativePublication=cloud.identity(BASE / 'NATIVE-PUBLICATION.json'))
    (OUT / 'RESULT.json').write_text(json.dumps(report,indent=2)+'\n')
    print(json.dumps(report,indent=2))


if __name__ == '__main__':
    main()
