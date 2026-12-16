# GravBox 图形化浏览器与虚拟桌面控制指南（Computer Use）

本指南介绍如何为 GravBox 启用 **Owner 专属的真实图形化 Chrome 浏览器 + Linux 虚拟桌面（Computer Use）**，实现类似 Grok / Operator 机器人的「网页自动化 + 飞书实时回传截图 + 网页端 noVNC 实时围观与人工接管」体验。

---

## 架构概览

```text
飞书管理员私聊 (Owner p2p ONLY)
        │
        ├─ 快捷指令：/desktop  /open <URL>  /shot [grid]  /tabs  /click  /type  /key  /scroll
        └─ 自然语言：AI 自动调用 tools/desktop_ctl.py 操控浏览器与桌面并回传 [[IMAGE:...]]
        │
        ▼
gravbox-desktop.service (隔离数据目录 /opt/gravbox-desktop，0700 root:root)
  ├── Xvfb :99 (1280x800x24 虚拟显示器)
  ├── openbox (轻量窗口管理器)
  ├── 真实有头 Chrome (持久化 Profile 保留登录态 · CDP 仅绑 127.0.0.1:9222)
  ├── xdotool / scrot / xclip (全桌面坐标点击、中文输入、带 100px 坐标网格整屏截屏)
  ├── x11vnc (仅绑 127.0.0.1:5900，随机 16 位密码保护)
  └── noVNC + websockify (仅绑 127.0.0.1:6080，供你 SSH 隧道实时看屏与手动登录接管)
```

---

## 一键安装与启用（约 2 分钟）

### 1. 安装虚拟桌面组件并启动服务

```bash
cd /opt/feishu-agy
sudo bash scripts/setup_desktop.sh --venv /opt/feishu-agy/venv
```

脚本会自动安装 `xvfb`、`openbox`、`x11vnc`、`novnc`、`websockify`、`xdotool`、`scrot`、`xclip`、`fonts-noto-cjk`（保证中文网页无方块乱码）及虚拟环境内的 `playwright`、`pillow`，自动生成随机 VNC 密码并启动 `gravbox-desktop.service`。

### 2. 启用 Owner 专属桌面控制插件

```bash
cp plugins/desktop.example.py plugins/desktop.py
chmod 0600 plugins/desktop.py
sudo systemctl restart feishu-agy.service
```

---

## 使用方式

### 方式一：飞书斜杠指令（直控）

| 指令 | 说明 |
| :--- | :--- |
| `/desktop` | 查看 `Xvfb`、Chrome CDP、`x11vnc`、`noVNC` 在线状态与隧道命令 |
| `/open <URL> [grid]` | 在有头 Chrome 打开网页并自动把页面截图发回飞书（加 `grid` 叠加 100px 坐标网格） |
| `/shot [grid\|browser]` | 截取当前虚拟桌面整屏（或加 `grid` 叠坐标网格 / `browser` 仅截浏览器）回传飞书 |
| `/tabs` | 列出当前所有打开的浏览器标签页 |
| `/click <x> <y> [right\|double]` | 点击虚拟桌面 `(x, y)` 坐标并回传操作后截图 |
| `/type <文本>` | 向当前焦点窗口输入文字（支持中文，自动通过 `xclip + Ctrl+V` 粘贴）并回传截图 |
| `/key <按键>` | 发送按键或组合键（如 `/key Return`、`/key ctrl+l`、`/key Page_Down`） |
| `/scroll <up\|down> [px]` | 滚动当前网页并回传截图 |

### 方式二：直接用自然语言让 AI 自主操作

启用 `plugins/desktop.py` 后，插件会通过 `on_before_prompt` 自动告知管理员私聊的 AI（无论你后端用的是 `agy`、`opencode`、`codex`、`claude` 还是 `dsh`）如何调用 `tools/desktop_ctl.py`：
- 「帮我打开 `https://github.com/FYou87/GravBox`，向下滚一屏，截图发我并总结一下」
- 「先 `/shot grid` 看一下当前页面，点进去点一下设置按钮」

### 方式三：网页端实时围观 & 人工接管（noVNC）

**所有端口均严格绑定 `127.0.0.1`，绝不裸奔公网。** 在你自己电脑终端建立一条 SSH 端口转发隧道：

```bash
ssh -L 6080:127.0.0.1:6080 root@<你的服务器IP>
```

然后在本地浏览器打开：

```text
http://127.0.0.1:6080/vnc.html
```

输入 `/opt/gravbox-desktop/vnc_password.txt` 中的随机密码，即可实时看到机器人的浏览器与桌面画面！遇到需要扫码登录、二次验证或手动确认时，直接你在画面里点完，登录态会保存在 `/opt/gravbox-desktop/chrome-profile` 中持久复用。

---

## 安全边界（Fail-Closed）

1. **严格管理员私聊专属**：`plugins/desktop.example.py` 硬编码 `scope = "owner"`，并在 `handle_command` 与 `on_before_prompt` 中双重校验 `ctx.is_owner_p2p`，访客私聊与任意群聊（含管理员本人在群里）均完全不可见、不可调、不注入桌面能力提示词。
2. **内核级目录屏蔽**：`/opt/gravbox-desktop` 已列入 `gravbox/state.py` 的 `STATIC_INACCESSIBLE_PATHS`，所有访客与群聊的 `systemd-run` 沙箱均无法看到 Chrome Profile、Cookie 与 VNC 密码。
3. **零公网监听**：CDP (`9222`)、VNC (`5900`)、noVNC (`6080`) 全部绑定 `127.0.0.1`。
4. **人工接管底线**：遇到登录、2FA、人机校验或支付页面时，AI 应立刻停手并把截图发回飞书，由管理员本人通过 noVNC 接管处理。
