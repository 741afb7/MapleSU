package dev.maplesu.manager.runtime.ultra

import android.content.Context
import dev.maplesu.manager.modules.UltraRootKeyStore
import dev.maplesu.manager.workmode.ModeActivation
import dev.maplesu.manager.workmode.ModeRuntime
import dev.maplesu.manager.workmode.WorkMode
import dev.maplesu.manager.workmode.superuser.LiteImplantQuiesceGate
import dev.maplesu.manager.workmode.ui.WorkModeSwitchSession

object Fixture {
    var context = Context()
    var boot: String? = "boot-1"
    var owner: UltraRuntimeClient.ManagerOwnerIdentity? = null
    var snapshotOwner: UltraRuntimeClient.ManagerOwnerIdentity? = null
    var modernAvailable = false
    var legacyAvailable = true
    var installed = "5.0.4"
    var modernError: String? = null
    var submitError: String? = null
    var submitUnknown = false
    var activateModern = true
    var state = "Running"
    var probeState = UltraEnvironmentProbe.State.Running
    var stateOk = true
    var verify = true
    var identityReadback = false
    var cachedIdentityReadback = false
    var moduleListOk = true
    var rootUid = 0
    var onInstall: (() -> Unit)? = null
    var kernelRequired = false
    var onCarrier: (() -> Unit)? = null
    var onKernelObserve: (() -> Unit)? = null
    var onKernelSigning: (() -> Unit)? = null
    var onKernelInstall: (() -> Unit)? = null
    var carrierPartition: String? = "boot_a"
    var kernelOutcome = com.maplesu.core.ui.util.FlashResult()
    val kernelOutcomes = java.util.ArrayDeque<com.maplesu.core.ui.util.FlashResult>()
    val kernelAttempts = mutableListOf<Pair<String, String>>()
    var kernelSnapshot = dev.maplesu.manager.installer.InstallerSnapshot()
    var kernelTaskState = "CANCELLED"
    var onKernelStatus: (() -> Unit)? = null
    var component: dev.maplesu.image.UltraInitBootProducer.Artifact? = null
    var rebootTask: String? = null
    var pairedCaptured: java.io.File? = null
    var onCall: ((String, UltraRuntimeClient) -> Unit)? = null
    var outcome = UltraEnvironmentInstaller.Outcome(true, "OK", verified = true)
    val calls = mutableListOf<String>()
    val clients = mutableListOf<Pair<String, UltraRuntimeClient>>()
    fun verifiedRecord(key: String = "fixture-credential-for-legacy") {
        val fingerprint = java.security.MessageDigest.getInstance("SHA-256").digest(key.toByteArray())
            .joinToString("") { "%02x".format(it.toInt() and 255) }
        context.getSharedPreferences("maplesu-ultra", 0).edit().putString("rootKey", key)
            .putString("keyVerifiedFor", fingerprint).putBoolean("keyVerified", true).commit()
    }
    fun reset() {
        context = Context(); boot = "boot-1"; modernAvailable = false; legacyAvailable = true; installed = "5.0.4"; modernError = null; submitError = null; submitUnknown = false; activateModern = true; owner = null; snapshotOwner = null; state = "Running"
        probeState = UltraEnvironmentProbe.State.Running; stateOk = true; kernelRequired = false
        verify = true; identityReadback = false; cachedIdentityReadback = false; moduleListOk = true; rootUid = 0; onInstall = null
        onCarrier = null; onCall = null; calls.clear(); clients.clear()
        onKernelObserve = null; onKernelSigning = null; onKernelInstall = null
        carrierPartition = "boot_a"; kernelOutcome = com.maplesu.core.ui.util.FlashResult()
        kernelOutcomes.clear(); kernelAttempts.clear(); kernelSnapshot = dev.maplesu.manager.installer.InstallerSnapshot()
        kernelTaskState = "CANCELLED"; onKernelStatus = null; component = null; rebootTask = null
        pairedCaptured = null
        outcome = UltraEnvironmentInstaller.Outcome(true, "OK", verified = true)
        ModeRuntime.activation = ModeActivation.Active(WorkMode.LITE)
        LiteImplantQuiesceGate.blocked = false; WorkModeSwitchSession.executing = false
        dev.maplesu.manager.runtime.HookRootExecutor.active = false
        verifiedRecord()
    }
}


