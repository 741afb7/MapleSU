"""Current stage/runtime-facts selection and pre-build identity fences only."""
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

import test_stage


BASE = Path(__file__).parents[1]
spec = importlib.util.spec_from_file_location("runtime_facts_build_target_test", BASE / "build_target.py")
builder = importlib.util.module_from_spec(spec)
spec.loader.exec_module(builder)


class RuntimeFactsStageChecks(unittest.TestCase):
    def fixture(self):
        case = test_stage.StageChecks()
        case.setUp()
        case.formal_target_child()
        prefix = "runtime/ultra/identity/kernel/"
        rows = []
        names = [unit + suffix for unit in ("manager_dynamic_layout", "manager_runtime_btf",
                                           "manager_runtime_accessor", "manager_task_profile_runtime") for suffix in (".c", ".h")]
        names += ["manager_task_profile_workbit.h", "manager_su_runtime_target_profile.h"]
        for name in names:
            path = case.host / "runtime-facts" / name
            case.files[path] = ("/* runtime fact fixture " + name + " */\n").encode()
            if name == "manager_task_profile_runtime.c":
                case.files[path] += b'#include "manager_task_profile_workbit.h"\n'
            before = case.runtime_members[name] if name == "manager_su_runtime_target_profile.h" else None
            rows.append(dict(logicalPath=prefix+name, before=before,
                             after=test_stage.stage.identity(path, case.files[path])))
        selection = case.repo / "runtime-facts-selection.json"
        case.files[selection] = json.dumps(dict(schema="maplesu-claim-runtime-layout-source-selection/1",
                                               files=rows)).encode()
        case.argv += ["--runtime-facts", "--runtime-layout-source-selection", str(selection),
                      "--runtime-layout-source-selection-sha256", test_stage.stage.identity(selection, case.files[selection])["sha256"]]
        case.directories.update(parent for path in case.files for parent in path.parents)
        return case, selection

    def test_fact_producers_workbit_and_runtime_profile_reach_real_stage(self):
        case, _ = self.fixture()
        receipt = case.run_stage()
        self.assertTrue(receipt["runtimeFactsSelected"])
        self.assertEqual(receipt["targetBinding"]["kind"], "runtime-kmi-component")
        self.assertFalse(receipt["targetBinding"]["kernelImageIdentityEstablished"])
        self.assertFalse(receipt["targetQualified"])
        rows = {row["staged"]: row for row in receipt["inputs"]}
        for name in ("manager_runtime_btf.c", "manager_runtime_btf.h", "manager_runtime_accessor.c",
                     "manager_runtime_accessor.h", "manager_task_profile_runtime.c",
                     "manager_task_profile_runtime.h", "manager_task_profile_workbit.h",
                     "manager_su_runtime_target_profile.h"):
            self.assertEqual(rows["host/"+name]["selection"], "runtime-layout-source-successor")
        flags = case.files[case.output / "selected-core.mk"].decode()
        self.assertIn("-DMSU_INIT_BRIDGE_RUNTIME_FACTS=1", flags)
        for unit in ("manager_runtime_btf", "manager_runtime_accessor", "manager_task_profile_runtime"):
            self.assertEqual(receipt["selectedCoreDependencyObjects"].count("host/"+unit+".o"), 1)

    def test_runtime_su_target_uses_typed_host_imports_without_duplicate_object(self):
        case, _ = self.fixture()
        case.run_stage()
        flags = case.files[case.output / "selected-core.mk"].decode()
        binding = ("CFLAGS_host/manager_su_runtime_target.o += "
                   "-DMSU_INIT_BRIDGE_HOST_IMPORTS=1 -include $(src)/native_imports.h\n")
        self.assertEqual(flags.count(binding), 1)
        runtime = case.files[case.output / "selected-runtime.mk"].decode()
        self.assertEqual(runtime.split("\n")[1].split().count("host/manager_su_runtime_target.o"), 1)

    def test_exact_su_target_preserves_existing_import_selection(self):
        case = test_stage.StageChecks()
        case.setUp()
        case.formal_target_child()
        case.run_stage()
        flags = case.files[case.output / "selected-core.mk"].decode()
        self.assertNotIn("CFLAGS_host/manager_su_runtime_target.o", flags)

    def test_missing_fact_source_has_no_success_receipt(self):
        for missing in ("manager_runtime_btf.h", "manager_runtime_accessor.c"):
            with self.subTest(missing=missing):
                case, selection = self.fixture()
                value = json.loads(case.files[selection])
                value["files"] = [x for x in value["files"] if not x["logicalPath"].endswith(missing)]
                case.files[selection] = json.dumps(value).encode()
                case.argv[-1] = test_stage.stage.identity(selection, case.files[selection])["sha256"]
                with self.assertRaisesRegex(ValueError, "RUNTIME_FACTS_SOURCE_CLOSURE"):
                    case.run_stage()
                self.assertNotIn(case.output / "SOURCE-SELECTION.json", case.files)

    def test_exact_target_contract_cannot_mix_with_runtime_fact_mode(self):
        case, _ = self.fixture()
        case.argv += ["--target-kmi", str(case.repo / "old-exact-target.json")]
        with self.assertRaisesRegex(ValueError, "RUNTIME_FACTS_EXACT_TARGET_CONFLICT"):
            case.run_stage()


