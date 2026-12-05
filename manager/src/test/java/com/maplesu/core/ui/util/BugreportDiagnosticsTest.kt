package com.maplesu.core.ui.util

import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.boolean
import kotlinx.serialization.json.int
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import org.apache.commons.compress.archivers.tar.TarArchiveInputStream
import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import java.io.File
import java.util.zip.GZIPInputStream

class BugreportDiagnosticsTest {
    @get:Rule val temporary = TemporaryFolder()

    @Test fun preservesExistingProviderEvidenceAndStatus() {
        val protected = temporary.newFolder("protected")
        val files = temporary.newFolder("files")
        val destination = temporary.newFolder("report")
        val names = listOf("native-stage.log", "maplesu-ultravider.log", "maplesu-hook.json",
            "maplesu-hook-attest.json", "maplesu-hook-unload.json", "maplesu-hook-daemon.json",
            "maplesu-handover.json", "maplesu-handover-env", "maplesu-93260-source.json")
        names.forEach { File(protected, it).writeText("evidence:$it") }
        File(files, "jailbreak").mkdir()
        File(files, "jailbreak/status.json").writeText("{\"failure\":\"JAILBREAK_OWNER_EXITED\"}")
        File(files, "jailbreak/degraded.jsonl").writeText("{\"event\":\"attest_worker_missing\"}\n")

        BugreportDiagnostics.collect(protected, files, destination)

        assertEquals((names + listOf("jailbreak-status.json", "degraded.jsonl", "diagnostics-collection.log")).toSet(),
            destination.list()!!.toSet())
        names.forEach { assertEquals("evidence:$it", File(destination, it).readText()) }
        assertEquals(File(files, "jailbreak/status.json").readText(),
            File(destination, "jailbreak-status.json").readText())
        assertEquals(File(files, "jailbreak/degraded.jsonl").readText(),
            File(destination, "degraded.jsonl").readText())
    }

    @Test fun recordsPersistedEvidenceProvenanceWithoutClaimingCurrentBoot() {
        val protected = temporary.newFolder("provenance-protected")
        val files = temporary.newFolder("provenance-files")
        val destination = temporary.newFolder("provenance-report")
        val original = "persisted diagnostic evidence\n".toByteArray(Charsets.UTF_8)
        val source = File(protected, "native-stage.log").apply { writeBytes(original) }
        val sourceBytes = source.length()
        val sourceModifiedAtMs = source.lastModified()
        assertTrue(source.isFile)

        BugreportDiagnostics.collect(protected, files, destination)

        val collection = File(destination, "diagnostics-collection.log").readLines()
        val header = Regex("APP_PRIVATE_PERSISTED_EVIDENCE copiedAtMs=([0-9]+) bootScope=UNVERIFIED")
            .matchEntire(collection.first())
        assertNotNull(header)
        assertTrue(header!!.groupValues[1].toLong() > 0L)
        assertEquals("COPIED native-stage.log bytes=$sourceBytes sourceBytesBefore=$sourceBytes " +
            "sourceModifiedAtMsBefore=$sourceModifiedAtMs sourceBytesAfter=$sourceBytes " +
            "sourceModifiedAtMsAfter=$sourceModifiedAtMs metadataChanged=false bootScope=UNVERIFIED",
            collection.single { it.startsWith("COPIED native-stage.log ") })
        assertEquals(original.size.toLong(), sourceBytes)
        assertEquals(sourceBytes, source.length())
        assertEquals(sourceModifiedAtMs, source.lastModified())
        assertArrayEquals(original, source.readBytes())
        assertArrayEquals(original, File(destination, "native-stage.log").readBytes())
    }

