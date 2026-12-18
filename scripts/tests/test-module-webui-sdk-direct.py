"""Execute the complete production WebUI launcher with bounded JVM fixtures.

Launcher, Plan/coordinator, Sessions and navigation policy are copied unchanged.
Android, cached environment observations, mode identity and SDK transport are
fixtures. This does not qualify native SDK, APK, device or kernel behavior.
"""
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

MAIN = ROOT / "manager/src/main/java"
TEST = ROOT / "manager/src/test/java"
MODULES = "dev/maplesu/manager/modules/"
FULL_PRODUCTION = [
    MAIN / (MODULES + "ModuleWebUiLauncher.kt"),
    MAIN / (MODULES + "webui/ModuleWebUiPlan.kt"),
    MAIN / (MODULES + "webui/ModuleWebUiSessions.kt"),
    MAIN / "com/maplesu/core/ui/navigation3/WebUiOpenPolicy.kt",
]
FULL_TESTS = [
    TEST / (MODULES + "ModuleWebUiSdkEntryTest.kt"),
    TEST / (MODULES + "webui/ModuleWebUiOrchestrationTest.kt"),
]
TEST_CLASSES = [
    "dev.maplesu.manager.modules.ModuleWebUiSdkEntryTest",
    "dev.maplesu.manager.modules.ModuleWebUiSdkHostEntryTest",
    "dev.maplesu.manager.modules.webui.ModuleWebUiOrchestrationTest",
]

