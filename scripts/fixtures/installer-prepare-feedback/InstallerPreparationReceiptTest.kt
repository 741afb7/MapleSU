package dev.maplesu.manager.installer

import android.system.ErrnoException
import com.maplesu.core.ui.screen.flash.flashLogText
import com.maplesu.core.ui.util.OperationErrorText
import org.junit.Assert.*
import org.junit.Test
import java.io.IOException
import java.util.concurrent.CancellationException

class InstallerPreparationReceiptTest {
    @Test fun messageOnlyServiceReceiptKeepsSpecificCauseAndErrno() {
        val original = IOException("private /data/path", ErrnoException("open", 13))
        val failure = try {
            installerPreparationOperation {
                throw IllegalStateException("INSTALLER_SOURCE_READ_FAILED", original)
            }
        } catch (error: IllegalStateException) { error }
        assertSame(original, failure.cause?.cause)
        assertEquals("INSTALLER_SOURCE_READ_FAILED errno=13", failure.message)
        val remote = IllegalStateException(failure.message)
        val detail = installerFailureDetails(remote)
        assertEquals("INSTALLER_SOURCE_READ_FAILED errno=13", detail)
        assertEquals("读取修补源镜像失败：访问权限不足（errno=13）",
            OperationErrorText.summary(installerFailureDiagnostic(remote), detail))
        assertFalse(detail.contains("/data"))
    }

    @Test fun unknownFilesystemFailureKeepsPreparationPhaseAndRealErrno() {
        try {
            installerPreparationOperation { throw IOException("private", ErrnoException("write", 28)) }
            fail("expected failure")
        } catch (error: IllegalStateException) {
            assertEquals("INSTALLER_PREPARE_FAILED errno=28", error.message)
            assertEquals("准备安装失败：存储空间不足（errno=28）",
                OperationErrorText.summary(installerFailureDiagnostic(error), error.message.orEmpty()))
        }
    }

    @Test fun recordedSpecificFailureSurvivesTwoGenericWrappersAndNoCause() {
        assertEquals("INSTALLER_UNPATCHED_SOURCE_UNAVAILABLE errno=5", installerFailureDetails(
            IllegalStateException("INSTALLER_PREPARE_FAILED"),
            "INSTALLER_OPERATION_FAILED\nINSTALLER_UNPATCHED_SOURCE_UNAVAILABLE errno=5"))
    }

    @Test fun stableServiceFailureRetainsPriorityAfterErrnoTransport() {
        assertEquals("INSTALLER_SERVICE_FRAMEWORK_UNAVAILABLE", installerFailureDiagnostic(
            IllegalStateException("INSTALLER_ROOT_REQUIRED",
                IllegalStateException("INSTALLER_SERVICE_FRAMEWORK_UNAVAILABLE errno=5"))))
    }

    @Test fun cancellationSecurityAndFatalErrorsKeepTheirOriginalObjects() {
        for (failure in listOf(CancellationException("cancel"), SecurityException("caller"), AssertionError("fatal"))) {
            try {
                installerPreparationOperation { throw failure }
                fail("expected original failure")
            } catch (error: Throwable) { assertSame(failure, error) }
        }
        val interrupted = InterruptedException("stop")
        try {
            installerPreparationOperation { throw IllegalStateException("wrapper", interrupted) }
            fail("expected interrupt")
        } catch (error: Throwable) {
            assertSame(interrupted, error)
            assertTrue(Thread.currentThread().isInterrupted)
        } finally { Thread.interrupted() }
    }

    @Test fun successfulPreparationRunsExactlyOnce() {
        var calls = 0
        assertEquals("PREPARED", installerPreparationOperation { calls++; "PREPARED" })
        assertEquals(1, calls)
    }

    @Test fun bannerKeepsUnknownErrnoAndDoesNotRepeatCode() {
        assertEquals("准备安装失败（errno=10001）",
            OperationErrorText.summary("INSTALLER_PREPARE_FAILED", "INSTALLER_PREPARE_FAILED errno=10001"))
    }

    @Test fun logMergingPreservesRawBytesAndOnlyRecognizesCompleteTerminalBlocks() {
        val receipt = "INSTALLER_PREPARE_FAILED errno=28\neffects=0"
        val log = "event\nevent\n$receipt\n"
        assertEquals(log, flashLogText(log, receipt))
        assertEquals(receipt + "\n", flashLogText("", receipt))
        assertEquals("event\n", flashLogText("event\n", ""))
        assertEquals("prefix $receipt\n$receipt\n", flashLogText("prefix $receipt", receipt))
        assertEquals("event\n$receipt\n", flashLogText("event", receipt))
    }

    @Test fun fallbackReceiptKeepsItsOriginalWhitespaceAndTrailingNewline() {
        val receipt = " \tINSTALLER_PREPARE_FAILED errno=28 \t\n"
        assertEquals(receipt, flashLogText("", receipt))
    }

    @Test fun anAlreadyLoggedReceiptWithWhitespaceIsNotAppendedAgain() {
        val receipt = "  INSTALLER_PREPARE_FAILED errno=28  "
        val log = "event\n$receipt\n"
        assertEquals(log, flashLogText(log, receipt))
    }
}
