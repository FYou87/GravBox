package com.gravbox.mobile.ui

import android.annotation.SuppressLint
import android.content.ClipData
import android.content.ClipboardManager
import android.content.Context
import android.graphics.Color as AndroidColor
import android.view.ViewGroup
import android.webkit.WebResourceError
import android.webkit.WebResourceRequest
import android.webkit.WebResourceResponse
import android.webkit.WebSettings
import android.webkit.WebView
import android.webkit.WebViewClient
import androidx.activity.compose.BackHandler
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
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.CheckCircle
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material.icons.rounded.ContentCopy
import androidx.compose.material.icons.rounded.Dns
import androidx.compose.material.icons.rounded.ErrorOutline
import androidx.compose.material.icons.rounded.Info
import androidx.compose.material.icons.rounded.OpenInNew
import androidx.compose.material.icons.rounded.PlayArrow
import androidx.compose.material.icons.rounded.Refresh
import androidx.compose.material.icons.rounded.StopCircle
import androidx.compose.material.icons.rounded.Terminal
import androidx.compose.material.icons.rounded.Warning
import androidx.compose.material.icons.rounded.Web
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.FilledTonalButton
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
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
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.viewinterop.AndroidView
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleEventObserver
import androidx.lifecycle.compose.LocalLifecycleOwner
import com.gravbox.mobile.data.AuditStatus
import com.gravbox.mobile.data.LocalNodeState
import com.gravbox.mobile.data.LocalServerClient
import com.gravbox.mobile.data.TermuxLaunchResult
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import java.io.ByteArrayInputStream

