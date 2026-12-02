"""Run the production WebUI module list function with SDK and Android boundaries stubbed."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools/specgen"))
from specgen.product import cached_jar


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--source-file", type=Path)
    args = parser.parse_args()
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=False)
    fixtures = {
        "Model.kt": """package com.maplesu.core.data.model
class Module
sealed interface ModuleUpdateInfo { data object Empty : ModuleUpdateInfo }
""",
        "Repository.kt": """package com.maplesu.core.data.repository
import com.maplesu.core.data.model.Module
import com.maplesu.core.data.model.ModuleUpdateInfo
interface ModuleRepository {
    suspend fun getModules(): Result<List<Module>>
    suspend fun checkUpdate(module: Module): Result<ModuleUpdateInfo>
}
""",
        "Modules.kt": """package dev.maplesu.manager.modules
object ModuleEnvironmentWatch {
    data class WaitReason(val code: String)
    data class Facts(val waitReason: WaitReason?)
    fun facts(): Facts = error("UNEXPECTED_SDK_HEALTH_PRECHECK")
    suspend fun awaitReady(reason: WaitReason, timeout: Long): Boolean = error("UNEXPECTED_SDK_READINESS_WAIT")
}
object ModuleBackendPorts {
    fun resetForTest() {}
    fun markWiringFailed(code: String) {}
}
""",
        "Detection.kt": """package dev.maplesu.manager.workmode.detect
enum class ModeState { MODE_A_ACTIVE, MODE_B_ACTIVE }
""",
        "Runtime.kt": """package dev.maplesu.manager.workmode
import dev.maplesu.manager.workmode.detect.ModeState
enum class ActivationSource { BOOT_DETECTION }
object TestFixtures { fun detection(state: ModeState): ModeState = state }
object ModeRuntime {
    var active: WorkMode? = null
    fun resetForTest() { active = null }
    fun installBootIdProviderForTest(provider: () -> String) {}
    fun recordDetection(state: ModeState) {}
    fun activate(mode: WorkMode, bootId: String, source: ActivationSource): Boolean { active = mode; return true }
}
"""}
    fixture_sources = []
    for name, text in fixtures.items():
        path = out / name
        path.write_text(text, encoding="utf-8")
        fixture_sources.append(path)
    sources = [args.source_file.resolve() if args.source_file else
        ROOT / "manager/src/main/java/com/maplesu/core/ui/webui/WebUiModules.kt",
        ROOT / "manager/src/main/java/dev/maplesu/manager/workmode/WorkMode.kt",
        ROOT / "manager/src/test/java/com/maplesu/core/ui/webui/WebUiModulesTest.kt"]
    inputs = [*sources, *fixture_sources, Path(__file__).resolve()]
    digests = {str(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in inputs}
    deps = [cached_jar(*c) for c in [
        ("org.jetbrains.kotlin", "kotlin-stdlib", "2.4.20"),
        ("org.jetbrains", "annotations", "13.0"),
        ("org.jetbrains.kotlinx", "kotlinx-coroutines-core-jvm", "1.11.0"),
        ("junit", "junit", "4.13.2"), ("org.hamcrest", "hamcrest-core", "1.3")]]
    compiler = cached_jar("org.jetbrains.kotlin", "kotlin-compiler-embeddable", "2.4.20")
    java = shutil.which("java")
    if not java:
        parser.error("Java 21 is required")
    jar = out / "tests.jar"
    cp = os.pathsep.join(map(str, deps))
    commands = [("compile", [java, "-Xmx256m", "-cp", os.pathsep.join(map(str, [compiler, *deps])),
        "org.jetbrains.kotlin.cli.jvm.K2JVMCompiler", "-no-stdlib", "-no-reflect", "-nowarn", "-jvm-target", "21",
        "-classpath", cp, "-d", str(jar), *map(str, [*sources, *fixture_sources])]),
        ("test", [java, "-Xmx128m", "-cp", str(jar) + os.pathsep + cp, "org.junit.runner.JUnitCore",
            "com.maplesu.core.ui.webui.WebUiModulesTest"])]
    steps = []
    output = ""
    for label, command in commands:
        result = subprocess.run(command, cwd=ROOT, capture_output=True, text=True,
                                encoding="utf-8", errors="replace", timeout=55)
        output = result.stdout + result.stderr
        (out / (label + ".log")).write_text(output, encoding="utf-8")
        steps.append(dict(label=label, argv=command, exitCode=result.returncode))
        print(label, result.returncode, output, flush=True)
        if result.returncode:
            break
    stable = all(hashlib.sha256(Path(p).read_bytes()).hexdigest() == sha for p, sha in digests.items())
    count = re.search(r"OK \((\d+) tests?\)", output)
    passed = len(steps) == 2 and all(s["exitCode"] == 0 for s in steps) and stable
    receipt = dict(passed=passed, utc=datetime.now(timezone.utc).isoformat(), sourceSha256=digests,
        inputsUnchanged=stable, tests=int(count[1]) if count else None, commands=steps,
        scope="Complete production WebUiModules and WorkMode, real coroutines and test class. Repository/model/ModeRuntime are boundary fixtures; the health watch throws on any access. No APK build or device acceptance.")
    (out / "RESULT.json").write_text(json.dumps(receipt, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
