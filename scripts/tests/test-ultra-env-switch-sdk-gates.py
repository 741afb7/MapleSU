"""Exercise complete production mode-switch Coordinator and Android port on the host JVM."""
import argparse
import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
import native_toolchain
sys.path.insert(0, str(ROOT / "tools/specgen"))
from specgen.product import cached_jar


def bind(path):
    data = path.read_bytes()
    return dict(path=str(path), bytes=len(data), sha256=hashlib.sha256(data).hexdigest())


def declaration(text, marker):
    start = text.index(marker)
    opening = text.index("{", start)
    tokens = re.compile(r'//[^\n]*|/\*[\s\S]*?\*/|"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'|[{}]')
    depth = 0
    for token in tokens.finditer(text, opening):
        if token[0] == "{":
            depth += 1
        elif token[0] == "}":
            depth -= 1
            if depth == 0:
                return text[start:token.end()]
    raise AssertionError(marker)


def facade_order(source):
    converge = declaration(source, "    private suspend fun converge(")
    finish = declaration(source, "    private suspend fun finishVerified(")
    assert converge.index("val first = client.verify(switchId)") < converge.index("if (first.ok) return finishVerified(")
    assert converge.index("when (status.state)") < converge.index('"VERIFIED" -> return finishVerified(')
    assert converge.index("val retry = client.verify(switchId)") < converge.index("if (retry.ok) return finishVerified(")
    consumer = finish.index("val consumed = consumer.verify(")
    consumer_failure = finish.index("if (!consumed.ok) return SwitchOutcome.Incomplete(")
    commit = finish.index("modeCommit?.commit(")
    commit_failure = finish.index("if (committed.isFailure) return SwitchOutcome.Incomplete(")
    ultra = finish.index("ultra?.let { guard ->")
    ultra_call = finish.index("guard.afterVerified(mode)", ultra)
    ultra_failure = finish.index("if (!ultraResult.ok)", ultra_call)
    sync = finish.index("superuser.reconcileAfterBoot(mode)")
    sync_failure = finish.index("if (!sync.ok)", sync)
    verified = finish.index("return SwitchOutcome.Verified(")
    assert consumer < consumer_failure < commit < commit_failure < ultra < ultra_call < ultra_failure < sync
    assert sync < sync_failure < verified
    assert "return SwitchOutcome.Incomplete(" in finish[ultra_failure:sync]
    assert "return SwitchOutcome.Incomplete(" in finish[sync_failure:verified]
    assert "ModeSwitchCodes.VERIFY_SUPERUSER_FAILED" in finish[sync:verified]
    return dict(passed=True, boundary="Static ordering and failure exits of complete real converge/finishVerified methods; Facade is not executed.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    base = ROOT / "manager/src/main/java/dev/maplesu/manager/workmode"
    parser.add_argument("--policy-source", type=Path, default=base / "switch/UltraEnvSwitchPolicy.kt")
    parser.add_argument("--port-source", type=Path, default=base / "service/ProductionUltraEnvironmentPort.kt")
    args = parser.parse_args()
    out = args.out.resolve()
    if shutil.disk_usage(out.parent).free < 64 * 1024 * 1024:
        raise RuntimeError("HOST_OUTPUT_DISK_FLOOR_64_MIB")
    out.mkdir(parents=True, exist_ok=False)
    generated = out / "sources"
    generated.mkdir()
    test = ROOT / "manager/src/test/java/dev/maplesu/manager/workmode/switch/UltraEnvSwitchPolicyTest.kt"
    workmode = base / "WorkMode.kt"
    facts = base / "detect/DetectionFacts.kt"
    types = base / "switch/ModeSwitchTypes.kt"
    facade = base / "service/ModeSwitchFacade.kt"
    inputs = [args.policy_source.resolve(), args.port_source.resolve(), test, workmode, facts, types, facade, Path(__file__).resolve()]
    before = [bind(path) for path in inputs]

    def write(name, text):
        (generated / name).write_text(text, encoding="utf-8")

    for source, name in [(inputs[0], "UltraEnvSwitchPolicy.kt"), (inputs[1], "ProductionUltraEnvironmentPort.kt"),
                         (test, test.name), (workmode, workmode.name)]:
        shutil.copyfile(source, generated / name)
    write("UltraState.kt", "package dev.maplesu.manager.workmode.detect\n" +
          declaration(facts.read_text(encoding="utf-8-sig"), "enum class UltraState") + "\n")
    write("HookResult.kt", "package dev.maplesu.manager.workmode.switch\n" +
          declaration(types.read_text(encoding="utf-8-sig"), "data class HookResult") + "\n")
    write("Context.kt", '''package android.content
open class Context { open val applicationContext: Context get() = this }
''')
    write("UltraEnvironmentProbe.kt", '''package dev.maplesu.manager.runtime.ultra
import android.content.Context
object UltraEnvironmentProbe {
    enum class State { Running, NotInstalled, Fault, NoKey, Unknown }
    data class Snapshot(val state: State = State.Unknown, val kernelRootVerified: Boolean = false,
        val managerOwnerIdentity: Any? = null, val detail: String? = null)
    var snapshot = Snapshot()
    var reads = 0
    var refreshes = 0
    var throwOnAccess = false
    fun reset() { snapshot=Snapshot(); reads=0; refreshes=0; throwOnAccess=false }
    fun currentSnapshot(context: Context): Snapshot {
        reads++
        check(!throwOnAccess) { "fixture cached probe access" }
        return snapshot
    }
    fun refresh(context: Context) {
        refreshes++
        check(!throwOnAccess) { "fixture extra probe" }
    }
}
''')
    write("ProductionSdkGateTest.kt", '''package dev.maplesu.manager.workmode.switch
import android.content.Context
import dev.maplesu.manager.runtime.ultra.UltraEnvironmentProbe as Probe
import dev.maplesu.manager.workmode.WorkMode
import dev.maplesu.manager.workmode.detect.UltraState
import dev.maplesu.manager.workmode.service.AndroidUltraEnvironmentPort
import dev.maplesu.manager.workmode.service.createProductionUltraEnvCoordinator
import org.junit.Assert.*
import org.junit.Before
import org.junit.Test
class ProductionSdkGateTest {
    @Before fun reset() = Probe.reset()
    @Test fun productionCoordinatorReachesTheLaterSdkStageForEveryCachedSnapshot() {
        for (mode in WorkMode.entries) for (state in Probe.State.entries) for (root in listOf(false, true)) {
            Probe.reset()
            Probe.snapshot=Probe.Snapshot(state, root, if(root) Any() else null, "fixture component")
            val coordinator=createProductionUltraEnvCoordinator(Context())!!
            val result=coordinator.afterVerified(mode)
            assertEquals("$mode/$state/$root", UltraSwitchResult.OK, result)
            assertEquals("Cached snapshot must not gate later SDK synchronization", 0, Probe.reads)
            assertEquals("No extra refresh after real verify and mode commit", 0, Probe.refreshes)
        }
    }
    @Test fun productionCoordinatorDoesNotConsultAnUnavailableDiagnosticProbe() {
        for (mode in WorkMode.entries) {
            Probe.reset(); Probe.throwOnAccess=true
            assertTrue(createProductionUltraEnvCoordinator(Context())!!.afterVerified(mode).ok)
            assertEquals(0, Probe.reads); assertEquals(0, Probe.refreshes)
        }
    }
    @Test fun diagnosticStateMappingStillReadsAllFiveStates() {
        val expected=listOf(UltraState.RUNNING, UltraState.NOT_INSTALLED, UltraState.FAULT,
            UltraState.NO_KEY, UltraState.UNKNOWN)
        for ((index,state) in Probe.State.entries.withIndex()) {
            Probe.reset(); Probe.snapshot=Probe.Snapshot(state)
            assertEquals(expected[index], AndroidUltraEnvironmentPort(Context()).state())
            assertEquals(1, Probe.reads); assertEquals(0, Probe.refreshes)
        }
    }
    @Test fun explicitDiagnosticRefreshStillRefreshesAndReads() {
        Probe.snapshot=Probe.Snapshot(Probe.State.Running)
        assertEquals(UltraState.RUNNING, AndroidUltraEnvironmentPort(Context()).refresh())
        assertEquals(1, Probe.refreshes); assertEquals(1, Probe.reads)
    }
    @Test fun diagnosticProbeFailureStaysUnknown() {
        Probe.throwOnAccess=true
        assertEquals(UltraState.UNKNOWN, AndroidUltraEnvironmentPort(Context()).state())
        assertEquals(UltraState.UNKNOWN, AndroidUltraEnvironmentPort(Context()).refresh())
    }
    @Test fun productionCompatibilityGettersDoNotReadCachedHealth() {
        Probe.snapshot=Probe.Snapshot(Probe.State.Fault, true, Any(), "fixture fault")
        val port=AndroidUltraEnvironmentPort(Context())
        assertFalse(port.kernelRootVerified()); assertNull(port.componentFailure())
        assertEquals(0, Probe.reads); assertEquals(0, Probe.refreshes)
    }
    @Test fun lifecycleActionsStillReportTheirActualUnsupportedResult() {
        val port=AndroidUltraEnvironmentPort(Context())
        assertEquals(UltraSwitchCodes.ULTRA_SUSPEND_UNSUPPORTED, port.suspend().code)
        assertEquals(UltraSwitchCodes.ULTRA_RESTORE_UNSUPPORTED, port.restore().code)
        assertFalse(port.suspend().ok); assertFalse(port.restore().ok)
        assertEquals(0, Probe.reads); assertEquals(0, Probe.refreshes)
    }
    @Test fun sameModeInputStillFailsBeforeAnyLifecycleReplay() {
        for (mode in WorkMode.entries) for (state in Probe.State.entries) {
            Probe.reset(); Probe.snapshot=Probe.Snapshot(state)
            val result=createProductionUltraEnvCoordinator(Context())!!.beforeSwitch(mode,mode)
            assertFalse(result.ok); assertEquals(UltraSwitchCodes.ULTRA_INPUT_INVALID,result.code)
            assertEquals(0,Probe.refreshes)
        }
    }
}
''')
    order = facade_order(facade.read_text(encoding="utf-8-sig"))
    coordinates = [("org.jetbrains.kotlin", "kotlin-stdlib", "2.4.20"),
        ("org.jetbrains", "annotations", "13.0"),
        ("org.jetbrains.kotlinx", "kotlinx-coroutines-core-jvm", "1.11.0"),
        ("junit", "junit", "4.13.2"), ("org.hamcrest", "hamcrest-core", "1.3")]
    dependencies = [cached_jar(*item) for item in coordinates]
    compiler = cached_jar("org.jetbrains.kotlin", "kotlin-compiler-embeddable", "2.4.20")
    java = native_toolchain.jdk_tool("java")
    output_jar = out / "switch-sdk-tests.jar"
    cp = os.pathsep.join(map(str, dependencies))
    commands = [("compile", [str(java), "-Xms16m", "-Xmx192m", "-XX:+UseSerialGC",
        "-Djava.io.tmpdir="+str(out), "-cp", os.pathsep.join(map(str, [compiler, *dependencies])),
        "org.jetbrains.kotlin.cli.jvm.K2JVMCompiler", "-no-stdlib", "-no-reflect", "-nowarn",
        "-jvm-target", "17", "-classpath", cp, "-d", str(output_jar),
        *map(str, sorted(generated.glob("*.kt")))]),
        ("test", [str(java), "-Xms16m", "-Xmx96m", "-XX:+UseSerialGC",
        "-Djava.io.tmpdir="+str(out), "-Dfile.encoding=UTF-8", "-cp", str(output_jar)+os.pathsep+cp,
        "org.junit.runner.JUnitCore", "dev.maplesu.manager.workmode.switch.UltraEnvSwitchPolicyTest",
        "dev.maplesu.manager.workmode.switch.ProductionSdkGateTest"])]
    steps = []
    output = ""
    for label, argv in commands:
        result = subprocess.run(argv, cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=55)
        output = result.stdout+result.stderr
        (out/(label+".log")).write_text(output, encoding="utf-8")
        steps.append(dict(label=label, exitCode=result.returncode, argv=argv))
        print(label, result.returncode, output, flush=True)
        if result.returncode:
            break
    stable = before == [bind(path) for path in inputs]
    passed = len(steps) == 2 and all(step["exitCode"] == 0 for step in steps) and stable
    ok = re.search(r"OK \((\d+) tests?\)", output)
    failed = re.search(r"Tests run: (\d+),\s+Failures: (\d+)", output)
    record = dict(schema="maplesu-ultra-env-switch-sdk-gates/1", utc=datetime.datetime.now(datetime.timezone.utc).isoformat(),
        passed=passed, tests=int(ok[1]) if ok else int(failed[1]) if failed else None,
        failures=0 if ok else int(failed[2]) if failed else None, inputs=before, inputsUnchanged=stable,
        steps=steps, facadeOrder=order, generated=[bind(path) for path in sorted(generated.glob("*.kt"))],
        boundary="Full byte-identical production UltraEnvSwitchPolicy/Coordinator, ProductionUltraEnvironmentPort and WorkMode; exact UltraState/HookResult declarations from real sources; real JUnit policy tests. Android Context and all probe observations are fixtures. Coordinator/production factory entry executes; Facade order/failure exits are static checks only. This proves the diagnostic gate no longer truncates later real SDK reconciliation, not native SU, actual SDK synchronization, or device readiness. No Gradle, APK/native build, or device operations.")
    (out/"RESULT.json").write_text(json.dumps(record, ensure_ascii=False, indent=2)+"\n", encoding="utf-8")
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