@Composable
internal fun ServerTab(
    context: Context,
    onAudit: (action: String, summary: String, status: AuditStatus, code: Int, detail: String) -> Unit,
) {
    val tr = LocalTr.current
    val scope = rememberCoroutineScope()
    val lifecycleOwner = LocalLifecycleOwner.current

    var termuxInstalled by remember {
        mutableStateOf(LocalServerClient.isPackageInstalled(context, LocalServerClient.TERMUX_PACKAGE))
    }
    var termuxApiInstalled by remember {
        mutableStateOf(LocalServerClient.isPackageInstalled(context, LocalServerClient.TERMUX_API_PACKAGE))
    }
    var nodeState by remember { mutableStateOf(LocalNodeState()) }
    var serverLogs by remember { mutableStateOf<List<String>>(emptyList()) }
    var isProbing by remember { mutableStateOf(false) }
    var isActionBusy by remember { mutableStateOf(false) }

    var feedbackMessage by remember { mutableStateOf<String?>(null) }
    var feedbackIsError by remember { mutableStateOf(false) }
    var showOpenTermuxFallback by remember { mutableStateOf(false) }

    var showEmbeddedConsole by rememberSaveable { mutableStateOf(false) }
    var showLogsPanel by rememberSaveable { mutableStateOf(false) }

    val refreshStatus: suspend (Boolean) -> LocalNodeState = { forceEnv ->
        termuxInstalled = LocalServerClient.isPackageInstalled(context, LocalServerClient.TERMUX_PACKAGE)
        termuxApiInstalled = LocalServerClient.isPackageInstalled(context, LocalServerClient.TERMUX_API_PACKAGE)
        isProbing = true
        val state = LocalServerClient.fetchState(refreshEnv = forceEnv)
        nodeState = state
        if (state.reachable) {
            if (state.recentLogs.isNotEmpty()) {
                serverLogs = state.recentLogs
            } else {
                val logsRes = LocalServerClient.fetchLogs(limit = 40)
                if (logsRes.ok) {
                    serverLogs = logsRes.logs
                }
            }
        } else {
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
                showOpenTermuxFallback = true
                onAudit("launch_termux_node", "RUN_COMMAND sent", AuditStatus.INFO, 200, "")
                scope.launch {
                    delay(2500L)
                    val first = refreshStatus(false)
                    if (!first.reachable) {
                        delay(3500L)
                        refreshStatus(false)
                    }
                }
            }

            is TermuxLaunchResult.NotInstalled -> {
                feedbackMessage = tr.launchNotInstalledHint
                feedbackIsError = true
                showOpenTermuxFallback = false
                onAudit("launch_termux_node", "termux not installed", AuditStatus.FAILED, 404, "")
            }

            is TermuxLaunchResult.PermissionDenied -> {
                feedbackMessage = tr.launchPermDeniedHint
                feedbackIsError = true
                showOpenTermuxFallback = true
                onAudit("launch_termux_node", "RUN_COMMAND denied", AuditStatus.BLOCKED, 403, result.detail)
            }

            is TermuxLaunchResult.Failed -> {
                feedbackMessage = tr.launchFailedHint(result.detail)
                feedbackIsError = true
                showOpenTermuxFallback = true
                onAudit("launch_termux_node", "RUN_COMMAND failed", AuditStatus.FAILED, 500, result.detail)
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
            showOpenTermuxFallback = true
            onAudit("launch_termux_node", "RUN_COMMAND permission denied", AuditStatus.BLOCKED, 403, "")
        }
    }

    LaunchedEffect(Unit) {
        refreshStatus(false)
    }

    DisposableEffect(lifecycleOwner) {
        val observer = LifecycleEventObserver { _, event ->
            if (event == Lifecycle.Event.ON_RESUME) {
                scope.launch { refreshStatus(false) }
            }
        }
        lifecycleOwner.lifecycle.addObserver(observer)
        onDispose { lifecycleOwner.lifecycle.removeObserver(observer) }
    }

    if (showEmbeddedConsole) {
        EmbeddedConsolePanel(
            baseUrl = LocalServerClient.BASE_URL,
            onClose = {
                showEmbeddedConsole = false
                scope.launch { refreshStatus(false) }
            },
            onOpenInBrowser = {
                LocalServerClient.openLocalConsoleInBrowser(context)
            },
        )
    } else {
        Column(
            modifier = Modifier
                .fillMaxSize()
                .verticalScroll(rememberScrollState())
                .padding(16.dp),
            verticalArrangement = Arrangement.spacedBy(14.dp),
        ) {
        // 1. Status Card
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
                        )
                    }
                    IconButton(
                        onClick = { scope.launch { refreshStatus(true) } },
                        enabled = !isProbing,
                    ) {
                        if (isProbing) {
                            CircularProgressIndicator(
                                modifier = Modifier.size(18.dp),
                                strokeWidth = 2.dp,
                                color = GravBoxColors.Primary,
                            )
                        } else {
                            Icon(
                                imageVector = Icons.Rounded.Refresh,
                                contentDescription = tr.refreshStatus,
                                tint = GravBoxColors.Primary,
                            )
                        }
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
                    label = tr.termuxApiLabel,
                    badgeText = if (termuxApiInstalled) tr.badgeInstalled else tr.badgeNotInstalled,
                    badgeColor = if (termuxApiInstalled) GravBoxColors.Success else GravBoxColors.Warning,
                )

                ServerStatusRow(
                    label = tr.localPwaLabel,
                    badgeText = if (nodeState.reachable) tr.badgeOnline else tr.badgeOffline,
                    badgeColor = if (nodeState.reachable) GravBoxColors.Success else GravBoxColors.TextSecondary,
                )

                val (botBadgeText, botBadgeColor) = when {
                    !nodeState.reachable -> tr.badgeNodeOffline to GravBoxColors.TextSecondary
                    nodeState.server.running -> tr.botRunningBadge(nodeState.server.pid) to GravBoxColors.Success
                    else -> tr.badgeStopped to GravBoxColors.Warning
                }
                ServerStatusRow(
                    label = tr.localBotLabel,
                    badgeText = botBadgeText,
                    badgeColor = botBadgeColor,
                )

                if (nodeState.reachable) {
                    val uptime = nodeState.server.uptimeSecs
                    if (nodeState.server.running && uptime != null) {
                        Text(
                            text = tr.uptimeLabel(uptime),
                            style = MaterialTheme.typography.labelSmall,
                            fontFamily = FontFamily.Monospace,
                            color = GravBoxColors.TextSecondary,
                        )
                    }

                    if (!nodeState.server.configExists) {
                        Surface(
                            color = GravBoxColors.Warning.copy(alpha = 0.16f),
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
                                    text = tr.configMissingHint,
                                    style = MaterialTheme.typography.bodySmall,
                                    color = GravBoxColors.Warning,
                                )
                            }
                        }
                    }

                    HorizontalDivider(color = GravBoxColors.Outline)

                    Text(
                        text = tr.nodeModeLabel,
                        style = MaterialTheme.typography.labelMedium,
                        fontWeight = FontWeight.SemiBold,
                        color = GravBoxColors.TextSecondary,
                    )

                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.spacedBy(8.dp),
                    ) {
                        val modes = listOf(
                            "server" to tr.modeServer,
                            "dual" to tr.modeDual,
                            "peripheral" to tr.modePeripheral,
                        )
                        modes.forEach { (modeKey, modeLabel) ->
                            val selected = nodeState.mode == modeKey
                            ModeChipButton(
                                text = modeLabel,
                                selected = selected,
                                enabled = !isActionBusy,
                                modifier = Modifier.weight(1f),
                                onClick = {
                                    if (!selected) {
                                        scope.launch {
                                            isActionBusy = true
                                            val res = LocalServerClient.setMode(modeKey)
                                            if (res.ok) {
                                                feedbackMessage = tr.modeSwitchedHint(modeLabel)
                                                feedbackIsError = false
                                                showOpenTermuxFallback = false
                                                onAudit("local_server_mode", "mode=$modeKey", AuditStatus.INFO, 200, "")
                                            } else {
                                                feedbackMessage = tr.actionErrorHint(res.message)
                                                feedbackIsError = true
                                                onAudit("local_server_mode", "mode=$modeKey", AuditStatus.FAILED, 400, res.message)
                                            }
                                            refreshStatus(false)
                                            isActionBusy = false
                                        }
                                    }
                                },
                            )
                        }
                    }
                }
            }
        }

        // Inline feedback banner (launch hints, permission errors, action results)
        val bannerText = feedbackMessage
        if (bannerText != null) {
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
                            text = bannerText,
                            style = MaterialTheme.typography.bodySmall,
                            color = GravBoxColors.TextPrimary,
                            modifier = Modifier.weight(1f),
                        )
                    }
                    if (showOpenTermuxFallback && termuxInstalled) {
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

        // 2. Quick Controls Card
        Card(
            colors = CardDefaults.cardColors(containerColor = GravBoxColors.Surface),
            border = BorderStroke(1.dp, GravBoxColors.Outline),
            shape = RoundedCornerShape(16.dp),
        ) {
            Column(
                modifier = Modifier.padding(16.dp),
                verticalArrangement = Arrangement.spacedBy(10.dp),
            ) {
                Text(
                    text = tr.quickControlsTitle,
                    style = MaterialTheme.typography.titleSmall,
                    fontWeight = FontWeight.Bold,
                    color = GravBoxColors.TextPrimary,
                )

                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                ) {
                    Button(
                        onClick = {
                            if (!termuxInstalled) {
                                feedbackMessage = tr.launchNotInstalledHint
                                feedbackIsError = true
                                showOpenTermuxFallback = false
                            } else if (!LocalServerClient.hasTermuxRunCommandPermission(context)) {
                                runCommandPermLauncher.launch(LocalServerClient.TERMUX_RUN_COMMAND_PERMISSION)
                            } else {
                                performTermuxLaunch()
                            }
                        },
                        enabled = !isActionBusy,
                        modifier = Modifier.weight(1.45f),
                        shape = RoundedCornerShape(12.dp),
                        contentPadding = PaddingValues(horizontal = 10.dp, vertical = 12.dp),
                    ) {
                        Icon(Icons.Rounded.Terminal, contentDescription = null, modifier = Modifier.size(18.dp))
                        Spacer(modifier = Modifier.width(6.dp))
                        Text(
                            text = tr.launchTermuxNode,
                            style = MaterialTheme.typography.labelLarge,
                            fontWeight = FontWeight.Bold,
                            maxLines = 1,
                            overflow = TextOverflow.Ellipsis,
                        )
                    }

                    OutlinedButton(
                        onClick = { scope.launch { refreshStatus(true) } },
                        enabled = !isProbing && !isActionBusy,
                        modifier = Modifier.weight(1f),
                        shape = RoundedCornerShape(12.dp),
                        contentPadding = PaddingValues(horizontal = 10.dp, vertical = 12.dp),
                    ) {
                        Icon(Icons.Rounded.Refresh, contentDescription = null, modifier = Modifier.size(18.dp))
                        Spacer(modifier = Modifier.width(6.dp))
                        Text(
                            text = if (isProbing) tr.checkingStatus else tr.refreshStatus,
                            style = MaterialTheme.typography.labelLarge,
                            maxLines = 1,
                            overflow = TextOverflow.Ellipsis,
                        )
                    }
                }

                if (nodeState.reachable) {
                    HorizontalDivider(color = GravBoxColors.Outline)

                    Text(
                        text = tr.localBotControlsTitle,
                        style = MaterialTheme.typography.labelMedium,
                        fontWeight = FontWeight.SemiBold,
                        color = GravBoxColors.TextSecondary,
                    )

                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.spacedBy(8.dp),
                    ) {
                        Button(
                            onClick = {
                                scope.launch {
                                    isActionBusy = true
                                    val res = LocalServerClient.startServer()
                                    if (res.ok) {
                                        feedbackMessage = if (res.message == "already_running") {
                                            tr.botAlreadyRunningHint
                                        } else {
                                            tr.botStartedHint
                                        }
                                        feedbackIsError = false
                                        showOpenTermuxFallback = false
                                        onAudit("local_server_start", res.message, AuditStatus.ALLOWED, 200, "")
                                    } else {
                                        feedbackMessage = tr.actionErrorHint(res.message)
                                        feedbackIsError = true
                                        onAudit("local_server_start", "failed", AuditStatus.FAILED, 400, res.message)
                                    }
                                    refreshStatus(false)
                                    isActionBusy = false
                                }
                            },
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
                            onClick = {
                                scope.launch {
                                    isActionBusy = true
                                    val res = LocalServerClient.stopServer()
                                    if (res.ok) {
                                        feedbackMessage = tr.botStoppedHint
                                        feedbackIsError = false
                                        showOpenTermuxFallback = false
                                        onAudit("local_server_stop", "stopped", AuditStatus.ALLOWED, 200, "")
                                    } else {
                                        feedbackMessage = tr.actionErrorHint(res.message)
                                        feedbackIsError = true
                                        onAudit("local_server_stop", "failed", AuditStatus.FAILED, 400, res.message)
                                    }
                                    refreshStatus(false)
                                    isActionBusy = false
                                }
                            },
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

                    FilledTonalButton(
                        onClick = { showEmbeddedConsole = true },
                        modifier = Modifier.fillMaxWidth(),
                        shape = RoundedCornerShape(12.dp),
                    ) {
                        Icon(Icons.Rounded.Web, contentDescription = null, modifier = Modifier.size(18.dp))
                        Spacer(modifier = Modifier.width(8.dp))
                        Text(
                            text = tr.openEmbeddedConsole,
                            fontWeight = FontWeight.SemiBold,
                            maxLines = 1,
                            overflow = TextOverflow.Ellipsis,
                        )
                    }

                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.spacedBy(8.dp),
                    ) {
                        OutlinedButton(
                            onClick = { LocalServerClient.openLocalConsoleInBrowser(context) },
                            modifier = Modifier.weight(1f),
                            shape = RoundedCornerShape(12.dp),
                            contentPadding = PaddingValues(horizontal = 10.dp, vertical = 10.dp),
                        ) {
                            Icon(Icons.Rounded.OpenInNew, contentDescription = null, modifier = Modifier.size(16.dp))
                            Spacer(modifier = Modifier.width(6.dp))
                            Text(
                                text = tr.openInBrowser,
                                style = MaterialTheme.typography.labelMedium,
                                maxLines = 1,
                                overflow = TextOverflow.Ellipsis,
                            )
                        }
                        if (termuxInstalled) {
                            OutlinedButton(
                                onClick = { LocalServerClient.openTermuxApp(context) },
                                modifier = Modifier.weight(1f),
                                shape = RoundedCornerShape(12.dp),
                                contentPadding = PaddingValues(horizontal = 10.dp, vertical = 10.dp),
                            ) {
                                Icon(Icons.Rounded.Terminal, contentDescription = null, modifier = Modifier.size(16.dp))
                                Spacer(modifier = Modifier.width(6.dp))
                                Text(
                                    text = tr.openTermuxDirect,
                                    style = MaterialTheme.typography.labelMedium,
                                    maxLines = 1,
                                    overflow = TextOverflow.Ellipsis,
                                )
                            }
                        }
                    }
                } else if (termuxInstalled) {
                    FilledTonalButton(
                        onClick = { LocalServerClient.openTermuxApp(context) },
                        modifier = Modifier.fillMaxWidth(),
                        shape = RoundedCornerShape(12.dp),
                    ) {
                        Icon(Icons.Rounded.OpenInNew, contentDescription = null, modifier = Modifier.size(18.dp))
                        Spacer(modifier = Modifier.width(8.dp))
                        Text(tr.openTermuxDirect)
                    }
                }
            }
        }

        // 3. Recent Local Bot Logs Card (when node is reachable)
        if (nodeState.reachable) {
            Card(
                colors = CardDefaults.cardColors(containerColor = GravBoxColors.Surface),
                border = BorderStroke(1.dp, GravBoxColors.Outline),
                shape = RoundedCornerShape(16.dp),
            ) {
                Column(
                    modifier = Modifier.padding(16.dp),
                    verticalArrangement = Arrangement.spacedBy(8.dp),
                ) {
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.SpaceBetween,
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        Text(
                            text = "${tr.recentLogsTitle} (${serverLogs.size})",
                            style = MaterialTheme.typography.titleSmall,
                            fontWeight = FontWeight.Bold,
                            color = GravBoxColors.TextPrimary,
                        )
                        TextButton(
                            onClick = {
                                showLogsPanel = !showLogsPanel
                                if (showLogsPanel) {
                                    scope.launch {
                                        val res = LocalServerClient.fetchLogs(limit = 60)
                                        if (res.ok) serverLogs = res.logs
                                    }
                                }
                            },
                        ) {
                            Text(if (showLogsPanel) tr.hideLogs else tr.showLogs)
                        }
                    }

                    if (showLogsPanel) {
                        Surface(
                            color = GravBoxColors.Background,
                            border = BorderStroke(1.dp, GravBoxColors.Outline),
                            shape = RoundedCornerShape(10.dp),
                            modifier = Modifier.fillMaxWidth(),
                        ) {
                            Text(
                                text = if (serverLogs.isEmpty()) {
                                    tr.noLogsYet
                                } else {
                                    serverLogs.takeLast(25).joinToString("\n")
                                },
                                style = MaterialTheme.typography.labelSmall,
                                fontFamily = FontFamily.Monospace,
                                color = GravBoxColors.TextSecondary,
                                modifier = Modifier.padding(10.dp),
                            )
                        }
                    }
                }
            }
        }

        // 4. Setup Card (shown when Termux is not installed or local node is offline)
        if (!termuxInstalled || !nodeState.reachable) {
            Card(
                colors = CardDefaults.cardColors(containerColor = GravBoxColors.Surface),
                border = BorderStroke(1.dp, GravBoxColors.Outline),
                shape = RoundedCornerShape(16.dp),
            ) {
                Column(
                    modifier = Modifier.padding(16.dp),
                    verticalArrangement = Arrangement.spacedBy(10.dp),
                ) {
                    Text(
                        text = tr.setupGuideTitle,
                        style = MaterialTheme.typography.titleSmall,
                        fontWeight = FontWeight.Bold,
                        color = GravBoxColors.TextPrimary,
                    )
                    Text(
                        text = tr.setupStep1,
                        style = MaterialTheme.typography.bodySmall,
                        color = GravBoxColors.TextSecondary,
                    )
                    Text(
                        text = tr.setupStep2,
                        style = MaterialTheme.typography.bodySmall,
                        color = GravBoxColors.TextSecondary,
                    )
                    CopyableCommandBox(
                        command = LocalServerClient.SETUP_INSTALL_CMD,
                        copyLabel = tr.copyAction,
                        onCopy = {
                            copyCommandToClipboard(context, LocalServerClient.SETUP_INSTALL_CMD)
                            feedbackMessage = tr.copiedToClipboardHint
                            feedbackIsError = false
                            showOpenTermuxFallback = termuxInstalled
                        },
                    )
                    Text(
                        text = tr.setupStep3,
                        style = MaterialTheme.typography.bodySmall,
                        color = GravBoxColors.TextSecondary,
                    )
                    CopyableCommandBox(
                        command = LocalServerClient.SETUP_EXTERNAL_APPS_CMD,
                        copyLabel = tr.copyAction,
                        onCopy = {
                            copyCommandToClipboard(context, LocalServerClient.SETUP_EXTERNAL_APPS_CMD)
                            feedbackMessage = tr.copiedToClipboardHint
                            feedbackIsError = false
                            showOpenTermuxFallback = termuxInstalled
                        },
                    )
                    Text(
                        text = tr.setupStep4,
                        style = MaterialTheme.typography.bodySmall,
                        color = GravBoxColors.TextSecondary,
                    )
                }
            }
        }
        }
    }
}

