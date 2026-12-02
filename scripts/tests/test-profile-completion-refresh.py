"""Replay profile-save completion against production refresh scheduling and revision fences."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess

SCREEN = "manager/src/main/java/com/maplesu/core/ui/screen/appprofile/AppProfileScreen.kt"
VM = "manager/src/main/java/com/maplesu/core/ui/viewmodel/SuperuserViewModel.kt"
STARTUP = "manager/src/main/java/com/maplesu/core/ui/viewmodel/SuperuserStartupLoader.kt"
BOUNDED = "manager/src/main/java/dev/maplesu/manager/runtime/BoundedPageRead.kt"
MODE = "manager/src/main/java/dev/maplesu/manager/workmode/WorkMode.kt"
CONTRACT = "manager/src/test/java/com/maplesu/core/ui/screen/appprofile/ProfileWritePolicyTest.kt"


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


def cached_jar(group, artifact, version):
    cache = Path(os.environ.get("GRADLE_USER_HOME", Path.home() / ".gradle"))
    files = sorted((cache / "caches/modules-2/files-2.1" / group / artifact / version).glob("*/*.jar"))
    if not files:
        raise RuntimeError("ULTRA_HOST_DEPENDENCY_MISSING:" + artifact)
    return files[0]


def bind(path):
    data = path.read_bytes()
    return dict(path=str(path), bytes=len(data), sha256=hashlib.sha256(data).hexdigest())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[2])
    parser.add_argument("--input-dir", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    root = (args.input_dir or args.root).resolve()
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=False)
    generated = out / "sources"
    generated.mkdir()
    temp = out / "tmp"
    temp.mkdir()
    paths = [root / name for name in (SCREEN, VM, STARTUP, BOUNDED, MODE, CONTRACT)]
    before = [bind(path) for path in paths]
    screen, vm, startup, bounded, mode, contract = [path.read_text(encoding="utf-8-sig") for path in paths]
    completion_marker = "// Both themes consume the same current decision and delivery snapshot."
    completion_tail = screen.split(completion_marker, 1)[1]
    completion = re.match(r"\s*((?:viewModel\.(?:markNeedRefresh|loadAppList)\([^\n]*\)\s*)+)", completion_tail)[1].strip()
    scheduler = body(vm, "    fun loadAppList(force:")
    invalidate = body(vm, "    fun markNeedRefresh()")
    discard = body(vm, "    private fun discardListRequest(")
    fence = vm[vm.index("    private fun currentListRequest("):vm.index("    private fun discardListRequest(")].strip()
    source_contract = body(contract, "    @Test fun screenPreservesProfileAndSerializesBackendCalls()")

    def write(name, content):
        (generated / name).write_text(content, encoding="utf-8")

    write("WorkMode.kt", mode)
    write("SuperuserStartupLoader.kt", startup)
    write("BoundedPageRead.kt", bounded)
    write("ModeRuntime.kt", """package dev.maplesu.manager.workmode
class ModeActivation
object ModeRuntime { var active:WorkMode?=WorkMode.LITE; var activation=ModeActivation() }
""")
    write("RefreshEntry.kt", """package com.maplesu.core.ui.viewmodel
import dev.maplesu.manager.runtime.*
import dev.maplesu.manager.workmode.*
import kotlinx.coroutines.*
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.update
import java.util.concurrent.atomic.AtomicInteger
import java.util.concurrent.atomic.AtomicLong
import java.util.concurrent.TimeoutException
data class UiState(val groupedApps:List<String> = listOf("fixture"), val pendingApply:Boolean=true,
 val isRefreshing:Boolean=false, val suEnabled:Boolean?=true, val error:Throwable?=null,
 val blockedReason:String?=null)
