"""Run complete production upgrade and installer with SDK/Android boundary fixtures."""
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
sys.path.insert(0,str(ROOT/'tools'))
from native_toolchain import jdk_tool
sys.path.insert(0,str(ROOT/'tools/specgen'))
from specgen.product import cached_jar

def replace(text, old, new):
    assert text.count(old)==1, old
    return text.replace(old,new)

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out',type=Path,required=True)
    parser.add_argument('--before',type=Path)
    args=parser.parse_args(); out=args.out.resolve(); out.mkdir(parents=True,exist_ok=True)
    base=ROOT/'manager/src/main/java/dev/maplesu/manager/runtime/ultra'
    fixture=ROOT/'manager/src/test/resources/ultra-upgrade-jvm'
    names=['UltraEnvironmentUpgrade.kt','UltraEnvironmentInstaller.kt','UltraEnvironmentUpgradePolicy.kt','UltraLegacyCredential.kt','UltraSdkUpgradeRequirement.kt']
    sources=[(args.before/n if args.before and (args.before/n).is_file() else base/n) for n in names]
    tests=ROOT/'manager/src/test/resources/sdk-legacy-migration-jvm/MigrationRegression.kt'
    boundary=ROOT/'manager/src/test/resources/sdk-legacy-migration-jvm/Boundary.kt'
    files=[p for p in fixture.glob('*.kt') if p.name not in ['LegacyUpgradeRegression.kt','Fixtures.kt','Action.kt']]
    inputs=sources+files+[tests,boundary,fixture/'Fixtures.kt',fixture/'Action.kt',Path(__file__)]
    hashes={str(p):hashlib.sha256(p.read_bytes()).hexdigest() for p in inputs}
    generated=[]
    for p in files:
        text=p.read_text(encoding='utf-8-sig')
        if p.name=='Deadline.kt':
            text=replace(text,'object PageReadDeadline {','object PageReadDeadline { fun currentNanos(): Long? = null;')
        if p.name=='RootKeyStore.kt':
            text=replace(text,'fun clearLegacy(context: Context) { dev.maplesu.manager.runtime.ultra.Fixture.calls += "clear-legacy" }','fun clearLegacy(context: Context) { dev.maplesu.manager.runtime.ultra.Fixture.calls += "clear-legacy"; context.getSharedPreferences("maplesu-ultra",0).edit().remove("rootKey").remove("keyVerified").remove("keyVerifiedFor").commit(); dev.maplesu.manager.runtime.ultra.Fixture.onCall?.invoke("clear-legacy",dev.maplesu.manager.runtime.ultra.UltraRuntimeClient()) }')
        q=out/p.name; q.write_text(text,encoding='utf-8'); generated.append(q)
    original=(fixture/'Fixtures.kt').read_text(encoding='utf-8-sig')
    start=original.index('class UltraInstalledKernelObservation')
    finish=original.index('object UltraSdkLogging')
    kernel=out/'KernelObservation.kt'; kernel.write_text('package dev.maplesu.manager.runtime.ultra\n'+original[start:finish]+'\nobject UltraSdkLogging { fun redact(value:String?)=value.orEmpty() }\n',encoding='utf-8'); generated.append(kernel)
    ksu=ROOT/'manager/src/main/java/com/maplesu/core/ui/util/KsuCli.kt'
    text=ksu.read_text(encoding='utf-8-sig'); start=text.index('internal fun installUltraKernelUpdate('); end=text.index('/** A builder can stop before any write')
    kernelentry=out/'KernelUpgradeEntry.kt'; kernelentry.write_text('package com.maplesu.core.ui.util\nimport dev.maplesu.manager.workmode.ModeRuntime\nimport dev.maplesu.manager.installer.*\nimport java.io.File\nimport android.util.Log\nprivate const val TAG="fixture"\n'+text[start:end],encoding='utf-8'); generated.append(kernelentry)
    hashes[str(ksu)]=hashlib.sha256(ksu.read_bytes()).hexdigest()
    deps=[cached_jar(*c) for c in [('org.jetbrains.kotlin','kotlin-stdlib','2.4.20'),('org.jetbrains','annotations','13.0'),('org.jetbrains.kotlinx','kotlinx-coroutines-core-jvm','1.11.0'),('junit','junit','4.13.2'),('org.hamcrest','hamcrest-core','1.3')]]
    compiler=cached_jar('org.jetbrains.kotlin','kotlin-compiler-embeddable','2.4.20'); java=jdk_tool('java'); classes=out/'classes'; classes.mkdir(exist_ok=True)
    cp=os.pathsep.join(map(str,[classes,*deps])); commands=[('compile',[str(java),'-Xmx256m','-cp',os.pathsep.join(map(str,[compiler,*deps])),'org.jetbrains.kotlin.cli.jvm.K2JVMCompiler','-no-stdlib','-no-reflect','-nowarn','-jvm-target','21','-classpath',cp,'-d',str(classes),*map(str,sources+generated+[boundary,tests])]),('test',[str(java),'-Xmx128m','-cp',cp,'org.junit.runner.JUnitCore','dev.maplesu.manager.runtime.ultra.MigrationRegression'])]
    steps=[]; output=''
    for label,cmd in commands:
        r=subprocess.run(cmd,cwd=ROOT,capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=55)
        output=r.stdout+r.stderr; (out/(label+'.log')).write_text(output,encoding='utf-8'); steps.append({'label':label,'exitCode':r.returncode,'argv':cmd}); print(label,r.returncode,output,flush=True)
        if r.returncode: break
    stable=all(hashlib.sha256(Path(p).read_bytes()).hexdigest()==sha for p,sha in hashes.items()); passed=len(steps)==2 and all(s['exitCode']==0 for s in steps) and stable
    match=re.search(r'OK \((\d+) tests?\)',output)
    receipt={'passed':passed,'utc':datetime.now(timezone.utc).isoformat(),'before':bool(args.before),'sourceSha256':hashes,'inputsUnchanged':stable,'tests':int(match[1]) if match else None,'commands':steps,'scope':'Complete production UltraEnvironmentUpgrade, UltraEnvironmentInstaller, version policy, legacy record, and upgrade requirement; Android, SDK/native requests, identity reader, carrier writer and authorization are boundary fixtures. No device acceptance.'}
    (out/'RESULT.json').write_text(json.dumps(receipt,ensure_ascii=False,indent=2)+'\n',encoding='utf-8'); return 0 if passed else 1
if __name__=='__main__': raise SystemExit(main())
