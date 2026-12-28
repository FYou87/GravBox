package com.gravbox.mobile.ui

import android.app.Activity
import android.content.Intent
import android.graphics.Color
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.net.Uri
import android.text.InputType
import android.text.SpannableStringBuilder
import android.text.Spanned
import android.text.TextUtils
import android.text.style.ForegroundColorSpan
import android.util.TypedValue
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.widget.EditText
import android.widget.FrameLayout
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import com.gravbox.mobile.data.AuditStatus
import com.gravbox.mobile.data.BackendProbeInfo
import com.gravbox.mobile.data.LocalAuthSessionState
import com.gravbox.mobile.data.LocalNodeState
import com.gravbox.mobile.data.LocalPluginInfo
import com.gravbox.mobile.data.LocalPluginsResult
import com.gravbox.mobile.data.LocalServerClient
import com.gravbox.mobile.data.LocalServerConfig
import com.gravbox.mobile.data.ManagedBotSummary
import com.gravbox.mobile.data.TermuxLaunchResult
import dev.liquidglass.components.GlassButtonGroup
import dev.liquidglass.components.GlassButtonSize
import dev.liquidglass.components.GlassDialog
import dev.liquidglass.components.GlassGroupAction
import dev.liquidglass.components.GlassInput
import dev.liquidglass.components.GlassSelect
import dev.liquidglass.components.GlassSwitch
import dev.liquidglass.components.GlassToaster
import dev.liquidglass.core.GlassConfig
import dev.liquidglass.core.GlassIconType
import dev.liquidglass.core.GlassPalette
import dev.liquidglass.core.glassDp
import dev.liquidglass.core.glassDpPx
import dev.liquidglass.core.withAlpha
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import org.json.JSONObject
import java.util.Locale

internal enum class PhoneServerSubTab {
    SETUP,
    PLUGINS,
    LOGS,
}

/**
 * Pure native Android View controller for Mode B ("Phone Server" / local Termux GravBox server):
 * - Always-visible Multi-Bot Instances pool (independent start/stop/restart/delete, shared group bus)
 * - Native 4-Step Add Bot Wizard (1. Agent & CLI check → 2. In-app OAuth / API Key → 3. Feishu & aliases → 4. Admin & exclusive host)
 * - In-app OAuth session bridge (captures OAuth URL, opens browser, accepts pasted callback code)
 * - Dedicated per-bot Plugins tab (built-in templates + custom plugins, toggles, agent_discovery, JSON config)
 * - Per-bot live colored dark-terminal Logs tab
 */
