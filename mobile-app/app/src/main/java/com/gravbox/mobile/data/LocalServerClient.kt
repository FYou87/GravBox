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
import java.net.URLEncoder
import java.util.Locale
import java.util.concurrent.TimeUnit

data class LocalBotStatus(
    val botId: String = "default",
    val running: Boolean = false,
    val pid: Int? = null,
    val exitCode: Int? = null,
    val uptimeSecs: Long? = null,
    val configExists: Boolean = false,
    val botPyExists: Boolean = false,
    val hasAppSecret: Boolean = false,
    val needsRestart: Boolean = false,
)

data class ManagedBotSummary(
    val botId: String = "default",
    val isDefault: Boolean = true,
    val name: String = "Primary Bot",
    val botHandle: String = "",
    val botAliases: List<String> = emptyList(),
    val backend: String = "agy",
    val appId: String = "",
    val hasAppSecret: Boolean = false,
    val hasApiKey: Boolean = false,
    val ownerOpenIds: List<String> = emptyList(),
    val unifiedBrain: Boolean = false,
    val androidGatewayEnabled: Boolean = false,
    val androidGatewayPort: Int = 8766,
    val running: Boolean = false,
    val pid: Int? = null,
    val exitCode: Int? = null,
    val uptimeSecs: Long? = null,
    val configExists: Boolean = false,
    val needsRestart: Boolean = false,
    val pluginsEnabledCount: Int = 0,
    val pluginsTotalCount: Int = 0,
) {
    val isConfigReady: Boolean
        get() = configExists && appId.isNotBlank() && hasAppSecret
}

data class BackendProbeInfo(
    val id: String,
    val displayName: String,
    val installed: Boolean = false,
    val binPath: String = "",
    val authReady: Boolean = false,
    val authStatus: String = "unknown",
    val authDetail: String = "",
    val email: String = "",
    val hasApiKey: Boolean = false,
    val apiKeyEnv: String = "",
    val oauthCmd: String = "",
    val installCmd: String = "",
)

data class LocalAuthSessionState(
    val ok: Boolean,
    val sessionId: String = "",
    val backend: String = "",
    val running: Boolean = false,
    val exitCode: Int? = null,
    val authUrl: String = "",
    val email: String = "",
    val authReady: Boolean = false,
    val lines: List<String> = emptyList(),
    val error: String = "",
)

data class LocalPluginInfo(
    val id: String,
    val name: String,
    val version: String = "1.0.0",
    val scope: String = "owner",
    val commands: List<String> = emptyList(),
    val description: String = "",
    val hasAgentInstructions: Boolean = false,
    val installed: Boolean = false,
    val hasTemplate: Boolean = false,
    val enabled: Boolean = false,
    val source: String = "builtin",
    val configJson: String = "{}",
)

data class LocalEnvStatus(
    val isTermux: Boolean = false,
    // Kept optional for backwards compatibility with older servers; GravBox APK does not require Termux:API.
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
    val bots: List<ManagedBotSummary> = emptyList(),
    val runningBotsCount: Int = 0,
    val knownOwnerOpenIds: List<String> = emptyList(),
    val environment: LocalEnvStatus = LocalEnvStatus(),
    val recentLogs: List<String> = emptyList(),
    val error: String = "",
)

data class LocalServerConfig(
    val botId: String = "default",
    val name: String = "Primary Bot",
    val botHandle: String = "",
    val botAliases: List<String> = emptyList(),
    val sandboxMode: String = "local",
    val backend: String = "agy",
    val appId: String = "",
    val hasAppSecret: Boolean = false,
    val hasApiKey: Boolean = false,
    val apiKeyEnv: String = "",
    val unifiedBrain: Boolean = false,
    val ownerOpenIds: List<String> = emptyList(),
    val androidGatewayEnabled: Boolean = false,
    val androidGatewayPort: Int = 8766,
    val androidGatewayPublicWsUrl: String = "",
    val agentDiscovery: Boolean = true,
)

data class LocalServerConfigResult(
    val ok: Boolean,
    val config: LocalServerConfig = LocalServerConfig(),
    val bots: List<ManagedBotSummary>? = null,
    val error: String = "",
)

data class LocalServerActionResult(
    val ok: Boolean,
    val message: String = "",
    val server: LocalBotStatus? = null,
    val bots: List<ManagedBotSummary>? = null,
    val mode: String? = null,
)

