"""Run module SDK dispatch and policy state JUnit tests without Gradle or a device.

Receipt parsing, toggle transactions, policy state and UI status mapping are full
production files. Android transport, installed-item fields and resource IDs are
host fixtures; this runner does not qualify native SDK or device behavior.
"""
import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
from native_toolchain import jdk_tool
sys.path.insert(0, str(ROOT / "tools/specgen"))
from specgen.product import cached_jar

MAIN = ROOT / "manager/src/main/java"
TEST = ROOT / "manager/src/test/java"
ULTRA = MAIN / "dev/maplesu/manager/runtime/ultra"
MODULES = MAIN / "dev/maplesu/manager/modules"
TEST_MODULES = TEST / "dev/maplesu/manager/modules"
UI_STATUS = MAIN / "com/maplesu/core/ui/screen/settings/UltraModulePolicyStatus.kt"
TEST_CLASSES = [
    "dev.maplesu.manager.modules.compat.UltraModuleToggleTransactionTest",
    "dev.maplesu.manager.modules.UltraModulePolicyStateTest",
]

FIXTURES = {
    "RuntimeTransportFixture.kt": '''package dev.maplesu.manager.runtime.ultra
// SDK/Android transport is outside the module transaction unit boundary.
object UltraRuntimeClient { const val BACKEND = "maplesu_ultra" }
''',
    "StoredInputsFixture.kt": '''package dev.maplesu.manager.compat
// No legacy serialized names are used by these direct-dispatch cases.
object StoredInputs {
    fun receiptBackend(value: String): String = value
    fun error(value: String): String = value
}
''',
    "InstalledItemFixture.kt": '''package dev.maplesu.manager.ultra.model
// The complete host interface needs this return type; tests never construct it.
class MapleSuModInstalledItem
''',
}


def digest_bytes(value):
    return hashlib.sha256(value).hexdigest()


def digest(path):
    return digest_bytes(path.read_bytes())


def declaration(text, start):
    first = text.index(start)
    last = text.index("\n}", first) + 2
    return text[first:last] + "\n"


def resource_fixture(text):
    fields = sorted(set(re.findall(r"R\.string\.([A-Za-z_][A-Za-z0-9_]*)", text)))
    if not fields:
        raise ValueError("The production UI status and its tests contain no resource references")
    values = "\n".join(f"        const val {name}: Int = {index}" for index, name in enumerate(fields, 1))
    return "package com.maplesu.core\nobject R {\n    object string {\n" + values + "\n    }\n}\n"


