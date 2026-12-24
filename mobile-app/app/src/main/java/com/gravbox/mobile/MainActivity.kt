package com.gravbox.mobile

import android.Manifest
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.provider.Settings
import androidx.activity.ComponentActivity
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.compose.setContent
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.AccessibilityNew
import androidx.compose.material.icons.rounded.CheckCircle
import androidx.compose.material.icons.rounded.DeleteOutline
import androidx.compose.material.icons.rounded.Dns
import androidx.compose.material.icons.rounded.ErrorOutline
import androidx.compose.material.icons.rounded.History
import androidx.compose.material.icons.rounded.Info
import androidx.compose.material.icons.rounded.Link
import androidx.compose.material.icons.rounded.LinkOff
import androidx.compose.material.icons.rounded.Notifications
import androidx.compose.material.icons.rounded.OpenInNew
import androidx.compose.material.icons.rounded.PhoneAndroid
import androidx.compose.material.icons.rounded.PlayArrow
import androidx.compose.material.icons.rounded.Security
import androidx.compose.material.icons.rounded.StopCircle
import androidx.compose.material.icons.rounded.Terminal
import androidx.compose.material.icons.rounded.Translate
import androidx.compose.material.icons.rounded.Tune
import androidx.compose.material.icons.rounded.Warning
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.FilledTonalButton
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.NavigationBar
import androidx.compose.material3.NavigationBarItem
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Surface
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TopAppBar
import androidx.compose.material3.TopAppBarDefaults
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.core.content.ContextCompat
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleEventObserver
import androidx.lifecycle.compose.LocalLifecycleOwner
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import com.gravbox.mobile.data.AuditEntry
import com.gravbox.mobile.data.AuditStatus
import com.gravbox.mobile.data.LocalNodeState
import com.gravbox.mobile.data.LocalServerClient
import com.gravbox.mobile.data.NodeConfig
import com.gravbox.mobile.protocol.GravBoxProtocol
import com.gravbox.mobile.service.ConnectionState
import com.gravbox.mobile.service.GravBoxAccessibilityService
import com.gravbox.mobile.service.GravBoxNodeService
import com.gravbox.mobile.service.GravBoxNotificationService
import com.gravbox.mobile.service.NodeRuntimeStatus
import com.gravbox.mobile.ui.GravBoxColors
import com.gravbox.mobile.ui.GravBoxTheme
import com.gravbox.mobile.ui.LocalTr
import com.gravbox.mobile.ui.PhoneServerScreen
import com.gravbox.mobile.ui.PhoneServerSubTab
import com.gravbox.mobile.ui.Tr
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

class MainActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        if (GravBoxApp.instance.configStore.current.isPaired) {
            GravBoxNodeService.startConnect(this)
        }
        setContent {
            GravBoxTheme {
                GravBoxMainScreen()
            }
        }
    }
}

private enum class AppMode {
    PERIPHERAL,
    PHONE_SERVER,
}

private enum class PeripheralSubTab(val icon: ImageVector) {
    CONNECT(Icons.Rounded.Link),
    PERMS(Icons.Rounded.Security),
    AUDIT(Icons.Rounded.History),
}

private fun PeripheralSubTab.label(tr: Tr): String = when (this) {
    PeripheralSubTab.CONNECT -> tr.tabConnect
    PeripheralSubTab.PERMS -> tr.tabPerms
    PeripheralSubTab.AUDIT -> tr.tabAudit
}

private fun PhoneServerSubTab.icon(): ImageVector = when (this) {
    PhoneServerSubTab.SETUP -> Icons.Rounded.Tune
    PhoneServerSubTab.LOGS -> Icons.Rounded.Terminal
}

