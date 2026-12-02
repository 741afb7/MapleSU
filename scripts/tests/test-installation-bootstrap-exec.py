"""Exercise exact production installation leases and cold helper exec continuation."""
import argparse
import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess

ROOT = Path(__file__).resolve().parents[2]
SCENARIOS = ['success', 'active-success', 'non-helper', 'non-root', 'foreign-ns', 'drain', 'wrong-inode',
    'disk-inactive', 'disk-generation-zero', 'disk-invalid', 'same-generation-revoked',
    'guard-failure', 'record-failure', 'getattr-failure', 'deny-failure', 'lease-deny-failure',
    'revalidate-generation', 'validate-revision', 'prepare-failure', 'root-prepare-failure',
    'fd-failure', 'copy-failure', 'path-failure', 'allocation-failure', 'shared-files',
    'exec-failure', 'exec-negative-changed', 'post-generation', 'post-closed', 'post-file',
    'post-group', 'post-execid', 'fd-reused', 'precommit-cancel']
SIGNATURES = ['static int msu_installation_helper_retire(',
    'static int msu_installation_revoke_consumers(', 'static bool msu_installation_host(',
    'static bool msu_installation_nonzero(', 'static bool msu_installation_record(',
    'static bool msu_installation_expected(', 'static int msu_installation_guard(',
    'static void msu_installation_drop_files(', 'int msu_installation_init(',
    'int msu_installation_read(', 'static int msu_installation_commit(',
    'int msu_installation_management(', 'static int msu_installation_revalidate(',
    'static void msu_installation_observed_stale(', 'void msu_installation_helper_put(',
    'static int msu_installation_enroll(', 'static int msu_installation_bootstrap_acquire(',
    'static int msu_installation_bootstrap_validate(',
    'static void msu_installation_bootstrap_close_fd(',
    'static bool msu_installation_bootstrap_current(',
    'bool msu_installation_bootstrap_execve(']

