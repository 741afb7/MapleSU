"""Compile real SU backend/sync and replay direct SDK intent with host boundaries.

Complete UltraSuperuserBackend, SuperuserSync, Direct backend, planner, merge and
shared schema are compiled unchanged. The KSU core is a production slice;
Android ports and in-memory control persistence are explicit host fixtures.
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
SU = MAIN / 'workmode/superuser'
TESTS = ROOT / 'manager/src/test/java/dev/maplesu/manager/workmode/superuser'
TEST_CLASSES = [f'dev.maplesu.manager.workmode.superuser.{name}' for name in (
    'UltraUidSuperuserBackendTest', 'SuperuserBackendsTest', 'ModeSuperuserBackendsTest',
    'SuperuserSdkDirectTest')]

FIXTURES = {
    'StoredInputs.kt': 'package dev.maplesu.manager.compat\nobject StoredInputs { fun backend(value: String) = value }\n',
    'ControlFixture.kt': '''package dev.maplesu.manager.workmode.control
import dev.maplesu.manager.workmode.control.schema.SharedSuperuserFile
interface ControlPlane {
    fun readSharedSuperuser(): ControlRead<SharedSuperuserFile>
    fun writeSharedSuperuser(transform: (SharedSuperuserFile) -> SharedSuperuserFile): ControlWrite<SharedSuperuserFile>
    fun appendEvidence(line: EvidenceLine)
}
''',
    'MemoryControl.kt': '''package dev.maplesu.manager.workmode.superuser
import dev.maplesu.manager.workmode.control.*
import dev.maplesu.manager.workmode.control.schema.SharedSuperuserFile
// Persistence, not the SU state machine, is replaced at this host boundary.
internal class TestControl private constructor(val clock: TestClock) : AutoCloseable {
    var value: SharedSuperuserFile? = null
    var writes = 0
    val plane = object : ControlPlane {
        override fun readSharedSuperuser(): ControlRead<SharedSuperuserFile> =
            value?.let { ControlRead.Ok(it, ShaCheck.OK) } ?: ControlRead.Missing("fixture/shared")
        override fun writeSharedSuperuser(transform: (SharedSuperuserFile) -> SharedSuperuserFile): ControlWrite<SharedSuperuserFile> {
            val next = transform(value ?: Fixtures.shared(revision = 0))
            value = next; writes++
            return ControlWrite.Ok(next, next.revision, "fixture")
        }
        override fun appendEvidence(line: EvidenceLine) = Unit
    }
    fun write(file: SharedSuperuserFile): SharedSuperuserFile = file.also { value = it }
    fun read(): SharedSuperuserFile = checkNotNull(value)
    override fun close() = Unit
    companion object { fun create(now: Long = 1000) = TestControl(TestClock(now)) }
}
''',
    'SuperuserSdkDirectTest.kt': '''package dev.maplesu.manager.workmode.superuser
import dev.maplesu.manager.runtime.ultra.SuUidProfile
import dev.maplesu.manager.workmode.WorkMode
import dev.maplesu.manager.workmode.control.schema.*
import java.io.IOException
import java.util.concurrent.CancellationException
import kotlinx.coroutines.runBlocking
import org.junit.Assert.*
import org.junit.Test

class SuperuserSdkDirectTest {
    private class Port(override val supportsUidProfiles: Boolean = true) : UltraSuperuserPort {
        var active = false; var activeError: Exception? = null; var activeCalls = 0
        var reads = 0; var readError: Exception? = null; var readNull = false
        var rejectPreread = false; var writeOk = true
        val profiles = linkedMapOf<Int, SuUidProfile>()
        val writes = mutableListOf<SuUidProfile>()
        val grants = mutableListOf<String>(); val revokes = mutableListOf<String>()
        val packages = linkedSetOf<String>()
        override fun isActive(): Boolean { activeCalls++; activeError?.let { throw it }; return active }
        override fun uidProfiles(): Map<Int, SuUidProfile>? {
            reads++
            if (rejectPreread && writes.isEmpty()) throw IOException("unused UID pre-read")
            readError?.let { throw it }
            return if (readNull) null else profiles.toMap()
        }
        override fun setUidAllowed(uid: Int, packageName: String, allowed: Boolean): Boolean {
            val p = SuUidProfile(uid, allowed, packageName); writes += p
            if (writeOk) profiles[uid] = p
            return writeOk
        }
        override fun grantedPackages() = packages.toSet()
        override fun isGranted(packageName: String) = packageName in packages
        override fun uidForPackage(packageName: String): Int = Fixtures.UID
        override fun identity(packageName: String, uid: Int) = Fixtures.identity(uid, packageName)
        override fun packagesForUid(uid: Int) = listOf(Fixtures.APP)
        override fun grant(packageName: String): Boolean { grants += packageName; packages += packageName; return true }
        override fun revoke(packageName: String): Boolean { revokes += packageName; packages -= packageName; return true }
    }
    private class Backend(override val id: BackendId = BackendId.A_ULTRA) : SuperuserBackend {
        var active = false; var activeError: Exception? = null; var availableCalls = 0
        var enumerateCalls = 0; var applyCalls = 0; var verifyCalls = 0
        var enumerateError: Exception? = null; var applyError: Exception? = null; var verifyError: Exception? = null
        var state = emptyList<GrantView>()
        override fun available(): Boolean { availableCalls++; activeError?.let { throw it }; return active }
        override fun enumerate(): List<GrantView> { enumerateCalls++; enumerateError?.let { throw it }; return state }
        override fun apply(desired: List<GrantView>, tombs: List<Tomb>, rev: Long): ApplyReport {
            applyCalls++; applyError?.let { throw it }; state = desired.filter { it.allow }
            return ApplyReport.success(id, rev)
        }
        override fun verify(): List<GrantView> { verifyCalls++; verifyError?.let { throw it }; return state }
        override fun packageNamesForUid(uid: Int) = listOf(Fixtures.APP)
    }
    private fun view(allow: Boolean = true) = Fixtures.view(allow = allow)
    private fun seeded(control: TestControl, allow: Boolean = true) = control.write(Fixtures.shared(
        entries = listOf(Fixtures.intent(decision = if (allow) GrantIntent.ALLOW else GrantIntent.DENY))))
    private fun sync(control: TestControl, vararg backend: SuperuserBackend) =
        DefaultSuperuserSync(control.plane, backend.toList(), control.clock)
    private fun inactivePorts(uid: Boolean): List<Port> = listOf(Port(uid), Port(uid).apply {
        activeError = IOException("stale activation observation")
    })
    @Test fun packageEnumerateIgnoresInactiveAndThrowingObservation() {
        for (port in inactivePorts(false)) {
            port.packages += Fixtures.APP
            assertEquals(listOf(Fixtures.APP), UltraSuperuserBackend(port).enumerate().map { it.packageName })
            assertEquals(0, port.activeCalls)
        }
    }
    @Test fun packageGrantAndRevokeIgnoreInactiveAndThrowingObservation() {
        for (port in inactivePorts(false)) {
            val backend = UltraSuperuserBackend(port)
            assertTrue(backend.apply(listOf(view()), emptyList(), 1).succeeded)
            assertEquals(listOf(Fixtures.APP), port.grants)
            assertTrue(backend.apply(listOf(view(false)), emptyList(), 2).succeeded)
            assertEquals(listOf(Fixtures.APP), port.revokes)
            assertEquals(0, port.activeCalls)
        }
    }
    @Test fun uidEnumerateIgnoresInactiveAndThrowingObservation() {
        for (port in inactivePorts(true)) {
            port.profiles[Fixtures.UID] = SuUidProfile(Fixtures.UID, true, Fixtures.APP)
            assertEquals(listOf(Fixtures.UID), UltraSuperuserBackend(port).enumerate().map { it.uid })
            assertEquals(1, port.reads); assertEquals(0, port.activeCalls)
        }
    }
    @Test fun uidGrantAndRevokeEachSubmitOnceThenReadOnceWithoutActivationGate() {
        for (allow in listOf(true, false)) for (port in inactivePorts(true)) {
            val report = UltraSuperuserBackend(port).apply(listOf(view(allow)), emptyList(), 1)
            assertTrue(report.succeeded)
            assertEquals(listOf(SuUidProfile(Fixtures.UID, allow, Fixtures.APP)), port.writes)
            assertEquals(1, port.reads); assertEquals(0, port.activeCalls)
        }
    }
    @Test fun failingUnusedUidPrereadDoesNotBlockSetter() {
        for (allow in listOf(true, false)) {
            val port = Port().apply { active = true; rejectPreread = true }
            assertTrue(UltraSuperuserBackend(port).apply(listOf(view(allow)), emptyList(), 1).succeeded)
            assertEquals(1, port.writes.size); assertEquals(1, port.reads)
        }
    }
    @Test fun missingUidReadbackFailsAfterExactlyOneSetter() {
        for (allow in listOf(true, false)) {
            val port = Port().apply { active = true; readNull = true }
            val report = UltraSuperuserBackend(port).apply(listOf(view(allow)), emptyList(), 1)
            assertEquals("A_ULTRA_UID_READBACK_FAILED", report.failed.single().code)
            assertEquals(!allow, report.failed.single().dangerous)
            assertEquals(1, port.writes.size); assertEquals(1, port.reads)
        }
    }
    @Test fun uidReadbackNativeExceptionIsRetainedAfterOneSetter() {
        val original = IOException("native readback -19999")
        val port = Port().apply { active = true; readError = original }
        assertSame(original, assertThrows(IOException::class.java) {
            UltraSuperuserBackend(port).apply(listOf(view()), emptyList(), 1)
        })
        assertEquals(1, port.writes.size); assertEquals(1, port.reads)
    }
    @Test fun setterFailureRemainsFailureDespiteMatchingReadback() {
        val port = Port().apply { writeOk = false; profiles[Fixtures.UID] = SuUidProfile(Fixtures.UID, false, Fixtures.APP) }
        val report = UltraSuperuserBackend(port).apply(listOf(view(false)), emptyList(), 1)
        assertEquals("A_ULTRA_REVOKE_FAILED", report.failed.single().code)
        assertTrue(report.failed.single().dangerous); assertEquals(1, port.writes.size)
    }
    @Test fun sdkExportEnumeratesWithoutCallingAvailability() = runBlocking {
        for (throwing in listOf(false, true)) TestControl.create().use { control ->
            val sdk = Backend().apply { state = listOf(view()); if (throwing) activeError = IOException("unused available") }
            assertTrue(sync(control, sdk).exportBeforeSwitch(WorkMode.LITE, 0) is ExportResult.Ok)
            assertEquals(1, sdk.enumerateCalls); assertEquals(0, sdk.availableCalls)
            assertEquals(1, control.read().entries.size)
        }
    }
    @Test fun sdkExportNativeFailureKeepsMessageAndSharedStateWithoutFallback() = runBlocking {
        TestControl.create().use { control ->
            val previous = seeded(control)
            val sdk = Backend().apply { enumerateError = IOException("native enumerate -19999") }
            val direct = Backend(BackendId.A_DIRECT).apply { active = true }
            val result = sync(control, sdk, direct).exportBeforeSwitch(WorkMode.LITE, 0) as ExportResult.Blocked
            assertEquals("SUPERUSER_ENUMERATE_FAILED", result.code)
            assertTrue(result.detail.contains("native enumerate -19999"))
            assertEquals(previous, control.read()); assertEquals(0, control.writes)
            assertEquals(0, sdk.availableCalls)
        }
    }
    @Test fun sdkReconcileSelectsSdkWithoutAvailabilityAndVerifiesGrantAndRevoke() = runBlocking {
        for (allow in listOf(true, false)) for (throwing in listOf(false, true)) TestControl.create().use { control ->
            seeded(control, allow)
            val sdk = Backend().apply { if (throwing) activeError = IOException("unused available") }
            val direct = Backend(BackendId.A_DIRECT).apply { activeError = IOException("fallback called") }
            val result = sync(control, sdk, direct).reconcileAfterBoot(WorkMode.LITE)
            assertEquals(SyncState.VERIFIED, result.state); assertEquals(1, result.applied); assertEquals(0, result.failed)
            assertEquals(1, sdk.applyCalls); assertEquals(1, sdk.verifyCalls); assertEquals(0, sdk.availableCalls)
            assertEquals(0, direct.availableCalls); assertEquals(0, direct.applyCalls); assertEquals(0, direct.verifyCalls)
            assertTrue(control.read().entries.single().applied.single().ok)
        }
    }
    @Test fun sdkApplyNativeFailureRemainsPendingWithOriginalMessageAndZeroFallback() = runBlocking {
        TestControl.create().use { control ->
            seeded(control, false)
            val sdk = Backend().apply { applyError = IOException("native setter -19933") }
            val direct = Backend(BackendId.A_DIRECT).apply { active = true }
            val result = sync(control, sdk, direct).reconcileAfterBoot(WorkMode.LITE)
            assertEquals(0, result.applied); assertEquals(1, result.failed)
            val failure = result.dangerousRevokeFailures.single()
            assertEquals("SUPERUSER_APPLY_FAILED", failure.code); assertEquals("native setter -19933", failure.detail)
            assertEquals("SUPERUSER_APPLY_FAILED", control.read().entries.single().pending?.lastError)
            assertTrue(control.read().entries.single().applied.isEmpty())
            assertEquals(1, sdk.applyCalls); assertEquals(0, direct.applyCalls); assertEquals(0, sdk.availableCalls)
        }
    }
    @Test fun revokeVerificationExceptionIsDangerousFailureRatherThanEmptySuccess() = runBlocking {
        TestControl.create().use { control ->
            seeded(control, false)
            val sdk = Backend().apply { active = true; verifyError = IOException("native verify -19999") }
            val result = sync(control, sdk).reconcileAfterBoot(WorkMode.LITE)
            assertEquals(0, result.applied); assertEquals(1, result.failed); assertEquals(SyncState.PARTIAL_PENDING, result.state)
            val failure = result.dangerousRevokeFailures.single()
            assertEquals("SUPERUSER_VERIFY_FAILED", failure.code); assertEquals("native verify -19999", failure.detail)
            assertTrue(control.read().entries.single().applied.isEmpty())
            assertEquals("SUPERUSER_VERIFY_FAILED", control.read().entries.single().pending?.lastError)
        }
    }
    @Test fun grantVerificationExceptionAlsoRemainsPending() = runBlocking {
        TestControl.create().use { control ->
            seeded(control)
            val sdk = Backend().apply { active = true; verifyError = IOException("verify unavailable") }
            val result = sync(control, sdk).reconcileAfterBoot(WorkMode.LITE)
            assertEquals(0, result.applied); assertEquals(1, result.failed)
            assertEquals("SUPERUSER_VERIFY_FAILED", control.read().entries.single().pending?.lastError)
            assertTrue(control.read().entries.single().applied.isEmpty())
        }
    }
    private fun interruption(stage: String, error: Exception) {
        TestControl.create().use { control ->
            seeded(control, false)
            val sdk = Backend().apply {
                active = true
                when (stage) { "export" -> enumerateError = error; "apply" -> applyError = error; else -> verifyError = error }
            }
            val sync = sync(control, sdk)
            val caught = assertThrows(error.javaClass) {
                runBlocking { if (stage == "export") sync.exportBeforeSwitch(WorkMode.LITE, 0) else sync.reconcileAfterBoot(WorkMode.LITE) }
            }
            assertSame(error, caught); assertEquals(0, control.writes)
        }
    }
    @Test fun exportApplyAndVerifyCancellationPropagateWithoutAcknowledgement() {
        for (stage in listOf("export", "apply", "verify")) interruption(stage, CancellationException("cancel $stage"))
    }
    @Test fun exportApplyAndVerifyInterruptionPropagateAndRestoreThreadFlag() {
        for (stage in listOf("export", "apply", "verify")) {
            Thread.interrupted()
            try { interruption(stage, InterruptedException("interrupt $stage")); assertTrue(Thread.currentThread().isInterrupted) }
            finally { Thread.interrupted() }
        }
    }
    @Test fun directAndKsuExportsStillRequireAvailability() = runBlocking {
        for (id in listOf(BackendId.A_DIRECT, BackendId.B_KSU)) TestControl.create().use { control ->
            val backend = Backend(id)
            val result = sync(control, backend).exportBeforeSwitch(id.mode, 0) as ExportResult.Blocked
            assertEquals("SUPERUSER_BACKEND_UNAVAILABLE", result.code)
            assertEquals(1, backend.availableCalls); assertEquals(0, backend.enumerateCalls); assertEquals(0, control.writes)
        }
    }
    @Test fun directAndKsuReconcileStillRequireAvailabilityAndKeepRevokePending() = runBlocking {
        for (id in listOf(BackendId.A_DIRECT, BackendId.B_KSU)) TestControl.create().use { control ->
            seeded(control, false)
            val backend = Backend(id)
            val result = sync(control, backend).reconcileAfterBoot(id.mode)
            assertEquals(1, result.failed); assertEquals(0, result.applied)
            assertEquals("SUPERUSER_BACKEND_UNAVAILABLE", result.dangerousRevokeFailures.single().code)
            assertEquals(0, backend.applyCalls); assertEquals(0, backend.verifyCalls)
            assertTrue(control.read().entries.single().applied.isEmpty())
        }
    }
}
''',
}


def sha(data):
    return hashlib.sha256(data).hexdigest()


def block(source, marker):
    start = source.index(marker)
    depth = 0
    for token in re.compile(r'//[^\n]*|/\*[\s\S]*?\*/|"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'|[{}]').finditer(source, start):
        if token[0] == '{':
            depth += 1
        elif token[0] == '}':
            depth -= 1
            if depth == 0:
                return source[start:token.end()]
    raise AssertionError(marker)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--before', type=Path, help='Exact before directory containing backend/sync/KSU source snapshots')
    args = parser.parse_args()
    out = args.output.resolve()
    out.mkdir(parents=True, exist_ok=False)
    inputs = out / 'inputs'
    inputs.mkdir()
    override = args.before.resolve() if args.before else SU
    files = [override / 'UltraSuperuserBackend.kt', override / 'SuperuserSync.kt',
             SU / 'SuperuserBackend.kt', SU / 'DirectSuperuserBackend.kt', SU / 'ApplyPlanner.kt',
             SU / 'IdentityRules.kt', SU / 'GrantMerge.kt', SU / 'ModeSuperuserBackends.kt',
             MAIN / 'workmode/Hashes.kt', MAIN / 'workmode/WorkMode.kt',
             MAIN / 'workmode/control/schema/SharedSuperuserFile.kt',
             *[TESTS / name for name in ('UltraUidSuperuserBackendTest.kt', 'SuperuserBackendsTest.kt', 'ModeSuperuserBackendsTest.kt')]]
    ksu = SU / 'KsuSuperuserBackend.kt'
    control = MAIN / 'workmode/control/ControlPlane.kt'
    atomic = MAIN / 'workmode/control/AtomicControlFile.kt'
    evidence = MAIN / 'workmode/control/EvidenceLog.kt'
    probes = MAIN / 'workmode/detect/Probes.kt'
    state = MAIN / 'runtime/ultra/UltraAuthorizationState.kt'
    test_fixtures = TESTS / 'SuperuserTestFixtures.kt'
    originals = list(dict.fromkeys(files + [ksu, control, atomic, evidence, probes, state, test_fixtures,
        SU / 'UltraSuperuserBackend.kt', SU / 'SuperuserSync.kt', SU / 'KsuSuperuserBackend.kt', Path(__file__).resolve()]))
    snapshots = {path: path.read_bytes() for path in originals}
    before = {str(path): sha(data) for path, data in snapshots.items()}
    sources = []
    def add(name, text):
        target = inputs / name
        target.write_text(text, encoding='utf-8')
        sources.append(target)
    for path in files:
        target = inputs / path.name
        target.write_bytes(snapshots[path])
        sources.append(target)
    text = lambda path: snapshots[path].decode('utf-8-sig')
    ksu_text = text(ksu)
    ksu_core = ksu_text[ksu_text.index('interface KsuSuperuserPort {'):ksu_text.index('/** 身份来源：')]
    add('KsuCore.kt', 'package dev.maplesu.manager.workmode.superuser\nimport dev.maplesu.manager.workmode.control.schema.Tomb\n' + ksu_core + '\n' +
        block(ksu_text, 'interface KsuIdentitySource {') + '\n' + block(ksu_text, 'class UnavailableKsuSuperuserPort('))
    add('ControlModels.kt', 'package dev.maplesu.manager.workmode.control\n' +
        block(text(control), 'sealed interface ControlRead<') + '\n' + block(text(control), 'sealed interface ControlWrite<') + '\n' +
        block(text(atomic), 'enum class ShaCheck') + '\n' + block(text(evidence), 'data class EvidenceLine(') + '\n' +
        re.search(r'data class CountFact\([^\n]+', text(evidence))[0] + '\n')
    add('Clock.kt', 'package dev.maplesu.manager.workmode.detect\n' +
        block(text(probes), 'fun interface Clock ') + '\n' + block(text(probes), 'object WallClock '))
    add('SuUidProfile.kt', 'package dev.maplesu.manager.runtime.ultra\n' +
        re.search(r'data class SuUidProfile\([^\n]+', text(state))[0] + '\n')
    fixture_text = text(test_fixtures)
    add('ExistingTestFixtures.kt', '''package dev.maplesu.manager.workmode.superuser
import dev.maplesu.manager.workmode.control.schema.*
import dev.maplesu.manager.workmode.detect.Clock
''' + block(fixture_text, 'internal class TestClock(') + '\n' + block(fixture_text, 'internal object Fixtures {') + '\n' +
        block(fixture_text, 'internal class FakeBackend('))
    for name, fixture in FIXTURES.items():
        add(name, fixture)
    deps = [cached_jar(*item) for item in [
        ('org.jetbrains.kotlin', 'kotlin-stdlib', '2.4.20'), ('org.jetbrains', 'annotations', '13.0'),
        ('org.jetbrains.kotlinx', 'kotlinx-coroutines-core-jvm', '1.11.0'),
        ('org.jetbrains.kotlinx', 'kotlinx-serialization-core-jvm', '1.11.0'),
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
                       'org.junit.runner.JUnitCore', *TEST_CLASSES]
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
    result = dict(recordedAt=datetime.now(timezone.utc).isoformat(), beforeDirectory=None if not args.before else str(override),
                  fullProductionFiles=[str(path) for path in files if path.parent != TESTS],
                  sourceSha256=before, sourceUnchanged=before == after,
                  compiledInputSha256={path.name: sha(path.read_bytes()) for path in sources},
                  dependencySha256={str(path): sha(Path(path).read_bytes()) for path in [compiler, *deps, java]},
                  compileCommand=compile_command, testCommand=execute_command,
                  compileExitCode=compiled.returncode, testExitCode=None if execution is None else execution.returncode,
                  counts=counts, deviceAccess=False, gradleBuild=False, deviceAcceptanceQualified=False,
                  productionExtracts=['KSU core/Unavailable port/IdentitySource',
                      'ControlRead/ControlWrite/ShaCheck/EvidenceLine/CountFact', 'Clock/WallClock', 'SuUidProfile',
                      'existing TestClock/Fixtures/FakeBackend'], fixtures=list(FIXTURES),
                  scope='Complete production Ultra backend, Sync, planner, merge, identity rules and schema; real KSU core slice. Control persistence is a host fixture.')
    result['passed'] = compiled.returncode == 0 and execution is not None and execution.returncode == 0 and before == after
    (out / 'RESULT.json').write_text(json.dumps(result, indent=2) + '\n', encoding='utf-8')
    print(compiled.stdout + compiled.stderr + output)
    print(json.dumps({key: result[key] for key in ('compileExitCode', 'testExitCode', 'counts', 'sourceUnchanged', 'passed')}))
    raise SystemExit(0 if result['passed'] else compiled.returncode or (execution.returncode if execution else 1) or 2)


if __name__ == '__main__':
    main()
