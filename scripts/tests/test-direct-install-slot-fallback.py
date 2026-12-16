"""Execute the complete production source resolver and real image readers on the host JVM."""
import argparse, hashlib, json, os, subprocess, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools/specgen"))
from specgen import product

def block(text, signature):
    start=text.index(signature);end=text.index("{",start);depth=1;end+=1
    while depth:
        depth+=(text[end]=="{")-(text[end]=="}");end+=1
    return text[start:end]

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out",type=Path,required=True)
    args=parser.parse_args();out=args.out.resolve();out.mkdir(parents=True,exist_ok=False)
    product.HOST_CACHE=out.parent/"product-cache"
    java,host,classpath=product._host_runtime()
    base=ROOT/"manager/src/main/java"
    installer=base/"dev/maplesu/manager/installer"
    deps=[host, *[product.cached_jar(*row) for row in [
        ("junit","junit","4.13.2"),("org.hamcrest","hamcrest-core","1.3")]]]
    cp=os.pathsep.join([*map(str,deps),classpath])
    compiler=product.cached_jar("org.jetbrains.kotlin","kotlin-compiler-embeddable","2.4.20")
    coroutines=product.cached_jar("org.jetbrains.kotlinx","kotlinx-coroutines-core-jvm","1.11.0")
    diagnostic=installer/"InstallerFailureDiagnostic.kt"
    result=installer/"InstallerTaskResult.kt"
    boundaries=out/"ExactRestoreBoundary.kt"
    boundaries.write_text("""package dev.maplesu.manager.installer
import java.io.File
data class BaselinePatchEvidence(val readable:Boolean,val marker:Boolean?,val uapi:Int?,val detail:String)
class RamdiskBaselineCleanliness {
 fun verify(images:Map<String,File>,sizes:Map<String,Long>,evidence:BaselinePatchEvidence):CleanReport =
  error("EXACT_FACTORY_BASELINE_IS_NOT_AN_INSTALL_PREREQUISITE")
}
class CleanReport(val clean:Boolean,val patchMarkers:Markers,val avbTailPreserved:Map<String,Boolean>)
class Markers(val allAbsent:Boolean)
"""+block(result.read_text(encoding="utf-8-sig"),"internal enum class ImageRestorationKind")+
"\n"+block(diagnostic.read_text(encoding="utf-8-sig"),"internal fun rethrowInstallerCancellation"),encoding="utf-8")
    sources=[installer/(n+".kt") for n in ["InstallerSnapshot","StockBackupResolver","StockOriginalResolver"]]
    sources += [base/"dev/maplesu/manager/workmode/migration/MigrationPaths.kt",base/"dev/maplesu/manager/workmode/migration/MigrationTypes.kt",boundaries,
        ROOT/"manager/src/test/java/dev/maplesu/manager/installer/DirectInstallSlotFallbackTest.kt"]
    historical_source=ROOT/"manager/src/test/java/dev/maplesu/manager/installer/StockOriginalResolverTest.kt"
    historical=historical_source.read_text(encoding="utf-8-sig")
    slots=historical[:historical.index("    @Test fun exactReceiptRestoresBeforeTryingAnotherSlot")]
    slots=slots.replace("class StockOriginalResolverTest", "class DirectInstallHistoricalSlotTest", 1)
    for signature in ["private fun fixture(", "private fun assertError("]:
        slots += "\n" + block(historical, signature)
    if "private fun markedFixture(" in historical:
        slots += "\n" + block(historical, "private fun markedFixture(")
    slots += "\n" + historical[historical.index("    private class Fixture("):]
    historical_test=out/"DirectInstallHistoricalSlotTest.kt"
    historical_test.write_text(slots,encoding="utf-8")
    sources.append(historical_test)
    jar=out/"tests.jar"
    commands=[[java,"-Dfile.encoding=UTF-8","-Xmx768m","-cp",os.pathsep.join([str(compiler),str(coroutines),cp]),
        "org.jetbrains.kotlin.cli.jvm.K2JVMCompiler",*product.JVM_FLAGS,"-Xfriend-paths="+str(host),
        "-classpath",cp,"-d",str(jar),*map(str,sources)],
        [java,"-Dfile.encoding=UTF-8","-Xmx512m","-cp",str(jar)+os.pathsep+cp,
        "org.junit.runner.JUnitCore","dev.maplesu.manager.installer.DirectInstallSlotFallbackTest",
        "dev.maplesu.manager.installer.DirectInstallHistoricalSlotTest"]]
    executions=[]
    for i,command in enumerate(commands):
        process=subprocess.run(command,cwd=ROOT/"manager",capture_output=True,timeout=240)
        raw=process.stdout+process.stderr;(out/("step-"+str(i)+".log")).write_bytes(raw)
        print(raw.decode("utf-8",errors="replace"),flush=True)
        executions.append(dict(argv=command,exitCode=process.returncode))
        if process.returncode:break
    inputs=[*sources,diagnostic,result,historical_source,Path(__file__)]
    record=dict(passed=len(executions)==2 and all(x["exitCode"]==0 for x in executions),executions=executions,
        sourceSha256={str(p):hashlib.sha256(p.read_bytes()).hexdigest() for p in inputs},
        scope="Complete StockOriginalResolver and StockBackupResolver, actual Ultra host classes and image parser/rebuilder; exact factory-baseline boundary must not be reached.",
        deviceExecuted=False,partitionWrites=False)
    (out/"RESULT.json").write_text(json.dumps(record,indent=2)+"\n",encoding="utf-8")
    return executions[-1]["exitCode"]

if __name__=="__main__":raise SystemExit(main())
