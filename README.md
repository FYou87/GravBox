# GravBox

**反重力多用户内核沙箱盒子 · Multi-User Sandboxed Agent Gateway for Feishu (Lark)**

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-3776AB.svg)](https://www.python.org/)
[![Feishu WebSocket](https://img.shields.io/badge/Feishu-WebSocket%20Long%20Conn-00D6B9.svg)](https://open.feishu.cn/)

> **English Summary**: **GravBox** (*Anti*gravity + Kernel Sand*box*) is a modular, production-ready, zero-domain Feishu (Lark) WebSocket daemon for running [Google Antigravity CLI (`agy`)](https://antigravity.google) — with a pluggable **`gravbox/backends/`** engine abstraction (ready for `codex`, `dsh`, `claude`) and a drop-in **`plugins/`** system — across **multi-user private chats and shared group chats**. Every guest user and group runs inside its own **Linux kernel-level `systemd-run` namespace/cgroup sandbox**, complete with **per-session independent `/model` switching**, **two-layer async background subagents (`/task` & `[[SUBAGENT:...]]`)**, **rich media/file exchange with anti-exfiltration guards**, and **read/done reaction lifecycle (`Typing → DONE`)**.

---

## 核心特性

- **零域名 / 零公网 Webhook**：基于飞书官方 `lark-oapi` WebSocket 长连接，内网或无备案服务器均可 24/7 稳定运行。
- **模块化包架构（`gravbox/`）**：清晰拆分状态、飞书 I/O、媒体校验、工作区路由、Linux 沙箱、后端抽象层、插件管理器、模型管理、子 Agent 与指令路由，告别单文件维护负担。
- **可插拔 CLI Agent 后端层（`gravbox/backends/`）**：内置 Google Antigravity (`agy`) 与 **OpenCode (`opencode`)** 两大后端，通过 `AgentBackend` 基类统一复用同一套 `systemd-run` 内核沙箱、并发限流、孤儿回收与后台子 Agent 机制，在 `config.json` 中切 `"backend": "agy" | "opencode"` 即可无缝切换；后续扩展 `codex` / `dsh` / `claude` 仅需实现单文件适配器。
- **即插即用插件系统（`plugins/`）**：将自定义 `*.py` 放入 `plugins/` 即可自动发现加载，支持斜杠指令、`on_before_prompt` / `on_after_reply` 中间件 Hook、`scope="owner"`（默认强 RBAC 隔离）与 `scope="all"`（全员/群聊可用）作用域，以及 `/plugins` 实时状态查询与 `config.json` 按名开关。
- **三路路由 + 自动纳管 + 双向跨群记忆桥接（`memory_bridge.py`）**：
  - **管理员私聊（Owner `p2p`）**：运行在 `BASE_DIR`，享有个人记忆、管理员指令与 Owner 级插件；管理员私密 `MEMORY.md` **永不进群**，仅可通过 `/profile`（`PROFILE.md`）选择性共享公开画像到群聊。
  - **普通用户私聊（Guest `p2p`）**：新用户首次私聊自动分配物理隔离空间 `<SPACES_DIR>/users/<open_id>/`（独立 `GEMINI.md` / `AGENTS.md`、`MEMORY.md`、附件与会话上下文）；私聊之间 100% 物理隔离。
  - **群聊（Group）**：按群分配隔离空间 `<SPACES_DIR>/groups/<chat_id>/`，群内共享公共上下文并自动注入发言人身份与**宿主机只读提取的当前发言人个人背景**（访客默认带入个人 `MEMORY.md`，可发 `/sharememory off` 关闭或用 `/profile` 单独指定公开画像）；同时，**你参与过的群聊公共记忆会自动只读同步回你的私聊**，实现“群聊是公共空间、私聊严格隔离”的自然多用户体验，且**即使管理员在群内发言也强制降权至低权限沙箱**。
- **Linux 内核级沙箱隔离（Fail-Closed）**：
  - 每次访客/群聊调用均通过 `systemd-run` 以无 sudo、`/usr/sbin/nologin` 的低权限用户 `agy-guest` 启动瞬时 unit。
  - `ProtectSystem=strict` + `PrivateTmp=yes` + `NoNewPrivileges=yes` + `CapabilityBoundingSet=` + `InaccessiblePaths` 隐藏宿主机敏感目录。
  - `TemporaryFileSystem=<SPACES_DIR>:ro` 叠加仅针对当前会话的 `BindPaths=<own_workspace>`，从内核挂载命名空间彻底消除兄弟用户目录可见性（含运行期并发新建目录竞态）。
  - `MemoryMax` / `CPUQuota` / `TasksMax` / `RuntimeMaxSec` 资源硬限，超时、取消或服务退出时自动回收瞬时 systemd unit，杜绝孤儿进程。
- **全员独立 `/model` 切换**：支持按编号、模型 ID 或关键词随时切换后端模型，按会话独立持久化（私聊与群聊互不影响，零上下文丢失）。
- **双层后台长任务子 Agent**：
  - 外层异步派发：用户发 `/task <长任务>`（别名 `/bg`）或 AI 主动输出 `[[SUBAGENT:...]]` 标记，后台独立线程执行（最长 15 分钟、单会话上限 2、全局并发限流、无锁 `/tasks` 与 `/cancel <ID>`），绝不阻塞主聊天。
  - 内层并发拆解：内置提示词模板引导重任务内部调用 `invoke_subagent` 拆分多模块。
- **完整的飞书富交互体验**：
  - 收到消息立刻加已读/处理中表情反应（`Typing → OnIt → Get → OK` 自动降级探测），完成后撤回并换上 `DONE`。
  - 支持接收文字、图片、富文本混排（含内置表情 `emotion` 标签与 `@成员` 占位符还原）、文件（≤20MB），以及贴纸友好提示。
  - 支持 AI 回传图片（`[[IMAGE:...]]`）与各类成品文件（`[[FILE:...]]`，含 `.html .pdf .zip .docx .xlsx .pptx .py .js` 等），并附带严格防越权外泄校验（规范路径、禁止符号链接、校验文件属主 UID 仅限当前工作区）。

---

## 目录结构

```text
GravBox/
├── bot.py                        # 兼容入口（支持 python bot.py 或 python -m gravbox）
├── gravbox/
│   ├── __init__.py               # 版本号
│   ├── __main__.py               # python -m gravbox 入口
│   ├── state.py                  # 配置、路径、锁、数据结构、原子 JSON 持久化
│   ├── feishu_io.py              # 飞书 API、卡片/图片/文件收发、反应与群 @ 解析
│   ├── media.py                  # 出站 [[IMAGE]]/[[FILE]] 防越权校验与入站附件管理
│   ├── workspace.py              # 三路身份路由、ACL 记账、隔离工作区初始化
│   ├── memory_bridge.py          # 双向跨群只读记忆桥接（私聊→群聊 / 公共群→私聊）
│   ├── sandbox.py                # 后端无关的 Linux systemd-run 内核沙箱封装
│   ├── backends/                 # 可插拔 CLI Agent 引擎层
│   │   ├── base.py               # AgentBackend 抽象基类（复用沙箱与限流）
│   │   ├── agy.py                # Google Antigravity CLI (agy) 实现
│   │   ├── opencode.py           # OpenCode CLI (opencode) 实现
│   │   └── registry.py           # 后端注册表（按 config.json "backend" 切换）
│   ├── plugins/                  # 即插即用插件框架
│   │   ├── base.py               # GravBoxPlugin 基类与 PluginAPI
│   │   └── manager.py            # 自动发现、RBAC 作用域校验与 Hook 调度
│   ├── models.py                 # 模型目录缓存与会话级模型持久化
│   ├── subagents.py              # 后台异步子 Agent 调度与中止
│   ├── commands.py               # 内置斜杠指令、管理员指令（含 /plugins）与插件路由
│   └── app.py                    # 消息管线、Hook 编排与 WebSocket 主循环
├── plugins/
│   ├── README.md                 # 插件开发与权限指南
│   └── sysinfo.example.py        # 示例插件（复制为 sysinfo.py 即启用）
├── scripts/setup_guest.sh        # 一键初始化 agy-guest 与目录权限
├── deploy/feishu-agy.service     # systemd 服务模板
├── templates/                    # Owner GEMINI.md / MEMORY.md 示例模板
└── tests/                        # 自动化安全、插件与后端单元测试
```

---

## 架构总览

```mermaid
flowchart TD
    U["飞书用户 / 群聊消息"] --> WS["lark-oapi WebSocket (gravbox/app.py)"]
    WS --> RX["入队前即时加 Typing 反应 + 去重"]
    RX --> RT{"三路身份路由 (workspace.py)"}

    RT -->|"管理员私聊 (Owner p2p)"| OWN["Owner 工作区 (BASE_DIR)<br/>完整记忆 + 管理指令 + Owner/All 插件"]
    RT -->|"普通用户私聊 (Guest p2p)"| GP["隔离工作区 users/open_id/<br/>0700 agy-guest + All 插件"]
    RT -->|"任意群聊 (含管理员发言)"| GR["群共享隔离区 groups/chat_id/<br/>注入发送者身份 · 强制降权"]

    GP --> SB["systemd-run 内核沙箱 (sandbox.py)<br/>ProtectSystem=strict · TmpFS+BindPaths<br/>InaccessiblePaths · cgroup 限额"]
    GR --> SB
    SB --> BK_G["AgentBackend (gravbox/backends/)<br/>agy / future codex, dsh, claude"]
    OWN --> BK_O["AgentBackend (Owner Mode)"]

    BK_G --> OUT["Plugin after_reply Hook · [[SUBAGENT]] / [[IMAGE]] / [[FILE]]<br/>防越权校验 + 撤回 Typing + 盖 DONE"]
    BK_O --> OUT
    OUT --> FEISHU["飞书卡片 / 图片 / 文件回复"]
```

---

## 快速部署（Linux + systemd，约 5 分钟）

### 1. 创建飞书应用并开通权限

在 [飞书开放平台](https://open.feishu.cn/app) 新建企业自建应用，启用**机器人**能力：

1. **事件订阅**：选择 **「使用长连接接收事件」**，添加事件：
   - `im.message.receive_v1`（接收消息）
   - `im.message.message_read_v1`（可选，静默忽略已读回执）
2. **权限管理**（按需勾选并发布版本）：
   - `im:message` / `im:message:send_as_bot` / `im:message.p2p_msg:readonly` / `im:message.group_at_msg:readonly`
   - `im:resource`（收发图片与文件附件）
   - `im:message.reactions:write_only`（可选，启用已读 `Typing → DONE` 反应）
   - `contact:user.base:readonly`（可选，群聊自动解析成员昵称；未开通时自动降级，可用 `/alias` 手动备注）
   - `bot:basic:readonly`（用于自动获取机器人自身 `open_id`，精准区分群内 `@机器人` 与 `@群友`）

### 2. 安装代码与 Python 依赖

```bash
git clone https://github.com/FYou87/GravBox.git /opt/feishu-agy
cd /opt/feishu-agy
python3 -m venv venv
./venv/bin/pip install -r requirements.txt
```

### 3. 初始化低权限沙箱用户与目录权限

确保宿主机已安装并登录 Antigravity CLI（`agy`），然后执行一键初始化脚本：

```bash
sudo bash scripts/setup_guest.sh
```

脚本会自动完成：
- 创建无登录权限、无 sudo 的 `agy-guest` 系统账号；
- 锁定 `/opt/feishu-agy` 为 `0700 root:root`；
- 创建 `/opt/feishu-agy-spaces/{users,groups}`（`0711`）；
- 安装 `/usr/local/bin/agy`（`0755 root:root`）。

随后为 `agy-guest` 完成一次性登录授权：

```bash
su -s /bin/bash - agy-guest -c '/usr/local/bin/agy login --no-browser'
```

### 4. 配置凭据与 Owner 身份

```bash
cp config.example.json config.json
chmod 0600 config.json
# 编辑 config.json，填入 app_id、app_secret；owner_open_ids 可填入你的 open_id，留空 [] 则自动绑定首位私聊用户为管理员
```

*(也可选择不写文件，改由 `.env` 或 systemd `EnvironmentFile` 注入 `FEISHU_APP_ID` / `FEISHU_APP_SECRET` / `FEISHU_OWNER_OPEN_IDS` / `GRAVBOX_BACKEND`。)*

可选：初始化管理员工作区提示词与长期记忆模板：

```bash
cp templates/GEMINI.owner.example.md GEMINI.md
cp templates/MEMORY.owner.example.md MEMORY.md
chmod 0600 GEMINI.md MEMORY.md
```

### 5. 启动 systemd 服务

```bash
sudo cp deploy/feishu-agy.service /etc/systemd/system/feishu-agy.service
sudo systemctl daemon-reload
sudo systemctl enable --now feishu-agy.service
sudo systemctl status feishu-agy.service
```

---

## 插件系统（Drop-In Plugins）

无需修改核心源码，直接把自定义插件放入 `plugins/` 目录即可自动加载（详见 [plugins/README.md](plugins/README.md)）：

```bash
cp plugins/sysinfo.example.py plugins/sysinfo.py
sudo systemctl restart feishu-agy.service
```

随后在管理员私聊发送 `/plugins` 即可查看已加载插件列表、作用域与指令映射。

插件支持的能力：
- **自定义斜杠指令**：声明 `commands` 与可选 `lock_free_commands`（不阻塞当前对话锁），核心内置指令受保留保护不可被劫持。
- **双作用域 RBAC 隔离**：
  - `scope = "owner"`（默认，Fail-Closed）：仅管理员私聊可用，访客与群聊完全不可见，尝试调用统一返回 `未知指令`。
  - `scope = "all"`：全员私聊与群聊可用（群内支持免 `@` 直呼），自动追加到对应 `/help`。
- **对话中间件 Hook**：实现 `on_before_prompt(ctx, prompt, api)` 与 `on_after_reply(ctx, reply, api)` 可在请求前后自动注入上下文或格式化输出，同样严格遵守 `scope` 隔离边界。
- **零侵入配置开关**：在 `config.json` 中通过 `plugins.disabled` 停用任意插件，通过 `plugins.config.<plugin_name>` 注入插件专属参数；同时向后兼容 v1.0 的 `custom_commands.py`。

---

## 扩展新的 CLI Agent 后端

在 `gravbox/backends/` 下继承 `AgentBackend` 并通过 `register_backend(...)` 注册，即可接入任意本地 CLI Agent（如 OpenAI `codex`、DeepSeek `dsh`、Claude Code `claude`）：

- 只需实现 `build_owner_cmd`、`build_guest_inner_cmd`、`parse_output`（及可选的 `list_models` / `check_guest_auth`）；
- `systemd-run` 内核挂载隔离、cgroup 限额、并发信号量、超时孤儿清理与后台异步子 Agent 调度全部自动继承；
- 在 `config.json` 设置 `"backend": "<name>"` 或环境变量 `GRAVBOX_BACKEND=<name>` 即可切换。

---

## 内置斜杠指令

### 全员可用（私聊与群聊均可直接发送）

| 指令 | 说明 |
| :--- | :--- |
| `/model [编号\|模型ID\|关键词\|default]`（别名 `/models`） | 查看模型列表或为当前会话独立切换模型（私聊与群聊互不干扰） |
| `/sharememory [on\|off]` | 控制在群里发言时是否只读带入个人记忆（访客默认开启，管理员仅带入 `PROFILE.md`） |
| `/profile [内容\|clear]` | 在私聊中查看、设置或清空你的跨群公开画像（`PROFILE.md`） |
| `/task <任务内容>`（别名 `/bg`） | 派发后台异步子 Agent 执行长任务，不阻塞主聊天 |
| `/tasks` | 查看当前会话后台任务进度（无锁即时响应） |
| `/cancel <任务ID>` | 立即中止指定运行中的后台任务并清理其 systemd unit |
| `/new`（别名 `/reset`） | 清空当前对话上下文，开启全新会话 |
| `/help` | 查看当前角色对应的使用说明（含当前可见插件说明） |

### 仅管理员私聊可用（Owner `p2p` RBAC 保护）

| 指令 | 说明 |
| :--- | :--- |
| `/status` | 查看在线时长、当前后端引擎、插件数、会话统计、沙箱账号登录态与关联服务状态 |
| `/plugins` | 查看已加载插件、版本、作用域、绑定指令及加载错误 |
| `/users` | 查看已登记的访客用户、群聊列表与各自当前模型 |
| `/alias <ID后几位> <昵称>` | 为指定用户设置群聊与后台显示昵称 |
| `/setmodel <ID后几位> <模型\|default>` | 远程为指定用户或群聊切换默认模型 |
| `/block <ID后几位>` / `/unblock <ID后几位>` | 封禁或解封访客（禁止自封管理员） |
| `/blockgroup <群ID后几位>` / `/unblockgroup <群ID后几位>` | 封禁或解封指定群聊 |
| `/resetuser <唯一ID片段>` | 精确清空指定用户或群聊的会话上下文（防误清全站） |
| `/tasks all` | 查看全站所有会话的后台任务状态 |

---

## 安全模型说明与注意事项

| 防护层 | 实现机制 |
| :--- | :--- |
| 角色隔离 | Owner `p2p` / Guest `p2p` / Group 三路路由；**群聊无条件降权至 `agy-guest`** |
| 插件隔离 | 插件默认 `scope="owner"`（Fail-Closed）；核心内置指令禁止覆盖；Hook 按 `scope` 隔离且异常自愈不崩主流程 |
| 文件系统隔离 | `ProtectSystem=strict` + `InaccessiblePaths` + `TemporaryFileSystem=<SPACES_DIR>:ro` 仅挂载当前会话目录 |
| 媒体外泄防护 | 访客/群聊 `[[IMAGE]]` / `[[FILE]]` 强制 `resolve(strict=True)`、`is_relative_to(own_ws)`、禁止 symlink、校验文件 `st_uid == agy-guest` |
| 资源与生命周期 | `MemoryMax`、`CPUQuota`、`TasksMax`、`RuntimeMaxSec` + 超时/中止/退出时 `systemctl stop` 清理瞬时 unit |

> **共享 CLI 账号说明**：默认部署中，所有访客与群聊共用 `agy-guest` 的 CLI 凭据与会话存储（`/home/agy-guest/.gemini/`），非常适合内部团队或同事共用；如果你计划面向完全不可信的公网陌生人开放，建议进一步改为独立访客账号或每用户独立 Linux UID。

---

## 运行自动化测试

仓库内置完整的自动化单元测试（覆盖三路路由、群聊强制降权、RBAC 拦截、符号链接/路径穿越防外泄、`systemd-run` 参数断言、表情反应降级、多会话 `/model` 隔离、后台子 Agent 并发与无锁取消、插件自动发现/禁用/作用域隔离/中间件 Hook 及后端注册切换）：

```bash
./venv/bin/python -m unittest discover -s tests -v
```

---

## Roadmap（演进计划）

- [x] **v1.0**：飞书 WebSocket 底座 + Antigravity CLI (`agy`) + 三路身份路由 + Linux `systemd-run` 内核级沙箱 + 全员 `/model` + 双层异步子 Agent + 18 项安全单测
- [x] **v1.1**：模块化包重构（`gravbox/`）+ 可插拔 `backends/` 抽象层（`agy` + `opencode`）+ Drop-In `plugins/` 插件系统（含作用域 RBAC、Hook 中间件、`/plugins` 管理指令）
- [x] **v1.2**：双向跨群只读记忆桥接（`memory_bridge.py`：发言人记忆带入群聊 + 公共群记忆反哺群成员私聊 + 管理员 `MEMORY.md` 防泄密硬隔离 + `/sharememory` & `/profile`）
- [ ] **v1.5（官方多 Agent 适配器）**：内置 OpenAI `codex`、DeepSeek `dsh`、Claude Code `claude` 后端适配器与 `systemd` 多实例模板服务
- [ ] **v2.0（多机器人同群协作总线 · Group Bus）**：引入轻量本地群总线（SQLite 共享群时间线 + Unix Socket 内部接棒路由 + `MAX_HOPS` 死循环熔断 + `/stop` 急停 + 群共享沙箱工作区），支持把 GPT / DeepSeek / Antigravity 多个机器人拉进同一个飞书群直接接力协作

---

## License

[MIT License](LICENSE)