@SuppressLint("SetJavaScriptEnabled")
@Composable
private fun EmbeddedConsolePanel(
    baseUrl: String,
    onClose: () -> Unit,
    onOpenInBrowser: () -> Unit,
) {
    val tr = LocalTr.current
    var webViewRef by remember { mutableStateOf<WebView?>(null) }
    var blockedExternal by remember { mutableStateOf(false) }
    var hasLoadError by remember { mutableStateOf(false) }

    BackHandler(enabled = true) {
        val currentWebView = webViewRef
        if (currentWebView != null && currentWebView.canGoBack()) {
            currentWebView.goBack()
        } else {
            onClose()
        }
    }

    DisposableEffect(Unit) {
        onDispose {
            webViewRef?.apply {
                stopLoading()
                destroy()
            }
            webViewRef = null
        }
    }

    Column(modifier = Modifier.fillMaxSize()) {
        Surface(color = GravBoxColors.Surface) {
            Row(
                modifier = Modifier
                    .fillMaxWidth()
                    .padding(horizontal = 12.dp, vertical = 6.dp),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.SpaceBetween,
            ) {
                Row(
                    verticalAlignment = Alignment.CenterVertically,
                    modifier = Modifier.weight(1f),
                ) {
                    Box(
                        modifier = Modifier
                            .size(8.dp)
                            .clip(CircleShape)
                            .background(GravBoxColors.Success),
                    )
                    Spacer(modifier = Modifier.width(8.dp))
                    Column {
                        Text(
                            text = tr.embeddedConsoleTitle,
                            style = MaterialTheme.typography.labelLarge,
                            fontWeight = FontWeight.Bold,
                            color = GravBoxColors.TextPrimary,
                            maxLines = 1,
                            overflow = TextOverflow.Ellipsis,
                        )
                        Text(
                            text = baseUrl,
                            style = MaterialTheme.typography.labelSmall,
                            fontFamily = FontFamily.Monospace,
                            color = GravBoxColors.TextSecondary,
                            maxLines = 1,
                            overflow = TextOverflow.Ellipsis,
                        )
                    }
                }

                Row(verticalAlignment = Alignment.CenterVertically) {
                    IconButton(
                        onClick = {
                            blockedExternal = false
                            hasLoadError = false
                            webViewRef?.reload()
                        },
                    ) {
                        Icon(
                            imageVector = Icons.Rounded.Refresh,
                            contentDescription = tr.reloadConsole,
                            tint = GravBoxColors.Primary,
                            modifier = Modifier.size(20.dp),
                        )
                    }
                    IconButton(onClick = onOpenInBrowser) {
                        Icon(
                            imageVector = Icons.Rounded.OpenInNew,
                            contentDescription = tr.openInBrowser,
                            tint = GravBoxColors.TextSecondary,
                            modifier = Modifier.size(20.dp),
                        )
                    }
                    TextButton(onClick = onClose) {
                        Icon(
                            imageVector = Icons.Rounded.Close,
                            contentDescription = null,
                            modifier = Modifier.size(16.dp),
                        )
                        Spacer(modifier = Modifier.width(4.dp))
                        Text(tr.closeEmbeddedConsole)
                    }
                }
            }
        }
        HorizontalDivider(color = GravBoxColors.Outline)

        if (blockedExternal || hasLoadError) {
            Surface(
                color = GravBoxColors.Warning.copy(alpha = 0.16f),
                modifier = Modifier.fillMaxWidth(),
            ) {
                Row(
                    modifier = Modifier
                        .fillMaxWidth()
                        .padding(horizontal = 12.dp, vertical = 8.dp),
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
                        text = if (blockedExternal) tr.blockedExternalUrlHint else tr.webViewLoadErrorHint,
                        style = MaterialTheme.typography.labelSmall,
                        color = GravBoxColors.Warning,
                    )
                }
            }
        }

        AndroidView(
            modifier = Modifier
                .fillMaxWidth()
                .weight(1f),
            factory = { ctx ->
                WebView(ctx).apply {
                    layoutParams = ViewGroup.LayoutParams(
                        ViewGroup.LayoutParams.MATCH_PARENT,
                        ViewGroup.LayoutParams.MATCH_PARENT,
                    )
                    setBackgroundColor(AndroidColor.parseColor("#0B1020"))
                    settings.apply {
                        javaScriptEnabled = true
                        domStorageEnabled = true
                        allowFileAccess = false
                        allowContentAccess = false
                        setSupportMultipleWindows(false)
                        mixedContentMode = WebSettings.MIXED_CONTENT_NEVER_ALLOW
                        builtInZoomControls = false
                    }
                    webViewClient = object : WebViewClient() {
                        override fun shouldOverrideUrlLoading(
                            view: WebView?,
                            request: WebResourceRequest?,
                        ): Boolean {
                            val targetUrl = request?.url?.toString()
                            if (LocalServerClient.isAllowedLocalConsoleUrl(targetUrl)) {
                                blockedExternal = false
                                return false
                            }
                            blockedExternal = true
                            return true
                        }

                        override fun shouldInterceptRequest(
                            view: WebView?,
                            request: WebResourceRequest?,
                        ): WebResourceResponse? {
                            val reqUrl = request?.url?.toString().orEmpty()
                            val isHttp = reqUrl.startsWith("http://", ignoreCase = true) ||
                                reqUrl.startsWith("https://", ignoreCase = true)
                            if (isHttp && !LocalServerClient.isAllowedLocalConsoleUrl(reqUrl)) {
                                return WebResourceResponse(
                                    "text/plain",
                                    "utf-8",
                                    403,
                                    "Blocked",
                                    emptyMap(),
                                    ByteArrayInputStream(ByteArray(0)),
                                )
                            }
                            return super.shouldInterceptRequest(view, request)
                        }

                        override fun onPageFinished(view: WebView?, url: String?) {
                            super.onPageFinished(view, url)
                            if (LocalServerClient.isAllowedLocalConsoleUrl(url)) {
                                hasLoadError = false
                            }
                        }

                        override fun onReceivedError(
                            view: WebView?,
                            request: WebResourceRequest?,
                            error: WebResourceError?,
                        ) {
                            super.onReceivedError(view, request, error)
                            if (request?.isForMainFrame == true) {
                                hasLoadError = true
                            }
                        }
                    }
                    if (LocalServerClient.isAllowedLocalConsoleUrl(baseUrl)) {
                        loadUrl(baseUrl)
                    }
                    webViewRef = this
                }
            },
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
        Surface(
            color = badgeColor.copy(alpha = 0.2f),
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
                        .background(badgeColor),
                )
                Spacer(modifier = Modifier.width(6.dp))
                Text(
                    text = badgeText,
                    style = MaterialTheme.typography.labelSmall,
                    fontWeight = FontWeight.Bold,
                    color = badgeColor,
                    maxLines = 1,
                )
            }
        }
    }
}