private fun PhoneServerSubTab.label(tr: Tr): String = when (this) {
    PhoneServerSubTab.SETUP -> tr.tabServerSetup
    PhoneServerSubTab.LOGS -> tr.tabServerLogs
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun GravBoxMainScreen() {
    val context = LocalContext.current
    val app = GravBoxApp.instance
    val config by app.configStore.config.collectAsStateWithLifecycle()
    val auditEntries by app.auditStore.entries.collectAsStateWithLifecycle()
    val runtime by GravBoxNodeService.runtimeStatusFlow.collectAsStateWithLifecycle()
    val accEnabled by GravBoxAccessibilityService.isConnectedFlow.collectAsStateWithLifecycle()
    val notifEnabled by GravBoxNotificationService.isConnectedFlow.collectAsStateWithLifecycle()

    val tr = remember(config.language) { Tr(zh = config.language == NodeConfig.LANG_ZH) }
    val setLanguage: (String) -> Unit = { lang -> app.configStore.setLanguage(lang) }

    var selectedModeIndex by rememberSaveable { mutableIntStateOf(0) }
    var peripheralTabIndex by rememberSaveable { mutableIntStateOf(0) }
    var serverTabIndex by rememberSaveable { mutableIntStateOf(0) }
    var localNodeState by remember { mutableStateOf(LocalNodeState()) }

    val modes = AppMode.entries
    val selectedMode = modes[selectedModeIndex.coerceIn(0, modes.lastIndex)]
    val peripheralTabs = PeripheralSubTab.entries
    val serverTabs = PhoneServerSubTab.entries

    // Lightweight background probe on launch so the Phone Server status dot is accurate immediately
    LaunchedEffect(Unit) {
        localNodeState = LocalServerClient.fetchState(refreshEnv = false)
    }

    CompositionLocalProvider(LocalTr provides tr) {
        Scaffold(
            containerColor = GravBoxColors.Background,
            topBar = {
                Column(modifier = Modifier.background(GravBoxColors.Surface)) {
                    TopAppBar(
                        title = {
                            Row(verticalAlignment = Alignment.CenterVertically) {
                                Text(
                                    text = "GravBox Mobile",
                                    fontWeight = FontWeight.Bold,
                                    style = MaterialTheme.typography.titleMedium,
                                    maxLines = 1,
                                    overflow = TextOverflow.Ellipsis,
                                )
                                Spacer(modifier = Modifier.width(8.dp))
                                if (selectedMode == AppMode.PERIPHERAL) {
                                    PeripheralStatusPill(
                                        paused = config.paused,
                                        connectionState = runtime.connectionState,
                                    )
                                } else {
                                    PhoneServerStatusPill(nodeState = localNodeState)
                                }
                            }
                        },
                        actions = {
                            LanguageTogglePill(
                                zh = tr.zh,
                                onToggle = {
                                    setLanguage(if (tr.zh) NodeConfig.LANG_EN else NodeConfig.LANG_ZH)
                                },
                                modifier = Modifier.padding(end = 10.dp),
                            )
                        },
                        colors = TopAppBarDefaults.topAppBarColors(
                            containerColor = GravBoxColors.Surface,
                            titleContentColor = GravBoxColors.TextPrimary,
                            actionIconContentColor = GravBoxColors.Primary,
                        ),
                    )

                    // Prominent Big Two-Mode Segmented Switcher
                    BigModeSegmentedSwitcher(
                        selectedMode = selectedMode,
                        peripheralDotColor = when {
                            config.paused -> GravBoxColors.Danger
                            runtime.connectionState == ConnectionState.CONNECTED -> GravBoxColors.Success
                            runtime.connectionState == ConnectionState.CONNECTING ||
                                runtime.connectionState == ConnectionState.PAIRING -> GravBoxColors.Warning
                            else -> null
                        },
                        serverDotColor = when {
                            localNodeState.reachable && localNodeState.server.running -> GravBoxColors.Success
                            localNodeState.reachable -> GravBoxColors.Warning
                            else -> null
                        },
                        onSelectMode = { mode ->
                            selectedModeIndex = mode.ordinal
                        },
                    )
                    HorizontalDivider(color = GravBoxColors.Outline)
                }
            },
            bottomBar = {
                NavigationBar(containerColor = GravBoxColors.Surface) {
                    if (selectedMode == AppMode.PERIPHERAL) {
                        peripheralTabs.forEachIndexed { index, tab ->
                            val label = tab.label(tr)
                            NavigationBarItem(
                                selected = peripheralTabIndex == index,
                                onClick = { peripheralTabIndex = index },
                                icon = { Icon(tab.icon, contentDescription = label) },
                                label = {
                                    Text(
                                        text = label,
                                        style = MaterialTheme.typography.labelSmall,
                                        maxLines = 1,
                                        softWrap = false,
                                        overflow = TextOverflow.Ellipsis,
                                    )
                                },
                            )
                        }
                    } else {
                        serverTabs.forEachIndexed { index, tab ->
                            val label = tab.label(tr)
                            NavigationBarItem(
                                selected = serverTabIndex == index,
                                onClick = { serverTabIndex = index },
                                icon = { Icon(tab.icon(), contentDescription = label) },
                                label = {
                                    Text(
                                        text = label,
                                        style = MaterialTheme.typography.labelSmall,
                                        maxLines = 1,
                                        softWrap = false,
                                        overflow = TextOverflow.Ellipsis,
                                    )
                                },
                            )
                        }
                    }
                }
            },
        ) { innerPadding ->
            Box(
                modifier = Modifier
                    .fillMaxSize()
                    .padding(innerPadding),
            ) {
                when (selectedMode) {
                    AppMode.PERIPHERAL -> {
                        when (peripheralTabs[peripheralTabIndex.coerceIn(0, peripheralTabs.lastIndex)]) {
                            PeripheralSubTab.CONNECT -> PeripheralConnectTab(
                                context = context,
                                config = config,
                                runtime = runtime,
                                accEnabled = accEnabled,
                                notifEnabled = notifEnabled,
                                onTogglePause = { nextPaused ->
                                    app.configStore.setPaused(nextPaused)
                                    app.auditStore.record(
                                        action = if (nextPaused) "emergency_stop" else "resume_control",
                                        summary = "toggled from connect tab",
                                        status = AuditStatus.INFO,
                                        code = 200,
                                    )
                                    GravBoxNodeService.pushStatusUpdate(context)
                                },
                                onUpdateDeviceName = { newName ->
                                    app.configStore.update {
                                        it.copy(deviceName = newName.ifBlank { NodeConfig.defaultDeviceName() })
                                    }
                                },
                            )

                            PeripheralSubTab.PERMS -> PermissionsTab(
                                context = context,
                                config = config,
                                onTogglePermission = { key, enabled ->
                                    app.configStore.setPermission(key, enabled)
                                    app.auditStore.record(
                                        action = "permission_change",
                                        summary = "$key=$enabled",
                                        status = AuditStatus.INFO,
                                        code = 200,
                                    )
                                    GravBoxNodeService.pushStatusUpdate(context)
                                },
                            )

                            PeripheralSubTab.AUDIT -> AuditTab(
                                entries = auditEntries,
                                onClear = { app.auditStore.clear() },
                            )
                        }
                    }

                    AppMode.PHONE_SERVER -> {
                        PhoneServerScreen(
                            context = context,
                            activeSubTab = serverTabs[serverTabIndex.coerceIn(0, serverTabs.lastIndex)],
                            initialNodeState = localNodeState,
                            onNodeStateChanged = { latest -> localNodeState = latest },
                            onAudit = { action, summary, status, code, detail ->
                                app.auditStore.record(
                                    action = action,
                                    summary = summary,
                                    status = status,
                                    code = code,
                                    detail = detail,
                                )
                            },
                        )
                    }
                }
            }
        }
    }
}

@Composable
private fun LanguageTogglePill(
    zh: Boolean,
    onToggle: () -> Unit,
    modifier: Modifier = Modifier,
) {
    Surface(
        modifier = modifier
            .clip(RoundedCornerShape(999.dp))
            .clickable(onClick = onToggle),
        color = GravBoxColors.SurfaceVariant,
        border = BorderStroke(1.dp, GravBoxColors.Outline),
        shape = RoundedCornerShape(999.dp),
    ) {
        Row(
            modifier = Modifier.padding(horizontal = 10.dp, vertical = 5.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(4.dp),
        ) {
            Icon(
                imageVector = Icons.Rounded.Translate,
                contentDescription = null,
                tint = GravBoxColors.Primary,
                modifier = Modifier.size(14.dp),
            )
            Text(
                text = "中文",
                style = MaterialTheme.typography.labelSmall,
                fontWeight = if (zh) FontWeight.ExtraBold else FontWeight.Medium,
                color = if (zh) GravBoxColors.Primary else GravBoxColors.TextSecondary,
            )
            Text(
                text = "/",
                style = MaterialTheme.typography.labelSmall,
                color = GravBoxColors.TextSecondary,
            )
            Text(
                text = "EN",
                style = MaterialTheme.typography.labelSmall,
                fontWeight = if (!zh) FontWeight.ExtraBold else FontWeight.Medium,
                color = if (!zh) GravBoxColors.Primary else GravBoxColors.TextSecondary,
            )
        }
    }
}

@Composable
private fun BigModeSegmentedSwitcher(
    selectedMode: AppMode,
    peripheralDotColor: Color?,
    serverDotColor: Color?,
    onSelectMode: (AppMode) -> Unit,
) {
    val tr = LocalTr.current
    Box(
        modifier = Modifier
            .fillMaxWidth()
            .padding(start = 14.dp, end = 14.dp, top = 2.dp, bottom = 10.dp),
    ) {
        Surface(
            color = GravBoxColors.Background,
            border = BorderStroke(1.dp, GravBoxColors.Outline),
            shape = RoundedCornerShape(14.dp),
            modifier = Modifier.fillMaxWidth(),
        ) {
            Row(
                modifier = Modifier
                    .fillMaxWidth()
                    .padding(4.dp),
                horizontalArrangement = Arrangement.spacedBy(4.dp),
            ) {
                BigModeSegment(
                    icon = Icons.Rounded.PhoneAndroid,
                    label = tr.bigTabPeripheral,
                    selected = selectedMode == AppMode.PERIPHERAL,
                    statusDotColor = peripheralDotColor,
                    onClick = { onSelectMode(AppMode.PERIPHERAL) },
                    modifier = Modifier.weight(1f),
                )
                BigModeSegment(
                    icon = Icons.Rounded.Dns,
                    label = tr.bigTabPhoneServer,
                    selected = selectedMode == AppMode.PHONE_SERVER,
                    statusDotColor = serverDotColor,
                    onClick = { onSelectMode(AppMode.PHONE_SERVER) },
                    modifier = Modifier.weight(1f),
                )
            }
        }
    }
}

@Composable
private fun BigModeSegment(
    icon: ImageVector,
    label: String,
    selected: Boolean,
    statusDotColor: Color?,
    onClick: () -> Unit,
    modifier: Modifier = Modifier,
) {
    val bgColor = if (selected) GravBoxColors.Primary else Color.Transparent
    val fgColor = if (selected) GravBoxColors.OnPrimary else GravBoxColors.TextSecondary

    Surface(
        modifier = modifier
            .clip(RoundedCornerShape(10.dp))
            .clickable(onClick = onClick),
        color = bgColor,
        shape = RoundedCornerShape(10.dp),
    ) {
        Row(
            modifier = Modifier
                .fillMaxWidth()
                .padding(horizontal = 10.dp, vertical = 10.dp),
            horizontalArrangement = Arrangement.Center,
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Icon(
                imageVector = icon,
                contentDescription = null,
                tint = fgColor,
                modifier = Modifier.size(17.dp),
            )
            Spacer(modifier = Modifier.width(6.dp))
            Text(
                text = label,
                style = MaterialTheme.typography.labelLarge,
                fontWeight = if (selected) FontWeight.ExtraBold else FontWeight.SemiBold,
                color = fgColor,
                maxLines = 1,
                overflow = TextOverflow.Ellipsis,
            )
            if (statusDotColor != null) {
                Spacer(modifier = Modifier.width(6.dp))
                Box(
                    modifier = Modifier
                        .size(7.dp)
                        .clip(CircleShape)
                        .background(if (selected) GravBoxColors.OnPrimary else statusDotColor),
                )
            }
        }
    }
}

@Composable
private fun PeripheralStatusPill(paused: Boolean, connectionState: ConnectionState) {
    val tr = LocalTr.current
    val (label, bgColor, fgColor) = when {
        paused -> Triple(tr.t("PAUSED", "已急停"), GravBoxColors.Danger.copy(alpha = 0.22f), GravBoxColors.Danger)
        connectionState == ConnectionState.CONNECTED ->
            Triple(tr.t("ONLINE", "在线"), GravBoxColors.Success.copy(alpha = 0.22f), GravBoxColors.Success)
        connectionState == ConnectionState.CONNECTING || connectionState == ConnectionState.PAIRING ->
            Triple(tr.t("SYNCING", "连接中"), GravBoxColors.Warning.copy(alpha = 0.22f), GravBoxColors.Warning)
        connectionState == ConnectionState.REVOKED ->
            Triple(tr.t("REVOKED", "已吊销"), GravBoxColors.Danger.copy(alpha = 0.22f), GravBoxColors.Danger)
        connectionState == ConnectionState.ERROR ->
            Triple(tr.t("ERROR", "异常"), GravBoxColors.Warning.copy(alpha = 0.22f), GravBoxColors.Warning)
        else -> Triple(tr.t("OFFLINE", "离线"), GravBoxColors.SurfaceVariant, GravBoxColors.TextSecondary)
    }
    CompactStatusPill(label = label, bgColor = bgColor, fgColor = fgColor)
}

@Composable
private fun PhoneServerStatusPill(nodeState: LocalNodeState) {
    val tr = LocalTr.current
    val (label, bgColor, fgColor) = when {
        nodeState.reachable && nodeState.server.running ->
            Triple(tr.pillBotRunning, GravBoxColors.Success.copy(alpha = 0.22f), GravBoxColors.Success)
        nodeState.reachable ->
            Triple(tr.pillEngineReady, GravBoxColors.Warning.copy(alpha = 0.22f), GravBoxColors.Warning)
        else ->
            Triple(tr.pillEngineOff, GravBoxColors.SurfaceVariant, GravBoxColors.TextSecondary)
    }
    CompactStatusPill(label = label, bgColor = bgColor, fgColor = fgColor)
}

@Composable
private fun CompactStatusPill(label: String, bgColor: Color, fgColor: Color) {
    Surface(
        color = bgColor,
        shape = RoundedCornerShape(999.dp),
    ) {
        Row(
            modifier = Modifier.padding(horizontal = 8.dp, vertical = 3.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Box(
                modifier = Modifier
                    .size(6.dp)
                    .clip(CircleShape)
                    .background(fgColor),
            )
            Spacer(modifier = Modifier.width(5.dp))
            Text(
                text = label,
                style = MaterialTheme.typography.labelSmall,
                fontWeight = FontWeight.Bold,
                color = fgColor,
                maxLines = 1,
            )
        }
    }
}

@Composable
private fun PeripheralConnectTab(
    context: Context,
    config: NodeConfig,
    runtime: NodeRuntimeStatus,
    accEnabled: Boolean,
    notifEnabled: Boolean,
    onTogglePause: (Boolean) -> Unit,
    onUpdateDeviceName: (String) -> Unit,
) {
    val tr = LocalTr.current
    val lifecycleOwner = LocalLifecycleOwner.current

    var serverUrlInput by rememberSaveable(config.serverWsUrl) {
        mutableStateOf(config.serverWsUrl.ifBlank { "wss://" })
    }
    var pairCodeInput by rememberSaveable { mutableStateOf("") }
    var deviceNameInput by rememberSaveable(config.deviceName) {
        mutableStateOf(config.deviceName)
    }

    var postNotifGranted by remember {
        mutableStateOf(hasPostNotificationsPermission(context))
    }
    val postNotifLauncher = rememberLauncherForActivityResult(
        contract = ActivityResultContracts.RequestPermission(),
    ) { granted ->
        postNotifGranted = granted
    }

    DisposableEffect(lifecycleOwner) {
        val observer = LifecycleEventObserver { _, event ->
            if (event == Lifecycle.Event.ON_RESUME) {
                postNotifGranted = hasPostNotificationsPermission(context)
            }
        }
        lifecycleOwner.lifecycle.addObserver(observer)
        onDispose { lifecycleOwner.lifecycle.removeObserver(observer) }
    }

    Column(
        modifier = Modifier
            .fillMaxSize()
            .verticalScroll(rememberScrollState())
            .padding(16.dp),
        verticalArrangement = Arrangement.spacedBy(14.dp),
    ) {
        // 1. Big Red Emergency Stop Card
        Card(
            colors = CardDefaults.cardColors(
                containerColor = if (config.paused) {
                    GravBoxColors.DangerDark.copy(alpha = 0.55f)
                } else {
                    GravBoxColors.Surface
                },
            ),
            border = BorderStroke(
                width = 1.dp,
                color = if (config.paused) GravBoxColors.Danger else GravBoxColors.Outline,
            ),
            shape = RoundedCornerShape(16.dp),
        ) {
            Column(
                modifier = Modifier.padding(16.dp),
                verticalArrangement = Arrangement.spacedBy(12.dp),
            ) {
                Text(
                    text = if (config.paused) {
                        tr.t("Emergency Stop Active", "急停已生效")
                    } else {
                        tr.t("Peripheral Control Armed", "远程控制已就绪")
                    },
                    style = MaterialTheme.typography.titleMedium,
                    fontWeight = FontWeight.Bold,
                    color = if (config.paused) GravBoxColors.Danger else GravBoxColors.TextPrimary,
                )
                Text(
                    text = if (config.paused) {
                        tr.t(
                            "All remote commands are immediately rejected with 403 paused_by_device.",
                            "所有远程指令都会被立即拒绝（403 paused_by_device）。",
                        )
                    } else {
                        tr.t(
                            "Tap below at any time to instantly block all remote commands.",
                            "随时点击下方按钮，立即拦截所有远程指令。",
                        )
                    },
                    style = MaterialTheme.typography.bodySmall,
                    color = GravBoxColors.TextSecondary,
                )

                Button(
                    onClick = { onTogglePause(!config.paused) },
                    modifier = Modifier
                        .fillMaxWidth()
                        .height(58.dp),
                    shape = RoundedCornerShape(14.dp),
                    colors = ButtonDefaults.buttonColors(
                        containerColor = if (config.paused) GravBoxColors.Success else GravBoxColors.Danger,
                        contentColor = Color.White,
                    ),
                ) {
                    Icon(
                        imageVector = if (config.paused) Icons.Rounded.PlayArrow else Icons.Rounded.StopCircle,
                        contentDescription = null,
                        modifier = Modifier.size(26.dp),
                    )
                    Spacer(modifier = Modifier.width(10.dp))
                    Text(
                        text = if (config.paused) {
                            tr.t("RESUME REMOTE CONTROL", "恢复远程控制")
                        } else {
                            tr.t("EMERGENCY STOP", "一键急停")
                        },
                        style = MaterialTheme.typography.titleMedium,
                        fontWeight = FontWeight.ExtraBold,
                    )
                }
            }
        }

        // 2. Server Pairing / Gateway Connection Card
        Card(
            colors = CardDefaults.cardColors(containerColor = GravBoxColors.Surface),
            border = BorderStroke(1.dp, GravBoxColors.Outline),
            shape = RoundedCornerShape(16.dp),
        ) {
            Column(
                modifier = Modifier.padding(16.dp),
                verticalArrangement = Arrangement.spacedBy(12.dp),
            ) {
                Text(
                    text = if (config.isPaired) {
                        tr.t("Gateway Connection", "网关连接")
                    } else {
                        tr.t("Pair with GravBox Gateway", "配对 GravBox 网关")
                    },
                    style = MaterialTheme.typography.titleSmall,
                    fontWeight = FontWeight.Bold,
                    color = GravBoxColors.TextPrimary,
                )

                if (runtime.lastError.isNotBlank()) {
                    Surface(
                        color = GravBoxColors.Danger.copy(alpha = 0.16f),
                        shape = RoundedCornerShape(10.dp),
                    ) {
                        Row(
                            modifier = Modifier
                                .fillMaxWidth()
                                .padding(10.dp),
                            verticalAlignment = Alignment.CenterVertically,
                        ) {
                            Icon(
                                Icons.Rounded.ErrorOutline,
                                contentDescription = null,
                                tint = GravBoxColors.Danger,
                                modifier = Modifier.size(18.dp),
                            )
                            Spacer(modifier = Modifier.width(8.dp))
                            Text(
                                text = runtime.lastError,
                                style = MaterialTheme.typography.bodySmall,
                                color = GravBoxColors.Danger,
                            )
                        }
                    }
                }

                if (config.isPaired) {
                    KeyValueLine(tr.t("Gateway", "网关地址"), config.serverWsUrl)
                    KeyValueLine(tr.t("Device ID", "设备 ID"), config.deviceId)
                    if (config.deviceLabel.isNotBlank()) {
                        KeyValueLine(tr.t("Label", "标签"), config.deviceLabel)
                    }
                    KeyValueLine(tr.t("Device Name", "设备名称"), config.deviceName)
                    KeyValueLine(tr.t("Auth Token", "认证令牌"), tr.t("Stored privately (redacted)", "已私密保存（不显示）"))

                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.spacedBy(10.dp),
                    ) {
                        val isConnectedOrBusy = runtime.connectionState == ConnectionState.CONNECTED ||
                            runtime.connectionState == ConnectionState.CONNECTING
                        Button(
                            onClick = {
                                if (isConnectedOrBusy) {
                                    GravBoxNodeService.startDisconnect(context)
                                } else {
                                    GravBoxNodeService.startConnect(context)
                                }
                            },
                            modifier = Modifier.weight(1f),
                            shape = RoundedCornerShape(12.dp),
                        ) {
                            Icon(
                                imageVector = if (isConnectedOrBusy) Icons.Rounded.LinkOff else Icons.Rounded.Link,
                                contentDescription = null,
                                modifier = Modifier.size(18.dp),
                            )
                            Spacer(modifier = Modifier.width(6.dp))
                            Text(
                                if (isConnectedOrBusy) tr.t("Disconnect", "断开") else tr.t("Connect", "连接"),
                            )
                        }

                        OutlinedButton(
                            onClick = { GravBoxNodeService.startUnpair(context) },
                            modifier = Modifier.weight(1f),
                            shape = RoundedCornerShape(12.dp),
                            colors = ButtonDefaults.outlinedButtonColors(contentColor = GravBoxColors.Danger),
                            border = BorderStroke(1.dp, GravBoxColors.Danger.copy(alpha = 0.6f)),
                        ) {
                            Text(tr.t("Unpair", "解除配对"))
                        }
                    }

                    HorizontalDivider(color = GravBoxColors.Outline)

                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.spacedBy(8.dp),
                    ) {
                        OutlinedTextField(
                            value = deviceNameInput,
                            onValueChange = { deviceNameInput = it },
                            label = { Text(tr.t("Display Name", "显示名称")) },
                            singleLine = true,
                            modifier = Modifier.weight(1f),
                        )
                        FilledTonalButton(
                            onClick = { onUpdateDeviceName(deviceNameInput.trim()) },
                            contentPadding = PaddingValues(horizontal = 12.dp, vertical = 14.dp),
                        ) {
                            Text(tr.t("Save", "保存"))
                        }
                    }
                } else {
                    Text(
                        text = tr.t(
                            "Run /phone pair in Feishu to generate a 5-minute pair code (GB-XXXX-XXXX).",
                            "在飞书中发送 /phone pair 生成 5 分钟有效的配对码（GB-XXXX-XXXX）。",
                        ),
                        style = MaterialTheme.typography.bodySmall,
                        color = GravBoxColors.TextSecondary,
                    )

                    OutlinedTextField(
                        value = serverUrlInput,
                        onValueChange = { serverUrlInput = it },
                        label = { Text(tr.t("Gateway WebSocket URL", "网关 WebSocket 地址")) },
                        placeholder = { Text("wss://your-gateway.example/ws") },
                        singleLine = true,
                        modifier = Modifier.fillMaxWidth(),
                    )

                    if (GravBoxProtocol.isCleartextNonLocal(serverUrlInput)) {
                        Text(
                            text = tr.t(
                                "Warning: ws:// is unencrypted. Use wss:// over TLS outside localhost/VPN.",
                                "警告：ws:// 未加密。非本机/VPN 环境请使用 TLS 加密的 wss://。",
                            ),
                            style = MaterialTheme.typography.labelSmall,
                            color = GravBoxColors.Warning,
                        )
                    }

                    OutlinedTextField(
                        value = pairCodeInput,
                        onValueChange = { pairCodeInput = it.uppercase(Locale.US) },
                        label = { Text(tr.t("Pair Code", "配对码")) },
                        placeholder = { Text("GB-XXXX-XXXX") },
                        singleLine = true,
                        modifier = Modifier.fillMaxWidth(),
                    )

                    OutlinedTextField(
                        value = deviceNameInput,
                        onValueChange = { deviceNameInput = it },
                        label = { Text(tr.t("Device Name", "设备名称")) },
                        singleLine = true,
                        modifier = Modifier.fillMaxWidth(),
                    )

                    Button(
                        onClick = {
                            GravBoxNodeService.startPair(
                                context = context,
                                serverUrl = serverUrlInput,
                                pairCode = pairCodeInput,
                                deviceName = deviceNameInput,
                            )
                        },
                        enabled = serverUrlInput.isNotBlank() && pairCodeInput.isNotBlank() &&
                            runtime.connectionState != ConnectionState.PAIRING,
                        modifier = Modifier
                            .fillMaxWidth()
                            .height(50.dp),
                        shape = RoundedCornerShape(12.dp),
                    ) {
                        Icon(Icons.Rounded.Link, contentDescription = null, modifier = Modifier.size(18.dp))
                        Spacer(modifier = Modifier.width(8.dp))
                        Text(
                            text = if (runtime.connectionState == ConnectionState.PAIRING) {
                                tr.t("Pairing...", "配对中…")
                            } else {
                                tr.t("Pair & Connect", "配对并连接")
                            },
                            fontWeight = FontWeight.Bold,
                        )
                    }
                }
            }
        }

        // 3. System Bridges Card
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
                    text = tr.t("Android System Bridges", "安卓系统授权"),
                    style = MaterialTheme.typography.titleSmall,
                    fontWeight = FontWeight.Bold,
                    color = GravBoxColors.TextPrimary,
                )

                SystemBridgeRow(
                    icon = Icons.Rounded.AccessibilityNew,
                    title = tr.t("Accessibility Service", "无障碍服务"),
                    subtitle = tr.t(
                        "Required for screen view, UI tree, tap, swipe, and text input",
                        "用于截屏、读取界面结构、点击、滑动与文字输入",
                    ),
                    enabled = accEnabled,
                    buttonText = tr.t("Open", "去开启"),
                    onClick = { openSystemSettings(context, Settings.ACTION_ACCESSIBILITY_SETTINGS) },
                )

                HorizontalDivider(color = GravBoxColors.Outline)

                SystemBridgeRow(
                    icon = Icons.Rounded.Notifications,
                    title = tr.t("Notification Listener", "通知读取"),
                    subtitle = tr.t(
                        "Required for reading recent notifications (ring buffer of 50)",
                        "用于读取最近通知（内存最多保留 50 条）",
                    ),
                    enabled = notifEnabled,
                    buttonText = tr.t("Open", "去开启"),
                    onClick = { openSystemSettings(context, Settings.ACTION_NOTIFICATION_LISTENER_SETTINGS) },
                )

                HorizontalDivider(color = GravBoxColors.Outline)

                SystemBridgeRow(
                    icon = Icons.Rounded.PhoneAndroid,
                    title = tr.t("Background Pop-ups (MIUI/OPPO/vivo)", "后台弹出界面（小米/OPPO/vivo）"),
                    subtitle = tr.t(
                        "Allow 'Display pop-up windows while running in the background' so remote open() can launch apps from the home screen.",
                        "在 MIUI/HyperOS、ColorOS、OriginOS 上开启「后台弹出界面」权限，远程 open() 才能从桌面拉起应用。",
                    ),
                    enabled = false,
                    showStatus = false,
                    buttonText = tr.t("Settings", "去设置"),
                    onClick = { openOemPopupPermissionSettings(context) },
                )

                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
                    HorizontalDivider(color = GravBoxColors.Outline)
                    SystemBridgeRow(
                        icon = Icons.Rounded.Info,
                        title = tr.t("Post Notifications", "状态通知权限"),
                        subtitle = tr.t(
                            "Allows persistent Quick Pause notification on Android 13+",
                            "Android 13+ 需授权才能显示常驻「一键暂停」通知",
                        ),
                        enabled = postNotifGranted,
                        buttonText = if (postNotifGranted) tr.t("Granted", "已授权") else tr.t("Grant", "授权"),
                        onClick = {
                            if (!postNotifGranted) {
                                postNotifLauncher.launch(Manifest.permission.POST_NOTIFICATIONS)
                            } else {
                                openAppDetailsSettings(context)
                            }
                        },
                    )
                }

                HorizontalDivider(color = GravBoxColors.Outline)

                Row(
                    modifier = Modifier.fillMaxWidth(),
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                ) {
                    Text(
                        text = tr.t(
                            "Android 13–15 sideload tip: if Accessibility/Notification toggle is grayed out, open App Info → ⋮ → 'Allow restricted settings'.",
                            "Android 13–15 侧载提示：若无障碍或通知开关灰色，请进「应用信息」→ 右上角 ⋮ →「允许受限制的设置」。",
                        ),
                        style = MaterialTheme.typography.labelSmall,
                        color = GravBoxColors.TextSecondary,
                        modifier = Modifier.weight(1f),
                    )
                    OutlinedButton(
                        onClick = { openAppDetailsSettings(context) },
                        contentPadding = PaddingValues(horizontal = 10.dp, vertical = 6.dp),
                    ) {
                        Icon(Icons.Rounded.OpenInNew, contentDescription = null, modifier = Modifier.size(14.dp))
                        Spacer(modifier = Modifier.width(4.dp))
                        Text(tr.t("App Info", "应用信息"), style = MaterialTheme.typography.labelSmall)
                    }
                }
            }
        }

        // 4. Device Diagnostics Card
        Card(
            colors = CardDefaults.cardColors(containerColor = GravBoxColors.Surface),
            border = BorderStroke(1.dp, GravBoxColors.Outline),
            shape = RoundedCornerShape(16.dp),
        ) {
            Column(
                modifier = Modifier.padding(16.dp),
                verticalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                Text(
                    text = tr.t("Device Diagnostics", "设备运行诊断"),
                    style = MaterialTheme.typography.titleSmall,
                    fontWeight = FontWeight.Bold,
                    color = GravBoxColors.TextPrimary,
                )
                KeyValueLine(tr.t("Platform", "平台"), GravBoxProtocol.PLATFORM)
                KeyValueLine(tr.t("App Version", "应用版本"), GravBoxProtocol.APP_VERSION)
                KeyValueLine(
                    tr.t("Android API", "安卓版本"),
                    "API ${Build.VERSION.SDK_INT} (Android ${Build.VERSION.RELEASE})",
                )
                KeyValueLine(
                    tr.t("Screenshot API (30+)", "截屏能力（API 30+）"),
                    if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
                        tr.t("Supported", "支持")
                    } else {
                        tr.t("Unsupported (returns 501)", "不支持（返回 501）")
                    },
                )
                KeyValueLine(
                    tr.t("Foreground Service", "前台服务"),
                    if (runtime.serviceRunning) tr.t("Running", "运行中") else tr.t("Stopped", "已停止"),
                )
                KeyValueLine(
                    tr.t("Accessibility Bridge", "无障碍桥接"),
                    if (accEnabled) tr.t("Connected", "已连接") else tr.t("Disabled", "未开启"),
                )
                KeyValueLine(
                    tr.t("Notification Bridge", "通知桥接"),
                    if (notifEnabled) {
                        tr.t("Connected", "已连接") +
                            " (${GravBoxNotificationService.bufferedCount()}/${GravBoxNotificationService.MAX_BUFFER_SIZE})"
                    } else {
                        tr.t("Disabled", "未开启")
                    },
                )
                KeyValueLine(
                    tr.t("Last Gateway Pong", "最近心跳"),
                    if (runtime.lastPongTs > 0L) runtime.lastPongTs.toString() else tr.t("None yet", "暂无"),
                )
            }
        }
    }
}

