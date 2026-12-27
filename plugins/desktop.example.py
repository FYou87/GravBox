"""
GravBox Owner-Only Graphical Browser & Virtual Desktop Control Plugin (Computer Use).

Enable it by:
  1. Installing the virtual desktop stack once:
       sudo bash scripts/setup_desktop.sh
  2. Copying this example into `plugins/desktop.py`:
       cp plugins/desktop.example.py plugins/desktop.py
       sudo systemctl restart feishu-agy.service

Security:
  - Strictly `scope = "owner"` (fail-closed): NEVER callable by Guest p2p or Group chats,
    and `on_before_prompt` ONLY informs the Owner's private agent about `tools/desktop_ctl.py`.
  - All screenshots are saved under `/tmp/gravbox-desktop-shots/` (allowed for Owner only).
"""

from __future__ import annotations

from gravbox.peripheral_trust import (
    acquire_peripheral_lease,
    get_effective_bot_handle,
    is_bot_trusted_for_peripherals,
    release_peripheral_lease,
)
from gravbox.plugins import GravBoxPlugin, PluginAPI
from gravbox.state import RequestContext

_OWNER_DESKTOP_PROMPT_HINT = """[宿主机图形桌面与浏览器能力（仅管理员私聊可用）]
当前宿主机已配备虚拟桌面 (`DISPLAY=:99`, 1280x800)、真实有头 Chrome（持久化登录态，CDP `127.0.0.1:9222`）及 `noVNC` 人工接管通道。
当管理员要求打开网页、查看动态页面、点击/填表、截屏或操作桌面 GUI 时，可直接执行：
- `python3 tools/desktop_ctl.py open <URL>` / `text` / `tabs` / `tab <N>` / `bclick <选择器或文本>` / `btype <选择器> <文本> --enter` / `scroll down|up [px]`
- `python3 tools/desktop_ctl.py screen --grid`（带 100px 坐标网格的整屏截图）/ `click <x> <y>` / `type <文本> --enter` / `key <快捷键>`
规则：1) 如需给管理员看画面，在最终回复附 `[[IMAGE:<截图路径>]]`；2) 遇到账号登录、扫码、二次验证、验证码或支付页面时，**立刻暂停操作**，附当前截图并提示管理员通过 noVNC 亲自接管完成后再继续，切勿尝试破解或绕过任何验证码。
[/宿主机图形桌面与浏览器能力]"""


def _run_desktop_tool(
    api: PluginAPI,
    args: list[str],
    *,
    timeout: int,
    purpose: str,
) -> tuple[bool, str]:
    """Acquire an owner-priority `desktop` hardware lease around `desktop_ctl.py` execution."""
    handle = get_effective_bot_handle(bus=api.group_bus)
    ok, lease_msg, _ = acquire_peripheral_lease(
        "desktop",
        bot_handle=handle,
        ttl_secs=max(30.0, float(timeout) + 15.0),
        priority="owner",
        purpose=purpose,
        bus=api.group_bus,
    )
    if not ok:
        return False, f"⏳ {lease_msg}"
    try:
        return True, api.run_tool_script("desktop_ctl.py", args, timeout=timeout)
    finally:
        release_peripheral_lease("desktop", bot_handle=handle, bus=api.group_bus)


