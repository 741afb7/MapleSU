"""Execute the production native gate for NULL and valid syscall path arguments."""
import ctypes
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest

from unicorn import Uc, UC_ARCH_ARM64, UC_MODE_ARM, UC_HOOK_CODE
from unicorn import arm64_const as R

ROOT = Path(__file__).resolve().parents[5]
KERNEL = ROOT / 'runtime/ultra/identity/kernel'
REGS = [getattr(R, 'UC_ARM64_REG_X' + str(i)) for i in range(31)]
BASE, ENTER, LEAVE, PAYLOAD = 0x100000, 0x110000, 0x111000, 0x112000
RESUME, RETURN, FRAME, STACK = 0x120004, 0x130000, 0x200000, 0x310000
MASK = (1 << 64) - 1


class Control(ctypes.Structure):
    _fields_ = [(name, ctypes.c_uint64) for name in (
        'publication_id', 'enter_function', 'leave_function', 'payload_entry',
        'entry_address', 'resume_address')] + [(name, ctypes.c_uint32) for name in (
            'schema', 'length', 'epoch', 'reserved')]


class NativeGateTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        compiler = os.environ.get('MAPLESU_HOST_CC') or shutil.which('cc') or shutil.which('clang')
        if not compiler:
            raise RuntimeError('Set MAPLESU_HOST_CC to an available host C compiler')
        cls.directory = tempfile.TemporaryDirectory(prefix='su-gate-null-')
        folder = Path(cls.directory.name)
        strip = lambda text: re.sub(r'^#include[^\n]*\n', '', text, flags=re.MULTILINE)
        source = (KERNEL / 'manager_su_gate.c').read_text()
        translation = ('#include <stdint.h>\n#include <stdbool.h>\n#include <errno.h>\n'
                       '#include <string.h>\n#include "request_protocol.h"\n'
                       'typedef uint32_t u32; typedef uint64_t u64; typedef int64_t s64;\n')
        translation += strip((KERNEL / 'manager_su_gate.h').read_text()) + '\n' + strip(source)
        host = folder / 'gate.c'
        host.write_text(translation)
        library = folder / ('gate.dll' if os.name == 'nt' else 'gate.so')
        command = [compiler, '-std=c11', '-O1', '-Wall', '-Wextra', '-Werror', '-shared',
                   '-I' + str(ROOT / 'runtime/ultra/authorization'), str(host), '-o', str(library)]
        command += ['-Wl,--export-all-symbols'] if os.name == 'nt' else ['-fPIC']
        environment = dict(os.environ)
        environment['PATH'] = str(Path(compiler).parent) + os.pathsep + environment.get('PATH', '')
        subprocess.run(command, check=True, env=environment, capture_output=True)
        cls.library = ctypes.CDLL(str(library))
        cls.has_path_gate = 'int msu_su_syscall_gate_build(' in source

    @classmethod
    def tearDownClass(cls):
        if os.name == 'nt':
            import _ctypes
            _ctypes.FreeLibrary(cls.library._handle)
        cls.directory.cleanup()

    def generate(self, path_register, prefix=0, instruction=0xd503201f):
        words = (ctypes.c_uint32 * 256)()
        written = ctypes.c_uint32()
        control = Control(73, ENTER, LEAVE, PAYLOAD, RESUME - 4, RESUME, 1, 64, 8, 0)
        function = self.library.msu_su_gate_build
        args = [words, 1024, ctypes.c_uint64(BASE), ctypes.byref(control), instruction, prefix]
        # The baseline deliberately executes the old production gate, so the
        # NULL assertion fails on the actual expensive path before the fix.
        if path_register is not None and self.has_path_gate:
            function = self.library.msu_su_syscall_gate_build
            args.append(path_register)
        error = function(*args, ctypes.byref(written))
        self.assertEqual(error, 0)
        return bytes(words)[:written.value]

    def replay(self, path_register, path, *, denied=False, early=False, prefix=0,
               instruction=0xd503201f, prologue_bytes=0, original_result=-22):
        code = self.generate(path_register, prefix, instruction)
        machine = Uc(UC_ARCH_ARM64, UC_MODE_ARM)
        machine.mem_map(BASE, 0x40000)
        machine.mem_map(FRAME, 0x1000)
        machine.mem_map(STACK - 0x10000, 0x20000)
        machine.mem_write(BASE, code)
        machine.mem_write(PAYLOAD, b'\xc0\x03\x5f\xd6')
        arguments = [0xffffffffffffffff, path, 0xffffffffffffffff, 0, 0, 0, 0, 0]
        if path_register is not None:
            arguments[path_register] = path
        frame = b''.join(value.to_bytes(8, 'little') for value in arguments) + bytes(256)
        machine.mem_write(FRAME, frame)
        initial = [0x70000000 + index * 0x1001 for index in range(31)]
        initial[0], initial[30] = FRAME, RETURN
        for register, value in zip(REGS, initial):
            machine.reg_write(register, value)
        machine.reg_write(R.UC_ARM64_REG_SP, STACK)
        machine.reg_write(R.UC_ARM64_REG_NZCV, 0xa0000000)
        calls = []
        resumed = []

        def clobber():
            for index in range(19):
                machine.reg_write(REGS[index], 0xbad00000 + index)
            machine.reg_write(R.UC_ARM64_REG_NZCV, 0x60000000)

        def hook(uc, address, size, user):
            if address in (ENTER, LEAVE, PAYLOAD):
                calls.append(address)
                link = uc.reg_read(REGS[30])
                if address == ENTER:
                    self.assertEqual(uc.reg_read(REGS[0]), 73)
                    clobber()
                    uc.reg_write(REGS[0], 0 if denied else PAYLOAD)
                elif address == PAYLOAD:
                    saved = uc.reg_read(REGS[0])
                    self.assertEqual(saved, STACK - 256)
                    if early:
                        uc.mem_write(saved, (MASK - 12).to_bytes(8, 'little'))
                    clobber()
                    uc.reg_write(REGS[0], int(early))
                else:
                    self.assertEqual(uc.reg_read(REGS[0]), 73)
                    clobber()
                uc.reg_write(R.UC_ARM64_REG_PC, link)
            elif address == RESUME:
                resumed.extend(uc.reg_read(register) for register in REGS)
                self.assertEqual(resumed, initial)
                self.assertEqual(uc.reg_read(R.UC_ARM64_REG_SP), STACK - prologue_bytes)
                self.assertEqual(uc.reg_read(R.UC_ARM64_REG_NZCV), 0xa0000000)
                if instruction == 0xa9bf7bfd:  # Original stp x29,x30,[sp,#-16]!.
                    stored = uc.mem_read(STACK - 16, 16)
                    self.assertEqual(stored, b''.join(value.to_bytes(8, 'little') for value in initial[29:31]))
                uc.reg_write(R.UC_ARM64_REG_SP, STACK)  # Rest of the original syscall fixture.
                uc.reg_write(REGS[0], original_result & MASK)
                uc.reg_write(R.UC_ARM64_REG_PC, RETURN)
            elif address == RETURN:
                uc.emu_stop()

        machine.hook_add(UC_HOOK_CODE, hook)
        machine.emu_start(BASE, RETURN + 4, count=1000)
        self.assertEqual(machine.reg_read(R.UC_ARM64_REG_PC), RETURN)
        self.assertEqual(machine.reg_read(R.UC_ARM64_REG_SP), STACK)
        self.assertEqual(machine.reg_read(R.UC_ARM64_REG_NZCV), 0xa0000000)
        self.assertEqual(machine.mem_read(FRAME, len(frame)), frame)
        for index, register in enumerate(REGS[1:], 1):
            self.assertEqual(machine.reg_read(register), initial[index])
        self.assertEqual(machine.reg_read(REGS[0]), MASK - 12 if early else original_result & MASK)
        return calls, resumed, code

    def test_null_path_avoids_publication_and_preserves_original_error(self):
        for argument in range(8):
            with self.subTest(argument=argument):
                calls, resumed, _ = self.replay(argument, 0)
                self.assertEqual(calls, [], 'NULL path entered the SU publication/authorization path')
                self.assertTrue(resumed)

    def test_valid_path_keeps_publication_lifecycle(self):
        for argument in range(8):
            for denied, early in ((True, False), (False, False), (False, True)):
                with self.subTest(argument=argument, denied=denied, early=early):
                    calls, resumed, _ = self.replay(argument, 0x400000, denied=denied, early=early)
                    self.assertEqual(calls, [ENTER] if denied else [ENTER, PAYLOAD, LEAVE])
                    self.assertEqual(bool(resumed), not early)

    def test_generic_gate_retains_existing_lifecycle(self):
        calls, resumed, _ = self.replay(None, 0)
        self.assertEqual(calls, [ENTER, PAYLOAD, LEAVE])
        self.assertTrue(resumed)

    def test_original_prologue_executes_once_on_both_continuation_paths(self):
        for path in (0, 0x400000):
            for instruction, stack_bytes in ((0xd10043ff, 16), (0xa9bf7bfd, 16)):
                with self.subTest(path=path, instruction=hex(instruction)):
                    self.replay(1, path, instruction=instruction, prologue_bytes=stack_bytes)
                    if path:
                        self.replay(1, path, instruction=instruction, early=True)

    def test_null_path_retains_successful_original_result(self):
        self.replay(1, 0, original_result=0)

    def test_pac_prefix_authentication_only_on_early_return(self):
        for prefix, authentication in ((0xd503231f, 0xd503239f), (0xd503233f, 0xd50323bf),
                                       (0xd503235f, 0xd50323df), (0xd503237f, 0xd50323ff)):
            with self.subTest(prefix=hex(prefix)):
                _, resumed, code = self.replay(1, 0x400000, early=True, prefix=prefix)
                self.assertFalse(resumed)
                self.assertEqual(code[-8:-4], authentication.to_bytes(4, 'little'))
                self.replay(1, 0, prefix=prefix)


if __name__ == '__main__':
    unittest.main()
