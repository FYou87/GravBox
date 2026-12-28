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

    // Floating dock — Server mode (3 items: Bots / Plugins / Logs)
    val tabServerSetup: String get() = t("Bots", "机器人")
    val tabServerPlugins: String get() = t("Plugins", "插件")
    val tabServerLogs: String get() = t("Logs", "日志")

    // Top bar utility pills
    val backdropAurora: String get() = t("Aurora", "极光")
    val backdropGrid: String get() = t("Grid", "网格")
    val themeDark: String get() = t("Dark", "深色")
    val themeLight: String get() = t("Light", "浅色")

    // Top bar 1-word status capsules
    val pillBotRunning: String get() = t("Running", "运行中")
    fun pillBotsRunning(count: Int): String = if (count <= 1) pillBotRunning else t("$count On", "${count}运行")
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

    // Termux Helper & Mode B 3-Step First-Time Onboarding
    val termuxHelperTitle: String get() = t("Termux Helper", "Termux 助手")
    val termuxOnboardingTitle: String get() = t("First-Time Termux Setup", "首次配置 Termux 向导")
    val termuxOnboardingSubtitle: String
        get() = t(
            "3 quick steps · Termux only, no Termux:API",
            "3 步快速就绪 · 仅需 Termux，无需 Termux:API",
        )
    val termuxHelperSubtitleInstalled: String get() = t("Engine online · shell tools", "引擎已在线 · 终端工具")
    val termuxHelperSubtitleMissing: String get() = t("One-line Termux setup command", "一键安装命令")
    val termuxStep1Title: String get() = t("1. Install Termux (1 app only)", "1. 安装 Termux（仅需 1 个 App）")
    val termuxStep1Desc: String
        get() = t(
            "Only Termux is needed — no Termux:API required. GravBox handles battery, clipboard, notifications, screenshots & accessibility natively.",
            "仅需安装 Termux，无需安装 Termux:API。电量、剪贴板、通知、截屏与无障碍均由 GravBox 原生提供。",
        )
    val termuxDownloadAction: String get() = t("Download Termux (GitHub)", "下载 Termux（GitHub 官方）")
    val termuxStep2Title: String get() = t("2. One-Time Init", "2. 首次初始化")
    val termuxStep2Badge: String get() = t("Once", "仅首次")
    val termuxStep2Desc: String
        get() = t(
            "Copy and paste once inside Termux. Installs GravBox and automatically enables allow-external-apps=true.",
            "复制命令并在 Termux 中粘贴执行一次即可，自动安装并开启 allow-external-apps=true。",
        )
    val termuxStep3Title: String get() = t("3. One-Tap Launch", "3. 一键拉起引擎")
    val termuxStep3Desc: String
        get() = t(
            "Once initialized, tap below to start. Manage all bots, plugins & logs inside GravBox without opening Termux again.",
            "初始化完成后点下方一键拉起，后续机器人、插件与日志均在 GravBox 内管理，无需再切回 Termux。",
        )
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

    // Multi-Bot Management
    val botsListTitle: String get() = t("Bot Instances", "多 Bot 实例")
    fun botsListSubtitle(running: Int, total: Int): String =
        t("$running of $total running · shared group bus", "运行中 $running / $total · 自动共享群协作总线")
    val addBotAction: String get() = t("Add Bot", "添加 Bot")
    val addBotDialogTitle: String get() = t("New Feishu Bot", "新增飞书机器人")
    val addBotDialogDesc: String
        get() = t(
            "Create an isolated bot instance with its own Feishu credentials, workspace, and plugin toggles.",
            "创建独立 Bot 实例，隔离飞书凭证、工作区与插件开关，同群自动支持多 Bot 协作。",
        )
    val botNameLabel: String get() = t("Bot Name", "机器人名称")
    val botNamePlaceholder: String get() = t("e.g. Claude Dev Bot", "例如：Claude 研发助手")
    val botHandleLabel: String get() = t("Group Handle (optional)", "群协作代号（可选）")
    val botHandlePlaceholder: String get() = t("e.g. claude-dev", "例如：claude-dev（留空自动生成）")
    val botHandleHint: String
        get() = t(
            "Used for multi-bot @handoff & /relay in shared Feishu groups.",
            "用于在同群多 Bot 接棒与 /relay 协作中标识当前机器人。",
        )
    val botAliasesLabel: String get() = t("Wake Aliases (optional)", "群聊唤醒昵称（可选）")
    val botAliasesPlaceholder: String get() = t("e.g. Assistant, Antigravity", "例如：小助手, 反重力（逗号分隔）")
    val botAliasesHint: String
        get() = t(
            "Comma-separated names to wake this bot in groups without @mention.",
            "逗号分隔，群里直呼这些昵称也能唤醒对应机器人。",
        )
    val primaryBotDefaultName: String get() = t("Primary Bot", "主机器人")
    val badgePrimaryBot: String get() = t("Primary", "主")
    val badgeNeedsRestart: String get() = t("Restart", "需重启")
    val restartBotAction: String get() = t("Restart", "重启")
    val saveAndRestartAction: String get() = t("Save & Restart", "保存并重启")
    val selectBotAction: String get() = t("Edit", "配置")
    val selectedBotBadge: String get() = t("Editing", "当前编辑")
    val deleteBotAction: String get() = t("Delete", "删除")
    val deleteBotDialogTitle: String get() = t("Delete Bot?", "确认删除该机器人？")
    fun deleteBotDialogDesc(name: String): String =
        t(
            "Stop and permanently remove \"$name\" along with its local config and sessions.",
            "将停止并永久删除「$name」及其本机配置与会话数据，无法恢复。",
        )
    val botCreatedHint: String get() = t("Bot created. Complete Feishu credentials below to start.", "已添加新机器人，请在下方补全飞书凭证后启动。")
    val botDeletedHint: String get() = t("Bot deleted.", "机器人已删除。")
    val botRestartedHint: String get() = t("Bot restarted.", "机器人已重启生效。")
    val syncOwnersAction: String get() = t("Sync Owners", "同步管理员")
    val syncOwnersAppliedHint: String get() = t("Synced known admin Open IDs.", "已同步本机已有管理员 Open ID。")
    fun gatewayPortConflictHint(otherName: String, port: Int): String =
        t(
            "Saving will exclusively transfer port $port from \"$otherName\" to this bot so they never collide.",
            "保存后将自动从「$otherName」接管 $port 端口（独占本机外设主控权，避免多 Bot 冲突）。",
        )
    val botsOfflineHint: String
        get() = t(
            "Launch the local engine above to view, add, and manage multiple bots.",
            "拉起上方本机引擎后，即可在此通过 4 步向导添加并管理多只机器人。",
        )
    val engineUpgradeHint: String
        get() = t(
            "Your Termux engine is on an older version. Run 'cd ~/GravBox && git pull' and restart it to unlock multi-bot, OAuth & plugins.",
            "检测到本机 Termux 引擎版本较旧，请在 Termux 执行 cd ~/GravBox && git pull 并重启引擎以启用多 Bot、授权向导与插件管理。",
        )

    // 4-Step Add Bot Wizard & In-App OAuth
    val wizardTitle: String get() = t("Add Bot · 4-Step Wizard", "添加新 Bot · 4 步向导")
    fun wizardStepLabel(step: Int): String = when (step) {
        0 -> t("Step 1/4 · Choose Agent", "第 1/4 步 · 选择 Agent 引擎")
        1 -> t("Step 2/4 · Authorize & Login", "第 2/4 步 · 授权登录 / 填凭据")
        2 -> t("Step 3/4 · Feishu Bot Config", "第 3/4 步 · 配置对应飞书机器人")
        else -> t("Step 4/4 · Admin & Host Control", "第 4/4 步 · 设置为管理员与主控")
    }
    val wizardStepShort1: String get() = t("1.Agent", "1 选引擎")
    val wizardStepShort2: String get() = t("2.Auth", "2 授权")
    val wizardStepShort3: String get() = t("3.Feishu", "3 配飞书")
    val wizardStepShort4: String get() = t("4.Admin", "4 管理员")
    val wizardPrevAction: String get() = t("Back", "上一步")
    val wizardNextAction: String get() = t("Next", "下一步")
    val wizardFinishStartAction: String get() = t("Create & Start", "完成创建并启动")
    val wizardFinishSaveAction: String get() = t("Save Only", "仅保存")
    val wizardAutoBindAdminTitle: String get() = t("Auto-bind First DM as Admin", "首次私聊自动认主（推荐）")
    val wizardAutoBindAdminDesc: String
        get() = t(
            "Leave Owner Open ID blank so the first person messaging this bot becomes Owner",
            "留空 Owner Open ID，首位私聊该机器人的飞书用户自动绑定为管理员",
        )
    val wizardExclusiveGatewayTitle: String get() = t("Set as Phone Host Bot (Port 8766)", "设为本机外设主控 Bot（独占 8766）")
    val wizardExclusiveGatewayDesc: String
        get() = t(
            "Exclusive binding for Feishu /phone screen control; automatically transfers from any previous host bot",
            "把本机控屏权绑定给这只 Bot，保存时自动接管 8766 端口",
        )
    val inAppOAuthStartAction: String get() = t("Start OAuth Login", "发起授权登录")
    val inAppOAuthOpenBrowserAction: String get() = t("Open Browser", "打开浏览器授权")
    val inAppOAuthCodePlaceholder: String get() = t("Paste callback code or redirect URL", "粘贴浏览器返回的授权码或回调链接")
    val inAppOAuthSubmitAction: String get() = t("Submit Code", "提交授权码")
    val inAppOAuthCancelAction: String get() = t("Cancel", "取消")
    val inAppOAuthWaitingUrl: String get() = t("Starting CLI OAuth session, waiting for login URL…", "正在拉起授权会话，等待生成登录链接…")
    val inAppOAuthSuccessHint: String get() = t("Authorization complete!", "授权登录成功！")
    val inAppOAuthFallbackTermux: String get() = t("Termux Terminal", "改用 Termux 终端")

    // Agent CLI Auth & API Key
    val agentAuthTitle: String get() = t("Agent CLI & Auth", "Agent CLI 与授权状态")
    val badgeCliReady: String get() = t("Authorized", "已授权")
    val badgeCliApiKey: String get() = t("API Key", "已配 Key")
    val badgeCliUnauth: String get() = t("Login Needed", "待授权")
    val badgeCliMissing: String get() = t("Not Installed", "未安装")
    val badgeCliChecking: String get() = t("Checking…", "检测中…")
    val authLoginAction: String get() = t("Termux Login", "Termux 授权登录")
    val installCliAction: String get() = t("Install CLI", "安装 CLI")
    val recheckAuthAction: String get() = t("Recheck", "重检")
    val authLaunchSentHint: String
        get() = t(
            "Opened Termux for login/install. Tap Recheck when done.",
            "已拉起 Termux 执行授权/安装命令，完成后点「重检」。",
        )
    val authCmdCopiedHint: String
        get() = t(
            "Command copied to clipboard. Paste it in Termux.",
            "已将命令复制到剪贴板，请切到 Termux 粘贴执行。",
        )
    fun apiKeyLabel(envName: String): String = t("API Key ($envName, optional)", "API Key（$envName，可选）")
    val apiKeyConfiguredPlaceholder: String get() = t("Saved in .env — leave blank to keep", "已私密保存至 .env，留空保持不变")
    val apiKeyEmptyPlaceholder: String get() = t("Paste API Key (written to 0600 .env)", "填入 API Key（写入 0600 私有 .env）")
    val apiKeySavedHint: String get() = t("API Key configured privately for this bot.", "当前 Bot 已配置私有 API Key，不回显明文。")

    // Plugin Management Tab
    val pluginsTitle: String get() = t("Plugin Manager", "插件管理")
    fun pluginsSummary(enabled: Int, total: Int): String =
        t("$enabled of $total enabled for selected bot", "当前 Bot 已启用 $enabled / $total 个插件")
    val pluginsBotSelectorLabel: String get() = t("Target Bot", "管理对象")
    val pluginsAgentDiscoveryTitle: String get() = t("Agent Auto-Discovery", "允许 Agent 主动调用插件")
    val pluginsAgentDiscoveryDesc: String
        get() = t(
            "Expose enabled plugin instructions to the LLM (strictly respecting Owner/All RBAC)",
            "将已启用插件的能力与指令暴露给大模型（严格遵循 Owner/All 权限隔离）",
        )
    val pluginsRestartBanner: String
        get() = t(
            "Plugin changes saved. Restart this running bot to apply.",
            "插件配置已保存，重启该运行中的 Bot 后生效。",
        )
    val pluginsBuiltinSection: String get() = t("Built-in Plugins", "官方内置插件")
    val pluginsCustomSection: String get() = t("Custom Plugins", "自定义插件")
    val pluginsEmptyNotice: String
        get() = t(
            "No plugins found under ~/GravBox/plugins/.",
            "未在 ~/GravBox/plugins/ 目录发现插件文件。",
        )
    val pluginsOfflineNotice: String
        get() = t(
            "Local engine (127.0.0.1:8765) is offline. Launch it on Bots tab first.",
            "本机引擎（127.0.0.1:8765）离线，请先在「机器人」页拉起引擎。",
        )
    val badgeScopeOwner: String get() = t("Owner", "仅管理员")
    val badgeScopeAll: String get() = t("All", "全员/群聊")
    val badgePluginTemplate: String get() = t("Template", "内置模板")
    val badgePluginEnabled: String get() = t("Active", "已启用")
    val badgePluginDisabled: String get() = t("Off", "已停用")
    val pluginConfigAction: String get() = t("Config", "参数")
    fun pluginConfigDialogTitle(name: String): String = t("Plugin Config · $name", "插件参数 · $name")
    val pluginConfigDialogDesc: String
        get() = t(
            "Edit JSON object for plugins.config (secret fields shown as [REDACTED] stay preserved).",
            "编辑 plugins.config 的 JSON 对象（[REDACTED] 占位符保持原密钥不变）。",
        )
    val pluginConfigInvalidJson: String get() = t("Invalid JSON object.", "JSON 格式不正确，需要是合法的 {} 对象。")
    val pluginToggledHint: String get() = t("Plugin updated.", "插件状态已更新。")
    val pluginConfigSavedHint: String get() = t("Plugin config saved.", "插件参数已保存。")
    val pluginHotReloadedHint: String
        get() = t(
            "Plugin hot-reloaded (no restart needed).",
            "插件已热重载生效（无需重启）。",
        )
    val pluginSettingsHotReloadedHint: String
        get() = t(
            "Plugin settings hot-reloaded.",
            "插件配置已热重载生效。",
        )

    fun pluginFriendlyName(id: String, fallback: String): String = when (id.lowercase()) {
        "android" -> t("Android Control", "手机操控 (android)")
        "autonomy" -> t("Autonomous Life", "自主闲暇生活 (autonomy)")
        "sysinfo" -> t("System Health", "系统状态 (sysinfo)")
        "autochat" -> t("Multi-Bot Meeting", "多 Bot 开会互聊 (autochat)")
        "daily_life" -> t("Daily Banter", "群聊日常冒泡 (daily_life)")
        "evolve" -> t("Self-Evolve", "经验沉淀进化 (evolve)")
        "desktop" -> t("Desktop Browser", "桌面浏览器控制 (desktop)")
        "tieba" -> t("Tieba Reader", "百度贴吧浏览 (tieba)")
        "x_browse" -> t("X / Twitter Browse", "X / 刷推浏览 (x_browse)")
        else -> fallback
    }
}
