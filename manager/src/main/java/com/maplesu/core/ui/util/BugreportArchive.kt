package com.maplesu.core.ui.util

import kotlinx.serialization.SerializationException
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import org.apache.commons.compress.archivers.tar.TarArchiveEntry
import org.apache.commons.compress.archivers.tar.TarArchiveInputStream
import org.apache.commons.compress.archivers.tar.TarArchiveOutputStream
import java.io.File
import java.io.FilterInputStream
import java.io.IOException
import java.io.InputStream
import java.io.OutputStream
import java.util.zip.GZIPInputStream
import java.util.zip.GZIPOutputStream
import java.util.zip.ZipEntry
import java.util.zip.ZipInputStream
import java.util.zip.ZipOutputStream
import java.nio.file.Files

/** Packing and publishing use the app UID, including when no privileged channel is available. */
internal object BugreportArchive {
    private val textExtensions = setOf("txt", "log", "json", "jsonl", "xml", "prop", "csv", "tsv", "md", "yaml", "yml")
    private val keyField = Regex("""(?i)(?<![A-Za-z0-9_])(["']?(?:root[-_ ]?key|ultra[-_ ]?key|key)["']?\s*[:=]\s*)(["']?)([A-Za-z0-9_-]{48})(?![A-Za-z0-9_-])""")
    private val tokenField = Regex("""(?i)(?<![A-Za-z0-9_])(["']?(?:su[-_]?token|token)["']?\s*[:=]\s*)(["']?)((?:0x)?[0-9a-f]{16,128})(?![A-Za-z0-9_-])""")
    private val keyLike = Regex("(?<![A-Za-z0-9])[A-Za-z0-9]{48}(?![A-Za-z0-9])")
    private val privateSdkDirectory = Regex("""/data/[A-Za-z0-9]{16,17}(?=/|\s|["']|$)""")
    private val secretFields = listOf(keyField to "<REDACTED-KEY>", tokenField to "<REDACTED-TOKEN>")
    private val jsonLiteral = Regex("""(?:null|true|false|-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?)""")

    fun <T> withStagingDirectory(cache: File, collect: (File) -> T): T {
        val directory = Files.createTempDirectory(cache.toPath(), "bugreport-").toFile()
        try { return collect(directory) } finally { directory.deleteRecursively() }
    }

    /** Root writes into existing app-owned inodes, so the app can read every collected file. */
    fun prepareCollectionFiles(files: Collection<File>) {
        files.forEach { file -> check(file.createNewFile()) { "BUGREPORT_STAGING_FILE_EXISTS" } }
    }

    fun redact(text: String, knownSecrets: Collection<String> = emptyList()): String = redactor(knownSecrets)(text)

    private fun redactor(knownSecrets: Collection<String>): (String) -> String {
        val known = knownSecrets.filter { it.length >= 16 }.distinct().map {
            Regex("(?<![A-Za-z0-9_-])${Regex.escape(it)}(?![A-Za-z0-9_-])")
        }
        return { text ->
            var safe = text
            for ((pattern, marker) in secretFields) {
                safe = pattern.replace(safe) { match ->
                    val quote = match.groupValues[2]
                    match.groupValues[1] + if (quote.isEmpty()) "\"$marker\"" else quote + marker
                }
            }
            known.forEach { safe = safe.replace(it, "<REDACTED>") }
            safe = keyLike.replace(safe, "<REDACTED-KEY>")
            privateSdkDirectory.replace(safe, "/data/<private>")
        }
    }

    private fun readInstallerFailure(file: File): JsonElement? {
        val text = file.readText()
        var inString = false
        var escaped = false
        for (char in text) {
            if (char < ' ' && (inString || char !in "\t\r\n")) return null
            if (escaped) escaped = false
            else if (inString && char == '\\') escaped = true
            else if (char == '"') inString = !inString
        }
        // The DOM parser also accepts bare words and non-JSON number forms.
        return try { Json.parseToJsonElement(text).takeIf(::hasJsonLiterals) }
            catch (_: SerializationException) { null }
    }

    private fun hasJsonLiterals(value: JsonElement): Boolean = when (value) {
        is JsonObject -> value.values.all(::hasJsonLiterals)
        is JsonArray -> value.all(::hasJsonLiterals)
        is JsonPrimitive -> value.isString || jsonLiteral.matches(value.content)
    }

