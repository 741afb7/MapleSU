"""Run the complete production Market ViewModel with JVM Android/repository fixtures."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
from native_toolchain import jdk_tool
sys.path.insert(0, str(ROOT / "tools/specgen"))
from specgen.product import cached_jar

FIXTURES = {
    "Uri.kt": '''package android.net
import java.io.File
data class Uri(val value: String) { companion object { fun fromFile(file: File) = Uri(file.path.replace(92.toChar(), '/')) } }
''',
    "Lifecycle.kt": '''package androidx.lifecycle
import kotlinx.coroutines.*
open class ViewModel { val hostScope = CoroutineScope(SupervisorJob() + Dispatchers.Unconfined) }
val ViewModel.viewModelScope: CoroutineScope get() = hostScope
''',
    "ModeRuntime.kt": '''package dev.maplesu.manager.workmode
object ModeRuntime { var active: WorkMode? = null }
''',
    "InstalledRepository.kt": '''package com.maplesu.core.data.repository
import kotlinx.coroutines.CompletableDeferred
data class Module(val id: String, val version: String, val remove: Boolean = false)
class ModuleRepositoryImpl {
    companion object {
        var calls = 0
        var hold: CompletableDeferred<Unit>? = null
        var result: Result<List<Module>> = Result.success(emptyList())
    }
    suspend fun getModules(): Result<List<Module>> { calls++; hold?.await(); return result }
}
''',
    "MarketRepository.kt": '''package dev.maplesu.manager.market
import java.io.File
import kotlin.coroutines.*
class MapleMarketRepository(context: Any) {
    data class Pending(val progress: (Float) -> Unit, val continuation: Continuation<File>)
    var catalog = MarketCatalog(emptyList())
    var catalogError: Exception? = null
    var downloadError: Exception? = null
    var holdDownloads = false
    var calls = 0
    val pending = mutableListOf<Pending>()
    fun source() = MarketSource("fixture://catalog", "fixture-key", true)
    fun saveSource(url: String, key: String) {}
    fun resetSource() {}
    suspend fun loadCatalog(): MarketCatalog { catalogError?.let { throw it }; return catalog }
    suspend fun changelog(module: MarketModule) = "fixture-changelog"
    suspend fun download(module: MarketModule, progress: (Float) -> Unit): File {
        calls++
        downloadError?.let { throw it }
        if (holdDownloads) return suspendCoroutine { pending += Pending(progress, it) }
        progress(1f)
        return File("/fixture/${module.id}.zip")
    }
    fun complete(index: Int, name: String) { pending[index].continuation.resume(File("/fixture/$name.zip")) }
}
''',
}

TEST = r'''
import com.maplesu.core.ui.screen.maplemarket.MapleMarketViewModel
import com.maplesu.core.data.repository.ModuleRepositoryImpl
import com.maplesu.core.data.repository.Module
import com.maplesu.core.R
import dev.maplesu.manager.market.*
import dev.maplesu.manager.workmode.*
import kotlinx.coroutines.*

private val module = MarketModule("fixture", "Fixture", "Fixture", "1.0", "", "", "MAPLESU", "", "", "",
    emptyList(), "a".repeat(64), 1, listOf("fixture://package"), "", true)
private fun reset(mode: WorkMode?) {
    ModeRuntime.active = mode
    ModuleRepositoryImpl.calls = 0
    ModuleRepositoryImpl.hold = null
    ModuleRepositoryImpl.result = Result.success(listOf(Module("maplesu:installed", "2.0"), Module("maplesu:removed", "1.0", true)))
}
private fun repository() = MapleMarketRepository(Any()).apply { catalog = MarketCatalog(listOf(module)) }
private suspend fun settle(vm: MapleMarketViewModel) { vm.hostScope.coroutineContext[Job]!!.children.toList().joinAll() }
private var count = 0
private var failed = 0
private suspend fun case(name: String, test: suspend () -> Unit) {
    count++
    try { test(); println("PASS $name") }
    catch (error: Throwable) { failed++; println("FAIL $name: $error") }
}
fun main() = runBlocking {
    case("unknown-mode-reads-installed-repository") {
        reset(null)
        val vm = MapleMarketViewModel(repository())
        settle(vm)
        check(ModuleRepositoryImpl.calls == 1)
        check(vm.uiState.value.installedVersions == mapOf("installed" to "2.0"))
    }
    case("lite-mode-reads-installed-repository") {
        reset(WorkMode.LITE)
        val vm = MapleMarketViewModel(repository())
        settle(vm)
        check(ModuleRepositoryImpl.calls == 1)
    }
    case("fixed-ksu-does-not-read-sdk-installed-repository") {
        reset(WorkMode.KSU)
        val vm = MapleMarketViewModel(repository())
        settle(vm)
        check(ModuleRepositoryImpl.calls == 0)
    }
    case("unknown-mode-download-publishes-install-uri") {
        reset(null)
        val repo = repository()
        val vm = MapleMarketViewModel(repo)
        vm.download(module)
        settle(vm)
        check(repo.calls == 1)
        check(vm.uiState.value.downloaded?.value == "/fixture/fixture.zip")
        check(vm.uiState.value.error == null)
    }
    case("lite-download-publishes-install-uri") {
        reset(WorkMode.LITE)
        val repo = repository()
        val vm = MapleMarketViewModel(repo)
        vm.download(module)
        settle(vm)
        check(repo.calls == 1 && vm.uiState.value.downloaded != null)
    }
    case("mode-changing-to-unknown-does-not-discard-completed-download") {
        reset(WorkMode.LITE)
        val repo = repository().apply { holdDownloads = true }
        val vm = MapleMarketViewModel(repo)
        vm.download(module)
        ModeRuntime.active = null
        repo.complete(0, "mode-unknown")
        settle(vm)
        check(vm.uiState.value.downloaded?.value == "/fixture/mode-unknown.zip")
        check(vm.uiState.value.error == null)
    }
    case("fixed-ksu-does-not-start-sdk-market-download") {
        reset(WorkMode.KSU)
        val repo = repository()
        val vm = MapleMarketViewModel(repo)
        vm.download(module)
        settle(vm)
        check(repo.calls == 0 && vm.uiState.value.downloaded == null)
        check(vm.uiState.value.error == "resource:" + R.string.maple_market_runtime_mode_required)
    }
    case("mode-changing-to-fixed-ksu-keeps-real-backend-selection") {
        reset(WorkMode.LITE)
        val repo = repository().apply { holdDownloads = true }
        val vm = MapleMarketViewModel(repo)
        vm.download(module)
        ModeRuntime.active = WorkMode.KSU
        repo.complete(0, "mode-ksu")
        settle(vm)
        check(vm.uiState.value.downloaded == null)
        check(vm.uiState.value.error == "resource:" + R.string.maple_market_runtime_mode_required)
    }
    case("download-inflight-is-not-replayed") {
        reset(WorkMode.LITE)
        val repo = repository().apply { holdDownloads = true }
        val vm = MapleMarketViewModel(repo)
        vm.download(module)
        vm.download(module)
        check(repo.calls == 1)
        repo.complete(0, "single-flight")
        settle(vm)
    }
    case("cancelled-serial-cannot-publish-late-progress-or-uri") {
        reset(WorkMode.LITE)
        val repo = repository().apply { holdDownloads = true }
        val vm = MapleMarketViewModel(repo)
        vm.download(module)
        vm.cancelDownload()
        vm.download(module)
        repo.pending[1].progress(.25f)
        repo.pending[0].progress(.9f)
        check(vm.uiState.value.progress == .25f)
        repo.complete(0, "stale")
        check(vm.uiState.value.downloaded == null && vm.uiState.value.downloadingId == module.id)
        repo.complete(1, "current")
        settle(vm)
        check(repo.calls == 2 && vm.uiState.value.downloaded?.value == "/fixture/current.zip")
    }
    case("source-generation-change-invalidates-old-download") {
        reset(WorkMode.LITE)
        val repo = repository().apply { holdDownloads = true }
        val vm = MapleMarketViewModel(repo)
        vm.download(module)
        check(vm.saveSource("fixture://new", "new-key"))
        repo.pending[0].progress(.8f)
        repo.complete(0, "old-source")
        settle(vm)
        check(vm.uiState.value.downloaded == null && vm.uiState.value.progress == null)
    }
    case("actual-download-integrity-failure-is-shown") {
        reset(null)
        val repo = repository().apply { downloadError = MarketException(MarketErrorCode.DOWNLOAD_INTEGRITY, "fixture-integrity-error") }
        val vm = MapleMarketViewModel(repo)
        vm.download(module)
        settle(vm)
        check(repo.calls == 1 && vm.uiState.value.downloaded == null)
        check(vm.uiState.value.error == "resource:" + R.string.maple_market_runtime_package_failed)
        check(vm.uiState.value.downloadingId == null && vm.uiState.value.progress == null)
    }
    case("real-catalog-installable-contract-is-retained") {
        reset(null)
        val unavailable = module.copy(installable = false)
        val repo = repository().apply { catalog = MarketCatalog(listOf(unavailable)) }
        val vm = MapleMarketViewModel(repo)
        vm.download(unavailable)
        settle(vm)
        check(repo.calls == 0 && vm.uiState.value.downloaded == null)
    }
    case("different-catalog-content-does-not-start-download") {
        reset(null)
        val repo = repository()
        val vm = MapleMarketViewModel(repo)
        vm.download(module.copy(sha256 = "b".repeat(64)))
        settle(vm)
        check(repo.calls == 0)
    }
    case("installed-list-inflight-is-coalesced") {
        reset(null)
        val hold = CompletableDeferred<Unit>()
        ModuleRepositoryImpl.hold = hold
        val vm = MapleMarketViewModel(repository())
        vm.refreshInstalled()
        check(ModuleRepositoryImpl.calls == 1)
        hold.complete(Unit)
        settle(vm)
        check(vm.uiState.value.installedVersions["installed"] == "2.0")
    }
    println("RESULT ($count cases, $failed failures)")
    check(failed == 0)
}
'''


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--before", type=Path)
    args = parser.parse_args()
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=False)
    main = ROOT / "manager/src/main/java"
    paths = [main / "com/maplesu/core/ui/screen/maplemarket/MapleMarketViewModel.kt",
             main / "dev/maplesu/manager/market/MarketModels.kt", main / "dev/maplesu/manager/workmode/WorkMode.kt"]
    snapshots = {p: p.read_bytes() for p in paths}
    selected = dict(snapshots)
    if args.before:
        selected[paths[0]] = args.before.read_bytes()
    sources = []
    for path, content in selected.items():
        target = out / path.name
        target.write_bytes(content)
        sources.append(target)
    resource_ids = sorted(set(re.findall(r"R\.string\.(\w+)", selected[paths[0]].decode("utf-8-sig"))))
    core = "package com.maplesu.core\nobject ksuApp { fun getString(id: Int) = \"resource:$id\" }\nobject R { object string {\n"
    core += "\n".join(f"const val {name} = {index}" for index, name in enumerate(resource_ids, 1)) + "\n} }\n"
    for name, source in {**FIXTURES, "Core.kt": core, "MarketSdkEntryTest.kt": TEST}.items():
        target = out / name
        target.write_text(source, encoding="utf-8")
        sources.append(target)
    deps = [cached_jar(*item) for item in [("org.jetbrains.kotlin", "kotlin-stdlib", "2.4.20"),
            ("org.jetbrains", "annotations", "13.0"), ("org.jetbrains.kotlinx", "kotlinx-coroutines-core-jvm", "1.11.0")]]
    compiler = cached_jar("org.jetbrains.kotlin", "kotlin-compiler-embeddable", "2.4.20")
    java = str(jdk_tool())
    cp = os.pathsep.join(map(str, deps))
    jar = out / "tests.jar"
    commands = [[java, "-Xmx256m", "-cp", os.pathsep.join(map(str, [compiler, *deps])),
                 "org.jetbrains.kotlin.cli.jvm.K2JVMCompiler", "-no-stdlib", "-no-reflect", "-nowarn", "-jvm-target", "21",
                 "-classpath", cp, "-d", str(jar), *map(str, sources)],
                [java, "-Xmx128m", "-cp", str(jar) + os.pathsep + cp, "MarketSdkEntryTestKt"]]
    runs = []
    for label, command in zip(["compile", "test"], commands):
        result = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=55)
        log = result.stdout + result.stderr
        (out / (label + ".log")).write_text(log, encoding="utf-8")
        runs.append({"phase": label, "exitCode": result.returncode, "command": command})
        print(log)
        if result.returncode:
            break
    stable = all(p.read_bytes() == content for p, content in snapshots.items())
    report = {"passed": result.returncode == 0 and stable, "sourceUnchanged": stable, "runs": runs,
              "selectedSourceSha256": {str(p): hashlib.sha256(content).hexdigest() for p, content in selected.items()},
              "compiledInputSha256": {str(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in sources},
              "sourceOrigins": "before ViewModel snapshot" if args.before else "current production",
              "deviceAccess": False, "apkBuilt": False,
              "scope": "Full production MapleMarketViewModel, MarketModels and WorkMode. Android Uri, lifecycle scope and repository I/O are JVM fixtures. Real coroutines drive mode changes, cancellation-insensitive late callback, serial/generation checks and in-flight deduplication."}
    (out / "RESULT.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    raise SystemExit(0 if report["passed"] else result.returncode or 1)


if __name__ == "__main__":
    main()
