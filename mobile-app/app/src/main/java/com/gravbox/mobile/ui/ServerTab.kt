package com.gravbox.mobile.ui

import android.content.ClipData
import android.content.ClipboardManager
import android.content.Context
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.animation.AnimatedContent
import androidx.compose.animation.AnimatedVisibility
import androidx.compose.animation.expandVertically
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.animation.shrinkVertically
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.ContentCopy
import androidx.compose.material.icons.rounded.ErrorOutline
import androidx.compose.material.icons.rounded.Info
import androidx.compose.material.icons.rounded.OpenInNew
import androidx.compose.material.icons.rounded.PlayArrow
import androidx.compose.material.icons.rounded.Refresh
import androidx.compose.material.icons.rounded.Save
import androidx.compose.material.icons.rounded.StopCircle
import androidx.compose.material.icons.rounded.Terminal
import androidx.compose.material.icons.rounded.Warning
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.runtime.snapshotFlow
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleEventObserver
import androidx.lifecycle.compose.LocalLifecycleOwner
import com.gravbox.mobile.data.AuditStatus
import com.gravbox.mobile.data.LocalNodeState
import com.gravbox.mobile.data.LocalServerClient
import com.gravbox.mobile.data.LocalServerConfig
import com.gravbox.mobile.data.TermuxLaunchResult
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch

internal enum class PhoneServerSubTab {
    SETUP,
    LOGS,
}

private val TerminalErrorColor = Color(0xFFFF6B6B)
private val TerminalWarnColor = Color(0xFFFBBF24)
private val TerminalAccentColor = Color(0xFF6EE7B7)