fun UiState.withoutDeliveryConfirmation()=copy(suEnabled=null)
object Log { fun e(tag:String,text:String,error:Throwable)=0 }
/** Android/UI/repository boundary; scheduling, deadline and revision fences below are production bodies. */
class RefreshEntry(val viewModelScope:CoroutineScope) {
 private val TAG="HostRefresh"
 private val appListRevision=AtomicLong()
 private val forceRequestRevision=AtomicLong()
 private var loadJob:Job?=null
 private val startupLoader=SuperuserStartupLoader { ModeRuntime.active }
 private val appReads=BoundedPageRead<Boolean>()
 // This refresh-only fixture has no in-flight enable write.
 private fun suEnablePending()=false
 val _uiState=MutableStateFlow(UiState())
 val apps=listOf("fixture")
 var isNeedRefresh=false
 var pageDeliveryRead:Any?=null
 val started=CompletableDeferred<Unit>()
 val release=CompletableDeferred<Unit>()
 val backendReads=AtomicInteger()
 var saveWrites=0
 var discarded=0
 var published=0
 var holdFirst=false
 @Volatile var backendPending=true
 @Volatile var failRead=0
 val nativeFailure=IllegalStateException("native readback EINPROGRESS/PENDING")
 fun initializePreferences() {}
 private suspend fun query(mode:WorkMode?,revision:Long,activation:ModeActivation) {
  val observed=appReads.read(mode) {
   val pass=backendReads.incrementAndGet()
   val captured=backendPending
   if (holdFirst && pass==1) { started.complete(Unit);release.await() }
   if (pass==failRead) throw nativeFailure
   captured
  }
  if (!currentListRequest(mode,revision,activation)) {
   discarded++;discardListRequest(revision);return
  }
  published++
  _uiState.update { it.copy(pendingApply=observed,error=null) }
  isNeedRefresh=false
 }
 private suspend fun fetchAppList(mode:WorkMode?,revision:Long,activation:ModeActivation)=query(mode,revision,activation)
 private suspend fun refreshAppList(mode:WorkMode?,revision:Long,activation:ModeActivation,resort:Boolean)=query(mode,revision,activation)
 private fun recordLoadFailure(error:Throwable) {
  pageDeliveryRead=null;isNeedRefresh=true
  _uiState.update { it.withoutDeliveryConfirmation().copy(suEnabled=null,isRefreshing=false,error=error) }
 }
 fun completeSave(pending:Boolean=false):Job {
  saveWrites++;backendPending=pending
  val viewModel=this
""" + completion + """
  return checkNotNull(loadJob)
 }
""" + "\n".join((invalidate, fence, discard, scheduler)) + "\n}\n")
    write("Tests.kt", """package com.maplesu.core.ui.viewmodel
import dev.maplesu.manager.workmode.*
import kotlinx.coroutines.*
import org.junit.Assert.*
import org.junit.Before
import org.junit.Test
class ProfileCompletionRefreshTest {
 @Before fun reset() { ModeRuntime.active=WorkMode.LITE;ModeRuntime.activation=ModeActivation() }
 @Test fun activeReadBeforeCompletionGetsFreshReadAndClearsPending()=runBlocking {
  withTimeout(3000) {
   val entry=RefreshEntry(this).apply{holdFirst=true}
   val old=entry.loadAppList()
   try {
    entry.started.await();assertSame(old,entry.completeSave())
   } finally { entry.release.complete(Unit) }
   old.join()
   assertEquals("post-save refresh joined the invalidated old read without a new pass",2,entry.backendReads.get())
   assertEquals(1,entry.discarded);assertEquals(1,entry.published)
   assertFalse(entry._uiState.value.pendingApply);assertFalse(entry._uiState.value.isRefreshing)
   assertEquals(1,entry.saveWrites);assertFalse(entry.isNeedRefresh)
  }
 }
 @Test fun idleCompletionStartsExactlyOneReadAndNeverRepeatsSave()=runBlocking {
  withTimeout(3000) {
   val entry=RefreshEntry(this);entry.completeSave().join()
   assertEquals(1,entry.backendReads.get());assertEquals(1,entry.saveWrites)
   assertEquals(1,entry.published);assertFalse(entry._uiState.value.pendingApply)
  }
 }
 @Test fun twoCompletionsDuringTheSameOldReadCoalesceOneFreshPass()=runBlocking {
  withTimeout(3000) {
   val entry=RefreshEntry(this).apply{holdFirst=true};val old=entry.loadAppList()
   try {
    entry.started.await();assertSame(old,entry.completeSave());assertSame(old,entry.completeSave())
   } finally { entry.release.complete(Unit) }
   old.join()
   assertEquals(2,entry.backendReads.get());assertEquals(2,entry.saveWrites)
   assertEquals(1,entry.discarded);assertEquals(1,entry.published)
   assertFalse(entry._uiState.value.pendingApply)
  }
 }
 @Test fun freshReadFailureKeepsItsNativeErrorAndPendingWithoutSaveReplay()=runBlocking {
  withTimeout(3000) {
   val entry=RefreshEntry(this).apply{holdFirst=true;failRead=2};val old=entry.loadAppList()
   try { entry.started.await();entry.completeSave() }
   finally { entry.release.complete(Unit) }
   old.join()
   assertSame(entry.nativeFailure,entry._uiState.value.error)
   assertTrue(entry._uiState.value.pendingApply);assertTrue(entry.isNeedRefresh)
   assertEquals(2,entry.backendReads.get());assertEquals(1,entry.saveWrites);assertEquals(0,entry.published)
  }
 }
 @Test fun actualFreshPendingRemainsPendingInsteadOfBecomingSuccess()=runBlocking {
  withTimeout(3000) {
   val entry=RefreshEntry(this).apply{holdFirst=true};val old=entry.loadAppList()
   try { entry.started.await();entry.completeSave(pending=true) }
   finally { entry.release.complete(Unit) }
   old.join()
   assertEquals(2,entry.backendReads.get());assertEquals(1,entry.published)
   assertTrue(entry._uiState.value.pendingApply);assertNull(entry._uiState.value.error)
   assertEquals(1,entry.saveWrites)
  }
 }
 @Test fun lifecycleCancellationStopsFollowupReadWithoutReplayingSave()=runBlocking {
  withTimeout(3000) {
   val entry=RefreshEntry(this).apply{holdFirst=true};val old=entry.loadAppList()
   try { entry.started.await();entry.completeSave();old.cancelAndJoin() }
   finally { entry.release.complete(Unit) }
   assertTrue(old.isCancelled);assertEquals(1,entry.backendReads.get())
   assertEquals(1,entry.saveWrites);assertTrue(entry._uiState.value.pendingApply)
   assertFalse(entry._uiState.value.isRefreshing)
  }
 }
}
""")
    write("ScreenContract.kt", """package com.maplesu.core.ui.viewmodel
import java.io.File
import org.junit.Assert.*
import org.junit.Test
class ProfileCompletionScreenContract {
""" + source_contract + "\n}\n")
    source_copy = out / SCREEN.removeprefix("manager/")
    source_copy.parent.mkdir(parents=True)
    source_copy.write_text(screen, encoding="utf-8")
    deps = [cached_jar(*entry) for entry in (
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
        ("test", [*common, "-Xmx128m", "-cp", str(jar) + os.pathsep + cp, "org.junit.runner.JUnitCore",
            "com.maplesu.core.ui.viewmodel.ProfileCompletionRefreshTest",
            "com.maplesu.core.ui.viewmodel.ProfileCompletionScreenContract"])]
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
    stable = before == [bind(path) for path in paths]
    count = re.search(r"OK \((\d+) tests?\)", output)
    passed = len(steps) == 2 and all(step["exitCode"] == 0 for step in steps) and stable
    receipt = dict(passed=passed, utc=datetime.now(timezone.utc).isoformat(), sourceInputs=before,
        runner=bind(Path(__file__).resolve()), inputsUnchanged=stable, tests=int(count[1]) if count else None,
        commands=steps, completionSnippet=completion,
        scope="Production AppProfileScreen completion snippet; complete loadAppList, markNeedRefresh, currentListRequest and discardListRequest bodies; complete SuperuserStartupLoader, BoundedPageRead and WorkMode. Real coroutines with deferred old-read gate. Android/UI/full repository/save execution are explicit host fixtures; no APK or device acceptance.")
    (out / "RESULT.json").write_text(json.dumps(receipt, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
