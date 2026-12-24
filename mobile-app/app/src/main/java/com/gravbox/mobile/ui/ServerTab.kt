package com.gravbox.mobile.ui

import android.content.ClipData
import android.content.ClipboardManager
import android.content.Context
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.BorderStroke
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
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Check
import androidx.compose.material.icons.rounded.ContentCopy
import androidx.compose.material.icons.rounded.Dns
import androidx.compose.material.icons.rounded.ErrorOutline
import androidx.compose.material.icons.rounded.Info
import androidx.compose.material.icons.rounded.OpenInNew
import androidx.compose.material.icons.rounded.PlayArrow
import androidx.compose.material.icons.rounded.Refresh
import androidx.compose.material.icons.rounded.Save
import androidx.compose.material.icons.rounded.StopCircle
import androidx.compose.material.icons.rounded.Terminal
import androidx.compose.material.icons.rounded.Visibility
import androidx.compose.material.icons.rounded.VisibilityOff
import androidx.compose.material.icons.rounded.Warning
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.FilledTonalButton
import androidx.compose.material3.FilterChip
import androidx.compose.material3.FilterChipDefaults
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Surface
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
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
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.text.input.VisualTransformation
import androidx.compose.ui.text.style.TextOverflow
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

private val TerminalBackground = Color(0xFF070B14)
private val TerminalText = Color(0xFFDCE6F5)