def body(text, signature):
    start = text.index(signature)
    opening = text.index('{', start)
    tokens = re.compile(r'//[^\n]*|/\*[\s\S]*?\*/|"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'|[{}]')
    depth = 0
    for token in tokens.finditer(text, opening):
        if token[0] == '{': depth += 1
        elif token[0] == '}':
            depth -= 1
            if depth == 0: return text[start:token.end()]
    raise AssertionError(signature)

PRODUCER_FIXTURE = r"""
#include <stdbool.h>
#include <stdint.h>
#include <inttypes.h>
#include <stdio.h>
#include <string.h>
#include "request_protocol.h"
#if defined(_WIN32) && defined(__GNUC__)
#define long __INT64_TYPE__
#endif
#define MSU_BOOT_SDK_NATIVE 1
#define MSU_PH_NOCFI
#define MSU_BOOT_SDK_READY 1
#define MSU_BS_ENVIRONMENT 0
#define MSU_BS_STATIC_BOOTSTRAP 1
#define MSU_SDK_U64_MAX UINT64_MAX
typedef unsigned long uptr;
typedef uint64_t u64;
static int state, subject, bootstrap_calls, original_calls;
static uptr native_execve=1;
static long msu_sdk_call_original(uptr target,const void *args) {
    (void)args; if(target!=1) return -22; ++original_calls; return subject?0:-13;
}
static bool msu_preinit_execve(const void *args,long (*original)(const void *),long *result) {
    (void)args;(void)original;(void)result;return false;
}
static bool msu_installation_bootstrap_execve(const void *args,long (*original)(const void *),long *result) {
    ++bootstrap_calls;subject=1;*result=original(args);return true;
}
static int copy_in(void *to,const void *from,unsigned bytes) {memcpy(to,from,bytes);return 0;}
static void zero(void *target,unsigned bytes) {memset(target,0,bytes);}
static int msu_manager_resident_dispatch(const char *name) {(void)name;return -22;}
#include "producer-production.inc"
int main(void) {
    uptr args[3]={(uptr)"/data/ABCDEFGHIJKLMNOP/init",0,0};
    long result=sdk_execve(args);
    printf("producer result=%" PRId64 " bootstrapCalls=%d originalCalls=%d subject=%d\n",(int64_t)result,bootstrap_calls,original_calls,subject);
    return result==0&&bootstrap_calls==1&&original_calls==1?0:1;
}
"""

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out',type=Path,required=True)
    parser.add_argument('--source',type=Path)
    parser.add_argument('--producer',type=Path)
    parser.add_argument('--cc',default=os.environ.get('CC'))
    args=parser.parse_args()
    out=args.out.resolve();out.mkdir(parents=True,exist_ok=False)
    source=args.source.resolve() if args.source else ROOT/'runtime/ultra/identity/kernel/manager_installation_state.c'
    producer=args.producer.resolve() if args.producer else ROOT/'jailbreak-providers/root-loader/module/maplesu_boot_sdk.c'
    fixture=ROOT/'runtime/tests/ultra_installation_bootstrap_exec_fixture.c'
    protocol=ROOT/'runtime/ultra/authorization/request_protocol.h'
    paths=[source,producer,fixture,protocol,Path(__file__)]
    def hashes(): return {str(path):hashlib.sha256(path.read_bytes()).hexdigest() for path in paths}
    before=hashes()
    text=source.read_text(encoding='utf-8-sig')
    source_bodies={signature:body(text,signature) for signature in SIGNATURES if signature in text}
    globals_start=text.index('static DEFINE_MUTEX(msu_installation_lock);')
    globals_end=text.index('/* Called with installation mutex held.',globals_start)
    declarations=text[globals_start:globals_end]
    (out/'installation-production.inc').write_text(declarations+'\n'+'\n\n'.join(source_bodies.values())+'\n',encoding='utf-8')
    producer_text=producer.read_text(encoding='utf-8-sig')
    producer_bodies={signature:body(producer_text,signature) for signature in [
        'static long preinit_original_execve(',
        'static MSU_PH_NOCFI __attribute__((__noinline__)) long sdk_execve(']}
    (out/'producer-production.inc').write_text('\n\n'.join(producer_bodies.values())+'\n',encoding='utf-8')
    (out/'producer-fixture.c').write_text(PRODUCER_FIXTURE,encoding='utf-8')
    cc=args.cc or shutil.which('gcc')
    if not cc and os.name=='nt':cc=r'C:\msys64\ucrt64\bin\gcc.exe'
    if not cc or not Path(cc).is_file():raise SystemExit('Set CC or pass --cc')
    env=os.environ.copy();env['PATH']=str(Path(cc).parent)+os.pathsep+env.get('PATH','')
    for name in ['TMP','TEMP','TMPDIR']:env[name]=str(out)
    compile_results=[];results=[]
    missing=[name for name in SIGNATURES if name not in source_bodies]
    builds=[('producer',out/'producer-fixture.c',['producer'])]
    if not missing:builds.append(('installation',fixture,SCENARIOS))
    for name,input_file,scenarios in builds:
        exe=out/(name+('.exe' if os.name=='nt' else ''))
        command=[cc,'-std=gnu11','-Os','-s','-Wall','-Wextra','-Werror','-Wno-unused-function',
            '-Wno-unused-variable','-Wno-misleading-indentation','-I'+str(out),
            '-I'+str(protocol.parent),str(input_file),'-o',str(exe)]
        compiled=subprocess.run(command,cwd=ROOT,env=env,capture_output=True,text=True,timeout=55)
        (out/(name+'-compile.log')).write_text(compiled.stdout+compiled.stderr,encoding='utf-8')
        compile_results.append(dict(target=name,exitCode=compiled.returncode,command=command))
        if compiled.returncode:
            print(name,'compile',compiled.returncode,compiled.stderr,flush=True);continue
        for scenario in scenarios:
            command=[str(exe)]+([] if name=='producer' else [scenario])
            try:
                done=subprocess.run(command,env=env,capture_output=True,text=True,timeout=5)
                row=dict(target=name,scenario=scenario,exitCode=done.returncode,output=done.stdout+done.stderr)
            except subprocess.TimeoutExpired:
                row=dict(target=name,scenario=scenario,exitCode=124,output="Timed out after 5 seconds")
            results.append(row)
            print(scenario,row["exitCode"],row["output"].strip(),flush=True)
    stable=before==hashes()
    expected=len(SCENARIOS)+1
    passed=not missing and stable and len(results)==expected and all(row['exitCode']==0 for row in compile_results+results)
    result=dict(utc=datetime.datetime.now(datetime.timezone.utc).isoformat(),inputs=before,inputsUnchanged=stable,
        compileResults=compile_results,results=results,missingProductionFunctions=missing,
        extractedBodies={name:hashlib.sha256(value.encode()).hexdigest() for name,value in (source_bodies|producer_bodies).items()},
        passed=passed,scope='Exact complete production installation commit/enroll/revalidate/management drain, '
        'bootstrap acquire/validate/owned-fd cleanup/current check/exec transaction and SDK continuation caller. '
        'Kernel filesystem, credential, syscall and signal implementations are deterministic host seams; '
        'the producer integration target uses a callback seam. No native kernel execution, built SDK/APK or device effect.')
    (out/'RESULT.json').write_text(json.dumps(result,indent=2)+'\n',encoding='utf-8')
    raise SystemExit(0 if passed else 1)

if __name__=='__main__':main()
