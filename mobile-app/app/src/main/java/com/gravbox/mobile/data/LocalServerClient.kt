package com.gravbox.mobile.data

import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Build
import androidx.core.content.ContextCompat
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import org.json.JSONArray
import org.json.JSONObject
import java.net.Proxy
import java.net.URI
import java.util.Locale
import java.util.concurrent.TimeUnit

data class LocalBotStatus(
    val running: Boolean = false,
    val pid: Int? = null,
    val exitCode: Int? = null,
    val uptimeSecs: Long? = null,
    val configExists: Boolean = false,
    val botPyExists: Boolean = false,
    val hasAppSecret: Boolean = false,
)

data class LocalEnvStatus(
    val isTermux: Boolean = false,
    val termuxApiReady: Boolean = false,
    val adbInstalled: Boolean = false,
    val adbConnected: Boolean = false,
    val pythonVersion: String = "",
)

data class LocalNodeState(
    val reachable: Boolean = false,
    val mode: String = "",
    val connectionStatus: String = "",
    val deviceName: String = "",
    val paired: Boolean = false,
    val paused: Boolean = false,
    val appVersion: String = "",
    val platform: String = "",
    val server: LocalBotStatus = LocalBotStatus(),
    val environment: LocalEnvStatus = LocalEnvStatus(),
    val recentLogs: List<String> = emptyList(),
    val error: String = "",
)

data class LocalServerConfig(
    val sandboxMode: String = "local",
    val backend: String = "agy",
    val appId: String = "",
    val hasAppSecret: Boolean = false,
    val unifiedBrain: Boolean = false,
    val ownerOpenIds: List<String> = emptyList(),
    val androidGatewayEnabled: Boolean = false,
    val androidGatewayPort: Int = 8766,
    val androidGatewayPublicWsUrl: String = "",
)

data class LocalServerConfigResult(
    val ok: Boolean,
    val config: LocalServerConfig = LocalServerConfig(),
    val error: String = "",
)

data class LocalServerActionResult(
    val ok: Boolean,
    val message: String = "",
    val server: LocalBotStatus? = null,
    val mode: String? = null,
)

data class LocalLogsResult(
    val ok: Boolean,
    val running: Boolean = false,
    val pid: Int? = null,
    val logs: List<String> = emptyList(),
    val error: String = "",
)

sealed class TermuxLaunchResult {
    data object Launched : TermuxLaunchResult()
    data object NotInstalled : TermuxLaunchResult()
    data class PermissionDenied(val detail: String) : TermuxLaunchResult()
    data class Failed(val detail: String) : TermuxLaunchResult()
}

/**
 * Loopback HTTP bridge (127.0.0.1:8765) and Termux RUN_COMMAND launcher for Phone Server mode
 * (local GravBox Feishu server & control daemon running inside Termux on the same phone).
 */
object LocalServerClient {
    const val DEFAULT_HOST = "127.0.0.1"
    const val DEFAULT_PORT = 8765
    const val BASE_URL = "http://$DEFAULT_HOST:$DEFAULT_PORT"

    const val TERMUX_PACKAGE = "com.termux"
    const val TERMUX_API_PACKAGE = "com.termux.api"
    const val TERMUX_RUN_COMMAND_ACTION = "com.termux.RUN_COMMAND"
    const val TERMUX_RUN_COMMAND_SERVICE = "com.termux.app.RunCommandService"
    const val TERMUX_RUN_COMMAND_PERMISSION = "com.termux.permission.RUN_COMMAND"
    const val TERMUX_BASH_PATH = "/data/data/com.termux/files/usr/bin/bash"
    const val TERMUX_LAUNCH_CMD = "cd ~/GravBox && ./start_termux.sh --with-pwa"

    const val SETUP_INSTALL_CMD =
        "git clone https://github.com/FYou87/GravBox.git ~/GravBox && cd ~/GravBox && bash scripts/install_termux.sh"
    const val SETUP_EXTERNAL_APPS_CMD =
        "mkdir -p ~/.termux && grep -q '^allow-external-apps' ~/.termux/termux.properties 2>/dev/null || echo 'allow-external-apps = true' >> ~/.termux/termux.properties && termux-reload-settings"