@Composable
private fun SystemBridgeRow(
    icon: ImageVector,
    title: String,
    subtitle: String,
    enabled: Boolean,
    buttonText: String,
    onClick: () -> Unit,
    showStatus: Boolean = true,
) {
    val accent = when {
        !showStatus -> GravBoxColors.Primary
        enabled -> GravBoxColors.Success
        else -> GravBoxColors.Warning
    }
    Row(
        modifier = Modifier.fillMaxWidth(),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        Icon(
            imageVector = icon,
            contentDescription = null,
            tint = accent,
            modifier = Modifier.size(24.dp),
        )
        Column(modifier = Modifier.weight(1f)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(
                    text = title,
                    style = MaterialTheme.typography.bodyMedium,
                    fontWeight = FontWeight.SemiBold,
                    color = GravBoxColors.TextPrimary,
                )
                if (showStatus) {
                    Spacer(modifier = Modifier.width(6.dp))
                    Icon(
                        imageVector = if (enabled) Icons.Rounded.CheckCircle else Icons.Rounded.Warning,
                        contentDescription = null,
                        tint = accent,
                        modifier = Modifier.size(14.dp),
                    )
                }
            }
            Text(
                text = subtitle,
                style = MaterialTheme.typography.bodySmall,
                color = GravBoxColors.TextSecondary,
            )
        }
        FilledTonalButton(
            onClick = onClick,
            contentPadding = PaddingValues(horizontal = 12.dp, vertical = 6.dp),
        ) {
            Text(buttonText, style = MaterialTheme.typography.labelMedium)
        }
    }
}

