package com.gravbox.mobile.ui

import android.app.Activity
import android.graphics.Color
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.text.InputType
import android.text.SpannableStringBuilder
import android.text.Spanned
import android.text.style.ForegroundColorSpan
import android.util.TypedValue
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import com.gravbox.mobile.data.AuditStatus
import com.gravbox.mobile.data.LocalNodeState
import com.gravbox.mobile.data.LocalServerClient
import com.gravbox.mobile.data.LocalServerConfig
import com.gravbox.mobile.data.TermuxLaunchResult
import dev.liquidglass.components.GlassButton
import dev.liquidglass.components.GlassButtonGroup
import dev.liquidglass.components.GlassButtonSize
import dev.liquidglass.components.GlassGroupAction
import dev.liquidglass.components.GlassInput
import dev.liquidglass.components.GlassSelect
import dev.liquidglass.components.GlassSwitch
import dev.liquidglass.components.GlassToaster
import dev.liquidglass.core.GlassConfig
import dev.liquidglass.core.GlassIconType
import dev.liquidglass.core.glassDp
import dev.liquidglass.core.glassDpPx
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch

internal enum class PhoneServerSubTab {
    SETUP,
    LOGS,
}

/**
 * Pure native Android View controller for Mode B ("Phone Server" / local Termux GravBox Feishu server).
 * Preserves 100% of loopback 127.0.0.1:8765 HTTP API, Termux RUN_COMMAND bridge, native Feishu &
 * Backend config form, and colored dark-terminal runtime logs using `dev.liquidglass` components.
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

    var loadedConfig: LocalServerConfig = LocalServerConfig()
        private set

    var configLoadedOnce: Boolean = false
        private set

    var configDirty: Boolean = false
        private set

    var isProbing: Boolean = false
        private set

    var isLogsRefreshing: Boolean = false
        private set

    var isActionBusy: Boolean = false
        private set

    // Form draft values (appSecret stays strictly in memory, never saved to Bundle)
    var appIdDraft: String = ""
    var appSecretDraft: String = ""
    var secretVisible: Boolean = false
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
    var showOpenTermuxHint: Boolean = false
    var serverLogs: List<String> = emptyList()
        private set

    var termuxHelperExpanded: Boolean = !termuxInstalled

    private fun applyConfigToDraft(cfg: LocalServerConfig) {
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
        val missingSecret = appSecretDraft.trim().isEmpty() &&
            !(nodeState.server.hasAppSecret || loadedConfig.hasAppSecret)
        if (missingId) appIdError = tr.appIdRequiredError
        if (missingSecret) appSecretError = tr.appSecretRequiredError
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
            if (!configLoadedOnce || forceReloadConfig) {
                val cfgRes = LocalServerClient.fetchConfig()
                if (cfgRes.ok) {
                    loadedConfig = cfgRes.config
                    configLoadedOnce = true
                    if (!configDirty || forceReloadConfig) {
                        applyConfigToDraft(cfgRes.config)
                        if (forceReloadConfig) {
                            appSecretDraft = ""
                            secretVisible = false
                        }
                    }
                }
            }
            val logsRes = LocalServerClient.fetchLogs(limit = 120)
            if (logsRes.ok) {
                serverLogs = logsRes.logs
            } else if (state.recentLogs.isNotEmpty()) {
                serverLogs = state.recentLogs
            }
        } else {
            configLoadedOnce = false
            serverLogs = emptyList()
        }

        isProbing = false
        onStateChanged()
        return state
    }

    fun refreshLogs() {
        scope.launch {
            isLogsRefreshing = true
            onStateChanged()
            if (nodeState.reachable) {
                val logsRes = LocalServerClient.fetchLogs(limit = 120)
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
        val tr = getTr()
        if (!termuxInstalled) {
            feedbackMessage = tr.launchNotInstalledHint
            feedbackIsError = true
            showOpenTermuxHint = false
            onStateChanged()
        } else if (!LocalServerClient.hasTermuxRunCommandPermission(activity)) {
            requestTermuxPermission()
        } else {
            performTermuxLaunch()
        }
    }

    fun onTermuxPermissionResult(granted: Boolean) {
        val tr = getTr()
        if (granted) {
            performTermuxLaunch()
        } else {
            feedbackMessage = tr.launchPermDeniedHint
            feedbackIsError = true
            showOpenTermuxHint = true
            onAudit("launch_termux_engine", "RUN_COMMAND permission denied", AuditStatus.BLOCKED, 403, "")
            onStateChanged()
        }
    }

    private fun performTermuxLaunch() {
        val tr = getTr()
        when (val result = LocalServerClient.launchTermuxNode(activity)) {
            is TermuxLaunchResult.Launched -> {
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
            }

            is TermuxLaunchResult.NotInstalled -> {
                feedbackMessage = tr.launchNotInstalledHint
                feedbackIsError = true
                showOpenTermuxHint = false
                onAudit("launch_termux_engine", "termux not installed", AuditStatus.FAILED, 404, "")
                onStateChanged()
            }

            is TermuxLaunchResult.PermissionDenied -> {
                feedbackMessage = tr.launchPermDeniedHint
                feedbackIsError = true
                showOpenTermuxHint = true
                onAudit("launch_termux_engine", "RUN_COMMAND denied", AuditStatus.BLOCKED, 403, result.detail)
                onStateChanged()
            }

            is TermuxLaunchResult.Failed -> {
                feedbackMessage = tr.launchFailedHint(result.detail)
                feedbackIsError = true
                showOpenTermuxHint = true
                onAudit("launch_termux_engine", "RUN_COMMAND failed", AuditStatus.FAILED, 500, result.detail)
                onStateChanged()
            }
        }
    }

    private fun startBot() {
        val tr = getTr()
        scope.launch {
            isActionBusy = true
            onStateChanged()
            val hasStoredSecret = nodeState.server.hasAppSecret || loadedConfig.hasAppSecret
            val missingCreds = !nodeState.server.configExists ||
                !hasStoredSecret ||
                (configLoadedOnce && loadedConfig.appId.isBlank())
            if (missingCreds) {
                feedbackMessage = tr.missingCredentialsBanner
                feedbackIsError = true
                showOpenTermuxHint = false
                flagMissingCredentials()
                onAudit("local_server_start", "missing_app_id_or_secret", AuditStatus.BLOCKED, 400, "config incomplete")
                isActionBusy = false
                onStateChanged()
                return@launch
            }
            val res = LocalServerClient.startServer()
            if (res.ok) {
                val msg = if (res.message == "already_running") tr.botAlreadyRunningHint else tr.botStartedHint
                feedbackMessage = msg
                feedbackIsError = false
                showOpenTermuxHint = false
                GlassToaster.of(activity).show(tr.localBotLabel, msg, icon = GlassIconType.PLAY)
                onAudit("local_server_start", res.message, AuditStatus.ALLOWED, 200, "")
            } else {
                feedbackMessage = tr.friendlyServerError(res.message)
                feedbackIsError = true
                showOpenTermuxHint = false
                if (res.message.contains("config_json_not_found", ignoreCase = true) ||
                    res.message.contains("missing_app_id", ignoreCase = true)
                ) {
                    flagMissingCredentials()
                }
                onAudit("local_server_start", "failed", AuditStatus.FAILED, 400, res.message)
            }
            refreshAllSuspend(forceEnv = false, forceReloadConfig = false)
            isActionBusy = false
            onStateChanged()
        }
    }

    private fun stopBot() {
        val tr = getTr()
        scope.launch {
            isActionBusy = true
            onStateChanged()
            val res = LocalServerClient.stopServer()
            if (res.ok) {
                feedbackMessage = tr.botStoppedHint
                feedbackIsError = false
                showOpenTermuxHint = false
                GlassToaster.of(activity).show(tr.localBotLabel, tr.botStoppedHint, icon = GlassIconType.CHECK)
                onAudit("local_server_stop", "stopped", AuditStatus.ALLOWED, 200, "")
            } else {
                feedbackMessage = tr.friendlyServerError(res.message)
                feedbackIsError = true
                onAudit("local_server_stop", "failed", AuditStatus.FAILED, 400, res.message)
            }
            refreshAllSuspend(forceEnv = false, forceReloadConfig = false)
            isActionBusy = false
            onStateChanged()
        }
    }

    private fun saveConfig(startAfterSave: Boolean) {
        val tr = getTr()
        scope.launch {
            val trimmedAppId = appIdDraft.trim()
            val trimmedSecret = appSecretDraft.trim()
            val hasEffectiveSecret = trimmedSecret.isNotEmpty() || loadedConfig.hasAppSecret

            if (startAfterSave && (trimmedAppId.isEmpty() || !hasEffectiveSecret)) {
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
                appId = trimmedAppId,
                appSecret = trimmedSecret.ifEmpty { null },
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
                onAudit("local_server_config_save", "failed", AuditStatus.FAILED, 400, saveRes.error)
                isActionBusy = false
                onStateChanged()
                return@launch
            }

            loadedConfig = saveRes.config
            configLoadedOnce = true
            applyConfigToDraft(saveRes.config)
            appSecretDraft = ""
            secretVisible = false
            onAudit("local_server_config_save", "backend=${saveRes.config.backend}", AuditStatus.ALLOWED, 200, "")

            if (startAfterSave) {
                val startRes = LocalServerClient.startServer()
                if (startRes.ok) {
                    val okMsg = if (startRes.message == "already_running") {
                        tr.configSavedAlreadyRunningHint
                    } else {
                        tr.configSavedAndStartedHint
                    }
                    configFeedbackMessage = okMsg
                    configFeedbackIsError = false
                    feedbackMessage = okMsg
                    feedbackIsError = false
                    showOpenTermuxHint = false
                    GlassToaster.of(activity).show(tr.configFormTitle, okMsg, icon = GlassIconType.CHECK)
                    onAudit("local_server_start", startRes.message, AuditStatus.ALLOWED, 200, "save_and_start")
                } else {
                    val errMsg = tr.friendlyServerError(startRes.message)
                    configFeedbackMessage = errMsg
                    configFeedbackIsError = true
                    feedbackMessage = errMsg
                    feedbackIsError = true
                    showOpenTermuxHint = false
                    if (startRes.message.contains("config_json_not_found", ignoreCase = true) ||
                        startRes.message.contains("missing_app_id", ignoreCase = true)
                    ) {
                        flagMissingCredentials()
                    }
                    onAudit("local_server_start", "failed", AuditStatus.FAILED, 400, startRes.message)
                }
            } else {
                val readyAfterSave = saveRes.config.appId.isNotBlank() && saveRes.config.hasAppSecret
                val msg = if (readyAfterSave) tr.configSavedHint else tr.configSavedNeedCredsHint
                configFeedbackMessage = msg
                configFeedbackIsError = false
                GlassToaster.of(activity).show(tr.configFormTitle, msg, icon = GlassIconType.CHECK)
            }

            refreshAllSuspend(forceEnv = false, forceReloadConfig = false)
            isActionBusy = false
            onStateChanged()
        }
    }

    fun renderSubTab(parent: LinearLayout, subTab: PhoneServerSubTab) {
        when (subTab) {
            PhoneServerSubTab.SETUP -> renderSetupTab(parent)
            PhoneServerSubTab.LOGS -> renderLogsTab(parent)
        }
    }

    private fun renderSetupTab(parent: LinearLayout) {
        val ctx = activity
        val tr = getTr()
        val p = GlassConfig.palette
        val hasStoredSecret = nodeState.server.hasAppSecret || loadedConfig.hasAppSecret
        val isConfigReady = nodeState.reachable &&
            nodeState.server.configExists &&
            hasStoredSecret &&
            (!configLoadedOnce || loadedConfig.appId.isBlank().not())

        // 1. Engine & Bot Status Card
        val statusCard = GravBoxViewKit.buildGlassCard(
            context = ctx,
            tintColor = if (nodeState.reachable && nodeState.server.running) p.success else Color.TRANSPARENT,
            tintMix = if (nodeState.reachable && nodeState.server.running) 0.06f else 0f,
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
            addView(GravBoxViewKit.buildHairline(ctx, 8f, 8f))

            val (botBadgeText, botBadgeColor) = when {
                !nodeState.reachable -> tr.badgeEngineOffline to p.textMuted
                nodeState.server.running -> tr.badgeRunning to p.success
                else -> tr.badgeStopped to p.warning
            }
            addView(
                GravBoxViewKit.buildListRow(
                    context = ctx,
                    title = tr.localBotLabel,
                    subtitle = if (nodeState.reachable && nodeState.server.running) {
                        tr.botDetailLine(nodeState.server.pid, nodeState.server.uptimeSecs)
                    } else {
                        "bot.py"
                    },
                    trailing = GravBoxViewKit.buildStatusPill(ctx, botBadgeText, botBadgeColor),
                ),
            )

            if (nodeState.reachable) {
                addView(GravBoxViewKit.buildHairline(ctx, 8f, 8f))
                addView(
                    GravBoxViewKit.buildListRow(
                        context = ctx,
                        title = tr.configStatusLabel,
                        trailing = GravBoxViewKit.buildStatusPill(
                            ctx,
                            if (isConfigReady) tr.badgeConfigReady else tr.badgeConfigNeeded,
                            if (isConfigReady) p.success else p.warning,
                        ),
                    ),
                )
            }

            addView(GravBoxViewKit.buildHairline(ctx, 10f, 10f))

            if (!nodeState.reachable) {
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
            } else {
                val actionRow = LinearLayout(ctx).apply {
                    orientation = LinearLayout.HORIZONTAL
                    gravity = Gravity.CENTER_VERTICAL
                    clipChildren = false
                    clipToPadding = false
                    addView(
                        GravBoxViewKit.buildTintedButton(
                            context = ctx,
                            label = tr.startLocalBot,
                            tintColor = p.success,
                            size = GlassButtonSize.MD,
                            icon = GlassIconType.PLAY,
                            enabled = !nodeState.server.running && !isActionBusy,
                            onClick = { startBot() },
                        ),
                        LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1.35f).apply {
                            marginEnd = ctx.glassDpPx(6f)
                        },
                    )
                    addView(
                        GravBoxViewKit.buildClearButton(
                            context = ctx,
                            label = tr.stopLocalBot,
                            size = GlassButtonSize.MD,
                            textColor = p.danger,
                            enabled = nodeState.server.running && !isActionBusy,
                            onClick = { stopBot() },
                        ),
                        LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f),
                    )
                }
                addView(actionRow)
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

        // 2. Native Feishu & Backend Config Form Card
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
                            onClick = { refreshAll(forceEnv = false, forceReloadConfig = true) },
                        ),
                    )
                }
            }
            addView(
                GravBoxViewKit.buildCardHeader(
                    context = ctx,
                    title = tr.configFormTitle,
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

            // Feishu App ID
            addView(GravBoxViewKit.buildFieldLabel(ctx, tr.feishuAppIdLabel, topDp = 12f))
            val appIdInput = GlassInput(ctx).apply {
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
            }
            addView(
                appIdInput,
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

            // Owner Open ID
            addView(GravBoxViewKit.buildFieldLabel(ctx, tr.ownerOpenIdsLabel, topDp = 8f))
            val ownersInput = GlassInput(ctx).apply {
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
            }
            addView(
                ownersInput,
                LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT),
            )
            addView(GravBoxViewKit.buildSupportingText(ctx, tr.ownerOpenIdsHint))

            // Backend Engine selector (11 Stretch GlassSelect!)
            val backendRow = LinearLayout(ctx).apply {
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
                val select = GlassSelect(ctx).apply {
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
                }
                addView(select)
            }
            addView(backendRow)

            addView(GravBoxViewKit.buildHairline(ctx, 8f, 8f))

            // Unified Brain toggle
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

            // Peripheral Gateway toggle
            val gwSwitch = GlassSwitch(ctx).apply {
                setCheckedImmediate(androidGatewayEnabled)
                onCheckedChanged = { checked ->
                    if (androidGatewayEnabled != checked) {
                        androidGatewayEnabled = checked
                        configDirty = true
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

            // Primary CTA Row: Save | Save & Start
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
                        onClick = { saveConfig(startAfterSave = false) },
                    ),
                    LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f).apply {
                        marginEnd = ctx.glassDpPx(6f)
                    },
                )
                addView(
                    GravBoxViewKit.buildTintedButton(
                        context = ctx,
                        label = tr.saveAndStartAction,
                        tintColor = p.accent,
                        size = GlassButtonSize.MD,
                        icon = GlassIconType.PLAY,
                        enabled = nodeState.reachable && !isActionBusy,
                        onClick = { saveConfig(startAfterSave = true) },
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

        // 3. Termux Helper Card
        val helperCard = GravBoxViewKit.buildGlassCard(context = ctx) {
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
        parent.addView(helperCard, GravBoxViewKit.cardParams(ctx, 12f))
    }

    private fun renderLogsTab(parent: LinearLayout) {
        val ctx = activity
        val tr = getTr()
        val p = GlassConfig.palette

        val (badgeText, badgeColor) = when {
            !nodeState.reachable -> tr.badgeEngineOffline to p.textMuted
            nodeState.server.running -> tr.badgeRunning to p.success
            else -> tr.badgeStopped to p.warning
        }

        // Top Logs header + shared GlassButtonGroup (12 Share)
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
                        text = if (nodeState.reachable && nodeState.server.running && nodeState.server.pid != null) {
                            "${tr.logsCount(serverLogs.size)} · PID ${nodeState.server.pid}"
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
                                line.startsWith("[mobile_node]") -> GravBoxViewKit.TerminalAccent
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
}