    val VALID_MODES: Set<String> = setOf("peripheral", "server", "dual")
    val VALID_BACKENDS: List<String> = listOf("agy", "opencode", "claude", "codex", "zcode", "dsh")

    private val OWNER_SPLIT_REGEX = Regex("[\\s,;，；]+")

    private val jsonMediaType by lazy { "application/json; charset=utf-8".toMediaType() }

    private val probeHttpClient: OkHttpClient by lazy {
        OkHttpClient.Builder()
            .proxy(Proxy.NO_PROXY)
            .connectTimeout(2, TimeUnit.SECONDS)
            .readTimeout(2, TimeUnit.SECONDS)
            .writeTimeout(2, TimeUnit.SECONDS)
            .callTimeout(3, TimeUnit.SECONDS)
            .build()
    }

    private val actionHttpClient: OkHttpClient by lazy {
        probeHttpClient.newBuilder()
            .readTimeout(8, TimeUnit.SECONDS)
            .callTimeout(10, TimeUnit.SECONDS)
            .build()
    }

    /**
     * Strictly allows only loopback GravBox local engine URLs (`http://127.0.0.1:8765` or
     * paths under `http://127.0.0.1:8765/`), rejecting external hosts, HTTPS/custom schemes,
     * non-8765 ports, userinfo spoofing (`127.0.0.1:8765@evil.com`), and malformed URIs.
     */
    fun isAllowedLocalConsoleUrl(rawUrl: String?): Boolean {
        val trimmed = rawUrl?.trim().orEmpty()
        if (trimmed.isEmpty()) return false
        if (trimmed.any { it.isWhitespace() || it.code < 0x20 }) return false
        return try {
            val uri = URI(trimmed)
            val scheme = uri.scheme?.lowercase(Locale.US)
            val host = uri.host?.lowercase(Locale.US)
            val port = uri.port
            scheme == "http" &&
                host == DEFAULT_HOST &&
                port == DEFAULT_PORT &&
                uri.rawUserInfo == null
        } catch (_: Exception) {
            false
        }
    }

    fun parseOwnerOpenIds(raw: String): List<String> =
        raw.split(OWNER_SPLIT_REGEX)
            .map { it.trim() }
            .filter { it.isNotEmpty() }
            .distinct()

    fun parseStateJson(rawJson: String): LocalNodeState {
        val obj = try {
            JSONObject(rawJson)
        } catch (_: Exception) {
            return LocalNodeState(reachable = false, error = "invalid_json")
        }
        if (obj.has("ok") && !obj.optBoolean("ok", true)) {
            return LocalNodeState(
                reachable = false,
                error = optCleanString(obj, "error", "node_error"),
            )
        }

        val serverObj = obj.optJSONObject("server")
        val envObj = obj.optJSONObject("environment")

        return LocalNodeState(
            reachable = true,
            mode = optCleanString(obj, "mode", "peripheral").lowercase(Locale.US),
            connectionStatus = optCleanString(obj, "connection_status", "disconnected"),
            deviceName = optCleanString(obj, "device_name", ""),
            paired = obj.optBoolean("paired", false),
            paused = obj.optBoolean("paused", false),
            appVersion = optCleanString(obj, "app_version", ""),
            platform = optCleanString(obj, "platform", ""),
            server = parseBotStatus(serverObj),
            environment = parseEnvStatus(envObj),
            recentLogs = parseStringList(obj.optJSONArray("recent_logs")),
            error = optCleanString(obj, "last_error", ""),
        )
    }