    @Test fun includesSessionStagesLauncherOutputAndBothAuditGenerationsAsText() {
        val protected = temporary.newFolder("session-protected")
        val files = temporary.newFolder("session-files")
        val destination = temporary.newFolder("session-report")
        val expected = linkedMapOf(
            "stage-marks" to "stage-marks.log",
            "launcher-output" to "launcher-output.log",
            "su-audit.log" to "su-audit.log",
            "su-audit.log.1" to "su-audit.1.log",
        )
        expected.keys.forEach { File(protected, it).writeText("diagnostic:$it\n") }

        BugreportDiagnostics.collect(protected, files, destination)

        assertEquals(expected.values.toSet() + "diagnostics-collection.log", destination.list()!!.toSet())
        expected.forEach { (source, name) ->
            assertEquals("diagnostic:$source\n", File(destination, name).readText())
            assertEquals("diagnostic:$source\n", File(protected, source).readText())
        }
    }

    @Test fun archivesAddedTracesWithRootKeysAndSuTokensRedactedAcrossFiles() {
        val protected = temporary.newFolder("private-protected")
        val files = temporary.newFolder("private-files")
        val destination = temporary.newFolder("private-report")
        val token = "12abcdef34abcdef"
        val key = "Ab9_".repeat(12)
        val original = linkedMapOf(
            "stage-marks" to "prepare:failed:JAILBREAK_OWNER_EXITED $token\n",
            "launcher-output" to "launcher-err: argument $key $token\n",
            "su-audit.log" to "{\"event\":\"exit\",\"exitCode\":126,\"detail\":\"$key\"}\n",
            "su-audit.log.1" to "rootKey=$key suToken=$token\n",
        )
        original.forEach { (name, text) -> File(protected, name).writeText(text) }
        File(files, "jailbreak").mkdir()
        File(files, "jailbreak/status.json").writeText("{\"suToken\":\"$token\"}")
        BugreportDiagnostics.collect(protected, files, destination)

        val report = BugreportArchive.pack(destination, File(temporary.root, "private.tar.gz"))
        val entries = unpack(report)

        assertEquals(setOf("stage-marks.log", "launcher-output.log", "su-audit.log",
            "su-audit.1.log", "jailbreak-status.json", "diagnostics-collection.log"), entries.keys)
        entries.values.forEach { text ->
            assertFalse(text.contains(key))
            assertFalse(text.contains(token))
        }
        assertTrue(entries.getValue("stage-marks.log").contains("JAILBREAK_OWNER_EXITED"))
        assertTrue(entries.getValue("su-audit.log").contains("\"exitCode\":126"))
        original.forEach { (name, text) -> assertEquals(text, File(protected, name).readText()) }
    }

    @Test fun missingEvidenceAndUnrelatedFilesDoNotEnterTheReport() {
        val protected = temporary.newFolder("empty-protected")
        val files = temporary.newFolder("empty-files")
        val destination = temporary.newFolder("empty-report")
        File(protected, "unrelated.txt").writeText("unrelated")
        File(files, "other.json").writeText("unrelated")

        BugreportDiagnostics.collect(protected, files, destination)

        assertEquals(setOf("diagnostics-collection.log"), destination.list()!!.toSet())
        assertTrue(File(destination, "diagnostics-collection.log").readLines()
            .any { it == "MISSING native-stage.log" })
    }

    @Test fun emptyEvidenceRetainsItsOwnCollectionStateAndProvenance() {
        val protected = temporary.newFolder("empty-log-protected")
        val files = temporary.newFolder("empty-log-files")
        val destination = temporary.newFolder("empty-log-report")
        File(protected, "native-stage.log").writeBytes(byteArrayOf())

        BugreportDiagnostics.collect(protected, files, destination)

        assertTrue(File(destination, "native-stage.log").isFile)
        assertEquals(0L, File(destination, "native-stage.log").length())
        val record = File(destination, "diagnostics-collection.log").readLines()
            .single { it.startsWith("EMPTY native-stage.log ") }
        assertTrue(record.contains("bytes=0 sourceBytesBefore=0 "))
        assertTrue(record.contains("bootScope=UNVERIFIED"))
    }