    private fun collectSecrets(text: String, secrets: MutableSet<String>) {
        secretFields.forEach { (pattern, _) ->
            pattern.findAll(text).forEach { secrets += it.groupValues[3] }
        }
    }

    private fun collectJsonSecrets(value: JsonElement, secrets: MutableSet<String>, name: String? = null) {
        when (value) {
            is JsonObject -> value.forEach { (field, child) -> collectJsonSecrets(child, secrets, field) }
            is JsonArray -> value.forEach { collectJsonSecrets(it, secrets) }
            is JsonPrimitive -> {
                collectSecrets(value.content, secrets)
                if (name != null) collectSecrets("$name=${value.content}", secrets)
            }
        }
    }

    private fun redactJson(value: JsonElement, redact: (String) -> String, name: String? = null): JsonElement = when (value) {
        is JsonObject -> JsonObject(value.map { (field, child) ->
            redact(field) to redactJson(child, redact, field)
        }.toMap())
        is JsonArray -> JsonArray(value.map { redactJson(it, redact) })
        is JsonPrimitive -> {
            val marker = name?.let { field ->
                secretFields.firstOrNull { (pattern, _) -> pattern.matches("$field=${value.content}") }?.second
            }
            when {
                marker != null -> JsonPrimitive(marker)
                value.isString -> JsonPrimitive(redact(value.content))
                else -> value
            }
        }
    }

    fun pack(directory: File, destination: File, knownSecrets: Collection<String> = emptyList()): File {
        require(directory.isDirectory) { "BUGREPORT_DIRECTORY_MISSING" }
        val files = directory.walkTopDown().filter { it.isFile }.sortedBy { it.path }.toList()
        val secrets = knownSecrets.toMutableSet()
        // Discover labelled values before packing, including values repeated in process argv.
        files.filter { it.extension.lowercase() in textExtensions }.forEach { file ->
            file.useLines { lines -> lines.forEach { line ->
                collectSecrets(line, secrets)
            } }
            if (file.name == "installer-service-failure.json") {
                readInstallerFailure(file)?.let { collectJsonSecrets(it, secrets) }
            }
        }
        val redact = redactor(secrets)
        val temporary = File.createTempFile(".bugreport-", ".tmp", destination.parentFile)
        try {
            GZIPOutputStream(temporary.outputStream().buffered()).use { gzip ->
                TarArchiveOutputStream(gzip, "UTF-8").use { tar ->
                    tar.setLongFileMode(TarArchiveOutputStream.LONGFILE_POSIX)
                    files.forEach { file ->
                        // Nested archives (tombstones.tar.gz, dropbox.tar.gz, ...)
                        // are repacked with their text entries redacted; packing
                        // them verbatim would bypass redaction entirely.
                        val copy = if (file.extension.lowercase() in textExtensions ||
                            isArchive(file.name)) {
                            File.createTempFile(".redacted-", ".tmp", destination.parentFile)
                        } else null
                        try {
                            if (copy != null) writeSanitized(file, copy, redact, depth = 0)
                            val source = copy ?: file
                            val entry = TarArchiveEntry(source, file.relativeTo(directory).invariantSeparatorsPath)
                            tar.putArchiveEntry(entry)
                            source.inputStream().use { it.copyTo(tar) }
                            tar.closeArchiveEntry()
                        } finally { copy?.delete() }
                    }
                    tar.finish()
                }
            }
            if (temporary.length() == 0L || !temporary.renameTo(destination)) {
                throw IOException("BUGREPORT_PUBLISH_FAILED")
            }
            return destination
        } finally {
            temporary.delete()
        }
    }

    private fun writeRedacted(source: File, destination: File, redact: (String) -> String) {
        if (source.name == "installer-service-failure.json") {
            // Decode escaped paths first, then let the serializer escape replacements inside strings.
            val value = readInstallerFailure(source)
            destination.writeText(if (value != null) redactJson(value, redact).toString()
                else """{"bugreportRedactionError":"INVALID_INSTALLER_SERVICE_FAILURE_JSON"}""")
            return
        }
        source.inputStream().use { input ->
            destination.outputStream().use { output -> redactStream(input, output, redact) }
        }
    }

