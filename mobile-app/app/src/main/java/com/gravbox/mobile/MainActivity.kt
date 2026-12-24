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
import androidx.compose.material.icons.rounded.Dashboard
import androidx.compose.material.icons.rounded.DeleteOutline
import androidx.compose.material.icons.rounded.ErrorOutline
import androidx.compose.material.icons.rounded.History
import androidx.compose.material.icons.rounded.Info
import androidx.compose.material.icons.rounded.Link
import androidx.compose.material.icons.rounded.LinkOff
import androidx.compose.material.icons.rounded.Notifications
import androidx.compose.material.icons.rounded.OpenInNew
import androidx.compose.material.icons.rounded.PlayArrow
import androidx.compose.material.icons.rounded.Security
import androidx.compose.material.icons.rounded.Settings
import androidx.compose.material.icons.rounded.StopCircle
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
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import com.gravbox.mobile.data.AuditEntry
import com.gravbox.mobile.data.AuditStatus
import com.gravbox.mobile.data.NodeConfig
import com.gravbox.mobile.protocol.GravBoxProtocol
import com.gravbox.mobile.service.ConnectionState
import com.gravbox.mobile.service.GravBoxAccessibilityService
import com.gravbox.mobile.service.GravBoxNodeService
import com.gravbox.mobile.service.GravBoxNotificationService
import com.gravbox.mobile.service.NodeRuntimeStatus
import com.gravbox.mobile.ui.GravBoxColors
import com.gravbox.mobile.ui.GravBoxTheme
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

private enum class MainTab(val label: String, val icon: ImageVector) {
    DASHBOARD("Dashboard", Icons.Rounded.Dashboard),
    PERMISSIONS("Permissions", Icons.Rounded.Security),
    AUDIT("Audit Log", Icons.Rounded.History),
    SETTINGS("Settings", Icons.Rounded.Settings),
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

    var selectedTabIndex by rememberSaveable { mutableIntStateOf(0) }
    val tabs = MainTab.entries

    Scaffold(
        containerColor = GravBoxColors.Background,
        topBar = {
            TopAppBar(
                title = {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Text(
                            text = "GravBox Mobile",
                            fontWeight = FontWeight.Bold,
                            style = MaterialTheme.typography.titleMedium,
                        )
                        Spacer(modifier = Modifier.width(8.dp))
                        StatusPill(
                            paused = config.paused,
                            connectionState = runtime.connectionState,
                        )
                    }
                },
                colors = TopAppBarDefaults.topAppBarColors(
                    containerColor = GravBoxColors.Surface,
                    titleContentColor = GravBoxColors.TextPrimary,
                ),
            )
        },
        bottomBar = {
            NavigationBar(containerColor = GravBoxColors.Surface) {
                tabs.forEachIndexed { index, tab ->
                    NavigationBarItem(
                        selected = selectedTabIndex == index,
                        onClick = { selectedTabIndex = index },
                        icon = { Icon(tab.icon, contentDescription = tab.label) },
                        label = { Text(tab.label, maxLines = 1, overflow = TextOverflow.Ellipsis) },
                    )
                }
            }
        },
    ) { innerPadding ->
        Box(
            modifier = Modifier
                .fillMaxSize()
                .padding(innerPadding),
        ) {
            when (tabs[selectedTabIndex]) {
                MainTab.DASHBOARD -> DashboardTab(
                    context = context,
                    config = config,
                    runtime = runtime,
                    accEnabled = accEnabled,
                    notifEnabled = notifEnabled,
                    onTogglePause = { nextPaused ->
                        app.configStore.setPaused(nextPaused)
                        app.auditStore.record(
                            action = if (nextPaused) "emergency_stop" else "resume_control",
                            summary = "toggled from dashboard",
                            status = AuditStatus.INFO,
                            code = 200,
                        )
                        GravBoxNodeService.pushStatusUpdate(context)
                    },
                )

                MainTab.PERMISSIONS -> PermissionsTab(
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

                MainTab.AUDIT -> AuditTab(
                    entries = auditEntries,
                    onClear = { app.auditStore.clear() },
                )

                MainTab.SETTINGS -> SettingsTab(
                    context = context,
                    config = config,
                    runtime = runtime,
                    accEnabled = accEnabled,
                    notifEnabled = notifEnabled,
                    onUpdateDeviceName = { newName ->
                        app.configStore.update { it.copy(deviceName = newName.ifBlank { NodeConfig.defaultDeviceName() }) }
                    },
                )
            }
        }
    }
}