    @Test fun aDirectoryAtALogPathIsNotReportedAsMissing() {
        val protected = temporary.newFolder("directory-log-protected")
        val files = temporary.newFolder("directory-log-files")
        val destination = temporary.newFolder("directory-log-report")
        File(protected, "native-stage.log").mkdir()

        BugreportDiagnostics.collect(protected, files, destination)

        assertFalse(File(destination, "native-stage.log").exists())
        assertTrue(File(destination, "diagnostics-collection.log").readLines()
            .any { it == "NOT_REGULAR_FILE native-stage.log" })
    }

    @Test fun exportsFullNativePreparationAndWorkerLogsForBothProvidersAndModes() {
        val protected = temporary.newFolder("all-protected")
        val files = temporary.newFolder("all-files")
        val destination = temporary.newFolder("all-report")
        val expected = linkedMapOf<String, String>()
        for (method in listOf("dirtyfrag", "ghostlock")) for (backend in listOf("hook", "ksu")) {
            val prefix = "jailbreak/attempts/$method-$backend"
            expected["$prefix/request.json"] = """{"method":"$method","rootBackend":"$backend"}"""
            expected["$prefix/progress.jsonl"] = """{"step":"staged","message":"configuration ready"}""" + "\n"
            expected["$prefix/$method-native.log"] = "detail $method $backend\n".repeat(10_000) + "[+] final output\n"
            expected["$prefix/worker/root-worker.log"] = "[*] worker cleanup\n"
        }
        expected.forEach { (name, text) ->
            File(files, name).apply { parentFile!!.mkdirs(); writeText(text) }
        }
        BugreportDiagnostics.collect(protected, files, destination)
        val entries = unpack(BugreportArchive.pack(destination, File(temporary.root, "all.tar.gz")))
        expected.forEach { (name, text) -> assertEquals(name, text, entries[name]) }
    }


    @Test fun exportsExistingInstallerServiceFailureWithoutRootAndRedactsItsPrivateFields() {
        val protected = temporary.newFolder("service-protected")
        val files = temporary.newFolder("service-files")
        val destination = temporary.newFolder("service-report")
        val key = "Ab9_".repeat(12)
        val token = "12abcdef34abcdef"
        val privatePath = "/data/Abcd0123456789ef/init"
        val original = """{"source":"installer-shell","phase":"launch","reason":"INSTALLER_SERVICE_LAUNCH_FAILED","exitCode":-1,"output":"rootKey=$key suToken=$token $privatePath","stderr":"errno=1","detail":"ROOT_SERVICE_SOURCE_FAILED:IllegalStateException"}"""
        val source = File(files, "installer-service-failure.json").apply { writeText(original) }
        val modified = source.lastModified()

        BugreportDiagnostics.collect(protected, files, destination)

        assertEquals(original, File(destination, source.name).readText())
        assertEquals(original, source.readText())
        assertEquals(modified, source.lastModified())
        assertTrue(File(destination, "diagnostics-collection.log").readLines().any {
            it.startsWith("COPIED installer-service-failure.json ") && it.endsWith("bootScope=UNVERIFIED")
        })
        val entries = unpack(BugreportArchive.pack(destination, File(temporary.root, "service.tar.gz")))
        val exported = entries.getValue(source.name)
        val document = Json.parseToJsonElement(exported).jsonObject
        assertEquals(-1, document.getValue("exitCode").jsonPrimitive.int)
        assertEquals("errno=1", document.getValue("stderr").jsonPrimitive.content)
        assertFalse(exported.contains(key))
        assertFalse(exported.contains(token))
        assertFalse(exported.contains(privatePath))
        assertTrue(exported.contains("/data/<private>/init"))
        assertTrue(exported.contains("INSTALLER_SERVICE_LAUNCH_FAILED"))
        assertTrue(exported.contains("ROOT_SERVICE_SOURCE_FAILED:IllegalStateException"))
        assertTrue(exported.contains("\"exitCode\":-1"))
        assertTrue(exported.contains("errno=1"))
        assertEquals(original, source.readText())
    }

