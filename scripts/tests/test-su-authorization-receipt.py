"""Run the production authorization JSON writer against real cJSON allocation faults."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import subprocess


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[2]
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=False)
    names = ["runtime/ultra/bridge/su_authorization_receipt.h",
             "runtime/maplesu-sdk/sdk/src/module/su_redirect_tu/su_auth_result_private.h",
             "runtime/maplesu-sdk/sdk/src/module/su_redirect_tu/su_uid_write_result_private.h",
             "runtime/maplesu-sdk/sdk/include/maplesu_request_private.h",
             "runtime/ultra/third_party/cJSON/cJSON.cpp", "runtime/ultra/third_party/cJSON/cJSON.h",
             "runtime/tests/ultra_su_authorization_receipt_test.cpp", "scripts/tests/test-su-authorization-receipt.py"]

    def hashes():
        return {name: hashlib.sha256((root / name).read_bytes()).hexdigest() for name in names}

    before = hashes()
    docker = ["docker", "run", "--rm", "--pull", "never", "--network", "none", "--read-only",
              "--cpus", "1", "--memory", "512m", "--tmpfs", "/tmp:rw,size=32m",
              "-e", "ASAN_OPTIONS=detect_leaks=1", "-e", "UBSAN_OPTIONS=halt_on_error=1",
              "--mount", f"type=bind,source={root},target=/repo,readonly",
              "--mount", f"type=bind,source={out},target=/case", "-w", "/case",
              "sha256:272ada1e61c525116032246df2a790d1ccec1804b7a9e0b09203c5e650dcb78e"]
    includes = ["/repo/runtime/ultra/bridge", "/repo/runtime/ultra/third_party/cJSON",
                "/repo/runtime/maplesu-sdk/include", "/repo/runtime/maplesu-sdk/sdk/include"]
    compile_argv = ["g++", "-std=c++17", "-O1", "-g", "-pthread", "-Wno-attributes",
                    "-fsanitize=address,undefined", "-fno-omit-frame-pointer", "-fno-pie", "-no-pie",
                    *["-I" + name for name in includes],
                    "/repo/runtime/tests/ultra_su_authorization_receipt_test.cpp",
                    "/repo/runtime/ultra/third_party/cJSON/cJSON.cpp",
                    "-o", "su-authorization-receipt.test"]
    records = []
    for label, argv in [("compile", compile_argv), ("run", ["./su-authorization-receipt.test"])]:
        result = subprocess.run(docker + argv, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=55)
        output = result.stdout + result.stderr
        (out / f"{label}.log").write_text(output, encoding="utf-8")
        print(label, result.returncode, output[-9000:], flush=True)
        records.append(dict(label=label, argv=docker + argv, exitCode=result.returncode))
        if result.returncode:
            break
    after = hashes()
    passed = len(records) == 2 and all(record["exitCode"] == 0 for record in records) and before == after
    record = dict(utc=datetime.now(timezone.utc).isoformat(), passed=passed, inputsUnchanged=before == after,
                  sourceSha256=before, commands=records, deviceOperations=0, formalBuild=False,
                  scope="Actual inline authorization receipt writer, private TLS getter, real cJSON and injected cJSON/new allocation failures. No native mutation, kernel or device execution.")
    (out / "RESULT.json").write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    raise SystemExit(0 if passed else 1)


if __name__ == "__main__":
    main()
