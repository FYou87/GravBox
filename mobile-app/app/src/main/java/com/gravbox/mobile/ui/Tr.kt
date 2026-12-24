package com.gravbox.mobile.ui

import androidx.compose.runtime.staticCompositionLocalOf

/** Runtime-switchable bilingual (Chinese / English) translator for the Compose UI. */
class Tr(val zh: Boolean) {
    fun t(en: String, zhText: String): String = if (zh) zhText else en

    // Compact 5-tab bottom navigation labels (crisp on 1080px screens)
    val tabHome: String get() = t("Home", "概览")
    val tabPerms: String get() = t("Perms", "权限")
    val tabServer: String get() = t("Server", "服务端")
    val tabAudit: String get() = t("Audit", "审计")
    val tabSettings: String get() = t("Settings", "设置")

    // Local Termux Server Tab (Mode B)
    val serverStatusTitle: String get() = t("Local Termux Server", "本机 Termux 服务端")
    val serverStatusSubtitle: String
        get() = t(
            "Manage Mode B (local GravBox Feishu server & Mobile PWA) running in Termux on this phone.",
            "直接在本机通过 Termux 管理模式 B（本机 GravBox 飞书服务端与移动控制台）。",
        )
    val termuxLabel: String get() = t("Termux", "Termux")
    val termuxApiLabel: String get() = t("Termux:API", "Termux:API")
    val localPwaLabel: String get() = t("Local PWA Node (127.0.0.1:8765)", "本机 PWA 节点 (127.0.0.1:8765)")
    val localBotLabel: String get() = t("GravBox Bot (bot.py)", "GravBox 服务端 (bot.py)")

    val badgeInstalled: String get() = t("Installed", "已安装")
    val badgeNotInstalled: String get() = t("Not Installed", "未安装")
    val badgeOnline: String get() = t("Online", "在线")
    val badgeOffline: String get() = t("Offline", "未运行")
    val badgeRunning: String get() = t("Running", "运行中")
    val badgeStopped: String get() = t("Stopped", "已停止")
    val badgeNodeOffline: String get() = t("Node Offline", "节点离线")

    fun botRunningBadge(pid: Int?): String = if (pid != null) {
        t("Running · PID $pid", "运行中 · PID $pid")
    } else {
        badgeRunning
    }

    fun uptimeLabel(secs: Long): String {
        val text = when {
            secs < 60L -> "${secs}s"
            secs < 3600L -> "${secs / 60L}m ${secs % 60L}s"
            else -> "${secs / 3600L}h ${(secs % 3600L) / 60L}m"
        }
        return t("Uptime: $text", "已运行：$text")
    }

    val nodeModeLabel: String get() = t("Node Mode", "运行模式")
    val modeServer: String get() = t("Server", "本机服务端")
    val modeDual: String get() = t("Dual", "双模式")
    val modePeripheral: String get() = t("Peripheral", "远程外设")

    val configMissingHint: String
        get() = t(
            "config.json not found yet — configure it in the Embedded Console or run init_deploy.py in Termux.",
            "尚未检测到 config.json — 可打开下方内嵌控制台配置，或在 Termux 中运行 init_deploy.py。",
        )

    // Quick Controls
    val quickControlsTitle: String get() = t("Quick Controls", "快捷控制")
    val launchTermuxNode: String get() = t("Launch Termux Node", "拉起 Termux 节点")
    val refreshStatus: String get() = t("Refresh", "刷新状态")
    val checkingStatus: String get() = t("Checking...", "检测中…")
    val openTermuxDirect: String get() = t("Open Termux", "打开 Termux")

    val localBotControlsTitle: String get() = t("Local Feishu Server Controls", "本机飞书服务端控制")
    val startLocalBot: String get() = t("Start Bot", "启动本机飞书服务端")
    val stopLocalBot: String get() = t("Stop Bot", "停止服务端")
    val openEmbeddedConsole: String get() = t("Open Embedded Console", "打开内嵌完整控制台")
    val openInBrowser: String get() = t("Open in Browser", "浏览器打开")