@Composable
private fun StatusPill(paused: Boolean, connectionState: ConnectionState) {
    val (label, bgColor, fgColor) = when {
        paused -> Triple("PAUSED", GravBoxColors.Danger.copy(alpha = 0.22f), GravBoxColors.Danger)
        connectionState == ConnectionState.CONNECTED ->
            Triple("ONLINE", GravBoxColors.Success.copy(alpha = 0.22f), GravBoxColors.Success)
        connectionState == ConnectionState.CONNECTING || connectionState == ConnectionState.PAIRING ->
            Triple("SYNCING", GravBoxColors.Warning.copy(alpha = 0.22f), GravBoxColors.Warning)
        connectionState == ConnectionState.REVOKED ->
            Triple("REVOKED", GravBoxColors.Danger.copy(alpha = 0.22f), GravBoxColors.Danger)
        connectionState == ConnectionState.ERROR ->
            Triple("ERROR", GravBoxColors.Warning.copy(alpha = 0.22f), GravBoxColors.Warning)
        else -> Triple("OFFLINE", GravBoxColors.SurfaceVariant, GravBoxColors.TextSecondary)
    }

    Surface(
        color = bgColor,
        shape = RoundedCornerShape(999.dp),
    ) {
        Row(
            modifier = Modifier.padding(horizontal = 10.dp, vertical = 4.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Box(
                modifier = Modifier
                    .size(7.dp)
                    .clip(CircleShape)
                    .background(fgColor),
            )
            Spacer(modifier = Modifier.width(6.dp))
            Text(
                text = label,
                style = MaterialTheme.typography.labelSmall,
                fontWeight = FontWeight.Bold,
                color = fgColor,
            )
        }
    }
}

@Composable
private fun DashboardTab(
    context: Context,
    config: NodeConfig,
    runtime: NodeRuntimeStatus,
    accEnabled: Boolean,
    notifEnabled: Boolean,
    onTogglePause: (Boolean) -> Unit,
) {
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

    Column(
        modifier = Modifier
            .fillMaxSize()
            .verticalScroll(rememberScrollState())
            .padding(16.dp),
        verticalArrangement = Arrangement.spacedBy(14.dp),
    ) {
        // Big Red Emergency Stop Card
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
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.SpaceBetween,
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Column(modifier = Modifier.weight(1f)) {
                        Text(
                            text = if (config.paused) "Emergency Stop Active" else "Peripheral Control Armed",
                            style = MaterialTheme.typography.titleMedium,
                            fontWeight = FontWeight.Bold,
                            color = if (config.paused) GravBoxColors.Danger else GravBoxColors.TextPrimary,
                        )
                        Text(
                            text = if (config.paused) {
                                "All remote commands are immediately rejected with 403 paused_by_device."
                            } else {
                                "Tap below at any time to instantly block all remote commands."
                            },
                            style = MaterialTheme.typography.bodySmall,
                            color = GravBoxColors.TextSecondary,
                        )
                    }
                }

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
                        text = if (config.paused) "RESUME REMOTE CONTROL" else "EMERGENCY STOP",
                        style = MaterialTheme.typography.titleMedium,
                        fontWeight = FontWeight.ExtraBold,
                    )
                }
            }
        }

        // System Permissions Quick Jumps Card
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
                    text = "Android System Bridges",
                    style = MaterialTheme.typography.titleSmall,
                    fontWeight = FontWeight.Bold,
                    color = GravBoxColors.TextPrimary,
                )

                SystemBridgeRow(
                    icon = Icons.Rounded.AccessibilityNew,
                    title = "Accessibility Service",
                    subtitle = "Required for screen view, UI tree, tap, swipe, and text input",
                    enabled = accEnabled,
                    buttonText = "Open Settings",
                    onClick = { openSystemSettings(context, Settings.ACTION_ACCESSIBILITY_SETTINGS) },
                )

                HorizontalDivider(color = GravBoxColors.Outline)

                SystemBridgeRow(
                    icon = Icons.Rounded.Notifications,
                    title = "Notification Listener",
                    subtitle = "Required for reading recent notifications (ring buffer of 50)",
                    enabled = notifEnabled,
                    buttonText = "Open Settings",
                    onClick = { openSystemSettings(context, Settings.ACTION_NOTIFICATION_LISTENER_SETTINGS) },
                )

                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU && !postNotifGranted) {
                    HorizontalDivider(color = GravBoxColors.Outline)
                    SystemBridgeRow(
                        icon = Icons.Rounded.Info,
                        title = "Status Notification Permission",
                        subtitle = "Allows persistent Quick Pause notification on Android 13+",
                        enabled = false,
                        buttonText = "Grant",
                        onClick = {
                            postNotifLauncher.launch(Manifest.permission.POST_NOTIFICATIONS)
                        },
                    )
                }
            }
        }

        // Pairing / Gateway Connection Card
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
                    text = if (config.isPaired) "Gateway Connection" else "Pair with GravBox Gateway",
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
                    KeyValueLine("Gateway", config.serverWsUrl)
                    KeyValueLine("Device ID", config.deviceId)
                    if (config.deviceLabel.isNotBlank()) {
                        KeyValueLine("Label", config.deviceLabel)
                    }
                    KeyValueLine("Device Name", config.deviceName)
                    KeyValueLine("Auth Token", "Stored privately (redacted)")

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
                            Text(if (isConnectedOrBusy) "Disconnect" else "Connect")
                        }

                        OutlinedButton(
                            onClick = { GravBoxNodeService.startUnpair(context) },
                            modifier = Modifier.weight(1f),
                            shape = RoundedCornerShape(12.dp),
                            colors = ButtonDefaults.outlinedButtonColors(contentColor = GravBoxColors.Danger),
                            border = BorderStroke(1.dp, GravBoxColors.Danger.copy(alpha = 0.6f)),
                        ) {
                            Text("Unpair")
                        }
                    }
                } else {
                    Text(
                        text = "Run /phone pair in Feishu to generate a 5-minute pair code (GB-XXXX-XXXX).",
                        style = MaterialTheme.typography.bodySmall,
                        color = GravBoxColors.TextSecondary,
                    )

                    OutlinedTextField(
                        value = serverUrlInput,
                        onValueChange = { serverUrlInput = it },
                        label = { Text("Gateway WebSocket URL") },
                        placeholder = { Text("wss://your-gateway.example/ws") },
                        singleLine = true,
                        modifier = Modifier.fillMaxWidth(),
                    )

                    if (GravBoxProtocol.isCleartextNonLocal(serverUrlInput)) {
                        Text(
                            text = "Warning: ws:// is unencrypted. Use wss:// over TLS outside localhost/VPN.",
                            style = MaterialTheme.typography.labelSmall,
                            color = GravBoxColors.Warning,
                        )
                    }

                    OutlinedTextField(
                        value = pairCodeInput,
                        onValueChange = { pairCodeInput = it.uppercase(Locale.US) },
                        label = { Text("Pair Code") },
                        placeholder = { Text("GB-XXXX-XXXX") },
                        singleLine = true,
                        modifier = Modifier.fillMaxWidth(),
                    )

                    OutlinedTextField(
                        value = deviceNameInput,
                        onValueChange = { deviceNameInput = it },
                        label = { Text("Device Name") },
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
                                "Pairing..."
                            } else {
                                "Pair & Connect"
                            },
                            fontWeight = FontWeight.Bold,
                        )
                    }
                }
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
) {
    Row(
        modifier = Modifier.fillMaxWidth(),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        Icon(
            imageVector = icon,
            contentDescription = null,
            tint = if (enabled) GravBoxColors.Success else GravBoxColors.Warning,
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
                Spacer(modifier = Modifier.width(6.dp))
                Icon(
                    imageVector = if (enabled) Icons.Rounded.CheckCircle else Icons.Rounded.Warning,
                    contentDescription = null,
                    tint = if (enabled) GravBoxColors.Success else GravBoxColors.Warning,
                    modifier = Modifier.size(14.dp),
                )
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
            text = "Granular Capability Controls",
            style = MaterialTheme.typography.titleMedium,
            fontWeight = FontWeight.Bold,
            color = GravBoxColors.TextPrimary,
        )
        Text(
            text = "Every remote command is verified locally on this device before execution. Disabling a toggle blocks those commands with 403 immediately.",
            style = MaterialTheme.typography.bodySmall,
            color = GravBoxColors.TextSecondary,
        )

        PermissionCard(
            title = "Screen View (screen)",
            description = "Allows screenshots (shot, Android 11+) and UI hierarchy inspection (ui). Sensitive password/payment screens automatically attach warnings.",
            checked = perms.screen,
            onCheckedChange = { onTogglePermission("screen", it) },
        )

        PermissionCard(
            title = "Touch & Input (input)",
            description = "Allows tap, swipe, Unicode/Chinese text typing, navigation keys, opening apps/URLs, and setting clipboard.",
            checked = perms.input,
            onCheckedChange = { onTogglePermission("input", it) },
        )

        PermissionCard(
            title = "Notifications & Clipboard Read (notify)",
            description = "Allows reading the in-memory ring buffer of recent notifications (max 50) and reading clipboard text.",
            checked = perms.notify,
            onCheckedChange = { onTogglePermission("notify", it) },
        )

        PermissionCard(
            title = "SMS Inbox (sms)",
            description = "High sensitivity: disabled by default. Allows reading recent SMS inbox entries only if both this toggle and Android READ_SMS permission are enabled.",
            checked = perms.sms,
            highSensitivity = true,
            onCheckedChange = { onTogglePermission("sms", it) },
            extraActionLabel = if (perms.sms && !smsRuntimeGranted) "Grant READ_SMS Permission" else null,
            onExtraAction = { smsPermissionLauncher.launch(Manifest.permission.READ_SMS) },
        )

        PermissionCard(
            title = "Camera (camera)",
            description = "Disabled by default. Background headless photo capture is unsupported in this peripheral service and returns 501 safely.",
            checked = perms.camera,
            onCheckedChange = { onTogglePermission("camera", it) },
        )

        PermissionCard(
            title = "Location (location)",
            description = "Disabled by default. Returns last known device coordinates only when both this toggle and Android Location permission are granted.",
            checked = perms.location,
            onCheckedChange = { onTogglePermission("location", it) },
            extraActionLabel = if (perms.location && !locRuntimeGranted) "Grant Location Permission" else null,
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
                Column(modifier = Modifier.weight(1f).padding(end = 10.dp)) {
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
                                    text = "SENSITIVE",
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
                    text = "Live Audit Log",
                    style = MaterialTheme.typography.titleMedium,
                    fontWeight = FontWeight.Bold,
                    color = GravBoxColors.TextPrimary,
                )
                Text(
                    text = "${entries.size} entries (ring cap 500)",
                    style = MaterialTheme.typography.bodySmall,
                    color = GravBoxColors.TextSecondary,
                )
            }
            IconButton(onClick = onClear, enabled = entries.isNotEmpty()) {
                Icon(
                    Icons.Rounded.DeleteOutline,
                    contentDescription = "Clear audit log",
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
                    text = "No commands recorded yet.",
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
    val badgeColor = when (entry.status) {
        AuditStatus.ALLOWED -> GravBoxColors.Success
        AuditStatus.BLOCKED -> GravBoxColors.Danger
        AuditStatus.FAILED -> GravBoxColors.Warning
        AuditStatus.INFO -> GravBoxColors.Primary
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
                        text = "${entry.status.name} ${if (entry.code > 0) entry.code else ""}".trim(),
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
private fun SettingsTab(
    context: Context,
    config: NodeConfig,
    runtime: NodeRuntimeStatus,
    accEnabled: Boolean,
    notifEnabled: Boolean,
    onUpdateDeviceName: (String) -> Unit,
) {
    var nameDraft by rememberSaveable(config.deviceName) { mutableStateOf(config.deviceName) }

    Column(
        modifier = Modifier
            .fillMaxSize()
            .verticalScroll(rememberScrollState())
            .padding(16.dp),
        verticalArrangement = Arrangement.spacedBy(14.dp),
    ) {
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
                    text = "Device Identity",
                    style = MaterialTheme.typography.titleSmall,
                    fontWeight = FontWeight.Bold,
                )
                OutlinedTextField(
                    value = nameDraft,
                    onValueChange = { nameDraft = it },
                    label = { Text("Display Name") },
                    singleLine = true,
                    modifier = Modifier.fillMaxWidth(),
                )
                FilledTonalButton(
                    onClick = { onUpdateDeviceName(nameDraft.trim()) },
                    modifier = Modifier.fillMaxWidth(),
                ) {
                    Text("Save Device Name")
                }
            }
        }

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
                    text = "Diagnostics",
                    style = MaterialTheme.typography.titleSmall,
                    fontWeight = FontWeight.Bold,
                )
                KeyValueLine("Platform", GravBoxProtocol.PLATFORM)
                KeyValueLine("App Version", GravBoxProtocol.APP_VERSION)
                KeyValueLine("Android API", "API ${Build.VERSION.SDK_INT} (Android ${Build.VERSION.RELEASE})")
                KeyValueLine(
                    "Screenshot API (30+)",
                    if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) "Supported" else "Unsupported (returns 501)",
                )
                KeyValueLine("Foreground Service", if (runtime.serviceRunning) "Running" else "Stopped")
                KeyValueLine("Accessibility Bridge", if (accEnabled) "Connected" else "Disabled")
                KeyValueLine(
                    "Notification Bridge",
                    if (notifEnabled) {
                        "Connected (${GravBoxNotificationService.bufferedCount()}/${GravBoxNotificationService.MAX_BUFFER_SIZE})"
                    } else {
                        "Disabled"
                    },
                )
                KeyValueLine(
                    "Last Gateway Pong",
                    if (runtime.lastPongTs > 0L) runtime.lastPongTs.toString() else "None yet",
                )
            }
        }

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
                    text = "Android 13–15 Sideload Helper",
                    style = MaterialTheme.typography.titleSmall,
                    fontWeight = FontWeight.Bold,
                )
                Text(
                    text = "If Android grays out the Accessibility or Notification Listener switch for a sideloaded APK, open App Info, tap the top-right menu (⋮), and choose 'Allow restricted settings'.",
                    style = MaterialTheme.typography.bodySmall,
                    color = GravBoxColors.TextSecondary,
                )
                OutlinedButton(
                    onClick = { openAppDetailsSettings(context) },
                    modifier = Modifier.fillMaxWidth(),
                ) {
                    Icon(Icons.Rounded.OpenInNew, contentDescription = null, modifier = Modifier.size(18.dp))
                    Spacer(modifier = Modifier.width(8.dp))
                    Text("Open App Info Settings")
                }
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
