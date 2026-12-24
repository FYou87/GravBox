package com.gravbox.mobile.service

import android.Manifest
import android.annotation.SuppressLint
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.ClipData
import android.content.ClipboardManager
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.content.pm.PackageManager
import android.content.pm.ServiceInfo
import android.location.Location
import android.location.LocationManager
import android.media.AudioManager
import android.net.Uri
import android.os.BatteryManager
import android.os.Build
import android.os.CancellationSignal
import android.os.IBinder
import android.provider.Telephony
import android.view.WindowManager
import androidx.annotation.RequiresApi
import androidx.core.app.NotificationCompat
import androidx.core.app.ServiceCompat
import androidx.core.content.ContextCompat
import com.gravbox.mobile.GravBoxApp
import com.gravbox.mobile.MainActivity
import com.gravbox.mobile.R
import com.gravbox.mobile.data.AuditStatus
import com.gravbox.mobile.data.NodeConfig
import com.gravbox.mobile.protocol.AppLauncherMatcher
import com.gravbox.mobile.protocol.CommandGateResult
import com.gravbox.mobile.protocol.GravBoxProtocol
import com.gravbox.mobile.protocol.LaunchableAppInfo
import com.gravbox.mobile.protocol.ServerMessage
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.collectLatest
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlinx.coroutines.withContext
import kotlinx.coroutines.withTimeoutOrNull
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.Response
import okhttp3.WebSocket
import okhttp3.WebSocketListener
import org.json.JSONArray
import org.json.JSONObject
import java.util.Locale
import java.util.concurrent.TimeUnit
import kotlin.coroutines.resume

enum class ConnectionState {
    DISCONNECTED,
    PAIRING,
    CONNECTING,
    CONNECTED,
    REVOKED,
    ERROR,
}

data class NodeRuntimeStatus(
    val connectionState: ConnectionState = ConnectionState.DISCONNECTED,
    val lastError: String = "",
    val lastPongTs: Long = 0L,
    val serviceRunning: Boolean = false,
)