    fun parseConfigJson(rawJson: String): LocalServerConfigResult {
        val obj = try {
            JSONObject(rawJson)
        } catch (_: Exception) {
            return LocalServerConfigResult(ok = false, error = "invalid_json")
        }
        if (obj.has("ok") && !obj.optBoolean("ok", true)) {
            val err = optCleanString(obj, "error", "").ifBlank {
                optCleanString(obj, "message", "config_error")
            }
            return LocalServerConfigResult(ok = false, error = err)
        }

        val cfgObj = obj.optJSONObject("config") ?: obj
        val agObj = cfgObj.optJSONObject("android_gateway")

        val owners: List<String> = when {
            cfgObj.optJSONArray("owner_open_ids") != null ->
                parseStringList(cfgObj.optJSONArray("owner_open_ids"))
                    .map { it.trim() }
                    .filter { it.isNotEmpty() }
                    .distinct()
            cfgObj.has("owner_open_ids") && !cfgObj.isNull("owner_open_ids") ->
                parseOwnerOpenIds(cfgObj.optString("owner_open_ids", ""))
            else -> emptyList()
        }

        val backendRaw = optCleanString(cfgObj, "backend", "agy").trim().lowercase(Locale.US)
        val backend = if (backendRaw.isBlank()) "agy" else backendRaw

        val agEnabled = when {
            agObj != null -> agObj.optBoolean("enabled", false)
            else -> cfgObj.optBoolean("android_gateway_enabled", false)
        }
        val agPort = (
            agObj?.let { optNullableInt(it, "port") }
                ?: optNullableInt(cfgObj, "android_gateway_port")
                ?: 8766
            ).coerceIn(1, 65535)
        val agPublicWsUrl = agObj?.let { optCleanString(it, "public_ws_url", "").trim() }
            ?: optCleanString(cfgObj, "android_gateway_public_ws_url", "").trim()

        val parsed = LocalServerConfig(
            sandboxMode = optCleanString(cfgObj, "sandbox_mode", "local").trim().ifBlank { "local" },
            backend = backend,
            appId = optCleanString(cfgObj, "app_id", "").trim(),
            hasAppSecret = cfgObj.optBoolean("has_app_secret", false),
            unifiedBrain = cfgObj.optBoolean("unified_brain", false),
            ownerOpenIds = owners,
            androidGatewayEnabled = agEnabled,
            androidGatewayPort = agPort,
            androidGatewayPublicWsUrl = agPublicWsUrl,
        )
        return LocalServerConfigResult(ok = true, config = parsed)
    }

    fun buildSaveConfigPayload(
        appId: String,
        appSecret: String? = null,
        backend: String = "agy",
        unifiedBrain: Boolean = false,
        ownerOpenIds: List<String> = emptyList(),
        androidGatewayEnabled: Boolean = false,
        androidGatewayPort: Int = 8766,
        androidGatewayPublicWsUrl: String = "",
    ): JSONObject {
        val normalizedBackend = backend.trim().lowercase(Locale.US).ifBlank { "agy" }
        val ownersArray = JSONArray()
        ownerOpenIds.map { it.trim() }
            .filter { it.isNotEmpty() }
            .distinct()
            .forEach { ownersArray.put(it) }

        val gatewayObj = JSONObject()
            .put("enabled", androidGatewayEnabled)
            .put("port", androidGatewayPort.coerceIn(1, 65535))
            .put("public_ws_url", androidGatewayPublicWsUrl.trim())

        val payload = JSONObject()
            .put("sandbox_mode", "local")
            .put("backend", normalizedBackend)
            .put("app_id", appId.trim())
            .put("unified_brain", unifiedBrain)
            .put("owner_open_ids", ownersArray)
            .put("android_gateway", gatewayObj)

        val trimmedSecret = appSecret?.trim().orEmpty()
        if (trimmedSecret.isNotEmpty()) {
            payload.put("app_secret", trimmedSecret)
        }
        return payload
    }

    fun parseLogsJson(rawJson: String): LocalLogsResult {
        val obj = try {
            JSONObject(rawJson)
        } catch (_: Exception) {
            return LocalLogsResult(ok = false, error = "invalid_json")
        }
        val ok = obj.optBoolean("ok", true)
        return LocalLogsResult(
            ok = ok,
            running = obj.optBoolean("running", false),
            pid = optNullableInt(obj, "pid"),
            logs = parseStringList(obj.optJSONArray("logs")),
            error = if (ok) "" else optCleanString(obj, "error", "logs_error"),
        )
    }

