"""Exercise the production credential domain helper with relocated runtime facts.

The Windows host copy translates unsigned-long pointer carriers and their limit
to uintptr_t for LLP64. Native ARM64 builds consume the unchanged source.
"""
import os
from pathlib import Path
import re
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[2]
KERNEL = ROOT / "runtime/ultra/identity/kernel"
CC = os.environ.get("BRIDGE_FIXTURE_CC", "C:/msys64/ucrt64/bin/gcc.exe" if os.name == "nt" else "gcc")


def without_includes(text):
    return re.sub(r'^\s*#\s*include\s*[<"][^>"\r\n]+[>"]\s*$', "", text, flags=re.M)


class CredentialDomainRuntimeChecks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory(prefix="credential-domain-")
        cls.addClassCleanup(cls.temp.cleanup)
        cls.directory = Path(cls.temp.name)
        actual = "\n".join(without_includes((KERNEL / name).read_text(encoding="utf-8"))
                           for name in ("manager_credential_domain.h", "manager_credential_domain.c"))
        if os.name == "nt":
            actual = actual.replace("unsigned long", "uintptr_t").replace("~0UL", "~(uintptr_t)0")
        (cls.directory / "credential_domain_under_test.inc").write_text(actual, encoding="utf-8")
        cls.binaries = {}
        compiler_environment = dict(os.environ)
        compiler_environment["PATH"] = str(Path(CC).resolve().parent) + os.pathsep + compiler_environment.get("PATH", "")
        for name, flags in (("enabled", ["-DMSU_MANAGEMENT_PROFILE_DOMAIN_VERIFIED=1",
                                         "-DCONFIG_SECURITY_SELINUX=1"]),
                            ("unverified", ["-DMSU_MANAGEMENT_PROFILE_DOMAIN_VERIFIED=0",
                                            "-DCONFIG_SECURITY_SELINUX=1"]),
                            ("no-selinux", ["-DMSU_MANAGEMENT_PROFILE_DOMAIN_VERIFIED=1"])):
            binary = cls.directory / (name + ".exe")
            command = [CC, "-std=gnu11", "-O2", "-Wall", "-Wextra", "-Werror",
                       "-Wno-unused-function", "-Wno-unused-variable", *flags,
                       "-I" + str(cls.directory),
                       str(ROOT / "runtime/tests/credential_domain_runtime_fixture.c"), "-o", str(binary)]
            result = subprocess.run(command, capture_output=True, text=True, timeout=30, env=compiler_environment)
            if result.returncode:
                raise AssertionError(name + " production fixture compile failed:\n" + result.stdout + result.stderr)
            cls.binaries[name] = binary

    def run_case(self, name, mode="enabled"):
        result = subprocess.run([str(self.binaries[mode]), name], capture_output=True, text=True, timeout=5)
        self.assertEqual(result.returncode, 0, mode + ":" + name + "\n" + result.stdout + result.stderr)

    def test_relocated_private_blob_and_preserved_fields(self):
        for case in ("success", "fallback", "zero-lbs", "max-domain"):
            with self.subTest(case=case):
                self.run_case(case)

    def test_current_or_shared_credentials_are_rejected(self):
        for case in ("current", "real-current", "shared-current", "shared-real", "null-blob",
                     "misaligned-blob", "pointer-overflow", "extent-overflow"):
            with self.subTest(case=case):
                self.run_case(case)

    def test_failed_resolution_does_not_mutate_any_blob(self):
        for case in ("resolver-error", "zero-sid"):
            with self.subTest(case=case):
                self.run_case(case)

    def test_missing_or_invalid_runtime_facts_leave_support_closed(self):
        for case in ("uninitialized", "missing-field", "missing-types", "wrong-width", "wrong-kind", "overlap",
                     "osid-alias", "exec-alias", "owner-mismatch", "unaligned", "out-of-bounds", "negative-lbs",
                     "unaligned-lbs", "invalid-lbs-field", "missing-symbol", "short-symbol", "read-error",
                     "runtime-not-ready", "layout-lost", "reinit-failure"):
            with self.subTest(case=case):
                self.run_case(case)

    def test_domain_input_contract_and_explicit_inheritance(self):
        for case in ("format", "empty"):
            with self.subTest(case=case):
                self.run_case(case)

    def test_disabled_builds_keep_empty_inheritance_only(self):
        for mode in ("unverified", "no-selinux"):
            for case in ("closed", "format", "empty"):
                with self.subTest(mode=mode, case=case):
                    self.run_case(case, mode)


if __name__ == "__main__":
    unittest.main()
