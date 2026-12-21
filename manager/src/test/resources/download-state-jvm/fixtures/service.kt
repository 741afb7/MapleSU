package com.maplesu.core.ui.util

// Only the Android service-start boundary is replaced; the state owner is production code.
enum class DownloadCompletionAction { INSTALL_MODULE, OPEN_FILE }
class DownloadService {
    companion object {
        const val ACTION_DOWNLOAD = "download"
        const val EXTRA_DOWNLOAD_ID = "id"
        const val EXTRA_URL = "url"
        const val EXTRA_FILE_NAME = "fileName"
        const val EXTRA_EXPECTED_SIZE = "size"
        const val EXTRA_EXPECTED_SHA256 = "sha256"
        const val EXTRA_TARGET_PATH = "path"
        const val EXTRA_MIME_TYPE = "mime"
        const val EXTRA_COOKIE = "cookie"
        const val EXTRA_USER_AGENT = "agent"
        const val EXTRA_COMPLETION_ACTION = "completion"
    }
}
