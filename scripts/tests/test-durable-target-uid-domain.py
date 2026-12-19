"""Execute complete durable binary/journal decoders with the SDK target UID contract."""
import argparse
import hashlib
import json
import os
import re
from pathlib import Path
import struct
import subprocess

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / "runtime/ultra/identity/kernel/su_durable_modern.c"


def utf(value):
    data = value.encode("utf-8")
    return struct.pack(">H", len(data)) + data


def identity(uid, shared=False):
    names = ["fixture.other", "fixture.target"] if shared else ["fixture.target"]
    return struct.pack(">II", uid, len(names)) + b"".join(
        utf(name) + struct.pack(">QQ", 1000, 2000) + utf("/system/app/" + name + "/base.apk") +
        struct.pack(">I", 1) + utf("a" * 64) for name in names)


def document(uid, shared=False):
    installation = identity(uid, shared)
    profile = struct.pack(">I", 1) + utf("fixture.target") + bytes([1, 0, 0])
    profile += struct.pack(">III", 123, 456, 2) + struct.pack(">II", 0, 3003)
    profile += struct.pack(">I", 2) + struct.pack(">II", 0, 40)
    profile += utf("") + struct.pack(">I", 0) + bytes([1, 0]) + struct.pack(">Q", 1)
    body = struct.pack(">IIBI", 0x4d535541, 3, 1, 1) + installation
    body += struct.pack(">I", 1) + installation + profile
    return body + hashlib.sha256(body).digest()


