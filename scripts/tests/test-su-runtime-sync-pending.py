"""Exercise production SDK mirror sync with exact pending receipts and the original deadline."""
import argparse
import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess

ROOT=Path(__file__).resolve().parents[2]
SDK=ROOT/'runtime/maplesu-sdk/sdk'
SCENARIOS=['success','pending','repeated','unbounded','committed-pending','unknown','uncompleted',
    'wrong-command','no-pending','closed','quarantined','native-error','again','interrupted',
    'wait-error','expired','deadline','then-unknown','then-error','readback-error','missing',
    'decision-mismatch','package-mismatch','empty-package','refresh-all','refresh-all-empty','scope-stale','binding-changed-after-completion',
    'binding-change-wait','session-change-wait','lifetime-capture-failed']

def body(text,signature):
    start=text.index(signature)
    opening=text.index('{',start)
    tokens=re.compile(r'//[^\n]*|/\*[\s\S]*?\*/|"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'|[{}]')
    depth=0
    for token in tokens.finditer(text,opening):
        if token[0]=='{': depth+=1
        elif token[0]=='}':
            depth-=1
            if depth==0: return text[start:token.end()]
    raise AssertionError(signature)

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out',type=Path,required=True)
    parser.add_argument('--source',type=Path,help='Replay a captured owner-runtime header')
    parser.add_argument('--cxx',default=os.environ.get('CXX'))
    args=parser.parse_args()
    out=args.out.resolve();out.mkdir(parents=True,exist_ok=False)
    source=args.source.resolve() if args.source else SDK/'src/module/su_redirect_tu/su_owner_runtime_private.h'
    fixture=ROOT/'runtime/tests/ultra_su_sync_pending_test.cpp'
    wait=SDK/'include/maplesu_operation_wait_private.h'
    paths=[source,fixture,wait,SDK/'include/maplesu_request_private.h',
        ROOT/'runtime/ultra/authorization/request_protocol.h',SDK/'src/module/su_redirect_tu/su_auth_result_private.h',
        SDK/'src/module/su_redirect_tu/su_uid_profile_private.h',Path(__file__)]
    def inputs(): return {str(path):hashlib.sha256(path.read_bytes()).hexdigest() for path in paths}
    before=inputs()
    text=source.read_text(encoding='utf-8-sig')
    text=re.sub(r'^#(?:include|pragma) [^\n]*\n','',text,flags=re.M)
    (out/'owner-runtime-production.inc').write_text(text,encoding='utf-8')
    wait_text=wait.read_text(encoding='utf-8-sig')
    (out/'deadline-production.inc').write_text('namespace maplesu::deadline {\n'+
        body(wait_text,'inline bool remaining(')+'\n'+body(wait_text,'inline bool available(')+'\n}\n',encoding='utf-8')
    cxx=args.cxx or shutil.which('g++')
    if not cxx and os.name=='nt': cxx=r'C:\msys64\ucrt64\bin\g++.exe'
    if not cxx or not Path(cxx).is_file(): raise SystemExit('Set CXX or pass --cxx')
    env=os.environ.copy();env['PATH']=str(Path(cxx).parent)+os.pathsep+env.get('PATH','')
    for name in ['TMP','TEMP','TMPDIR']: env[name]=str(out)
    exe=out/('sync-pending.exe' if os.name=='nt' else 'sync-pending')
    command=[cxx,'-std=c++17','-O0','-Wall','-Wextra','-Werror','-Wno-unused-function',
        '-I'+str(out),'-I'+str(ROOT/'runtime/maplesu-sdk/include'),'-I'+str(SDK/'include'),
        '-I'+str(SDK/'src/module/su_redirect_tu'),str(fixture),'-o',str(exe)]
    compiled=subprocess.run(command,cwd=ROOT,env=env,capture_output=True,text=True,timeout=55)
    (out/'compile.log').write_text(compiled.stdout+compiled.stderr,encoding='utf-8')
    results=[]
    if compiled.returncode==0:
        for scenario in SCENARIOS:
            done=subprocess.run([str(exe),scenario],env=env,capture_output=True,text=True,timeout=5)
            results.append(dict(scenario=scenario,exitCode=done.returncode,output=done.stdout+done.stderr))
    stable=before==inputs()
    result=dict(utc=datetime.datetime.now(datetime.timezone.utc).isoformat(),compileExit=compiled.returncode,
        inputs=before,inputsUnchanged=stable,compileCommand=command,results=results,
        passed=compiled.returncode==0 and len(results)==len(SCENARIOS) and all(x['exitCode']==0 for x in results) and stable,
        scope='Complete production owner-runtime header and deadline remaining/available; typed gateway, lifetime witness and poll/clock boundary fixtures. Host only, no device effect.')
    (out/'RESULT.json').write_text(json.dumps(result,indent=2)+'\n',encoding='utf-8')
    print('compile',compiled.returncode,compiled.stderr,flush=True)
    for row in results: print(row['output'].strip(),flush=True)
    raise SystemExit(0 if result['passed'] else 1)

if __name__=='__main__': main()
