"""Exercise production Settings SDK action methods with controlled native/UI edges."""
import argparse
import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools/specgen"))
sys.path.insert(0, str(ROOT / "tools"))
from specgen.product import cached_jar
from native_toolchain import jdk_tool


def body(text, marker):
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


def bind(path):
    data = path.read_bytes()
    return dict(path=str(path), bytes=len(data), sha256=hashlib.sha256(data).hexdigest())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--input-dir", type=Path, help="Replay previously captured production inputs by basename")
    args = parser.parse_args()
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=False)
    generated = out / "sources"
    generated.mkdir()
    paths = [
        ROOT / "manager/src/main/java/com/maplesu/core/ui/screen/settings/UltraEnvironmentSettings.kt",
        ROOT / "manager/src/main/java/com/maplesu/core/ui/screen/settings/UltraEnvironmentPanel.kt",
        ROOT / "manager/src/main/java/com/maplesu/core/ui/viewmodel/SettingsViewModel.kt",
        ROOT / "manager/src/main/java/dev/maplesu/manager/modules/UltraModulePolicyState.kt",
    ]
    if args.input_dir:
        paths = [args.input_dir.resolve() / path.name for path in paths]
    before = [bind(path) for path in paths]
    settings, panel, viewmodel, policy = [path.read_text(encoding="utf-8-sig") for path in paths]
    recovery = body(settings, "internal fun environmentRecoveryAction(")
    version_display = settings[settings.index("internal fun environmentVersionForDisplay("):].split("\n\n", 1)[0].strip()
    version_apply = body(settings, "    private fun applyFacts(facts: Facts)")
    diagnostic_detail = settings[settings.index("internal fun environmentDiagnosticDetail("):].split("/** Display only:", 1)[0].strip()
    error_reporters = "\n".join(body(viewmodel, marker) for marker in (
        "    private fun reportSettingFailure(operation: String, error: Throwable)",
        "    private fun reportSettingFailure(operation: String, detail: String)"))
    repair = body(settings, "    fun repairEnvironment(")
    uninstall = body(settings, "    private fun uninstall(")
    action = body(settings, "    private fun runAction(")
    install = body(settings[settings.index("class UltraEnvironmentInstallPanel"):], "    fun install()")
    upgrade = body(panel, "    fun startUpgrade()")
    version = body(panel, "    private fun readInstalledVersion()")
    load = body(viewmodel, "    fun setUltraModulePolicyLoad(")
    hide = body(viewmodel, "    fun setUltraModulePolicyHide(")
    policy_read = body(viewmodel, "    private fun refreshUltraModulePolicy()")

    def write(name, value):
        (generated / name).write_text(value, encoding="utf-8")

    write("Android.kt", '''package android.content
open class Context { fun getString(id:Int) = id.toString() }
''')
    write("Toast.kt", '''package android.widget
import android.content.Context
object Toast {
 const val LENGTH_SHORT=0; const val LENGTH_LONG=1
 val texts=java.util.Collections.synchronizedList(mutableListOf<String>())
 class Message(val text:String) { fun show() { texts += text } }
 fun makeText(context:Context,text:String,length:Int)=Message(text)
}
''')
    write("OperationErrors.kt", '''package com.maplesu.core.ui.component
object OperationErrors {
 data class Error(val operation:String,val detail:String)
 val errors=java.util.Collections.synchronizedList(mutableListOf<Error>())
 fun report(operation:String,detail:String) { errors += Error(operation,detail) }
}
''')
    write("Log.kt", '''package android.util
object Log {
 val lines=java.util.Collections.synchronizedList(mutableListOf<String>())
 fun w(tag:String,text:String):Int { lines += text;return 0 }
 fun w(tag:String,text:String,error:Throwable):Int { lines += "$text $error";return 0 }
}
''')
    write("Runtime.kt", '''package dev.maplesu.manager.runtime
object PageReadDeadline { fun context(timeout:Long):kotlin.coroutines.CoroutineContext=kotlin.coroutines.EmptyCoroutineContext }
''')
    write("Mode.kt", '''package dev.maplesu.manager.workmode
enum class WorkMode { LITE,KSU }
object ModeRuntime { var active:WorkMode?=null;val activation=Any() }
''')
    write("Repository.kt", '''package dev.maplesu.manager.modules
data class FixtureReceipt(val raw:String)
class UltraModulePolicyException(val receipt:FixtureReceipt):IllegalStateException("policy failure")
object UltraModulePolicyRepository {
 val reads=java.util.concurrent.atomic.AtomicInteger()
 fun read(context:android.content.Context):UltraModulePolicyState {
  reads.incrementAndGet();return UltraModulePolicyState(requested=3,loaded=true)
 }
}
''')
    write("Sdk.kt", '''package dev.maplesu.manager.runtime.ultra
import android.content.Context
import java.util.concurrent.atomic.AtomicInteger
import kotlin.coroutines.CoroutineContext
import kotlin.coroutines.EmptyCoroutineContext
const val ULTRA_ENVIRONMENT_ACTION_TIMEOUT_MILLIS=10_000L
suspend fun <T> runUltraEnvironmentAction(context:CoroutineContext=EmptyCoroutineContext, block:suspend ()->T):T=block()
enum class UltraEnvironmentInstallReadiness { NotChecked,Ready,NeedsImage,Unavailable }
object UltraEnvironmentProbe {
 enum class State { Running,NotInstalled,Unknown,Fault,NoKey }
 data class Snapshot(val state:State=State.NotInstalled,val managerOwnerIdentity:String?=null)
 var snapshot=Snapshot();fun currentSnapshot()=snapshot
}
class UltraLegacyCredential { companion object { fun read(context:Context)=UltraLegacyCredential() } }
data class Receipt(val succeeded:Boolean=true) { fun string(key:String)="5.2.1" }
class UltraRuntimeClient {
 fun withLegacyCredential(credential:UltraLegacyCredential)=this
 fun installedEnvironmentVersion():Receipt { Edge.versions.incrementAndGet();return Receipt() }
}
object UltraEnvironmentVersion { fun displayOf(value:String?)=value }
object UltraSdkLogging { fun redact(value:String)=value.replace("TOKEN_FIXTURE","<redacted>") }
object Edge {
 val installs=AtomicInteger();val repairs=AtomicInteger();val uninstalls=AtomicInteger();val versions=AtomicInteger()
 var result=UltraEnvironmentUpgrade.Result.SUBMITTED;var failure:String?=null
 var thrown:Exception?=null;var uninstallOk=true;var permanent:Boolean?=null
 fun reset() {
  installs.set(0);repairs.set(0);uninstalls.set(0);versions.set(0)
  result=UltraEnvironmentUpgrade.Result.SUBMITTED;failure=null;thrown=null;uninstallOk=true;permanent=null
  UltraEnvironmentProbe.snapshot=UltraEnvironmentProbe.Snapshot()
 }
}
object UltraEnvironmentUpgrade {
 enum class Result { SUBMITTED,FAILED,REFUSED }
 data class OperationState(val completedRevision:Long=0L)
 val operationFlow=kotlinx.coroutines.flow.MutableStateFlow(OperationState())
 val lastFailureReason get()=Edge.failure
 fun persistedFailure(context:Context)=Edge.failure
 fun installBundled(context:Context):Result { Edge.installs.incrementAndGet();Edge.thrown?.let { throw it };return Edge.result }
 fun repairEnvironment(context:Context):Result { Edge.repairs.incrementAndGet();Edge.thrown?.let { throw it };return Edge.result }
}
object UltraEnvironmentUninstaller {
 data class Result(val ok:Boolean,val sdkError:String="SDK_FIXTURE_EACCES",val sdkErrorCode:Int=-19933)
 fun uninstall(context:Context,permanent:Boolean):Result { Edge.uninstalls.incrementAndGet();Edge.permanent=permanent;return Result(Edge.uninstallOk) }
}
''')
    snippets = "\n".join([recovery, repair, uninstall, action, install, upgrade, version, load, hide, policy_read])
    names=sorted(set(re.findall(r"R\.string\.(\w+)", snippets)))
    write("Resources.kt", "package com.maplesu.core\nobject R { object string {\n"+
          "\n".join(f"const val {name}={index}" for index,name in enumerate(names,1))+"\n} }\n")
    write("Policy.kt", policy)
    common='''package com.maplesu.core.ui.screen.settings
import android.content.Context
import android.util.Log
import android.widget.Toast
import com.maplesu.core.R
import com.maplesu.core.ui.component.OperationErrors
import dev.maplesu.manager.runtime.PageReadDeadline
import dev.maplesu.manager.runtime.ultra.*
import dev.maplesu.manager.modules.UltraModulePolicyState
import kotlinx.coroutines.*
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.update
import java.util.concurrent.atomic.AtomicLong
private const val TAG="SettingsSdkEntryFixture"
internal enum class UltraEnvironmentRecoveryAction { NONE,RESTORE,REPAIR }
fun environmentRepairActionFailure(error:Exception,completed:Boolean)=if(completed) "repairReadback=$error" else "repairAction=$error"
'''
    write("Entries.kt", common+recovery+"\n"+version_display+"\n"+diagnostic_detail+'''
class VersionDisplayEntry {
 val context=Context();var version:String?="A";var lastFacts:Facts?=null
 var state=UltraEnvironmentProbe.State.NotInstalled
 var repairEvidencePublication:UltraEnvironmentProbe.Snapshot?=null;var currentRepairEvidence=false
 var observationDetail:String?=null;var kernelRootVerified=false;var observedAtWallClockMs=0L;var hookEnvironment=false
 data class Facts(val version:String?,val versionReadCompleted:Boolean,val detail:String?,
  val stateReadCompleted:Boolean=false,val stateFailureDetail:String?=null,
  val state:UltraEnvironmentProbe.State=UltraEnvironmentProbe.State.NotInstalled,
  val publication:UltraEnvironmentProbe.Snapshot?=null,val repairEvidence:Boolean=false,
  val kernelRootVerified:Boolean=false,val observedAt:Long=1L,val hookEnvironment:Boolean=false,
  val current:()->Boolean={true})
 fun observe(completed:Boolean,raw:String,observedState:UltraEnvironmentProbe.State=UltraEnvironmentProbe.State.NotInstalled,
  stateCompleted:Boolean=false,stateError:String?=null) {
  applyFacts(Facts(null,completed,raw,stateReadCompleted=stateCompleted,stateFailureDetail=stateError,state=observedState))
 }
'''+version_apply+'''
}
class EnvironmentEntry(val scope:CoroutineScope) {
 val context=Context();var diagnosticsOnly=true;var busy=false;var actionFailureDetail:String?=null
 var reads=0;var applied=0;var failReadback=false
 suspend fun readFacts():Int { reads++;if(failReadback) throw IllegalStateException("READBACK_FIXTURE");return 1 }
 fun applyFacts(facts:Int) { applied++ }
 fun remove(permanent:Boolean) { uninstall(permanent) }
'''+repair+"\n"+uninstall+"\n"+action+'''
}
class InstallEntry(val scope:CoroutineScope) {
 val context=Context();var busy=false;var refreshJob:Job?=null
 var message:String?=null;var detail:String?=null
 var readiness=UltraEnvironmentInstallReadiness.NotChecked
 val homeMode:Any?=null;val homeConfirmedAbsent=false;var refreshes=0
 fun eligible()=false
 fun refresh(mode:Any?,confirmedAbsent:Boolean) { refreshes++ }
'''+install+'''
}
class UpdateEntry(val scope:CoroutineScope) {
 val context=Context();var busy=false;var allowed=false;var reading:Job?=null;var upgrading:Job?=null
 var checking=false;var readGeneration=0L;val readRequests=AtomicLong();var observation:Any?=null
 var latestFacts:Any?=null;var last:Any?=null;var readUnknown=false;var completions=0
 val toasts=mutableListOf<Int>()
 fun toast(id:Int) { toasts += id }
 fun logReadFailure(error:Exception) { Log.w(TAG,"$error") }
 fun operationChanged(state:UltraEnvironmentUpgrade.OperationState,context:kotlin.coroutines.CoroutineContext) { completions++ }
 fun readVersion()=readInstalledVersion()
'''+upgrade+"\n"+version+'''
}
data class UiState(val ultraModulePolicy:UltraModulePolicyState)
object SettingsSnapshotCache { var writes=0;fun store(state:UiState) { writes++ } }
class PolicyEntry(state:UltraModulePolicyState,val viewModelScope:CoroutineScope=CoroutineScope(SupervisorJob())) {
 val _uiState=MutableStateFlow(UiState(state));var saved:UltraModulePolicyState?=null;var writes=0
 var ultraPolicyRead:Job?=null;var ultraPolicyGeneration=0L;var ultraPolicyCommitted=state;val ksuApp=Context()
 var ultraPolicyPending=0
 val ultraPolicyMutex=kotlinx.coroutines.sync.Mutex()
 fun readPolicy() { refreshUltraModulePolicy() }
 fun saveUltraModulePolicy(target:UltraModulePolicyState) { writes++;saved=target }
'''+load+"\n"+hide+"\n"+policy_read+"\n"+error_reporters+"\n}\n")
    write("EntryTests.kt", '''package com.maplesu.core.ui.screen.settings
import com.maplesu.core.R
import com.maplesu.core.ui.component.OperationErrors
import android.widget.Toast
import android.util.Log
import dev.maplesu.manager.runtime.ultra.*
import dev.maplesu.manager.modules.UltraModulePolicyState
import kotlinx.coroutines.*
import org.junit.Assert.*
import org.junit.Before
import org.junit.Test
class SettingsSdkEntryTest {
 @Before fun reset() {
  Edge.reset();Toast.texts.clear();OperationErrors.errors.clear();Log.lines.clear();SettingsSnapshotCache.writes=0
  dev.maplesu.manager.modules.UltraModulePolicyRepository.reads.set(0)
  dev.maplesu.manager.workmode.ModeRuntime.active=null
 }
 private suspend fun CoroutineScope.drain() { coroutineContext.job.children.toList().joinAll() }
 @Test fun diagnosticRepairReachesTheActualRepairEntryOnce() = runBlocking {
  val entry=EnvironmentEntry(this);entry.repairEnvironment();drain()
  assertEquals(1,Edge.repairs.get());assertEquals(0,Edge.installs.get());assertEquals(1,entry.applied)
  assertTrue(OperationErrors.errors.isEmpty());assertTrue(Toast.texts.isEmpty())
 }
 @Test fun diagnosticRestoreReachesTheActualInstallEntryOnce() = runBlocking {
  val entry=EnvironmentEntry(this);entry.repairEnvironment(fullInstall=true);drain()
  assertEquals(1,Edge.installs.get());assertEquals(0,Edge.repairs.get())
 }
 @Test fun environmentBusySuppressesOnlyTheDuplicateInFlightAction() = runBlocking {
  val entry=EnvironmentEntry(this);entry.repairEnvironment();entry.repairEnvironment();drain()
  assertEquals(1,Edge.repairs.get());assertFalse(entry.busy)
 }
 @Test fun realRepairFailureRemainsAFailure() = runBlocking {
  Edge.result=UltraEnvironmentUpgrade.Result.FAILED;Edge.failure="NATIVE_FIXTURE:-19933:errno=13;TOKEN_FIXTURE"
  val entry=EnvironmentEntry(this);entry.repairEnvironment();drain()
  assertEquals(1,Edge.repairs.get());val error=OperationErrors.errors.single()
  assertEquals("SDK安装／恢复",error.operation);assertTrue(error.detail.contains("-19933"));assertTrue(error.detail.contains("errno=13"));assertFalse(error.detail.contains("TOKEN_FIXTURE"))
 }
 @Test fun postCommitReadbackFailureRetainsSubmissionAndItsOriginalDetail() = runBlocking {
  val entry=EnvironmentEntry(this);entry.failReadback=true;entry.repairEnvironment();drain()
  assertEquals(1,Edge.repairs.get());assertTrue(entry.actionFailureDetail!!.contains("READBACK_FIXTURE"))
  val error=OperationErrors.errors.single();assertEquals("SDK安装／恢复 · 结果读回",error.operation)
  assertTrue(error.detail.contains("READBACK_FIXTURE"));assertTrue(Toast.texts.isEmpty())
 }
 @Test fun diagnosticUninstallReachesTheSdkForBothChoices() = runBlocking {
  val entry=EnvironmentEntry(this);entry.remove(true);drain()
  assertEquals(1,Edge.uninstalls.get());assertEquals(true,Edge.permanent)
  entry.remove(false);drain();assertEquals(2,Edge.uninstalls.get());assertEquals(false,Edge.permanent)
 }
 @Test fun uninstallErrorRetainsSdkCodeAndMessage() = runBlocking {
  Edge.uninstallOk=false;val entry=EnvironmentEntry(this);entry.remove(true);drain()
  assertEquals(1,Edge.uninstalls.get());assertEquals(0,entry.applied)
  assertTrue(Log.lines.any { it.contains("SDK_FIXTURE_EACCES") && it.contains("-19933") })
  val error=OperationErrors.errors.single();assertEquals("SDK卸载",error.operation)
  assertTrue(error.detail.contains("SDK_FIXTURE_EACCES"));assertTrue(error.detail.contains("-19933"))
 }
 @Test fun manualInstallCallsSdkEvenWhenEligibilitySnapshotSaysFalse() = runBlocking {
  val entry=InstallEntry(this);entry.install();drain()
  assertEquals(1,Edge.installs.get());assertEquals(1,entry.refreshes);assertFalse(entry.busy)
  assertTrue(OperationErrors.errors.isEmpty());assertTrue(Toast.texts.isEmpty())
 }
 @Test fun installBusyKeepsSingleSubmissionAndRealFailureReason() = runBlocking {
  Edge.result=UltraEnvironmentUpgrade.Result.FAILED;Edge.failure="NATIVE_FIXTURE:-19933:EACCES"
  val entry=InstallEntry(this);entry.install();entry.install();drain()
  assertEquals(1,Edge.installs.get());assertEquals("NATIVE_FIXTURE:-19933:EACCES",entry.detail)
  assertNull(entry.message);val error=OperationErrors.errors.single()
  assertEquals("SDK安装",error.operation);assertTrue(error.detail.contains("NATIVE_FIXTURE:-19933:EACCES"))
 }
 @Test fun installThrownExceptionStaysVisible() = runBlocking {
  Edge.thrown=IllegalStateException("SDK_FIXTURE_THROW")
  val entry=InstallEntry(this);entry.install();drain()
  assertEquals(1,Edge.installs.get());assertTrue(entry.detail!!.contains("SDK_FIXTURE_THROW"));assertNull(entry.message)
  assertTrue(OperationErrors.errors.single().detail.contains("SDK_FIXTURE_THROW"))
 }
 @Test fun updateCallsSdkWithoutTheHomeAllowedSnapshot() = runBlocking {
  val entry=UpdateEntry(this);entry.startUpgrade();entry.startUpgrade();drain()
  assertEquals(1,Edge.installs.get());assertEquals(1,entry.completions);assertFalse(entry.busy)
  assertTrue(OperationErrors.errors.isEmpty());assertTrue(Toast.texts.isEmpty())
 }
 @Test fun updateRefusedReceiptKeepsItsFailureUi() = runBlocking {
  Edge.result=UltraEnvironmentUpgrade.Result.REFUSED;Edge.failure="UPGRADE_FIXTURE:-19997:errno=116"
  val entry=UpdateEntry(this);entry.startUpgrade();drain()
  assertEquals(1,Edge.installs.get());val error=OperationErrors.errors.single()
  assertEquals("SDK升级",error.operation);assertTrue(error.detail.contains("-19997"));assertTrue(error.detail.contains("errno=116"))
 }
 @Test fun cachedNotInstalledDoesNotBlockARealVersionRead() {
  val entry=UpdateEntry(CoroutineScope(SupervisorJob()))
  assertEquals("5.2.1",entry.readVersion());assertEquals(1,Edge.versions.get())
 }
 @Test fun loadPolicyWritesWithoutLoadedOrOperableCache() {
  val entry=PolicyEntry(UltraModulePolicyState())
  entry.setUltraModulePolicyLoad(true);assertEquals(1,entry.writes);assertEquals(1,entry.saved!!.requested)
 }
 @Test fun hidePolicyWritesWithoutCapabilityOrOperableCache() {
  val entry=PolicyEntry(UltraModulePolicyState(requested=1))
  entry.setUltraModulePolicyHide(true);assertEquals(1,entry.writes);assertEquals(3,entry.saved!!.requested)
 }
 @Test fun unknownModeStillReadsTheActualModulePolicy() = runBlocking {
  val entry=PolicyEntry(UltraModulePolicyState(),this);entry.readPolicy();drain()
  assertEquals(1,dev.maplesu.manager.modules.UltraModulePolicyRepository.reads.get())
  assertEquals(3,entry._uiState.value.ultraModulePolicy.requested);assertEquals(1,SettingsSnapshotCache.writes)
 }
 @Test fun modulePolicyReadBusySuppressesOnlyTheDuplicateInFlightRead() = runBlocking {
  val entry=PolicyEntry(UltraModulePolicyState(),this);entry.readPolicy();entry.readPolicy();drain()
  assertEquals(1,dev.maplesu.manager.modules.UltraModulePolicyRepository.reads.get())
 }
 @Test fun knownKsuKeepsTheSdkReadOnItsOwnRoute() = runBlocking {
  dev.maplesu.manager.workmode.ModeRuntime.active=dev.maplesu.manager.workmode.WorkMode.KSU
  val entry=PolicyEntry(UltraModulePolicyState(),this);entry.readPolicy();drain()
  assertEquals(0,dev.maplesu.manager.modules.UltraModulePolicyRepository.reads.get())
 }
 @Test fun newerPolicyGenerationDiscardsTheOldReadBeforeDispatch() = runBlocking {
  val entry=PolicyEntry(UltraModulePolicyState(requested=1),this)
  entry.readPolicy();entry.ultraPolicyGeneration++;drain()
  assertEquals(0,dev.maplesu.manager.modules.UltraModulePolicyRepository.reads.get())
  assertEquals(1,entry._uiState.value.ultraModulePolicy.requested);assertEquals(0,SettingsSnapshotCache.writes)
 }
 @Test fun unfinishedVersionReceiptKeepsVersionSilentlyAndCompletedFailureReportsOriginalCode() {
  val entry=VersionDisplayEntry()
  entry.observe(false,"operation=get_installed;sdkErrorCode=-19999;errno=115;EINPROGRESS;TOKEN_FIXTURE")
  assertEquals("A",entry.version);assertTrue(OperationErrors.errors.isEmpty())
  entry.observe(true,"operation=get_installed;sdkErrorCode=-19933;errno=13;TOKEN_FIXTURE")
  assertNull(entry.version);val error=OperationErrors.errors.single()
  assertEquals("设置 · SDK版本",error.operation);assertTrue(error.detail.contains("-19933"))
  assertTrue(error.detail.contains("errno=13"));assertFalse(error.detail.contains("TOKEN_FIXTURE"))
 }
 @Test fun pendingFactsKeepTheLastStatusAndCompletedNegativeUpdatesIt() {
  val entry=VersionDisplayEntry();entry.state=UltraEnvironmentProbe.State.Running
  entry.observe(false,"sdkErrorCode=-19999;errno=115;EINPROGRESS",UltraEnvironmentProbe.State.Fault)
  assertEquals("A",entry.version);assertEquals(UltraEnvironmentProbe.State.Running,entry.state)
  assertTrue(OperationErrors.errors.isEmpty())
  entry.observe(true,"sdkErrorCode=-19933;errno=13",UltraEnvironmentProbe.State.Fault,stateCompleted=true)
  assertNull(entry.version);assertEquals(UltraEnvironmentProbe.State.Fault,entry.state)
  assertTrue(OperationErrors.errors.single().detail.contains("-19933"))
 }
 @Test fun versionUsesActualReadsRetainsUnknownAndClearsCompletedFailure() {
  var version:String?=null
  version=environmentVersionForDisplay(version,"A",true);assertEquals("A",version)
  version=environmentVersionForDisplay(version,null,false);assertEquals("A",version)
  version=environmentVersionForDisplay(version,"B",true);assertEquals("B",version)
  version=environmentVersionForDisplay(version,null,true);assertNull(version)
  version=environmentVersionForDisplay(version,"C",true);assertEquals("C",version)
 }
 @Test fun everyObservedStateKeepsAManualRecoveryEntry() {
  for(state in UltraEnvironmentProbe.State.entries) for(root in listOf(false,true))
   for(evidence in listOf(false,true)) for(diagnostic in listOf(false,true)) for(hook in listOf(false,true)) {
    assertNotEquals("$state/$root/$evidence/$diagnostic/$hook",UltraEnvironmentRecoveryAction.NONE,
      environmentRecoveryAction(state,root,evidence,diagnostic,hook))
   }
 }
}
''')
    deps=[cached_jar(*item) for item in [
        ("org.jetbrains.kotlin","kotlin-stdlib","2.4.20"),("org.jetbrains","annotations","13.0"),
        ("org.jetbrains.kotlinx","kotlinx-coroutines-core-jvm","1.11.0"),
        ("junit","junit","4.13.2"),("org.hamcrest","hamcrest-core","1.3")]]
    compiler=cached_jar("org.jetbrains.kotlin","kotlin-compiler-embeddable","2.4.20")
    java=jdk_tool()
    jar=out/"entry-tests.jar"
    cp=os.pathsep.join(map(str,deps))
    commands=[("compile",[java,"-Xms16m","-Xmx256m","-XX:+UseSerialGC","-cp",os.pathsep.join(map(str,[compiler,*deps])),
        "org.jetbrains.kotlin.cli.jvm.K2JVMCompiler","-no-stdlib","-no-reflect","-nowarn","-jvm-target","17",
        "-classpath",cp,"-d",jar,*sorted(generated.glob("*.kt"))]),
        ("test",[java,"-Xms16m","-Xmx128m","-XX:+UseSerialGC","-cp",str(jar)+os.pathsep+cp,
        "org.junit.runner.JUnitCore","com.maplesu.core.ui.screen.settings.SettingsSdkEntryTest"])]
    steps=[];output=""
    for label,argv in commands:
        result=subprocess.run(list(map(str,argv)),cwd=ROOT,capture_output=True,text=True,encoding="utf-8",errors="replace",timeout=55)
        output=result.stdout+result.stderr
        (out/(label+".log")).write_text(output,encoding="utf-8")
        steps.append(dict(label=label,exitCode=result.returncode))
        print(label,result.returncode,output,flush=True)
        if result.returncode: break
    stable=before==[bind(path) for path in paths]
    passed=len(steps)==2 and all(step["exitCode"]==0 for step in steps) and stable
    ok=re.search(r"OK \((\d+) tests?\)",output)
    failed=re.search(r"Tests run: (\d+),\s+Failures: (\d+)",output)
    record=dict(schema="maplesu-settings-sdk-entry/1",utc=datetime.datetime.now(datetime.timezone.utc).isoformat(),
        passed=passed,tests=int(ok[1]) if ok else int(failed[1]) if failed else None,
        failures=0 if ok else int(failed[2]) if failed else None,inputs=before,inputsUnchanged=stable,steps=steps,
        generated=[bind(path) for path in sorted(generated.glob("*.kt"))],
        boundary="Unmodified complete production Settings repairEnvironment, uninstall, runAction, install, startUpgrade, readInstalledVersion, setUltraModulePolicyLoad/Hide, refreshUltraModulePolicy methods and recovery chooser; real full UltraModulePolicyState. Android UI/log, coroutine scope owners, readback, policy persistence and SDK/native calls are fixtures. Counts prove entry reaches SDK edge, original receipt propagation, error-only announcements, complete production version applyFacts unknown/completed receipt handling and display sequence; not actual native service or device acceptance. No Gradle, APK, native build or device operation.")
    (out/"RESULT.json").write_text(json.dumps(record,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    return 0 if passed else 1


if __name__=="__main__": raise SystemExit(main())