class RuntimeFactsBuildInputChecks(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="maplesu-facts-build-")
        self.addCleanup(self.temp.cleanup)
        self.repo = Path(self.temp.name)
        self.source, self.kdir = self.repo / "module", self.repo / "kernel"
        (self.source / "host").mkdir(parents=True)
        self.kdir.mkdir()
        (self.kdir / ".config").write_text("CONFIG_ARM64_4K_PAGES=y\n")
        self.names = ["manager_su_runtime_target_profile.h", "manager_task_profile_workbit.h",
                      "manager_runtime_btf.c", "manager_runtime_btf.h", "manager_runtime_accessor.c", "manager_runtime_accessor.h",
                      "manager_task_profile_runtime.c", "manager_task_profile_runtime.h"]
        layout, inputs = [], []
        for name in self.names:
            path = self.source / "host" / name
            path.write_text("runtime-selected fixture:"+name)
            logical = "runtime/ultra/identity/kernel/"+name
            identity = builder.identity(path)
            layout.append(dict(logicalPath=logical, after=identity))
            inputs.append(dict(repositoryPath=logical, staged="host/"+name,
                               selection="runtime-layout-source-successor", selected=identity))
        self.layout = self.repo / "layout.json"
        self.layout.write_text(json.dumps(dict(schema="maplesu-claim-runtime-layout-source-selection/1", files=layout)))
        reference = dict(builder.identity(self.layout), repositoryPath="layout.json")
        self.receipt = dict(runtimeFactsSelected=True, formalRuntimeSuccessors=[reference], inputs=inputs,
                            targetBinding=dict(kind="runtime-kmi-component", runtimeLayoutProfile=reference,
                                               buildConfig=builder.identity(self.kdir / ".config")))
        self.receipt_file = self.source / "SOURCE-SELECTION.json"
        self.write_receipt()
        (self.source / "selected-core.mk").write_text("ccflags-y += -DMSU_INIT_BRIDGE_RUNTIME_FACTS=1\n"
                                                     "objects += host/manager_runtime_btf.o host/manager_runtime_accessor.o host/manager_task_profile_runtime.o\n")

    def write_receipt(self):
        self.receipt_file.write_text(json.dumps(self.receipt))

    def inputs(self):
        return builder.staged_target_inputs(self.source, self.kdir, self.repo)

    def test_runtime_branch_requires_no_old_target_image_or_kernel_source(self):
        selected = self.inputs()
        self.assertEqual(set(selected), {self.receipt_file, self.layout,
                                        *(self.source / "host" / name for name in self.names)})

    def domain_headers(self):
        config = self.kdir / ".config"
        config.write_text(config.read_text() + "CONFIG_SECURITY_SELINUX=y\n")
        self.receipt["targetBinding"]["buildConfig"] = builder.identity(config)
        self.domain_line = ("CFLAGS_host/manager_credential_domain.o += "
                            "-DMSU_MANAGEMENT_PROFILE_DOMAIN_VERIFIED=1 -I$(src)/native-private/selinux\n")
        flags = self.source / "selected-core.mk"
        flags.write_text(flags.read_text() + self.domain_line)
        kernel = self.repo / "kernel-source"
        headers = []
        self.receipt["selectedNativePrivateHeaders"] = []
        for name in ("objsec.h", "avc.h", "security.h", "policycap.h", "flask.h", "av_permissions.h"):
            generated = name in ("flask.h", "av_permissions.h")
            relative = "security/selinux/" + ("" if generated else "include/") + name
            origin = (self.kdir if generated else kernel) / relative
            origin.parent.mkdir(parents=True, exist_ok=True)
            origin.write_text("actual selected native header:" + name)
            staged = "native-private/selinux/" + name
            path = self.source / staged
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(origin.read_bytes())
            selected = builder.identity(origin)
            self.receipt["inputs"].append(dict(repositoryPath=relative, staged=staged,
                selection="native-kernel-private-header", selected=selected))
            self.receipt["selectedNativePrivateHeaders"].append(dict(repositoryPath=relative,
                source=selected, staged=staged, kernelSource=str(kernel), kernelBuild=str(self.kdir),
                config=builder.identity(config), pageBytes=4096))
            headers.append(path)
        self.write_receipt()
        return headers

    def test_domain_headers_and_object_flags_enter_build_before_after_inputs(self):
        headers = self.domain_headers()
        selected = self.inputs()
        for path in [*headers, self.source / "selected-core.mk"]:
            self.assertEqual(selected.count(path), 1)

    def windows_domain_headers(self):
        headers = self.domain_headers()
        config = dict(self.receipt["targetBinding"]["buildConfig"], path="D:/kernel/build/.config")
        self.receipt["targetBinding"]["buildConfig"] = config
        for header in self.receipt["selectedNativePrivateHeaders"]:
            header.update(kernelSource=r"C:\kernel\source", kernelBuild=r"D:\kernel\build", config=config)
            root = header["kernelBuild"] if header["staged"].endswith(("/flask.h", "/av_permissions.h")) else header["kernelSource"]
            header["source"]["path"] = root + "/" + header["repositoryPath"]
            selected = next(row for row in self.receipt["inputs"] if row["staged"] == header["staged"])
            selected["selected"] = dict(header["source"])
        self.write_receipt()
        return headers

    def test_windows_domain_origin_paths_allow_different_live_kernel_build_root(self):
        headers = self.windows_domain_headers()
        selected = self.inputs()
        for path in [*headers, self.source / "selected-core.mk"]:
            self.assertEqual(selected.count(path), 1)

    def test_windows_domain_origin_escape_or_configuration_drift_is_rejected(self):
        self.windows_domain_headers()
        original = json.dumps(self.receipt)
        for mutation in ("origin_escape", "build_root", "header_config"):
            with self.subTest(mutation=mutation):
                self.receipt = json.loads(original)
                header = self.receipt["selectedNativePrivateHeaders"][0]
                selected = next(row for row in self.receipt["inputs"] if row["staged"] == header["staged"])
                if mutation == "origin_escape":
                    header["source"]["path"] = r"C:\unrelated\objsec.h"
                    selected["selected"] = dict(header["source"])
                elif mutation == "build_root":
                    header["kernelBuild"] = r"D:\unrelated\build"
                else:
                    header["config"]["sha256"] = "0" * 64
                self.write_receipt()
                with self.assertRaisesRegex(ValueError, "RUNTIME_DOMAIN_HEADER_IDENTITY:objsec.h"):
                    self.inputs()
        self.receipt = json.loads(original)
        self.write_receipt()
        config = self.kdir / ".config"
        config.write_bytes(config.read_bytes() + b"# changed live config\n")
        with self.assertRaisesRegex(ValueError, "RUNTIME_FACTS_BUILD_CONFIG"):
            self.inputs()

    def test_domain_staged_header_drift_or_missing_file_stops_before_build(self):
        headers = self.domain_headers()
        for path in headers:
            data = path.read_bytes()
            for missing in (False, True):
                with self.subTest(header=path.name, missing=missing):
                    if missing:
                        path.unlink()
                    else:
                        path.write_bytes(data + b"changed after stage")
                    try:
                        with self.assertRaisesRegex(ValueError, "RUNTIME_DOMAIN_HEADER_IDENTITY:" + path.name):
                            self.inputs()
                    finally:
                        path.write_bytes(data)

    def test_domain_missing_duplicate_or_inconsistent_receipt_row_stops_before_build(self):
        self.domain_headers()
        original = json.dumps(self.receipt)
        for mutation in ("missing_metadata", "missing_input", "duplicate_metadata", "duplicate_input",
                         "source_identity", "source_path", "bad_source", "repository_path",
                         "empty_kernel_source", "empty_kernel_build", "empty_config_path", "config_basename"):
            with self.subTest(mutation=mutation):
                self.receipt = json.loads(original)
                metadata = self.receipt["selectedNativePrivateHeaders"]
                selected = next(row for row in self.receipt["inputs"] if row["staged"].endswith("/objsec.h"))
                if mutation == "missing_metadata":
                    metadata.pop(0)
                elif mutation == "missing_input":
                    self.receipt["inputs"].remove(selected)
                elif mutation == "duplicate_metadata":
                    metadata.append(metadata[0])
                elif mutation == "duplicate_input":
                    self.receipt["inputs"].append(selected)
                elif mutation == "source_identity":
                    metadata[0]["source"]["sha256"] = "0" * 64
                elif mutation == "source_path":
                    metadata[0]["source"]["path"] = str(self.repo / "unrelated.h")
                elif mutation == "bad_source":
                    metadata[0]["source"] = None
                elif mutation == "empty_kernel_source":
                    metadata[0]["kernelSource"] = ""
                    metadata[0]["source"]["path"] = "/" + metadata[0]["repositoryPath"]
                    selected["selected"] = dict(metadata[0]["source"])
                elif mutation == "empty_kernel_build":
                    metadata[0]["kernelBuild"] = ""
                elif mutation in ("empty_config_path", "config_basename"):
                    config = self.receipt["targetBinding"]["buildConfig"]
                    config["path"] = "" if mutation == "empty_config_path" else str(self.kdir / "other.config")
                    for header in metadata:
                        header["config"] = dict(config)
                else:
                    metadata[0]["repositoryPath"] = "security/selinux/include/unrelated.h"
                self.write_receipt()
                with self.assertRaisesRegex(ValueError, "RUNTIME_DOMAIN_(HEADERS|HEADER_IDENTITY)"):
                    self.inputs()

    def test_domain_requires_narrow_object_flags_and_selinux_config(self):
        self.domain_headers()
        flags = self.source / "selected-core.mk"
        original = flags.read_text()
        for line in ("", self.domain_line.replace("CFLAGS_host/manager_credential_domain.o", "ccflags-y"),
                     self.domain_line.replace(" -I$(src)/native-private/selinux", ""),
                     self.domain_line + "ccflags-y += -DMSU_MANAGEMENT_PROFILE_DOMAIN_VERIFIED=0\n"):
            with self.subTest(line=line):
                flags.write_text(original.replace(self.domain_line, line))
                with self.assertRaisesRegex(ValueError, "RUNTIME_DOMAIN_KBUILD"):
                    self.inputs()
        flags.write_text(original)
        config = self.kdir / ".config"
        config.write_text("CONFIG_ARM64_4K_PAGES=y\n")
        self.receipt["targetBinding"]["buildConfig"] = builder.identity(config)
        self.write_receipt()
        with self.assertRaisesRegex(ValueError, "RUNTIME_DOMAIN_KBUILD"):
            self.inputs()

    def test_missing_or_changed_selected_producer_stops_before_build(self):
        for name in self.names:
            with self.subTest(name=name):
                path = self.source / "host" / name
                old = path.read_bytes()
                path.write_bytes(old+b"changed")
                try:
                    with self.assertRaisesRegex(ValueError, "RUNTIME_FACTS_SOURCE_IDENTITY:"+name):
                        self.inputs()
                finally:
                    path.write_bytes(old)

    def test_config_and_kbuild_flags_are_bound(self):
        config = self.kdir / ".config"
        old = config.read_bytes()
        config.write_bytes(old+b"# other build\n")
        with self.assertRaisesRegex(ValueError, "RUNTIME_FACTS_BUILD_CONFIG"):
            self.inputs()
        config.write_bytes(old)
        flags = self.source / "selected-core.mk"
        old_flags = flags.read_bytes()
        for missing in (b"-DMSU_INIT_BRIDGE_RUNTIME_FACTS=1", b"host/manager_runtime_btf.o",
                        b"host/manager_runtime_accessor.o", b"host/manager_task_profile_runtime.o"):
            with self.subTest(missing=missing):
                flags.write_bytes(old_flags.replace(missing, b""))
                with self.assertRaisesRegex(ValueError, "RUNTIME_FACTS_KBUILD"):
                    self.inputs()

    def test_old_selection_fact_or_different_layout_generation_is_rejected(self):
        self.receipt["runtimeFactsSelected"] = False
        self.write_receipt()
        with self.assertRaisesRegex(ValueError, "RUNTIME_FACTS_SELECTION_REQUIRED"):
            self.inputs()
        self.receipt["runtimeFactsSelected"] = True
        self.write_receipt()
        self.layout.write_bytes(self.layout.read_bytes()+b" ")
        with self.assertRaisesRegex(ValueError, "RUNTIME_FACTS_SELECTION_IDENTITY"):
            self.inputs()


if __name__ == "__main__":
    unittest.main()
