package com.gravbox.mobile.service

import android.app.Notification
import android.service.notification.NotificationListenerService
import android.service.notification.StatusBarNotification
import com.gravbox.mobile.GravBoxApp
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import org.json.JSONArray
import org.json.JSONObject

data class CapturedNotification(
    val key: String,
    val packageName: String,
    val title: String,
    val text: String,
    val subText: String,
    val postTimeMs: Long,
    val isOngoing: Boolean,
) {
    fun toJson(): JSONObject = JSONObject().apply {
        put("key", key)
        put("package", packageName)
        put("title", title)
        put("text", text)
        if (subText.isNotEmpty()) put("sub_text", subText)
        put("post_time", postTimeMs)
        put("ongoing", isOngoing)
    }
}

class GravBoxNotificationService : NotificationListenerService() {

    override fun onListenerConnected() {
        super.onListenerConnected()
        _isConnected.value = true
        runCatching {
            val active = activeNotifications ?: return@runCatching
            for (sbn in active) {
                captureIfAllowed(sbn)
            }
        }
    }

    override fun onListenerDisconnected() {
        super.onListenerDisconnected()
        _isConnected.value = false
    }

    override fun onNotificationPosted(sbn: StatusBarNotification?) {
        if (sbn == null) return
        captureIfAllowed(sbn)
    }

    private fun captureIfAllowed(sbn: StatusBarNotification) {
        if (sbn.packageName == packageName) return
        val extras = sbn.notification?.extras ?: return
        val title = extras.getCharSequence(Notification.EXTRA_TITLE)?.toString()?.trim().orEmpty()
        val text = (
            extras.getCharSequence(Notification.EXTRA_BIG_TEXT)
                ?: extras.getCharSequence(Notification.EXTRA_TEXT)
            )?.toString()?.trim().orEmpty()
        val subText = extras.getCharSequence(Notification.EXTRA_SUB_TEXT)?.toString()?.trim().orEmpty()

        if (title.isEmpty() && text.isEmpty()) return

        val item = CapturedNotification(
            key = sbn.key.orEmpty(),
            packageName = sbn.packageName.orEmpty(),
            title = title.take(160),
            text = text.take(400),
            subText = subText.take(120),
            postTimeMs = sbn.postTime,
            isOngoing = sbn.isOngoing,
        )
        pushToBuffer(item)
    }

    companion object {
        const val MAX_BUFFER_SIZE = 50

        private val bufferLock = Any()
        private val ringBuffer = ArrayDeque<CapturedNotification>(MAX_BUFFER_SIZE)

        private val _isConnected = MutableStateFlow(false)
        val isConnectedFlow: StateFlow<Boolean> = _isConnected.asStateFlow()

        private fun pushToBuffer(item: CapturedNotification) {
            synchronized(bufferLock) {
                if (ringBuffer.size >= MAX_BUFFER_SIZE) {
                    ringBuffer.removeFirst()
                }
                ringBuffer.addLast(item)
            }
        }

        /**
         * Defense-in-depth: only returns buffered notifications when `permissions.notify == true`
         * and device is not paused.
         */
        fun readRecentNotifications(limit: Int = 20): JSONArray? {
            if (GravBoxApp.isInitialized) {
                val cfg = GravBoxApp.instance.configStore.current
                if (cfg.paused || !cfg.permissions.notify) {
                    return null
                }
            }
            val safeLimit = limit.coerceIn(1, MAX_BUFFER_SIZE)
            val snapshot = synchronized(bufferLock) {
                ringBuffer.toList().asReversed().take(safeLimit)
            }
            return JSONArray().apply {
                for (n in snapshot) {
                    put(n.toJson())
                }
            }
        }

        fun bufferedCount(): Int = synchronized(bufferLock) { ringBuffer.size }

        fun clearBuffer() {
            synchronized(bufferLock) {
                ringBuffer.clear()
            }
        }
    }
}