@Composable
internal fun PhoneServerScreen(
    context: Context,
    activeSubTab: PhoneServerSubTab,
    initialNodeState: LocalNodeState,
    topClearance: Dp,
    bottomClearance: Dp,
    onNodeStateChanged: (LocalNodeState) -> Unit,
    onAudit: (action: String, summary: String, status: AuditStatus, code: Int, detail: String) -> Unit,
) {
    val tr = LocalTr.current
    val scope = rememberCoroutineScope()
    val lifecycleOwner = LocalLifecycleOwner.current

    var termuxInstalled by remember {
        mutableStateOf(LocalServerClient.isPackageInstalled(context, LocalServerClient.TERMUX_PACKAGE))
    }
    var nodeState by remember { mutableStateOf(initialNodeState) }
    var loadedConfig by remember { mutableStateOf(LocalServerConfig()) }
    var configLoadedOnce by remember { mutableStateOf(false) }
    var configDirty by remember { mutableStateOf(false) }

    // Form draft state (secret kept strictly in memory, never saved in Bundle)
    var appIdInput by rememberSaveable { mutableStateOf("") }
    var appSecretInput by remember { mutableStateOf("") }
    var secretVisible by remember { mutableStateOf(false) }
    var ownerIdsInput by rememberSaveable { mutableStateOf("") }
    var selectedBackend by rememberSaveable { mutableStateOf("agy") }
    var unifiedBrain by rememberSaveable { mutableStateOf(false) }
    var androidGatewayEnabled by rememberSaveable { mutableStateOf(false) }
    var androidGatewayPort by rememberSaveable { mutableIntStateOf(8766) }
    var androidGatewayPublicWsUrl by rememberSaveable { mutableStateOf("") }

    // Input validation shake & rising errors
    var appIdError by remember { mutableStateOf<String?>(null) }
    var appSecretError by remember { mutableStateOf<String?>(null) }
    var appIdShakeKey by remember { mutableIntStateOf(0) }
    var appSecretShakeKey by remember { mutableIntStateOf(0) }

    var serverLogs by remember { mutableStateOf<List<String>>(emptyList()) }
    var isProbing by remember { mutableStateOf(false) }
    var isLogsRefreshing by remember { mutableStateOf(false) }
    var isActionBusy by remember { mutableStateOf(false) }

    var feedbackMessage by remember { mutableStateOf<String?>(null) }
    var feedbackIsError by remember { mutableStateOf(false) }
    var configFeedbackMessage by remember { mutableStateOf<String?>(null) }
    var configFeedbackIsError by remember { mutableStateOf(false) }
    var showOpenTermuxHint by remember { mutableStateOf(false) }
    var logsFeedback by remember { mutableStateOf<String?>(null) }

    val applyConfigToDraft: (LocalServerConfig) -> Unit = { cfg ->
        appIdInput = cfg.appId
        ownerIdsInput = cfg.ownerOpenIds.joinToString(", ")
        selectedBackend = if (cfg.backend in LocalServerClient.VALID_BACKENDS) cfg.backend else "agy"
        unifiedBrain = cfg.unifiedBrain
        androidGatewayEnabled = cfg.androidGatewayEnabled
        androidGatewayPort = cfg.androidGatewayPort
        androidGatewayPublicWsUrl = cfg.androidGatewayPublicWsUrl
        configDirty = false
        appIdError = null
        appSecretError = null
    }

    val flagMissingCredentials: () -> Unit = {
        val missingId = appIdInput.trim().isEmpty()
        val missingSecret = appSecretInput.trim().isEmpty() &&
            !(nodeState.server.hasAppSecret || loadedConfig.hasAppSecret)
        if (missingId) {
            appIdError = tr.appIdRequiredError
            appIdShakeKey++
        }
        if (missingSecret) {
            appSecretError = tr.appSecretRequiredError
            appSecretShakeKey++
        }
        if (!missingId && !missingSecret) {
            appIdShakeKey++
            appSecretShakeKey++
        }
    }

    val refreshLogs: suspend () -> Unit = {
        isLogsRefreshing = true
        val logsRes = LocalServerClient.fetchLogs(limit = 120)
        if (logsRes.ok) {
            serverLogs = logsRes.logs
        }
        isLogsRefreshing = false
    }

    val refreshAll: suspend (Boolean, Boolean) -> LocalNodeState = { forceEnv, forceReloadConfig ->
        termuxInstalled = LocalServerClient.isPackageInstalled(context, LocalServerClient.TERMUX_PACKAGE)
        isProbing = true
        val state = LocalServerClient.fetchState(refreshEnv = forceEnv)
        nodeState = state
        onNodeStateChanged(state)

        if (state.reachable) {
            if (!configLoadedOnce || forceReloadConfig) {
                val cfgRes = LocalServerClient.fetchConfig()
                if (cfgRes.ok) {
                    loadedConfig = cfgRes.config
                    configLoadedOnce = true
                    if (!configDirty || forceReloadConfig) {
                        applyConfigToDraft(cfgRes.config)
                        if (forceReloadConfig) {
                            appSecretInput = ""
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
        state
    }

    val performTermuxLaunch: () -> Unit = {
        when (val result = LocalServerClient.launchTermuxNode(context)) {
            is TermuxLaunchResult.Launched -> {
                feedbackMessage = tr.launchSentHint
                feedbackIsError = false
                showOpenTermuxHint = true
                onAudit("launch_termux_engine", "RUN_COMMAND sent", AuditStatus.INFO, 200, "")
                scope.launch {
                    delay(2500L)
                    val first = refreshAll(false, false)
                    if (!first.reachable) {
                        delay(3500L)
                        refreshAll(false, false)
                    }
                }
            }

            is TermuxLaunchResult.NotInstalled -> {
                feedbackMessage = tr.launchNotInstalledHint
                feedbackIsError = true
                showOpenTermuxHint = false
                onAudit("launch_termux_engine", "termux not installed", AuditStatus.FAILED, 404, "")
            }

            is TermuxLaunchResult.PermissionDenied -> {
                feedbackMessage = tr.launchPermDeniedHint
                feedbackIsError = true
                showOpenTermuxHint = true
                onAudit("launch_termux_engine", "RUN_COMMAND denied", AuditStatus.BLOCKED, 403, result.detail)
            }

            is TermuxLaunchResult.Failed -> {
                feedbackMessage = tr.launchFailedHint(result.detail)
                feedbackIsError = true
                showOpenTermuxHint = true
                onAudit("launch_termux_engine", "RUN_COMMAND failed", AuditStatus.FAILED, 500, result.detail)
            }
        }
    }

    val runCommandPermLauncher = rememberLauncherForActivityResult(
        contract = ActivityResultContracts.RequestPermission(),
    ) { granted ->
        if (granted) {
            performTermuxLaunch()
        } else {
            feedbackMessage = tr.launchPermDeniedHint
            feedbackIsError = true
            showOpenTermuxHint = true
            onAudit("launch_termux_engine", "RUN_COMMAND permission denied", AuditStatus.BLOCKED, 403, "")
        }
    }

    LaunchedEffect(Unit) {
        refreshAll(false, false)
    }

    LaunchedEffect(activeSubTab) {
        if (activeSubTab == PhoneServerSubTab.LOGS) {
            logsFeedback = null
            if (nodeState.reachable) {
                refreshLogs()
            } else {
                refreshAll(false, false)
            }
        }
    }

    DisposableEffect(lifecycleOwner) {
        val observer = LifecycleEventObserver { _, event ->
            if (event == Lifecycle.Event.ON_RESUME) {
                scope.launch { refreshAll(false, false) }
            }
        }
        lifecycleOwner.lifecycle.addObserver(observer)
        onDispose { lifecycleOwner.lifecycle.removeObserver(observer) }
    }

    val onLaunchEngineClick: () -> Unit = {
        if (!termuxInstalled) {
            feedbackMessage = tr.launchNotInstalledHint
            feedbackIsError = true
            showOpenTermuxHint = false
        } else if (!LocalServerClient.hasTermuxRunCommandPermission(context)) {
            runCommandPermLauncher.launch(LocalServerClient.TERMUX_RUN_COMMAND_PERMISSION)
        } else {
            performTermuxLaunch()
        }
    }

    val onStartBotClick: () -> Unit = {
        scope.launch {
            isActionBusy = true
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
                return@launch
            }
            val res = LocalServerClient.startServer()
            if (res.ok) {
                feedbackMessage = if (res.message == "already_running") {
                    tr.botAlreadyRunningHint
                } else {
                    tr.botStartedHint
                }
                feedbackIsError = false
                showOpenTermuxHint = false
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
            refreshAll(false, false)
            isActionBusy = false
        }
    }

    val onStopBotClick: () -> Unit = {
        scope.launch {
            isActionBusy = true
            val res = LocalServerClient.stopServer()
            if (res.ok) {
                feedbackMessage = tr.botStoppedHint
                feedbackIsError = false
                showOpenTermuxHint = false
                onAudit("local_server_stop", "stopped", AuditStatus.ALLOWED, 200, "")
            } else {
                feedbackMessage = tr.friendlyServerError(res.message)
                feedbackIsError = true
                onAudit("local_server_stop", "failed", AuditStatus.FAILED, 400, res.message)
            }
            refreshAll(false, false)
            isActionBusy = false
        }
    }

    val onSaveConfigClick: (Boolean) -> Unit = { startAfterSave ->
        scope.launch {
            val trimmedAppId = appIdInput.trim()
            val trimmedSecret = appSecretInput.trim()
            val hasEffectiveSecret = trimmedSecret.isNotEmpty() || loadedConfig.hasAppSecret

            if (startAfterSave && (trimmedAppId.isEmpty() || !hasEffectiveSecret)) {
                configFeedbackMessage = tr.missingCredentialsBanner
                configFeedbackIsError = true
                if (trimmedAppId.isEmpty()) {
                    appIdError = tr.appIdRequiredError
                    appIdShakeKey++
                }
                if (!hasEffectiveSecret) {
                    appSecretError = tr.appSecretRequiredError
                    appSecretShakeKey++
                }
                return@launch
            }

            isActionBusy = true
            val parsedOwners = LocalServerClient.parseOwnerOpenIds(ownerIdsInput)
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
                return@launch
            }

            loadedConfig = saveRes.config
            configLoadedOnce = true
            applyConfigToDraft(saveRes.config)
            appSecretInput = ""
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
                configFeedbackMessage = if (readyAfterSave) tr.configSavedHint else tr.configSavedNeedCredsHint
                configFeedbackIsError = false
            }

            refreshAll(false, false)
            isActionBusy = false
        }
    }

    AnimatedContent(
        targetState = activeSubTab,
        transitionSpec = {
            glassContentTransform(forward = targetState.ordinal >= initialState.ordinal)
        },
        label = "serverSubTabSwitch",
    ) { tab ->
        when (tab) {
            PhoneServerSubTab.SETUP -> {
                PhoneServerSetupTab(
                    context = context,
                    termuxInstalled = termuxInstalled,
                    nodeState = nodeState,
                    loadedConfig = loadedConfig,
                    configLoadedOnce = configLoadedOnce,
                    configDirty = configDirty,
                    isProbing = isProbing,
                    isActionBusy = isActionBusy,
                    topClearance = topClearance,
                    bottomClearance = bottomClearance,
                    feedbackMessage = feedbackMessage,
                    feedbackIsError = feedbackIsError,
                    configFeedbackMessage = configFeedbackMessage,
                    configFeedbackIsError = configFeedbackIsError,
                    showOpenTermuxHint = showOpenTermuxHint,
                    appIdInput = appIdInput,
                    appIdError = appIdError,
                    appIdShakeKey = appIdShakeKey,
                    onAppIdChange = {
                        appIdInput = it
                        appIdError = null
                        configDirty = true
                    },
                    appSecretInput = appSecretInput,
                    appSecretError = appSecretError,
                    appSecretShakeKey = appSecretShakeKey,
                    onAppSecretChange = {
                        appSecretInput = it
                        appSecretError = null
                        configDirty = true
                    },
                    secretVisible = secretVisible,
                    onToggleSecretVisible = { secretVisible = !secretVisible },
                    ownerIdsInput = ownerIdsInput,
                    onOwnerIdsChange = {
                        ownerIdsInput = it
                        configDirty = true
                    },
                    selectedBackend = selectedBackend,
                    onSelectBackend = {
                        selectedBackend = it
                        configDirty = true
                    },
                    unifiedBrain = unifiedBrain,
                    onUnifiedBrainChange = {
                        unifiedBrain = it
                        configDirty = true
                    },
                    androidGatewayEnabled = androidGatewayEnabled,
                    onAndroidGatewayChange = {
                        androidGatewayEnabled = it
                        configDirty = true
                    },
                    onLaunchEngine = onLaunchEngineClick,
                    onRefresh = { scope.launch { refreshAll(true, false) } },
                    onReloadConfig = { scope.launch { refreshAll(false, true) } },
                    onStartBot = onStartBotClick,
                    onStopBot = onStopBotClick,
                    onSaveConfig = { onSaveConfigClick(false) },
                    onSaveAndStart = { onSaveConfigClick(true) },
                    onCopyCommand = { cmd ->
                        copyTextToClipboard(context, "GravBox Termux Command", cmd)
                        feedbackMessage = tr.copiedToClipboardHint
                        feedbackIsError = false
                        showOpenTermuxHint = termuxInstalled
                    },
                )
            }

            PhoneServerSubTab.LOGS -> {
                PhoneServerLogsTab(
                    context = context,
                    termuxInstalled = termuxInstalled,
                    nodeState = nodeState,
                    serverLogs = serverLogs,
                    isRefreshing = isLogsRefreshing || isProbing,
                    feedback = logsFeedback,
                    topClearance = topClearance,
                    bottomClearance = bottomClearance,
                    onRefresh = {
                        logsFeedback = null
                        scope.launch {
                            if (nodeState.reachable) {
                                refreshLogs()
                                val freshState = LocalServerClient.fetchState(refreshEnv = false)
                                nodeState = freshState
                                onNodeStateChanged(freshState)
                            } else {
                                refreshAll(false, false)
                            }
                        }
                    },
                    onCopyAll = {
                        if (serverLogs.isNotEmpty()) {
                            copyTextToClipboard(context, "GravBox Server Logs", serverLogs.joinToString("\n"))
                            logsFeedback = tr.logsCopiedHint
                        }
                    },
                )
            }
        }
    }
}

@Composable
private fun PhoneServerSetupTab(
    context: Context,
    termuxInstalled: Boolean,
    nodeState: LocalNodeState,
    loadedConfig: LocalServerConfig,
    configLoadedOnce: Boolean,
    configDirty: Boolean,
    isProbing: Boolean,
    isActionBusy: Boolean,
    topClearance: Dp,
    bottomClearance: Dp,
    feedbackMessage: String?,
    feedbackIsError: Boolean,
    configFeedbackMessage: String?,
    configFeedbackIsError: Boolean,
    showOpenTermuxHint: Boolean,
    appIdInput: String,
    appIdError: String?,
    appIdShakeKey: Int,
    onAppIdChange: (String) -> Unit,
    appSecretInput: String,
    appSecretError: String?,
    appSecretShakeKey: Int,
    onAppSecretChange: (String) -> Unit,
    secretVisible: Boolean,
    onToggleSecretVisible: () -> Unit,
    ownerIdsInput: String,
    onOwnerIdsChange: (String) -> Unit,
    selectedBackend: String,
    onSelectBackend: (String) -> Unit,
    unifiedBrain: Boolean,
    onUnifiedBrainChange: (Boolean) -> Unit,
    androidGatewayEnabled: Boolean,
    onAndroidGatewayChange: (Boolean) -> Unit,
    onLaunchEngine: () -> Unit,
    onRefresh: () -> Unit,
    onReloadConfig: () -> Unit,
    onStartBot: () -> Unit,
    onStopBot: () -> Unit,
    onSaveConfig: () -> Unit,
    onSaveAndStart: () -> Unit,
    onCopyCommand: (String) -> Unit,
) {
    val tr = LocalTr.current
    val scrollState = rememberScrollState()
    val scrollHub = LocalScrollHub.current
    LaunchedEffect(scrollState) {
        snapshotFlow { scrollState.value }.collect { scrollHub?.notifyScrolled(it) }
    }
    val hasStoredSecret = nodeState.server.hasAppSecret || loadedConfig.hasAppSecret
    val isConfigReady = nodeState.reachable &&
        nodeState.server.configExists &&
        hasStoredSecret &&
        (!configLoadedOnce || loadedConfig.appId.isNotBlank())

    Column(
        modifier = Modifier
            .fillMaxSize()
            .verticalScroll(scrollState)
            .padding(
                start = ScreenHPad,
                end = ScreenHPad,
                top = topClearance,
                bottom = bottomClearance,
            ),
        verticalArrangement = Arrangement.spacedBy(PanelGap),
    ) {
        // 1. Engine & Bot Status Panel
        GlassPanel(
            borderColor = if (nodeState.reachable && nodeState.server.running) {
                GravBoxColors.Success.copy(alpha = 0.45f)
            } else {
                GravBoxColors.PanelBorder
            },
        ) {
            GlassPanelHeader(
                title = tr.serverStatusTitle,
                subtitle = tr.serverStatusSubtitle,
                trailing = {
                    GlassIconButton(
                        icon = Icons.Rounded.Refresh,
                        contentDescription = tr.refreshStatus,
                        size = GlassSize.Md,
                        loading = isProbing,
                        enabled = !isProbing && !isActionBusy,
                        onClick = onRefresh,
                    )
                },
            )

            GlassHairline()

            Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
                GlassListRow(
                    title = tr.termuxLabel,
                    trailing = {
                        GlassBadge(
                            text = if (termuxInstalled) tr.badgeInstalled else tr.badgeNotInstalled,
                            color = if (termuxInstalled) GravBoxColors.Success else GravBoxColors.Warning,
                        )
                    },
                )
                GlassHairline()
                GlassListRow(
                    title = tr.localEngineLabel,
                    subtitle = tr.localEngineSubtitle,
                    trailing = {
                        GlassBadge(
                            text = if (nodeState.reachable) tr.badgeOnline else tr.badgeOffline,
                            color = if (nodeState.reachable) GravBoxColors.Success else GravBoxColors.Warning,
                        )
                    },
                )
                GlassHairline()

                val (botBadgeText, botBadgeColor) = when {
                    !nodeState.reachable -> tr.badgeEngineOffline to GravBoxColors.Neutral
                    nodeState.server.running -> tr.badgeRunning to GravBoxColors.Success
                    else -> tr.badgeStopped to GravBoxColors.Warning
                }
                GlassListRow(
                    title = tr.localBotLabel,
                    subtitle = if (nodeState.reachable && nodeState.server.running) {
                        tr.botDetailLine(nodeState.server.pid, nodeState.server.uptimeSecs)
                    } else {
                        "bot.py"
                    },
                    trailing = {
                        GlassBadge(text = botBadgeText, color = botBadgeColor)
                    },
                )

                if (nodeState.reachable) {
                    GlassHairline()
                    GlassListRow(
                        title = tr.configStatusLabel,
                        trailing = {
                            GlassBadge(
                                text = if (isConfigReady) tr.badgeConfigReady else tr.badgeConfigNeeded,
                                color = if (isConfigReady) GravBoxColors.Success else GravBoxColors.Warning,
                            )
                        },
                    )
                }
            }

            GlassHairline()

            // Strictly one height per row (40dp Md), 8dp gap
            if (!nodeState.reachable) {
                GlassButton(
                    text = tr.launchTermuxEngine,
                    icon = Icons.Rounded.Terminal,
                    tone = GlassTone.Primary,
                    size = GlassSize.Md,
                    enabled = !isActionBusy,
                    onClick = onLaunchEngine,
                    modifier = Modifier.fillMaxWidth(),
                )
            } else {
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                ) {
                    GlassButton(
                        text = tr.startLocalBot,
                        icon = Icons.Rounded.PlayArrow,
                        tone = GlassTone.Success,
                        size = GlassSize.Md,
                        enabled = !nodeState.server.running && !isActionBusy,
                        onClick = onStartBot,
                        modifier = Modifier.weight(1.35f),
                    )
                    GlassButton(
                        text = tr.stopLocalBot,
                        icon = Icons.Rounded.StopCircle,
                        tone = GlassTone.Clear,
                        size = GlassSize.Md,
                        contentColor = GravBoxColors.Danger,
                        enabled = nodeState.server.running && !isActionBusy,
                        onClick = onStopBot,
                        modifier = Modifier.weight(1f),
                    )
                }
            }

            AnimatedVisibility(
                visible = feedbackMessage != null,
                enter = expandVertically() + fadeIn(),
                exit = shrinkVertically() + fadeOut(),
            ) {
                if (feedbackMessage != null) {
                    GlassBanner(
                        message = feedbackMessage,
                        color = if (feedbackIsError) GravBoxColors.Danger else GravBoxColors.Primary,
                        icon = if (feedbackIsError) Icons.Rounded.ErrorOutline else Icons.Rounded.Info,
                        action = if (showOpenTermuxHint && termuxInstalled) {
                            {
                                GlassButton(
                                    text = tr.openTermuxDirect,
                                    icon = Icons.Rounded.OpenInNew,
                                    size = GlassSize.Sm,
                                    tone = GlassTone.Clear,
                                    onClick = { LocalServerClient.openTermuxApp(context) },
                                )
                            }
                        } else {
                            null
                        },
                    )
                }
            }
        }

        // 2. 100% Native Feishu & Backend Config Panel
        GlassPanel {
            GlassPanelHeader(
                title = tr.configFormTitle,
                badge = if (nodeState.reachable && configLoadedOnce) {
                    {
                        GlassBadge(
                            text = if (configDirty) tr.configUnsavedBadge else tr.configSyncedBadge,
                            color = if (configDirty) GravBoxColors.Warning else GravBoxColors.Success,
                        )
                    }
                } else {
                    null
                },
                trailing = if (nodeState.reachable) {
                    {
                        GlassIconButton(
                            icon = Icons.Rounded.Refresh,
                            contentDescription = tr.configReloadAction,
                            size = GlassSize.Sm,
                            enabled = !isProbing && !isActionBusy,
                            onClick = onReloadConfig,
                        )
                    }
                } else {
                    null
                },
            )

            AnimatedVisibility(
                visible = !nodeState.reachable,
                enter = expandVertically() + fadeIn(),
                exit = shrinkVertically() + fadeOut(),
            ) {
                GlassBanner(
                    message = tr.configOfflineNotice,
                    color = GravBoxColors.Warning,
                    icon = Icons.Rounded.Warning,
                )
            }

            GlassInput(
                value = appIdInput,
                onValueChange = onAppIdChange,
                label = tr.feishuAppIdLabel,
                placeholder = tr.feishuAppIdPlaceholder,
                errorText = appIdError,
                shakeKey = appIdShakeKey,
                monospace = true,
            )

            GlassInput(
                value = appSecretInput,
                onValueChange = onAppSecretChange,
                label = tr.feishuAppSecretLabel,
                placeholder = if (loadedConfig.hasAppSecret) {
                    tr.feishuAppSecretConfiguredPlaceholder
                } else {
                    tr.feishuAppSecretEmptyPlaceholder
                },
                supportingText = if (loadedConfig.hasAppSecret) tr.secretConfiguredHint else null,
                supportingColor = GravBoxColors.Success,
                errorText = appSecretError,
                shakeKey = appSecretShakeKey,
                secret = true,
                secretVisible = secretVisible,
                onToggleSecretVisible = onToggleSecretVisible,
                secretToggleDescription = if (secretVisible) tr.hideSecretDesc else tr.showSecretDesc,
            )

            GlassInput(
                value = ownerIdsInput,
                onValueChange = onOwnerIdsChange,
                label = tr.ownerOpenIdsLabel,
                placeholder = tr.ownerOpenIdsPlaceholder,
                supportingText = tr.ownerOpenIdsHint,
                monospace = true,
            )

            // 6 Backend Engine choices (32dp GlassChips, 8dp gap)
            Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                Text(
                    text = tr.backendEngineLabel,
                    fontSize = 13.sp,
                    fontWeight = FontWeight.Medium,
                    color = GravBoxColors.TextSecondary,
                    modifier = Modifier.padding(start = 4.dp),
                )
                LocalServerClient.VALID_BACKENDS.chunked(3).forEach { rowBackends ->
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.spacedBy(8.dp),
                    ) {
                        rowBackends.forEach { backendKey ->
                            GlassChip(
                                text = backendKey,
                                selected = selectedBackend == backendKey,
                                onClick = { onSelectBackend(backendKey) },
                                modifier = Modifier.weight(1f),
                            )
                        }
                    }
                }
            }

            GlassHairline()

            GlassListRow(
                title = tr.unifiedBrainTitle,
                subtitle = tr.unifiedBrainDesc,
                trailing = {
                    GlassSwitch(
                        checked = unifiedBrain,
                        onCheckedChange = onUnifiedBrainChange,
                    )
                },
            )

            GlassHairline()

            GlassListRow(
                title = tr.androidGatewayTitle,
                subtitle = tr.androidGatewayDesc,
                trailing = {
                    GlassSwitch(
                        checked = androidGatewayEnabled,
                        onCheckedChange = onAndroidGatewayChange,
                    )
                },
            )

            AnimatedVisibility(
                visible = configFeedbackMessage != null,
                enter = expandVertically() + fadeIn(),
                exit = shrinkVertically() + fadeOut(),
            ) {
                if (configFeedbackMessage != null) {
                    GlassBanner(
                        message = configFeedbackMessage,
                        color = if (configFeedbackIsError) GravBoxColors.Danger else GravBoxColors.Success,
                        icon = if (configFeedbackIsError) Icons.Rounded.ErrorOutline else Icons.Rounded.Info,
                    )
                }
            }

            // Primary CTA row (both 48dp Lg, 8dp gap — single tinted GlassActionButton on screen)
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                GlassButton(
                    text = tr.saveConfigAction,
                    icon = Icons.Rounded.Save,
                    size = GlassSize.Lg,
                    tone = GlassTone.Clear,
                    enabled = nodeState.reachable && !isActionBusy,
                    onClick = onSaveConfig,
                    modifier = Modifier.weight(1f),
                )
                GlassActionButton(
                    text = tr.saveAndStartAction,
                    icon = Icons.Rounded.PlayArrow,
                    tone = GlassTone.Primary,
                    enabled = nodeState.reachable && !isActionBusy,
                    loading = isActionBusy,
                    onClick = onSaveAndStart,
                    modifier = Modifier.weight(1.25f),
                )
            }
        }

        // 3. Collapsible Termux Helper Disclosure
        GlassDisclosure(
            title = tr.termuxHelperTitle,
            subtitle = if (termuxInstalled) {
                tr.termuxHelperSubtitleInstalled
            } else {
                tr.termuxHelperSubtitleMissing
            },
            icon = Icons.Rounded.Terminal,
            iconTint = GravBoxColors.Primary,
            initiallyExpanded = !termuxInstalled,
        ) {
            GlassHairline()
            if (termuxInstalled) {
                Text(
                    text = tr.termuxHelperDescInstalled,
                    fontSize = 13.sp,
                    lineHeight = 18.sp,
                    color = GravBoxColors.TextSecondary,
                )
                GlassButton(
                    text = tr.openTermuxDirect,
                    icon = Icons.Rounded.OpenInNew,
                    size = GlassSize.Md,
                    tone = GlassTone.Clear,
                    onClick = { LocalServerClient.openTermuxApp(context) },
                    modifier = Modifier.fillMaxWidth(),
                )
                if (!nodeState.reachable) {
                    Text(
                        text = tr.termuxExternalAppsHint,
                        fontSize = 12.sp,
                        color = GravBoxColors.TextSecondary,
                    )
                    CopyableCommandInset(
                        command = LocalServerClient.SETUP_EXTERNAL_APPS_CMD,
                        copyLabel = tr.copyAction,
                        onCopy = { onCopyCommand(LocalServerClient.SETUP_EXTERNAL_APPS_CMD) },
                    )
                }
            } else {
                Text(
                    text = tr.termuxHelperDescNotInstalled,
                    fontSize = 13.sp,
                    lineHeight = 18.sp,
                    color = GravBoxColors.TextSecondary,
                )
                CopyableCommandInset(
                    command = LocalServerClient.SETUP_INSTALL_CMD,
                    copyLabel = tr.copyAction,
                    onCopy = { onCopyCommand(LocalServerClient.SETUP_INSTALL_CMD) },
                )
            }
        }
    }
}

