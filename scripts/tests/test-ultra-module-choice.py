"""Compile the complete production cleanup ViewModel and exercise its actual coroutine entry."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools/specgen"))
from specgen.product import cached_jar

FIXTURES = {
    "Context.kt": """package android.content
open class Context { val applicationContext: Context get() = this }
""",
    "Bundle.kt": """package android.os
class Bundle(private val complete: Boolean = true) { fun getBoolean(key: String) = complete }
""",
    "Log.kt": """package android.util
object Log { fun w(tag: String, message: String, error: Throwable) = 0 }
""",
    "Lifecycle.kt": """package androidx.lifecycle
import java.util.concurrent.CopyOnWriteArrayList
import kotlinx.coroutines.*
open class ViewModel {
    val uncaught = CopyOnWriteArrayList<Throwable>()
    val hostScope = CoroutineScope(SupervisorJob() + Dispatchers.Unconfined +
        CoroutineExceptionHandler { _, error -> uncaught.add(error) })
}
val ViewModel.viewModelScope: CoroutineScope get() = hostScope
""",
    "Errors.kt": """package com.maplesu.core.ui.component
import java.util.concurrent.CopyOnWriteArrayList
object OperationErrors {
    val reported = CopyOnWriteArrayList<Pair<String, String>>()
    fun report(operation: String, detail: String) { reported += operation to detail }
}
""",
    "Installer.kt": """package dev.maplesu.manager.installer
import android.content.Context
import android.os.Bundle
import java.util.concurrent.atomic.AtomicInteger
enum class InstallTargetMode { ULTRA }
object InstallerServiceClient {
    val calls = AtomicInteger()
    @Volatile var handler: () -> Bundle = { Bundle() }
    object Service {
        fun removeKsuModulesForUltra(): Bundle { calls.incrementAndGet(); return handler() }
    }
    fun <T> withService(context: Context, persistent: Boolean, rootTarget: InstallTargetMode,
                        action: (Service) -> T): T {
        check(persistent && rootTarget == InstallTargetMode.ULTRA)
        return action(Service)
    }
    class AuthorizationFailure(error: Throwable): RuntimeException(error)
}
""",
    "Bootstrap.kt": """package dev.maplesu.manager.runtime
object RootServiceBootstrap {
    data class Result(val code: Int)
    class Failure(message: String, val result: Result): RuntimeException(message)
}
""",
    "Modules.kt": """package dev.maplesu.manager.modules
import android.content.Context
object LiteScriptModuleBackend {
    private val lock = Any()
    fun <T> withMigrationCleanup(action: () -> T): T = synchronized(lock) { action() }
}
object ModuleOperationService {
    suspend fun <T> run(context: Context, operation: suspend () -> T): T = operation()
}
""",
    "Logging.kt": """package dev.maplesu.manager.runtime.ultra
object UltraSdkLogging {
    fun redact(text: String?): String =
        text?.replace(Regex("(?<![A-Za-z0-9])[A-Za-z0-9]{48}(?![A-Za-z0-9])"), "<REDACTED-KEY>") ?: ""
}
""",
    "Main.kt": """package com.maplesu.core.ui.screen.install
import android.content.Context
import android.os.Bundle
import com.maplesu.core.ui.component.OperationErrors
import dev.maplesu.manager.installer.InstallerServiceClient
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import kotlinx.coroutines.*