    // Does not close either stream: callers may be mid-archive (tar/zip entry),
    // where closing the entry stream would end the whole archive read.
    private fun redactStream(input: InputStream, output: OutputStream, redact: (String) -> String) {
        val reader = input.bufferedReader()
        val writer = output.bufferedWriter()
        run {
            val buffer = CharArray(8192)
            val line = StringBuilder()
            while (true) {
                val count = reader.read(buffer)
                if (count < 0) break
                for (index in 0 until count) {
                    line.append(buffer[index])
                    if (buffer[index] == '\n') {
                        writer.write(redact(line.toString()))
                        line.setLength(0)
                    }
                }
            }
            if (line.isNotEmpty()) writer.write(redact(line.toString()))
            writer.flush()
        }
    }

    private fun isArchive(name: String): Boolean {
        val lower = name.lowercase()
        return lower.endsWith(".tar.gz") || lower.endsWith(".tgz") ||
            lower.endsWith(".tar") || lower.endsWith(".zip") || lower.endsWith(".gz")
    }

    /**
     * Entry/decompressed-byte budget for one top-level archive, shared with
     * every nested archive so recursion cannot reset the limits. Bytes are
     * charged as they are read, before they reach a spool file or the
     * redactor, so an oversized attachment is rejected while streaming
     * instead of after it has been staged.
     */
    private class ArchiveBudget {
        private var entries = 0
        private var bytes = 0L

        fun countEntry() {
            entries++
            if (entries > 10000) throw IOException("BUGREPORT_NESTED_ARCHIVE_TOO_LARGE")
        }

        fun counting(input: InputStream): InputStream = object : FilterInputStream(input) {
            override fun read(): Int {
                val value = super.read()
                if (value >= 0) addBytes(1)
                return value
            }

            override fun read(buffer: ByteArray, offset: Int, length: Int): Int {
                val count = super.read(buffer, offset, length)
                if (count > 0) addBytes(count)
                return count
            }
        }

        private fun addBytes(count: Int) {
            bytes += count
            if (bytes > 256L * 1024 * 1024) {
                throw IOException("BUGREPORT_NESTED_ARCHIVE_TOO_LARGE")
            }
        }
    }

    /** Discard an entry's data through the budget instead of letting nextEntry skip it uncounted. */
    private fun drain(input: InputStream) {
        val buffer = ByteArray(8192)
        while (input.read(buffer) >= 0) Unit
    }

    /**
     * True when the spooled content is valid UTF-8 text without control
     * characters (tab/CR/LF/FF and ESC for ANSI-coloured logs aside), i.e.
     * content redactStream can round-trip without altering bytes.
     */
    private fun isTextLike(file: File): Boolean {
        file.inputStream().use { input ->
            val buffer = ByteArray(8192)
            var remaining = 0
            var codePoint = 0
            var minCodePoint = 0
            while (true) {
                val count = input.read(buffer)
                if (count < 0) break
                for (index in 0 until count) {
                    val byte = buffer[index].toInt() and 0xFF
                    if (remaining > 0) {
                        if (byte !in 0x80..0xBF) return false
                        codePoint = (codePoint shl 6) or (byte and 0x3F)
                        remaining--
                        if (remaining == 0 && (codePoint < minCodePoint ||
                                codePoint > 0x10FFFF || codePoint in 0xD800..0xDFFF)) {
                            return false
                        }
                        continue
                    }
                    when {
                        byte < 0x80 -> {
                            val char = byte.toChar()
                            if ((char < ' ' && char !in "\t\r\n\u000C\u001B") ||
                                char == '\u007F') return false
                        }
                        byte in 0xC2..0xDF -> {
                            remaining = 1; codePoint = byte and 0x1F; minCodePoint = 0x80
                        }
                        byte in 0xE0..0xEF -> {
                            remaining = 2; codePoint = byte and 0x0F; minCodePoint = 0x800
                        }
                        byte in 0xF0..0xF4 -> {
                            remaining = 3; codePoint = byte and 0x07; minCodePoint = 0x10000
                        }
                        else -> return false
                    }
                }
            }
            return remaining == 0
        }
    }

