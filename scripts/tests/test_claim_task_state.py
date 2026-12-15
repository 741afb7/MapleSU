"""Current-source task-state publication must reach the actual native build."""
from pathlib import Path
import importlib.util
import copy
import json
import sys
import tempfile
import unittest
from unittest.mock import patch
from types import SimpleNamespace
from contextlib import ExitStack
import subprocess


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))


def builder():
    name = "claim_task_state_test"
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts/build-ultra-manager-claim.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


class StagedBuild(Exception):
    pass


class ClaimTaskStateTests(unittest.TestCase):
    def test_current_native_build_compiles_the_task_state_dispatch(self):
        module = builder()
        (ROOT / ".tmp").mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=ROOT / ".tmp", prefix="claim-task-state-") as temporary:
            directory = Path(temporary)
            selection = directory / "sources.json"
            receipt = module.current_sources.freeze_current_sources(module, selection)
            module.current_sources.select_current_sources(module, selection, receipt["sha256"])
            # Stop only at the external compiler boundary. The production build
            # has already staged its exact sources, probes, inputs and Makefile.
            with patch.object(module, "kernel_environment", side_effect=StagedBuild):
                with self.assertRaises(StagedBuild):
                    module.build("android14-6.1", directory / "build")
            makefile = (directory / "build/android14-6.1/Makefile").read_text(encoding="utf-8")
            self.assertIn("-DMSU_MANAGEMENT_TASK_STATE_VERIFIED=1", makefile)
            self.assertNotIn("-DMSU_MANAGEMENT_TASK_STATE_VERIFIED=0", makefile)
            self.assertIn("-DMSU_MANAGEMENT_PROFILE_DOMAIN_VERIFIED=0", makefile)
            self.assertIn("manager_task_state.o manager_credential_domain.o", makefile)

    def test_task_state_metadata_binds_the_actual_dispatch_and_core_generation(self):
        module = builder()
        module.CURRENT_SOURCE_SELECTION = {"fixture": True}
        with tempfile.TemporaryDirectory() as temporary:
            target = Path(temporary)
            command = target / ".manager_management.o.cmd"
            command.write_text("clang -DMSU_MANAGEMENT_TASK_STATE_VERIFIED=1\n", encoding="utf-8")
            (target / "manager_management.o").write_bytes(b"fixture object identity")
            (target / "msu_resolver_build_config.json").write_text(json.dumps({
                "managementConfig": {"CONFIG_SECCOMP": "y", "CONFIG_SECCOMP_FILTER": "y"}}), encoding="utf-8")
            words = [0] * 53
            words[0], words[2], words[3], words[33] = 1, 1, 1, 5
            words[50:53] = [0, 1, 2]
            core = {"kernelMetadataComplete": True, "sourceQualification": {"metadataComplete": True},
                "compiledFacts": {"taskStateVerified": 1},
                "taskState": {"layoutValues": words, "objectIdentity": {"fixture": "task-state-object"}},
                "callbackParameters": {"task.validate": {"object": "manager_task_state",
                    "source": "msu_task_state_release_current", "parameterIndex": 0, "signature": "*fi(*v)"}},
                "nativeFunctionAbi": {"seccomp_filter_release": {"verified": True}}}
            payload = {"compiledLayouts": {"msu_task_state_compiled_layout": {"values": words}}}
            references = {name: [{"callers": ["msu_management_dispatch"]}] for name in
                          ("msu_task_state_release_current", "msu_management_validate_credentials")}
            with patch.object(module, "object_btf", return_value=SimpleNamespace(function=lambda name: "fi(*v)")), \
                    patch.object(module, "qualification_object_references", return_value=references):
                result = module.collect_task_state_abi(target, payload, core)
                self.assertTrue(result["metadataComplete"], result["missing"])
                self.assertFalse(result["targetQualified"])
                self.assertEqual(1, result["constants"]["MSU_MANAGEMENT_TASK_STATE_VERIFIED"])
                self.assertEqual("*fi(*v)", result["callbackOrigins"]["msu_task_state_release_current.validate"]["signature"])
                mutations = (
                    ("kernelMetadataComplete", False),
                    ("sourceQualification", {"metadataComplete": False}),
                    ("compiledFacts", {"taskStateVerified": 0}),
                    ("nativeFunctionAbi", {"seccomp_filter_release": {"verified": False}}),
                    ("callbackParameters", {"task.validate": dict(core["callbackParameters"]["task.validate"], signature="*fv()")}),
                )
                for key, value in mutations:
                    with self.subTest(mutation=key):
                        changed = copy.deepcopy(core)
                        changed[key] = value
                        rejected = module.collect_task_state_abi(target, payload, changed)
                        self.assertFalse(rejected["metadataComplete"])
                        self.assertTrue(rejected["missing"])
                command.write_text("clang -DMSU_MANAGEMENT_TASK_STATE_VERIFIED=0\n", encoding="utf-8")
                self.assertFalse(module.collect_task_state_abi(target, payload, core)["metadataComplete"])
                command.write_text("clang -DMSU_MANAGEMENT_TASK_STATE_VERIFIED=1\n", encoding="utf-8")
                references["msu_task_state_release_current"] = [{"callers": ["unrelated_function"]}]
                self.assertFalse(module.collect_task_state_abi(target, payload, core)["metadataComplete"])
                references["msu_task_state_release_current"] = [{"callers": ["msu_management_dispatch"]}]
                module.CURRENT_SOURCE_SELECTION = None
                self.assertFalse(module.collect_task_state_abi(target, payload, core)["metadataComplete"])


