"""Execute extracted management publication bodies with kernel boundary seams."""
import argparse
from contextlib import redirect_stdout
import io
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
ROOT = Path(__file__).resolve().parents[5]
PROTOCOL = ROOT / "runtime/ultra/authorization/request_protocol.h"
SOURCE = ROOT / "runtime/ultra/identity/kernel/manager_management.c"


def extract(source, marker):
    start = source.index(marker)
    opening = source.index("{", start)
    depth, end = 1, opening + 1
    while depth:
        depth += (source[end] == "{") - (source[end] == "}")
        end += 1
    return source[start:end]


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=SOURCE)
    parser.add_argument("--protocol", type=Path, default=PROTOCOL)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--cc", type=Path, default=Path(os.environ.get("BRIDGE_FIXTURE_CC", "C:/msys64/ucrt64/bin/gcc.exe" if os.name == "nt" else "cc")))
    args = parser.parse_args(argv)
    protocol = args.protocol.resolve()
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    source_bytes = args.source.read_bytes()
    source = source_bytes.decode("utf-8").replace("\r\n", "\n")
    markers = [
        "u64 msu_management_capabilities(",
        "static void msu_management_clear_resource(",
        "static int msu_management_release(",
        "static int msu_management_patch_text_locked(",
        "static bool msu_publication_code(",
        "static int msu_publication_release_control(",
        "static int msu_publication_publish(",
        "static int msu_publication_disable(",
        "static void msu_publication_cpu_rendezvous(",
        "static int msu_publication_gate_grace(",
        "static int msu_publication_retire(",
        "static void msu_runtime_construction_unlock(",
        "static int msu_runtime_construction_lock(",
        "int msu_runtime_service_alloc(",
    ]
    optional = "static int msu_publication_resident_claim("
    if optional in source:
        markers.insert(6, optional)
    functions = "\n\n".join(extract(source, marker) for marker in markers)
    fixture = (HERE / "fixtures/management_publication_resident.c").read_text(encoding="utf-8")
    # Host pointer carrier seam only: Windows LLP64 -> uintptr_t.
    generated = re.sub(r"\bunsigned long\b", "uintptr_t", fixture.replace("// EXACT_PRODUCTION", functions))
    c_file, binary = out / "publication_contract.c", out / "publication_contract.exe"
    c_file.write_text(generated, encoding="utf-8", newline="\n")
    command = [str(args.cc), "-std=gnu11", "-O1", "-Wall", "-Wextra", "-Werror",
               "-Wno-unused-function", "-Wno-unused-variable", "-Wno-unused-but-set-variable",
               "-I", str(protocol.parent), str(c_file), "-static", "-o", str(binary)]
    env = dict(os.environ)
    env["PATH"] = str(args.cc.parent) + os.pathsep + env.get("PATH", "")
    build = subprocess.run(command, capture_output=True, env=env, timeout=30)
    (out / "compile.stdout").write_bytes(build.stdout)
    (out / "compile.stderr").write_bytes(build.stderr)
    cases = []
    if build.returncode == 0:
        for name in ("construction", "publish-retire", "claim-write-error", "claim-no-write-error", "existing-probe",
                     "disabled-probe", "later-probe", "references", "private-return", "grace-error",
                     "resource-release-error", "control-release-error"):
            run = subprocess.run([str(binary), name], capture_output=True, env=env, timeout=5)
            (out / (name + ".stdout")).write_bytes(run.stdout)
            (out / (name + ".stderr")).write_bytes(run.stderr)
            cases.append({"name": name, "exitCode": run.returncode,
                          "stdout": run.stdout.decode(errors="replace"), "stderr": run.stderr.decode(errors="replace")})
    source_after = args.source.read_bytes()
    report = {"source": str(args.source.resolve()), "sourceSha256": hashlib.sha256(source_bytes).hexdigest(),
              "sourceAfterSha256": hashlib.sha256(source_after).hexdigest(), "sourceUnchanged": source_bytes == source_after,
              "runnerSha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
              "generatedSha256": hashlib.sha256(c_file.read_bytes()).hexdigest(),
              "fixtureSha256": hashlib.sha256((HERE / "fixtures/management_publication_resident.c").read_bytes()).hexdigest(),
              "protocolSha256": hashlib.sha256(protocol.read_bytes()).hexdigest(), "command": command,
              "extracted": markers, "compileExitCode": build.returncode, "cases": cases,
              "passed": source_bytes == source_after and build.returncode == 0 and len(cases) == 12 and all(case["exitCode"] == 0 for case in cases),
              "scope": "Unmodified production capability/construction/patch/publication/disable/retire/resource-clear/resource-release/control-release bodies; explicit locks, probe registry, memory protection, patch/readback, allocator, module release and RCU/CPU boundary seams. No target execution qualification."}
    (out / "RESULT.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False))
    return 0 if report["passed"] else 1


class ManagementPublicationResidentChecks(unittest.TestCase):
    def test_real_resident_publication_lifecycle(self):
        with tempfile.TemporaryDirectory(prefix="bridge-resident-publication-") as directory:
            captured = io.StringIO()
            with redirect_stdout(captured):
                result = main(["--out", directory])
            errors = (Path(directory) / "compile.stderr").read_text(errors="replace")
            self.assertEqual(result, 0, captured.getvalue() + errors)


if __name__ == "__main__":
    if any(argument in ("--source", "--protocol", "--out", "--cc", "--help") for argument in sys.argv[1:]):
        sys.exit(main())
    unittest.main()
