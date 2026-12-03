"""Run the complete production AutoPair entry with Android and authority boundaries."""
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
from native_toolchain import jdk_tool
sys.path.insert(0, str(ROOT / "tools/specgen"))
from specgen.product import cached_jar


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=False)
    sources = out / "sources"
    sources.mkdir()
    production = ROOT / "manager/src/main/java/dev/maplesu/manager/runtime/ultra/UltraAutoPair.kt"
    existing_test = ROOT / "manager/src/test/java/dev/maplesu/manager/runtime/ultra/UltraAutoPairReadinessTest.kt"
    initial = hashlib.sha256(production.read_bytes()).hexdigest()
    shutil.copyfile(production, sources / production.name)
    shutil.copyfile(existing_test, sources / existing_test.name)
    input_hashes = {str(path.relative_to(ROOT)): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in (production, existing_test, Path(__file__))}
    fixtures = {
        "Context.kt": """package android.content
open class Context { val applicationContext: Context get() = this }
""",
        "Looper.kt": """package android.os
object Looper {
 private val main = Any(); private val worker = Any()
 var onMain = false
 fun myLooper() = if (onMain) main else worker
 fun getMainLooper() = main
}
""",
        "Quiesce.kt": """package dev.maplesu.manager.workmode.superuser
object LiteImplantQuiesceGate { var blocked = false; fun isBlocked() = blocked }
""",
        "Switch.kt": """package dev.maplesu.manager.workmode.ui
object WorkModeSwitchSession { var executing = false }
""",
        "Boundary.kt": """package dev.maplesu.manager.runtime.ultra
import android.content.Context
object Fixture {
 var current = true; var missingScope = false; var suspended = false
 var succeeded = true; var failure: String? = null; var detail: String? = null
 var receipt: NativeReceipt? = null; var thrown: Exception? = null
 var retireOnAuthority = false; var authorityCalls = 0; var execCalls = 0; var maintenanceCalls = 0
 var diagnostic: String? = null
 fun reset() {
  Thread.interrupted(); android.os.Looper.onMain = false
  dev.maplesu.manager.workmode.superuser.LiteImplantQuiesceGate.blocked = false
  dev.maplesu.manager.workmode.ui.WorkModeSwitchSession.executing = false
  current = true; missingScope = false; suspended = false; succeeded = true
  failure = null; detail = null; receipt = null; thrown = null; retireOnAuthority = false
  authorityCalls = 0; execCalls = 0; maintenanceCalls = 0; diagnostic = null
 }
}
class UltraRuntimeClient
class NativeReceipt(val raw: String)
fun NativeReceipt.authorizationDiagnosticSummary() = raw
object UltraSdkCredentials { fun suspended(context: Context) = Fixture.suspended }
object UltraEnvironmentProbe {
 enum class State { Running, NotInstalled, Fault, Unknown, NoKey }
 data class Snapshot(val state: State = State.Running,
  val kernelRootVerified: Boolean = false, val rootProbeDetail: String? = null)
 fun currentSnapshot(context: Context) = Snapshot()
 fun publishManagerSuDiagnostic(context: Context, expected: Snapshot, detail: String?): Boolean {
  if (!Fixture.current) return false
  Fixture.diagnostic = detail; return true
 }
}
object UltraAuthorization {
 class Scope(val client: UltraRuntimeClient, val current: () -> Boolean)
 fun captureScope(context: Context): Scope? = if (Fixture.missingScope) null
  else Scope(UltraRuntimeClient(), { Fixture.current })
}
object UltraSelfWhitelist {
 data class Result(val succeeded: Boolean, val failure: String?, val detail: String?, val receipt: NativeReceipt?)
 fun ensureCurrentAuthority(context: Context, client: UltraRuntimeClient, current: () -> Boolean): Result {
  Fixture.authorityCalls++
  Fixture.thrown?.let { throw it }
  if (Fixture.retireOnAuthority) Fixture.current = false
  return Result(Fixture.succeeded, Fixture.failure, Fixture.detail, Fixture.receipt)
 }
 fun verifyExec(current: () -> Boolean, probe: () -> Boolean, refresh: () -> Boolean): Boolean {
  if (!current()) return false
  if (probe()) return current()
  if (!current() || !refresh() || !current()) return false
  return probe() && current()
 }
}
class UltraSuChannel(val timeoutMillis: Long) {
 val lastFailure = "START_FAILED:IOException:errno=2"
 fun rootUid(): Int? { Fixture.execCalls++; return null }
}
object UltraPairingMaintenance { fun request(context: Context) { Fixture.maintenanceCalls++ } }
object UltraSdkLogging { fun redact(text: String) = text }
""",
        "AutoPairSdkEntryTest.kt": """package dev.maplesu.manager.runtime.ultra
import android.content.Context
import java.util.concurrent.CancellationException
import org.junit.Assert.*
import org.junit.Before
import org.junit.Test
class AutoPairSdkEntryTest {
 private val context = Context()
 @Before fun before() { Fixture.reset() }
 private fun read(maintenance: Boolean = false) = UltraAutoPair.ensure(context, maintenance)
 private fun noExec() { assertEquals("SDK entry must not spawn external su", 0, Fixture.execCalls) }
 @Test fun sdkSuccessWithMissingExternalSuCompletesActualEntry() {
  val result = read()
  assertTrue(result.toString(), result.paired); assertEquals("RUNNING", result.reason)
  assertEquals(1, Fixture.authorityCalls); noExec(); assertNull(result.detail)
  assertNull(Fixture.diagnostic); assertEquals(0, Fixture.maintenanceCalls)
 }
 @Test fun sdkFailureRetainsNativeDetailsAndNeverExecutesOrReplays() {
  Fixture.succeeded = false; Fixture.failure = "ERR_MODULE_ROOT_KEY"
  Fixture.detail = "native-errno=1"; Fixture.receipt = NativeReceipt("code=-19997 phase=42 commitUnknown=true")
  val result = read(true)
  assertFalse(result.paired); assertEquals("MANAGER_SU_UNVERIFIED", result.reason)
  for (text in listOf("ERR_MODULE_ROOT_KEY", "native-errno=1", "code=-19997", "phase=42", "commitUnknown=true"))
   assertTrue(result.detail.orEmpty(), result.detail.orEmpty().contains(text))
  assertEquals(1, Fixture.authorityCalls); noExec(); assertEquals(0, Fixture.maintenanceCalls)
  assertEquals("${result.reason}\\n${result.detail}", Fixture.diagnostic)
 }
 @Test fun knownPendingIsNotReplayedByStartup() {
  Fixture.succeeded = false; Fixture.failure = "EINPROGRESS/PENDING"
  Fixture.receipt = NativeReceipt("complete=true effects=PENDING")
  assertFalse(read().paired); assertEquals(1, Fixture.authorityCalls); noExec()
 }
 @Test fun successfulAuthorityRequestsMaintenanceOnce() {
  assertTrue(read(true).paired); assertEquals(1, Fixture.authorityCalls)
  assertEquals(1, Fixture.maintenanceCalls); noExec()
 }
 @Test fun scopeRetiredDuringAuthorityNeverPublishesReady() {
  Fixture.retireOnAuthority = true
  val result = read(true)
  assertFalse(result.paired); assertEquals("SDK_IDENTITY_SCOPE_CHANGED", result.reason)
  assertEquals(1, Fixture.authorityCalls); assertEquals(0, Fixture.maintenanceCalls); noExec()
 }
 @Test fun retiredInitialScopeNeverDispatches() {
  Fixture.current = false; assertFalse(read().paired)
  assertEquals(0, Fixture.authorityCalls); noExec()
 }
 @Test fun missingScopeNeverDispatches() {
  Fixture.missingScope = true; assertEquals("SDK_IDENTITY_SCOPE_CHANGED", read().reason)
  assertEquals(0, Fixture.authorityCalls); noExec()
 }
 @Test fun suspendedLifecycleNeverDispatches() {
  Fixture.suspended = true; assertEquals("RECOVERY_SUSPENDED", read().reason)
  assertEquals(0, Fixture.authorityCalls); noExec()
 }
 @Test fun cancellationKeepsOriginalException() {
  val original = CancellationException("same-operation"); Fixture.thrown = original
  try { read(); fail("cancellation expected") } catch (actual: CancellationException) { assertSame(original, actual) }
  assertEquals(1, Fixture.authorityCalls); noExec()
 }
 @Test fun interruptedAuthorityRestoresThreadInterrupt() {
  Fixture.thrown = InterruptedException("interrupted")
  try { assertFalse(read().paired); assertTrue(Thread.currentThread().isInterrupted) }
  finally { Thread.interrupted() }
  assertEquals(1, Fixture.authorityCalls); noExec()
 }
 @Test fun realExceptionRemainsFailure() {
  Fixture.thrown = IllegalStateException("errno=22")
  val result = read(); assertFalse(result.paired)
  assertTrue(result.detail.orEmpty().contains("MANAGER_SU_EXCEPTION:type=IllegalStateException;errno=22"))
  assertEquals(1, Fixture.authorityCalls); noExec()
 }
 @Test fun uiThreadNeverStartsBlockingAuthorityCall() {
  android.os.Looper.onMain = true
  try { read(); fail("background thread required") }
  catch (error: IllegalStateException) { assertEquals("ULTRA_READINESS_BACKGROUND_THREAD_REQUIRED", error.message) }
  assertEquals(0, Fixture.authorityCalls); noExec()
 }
}
""",
    }
    for name, content in fixtures.items():
        (sources / name).write_text(content, encoding="utf-8")
    dependencies = [cached_jar(*coordinate) for coordinate in [
        ("org.jetbrains.kotlin", "kotlin-stdlib", "2.4.20"),
        ("org.jetbrains", "annotations", "13.0"),
        ("org.jetbrains.kotlinx", "kotlinx-coroutines-core-jvm", "1.11.0"),
        ("junit", "junit", "4.13.2"), ("org.hamcrest", "hamcrest-core", "1.3"),
    ]]
    compiler = cached_jar("org.jetbrains.kotlin", "kotlin-compiler-embeddable", "2.4.20")
    classes = out / "classes"
    classes.mkdir()
    java = str(jdk_tool("java"))
    cp = os.pathsep.join(map(str, [classes, *dependencies]))
    commands = [
        ("compile", [java, "-Xmx256m", "-cp", os.pathsep.join(map(str, [compiler, *dependencies])),
            "org.jetbrains.kotlin.cli.jvm.K2JVMCompiler", "-no-stdlib", "-no-reflect", "-nowarn", "-jvm-target", "21",
            "-classpath", cp, "-d", str(classes), *map(str, sorted(sources.glob("*.kt")))]),
        ("test", [java, "-Xmx128m", "-cp", cp, "org.junit.runner.JUnitCore",
            "dev.maplesu.manager.runtime.ultra.AutoPairSdkEntryTest",
            "dev.maplesu.manager.runtime.ultra.UltraAutoPairReadinessTest"]),
    ]
    steps, output = [], ""
    for label, command in commands:
        result = subprocess.run(command, cwd=ROOT, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=55)
        output = result.stdout + result.stderr
        (out / (label + ".log")).write_text(output, encoding="utf-8")
        steps.append(dict(label=label, argv=command, exitCode=result.returncode))
        print(label, result.returncode, output, flush=True)
        if result.returncode:
            break
    stable = all(hashlib.sha256((ROOT / path).read_bytes()).hexdigest() == digest
        for path, digest in input_hashes.items())
    passed = len(steps) == 2 and all(step["exitCode"] == 0 for step in steps) and stable
    green = re.search(r"OK \((\d+) tests?\)", output)
    red = re.search(r"Tests run: (\d+),\s+Failures: (\d+)", output)
    receipt = dict(passed=passed, utc=datetime.datetime.now(datetime.timezone.utc).isoformat(),
        productionSource=str(production), productionSha256=initial, inputsUnchanged=stable,
        sourceSha256=input_hashes,
        tests=int(green[1]) if green else int(red[1]) if red else None,
        failures=int(red[2]) if red else 0 if green else None, commands=steps,
        scope="Complete production UltraAutoPair.ensure/complete; Android, current-scope capture, actual authority operation and independent external-su exec are boundary fixtures. No device or native SDK acceptance.")
    (out / "RESULT.json").write_text(json.dumps(receipt, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