    private fun writeSanitized(
        source: File,
        destination: File,
        redact: (String) -> String,
        depth: Int,
        name: String = source.name,
        budget: ArchiveBudget = ArchiveBudget(),
    ) {
        if (!isArchive(name)) {
            writeRedacted(source, destination, redact)
            return
        }
        try {
            sanitizeArchive(source, destination, redact, depth, name, budget)
        } catch (_: Exception) {
            // Fail closed: an archive we cannot inspect is replaced, never
            // packed verbatim with whatever secrets it may contain.
            destination.writeText("bugreportRedactionError: UNREADABLE_NESTED_ARCHIVE\n")
        }
    }

    /** Spool one archive entry to a temp file with redaction applied as needed. */
    private fun sanitizeEntry(
        name: String,
        input: InputStream,
        directory: File?,
        redact: (String) -> String,
        depth: Int,
        budget: ArchiveBudget,
    ): File {
        val spooled = File.createTempFile(".entry-", ".tmp", directory)
        try {
            // Every read from the entry stream is charged to the budget as
            // it happens: raw spooling, text redaction and binary copies
            // alike stop at the limit instead of staging first.
            val counted = budget.counting(input)
            when {
                isArchive(name) && depth < 2 -> {
                    val raw = File.createTempFile(".entry-raw-", ".tmp", directory)
                    try {
                        raw.outputStream().use { counted.copyTo(it) }
                        writeSanitized(raw, spooled, redact, depth + 1, name, budget)
                    } finally { raw.delete() }
                }
                isArchive(name) -> {
                    // Too deeply nested to inspect: fail closed with a
                    // marker instead of packing the archive verbatim.
                    drain(counted)
                    spooled.writeText("bugreportRedactionError: NESTED_ARCHIVE_TOO_DEEP\n")
                }
                name.substringAfterLast('.', "").lowercase() in textExtensions ->
                    spooled.outputStream().use { redactStream(counted, it, redact) }
                else -> spooled.outputStream().use { counted.copyTo(it) }
            }
            return spooled
        } catch (error: Exception) {
            spooled.delete()
            throw error
        }
    }

