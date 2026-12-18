"""Replay Manager Profile/Policy entry and control transactions with explicit IPC fixtures."""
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
spec = importlib.util.spec_from_file_location("scope_test", ROOT / "scripts/tests/test-root-router-client-scope.py")
shared = importlib.util.module_from_spec(spec)
spec.loader.exec_module(shared)
block = shared.block

FIXTURES = {
"Android.kt": r'''package android.content
import java.io.File
import dev.maplesu.manager.runtime.authorization.EntryFixture
class ApplicationInfo(val uid:Int=10123,val sourceDir:String="/fixture/manager.apk")
class PackageManager {
 fun getPackagesForUid(uid:Int):Array<String>?=EntryFixture.identities[uid]?.members?.keys?.toTypedArray()
 fun getApplicationInfo(name:String,flags:Int)=ApplicationInfo(EntryFixture.identities.values.first {name in it.members}.uid)
}
class Context {
 val applicationContext get()=this
 val packageName="dev.maplesu.manager"
 val applicationInfo=ApplicationInfo()
 val packageManager=PackageManager()
 val filesDir=File(System.getProperty("java.io.tmpdir"),"entry-app/files").apply {mkdirs()}
 val noBackupFilesDir=File(filesDir,"noBackup")
 val dataDir=File(filesDir,"protected").apply {mkdirs()}
 val contentResolver=Any()
 fun createDeviceProtectedStorageContext()=this
}
''',
"OS.kt": r'''package android.os
object Process {@JvmStatic fun myUid()=10123}
object SystemClock {fun elapsedRealtime()=System.nanoTime()/1000000}
class Bundle {
 private val values=linkedMapOf<String,Any>()
 fun putInt(key:String,value:Int){values[key]=value}
 fun putLong(key:String,value:Long){values[key]=value}
 fun putBoolean(key:String,value:Boolean){values[key]=value}
 fun getInt(key:String,default:Int)=values[key] as? Int ?: default
 fun getBoolean(key:String,default:Boolean)=values[key] as? Boolean ?: default
 fun containsKey(key:String)=key in values
}
''',
"Uri.kt":"package android.net\nclass Uri {companion object {fun parse(s:String)=Uri()}}\n",
"Log.kt":"package android.util\nobject Log {fun w(t:String,s:String)=0;fun i(t:String,s:String)=0}\n",
"Serde.kt":"package kotlinx.serialization\nannotation class Serializable\n",
"Mode.kt":r'''package dev.maplesu.manager.workmode
enum class WorkMode {LITE,KSU}
object ModeRuntime {var active:WorkMode?=WorkMode.LITE;var activation=Any()}
''',
"Provider.kt":r'''package com.maplesu.core.ui.util
import android.os.Bundle
import dev.maplesu.manager.runtime.authorization.EntryFixture
object ProviderCall {
 fun call(resolver:Any,uri:android.net.Uri,method:String,arg:String?,extras:Bundle):Bundle? {
  EntryFixture.calls+="drain:"+extras.getInt("uid",-1)
  return if(EntryFixture.drainUnknown) null else Bundle().apply {
   putInt("killed",1);putInt("pendingCount",if(EntryFixture.drainPending)1 else 0)
   putBoolean("pending",EntryFixture.drainPending)
  }
 }
}
''',
"Jailbreak.kt":r'''package dev.maplesu.manager.jailbreak
import android.content.Context
import dev.maplesu.manager.runtime.authorization.EntryFixture
object JailbreakRequest {const val BACKEND_HOOK="HOOK"}
data class JailbreakStatus(val rootBackend:String="HOOK",val stage:String="READY",val suGate:String="ARMED",
 val attemptId:String?="attempt",val bootId:String?="boot") {
 companion object {const val STAGE_DAEMON_READY="READY";fun read(c:Context)=EntryFixture.hookStatus}
}
fun carrierBindsAttempt(s:JailbreakStatus)=true
''',
"Runtime.kt":r'''package dev.maplesu.manager.runtime
import android.content.Context
import java.io.File
import dev.maplesu.manager.runtime.authorization.*
object HookRootExecutor {fun production(c:Context)=this;fun available()=EntryFixture.hook}
object NativeSu {
 const val FALLBACK_NAME="fixture-su"
 data class Result(val code:Int,val out:String)
 fun executeScript(gate:SuGate.Gate,command:String,file:File)=Result(0,EntryFixture.tool(command,"hook"))
}
object DirectRoot {
 data class Result(val code:Int,val output:String)
 fun run(c:Context,command:String)=Result(0,EntryFixture.tool(command,"direct"))
}
object SuGate {
 const val ARMED="ARMED"
 data class Gate(val armed:Boolean=false,val attempt:String?=null,val bootId:String?=null){companion object {val UNAVAILABLE_GATE=Gate()}}
 fun read(c:Context,attempt:String?,boot:String?)=Gate(EntryFixture.hook&&EntryFixture.hookArmed,attempt,boot)
}
object JailbreakGrantStore {fun grantedUids(c:Context)=emptySet<Int>()}
object SuAuditLog {fun file(c:Context)=File(c.filesDir,"audit")}
object NativeSuAdmission {fun update(c:Context,s:AuthorizationSnapshot?)=Unit}
object RuntimeDeployment {fun start(c:Context){EntryFixture.calls+="hook-publish"}}
enum class State {WIRED,DELIVERED,ABSENT}
fun stateFor(c:Context,name:String,allow:Boolean)=State.WIRED
object SuDelivery {
 data class Result(val ok:Boolean=true,val detail:String="fixture")
 fun deliver(c:Context,p:String)=Result()
 fun withdraw(c:Context,p:String)=Result()
}
object SuPathWiring {
 enum class Reason {NO_CANDIDATES,NO_PATCHABLE,OTHER}
 data class Result(val ok:Boolean=true,val detail:String="fixture",val reason:Reason=Reason.OTHER)
 fun ensureRunning(c:Context,p:String)=Unit
 fun wire(c:Context,p:String)=Result()
 fun hasNoNativeLibraries(c:Context,p:String)=false
 fun injectPath(c:Context,p:String)=Result()
}
object SuPublication {fun publish(c:Context)=true}
''',
"OwnerMarker.kt":r'''package dev.maplesu.manager.modules
import android.content.Context
import dev.maplesu.manager.runtime.authorization.EntryFixture
object UltraRootKeyStore {
 fun captureOwnerMarker(c:Context):()->Boolean { val generation=EntryFixture.installGeneration; return { EntryFixture.installGeneration==generation } }
}
''',
"Sdk.kt":r'''package dev.maplesu.manager.runtime.ultra
import android.content.Context
import dev.maplesu.manager.runtime.authorization.*
import dev.maplesu.manager.workmode.*
import org.json.JSONObject
class NativeReceipt(val succeeded:Boolean=true,val sdkError:String="OK",val sdkErrorCode:Int=0,
 val raw:String="fixture-receipt",val data:JSONObject=JSONObject()) {
 fun string(name:String):String?=data.opt(name) as? String
 fun obj(name:String)=data.optJSONObject(name)
}
data class SuUidProfile(val uid:Int,val allow:Boolean,val packageName:String)
class UltraRuntimeClient(val scopeId:Int=0) {
 data class ManagerOwnerIdentity(val fullUid:Int,val epoch:Long,val digest:String)
 data class SuUidProfilesSnapshot(val receipt:NativeReceipt,val profiles:List<SuUidProfile>){val ok get()=receipt.succeeded}
 fun runRootCommand(command:String):NativeReceipt {
  val output=EntryFixture.tool(command,"sdk:$scopeId")
  if(EntryFixture.rootUnknown)return NativeReceipt(false,"FIXTURE_ROOT_UNKNOWN",-19001,
   data=JSONObject().put("result",output))
  val nonce=Regex("MAPLESU_ROOT_EXIT:([A-Za-z0-9-]+):%s").find(command)?.groupValues?.get(1)
   ?: error("Missing production SDK shell receipt")
  return NativeReceipt(data=JSONObject().put("result",output+"\nMAPLESU_ROOT_EXIT:"+nonce+":0\n"))
 }
 fun decodeText(value:String?)=value
 fun suUidProfiles():SuUidProfilesSnapshot {
  EntryFixture.calls+="uid-read:$scopeId"
  if(EntryFixture.uidReadFail)return SuUidProfilesSnapshot(NativeReceipt(false,"FIXTURE_UID_READ_ERR",-19002),emptyList())
  return SuUidProfilesSnapshot(NativeReceipt(),EntryFixture.uidProfiles.values.toList())
 }
}
class UltraBootSdkSession(val bootId:String="boot")
object UltraEnvironmentAutoSetup { fun currentBootId():String?="boot" }
object UltraSdkSession {
 fun captureOwnerMarker(c:Context):()->Boolean { val generation=EntryFixture.installGeneration; return { EntryFixture.installGeneration==generation } }
 fun current(c:Context)=if(EntryFixture.bootSession)UltraBootSdkSession()else null
 fun client(c:Context,s:UltraBootSdkSession?)=UltraRuntimeClient(900)
}
internal object UltraSdkCredentials {
 fun hookWithoutSdk(c:Context)=EntryFixture.hook&&!EntryFixture.bootSession
 fun suspended(c:Context)=EntryFixture.suspended
}
object UltraEnvironmentProbe {
 data class Snapshot(val managerOwnerIdentity:UltraRuntimeClient.ManagerOwnerIdentity?)
 fun currentSnapshot(c:Context):Snapshot {EntryFixture.probeReads++;return Snapshot(EntryFixture.cachedOwner)}
 fun usesUltraBackend(c:Context)=ModeRuntime.active==WorkMode.LITE && !EntryFixture.suspended && !EntryFixture.hook
}
object UltraAuthorization {
 class Scope(val client:UltraRuntimeClient,val current:()->Boolean,val cacheCurrent:()->Boolean)
 data class Preparation(val blockedCode:String?=null,val diagnosticSummary:String="DIRECT_SDK")
 data class Attempt(val decisionCommitted:Boolean=false,val pendingApply:Boolean=false,val commitUnknown:Boolean=true,
  val error:String?="SU_UID_COMMIT_UNCONFIRMED",val diagnosticSummary:String="fixture-sync-without-durable") {val succeeded get()=decisionCommitted&&!pendingApply&&!commitUnknown}
 fun captureScope(c:Context):Scope? {
  if(EntryFixture.invalidateDuringResolve)ModeRuntime.activation=Any()
  if(EntryFixture.captureNull)return null
  val activation=ModeRuntime.activation;val generation=EntryFixture.installGeneration
  val current={ModeRuntime.activation===activation && EntryFixture.installGeneration==generation && !Thread.currentThread().isInterrupted}
  val client=UltraRuntimeClient(++EntryFixture.scopeCaptures)
  return Scope(client,current,current)
 }
 fun captureOwnerScope(c:Context,identity:UltraRuntimeClient.ManagerOwnerIdentity,current:()->Boolean)=captureScope(c)
 fun isActive(c:Context)=ModeRuntime.active==WorkMode.LITE && !EntryFixture.suspended && !EntryFixture.hook
 fun isLoaded()=true
 fun isGranted(uid:Int)=EntryFixture.uidProfiles[uid]?.allow==true
 fun uidProfiles()=EntryFixture.uidProfiles.toMap()
 fun refresh(c:Context)=true
 fun refresh(s:Scope)=true
 fun grantedPackages()=EntryFixture.uidProfiles.values.filter {it.allow}.map {it.packageName}.toSet()
 fun prepareExplicitMutation(c:Context):Preparation {
  if(EntryFixture.invalidateDuringPrepare)ModeRuntime.activation=Any()
  return Preparation(if(EntryFixture.suspended)"SU_AUTH_BLOCKED:SUSPENDED"else null)
 }
 fun setUidGrantedExplicit(c:Context,uid:Int,p:String,allow:Boolean):Attempt {
  EntryFixture.calls+="legacy-sync:$uid:$allow"
  return Attempt()
 }
}
class UltraSuChannel {var lastFailure:String?=null;fun rootUid():Int? {EntryFixture.calls+="entry-read";return 0}}
''',
}

