"""Replay production SDK admission and router dispatch with explicit JNI boundary fixtures."""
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


TESTS = r'''package dev.maplesu.manager.runtime
import android.content.Context
import dev.maplesu.manager.runtime.ultra.*
import dev.maplesu.manager.runtime.ultra.bridge.NativeBridge
import dev.maplesu.manager.modules.UltraRootKeyStore
import dev.maplesu.manager.workmode.*
import org.junit.Assert.*
import org.junit.Before
import org.junit.After
import org.junit.Test

class RootRouterClientScopeTest {
 private val context = Context()
 private lateinit var router: RootExecutionRouter
 @Before fun reset() {
  Thread.interrupted(); RootExec.resetForTest()
  ModeRuntime.active = WorkMode.LITE; ModeRuntime.activation = Any()
  UltraEnvironmentAutoSetup.boot = "fixture-boot"
  UltraEnvironmentProbe.owner = UltraRuntimeClient.ManagerOwnerIdentity(10001, 1L, "ab".repeat(16))
  UltraEnvironmentProbe.snapshotReads = 0; UltraEnvironmentProbe.afterCapture = null
  UltraEnvironmentProbe.available = true; UltraEnvironmentProbe.backend = true
  UltraEnvironmentProbe.refreshState = UltraEnvironmentProbe.State.Running
  UltraEnvironmentProbe.refreshes = 0
  UltraEnvironmentProbe.invalidations = 0; UltraEnvironmentProbe.requests = 0
  UltraRootKeyStore.current = true
  UltraLegacyCredential.stored = null; UltraLegacyCredential.reads = 0
  NativeBridge.calls = 0; NativeBridge.fail = false; NativeBridge.missing = false
  NativeBridge.failCode = -9; NativeBridge.failError = "FIXTURE_ROOT_DENIED"
  NativeBridge.ownerQueries = 0; NativeBridge.ownerPresent = true; NativeBridge.ownerFail = false
  NativeBridge.publisherCalls = 0; NativeBridge.legacyCalls = 0
  NativeBridge.commands.clear(); NativeBridge.legacyValues.clear()
  NativeBridge.publisherDigests.clear(); NativeBridge.publisherBytes.clear()
  router = RootExecutionRouter.production(context); RootExec.installForTest(router)
 }
 @After fun cleanup() { RootExec.resetForTest(); Thread.interrupted() }
 private fun execute(script: String): RootExecResult {
  assertSame(router, RootExec.current())
  return RootExec.execute(context, script).also { assertSame(router, RootExec.current()) }
 }
 private fun success(result: RootExecResult) {
  assertTrue("${result.code}:${result.detail}", result.ok)
  assertEquals(RootBackend.ULTRA_ENV, result.backend); assertEquals("fixture-output", result.output)
 }
 @Test fun installedProductionRouterAcceptsTheNextIndependentOwnerGeneration() {
  success(execute("printf first-owner")); assertEquals(1, NativeBridge.calls)
  UltraEnvironmentProbe.owner = checkNotNull(UltraEnvironmentProbe.owner).copy(epoch = 2L)
  success(execute("printf second-owner"))
  assertEquals(2, NativeBridge.calls); assertEquals(2, NativeBridge.commands.size)
 }
 @Test fun installedProductionRouterAcceptsTheNextIndependentActivation() {
  success(execute("printf first-activation")); assertEquals(1, NativeBridge.calls)
  ModeRuntime.activation = Any()
  success(execute("printf second-activation"))
  assertEquals(2, NativeBridge.calls); assertEquals(2, NativeBridge.commands.size)
 }
 @Test fun eachIndependentCommandDispatchesOnceForItsReceiptAndDecode() {
  success(execute("printf first-client")); assertEquals(1, NativeBridge.calls)
  success(execute("printf second-client")); assertEquals(2, NativeBridge.calls)
  assertEquals(2, NativeBridge.calls); assertEquals(2, NativeBridge.commands.size)
 }
 @Test fun cachedOwnerChangeDuringClientCreationStillDispatchesOnce() {
  UltraEnvironmentProbe.afterCapture = {
   UltraEnvironmentProbe.owner = checkNotNull(UltraEnvironmentProbe.owner).copy(epoch = 2L)
  }
  success(execute("printf stale-request"))
  assertEquals(1, NativeBridge.calls); assertEquals(1, NativeBridge.commands.size)
 }
 @Test fun sdkFailureIsReturnedAfterExactlyOneSubmission() {
  NativeBridge.fail = true
  val result = execute("printf failed-mutation")
  assertFalse(result.ok); assertEquals(-9, result.code)
  assertTrue(result.detail, result.detail.startsWith("ULTRA_ROOT_FAILED:FIXTURE_ROOT_DENIED"))
  assertEquals(1, NativeBridge.calls)
  assertEquals(1, NativeBridge.commands.size)
 }
 @Test fun missingReceiptIsReturnedAfterExactlyOneSubmission() {
  NativeBridge.missing = true
  val result = execute("printf missing-receipt")
  assertFalse(result.ok)
  assertTrue(result.detail, result.detail.startsWith("ULTRA_ROOT_FAILED:MAPLESU_BRIDGE_UNPARSEABLE"))
  assertEquals(1, NativeBridge.calls)
  assertEquals(1, NativeBridge.commands.size)
 }
 private fun command() = UltraRootCommandReceipt("printf direct-request").command
 private fun publisher(client: UltraRuntimeClient) = client.publishPolicyBackend("cd".repeat(32), byteArrayOf(1, 2, 3))
 @Test fun cachedOwnerGenerationChangeAfterCaptureStillSubmitsNativeOperation() {
  val client = UltraSdkCredentials.client(context)
  UltraEnvironmentProbe.owner = checkNotNull(UltraEnvironmentProbe.owner).copy(epoch = 2L)
  assertTrue(client.runRootCommand(command()).succeeded); assertEquals(1, NativeBridge.calls)
 }
 @Test fun cachedOwnerDisappearingAfterCaptureStillSubmitsNativeOperation() {
  val client = UltraSdkCredentials.client(context); UltraEnvironmentProbe.owner = null
  assertTrue(client.runRootCommand(command()).succeeded); assertEquals(1, NativeBridge.calls)
 }
 @Test fun staleUnavailableHealthStillSubmitsExplicitRootOperation() {
  UltraEnvironmentProbe.available = false; UltraEnvironmentProbe.backend = false
  UltraEnvironmentProbe.refreshState = UltraEnvironmentProbe.State.Unavailable
  success(execute("printf unavailable-cache"))
  assertEquals(1, NativeBridge.calls); assertEquals(0, UltraEnvironmentProbe.refreshes)
 }
 @Test fun retiredScopeDoesNotSubmitNativeOperation() {
  val receipt = UltraRuntimeClient().scoped { false }.runRootCommand(command())
  assertFalse(receipt.succeeded); assertEquals("SDK_IDENTITY_SCOPE_CHANGED", receipt.sdkError)
  assertEquals(0, NativeBridge.calls)
 }
 @Test fun retiredPublisherScopeDoesNotSubmitPayload() {
  val receipt = publisher(UltraRuntimeClient().scoped { false })
  assertFalse(receipt.succeeded); assertEquals("SDK_IDENTITY_SCOPE_CHANGED", receipt.sdkError)
  assertEquals(0, NativeBridge.publisherCalls)
  assertTrue(NativeBridge.publisherDigests.isEmpty()); assertTrue(NativeBridge.publisherBytes.isEmpty())
 }
 @Test fun publisherNativeDenialIsPreservedWithoutReplay() {
  NativeBridge.fail = true
  val receipt = publisher(UltraRuntimeClient().scoped { true })
  assertFalse(receipt.succeeded); assertEquals("FIXTURE_ROOT_DENIED", receipt.sdkError)
  assertEquals(-9, receipt.sdkErrorCode); assertEquals("fixture-native-reason", receipt.reason)
  assertEquals(1, NativeBridge.publisherCalls); assertEquals(0, NativeBridge.calls)
 }
 @Test fun publisherMissingReceiptStaysUnknownWithoutReplay() {
  NativeBridge.missing = true
  val receipt = publisher(UltraRuntimeClient().scoped { true })
  assertFalse(receipt.succeeded); assertEquals("MAPLESU_BRIDGE_UNPARSEABLE", receipt.sdkError)
  assertEquals(1, NativeBridge.publisherCalls); assertEquals(0, NativeBridge.calls)
 }
 @Test fun runtimeNotStartedFailureRemainsNative19999AfterOneSubmission() {
  NativeBridge.fail = true; NativeBridge.failCode = -19999; NativeBridge.failError = "FIXTURE_RUNTIME_NOT_STARTED"
  val result = execute("printf runtime-absent")
  assertFalse(result.ok); assertEquals(-19999, result.code)
  assertTrue(result.detail, result.detail.startsWith("ULTRA_ROOT_FAILED:FIXTURE_RUNTIME_NOT_STARTED"))
  assertEquals(1, NativeBridge.calls); assertEquals(1, NativeBridge.commands.size)
 }
 @Test fun modernClientIgnoresNullProbeAndStoredLegacy() {
  UltraEnvironmentProbe.owner = null; UltraLegacyCredential.stored = UltraLegacyCredential("fixture-stored-legacy")
  success(execute("printf native-owner"))
  assertEquals(0, NativeBridge.ownerQueries); assertEquals(0, UltraLegacyCredential.reads)
  assertEquals(0, NativeBridge.legacyCalls); assertEquals(1, NativeBridge.calls)
 }
 @Test fun ordinaryRequestDoesNotSelectStoredLegacyFromOwnerQueryFixture() {
  NativeBridge.ownerPresent = false; UltraLegacyCredential.stored = UltraLegacyCredential("fixture-stored-legacy")
  success(execute("printf legacy-owner"))
  assertEquals(0, NativeBridge.ownerQueries); assertEquals(0, UltraLegacyCredential.reads)
  assertEquals(0, NativeBridge.legacyCalls); assertTrue(NativeBridge.legacyValues.isEmpty())
  assertEquals(1, NativeBridge.calls)
 }
 @Test fun ownerQueryFailureFixtureDoesNotPrecedeOrdinaryRequest() {
  NativeBridge.ownerFail = true
  success(execute("printf owner-query-failed"))
  assertEquals(0, NativeBridge.ownerQueries); assertEquals(1, NativeBridge.calls)
 }
 @Test fun missingOwnerAndLegacyFixturesDoNotBlockOrdinaryRequest() {
  NativeBridge.ownerPresent = false
  success(execute("printf no-credential"))
  assertEquals(0, NativeBridge.ownerQueries); assertEquals(1, NativeBridge.calls)
 }
 @Test fun markerIgnoresCachedOwnerGeneration() {
  val current = UltraSdkCredentials.captureOwnerMarker(context)
  UltraEnvironmentProbe.owner = checkNotNull(UltraEnvironmentProbe.owner).copy(epoch = 2L)
  assertTrue(current())
 }
 @Test fun markerIgnoresCachedOwnerDisappearance() {
  val current = UltraSdkCredentials.captureOwnerMarker(context); UltraEnvironmentProbe.owner = null
  assertTrue(current())
 }
 @Test fun markerStillTracksBootActivationAndRemoval() {
  var current = UltraSdkCredentials.captureOwnerMarker(context)
  UltraEnvironmentAutoSetup.boot = "next-boot"; assertFalse(current())
  current = UltraSdkCredentials.captureOwnerMarker(context)
  ModeRuntime.activation = Any(); assertFalse(current())
  current = UltraSdkCredentials.captureOwnerMarker(context)
  UltraRootKeyStore.current = false; assertFalse(current())
 }
 @Test fun scopedCopyRetainsInjectedRootRunnerWithoutNativeReplay() {
  var calls = 0
  val client = UltraRuntimeClient(RootScriptRunner { calls++; SuExecResult(7, "fixture-runner-output") }).scoped { true }
  val receipt = client.runRootCommand("printf injected-runner")
  assertFalse(receipt.succeeded); assertEquals("MAPLESU_ROOT_COMMAND_EXIT", receipt.sdkError)
  assertEquals(7, receipt.int("exitCode")); assertEquals(1, calls); assertEquals(0, NativeBridge.calls)
 }
 @Test fun scopedCopyRetainsLegacyCredential() {
  val client = UltraRuntimeClient().withLegacyCredential(UltraLegacyCredential("fixture-direct-legacy")).scoped { true }
  assertTrue(client.runRootCommand(command()).succeeded)
  assertEquals(1, NativeBridge.calls); assertEquals(listOf("fixture-direct-legacy"), NativeBridge.legacyValues)
 }
 @Test fun interruptedRouterDoesNotSubmitOrQueryOwner() {
  Thread.currentThread().interrupt()
  val result = execute("printf interrupted-router")
  assertFalse(result.ok); assertEquals("ROOT_EXECUTION_INTERRUPTED", result.detail)
  assertEquals(0, NativeBridge.calls); assertEquals(0, NativeBridge.ownerQueries)
 }
 @Test fun expiredRouterDeadlineDoesNotSubmitOrQueryOwner() {
  val result = PageReadDeadline.onWorker(System.nanoTime() - 1L) { execute("printf expired-router") }
  assertFalse(result.ok); assertEquals("ROOT_EXECUTION_DEADLINE_EXCEEDED", result.detail)
  assertEquals(0, NativeBridge.calls); assertEquals(0, NativeBridge.ownerQueries)
 }
 @Test fun interruptedWrapperDoesNotSubmitRootOrPublisher() {
  val client = UltraRuntimeClient().scoped { false }; Thread.currentThread().interrupt()
  assertEquals("MAPLESU_SDK_INTERRUPTED", client.runRootCommand(command()).sdkError)
  assertEquals("MAPLESU_SDK_INTERRUPTED", publisher(client).sdkError)
  assertEquals(0, NativeBridge.calls); assertEquals(0, NativeBridge.publisherCalls)
 }
 @Test fun expiredWrapperDeadlineDoesNotSubmitRootOrPublisher() {
  val client = UltraRuntimeClient().scoped { false }
  PageReadDeadline.onWorker(System.nanoTime() - 1L) {
   assertEquals("MAPLESU_SDK_DEADLINE_EXCEEDED", client.runRootCommand(command()).sdkError)
   assertEquals("MAPLESU_SDK_DEADLINE_EXCEEDED", publisher(client).sdkError)
  }
  assertEquals(0, NativeBridge.calls); assertEquals(0, NativeBridge.publisherCalls)
 }
}
'''


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--source-root", type=Path,
        help="Use frozen runtime sources from this directory; files absent there use the production tree.")
    args = parser.parse_args()
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    runtime = ROOT / "manager/src/main/java/dev/maplesu/manager/runtime"
    names = ["RootExecutionRouter.kt", "BoundedPageRead.kt",
        "UltraRootCommandReceipt.kt", "RootServiceBootstrap.kt", "ultra/UltraRuntimeClient.kt",
        "ultra/UltraReceipt.kt", "ultra/UltraSdkSession.kt", "ultra/UltraSuChannel.kt",
        "ultra/bridge/NativeBridge.java"]
    def source_path(name):
        if args.source_root:
            for candidate in [args.source_root / Path(name).name, args.source_root / name]:
                if candidate.is_file():
                    return candidate.resolve()
        return runtime / name
    inputs = [source_path(name) for name in names]
    logical_names = [(runtime / name).relative_to(ROOT).as_posix() for name in names]
    digests = {name: hashlib.sha256(path.read_bytes()).hexdigest() for name, path in zip(logical_names, inputs)}
    consumed_paths = {name: str(path) for name, path in zip(logical_names, inputs)}
    router, _, _, _, client, receipt, session, channel, bridge = [p.read_text(encoding="utf-8-sig") for p in inputs]
    production = block(router, "fun production(context: Context)")
    receiver = re.search(r"val receipt\s*(?::\s*NativeReceipt)?\s*=\s*(\w+)\.runRootCommand", production)
    assert receiver and re.search(r"command\.decodeSdk\(receipt,\s*" + receiver[1] + r"::decodeText\)", production), \
        "Receipt and decode must use the same local client binding"
    methods = [block(client, marker) for marker in ["private fun call(", "private fun localCall(",
        "internal constructor(rootCommands:", "fun runRootCommand(", "private fun callWithIdentity(",
        "internal fun publishPolicyBackend(", "companion object {"]]
    methods += [client[client.index("fun queryManagerOwnerIdentity("):client.index("    internal fun probeManagerOwnerRoot(")].strip(),
        block(client, "data class ManagerOwnerIdentityResult(")]
    methods += [client[client.index("internal fun scoped("):client.index("    /** Read-only readiness")].strip(),
        client[client.index("private fun deadlineExceeded("):client.index("    // Compiled identity")].strip(),
        client[client.index("fun decodeText("):client.index("    internal fun logPolicyScope(")].strip()]
    load_start = client.index("private val loadFailure:")
    load_failure = client[load_start:client.index("    val bridgeLoaded:", load_start)].strip()
    owner = re.search(r"    data class ManagerOwnerIdentity\([^\n]+", client)[0].strip()
    fields = "\n".join(re.findall(r"^    private var (?:rootCommands|identityCurrent|lifecycleCurrent|legacyCredential):[^\n]+", client, re.M))
    fixtures = {
        "Context.kt": "package android.content\nopen class Context { val applicationContext get() = this }\n",
        "Looper.kt": "package android.os\nclass Looper { companion object { private val main = Looper(); fun myLooper(): Looper? = null; fun getMainLooper(): Looper = main } }\n",
        "Process.kt": "package android.os\nobject Process { fun myUid() = 10001 }\n",
        "Log.kt": "package android.util\nobject Log { fun w(tag: String, message: String, error: Throwable?): Int = 0 }\n",
        "Mode.kt": "package dev.maplesu.manager.workmode\nenum class WorkMode { LITE, KSU }\nobject ModeRuntime { var active: WorkMode? = WorkMode.LITE; var activation: Any = Any() }\n",
        "Hook.kt": '''package dev.maplesu.manager.runtime
import android.content.Context
object HookRootExecutor { fun production(context: Context): RootExecutor = object: RootExecutor {
 override val backend = RootBackend.HOOK
 override fun available() = false
 override fun run(script: String): RootExecResult = error("Unexpected Hook submission")
} }
''',
        "UltraBoundary.kt": '''package dev.maplesu.manager.runtime.ultra
import android.content.Context
object UltraEnvironmentAutoSetup { var boot: String? = "fixture-boot"; fun currentBootId() = boot }
object UltraEnvironmentProbe {
 enum class State { Running, Unavailable }
 data class Snapshot(val managerOwnerIdentity: UltraRuntimeClient.ManagerOwnerIdentity?)
 var owner: UltraRuntimeClient.ManagerOwnerIdentity? = null
 var snapshotReads = 0; var invalidations = 0; var requests = 0; var refreshes = 0
 var available = true; var backend = true; var refreshState = State.Running
 var afterCapture: (() -> Unit)? = null
 fun currentSnapshot(): Snapshot { snapshotReads++; return Snapshot(owner) }
 fun currentSnapshot(context: Context): Snapshot {
  val hook = afterCapture; afterCapture = null; hook?.invoke(); return currentSnapshot()
 }
 fun isRunning() = available
 fun isRootAvailable(context: Context) = available
 fun usesUltraBackend(context: Context) = backend
 fun refresh(context: Context, force: Boolean): State { refreshes++; return refreshState }
 fun invalidateAvailability() { invalidations++ }
 fun requestRefresh(context: Context) { requests++ }
}
object UltraSdkSession { fun current(context: Context): Any? = null }
class UltraLegacyCredential(val value: String) {
 companion object {
  var stored: UltraLegacyCredential? = null; var reads = 0
  fun read(context: Context): UltraLegacyCredential? { reads++; return stored }
 }
}
class UltraAuthorizationResult { companion object { fun parse(value: org.json.JSONObject?): UltraAuthorizationResult? = null } }
object UltraSdkLogging { fun redact(value: String?) = value.orEmpty() }
''',
        "KeyBoundary.kt": '''package dev.maplesu.manager.modules
import android.content.Context
object UltraRootKeyStore {
 var current = true
 fun captureOwnerMarker(context: Context): () -> Boolean = { current }
 fun isSuspended(context: Context) = false
}
''',
        "StoredInputs.kt": "package dev.maplesu.manager.compat\nobject StoredInputs { fun receiptBackend(value: String) = value; fun error(value: String) = value }\n",
        "RootRouterClientScopeTest.kt": TESTS,
        "UltraSdkCredentials.kt": '''package dev.maplesu.manager.runtime.ultra
import android.content.Context
import dev.maplesu.manager.runtime.HookRootExecutor
import dev.maplesu.manager.workmode.ModeRuntime
''' + block(session, "internal object UltraSdkCredentials"),
        "UltraRuntimeClient.kt": '''package dev.maplesu.manager.runtime.ultra
import android.util.Log
import android.os.Process
import dev.maplesu.manager.runtime.PageReadDeadline
import dev.maplesu.manager.runtime.ultra.bridge.NativeBridge
import java.net.URLDecoder
import java.util.concurrent.CancellationException
import org.json.JSONObject
class UltraRuntimeClient() {
''' + fields + "\n" + load_failure + "\n" + owner + "\n" + "\n".join(methods) + "\n}\n" + block(client, "internal fun parseManagerOwnerIdentity("),
        "RuntimeTypes.kt": "package dev.maplesu.manager.runtime.ultra\n" + block(client, "internal fun interface RootScriptRunner") + "\n" + block(channel, "data class SuExecResult("),
        "NativeReceipt.kt": "package dev.maplesu.manager.runtime.ultra\nimport org.json.*\nimport java.net.URLEncoder\n" + block(receipt, "data class NativeReceipt("),
    }
    generated = []
    for name, source in fixtures.items():
        target = out / name
        target.write_text(source, encoding="utf-8")
        generated.append(target)
    bridge_methods = []
    bodies = {
        "runRootCmd": r'''calls++; commands.add(cmd);
            if (missing) return null;
            if (fail) return denial("run_root_cmd");
            java.util.regex.Matcher marker = java.util.regex.Pattern.compile("MAPLESU_ROOT_EXIT:([A-Za-z0-9-]+):").matcher(cmd);
            if (!marker.find()) throw new AssertionError("Missing production shell receipt");
            String output = "fixture-output\nMAPLESU_ROOT_EXIT:" + marker.group(1) + ":0\n";
            return new org.json.JSONObject().put("backend", "maplesu_ultra").put("operation", "run_root_cmd")
                .put("ok", true).put("sdkError", "OK").put("sdkErrorCode", 0)
                .put("data", new org.json.JSONObject().put("result", java.net.URLEncoder.encode(output, "UTF-8"))).toString();''',
        "publishPolicyBackend": r'''publisherCalls++; publisherDigests.add(sha256); publisherBytes.add(verifiedBytes.clone());
            if (missing) return null;
            if (fail) return denial("publish_policy_backend");
            return envelope("publish_policy_backend").toString();''',
        "queryManagerOwnerIdentity": r'''ownerQueries++;
            if (ownerFail) return "{\"backend\":\"maplesu_ultra\",\"operation\":\"query_manager_owner_identity\",\"ok\":false,\"sdkError\":\"FIXTURE_QUERY_FAILED\",\"sdkErrorCode\":-17}";
            return envelope("query_manager_owner_identity").put("data", new org.json.JSONObject()
                .put("ownerBound", ownerPresent).put("liveRootVerified", false)
                .put("protocolVersion", 3).put("metadataVersion", 3).put("ownerSchema", 1)
                .put("fullUid", 10001).put("epoch", 1L).put("hostInstance", "abababababababababababababababab")).toString();''',
        "invokeWithDeadline": "try { return callback.call(); } catch (Exception error) { throw new RuntimeException(error); }",
        "invokeWithLegacyCredential": "legacyCalls++; legacyValues.add(credential); try { return callback.call(); } catch (Exception error) { throw new RuntimeException(error); }",
    }
    for name, body in bodies.items():
        declaration = re.search(r"public static native String " + name + r"\([^;]*;", bridge)
        assert declaration, "Missing production bridge declaration: " + name
        method = declaration[0].replace(" native ", " ").removesuffix(";")
        bridge_methods.append(method + " throws Exception { " + body + " }")
    bridge_fixture = out / "NativeBridge.java"
    bridge_fixture.write_text("package dev.maplesu.manager.runtime.ultra.bridge;\npublic final class NativeBridge {\n"
        "public static int calls, ownerQueries, publisherCalls, legacyCalls, failCode = -9;\n"
        "public static boolean fail, missing, ownerPresent = true, ownerFail;\n"
        "public static String failError = \"FIXTURE_ROOT_DENIED\";\n"
        "public static final java.util.List<String> commands = new java.util.ArrayList<>();\n"
        "public static final java.util.List<String> legacyValues = new java.util.ArrayList<>();\n"
        "public static final java.util.List<String> publisherDigests = new java.util.ArrayList<>();\n"
        "public static final java.util.List<byte[]> publisherBytes = new java.util.ArrayList<>();\n"
        "private static org.json.JSONObject envelope(String operation) { return new org.json.JSONObject()"
        ".put(\"backend\", \"maplesu_ultra\").put(\"operation\", operation).put(\"ok\", true)"
        ".put(\"sdkError\", \"OK\").put(\"sdkErrorCode\", 0); }\n"
        "private static String denial(String operation) { return envelope(operation).put(\"ok\", false)"
        ".put(\"sdkError\", failError).put(\"sdkErrorCode\", failCode).put(\"reason\", \"fixture-native-reason\").toString(); }\n"
        + "\n".join(bridge_methods) + "\n}\n", encoding="utf-8")
    deps = [cached_jar(*item) for item in [("org.jetbrains.kotlin", "kotlin-stdlib", "2.4.20"),
        ("org.jetbrains", "annotations", "13.0"), ("org.jetbrains.kotlinx", "kotlinx-coroutines-core-jvm", "1.11.0"),
        ("org.json", "json", "20240303"), ("junit", "junit", "4.13.2"), ("org.hamcrest", "hamcrest-core", "1.3")]]
    compiler = cached_jar("org.jetbrains.kotlin", "kotlin-compiler-embeddable", "2.4.20")
    classes = out / "classes"
    classes.mkdir(exist_ok=True)
    cp = os.pathsep.join(map(str, [classes, *deps]))
    commands = [[jdk_tool(), "-Xmx256m", "-cp", os.pathsep.join(map(str, [compiler, *deps])),
        "org.jetbrains.kotlin.cli.jvm.K2JVMCompiler", "-no-stdlib", "-no-reflect", "-nowarn", "-jvm-target", "17",
        "-classpath", cp, "-d", classes, *inputs[:4], *generated, bridge_fixture],
        [jdk_tool("javac"), "-encoding", "UTF-8", "-cp", cp, "-d", classes, bridge_fixture],
        [jdk_tool(), "-Dfile.encoding=UTF-8", "-cp", cp, "org.junit.runner.JUnitCore",
            "dev.maplesu.manager.runtime.RootRouterClientScopeTest"]]
    logs = []
    stage = "kotlin"
    result = None
    for stage, command in zip(["kotlin", "javac", "junit"], commands):
        result = subprocess.run(list(map(str, command)), cwd=ROOT, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=55)
        logs.append("[" + stage + "]\n" + result.stdout + result.stderr)
        if result.returncode:
            break
    unchanged = all(hashlib.sha256(Path(consumed_paths[name]).read_bytes()).hexdigest() == digest
        for name, digest in digests.items())
    log = "\n".join(logs)
    (out / "regression.log").write_text(log, encoding="utf-8")
    record = dict(passed=result.returncode == 0 and unchanged, stage=stage, exitCode=result.returncode,
        recordedAt=datetime.now(timezone.utc).isoformat(), deviceAccess=False, gradleUsed=False,
        receiptDecodeSameClientBinding=receiver[1], productionInputsUnchanged=unchanged,
        productionSha256=digests, productionConsumedPaths=consumed_paths,
        testCount=len(re.findall(r"@Test\s+fun\s+", TESTS)),
        nativeBoundaryFixtures=["runRootCmd", "publishPolicyBackend", "queryManagerOwnerIdentity",
            "invokeWithDeadline", "invokeWithLegacyCredential"],
        credentialStoreAndHealthAreFixtures=True, compiledProductionOwnerParser=True,
        runnerSha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        commands=[list(map(str, command)) for command in commands])
    (out / "result.json").write_text(json.dumps(record, indent=2), encoding="utf-8")
    print(log)
    print(json.dumps({key: value for key, value in record.items()
        if key not in {"commands", "productionSha256", "productionConsumedPaths"}}, indent=2))
    return 0 if record["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
