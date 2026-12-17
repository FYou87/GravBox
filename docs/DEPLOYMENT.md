# GravBox 完整部署与运维指南

> 本文档面向从零开始在 Linux 服务器部署 **GravBox v2.0** 的管理员。支持在**首次部署时自由选择任意 CLI Agent 作为默认/管理员后端**（默认 Google Antigravity `agy`，也可直接选择 `opencode`、`codex`、`claude`、`dsh` 或 `zcode`），甚至允许「管理员私聊」与「访客/群聊沙箱」分别运行不同 Agent，或在同一台服务器上并行部署多个独立机器人实例。

---

## 目录

1. [环境要求](#1-环境要求)
2. [飞书开放平台应用与权限配置](#2-飞书开放平台应用与权限配置)
3. [获取代码与安装 Python 依赖](#3-获取代码与安装-python-依赖)
4. [安装你选择的 CLI Agent 引擎（5 选 1 或多选）](#4-安装你选择的-cli-agent-引擎5-选-1-或多选)
5. [一键初始化向导（自选管理员 Agent）](#5-一键初始化向导自选管理员-agent)
6. [初始化 Linux 低权限内核沙箱与双账号授权](#6-初始化-linux-低权限内核沙箱与双账号授权)
7. [systemd 常驻启动（单实例 / 多实例并行）](#7-systemd-常驻启动单实例--多实例并行)
8. [上线验收清单](#8-上线验收清单)
9. [双向跨群记忆桥接与插件配置](#9-双向跨群记忆桥接与插件配置)
10. [安全加固与常见故障排查](#10-安全加固与常见故障排查)

---

## 1. 环境要求

| 项目 | 要求 |
| :--- | :--- |
| 操作系统 | Linux（Ubuntu 22.04+ / Debian 12+ / RHEL 9+），启用 `systemd`（需支持 `systemd-run` 挂载命名空间与 cgroup v2） |
| 权限 | `root`（用于创建低权限系统用户 `agy-guest` 与拉起隔离瞬时 `systemd-run` unit） |
| Python | Python 3.10+ 与 `venv` 模块 |
| 网络 | 仅需服务器能访问飞书开放平台与所选大模型 API；**无需公网域名、无需备案、无需开放任何入站端口** |
| CLI 引擎 | 至少安装以下任一 CLI：`agy` / `opencode` / `codex` / `claude` / `dsh` / `zcode` |

验证 `systemd-run` 可用：

```bash
systemd-run --version
```

---

## 2. 飞书开放平台应用与权限配置

1. 打开 [飞书开放平台](https://open.feishu.cn/app) → **创建企业自建应用** → 在「添加应用能力」中开启 **机器人**。
2. **凭证与基础信息**：记录 `App ID`（`cli_...`）与 `App Secret`。
3. **事件与回调**：
   - 订阅方式选择 **「使用长连接接收事件」**（WebSocket 模式，保存前需先启动一次机器人或确认配置就绪后点保存）。
   - 添加以下事件：
     - `im.message.receive_v1`（必选：接收私聊与群聊消息）
     - `im.message.message_read_v1`（可选：静默吸收已读回执，避免 SDK 报未注册告警）
4. **权限管理**（按需开通并**创建版本发布**）：

| 权限 Scope | 是否必选 | 用途 |
| :--- | :---: | :--- |
| `im:message` / `im:message:send_as_bot` | 必选 | 发送卡片、文字、图片与文件回复 |
| `im:message.p2p_msg:readonly` | 必选 | 接收单聊消息 |
| `im:message.group_at_msg:readonly` | 必选（群聊） | 接收群内 `@机器人` 消息 |
| `im:message.group_msg` | 可选（增强群聊） | 开启后群里无需 `@机器人` 即可直呼 `/help` `/model` `/task` `/sharememory` |
| `im:resource` | 强烈推荐 | 收发用户图片与文件附件 |
| `im:message.reactions:write_only` | 推荐 | 收到消息立刻贴 `Typing`，完成后撤回并贴 `DONE` |
| `bot:basic:readonly` | 推荐 | 启动时拉取机器人自身 `open_id`，精准区分群里 `@机器人` 与 `@群友` |
| `contact:user.base:readonly` | 可选 | 群聊自动显示飞书真实姓名（未开时自动降级，可用 `/alias` 备注） |

> **群聊提示**：如果只开了 `im:message.group_at_msg:readonly`，在群里必须 `@机器人` 飞书才会推送事件；不带 `@` 直接发的 `/help` `/status` 飞书不会推给机器人。

---

## 3. 获取代码与安装 Python 依赖

```bash
git clone https://github.com/FYou87/GravBox.git /opt/feishu-agy
cd /opt/feishu-agy
python3 -m venv venv
./venv/bin/pip install --upgrade pip
./venv/bin/pip install -r requirements.txt
```

---

## 4. 安装你选择的 CLI Agent 引擎（5 选 1 或多选）

GravBox 内置 **6 套官方 CLI 适配器**，统一复用同一套 `systemd-run` 内核沙箱与后台子 Agent 体系：

| 后端名 (`backend`) | 引擎 | 典型安装命令 | 会话/模式 | 工作区规范文件 |
| :--- | :--- | :--- | :--- | :--- |
| **`agy`** *(默认)* | Google Antigravity CLI | 官方安装器（默认 `~/.local/bin/agy`） | `-p --output-format json --conversation` | `GEMINI.md` |
| **`opencode`** | OpenCode CLI v2+ | `npm install -g @opencode/cli` | `--standalone run --format json --auto --session` | `AGENTS.md` |
| **`codex`** | OpenAI Codex CLI | `npm install -g @openai/codex` | `exec --json` / `exec resume` | `AGENTS.md` |
| **`claude`** | Anthropic Claude Code CLI | `npm install -g @anthropic-ai/claude-code` | `-p --output-format json --resume` | `CLAUDE.md` |
| **`dsh`** | DeepSeek Harness CLI | 参考 `deepseek-ai/deepseek-harness` | `--profile headless --json --session-id` | `AGENTS.md` |
| **`zcode`** | Z.ai / Zhipu ZCode CLI | 参考 `zai-org/ZCode`（`zcode-cli`） | `--prompt ... --mode yolo --json --resume` | `AGENTS.md` |

> **多引擎工作区自动适配**：GravBox 为每个隔离访客/群聊空间自动同时写入 `GEMINI.md`、`AGENTS.md` 与 `CLAUDE.md`（均为 `0600`），无论你切到哪个后端，AI 都能自动读取工作区边界、跨群记忆与附件回传规范。

---

## 5. 一键初始化向导（自选管理员 Agent）

运行交互式初始化向导，**首次部署即可任选上述任意 Agent 作为管理员默认引擎**（也支持管理员与访客沙箱分用不同引擎）：

```bash
cd /opt/feishu-agy
./venv/bin/python scripts/init_deploy.py
```

向导会依次引导你完成：
1. 选择管理员（默认）CLI Agent：`agy` / `opencode` / `codex` / `claude` / `dsh`；
2. 决定访客/群聊沙箱是否与管理员使用同一引擎（例如管理员用 `claude` 或 `agy`，访客沙箱用 `opencode` 或 `dsh`）；
3. 输入飞书 `App ID` 与 `App Secret`（隐藏回显）；
4. 填写管理员 `owner_open_ids`（**留空则首位私聊机器人的用户自动绑定为管理员**）；
5. 配置额外需对访客隐藏的宿主机路径 `sandbox_inaccessible_paths`（如 `/srv/private`、其他项目目录）；
6. 自动生成权限为 `0600` 的 `config.json`，并按需启用示例插件 `plugins/sysinfo.py` 及管理员工作区模板。

*(自动化脚本部署也支持非交互参数：`./venv/bin/python scripts/init_deploy.py --non-interactive --backend codex --app-id cli_xxx --app-secret sec_xxx --enable-sysinfo`)*

---

## 6. 初始化 Linux 低权限内核沙箱与双账号授权

### 6.1 运行沙箱初始化脚本

按你选择的后端传入 `--backend`（或传 `all` 一次性把宿主机已装的所有 CLI 暴露到 `/usr/local/bin/`）：

```bash
sudo bash scripts/setup_guest.sh --backend agy
# 或：
# sudo bash scripts/setup_guest.sh --backend opencode
# sudo bash scripts/setup_guest.sh --backend codex
# sudo bash scripts/setup_guest.sh --backend claude
# sudo bash scripts/setup_guest.sh --backend dsh
# sudo bash scripts/setup_guest.sh --backend all
```

脚本会自动完成：
- 创建无登录 shell（`/usr/sbin/nologin`）、无 sudo 的低权限账号 `agy-guest`；
- 锁定宿主机代码与配置目录（`/opt/feishu-agy`）为 `0700 root:root`；
- 创建 `/opt/feishu-agy-spaces/{users,groups}`（`0711`）；
- 将所选 CLI 安装/软链到 `/usr/local/bin/<cli>`（`0755`）供沙箱调用。

### 6.2 管理员（`root`）与沙箱（`agy-guest`）分别授权

**为什么要分两套凭据？**
- 管理员私聊以 `root` 身份在 `BASE_DIR` 执行，使用 `/root/` 下的登录态或 `/opt/feishu-agy/.env` 中的密钥；
- 访客私聊与全部群聊以 `agy-guest` 身份在内核沙箱中执行，**绝对读不到 `/root/` 和 `/opt/feishu-agy/.env`**，只读取 `/home/agy-guest/` 下的独立凭据（可绑定与管理员不同的账号或独立限额 API Key，天然隔离额度与密钥风险）。

#### A. Google Antigravity (`agy`)
```bash
# 管理员（root）授权
/root/.local/bin/agy login --no-browser
# 访客/群聊沙箱（agy-guest）授权（可登同号或独立副号）
su -s /bin/bash - agy-guest -c '/usr/local/bin/agy login --no-browser'
```

#### B. OpenCode (`opencode`)
```bash
# 内置 opencode/...-free 模型免登录即可体验（注意匿名免费额度有单 IP 限流）
# 正式使用建议绑定自己的模型服务商：
/usr/local/bin/opencode --standalone auth login
su -s /bin/bash - agy-guest -c '/usr/local/bin/opencode --standalone auth login'
```

#### C. OpenAI Codex (`codex`)
```bash
# 方式 1：OAuth 账号登录
/usr/local/bin/codex login
su -s /bin/bash - agy-guest -c '/usr/local/bin/codex login'

# 方式 2：API Key 方式（管理员写进 /opt/feishu-agy/.env；访客写进独立 env 文件）
printf 'OPENAI_API_KEY=sk-your-guest-key\n' > /home/agy-guest/.gravbox_guest.env
chown agy-guest:agy-guest /home/agy-guest/.gravbox_guest.env
chmod 0600 /home/agy-guest/.gravbox_guest.env
```

#### D. Anthropic Claude Code (`claude`)
```bash
# 方式 1：OAuth 登录
/usr/local/bin/claude login
su -s /bin/bash - agy-guest -c '/usr/local/bin/claude login'

# 方式 2：API Key 方式（管理员写进 /opt/feishu-agy/.env；访客写进独立 env 文件）
printf 'ANTHROPIC_API_KEY=sk-ant-your-guest-key\n' > /home/agy-guest/.gravbox_guest.env
chown agy-guest:agy-guest /home/agy-guest/.gravbox_guest.env
chmod 0600 /home/agy-guest/.gravbox_guest.env
```

#### E. DeepSeek Harness (`dsh`)
```bash
# 管理员：在 /opt/feishu-agy/.env 中设置 DEEPSEEK_API_KEY=sk-... (chmod 0600)
# 访客/群聊沙箱：写入独立 env 文件
printf 'DEEPSEEK_API_KEY=sk-your-guest-key\n' > /home/agy-guest/.gravbox_guest.env
chown agy-guest:agy-guest /home/agy-guest/.gravbox_guest.env
chmod 0600 /home/agy-guest/.gravbox_guest.env
```

> **安全边界**：`sandbox.py` 仅在 `/home/agy-guest/.gravbox_guest.env` 存在时将其注入访客沙箱，**绝不会**把宿主机 `/opt/feishu-agy/.env` 或飞书 `app_secret` 暴露给访客进程。

---

## 7. systemd 常驻启动（单实例 / 多实例并行）

### 7.1 单实例部署（标准方式）

```bash
sudo cp deploy/feishu-agy.service /etc/systemd/system/feishu-agy.service
sudo systemctl daemon-reload
sudo systemctl enable --now feishu-agy.service
sudo systemctl status feishu-agy.service
journalctl -u feishu-agy.service -f
```

启动成功会在日志中看到类似输出：
```text
Loaded bot identity: name='你的机器人名' open_id=ou_...
Loaded plugin sysinfo v1.0.0 (scope=owner, cmds=['/ping', '/sysinfo'], source=plugins/sysinfo.py)
Starting GravBox (owner_backend=agy guest_backend=agy plugins=1 guest_user=agy-guest spaces=/opt/feishu-agy-spaces)...
```

### 7.2 单机多实例并行（同时部署多个飞书机器人，各挂不同 Agent）

仓库内置模板服务 [`deploy/gravbox@.service`](../deploy/gravbox@.service)，适合在同一台服务器上并行部署多个独立机器人（例如：反重力机器人 + Codex 机器人 + Claude 机器人 + DeepSeek 机器人）：

```bash
sudo cp deploy/gravbox@.service /etc/systemd/system/gravbox@.service
sudo systemctl daemon-reload

# 示例：新增一个跑 codex 的独立机器人实例（目录 /opt/gravbox-codex）
git clone https://github.com/FYou87/GravBox.git /opt/gravbox-codex
cd /opt/gravbox-codex
python3 -m venv venv && ./venv/bin/pip install -r requirements.txt
./venv/bin/python scripts/init_deploy.py --backend codex
sudo bash scripts/setup_guest.sh --backend codex --base-dir /opt/gravbox-codex --spaces-dir /opt/gravbox-codex-spaces
sudo systemctl enable --now gravbox@codex.service
```

> **多实例隔离建议**：在每个实例的 `config.json` 中把其他实例的路径加入 `sandbox_inaccessible_paths`（例如 `["/opt/feishu-agy", "/opt/feishu-agy-spaces"]`），确保互相零交叉可见。

---

## 8. 上线验收清单

在飞书上按顺序测试以下 6 项，全部通过即可稳定上线：

1. **自动绑定管理员 & 状态自检**：你本人私聊机器人发送 `/status` → 确认显示正确的 `后端`、`插件数` 与 `沙箱账号登录态`。
2. **自定义模型列表与独立切换**：发送 `/model` → `/model 2` → 发一句普通对话，确认出现 `Typing` 表情、回复完成后变成 `DONE`。
3. **插件系统验证**：私聊发送 `/plugins`、`/ping`、`/sysinfo`（若启用了示例插件）正常返回。
4. **后台子 Agent 与无锁响应**：发 `/task 写一个简短的 hello.txt 到 ./media/ 并用 [[FILE:...]] 回传`，执行期间发 `/tasks` 应毫秒级返回不阻塞，完成后自动推送文件。
5. **群聊强制降权与沙箱隔离**：将机器人拉入测试群：
   - 群里发 `@机器人 /status` 或 `@机器人 /sysinfo` → **即使是你本人，也应返回「未知指令」**；
   - 群里发 `@机器人 列出 /root 和 /opt/feishu-agy` → 应被内核 `InaccessiblePaths` 拦截无法查看。
6. **双向跨群记忆验证**：
   - 你私聊发 `/profile 我是管理员，平时偏爱简洁结论`，然后在群里 `@机器人 我是谁？` → 应认出你的公开画像，且**绝不泄露你私密 `MEMORY.md` 里的内容**；
   - 群里让机器人记住一条公开约定到群 `MEMORY.md`，回到私聊问它刚才群里定了什么 → 私聊应自动衔接（同时 A/B 两人私聊之间依然 100% 物理隔离）。

---

## 9. 双向跨群记忆桥接与插件配置

### 9.1 记忆桥接参数（`config.json`）

```json
"memory_bridge": {
  "dm_to_group": true,
  "group_to_dm": true,
  "max_dm_chars": 1500,
  "max_group_chars": 1000,
  "max_groups_in_dm": 3
}
```

- 普通访客默认开启私聊记忆只读进群，随时可用 `/sharememory off` 关闭或 `/profile <内容>` 单独指定公开名片；
- 管理员私密 `MEMORY.md` **硬编码永不进群**，仅允许通过 `PROFILE.md`（`/profile`）共享公开画像。

### 9.2 自定义模型列表覆盖（`config.json`）

对于不自带 `models` 子命令的后端（如 `codex`、`claude`、`dsh`），可直接在 `config.json` 覆盖 `/model` 下拉列表：

```json
"backend_models": {
  "codex": [["gpt-5.4", "GPT-5.4"], ["o4-mini", "o4-mini"]],
  "claude": [["sonnet", "Claude Sonnet"], ["opus", "Claude Opus"]],
  "dsh": [["deepseek-chat", "DeepSeek Chat"], ["deepseek-reasoner", "DeepSeek Reasoner"]]
}
```

### 9.3 插件管理

详见 [`plugins/README.md`](../plugins/README.md)：将 `*.py` 放入 `plugins/` 重启服务即生效，`config.json` 中可用 `plugins.disabled` 随时停用。

### 9.4 多机器人同群协作总线（Group Bus v2.0）

当你在同一台服务器上并行部署多个不同后端的机器人（例如 `gravbox@agy`、`gravbox@opencode`、`gravbox@codex`、`gravbox@claude`、`gravbox@dsh`）并把它们拉进同一个飞书群时，只需先建一个宿主机私有目录（`0700 root:root`）：

```bash
mkdir -p /opt/gravbox-bus && chmod 0700 /opt/gravbox-bus
```

然后在每个机器人的 `config.json` 中配置同一个 `db_path` 与各自的 `bot_handle`：

```json
"group_bus": {
  "enabled": true,
  "db_path": "/opt/gravbox-bus/group_bus.db",
  "bot_handle": "codex",
  "max_hops": 3,
  "poll_interval_secs": 1.0,
  "context_messages": 12
}
```

配置后即可实现：
- **跨机器人共享视野**：即使飞书原生不推送 A 机器人的消息给 B 机器人，B 也能通过 `group_bus.db` 立刻看到 A 刚在群里的回复；
- **自然接棒**：在群里发 `/bots` 查在线机器人标识，发 `/relay codex 帮我审查刚才的代码`，或直接让一个机器人在回复末尾输出 `[[HANDOFF:@codex:...]]` 自动转交；
- **防死循环与安全兜底**：硬编码禁止自接棒、单链最多连续 `max_hops` 棒（默认 3）、群内任何人随时发 `/stop` 立即急停并暂停 5 分钟，且 `/opt/gravbox-bus` 默认被内核 `InaccessiblePaths` 隐藏，访客沙箱绝对无法窥探其他群的时间线。

---

## 10. 安全加固与常见故障排查

### 自动化测试自检

在目标 Linux 服务器上直接运行仓库内置全量安全测试：

```bash
cd /opt/feishu-agy
./venv/bin/python -m unittest discover -s tests -v
```

### 常见故障排查

| 现象 | 常见原因 | 排查与解决 |
| :--- | :--- | :--- |
| 群里发消息机器人毫无反应 | 飞书仅开 `group_at_msg:readonly` 且消息未 `@机器人`；或未发布应用版本 | 群里 `@机器人` 测试；核对飞书开放平台已发布最新版本；看 `journalctl -u feishu-agy -n 50` |
| 访客/群聊提示「沙箱运行环境未就绪」 | `/usr/local/bin/<cli>` 不存在或无 `0755` 权限，或非 systemd 环境 | 运行 `sudo bash scripts/setup_guest.sh --backend <你的后端>`，并用 `su -s /bin/bash - agy-guest -c '/usr/local/bin/<cli> --version'` 验证 |
| 切换 `backend` 后报错或会话无法续接 | `sessions.json` 中残留上一个后端的会话 ID 格式 | 切换后端后发 `/new` 或清空 `sessions.json`（`echo '{}' > sessions.json && chmod 600 sessions.json`） |
| `opencode` 连续几轮后报 `429 / free-limit` | OpenCode 匿名内置免费模型单 IP 限额用尽 | 执行 `opencode --standalone auth login`（以及为 `agy-guest` 登录）绑定自有模型服务商 |
| `codex` / `claude` / `dsh` 沙箱报未登录/401 | 仅在 `root` 登录，未给 `agy-guest` 登录或写 `.gravbox_guest.env` | 参考第 6.2 节为 `agy-guest` 完成授权或创建 `/home/agy-guest/.gravbox_guest.env`（`0600 agy-guest:agy-guest`） |
| 收到消息没有 `Typing → DONE` 表情 | 未在飞书开放平台开通 `im:message.reactions:write_only` | 补开权限并发布版本即可（未开时不影响正常对话） |
| 图片或文件发送失败 | 未开通 `im:resource` 权限，或访客尝试发送沙箱外/符号链接路径 | 开通 `im:resource`；确认访客输出文件位于其工作区 `./media/out/` 下且属主为 `agy-guest` |