def counts_from_junit(output):
    succeeded = re.search(r"OK \((\d+) tests?\)", output)
    if succeeded:
        total = int(succeeded.group(1))
        return {"tests": total, "passed": total, "failed": 0}
    failed = re.search(r"Tests run:\s*(\d+),\s*Failures:\s*(\d+)", output)
    if failed:
        total, failures = map(int, failed.groups())
        return {"tests": total, "passed": total - failures, "failed": failures}
    return None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", "--out", type=Path, required=True)
    parser.add_argument("--baseline-ref", help="Use this Git commit's ToggleTransaction and PolicyState only")
    args = parser.parse_args()
    out = args.output.resolve()
    out.mkdir(parents=True, exist_ok=False)
    inputs = out / "inputs"
    inputs.mkdir()
    full_files = [
        ULTRA / "UltraReceipt.kt",
        ULTRA / "UltraAuthorizationResult.kt",
        MODULES / "compat/UltraModuleToggleTransaction.kt",
        MODULES / "UltraModulePolicyState.kt",
        UI_STATUS,
        TEST_MODULES / "compat/UltraModuleToggleTransactionTest.kt",
        TEST_MODULES / "UltraModulePolicyStateTest.kt",
    ]
    interface = MODULES / "compat/UltraModuleHost.kt"
    su_channel = ULTRA / "UltraSuChannel.kt"
    originals = full_files + [interface, su_channel, Path(__file__).resolve()]
    snapshots = {path: path.read_bytes() for path in originals}
    before = {str(path): digest_bytes(value) for path, value in snapshots.items()}
    compile_snapshots = dict(snapshots)
    origins = {path.name: {"kind": "current", "path": str(path)} for path in full_files}
    baseline_commit = None
    if args.baseline_ref:
        resolved = subprocess.run(["git", "-C", str(ROOT), "rev-parse", "--verify", "--end-of-options",
                                   args.baseline_ref + "^{commit}"], capture_output=True, check=True, text=True)
        baseline_commit = resolved.stdout.strip()
        for path in full_files[2:4]:
            relative = path.relative_to(ROOT).as_posix()
            selected = subprocess.run(["git", "-C", str(ROOT), "show", baseline_commit + ":" + relative],
                                      capture_output=True, check=True)
            compile_snapshots[path] = selected.stdout
            origins[path.name] = {"kind": "git-baseline", "path": relative,
                                  "requestedRef": args.baseline_ref, "commit": baseline_commit}
    sources = []
    for path in full_files:
        target = inputs / path.name
        target.write_bytes(compile_snapshots[path])
        sources.append(target)
    extracts = {
        "UltraModuleHost.kt": (
            "package dev.maplesu.manager.modules.compat\n"
            "import dev.maplesu.manager.ultra.model.MapleSuModInstalledItem\n"
            "import dev.maplesu.manager.runtime.ultra.NativeReceipt\n" +
            declaration(snapshots[interface].decode("utf-8-sig"), "interface UltraModuleHost {")
        ),
        "SuExecResult.kt": (
            "package dev.maplesu.manager.runtime.ultra\n" +
            declaration(snapshots[su_channel].decode("utf-8-sig"), "data class SuExecResult(")
        ),
    }
    resource_text = "\n".join(snapshots[path].decode("utf-8-sig") for path in full_files)
    fixtures = {**FIXTURES, "ResourceIdsFixture.kt": resource_fixture(resource_text)}
    for name, text in {**fixtures, **extracts}.items():
        target = inputs / name
        target.write_text(text, encoding="utf-8")
        sources.append(target)
    deps = [cached_jar(*item) for item in [
        ("org.jetbrains.kotlin", "kotlin-stdlib", "2.4.20"),
        ("org.jetbrains", "annotations", "13.0"),
        ("org.jetbrains.kotlinx", "kotlinx-coroutines-core-jvm", "1.11.0"),
        ("org.json", "json", "20240303"),
        ("junit", "junit", "4.13.2"),
        ("org.hamcrest", "hamcrest-core", "1.3"),
    ]]
    compiler = cached_jar("org.jetbrains.kotlin", "kotlin-compiler-embeddable", "2.4.20")
    java = str(jdk_tool())
    classes = out / "classes"
    classes.mkdir()
    cp = os.pathsep.join(map(str, deps))
    compile_command = [str(java), "-Xmx256m", "-cp", os.pathsep.join(map(str, [compiler] + deps)),
                       "org.jetbrains.kotlin.cli.jvm.K2JVMCompiler", "-no-stdlib", "-no-reflect",
                       "-nowarn", "-jvm-target", "21", "-classpath", cp, "-d", str(classes),
                       *map(str, sources)]
    compiled = subprocess.run(compile_command, capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=55)
    (out / "compile.stdout.log").write_text(compiled.stdout, encoding="utf-8")
    (out / "compile.stderr.log").write_text(compiled.stderr, encoding="utf-8")
    execute_command = [str(java), "-Xmx128m", "-Dfile.encoding=UTF-8", "-cp",
                       os.pathsep.join([str(classes), cp]), "org.junit.runner.JUnitCore", *TEST_CLASSES]
    execution = None
    if compiled.returncode == 0:
        execution = subprocess.run(execute_command, capture_output=True, text=True, encoding="utf-8",
                                   errors="replace", timeout=55)
        (out / "test.stdout.log").write_text(execution.stdout, encoding="utf-8")
        (out / "test.stderr.log").write_text(execution.stderr, encoding="utf-8")
    output = "" if execution is None else execution.stdout + execution.stderr
    counts = counts_from_junit(output)
    after = {str(path): digest(path) for path in originals}
    result = {
        "recordedAt": datetime.now(timezone.utc).isoformat(),
        "compileCommand": compile_command,
        "testCommand": execute_command if execution is not None else None,
        "compileExitCode": compiled.returncode,
        "testExitCode": None if execution is None else execution.returncode,
        "counts": counts,
        "sourceSha256": before,
        "sourceUnchanged": before == after,
        "baselineRef": args.baseline_ref,
        "baselineCommit": baseline_commit,
        "compiledSourceOrigins": origins,
        "compiledInputSha256": {path.name: digest(path) for path in sources},
        "dependencySha256": {str(path): digest(Path(path)) for path in [compiler, *deps, java]},
        "productionFullFiles": [str(path.relative_to(ROOT)) for path in full_files[:5]],
        "fullTestFiles": [str(path.relative_to(ROOT)) for path in full_files[5:]],
        "productionExtracts": {
            "UltraModuleHost": "Complete interface from UltraModuleHost.kt; adapters and execution gate excluded",
            "SuExecResult": "Complete declaration from UltraSuChannel.kt",
        },
        "fixtures": list(fixtures),
        "deviceAccess": False,
        "gradleBuild": False,
        "deviceAcceptanceQualified": False,
        "scope": "Full production receipt parsing, module toggle, policy state and UI status mapping with both complete JUnit test classes; Android/SDK transport, installed-item fields, compatibility migration and UI resource numeric IDs are fixtures.",
    }
    result["passed"] = (compiled.returncode == 0 and execution is not None and execution.returncode == 0
                        and counts is not None and counts["failed"] == 0 and before == after)
    (out / "RESULT.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(compiled.stdout + compiled.stderr + output)
    print(json.dumps({key: result[key] for key in ["compileExitCode", "testExitCode", "counts", "sourceUnchanged", "passed"]}))
    raise SystemExit(0 if result["passed"] else compiled.returncode or (execution.returncode if execution else 1) or 2)


if __name__ == "__main__":
    main()
