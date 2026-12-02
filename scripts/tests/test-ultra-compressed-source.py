"""Replay the production boot source wrapper; kernel APIs and XZ decoding are explicit host stubs."""
import argparse
import hashlib
import json
import lzma
import os
from pathlib import Path
import struct
import subprocess
import sys

from unicorn import Uc, UC_ARCH_ARM64, UC_MODE_ARM, UC_HOOK_CODE
from unicorn import UC_PROT_READ as R, UC_PROT_WRITE as W, UC_PROT_EXEC as X
from unicorn import arm64_const as reg

ROOT = Path(__file__).resolve().parents[2]
sys.dont_write_bytecode = True
BASE, STACK, HEAP = 0x100000000, 0x200000000, 0x300000000


def identity(path):
    path = Path(path).resolve(strict=True)
    with path.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    return dict(path=str(path), bytes=path.stat().st_size, sha256=digest)


def replay(folder, scenario):
    facts = json.loads((folder / "FIXTURE.json").read_bytes())
    encoded = (folder / "encoded.xz").read_bytes()
    original = (folder / "original.bin").read_bytes()
    assert facts["encodedBytes"] == len(encoded) and facts["sourceBytes"] == len(original)
    assert encoded[7] == 1  # XZ stream check is CRC32, supported by the target decoder.
    if scenario == "corrupt-xz":
        encoded = bytes([encoded[0] ^ 1]) + encoded[1:]
    uc = Uc(UC_ARCH_ARM64, UC_MODE_ARM)
    uc.mem_map(BASE, 0x40000, R | W | X)
    uc.mem_map(STACK, 0x10000, R | W)
    uc.mem_write(BASE + 0x10000, (folder / "boot-start.bin").read_bytes())
    offsets = (0x9000, 0xa000, 0xc000)
    split = (len(encoded) // 3, len(encoded) // 3, len(encoded) - 2 * (len(encoded) // 3))
    cursor = 0
    for index, (offset, size) in enumerate(zip(offsets, split)):
        assert 0 < size <= 4096
        uc.mem_write(BASE + offset, encoded[cursor:cursor + size])
        uc.mem_write(BASE + 0x8000 + index * 8, struct.pack("<II", offset, size))
        cursor += size
    uc.mem_protect(BASE, 0x40000, R | X)
    addresses = {name: BASE + offset for name, offset in dict(native=0x20000, start=0x21000,
        allocate=0x22000, release=0x23000, initialize=0x24000, run=0x25000, end=0x26000,
        ro=0x27000, rw=0x28000).items()}
    names = {value: name for name, value in addresses.items()}
    events, allocations, released, permissions = [], [], [], {}
    stop = BASE + 0x2f000
    initial_sp = STACK + 0x8000
    initial = {getattr(reg, "UC_ARM64_REG_X" + str(i)): 0x1234000000 + i for i in range(19, 30)}
    for register, value in initial.items():
        uc.reg_write(register, value)
    uc.reg_write(reg.UC_ARM64_REG_SP, initial_sp)
    uc.reg_write(reg.UC_ARM64_REG_LR, stop)

    def argument(index):
        return uc.reg_read(getattr(reg, "UC_ARM64_REG_X" + str(index)))

    def callback(machine, address, size, user):
        name = names.get(address)
        if not name:
            return
        assert machine.reg_read(reg.UC_ARM64_REG_SP) % 16 == 0
        events.append(name)
        result = 0
        if name == "native":
            result = 0x12345678
            machine.reg_write(reg.UC_ARM64_REG_X1, 0x87654321)
        elif name == "allocate":
            index = events.count("allocate") - 1
            expected = (len(encoded) if index == 0 else len(original)) + 4095
            assert argument(0) == expected & -4096
            if scenario != "allocate-%d-fail" % index:
                result = HEAP + index * 0x100000
                machine.mem_map(result, argument(0), R | W)
                allocations.append(result)
                permissions[result] = R | W
        elif name == "initialize":
            assert argument(0) == argument(1) == 0
            result = 0 if scenario == "initialize-fail" else HEAP + 0x200000
        elif name == "run":
            assert argument(0) == HEAP + 0x200000
            fields = list(struct.unpack("<6Q", bytes(machine.mem_read(argument(1), 48))))
            assert fields == [HEAP, 0, len(encoded), HEAP + 0x100000, 0, len(original)]
            assert bytes(machine.mem_read(fields[0], fields[2])) == encoded
            try:
                decoded = lzma.decompress(encoded)
            except lzma.LZMAError:
                result = 7
            else:
                assert len(decoded) == len(original)
                machine.mem_write(fields[3], decoded)
                fields[1], fields[4] = len(encoded), len(decoded)
                if scenario == "partial-input":
                    fields[1] -= 1
                if scenario == "partial-output":
                    fields[4] -= 1
                machine.mem_write(argument(1), struct.pack("<6Q", *fields))
                result = 7 if scenario == "run-fail" else 1
        elif name == "end":
            assert argument(0) == HEAP + 0x200000
        elif name in ("ro", "rw"):
            output = HEAP + 0x100000
            assert argument(0) == output and argument(1) == (len(original) + 4095) // 4096
            mode = R if name == "ro" or scenario == "rw-fail" else R | W
            machine.mem_protect(output, argument(1) * 4096, mode)
            permissions[output] = mode
            result = -5 if scenario == name + "-fail" else 0
        elif name == "start":
            assert argument(0) == BASE + 0x7000 and argument(1) == HEAP + 0x100000
            assert argument(2) == len(original) and permissions[argument(1)] == R
            assert bytes(machine.mem_read(argument(1), len(original))) == original
            result = -22 if scenario == "start-fail" else 0
        elif name == "release":
            assert argument(0) in allocations and argument(0) not in released
            assert permissions[argument(0)] == R | W
            released.append(argument(0))
        machine.reg_write(reg.UC_ARM64_REG_X0, result & ((1 << 64) - 1))
        machine.reg_write(reg.UC_ARM64_REG_PC, machine.reg_read(reg.UC_ARM64_REG_LR))

    uc.hook_add(UC_HOOK_CODE, callback)
    uc.emu_start(BASE + 0x10000, stop, count=2000000)
    assert uc.reg_read(reg.UC_ARM64_REG_PC) == stop
    assert uc.reg_read(reg.UC_ARM64_REG_SP) == initial_sp
    assert uc.reg_read(reg.UC_ARM64_REG_X0) == 0x12345678 and uc.reg_read(reg.UC_ARM64_REG_X1) == 0x87654321
    assert all(uc.reg_read(register) == value for register, value in initial.items())
    expected_start = scenario in ("success", "rw-fail", "start-fail")
    assert events.count("start") == int(expected_start), events
    assert events.count("end") == int("run" in events), events
    assert events.count("rw") == int("ro" in events), events
    retained = set(allocations) - set(released)
    assert retained == ({HEAP + 0x100000} if scenario == "rw-fail" else set()), events
    return dict(scenario=scenario, passed=True, events=events, retainedAllocations=sorted(retained))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runtime-receipt", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    built = json.loads(args.runtime_receipt.read_bytes())
    assert built["status"] == "PASS" and built["inputsUnchanged"]
    for row in built["sourceInputs"] + built["dependencies"]:
        assert identity(row["path"]) == row, row["path"]
    runtime = built["runtime"]
    assert identity(runtime["jar"]["path"]) == runtime["jar"]
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=False)
    source = ROOT / "scripts/fixtures/compressed-source/CompressedSourceFixture.kt"
    jar = out / "fixture.jar"
    cp = runtime["jar"]["path"] + os.pathsep + runtime["classpath"]
    commands = [[runtime["java"]["path"], "-Xmx768m", "-cp",
        os.pathsep.join(row["path"] for row in built["compilerDependencies"]),
        "org.jetbrains.kotlin.cli.jvm.K2JVMCompiler", "-no-stdlib", "-no-reflect", "-jvm-target", "17",
        "-Xfriend-paths=" + runtime["jar"]["path"], "-classpath", cp, "-d", str(jar), str(source)],
        [runtime["java"]["path"], "-Xmx512m", "-cp", str(jar) + os.pathsep + cp,
         "dev.maplesu.manager.ultrakernel.CompressedSourceFixtureKt", str(out)]]
    receipt = dict(runtime=identity(args.runtime_receipt), sources=[identity(source), identity(__file__)],
        scope="Production wrapper with host XZ and kernel API stubs; no device execution", commands=[], passed=False)
    for index, command in enumerate(commands):
        result = subprocess.run(command, capture_output=True, timeout=120)
        log = out / ("step-%d.log" % index)
        log.write_bytes(result.stdout + result.stderr)
        receipt["commands"].append(dict(argv=command, exitCode=result.returncode, log=identity(log)))
        print(log.read_text(encoding="utf-8", errors="replace"), end="", flush=True)
        assert result.returncode == 0, receipt["commands"][-1]
    receipt["cases"] = [replay(out, scenario) for scenario in (
        "success", "allocate-0-fail", "allocate-1-fail", "initialize-fail", "run-fail",
        "corrupt-xz", "partial-input", "partial-output", "ro-fail", "rw-fail", "start-fail")]
    receipt["passed"] = True
    (out / "RESULT.json").write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    print("COMPRESSED_SOURCE_PASS wrapperCases=%d" % len(receipt["cases"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