    @Test fun installerFailureRedactsAndroidSlashEscapesAfterJsonDecoding() {
        val original = """{"output":"\/data\/Abcd0123456789ef\/init","stderr":"errno=1","code":-19997}"""
        val exported = exportInstallerFailure(original).getValue("installer-service-failure.json")
        val document = Json.parseToJsonElement(exported).jsonObject
        assertEquals("/data/<private>/init", document.getValue("output").jsonPrimitive.content)
        assertEquals(-19997, document.getValue("code").jsonPrimitive.int)
        assertEquals("errno=1", document.getValue("stderr").jsonPrimitive.content)
        assertFalse(exported.contains("Abcd0123456789ef"))
    }

    @Test fun installerFailureDecodesUnicodeFieldsAndSharesDiscoveredSecretsAcrossFiles() {
        val key = "Ab9_".repeat(12)
        val token = "12abcdef34abcdef"
        fun unicode(value: String) = value.map { "\\u%04x".format(it.code) }.joinToString("")
        val original = """{"${unicode("rootKey")}":"${unicode(key)}","launch":{"${unicode("suToken")}":"${unicode(token)}"},"output":"${unicode("/data/Abcd0123456789ef/init")}"}"""
        val entries = exportInstallerFailure(original) { protected ->
            File(protected, "launcher-output").writeText("argv --credential $key $token\n")
        }
        val document = Json.parseToJsonElement(entries.getValue("installer-service-failure.json")).jsonObject
        assertEquals("<REDACTED-KEY>", document.getValue("rootKey").jsonPrimitive.content)
        assertEquals("<REDACTED-TOKEN>", document.getValue("launch").jsonObject.getValue("suToken").jsonPrimitive.content)
        assertEquals("/data/<private>/init", document.getValue("output").jsonPrimitive.content)
        assertEquals("argv --credential <REDACTED> <REDACTED>\n", entries.getValue("launcher-output.log"))
        entries.values.forEach { text ->
            assertFalse(text.contains(key))
            assertFalse(text.contains(token))
            assertFalse(text.contains("Abcd0123456789ef"))
        }
    }

    @Test fun installerFailurePreservesStructuredReceiptsAndRedactsNestedAndNumericCredentials() {
        val key = "Ab9_".repeat(12)
        val token = "12abcdef34abcdef"
        val original = JSONObject()
            .put("exitCode", -1)
            .put("output", "中文🙂 \"quoted\" \\path\r\nrootKey=$key suToken=$token")
            .put("launch", JSONObject().put("code", -19997).put("errno", 1)
                .put("started", false).put("pending", JSONObject.NULL)
                .put("root-key", key).put("su_token", 1234567890123456L))
            .put("events", JSONArray().put("rootKey=$key")
                .put(JSONObject().put("token", token)).put(true).put(JSONObject.NULL))
            .toString()
        val exported = exportInstallerFailure(original).getValue("installer-service-failure.json")
        val document = Json.parseToJsonElement(exported).jsonObject
        assertEquals(-1, document.getValue("exitCode").jsonPrimitive.int)
        assertEquals("中文🙂 \"quoted\" \\path\r\nrootKey=\"<REDACTED-KEY>\" suToken=\"<REDACTED-TOKEN>\"",
            document.getValue("output").jsonPrimitive.content)
        val launch = document.getValue("launch").jsonObject
        assertEquals(-19997, launch.getValue("code").jsonPrimitive.int)
        assertEquals(1, launch.getValue("errno").jsonPrimitive.int)
        assertFalse(launch.getValue("started").jsonPrimitive.boolean)
        assertEquals(JsonNull, launch.getValue("pending"))
        assertEquals("<REDACTED-KEY>", launch.getValue("root-key").jsonPrimitive.content)
        assertEquals("<REDACTED-TOKEN>", launch.getValue("su_token").jsonPrimitive.content)
        val events = document.getValue("events").jsonArray
        assertEquals("rootKey=\"<REDACTED-KEY>\"", events[0].jsonPrimitive.content)
        assertEquals("<REDACTED-TOKEN>", events[1].jsonObject.getValue("token").jsonPrimitive.content)
        assertTrue(events[2].jsonPrimitive.boolean)
        assertEquals(JsonNull, events[3])
        assertFalse(exported.contains(key))
        assertFalse(exported.contains(token))
        assertFalse(exported.contains("1234567890123456"))
    }