@Composable
private fun ModeChipButton(
    text: String,
    selected: Boolean,
    enabled: Boolean,
    modifier: Modifier = Modifier,
    onClick: () -> Unit,
) {
    if (selected) {
        Button(
            onClick = onClick,
            enabled = enabled,
            modifier = modifier,
            shape = RoundedCornerShape(10.dp),
            contentPadding = PaddingValues(horizontal = 6.dp, vertical = 8.dp),
        ) {
            Icon(Icons.Rounded.CheckCircle, contentDescription = null, modifier = Modifier.size(14.dp))
            Spacer(modifier = Modifier.width(4.dp))
            Text(
                text = text,
                style = MaterialTheme.typography.labelSmall,
                fontWeight = FontWeight.Bold,
                maxLines = 1,
                overflow = TextOverflow.Ellipsis,
            )
        }
    } else {
        OutlinedButton(
            onClick = onClick,
            enabled = enabled,
            modifier = modifier,
            shape = RoundedCornerShape(10.dp),
            contentPadding = PaddingValues(horizontal = 6.dp, vertical = 8.dp),
        ) {
            Text(
                text = text,
                style = MaterialTheme.typography.labelSmall,
                maxLines = 1,
                overflow = TextOverflow.Ellipsis,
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

private fun copyCommandToClipboard(context: Context, text: String) {
    val cm = context.getSystemService(Context.CLIPBOARD_SERVICE) as? ClipboardManager ?: return
    cm.setPrimaryClip(ClipData.newPlainText("GravBox Termux Command", text))
}
