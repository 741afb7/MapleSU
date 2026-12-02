"""Execute full module-policy repository routing with host transport fixtures.

Repository, policy state, work-mode enum and native receipt parsing are production
sources. Android preferences, mode observation and SDK/hook transports are fixtures.
The fixture-only JUnit class stays here so Android unit tests need no fake setters.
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
sys.path.insert(0, str(ROOT / 'tools/specgen'))
from specgen.product import cached_jar

MAIN = ROOT / 'manager/src/main/java/dev/maplesu/manager'
REPOSITORY = MAIN / 'modules/UltraModulePolicyRepository.kt'
TEST_CLASS = 'dev.maplesu.manager.modules.UltraModulePolicyRepositoryRoutingTest'

FIXTURES = {
    'Context.kt': '''package android.content
class Context {
    private val preferences = SharedPreferences()
    fun getSharedPreferences(name: String, mode: Int): SharedPreferences = preferences
    companion object { const val MODE_PRIVATE = 0 }
}
class SharedPreferences {
    private val values = mutableMapOf<String, Boolean>()
    fun getBoolean(key: String, default: Boolean): Boolean = values[key] ?: default
    fun edit(): Editor = Editor(values)
    class Editor(private val values: MutableMap<String, Boolean>) {
        fun putBoolean(key: String, value: Boolean): Editor = apply { values[key] = value }
        fun commit(): Boolean = true
    }
}
''',
    'Log.kt': '''package android.util
object Log { fun w(tag: String, message: String, error: Throwable): Int = 0 }
''',
    'ModeRuntime.kt': '''package dev.maplesu.manager.workmode
// Lifecycle detection and activation are outside this repository-routing seam.
object ModeRuntime { var active: WorkMode? = null }
''',
    'StoredInputs.kt': '''package dev.maplesu.manager.compat
object StoredInputs {
    fun receiptBackend(value: String): String = value
    fun error(value: String): String = value
}
''',
    'SdkTransport.kt': '''package dev.maplesu.manager.runtime.ultra
import android.content.Context
import dev.maplesu.manager.modules.RoutingFixture
import dev.maplesu.manager.workmode.ModeRuntime
import dev.maplesu.manager.workmode.WorkMode
object UltraSdkCredentials {
    fun hookWithoutSdk(context: Context): Boolean = RoutingFixture.explicitHook
    fun client(context: Context): UltraRuntimeClient {
        RoutingFixture.clientCalls++
        return UltraRuntimeClient()
    }
}
class UltraRuntimeClient {
    fun modulePolicySettings(requested: Int): NativeReceipt {
        RoutingFixture.sdkCalls += requested
        return RoutingFixture.sdkReply(requested)
    }
    companion object { const val BACKEND = "maplesu_ultra" }
}
object UltraEnvironmentProbe {
    enum class State { Running, NotInstalled, Fault, Unknown, NoKey }
    var currentState = State.Unknown
    @USES_ULTRA_BACKEND@
}
''',
    'HookTransport.kt': '''package dev.maplesu.manager.modules
import android.content.Context
import dev.maplesu.manager.runtime.ultra.NativeReceipt
import dev.maplesu.manager.runtime.ultra.UltraEnvironmentProbe
import dev.maplesu.manager.workmode.ModeRuntime
import dev.maplesu.manager.workmode.WorkMode
import java.io.File
import org.json.JSONObject

object RoutingFixture {
    var explicitHook = false
    var clientCalls = 0
    var ensureCalls = 0
    val sdkCalls = mutableListOf<Int>()
    val hookCalls = mutableListOf<String>()
    var hookSuccess = true
    var hookPayload = policy()
    var sdkReply: (Int) -> NativeReceipt = { receipt(policy(if (it == -1) 1 else it and 3)) }
    fun policy(requested: Int = 1, effective: Int? = 1, capabilities: Int = 1): JSONObject =
        JSONObject().put("requested", requested).put("effective", effective ?: JSONObject.NULL)
            .put("capabilities", capabilities)
    fun receipt(data: JSONObject?): NativeReceipt = checkNotNull(NativeReceipt.parse(JSONObject()
        .put("backend", "maplesu_ultra").put("operation", "module_policy_settings")
        .put("ok", true).put("sdkError", "OK").put("sdkErrorCode", 0)
        .put("data", data ?: JSONObject.NULL).toString()))
    fun clearCalls() { clientCalls = 0; ensureCalls = 0; sdkCalls.clear(); hookCalls.clear() }
    fun reset(mode: WorkMode? = null, hook: Boolean = false,
              state: UltraEnvironmentProbe.State = UltraEnvironmentProbe.State.Unknown) {
        ModeRuntime.active = mode; explicitHook = hook; UltraEnvironmentProbe.currentState = state
        hookSuccess = true; hookPayload = policy()
        sdkReply = { receipt(policy(if (it == -1) 1 else it and 3)) }
        clearCalls()
    }
}
object ModuleToolDeployment {
    fun policySource(context: Context): File = File("/fixture/module-policy")
}
object HookPolicyBackend {
    fun ensure(context: Context) { RoutingFixture.ensureCalls++ }
    fun canAttempt(context: Context): Boolean = false
}
data class HookResult(val isSuccess: Boolean, val code: Int, val out: String, val err: String)
object RootExecModuleScriptRunner {
    fun runHook(context: Context, command: String): HookResult {
        RoutingFixture.hookCalls += command.substringAfter("' ")
        return HookResult(RoutingFixture.hookSuccess, if (RoutingFixture.hookSuccess) 0 else 1,
            RoutingFixture.hookPayload.toString(), "fixture hook error")
    }
}
''',
    'UltraModulePolicyRepositoryRoutingTest.kt': '''package dev.maplesu.manager.modules
import android.content.Context
import dev.maplesu.manager.runtime.ultra.NativeReceipt
import dev.maplesu.manager.runtime.ultra.UltraEnvironmentProbe
import dev.maplesu.manager.workmode.WorkMode
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test

class UltraModulePolicyRepositoryRoutingTest {
    private val context = Context()
    private val states = UltraEnvironmentProbe.State.entries
    private val sdkModes = listOf(null, WorkMode.LITE)
    private fun assertSdkOnly(requested: Int) {
        assertEquals(listOf(requested), RoutingFixture.sdkCalls)
        assertEquals(1, RoutingFixture.clientCalls)
        assertTrue(RoutingFixture.hookCalls.isEmpty())
        assertEquals(0, RoutingFixture.ensureCalls)
    }
    private fun assertNoSubmission() {
        assertEquals(0, RoutingFixture.clientCalls)
        assertTrue(RoutingFixture.sdkCalls.isEmpty())
        assertTrue(RoutingFixture.hookCalls.isEmpty())
        assertEquals(0, RoutingFixture.ensureCalls)
    }
    private fun readSdkStates(mode: WorkMode?) {
        for (state in states) {
            RoutingFixture.reset(mode, state = state)
            val effective = if (state == UltraEnvironmentProbe.State.Running) 1 else null
            val caps = if (effective == null) 0 else 1
            RoutingFixture.sdkReply = { RoutingFixture.receipt(RoutingFixture.policy(1, effective, caps)) }
            val result = UltraModulePolicyRepository.read(context)
            assertEquals(UltraModulePolicyBackend.SDK, result.backend)
            assertEquals(1, result.requested); assertEquals(effective, result.effective)
            assertEquals(caps, result.capabilities); assertTrue(result.loaded)
            assertSdkOnly(-1)
        }
    }
    @Test fun unknownModeReadsSdkInEveryObservedEnvironmentState() { readSdkStates(null) }
    @Test fun liteModeReadsSdkInEveryObservedEnvironmentState() { readSdkStates(WorkMode.LITE) }
    @Test fun sdkSavesSubmitOnceInEveryModeAndObservedState() {
        for (mode in sdkModes) for (state in states) for (requested in listOf(0, 1, 3)) {
            RoutingFixture.reset(mode, state = state)
            val result = UltraModulePolicyRepository.save(context, requested)
            assertEquals(UltraModulePolicyBackend.SDK, result.backend)
            assertEquals(requested, result.requested); assertEquals(1, result.effective)
            assertEquals(1, result.capabilities); assertSdkOnly(requested)
        }
    }
    @Test fun sdkUnverifiedWireIntentStillSubmitsExactlyOnce() {
        for (mode in sdkModes) {
            RoutingFixture.reset(mode)
            val result = UltraModulePolicyRepository.save(context, 3, allowUnverified = true)
            assertEquals(3, result.requested); assertEquals(1, result.effective)
            assertEquals(1, result.capabilities); assertSdkOnly(7)
        }
    }
    @Test fun sdkPrepareSessionOnlyReadsOnceInEveryObservedState() {
        for (mode in sdkModes) for (state in states) {
            RoutingFixture.reset(mode, state = state)
            val result = UltraModulePolicyRepository.prepareSession(context)
            assertEquals(UltraModulePolicyBackend.SDK, result.backend); assertSdkOnly(-1)
        }
    }
    @Test fun sdkPrepareHookDoesNotStartAnotherBackend() {
        for (mode in sdkModes) for (state in states) {
            RoutingFixture.reset(mode, state = state)
            UltraModulePolicyRepository.prepareHook(context); assertNoSubmission()
        }
    }
    private fun hookRoute(mode: WorkMode?, explicitHook: Boolean) {
        RoutingFixture.reset(mode, hook = explicitHook)
        assertEquals(UltraModulePolicyBackend.HOOK, UltraModulePolicyRepository.read(context).backend)
        assertEquals(listOf("config"), RoutingFixture.hookCalls)
        assertTrue(RoutingFixture.sdkCalls.isEmpty()); assertEquals(0, RoutingFixture.clientCalls)
        RoutingFixture.clearCalls()
        assertEquals(UltraModulePolicyBackend.HOOK, UltraModulePolicyRepository.save(context, 1).backend)
        assertEquals(listOf("config-hook 1"), RoutingFixture.hookCalls)
        assertTrue(RoutingFixture.sdkCalls.isEmpty()); assertEquals(0, RoutingFixture.clientCalls)
        RoutingFixture.clearCalls()
        assertEquals(UltraModulePolicyBackend.HOOK, UltraModulePolicyRepository.prepareSession(context).backend)
        assertEquals(listOf("config", "prepare-hook"), RoutingFixture.hookCalls)
        assertTrue(RoutingFixture.sdkCalls.isEmpty()); assertEquals(0, RoutingFixture.clientCalls)
        RoutingFixture.clearCalls()
        UltraModulePolicyRepository.prepareHook(context)
        assertEquals(listOf("config", "prepare-hook"), RoutingFixture.hookCalls)
        assertTrue(RoutingFixture.sdkCalls.isEmpty()); assertEquals(0, RoutingFixture.clientCalls)
    }
    @Test fun explicitHookKeepsItsExistingTransport() {
        for (mode in sdkModes) hookRoute(mode, true)
    }
    @Test fun ksuKeepsItsExistingTransport() { hookRoute(WorkMode.KSU, false) }
    private fun assertSdkFailure(mode: WorkMode?, failure: () -> NativeReceipt, message: String) {
        RoutingFixture.reset(mode)
        val cached = UltraModulePolicyRepository.read(context)
        RoutingFixture.clearCalls(); RoutingFixture.sdkReply = { failure() }
        val error = assertThrows(Exception::class.java) { UltraModulePolicyRepository.save(context, 1) }
        assertTrue(error.message.orEmpty().contains(message))
        assertSame(cached, UltraModulePolicyRepository.peek()); assertSdkOnly(1)
    }
    @Test fun native19999DoesNotFallbackOrBecomeSuccess() {
        for (mode in sdkModes) assertSdkFailure(mode, {
            NativeReceipt.bridgeFailure("module_policy_settings", "ERR_MODULE_TEST_CHANNEL", "native EAGAIN -19999", -19999)
        }, "native EAGAIN -19999")
    }
    private fun assertPreservedFailure(failure: NativeReceipt) {
        RoutingFixture.reset(WorkMode.LITE)
        val cached = UltraModulePolicyRepository.read(context)
        RoutingFixture.clearCalls(); RoutingFixture.sdkReply = { failure }
        val error = assertThrows(IllegalStateException::class.java) { UltraModulePolicyRepository.save(context, 1) }
        assertTrue("Original SDK name was discarded: ${error.message}", error.message.orEmpty().contains(failure.sdkError))
        assertTrue("Original numeric SDK code was discarded: ${error.message}", error.message.orEmpty().contains(failure.sdkErrorCode.toString()))
        val receipt = error.javaClass.methods.firstOrNull { it.name == "getReceipt" && it.parameterCount == 0 }
        assertNotNull("Failed policy call must retain its structured native receipt", receipt)
        assertSame(failure, receipt!!.invoke(error))
        assertSame(cached, UltraModulePolicyRepository.peek()); assertSdkOnly(1)
    }
    @Test fun failureWithReasonKeepsNativeNameCodeAndReceipt() {
        assertPreservedFailure(NativeReceipt.bridgeFailure("set_module_policy_settings",
            "ERR_MODULE_TEST_CHANNEL", "MODULE_POLICY_ROOT:worker:task_state:e=95", -19999))
    }
    @Test fun failureWithoutReasonKeepsNativeCodeAndReceipt() {
        assertPreservedFailure(NativeReceipt.bridgeFailure("set_module_policy_settings",
            "ERR_MODULE_ROOT_KEY", null, -19997))
    }
    @Test fun postSubmitFailureKeepsRealReadbackAndCompletionWithoutReplay() {
        val data = RoutingFixture.policy(1, null, 0)
            .put("requestReturned", true).put("readbackObserved", true).put("closeErrorCode", -19999)
        val failure = checkNotNull(NativeReceipt.parse(JSONObject()
            .put("backend", "maplesu_ultra").put("operation", "set_module_policy_settings")
            .put("ok", false).put("sdkError", "ERR_MODULE_TEST_CHANNEL").put("sdkErrorCode", -19999)
            .put("reason", "MODULE_POLICY_CLOSE:-19999").put("operationCompleted", true)
            .put("data", data).toString()))
        assertPreservedFailure(failure)
        assertTrue(failure.operationCompleted)
        assertTrue(failure.data!!.getBoolean("readbackObserved"))
        assertEquals(1, failure.data!!.getInt("requested"))
    }
    @Test fun successfulReceiptWithoutDataDoesNotFallbackOrReplaceCachedState() {
        for (mode in sdkModes) assertSdkFailure(mode, { RoutingFixture.receipt(null) }, "MODULE_POLICY_MISSING_DATA")
    }
    @Test fun missingEffectiveFieldDoesNotFallbackOrBecomeEffective() {
        for (mode in sdkModes) assertSdkFailure(mode, {
            RoutingFixture.receipt(RoutingFixture.policy().apply { remove("effective") })
        }, "MODULE_POLICY_MISSING_EFFECTIVE")
    }
    @Test fun malformedCapabilitiesDoNotFallbackOrBecomeSuccess() {
        for (mode in sdkModes) assertSdkFailure(mode, {
            RoutingFixture.receipt(RoutingFixture.policy().put("capabilities", "1"))
        }, "MODULE_POLICY_INVALID_capabilities")
    }
    @Test fun sdkTransportExceptionIsRetainedWithoutFallback() {
        for (mode in sdkModes) {
            RoutingFixture.reset(mode)
            val cached = UltraModulePolicyRepository.read(context)
            RoutingFixture.clearCalls()
            val original = IllegalStateException("SDK transport exception")
            RoutingFixture.sdkReply = { throw original }
            assertSame(original, assertThrows(IllegalStateException::class.java) { UltraModulePolicyRepository.read(context) })
            assertSame(cached, UltraModulePolicyRepository.peek()); assertSdkOnly(-1)
        }
    }
    @Test fun invalidRequestedValuesHaveNoSubmissionOnAnyRoute() {
        for ((mode, hook) in listOf(null to false, WorkMode.LITE to false, WorkMode.LITE to true, WorkMode.KSU to false)) {
            for (requested in listOf(-1, 2, 4, 7)) {
                RoutingFixture.reset(mode, hook = hook)
                assertThrows(IllegalArgumentException::class.java) { UltraModulePolicyRepository.save(context, requested) }
                assertNoSubmission()
            }
            for (requested in listOf(0, 1)) {
                RoutingFixture.reset(mode, hook = hook)
                assertThrows(IllegalArgumentException::class.java) {
                    UltraModulePolicyRepository.save(context, requested, allowUnverified = true)
                }
                assertNoSubmission()
            }
        }
    }
    @Test fun hookFailureDoesNotInvokeSdkAsFallback() {
        RoutingFixture.reset(WorkMode.LITE, hook = true); RoutingFixture.hookSuccess = false
        assertThrows(IllegalStateException::class.java) { UltraModulePolicyRepository.read(context) }
        assertEquals(listOf("config"), RoutingFixture.hookCalls)
        assertTrue(RoutingFixture.sdkCalls.isEmpty()); assertEquals(0, RoutingFixture.clientCalls)
    }
}
''',
}


def sha(data):
    return hashlib.sha256(data).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--repository-source', type=Path, default=REPOSITORY,
                        help='Exact pre-edit snapshot for a separate red run; default is current production')
    args = parser.parse_args()
    out = args.output.resolve()
    out.mkdir(parents=True, exist_ok=False)
    inputs = out / 'inputs'
    inputs.mkdir()
    files = [args.repository_source.resolve(), MAIN / 'modules/UltraModulePolicyState.kt',
             MAIN / 'workmode/WorkMode.kt', MAIN / 'runtime/ultra/UltraReceipt.kt',
             MAIN / 'runtime/ultra/UltraAuthorizationResult.kt']
    probe = MAIN / 'runtime/ultra/UltraEnvironmentProbe.kt'
    channel = MAIN / 'runtime/ultra/UltraSuChannel.kt'
    originals = list(dict.fromkeys(files + [REPOSITORY, probe, channel, Path(__file__).resolve()]))
    snapshots = {path: path.read_bytes() for path in originals}
    before = {str(path): sha(data) for path, data in snapshots.items()}
    sources = []
    for index, path in enumerate(files):
        target = inputs / ('UltraModulePolicyRepository.kt' if index == 0 else path.name)
        target.write_bytes(snapshots[path])
        sources.append(target)
    probe_text = snapshots[probe].decode('utf-8-sig')
    uses_backend = probe_text[probe_text.index('fun usesUltraBackend('):probe_text.index('fun invalidateAvailability(')].strip()
    channel_text = snapshots[channel].decode('utf-8-sig')
    first = channel_text.index('data class SuExecResult(')
    last = channel_text.index('\n}', first) + 2
    fixtures = dict(FIXTURES)
    fixtures['SdkTransport.kt'] = fixtures['SdkTransport.kt'].replace('@USES_ULTRA_BACKEND@', uses_backend)
    fixtures['SuExecResult.kt'] = 'package dev.maplesu.manager.runtime.ultra\n' + channel_text[first:last] + '\n'
    for name, text in fixtures.items():
        target = inputs / name
        target.write_text(text, encoding='utf-8')
        sources.append(target)
    deps = [cached_jar(*item) for item in [
        ('org.jetbrains.kotlin', 'kotlin-stdlib', '2.4.20'), ('org.jetbrains', 'annotations', '13.0'),
        ('org.jetbrains.kotlinx', 'kotlinx-coroutines-core-jvm', '1.11.0'), ('org.json', 'json', '20240303'),
        ('junit', 'junit', '4.13.2'), ('org.hamcrest', 'hamcrest-core', '1.3')]]
    compiler = cached_jar('org.jetbrains.kotlin', 'kotlin-compiler-embeddable', '2.4.20')
    java = str(jdk_tool())
    classes = out / 'classes'
    classes.mkdir()
    cp = os.pathsep.join(map(str, deps))
    compile_command = [str(java), '-Xmx256m', '-cp', os.pathsep.join(map(str, [compiler] + deps)),
                       'org.jetbrains.kotlin.cli.jvm.K2JVMCompiler', '-no-stdlib', '-no-reflect', '-nowarn',
                       '-jvm-target', '21', '-classpath', cp, '-d', str(classes), *map(str, sources)]
    compiled = subprocess.run(compile_command, capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=55)
    (out / 'compile.stdout.log').write_text(compiled.stdout, encoding='utf-8')
    (out / 'compile.stderr.log').write_text(compiled.stderr, encoding='utf-8')
    execute_command = [str(java), '-Xmx128m', '-Dfile.encoding=UTF-8', '-cp', os.pathsep.join([str(classes), cp]),
                       'org.junit.runner.JUnitCore', TEST_CLASS]
    execution = None
    if compiled.returncode == 0:
        execution = subprocess.run(execute_command, capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=55)
        (out / 'test.stdout.log').write_text(execution.stdout, encoding='utf-8')
        (out / 'test.stderr.log').write_text(execution.stderr, encoding='utf-8')
    output = '' if execution is None else execution.stdout + execution.stderr
    success = re.search(r'OK \((\d+) tests?\)', output)
    failure = re.search(r'Tests run:\s*(\d+),\s*Failures:\s*(\d+)', output)
    counts = ({'tests': int(success[1]), 'failed': 0} if success else
              {'tests': int(failure[1]), 'failed': int(failure[2])} if failure else None)
    after = {str(path): sha(path.read_bytes()) for path in originals}
    result = dict(recordedAt=datetime.now(timezone.utc).isoformat(),
                  repositorySource=str(args.repository_source.resolve()), repositorySourceSha256=sha(snapshots[files[0]]),
                  fullProductionFiles=[str(path) for path in files], sourceSha256=before, sourceUnchanged=before == after,
                  compiledInputSha256={path.name: sha(path.read_bytes()) for path in sources},
                  dependencySha256={str(path): sha(Path(path).read_bytes()) for path in [compiler, *deps, java]},
                  compileCommand=compile_command, testCommand=execute_command,
                  compileExitCode=compiled.returncode, testExitCode=None if execution is None else execution.returncode,
                  counts=counts, deviceAccess=False, gradleBuild=False, deviceAcceptanceQualified=False,
                  productionExtracts=['UltraEnvironmentProbe.usesUltraBackend', 'SuExecResult'],
                  fixtures=list(fixtures),
                  scope='Full production repository/state/work-mode/receipt parsing; Android preferences, mode observation, SDK/hook transports and fixture-only JUnit class are host inputs.')
    result['passed'] = compiled.returncode == 0 and execution is not None and execution.returncode == 0 and before == after
    (out / 'RESULT.json').write_text(json.dumps(result, indent=2) + '\n', encoding='utf-8')
    print(compiled.stdout + compiled.stderr + output)
    print(json.dumps({key: result[key] for key in ('compileExitCode', 'testExitCode', 'counts', 'sourceUnchanged', 'passed')}))
    raise SystemExit(0 if result['passed'] else compiled.returncode or (execution.returncode if execution else 1) or 2)


if __name__ == '__main__':
    main()
