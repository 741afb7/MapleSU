package com.maplesu.core.ui.util

import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.Handler
import android.os.Looper
import androidx.core.content.ContextCompat
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import me.weishu.kernelsu.data.registry.DownloadVerificationException
import me.weishu.kernelsu.data.registry.ExpectedFile
import me.weishu.kernelsu.data.registry.RegistryUrls
import me.weishu.kernelsu.data.registry.canShareDownload
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.atomic.AtomicInteger

object DownloadManager {

    enum class Status { PENDING, DOWNLOADING, COMPLETED, FAILED }

    data class DownloadState(
        val id: Int,
        val fileName: String,
        val url: String,
        val progress: Int = 0,
        val status: Status = Status.PENDING,
        val resultUri: Uri? = null,
        val error: String? = null,
        /** Set when a registry download was rejected (URL allowlist, size or SHA-256 mismatch). */
        val verificationFailure: DownloadVerificationException.Reason? = null,
        /** Size + SHA-256 a registry download is verified against; null for plain downloads. */
        val expected: ExpectedFile? = null,
        val mimeType: String? = null,
        val targetPath: String? = null,
        val completionAction: DownloadCompletionAction = DownloadCompletionAction.INSTALL_MODULE,
        /**
         * True while FAILED only because the caller's wait timed out. The
         * service may still be running, so this is not terminal: progress
         * revives the record and a late completion is still accepted and
         * delivered. A real failure or a user cancel clears it.
         */
        val timedOut: Boolean = false,
    )

    private val idCounter = AtomicInteger(0)
    private val _downloads = MutableStateFlow<Map<Int, DownloadState>>(emptyMap())
    val downloads: StateFlow<Map<Int, DownloadState>> = _downloads.asStateFlow()

    private val completionCallbacks = ConcurrentHashMap<Int, (Uri) -> Unit>()
    private val mainHandler = Handler(Looper.getMainLooper())

    /**
     * Serializes terminal-state transitions against result-claim release
     * (below), so a finishing attempt can never decide to delete a file in
     * the gap between a retry publishing it and recording its completion.
     */
    private val stateLock = Any()

    /**
     * Attempts currently owning each result location (registry file path or
     * MediaStore Uri string). Registry downloads for the same expected file
     * share one deterministic path, so an old attempt's cleanup must not
     * delete the file while a retry that will publish to the same path is
     * still in flight.
     */
    private val resultClaims = ConcurrentHashMap<String, MutableSet<Int>>()

    internal fun claimResult(id: Int, key: String) {
        synchronized(stateLock) {
            resultClaims.getOrPut(key) { mutableSetOf() }.add(id)
        }
    }

    /**
     * Releases [id]'s claim on [key]; returns whether the caller may delete
     * the file there: only when no other attempt still claims the location
     * and no completed record references it.
     */
    internal fun releaseResultClaim(id: Int, key: String): Boolean =
        synchronized(stateLock) {
            val claimants = resultClaims[key]
            claimants?.remove(id)
            if (claimants.isNullOrEmpty()) resultClaims.remove(key)
            claimants.isNullOrEmpty() && _downloads.value.values.none {
                it.status == Status.COMPLETED && it.resultUri?.toString() == key
            }
        }

    fun registerLocalSave(
        fileName: String,
        mimeType: String? = null,
        targetPath: String? = null,
        completionAction: DownloadCompletionAction = DownloadCompletionAction.OPEN_FILE,
    ): Int {
        val id = idCounter.incrementAndGet()
        val state = DownloadState(
            id = id,
            fileName = fileName,
            url = "local-save:$id",
            mimeType = mimeType,
            targetPath = targetPath,
            completionAction = completionAction,
        )
        _downloads.update { it + (id to state) }
        return id
    }