    private fun sanitizeArchive(
        source: File,
        destination: File,
        redact: (String) -> String,
        depth: Int,
        name: String,
        budget: ArchiveBudget,
    ) {
        val lower = name.lowercase()
        val directory = destination.parentFile
        when {
            lower.endsWith(".zip") -> {
                // Raw streams are owned by their own use scopes before any
                // wrapper is constructed, so a failing wrapper constructor
                // cannot leak them.
                source.inputStream().buffered().use { rawInput ->
                    ZipInputStream(rawInput).use { zip ->
                        destination.outputStream().buffered().use { rawOutput ->
                            ZipOutputStream(rawOutput).use { out ->
                                var entry = zip.nextEntry
                                while (entry != null) {
                                    // Count every entry, directories included,
                                    // before processing it.
                                    budget.countEntry()
                                    if (entry.isDirectory) {
                                        drain(budget.counting(zip))
                                        out.putNextEntry(ZipEntry(entry.name))
                                        out.closeEntry()
                                    } else {
                                        val spooled = sanitizeEntry(
                                            entry.name, zip, directory, redact, depth, budget)
                                        try {
                                            out.putNextEntry(ZipEntry(entry.name))
                                            spooled.inputStream().use { it.copyTo(out) }
                                            out.closeEntry()
                                        } finally { spooled.delete() }
                                    }
                                    entry = zip.nextEntry
                                }
                            }
                        }
                    }
                }
            }
            lower.endsWith(".tar") || lower.endsWith(".tar.gz") || lower.endsWith(".tgz") -> {
                val gzipped = !lower.endsWith(".tar")
                source.inputStream().buffered().use { rawInput ->
                    val input = if (gzipped) GZIPInputStream(rawInput) else rawInput
                    input.use { stream ->
                        TarArchiveInputStream(stream).use { tar ->
                            destination.outputStream().buffered().use { rawOutput ->
                                val output = if (gzipped) GZIPOutputStream(rawOutput) else rawOutput
                                output.use { outStream ->
                                    TarArchiveOutputStream(outStream, "UTF-8").use { out ->
                                        out.setLongFileMode(
                                            TarArchiveOutputStream.LONGFILE_POSIX)
                                        var entry = tar.nextEntry
                                        while (entry != null) {
                                            budget.countEntry()
                                            when {
                                                entry.isDirectory -> {
                                                    drain(budget.counting(tar))
                                                    val copy = TarArchiveEntry(entry.name)
                                                    copy.mode = entry.mode
                                                    out.putArchiveEntry(copy)
                                                    out.closeArchiveEntry()
                                                }
                                                entry.isFile -> {
                                                    val spooled = sanitizeEntry(
                                                        entry.name, tar, directory,
                                                        redact, depth, budget)
                                                    try {
                                                        val copy = TarArchiveEntry(entry.name)
                                                        copy.mode = entry.mode
                                                        copy.size = spooled.length()
                                                        out.putArchiveEntry(copy)
                                                        spooled.inputStream().use {
                                                            it.copyTo(out)
                                                        }
                                                        out.closeArchiveEntry()
                                                    } finally { spooled.delete() }
                                                }
                                                // Links and other types are not
                                                // repacked, but their data is
                                                // still charged to the budget.
                                                else -> drain(budget.counting(tar))
                                            }
                                            entry = tar.nextEntry
                                        }
                                        out.finish()
                                    }
                                }
                            }
                        }
                    }
                }
            }
            else -> { // single-file .gz, e.g. defconfig.gz or foo.log.gz
                budget.countEntry()
                // GZIPInputStream does not expose the header's original
                // file name, so the member name is the outer name minus
                // ".gz"; its type decides how the content is treated.
                val innerName = name.dropLast(3)
                val decompressed = File.createTempFile(".entry-", ".tmp", directory)
                try {
                    source.inputStream().buffered().use { rawInput ->
                        GZIPInputStream(rawInput).use { input ->
                            decompressed.outputStream().use { output ->
                                budget.counting(input).copyTo(output)
                            }
                        }
                    }
                    val processed = File.createTempFile(".entry-", ".tmp", directory)
                    try {
                        val innerExtension =
                            innerName.substringAfterLast('.', "").lowercase()
                        when {
                            isArchive(innerName) && depth < 2 -> writeSanitized(
                                decompressed, processed, redact, depth + 1, innerName, budget)
                            isArchive(innerName) -> processed.writeText(
                                "bugreportRedactionError: NESTED_ARCHIVE_TOO_DEEP\n")
                            // Text content (declared or not, e.g. the
                            // extensionless defconfig) is redacted; valid
                            // UTF-8 round-trips through redactStream
                            // byte-identically apart from the redactions.
                            isTextLike(decompressed) ->
                                decompressed.inputStream().use { input ->
                                    processed.outputStream().use { output ->
                                        redactStream(input, output, redact)
                                    }
                                }
                            // Named binary content is preserved verbatim,
                            // as binary entries inside ZIP/TAR already are,
                            // instead of being silently corrupted by a
                            // text decode.
                            innerExtension.isNotEmpty() &&
                                innerExtension !in textExtensions ->
                                decompressed.inputStream().use { input ->
                                    processed.outputStream().use { output ->
                                        input.copyTo(output)
                                    }
                                }
                            // Extensionless or text-named binary content
                            // cannot be classified safely: explicit
                            // marker rather than altered or leaked bytes.
                            else -> processed.writeText(
                                "bugreportRedactionError: UNSUPPORTED_GZIP_CONTENT\n")
                        }
                        destination.outputStream().buffered().use { rawOutput ->
                            GZIPOutputStream(rawOutput).use { output ->
                                processed.inputStream().use { it.copyTo(output) }
                            }
                        }
                    } finally { processed.delete() }
                } finally { decompressed.delete() }
            }
        }
    }

    fun copy(archive: File, openOutput: () -> OutputStream?): Long {
        if (!archive.isFile || archive.length() == 0L) throw IOException("BUGREPORT_ARCHIVE_MISSING")
        val size = archive.length()
        val output = openOutput() ?: throw IOException("BUGREPORT_DESTINATION_UNAVAILABLE")
        val copied = output.use { target -> archive.inputStream().use { it.copyTo(target) } }
        if (copied != size) throw IOException("BUGREPORT_COPY_INCOMPLETE")
        return copied
    }
}
