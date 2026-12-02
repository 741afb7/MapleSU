"""Compile real kernel preflight and install entry; count reuse across one explicit action."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
from native_toolchain import jdk_tool
JAVA = str(jdk_tool())
sys.path.insert(0, str(ROOT / "tools/specgen"))
from specgen.product import cached_jar


TESTS = r'''package dev.maplesu.manager.installer
import android.content.Context
import com.maplesu.core.ui.util.*
import java.lang.reflect.InvocationTargetException
import org.junit.Assert.*
import org.junit.Before
import org.junit.Test

class KernelPreflightReuseTest {
 private val context = Context()
 @Before fun reset() { Fixture.reset(context) }
 private fun invoke(method: java.lang.reflect.Method, receiver: Any?, vararg args: Any?): Any? = try {
  method.invoke(receiver, *args)
 } catch (error: InvocationTargetException) { throw error.targetException }
 private fun capture(): Any? {
  val method = UltraKernelEnvironmentUpgrade::class.java.methods.firstOrNull { it.name == "preflight" && it.parameterCount == 1 }
  return if (method == null) { assertTrue(UltraKernelEnvironmentUpgrade.required(context)); null }
   else invoke(method, UltraKernelEnvironmentUpgrade, context)
 }
 private fun install(preflight: Any?, verify: () -> Unit = {}): FlashResult {
  val methods = Class.forName("com.maplesu.core.ui.util.KernelUpgradeEntryKt").methods
  val method = methods.first { it.name == "installUltraKernelUpdate" && it.parameterCount in 3..4 }
  val selected: (String) -> Unit = { Fixture.selectedTasks += it }
  return (if (method.parameterCount == 4) invoke(method, null, "fixture-task", selected, preflight, verify)
   else invoke(method, null, "fixture-task", selected, verify)) as FlashResult
 }
 private fun signing(preflight: Any?): LenovoSigningOptions {
  val method = UltraKernelEnvironmentUpgrade::class.java.methods.firstOrNull { it.name == "signingOptions" && it.parameterCount == 2 }
  return if (method == null || preflight == null) UltraKernelEnvironmentUpgrade.signingOptions(context)
   else invoke(method, UltraKernelEnvironmentUpgrade, context, preflight) as LenovoSigningOptions
 }
 @Test fun oneExplicitPreflightAndInstallAnalyzeTheCarrierOnce() {
  val preflight = capture()
  val result = install(preflight)
  assertEquals(result.err, 0, result.code)
  assertEquals(1, Fixture.installs)
  assertEquals("One explicit action must reuse its analyzed carrier", 1, Fixture.analyzes)
 }
 @Test fun capturedCarrierAndSnapshotSelectTheSigningReceiptWithoutReselection() {
  Fixture.partition = "init_boot"; Fixture.status = Fixture.receipt("init_boot", "_a", Fixture.initSha)
  val preflight = capture()
  Fixture.partition = "boot"; Fixture.snapshot = Fixture.otherSnapshot()
  val result = install(preflight)
  assertEquals(result.err, 0, result.code)
  assertEquals("init_boot", Fixture.installedPartitions.single())
  assertTrue(Fixture.installedSigning.single().aosp)
  assertEquals(1, Fixture.analyzes); assertEquals(0, Fixture.observes); assertEquals(0, Fixture.selections)
 }
 @Test fun signingUsesCapturedPartitionHashAndSlotAndRejectsMismatches() {
  Fixture.partition = "init_boot"; Fixture.status = Fixture.receipt("init_boot", "_a", Fixture.initSha)
  val preflight = capture()
  assertTrue(signing(preflight).aosp)
  for ((partition, slot, hash) in listOf(Triple("boot", "_a", Fixture.initSha),
      Triple("init_boot", "_b", Fixture.initSha), Triple("init_boot", "_a", "f".repeat(64)))) {
   Fixture.status = Fixture.receipt(partition, slot, hash)
   assertFalse(signing(preflight).enabled)
  }
  assertEquals(1, Fixture.analyzes)
 }
 @Test fun changedScopeBeforeSubmissionInstallsNothing() {
  val preflight = capture()
  val result = install(preflight) { error("FIXTURE_SCOPE_CHANGED") }
  assertEquals(1, result.code); assertTrue(result.err, result.err.contains("FIXTURE_SCOPE_CHANGED"))
  assertEquals(0, Fixture.installs); assertEquals(1, Fixture.analyzes)
 }
 @Test fun scopeChangingDuringSigningStillInstallsNothing() {
  val preflight = capture(); var current = true
  Fixture.onStatus = { current = false }
  val attempt = runCatching { install(preflight) { check(current) { "FIXTURE_SCOPE_CHANGED" } } }
  attempt.getOrNull()?.let { assertEquals(1, it.code); assertTrue(it.err, it.err.contains("FIXTURE_SCOPE_CHANGED")) }
  attempt.exceptionOrNull()?.let { assertTrue(it.toString(), it.toString().contains("FIXTURE_SCOPE_CHANGED")) }
  assertEquals(0, Fixture.installs)
 }
 @Test fun originalInstallFailureIsReturnedOnceWithoutReplay() {
  val preflight = capture()
  Fixture.installResult = FlashResult(37, "ORIGINAL_WRITE_FAILURE", false, FlashOutcome.FAILED)
  assertSame(Fixture.installResult, install(preflight))
  assertEquals(1, Fixture.installs); assertTrue(Fixture.selectedTasks.isEmpty())
 }
 @Test fun independentEntryWithoutPreflightStillReadsFreshInputs() {
  val result = install(null)
  assertEquals(result.err, 0, result.code)
  assertEquals(1, Fixture.installs); assertEquals(1, Fixture.analyzes)
  assertEquals(1, Fixture.observes); assertEquals(1, Fixture.selections)
 }
}
'''


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    workspace = out / "workspace"
    workspace.mkdir(exist_ok=True)
    installer = ROOT / "manager/src/main/java/dev/maplesu/manager/installer"
    kernel = installer / "UltraKernelEnvironmentUpgrade.kt"
    snapshot = installer / "InstallerSnapshot.kt"
    ksu = ROOT / "manager/src/main/java/com/maplesu/core/ui/util/KsuCli.kt"
    inputs = [kernel, snapshot, ksu, Path(__file__)]
    digests = {str(p.relative_to(ROOT)).replace("\\", "/"): hashlib.sha256(p.read_bytes()).hexdigest() for p in inputs}
    entry = ksu.read_text(encoding="utf-8-sig")
    entry = entry[entry.index("internal fun installUltraKernelUpdate("):entry.index("/** A builder can stop before any write")]
    fixtures = {
        "Context.kt": '''package android.content
import java.io.File
open class Context { val filesDir = File(System.getProperty("test.workspace"), "files").apply { mkdirs() }; val applicationContext get() = this }
''',
        "Android.kt": '''package android.os
object Build { var FINGERPRINT = "fixture-device" }
class Bundle { private val values = mutableMapOf<String, Any>()
 fun putString(key:String,value:String) { values[key]=value }; fun getString(key:String) = values[key] as? String
 fun putBoolean(key:String,value:Boolean) { values[key]=value }; fun getBoolean(key:String) = values[key] as? Boolean ?: false
}
''',
        "Log.kt": "package android.util\nobject Log { fun i(tag:String,value:String)=0; fun w(tag:String,value:String)=0 }\n",
        "Mode.kt": "package dev.maplesu.manager.workmode\nenum class WorkMode { LITE, KSU }; object ModeRuntime { var active: WorkMode? = WorkMode.LITE }\n",
        "Compat.kt": "package dev.maplesu.manager.compat\nobject UltraStateStorage { fun flash(root:java.io.File)=java.io.File(root,\"receipts\") }\n",
        "Ultra.kt": "package dev.maplesu.manager.runtime.ultra\nobject UltraEnvironmentAutoSetup { fun currentBootId()=\"fixture-boot\" }; object UltraSdkLogging { fun redact(value:String)=value }\n",
        "Image.kt": '''package dev.maplesu.image
object UltraInitBootProducer { data class Artifact(val isKmiComponent:Boolean=true); fun recognizes(image:java.io.File)=false }
''',
        "Kernel.kt": '''package dev.maplesu.manager.ultrakernel
import android.content.Context
import java.io.File
class UltraKernelContextAssets(context:Context)
class UltraKernelOriginalRecovery(assets:UltraKernelContextAssets) {
 fun installedSpec(image:File,receipts:File):Any? = Any()
 fun retainPreviouslySignedCandidate(image:File,receipts:File)=false
 fun archivedKernelUpdateRequired(image:File)=false
}
object UltraKernelSpec { fun sha256(image:File)="a".repeat(64) }
object UltraKernelUpdateRequirement { fun required(spec:Any?)=true }
object UltraKernelPlan { fun readKernel(image:File)=ByteArray(0) }
object UltraKernelVivoFilter { fun present(kernel:ByteArray)=false }
object UltraKernelFlow {
 fun initBootArtifact(context:Context):dev.maplesu.image.UltraInitBootProducer.Artifact?=dev.maplesu.image.UltraInitBootProducer.Artifact()
 fun initBootArtifact(context:Context,image:File):dev.maplesu.image.UltraInitBootProducer.Artifact?=dev.maplesu.image.UltraInitBootProducer.Artifact()
 fun initBootUpdateRequired(image:File,artifact:dev.maplesu.image.UltraInitBootProducer.Artifact)=true
}
''',
        "Installer.kt": '''package dev.maplesu.manager.installer
import android.content.Context
import android.os.Bundle
import java.io.File
import com.maplesu.core.ui.util.*
enum class InstallTargetMode { ULTRA }
data class LenovoSigningOptions(val enabled:Boolean=false,val aosp:Boolean=false)
fun lenovoFingerprint(value:String?)=false
object VivoCompatibility { fun deviceSupported()=false }
internal object Fixture {
 lateinit var context:Context
 const val bootSha = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
 const val initSha = "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
 var partition="boot"; lateinit var snapshot:InstallerSnapshot; lateinit var status:Bundle
 var analyzes=0; var observes=0; var selections=0; var installs=0
 val installedPartitions=mutableListOf<String>(); val installedSigning=mutableListOf<LenovoSigningOptions>()
 val selectedTasks=mutableListOf<String>(); var onStatus:(()->Unit)?=null
 var installResult=FlashResult()
 fun initialSnapshot(slot:String="_a")=InstallerSnapshot("fixture-kernel","fixture-firmware",slot,"Enforcing",
  mapOf("boot" to BootPartitionSnapshot("boot","/boot","/boot",11,bootSha),
   "init_boot" to BootPartitionSnapshot("init_boot","/init_boot","/init_boot",12,initSha)))
 fun otherSnapshot()=initialSnapshot("_b")
 fun receipt(partition:String,slot:String,hash:String)=Bundle().apply {
  putString("operation","INSTALL");putString("partition",partition);putString("targetMode","LITE")
  putString("state","REBOOT_REQUIRED");putString("slotSuffix",slot);putString("partitionSha256",hash)
  putString("signingMode","AOSP");putBoolean("operationActive",false)
 }
 fun reset(app:Context) { context=app;partition="boot";snapshot=initialSnapshot();status=receipt("boot","_a",bootSha)
  analyzes=0;observes=0;selections=0;installs=0;installedPartitions.clear();installedSigning.clear();selectedTasks.clear()
  onStatus=null;installResult=FlashResult();dev.maplesu.manager.workmode.ModeRuntime.active=dev.maplesu.manager.workmode.WorkMode.LITE
  File(app.filesDir,"images").mkdirs();File(app.filesDir,"images/imported.img").writeText("fixture-image")
 }
}
internal object InstallerServiceClient {
 fun analyzeCurrentCarrier(context:Context):Pair<String,InstallerSnapshot> { Fixture.analyzes++;return Fixture.partition to Fixture.snapshot }
 fun observeBootChain(context:Context):InstallerSnapshot { Fixture.observes++;return Fixture.snapshot }
 fun installedPartition(context:Context,snapshot:InstallerSnapshot):String { Fixture.selections++;return Fixture.partition }
 fun installedCarrierPartition(context:Context,snapshot:InstallerSnapshot):String? { Fixture.selections++;return Fixture.partition }
 fun analyzeCurrentPartition(context:Context,partition:String):InstallerSnapshot { Fixture.analyzes++;return Fixture.snapshot }
 fun installationStatus(context:Context,taskId:String?=null,rootTarget:InstallTargetMode?=null):Bundle { Fixture.onStatus?.invoke();return Fixture.status }
 fun capturePairedBoot(context:Context,snapshot:InstallerSnapshot,destination:File)=destination.apply { writeText("paired") }
}
fun rethrowInstallerCancellation(error:Throwable) { if(error is InterruptedException || error is java.util.concurrent.CancellationException) throw error }
fun installerFailureExitCode(error:Throwable)=1
''',
        "Flash.kt": '''package com.maplesu.core.ui.util
import dev.maplesu.manager.installer.*
enum class FlashOutcome { WRITTEN, RECOVERY_REQUIRED, NOT_WRITTEN, FAILED }
data class FlashResult(val code:Int=0,val err:String="",val showReboot:Boolean=false,val outcome:FlashOutcome=FlashOutcome.WRITTEN)
val ksuApp get()=Fixture.context
fun installStockTarget(target:InstallTargetMode,partition:String,bootUri:Any?,taskId:String,
 restoreOriginal:Boolean,originalManager:Any?,conflictAccepted:Boolean,variantId:Any?,normalOptions:Any?,kmiCatalog:Any?,
 onStdout:(String)->Unit,onStderr:(String)->Unit,onStage:(Any)->Unit,selectedImageOnly:Boolean,
 lenovoSigning:LenovoSigningOptions,initBootArtifact:Any?,verifyScope:()->Unit):FlashResult {
 verifyScope();Fixture.installs++;Fixture.installedPartitions+=partition;Fixture.installedSigning+=lenovoSigning
 return Fixture.installResult
}
''',
        "KernelUpgradeEntry.kt": "package com.maplesu.core.ui.util\nimport dev.maplesu.manager.workmode.ModeRuntime\nimport dev.maplesu.manager.installer.*\nimport java.io.File\nimport android.util.Log\nprivate const val TAG=\"fixture\"\n" + entry,
        "KernelPreflightReuseTest.kt": TESTS,
    }
    generated = []
    for name, source in fixtures.items():
        target = out / name
        target.write_text(source, encoding="utf-8")
        generated.append(target)
    deps = [cached_jar(*item) for item in [("org.jetbrains.kotlin", "kotlin-stdlib", "2.4.20"),
        ("org.jetbrains", "annotations", "13.0"), ("org.jetbrains.kotlinx", "kotlinx-coroutines-core-jvm", "1.11.0"),
        ("junit", "junit", "4.13.2"), ("org.hamcrest", "hamcrest-core", "1.3")]]
    compiler = cached_jar("org.jetbrains.kotlin", "kotlin-compiler-embeddable", "2.4.20")
    jar = out / "tests.jar"
    cp = os.pathsep.join(map(str, deps))
    commands = [[str(JAVA), "-Xmx256m", "-cp", os.pathsep.join(map(str, [compiler, *deps])),
        "org.jetbrains.kotlin.cli.jvm.K2JVMCompiler", "-no-stdlib", "-no-reflect", "-nowarn", "-jvm-target", "21",
        "-classpath", cp, "-d", str(jar), str(kernel), str(snapshot), *map(str, generated)],
        [str(JAVA), "-Xmx128m", "-Dtest.workspace="+str(workspace), "-cp", str(jar)+os.pathsep+cp,
         "org.junit.runner.JUnitCore", "dev.maplesu.manager.installer.KernelPreflightReuseTest"]]
    steps = []
    for stage, argv in zip(["compile", "test"], commands):
        result = subprocess.run(argv, cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=55)
        output = result.stdout + result.stderr
        (out / (stage+".log")).write_text(output, encoding="utf-8")
        steps.append(dict(stage=stage, argv=argv, exitCode=result.returncode))
        print(stage, result.returncode, output, flush=True)
        if result.returncode:
            break
    stable = all(hashlib.sha256((ROOT / name).read_bytes()).hexdigest() == digest for name, digest in digests.items())
    passed = len(steps) == 2 and all(step["exitCode"] == 0 for step in steps) and stable
    record = dict(passed=passed, utc=datetime.now(timezone.utc).isoformat(), productionInputsUnchanged=stable,
        sourceSha256=digests, commands=steps, noGradle=True, deviceOperations=0,
        scope="Complete production UltraKernelEnvironmentUpgrade and InstallerSnapshot, real installUltraKernelUpdate entry slice; Android, image producer, kernel interpretation and installer transport are host boundaries. Counts are call-site analyses, not device reads or elapsed time.")
    (out / "RESULT.json").write_text(json.dumps(record, indent=2)+"\n", encoding="utf-8")
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