FIXTURES = {
    "ContextFixture.kt": '''package android.content
import java.io.File
open class Context {
    val applicationContext: Context get() = this
    val filesDir = File("unused-webui-fixture")
    val started = java.util.concurrent.CopyOnWriteArrayList<Intent>()
    fun startActivity(intent: Intent) { started += intent }
    fun getString(id: Int, vararg values: Any) = values.joinToString()
}
class Intent(context: Context, target: Class<*>) {
    val extras = HashMap<String, Any?>()
    fun addFlags(flags: Int) = this
    fun putExtra(key: String, value: String?) = apply { extras[key] = value }
    fun putExtra(key: String, value: Long) = apply { extras[key] = value }
    fun putExtra(key: String, value: Int) = apply { extras[key] = value }
    companion object { const val FLAG_ACTIVITY_NEW_TASK = 0x10000000 }
}
''',
    "AndroidFixture.kt": '''package android.os
object SystemClock { fun elapsedRealtime() = System.nanoTime() / 1_000_000 }
object Process { fun myPid() = 12345 }
''',
    "LogFixture.kt": '''package android.util
object Log {
    fun i(tag: String, value: String) = 0
    fun w(tag: String, value: String) = 0
}
''',
    "AppFixture.kt": '''package com.maplesu.core
val ksuApp = android.content.Context()
object R { object string { const val module_webui_open_failed = 1 } }
''',
    "ModuleFixture.kt": '''package com.maplesu.core.data.model
data class Module(val id: String, val hasWebUi: Boolean = true, val webUiInfoJson: String? = null)
''',
    "ActivityFixture.kt": '''package com.maplesu.core.ui.webui
class ModuleWebUIActivity {
    companion object {
        const val EXTRA_URL = "url"
        const val EXTRA_MODULE_ID = "id"
        const val EXTRA_TITLE = "title"
        const val EXTRA_MODULE_DIR = "dir"
        const val EXTRA_SESSION_REVISION = "revision"
        const val EXTRA_OWNER_UID = "uid"
        const val EXTRA_OWNER_EPOCH = "epoch"
        const val EXTRA_OWNER_HOST = "host"
        const val EXTRA_MODULE_INFO = "info"
    }
}
''',
    "ModeFixture.kt": '''package dev.maplesu.manager.workmode
object ModeRuntime { @Volatile var activation: Any = Any() }
''',
    "LiteWebFixture.kt": '''package dev.maplesu.manager.liteweb
object LiteWebProxyBase {
    fun current(context: android.content.Context): String? = null
}
''',
    "SoterFixture.kt": '''package dev.maplesu.manager.soter
object SoterLane { fun onExplicitWebUiOpened(id: String, port: Int) {} }
''',
    "ProbeAndTransportFixture.kt": '''package dev.maplesu.manager.runtime.ultra
import android.content.Context
import dev.maplesu.manager.modules.webui.ModuleWebUiSessions
import java.util.concurrent.atomic.AtomicInteger
object UltraEnvironmentProbe {
    enum class State { Running, NotInstalled, Fault, Unknown, NoKey }
    data class Snapshot(val state: State = State.Unknown)
    @Volatile var state = State.Unknown
    @Volatile internal var owner: ModuleWebUiSessions.OwnerScope? = null
    val snapshotCalls = AtomicInteger()
    val ownerCalls = AtomicInteger()
    fun currentSnapshot(context: Context): Snapshot {
        snapshotCalls.incrementAndGet()
        return Snapshot(state)
    }
    internal fun webUiOwnerScope(context: Context): ModuleWebUiSessions.OwnerScope? {
        ownerCalls.incrementAndGet()
        return owner
    }
    fun refresh(context: Context): Nothing = error("Unexpected environment refresh")
    fun observeFresh(context: Context): Nothing = error("Unexpected fresh observation")
}
class WireData(private val values: Map<String, Any?>) { fun opt(key: String): Any? = values[key] }
data class FixtureReceipt(
    val succeeded: Boolean,
    val sdkError: String = "OK",
    val sdkErrorCode: Int = 0,
    val port: Int = 39111,
    val opener: String? = "sdk",
    val moduleDir: String? = null,
) {
    val data = WireData(mapOf("pageOpener" to opener))
    fun int(key: String): Int? = if (key == "port") port else null
    fun string(key: String): String? = if (key == "moduleDir") moduleDir else null
}
object UltraSdkCredentials {
    val clientCalls = AtomicInteger()
    val openCalls = AtomicInteger()
    var open: suspend (String) -> FixtureReceipt = { FixtureReceipt(true) }
    fun client(context: Context): FixtureClient {
        clientCalls.incrementAndGet()
        return FixtureClient()
    }
}
class FixtureClient {
    suspend fun openModuleWebUi(id: String): FixtureReceipt {
        UltraSdkCredentials.openCalls.incrementAndGet()
        return UltraSdkCredentials.open(id)
    }
}
''',
    "EvidenceFixture.kt": '''package dev.maplesu.manager.modules.compat
enum class UltraModuleAction { OPEN_WEBUI }
enum class UltraModulePhase { PRE_EXEC_CHECK, WEBUI_START }
enum class UltraModuleProcessRole { MANAGER }
enum class UltraModuleOutcome { BLOCKED, FAILURE, SUCCESS, UNKNOWN }
data class UltraModuleEvent(
    val operationId: String, val action: UltraModuleAction, val bootId: String,
    val hostUtcIso: String, val processRole: UltraModuleProcessRole, val processPid: Int?,
    val phase: UltraModulePhase, val returnCode: Int?, val outcome: UltraModuleOutcome,
    val detail: String,
)
sealed interface UltraModuleEvidenceRecordResult {
    class Dropped(val reason: String) : UltraModuleEvidenceRecordResult
    object Appended : UltraModuleEvidenceRecordResult
}
class UltraModuleGateEvidenceLog(val appendLine: (String) -> Unit) {
    fun record(event: UltraModuleEvent): UltraModuleEvidenceRecordResult =
        error("Tests must inject their evidence sink")
}
''',
}

