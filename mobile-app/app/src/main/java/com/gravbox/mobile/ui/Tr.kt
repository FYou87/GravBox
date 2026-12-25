package com.gravbox.mobile.ui

/** Runtime-switchable bilingual (Chinese / English) translator for the native Android View UI. */
class Tr(val zh: Boolean) {
    fun t(en: String, zhText: String): String = if (zh) zhText else en

    // Top-level 2-mode segmented switcher
    val bigTabPeripheral: String get() = t("Remote", "远程外设")
    val bigTabPhoneServer: String get() = t("Server", "手机服务端")

    // Floating dock — Remote mode (3 items)
    val tabConnect: String get() = t("Connect", "连接")
    val tabPerms: String get() = t("Perms", "权限")
    val tabAudit: String get() = t("Audit", "审计")

    // Floating dock — Server mode (2 items)
    val tabServerSetup: String get() = t("Setup", "配置")
    val tabServerLogs: String get() = t("Logs", "日志")

    // Top bar utility pills
    val backdropAurora: String get() = t("Aurora", "极光")
    val backdropGrid: String get() = t("Grid", "网格")
    val themeDark: String get() = t("Dark", "深色")
    val themeLight: String get() = t("Light", "浅色")

    // Top bar 1-word status capsules
    val pillBotRunning: String get() = t("Running", "运行中")
    val pillEngineReady: String get() = t("Ready", "已就绪")
    val pillEngineOff: String get() = t("Offline", "未启动")

    // Slide-to-confirm emergency control
    val slideToPause: String get() = t("Slide to pause", "右滑立即急停")
    val slideToResume: String get() = t("Slide to resume", "右滑恢复控制")
    val slideConfirmedPaused: String get() = t("Paused", "已急停")
    val slideConfirmedResumed: String get() = t("Resumed", "已恢复")
    val badgeArmed: String get() = t("Armed", "就绪")
    val badgePaused: String get() = t("Paused", "急停")

    // App Version Update Checker
    val updateSectionTitle: String get() = t("App Updates", "版本更新检测")
    val updateCheckAction: String get() = t("Check Update", "检查更新")
    val updateChecking: String get() = t("Checking…", "检测中…")
    val updateAvailableAction: String get() = t("Update", "立即更新")
    val updateDownloadAction: String get() = t("Download APK", "下载新版本")
    val updateOpenReleases: String get() = t("Releases", "发布页")
    val updateLaterAction: String get() = t("Later", "稍后")
    val updateCurrentPrefix: String get() = t("Current", "当前版本")
    fun updateFoundBadge(ver: String): String = t("v$ver", "新 v$ver")
    fun updateFoundTitle(ver: String): String = t("New Version v$ver", "发现新版本 v$ver")
    fun updateFoundSummary(current: String, latest: String): String =
        t("v$current → v$latest is ready on GitHub Releases.", "v$current → v$latest 已发布。")
    fun updateUpToDate(current: String): String =
        t("Up to date (v$current).", "当前已是最新版本（v$current）。")
    val updateNoReleasesYet: String
        get() = t(
            "No official GitHub Releases published yet.",
            "仓库暂未发布正式 Release，当前为最新构建。",
        )
    fun updateCheckFailed(reason: String): String = when (reason) {
        "rate_limited" -> t("GitHub API rate limit reached. Try again later.", "GitHub 接口触发频率限制，请稍后重试。")
        else -> t("Update check failed: $reason", "检查更新失败：$reason")
    }
    fun updateDownloadStarted(fileName: String): String =
        t("Downloading $fileName to Downloads…", "已开始下载 $fileName，可在系统通知栏查看进度。")
    val updateBrowserOpened: String
        get() = t("Opened GitHub Releases in browser.", "已在浏览器中打开 GitHub 发布页。")
    val updateNoNotes: String
        get() = t("No release notes provided.", "本次发布未附带更新日志。")

    // Engine & Bot Status Panel
    val serverStatusTitle: String get() = t("Engine & Bot", "引擎与服务")
    val serverStatusSubtitle: String
        get() = t(
            "Native Termux Feishu server control",
            "本机 Termux 飞书服务端原生控制台",
        )
    val termuxLabel: String get() = t("Termux", "Termux")
    val localEngineLabel: String get() = t("Local Engine", "本机引擎")
    val localEngineSubtitle: String get() = "127.0.0.1:8765"
    val localBotLabel: String get() = t("Feishu Bot", "飞书服务端")
    val configStatusLabel: String get() = t("Feishu Config", "飞书配置")

