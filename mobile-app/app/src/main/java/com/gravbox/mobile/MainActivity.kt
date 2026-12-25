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
import androidx.activity.SystemBarStyle
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.animation.AnimatedContent
import androidx.compose.animation.AnimatedVisibility
import androidx.compose.animation.core.tween
import androidx.compose.animation.expandVertically
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.animation.shrinkVertically
import androidx.compose.animation.slideInVertically
import androidx.compose.animation.slideOutVertically
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.interaction.MutableInteractionSource
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.asPaddingValues
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.ime
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.navigationBars
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBars
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.rememberScrollState
import androidx.compose.runtime.snapshotFlow
import androidx.compose.foundation.shape.CircleShape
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
import androidx.compose.material.icons.rounded.Tune
import androidx.compose.material.icons.rounded.Warning
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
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
import androidx.compose.ui.draw.clipToBounds
import androidx.compose.ui.draw.drawBehind
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.drawscope.translate
import androidx.compose.ui.graphics.layer.drawLayer
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.layout.LayoutCoordinates
import androidx.compose.ui.layout.onGloballyPositioned
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.core.content.ContextCompat
import androidx.core.view.WindowCompat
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
import com.gravbox.mobile.ui.CapsuleShape
import com.gravbox.mobile.ui.GlassActionButton
import com.gravbox.mobile.ui.GlassBadge
import com.gravbox.mobile.ui.GlassBanner
import com.gravbox.mobile.ui.GlassButton
import com.gravbox.mobile.ui.GlassDisclosure
import com.gravbox.mobile.ui.GlassDockClearance
import com.gravbox.mobile.ui.GlassHairline
import com.gravbox.mobile.ui.GlassIconButton
import com.gravbox.mobile.ui.GlassInput
import com.gravbox.mobile.ui.GlassKeyValueRow
import com.gravbox.mobile.ui.GlassListRow
import com.gravbox.mobile.ui.GlassPanel
import com.gravbox.mobile.ui.GlassPanelHeader
import com.gravbox.mobile.ui.GlassSectionCaption
import com.gravbox.mobile.ui.GlassSize
import com.gravbox.mobile.ui.GlassSlideToConfirm
import com.gravbox.mobile.ui.GlassStatusCapsule
import com.gravbox.mobile.ui.GlassSwitch
import com.gravbox.mobile.ui.GlassTabBar
import com.gravbox.mobile.ui.GlassTabItem
import com.gravbox.mobile.ui.GlassTabs
import com.gravbox.mobile.ui.GlassTone
import com.gravbox.mobile.ui.GravBoxColors
import com.gravbox.mobile.ui.GravBoxTheme
import com.gravbox.mobile.ui.LocalContentBackdrop
import com.gravbox.mobile.ui.LocalFrostedBackdrop
import com.gravbox.mobile.ui.LocalScrollHub
import com.gravbox.mobile.ui.LocalSharpBackdrop
import com.gravbox.mobile.ui.LocalTr
import com.gravbox.mobile.ui.PanelGap
import com.gravbox.mobile.ui.PhoneServerScreen
import com.gravbox.mobile.ui.PhoneServerSubTab
import com.gravbox.mobile.ui.PreBakedLiquidSilkWallpaper
import com.gravbox.mobile.ui.ScreenHPad
import com.gravbox.mobile.ui.ScrollInvalidationHub
import com.gravbox.mobile.ui.Tr
import com.gravbox.mobile.ui.crystalControl
import com.gravbox.mobile.ui.glassContentTransform
import com.gravbox.mobile.ui.liquidBackdropSource
import com.gravbox.mobile.ui.liquidPress
import com.gravbox.mobile.ui.rememberLiquidBackdrop
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

class MainActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge(
            statusBarStyle = SystemBarStyle.light(
                android.graphics.Color.TRANSPARENT,
                android.graphics.Color.TRANSPARENT,
            ),
            navigationBarStyle = SystemBarStyle.light(
                android.graphics.Color.TRANSPARENT,
                android.graphics.Color.TRANSPARENT,
            ),
        )
        WindowCompat.getInsetsController(window, window.decorView).apply {
            isAppearanceLightStatusBars = true
            isAppearanceLightNavigationBars = true
        }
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

