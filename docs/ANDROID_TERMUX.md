# GravBox Android & Termux 双模式部署指南（Android Dual-Mode Guide）

GravBox 原生支持两种 Android 形态（并可同时开启 **双模式 Dual Mode**），既可以让你的 Linux 生产服务器安全远程操控手机，也可以直接把一台闲置安卓手机变成 24/7 运行的轻量级 AI Agent 服务端。

---

## 架构对比：Mode A vs Mode B

| 维度 | Mode A：手机作为远程外设（Remote Peripheral） | Mode B：手机作为 Termux 本地服务端（Local Server） |
| :--- | :--- | :--- |
| **GravBox 运行位置** | 你的 Linux 服务器（保留 `systemd-run` 内核沙箱） | Android 手机 Termux 本地（自动启用 `sandbox_mode: "local"`） |
| **手机端形态** | **原生 Android APK**（`mobile-app/`，免 Termux/ADB）或 **Termux PWA** | **Termux** + 官方原生 Bionic ARM64 `agy` 或其他 CLI |
| **飞书指令** | 管理员私聊 `/phone pair`、`/phone shot`、`/phone tap` 等 | 直接与跑在手机上的 GravBox 对话，并可叠加本机 `/phone` |
| **通信方向** | 手机主动出站 `wss://` 长连接服务器（无需手机公网 IP） | 手机直接连飞书 WebSocket 长连接（无需公网 IP） |
| **适用场景** | 主力机日常外设协同、帮查通知/截图/点 App、保留强多租户沙箱 | 闲置安卓机零服务器成本部署、离线随身 AI 节点 |

> **安全底线**：`/phone` 控制插件与 `android_gateway` 严格限定为 **`scope = "owner"`（仅管理员私聊可用）**，普通访客私聊与任何群聊完全不可见、不可调用。手机端内置**一键红按钮急停**与**6 项细粒度权限开关**（短信默认关闭），遇到支付/银行/密码/2FA/验证码界面自动暂停并截图交由主人亲自接管。

---

## Mode A：手机作为远程控制外设（Remote Peripheral）

### 第一步：在 GravBox 服务端启用 Android Gateway 与 `/phone` 插件

1. 确保依赖已安装（包含 `websockets>=12.0`）：
   ```bash
   pip install -r requirements.txt
   ```
2. 在 `config.json` 中启用 `android_gateway`（默认仅监听 `127.0.0.1:8766` 与本机 RPC `127.0.0.1:8767`，**绝不裸奔公网**）：
   ```json
   "android_gateway": {
     "enabled": true,
     "host": "127.0.0.1",
     "port": 8766,
     "rpc_port": 8767,
     "public_ws_url": "wss://your-domain.example.com/gravbox-phone/ws",
     "data_dir": ""
   }
   ```
3. 通过 Nginx / Caddy TLS 反向代理将 `/gravbox-phone/ws` 转发到 `http://127.0.0.1:8766/ws`（或通过 Tailscale / WireGuard 私有组网直连）。
4. 启用管理员专属手机控制插件并重启服务：
   ```bash
   cp plugins/android.example.py plugins/android.py
   chmod 0600 plugins/android.py
   sudo systemctl restart feishu-agy.service
   ```
5. 在飞书**管理员私聊**发送：
   ```text
   /phone pair 我的手机
   ```
   系统会生成一次性 8 位配对码（形如 `GB-XXXX-XXXX`，5 分钟内有效，连续输错 5 次自动作废并限流）。

### 第二步：选择手机端客户端（二选一）

#### 方案 A1：原生 Android APK（推荐，无需 Termux 与 ADB）

- 项目源码位于 `mobile-app/`（Kotlin + Jetpack Compose Material 3），使用 Android 官方 `AccessibilityService`（无障碍服务）与 `NotificationListenerService`（通知监听），无需 Root、无需 ADB。
- 可直接从仓库 **GitHub Actions → `Build Android APK`** 下载构建产物 `gravbox-mobile-debug-apk` 安装，或在本地执行 `cd mobile-app && gradle :app:assembleDebug`。
- 打开 **GravBox Mobile** App：
  1. 在「仪表盘」输入服务器 `wss://.../ws` 地址与刚才的 `GB-XXXX-XXXX` 配对码，点击配对。
  2. 点击快捷入口开启无障碍服务（屏幕读取与模拟点击）与通知监听（可选）。
  3. 随时可点击顶部醒目的**红色一键急停**暂停所有远程指令，或在「权限控制」与「操作审计」页逐项开关并审查每一步动作。

