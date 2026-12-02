"""Run the production boot SDK session/install state machines on the host JVM."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
from datetime import datetime, timezone

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "tools/specgen"))
import native_toolchain
from specgen.product import cached_jar


def direct_host(out, session_source):
    """Compile the full state machine and real receipt without stale Manager classes."""
    out.mkdir(parents=True, exist_ok=False)
    inputs = out / "inputs"
    inputs.mkdir()
    ultra = ROOT / "manager/src/main/java/dev/maplesu/manager/runtime/ultra"
    test_root = ROOT / "manager/src/test/java/dev/maplesu/manager/runtime/ultra"
    tests = ["UltraBootSdkInstallTest", "UltraBootSdkSessionTest"]
    originals = [session_source, ultra / "UltraReceipt.kt", ultra / "UltraAuthorizationResult.kt",
                 *[test_root / (test + ".kt") for test in tests], ultra / "UltraSuChannel.kt",
                 Path(__file__).resolve()]
    hashes = {str(path): hashlib.sha256(path.read_bytes()).hexdigest() for path in originals}
    sources = []
    for source in originals[:5]:
        target = inputs / source.name
        target.write_bytes(source.read_bytes())
        sources.append(target)
    su_text = originals[5].read_text(encoding="utf-8-sig")
    start = su_text.index("data class SuExecResult(")
    end = su_text.index("\n}", start) + 2
    fixtures = {
        "SuExecResult.kt": "package dev.maplesu.manager.runtime.ultra\n" + su_text[start:end] + "\n",
        "RuntimeBoundary.kt": 'package dev.maplesu.manager.runtime.ultra\n'
                              'class UltraRuntimeClient { companion object { const val BACKEND = "maplesu_ultra" } }\n',
        "CompatibilityBoundary.kt": 'package dev.maplesu.manager.compat\n'
                                    'object StoredInputs { fun receiptBackend(value: String) = value; '
                                    'fun error(value: String) = value }\n',
    }
    for name, text in fixtures.items():
        target = inputs / name
        target.write_text(text, encoding="utf-8")
        sources.append(target)
    deps = [cached_jar(*item) for item in [
        ("org.jetbrains.kotlin", "kotlin-stdlib", "2.4.20"), ("org.jetbrains", "annotations", "13.0"),
        ("org.jetbrains.kotlinx", "kotlinx-coroutines-core-jvm", "1.11.0"),
        ("junit", "junit", "4.13.2"), ("org.hamcrest", "hamcrest-core", "1.3"),
        ("org.json", "json", "20240303")]]
    compiler = cached_jar("org.jetbrains.kotlin", "kotlin-compiler-embeddable", "2.4.20")
    java = str(native_toolchain.jdk_tool())
    classes = out / "classes"
    classes.mkdir()
    cp = os.pathsep.join(map(str, [classes, *deps]))
    commands = [
        [java, "-Xmx256m", "-cp", os.pathsep.join(map(str, [compiler, *deps])),
         "org.jetbrains.kotlin.cli.jvm.K2JVMCompiler", "-no-stdlib", "-no-reflect", "-nowarn",
         "-jvm-target", "21", "-classpath", cp, "-d", str(classes), *map(str, sources)],
        [java, "-Xmx128m", "-Dfile.encoding=UTF-8", "-cp", cp, "org.junit.runner.JUnitCore",
         *["dev.maplesu.manager.runtime.ultra." + test for test in tests]],
    ]
    steps = []
    for label, command in zip(["compile", "test"], commands):
        result = subprocess.run(command, cwd=ROOT, capture_output=True, text=True,
                                encoding="utf-8", errors="replace", timeout=55)
        output = result.stdout + result.stderr
        (out / (label + ".log")).write_text(output, encoding="utf-8")
        print(output)
        steps.append({"label": label, "exitCode": result.returncode})
        if result.returncode:
            break
    unchanged = all(hashlib.sha256(path.read_bytes()).hexdigest() == hashes[str(path)] for path in originals)
    record = {"recordedAt": datetime.now(timezone.utc).isoformat(), "steps": steps,
              "passed": result.returncode == 0 and unchanged, "inputsUnchanged": unchanged,
              "sourceSha256": hashes,
              "compiledInputSha256": {path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in sources},
              "dependencySha256": {str(path): hashlib.sha256(Path(path).read_bytes()).hexdigest()
                                   for path in [compiler, *deps, java]},
              "deviceAccess": False, "gradleBuild": False,
              "scope": "Complete BootSdkSession/Install, NativeReceipt and authorization parser. Exact SuExecResult declaration; SDK operations, durable marker storage, readbacks and compatibility migration are host fixtures. No device or actual native dispatch is claimed."}
    (out / "RESULT.json").write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    return result.returncode if unchanged else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--direct-host", action="store_true")
    parser.add_argument("--session-source", type=Path,
                        default=ROOT / "manager/src/main/java/dev/maplesu/manager/runtime/ultra/UltraBootSdkSession.kt")
    args = parser.parse_args()
    out = args.out.resolve()
    if args.direct_host:
        return direct_host(out, args.session_source.resolve())
    out.mkdir(parents=True, exist_ok=True)
    product = ROOT / "manager/build/intermediates/built_in_kotlinc/debug/compileDebugKotlin/classes"
    deps = [cached_jar(*item) for item in [
        ("org.jetbrains.kotlin", "kotlin-stdlib", "2.4.20"), ("org.jetbrains", "annotations", "13.0"),
        ("org.jetbrains.kotlinx", "kotlinx-coroutines-core-jvm", "1.11.0"),
        ("org.jetbrains.kotlinx", "kotlinx-serialization-core-jvm", "1.11.0"),
        ("org.jetbrains.kotlinx", "kotlinx-serialization-json-jvm", "1.11.0"),
        ("junit", "junit", "4.13.2"), ("org.hamcrest", "hamcrest-core", "1.3"),
        ("org.json", "json", "20240303")]]
    tests = ["UltraBootSdkInstallTest", "UltraBootSdkSessionTest", "UltraBootSdkRestoreTest"]
    sources = [ROOT / "manager/src/main/java/dev/maplesu/manager/runtime/ultra/UltraBootSdkSession.kt"]
    sources += [ROOT / f"manager/src/test/java/dev/maplesu/manager/runtime/ultra/{test}.kt" for test in tests]
    digests = {path.relative_to(ROOT).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
               for path in sources}
    cp = os.pathsep.join(map(str, [out, product, *deps, native_toolchain.android_jar()]))
    compiler = cached_jar("org.jetbrains.kotlin", "kotlin-compiler-embeddable", "2.4.20")
    java = str(native_toolchain.jdk_tool("java"))
    commands = [
        [java, "-Xmx512m", "-cp", os.pathsep.join(map(str, [compiler, *deps])),
         "org.jetbrains.kotlin.cli.jvm.K2JVMCompiler", "-no-stdlib", "-no-reflect", "-jvm-target", "21",
         "-Xfriend-paths=" + str(product), "-classpath", cp, "-d", str(out), *map(str, sources)],
        [java, "-Dfile.encoding=UTF-8", "-cp", cp, "org.junit.runner.JUnitCore",
         *["dev.maplesu.manager.runtime.ultra." + test for test in tests]],
    ]
    logs = []
    for command in commands:
        result = subprocess.run(command, cwd=ROOT, capture_output=True, text=True,
                                encoding="utf-8", errors="replace", timeout=90)
        logs.append(result.stdout + result.stderr)
        if result.returncode:
            break
    unchanged = all(hashlib.sha256((ROOT / path).read_bytes()).hexdigest() == digest
                    for path, digest in digests.items())
    output = "\n".join(logs)
    (out / "regression.log").write_text(output, encoding="utf-8")
    (out / "verification.json").write_text(json.dumps(dict(
        passed=result.returncode == 0 and unchanged, exitCode=result.returncode, tests=tests,
        deviceAccess=False, inputsUnchanged=unchanged, sources=digests,
    ), indent=2) + "\n", encoding="utf-8")
    print(output)
    return result.returncode if unchanged else 1


if __name__ == "__main__":
    raise SystemExit(main())
