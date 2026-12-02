"""Compile exact production cold-owner transport with a syscall/identity host seam."""
import argparse
import datetime
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
SDK = ROOT / "runtime/maplesu-sdk/sdk"
IMAGE = "sha256:272ada1e61c525116032246df2a790d1ccec1804b7a9e0b09203c5e650dcb78e"


def body(text, signature):
    start = text.index(signature)
    opening = text.index("{", start)
    tokens = re.compile(r'//[^\n]*|/\*[\s\S]*?\*/|"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'|[{}]')
    depth = 0
    for token in tokens.finditer(text, opening):
        if token[0] == "{":
            depth += 1
        elif token[0] == "}":
            depth -= 1
            if not depth:
                return text[start:token.end()]
    raise AssertionError(signature)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--source", type=Path, help="Replay a preserved production source")
    args = parser.parse_args()
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=False)
    source = args.source.resolve() if args.source else SDK / "src/kernel_request/module_base_kernel_request.cpp"
    fixture = ROOT / "runtime/tests/ultra_owner_absence_test.cpp"
    paths = [source, fixture, Path(__file__), SDK / "include/maplesu_request_private.h",
             ROOT / "runtime/maplesu-sdk/include/module_err_def.h",
             ROOT / "runtime/ultra/authorization/request_protocol.h"]
    def hashes():
        return {str(path): hashlib.sha256(path.read_bytes()).hexdigest() for path in paths}
    before = hashes()
    text = source.read_text(encoding="utf-8-sig")
    (out / "production.inc").write_text("\n\n".join(body(text, prefix) for prefix in
        ["static int64_t dispatch_kernel_request(", "KModErr owner_raw_exchange("]) + "\n", encoding="utf-8")
    (out / "test_absence.cpp").write_bytes(fixture.read_bytes())
    docker = ["docker", "run", "--rm", "--pull", "never", "--network", "none", "--read-only",
              "--tmpfs", "/tmp:rw,size=32m", "--mount", f"type=bind,source={ROOT},target=/repo,readonly",
              "--mount", f"type=bind,source={out},target=/work", "-w", "/work", IMAGE]
    rows = []
    for name, command in [
        ("compile", docker + ["g++", "-std=c++20", "-O1", "-pthread", "-I/work",
                             "-I/repo/runtime/maplesu-sdk/sdk/include", "-I/repo/runtime/maplesu-sdk/include",
                             "test_absence.cpp", "-o", "test_absence"]),
        ("test", docker + ["./test_absence"]),
    ]:
        result = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
        (out / (name + ".log")).write_text(result.stdout + result.stderr, encoding="utf-8")
        rows.append(dict(name=name, argv=command, exitCode=result.returncode))
        print(name, result.returncode, result.stdout + result.stderr)
        if result.returncode:
            break
    stable = hashes() == before
    row = dict(utc=datetime.datetime.now(datetime.timezone.utc).isoformat(),
               passed=result.returncode == 0 and stable, inputs=before, inputsUnchanged=stable,
               commands=rows, deviceCalls=0,
               scope="Exact dispatch_kernel_request and owner_raw_exchange. Syscall, current identity and deadline are host seams. "
                     "NO_BOOT denotes no response to this cold query; it does not distinguish physical absence from pre-response bootstrap failure.")
    (out / "RESULT.json").write_text(json.dumps(row, indent=2) + "\n", encoding="utf-8")
    return 0 if row["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