    fun parseActionJson(rawJson: String, httpOk: Boolean): LocalServerActionResult {
        val obj = try {
            JSONObject(rawJson)
        } catch (_: Exception) {
            return LocalServerActionResult(
                ok = httpOk,
                message = if (httpOk) "ok" else "invalid_json",
            )
        }
        val ok = obj.optBoolean("ok", httpOk)
        val msg = optCleanString(obj, "message", "").ifBlank {
            optCleanString(obj, "error", if (ok) "ok" else "request_failed")
        }
        val serverObj = obj.optJSONObject("server")
            ?: obj.optJSONObject("state")?.optJSONObject("server")
        val mode = optCleanString(obj, "mode", "").ifBlank { null }
        return LocalServerActionResult(
            ok = ok,
            message = msg,
            server = serverObj?.let { parseBotStatus(it) },
            mode = mode,
        )
    }

    suspend fun fetchState(
        baseUrl: String = BASE_URL,
        refreshEnv: Boolean = false,
    ): LocalNodeState = withContext(Dispatchers.IO) {
        val cleanBase = baseUrl.trimEnd('/')
        val suffix = if (refreshEnv) "/api/state?refresh=1" else "/api/state"
        val request = Request.Builder()
            .url("$cleanBase$suffix")
            .get()
            .build()
        try {
            probeHttpClient.newCall(request).execute().use { resp ->
                val body = resp.body?.string().orEmpty()
                if (!resp.isSuccessful) {
                    return@withContext LocalNodeState(
                        reachable = false,
                        error = "http_${resp.code}",
                    )
                }
                parseStateJson(body)
            }
        } catch (e: Exception) {
            LocalNodeState(
                reachable = false,
                error = e.message?.take(120) ?: e.javaClass.simpleName,
            )
        }
    }

    suspend fun fetchConfig(
        baseUrl: String = BASE_URL,
    ): LocalServerConfigResult = withContext(Dispatchers.IO) {
        val cleanBase = baseUrl.trimEnd('/')
        val request = Request.Builder()
            .url("$cleanBase/api/server/config")
            .get()
            .build()
        try {
            probeHttpClient.newCall(request).execute().use { resp ->
                val body = resp.body?.string().orEmpty()
                val parsed = parseConfigJson(body)
                if (!resp.isSuccessful) {
                    return@withContext LocalServerConfigResult(
                        ok = false,
                        error = parsed.error.ifBlank { "http_${resp.code}" },
                    )
                }
                parsed
            }
        } catch (e: Exception) {
            LocalServerConfigResult(
                ok = false,
                error = e.message?.take(120) ?: e.javaClass.simpleName,
            )
        }
    }

    suspend fun saveConfig(
        appId: String,
        appSecret: String? = null,
        backend: String = "agy",
        unifiedBrain: Boolean = false,
        ownerOpenIds: List<String> = emptyList(),
        androidGatewayEnabled: Boolean = false,
        androidGatewayPort: Int = 8766,
        androidGatewayPublicWsUrl: String = "",
        baseUrl: String = BASE_URL,
    ): LocalServerConfigResult = withContext(Dispatchers.IO) {
        val normalizedBackend = backend.trim().lowercase(Locale.US)
        if (normalizedBackend !in VALID_BACKENDS) {
            return@withContext LocalServerConfigResult(
                ok = false,
                error = "invalid_backend:$normalizedBackend",
            )
        }
        val payload = buildSaveConfigPayload(
            appId = appId,
            appSecret = appSecret,
            backend = normalizedBackend,
            unifiedBrain = unifiedBrain,
            ownerOpenIds = ownerOpenIds,
            androidGatewayEnabled = androidGatewayEnabled,
            androidGatewayPort = androidGatewayPort,
            androidGatewayPublicWsUrl = androidGatewayPublicWsUrl,
        )
        val cleanBase = baseUrl.trimEnd('/')
        val request = Request.Builder()
            .url("$cleanBase/api/server/config")
            .post(payload.toString().toRequestBody(jsonMediaType))
            .build()
        try {
            actionHttpClient.newCall(request).execute().use { resp ->
                val body = resp.body?.string().orEmpty()
                val parsed = parseConfigJson(body)
                if (!resp.isSuccessful) {
                    return@withContext LocalServerConfigResult(
                        ok = false,
                        error = parsed.error.ifBlank { "http_${resp.code}" },
                    )
                }
                parsed
            }
        } catch (e: Exception) {
            LocalServerConfigResult(
                ok = false,
                error = e.message?.take(120) ?: e.javaClass.simpleName,
            )
        }
    }