@Composable
private fun GravBoxMainScreen() {
    val context = LocalContext.current
    val density = LocalDensity.current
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
    val activePeripheralTab = peripheralTabs[peripheralTabIndex.coerceIn(0, peripheralTabs.lastIndex)]
    val activeServerTab = serverTabs[serverTabIndex.coerceIn(0, serverTabs.lastIndex)]

    val imeVisible = WindowInsets.ime.getBottom(density) > 0
    val navBottom = WindowInsets.navigationBars.asPaddingValues().calculateBottomPadding()
    val topClearance = 4.dp
    val bottomClearance = if (imeVisible) 16.dp else GlassDockClearance + navBottom

    val sharpBackdrop = rememberLiquidBackdrop()
    val frostedBackdrop = rememberLiquidBackdrop()
    val contentBackdrop = rememberLiquidBackdrop()
    val scrollHub = remember { ScrollInvalidationHub() }

    LaunchedEffect(Unit) {
        localNodeState = LocalServerClient.fetchState(refreshEnv = false)
    }

    LaunchedEffect(selectedModeIndex, peripheralTabIndex, serverTabIndex) {
        scrollHub.notifyScrolled(0)
    }

    val peripheralDotColor = when {
        config.paused -> GravBoxColors.Danger
        runtime.connectionState == ConnectionState.CONNECTED -> GravBoxColors.Success
        runtime.connectionState == ConnectionState.CONNECTING ||
            runtime.connectionState == ConnectionState.PAIRING -> GravBoxColors.Warning
        else -> null
    }
    val serverDotColor = when {
        localNodeState.reachable && localNodeState.server.running -> GravBoxColors.Success
        localNodeState.reachable -> GravBoxColors.Warning
        else -> null
    }

    val (statusLabel, statusColor, statusBreathing) = if (selectedMode == AppMode.PERIPHERAL) {
        when {
            config.paused -> Triple(tr.badgePaused, GravBoxColors.Danger, false)
            runtime.connectionState == ConnectionState.CONNECTED ->
                Triple(tr.t("Online", "在线"), GravBoxColors.Success, true)
            runtime.connectionState == ConnectionState.CONNECTING ||
                runtime.connectionState == ConnectionState.PAIRING ->
                Triple(tr.t("Syncing", "连接中"), GravBoxColors.Warning, true)
            runtime.connectionState == ConnectionState.REVOKED ->
                Triple(tr.t("Revoked", "已吊销"), GravBoxColors.Danger, false)
            runtime.connectionState == ConnectionState.ERROR ->
                Triple(tr.t("Error", "异常"), GravBoxColors.Warning, false)
            else -> Triple(tr.t("Offline", "离线"), GravBoxColors.Neutral, false)
        }
    } else {
        when {
            localNodeState.reachable && localNodeState.server.running ->
                Triple(tr.pillBotRunning, GravBoxColors.Success, true)
            localNodeState.reachable ->
                Triple(tr.pillEngineReady, GravBoxColors.Warning, false)
            else -> Triple(tr.pillEngineOff, GravBoxColors.Neutral, false)
        }
    }

    CompositionLocalProvider(
        LocalTr provides tr,
        LocalSharpBackdrop provides sharpBackdrop,
        LocalFrostedBackdrop provides frostedBackdrop,
        LocalContentBackdrop provides contentBackdrop,
        LocalScrollHub provides scrollHub,
    ) {
        Box(modifier = Modifier.fillMaxSize()) {
            // Layer 0: Pre-bake serene Pearl-Aurora silk backdrop ONCE (sharp + pre-blurred 22dp)
            PreBakedLiquidSilkWallpaper(
                sharpBackdrop = sharpBackdrop,
                frostedBackdrop = frostedBackdrop,
            )

            Column(
                modifier = Modifier
                    .fillMaxSize()
                    .statusBarsPadding(),
            ) {
                // Static top header OUTSIDE contentBackdrop -> breathing dot NEVER re-records contentBackdrop!
                Row(
                    modifier = Modifier
                        .fillMaxWidth()
                        .padding(horizontal = ScreenHPad, vertical = 10.dp),
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.SpaceBetween,
                ) {
                    Text(
                        text = "GravBox",
                        fontSize = 24.sp,
                        fontWeight = FontWeight.Bold,
                        color = GravBoxColors.TextPrimary,
                        maxLines = 1,
                    )
                    Row(
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.spacedBy(8.dp),
                    ) {
                        GlassStatusCapsule(
                            label = statusLabel,
                            color = statusColor,
                            breathing = statusBreathing,
                        )
                        LanguageGlassPill(
                            zh = tr.zh,
                            onToggle = {
                                setLanguage(if (tr.zh) NodeConfig.LANG_EN else NodeConfig.LANG_ZH)
                            },
                        )
                    }
                }

                // Static top 2-mode crystal switcher (observeScroll = false -> 0ms redraw during scroll!)
                GlassTabs(
                    items = listOf(tr.bigTabPeripheral, tr.bigTabPhoneServer),
                    icons = listOf(Icons.Rounded.PhoneAndroid, Icons.Rounded.Dns),
                    dotColors = listOf(peripheralDotColor, serverDotColor),
                    selectedIndex = selectedMode.ordinal,
                    onSelect = { selectedModeIndex = it },
                    modifier = Modifier.padding(horizontal = ScreenHPad),
                )

                Spacer(modifier = Modifier.height(10.dp))

                // ONLY the scrollable viewport records into contentBackdrop for the floating bottom GlassTabBar!
                var viewportCoords by remember { mutableStateOf<LayoutCoordinates?>(null) }
                Box(
                    modifier = Modifier
                        .weight(1f)
                        .fillMaxWidth()
                        .imePadding()
                        .clipToBounds()
                        .onGloballyPositioned { coords ->
                            if (coords.isAttached) viewportCoords = coords
                        }
                        .liquidBackdropSource(contentBackdrop, observeScroll = true)
                        .drawBehind {
                            if (sharpBackdrop.recordedSize.width > 0) {
                                val srcCoords = sharpBackdrop.coordinates
                                val myCoords = viewportCoords
                                val offsetY = if (srcCoords != null && srcCoords.isAttached && myCoords != null && myCoords.isAttached) {
                                    runCatching { srcCoords.localPositionOf(myCoords, Offset.Zero).y }.getOrDefault(0f)
                                } else {
                                    0f
                                }
                                translate(top = -offsetY) {
                                    drawLayer(sharpBackdrop.graphicsLayer)
                                }
                            }
                        },
                ) {
                        AnimatedContent(
                            targetState = selectedMode,
                            transitionSpec = {
                                glassContentTransform(forward = targetState.ordinal >= initialState.ordinal)
                            },
                            label = "appModeSwitch",
                        ) { mode ->
                            when (mode) {
                                AppMode.PERIPHERAL -> {
                                    AnimatedContent(
                                        targetState = activePeripheralTab,
                                        transitionSpec = {
                                            glassContentTransform(
                                                forward = targetState.ordinal >= initialState.ordinal,
                                            )
                                        },
                                        label = "peripheralSubTabSwitch",
                                    ) { tab ->
                                        when (tab) {
                                            PeripheralSubTab.CONNECT -> PeripheralConnectTab(
                                                context = context,
                                                config = config,
                                                runtime = runtime,
                                                accEnabled = accEnabled,
                                                notifEnabled = notifEnabled,
                                                topClearance = topClearance,
                                                bottomClearance = bottomClearance,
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
                                                        it.copy(
                                                            deviceName = newName.ifBlank {
                                                                NodeConfig.defaultDeviceName()
                                                            },
                                                        )
                                                    }
                                                },
                                            )

                                            PeripheralSubTab.PERMS -> PermissionsTab(
                                                context = context,
                                                config = config,
                                                topClearance = topClearance,
                                                bottomClearance = bottomClearance,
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
                                                topClearance = topClearance,
                                                bottomClearance = bottomClearance,
                                                onClear = { app.auditStore.clear() },
                                            )
                                        }
                                    }
                                }

                                AppMode.PHONE_SERVER -> {
                                    PhoneServerScreen(
                                        context = context,
                                        activeSubTab = activeServerTab,
                                        initialNodeState = localNodeState,
                                        topClearance = topClearance,
                                        bottomClearance = bottomClearance,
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

            // Hero floating water-clear iOS 26 AGSL Liquid Glass bottom dock
            AnimatedVisibility(
                visible = !imeVisible,
                enter = slideInVertically(initialOffsetY = { it }) + fadeIn(tween(180)),
                exit = slideOutVertically(targetOffsetY = { it }) + fadeOut(tween(120)),
                modifier = Modifier.align(Alignment.BottomCenter),
            ) {
                Box(
                    modifier = Modifier
                        .navigationBarsPadding()
                        .padding(bottom = 14.dp),
                    contentAlignment = Alignment.Center,
                ) {
                    val dockItems = if (selectedMode == AppMode.PERIPHERAL) {
                        peripheralTabs.map { GlassTabItem(it.icon, it.label(tr)) }
                    } else {
                        serverTabs.map { GlassTabItem(it.icon(), it.label(tr)) }
                    }
                    val dockSelected = if (selectedMode == AppMode.PERIPHERAL) {
                        peripheralTabIndex
                    } else {
                        serverTabIndex
                    }
                    GlassTabBar(
                        items = dockItems,
                        selectedIndex = dockSelected,
                        onSelect = { index ->
                            if (selectedMode == AppMode.PERIPHERAL) {
                                peripheralTabIndex = index
                            } else {
                                serverTabIndex = index
                            }
                        },
                    )
                }
            }
        }
    }
}

@Composable
private fun LanguageGlassPill(
    zh: Boolean,
    onToggle: () -> Unit,
    modifier: Modifier = Modifier,
) {
    val interaction = remember { MutableInteractionSource() }
    Row(
        modifier = modifier
            .height(GlassSize.Sm.height)
            .liquidPress(interaction)
            .crystalControl(CapsuleShape, tint = null, elevation = 4.dp, observeScroll = false)
            .clickable(
                interactionSource = interaction,
                indication = null,
                role = Role.Button,
                onClick = onToggle,
            )
            .padding(horizontal = 11.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(3.dp),
    ) {
        Text(
            text = "中",
            fontSize = 12.sp,
            fontWeight = if (zh) FontWeight.Bold else FontWeight.Medium,
            color = if (zh) GravBoxColors.TextPrimary else GravBoxColors.TextSecondary,
        )
        Text(
            text = "/",
            fontSize = 11.sp,
            color = GravBoxColors.TextSecondary,
        )
        Text(
            text = "EN",
            fontSize = 12.sp,
            fontWeight = if (!zh) FontWeight.Bold else FontWeight.Medium,
            color = if (!zh) GravBoxColors.TextPrimary else GravBoxColors.TextSecondary,
        )
    }
}

@Composable
private fun PeripheralConnectTab(
    context: Context,
    config: NodeConfig,
    runtime: NodeRuntimeStatus,
    accEnabled: Boolean,
    notifEnabled: Boolean,
    topClearance: Dp,
    bottomClearance: Dp,
    onTogglePause: (Boolean) -> Unit,
    onUpdateDeviceName: (String) -> Unit,
) {
    val tr = LocalTr.current
    val lifecycleOwner = LocalLifecycleOwner.current
    val scrollState = rememberScrollState()
    val scrollHub = LocalScrollHub.current
    LaunchedEffect(scrollState) {
        snapshotFlow { scrollState.value }.collect { scrollHub?.notifyScrolled(it) }
    }

    var serverUrlInput by rememberSaveable(config.serverWsUrl) {
        mutableStateOf(config.serverWsUrl.ifBlank { "wss://" })
    }
    var pairCodeInput by rememberSaveable { mutableStateOf("") }
    var deviceNameInput by rememberSaveable(config.deviceName) {
        mutableStateOf(config.deviceName)
    }
    var urlError by remember { mutableStateOf<String?>(null) }
    var codeError by remember { mutableStateOf<String?>(null) }
    var urlShakeKey by remember { mutableIntStateOf(0) }
    var codeShakeKey by remember { mutableIntStateOf(0) }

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
            .verticalScroll(scrollState)
            .padding(
                start = ScreenHPad,
                end = ScreenHPad,
                top = topClearance,
                bottom = bottomClearance,
            ),
        verticalArrangement = Arrangement.spacedBy(PanelGap),
    ) {
        // 1. Emergency Control Panel with GlassSlideToConfirm
        GlassPanel(
            containerColor = if (config.paused) GravBoxColors.DangerSoft else GravBoxColors.Panel,
            borderColor = if (config.paused) {
                GravBoxColors.Danger.copy(alpha = 0.35f)
            } else {
                GravBoxColors.PanelBorder
            },
        ) {
            GlassPanelHeader(
                title = if (config.paused) {
                    tr.t("Emergency Stop Active", "急停已生效")
                } else {
                    tr.t("Peripheral Control", "远程控制")
                },
                subtitle = if (config.paused) {
                    tr.t("All remote commands blocked (403)", "所有远程指令已被拦截（403）")
                } else {
                    tr.t("Slide below anytime to block remote control", "随时右滑即可立即拦截远程指令")
                },
                titleColor = if (config.paused) GravBoxColors.Danger else GravBoxColors.TextPrimary,
                badge = {
                    GlassBadge(
                        text = if (config.paused) tr.badgePaused else tr.badgeArmed,
                        color = if (config.paused) GravBoxColors.Danger else GravBoxColors.Success,
                    )
                },
            )

            GlassSlideToConfirm(
                text = if (config.paused) tr.slideToResume else tr.slideToPause,
                tone = if (config.paused) GlassTone.Success else GlassTone.Danger,
                thumbIcon = if (config.paused) Icons.Rounded.PlayArrow else Icons.Rounded.StopCircle,
                tapToConfirm = !config.paused,
                onConfirmed = { onTogglePause(!config.paused) },
            )
        }

        // 2. Gateway Pairing / Connection Panel
        GlassPanel {
            GlassPanelHeader(
                title = if (config.isPaired) {
                    tr.t("Gateway Connection", "网关连接")
                } else {
                    tr.t("Pair Gateway", "配对网关")
                },
                subtitle = if (config.isPaired) {
                    config.deviceName
                } else {
                    tr.t("Send /phone pair in Feishu for a 5-min code", "飞书发送 /phone pair 获取配对码")
                },
            )

            AnimatedVisibility(
                visible = runtime.lastError.isNotBlank(),
                enter = expandVertically() + fadeIn(),
                exit = shrinkVertically() + fadeOut(),
            ) {
                GlassBanner(
                    message = runtime.lastError,
                    color = GravBoxColors.Danger,
                    icon = Icons.Rounded.ErrorOutline,
                )
            }

            if (config.isPaired) {
                Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    GlassKeyValueRow(
                        label = tr.t("Gateway", "网关地址"),
                        value = config.serverWsUrl,
                        monospace = true,
                    )
                    GlassHairline()
                    GlassKeyValueRow(
                        label = tr.t("Device ID", "设备 ID"),
                        value = config.deviceId,
                        monospace = true,
                    )
                    if (config.deviceLabel.isNotBlank()) {
                        GlassHairline()
                        GlassKeyValueRow(
                            label = tr.t("Label", "标签"),
                            value = config.deviceLabel,
                        )
                    }
                    GlassHairline()
                    GlassKeyValueRow(
                        label = tr.t("Auth Token", "认证令牌"),
                        value = tr.t("Redacted", "已私密保存"),
                        valueColor = GravBoxColors.Success,
                    )
                }

                GlassHairline()

                Row(
                    modifier = Modifier.fillMaxWidth(),
                    verticalAlignment = Alignment.Bottom,
                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                ) {
                    GlassInput(
                        value = deviceNameInput,
                        onValueChange = { deviceNameInput = it },
                        label = tr.t("Display Name", "显示名称"),
                        modifier = Modifier.weight(1f),
                    )
                    GlassButton(
                        text = tr.t("Save", "保存"),
                        onClick = { onUpdateDeviceName(deviceNameInput.trim()) },
                        size = GlassSize.Lg,
                        tone = GlassTone.Clear,
                    )
                }

                val isConnectedOrBusy = runtime.connectionState == ConnectionState.CONNECTED ||
                    runtime.connectionState == ConnectionState.CONNECTING
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                ) {
                    GlassActionButton(
                        text = if (isConnectedOrBusy) {
                            tr.t("Disconnect", "断开")
                        } else {
                            tr.t("Connect", "连接")
                        },
                        icon = if (isConnectedOrBusy) Icons.Rounded.LinkOff else Icons.Rounded.Link,
                        tone = GlassTone.Primary,
                        onClick = {
                            if (isConnectedOrBusy) {
                                GravBoxNodeService.startDisconnect(context)
                            } else {
                                GravBoxNodeService.startConnect(context)
                            }
                        },
                        modifier = Modifier.weight(1.25f),
                    )
                    GlassButton(
                        text = tr.t("Unpair", "解除配对"),
                        onClick = { GravBoxNodeService.startUnpair(context) },
                        size = GlassSize.Lg,
                        tone = GlassTone.Clear,
                        contentColor = GravBoxColors.Danger,
                        modifier = Modifier.weight(1f),
                    )
                }
            } else {
                GlassInput(
                    value = serverUrlInput,
                    onValueChange = {
                        serverUrlInput = it
                        urlError = null
                    },
                    label = tr.t("Gateway WebSocket URL", "网关地址"),
                    placeholder = "wss://gateway.example/ws",
                    errorText = urlError,
                    shakeKey = urlShakeKey,
                    monospace = true,
                )

                AnimatedVisibility(visible = GravBoxProtocol.isCleartextNonLocal(serverUrlInput)) {
                    GlassBanner(
                        message = tr.t(
                            "ws:// is unencrypted. Use wss:// outside localhost/VPN.",
                            "ws:// 未加密，非本机或 VPN 环境请改用 wss://。",
                        ),
                        color = GravBoxColors.Warning,
                        icon = Icons.Rounded.Warning,
                    )
                }

                GlassInput(
                    value = pairCodeInput,
                    onValueChange = {
                        pairCodeInput = it.uppercase(Locale.US)
                        codeError = null
                    },
                    label = tr.t("Pair Code", "配对码"),
                    placeholder = "GB-XXXX-XXXX",
                    errorText = codeError,
                    shakeKey = codeShakeKey,
                    monospace = true,
                )

                GlassInput(
                    value = deviceNameInput,
                    onValueChange = { deviceNameInput = it },
                    label = tr.t("Device Name", "设备名称"),
                )

                val isPairing = runtime.connectionState == ConnectionState.PAIRING
                GlassActionButton(
                    text = if (isPairing) tr.t("Pairing…", "配对中…") else tr.t("Pair & Connect", "配对并连接"),
                    icon = Icons.Rounded.Link,
                    tone = GlassTone.Primary,
                    loading = isPairing,
                    enabled = !isPairing,
                    onClick = {
                        val cleanUrl = serverUrlInput.trim()
                        val cleanCode = pairCodeInput.trim()
                        var invalid = false
                        if (cleanUrl.isBlank() || cleanUrl == "wss://" || cleanUrl == "ws://") {
                            urlError = tr.t("Enter gateway WebSocket URL", "请输入完整的网关地址")
                            urlShakeKey++
                            invalid = true
                        }
                        if (cleanCode.isBlank()) {
                            codeError = tr.t("Enter pair code (GB-XXXX-XXXX)", "请输入配对码")
                            codeShakeKey++
                            invalid = true
                        }
                        if (!invalid) {
                            GravBoxNodeService.startPair(
                                context = context,
                                serverUrl = cleanUrl,
                                pairCode = cleanCode,
                                deviceName = deviceNameInput,
                            )
                        }
                    },
                    modifier = Modifier.fillMaxWidth(),
                )
            }
        }

        // 3. Android System Bridges Panel (plain white grouped iOS list)
        GlassPanel(verticalSpacing = 10.dp) {
            GlassPanelHeader(
                title = tr.t("System Bridges", "系统授权"),
                subtitle = tr.t("Required OS services for remote actions", "远程操控所需的系统服务"),
                trailing = {
                    GlassIconButton(
                        icon = Icons.Rounded.OpenInNew,
                        contentDescription = tr.t("App Info", "应用信息"),
                        size = GlassSize.Sm,
                        onClick = { openAppDetailsSettings(context) },
                    )
                },
            )

            GlassHairline()

            SystemBridgeItem(
                icon = Icons.Rounded.AccessibilityNew,
                title = tr.t("Accessibility", "无障碍服务"),
                subtitle = tr.t("Screen view, UI tree, tap & text", "截屏、界面结构、点击与输入"),
                enabled = accEnabled,
                buttonText = tr.t("Open", "开启"),
                onClick = { openSystemSettings(context, Settings.ACTION_ACCESSIBILITY_SETTINGS) },
            )

            GlassHairline(startIndent = 42.dp)

            SystemBridgeItem(
                icon = Icons.Rounded.Notifications,
                title = tr.t("Notifications", "通知读取"),
                subtitle = tr.t("Read recent notifications (cap 50)", "读取最近 50 条内存通知"),
                enabled = notifEnabled,
                buttonText = tr.t("Open", "开启"),
                onClick = { openSystemSettings(context, Settings.ACTION_NOTIFICATION_LISTENER_SETTINGS) },
            )

            GlassHairline(startIndent = 42.dp)

            SystemBridgeItem(
                icon = Icons.Rounded.PhoneAndroid,
                title = tr.t("Background Pop-ups", "后台弹出界面"),
                subtitle = tr.t("MIUI / ColorOS / OriginOS app launch", "小米/OPPO/vivo 后台拉起应用"),
                enabled = false,
                showStatus = false,
                buttonText = tr.t("Settings", "设置"),
                onClick = { openOemPopupPermissionSettings(context) },
            )

            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
                GlassHairline(startIndent = 42.dp)
                SystemBridgeItem(
                    icon = Icons.Rounded.Info,
                    title = tr.t("Status Notification", "状态通知"),
                    subtitle = tr.t("Persistent Quick Pause bar", "常驻快捷暂停通知栏"),
                    enabled = postNotifGranted,
                    buttonText = if (postNotifGranted) tr.t("Done", "已开") else tr.t("Grant", "授权"),
                    onClick = {
                        if (!postNotifGranted) {
                            postNotifLauncher.launch(Manifest.permission.POST_NOTIFICATIONS)
                        } else {
                            openAppDetailsSettings(context)
                        }
                    },
                )
            }
        }

        // 4. Collapsible Diagnostics Disclosure (clutter folded cleanly out of main flow)
        GlassDisclosure(
            title = tr.t("Device Diagnostics", "设备诊断与侧载说明"),
            subtitle = "Android ${Build.VERSION.RELEASE} · API ${Build.VERSION.SDK_INT} · v${GravBoxProtocol.APP_VERSION}",
            icon = Icons.Rounded.Info,
            iconTint = GravBoxColors.Primary,
        ) {
            GlassHairline()
            GlassKeyValueRow(tr.t("Platform", "平台"), GravBoxProtocol.PLATFORM, monospace = true)
            GlassHairline()
            GlassKeyValueRow(tr.t("App Version", "应用版本"), GravBoxProtocol.APP_VERSION, monospace = true)
            GlassHairline()
            GlassKeyValueRow(
                tr.t("Screenshot API", "截屏能力"),
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
                    tr.t("Supported", "支持")
                } else {
                    tr.t("Unsupported", "不支持")
                },
            )
            GlassHairline()
            GlassKeyValueRow(
                tr.t("Foreground Service", "前台服务"),
                if (runtime.serviceRunning) tr.t("Running", "运行中") else tr.t("Stopped", "已停止"),
            )
            GlassHairline()
            GlassKeyValueRow(
                tr.t("Accessibility Bridge", "无障碍桥接"),
                if (accEnabled) tr.t("Connected", "已连接") else tr.t("Disabled", "未开启"),
            )
            GlassHairline()
            GlassKeyValueRow(
                tr.t("Notification Buffer", "通知缓存"),
                if (notifEnabled) {
                    "${GravBoxNotificationService.bufferedCount()}/${GravBoxNotificationService.MAX_BUFFER_SIZE}"
                } else {
                    tr.t("Disabled", "未开启")
                },
                monospace = notifEnabled,
            )
            GlassHairline()
            GlassKeyValueRow(
                tr.t("Last Pong", "最近心跳"),
                if (runtime.lastPongTs > 0L) runtime.lastPongTs.toString() else tr.t("None", "暂无"),
                monospace = runtime.lastPongTs > 0L,
            )
            GlassHairline()
            Text(
                text = tr.t(
                    "Android 13–15 sideload tip: if toggles are grayed out, open App Info → ⋮ → Allow restricted settings.",
                    "Android 13–15 侧载提示：若开关灰色，进入「应用信息」→ 右上角 ⋮ →「允许受限制的设置」。",
                ),
                fontSize = 12.sp,
                lineHeight = 17.sp,
                color = GravBoxColors.TextSecondary,
            )
            GlassButton(
                text = tr.t("Open App Info", "打开应用信息"),
                icon = Icons.Rounded.OpenInNew,
                size = GlassSize.Sm,
                tone = GlassTone.Clear,
                onClick = { openAppDetailsSettings(context) },
            )
        }
    }
}

