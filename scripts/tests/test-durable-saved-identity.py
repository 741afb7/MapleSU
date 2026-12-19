"""Exact complete modern decoder/saved matcher joined to observed boot/sync/publication."""
from pathlib import Path
import argparse,datetime,hashlib,importlib.util,json,os,subprocess
S=Path(__file__).resolve().parents[2]
def load(path,name):
 spec=importlib.util.spec_from_file_location(name,path);m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m);return m
m=load(S/'runtime/ultra/identity/kernel/tests/test_observed_publication_pending.py','observed_tests')
d=load(S/'scripts/tests/test-durable-target-uid-domain.py','durable_tests')
PARSER_BOUNDARY=r'''
#define noinline __attribute__((noinline))
#define MSU_SU_PROFILE_GROUPS 32U
#define MSU_SU_PROFILE_CONTEXT 64U
#define MSU_SU_INSTALL_ID_BYTES 32U
#define MSU_OBSERVED_SIGNERS 32U
#define ARRAY_SIZE(a) (sizeof(a)/sizeof((a)[0]))
#define min(a,b) ((a)<(b)?(a):(b))
typedef uint8_t u8;
struct file {int unused;};struct kstat {int unused;};struct dir_context {int unused;};
@@STRUCTURES@@
'''
PIN=r'''struct msu_observed_record_identity {u64 first_install_ms;u32 signer_count;u8 signers[32][32];};
struct msu_observed_member {struct msu_su_install_member name;struct msu_observed_record_identity identity;int identity_error;};
struct msu_observed_pin {struct kref refs;unsigned char id[32];struct msu_su_install_member names[2];u32 count,uid,full_uid;struct msu_observed_member members[2];};'''
EXTRA=r'''
static void *kvmalloc_array(size_t n,size_t s,int flags) {(void)flags;return calloc(n,s);}
static void *kmalloc(size_t s,int flags) {(void)flags;return malloc(s);}
static void kvfree(void *p) {free(p);}
static void sort(void *p,size_t n,size_t s,int (*compare)(const void*,const void*),void *unused){(void)unused;qsort(p,n,s,compare);}
static void sha256(const void *data,unsigned int size,u8 output[32]) {
 BCRYPT_ALG_HANDLE provider=NULL;assert(!BCryptOpenAlgorithmProvider(&provider,BCRYPT_SHA256_ALGORITHM,NULL,0));
 assert(!BCryptHash(provider,NULL,0,(PUCHAR)data,size,output,32));assert(!BCryptCloseAlgorithmProvider(provider,0));
}
@@DEFS@@
@@MATCHER@@
@@DECODE@@
@@READ_GRANT@@
static bool use_saved_binary;static int last_refresh_decision=-1;
static struct msu_auth_document saved_binary,saved_journal;
static struct msu_auth_document read_saved(const char *path) {
 struct msu_auth_document r={0};FILE *f=fopen(path,"rb");assert(f);assert(!fseek(f,0,SEEK_END));long n=ftell(f);assert(n>0);rewind(f);
 r.bytes=malloc(n);assert(r.bytes);assert(fread(r.bytes,1,n,f)==(size_t)n);assert(!fclose(f));r.size=n;r.file=(struct file*)1;return r;
}
'''
NEW_GRANT=r'''static int fixture_grant(const void *owner,const struct msu_su_verified_install *install,struct msu_su_saved_grant *grant) {
 (void)owner;assert(install->member_count==1&&active_provider&&!active_provider->operation.held);++grant_reads;
 if(!use_saved_binary)return grant_error;
 return msu_auth_binary_scan(&saved_binary,&saved_journal,install->full_uid,install,NULL,0,NULL,grant);
}'''
NEW_REFRESH=r'''static int msu_su_registry_refresh(void *registry,u32 uid,maplesu_uid_record_v3 *record) {
 (void)registry;++refresh_calls;record->full_uid=uid;scan_authority=current_authority;
 if(use_saved_binary){
  struct msu_su_verified_install install={0};struct msu_su_saved_grant grant={0};struct msu_observed_pin *pin=active_provider->uids[0].pin;
  install.full_uid=uid;install.pin=pin;install.members=pin->names;install.member_count=pin->count;memcpy(install.installation_id,pin->id,32);
  int error=msu_observed_read_grant(active_provider,&install,&grant);
  // Exact registry read_grant no-row semantics. Remaining registry lifetime fences are explicit fixture boundaries.
  if(error==-ENOENT){memset(&grant,0,sizeof(grant));grant.full_uid=uid;memcpy(grant.installation_id,install.installation_id,32);error=0;}
  if(error)return error;
  record->decision=grant.decision;last_refresh_decision=(int)grant.decision;
 }
 return 0;
}'''
NEW_CASE=r'''
 saved_binary=read_saved(argv[1]);saved_journal=read_saved(argv[2]);
 struct msu_observed_pin checked_pin={0};checked_pin.full_uid=10474;checked_pin.count=1;checked_pin.id[0]=41;
 strcpy(checked_pin.names[0].package,"fixture.target");strcpy(checked_pin.members[0].name.package,"fixture.target");
 checked_pin.members[0].identity.first_install_ms=1000;checked_pin.members[0].identity.signer_count=1;
 memset(checked_pin.members[0].identity.signers[0],0xaa,32);
 struct msu_su_verified_install checked={0};checked.full_uid=10474;checked.pin=&checked_pin;
 checked.members=checked_pin.names;checked.member_count=1;memcpy(checked.installation_id,checked_pin.id,32);
 struct msu_su_saved_grant decoded={0};
 CHECK(msu_auth_binary_scan(&saved_binary,&saved_journal,10474,&checked,NULL,0,NULL,&decoded)==0&&decoded.decision==1);
 checked_pin.members[0].identity.first_install_ms=1001;
 CHECK(msu_auth_binary_scan(&saved_binary,&saved_journal,10474,&checked,NULL,0,NULL,&decoded)==-ENOENT);
 checked_pin.members[0].identity.first_install_ms=1000;checked_pin.members[0].identity.signers[0][0]=0xbb;
 CHECK(msu_auth_binary_scan(&saved_binary,&saved_journal,10474,&checked,NULL,0,NULL,&decoded)==-ENOENT);
 checked_pin.members[0].identity.signers[0][0]=0xaa;checked.member_count=2;
 CHECK(msu_auth_binary_scan(&saved_binary,&saved_journal,10474,&checked,NULL,0,NULL,&decoded)==-ENOENT);
 checked.member_count=1;strcpy(checked_pin.names[0].package,"fixture.replaced");
 CHECK(msu_auth_binary_scan(&saved_binary,&saved_journal,10474,&checked,NULL,0,NULL,&decoded)==-ENOENT);
 strcpy(checked_pin.names[0].package,"fixture.target");checked.installation_id[0]++;
 CHECK(msu_auth_binary_scan(&saved_binary,&saved_journal,10474,&checked,NULL,0,NULL,&decoded)==-ESTALE);
 checked.installation_id[0]--;checked_pin.members[0].identity_error=1;
 CHECK(msu_auth_binary_scan(&saved_binary,&saved_journal,10474,&checked,NULL,0,NULL,&decoded)==-EOPNOTSUPP);
 checked_pin.members[0].identity_error=0;checked_pin.members[0].identity.first_install_ms=1001;
 u8 *original=malloc(saved_binary.size);assert(original);memcpy(original,saved_binary.bytes,saved_binary.size);
 ((u8*)saved_binary.bytes)[saved_binary.size-33]=2;
 sha256(saved_binary.bytes,(unsigned int)saved_binary.size-32,(u8*)saved_binary.bytes+saved_binary.size-32);
 CHECK(msu_auth_binary_scan(&saved_binary,&saved_journal,10474,&checked,NULL,0,NULL,&decoded)==-EBADMSG);
 memcpy(saved_binary.bytes,original,saved_binary.size);free(original);
 u32 discovered[8]={0},discovered_count=0;
 CHECK(msu_auth_binary_scan(&saved_binary,&saved_journal,~0U,NULL,discovered,8,&discovered_count,&decoded)==0&&discovered_count==1&&discovered[0]==10474);

 p=reset();p.uids[0].uid=10474;active_provider=&p;use_saved_binary=true;grant_error=0;u32 saved_uid=10474;
 CHECK(msu_su_observed_start(&p,&saved_uid,1)==0);
 CHECK(last_refresh_decision==0&&p.uids[0].error==0);
 CHECK(msu_su_observed_sync(&p,0,fixture_validate,NULL,&receipt)==0);
 CHECK(receipt.scanned_uids==1&&!receipt.status&&!p.unpublished&&!p.candidate&&!p.uncertain);
 CHECK(last_refresh_decision==0&&p.uids[0].error==0);
 CHECK(strstr(diagnostics,"stage=authority-identity-stale")&&strstr(diagnostics,"decision=deny"));
 free(saved_binary.bytes);free(saved_journal.bytes);
'''
def main():
 p=argparse.ArgumentParser();p.add_argument('--cc',type=Path,default=Path(r'C:\msys64\ucrt64\bin\gcc.exe'));p.add_argument('--modern',type=Path,default=S/'runtime/ultra/identity/kernel/su_durable_modern.c');p.add_argument('--observed',type=Path,default=S/'runtime/ultra/identity/kernel/su_observed_install_source.c');p.add_argument('--out',type=Path,required=True);a=p.parse_args();a.out.mkdir(parents=True,exist_ok=False)
 modern=a.modern.read_text(encoding='utf8');observed=a.observed.read_text(encoding='utf8');gateway=S/'runtime/ultra/identity/kernel/manager_uid_gateway.c'
 text=m.render_fixture(observed,gateway.read_text(encoding='utf8'),'scan')
 # Use the real registry business structures, full immutable saved identity, and actual matcher.
 registry=(S/'runtime/maplesu-sdk/sdk/src/module/su_redirect_tu/kernel/su_install_registry.h').read_text()
 structures=registry[registry.index('struct msu_su_profile {'):registry.index("/* P2's real kernel factory")]
 start=text.index('struct msu_observed_pin {');end=text.index('struct work_struct {',start)
 text=text[:start]+PARSER_BOUNDARY.replace('@@STRUCTURES@@',structures)+PIN+'\n'+text[end:]
 text='#define _WIN32_WINNT 0x0a00\n#define NOMINMAX\n#include <windows.h>\n#include <bcrypt.h>\n'+text
 text=text.replace('pin->uid=uid;pin->count=', 'pin->uid=uid;pin->full_uid=uid;strcpy(pin->names[0].package,"fixture.target");strcpy(pin->members[0].name.package,"fixture.target");pin->members[0].identity.first_install_ms=1001;pin->members[0].identity.signer_count=1;memset(pin->members[0].identity.signers[0],0xaa,32);pin->count=')
 definitions=modern[modern.index('#define MSU_AUTH_ROOT '):modern.index('static void msu_auth_drop(')]
 decode=modern[modern.index('static int msu_auth_take('):modern.index('static noinline int msu_auth_catalog_unchanged(')]
 extra=(EXTRA.replace('@@DEFS@@',definitions).replace('@@MATCHER@@',m.extract_function(observed,'msu_su_observed_match_saved_member')).replace('@@DECODE@@',decode).replace('@@READ_GRANT@@',m.extract_function(observed,'msu_observed_read_grant')))
 original=m.extract_function(text,'fixture_grant');text=text.replace(original,extra+NEW_GRANT)
 text=text.replace(m.extract_function(text,'msu_su_registry_refresh'),NEW_REFRESH)
 text=text.replace('int main(void) {','int main(int argc,char **argv) {\n assert(argc==3);')
 needle=' printf("checks=%d failures=%d\\n",checks,failures);return failures?1:0;';assert needle in text;text=text.replace(needle,NEW_CASE+needle)
 # Host errno constants are made the same as the real Linux protocol.
 text=text.replace('#include <errno.h>','#include <errno.h>\n#undef ESTALE\n#define ESTALE 116\n#undef EOPNOTSUPP\n#define EOPNOTSUPP 95\n#undef EBADMSG\n#define EBADMSG 74')
 f=a.out/'fixture.c';f.write_text(text,encoding='utf8');cc=a.cc;env=os.environ.copy();env.update(TEMP=str(a.out),TMP=str(a.out));env['PATH']=str(cc.parent)+os.pathsep+env['PATH']
 command=[str(cc),'-std=c11','-O0','-Wall','-Wextra','-Werror','-Wno-unused-function','-Wno-sign-compare',str(f),'-lbcrypt','-o',str(a.out/'fixture.exe')]
 c=subprocess.run(command,capture_output=True,text=True,env=env,timeout=45);(a.out/'compile.log').write_text(c.stdout+c.stderr,encoding='utf8')
 binary=a.out/'authorizations.bin';binary.write_bytes(d.document(10474));journal=a.out/'superuser-journal.json';journal.write_text(json.dumps({'schema':1,'rev':5,'uidRev':{'10474':5},'profileRev':{'10474':5},'tombs':[],'applied':[],'migrated':{},'unresolved':[],'pendingSwitch':None,'pendingApplyRev':None},separators=(',',':')),encoding='utf8')
 done=subprocess.run([str(a.out/'fixture.exe'),str(binary),str(journal)],capture_output=True,text=True,env=env,timeout=15) if not c.returncode else None
 r={'at':datetime.datetime.now(datetime.timezone.utc).isoformat(),'compileExit':c.returncode,'testExit':done.returncode if done else None,'output':done.stdout+done.stderr if done else c.stdout+c.stderr,'modern':str(a.modern),'observed':str(a.observed),'modernSha256':hashlib.sha256(a.modern.read_bytes()).hexdigest(),'observedSha256':hashlib.sha256(a.observed.read_bytes()).hexdigest(),'passed':not c.returncode and not done.returncode,'actualFunctions':'Complete modern binary/journal/profile/identity decoder, real saved matcher and observed read_grant/scan_one/scan/start/sync_all/sync/publication/cancel/worker. Registry no-grant body included, rest registry and protected I/O explicit fixture boundaries.','binarySha256':hashlib.sha256(binary.read_bytes()).hexdigest(),'command':command}
 (a.out/'RESULT.json').write_text(json.dumps(r,indent=2),encoding='utf8');(a.out/'test.log').write_text(r['output'],encoding='utf8');print(json.dumps(r,indent=2));raise SystemExit(0 if r['passed'] else 1)
if __name__=='__main__':main()
