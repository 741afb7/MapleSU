"""Compile actual Home retry, final publication, and status-card callbacks on the JVM."""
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
sys.path.insert(0, str(ROOT / "tools"))
from native_toolchain import jdk_tool
sys.path.insert(0, str(ROOT / "tools/specgen"))
from specgen.product import cached_jar


def block(source, marker):
    start = source.index(marker)
    opening = source.index("{", start)
    tokens = re.compile(r'//[^\n]*|/\*[\s\S]*?\*/|"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'|[{}]')
    depth = 0
    for token in tokens.finditer(source, opening):
        if token[0] == "{":
            depth += 1
        elif token[0] == "}":
            depth -= 1
            if depth == 0:
                return source[start:token.end()]
    raise AssertionError("Unclosed production declaration: " + marker)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=False)
    fixture = out / "fixtures"
    fixture.mkdir()
    classes = out / "classes"
    classes.mkdir()
    main = ROOT / "manager/src/main/java"
    tracked = {Path(__file__).resolve()}

    def read(relative):
        path = main / relative
        tracked.add(path)
        return path.read_text(encoding="utf-8-sig")

    def write(name, body):
        path = fixture / name
        path.write_text(body, encoding="utf-8")
        return path

    workmode = read("dev/maplesu/manager/workmode/ModeRuntime.kt")
    write("ModeRuntime.kt", """package dev.maplesu.manager.workmode
import dev.maplesu.manager.workmode.detect.ModeState
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.asStateFlow
""" + block(workmode, "enum class ActivationSource") + "\n" +
        block(workmode, "sealed interface ModeActivation") + """
object ModeRuntime {
 @Volatile private var current: ModeActivation = ModeActivation.Unresolved
 private val _detectionRevision = MutableStateFlow(0L)
 val detectionRevision = _detectionRevision.asStateFlow()
 val activation: ModeActivation get() = current
 val active: WorkMode? get() = (current as? ModeActivation.Active)?.mode
}
""")
    resolver = read("dev/maplesu/manager/workmode/detect/EnvironmentResolver.kt")
    store = read("dev/maplesu/manager/workmode/detect/EnvironmentStateStore.kt")
    write("EnvironmentTypes.kt", """package dev.maplesu.manager.workmode.detect
import dev.maplesu.manager.workmode.WorkMode
import dev.maplesu.manager.runtime.ultra.UltraRuntimeClient
""" + "\n".join(block(source, marker) for source, marker in [
        (resolver, "enum class EnvironmentVerdict"), (resolver, "object EnvironmentCheckDetail"),
        (resolver, "data class EnvironmentCheckOutcome("), (store, "data class EnvironmentSnapshot("),
        (store, "enum class EnvironmentCheckTrigger"),
        (read("dev/maplesu/manager/workmode/detect/SuReadiness.kt"), "enum class SuReadiness"),
    ]))
    probe = read("dev/maplesu/manager/runtime/ultra/UltraEnvironmentProbe.kt")
    runtime = read("dev/maplesu/manager/runtime/ultra/UltraRuntimeClient.kt")
    owner = next(line.strip() for line in runtime.splitlines() if line.strip().startswith("data class ManagerOwnerIdentity("))
    write("ProbeTypes.kt", """package dev.maplesu.manager.runtime.ultra
import dev.maplesu.manager.workmode.*
object UltraRuntimeClient {
""" + owner + "\n}\nobject UltraEnvironmentProbe {\n" +
        block(probe, "enum class State") + "\n" + block(probe, "data class Snapshot(") + """
 var observation = Snapshot()
 fun currentSnapshot(context: Unit): Snapshot = observation
}
""")
    utils = read("com/maplesu/core/ui/screen/home/HomeUtils.kt")
    hidden = read("com/maplesu/core/ui/screen/home/HomeEntryFacts.kt")
    write("HomeTypes.kt", "package com.maplesu.core.ui.screen.home\nimport androidx.compose.runtime.Immutable\n" +
        utils[utils.index("data class SystemInfo("):utils.index("fun getManagerVersion(")].strip() +
        "\n" + block(hidden, "data class HomeHiddenFacts("))
    write("KernelVersion.kt", "package com.maplesu.core\n" + block(read("com/maplesu/core/Kernels.kt"), "data class KernelVersion("))
    write("Android.kt", "package android.os\nobject SystemClock { fun elapsedRealtime(): Long = System.nanoTime() / 1_000_000 }\n")
    write("Log.kt", "package android.util\nobject Log { fun w(tag: String, message: String, error: Throwable): Int = 0 }\n")
    write("Immutable.kt", "package androidx.compose.runtime\nannotation class Immutable\n")
    write("BootIdSourceAdapter.kt", "package dev.maplesu.manager.workmode.detect.probes\nobject BootIdSourceAdapter { fun read() = \"boot-current\" }\n")

    policy = read("dev/maplesu/manager/runtime/ultra/UltraEnvironmentUpgradePolicy.kt")
    requirement = read("dev/maplesu/manager/runtime/ultra/UltraSdkUpgradeRequirement.kt")
    write("UpgradeTypes.kt", "package dev.maplesu.manager.runtime.ultra\nimport dev.maplesu.manager.workmode.ModeActivation\nimport dev.maplesu.manager.workmode.ModeRuntime\nimport kotlinx.coroutines.flow.MutableStateFlow\n" +
        block(policy, "data class EnvVersion(") + "\n" + block(policy, "sealed interface UltraEnvUpgrade") +
        "\nobject UltraSdkUpgradeRequirement {\n" +
        requirement[requirement.index("class Requirement("):requirement.index("    class Observation")].strip() +
        "\nval hostRequirement = MutableStateFlow<Requirement?>(null)\nprivate val requirement = hostRequirement\n" +
        next(line.strip() for line in requirement.splitlines() if line.strip().startswith("fun current():")) + "\n}\n")
    notice_source = read("com/maplesu/core/ui/screen/home/HomeSdkNotice.kt")
    panel_source = read("com/maplesu/core/ui/screen/settings/UltraEnvironmentPanel.kt")
    notice = block(notice_source, "internal fun rememberHomeSdkNotice(")
    notice_state = notice_source[notice_source.index("data class HomeSdkNoticeState("):notice_source.index("/** Unknown identity")].strip()
    confirmation = block(panel_source, "internal fun ultraUpdateConfirmMessage(")
    label = block(panel_source, "fun ultraEnvironmentLabel(")
    resources = sorted(set(re.findall(r"R\.string\.(\w+)", notice + confirmation + label)))
    write("R.kt", "package com.maplesu.core\nobject R { object string {\n" +
        "\n".join(f" const val {name} = {index}" for index, name in enumerate(resources, 1)) + "\n} }\n")
    write("StringResource.kt", "package androidx.compose.ui.res\nfun stringResource(id: Int, vararg args: Any): String = \"resource=$id \" + args.joinToString(\" \" )\n")
    write("HomeSdkNoticeProduction.kt", """package com.maplesu.core.ui.screen.home
import androidx.compose.ui.res.stringResource
import com.maplesu.core.R
import com.maplesu.core.ui.component.dialog.rememberConfirmDialog
import com.maplesu.core.ui.screen.settings.*
import dev.maplesu.manager.runtime.ultra.*
""" + notice_state + "\n" + block(notice_source, "internal fun homeSdkVersionUpdate(") + "\n" + notice)
    write("Panels.kt", """package com.maplesu.core.ui.screen.settings
import androidx.compose.ui.res.stringResource
import com.maplesu.core.R
import dev.maplesu.manager.runtime.ultra.UltraEnvUpgrade
class UltraEnvironmentUpdatePanel(val upgrade: UltraEnvUpgrade, val busy: Boolean = false,
 val checking: Boolean = false, val bundledVersion: String? = "5.3.0", val installationMissing: Boolean = false) {
 var upgrades = 0
 fun startUpgrade() { upgrades++ }
}
class UltraEnvironmentInstallPanel(val busy: Boolean = false) {
 var installs = 0
 fun install() { installs++ }
}
object UltraComponentDiagnosticRequests {
 var opened = 0
 fun open(diagnostic: com.maplesu.core.ui.screen.home.HomeUltraComponentDiagnostic?) { opened++ }
}
""" + label + "\n" + confirmation)
    write("ConfirmDialogs.kt", """package com.maplesu.core.ui.component.dialog
object HostConfirmDialogs {
 var shown = 0
 private var latest: (() -> Unit)? = null
 fun reset() { shown = 0; latest = null }
 fun confirmLatest() { checkNotNull(latest).invoke() }
 class Dialog(private val onConfirm: () -> Unit) {
  fun showConfirm(title: String, content: String, confirm: String) { shown++; latest = onConfirm }
 }
}
fun rememberConfirmDialog(onConfirm: () -> Unit) = HostConfirmDialogs.Dialog(onConfirm)
""")
    reboot = read("com/maplesu/core/ui/util/RebootPolicy.kt")
    menu = next(line.strip() for line in reboot.splitlines() if line.strip().startswith("fun showMenu("))
    write("RebootMenu.kt", "package com.maplesu.core.ui.util\nobject RebootDispatcher {\n" + menu + "\n}\n")
    reboot_host = ["package com.maplesu.core.ui.screen.home\nobject HomeSdkNoticeHost {",
        "private data class RebootState(val liteInstalled: Boolean, val isManager: Boolean = false, val ksuVersion: Int? = null, val showLiteChecking: Boolean = false)"]
    for theme in ("Material", "Miuix"):
        source = read(f"com/maplesu/core/ui/screen/home/Home{theme}.kt")
        expression = source.split("showReboot = ", 1)[1].split("lateLoad = ", 1)[0].strip().rstrip(",")
        reboot_host.append(f"fun show{theme}Reboot(sdkNotice: HomeSdkNoticeState?, installed: Boolean): Boolean {{\nval state = RebootState(installed)\nreturn " + expression + "\n}")
    write("HomeSdkNoticeHost.kt", "\n".join(reboot_host) + "\n}\n")
    screen = read("com/maplesu/core/ui/screen/home/HomeScreen.kt")
    actions = screen[screen.index("val actions = HomeActions("):screen.index("    // 唯一落点")].strip()
    write("Navigator.kt", """package com.maplesu.core.ui.navigation3
enum class Route { Install, Settings, Module }
class Navigator {
 val backStack = mutableListOf<Route>()
 fun push(route: Route) { backStack += route }
 fun popUntil(predicate: (Route) -> Boolean) {
  while (backStack.isNotEmpty() && !predicate(backStack.last())) backStack.removeAt(backStack.lastIndex)
 }
}
""")
    write("HomeSdkActionHost.kt", """package com.maplesu.core.ui.screen.home
import com.maplesu.core.ui.navigation3.*
import com.maplesu.core.ui.screen.settings.UltraComponentDiagnosticRequests
import dev.maplesu.manager.runtime.ultra.UltraSdkUpgradeRequirement
class HomeSdkActionHost {
 class RefreshCounter { var calls = 0; fun refresh() { calls++ } }
 class UriHandler { fun openUri(uri: String) {} }
 val navigator = Navigator()
 val viewModel = RefreshCounter()
 val ultraEnvironment = RefreshCounter()
 private val uriHandler = UriHandler()
 private val context = Unit
 private val displayState = object { val ultraComponentDiagnostic: HomeUltraComponentDiagnostic? = null }
 var upgradeRequests = 0
 private val onRequiredSdkUpgrade: () -> Unit = { upgradeRequests++ }
 var showJailbreakSelection = false
""" + actions + "\nprivate fun openFeedbackInBrowser(context: Unit) {}\n}\n")

    vm = read("com/maplesu/core/ui/viewmodel/HomeViewModel.kt")
    write("PresenceSession.kt", """package dev.maplesu.manager.runtime.ultra
import android.os.SystemClock
import android.util.Log
import dev.maplesu.manager.workmode.*
import dev.maplesu.manager.workmode.detect.*
import dev.maplesu.manager.runtime.*
import kotlinx.coroutines.*
class HomePresenceSessionHarness(private val query: (Long) -> EnvironmentCheckOutcome?) {
 private val environmentPresenceReads = BoundedPageRead<EnvironmentCheckOutcome?>(8_000)
 private val ksuApp = Unit
 private val TAG = "HostPresenceSession"
 var lastOriginalDeadlineNanos = 0L
  private set
 private val EnvironmentCheckProduction = object {
  fun freshRunner(context: Unit) = object {
   fun check(remaining: Long): EnvironmentCheckOutcome? = query(remaining)
  }
 }
 private fun remainingEnvironmentTime(deadline: Long): Long =
  (deadline - SystemClock.elapsedRealtime()).coerceAtLeast(0L)
 suspend fun readWithinDeadline(timeoutMillis: Long): EnvironmentCheckOutcome? =
  withContext(PageReadDeadline.context(timeoutMillis)) {
   lastOriginalDeadlineNanos = requireNotNull(PageReadDeadline.currentNanos())
   checkEnvironmentPresence(SystemClock.elapsedRealtime() + timeoutMillis)
  }
""" + block(vm, "private suspend fun checkEnvironmentPresence(") + "\n}\n")

    material = read("com/maplesu/core/ui/screen/home/HomeMaterial.kt").split(".combinedClickable(", 1)[1]
    material_enabled = re.match(r"\s*enabled\s*=\s*([^,\n]+)", material)
    miuix = read("com/maplesu/core/ui/screen/home/HomeMiuix.kt").split(
        "state.environmentUnknown || state.kernelVersion.isGKI() -> {", 1)[1]
    callback = lambda text: block(text, "onClick = ").split("{", 1)[1].rsplit("}", 1)[0]
    state_read = vm[vm.index("private data class HomeStateRead("):vm.index("    init {")]
    write("HomeEnvironmentEntryHarness.kt", """package com.maplesu.core.ui.screen.home
import dev.maplesu.manager.workmode.*
import dev.maplesu.manager.workmode.detect.*
import dev.maplesu.manager.workmode.detect.probes.BootIdSourceAdapter
import dev.maplesu.manager.runtime.ultra.*
import kotlinx.coroutines.*
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
class HomeEnvironmentEntryHarness(initial: HomeUiState) {
 private val _uiState = MutableStateFlow(initial)
 private val publishMutex = Mutex()
 private var environmentOwner = 0L
 private var publishedDetectionRevision = -1L
 private val ksuApp = Unit
 private fun refreshEntryFacts() {}
 private fun refreshUpdate(enabled: Boolean) {}
 suspend fun finish(evidence: EnvironmentCheckOutcome?, deadlineExceeded: Boolean = false): HomeUiState {
  val owner = HomeInformationOwner(++environmentOwner, ModeRuntime.detectionRevision.value, ModeRuntime.active,
   evidence?.bootId.orEmpty())
  val candidate = HomeStateRead(_uiState.value, owner, evidence, ModeRuntime.activation)
  finishEnvironmentSession(candidate, deadlineExceeded)
  return _uiState.value
 }
""" + state_read + "\n" + "\n".join(block(vm, marker) for marker in [
        "private fun HomeStateRead.hasFreshIdentityEvidence()", "private fun HomeStateRead.hasCurrentSdkHealthScope()",
        "private suspend fun finishEnvironmentSession(", "private suspend fun publishState(",
    ]) + "\ncompanion object {\n" +
        "fun clickMaterial(state: HomeUiState, actions: HomeActions) { if (" +
        (material_enabled[1] if material_enabled else "true") + ") {\n" + callback(material) + "\n} }\n" +
        "fun clickMiuix(state: HomeUiState, actions: HomeActions) {\n" + callback(miuix) + "\n}\n}\n}\n")

    sources = [main / name for name in [
        "dev/maplesu/manager/workmode/WorkMode.kt", "dev/maplesu/manager/workmode/detect/ModeState.kt",
        "dev/maplesu/manager/runtime/BoundedPageRead.kt", "com/maplesu/core/ui/screen/home/HomeUiState.kt",
        "com/maplesu/core/ui/viewmodel/HomeRefreshSingleFlight.kt", "com/maplesu/core/ui/util/module/LatestVersionInfo.kt",
    ]]
    test_classes = ["dev.maplesu.manager.runtime.ultra.HomePresenceSessionTest",
        "com.maplesu.core.ui.screen.home.HomeEnvironmentEntryTest",
        "com.maplesu.core.ui.screen.home.HomeSdkNoticeEntryTest",
        "com.maplesu.core.ui.screen.home.HomeSdkFeatureEntryTest",
        "com.maplesu.core.ui.screen.home.HomeSdkNoticeTest",
        "com.maplesu.core.ui.screen.home.HomeEnvironmentHealthProjectionTest",
        "com.maplesu.core.ui.screen.home.HomeUiStateLiteHiddenNormalizationTest",
        "com.maplesu.core.ui.viewmodel.HomeRefreshSingleFlightTest"]
    sources += [ROOT / "manager/src/test/resources/home-absence-jvm" / (name.rsplit(".", 1)[1] + ".kt")
        if index < 4 else ROOT / "manager/src/test/java" / (name.replace(".", "/") + ".kt")
        for index, name in enumerate(test_classes)]
    tracked.update(sources)
    digests = {str(path.relative_to(ROOT)): hashlib.sha256(path.read_bytes()).hexdigest() for path in tracked}
    versions = [("org.jetbrains.kotlin", "kotlin-stdlib", "2.4.20"), ("org.jetbrains", "annotations", "13.0"),
        ("org.jetbrains.kotlinx", "kotlinx-coroutines-core-jvm", "1.11.0"),
        ("junit", "junit", "4.13.2"), ("org.hamcrest", "hamcrest-core", "1.3")]
    deps = [cached_jar(*version) for version in versions]
    compiler = cached_jar("org.jetbrains.kotlin", "kotlin-compiler-embeddable", "2.4.20")
    cp = os.pathsep.join(map(str, [classes, *deps]))
    commands = [("kotlin", [jdk_tool(), "-Xmx384m", "-cp", os.pathsep.join(map(str, [compiler, *deps])),
        "org.jetbrains.kotlin.cli.jvm.K2JVMCompiler", "-no-stdlib", "-no-reflect", "-nowarn", "-jvm-target", "17",
        "-classpath", cp, "-d", str(classes), *map(str, sources), *map(str, fixture.glob("*.kt"))]),
        ("junit", [jdk_tool(), "-Dfile.encoding=UTF-8", "-cp", cp, "org.junit.runner.JUnitCore", *test_classes])]
    steps = []
    for name, command in commands:
        result = subprocess.run(command, cwd=ROOT / "manager", capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=90)
        (out / (name + ".stdout")).write_text(result.stdout, encoding="utf-8")
        (out / (name + ".stderr")).write_text(result.stderr, encoding="utf-8")
        steps.append({"name": name, "exitCode": result.returncode})
        print(name, result.returncode, result.stdout, result.stderr, flush=True)
        if result.returncode:
            break
    unchanged = digests == {str(path.relative_to(ROOT)): hashlib.sha256(path.read_bytes()).hexdigest() for path in tracked}
    receipt = dict(schema="home-environment-session/1", utc=datetime.now(timezone.utc).isoformat(),
        passed=result.returncode == 0 and unchanged, sourceInputsUnchanged=unchanged, inputs=digests, steps=steps,
        scope="Exact production presence retry, final publication, state projection and status click callbacks; real BoundedPageRead and refresh flight. Android clock/log and mutable ModeRuntime are explicit host fixtures. SDK probe IO is a controllable boundary; no APK or device acceptance.")
    (out / "RESULT.json").write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"result": str(out / "RESULT.json"), "passed": receipt["passed"]}))
    return result.returncode if unchanged else 2


if __name__ == "__main__":
    raise SystemExit(main())
