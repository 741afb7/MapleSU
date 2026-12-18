package com.maplesu.core.ui.screen.settings

import org.junit.Assert.*
import org.junit.Test

class UltraEnvironmentPanelFailureTest {
    @Test fun refreshKeepsBothOriginalStageReceiptsInOneNotice() {
        val detail = environmentReadFailures("version code=-19999 errno=71", "state code=-19999 effects=4")!!
        assertTrue(detail.contains("SDK版本："))
        assertTrue(detail.contains("工作环境："))
        assertTrue(detail.contains("version code=-19999 errno=71"))
        assertTrue(detail.contains("state code=-19999 effects=4"))
    }
    @Test fun successfulReadsDoNotGenerateNotices() {
        assertNull(environmentReadFailures(null, ""))
    }
}
