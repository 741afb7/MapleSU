"""Execute production diagnostics, localization and the FlashScreen log expression."""
import argparse, hashlib, json, os, subprocess, sys
from pathlib import Path
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools/specgen"))
from specgen.product import cached_jar
sys.path.insert(0, str(ROOT / "tools"))
from native_toolchain import jdk_tool

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--out",type=Path,required=True)
    args=parser.parse_args()
    out=args.out.resolve();out.mkdir(parents=True,exist_ok=False)
    base=ROOT/"manager/src/main/java"
    screen=base/"com/maplesu/core/ui/screen/flash/FlashScreen.kt"
    expression=next(line.strip() for line in screen.read_text(encoding="utf-8-sig").splitlines()
        if line.strip().startswith(("text = progress.text", "text = flashLogText(")))
    boundary=out/"ScreenLog.kt"
    boundary.write_text("""package dev.maplesu.manager.installer
import com.maplesu.core.ui.screen.flash.*
data class LogResult(val err:String)
data class LogProgress(val text:String,val result:LogResult?)
fun screenLog(log:String,error:String):String {
val progress=LogProgress(log,LogResult(error));var text=""
"""+expression+"\nreturn text\n}\n",encoding="utf-8")
    bootstrap=out/"RootServiceBootstrap.kt"
    bootstrap.write_text("""package dev.maplesu.manager.runtime
object RootServiceBootstrap {
data class Result(val code:Int)
class Failure(val result:Result=Result(1)):RuntimeException()
}
""",encoding="utf-8")
    client=out/"InstallerServiceClient.kt"
    client.write_text("""package dev.maplesu.manager.installer
object InstallerServiceClient { class AuthorizationFailure(cause:Throwable):RuntimeException(cause) }
""",encoding="utf-8")
    errno=out/"ErrnoException.kt"
    errno.write_text("""package android.system
class ErrnoException(functionName:String, val errno:Int):Exception("$functionName failed: errno=$errno")
""",encoding="utf-8")
    sources=[base/"dev/maplesu/manager/installer/InstallerFailureDiagnostic.kt",
        base/"com/maplesu/core/ui/util/OperationErrorText.kt",
        ROOT/"scripts/fixtures/installer-prepare-feedback/InstallerPreparationFailureTest.kt",
        ROOT/"manager/src/test/java/dev/maplesu/manager/installer/InstallerFailureDiagnosticTest.kt",
        boundary,bootstrap,client,errno]
    feedback=base/"com/maplesu/core/ui/screen/flash/FlashFeedback.kt"
    if feedback.exists():sources.append(feedback)
    else:boundary.write_text(boundary.read_text().replace("import com.maplesu.core.ui.screen.flash.*",""),encoding="utf-8")
    additional=ROOT/"scripts/fixtures/installer-prepare-feedback/InstallerPreparationReceiptTest.kt"
    if additional.exists():sources.append(additional)
    deps=[cached_jar(*row) for row in [
        ("org.jetbrains.kotlin","kotlin-stdlib","2.4.20"),("org.jetbrains","annotations","13.0"),
        ("org.jetbrains.kotlinx","kotlinx-coroutines-core-jvm","1.11.0"),("junit","junit","4.13.2"),
        ("org.hamcrest","hamcrest-core","1.3")]]
    compiler=cached_jar("org.jetbrains.kotlin","kotlin-compiler-embeddable","2.4.20")
    cp=os.pathsep.join(map(str,deps));java=str(jdk_tool("java"));jar=out/"tests.jar"
    commands=[[java,"-Dfile.encoding=UTF-8","-Xmx512m","-cp",os.pathsep.join(map(str,[compiler,*deps])),
        "org.jetbrains.kotlin.cli.jvm.K2JVMCompiler","-no-stdlib","-no-reflect","-jvm-target","17",
        "-classpath",cp,"-d",str(jar),*map(str,sources)],
        [java,"-Dfile.encoding=UTF-8","-cp",str(jar)+os.pathsep+cp,"org.junit.runner.JUnitCore",
        "dev.maplesu.manager.installer.InstallerPreparationFailureTest",
        "dev.maplesu.manager.installer.InstallerFailureDiagnosticTest"]]
    if additional.exists():commands[1].append("dev.maplesu.manager.installer.InstallerPreparationReceiptTest")
    rows=[]
    for i,command in enumerate(commands):
        result=subprocess.run(command,cwd=ROOT,capture_output=True,timeout=90)
        (out/f"step-{i}.log").write_bytes(result.stdout+result.stderr)
        print((result.stdout+result.stderr).decode("utf-8",errors="replace"),flush=True)
        rows.append(dict(argv=command,exitCode=result.returncode))
        if result.returncode:break
    inputs=[*sources,screen,Path(__file__)]
    (out/"RESULT.json").write_text(json.dumps(dict(passed=len(rows)==2 and all(r["exitCode"]==0 for r in rows),
        steps=rows,inputs=[dict(path=str(p),sha256=hashlib.sha256(p.read_bytes()).hexdigest()) for p in inputs],
        deviceExecuted=False),indent=2)+"\n",encoding="utf-8")
    return rows[-1]["exitCode"]

if __name__=="__main__":raise SystemExit(main())