fun main() = runBlocking {
    var passed = 0
    var failed = 0
    suspend fun drain(model: UltraModuleChoiceViewModel) {
        withTimeout(5_000L) { model.hostScope.coroutineContext.job.children.toList().joinAll() }
    }
    fun reset() {
        OperationErrors.reported.clear()
        InstallerServiceClient.calls.set(0)
        InstallerServiceClient.handler = { Bundle() }
    }
    suspend fun test(name: String, body: suspend () -> Unit) {
        reset()
        try { body(); passed++; println("PASS " + name) }
        catch (error: Throwable) { failed++; System.err.println("FAIL " + name + ": " + error.stackTraceToString()) }
    }
    test("explicit no removes once and continues only after complete receipt") {
        val entered = CountDownLatch(1)
        val release = CountDownLatch(1)
        InstallerServiceClient.handler = { entered.countDown(); check(release.await(3, TimeUnit.SECONDS)); Bundle() }
        val model = UltraModuleChoiceViewModel()
        model.request(); model.remove(Context())
        check(entered.await(3, TimeUnit.SECONDS))
        check(model.state.value.busy && model.state.value.keepModules == null)
        model.remove(Context()); model.keep(); model.dismiss(); model.reset(); model.request()
        check(model.state.value.busy && InstallerServiceClient.calls.get() == 1)
        release.countDown(); drain(model)
        check(model.state.value.keepModules == false && !model.state.value.show && !model.state.value.busy)
        model.remove(Context()); check(InstallerServiceClient.calls.get() == 1)
        check(OperationErrors.reported.isEmpty())
    }
    test("native failure queues original code and output without continuing install") {
        InstallerServiceClient.handler = { throw IllegalStateException("MODULE_CLEANUP_FAILED:code=74:detail=fixture\\nfixture-rm-error") }
        val model = UltraModuleChoiceViewModel()
        model.request(); model.remove(Context()); drain(model)
        check(model.state.value.show && !model.state.value.busy && model.state.value.keepModules == null)
        val notice = OperationErrors.reported.single()
        check(notice.first == "安装 · 模块清理")
        check(notice.second.contains("code=74") && notice.second.contains("fixture-rm-error"))
        check(InstallerServiceClient.calls.get() == 1)
        InstallerServiceClient.handler = { Bundle() }
        model.remove(Context()); drain(model)
        check(model.state.value.keepModules == false && InstallerServiceClient.calls.get() == 2)
    }
    test("incomplete receipt stays unselected and reports original incomplete result") {
        InstallerServiceClient.handler = { Bundle(false) }
        val model = UltraModuleChoiceViewModel()
        model.request(); model.remove(Context()); drain(model)
        check(model.state.value.keepModules == null && model.state.value.show)
        check(OperationErrors.reported.single().second.contains("MODULE_CLEANUP_INCOMPLETE"))
    }
    test("wrapped cancellation is preserved and never queued as cleanup failure") {
        val original = CancellationException("fixture cancelled")
        InstallerServiceClient.handler = { throw IllegalStateException("transport wrapper", original) }
        val model = UltraModuleChoiceViewModel()
        model.request(); model.remove(Context()); drain(model)
        check(InstallerServiceClient.calls.get() == 1 && model.state.value.keepModules == null)
        check(OperationErrors.reported.isEmpty() && model.uncaught.isEmpty())
    }
    test("actual cancellation after dispatch never publishes a cleanup success or replays") {
        val entered = CountDownLatch(1)
        val release = CountDownLatch(1)
        InstallerServiceClient.handler = { entered.countDown(); check(release.await(3, TimeUnit.SECONDS)); Bundle() }
        val model = UltraModuleChoiceViewModel()
        model.request(); model.remove(Context()); check(entered.await(3, TimeUnit.SECONDS))
        model.hostScope.coroutineContext.job.cancelChildren()
        release.countDown(); drain(model)
        check(model.state.value.keepModules == null && InstallerServiceClient.calls.get() == 1)
        check(OperationErrors.reported.isEmpty())
    }
    test("wrapped interruption propagates original throwable and never replays") {
        val original = InterruptedException("fixture interrupted")
        InstallerServiceClient.handler = { throw IllegalStateException("transport wrapper", original) }
        val model = UltraModuleChoiceViewModel()
        model.request(); model.remove(Context()); drain(model)
        check(model.uncaught.single() === original && OperationErrors.reported.isEmpty())
        check(InstallerServiceClient.calls.get() == 1 && model.state.value.keepModules == null)
    }
    test("explicit keep and dismissed choices never dispatch cleanup") {
        val model = UltraModuleChoiceViewModel()
        model.request(); model.keep()
        check(model.state.value.keepModules == true)
        model.remove(Context()); check(InstallerServiceClient.calls.get() == 0)
        model.reset(); model.request(); model.dismiss(); model.remove(Context())
        check(InstallerServiceClient.calls.get() == 0)
    }
    println("RESULT passed=" + passed + " failed=" + failed)
    check(failed == 0)
}
""",
}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path)
    parser.add_argument("--source", type=Path)
    args = parser.parse_args()
    work = args.out.resolve() if args.out else Path(tempfile.mkdtemp(prefix="maplesu-module-choice-"))
    work.mkdir(parents=True, exist_ok=True)
    (work / "classes").mkdir(exist_ok=True)
    source = args.source or ROOT / "manager/src/main/java/com/maplesu/core/ui/screen/install/UltraModuleChoiceViewModel.kt"
    cancellation = ROOT / "manager/src/main/java/dev/maplesu/manager/installer/InstallerFailureDiagnostic.kt"
    sources = [source, cancellation]
    inputs = {str(path): hashlib.sha256(path.read_bytes()).hexdigest() for path in [*sources, Path(__file__)]}
    for name, text in FIXTURES.items():
        fixture = work / name
        fixture.write_text(text, encoding="utf-8")
        sources.append(fixture)
    deps = [cached_jar(*row) for row in [
        ("org.jetbrains.kotlin", "kotlin-stdlib", "2.4.20"),
        ("org.jetbrains.kotlinx", "kotlinx-coroutines-core-jvm", "1.11.0"),
        ("org.jetbrains", "annotations", "13.0")]]
    compiler = cached_jar("org.jetbrains.kotlin", "kotlin-compiler-embeddable", "2.4.20")
    java = str(Path(os.environ["JAVA_HOME"]) / "bin/java.exe") if os.name == "nt" and os.environ.get("JAVA_HOME") else shutil.which("java")
    cp = os.pathsep.join(map(str, [work / "classes", *deps]))
    commands = [
        ("compile", [java, "-Xmx512m", "-cp", os.pathsep.join(map(str, [compiler, *deps])),
            "org.jetbrains.kotlin.cli.jvm.K2JVMCompiler", "-no-stdlib", "-no-reflect", "-nowarn",
            "-jvm-target", "17", "-classpath", cp, "-d", str(work / "classes"), *map(str, sources)]),
        ("run", [java, "-cp", cp, "com.maplesu.core.ui.screen.install.MainKt"])]
    steps = []
    for label, command in commands:
        result = subprocess.run(command, capture_output=True, text=True, encoding="utf-8",
                                errors="replace", timeout=120)
        (work / (label + ".stdout")).write_text(result.stdout, encoding="utf-8")
        (work / (label + ".stderr")).write_text(result.stderr, encoding="utf-8")
        steps.append(dict(label=label, command=command, exitCode=result.returncode))
        print(label, result.returncode)
        print(result.stdout, result.stderr)
        if result.returncode:
            break
    unchanged = inputs == {path: hashlib.sha256(Path(path).read_bytes()).hexdigest() for path in inputs}
    record = dict(passed=result.returncode == 0 and unchanged, inputs=inputs, sourceInputsUnchanged=unchanged,
                  scope="Full production ViewModel and cancellation helper; Android, lifecycle, root RPC, locks, notification and redaction collaborators are JVM fixtures. No Android/device acceptance.",
                  steps=steps)
    (work / "RESULT.json").write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    return result.returncode if unchanged else 2


if __name__ == "__main__":
    sys.exit(main())