#### 方案 A2：Termux + 本地 PWA 控制台

如果你已在手机安装 Termux，可直接运行内置的移动 Web 控制台：

```bash
python3 -m gravbox.mobile_node --host 127.0.0.1 --port 8765
```

然后在手机浏览器访问 `http://127.0.0.1:8765`（可点击浏览器菜单「添加到主屏幕」作为类原生 PWA 使用），填入服务器 `wss://.../ws` 与配对码完成绑定。若需通过 Termux 执行截屏与点击，请配合下文的「本机无线 ADB 配对」。

---

## Mode B：手机作为 Termux 本地 GravBox 服务端（Local Server）

### 1. 安装 Termux（仅需 1 个应用，无需 Termux:API）

> **重要**：Mode B 仅需从 **GitHub Releases** 或 **F-Droid** 安装 **Termux**，切勿使用 Google Play 上的过旧版本。**无需安装 `Termux:API`**——GravBox Android 原生 App（`mobile-app/`）已内置全部设备外设能力（电量 `BatteryManager`、剪贴板与中文输入 `ACTION_SET_TEXT`/`ClipboardManager`、通知监听 `NotificationListenerService`、截屏 `MediaProjection`、无障碍 UI 自动化 `AccessibilityService` 以及可选短信/相机/定位）。

### 2. 一键安装 GravBox 与本地 CLI Agent

在 Termux 终端中拉取仓库并执行一键脚本：

```bash
pkg update -y && pkg install -y git
git clone https://github.com/FYou87/GravBox.git ~/GravBox
cd ~/GravBox
bash scripts/install_termux.sh
```

安装脚本会自动完成以下工作：
- 非交互式安装 `python`、`git`、`curl`、`openssl`、`clang`（用于构建 `lark-oapi` 依赖的 `pycryptodome` ARM64 扩展）、`android-tools`（ADB）。
- 自动在 `~/.termux/termux.properties` 写入 `allow-external-apps=true` 并执行 `termux-reload-settings`，支持原生 **GravBox Mobile APK**「服务端 / Server」页一键拉起本地节点。
- 引导安装 CLI Agent 引擎：
  - **推荐 `agy`（Google Antigravity CLI）**：Google 官方提供原生 Android ARM64 Bionic 可执行文件，直接执行 `curl -fsSL https://antigravity.google/cli/install.sh | bash` 即可零容器、零 proot 原生运行。
  - 也支持 `claude`、`codex`、`opencode`、`zcode`、`dsh`。
- 创建 Python 虚拟环境并安装 `requirements.txt`（若 `pypi.org` 较慢或超时，可设置 `PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple` 后重试）。
- 自动检测 Termux 环境，将 `sandbox_mode` 设为 `"local"`（无需 root、无需 `systemd-run`、无需 `agy-guest` 系统用户，工作区默认位于 `<BASE_DIR>/spaces`）。
- 生成一键启动脚本 `start_termux.sh`（支持 `--with-pwa` 由 PWA 托管 `bot.py` 或 `--pwa-only` 仅启控制台）。

### 3. 完成账号授权并启动服务

```bash
# 示例：使用 Google Antigravity CLI 无浏览器授权
agy login --no-browser

# 启动 GravBox 服务端（自动申请 termux-wake-lock）
bash start_termux.sh

# 若需要同时启用手机端 PWA 控制台（Dual Mode，访问 http://127.0.0.1:8765）
bash start_termux.sh --with-pwa
```

> **提示**：Termux 下的 `sandbox_mode: "local"` 属于**个人设备单用户本地模式**（按目录隔离工作区并用清理后的环境变量运行子进程，但不具备 Linux Root 的内核命名空间硬隔离），推荐仅用于管理员个人使用或可信私聊场景。

