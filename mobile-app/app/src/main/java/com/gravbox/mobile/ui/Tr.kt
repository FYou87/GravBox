package com.gravbox.mobile.ui

import androidx.compose.runtime.staticCompositionLocalOf

/** Runtime-switchable bilingual (Chinese / English) translator for the Compose UI. */
class Tr(val zh: Boolean) {
    fun t(en: String, zhText: String): String = if (zh) zhText else en

    // Top-level 2-mode segmented switcher
    val bigTabPeripheral: String get() = t("Remote Peripheral", "远程外设")
    val bigTabPhoneServer: String get() = t("Phone Server", "手机服务端")

    // Big Tab 1 (Remote Peripheral) 3-item bottom navigation
    val tabConnect: String get() = t("Connect", "连接")
    val tabPerms: String get() = t("Perms", "权限")
    val tabAudit: String get() = t("Audit", "审计")

    // Big Tab 2 (Phone Server) 2-item bottom navigation
    val tabServerSetup: String get() = t("Setup", "配置与运行")
    val tabServerLogs: String get() = t("Logs", "运行日志")

    // Top bar status pills for Phone Server mode
    val pillBotRunning: String get() = t("BOT ON", "运行中")
    val pillEngineReady: String get() = t("READY", "已就绪")
    val pillEngineOff: String get() = t("OFFLINE", "未启动")

    // Engine & Bot Status Card
    val serverStatusTitle: String get() = t("Engine & Bot Status", "引擎与服务状态")
    val serverStatusSubtitle: String
        get() = t(
            "100% native control for your local GravBox Feishu server running in Termux.",
            "全原生管理本机 Termux 中的 GravBox 飞书服务端，无需浏览器。",
        )
    val termuxLabel: String get() = t("Termux", "Termux")
    val localEngineLabel: String get() = t("Local Engine (127.0.0.1:8765)", "本机引擎 (127.0.0.1:8765)")
    val localBotLabel: String get() = t("Feishu Bot (bot.py)", "飞书服务端 (bot.py)")
    val configStatusLabel: String get() = t("Feishu Config", "飞书配置状态")

    val badgeInstalled: String get() = t("Installed", "已安装")
    val badgeNotInstalled: String get() = t("Not Installed", "未安装")
    val badgeOnline: String get() = t("Online", "在线")
    val badgeOffline: String get() = t("Offline", "未运行")
    val badgeRunning: String get() = t("Running", "运行中")
    val badgeStopped: String get() = t("Stopped", "已停止")
    val badgeEngineOffline: String get() = t("Engine Offline", "引擎未启")
    val badgeConfigReady: String get() = t("Config Ready", "配置就绪")
    val badgeConfigNeeded: String get() = t("Needs Setup", "待配置")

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

    // Engine & Bot Action Buttons
    val launchTermuxEngine: String get() = t("Launch Engine", "拉起 Termux 引擎")
    val startLocalBot: String get() = t("Start Bot", "启动飞书服务端")
    val stopLocalBot: String get() = t("Stop", "停止")
    val refreshStatus: String get() = t("Refresh", "刷新")
    val checkingStatus: String get() = t("Refreshing...", "刷新中…")
    val openTermuxDirect: String get() = t("Open Termux", "打开 Termux")

    // Friendly error banners
    val missingCredentialsBanner: String
        get() = t(
            "Please fill in Feishu App ID and App Secret below, then tap 'Save & Start'.",
            "请先在下方填写飞书 App ID 和 App Secret，点击「保存并启动」",
        )

