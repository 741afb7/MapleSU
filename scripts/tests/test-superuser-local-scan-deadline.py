"""Exercise the production Repository entry and local label scan with real coroutines."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'tools/specgen'))
from specgen.product import cached_jar
sys.path.insert(0, str(ROOT / 'tools'))
from native_toolchain import jdk_tool


def section(text, first, following):
    start = text.index(first)
    return text[start:text.index(following, start)]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', required=True, type=Path)
    args = parser.parse_args()
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=False)
    sources = out / 'sources'
    sources.mkdir()
    base = ROOT / 'manager/src/main/java'
    repo = base / 'com/maplesu/core/data/repository/SuperUserRepositoryImpl.kt'
    bounded = base / 'dev/maplesu/manager/runtime/BoundedPageRead.kt'
    inputs = [repo, bounded, Path(__file__)]
    hashes = {p.relative_to(ROOT).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() for p in inputs}
    text = repo.read_text(encoding='utf-8')
    def write(name, value):
        (sources / name).write_text(value, encoding='utf-8')
    write('BoundedPageRead.kt', bounded.read_text(encoding='utf-8'))
    entry = section(text, '    override suspend fun getAppList()', '    private suspend fun readAppList()')
    local = section(text, '    private fun loadHookAppList()', '    private fun readHookSnapshot()') if '    private fun loadHookAppList()' in text else section(text, '    private suspend fun loadHookAppList()', '    private fun readHookSnapshot()')
    read_hook = section(text, '    private fun readHookSnapshot()', '    /**\n     * KSU')
    queue = next(line for line in text.splitlines() if 'private val appReads =' in line)
    write('Repository.kt', '''package com.maplesu.core.data.repository
import android.content.pm.*
import com.maplesu.core.Natives
import com.maplesu.core.ksuApp
import com.maplesu.core.data.model.*
import dev.maplesu.manager.runtime.*
import dev.maplesu.manager.runtime.authorization.*
import dev.maplesu.manager.workmode.*
import kotlinx.coroutines.*
private data class ActivationReadScope(val activation: Any, val inputs: Any?)
private class HookAuthorityReadException(message: String): IllegalStateException(message), PageReadFailure { override val retryablePageRead = false }
interface RepositoryPort { suspend fun getAppList(): Result<Pair<List<AppInfo>, List<Int>>> }
class SuperUserRepositoryImpl: RepositoryPort {
    companion object {
''' + queue + '''
    }
''' + entry + '''
    // Android routing is fixed to the live Manager authority for this fixture.
    private suspend fun readAppList(): Result<Pair<List<AppInfo>, List<Int>>> = runCatching { loadHookAppList() }
''' + local + read_hook + '\n}\n')
    write('Android.kt', '''package android.content.pm
import fixture.State
class ApplicationInfo(val uid: Int, val flags: Int = FLAG_HAS_CODE) {
    companion object { const val FLAG_HAS_CODE = 4 }
    fun loadLabel(pm: PackageManager): CharSequence {
        State.labels++
        State.labelStarted.countDown()
        if (State.slowLabels && State.labels == 1) Thread.sleep(5_300L)
        State.releaseLabels?.await()
        return "label-$uid"
    }
}
class PackageInfo(val packageName: String, val applicationInfo: ApplicationInfo?)
class PackageManager {
    fun getInstalledPackages(flags: Int) = listOf(PackageInfo("fixture.one", ApplicationInfo(10553)), PackageInfo("fixture.two", ApplicationInfo(10554)))
}
''')
    write('Core.kt', '''package com.maplesu.core
object Natives { data class Profile(val name: String, val currentUid: Int, val allowSu: Boolean) }
class App { val packageManager = android.content.pm.PackageManager(); val applicationInfo = android.content.pm.ApplicationInfo(10498) }
val ksuApp = App()
''')
    write('Models.kt', '''package com.maplesu.core.data.model
const val WEBVIEW_ZYGOTE_UID = 1053
data class AppInfo(val label: String, val packageInfo: android.content.pm.PackageInfo, val profile: com.maplesu.core.Natives.Profile, val authorizationStale: Boolean, val authorizationPending: Boolean) {
    var currentDeliveryRead: Any? = null
}
''')
    write('Mode.kt', '''package dev.maplesu.manager.workmode
enum class WorkMode { LITE }
object ModeRuntime { var active: WorkMode? = WorkMode.LITE; var activation = Any() }
''')
    write('Authority.kt', '''package dev.maplesu.manager.runtime.authorization
import com.maplesu.core.*
import dev.maplesu.manager.runtime.PageReadDeadline
import fixture.State
class AndroidApplicationIdentities(app: App) { fun read(uid: Int) = uid }
class HookAppListSnapshot {
    val pendingApply = false
    fun profile(name: String, uid: Int) = Natives.Profile(name, uid, true)
    fun isStale(name: String, uid: Int) = false
    companion object {
        fun read(snapshot: () -> HookAppListSnapshot, identityOf: (Int) -> Int) = snapshot()
    }
}
object SuperuserControl {
    data class Read(val snapshot: HookAppListSnapshot?, val code: String? = null, val detail: String = "")
    fun snapshotDetailed(app: App): Read {
        State.authorityReads++
        State.nativeDeadline = PageReadDeadline.currentNanos()
        return if (State.failAuthority) Read(null, "SDK_ROOT_DENIED:-19997", "native-receipt") else Read(HookAppListSnapshot())
    }
}
object ManagerAuthorizations { fun currentDeliveryRead(app: App): Any { State.uidReads++; return Any() } }
''')
    write('Executor.kt', '''package dev.maplesu.manager.runtime
class HookRootExecutor { fun available() = false; companion object { fun production(app: com.maplesu.core.App) = HookRootExecutor() } }
''')
    write('Test.kt', '''package fixture
import com.maplesu.core.data.repository.SuperUserRepositoryImpl
import dev.maplesu.manager.workmode.ModeRuntime
import kotlinx.coroutines.*
import java.util.concurrent.CountDownLatch
object State {
    var labels = 0; var authorityReads = 0; var uidReads = 0; var nativeDeadline: Long? = null
    var failAuthority = false; var slowLabels = false
    var labelStarted = CountDownLatch(1); var releaseLabels: CountDownLatch? = null
    fun reset() { labels=0; authorityReads=0; uidReads=0; nativeDeadline=null; failAuthority=false; slowLabels=false; labelStarted=CountDownLatch(1); releaseLabels=null; ModeRuntime.activation=Any() }
}
fun main() = runBlocking {
    State.reset(); State.slowLabels = true
    val cold = SuperUserRepositoryImpl().getAppList()
    check(cold.isSuccess) { "Healthy full authority followed by cold local labels became ${cold.exceptionOrNull()}" }
    check(State.authorityReads == 1 && State.uidReads == 1 && cold.getOrThrow().first.size == 2)
    check(State.nativeDeadline != null) { "Actual authority lost its SDK deadline" }
    println("PASS cold labels retain full authority, single SDK read and complete rows")
    State.reset(); State.failAuthority = true
    val denied = SuperUserRepositoryImpl().getAppList()
    check(denied.exceptionOrNull()?.message == "SDK_ROOT_DENIED:-19997\\nnative-receipt")
    check(State.authorityReads == 1 && State.labels == 0 && State.uidReads == 0)
    println("PASS original authority error remains failure with zero metadata projection")
    State.reset(); State.releaseLabels = CountDownLatch(1)
    val interrupted = async(Dispatchers.IO) { SuperUserRepositoryImpl().getAppList() }
    withContext(Dispatchers.IO) { State.labelStarted.await() }
    interrupted.cancelAndJoin(); State.releaseLabels!!.countDown()
    delay(100)
    check(State.labels == 1) { "Cancelled scan continued loading ${State.labels} labels" }
    println("PASS cancelled page stops before the next local label")
    State.reset(); State.releaseLabels = CountDownLatch(1)
    val retired = async(Dispatchers.IO) { SuperUserRepositoryImpl().getAppList() }
    withContext(Dispatchers.IO) { State.labelStarted.await() }
    ModeRuntime.activation = Any(); State.releaseLabels!!.countDown()
    val stale = retired.await()
    check(stale.exceptionOrNull()?.message == "PAGE_QUERY_CONTEXT_CHANGED")
    check(State.labels == 1) { "Retired activation continued loading ${State.labels} labels" }
    println("PASS retired activation stops local work without publishing stale authority")
    println("checks=4 failures=0")
}
''')
    deps = [cached_jar(*c) for c in [('org.jetbrains.kotlin', 'kotlin-stdlib', '2.4.20'), ('org.jetbrains', 'annotations', '13.0'), ('org.jetbrains.kotlinx', 'kotlinx-coroutines-core-jvm', '1.11.0')]]
    compiler = cached_jar('org.jetbrains.kotlin', 'kotlin-compiler-embeddable', '2.4.20')
    java = str(jdk_tool())
    jar = out / 'test.jar'
    cp = os.pathsep.join(map(str, deps))
    commands = [('compile', [java, '-Xmx256m', '-cp', os.pathsep.join(map(str, [compiler, *deps])), 'org.jetbrains.kotlin.cli.jvm.K2JVMCompiler', '-no-stdlib', '-no-reflect', '-nowarn', '-jvm-target', '21', '-classpath', cp, '-d', str(jar), *map(str, sources.glob('*.kt'))]), ('test', [java, '-Xmx128m', '-cp', str(jar) + os.pathsep + cp, 'fixture.TestKt'])]
    steps = []
    for label, command in commands:
        result = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=55)
        output = result.stdout + result.stderr
        (out / (label + '.log')).write_text(output, encoding='utf-8')
        steps.append(dict(label=label, exitCode=result.returncode, argv=command))
        print(label, result.returncode, output, flush=True)
        if result.returncode: break
    stable = all(hashlib.sha256((ROOT / p).read_bytes()).hexdigest() == sha for p, sha in hashes.items())
    passed = len(steps) == 2 and all(item['exitCode'] == 0 for item in steps) and stable
    (out / 'RESULT.json').write_text(json.dumps(dict(passed=passed, utc=datetime.now(timezone.utc).isoformat(), inputsUnchanged=stable, sourceSha256=hashes, commands=steps, scope='Real getAppList/loadHookAppList/readHookSnapshot and full production BoundedPageRead; Android routing and native result are explicit fixtures.'), indent=2) + '\n', encoding='utf-8')
    return 0 if passed else 1


if __name__ == '__main__':
    raise SystemExit(main())
