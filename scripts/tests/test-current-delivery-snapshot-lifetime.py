"""Exercise production delivery factory and UI projection slices on the host JVM."""
import argparse
import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools/specgen"))
from specgen.product import cached_jar


def between(text, start, end):
    begin = text.index(start)
    return text[begin:text.index(end, begin)]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=False)
    source = out / "sources"
    source.mkdir()
    base = ROOT / "manager/src/main/java"
    names = {
        "authority": "dev/maplesu/manager/runtime/authorization/ManagerAuthorizations.kt",
        "vm": "com/maplesu/core/ui/viewmodel/SuperUserViewModel.kt",
        "ui": "com/maplesu/core/ui/screen/superuser/SuperUserUiState.kt",
        "deadline": "dev/maplesu/manager/runtime/BoundedPageRead.kt",
        "state": "dev/maplesu/manager/runtime/SuDelivery.kt",
        "search": "com/maplesu/core/ui/viewmodel/SearchViewModelHelper.kt",
    }
    inputs = [base / name for name in names.values()] + [Path(__file__)]
    initial = {str(path.relative_to(ROOT)).replace("\\", "/"): hashlib.sha256(path.read_bytes()).hexdigest() for path in inputs}
    texts = {key: (base / name).read_text(encoding="utf-8") for key, name in names.items()}

    def write(name, text):
        (source / name).write_text(text, encoding="utf-8")

    authority = between(texts["authority"], "    internal class CurrentDeliveryRead(", "    /** Read once for a whole page")
    factory = between(texts["authority"], "    internal fun currentDeliveryRead(scope:", "    /** One fresh read keeps")
    write("ManagerAuthorizations.kt", """package dev.maplesu.manager.runtime.authorization
import dev.maplesu.manager.runtime.PageReadDeadline
import dev.maplesu.manager.runtime.ultra.*
internal object ManagerAuthorizations {
""" + authority + factory + "}\n")
    shutil.copyfile(base / names["ui"], source / "SuperUserUiState.kt")
    shutil.copyfile(base / names["deadline"], source / "BoundedPageRead.kt")
    write("State.kt", "package dev.maplesu.manager.runtime\n" +
          between(texts["state"], "enum class State {", "/**\n * What one row should show."))
    vm = texts["vm"]
    prefix = between(vm, "internal const val RECENTLY_INSTALLED_WINDOW_MILLIS", "class SuperUserViewModel(")
    projection = between(vm, "    private fun filterSearchResults(", "    private fun updateCachedGroupedApps(")
    visible = between(vm, "    private data class VisibleApps(", "    /**\n     * Attaches the delivery/wiring state")
    sorting = between(vm, "    private fun groupRank(", "    private fun currentListRequest(")
    fence = between(vm, "    private fun deliveryFailure(", "    fun loadAppList(")
    search = texts["search"][texts["search"].index("fun searchLoadingStatusFor("):]
    write("Projection.kt", """package com.maplesu.core.ui.viewmodel
import com.maplesu.core.data.model.AppInfo
import com.maplesu.core.ui.component.SearchStatus
import com.maplesu.core.ui.screen.superuser.*
import dev.maplesu.manager.runtime.authorization.ManagerAuthorizations
import dev.maplesu.manager.runtime.ultra.UltraSdkLogging
import kotlinx.coroutines.*
import kotlinx.coroutines.flow.*
import kotlinx.coroutines.sync.*
import java.text.Collator
import java.util.Locale
private object PinyinUtil { fun toPinyin(text: String) = text }
""" + prefix + search + """
internal class ProjectionHarness(initial: SuperUserUiState,
    private val pageDeliveryRead: ManagerAuthorizations.CurrentDeliveryRead) {
    private val _uiState = MutableStateFlow(initial)
    private val refreshMutex = Mutex()
    val state get() = _uiState.value
    private fun suEnablePending() = false
    fun readFailure() = deliveryFailure(pageDeliveryRead)
    suspend fun search(text: String) {
        _uiState.update { it.copy(searchStatus = it.searchStatus.copy(searchText = text)) }
        applySearchText(text)
    }
    suspend fun sort() { updateVisibleApps(_uiState.value.groupedApps) }
""" + projection + visible + sorting + fence + "}\n")
    write("Compose.kt", """package androidx.compose.runtime
annotation class Immutable
annotation class Stable
""")
    write("Color.kt", "package androidx.compose.ui.graphics\nclass Color\n")
    write("SearchStatus.kt", """package com.maplesu.core.ui.component
data class SearchStatus(val label: String, val searchText: String = "",
    val resultStatus: ResultStatus = ResultStatus.DEFAULT) {
    enum class ResultStatus { DEFAULT, EMPTY, LOAD, SHOW }
}
""")
    write("AppInfo.kt", """package com.maplesu.core.data.model
data class PackageInfo(val firstInstallTime: Long = System.currentTimeMillis(), val lastUpdateTime: Long = firstInstallTime)
data class AppInfo(val label: String, val profileKey: String,
    val displayIdentifier: String = profileKey,
    val packageInfo: PackageInfo = PackageInfo(),
    val authorizationPending: Boolean = false,
    val authorizationStale: Boolean = false)
""")
    write("Sdk.kt", """package dev.maplesu.manager.runtime.ultra
data class NativeReceipt(val ok: Boolean, val sdkError: String? = null, val raw: String = "fixture-receipt")
data class SuUidProfile(val uid: Int, val allow: Boolean, val packageName: String)
class UltraRuntimeClient {
    data class SuUidProfilesSnapshot(val receipt: NativeReceipt, val profiles: List<SuUidProfile>) {
        val ok get() = receipt.ok
    }
}
object UltraAuthorization {
    class Scope(val client: UltraRuntimeClient, val current: () -> Boolean, val cacheCurrent: () -> Boolean)
}
object EntryFixture {
    var calls = 0
    var failure: String? = null
    var query: () -> Int? = { 0 }
    fun reset() { calls = 0; failure = null; query = { 0 } }
}
class UltraSuChannel {
    var lastFailure: String? = null
    fun rootUid(): Int? {
        EntryFixture.calls++
        val result = EntryFixture.query()
        lastFailure = EntryFixture.failure
        return result
    }
}
object UltraSdkLogging { fun redact(text: String) = text }
""")
    write("SnapshotLifetimeTest.kt", r'''package com.maplesu.core.ui.viewmodel
import com.maplesu.core.data.model.AppInfo
import com.maplesu.core.ui.component.SearchStatus
import com.maplesu.core.ui.screen.superuser.*
import dev.maplesu.manager.runtime.PageReadDeadline
import dev.maplesu.manager.runtime.State
import dev.maplesu.manager.runtime.authorization.ManagerAuthorizations
import dev.maplesu.manager.runtime.ultra.*
import kotlinx.coroutines.runBlocking
import org.junit.Assert.*
import org.junit.Before
import org.junit.Test

class SnapshotLifetimeTest {
    private var identity = true
    private val scope get() = UltraAuthorization.Scope(UltraRuntimeClient(), { identity }, { identity })
    private fun snapshot(ok: Boolean = true) = UltraRuntimeClient.SuUidProfilesSnapshot(
        NativeReceipt(ok, if (ok) null else "SDK_REAL_FAILURE", "original-native-receipt"),
        listOf(SuUidProfile(110472, true, "fixture.su")))
    private fun read() = ManagerAuthorizations.currentDeliveryRead(scope, snapshot())
    private fun past(deadline: Long) {
        while (deadline - System.nanoTime() > 0L) Thread.sleep(1)
    }
    private fun completed(): Pair<ManagerAuthorizations.CurrentDeliveryRead, Long> {
        val deadline = System.nanoTime() + 300_000_000L
        val read = PageReadDeadline.onWorker(deadline) { read() }
        assertTrue(read.isCurrent())
        assertNull(read.entryConfirmed)
        assertNull(read.entryCode)
        return read to deadline
    }
    private fun harness(read: ManagerAuthorizations.CurrentDeliveryRead): ProjectionHarness {
        val app = AppInfo("Fixture", "fixture.su")
        val row = GroupedApps(110472, listOf(app), app, true, true, true).withCurrentDelivery(read)
        return ProjectionHarness(SuperUserUiState(hasLoaded = true, suEnabled = true,
            groupedApps = listOf(row), recentlyInstalledResults = listOf(row),
            searchStatus = SearchStatus("", searchText = "Fixture"), searchResults = listOf(row)), read)
    }
    private fun retainedRead(ui: SuperUserUiState) {
        assertEquals(State.ENTRY_UNAVAILABLE, ui.groupedApps.single().suState)
        assertEquals(State.ENTRY_UNAVAILABLE, ui.recentlyInstalledResults.single().suState)
        if (ui.searchResults.isNotEmpty()) assertEquals(State.ENTRY_UNAVAILABLE, ui.searchResults.single().suState)
        assertEquals(true, ui.suEnabled)
        assertFalse(ui.authorizationReadFailed)
        assertNull(ui.error)
    }
    private fun withdrawn(ui: SuperUserUiState) {
        assertEquals(State.ENTRY_UNAVAILABLE, ui.groupedApps.single().suState)
        assertEquals(State.ENTRY_UNAVAILABLE, ui.recentlyInstalledResults.single().suState)
        if (ui.searchResults.isNotEmpty()) assertEquals(State.ENTRY_UNAVAILABLE, ui.searchResults.single().suState)
        assertNull(ui.suEnabled)
        assertTrue(ui.authorizationReadFailed)
        assertTrue(ui.error!!.message!!.contains("SU_AUTH_SCOPE_CHANGED"))
    }
    @Before fun reset() { EntryFixture.reset(); identity = true }

    @Test fun completedProofSurvivesQueryDeadlineDuringSearchAndClear() = runBlocking {
        val (read, deadline) = completed()
        val page = harness(read)
        past(deadline)
        page.search("Fixture")
        retainedRead(page.state)
        page.search("")
        retainedRead(page.state)
        assertEquals(0, EntryFixture.calls)
    }
    @Test fun completedProofSurvivesQueryDeadlineDuringSort() = runBlocking {
        val (read, deadline) = completed()
        val page = harness(read)
        past(deadline)
        page.sort()
        retainedRead(page.state)
        assertEquals(0, EntryFixture.calls)
    }
    @Test fun completedProofRetainsFullUidPackageAndDecisionAfterBudgetExpires() {
        val (read, deadline) = completed()
        past(deadline)
        assertTrue(read.confirms(110472, "fixture.su", true))
        assertFalse(read.confirms(10472, "fixture.su", true))
        assertFalse(read.confirms(110472, "fixture.other", true))
        assertFalse(read.confirms(110472, "fixture.su", false))
        assertEquals(0, EntryFixture.calls)
    }
    @Test fun realScopeChangeStillWithdrawsDuringSearch() = runBlocking {
        val (read, _) = completed()
        val page = harness(read)
        identity = false
        page.search("Fixture")
        withdrawn(page.state)
        assertFalse(read.confirms(110472, "fixture.su", true))
        assertEquals(0, EntryFixture.calls)
    }
    @Test fun realScopeChangeStillWithdrawsDuringSort() = runBlocking {
        val (read, _) = completed()
        val page = harness(read)
        identity = false
        page.sort()
        withdrawn(page.state)
        assertEquals(0, EntryFixture.calls)
    }
    @Test fun expiredBeforeEntryDoesNotDispatchOrBecomeCurrentLater() {
        val result = PageReadDeadline.onWorker(System.nanoTime() - 1L) { read() }
        assertEquals(0, EntryFixture.calls)
        assertFalse(result.isCurrent())
        assertFalse(result.confirms(110472, "fixture.su", true))
        assertNotEquals(true, result.entryConfirmed)
    }
    @Test fun identityChangedBeforeEntryDoesNotDispatch() {
        identity = false
        val result = read()
        assertEquals(0, EntryFixture.calls)
        identity = true
        assertFalse(result.isCurrent())
        assertNotEquals(true, result.entryConfirmed)
    }
    @Test fun successfulUidReadDoesNotDispatchAnExternalEntryProbe() {
        EntryFixture.failure = "START_FAILED:IOException:errno=2"
        EntryFixture.query = { null }
        val original = snapshot()
        val result = ManagerAuthorizations.currentDeliveryRead(scope, original)
        assertEquals(0, EntryFixture.calls)
        assertSame(original, result.uidProfiles)
        assertEquals("original-native-receipt", result.detail)
        assertTrue(result.isCurrent())
        assertTrue(result.confirms(110472, "fixture.su", true))
        assertNull(result.code)
        assertNull(result.entryConfirmed)
        assertNull(result.entryCode)
    }
    @Test fun successfulUidReadWithoutEntryObservationIsNotAPageReadFailure() {
        val original = snapshot()
        val result = ManagerAuthorizations.CurrentDeliveryRead(original, current = { true })
        assertNull(harness(result).readFailure())
        assertNull(result.entryConfirmed)
        assertEquals(0, EntryFixture.calls)
    }
    @Test fun failedUidReadKeepsReceiptAndSkipsEntry() {
        val failed = snapshot(ok = false)
        val result = ManagerAuthorizations.currentDeliveryRead(scope, failed)
        assertSame(failed, result.uidProfiles)
        assertEquals("SDK_REAL_FAILURE", result.code)
        assertTrue(result.detail.contains("original-native-receipt"))
        assertEquals(0, EntryFixture.calls)
        assertFalse(result.confirms(110472, "fixture.su", true))
        assertTrue(harness(result).readFailure()!!.message!!.contains("SDK_REAL_FAILURE"))
        assertTrue(harness(result).readFailure()!!.message!!.contains("original-native-receipt"))
    }
    @Test fun independentEntryFailureDoesNotReplaceSuccessfulAuthorizationRead() {
        val result = ManagerAuthorizations.CurrentDeliveryRead(snapshot(), entryConfirmed = false,
            entryCode = "START_FAILED:IOException:errno=2", entryDetail = "independent-entry-observation",
            current = { true })
        assertEquals(false, result.entryConfirmed)
        assertEquals(State.ENTRY_UNAVAILABLE, harness(result).state.groupedApps.single().suState)
        assertNull(harness(result).readFailure())
        assertEquals(0, EntryFixture.calls)
    }
}
''')
    dependencies = [cached_jar(*coordinate) for coordinate in [
        ("org.jetbrains.kotlin", "kotlin-stdlib", "2.4.20"),
        ("org.jetbrains", "annotations", "13.0"),
        ("org.jetbrains.kotlinx", "kotlinx-coroutines-core-jvm", "1.11.0"),
        ("junit", "junit", "4.13.2"), ("org.hamcrest", "hamcrest-core", "1.3"),
    ]]
    compiler = cached_jar("org.jetbrains.kotlin", "kotlin-compiler-embeddable", "2.4.20")
    java = shutil.which("java")
    if java is None:
        raise RuntimeError("JAVA_REQUIRED")
    classes = out / "classes"
    classes.mkdir()
    cp = os.pathsep.join(map(str, [classes, *dependencies]))
    commands = [
        ("compile", [java, "-Xmx256m", "-cp", os.pathsep.join(map(str, [compiler, *dependencies])),
            "org.jetbrains.kotlin.cli.jvm.K2JVMCompiler", "-no-stdlib", "-no-reflect", "-nowarn", "-jvm-target", "21",
            "-classpath", cp, "-d", str(classes), *map(str, sorted(source.glob("*.kt")))]),
        ("test", [java, "-Xmx128m", "-cp", cp, "org.junit.runner.JUnitCore", "com.maplesu.core.ui.viewmodel.SnapshotLifetimeTest"]),
    ]
    steps = []
    output = ""
    for label, argv in commands:
        result = subprocess.run(argv, cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=55)
        output = result.stdout + result.stderr
        (out / (label + ".log")).write_text(output, encoding="utf-8")
        steps.append(dict(label=label, argv=argv, exitCode=result.returncode))
        print(label, result.returncode, output, flush=True)
        if result.returncode:
            break
    stable = all(hashlib.sha256((ROOT / name).read_bytes()).hexdigest() == sha for name, sha in initial.items())
    passed = len(steps) == 2 and all(step["exitCode"] == 0 for step in steps) and stable
    count = re.search(r"OK \((\d+) tests?\)", output)
    failed = re.search(r"Tests run: (\d+),\s+Failures: (\d+)", output)
    receipt = dict(passed=passed, utc=datetime.datetime.now(datetime.timezone.utc).isoformat(), sourceSha256=initial,
        inputsUnchanged=stable, tests=int(count[1]) if count else int(failed[1]) if failed else None,
        failures=int(failed[2]) if failed else 0 if count else None, commands=steps,
        generatedSha256={path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in sorted(source.glob("*.kt"))},
        scope="Production CurrentDeliveryRead and scoped currentDeliveryRead factory; complete production UI state and bounded deadline; exact production search, clear-search, sort, projection, delivery fence, state mapping and search result helpers. Android/SDK/channel, AppInfo/Compose/SearchStatus and pinyin are boundary fixtures. Scope predicate changes model identity invalidation; actual boot/owner capture is outside this narrow regression. No device, Gradle, full Manager or native SDK acceptance.")
    (out / "RESULT.json").write_text(json.dumps(receipt, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
