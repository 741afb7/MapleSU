"""Replay production PM parsing and observed APK resolution with protected-VFS fixtures.

The parser translation unit and resolver functions are compiled without rewriting
function bodies. Kernel protected I/O, files, dirents and stat are host boundaries.
No component, APK or device result is implied by this host regression.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess

ROOT = Path(__file__).resolve().parents[5]

FIXTURE = r'''#include <assert.h>
#include <errno.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#ifndef ENOTUNIQ
#define ENOTUNIQ 76
#endif
#ifndef EBADMSG
#define EBADMSG 74
#endif
#define TEST_BASELINE @@BASELINE@@
#define KERNEL_VERSION(a,b,c) (((a) << 16) | ((b) << 8) | (c))
#define LINUX_VERSION_CODE TEST_KERNEL_VERSION
#define container_of(p,t,m) ((t *)((char *)(p)-offsetof(t,m)))
#define uid_eq(a,b) ((a)==(b))
#define gid_eq(a,b) ((a)==(b))
typedef uint64_t u64;
typedef int64_t loff_t;
struct timespec64 { int64_t tv_sec,tv_nsec; };
struct file { unsigned refs,inode; };
struct kstat { unsigned uid,gid,mode,nlink; u64 ino,dev,size; struct timespec64 mtime,ctime; };
#if LINUX_VERSION_CODE >= KERNEL_VERSION(6,1,0)
struct dir_context { bool (*actor)(struct dir_context *,const char *,int,loff_t,u64,unsigned); };
#else
struct dir_context { int (*actor)(struct dir_context *,const char *,int,loff_t,u64,unsigned); };
#endif
struct node { char path[1024]; bool directory; int error; unsigned active; struct file files[2]; struct kstat stat; };
static struct node nodes[32];
static unsigned count,iterations,stat_calls;
static int iteration_error,mutation;
static struct node *mutation_node;
static bool timespec64_equal(const struct timespec64 *a,const struct timespec64 *b)
{ return a->tv_sec==b->tv_sec && a->tv_nsec==b->tv_nsec; }
static void *msu_dynamic_file_inode(struct file *f) { return (void *)(uintptr_t)f->inode; }
static void fput(struct file *f) { assert(f && f->refs); --f->refs; }
static struct node *find_node(const char *path)
{ for(unsigned i=0;i<count;++i)if(!strcmp(path,nodes[i].path))return &nodes[i];return NULL; }
static struct node *add_node(const char *path,bool directory)
{
 assert(count<32);struct node *n=&nodes[count];memset(n,0,sizeof(*n));
 assert(strlen(path)<sizeof(n->path));strcpy(n->path,path);n->directory=directory;
 n->files[0].inode=++count;n->files[1].inode=1000+count;
 n->stat.ino=count;n->stat.dev=1;n->stat.size=123;n->stat.nlink=1;n->stat.mode=directory?0700:0600;
 return n;
}
static void reset(void)
{
 for(unsigned i=0;i<count;++i)for(unsigned j=0;j<2;++j)assert(nodes[i].files[j].refs==0);
 memset(nodes,0,sizeof(nodes));count=iterations=stat_calls=0;iteration_error=mutation=0;mutation_node=NULL;
}
static int msu_kernel_stat_protected_path(const char *path,bool directory,struct file **held,struct kstat *stat)
{
 ++stat_calls;*held=NULL;struct node *n=find_node(path);
 if(!n)return -ENOENT;if(n->error)return n->error;if(n->directory!=directory)return -EPERM;
 *held=&n->files[n->active];++(*held)->refs;*stat=n->stat;return 0;
}
static int msu_kernel_iterate_protected_directory(const char *path,struct dir_context *context)
{
 ++iterations;if(iteration_error)return iteration_error;size_t length=strlen(path);
 for(unsigned i=0;i<count;++i){
  if(strncmp(nodes[i].path,path,length)||nodes[i].path[length]!='/')continue;
  const char *name=nodes[i].path+length+1;if(strchr(name,'/'))continue;
  int result=context->actor(context,name,(int)strlen(name),0,nodes[i].stat.ino,0);
#if LINUX_VERSION_CODE >= KERNEL_VERSION(6,1,0)
  if(!result)break;
#else
  if(result)break;
#endif
 }
 if(mutation_node){if(mutation==1)++mutation_node->stat.ctime.tv_nsec;
  if(mutation==2){mutation_node->active=1;++mutation_node->stat.ino;}}
 return 0;
}
#include "install_records.c"
@@STAT_EQUAL@@
@@MACROS@@
@@HELPER@@
static unsigned passed,failed;
static void expect(const char *name,int actual,int expected,bool detail)
{
 if(actual==expected&&detail){++passed;printf("PASS %s\n",name);}
 else{++failed;printf("FAIL %s actual=%d expected=%d detail=%d\n",name,actual,expected,detail);}
}
static bool refs_zero(void)
{for(unsigned i=0;i<count;++i)for(unsigned j=0;j<2;++j)if(nodes[i].files[j].refs)return false;return true;}
static int parse_path(const char *path,unsigned uid,bool manager,char output[MSU_RECORD_PATH])
{
 const char *package=uid==2000?"com.android.shell":"fixture.target";
 char list[256],global[2048],user[256];struct msu_install_record record={0};
 struct msu_record_workspace *ws=calloc(1,sizeof(*ws));assert(ws);
 snprintf(list,sizeof(list),"%s %u 0 /data/user/0/%s\n",package,uid,package);
 snprintf(global,sizeof(global),"<packages><package name=\"%s\" %s=\"%u\" codePath=\"%s\"/></packages>",package,uid==2000?"sharedUserId":"userId",uid,path);
 snprintf(user,sizeof(user),"<package-restrictions><pkg name=\"%s\" inst=\"true\"/></package-restrictions>",package);
 struct msu_record_bytes l={(const unsigned char *)list,strlen(list)},g={(const unsigned char *)global,strlen(global)},u={(const unsigned char *)user,strlen(user)};
 int result=manager?msu_read_install_records(l,g,u,uid,package,ws,&record):msu_read_observed_install_records(l,g,u,uid,package,ws,&record);
 if(!result)strcpy(output,record.apk_path);free(ws);return result;
}
static int chain(const char *code_path,unsigned uid,char output[MSU_RECORD_PATH],struct file **held)
{
 char parsed[MSU_RECORD_PATH];struct kstat stat;*held=NULL;
 int error=parse_path(code_path,uid,false,parsed);if(error)return error;
 return msu_observed_open_apk(parsed,output,held,&stat);
}
static void path_case(const char *name,const char *code,unsigned uid,int expected,const char *selected,unsigned scan_count)
{
 char output[MSU_RECORD_PATH]={0};struct file *held=NULL;int error=chain(code,uid,output,&held);
 bool detail=iterations==scan_count && (expected?held==NULL:(held&&selected&&!strcmp(output,selected)));
 if(held)fput(held);expect(name,error,expected,detail&&refs_zero());
}
static void shell(void)
{reset();add_node("/system/priv-app/Shell",true);add_node("/system/priv-app/Shell/Shell.apk",false);add_node("/system/priv-app/Shell/oat",true);}
int main(void)
{
 char output[MSU_RECORD_PATH]={0};struct file *held=NULL;int error;
 reset();add_node("/data/app/direct.apk",false);
 path_case("direct-apk", "/data/app/direct.apk",10023,0,"/data/app/direct.apk",0);
 reset();add_node("/data/app/target",true);add_node("/data/app/target/base.apk",false);add_node("/data/app/target/split_config.en.apk",false);
 path_case("base-preferred-over-splits","/data/app/target",10023,0,"/data/app/target/base.apk",0);
 shell();path_case("shell-system-directory","/system/priv-app/Shell",2000,0,"/system/priv-app/Shell/Shell.apk",1);
 reset();add_node("/vendor/app/Example",true);add_node("/vendor/app/Example/DeviceBuild.apk",false);
 path_case("vendor-unique-apk","/vendor/app/Example",10023,0,"/vendor/app/Example/DeviceBuild.apk",1);
 reset();add_node("/system/app/Empty",true);add_node("/system/app/Empty/oat",true);add_node("/system/app/Empty/readme.txt",false);
 path_case("no-apk-candidate","/system/app/Empty",10023,-ENOENT,NULL,1);
 shell();add_node("/system/priv-app/Shell/Other.apk",false);
 path_case("ambiguous-candidates","/system/priv-app/Shell",2000,-ENOTUNIQ,NULL,1);
 shell();add_node("/system/priv-app/Shell/base.apk",false)->error=-EACCES;
 path_case("base-eacces-no-fallback","/system/priv-app/Shell",2000,-EACCES,NULL,0);
 shell();find_node("/system/priv-app/Shell/Shell.apk")->error=-EPERM;
 path_case("candidate-permission-error","/system/priv-app/Shell",2000,-EPERM,NULL,1);
 shell();find_node("/system/priv-app/Shell")->error=-EACCES;
 path_case("directory-access-error","/system/priv-app/Shell",2000,-EACCES,NULL,0);
 shell();iteration_error=-EIO;
 path_case("directory-iteration-error","/system/priv-app/Shell",2000,-EIO,NULL,1);
 shell();mutation=1;mutation_node=find_node("/system/priv-app/Shell");
 path_case("directory-stat-mutates","/system/priv-app/Shell",2000,-EAGAIN,NULL,1);
 shell();mutation=2;mutation_node=find_node("/system/priv-app/Shell");
 path_case("directory-replaced","/system/priv-app/Shell",2000,-EAGAIN,NULL,1);
 reset();add_node("/system/app/Bad",true);add_node("/system/app/Bad/dir.apk",true);
 path_case("candidate-nonregular-error","/system/app/Bad",10023,-EPERM,NULL,1);
 reset();error=parse_path("/data/app/target",10023,true,output);
 expect("manager-directory-contract-retained",error,0,!strcmp(output,"/data/app/target/base.apk"));
 reset();error=parse_path("/data/app/../target",10023,false,output);
 expect("pm-traversal-rejected",error,-1,refs_zero());
 reset();error=parse_path("relative/target",10023,false,output);
 expect("pm-relative-path-rejected",error,-1,refs_zero());
#if !TEST_BASELINE
 struct kstat stat;
 reset();char oversized[MSU_RECORD_PATH+1];memset(oversized,'a',sizeof(oversized));oversized[0]='/';oversized[MSU_RECORD_PATH]=0;
 error=msu_observed_open_apk(oversized,output,&held,&stat);
 expect("oversized-path-rejected",error,-ENAMETOOLONG,!held&&stat_calls==0&&refs_zero());
 reset();char long_directory[MSU_RECORD_PATH];memset(long_directory,'a',sizeof(long_directory));long_directory[0]='/';long_directory[MSU_RECORD_PATH-2]=0;
 error=msu_observed_open_apk(long_directory,output,&held,&stat);
 expect("base-suffix-overflow-rejected",error,-ENAMETOOLONG,!held&&stat_calls==0&&refs_zero());
#endif
 shell();char first[MSU_RECORD_PATH];error=chain("/system/priv-app/Shell",2000,first,&held);
 if(!error){struct file *later=NULL;add_node("/system/priv-app/Shell/Other.apk",false);
  error=chain("/system/priv-app/Shell",2000,output,&later);if(later)fput(later);fput(held);held=NULL;}
 expect("terminal-reparse-detects-new-ambiguity",error,-ENOTUNIQ,refs_zero());
 reset();printf("RESULT passed=%u failed=%u total=%u\n",passed,failed,passed+failed);return failed?1:0;
}
'''


def between(text, begin, end):
    start = text.index(begin)
    return text[start:text.index(end, start)]


def identity(path):
    data = path.read_bytes()
    return dict(path=str(path.resolve()), bytes=len(data), sha256=hashlib.sha256(data).hexdigest())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, default=ROOT/'runtime/ultra/identity/kernel/su_observed_install_source.c')
    parser.add_argument('--records', type=Path, help='Parser C path; default is the source sibling.')
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--cc', default='gcc')
    args = parser.parse_args()
    source = args.source.resolve()
    records = (args.records or source.with_name('install_records.c')).resolve()
    inputs = [source, records, records.with_name('install_records.h'), records.with_name('manager_apk_identity.h')]
    before = [identity(p) for p in inputs]
    output = args.out.resolve()
    output.mkdir(parents=True, exist_ok=False)
    for path in inputs[1:]:
        shutil.copyfile(path, output/path.name)
    code = source.read_text(encoding='utf-8-sig')
    stat_equal = between(code, 'static bool msu_observed_stat_equal(', 'static void msu_observed_drop_document(')
    macros = between(code, '#if LINUX_VERSION_CODE >= KERNEL_VERSION(6,1,0)', '#endif')+'#endif\n'
    is_baseline = 'static int msu_observed_open_apk(' not in code
    if is_baseline:
        # The original capture immediately passed the parser's path to this
        # same protected-stat boundary. Keep its statement as the red adapter.
        helper = '''static int msu_observed_open_apk(const char *code_path,char apk_path[MSU_RECORD_PATH],struct file **held,struct kstat *stat)
{ memcpy(apk_path,code_path,strlen(code_path)+1);return msu_kernel_stat_protected_path(code_path,false,held,stat); }
'''
    else:
        capture = re.search(r'^static\s+(?:noinline\s+)?int\s+msu_observed_capture\(', code, re.M)
        if capture is None:
            raise ValueError('Production function missing: msu_observed_capture')
        helper = code[code.index('struct msu_observed_apk_directory {'):capture.start()]
    fixture = FIXTURE.replace('@@STAT_EQUAL@@',stat_equal).replace('@@MACROS@@',macros).replace('@@HELPER@@',helper).replace('@@BASELINE@@','1' if is_baseline else '0')
    (output/'fixture.c').write_text(fixture, encoding='utf-8', newline='\n')
    env = dict(os.environ)
    cc = str(Path(args.cc).resolve()) if Path(args.cc).exists() else args.cc
    if Path(cc).exists():
        env['PATH'] = str(Path(cc).parent)+os.pathsep+env.get('PATH','')
    executions=[]
    for abi,version in [('int-5.15','KERNEL_VERSION(5,15,0)'),('bool-6.6','KERNEL_VERSION(6,6,0)')]:
        binary=output/('fixture-'+abi+('.exe' if os.name=='nt' else ''))
        command=[cc,'-std=c11','-O1','-Wall','-Wextra','-Werror','-Wno-unused-function','-Wno-sign-compare','-Wno-misleading-indentation','-DTEST_KERNEL_VERSION='+version,str(output/'fixture.c'),'-o',str(binary)]
        compiled=subprocess.run(command,capture_output=True,text=True,encoding='utf-8',errors='replace',env=env)
        (output/('compile-'+abi+'.log')).write_text(compiled.stdout+compiled.stderr,encoding='utf-8')
        execution=dict(abi=abi,command=command,compileExit=compiled.returncode)
        if compiled.returncode==0:
            tested=subprocess.run([str(binary)],capture_output=True,text=True,encoding='utf-8',errors='replace',env=env)
            (output/('test-'+abi+'.log')).write_text(tested.stdout+tested.stderr,encoding='utf-8')
            match=re.search(r'RESULT passed=(\d+) failed=(\d+) total=(\d+)',tested.stdout)
            execution.update(testExit=tested.returncode,counts=dict(zip(('passed','failed','total'),map(int,match.groups()))) if match else None)
            print(abi+'\n'+tested.stdout+tested.stderr,flush=True)
        else:
            print(abi+'\n'+compiled.stdout+compiled.stderr,flush=True)
        executions.append(execution)
    after=[identity(p) for p in inputs]
    passed=all(e['compileExit']==0 and e.get('testExit')==0 for e in executions) and before==after
    result=dict(passed=passed,inputsUnchanged=before==after,inputs=before,executions=executions,
        runner=identity(Path(__file__)),fixture=identity(output/'fixture.c'),
        baseline=is_baseline,fullProductionParser=True,productionResolverFunctionsExtracted=not is_baseline,
        protectedIoMocked=True,deviceAcceptanceQualified=False,
        scope='Exact production parser TU, stat equality and APK resolver; protected VFS/stat/dirents and file references are fixture boundaries. Two actual C callback ABIs compile and execute independently.')
    (output/'RESULT.json').write_text(json.dumps(result,indent=2)+'\n',encoding='utf-8')
    return 0 if passed else 1


if __name__=='__main__':
    raise SystemExit(main())
