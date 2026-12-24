package com.gravbox.mobile.data

import android.content.Context
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import org.json.JSONObject
import java.io.File
import java.util.concurrent.atomic.AtomicLong

enum class AuditStatus {
    ALLOWED,
    BLOCKED,
    FAILED,
    INFO,
}

data class AuditEntry(
    val id: Long,
    val timestampMs: Long,
    val action: String,
    val summary: String,
    val status: AuditStatus,
    val code: Int,
    val durationMs: Long,
    val detail: String,
) {
    fun toJsonLine(): String = JSONObject().apply {
        put("id", id)
        put("ts", timestampMs)
        put("action", action)
        put("summary", summary)
        put("status", status.name)
        put("code", code)
        put("duration_ms", durationMs)
        put("detail", detail)
    }.toString()

    companion object {
        fun fromJsonLine(line: String): AuditEntry? {
            return try {
                val obj = JSONObject(line)
                val statusName = obj.optString("status", AuditStatus.INFO.name)
                val parsedStatus = AuditStatus.entries.firstOrNull { it.name == statusName }
                    ?: AuditStatus.INFO
                AuditEntry(
                    id = obj.optLong("id", 0L),
                    timestampMs = obj.optLong("ts", 0L),
                    action = obj.optString("action", ""),
                    summary = obj.optString("summary", ""),
                    status = parsedStatus,
                    code = obj.optInt("code", 0),
                    durationMs = obj.optLong("duration_ms", 0L),
                    detail = obj.optString("detail", ""),
                )
            } catch (_: Exception) {
                null
            }
        }
    }
}

/**
 * Thread-safe local audit log ring buffer (capped at [MAX_ENTRIES]) backed by an app-private
 * JSONL file. Never records tokens or raw password contents.
 */
class AuditStore(context: Context) {
    private val file = File(context.applicationContext.filesDir, FILE_NAME)
    private val lock = Any()
    private val idCounter = AtomicLong(0L)
    private val ring = ArrayDeque<AuditEntry>(MAX_ENTRIES)

    private val _entries = MutableStateFlow<List<AuditEntry>>(emptyList())
    val entries: StateFlow<List<AuditEntry>> = _entries.asStateFlow()

    init {
        loadExisting()
    }

    fun record(
        action: String,
        summary: String,
        status: AuditStatus,
        code: Int = 200,
        durationMs: Long = 0L,
        detail: String = "",
    ): AuditEntry {
        val entry = AuditEntry(
            id = idCounter.incrementAndGet(),
            timestampMs = System.currentTimeMillis(),
            action = action,
            summary = summary.take(120),
            status = status,
            code = code,
            durationMs = durationMs.coerceAtLeast(0L),
            detail = detail.take(240),
        )
        synchronized(lock) {
            if (ring.size >= MAX_ENTRIES) {
                ring.removeFirst()
            }
            ring.addLast(entry)
            persistLocked()
            _entries.value = ring.toList().asReversed()
        }
        return entry
    }

    fun clear() {
        synchronized(lock) {
            ring.clear()
            runCatching {
                if (file.exists()) {
                    file.writeText("")
                }
            }
            _entries.value = emptyList()
        }
    }

    private fun loadExisting() {
        synchronized(lock) {
            if (!file.exists()) return
            var maxId = 0L
            runCatching {
                file.forEachLine { line ->
                    val trimmed = line.trim()
                    if (trimmed.isNotEmpty()) {
                        val parsed = AuditEntry.fromJsonLine(trimmed)
                        if (parsed != null) {
                            if (ring.size >= MAX_ENTRIES) {
                                ring.removeFirst()
                            }
                            ring.addLast(parsed)
                            if (parsed.id > maxId) maxId = parsed.id
                        }
                    }
                }
            }
            idCounter.set(maxId)
            _entries.value = ring.toList().asReversed()
        }
    }

    private fun persistLocked() {
        runCatching {
            val content = buildString {
                for (entry in ring) {
                    append(entry.toJsonLine())
                    append('\n')
                }
            }
            file.writeText(content)
        }
    }

    companion object {
        const val MAX_ENTRIES = 500
        private const val FILE_NAME = "gravbox_audit_log.jsonl"
    }
}
