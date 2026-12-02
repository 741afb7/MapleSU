"""Exercise complete production SDK setup/upgrade entries with external boundary fixtures."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
from native_toolchain import jdk_tool
sys.path.insert(0, str(ROOT / "tools/specgen"))
from specgen.product import cached_jar


def replace_once(text, old, new):
    assert text.count(old) == 1, old
    return text.replace(old, new)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--before", type=Path, help="Directory containing the three saved before-*.kt files")
    args = parser.parse_args()
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    base = ROOT / "manager/src/main/java/dev/maplesu/manager/runtime/ultra"
    fixtures = ROOT / "manager/src/test/resources/ultra-upgrade-jvm"
    tests = ROOT / "manager/src/test/resources/ultra-upgrade-direct-jvm/DirectSdkEntryRegression.kt"
    names = ["UltraEnvironmentAutoSetup.kt", "UltraAutoSetupAttempt.kt", "UltraEnvironmentUpgrade.kt"]
    source_files = [args.before / ("before-" + n) if args.before else base / n for n in names]
    source_files += [base / n for n in ["UltraKnownUnsubmittedGuard.kt", "UltraEnvironmentUpgradePolicy.kt", "UltraLegacyCredential.kt", "UltraSdkUpgradeRequirement.kt"]]
    fixture_files = [p for p in sorted(fixtures.glob("*.kt")) if p.name != "LegacyUpgradeRegression.kt"]
    ksu = ROOT / "manager/src/main/java/com/maplesu/core/ui/util/KsuCli.kt"
    idle = base / "UltraIdleEnvironmentRecovery.kt"
    idle_text = idle.read_text(encoding="utf-8-sig")
    idle_constant_markers = (
        "    private const val PREFS =",
        "    private const val SUBMITTED =",
        "    private const val COMPLETED =",
    )
    for marker in idle_constant_markers:
        assert idle_text.count(marker) == 1, marker
    idle_constants = "\n".join(line for line in idle_text.splitlines()
                                 if line.startswith(idle_constant_markers))
    idle_submission_start = "    internal fun submittedBoot("
    idle_submission_end = "    private fun ensureExclusive("
    assert idle_text.count(idle_submission_start) == 1, idle_submission_start
    assert idle_text.count(idle_submission_end) == 1, idle_submission_end
    idle_submission = idle_text[idle_text.index(idle_submission_start):
                                idle_text.index(idle_submission_end)]
    for marker in ("    internal fun submittedBoot(",
                   "    internal fun submitted(context: Context, bootId: String)",
                   "    internal fun completeSubmitted(context: Context, expected: String, bootId: String)"):
        assert idle_submission.count(marker) == 1, marker
    inputs = source_files + fixture_files + [tests, ksu, idle, Path(__file__)]
    digests = {str(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in inputs}
    generated = []
    for path in fixture_files:
        text = path.read_text(encoding="utf-8-sig")
        if path.name == "Fixtures.kt":
            text = replace_once(text, "package dev.maplesu.manager.runtime.ultra", "package dev.maplesu.manager.runtime.ultra\nimport dev.maplesu.manager.compat.ultraPreferences")
            text = replace_once(text, "var verify = true", "var probeFailure: Exception? = null\n    var verify = true")
            text = replace_once(text, """    fun client(context: Context): UltraRuntimeClient {
        val current = captureOwnerMarker(context)
        val record = if (Fixture.snapshotOwner == null) UltraLegacyCredential.read(context) else null
        return (if (record == null) UltraRuntimeClient() else UltraRuntimeClient().withLegacyCredential(record)).scoped(current)
    }""", "    fun client(context: Context): UltraRuntimeClient = UltraRuntimeClient()")
            text = replace_once(text, "val succeeded get() =", "val pendingApply get() = false\n    val succeeded get() =")
            text = replace_once(text, "enum class State { Unknown, Running, Fault, NotInstalled }", "enum class State { Unknown, Running, Fault, NotInstalled, NoKey }")
            text = replace_once(text, "data class Snapshot(val managerOwnerIdentity: UltraRuntimeClient.ManagerOwnerIdentity?)", "data class Snapshot(val managerOwnerIdentity: UltraRuntimeClient.ManagerOwnerIdentity?, val legacyCredentialFingerprint: String? = null)")
            text = replace_once(text, "fun refresh(context: Context, force: Boolean): State { Fixture.calls += \"refresh\"; return Fixture.probeState }", "fun refresh(context: Context, force: Boolean = false): State { Fixture.calls += \"refresh\"; Fixture.probeFailure?.let { throw it }; return Fixture.probeState }")
            text = replace_once(text, "fun isKernelRootVerified(context: Context) = false", "fun isKernelRootVerified(context: Context) = false\n    fun hasCurrentRootProof(context: Context) = false")
            text = replace_once(text, "object UltraEnvironmentAutoSetup { fun currentBootId() = Fixture.boot }", "")
            text = replace_once(text, "object UltraIdleEnvironmentRecovery { fun submittedThisBoot(context: Context) = false }", "object UltraIdleEnvironmentRecovery {\n" + idle_constants + "\n" + idle_submission + " fun submittedThisBoot(context: Context) = false\n fun ensure(context: Context, boot: String, current: () -> Boolean): UltraEnvironmentAutoSetup.Result? = null\n}")
            text = replace_once(text, "enum class Intent { UpgradeToBundledBuild }", "enum class Intent { UpgradeToBundledBuild, InstallToBundledBuild }")
            text = replace_once(text, "val buildId: String? = null)", "val buildId: String? = null) { val summary get() = sdkError }")
        elif path.name == "Android.kt":
            text = replace_once(text, "fun getBoolean(key:", "fun getLong(key: String, default: Long): Long = values[key] as? Long ?: default\n    fun getBoolean(key:")
            text = replace_once(text, "fun putBoolean(key:", "fun putLong(key: String, value: Long) = apply { edits[key] = value }\n        fun putBoolean(key:")
        elif path.name == "Action.kt":
            text = replace_once(text, "object UltraAuthorization { class Scope(val client: UltraRuntimeClient, val current: () -> Boolean, val cacheCurrent: () -> Boolean) }", "object UltraAuthorization {\n class Scope(val client: UltraRuntimeClient, val current: () -> Boolean, val cacheCurrent: () -> Boolean)\n fun captureScope(context: Context, session: String, current: () -> Boolean): Scope? = Scope(UltraRuntimeClient(), current, current)\n}")
            text = text[:text.index("object UltraSdkSession {")] + """object UltraSdkSession {
    data class Result(val submitted: Boolean = false, val bound: Boolean = true, val ready: Boolean = true, val reason: String = "READY", val receipts: List<NativeReceipt> = emptyList())
    fun bootstrap(context: Context, boot: String, current: () -> Boolean = { true }) = Result()
    fun current(context: Context): String? = null
    fun ensure(context: Context, session: String, current: () -> Boolean) = Result()
}
object UltraInstallTransactions { fun fingerprint(context: Context): String? = null }
object UltraStartupWarmup { fun matchesPostBootSwitch(id: String, executing: Boolean, pending: Boolean, switchId: String?) = false }
"""
        elif path.name == "Authorization.kt":
            text = replace_once(text, "object SuperuserControl {", "object SuperuserControl {\n data class Result(val ok: Boolean = true, val pendingApply: Boolean = false) { val succeeded get() = ok && !pendingApply }\n fun reconcilePending(context: Context, scope: UltraAuthorization.Scope, force: Boolean) = true")
            text = replace_once(text, 'fun migrate(context: Context, scope: UltraAuthorization.Scope) = NativeReceipt("migrate")',
                                'fun migrate(context: Context, scope: UltraAuthorization.Scope) = Result()')
        elif path.name == "Mode.kt":
            text = replace_once(text, "sealed interface ModeActivation {", "sealed interface ModeActivation { data object Unresolved : ModeActivation;")
            text = replace_once(text, "object ModeRuntime {", "enum class ModeState { FOREIGN_SU }\ndata class Trace(val id: String, val ok: Boolean)\ndata class Detection(val state: ModeState, val trace: List<Trace> = emptyList())\nobject ModeRuntime {\n var latestDetection: Detection? = null")
        elif path.name == "Quiesce.kt":
            text += '\nobject LiteImplantCodes { const val QUIESCING = "QUIESCING" }\n'
        elif path.name == "Switch.kt":
            text = text.replace("var executing = false", "var executing = false; var pending = false; var switchId: String? = null")
        target = out / path.name
        target.write_text(text, encoding="utf-8")
        generated.append(target)
    mode_progress = out / "ModeSwitchProgress.kt"
    mode_progress.write_text("package dev.maplesu.manager.workmode.service\nobject ModeSwitchProgress { fun postBootUltraRecovery(file: java.io.File, boot: String, identity: String): String? = null }\n", encoding="utf-8")
    generated.append(mode_progress)
    detect_mode = out / "DetectionMode.kt"
    detect_mode.write_text("package dev.maplesu.manager.workmode.detect\ntypealias ModeState = dev.maplesu.manager.workmode.ModeState\n", encoding="utf-8")
    generated.append(detect_mode)
    entry = ksu.read_text(encoding="utf-8-sig")
    entry = entry[entry.index("internal fun installUltraKernelUpdate("):entry.index("/** A builder can stop before any write")]
    target = out / "KernelUpgradeEntry.kt"
    target.write_text('package com.maplesu.core.ui.util\nimport dev.maplesu.manager.workmode.ModeRuntime\nimport dev.maplesu.manager.installer.*\nimport java.io.File\nimport android.util.Log\nprivate const val TAG="fixture"\n' + entry, encoding="utf-8")
    generated.append(target)
    deps = [cached_jar(*c) for c in [
        ("org.jetbrains.kotlin", "kotlin-stdlib", "2.4.20"), ("org.jetbrains", "annotations", "13.0"),
        ("org.jetbrains.kotlinx", "kotlinx-coroutines-core-jvm", "1.11.0"),
        ("junit", "junit", "4.13.2"), ("org.hamcrest", "hamcrest-core", "1.3")]]
    compiler = cached_jar("org.jetbrains.kotlin", "kotlin-compiler-embeddable", "2.4.20")
    java = jdk_tool("java")
    classes = out / "classes"
    classes.mkdir(exist_ok=True)
    cp = os.pathsep.join(map(str, [classes, *deps]))
    commands = [("compile", [str(java), "-Xmx256m", "-cp", os.pathsep.join(map(str, [compiler, *deps])),
        "org.jetbrains.kotlin.cli.jvm.K2JVMCompiler", "-no-stdlib", "-no-reflect", "-nowarn", "-jvm-target", "21",
        "-classpath", cp, "-d", str(classes), *map(str, source_files + generated + [tests])]),
        ("test", [str(java), "-Xmx128m", "-cp", cp, "org.junit.runner.JUnitCore", "dev.maplesu.manager.runtime.ultra.DirectSdkEntryRegression"])]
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
    stable = all(hashlib.sha256(Path(p).read_bytes()).hexdigest() == sha for p, sha in digests.items())
    passed = len(steps) == 2 and all(s["exitCode"] == 0 for s in steps) and stable
    receipt = dict(passed=passed, utc=datetime.now(timezone.utc).isoformat(), before=bool(args.before), sourceSha256=digests,
        inputsUnchanged=stable, commands=steps,
        scope="Complete production AutoSetup, Attempt, KnownUnsubmittedGuard and Upgrade; exact production Idle submittedBoot/submitted/completeSubmitted methods and constants. Idle ensure/submittedThisBoot and Android/SDK/native/carrier edges remain boundary fixtures; no device acceptance.")
    (out / "RESULT.json").write_text(json.dumps(receipt, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