    // Status labels
    val badgeInstalled: String get() = t("Ready", "已安装")
    val badgeNotInstalled: String get() = t("Missing", "未安装")
    val badgeOnline: String get() = t("Online", "在线")
    val badgeOffline: String get() = t("Offline", "离线")
    val badgeRunning: String get() = t("Running", "运行中")
    val badgeStopped: String get() = t("Stopped", "已停止")
    val badgeEngineOffline: String get() = t("Offline", "离线")
    val badgeConfigReady: String get() = t("Ready", "就绪")
    val badgeConfigNeeded: String get() = t("Setup", "待配")

    fun botDetailLine(pid: Int?, uptimeSecs: Long?): String {
        val parts = mutableListOf<String>()
        if (pid != null) parts.add("PID $pid")
        if (uptimeSecs != null) parts.add(uptimeCompact(uptimeSecs))
        return if (parts.isEmpty()) "bot.py" else parts.joinToString(" · ")
    }

    fun uptimeCompact(secs: Long): String = when {
        secs < 60L -> "${secs}s"
        secs < 3600L -> "${secs / 60L}m ${secs % 60L}s"
        else -> "${secs / 3600L}h ${(secs % 3600L) / 60L}m"
    }

    // Engine & Bot Action Buttons
    val launchTermuxEngine: String get() = t("Launch Engine", "拉起引擎")
    val startLocalBot: String get() = t("Start Bot", "启动服务")
    val stopLocalBot: String get() = t("Stop", "停止")
    val refreshStatus: String get() = t("Refresh", "刷新")
    val checkingStatus: String get() = t("Refreshing…", "刷新中…")
    val openTermuxDirect: String get() = t("Open Termux", "打开 Termux")

    // Friendly error messages & validation errors
    val missingCredentialsBanner: String
        get() = t(
            "Fill in Feishu App ID and App Secret below, then tap Save & Start.",
            "请填写飞书 App ID 和 App Secret，再点击「保存并启动」。",
        )
    val appIdRequiredError: String get() = t("App ID is required", "请填写飞书 App ID")
    val appSecretRequiredError: String get() = t("App Secret is required", "请填写飞书 App Secret")

    fun friendlyServerError(raw: String): String {
        val normalized = raw.trim()
        return when {
            normalized == "config_json_not_found" ||
                normalized == "missing_app_id_or_secret" ||
                normalized.contains("config_json_not_found", ignoreCase = true) ||
                normalized.contains("missing_app_id", ignoreCase = true) -> missingCredentialsBanner

            normalized.startsWith("bot_py_not_found", ignoreCase = true) -> t(
                "bot.py not found in Termux ~/GravBox. Run the installer first.",
                "未在 Termux ~/GravBox 中找到 bot.py，请先运行安装脚本。",
            )

            normalized.startsWith("invalid_backend", ignoreCase = true) -> t(
                "Unsupported backend ($normalized).",
                "不支持的后端引擎（$normalized）。",
            )

            normalized.startsWith("spawn_failed", ignoreCase = true) -> t(
                "Failed to launch bot.py ($normalized). Inspect Logs or Termux.",
                "启动 bot.py 失败（$normalized），请查看日志或打开 Termux。",
            )

            else -> actionErrorHint(normalized.ifBlank { "unknown_error" })
        }
    }

    // Native Feishu & Backend Config Form
    val configFormTitle: String get() = t("Feishu & Backend", "飞书与后端配置")
    val configSyncedBadge: String get() = t("Synced", "已同步")
    val configUnsavedBadge: String get() = t("Unsaved", "待保存")
    val configReloadAction: String get() = t("Reload", "重载")
    val configOfflineNotice: String
        get() = t(
            "Launch the local engine above to load and save config.json.",
            "拉起上方本机引擎后，即可读取并保存配置。",
        )

    val feishuAppIdLabel: String get() = t("Feishu App ID", "飞书 App ID")
    val feishuAppIdPlaceholder: String get() = "cli_xxxxxxxxxxxxxxxx"
    val feishuAppSecretLabel: String get() = t("Feishu App Secret", "飞书 App Secret")
    val feishuAppSecretConfiguredPlaceholder: String
        get() = t("Saved — leave blank to keep", "已保存，留空保持不变")
    val feishuAppSecretEmptyPlaceholder: String
        get() = t("Enter App Secret", "输入飞书 App Secret")
    val secretConfiguredHint: String
        get() = t(
            "Saved privately on device. Leave blank to keep unchanged.",
            "密钥已私密保存，留空保持不变。",
        )
    val showSecretDesc: String get() = t("Show", "显示")
    val hideSecretDesc: String get() = t("Hide", "隐藏")

    val ownerOpenIdsLabel: String get() = t("Owner Open ID", "Owner Open ID（可选）")
    val ownerOpenIdsPlaceholder: String get() = "ou_xxxx, ou_yyyy"
    val ownerOpenIdsHint: String
        get() = t(
            "Optional. Leave blank to auto-bind on first DM.",
            "逗号或空格分隔，留空则首次私聊自动绑定。",
        )

