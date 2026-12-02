"""Validate the real helper fatal call's typed import and exact legacy binders."""
import importlib.util
import os
from pathlib import Path
import re
import subprocess
import tempfile
import unittest


BRIDGE = Path(__file__).resolve().parents[1]
CC = os.environ.get("BRIDGE_FIXTURE_CC", "C:/msys64/ucrt64/bin/gcc.exe")
NM = os.environ.get("BRIDGE_FIXTURE_NM", str(Path(CC).with_name("nm.exe")))
NAME = "force_sig"
TOOL_ENV = dict(os.environ, PATH=str(Path(CC).parent) + os.pathsep + os.environ.get("PATH", ""))


class ForceSigImportChecks(unittest.TestCase):
    def fixture(self, legacy, incompatible=False):
        header = (BRIDGE / "native_imports.h").read_text()
        source = (BRIDGE / "native_imports.c").read_text()
        declaration = re.search(r"^extern typeof\(&force_sig\) msu_native_force_sig;$", header, re.M)
        mapping = re.search(r"^#define force_sig \(\*msu_native_force_sig\)$", header, re.M)
        invocation = re.search(r"IMPORT_VOID\(force_sig,\s*\(int \w+\),\s*\(\w+\)\)", source)
        macros = re.findall(r"^#define IMPORT_VOID\([^\n]*\\\n(?:[^\n]*\\\n)*[^\n]*", source, re.M)
        self.assertIsNotNone(declaration, "typed signal declaration missing")
        self.assertIsNotNone(mapping, "helper fatal call would emit a raw import")
        self.assertIsNotNone(invocation, "typed signal import thunk missing")
        self.assertEqual(len(macros), 2)
        caller = (BRIDGE.parents[1] / "identity/kernel/manager_installation_state.c").read_text()
        call = re.search(r"^    force_sig\(SIGKILL\);$", caller, re.M)
        self.assertIsNotNone(call, "actual helper fatal call missing")
        return "\n".join([
            "#define noinline __attribute__((noinline))",
            "#define __used __attribute__((used))",
            "#define SIGKILL 9",
            "extern void force_sig(" + ("long" if incompatible else "int") + ");",
            declaration.group(), macros[0 if legacy else 1], invocation.group(),
            "static typeof(&force_sig) fixture_reference __used = ref_force_sig;",
            mapping.group(), "void actual_helper_fatal_call(void) {", call.group(), "}",
        ])

    def compile(self, source, directory, executable=False):
        path = directory / "force_sig.c"
        path.write_text(source)
        output = directory / ("force_sig.exe" if executable else "force_sig.o")
        argv = [CC, "-std=gnu11", "-Os", "-Wall", "-Wextra", "-Werror"]
        if not executable:
            argv.append("-c")
        argv += [str(path), "-o", str(output)]
        return subprocess.run(argv, capture_output=True, text=True, timeout=25, env=TOOL_ENV), output

    def test_actual_call_uses_and_forwards_only_the_selected_native_binding(self):
        for legacy in (False, True):
            with self.subTest(legacy=legacy), tempfile.TemporaryDirectory(prefix="bridge-force-") as temp:
                directory = Path(temp)
                source = self.fixture(legacy)
                result, obj = self.compile(source, directory)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                symbols = subprocess.run([NM, "--undefined-only", str(obj)], check=True,
                                         capture_output=True, text=True, timeout=5, env=TOOL_ENV)
                names = {line.split()[-1] for line in symbols.stdout.splitlines() if line.split()}
                self.assertNotIn(NAME, names)
                if legacy:
                    self.assertIn("msu_direct_target_" + NAME, names)
                source += "\nstatic int seen;\n"
                source += "static void native_signal(int value) { seen = value; }\n"
                source += "void msu_direct_target_force_sig(int value) { native_signal(value); }\n"
                source += "int main(void) {\n"
                if not legacy:
                    source += "    msu_native_force_sig = native_signal;\n"
                source += "    actual_helper_fatal_call(); if (seen != SIGKILL) return 1;\n"
                source += "    seen = 0; ref_force_sig(SIGKILL); return seen != SIGKILL;\n}\n"
                result, binary = self.compile(source, directory, executable=True)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                subprocess.run([str(binary)], check=True, timeout=5, env=TOOL_ENV)

    def test_native_declaration_mismatch_is_rejected(self):
        for legacy in (False, True):
            with self.subTest(legacy=legacy), tempfile.TemporaryDirectory(prefix="bridge-force-abi-") as temp:
                result, _ = self.compile(self.fixture(legacy, incompatible=True), Path(temp))
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("native host prototype: force_sig", result.stderr)

    def test_initialization_and_full_production_marker_remain_ordered(self):
        source = (BRIDGE / "native_imports.c").read_text()
        initialize = source[source.index("int msu_init_bridge_imports_init(void)"):]
        self.assertIn("    IMPORT(force_sig);", initialize)
        marker = source[source.index("static const char msu_direct_calls[]"):]
        pairs = re.findall(r'"(msu_direct_target_[^"\\]+)\\0([^"\\]+)\\0"', marker)
        self.assertTrue(pairs)
        self.assertIn(("msu_direct_target_force_sig", "force_sig"), pairs)
        targets = [target for _, target in pairs]
        self.assertEqual(targets, sorted(set(targets)), "native marker is out of order or duplicated")
        self.assertTrue(all(alias == "msu_direct_target_" + target for alias, target in pairs))

    def test_python_consumer_accepts_only_the_exact_registered_pair(self):
        spec = importlib.util.spec_from_file_location("force_sig_direct", BRIDGE / "legacy_direct.py")
        direct = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(direct)
        self.assertEqual(direct.DIRECT_TARGETS_V2, tuple(sorted(set(direct.DIRECT_TARGETS_V2))))
        alias = direct.DIRECT_PREFIX + NAME
        marker = direct.DIRECT_V2_MAGIC + (alias + "\0" + NAME + "\0\0").encode()
        declared, pairs = direct.marker_imports(marker)
        self.assertEqual(declared, {alias: NAME})
        self.assertEqual(pairs, [{"alias": alias, "target": NAME}])
        for bad in (marker.replace(alias.encode(), b"wrong_alias"),
                    marker.replace(NAME.encode(), b"unknown_native_target")):
            with self.assertRaisesRegex(ValueError, "LEGACY_DIRECT_MARKER"):
                direct.marker_imports(bad)

    def test_pid1_consumer_accepts_the_exact_pair_with_matching_capacity(self):
        binder = BRIDGE.parent / "ultra-init"
        source = (binder / "legacy_direct_bind.c").read_text().split("static int inside(", 1)[0]
        source = source.replace("#include <elf.h>", "")
        source += r'''
int main(void) {
    const char *aliases[MSU_DIRECT_LIMIT], *targets[MSU_DIRECT_LIMIT];
    const unsigned char marker[] = "MAPLESU_DIRECT_V2\0"
        "msu_direct_target_force_sig\0force_sig\0";
    const unsigned char bad[] = "MAPLESU_DIRECT_V2\0wrong_alias\0force_sig\0";
    int version = 0;
    _Static_assert(sizeof(direct_targets_v2) / sizeof(direct_targets_v2[0]) == MSU_DIRECT_LIMIT,
        "native direct consumer capacity");
    if (parse_marker(marker, sizeof(marker), aliases, targets, &version) != 1 || !version ||
        strcmp(aliases[0], "msu_direct_target_force_sig") || strcmp(targets[0], "force_sig")) return 1;
    if (parse_marker(bad, sizeof(bad), aliases, targets, &version) != -EINVAL) return 2;
    for (size_t i = 1; i < MSU_DIRECT_LIMIT; ++i)
        if (strcmp(direct_targets_v2[i - 1], direct_targets_v2[i]) >= 0) return 3;
    return 0;
}
'''
        with tempfile.TemporaryDirectory(prefix="bridge-force-pid1-") as temp:
            path = Path(temp) / "pid1.c"
            path.write_text(source)
            binary = Path(temp) / "pid1.exe"
            result = subprocess.run([CC, "-std=gnu11", "-Os", "-s", "-Wall", "-Wextra", "-Werror",
                                     "-I" + str(binder), str(path), "-o", str(binary)],
                                    capture_output=True, text=True, timeout=25, env=TOOL_ENV)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            subprocess.run([str(binary)], check=True, timeout=5, env=TOOL_ENV)


if __name__ == "__main__":
    unittest.main(verbosity=2)
