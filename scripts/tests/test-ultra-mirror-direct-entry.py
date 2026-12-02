"""Replay mirror selection through real allowlist/SDK receipts without Gradle or a device."""
import argparse
from datetime import datetime, timezone
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
from native_toolchain import jdk_tool
sys.path.insert(0, str(ROOT / "tools/specgen"))
from specgen.product import cached_jar
spec = importlib.util.spec_from_file_location("root_scope_runner", ROOT / "scripts/tests/test-root-router-client-scope.py")
shared = importlib.util.module_from_spec(spec)
spec.loader.exec_module(shared)
block = shared.block

FIXTURES = {
    "Android.kt": r'''package android.content
class ApplicationInfo(val uid:Int=10123)
class PackageManager {fun getPackagesForUid(uid:Int)=arrayOf("test.target");fun getApplicationInfo(name:String,flags:Int)=ApplicationInfo(10124)}
class Context {
 val applicationContext get()=this
 val applicationInfo=ApplicationInfo()
 val packageName="dev.maplesu.manager"
 val packageManager=PackageManager()
}
''',
    "Process.kt": "package android.os\nobject Process {@JvmStatic fun myUid()=10123}\n",
    "Log.kt": "package android.util\nobject Log {fun w(t:String,v:String)=0;fun w(t:String,v:String,e:Throwable?)=0;fun i(t:String,v:String)=0}\n",
    "Mode.kt": '''package dev.maplesu.manager.workmode
enum class WorkMode {LITE,KSU}
object ModeRuntime {var active=WorkMode.LITE;var activation:Any=Any()}
''',
    "Quiesce.kt": "package dev.maplesu.manager.workmode.superuser\nobject LiteImplantQuiesceGate {fun isBlocked()=false}\n",
    "Switch.kt": "package dev.maplesu.manager.workmode.ui\nobject WorkModeSwitchSession {var executing=false}\n",
    "Hook.kt": '''package dev.maplesu.manager.runtime
import android.content.Context
import dev.maplesu.manager.runtime.ultra.MirrorFixture
object HookRootExecutor {fun production(c:Context)=this;fun available()=MirrorFixture.hook}
''',
    "Store.kt": '''package dev.maplesu.manager.modules
import android.content.Context
import dev.maplesu.manager.runtime.ultra.MirrorFixture
object UltraRootKeyStore {
 fun captureOwnerMarker(c:Context):()->Boolean {val generation=MirrorFixture.removalGeneration;return {generation==MirrorFixture.removalGeneration}}
 fun isSuspended(c:Context)=MirrorFixture.removed
}
''',
    "Stored.kt": "package dev.maplesu.manager.compat\nobject StoredInputs {fun receiptBackend(s:String)=s;fun error(s:String)=s}\n",
    "Ksu.kt": '''package dev.maplesu.manager.ksu
class Adapter {fun available()=false}
object KsuBackends {fun superuser():Adapter?=null}
''',
    "KsuMirror.kt": '''package dev.maplesu.manager.workmode.superuser
import android.content.Context
import dev.maplesu.manager.runtime.authorization.*
class AndroidKsuIdentitySource(c:Context)
class KsuAllowlistMirror(a:dev.maplesu.manager.ksu.Adapter,b:AndroidKsuIdentitySource):SuperuserMirror {
 override val backend="fixture-ksu";override fun apply(s:AuthorizationSnapshot):MirrorOutcome=error("Unexpected KSU mirror")
}
''',
    "Catalog.kt": '''package dev.maplesu.manager.litehidden
import dev.maplesu.manager.runtime.ultra.UltraRuntimeClient
class UltraEnvRootRunner(c:UltraRuntimeClient) {data class Result(val code:Int,val output:String);fun run(s:String):Result=error("UID mirror must not read package catalog")}
''',
    "DaemonCatalog.kt": '''package dev.maplesu.manager.liteweb.daemon
data class Row(val packageName:String,val uid:Int)
object DaemonSuPackageCatalog {fun parse(s:String):List<Row>?=error("UID mirror must not read package catalog")}
''',
    "AuthorityBoundary.kt": '''package dev.maplesu.manager.runtime.authorization
import android.content.Context
import dev.maplesu.manager.runtime.ultra.*
data class SuProfile(val allowSu:Boolean=true)
data class StoredSuProfile(val profile:SuProfile)
internal object SuperuserControl {
 data class Result(val succeeded:Boolean,val code:String?=null,val detail:String?=null)
 class CurrentIdentityRead(val rev:Long,val grants:Map<Int,ApplicationIdentity>,private val scope:UltraAuthorization.Scope) {
  fun matches(candidate:UltraAuthorization.Scope,revision:Long,uid:Int,pkg:String,allow:Boolean)=
   candidate===scope && revision==rev && scope.current() && (!allow || grants[uid]?.members?.containsKey(pkg)==true)
 }
 fun currentIdentities(c:Context,scope:UltraAuthorization.Scope?):CurrentIdentityRead? {
  MirrorFixture.authorityReads++
  if(scope?.current?.invoke()!=true)return null
  return CurrentIdentityRead(MirrorFixture.revision,MirrorFixture.identities,scope)
 }
 fun ensureManagerGrant(c:Context,scope:UltraAuthorization.Scope):Result=error("No authority mutation in mirror entry tests")
}
''',
    "Fixture.kt": r'''package dev.maplesu.manager.runtime.ultra
import android.content.Context
import dev.maplesu.manager.runtime.authorization.ApplicationIdentity
import dev.maplesu.manager.workmode.ModeRuntime
import dev.maplesu.manager.workmode.WorkMode
import dev.maplesu.manager.workmode.ui.WorkModeSwitchSession
import org.json.JSONArray
import org.json.JSONObject
object MirrorFixture {
 var hook=false;var session=false;var removed=false;var removalGeneration=0
 var cachedOwner:UltraRuntimeClient.ManagerOwnerIdentity?=null
 var boot:String?="fixture-boot"
 var nativeOwnerQueries=0;var uidReads=0;var uidWrites=0;var refreshes=0;var authorityReads=0;var probeReads=0
 var readError=true;var failReadAfterWrite=false;var writeError=false;var delivery=true
 var readCode=-19999;var readName="ERR_TEST_CHANNEL"
 val revision=7L
 var identities:Map<Int,ApplicationIdentity> = emptyMap()
 val profiles=linkedMapOf<Int,SuUidProfile>()
 val calls=mutableListOf<String>()
 @JvmStatic fun reset(){
  Thread.interrupted();hook=false;session=false;removed=false;removalGeneration=0;cachedOwner=null;boot="fixture-boot"
  nativeOwnerQueries=0;uidReads=0;uidWrites=0;refreshes=0;authorityReads=0;probeReads=0
  readError=true;failReadAfterWrite=false;writeError=false;delivery=true;readCode=-19999;readName="ERR_TEST_CHANNEL"
  identities=emptyMap();profiles.clear();calls.clear();ModeRuntime.active=WorkMode.LITE;ModeRuntime.activation=Any()
  WorkModeSwitchSession.executing=false
 }
 private fun envelope(op:String,error:String="OK",code:Int=0,data:JSONObject=JSONObject())=
  JSONObject().put("schemaVersion",1).put("backend","maplesu_ultra").put("bridgeVersion",1)
   .put("operation",op).put("ok",error=="OK").put("sdkError",error).put("sdkErrorCode",code).put("data",data)
 @JvmStatic fun owner():String {nativeOwnerQueries++;return envelope("query_manager_owner_identity","ERR_TEST_CHANNEL",-19999).toString()}
 @JvmStatic fun read():String {
  uidReads++;calls+="read"
  if(readError || (failReadAfterWrite && uidWrites>0))return envelope("get_su_uid_profiles",readName,readCode).toString()
  val rows=JSONArray()
  for(p in profiles.values)rows.put(JSONObject().put("uid",p.uid).put("allow",p.allow).put("package",p.packageName))
  return envelope("get_su_uid_profiles",data=JSONObject().put("profiles",rows).put("count",rows.length())
   .put("encoding","url").put("decisionsVerified",true)).toString()
 }
 @JvmStatic fun write(uid:Int,pkg:String,allow:Boolean):String {
  uidWrites++;calls+="write"
  if(writeError)return envelope("set_su_uid_profile","ERR_TEST_CHANNEL",-19999).toString()
  profiles[uid]=SuUidProfile(uid,allow,pkg)
  val detail=JSONObject().put("schemaVersion",1).put("operationResultAvailable",true).put("operation",if(allow)1 else 2)
   .put("resultCode","0").put("primaryErrorCode","0").put("primaryPhase",0).put("recovery",JSONArray())
   .put("recoveryCount",0).put("recoveryTotal",0).put("diagnosticsComplete",true).put("commitState",2)
   .put("restoreState",0).put("deliveryState",if(delivery)2 else 0)
   .put("transport",JSONObject().put("status",1).put("errno",0).put("childWaitStatus",0).put("valid",true))
  return envelope("set_su_uid_profile",data=JSONObject().put("authorizationResult",detail)).toString()
 }
 @JvmStatic fun refresh():String {refreshes++;return envelope("refresh_su_auth_list","FIXTURE_UNEXPECTED_REFRESH",-21001).toString()}
}
object UltraEnvironmentAutoSetup {fun currentBootId()=MirrorFixture.boot}
object UltraEnvironmentProbe {
 data class Snapshot(val managerOwnerIdentity:UltraRuntimeClient.ManagerOwnerIdentity?,val legacyCredentialFingerprint:String?=null)
 fun currentSnapshot(c:Context):Snapshot {MirrorFixture.probeReads++;return Snapshot(MirrorFixture.cachedOwner)}
 fun publishManagerSuDiagnostic(c:Context,s:Snapshot,text:String)=Unit
}
class UltraBootSdkSession(val bootId:String)
object UltraSdkSession {
 fun current(c:Context)=if(MirrorFixture.session)UltraBootSdkSession(MirrorFixture.boot.orEmpty())else null
 fun client(c:Context,s:UltraBootSdkSession?=current(c))=UltraSdkCredentials.client(c)
 fun captureOwnerMarker(c:Context):()->Boolean {
  val boot=MirrorFixture.boot;val activation=ModeRuntime.activation
  return {MirrorFixture.boot==boot && ModeRuntime.activation===activation}
 }
}
class UltraLegacyCredential(val value:String) {companion object {fun read(c:Context):UltraLegacyCredential?=null}}
object UltraSdkLogging {fun redact(v:String?)=v.orEmpty()}
''',
    "MirrorDirectEntryTest.kt": r'''package dev.maplesu.manager.runtime.ultra
import android.content.Context
import dev.maplesu.manager.runtime.authorization.*
import dev.maplesu.manager.workmode.ModeRuntime
import dev.maplesu.manager.workmode.WorkMode
import dev.maplesu.manager.workmode.superuser.SuperuserMirrors
import org.junit.Assert.*
import org.junit.Before
import org.junit.After
import org.junit.Test
class MirrorDirectEntryTest {
 private val context=Context()
 @Before fun reset(){MirrorFixture.reset()}
 @After fun clear(){Thread.interrupted()}
 private fun snapshot(grant:Boolean=false):AuthorizationSnapshot {
  val identities=if(grant)mapOf(10124 to ApplicationIdentity(10124,"test.target",setOf("test.target"),
   setOf("ab".repeat(32)),1,1,"/fixture/base.apk"))else emptyMap()
  MirrorFixture.identities=identities
  return AuthorizationSnapshot(enabled=grant,grants=identities,rev=MirrorFixture.revision)
 }
 private fun apply(grant:Boolean=false):MirrorOutcome {
  val state=snapshot(grant)
  assertTrue(UltraAuthorization.isActive(context))
  val mirror=SuperuserMirrors.current(context)
  val result=mirror.apply(state)
  assertTrue("cold entry skipped native UID read: backend=${mirror.backend} result=$result",MirrorFixture.uidReads>0)
  assertEquals("ULTRA_ALLOWLIST",mirror.backend)
  return result
 }
 @Test fun coldThreeEmptySelectionReachesActualReadAndPreservesNative19999(){
  assertFalse(MirrorFixture.hook);assertNull(UltraSdkSession.current(context));assertNull(MirrorFixture.cachedOwner)
  val result=apply()
  assertFalse(result.ok)
  assertTrue(result.detail,result.detail.contains("sdk=ERR_TEST_CHANNEL code=-19999"))
  assertEquals(2,MirrorFixture.uidReads);assertEquals(0,MirrorFixture.uidWrites)
  assertEquals(0,MirrorFixture.refreshes);assertEquals(1,MirrorFixture.nativeOwnerQueries)
 }
 @Test fun coldThreeEmptyGrantExecutesRealReadWriteReadbackOnce(){
  MirrorFixture.readError=false
  val result=apply(true)
  assertTrue(result.detail,result.ok);assertEquals(listOf("read","write","read","read"),MirrorFixture.calls)
  assertEquals(1,MirrorFixture.uidWrites);assertEquals(3,MirrorFixture.uidReads)
  assertEquals(SuUidProfile(10124,true,"test.target"),MirrorFixture.profiles[10124])
 }
 @Test fun coldGrantFailureKeepsOriginalWriteCodeAndDoesNotReplay(){
  MirrorFixture.readError=false;MirrorFixture.writeError=true
  val result=apply(true)
  assertFalse(result.ok);assertTrue(result.detail,result.detail.contains("sdk=ERR_TEST_CHANNEL code=-19999"))
  assertEquals(listOf("read","write","read"),MirrorFixture.calls);assertEquals(1,MirrorFixture.uidWrites)
 }
 @Test fun successfulWriteWithFailedReadbackStaysFailure(){
  MirrorFixture.readError=false;MirrorFixture.failReadAfterWrite=true
  MirrorFixture.readCode=-19934;MirrorFixture.readName="ERR_READ_FILE"
  val result=apply(true)
  assertFalse(result.ok);assertTrue(result.detail,result.detail.contains("readReceipt=["))
  assertTrue(result.detail,result.detail.contains("code=-19934"));assertTrue(result.detail,result.detail.contains("decisionCommitted=true"))
  assertEquals(1,MirrorFixture.uidWrites);assertEquals(listOf("read","write","read"),MirrorFixture.calls)
 }
 @Test fun missingDeliveryProofNeverBecomesSuccessfulMirror(){
  MirrorFixture.readError=false;MirrorFixture.delivery=false
  val result=apply(true)
  assertFalse(result.ok);assertTrue(result.detail,result.detail.contains("SU_UID_DELIVERY_UNCONFIRMED"))
  assertEquals(1,MirrorFixture.uidWrites)
 }
 @Test fun cachedOwnerPresenceIsNotRequiredForReadErrors(){
  MirrorFixture.cachedOwner=UltraRuntimeClient.ManagerOwnerIdentity(10123,99,"cd".repeat(16))
  val result=apply();assertFalse(result.ok);assertTrue(result.detail,result.detail.contains("code=-19999"))
 }
 @Test fun ksuModeDoesNotSelectUltraOrSubmitUidCalls(){
  ModeRuntime.active=WorkMode.KSU
  assertFalse(UltraAuthorization.isActive(context))
  assertEquals("NONE",SuperuserMirrors.current(context).backend)
  assertEquals(0,MirrorFixture.uidReads);assertEquals(0,MirrorFixture.uidWrites)
 }
 @Test fun explicitHookWithoutSdkKeepsItsTransportSelection(){
  MirrorFixture.hook=true
  assertFalse(UltraAuthorization.isActive(context))
  assertEquals("NONE",SuperuserMirrors.current(context).backend);assertEquals(0,MirrorFixture.uidReads)
 }
 @Test fun hookWithSdkStillReachesActualUidRead(){
  MirrorFixture.hook=true;MirrorFixture.session=true
  val result=apply();assertFalse(result.ok);assertTrue(result.detail,result.detail.contains("code=-19999"))
 }
 @Test fun explicitRemovalDoesNotSelectUltra(){
  MirrorFixture.removed=true
  assertFalse(UltraAuthorization.isActive(context))
  assertEquals("NONE",SuperuserMirrors.current(context).backend);assertEquals(0,MirrorFixture.uidReads)
 }
 @Test fun interruptedCallerPreservesCancellationAndDoesNotSubmit(){
  Thread.currentThread().interrupt()
  val result=SuperuserMirrors.current(context).apply(snapshot())
  assertFalse(result.ok);assertTrue(Thread.currentThread().isInterrupted)
  assertEquals(0,MirrorFixture.nativeOwnerQueries);assertEquals(0,MirrorFixture.uidReads);assertEquals(0,MirrorFixture.uidWrites)
 }
 @Test fun capturedMirrorStillStopsForBootActivationAndRemovalChanges(){
  for(change in listOf<()->Unit>({MirrorFixture.boot="next-boot"},{ModeRuntime.activation=Any()},
    {MirrorFixture.removalGeneration++})) {
   MirrorFixture.reset();val state=snapshot();val mirror=SuperuserMirrors.current(context)
   change();assertFalse(mirror.apply(state).ok)
   assertEquals(0,MirrorFixture.uidReads);assertEquals(0,MirrorFixture.uidWrites)
  }
 }
}
''',
}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--mirror-source", type=Path, help="Replay a saved KsuSuperuserBackend source; all other inputs stay current.")
    args = parser.parse_args()
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=False)
    runtime = ROOT / "manager/src/main/java/dev/maplesu/manager/runtime"
    ultra = runtime / "ultra"
    auth = runtime / "authorization"
    hashes, actual = {}, []

    def read(path):
        data = path.read_bytes()
        hashes[str(path)] = hashlib.sha256(data).hexdigest()
        return data.decode("utf-8-sig").replace("\r\n", "\n")

    def emit(name, text):
        path = out / name
        path.write_text(text, encoding="utf-8", newline="\n")
        actual.append(path)
        return path

    for name in ("UltraAuthorization.kt", "UltraAuthorizationState.kt", "UltraAuthorizationAttempt.kt",
                 "UltraAuthorizationResult.kt", "UltraReceipt.kt", "UltraSelfWhitelist.kt"):
        emit(name, read(ultra / name))
    for name in ("BoundedPageRead.kt", "AuthorizationTransactionLock.kt"):
        emit(name, read(runtime / name))
    for name in ("ManagerSuperuserPolicy.kt", "UltraAllowlistMirror.kt"):
        emit(name, read(auth / name))
    identity = emit("ApplicationIdentity.java", read(auth / "ApplicationIdentity.java"))
    transaction = read(auth / "SuperuserTransaction.kt")
    emit("MirrorTypes.kt", "package dev.maplesu.manager.runtime.authorization\n" + "\n".join(
        block(transaction, name) for name in ("interface SuperuserMirror", "data class MirrorOutcome(", "object NoSuperuserMirror")))
    backend_path = args.mirror_source or ROOT / "manager/src/main/java/dev/maplesu/manager/workmode/superuser/KsuSuperuserBackend.kt"
    backend = read(backend_path)
    emit("SuperuserMirrors.kt", """package dev.maplesu.manager.workmode.superuser
import android.content.Context
import dev.maplesu.manager.runtime.ultra.*
import dev.maplesu.manager.runtime.HookRootExecutor
import dev.maplesu.manager.runtime.authorization.*
import dev.maplesu.manager.ksu.KsuBackends
object SuperuserMirrors {
""" + block(backend, "fun current(context: Context)") + "\n" + block(backend, "private fun ultraMirror(") + "\n}\n")
    client = read(ultra / "UltraRuntimeClient.kt")
    fields = "\n".join(re.findall(r"^    private (?:var (?:rootCommands|legacyCredential):|val lock =)[^\n]*", client, re.M))
    owner = re.search(r"    data class ManagerOwnerIdentity\([^\n]+", client)[0].strip()
    methods = [block(client, name) for name in ("private fun call(", "private fun localCall(",
        "internal constructor(rootCommands:", "fun runRootCommand(", "private fun callWithIdentity(",
        "internal fun publishPolicyBackend(", "companion object {", "data class ManagerOwnerIdentityResult(",
        "fun suAuthList(", "fun addSuAuth(", "fun removeSuAuth(", "internal fun refreshSuAuthList(",
        "fun setSuUidProfile(", "data class SuAuthSnapshot(")]
    for first, last in (("fun queryManagerOwnerIdentity(", "    internal fun probeManagerOwnerRoot("),
        ("internal fun scoped(", "    /** Read-only readiness"), ("private fun deadlineExceeded(", "    // Compiled identity"),
        ("fun decodeText(", "    internal fun logPolicyScope("), ("private val loadFailure:", "    val bridgeLoaded:"),
        ("fun suUidProfiles():", "    fun clearSuAuthList(")):
        methods.append(client[client.index(first):client.index(last, client.index(first))].strip())
    methods.append("fun suAuthSnapshot():SuAuthSnapshot = parseSuAuthSnapshot(suAuthList())")
    emit("UltraRuntimeClient.kt", """package dev.maplesu.manager.runtime.ultra
import android.os.Process
import android.util.Log
import dev.maplesu.manager.runtime.PageReadDeadline
import dev.maplesu.manager.runtime.ultra.bridge.NativeBridge
import java.net.URLDecoder
import java.util.concurrent.CancellationException
import org.json.JSONObject
class UltraRuntimeClient() {
""" + fields + "\n" + owner + "\n" + "\n".join(methods) + "\n}\n" + "\n".join(block(client, name) for name in
        ("internal fun parseManagerOwnerIdentity(", "internal fun parseSuAuthSnapshot(", "internal fun parseSuUidProfiles(")))
    channel = read(ultra / "UltraSuChannel.kt")
    session = read(ultra / "UltraSdkSession.kt")
    emit("SdkTypes.kt", """package dev.maplesu.manager.runtime.ultra
import android.content.Context
import dev.maplesu.manager.runtime.HookRootExecutor
import dev.maplesu.manager.workmode.ModeRuntime
""" + block(client, "internal fun interface RootScriptRunner") + "\n" + block(channel, "data class SuExecResult(") +
         "\n" + block(session, "internal object UltraSdkCredentials"))
    for name, content in FIXTURES.items():
        emit(name, content)
    bridge = emit("NativeBridge.java", """package dev.maplesu.manager.runtime.ultra.bridge;
import dev.maplesu.manager.runtime.ultra.MirrorFixture;
public final class NativeBridge {
 public static String queryManagerOwnerIdentity(){return MirrorFixture.owner();}
 public static String getSuUidProfiles(){return MirrorFixture.read();}
 public static String setSuUidProfile(int uid,String pkg,boolean allow){return MirrorFixture.write(uid,pkg,allow);}
 public static String refreshSuAuthList(){return MirrorFixture.refresh();}
 public static String invokeWithDeadline(String op,long deadline,java.util.concurrent.Callable<String> callback) throws Exception {return callback.call();}
 public static String invokeWithLegacyCredential(String op,String key,java.util.concurrent.Callable<String> callback) throws Exception {return callback.call();}
 public static String runRootCmd(String script){throw new AssertionError("Unexpected root command");}
 public static String publishPolicyBackend(String sha,byte[] data){throw new AssertionError("Unexpected publisher");}
 public static String getSuAuthList(){throw new AssertionError("Unexpected package read");}
 public static String addSuAuth(String pkg){throw new AssertionError("Unexpected package grant");}
 public static String removeSuAuth(String pkg){throw new AssertionError("Unexpected package revoke");}
}
""")
    deps = [cached_jar(*entry) for entry in (("org.jetbrains.kotlin", "kotlin-stdlib", "2.4.20"),
        ("org.jetbrains", "annotations", "13.0"), ("org.jetbrains.kotlinx", "kotlinx-coroutines-core-jvm", "1.11.0"),
        ("org.jetbrains.kotlinx", "kotlinx-serialization-core-jvm", "1.11.0"), ("org.json", "json", "20240303"),
        ("junit", "junit", "4.13.2"), ("org.hamcrest", "hamcrest-core", "1.3"))]
    compiler = cached_jar("org.jetbrains.kotlin", "kotlin-compiler-embeddable", "2.4.20")
    classes = out / "classes"
    classes.mkdir()
    cp = os.pathsep.join(map(str, (classes, *deps)))
    commands = [("kotlin", [jdk_tool(), "-Xmx384m", "-cp", os.pathsep.join(map(str, (compiler, *deps))),
        "org.jetbrains.kotlin.cli.jvm.K2JVMCompiler", "-no-stdlib", "-no-reflect", "-nowarn", "-jvm-target", "17",
        "-classpath", cp, "-d", classes, *actual]),
        ("javac", [jdk_tool("javac"), "-encoding", "UTF-8", "-cp", cp, "-d", classes, identity, bridge]),
        ("junit", [jdk_tool(), "-Xmx160m", "-cp", cp, "org.junit.runner.JUnitCore",
                   "dev.maplesu.manager.runtime.ultra.MirrorDirectEntryTest"])]
    steps = []
    output = ""
    for label, command in commands:
        command = list(map(str, command))
        result = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=55)
        output = result.stdout + result.stderr
        (out / (label + ".log")).write_text(output, encoding="utf-8")
        steps.append(dict(label=label, command=command, exitCode=result.returncode))
        print(label, result.returncode, output, flush=True)
        if result.returncode:
            break
    unchanged = all(hashlib.sha256(Path(path).read_bytes()).hexdigest() == digest for path, digest in hashes.items())
    count = re.search(r"OK \((\d+) tests?\)", output)
    receipt = dict(passed=result.returncode == 0 and unchanged, recordedAt=datetime.now(timezone.utc).isoformat(),
        sourceSha256=hashes, inputsUnchanged=unchanged, runnerSha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        mirrorSource=str(backend_path), tests=int(count[1]) if count else None, steps=steps, device=False, gradle=False,
        scope="Actual current/ultraMirror selection, complete UltraAllowlistMirror/Authorization/State/Attempt/Receipt/SelfWhitelist and policy, source-extracted SDK submission/parser/factory. Android, authority identity read, JNI and unrelated KSU/catalog are fixtures. Native calls are counted; this is not device acceptance.")
    (out / "RESULT.json").write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    return 0 if receipt["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
