# GravBox

**反重力多用户内核沙箱盒子 · Multi-User Sandboxed Antigravity Bot for Feishu (Lark)**

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-3776AB.svg)](https://www.python.org/)
[![Feishu WebSocket](https://img.shields.io/badge/Feishu-WebSocket%20Long%20Conn-00D6B9.svg)](https://open.feishu.cn/)

> **English Summary**: **GravBox** (*Anti*gravity + Kernel Sand*box*) is a production-ready, zero-domain Feishu (Lark) WebSocket daemon for running [Google Antigravity CLI (`agy`)](https://antigravity.google) (with upcoming adapters for `codex`, `dsh`, and `claude`) across **multi-user private chats and shared group chats**. Every guest user and group runs inside its own **Linux kernel-level `systemd-run` namespace/cgroup sandbox**, complete with **per-session independent `/model` switching**, **two-layer async background subagents (`/task` & `[[SUBAGENT:...]]`)**, **rich media/file exchange with anti-exfiltration guards**, and **read/done reaction lifecycle (`Typing → DONE`)**.

---

## 核心特性

- **零域名 / 零公网 Webhook**：基于飞书官方 `lark-oapi` WebSocket 长连接，内网或无备案服务器均可 24/7 稳定运行。
- **三路路由 + 自动纳管**：
  - **管理员私聊（Owner `p2p`）**：运行在 `BASE_DIR`，享有个人记忆、管理员指令与可选自定义插件（`custom_commands.py`）。
  - **普通用户私聊（Guest `p2p`）**：新用户首次私聊自动分配物理隔离空间 `<SPACES_DIR>/users/<open_id>/`（独立 `GEMINI.md`、`MEMORY.md`、附件与会话上下文）。
  - **群聊（Group）**：按群分配隔离空间 `<SPACES_DIR>/groups/<chat_id>/`，群内共享上下文并自动注入发言人身份 `[群消息 | 发送者: <昵称> | id=<短ID>]`（支持飞书通讯录自动解析与 `/alias`），**即使管理员在群内发言也强制降权至低权限沙箱**。
- **Linux 内核级沙箱隔离（Fail-Closed）**：
  - 每次访客/群聊调用均通过 `systemd-run` 以无 sudo、`/usr/sbin/nologin` 的低权限用户 `agy-guest` 启动瞬时 unit。
  - `ProtectSystem=strict` + `PrivateTmp=yes` + `NoNewPrivileges=yes` + `CapabilityBoundingSet=` + `InaccessiblePaths` 隐藏宿主机敏感目录。
  - `TemporaryFileSystem=<SPACES_DIR>:ro` 叠加仅针对当前会话的 `BindPaths=<own_workspace>`，从内核挂载命名空间彻底消除兄弟用户目录可见性（含运行期并发新建目录竞态）。
  - `MemoryMax` / `CPUQuota` / `TasksMax` / `RuntimeMaxSec` 资源硬限，超时、取消或服务退出时自动回收瞬时 systemd unit，杜绝孤儿进程。
  - 沙箱内终端保留正常联网能力（可 `curl` / 查文档 / 构建项目），同时宿主机敏感路径内核级拒绝访问。
- **全员独立 `/model` 切换**：支持按编号、模型 ID 或关键词随时切换 `agy models` 中的任意模型，按会话独立持久化（私聊与群聊互不影响，零上下文丢失）。
- **双层后台长任务子 Agent**：
  - 外层异步派发：用户发 `/task <长任务>`（别名 `/bg`）或 AI 主动输出 `[[SUBAGENT:...]]` 标记，后台独立线程执行（最长 15 分钟、单会话上限 2、全局并发限流、无锁 `/tasks` 与 `/cancel <ID>`），绝不阻塞主聊天。
  - 内层并发拆解：内置提示词模板引导重任务内部调用 `invoke_subagent` 拆分多模块。
- **完整的飞书富交互体验**：
  - 收到消息立刻加已读/处理中表情反应（`Typing → OnIt → Get → OK` 自动降级探测），完成后撤回并换上 `DONE`。
  - 支持接收文字、图片、富文本混排（含内置表情 `emotion` 标签与 `@成员` 占位符还原）、文件（≤20MB），以及贴纸友好提示。
  - 支持 AI 回传图片（`[[IMAGE:...]]`）与各类成品文件（`[[FILE:...]]`，含 `.html .pdf .zip .docx .xlsx .pptx .py .js` 等），并附带严格防越权外泄校验（规范路径、禁止符号链接、校验文件属主 UID 仅限当前工作区）。
- **管理员自定义插件口（可选）**：通过 `custom_commands.py` 扩展你自己的私有运维/业务斜杠指令，自动受 Owner RBAC 保护，访客与群聊完全不可见。

---

## 架构总览

```mermaid
flowchart TD
    U["飞书用户 / 群聊消息"] --> WS["lark-oapi WebSocket 长连接 (bot.py)"]
    WS --> RX["入队前即时加 Typing 反应 + 去重"]
    RX --> RT{"三路身份路由"}

    RT -->|"管理员私聊 (Owner p2p)"| OWN["Owner 工作区 (BASE_DIR)<br/>完整记忆 + 管理指令 + custom_commands.py"]
    RT -->|"普通用户私聊 (Guest p2p)"| GP["隔离工作区 users/open_id/<br/>0700 agy-guest"]
    RT -->|"任意群聊 (含管理员发言)"| GR["群共享隔离区 groups/chat_id/<br/>注入发送者身份 · 强制降权"]

    GP --> SB["systemd-run 内核沙箱<br/>ProtectSystem=strict · TmpFS+BindPaths<br/>InaccessiblePaths · cgroup 限额"]
    GR --> SB
    SB --> AGY_G["/usr/local/bin/agy (agy-guest)"]
    OWN --> AGY_O["agy (Owner)"]

    AGY_G --> OUT["解析 [[SUBAGENT:...]] / [[IMAGE:...]] / [[FILE:...]]<br/>防越权校验 + 撤回 Typing + 盖 DONE"]
    AGY_O --> OUT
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

*(也可选择不写文件，改由 `.env` 或 systemd `EnvironmentFile` 注入 `FEISHU_APP_ID` / `FEISHU_APP_SECRET` / `FEISHU_OWNER_OPEN_IDS`。)*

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

## 内置斜杠指令

### 全员可用（私聊与群聊均可直接发送）

| 指令 | 说明 |
| :--- | :--- |
| `/model [编号\|模型ID\|关键词\|default]`（别名 `/models`） | 查看模型列表或为当前会话独立切换模型（私聊与群聊互不干扰） |
| `/task <任务内容>`（别名 `/bg`） | 派发后台异步子 Agent 执行长任务，不阻塞主聊天 |
| `/tasks` | 查看当前会话后台任务进度（无锁即时响应） |
| `/cancel <任务ID>` | 立即中止指定运行中的后台任务并清理其 systemd unit |
| `/new`（别名 `/reset`） | 清空当前对话上下文，开启全新会话 |
| `/help` | 查看当前角色对应的使用说明 |

### 仅管理员私聊可用（Owner `p2p` RBAC 保护）

| 指令 | 说明 |
| :--- | :--- |
| `/status` | 查看在线时长、会话统计、沙箱账号登录态与可选关联服务状态 |
| `/users` | 查看已登记的访客用户、群聊列表与各自当前模型 |
| `/alias <ID后几位> <昵称>` | 为指定用户设置群聊与后台显示昵称 |
| `/setmodel <ID后几位> <模型\|default>` | 远程为指定用户或群聊切换默认模型 |
| `/block <ID后几位>` / `/unblock <ID后几位>` | 封禁或解封访客（禁止自封管理员） |
| `/blockgroup <群ID后几位>` / `/unblockgroup <群ID后几位>` | 封禁或解封指定群聊 |
| `/resetuser <唯一ID片段>` | 精确清空指定用户或群聊的会话上下文（防误清全站） |
| `/tasks all` | 查看全站所有会话的后台任务状态 |

---

## 扩展自定义管理员指令（插件机制）

不需要改动 `bot.py` 源码，直接复制示例模板即可扩展自己的私有运维/查询命令：

```bash
cp custom_commands.example.py custom_commands.py
chmod 0600 custom_commands.py
```

在 `custom_commands.py` 中声明 `OWNER_COMMANDS`、`HELP_LINES` 和 `handle_custom_command(...)` 后重启服务即可。所有自定义指令默认自动并入 `OWNER_ONLY_CMDS`，访客与群聊均无权调用且不会在 `/help` 中看到任何信息。

---

## 安全模型说明与注意事项

| 防护层 | 实现机制 |
| :--- | :--- |
| 角色隔离 | Owner `p2p` / Guest `p2p` / Group 三路路由；**群聊无条件降权至 `agy-guest`** |
| 文件系统隔离 | `ProtectSystem=strict` + `InaccessiblePaths` + `TemporaryFileSystem=<SPACES_DIR>:ro` 仅挂载当前会话目录 |
| 媒体外泄防护 | 访客/群聊 `[[IMAGE]]` / `[[FILE]]` 强制 `resolve(strict=True)`、`is_relative_to(own_ws)`、禁止 symlink、校验文件 `st_uid == agy-guest` |
| 资源与生命周期 | `MemoryMax`、`CPUQuota`、`TasksMax`、`RuntimeMaxSec` + 超时/中止/退出时 `systemctl stop` 清理瞬时 unit |

> **共享 CLI 账号说明**：默认部署中，所有访客与群聊共用 `agy-guest` 的 Antigravity CLI 凭据与会话存储（`/home/agy-guest/.gemini/`），非常适合内部团队或同事共用；如果你计划面向完全不可信的公网陌生人开放，建议进一步改为独立访客账号或每用户独立 Linux UID。

---

## 运行自动化安全单测

仓库内置 18 项自动化测试，覆盖三路路由、群聊强制降权、RBAC 拦截、自定义插件隔离、环境变量配置、符号链接/路径穿越防外泄、`systemd-run` 参数断言、表情反应降级、多会话 `/model` 隔离及后台子 Agent 并发与无锁取消：

```bash
./venv/bin/python -m unittest discover -s tests -v
```

---

## Roadmap（演进计划）

- [x] **v1.0**：飞书 WebSocket 底座 + Antigravity CLI (`agy`) 后端 + 三路身份路由 + Linux `systemd-run` 内核级沙箱 + 全员 `/model` + 双层异步子 Agent + 管理员自定义插件口 + 18 项安全单测
- [ ] **v1.5（多 CLI Agent 后端适配）**：抽象 `backends/` 适配层，支持通过配置切换不同本地 Agent 引擎（如 OpenAI `codex`、DeepSeek `dsh`、Claude Code `claude`），配合 `systemd` 模板服务单机并行运行多个独立机器人
- [ ] **v2.0（多机器人同群协作总线 · Group Bus）**：引入轻量本地群总线（SQLite 共享群时间线 + Unix Socket 内部接棒路由 + `MAX_HOPS` 死循环熔断 + `/stop` 急停 + 群共享沙箱工作区），支持把 GPT / DeepSeek / Antigravity 多个机器人拉进同一个飞书群直接接力写代码、审代码与协作

---

## License

[MIT License](LICENSE)
