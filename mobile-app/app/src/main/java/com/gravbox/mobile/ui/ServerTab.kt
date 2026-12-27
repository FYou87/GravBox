package com.gravbox.mobile.ui

import android.app.Activity
import android.graphics.Color
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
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
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import com.gravbox.mobile.data.AuditStatus
import com.gravbox.mobile.data.BackendProbeInfo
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
import dev.liquidglass.core.glassDp
import dev.liquidglass.core.glassDpPx
import dev.liquidglass.core.withAlpha
import java.util.Locale
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import org.json.JSONObject

internal enum class PhoneServerSubTab {
    SETUP,
    PLUGINS,
    LOGS,
}

/**
 * Pure native Android View controller for Mode B ("Phone Server" / local Termux GravBox server):
 * - Multi-bot lifecycle supervision (Add / Edit / Delete / Start / Stop / Restart)
 * - Live Agent CLI & Auth probing + one-tap Termux OAuth login / CLI install / private API Key .env
 * - Per-bot Feishu credentials & Owner Open ID management (with 1-tap owner sync across bots)
 * - Dedicated Plugins tab (built-in templates + custom plugins, per-bot toggles, agent_discovery, JSON config)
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

    // Form draft values for the currently selected bot (secrets stay strictly in memory)
    var botNameDraft: String = ""
    var botHandleDraft: String = ""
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

    var termuxHelperExpanded: Boolean = !termuxInstalled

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
        }
        isProbingBackends = true
        onStateChanged()
        val beRes = LocalServerClient.fetchBackends(botId = selectedBotId, refresh = refreshBackends)
        if (beRes.ok) {
            backendProbes = beRes.backends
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
            }
            if (backendProbes.isEmpty() || forceEnv) {
                isProbingBackends = true
                onStateChanged()
                val beRes = LocalServerClient.fetchBackends(botId = selectedBotId, refresh = forceEnv)
                if (beRes.ok) {
                    backendProbes = beRes.backends
                }
                isProbingBackends = false
            }
        } else {
            configLoadedOnce = false
            serverLogs = emptyList()
            backendProbes = emptyList()
            pluginsState = LocalPluginsResult(ok = false)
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
                } else {
                    pluginsFeedbackMessage = getTr().actionErrorHint(res.error)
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

    private fun showAddBotDialog() {
        val ctx = activity
        val tr = getTr()
        val p = GlassConfig.palette
        var newName = ""
        var newBackend = "agy"

        val form = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            clipChildren = false
            clipToPadding = false
            addView(GravBoxViewKit.buildFieldLabel(ctx, tr.botNameLabel, topDp = 0f))
            addView(
                GlassInput(ctx).apply {
                    hint = tr.botNamePlaceholder
                    editText.inputType = InputType.TYPE_CLASS_TEXT
                    onTextChanged = { newName = it }
                },
                LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT),
            )
            val beRow = LinearLayout(ctx).apply {
                orientation = LinearLayout.HORIZONTAL
                gravity = Gravity.CENTER_VERTICAL
                setPadding(ctx.glassDpPx(4f), ctx.glassDpPx(10f), 0, ctx.glassDpPx(4f))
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
                        selectedIndex = 0
                        onOptionSelected = { _, value -> newBackend = value }
                    },
                )
            }
            addView(beRow)
        }

        GlassDialog.show(
            activity = ctx,
            title = tr.addBotDialogTitle,
            description = tr.addBotDialogDesc,
            confirmText = tr.addBotAction,
            cancelText = tr.t("Cancel", "取消"),
            customContent = form,
            onConfirm = {
                val effName = newName.trim().ifBlank { "${newBackend.uppercase(Locale.US)} Bot" }
                createNewBot(effName, newBackend)
            },
        )
    }

    private fun createNewBot(name: String, backend: String) {
        val tr = getTr()
        scope.launch {
            isActionBusy = true
            onStateChanged()
            val res = LocalServerClient.createBot(
                name = name,
                backend = backend,
                ownerOpenIds = nodeState.knownOwnerOpenIds,
            )
            if (res.ok && res.bot != null) {
                selectedBotId = res.bot.botId
                configLoadedOnce = false
                configDirty = false
                appSecretDraft = ""
                apiKeyDraft = ""
                configFeedbackMessage = tr.botCreatedHint
                configFeedbackIsError = false
                GlassToaster.of(activity).show(tr.botsListTitle, tr.botCreatedHint, icon = GlassIconType.PLUS)
                onAudit("bot_create", "${res.bot.botId}:$backend", AuditStatus.ALLOWED, 200, "")
                refreshAllSuspend(forceEnv = true, forceReloadConfig = true)
            } else {
                feedbackMessage = tr.friendlyServerError(res.error)
                feedbackIsError = true
                onAudit("bot_create", "failed", AuditStatus.FAILED, 400, res.error)
            }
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
            val saveRes = LocalServerClient.saveConfig(
                botId = botId,
                name = botNameDraft.trim().ifBlank { null },
                botHandle = botHandleDraft.trim(),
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

    private fun togglePlugin(plugin: LocalPluginInfo, enabled: Boolean) {
        val tr = getTr()
        scope.launch {
            isActionBusy = true
            onStateChanged()
            val res = LocalServerClient.togglePlugin(
                pluginId = plugin.id,
                enabled = enabled,
                botId = selectedBotId,
            )
            if (res.ok) {
                pluginsState = res
                pluginsFeedbackMessage = null
                GlassToaster.of(activity).show(
                    tr.pluginFriendlyName(plugin.id, plugin.name),
                    if (enabled) tr.badgePluginEnabled else tr.badgePluginDisabled,
                    icon = GlassIconType.CHECK,
                )
                onAudit("plugin_toggle", "$selectedBotId:${plugin.id}=$enabled", AuditStatus.ALLOWED, 200, "")
                nodeState = LocalServerClient.fetchState(refreshEnv = false)
            } else {
                pluginsFeedbackMessage = tr.actionErrorHint(res.error)
                pluginsFeedbackIsError = true
                onAudit("plugin_toggle", "failed:${plugin.id}", AuditStatus.FAILED, 400, res.error)
            }
            isActionBusy = false
            onStateChanged()
        }
    }

    private fun setAgentDiscovery(enabled: Boolean) {
        val tr = getTr()
        scope.launch {
            isActionBusy = true
            onStateChanged()
            val res = LocalServerClient.updatePluginSettings(
                botId = selectedBotId,
                agentDiscovery = enabled,
            )
            if (res.ok) {
                pluginsState = res
                pluginsFeedbackMessage = null
                GlassToaster.of(activity).show(
                    tr.pluginsAgentDiscoveryTitle,
                    if (enabled) tr.badgePluginEnabled else tr.badgePluginDisabled,
                    icon = GlassIconType.SPARKLE,
                )
            } else {
                pluginsFeedbackMessage = tr.actionErrorHint(res.error)
                pluginsFeedbackIsError = true
            }
            isActionBusy = false
            onStateChanged()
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
                            pluginsState = res
                            pluginsFeedbackMessage = tr.pluginConfigSavedHint
                            pluginsFeedbackIsError = false
                            GlassToaster.of(ctx).show(plugin.name, tr.pluginConfigSavedHint, icon = GlassIconType.CHECK)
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
    // Tab 1: Multi-Bot Instances + Agent Auth + Feishu & Owner Config
    // ═════════════════════════════════════════════════════════════════════

    private fun renderBotsTab(parent: LinearLayout) {
        val ctx = activity
        val tr = getTr()
        val p = GlassConfig.palette
        val bots = botsList()
        val runningCount = nodeState.runningBotsCount
        val selectedSummary = selectedBotSummary()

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

        // 2. Multi-Bot Instances List Card
        if (nodeState.reachable) {
            val botsCard = GravBoxViewKit.buildGlassCard(context = ctx) {
                addView(
                    GravBoxViewKit.buildCardHeader(
                        context = ctx,
                        title = tr.botsListTitle,
                        subtitle = tr.botsListSubtitle(runningCount, bots.size),
                        trailing = GravBoxViewKit.buildTintedButton(
                            context = ctx,
                            label = tr.addBotAction,
                            tintColor = p.accent,
                            size = GlassButtonSize.XS,
                            icon = GlassIconType.PLUS,
                            enabled = !isActionBusy,
                            onClick = { showAddBotDialog() },
                        ),
                    ),
                )
                bots.forEachIndexed { idx, bot ->
                    addView(GravBoxViewKit.buildHairline(ctx, if (idx == 0) 10f else 8f, 8f))
                    addView(buildBotRowItem(ctx, bot))
                }
            }
            parent.addView(botsCard, GravBoxViewKit.cardParams(ctx, 12f))
        }

        // 3. Selected Bot Configuration Card (Agent + Auth + Feishu + Owner)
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

            // Bot Name & Group Handle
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

            addView(GravBoxViewKit.buildHairline(ctx, 10f, 6f))

            // ① Agent Engine Selector + Live Auth Status Panel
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

            // Live Agent CLI & Auth Panel
            val probe = backendProbes.firstOrNull { it.id == selectedBackend }
            addView(buildBackendAuthPanel(ctx, probe))

            // Optional API Key field for backends that support API Key (.env)
            val apiKeyEnvName = probe?.apiKeyEnv?.ifBlank { defaultApiKeyEnv(selectedBackend) }
                ?: defaultApiKeyEnv(selectedBackend)
            if (apiKeyEnvName.isNotEmpty()) {
                val keyHeaderRow = LinearLayout(ctx).apply {
                    orientation = LinearLayout.HORIZONTAL
                    gravity = Gravity.CENTER_VERTICAL
                    setPadding(ctx.glassDpPx(6f), ctx.glassDpPx(8f), ctx.glassDpPx(4f), ctx.glassDpPx(2f))
                    addView(
                        TextView(ctx).apply {
                            text = tr.apiKeyLabel(apiKeyEnvName)
                            setTextSize(TypedValue.COMPLEX_UNIT_SP, 12.5f)
                            typeface = Typeface.create(Typeface.DEFAULT, Typeface.BOLD)
                            setTextColor(p.textMuted)
                        },
                        LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f),
                    )
                }
                val hasSavedKey = (probe?.hasApiKey == true) ||
                    (loadedConfig.backend == selectedBackend && loadedConfig.hasApiKey)
                val keyInput = GlassInput(ctx).apply {
                    hint = if (hasSavedKey) tr.apiKeyConfiguredPlaceholder else tr.apiKeyEmptyPlaceholder
                    editText.typeface = Typeface.MONOSPACE
                    editText.inputType = if (apiKeyVisible) {
                        InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_VISIBLE_PASSWORD
                    } else {
                        InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_PASSWORD
                    }
                    text = apiKeyDraft
                    onTextChanged = { txt ->
                        if (txt != apiKeyDraft) {
                            apiKeyDraft = txt
                            configDirty = true
                        }
                    }
                }
                val toggleKeyBtn = GravBoxViewKit.buildClearButton(
                    context = ctx,
                    label = if (apiKeyVisible) tr.hideSecretDesc else tr.showSecretDesc,
                    size = GlassButtonSize.XS,
                    onClick = {
                        apiKeyVisible = !apiKeyVisible
                        val sel = keyInput.editText.selectionEnd.coerceAtLeast(0)
                        keyInput.editText.inputType = if (apiKeyVisible) {
                            InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_VISIBLE_PASSWORD
                        } else {
                            InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_PASSWORD
                        }
                        keyInput.editText.typeface = Typeface.MONOSPACE
                        keyInput.editText.setSelection(sel.coerceAtMost(keyInput.text.length))
                    },
                ).apply {
                    val orig = onClick
                    onClick = {
                        orig?.invoke()
                        text = if (apiKeyVisible) tr.hideSecretDesc else tr.showSecretDesc
                    }
                }
                keyHeaderRow.addView(toggleKeyBtn)
                addView(keyHeaderRow)
                addView(
                    keyInput,
                    LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT),
                )
                if (hasSavedKey) {
                    addView(GravBoxViewKit.buildSupportingText(ctx, tr.apiKeySavedHint, p.success))
                }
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

            // Feishu App Secret + show/hide toggle
            val secretHeaderRow = LinearLayout(ctx).apply {
                orientation = LinearLayout.HORIZONTAL
                gravity = Gravity.CENTER_VERTICAL
                setPadding(ctx.glassDpPx(6f), ctx.glassDpPx(8f), ctx.glassDpPx(4f), ctx.glassDpPx(2f))
                addView(
                    TextView(ctx).apply {
                        text = tr.feishuAppSecretLabel
                        setTextSize(TypedValue.COMPLEX_UNIT_SP, 12.5f)
                        typeface = Typeface.create(Typeface.DEFAULT, Typeface.BOLD)
                        setTextColor(p.textMuted)
                    },
                    LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f),
                )
            }
            val secretInput = GlassInput(ctx).apply {
                hint = if (loadedConfig.hasAppSecret) {
                    tr.feishuAppSecretConfiguredPlaceholder
                } else {
                    tr.feishuAppSecretEmptyPlaceholder
                }
                editText.typeface = Typeface.MONOSPACE
                editText.inputType = if (secretVisible) {
                    InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_VISIBLE_PASSWORD
                } else {
                    InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_PASSWORD
                }
                text = appSecretDraft
                onTextChanged = { txt ->
                    if (txt != appSecretDraft) {
                        appSecretDraft = txt
                        appSecretError = null
                        configDirty = true
                    }
                }
            }
            val toggleSecretBtn = GravBoxViewKit.buildClearButton(
                context = ctx,
                label = if (secretVisible) tr.hideSecretDesc else tr.showSecretDesc,
                size = GlassButtonSize.XS,
                onClick = {
                    secretVisible = !secretVisible
                    val sel = secretInput.editText.selectionEnd.coerceAtLeast(0)
                    secretInput.editText.inputType = if (secretVisible) {
                        InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_VISIBLE_PASSWORD
                    } else {
                        InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_PASSWORD
                    }
                    secretInput.editText.typeface = Typeface.MONOSPACE
                    secretInput.editText.setSelection(sel.coerceAtMost(secretInput.text.length))
                },
            ).apply {
                val origClick = onClick
                onClick = {
                    origClick?.invoke()
                    text = if (secretVisible) tr.hideSecretDesc else tr.showSecretDesc
                }
            }
            secretHeaderRow.addView(toggleSecretBtn)
            addView(secretHeaderRow)
            addView(
                secretInput,
                LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT),
            )
            if (appSecretError != null) {
                addView(GravBoxViewKit.buildSupportingText(ctx, appSecretError!!, p.danger))
            } else if (loadedConfig.hasAppSecret) {
                addView(GravBoxViewKit.buildSupportingText(ctx, tr.secretConfiguredHint, p.success))
            }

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

            // ④ Unified Brain & Peripheral Gateway toggles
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

            val gwSwitch = GlassSwitch(ctx).apply {
                setCheckedImmediate(androidGatewayEnabled)
                onCheckedChanged = { checked ->
                    if (androidGatewayEnabled != checked) {
                        androidGatewayEnabled = checked
                        configDirty = true
                        onStateChanged()
                    }
                }
            }
            addView(
                GravBoxViewKit.buildListRow(
                    context = ctx,
                    title = tr.androidGatewayTitle,
                    subtitle = tr.androidGatewayDesc,
                    trailing = gwSwitch,
                ),
            )

            if (androidGatewayEnabled) {
                val conflictBot = bots.firstOrNull {
                    it.botId != selectedBotId && it.androidGatewayEnabled && it.androidGatewayPort == androidGatewayPort
                }
                if (conflictBot != null) {
                    addView(
                        GravBoxViewKit.buildBanner(
                            ctx,
                            tr.gatewayPortConflictHint(displayBotName(conflictBot), androidGatewayPort),
                            p.warning,
                        ),
                        LinearLayout.LayoutParams(
                            ViewGroup.LayoutParams.MATCH_PARENT,
                            ViewGroup.LayoutParams.WRAP_CONTENT,
                        ).apply { topMargin = ctx.glassDpPx(8f) },
                    )
                }
            }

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

        // 4. Termux Helper Card
        parent.addView(buildTermuxHelperCard(ctx), GravBoxViewKit.cardParams(ctx, 12f))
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

            // Top line: Bot Name + Badges + Status Pill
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
                        if (bot.needsRestart && bot.running) {
                            addView(
                                GravBoxViewKit.buildStatusPill(ctx, tr.badgeNeedsRestart, p.warning, withDot = false),
                                LinearLayout.LayoutParams(
                                    ViewGroup.LayoutParams.WRAP_CONTENT,
                                    ViewGroup.LayoutParams.WRAP_CONTENT,
                                ).apply { marginStart = ctx.glassDpPx(6f) },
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

            // Action row: Edit/Selected | Start or Restart+Stop | Delete (non-default)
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

    private fun buildBackendAuthPanel(ctx: Activity, probe: BackendProbeInfo?): LinearLayout {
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

        val oauthCmd = probe?.oauthCmd?.ifBlank { defaultOauthCmd(selectedBackend) } ?: defaultOauthCmd(selectedBackend)
        val installCmd = probe?.installCmd?.ifBlank { defaultInstallCmd(selectedBackend) } ?: defaultInstallCmd(selectedBackend)
        val detailLine = when {
            probe == null -> selectedBackend
            !probe.installed -> tr.t("CLI binary not found in Termux PATH", "未在 Termux 中检测到该 CLI")
            probe.authDetail.isNotBlank() -> "${probe.authDetail}${if (probe.binPath.isNotBlank()) " · ${probe.binPath}" else ""}"
            else -> probe.binPath
        }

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

                if (oauthCmd.isNotEmpty()) {
                    addView(
                        GravBoxViewKit.buildTintedButton(
                            context = ctx,
                            label = tr.authLoginAction,
                            tintColor = if (probe?.authReady == true) p.success else p.accent,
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
        }
    }

    private fun buildTermuxHelperCard(ctx: Activity): View {
        val tr = getTr()
        val p = GlassConfig.palette
        return GravBoxViewKit.buildGlassCard(context = ctx) {
            val toggleBtn = GravBoxViewKit.buildClearButton(
                context = ctx,
                label = if (termuxHelperExpanded) tr.t("Hide", "收起") else tr.t("Expand", "展开"),
                icon = if (termuxHelperExpanded) GlassIconType.CHEVRON_UP else GlassIconType.CHEVRON_DOWN,
                size = GlassButtonSize.XS,
                onClick = {
                    termuxHelperExpanded = !termuxHelperExpanded
                    onStateChanged()
                },
            )
            addView(
                GravBoxViewKit.buildCardHeader(
                    context = ctx,
                    title = tr.termuxHelperTitle,
                    subtitle = if (termuxInstalled) {
                        tr.termuxHelperSubtitleInstalled
                    } else {
                        tr.termuxHelperSubtitleMissing
                    },
                    trailing = toggleBtn,
                ),
            )
            if (termuxHelperExpanded) {
                addView(GravBoxViewKit.buildHairline(ctx, 10f, 10f))
                if (termuxInstalled) {
                    addView(
                        TextView(ctx).apply {
                            text = tr.termuxHelperDescInstalled
                            setTextSize(TypedValue.COMPLEX_UNIT_SP, 13f)
                            setLineSpacing(ctx.glassDp(2f), 1f)
                            setTextColor(p.textMuted)
                        },
                    )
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
                    if (!nodeState.reachable) {
                        addView(
                            TextView(ctx).apply {
                                text = tr.termuxExternalAppsHint
                                setTextSize(TypedValue.COMPLEX_UNIT_SP, 12f)
                                setTextColor(p.textMuted)
                                setPadding(0, ctx.glassDpPx(10f), 0, ctx.glassDpPx(6f))
                            },
                        )
                        addView(
                            GravBoxViewKit.buildCopyableCommandBox(
                                context = ctx,
                                command = LocalServerClient.SETUP_EXTERNAL_APPS_CMD,
                                copyLabel = tr.copyAction,
                                onCopy = {
                                    GravBoxViewKit.copyToClipboard(
                                        ctx,
                                        "GravBox Termux External Apps",
                                        LocalServerClient.SETUP_EXTERNAL_APPS_CMD,
                                    )
                                    GlassToaster.of(ctx).show(
                                        tr.copyAction,
                                        tr.copiedToClipboardHint,
                                        icon = GlassIconType.COPY,
                                    )
                                },
                            ),
                        )
                    }
                } else {
                    addView(
                        TextView(ctx).apply {
                            text = tr.termuxHelperDescNotInstalled
                            setTextSize(TypedValue.COMPLEX_UNIT_SP, 13f)
                            setLineSpacing(ctx.glassDp(2f), 1f)
                            setTextColor(p.textMuted)
                            setPadding(0, 0, 0, ctx.glassDpPx(8f))
                        },
                    )
                    addView(
                        GravBoxViewKit.buildCopyableCommandBox(
                            context = ctx,
                            command = LocalServerClient.SETUP_INSTALL_CMD,
                            copyLabel = tr.copyAction,
                            onCopy = {
                                GravBoxViewKit.copyToClipboard(
                                    ctx,
                                    "GravBox Termux Install",
                                    LocalServerClient.SETUP_INSTALL_CMD,
                                )
                                GlassToaster.of(ctx).show(
                                    tr.copyAction,
                                    tr.copiedToClipboardHint,
                                    icon = GlassIconType.COPY,
                                )
                            },
                        ),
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

        // 1. Overview + Bot selector + Agent Auto-Discovery card
        val headerCard = GravBoxViewKit.buildGlassCard(context = ctx) {
            addView(
                GravBoxViewKit.buildCardHeader(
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
                ),
            )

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

            if (pluginsState.botRunning && pluginsState.needsRestart) {
                addView(
                    GravBoxViewKit.buildBanner(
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
                    ),
                    LinearLayout.LayoutParams(
                        ViewGroup.LayoutParams.MATCH_PARENT,
                        ViewGroup.LayoutParams.WRAP_CONTENT,
                    ).apply { topMargin = ctx.glassDpPx(10f) },
                )
            }

            addView(GravBoxViewKit.buildHairline(ctx, 10f, 8f))
            val discSwitch = GlassSwitch(ctx).apply {
                setCheckedImmediate(pluginsState.agentDiscovery)
                onCheckedChanged = { checked ->
                    if (pluginsState.agentDiscovery != checked) {
                        setAgentDiscovery(checked)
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
                        text = tr.pluginsEmptyNotice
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
        p: dev.liquidglass.core.GlassPalette,
    ): LinearLayout {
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
                        val (stTxt, stCol) = when {
                            plugin.enabled -> tr.badgePluginEnabled to p.success
                            !plugin.installed && plugin.hasTemplate -> tr.badgePluginTemplate to p.textMuted
                            else -> tr.badgePluginDisabled to p.textMuted
                        }
                        addView(
                            GravBoxViewKit.buildStatusPill(ctx, stTxt, stCol, withDot = plugin.enabled),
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
                        if (plugin.enabled != checked) {
                            togglePlugin(plugin, checked)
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

            if (plugin.installed || plugin.configJson != "{}") {
                val footRow = LinearLayout(ctx).apply {
                    orientation = LinearLayout.HORIZONTAL
                    gravity = Gravity.CENTER_VERTICAL
                    setPadding(0, ctx.glassDpPx(6f), 0, 0)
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
                            onClick = { showPluginConfigDialog(plugin) },
                        ),
                    )
                }
                addView(footRow)
            }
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

        // Top Logs header + optional Bot selector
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

        // Dark Terminal inset inside a crisp GlassCard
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
