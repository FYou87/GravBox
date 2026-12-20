# GravBox

**多用户内核沙箱飞书 Agent 网关 · Multi-User Sandboxed Agent Gateway for Feishu (Lark)**

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-3776AB.svg)](https://www.python.org/)
[![Feishu WebSocket](https://img.shields.io/badge/Feishu-WebSocket%20Long%20Conn-00D6B9.svg)](https://open.feishu.cn/)

> **English Summary**: **GravBox** (*Anti*gravity + Kernel Sand*box*) is a modular, production-ready, zero-domain Feishu (Lark) WebSocket gateway supporting **6 built-in CLI agent backends** — **Google Antigravity (`agy`)**, **OpenCode (`opencode`)**, **OpenAI Codex (`codex`)**, **Claude Code (`claude`)**, **DeepSeek Harness (`dsh`)**, and **Z.ai / Zhipu ZCode (`zcode`)** — with an interactive first-time deployment wizard allowing you to pick **any agent** as the Admin default (or split Owner vs. Guest backends). Every guest user and group runs inside its own **Linux kernel-level `systemd-run` namespace/cgroup sandbox**, featuring **bidirectional scoped cross-chat memory bridging**, **drop-in RBAC plugins**, **per-session `/model` switching**, **two-layer async background subagents**, and **anti-exfiltration media guards**.

![GravBox 全链路架构流程图](docs/architecture.png)

---

## 核心特性

- **零域名 / 零公网 Webhook**：基于飞书官方 `lark-oapi` WebSocket 长连接，内网或无备案服务器均可 24/7 稳定运行。
- **六大内置 CLI Agent 后端 + 首次部署自由选型**：
  - 内置 **`agy`**（默认）、**`opencode`**、**`codex`**、**`claude`**、**`dsh`**（DeepSeek Harness）、**`zcode`**（Z.ai / 智谱 ZCode）六套适配器，全部自动复用同一套 Linux `systemd-run` 内核沙箱、并发限流、孤儿清理与后台子 Agent 调度。
  - 运行 `python3 scripts/init_deploy.py` 即可在首次部署时自由指定**任意 Agent 作为管理员默认引擎**，还支持 `owner_backend` / `guest_backend` 拆分配置，以及 `deploy/gravbox@.service` 单机多实例并行部署。
- **三路路由 + 双向跨群只读记忆桥接（`memory_bridge.py`）**：
  - **管理员私聊（Owner `p2p`）**：运行在 `BASE_DIR`，享有个人记忆、管理员指令与 Owner 级插件；管理员私密 `MEMORY.md` **硬编码永不进群**，仅可通过 `/profile`（`PROFILE.md`）选择性共享公开画像到群聊。
  - **普通用户私聊（Guest `p2p`）**：新用户首次私聊自动分配物理隔离空间 `<SPACES_DIR>/users/<open_id>/`（自动初始化 `GEMINI.md` / `AGENTS.md` / `CLAUDE.md`、`MEMORY.md`、附件与上下文），私聊之间 100% 物理隔离。
  - **群聊（Group）+ 多机器人协作总线（`group_bus.py` · v2.0）**：
    - 按群分配隔离空间 `<SPACES_DIR>/groups/<chat_id>/`，群内共享公共上下文并由宿主机只读注入当前发言人的个人背景（访客默认带入 `MEMORY.md`，可发 `/sharememory off` 关闭或用 `/profile` 指定公开名片）；同时**你参与过的群聊公共记忆会自动只读同步回你的私聊**；**即使管理员在群内发言也强制降权至低权限沙箱**。
    - **近期群上下文时间线 + 引用回复还原**：自动记录群内近期讨论（开启 `im:message.group_msg` 后连未 `@机器人` 的前情也能接上）与右键「引用回复」原文（`parent_id`），并自动拉取群名（支持 `/groupinfo` 与 `/groupname`）。
    - **多机器人同群协作总线（SQLite WAL）**：同一服务器部署多个不同后端的机器人只需指向同一份 `group_bus.db`，即可共享群时间线互相看到对方发言，并通过 `[[HANDOFF:@bot:任务]]` 或 `/relay <bot> <任务>` 无缝接棒；内置 **`max_hops` 死循环硬熔断**、**禁止自接棒**、`/bots` 在线名单与 `/stop` 急停。
- **Linux 内核级沙箱隔离（Fail-Closed）**：
  - 每次访客/群聊调用均通过 `systemd-run` 以无 sudo、`/usr/sbin/nologin` 的低权限用户 `agy-guest` 启动瞬时 unit。
  - `ProtectSystem=strict` + `PrivateTmp=yes` + `NoNewPrivileges=yes` + `CapabilityBoundingSet=` + `InaccessiblePaths` 隐藏宿主机敏感目录；`TemporaryFileSystem=<SPACES_DIR>:ro` + 唯一 `BindPaths=<own_workspace>` 从内核挂载命名空间消除兄弟目录可见性。
  - `MemoryMax` / `CPUQuota` / `TasksMax` / `RuntimeMaxSec` 资源硬限，超时、取消或服务退出自动 `systemctl stop` 回收瞬时 unit。
  - 访客独立密钥文件 `/home/agy-guest/.gravbox_guest.env`（可选）与宿主机 `.env` 完全隔离。
- **即插即用插件系统（`plugins/`）+ 图形化浏览器/虚拟桌面控制（Computer Use）**：
  - 放入 `plugins/*.py` 自动发现加载，支持斜杠指令、无锁指令、`on_before_prompt` / `on_after_reply` 中间件 Hook、`scope="owner"`（默认强 RBAC 隔离）与 `scope="all"` 作用域、`/plugins` 状态查询及 `config.json` 按名开关。
  - 内置可选 **Owner 专属图形化桌面与浏览器插件**（[`plugins/desktop.example.py`](plugins/desktop.example.py) + [`docs/DESKTOP_BROWSER.md`](docs/DESKTOP_BROWSER.md)）：`Xvfb :99` + `openbox` + 真实有头 Chrome (CDP `127.0.0.1:9222`) + Playwright + `xdotool`/`scrot`（含 100px 坐标网格）+ `noVNC` 安全看屏与人工接管，飞书直接 `/open` `/shot` `/click` 或自然语言控屏回图。
- **全员独立 `/model` + 双层异步子 Agent + 飞书富交互**：
  - 每会话独立持久化 `/model`（按后端独立缓存，支持 `backend_models` 自定义）；`/task`（`/bg`）与 `[[SUBAGENT:...]]` 后台长任务不阻塞主聊天；`Typing → DONE` 已读反应；防越权校验的 `[[IMAGE:...]]` / `[[FILE:...]]` 媒体回传。

---

## 快速开始（完整步骤见 [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md)）

```bash
# 1. 克隆并安装依赖
git clone https://github.com/FYou87/GravBox.git /opt/feishu-agy
cd /opt/feishu-agy
python3 -m venv venv
./venv/bin/pip install -r requirements.txt

# 2. 运行交互式首次部署向导（自选 agy / opencode / codex / claude / dsh / zcode 作为管理员引擎）
./venv/bin/python scripts/init_deploy.py

# 3. 初始化低权限沙箱账号与所选 CLI 二进制
sudo bash scripts/setup_guest.sh --backend all

# 4. 为管理员与 agy-guest 完成所选引擎的账号/密钥授权（详见 docs/DEPLOYMENT.md）

# 5. 安装并启动 systemd 服务（单实例 feishu-agy.service 或多实例 gravbox@.service）
sudo cp deploy/feishu-agy.service /etc/systemd/system/feishu-agy.service
sudo systemctl daemon-reload
sudo systemctl enable --now feishu-agy.service
```

> 飞书开放平台权限清单、五大 CLI 引擎各自的安装与双账号授权方式、单机多机器人并行部署（`gravbox@.service`）、上线验收清单与排障手册，请查阅 **[完整部署与运维指南 (docs/DEPLOYMENT.md)](docs/DEPLOYMENT.md)**。

---

## 目录结构

```text
GravBox/
├── bot.py                        # 兼容入口（支持 python bot.py 或 python -m gravbox）
├── gravbox/
│   ├── __init__.py               # 版本号 (2.0.0)
│   ├── __main__.py               # python -m gravbox 入口
│   ├── state.py                  # 配置、路径、锁、数据结构与原子 JSON 持久化
│   ├── feishu_io.py              # 飞书 API（含群列表/成员/拉人/真群历史）、卡片/纯文本/附件与群 @ 解析
│   ├── feishu_ctl.py             # 内置核心管理员飞书群管与共享人设控制器（支持斜杠指令与宿主机 CLI）
│   ├── coalescer.py              # 连续消息防抖合并、排队合并与群聊非 @ 顶替
│   ├── media.py                  # 出站 [[IMAGE]]/[[FILE]] 防越权校验与入站附件管理
│   ├── workspace.py              # 三路身份路由、ACL 记账与隔离工作区初始化
│   ├── memory_bridge.py          # 双向跨群只读记忆桥接（私聊→群聊 / 公共群→私聊）
│   ├── group_bus.py              # SQLite WAL 群时间线、引用缓存与多机器人协作总线
│   ├── sandbox.py                # 后端无关的 Linux systemd-run 内核沙箱封装
│   ├── backends/                 # 可插拔 CLI Agent 引擎层
│   │   ├── base.py               # AgentBackend 抽象基类（复用沙箱与限流）
│   │   ├── agy.py                # Google Antigravity CLI (agy)
│   │   ├── opencode.py           # OpenCode CLI (opencode)
│   │   ├── codex.py              # OpenAI Codex CLI (codex)
│   │   ├── claude.py             # Anthropic Claude Code CLI (claude)
│   │   ├── dsh.py                # DeepSeek Harness CLI (dsh)
│   │   ├── zcode.py              # Z.ai / Zhipu ZCode CLI (zcode)
│   │   └── registry.py           # 后端注册表（支持 Owner/Guest 独立选型）
│   ├── plugins/                  # Drop-In 插件框架
│   │   ├── base.py               # GravBoxPlugin 基类与 PluginAPI
│   │   └── manager.py            # 自动发现、RBAC 作用域校验与 Hook 调度
│   ├── models.py                 # 按后端缓存的模型目录与会话级持久化
│   ├── subagents.py              # 后台异步子 Agent 调度与中止
│   ├── commands.py               # 内置斜杠指令、管理员指令与插件路由
│   └── app.py                    # 消息管线、Hook 编排与 WebSocket 主循环
├── plugins/
│   ├── README.md                 # 插件开发与权限指南
│   ├── autochat.example.py       # 同群自家多机器人自然互聊与文字开会讨论插件（免命令/免@、/autochat、/discuss）
│   ├── daily_life.example.py     # 高随机性群聊日常冒泡插件（自发吐槽/闲聊/互怼、免打扰、冷场退避，/daily）
│   ├── evolve.example.py         # 全局自我进化经验蒸馏插件（从踩坑/超时/纠正中自动沉淀知识与避坑规则，不改人设，/evolve）
│   └── sysinfo.example.py        # 示例管理员插件（复制为 sysinfo.py 即启用）
├── scripts/
│   ├── init_deploy.py            # 首次部署交互式引导向导（自选管理员 Agent）
│   └── setup_guest.sh            # 多后端 Linux 沙箱账号与权限初始化脚本
├── deploy/
│   ├── feishu-agy.service        # 单实例 systemd 服务模板
│   └── gravbox@.service          # 多实例并行 systemd 模板服务
├── docs/
│   ├── DEPLOYMENT.md             # 完整部署、授权、多实例与故障排查指南
│   └── architecture.png          # 高清全链路架构流程图
├── templates/                    # Owner GEMINI.md / MEMORY.md / PROFILE.md 模板
└── tests/                        # 自动化安全、记忆桥接、插件与五大后端测试
```

---

## 内置斜杠指令

### 全员可用（私聊与群聊均可直接发送）

| 指令 | 说明 |
| :--- | :--- |
| `/model [编号\|模型ID\|关键词\|default]`（别名 `/models`） | 查看当前后端模型列表或为本会话独立切换模型 |
| `/sharememory [on\|off]` | 控制群里发言时是否只读带入个人记忆（访客默认开启，管理员仅带入 `PROFILE.md`） |
| `/profile [内容\|clear]` | 在私聊中查看、设置或清空你的跨群公开画像（`PROFILE.md`） |
| `/groupinfo` · `/groupname <名>` · `/groupmode [at\|free\|smart]` | 查看当前群聊状态、命名群聊，或按群切换触发模式（`at` 仅 `@` / `free` 免 `@` 直接聊 / `smart` 免 `@` 智能插话，同群多机自动防抢答） |
| `/bots` · `/relay <bot> <任务>` | 查看同群在线协作机器人，或手动将任务接棒转交给指定机器人 |
| `/stop` · `/resume` | 群聊急停熔断（立即中止待处理接棒与本会话后台任务并暂停 5 分钟）与恢复 |
| `/task <任务内容>`（别名 `/bg`） | 派发后台异步子 Agent 执行长任务，不阻塞主聊天 |
| `/tasks` | 查看当前会话后台任务进度（无锁即时响应） |
| `/cancel <任务ID>` | 立即中止指定运行中的后台任务并清理其 systemd unit |
| `/new`（别名 `/reset`） | 清空当前对话上下文，开启全新会话 |
| `/help` | 查看当前角色与后端对应的使用说明 |

### 仅管理员私聊可用（Owner `p2p` RBAC 保护）

| 指令 | 说明 |
| :--- | :--- |
| `/status` | 查看在线时长、管理员/沙箱后端、插件数、会话统计、沙箱登录态与关联服务状态 |
| `/groups` · `/members <群>` | 实时查看机器人所在飞书群列表与指定群成员名单 |
| `/invite <群> <目标...>` | 拉人或拉机器人进群（支持 `cli_...`、`ou_...`、`@协作机器人名` 或已登记用户昵称/ID后6位） |
| `/history <群> [条数]` | 实时拉取飞书真实群消息历史（包含外部机器人消息与交互卡片内容） |
| `/persona [内容\|clear]` | 管理机器人共享公开人设 `PERSONA.md`（群聊下一条消息实时同步，不影响私密 `MEMORY.md` 隔离） |
| `/botnames [set\|add\|del\|on\|off\|always\|smart]` | 管理本机器人在群聊中的多个免 `@` 叫名触发别名（自动同步总线防多机抢答） |
| `/plugins` | 查看已加载插件、版本、作用域、绑定指令及加载错误 |
| `/users` | 查看已登记的访客用户、群聊列表与各自当前模型 |
| `/alias <ID后几位> <昵称>` | 为指定用户设置群聊与后台显示昵称 |
| `/setmodel <ID后几位> <模型\|default>` | 远程为指定用户或群聊切换默认模型 |
| `/block <ID后几位>` / `/unblock <ID后几位>` | 封禁或解封访客（禁止自封管理员） |
| `/blockgroup <群ID后几位>` / `/unblockgroup <群ID后几位>` | 封禁或解封指定群聊 |
| `/resetuser <唯一ID片段>` | 精确清空指定用户或群聊的会话上下文（防误清全站） |
| `/tasks all` | 查看全站所有会话的后台任务状态 |

---

## 运行自动化测试

```bash
./venv/bin/python -m unittest discover -s tests -v
```

---

## Roadmap（演进计划）

- [x] **v1.0**：飞书 WebSocket 底座 + Antigravity CLI (`agy`) + 三路路由 + Linux `systemd-run` 内核沙箱 + 全员 `/model` + 双层异步子 Agent
- [x] **v1.1**：模块化包重构（`gravbox/`）+ 可插拔 `backends/` 抽象层 + Drop-In `plugins/` 插件框架
- [x] **v1.2**：双向跨群只读记忆桥接（`memory_bridge.py`：发言人记忆带入群聊 + 公共群记忆反哺私聊 + 管理员 `MEMORY.md` 硬隔离 + `/sharememory` & `/profile`）
- [x] **v1.5**：完整五大官方 CLI 后端（`agy` / `opencode` / `codex` / `claude` / `dsh`）+ 首次部署自由选型向导（`init_deploy.py`）+ Owner/Guest 分离后端 + 单机多实例 `gravbox@.service` + 完整 `docs/DEPLOYMENT.md`
- [x] **v1.6**：Owner 专属图形化有头浏览器与虚拟桌面控制（Computer Use：`Xvfb` + Chrome CDP + Playwright + `xdotool`/`scrot --grid` + `noVNC` 人工接管，详见 [docs/DESKTOP_BROWSER.md](docs/DESKTOP_BROWSER.md)）
- [x] **v2.0**：群聊全面增强与多机器人同群协作总线（SQLite WAL 共享群时间线 + 未 `@` 前情捕获 + 引用回复 `parent_id` 还原 + 自动群名 `/groupinfo` `/groupname` + 按群 `/groupmode [at|free|smart]` 免 `@` 模式与防抢答 + `[[HANDOFF:@bot:...]]` / `/relay` 接棒 + `max_hops` 死循环硬熔断 + `/stop` 急停 + 连续消息防抖/排队合并 `message_coalesce`）

---

## License

[MIT License](LICENSE)
