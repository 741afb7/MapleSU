"""Regress explicit fault repair through production Settings dispatch and full Upgrade."""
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


def function(text, signature):
    start = text.index(signature)
    brace = text.index("{", start)
    depth = 1
    end = brace + 1
    while depth:
        depth += (text[end] == "{") - (text[end] == "}")
        end += 1
    return text[start:end]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    base = ROOT / "manager/src/main/java"
    fixtures = ROOT / "manager/src/test/resources/ultra-upgrade-jvm"
    upgrade = base / "dev/maplesu/manager/runtime/ultra"
    settings = base / "com/maplesu/core/ui/screen/settings/UltraEnvironmentSettings.kt"
    ksu = base / "com/maplesu/core/ui/util/KsuCli.kt"
    sdk_session = upgrade / "UltraSdkSession.kt"
    source_files = [upgrade / n for n in ("UltraEnvironmentUpgrade.kt", "UltraEnvironmentUpgradePolicy.kt", "UltraLegacyCredential.kt", "UltraSdkUpgradeRequirement.kt")]
    source_files += [p for p in sorted(fixtures.glob("*.kt")) if p.name != "LegacyUpgradeRegression.kt"]
    tests = ROOT / "manager/src/test/resources/ultra-restore-jvm/UltraRestoreFullInstallTest.kt"
    wiring = ROOT / "manager/src/test/java/com/maplesu/core/ui/screen/settings/UltraFreshKernelRepairUiWiringTest.kt"
    source_files += [tests, wiring]
    inputs = source_files + [settings, ksu, sdk_session, Path(__file__)]
    digests = {str(p.relative_to(ROOT)).replace("\\", "/"): hashlib.sha256(p.read_bytes()).hexdigest() for p in inputs}
    fixture_source = fixtures / "Fixtures.kt"
    fixture_text = fixture_source.read_text(encoding="utf-8-sig")
    fixture_text = fixture_text.replace(
        function(fixture_text, "object UltraSdkCredentials"),
        function(sdk_session.read_text(encoding="utf-8-sig"), "internal object UltraSdkCredentials"),
    )
    fixture_text = fixture_text.replace("package dev.maplesu.manager.runtime.ultra",
        "package dev.maplesu.manager.runtime.ultra\nimport dev.maplesu.manager.runtime.HookRootExecutor", 1)
    fixture_text = fixture_text.replace("val succeeded get() =",
        "val operationCompleted get() = ok\n    fun obj(key: String): org.json.JSONObject? = null\n    val succeeded get() =", 1)
    fixture_text = fixture_text.replace("object UltraEnvironmentAutoSetup {",
        "object UltraManagerRoot { fun isManagerRoot(context: Context) = Fixture.rootUid == 0 }\nobject UltraEnvironmentAutoSetup {", 1)
    fixture_text = fixture_text.replace("Observation(Verification(Fixture.verify), InstalledIdentity.unknown())",
        'Observation(Verification(Fixture.verify), InstalledIdentity(helperPath = "/data/0123456789abcdef/init"))', 1)
    fixture_text = fixture_text.replace("val buildId: String? = null)",
        "val buildId: String? = null, val awaitingReboot: Boolean = false)", 1)
    current_fixture = out / "Fixtures.kt"
    current_fixture.write_text(fixture_text, encoding="utf-8")
    boundary = {fixture_source: current_fixture}
    for name, old, new in (
        ("Deadline.kt", "object PageReadDeadline {", "object PageReadDeadline { fun currentNanos(): Long? = null;"),
        ("Carrier.kt", "fun <T> withActionScope(block:",
         "fun <T> withActionScope(rootTarget: InstallTargetMode = InstallTargetMode.ULTRA, block:")):
        original = fixtures / name
        text = original.read_text(encoding="utf-8-sig")
        assert text.count(old) == 1, name
        boundary[original] = out / name
        boundary[original].write_text(text.replace(old, new, 1), encoding="utf-8")
    compiled_source_files = [boundary.get(path, path) for path in source_files]
    entry = ksu.read_text(encoding="utf-8-sig")
    entry = entry[entry.index("internal fun installUltraKernelUpdate("):entry.index("/** A builder can stop before any write")]
    generated = out / "KernelUpgradeEntry.kt"
    generated.write_text("package com.maplesu.core.ui.util\nimport dev.maplesu.manager.workmode.ModeRuntime\nimport dev.maplesu.manager.installer.*\nimport java.io.File\nimport android.util.Log\nprivate const val TAG=\"fixture\"\n" + entry, encoding="utf-8")
    text = settings.read_text(encoding="utf-8-sig")
    panel_method = function(text, "fun repairEnvironment(")
    confirm = function(text, "private fun rememberFaultRepairAction(")
    symbols = sorted(set(re.findall(r"R.string.(\w+)", panel_method + confirm)))
    ui = out / "SettingsRecoveryEntry.kt"
    ui.write_text('''package com.maplesu.core.ui.screen.settings
import android.content.Context
import dev.maplesu.manager.runtime.ultra.*
import dev.maplesu.manager.runtime.PageReadDeadline
import kotlinx.coroutines.*
enum class UltraEnvironmentRecoveryAction { NONE, REPAIR, RESTORE }
annotation class Composable
class MutableState<T>(var value: T)
fun <T> mutableStateOf(value: T): MutableState<T> = MutableState(value)
fun <T> remember(vararg keys: Any?, block: () -> T): T = block()
object R { object string { ''' + "; ".join(f"const val {name} = {i}" for i, name in enumerate(symbols)) + ''' } }
fun stringResource(id: Int) = id.toString()
fun Context.getString(id: Int) = id.toString()
private var pendingConfirmation: (() -> Unit)? = null
class Dialog(private val onConfirm: () -> Unit) { fun showConfirm(title: String, content: String, confirm: String) { pendingConfirmation = onConfirm } }
fun rememberConfirmDialog(onConfirm: () -> Unit) = Dialog(onConfirm)
fun environmentRepairActionFailure(error: Exception, completed: Boolean) = error.toString()
object OperationErrors { fun report(location: String, message: String) {} }
class UltraEnvironmentPanel(val context: Context, var recoveryAction: UltraEnvironmentRecoveryAction) {
 var busy = false
 var diagnosticsOnly = false
 var actionFailureDetail: String? = null
 fun runAction(location: String, block: suspend () -> String) { runBlocking { block() } }
 fun readFacts() = Unit
 fun applyFacts(facts: Unit): String? = null
''' + panel_method + "\n}\n" + confirm + '''
fun openRecovery(panel: UltraEnvironmentPanel) = rememberFaultRepairAction(panel)()
fun confirmPendingRecovery() { val action = checkNotNull(pendingConfirmation); pendingConfirmation = null; action() }
fun confirmRecovery(panel: UltraEnvironmentPanel) { openRecovery(panel); confirmPendingRecovery() }
''', encoding="utf-8")
    deps = [cached_jar(*c) for c in [
        ("org.jetbrains.kotlin", "kotlin-stdlib", "2.4.20"), ("org.jetbrains", "annotations", "13.0"),
        ("org.jetbrains.kotlinx", "kotlinx-coroutines-core-jvm", "1.11.0"),
        ("junit", "junit", "4.13.2"), ("org.hamcrest", "hamcrest-core", "1.3"),
        ("org.json", "json", "20240303")]]
    compiler = cached_jar("org.jetbrains.kotlin", "kotlin-compiler-embeddable", "2.4.20")
    java = str(jdk_tool())
    classes = out / "classes"
    classes.mkdir(exist_ok=True)
    cp = os.pathsep.join(map(str, [classes, *deps]))
    commands = [("compile", [str(java), "-Xmx256m", "-cp", os.pathsep.join(map(str, [compiler, *deps])),
        "org.jetbrains.kotlin.cli.jvm.K2JVMCompiler", "-no-stdlib", "-no-reflect", "-nowarn", "-jvm-target", "21",
        "-classpath", cp, "-d", str(classes), *map(str, [*compiled_source_files, generated, ui])]),
        ("test", [str(java), "-Xmx128m", "-cp", cp, "org.junit.runner.JUnitCore",
            "dev.maplesu.manager.runtime.ultra.UltraRestoreFullInstallTest",
            "com.maplesu.core.ui.screen.settings.UltraFreshKernelRepairUiWiringTest"])]
    steps = []
    output = ""
    for label, command in commands:
        result = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=55)
        output = result.stdout + result.stderr
        (out / f"{label}.log").write_text(output, encoding="utf-8")
        steps.append(dict(label=label, argv=command, exitCode=result.returncode))
        print(label, result.returncode, output, flush=True)
        if result.returncode:
            break
    stable = all(hashlib.sha256((ROOT / p).read_bytes()).hexdigest() == sha for p, sha in digests.items())
    count = re.search(r"OK \((\d+) tests?\)", output)
    passed = len(steps) == 2 and all(s["exitCode"] == 0 for s in steps) and stable
    receipt = dict(passed=passed, utc=datetime.now(timezone.utc).isoformat(), sourceSha256=digests,
        compiledBoundarySha256={path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in boundary.values()},
        inputsUnchanged=stable, tests=int(count[1]) if count else None, commands=steps,
        scope="Complete production Upgrade; exact production SDK credential lifecycle, Settings repair method and confirmation function; Android/SDK/readback boundaries are fixtures. No device acceptance.")
    (out / "RESULT.json").write_text(json.dumps(receipt, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