HOST_TEST = r'''package dev.maplesu.manager.modules
import android.content.Context
import com.maplesu.core.data.model.Module
import com.maplesu.core.ui.navigation3.WebUiOpenOrigin
import dev.maplesu.manager.modules.compat.UltraModuleEvent
import dev.maplesu.manager.modules.webui.*
import dev.maplesu.manager.runtime.ultra.*
import dev.maplesu.manager.workmode.ModeRuntime
import java.util.concurrent.CopyOnWriteArrayList
import java.util.concurrent.atomic.AtomicInteger
import kotlinx.coroutines.*
import org.junit.Assert.*
import org.junit.Before
import org.junit.Test

/** Only the host runner compiles this fixture-dependent test class. */
class ModuleWebUiSdkHostEntryTest {
    private val context = Context()
    private val events = CopyOnWriteArrayList<UltraModuleEvent>()
    private val probes = AtomicInteger()

    @Before fun reset() {
        ModeRuntime.activation = Any()
        UltraEnvironmentProbe.state = UltraEnvironmentProbe.State.Unknown
        UltraEnvironmentProbe.owner = ModuleWebUiSessions.OwnerScope(10123, 1, "host-a")
        UltraEnvironmentProbe.snapshotCalls.set(0)
        UltraEnvironmentProbe.ownerCalls.set(0)
        UltraSdkCredentials.clientCalls.set(0)
        UltraSdkCredentials.openCalls.set(0)
        UltraSdkCredentials.open = { FixtureReceipt(true) }
    }

    private suspend fun open(
        id: String = "maplesu:direct-entry",
        origin: WebUiOpenOrigin = WebUiOpenOrigin.USER_CLICK,
        sink: (UltraModuleEvent) -> Unit = { events += it },
        probe: HttpReadyProbe = HttpReadyProbe { probes.incrementAndGet(); HttpReadyResult.readyAt(it) },
    ) = ModuleWebUiLauncher.openDetailed(
        context, id, origin,
        litewebBaseProvider = { "http://127.0.0.1:39001/fixture/token/" },
        httpReadyProbe = probe,
        evidenceSink = sink,
    ) // SDK runner and compatibility callback deliberately use production defaults.

    @Test fun unknownNotInstalledAndFaultSnapshotsEachReachTheSdkOnce() = runBlocking {
        for (state in listOf(UltraEnvironmentProbe.State.Unknown,
            UltraEnvironmentProbe.State.NotInstalled, UltraEnvironmentProbe.State.Fault)) {
            UltraEnvironmentProbe.state = state
            val before = UltraSdkCredentials.openCalls.get()
            assertNull(open("maplesu:state-${state.name}"))
            assertEquals(before + 1, UltraSdkCredentials.openCalls.get())
        }
        assertEquals(3, UltraSdkCredentials.clientCalls.get())
        assertEquals(3, probes.get())
        assertEquals(0, context.started.size) // SDK receipt owns page navigation.
        val allowed = events.filter { it.detail.contains("stage=WEBUI_GATE_ALLOWED") }
        assertEquals(3, allowed.size)
        assertTrue(allowed.all { it.detail.contains("sdk=user_requested") })
        assertFalse(events.any { it.detail.contains("WEBUI_ENVIRONMENT_PREPAR") })
    }

    @Test fun notReadyPreservesItsRawSdkCodeAndDoesNotProbeOrRetry() = runBlocking {
        UltraSdkCredentials.open = { FixtureReceipt(false, "SDK_RUNTIME_NOT_READY", -19999) }
        val failure = open()
        assertEquals(WebUiFailureReason.SDK_REJECTED, failure?.reason)
        assertEquals("SDK_RUNTIME_NOT_READY", failure?.detail)
        assertEquals(1, UltraSdkCredentials.openCalls.get())
        assertEquals(0, probes.get())
        assertEquals(-19999, events.single { it.returnCode != null }.returnCode)
    }

    @Test fun alreadyRunningPreservesItsRawSdkCodeAndDoesNotRetry() = runBlocking {
        UltraSdkCredentials.open = { FixtureReceipt(false, "SERVER_RUNNING", -19918) }
        val failure = open()
        assertEquals(WebUiFailureReason.ALREADY_RUNNING, failure?.reason)
        assertEquals("SERVER_RUNNING", failure?.detail)
        assertEquals(1, UltraSdkCredentials.openCalls.get())
        assertEquals(0, probes.get())
        assertEquals(-19918, events.single { it.returnCode != null }.returnCode)
    }

    @Test fun transportExceptionRetainsItsClassWithoutAnEnvironmentRewrite() = runBlocking {
        UltraSdkCredentials.open = { throw IllegalArgumentException("transport fixture") }
        val failure = open()
        assertEquals(WebUiFailureReason.SDK_REJECTED, failure?.reason)
        assertEquals("IllegalArgumentException", failure?.detail)
        assertEquals(1, UltraSdkCredentials.openCalls.get())
        assertEquals(0, probes.get())
    }

    @Test fun invalidIdsProduceZeroSdkSubmissionsAndZeroEnvironmentReads() = runBlocking {
        for (id in listOf("maplesu:", "maplesu:.", "maplesu:..", "maplesu:a/b", "maplesu:a\u0000b")) {
            assertEquals(WebUiFailureReason.MODULE_ID_INVALID, open(id)?.reason)
        }
        assertEquals(0, UltraSdkCredentials.clientCalls.get())
        assertEquals(0, UltraSdkCredentials.openCalls.get())
        assertEquals(0, UltraEnvironmentProbe.snapshotCalls.get())
        assertEquals(0, probes.get())
    }

    @Test fun activationChangeBeforeSdkSubmissionKeepsTheScopeBoundary() = runBlocking {
        val failure = open(sink = {
            events += it
            if (it.detail.contains("stage=WEBUI_SDK_OPEN ")) ModeRuntime.activation = Any()
        })
        assertEquals(WebUiFailureReason.SDK_REJECTED, failure?.reason)
        assertEquals("SDK_CREDENTIAL_SCOPE_CHANGED", failure?.detail)
        assertEquals(0, UltraSdkCredentials.openCalls.get())
        assertEquals(0, context.started.size)
    }

    @Test fun ownerChangeBeforeManagerPageOpenKeepsTheScopeBoundary() = runBlocking {
        UltraSdkCredentials.open = { FixtureReceipt(true, opener = "manager", moduleDir = "/fixture/module") }
        val failure = open(probe = HttpReadyProbe {
            UltraEnvironmentProbe.owner = ModuleWebUiSessions.OwnerScope(10123, 2, "host-b")
            HttpReadyResult.readyAt(it)
        })
        assertEquals("SDK_CREDENTIAL_SCOPE_CHANGED", failure?.detail)
        assertEquals(1, UltraSdkCredentials.openCalls.get())
        assertEquals(0, context.started.size)
    }

    @Test fun unchangedOwnerAllowsExactlyOneManagerPageWithCapturedIdentity() = runBlocking {
        UltraSdkCredentials.open = { FixtureReceipt(true, opener = "manager", moduleDir = "/fixture/module") }
        assertNull(open())
        assertEquals(1, UltraSdkCredentials.openCalls.get())
        assertEquals(1, context.started.size)
        val extras = context.started.single().extras
        assertEquals("maplesu:direct-entry", extras["id"])
        assertEquals(10123, extras["uid"])
        assertEquals(1L, extras["epoch"])
        assertEquals("host-a", extras["host"])
        assertEquals(ModuleWebUiSessions.revision("maplesu:direct-entry"), extras["revision"])
    }

    @Test fun activationChangeBeforeManagerPageOpenKeepsTheScopeBoundary() = runBlocking {
        UltraSdkCredentials.open = { FixtureReceipt(true, opener = "manager", moduleDir = "/fixture/module") }
        val failure = open(probe = HttpReadyProbe {
            ModeRuntime.activation = Any()
            HttpReadyResult.readyAt(it)
        })
        assertEquals("SDK_CREDENTIAL_SCOPE_CHANGED", failure?.detail)
        assertEquals(1, UltraSdkCredentials.openCalls.get())
        assertEquals(0, context.started.size)
    }

    @Test fun overlappingLauncherCallsShareOneSdkRequest() = runBlocking {
        val entered = CompletableDeferred<Unit>()
        val release = CompletableDeferred<Unit>()
        UltraSdkCredentials.open = {
            entered.complete(Unit)
            release.await()
            FixtureReceipt(true)
        }
        withTimeout(5000) {
            val first = async { open("maplesu:launcher-flight") }
            entered.await()
            val second = async { open("maplesu:launcher-flight") }
            while (UltraEnvironmentProbe.ownerCalls.get() < 2) yield()
            delay(100)
            release.complete(Unit)
            assertNull(first.await())
            assertNull(second.await())
        }
        assertEquals(1, UltraSdkCredentials.openCalls.get())
        assertEquals(1, probes.get())
        assertEquals(1, events.count { it.detail.contains("stage=WEBUI_OPEN_MERGED ") })
    }

    @Test fun changedActivationOwnerAndRevisionDoNotJoinTheOldLauncherFlight() = runBlocking {
        for (change in 0..2) {
            reset()
            context.started.clear()
            val id = "maplesu:changed-flight-$change"
            val entered = CompletableDeferred<Unit>()
            val release = CompletableDeferred<Unit>()
            val count = AtomicInteger()
            UltraSdkCredentials.open = {
                val call = count.incrementAndGet()
                if (call == 1) { entered.complete(Unit); release.await() }
                FixtureReceipt(true, port = 39110 + call, opener = "manager", moduleDir = "/fixture/module")
            }
            withTimeout(5000) {
                val old = async { open(id) }
                entered.await()
                when (change) {
                    0 -> ModeRuntime.activation = Any()
                    1 -> UltraEnvironmentProbe.owner = ModuleWebUiSessions.OwnerScope(10123, 3, "host-new")
                    2 -> ModuleWebUiSessions.committed(id)
                }
                assertNull(open(id))
                assertEquals(2, count.get())
                assertEquals(1, context.started.size)
                release.complete(Unit)
                assertEquals("SDK_CREDENTIAL_SCOPE_CHANGED", old.await()?.detail)
            }
            assertEquals(1, context.started.size)
        }
    }

    @Test fun sequentialLauncherCallsEachSubmitToTheCurrentSdkClient() = runBlocking {
        assertNull(open("maplesu:sequential-entry"))
        assertNull(open("maplesu:sequential-entry"))
        assertEquals(2, UltraSdkCredentials.clientCalls.get())
        assertEquals(2, UltraSdkCredentials.openCalls.get())
        assertEquals(2, probes.get())
    }

    @Test fun declaredAvailabilityDoesNotReadEnvironmentOrCredentials() {
        assertTrue(ModuleWebUiLauncher.isAvailable(Module("maplesu:available"), context))
        assertFalse(ModuleWebUiLauncher.isAvailable(Module("maplesu:no-ui", false), context))
        assertFalse(ModuleWebUiLauncher.isAvailable(Module("script-module"), context))
        assertEquals(0, UltraEnvironmentProbe.snapshotCalls.get())
        assertEquals(0, UltraSdkCredentials.clientCalls.get())
    }

    @Test fun backgroundOriginDoesNotSubmitOrReadEnvironment() = runBlocking {
        assertNull(open(origin = WebUiOpenOrigin.PROCESS_START))
        assertEquals(0, UltraEnvironmentProbe.snapshotCalls.get())
        assertEquals(0, UltraSdkCredentials.openCalls.get())
    }
}
'''


