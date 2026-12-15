"""Verify TaskProfile tables in the actual generator's final materializer input."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools/specgen"))
from specgen import product


def identity(path):
    path = Path(path).resolve(strict=True)
    with path.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    return dict(path=str(path), bytes=path.stat().st_size, sha256=digest)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--kernel", type=Path, required=True, help="Unmodified raw arm64 Image")
    parser.add_argument("--assets", type=Path, default=ROOT / "manager/src/main/assets")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=False)
    fixture = ROOT / "scripts/fixtures/current-claim/TaskProfileDeliveryTest.kt"
    sources = sorted((ROOT / "manager/src/main/java/dev/maplesu/manager/ultrakernel").glob("*.kt"))
    before = [identity(path) for path in [args.kernel, fixture, Path(__file__), *sources]]
    assets = [identity(path) for path in sorted(args.assets.rglob("*")) if path.is_file()]
    product.HOST_CACHE = args.out / "product-cache"
    java, runtime, dependencies = product._host_runtime()
    cp = str(runtime) + os.pathsep + dependencies
    compiler = [product.cached_jar(*row) for row in (
        ("org.jetbrains.kotlin", "kotlin-compiler-embeddable", "2.4.20"),
        ("org.jetbrains.kotlin", "kotlin-stdlib", "2.4.20"),
        ("org.jetbrains", "annotations", "13.0"),
        ("org.jetbrains.kotlinx", "kotlinx-coroutines-core-jvm", "1.11.0"))]
    test = args.out / "test.jar"
    commands = [
        [java, "-Xmx768m", "-cp", os.pathsep.join(map(str, compiler)),
         "org.jetbrains.kotlin.cli.jvm.K2JVMCompiler", *product.JVM_FLAGS,
         "-Xfriend-paths=" + str(runtime), "-classpath", cp, "-d", str(test), str(fixture)],
        [java, "-Xmx768m", "-cp", str(test) + os.pathsep + cp,
         "dev.maplesu.manager.ultrakernel.TaskProfileDeliveryTestKt", str(args.kernel.resolve()),
         str(args.assets.resolve()), str((args.out / "delivery.txt").resolve())]]
    receipt = dict(runtime=identity(runtime), inputs=before, assets=assets, commands=[], deviceExecuted=False)
    for index, command in enumerate(commands):
        result = subprocess.run(command, cwd=ROOT, capture_output=True, timeout=240)
        log = args.out / ("step-%d.log" % index)
        log.write_bytes(result.stdout + result.stderr)
        print(log.read_text(encoding="utf-8", errors="replace"), end="", flush=True)
        receipt["commands"].append(dict(argv=command, exitCode=result.returncode, log=identity(log)))
        if result.returncode:
            break
    receipt["inputsUnchanged"] = all(identity(row["path"]) == row for row in before + assets)
    receipt["passed"] = (len(receipt["commands"]) == 2 and receipt["inputsUnchanged"] and
                         all(row["exitCode"] == 0 for row in receipt["commands"]))
    (args.out / "RESULT.json").write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    return 0 if receipt["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