    fun enqueue(
        context: Context,
        url: String,
        fileName: String,
        onCompleted: ((Uri) -> Unit)? = null,
        expected: ExpectedFile? = null,
        targetPath: String? = null,
        mimeType: String? = null,
        cookie: String? = null,
        userAgent: String? = null,
        completionAction: DownloadCompletionAction = DownloadCompletionAction.INSTALL_MODULE,
    ): Int {
        // Only share an in-flight download that is verified exactly like this request.
        val existing = _downloads.value.values.find {
            !it.url.startsWith("local-save:") &&
                it.fileName == fileName &&
                it.targetPath == targetPath &&
                it.completionAction == completionAction &&
                (it.status == Status.PENDING || it.status == Status.DOWNLOADING) &&
                canShareDownload(url, expected, it.url, it.expected)
        }
        if (existing != null) {
            if (onCompleted != null) {
                completionCallbacks.merge(existing.id, onCompleted) { a, b -> { uri -> a(uri); b(uri) } }
                // It may have finished in between; markCompleted / markFailed already drained the
                // callbacks then, so run (completed) or drop (failed) what was merged afterwards.
                val now = _downloads.value[existing.id]
                if (now?.status == Status.COMPLETED && now.resultUri != null) {
                    completionCallbacks.remove(existing.id)?.let { cb -> mainHandler.post { cb(now.resultUri) } }
                } else if (now == null || now.status == Status.FAILED) {
                    completionCallbacks.remove(existing.id)
                }
            }
            return existing.id
        }

        val id = idCounter.incrementAndGet()
        val state = DownloadState(
            id = id,
            fileName = fileName,
            url = url,
            expected = expected,
            targetPath = targetPath,
            mimeType = mimeType,
            completionAction = completionAction,
        )
        _downloads.update { it + (id to state) }

        if (expected != null && !RegistryUrls.isAllowedReleaseDownloadUrl(url)) {
            markFailed(id, "Download URL not allowed", DownloadVerificationException.Reason.URL_NOT_ALLOWED)
            return id
        }

        if (onCompleted != null) {
            completionCallbacks[id] = onCompleted
        }

        val intent = Intent(context, DownloadService::class.java).apply {
            action = DownloadService.ACTION_DOWNLOAD
            putExtra(DownloadService.EXTRA_DOWNLOAD_ID, id)
            putExtra(DownloadService.EXTRA_URL, url)
            putExtra(DownloadService.EXTRA_FILE_NAME, fileName)
            if (expected != null) {
                putExtra(DownloadService.EXTRA_EXPECTED_SIZE, expected.size)
                putExtra(DownloadService.EXTRA_EXPECTED_SHA256, expected.sha256)
            }
            putExtra(DownloadService.EXTRA_TARGET_PATH, targetPath)
            putExtra(DownloadService.EXTRA_MIME_TYPE, mimeType)
            putExtra(DownloadService.EXTRA_COOKIE, cookie)
            putExtra(DownloadService.EXTRA_USER_AGENT, userAgent)
            putExtra(DownloadService.EXTRA_COMPLETION_ACTION, completionAction.name)
        }
        ContextCompat.startForegroundService(context, intent)

        return id
    }

    internal fun updateProgress(id: Int, progress: Int) {
        synchronized(stateLock) {
            _downloads.update { map ->
                val state = map[id] ?: return@update map
                // Terminal states are final, with one exception: a record
                // FAILED only by the caller's wait timeout whose service is
                // demonstrably still running (this progress report) revives,
                // so a retry shares this attempt instead of racing it and
                // its eventual completion is delivered normally.
                if (state.status == Status.COMPLETED) return@update map
                if (state.status == Status.FAILED && !state.timedOut) return@update map
                if (state.progress == progress && state.status == Status.DOWNLOADING) {
                    return@update map
                }
                map + (id to state.copy(
                    progress = progress, status = Status.DOWNLOADING,
                    error = null, timedOut = false))
            }
        }
    }

    /**
     * Returns whether the completion was accepted. A terminal record rejects
     * a late completion and the caller must not publish that attempt's
     * result as a success -- except a record FAILED only by the caller's
     * wait timeout: the download itself succeeded, so the late completion
     * is accepted, the file is kept and the caller notifies as usual
     * instead of deleting a finished download nobody can open.
     */
    internal fun markCompleted(id: Int, uri: Uri): Boolean {
        var transitioned = false
        synchronized(stateLock) {
            _downloads.update { map ->
                transitioned = false
                val state = map[id] ?: return@update map
                transitioned = state.status != Status.COMPLETED &&
                    (state.status != Status.FAILED || state.timedOut)
                if (!transitioned) return@update map
                map + (id to state.copy(
                    status = Status.COMPLETED, progress = 100, resultUri = uri,
                    error = null, timedOut = false))
            }
        }

        val callback = if (transitioned) completionCallbacks.remove(id) else null
        if (callback != null) {
            mainHandler.post { callback(uri) }
        }
        return transitioned
    }

    internal fun markFailed(
        id: Int,
        error: String,
        verificationFailure: DownloadVerificationException.Reason? = null,
    ) {
        var transitioned = false
        synchronized(stateLock) {
            _downloads.update { map ->
                val state = map[id] ?: return@update map
                // A real failure/cancel also supersedes a timeout-only
                // FAILED: from here the record is terminal and a late
                // completion is rejected again.
                transitioned = state.status != Status.COMPLETED &&
                    (state.status != Status.FAILED || state.timedOut)
                if (!transitioned) return@update map
                map + (id to state.copy(
                    status = Status.FAILED, error = error,
                    verificationFailure = verificationFailure, timedOut = false))
            }
        }
        if (transitioned) completionCallbacks.remove(id)
    }

    /**
     * The caller's wait timed out, not necessarily the download: record
     * FAILED so the caller and the enqueue dedup move on, but keep the
     * recovery path open (see [DownloadState.timedOut]). The completion
     * callback is dropped -- the caller has already been told it failed;
     * a late success is delivered through the completion notification and
     * this record instead.
     */
    internal fun markTimedOut(id: Int) {
        var transitioned = false
        synchronized(stateLock) {
            _downloads.update { map ->
                val state = map[id] ?: return@update map
                transitioned = state.status != Status.COMPLETED &&
                    state.status != Status.FAILED
                if (!transitioned) return@update map
                map + (id to state.copy(
                    status = Status.FAILED, error = "timeout", timedOut = true))
            }
        }
        if (transitioned) completionCallbacks.remove(id)
    }
}