    fun friendlyServerError(raw: String): String {
        val normalized = raw.trim()
        return when {
            normalized == "config_json_not_found" ||
                normalized == "missing_app_id_or_secret" ||
                normalized.contains("config_json_not_found", ignoreCase = true) ||
                normalized.contains("missing_app_id", ignoreCase = true) -> missingCredentialsBanner

            normalized.startsWith("bot_py_not_found", ignoreCase = true) -> t(
                "bot.py was not found in Termux ~/GravBox. Run the installer command in Termux first.",
                "未在 Termux ~/GravBox 中找到 bot.py，请先在 Termux 中运行安装脚本。",
            )

            normalized.startsWith("invalid_backend", ignoreCase = true) -> t(
                "Unsupported backend engine ($normalized).",
                "不支持的后端引擎（$normalized）。",
            )

            normalized.startsWith("spawn_failed", ignoreCase = true) -> t(
                "Failed to spawn bot.py ($normalized). Check Logs or open Termux to inspect Python.",
                "启动 bot.py 失败（$normalized），请查看「运行日志」或打开 Termux 排查。",
            )

            else -> actionErrorHint(normalized.ifBlank { "unknown_error" })
        }
    }

    // Native Feishu & Backend Config Form
    val configFormTitle: String get() = t("Feishu & Backend Config", "飞书与后端配置")
    val configSyncedBadge: String get() = t("Synced", "已同步")
    val configUnsavedBadge: String get() = t("Unsaved", "待保存")
    val configReloadAction: String get() = t("Reload", "重新读取")
    val configOfflineNotice: String
        get() = t(
            "Launch the local Termux engine above to auto-load and save config.json.",
            "请先在上方拉起本机 Termux 引擎，连接后即可自动读取并保存配置。",
        )

    val feishuAppIdLabel: String get() = t("Feishu App ID", "飞书 App ID")
    val feishuAppIdPlaceholder: String get() = "cli_xxxxxxxxxxxxxxxx"
    val feishuAppSecretLabel: String get() = t("Feishu App Secret", "飞书 App Secret")
    val feishuAppSecretConfiguredPlaceholder: String
        get() = t("Configured, leave blank to keep", "已配置，留空保持不变")
    val feishuAppSecretEmptyPlaceholder: String
        get() = t("Enter Feishu App Secret", "请输入飞书应用 App Secret")
    val secretConfiguredHint: String
        get() = t(
            "App Secret is already saved on device (redacted). Leave blank to keep unchanged.",
            "App Secret 已安全保存在本机（不回显），留空保持不变。",
        )
    val showSecretDesc: String get() = t("Show secret", "显示密钥")
    val hideSecretDesc: String get() = t("Hide secret", "隐藏密钥")

    val ownerOpenIdsLabel: String get() = t("Owner Open ID (Optional)", "Owner Open ID（可选）")
    val ownerOpenIdsPlaceholder: String get() = "ou_xxxx, ou_yyyy"
    val ownerOpenIdsHint: String
        get() = t(
            "Comma/space separated. Leave blank to auto-bind on first direct message.",
            "多个 ID 用逗号或空格分隔；留空则首次私聊自动绑定。",
        )

    val backendEngineLabel: String get() = t("Backend Engine", "后端引擎")
    val unifiedBrainTitle: String get() = t("Unified Brain (unified_brain)", "单脑软隔离 (unified_brain)")
    val unifiedBrainDesc: String
        get() = t(
            "Share one continuous brain across chats with incremental per-chat cursors.",
            "多群共享同一大脑上下文，按群增量游标软隔离。",
        )
    val androidGatewayTitle: String
        get() = t("Local Peripheral Gateway (127.0.0.1:8766)", "本机外设网关 (127.0.0.1:8766)")
    val androidGatewayDesc: String
        get() = t(
            "Expose local Android gateway so Feishu /phone commands can control paired devices.",
            "开启本机外设网关，使飞书 /phone 指令可直接操控已配对手机。",
        )

    val saveConfigAction: String get() = t("Save Config", "保存配置")
    val saveAndStartAction: String get() = t("Save & Start", "保存并启动")

    val configSavedHint: String get() = t("Configuration saved.", "配置已保存。")
    val configSavedNeedCredsHint: String
        get() = t(
            "Configuration saved. Fill in Feishu App ID & App Secret before starting.",
            "配置已保存，请补全飞书 App ID 和 App Secret 后再启动。",
        )
    val configSavedAndStartedHint: String
        get() = t("Configuration saved and Feishu bot started.", "配置已保存，飞书服务端已启动。")
    val configSavedAlreadyRunningHint: String
        get() = t(
            "Configuration saved. Bot is already running — tap Stop then Start Bot to apply changes.",
            "配置已保存；飞书服务端已在运行中，如需应用新配置请先点「停止」再启动。",
        )