    suspend fun fetchLogs(
        baseUrl: String = BASE_URL,
        limit: Int = 120,
    ): LocalLogsResult = withContext(Dispatchers.IO) {
        val cleanBase = baseUrl.trimEnd('/')
        val safeLimit = limit.coerceIn(1, 200)
        val request = Request.Builder()
            .url("$cleanBase/api/server/logs?limit=$safeLimit")
            .get()
            .build()
        try {
            probeHttpClient.newCall(request).execute().use { resp ->
                val body = resp.body?.string().orEmpty()
                if (!resp.isSuccessful) {
                    return@withContext LocalLogsResult(ok = false, error = "http_${resp.code}")
                }
                parseLogsJson(body)
            }
        } catch (e: Exception) {
            LocalLogsResult(
                ok = false,
                error = e.message?.take(120) ?: e.javaClass.simpleName,
            )
        }
    }

    suspend fun startServer(baseUrl: String = BASE_URL): LocalServerActionResult =
        postJsonAction(baseUrl = baseUrl, path = "/api/server/start", payload = JSONObject())

    suspend fun stopServer(baseUrl: String = BASE_URL): LocalServerActionResult =
        postJsonAction(baseUrl = baseUrl, path = "/api/server/stop", payload = JSONObject())

    suspend fun setMode(mode: String, baseUrl: String = BASE_URL): LocalServerActionResult {
        val normalized = mode.trim().lowercase(Locale.US)
        if (normalized !in VALID_MODES) {
            return LocalServerActionResult(ok = false, message = "invalid_mode:$normalized")
        }
        return postJsonAction(
            baseUrl = baseUrl,
            path = "/api/mode",
            payload = JSONObject().put("mode", normalized),
        )
    }

    private suspend fun postJsonAction(
        baseUrl: String,
        path: String,
        payload: JSONObject,
    ): LocalServerActionResult = withContext(Dispatchers.IO) {
        val cleanBase = baseUrl.trimEnd('/')
        val request = Request.Builder()
            .url("$cleanBase$path")
            .post(payload.toString().toRequestBody(jsonMediaType))
            .build()
        try {
            actionHttpClient.newCall(request).execute().use { resp ->
                val body = resp.body?.string().orEmpty()
                parseActionJson(body, httpOk = resp.isSuccessful)
            }
        } catch (e: Exception) {
            LocalServerActionResult(
                ok = false,
                message = e.message?.take(120) ?: e.javaClass.simpleName,
            )
        }
    }