@Composable
private fun SystemBridgeItem(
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
    GlassListRow(
        title = title,
        subtitle = subtitle,
        icon = icon,
        iconTint = accent,
        trailing = {
            if (showStatus && enabled) {
                Icon(
                    imageVector = Icons.Rounded.CheckCircle,
                    contentDescription = null,
                    tint = GravBoxColors.Success,
                    modifier = Modifier.size(20.dp),
                )
            }
            GlassButton(
                text = buttonText,
                onClick = onClick,
                size = GlassSize.Sm,
                tone = if (showStatus && !enabled) GlassTone.Primary else GlassTone.Clear,
                contentColor = if (showStatus && enabled) GravBoxColors.TextSecondary else null,
            )
        },
    )
}

@Composable
private fun PermissionsTab(
    context: Context,
    config: NodeConfig,
    topClearance: Dp,
    bottomClearance: Dp,
    onTogglePermission: (String, Boolean) -> Unit,
) {
    val tr = LocalTr.current
    val lifecycleOwner = LocalLifecycleOwner.current
    val scrollState = rememberScrollState()
    val scrollHub = LocalScrollHub.current
    LaunchedEffect(scrollState) {
        snapshotFlow { scrollState.value }.collect { scrollHub?.notifyScrolled(it) }
    }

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
            .verticalScroll(scrollState)
            .padding(
                start = ScreenHPad,
                end = ScreenHPad,
                top = topClearance,
                bottom = bottomClearance,
            ),
        verticalArrangement = Arrangement.spacedBy(PanelGap),
    ) {
        GlassSectionCaption(
            text = tr.t(
                "Verified locally on device · disabled items reject with 403",
                "本机实时校验 · 关闭项立即以 403 拦截",
            ),
        )

        // Single clean iOS grouped settings panel
        GlassPanel(verticalSpacing = 12.dp) {
            PermissionRow(
                title = tr.t("Screen View", "屏幕查看"),
                subtitle = tr.t("Screenshots (API 30+) & UI hierarchy", "截屏与读取界面结构"),
                checked = perms.screen,
                onCheckedChange = { onTogglePermission("screen", it) },
            )
            GlassHairline()

            PermissionRow(
                title = tr.t("Touch & Input", "点击与输入"),
                subtitle = tr.t("Tap, swipe, text, keys, open app & clip", "点击、滑动、输入、按键与拉起应用"),
                checked = perms.input,
                onCheckedChange = { onTogglePermission("input", it) },
            )
            GlassHairline()

            PermissionRow(
                title = tr.t("Notifications & Clipboard", "通知与剪贴板"),
                subtitle = tr.t("Recent notifications (50) & clipboard read", "读取最近 50 条通知与剪贴板"),
                checked = perms.notify,
                onCheckedChange = { onTogglePermission("notify", it) },
            )
            GlassHairline()

            PermissionRow(
                title = tr.t("SMS Inbox", "短信读取"),
                subtitle = tr.t("Requires both toggle and READ_SMS", "需本开关与安卓短信权限同时开启"),
                checked = perms.sms,
                highSensitivity = true,
                onCheckedChange = { onTogglePermission("sms", it) },
                extraActionLabel = if (perms.sms && !smsRuntimeGranted) {
                    tr.t("Grant READ_SMS", "授予短信权限")
                } else {
                    null
                },
                onExtraAction = { smsPermissionLauncher.launch(Manifest.permission.READ_SMS) },
            )
            GlassHairline()

            PermissionRow(
                title = tr.t("Camera", "相机拍照"),
                subtitle = tr.t("Headless background capture returns 501", "后台无界面拍照安全返回 501"),
                checked = perms.camera,
                onCheckedChange = { onTogglePermission("camera", it) },
            )
            GlassHairline()

            PermissionRow(
                title = tr.t("Location", "GPS 定位"),
                subtitle = tr.t("Cached or fresh fix when location granted", "需本开关与安卓定位权限同时开启"),
                checked = perms.location,
                onCheckedChange = { onTogglePermission("location", it) },
                extraActionLabel = if (perms.location && !locRuntimeGranted) {
                    tr.t("Grant Location", "授予定位权限")
                } else {
                    null
                },
                onExtraAction = { locPermissionLauncher.launch(Manifest.permission.ACCESS_FINE_LOCATION) },
            )
        }
    }
}