PREFIX = r'''#define _WIN32_WINNT 0x0a00
#define NTDDI_VERSION 0x0a000000
#define NOMINMAX
#include <windows.h>
#include <bcrypt.h>
#include <assert.h>
#include <errno.h>
#include <stdbool.h>
#include <stdint.h>
#include <stddef.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
typedef uint8_t u8;
typedef uint32_t u32;
typedef uint64_t u64;
typedef long long loff_t;
struct file { int present; };
struct kstat { int unused; };
struct dir_context { int unused; };
#define GFP_KERNEL 0
#define noinline __attribute__((noinline))
#ifndef ESTALE
#define ESTALE 116
#endif
#define ARRAY_SIZE(a) (sizeof(a) / sizeof((a)[0]))
#define min(a,b) ((a) < (b) ? (a) : (b))
#define container_of(ptr,type,member) ((type *)((char *)(ptr) - offsetof(type,member)))
#define pr_warn(...) fprintf(stderr,__VA_ARGS__)
#define MSU_AUTH_ACTOR_TYPE bool
#define MSU_AUTH_CONTINUE true
#define MSU_AUTH_STOP false
#define MSU_SU_PROFILE_GROUPS 32U
#define MSU_SU_PROFILE_CONTEXT 64U
#define MSU_SU_INSTALL_ID_BYTES 32U
static void *kvmalloc_array(size_t n,size_t s,int flags) {(void)flags;return calloc(n,s);}
static void *kzalloc(size_t s,int flags) {(void)flags;return calloc(1,s);}
static void *kmalloc(size_t s,int flags) {(void)flags;return malloc(s);}
static void kvfree(void *p) {free(p);}
static void kfree(void *p) {free(p);}
static void sort(void *p,size_t n,size_t s,int (*compare)(const void*,const void*),void *unused)
{(void)unused;qsort(p,n,s,compare);}
static void sha256(const void *data,unsigned int size,u8 output[32]) {
 BCRYPT_ALG_HANDLE provider = NULL;
 assert(BCryptOpenAlgorithmProvider(&provider,BCRYPT_SHA256_ALGORITHM,NULL,0) == 0);
 assert(BCryptHash(provider,NULL,0,(PUCHAR)data,size,output,32) == 0);
 assert(BCryptCloseAlgorithmProvider(provider,0) == 0);
}
'''
MATCHER = r'''static int msu_su_observed_match_saved_member(const struct msu_su_verified_install *installation,
 const char *package,u64 installed,const u8 signers[32][32],u32 count) {
 (void)installation;
 if ((strcmp(package,"fixture.target") && strcmp(package,"fixture.other")) || installed != 1000 || count != 1)
  return -ESTALE;
 for (u32 i=0;i<32;++i) if(signers[0][i] != 0xaa) return -ESTALE;
 return 0;
}
'''
MAIN = r'''static unsigned checks,failed;
static void expect(bool condition,const char *name) {
 ++checks;if(!condition){++failed;printf("FAIL %s\n",name);}
}
static struct msu_auth_document read_document(const char *path) {
 struct msu_auth_document result={0}; FILE *file=fopen(path,"rb");assert(file);
 assert(!fseek(file,0,SEEK_END));long size=ftell(file);assert(size>=0);rewind(file);
 result.bytes=malloc(size ? (size_t)size : 1);assert(result.bytes);
 assert(fread(result.bytes,1,(size_t)size,file)==(size_t)size);assert(!fclose(file));
 result.size=(size_t)size;result.file=(struct file *)1;return result;
}
int main(int argc,char **argv) {
 assert(argc==7);bool jvm=atoi(argv[5])!=0;bool allow=atoi(argv[6])!=0;u64 numeric=strtoull(argv[3],NULL,10);u32 uid=(u32)numeric;
 bool valid=atoi(argv[4])!=0;
 struct msu_auth_document binary=read_document(argv[1]),journal=read_document(argv[2]);
 struct msu_su_saved_grant grant={0};struct msu_auth_journal state;
 struct msu_auth_marker markers[8];u32 used=0,uids[8]={0},count=0;
 int decoded=msu_auth_journal_decode(&journal,&binary,uid,&state,markers,8,&used);
 expect(valid ? decoded==0 : decoded==-EBADMSG,"journal-target-domain");
 if(valid && !decoded)expect(state.profile_present&&state.profile_revision==state.revision&&state.revision>0&&used==1&&markers[0].uid==uid,"journal-same-full-uid");
 int error=msu_auth_binary_scan(&binary,&journal,uid,NULL,uids,8,&count,&grant);
 expect(valid ? error==0 : error==-EBADMSG,"binary-target-domain");
 if(valid && !error) {
  expect(count==1&&uids[0]==uid&&grant.full_uid==uid&&grant.decision==(u32)allow,"binary-same-full-uid");
  expect(grant.profile.uid==(jvm?42:123)&&grant.profile.gid==(jvm?43:456)&&grant.profile.groups_count==2&&
   grant.profile.groups[0]==(jvm?44:0)&&grant.profile.groups[1]==(jvm?45:3003)&&
   grant.profile.effective==((1ULL<<40)|(jvm?3:1))&&!grant.profile.selinux_domain[0]&&
   grant.profile.namespace_mode==0&&grant.profile.explicit_profile,"complete-profile-fields");
 }
 struct msu_auth_catalog catalog={0};u32 manager[8]={0};catalog.uids=manager;
 const char *bad[]={"1000","2000","101000","102000","20000","2147483647"};
 for(size_t i=0;i<ARRAY_SIZE(bad);++i){
  catalog.count=0;catalog.entries=0;catalog.error=0;
  bool more=msu_su_authority_directory_actor(&catalog.context,bad[i],(int)strlen(bad[i]),0,1,0);
  expect(!more&&catalog.error==-EBADMSG&&!catalog.count,"target-does-not-expand-manager-directory");
 }
 const char *good[]={"10123","110123"};
 for(size_t i=0;i<ARRAY_SIZE(good);++i){
  catalog.count=0;catalog.entries=0;catalog.error=0;
  bool more=msu_su_authority_directory_actor(&catalog.context,good[i],(int)strlen(good[i]),0,1,0);
  expect(more&&!catalog.error&&catalog.count==1,"manager-directory-preserved");
 }
 free(binary.bytes);free(journal.bytes);
 printf("checks=%u failures=%u uid=%u\n",checks,failed,uid);return failed?1:0;
}
'''


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source",type=Path,default=SOURCE)
    parser.add_argument("--out",type=Path,required=True)
    parser.add_argument("--jvm-fixtures",type=Path)
    parser.add_argument("--cc",default="C:/msys64/ucrt64/bin/gcc.exe")
    args=parser.parse_args();out=args.out.resolve();out.mkdir(parents=True,exist_ok=False)
    data=args.source.read_bytes();text=data.decode("utf-8-sig").replace("\r\n","\n")
    registry=(ROOT/"runtime/maplesu-sdk/sdk/src/module/su_redirect_tu/kernel/su_install_registry.h").read_text()
    structures=registry[registry.index("struct msu_su_profile {"):registry.index("/* P2's real kernel factory")]
    defs=text[text.index("#define MSU_AUTH_ROOT "):text.index("static void msu_auth_drop(")]
    actor=text[text.index("MSU_AUTH_ACTOR_TYPE msu_su_authority_directory_actor("):text.index("static void msu_auth_catalog_drop(")]
    decode=text[text.index("static int msu_auth_take("):text.index("static noinline int msu_auth_catalog_unchanged(")]
    source=out/"fixture.c";source.write_text(PREFIX+structures+defs+actor+MATCHER+decode+MAIN)
    command=[args.cc,"-std=c11","-Wall","-Wextra","-Werror","-Wno-unused-function","-Wno-sign-compare",str(source),"-lbcrypt","-o",str(out/"fixture.exe")]
    env=os.environ.copy();env.update(TEMP=str(out),TMP=str(out),TMPDIR=str(out));env["PATH"]=str(Path(args.cc).parent)+os.pathsep+env.get("PATH","")
    compile=subprocess.run(command,capture_output=True,text=True,env=env,timeout=45)
    (out/"compile.log").write_text(compile.stdout+compile.stderr)
    cases=[]
    if compile.returncode==0:
        for uid in [10123,110123,1000,2000,101000,102000,20000,2147483647,0,999,1001,2147483648,4294967295]:
            valid=uid==1000 or 2000<=uid<=2147483647
            case=out/str(uid);case.mkdir()
            (case/"authorizations.bin").write_bytes(document(uid,uid%100000==1000))
            journal=dict(schema=1,rev=5,uidRev={str(uid):5},profileRev={str(uid):5},tombs=[],applied=[],migrated={},unresolved=[],pendingSwitch=None,pendingApplyRev=None)
            (case/"superuser-journal.json").write_text(json.dumps(journal,separators=(",",":")))
            result=subprocess.run([str(out/"fixture.exe"),str(case/"authorizations.bin"),str(case/"superuser-journal.json"),str(uid),str(int(valid)),"0","1"],capture_output=True,text=True,env=env,timeout=15)
            cases.append(dict(uid=uid,expectedValid=valid,exit=result.returncode,output=result.stdout+result.stderr))
    if compile.returncode==0 and args.jvm_fixtures:
        jvm_receipt=json.loads(args.jvm_fixtures.read_text())
        for fixture in jvm_receipt["durableFixtures"]:
            uid=fixture["uid"]
            invocation=[str(out/"fixture.exe"),fixture["binary"],fixture["journal"],str(uid),"1","1",str(int(fixture["profile"]["allow"]))]
            result=subprocess.run(invocation,capture_output=True,text=True,env=env,timeout=15)
            cases.append(dict(uid=uid,jvmGenerated=True,binary=fixture["binary"],journal=fixture["journal"],
                expectedAllow=fixture["profile"]["allow"],binarySha256=hashlib.sha256(Path(fixture["binary"]).read_bytes()).hexdigest(),
                journalSha256=hashlib.sha256(Path(fixture["journal"]).read_bytes()).hexdigest(),exit=result.returncode,output=result.stdout+result.stderr))
    stable=hashlib.sha256(args.source.read_bytes()).hexdigest()==hashlib.sha256(data).hexdigest()
    checks=sum(int(re.search(r"checks=(\d+)",c["output"])[1]) for c in cases if re.search(r"checks=(\d+)",c["output"]))
    failures=sum(int(re.search(r"failures=(\d+)",c["output"])[1]) for c in cases if re.search(r"failures=(\d+)",c["output"]))
    receipt=dict(runner=dict(path=str(Path(__file__).resolve()),sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest()),checks=checks,failures=failures,source=str(args.source.resolve()),sourceSha256=hashlib.sha256(data).hexdigest(),command=command,compileExit=compile.returncode,cases=cases,passed=compile.returncode==0 and all(c["exit"]==0 for c in cases),productionInputUnchanged=stable,qualification="Complete production binary_scan, profile/identity decoder, JSON journal decoder and Manager directory actor. Kernel allocation, protected input provenance and observed-install matcher are boundary fixtures; SHA256 uses actual Windows CNG. No SDK/component/device acceptance.")
    (out/"RESULT.json").write_text(json.dumps(receipt,indent=2)+"\n")
    print(json.dumps(receipt,indent=2))
    raise SystemExit(0 if receipt["passed"] and stable else 1)

if __name__=="__main__":main()