class CallbackClosureTests(unittest.TestCase):
    key = "msu_task_state_release_current.validate"

    def reference(self, enabled=True, current=True):
        module = builder()
        module.CORE_SELECTION = module.SU_SELECTION = module.HOST_DEPLOYMENT_SELECTION = None
        module.SU_COMPONENT_SELECTION = None
        module.CURRENT_SOURCE_SELECTION = {"fixture": True} if current else None
        origin = {"signature": "*fi4:16777248(*v;)"}
        management = {"callbackOrigins": {}, "uidSnapshotAbi": {}, "missing": [],
            "enabledFeatures": ["task_state"] if enabled else [],
            "taskStateAbi": {"callbackOrigins": {self.key: origin}}}
        with tempfile.TemporaryDirectory() as temporary:
            out = Path(temporary)
            target = out / "android14-6.1"
            target.mkdir()
            claim = target / "claim.so"
            claim.write_bytes(b"fixture unchanged claim")
            payload = {"sha256": module.sha(claim), "imports": []}
            btf = SimpleNamespace(evidence={}, member_function=lambda *_: "*fv()", function=lambda _: "fv()")
            def extract(argv, **kwargs):
                if argv[:2] == ["docker", "run"]:
                    for name, data in {"reference.btf": b"fixture BTF", "reference.symbols": "\n".join(
                            "1: 0 4 FUNC GLOBAL DEFAULT 1 " + name for name in module.BOOTSTRAP_FUNCTIONS).encode(),
                            "reference-source.json": b"{}", "reference-symbol-extents.json": b"{}"}.items():
                        (target / name).write_bytes(data)
                return subprocess.CompletedProcess(argv, 0, "", "")
            with ExitStack() as stack:
                for name, value in {"inspect": lambda _: payload,
                        "kernel_environment": lambda *_: (None, [], "android14-6.1", None, "fixture-vmlinux"),
                        "Btf": lambda _: btf, "collect_management_abi": lambda *_: management,
                        "task_profile_sources": lambda: None}.items():
                    stack.enter_context(patch.object(module, name, value))
                stack.enter_context(patch.object(module.work_layout, "reference_abi", return_value=(btf, None)))
                stack.enter_context(patch.object(module.subprocess, "run", side_effect=extract))
                return module.collect_reference_abi("android14-6.1", out)

    def test_reference_collector_publishes_enabled_task_callback(self):
        result = self.reference()
        self.assertTrue(result["complete"], result["missing"])
        self.assertEqual("*fi4:16777248(*v;)", result["callbackAbi"].get(self.key))

    def test_reference_collector_does_not_publish_disabled_task_callback(self):
        for current in (False, True):
            with self.subTest(current=current):
                result = self.reference(enabled=False, current=current)
                self.assertTrue(result["complete"], result["missing"])
                self.assertNotIn(self.key, result["callbackAbi"])

    def cfi(self, enabled=True, current=True, missing=False, wrong_prefix=False, bad_source=False):
        module = builder()
        module.CURRENT_SOURCE_SELECTION = {"fixture": True} if current else None
        names = sorted(set(module.CALLBACKS.values()) | set(module.MANAGEMENT_CALLBACKS.values()) |
                       set(module.UID_CALLBACKS.values()))
        validator = "msu_management_validate_credentials"
        symbols, words = [], bytearray(8 * len(names))
        class Symbol(dict):
            def __init__(self, name, **fields):
                super().__init__(fields)
                self.name = name
        for index, name in enumerate(names):
            entry, typeid = index * 8 + 4, 0x12340000 + index
            prefix = typeid + int(wrong_prefix and name == validator)
            words[entry - 4:entry] = prefix.to_bytes(4, "little")
            if not (missing and name == validator):
                symbols += [Symbol(name, st_info={"type": "STT_FUNC"}, st_value=entry, st_shndx=1),
                    Symbol("__kcfi_typeid_" + name, st_value=typeid, st_shndx="SHN_ABS")]
        table = SimpleNamespace(iter_symbols=lambda: iter(symbols))
        section = {"sh_addr": 0, "sh_size": len(words)}
        class Section(dict):
            def data(self): return bytes(words)
        elf = SimpleNamespace(get_section_by_name=lambda _: table,
            get_section=lambda _: Section(section))
        with tempfile.TemporaryDirectory() as temporary:
            target = Path(temporary)
            (target / "claim.so").write_bytes(b"fixture claim")
            (target / "build-dependencies").mkdir()
            for name in ("manager_owner_watch", "manager_management", "manager_uid_snapshot", "manager_callback_types"):
                (target / (name + ".o")).write_bytes(b"fixture object")
                (target / ("." + name + ".o.cmd")).write_text(
                    "clang -fsanitize=kcfi -DMSU_MANAGEMENT_TASK_STATE_VERIFIED=" + str(int(enabled)) + "\n",
                    encoding="utf-8")
                (target / "build-dependencies" / (name + ".json")).write_text("{}", encoding="utf-8")
            def provenance(_, name):
                if bad_source and name == "manager_management": raise ValueError("fixture source identity differs")
            with patch.object(module, "ELFFile", return_value=elf), \
                    patch.object(module, "object_provenance", side_effect=provenance), \
                    patch.object(module, "selected_exit_probe", return_value=("msu_management_process_exit", [])):
                return module.inspect_callback_cfi(target / "claim.so")

    def test_cfi_collector_binds_task_to_actual_validator_entry(self):
        result = self.cfi()
        self.assertTrue(result["supported"], result["missing"])
        task = result["callbacks"].get(self.key)
        self.assertIsNotNone(task)
        credential = result["callbacks"]["msu_credential_replace_current.validate"]
        self.assertEqual(task, dict(credential, originKey=self.key))
        self.assertTrue(task["verified"])
        self.assertEqual(task["prefixWord"], task["typeid"])

    def test_cfi_collector_preserves_disabled_and_old_source_callback_set(self):
        for enabled, current in ((False, True), (True, False)):
            with self.subTest(enabled=enabled, current=current):
                result = self.cfi(enabled=enabled, current=current)
                self.assertTrue(result["supported"], result["missing"])
                self.assertNotIn(self.key, result["callbacks"])

    def test_cfi_collector_rejects_missing_definition_prefix_and_source(self):
        for mutation in ("missing", "wrong_prefix", "bad_source"):
            with self.subTest(mutation=mutation):
                result = self.cfi(**{mutation: True})
                self.assertFalse(result["supported"])
                self.assertTrue(result["missing"])


if __name__ == "__main__":
    unittest.main()
