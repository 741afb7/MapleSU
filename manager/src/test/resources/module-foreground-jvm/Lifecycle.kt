package dev.maplesu.manager.modules
import android.app.Activity
import android.content.Boundary
import android.content.Intent
import dev.maplesu.manager.workmode.ModeRuntime
import dev.maplesu.manager.workmode.WorkMode
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import kotlin.concurrent.thread

private fun await(label: String, condition: () -> Boolean) {
    val end = System.nanoTime() + TimeUnit.SECONDS.toNanos(3)
    while (!condition()) { check(System.nanoTime() < end) { "Timed out: $label" }; Thread.sleep(1) }
}
private fun create(): LiteModuleBootService {
    LiteModuleBootService.request(Boundary.application)
    check(Boundary.submissions == 1)
    return LiteModuleBootService().also { Boundary.service = it; it.onCreate() }
}
private fun start(service: LiteModuleBootService, id: Int = 1) {
    service.requireForeground()
    service.onStartCommand(Boundary.intent, 0, id)
    check(!service.required) { "ForegroundServiceDidNotStartInTimeException: accepted start $id was not promoted" }
}
fun main(args: Array<String>) {
    val scenario = args.single()
    var service: LiteModuleBootService? = null
    try {
        when (scenario) {
            "normal-request" -> {
                ModeRuntime.active = WorkMode.KSU
                LiteModuleBootService.request(Boundary.application)
                check(Boundary.submissions == 0 && Work.rootCalls == 0)
            }
            "deferred-start" -> {
                Boundary.rejected = true
                LiteModuleBootService.request(Boundary.application)
                check(Boundary.submissions == 0 && Work.rootCalls == 0)
                Boundary.rejected = false
                Boundary.application.callback!!.onActivityPostResumed(Activity())
                check(Boundary.submissions == 1)
                service = LiteModuleBootService().also { Boundary.service = it; it.onCreate() }
                start(service); await("deferred finish") { service!!.stopping }
                check(Work.rootCalls == 1)
            }
            "legacy-notification" -> {
                android.os.Build.VERSION.SDK_INT = 33
                service = create(); start(service)
                await("legacy finish") { service!!.stopping }
                check(service.foregroundType == 0 && Work.prepared == 1)
            }
            "cold-start" -> {
                service = create()
                check(service.foreground && !service.required && Work.rootCalls == 0)
                check(service.foregroundType == android.content.pm.ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE)
                start(service)
                await("first finish") { service!!.stopping }
                check(Work.prepared == 1)
            }
            "restart-before-destroy" -> {
                service = create(); start(service)
                await("worker stopped") { service!!.stopping }
                // Android can deliver another accepted start on the same existing instance:
                // onCreate does not run again after the old worker removed foreground state.
                service.requireForeground(); start(service, 2)
                check(Work.rootCalls == 1) { "A duplicate start replayed root work" }
                check(service.stopping)
            }
            "request-before-destroy" -> {
                service = create(); start(service)
                await("worker stopped") { service!!.stopping }
                LiteModuleBootService.request(Boundary.application)
                check(Boundary.submissions == 1) { "Finished worker released startup ownership before Service destruction" }
            }
            "active-duplicate" -> {
                Work.release = CountDownLatch(1)
                service = create(); start(service)
                check(Work.entered.await(3, TimeUnit.SECONDS))
                LiteModuleBootService.request(Boundary.application)
                check(Boundary.submissions == 1)
                start(service, 2)
                check(Work.rootCalls == 1 && service.foreground && !service.stopping)
                Work.release.countDown(); await("worker stopped") { service!!.stopping }
            }
            "mode-changed" -> {
                service = create(); ModeRuntime.active = WorkMode.KSU; start(service)
                check(service.stopping && Work.rootCalls == 0)
            }
            "preparation-failure-retry" -> {
                Work.failure = true
                service = create(); start(service); await("failure stopped") { service!!.stopping }
                Boundary.application.callback!!.onActivityPostResumed(Activity())
                check(Boundary.submissions == 1) { "Retry re-entered a finishing Service" }
                service.onDestroy(); Boundary.service = null
                Boundary.application.callback!!.onActivityPostResumed(Activity())
                check(Boundary.submissions == 2) { "Failed preparation was not retried at the next resume" }
                Work.failure = false
                service = LiteModuleBootService().also { Boundary.service = it; it.onCreate() }
                start(service); await("retry stopped") { service!!.stopping }
                check(Work.rootCalls == 2 && Work.prepared == 1)
            }
            "cancellation" -> {
                Work.release = CountDownLatch(1)
                service = create(); start(service); check(Work.entered.await(3, TimeUnit.SECONDS))
                val begin = System.nanoTime(); service.onDestroy()
                check(TimeUnit.NANOSECONDS.toMillis(System.nanoTime() - begin) < 500) { "onDestroy waited for root work" }
                Boundary.application.callback!!.onActivityPostResumed(Activity())
                check(Boundary.submissions == 1) { "Cancellation became a preparation retry" }
                Work.release.countDown(); await("interrupted worker") { service!!.stopping }
                check(Work.prepared == 0)
            }
            "deadline" -> {
                Work.release = CountDownLatch(1)
                service = create(); start(service); check(Work.entered.await(3, TimeUnit.SECONDS))
                val field = LiteModuleBootService::class.java.getDeclaredField("deadline").apply { isAccessible = true }
                val deadline = field.get(service) as ModuleBootDeadline
                val expired = CountDownLatch(1)
                val timer = thread {
                    runCatching { deadline.step("fixture-timeout", 10) { expired.await(1, TimeUnit.SECONDS) } }
                }
                await("deadline stopped") { service!!.stopping }
                start(service, 2)
                expired.countDown(); timer.join(2000)
                check(Work.rootCalls == 1 && service.stopping)
            }
            else -> error("Unknown scenario $scenario")
        }
        println("PASS $scenario")
    } finally {
        Work.release.countDown()
        service?.onDestroy()
    }
}