    val backendEngineLabel: String get() = t("Backend Engine", "后端引擎")
    val unifiedBrainTitle: String get() = t("Unified Brain", "单脑软隔离")
    val unifiedBrainDesc: String
        get() = t(
            "Share one brain across chats with per-chat cursors",
            "多群共享大脑上下文，按群增量隔离",
        )
    val androidGatewayTitle: String get() = t("Peripheral Gateway", "本机外设网关")
    val androidGatewayDesc: String
        get() = t(
            "Expose 127.0.0.1:8766 for Feishu /phone control",
            "开启 127.0.0.1:8766 支持飞书 /phone 操控",
        )

    val saveConfigAction: String get() = t("Save", "保存配置")
    val saveAndStartAction: String get() = t("Save & Start", "保存并启动")

    val configSavedHint: String get() = t("Configuration saved.", "配置已保存。")
    val configSavedNeedCredsHint: String
        get() = t(
            "Saved. Add App ID and App Secret before starting.",
            "配置已保存，补全 App ID 和 App Secret 后即可启动。",
        )
    val configSavedAndStartedHint: String
        get() = t("Saved and Feishu bot started.", "配置已保存，飞书服务端已启动。")
    val configSavedAlreadyRunningHint: String
        get() = t(
            "Saved. Stop and start the bot to apply changes.",
            "配置已保存，重启服务后生效。",
        )

    // Action feedback & Termux launch hints
    val launchSentHint: String
        get() = t(
            "Launch command sent to Termux. Probing engine…",
            "已发送拉起指令到 Termux，正在检测引擎…",
        )
    val launchNotInstalledHint: String
        get() = t(
            "Termux is not installed. Install from GitHub Releases or F-Droid.",
            "未检测到 Termux，请从 GitHub Releases 或 F-Droid 安装。",
        )
    val launchPermDeniedHint: String
        get() = t(
            "RUN_COMMAND denied or allow-external-apps not enabled in Termux.",
            "RUN_COMMAND 权限未授予，或 Termux 未开启 allow-external-apps。",
        )

    fun launchFailedHint(detail: String): String = t(
        "Launch failed ($detail). Open Termux and run ./start_termux.sh --with-pwa.",
        "拉起失败（$detail），可打开 Termux 运行 ./start_termux.sh --with-pwa。",
    )

    val botStartedHint: String get() = t("Feishu bot started.", "飞书服务端已启动。")
    val botAlreadyRunningHint: String get() = t("Feishu bot is already running.", "飞书服务端已在运行。")
    val botStoppedHint: String get() = t("Feishu bot stopped.", "飞书服务端已停止。")
    fun actionErrorHint(detail: String): String = t("Action failed: $detail", "操作失败：$detail")
    val copiedToClipboardHint: String get() = t("Copied to clipboard.", "已复制到剪贴板。")
    val copyAction: String get() = t("Copy", "复制")

    // Termux Helper
    val termuxHelperTitle: String get() = t("Termux Helper", "Termux 助手")
    val termuxHelperSubtitleInstalled: String get() = t("OAuth login & shell commands", "授权登录与终端命令")
    val termuxHelperSubtitleMissing: String get() = t("One-line Termux setup command", "一键安装命令")
    val termuxHelperDescInstalled: String
        get() = t(
            "Open Termux for first-time OAuth login (e.g. agy login) or shell diagnostics.",
            "在 Termux 中完成首次 OAuth 授权登录（如 agy login）或命令行排查。",
        )
    val termuxHelperDescNotInstalled: String
        get() = t(
            "Install official Termux from GitHub Releases or F-Droid, then run:",
            "从 GitHub Releases 或 F-Droid 安装官方 Termux，然后运行：",
        )
    val termuxExternalAppsHint: String
        get() = t(
            "Enable one-tap launch in Termux:",
            "开启外部调用（一键拉起必需）：",
        )

    // Native Logs Tab
    val logsTitle: String get() = t("Runtime Logs", "运行日志")
    val copyAllLogs: String get() = t("Copy", "复制")
    val logsCopiedHint: String get() = t("Logs copied to clipboard.", "已复制全部日志。")
    val noLogsYet: String
        get() = t(
            "No logs yet. Start the Feishu bot on Setup to stream output.",
            "暂无日志。请在「配置」页启动飞书服务端后刷新查看。",
        )
    val logsEngineOffline: String
        get() = t(
            "Local engine (127.0.0.1:8765) is offline. Launch it on Setup first.",
            "本机引擎（127.0.0.1:8765）离线，请先在「配置」页拉起引擎。",
        )

    fun logsCount(count: Int): String = t("$count lines", "共 $count 行")
}