data class LocalBotMutationResult(
    val ok: Boolean,
    val bot: ManagedBotSummary? = null,
    val config: LocalServerConfig? = null,
    val bots: List<ManagedBotSummary> = emptyList(),
    val error: String = "",
)

data class LocalBackendsResult(
    val ok: Boolean,
    val botId: String = "default",
    val backends: List<BackendProbeInfo> = emptyList(),
    val error: String = "",
)

data class LocalPluginsResult(
    val ok: Boolean,
    val botId: String = "default",
    val botRunning: Boolean = false,
    val needsRestart: Boolean = false,
    val hotReloaded: Boolean = false,
    val agentDiscovery: Boolean = true,
    val plugins: List<LocalPluginInfo> = emptyList(),
    val error: String = "",
)

data class LocalLogsResult(
    val ok: Boolean,
    val botId: String = "default",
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
 * (local multi-bot GravBox Feishu server, backend auth probes, and plugin manager running inside Termux).
 */
object LocalServerClient {
    const val DEFAULT_HOST = "127.0.0.1"
    const val DEFAULT_PORT = 8765
    const val BASE_URL = "http://$DEFAULT_HOST:$DEFAULT_PORT"
    const val DEFAULT_BOT_ID = "default"

    const val TERMUX_PACKAGE = "com.termux"
    const val TERMUX_GITHUB_RELEASES_URL = "https://github.com/termux/termux-app/releases/latest"
    const val TERMUX_RUN_COMMAND_ACTION = "com.termux.RUN_COMMAND"
    const val TERMUX_RUN_COMMAND_SERVICE = "com.termux.app.RunCommandService"
    const val TERMUX_RUN_COMMAND_PERMISSION = "com.termux.permission.RUN_COMMAND"
    const val TERMUX_BASH_PATH = "/data/data/com.termux/files/usr/bin/bash"
    const val TERMUX_LAUNCH_CMD = "cd ~/GravBox && ./start_termux.sh --with-pwa"

    const val SETUP_INSTALL_CMD =
        "pkg update -y && pkg install -y git && git clone https://github.com/FYou87/GravBox.git ~/GravBox && cd ~/GravBox && bash scripts/install_termux.sh"
    const val SETUP_EXTERNAL_APPS_CMD =
        "mkdir -p ~/.termux && grep -q '^allow-external-apps' ~/.termux/termux.properties 2>/dev/null || echo 'allow-external-apps = true' >> ~/.termux/termux.properties && termux-reload-settings"

    val VALID_MODES: Set<String> = setOf("peripheral", "server", "dual")
    val VALID_BACKENDS: List<String> = listOf("agy", "opencode", "claude", "codex", "zcode", "dsh")

    private val OWNER_SPLIT_REGEX = Regex("[\\s,;，；]+")
    private val ALIAS_SPLIT_REGEX = Regex("[,;，；\\n]+")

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
            .readTimeout(10, TimeUnit.SECONDS)
            .callTimeout(12, TimeUnit.SECONDS)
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

    fun parseBotAliases(raw: String): List<String> =
        raw.split(ALIAS_SPLIT_REGEX)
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

        val serverStatus = parseBotStatus(obj.optJSONObject("server"))
        val envStatus = parseEnvStatus(obj.optJSONObject("environment"))
        val parsedBots = parseBotsArray(obj.optJSONArray("bots"))
        val effectiveBots = if (parsedBots.isNotEmpty()) {
            parsedBots
        } else {
            listOf(
                ManagedBotSummary(
                    botId = DEFAULT_BOT_ID,
                    isDefault = true,
                    name = "Primary Bot",
                    hasAppSecret = serverStatus.hasAppSecret,
                    running = serverStatus.running,
                    pid = serverStatus.pid,
                    exitCode = serverStatus.exitCode,
                    uptimeSecs = serverStatus.uptimeSecs,
                    configExists = serverStatus.configExists,
                    needsRestart = serverStatus.needsRestart,
                ),
            )
        }
        val runningCount = if (obj.has("running_bots_count")) {
            obj.optInt("running_bots_count", 0)
        } else {
            effectiveBots.count { it.running }
        }

        return LocalNodeState(
            reachable = true,
            mode = optCleanString(obj, "mode", "peripheral").lowercase(Locale.US),
            connectionStatus = optCleanString(obj, "connection_status", "disconnected"),
            deviceName = optCleanString(obj, "device_name", ""),
            paired = obj.optBoolean("paired", false),
            paused = obj.optBoolean("paused", false),
            appVersion = optCleanString(obj, "app_version", ""),
            platform = optCleanString(obj, "platform", ""),
            server = serverStatus,
            bots = effectiveBots,
            runningBotsCount = runningCount,
            knownOwnerOpenIds = parseStringList(obj.optJSONArray("known_owner_open_ids")),
            environment = envStatus,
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
        val parsed = parseConfigObject(cfgObj)
        val botsArr = obj.optJSONArray("bots")?.let { parseBotsArray(it) }
        return LocalServerConfigResult(ok = true, config = parsed, bots = botsArr)
    }

    private fun parseConfigObject(cfgObj: JSONObject): LocalServerConfig {
        val agObj = cfgObj.optJSONObject("android_gateway")
        val plugObj = cfgObj.optJSONObject("plugins")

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

        val botId = optCleanString(cfgObj, "bot_id", DEFAULT_BOT_ID).trim().ifBlank { DEFAULT_BOT_ID }
        val aliases = parseStringList(cfgObj.optJSONArray("bot_aliases"))
            .map { it.trim() }
            .filter { it.isNotEmpty() }
            .distinct()
        return LocalServerConfig(
            botId = botId,
            name = optCleanString(cfgObj, "name", if (botId == DEFAULT_BOT_ID) "Primary Bot" else botId).trim(),
            botHandle = optCleanString(cfgObj, "bot_handle", "").trim(),
            botAliases = aliases,
            sandboxMode = optCleanString(cfgObj, "sandbox_mode", "local").trim().ifBlank { "local" },
            backend = backend,
            appId = optCleanString(cfgObj, "app_id", "").trim(),
            hasAppSecret = cfgObj.optBoolean("has_app_secret", false),
            hasApiKey = cfgObj.optBoolean("has_api_key", false),
            apiKeyEnv = optCleanString(cfgObj, "api_key_env", "").trim(),
            unifiedBrain = cfgObj.optBoolean("unified_brain", false),
            ownerOpenIds = owners,
            androidGatewayEnabled = agEnabled,
            androidGatewayPort = agPort,
            androidGatewayPublicWsUrl = agPublicWsUrl,
            agentDiscovery = plugObj?.optBoolean("agent_discovery", true) ?: true,
        )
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
        botId: String = DEFAULT_BOT_ID,
        name: String? = null,
        botHandle: String? = null,
        botAliases: List<String>? = null,
        apiKey: String? = null,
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
            .put("bot_id", botId.trim().ifBlank { DEFAULT_BOT_ID })
            .put("sandbox_mode", "local")
            .put("backend", normalizedBackend)
            .put("app_id", appId.trim())
            .put("unified_brain", unifiedBrain)
            .put("owner_open_ids", ownersArray)
            .put("android_gateway", gatewayObj)

        val trimmedName = name?.trim().orEmpty()
        if (trimmedName.isNotEmpty()) {
            payload.put("name", trimmedName)
        }
        if (botHandle != null) {
            payload.put("bot_handle", botHandle.trim())
        }
        if (botAliases != null) {
            val aliasesArr = JSONArray()
            botAliases.map { it.trim() }.filter { it.isNotEmpty() }.distinct().forEach { aliasesArr.put(it) }
            payload.put("bot_aliases", aliasesArr)
        }
        val trimmedSecret = appSecret?.trim().orEmpty()
        if (trimmedSecret.isNotEmpty()) {
            payload.put("app_secret", trimmedSecret)
        }
        val trimmedApiKey = apiKey?.trim().orEmpty()
        if (trimmedApiKey.isNotEmpty()) {
            payload.put("api_key", trimmedApiKey)
        }
        return payload
    }

    fun parseBackendsJson(rawJson: String): LocalBackendsResult {
        val obj = try {
            JSONObject(rawJson)
        } catch (_: Exception) {
            return LocalBackendsResult(ok = false, error = "invalid_json")
        }
        if (obj.has("ok") && !obj.optBoolean("ok", true)) {
            return LocalBackendsResult(ok = false, error = optCleanString(obj, "error", "backends_error"))
        }
        val arr = obj.optJSONArray("backends")
        val list = ArrayList<BackendProbeInfo>()
        if (arr != null) {
            for (i in 0 until arr.length()) {
                val b = arr.optJSONObject(i) ?: continue
                val id = optCleanString(b, "id", "").trim()
                if (id.isEmpty()) continue
                list.add(
                    BackendProbeInfo(
                        id = id,
                        displayName = optCleanString(b, "display_name", id),
                        installed = b.optBoolean("installed", false),
                        binPath = optCleanString(b, "bin_path", ""),
                        authReady = b.optBoolean("auth_ready", false),
                        authStatus = optCleanString(b, "auth_status", "unknown"),
                        authDetail = optCleanString(b, "auth_detail", ""),
                        email = optCleanString(b, "email", ""),
                        hasApiKey = b.optBoolean("has_api_key", false),
                        apiKeyEnv = optCleanString(b, "api_key_env", ""),
                        oauthCmd = optCleanString(b, "oauth_cmd", ""),
                        installCmd = optCleanString(b, "install_cmd", ""),
                    ),
                )
            }
        }
        return LocalBackendsResult(
            ok = true,
            botId = optCleanString(obj, "bot_id", DEFAULT_BOT_ID),
            backends = list,
        )
    }

    fun parseAuthSessionJson(rawJson: String, httpOk: Boolean = true): LocalAuthSessionState {
        val obj = try {
            JSONObject(rawJson)
        } catch (_: Exception) {
            return LocalAuthSessionState(ok = false, error = "invalid_json")
        }
        val ok = obj.optBoolean("ok", httpOk)
        if (!ok) {
            return LocalAuthSessionState(
                ok = false,
                error = optCleanString(obj, "error", "auth_error"),
            )
        }
        return LocalAuthSessionState(
            ok = true,
            sessionId = optCleanString(obj, "session_id", ""),
            backend = optCleanString(obj, "backend", ""),
            running = obj.optBoolean("running", false),
            exitCode = optNullableInt(obj, "exit_code"),
            authUrl = optCleanString(obj, "auth_url", ""),
            email = optCleanString(obj, "email", ""),
            authReady = obj.optBoolean("auth_ready", false),
            lines = parseStringList(obj.optJSONArray("lines")),
        )
    }

    fun parsePluginsJson(rawJson: String): LocalPluginsResult {
        val obj = try {
            JSONObject(rawJson)
        } catch (_: Exception) {
            return LocalPluginsResult(ok = false, error = "invalid_json")
        }
        if (obj.has("ok") && !obj.optBoolean("ok", true)) {
            return LocalPluginsResult(ok = false, error = optCleanString(obj, "error", "plugins_error"))
        }
        val arr = obj.optJSONArray("plugins")
        val list = ArrayList<LocalPluginInfo>()
        if (arr != null) {
            for (i in 0 until arr.length()) {
                val p = arr.optJSONObject(i) ?: continue
                val id = optCleanString(p, "id", "").trim()
                if (id.isEmpty()) continue
                val cfgObj = p.optJSONObject("config")
                val cfgPretty = if (cfgObj != null && cfgObj.length() > 0) cfgObj.toString(2) else "{}"
                list.add(
                    LocalPluginInfo(
                        id = id,
                        name = optCleanString(p, "name", id),
                        version = optCleanString(p, "version", "1.0.0"),
                        scope = optCleanString(p, "scope", "owner").lowercase(Locale.US),
                        commands = parseStringList(p.optJSONArray("commands")),
                        description = optCleanString(p, "description", ""),
                        hasAgentInstructions = p.optBoolean("has_agent_instructions", false),
                        installed = p.optBoolean("installed", false),
                        hasTemplate = p.optBoolean("has_template", false),
                        enabled = p.optBoolean("enabled", false),
                        source = optCleanString(p, "source", "builtin"),
                        configJson = cfgPretty,
                    ),
                )
            }
        }
        return LocalPluginsResult(
            ok = true,
            botId = optCleanString(obj, "bot_id", DEFAULT_BOT_ID),
            botRunning = obj.optBoolean("bot_running", false),
            needsRestart = obj.optBoolean("needs_restart", false),
            hotReloaded = obj.optBoolean("hot_reloaded", false),
            agentDiscovery = obj.optBoolean("agent_discovery", true),
            plugins = list,
        )
    }

    fun parseBotMutationJson(rawJson: String, httpOk: Boolean): LocalBotMutationResult {
        val obj = try {
            JSONObject(rawJson)
        } catch (_: Exception) {
            return LocalBotMutationResult(ok = false, error = "invalid_json")
        }
        val ok = obj.optBoolean("ok", httpOk)
        if (!ok) {
            return LocalBotMutationResult(
                ok = false,
                error = optCleanString(obj, "error", "request_failed"),
            )
        }
        val botObj = obj.optJSONObject("bot")?.let { parseBotSummary(it) }
        val cfgObj = obj.optJSONObject("config")?.let { parseConfigObject(it) }
        val botsList = parseBotsArray(obj.optJSONArray("bots"))
        return LocalBotMutationResult(
            ok = true,
            bot = botObj,
            config = cfgObj,
            bots = botsList,
        )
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
            botId = optCleanString(obj, "bot_id", DEFAULT_BOT_ID),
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
        val botsArr = obj.optJSONArray("bots")?.let { parseBotsArray(it) }
        val mode = optCleanString(obj, "mode", "").ifBlank { null }
        return LocalServerActionResult(
            ok = ok,
            message = msg,
            server = serverObj?.let { parseBotStatus(it) },
            bots = botsArr,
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
        botId: String = DEFAULT_BOT_ID,
        baseUrl: String = BASE_URL,
    ): LocalServerConfigResult = withContext(Dispatchers.IO) {
        val cleanBase = baseUrl.trimEnd('/')
        val qBot = URLEncoder.encode(botId.ifBlank { DEFAULT_BOT_ID }, "UTF-8")
        val request = Request.Builder()
            .url("$cleanBase/api/server/config?bot_id=$qBot")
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
        botId: String = DEFAULT_BOT_ID,
        name: String? = null,
        botHandle: String? = null,
        botAliases: List<String>? = null,
        apiKey: String? = null,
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
            botId = botId,
            name = name,
            botHandle = botHandle,
            botAliases = botAliases,
            apiKey = apiKey,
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

    suspend fun createBot(
        name: String,
        backend: String,
        appId: String = "",
        appSecret: String? = null,
        apiKey: String? = null,
        botHandle: String = "",
        botAliases: List<String> = emptyList(),
        ownerOpenIds: List<String> = emptyList(),
        unifiedBrain: Boolean = false,
        androidGatewayEnabled: Boolean = false,
        androidGatewayPort: Int = 8766,
        baseUrl: String = BASE_URL,
    ): LocalBotMutationResult = withContext(Dispatchers.IO) {
        val normalizedBackend = backend.trim().lowercase(Locale.US).ifBlank { "agy" }
        val payload = buildSaveConfigPayload(
            appId = appId,
            appSecret = appSecret,
            backend = normalizedBackend,
            unifiedBrain = unifiedBrain,
            ownerOpenIds = ownerOpenIds,
            androidGatewayEnabled = androidGatewayEnabled,
            androidGatewayPort = androidGatewayPort,
            botId = "",
            name = name,
            botHandle = botHandle,
            botAliases = botAliases,
            apiKey = apiKey,
        ).apply {
            remove("bot_id")
        }
        val cleanBase = baseUrl.trimEnd('/')
        val request = Request.Builder()
            .url("$cleanBase/api/bots")
            .post(payload.toString().toRequestBody(jsonMediaType))
            .build()
        try {
            actionHttpClient.newCall(request).execute().use { resp ->
                val body = resp.body?.string().orEmpty()
                parseBotMutationJson(body, httpOk = resp.isSuccessful)
            }
        } catch (e: Exception) {
            LocalBotMutationResult(
                ok = false,
                error = e.message?.take(120) ?: e.javaClass.simpleName,
            )
        }
    }

    suspend fun deleteBot(
        botId: String,
        baseUrl: String = BASE_URL,
    ): LocalBotMutationResult = withContext(Dispatchers.IO) {
        val cleanBase = baseUrl.trimEnd('/')
        val payload = JSONObject().put("bot_id", botId.trim())
        val request = Request.Builder()
            .url("$cleanBase/api/bots/delete")
            .post(payload.toString().toRequestBody(jsonMediaType))
            .build()
        try {
            actionHttpClient.newCall(request).execute().use { resp ->
                val body = resp.body?.string().orEmpty()
                parseBotMutationJson(body, httpOk = resp.isSuccessful)
            }
        } catch (e: Exception) {
            LocalBotMutationResult(
                ok = false,
                error = e.message?.take(120) ?: e.javaClass.simpleName,
            )
        }
    }

    suspend fun fetchBackends(
        botId: String = DEFAULT_BOT_ID,
        refresh: Boolean = false,
        baseUrl: String = BASE_URL,
    ): LocalBackendsResult = withContext(Dispatchers.IO) {
        val cleanBase = baseUrl.trimEnd('/')
        val qBot = URLEncoder.encode(botId.ifBlank { DEFAULT_BOT_ID }, "UTF-8")
        val ref = if (refresh) "&refresh=1" else ""
        val request = Request.Builder()
            .url("$cleanBase/api/backends?bot_id=$qBot$ref")
            .get()
            .build()
        try {
            actionHttpClient.newCall(request).execute().use { resp ->
                val body = resp.body?.string().orEmpty()
                if (!resp.isSuccessful) {
                    return@withContext LocalBackendsResult(ok = false, error = "http_${resp.code}")
                }
                parseBackendsJson(body)
            }
        } catch (e: Exception) {
            LocalBackendsResult(
                ok = false,
                error = e.message?.take(120) ?: e.javaClass.simpleName,
            )
        }
    }

    suspend fun startAuthSession(
        backend: String,
        baseUrl: String = BASE_URL,
    ): LocalAuthSessionState = withContext(Dispatchers.IO) {
        val cleanBase = baseUrl.trimEnd('/')
        val payload = JSONObject().put("backend", backend.trim().lowercase(Locale.US))
        val request = Request.Builder()
            .url("$cleanBase/api/auth/start")
            .post(payload.toString().toRequestBody(jsonMediaType))
            .build()
        try {
            actionHttpClient.newCall(request).execute().use { resp ->
                parseAuthSessionJson(resp.body?.string().orEmpty(), httpOk = resp.isSuccessful)
            }
        } catch (e: Exception) {
            LocalAuthSessionState(ok = false, error = e.message?.take(120) ?: e.javaClass.simpleName)
        }
    }

    suspend fun pollAuthSession(
        sessionId: String,
        baseUrl: String = BASE_URL,
    ): LocalAuthSessionState = withContext(Dispatchers.IO) {
        val cleanBase = baseUrl.trimEnd('/')
        val qSid = URLEncoder.encode(sessionId.trim(), "UTF-8")
        val request = Request.Builder()
            .url("$cleanBase/api/auth/status?session_id=$qSid")
            .get()
            .build()
        try {
            probeHttpClient.newCall(request).execute().use { resp ->
                parseAuthSessionJson(resp.body?.string().orEmpty(), httpOk = resp.isSuccessful)
            }
        } catch (e: Exception) {
            LocalAuthSessionState(ok = false, error = e.message?.take(120) ?: e.javaClass.simpleName)
        }
    }

    suspend fun submitAuthCode(
        sessionId: String,
        code: String,
        baseUrl: String = BASE_URL,
    ): LocalAuthSessionState = withContext(Dispatchers.IO) {
        val cleanBase = baseUrl.trimEnd('/')
        val payload = JSONObject()
            .put("session_id", sessionId.trim())
            .put("code", code.trim())
        val request = Request.Builder()
            .url("$cleanBase/api/auth/submit")
            .post(payload.toString().toRequestBody(jsonMediaType))
            .build()
        try {
            actionHttpClient.newCall(request).execute().use { resp ->
                parseAuthSessionJson(resp.body?.string().orEmpty(), httpOk = resp.isSuccessful)
            }
        } catch (e: Exception) {
            LocalAuthSessionState(ok = false, error = e.message?.take(120) ?: e.javaClass.simpleName)
        }
    }

    suspend fun cancelAuthSession(
        sessionId: String,
        baseUrl: String = BASE_URL,
    ): Boolean = withContext(Dispatchers.IO) {
        val cleanBase = baseUrl.trimEnd('/')
        val payload = JSONObject().put("session_id", sessionId.trim())
        val request = Request.Builder()
            .url("$cleanBase/api/auth/cancel")
            .post(payload.toString().toRequestBody(jsonMediaType))
            .build()
        runCatching {
            probeHttpClient.newCall(request).execute().use { it.isSuccessful }
        }.getOrDefault(false)
    }

    suspend fun fetchPlugins(
        botId: String = DEFAULT_BOT_ID,
        baseUrl: String = BASE_URL,
    ): LocalPluginsResult = withContext(Dispatchers.IO) {
        val cleanBase = baseUrl.trimEnd('/')
        val qBot = URLEncoder.encode(botId.ifBlank { DEFAULT_BOT_ID }, "UTF-8")
        val request = Request.Builder()
            .url("$cleanBase/api/plugins?bot_id=$qBot")
            .get()
            .build()
        try {
            probeHttpClient.newCall(request).execute().use { resp ->
                val body = resp.body?.string().orEmpty()
                if (!resp.isSuccessful) {
                    return@withContext LocalPluginsResult(ok = false, error = "http_${resp.code}")
                }
                parsePluginsJson(body)
            }
        } catch (e: Exception) {
            LocalPluginsResult(
                ok = false,
                error = e.message?.take(120) ?: e.javaClass.simpleName,
            )
        }
    }

    suspend fun togglePlugin(
        pluginId: String,
        enabled: Boolean,
        botId: String = DEFAULT_BOT_ID,
        baseUrl: String = BASE_URL,
    ): LocalPluginsResult = withContext(Dispatchers.IO) {
        val cleanBase = baseUrl.trimEnd('/')
        val payload = JSONObject()
            .put("bot_id", botId.ifBlank { DEFAULT_BOT_ID })
            .put("plugin_id", pluginId.trim())
            .put("enabled", enabled)
        val request = Request.Builder()
            .url("$cleanBase/api/plugins/toggle")
            .post(payload.toString().toRequestBody(jsonMediaType))
            .build()
        try {
            actionHttpClient.newCall(request).execute().use { resp ->
                val body = resp.body?.string().orEmpty()
                val parsed = parsePluginsJson(body)
                if (!resp.isSuccessful) {
                    return@withContext LocalPluginsResult(
                        ok = false,
                        error = parsed.error.ifBlank { "http_${resp.code}" },
                    )
                }
                parsed
            }
        } catch (e: Exception) {
            LocalPluginsResult(
                ok = false,
                error = e.message?.take(120) ?: e.javaClass.simpleName,
            )
        }
    }

    suspend fun updatePluginSettings(
        botId: String = DEFAULT_BOT_ID,
        agentDiscovery: Boolean? = null,
        pluginId: String? = null,
        configObj: JSONObject? = null,
        baseUrl: String = BASE_URL,
    ): LocalPluginsResult = withContext(Dispatchers.IO) {
        val cleanBase = baseUrl.trimEnd('/')
        val payload = JSONObject().put("bot_id", botId.ifBlank { DEFAULT_BOT_ID })
        if (agentDiscovery != null) {
            payload.put("agent_discovery", agentDiscovery)
        }
        if (pluginId != null && configObj != null) {
            payload.put("plugin_id", pluginId.trim())
            payload.put("config", configObj)
        }
        val request = Request.Builder()
            .url("$cleanBase/api/plugins/settings")
            .post(payload.toString().toRequestBody(jsonMediaType))
            .build()
        try {
            actionHttpClient.newCall(request).execute().use { resp ->
                val body = resp.body?.string().orEmpty()
                val parsed = parsePluginsJson(body)
                if (!resp.isSuccessful) {
                    return@withContext LocalPluginsResult(
                        ok = false,
                        error = parsed.error.ifBlank { "http_${resp.code}" },
                    )
                }
                parsed
            }
        } catch (e: Exception) {
            LocalPluginsResult(
                ok = false,
                error = e.message?.take(120) ?: e.javaClass.simpleName,
            )
        }
    }

    suspend fun fetchLogs(
        baseUrl: String = BASE_URL,
        limit: Int = 120,
        botId: String = DEFAULT_BOT_ID,
    ): LocalLogsResult = withContext(Dispatchers.IO) {
        val cleanBase = baseUrl.trimEnd('/')
        val safeLimit = limit.coerceIn(1, 200)
        val qBot = URLEncoder.encode(botId.ifBlank { DEFAULT_BOT_ID }, "UTF-8")
        val request = Request.Builder()
            .url("$cleanBase/api/server/logs?bot_id=$qBot&limit=$safeLimit")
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

    suspend fun startServer(
        botId: String = DEFAULT_BOT_ID,
        baseUrl: String = BASE_URL,
    ): LocalServerActionResult =
        postJsonAction(
            baseUrl = baseUrl,
            path = "/api/server/start",
            payload = JSONObject().put("bot_id", botId.ifBlank { DEFAULT_BOT_ID }),
        )

    suspend fun stopServer(
        botId: String = DEFAULT_BOT_ID,
        baseUrl: String = BASE_URL,
    ): LocalServerActionResult =
        postJsonAction(
            baseUrl = baseUrl,
            path = "/api/server/stop",
            payload = JSONObject().put("bot_id", botId.ifBlank { DEFAULT_BOT_ID }),
        )

    suspend fun restartServer(
        botId: String = DEFAULT_BOT_ID,
        baseUrl: String = BASE_URL,
    ): LocalServerActionResult =
        postJsonAction(
            baseUrl = baseUrl,
            path = "/api/server/restart",
            payload = JSONObject().put("bot_id", botId.ifBlank { DEFAULT_BOT_ID }),
        )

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

    fun buildTermuxRunCommandIntent(
        command: String = TERMUX_LAUNCH_CMD,
        background: Boolean = true,
    ): Intent = Intent().apply {
        action = TERMUX_RUN_COMMAND_ACTION
        setClassName(TERMUX_PACKAGE, TERMUX_RUN_COMMAND_SERVICE)
        putExtra("com.termux.RUN_COMMAND_PATH", TERMUX_BASH_PATH)
        putExtra(
            "com.termux.RUN_COMMAND_ARGUMENTS",
            arrayOf("-lc", command),
        )
        putExtra("com.termux.RUN_COMMAND_BACKGROUND", background)
    }

    fun launchTermuxCommand(
        context: Context,
        command: String,
        background: Boolean = false,
    ): TermuxLaunchResult {
        if (!isPackageInstalled(context, TERMUX_PACKAGE)) {
            return TermuxLaunchResult.NotInstalled
        }
        val wrapped = if (background) {
            command
        } else {
            "export PATH=\"\$HOME/.local/bin:\$PREFIX/bin:\$PATH\"; $command; echo ''; read -n 1 -s -r -p 'Press any key to close...'"
        }
        val intent = buildTermuxRunCommandIntent(command = wrapped, background = background)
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

    fun launchTermuxNode(context: Context): TermuxLaunchResult =
        launchTermuxCommand(context, TERMUX_LAUNCH_CMD, background = true)

    fun openTermuxApp(context: Context): Boolean {
        val launchIntent = context.packageManager.getLaunchIntentForPackage(TERMUX_PACKAGE)
            ?: return false
        launchIntent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        return runCatching { context.startActivity(launchIntent) }.isSuccess
    }

    private fun parseBotsArray(arr: JSONArray?): List<ManagedBotSummary> {
        if (arr == null || arr.length() == 0) return emptyList()
        val out = ArrayList<ManagedBotSummary>(arr.length())
        for (i in 0 until arr.length()) {
            val obj = arr.optJSONObject(i) ?: continue
            out.add(parseBotSummary(obj))
        }
        return out
    }

    private fun parseBotSummary(obj: JSONObject): ManagedBotSummary {
        val botId = optCleanString(obj, "bot_id", DEFAULT_BOT_ID).trim().ifBlank { DEFAULT_BOT_ID }
        return ManagedBotSummary(
            botId = botId,
            isDefault = obj.optBoolean("is_default", botId == DEFAULT_BOT_ID),
            name = optCleanString(obj, "name", if (botId == DEFAULT_BOT_ID) "Primary Bot" else botId),
            botHandle = optCleanString(obj, "bot_handle", ""),
            botAliases = parseStringList(obj.optJSONArray("bot_aliases")),
            backend = optCleanString(obj, "backend", "agy").lowercase(Locale.US).ifBlank { "agy" },
            appId = optCleanString(obj, "app_id", ""),
            hasAppSecret = obj.optBoolean("has_app_secret", false),
            hasApiKey = obj.optBoolean("has_api_key", false),
            ownerOpenIds = parseStringList(obj.optJSONArray("owner_open_ids")),
            unifiedBrain = obj.optBoolean("unified_brain", false),
            androidGatewayEnabled = obj.optBoolean("android_gateway_enabled", false),
            androidGatewayPort = (optNullableInt(obj, "android_gateway_port") ?: 8766).coerceIn(1, 65535),
            running = obj.optBoolean("running", false),
            pid = optNullableInt(obj, "pid"),
            exitCode = optNullableInt(obj, "exit_code"),
            uptimeSecs = optNullableLong(obj, "uptime_secs"),
            configExists = obj.optBoolean("config_exists", false),
            needsRestart = obj.optBoolean("needs_restart", false),
            pluginsEnabledCount = obj.optInt("plugins_enabled_count", 0),
            pluginsTotalCount = obj.optInt("plugins_total_count", 0),
        )
    }

    private fun parseBotStatus(obj: JSONObject?): LocalBotStatus {
        if (obj == null) return LocalBotStatus()
        return LocalBotStatus(
            botId = optCleanString(obj, "bot_id", DEFAULT_BOT_ID),
            running = obj.optBoolean("running", false),
            pid = optNullableInt(obj, "pid"),
            exitCode = optNullableInt(obj, "exit_code"),
            uptimeSecs = optNullableLong(obj, "uptime_secs"),
            configExists = obj.optBoolean("config_exists", false),
            botPyExists = obj.optBoolean("bot_py_exists", false),
            hasAppSecret = obj.optBoolean("has_app_secret", false),
            needsRestart = obj.optBoolean("needs_restart", false),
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