class GravBoxNodeService : Service() {

    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)

    private val okHttpClient: OkHttpClient by lazy {
        OkHttpClient.Builder()
            .connectTimeout(15, TimeUnit.SECONDS)
            .readTimeout(0, TimeUnit.MILLISECONDS)
            .pingInterval(30, TimeUnit.SECONDS)
            .build()
    }

    @Volatile
    private var activeWebSocket: WebSocket? = null

    @Volatile
    private var isAuthenticated: Boolean = false

    @Volatile
    private var manualDisconnect: Boolean = false

    private var heartbeatJob: Job? = null
    private var reconnectJob: Job? = null
    private var configObserverJob: Job? = null
    private var backoffMs: Long = INITIAL_BACKOFF_MS

    private val configStore get() = GravBoxApp.instance.configStore
    private val auditStore get() = GravBoxApp.instance.auditStore

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onCreate() {
        super.onCreate()
        serviceInstance = this
        ensureNotificationChannel()
        startForegroundInternal()
        _runtimeStatus.value = _runtimeStatus.value.copy(serviceRunning = true)

        configObserverJob = scope.launch {
            var lastPaused: Boolean? = null
            var lastPerms = configStore.current.permissions
            configStore.config.collectLatest { cfg ->
                val changed = (lastPaused != null && lastPaused != cfg.paused) || lastPerms != cfg.permissions
                lastPaused = cfg.paused
                lastPerms = cfg.permissions
                updateNotification()
                if (changed && isAuthenticated) {
                    sendStatusUpdateNow()
                }
            }
        }
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        startForegroundInternal()

        when (intent?.action) {
            ACTION_TOGGLE_PAUSE -> {
                val nextPaused = !configStore.current.paused
                configStore.setPaused(nextPaused)
                auditStore.record(
                    action = if (nextPaused) "emergency_stop" else "resume_control",
                    summary = "via notification action",
                    status = AuditStatus.INFO,
                    code = 200,
                )
                sendStatusUpdateNow()
                updateNotification()
            }

            ACTION_PAIR -> {
                val url = intent.getStringExtra(EXTRA_SERVER_URL).orEmpty()
                val pairCode = intent.getStringExtra(EXTRA_PAIR_CODE).orEmpty()
                val deviceName = intent.getStringExtra(EXTRA_DEVICE_NAME).orEmpty()
                startPairing(url, pairCode, deviceName)
            }

            ACTION_CONNECT -> {
                manualDisconnect = false
                backoffMs = INITIAL_BACKOFF_MS
                connectAuthenticated()
            }

            ACTION_DISCONNECT -> {
                manualDisconnect = true
                closeCurrentSocket("user_disconnected")
                updateRuntimeState(ConnectionState.DISCONNECTED, "")
            }

            ACTION_UNPAIR -> {
                manualDisconnect = true
                closeCurrentSocket("unpaired")
                configStore.clearPairing()
                auditStore.record(
                    action = "unpair",
                    summary = "cleared local credentials",
                    status = AuditStatus.INFO,
                    code = 200,
                )
                updateRuntimeState(ConnectionState.DISCONNECTED, "")
            }

            ACTION_PUSH_STATUS -> {
                sendStatusUpdateNow()
                updateNotification()
            }

            else -> {
                if (configStore.current.isPaired && !manualDisconnect && activeWebSocket == null) {
                    connectAuthenticated()
                }
            }
        }

        return START_STICKY
    }

    override fun onDestroy() {
        serviceInstance = null
        manualDisconnect = true
        heartbeatJob?.cancel()
        reconnectJob?.cancel()
        configObserverJob?.cancel()
        closeCurrentSocket("service_destroyed")
        scope.cancel()
        _runtimeStatus.value = _runtimeStatus.value.copy(
            connectionState = ConnectionState.DISCONNECTED,
            serviceRunning = false,
        )
        super.onDestroy()
    }

    private fun startPairing(rawUrl: String, rawPairCode: String, rawDeviceName: String) {
        val url = GravBoxProtocol.normalizeWebSocketUrl(rawUrl)
        val code = GravBoxProtocol.normalizePairCode(rawPairCode)
        val deviceName = rawDeviceName.trim().ifBlank { configStore.current.deviceName }

        if (url.isBlank() || code.isBlank()) {
            updateRuntimeState(ConnectionState.ERROR, "Server URL and pair code are required")
            return
        }

        manualDisconnect = false
        reconnectJob?.cancel()
        closeCurrentSocket("starting_pair")
        updateRuntimeState(ConnectionState.PAIRING, "")

        val request = try {
            Request.Builder().url(url).build()
        } catch (e: Exception) {
            updateRuntimeState(ConnectionState.ERROR, "Invalid WebSocket URL: ${e.message}")
            return
        }

        val permissions = configStore.current.permissions
        val ws = okHttpClient.newWebSocket(
            request,
            object : WebSocketListener() {
                override fun onOpen(webSocket: WebSocket, response: Response) {
                    val pairMsg = GravBoxProtocol.buildPairMessage(
                        pairCode = code,
                        deviceName = deviceName,
                        permissions = permissions,
                    )
                    webSocket.send(pairMsg)
                }

                override fun onMessage(webSocket: WebSocket, text: String) {
                    when (val msg = GravBoxProtocol.parseServerMessage(text)) {
                        is ServerMessage.Paired -> {
                            if (msg.ok && msg.deviceId.isNotBlank() && msg.deviceToken.isNotBlank()) {
                                configStore.savePairing(
                                    serverWsUrl = url,
                                    deviceName = deviceName,
                                    deviceId = msg.deviceId,
                                    deviceToken = msg.deviceToken,
                                    label = msg.label,
                                )
                                auditStore.record(
                                    action = "pair",
                                    summary = "device_id=${msg.deviceId}",
                                    status = AuditStatus.ALLOWED,
                                    code = 200,
                                )
                                webSocket.close(1000, "paired")
                                activeWebSocket = null
                                backoffMs = INITIAL_BACKOFF_MS
                                scope.launch {
                                    delay(250L)
                                    connectAuthenticated()
                                }
                            } else {
                                val err = msg.error.ifBlank { "pairing_rejected" }
                                auditStore.record(
                                    action = "pair",
                                    summary = "code_rejected",
                                    status = AuditStatus.FAILED,
                                    code = 403,
                                    detail = err,
                                )
                                updateRuntimeState(ConnectionState.ERROR, err)
                                webSocket.close(1000, "pair_failed")
                                activeWebSocket = null
                            }
                        }

                        else -> Unit
                    }
                }

                override fun onFailure(webSocket: WebSocket, t: Throwable, response: Response?) {
                    if (activeWebSocket === webSocket) {
                        activeWebSocket = null
                    }
                    val detail = t.message ?: "connection_failed"
                    auditStore.record(
                        action = "pair",
                        summary = "ws_failure",
                        status = AuditStatus.FAILED,
                        code = 500,
                        detail = detail,
                    )
                    updateRuntimeState(ConnectionState.ERROR, detail)
                }

                override fun onClosed(webSocket: WebSocket, code: Int, reason: String) {
                    if (activeWebSocket === webSocket) {
                        activeWebSocket = null
                    }
                }
            },
        )
        activeWebSocket = ws
    }

    private fun connectAuthenticated() {
        val cfg = configStore.current
        if (!cfg.isPaired) {
            updateRuntimeState(ConnectionState.DISCONNECTED, "")
            return
        }

        reconnectJob?.cancel()
        closeCurrentSocket("reconnecting")
        isAuthenticated = false
        updateRuntimeState(ConnectionState.CONNECTING, "")

        val request = try {
            Request.Builder().url(cfg.serverWsUrl).build()
        } catch (e: Exception) {
            updateRuntimeState(ConnectionState.ERROR, "Invalid URL: ${e.message}")
            return
        }

        val ws = okHttpClient.newWebSocket(
            request,
            object : WebSocketListener() {
                override fun onOpen(webSocket: WebSocket, response: Response) {
                    val latest = configStore.current
                    val (battery, _) = readBatteryState()
                    val authMsg = GravBoxProtocol.buildAuthMessage(
                        deviceId = latest.deviceId,
                        deviceToken = latest.deviceToken,
                        deviceName = latest.deviceName,
                        permissions = latest.permissions,
                        battery = battery,
                        paused = latest.paused,
                    )
                    webSocket.send(authMsg)
                }

                override fun onMessage(webSocket: WebSocket, text: String) {
                    handleServerText(webSocket, text)
                }

                override fun onClosed(webSocket: WebSocket, code: Int, reason: String) {
                    if (activeWebSocket === webSocket) {
                        activeWebSocket = null
                    }
                    isAuthenticated = false
                    heartbeatJob?.cancel()
                    if (code == 4001 || reason.equals("revoked", ignoreCase = true)) {
                        manualDisconnect = true
                        auditStore.record(
                            action = "auth",
                            summary = "session_revoked",
                            status = AuditStatus.BLOCKED,
                            code = 403,
                            detail = "Device revoked by gateway",
                        )
                        updateRuntimeState(ConnectionState.REVOKED, "Device revoked by gateway")
                        return
                    }
                    if (!manualDisconnect && _runtimeStatus.value.connectionState != ConnectionState.REVOKED) {
                        updateRuntimeState(ConnectionState.DISCONNECTED, reason)
                        scheduleReconnect()
                    }
                }

                override fun onFailure(webSocket: WebSocket, t: Throwable, response: Response?) {
                    if (activeWebSocket === webSocket) {
                        activeWebSocket = null
                    }
                    isAuthenticated = false
                    heartbeatJob?.cancel()
                    if (!manualDisconnect && _runtimeStatus.value.connectionState != ConnectionState.REVOKED) {
                        updateRuntimeState(ConnectionState.ERROR, t.message ?: "ws_error")
                        scheduleReconnect()
                    }
                }
            },
        )
        activeWebSocket = ws
    }

    private fun handleServerText(webSocket: WebSocket, text: String) {
        when (val msg = GravBoxProtocol.parseServerMessage(text)) {
            is ServerMessage.Authed -> {
                if (msg.ok) {
                    isAuthenticated = true
                    backoffMs = INITIAL_BACKOFF_MS
                    updateRuntimeState(ConnectionState.CONNECTED, "")
                    auditStore.record(
                        action = "auth",
                        summary = "connected (${msg.deviceId})",
                        status = AuditStatus.ALLOWED,
                        code = 200,
                    )
                    sendStatusUpdateNow()
                    startHeartbeatLoop()
                } else {
                    isAuthenticated = false
                    val err = msg.error.ifBlank { "unauthorized" }
                    auditStore.record(
                        action = "auth",
                        summary = "rejected",
                        status = AuditStatus.BLOCKED,
                        code = 403,
                        detail = err,
                    )
                    if (err.equals("revoked", ignoreCase = true)) {
                        manualDisconnect = true
                        updateRuntimeState(ConnectionState.REVOKED, "Device revoked by gateway")
                        webSocket.close(1000, "revoked")
                    } else {
                        updateRuntimeState(ConnectionState.ERROR, err)
                        webSocket.close(1000, "auth_failed")
                        scheduleReconnect()
                    }
                }
            }

            is ServerMessage.Pong -> {
                _runtimeStatus.value = _runtimeStatus.value.copy(lastPongTs = msg.ts)
            }

            is ServerMessage.Command -> {
                scope.launch {
                    dispatchCommand(webSocket, msg)
                }
            }

            is ServerMessage.Paired -> Unit
            is ServerMessage.Unknown -> Unit
        }
    }

    private suspend fun dispatchCommand(webSocket: WebSocket, cmd: ServerMessage.Command) {
        val startedAt = System.currentTimeMillis()
        val cfg = configStore.current
        val paramSummary = GravBoxProtocol.summarizeParams(cmd.action, cmd.params)

        // Strictly enforce local emergency stop & granular permissions BEFORE executing anything.
        when (val gate = GravBoxProtocol.checkCommandGate(cmd.action, cfg.paused, cfg.permissions)) {
            is CommandGateResult.Denied -> {
                val reply = GravBoxProtocol.buildCmdErrorResult(
                    reqId = cmd.reqId,
                    code = gate.code,
                    error = gate.error,
                )
                webSocket.send(reply)
                auditStore.record(
                    action = cmd.action,
                    summary = paramSummary,
                    status = AuditStatus.BLOCKED,
                    code = gate.code,
                    durationMs = System.currentTimeMillis() - startedAt,
                    detail = gate.error,
                )
                return
            }

            CommandGateResult.Allowed -> Unit
        }

        val outcome = try {
            executeAllowedCommand(cmd, cfg)
        } catch (t: Throwable) {
            CommandExecOutcome.Error(
                code = 500,
                error = "internal_error:${t.javaClass.simpleName}:${t.message.orEmpty().take(100)}",
            )
        }

        val elapsed = System.currentTimeMillis() - startedAt
        when (outcome) {
            is CommandExecOutcome.Success -> {
                val reply = GravBoxProtocol.buildCmdSuccessResult(
                    reqId = cmd.reqId,
                    data = outcome.data,
                    imageB64 = outcome.imageB64,
                    imageMime = outcome.imageMime,
                    sensitiveWarning = outcome.sensitiveWarning,
                )
                webSocket.send(reply)
                auditStore.record(
                    action = cmd.action,
                    summary = paramSummary,
                    status = AuditStatus.ALLOWED,
                    code = 200,
                    durationMs = elapsed,
                    detail = outcome.sensitiveWarning,
                )
            }

            is CommandExecOutcome.Error -> {
                val reply = GravBoxProtocol.buildCmdErrorResult(
                    reqId = cmd.reqId,
                    code = outcome.code,
                    error = outcome.error,
                )
                webSocket.send(reply)
                auditStore.record(
                    action = cmd.action,
                    summary = paramSummary,
                    status = if (outcome.code == 403) AuditStatus.BLOCKED else AuditStatus.FAILED,
                    code = outcome.code,
                    durationMs = elapsed,
                    detail = outcome.error,
                )
            }
        }
    }

    private sealed class CommandExecOutcome {
        data class Success(
            val data: JSONObject = JSONObject(),
            val imageB64: String? = null,
            val imageMime: String? = null,
            val sensitiveWarning: String = "",
        ) : CommandExecOutcome()

        data class Error(
            val code: Int,
            val error: String,
        ) : CommandExecOutcome()
    }

    private suspend fun executeAllowedCommand(
        cmd: ServerMessage.Command,
        cfg: NodeConfig,
    ): CommandExecOutcome {
        val params = cmd.params
        return when (cmd.action) {
            "status" -> {
                val (battery, charging) = readBatteryState()
                val screen = readScreenSize()
                val fgApp = GravBoxAccessibilityService.foregroundPackageFlow.value
                val data = JSONObject().apply {
                    put("device_id", cfg.deviceId)
                    put("device_name", cfg.deviceName)
                    put("platform", GravBoxProtocol.PLATFORM)
                    put("app_version", GravBoxProtocol.APP_VERSION)
                    put("paused", cfg.paused)
                    put("permissions", cfg.permissions.toJson())
                    put("battery", battery ?: JSONObject.NULL)
                    put("charging", charging ?: JSONObject.NULL)
                    put(
                        "screen_size",
                        JSONArray().apply {
                            if (screen != null) {
                                put(screen.first)
                                put(screen.second)
                            }
                        },
                    )
                    put("foreground_app", fgApp)
                    put("accessibility_enabled", GravBoxAccessibilityService.isConnectedFlow.value)
                    put("notification_listener_enabled", GravBoxNotificationService.isConnectedFlow.value)
                    put("android_sdk", Build.VERSION.SDK_INT)
                }
                CommandExecOutcome.Success(data = data)
            }

            "shot" -> {
                val acc = GravBoxAccessibilityService.instance
                    ?: return CommandExecOutcome.Error(501, "accessibility_service_not_enabled")
                val grid = params.optBoolean("grid", false)
                val shot = acc.captureScreenshot(withGrid = grid)
                if (!shot.ok || shot.imageB64.isNullOrEmpty()) {
                    CommandExecOutcome.Error(shot.code, shot.error.ifBlank { "screenshot_failed" })
                } else {
                    val data = JSONObject().apply {
                        put("width", shot.width)
                        put("height", shot.height)
                        put("foreground_app", shot.foregroundApp)
                        put("grid", grid)
                    }
                    CommandExecOutcome.Success(
                        data = data,
                        imageB64 = shot.imageB64,
                        imageMime = "image/png",
                        sensitiveWarning = shot.sensitiveWarning,
                    )
                }
            }

            "ui" -> {
                val acc = GravBoxAccessibilityService.instance
                    ?: return CommandExecOutcome.Error(501, "accessibility_service_not_enabled")
                val maxNodes = params.optInt("max_items", params.optInt("max_nodes", 120))
                val dump = acc.dumpUiTree(maxNodes = maxNodes)
                if (!dump.ok) {
                    CommandExecOutcome.Error(500, dump.error.ifBlank { "ui_dump_failed" })
                } else {
                    val screen = readScreenSize()
                    val data = JSONObject().apply {
                        put("foreground_app", dump.foregroundApp)
                        put("count", dump.nodes.length())
                        put("nodes", dump.nodes)
                        if (screen != null) {
                            put(
                                "screen_size",
                                JSONArray().apply {
                                    put(screen.first)
                                    put(screen.second)
                                },
                            )
                        }
                    }
                    CommandExecOutcome.Success(
                        data = data,
                        sensitiveWarning = dump.sensitiveWarning,
                    )
                }
            }

            "tap" -> {
                val acc = GravBoxAccessibilityService.instance
                    ?: return CommandExecOutcome.Error(501, "accessibility_service_not_enabled")
                val x = params.optDouble("x", -1.0).toFloat()
                val y = params.optDouble("y", -1.0).toFloat()
                if (x < 0f || y < 0f) {
                    return CommandExecOutcome.Error(400, "invalid_coordinates")
                }
                val ok = acc.performTap(x, y)
                if (ok) {
                    CommandExecOutcome.Success(
                        data = JSONObject().apply {
                            put("x", x.toInt())
                            put("y", y.toInt())
                        },
                    )
                } else {
                    CommandExecOutcome.Error(500, "tap_gesture_failed")
                }
            }

            "swipe" -> {
                val acc = GravBoxAccessibilityService.instance
                    ?: return CommandExecOutcome.Error(501, "accessibility_service_not_enabled")
                val x1 = params.optDouble("x1", -1.0).toFloat()
                val y1 = params.optDouble("y1", -1.0).toFloat()
                val x2 = params.optDouble("x2", -1.0).toFloat()
                val y2 = params.optDouble("y2", -1.0).toFloat()
                val durationMs = when {
                    params.has("duration_ms") -> params.optLong("duration_ms", 300L)
                    params.has("duration") -> params.optLong("duration", 300L)
                    else -> params.optLong("ms", 300L)
                }
                if (x1 < 0f || y1 < 0f || x2 < 0f || y2 < 0f) {
                    return CommandExecOutcome.Error(400, "invalid_swipe_coordinates")
                }
                val ok = acc.performSwipe(x1, y1, x2, y2, durationMs)
                if (ok) {
                    CommandExecOutcome.Success(
                        data = JSONObject().apply {
                            put("x1", x1.toInt())
                            put("y1", y1.toInt())
                            put("x2", x2.toInt())
                            put("y2", y2.toInt())
                            put("duration_ms", durationMs)
                        },
                    )
                } else {
                    CommandExecOutcome.Error(500, "swipe_gesture_failed")
                }
            }

            "type" -> {
                val acc = GravBoxAccessibilityService.instance
                    ?: return CommandExecOutcome.Error(501, "accessibility_service_not_enabled")
                val text = params.optString("text", "")
                val enter = params.optBoolean("enter", false)
                val res = acc.performTypeText(text = text, pressEnter = enter)
                if (res.ok) {
                    CommandExecOutcome.Success(
                        data = JSONObject().apply {
                            put("length", text.length)
                            put("method", res.method)
                            put("enter", enter)
                        },
                    )
                } else {
                    CommandExecOutcome.Error(500, res.error.ifBlank { "type_failed" })
                }
            }

            "key" -> {
                val keyName = params.optString("key", params.optString("name", "")).trim()
                if (keyName.isEmpty()) {
                    return CommandExecOutcome.Error(400, "missing_key_name")
                }
                val lower = keyName.lowercase(Locale.US)
                if (lower == "volup" || lower == "volume_up" || lower == "voldown" || lower == "volume_down") {
                    val audio = getSystemService(Context.AUDIO_SERVICE) as? AudioManager
                        ?: return CommandExecOutcome.Error(500, "audio_manager_unavailable")
                    val dir = if (lower == "volup" || lower == "volume_up") {
                        AudioManager.ADJUST_RAISE
                    } else {
                        AudioManager.ADJUST_LOWER
                    }
                    audio.adjustVolume(dir, AudioManager.FLAG_SHOW_UI)
                    return CommandExecOutcome.Success(data = JSONObject().put("key", lower))
                }
                val acc = GravBoxAccessibilityService.instance
                    ?: return CommandExecOutcome.Error(501, "accessibility_service_not_enabled")
                val (ok, detail) = acc.performKeyAction(lower)
                if (ok) {
                    CommandExecOutcome.Success(data = JSONObject().put("key", detail))
                } else {
                    val code = if (detail.startsWith("unsupported_") || detail.contains("requires_")) 501 else 500
                    CommandExecOutcome.Error(code, detail)
                }
            }

            "open" -> {
                val target = params.optString(
                    "target",
                    params.optString("url", params.optString("package", "")),
                ).trim()
                if (target.isEmpty()) {
                    return CommandExecOutcome.Error(400, "missing_open_target")
                }
                openTarget(target)
            }

            "notify" -> {
                if (!GravBoxNotificationService.isConnectedFlow.value) {
                    return CommandExecOutcome.Error(501, "notification_listener_not_enabled")
                }
                val limit = params.optInt("limit", 20)
                val list = GravBoxNotificationService.readRecentNotifications(limit)
                    ?: return CommandExecOutcome.Error(403, "${GravBoxProtocol.ERROR_PERMISSION_PREFIX}notify")
                CommandExecOutcome.Success(
                    data = JSONObject().apply {
                        put("count", list.length())
                        put("notifications", list)
                    },
                )
            }

            "clip_get" -> {
                val text = withContext(Dispatchers.Main) {
                    val cm = getSystemService(Context.CLIPBOARD_SERVICE) as? ClipboardManager
                    cm?.primaryClip?.takeIf { it.itemCount > 0 }
                        ?.getItemAt(0)
                        ?.coerceToText(this@GravBoxNodeService)
                        ?.toString()
                        .orEmpty()
                }
                CommandExecOutcome.Success(data = JSONObject().put("text", text))
            }

            "clip_set" -> {
                val text = params.optString("text", "")
                withContext(Dispatchers.Main) {
                    val cm = getSystemService(Context.CLIPBOARD_SERVICE) as? ClipboardManager
                    cm?.setPrimaryClip(ClipData.newPlainText("gravbox", text))
                }
                CommandExecOutcome.Success(data = JSONObject().put("length", text.length))
            }

            "sms" -> readRecentSms(params.optInt("limit", 10))

            "location" -> readLocation()

            "photo" -> CommandExecOutcome.Error(
                code = 501,
                error = "camera_capture_not_supported_in_background_service",
            )

            else -> CommandExecOutcome.Error(501, "unsupported_action:${cmd.action}")
        }
    }

    /**
     * Opens a URL, an exact package name, or a localized launcher label (e.g. "抖音", "微信", "WeChat").
     * Activities are started from the bound AccessibilityService context when available, which is
     * exempt from Android 10+ background-activity-start restrictions.
     */
    private fun openTarget(target: String): CommandExecOutcome {
        val trimmed = target.trim()
        val low = trimmed.lowercase(Locale.ROOT)
        if (FORBIDDEN_URL_SCHEMES.any { low.startsWith(it) }) {
            return CommandExecOutcome.Error(400, "forbidden_url_scheme")
        }
        val launcherContext: Context = GravBoxAccessibilityService.instance ?: this
        return try {
            if (AppLauncherMatcher.isUrlTarget(trimmed)) {
                val url = AppLauncherMatcher.normalizeUrl(trimmed)
                val intent = Intent(Intent.ACTION_VIEW, Uri.parse(url)).apply {
                    addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
                }
                launcherContext.startActivity(intent)
                return CommandExecOutcome.Success(
                    data = JSONObject().apply {
                        put("target", url)
                        put("method", "url")
                    },
                )
            }

            if (AppLauncherMatcher.looksLikePackageName(trimmed)) {
                val pkgIntent = packageManager.getLaunchIntentForPackage(trimmed)
                if (pkgIntent != null) {
                    pkgIntent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_RESET_TASK_IF_NEEDED)
                    launcherContext.startActivity(pkgIntent)
                    return CommandExecOutcome.Success(
                        data = JSONObject().apply {
                            put("target", trimmed)
                            put("package", trimmed)
                            put("method", "package")
                        },
                    )
                }
            }

            val match = AppLauncherMatcher.pickBestMatch(trimmed, queryLaunchableApps())
                ?: return CommandExecOutcome.Error(404, "app_not_found:$trimmed")
            val launchIntent = Intent(Intent.ACTION_MAIN).apply {
                addCategory(Intent.CATEGORY_LAUNCHER)
                setClassName(match.packageName, match.activityName)
                addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_RESET_TASK_IF_NEEDED)
            }
            launcherContext.startActivity(launchIntent)
            CommandExecOutcome.Success(
                data = JSONObject().apply {
                    put("target", trimmed)
                    put("package", match.packageName)
                    put("label", match.label)
                    put("method", "launcher_label")
                },
            )
        } catch (e: Exception) {
            CommandExecOutcome.Error(500, "open_failed:${e.message.orEmpty().take(80)}")
        }
    }

    private fun queryLaunchableApps(): List<LaunchableAppInfo> {
        val intent = Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_LAUNCHER)
        val infos = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            packageManager.queryIntentActivities(intent, PackageManager.ResolveInfoFlags.of(0L))
        } else {
            @Suppress("DEPRECATION")
            packageManager.queryIntentActivities(intent, 0)
        }
        return infos.mapNotNull { ri ->
            val ai = ri.activityInfo ?: return@mapNotNull null
            val label = runCatching { ri.loadLabel(packageManager).toString().trim() }.getOrDefault("")
            LaunchableAppInfo(
                packageName = ai.packageName,
                activityName = ai.name,
                label = label,
            )
        }
    }

    private fun readRecentSms(limit: Int): CommandExecOutcome {
        val granted = ContextCompat.checkSelfPermission(this, Manifest.permission.READ_SMS) ==
            PackageManager.PERMISSION_GRANTED
        if (!granted) {
            return CommandExecOutcome.Error(403, "runtime_permission_missing:READ_SMS")
        }
        val safeLimit = limit.coerceIn(1, 30)
        val items = JSONArray()
        return try {
            val projection = arrayOf(
                Telephony.Sms.ADDRESS,
                Telephony.Sms.BODY,
                Telephony.Sms.DATE,
            )
            contentResolver.query(
                Telephony.Sms.Inbox.CONTENT_URI,
                projection,
                null,
                null,
                "${Telephony.Sms.DATE} DESC",
            )?.use { cursor ->
                val addrIdx = cursor.getColumnIndex(Telephony.Sms.ADDRESS)
                val bodyIdx = cursor.getColumnIndex(Telephony.Sms.BODY)
                val dateIdx = cursor.getColumnIndex(Telephony.Sms.DATE)
                while (cursor.moveToNext() && items.length() < safeLimit) {
                    val obj = JSONObject().apply {
                        put("address", if (addrIdx >= 0) cursor.getString(addrIdx).orEmpty() else "")
                        put("body", if (bodyIdx >= 0) cursor.getString(bodyIdx).orEmpty().take(400) else "")
                        put("date", if (dateIdx >= 0) cursor.getLong(dateIdx) else 0L)
                    }
                    items.put(obj)
                }
            }
            CommandExecOutcome.Success(
                data = JSONObject().apply {
                    put("count", items.length())
                    put("messages", items)
                },
            )
        } catch (e: Exception) {
            CommandExecOutcome.Error(500, "sms_read_failed:${e.message.orEmpty().take(80)}")
        }
    }

    @SuppressLint("MissingPermission")
    private suspend fun readLocation(): CommandExecOutcome {
        val hasFine = ContextCompat.checkSelfPermission(
            this,
            Manifest.permission.ACCESS_FINE_LOCATION,
        ) == PackageManager.PERMISSION_GRANTED
        val hasCoarse = ContextCompat.checkSelfPermission(
            this,
            Manifest.permission.ACCESS_COARSE_LOCATION,
        ) == PackageManager.PERMISSION_GRANTED
        if (!hasFine && !hasCoarse) {
            return CommandExecOutcome.Error(403, "runtime_permission_missing:ACCESS_LOCATION")
        }
        val lm = getSystemService(Context.LOCATION_SERVICE) as? LocationManager
            ?: return CommandExecOutcome.Error(501, "location_manager_unavailable")

        // 1) Cached fix across all enabled providers (instant, no battery cost)
        val enabledProviders = runCatching { lm.getProviders(true) }.getOrDefault(emptyList())
        var best: Location? = null
        for (provider in enabledProviders) {
            val loc = runCatching { lm.getLastKnownLocation(provider) }.getOrNull() ?: continue
            val currentBest = best
            if (currentBest == null || loc.time > currentBest.time) {
                best = loc
            }
        }
        best?.let { return locationSuccess(it, source = "last_known") }

        // 2) Active single fresh fix on API 30+ (fused -> network -> gps, 8s timeout each)
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
            val candidates = buildList {
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
                    add(LocationManager.FUSED_PROVIDER)
                }
                add(LocationManager.NETWORK_PROVIDER)
                add(LocationManager.GPS_PROVIDER)
            }.filter { provider ->
                runCatching { lm.isProviderEnabled(provider) }.getOrDefault(false)
            }
            if (candidates.isEmpty()) {
                return CommandExecOutcome.Error(501, "location_providers_disabled")
            }
            for (provider in candidates) {
                val fresh = requestCurrentLocationApi30(lm, provider, CURRENT_LOCATION_TIMEOUT_MS)
                if (fresh != null) {
                    return locationSuccess(fresh, source = "current_fix")
                }
            }
            return CommandExecOutcome.Error(504, "location_fix_timeout")
        }
        return CommandExecOutcome.Error(501, "last_known_location_unavailable")
    }

    @RequiresApi(Build.VERSION_CODES.R)
    @SuppressLint("MissingPermission")
    private suspend fun requestCurrentLocationApi30(
        lm: LocationManager,
        provider: String,
        timeoutMs: Long,
    ): Location? {
        val signal = CancellationSignal()
        return try {
            withTimeoutOrNull(timeoutMs) {
                suspendCancellableCoroutine<Location?> { cont ->
                    cont.invokeOnCancellation { runCatching { signal.cancel() } }
                    try {
                        lm.getCurrentLocation(
                            provider,
                            signal,
                            ContextCompat.getMainExecutor(this@GravBoxNodeService),
                        ) { loc ->
                            if (cont.isActive) cont.resume(loc)
                        }
                    } catch (_: Exception) {
                        if (cont.isActive) cont.resume(null)
                    }
                }
            }
        } finally {
            runCatching { signal.cancel() }
        }
    }

    private fun locationSuccess(loc: Location, source: String): CommandExecOutcome =
        CommandExecOutcome.Success(
            data = JSONObject().apply {
                put("latitude", loc.latitude)
                put("longitude", loc.longitude)
                put("accuracy", loc.accuracy.toDouble())
                put("provider", loc.provider.orEmpty())
                put("time_ms", loc.time)
                put("source", source)
            },
        )

    private fun startHeartbeatLoop() {
        heartbeatJob?.cancel()
        heartbeatJob = scope.launch {
            while (isActive && isAuthenticated) {
                delay(HEARTBEAT_INTERVAL_MS)
                if (isAuthenticated) {
                    sendStatusUpdateNow()
                }
            }
        }
    }

    private fun sendStatusUpdateNow() {
        val ws = activeWebSocket ?: return
        if (!isAuthenticated) return
        val cfg = configStore.current
        val (battery, charging) = readBatteryState()
        val screen = readScreenSize()
        val fgApp = GravBoxAccessibilityService.foregroundPackageFlow.value
        val msg = GravBoxProtocol.buildStatusUpdateMessage(
            permissions = cfg.permissions,
            paused = cfg.paused,
            battery = battery,
            charging = charging,
            screenSize = screen,
            foregroundApp = fgApp,
        )
        ws.send(msg)
    }

    private fun scheduleReconnect() {
        if (manualDisconnect || !configStore.current.isPaired) return
        reconnectJob?.cancel()
        val delayNow = backoffMs
        backoffMs = (backoffMs * 2).coerceAtMost(MAX_BACKOFF_MS)
        reconnectJob = scope.launch {
            delay(delayNow)
            if (!manualDisconnect && configStore.current.isPaired) {
                connectAuthenticated()
            }
        }
    }

    private fun closeCurrentSocket(reason: String) {
        isAuthenticated = false
        heartbeatJob?.cancel()
        val ws = activeWebSocket
        activeWebSocket = null
        if (ws != null) {
            runCatching { ws.close(1000, reason) }
        }
    }

    private fun readBatteryState(): Pair<Int?, Boolean?> {
        val bm = getSystemService(Context.BATTERY_SERVICE) as? BatteryManager
        val intent = registerReceiver(null, IntentFilter(Intent.ACTION_BATTERY_CHANGED))
        val level = intent?.getIntExtra(BatteryManager.EXTRA_LEVEL, -1) ?: -1
        val scale = intent?.getIntExtra(BatteryManager.EXTRA_SCALE, -1) ?: -1
        val pct = when {
            level >= 0 && scale > 0 -> (level * 100) / scale
            bm != null -> bm.getIntProperty(BatteryManager.BATTERY_PROPERTY_CAPACITY).takeIf { it in 0..100 }
            else -> null
        }
        val status = intent?.getIntExtra(BatteryManager.EXTRA_STATUS, -1) ?: -1
        val charging = if (status == -1) {
            null
        } else {
            status == BatteryManager.BATTERY_STATUS_CHARGING ||
                status == BatteryManager.BATTERY_STATUS_FULL
        }
        return pct to charging
    }

    private fun readScreenSize(): Pair<Int, Int>? {
        val wm = getSystemService(Context.WINDOW_SERVICE) as? WindowManager ?: return null
        return if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
            val bounds = wm.currentWindowMetrics.bounds
            bounds.width() to bounds.height()
        } else {
            @Suppress("DEPRECATION")
            val dm = android.util.DisplayMetrics()
            @Suppress("DEPRECATION")
            wm.defaultDisplay?.getRealMetrics(dm)
            if (dm.widthPixels > 0 && dm.heightPixels > 0) dm.widthPixels to dm.heightPixels else null
        }
    }

    private fun updateRuntimeState(state: ConnectionState, error: String) {
        _runtimeStatus.value = _runtimeStatus.value.copy(
            connectionState = state,
            lastError = error,
            serviceRunning = true,
        )
        updateNotification()
    }

    private fun ensureNotificationChannel() {
        val nm = getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager
        val channel = NotificationChannel(
            CHANNEL_ID,
            getString(R.string.notification_channel_name),
            NotificationManager.IMPORTANCE_LOW,
        ).apply {
            description = getString(R.string.notification_channel_desc)
            setShowBadge(false)
        }
        nm.createNotificationChannel(channel)
    }

    private fun startForegroundInternal() {
        val notification = buildNotification()
        val serviceType = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.UPSIDE_DOWN_CAKE) {
            ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE
        } else {
            0
        }
        ServiceCompat.startForeground(this, NOTIFICATION_ID, notification, serviceType)
    }

    private fun updateNotification() {
        val nm = getSystemService(Context.NOTIFICATION_SERVICE) as? NotificationManager ?: return
        nm.notify(NOTIFICATION_ID, buildNotification())
    }

    private fun buildNotification(): Notification {
        val cfg = configStore.current
        val runtime = _runtimeStatus.value

        val zh = cfg.language == "zh"
        fun loc(resId: Int, zhText: String): String = if (zh) zhText else getString(resId)

        val statusLabel = when {
            cfg.paused -> loc(R.string.notif_status_paused, "已急停（远程控制已暂停）")
            runtime.connectionState == ConnectionState.CONNECTED -> loc(R.string.notif_status_connected, "已连接")
            runtime.connectionState == ConnectionState.CONNECTING -> loc(R.string.notif_status_connecting, "连接中…")
            runtime.connectionState == ConnectionState.PAIRING -> loc(R.string.notif_status_pairing, "配对中…")
            runtime.connectionState == ConnectionState.REVOKED -> loc(R.string.notif_status_revoked, "已被网关吊销")
            runtime.connectionState == ConnectionState.ERROR -> loc(R.string.notif_status_error, "连接异常")
            else -> loc(R.string.notif_status_disconnected, "未连接")
        }

        val subtitle = buildString {
            append(statusLabel)
            if (cfg.deviceId.isNotBlank()) {
                append(" · ")
                append(cfg.deviceId)
            }
        }

        val openIntent = Intent(this, MainActivity::class.java).apply {
            flags = Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP
        }
        val openPending = PendingIntent.getActivity(
            this,
            100,
            openIntent,
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
        )

        val pauseIntent = Intent(this, GravBoxNodeService::class.java).apply {
            action = ACTION_TOGGLE_PAUSE
        }
        val pausePending = PendingIntent.getService(
            this,
            101,
            pauseIntent,
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
        )
        val pauseActionLabel = if (cfg.paused) {
            loc(R.string.notif_action_resume, "恢复控制")
        } else {
            loc(R.string.notif_action_pause, "一键暂停")
        }

        return NotificationCompat.Builder(this, CHANNEL_ID)
            .setSmallIcon(R.drawable.ic_notification)
            .setContentTitle(getString(R.string.app_name))
            .setContentText(subtitle)
            .setOngoing(true)
            .setOnlyAlertOnce(true)
            .setContentIntent(openPending)
            .addAction(0, pauseActionLabel, pausePending)
            .build()
    }

    companion object {
        private const val CHANNEL_ID = "gravbox_node_channel"
        private const val NOTIFICATION_ID = 4101
        private const val HEARTBEAT_INTERVAL_MS = 20_000L
        private const val INITIAL_BACKOFF_MS = 1_000L
        private const val MAX_BACKOFF_MS = 30_000L
        private const val CURRENT_LOCATION_TIMEOUT_MS = 8_000L
        private val FORBIDDEN_URL_SCHEMES = listOf(
            "javascript:",
            "file:",
            "data:",
            "content:",
            "chrome://",
        )

        const val ACTION_CONNECT = "com.gravbox.mobile.action.CONNECT"
        const val ACTION_DISCONNECT = "com.gravbox.mobile.action.DISCONNECT"
        const val ACTION_PAIR = "com.gravbox.mobile.action.PAIR"
        const val ACTION_UNPAIR = "com.gravbox.mobile.action.UNPAIR"
        const val ACTION_TOGGLE_PAUSE = "com.gravbox.mobile.action.TOGGLE_PAUSE"
        const val ACTION_PUSH_STATUS = "com.gravbox.mobile.action.PUSH_STATUS"

        const val EXTRA_SERVER_URL = "server_url"
        const val EXTRA_PAIR_CODE = "pair_code"
        const val EXTRA_DEVICE_NAME = "device_name"

        @Volatile
        private var serviceInstance: GravBoxNodeService? = null

        private val _runtimeStatus = MutableStateFlow(NodeRuntimeStatus())
        val runtimeStatusFlow: StateFlow<NodeRuntimeStatus> = _runtimeStatus.asStateFlow()

        fun startConnect(context: Context) {
            sendAction(context, ACTION_CONNECT)
        }

        fun startDisconnect(context: Context) {
            sendAction(context, ACTION_DISCONNECT)
        }

        fun startUnpair(context: Context) {
            sendAction(context, ACTION_UNPAIR)
        }

        fun startPair(context: Context, serverUrl: String, pairCode: String, deviceName: String) {
            val intent = Intent(context, GravBoxNodeService::class.java).apply {
                action = ACTION_PAIR
                putExtra(EXTRA_SERVER_URL, serverUrl)
                putExtra(EXTRA_PAIR_CODE, pairCode)
                putExtra(EXTRA_DEVICE_NAME, deviceName)
            }
            ContextCompat.startForegroundService(context, intent)
        }

        fun pushStatusUpdate(context: Context) {
            if (serviceInstance != null) {
                sendAction(context, ACTION_PUSH_STATUS)
            }
        }

        private fun sendAction(context: Context, action: String) {
            val intent = Intent(context, GravBoxNodeService::class.java).apply {
                this.action = action
            }
            ContextCompat.startForegroundService(context, intent)
        }
    }
}
