"""Exercise the real stage entrypoint with its existing memory-only fixture.

Set BRIDGE_RESIDENT_STAGE_SOURCE to the candidate or production stage.py.
This suite stages bytes in memory; it runs no compiler or device operation.
"""
import importlib.util
import os
from pathlib import Path
import unittest


TESTS = Path(os.environ.get("BRIDGE_RESIDENT_FIXTURE_TESTS", str(Path(__file__).parent)))
BRIDGE = TESTS.parent


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


stage_checks = load_module("resident_backend_stage_fixture", TESTS / "test_stage.py")
stage = load_module("resident_backend_stage_under_test",
                    Path(os.environ.get("BRIDGE_RESIDENT_STAGE_SOURCE", BRIDGE / "stage.py")))
stage_checks.stage = stage


CLAIM = b"""static int msu_publication_resident_claim(void *entry, u32 expected,
                                           u32 branch, u32 *effects)
{
    if (get_kprobe(entry))
        return -16;
    return msu_management_patch_text_locked(entry, expected, branch, effects);
}
"""
CALL = b"""static int msu_publication_publish(void *entry, u32 expected,
                                   u32 branch, u32 *effects)
{
    return msu_publication_resident_claim(entry, expected, branch, effects);
}
"""


class ResidentBackendStageChecks(unittest.TestCase):
    def setUp(self):
        self.fixture = stage_checks.StageChecks(
            "test_stage_needs_no_credential_and_generates_none")
        self.fixture.setUp()
        self.management = self.fixture.core / self.fixture.private / "manager_management.c"
        self.config = self.fixture.output.parent / "kernel/build/.config"

    def configure(self, source=CLAIM + CALL, enabled=True, missing=None):
        self.fixture.files[self.management] = source
        self.fixture.files[self.config] += b"".join(
            (name + "=y\n").encode() for name in ("CONFIG_KPROBES", "CONFIG_TASKS_RCU")
            if name != missing)
        if enabled:
            self.fixture.argv.append("--resident-text-owner")

    def run_stage(self):
        return self.fixture.run_stage()

    def feature_header(self):
        return self.fixture.files[self.fixture.output / "host/msu_resolver_build_config.h"]

    def assert_no_native_enable(self):
        for name in ("host/msu_resolver_build_config.h", "selected-core.mk"):
            self.assertNotRegex(self.fixture.files[self.fixture.output / name],
                                rb"(?:#define\s+|-D)MSU_MANAGEMENT_NATIVE_TEXT_OWNER(?:\s+|=)1\b")

    def test_default_leaves_implemented_resident_backend_disabled(self):
        self.configure(enabled=False)
        receipt = self.run_stage()
        self.assertIsNone(receipt["residentTextOwnerBackend"])
        self.assertNotRegex(self.feature_header(),
                            rb"#define\s+MSU_MANAGEMENT_RESIDENT_TEXT_OWNER\s+1\b")
        self.assert_no_native_enable()

    def test_explicit_old_registry_has_no_backend_or_success_receipt(self):
        self.fixture.private_management_includes()
        self.configure(source=b'#include "manager_legacy_provider.inc"\n')
        with self.assertRaisesRegex(ValueError, "ULTRA_BRIDGE_RESIDENT_BACKEND_SOURCE"):
            self.run_stage()
        self.assertNotIn(self.fixture.output / "SOURCE-SELECTION.json", self.fixture.files)

    def test_each_required_kernel_config_is_checked_at_real_entrypoint(self):
        for missing in ("CONFIG_KPROBES", "CONFIG_TASKS_RCU"):
            with self.subTest(missing=missing):
                self.setUp()
                self.configure(missing=missing)
                with self.assertRaisesRegex(ValueError, "ULTRA_BRIDGE_RESIDENT_BACKEND_CONFIG"):
                    self.run_stage()
                self.assertNotIn(self.fixture.output / "SOURCE-SELECTION.json", self.fixture.files)

    def test_explicit_backend_binds_selected_source_and_actual_imports(self):
        self.configure()
        receipt = self.run_stage()
        expected_source = stage.identity(self.management, CLAIM + CALL)
        self.assertEqual(receipt["residentTextOwnerBackend"], {
            "kind": "management-direct-text-v1",
            "source": expected_source,
            "typedFunctionImports": ["__module_address", "get_kprobe"],
            "dataImports": ["kprobe_mutex", "text_mutex"],
        })
        selected = {row["staged"]: row["selected"] for row in receipt["inputs"]}
        self.assertEqual(selected["host/manager_management.c"], expected_source)
        self.assertEqual(self.fixture.files[self.fixture.output / "host/manager_management.c"],
                         CLAIM + CALL)
        self.assertRegex(self.feature_header(),
                         rb"#define\s+MSU_MANAGEMENT_RESIDENT_TEXT_OWNER\s+1\b")
        self.assert_no_native_enable()

    def test_comments_or_unused_definition_do_not_qualify_a_backend(self):
        for label, source in (("comment_only", b"/*\n" + CLAIM + CALL + b"*/\n"),
                              ("definition_without_call", CLAIM)):
            with self.subTest(source=label):
                self.setUp()
                self.configure(source=source)
                with self.assertRaisesRegex(ValueError, "ULTRA_BRIDGE_RESIDENT_BACKEND_SOURCE"):
                    self.run_stage()
                self.assertNotIn(self.fixture.output / "SOURCE-SELECTION.json", self.fixture.files)


if __name__ == "__main__":
    unittest.main(verbosity=2)
