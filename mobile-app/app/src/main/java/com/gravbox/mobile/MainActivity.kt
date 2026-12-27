package com.gravbox.mobile

import android.Manifest
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.graphics.Color
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.provider.Settings
import android.text.InputType
import android.text.TextUtils
import android.util.TypedValue
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.view.ViewTreeObserver
import android.widget.EditText
import android.widget.FrameLayout
import android.widget.HorizontalScrollView
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import androidx.activity.result.contract.ActivityResultContracts
import androidx.appcompat.app.AppCompatActivity
import androidx.core.content.ContextCompat
import androidx.core.view.ViewCompat
import androidx.core.view.WindowCompat
import androidx.core.view.WindowInsetsCompat
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.lifecycleScope
import androidx.lifecycle.repeatOnLifecycle
import com.gravbox.mobile.data.AppUpdateChecker
import com.gravbox.mobile.data.AuditEntry
import com.gravbox.mobile.data.AuditStatus
import com.gravbox.mobile.data.LocalServerClient
import com.gravbox.mobile.data.NodeConfig
import com.gravbox.mobile.data.ReleaseInfo
import com.gravbox.mobile.data.UpdateCheckResult
import com.gravbox.mobile.data.UpdateDownloadResult
import com.gravbox.mobile.protocol.GravBoxProtocol
import com.gravbox.mobile.service.ConnectionState
import com.gravbox.mobile.service.GravBoxAccessibilityService
import com.gravbox.mobile.service.GravBoxNodeService
import com.gravbox.mobile.service.GravBoxNotificationService
import com.gravbox.mobile.service.NodeRuntimeStatus
import com.gravbox.mobile.ui.GravBoxBackdropStyle
import com.gravbox.mobile.ui.GravBoxBackdropView
import com.gravbox.mobile.ui.GravBoxViewKit
import com.gravbox.mobile.ui.PhoneServerController
import com.gravbox.mobile.ui.PhoneServerSubTab
import com.gravbox.mobile.ui.Tr
import dev.liquidglass.components.GlassButton
import dev.liquidglass.components.GlassButtonSize
import dev.liquidglass.components.GlassDialog
import dev.liquidglass.components.GlassInput
import dev.liquidglass.components.GlassSlideToConfirm
import dev.liquidglass.components.GlassSweep
import dev.liquidglass.components.GlassSweepDirection
import dev.liquidglass.components.GlassSwitch
import dev.liquidglass.components.GlassTabBar
import dev.liquidglass.components.GlassTabItem
import dev.liquidglass.components.GlassTabs
import dev.liquidglass.components.GlassToaster
import dev.liquidglass.core.GlassBackdropLayout
import dev.liquidglass.core.GlassConfig
import dev.liquidglass.core.GlassIconType
import dev.liquidglass.core.GlassSurface
import dev.liquidglass.core.glassDp
import dev.liquidglass.core.glassDpPx
import dev.liquidglass.core.withAlpha
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

private enum class AppMode {
    PERIPHERAL,
    PHONE_SERVER,
}

private enum class PeripheralSubTab {
    CONNECT,
    PERMS,
    AUDIT,
}

class MainActivity : AppCompatActivity() {

    private lateinit var backdropLayout: GlassBackdropLayout
    private lateinit var backdropCanvas: GravBoxBackdropView
    private lateinit var pageScroll: ScrollView
    private lateinit var pageContainer: LinearLayout
    private lateinit var headerTopSlot: FrameLayout
    private lateinit var modeTabs: GlassTabs
    private lateinit var contentContainer: LinearLayout
    private lateinit var topScrim: View
    private lateinit var bottomScrim: View
    private lateinit var tabBar: GlassTabBar
    private lateinit var serverController: PhoneServerController

    private var statusPillContainer: FrameLayout? = null

    private var currentMode: AppMode = AppMode.PERIPHERAL
    private var peripheralSubTab: PeripheralSubTab = PeripheralSubTab.CONNECT
    private var serverSubTab: PhoneServerSubTab = PhoneServerSubTab.SETUP
    private var diagnosticsExpanded: Boolean = false
    private var pauseTransitioning: Boolean = false

    // Preserved form drafts across theme/tab/flow rebuilds
    private var serverUrlDraft: String = ""
    private var pairCodeDraft: String = ""
    private var deviceNameDraft: String = ""
    private var urlError: String? = null
    private var codeError: String? = null

    // Live state snapshots
    private var currentConfig: NodeConfig = NodeConfig()
    private var currentRuntime: NodeRuntimeStatus = NodeRuntimeStatus()
    private var currentAuditEntries: List<AuditEntry> = emptyList()
    private var accEnabled: Boolean = false
    private var notifEnabled: Boolean = false
    private var postNotifGranted: Boolean = true
    private var smsRuntimeGranted: Boolean = false
    private var locRuntimeGranted: Boolean = false

    // Update checker state
    private var isCheckingUpdate: Boolean = false
    private var lastUpdateResult: UpdateCheckResult? = null
    private var availableUpdate: ReleaseInfo? = null

    // Insets tracking
    private var systemTopInset: Int = 0
    private var systemBottomInset: Int = 0
    private var imeBottomInset: Int = 0

    private val surfaces = listOf(
        GlassSurface.HYBRID,
        GlassSurface.LIQUID,
        GlassSurface.CLEAR,
        GlassSurface.FROSTED,
    )

    private val auditTimeFormatter = SimpleDateFormat("HH:mm:ss", Locale.US)

    private val postNotifLauncher = registerForActivityResult(
        ActivityResultContracts.RequestPermission(),
    ) { granted ->
        postNotifGranted = granted
        renderPage(force = true)
    }

    private val smsPermLauncher = registerForActivityResult(
        ActivityResultContracts.RequestPermission(),
    ) { granted ->
        smsRuntimeGranted = granted
        renderPage(force = true)
    }

    private val locPermLauncher = registerForActivityResult(
        ActivityResultContracts.RequestPermission(),
    ) { granted ->
        locRuntimeGranted = granted
        renderPage(force = true)
    }

    private val termuxPermLauncher = registerForActivityResult(
        ActivityResultContracts.RequestPermission(),
    ) { granted ->
        serverController.onTermuxPermissionResult(granted)
    }

    private val app: GravBoxApp
        get() = GravBoxApp.instance

    private val tr: Tr
        get() = Tr(zh = currentConfig.language == NodeConfig.LANG_ZH)