class DesktopControlPlugin(GravBoxPlugin):
    name = "desktop"
    version = "1.0.0"
    description = "Owner-only graphical Chrome & virtual desktop control (/desktop, /open, /shot, /click, /type, /key)"
    scope = "owner"  # CRITICAL: NEVER change to "all" — controls host desktop & persistent browser profile!
    commands = {"/desktop", "/open", "/shot", "/tabs", "/click", "/type", "/key", "/scroll"}
    lock_free_commands = {"/desktop", "/tabs"}
    help_lines = [
        "- **`/desktop` · `/open <URL>` · `/shot [grid]` · `/tabs`**：控制图形化 Chrome 与虚拟桌面并回传截图",
        "- **`/click <x> <y>` · `/type <文本>` · `/key <键>` · `/scroll <up|down>`**：直接操控桌面鼠键与滚屏",
    ]

    def on_before_prompt(self, ctx: RequestContext, prompt: str, api: PluginAPI) -> str:
        # Defense-in-depth: double-check Owner p2p even though PluginManager already enforces scope="owner"
        if not ctx.is_owner_p2p:
            return prompt
        trusted, _ = is_bot_trusted_for_peripherals(bus=api.group_bus)
        if not trusted:
            return prompt
        cfg = api.get_plugin_config(self.name)
        if cfg.get("inject_prompt_hint", True) is False:
            return prompt
        return f"{_OWNER_DESKTOP_PROMPT_HINT}\n\n{prompt}"

    def handle_command(
        self,
        ctx: RequestContext,
        cmd: str,
        parts: list[str],
        raw_text: str,
        api: PluginAPI,
    ) -> tuple[bool, str, str | None]:
        if not ctx.is_owner_p2p or cmd not in self.commands:
            return False, "", None

        trusted, reason = is_bot_trusted_for_peripherals(bus=api.group_bus)
        if not trusted:
            return True, f"🔒 {reason}", "外设权限受限"

        if cmd == "/desktop":
            if len(parts) >= 2 and parts[1].strip().lower() in ("help", "-h", "--help"):
                return True, "\n".join(self.help_lines), "图形化桌面帮助"
            ok_l, out = _run_desktop_tool(api, ["status"], timeout=15, purpose="/desktop status")
            return True, out, "图形化桌面状态" if ok_l else "外设忙碌中"

        if cmd == "/tabs":
            ok_l, out = _run_desktop_tool(api, ["tabs"], timeout=15, purpose="/tabs")
            return True, out, "浏览器标签页" if ok_l else "外设忙碌中"

        if cmd == "/open":
            if len(parts) < 2:
                return True, "用法：`/open <URL> [grid]`（示例：`/open https://github.com/FYou87/GravBox`）。", "参数提示"
            args = ["open", parts[1]]
            if len(parts) >= 3 and parts[2].lower() == "grid":
                args.append("--grid")
            ok_l, out = _run_desktop_tool(api, args, timeout=45, purpose="/open")
            return True, out, "图形化浏览器" if ok_l else "外设忙碌中"

        if cmd == "/shot":
            args = ["screen"]
            if len(parts) >= 2 and parts[1].lower() == "grid":
                args.append("--grid")
            elif len(parts) >= 2 and parts[1].lower() == "browser":
                args.append("--browser-only")
            ok_l, out = _run_desktop_tool(api, args, timeout=25, purpose="/shot")
            return True, out, "桌面截屏" if ok_l else "外设忙碌中"

        if cmd == "/click":
            if len(parts) < 3 or not (parts[1].isdigit() and parts[2].isdigit()):
                return True, "用法：`/click <x> <y> [right|double]`（先发 `/shot grid` 查看 100px 坐标网格）。", "参数提示"
            args = ["click", parts[1], parts[2]]
            if len(parts) >= 4:
                mod = parts[3].lower()
                if mod == "right":
                    args.append("--right")
                elif mod == "double":
                    args.append("--double")
            ok_l, out = _run_desktop_tool(api, args, timeout=25, purpose="/click")
            return True, out, "桌面点击" if ok_l else "外设忙碌中"

        if cmd == "/type":
            split2 = raw_text.split(None, 1)
            if len(split2) < 2 or not split2[1].strip():
                return True, "用法：`/type <要输入的文本>`（支持中文，自动通过剪贴板粘贴）。", "参数提示"
            ok_l, out = _run_desktop_tool(api, ["type", split2[1].strip()], timeout=25, purpose="/type")
            return True, out, "桌面输入" if ok_l else "外设忙碌中"

        if cmd == "/key":
            if len(parts) < 2:
                return True, "用法：`/key <按键或组合键>`（如 `/key Return`、`/key ctrl+l`、`/key Page_Down`）。", "参数提示"
            ok_l, out = _run_desktop_tool(api, ["key", parts[1]], timeout=20, purpose="/key")
            return True, out, "桌面按键" if ok_l else "外设忙碌中"

        if cmd == "/scroll":
            direction = parts[1].lower() if len(parts) >= 2 and parts[1].lower() in ("up", "down") else "down"
            px = parts[2] if len(parts) >= 3 and parts[2].isdigit() else "600"
            ok_l, out = _run_desktop_tool(api, ["scroll", direction, px], timeout=25, purpose="/scroll")
            return True, out, "页面滚动" if ok_l else "外设忙碌中"

        return False, "", None


PLUGIN = DesktopControlPlugin()