    fun isPackageInstalled(context: Context, packageName: String): Boolean {
        return try {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
                context.packageManager.getPackageInfo(
                    packageName,
                    PackageManager.PackageInfoFlags.of(0L),
                )
            } else {
                @Suppress("DEPRECATION")
                context.packageManager.getPackageInfo(packageName, 0)
            }
            true
        } catch (_: PackageManager.NameNotFoundException) {
            false
        } catch (_: Exception) {
            false
        }
    }

    fun hasTermuxRunCommandPermission(context: Context): Boolean =
        ContextCompat.checkSelfPermission(context, TERMUX_RUN_COMMAND_PERMISSION) ==
            PackageManager.PERMISSION_GRANTED

    fun buildTermuxRunCommandIntent(): Intent = Intent().apply {
        action = TERMUX_RUN_COMMAND_ACTION
        setClassName(TERMUX_PACKAGE, TERMUX_RUN_COMMAND_SERVICE)
        putExtra("com.termux.RUN_COMMAND_PATH", TERMUX_BASH_PATH)
        putExtra(
            "com.termux.RUN_COMMAND_ARGUMENTS",
            arrayOf("-lc", TERMUX_LAUNCH_CMD),
        )
        putExtra("com.termux.RUN_COMMAND_BACKGROUND", true)
    }

    fun launchTermuxNode(context: Context): TermuxLaunchResult {
        if (!isPackageInstalled(context, TERMUX_PACKAGE)) {
            return TermuxLaunchResult.NotInstalled
        }
        val intent = buildTermuxRunCommandIntent()
        return try {
            val started = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                context.startForegroundService(intent)
            } else {
                context.startService(intent)
            }
            if (started != null) {
                TermuxLaunchResult.Launched
            } else {
                TermuxLaunchResult.Failed("termux_service_not_found")
            }
        } catch (se: SecurityException) {
            TermuxLaunchResult.PermissionDenied(se.message?.take(160).orEmpty())
        } catch (e: Exception) {
            TermuxLaunchResult.Failed(e.message?.take(160) ?: e.javaClass.simpleName)
        }
    }

    fun openTermuxApp(context: Context): Boolean {
        val launchIntent = context.packageManager.getLaunchIntentForPackage(TERMUX_PACKAGE)
            ?: return false
        launchIntent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        return runCatching { context.startActivity(launchIntent) }.isSuccess
    }

    private fun parseBotStatus(obj: JSONObject?): LocalBotStatus {
        if (obj == null) return LocalBotStatus()
        return LocalBotStatus(
            running = obj.optBoolean("running", false),
            pid = optNullableInt(obj, "pid"),
            exitCode = optNullableInt(obj, "exit_code"),
            uptimeSecs = optNullableLong(obj, "uptime_secs"),
            configExists = obj.optBoolean("config_exists", false),
            botPyExists = obj.optBoolean("bot_py_exists", false),
            hasAppSecret = obj.optBoolean("has_app_secret", false),
        )
    }

    private fun parseEnvStatus(obj: JSONObject?): LocalEnvStatus {
        if (obj == null) return LocalEnvStatus()
        return LocalEnvStatus(
            isTermux = obj.optBoolean("is_termux", false),
            termuxApiReady = obj.optBoolean("termux_api_ready", false),
            adbInstalled = obj.optBoolean("adb_installed", false),
            adbConnected = obj.optBoolean("adb_connected", false),
            pythonVersion = optCleanString(obj, "python_version", ""),
        )
    }

    private fun parseStringList(arr: JSONArray?): List<String> {
        if (arr == null || arr.length() == 0) return emptyList()
        val out = ArrayList<String>(arr.length())
        for (i in 0 until arr.length()) {
            if (!arr.isNull(i)) {
                val line = arr.optString(i, "")
                if (line.isNotEmpty()) out.add(line)
            }
        }
        return out
    }

    private fun optCleanString(obj: JSONObject, key: String, fallback: String = ""): String {
        if (!obj.has(key) || obj.isNull(key)) return fallback
        return obj.optString(key, fallback)
    }

    private fun optNullableInt(obj: JSONObject, key: String): Int? {
        if (!obj.has(key) || obj.isNull(key)) return null
        val raw = obj.opt(key) ?: return null
        return when (raw) {
            is Number -> raw.toInt()
            is String -> raw.trim().toIntOrNull()
            else -> null
        }
    }

    private fun optNullableLong(obj: JSONObject, key: String): Long? {
        if (!obj.has(key) || obj.isNull(key)) return null
        val raw = obj.opt(key) ?: return null
        return when (raw) {
            is Number -> raw.toLong()
            is String -> raw.trim().toLongOrNull()
            else -> null
        }
    }
}