@Composable
private fun PermissionsTab(
    context: Context,
    config: NodeConfig,
    onTogglePermission: (String, Boolean) -> Unit,
) {
    val tr = LocalTr.current
    val lifecycleOwner = LocalLifecycleOwner.current

    var smsRuntimeGranted by remember {
        mutableStateOf(
            ContextCompat.checkSelfPermission(context, Manifest.permission.READ_SMS) ==
                PackageManager.PERMISSION_GRANTED,
        )
    }
    var locRuntimeGranted by remember {
        mutableStateOf(
            ContextCompat.checkSelfPermission(context, Manifest.permission.ACCESS_FINE_LOCATION) ==
                PackageManager.PERMISSION_GRANTED ||
                ContextCompat.checkSelfPermission(context, Manifest.permission.ACCESS_COARSE_LOCATION) ==
                PackageManager.PERMISSION_GRANTED,
        )
    }

    DisposableEffect(lifecycleOwner) {
        val observer = LifecycleEventObserver { _, event ->
            if (event == Lifecycle.Event.ON_RESUME) {
                smsRuntimeGranted = ContextCompat.checkSelfPermission(context, Manifest.permission.READ_SMS) ==
                    PackageManager.PERMISSION_GRANTED
                locRuntimeGranted = ContextCompat.checkSelfPermission(context, Manifest.permission.ACCESS_FINE_LOCATION) ==
                    PackageManager.PERMISSION_GRANTED ||
                    ContextCompat.checkSelfPermission(context, Manifest.permission.ACCESS_COARSE_LOCATION) ==
                    PackageManager.PERMISSION_GRANTED
            }
        }
        lifecycleOwner.lifecycle.addObserver(observer)
        onDispose { lifecycleOwner.lifecycle.removeObserver(observer) }
    }

    val smsPermissionLauncher = rememberLauncherForActivityResult(
        contract = ActivityResultContracts.RequestPermission(),
    ) { granted ->
        smsRuntimeGranted = granted
    }

    val locPermissionLauncher = rememberLauncherForActivityResult(
        contract = ActivityResultContracts.RequestPermission(),
    ) { granted ->
        locRuntimeGranted = granted
    }

    val perms = config.permissions

    Column(
        modifier = Modifier
            .fillMaxSize()
            .verticalScroll(rememberScrollState())
            .padding(16.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        Text(
            text = tr.t("Granular Capability Controls", "精细化权限控制"),
            style = MaterialTheme.typography.titleMedium,
            fontWeight = FontWeight.Bold,
            color = GravBoxColors.TextPrimary,
        )
        Text(
            text = tr.t(
                "Every remote command is verified locally on this device before execution. Disabling a toggle blocks those commands with 403 immediately.",
                "每条远程指令执行前都会在本机校验。关闭某项开关后，对应指令会被立即以 403 拦截。",
            ),
            style = MaterialTheme.typography.bodySmall,
            color = GravBoxColors.TextSecondary,
        )

        PermissionCard(
            title = tr.t("Screen View (screen)", "屏幕查看（screen）"),
            description = tr.t(
                "Allows screenshots (shot, Android 11+) and UI hierarchy inspection (ui). Sensitive password/payment screens automatically attach warnings.",
                "允许截屏（shot，需 Android 11+）与读取界面结构（ui）。遇到密码/支付等敏感页面会自动附带告警。",
            ),
            checked = perms.screen,
            onCheckedChange = { onTogglePermission("screen", it) },
        )

        PermissionCard(
            title = tr.t("Touch & Input (input)", "模拟点击与输入（input）"),
            description = tr.t(
                "Allows tap, swipe, Unicode/Chinese text typing, navigation keys, opening apps/URLs, and setting clipboard.",
                "允许点击、滑动、中文/Unicode 文字输入、导航按键、打开应用/网址以及写入剪贴板。",
            ),
            checked = perms.input,
            onCheckedChange = { onTogglePermission("input", it) },
        )

        PermissionCard(
            title = tr.t("Notifications & Clipboard Read (notify)", "通知与剪贴板读取（notify）"),
            description = tr.t(
                "Allows reading the in-memory ring buffer of recent notifications (max 50) and reading clipboard text.",
                "允许读取内存中最近的通知（最多 50 条）以及剪贴板文字。",
            ),
            checked = perms.notify,
            onCheckedChange = { onTogglePermission("notify", it) },
        )

        PermissionCard(
            title = tr.t("SMS Inbox (sms)", "短信读取（sms）"),
            description = tr.t(
                "High sensitivity: disabled by default. Allows reading recent SMS inbox entries only if both this toggle and Android READ_SMS permission are enabled.",
                "高敏感权限，默认关闭。仅当本开关与安卓 READ_SMS 运行时权限同时开启时，才允许读取最近短信。",
            ),
            checked = perms.sms,
            highSensitivity = true,
            onCheckedChange = { onTogglePermission("sms", it) },
            extraActionLabel = if (perms.sms && !smsRuntimeGranted) {
                tr.t("Grant READ_SMS Permission", "授予短信读取权限")
            } else {
                null
            },
            onExtraAction = { smsPermissionLauncher.launch(Manifest.permission.READ_SMS) },
        )

        PermissionCard(
            title = tr.t("Camera (camera)", "相机拍照（camera）"),
            description = tr.t(
                "Disabled by default. Background headless photo capture is unsupported in this peripheral service and returns 501 safely.",
                "默认关闭。后台服务暂不支持无界面拍照，会安全返回 501。",
            ),
            checked = perms.camera,
            onCheckedChange = { onTogglePermission("camera", it) },
        )

        PermissionCard(
            title = tr.t("Location (location)", "GPS 定位（location）"),
            description = tr.t(
                "Disabled by default. Returns cached coordinates, or actively requests one fresh fix (Android 11+), only when both this toggle and Android Location permission are granted.",
                "默认关闭。仅当本开关与安卓定位权限同时开启时，返回缓存坐标或主动获取一次最新定位（Android 11+）。",
            ),
            checked = perms.location,
            onCheckedChange = { onTogglePermission("location", it) },
            extraActionLabel = if (perms.location && !locRuntimeGranted) {
                tr.t("Grant Location Permission", "授予定位权限")
            } else {
                null
            },
            onExtraAction = { locPermissionLauncher.launch(Manifest.permission.ACCESS_FINE_LOCATION) },
        )
    }
}

@Composable
private fun PermissionCard(
    title: String,
    description: String,
    checked: Boolean,
    highSensitivity: Boolean = false,
    onCheckedChange: (Boolean) -> Unit,
    extraActionLabel: String? = null,
    onExtraAction: (() -> Unit)? = null,
) {
    val tr = LocalTr.current
    Card(
        colors = CardDefaults.cardColors(containerColor = GravBoxColors.Surface),
        border = BorderStroke(
            width = 1.dp,
            color = if (highSensitivity && checked) GravBoxColors.Warning else GravBoxColors.Outline,
        ),
        shape = RoundedCornerShape(14.dp),
    ) {
        Column(
            modifier = Modifier.padding(14.dp),
            verticalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            Row(
                modifier = Modifier.fillMaxWidth(),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.SpaceBetween,
            ) {
                Column(
                    modifier = Modifier
                        .weight(1f)
                        .padding(end = 10.dp),
                ) {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Text(
                            text = title,
                            style = MaterialTheme.typography.titleSmall,
                            fontWeight = FontWeight.Bold,
                            color = GravBoxColors.TextPrimary,
                        )
                        if (highSensitivity) {
                            Spacer(modifier = Modifier.width(6.dp))
                            Surface(
                                color = GravBoxColors.Danger.copy(alpha = 0.2f),
                                shape = RoundedCornerShape(6.dp),
                            ) {
                                Text(
                                    text = tr.t("SENSITIVE", "高敏"),
                                    style = MaterialTheme.typography.labelSmall,
                                    color = GravBoxColors.Danger,
                                    fontWeight = FontWeight.Bold,
                                    modifier = Modifier.padding(horizontal = 6.dp, vertical = 2.dp),
                                )
                            }
                        }
                    }
                    Spacer(modifier = Modifier.height(4.dp))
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

            if (extraActionLabel != null && onExtraAction != null) {
                FilledTonalButton(
                    onClick = onExtraAction,
                    modifier = Modifier.fillMaxWidth(),
                ) {
                    Text(extraActionLabel)
                }
            }
        }
    }
}

@Composable
private fun AuditTab(
    entries: List<AuditEntry>,
    onClear: () -> Unit,
) {
    val tr = LocalTr.current
    val formatter = remember { SimpleDateFormat("HH:mm:ss", Locale.US) }

    Column(modifier = Modifier.fillMaxSize()) {
        Row(
            modifier = Modifier
                .fillMaxWidth()
                .padding(horizontal = 16.dp, vertical = 12.dp),
            horizontalArrangement = Arrangement.SpaceBetween,
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Column {
                Text(
                    text = tr.t("Live Audit Log", "实时操作审计"),
                    style = MaterialTheme.typography.titleMedium,
                    fontWeight = FontWeight.Bold,
                    color = GravBoxColors.TextPrimary,
                )
                Text(
                    text = tr.t(
                        "${entries.size} entries (ring cap 500)",
                        "共 ${entries.size} 条（最多保留 500 条）",
                    ),
                    style = MaterialTheme.typography.bodySmall,
                    color = GravBoxColors.TextSecondary,
                )
            }
            IconButton(onClick = onClear, enabled = entries.isNotEmpty()) {
                Icon(
                    Icons.Rounded.DeleteOutline,
                    contentDescription = tr.t("Clear audit log", "清空审计日志"),
                    tint = if (entries.isNotEmpty()) GravBoxColors.Danger else GravBoxColors.TextSecondary,
                )
            }
        }

        if (entries.isEmpty()) {
            Box(
                modifier = Modifier.fillMaxSize(),
                contentAlignment = Alignment.Center,
            ) {
                Text(
                    text = tr.t("No commands recorded yet.", "暂无操作记录。"),
                    style = MaterialTheme.typography.bodyMedium,
                    color = GravBoxColors.TextSecondary,
                )
            }
        } else {
            LazyColumn(
                modifier = Modifier.fillMaxSize(),
                contentPadding = PaddingValues(horizontal = 16.dp, vertical = 6.dp),
                verticalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                items(entries, key = { it.id }) { entry ->
                    AuditEntryCard(entry = entry, timeText = formatter.format(Date(entry.timestampMs)))
                }
            }
        }
    }
}

@Composable
private fun AuditEntryCard(entry: AuditEntry, timeText: String) {
    val tr = LocalTr.current
    val badgeColor = when (entry.status) {
        AuditStatus.ALLOWED -> GravBoxColors.Success
        AuditStatus.BLOCKED -> GravBoxColors.Danger
        AuditStatus.FAILED -> GravBoxColors.Warning
        AuditStatus.INFO -> GravBoxColors.Primary
    }
    val statusText = when (entry.status) {
        AuditStatus.ALLOWED -> tr.t("ALLOWED", "允许")
        AuditStatus.BLOCKED -> tr.t("BLOCKED", "已拦截")
        AuditStatus.FAILED -> tr.t("FAILED", "失败")
        AuditStatus.INFO -> tr.t("INFO", "信息")
    }

    Card(
        colors = CardDefaults.cardColors(containerColor = GravBoxColors.Surface),
        border = BorderStroke(1.dp, GravBoxColors.Outline),
        shape = RoundedCornerShape(12.dp),
    ) {
        Column(
            modifier = Modifier
                .fillMaxWidth()
                .padding(12.dp),
            verticalArrangement = Arrangement.spacedBy(4.dp),
        ) {
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text(
                        text = timeText,
                        style = MaterialTheme.typography.labelSmall,
                        fontFamily = FontFamily.Monospace,
                        color = GravBoxColors.TextSecondary,
                    )
                    Spacer(modifier = Modifier.width(8.dp))
                    Text(
                        text = entry.action,
                        style = MaterialTheme.typography.bodyMedium,
                        fontWeight = FontWeight.Bold,
                        fontFamily = FontFamily.Monospace,
                        color = GravBoxColors.TextPrimary,
                    )
                }

                Surface(
                    color = badgeColor.copy(alpha = 0.2f),
                    shape = RoundedCornerShape(6.dp),
                ) {
                    Text(
                        text = "$statusText ${if (entry.code > 0) entry.code else ""}".trim(),
                        style = MaterialTheme.typography.labelSmall,
                        color = badgeColor,
                        fontWeight = FontWeight.Bold,
                        modifier = Modifier.padding(horizontal = 6.dp, vertical = 2.dp),
                    )
                }
            }

            if (entry.summary.isNotBlank() || entry.durationMs > 0) {
                Text(
                    text = buildString {
                        if (entry.summary.isNotBlank()) append(entry.summary)
                        if (entry.durationMs > 0) {
                            if (isNotEmpty()) append(" · ")
                            append("${entry.durationMs}ms")
                        }
                    },
                    style = MaterialTheme.typography.bodySmall,
                    color = GravBoxColors.TextSecondary,
                )
            }

            if (entry.detail.isNotBlank()) {
                Text(
                    text = entry.detail,
                    style = MaterialTheme.typography.bodySmall,
                    color = if (entry.status == AuditStatus.BLOCKED || entry.status == AuditStatus.FAILED) {
                        badgeColor
                    } else {
                        GravBoxColors.Warning
                    },
                )
            }
        }
    }
}