    companion object {
        private const val STATE_MODE = "gb_mode"
        private const val STATE_PERIPH_TAB = "gb_periph_tab"
        private const val STATE_SERVER_TAB = "gb_server_tab"
        private const val STATE_DIAG_OPEN = "gb_diag_open"
        private const val STATE_URL_DRAFT = "gb_url_draft"
        private const val STATE_CODE_DRAFT = "gb_code_draft"
        private const val STATE_NAME_DRAFT = "gb_name_draft"
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        WindowCompat.setDecorFitsSystemWindows(window, false)

        currentConfig = app.configStore.current
        currentRuntime = GravBoxNodeService.runtimeStatusFlow.value
        currentAuditEntries = app.auditStore.entries.value
        accEnabled = GravBoxAccessibilityService.isConnectedFlow.value
        notifEnabled = GravBoxNotificationService.isConnectedFlow.value
        refreshRuntimePermissions()

        // Restore persisted Liquid Glass appearance
        val savedSurface = surfaceFromKey(currentConfig.glassSurface)
        GlassConfig.setTheme(currentConfig.darkMode, savedSurface)
        val initBackdrop = if (currentConfig.backdropStyle == NodeConfig.BACKDROP_GRID) {
            GravBoxBackdropStyle.GRID
        } else {
            GravBoxBackdropStyle.AURORA
        }

        if (savedInstanceState != null) {
            currentMode = AppMode.entries.getOrElse(savedInstanceState.getInt(STATE_MODE, 0)) { AppMode.PERIPHERAL }
            peripheralSubTab = PeripheralSubTab.entries.getOrElse(
                savedInstanceState.getInt(STATE_PERIPH_TAB, 0),
            ) { PeripheralSubTab.CONNECT }
            serverSubTab = PhoneServerSubTab.entries.getOrElse(
                savedInstanceState.getInt(STATE_SERVER_TAB, 0),
            ) { PhoneServerSubTab.SETUP }
            diagnosticsExpanded = savedInstanceState.getBoolean(STATE_DIAG_OPEN, false)
            serverUrlDraft = savedInstanceState.getString(STATE_URL_DRAFT, "") ?: ""
            pairCodeDraft = savedInstanceState.getString(STATE_CODE_DRAFT, "") ?: ""
            deviceNameDraft = savedInstanceState.getString(STATE_NAME_DRAFT, "") ?: ""
        }

        if (serverUrlDraft.isBlank()) {
            serverUrlDraft = currentConfig.serverWsUrl.ifBlank { "wss://" }
        }
        if (deviceNameDraft.isBlank()) {
            deviceNameDraft = currentConfig.deviceName
        }

        if (currentConfig.isPaired) {
            GravBoxNodeService.startConnect(this)
        }

        serverController = PhoneServerController(
            activity = this,
            scope = lifecycleScope,
            getTr = { tr },
            requestTermuxPermission = {
                termuxPermLauncher.launch(LocalServerClient.TERMUX_RUN_COMMAND_PERMISSION)
            },
            onStateChanged = {
                updateTopStatusPill()
                if (currentMode == AppMode.PHONE_SERVER) {
                    renderPage(force = false)
                }
            },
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

        applySystemBars()

        backdropLayout = GlassBackdropLayout(this).apply {
            captureScale = 0.5f
        }
        backdropCanvas = GravBoxBackdropView(this).apply {
            style = initBackdrop
        }
        backdropLayout.addView(
            backdropCanvas,
            FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.MATCH_PARENT,
            ),
        )

        pageScroll = ScrollView(this).apply {
            isVerticalScrollBarEnabled = false
            clipToPadding = false
            clipChildren = false
            setPadding(glassDpPx(16f), glassDpPx(48f), glassDpPx(16f), glassDpPx(124f))
        }
        pageContainer = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            clipChildren = false
            clipToPadding = false
        }
        headerTopSlot = FrameLayout(this).apply {
            clipChildren = false
            clipToPadding = false
        }
        modeTabs = GlassTabs(this).apply {
            options = listOf(tr.bigTabPeripheral, tr.bigTabPhoneServer)
            selectedIndex = currentMode.ordinal
            onSelectionChanged = { idx, _ ->
                val nextMode = AppMode.entries.getOrElse(idx) { AppMode.PERIPHERAL }
                if (currentMode != nextMode) {
                    currentMode = nextMode
                    syncBottomTabBar()
                    updateTopStatusPill()
                    if (nextMode == AppMode.PHONE_SERVER) {
                        serverController.refreshAll(forceEnv = false, forceReloadConfig = false)
                    }
                    renderPage(force = true, rebuildHeader = false)
                    pageScroll.smoothScrollTo(0, 0)
                }
            }
        }
        contentContainer = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            clipChildren = false
            clipToPadding = false
        }
        pageContainer.addView(
            headerTopSlot,
            LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.WRAP_CONTENT,
            ),
        )
        pageContainer.addView(
            modeTabs,
            LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.WRAP_CONTENT,
            ).apply {
                topMargin = glassDpPx(4f)
                bottomMargin = glassDpPx(6f)
            },
        )
        pageContainer.addView(
            contentContainer,
            LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.WRAP_CONTENT,
            ),
        )
        pageScroll.addView(
            pageContainer,
            ViewGroup.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.WRAP_CONTENT,
            ),
        )
        backdropLayout.addView(
            pageScroll,
            FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.MATCH_PARENT,
            ),
        )

        topScrim = View(this).apply {
            isClickable = false
            isFocusable = false
            importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_NO
        }
        bottomScrim = View(this).apply {
            isClickable = false
            isFocusable = false
            importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_NO
        }
        updateScrims()
        backdropLayout.addView(
            topScrim,
            FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                glassDpPx(48f),
                Gravity.TOP,
            ),
        )
        backdropLayout.addView(
            bottomScrim,
            FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                glassDpPx(96f),
                Gravity.BOTTOM,
            ),
        )

        tabBar = GlassTabBar(this)
        syncBottomTabBar()
        backdropLayout.addView(
            tabBar,
            FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.WRAP_CONTENT,
                Gravity.BOTTOM or Gravity.CENTER_HORIZONTAL,
            ).apply {
                bottomMargin = glassDpPx(10f)
            },
        )

        setContentView(backdropLayout)
        ViewCompat.setOnApplyWindowInsetsListener(backdropLayout) { _, insets ->
            val bars = insets.getInsets(WindowInsetsCompat.Type.systemBars())
            val ime = insets.getInsets(WindowInsetsCompat.Type.ime())
            systemTopInset = bars.top
            systemBottomInset = bars.bottom
            imeBottomInset = ime.bottom
            applyInsetsLayout()
            insets
        }

        renderPage(force = true)
        observeFlows()
        serverController.refreshAll(forceEnv = false, forceReloadConfig = false)
        maybeAutoCheckForUpdates()
    }

    override fun onResume() {
        super.onResume()
        val prevPost = postNotifGranted
        val prevSms = smsRuntimeGranted
        val prevLoc = locRuntimeGranted
        refreshRuntimePermissions()
        if (prevPost != postNotifGranted || prevSms != smsRuntimeGranted || prevLoc != locRuntimeGranted) {
            renderPage(force = true)
        }
        serverController.refreshAll(forceEnv = false, forceReloadConfig = false)
    }

    override fun onSaveInstanceState(outState: Bundle) {
        super.onSaveInstanceState(outState)
        outState.putInt(STATE_MODE, currentMode.ordinal)
        outState.putInt(STATE_PERIPH_TAB, peripheralSubTab.ordinal)
        outState.putInt(STATE_SERVER_TAB, serverSubTab.ordinal)
        outState.putBoolean(STATE_DIAG_OPEN, diagnosticsExpanded)
        outState.putString(STATE_URL_DRAFT, serverUrlDraft)
        outState.putString(STATE_CODE_DRAFT, pairCodeDraft)
        outState.putString(STATE_NAME_DRAFT, deviceNameDraft)
    }

    private fun observeFlows() {
        lifecycleScope.launch {
            repeatOnLifecycle(Lifecycle.State.STARTED) {
                launch {
                    app.configStore.config.collect { cfg ->
                        val prev = currentConfig
                        currentConfig = cfg
                        if (cfg.isPaired && cfg.serverWsUrl != prev.serverWsUrl) {
                            serverUrlDraft = cfg.serverWsUrl
                        }
                        if (cfg.deviceName != prev.deviceName && currentFocus !is EditText) {
                            deviceNameDraft = cfg.deviceName
                        }
                        val structuralChange = prev.language != cfg.language ||
                            prev.isPaired != cfg.isPaired ||
                            prev.paused != cfg.paused ||
                            prev.permissions != cfg.permissions ||
                            prev.deviceId != cfg.deviceId ||
                            prev.deviceLabel != cfg.deviceLabel
                        if (prev.language != cfg.language) {
                            syncBottomTabBar()
                        }
                        updateTopStatusPill()
                        if (structuralChange && !pauseTransitioning) {
                            renderPage(force = prev.language != cfg.language || prev.isPaired != cfg.isPaired)
                        }
                    }
                }
                launch {
                    GravBoxNodeService.runtimeStatusFlow.collect { rt ->
                        val prev = currentRuntime
                        currentRuntime = rt
                        updateTopStatusPill()
                        val structural = prev.connectionState != rt.connectionState ||
                            prev.lastError != rt.lastError ||
                            prev.serviceRunning != rt.serviceRunning
                        if (structural && currentMode == AppMode.PERIPHERAL && peripheralSubTab == PeripheralSubTab.CONNECT) {
                            renderPage(force = false)
                        }
                    }
                }
                launch {
                    app.auditStore.entries.collect { entries ->
                        currentAuditEntries = entries
                        if (currentMode == AppMode.PERIPHERAL && peripheralSubTab == PeripheralSubTab.AUDIT) {
                            renderPage(force = true)
                        }
                    }
                }
                launch {
                    GravBoxAccessibilityService.isConnectedFlow.collect { connected ->
                        if (accEnabled != connected) {
                            accEnabled = connected
                            if (currentMode == AppMode.PERIPHERAL && peripheralSubTab == PeripheralSubTab.CONNECT) {
                                renderPage(force = false)
                            }
                        }
                    }
                }
                launch {
                    GravBoxNotificationService.isConnectedFlow.collect { connected ->
                        if (notifEnabled != connected) {
                            notifEnabled = connected
                            if (currentMode == AppMode.PERIPHERAL && peripheralSubTab == PeripheralSubTab.CONNECT) {
                                renderPage(force = false)
                            }
                        }
                    }
                }
            }
        }
    }

    private fun refreshRuntimePermissions() {
        postNotifGranted = hasPostNotificationsPermission(this)
        smsRuntimeGranted = ContextCompat.checkSelfPermission(this, Manifest.permission.READ_SMS) ==
            PackageManager.PERMISSION_GRANTED
        locRuntimeGranted = ContextCompat.checkSelfPermission(this, Manifest.permission.ACCESS_FINE_LOCATION) ==
            PackageManager.PERMISSION_GRANTED ||
            ContextCompat.checkSelfPermission(this, Manifest.permission.ACCESS_COARSE_LOCATION) ==
            PackageManager.PERMISSION_GRANTED
    }

    private fun applyInsetsLayout() {
        val imeOpen = imeBottomInset > systemBottomInset + glassDpPx(48f)
        val bottomPad = if (imeOpen) imeBottomInset + glassDpPx(16f) else systemBottomInset + glassDpPx(120f)
        pageScroll.setPadding(
            glassDpPx(16f),
            systemTopInset + glassDpPx(12f),
            glassDpPx(16f),
            bottomPad,
        )
        bottomScrim.visibility = if (imeOpen) View.GONE else View.VISIBLE
        tabBar.visibility = if (imeOpen) View.GONE else View.VISIBLE
        (topScrim.layoutParams as? FrameLayout.LayoutParams)?.let { tlp ->
            tlp.height = systemTopInset + glassDpPx(14f)
            topScrim.layoutParams = tlp
        }
        (bottomScrim.layoutParams as? FrameLayout.LayoutParams)?.let { slp ->
            slp.height = systemBottomInset + glassDpPx(92f)
            bottomScrim.layoutParams = slp
        }
        (tabBar.layoutParams as? FrameLayout.LayoutParams)?.let { lp ->
            lp.bottomMargin = systemBottomInset + glassDpPx(6f)
            tabBar.layoutParams = lp
        }
    }

    private fun applySystemBars() {
        val ic = WindowCompat.getInsetsController(window, window.decorView)
        ic.isAppearanceLightStatusBars = !GlassConfig.isDark
        ic.isAppearanceLightNavigationBars = !GlassConfig.isDark
        @Suppress("DEPRECATION")
        window.statusBarColor = Color.TRANSPARENT
        @Suppress("DEPRECATION")
        window.navigationBarColor = Color.TRANSPARENT
    }

    private fun updateScrims() {
        val surf = GlassConfig.palette.surface
        topScrim.background = GradientDrawable(
            GradientDrawable.Orientation.TOP_BOTTOM,
            intArrayOf(
                withAlpha(surf, 0.92f),
                withAlpha(surf, 0.58f),
                Color.TRANSPARENT,
            ),
        )
        bottomScrim.background = GradientDrawable(
            GradientDrawable.Orientation.TOP_BOTTOM,
            intArrayOf(
                Color.TRANSPARENT,
                withAlpha(surf, 0.52f),
                withAlpha(surf, 0.88f),
            ),
        )
    }

    private fun syncBottomTabBar() {
        val t = tr
        tabBar.onTabSelected = null
        if (currentMode == AppMode.PERIPHERAL) {
            tabBar.items = listOf(
                GlassTabItem(t.tabConnect, GlassIconType.LINK),
                GlassTabItem(t.tabPerms, GlassIconType.SHIELD),
                GlassTabItem(t.tabAudit, GlassIconType.LAYERS),
            )
            tabBar.selectedIndex = peripheralSubTab.ordinal
            tabBar.onTabSelected = { idx ->
                val target = PeripheralSubTab.entries.getOrElse(idx) { PeripheralSubTab.CONNECT }
                if (peripheralSubTab != target) {
                    peripheralSubTab = target
                    renderPage(force = true, rebuildHeader = false)
                    pageScroll.smoothScrollTo(0, 0)
                }
            }
        } else {
            tabBar.items = listOf(
                GlassTabItem(t.tabServerSetup, GlassIconType.SLIDERS),
                GlassTabItem(t.tabServerPlugins, GlassIconType.LAYERS),
                GlassTabItem(t.tabServerLogs, GlassIconType.TERMINAL),
            )
            tabBar.selectedIndex = serverSubTab.ordinal
            tabBar.onTabSelected = { idx ->
                val target = PhoneServerSubTab.entries.getOrElse(idx) { PhoneServerSubTab.SETUP }
                if (serverSubTab != target) {
                    serverSubTab = target
                    when (target) {
                        PhoneServerSubTab.PLUGINS -> serverController.refreshPlugins()
                        PhoneServerSubTab.LOGS -> serverController.refreshLogs()
                        PhoneServerSubTab.SETUP -> serverController.refreshAll(forceEnv = false, forceReloadConfig = false)
                    }
                    renderPage(force = true, rebuildHeader = false)
                    pageScroll.smoothScrollTo(0, 0)
                }
            }
        }
    }

    private fun computeTopStatus(): Pair<String, Int> {
        val t = tr
        val p = GlassConfig.palette
        return if (currentMode == AppMode.PERIPHERAL) {
            when {
                currentConfig.paused -> t.badgePaused to p.danger
                currentRuntime.connectionState == ConnectionState.CONNECTED ->
                    t.t("Online", "在线") to p.success
                currentRuntime.connectionState == ConnectionState.CONNECTING ||
                    currentRuntime.connectionState == ConnectionState.PAIRING ->
                    t.t("Syncing", "连接中") to p.warning
                currentRuntime.connectionState == ConnectionState.REVOKED ->
                    t.t("Revoked", "已吊销") to p.danger
                currentRuntime.connectionState == ConnectionState.ERROR ->
                    t.t("Error", "异常") to p.warning
                else -> t.t("Offline", "离线") to p.textMuted
            }
        } else {
            val st = serverController.nodeState
            val runningCount = if (st.runningBotsCount > 0) st.runningBotsCount else if (st.server.running) 1 else 0
            when {
                st.reachable && runningCount > 0 -> t.pillBotsRunning(runningCount) to p.success
                st.reachable -> t.pillEngineReady to p.warning
                else -> t.pillEngineOff to p.textMuted
            }
        }
    }

    private fun updateTopStatusPill() {
        val holder = statusPillContainer ?: return
        val (label, color) = computeTopStatus()
        holder.removeAllViews()
        holder.addView(GravBoxViewKit.buildStatusPill(this, label, color, withDot = true))
    }

    private fun renderPage(
        force: Boolean,
        rebuildHeader: Boolean = true,
        preserveScroll: Boolean = !force,
    ) {
        // Avoid tearing down an EditText while the user is actively typing unless forced (tab/theme/language switch)
        if (!force && currentFocus is EditText) {
            updateTopStatusPill()
            return
        }
        val prevScrollY = pageScroll.scrollY
        backdropLayout.markBackdropDirty()
        applySystemBars()
        updateScrims()
        backdropCanvas.invalidate()

        val nextModeLabels = listOf(tr.bigTabPeripheral, tr.bigTabPhoneServer)
        if (modeTabs.options != nextModeLabels) {
            val savedListener = modeTabs.onSelectionChanged
            modeTabs.onSelectionChanged = null
            modeTabs.options = nextModeLabels
            modeTabs.selectedIndex = currentMode.ordinal
            modeTabs.onSelectionChanged = savedListener
        }

        if (rebuildHeader || headerTopSlot.childCount == 0) {
            headerTopSlot.removeAllViews()
            headerTopSlot.addView(buildHeaderTop())
        } else {
            updateTopStatusPill()
        }

        contentContainer.removeAllViews()
        when (currentMode) {
            AppMode.PERIPHERAL -> when (peripheralSubTab) {
                PeripheralSubTab.CONNECT -> buildPeripheralConnectPage(contentContainer)
                PeripheralSubTab.PERMS -> buildPermissionsPage(contentContainer)
                PeripheralSubTab.AUDIT -> buildAuditPage(contentContainer)
            }

            AppMode.PHONE_SERVER -> {
                serverController.renderSubTab(contentContainer, serverSubTab)
            }
        }

        if (preserveScroll && prevScrollY > 0) {
            val vto = pageScroll.viewTreeObserver
            if (vto.isAlive) {
                vto.addOnPreDrawListener(object : ViewTreeObserver.OnPreDrawListener {
                    override fun onPreDraw(): Boolean {
                        if (pageScroll.viewTreeObserver.isAlive) {
                            pageScroll.viewTreeObserver.removeOnPreDrawListener(this)
                        }
                        pageScroll.scrollTo(0, prevScrollY)
                        backdropLayout.markBackdropDirty()
                        tabBar.invalidateBackdrop()
                        return true
                    }
                })
            }
        }
        backdropLayout.post {
            if (preserveScroll && prevScrollY > 0 && pageScroll.scrollY != prevScrollY) {
                pageScroll.scrollTo(0, prevScrollY)
            }
            backdropLayout.markBackdropDirty()
            tabBar.invalidateBackdrop()
        }
    }

    private fun invalidateGlassSubtree(view: View) {
        view.invalidate()
        if (view is ViewGroup) {
            for (i in 0 until view.childCount) {
                invalidateGlassSubtree(view.getChildAt(i))
            }
        }
    }

    private fun rowGapParams(gapDp: Float = 6f): LinearLayout.LayoutParams =
        LinearLayout.LayoutParams(
            ViewGroup.LayoutParams.WRAP_CONTENT,
            ViewGroup.LayoutParams.WRAP_CONTENT,
        ).apply {
            marginEnd = glassDpPx(gapDp)
        }

    private fun buildHeaderTop(): View {
        val p = GlassConfig.palette
        val t = tr
        return LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            clipChildren = false
            clipToPadding = false
            setPadding(glassDpPx(2f), 0, glassDpPx(2f), 0)

            // Row 1: Title + Status Pill + Bilingual Switch
            val topRow = LinearLayout(this@MainActivity).apply {
                orientation = LinearLayout.HORIZONTAL
                gravity = Gravity.CENTER_VERTICAL
                clipChildren = false
                clipToPadding = false
            }
            val titleCol = LinearLayout(this@MainActivity).apply {
                orientation = LinearLayout.VERTICAL
                addView(
                    TextView(this@MainActivity).apply {
                        text = "GravBox"
                        setTextSize(TypedValue.COMPLEX_UNIT_SP, 28f)
                        typeface = Typeface.create(Typeface.DEFAULT, Typeface.BOLD)
                        setTextColor(p.text)
                    },
                )
                addView(
                    TextView(this@MainActivity).apply {
                        text = "v${BuildConfig.VERSION_NAME} · ${GlassConfig.tierLabel}"
                        setTextSize(TypedValue.COMPLEX_UNIT_SP, 11.5f)
                        setTextColor(p.textMuted)
                    },
                )
            }
            topRow.addView(
                titleCol,
                LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f),
            )

            val pillHolder = FrameLayout(this@MainActivity)
            statusPillContainer = pillHolder
            updateTopStatusPill()
            topRow.addView(
                pillHolder,
                LinearLayout.LayoutParams(
                    ViewGroup.LayoutParams.WRAP_CONTENT,
                    ViewGroup.LayoutParams.WRAP_CONTENT,
                ).apply { marginEnd = glassDpPx(6f) },
            )

            topRow.addView(
                GlassButton(this@MainActivity).apply {
                    text = if (t.zh) "EN" else "中文"
                    buttonSize = GlassButtonSize.XS
                    shadowInsetDp = 4f
                    onClick = {
                        val nextLang = if (t.zh) NodeConfig.LANG_EN else NodeConfig.LANG_ZH
                        app.configStore.setLanguage(nextLang)
                    }
                },
            )
            addView(topRow)

            // Row 2: Liquid Glass appearance pills (Aurora/Grid · Surface · Light/Dark GlassSweep · New Version pill)
            val controlsScroll = HorizontalScrollView(this@MainActivity).apply {
                isHorizontalScrollBarEnabled = false
                clipChildren = false
                clipToPadding = false
            }
            val controls = LinearLayout(this@MainActivity).apply {
                orientation = LinearLayout.HORIZONTAL
                gravity = Gravity.START or Gravity.CENTER_VERTICAL
                clipChildren = false
                clipToPadding = false
                setPadding(0, glassDpPx(8f), 0, glassDpPx(2f))
            }

            controls.addView(
                GlassButton(this@MainActivity).apply {
                    val isAuroraNow = backdropCanvas.style == GravBoxBackdropStyle.AURORA
                    text = if (isAuroraNow) t.backdropAurora else t.backdropGrid
                    icon = if (isAuroraNow) GlassIconType.SPARKLE else GlassIconType.LAYERS
                    iconAtStart = true
                    buttonSize = GlassButtonSize.XS
                    shadowInsetDp = 4f
                    onClick = {
                        val next = if (backdropCanvas.style == GravBoxBackdropStyle.AURORA) {
                            GravBoxBackdropStyle.GRID
                        } else {
                            GravBoxBackdropStyle.AURORA
                        }
                        GlassSweep.sweepPage(
                            activity = this@MainActivity,
                            direction = GlassSweepDirection.LEFT_TO_RIGHT,
                        ) {
                            backdropCanvas.style = next
                            app.configStore.setAppearance(
                                backdropStyle = if (next == GravBoxBackdropStyle.GRID) {
                                    NodeConfig.BACKDROP_GRID
                                } else {
                                    NodeConfig.BACKDROP_AURORA
                                },
                            )
                            val nowAurora = next == GravBoxBackdropStyle.AURORA
                            text = if (nowAurora) t.backdropAurora else t.backdropGrid
                            icon = if (nowAurora) GlassIconType.SPARKLE else GlassIconType.LAYERS
                            backdropLayout.markStaticBackgroundDirty()
                            invalidateGlassSubtree(backdropLayout)
                            tabBar.invalidateBackdrop()
                        }
                    }
                },
                rowGapParams(6f),
            )

            controls.addView(
                GlassButton(this@MainActivity).apply {
                    text = GlassConfig.defaultSurface.name.lowercase(Locale.US)
                        .replaceFirstChar { it.uppercaseChar() }
                    buttonSize = GlassButtonSize.XS
                    shadowInsetDp = 4f
                    onClick = {
                        val idx = surfaces.indexOf(GlassConfig.defaultSurface)
                        val next = surfaces[(idx + 1) % surfaces.size]
                        GlassConfig.setTheme(GlassConfig.isDark, next)
                        app.configStore.setAppearance(glassSurface = next.name.lowercase(Locale.US))
                        text = next.name.lowercase(Locale.US).replaceFirstChar { it.uppercaseChar() }
                        backdropLayout.markBackdropDirty()
                        tabBar.invalidateBackdrop()
                    }
                },
                rowGapParams(6f),
            )

            controls.addView(
                GlassButton(this@MainActivity).apply {
                    text = if (GlassConfig.isDark) t.themeDark else t.themeLight
                    icon = if (GlassConfig.isDark) GlassIconType.MOON else GlassIconType.SUN
                    iconAtStart = true
                    buttonSize = GlassButtonSize.XS
                    shadowInsetDp = 4f
                    onClick = {
                        val nextDark = !GlassConfig.isDark
                        GlassSweep.sweepPage(
                            activity = this@MainActivity,
                            direction = GlassSweepDirection.TOP_TO_BOTTOM,
                        ) {
                            GlassConfig.setTheme(nextDark, GlassConfig.defaultSurface)
                            app.configStore.setAppearance(darkMode = nextDark)
                            renderPage(force = true, preserveScroll = true)
                        }
                    }
                },
                rowGapParams(6f),
            )

            val upd = availableUpdate
            if (upd != null) {
                controls.addView(
                    GravBoxViewKit.buildTintedButton(
                        context = this@MainActivity,
                        label = t.updateFoundBadge(upd.versionName),
                        tintColor = p.accent,
                        size = GlassButtonSize.XS,
                        icon = GlassIconType.DOWNLOAD,
                        onClick = { showUpdateDialog(upd) },
                    ),
                )
            }

            controlsScroll.addView(controls)
            addView(controlsScroll)
        }
    }

    private fun buildPeripheralConnectPage(parent: LinearLayout) {
        val t = tr
        val p = GlassConfig.palette
        val cfg = currentConfig
        val rt = currentRuntime

        // 1. Emergency Control Card with authentic GlassSlideToConfirm (06 Drag)
        val emergencyCard = GravBoxViewKit.buildGlassCard(
            context = this,
            tintColor = if (cfg.paused) p.danger else Color.TRANSPARENT,
            tintMix = if (cfg.paused) 0.10f else 0f,
        ) {
            addView(
                GravBoxViewKit.buildCardHeader(
                    context = this@MainActivity,
                    title = if (cfg.paused) {
                        t.t("Emergency Stop Active", "急停已生效")
                    } else {
                        t.t("Peripheral Control", "远程控制")
                    },
                    subtitle = if (cfg.paused) {
                        t.t("All remote commands blocked (403)", "所有远程指令已被拦截（403）")
                    } else {
                        t.t("Slide right anytime to immediately block remote actions", "随时右滑即可立即拦截远程指令")
                    },
                    titleColor = if (cfg.paused) p.danger else p.text,
                    trailing = GravBoxViewKit.buildStatusPill(
                        this@MainActivity,
                        if (cfg.paused) t.badgePaused else t.badgeArmed,
                        if (cfg.paused) p.danger else p.success,
                    ),
                ),
            )

            val slide = GlassSlideToConfirm(this@MainActivity).apply {
                label = if (cfg.paused) t.slideToResume else t.slideToPause
                confirmedLabel = if (cfg.paused) t.slideConfirmedResumed else t.slideConfirmedPaused
                accentColor = if (cfg.paused) p.success else p.danger
                shimmerEnabled = false
                onConfirmed = {
                    val nextPaused = !currentConfig.paused
                    pauseTransitioning = true
                    app.configStore.setPaused(nextPaused)
                    app.auditStore.record(
                        action = if (nextPaused) "emergency_stop" else "resume_control",
                        summary = "toggled via GlassSlideToConfirm",
                        status = AuditStatus.INFO,
                        code = 200,
                    )
                    GravBoxNodeService.pushStatusUpdate(this@MainActivity)
                    GlassToaster.of(this@MainActivity).show(
                        title = if (nextPaused) t.badgePaused else t.badgeArmed,
                        description = if (nextPaused) {
                            t.t("All remote commands are now blocked.", "已立即拦截所有远程控制指令。")
                        } else {
                            t.t("Remote peripheral control resumed.", "已恢复远程外设控制。")
                        },
                        icon = GlassIconType.CHECK,
                    )
                    lifecycleScope.launch {
                        delay(720L)
                        pauseTransitioning = false
                        renderPage(force = true)
                    }
                }
            }
            addView(
                slide,
                LinearLayout.LayoutParams(
                    ViewGroup.LayoutParams.MATCH_PARENT,
                    ViewGroup.LayoutParams.WRAP_CONTENT,
                ).apply { topMargin = glassDpPx(10f) },
            )
        }
        parent.addView(emergencyCard, GravBoxViewKit.cardParams(this, 6f))

        // 2. Gateway Pairing / Connection Card
        val gatewayCard = GravBoxViewKit.buildGlassCard(context = this) {
            addView(
                GravBoxViewKit.buildCardHeader(
                    context = this@MainActivity,
                    title = if (cfg.isPaired) {
                        t.t("Gateway Connection", "网关连接")
                    } else {
                        t.t("Pair Gateway", "配对网关")
                    },
                    subtitle = if (cfg.isPaired) {
                        cfg.deviceName
                    } else {
                        t.t("Send /phone pair in Feishu for a 5-min code", "飞书发送 /phone pair 获取 5 分钟配对码")
                    },
                ),
            )

            if (rt.lastError.isNotBlank()) {
                addView(
                    GravBoxViewKit.buildBanner(this@MainActivity, rt.lastError, p.danger),
                    LinearLayout.LayoutParams(
                        ViewGroup.LayoutParams.MATCH_PARENT,
                        ViewGroup.LayoutParams.WRAP_CONTENT,
                    ).apply { topMargin = glassDpPx(10f) },
                )
            }

            if (cfg.isPaired) {
                addView(GravBoxViewKit.buildHairline(this@MainActivity, 10f, 10f))
                addView(
                    GravBoxViewKit.buildKeyValueRow(
                        this@MainActivity,
                        t.t("Gateway", "网关地址"),
                        cfg.serverWsUrl,
                        monospace = true,
                    ),
                )
                addView(GravBoxViewKit.buildHairline(this@MainActivity, 8f, 8f))
                addView(
                    GravBoxViewKit.buildKeyValueRow(
                        this@MainActivity,
                        t.t("Device ID", "设备 ID"),
                        cfg.deviceId,
                        monospace = true,
                    ),
                )
                if (cfg.deviceLabel.isNotBlank()) {
                    addView(GravBoxViewKit.buildHairline(this@MainActivity, 8f, 8f))
                    addView(
                        GravBoxViewKit.buildKeyValueRow(
                            this@MainActivity,
                            t.t("Label", "标签"),
                            cfg.deviceLabel,
                        ),
                    )
                }
                addView(GravBoxViewKit.buildHairline(this@MainActivity, 8f, 8f))
                addView(
                    GravBoxViewKit.buildKeyValueRow(
                        this@MainActivity,
                        t.t("Auth Token", "认证令牌"),
                        t.t("Redacted", "已私密保存"),
                        valueColor = p.success,
                    ),
                )

                addView(GravBoxViewKit.buildFieldLabel(this@MainActivity, t.t("Display Name", "显示名称"), topDp = 12f))
                val nameRow = LinearLayout(this@MainActivity).apply {
                    orientation = LinearLayout.HORIZONTAL
                    gravity = Gravity.CENTER_VERTICAL
                    clipChildren = false
                    clipToPadding = false
                    val nameInput = GlassInput(this@MainActivity).apply {
                        hint = NodeConfig.defaultDeviceName()
                        text = deviceNameDraft
                        onTextChanged = { deviceNameDraft = it }
                    }
                    addView(
                        nameInput,
                        LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f).apply {
                            marginEnd = glassDpPx(4f)
                        },
                    )
                    addView(
                        GravBoxViewKit.buildClearButton(
                            context = this@MainActivity,
                            label = t.t("Save", "保存"),
                            size = GlassButtonSize.MD,
                            onClick = {
                                val clean = deviceNameDraft.trim().ifBlank { NodeConfig.defaultDeviceName() }
                                deviceNameDraft = clean
                                app.configStore.update { it.copy(deviceName = clean) }
                                GlassToaster.of(this@MainActivity).show(
                                    t.t("Saved", "已保存"),
                                    clean,
                                    icon = GlassIconType.CHECK,
                                )
                            },
                        ),
                    )
                }
                addView(nameRow)

                val isConnectedOrBusy = rt.connectionState == ConnectionState.CONNECTED ||
                    rt.connectionState == ConnectionState.CONNECTING
                val actionRow = LinearLayout(this@MainActivity).apply {
                    orientation = LinearLayout.HORIZONTAL
                    gravity = Gravity.CENTER_VERTICAL
                    clipChildren = false
                    clipToPadding = false
                    addView(
                        GravBoxViewKit.buildTintedButton(
                            context = this@MainActivity,
                            label = if (isConnectedOrBusy) {
                                t.t("Disconnect", "断开连接")
                            } else {
                                t.t("Connect", "连接网关")
                            },
                            tintColor = p.accent,
                            size = GlassButtonSize.MD,
                            icon = GlassIconType.LINK,
                            onClick = {
                                if (isConnectedOrBusy) {
                                    GravBoxNodeService.startDisconnect(this@MainActivity)
                                } else {
                                    GravBoxNodeService.startConnect(this@MainActivity)
                                }
                            },
                        ),
                        LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1.25f).apply {
                            marginEnd = glassDpPx(6f)
                        },
                    )
                    addView(
                        GravBoxViewKit.buildClearButton(
                            context = this@MainActivity,
                            label = t.t("Unpair", "解除配对"),
                            size = GlassButtonSize.MD,
                            textColor = p.danger,
                            onClick = {
                                GlassDialog.show(
                                    activity = this@MainActivity,
                                    title = t.t("Unpair Device?", "解除当前设备配对？"),
                                    description = t.t(
                                        "This removes the saved device token. You can pair again anytime with /phone pair.",
                                        "将清除本机保存的设备认证令牌，后续可随时在飞书发送 /phone pair 重新配对。",
                                    ),
                                    confirmText = t.t("Unpair", "解除配对"),
                                    cancelText = t.t("Cancel", "取消"),
                                    onConfirm = {
                                        GravBoxNodeService.startUnpair(this@MainActivity)
                                        GlassToaster.of(this@MainActivity).show(
                                            t.t("Unpaired", "已解除配对"),
                                            icon = GlassIconType.CHECK,
                                        )
                                    },
                                )
                            },
                        ),
                        LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f),
                    )
                }
                addView(
                    actionRow,
                    LinearLayout.LayoutParams(
                        ViewGroup.LayoutParams.MATCH_PARENT,
                        ViewGroup.LayoutParams.WRAP_CONTENT,
                    ).apply { topMargin = glassDpPx(10f) },
                )
            } else {
                // Unpaired form
                addView(
                    GravBoxViewKit.buildFieldLabel(
                        this@MainActivity,
                        t.t("Gateway WebSocket URL", "网关地址"),
                        topDp = 12f,
                    ),
                )
                val cleartextBannerHolder = FrameLayout(this@MainActivity)
                fun syncCleartextWarning() {
                    cleartextBannerHolder.removeAllViews()
                    if (GravBoxProtocol.isCleartextNonLocal(serverUrlDraft)) {
                        cleartextBannerHolder.addView(
                            GravBoxViewKit.buildBanner(
                                this@MainActivity,
                                t.t(
                                    "ws:// is unencrypted. Use wss:// outside localhost/VPN.",
                                    "ws:// 未加密，非本机或 VPN 环境请改用 wss://。",
                                ),
                                p.warning,
                            ),
                            FrameLayout.LayoutParams(
                                ViewGroup.LayoutParams.MATCH_PARENT,
                                ViewGroup.LayoutParams.WRAP_CONTENT,
                            ).apply { topMargin = glassDpPx(4f); bottomMargin = glassDpPx(4f) },
                        )
                    }
                }
                val urlInput = GlassInput(this@MainActivity).apply {
                    hint = "wss://gateway.example/ws"
                    editText.typeface = Typeface.MONOSPACE
                    editText.inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_URI
                    text = serverUrlDraft
                    onTextChanged = { txt ->
                        serverUrlDraft = txt
                        urlError = null
                        syncCleartextWarning()
                    }
                }
                addView(
                    urlInput,
                    LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT),
                )
                urlError?.let { addView(GravBoxViewKit.buildSupportingText(this@MainActivity, it, p.danger)) }
                syncCleartextWarning()
                addView(cleartextBannerHolder)

                addView(GravBoxViewKit.buildFieldLabel(this@MainActivity, t.t("Pair Code", "配对码"), topDp = 6f))
                val codeInput = GlassInput(this@MainActivity).apply {
                    hint = "GB-XXXX-XXXX"
                    editText.typeface = Typeface.MONOSPACE
                    editText.inputType = InputType.TYPE_CLASS_TEXT or
                        InputType.TYPE_TEXT_FLAG_CAP_CHARACTERS or
                        InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS
                    text = pairCodeDraft
                    onTextChanged = { txt ->
                        pairCodeDraft = txt.uppercase(Locale.US)
                        codeError = null
                    }
                }
                addView(
                    codeInput,
                    LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT),
                )
                codeError?.let { addView(GravBoxViewKit.buildSupportingText(this@MainActivity, it, p.danger)) }

                addView(GravBoxViewKit.buildFieldLabel(this@MainActivity, t.t("Device Name", "设备名称"), topDp = 6f))
                val devNameInput = GlassInput(this@MainActivity).apply {
                    hint = NodeConfig.defaultDeviceName()
                    text = deviceNameDraft
                    onTextChanged = { deviceNameDraft = it }
                }
                addView(
                    devNameInput,
                    LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT),
                )

                val isPairing = rt.connectionState == ConnectionState.PAIRING
                addView(
                    GravBoxViewKit.buildTintedButton(
                        context = this@MainActivity,
                        label = if (isPairing) t.t("Pairing…", "配对中…") else t.t("Pair & Connect", "配对并连接"),
                        tintColor = p.accent,
                        size = GlassButtonSize.LG,
                        icon = GlassIconType.LINK,
                        enabled = !isPairing,
                        onClick = {
                            val cleanUrl = serverUrlDraft.trim()
                            val cleanCode = pairCodeDraft.trim().uppercase(Locale.US)
                            var invalid = false
                            if (cleanUrl.isBlank() || cleanUrl == "wss://" || cleanUrl == "ws://") {
                                urlError = t.t("Enter gateway WebSocket URL", "请输入完整的网关地址")
                                invalid = true
                            }
                            if (cleanCode.isBlank()) {
                                codeError = t.t("Enter pair code (GB-XXXX-XXXX)", "请输入配对码")
                                invalid = true
                            }
                            if (invalid) {
                                renderPage(force = true)
                            } else {
                                GravBoxNodeService.startPair(
                                    context = this@MainActivity,
                                    serverUrl = cleanUrl,
                                    pairCode = cleanCode,
                                    deviceName = deviceNameDraft,
                                )
                            }
                        },
                    ),
                    LinearLayout.LayoutParams(
                        ViewGroup.LayoutParams.MATCH_PARENT,
                        ViewGroup.LayoutParams.WRAP_CONTENT,
                    ).apply { topMargin = glassDpPx(10f) },
                )
            }
        }
        parent.addView(gatewayCard, GravBoxViewKit.cardParams(this, 12f))

        // 3. System Bridges Card
        val bridgesCard = GravBoxViewKit.buildGlassCard(context = this) {
            addView(
                GravBoxViewKit.buildCardHeader(
                    context = this@MainActivity,
                    title = t.t("System Bridges", "系统授权"),
                    subtitle = t.t("Required OS services for remote actions", "远程操控所需的系统服务"),
                    trailing = GravBoxViewKit.buildClearButton(
                        context = this@MainActivity,
                        label = t.t("App Info", "应用信息"),
                        size = GlassButtonSize.XS,
                        icon = GlassIconType.INFO,
                        onClick = { openAppDetailsSettings(this@MainActivity) },
                    ),
                ),
            )
            addView(GravBoxViewKit.buildHairline(this@MainActivity, 10f, 10f))

            addView(
                buildBridgeRow(
                    title = t.t("Accessibility", "无障碍服务"),
                    subtitle = t.t("Screen view, UI tree, tap & text", "截屏、界面结构、点击与输入"),
                    enabled = accEnabled,
                    showStatus = true,
                    actionLabel = if (accEnabled) t.t("Done", "已开") else t.t("Open", "开启"),
                    onClick = { openSystemSettings(this@MainActivity, Settings.ACTION_ACCESSIBILITY_SETTINGS) },
                ),
            )
            addView(GravBoxViewKit.buildHairline(this@MainActivity, 8f, 8f))

            addView(
                buildBridgeRow(
                    title = t.t("Notifications", "通知读取"),
                    subtitle = t.t("Read recent notifications (cap 50)", "读取最近 50 条内存通知"),
                    enabled = notifEnabled,
                    showStatus = true,
                    actionLabel = if (notifEnabled) t.t("Done", "已开") else t.t("Open", "开启"),
                    onClick = { openSystemSettings(this@MainActivity, Settings.ACTION_NOTIFICATION_LISTENER_SETTINGS) },
                ),
            )
            addView(GravBoxViewKit.buildHairline(this@MainActivity, 8f, 8f))

            addView(
                buildBridgeRow(
                    title = t.t("Background Pop-ups", "后台弹出界面"),
                    subtitle = t.t("MIUI / ColorOS / OriginOS app launch", "小米/OPPO/vivo 后台拉起应用"),
                    enabled = false,
                    showStatus = false,
                    actionLabel = t.t("Settings", "设置"),
                    onClick = { openOemPopupPermissionSettings(this@MainActivity) },
                ),
            )

            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
                addView(GravBoxViewKit.buildHairline(this@MainActivity, 8f, 8f))
                addView(
                    buildBridgeRow(
                        title = t.t("Status Notification", "状态通知"),
                        subtitle = t.t("Persistent Quick Pause bar", "常驻快捷暂停通知栏"),
                        enabled = postNotifGranted,
                        showStatus = true,
                        actionLabel = if (postNotifGranted) t.t("Done", "已开") else t.t("Grant", "授权"),
                        onClick = {
                            if (!postNotifGranted) {
                                postNotifLauncher.launch(Manifest.permission.POST_NOTIFICATIONS)
                            } else {
                                openAppDetailsSettings(this@MainActivity)
                            }
                        },
                    ),
                )
            }
        }
        parent.addView(bridgesCard, GravBoxViewKit.cardParams(this, 12f))

        // 4. App Version Update Checker & Device Diagnostics Card
        val updateDiagCard = GravBoxViewKit.buildGlassCard(context = this) {
            val upd = availableUpdate
            val updateSubtitle = when (val res = lastUpdateResult) {
                is UpdateCheckResult.UpdateAvailable ->
                    t.updateFoundSummary(res.currentVersion, res.release.versionName)
                is UpdateCheckResult.UpToDate ->
                    t.updateUpToDate(res.currentVersion)
                is UpdateCheckResult.NoReleasesYet ->
                    t.updateNoReleasesYet
                is UpdateCheckResult.Error ->
                    t.updateCheckFailed(res.reason)
                null ->
                    "${t.updateCurrentPrefix}: v${BuildConfig.VERSION_NAME} (code ${BuildConfig.VERSION_CODE})"
            }
            val statusColor = when (lastUpdateResult) {
                is UpdateCheckResult.UpdateAvailable -> p.accent
                is UpdateCheckResult.UpToDate -> p.success
                is UpdateCheckResult.Error -> p.warning
                else -> p.textMuted
            }

            addView(
                GravBoxViewKit.buildCardHeader(
                    context = this@MainActivity,
                    title = t.updateSectionTitle,
                    subtitle = updateSubtitle,
                    trailing = if (upd != null) {
                        GravBoxViewKit.buildStatusPill(
                            this@MainActivity,
                            t.updateFoundBadge(upd.versionName),
                            p.accent,
                        )
                    } else {
                        GravBoxViewKit.buildStatusPill(
                            this@MainActivity,
                            "v${BuildConfig.VERSION_NAME}",
                            statusColor,
                            withDot = false,
                        )
                    },
                ),
            )

            val updateBtnRow = LinearLayout(this@MainActivity).apply {
                orientation = LinearLayout.HORIZONTAL
                gravity = Gravity.CENTER_VERTICAL
                clipChildren = false
                clipToPadding = false
                addView(
                    GravBoxViewKit.buildClearButton(
                        context = this@MainActivity,
                        label = if (isCheckingUpdate) t.updateChecking else t.updateCheckAction,
                        size = GlassButtonSize.SM,
                        icon = GlassIconType.REFRESH,
                        enabled = !isCheckingUpdate,
                        onClick = { runUpdateCheck(manual = true) },
                    ),
                    LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f).apply {
                        marginEnd = glassDpPx(6f)
                    },
                )
                if (upd != null) {
                    addView(
                        GravBoxViewKit.buildTintedButton(
                            context = this@MainActivity,
                            label = t.updateAvailableAction,
                            tintColor = p.accent,
                            size = GlassButtonSize.SM,
                            icon = GlassIconType.DOWNLOAD,
                            onClick = { showUpdateDialog(upd) },
                        ),
                        LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f),
                    )
                } else {
                    addView(
                        GravBoxViewKit.buildClearButton(
                            context = this@MainActivity,
                            label = t.updateOpenReleases,
                            size = GlassButtonSize.SM,
                            icon = GlassIconType.SPARKLE,
                            onClick = {
                                val res = AppUpdateChecker.openUrlInBrowser(
                                    this@MainActivity,
                                    AppUpdateChecker.RELEASES_PAGE_URL,
                                )
                                if (res is UpdateDownloadResult.OpenedInBrowser) {
                                    GlassToaster.of(this@MainActivity).show(
                                        t.updateSectionTitle,
                                        t.updateBrowserOpened,
                                        icon = GlassIconType.SPARKLE,
                                    )
                                }
                            },
                        ),
                        LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f),
                    )
                }
            }
            addView(
                updateBtnRow,
                LinearLayout.LayoutParams(
                    ViewGroup.LayoutParams.MATCH_PARENT,
                    ViewGroup.LayoutParams.WRAP_CONTENT,
                ).apply { topMargin = glassDpPx(10f) },
            )

            addView(GravBoxViewKit.buildHairline(this@MainActivity, 12f, 10f))

            // Collapsible Device Diagnostics
            addView(
                GravBoxViewKit.buildCardHeader(
                    context = this@MainActivity,
                    title = t.t("Device Diagnostics", "设备诊断与侧载说明"),
                    subtitle = "Android ${Build.VERSION.RELEASE} · API ${Build.VERSION.SDK_INT}",
                    trailing = GravBoxViewKit.buildClearButton(
                        context = this@MainActivity,
                        label = if (diagnosticsExpanded) t.t("Hide", "收起") else t.t("Details", "详情"),
                        icon = if (diagnosticsExpanded) GlassIconType.CHEVRON_UP else GlassIconType.CHEVRON_DOWN,
                        size = GlassButtonSize.XS,
                        onClick = {
                            diagnosticsExpanded = !diagnosticsExpanded
                            renderPage(force = true)
                        },
                    ),
                ),
            )

            if (diagnosticsExpanded) {
                addView(GravBoxViewKit.buildHairline(this@MainActivity, 10f, 8f))
                addView(
                    GravBoxViewKit.buildKeyValueRow(
                        this@MainActivity,
                        t.t("Platform", "平台"),
                        GravBoxProtocol.PLATFORM,
                        monospace = true,
                    ),
                )
                addView(GravBoxViewKit.buildHairline(this@MainActivity, 8f, 8f))
                addView(
                    GravBoxViewKit.buildKeyValueRow(
                        this@MainActivity,
                        t.t("App Version", "应用版本"),
                        "v${BuildConfig.VERSION_NAME} (${BuildConfig.VERSION_CODE})",
                        monospace = true,
                    ),
                )
                addView(GravBoxViewKit.buildHairline(this@MainActivity, 8f, 8f))
                addView(
                    GravBoxViewKit.buildKeyValueRow(
                        this@MainActivity,
                        t.t("Glass Renderer", "液态玻璃引擎"),
                        GlassConfig.tierLabel,
                    ),
                )
                addView(GravBoxViewKit.buildHairline(this@MainActivity, 8f, 8f))
                addView(
                    GravBoxViewKit.buildKeyValueRow(
                        this@MainActivity,
                        t.t("Screenshot API", "截屏能力"),
                        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
                            t.t("Supported", "支持")
                        } else {
                            t.t("Unsupported", "不支持")
                        },
                    ),
                )
                addView(GravBoxViewKit.buildHairline(this@MainActivity, 8f, 8f))
                addView(
                    GravBoxViewKit.buildKeyValueRow(
                        this@MainActivity,
                        t.t("Foreground Service", "前台服务"),
                        if (rt.serviceRunning) t.t("Running", "运行中") else t.t("Stopped", "已停止"),
                    ),
                )
                addView(GravBoxViewKit.buildHairline(this@MainActivity, 8f, 8f))
                addView(
                    GravBoxViewKit.buildKeyValueRow(
                        this@MainActivity,
                        t.t("Notification Buffer", "通知缓存"),
                        if (notifEnabled) {
                            "${GravBoxNotificationService.bufferedCount()}/${GravBoxNotificationService.MAX_BUFFER_SIZE}"
                        } else {
                            t.t("Disabled", "未开启")
                        },
                        monospace = notifEnabled,
                    ),
                )
                addView(GravBoxViewKit.buildHairline(this@MainActivity, 8f, 8f))
                addView(
                    GravBoxViewKit.buildKeyValueRow(
                        this@MainActivity,
                        t.t("Last Pong", "最近心跳"),
                        if (rt.lastPongTs > 0L) rt.lastPongTs.toString() else t.t("None", "暂无"),
                        monospace = rt.lastPongTs > 0L,
                    ),
                )
                addView(GravBoxViewKit.buildHairline(this@MainActivity, 8f, 8f))
                addView(
                    TextView(this@MainActivity).apply {
                        text = t.t(
                            "Android 13–15 sideload tip: if toggles are grayed out, open App Info → ⋮ → Allow restricted settings.",
                            "Android 13–15 侧载提示：若开关灰色，进入「应用信息」→ 右上角 ⋮ →「允许受限制的设置」。",
                        )
                        setTextSize(TypedValue.COMPLEX_UNIT_SP, 12f)
                        setLineSpacing(glassDp(2f), 1f)
                        setTextColor(p.textMuted)
                    },
                )
                addView(
                    GravBoxViewKit.buildClearButton(
                        context = this@MainActivity,
                        label = t.t("Open App Info", "打开应用信息"),
                        size = GlassButtonSize.SM,
                        icon = GlassIconType.INFO,
                        onClick = { openAppDetailsSettings(this@MainActivity) },
                    ),
                    LinearLayout.LayoutParams(
                        ViewGroup.LayoutParams.WRAP_CONTENT,
                        ViewGroup.LayoutParams.WRAP_CONTENT,
                    ).apply { topMargin = glassDpPx(8f) },
                )
            }
        }
        parent.addView(updateDiagCard, GravBoxViewKit.cardParams(this, 12f))
    }

    private fun buildBridgeRow(
        title: String,
        subtitle: String,
        enabled: Boolean,
        showStatus: Boolean,
        actionLabel: String,
        onClick: () -> Unit,
    ): LinearLayout {
        val p = GlassConfig.palette
        val trailingRow = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            if (showStatus && enabled) {
                addView(
                    GravBoxViewKit.buildStatusPill(
                        this@MainActivity,
                        tr.t("OK", "已开"),
                        p.success,
                    ),
                    LinearLayout.LayoutParams(
                        ViewGroup.LayoutParams.WRAP_CONTENT,
                        ViewGroup.LayoutParams.WRAP_CONTENT,
                    ).apply { marginEnd = glassDpPx(6f) },
                )
            }
            val btn = if (showStatus && !enabled) {
                GravBoxViewKit.buildTintedButton(
                    context = this@MainActivity,
                    label = actionLabel,
                    tintColor = p.accent,
                    size = GlassButtonSize.XS,
                    onClick = onClick,
                )
            } else {
                GravBoxViewKit.buildClearButton(
                    context = this@MainActivity,
                    label = actionLabel,
                    size = GlassButtonSize.XS,
                    onClick = onClick,
                )
            }
            addView(btn)
        }
        return GravBoxViewKit.buildListRow(
            context = this,
            title = title,
            subtitle = subtitle,
            trailing = trailingRow,
        )
    }

    private fun buildPermissionsPage(parent: LinearLayout) {
        val t = tr
        val p = GlassConfig.palette
        val perms = currentConfig.permissions

        parent.addView(
            TextView(this).apply {
                text = t.t(
                    "Verified locally on device · disabled items reject with 403",
                    "本机实时校验 · 关闭项立即以 403 拦截",
                )
                setTextSize(TypedValue.COMPLEX_UNIT_SP, 12.5f)
                setTextColor(p.textMuted)
                setPadding(glassDpPx(6f), glassDpPx(6f), glassDpPx(6f), glassDpPx(2f))
            },
        )

        val permCard = GravBoxViewKit.buildGlassCard(context = this) {
            fun addPermItem(
                key: String,
                title: String,
                subtitle: String,
                checked: Boolean,
                highSensitivity: Boolean = false,
                extraActionLabel: String? = null,
                onExtraAction: (() -> Unit)? = null,
            ) {
                val sw = GlassSwitch(this@MainActivity).apply {
                    setCheckedImmediate(checked)
                    onCheckedChanged = { next ->
                        if (currentConfig.permissions.isEnabled(key) != next) {
                            app.configStore.setPermission(key, next)
                            app.auditStore.record(
                                action = "permission_change",
                                summary = "$key=$next",
                                status = AuditStatus.INFO,
                                code = 200,
                            )
                            GravBoxNodeService.pushStatusUpdate(this@MainActivity)
                        }
                    }
                }
                val badge = if (highSensitivity) {
                    GravBoxViewKit.buildStatusPill(
                        this@MainActivity,
                        t.t("SENSITIVE", "高敏"),
                        p.danger,
                        withDot = false,
                    )
                } else {
                    null
                }
                addView(
                    GravBoxViewKit.buildListRow(
                        context = this@MainActivity,
                        title = title,
                        subtitle = subtitle,
                        badgeView = badge,
                        trailing = sw,
                    ),
                )
                if (extraActionLabel != null && onExtraAction != null) {
                    addView(
                        GravBoxViewKit.buildTintedButton(
                            context = this@MainActivity,
                            label = extraActionLabel,
                            tintColor = p.accent,
                            size = GlassButtonSize.XS,
                            onClick = onExtraAction,
                        ),
                        LinearLayout.LayoutParams(
                            ViewGroup.LayoutParams.WRAP_CONTENT,
                            ViewGroup.LayoutParams.WRAP_CONTENT,
                        ).apply { topMargin = glassDpPx(6f) },
                    )
                }
            }

            addPermItem(
                key = "screen",
                title = t.t("Screen View", "屏幕查看"),
                subtitle = t.t("Screenshots (API 30+) & UI hierarchy", "截屏与读取界面结构"),
                checked = perms.screen,
            )
            addView(GravBoxViewKit.buildHairline(this@MainActivity, 8f, 8f))

            addPermItem(
                key = "input",
                title = t.t("Touch & Input", "点击与输入"),
                subtitle = t.t("Tap, swipe, text, keys, open app & clip", "点击、滑动、输入、按键与拉起应用"),
                checked = perms.input,
            )
            addView(GravBoxViewKit.buildHairline(this@MainActivity, 8f, 8f))

            addPermItem(
                key = "notify",
                title = t.t("Notifications & Clipboard", "通知与剪贴板"),
                subtitle = t.t("Recent notifications (50) & clipboard read", "读取最近 50 条通知与剪贴板"),
                checked = perms.notify,
            )
            addView(GravBoxViewKit.buildHairline(this@MainActivity, 8f, 8f))

            addPermItem(
                key = "sms",
                title = t.t("SMS Inbox", "短信读取"),
                subtitle = t.t("Requires both toggle and READ_SMS", "需本开关与安卓短信权限同时开启"),
                checked = perms.sms,
                highSensitivity = true,
                extraActionLabel = if (perms.sms && !smsRuntimeGranted) {
                    t.t("Grant READ_SMS", "授予短信权限")
                } else {
                    null
                },
                onExtraAction = { smsPermLauncher.launch(Manifest.permission.READ_SMS) },
            )
            addView(GravBoxViewKit.buildHairline(this@MainActivity, 8f, 8f))

            addPermItem(
                key = "camera",
                title = t.t("Camera", "相机拍照"),
                subtitle = t.t("Headless background capture returns 501", "后台无界面拍照安全返回 501"),
                checked = perms.camera,
            )
            addView(GravBoxViewKit.buildHairline(this@MainActivity, 8f, 8f))

            addPermItem(
                key = "location",
                title = t.t("Location", "GPS 定位"),
                subtitle = t.t("Cached or fresh fix when location granted", "需本开关与安卓定位权限同时开启"),
                checked = perms.location,
                extraActionLabel = if (perms.location && !locRuntimeGranted) {
                    t.t("Grant Location", "授予定位权限")
                } else {
                    null
                },
                onExtraAction = { locPermLauncher.launch(Manifest.permission.ACCESS_FINE_LOCATION) },
            )
        }
        parent.addView(permCard, GravBoxViewKit.cardParams(this, 8f))
    }

    private fun buildAuditPage(parent: LinearLayout) {
        val t = tr
        val p = GlassConfig.palette
        val entries = currentAuditEntries

        val headerRow = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            setPadding(glassDpPx(4f), glassDpPx(6f), glassDpPx(4f), glassDpPx(4f))
            val leftCol = LinearLayout(this@MainActivity).apply {
                orientation = LinearLayout.VERTICAL
                addView(
                    TextView(this@MainActivity).apply {
                        text = t.t("Audit Log", "操作审计")
                        setTextSize(TypedValue.COMPLEX_UNIT_SP, 18f)
                        typeface = Typeface.create(Typeface.DEFAULT, Typeface.BOLD)
                        setTextColor(p.text)
                    },
                )
                addView(
                    TextView(this@MainActivity).apply {
                        text = t.t("${entries.size} entries · cap 500", "共 ${entries.size} 条 · 上限 500")
                        setTextSize(TypedValue.COMPLEX_UNIT_SP, 12.5f)
                        setTextColor(p.textMuted)
                    },
                )
            }
            addView(leftCol, LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
            addView(
                GravBoxViewKit.buildClearButton(
                    context = this@MainActivity,
                    label = t.t("Clear", "清空"),
                    size = GlassButtonSize.XS,
                    icon = GlassIconType.TRASH,
                    textColor = p.danger,
                    enabled = entries.isNotEmpty(),
                    onClick = {
                        GlassDialog.show(
                            activity = this@MainActivity,
                            title = t.t("Clear Audit Log?", "清空全部操作审计记录？"),
                            description = t.t(
                                "All locally recorded command entries will be removed.",
                                "将删除本机保存的所有历史指令审计记录。",
                            ),
                            confirmText = t.t("Clear", "清空"),
                            cancelText = t.t("Cancel", "取消"),
                            onConfirm = {
                                app.auditStore.clear()
                                GlassToaster.of(this@MainActivity).show(
                                    t.t("Cleared", "已清空审计日志"),
                                    icon = GlassIconType.CHECK,
                                )
                            },
                        )
                    },
                ),
            )
        }
        parent.addView(headerRow)

        if (entries.isEmpty()) {
            val emptyCard = GravBoxViewKit.buildGlassCard(context = this, padVDp = 32f) {
                gravity = Gravity.CENTER_HORIZONTAL
                addView(
                    TextView(this@MainActivity).apply {
                        text = t.t("No commands recorded yet.", "暂无操作记录。")
                        gravity = Gravity.CENTER
                        setTextSize(TypedValue.COMPLEX_UNIT_SP, 14.5f)
                        setTextColor(p.textMuted)
                    },
                )
            }
            parent.addView(emptyCard, GravBoxViewKit.cardParams(this, 8f))
            return
        }

        val visible = entries.take(100)
        visible.forEach { entry ->
            val badgeColor = when (entry.status) {
                AuditStatus.ALLOWED -> p.success
                AuditStatus.BLOCKED -> p.danger
                AuditStatus.FAILED -> p.warning
                AuditStatus.INFO -> p.accent
            }
            val statusText = when (entry.status) {
                AuditStatus.ALLOWED -> t.t("Allowed", "允许")
                AuditStatus.BLOCKED -> t.t("Blocked", "拦截")
                AuditStatus.FAILED -> t.t("Failed", "失败")
                AuditStatus.INFO -> t.t("Info", "信息")
            }
            val timeText = auditTimeFormatter.format(Date(entry.timestampMs))
            val metaLine = buildString {
                append(timeText)
                if (entry.code > 0) append(" · ${entry.code}")
                if (entry.durationMs > 0) append(" · ${entry.durationMs}ms")
                if (entry.summary.isNotBlank()) append(" · ${entry.summary}")
            }

            val card = GravBoxViewKit.buildGlassCard(context = this, padHDp = 16f, padVDp = 12f) {
                val topRow = LinearLayout(this@MainActivity).apply {
                    orientation = LinearLayout.HORIZONTAL
                    gravity = Gravity.CENTER_VERTICAL
                    addView(
                        TextView(this@MainActivity).apply {
                            text = entry.action
                            typeface = Typeface.MONOSPACE
                            setTextSize(TypedValue.COMPLEX_UNIT_SP, 13.5f)
                            setTextColor(p.text)
                            maxLines = 1
                            ellipsize = TextUtils.TruncateAt.END
                        },
                        LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f).apply {
                            marginEnd = glassDpPx(8f)
                        },
                    )
                    addView(GravBoxViewKit.buildStatusPill(this@MainActivity, statusText, badgeColor))
                }
                addView(topRow)

                addView(
                    TextView(this@MainActivity).apply {
                        text = metaLine
                        setTextSize(TypedValue.COMPLEX_UNIT_SP, 12f)
                        setTextColor(p.textMuted)
                        maxLines = 2
                        ellipsize = TextUtils.TruncateAt.END
                        setPadding(0, glassDpPx(4f), 0, 0)
                    },
                )

                if (entry.detail.isNotBlank()) {
                    addView(
                        TextView(this@MainActivity).apply {
                            text = entry.detail
                            setTextSize(TypedValue.COMPLEX_UNIT_SP, 12f)
                            setTextColor(
                                if (entry.status == AuditStatus.BLOCKED || entry.status == AuditStatus.FAILED) {
                                    badgeColor
                                } else {
                                    p.warning
                                },
                            )
                            setPadding(0, glassDpPx(3f), 0, 0)
                        },
                    )
                }
            }
            parent.addView(card, GravBoxViewKit.cardParams(this, 8f))
        }
    }

    private fun maybeAutoCheckForUpdates() {
        val lastMs = app.configStore.current.lastUpdateCheckMs
        val now = System.currentTimeMillis()
        if (now - lastMs >= AppUpdateChecker.AUTO_CHECK_INTERVAL_MS) {
            runUpdateCheck(manual = false)
        }
    }

    private fun runUpdateCheck(manual: Boolean) {
        if (isCheckingUpdate) return
        isCheckingUpdate = true
        if (manual) renderPage(force = false)

        lifecycleScope.launch {
            val res = AppUpdateChecker.checkForUpdate(currentVersion = BuildConfig.VERSION_NAME)
            isCheckingUpdate = false
            lastUpdateResult = res
            app.configStore.recordUpdateCheck(System.currentTimeMillis())

            val t = tr
            when (res) {
                is UpdateCheckResult.UpdateAvailable -> {
                    availableUpdate = res.release
                    renderPage(force = false)
                    if (manual) {
                        showUpdateDialog(res.release)
                    } else {
                        GlassToaster.of(this@MainActivity).show(
                            title = t.updateFoundTitle(res.release.versionName),
                            description = t.updateFoundSummary(res.currentVersion, res.release.versionName),
                            actionLabel = t.updateAvailableAction,
                            onAction = { showUpdateDialog(res.release) },
                            icon = GlassIconType.DOWNLOAD,
                            durationMs = 7000L,
                        )
                    }
                }

                is UpdateCheckResult.UpToDate -> {
                    availableUpdate = null
                    renderPage(force = false)
                    if (manual) {
                        GlassToaster.of(this@MainActivity).show(
                            title = t.updateSectionTitle,
                            description = t.updateUpToDate(res.currentVersion),
                            icon = GlassIconType.CHECK,
                        )
                    }
                }

                is UpdateCheckResult.NoReleasesYet -> {
                    availableUpdate = null
                    renderPage(force = false)
                    if (manual) {
                        GlassToaster.of(this@MainActivity).show(
                            title = t.updateSectionTitle,
                            description = t.updateNoReleasesYet,
                            icon = GlassIconType.INFO,
                        )
                    }
                }

                is UpdateCheckResult.Error -> {
                    renderPage(force = false)
                    if (manual) {
                        GlassToaster.of(this@MainActivity).show(
                            title = t.updateSectionTitle,
                            description = t.updateCheckFailed(res.reason),
                            icon = GlassIconType.INFO,
                        )
                    }
                }
            }
        }
    }

    private fun showUpdateDialog(release: ReleaseInfo) {
        val t = tr
        val p = GlassConfig.palette
        val sizeStr = AppUpdateChecker.formatBytes(release.apkSizeBytes)
        val headerMeta = buildString {
            append("v${BuildConfig.VERSION_NAME} → v${release.versionName}")
            if (sizeStr.isNotEmpty()) append(" · $sizeStr")
            if (release.prerelease) append(" · Pre-release")
        }

        val notesBox = ScrollView(this).apply {
            background = GradientDrawable().apply {
                cornerRadius = glassDp(16f)
                setColor(withAlpha(if (p.isDark) Color.WHITE else Color.BLACK, if (p.isDark) 0.08f else 0.05f))
            }
            setPadding(glassDpPx(12f), glassDpPx(10f), glassDpPx(12f), glassDpPx(10f))
            addView(
                TextView(this@MainActivity).apply {
                    text = release.notes.ifBlank { t.updateNoNotes }
                    setTextSize(TypedValue.COMPLEX_UNIT_SP, 12.5f)
                    setLineSpacing(glassDp(2.5f), 1f)
                    setTextColor(p.text)
                },
            )
            layoutParams = LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                glassDpPx(150f),
            )
        }

        GlassDialog.show(
            activity = this,
            title = t.updateFoundTitle(release.versionName),
            description = headerMeta,
            confirmText = if (release.apkDownloadUrl != null) t.updateDownloadAction else t.updateOpenReleases,
            cancelText = t.updateLaterAction,
            customContent = notesBox,
            onConfirm = {
                when (val dl = AppUpdateChecker.downloadOrOpenRelease(this@MainActivity, release)) {
                    is UpdateDownloadResult.EnqueuedDownload -> {
                        GlassToaster.of(this@MainActivity).show(
                            title = t.updateDownloadAction,
                            description = t.updateDownloadStarted(dl.fileName),
                            icon = GlassIconType.DOWNLOAD,
                        )
                    }
                    is UpdateDownloadResult.OpenedInBrowser -> {
                        GlassToaster.of(this@MainActivity).show(
                            title = t.updateOpenReleases,
                            description = t.updateBrowserOpened,
                            icon = GlassIconType.SPARKLE,
                        )
                    }
                    is UpdateDownloadResult.Failed -> {
                        GlassToaster.of(this@MainActivity).show(
                            title = t.updateSectionTitle,
                            description = t.updateCheckFailed(dl.reason),
                            icon = GlassIconType.INFO,
                        )
                    }
                }
            },
        )
    }

    private fun surfaceFromKey(key: String): GlassSurface = when (key.lowercase(Locale.US)) {
        NodeConfig.SURFACE_LIQUID -> GlassSurface.LIQUID
        NodeConfig.SURFACE_CLEAR -> GlassSurface.CLEAR
        NodeConfig.SURFACE_FROSTED -> GlassSurface.FROSTED
        else -> GlassSurface.HYBRID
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