    // Embedded WebView Console
    val embeddedConsoleTitle: String get() = t("Embedded Console", "内嵌控制台")
    val closeEmbeddedConsole: String get() = t("Close", "关闭")
    val reloadConsole: String get() = t("Reload", "刷新页面")
    val blockedExternalUrlHint: String
        get() = t(
            "Blocked external navigation — embedded console is strictly limited to http://127.0.0.1:8765.",
            "已拦截外部页面跳转 — 内嵌控制台严格限制访问 http://127.0.0.1:8765。",
        )
    val webViewLoadErrorHint: String
        get() = t(
            "Unable to load http://127.0.0.1:8765. Ensure the Termux Mobile PWA node is running.",
            "无法加载 http://127.0.0.1:8765，请确认 Termux 本机节点正在运行。",
        )

    // Action feedback & permission hints
    val launchSentHint: String
        get() = t(
            "Sent launch command to Termux. Refreshing status shortly (if nothing starts, verify 'allow-external-apps = true' in ~/.termux/termux.properties).",
            "已向 Termux 发送拉起指令，正在自动检测状态（若未启动请确认 ~/.termux/termux.properties 已设置 allow-external-apps = true）。",
        )
    val launchNotInstalledHint: String
        get() = t(
            "Termux is not installed. Please install official Termux & Termux:API from GitHub Releases or F-Droid first.",
            "未检测到 Termux。请先从 GitHub Releases 或 F-Droid 安装官方 Termux 与 Termux:API。",
        )
    val launchPermDeniedHint: String
        get() = t(
            "Termux RUN_COMMAND permission was denied (or 'allow-external-apps = true' is missing in ~/.termux/termux.properties). Grant permission in App Info or open Termux directly below.",
            "Termux RUN_COMMAND 权限未授予（或 ~/.termux/termux.properties 未开启 allow-external-apps = true）。请在系统设置中授权，或直接点击下方打开 Termux。",
        )

    fun launchFailedHint(detail: String): String = t(
        "Could not start Termux node ($detail). Open Termux directly and run: cd ~/GravBox && ./start_termux.sh --with-pwa",
        "拉起 Termux 节点失败（$detail）。可直接打开 Termux 并运行：cd ~/GravBox && ./start_termux.sh --with-pwa",
    )

    val botStartedHint: String get() = t("Local GravBox server started.", "本机 GravBox 服务端已启动。")
    val botAlreadyRunningHint: String get() = t("Local GravBox server is already running.", "本机 GravBox 服务端已在运行中。")
    val botStoppedHint: String get() = t("Local GravBox server stopped.", "本机 GravBox 服务端已停止。")
    fun modeSwitchedHint(mode: String): String = t("Node mode switched to $mode.", "已切换运行模式为 $mode。")
    fun actionErrorHint(detail: String): String = t("Action failed: $detail", "操作失败：$detail")
    val copiedToClipboardHint: String get() = t("Copied command to clipboard.", "已复制命令到剪贴板。")
    val copyAction: String get() = t("Copy", "复制")

    // Logs preview
    val recentLogsTitle: String get() = t("Recent Server Logs", "最近服务端日志")
    val showLogs: String get() = t("Show Logs", "查看日志")
    val hideLogs: String get() = t("Hide Logs", "收起日志")
    val noLogsYet: String get() = t("No server logs yet.", "暂无服务端日志。")

    // Setup Guide Card
    val setupGuideTitle: String get() = t("Local Termux Setup Guide", "Termux 本机部署指引")
    val setupStep1: String
        get() = t(
            "1. Install official Termux & Termux:API from GitHub Releases or F-Droid (do not use the outdated Google Play build).",
            "1. 从 GitHub Releases 或 F-Droid 安装官方 Termux 与 Termux:API（切勿安装 Google Play 旧版）。",
        )
    val setupStep2: String
        get() = t(
            "2. Open Termux and run the one-click installer (installs Python, agy CLI, and start_termux.sh):",
            "2. 打开 Termux 运行一键安装脚本（自动安装 Python、agy CLI 并生成 start_termux.sh）：",
        )
    val setupStep3: String
        get() = t(
            "3. Enable external app launch in ~/.termux/termux.properties so one-tap launch from this APK works:",
            "3. 在 ~/.termux/termux.properties 中开启外部应用调用，以支持本应用一键拉起：",
        )
    val setupStep4: String
        get() = t(
            "4. You can also start manually anytime inside Termux with: cd ~/GravBox && ./start_termux.sh --with-pwa",
            "4. 也可随时在 Termux 手动执行 cd ~/GravBox && ./start_termux.sh --with-pwa 启动服务端与控制台。",
        )
}

val LocalTr = staticCompositionLocalOf { Tr(zh = false) }
