"""Execute production Module UI getters and action-entry function slices on the JVM.

The repository and Android/Compose boundaries are fixtures. This verifies action
admission and real in-flight state only; it does not qualify SDK/device effects.
"""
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


def function(source, declaration):
    start = source.index(declaration)
    cursor = source.index("{", start)
    depth = 1
    end = cursor + 1
    while depth:
        if source[end] == "{":
            depth += 1
        elif source[end] == "}":
            depth -= 1
        end += 1
    return source[start:end]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--baseline-dir", type=Path)
    args = parser.parse_args()
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=False)
    names = ["screen/module/ModuleUiState.kt", "screen/module/ModuleMaterial.kt",
             "screen/module/ModuleMiuix.kt", "viewmodel/ModuleViewModel.kt",
             "screen/module/ModuleAsyncState.kt"]
    paths = [ROOT / "manager/src/main/java/com/maplesu/core/ui" / name for name in names]
    snapshots = {path: path.read_bytes() for path in paths}
    selected = dict(snapshots)
    if args.baseline_dir:
        for path in paths:
            baseline = args.baseline_dir / ("before-" + path.name)
            if baseline.is_file():
                selected[path] = baseline.read_bytes()
    texts = [selected[path].decode("utf-8-sig") for path in paths]
    getters = texts[0].split("    val recoveryOnly:", 1)[1].split("    val emptyStateMessage:", 1)[0]
    getters = "    val recoveryOnly:" + getters
    toggles = []
    actions = []
    for text in texts[1:3]:
        expression = re.search(r"enabled = ([^\n]+module\.canToggle[^\n]+),", text)
        if not expression:
            raise ValueError("Missing complete module toggle enabled expression")
        toggles.append(expression[1].strip())
        action = re.search(r"if \(([^\n]*actionsAvailable && module\.hasActionScript)\) \{", text)
        if not action:
            raise ValueError("Missing complete module action condition")
        actions.append(action[1].strip())
    vm = texts[3]
    fetch = function(vm, "    fun fetchModuleList(")
    toggle = function(vm, "    fun toggleModule(")
    harness = r'''
import kotlinx.coroutines.*
import kotlinx.coroutines.flow.*
import com.maplesu.core.ui.screen.module.ModuleRequestGeneration
import com.maplesu.core.ui.screen.module.PendingModuleOperations

enum class WorkMode { LITE, KSU }
object ModeRuntime { var active: WorkMode? = null; var activation: Any = Any() }
object SystemClock { fun elapsedRealtime() = 0L }
object Log { fun i(tag: String, text: String) {}; fun w(tag: String, text: String, error: Throwable) {} }
object R { object string { const val module_failed_to_disable = 1; const val module_failed_to_enable = 2 } }
data class Module(val id: String, val canToggle: Boolean = false, val remove: Boolean = false, val enabled: Boolean = false,
    val hasActionScript: Boolean = true)
data class UiState(val modules: List<Module> = emptyList(), val moduleList: List<Module> = emptyList(),
    val isUltra: Boolean = false, val isSafeMode: Boolean = false, val magiskInstalled: Boolean = false,
    val modeResolved: Boolean = false, val hasLoaded: Boolean = false, val isRefreshing: Boolean = false,
    val pending: Boolean = false, val loadError: Throwable? = null) {
GETTERS
}
fun UiState.withModuleReadContextReset() = copy(modules = emptyList(), moduleList = emptyList(), hasLoaded = false)
fun UiState.withModulePending(reason: String) = copy(pending = true)
fun UiState.withModuleLoadResult(result: Result<List<Module>>) = copy(loadError = result.exceptionOrNull(), hasLoaded = true)
sealed interface ModuleLoadDecision { data object Fetch: ModuleLoadDecision; data class Wait(val reason: String): ModuleLoadDecision }
class StartupGate { var requests = 0; fun onLoadRequested(): ModuleLoadDecision { requests++; return ModuleLoadDecision.Wait("not-ready") }; fun onTerminal() {} }
class Repo { var calls = 0; var result = Result.success(true); suspend fun toggleModule(id: String, enabled: Boolean): Result<Boolean> { calls++; return result } }
class Harness {
    val _uiState = MutableStateFlow(UiState())
    val repo = Repo()
    val startupGate = StartupGate()
    private val refreshRequests = ModuleRequestGeneration()
    private val viewModelScope = CoroutineScope(SupervisorJob() + Dispatchers.Unconfined)
    var fetchJob: Job? = null
    var fetchActivation: Any? = null
    var fetchOperationGeneration = 0L
    var moduleOperationGeneration = 0L
    var fetchCheckUpdate = false
    var fetchResort = false
    var fetchListPending = false
    var moduleListActivation: Any? = ModeRuntime.activation
    var moduleListReadScope: Any? = null
    var listCalls = 0
    var waits = 0
    var listBlock: CompletableDeferred<Unit>? = null
    var listFailure: Exception? = null
    var operationFailure: Throwable? = null
    fun updateModuleList() {}
    fun awaitEnvironmentWiring(reason: String) { waits++ }
    suspend fun loadModuleList(resort: Boolean, request: Long): Boolean { listCalls++; listBlock?.await(); listFailure?.let { throw it }; return true }
    suspend fun syncModuleUpdateInfo(modules: List<Module>) {}
    fun runModuleOperation(module: Module, failureMessage: Int, enabled: Boolean?, operation: suspend () -> Result<Boolean>) {
        operationFailure = runBlocking { operation().exceptionOrNull() }
    }
    companion object { const val TAG = "fixture" }
FETCH
TOGGLE
}
private const val ULTRA_ID_PREFIX = "maplesu:"
fun materialEnabled(module: Module, isPending: Boolean, recoveryOnly: Boolean = true): Boolean = MATERIAL
fun miuixEnabled(module: Module, isPending: Boolean, recoveryOnly: Boolean = true): Boolean = MIUIX
fun materialAction(module: Module, actionsAvailable: Boolean, recoveryOnly: Boolean = true): Boolean = MATERIAL_ACTION
fun miuixAction(module: Module, actionsAvailable: Boolean, recoveryOnly: Boolean = true): Boolean = MIUIX_ACTION
var total = 0
var failures = 0
fun case(name: String, test: () -> Unit) {
    total++
    try { test(); println("PASS $name") }
    catch (error: Throwable) { failures++; println("FAIL $name: $error") }
}
fun main() = runBlocking {
    case("sdk-fault-keeps-install-visible") {
        val state = UiState(isUltra = true, isSafeMode = true, magiskInstalled = true)
        check(state.installButtonVisible); check(state.recoveryOnly)
    }
    case("unknown-mode-keeps-install-visible") { check(UiState(modeResolved = false).installButtonVisible) }
    case("unknown-mode-ignores-stale-safe-and-magisk-observations") {
        check(UiState(modeResolved = false, isSafeMode = true, magiskInstalled = true).installButtonVisible)
    }
    case("ksu-safe-install-behavior-retained") { check(!UiState(modeResolved = true, isSafeMode = true).installButtonVisible) }
    case("both-theme-sdk-toggle-ignores-cached-capability") {
        val sdk = Module("maplesu:fixture")
        check(materialEnabled(sdk, false)); check(miuixEnabled(sdk, false))
        check(!materialEnabled(sdk, true)); check(!miuixEnabled(sdk, true))
    }
    case("both-theme-actions-remain-available-with-real-fault-banner") {
        val sdk = Module("maplesu:fixture")
        check(materialAction(sdk, true)); check(miuixAction(sdk, true))
        check(!materialAction(sdk, false)); check(!miuixAction(sdk, false))
    }
    case("ksu-capability-and-removal-state-retained") {
        check(!materialEnabled(Module("ksu"), false)); check(!miuixEnabled(Module("ksu"), false))
        check(!materialEnabled(Module("maplesu:removed", remove = true), false))
        check(!miuixEnabled(Module("maplesu:removed", remove = true), false))
    }
    for (mode in listOf(WorkMode.LITE, null)) {
        ModeRuntime.active = mode
        val h = Harness()
        h.fetchModuleList()
        h.fetchJob?.join()
        case("$mode-list-entry-reaches-load-without-readiness") { check(h.listCalls == 1); check(h.startupGate.requests == 0); check(h.waits == 0) }
    }
    ModeRuntime.active = WorkMode.KSU
    val ksu = Harness()
    ksu.fetchModuleList()
    case("fixed-ksu-still-selects-ksu-wiring") { check(ksu.startupGate.requests == 1); check(ksu.waits == 1); check(ksu.listCalls == 0) }
    ModeRuntime.active = WorkMode.LITE
    val flight = Harness().apply { listBlock = CompletableDeferred() }
    flight.fetchModuleList(coalesce = true)
    flight.fetchModuleList(coalesce = true)
    case("active-list-flight-is-coalesced") { check(flight.listCalls == 1) }
    flight.listBlock!!.complete(Unit)
    flight.fetchJob?.join()
    val failed = Harness().apply { listFailure = IllegalStateException("SDK_REAL_ERROR") }
    failed.fetchModuleList()
    failed.fetchJob?.join()
    case("real-list-error-is-published") { check(failed._uiState.value.loadError?.message == "SDK_REAL_ERROR"); check(!failed._uiState.value.isRefreshing) }
    val toggle = Harness().apply { _uiState.value = UiState(modules = listOf(Module("maplesu:fixture"))); repo.result = Result.failure(IllegalStateException("SDK_TOGGLE_ERROR")) }
    toggle.toggleModule(toggle._uiState.value.modules.single())
    case("toggle-entry-reaches-repository-and-preserves-error") { check(toggle.repo.calls == 1); check(toggle.operationFailure?.message == "SDK_TOGGLE_ERROR") }
    case("real-per-module-admission-keeps-inflight-dedup") {
        val pending = PendingModuleOperations()
        check(pending.begin("maplesu:fixture")); check(!pending.begin("maplesu:fixture"))
        pending.finish("maplesu:fixture"); check(pending.begin("maplesu:fixture"))
    }
    println("RESULT ($total cases, $failures failures)")
    check(failures == 0)
}
'''
    for marker, value in [("GETTERS", getters), ("FETCH", fetch), ("TOGGLE", toggle),
                          ("MATERIAL", toggles[0]), ("MIUIX", toggles[1]),
                          ("MATERIAL_ACTION", actions[0]), ("MIUIX_ACTION", actions[1])]:
        harness = harness.replace("\n" + marker + "\n", "\n" + value + "\n") if marker in {"GETTERS", "FETCH", "TOGGLE"} else harness.replace("= " + marker + "\n", "= " + value + "\n")
    source = out / "ModuleUiSdkEntry.kt"
    source.write_text(harness, encoding="utf-8")
    async_source = out / "ModuleAsyncState.kt"
    async_source.write_bytes(selected[paths[4]])
    deps = [cached_jar(*item) for item in [
        ("org.jetbrains.kotlin", "kotlin-stdlib", "2.4.20"), ("org.jetbrains", "annotations", "13.0"),
        ("org.jetbrains.kotlinx", "kotlinx-coroutines-core-jvm", "1.11.0")]]
    compiler = cached_jar("org.jetbrains.kotlin", "kotlin-compiler-embeddable", "2.4.20")
    java = str(jdk_tool())
    cp = os.pathsep.join(map(str, deps))
    jar = out / "tests.jar"
    commands = [[java, "-Xmx256m", "-cp", os.pathsep.join(map(str, [compiler, *deps])),
                 "org.jetbrains.kotlin.cli.jvm.K2JVMCompiler", "-no-stdlib", "-no-reflect", "-nowarn", "-jvm-target", "21",
                 "-classpath", cp, "-d", str(jar), str(source), str(async_source)],
                [java, "-Xmx128m", "-cp", str(jar) + os.pathsep + cp, "ModuleUiSdkEntryKt"]]
    results = []
    for label, command in zip(["compile", "test"], commands):
        result = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=55)
        log = result.stdout + result.stderr
        (out / (label + ".log")).write_text(log, encoding="utf-8")
        results.append({"phase": label, "exitCode": result.returncode, "command": command})
        print(log)
        if result.returncode:
            break
    stable = all(path.read_bytes() == snapshots[path] for path in paths)
    report = {"passed": result.returncode == 0 and stable, "sourceUnchanged": stable,
              "runs": results, "selectedSourceSha256": {str(p): hashlib.sha256(b).hexdigest() for p, b in selected.items()},
              "sourceOrigins": "before snapshots" if args.baseline_dir else "current production",
              "deviceAccess": False, "apkBuilt": False,
              "scope": "Actual ModuleUiState getter slice, both theme toggle expressions, complete fetchModuleList/toggleModule methods and full production ModuleAsyncState. Android/viewmodel fields, repository, list-loading and runModuleOperation boundaries are fixtures."}
    (out / "RESULT.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    raise SystemExit(0 if report["passed"] else result.returncode or 1)


if __name__ == "__main__":
    main()
