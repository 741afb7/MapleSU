"""Run production SU startup and deadline code without Android or device access."""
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
    args = parser.parse_args()
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=False)
    sources = [ROOT / p for p in [
        "manager/src/main/java/com/maplesu/core/ui/viewmodel/SuperuserStartupLoader.kt",
        "manager/src/main/java/dev/maplesu/manager/runtime/BoundedPageRead.kt",
        "manager/src/main/java/dev/maplesu/manager/workmode/WorkMode.kt",
        "manager/src/test/java/com/maplesu/core/ui/viewmodel/SuperuserStartupLoaderTest.kt",
        "manager/src/test/java/com/maplesu/core/ui/viewmodel/SuperuserDeadlineLifecycleTest.kt"]]
    inputs = [*sources, Path(__file__).resolve()]
    digests = {p.relative_to(ROOT).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() for p in inputs}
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
        "-classpath", cp, "-d", str(jar), *map(str, sources)]),
        ("test", [java, "-Xmx128m", "-cp", str(jar) + os.pathsep + cp, "org.junit.runner.JUnitCore",
            "com.maplesu.core.ui.viewmodel.SuperuserStartupLoaderTest",
            "com.maplesu.core.ui.viewmodel.SuperuserDeadlineLifecycleTest"])]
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
    stable = all(hashlib.sha256((ROOT / p).read_bytes()).hexdigest() == sha for p, sha in digests.items())
    count = re.search(r"OK \((\d+) tests?\)", output)
    passed = len(steps) == 2 and all(s["exitCode"] == 0 for s in steps) and stable
    receipt = dict(passed=passed, utc=datetime.now(timezone.utc).isoformat(), sourceSha256=digests,
        inputsUnchanged=stable, tests=int(count[1]) if count else None, commands=steps,
        scope="Complete production SuperuserStartupLoader, BoundedPageRead and WorkMode; real coroutines. No Android, APK build or device acceptance.")
    (out / "RESULT.json").write_text(json.dumps(receipt, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
