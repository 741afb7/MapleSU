"""Replay Manager-generated raw exec entry through native factory and executable SU gate."""
import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'tools/specgen'))
from specgen import product


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--compiler', type=Path, required=True)
    args = parser.parse_args()
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=False)
    product.HOST_CACHE = out.parent / 'product-cache'
    java, host, dependencies = product._host_runtime()
    compiler = product.cached_jar('org.jetbrains.kotlin', 'kotlin-compiler-embeddable', '2.4.20')
    coroutines = product.cached_jar('org.jetbrains.kotlinx', 'kotlinx-coroutines-core-jvm', '1.11.0')
    source = ROOT / 'scripts/fixtures/su-gate-chain/Carrier.kt'
    image_path = ROOT / 'native-inputs/kernels/android14-6.1-71c55acc/Image'
    gate_test = ROOT / 'runtime/ultra/identity/kernel/tests/test_su_gate_null_path.py'
    native_test = ROOT / 'runtime/maplesu-sdk/sdk/tests/run_su_gate_entry_test.py'
    inputs = [source, image_path, gate_test, native_test, Path(__file__),
              ROOT / 'runtime/ultra/identity/kernel/manager_su_gate.c',
              ROOT / 'runtime/ultra/identity/kernel/manager_su_runtime_factory.c']
    before = {str(path.relative_to(ROOT)): hashlib.sha256(path.read_bytes()).hexdigest() for path in inputs}
    cp = str(host) + os.pathsep + dependencies
    jar, patched = out / 'carrier.jar', out / 'Image'
    commands = [
        [java, '-Xmx512m', '-cp', os.pathsep.join([str(compiler), str(coroutines), cp]),
         'org.jetbrains.kotlin.cli.jvm.K2JVMCompiler', *product.JVM_FLAGS,
         '-Xfriend-paths=' + str(host), '-classpath', cp, '-d', str(jar), str(source)],
        [java, '-Xmx768m', '-cp', str(jar) + os.pathsep + cp,
         'dev.maplesu.manager.ultrakernel.CarrierKt', str(image_path), str(patched), str(out / 'entry.txt')],
        [sys.executable, str(native_test), '--compiler', str(args.compiler), '--out', str(out / 'entries'),
         '--image', str(patched)],
    ]
    executions = []
    environment = dict(os.environ)
    environment['PATH'] = str(args.compiler.resolve().parent) + os.pathsep + environment.get('PATH', '')
    for index, command in enumerate(commands):
        result = subprocess.run(command, cwd=ROOT, env=environment, capture_output=True, timeout=180)
        (out / f'step-{index}.log').write_bytes(result.stdout + result.stderr)
        print((result.stdout + result.stderr).decode('utf-8', errors='replace'), flush=True)
        executions.append(dict(command=command, exitCode=result.returncode))
        if result.returncode:
            raise RuntimeError('Carrier/native entry regression failed; see ' + str(out))

    spec = importlib.util.spec_from_file_location('native_gate', gate_test)
    gate = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(gate)
    os.environ['MAPLESU_HOST_CC'] = str(args.compiler.resolve())
    image, original = patched.read_bytes(), image_path.read_bytes()
    entry = int((out / 'entry.txt').read_text())
    instruction = struct.unpack_from('<I', image, entry)[0]
    source_instruction = struct.unpack_from('<I', original, entry)[0]
    image_base = 0x4000000

    class CarrierGateTest(gate.NativeGateTest):
        def test_generated_raw_carrier_continues_to_native_frame_once(self):
            self.assertEqual(source_instruction & 0xffc07fff, 0xa9807bfd)
            frame = (source_instruction >> 15) & 127
            stack_bytes = -(frame - 128 if frame & 64 else frame) * 8
            for denied, early in ((True, False), (False, False), (False, True)):
                with self.subTest(denied=denied, early=early):
                    calls, resumed, _ = self.replay(None, 0, denied=denied, early=early,
                        prefix=0xd503233f, instruction=instruction, prologue_bytes=stack_bytes,
                        entry=image_base + entry, continuation=image_base + entry + 4,
                        carrier=(image_base, image, source_instruction))
                    self.assertEqual(bool(resumed), not early)
                    self.assertEqual(calls, [gate.ENTER] if denied else [gate.ENTER, gate.PAYLOAD, gate.LEAVE])

    suite = unittest.TestSuite([CarrierGateTest('test_generated_raw_carrier_continues_to_native_frame_once')])
    with (out / 'execute.log').open('w', encoding='utf-8') as log:
        result = unittest.TextTestRunner(stream=log, verbosity=2).run(suite)
    unchanged = all(hashlib.sha256((ROOT / name).read_bytes()).hexdigest() == value for name, value in before.items())
    receipt = dict(passed=result.wasSuccessful() and unchanged, entry=entry,
        instruction=hex(instruction), originalInstruction=hex(source_instruction),
        generatedImageSha256=hashlib.sha256(image).hexdigest(), inputs=before,
        inputsUnchanged=unchanged, executions=executions,
        scope='Production raw recipe, actual create_entries and executable native SU gate; '
              'original NULL exec continuation; publication callbacks are fixtures; no resident allocation or device execution')
    (out / 'RESULT.json').write_text(json.dumps(receipt, indent=2) + '\n', encoding='utf-8')
    print((out / 'execute.log').read_text(encoding='utf-8'))
    return 0 if receipt['passed'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