@Composable
private fun PermissionRow(
    title: String,
    subtitle: String,
    checked: Boolean,
    onCheckedChange: (Boolean) -> Unit,
    highSensitivity: Boolean = false,
    extraActionLabel: String? = null,
    onExtraAction: (() -> Unit)? = null,
) {
    val tr = LocalTr.current
    Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
        GlassListRow(
            title = title,
            subtitle = subtitle,
            titleBadge = if (highSensitivity) {
                {
                    GlassBadge(
                        text = tr.t("SENSITIVE", "高敏"),
                        color = GravBoxColors.Danger,
                    )
                }
            } else {
                null
            },
            trailing = {
                GlassSwitch(
                    checked = checked,
                    onCheckedChange = onCheckedChange,
                )
            },
        )
        AnimatedVisibility(
            visible = extraActionLabel != null && onExtraAction != null,
            enter = expandVertically() + fadeIn(),
            exit = shrinkVertically() + fadeOut(),
        ) {
            if (extraActionLabel != null && onExtraAction != null) {
                GlassButton(
                    text = extraActionLabel,
                    onClick = onExtraAction,
                    size = GlassSize.Sm,
                    tone = GlassTone.Primary,
                )
            }
        }
    }
}

@Composable
private fun AuditTab(
    entries: List<AuditEntry>,
    topClearance: Dp,
    bottomClearance: Dp,
    onClear: () -> Unit,
) {
    val tr = LocalTr.current
    val formatter = remember { SimpleDateFormat("HH:mm:ss", Locale.US) }
    val listState = rememberLazyListState()
    val scrollHub = LocalScrollHub.current
    LaunchedEffect(listState) {
        snapshotFlow {
            listState.firstVisibleItemIndex * 240 + listState.firstVisibleItemScrollOffset
        }.collect { scrollHub?.notifyScrolled(it) }
    }

    Column(
        modifier = Modifier
            .fillMaxSize()
            .padding(horizontal = ScreenHPad),
    ) {
        Row(
            modifier = Modifier
                .fillMaxWidth()
                .padding(top = topClearance, bottom = 12.dp),
            horizontalArrangement = Arrangement.SpaceBetween,
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Column {
                Text(
                    text = tr.t("Audit Log", "操作审计"),
                    fontSize = 18.sp,
                    fontWeight = FontWeight.SemiBold,
                    color = GravBoxColors.TextPrimary,
                )
                Text(
                    text = tr.t("${entries.size} entries · cap 500", "共 ${entries.size} 条 · 上限 500"),
                    fontSize = 13.sp,
                    color = GravBoxColors.TextSecondary,
                )
            }
            GlassIconButton(
                icon = Icons.Rounded.DeleteOutline,
                contentDescription = tr.t("Clear audit log", "清空审计日志"),
                size = GlassSize.Md,
                enabled = entries.isNotEmpty(),
                iconTint = GravBoxColors.Danger,
                onClick = onClear,
            )
        }

        if (entries.isEmpty()) {
            Box(
                modifier = Modifier
                    .fillMaxWidth()
                    .weight(1f)
                    .padding(bottom = bottomClearance),
                contentAlignment = Alignment.Center,
            ) {
                Column(
                    horizontalAlignment = Alignment.CenterHorizontally,
                    verticalArrangement = Arrangement.spacedBy(8.dp),
                ) {
                    Icon(
                        imageVector = Icons.Rounded.History,
                        contentDescription = null,
                        tint = GravBoxColors.TextTertiary,
                        modifier = Modifier.size(32.dp),
                    )
                    Text(
                        text = tr.t("No commands recorded yet.", "暂无操作记录。"),
                        fontSize = 14.sp,
                        color = GravBoxColors.TextSecondary,
                    )
                }
            }
        } else {
            LazyColumn(
                state = listState,
                modifier = Modifier
                    .fillMaxWidth()
                    .weight(1f),
                contentPadding = PaddingValues(bottom = bottomClearance),
                verticalArrangement = Arrangement.spacedBy(10.dp),
            ) {
                items(entries, key = { it.id }) { entry ->
                    AuditEntryPanel(entry = entry, timeText = formatter.format(Date(entry.timestampMs)))
                }
            }
        }
    }
}