FIXTURES.update({
"AuthorityBoundary.kt":r'''package dev.maplesu.manager.runtime.authorization
import android.content.Context
import dev.maplesu.manager.workmode.ModeRuntime
import dev.maplesu.manager.workmode.WorkMode
import dev.maplesu.manager.runtime.ultra.*
internal class AndroidApplicationIdentities(c:Context) {fun read(uid:Int)=EntryFixture.identities[uid]}
object SuperuserProfileWire {
 private val values=linkedMapOf<String,SuProfile>()
 fun encode(profile:SuProfile):String {
  val token="profile"+(values.size+1);values[token]=profile.frozen();return token
 }
 fun decode(token:String)=checkNotNull(values[token])
}
object SuperuserWire {
 private val values=linkedMapOf<String,AuthorizationSnapshot>()
 fun encode(snapshot:AuthorizationSnapshot):String {val token="snapshot"+(values.size+1);values[token]=snapshot;return token}
 fun decode(token:String)=values[token]
 fun encodePlan(p:SuperuserMigrationPlan):String?=error("Unrelated migration")
}
data class SuperuserJournal(val rev:Long=0,val uidRev:Map<String,Long> = emptyMap(),val tombs:List<SuperuserTomb> = emptyList(),
 val applied:List<SuperuserApplied> = emptyList(),val migrated:Map<String,Long> = emptyMap(),
 val unresolved:List<SuperuserUnresolved> = emptyList(),val pendingApplyRev:Long?=null,val profileRev:Map<String,Long> = emptyMap())
class SuperuserTransaction {data class Outcome(val ok:Boolean,val rev:Long,val pendingApply:Boolean,val detail:String="",val code:String?=null)}
object EntryFixture {
 const val UID=110124
 const val PKG="fixture.target"
 var hook=false;var hookArmed=true;var suspended=false;var captureNull=false;var bootSession=false;var scopeCaptures=0;var probeReads=0
 var hookStatus:dev.maplesu.manager.jailbreak.JailbreakStatus?=null
 var cachedOwner:UltraRuntimeClient.ManagerOwnerIdentity?=null
 var installGeneration=0
 var rootUnknown=false;var mirrorFails=false;var markUnknown=false;var markBadRevision=false
 var uidReadFail=false;var drainPending=false;var drainUnknown=false;var invalidateAfterDecision=false;var invalidateDuringPrepare=false
 var invalidateDuringResolve=false
 var snapshotAfterDecisionFails=false;var savedCount=0;var mirrorCount=0;var submitCount=0
 val calls=mutableListOf<String>();val uidProfiles=linkedMapOf<Int,SuUidProfile>();val identities=linkedMapOf<Int,ApplicationIdentity>()
 var state=AuthorizationSnapshot(true,emptyMap())
 fun identity(uid:Int=UID)=ApplicationIdentity(uid,PKG,listOf(PKG),setOf("ab".repeat(32)),1,1,"/fixture/target.apk")
 fun reset(){
  Thread.interrupted();ModeRuntime.active=WorkMode.LITE;ModeRuntime.activation=Any()
  hook=false;hookArmed=true;suspended=false;captureNull=false;bootSession=false;scopeCaptures=0;probeReads=0;hookStatus=null;cachedOwner=null;installGeneration=0
  rootUnknown=false;mirrorFails=false;markUnknown=false;markBadRevision=false;uidReadFail=false;drainPending=false;drainUnknown=false;invalidateAfterDecision=false;invalidateDuringPrepare=false
  invalidateDuringResolve=false;snapshotAfterDecisionFails=false;savedCount=0;mirrorCount=0;submitCount=0;calls.clear();uidProfiles.clear();identities.clear()
  identities[UID]=identity();state=AuthorizationSnapshot(true,emptyMap(),applied=listOf(SuperuserApplied("ULTRA",0,1,true)))
  SuperuserControl.clearPending(Context())
 }
 fun seed(profile:SuProfile=SuProfile.legacy(PKG,UID,true)) {
  val identity=identity();state=AuthorizationSnapshot(true,if(profile.allowSu)mapOf(UID to identity)else emptyMap(),rev=3,
   uidRev=if(profile.allowSu)mapOf(UID to 3L)else emptyMap(),
   profiles=mapOf(UID to StoredSuProfile(identity,profile)),profileRev=mapOf(UID to 3L),
   applied=listOf(SuperuserApplied("ULTRA",3,1,true)))
  uidProfiles[UID]=SuUidProfile(UID,profile.allowSu,PKG)
 }
 fun tool(command:String,route:String):String {
  val line=command.substringAfter(SuperuserControl.TOOL+" ","").substringBefore('\n')
  check(line.isNotEmpty()){command}
  val args=Regex("'([^']*)'").findAll(line).map {it.groupValues[1]}.toList().drop(2)
  val op=args.first();calls+="$route:$op";submitCount++
  if(op=="snapshot") {
   if(snapshotAfterDecisionFails&&savedCount>0)return "ERR SU_STORE_READ_FAILED fixture-snapshot-original"
   return "OK wire="+SuperuserWire.encode(state)
  }
  if(op=="has")return "OK "+ManagerSuperuserPolicy.decide(state,args[1].toInt(),identities[args[1].toInt()]).allowed
  if(op=="current-identities")return "OK identities="+SuperuserWire.encode(AuthorizationSnapshot(false,identities.toMap(),state.rev))
  if(op=="mark-applied") {
   if(markUnknown)return "ERR SU_TRANSPORT_UNAVAILABLE original-mark-unknown"
   val revision=args[2].toLong();val ok=args[3]=="1"
   state=state.copy(pendingApplyRev=if(ok)null else revision,applied=state.applied+SuperuserApplied(args[1],revision,1,ok))
   return "OK rev="+(if(markBadRevision)revision+1 else revision)+" pending="+(if(ok)0 else 1)
  }
  if(op=="save-profile"||op=="grant"||op=="revoke") {
   calls+="durable:$op";savedCount++
   val profile=if(op=="save-profile")SuperuserProfileWire.decode(args[1])else SuProfile.legacy(PKG,args[1].toInt(),op=="grant")
   val uid=profile.currentUid;val identity=checkNotNull(identities[uid]);val rev=state.rev+1
   state=state.copy(rev=rev,grants=if(profile.allowSu)state.grants+(uid to identity)else state.grants-uid,
    uidRev=if(profile.allowSu)state.uidRev+(uid to rev)else state.uidRev,
    tombs=if(profile.allowSu)state.tombs.filterNot {it.uid==uid}else state.tombs+SuperuserTomb(uid,profile.name,rev,1),
    profiles=state.profiles+(uid to StoredSuProfile(identity,profile)),profileRev=state.profileRev+(uid to rev),pendingApplyRev=rev)
   if(invalidateAfterDecision)ModeRuntime.activation=Any()
   return "OK rev=$rev pending=1"
  }
  if(op.startsWith("set-enabled:")) {
   if(invalidateAfterDecision)ModeRuntime.activation=Any()
   val enabled=op.substringAfter(':').toBooleanStrict();val rev=state.rev+1
   calls+="durable:set-enabled";savedCount++;state=state.copy(enabled=enabled,rev=rev,pendingApplyRev=rev)
   return "OK enabled=$enabled rev=$rev pending=1"
  }
  error("Unexpected fixture root operation $op")
 }
}
''',
"Mirror.kt":r'''package dev.maplesu.manager.workmode.superuser
import android.content.Context
import dev.maplesu.manager.runtime.authorization.*
import dev.maplesu.manager.runtime.ultra.*
object SuperuserMirrors {
 fun current(context:Context):SuperuserMirror=if(UltraAuthorization.isActive(context))forSdkScope(context,checkNotNull(UltraAuthorization.captureScope(context)))else mirror(context,null)
 fun forSdkScope(context:Context,scope:UltraAuthorization.Scope,targetUid:Int?=null):SuperuserMirror=mirror(context,scope,targetUid)
 private fun mirror(context:Context,scope:UltraAuthorization.Scope?,targetUid:Int?=null)=object:SuperuserMirror {
  override val backend=if(scope==null)"NORMAL" else "ULTRA"
  override fun apply(snapshot:AuthorizationSnapshot):MirrorOutcome {
   EntryFixture.mirrorCount++;EntryFixture.calls+="mirror:$backend:${scope?.client?.scopeId}:"+snapshot.rev
   check(EntryFixture.savedCount>0||EntryFixture.state.rev>0){"Mirror before durable decision"}
   if(scope!=null) {
    val identity=SuperuserControl.currentIdentities(context,scope)?:return MirrorOutcome.failure("fixture-identity-unavailable")
    if(identity.rev!=snapshot.rev)return MirrorOutcome.failure("fixture-revision-mismatch")
    for((uid,stored)in snapshot.profiles) {
     check(identity.matches(scope,snapshot.rev,uid,stored.profile.name,stored.profile.allowSu)){"Wrong identity scope"}
    }
   }
   if(EntryFixture.mirrorFails)return MirrorOutcome.failure("original-fixture-mirror-pending")
   if(scope?.current?.invoke()==false)return MirrorOutcome.failure("fixture-scope-changed")
   for((uid,stored)in snapshot.profiles.filter {targetUid==null||it.key==targetUid})EntryFixture.uidProfiles[uid]=SuUidProfile(uid,stored.profile.allowSu,stored.profile.name)
   return MirrorOutcome.success()
  }
 }
 fun ksuAllowlistedPackages(c:Context):Set<String>?=null
}
''',
})


