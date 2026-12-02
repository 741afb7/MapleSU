"""Run the carrier and native callback-source regressions against the actual host runtime."""
import argparse, hashlib, json, os
from pathlib import Path
import subprocess, sys
ROOT=Path(__file__).resolve().parents[2]
sys.dont_write_bytecode=True
sys.path.insert(0,str(ROOT/'tools/specgen'))
from specgen.product import cached_jar
def identity(path):
 p=Path(path).resolve(strict=True)
 with p.open('rb') as f:h=hashlib.file_digest(f,'sha256').hexdigest()
 return dict(path=str(p),bytes=p.stat().st_size,sha256=h)
def main():
 p=argparse.ArgumentParser();p.add_argument('--runtime-receipt',type=Path,required=True);p.add_argument('--out',type=Path,required=True);p.add_argument('--expect-red',action='store_true');a=p.parse_args()
 r=json.loads(a.runtime_receipt.read_bytes());rt=r['runtime']
 for x in [rt['jar'],*r['sourceInputs'],*r['dependencies']]:assert identity(x['path'])==x,x
 a.out.mkdir(parents=True,exist_ok=False)
 classes=['UltraKernelManagerClaimCarrierTest','UltraKernelBtfSessionCallbackTest','UltraKernelBtfCallerInstructionTest','UltraKernelBtfColdFlushCallerTest']
 paths=[ROOT/('manager/src/test/java/dev/maplesu/manager/ultrakernel/'+n+'.kt') for n in ['UltraKernelKallsymsLayoutTest',*classes]]
 junit=cached_jar('junit','junit','4.13.2');hamcrest=cached_jar('org.hamcrest','hamcrest-core','1.3');jar=a.out/'tests.jar'
 cp=os.pathsep.join(map(str,(rt['jar']['path'],rt['classpath'],junit,hamcrest)))
 commands=[[rt['java']['path'],'-Xmx768m','-cp',os.pathsep.join(x['path'] for x in r['compilerDependencies']),'org.jetbrains.kotlin.cli.jvm.K2JVMCompiler','-no-stdlib','-no-reflect','-jvm-target','17','-Xfriend-paths='+rt['jar']['path'],'-classpath',cp,'-d',str(jar),*map(str,paths)],[rt['java']['path'],'-Xmx768m','-cp',str(jar)+os.pathsep+cp,'org.junit.runner.JUnitCore',*['dev.maplesu.manager.ultrakernel.'+n for n in classes]]]
 receipt=dict(runtime=identity(a.runtime_receipt),sources=[identity(x) for x in paths],expectedRed=a.expect_red,commands=[])
 for i,cmd in enumerate(commands):
  result=subprocess.run(cmd,capture_output=True,timeout=180);log=a.out/(str(i)+'.log');log.write_bytes(result.stdout+result.stderr);receipt['commands'].append(dict(argv=cmd,exitCode=result.returncode,log=identity(log)));print(log.read_text(encoding='utf-8',errors='replace'),end='',flush=True)
  if i==0 and result.returncode:break
 receipt['passed']=len(receipt['commands'])==2 and receipt['commands'][0]['exitCode']==0 and ((receipt['commands'][1]['exitCode']!=0) if a.expect_red else receipt['commands'][1]['exitCode']==0)
 (a.out/'RESULT.json').write_text(json.dumps(receipt,indent=2)+'\n');return 0 if receipt['passed'] else 1
if __name__=='__main__':raise SystemExit(main())