internal class PhoneServerController(
    private val activity: Activity,
    private val scope: CoroutineScope,
    private val getTr: () -> Tr,
    private val requestTermuxPermission: () -> Unit,
    private val onStateChanged: () -> Unit,
    private val onAudit: (action: String, summary: String, status: AuditStatus, code: Int, detail: String) -> Unit,
) {
    var termuxInstalled: Boolean =
        LocalServerClient.isPackageInstalled(activity, LocalServerClient.TERMUX_PACKAGE)
        private set

    var nodeState: LocalNodeState = LocalNodeState()
        private set

    var engineOutdated: Boolean = false
        private set

    var selectedBotId: String = LocalServerClient.DEFAULT_BOT_ID
        private set

    var loadedConfig: LocalServerConfig = LocalServerConfig()
        private set

    var configLoadedOnce: Boolean = false
        private set

    var configDirty: Boolean = false
        private set

    var backendProbes: List<BackendProbeInfo> = emptyList()
        private set

    var isProbingBackends: Boolean = false
        private set

    var pluginsState: LocalPluginsResult = LocalPluginsResult(ok = false)
        private set

    var isPluginsRefreshing: Boolean = false
        private set

    var isProbing: Boolean = false
        private set

    var isLogsRefreshing: Boolean = false
        private set

    var isActionBusy: Boolean = false
        private set

    // Active in-app OAuth session (shared between Edit form and 4-Step Wizard)
    var authSession: LocalAuthSessionState? = null
        private set
    var authCodeDraft: String = ""
    var authBusy: Boolean = false
        private set
    private var authPollJob: Job? = null

    // 4-Step Add Bot Wizard state
    var wizardActive: Boolean = false
        private set
    var wizardStep: Int = 0
        private set
    var wizardNameDraft: String = ""
    var wizardBackend: String = "agy"
    var wizardApiKeyDraft: String = ""
    var wizardApiKeyVisible: Boolean = false
    var wizardAppIdDraft: String = ""
    var wizardAppSecretDraft: String = ""
    var wizardSecretVisible: Boolean = false
    var wizardHandleDraft: String = ""
    var wizardAliasesDraft: String = ""
    var wizardUnifiedBrain: Boolean = false
    var wizardAutoBindAdmin: Boolean = true
    var wizardOwnerIdsDraft: String = ""
    var wizardExclusiveGateway: Boolean = false
    var wizardError: String? = null

    // Form draft values for the currently selected existing bot (secrets stay strictly in memory)
    var botNameDraft: String = ""
    var botHandleDraft: String = ""
    var botAliasesDraft: String = ""
    var appIdDraft: String = ""
    var appSecretDraft: String = ""
    var secretVisible: Boolean = false
    var apiKeyDraft: String = ""
    var apiKeyVisible: Boolean = false
    var ownerIdsDraft: String = ""
    var selectedBackend: String = "agy"
    var unifiedBrain: Boolean = false
    var androidGatewayEnabled: Boolean = false
    var androidGatewayPort: Int = 8766
    var androidGatewayPublicWsUrl: String = ""

    var appIdError: String? = null
    var appSecretError: String? = null
    var feedbackMessage: String? = null
    var feedbackIsError: Boolean = false
    var configFeedbackMessage: String? = null
    var configFeedbackIsError: Boolean = false
    var pluginsFeedbackMessage: String? = null
    var pluginsFeedbackIsError: Boolean = false
    var showOpenTermuxHint: Boolean = false
    var serverLogs: List<String> = emptyList()
        private set

    var termuxHelperExpanded: Boolean = true
    private var termuxHelperUserToggled: Boolean = false
    private var lastReachableForHelper: Boolean? = null

    private var pendingTermuxCmd: Pair<String, Boolean>? = null

    private fun botsList(): List<ManagedBotSummary> = nodeState.bots

    private fun selectedBotSummary(): ManagedBotSummary? =
        nodeState.bots.firstOrNull { it.botId == selectedBotId }
            ?: nodeState.bots.firstOrNull()

    private fun displayBotName(bot: ManagedBotSummary): String {
        val tr = getTr()
        return if (bot.isDefault && (bot.name.isBlank() || bot.name == "Primary Bot")) {
            tr.primaryBotDefaultName
        } else {
            bot.name.ifBlank { bot.botId }
        }
    }

    private fun applyConfigToDraft(cfg: LocalServerConfig) {
        val tr = getTr()
        botNameDraft = if (cfg.botId == LocalServerClient.DEFAULT_BOT_ID && (cfg.name.isBlank() || cfg.name == "Primary Bot")) {
            tr.primaryBotDefaultName
        } else {
            cfg.name.ifBlank { cfg.botId }
        }
        botHandleDraft = cfg.botHandle
        botAliasesDraft = cfg.botAliases.joinToString(", ")
        appIdDraft = cfg.appId
        ownerIdsDraft = cfg.ownerOpenIds.joinToString(", ")
        selectedBackend = if (cfg.backend in LocalServerClient.VALID_BACKENDS) cfg.backend else "agy"
        unifiedBrain = cfg.unifiedBrain
        androidGatewayEnabled = cfg.androidGatewayEnabled
        androidGatewayPort = cfg.androidGatewayPort
        androidGatewayPublicWsUrl = cfg.androidGatewayPublicWsUrl
        configDirty = false
        appIdError = null
        appSecretError = null
    }

    private fun flagMissingCredentials() {
        val tr = getTr()
        val missingId = appIdDraft.trim().isEmpty()
        val missingSecret = appSecretDraft.trim().isEmpty() && !loadedConfig.hasAppSecret
        if (missingId) appIdError = tr.appIdRequiredError
        if (missingSecret) appSecretError = tr.appSecretRequiredError
    }

    fun selectBot(botId: String) {
        val clean = botId.trim().ifBlank { LocalServerClient.DEFAULT_BOT_ID }
        if (selectedBotId == clean && configLoadedOnce) return
        selectedBotId = clean
        configLoadedOnce = false
        configDirty = false
        appSecretDraft = ""
        apiKeyDraft = ""
        secretVisible = false
        apiKeyVisible = false
        appIdError = null
        appSecretError = null
        configFeedbackMessage = null
        pluginsFeedbackMessage = null
        scope.launch {
            loadSelectedBotDetails(refreshBackends = false)
            onStateChanged()
        }
    }

    private suspend fun loadSelectedBotDetails(refreshBackends: Boolean) {
        if (!nodeState.reachable) return
        val cfgRes = LocalServerClient.fetchConfig(botId = selectedBotId)
        if (cfgRes.ok) {
            loadedConfig = cfgRes.config
            configLoadedOnce = true
            if (!configDirty) {
                applyConfigToDraft(cfgRes.config)
            }
        }
        val logsRes = LocalServerClient.fetchLogs(limit = 120, botId = selectedBotId)
        if (logsRes.ok) {
            serverLogs = logsRes.logs
        }
        val plugRes = LocalServerClient.fetchPlugins(botId = selectedBotId)
        if (plugRes.ok) {
            pluginsState = plugRes
            engineOutdated = false
        } else if (plugRes.error == "http_404") {
            engineOutdated = true
        }
        isProbingBackends = true
        onStateChanged()
        val beRes = LocalServerClient.fetchBackends(botId = selectedBotId, refresh = refreshBackends)
        if (beRes.ok) {
            backendProbes = beRes.backends
            engineOutdated = false
        } else if (beRes.error == "http_404") {
            engineOutdated = true
        }
        isProbingBackends = false
    }

    fun refreshAll(forceEnv: Boolean = false, forceReloadConfig: Boolean = false) {
        scope.launch {
            refreshAllSuspend(forceEnv = forceEnv, forceReloadConfig = forceReloadConfig)
        }
    }

    suspend fun refreshAllSuspend(
        forceEnv: Boolean = false,
        forceReloadConfig: Boolean = false,
    ): LocalNodeState {
        termuxInstalled = LocalServerClient.isPackageInstalled(activity, LocalServerClient.TERMUX_PACKAGE)
        isProbing = true
        onStateChanged()

        val state = LocalServerClient.fetchState(refreshEnv = forceEnv)
        nodeState = state

        val wasReachable = lastReachableForHelper
        lastReachableForHelper = state.reachable
        if (state.reachable) {
            if (wasReachable != true) {
                termuxHelperExpanded = false
                termuxHelperUserToggled = false
            }
        } else if (!termuxHelperUserToggled) {
            termuxHelperExpanded = true
        }

        if (state.reachable) {
            if (state.bots.isNotEmpty() && state.bots.none { it.botId == selectedBotId }) {
                selectedBotId = state.bots.first().botId
                configLoadedOnce = false
                configDirty = false
            }
            if (!configLoadedOnce || forceReloadConfig) {
                val cfgRes = LocalServerClient.fetchConfig(botId = selectedBotId)
                if (cfgRes.ok) {
                    loadedConfig = cfgRes.config
                    configLoadedOnce = true
                    if (!configDirty || forceReloadConfig) {
                        applyConfigToDraft(cfgRes.config)
                        if (forceReloadConfig) {
                            appSecretDraft = ""
                            apiKeyDraft = ""
                            secretVisible = false
                            apiKeyVisible = false
                        }
                    }
                }
            }
            val logsRes = LocalServerClient.fetchLogs(limit = 120, botId = selectedBotId)
            if (logsRes.ok) {
                serverLogs = logsRes.logs
            } else if (selectedBotId == LocalServerClient.DEFAULT_BOT_ID && state.recentLogs.isNotEmpty()) {
                serverLogs = state.recentLogs
            }
            val plugRes = LocalServerClient.fetchPlugins(botId = selectedBotId)
            if (plugRes.ok) {
                pluginsState = plugRes
                engineOutdated = false
            } else if (plugRes.error == "http_404") {
                engineOutdated = true
            }
            if (backendProbes.isEmpty() || forceEnv) {
                isProbingBackends = true
                onStateChanged()
                val beRes = LocalServerClient.fetchBackends(botId = selectedBotId, refresh = forceEnv)
                if (beRes.ok) {
                    backendProbes = beRes.backends
                    engineOutdated = false
                } else if (beRes.error == "http_404") {
                    engineOutdated = true
                }
                isProbingBackends = false
            }
        } else {
            configLoadedOnce = false
            serverLogs = emptyList()
            backendProbes = emptyList()
            pluginsState = LocalPluginsResult(ok = false)
            engineOutdated = false
        }

        isProbing = false
        onStateChanged()
        return state
    }

    fun refreshBackends() {
        scope.launch {
            if (!nodeState.reachable) return@launch
            isProbingBackends = true
            onStateChanged()
            val res = LocalServerClient.fetchBackends(botId = selectedBotId, refresh = true)
            if (res.ok) {
                backendProbes = res.backends
                engineOutdated = false
            } else if (res.error == "http_404") {
                engineOutdated = true
            }
            isProbingBackends = false
            onStateChanged()
        }
    }

    fun refreshPlugins() {
        scope.launch {
            isPluginsRefreshing = true
            onStateChanged()
            if (nodeState.reachable) {
                val res = LocalServerClient.fetchPlugins(botId = selectedBotId)
                if (res.ok) {
                    pluginsState = res
                    engineOutdated = false
                } else {
                    if (res.error == "http_404") engineOutdated = true
                    pluginsFeedbackMessage = if (res.error == "http_404") {
                        getTr().engineUpgradeHint
                    } else {
                        getTr().actionErrorHint(res.error)
                    }
                    pluginsFeedbackIsError = true
                }
            } else {
                refreshAllSuspend(forceEnv = false, forceReloadConfig = false)
            }
            isPluginsRefreshing = false
            onStateChanged()
        }
    }

    fun refreshLogs() {
        scope.launch {
            isLogsRefreshing = true
            onStateChanged()
            if (nodeState.reachable) {
                val logsRes = LocalServerClient.fetchLogs(limit = 120, botId = selectedBotId)
                if (logsRes.ok) {
                    serverLogs = logsRes.logs
                }
                nodeState = LocalServerClient.fetchState(refreshEnv = false)
            } else {
                refreshAllSuspend(forceEnv = false, forceReloadConfig = false)
            }
            isLogsRefreshing = false
            onStateChanged()
        }
    }

    // ── In-App OAuth Session Flow ────────────────────────────────────────

    private fun startInAppOAuth(backend: String) {
        val tr = getTr()
        if (!nodeState.reachable) {
            val cmd = defaultOauthCmd(backend)
            if (cmd.isNotEmpty()) runTermuxShellCommand(cmd, background = false)
            return
        }
        scope.launch {
            authPollJob?.cancel()
            authBusy = true
            authCodeDraft = ""
            onStateChanged()
            val res = LocalServerClient.startAuthSession(backend)
            if (res.ok) {
                authSession = res
                authBusy = false
                onStateChanged()
                if (res.authUrl.isNotBlank()) {
                    openUrlInBrowser(res.authUrl)
                }
                if (res.running && res.sessionId.isNotBlank()) {
                    startAuthPolling(res.sessionId)
                } else if (res.authReady) {
                    GlassToaster.of(activity).show(tr.agentAuthTitle, tr.inAppOAuthSuccessHint, icon = GlassIconType.CHECK)
                    refreshBackends()
                }
            } else {
                authBusy = false
                if (res.error == "http_404" || res.error.contains("not_found")) {
                    engineOutdated = true
                    val cmd = defaultOauthCmd(backend)
                    if (cmd.isNotEmpty()) runTermuxShellCommand(cmd, background = false)
                } else {
                    val err = tr.actionErrorHint(res.error)
                    if (wizardActive) wizardError = err else {
                        configFeedbackMessage = err
                        configFeedbackIsError = true
                    }
                    GlassToaster.of(activity).show(tr.agentAuthTitle, err, icon = GlassIconType.INFO)
                }
                onStateChanged()
            }
        }
    }

    private fun startAuthPolling(sessionId: String) {
        authPollJob?.cancel()
        authPollJob = scope.launch {
            var openedBrowser = authSession?.authUrl?.isNotBlank() == true
            repeat(60) {
                if (!isActive) return@launch
                delay(1200L)
                val cur = LocalServerClient.pollAuthSession(sessionId)
                if (!cur.ok) {
                    if (cur.error.contains("not_found")) {
                        authSession = null
                        onStateChanged()
                        return@launch
                    }
                    return@repeat
                }
                val prevUrl = authSession?.authUrl.orEmpty()
                val prevLines = authSession?.lines?.size ?: 0
                val prevRunning = authSession?.running ?: true
                authSession = cur
                if (!openedBrowser && cur.authUrl.isNotBlank()) {
                    openedBrowser = true
                    openUrlInBrowser(cur.authUrl)
                }
                if (cur.authUrl != prevUrl || cur.lines.size != prevLines || cur.running != prevRunning) {
                    onStateChanged()
                }
                if (!cur.running) {
                    if (cur.authReady) {
                        GlassToaster.of(activity).show(
                            getTr().agentAuthTitle,
                            if (cur.email.isNotBlank()) "${getTr().inAppOAuthSuccessHint} (${cur.email})" else getTr().inAppOAuthSuccessHint,
                            icon = GlassIconType.CHECK,
                        )
                        refreshBackends()
                    }
                    return@launch
                }
            }
        }
    }

    private fun submitInAppOAuthCode() {
        val sess = authSession ?: return
        val code = authCodeDraft.trim()
        if (code.isEmpty()) return
        val tr = getTr()
        scope.launch {
            authBusy = true
            onStateChanged()
            val res = LocalServerClient.submitAuthCode(sess.sessionId, code)
            authBusy = false
            if (res.ok) {
                authSession = res
                authCodeDraft = ""
                if (res.authReady) {
                    authPollJob?.cancel()
                    GlassToaster.of(activity).show(
                        tr.agentAuthTitle,
                        if (res.email.isNotBlank()) "${tr.inAppOAuthSuccessHint} (${res.email})" else tr.inAppOAuthSuccessHint,
                        icon = GlassIconType.CHECK,
                    )
                    refreshBackends()
                }
            } else {
                GlassToaster.of(activity).show(tr.agentAuthTitle, tr.actionErrorHint(res.error), icon = GlassIconType.INFO)
            }
            onStateChanged()
        }
    }

    private fun cancelInAppOAuth() {
        val sid = authSession?.sessionId.orEmpty()
        authPollJob?.cancel()
        authSession = null
        authCodeDraft = ""
        authBusy = false
        onStateChanged()
        if (sid.isNotBlank()) {
            scope.launch { LocalServerClient.cancelAuthSession(sid) }
        }
    }

    private fun openUrlInBrowser(url: String) {
        val clean = url.trim()
        if (!clean.startsWith("https://")) return
        runCatching {
            val intent = Intent(Intent.ACTION_VIEW, Uri.parse(clean)).apply {
                addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
            }
            activity.startActivity(intent)
        }
    }

    // ── 4-Step Native Add Bot Wizard Controls ────────────────────────────

    private fun openAddBotWizard() {
        cancelInAppOAuth()
        wizardActive = true
        wizardStep = 0
        wizardNameDraft = ""
        wizardBackend = "agy"
        wizardApiKeyDraft = ""
        wizardApiKeyVisible = false
        wizardAppIdDraft = ""
        wizardAppSecretDraft = ""
        wizardSecretVisible = false
        wizardHandleDraft = ""
        wizardAliasesDraft = ""
        wizardUnifiedBrain = false
        val hasKnownOwners = nodeState.knownOwnerOpenIds.isNotEmpty()
        wizardAutoBindAdmin = !hasKnownOwners
        wizardOwnerIdsDraft = nodeState.knownOwnerOpenIds.joinToString(", ")
        wizardExclusiveGateway = nodeState.bots.none { it.androidGatewayEnabled }
        wizardError = null
        if (nodeState.reachable && backendProbes.isEmpty()) {
            refreshBackends()
        }
        onStateChanged()
    }

    private fun closeAddBotWizard() {
        cancelInAppOAuth()
        wizardActive = false
        wizardStep = 0
        wizardAppSecretDraft = ""
        wizardApiKeyDraft = ""
        wizardError = null
        onStateChanged()
    }

    private fun finishAddBotWizard(startImmediately: Boolean) {
        val tr = getTr()
        val trimmedAppId = wizardAppIdDraft.trim()
        val trimmedSecret = wizardAppSecretDraft.trim()
        if (startImmediately && (trimmedAppId.isEmpty() || trimmedSecret.isEmpty())) {
            wizardError = tr.missingCredentialsBanner
            wizardStep = 2
            onStateChanged()
            return
        }
        val effName = wizardNameDraft.trim().ifBlank { "${wizardBackend.uppercase(Locale.US)} Bot" }
        val owners = if (wizardAutoBindAdmin) emptyList() else LocalServerClient.parseOwnerOpenIds(wizardOwnerIdsDraft)
        val aliases = LocalServerClient.parseBotAliases(wizardAliasesDraft)
        scope.launch {
            isActionBusy = true
            wizardError = null
            onStateChanged()
            val res = LocalServerClient.createBot(
                name = effName,
                backend = wizardBackend,
                appId = trimmedAppId,
                appSecret = trimmedSecret.ifEmpty { null },
                apiKey = wizardApiKeyDraft.trim().ifEmpty { null },
                botHandle = wizardHandleDraft.trim(),
                botAliases = aliases,
                ownerOpenIds = owners,
                unifiedBrain = wizardUnifiedBrain,
                androidGatewayEnabled = wizardExclusiveGateway,
                androidGatewayPort = 8766,
            )
            if (!res.ok || res.bot == null) {
                wizardError = if (res.error == "http_404" || res.error.contains("not_found")) {
                    engineOutdated = true
                    tr.engineUpgradeHint
                } else {
                    tr.friendlyServerError(res.error)
                }
                isActionBusy = false
                onStateChanged()
                return@launch
            }
            val newBotId = res.bot.botId
            onAudit("bot_create", "$newBotId:$wizardBackend", AuditStatus.ALLOWED, 200, "")
            if (startImmediately) {
                val stRes = LocalServerClient.startServer(botId = newBotId)
                if (stRes.ok) {
                    feedbackMessage = tr.configSavedAndStartedHint
                    feedbackIsError = false
                    GlassToaster.of(activity).show(effName, tr.configSavedAndStartedHint, icon = GlassIconType.PLAY)
                } else {
                    feedbackMessage = tr.friendlyServerError(stRes.message)
                    feedbackIsError = true
                }
            } else {
                feedbackMessage = tr.botCreatedHint
                feedbackIsError = false
                GlassToaster.of(activity).show(effName, tr.configSavedHint, icon = GlassIconType.CHECK)
            }
            closeAddBotWizard()
            selectedBotId = newBotId
            configLoadedOnce = false
            configDirty = false
            refreshAllSuspend(forceEnv = true, forceReloadConfig = true)
            isActionBusy = false
            onStateChanged()
        }
    }

    // ── Termux Shell Launcher ────────────────────────────────────────────

    fun onLaunchEngineClick() {
        runTermuxShellCommand(LocalServerClient.TERMUX_LAUNCH_CMD, background = true, isEngineLaunch = true)
    }

    private fun runTermuxShellCommand(command: String, background: Boolean, isEngineLaunch: Boolean = false) {
        val tr = getTr()
        if (!termuxInstalled) {
            if (isEngineLaunch) {
                feedbackMessage = tr.launchNotInstalledHint
                feedbackIsError = true
                showOpenTermuxHint = false
            } else {
                GravBoxViewKit.copyToClipboard(activity, "GravBox Termux Command", command)
                GlassToaster.of(activity).show(tr.termuxLabel, tr.launchNotInstalledHint, icon = GlassIconType.INFO)
            }
            onStateChanged()
            return
        }
        if (!LocalServerClient.hasTermuxRunCommandPermission(activity)) {
            pendingTermuxCmd = command to background
            requestTermuxPermission()
            return
        }
        executeTermuxShellCommand(command, background, isEngineLaunch)
    }

    fun onTermuxPermissionResult(granted: Boolean) {
        val tr = getTr()
        val pending = pendingTermuxCmd
        pendingTermuxCmd = null
        if (granted) {
            val (cmd, bg) = pending ?: (LocalServerClient.TERMUX_LAUNCH_CMD to true)
            executeTermuxShellCommand(cmd, bg, isEngineLaunch = (cmd == LocalServerClient.TERMUX_LAUNCH_CMD))
        } else {
            if (pending != null && pending.first != LocalServerClient.TERMUX_LAUNCH_CMD) {
                GravBoxViewKit.copyToClipboard(activity, "GravBox Termux Command", pending.first)
                GlassToaster.of(activity).show(tr.agentAuthTitle, tr.authCmdCopiedHint, icon = GlassIconType.COPY)
            } else {
                feedbackMessage = tr.launchPermDeniedHint
                feedbackIsError = true
                showOpenTermuxHint = true
            }
            onAudit("launch_termux_engine", "RUN_COMMAND permission denied", AuditStatus.BLOCKED, 403, "")
            onStateChanged()
        }
    }

    private fun executeTermuxShellCommand(command: String, background: Boolean, isEngineLaunch: Boolean) {
        val tr = getTr()
        when (val result = LocalServerClient.launchTermuxCommand(activity, command, background = background)) {
            is TermuxLaunchResult.Launched -> {
                if (isEngineLaunch) {
                    feedbackMessage = tr.launchSentHint
                    feedbackIsError = false
                    showOpenTermuxHint = true
                    onAudit("launch_termux_engine", "RUN_COMMAND sent", AuditStatus.INFO, 200, "")
                    GlassToaster.of(activity).show(
                        title = tr.launchTermuxEngine,
                        description = tr.launchSentHint,
                        icon = GlassIconType.TERMINAL,
                    )
                    onStateChanged()
                    scope.launch {
                        delay(2500L)
                        val first = refreshAllSuspend(forceEnv = false, forceReloadConfig = false)
                        if (!first.reachable) {
                            delay(3500L)
                            refreshAllSuspend(forceEnv = false, forceReloadConfig = false)
                        }
                    }
                } else {
                    configFeedbackMessage = tr.authLaunchSentHint
                    configFeedbackIsError = false
                    onAudit("termux_auth_cmd", command.take(64), AuditStatus.INFO, 200, "")
                    GlassToaster.of(activity).show(tr.agentAuthTitle, tr.authLaunchSentHint, icon = GlassIconType.TERMINAL)
                    onStateChanged()
                }
            }

            is TermuxLaunchResult.NotInstalled -> {
                feedbackMessage = tr.launchNotInstalledHint
                feedbackIsError = true
                showOpenTermuxHint = false
                onStateChanged()
            }

            is TermuxLaunchResult.PermissionDenied -> {
                if (!isEngineLaunch) {
                    GravBoxViewKit.copyToClipboard(activity, "GravBox Termux Command", command)
                    configFeedbackMessage = tr.authCmdCopiedHint
                    configFeedbackIsError = false
                    GlassToaster.of(activity).show(tr.agentAuthTitle, tr.authCmdCopiedHint, icon = GlassIconType.COPY)
                } else {
                    feedbackMessage = tr.launchPermDeniedHint
                    feedbackIsError = true
                    showOpenTermuxHint = true
                }
                onAudit("launch_termux_engine", "RUN_COMMAND denied", AuditStatus.BLOCKED, 403, result.detail)
                onStateChanged()
            }

            is TermuxLaunchResult.Failed -> {
                if (!isEngineLaunch) {
                    GravBoxViewKit.copyToClipboard(activity, "GravBox Termux Command", command)
                    configFeedbackMessage = tr.authCmdCopiedHint
                    configFeedbackIsError = false
                    GlassToaster.of(activity).show(tr.agentAuthTitle, tr.authCmdCopiedHint, icon = GlassIconType.COPY)
                } else {
                    feedbackMessage = tr.launchFailedHint(result.detail)
                    feedbackIsError = true
                    showOpenTermuxHint = true
                }
                onAudit("launch_termux_engine", "RUN_COMMAND failed", AuditStatus.FAILED, 500, result.detail)
                onStateChanged()
            }
        }
    }

    // ── Bot Lifecycle & Config Actions ───────────────────────────────────

    private fun startBot(botId: String) {
        val tr = getTr()
        scope.launch {
            isActionBusy = true
            onStateChanged()
            val summary = nodeState.bots.firstOrNull { it.botId == botId }
            if (summary != null && !summary.isConfigReady) {
                if (selectedBotId != botId) {
                    selectedBotId = botId
                    configLoadedOnce = false
                    configDirty = false
                    loadSelectedBotDetails(refreshBackends = false)
                }
                feedbackMessage = tr.missingCredentialsBanner
                feedbackIsError = true
                flagMissingCredentials()
                onAudit("local_server_start", "missing_creds:$botId", AuditStatus.BLOCKED, 400, "config incomplete")
                isActionBusy = false
                onStateChanged()
                return@launch
            }
            val res = LocalServerClient.startServer(botId = botId)
            if (res.ok) {
                val msg = if (res.message == "already_running") tr.botAlreadyRunningHint else tr.botStartedHint
                feedbackMessage = msg
                feedbackIsError = false
                showOpenTermuxHint = false
                GlassToaster.of(activity).show(tr.localBotLabel, msg, icon = GlassIconType.PLAY)
                onAudit("local_server_start", "$botId:${res.message}", AuditStatus.ALLOWED, 200, "")
            } else {
                feedbackMessage = tr.friendlyServerError(res.message)
                feedbackIsError = true
                if (botId == selectedBotId && (res.message.contains("config_json_not_found", ignoreCase = true) ||
                        res.message.contains("missing_app_id", ignoreCase = true))
                ) {
                    flagMissingCredentials()
                }
                onAudit("local_server_start", "failed:$botId", AuditStatus.FAILED, 400, res.message)
            }
            refreshAllSuspend(forceEnv = false, forceReloadConfig = false)
            isActionBusy = false
            onStateChanged()
        }
    }

    private fun stopBot(botId: String) {
        val tr = getTr()
        scope.launch {
            isActionBusy = true
            onStateChanged()
            val res = LocalServerClient.stopServer(botId = botId)
            if (res.ok) {
                feedbackMessage = tr.botStoppedHint
                feedbackIsError = false
                GlassToaster.of(activity).show(tr.localBotLabel, tr.botStoppedHint, icon = GlassIconType.CHECK)
                onAudit("local_server_stop", "stopped:$botId", AuditStatus.ALLOWED, 200, "")
            } else {
                feedbackMessage = tr.friendlyServerError(res.message)
                feedbackIsError = true
                onAudit("local_server_stop", "failed:$botId", AuditStatus.FAILED, 400, res.message)
            }
            refreshAllSuspend(forceEnv = false, forceReloadConfig = false)
            isActionBusy = false
            onStateChanged()
        }
    }

    private fun restartBot(botId: String) {
        val tr = getTr()
        scope.launch {
            isActionBusy = true
            onStateChanged()
            val res = LocalServerClient.restartServer(botId = botId)
            if (res.ok) {
                feedbackMessage = tr.botRestartedHint
                feedbackIsError = false
                pluginsFeedbackMessage = tr.botRestartedHint
                pluginsFeedbackIsError = false
                GlassToaster.of(activity).show(tr.localBotLabel, tr.botRestartedHint, icon = GlassIconType.REFRESH)
                onAudit("local_server_restart", "restarted:$botId", AuditStatus.ALLOWED, 200, "")
            } else {
                val err = tr.friendlyServerError(res.message)
                feedbackMessage = err
                feedbackIsError = true
                pluginsFeedbackMessage = err
                pluginsFeedbackIsError = true
                onAudit("local_server_restart", "failed:$botId", AuditStatus.FAILED, 400, res.message)
            }
            refreshAllSuspend(forceEnv = false, forceReloadConfig = false)
            isActionBusy = false
            onStateChanged()
        }
    }

    private fun confirmDeleteBot(bot: ManagedBotSummary) {
        val tr = getTr()
        GlassDialog.show(
            activity = activity,
            title = tr.deleteBotDialogTitle,
            description = tr.deleteBotDialogDesc(displayBotName(bot)),
            confirmText = tr.deleteBotAction,
            cancelText = tr.t("Cancel", "取消"),
            onConfirm = {
                scope.launch {
                    isActionBusy = true
                    onStateChanged()
                    val res = LocalServerClient.deleteBot(bot.botId)
                    if (res.ok) {
                        if (selectedBotId == bot.botId) {
                            selectedBotId = LocalServerClient.DEFAULT_BOT_ID
                            configLoadedOnce = false
                            configDirty = false
                        }
                        feedbackMessage = tr.botDeletedHint
                        feedbackIsError = false
                        GlassToaster.of(activity).show(tr.botsListTitle, tr.botDeletedHint, icon = GlassIconType.TRASH)
                        onAudit("bot_delete", bot.botId, AuditStatus.ALLOWED, 200, "")
                        refreshAllSuspend(forceEnv = false, forceReloadConfig = true)
                    } else {
                        feedbackMessage = tr.friendlyServerError(res.error)
                        feedbackIsError = true
                    }
                    isActionBusy = false
                    onStateChanged()
                }
            },
        )
    }

    private fun saveConfig(startOrRestartAfterSave: Boolean) {
        val tr = getTr()
        val botId = selectedBotId
        val wasRunning = selectedBotSummary()?.running == true
        scope.launch {
            val trimmedAppId = appIdDraft.trim()
            val trimmedSecret = appSecretDraft.trim()
            val hasEffectiveSecret = trimmedSecret.isNotEmpty() || loadedConfig.hasAppSecret

            if (startOrRestartAfterSave && (trimmedAppId.isEmpty() || !hasEffectiveSecret)) {
                configFeedbackMessage = tr.missingCredentialsBanner
                configFeedbackIsError = true
                appIdError = if (trimmedAppId.isEmpty()) tr.appIdRequiredError else null
                appSecretError = if (!hasEffectiveSecret) tr.appSecretRequiredError else null
                onStateChanged()
                return@launch
            }

            isActionBusy = true
            onStateChanged()
            val parsedOwners = LocalServerClient.parseOwnerOpenIds(ownerIdsDraft)
            val parsedAliases = LocalServerClient.parseBotAliases(botAliasesDraft)
            val saveRes = LocalServerClient.saveConfig(
                botId = botId,
                name = botNameDraft.trim().ifBlank { null },
                botHandle = botHandleDraft.trim(),
                botAliases = parsedAliases,
                appId = trimmedAppId,
                appSecret = trimmedSecret.ifEmpty { null },
                apiKey = apiKeyDraft.trim().ifEmpty { null },
                backend = selectedBackend,
                unifiedBrain = unifiedBrain,
                ownerOpenIds = parsedOwners,
                androidGatewayEnabled = androidGatewayEnabled,
                androidGatewayPort = androidGatewayPort,
                androidGatewayPublicWsUrl = androidGatewayPublicWsUrl,
            )

            if (!saveRes.ok) {
                configFeedbackMessage = tr.friendlyServerError(saveRes.error)
                configFeedbackIsError = true
                onAudit("local_server_config_save", "failed:$botId", AuditStatus.FAILED, 400, saveRes.error)
                isActionBusy = false
                onStateChanged()
                return@launch
            }

            loadedConfig = saveRes.config
            configLoadedOnce = true
            applyConfigToDraft(saveRes.config)
            appSecretDraft = ""
            apiKeyDraft = ""
            secretVisible = false
            apiKeyVisible = false
            onAudit("local_server_config_save", "$botId:${saveRes.config.backend}", AuditStatus.ALLOWED, 200, "")

            if (startOrRestartAfterSave) {
                val actRes = if (wasRunning) {
                    LocalServerClient.restartServer(botId = botId)
                } else {
                    LocalServerClient.startServer(botId = botId)
                }
                if (actRes.ok) {
                    val okMsg = when {
                        wasRunning -> tr.botRestartedHint
                        actRes.message == "already_running" -> tr.configSavedAlreadyRunningHint
                        else -> tr.configSavedAndStartedHint
                    }
                    configFeedbackMessage = okMsg
                    configFeedbackIsError = false
                    feedbackMessage = okMsg
                    feedbackIsError = false
                    GlassToaster.of(activity).show(tr.configFormTitle, okMsg, icon = GlassIconType.CHECK)
                    onAudit("local_server_start", "$botId:${actRes.message}", AuditStatus.ALLOWED, 200, "save_and_start")
                } else {
                    val errMsg = tr.friendlyServerError(actRes.message)
                    configFeedbackMessage = errMsg
                    configFeedbackIsError = true
                    feedbackMessage = errMsg
                    feedbackIsError = true
                    if (actRes.message.contains("config_json_not_found", ignoreCase = true) ||
                        actRes.message.contains("missing_app_id", ignoreCase = true)
                    ) {
                        flagMissingCredentials()
                    }
                    onAudit("local_server_start", "failed:$botId", AuditStatus.FAILED, 400, actRes.message)
                }
            } else {
                val readyAfterSave = saveRes.config.appId.isNotBlank() && saveRes.config.hasAppSecret
                val msg = when {
                    wasRunning -> tr.configSavedAlreadyRunningHint
                    readyAfterSave -> tr.configSavedHint
                    else -> tr.configSavedNeedCredsHint
                }
                configFeedbackMessage = msg
                configFeedbackIsError = false
                GlassToaster.of(activity).show(tr.configFormTitle, msg, icon = GlassIconType.CHECK)
            }

            refreshAllSuspend(forceEnv = true, forceReloadConfig = false)
            isActionBusy = false
            onStateChanged()
        }
    }

    private val togglingPluginIds = mutableSetOf<String>()
    private var pluginsSummarySubtitleView: TextView? = null
    private var pluginsRestartBannerView: View? = null

    private fun updatePluginsHeaderInPlace() {
        val tr = getTr()
        val plugins = pluginsState.plugins
        pluginsSummarySubtitleView?.text = tr.pluginsSummary(plugins.count { it.enabled }, plugins.size)
        pluginsRestartBannerView?.visibility =
            if (pluginsState.botRunning && pluginsState.needsRestart) View.VISIBLE else View.GONE
    }

    private suspend fun syncNodeStateAfterPluginMutation(res: LocalPluginsResult) {
        val enabledCount = res.plugins.count { it.enabled }
        val totalCount = res.plugins.size
        val targetBotId = res.botId.ifBlank { selectedBotId }
        val fresh = LocalServerClient.fetchState(refreshEnv = false)
        val base = if (fresh.reachable) fresh else nodeState
        nodeState = base.copy(
            server = if (base.server.botId == targetBotId) {
                base.server.copy(needsRestart = res.needsRestart)
            } else {
                base.server
            },
            bots = base.bots.map { bot ->
                if (bot.botId == targetBotId) {
                    bot.copy(
                        needsRestart = res.needsRestart,
                        pluginsEnabledCount = enabledCount,
                        pluginsTotalCount = totalCount,
                    )
                } else {
                    bot
                }
            },
        )
    }

    private fun togglePlugin(
        pluginId: String,
        fallbackName: String,
        enabled: Boolean,
        switchView: GlassSwitch,
        onVisualSync: (LocalPluginInfo) -> Unit,
    ) {
        val tr = getTr()
        if (!togglingPluginIds.add(pluginId)) {
            val cur = pluginsState.plugins.firstOrNull { it.id == pluginId }?.enabled ?: !enabled
            switchView.setCheckedSilent(cur, animate = true)
            return
        }
        val prevState = pluginsState
        val prevPlugin = prevState.plugins.firstOrNull { it.id == pluginId }
        val optimisticPlugin = (prevPlugin ?: LocalPluginInfo(id = pluginId, name = fallbackName)).copy(
            enabled = enabled,
            installed = (prevPlugin?.installed == true) || enabled,
        )
        // Optimistic in-place update: never destroy the page mid-spring-animation,
        // and keep prevState.needsRestart until the authoritative API response arrives!
        pluginsState = prevState.copy(
            plugins = prevState.plugins.map { if (it.id == pluginId) optimisticPlugin else it },
            needsRestart = prevState.needsRestart,
        )
        onVisualSync(optimisticPlugin)
        updatePluginsHeaderInPlace()

        scope.launch {
            try {
                val res = LocalServerClient.togglePlugin(
                    pluginId = pluginId,
                    enabled = enabled,
                    botId = selectedBotId,
                )
                if (res.ok) {
                    pluginsState = res
                    pluginsFeedbackMessage = null
                    val updated = res.plugins.firstOrNull { it.id == pluginId } ?: optimisticPlugin
                    if (switchView.checked != updated.enabled) {
                        switchView.setCheckedSilent(updated.enabled, animate = true)
                    }
                    onVisualSync(updated)
                    updatePluginsHeaderInPlace()
                    val toastBody = if (res.hotReloaded) {
                        tr.pluginHotReloadedHint
                    } else if (updated.enabled) {
                        tr.badgePluginEnabled
                    } else {
                        tr.badgePluginDisabled
                    }
                    GlassToaster.of(activity).show(
                        tr.pluginFriendlyName(pluginId, updated.name.ifBlank { fallbackName }),
                        toastBody,
                        icon = GlassIconType.CHECK,
                    )
                    onAudit("plugin_toggle", "$selectedBotId:$pluginId=${updated.enabled}", AuditStatus.ALLOWED, 200, "")
                    syncNodeStateAfterPluginMutation(res)
                } else {
                    pluginsState = prevState
                    val reverted = prevPlugin ?: optimisticPlugin.copy(enabled = !enabled)
                    switchView.setCheckedSilent(reverted.enabled, animate = true)
                    onVisualSync(reverted)
                    updatePluginsHeaderInPlace()
                    pluginsFeedbackMessage = tr.actionErrorHint(res.error)
                    pluginsFeedbackIsError = true
                    GlassToaster.of(activity).show(
                        tr.pluginFriendlyName(pluginId, fallbackName),
                        tr.actionErrorHint(res.error),
                        icon = GlassIconType.INFO,
                    )
                    onAudit("plugin_toggle", "failed:$pluginId", AuditStatus.FAILED, 400, res.error)
                }
            } finally {
                togglingPluginIds.remove(pluginId)
            }
        }
    }

    private fun setAgentDiscovery(enabled: Boolean, switchView: GlassSwitch) {
        val tr = getTr()
        val prevState = pluginsState
        pluginsState = prevState.copy(
            agentDiscovery = enabled,
            needsRestart = prevState.needsRestart,
        )
        updatePluginsHeaderInPlace()
        scope.launch {
            val res = LocalServerClient.updatePluginSettings(
                botId = selectedBotId,
                agentDiscovery = enabled,
            )
            if (res.ok) {
                pluginsState = res
                pluginsFeedbackMessage = null
                if (switchView.checked != res.agentDiscovery) {
                    switchView.setCheckedSilent(res.agentDiscovery, animate = true)
                }
                updatePluginsHeaderInPlace()
                if (res.hotReloaded) {
                    GlassToaster.of(activity).show(
                        tr.pluginsAgentDiscoveryTitle,
                        tr.pluginSettingsHotReloadedHint,
                        icon = GlassIconType.CHECK,
                    )
                } else {
                    GlassToaster.of(activity).show(
                        tr.pluginsAgentDiscoveryTitle,
                        if (res.agentDiscovery) tr.badgePluginEnabled else tr.badgePluginDisabled,
                        icon = GlassIconType.SPARKLE,
                    )
                }
                syncNodeStateAfterPluginMutation(res)
            } else {
                pluginsState = prevState
                switchView.setCheckedSilent(prevState.agentDiscovery, animate = true)
                updatePluginsHeaderInPlace()
                pluginsFeedbackMessage = tr.actionErrorHint(res.error)
                pluginsFeedbackIsError = true
                GlassToaster.of(activity).show(
                    tr.pluginsAgentDiscoveryTitle,
                    tr.actionErrorHint(res.error),
                    icon = GlassIconType.INFO,
                )
            }
        }
    }

    private fun showPluginConfigDialog(plugin: LocalPluginInfo) {
        val ctx = activity
        val tr = getTr()
        val p = GlassConfig.palette

        val jsonEdit = EditText(ctx).apply {
            setText(plugin.configJson)
            typeface = Typeface.MONOSPACE
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 12.5f)
            setTextColor(GravBoxViewKit.TerminalText)
            setHintTextColor(GravBoxViewKit.TerminalDim)
            gravity = Gravity.TOP or Gravity.START
            minLines = 5
            maxLines = 10
            inputType = InputType.TYPE_CLASS_TEXT or
                InputType.TYPE_TEXT_FLAG_MULTI_LINE or
                InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS
            setPadding(ctx.glassDpPx(12f), ctx.glassDpPx(10f), ctx.glassDpPx(12f), ctx.glassDpPx(10f))
            background = GradientDrawable().apply {
                cornerRadius = ctx.glassDp(14f)
                setColor(GravBoxViewKit.TerminalBg)
                setStroke(ctx.glassDpPx(1f), withAlpha(p.accent, 0.35f))
            }
        }

        GlassDialog.show(
            activity = ctx,
            title = tr.pluginConfigDialogTitle(plugin.name),
            description = tr.pluginConfigDialogDesc,
            confirmText = tr.saveConfigAction,
            cancelText = tr.t("Cancel", "取消"),
            customContent = jsonEdit,
            onConfirm = {
                val raw = jsonEdit.text?.toString()?.trim().orEmpty().ifEmpty { "{}" }
                val parsed = runCatching { JSONObject(raw) }.getOrNull()
                if (parsed == null) {
                    pluginsFeedbackMessage = tr.pluginConfigInvalidJson
                    pluginsFeedbackIsError = true
                    GlassToaster.of(ctx).show(tr.pluginsTitle, tr.pluginConfigInvalidJson, icon = GlassIconType.INFO)
                    onStateChanged()
                } else {
                    scope.launch {
                        isActionBusy = true
                        onStateChanged()
                        val res = LocalServerClient.updatePluginSettings(
                            botId = selectedBotId,
                            pluginId = plugin.id,
                            configObj = parsed,
                        )
                        if (res.ok) {
                            val savedMsg = if (res.hotReloaded) {
                                tr.pluginSettingsHotReloadedHint
                            } else {
                                tr.pluginConfigSavedHint
                            }
                            pluginsState = res
                            pluginsFeedbackMessage = savedMsg
                            pluginsFeedbackIsError = false
                            GlassToaster.of(ctx).show(plugin.name, savedMsg, icon = GlassIconType.CHECK)
                            syncNodeStateAfterPluginMutation(res)
                        } else {
                            pluginsFeedbackMessage = tr.actionErrorHint(res.error)
                            pluginsFeedbackIsError = true
                        }
                        isActionBusy = false
                        onStateChanged()
                    }
                }
            },
        )
    }

    fun renderSubTab(parent: LinearLayout, subTab: PhoneServerSubTab) {
        when (subTab) {
            PhoneServerSubTab.SETUP -> renderBotsTab(parent)
            PhoneServerSubTab.PLUGINS -> renderPluginsTab(parent)
            PhoneServerSubTab.LOGS -> renderLogsTab(parent)
        }
    }

    // ═════════════════════════════════════════════════════════════════════
    // Tab 1: Multi-Bot Instances + 4-Step Native Wizard + Bot Editor
    // ═════════════════════════════════════════════════════════════════════

    private fun renderBotsTab(parent: LinearLayout) {
        val ctx = activity
        val tr = getTr()
        val p = GlassConfig.palette
        val bots = botsList()
        val runningCount = nodeState.runningBotsCount
        val selectedSummary = selectedBotSummary()

        // If the 4-Step Add Bot Wizard is open, show it front-and-center cleanly!
        if (wizardActive) {
            renderAddBotWizard(parent)
            return
        }

        // 1. Engine Status Card
        val statusCard = GravBoxViewKit.buildGlassCard(
            context = ctx,
            tintColor = if (nodeState.reachable && runningCount > 0) p.success else Color.TRANSPARENT,
            tintMix = if (nodeState.reachable && runningCount > 0) 0.06f else 0f,
        ) {
            addView(
                GravBoxViewKit.buildCardHeader(
                    context = ctx,
                    title = tr.serverStatusTitle,
                    subtitle = tr.serverStatusSubtitle,
                    trailing = GravBoxViewKit.buildClearButton(
                        context = ctx,
                        label = if (isProbing) tr.checkingStatus else tr.refreshStatus,
                        size = GlassButtonSize.XS,
                        icon = GlassIconType.REFRESH,
                        enabled = !isProbing && !isActionBusy,
                        onClick = { refreshAll(forceEnv = true, forceReloadConfig = false) },
                    ),
                ),
            )
            addView(GravBoxViewKit.buildHairline(ctx, 10f, 10f))

            addView(
                GravBoxViewKit.buildListRow(
                    context = ctx,
                    title = tr.termuxLabel,
                    trailing = GravBoxViewKit.buildStatusPill(
                        ctx,
                        if (termuxInstalled) tr.badgeInstalled else tr.badgeNotInstalled,
                        if (termuxInstalled) p.success else p.warning,
                    ),
                ),
            )
            addView(GravBoxViewKit.buildHairline(ctx, 8f, 8f))

            addView(
                GravBoxViewKit.buildListRow(
                    context = ctx,
                    title = tr.localEngineLabel,
                    subtitle = tr.localEngineSubtitle,
                    trailing = GravBoxViewKit.buildStatusPill(
                        ctx,
                        if (nodeState.reachable) tr.badgeOnline else tr.badgeOffline,
                        if (nodeState.reachable) p.success else p.warning,
                    ),
                ),
            )

            if (nodeState.reachable && engineOutdated) {
                addView(
                    GravBoxViewKit.buildBanner(
                        ctx,
                        tr.engineUpgradeHint,
                        p.warning,
                        actionButton = GravBoxViewKit.buildClearButton(
                            context = ctx,
                            label = tr.copyAction,
                            size = GlassButtonSize.XS,
                            icon = GlassIconType.COPY,
                            onClick = {
                                GravBoxViewKit.copyToClipboard(
                                    ctx,
                                    "GravBox Update Engine",
                                    "cd ~/GravBox && git pull && ./start_termux.sh --with-pwa",
                                )
                                GlassToaster.of(ctx).show(tr.copyAction, tr.copiedToClipboardHint, icon = GlassIconType.COPY)
                            },
                        ),
                    ),
                    LinearLayout.LayoutParams(
                        ViewGroup.LayoutParams.MATCH_PARENT,
                        ViewGroup.LayoutParams.WRAP_CONTENT,
                    ).apply { topMargin = ctx.glassDpPx(10f) },
                )
            }

            if (!nodeState.reachable) {
                addView(GravBoxViewKit.buildHairline(ctx, 10f, 10f))
                addView(
                    GravBoxViewKit.buildTintedButton(
                        context = ctx,
                        label = tr.launchTermuxEngine,
                        tintColor = p.accent,
                        size = GlassButtonSize.MD,
                        icon = GlassIconType.TERMINAL,
                        enabled = !isActionBusy,
                        onClick = { onLaunchEngineClick() },
                    ),
                    LinearLayout.LayoutParams(
                        ViewGroup.LayoutParams.MATCH_PARENT,
                        ViewGroup.LayoutParams.WRAP_CONTENT,
                    ),
                )
            }

            val msg = feedbackMessage
            if (!msg.isNullOrBlank()) {
                val openTermuxBtn = if (showOpenTermuxHint && termuxInstalled) {
                    GravBoxViewKit.buildClearButton(
                        context = ctx,
                        label = tr.openTermuxDirect,
                        size = GlassButtonSize.XS,
                        icon = GlassIconType.TERMINAL,
                        onClick = { LocalServerClient.openTermuxApp(ctx) },
                    )
                } else {
                    null
                }
                addView(
                    GravBoxViewKit.buildBanner(
                        context = ctx,
                        message = msg,
                        color = if (feedbackIsError) p.danger else p.accent,
                        actionButton = openTermuxBtn,
                    ),
                    LinearLayout.LayoutParams(
                        ViewGroup.LayoutParams.MATCH_PARENT,
                        ViewGroup.LayoutParams.WRAP_CONTENT,
                    ).apply { topMargin = ctx.glassDpPx(10f) },
                )
            }
        }
        parent.addView(statusCard, GravBoxViewKit.cardParams(ctx, 8f))

        // When offline, show the 3-step first-time Termux onboarding card prominently right below Engine Status
        if (!nodeState.reachable) {
            parent.addView(buildTermuxHelperCard(ctx), GravBoxViewKit.cardParams(ctx, 12f))
        }

        // 2. Multi-Bot Instances List Card (ALWAYS visible so the 4-Step Add Bot Wizard is always discoverable!)
        val botsCard = GravBoxViewKit.buildGlassCard(context = ctx) {
            addView(
                GravBoxViewKit.buildCardHeader(
                    context = ctx,
                    title = tr.botsListTitle,
                    subtitle = if (nodeState.reachable) {
                        tr.botsListSubtitle(runningCount, bots.size)
                    } else {
                        tr.botsOfflineHint
                    },
                    trailing = GravBoxViewKit.buildTintedButton(
                        context = ctx,
                        label = tr.addBotAction,
                        tintColor = p.accent,
                        size = GlassButtonSize.XS,
                        icon = GlassIconType.PLUS,
                        enabled = nodeState.reachable && !isActionBusy,
                        onClick = { openAddBotWizard() },
                    ),
                ),
            )
            if (nodeState.reachable) {
                bots.forEachIndexed { idx, bot ->
                    addView(GravBoxViewKit.buildHairline(ctx, if (idx == 0) 10f else 8f, 8f))
                    addView(buildBotRowItem(ctx, bot))
                }
            } else {
                addView(
                    GravBoxViewKit.buildBanner(ctx, tr.botsOfflineHint, p.warning),
                    LinearLayout.LayoutParams(
                        ViewGroup.LayoutParams.MATCH_PARENT,
                        ViewGroup.LayoutParams.WRAP_CONTENT,
                    ).apply { topMargin = ctx.glassDpPx(10f) },
                )
            }
        }
        parent.addView(botsCard, GravBoxViewKit.cardParams(ctx, 12f))

        // 3. Selected Bot Configuration Card (Agent + Auth + Feishu + Aliases + Owner + Exclusive Gateway)
        val editingTitle = selectedSummary?.let { "${tr.configFormTitle} · ${displayBotName(it)}" }
            ?: tr.configFormTitle
        val configCard = GravBoxViewKit.buildGlassCard(context = ctx) {
            val headerTrailing = LinearLayout(ctx).apply {
                orientation = LinearLayout.HORIZONTAL
                gravity = Gravity.CENTER_VERTICAL
                if (nodeState.reachable && configLoadedOnce) {
                    addView(
                        GravBoxViewKit.buildStatusPill(
                            ctx,
                            if (configDirty) tr.configUnsavedBadge else tr.configSyncedBadge,
                            if (configDirty) p.warning else p.success,
                        ),
                        LinearLayout.LayoutParams(
                            ViewGroup.LayoutParams.WRAP_CONTENT,
                            ViewGroup.LayoutParams.WRAP_CONTENT,
                        ).apply { marginEnd = ctx.glassDpPx(6f) },
                    )
                }
                if (nodeState.reachable) {
                    addView(
                        GravBoxViewKit.buildClearButton(
                            context = ctx,
                            label = tr.configReloadAction,
                            size = GlassButtonSize.XS,
                            icon = GlassIconType.REFRESH,
                            enabled = !isProbing && !isActionBusy,
                            onClick = { refreshAll(forceEnv = true, forceReloadConfig = true) },
                        ),
                    )
                }
            }
            addView(
                GravBoxViewKit.buildCardHeader(
                    context = ctx,
                    title = editingTitle,
                    trailing = headerTrailing,
                ),
            )

            if (!nodeState.reachable) {
                addView(
                    GravBoxViewKit.buildBanner(ctx, tr.configOfflineNotice, p.warning),
                    LinearLayout.LayoutParams(
                        ViewGroup.LayoutParams.MATCH_PARENT,
                        ViewGroup.LayoutParams.WRAP_CONTENT,
                    ).apply { topMargin = ctx.glassDpPx(10f) },
                )
            }

            // Bot Name, Group Handle, Wake Aliases
            addView(GravBoxViewKit.buildFieldLabel(ctx, tr.botNameLabel, topDp = 12f))
            addView(
                GlassInput(ctx).apply {
                    hint = tr.botNamePlaceholder
                    editText.inputType = InputType.TYPE_CLASS_TEXT
                    text = botNameDraft
                    onTextChanged = { txt ->
                        if (txt != botNameDraft) {
                            botNameDraft = txt
                            configDirty = true
                        }
                    }
                },
                LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT),
            )

            addView(GravBoxViewKit.buildFieldLabel(ctx, tr.botHandleLabel, topDp = 8f))
            addView(
                GlassInput(ctx).apply {
                    hint = tr.botHandlePlaceholder
                    editText.typeface = Typeface.MONOSPACE
                    editText.inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS
                    text = botHandleDraft
                    onTextChanged = { txt ->
                        if (txt != botHandleDraft) {
                            botHandleDraft = txt
                            configDirty = true
                        }
                    }
                },
                LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT),
            )
            addView(GravBoxViewKit.buildSupportingText(ctx, tr.botHandleHint))

            addView(GravBoxViewKit.buildFieldLabel(ctx, tr.botAliasesLabel, topDp = 8f))
            addView(
                GlassInput(ctx).apply {
                    hint = tr.botAliasesPlaceholder
                    editText.inputType = InputType.TYPE_CLASS_TEXT
                    text = botAliasesDraft
                    onTextChanged = { txt ->
                        if (txt != botAliasesDraft) {
                            botAliasesDraft = txt
                            configDirty = true
                        }
                    }
                },
                LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT),
            )
            addView(GravBoxViewKit.buildSupportingText(ctx, tr.botAliasesHint))

            addView(GravBoxViewKit.buildHairline(ctx, 10f, 6f))

            // ① Agent Engine Selector + Live Auth Panel (with In-App OAuth!)
            val backendRow = LinearLayout(ctx).apply {
                orientation = LinearLayout.HORIZONTAL
                gravity = Gravity.CENTER_VERTICAL
                setPadding(ctx.glassDpPx(4f), ctx.glassDpPx(4f), 0, ctx.glassDpPx(4f))
                addView(
                    TextView(ctx).apply {
                        text = tr.backendEngineLabel
                        setTextSize(TypedValue.COMPLEX_UNIT_SP, 14f)
                        typeface = Typeface.create(Typeface.DEFAULT, Typeface.BOLD)
                        setTextColor(p.text)
                    },
                    LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f),
                )
                addView(
                    GlassSelect(ctx).apply {
                        buttonSize = GlassButtonSize.SM
                        shadowInsetDp = 4f
                        options = LocalServerClient.VALID_BACKENDS
                        selectedIndex = LocalServerClient.VALID_BACKENDS.indexOf(selectedBackend).coerceAtLeast(0)
                        onOptionSelected = { _, value ->
                            if (selectedBackend != value) {
                                selectedBackend = value
                                configDirty = true
                                onStateChanged()
                            }
                        }
                    },
                )
            }
            addView(backendRow)

            val probe = backendProbes.firstOrNull { it.id == selectedBackend }
            addView(buildBackendAuthPanel(ctx, selectedBackend, probe))

            // Optional API Key field for backends that support API Key (.env)
            val apiKeyEnvName = probe?.apiKeyEnv?.ifBlank { defaultApiKeyEnv(selectedBackend) }
                ?: defaultApiKeyEnv(selectedBackend)
            if (apiKeyEnvName.isNotEmpty()) {
                val hasSavedKey = (probe?.hasApiKey == true) ||
                    (loadedConfig.backend == selectedBackend && loadedConfig.hasApiKey)
                addView(
                    buildSecretInputSection(
                        ctx = ctx,
                        label = tr.apiKeyLabel(apiKeyEnvName),
                        placeholder = if (hasSavedKey) tr.apiKeyConfiguredPlaceholder else tr.apiKeyEmptyPlaceholder,
                        currentValue = apiKeyDraft,
                        visible = apiKeyVisible,
                        onVisibleChange = { apiKeyVisible = it },
                        onValueChange = { txt ->
                            if (txt != apiKeyDraft) {
                                apiKeyDraft = txt
                                configDirty = true
                            }
                        },
                        supportingHint = if (hasSavedKey) tr.apiKeySavedHint else null,
                        supportingColor = p.success,
                    ),
                )
            }

            addView(GravBoxViewKit.buildHairline(ctx, 10f, 6f))

            // ② Feishu Credentials
            addView(GravBoxViewKit.buildFieldLabel(ctx, tr.feishuAppIdLabel, topDp = 4f))
            addView(
                GlassInput(ctx).apply {
                    hint = tr.feishuAppIdPlaceholder
                    editText.typeface = Typeface.MONOSPACE
                    editText.inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS
                    text = appIdDraft
                    onTextChanged = { txt ->
                        if (txt != appIdDraft) {
                            appIdDraft = txt
                            appIdError = null
                            configDirty = true
                        }
                    }
                },
                LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT),
            )
            appIdError?.let { err ->
                addView(GravBoxViewKit.buildSupportingText(ctx, err, p.danger))
            }

            addView(
                buildSecretInputSection(
                    ctx = ctx,
                    label = tr.feishuAppSecretLabel,
                    placeholder = if (loadedConfig.hasAppSecret) {
                        tr.feishuAppSecretConfiguredPlaceholder
                    } else {
                        tr.feishuAppSecretEmptyPlaceholder
                    },
                    currentValue = appSecretDraft,
                    visible = secretVisible,
                    onVisibleChange = { secretVisible = it },
                    onValueChange = { txt ->
                        if (txt != appSecretDraft) {
                            appSecretDraft = txt
                            appSecretError = null
                            configDirty = true
                        }
                    },
                    supportingHint = appSecretError ?: if (loadedConfig.hasAppSecret) tr.secretConfiguredHint else null,
                    supportingColor = if (appSecretError != null) p.danger else p.success,
                ),
            )

            // ③ Owner Open ID + 1-tap Sync Owners button
            val currentOwnerSet = LocalServerClient.parseOwnerOpenIds(ownerIdsDraft).toSet()
            val missingKnownOwners = nodeState.knownOwnerOpenIds.filter { it !in currentOwnerSet }
            val ownerHeaderRow = LinearLayout(ctx).apply {
                orientation = LinearLayout.HORIZONTAL
                gravity = Gravity.CENTER_VERTICAL
                setPadding(ctx.glassDpPx(6f), ctx.glassDpPx(8f), ctx.glassDpPx(4f), ctx.glassDpPx(2f))
                addView(
                    TextView(ctx).apply {
                        text = tr.ownerOpenIdsLabel
                        setTextSize(TypedValue.COMPLEX_UNIT_SP, 12.5f)
                        typeface = Typeface.create(Typeface.DEFAULT, Typeface.BOLD)
                        setTextColor(p.textMuted)
                    },
                    LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f),
                )
                if (missingKnownOwners.isNotEmpty()) {
                    addView(
                        GravBoxViewKit.buildClearButton(
                            context = ctx,
                            label = tr.syncOwnersAction,
                            size = GlassButtonSize.XS,
                            icon = GlassIconType.USER,
                            onClick = {
                                val merged = (LocalServerClient.parseOwnerOpenIds(ownerIdsDraft) + missingKnownOwners).distinct()
                                ownerIdsDraft = merged.joinToString(", ")
                                configDirty = true
                                GlassToaster.of(ctx).show(tr.syncOwnersAction, tr.syncOwnersAppliedHint, icon = GlassIconType.CHECK)
                                onStateChanged()
                            },
                        ),
                    )
                }
            }
            addView(ownerHeaderRow)
            addView(
                GlassInput(ctx).apply {
                    hint = tr.ownerOpenIdsPlaceholder
                    editText.typeface = Typeface.MONOSPACE
                    editText.inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS
                    text = ownerIdsDraft
                    onTextChanged = { txt ->
                        if (txt != ownerIdsDraft) {
                            ownerIdsDraft = txt
                            configDirty = true
                        }
                    }
                },
                LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT),
            )
            addView(GravBoxViewKit.buildSupportingText(ctx, tr.ownerOpenIdsHint))

            addView(GravBoxViewKit.buildHairline(ctx, 8f, 8f))

            // ④ Unified Brain & Exclusive Phone Host Gateway switches (IN-PLACE toggle, NEVER rebuilds page!)
            val brainSwitch = GlassSwitch(ctx).apply {
                setCheckedImmediate(unifiedBrain)
                onCheckedChanged = { checked ->
                    if (unifiedBrain != checked) {
                        unifiedBrain = checked
                        configDirty = true
                    }
                }
            }
            addView(
                GravBoxViewKit.buildListRow(
                    context = ctx,
                    title = tr.unifiedBrainTitle,
                    subtitle = tr.unifiedBrainDesc,
                    trailing = brainSwitch,
                ),
            )

            addView(GravBoxViewKit.buildHairline(ctx, 6f, 6f))

            val otherHostBot = bots.firstOrNull {
                it.botId != selectedBotId && it.androidGatewayEnabled && it.androidGatewayPort == androidGatewayPort
            }
            val takeoverBannerHolder = FrameLayout(ctx).apply {
                visibility = if (androidGatewayEnabled && otherHostBot != null) View.VISIBLE else View.GONE
                if (otherHostBot != null) {
                    addView(
                        GravBoxViewKit.buildBanner(
                            ctx,
                            tr.gatewayPortConflictHint(displayBotName(otherHostBot), androidGatewayPort),
                            p.accent,
                        ),
                        FrameLayout.LayoutParams(
                            ViewGroup.LayoutParams.MATCH_PARENT,
                            ViewGroup.LayoutParams.WRAP_CONTENT,
                        ),
                    )
                }
            }

            val gwSwitch = GlassSwitch(ctx).apply {
                setCheckedImmediate(androidGatewayEnabled)
                onCheckedChanged = { checked ->
                    if (androidGatewayEnabled != checked) {
                        androidGatewayEnabled = checked
                        configDirty = true
                        // Update banner visibility IN-PLACE so GlassSwitch animates smoothly with ZERO page rebuild or backdrop jump!
                        takeoverBannerHolder.visibility = if (checked && otherHostBot != null) View.VISIBLE else View.GONE
                    }
                }
            }
            addView(
                GravBoxViewKit.buildListRow(
                    context = ctx,
                    title = tr.wizardExclusiveGatewayTitle,
                    subtitle = tr.androidGatewayDesc,
                    trailing = gwSwitch,
                ),
            )
            addView(
                takeoverBannerHolder,
                LinearLayout.LayoutParams(
                    ViewGroup.LayoutParams.MATCH_PARENT,
                    ViewGroup.LayoutParams.WRAP_CONTENT,
                ).apply { topMargin = ctx.glassDpPx(8f) },
            )

            val cfgMsg = configFeedbackMessage
            if (!cfgMsg.isNullOrBlank()) {
                addView(
                    GravBoxViewKit.buildBanner(
                        ctx,
                        cfgMsg,
                        if (configFeedbackIsError) p.danger else p.success,
                    ),
                    LinearLayout.LayoutParams(
                        ViewGroup.LayoutParams.MATCH_PARENT,
                        ViewGroup.LayoutParams.WRAP_CONTENT,
                    ).apply { topMargin = ctx.glassDpPx(10f) },
                )
            }

            // Primary CTA Row: Save | Save & Start (or Save & Restart)
            val botIsRunning = selectedSummary?.running == true
            val ctaRow = LinearLayout(ctx).apply {
                orientation = LinearLayout.HORIZONTAL
                gravity = Gravity.CENTER_VERTICAL
                clipChildren = false
                clipToPadding = false
                addView(
                    GravBoxViewKit.buildClearButton(
                        context = ctx,
                        label = tr.saveConfigAction,
                        size = GlassButtonSize.MD,
                        enabled = nodeState.reachable && !isActionBusy,
                        onClick = { saveConfig(startOrRestartAfterSave = false) },
                    ),
                    LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f).apply {
                        marginEnd = ctx.glassDpPx(6f)
                    },
                )
                addView(
                    GravBoxViewKit.buildTintedButton(
                        context = ctx,
                        label = if (botIsRunning) tr.saveAndRestartAction else tr.saveAndStartAction,
                        tintColor = p.accent,
                        size = GlassButtonSize.MD,
                        icon = if (botIsRunning) GlassIconType.REFRESH else GlassIconType.PLAY,
                        enabled = nodeState.reachable && !isActionBusy,
                        onClick = { saveConfig(startOrRestartAfterSave = true) },
                    ),
                    LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1.3f),
                )
            }
            addView(
                ctaRow,
                LinearLayout.LayoutParams(
                    ViewGroup.LayoutParams.MATCH_PARENT,
                    ViewGroup.LayoutParams.WRAP_CONTENT,
                ).apply { topMargin = ctx.glassDpPx(12f) },
            )
        }
        parent.addView(configCard, GravBoxViewKit.cardParams(ctx, 12f))

        // 4. Termux Helper Card (when online, auto-collapsed at bottom)
        if (nodeState.reachable) {
            parent.addView(buildTermuxHelperCard(ctx), GravBoxViewKit.cardParams(ctx, 12f))
        }
    }

    // ═════════════════════════════════════════════════════════════════════
    // 4-Step Native Add Bot Wizard
    // ═════════════════════════════════════════════════════════════════════

    private fun renderAddBotWizard(parent: LinearLayout) {
        val ctx = activity
        val tr = getTr()
        val p = GlassConfig.palette

        val wizardCard = GravBoxViewKit.buildGlassCard(context = ctx) {
            addView(
                GravBoxViewKit.buildCardHeader(
                    context = ctx,
                    title = tr.wizardTitle,
                    subtitle = tr.wizardStepLabel(wizardStep),
                    trailing = GravBoxViewKit.buildClearButton(
                        context = ctx,
                        label = tr.inAppOAuthCancelAction,
                        size = GlassButtonSize.XS,
                        icon = GlassIconType.CLOSE,
                        enabled = !isActionBusy,
                        onClick = { closeAddBotWizard() },
                    ),
                ),
            )

            // 4-Step Progress Pills
            val stepLabels = listOf(
                tr.wizardStepShort1,
                tr.wizardStepShort2,
                tr.wizardStepShort3,
                tr.wizardStepShort4,
            )
            val stepsRow = LinearLayout(ctx).apply {
                orientation = LinearLayout.HORIZONTAL
                gravity = Gravity.CENTER_VERTICAL
                setPadding(0, ctx.glassDpPx(10f), 0, ctx.glassDpPx(4f))
                stepLabels.forEachIndexed { idx, lbl ->
                    val col = when {
                        idx == wizardStep -> p.accent
                        idx < wizardStep -> p.success
                        else -> p.textMuted
                    }
                    val pill = GravBoxViewKit.buildStatusPill(ctx, lbl, col, withDot = idx == wizardStep).apply {
                        isClickable = true
                        setOnClickListener {
                            if (idx != wizardStep) {
                                wizardStep = idx
                                wizardError = null
                                onStateChanged()
                            }
                        }
                    }
                    addView(
                        pill,
                        LinearLayout.LayoutParams(
                            ViewGroup.LayoutParams.WRAP_CONTENT,
                            ViewGroup.LayoutParams.WRAP_CONTENT,
                        ).apply { if (idx < stepLabels.lastIndex) marginEnd = ctx.glassDpPx(5f) },
                    )
                }
            }
            addView(stepsRow)
            addView(GravBoxViewKit.buildHairline(ctx, 8f, 10f))

            when (wizardStep) {
                0 -> renderWizardStep1Agent(ctx, this)
                1 -> renderWizardStep2Auth(ctx, this)
                2 -> renderWizardStep3Feishu(ctx, this)
                else -> renderWizardStep4Admin(ctx, this)
            }

            wizardError?.let { err ->
                addView(
                    GravBoxViewKit.buildBanner(ctx, err, p.danger),
                    LinearLayout.LayoutParams(
                        ViewGroup.LayoutParams.MATCH_PARENT,
                        ViewGroup.LayoutParams.WRAP_CONTENT,
                    ).apply { topMargin = ctx.glassDpPx(10f) },
                )
            }

            // Navigation Footer
            addView(GravBoxViewKit.buildHairline(ctx, 12f, 10f))
            val navRow = LinearLayout(ctx).apply {
                orientation = LinearLayout.HORIZONTAL
                gravity = Gravity.CENTER_VERTICAL
                clipChildren = false
                clipToPadding = false
                if (wizardStep > 0) {
                    addView(
                        GravBoxViewKit.buildClearButton(
                            context = ctx,
                            label = tr.wizardPrevAction,
                            size = GlassButtonSize.MD,
                            enabled = !isActionBusy,
                            onClick = {
                                wizardStep = (wizardStep - 1).coerceAtLeast(0)
                                wizardError = null
                                onStateChanged()
                            },
                        ),
                        LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 0.9f).apply {
                            marginEnd = ctx.glassDpPx(6f)
                        },
                    )
                }
                if (wizardStep < 3) {
                    addView(
                        GravBoxViewKit.buildTintedButton(
                            context = ctx,
                            label = tr.wizardNextAction,
                            tintColor = p.accent,
                            size = GlassButtonSize.MD,
                            icon = GlassIconType.ARROW_RIGHT,
                            enabled = !isActionBusy,
                            onClick = {
                                if (wizardStep == 2 && (wizardAppIdDraft.trim().isEmpty() || wizardAppSecretDraft.trim().isEmpty())) {
                                    wizardError = tr.missingCredentialsBanner
                                    onStateChanged()
                                } else {
                                    wizardStep = (wizardStep + 1).coerceAtMost(3)
                                    wizardError = null
                                    onStateChanged()
                                }
                            },
                        ),
                        LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1.3f),
                    )
                } else {
                    addView(
                        GravBoxViewKit.buildClearButton(
                            context = ctx,
                            label = tr.wizardFinishSaveAction,
                            size = GlassButtonSize.MD,
                            enabled = !isActionBusy,
                            onClick = { finishAddBotWizard(startImmediately = false) },
                        ),
                        LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 0.95f).apply {
                            marginEnd = ctx.glassDpPx(6f)
                        },
                    )
                    addView(
                        GravBoxViewKit.buildTintedButton(
                            context = ctx,
                            label = tr.wizardFinishStartAction,
                            tintColor = p.success,
                            size = GlassButtonSize.MD,
                            icon = GlassIconType.PLAY,
                            enabled = !isActionBusy,
                            onClick = { finishAddBotWizard(startImmediately = true) },
                        ),
                        LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1.35f),
                    )
                }
            }
            addView(navRow)
        }
        parent.addView(wizardCard, GravBoxViewKit.cardParams(ctx, 8f))
    }

    private fun renderWizardStep1Agent(ctx: Activity, container: LinearLayout) {
        val tr = getTr()
        val p = GlassConfig.palette

        container.addView(GravBoxViewKit.buildFieldLabel(ctx, tr.botNameLabel, topDp = 0f))
        container.addView(
            GlassInput(ctx).apply {
                hint = tr.botNamePlaceholder
                editText.inputType = InputType.TYPE_CLASS_TEXT
                text = wizardNameDraft
                onTextChanged = { wizardNameDraft = it }
            },
            LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT),
        )

        val beRow = LinearLayout(ctx).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            setPadding(ctx.glassDpPx(4f), ctx.glassDpPx(12f), 0, ctx.glassDpPx(6f))
            addView(
                TextView(ctx).apply {
                    text = tr.backendEngineLabel
                    setTextSize(TypedValue.COMPLEX_UNIT_SP, 14f)
                    typeface = Typeface.create(Typeface.DEFAULT, Typeface.BOLD)
                    setTextColor(p.text)
                },
                LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f),
            )
            addView(
                GlassSelect(ctx).apply {
                    buttonSize = GlassButtonSize.SM
                    shadowInsetDp = 4f
                    options = LocalServerClient.VALID_BACKENDS
                    selectedIndex = LocalServerClient.VALID_BACKENDS.indexOf(wizardBackend).coerceAtLeast(0)
                    onOptionSelected = { _, value ->
                        if (wizardBackend != value) {
                            wizardBackend = value
                            cancelInAppOAuth()
                            onStateChanged()
                        }
                    }
                },
            )
        }
        container.addView(beRow)

        val probe = backendProbes.firstOrNull { it.id == wizardBackend }
        val (stLabel, stCol) = when {
            probe == null -> tr.badgeCliChecking to p.textMuted
            probe.installed -> tr.badgeInstalled to p.success
            else -> tr.badgeCliMissing to p.danger
        }
        val installCmd = probe?.installCmd?.ifBlank { defaultInstallCmd(wizardBackend) } ?: defaultInstallCmd(wizardBackend)
        val statusBox = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(ctx.glassDpPx(12f), ctx.glassDpPx(10f), ctx.glassDpPx(12f), ctx.glassDpPx(10f))
            background = GradientDrawable().apply {
                cornerRadius = ctx.glassDp(16f)
                setColor(withAlpha(stCol, if (p.isDark) 0.14f else 0.08f))
                setStroke(ctx.glassDpPx(1f), withAlpha(stCol, if (p.isDark) 0.36f else 0.24f))
            }
            addView(
                GravBoxViewKit.buildListRow(
                    context = ctx,
                    title = probe?.displayName ?: wizardBackend,
                    subtitle = if (probe?.installed == true) probe.binPath else tr.t("CLI not installed yet in Termux", "Termux 尚未安装该 CLI"),
                    trailing = GravBoxViewKit.buildStatusPill(ctx, stLabel, stCol),
                ),
            )
            val actRow = LinearLayout(ctx).apply {
                orientation = LinearLayout.HORIZONTAL
                gravity = Gravity.CENTER_VERTICAL
                setPadding(0, ctx.glassDpPx(8f), 0, 0)
                if (probe != null && !probe.installed && installCmd.isNotEmpty()) {
                    addView(
                        GravBoxViewKit.buildTintedButton(
                            context = ctx,
                            label = tr.installCliAction,
                            tintColor = p.accent,
                            size = GlassButtonSize.XS,
                            icon = GlassIconType.DOWNLOAD,
                            onClick = { runTermuxShellCommand(installCmd, background = false) },
                        ),
                        LinearLayout.LayoutParams(
                            ViewGroup.LayoutParams.WRAP_CONTENT,
                            ViewGroup.LayoutParams.WRAP_CONTENT,
                        ).apply { marginEnd = ctx.glassDpPx(6f) },
                    )
                }
                addView(
                    GravBoxViewKit.buildClearButton(
                        context = ctx,
                        label = tr.recheckAuthAction,
                        size = GlassButtonSize.XS,
                        icon = GlassIconType.REFRESH,
                        enabled = !isProbingBackends,
                        onClick = { refreshBackends() },
                    ),
                )
            }
            addView(actRow)
        }
        container.addView(
            statusBox,
            LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT).apply {
                topMargin = ctx.glassDpPx(6f)
            },
        )
    }

    private fun renderWizardStep2Auth(ctx: Activity, container: LinearLayout) {
        val tr = getTr()
        val p = GlassConfig.palette
        val probe = backendProbes.firstOrNull { it.id == wizardBackend }
        container.addView(buildBackendAuthPanel(ctx, wizardBackend, probe))

        val apiKeyEnvName = probe?.apiKeyEnv?.ifBlank { defaultApiKeyEnv(wizardBackend) } ?: defaultApiKeyEnv(wizardBackend)
        if (apiKeyEnvName.isNotEmpty()) {
            container.addView(
                buildSecretInputSection(
                    ctx = ctx,
                    label = tr.apiKeyLabel(apiKeyEnvName),
                    placeholder = tr.apiKeyEmptyPlaceholder,
                    currentValue = wizardApiKeyDraft,
                    visible = wizardApiKeyVisible,
                    onVisibleChange = { wizardApiKeyVisible = it },
                    onValueChange = { wizardApiKeyDraft = it },
                    supportingHint = if (probe?.hasApiKey == true) tr.apiKeySavedHint else null,
                    supportingColor = p.success,
                ),
            )
        }
    }

    private fun renderWizardStep3Feishu(ctx: Activity, container: LinearLayout) {
        val tr = getTr()
        container.addView(GravBoxViewKit.buildFieldLabel(ctx, tr.feishuAppIdLabel, topDp = 0f))
        container.addView(
            GlassInput(ctx).apply {
                hint = tr.feishuAppIdPlaceholder
                editText.typeface = Typeface.MONOSPACE
                editText.inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS
                text = wizardAppIdDraft
                onTextChanged = {
                    wizardAppIdDraft = it
                    wizardError = null
                }
            },
            LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT),
        )

        container.addView(
            buildSecretInputSection(
                ctx = ctx,
                label = tr.feishuAppSecretLabel,
                placeholder = tr.feishuAppSecretEmptyPlaceholder,
                currentValue = wizardAppSecretDraft,
                visible = wizardSecretVisible,
                onVisibleChange = { wizardSecretVisible = it },
                onValueChange = {
                    wizardAppSecretDraft = it
                    wizardError = null
                },
                supportingHint = null,
                supportingColor = GlassConfig.palette.textMuted,
            ),
        )

        container.addView(GravBoxViewKit.buildFieldLabel(ctx, tr.botHandleLabel, topDp = 8f))
        container.addView(
            GlassInput(ctx).apply {
                hint = tr.botHandlePlaceholder
                editText.typeface = Typeface.MONOSPACE
                editText.inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS
                text = wizardHandleDraft
                onTextChanged = { wizardHandleDraft = it }
            },
            LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT),
        )
        container.addView(GravBoxViewKit.buildSupportingText(ctx, tr.botHandleHint))

        container.addView(GravBoxViewKit.buildFieldLabel(ctx, tr.botAliasesLabel, topDp = 8f))
        container.addView(
            GlassInput(ctx).apply {
                hint = tr.botAliasesPlaceholder
                editText.inputType = InputType.TYPE_CLASS_TEXT
                text = wizardAliasesDraft
                onTextChanged = { wizardAliasesDraft = it }
            },
            LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT),
        )
        container.addView(GravBoxViewKit.buildSupportingText(ctx, tr.botAliasesHint))

        container.addView(GravBoxViewKit.buildHairline(ctx, 8f, 8f))
        val brainSw = GlassSwitch(ctx).apply {
            setCheckedImmediate(wizardUnifiedBrain)
            onCheckedChanged = { wizardUnifiedBrain = it }
        }
        container.addView(
            GravBoxViewKit.buildListRow(
                context = ctx,
                title = tr.unifiedBrainTitle,
                subtitle = tr.unifiedBrainDesc,
                trailing = brainSw,
            ),
        )
    }

    private fun renderWizardStep4Admin(ctx: Activity, container: LinearLayout) {
        val tr = getTr()
        val p = GlassConfig.palette

        val manualOwnersContainer = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            visibility = if (wizardAutoBindAdmin) View.GONE else View.VISIBLE

            val headerRow = LinearLayout(ctx).apply {
                orientation = LinearLayout.HORIZONTAL
                gravity = Gravity.CENTER_VERTICAL
                setPadding(ctx.glassDpPx(6f), ctx.glassDpPx(8f), ctx.glassDpPx(4f), ctx.glassDpPx(2f))
                addView(
                    TextView(ctx).apply {
                        text = tr.ownerOpenIdsLabel
                        setTextSize(TypedValue.COMPLEX_UNIT_SP, 12.5f)
                        typeface = Typeface.create(Typeface.DEFAULT, Typeface.BOLD)
                        setTextColor(p.textMuted)
                    },
                    LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f),
                )
                if (nodeState.knownOwnerOpenIds.isNotEmpty()) {
                    addView(
                        GravBoxViewKit.buildClearButton(
                            context = ctx,
                            label = tr.syncOwnersAction,
                            size = GlassButtonSize.XS,
                            icon = GlassIconType.USER,
                            onClick = {
                                wizardOwnerIdsDraft = nodeState.knownOwnerOpenIds.joinToString(", ")
                                GlassToaster.of(ctx).show(tr.syncOwnersAction, tr.syncOwnersAppliedHint, icon = GlassIconType.CHECK)
                                onStateChanged()
                            },
                        ),
                    )
                }
            }
            addView(headerRow)
            addView(
                GlassInput(ctx).apply {
                    hint = tr.ownerOpenIdsPlaceholder
                    editText.typeface = Typeface.MONOSPACE
                    editText.inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS
                    text = wizardOwnerIdsDraft
                    onTextChanged = { wizardOwnerIdsDraft = it }
                },
                LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT),
            )
        }

        val autoBindSw = GlassSwitch(ctx).apply {
            setCheckedImmediate(wizardAutoBindAdmin)
            onCheckedChanged = { checked ->
                wizardAutoBindAdmin = checked
                manualOwnersContainer.visibility = if (checked) View.GONE else View.VISIBLE
            }
        }
        container.addView(
            GravBoxViewKit.buildListRow(
                context = ctx,
                title = tr.wizardAutoBindAdminTitle,
                subtitle = tr.wizardAutoBindAdminDesc,
                trailing = autoBindSw,
            ),
        )
        container.addView(manualOwnersContainer)

        container.addView(GravBoxViewKit.buildHairline(ctx, 10f, 10f))

        val curHostBot = nodeState.bots.firstOrNull { it.androidGatewayEnabled && it.androidGatewayPort == 8766 }
        val takeoverNotice = FrameLayout(ctx).apply {
            visibility = if (wizardExclusiveGateway && curHostBot != null) View.VISIBLE else View.GONE
            if (curHostBot != null) {
                addView(
                    GravBoxViewKit.buildBanner(
                        ctx,
                        tr.gatewayPortConflictHint(displayBotName(curHostBot), 8766),
                        p.accent,
                    ),
                )
            }
        }
        val hostSw = GlassSwitch(ctx).apply {
            setCheckedImmediate(wizardExclusiveGateway)
            onCheckedChanged = { checked ->
                wizardExclusiveGateway = checked
                takeoverNotice.visibility = if (checked && curHostBot != null) View.VISIBLE else View.GONE
            }
        }
        container.addView(
            GravBoxViewKit.buildListRow(
                context = ctx,
                title = tr.wizardExclusiveGatewayTitle,
                subtitle = tr.wizardExclusiveGatewayDesc,
                trailing = hostSw,
            ),
        )
        container.addView(
            takeoverNotice,
            LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT).apply {
                topMargin = ctx.glassDpPx(8f)
            },
        )

        // Compact summary of all 4 steps
        container.addView(GravBoxViewKit.buildHairline(ctx, 10f, 8f))
        val nameDisplay = wizardNameDraft.trim().ifBlank { "${wizardBackend.uppercase(Locale.US)} Bot" }
        container.addView(GravBoxViewKit.buildKeyValueRow(ctx, tr.botNameLabel, nameDisplay))
        container.addView(GravBoxViewKit.buildKeyValueRow(ctx, tr.backendEngineLabel, wizardBackend, monospace = true))
        container.addView(
            GravBoxViewKit.buildKeyValueRow(
                ctx,
                tr.feishuAppIdLabel,
                wizardAppIdDraft.trim().ifBlank { tr.badgeConfigNeeded },
                monospace = true,
            ),
        )
    }

    // ── Shared UI Builders ───────────────────────────────────────────────

    private fun buildSecretInputSection(
        ctx: Activity,
        label: String,
        placeholder: String,
        currentValue: String,
        visible: Boolean,
        onVisibleChange: (Boolean) -> Unit,
        onValueChange: (String) -> Unit,
        supportingHint: String?,
        supportingColor: Int,
    ): LinearLayout {
        val tr = getTr()
        val p = GlassConfig.palette
        var visState = visible
        return LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            val headerRow = LinearLayout(ctx).apply {
                orientation = LinearLayout.HORIZONTAL
                gravity = Gravity.CENTER_VERTICAL
                setPadding(ctx.glassDpPx(6f), ctx.glassDpPx(8f), ctx.glassDpPx(4f), ctx.glassDpPx(2f))
                addView(
                    TextView(ctx).apply {
                        text = label
                        setTextSize(TypedValue.COMPLEX_UNIT_SP, 12.5f)
                        typeface = Typeface.create(Typeface.DEFAULT, Typeface.BOLD)
                        setTextColor(p.textMuted)
                    },
                    LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f),
                )
            }
            val input = GlassInput(ctx).apply {
                hint = placeholder
                editText.typeface = Typeface.MONOSPACE
                editText.inputType = if (visState) {
                    InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_VISIBLE_PASSWORD
                } else {
                    InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_PASSWORD
                }
                text = currentValue
                onTextChanged = onValueChange
            }
            val toggleBtn = GravBoxViewKit.buildClearButton(
                context = ctx,
                label = if (visState) tr.hideSecretDesc else tr.showSecretDesc,
                size = GlassButtonSize.XS,
                onClick = {
                    visState = !visState
                    onVisibleChange(visState)
                    val sel = input.editText.selectionEnd.coerceAtLeast(0)
                    input.editText.inputType = if (visState) {
                        InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_VISIBLE_PASSWORD
                    } else {
                        InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_PASSWORD
                    }
                    input.editText.typeface = Typeface.MONOSPACE
                    input.editText.setSelection(sel.coerceAtMost(input.text.length))
                },
            ).apply {
                val orig = onClick
                onClick = {
                    orig?.invoke()
                    text = if (visState) tr.hideSecretDesc else tr.showSecretDesc
                }
            }
            headerRow.addView(toggleBtn)
            addView(headerRow)
            addView(
                input,
                LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT),
            )
            if (!supportingHint.isNullOrBlank()) {
                addView(GravBoxViewKit.buildSupportingText(ctx, supportingHint, supportingColor))
            }
        }
    }

    private fun buildBotRowItem(ctx: Activity, bot: ManagedBotSummary): LinearLayout {
        val tr = getTr()
        val p = GlassConfig.palette
        val isSelected = bot.botId == selectedBotId

        return LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(ctx.glassDpPx(10f), ctx.glassDpPx(8f), ctx.glassDpPx(10f), ctx.glassDpPx(8f))
            if (isSelected) {
                background = GradientDrawable().apply {
                    cornerRadius = ctx.glassDp(16f)
                    setColor(withAlpha(p.accent, if (p.isDark) 0.16f else 0.09f))
                    setStroke(ctx.glassDpPx(1f), withAlpha(p.accent, if (p.isDark) 0.42f else 0.30f))
                }
            }

            val topRow = LinearLayout(ctx).apply {
                orientation = LinearLayout.HORIZONTAL
                gravity = Gravity.CENTER_VERTICAL
                val nameCol = LinearLayout(ctx).apply {
                    orientation = LinearLayout.VERTICAL
                    val titleRow = LinearLayout(ctx).apply {
                        orientation = LinearLayout.HORIZONTAL
                        gravity = Gravity.CENTER_VERTICAL
                        addView(
                            TextView(ctx).apply {
                                text = displayBotName(bot)
                                setTextSize(TypedValue.COMPLEX_UNIT_SP, 15f)
                                typeface = Typeface.create(Typeface.DEFAULT, Typeface.BOLD)
                                setTextColor(p.text)
                                maxLines = 1
                                ellipsize = TextUtils.TruncateAt.END
                            },
                        )
                        if (bot.isDefault) {
                            addView(
                                GravBoxViewKit.buildStatusPill(ctx, tr.badgePrimaryBot, p.accent, withDot = false),
                                LinearLayout.LayoutParams(
                                    ViewGroup.LayoutParams.WRAP_CONTENT,
                                    ViewGroup.LayoutParams.WRAP_CONTENT,
                                ).apply { marginStart = ctx.glassDpPx(6f) },
                            )
                        }
                        if (bot.androidGatewayEnabled) {
                            addView(
                                GravBoxViewKit.buildStatusPill(ctx, tr.t("Host", "主控"), p.success, withDot = false),
                                LinearLayout.LayoutParams(
                                    ViewGroup.LayoutParams.WRAP_CONTENT,
                                    ViewGroup.LayoutParams.WRAP_CONTENT,
                                ).apply { marginStart = ctx.glassDpPx(5f) },
                            )
                        }
                        if (bot.needsRestart && bot.running) {
                            addView(
                                GravBoxViewKit.buildStatusPill(ctx, tr.badgeNeedsRestart, p.warning, withDot = false),
                                LinearLayout.LayoutParams(
                                    ViewGroup.LayoutParams.WRAP_CONTENT,
                                    ViewGroup.LayoutParams.WRAP_CONTENT,
                                ).apply { marginStart = ctx.glassDpPx(5f) },
                            )
                        }
                    }
                    addView(titleRow)
                    val metaParts = mutableListOf<String>()
                    metaParts.add(bot.backend)
                    if (bot.appId.isNotBlank()) {
                        metaParts.add(if (bot.appId.length > 14) "${bot.appId.take(12)}…" else bot.appId)
                    } else {
                        metaParts.add(tr.badgeConfigNeeded)
                    }
                    if (bot.pluginsTotalCount > 0) {
                        metaParts.add("${tr.tabServerPlugins} ${bot.pluginsEnabledCount}/${bot.pluginsTotalCount}")
                    }
                    if (bot.running && bot.pid != null) {
                        metaParts.add(tr.botDetailLine(bot.pid, bot.uptimeSecs))
                    }
                    addView(
                        TextView(ctx).apply {
                            text = metaParts.joinToString(" · ")
                            setTextSize(TypedValue.COMPLEX_UNIT_SP, 12f)
                            typeface = Typeface.MONOSPACE
                            setTextColor(p.textMuted)
                            maxLines = 2
                            setPadding(0, ctx.glassDpPx(2f), 0, 0)
                        },
                    )
                }
                addView(nameCol, LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))

                val (stLabel, stColor) = when {
                    bot.running -> tr.badgeRunning to p.success
                    bot.isConfigReady -> tr.badgeStopped to p.warning
                    else -> tr.badgeConfigNeeded to p.textMuted
                }
                addView(
                    GravBoxViewKit.buildStatusPill(ctx, stLabel, stColor),
                    LinearLayout.LayoutParams(
                        ViewGroup.LayoutParams.WRAP_CONTENT,
                        ViewGroup.LayoutParams.WRAP_CONTENT,
                    ).apply { marginStart = ctx.glassDpPx(8f) },
                )
            }
            addView(topRow)

            val btnRow = LinearLayout(ctx).apply {
                orientation = LinearLayout.HORIZONTAL
                gravity = Gravity.CENTER_VERTICAL
                clipChildren = false
                clipToPadding = false
                setPadding(0, ctx.glassDpPx(8f), 0, 0)

                addView(
                    GravBoxViewKit.buildClearButton(
                        context = ctx,
                        label = if (isSelected) tr.selectedBotBadge else tr.selectBotAction,
                        size = GlassButtonSize.XS,
                        icon = if (isSelected) GlassIconType.CHECK else GlassIconType.SLIDERS,
                        textColor = if (isSelected) p.accent else null,
                        enabled = !isActionBusy,
                        onClick = { selectBot(bot.botId) },
                    ),
                    LinearLayout.LayoutParams(
                        ViewGroup.LayoutParams.WRAP_CONTENT,
                        ViewGroup.LayoutParams.WRAP_CONTENT,
                    ).apply { marginEnd = ctx.glassDpPx(6f) },
                )

                if (!bot.running) {
                    addView(
                        GravBoxViewKit.buildTintedButton(
                            context = ctx,
                            label = tr.startLocalBot,
                            tintColor = p.success,
                            size = GlassButtonSize.XS,
                            icon = GlassIconType.PLAY,
                            enabled = !isActionBusy,
                            onClick = { startBot(bot.botId) },
                        ),
                        LinearLayout.LayoutParams(
                            ViewGroup.LayoutParams.WRAP_CONTENT,
                            ViewGroup.LayoutParams.WRAP_CONTENT,
                        ).apply { marginEnd = ctx.glassDpPx(6f) },
                    )
                } else {
                    addView(
                        GravBoxViewKit.buildClearButton(
                            context = ctx,
                            label = tr.restartBotAction,
                            size = GlassButtonSize.XS,
                            icon = GlassIconType.REFRESH,
                            enabled = !isActionBusy,
                            onClick = { restartBot(bot.botId) },
                        ),
                        LinearLayout.LayoutParams(
                            ViewGroup.LayoutParams.WRAP_CONTENT,
                            ViewGroup.LayoutParams.WRAP_CONTENT,
                        ).apply { marginEnd = ctx.glassDpPx(6f) },
                    )
                    addView(
                        GravBoxViewKit.buildClearButton(
                            context = ctx,
                            label = tr.stopLocalBot,
                            size = GlassButtonSize.XS,
                            textColor = p.danger,
                            enabled = !isActionBusy,
                            onClick = { stopBot(bot.botId) },
                        ),
                        LinearLayout.LayoutParams(
                            ViewGroup.LayoutParams.WRAP_CONTENT,
                            ViewGroup.LayoutParams.WRAP_CONTENT,
                        ).apply { marginEnd = ctx.glassDpPx(6f) },
                    )
                }

                addView(View(ctx), LinearLayout.LayoutParams(0, 1, 1f))

                if (!bot.isDefault) {
                    addView(
                        GravBoxViewKit.buildClearButton(
                            context = ctx,
                            label = tr.deleteBotAction,
                            size = GlassButtonSize.XS,
                            icon = GlassIconType.TRASH,
                            textColor = p.danger,
                            enabled = !isActionBusy,
                            onClick = { confirmDeleteBot(bot) },
                        ),
                    )
                }
            }
            addView(btnRow)
        }
    }

    private fun buildBackendAuthPanel(
        ctx: Activity,
        backendId: String,
        probe: BackendProbeInfo?,
    ): LinearLayout {
        val tr = getTr()
        val p = GlassConfig.palette
        val (statusLabel, statusColor) = when {
            !nodeState.reachable -> tr.badgeOffline to p.textMuted
            isProbingBackends && probe == null -> tr.badgeCliChecking to p.textMuted
            probe == null -> tr.badgeCliChecking to p.textMuted
            !probe.installed -> tr.badgeCliMissing to p.danger
            probe.authStatus == "api_key" -> tr.badgeCliApiKey to p.success
            probe.authReady -> tr.badgeCliReady to p.success
            else -> tr.badgeCliUnauth to p.warning
        }

        val oauthCmd = probe?.oauthCmd?.ifBlank { defaultOauthCmd(backendId) } ?: defaultOauthCmd(backendId)
        val installCmd = probe?.installCmd?.ifBlank { defaultInstallCmd(backendId) } ?: defaultInstallCmd(backendId)
        val supportsInAppOAuth = backendId in setOf("agy", "claude", "codex", "opencode")
        val detailLine = when {
            probe == null -> backendId
            !probe.installed -> tr.t("CLI binary not found in Termux PATH", "未在 Termux 中检测到该 CLI")
            probe.email.isNotBlank() -> "${probe.email} · ${probe.binPath}"
            probe.authDetail.isNotBlank() -> "${probe.authDetail}${if (probe.binPath.isNotBlank()) " · ${probe.binPath}" else ""}"
            else -> probe.binPath
        }

        val activeSess = authSession?.takeIf { it.backend == backendId }

        return LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(ctx.glassDpPx(12f), ctx.glassDpPx(10f), ctx.glassDpPx(12f), ctx.glassDpPx(10f))
            background = GradientDrawable().apply {
                cornerRadius = ctx.glassDp(16f)
                setColor(withAlpha(statusColor, if (p.isDark) 0.14f else 0.08f))
                setStroke(ctx.glassDpPx(0.9f).coerceAtLeast(1), withAlpha(statusColor, if (p.isDark) 0.36f else 0.24f))
            }
            layoutParams = LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.WRAP_CONTENT,
            ).apply { topMargin = ctx.glassDpPx(6f) }

            addView(
                GravBoxViewKit.buildListRow(
                    context = ctx,
                    title = tr.agentAuthTitle,
                    subtitle = detailLine,
                    trailing = GravBoxViewKit.buildStatusPill(ctx, statusLabel, statusColor),
                ),
            )

            val actionsRow = LinearLayout(ctx).apply {
                orientation = LinearLayout.HORIZONTAL
                gravity = Gravity.CENTER_VERTICAL
                clipChildren = false
                clipToPadding = false
                setPadding(0, ctx.glassDpPx(8f), 0, 0)

                if (probe != null && !probe.installed && installCmd.isNotEmpty()) {
                    addView(
                        GravBoxViewKit.buildTintedButton(
                            context = ctx,
                            label = tr.installCliAction,
                            tintColor = p.accent,
                            size = GlassButtonSize.XS,
                            icon = GlassIconType.DOWNLOAD,
                            onClick = { runTermuxShellCommand(installCmd, background = false) },
                        ),
                        LinearLayout.LayoutParams(
                            ViewGroup.LayoutParams.WRAP_CONTENT,
                            ViewGroup.LayoutParams.WRAP_CONTENT,
                        ).apply { marginEnd = ctx.glassDpPx(6f) },
                    )
                }

                if (supportsInAppOAuth && nodeState.reachable && (probe == null || probe.installed)) {
                    addView(
                        GravBoxViewKit.buildTintedButton(
                            context = ctx,
                            label = tr.inAppOAuthStartAction,
                            tintColor = if (probe?.authReady == true) p.success else p.accent,
                            size = GlassButtonSize.XS,
                            icon = GlassIconType.LINK,
                            enabled = !authBusy,
                            onClick = { startInAppOAuth(backendId) },
                        ),
                        LinearLayout.LayoutParams(
                            ViewGroup.LayoutParams.WRAP_CONTENT,
                            ViewGroup.LayoutParams.WRAP_CONTENT,
                        ).apply { marginEnd = ctx.glassDpPx(6f) },
                    )
                }

                if (oauthCmd.isNotEmpty()) {
                    addView(
                        GravBoxViewKit.buildClearButton(
                            context = ctx,
                            label = tr.inAppOAuthFallbackTermux,
                            size = GlassButtonSize.XS,
                            icon = GlassIconType.TERMINAL,
                            onClick = { runTermuxShellCommand(oauthCmd, background = false) },
                        ),
                        LinearLayout.LayoutParams(
                            ViewGroup.LayoutParams.WRAP_CONTENT,
                            ViewGroup.LayoutParams.WRAP_CONTENT,
                        ).apply { marginEnd = ctx.glassDpPx(6f) },
                    )
                }

                if (nodeState.reachable) {
                    addView(
                        GravBoxViewKit.buildClearButton(
                            context = ctx,
                            label = tr.recheckAuthAction,
                            size = GlassButtonSize.XS,
                            icon = GlassIconType.REFRESH,
                            enabled = !isProbingBackends,
                            onClick = { refreshBackends() },
                        ),
                    )
                }
            }
            addView(actionsRow)

            // Active In-App OAuth Interactive Panel
            if (activeSess != null) {
                addView(GravBoxViewKit.buildHairline(ctx, 10f, 8f))
                if (activeSess.authUrl.isNotBlank()) {
                    val urlRow = LinearLayout(ctx).apply {
                        orientation = LinearLayout.HORIZONTAL
                        gravity = Gravity.CENTER_VERTICAL
                        addView(
                            GravBoxViewKit.buildTintedButton(
                                context = ctx,
                                label = tr.inAppOAuthOpenBrowserAction,
                                tintColor = p.accent,
                                size = GlassButtonSize.XS,
                                icon = GlassIconType.LINK,
                                onClick = { openUrlInBrowser(activeSess.authUrl) },
                            ),
                            LinearLayout.LayoutParams(
                                ViewGroup.LayoutParams.WRAP_CONTENT,
                                ViewGroup.LayoutParams.WRAP_CONTENT,
                            ).apply { marginEnd = ctx.glassDpPx(6f) },
                        )
                        addView(
                            GravBoxViewKit.buildClearButton(
                                context = ctx,
                                label = tr.copyAction,
                                size = GlassButtonSize.XS,
                                icon = GlassIconType.COPY,
                                onClick = {
                                    GravBoxViewKit.copyToClipboard(ctx, "OAuth URL", activeSess.authUrl)
                                    GlassToaster.of(ctx).show(tr.copyAction, tr.copiedToClipboardHint, icon = GlassIconType.COPY)
                                },
                            ),
                            LinearLayout.LayoutParams(
                                ViewGroup.LayoutParams.WRAP_CONTENT,
                                ViewGroup.LayoutParams.WRAP_CONTENT,
                            ).apply { marginEnd = ctx.glassDpPx(6f) },
                        )
                        addView(
                            GravBoxViewKit.buildClearButton(
                                context = ctx,
                                label = tr.inAppOAuthCancelAction,
                                size = GlassButtonSize.XS,
                                textColor = p.danger,
                                onClick = { cancelInAppOAuth() },
                            ),
                        )
                    }
                    addView(urlRow)
                } else if (activeSess.running) {
                    addView(
                        TextView(ctx).apply {
                            text = tr.inAppOAuthWaitingUrl
                            setTextSize(TypedValue.COMPLEX_UNIT_SP, 12f)
                            setTextColor(p.textMuted)
                        },
                    )
                }

                if (activeSess.lines.isNotEmpty()) {
                    addView(
                        TextView(ctx).apply {
                            text = activeSess.lines.takeLast(4).joinToString("\n")
                            typeface = Typeface.MONOSPACE
                            setTextSize(TypedValue.COMPLEX_UNIT_SP, 10.5f)
                            setTextColor(GravBoxViewKit.TerminalText)
                            setPadding(ctx.glassDpPx(10f), ctx.glassDpPx(8f), ctx.glassDpPx(10f), ctx.glassDpPx(8f))
                            background = GradientDrawable().apply {
                                cornerRadius = ctx.glassDp(12f)
                                setColor(GravBoxViewKit.TerminalBg)
                            }
                        },
                        LinearLayout.LayoutParams(
                            ViewGroup.LayoutParams.MATCH_PARENT,
                            ViewGroup.LayoutParams.WRAP_CONTENT,
                        ).apply { topMargin = ctx.glassDpPx(6f) },
                    )
                }

                if (activeSess.running) {
                    addView(
                        GlassInput(ctx).apply {
                            hint = tr.inAppOAuthCodePlaceholder
                            editText.typeface = Typeface.MONOSPACE
                            editText.inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS
                            text = authCodeDraft
                            onTextChanged = { authCodeDraft = it }
                        },
                        LinearLayout.LayoutParams(
                            ViewGroup.LayoutParams.MATCH_PARENT,
                            ViewGroup.LayoutParams.WRAP_CONTENT,
                        ).apply { topMargin = ctx.glassDpPx(8f) },
                    )
                    addView(
                        GravBoxViewKit.buildTintedButton(
                            context = ctx,
                            label = tr.inAppOAuthSubmitAction,
                            tintColor = p.success,
                            size = GlassButtonSize.SM,
                            icon = GlassIconType.CHECK,
                            enabled = !authBusy,
                            onClick = { submitInAppOAuthCode() },
                        ),
                        LinearLayout.LayoutParams(
                            ViewGroup.LayoutParams.MATCH_PARENT,
                            ViewGroup.LayoutParams.WRAP_CONTENT,
                        ).apply { topMargin = ctx.glassDpPx(6f) },
                    )
                } else if (activeSess.authReady) {
                    val okTxt = if (activeSess.email.isNotBlank()) {
                        "${tr.inAppOAuthSuccessHint} (${activeSess.email})"
                    } else {
                        tr.inAppOAuthSuccessHint
                    }
                    addView(
                        GravBoxViewKit.buildSupportingText(ctx, okTxt, p.success),
                        LinearLayout.LayoutParams(
                            ViewGroup.LayoutParams.MATCH_PARENT,
                            ViewGroup.LayoutParams.WRAP_CONTENT,
                        ).apply { topMargin = ctx.glassDpPx(6f) },
                    )
                }
            }
        }
    }

    private fun buildTermuxHelperCard(ctx: Activity): View {
        val tr = getTr()
        val p = GlassConfig.palette
        val online = nodeState.reachable
        return GravBoxViewKit.buildGlassCard(
            context = ctx,
            tintColor = if (!online) p.accent else Color.TRANSPARENT,
            tintMix = if (!online) 0.04f else 0f,
        ) {
            val toggleBtn = GravBoxViewKit.buildClearButton(
                context = ctx,
                label = if (termuxHelperExpanded) tr.t("Hide", "收起") else tr.t("Expand", "展开"),
                icon = if (termuxHelperExpanded) GlassIconType.CHEVRON_UP else GlassIconType.CHEVRON_DOWN,
                size = GlassButtonSize.XS,
                onClick = {
                    termuxHelperExpanded = !termuxHelperExpanded
                    termuxHelperUserToggled = true
                    onStateChanged()
                },
            )
            addView(
                GravBoxViewKit.buildCardHeader(
                    context = ctx,
                    title = if (online) tr.termuxHelperTitle else tr.termuxOnboardingTitle,
                    subtitle = if (online) tr.termuxHelperSubtitleInstalled else tr.termuxOnboardingSubtitle,
                    trailing = toggleBtn,
                ),
            )
            if (termuxHelperExpanded) {
                addView(GravBoxViewKit.buildHairline(ctx, 10f, 10f))

                // Step 1 — Install Termux (only 1 app needed; no Termux:API required)
                addView(
                    GravBoxViewKit.buildListRow(
                        context = ctx,
                        title = tr.termuxStep1Title,
                        subtitle = tr.termuxStep1Desc,
                        trailing = GravBoxViewKit.buildStatusPill(
                            ctx,
                            if (termuxInstalled) tr.badgeInstalled else tr.badgeNotInstalled,
                            if (termuxInstalled) p.success else p.warning,
                        ),
                    ),
                )
                if (!termuxInstalled) {
                    addView(
                        GravBoxViewKit.buildTintedButton(
                            context = ctx,
                            label = tr.termuxDownloadAction,
                            tintColor = p.accent,
                            size = GlassButtonSize.SM,
                            icon = GlassIconType.DOWNLOAD,
                            onClick = {
                                openUrlInBrowser(LocalServerClient.TERMUX_GITHUB_RELEASES_URL)
                                GlassToaster.of(ctx).show(
                                    tr.termuxLabel,
                                    tr.updateBrowserOpened,
                                    icon = GlassIconType.DOWNLOAD,
                                )
                            },
                        ),
                        LinearLayout.LayoutParams(
                            ViewGroup.LayoutParams.MATCH_PARENT,
                            ViewGroup.LayoutParams.WRAP_CONTENT,
                        ).apply { topMargin = ctx.glassDpPx(8f) },
                    )
                }

                addView(GravBoxViewKit.buildHairline(ctx, 10f, 10f))

                // Step 2 — One-time Init (fetches & runs scripts/install_termux.sh which sets allow-external-apps=true)
                addView(
                    GravBoxViewKit.buildListRow(
                        context = ctx,
                        title = tr.termuxStep2Title,
                        subtitle = tr.termuxStep2Desc,
                        trailing = GravBoxViewKit.buildStatusPill(
                            ctx,
                            if (online) tr.badgeConfigReady else tr.termuxStep2Badge,
                            if (online) p.success else p.accent,
                            withDot = online,
                        ),
                    ),
                )
                addView(
                    GravBoxViewKit.buildCopyableCommandBox(
                        context = ctx,
                        command = LocalServerClient.SETUP_INSTALL_CMD,
                        copyLabel = tr.copyAction,
                        onCopy = {
                            GravBoxViewKit.copyToClipboard(
                                ctx,
                                "GravBox Termux Init",
                                LocalServerClient.SETUP_INSTALL_CMD,
                            )
                            GlassToaster.of(ctx).show(
                                tr.copyAction,
                                tr.copiedToClipboardHint,
                                icon = GlassIconType.COPY,
                            )
                        },
                    ),
                    LinearLayout.LayoutParams(
                        ViewGroup.LayoutParams.MATCH_PARENT,
                        ViewGroup.LayoutParams.WRAP_CONTENT,
                    ).apply { topMargin = ctx.glassDpPx(8f) },
                )
                if (termuxInstalled) {
                    addView(
                        GravBoxViewKit.buildClearButton(
                            context = ctx,
                            label = tr.openTermuxDirect,
                            icon = GlassIconType.TERMINAL,
                            size = GlassButtonSize.SM,
                            onClick = { LocalServerClient.openTermuxApp(ctx) },
                        ),
                        LinearLayout.LayoutParams(
                            ViewGroup.LayoutParams.MATCH_PARENT,
                            ViewGroup.LayoutParams.WRAP_CONTENT,
                        ).apply { topMargin = ctx.glassDpPx(8f) },
                    )
                }

                addView(GravBoxViewKit.buildHairline(ctx, 10f, 10f))

                // Step 3 — One-tap Launch via RUN_COMMAND
                addView(
                    GravBoxViewKit.buildListRow(
                        context = ctx,
                        title = tr.termuxStep3Title,
                        subtitle = tr.termuxStep3Desc,
                        trailing = GravBoxViewKit.buildStatusPill(
                            ctx,
                            if (online) tr.badgeOnline else tr.badgeOffline,
                            if (online) p.success else p.warning,
                        ),
                    ),
                )
                if (!online) {
                    addView(
                        GravBoxViewKit.buildTintedButton(
                            context = ctx,
                            label = tr.launchTermuxEngine,
                            tintColor = p.accent,
                            size = GlassButtonSize.SM,
                            icon = GlassIconType.PLAY,
                            enabled = !isActionBusy,
                            onClick = { onLaunchEngineClick() },
                        ),
                        LinearLayout.LayoutParams(
                            ViewGroup.LayoutParams.MATCH_PARENT,
                            ViewGroup.LayoutParams.WRAP_CONTENT,
                        ).apply { topMargin = ctx.glassDpPx(8f) },
                    )
                }
            }
        }
    }

    // ═════════════════════════════════════════════════════════════════════
    // Tab 2: Per-Bot Plugin Management
    // ═════════════════════════════════════════════════════════════════════

    private fun renderPluginsTab(parent: LinearLayout) {
        val ctx = activity
        val tr = getTr()
        val p = GlassConfig.palette
        val bots = botsList()

        if (!nodeState.reachable) {
            val offCard = GravBoxViewKit.buildGlassCard(context = ctx) {
                addView(GravBoxViewKit.buildCardHeader(ctx, tr.pluginsTitle))
                addView(
                    GravBoxViewKit.buildBanner(ctx, tr.pluginsOfflineNotice, p.warning),
                    LinearLayout.LayoutParams(
                        ViewGroup.LayoutParams.MATCH_PARENT,
                        ViewGroup.LayoutParams.WRAP_CONTENT,
                    ).apply { topMargin = ctx.glassDpPx(10f) },
                )
                addView(
                    GravBoxViewKit.buildTintedButton(
                        context = ctx,
                        label = tr.launchTermuxEngine,
                        tintColor = p.accent,
                        size = GlassButtonSize.MD,
                        icon = GlassIconType.TERMINAL,
                        onClick = { onLaunchEngineClick() },
                    ),
                    LinearLayout.LayoutParams(
                        ViewGroup.LayoutParams.MATCH_PARENT,
                        ViewGroup.LayoutParams.WRAP_CONTENT,
                    ).apply { topMargin = ctx.glassDpPx(10f) },
                )
            }
            parent.addView(offCard, GravBoxViewKit.cardParams(ctx, 8f))
            return
        }

        val plugins = pluginsState.plugins
        val enabledCount = plugins.count { it.enabled }
        pluginsSummarySubtitleView = null
        pluginsRestartBannerView = null

        val headerCard = GravBoxViewKit.buildGlassCard(context = ctx) {
            val headerRow = GravBoxViewKit.buildCardHeader(
                context = ctx,
                title = tr.pluginsTitle,
                subtitle = tr.pluginsSummary(enabledCount, plugins.size),
                trailing = GravBoxViewKit.buildClearButton(
                    context = ctx,
                    label = if (isPluginsRefreshing) tr.checkingStatus else tr.refreshStatus,
                    size = GlassButtonSize.XS,
                    icon = GlassIconType.REFRESH,
                    enabled = !isPluginsRefreshing && !isActionBusy,
                    onClick = { refreshPlugins() },
                ),
            )
            // Locate subtitle TextView inside headerRow's left LinearLayout so togglePlugin updates count in-place
            val leftCol = headerRow.getChildAt(0) as? LinearLayout
            pluginsSummarySubtitleView = leftCol?.getChildAt(1) as? TextView
            addView(headerRow)

            if (bots.size > 1) {
                addView(GravBoxViewKit.buildHairline(ctx, 10f, 8f))
                val botPickRow = LinearLayout(ctx).apply {
                    orientation = LinearLayout.HORIZONTAL
                    gravity = Gravity.CENTER_VERTICAL
                    addView(
                        TextView(ctx).apply {
                            text = tr.pluginsBotSelectorLabel
                            setTextSize(TypedValue.COMPLEX_UNIT_SP, 14f)
                            typeface = Typeface.create(Typeface.DEFAULT, Typeface.BOLD)
                            setTextColor(p.text)
                        },
                        LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f),
                    )
                    val labels = bots.map { "${displayBotName(it)} (${it.backend})" }
                    val curIdx = bots.indexOfFirst { it.botId == selectedBotId }.coerceAtLeast(0)
                    addView(
                        GlassSelect(ctx).apply {
                            buttonSize = GlassButtonSize.SM
                            shadowInsetDp = 4f
                            options = labels
                            selectedIndex = curIdx
                            onOptionSelected = { idx, _ ->
                                bots.getOrNull(idx)?.let { selectBot(it.botId) }
                            }
                        },
                    )
                }
                addView(botPickRow)
            }

            val restartBanner = GravBoxViewKit.buildBanner(
                context = ctx,
                message = tr.pluginsRestartBanner,
                color = p.warning,
                actionButton = GravBoxViewKit.buildTintedButton(
                    context = ctx,
                    label = tr.restartBotAction,
                    tintColor = p.warning,
                    size = GlassButtonSize.XS,
                    icon = GlassIconType.REFRESH,
                    enabled = !isActionBusy,
                    onClick = { restartBot(selectedBotId) },
                ),
            ).apply {
                visibility = if (pluginsState.botRunning && pluginsState.needsRestart) View.VISIBLE else View.GONE
            }
            pluginsRestartBannerView = restartBanner
            addView(
                restartBanner,
                LinearLayout.LayoutParams(
                    ViewGroup.LayoutParams.MATCH_PARENT,
                    ViewGroup.LayoutParams.WRAP_CONTENT,
                ).apply { topMargin = ctx.glassDpPx(10f) },
            )

            addView(GravBoxViewKit.buildHairline(ctx, 10f, 8f))
            val discSwitch = GlassSwitch(ctx).apply {
                setCheckedImmediate(pluginsState.agentDiscovery)
                onCheckedChanged = { checked ->
                    if (pluginsState.agentDiscovery != checked) {
                        setAgentDiscovery(checked, this)
                    }
                }
            }
            addView(
                GravBoxViewKit.buildListRow(
                    context = ctx,
                    title = tr.pluginsAgentDiscoveryTitle,
                    subtitle = tr.pluginsAgentDiscoveryDesc,
                    trailing = discSwitch,
                ),
            )

            val pMsg = pluginsFeedbackMessage
            if (!pMsg.isNullOrBlank()) {
                addView(
                    GravBoxViewKit.buildBanner(
                        ctx,
                        pMsg,
                        if (pluginsFeedbackIsError) p.danger else p.success,
                    ),
                    LinearLayout.LayoutParams(
                        ViewGroup.LayoutParams.MATCH_PARENT,
                        ViewGroup.LayoutParams.WRAP_CONTENT,
                    ).apply { topMargin = ctx.glassDpPx(10f) },
                )
            }
        }
        parent.addView(headerCard, GravBoxViewKit.cardParams(ctx, 8f))

        if (plugins.isEmpty()) {
            val emptyCard = GravBoxViewKit.buildGlassCard(context = ctx) {
                addView(
                    TextView(ctx).apply {
                        text = if (engineOutdated) tr.engineUpgradeHint else tr.pluginsEmptyNotice
                        setTextSize(TypedValue.COMPLEX_UNIT_SP, 13.5f)
                        setTextColor(p.textMuted)
                    },
                )
            }
            parent.addView(emptyCard, GravBoxViewKit.cardParams(ctx, 12f))
            return
        }

        val builtins = plugins.filter { it.source == "builtin" }
        val customs = plugins.filter { it.source != "builtin" }

        if (builtins.isNotEmpty()) {
            parent.addView(buildPluginSectionCard(ctx, tr.pluginsBuiltinSection, builtins), GravBoxViewKit.cardParams(ctx, 12f))
        }
        if (customs.isNotEmpty()) {
            parent.addView(buildPluginSectionCard(ctx, tr.pluginsCustomSection, customs), GravBoxViewKit.cardParams(ctx, 12f))
        }
    }

    private fun buildPluginSectionCard(
        ctx: Activity,
        sectionTitle: String,
        items: List<LocalPluginInfo>,
    ): View {
        val tr = getTr()
        val p = GlassConfig.palette
        return GravBoxViewKit.buildGlassCard(context = ctx) {
            addView(GravBoxViewKit.buildCardHeader(ctx, sectionTitle))
            items.forEachIndexed { idx, plugin ->
                addView(GravBoxViewKit.buildHairline(ctx, if (idx == 0) 10f else 10f, 10f))
                addView(buildPluginRow(ctx, plugin, tr, p))
            }
        }
    }

    private fun buildPluginRow(
        ctx: Activity,
        plugin: LocalPluginInfo,
        tr: Tr,
        p: GlassPalette,
    ): LinearLayout {
        var currentPlugin = plugin
        val statusPillSlot = LinearLayout(ctx).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
        }

        fun renderStatusPill(info: LocalPluginInfo) {
            statusPillSlot.removeAllViews()
            val (stTxt, stCol) = when {
                info.enabled -> tr.badgePluginEnabled to p.success
                !info.installed && info.hasTemplate -> tr.badgePluginTemplate to p.textMuted
                else -> tr.badgePluginDisabled to p.textMuted
            }
            statusPillSlot.addView(
                GravBoxViewKit.buildStatusPill(ctx, stTxt, stCol, withDot = info.enabled),
            )
        }
        renderStatusPill(plugin)

        val footRow = LinearLayout(ctx).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            setPadding(0, ctx.glassDpPx(6f), 0, 0)
            visibility = if (plugin.installed || plugin.configJson != "{}") View.VISIBLE else View.GONE
            addView(
                TextView(ctx).apply {
                    text = "v${plugin.version}"
                    setTextSize(TypedValue.COMPLEX_UNIT_SP, 11f)
                    typeface = Typeface.MONOSPACE
                    setTextColor(p.textMuted)
                },
                LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f),
            )
            addView(
                GravBoxViewKit.buildClearButton(
                    context = ctx,
                    label = tr.pluginConfigAction,
                    size = GlassButtonSize.XS,
                    icon = GlassIconType.SLIDERS,
                    enabled = !isActionBusy,
                    onClick = { showPluginConfigDialog(currentPlugin) },
                ),
            )
        }

        return LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL

            val topRow = LinearLayout(ctx).apply {
                orientation = LinearLayout.HORIZONTAL
                gravity = Gravity.CENTER_VERTICAL
                val leftCol = LinearLayout(ctx).apply {
                    orientation = LinearLayout.VERTICAL
                    addView(
                        TextView(ctx).apply {
                            text = tr.pluginFriendlyName(plugin.id, plugin.name)
                            setTextSize(TypedValue.COMPLEX_UNIT_SP, 14.5f)
                            typeface = Typeface.create(Typeface.DEFAULT, Typeface.BOLD)
                            setTextColor(p.text)
                        },
                    )
                    val badgesRow = LinearLayout(ctx).apply {
                        orientation = LinearLayout.HORIZONTAL
                        gravity = Gravity.CENTER_VERTICAL
                        setPadding(0, ctx.glassDpPx(4f), 0, 0)
                        val scopeIsOwner = plugin.scope == "owner"
                        addView(
                            GravBoxViewKit.buildStatusPill(
                                ctx,
                                if (scopeIsOwner) tr.badgeScopeOwner else tr.badgeScopeAll,
                                if (scopeIsOwner) p.warning else p.accent,
                                withDot = false,
                            ),
                        )
                        addView(
                            statusPillSlot,
                            LinearLayout.LayoutParams(
                                ViewGroup.LayoutParams.WRAP_CONTENT,
                                ViewGroup.LayoutParams.WRAP_CONTENT,
                            ).apply { marginStart = ctx.glassDpPx(6f) },
                        )
                    }
                    addView(badgesRow)
                }
                addView(leftCol, LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))

                val toggle = GlassSwitch(ctx).apply {
                    setCheckedImmediate(plugin.enabled)
                    onCheckedChanged = { checked ->
                        if (currentPlugin.enabled != checked) {
                            togglePlugin(plugin.id, plugin.name, checked, this) { updated ->
                                currentPlugin = updated
                                renderStatusPill(updated)
                                footRow.visibility =
                                    if (updated.installed || updated.configJson != "{}") View.VISIBLE else View.GONE
                            }
                        }
                    }
                }
                addView(
                    toggle,
                    LinearLayout.LayoutParams(
                        ViewGroup.LayoutParams.WRAP_CONTENT,
                        ViewGroup.LayoutParams.WRAP_CONTENT,
                    ).apply { marginStart = ctx.glassDpPx(8f) },
                )
            }
            addView(topRow)

            if (plugin.commands.isNotEmpty()) {
                addView(
                    TextView(ctx).apply {
                        text = plugin.commands.joinToString(" · ")
                        setTextSize(TypedValue.COMPLEX_UNIT_SP, 11.5f)
                        typeface = Typeface.MONOSPACE
                        setTextColor(p.accent)
                        setPadding(0, ctx.glassDpPx(5f), 0, 0)
                    },
                )
            }

            if (plugin.description.isNotBlank()) {
                addView(
                    TextView(ctx).apply {
                        text = plugin.description
                        setTextSize(TypedValue.COMPLEX_UNIT_SP, 12.2f)
                        setLineSpacing(ctx.glassDp(1.5f), 1f)
                        setTextColor(p.textMuted)
                        setPadding(0, ctx.glassDpPx(3f), 0, 0)
                    },
                )
            }

            addView(footRow)
        }
    }

    // ═════════════════════════════════════════════════════════════════════
    // Tab 3: Per-Bot Runtime Logs
    // ═════════════════════════════════════════════════════════════════════

    private fun renderLogsTab(parent: LinearLayout) {
        val ctx = activity
        val tr = getTr()
        val p = GlassConfig.palette
        val bots = botsList()
        val selectedSummary = selectedBotSummary()

        val (badgeText, badgeColor) = when {
            !nodeState.reachable -> tr.badgeEngineOffline to p.textMuted
            selectedSummary?.running == true -> tr.badgeRunning to p.success
            else -> tr.badgeStopped to p.warning
        }

        val headerRow = LinearLayout(ctx).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            setPadding(ctx.glassDpPx(4f), ctx.glassDpPx(6f), ctx.glassDpPx(4f), ctx.glassDpPx(6f))
            val leftCol = LinearLayout(ctx).apply {
                orientation = LinearLayout.VERTICAL
                val titleRow = LinearLayout(ctx).apply {
                    orientation = LinearLayout.HORIZONTAL
                    gravity = Gravity.CENTER_VERTICAL
                    addView(
                        TextView(ctx).apply {
                            text = tr.logsTitle
                            setTextSize(TypedValue.COMPLEX_UNIT_SP, 18f)
                            typeface = Typeface.create(Typeface.DEFAULT, Typeface.BOLD)
                            setTextColor(p.text)
                        },
                    )
                    addView(
                        GravBoxViewKit.buildStatusPill(ctx, badgeText, badgeColor),
                        LinearLayout.LayoutParams(
                            ViewGroup.LayoutParams.WRAP_CONTENT,
                            ViewGroup.LayoutParams.WRAP_CONTENT,
                        ).apply { marginStart = ctx.glassDpPx(8f) },
                    )
                }
                addView(titleRow)
                addView(
                    TextView(ctx).apply {
                        val pid = selectedSummary?.pid
                        text = if (nodeState.reachable && selectedSummary?.running == true && pid != null) {
                            "${tr.logsCount(serverLogs.size)} · PID $pid"
                        } else {
                            tr.logsCount(serverLogs.size)
                        }
                        setTextSize(TypedValue.COMPLEX_UNIT_SP, 12f)
                        typeface = Typeface.MONOSPACE
                        setTextColor(p.textMuted)
                        setPadding(0, ctx.glassDpPx(2f), 0, 0)
                    },
                )
            }
            addView(leftCol, LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))

            if (nodeState.reachable && bots.size > 1) {
                val labels = bots.map { displayBotName(it) }
                val curIdx = bots.indexOfFirst { it.botId == selectedBotId }.coerceAtLeast(0)
                addView(
                    GlassSelect(ctx).apply {
                        buttonSize = GlassButtonSize.XS
                        shadowInsetDp = 4f
                        options = labels
                        selectedIndex = curIdx
                        onOptionSelected = { idx, _ ->
                            bots.getOrNull(idx)?.let { selectBot(it.botId) }
                        }
                    },
                )
            }
        }
        parent.addView(headerRow)

        val group = GlassButtonGroup(ctx).apply {
            actions = listOf(
                GlassGroupAction(tr.refreshStatus, GlassIconType.REFRESH),
                GlassGroupAction(tr.copyAllLogs, GlassIconType.COPY),
                GlassGroupAction("Termux", GlassIconType.TERMINAL),
            )
            onActionClicked = { idx, _ ->
                when (idx) {
                    0 -> refreshLogs()
                    1 -> {
                        if (serverLogs.isNotEmpty()) {
                            GravBoxViewKit.copyToClipboard(
                                ctx,
                                "GravBox Server Logs",
                                serverLogs.joinToString("\n"),
                            )
                            GlassToaster.of(ctx).show(
                                tr.logsTitle,
                                tr.logsCopiedHint,
                                icon = GlassIconType.COPY,
                            )
                        }
                    }
                    2 -> {
                        if (termuxInstalled) {
                            LocalServerClient.openTermuxApp(ctx)
                        } else {
                            GlassToaster.of(ctx).show(
                                tr.termuxLabel,
                                tr.launchNotInstalledHint,
                                icon = GlassIconType.INFO,
                            )
                        }
                    }
                }
            }
        }
        parent.addView(
            group,
            LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.WRAP_CONTENT,
            ),
        )

        val logsCard = GravBoxViewKit.buildGlassCard(context = ctx, padHDp = 12f, padVDp = 12f) {
            val terminalScroll = ScrollView(ctx).apply {
                background = GradientDrawable().apply {
                    cornerRadius = ctx.glassDp(16f)
                    setColor(GravBoxViewKit.TerminalBg)
                }
                setPadding(
                    ctx.glassDpPx(12f),
                    ctx.glassDpPx(12f),
                    ctx.glassDpPx(12f),
                    ctx.glassDpPx(12f),
                )
                isNestedScrollingEnabled = true
            }
            val terminalText = TextView(ctx).apply {
                typeface = Typeface.MONOSPACE
                setTextSize(TypedValue.COMPLEX_UNIT_SP, 11.5f)
                setLineSpacing(ctx.glassDp(3f), 1f)
                setTextIsSelectable(true)
                when {
                    !nodeState.reachable -> {
                        text = tr.logsEngineOffline
                        setTextColor(GravBoxViewKit.TerminalDim)
                    }
                    serverLogs.isEmpty() -> {
                        text = tr.noLogsYet
                        setTextColor(GravBoxViewKit.TerminalDim)
                    }
                    else -> {
                        val ssb = SpannableStringBuilder()
                        serverLogs.forEachIndexed { idx, line ->
                            val start = ssb.length
                            ssb.append("${idx + 1}. $line")
                            if (idx < serverLogs.lastIndex) ssb.append('\n')
                            val color = when {
                                line.contains("ERROR", ignoreCase = true) ||
                                    line.contains("Traceback", ignoreCase = true) ||
                                    line.contains("Exception", ignoreCase = true) ||
                                    line.contains("CRITICAL", ignoreCase = true) -> GravBoxViewKit.TerminalError
                                line.contains("WARN", ignoreCase = true) -> GravBoxViewKit.TerminalWarn
                                line.startsWith("[mobile_node") -> GravBoxViewKit.TerminalAccent
                                else -> GravBoxViewKit.TerminalText
                            }
                            ssb.setSpan(
                                ForegroundColorSpan(color),
                                start,
                                ssb.length,
                                Spanned.SPAN_EXCLUSIVE_EXCLUSIVE,
                            )
                        }
                        text = ssb
                    }
                }
            }
            terminalScroll.addView(
                terminalText,
                ViewGroup.LayoutParams(
                    ViewGroup.LayoutParams.MATCH_PARENT,
                    ViewGroup.LayoutParams.WRAP_CONTENT,
                ),
            )
            addView(
                terminalScroll,
                LinearLayout.LayoutParams(
                    ViewGroup.LayoutParams.MATCH_PARENT,
                    ctx.glassDpPx(380f),
                ),
            )
            if (serverLogs.isNotEmpty()) {
                terminalScroll.post { terminalScroll.fullScroll(View.FOCUS_DOWN) }
            }
        }
        parent.addView(logsCard, GravBoxViewKit.cardParams(ctx, 8f))
    }

    private fun defaultApiKeyEnv(backend: String): String = when (backend) {
        "claude" -> "ANTHROPIC_API_KEY"
        "codex" -> "OPENAI_API_KEY"
        "zcode" -> "ZHIPU_API_KEY"
        "dsh" -> "DEEPSEEK_API_KEY"
        else -> ""
    }

    private fun defaultOauthCmd(backend: String): String = when (backend) {
        "agy" -> "agy login --no-browser"
        "claude" -> "claude login"
        "codex" -> "codex login"
        "opencode" -> "opencode --standalone auth login"
        "zcode" -> "zcode"
        else -> ""
    }

    private fun defaultInstallCmd(backend: String): String = when (backend) {
        "agy" -> "curl -fsSL https://antigravity.google/cli/install.sh | bash"
        "claude" -> "npm install -g @anthropic-ai/claude-code"
        "codex" -> "npm install -g @openai/codex"
        "opencode" -> "pkg install -y opencode || curl -fsSL https://opencode.ai/install | bash"
        "zcode" -> "npm install -g @zhipu-ai/zcode"
        else -> ""
    }
}