FIXTURES["EntryTest.kt"] = r'''package dev.maplesu.manager.runtime.authorization
import android.content.Context
import com.maplesu.core.Natives
import dev.maplesu.manager.runtime.PageReadDeadline
import dev.maplesu.manager.runtime.ultra.*
import dev.maplesu.manager.workmode.*
import org.junit.Assert.*
import org.junit.Before
import org.junit.After
import org.junit.Test
import org.junit.Rule
import org.junit.rules.TestName
class ManagerAuthorityProfileEntryTest {
 private val context=Context()
 @get:Rule val testName=TestName()
 @Before fun reset()=EntryFixture.reset()
 @After fun trace(){println("TRACE "+testName.methodName+" "+EntryFixture.calls.joinToString(" | "));Thread.interrupted()}
 private fun profile(allow:Boolean=true)=Natives.Profile(EntryFixture.PKG,currentUid=EntryFixture.UID,allowSu=allow)
 private fun custom(allow:Boolean=true)=profile(allow).copy(rootUseDefault=false,rootTemplate="fixture-template",uid=2000,gid=2001,
  groups=listOf(1001,1002),capabilities=listOf(1,7,31),context="u:r:fixture_custom:s0",namespace=2,
  nonRootUseDefault=false,umountModules=false,flags=0)
 private fun save(p:Natives.Profile=profile())=ManagerAuthorizations.saveProfileDetailed(context,p)
 private fun savedOnce(result:Natives.ProfileWriteResult){
  assertTrue(result.toString(),result.decisionCommitted);assertEquals(1,EntryFixture.savedCount)
  assertEquals(1,EntryFixture.mirrorCount);assertNotNull(result.authorityRevision)
  val durable=EntryFixture.calls.indexOfFirst {it.startsWith("durable:")}
  val mirror=EntryFixture.calls.indexOfFirst {it.startsWith("mirror:")}
  assertTrue(EntryFixture.calls.toString(),durable>=0&&mirror>durable)
  assertFalse(EntryFixture.calls.toString(),EntryFixture.calls.any {it.startsWith("legacy-sync")})
 }
 @Test fun unknownCachedOwnerStillChoosesManagerAuthority(){
  assertTrue(ManagerAuthorizations.usesManagerAuthority(context));assertEquals(0,EntryFixture.probeReads)
 }
 @Test fun defaultGrantRunsDurableThenSdkMirrorOnce(){
  val result=save();savedOnce(result);assertTrue(result.toString(),result.succeeded)
  assertTrue(EntryFixture.calls.toString(),EntryFixture.calls.any {it.startsWith("sdk:")&&it.endsWith(":save-profile")})
  assertEquals("",EntryFixture.state.profileOf(EntryFixture.UID)?.profile?.context)
  assertEquals(profile(),ManagerAuthorizations.profileDetailed(context,EntryFixture.PKG,EntryFixture.UID).profile)
 }
 @Test fun fullCustomProfileUsesDurableAuthorityAndCompleteReadback(){
  val input=custom();val result=save(input);savedOnce(result);assertTrue(result.toString(),result.succeeded)
  assertEquals(ManagerSuProfiles.fromNative(input),EntryFixture.state.profileOf(EntryFixture.UID)?.profile)
  val read=ManagerAuthorizations.profileDetailed(context,input.name,input.currentUid)
  assertEquals(input,read.profile);assertTrue(read.toString(),read.deliveryConfirmed==true)
 }
 @Test fun revokeSavesDurableBeforeMirrorAndDrainsOnce(){
  EntryFixture.seed();val result=save(custom(false));savedOnce(result)
  assertTrue(result.toString(),result.succeeded);assertEquals(1,EntryFixture.calls.count {it.startsWith("drain:")})
  assertFalse(EntryFixture.state.profileOf(EntryFixture.UID)!!.profile.allowSu)
 }
 @Test fun sdkTransactionUsesOneScopeForCommitSnapshotIdentityAndMark(){
  EntryFixture.cachedOwner=UltraRuntimeClient.ManagerOwnerIdentity(10123,1,"fixture")
  val result=save();savedOnce(result)
  val ids=EntryFixture.calls.filter {it.startsWith("sdk:")}.map {it.split(':')[1]}.toSet()
  assertEquals(EntryFixture.calls.toString(),1,ids.size)
  assertTrue(EntryFixture.calls.toString(),EntryFixture.calls.any {it.startsWith("sdk:")&&it.endsWith(":current-identities")})
 }
 @Test fun pendingApplyReadAndExplicitRetryDoNotResaveDecision(){
  EntryFixture.mirrorFails=true;val p=custom();val first=save(p);savedOnce(first)
  assertTrue(first.pendingApply);assertFalse(first.commitUnknown);assertTrue(first.detail.contains("original-fixture-mirror-pending"))
  ManagerAuthorizations.profileDetailed(context,p.name,p.currentUid);assertEquals(1,EntryFixture.savedCount)
  EntryFixture.mirrorFails=false
  val retried=ManagerAuthorizations.retryProfileApplyDetailed(context,p,first)
  assertTrue(retried.toString(),retried.succeeded);assertEquals(1,EntryFixture.savedCount);assertEquals(2,EntryFixture.mirrorCount)
 }
 @Test fun unknownCommitKeepsOriginalReceiptAndNeverReplaysSave(){
  EntryFixture.rootUnknown=true;val p=profile();val first=save(p)
  assertFalse(first.decisionCommitted);assertTrue(first.toString(),first.commitUnknown);assertNull(first.authorityRevision)
  assertTrue(first.toString(),first.detail.contains("FIXTURE_ROOT_UNKNOWN"));assertEquals(1,EntryFixture.savedCount);assertEquals(0,EntryFixture.mirrorCount)
  val count=EntryFixture.submitCount;val retried=ManagerAuthorizations.retryProfileApplyDetailed(context,p,first)
  assertEquals(first.code,retried.code);assertEquals(count,EntryFixture.submitCount);assertEquals(1,EntryFixture.savedCount)
 }
 @Test fun markReceiptUnknownRetainsKnownDecisionWithoutCommitReplay(){
  EntryFixture.markUnknown=true;val p=profile();val first=save(p);savedOnce(first)
  assertTrue(first.pendingApply);assertFalse(first.commitUnknown);assertTrue(first.detail.contains("original-mark-unknown"))
  EntryFixture.markUnknown=false;val retry=ManagerAuthorizations.retryProfileApplyDetailed(context,p,first)
  assertTrue(retry.toString(),retry.succeeded);assertEquals(1,EntryFixture.savedCount)
 }
 @Test fun expiredDeadlineNeverSubmitsDurableOrMirror(){
  val result=PageReadDeadline.onWorker(System.nanoTime()-1){save()}
  assertFalse(result.decisionCommitted);assertFalse(result.commitUnknown);assertEquals(0,EntryFixture.savedCount);assertEquals(0,EntryFixture.mirrorCount)
  assertEquals("SU_AUTH_LOCK_DEADLINE_EXCEEDED",result.code)
 }
 @Test fun changedActivationAfterCommitDoesNotResubmitOrConfirmMirror(){
  EntryFixture.invalidateAfterDecision=true;val result=save()
  assertTrue(result.toString(),result.decisionCommitted);assertTrue(result.pendingApply);assertFalse(result.commitUnknown)
  assertEquals(1,EntryFixture.savedCount);assertEquals(0,EntryFixture.uidProfiles.size)
 }
 @Test fun prepareRetiresActivationBeforeSubmission(){
  EntryFixture.invalidateDuringPrepare=true;val result=save()
  assertFalse(result.decisionCommitted);assertFalse(result.commitUnknown);assertNull(result.authorityRevision)
  assertEquals(0,EntryFixture.savedCount);assertEquals(0,EntryFixture.submitCount)
 }
 @Test fun detailedProfileReadUsesOneScopeForAuthorityAndCurrentUidDelivery(){
  EntryFixture.seed(ManagerSuProfiles.fromNative(custom()));val read=ManagerAuthorizations.profileDetailed(context,EntryFixture.PKG,EntryFixture.UID)
  assertEquals(custom(),read.profile);assertTrue(read.toString(),read.deliveryConfirmed==true)
  val sdk=EntryFixture.calls.single {it.startsWith("sdk:")&&it.endsWith(":snapshot")}.split(':')[1]
  val uid=EntryFixture.calls.single {it.startsWith("uid-read:")}.split(':')[1]
  assertEquals(EntryFixture.calls.toString(),sdk,uid)
 }
 @Test fun profileReadRetainsCustomFieldsWhenCurrentUidReadFails(){
  EntryFixture.seed(ManagerSuProfiles.fromNative(custom()));EntryFixture.uidReadFail=true
  val read=ManagerAuthorizations.profileDetailed(context,EntryFixture.PKG,EntryFixture.UID)
  assertEquals(custom(),read.profile);assertFalse(read.deliveryConfirmed==true);assertEquals("FIXTURE_UID_READ_ERR",read.code)
 }
 @Test fun policyGrantRevokeAndCountShareDurableAuthority(){
  val policy=ManagerAuthorizations.policy(context);assertTrue(policy.isEnabled)
  policy.grant(EntryFixture.UID);assertEquals(1,EntryFixture.savedCount);assertEquals(1,policy.currentGrantCount());assertTrue(policy.hasCurrentGrant(EntryFixture.UID))
  policy.revoke(EntryFixture.UID);assertEquals(2,EntryFixture.savedCount);assertEquals(0,policy.currentGrantCount());assertFalse(policy.hasCurrentGrant(EntryFixture.UID))
  assertEquals(2,EntryFixture.mirrorCount)
 }
 @Test fun policyMasterSwitchWritesActualAuthority(){
  val policy=ManagerAuthorizations.policy(context);policy.setEnabled(false)
  assertFalse(EntryFixture.state.enabled);assertFalse(policy.isEnabled);assertEquals(1,EntryFixture.savedCount)
 }
 @Test fun normalModeKeepsDirectAuthoritySeparateFromSdk(){
  ModeRuntime.active=WorkMode.KSU;assertFalse(ManagerAuthorizations.usesManagerAuthority(context))
  val first=save();savedOnce(first);assertTrue(first.toString(),first.succeeded)
  assertFalse(EntryFixture.calls.toString(),EntryFixture.calls.any {it.startsWith("sdk:")||it.startsWith("legacy-sync:")})
  assertTrue(EntryFixture.calls.toString(),EntryFixture.calls.any {it=="direct:save-profile"})
 }
 @Test fun explicitHookWithoutSdkKeepsHookTransport(){
  EntryFixture.hook=true;EntryFixture.hookStatus=dev.maplesu.manager.jailbreak.JailbreakStatus()
  val result=save();savedOnce(result);assertTrue(result.toString(),result.succeeded)
  assertTrue(EntryFixture.calls.toString(),EntryFixture.calls.any {it=="hook:save-profile"});assertFalse(EntryFixture.calls.any {it.startsWith("sdk:")})
 }
 @Test fun hookWithoutArmedGateDoesNotUseDirectOrSdk(){
  EntryFixture.hook=true;EntryFixture.hookArmed=false;EntryFixture.hookStatus=dev.maplesu.manager.jailbreak.JailbreakStatus()
  val result=save();assertFalse(result.decisionCommitted);assertEquals(0,EntryFixture.submitCount);assertEquals(0,EntryFixture.savedCount)
 }
 @Test fun explicitSuspensionDoesNotFallbackToDirect(){
  EntryFixture.suspended=true;val result=save();assertFalse(result.decisionCommitted);assertEquals(0,EntryFixture.submitCount);assertEquals(0,EntryFixture.savedCount)
 }
 @Test fun missingPackageIdentityStopsBeforeAnyAuthorityMutation(){
  val input=profile().copy(name="fixture.other");val result=save(input)
  assertFalse(result.decisionCommitted);assertEquals("PROFILE_IDENTITY_MISMATCH",result.code);assertEquals(0,EntryFixture.savedCount);assertEquals(0,EntryFixture.mirrorCount)
 }
 @Test fun invalidCustomProfileStopsBeforeAuthoritySubmission(){
  val result=save(custom().copy(capabilities=listOf(64)))
  assertFalse(result.decisionCommitted);assertEquals("PROFILE_INVALID",result.code);assertEquals(0,EntryFixture.savedCount)
 }
 @Test fun drainUnknownRemainsPendingAfterKnownRevoke(){
  EntryFixture.seed();EntryFixture.drainUnknown=true;val result=save(profile(false));savedOnce(result)
  assertTrue(result.sessionDrainPending);assertTrue(result.pendingApply);assertFalse(result.commitUnknown)
 }
 private fun <T> queuedRetirement(action:()->T):T {
  val result=java.util.concurrent.atomic.AtomicReference<T>()
  val failed=java.util.concurrent.atomic.AtomicReference<Throwable>()
  val started=java.util.concurrent.CountDownLatch(1)
  superuserTransactionLock.lock()
  val worker=Thread {
   started.countDown()
   try {result.set(action())}catch(error:Throwable){failed.set(error)}
  }
  try {
   worker.start();assertTrue(started.await(2,java.util.concurrent.TimeUnit.SECONDS))
   val until=System.nanoTime()+2_000_000_000L
   while(!superuserTransactionLock.hasQueuedThread(worker)&&worker.isAlive&&System.nanoTime()<until)Thread.yield()
   assertTrue("Worker did not queue on real transaction lock",superuserTransactionLock.hasQueuedThread(worker))
   ModeRuntime.activation=Any()
  }finally{superuserTransactionLock.unlock()}
  worker.join(2000);assertFalse(worker.isAlive);failed.get()?.let {throw it}
  return result.get()
 }
 @Test fun deniedProfileRetiredWhileQueuedNeverCommitsOrDrains(){
  EntryFixture.cachedOwner=UltraRuntimeClient.ManagerOwnerIdentity(10123,1,"fixture")
  val result=queuedRetirement {save(profile(false))}
  assertFalse(result.decisionCommitted);assertFalse(result.commitUnknown);assertNull(result.authorityRevision)
  assertEquals(0,EntryFixture.savedCount);assertEquals(0,EntryFixture.submitCount);assertFalse(EntryFixture.calls.any {it.startsWith("drain:")})
 }
 @Test fun policyGrantRetiredWhileQueuedNeverCommits(){
  EntryFixture.cachedOwner=UltraRuntimeClient.ManagerOwnerIdentity(10123,1,"fixture")
  val thrown=queuedRetirement {runCatching {ManagerAuthorizations.policy(context).grant(EntryFixture.UID)}.exceptionOrNull()}
  assertNotNull(thrown);assertEquals(0,EntryFixture.savedCount);assertEquals(0,EntryFixture.submitCount)
 }
 @Test fun policyRevokeRetiredWhileQueuedNeverCommitsOrDrains(){
  EntryFixture.cachedOwner=UltraRuntimeClient.ManagerOwnerIdentity(10123,1,"fixture")
  val thrown=queuedRetirement {runCatching {ManagerAuthorizations.policy(context).revoke(EntryFixture.UID)}.exceptionOrNull()}
  assertNotNull(thrown);assertEquals(0,EntryFixture.savedCount);assertEquals(0,EntryFixture.submitCount)
  assertFalse(EntryFixture.calls.any {it.startsWith("drain:")})
 }
 @Test fun deniedProfileRetiredAfterDurableKeepsDecisionAndSkipsDrain(){
  EntryFixture.invalidateAfterDecision=true;val result=save(profile(false))
  assertTrue(result.toString(),result.decisionCommitted);assertTrue(result.pendingApply);assertTrue(result.sessionDrainPending)
  assertFalse(result.commitUnknown);assertEquals(1L,result.authorityRevision);assertEquals(1,EntryFixture.savedCount)
  assertFalse(EntryFixture.calls.any {it.startsWith("drain:")})
 }
 @Test fun policyRevokeRetiredAfterDurableNeverDrainsNewActivation(){
  EntryFixture.invalidateAfterDecision=true
  val thrown=runCatching {ManagerAuthorizations.policy(context).revoke(EntryFixture.UID)}.exceptionOrNull()
  assertNotNull(thrown);assertEquals(1,EntryFixture.savedCount);assertFalse(EntryFixture.calls.any {it.startsWith("drain:")})
 }
 @Test fun disabledAuthorityRetiredAfterDurableSkipsNewSnapshotAndDrain(){
  EntryFixture.invalidateAfterDecision=true
  val result=SuperuserControl.setEnabled(context,false)
  assertTrue(result.toString(),result.ok);assertTrue(result.pendingApply);assertTrue(result.sessionDrainPending)
  assertEquals(1,EntryFixture.savedCount);assertEquals(1,EntryFixture.submitCount)
  assertFalse(EntryFixture.calls.any {it.startsWith("drain:")})
 }
 @Test fun profileResolveRetirementNeverCommitsNewActivation(){
  EntryFixture.invalidateDuringResolve=true
  val result=save();assertFalse(result.decisionCommitted);assertFalse(result.commitUnknown)
  assertEquals(0,EntryFixture.savedCount);assertEquals(0,EntryFixture.submitCount)
 }
 @Test fun policyResolveRetirementNeverCommitsNewActivation(){
  EntryFixture.invalidateDuringResolve=true
  val thrown=runCatching {ManagerAuthorizations.policy(context).grant(EntryFixture.UID)}.exceptionOrNull()
  assertNotNull(thrown);assertEquals(0,EntryFixture.savedCount);assertEquals(0,EntryFixture.submitCount)
 }
 @Test fun shellProfileUsesCompleteDurableAuthority(){
  EntryFixture.identities[2000]=EntryFixture.identity(2000)
  val input=custom().copy(currentUid=2000)
  val result=save(input);savedOnce(result);assertTrue(result.toString(),result.succeeded)
  assertEquals(input,ManagerAuthorizations.profileDetailed(context,input.name,2000).profile)
 }
 @Test fun systemProfileUsesCompleteDurableAuthority(){
  EntryFixture.identities[1000]=EntryFixture.identity(1000)
  val input=custom().copy(currentUid=1000)
  val result=save(input);savedOnce(result);assertTrue(result.toString(),result.succeeded)
  assertEquals(input,ManagerAuthorizations.profileDetailed(context,input.name,1000).profile)
 }
 @Test fun sharedSystemIdentityRetainsAllMembersAcrossSaveAndRead(){
  val first=ApplicationIdentity.Installation("fixture.system.a",setOf("ab".repeat(32)),1,1,"/fixture/a.apk")
  val second=ApplicationIdentity.Installation("fixture.system.b",setOf("cd".repeat(32)),1,1,"/fixture/b.apk")
  EntryFixture.identities[1000]=ApplicationIdentity(1000,listOf(first,second))
  val input=custom().copy(name="fixture.system.b",currentUid=1000)
  val result=save(input);savedOnce(result);assertTrue(result.toString(),result.succeeded)
  assertEquals(setOf("fixture.system.a","fixture.system.b"),EntryFixture.state.profileOf(1000)?.identity?.members?.keys)
  assertEquals(input,ManagerAuthorizations.profileDetailed(context,input.name,1000).profile)
 }

 @Test fun sdkPreparationReusesCapturedScopeWithoutSecondClient(){
  val result=save();savedOnce(result);assertTrue(result.toString(),result.succeeded)
  assertEquals("prepare must reuse transaction SDK scope",1,EntryFixture.scopeCaptures)
 }
 @Test fun hookPreparationCreatesNoSdkScope(){
  EntryFixture.hook=true;EntryFixture.hookStatus=dev.maplesu.manager.jailbreak.JailbreakStatus()
  val result=save();savedOnce(result);assertTrue(result.toString(),result.succeeded)
  assertEquals("hook prepare must not create an SDK client",0,EntryFixture.scopeCaptures)
 }

}
'''


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--manager-source", type=Path)
    parser.add_argument("--control-source", type=Path)
    parser.add_argument("--authorization-source", type=Path)
    args = parser.parse_args()
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=False)
    source = out / "sources"
    source.mkdir()
    temporary = out / "tmp"
    temporary.mkdir()
    os.environ.update(TEMP=str(temporary), TMP=str(temporary), TMPDIR=str(temporary))
    runtime = ROOT / "manager/src/main/java/dev/maplesu/manager/runtime"
    auth = runtime / "authorization"
    hashes, actual = {}, []

    def read(path):
        data = path.read_bytes()
        hashes[str(path)] = hashlib.sha256(data).hexdigest()
        return data.decode("utf-8-sig").replace("\r\n", "\n")

    def emit(name, text):
        path = source / name
        path.write_text(text, encoding="utf-8", newline="\n")
        actual.append(path)
        return path

    for name, path in (("ManagerAuthorizations.kt", args.manager_source or auth / "ManagerAuthorizations.kt"),
                       ("SuperuserControl.kt", args.control_source or auth / "SuperuserControl.kt")):
        emit(name, read(path))
    for name in ("ManagerSuProfiles.kt", "ManagerSuperuserPolicy.kt", "DirectPolicy.kt", "RootToolOutcome.kt", "SuperuserMigration.kt", "SuperuserEnabledOperation.kt"):
        emit(name, read(auth / name))
    identity = emit("ApplicationIdentity.java", read(auth / "ApplicationIdentity.java"))
    profile = read(auth / "SuProfile.kt")
    emit("SuProfile.kt", profile[:profile.index("object SuperuserProfileWire")].replace("import kotlinx.serialization.json.Json\n", ""))
    for name in ("BoundedPageRead.kt", "AuthorizationTransactionLock.kt", "UltraRootCommandReceipt.kt"):
        emit(name, read(runtime / name))
    router = read(runtime / "RootExecutionRouter.kt")
    start = router.index("data class UltraRootCommandResult(")
    emit("RootResult.kt", "package dev.maplesu.manager.runtime\n" + router[start:router.index("fun interface UltraRootCommandRunner", start)])
    native = read(ROOT / "manager/src/main/java/com/maplesu/core/Natives.kt")
    profile_start = native.index("    data class Profile(")
    profile_end = native.index(") : Parcelable {", profile_start)
    profile_decl = native[profile_start:profile_end] + ")"
    emit("Natives.kt", """package com.maplesu.core
import dev.maplesu.manager.workmode.*
object Natives {
 const val ROOT_UID=0;const val ROOT_GID=0;const val FLAG_KSU_NO_NEW_PRIVS=1L
 enum class Namespace {INHERITED}
 object NativesFacade {fun kernelDomainForProfile()=if(ModeRuntime.active==WorkMode.KSU)"u:r:ksu:s0" else ""}
""" + profile_decl + "\n" + native[native.index("    internal data class ProfileReadResult("):native.index("    internal fun getAppProfileFresh(")] + "\n" + block(native,"internal data class ProfileWriteResult(") + "\n}\n")
    transaction = read(auth / "SuperuserTransaction.kt")
    emit("MirrorTypes.kt", "package dev.maplesu.manager.runtime.authorization\n" + "\n".join(block(transaction, token) for token in
        ("interface SuperuserMirror", "data class MirrorOutcome(", "object NoSuperuserMirror")))
    authorization = read(args.authorization_source or runtime / "ultra/UltraAuthorization.kt")
    preparation = read(runtime / "ultra/UltraAuthorizationAttempt.kt")
    sdk = FIXTURES["Sdk.kt"]
    fixture_prepare = block(sdk, "fun prepareExplicitMutation(c:Context)")
    sdk = sdk.replace(fixture_prepare, "internal " + block(authorization, "fun prepareExplicitMutation(context: Context):") + "\ninternal " +
        block(authorization, "fun prepareExplicitMutation(context: Context, scope:") + "\n" +         "private fun controlBlockedReason(context:Context):String? {\n" +         " if(EntryFixture.invalidateDuringPrepare)ModeRuntime.activation=Any()\n" +         " return if(EntryFixture.suspended) \"SU_AUTH_BLOCKED:SUSPENDED\" else null\n}\n")
    sdk += "\ninternal class UltraAuthorizationAttempt {\n" + block(preparation, "data class Preparation(") + "\n}\ninternal fun suAuthLogCode(value:String)=value\n"
    for name, content in FIXTURES.items():
        emit(name, sdk if name == "Sdk.kt" else content)
    deps = [cached_jar(*item) for item in (("org.jetbrains.kotlin", "kotlin-stdlib", "2.4.20"),
        ("org.jetbrains", "annotations", "13.0"), ("org.jetbrains.kotlinx", "kotlinx-coroutines-core-jvm", "1.11.0"),
        ("org.json", "json", "20240303"), ("junit", "junit", "4.13.2"), ("org.hamcrest", "hamcrest-core", "1.3"))]
    compiler = cached_jar("org.jetbrains.kotlin", "kotlin-compiler-embeddable", "2.4.20")
    classes = out / "classes"
    classes.mkdir()
    cp = os.pathsep.join(map(str, (classes, *deps)))
    commands = [("kotlin", [jdk_tool(), "-Xmx256m", "-Djava.io.tmpdir=" + str(temporary), "-cp", os.pathsep.join(map(str, (compiler, *deps))),
        "org.jetbrains.kotlin.cli.jvm.K2JVMCompiler", "-no-stdlib", "-no-reflect", "-nowarn", "-jvm-target", "17",
        "-classpath", cp, "-d", classes, *actual]),
        ("javac", [jdk_tool("javac"), "-J-Xmx128m", "-J-Djava.io.tmpdir=" + str(temporary), "-encoding", "UTF-8", "-cp", cp, "-d", classes, identity]),
        ("junit", [jdk_tool(), "-Xmx128m", "-Djava.io.tmpdir=" + str(temporary), "-cp", cp, "org.junit.runner.JUnitCore",
                   "dev.maplesu.manager.runtime.authorization.ManagerAuthorityProfileEntryTest"])]
    steps = []
    output = ""
    for label, command in commands:
        command = list(map(str, command))
        result = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
        output = result.stdout + result.stderr
        (out / (label + ".log")).write_text(output, encoding="utf-8")
        steps.append(dict(label=label, command=command, exitCode=result.returncode))
        print(label, result.returncode, output, flush=True)
        if result.returncode:
            break
    unchanged = all(hashlib.sha256(Path(path).read_bytes()).hexdigest() == digest for path, digest in hashes.items())
    count = re.search(r"OK \((\d+) tests?\)", output)
    failed = re.search(r"Tests run: (\d+),\s+Failures: (\d+)", output)
    receipt = dict(passed=result.returncode == 0 and unchanged, recordedAt=datetime.now(timezone.utc).isoformat(),
        sourceSha256=hashes, inputsUnchanged=unchanged, runnerSha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        tests=int(count[1]) if count else int(failed[1]) if failed else None,
        failures=0 if count else int(failed[2]) if failed else None, steps=steps,
        device=False, gradle=False, sdkBuild=False, apkBuild=False,
        scope="Complete production ManagerAuthorizations/SuperuserControl/ManagerSuProfiles/DirectPolicy and transaction/receipt parsing; real domain validation, ApplicationIdentity, policy, locks, deadlines. Natives Profile constructor and read/write result types are production extracts; kernelDomainForProfile getter is a fixture. Android/ApplicationIdentity I/O, root authority store and model wire, SDK credentials/scope lifecycle, JNI mirror are explicit fixtures. Durable->snapshot->identity->mirror->mark ordering is real Manager/control code. Both UltraAuthorization.prepareExplicitMutation overloads and Preparation result are production extracts; lifecycle blocker is fixture. No native persistence, SDK JNI, package or device acceptance.")
    (out / "RESULT.json").write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    return 0 if receipt["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