@Composable
internal fun PhoneServerScreen(
    context: Context,
    activeSubTab: PhoneServerSubTab,
    initialNodeState: LocalNodeState,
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

    when (activeSubTab) {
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
                feedbackMessage = feedbackMessage,
                feedbackIsError = feedbackIsError,
                configFeedbackMessage = configFeedbackMessage,
                configFeedbackIsError = configFeedbackIsError,
                showOpenTermuxHint = showOpenTermuxHint,
                appIdInput = appIdInput,
                onAppIdChange = {
                    appIdInput = it
                    configDirty = true
                },
                appSecretInput = appSecretInput,
                onAppSecretChange = {
                    appSecretInput = it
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
    feedbackMessage: String?,
    feedbackIsError: Boolean,
    configFeedbackMessage: String?,
    configFeedbackIsError: Boolean,
    showOpenTermuxHint: Boolean,
    appIdInput: String,
    onAppIdChange: (String) -> Unit,
    appSecretInput: String,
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
    val hasStoredSecret = nodeState.server.hasAppSecret || loadedConfig.hasAppSecret
    val isConfigReady = nodeState.reachable &&
        nodeState.server.configExists &&
        hasStoredSecret &&
        (!configLoadedOnce || loadedConfig.appId.isNotBlank())

    Column(
        modifier = Modifier
            .fillMaxSize()
            .verticalScroll(rememberScrollState())
            .padding(16.dp),
        verticalArrangement = Arrangement.spacedBy(14.dp),
    ) {
        // 1. Engine & Bot Status Card
        Card(
            colors = CardDefaults.cardColors(containerColor = GravBoxColors.Surface),
            border = BorderStroke(
                width = 1.dp,
                color = if (nodeState.reachable && nodeState.server.running) {
                    GravBoxColors.Success.copy(alpha = 0.7f)
                } else {
                    GravBoxColors.Outline
                },
            ),
            shape = RoundedCornerShape(16.dp),
        ) {
            Column(
                modifier = Modifier.padding(16.dp),
                verticalArrangement = Arrangement.spacedBy(10.dp),
            ) {
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.SpaceBetween,
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Row(
                        verticalAlignment = Alignment.CenterVertically,
                        modifier = Modifier.weight(1f),
                    ) {
                        Icon(
                            imageVector = Icons.Rounded.Dns,
                            contentDescription = null,
                            tint = GravBoxColors.Primary,
                            modifier = Modifier.size(22.dp),
                        )
                        Spacer(modifier = Modifier.width(8.dp))
                        Text(
                            text = tr.serverStatusTitle,
                            style = MaterialTheme.typography.titleMedium,
                            fontWeight = FontWeight.Bold,
                            color = GravBoxColors.TextPrimary,
                            maxLines = 1,
                            overflow = TextOverflow.Ellipsis,
                        )
                    }
                    TextButton(
                        onClick = onRefresh,
                        enabled = !isProbing && !isActionBusy,
                        contentPadding = PaddingValues(horizontal = 8.dp, vertical = 4.dp),
                    ) {
                        if (isProbing) {
                            CircularProgressIndicator(
                                modifier = Modifier.size(15.dp),
                                strokeWidth = 2.dp,
                                color = GravBoxColors.Primary,
                            )
                        } else {
                            Icon(
                                imageVector = Icons.Rounded.Refresh,
                                contentDescription = tr.refreshStatus,
                                modifier = Modifier.size(16.dp),
                            )
                        }
                        Spacer(modifier = Modifier.width(4.dp))
                        Text(
                            text = if (isProbing) tr.checkingStatus else tr.refreshStatus,
                            style = MaterialTheme.typography.labelMedium,
                            maxLines = 1,
                        )
                    }
                }

                Text(
                    text = tr.serverStatusSubtitle,
                    style = MaterialTheme.typography.bodySmall,
                    color = GravBoxColors.TextSecondary,
                )

                HorizontalDivider(color = GravBoxColors.Outline)

                ServerStatusRow(
                    label = tr.termuxLabel,
                    badgeText = if (termuxInstalled) tr.badgeInstalled else tr.badgeNotInstalled,
                    badgeColor = if (termuxInstalled) GravBoxColors.Success else GravBoxColors.Warning,
                )

                ServerStatusRow(
                    label = tr.localEngineLabel,
                    badgeText = if (nodeState.reachable) tr.badgeOnline else tr.badgeOffline,
                    badgeColor = if (nodeState.reachable) GravBoxColors.Success else GravBoxColors.Warning,
                )

                val (botBadgeText, botBadgeColor) = when {
                    !nodeState.reachable -> tr.badgeEngineOffline to GravBoxColors.TextSecondary
                    nodeState.server.running -> tr.botRunningBadge(nodeState.server.pid) to GravBoxColors.Success
                    else -> tr.badgeStopped to GravBoxColors.Warning
                }
                ServerStatusRow(
                    label = tr.localBotLabel,
                    badgeText = botBadgeText,
                    badgeColor = botBadgeColor,
                )

                if (nodeState.reachable) {
                    ServerStatusRow(
                        label = tr.configStatusLabel,
                        badgeText = if (isConfigReady) tr.badgeConfigReady else tr.badgeConfigNeeded,
                        badgeColor = if (isConfigReady) GravBoxColors.Success else GravBoxColors.Warning,
                    )

                    val uptime = nodeState.server.uptimeSecs
                    if (nodeState.server.running && uptime != null) {
                        Text(
                            text = tr.uptimeLabel(uptime),
                            style = MaterialTheme.typography.labelSmall,
                            fontFamily = FontFamily.Monospace,
                            color = GravBoxColors.TextSecondary,
                        )
                    }
                }

                HorizontalDivider(color = GravBoxColors.Outline)

                if (!nodeState.reachable) {
                    Button(
                        onClick = onLaunchEngine,
                        enabled = !isActionBusy,
                        modifier = Modifier.fillMaxWidth(),
                        shape = RoundedCornerShape(12.dp),
                        contentPadding = PaddingValues(horizontal = 12.dp, vertical = 12.dp),
                    ) {
                        Icon(Icons.Rounded.Terminal, contentDescription = null, modifier = Modifier.size(18.dp))
                        Spacer(modifier = Modifier.width(8.dp))
                        Text(
                            text = tr.launchTermuxEngine,
                            style = MaterialTheme.typography.labelLarge,
                            fontWeight = FontWeight.Bold,
                            maxLines = 1,
                            overflow = TextOverflow.Ellipsis,
                        )
                    }
                } else {
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.spacedBy(10.dp),
                    ) {
                        Button(
                            onClick = onStartBot,
                            enabled = !nodeState.server.running && !isActionBusy,
                            modifier = Modifier.weight(1.45f),
                            shape = RoundedCornerShape(12.dp),
                            colors = ButtonDefaults.buttonColors(
                                containerColor = GravBoxColors.Success,
                                contentColor = Color.White,
                            ),
                            contentPadding = PaddingValues(horizontal = 10.dp, vertical = 12.dp),
                        ) {
                            Icon(Icons.Rounded.PlayArrow, contentDescription = null, modifier = Modifier.size(18.dp))
                            Spacer(modifier = Modifier.width(4.dp))
                            Text(
                                text = tr.startLocalBot,
                                style = MaterialTheme.typography.labelLarge,
                                fontWeight = FontWeight.Bold,
                                maxLines = 1,
                                overflow = TextOverflow.Ellipsis,
                            )
                        }

                        OutlinedButton(
                            onClick = onStopBot,
                            enabled = nodeState.server.running && !isActionBusy,
                            modifier = Modifier.weight(1f),
                            shape = RoundedCornerShape(12.dp),
                            colors = ButtonDefaults.outlinedButtonColors(contentColor = GravBoxColors.Danger),
                            border = BorderStroke(
                                width = 1.dp,
                                color = if (nodeState.server.running) {
                                    GravBoxColors.Danger.copy(alpha = 0.7f)
                                } else {
                                    GravBoxColors.Outline
                                },
                            ),
                            contentPadding = PaddingValues(horizontal = 10.dp, vertical = 12.dp),
                        ) {
                            Icon(Icons.Rounded.StopCircle, contentDescription = null, modifier = Modifier.size(18.dp))
                            Spacer(modifier = Modifier.width(4.dp))
                            Text(
                                text = tr.stopLocalBot,
                                style = MaterialTheme.typography.labelLarge,
                                maxLines = 1,
                                overflow = TextOverflow.Ellipsis,
                            )
                        }
                    }
                }
            }
        }

        // Inline friendly feedback banner
        if (feedbackMessage != null) {
            val bannerColor = if (feedbackIsError) GravBoxColors.Danger else GravBoxColors.Primary
            Surface(
                color = bannerColor.copy(alpha = 0.14f),
                border = BorderStroke(1.dp, bannerColor.copy(alpha = 0.5f)),
                shape = RoundedCornerShape(12.dp),
            ) {
                Column(
                    modifier = Modifier
                        .fillMaxWidth()
                        .padding(12.dp),
                    verticalArrangement = Arrangement.spacedBy(8.dp),
                ) {
                    Row(verticalAlignment = Alignment.Top) {
                        Icon(
                            imageVector = if (feedbackIsError) Icons.Rounded.ErrorOutline else Icons.Rounded.Info,
                            contentDescription = null,
                            tint = bannerColor,
                            modifier = Modifier
                                .padding(top = 2.dp)
                                .size(18.dp),
                        )
                        Spacer(modifier = Modifier.width(8.dp))
                        Text(
                            text = feedbackMessage,
                            style = MaterialTheme.typography.bodySmall,
                            color = GravBoxColors.TextPrimary,
                            modifier = Modifier.weight(1f),
                        )
                    }
                    if (showOpenTermuxHint && termuxInstalled) {
                        OutlinedButton(
                            onClick = { LocalServerClient.openTermuxApp(context) },
                            modifier = Modifier.fillMaxWidth(),
                            shape = RoundedCornerShape(10.dp),
                        ) {
                            Icon(Icons.Rounded.OpenInNew, contentDescription = null, modifier = Modifier.size(16.dp))
                            Spacer(modifier = Modifier.width(6.dp))
                            Text(tr.openTermuxDirect)
                        }
                    }
                }
            }
        }

        // 2. 100% Native Feishu & Backend Config Form Card
        Card(
            colors = CardDefaults.cardColors(containerColor = GravBoxColors.Surface),
            border = BorderStroke(1.dp, GravBoxColors.Outline),
            shape = RoundedCornerShape(16.dp),
        ) {
            Column(
                modifier = Modifier.padding(16.dp),
                verticalArrangement = Arrangement.spacedBy(12.dp),
            ) {
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.SpaceBetween,
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Row(
                        verticalAlignment = Alignment.CenterVertically,
                        modifier = Modifier.weight(1f),
                    ) {
                        Text(
                            text = tr.configFormTitle,
                            style = MaterialTheme.typography.titleSmall,
                            fontWeight = FontWeight.Bold,
                            color = GravBoxColors.TextPrimary,
                            maxLines = 1,
                            overflow = TextOverflow.Ellipsis,
                        )
                        if (nodeState.reachable && configLoadedOnce) {
                            Spacer(modifier = Modifier.width(8.dp))
                            val syncColor = if (configDirty) GravBoxColors.Warning else GravBoxColors.Success
                            Surface(
                                color = syncColor.copy(alpha = 0.18f),
                                shape = RoundedCornerShape(999.dp),
                            ) {
                                Text(
                                    text = if (configDirty) tr.configUnsavedBadge else tr.configSyncedBadge,
                                    style = MaterialTheme.typography.labelSmall,
                                    color = syncColor,
                                    fontWeight = FontWeight.Bold,
                                    modifier = Modifier.padding(horizontal = 8.dp, vertical = 2.dp),
                                )
                            }
                        }
                    }
                    if (nodeState.reachable) {
                        TextButton(
                            onClick = onReloadConfig,
                            enabled = !isProbing && !isActionBusy,
                            contentPadding = PaddingValues(horizontal = 8.dp, vertical = 2.dp),
                        ) {
                            Text(
                                text = tr.configReloadAction,
                                style = MaterialTheme.typography.labelSmall,
                            )
                        }
                    }
                }

                if (!nodeState.reachable) {
                    Surface(
                        color = GravBoxColors.Warning.copy(alpha = 0.14f),
                        shape = RoundedCornerShape(10.dp),
                    ) {
                        Row(
                            modifier = Modifier
                                .fillMaxWidth()
                                .padding(10.dp),
                            verticalAlignment = Alignment.CenterVertically,
                        ) {
                            Icon(
                                imageVector = Icons.Rounded.Warning,
                                contentDescription = null,
                                tint = GravBoxColors.Warning,
                                modifier = Modifier.size(16.dp),
                            )
                            Spacer(modifier = Modifier.width(8.dp))
                            Text(
                                text = tr.configOfflineNotice,
                                style = MaterialTheme.typography.bodySmall,
                                color = GravBoxColors.Warning,
                            )
                        }
                    }
                }

                // Feishu App ID
                OutlinedTextField(
                    value = appIdInput,
                    onValueChange = onAppIdChange,
                    label = { Text(tr.feishuAppIdLabel) },
                    placeholder = { Text(tr.feishuAppIdPlaceholder) },
                    singleLine = true,
                    modifier = Modifier.fillMaxWidth(),
                )

                // Feishu App Secret (masked with visibility toggle)
                OutlinedTextField(
                    value = appSecretInput,
                    onValueChange = onAppSecretChange,
                    label = { Text(tr.feishuAppSecretLabel) },
                    placeholder = {
                        Text(
                            text = if (loadedConfig.hasAppSecret) {
                                tr.feishuAppSecretConfiguredPlaceholder
                            } else {
                                tr.feishuAppSecretEmptyPlaceholder
                            },
                            maxLines = 1,
                            overflow = TextOverflow.Ellipsis,
                        )
                    },
                    singleLine = true,
                    visualTransformation = if (secretVisible) {
                        VisualTransformation.None
                    } else {
                        PasswordVisualTransformation()
                    },
                    keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Password),
                    trailingIcon = {
                        IconButton(onClick = onToggleSecretVisible) {
                            Icon(
                                imageVector = if (secretVisible) {
                                    Icons.Rounded.VisibilityOff
                                } else {
                                    Icons.Rounded.Visibility
                                },
                                contentDescription = if (secretVisible) tr.hideSecretDesc else tr.showSecretDesc,
                                tint = GravBoxColors.TextSecondary,
                            )
                        }
                    },
                    supportingText = if (loadedConfig.hasAppSecret) {
                        {
                            Text(
                                text = tr.secretConfiguredHint,
                                color = GravBoxColors.Success,
                            )
                        }
                    } else {
                        null
                    },
                    modifier = Modifier.fillMaxWidth(),
                )

                // Optional Owner Open ID
                OutlinedTextField(
                    value = ownerIdsInput,
                    onValueChange = onOwnerIdsChange,
                    label = { Text(tr.ownerOpenIdsLabel) },
                    placeholder = { Text(tr.ownerOpenIdsPlaceholder) },
                    supportingText = {
                        Text(
                            text = tr.ownerOpenIdsHint,
                            color = GravBoxColors.TextSecondary,
                        )
                    },
                    singleLine = true,
                    modifier = Modifier.fillMaxWidth(),
                )

                // Backend Engine FilterChip 3x2 grid
                Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
                    Text(
                        text = tr.backendEngineLabel,
                        style = MaterialTheme.typography.labelMedium,
                        fontWeight = FontWeight.SemiBold,
                        color = GravBoxColors.TextSecondary,
                    )
                    LocalServerClient.VALID_BACKENDS.chunked(3).forEach { rowBackends ->
                        Row(
                            modifier = Modifier.fillMaxWidth(),
                            horizontalArrangement = Arrangement.spacedBy(8.dp),
                        ) {
                            rowBackends.forEach { backendKey ->
                                val selected = selectedBackend == backendKey
                                FilterChip(
                                    selected = selected,
                                    onClick = { onSelectBackend(backendKey) },
                                    modifier = Modifier.weight(1f),
                                    leadingIcon = if (selected) {
                                        {
                                            Icon(
                                                imageVector = Icons.Rounded.Check,
                                                contentDescription = null,
                                                modifier = Modifier.size(15.dp),
                                            )
                                        }
                                    } else {
                                        null
                                    },
                                    label = {
                                        Text(
                                            text = backendKey,
                                            fontFamily = FontFamily.Monospace,
                                            fontWeight = if (selected) FontWeight.Bold else FontWeight.Medium,
                                            style = MaterialTheme.typography.labelMedium,
                                            maxLines = 1,
                                            overflow = TextOverflow.Ellipsis,
                                        )
                                    },
                                    colors = FilterChipDefaults.filterChipColors(
                                        selectedContainerColor = GravBoxColors.Primary.copy(alpha = 0.22f),
                                        selectedLabelColor = GravBoxColors.Primary,
                                        selectedLeadingIconColor = GravBoxColors.Primary,
                                    ),
                                    border = FilterChipDefaults.filterChipBorder(
                                        enabled = true,
                                        selected = selected,
                                        borderColor = GravBoxColors.Outline,
                                        selectedBorderColor = GravBoxColors.Primary,
                                    ),
                                )
                            }
                        }
                    }
                }

                HorizontalDivider(color = GravBoxColors.Outline)

                // unified_brain switch
                ConfigSwitchRow(
                    title = tr.unifiedBrainTitle,
                    description = tr.unifiedBrainDesc,
                    checked = unifiedBrain,
                    onCheckedChange = onUnifiedBrainChange,
                )

                HorizontalDivider(color = GravBoxColors.Outline)

                // android_gateway switch
                ConfigSwitchRow(
                    title = tr.androidGatewayTitle,
                    description = tr.androidGatewayDesc,
                    checked = androidGatewayEnabled,
                    onCheckedChange = onAndroidGatewayChange,
                )

                HorizontalDivider(color = GravBoxColors.Outline)

                if (configFeedbackMessage != null) {
                    val cfgBannerColor = if (configFeedbackIsError) GravBoxColors.Danger else GravBoxColors.Success
                    Surface(
                        color = cfgBannerColor.copy(alpha = 0.14f),
                        border = BorderStroke(1.dp, cfgBannerColor.copy(alpha = 0.5f)),
                        shape = RoundedCornerShape(10.dp),
                    ) {
                        Row(
                            modifier = Modifier
                                .fillMaxWidth()
                                .padding(10.dp),
                            verticalAlignment = Alignment.Top,
                        ) {
                            Icon(
                                imageVector = if (configFeedbackIsError) Icons.Rounded.ErrorOutline else Icons.Rounded.Info,
                                contentDescription = null,
                                tint = cfgBannerColor,
                                modifier = Modifier
                                    .padding(top = 1.dp)
                                    .size(16.dp),
                            )
                            Spacer(modifier = Modifier.width(8.dp))
                            Text(
                                text = configFeedbackMessage,
                                style = MaterialTheme.typography.bodySmall,
                                color = GravBoxColors.TextPrimary,
                                modifier = Modifier.weight(1f),
                            )
                        }
                    }
                }

                // Save Config + Save & Start buttons
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.spacedBy(10.dp),
                ) {
                    OutlinedButton(
                        onClick = onSaveConfig,
                        enabled = nodeState.reachable && !isActionBusy,
                        modifier = Modifier.weight(1f),
                        shape = RoundedCornerShape(12.dp),
                        contentPadding = PaddingValues(horizontal = 10.dp, vertical = 12.dp),
                    ) {
                        Icon(Icons.Rounded.Save, contentDescription = null, modifier = Modifier.size(17.dp))
                        Spacer(modifier = Modifier.width(6.dp))
                        Text(
                            text = tr.saveConfigAction,
                            style = MaterialTheme.typography.labelLarge,
                            maxLines = 1,
                            overflow = TextOverflow.Ellipsis,
                        )
                    }

                    Button(
                        onClick = onSaveAndStart,
                        enabled = nodeState.reachable && !isActionBusy,
                        modifier = Modifier.weight(1.25f),
                        shape = RoundedCornerShape(12.dp),
                        colors = ButtonDefaults.buttonColors(
                            containerColor = GravBoxColors.Primary,
                            contentColor = GravBoxColors.OnPrimary,
                        ),
                        contentPadding = PaddingValues(horizontal = 10.dp, vertical = 12.dp),
                    ) {
                        Icon(Icons.Rounded.PlayArrow, contentDescription = null, modifier = Modifier.size(18.dp))
                        Spacer(modifier = Modifier.width(4.dp))
                        Text(
                            text = tr.saveAndStartAction,
                            style = MaterialTheme.typography.labelLarge,
                            fontWeight = FontWeight.Bold,
                            maxLines = 1,
                            overflow = TextOverflow.Ellipsis,
                        )
                    }
                }
            }
        }

        // 3. Compact Termux Helper Card
        Card(
            colors = CardDefaults.cardColors(containerColor = GravBoxColors.Surface),
            border = BorderStroke(1.dp, GravBoxColors.Outline),
            shape = RoundedCornerShape(16.dp),
        ) {
            Column(
                modifier = Modifier.padding(16.dp),
                verticalArrangement = Arrangement.spacedBy(10.dp),
            ) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Icon(
                        imageVector = Icons.Rounded.Terminal,
                        contentDescription = null,
                        tint = GravBoxColors.Primary,
                        modifier = Modifier.size(20.dp),
                    )
                    Spacer(modifier = Modifier.width(8.dp))
                    Text(
                        text = tr.termuxHelperTitle,
                        style = MaterialTheme.typography.titleSmall,
                        fontWeight = FontWeight.Bold,
                        color = GravBoxColors.TextPrimary,
                    )
                }

                if (termuxInstalled) {
                    Text(
                        text = tr.termuxHelperDescInstalled,
                        style = MaterialTheme.typography.bodySmall,
                        color = GravBoxColors.TextSecondary,
                    )
                    FilledTonalButton(
                        onClick = { LocalServerClient.openTermuxApp(context) },
                        modifier = Modifier.fillMaxWidth(),
                        shape = RoundedCornerShape(12.dp),
                    ) {
                        Icon(Icons.Rounded.OpenInNew, contentDescription = null, modifier = Modifier.size(18.dp))
                        Spacer(modifier = Modifier.width(8.dp))
                        Text(tr.openTermuxDirect, fontWeight = FontWeight.SemiBold)
                    }
                    if (!nodeState.reachable) {
                        Text(
                            text = tr.termuxExternalAppsHint,
                            style = MaterialTheme.typography.labelSmall,
                            color = GravBoxColors.TextSecondary,
                        )
                        CopyableCommandBox(
                            command = LocalServerClient.SETUP_EXTERNAL_APPS_CMD,
                            copyLabel = tr.copyAction,
                            onCopy = { onCopyCommand(LocalServerClient.SETUP_EXTERNAL_APPS_CMD) },
                        )
                    }
                } else {
                    Text(
                        text = tr.termuxHelperDescNotInstalled,
                        style = MaterialTheme.typography.bodySmall,
                        color = GravBoxColors.TextSecondary,
                    )
                    CopyableCommandBox(
                        command = LocalServerClient.SETUP_INSTALL_CMD,
                        copyLabel = tr.copyAction,
                        onCopy = { onCopyCommand(LocalServerClient.SETUP_INSTALL_CMD) },
                    )
                }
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
    onRefresh: () -> Unit,
    onCopyAll: () -> Unit,
) {
    val tr = LocalTr.current
    val listState = rememberLazyListState()

    LaunchedEffect(serverLogs.size) {
        if (serverLogs.isNotEmpty()) {
            listState.scrollToItem(serverLogs.lastIndex)
        }
    }

    Column(
        modifier = Modifier
            .fillMaxSize()
            .padding(16.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        // Header with bot badge & line count
        Row(
            modifier = Modifier.fillMaxWidth(),
            horizontalArrangement = Arrangement.SpaceBetween,
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Column(modifier = Modifier.weight(1f)) {
                Text(
                    text = tr.logsTitle,
                    style = MaterialTheme.typography.titleMedium,
                    fontWeight = FontWeight.Bold,
                    color = GravBoxColors.TextPrimary,
                )
                Text(
                    text = tr.logsCount(serverLogs.size),
                    style = MaterialTheme.typography.labelSmall,
                    fontFamily = FontFamily.Monospace,
                    color = GravBoxColors.TextSecondary,
                )
            }
            val (badgeText, badgeColor) = when {
                !nodeState.reachable -> tr.badgeEngineOffline to GravBoxColors.TextSecondary
                nodeState.server.running -> tr.botRunningBadge(nodeState.server.pid) to GravBoxColors.Success
                else -> tr.badgeStopped to GravBoxColors.Warning
            }
            StatusBadgeChip(text = badgeText, color = badgeColor)
        }

        // Action row: Refresh, Copy All Logs, Open Termux
        Row(
            modifier = Modifier.fillMaxWidth(),
            horizontalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            FilledTonalButton(
                onClick = onRefresh,
                enabled = !isRefreshing,
                modifier = Modifier.weight(1f),
                shape = RoundedCornerShape(10.dp),
                contentPadding = PaddingValues(horizontal = 8.dp, vertical = 10.dp),
            ) {
                if (isRefreshing) {
                    CircularProgressIndicator(
                        modifier = Modifier.size(15.dp),
                        strokeWidth = 2.dp,
                        color = GravBoxColors.Primary,
                    )
                } else {
                    Icon(Icons.Rounded.Refresh, contentDescription = null, modifier = Modifier.size(16.dp))
                }
                Spacer(modifier = Modifier.width(4.dp))
                Text(
                    text = tr.refreshStatus,
                    style = MaterialTheme.typography.labelMedium,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis,
                )
            }

            OutlinedButton(
                onClick = onCopyAll,
                enabled = serverLogs.isNotEmpty(),
                modifier = Modifier.weight(1.15f),
                shape = RoundedCornerShape(10.dp),
                contentPadding = PaddingValues(horizontal = 8.dp, vertical = 10.dp),
            ) {
                Icon(Icons.Rounded.ContentCopy, contentDescription = null, modifier = Modifier.size(15.dp))
                Spacer(modifier = Modifier.width(4.dp))
                Text(
                    text = tr.copyAllLogs,
                    style = MaterialTheme.typography.labelMedium,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis,
                )
            }

            OutlinedButton(
                onClick = { LocalServerClient.openTermuxApp(context) },
                enabled = termuxInstalled,
                modifier = Modifier.weight(1.1f),
                shape = RoundedCornerShape(10.dp),
                contentPadding = PaddingValues(horizontal = 8.dp, vertical = 10.dp),
            ) {
                Icon(Icons.Rounded.Terminal, contentDescription = null, modifier = Modifier.size(15.dp))
                Spacer(modifier = Modifier.width(4.dp))
                Text(
                    text = tr.openTermuxDirect,
                    style = MaterialTheme.typography.labelMedium,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis,
                )
            }
        }

        if (feedback != null) {
            Surface(
                color = GravBoxColors.Primary.copy(alpha = 0.14f),
                border = BorderStroke(1.dp, GravBoxColors.Primary.copy(alpha = 0.4f)),
                shape = RoundedCornerShape(10.dp),
            ) {
                Row(
                    modifier = Modifier
                        .fillMaxWidth()
                        .padding(horizontal = 12.dp, vertical = 8.dp),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Icon(
                        imageVector = Icons.Rounded.Info,
                        contentDescription = null,
                        tint = GravBoxColors.Primary,
                        modifier = Modifier.size(16.dp),
                    )
                    Spacer(modifier = Modifier.width(8.dp))
                    Text(
                        text = feedback,
                        style = MaterialTheme.typography.bodySmall,
                        color = GravBoxColors.TextPrimary,
                    )
                }
            }
        }

        // Native dark terminal-style log viewer
        Surface(
            color = TerminalBackground,
            border = BorderStroke(1.dp, GravBoxColors.Outline),
            shape = RoundedCornerShape(14.dp),
            modifier = Modifier
                .fillMaxWidth()
                .weight(1f),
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
                            style = MaterialTheme.typography.bodySmall,
                            fontFamily = FontFamily.Monospace,
                            color = GravBoxColors.TextSecondary,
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
                            style = MaterialTheme.typography.bodySmall,
                            fontFamily = FontFamily.Monospace,
                            color = GravBoxColors.TextSecondary,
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
                                        line.contains("CRITICAL", ignoreCase = true) -> GravBoxColors.Danger
                                    line.contains("WARN", ignoreCase = true) -> GravBoxColors.Warning
                                    line.startsWith("[mobile_node]") -> GravBoxColors.Primary
                                    else -> TerminalText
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

@Composable
private fun ConfigSwitchRow(
    title: String,
    description: String,
    checked: Boolean,
    onCheckedChange: (Boolean) -> Unit,
) {
    Row(
        modifier = Modifier.fillMaxWidth(),
        horizontalArrangement = Arrangement.SpaceBetween,
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Column(
            modifier = Modifier
                .weight(1f)
                .padding(end = 12.dp),
            verticalArrangement = Arrangement.spacedBy(2.dp),
        ) {
            Text(
                text = title,
                style = MaterialTheme.typography.bodyMedium,
                fontWeight = FontWeight.SemiBold,
                color = GravBoxColors.TextPrimary,
            )
            Text(
                text = description,
                style = MaterialTheme.typography.bodySmall,
                color = GravBoxColors.TextSecondary,
            )
        }
        Switch(
            checked = checked,
            onCheckedChange = onCheckedChange,
        )
    }
}

@Composable
private fun ServerStatusRow(
    label: String,
    badgeText: String,
    badgeColor: Color,
) {
    Row(
        modifier = Modifier.fillMaxWidth(),
        horizontalArrangement = Arrangement.SpaceBetween,
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Text(
            text = label,
            style = MaterialTheme.typography.bodySmall,
            color = GravBoxColors.TextPrimary,
            modifier = Modifier.weight(1f),
        )
        Spacer(modifier = Modifier.width(8.dp))
        StatusBadgeChip(text = badgeText, color = badgeColor)
    }
}

@Composable
private fun StatusBadgeChip(
    text: String,
    color: Color,
) {
    Surface(
        color = color.copy(alpha = 0.2f),
        shape = RoundedCornerShape(999.dp),
    ) {
        Row(
            modifier = Modifier.padding(horizontal = 10.dp, vertical = 4.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Box(
                modifier = Modifier
                    .size(6.dp)
                    .clip(CircleShape)
                    .background(color),
            )
            Spacer(modifier = Modifier.width(6.dp))
            Text(
                text = text,
                style = MaterialTheme.typography.labelSmall,
                fontWeight = FontWeight.Bold,
                color = color,
                maxLines = 1,
            )
        }
    }
}

@Composable
private fun CopyableCommandBox(
    command: String,
    copyLabel: String,
    onCopy: () -> Unit,
) {
    Surface(
        color = GravBoxColors.Background,
        border = BorderStroke(1.dp, GravBoxColors.Outline),
        shape = RoundedCornerShape(10.dp),
        modifier = Modifier.fillMaxWidth(),
    ) {
        Row(
            modifier = Modifier
                .fillMaxWidth()
                .padding(start = 10.dp, end = 4.dp, top = 6.dp, bottom = 6.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Text(
                text = command,
                style = MaterialTheme.typography.labelSmall,
                fontFamily = FontFamily.Monospace,
                color = GravBoxColors.TextPrimary,
                modifier = Modifier.weight(1f),
            )
            IconButton(onClick = onCopy) {
                Icon(
                    imageVector = Icons.Rounded.ContentCopy,
                    contentDescription = copyLabel,
                    tint = GravBoxColors.Primary,
                    modifier = Modifier.size(18.dp),
                )
            }
        }
    }
}

private fun copyTextToClipboard(context: Context, label: String, text: String) {
    val cm = context.getSystemService(Context.CLIPBOARD_SERVICE) as? ClipboardManager ?: return
    cm.setPrimaryClip(ClipData.newPlainText(label, text))
}