---

## Android 12+ 后台保活与 Phantom Process Killer 设置

Android 12 及以上系统默认启用 **虚幻进程杀手（Phantom Process Killer）**，当 Termux 及其拉起的 CLI Agent 子进程总数超过阈值（通常 32 个）时会被系统以 `signal 9` 强制杀掉。请按以下清单配置：

1. **电池优化**：在系统设置中将 **Termux**（以及 GravBox Mobile App）的电池策略设为 **「无限制（Unrestricted）」**，并在多任务卡片中下拉锁定 Termux。
2. **Wake Lock**：使用 `bash start_termux.sh` 会自动调用 `termux-wake-lock`（也可在 Termux 通知栏点击 **Acquire wakelock**）。
3. **关闭子进程限制（二选一）**：
   - **方法一（Android 12L / 13 / 14 / 15 推荐）**：进入手机 **设置 → 开发者选项**，打开 **「停用子进程限制（Disable child process restrictions）」**。
   - **方法二（ADB 命令一次生效）**：
     ```bash
     adb shell "/system/bin/device_config set_sync_disabled_for_tests persistent; /system/bin/device_config put activity_manager max_phantom_processes 2147483647"
     ```

---

## 零电脑无线 ADB 本机配对（Wireless ADB Pairing）

当你在 Termux 中使用 `LocalAndroidDriver`（Mode B 本机 `/phone` 自动化或 Termux Mode A 外设节点）进行截屏、读取 UI 树、模拟点击与中文输入时，可在 **Android 11+** 手机上不连电脑完成本机回环 ADB 配对：

1. 手机开启 **开发者选项 → 无线调试（Wireless debugging）**（需连接 Wi-Fi）。
2. 将 **系统设置** 与 **Termux** 开启**分屏模式**（保证配对码窗口不关闭）。
3. 在「无线调试」中点击 **「使用配对码配对设备」**，记下 `IP 地址和端口`（如 `127.0.0.1:37123`）和 6 位配对码。
4. 在 Termux 中执行配对：
   ```bash
   adb pair 127.0.0.1:<配对端口>
   # 按提示输入 6 位配对码
   ```
5. 返回「无线调试」主界面，查看顶部的连接端口（注意与配对端口不同），执行连接并验证：
   ```bash
   adb connect 127.0.0.1:<连接端口>
   adb devices
   ```
   看到 `127.0.0.1:<连接端口>   device` 即表示就绪。之后 GravBox 即可通过 `tools/android_ctl.py` 安全调用本机截屏、UI 树解析与中文粘贴输入。

---

## 常见问题排查

- **找不到 `agy` / `claude` / `opencode` 命令**：确认 `echo "$PATH"` 包含 `$HOME/.local/bin` 与 `$PREFIX/bin`，或执行 `source ~/.bashrc`；GravBox 的 `state.resolve_cli_bin()` 也会自动按配置路径 → `~/.local/bin` → `$PREFIX/bin` → `PATH` 顺序定位二进制。
- **中文输入或电量/通知等设备外设能力**：推荐直接使用 **GravBox Mobile App**（原生实现电量 `BatteryManager`、中文输入 `ACTION_SET_TEXT`/`ClipboardManager`、通知监听、截屏、无障碍及可选短信/相机/定位，无需安装 `Termux:API`）。在无 App 的纯 Termux ADB 模式下，`android_driver.py` 会优先读取系统电量节点与 Android 12+ `adb shell cmd clipboard set` + `KEYCODE_PASTE (279)` 通道。
- **MIUI / HyperOS 下 `pip install` 构建 `pycryptodome` 慢或超时**：`lark-oapi` 依赖的 `pycryptodome` 会在 ARM64 上通过 `clang` 编译原生 wheel；如直连 `pypi.org` 超时，可运行 `PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple bash scripts/install_termux.sh --skip-pkg --backend skip`。
- **Linux 生产服务器升级后是否受影响**：完全不受影响。在 Linux root 且存在 `/usr/bin/systemd-run` 的宿主机上，`sandbox_mode: "auto"` 会自动选择 `"systemd"` 内核沙箱，100% 兼容原有部署。
