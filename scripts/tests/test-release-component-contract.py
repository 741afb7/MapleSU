"""Exercise the production Release gate and package task in an isolated Gradle project."""
import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import unittest


ROOT = Path(__file__).resolve().parents[2]
PARSER = argparse.ArgumentParser()
PARSER.add_argument("--output", type=Path, required=True)
PARSER.add_argument("--gradle", type=Path, required=True)
PARSER.add_argument("--java-home", type=Path, required=True)
ARGS, UNITTEST_ARGS = PARSER.parse_known_args()
ARGS.output = ARGS.output.resolve()
ARGS.output.mkdir(parents=True, exist_ok=False)
SOURCE = ROOT / "manager/build.gradle.kts"
SOURCE_BYTES = SOURCE.read_bytes()
(ARGS.output / "SOURCE.gradle.kts").write_bytes(SOURCE_BYTES)


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


FIXTURES = load("release_gate_component_fixture", ROOT /
                "runtime/ultra/boot/init-bridge/tests/test_package_components.py")


class ReleaseComponentContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.project = ARGS.output / "project"
        cls.project.mkdir()
        bridge = cls.project / "runtime/ultra/boot/init-bridge"
        bridge.mkdir(parents=True)
        for path in (ROOT / "runtime/ultra/boot/init-bridge").glob("*.py"):
            shutil.copyfile(path, bridge / path.name)
        scripts = cls.project / "scripts"
        scripts.mkdir()
        for name in ("verify-release-apk.py", "policy_claim_routes.py"):
            shutil.copyfile(ROOT / "scripts" / name, scripts / name)
        inputs = cls.project / "inputs"
        inputs.mkdir()
        cls.inputs = FIXTURES.Inputs(inputs)
        bundle = cls.inputs.publish()
        cls.plan = inputs / "component-plan.json"
        cls.plan.write_bytes(FIXTURES.catalog.encoded({
            "schema": "maplesu-init-bridge-catalog-plan/2",
            "components": [cls.inputs.row(bundle)]}))
        source = SOURCE_BYTES.decode("utf-8-sig")
        begin = source.index("abstract class PackageUltraInitBridge :")
        end = source.index("packageUltraManagerClaim.configure {", begin)
        gate = source.index("// A formal Release")
        old_gate = source[gate:begin] if gate < begin else ""
        production = old_gate + source[begin:end]
        imports = "\n".join(line for line in source.splitlines()
                            if line.startswith("import ") and "protobuf" not in line)
        suffix = '''
tasks.named("packageUltraInitBridge").configure {
    doLast {
        if (providers.gradleProperty("tamperComponentReceipt").orNull == "true") {
            val task = this as PackageUltraInitBridge
            val receipt = task.receiptFile.get().asFile
            val result = JsonSlurper().parse(receipt) as MutableMap<String, Any>
            result["componentCatalogExitCode"] = 17
            receipt.writeText(JsonOutput.toJson(result))
        }
    }
}
tasks.register("mergeReleaseAssets") {
    doLast { layout.buildDirectory.file("merged-release.marker").get().asFile.apply {
        parentFile.mkdirs()
        writeText("MERGED")
    } }
}
'''
        (cls.project / "settings.gradle.kts").write_text(
            'rootProject.name = "release-component-contract"\n', encoding="utf-8")
        (cls.project / "build.gradle.kts").write_text(imports + "\n" +
            'val ultraManagerClaimDirectory = providers.gradleProperty("maplesuUltraClaimDirectory").orNull\n' +
            production + suffix, encoding="utf-8")
        cls.env = dict(os.environ, JAVA_HOME=str(ARGS.java_home),
                       GRADLE_USER_HOME=str(ARGS.output / "gradle-user-home"),
                       GRADLE_RO_DEP_CACHE=str(Path(os.environ.get("USERPROFILE", "")) / ".gradle/caches"),
                       PYTHONDONTWRITEBYTECODE="1")
        cls.results = []

    def run_gate(self, name, properties=()):
        build = self.project / "build"
        if build.exists():
            shutil.rmtree(build)
        command = [str(ARGS.gradle), "-p", str(self.project), "--offline", "--no-daemon",
                   "--no-watch-fs", "--no-configuration-cache", "--no-build-cache",
                   "--max-workers=1", "--no-parallel", "--console=plain",
                   "-Dorg.gradle.jvmargs=-Xms64m -Xmx768m -XX:+UseSerialGC -Dfile.encoding=UTF-8",
                   "-PmaplesuPython=" + sys.executable, *properties, "mergeReleaseAssets"]
        completed = subprocess.run(command, cwd=self.project, env=self.env,
                                   stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=180)
        log = ARGS.output / (name + ".log")
        log.write_bytes(completed.stdout)
        text = completed.stdout.decode("utf-8", errors="replace")
        self.results.append(dict(name=name, exitCode=completed.returncode,
                                 merged=(build / "merged-release.marker").is_file(), log=str(log)))
        return completed.returncode, text, build

    def component_properties(self):
        return ["-PmaplesuInitBridge.component-catalog-plan=" + str(self.plan)]

    def test_component_release_merges_only_after_real_packaging_and_verification(self):
        code, text, build = self.run_gate("component-valid", self.component_properties())
        self.assertEqual(0, code, text[-6000:])
        self.assertTrue((build / "merged-release.marker").is_file())
        receipt = json.loads((build / "reports/ultraInitBridge/package-receipt.json").read_text())
        self.assertEqual(("PACKAGED", 0), (receipt["status"], receipt["componentCatalogExitCode"]))
        verification = json.loads((build /
            "reports/ultraInitBridge/release-verification/APK-VERIFICATION.json").read_text())
        self.assertTrue(verification["passed"])

    def test_failed_component_receipt_stops_asset_merge(self):
        code, text, build = self.run_gate("component-failed-receipt", self.component_properties() +
                                         ["-PtamperComponentReceipt=true"])
        self.assertNotEqual(0, code)
        self.assertFalse((build / "merged-release.marker").exists())
        self.assertIn("COMPONENT", text)

    def test_missing_component_plan_stops_asset_merge(self):
        code, text, build = self.run_gate("component-missing-plan", [
            "-PmaplesuInitBridge.component-catalog-plan=" + str(self.project / "missing-plan.json")])
        self.assertNotEqual(0, code)
        self.assertFalse((build / "merged-release.marker").exists())
        self.assertIn("ULTRA_CATALOG_PLAN_MISSING", text)

    def test_release_without_component_route_retains_claim_requirement(self):
        code, text, build = self.run_gate("legacy-without-claim")
        self.assertNotEqual(0, code)
        self.assertIn("ULTRA_CLAIM_FRESH_GENERATION_REQUIRED", text)
        self.assertFalse((build / "merged-release.marker").exists())

    def test_mixed_target_route_retains_claim_requirement(self):
        code, text, build = self.run_gate("mixed-target-without-claim", self.component_properties() +
                                         ["-PmaplesuInitBridge.target-boot=target.img"])
        self.assertNotEqual(0, code)
        self.assertIn("ULTRA_CLAIM_FRESH_GENERATION_REQUIRED", text)
        self.assertFalse((build / "merged-release.marker").exists())

    @classmethod
    def tearDownClass(cls):
        result = dict(schema="maplesu-release-gradle-contract-regression/1",
                      source=str(SOURCE), sourceSha256=hashlib.sha256(SOURCE_BYTES).hexdigest(),
                      inputsUnchanged=SOURCE.read_bytes() == SOURCE_BYTES, cases=cls.results,
                      scope="Isolated production Gradle task/gate and real Python component packaging; no APK/native/SDK/device build.",
                      apkBuilds=0, nativeBuilds=0, sdkBuilds=0, deviceOperations=0)
        (ARGS.output / "RESULT.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    program = unittest.main(argv=[sys.argv[0], *UNITTEST_ARGS], exit=False)
    result_path = ARGS.output / "RESULT.json"
    if result_path.is_file():
        report = json.loads(result_path.read_text(encoding="utf-8"))
        report.update(passed=program.result.wasSuccessful(), testsRun=program.result.testsRun,
                      failures=len(program.result.failures), errors=len(program.result.errors))
        result_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    sys.exit(0 if program.result.wasSuccessful() else 1)
