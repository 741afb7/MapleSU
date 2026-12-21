package com.maplesu.core.ui.util

import android.content.Context
import android.net.Uri
import java.util.concurrent.CountDownLatch
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit
import java.util.concurrent.TimeoutException
import java.util.concurrent.atomic.AtomicInteger

private fun CountDownLatch.awaitChecked() = check(await(3, TimeUnit.SECONDS)) { "worker did not reach boundary" }
private fun local(name: String) = DownloadManager.registerLocalSave(name)
private fun state(id: Int) = DownloadManager.downloads.value.getValue(id)

private fun blockedProvider(releaseClaim: Boolean) {
    val uri = Uri.parse("content://media/external/downloads/123")
    val old = local("old")
    val other = local("other")
    val finished = local("finished")
    val entered = CountDownLatch(1)
    val release = CountDownLatch(1)
    val pool = Executors.newFixedThreadPool(2)
    if (releaseClaim) DownloadManager.claimResult(old, uri.toString())
    try {
        val deletion = pool.submit {
            val delete: (Uri) -> Unit = { check(it == uri); entered.countDown(); release.awaitChecked() }
            if (releaseClaim) DownloadManager.releaseResultClaim(old, uri.toString(), uri, delete)
            else DownloadManager.deleteDisownedIfUnreferenced(uri, delete)
        }
        entered.awaitChecked()
        pool.submit {
            check(DownloadManager.markTimedOut(other)?.timedOut == true)
            check(DownloadManager.markCompleted(finished, Uri.parse("content://media/external/downloads/456")))
        }.get(1, TimeUnit.SECONDS)
        check(state(other).status == DownloadManager.Status.FAILED)
        check(state(finished).status == DownloadManager.Status.COMPLETED)
        release.countDown()
        deletion.get(3, TimeUnit.SECONDS)
    } finally { release.countDown(); pool.shutdownNow() }
}

private fun sharedFileIsAtomic() {
    val uri = Uri.parse("file:///registry/verified.zip")
    val old = local("old-file")
    val retry = local("retry-file")
    val entered = CountDownLatch(1)
    val release = CountDownLatch(1)
    val retryStarted = CountDownLatch(1)
    val deleted = AtomicInteger()
    val pool = Executors.newFixedThreadPool(2)
    DownloadManager.claimResult(old, uri.toString())
    try {
        val deletion = pool.submit {
            DownloadManager.releaseResultClaim(old, uri.toString(), uri) {
                entered.countDown(); release.awaitChecked()
                check(state(retry).status != DownloadManager.Status.COMPLETED)
                deleted.incrementAndGet()
            }
        }
        entered.awaitChecked()
        val completion = pool.submit {
            retryStarted.countDown()
            DownloadManager.claimResult(retry, uri.toString())
            check(DownloadManager.markCompleted(retry, uri))
        }
        retryStarted.awaitChecked()
        try { completion.get(200, TimeUnit.MILLISECONDS); error("file deletion lost its atomic claim fence") }
        catch (_: TimeoutException) { }
        release.countDown()
        deletion.get(3, TimeUnit.SECONDS)
        completion.get(3, TimeUnit.SECONDS)
        DownloadManager.releaseResultClaim(retry, uri.toString(), uri) { error("completed result deleted") }
        check(deleted.get() == 1)
    } finally { release.countDown(); pool.shutdownNow() }
}

private fun deferredDeletion(completes: Boolean) {
    val uri = Uri.parse("file:///registry/deferred.zip")
    val old = local("old-deferred")
    val retry = local("retry-deferred")
    val deleted = mutableListOf<Uri>()
    DownloadManager.claimResult(old, uri.toString())
    DownloadManager.claimResult(retry, uri.toString())
    DownloadManager.releaseResultClaim(old, uri.toString(), uri, deleted::add)
    check(deleted.isEmpty())
    if (completes) check(DownloadManager.markCompleted(retry, uri))
    else DownloadManager.markFailed(retry, "original failure")
    DownloadManager.releaseResultClaim(retry, uri.toString(), null, deleted::add)
    check(deleted == if (completes) emptyList<Uri>() else listOf(uri))
    DownloadManager.releaseResultClaim(retry, uri.toString(), null, deleted::add)
    check(deleted.size == if (completes) 0 else 1)
}

private fun timeoutAndLateResults() {
    val original = AtomicInteger()
    val resumed = AtomicInteger()
    val context = Context()
    val id = DownloadManager.enqueue(context, "https://example.test/module.zip", "module.zip", { original.incrementAndGet() })
    val timeout = DownloadManager.markTimedOut(id)!!
    check(timeout.timedOut && timeout.error == "timeout")
    DownloadManager.updateProgress(id, 50)
    check(timeout.status == DownloadManager.Status.FAILED)
    check(state(id).status == DownloadManager.Status.DOWNLOADING)
    check(DownloadManager.enqueue(context, "https://example.test/module.zip", "module.zip", { resumed.incrementAndGet() }) == id)
    val uri = Uri.parse("content://media/external/downloads/789")
    check(DownloadManager.markCompleted(id, uri))
    check(original.get() == 0 && resumed.get() == 1)
    check(DownloadManager.markTimedOut(id) == null)
    DownloadManager.markFailed(id, "late failure")
    check(state(id).resultUri == uri && state(id).status == DownloadManager.Status.COMPLETED)
    check(!DownloadManager.markCompleted(id, uri))
    val late = local("late-success")
    DownloadManager.markTimedOut(late)
    check(DownloadManager.markCompleted(late, uri))
    val cancelled = local("cancelled")
    DownloadManager.markTimedOut(cancelled)
    DownloadManager.markFailed(cancelled, "cancelled")
    DownloadManager.updateProgress(cancelled, 99)
    check(!DownloadManager.markCompleted(cancelled, uri))
    check(state(cancelled).error == "cancelled" && !state(cancelled).timedOut)
}

fun main(args: Array<String>) {
    when (args.single()) {
        "provider-release" -> blockedProvider(true)
        "provider-disowned" -> blockedProvider(false)
        "shared-file" -> sharedFileIsAtomic()
        "deferred-failed" -> deferredDeletion(false)
        "deferred-completed" -> deferredDeletion(true)
        "late-results" -> timeoutAndLateResults()
        else -> error("unknown scenario")
    }
    println("PASS ${args.single()}")
}
