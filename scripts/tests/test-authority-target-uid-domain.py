"""Replay full target-UID identity, v3 persistence, journal and mirror with host I/O boundaries."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'tools'))
from native_toolchain import jdk_tool
sys.path.insert(0, str(ROOT / 'tools/specgen'))
from specgen.product import cached_jar

AUTH = ROOT / 'manager/src/main/java/dev/maplesu/manager/runtime/authorization'
INPUTS = ['ApplicationIdentity.java', 'PackageIdentityReader.kt', 'ManagerSuperuserPolicy.kt',
          'SuProfile.kt', 'FileAuthorizationStore.java', 'SuperuserJournal.kt',
          'SuperuserTransaction.kt', 'AuthorizationsSnapshot.kt', 'SuperuserMigration.kt']
FIXTURES = {
'Android.kt': r'''package android.content
class Context(val packageManager:android.content.pm.PackageManager=android.content.pm.PackageManager(),
 val applicationInfo:android.content.pm.ApplicationInfo=android.content.pm.ApplicationInfo())
''',
'Packages.kt': r'''package android.content.pm
class ApplicationInfo(var uid:Int=10123,var sourceDir:String="/fixture/base.apk")
class Signature(private val bytes:ByteArray){fun toByteArray()=bytes.clone()}
class SigningInfo(var apkContentsSigners:Array<Signature> = arrayOf(Signature(byteArrayOf(1,2,3))))
class PackageInfo(var packageName:String="fixture.target",var applicationInfo:ApplicationInfo?=ApplicationInfo(),
 var signingInfo:SigningInfo?=SigningInfo(),var firstInstallTime:Long=1000,var lastUpdateTime:Long=2000)
open class PackageManager {
 open fun getPackagesForUid(uid:Int):Array<String>?=null
 open fun getPackageInfo(name:String,flags:Int):PackageInfo=throw IllegalArgumentException(name)
 companion object {const val GET_SIGNING_CERTIFICATES=1}
}
''',
'AuthorizationPolicy.java': r'''package dev.maplesu.manager.runtime.authorization;
public final class AuthorizationPolicy { public interface TrustedIdentityProvider { ApplicationIdentity read(int uid); } }
''',
'RootAuthorizationStore.java': r'''package dev.maplesu.manager.runtime.authorization;
import java.nio.file.Path;
final class RootAuthorizationStore {static Path authorityDirectory(int uid){throw new AssertionError("Unexpected protected path resolver");}}
''',
'AuthorizationDurability.java': r'''package dev.maplesu.manager.runtime.authorization;
import java.nio.file.*;
import java.io.IOException;
final class AuthorizationDurability {
 static final class PublicationException extends IOException {
  final boolean published,directorySynced;
  PublicationException(boolean published,boolean directorySynced){this.published=published;this.directorySynced=directorySynced;}
 }
 static void atomicReplace(Path temporary,Path target)throws IOException {
  if(!temporary.toAbsolutePath().getParent().equals(target.toAbsolutePath().getParent()))throw new IOException("fixture-directory");
  Files.move(temporary,target,StandardCopyOption.ATOMIC_MOVE,StandardCopyOption.REPLACE_EXISTING);
 }
}
''',
'Main.kt': r'''package dev.maplesu.manager.runtime.authorization
import android.content.pm.*
import java.io.File
import java.nio.file.Files

private var cases=0
private var assertions=0
private var failures=0
private val root=File(System.getProperty("fixture.output"))
private fun ck(value:Boolean,message:String){assertions++;check(value){message}}
private fun case(name:String,run:()->Unit){cases++;try{run();println("PASS $name")}catch(error:Throwable){failures++;println("FAIL $name ${error.javaClass.simpleName}:${error.message}")}}
private class Source(val uid:Int,val names:List<String>,var wrongUid:Boolean=false,var missingSigning:Boolean=false):PackageSnapshotSource {
 val requested=mutableListOf<Int>()
 override fun packagesForUid(uid:Int)=if(uid==this.uid)names else null
 override fun packageInfo(packageName:String)=packageInfo(packageName,uid)
 override fun packageInfo(packageName:String,uid:Int):PackageInfo? {
  requested+=uid
  if(packageName !in names)return null
  return PackageInfo(packageName,ApplicationInfo(if(wrongUid)uid+1 else uid,"/system/app/$packageName/base.apk"),
   if(missingSigning)null else SigningInfo(),1000,2000)
 }
}
private fun chain(uid:Int,names:List<String>){
 val source=Source(uid,names)
 ck(ManagerSuperuserPolicy.validUserDomain(uid),"SDK-valid target UID rejected by policy: $uid")
 val identity=checkNotNull(PackageIdentityReader(source).read(uid)){"Installation rejected: $uid"}
 ck(identity.uid==uid&&identity.members.keys==names.toSet(),"Full UID/member set lost")
 ck(source.requested.isNotEmpty()&&source.requested.all{it==uid},"User-scoped package read changed UID")
 val profile=SuProfile.legacy(names.first(),uid,true).copy(rootUseDefault=false,uid=42,gid=43,
  groups=listOf(44,45),capabilities=listOf(0,1,40),context="",namespace=0,flags=1).validated()
 ck(SuperuserProfileWire.decode(SuperuserProfileWire.encode(profile))==profile,"Profile wire changed")
 val directory=File(root,"case-$uid").apply{mkdirs()}
 val store=directory.toPath().resolve("authorizations.bin")
 val journal=File(directory,SuperuserJournalStore.FILE)
 var mirroredProfiles=0
 val mirror=object:SuperuserMirror {
  override val backend="FIXTURE_TYPED_MIRROR"
  override fun apply(snapshot:AuthorizationSnapshot):MirrorOutcome {
   if(snapshot.profiles.isEmpty())return MirrorOutcome.success()
   mirroredProfiles++
   val saved=checkNotNull(snapshot.profileOf(uid))
   ck(saved.identity==identity&&saved.profile==profile,"Mirror changed full profile/identity")
   ck(snapshot.profileRev[uid]==snapshot.rev&&snapshot.uidRev[uid]==snapshot.rev,"Mirror revision mismatch")
   val disk=AuthorizationsSnapshot.load(store,journal)
   ck(!disk.corrupt&&disk.profileOf(uid)==saved,"Mirror ran before real store and journal were readable")
   return MirrorOutcome.success()
  }
 }
 val transaction=SuperuserTransaction(directory,FileSuperuserStorePort(store),journal,mirror,{5000})
 val enabled=transaction.setEnabled(true)
 ck(enabled.ok,"Enable failed ${enabled.code}:${enabled.detail}")
 val result=transaction.saveProfile(identity,profile)
 ck(result.ok&&!result.pendingApply,"Save failed ${result.code}:${result.detail}")
 ck(mirroredProfiles==1,"Mirror was not called exactly once after save")
 val state=AuthorizationsSnapshot.load(store,journal)
 ck(!state.corrupt&&state.enabled,"Persisted authority is unreadable")
 ck(state.grantOf(uid)==identity&&state.profileOf(uid)?.profile==profile,"Actual binary profile read changed full UID or fields")
 ck(state.profileRev.keys==setOf(uid)&&state.uidRev.keys==setOf(uid),"JSON journal full UID differs")
 ck(SuperuserWire.decode(SuperuserWire.encode(state))==state,"Snapshot wire roundtrip differs")
 val diskJournal=checkNotNull(SuperuserJournalStore.read(journal))
 ck(diskJournal.profileRev.keys==setOf(uid.toString())&&diskJournal.uidRev.keys==setOf(uid.toString()),"Journal decode lost target UID")
 ck(ManagerSuperuserPolicy.decide(state,uid,identity,names).allowed,"Saved exact identity not authorized")
 val changed=ApplicationIdentity(uid,identity.members.values.map{ApplicationIdentity.Installation(it.packageName,
  setOf("f".repeat(64)),it.firstInstallTime,it.lastUpdateTime,it.apkPath)})
 ck(!ManagerSuperuserPolicy.decide(state,uid,changed,names).allowed,"Signer change admitted")
 ck(!ManagerSuperuserPolicy.decide(state,uid,identity,names+"fixture.foreign").allowed,"Member change admitted")
 // Leave the successful v3 binary and journal as cross-language parser fixtures.
 ck(Files.readAllBytes(store).size>32&&journal.readText().contains("\"$uid\""),"Missing exported durable fixtures")
}
private fun revoke(uid:Int){
 val previous=File(root,"case-$uid")
 val directory=File(root,"revoke-$uid").apply{mkdirs()}
 for(name in listOf("authorizations.bin",SuperuserJournalStore.FILE))File(previous,name).copyTo(File(directory,name))
 val store=directory.toPath().resolve("authorizations.bin")
 val journal=File(directory,SuperuserJournalStore.FILE)
 val before=AuthorizationsSnapshot.load(store,journal)
 val saved=checkNotNull(before.profileOf(uid))
 val denied=saved.profile.copy(allowSu=false)
 var mirrored=0
 val mirror=object:SuperuserMirror {
  override val backend="FIXTURE_TYPED_MIRROR"
  override fun apply(snapshot:AuthorizationSnapshot):MirrorOutcome {
   mirrored++
   ck(uid !in snapshot.grants&&snapshot.profileOf(uid)?.profile==denied,"Revoke mirror lost exact target/profile")
   ck(snapshot.profileRev[uid]==snapshot.rev&&snapshot.tombRev(uid)==snapshot.rev,"Revoke revision/target mismatch")
   ck(!ManagerSuperuserPolicy.decide(snapshot,uid,saved.identity).allowed,"Revoke mirror still authorized")
   val disk=AuthorizationsSnapshot.load(store,journal)
   ck(!disk.corrupt&&disk.profileOf(uid)?.profile==denied,"Revoke mirror preceded actual persistence")
   return MirrorOutcome.success()
  }
 }
 val transaction=SuperuserTransaction(directory,FileSuperuserStorePort(store),journal,mirror,{6000})
 val result=transaction.saveProfile(saved.identity,denied)
 ck(result.ok&&!result.pendingApply,"Revoke failed ${result.code}:${result.detail}")
 ck(mirrored==1,"Revoke mirror count")
 val after=AuthorizationsSnapshot.load(store,journal)
 ck(!after.corrupt&&after.profileOf(uid)?.profile==denied,"Revoke v3 profile readback differs")
 ck(uid !in after.grants&&after.revoked(uid),"Revoke JSON/bin UID disagree")
 ck(SuperuserWire.decode(SuperuserWire.encode(after))==after,"Revoked wire readback differs")
}
fun main(){
 root.mkdirs()
 for(uid in listOf(10123,110123,1000,2000,101000,102000,20000,2147483647))
  case("full-chain-$uid"){chain(uid,if(uid==1000||uid==101000)listOf("fixture.system.a","fixture.system.b")else listOf("fixture.target"))}
 for(uid in listOf(1000,2000,101000,102000))case("revoke-full-chain-$uid"){revoke(uid)}
 for(uid in listOf(Int.MIN_VALUE,-1,0,999,1001,1999))case("invalid-numeric-$uid"){
  ck(!ManagerSuperuserPolicy.validUserDomain(uid),"Invalid numeric UID accepted")
  ck(PackageIdentityReader(Source(uid,listOf("fixture.fake"))).read(uid)==null,"Reader accepted invalid UID")
  ck(runCatching{ApplicationIdentity(uid,listOf(ApplicationIdentity.Installation("fixture.fake",setOf("a".repeat(64)),1,2,"/fixture/base.apk")))}.isFailure,"Identity accepted invalid UID")
  ck(runCatching{SuProfile.legacy("fixture.fake",uid,true)}.isFailure,"Profile accepted invalid UID")
 }
 case("isolated-without-package-identity"){
  ck(PackageIdentityReader(Source(99001,emptyList())).read(99001)==null,"Isolated UID without packages admitted")
 }
 case("protected-package-uid-mismatch"){
  ck(PackageIdentityReader(Source(2000,listOf("fixture.target"),wrongUid=true)).read(2000)==null,"Wrong package UID admitted")
 }
 case("missing-signing-identity"){
  ck(PackageIdentityReader(Source(1000,listOf("fixture.system"),missingSigning=true)).read(1000)==null,"Missing signer admitted")
 }
 case("duplicate-shared-uid-members"){
  ck(PackageIdentityReader(Source(1000,listOf("fixture.system","fixture.system"))).read(1000)==null,"Duplicate member admitted")
 }
 println("cases=$cases assertions=$assertions failures=$failures")
 if(failures>0)throw AssertionError("$failures failed cases")
}
'''
}

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out',type=Path,required=True)
    parser.add_argument('--source-root',type=Path,help='Directory containing saved authorization input basenames; absent files use production.')
    args=parser.parse_args()
    out=args.out.resolve();out.mkdir(parents=True,exist_ok=False)
    src=out/'sources';src.mkdir();classes=out/'classes';classes.mkdir();tmp=out/'tmp';tmp.mkdir()
    inputs=[];sources=[]
    for name in INPUTS:
        path=(args.source_root/name) if args.source_root and (args.source_root/name).is_file() else AUTH/name
        data=path.read_bytes();target=src/name;target.write_bytes(data);sources.append(target)
        inputs.append(dict(path=str(path.resolve()),bytes=len(data),sha256=hashlib.sha256(data).hexdigest()))
    for name,body in FIXTURES.items():
        path=src/name;path.write_text(body,encoding='utf-8',newline='\n');sources.append(path)
    stdlib=cached_jar('org.jetbrains.kotlin','kotlin-stdlib','2.4.20')
    serial=cached_jar('org.jetbrains.kotlinx','kotlinx-serialization-core-jvm','1.11.0')
    js=cached_jar('org.jetbrains.kotlinx','kotlinx-serialization-json-jvm','1.11.0')
    annotations=cached_jar('org.jetbrains','annotations','23.0.0')
    deps=[stdlib,serial,js,annotations]
    compiler=[cached_jar('org.jetbrains.kotlin','kotlin-compiler-embeddable','2.4.20'),stdlib,
      cached_jar('org.jetbrains.kotlin','kotlin-script-runtime','2.4.20'),
      cached_jar('org.jetbrains.kotlin','kotlin-reflect','1.6.10'),
      cached_jar('org.jetbrains.kotlinx','kotlinx-coroutines-core-jvm','1.11.0'),annotations]
    plugin=cached_jar('org.jetbrains.kotlin','kotlin-serialization-compiler-plugin-embeddable','2.4.20')
    cp=os.pathsep.join(map(str,deps));environment=dict(os.environ,TEMP=str(tmp),TMP=str(tmp),TMPDIR=str(tmp))
    result=dict(utc=datetime.now(timezone.utc).isoformat(),inputs=inputs,executions=[],runner=dict(path=str(Path(__file__).resolve()),sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest()),
      scope='Full unmodified production PackageIdentityReader, ApplicationIdentity, ManagerSuperuserPolicy, SuProfile, FileAuthorizationStore, SuperuserJournal, SuperuserTransaction, AuthorizationsSnapshot and SuperuserMigration. Actual Kotlin serialization plugin and real binary/JSON filesystem persistence. PackageManager data, root directory resolver and protected directory durability are explicit host boundaries; no Android/device or SDK/native execution.',
      targetBuilds=0,deviceOperations=0)
    def run(name,cmd):
        completed=subprocess.run(list(map(str,cmd)),cwd=ROOT,env=environment,capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=60)
        log=out/(name+'.log');log.write_text(completed.stdout+completed.stderr,encoding='utf-8')
        result['executions'].append(dict(name=name,exitCode=completed.returncode,log=str(log)))
        result['inputsUnchanged']=all(hashlib.sha256(Path(v['path']).read_bytes()).hexdigest()==v['sha256'] for v in inputs)
        if name=='test':
            match=re.search(r'cases=(\d+) assertions=(\d+) failures=(\d+)',completed.stdout)
            if match:result.update(zip(('cases','assertions','failures'),map(int,match.groups())))
            result['durableFixtures']=[dict(uid=int(folder.name.split('-',1)[1]),binary=str(folder/'authorizations.bin'),journal=str(folder/'superuser-journal.json'),profile=dict(uid=42,gid=43,groups=[44,45],capabilities=[0,1,40],context='',namespace=0,allow=folder.name.startswith('case-'))) for folder in sorted((out/'durable-fixtures').iterdir()) if (folder/'authorizations.bin').is_file()]
        (out/'RESULT.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
        print(name+':'+str(completed.returncode)+'\n'+(completed.stdout+completed.stderr)[-6000:],flush=True)
        if completed.returncode:raise SystemExit(completed.returncode)
    java=str(jdk_tool('java'));javac=str(jdk_tool('javac'))
    run('compile-kotlin',[java,'-Xmx384m','-Djava.io.tmpdir='+str(tmp),'-cp',os.pathsep.join(map(str,compiler)),
      'org.jetbrains.kotlin.cli.jvm.K2JVMCompiler','-no-stdlib','-no-reflect','-nowarn','-jvm-target','17',
      '-Xplugin='+str(plugin),'-classpath',cp,'-d',classes,*sources])
    run('compile-java',[javac,'-J-Xmx128m','-encoding','UTF-8','--release','17','-cp',str(classes)+os.pathsep+cp,
      '-d',classes,*[p for p in sources if p.suffix=='.java']])
    run('test',[java,'-Xmx128m','-Djava.io.tmpdir='+str(tmp),'-Dfixture.output='+str(out/'durable-fixtures'),
      '-cp',str(classes)+os.pathsep+cp,'dev.maplesu.manager.runtime.authorization.MainKt'])

if __name__=='__main__':main()
