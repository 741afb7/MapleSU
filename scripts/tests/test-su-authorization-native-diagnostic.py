"""Run the real SU authorization receipt parser and scalar diagnostic projection on the JVM."""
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


def block(source, marker):
    start = source.index(marker)
    opening = source.index("{", start)
    tokens = re.compile(r'//[^\n]*|/\*[\s\S]*?\*/|"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'|[{}]')
    depth = 0
    for token in tokens.finditer(source, opening):
        if token[0] == "{":
            depth += 1
        elif token[0] == "}":
            depth -= 1
            if depth == 0:
                return source[start:token.end()]
    raise AssertionError("Unclosed production declaration: " + marker)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    source_dir = out / "sources"
    source_dir.mkdir(exist_ok=True)
    paths = [ROOT / name for name in [
        "manager/src/main/java/dev/maplesu/manager/runtime/ultra/UltraAuthorizationResult.kt",
        "manager/src/main/java/dev/maplesu/manager/runtime/ultra/UltraAuthorizationAttempt.kt",
        "manager/src/main/java/dev/maplesu/manager/runtime/ultra/UltraReceipt.kt",
        "manager/src/main/java/dev/maplesu/manager/runtime/ultra/UltraSuChannel.kt",
        "manager/src/main/java/dev/maplesu/manager/runtime/ultra/UltraSelfWhitelist.kt",
        "manager/src/main/java/dev/maplesu/manager/runtime/ultra/UltraSdkLogging.kt",
        "manager/src/test/java/dev/maplesu/manager/runtime/ultra/UltraAuthorizationResultTest.kt",
        "manager/src/test/java/dev/maplesu/manager/runtime/ultra/UltraAuthorizationNativeDiagnosticTest.kt",
        "scripts/tests/test-su-authorization-native-diagnostic.py",
    ]]
    hashes = {str(path.relative_to(ROOT)).replace("\\", "/"): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in paths}
    texts = [path.read_text(encoding="utf-8-sig") for path in paths]
    sources = paths[:3] + paths[6:8]
    redact = re.search(r'    private val KEY_LIKE = [^\n]+', texts[5])[0] + "\n" + re.search(
        r'    fun redact\(text: String\?\): String = [^\n]+', texts[5])[0]
    error = texts[4][texts[4].index("internal fun NativeReceipt.suAuthWriteError()") :].strip()
    fixture = source_dir / "RuntimeBoundary.kt"
    fixture.write_text("package dev.maplesu.manager.runtime.ultra\n" +
        'class UltraRuntimeClient { companion object { const val BACKEND = "maplesu_ultra" } }\n' +
        block(texts[3], "data class SuExecResult(") + "\n" + error +
        "\nobject UltraSdkLogging {\n" + redact + "\n}\n", encoding="utf-8")
    stored = source_dir / "StoredInputs.kt"
    stored.write_text("package dev.maplesu.manager.compat\nobject StoredInputs {\n" +
        " fun receiptBackend(value: String) = value\n fun error(value: String) = value\n}\n", encoding="utf-8")
    sources += [fixture, stored]
    deps = [cached_jar(*item) for item in [("org.jetbrains.kotlin", "kotlin-stdlib", "2.4.20"),
        ("org.jetbrains", "annotations", "13.0"), ("org.jetbrains.kotlinx", "kotlinx-coroutines-core-jvm", "1.11.0"),
        ("org.json", "json", "20240303"),
        ("junit", "junit", "4.13.2"), ("org.hamcrest", "hamcrest-core", "1.3")]]
    compiler = cached_jar("org.jetbrains.kotlin", "kotlin-compiler-embeddable", "2.4.20")
    java = str(jdk_tool())
    classes = out / "classes"
    classes.mkdir(exist_ok=True)
    cp = os.pathsep.join(map(str, [classes, *deps]))
    commands = [("compile", [java, "-Xmx256m", "-cp", os.pathsep.join(map(str, [compiler, *deps])),
        "org.jetbrains.kotlin.cli.jvm.K2JVMCompiler", "-no-stdlib", "-no-reflect", "-nowarn", "-jvm-target", "21",
        "-classpath", cp, "-d", str(classes), *map(str, sources)]),
        ("test", [java, "-Xmx128m", "-cp", cp, "org.junit.runner.JUnitCore",
            "dev.maplesu.manager.runtime.ultra.UltraAuthorizationResultTest",
            "dev.maplesu.manager.runtime.ultra.UltraAuthorizationNativeDiagnosticTest"])]
    steps = []
    for label, command in commands:
        result = subprocess.run(command, cwd=ROOT, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=55)
        output = result.stdout + result.stderr
        (out / (label + ".log")).write_text(output, encoding="utf-8")
        steps.append(dict(label=label, exitCode=result.returncode, argv=command))
        print(label, result.returncode, output, flush=True)
        if result.returncode:
            break
    stable = all(hashlib.sha256((ROOT / path).read_bytes()).hexdigest() == digest for path, digest in hashes.items())
    passed = len(steps) == 2 and all(step["exitCode"] == 0 for step in steps) and stable
    (out / "RESULT.json").write_text(json.dumps(dict(passed=passed, utc=datetime.now(timezone.utc).isoformat(),
        inputsUnchanged=stable, sourceSha256=hashes, commands=steps, deviceOperations=0, sdkBuild=False, apkBuild=False,
        scope="Complete production UltraAuthorizationResult, UltraAuthorizationAttempt and UltraReceipt; extracted real SuExecResult, suAuthWriteError and logging redaction. BACKEND constant and StoredInputs identity normalization are host boundaries. No native execution or device result asserted."), indent=2) + "\n", encoding="utf-8")
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