def digest(value):
    return hashlib.sha256(value).hexdigest()


def counts_from_junit(output):
    matched = re.search(r"OK \((\d+) tests?\)", output)
    if matched:
        total = int(matched[1])
        return {"tests": total, "passed": total, "failed": 0}
    matched = re.search(r"Tests run:\s*(\d+),\s*Failures:\s*(\d+)", output)
    if matched:
        total, failed = map(int, matched.groups())
        return {"tests": total, "passed": total - failed, "failed": failed}
    return None


def run_logged(command, out, name):
    result = subprocess.run(command, capture_output=True, text=True, encoding="utf-8",
                            errors="replace", timeout=55)
    (out / (name + ".stdout.log")).write_text(result.stdout, encoding="utf-8")
    (out / (name + ".stderr.log")).write_text(result.stderr, encoding="utf-8")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", "--out", type=Path, required=True)
    parser.add_argument("--java", type=Path)
    args = parser.parse_args()
    out = args.output.resolve()
    out.mkdir(parents=True, exist_ok=False)
    inputs = out / "inputs"
    inputs.mkdir()
    originals = FULL_PRODUCTION + FULL_TESTS + [Path(__file__).resolve()]
    snapshots = {path: path.read_bytes() for path in originals}
    source_sha = {str(path): digest(value) for path, value in snapshots.items()}
    launcher = snapshots[FULL_PRODUCTION[0]].decode("utf-8-sig")
    forbidden = ["prepareEnvironment", "environmentProbe", "ModuleCatalog",
                 "UltraModuleCompatibilityGate", "UltraDeviceFactsCollector"]
    guards = {value: value not in launcher for value in forbidden}
    sources = []
    for path in FULL_PRODUCTION + FULL_TESTS:
        target = inputs / path.name
        target.write_bytes(snapshots[path])
        sources.append(target)
    for name, value in {**FIXTURES, "ModuleWebUiSdkHostEntryTest.kt": HOST_TEST}.items():
        target = inputs / name
        target.write_text(value, encoding="utf-8")
        sources.append(target)
    deps = [cached_jar(*item) for item in [
        ("org.jetbrains.kotlin", "kotlin-stdlib", "2.4.20"),
        ("org.jetbrains", "annotations", "13.0"),
        ("org.jetbrains.kotlinx", "kotlinx-coroutines-core-jvm", "1.11.0"),
        ("junit", "junit", "4.13.2"),
        ("org.hamcrest", "hamcrest-core", "1.3"),
    ]]
    compiler = cached_jar("org.jetbrains.kotlin", "kotlin-compiler-embeddable", "2.4.20")
    java = args.java or jdk_tool()
    version = run_logged([str(java), "-version"], out, "java-version")
    if version.returncode or not re.search(r'version "21\.', version.stderr + version.stdout):
        raise RuntimeError("This regression requires JDK 21; use --java")
    cp = os.pathsep.join(map(str, deps))
    classes = out / "classes"
    classes.mkdir()
    compile_command = [str(java), "-Xmx256m", "-XX:+UseSerialGC", "-cp",
                       os.pathsep.join(map(str, [compiler] + deps)),
                       "org.jetbrains.kotlin.cli.jvm.K2JVMCompiler", "-no-stdlib", "-no-reflect",
                       "-nowarn", "-jvm-target", "21", "-classpath", cp, "-d", str(classes),
                       *map(str, sources)]
    compiled = run_logged(compile_command, out, "compile")
    test_command = [str(java), "-Xmx128m", "-XX:+UseSerialGC", "-Dfile.encoding=UTF-8", "-cp",
                    os.pathsep.join([str(classes), cp]), "org.junit.runner.JUnitCore", *TEST_CLASSES]
    execution = run_logged(test_command, out, "test") if compiled.returncode == 0 else None
    output = "" if execution is None else execution.stdout + execution.stderr
    counts = counts_from_junit(output)
    after = {str(path): digest(path.read_bytes()) for path in originals}
    result = {
        "recordedAt": datetime.now(timezone.utc).isoformat(),
        "compileCommand": compile_command,
        "testCommand": test_command if execution else None,
        "compileExitCode": compiled.returncode,
        "testExitCode": execution.returncode if execution else None,
        "counts": counts,
        "sourceSha256": source_sha,
        "sourceUnchanged": source_sha == after,
        "launcherSourceGuards": guards,
        "compiledInputSha256": {path.name: digest(path.read_bytes()) for path in sources},
        "dependencySha256": {str(path): digest(Path(path).read_bytes()) for path in [java, compiler, *deps]},
        "productionFullFiles": [str(path.relative_to(ROOT)) for path in FULL_PRODUCTION],
        "fullTestFiles": [str(path.relative_to(ROOT)) for path in FULL_TESTS],
        "fixtures": list(FIXTURES),
        "deviceAccess": False,
        "gradleBuild": False,
        "deviceAcceptanceQualified": False,
        "scope": "Complete Launcher, Plan/coordinator/single-flight, Sessions and navigation policy. "
                 "Default SDK runner and compatibility callback execute. Android/activity, cached "
                 "probe/owner, activation, receipt transport, evidence storage and Soter are fixtures; "
                 "HTTP readiness is injected. Existing coordinator JUnit and new default-callback "
                 "JUnit are complete source files. Fixture-dependent full-entry JUnit is generated.",
    }
    result["passed"] = (compiled.returncode == 0 and execution is not None and execution.returncode == 0
                        and counts is not None and counts["failed"] == 0 and source_sha == after
                        and all(guards.values()))
    (out / "RESULT.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(compiled.stdout + compiled.stderr + output)
    print(json.dumps({key: result[key] for key in
                      ["compileExitCode", "testExitCode", "counts", "sourceUnchanged", "passed"]}))
    raise SystemExit(0 if result["passed"] else 1)


if __name__ == "__main__":
    main()