    // Action feedback & Termux launch hints
    val launchSentHint: String
        get() = t(
            "Sent launch command to Termux. Refreshing engine status shortly...",
            "已向 Termux 发送引擎拉起指令，正在自动检测状态…",
        )
    val launchNotInstalledHint: String
        get() = t(
            "Termux is not installed. Install official Termux from GitHub Releases or F-Droid first.",
            "未检测到 Termux。请先从 GitHub Releases 或 F-Droid 安装官方 Termux。",
        )
    val launchPermDeniedHint: String
        get() = t(
            "Termux RUN_COMMAND permission was denied (or 'allow-external-apps = true' is missing in ~/.termux/termux.properties). Grant permission or open Termux below.",
            "Termux RUN_COMMAND 权限未授予（或 ~/.termux/termux.properties 未开启 allow-external-apps = true）。请在系统设置中授权，或直接打开 Termux。",
        )

    fun launchFailedHint(detail: String): String = t(
        "Could not launch Termux engine ($detail). Open Termux directly and run: cd ~/GravBox && ./start_termux.sh --with-pwa",
        "拉起 Termux 引擎失败（$detail）。可直接打开 Termux 执行：cd ~/GravBox && ./start_termux.sh --with-pwa",
    )

    val botStartedHint: String get() = t("Feishu server started.", "飞书服务端已启动。")
    val botAlreadyRunningHint: String get() = t("Feishu server is already running.", "飞书服务端已在运行中。")
    val botStoppedHint: String get() = t("Feishu server stopped.", "飞书服务端已停止。")
    fun actionErrorHint(detail: String): String = t("Action failed: $detail", "操作失败：$detail")
    val copiedToClipboardHint: String get() = t("Copied to clipboard.", "已复制到剪贴板。")
    val copyAction: String get() = t("Copy", "复制")

    // Compact Termux Helper Card
    val termuxHelperTitle: String get() = t("Termux Helper", "Termux 助手")
    val termuxHelperDescInstalled: String
        get() = t(
            "Open Termux directly for first-time OAuth login (e.g. agy login) or shell diagnostics.",
            "首次使用可在 Termux 中完成后端 OAuth 授权登录（如 agy login）或命令行排查。",
        )
    val termuxHelperDescNotInstalled: String
        get() = t(
            "Install official Termux from GitHub Releases or F-Droid (not Google Play), then run:",
            "请从 GitHub Releases 或 F-Droid 安装官方 Termux（勿用 Google Play 旧版），然后运行：",
        )
    val termuxExternalAppsHint: String
        get() = t(
            "If one-tap engine launch does not respond, enable external apps once in Termux:",
            "若一键拉起无响应，请在 Termux 中执行一次以下命令开启外部调用：",
        )

    // Native Logs Tab
    val logsTitle: String get() = t("Runtime Logs", "运行日志")
    val copyAllLogs: String get() = t("Copy All", "复制全部日志")
    val logsCopiedHint: String get() = t("Copied all logs to clipboard.", "已复制全部日志到剪贴板。")
    val noLogsYet: String
        get() = t(
            "No server logs yet. Start the Feishu bot on the Setup tab to see live output.",
            "暂无服务端日志。请在「配置与运行」页启动飞书服务端后刷新查看。",
        )
    val logsEngineOffline: String
        get() = t(
            "Local engine (127.0.0.1:8765) is offline. Launch the Termux engine on the Setup tab first.",
            "本机引擎（127.0.0.1:8765）未运行，请先在「配置与运行」页拉起 Termux 引擎。",
        )

    fun logsCount(count: Int): String = t("$count lines", "共 $count 行")
}

val LocalTr = staticCompositionLocalOf { Tr(zh = false) }