    @Test fun malformedInstallerFailureExportsOnlyAnExplicitRedactionMarker() {
        val key = "Ab9_".repeat(12)
        val token = "12abcdef34abcdef"
        val malformed = listOf("", """{"output":"rootKey=$key \/data\/Abcd0123456789ef\/init""",
            """{"output":"$token"} trailing-sensitive-payload""", "undefined", "NaN", "Infinity",
            """{"output":unquoted}""", """{"code":NaN}""", """{"code":01}""",
            """{"code":1.}""", """{"code":+1}""", "{\"output\":\"line\nrootKey=$key\"}")
        malformed.forEach { original ->
            val exported = exportInstallerFailure(original).getValue("installer-service-failure.json")
            val expected = """{"bugreportRedactionError":"INVALID_INSTALLER_SERVICE_FAILURE_JSON"}"""
            assertEquals(Json.parseToJsonElement(expected), Json.parseToJsonElement(exported))
            assertFalse(exported.contains(key))
            assertFalse(exported.contains(token))
            assertFalse(exported.contains("Abcd0123456789ef"))
            assertFalse(exported.contains("trailing-sensitive-payload"))
        }
    }

    @Test fun unrelatedJsonAndTextRetainTheirExistingFormattingAndRedaction() {
        val directory = temporary.newFolder()
        val key = "Abc9".repeat(12)
        val json = "{\r\n  \"code\": -19997, \"errno\": 1, \"note\": \"中文🙂\"\r\n}\r\n"
        val line = "原始\r\nrootKey=$key /data/Abcd0123456789ef/init\r\nend"
        File(directory, "unrelated.json").writeText(json)
        File(directory, "installer-service-failure.jsonl").writeText(json)
        File(directory, "native-stage.log").writeText(line)
        val entries = unpack(BugreportArchive.pack(directory, File(temporary.newFolder(), "report.tar.gz")))
        assertEquals(json, entries.getValue("unrelated.json"))
        assertEquals(json, entries.getValue("installer-service-failure.jsonl"))
        assertEquals(BugreportArchive.redact(line), entries.getValue("native-stage.log"))
        assertEquals(line, File(directory, "native-stage.log").readText())
    }

    private fun exportInstallerFailure(original: String, prepare: (File) -> Unit = {}): Map<String, String> {
        val protected = temporary.newFolder()
        val files = temporary.newFolder()
        val destination = temporary.newFolder()
        val source = File(files, "installer-service-failure.json").apply { writeText(original) }
        val sourceBytes = source.readBytes()
        val modified = source.lastModified()
        prepare(protected)
        BugreportDiagnostics.collect(protected, files, destination)
        val staged = File(destination, source.name)
        assertArrayEquals(sourceBytes, staged.readBytes())
        val stagedModified = staged.lastModified()
        val result = unpack(BugreportArchive.pack(destination, File(temporary.newFolder(), "report.tar.gz")))
        assertArrayEquals(sourceBytes, source.readBytes())
        assertEquals(modified, source.lastModified())
        assertArrayEquals(sourceBytes, staged.readBytes())
        assertEquals(stagedModified, staged.lastModified())
        return result
    }

    private fun unpack(report: File): Map<String, String> {
        val entries = linkedMapOf<String, String>()
        GZIPInputStream(report.inputStream()).use { gzip ->
            TarArchiveInputStream(gzip).use { tar ->
                while (true) {
                    val entry = tar.nextEntry ?: break
                    entries[entry.name] = tar.readBytes().toString(Charsets.UTF_8)
                }
            }
        }
        return entries
    }
}
