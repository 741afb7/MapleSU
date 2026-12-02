"""Exercise the production SDK-version observation and complete Navigator on JVM boundary fixtures."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
import native_toolchain
sys.path.insert(0, str(ROOT / "tools/specgen"))
from specgen.product import cached_jar


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    deps = [cached_jar(*item) for item in [
        ("org.jetbrains.kotlin", "kotlin-stdlib", "2.4.20"), ("org.jetbrains", "annotations", "13.0"),
        ("org.jetbrains.kotlinx", "kotlinx-coroutines-core-jvm", "1.11.0"),
        ("junit", "junit", "4.13.2"), ("org.hamcrest", "hamcrest-core", "1.3"), ("org.json", "json", "20240303")]]
    java = native_toolchain.jdk_tool("java")
    compiler = cached_jar("org.jetbrains.kotlin", "kotlin-compiler-embeddable", "2.4.20")
    main = ROOT / "manager/src/main/java"
    fixture = ROOT / "manager/src/test/resources/sdk-upgrade-entry-jvm"
    sources = [main / path for path in [
        "dev/maplesu/manager/runtime/ultra/UltraSdkUpgradeRequirement.kt",
        "dev/maplesu/manager/runtime/ultra/UltraReceipt.kt",
        "dev/maplesu/manager/runtime/ultra/UltraAuthorizationResult.kt",
        "dev/maplesu/manager/runtime/ultra/UltraEnvironmentUpgradePolicy.kt",
        "com/maplesu/core/ui/navigation3/Navigator.kt",
        "com/maplesu/core/ui/navigation3/SdkUpgradeNavigationPolicy.kt",
        "com/maplesu/core/ui/navigation3/SdkUpgradeRedirect.kt",
        "com/maplesu/core/ui/viewmodel/MainNavigationPolicy.kt"]]
    sources += sorted((fixture / "fixtures").glob("*.kt")) + [fixture / "SdkUpgradeEntryJvmTest.kt",
        ROOT / "manager/src/test/java/com/maplesu/core/ui/viewmodel/MainNavigationPolicyTest.kt"]
    digests = {str(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in sources}
    cp = os.pathsep.join(map(str, deps))
    jar = out / "tests.jar"
    commands = [[str(java), "-Xmx768m", "-cp", os.pathsep.join(map(str, [compiler] + deps)),
                 "org.jetbrains.kotlin.cli.jvm.K2JVMCompiler", "-no-stdlib", "-no-reflect", "-nowarn",
                 "-jvm-target", "21", "-classpath", cp, "-d", str(jar), *map(str, sources)],
                [str(java), "-cp", str(jar) + os.pathsep + cp, "org.junit.runner.JUnitCore",
                 "com.maplesu.core.ui.navigation3.SdkUpgradeEntryJvmTest",
                 "com.maplesu.core.ui.viewmodel.MainNavigationPolicyTest"]]
    for name, command in zip(["compile", "tests"], commands):
        result = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
        log = result.stdout + result.stderr
        (out / (name + ".log")).write_text(log, encoding="utf-8")
        print(log)
        if result.returncode: break
    unchanged = all(hashlib.sha256(Path(p).read_bytes()).hexdigest() == h for p, h in digests.items())
    (out / "RESULT.json").write_text(json.dumps(dict(passed=result.returncode == 0 and unchanged,
        exitCode=result.returncode, sourcesUnchanged=unchanged, sources=digests,
        scope="Production receipt, version policy, upgrade requirement and Navigator; Android/Compose/nav-container/mode lifecycle boundaries are JVM fixtures.",
        deviceTestsPerformed=False), indent=2) + "\n", encoding="utf-8")
    raise SystemExit(result.returncode if unchanged else 1)


if __name__ == "__main__": main()
