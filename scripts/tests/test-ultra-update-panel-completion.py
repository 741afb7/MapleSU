"""Run the complete production update panel and page reader through completion races."""
import argparse
import datetime
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import subprocess

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("entry_harness", ROOT / "scripts/tests/test-settings-sdk-entry-gates.py")
entry = importlib.util.module_from_spec(spec)
spec.loader.exec_module(entry)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--input-dir", type=Path)
    args = parser.parse_args()
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=False)
    sources = out / "sources"
    sources.mkdir()
    paths = [ROOT / "manager/src/main/java/com/maplesu/core/ui/screen/settings/UltraEnvironmentPanel.kt",
             ROOT / "manager/src/main/java/dev/maplesu/manager/runtime/BoundedPageRead.kt"]
    if args.input_dir:
        paths = [args.input_dir / path.name for path in paths]
    before = [entry.bind(path) for path in paths]
    panel, reader = [path.read_text(encoding="utf-8-sig") for path in paths]
    inputs = out / "inputs"
    inputs.mkdir()
    for path in paths:
        (inputs / path.name).write_bytes(path.read_bytes())

    def write(name, text):
        (sources / name).write_text(text, encoding="utf-8")

    full_class = entry.body(panel, "class UltraEnvironmentUpdatePanel internal constructor(")
    merge = entry.body(panel, "internal fun mergeCompletedReadback(")
    imports = "\n".join(line for line in panel.splitlines() if line.startswith("import ") and
                        not line.startswith(("import androidx.lifecycle", "import androidx.compose.ui")))
    write("Panel.kt", "package com.maplesu.core.ui.screen.settings\n" + imports + "\n" + merge + "\n" + full_class)
    write("BoundedPageRead.kt", reader)
    write("Android.kt", "package android.content\nopen class Context { fun getString(id:Int)=id.toString() }\n")
    write("Annotations.kt", "package androidx.annotation\nannotation class StringRes\n")
    write("Compose.kt", '''package androidx.compose.runtime
import kotlin.reflect.KProperty
annotation class Stable
annotation class Composable
class State<T>(var value:T)
fun <T> mutableStateOf(value:T)=State(value)
operator fun <T> State<T>.getValue(owner:Any?,property:KProperty<*>)=value
operator fun <T> State<T>.setValue(owner:Any?,property:KProperty<*>,next:T) { value=next }
fun LaunchedEffect(vararg keys:Any?,block:()->Unit) {}
fun <T> remember(block:()->T)=block()
fun rememberCoroutineScope():kotlinx.coroutines.CoroutineScope=error("UNUSED_COMPOSABLE")
''')
    write("OperationErrors.kt", '''package com.maplesu.core.ui.component
object OperationErrors {
 data class Event(val operation:String,val detail:String)
 val events=java.util.concurrent.CopyOnWriteArrayList<Event>()
 fun report(operation:String,detail:String) { events += Event(operation,detail) }
}
''')
    write("Log.kt", "package android.util\nobject Log { fun w(tag:String,text:String)=0 }\n")
    names = sorted(set(re.findall(r"R\.string\.(\w+)", full_class)))
    write("Resources.kt", "package com.maplesu.core\nobject R { object string {\n" +
          "\n".join(f"const val {name}={i}" for i, name in enumerate(names, 1)) + "\n} }\n")
    write("Mode.kt", '''package dev.maplesu.manager.workmode
class ModeActivation
enum class WorkMode { LITE,KSU }
object ModeRuntime { var active:WorkMode?=WorkMode.LITE;var activation=ModeActivation() }
''')
    write("Sdk.kt", '''package dev.maplesu.manager.runtime.ultra
import android.content.Context
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import java.util.concurrent.ConcurrentLinkedQueue
import java.util.concurrent.atomic.AtomicInteger
import kotlin.coroutines.CoroutineContext
const val ULTRA_ENVIRONMENT_ACTION_TIMEOUT_MILLIS=10_000L
suspend fun <T> runUltraEnvironmentAction(context:CoroutineContext=kotlin.coroutines.EmptyCoroutineContext,block:suspend ()->T)=block()
enum class Source { Readback,Other }
data class InstalledIdentity(val source:Source=Source.Readback,val buildId:String="confirmed",val helperSha256:String="confirmed-sha")
data class UltraEnvFacts(val observationScope:String?="scope",val installedVersion:String?="current",
 val installedBuildId:String?=null,val installedHelperSha256:String?=null,val identityKnown:Boolean=false,val readUnknown:Boolean=false,
 val bundledVersion:String?="next",val bundledBuildId:String?=null,val installationMissing:Boolean=false)
sealed class UltraEnvUpgrade { object None:UltraEnvUpgrade();data class Available(val name:String):UltraEnvUpgrade() }
data class UltraEnvObservation(val scope:String?,val upgrade:UltraEnvUpgrade,val readUnknown:Boolean) {
 companion object { fun observe(previous:UltraEnvObservation?,facts:UltraEnvFacts,scope:String?):UltraEnvObservation? =
  if(scope!=null && facts.observationScope==scope) UltraEnvObservation(scope,UltraEnvUpgrade.Available(facts.installedVersion.orEmpty()),facts.readUnknown) else null }
}
class ReadPlan(val version:String,val blocked:Boolean=false,val failure:Exception?=null) {
 val started=CountDownLatch(1);val release=CountDownLatch(if(blocked) 1 else 0);val done=CountDownLatch(1)
}
object Edge {
 val plans=ConcurrentLinkedQueue<ReadPlan>();val all=ConcurrentLinkedQueue<ReadPlan>();val reads=AtomicInteger();val installs=AtomicInteger()
 var identity:InstalledIdentity?=null;var observationScope:String?="scope"
 var installResult=UltraEnvironmentUpgrade.Result.SUBMITTED;var installFailure:String?=null;var installThrown:Exception?=null
 fun plan(version:String,blocked:Boolean=false)=ReadPlan(version,blocked).also { plans.add(it);all.add(it) }
 fun failRead(error:Exception)=ReadPlan("unused",failure=error).also { plans.add(it);all.add(it) }
 fun read():UltraEnvFacts {
  val plan=plans.poll()?:ReadPlan("current");reads.incrementAndGet();plan.started.countDown()
  try { check(plan.release.await(3,TimeUnit.SECONDS));plan.failure?.let { throw it };return UltraEnvFacts(observationScope,plan.version) }
  finally { plan.done.countDown() }
 }
 fun releaseAll() { all.forEach { it.release.countDown() } }
 fun reset() { releaseAll();plans.clear();all.clear();reads.set(0);installs.set(0);identity=null;observationScope="scope";installResult=UltraEnvironmentUpgrade.Result.SUBMITTED;installFailure=null;installThrown=null }
}
object UltraEnvironmentUpgrade {
 data class OperationState(val inProgress:Boolean=false,val completedRevision:Long=0)
 enum class Result { SUBMITTED,FAILED,REFUSED }
 val operationFlow=kotlinx.coroutines.flow.MutableStateFlow(OperationState())
 val inProgress get()=operationFlow.value.inProgress
 fun observationScope(context:Context)=Edge.observationScope
 fun readFacts(context:Context)=Edge.read()
 fun installBundled(context:Context):Result { Edge.installs.incrementAndGet();Edge.installThrown?.let { throw it };return Edge.installResult }
 val lastFailureReason get()=Edge.installFailure
 fun persistedFailure(context:Context):String?=null
}
object UltraInstalledIdentityProbe { fun completedReadback(context:Context)=Edge.identity }
object UltraEnvironmentVersion { fun displayOf(value:String?)=value;fun displayOf(value:String?,buildId:String?)=value }
object UltraSdkLogging { fun redact(value:String)=value }
object UltraEnvironmentProbe { data class Snapshot(val managerOwnerIdentity:String?=null);fun currentSnapshot()=Snapshot() }
class UltraLegacyCredential { companion object { fun read(context:Context)=UltraLegacyCredential() } }
class UltraRuntimeClient {
 fun withLegacyCredential(value:UltraLegacyCredential)=this
 data class Receipt(val succeeded:Boolean=true) { fun string(key:String)="current" }
 fun installedEnvironmentVersion()=Receipt()
}
''')
    write("PanelTests.kt", '''package com.maplesu.core.ui.screen.settings
import android.content.Context
import dev.maplesu.manager.runtime.ultra.*
import dev.maplesu.manager.workmode.*
import com.maplesu.core.ui.component.OperationErrors
import kotlinx.coroutines.*
import org.junit.Assert.*
import org.junit.After
import org.junit.Before
import org.junit.Test
import java.util.concurrent.LinkedBlockingQueue
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicLong
import kotlin.coroutines.CoroutineContext

private class Pump:CoroutineDispatcher() {
 val work=LinkedBlockingQueue<Runnable>()
 override fun dispatch(context:CoroutineContext,block:Runnable) { work.add(block) }
 fun step():Boolean { val next=work.poll(2,TimeUnit.MILLISECONDS)?:return false;next.run();return true }
 fun until(timeoutMillis:Long=1000,predicate:()->Boolean):Boolean {
  val limit=System.nanoTime()+TimeUnit.MILLISECONDS.toNanos(timeoutMillis)
  while(!predicate() && System.nanoTime()<limit) step()
  return predicate()
 }
 fun settle() { val limit=System.nanoTime()+TimeUnit.MILLISECONDS.toNanos(80);while(System.nanoTime()<limit) step() }
}
class UltraUpdatePanelCompletionTest {
 private lateinit var pump:Pump
 private lateinit var scope:CoroutineScope
 private lateinit var panel:UltraEnvironmentUpdatePanel
 @Before fun setup() {
  Edge.reset();OperationErrors.events.clear();ModeRuntime.active=WorkMode.LITE;ModeRuntime.activation=ModeActivation()
  UltraEnvironmentUpgrade.operationFlow.value=UltraEnvironmentUpgrade.OperationState()
  for(name in listOf("last","lastVersion")) UltraEnvironmentUpdatePanel::class.java.getDeclaredField(name).also { it.isAccessible=true;it.set(null,null) }
  val request=UltraEnvironmentUpdatePanel::class.java.getDeclaredField("readRequests").also{it.isAccessible=true}.get(null) as AtomicLong
  request.set(0)
  pump=Pump();scope=CoroutineScope(SupervisorJob()+pump);panel=UltraEnvironmentUpdatePanel(Context(),scope)
  Edge.plan("initial");panel.resume();assertTrue("initial real observation",pump.until { !panel.readUnknown })
  assertEquals(1,Edge.reads.get());assertEquals("initial",panel.version)
 }
 @After fun cleanup() { Edge.releaseAll();scope.cancel();pump.settle() }
 private fun complete() {
  val state=UltraEnvironmentUpgrade.OperationState(completedRevision=1)
  UltraEnvironmentUpgrade.operationFlow.value=state;panel.operationChanged(state)
 }
 @Test fun queuedManualCheckCompletionStartsOneFreshRead() {
  Edge.plan("after-completion");var callbacks=0
  panel.checkForUpgrade { callbacks++ };assertTrue(panel.checking)
  complete();pump.until { !panel.readUnknown };pump.settle()
  assertEquals("completion must reach actual read",2,Edge.reads.get())
  assertFalse(panel.checking);assertFalse(panel.readUnknown);assertEquals("after-completion",panel.version);assertEquals(0,callbacks)
 }
 @Test fun suspendedManualCheckCompletionRetiresOldResultAndReadsAgain() {
  val old=Edge.plan("stale",true);Edge.plan("after-completion");var callbacks=0
  panel.checkForUpgrade { callbacks++ };assertTrue(pump.until { old.started.count==0L })
  complete();old.release.countDown();pump.until { !panel.readUnknown };pump.settle()
  assertEquals(3,Edge.reads.get());assertFalse(panel.checking);assertFalse(panel.readUnknown)
  assertEquals("after-completion",panel.version);assertEquals(0,callbacks)
 }
 @Test fun queuedCheckPauseResumeReadsAgain() {
  Edge.plan("after-resume");panel.checkForUpgrade {};assertTrue(panel.checking)
  panel.pause();panel.resume();pump.until { !panel.readUnknown };pump.settle()
  assertEquals(2,Edge.reads.get());assertFalse(panel.checking);assertFalse(panel.readUnknown);assertEquals("after-resume",panel.version)
 }
 @Test fun queuedCheckActivationChangeResumeReadsNewScope() {
  Edge.plan("new-activation");panel.checkForUpgrade {};assertTrue(panel.checking)
  ModeRuntime.activation=ModeActivation();Edge.observationScope="new-scope"
  panel.resume();pump.until { !panel.readUnknown };pump.settle()
  assertEquals(2,Edge.reads.get());assertFalse(panel.checking);assertFalse(panel.readUnknown);assertEquals("new-activation",panel.version)
 }
 @Test fun oldCancelledFinallyKeepsTheNewManualCheckOwned() {
  val old=Edge.plan("stale",true);val latest=Edge.plan("latest",true);var oldCallbacks=0;var latestCallbacks=0
  panel.checkForUpgrade { oldCallbacks++ };assertTrue(pump.until { old.started.count==0L })
  complete();panel.checkForUpgrade { latestCallbacks++ };pump.settle()
  assertTrue("old finally must not clear new checking",panel.checking)
  old.release.countDown();assertTrue(pump.until { latest.started.count==0L });assertTrue(panel.checking)
  latest.release.countDown();assertTrue(pump.until { !panel.checking });pump.settle()
  assertEquals(0,oldCallbacks);assertEquals(1,latestCallbacks);assertEquals(UltraEnvUpgrade.Available("latest"),panel.upgrade)
 }
 @Test fun backgroundCompletionWaitsForResumeAndDoesNotReplayUpgrade() {
  panel.checkForUpgrade {};panel.pause();complete();pump.settle()
  assertEquals(1,Edge.reads.get());Edge.plan("after-background");panel.resume()
  assertTrue(pump.until { !panel.readUnknown });assertEquals(2,Edge.reads.get());assertEquals("after-background",panel.version)
  assertEquals(0,Edge.installs.get())
 }
 @Test fun queuedCheckWaitsForActualOperationCompletion() {
  Edge.plan("after-pending");panel.checkForUpgrade {}
  val pending=UltraEnvironmentUpgrade.OperationState(inProgress=true)
  UltraEnvironmentUpgrade.operationFlow.value=pending;panel.operationChanged(pending);pump.settle()
  assertFalse(panel.checking);assertTrue(panel.busy);assertEquals(1,Edge.reads.get())
  complete();assertTrue(pump.until { !panel.readUnknown });pump.settle()
  assertEquals(2,Edge.reads.get());assertFalse(panel.busy);assertEquals("after-pending",panel.version)
  assertEquals(0,Edge.installs.get())
 }
 @Test fun startUpgradeRetiresQueuedCheckAndReadsOnceAfterSubmission() {
  Edge.plan("after-upgrade");panel.checkForUpgrade {};panel.startUpgrade()
  assertTrue(pump.until { !panel.readUnknown && !panel.busy });pump.settle()
  assertFalse(panel.checking);assertEquals(1,Edge.installs.get());assertEquals(2,Edge.reads.get())
  assertEquals("after-upgrade",panel.version);assertTrue("successful submission is silent",OperationErrors.events.isEmpty())
 }
 @Test fun completedNativeIdentityMergesIntoCurrentFacts() {
  Edge.identity=InstalledIdentity();panel.readbackCompleted()
  assertFalse(panel.readUnknown);assertEquals(1,Edge.reads.get())
 }
 @Test fun normalManualCheckStillCompletesOnce() {
  Edge.plan("manual");var callbacks=0;panel.checkForUpgrade { callbacks++ }
  assertTrue(pump.until { !panel.checking });pump.settle()
  assertEquals(2,Edge.reads.get());assertEquals(1,callbacks);assertEquals(UltraEnvUpgrade.Available("manual"),panel.upgrade);assertFalse(panel.readUnknown)
  assertTrue("successful check is silent",OperationErrors.events.isEmpty())
 }
 @Test fun failedUpgradeReportsTheOriginalNativeReceiptOnce() {
  Edge.installResult=UltraEnvironmentUpgrade.Result.FAILED;Edge.installFailure="NATIVE:command=28;code=-19933;errno=13"
  Edge.plan("after-failure");panel.startUpgrade();assertTrue(pump.until { !panel.busy && !panel.readUnknown });pump.settle()
  assertEquals(1,Edge.installs.get());assertEquals(1,OperationErrors.events.size)
  val event=OperationErrors.events.single();assertEquals("SDK升级",event.operation);assertTrue(event.detail.contains(Edge.installFailure!!))
 }
 @Test fun refusedUpgradeReportsItsOwnReceiptWithoutReplayingSubmission() {
  Edge.installResult=UltraEnvironmentUpgrade.Result.REFUSED;Edge.installFailure="SDK_STALE:-19997:errno=116"
  Edge.plan("after-refused");panel.startUpgrade();assertTrue(pump.until { !panel.busy && !panel.readUnknown });pump.settle()
  assertEquals(1,Edge.installs.get());assertEquals(1,OperationErrors.events.size)
  assertEquals("SDK升级",OperationErrors.events.single().operation);assertTrue(OperationErrors.events.single().detail.contains("-19997:errno=116"))
 }
 @Test fun thrownUpgradeReportsTheActualOperationAndError() {
  Edge.installThrown=IllegalStateException("INSTALL_NATIVE_THROW:-19999:errno=95")
  Edge.plan("after-thrown");panel.startUpgrade();assertTrue(pump.until { !panel.busy && !panel.readUnknown });pump.settle()
  assertEquals(1,Edge.installs.get());assertEquals(1,OperationErrors.events.size)
  assertEquals("SDK升级",OperationErrors.events.single().operation);assertTrue(OperationErrors.events.single().detail.contains("INSTALL_NATIVE_THROW:-19999:errno=95"))
 }
 @Test fun failedManualCheckReportsItsReadErrorAndPreservesTheLastVersion() {
  Edge.failRead(IllegalStateException("QUERY_NATIVE:-19999:errno=11"));var callbacks=0
  panel.checkForUpgrade { callbacks++ };assertTrue(pump.until { !panel.checking });pump.settle()
  assertEquals(0,callbacks);assertEquals("initial",panel.version);assertTrue(panel.readUnknown)
  val event=OperationErrors.events.single();assertEquals("SDK更新检查",event.operation);assertTrue(event.detail.contains("QUERY_NATIVE:-19999:errno=11"))
 }
 @Test fun failedBackgroundReadReportsItsLocationAndPreservesTheLastVersion() {
  Edge.failRead(IllegalStateException("VERSION_NATIVE:-19999:errno=11"));panel.refresh()
  assertTrue(pump.until { OperationErrors.events.isNotEmpty() });pump.settle()
  assertEquals("initial",panel.version);assertTrue(panel.readUnknown)
  val event=OperationErrors.events.single();assertEquals("首页 · SDK版本",event.operation);assertTrue(event.detail.contains("VERSION_NATIVE:-19999:errno=11"))
 }
}
''')
    deps = [entry.cached_jar(*item) for item in [
        ("org.jetbrains.kotlin", "kotlin-stdlib", "2.4.20"), ("org.jetbrains", "annotations", "13.0"),
        ("org.jetbrains.kotlinx", "kotlinx-coroutines-core-jvm", "1.11.0"),
        ("junit", "junit", "4.13.2"), ("org.hamcrest", "hamcrest-core", "1.3")]]
    compiler = entry.cached_jar("org.jetbrains.kotlin", "kotlin-compiler-embeddable", "2.4.20")
    java = entry.jdk_tool()
    jar = out / "panel-tests.jar"
    cp = os.pathsep.join(map(str, deps))
    commands = [
        ("compile", [java, "-Xms16m", "-Xmx256m", "-XX:+UseSerialGC", "-cp", os.pathsep.join(map(str, [compiler, *deps])),
                     "org.jetbrains.kotlin.cli.jvm.K2JVMCompiler", "-no-stdlib", "-no-reflect", "-nowarn", "-jvm-target", "17",
                     "-classpath", cp, "-d", jar, *sorted(sources.glob("*.kt"))]),
        ("test", [java, "-Xms16m", "-Xmx128m", "-XX:+UseSerialGC", "-cp", str(jar) + os.pathsep + cp,
                  "org.junit.runner.JUnitCore", "com.maplesu.core.ui.screen.settings.UltraUpdatePanelCompletionTest"])]
    steps = []
    output = ""
    for label, argv in commands:
        result = subprocess.run(list(map(str, argv)), cwd=ROOT, capture_output=True, text=True,
                                encoding="utf-8", errors="replace", timeout=55)
        output = result.stdout + result.stderr
        (out / (label + ".log")).write_text(output, encoding="utf-8")
        steps.append(dict(label=label, exitCode=result.returncode))
        print(label, result.returncode, output, flush=True)
        if result.returncode:
            break
    stable = before == [entry.bind(path) for path in paths]
    ok = re.search(r"OK \((\d+) tests?\)", output)
    failed = re.search(r"Tests run: (\d+),\s+Failures: (\d+)", output)
    passed = len(steps) == 2 and all(step["exitCode"] == 0 for step in steps) and stable
    record = dict(schema="maplesu-update-panel-completion/1", utc=datetime.datetime.now(datetime.timezone.utc).isoformat(),
                  passed=passed, tests=int(ok[1]) if ok else int(failed[1]) if failed else None,
                  failures=0 if ok else int(failed[2]) if failed else None, inputs=before,
                  productionInputsUnchangedDuringTests=stable, steps=steps,
                  generated=[entry.bind(path) for path in sorted(sources.glob("*.kt"))],
                  boundary="Complete unmodified production UltraEnvironmentUpdatePanel class, mergeCompletedReadback and BoundedPageRead compiled. Real coroutine launch, cancellation, generation, shared in-flight read and invalidation. Android/Compose delegates, mode/operation events and native SDK read edge are fixtures. No Gradle, APK, SDK/component build or device acceptance.")
    (out / "RESULT.json").write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