data class NativeReceipt(val operation: String, val ok: Boolean = true, val sdkError: String = if(ok) "OK" else "ERR_MODULE_NO_BOOT",
 val sdkErrorCode: Int = if(ok) 0 else -19998, val fields: Map<String,String> = emptyMap(),val schemaVersion:Int=1,val bridgeVersion:Int=1,
 val backend:String=UltraRuntimeClient.BACKEND,val reason:String?=null,val operationCompleted:Boolean=false) {
 val code: String? get()=sdkError.takeIf{it!="OK"}
 val detail: String get()=reason.orEmpty()
 val succeeded get()=ok&&sdkError=="OK"&&sdkErrorCode==0
 val pendingApply get()=false
 fun string(key:String)=fields[key]
 fun array(key:String):List<Any>?=if(key=="modules"&&succeeded) emptyList() else null
}
class UltraRuntimeClient private constructor(private val legacy: UltraLegacyCredential?) {
 constructor():this(null)
 companion object { const val BACKEND="maplesu_ultra" }
 data class ManagerOwnerIdentity(val fullUid:Int,val epoch:Long,val hostInstance:String)
 data class ManagerOwnerIdentityResult(val receipt:NativeReceipt,val identity:ManagerOwnerIdentity?)
 internal val legacyCredentialFingerprint get()=legacy?.fingerprint
 internal fun withLegacyCredential(record:UltraLegacyCredential)=UltraRuntimeClient(record)
 fun scoped(current:()->Boolean)=UltraRuntimeClient(legacy)
 fun queryManagerOwnerIdentity():ManagerOwnerIdentityResult {
  Fixture.calls += "owner"; Fixture.clients += "owner" to this; Fixture.onCall?.invoke("owner",this)
  return ManagerOwnerIdentityResult(NativeReceipt("query_manager_owner_identity",Fixture.modernAvailable),Fixture.owner.takeIf{Fixture.modernAvailable})
 }
 fun authorized()=if(legacy!=null)Fixture.legacyAvailable else Fixture.modernAvailable
 private fun read(op:String,fields:Map<String,String>,local:Boolean=false):NativeReceipt {
  Fixture.calls += op; Fixture.clients += op to this; Fixture.onCall?.invoke(op,this)
  if(!local&&legacy==null&&Fixture.modernError!=null)return NativeReceipt(op,false,Fixture.modernError!!,-1005)
  return NativeReceipt(op,local||authorized(),fields=fields)
 }
 fun environmentState()=read("get_maplesu_environment_state",mapOf("state" to Fixture.state))
 fun installedEnvironmentVersion()=read("get_installed_maplesu_environment_version",mapOf("version" to if(Fixture.modernAvailable) "5.2.1" else Fixture.installed))
 fun sdkVersion()=read("get_sdk_version",mapOf("version" to "5.2.1"),true)
 fun runRootCommand(script:String)=read("run_root_cmd",mapOf("result" to "0"))
 fun moduleList()=read("get_all_modules_list",emptyMap())
 fun decodeText(value:String?)=value
 fun installEnvironment(mode:String,arg:String):NativeReceipt {
  Fixture.calls += "install"; Fixture.clients += "install" to this; Fixture.onInstall?.invoke()
  if(!authorized())return NativeReceipt("install_maplesu_environment",false)
  Fixture.submitError?.let { return NativeReceipt("install_maplesu_environment",false,it,-23,operationCompleted=Fixture.submitUnknown) }
  if(Fixture.activateModern) {
   Fixture.modernAvailable=true; Fixture.owner=ManagerOwnerIdentity(10498,12,"new-host"); Fixture.snapshotOwner=Fixture.owner
  }
  return NativeReceipt("install_maplesu_environment")
 }
}
object UltraSdkCredentials {
 fun captureOwnerMarker(context:Context):()->Boolean {
  val boot=Fixture.boot; val activation=ModeRuntime.activation
  val removal=UltraRootKeyStore.captureOwnerMarker(context)
  return {!Thread.currentThread().isInterrupted&&boot!=null&&Fixture.boot==boot&&ModeRuntime.activation===activation&&removal()}
 }
 fun client(context:Context)=UltraRuntimeClient()
 fun client(context:Context,current:()->Boolean)=client(context).scoped(current)
}
object UltraEnvironmentProbe {
 enum class State{Unknown,Running,Fault,NotInstalled}
 data class Snapshot(val managerOwnerIdentity:UltraRuntimeClient.ManagerOwnerIdentity?)
 fun refresh(context:Context,force:Boolean=false):State {
  Fixture.calls += "refresh"
  Fixture.snapshotOwner=Fixture.owner.takeIf{Fixture.modernAvailable}
  return Fixture.probeState
 }
 fun observeFresh(context:Context):Snapshot {refresh(context,true);return currentSnapshot(context)}
 fun currentSnapshot(context:Context=Fixture.context)=Snapshot(Fixture.snapshotOwner)
 fun isKernelRootVerified(context:Context)=false
 fun invalidateAvailability(){}
}
object UltraEnvironmentAutoSetup{fun currentBootId()=Fixture.boot}
object UltraIdleEnvironmentRecovery{fun submittedThisBoot(context:Context)=false}
object UltraSdkBuild{const val BUILD_ID="maplesu-ultra-5.2.1-fixture";val HELPER_SHA256="a".repeat(64);const val APP_VERSION="5.2.1"}
enum class Source{Readback,Unknown}
data class InstalledIdentity(val helperSha256:String?=null,val helperPath:String?=null,val helperSize:Long?=null,val buildId:String?=null,val bootId:String?=null,val source:Source=Source.Unknown){
 val known get()=source==Source.Readback&&(helperSha256!=null||buildId!=null)
 companion object{fun unknown()=InstalledIdentity()}
}
data class IdentityVerification(val verified:Boolean,val reason:String?=null,val buildId:String?=null){companion object{fun passed(build:String?)=IdentityVerification(true,null,build)}}
data class IdentityObservation(val identity:InstalledIdentity,val verification:IdentityVerification,val readbackFailure:String?=null)
object UltraInstalledIdentityProbe{
 fun readAndVerify(context:Context,client:UltraRuntimeClient):IdentityObservation {
  Fixture.calls += "verify"; Fixture.clients += "verify" to client; Fixture.onCall?.invoke("verify",client)
  val verified=Fixture.verify&&Fixture.modernAvailable&&client.legacyCredentialFingerprint==null
  val identity=if(verified)InstalledIdentity("a".repeat(64),"/data/fixture/init",12,UltraSdkBuild.BUILD_ID,Fixture.boot,Source.Readback)else InstalledIdentity.unknown()
  return IdentityObservation(identity,IdentityVerification(verified,if(verified)null else "CURRENT_IDENTITY_UNREADABLE",identity.buildId))
 }
 fun persist(context:Context,identity:InstalledIdentity):Boolean{Fixture.calls += "persist";return true}
 fun read(context:Context,client:UltraRuntimeClient,force:Boolean=false):InstalledIdentity {
  Fixture.calls += "helper"; Fixture.clients += "helper" to client; Fixture.onCall?.invoke("helper",client)
  return if(Fixture.identityReadback||(!force&&Fixture.cachedIdentityReadback))InstalledIdentity("a".repeat(64),"/data/fixture/init",12,UltraSdkBuild.BUILD_ID,Fixture.boot,Source.Readback)
   else InstalledIdentity.unknown()
 }
 fun invalidate(){}
 fun bundledBuildId()=UltraSdkBuild.BUILD_ID
 fun bundledHelperSha256()=UltraSdkBuild.HELPER_SHA256
 fun persistedAppVersion(context:Context)="5.2.1"
 fun installedHelperPath():String?=null
 fun normalizeSha(value:String?)=value?.trim()?.lowercase()?.takeIf{it.matches(Regex("[0-9a-f]{64}"))}
}
internal val environmentUpgradeTransactionLock=java.util.concurrent.locks.ReentrantLock()
internal fun <T> environmentActionOnWorker(block:()->T):T=block()
object UltraAuthorization{class Scope(val client:UltraRuntimeClient,val current:()->Boolean,val cacheCurrent:()->Boolean)}
object UltraSelfWhitelist{
 data class Result(val attempted:Boolean,val changed:Boolean,val verified:Boolean,val uidBound:Boolean,val active:Boolean,val failure:String?){val succeeded get()=verified&&active; val summary get()=failure?:"OK"}
 fun onEnvironmentInstalled(context:Context,client:UltraRuntimeClient,current:()->Boolean):Result {
  Fixture.calls += "whitelist";Fixture.clients += "whitelist" to client
  val ok=Fixture.modernAvailable&&client.legacyCredentialFingerprint==null&&current()
  return Result(true,false,ok,true,ok,if(ok)null else "MODERN_AUTH_UNAVAILABLE")
 }
}
class UltraSuChannel{fun rootUid()=Fixture.rootUid}
object UltraSdkSession{
 fun bootstrap(context:Context,boot:String){}
 fun current(context:Context):String?=null
 fun ensure(context:Context,session:String,current:()->Boolean){}
}
object UltraPolicyBackendDeployment{
 fun prepare(context:Context,client:UltraRuntimeClient):String?{
  Fixture.calls += "prepare";Fixture.clients += "prepare" to client
  return if(client.authorized())null else "ERR_MODULE_NO_BOOT"
 }
}
fun receiptErrorName(ok:Boolean,error:String)=error