@Composable
private fun PhoneServerLogsTab(
    context: Context,
    termuxInstalled: Boolean,
    nodeState: LocalNodeState,
    serverLogs: List<String>,
    isRefreshing: Boolean,
    feedback: String?,
    topClearance: Dp,
    bottomClearance: Dp,
    onRefresh: () -> Unit,
    onCopyAll: () -> Unit,
) {
    val tr = LocalTr.current
    val listState = rememberLazyListState()
    val scrollHub = LocalScrollHub.current

    LaunchedEffect(listState) {
        snapshotFlow {
            listState.firstVisibleItemIndex * 40 + listState.firstVisibleItemScrollOffset
        }.collect { scrollHub?.notifyScrolled(it) }
    }

    LaunchedEffect(serverLogs.size) {
        if (serverLogs.isNotEmpty()) {
            listState.scrollToItem(serverLogs.lastIndex)
        }
    }

    val (badgeText, badgeColor) = when {
        !nodeState.reachable -> tr.badgeEngineOffline to GravBoxColors.Neutral
        nodeState.server.running -> tr.badgeRunning to GravBoxColors.Success
        else -> tr.badgeStopped to GravBoxColors.Warning
    }

    Column(
        modifier = Modifier
            .fillMaxSize()
            .padding(
                start = ScreenHPad,
                end = ScreenHPad,
                top = topClearance,
                bottom = bottomClearance,
            ),
        verticalArrangement = Arrangement.spacedBy(PanelGap),
    ) {
        // Header with 1-word badge + grouped liquid-glass utility icon buttons
        Row(
            modifier = Modifier.fillMaxWidth(),
            horizontalArrangement = Arrangement.SpaceBetween,
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Column(
                modifier = Modifier.weight(1f),
                verticalArrangement = Arrangement.spacedBy(3.dp),
            ) {
                Row(
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                ) {
                    Text(
                        text = tr.logsTitle,
                        fontSize = 18.sp,
                        fontWeight = FontWeight.SemiBold,
                        color = GravBoxColors.TextPrimary,
                    )
                    GlassBadge(text = badgeText, color = badgeColor)
                }
                Text(
                    text = if (nodeState.reachable && nodeState.server.running && nodeState.server.pid != null) {
                        "${tr.logsCount(serverLogs.size)} · PID ${nodeState.server.pid}"
                    } else {
                        tr.logsCount(serverLogs.size)
                    },
                    fontSize = 12.sp,
                    fontFamily = FontFamily.Monospace,
                    color = GravBoxColors.TextSecondary,
                )
            }
            Spacer(modifier = Modifier.width(8.dp))
            GlassButtonGroup(
                size = GlassSize.Md,
                actions = listOf(
                    GlassGroupAction(
                        icon = Icons.Rounded.Refresh,
                        contentDescription = tr.refreshStatus,
                        enabled = !isRefreshing,
                        loading = isRefreshing,
                        onClick = onRefresh,
                    ),
                    GlassGroupAction(
                        icon = Icons.Rounded.ContentCopy,
                        contentDescription = tr.copyAllLogs,
                        enabled = serverLogs.isNotEmpty(),
                        onClick = onCopyAll,
                    ),
                    GlassGroupAction(
                        icon = Icons.Rounded.Terminal,
                        contentDescription = tr.openTermuxDirect,
                        enabled = termuxInstalled,
                        onClick = { LocalServerClient.openTermuxApp(context) },
                    ),
                ),
            )
        }

        AnimatedVisibility(
            visible = feedback != null,
            enter = expandVertically() + fadeIn(),
            exit = shrinkVertically() + fadeOut(),
        ) {
            if (feedback != null) {
                GlassBanner(
                    message = feedback,
                    color = GravBoxColors.Primary,
                    icon = Icons.Rounded.Info,
                )
            }
        }

        // Apple dark terminal inset inside a plain crisp white panel frame
        GlassPanel(
            modifier = Modifier.weight(1f),
            contentPadding = PaddingValues(8.dp),
            verticalSpacing = 0.dp,
        ) {
            Box(
                modifier = Modifier
                    .fillMaxSize()
                    .clip(RoundedCornerShape(12.dp))
                    .background(GravBoxColors.Terminal),
            ) {
                when {
                    !nodeState.reachable -> {
                        Box(
                            modifier = Modifier
                                .fillMaxSize()
                                .padding(20.dp),
                            contentAlignment = Alignment.Center,
                        ) {
                            Text(
                                text = tr.logsEngineOffline,
                                fontSize = 13.sp,
                                lineHeight = 19.sp,
                                fontFamily = FontFamily.Monospace,
                                color = GravBoxColors.TerminalDim,
                            )
                        }
                    }

                    serverLogs.isEmpty() -> {
                        Box(
                            modifier = Modifier
                                .fillMaxSize()
                                .padding(20.dp),
                            contentAlignment = Alignment.Center,
                        ) {
                            Text(
                                text = tr.noLogsYet,
                                fontSize = 13.sp,
                                lineHeight = 19.sp,
                                fontFamily = FontFamily.Monospace,
                                color = GravBoxColors.TerminalDim,
                            )
                        }
                    }

                    else -> {
                        SelectionContainer(modifier = Modifier.fillMaxSize()) {
                            LazyColumn(
                                state = listState,
                                modifier = Modifier.fillMaxSize(),
                                contentPadding = PaddingValues(12.dp),
                                verticalArrangement = Arrangement.spacedBy(4.dp),
                            ) {
                                itemsIndexed(serverLogs) { index, line ->
                                    val lineColor = when {
                                        line.contains("ERROR", ignoreCase = true) ||
                                            line.contains("Traceback", ignoreCase = true) ||
                                            line.contains("Exception", ignoreCase = true) ||
                                            line.contains("CRITICAL", ignoreCase = true) -> TerminalErrorColor
                                        line.contains("WARN", ignoreCase = true) -> TerminalWarnColor
                                        line.startsWith("[mobile_node]") -> TerminalAccentColor
                                        else -> GravBoxColors.TerminalText
                                    }
                                    Text(
                                        text = "${index + 1}. $line",
                                        fontFamily = FontFamily.Monospace,
                                        fontSize = 11.sp,
                                        lineHeight = 16.sp,
                                        color = lineColor,
                                    )
                                }
                            }
                        }
                    }
                }
            }
        }
    }
}

@Composable
private fun CopyableCommandInset(
    command: String,
    copyLabel: String,
    onCopy: () -> Unit,
) {
    Row(
        modifier = Modifier
            .fillMaxWidth()
            .clip(RoundedCornerShape(12.dp))
            .background(GravBoxColors.Terminal)
            .padding(start = 12.dp, end = 6.dp, top = 8.dp, bottom = 8.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        Text(
            text = command,
            fontSize = 11.sp,
            lineHeight = 16.sp,
            fontFamily = FontFamily.Monospace,
            color = GravBoxColors.TerminalText,
            modifier = Modifier.weight(1f),
        )
        GlassIconButton(
            icon = Icons.Rounded.ContentCopy,
            contentDescription = copyLabel,
            size = GlassSize.Sm,
            tone = GlassTone.Clear,
            onClick = onCopy,
        )
    }
}

private fun copyTextToClipboard(context: Context, label: String, text: String) {
    val cm = context.getSystemService(Context.CLIPBOARD_SERVICE) as? ClipboardManager ?: return
    cm.setPrimaryClip(ClipData.newPlainText(label, text))
}