@Composable
private fun AuditEntryPanel(entry: AuditEntry, timeText: String) {
    val tr = LocalTr.current
    val badgeColor = when (entry.status) {
        AuditStatus.ALLOWED -> GravBoxColors.Success
        AuditStatus.BLOCKED -> GravBoxColors.Danger
        AuditStatus.FAILED -> GravBoxColors.Warning
        AuditStatus.INFO -> GravBoxColors.Primary
    }
    val statusText = when (entry.status) {
        AuditStatus.ALLOWED -> tr.t("Allowed", "允许")
        AuditStatus.BLOCKED -> tr.t("Blocked", "拦截")
        AuditStatus.FAILED -> tr.t("Failed", "失败")
        AuditStatus.INFO -> tr.t("Info", "信息")
    }

    GlassPanel(
        contentPadding = PaddingValues(horizontal = 14.dp, vertical = 12.dp),
        verticalSpacing = 6.dp,
    ) {
        Row(
            modifier = Modifier.fillMaxWidth(),
            horizontalArrangement = Arrangement.SpaceBetween,
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Row(
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(8.dp),
                modifier = Modifier.weight(1f),
            ) {
                Box(
                    modifier = Modifier
                        .size(8.dp)
                        .clip(CircleShape)
                        .background(badgeColor),
                )
                Text(
                    text = entry.action,
                    fontSize = 14.sp,
                    fontWeight = FontWeight.SemiBold,
                    fontFamily = FontFamily.Monospace,
                    color = GravBoxColors.TextPrimary,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis,
                )
            }
            Spacer(modifier = Modifier.width(8.dp))
            GlassBadge(text = statusText, color = badgeColor)
        }

        val metaLine = buildString {
            append(timeText)
            if (entry.code > 0) append(" · ${entry.code}")
            if (entry.durationMs > 0) append(" · ${entry.durationMs}ms")
            if (entry.summary.isNotBlank()) append(" · ${entry.summary}")
        }
        Text(
            text = metaLine,
            fontSize = 12.sp,
            color = GravBoxColors.TextSecondary,
            maxLines = 2,
            overflow = TextOverflow.Ellipsis,
        )

        if (entry.detail.isNotBlank()) {
            Text(
                text = entry.detail,
                fontSize = 12.sp,
                color = if (entry.status == AuditStatus.BLOCKED || entry.status == AuditStatus.FAILED) {
                    badgeColor
                } else {
                    GravBoxColors.Warning
                },
            )
        }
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
