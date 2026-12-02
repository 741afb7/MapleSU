"""Replay Settings observation feedback and policy read/write races using production bodies."""
import argparse
import datetime
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("entry_harness", ROOT / "scripts/tests/test-settings-sdk-entry-gates.py")
entry_harness = importlib.util.module_from_spec(spec)
spec.loader.exec_module(entry_harness)
body, bind = entry_harness.body, entry_harness.bind
cached_jar, jdk_tool = entry_harness.cached_jar, entry_harness.jdk_tool


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--input-dir", type=Path)
    args = parser.parse_args()
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=False)
    generated = out / "sources"
    generated.mkdir()
    temporary = out / "temp"
    temporary.mkdir()
    env = os.environ.copy()
    env.update(TEMP=str(temporary), TMP=str(temporary), TMPDIR=str(temporary))
    paths = [ROOT / "manager/src/main/java/com/maplesu/core/ui/screen/settings/UltraEnvironmentSettings.kt",
             ROOT / "manager/src/main/java/com/maplesu/core/ui/viewmodel/SettingsViewModel.kt"]
    if args.input_dir:
        paths = [args.input_dir / path.name for path in paths]
    before = [bind(path) for path in paths]
    settings, viewmodel = [path.read_text(encoding="utf-8-sig") for path in paths]
    remember_panel = body(settings, "fun rememberUltraEnvironmentPanel(enabled:")
    observe = body(settings, "    internal suspend fun observeDiagnostic()")
    detail = settings[settings.index("internal fun environmentDiagnosticDetail("):].split("/** Display only:", 1)[0].strip()
    policy_read = body(viewmodel, "    private fun refreshUltraModulePolicy()")
    policy_save = body(viewmodel, "    private fun saveUltraModulePolicy(")
    error_reporters = "\n".join(body(viewmodel, marker) for marker in (
        "    private fun reportSettingFailure(operation: String, error: Throwable)",
        "    private fun reportSettingFailure(operation: String, detail: String)"))
    snippets = "\n".join([remember_panel, observe, detail, policy_read, policy_save, error_reporters])

    def write(name, value):
        (generated / name).write_text(value, encoding="utf-8")

    write("Android.kt", "package android.content\nopen class Context { val applicationContext get()=this }\n")
    write("Toast.kt", """package android.widget
object Toast {
 const val LENGTH_LONG=1
 class Message { fun show() {} }
 fun makeText(context:android.content.Context, text:Int, length:Int)=Message()
}
""")
    write("OperationErrors.kt", """package com.maplesu.core.ui.component
object OperationErrors {
 data class Error(val operation:String,val detail:String)
 val errors=java.util.Collections.synchronizedList(mutableListOf<Error>())
 fun report(operation:String,detail:String) { errors += Error(operation,detail) }
}
""")
    write("Log.kt", """package android.util
object Log { fun w(tag:String,text:String,error:Throwable):Int=0 }
""")
    names = sorted(set(re.findall(r"R\.string\.(\w+)", snippets)))
    write("Resources.kt", "package com.maplesu.core\nobject R { object string {\n" +
          "\n".join(f"const val {name}={index}" for index, name in enumerate(names, 1)) + "\n} }\n")
    write("Mode.kt", """package dev.maplesu.manager.workmode
enum class WorkMode { LITE,KSU }
object ModeRuntime { var active:WorkMode?=WorkMode.LITE;var activation=Any() }
""")
    write("Policy.kt", """package dev.maplesu.manager.modules
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
enum class UltraModulePolicyBackend { SDK,HOOK }
data class UltraModulePolicyState(val requested:Int=0,val effective:Int?=null,val loaded:Boolean=false,
 val error:String?=null,val unverifiedHide:Boolean=false,val backend:UltraModulePolicyBackend=UltraModulePolicyBackend.SDK) {
 val needsEnvironmentUpgrade get()=false
}
data class FixtureReceipt(val raw:String)
class UltraModulePolicyException(val receipt:FixtureReceipt):IllegalStateException("policy failure")
object UltraModulePolicyRepository {
 @Volatile var stored=UltraModulePolicyState(loaded=true)
 @Volatile var savePending=false
 @Volatile var failure:Exception?=null
 var saveStarted=CountDownLatch(1);var saveRelease=CountDownLatch(1);var readStarted=CountDownLatch(1)
 data class SaveStep(val failure:Exception?=null,val effective:Int?=0,val persistBeforeFailure:Boolean=false,
  val started:CountDownLatch=CountDownLatch(1),val release:CountDownLatch=CountDownLatch(1))
 val script=java.util.concurrent.CopyOnWriteArrayList<SaveStep>()
 val saves=java.util.concurrent.CopyOnWriteArrayList<Int>()
 val events=java.util.concurrent.CopyOnWriteArrayList<String>()
 fun script(vararg steps:SaveStep) { script.addAll(steps) }
 private val storageLock=Any()
 val readsBeforeSave=java.util.concurrent.atomic.AtomicInteger()
 fun reset() { stored=UltraModulePolicyState(loaded=true);savePending=false;failure=null
  saveStarted=CountDownLatch(1);saveRelease=CountDownLatch(1);readStarted=CountDownLatch(1);readsBeforeSave.set(0)
  script.clear();saves.clear();events.clear() }
 fun read(context:android.content.Context):UltraModulePolicyState {
  return synchronized(storageLock) {
   if(savePending) readsBeforeSave.incrementAndGet();readStarted.countDown();failure?.let{throw it};stored
  }
 }
 fun save(context:android.content.Context,requested:Int,unverifiedHide:Boolean):UltraModulePolicyState {
  val index=saves.size;saves.add(requested);events.add("submit:"+index+":"+requested)
  if(script.isNotEmpty()) {
   val step=script[index];step.started.countDown()
   try { check(step.release.await(3,TimeUnit.SECONDS))
    if(step.persistBeforeFailure) synchronized(storageLock) {
     stored=UltraModulePolicyState(requested=requested,effective=step.effective,loaded=true)
     events.add("persisted-before-error:"+index+":"+requested)
    }
    step.failure?.let{throw it}
    return synchronized(storageLock) {
     stored=UltraModulePolicyState(requested=requested,effective=step.effective,loaded=true)
     events.add("success:"+index+":"+requested);stored
    }
   } catch(error:Exception) { events.add("failure:"+index+":"+requested+":"+error.message);throw error }
  }
  // Delay dispatch before entering the serialized repository/native persistence edge.
  savePending=true;saveStarted.countDown()
  try { check(saveRelease.await(3,TimeUnit.SECONDS));failure?.let{throw it}
   return synchronized(storageLock) { stored=UltraModulePolicyState(requested=requested,loaded=true);stored }
  } finally { savePending=false }
 }
}
""")
    write("Runtime.kt", """package dev.maplesu.manager.runtime.ultra
import dev.maplesu.manager.workmode.ModeRuntime
object UltraSdkLogging { fun redact(value:String)=value.replace("TOKEN_FIXTURE","<redacted>") }
object UltraEnvironmentUpgrade {
 var persisted:String?=null
 fun persistedFailure(context:android.content.Context):String?=persisted
}
object UltraEnvironmentProbe {
 enum class State { Running,Unknown }
 data class Snapshot(val state:State=State.Unknown,val modeActivation:Any=ModeRuntime.activation,
  val managerOwnerIdentity:String?="owner",val legacyCredentialFingerprint:String?=null,
  val kernelRootVerified:Boolean=false,val sdkChannelAvailable:Boolean=false,val detail:String?=null,
  val rootProbeDetail:String?=null,val managerSuFailureDetail:String?=null,
  val observedAtElapsedMs:Long=-1,val observedAtWallClockMs:Long=0)
 var snapshot=Snapshot()
 val observations=com.maplesu.core.ui.screen.settings.ObservationFlow { snapshot }
 fun currentSnapshot(context:android.content.Context?=null)=snapshot
}
""")
    write("Entries.kt", """package com.maplesu.core.ui.screen.settings
import android.content.Context
import android.widget.Toast
import com.maplesu.core.R
import com.maplesu.core.ui.component.OperationErrors
import dev.maplesu.manager.runtime.ultra.*
import dev.maplesu.manager.workmode.*
import dev.maplesu.manager.modules.UltraModulePolicyState
import kotlinx.coroutines.*
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import java.util.concurrent.atomic.AtomicLong
import kotlin.reflect.KProperty
fun stringResource(id:Int)="resource-$id"
fun UltraModulePolicyState.statusRes():Int?=null
class ObservationFlow<T>(val read:()->T)
class Value<T>(val read:()->T) { operator fun getValue(owner:Any?,property:KProperty<*>)=read() }
fun <T> ObservationFlow<T>.collectAsStateWithLifecycle(initialValue:T)=Value(read)
object LocalContext { val current=Context() }
object Compose {
 var slot=0;val values=mutableMapOf<Int,Pair<List<Any?>,Any?>>()
 fun reset() { slot=0;values.clear() }
 fun render() { slot=0 }
 fun changed(keys:List<Any?>):Boolean { val index=slot++;val old=values[index]
  values[index]=keys to null;return old?.first!=keys }
}
fun <T> remember(vararg keys:Any?, block:()->T):T { val index=Compose.slot++;val old=Compose.values[index]
 if(old?.first==keys.toList()) { @Suppress("UNCHECKED_CAST") return old.second as T }
 return block().also{Compose.values[index]=keys.toList() to it} }
fun rememberCoroutineScope()=CoroutineScope(SupervisorJob()+Dispatchers.Unconfined)
fun LaunchedEffect(vararg keys:Any?, block:suspend ()->Unit) {
 if(Compose.changed(keys.toList())) runBlocking{block()} }
class ResumeScope { fun onPauseOrDispose(block:()->Unit) {} }
fun LifecycleResumeEffect(vararg keys:Any?, block:ResumeScope.()->Unit) {
 if(Compose.changed(keys.toList())) ResumeScope().block() }
fun renderSettingsPanel(enabled:Boolean,foreground:Boolean):UltraEnvironmentPanel? {
 val method=Class.forName("com.maplesu.core.ui.screen.settings.EntriesKt").declaredMethods
  .single{it.name=="rememberUltraEnvironmentPanel"}
 return (if(method.parameterCount==1) method.invoke(null,enabled)
  else method.invoke(null,enabled,foreground)) as UltraEnvironmentPanel?
}
""" + detail + "\n" + """
class UltraEnvironmentPanel(val context:Context,val scope:CoroutineScope,
 initialSnapshot:UltraEnvironmentProbe.Snapshot) {
 var reads=0;var diagnosticsOnly=false;var currentRepairEvidence=false
 var repairEvidencePublication:UltraEnvironmentProbe.Snapshot?=null
 var state=initialSnapshot.state;var kernelRootVerified=false;var observedAtWallClockMs=0L
 var observationDetail:String?="operation=state;sdkError=ERR_FAULT;sdkErrorCode=-19999"
 fun currentDiagnosticObservation()=UltraEnvironmentProbe.snapshot
 fun loadInitialState() { reads++
  UltraEnvironmentProbe.snapshot=UltraEnvironmentProbe.snapshot.copy(
   detail=if(reads%2==1)"sdkErrorCode=-19999" else null,
   sdkChannelAvailable=reads%2==0,observedAtElapsedMs=reads.toLong()) }
""" + observe + "\n}\n" + remember_panel + """
data class UiState(val ultraModulePolicy:UltraModulePolicyState)
object SettingsSnapshotCache { fun store(state:UiState) {} }
class PolicyEntry(state:UltraModulePolicyState) {
 val _uiState=MutableStateFlow(UiState(state));val viewModelScope=CoroutineScope(SupervisorJob()+Dispatchers.Default)
 var ultraPolicyRead:Job?=null;var ultraPolicyGeneration=0L;var ultraPolicyCommitted=state;var ultraPolicyPending=0
 val ultraPolicyMutex=Mutex();val ksuApp=Context();val localRevision=AtomicLong()
 fun save(requested:Int) { saveUltraModulePolicy(_uiState.value.ultraModulePolicy.copy(requested=requested)) }
 fun read() { refreshUltraModulePolicy() }
 suspend fun drain() { viewModelScope.coroutineContext.job.children.toList().joinAll() }
""" + policy_read + "\n" + policy_save + "\n" + error_reporters + "\n}\n")
    write("Tests.kt", """package com.maplesu.core.ui.screen.settings
import dev.maplesu.manager.runtime.ultra.*
import dev.maplesu.manager.modules.*
import com.maplesu.core.ui.component.OperationErrors
import dev.maplesu.manager.workmode.*
import kotlinx.coroutines.*
import java.util.concurrent.TimeUnit
import org.junit.Assert.*
import org.junit.Before
import org.junit.Test
class SettingsRefreshRaceTest {
 @Before fun reset() { ModeRuntime.active=WorkMode.LITE;ModeRuntime.activation=Any()
  UltraEnvironmentProbe.snapshot=UltraEnvironmentProbe.Snapshot();UltraEnvironmentUpgrade.persisted=null
  Compose.reset();UltraModulePolicyRepository.reset();OperationErrors.errors.clear() }
 @Test fun observationChangesDoNotScheduleAnotherHealthRead() {
  var panel:UltraEnvironmentPanel?=null
  repeat(5) { Compose.render();panel=rememberUltraEnvironmentPanel(true) }
  assertEquals(1,panel!!.reads)
 }
 @Test fun precomposedSettingsDoesNotStartAutomaticSdkReads() {
  var panel:UltraEnvironmentPanel?=null
  repeat(3) { Compose.render();panel=renderSettingsPanel(true,false) }
  assertEquals(0,panel!!.reads)
  Compose.render();panel=renderSettingsPanel(true,true);assertEquals(1,panel!!.reads)
  Compose.render();panel=renderSettingsPanel(true,false);assertEquals(1,panel!!.reads)
  Compose.render();panel=renderSettingsPanel(true,true);assertEquals(2,panel!!.reads)
 }
 @Test fun unfinishedUnknownDoesNotEraseTheLastActualFailure()=runBlocking {
  val panel=UltraEnvironmentPanel(LocalContext.current,this,UltraEnvironmentProbe.snapshot)
  panel.observeDiagnostic();assertTrue(panel.observationDetail!!.contains("-19999"))
 }
 @Test fun historicalInstallErrorDoesNotReplaceTheCurrentSdkFailureOnInvalidation()=runBlocking {
  val panel=UltraEnvironmentPanel(LocalContext.current,this,UltraEnvironmentProbe.snapshot)
  UltraEnvironmentUpgrade.persisted="OLD_INSTALL_FAILED"
  panel.observeDiagnostic();assertTrue(panel.observationDetail!!.contains("-19999"))
 }
 @Test fun ordinaryObservationClearsThePreviousFailureButKeepsTheActualReadState()=runBlocking {
  val panel=UltraEnvironmentPanel(LocalContext.current,this,UltraEnvironmentProbe.snapshot)
  UltraEnvironmentProbe.snapshot=UltraEnvironmentProbe.snapshot.copy(state=UltraEnvironmentProbe.State.Running,
   observedAtElapsedMs=20,detail="sdkError=OK;sdkErrorCode=0")
  panel.observeDiagnostic();assertEquals("sdkError=OK;sdkErrorCode=0",panel.observationDetail)
  // Ordinary Settings reads publish state only through the completed SDK environmentState receipt.
  assertEquals(UltraEnvironmentProbe.State.Unknown,panel.state)
 }
 @Test fun diagnosticObservationClearsThePreviousFailureAndAcceptsTheObservedState()=runBlocking {
  val panel=UltraEnvironmentPanel(LocalContext.current,this,UltraEnvironmentProbe.snapshot)
  panel.diagnosticsOnly=true
  UltraEnvironmentProbe.snapshot=UltraEnvironmentProbe.snapshot.copy(state=UltraEnvironmentProbe.State.Running,
   observedAtElapsedMs=20,detail="sdkError=OK;sdkErrorCode=0")
  panel.observeDiagnostic();assertEquals("sdkError=OK;sdkErrorCode=0",panel.observationDetail)
  assertEquals(UltraEnvironmentProbe.State.Running,panel.state)
 }
 @Test fun newerActualFailureReplacesThePreviousFailure()=runBlocking {
  val panel=UltraEnvironmentPanel(LocalContext.current,this,UltraEnvironmentProbe.snapshot)
  UltraEnvironmentProbe.snapshot=UltraEnvironmentProbe.snapshot.copy(observedAtElapsedMs=20,detail="sdkErrorCode=-19997;errno=ESTALE")
  panel.observeDiagnostic();assertTrue(panel.observationDetail!!.contains("ESTALE"))
 }
 @Test fun backgroundReadWaitsForTheQueuedPolicySaveAndItsUiPublication()=runBlocking {
  val entry=PolicyEntry(UltraModulePolicyRepository.stored);entry.save(1)
  assertTrue(UltraModulePolicyRepository.saveStarted.await(2,TimeUnit.SECONDS))
  entry.read()
  try { assertFalse("read published while the preceding user save was still queued",
    UltraModulePolicyRepository.readStarted.await(150,TimeUnit.MILLISECONDS))
  } finally { UltraModulePolicyRepository.saveRelease.countDown();entry.drain() }
  assertEquals(0,UltraModulePolicyRepository.readsBeforeSave.get())
  assertEquals(1,entry._uiState.value.ultraModulePolicy.requested);assertTrue(OperationErrors.errors.isEmpty())
 }
 @Test fun realPolicySaveErrorIsRetainedAfterVisualRollback()=runBlocking {
  val entry=PolicyEntry(UltraModulePolicyRepository.stored)
  UltraModulePolicyRepository.failure=IllegalStateException("ERR_MODULE_UNKNOWN:-19999:errno=EAGAIN")
  UltraModulePolicyRepository.saveRelease.countDown();entry.save(1);entry.drain()
  assertEquals(0,entry._uiState.value.ultraModulePolicy.requested)
  assertNull(entry._uiState.value.ultraModulePolicy.error)
  assertTrue(OperationErrors.errors.single().detail.contains("-19999"))
 }
 @Test fun cancelledPolicyReadDoesNotPublishAReadFailure()=runBlocking {
  val original=UltraModulePolicyRepository.stored
  val entry=PolicyEntry(original)
  UltraModulePolicyRepository.failure=CancellationException("route left")
  entry.read();entry.drain();assertEquals(original,entry._uiState.value.ultraModulePolicy)
  assertTrue(OperationErrors.errors.isEmpty())
 }
 @Test fun policyReadErrorShowsNativeReceiptAndUsesRedaction()=runBlocking {
  val raw="operation=policy;sdkErrorCode=-19999;errno=EAGAIN;TOKEN_FIXTURE"
  UltraModulePolicyRepository.failure=UltraModulePolicyException(FixtureReceipt(raw))
  val entry=PolicyEntry(UltraModulePolicyRepository.stored);entry.read();entry.drain()
  val error=OperationErrors.errors.single();assertEquals("Settings/modulePolicy/read",error.operation)
  assertTrue(error.detail.contains("-19999"));assertTrue(error.detail.contains("errno=EAGAIN"))
  assertFalse(error.detail.contains("TOKEN_FIXTURE"))
 }
 @Test fun policySaveErrorShowsNativeReceiptAndUsesRedaction()=runBlocking {
  val raw="operation=policy;sdkErrorCode=-19933;errno=13;TOKEN_FIXTURE"
  val step=UltraModulePolicyRepository.SaveStep(UltraModulePolicyException(FixtureReceipt(raw)))
  UltraModulePolicyRepository.script(step)
  val entry=PolicyEntry(UltraModulePolicyRepository.stored);entry.save(1)
  assertTrue(step.started.await(2,TimeUnit.SECONDS));step.release.countDown();entry.drain()
  val error=OperationErrors.errors.single();assertEquals("Settings/modulePolicy/save",error.operation)
  assertTrue(error.detail.contains("-19933"));assertTrue(error.detail.contains("errno=13"))
  assertFalse(error.detail.contains("TOKEN_FIXTURE"));assertEquals(0,entry._uiState.value.ultraModulePolicy.requested)
 }

 @Test fun twoSuccessfulWritesPublishOnlyTheLatestTarget()=doubleSave(null,null,3)
 @Test fun failedSecondWriteRollsBackToTheFirstCommittedTarget()=doubleSave(null,"SECOND_NATIVE_EACCES:-1010:errno=13",1)
 @Test fun successfulSecondWriteReplacesTheFirstNativeFailure()=doubleSave("FIRST_NATIVE_EACCES:-1010:errno=13",null,3)
 @Test fun twoFailedWritesRetainTheOriginalCommitAndLatestNativeError()=doubleSave(
  "FIRST_NATIVE_EACCES:-1010:errno=13","SECOND_NATIVE_EIO:-1010:errno=5",0)
 private fun doubleSave(firstError:String?,secondError:String?,expected:Int)=runBlocking {
  val first=UltraModulePolicyRepository.SaveStep(firstError?.let{IllegalStateException(it)})
  val second=UltraModulePolicyRepository.SaveStep(secondError?.let{IllegalStateException(it)})
  UltraModulePolicyRepository.script(first,second)
  val entry=PolicyEntry(UltraModulePolicyRepository.stored)
  entry.save(1);assertTrue(first.started.await(2,TimeUnit.SECONDS))
  entry.save(3);assertEquals(3,entry._uiState.value.ultraModulePolicy.requested)
  first.release.countDown();assertTrue(second.started.await(2,TimeUnit.SECONDS))
  try {
   assertEquals("the first completion replaced the latest visual target",3,entry._uiState.value.ultraModulePolicy.requested)
  } finally {second.release.countDown();entry.drain()}
  assertEquals(listOf(1,3),UltraModulePolicyRepository.saves.toList())
  val result=entry._uiState.value.ultraModulePolicy
  assertEquals(expected,result.requested)
  assertEquals(if(firstError==null || secondError==null) 0 else null,result.effective)
  assertNull(result.error)
  assertEquals(listOfNotNull(firstError,secondError),OperationErrors.errors.map { it.detail })
  assertEquals(expected,entry.ultraPolicyCommitted.requested)
  println("DOUBLE_SAVE first="+firstError+" second="+secondError+" requested="+result.requested+
   " effective="+result.effective+" error="+result.error+" calls="+UltraModulePolicyRepository.saves)
 }
 @Test fun nextBootPreferenceIsTheConfirmedRollbackAfterASecondFailure()=runBlocking {
  val first=UltraModulePolicyRepository.SaveStep(effective=null)
  val error="SECOND_NATIVE_EIO:-1010:errno=5"
  val second=UltraModulePolicyRepository.SaveStep(IllegalStateException(error))
  UltraModulePolicyRepository.script(first,second)
  val entry=PolicyEntry(UltraModulePolicyRepository.stored)
  entry.save(1);assertTrue(first.started.await(2,TimeUnit.SECONDS))
  entry.save(3);first.release.countDown()
  assertTrue(second.started.await(2,TimeUnit.SECONDS))
  try {
   assertEquals(3,entry._uiState.value.ultraModulePolicy.requested)
   assertEquals(1,entry.ultraPolicyCommitted.requested)
   assertNull(entry.ultraPolicyCommitted.effective)
  } finally {second.release.countDown();entry.drain()}
  assertEquals(listOf(1,3),UltraModulePolicyRepository.saves.toList())
  assertEquals(1,entry._uiState.value.ultraModulePolicy.requested)
  assertNull(entry._uiState.value.ultraModulePolicy.effective)
  assertNull(entry._uiState.value.ultraModulePolicy.error)
  assertEquals(error,OperationErrors.errors.single().detail)
 }
 @Test fun preSubmitPendingFailureIsNotRetriedByTheNextRead()=runBlocking {
  val error="set_module_policy_settings:MAPLESU_MODULE_POLICY_SETTINGS:-1010:MODULE_POLICY_ROOT:115"
  val step=UltraModulePolicyRepository.SaveStep(IllegalStateException(error))
  UltraModulePolicyRepository.script(step)
  val entry=PolicyEntry(UltraModulePolicyRepository.stored)
  entry.save(1);assertTrue(step.started.await(2,TimeUnit.SECONDS));step.release.countDown();entry.drain()
  assertNull(entry._uiState.value.ultraModulePolicy.error)
  assertEquals(error,OperationErrors.errors.single().detail)
  assertEquals(listOf(1),UltraModulePolicyRepository.saves.toList())
  entry.read();entry.drain()
  assertEquals("read-only observation replayed the failed write",listOf(1),UltraModulePolicyRepository.saves.toList())
  println("PRE_SUBMIT_PENDING raw="+error+" calls="+UltraModulePolicyRepository.saves)
 }
 @Test fun aSecondExplicitTargetAfterPreSubmitPendingIsSubmittedOnlyOnce()=doubleSave(
  "set_module_policy_settings:MAPLESU_MODULE_POLICY_SETTINGS:-1010:MODULE_POLICY_ROOT:115",null,3)
 @Test fun aPostSaveReceiptFailureIsObservedWithoutReplayingTheMutation()=runBlocking {
  val error="set_module_policy_settings:MAPLESU_MODULE_POLICY_SETTINGS:-1010:MODULE_POLICY_CLOSE:5"
  val step=UltraModulePolicyRepository.SaveStep(IllegalStateException(error),effective=0,persistBeforeFailure=true)
  UltraModulePolicyRepository.script(step)
  val entry=PolicyEntry(UltraModulePolicyRepository.stored)
  entry.save(1);assertTrue(step.started.await(2,TimeUnit.SECONDS));step.release.countDown();entry.drain()
  assertNull(entry._uiState.value.ultraModulePolicy.error)
  assertEquals(error,OperationErrors.errors.single().detail)
  assertEquals("only a successfully returned save updates the confirmed snapshot",0,entry.ultraPolicyCommitted.requested)
  assertEquals("fixture persisted before the response failure",1,UltraModulePolicyRepository.stored.requested)
  entry.read();entry.drain()
  assertEquals(1,entry._uiState.value.ultraModulePolicy.requested)
  assertEquals(1,entry.ultraPolicyCommitted.requested)
  assertEquals("read-only reconciliation replayed the mutation",listOf(1),UltraModulePolicyRepository.saves.toList())
  println("POST_SAVE_RECEIPT_FAILURE events="+UltraModulePolicyRepository.events+" calls="+UltraModulePolicyRepository.saves)
 }
 @Test fun queuedSecondWriteDoesNotEnterANewerActivation()=runBlocking {
  val first=UltraModulePolicyRepository.SaveStep()
  val second=UltraModulePolicyRepository.SaveStep().also{it.release.countDown()}
  UltraModulePolicyRepository.script(first,second)
  val entry=PolicyEntry(UltraModulePolicyRepository.stored)
  entry.save(1);assertTrue(first.started.await(2,TimeUnit.SECONDS));entry.save(3)
  ModeRuntime.activation=Any()
  first.release.countDown();entry.drain()
  assertEquals("a queued old-activation target mutated the new activation",listOf(1),UltraModulePolicyRepository.saves.toList())
  assertEquals(3,entry._uiState.value.ultraModulePolicy.requested)
  println("ACTIVATION_CHANGED calls="+UltraModulePolicyRepository.saves)
 }
 @Test fun pendingFirstWriteIsNotReplayedAndQueuedOldActivationWriteIsDiscarded()=runBlocking {
  val error="set_module_policy_settings:MAPLESU_MODULE_POLICY_SETTINGS:-1010:MODULE_POLICY_ROOT:115"
  val first=UltraModulePolicyRepository.SaveStep(IllegalStateException(error))
  val second=UltraModulePolicyRepository.SaveStep().also{it.release.countDown()}
  UltraModulePolicyRepository.script(first,second)
  val entry=PolicyEntry(UltraModulePolicyRepository.stored)
  entry.save(1);assertTrue(first.started.await(2,TimeUnit.SECONDS));entry.save(3)
  ModeRuntime.activation=Any();first.release.countDown();entry.drain()
  assertEquals("the failed first write was replayed or stale second target submitted",listOf(1),UltraModulePolicyRepository.saves.toList())
  assertEquals(0,entry.ultraPolicyCommitted.requested)
  println("PENDING_ACTIVATION_CHANGED events="+UltraModulePolicyRepository.events)
 }

}
""")
    deps = [cached_jar(*item) for item in [("org.jetbrains.kotlin", "kotlin-stdlib", "2.4.20"),
            ("org.jetbrains", "annotations", "13.0"), ("org.jetbrains.kotlinx", "kotlinx-coroutines-core-jvm", "1.11.0"),
            ("junit", "junit", "4.13.2"), ("org.hamcrest", "hamcrest-core", "1.3")]]
    compiler = cached_jar("org.jetbrains.kotlin", "kotlin-compiler-embeddable", "2.4.20")
    java = jdk_tool()
    jar = out / "race-tests.jar"
    cp = os.pathsep.join(map(str, deps))
    commands = [("compile", [java, "-Djava.io.tmpdir=" + str(temporary), "-Xms16m", "-Xmx256m", "-XX:+UseSerialGC", "-cp",
        os.pathsep.join(map(str, [compiler, *deps])), "org.jetbrains.kotlin.cli.jvm.K2JVMCompiler",
        "-no-stdlib", "-no-reflect", "-nowarn", "-jvm-target", "17", "-classpath", cp, "-d", jar,
        *sorted(generated.glob("*.kt"))]), ("test", [java, "-Djava.io.tmpdir=" + str(temporary), "-Xms16m", "-Xmx128m", "-XX:+UseSerialGC",
        "-cp", str(jar) + os.pathsep + cp, "org.junit.runner.JUnitCore",
        "com.maplesu.core.ui.screen.settings.SettingsRefreshRaceTest"])]
    steps = []
    output = ""
    for label, argv in commands:
        result = subprocess.run(list(map(str, argv)), cwd=ROOT, env=env, capture_output=True, text=True,
                                encoding="utf-8", errors="replace", timeout=55)
        output = result.stdout + result.stderr
        (out / (label + ".log")).write_text(output, encoding="utf-8")
        steps.append(dict(label=label, exitCode=result.returncode))
        print(label, result.returncode, output, flush=True)
        if result.returncode:
            break
    stable = before == [bind(path) for path in paths]
    ok = re.search(r"OK \((\d+) tests?\)", output)
    failed = re.search(r"Tests run: (\d+),\s+Failures: (\d+)", output)
    passed = len(steps) == 2 and all(step["exitCode"] == 0 for step in steps) and stable
    record = dict(schema="maplesu-settings-refresh-races/1", utc=datetime.datetime.now(datetime.timezone.utc).isoformat(),
        passed=passed, tests=int(ok[1]) if ok else int(failed[1]) if failed else None,
        failures=0 if ok else int(failed[2]) if failed else None, inputs=before, inputsUnchanged=stable, steps=steps,
        runner=bind(Path(__file__)), inheritedTests=12, newDoubleSaveTests=10,
        temporaryDirectory=str(temporary), maxCompileHeapMiB=256, maxTestHeapMiB=128,
        boundary="Unmodified production Settings rememberUltraEnvironmentPanel, observeDiagnostic, diagnostic formatter, policy read/save methods and original failure-to-announcement reporters. Compose effect-key scheduler, SDK dispatch before serialized storage/native, announcement recording, redaction and Android edges are controlled fixtures. Exercises observation feedback, original-error announcements and visual rollback, real coroutine operation-to-publication serialization, cancellation and ten double-save/pending/activation cases. Pending errors and post-save receipt failure are controlled repository boundaries, not proof of native commit-phase reporting. Does not claim concurrent native repository execution, APK rendering or device/native policy success.")
    (out / "RESULT.json").write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
