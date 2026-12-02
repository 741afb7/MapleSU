"""Exercise the production SU enable request and its read publication fence on the host."""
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
SOURCE = ROOT / "manager/src/main/java/com/maplesu/core/ui/viewmodel/SuperUserViewModel.kt"
sys.path.insert(0, str(ROOT / "tools/specgen"))
from specgen.product import cached_jar


def body(source, marker):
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
    raise AssertionError(marker)


def identity(path):
    raw = path.read_bytes()
    return dict(path=str(path), bytes=len(raw), sha256=hashlib.sha256(raw).hexdigest())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=False)
    generated = out / "sources"
    generated.mkdir()
    temp = out / "tmp"
    temp.mkdir()
    before = identity(SOURCE)
    source = SOURCE.read_text(encoding="utf-8-sig")
    fields = source[source.index("    private val suStateRevision ="):source.index("    fun refreshSuState()")]
    enable = body(source, "    fun enableSu()")
    assert source.count("suEnabled = suEnabledForRead(suRevision, enabled, it.suEnabled)") == 2
    (generated / "EnableEntry.kt").write_text('''package host
import java.util.concurrent.atomic.AtomicLong
import kotlinx.coroutines.*
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.update
enum class WorkMode { LITE, KSU }
class ModeActivation
object ModeRuntime { @Volatile var active:WorkMode?=WorkMode.LITE; @Volatile var activation=ModeActivation() }
object R { object string { const val superuser_operation_enable=1 } }
object ksuApp { fun getString(id:Int)="Enable SU" }
object UltraSdkLogging { fun redact(value:String)="redacted:"+value }
object OperationErrors {
 val reports=java.util.Collections.synchronizedList(mutableListOf<Pair<String,String>>())
 fun report(operation:String,detail:String) { reports += operation to detail }
}
interface SettingsRepository { fun setSuEnabled(enabled:Boolean):Boolean }
data class UiState(val suEnabled:Boolean?)
/** Android/resources/error host and repository are fixtures; request/fences below are production. */
class EnableEntry(val viewModelScope:CoroutineScope, val settingsRepo:SettingsRepository) {
 val _uiState=MutableStateFlow(UiState(false))
''' + fields + enable + '''
 fun revision()=suStateRevision.get()
 fun pending()=suEnablePending()
 fun publishRead(revision:Long,value:Boolean?) {
  _uiState.update { it.copy(suEnabled=suEnabledForRead(revision,value,it.suEnabled)) }
 }
 suspend fun await() { enableSuJob?.join() }
 fun cancel() { enableSuJob?.cancel() }
}
''', encoding="utf-8")
    (generated / "EnableTests.kt").write_text('''package host
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicInteger
import kotlinx.coroutines.*
import org.junit.Assert.*
import org.junit.Before
import org.junit.Test
class EnableTests {
 @Before fun reset() { ModeRuntime.active=WorkMode.LITE;ModeRuntime.activation=ModeActivation();OperationErrors.reports.clear() }
 private class Port(val result:()->Boolean):SettingsRepository {
  val writes=AtomicInteger()
  override fun setSuEnabled(enabled:Boolean):Boolean { assertTrue(enabled);writes.incrementAndGet();return result() }
 }
 @Test fun reactsBeforeDispatchCompletesAndCoalescesRepeatedClicks()=runBlocking {
  withTimeout(3000) {
   val entered=CountDownLatch(1);val release=CountDownLatch(1)
   val port=Port { entered.countDown();release.await();true };val entry=EnableEntry(this,port)
   val oldRevision=entry.revision()
   try {
    entry.enableSu();assertEquals(true,entry._uiState.value.suEnabled)
    assertTrue(entered.await(1,TimeUnit.SECONDS));assertTrue(entry.pending())
    entry.enableSu();assertEquals(1,port.writes.get())
    entry.publishRead(oldRevision,false);assertEquals(true,entry._uiState.value.suEnabled)
    entry.publishRead(entry.revision(),false);assertEquals(true,entry._uiState.value.suEnabled)
   } finally { release.countDown();entry.await() }
   assertEquals(true,entry._uiState.value.suEnabled);assertFalse(entry.pending())
   assertTrue(OperationErrors.reports.isEmpty());assertEquals(1,port.writes.get())
  }
 }
 @Test fun explicitFalseRollsBackAndKeepsTheFalseReturnInTheError()=runBlocking {
  val port=Port { false };val entry=EnableEntry(this,port)
  entry.enableSu();entry.await()
  assertEquals(false,entry._uiState.value.suEnabled);assertEquals(1,port.writes.get())
  assertEquals(1,OperationErrors.reports.size)
  assertEquals("Enable SU",OperationErrors.reports.single().first)
  assertTrue(OperationErrors.reports.single().second.contains("setSuEnabled(true) returned false"))
 }
 @Test fun actualExceptionRollsBackAndUsesTheRedactor()=runBlocking {
  val entry=EnableEntry(this,Port { throw IllegalStateException("native-result=-95 errno=95") })
  entry._uiState.value=UiState(null)
  entry.enableSu();entry.await()
  assertNull(entry._uiState.value.suEnabled)
  assertEquals(1,OperationErrors.reports.size)
  assertTrue(OperationErrors.reports.single().second.startsWith("redacted:"))
  assertTrue(OperationErrors.reports.single().second.contains("native-result=-95 errno=95"))
 }
 @Test fun readsStartedDuringAFailedWriteCannotReplaceItsRollback()=runBlocking {
  withTimeout(3000) {
   val entered=CountDownLatch(1);val release=CountDownLatch(1)
   val entry=EnableEntry(this,Port { entered.countDown();release.await();false })
   var during=0L
   try { entry.enableSu();assertTrue(entered.await(1,TimeUnit.SECONDS));during=entry.revision() }
   finally { release.countDown();entry.await() }
   entry.publishRead(during,true)
   assertEquals(false,entry._uiState.value.suEnabled)
   entry.publishRead(entry.revision(),true)
   assertEquals(true,entry._uiState.value.suEnabled)
  }
 }
 @Test fun anOldActivationCompletionDoesNotPublishOrReportIntoTheNewOne()=runBlocking {
  withTimeout(3000) {
   val entered=CountDownLatch(1);val release=CountDownLatch(1)
   val entry=EnableEntry(this,Port { entered.countDown();release.await();false })
   try {
    entry.enableSu();assertTrue(entered.await(1,TimeUnit.SECONDS))
    ModeRuntime.activation=ModeActivation();entry._uiState.value=UiState(null)
    assertFalse(entry.pending())
   } finally { release.countDown();entry.await() }
   assertNull(entry._uiState.value.suEnabled);assertTrue(OperationErrors.reports.isEmpty())
  }
 }
 @Test fun anOldModeCompletionDoesNotPublishIntoTheNewMode()=runBlocking {
  withTimeout(3000) {
   val entered=CountDownLatch(1);val release=CountDownLatch(1)
   val entry=EnableEntry(this,Port { entered.countDown();release.await();true })
   try {
    entry.enableSu();assertTrue(entered.await(1,TimeUnit.SECONDS))
    ModeRuntime.active=WorkMode.KSU;entry._uiState.value=UiState(false);assertFalse(entry.pending())
   } finally { release.countDown();entry.await() }
   assertEquals(false,entry._uiState.value.suEnabled);assertTrue(OperationErrors.reports.isEmpty())
  }
 }
 @Test fun cancelledScopeBeforeDispatchRestoresDisplayWithoutSubmittingOrReporting()=runBlocking {
  val parent=Job().apply { cancel() };val owner=CoroutineScope(parent+Dispatchers.Default)
  val port=Port { true };val entry=EnableEntry(owner,port)
  entry.enableSu();entry.await()
  assertEquals(false,entry._uiState.value.suEnabled);assertEquals(0,port.writes.get())
  assertFalse(entry.pending());assertTrue(OperationErrors.reports.isEmpty())
 }
 @Test fun normalModeKeepsItsOwnContractWithoutDispatch()=runBlocking {
  ModeRuntime.active=WorkMode.KSU;val port=Port { true };val entry=EnableEntry(this,port)
  entry.enableSu();assertEquals(false,entry._uiState.value.suEnabled)
  assertEquals(0,port.writes.get());assertTrue(OperationErrors.reports.isEmpty())
 }
}
''', encoding="utf-8")
    deps = [cached_jar(*row) for row in (
        ("org.jetbrains.kotlin", "kotlin-stdlib", "2.4.20"),
        ("org.jetbrains", "annotations", "13.0"),
        ("org.jetbrains.kotlinx", "kotlinx-coroutines-core-jvm", "1.11.0"),
        ("junit", "junit", "4.13.2"), ("org.hamcrest", "hamcrest-core", "1.3"))]
    compiler = cached_jar("org.jetbrains.kotlin", "kotlin-compiler-embeddable", "2.4.20")
    java = shutil.which("java")
    if not java:
        parser.error("Java 21 is required")
    cp = os.pathsep.join(map(str, deps))
    jar = out / "tests.jar"
    common = [java, "-XX:-UsePerfData", "-Djava.io.tmpdir=" + str(temp)]
    commands = [("compile", [*common, "-Xmx256m", "-cp", os.pathsep.join(map(str, [compiler, *deps])),
        "org.jetbrains.kotlin.cli.jvm.K2JVMCompiler", "-no-stdlib", "-no-reflect", "-nowarn", "-jvm-target", "21",
        "-classpath", cp, "-d", str(jar), *map(str, sorted(generated.glob("*.kt")))]),
        ("test", [*common, "-Xmx128m", "-cp", str(jar) + os.pathsep + cp,
            "org.junit.runner.JUnitCore", "host.EnableTests"])]
    steps = []
    output = ""
    for label, command in commands:
        result = subprocess.run(command, cwd=out, capture_output=True, text=True,
                                encoding="utf-8", errors="replace", timeout=55)
        output = result.stdout + result.stderr
        (out / (label + ".log")).write_text(output, encoding="utf-8")
        steps.append(dict(label=label, argv=command, exitCode=result.returncode))
        print(label, result.returncode, output, flush=True)
        if result.returncode:
            break
    stable = before == identity(SOURCE)
    count = re.search(r"OK \((\d+) tests?\)", output)
    passed = len(steps) == 2 and all(step["exitCode"] == 0 for step in steps) and stable
    receipt = dict(passed=passed, utc=datetime.now(timezone.utc).isoformat(), source=before,
        runner=identity(Path(__file__).resolve()), inputsUnchanged=stable, tests=int(count[1]) if count else None,
        commands=steps, scope="Production enableSu body and exact SU write/read fences, real coroutines and blocking repository. Android resources, logging redactor/error host, repository and UI state are fixtures. No APK or device acceptance.")
    (out / "RESULT.json").write_text(json.dumps(receipt, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
