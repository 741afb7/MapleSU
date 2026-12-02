"""Compile actual Settings write bodies and replay ordering, rollback and cancellation."""
import argparse
import datetime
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
    temporary = out / "temp"
    temporary.mkdir()
    env = os.environ.copy()
    env.update(TEMP=str(temporary), TMP=str(temporary), TMPDIR=str(temporary))
    paths = [ROOT / "manager/src/main/java/com/maplesu/core/ui/viewmodel/SettingsViewModel.kt",
             ROOT / "manager/src/main/java/dev/maplesu/manager/modules/UltraModulePolicyState.kt"]
    if args.input_dir:
        paths = [args.input_dir.resolve() / path.name for path in paths]
    errors_path = ROOT / "manager/src/main/java/com/maplesu/core/ui/component/OperationErrorDialog.kt"
    paths.append(errors_path)
    before = [entry.bind(path) for path in paths]
    viewmodel, policy, errors = [path.read_text(encoding="utf-8-sig") for path in paths]
    methods = [entry.body(viewmodel, marker) for marker in [
        "    private fun applyToggle(", "    private fun refreshUltraModulePolicy()",
        "    private fun saveUltraModulePolicy(", "    private fun refreshJailbreakSelinuxHide()",
        "    fun setJailbreakSelinuxHide("]]
    class_fields = viewmodel.split("    init {", 1)[0]
    queue = entry.body(class_fields, "    private class ToggleQueue(")
    declarations = []
    for line in class_fields.splitlines():
        if re.match(r"    private (?:val|var) (?:localRevision|activeToggleWrites|toggleQueues|ultraPolicy\w*|jailbreakSelinuxHide\w*|importedTheme\w*)\b", line):
            declarations.append(line)
    # These helpers are deliberately extracted whole when added by the production change.
    for name in ["reportSettingFailure", "reportSettingError", "settingFailureDetail", "reportUltraPolicyBootFailure"]:
        marker = "    private fun " + name + "("
        remaining = viewmodel
        while marker in remaining:
            method = entry.body(remaining, marker)
            methods.append(method)
            remaining = remaining[remaining.index(method) + len(method):]
    includes_local = "    private fun <T> applyLocalSetting(" in viewmodel
    if includes_local:
        methods.extend(entry.body(viewmodel, marker) for marker in [
            "    private fun <T> applyLocalSetting(", "    private fun <T> editImportedThemeColors("])
    snippets = "\n".join(methods)
    save_has_notify = "notifyReboot:" in methods[2]

    def write(name, value):
        (sources / name).write_text(value, encoding="utf-8")

    write("Android.kt", "package android.content\nopen class Context { fun getString(id:Int)=\"resource-$id\" }\n")
    write("Toast.kt", '''package android.widget
object Toast {
 const val LENGTH_LONG=1
 class Message { fun show() {} }
 fun makeText(context:android.content.Context,text:Any,length:Int)=Message()
}
''')
    write("Log.kt", '''package android.util
object Log { fun w(tag:String,text:String,error:Throwable)=0 }
''')
    names = sorted(set(re.findall(r"R\.string\.(\w+)", snippets)))
    write("Resources.kt", "package com.maplesu.core\nobject R { object string {\n" +
          "\n".join(f"const val {name}={i}" for i, name in enumerate(names, 1)) + "\n} }\n")
    write("Mode.kt", '''package dev.maplesu.manager.workmode
enum class WorkMode { LITE,KSU }
object ModeRuntime { @Volatile var active:WorkMode?=WorkMode.KSU;@Volatile var activation=Any() }
''')
    write("PolicyState.kt", policy)
    write("OperationErrors.kt", '''package com.maplesu.core.ui.component
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import java.util.concurrent.atomic.AtomicLong
''' + "internal data class OperationError" + errors.split("internal data class OperationError", 1)[1].split("@Composable", 1)[0])
    write("Fixture.kt", '''package fixture
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import java.util.concurrent.CopyOnWriteArrayList
class Step<T>(val value:T?=null,val error:Exception?=null,val persist:Boolean=false) {
 val started=CountDownLatch(1);val release=CountDownLatch(1)
 fun run(update:(T)->Unit={}):T {
  started.countDown();check(release.await(4,TimeUnit.SECONDS)) { "FIXTURE_RELEASE_TIMEOUT" }
  if(persist && value!=null) update(value)
  error?.let{throw it};return checkNotNull(value).also(update)
 }
 fun ready()=apply { release.countDown() }
}
''')
    write("Runtime.kt", '''package dev.maplesu.manager.runtime.ultra
data class NativeReceipt(val raw:String)
object UltraSdkLogging { fun redact(value:String?)=(value ?: "").replace("TOKEN_FIXTURE","<redacted>") }
''')
    write("PolicyRepository.kt", '''package dev.maplesu.manager.modules
import fixture.Step
import java.util.concurrent.CopyOnWriteArrayList
class UltraModulePolicyException(val receipt:dev.maplesu.manager.runtime.ultra.NativeReceipt):IllegalStateException("POLICY_NATIVE_FAILURE")
object UltraModulePolicyRepository {
 @Volatile var stored=UltraModulePolicyState(loaded=true)
 val steps=CopyOnWriteArrayList<Step<UltraModulePolicyState>>()
 val calls=CopyOnWriteArrayList<Int>()
 var readError:Exception?=null
 var readStep:Step<UltraModulePolicyState>?=null
 fun peek()=stored
 fun reset() { stored=UltraModulePolicyState(loaded=true);steps.clear();calls.clear();readError=null;readStep=null }
 fun read(context:android.content.Context):UltraModulePolicyState {
  calls.add(-1);readError?.let{throw it};return readStep?.run() ?: stored
 }
 fun save(context:android.content.Context,requested:Int,unverified:Boolean):UltraModulePolicyState {
  val index=calls.count{it>=0};calls.add(requested);return steps[index].run { stored=it }
 }
}
''')
    write("Jailbreak.kt", '''package dev.maplesu.manager.jailbreak
import fixture.Step
import java.util.concurrent.CopyOnWriteArrayList
data class JailbreakSelinuxHideState(val visible:Boolean=false,val requested:Boolean=false,
 val effective:Boolean?=false,val error:String?=null)
object JailbreakSelinuxHide {
 @Volatile var stored=JailbreakSelinuxHideState(visible=true)
 val steps=CopyOnWriteArrayList<Step<JailbreakSelinuxHideState>>()
 val calls=CopyOnWriteArrayList<Boolean>()
 var reads=0;var readStep:Step<JailbreakSelinuxHideState>?=null
 fun reset() { stored=JailbreakSelinuxHideState(visible=true);steps.clear();calls.clear();reads=0;readStep=null }
 fun prepareNormal(context:android.content.Context) {}
 fun prepareHook(context:android.content.Context) {}
 fun read(context:android.content.Context):JailbreakSelinuxHideState { reads++;return readStep?.run() ?: stored }
 fun save(context:android.content.Context,enabled:Boolean):JailbreakSelinuxHideState {
  val index=calls.size;calls.add(enabled);return steps[index].run { stored=it }
 }
}
''')
    write("Appearance.kt", '''package com.maplesu.core.ui.util
object AppearancePreferences {
 var imported=true
 object Prefs { fun contains(key:String)=imported && key=="theme_document" }
 fun prefs(context:android.content.Context)=Prefs
}
''')
    write("ThemeRepository.kt", '''package com.maplesu.core.theme
import fixture.Step
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import java.util.concurrent.CopyOnWriteArrayList
class ThemeRepository(context:android.content.Context) {
 companion object {
  val steps=CopyOnWriteArrayList<Step<Unit>>()
  val calls=CopyOnWriteArrayList<Map<String,Any>>()
  var stored=mapOf<String,Any>()
  fun reset() { steps.clear();calls.clear();stored=emptyMap() }
 }
 suspend fun edit(changes:Map<String,Any>):Unit=withContext(Dispatchers.IO) {
  val index=calls.size;calls.add(changes);steps[index].run { stored=stored+changes }
 }
}
''')
    imports = '''package com.maplesu.core.ui.viewmodel
import android.widget.Toast
import com.maplesu.core.R
import com.maplesu.core.ui.component.OperationErrors
import com.maplesu.core.ui.screen.settings.*
import dev.maplesu.manager.modules.*
import dev.maplesu.manager.jailbreak.*
import kotlinx.coroutines.*
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import java.util.concurrent.atomic.AtomicInteger
import java.util.concurrent.atomic.AtomicLong
'''
    write("SettingsState.kt", '''package com.maplesu.core.ui.screen.settings
data class SettingsUiState(val toggle:Boolean=false,val localA:Int=0,val localB:Int=0,
 val ultraModulePolicy:dev.maplesu.manager.modules.UltraModulePolicyState=dev.maplesu.manager.modules.UltraModulePolicyState(loaded=true),
 val jailbreakSelinuxHide:dev.maplesu.manager.jailbreak.JailbreakSelinuxHideState=dev.maplesu.manager.jailbreak.JailbreakSelinuxHideState(visible=true))
object SettingsSnapshotCache { fun store(state:SettingsUiState) {} }
fun dev.maplesu.manager.jailbreak.JailbreakSelinuxHideState.statusRes():Int=0
''')
    write("Entry.kt", imports + '''
class Entry(val viewModelScope:CoroutineScope) {
 val ksuApp=android.content.Context()
 val _uiState=MutableStateFlow(SettingsUiState())
''' + queue + "\n" + "\n".join(declarations) + '''
 fun toggle(target:Boolean,persist:suspend ()->String?)=applyToggle("fixture",target,{it.toggle},
  {state,value->state.copy(toggle=value)},persist)
 fun policy(target:Int)=saveUltraModulePolicy(_uiState.value.ultraModulePolicy.copy(requested=target)''' +
          (",false" if save_has_notify else "") + ''')
 fun readPolicy()=refreshUltraModulePolicy()
 fun readHide()=refreshJailbreakSelinuxHide()
 suspend fun drain() { viewModelScope.coroutineContext.job.children.toList().joinAll() }
 val pendingToggles get()=activeToggleWrites.get()
 var refreshes=0
 fun refresh() { refreshes++ }
''' + ('''
 fun local(key:String,target:Int,persist:()->Unit) {
  if(key=="a") applyLocalSetting(key,target,{it.localA},{state,value->state.copy(localA=value)},persist)
  else applyLocalSetting(key,target,{it.localB},{state,value->state.copy(localB=value)},persist)
 }
 fun theme(key:String,target:Int):Boolean=if(key=="a")
  editImportedThemeColors(key,target,{it.localA},{state,value->state.copy(localA=value)},mapOf(key to target))
 else editImportedThemeColors(key,target,{it.localB},{state,value->state.copy(localB=value)},mapOf(key to target))
''' if includes_local else "") + snippets + "\n}\n")
    write("Tests.kt", '''package com.maplesu.core.ui.viewmodel
import com.maplesu.core.ui.component.OperationErrors
import dev.maplesu.manager.workmode.*
import dev.maplesu.manager.modules.*
import dev.maplesu.manager.jailbreak.*
import dev.maplesu.manager.runtime.ultra.NativeReceipt
import fixture.Step
import kotlinx.coroutines.*
import org.junit.Assert.*
import org.junit.Before
import org.junit.Test
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit
class OptimisticWritesTest {
 @Before fun reset() {
  ModeRuntime.active=WorkMode.KSU;ModeRuntime.activation=Any()
  UltraModulePolicyRepository.reset();JailbreakSelinuxHide.reset()
  while(OperationErrors.pending.value.isNotEmpty()) OperationErrors.dismiss(OperationErrors.pending.value.first())
 }
 private fun exercise(block:suspend (Entry)->Unit) {
  val dispatcher=Executors.newSingleThreadExecutor().asCoroutineDispatcher()
  val scope=CoroutineScope(SupervisorJob()+dispatcher)
  try { runBlocking(dispatcher) { block(Entry(scope)) } }
  finally { scope.cancel();dispatcher.close() }
 }
 private suspend fun started(step:Step<*>) {
  assertTrue(withContext(Dispatchers.IO) { step.started.await(3,TimeUnit.SECONDS) })
 }
 private fun raw()=OperationErrors.pending.value.joinToString("\\n") { it.detail }
 @Test fun targetIsVisibleBeforeNativeReturns()=exercise { e ->
  val step=Step("");e.toggle(true) {step.run();null};assertTrue(e._uiState.value.toggle)
  started(step);step.release.countDown();e.drain();assertTrue(e._uiState.value.toggle);assertEquals(0,e.pendingToggles)
 }
 @Test fun earlierFailureDoesNotReplaceTheLatestTarget()=exercise { e ->
  val first=Step("ERR_NATIVE:-19999:errno=11");val second=Step("")
  e.toggle(true) {first.run()};started(first);e.toggle(false) {second.run();null}
  first.release.countDown();started(second);assertFalse(e._uiState.value.toggle)
  second.release.countDown();e.drain();assertFalse(e._uiState.value.toggle);assertEquals(0,e.pendingToggles)
 }
 @Test fun latestFailureRollsBackToLastConfirmedAndPreservesRawError()=exercise { e ->
  val first=Step("");val second=Step("ERR_NATIVE:-19933:errno=13:TOKEN_FIXTURE")
  e.toggle(true) {first.run();null};started(first);e.toggle(false) {second.run()}
  first.release.countDown();started(second);assertFalse(e._uiState.value.toggle)
  second.release.countDown();e.drain();assertTrue(e._uiState.value.toggle)
  assertTrue(raw().contains("-19933"));assertTrue(raw().contains("errno=13"));assertFalse(raw().contains("TOKEN_FIXTURE"))
 }
 @Test fun queuedOldActivationToggleDoesNotDispatchAndOldResultDoesNotPublish()=exercise { e ->
  val first=Step("");var secondCalls=0
  e.toggle(true) {first.run();null};started(first);e.toggle(false) {secondCalls++;null}
  ModeRuntime.activation=Any();first.release.countDown();e.drain()
  assertEquals(0,secondCalls);assertFalse(e._uiState.value.toggle);assertEquals(0,e.pendingToggles)
 }
 @Test fun cancelledWriteReleasesPendingAndDoesNotTurnIntoAnError()=exercise { e ->
  val step=Step("");e.toggle(true) {step.run();null};started(step)
  e.viewModelScope.coroutineContext.job.cancelChildren();step.release.countDown();e.drain()
  assertEquals(0,e.pendingToggles);assertTrue(OperationErrors.pending.value.isEmpty())
 }
 @Test fun cancellingTheQueuedToggleAlsoReleasesItsReservation()=exercise { e ->
  val first=Step("");var queuedCalls=0
  e.toggle(true) {first.run();null};started(first);e.toggle(false) {queuedCalls++;null}
  assertEquals(2,e.pendingToggles);e.viewModelScope.coroutineContext.job.cancelChildren()
  first.release.countDown();e.drain();assertEquals(0,e.pendingToggles);assertEquals(0,queuedCalls)
 }
 @Test fun anAlreadyCancelledScopeDoesNotLeakAToggleReservation()=exercise { e ->
  e.viewModelScope.cancel();var calls=0;e.toggle(true) {calls++;null};e.drain()
  assertEquals(0,calls);assertEquals(0,e.pendingToggles);assertTrue(OperationErrors.pending.value.isEmpty())
 }
 @Test fun thrownNativeErrorReachesTheNotice()=exercise { e ->
  e.toggle(true) {throw IllegalStateException("NATIVE_THROW:-95")};e.drain()
  assertFalse(e._uiState.value.toggle);assertTrue(raw().contains("NATIVE_THROW:-95"))
 }
 @Test fun policyReadDoesNotReplacePendingVisualTarget()=exercise { e ->
  ModeRuntime.active=WorkMode.LITE
  val step=Step(UltraModulePolicyState(requested=1,loaded=true))
  UltraModulePolicyRepository.steps.add(step);e.policy(1);started(step);e.readPolicy()
  assertEquals(1,e._uiState.value.ultraModulePolicy.requested)
  step.release.countDown();e.drain();assertEquals(1,e._uiState.value.ultraModulePolicy.requested)
  assertEquals(listOf(1),UltraModulePolicyRepository.calls.filter{it>=0})
 }
 @Test fun oldPolicyReadIsRetiredBeforeTheQueuedWritePublishes()=exercise { e ->
  ModeRuntime.active=WorkMode.LITE
  val read=Step(UltraModulePolicyState(requested=0,loaded=true))
  val save=Step(UltraModulePolicyState(requested=1,loaded=true))
  UltraModulePolicyRepository.readStep=read;UltraModulePolicyRepository.steps.add(save)
  e.readPolicy();started(read);e.policy(1);read.release.countDown();started(save)
  assertEquals(1,e._uiState.value.ultraModulePolicy.requested)
  save.release.countDown();e.drain();assertEquals(1,e._uiState.value.ultraModulePolicy.requested)
 }
 @Test fun cancelledPolicyWriteReleasesReadSuppressionWithoutReplaying()=exercise { e ->
  ModeRuntime.active=WorkMode.LITE
  val save=Step(UltraModulePolicyState(requested=1,loaded=true))
  UltraModulePolicyRepository.steps.add(save);e.policy(1);started(save)
  e.viewModelScope.coroutineContext.job.cancelChildren();save.release.countDown();e.drain()
  e.readPolicy();e.drain();assertEquals(listOf(1,-1),UltraModulePolicyRepository.calls.toList())
  assertTrue(OperationErrors.pending.value.isEmpty())
 }
 @Test fun latestPolicyFailureRollsBackToThePreviousConfirmedRequest()=exercise { e ->
  ModeRuntime.active=WorkMode.LITE
  val first=Step(UltraModulePolicyState(requested=1,effective=null,loaded=true))
  val second=Step<UltraModulePolicyState>(error=IllegalStateException("MODULE_POLICY_EIO:-1010:errno=5"))
  UltraModulePolicyRepository.steps.addAll(listOf(first,second));e.policy(1);started(first);e.policy(3)
  first.release.countDown();started(second);assertEquals(3,e._uiState.value.ultraModulePolicy.requested)
  second.release.countDown();e.drain();assertEquals(1,e._uiState.value.ultraModulePolicy.requested)
  assertNull(e._uiState.value.ultraModulePolicy.effective);assertTrue(raw().contains("errno=5"))
  assertEquals(listOf(1,3),UltraModulePolicyRepository.calls.filter{it>=0})
 }
 @Test fun policyReceiptIncludesOriginalDetailAndUsesRedaction()=exercise { e ->
  ModeRuntime.active=WorkMode.LITE
  UltraModulePolicyRepository.steps.add(Step<UltraModulePolicyState>(error=UltraModulePolicyException(
   NativeReceipt("operation=set_module_policy_settings;sdkErrorCode=-19999;errno=11;TOKEN_FIXTURE"))).ready())
  e.policy(1);e.drain();assertTrue(raw().contains("-19999"));assertTrue(raw().contains("errno=11"))
  assertFalse(raw().contains("TOKEN_FIXTURE"));assertEquals(0,e._uiState.value.ultraModulePolicy.requested)
 }
 @Test fun queuedOldActivationPolicyDoesNotDispatch()=exercise { e ->
  ModeRuntime.active=WorkMode.LITE
  val first=Step(UltraModulePolicyState(requested=1,loaded=true))
  UltraModulePolicyRepository.steps.add(first);e.policy(1);started(first);e.policy(3)
  ModeRuntime.activation=Any();first.release.countDown();e.drain()
  assertEquals(listOf(1),UltraModulePolicyRepository.calls.filter{it>=0})
  assertEquals(3,e._uiState.value.ultraModulePolicy.requested)
 }
 @Test fun successfulPolicyReadReportsBootFallbackOnceAfterAcknowledgement()=exercise { e ->
  ModeRuntime.active=WorkMode.LITE
  UltraModulePolicyRepository.stored=UltraModulePolicyState(requested=3,effective=1,capabilities=1,loaded=true,hideFailed=true)
  e.readPolicy();e.drain()
  val failure=OperationErrors.pending.value.single()
  assertEquals("Settings/modulePolicy/boot",failure.operation);assertTrue(failure.detail.startsWith("resource-"))
  OperationErrors.dismiss(failure);e.readPolicy();e.drain();assertTrue(OperationErrors.pending.value.isEmpty())
  assertEquals(3,e._uiState.value.ultraModulePolicy.requested);assertTrue(e._uiState.value.ultraModulePolicy.hideFailed)
 }
 @Test fun healthyReadAllowsANewObservedPolicyBootFailure()=exercise { e ->
  ModeRuntime.active=WorkMode.LITE
  val failed=UltraModulePolicyState(requested=3,effective=1,capabilities=1,loaded=true,hideFailed=true)
  UltraModulePolicyRepository.stored=failed;e.readPolicy();e.drain()
  OperationErrors.dismiss(OperationErrors.pending.value.single())
  UltraModulePolicyRepository.stored=failed.copy(hideFailed=false);e.readPolicy();e.drain()
  assertTrue(OperationErrors.pending.value.isEmpty())
  UltraModulePolicyRepository.stored=failed;e.readPolicy();e.drain()
  assertEquals("Settings/modulePolicy/boot",OperationErrors.pending.value.single().operation)
 }
 @Test fun newActivationReportsItsOwnObservedBootFailure()=exercise { e ->
  ModeRuntime.active=WorkMode.LITE
  UltraModulePolicyRepository.stored=UltraModulePolicyState(requested=3,effective=1,capabilities=1,loaded=true,hideFailed=true)
  e.readPolicy();e.drain();OperationErrors.dismiss(OperationErrors.pending.value.single())
  ModeRuntime.activation=Any();e.readPolicy();e.drain()
  assertEquals("Settings/modulePolicy/boot",OperationErrors.pending.value.single().operation)
 }
 @Test fun oldActivationPolicyFallbackDoesNotPublishOrReport()=exercise { e ->
  ModeRuntime.active=WorkMode.LITE
  val read=Step(UltraModulePolicyState(requested=3,effective=1,capabilities=1,loaded=true,hideFailed=true))
  UltraModulePolicyRepository.readStep=read;e.readPolicy();started(read)
  ModeRuntime.activation=Any();read.release.countDown();e.drain()
  assertTrue(OperationErrors.pending.value.isEmpty());assertFalse(e._uiState.value.ultraModulePolicy.hideFailed)
 }
 @Test fun successfulPolicySavePreservesRequestAndReportsActualBootFallback()=exercise { e ->
  ModeRuntime.active=WorkMode.LITE
  val saved=UltraModulePolicyState(requested=3,effective=1,capabilities=1,loaded=true,hideFailed=true)
  UltraModulePolicyRepository.steps.add(Step(saved).ready());e.policy(3);e.drain()
  assertEquals(3,e._uiState.value.ultraModulePolicy.requested)
  assertEquals(3,UltraModulePolicyRepository.stored.requested)
  assertEquals("Settings/modulePolicy/boot",OperationErrors.pending.value.single().operation)
 }
 @Test fun successfulPolicyReadPreservesActualErrorInTheNotice()=exercise { e ->
  ModeRuntime.active=WorkMode.LITE
  UltraModulePolicyRepository.stored=UltraModulePolicyState(loaded=true,error="MODULE_POLICY_OPEN:-19997:errno=116:TOKEN_FIXTURE")
  e.readPolicy();e.drain()
  assertEquals("Settings/modulePolicy/read",OperationErrors.pending.value.single().operation)
  assertTrue(raw().contains("-19997"));assertTrue(raw().contains("errno=116"));assertFalse(raw().contains("TOKEN_FIXTURE"))
 }
 @Test fun hideTargetIsImmediateAndKnownFailureRollsBack()=exercise { e ->
  val step=Step<JailbreakSelinuxHideState>(error=IllegalStateException("JAILBREAK_EIO:5"))
  JailbreakSelinuxHide.steps.add(step);e.setJailbreakSelinuxHide(true)
  assertTrue(e._uiState.value.jailbreakSelinuxHide.requested);started(step)
  step.release.countDown();e.drain();assertFalse(e._uiState.value.jailbreakSelinuxHide.requested)
  assertTrue(raw().contains("JAILBREAK_EIO:5"));assertEquals(listOf(true),JailbreakSelinuxHide.calls.toList())
 }
 @Test fun hideActualSavedRequestIsRetainedWhenApplyReportsFailure()=exercise { e ->
  val actual=JailbreakSelinuxHideState(visible=true,requested=true,effective=false,error="HOOK_APPLY:-95")
  JailbreakSelinuxHide.steps.add(Step(actual).ready());e.setJailbreakSelinuxHide(true);e.drain()
  assertEquals(actual,e._uiState.value.jailbreakSelinuxHide);assertTrue(raw().contains("HOOK_APPLY:-95"))
  assertEquals(listOf(true),JailbreakSelinuxHide.calls.toList())
 }
 @Test fun hideRefreshDoesNotReplacePendingTarget()=exercise { e ->
  val step=Step(JailbreakSelinuxHideState(visible=true,requested=true,effective=true))
  JailbreakSelinuxHide.steps.add(step);e.setJailbreakSelinuxHide(true);started(step);e.readHide()
  assertTrue(e._uiState.value.jailbreakSelinuxHide.requested)
  step.release.countDown();e.drain();assertTrue(e._uiState.value.jailbreakSelinuxHide.requested)
 }
 @Test fun hideLatestFailureRollsBackToThePreviousActualSave()=exercise { e ->
  val first=Step(JailbreakSelinuxHideState(visible=true,requested=true,effective=true))
  val second=Step<JailbreakSelinuxHideState>(error=IllegalStateException("HIDE_SECOND_EACCES:13"))
  JailbreakSelinuxHide.steps.addAll(listOf(first,second));e.setJailbreakSelinuxHide(true);started(first)
  e.setJailbreakSelinuxHide(false);first.release.countDown();started(second)
  assertFalse(e._uiState.value.jailbreakSelinuxHide.requested);second.release.countDown();e.drain()
  assertTrue(e._uiState.value.jailbreakSelinuxHide.requested);assertTrue(raw().contains("HIDE_SECOND_EACCES:13"))
  assertEquals(listOf(true,false),JailbreakSelinuxHide.calls.toList())
 }
 @Test fun cancelledHideWriteReleasesReadSuppressionAndIsNotRetried()=exercise { e ->
  val save=Step(JailbreakSelinuxHideState(visible=true,requested=true,effective=true))
  JailbreakSelinuxHide.steps.add(save);e.setJailbreakSelinuxHide(true);started(save)
  e.viewModelScope.coroutineContext.job.cancelChildren();save.release.countDown();e.drain()
  e.readHide();e.drain();assertEquals(1,JailbreakSelinuxHide.reads)
  assertEquals(listOf(true),JailbreakSelinuxHide.calls.toList());assertTrue(OperationErrors.pending.value.isEmpty())
 }
 @Test fun queuedOldActivationHideDoesNotDispatch()=exercise { e ->
  val first=Step(JailbreakSelinuxHideState(visible=true,requested=true,effective=true))
  JailbreakSelinuxHide.steps.add(first);e.setJailbreakSelinuxHide(true);started(first);e.setJailbreakSelinuxHide(false)
  ModeRuntime.activation=Any();first.release.countDown();e.drain()
  assertEquals(listOf(true),JailbreakSelinuxHide.calls.toList())
 }
}
''')
    if includes_local:
        write("LocalTests.kt", '''package com.maplesu.core.ui.viewmodel
import com.maplesu.core.ui.component.OperationErrors
import com.maplesu.core.ui.util.AppearancePreferences
import com.maplesu.core.theme.ThemeRepository
import fixture.Step
import kotlinx.coroutines.*
import org.junit.Assert.*
import org.junit.Before
import org.junit.Test
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit
class LocalSettingsWritesTest {
 @Before fun reset() {
  AppearancePreferences.imported=true;ThemeRepository.reset()
  while(OperationErrors.pending.value.isNotEmpty()) OperationErrors.dismiss(OperationErrors.pending.value.first())
 }
 private fun exercise(block:suspend (Entry)->Unit) {
  val dispatcher=Executors.newSingleThreadExecutor().asCoroutineDispatcher()
  val scope=CoroutineScope(SupervisorJob()+dispatcher)
  try { runBlocking(dispatcher) { block(Entry(scope)) } }
  finally { scope.cancel();ThemeRepository.steps.forEach{it.release.countDown()};dispatcher.close() }
 }
 private suspend fun started(step:Step<*>) {
  assertTrue(withContext(Dispatchers.IO) { step.started.await(3,TimeUnit.SECONDS) })
 }
 private fun raw()=OperationErrors.pending.value.joinToString("\\n") { it.detail }
 @Test fun localTargetIsDisplayedBeforePersistenceRuns()=exercise { e ->
  var calls=0;e.local("a",7) {calls++;assertEquals(7,e._uiState.value.localA)}
  assertEquals(1,calls);assertEquals(7,e._uiState.value.localA);assertTrue(OperationErrors.pending.value.isEmpty())
 }
 @Test fun localFailureRevertsOnlyItsOwnFieldAndPreservesOriginalDetail()=exercise { e ->
  e.local("a",7) {e.local("b",9) {};throw IllegalStateException("PREFS_IO:5:TOKEN_FIXTURE")}
  assertEquals(0,e._uiState.value.localA);assertEquals(9,e._uiState.value.localB)
  assertTrue(raw().contains("PREFS_IO:5"));assertFalse(raw().contains("TOKEN_FIXTURE"))
 }
 @Test fun absentImportedThemeLeavesTheLocalSetterResponsible()=exercise { e ->
  AppearancePreferences.imported=false;assertFalse(e.theme("a",7));e.drain()
  assertEquals(0,e._uiState.value.localA);assertTrue(ThemeRepository.calls.isEmpty());assertEquals(0,e.pendingToggles)
 }
 @Test fun themeTargetIsImmediateAndConfirmedByTheSingleOriginalWrite()=exercise { e ->
  val save=Step(Unit);ThemeRepository.steps.add(save);assertTrue(e.theme("a",7))
  assertEquals(7,e._uiState.value.localA);assertEquals(1,e.pendingToggles);started(save)
  save.release.countDown();e.drain();assertEquals(7,e._uiState.value.localA)
  assertEquals(listOf(mapOf("a" to 7)),ThemeRepository.calls.toList());assertEquals(7,ThemeRepository.stored["a"])
  assertEquals(0,e.pendingToggles);assertEquals(1,e.refreshes);assertTrue(OperationErrors.pending.value.isEmpty())
 }
 @Test fun themeLatestFailureReturnsToTheLastConfirmedValue()=exercise { e ->
  val first=Step(Unit);val second=Step<Unit>(error=IllegalStateException("THEME_SECOND_EIO:5"))
  ThemeRepository.steps.addAll(listOf(first,second));e.theme("a",7);started(first);e.theme("a",9)
  assertEquals(9,e._uiState.value.localA);first.release.countDown();started(second)
  assertEquals(9,e._uiState.value.localA);assertEquals(0,e.refreshes)
  second.release.countDown();e.drain();assertEquals(7,e._uiState.value.localA)
  assertEquals(7,ThemeRepository.stored["a"]);assertTrue(raw().contains("THEME_SECOND_EIO:5"))
  assertEquals(0,e.pendingToggles);assertEquals(1,e.refreshes);assertEquals(2,ThemeRepository.calls.size)
 }
 @Test fun themeEarlierFailureDoesNotReplaceANewerSameFieldTarget()=exercise { e ->
  val first=Step<Unit>(error=IllegalStateException("THEME_FIRST_EIO:5"));val second=Step(Unit)
  ThemeRepository.steps.addAll(listOf(first,second));e.theme("a",7);started(first);e.theme("a",9)
  first.release.countDown();started(second);assertEquals(9,e._uiState.value.localA)
  second.release.countDown();e.drain();assertEquals(9,e._uiState.value.localA)
  assertEquals(9,ThemeRepository.stored["a"]);assertEquals(2,ThemeRepository.calls.size)
 }
 @Test fun themeFailureDoesNotReplaceAnotherFieldsPendingTarget()=exercise { e ->
  val first=Step<Unit>(error=IllegalStateException("THEME_A_EIO:5"));val second=Step(Unit)
  ThemeRepository.steps.addAll(listOf(first,second));e.theme("a",7);started(first);e.theme("b",9)
  first.release.countDown();started(second);assertEquals(0,e._uiState.value.localA)
  assertEquals(9,e._uiState.value.localB);second.release.countDown();e.drain()
  assertEquals(0,e._uiState.value.localA);assertEquals(9,e._uiState.value.localB);assertEquals(0,e.pendingToggles)
 }
 @Test fun themeFailureDoesNotUndoASeparateLocalSetting()=exercise { e ->
  val save=Step<Unit>(error=IllegalStateException("THEME_A_EIO:5"));ThemeRepository.steps.add(save)
  e.theme("a",7);started(save);e.local("b",9) {};save.release.countDown();e.drain()
  assertEquals(0,e._uiState.value.localA);assertEquals(9,e._uiState.value.localB)
 }
 @Test fun cancellingThemeWritesReleasesQueuedReservationsWithoutReplay()=exercise { e ->
  val first=Step(Unit);val second=Step(Unit).ready();ThemeRepository.steps.addAll(listOf(first,second))
  e.theme("a",7);started(first);e.theme("b",9);assertEquals(2,e.pendingToggles)
  e.viewModelScope.coroutineContext.job.cancelChildren();first.release.countDown();e.drain()
  assertEquals(0,e.pendingToggles);assertEquals(1,ThemeRepository.calls.size)
  assertEquals(1,e.refreshes);assertTrue(OperationErrors.pending.value.isEmpty())
 }
 @Test fun anAlreadyCancelledThemeScopeDoesNotLeakAReservation()=exercise { e ->
  e.viewModelScope.cancel();e.theme("a",7);e.drain()
  assertEquals(0,e.pendingToggles);assertTrue(ThemeRepository.calls.isEmpty());assertTrue(OperationErrors.pending.value.isEmpty())
 }
}
''')
    deps = [entry.cached_jar(*item) for item in [
        ("org.jetbrains.kotlin", "kotlin-stdlib", "2.4.20"), ("org.jetbrains", "annotations", "13.0"),
        ("org.jetbrains.kotlinx", "kotlinx-coroutines-core-jvm", "1.11.0"),
        ("junit", "junit", "4.13.2"), ("org.hamcrest", "hamcrest-core", "1.3")]]
    compiler = entry.cached_jar("org.jetbrains.kotlin", "kotlin-compiler-embeddable", "2.4.20")
    java = entry.jdk_tool()
    jar = out / "settings-optimistic-tests.jar"
    cp = os.pathsep.join(map(str, deps))
    commands = [("compile", [java, "-Djava.io.tmpdir=" + str(temporary), "-Xms16m", "-Xmx256m", "-XX:+UseSerialGC",
        "-cp", os.pathsep.join(map(str, [compiler, *deps])), "org.jetbrains.kotlin.cli.jvm.K2JVMCompiler",
        "-no-stdlib", "-no-reflect", "-nowarn", "-jvm-target", "17", "-classpath", cp,
        "-d", jar, *sorted(sources.glob("*.kt"))]),
        ("test", [java, "-Djava.io.tmpdir=" + str(temporary), "-Xms16m", "-Xmx128m", "-XX:+UseSerialGC",
        "-cp", str(jar) + os.pathsep + cp, "org.junit.runner.JUnitCore", "com.maplesu.core.ui.viewmodel.OptimisticWritesTest",
        *(["com.maplesu.core.ui.viewmodel.LocalSettingsWritesTest"] if includes_local else [])])]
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
    stable = before == [entry.bind(path) for path in paths]
    ok = re.search(r"OK \((\d+) tests?\)", output)
    failed = re.search(r"Tests run: (\d+),\s+Failures: (\d+)", output)
    passed = len(steps) == 2 and all(step["exitCode"] == 0 for step in steps) and stable
    record = dict(schema="maplesu-settings-optimistic-writes/1",
        utc=datetime.datetime.now(datetime.timezone.utc).isoformat(), passed=passed,
        tests=int(ok[1]) if ok else int(failed[1]) if failed else None,
        failures=0 if ok else int(failed[2]) if failed else None,
        inputs=before, inputsUnchanged=stable, includesLocalAndImportedThemeHelpers=includes_local,
        runner=entry.bind(Path(__file__)), steps=steps,
        generated=[entry.bind(path) for path in sorted(sources.glob("*.kt"))],
        boundary="Complete unmodified production applyToggle, policy read/save and jailbreak hiding read/save bodies, optional generic local/imported-theme write helpers, production queue fields, complete UltraModulePolicyState and OperationErrors queue. Real coroutine ordering/cancellation/StateFlow; Android resources, policy/native/hiding/theme persistence, refresh edge and redaction are controlled fixtures. No Gradle, APK, SDK/native build or USB operation; not device or rendering acceptance.")
    (out / "RESULT.json").write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