@Composable
private fun KeyValueLine(label: String, value: String) {
    Row(
        modifier = Modifier.fillMaxWidth(),
        horizontalArrangement = Arrangement.SpaceBetween,
    ) {
        Text(
            text = label,
            style = MaterialTheme.typography.bodySmall,
            color = GravBoxColors.TextSecondary,
        )
        Spacer(modifier = Modifier.width(12.dp))
        Text(
            text = value,
            style = MaterialTheme.typography.bodySmall,
            fontFamily = FontFamily.Monospace,
            color = GravBoxColors.TextPrimary,
            maxLines = 1,
            overflow = TextOverflow.Ellipsis,
        )
    }
}

private fun hasPostNotificationsPermission(context: Context): Boolean {
    if (Build.VERSION.SDK_INT < Build.VERSION_CODES.TIRAMISU) return true
    return ContextCompat.checkSelfPermission(context, Manifest.permission.POST_NOTIFICATIONS) ==
        PackageManager.PERMISSION_GRANTED
}

private fun openSystemSettings(context: Context, action: String) {
    runCatching {
        context.startActivity(
            Intent(action).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK),
        )
    }
}

private fun openAppDetailsSettings(context: Context) {
    runCatching {
        val intent = Intent(
            Settings.ACTION_APPLICATION_DETAILS_SETTINGS,
            Uri.fromParts("package", context.packageName, null),
        ).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        context.startActivity(intent)
    }
}

/**
 * Opens the OEM per-app permission editor where "Background pop-ups" lives (MIUI/HyperOS),
 * falling back to the standard App Info screen on other vendors or if the OEM screen is unavailable.
 */
private fun openOemPopupPermissionSettings(context: Context) {
    val manufacturer = Build.MANUFACTURER.orEmpty().lowercase(Locale.ROOT)
    val isXiaomiFamily = listOf("xiaomi", "redmi", "poco").any { manufacturer.contains(it) }
    if (isXiaomiFamily) {
        val miuiIntent = Intent("miui.intent.action.APP_PERM_EDITOR").apply {
            setClassName(
                "com.miui.securitycenter",
                "com.miui.permcenter.permissions.PermissionsEditorActivity",
            )
            putExtra("extra_pkgname", context.packageName)
            addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        }
        if (runCatching { context.startActivity(miuiIntent) }.isSuccess) return
    }
    openAppDetailsSettings(context)
}
