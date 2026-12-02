"""Replay the migrated production home panel with virtual time; Android/Compose/SDK are fixtures."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
import re
from pathlib import Path
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
from native_toolchain import jdk_tool

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'tools/specgen'))
from specgen.product import cached_jar


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    source = ROOT / 'manager/src/main/java/com/maplesu/core/ui/screen/settings/UltraEnvironmentPanel.kt'
    source_hash = hashlib.sha256(source.read_bytes()).hexdigest()
    policy_source = ROOT / 'manager/src/main/java/dev/maplesu/manager/runtime/ultra/UltraEnvironmentUpgradePolicy.kt'
    policy_hash = hashlib.sha256(policy_source.read_bytes()).hexdigest()
    reader_source = ROOT / "manager/src/main/java/dev/maplesu/manager/runtime/BoundedPageRead.kt"
    reader_hash = hashlib.sha256(reader_source.read_bytes()).hexdigest()
    fixtures = {
        'Android.kt': '''package android.content
open class Context {
 val applicationContext get() = this
 fun getString(id:Int, vararg args:Any) = id.toString()
}
''',
        'OperationErrors.kt': '''package com.maplesu.core.ui.component
object OperationErrors {
 data class Event(val operation:String,val detail:String)
 val events=java.util.concurrent.CopyOnWriteArrayList<Event>()
 fun report(operation:String,detail:String) { events += Event(operation,detail) }
}
''',
        'Log.kt': '''package android.util
object Log { fun w(tag:String, message:String) = 0 }
''',
        'Annotation.kt': '''package androidx.annotation
annotation class StringRes
''',
        'Compose.kt': '''package androidx.compose.runtime
import kotlin.reflect.KProperty
import kotlinx.coroutines.CoroutineScope
annotation class Composable
annotation class Stable
class MutableState<T>(@Volatile var value:T)
fun <T> mutableStateOf(value:T) = MutableState(value)
operator fun <T> MutableState<T>.getValue(owner:Any?, property:KProperty<*>) = value
operator fun <T> MutableState<T>.setValue(owner:Any?, property:KProperty<*>, value:T) { this.value = value }
fun <T> remember(factory:()->T) = factory()
object ComposeFixture { lateinit var scope:CoroutineScope }
fun rememberCoroutineScope() = ComposeFixture.scope
fun SideEffect(block:()->Unit) = block()
fun LaunchedEffect(vararg keys:Any?, block:suspend CoroutineScope.()->Unit) {}
''',
        'ComposeUi.kt': '''package androidx.compose.ui.platform
object LocalContext { val current = android.content.Context() }
''',
        'Strings.kt': '''package androidx.compose.ui.res
fun stringResource(id:Int, vararg args:Any) = id.toString()
''',
        'Lifecycle.kt': '''package androidx.lifecycle.compose
import androidx.compose.runtime.MutableState
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.runBlocking
object LifecycleFixture { var pause:()->Unit = {}; var keys:List<Any?> = emptyList() }
class ResumeScope { fun onPauseOrDispose(block:()->Unit) { LifecycleFixture.pause = block } }
fun LifecycleResumeEffect(key1:Any?, key2:Any?, key3:Any?, block:ResumeScope.()->Unit) {
 LifecycleFixture.keys = listOf(key1,key2,key3)
 ResumeScope().block()
}
fun <T> kotlinx.coroutines.flow.StateFlow<T>.collectAsStateWithLifecycle() = MutableState(value)
fun <T> Flow<T>.collectAsStateWithLifecycle(initialValue:T) = MutableState(runBlocking { first() })
''',
        'Mode.kt': '''package dev.maplesu.manager.workmode
enum class WorkMode { LITE, KSU }
typealias ModeActivation = Any
object ModeRuntime { var active:WorkMode? = WorkMode.LITE; var activation:Any = Any(); val detectionRevision = kotlinx.coroutines.flow.MutableStateFlow(1L) }
''',
        'Upgrade.kt': '''package dev.maplesu.manager.runtime.ultra
import android.content.Context
import kotlinx.coroutines.flow.MutableStateFlow
import java.util.concurrent.ConcurrentLinkedQueue
import java.util.concurrent.atomic.AtomicInteger
import kotlin.coroutines.CoroutineContext
const val ULTRA_ENVIRONMENT_ACTION_TIMEOUT_MILLIS=10_000L
suspend fun <T> runUltraEnvironmentAction(context:CoroutineContext=kotlin.coroutines.EmptyCoroutineContext,block:suspend ()->T)=block()
enum class Source { Readback, Persisted, Unknown }
data class InstalledIdentity(val helperSha256:String?=null,val buildId:String?=null,val source:Source=Source.Unknown)
object UltraInstalledIdentityProbe {
 val readbackRevision=MutableStateFlow(0L)
 fun completedReadback(context:Context):InstalledIdentity? = null
 fun normalizeSha(value:String?):String? = value?.lowercase()?.takeIf { it.matches(Regex("[0-9a-f]{64}")) }
}
object UltraSdkLogging { fun redact(value:String) = value }
object UltraEnvironmentProbe {
 enum class State { Running, NotInstalled, Unknown, Fault, NoKey }
 data class Snapshot(val state:State=State.Unknown,val managerOwnerIdentity:String?=null)
 val observations=MutableStateFlow(Snapshot())
 val rootAvailability = MutableStateFlow(false)
 fun currentSnapshot()=observations.value
}
class UltraLegacyCredential { companion object { fun read(context:Context)=UltraLegacyCredential() } }
data class NativeReceipt(val succeeded:Boolean=true,val version:String?=null) { fun string(key:String)=version }
class UltraRuntimeClient {
 private var legacy=false
 fun withLegacyCredential(credential:UltraLegacyCredential)=apply { legacy=true }
 fun installedEnvironmentVersion():NativeReceipt {
  VersionFixture.calls.incrementAndGet(); if(legacy) VersionFixture.legacyCalls.incrementAndGet()
  val next=VersionFixture.answers.poll()
  if(next is Throwable) throw next
  return NativeReceipt(next is String,next as? String)
 }
}
object VersionFixture {
 val calls=AtomicInteger();val legacyCalls=AtomicInteger();val answers=ConcurrentLinkedQueue<Any>()
}
object UltraEnvironmentUpgrade {
 enum class Result { SUBMITTED, FAILED, REFUSED }
 data class OperationState(val inProgress:Boolean=false,val completedRevision:Long=0)
 val operationFlow=MutableStateFlow(OperationState())
 val inProgress get()=operationFlow.value.inProgress
 val lastFailureReason:String?=null
 val calls = AtomicInteger()
 val answers = ConcurrentLinkedQueue<Any>()
 var scope:String?="fixture-scope"
 @Volatile var blockFacts:java.util.concurrent.CountDownLatch?=null
 fun observationScope(context:Context):String? = scope
 fun readFacts(context:Context, onInstalledVersion:(String?)->Unit = {}):UltraEnvFacts {
  calls.incrementAndGet()
  blockFacts?.await(2,java.util.concurrent.TimeUnit.SECONDS)
  val next = answers.poll() ?: UltraEnvFacts(readUnknown=true)
  if (next is Throwable) throw next
  val facts=(next as UltraEnvFacts).let { it.copy(observationScope=scope) }
  onInstalledVersion(facts.installedVersion)
  return facts
 }
 fun installBundled(context:Context) = Result.SUBMITTED
 fun upgrade(context:Context) = Result.SUBMITTED
 fun upgradeAllowed(upgrade:UltraEnvUpgrade) = false
 fun persistedFailure(context:Context):String? = null
}
''',
        'PanelTest.kt': '''package com.maplesu.core.ui.screen.settings
import androidx.compose.runtime.ComposeFixture
import androidx.lifecycle.compose.LifecycleFixture
import com.maplesu.core.ui.component.OperationErrors
import dev.maplesu.manager.runtime.ultra.*
import dev.maplesu.manager.workmode.*
import kotlinx.coroutines.*
import kotlinx.coroutines.test.*
import org.junit.Assert.*
import org.junit.Before
import org.junit.Test
import java.io.File

@OptIn(ExperimentalCoroutinesApi::class)
class UltraVersionRefreshTest {
 @Before fun reset() {
  UltraEnvironmentUpgrade.calls.set(0);UltraEnvironmentUpgrade.answers.clear();UltraEnvironmentUpgrade.scope="fixture-scope";UltraEnvironmentUpgrade.blockFacts=null
  UltraEnvironmentUpgrade.operationFlow.value=UltraEnvironmentUpgrade.OperationState()
  VersionFixture.calls.set(0);VersionFixture.legacyCalls.set(0);VersionFixture.answers.clear();OperationErrors.events.clear()
  UltraEnvironmentProbe.observations.value=UltraEnvironmentProbe.Snapshot();UltraEnvironmentProbe.rootAvailability.value=false
  ModeRuntime.active=WorkMode.LITE;ModeRuntime.activation=Any()
  for(name in listOf("last","lastVersion")) {
   UltraEnvironmentUpdatePanel::class.java.getDeclaredField(name).apply { isAccessible=true }.set(null,null)
  }
  val reader=UltraEnvironmentUpdatePanel::class.java.getDeclaredField("observationRead").apply { isAccessible=true }.get(null)
  reader.javaClass.getDeclaredMethod("invalidate").apply { isAccessible=true }.invoke(reader)
 }
 private fun facts(version:String?=null,bundled:String?="5.2.1",unknown:Boolean=false,missing:Boolean=false)=
  UltraEnvFacts(running=true,installedVersion=version,bundledVersion=bundled,readUnknown=unknown,installationMissing=missing)
 private fun TestScope.panel(visible:Boolean=true,foreground:Boolean=true):UltraEnvironmentUpdatePanel {
  ComposeFixture.scope=backgroundScope
  return rememberUltraEnvironmentPanel(visible,true,foreground)
 }
 private suspend fun TestScope.awaitState(message:String,predicate:()->Boolean) {
  repeat(500) { runCurrent();if(predicate()) return;Thread.sleep(2) }
  fail(message)
 }
 private suspend fun TestScope.settle(expected:Int) {
  awaitState("Expected $expected reads, got ${UltraEnvironmentUpgrade.calls.get()}") { UltraEnvironmentUpgrade.calls.get()>=expected }
  repeat(8) { Thread.sleep(2);runCurrent() }
 }
 @Test fun aReturnedSdkVersionDoesNotRequireUpgradeScopeOwnerOrHelperIdentity()=runTest {
  UltraEnvironmentUpgrade.scope=null;UltraEnvironmentUpgrade.answers.add(facts("5.2.1",unknown=true))
  val panel=panel();awaitState("actual version") { panel.version=="5.2.1" }
  assertEquals("5.2.1",panel.version);assertTrue(panel.upgrade is UltraEnvUpgrade.None)
  assertEquals("extra version probes are not part of this fact read",0,VersionFixture.calls.get())
 }
 @Test fun aFailedFactReadPreservesTheLastVersionAndReportsTheOriginalReceipt()=runTest {
  UltraEnvironmentUpgrade.answers.add(facts("5.2.1"));val panel=panel();awaitState("initial version") { panel.version=="5.2.1" }
  UltraEnvironmentUpgrade.answers.add(IllegalStateException("VERSION_NATIVE:-19999:errno=11"));panel.refresh()
  awaitState("error dialog event") { OperationErrors.events.isNotEmpty() }
  assertEquals("5.2.1",panel.version);assertTrue(panel.readUnknown)
  val event=OperationErrors.events.single();assertEquals("首页 · SDK版本",event.operation);assertTrue(event.detail.contains("VERSION_NATIVE:-19999:errno=11"))
 }
 @Test fun aSlowFactReadKeepsThePreviousVersionUntilItsResultArrives()=runTest {
  UltraEnvironmentUpgrade.answers.add(facts("5.2.1"));val panel=panel();awaitState("initial version") { panel.version=="5.2.1" }
  val release=java.util.concurrent.CountDownLatch(1);UltraEnvironmentUpgrade.blockFacts=release;UltraEnvironmentUpgrade.answers.add(facts("5.2.2"))
  try {
   panel.refresh();settle(2);assertEquals(1L,release.count);assertEquals("5.2.1",panel.version)
  } finally { release.countDown() }
  awaitState("fresh version after read") { panel.version=="5.2.2" }
 }
 @Test fun theInstalledVersionIsNotTheBundledBridgeVersion()=runTest {
  UltraEnvironmentUpgrade.answers.add(facts("4.6.2",bundled="5.2.1"));val panel=panel()
  awaitState("installed version") { panel.version=="4.6.2" }
  assertEquals("4.6.2",panel.version);assertEquals("5.2.1",panel.bundledVersion)
 }
 @Test fun firstUnknownVersionRecoversOnAnExplicitRefreshDuringTheSameHomeVisit()=runTest {
  UltraEnvironmentUpgrade.answers.add(facts(unknown=true));val panel=panel();settle(1);assertNull(panel.version)
  UltraEnvironmentUpgrade.answers.add(facts("5.2.1"));panel.refresh();awaitState("recovered version") { panel.version=="5.2.1" }
  advanceTimeBy(60000);runCurrent();assertEquals(2,UltraEnvironmentUpgrade.calls.get());assertTrue(OperationErrors.events.isEmpty())
 }
 @Test fun repeatedUnknownVersionsDoNotCreatePollingAndRemainExplicitlyRefreshable()=runTest {
  val panel=panel();settle(1);advanceTimeBy(600000);runCurrent();assertEquals(1,UltraEnvironmentUpgrade.calls.get())
  repeat(4) { panel.refresh();settle(it+2) }
  assertNull(panel.version);assertFalse(panel.installationMissing);assertEquals(5,UltraEnvironmentUpgrade.calls.get())
 }
 @Test fun leavingTheHomePageRetiresAReadAndResumeStartsAFreshOne()=runTest {
  UltraEnvironmentUpgrade.answers.add(facts("5.2.1"));val panel=panel();awaitState("initial version") { panel.version=="5.2.1" }
  val release=java.util.concurrent.CountDownLatch(1);UltraEnvironmentUpgrade.blockFacts=release;UltraEnvironmentUpgrade.answers.add(facts("stale"))
  try { panel.refresh();settle(2);LifecycleFixture.pause() } finally { release.countDown() }
  settle(2);assertEquals("5.2.1",panel.version)
  UltraEnvironmentUpgrade.blockFacts=null;UltraEnvironmentUpgrade.answers.add(facts("5.2.2"));panel.resume()
  awaitState("resume read") { panel.version=="5.2.2" };assertEquals(3,UltraEnvironmentUpgrade.calls.get())
 }
 @Test fun changingToNormalModeStopsFurtherUltraReads()=runTest {
  val panel=panel();settle(1);ModeRuntime.active=WorkMode.KSU;panel.refresh();advanceTimeBy(60000);runCurrent()
  assertEquals(1,UltraEnvironmentUpgrade.calls.get());assertNull(panel.version)
 }
 @Test fun anUnknownRefreshPreservesTheLastActualVersion()=runTest {
  UltraEnvironmentUpgrade.answers.add(facts("5.2.1"));val panel=panel();awaitState("initial version") { panel.version=="5.2.1" }
  UltraEnvironmentUpgrade.answers.add(facts(unknown=true));panel.refresh();settle(2)
  assertEquals("5.2.1",panel.version);assertTrue(panel.readUnknown);assertTrue(OperationErrors.events.isEmpty())
 }
 @Test fun confirmedMissingClearsTheVersionAndUnknownDoesNotResurrectIt()=runTest {
  UltraEnvironmentUpgrade.answers.add(facts("5.2.1"));val panel=panel();awaitState("initial version") { panel.version=="5.2.1" }
  UltraEnvironmentUpgrade.answers.add(facts(missing=true));panel.refresh();awaitState("confirmed missing") { panel.installationMissing }
  assertNull("confirmed absence retires the old displayed version",panel.version)
  UltraEnvironmentUpgrade.answers.add(facts(unknown=true));panel.refresh();settle(3)
  assertNull(panel.version);assertTrue(panel.installationMissing)
 }
 @Test fun activationChangeDropsAllOldDisplayFactsImmediately()=runTest {
  UltraEnvironmentUpgrade.answers.add(facts("5.2.1"));val panel=panel();awaitState("initial version") { panel.version=="5.2.1" }
  ModeRuntime.activation=Any();assertNull(panel.version);assertNull(panel.bundledVersion);assertFalse(panel.installationMissing)
 }
 @Test fun normalModeDropsAllOldUltraDisplayFactsImmediately()=runTest {
  UltraEnvironmentUpgrade.answers.add(facts("5.2.1"));val panel=panel();awaitState("initial version") { panel.version=="5.2.1" }
  ModeRuntime.active=WorkMode.KSU;assertNull(panel.version);assertNull(panel.bundledVersion);assertFalse(panel.installationMissing)
 }
 @Test fun anInvisibleOrBackgroundPanelReadsNoSdkFacts()=runTest {
  panel(visible=false);panel(foreground=false);runCurrent();advanceTimeBy(60000);runCurrent()
  assertEquals(0,UltraEnvironmentUpgrade.calls.get());assertEquals(0,VersionFixture.calls.get())
 }
 @Test fun concurrentRefreshSignalsShareTheSameInFlightRead()=runTest {
  val release=java.util.concurrent.CountDownLatch(1);UltraEnvironmentUpgrade.blockFacts=release;UltraEnvironmentUpgrade.answers.add(facts("5.2.1"))
  val panel=panel()
  try { panel.refresh();panel.refresh();settle(1);assertEquals(1,UltraEnvironmentUpgrade.calls.get()) } finally { release.countDown() }
  awaitState("shared result") { panel.version=="5.2.1" };assertEquals(1,UltraEnvironmentUpgrade.calls.get())
 }
 @Test fun aScopeChangeHidesThePreviousMissingAndBundledFacts()=runTest {
  UltraEnvironmentUpgrade.answers.add(facts(missing=true));val panel=panel();awaitState("missing receipt") { panel.installationMissing }
  assertEquals("5.2.1",panel.bundledVersion);UltraEnvironmentUpgrade.scope="new-scope"
  assertFalse(panel.installationMissing);assertNull(panel.bundledVersion);assertTrue(panel.upgrade is UltraEnvUpgrade.None)
 }
 @Test fun aCurrentSuccessfulReadUsesTheReturnedVersionAndStaysSilent()=runTest {
  UltraEnvironmentUpgrade.answers.add(facts("5.2.1"));val panel=panel();awaitState("version") { panel.version=="5.2.1" }
  assertEquals("5.2.1",panel.version);assertFalse(panel.readUnknown);assertTrue(OperationErrors.events.isEmpty())
 }
 @Test fun bothSkinsUseTheSharedActualVersionSummary() {
  for(name in listOf("HomeMaterial.kt","HomeMiuix.kt")) {
   val source=File("manager/src/main/java/com/maplesu/core/ui/screen/home/$name").readText()
   assertTrue(name,source.contains("ultraVersionLabel = if (state.ultraBrandVisible) ultraEnvironment?.version else null"))
   assertTrue(name,source.contains("homeInstalledStatusSummary(state, ultraVersionLabel)"))
   assertFalse(name,source.contains("ultraVersionLabel ?: ultraEnvironmentLabel(null)"))
  }
 }
}
''',
    }
    text = source.read_text(encoding='utf-8-sig')
    resource_names = sorted(set(__import__('re').findall(r'R\.string\.(\w+)', text)))
    fixtures['Resources.kt'] = 'package com.maplesu.core\nobject R { object string {\n' + ''.join(
        f' const val {name} = {index}\n' for index, name in enumerate(resource_names, 1)) + '} }\n'
    generated = []
    for name, content in fixtures.items():
        path = out / name
        path.write_text(content, encoding='utf-8')
        generated.append(path)
    deps = [cached_jar(*item) for item in [
        ('org.jetbrains.kotlin', 'kotlin-stdlib', '2.4.20'), ('org.jetbrains', 'annotations', '13.0'),
        ('org.jetbrains.kotlinx', 'kotlinx-coroutines-core-jvm', '1.11.0'),
        ('org.jetbrains.kotlinx', 'kotlinx-coroutines-test-jvm', '1.11.0'),
        ('junit', 'junit', '4.13.2'), ('org.hamcrest', 'hamcrest-core', '1.3')]]
    compiler = cached_jar('org.jetbrains.kotlin', 'kotlin-compiler-embeddable', '2.4.20')
    classes = out / 'classes'
    classes.mkdir(exist_ok=True)
    cp = os.pathsep.join(map(str, [classes, *deps]))
    java = jdk_tool()
    commands = [[java, '-Xmx256m', '-cp', os.pathsep.join(map(str, [compiler, *deps])),
                 'org.jetbrains.kotlin.cli.jvm.K2JVMCompiler', '-no-stdlib', '-no-reflect', '-nowarn',
                 '-jvm-target', '17', '-classpath', cp, '-d', classes, source, policy_source, reader_source, *generated],
                [java, '-Dfile.encoding=UTF-8', '-cp', cp, 'org.junit.runner.JUnitCore',
                 'com.maplesu.core.ui.screen.settings.UltraVersionRefreshTest']]
    logs = []
    for command in commands:
        result = subprocess.run(list(map(str, command)), capture_output=True, encoding='utf-8', errors='replace', timeout=55)
        logs.append(result.stdout + result.stderr)
        if result.returncode:
            break
    log = '\n'.join(logs)
    (out / 'regression.log').write_text(log, encoding='utf-8')
    unchanged = (hashlib.sha256(source.read_bytes()).hexdigest() == source_hash and
                 hashlib.sha256(policy_source.read_bytes()).hexdigest() == policy_hash and
                 hashlib.sha256(reader_source.read_bytes()).hexdigest() == reader_hash)
    report = dict(passed=result.returncode == 0 and unchanged, exitCode=result.returncode,
        source=str(source), sourceSha256=source_hash, policySource=str(policy_source),
        policySha256=policy_hash, readerSource=str(reader_source), readerSha256=reader_hash,
        tests=int(re.search(r"OK \((\d+) tests?\)", log)[1]) if re.search(r"OK \((\d+) tests?\)", log) else None,
        inputsUnchanged=unchanged, deviceAccess=False,
        recordedAt=datetime.now(timezone.utc).isoformat(),
        scope='Actual complete home update panel, real version/upgrade policy and BoundedPageRead. Virtual-time lifecycle with real IO reads covers current fact publication, unknown preservation, confirmed absence, activation/scope retirement, shared reads and original receipt errors via an OperationErrors fixture. Android, Compose rendering, SDK receipts and upgrade facts are fixtures. Two skin call sites are wiring assertions, not rendering acceptance.')
    (out / 'verification.json').write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
    print(log)
    return result.returncode if unchanged else 1


if __name__ == '__main__':
    raise SystemExit(main())
