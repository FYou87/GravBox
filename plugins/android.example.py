"""
GravBox Owner-Only Android Phone Control Plugin (`/phone`).

Enable it by:
  1. Enabling `android_gateway.enabled: true` in `config.json` (for Mode A remote phones)
     or running GravBox natively on Android Termux (Mode B local control).
  2. Copying this example into `plugins/android.py`:
       cp plugins/android.example.py plugins/android.py
       sudo systemctl restart feishu-agy.service

Security:
  - Strictly `scope = "owner"` (fail-closed): NEVER callable by Guest p2p or Group chats,
    and neither `agent_instructions` nor `on_before_prompt` will ever leak into non-owner prompts.
  - All screenshots are saved under `<tempdir>/gravbox-android-shots/` (Owner-only allowed root).
  - Embedded safety guardrails require pausing immediately on payment/bank/password/2FA/CAPTCHA screens.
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

_ANDROID_AGENT_INSTRUCTIONS = (
    "仅管理员私聊可用：通过 `python3 tools/android_ctl.py <子命令>` 或 `/phone <子命令>` 操控已配对的 Android 手机"
    "（支持 `status`、`devices`、`pair [备注]`、`revoke <设备>`、`shot [--grid]`、`ui`、`tap <x> <y>`、"
    "`swipe <x1> <y1> <x2> <y2> [ms]`、`type <文本> [--enter]`、`key <home|back|enter|recents|...>`、"
    "`open <URL或包名>`、`notify`、`sms [--limit N]`、`clip [文本]`、`photo [--camera back|front]`、`location`）。\n"
    "打开 App 无人值守规范：在小米澎湃 OS / MIUI / ColorOS / OriginOS 等系统上，直接执行 `open <应用>` 跨应用拉起容易弹出系统级"
    "跨应用确认框（如 `ConfirmStartActivity`「想要打开 xxx」）。为避免弹窗卡住流程，**打开第三方 App 优先走系统桌面**："
    "先 `key home` 回桌面 → 用 `ui` 或 `shot --grid` 找到图标直接 `tap` 打开（不在首屏可左右 `swipe` 翻页，或在桌面下拉打开系统搜索 `type <应用名>` 点结果）。"
    "若执行 `open` 后 `ui`/`shot` 出现系统确认弹窗，不要反复调用 `open`，也严禁尝试绕过系统权限弹窗；直接 `key back` / `key home` 改从桌面打开。\n"
    "安全红线：1) 如需向管理员展示手机画面，在回复中附 `[[IMAGE:<截图路径>]]`；"
    "2) 遇到支付/转账/银行/密码输入/二次验证(2FA)/图形或短信验证码(CAPTCHA)页面，或收到敏感页面告警时，"
    "**必须立刻暂停自动化操作**，将当前截图回传并通知管理员人工接管，严禁自主确认任何资金交易或尝试绕过验证。"
)

_OWNER_ANDROID_PROMPT_HINT = f"""[Android 手机操控能力（仅管理员私聊可用）]
{_ANDROID_AGENT_INSTRUCTIONS}
[/Android 手机操控能力]"""

_PHONE_USAGE = (
    "**Android 手机控制用法（仅管理员私聊）**\n"
    "- `/phone status` · `/phone devices` · `/phone pair [备注名]` · `/phone revoke <设备ID或名称>`\n"
    "- `/phone shot [grid]` · `/phone ui` · `/phone tap <x> <y>` · `/phone swipe <x1> <y1> <x2> <y2> [ms]`\n"
    "- `/phone type <文本> [--enter]` · `/phone key <home|back|enter|recents|volup|voldown>` · `/phone open <URL或包名>`\n"
    "- `/phone notify` · `/phone sms [条数]` · `/phone clip [写入文本]` · `/phone photo [back|front]` · `/phone location`\n"
    "- 多台手机时可附加 `--device <设备ID或名称>`（例如 `/phone shot grid --device dev_1234abcd`）。"
)


def _extract_device_flag(tokens: list[str]) -> tuple[list[str], list[str]]:
    """Extract optional `--device <val>` or `-d <val>` from argument tokens."""
    clean: list[str] = []
    dev_args: list[str] = []
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        if tok in ("--device", "-d") and i + 1 < len(tokens):
            dev_args = ["--device", tokens[i + 1]]
            i += 2
            continue
        if tok.startswith("--device=") and len(tok) > len("--device="):
            dev_args = ["--device", tok.split("=", 1)[1]]
            i += 1
            continue
        clean.append(tok)
        i += 1
    return clean, dev_args


def _extract_subcommand_remainder(raw_text: str, subcmd: str) -> str:
    """Extract raw text after `/phone <subcmd>` preserving internal spaces and Unicode."""
    s = (raw_text or "").strip()
    split1 = s.split(None, 1)
    if len(split1) < 2:
        return ""
    after_cmd = split1[1].lstrip()
    if after_cmd.lower().startswith(subcmd.lower()):
        return after_cmd[len(subcmd):].strip()
    return ""


def _run_android_tool(
    api: PluginAPI,
    args: list[str],
    *,
    timeout: int,
    purpose: str,
) -> tuple[bool, str]:
    """Acquire an owner-priority `android` hardware lease around `android_ctl.py` execution."""
    handle = get_effective_bot_handle(bus=api.group_bus)
    ok, lease_msg, _ = acquire_peripheral_lease(
        "android",
        bot_handle=handle,
        ttl_secs=max(30.0, float(timeout) + 15.0),
        priority="owner",
        purpose=purpose,
        bus=api.group_bus,
    )
    if not ok:
        return False, f"⏳ {lease_msg}"
    try:
        return True, api.run_tool_script("android_ctl.py", args, timeout=timeout)
    finally:
        release_peripheral_lease("android", bot_handle=handle, bus=api.group_bus)


class AndroidControlPlugin(GravBoxPlugin):
    name = "android"
    version = "1.0.0"
    description = "Owner-only Android phone remote/local control & pairing (/phone)"
    scope = "owner"  # CRITICAL: NEVER change to "all" — controls Owner's personal Android device!
    commands = {"/phone"}
    lock_free_commands: set[str] = set()
    agent_instructions = _ANDROID_AGENT_INSTRUCTIONS
    help_lines = [
        "- **`/phone pair [备注]` · `/phone devices` · `/phone revoke <设备>`**：配对与管理 Android 手机外设",
        "- **`/phone shot [grid]` · `/phone ui` · `/phone tap|swipe|type|key|open`**：查看屏幕/控件并操控手机",
        "- **`/phone notify` · `/phone sms` · `/phone clip` · `/phone photo` · `/phone location`**：读取通知/剪贴板/拍照/定位",
    ]

    def on_before_prompt(self, ctx: RequestContext, prompt: str, api: PluginAPI) -> str:
        # Defense-in-depth: double-check Owner p2p even though PluginManager enforces scope="owner"
        if not ctx.is_owner_p2p:
            return prompt
        trusted, _ = is_bot_trusted_for_peripherals(bus=api.group_bus)
        if not trusted:
            return prompt
        cfg = api.get_plugin_config(self.name)
        if cfg.get("inject_prompt_hint", True) is False:
            return prompt
        # Avoid duplicate injection if PluginManager.build_agent_plugins_context already included it
        if "tools/android_ctl.py" in prompt or "[Android 手机操控能力" in prompt:
            return prompt
        return f"{_OWNER_ANDROID_PROMPT_HINT}\n\n{prompt}"

    def handle_command(
        self,
        ctx: RequestContext,
        cmd: str,
        parts: list[str],
        raw_text: str,
        api: PluginAPI,
    ) -> tuple[bool, str, str | None]:
        if not ctx.is_owner_p2p or cmd != "/phone":
            return False, "", None

        trusted, reason = is_bot_trusted_for_peripherals(bus=api.group_bus)
        if not trusted:
            return True, f"🔒 {reason}", "外设权限受限"

        if len(parts) < 2:
            ok_l, out = _run_android_tool(api, ["status"], timeout=20, purpose="/phone status")
            if not ok_l:
                return True, out, "外设忙碌中"
            return True, f"{out}\n\n{_PHONE_USAGE}", "Android 手机控制"

        sub = parts[1].strip().lower()
        rest_tokens, dev_args = _extract_device_flag(parts[2:])

        if sub in ("help", "-h", "--help"):
            return True, _PHONE_USAGE, "Android 手机控制帮助"

        if sub == "status":
            ok_l, out = _run_android_tool(api, ["status"] + dev_args, timeout=20, purpose="/phone status")
            return True, out, "Android 状态" if ok_l else "外设忙碌中"

        if sub == "devices":
            ok_l, out = _run_android_tool(api, ["devices"], timeout=15, purpose="/phone devices")
            return True, out, "Android 设备列表" if ok_l else "外设忙碌中"

        if sub == "pair":
            label = _extract_subcommand_remainder(raw_text, "pair")
            args = ["pair"] + ([label] if label else [])
            ok_l, out = _run_android_tool(api, args, timeout=15, purpose="/phone pair")
            return True, out, "Android 配对码" if ok_l else "外设忙碌中"

        if sub == "revoke":
            if not rest_tokens:
                return True, "用法：`/phone revoke <设备ID或备注名>`（先发 `/phone devices` 查看列表）。", "参数提示"
            ok_l, out = _run_android_tool(api, ["revoke", " ".join(rest_tokens)], timeout=15, purpose="/phone revoke")
            return True, out, "吊销 Android 设备" if ok_l else "外设忙碌中"

        if sub == "shot":
            args = ["shot"]
            if any(t.lower() in ("grid", "--grid") for t in rest_tokens):
                args.append("--grid")
            ok_l, out = _run_android_tool(api, args + dev_args, timeout=30, purpose="/phone shot")
            return True, out, "Android 截屏" if ok_l else "外设忙碌中"

        if sub == "ui":
            ok_l, out = _run_android_tool(api, ["ui"] + dev_args, timeout=30, purpose="/phone ui")
            return True, out, "Android UI 控件树" if ok_l else "外设忙碌中"

        if sub == "tap":
            if len(rest_tokens) < 2 or not (rest_tokens[0].isdigit() and rest_tokens[1].isdigit()):
                return True, "用法：`/phone tap <x> <y>`（可先发 `/phone shot grid` 查看坐标网格）。", "参数提示"
            ok_l, out = _run_android_tool(
                api, ["tap", rest_tokens[0], rest_tokens[1]] + dev_args, timeout=20, purpose="/phone tap"
            )
            return True, out, "Android 点击" if ok_l else "外设忙碌中"

        if sub == "swipe":
            if len(rest_tokens) < 4 or not all(t.isdigit() for t in rest_tokens[:4]):
                return True, "用法：`/phone swipe <x1> <y1> <x2> <y2> [耗时ms]`。", "参数提示"
            args = ["swipe", rest_tokens[0], rest_tokens[1], rest_tokens[2], rest_tokens[3]]
            if len(rest_tokens) >= 5 and rest_tokens[4].isdigit():
                args.append(rest_tokens[4])
            ok_l, out = _run_android_tool(api, args + dev_args, timeout=20, purpose="/phone swipe")
            return True, out, "Android 滑动" if ok_l else "外设忙碌中"

        if sub == "type":
            rem = _extract_subcommand_remainder(raw_text, "type")
            enter_flag = False
            # Support optional --device and --enter while preserving raw Unicode/spaces in text
            if dev_args:
                dev_val = dev_args[1]
                for pat in (f"--device {dev_val}", f"-d {dev_val}", f"--device={dev_val}"):
                    if pat in rem:
                        rem = rem.replace(pat, "", 1).strip()
            if rem.endswith(" --enter"):
                enter_flag = True
                rem = rem[: -len(" --enter")].strip()
            elif rem.startswith("--enter "):
                enter_flag = True
                rem = rem[len("--enter "):].strip()
            if not rem:
                return True, "用法：`/phone type <要输入的文本> [--enter]`（支持中文自动剪贴板粘贴）。", "参数提示"
            args = ["type", rem]
            if enter_flag:
                args.append("--enter")
            ok_l, out = _run_android_tool(api, args + dev_args, timeout=25, purpose="/phone type")
            return True, out, "Android 输入" if ok_l else "外设忙碌中"

        if sub == "key":
            if not rest_tokens:
                return True, "用法：`/phone key <home|back|enter|recents|power|volup|voldown>`。", "参数提示"
            ok_l, out = _run_android_tool(api, ["key", rest_tokens[0]] + dev_args, timeout=20, purpose="/phone key")
            return True, out, "Android 按键" if ok_l else "外设忙碌中"

        if sub == "open":
            if not rest_tokens:
                return True, "用法：`/phone open <URL 或 Android 包名>`。", "参数提示"
            ok_l, out = _run_android_tool(api, ["open", rest_tokens[0]] + dev_args, timeout=25, purpose="/phone open")
            return True, out, "Android 打开目标" if ok_l else "外设忙碌中"

        if sub == "notify":
            args = ["notify"]
            if rest_tokens and rest_tokens[0].isdigit():
                args.extend(["--limit", rest_tokens[0]])
            ok_l, out = _run_android_tool(api, args + dev_args, timeout=20, purpose="/phone notify")
            return True, out, "Android 通知" if ok_l else "外设忙碌中"

        if sub == "sms":
            args = ["sms"]
            if rest_tokens:
                if rest_tokens[0].isdigit():
                    args.extend(["--limit", rest_tokens[0]])
                elif rest_tokens[0] == "--limit" and len(rest_tokens) >= 2 and rest_tokens[1].isdigit():
                    args.extend(["--limit", rest_tokens[1]])
            ok_l, out = _run_android_tool(api, args + dev_args, timeout=25, purpose="/phone sms")
            return True, out, "Android 短信" if ok_l else "外设忙碌中"

        if sub == "clip":
            rem = _extract_subcommand_remainder(raw_text, "clip")
            if dev_args:
                dev_val = dev_args[1]
                for pat in (f"--device {dev_val}", f"-d {dev_val}", f"--device={dev_val}"):
                    if pat in rem:
                        rem = rem.replace(pat, "", 1).strip()
            args = ["clip"] + ([rem] if rem else [])
            ok_l, out = _run_android_tool(api, args + dev_args, timeout=20, purpose="/phone clip")
            return True, out, "Android 剪贴板" if ok_l else "外设忙碌中"

        if sub == "photo":
            cam = "front" if any(t.lower() in ("front", "1") for t in rest_tokens) else "back"
            ok_l, out = _run_android_tool(api, ["photo", "--camera", cam] + dev_args, timeout=35, purpose="/phone photo")
            return True, out, "Android 拍照" if ok_l else "外设忙碌中"

        if sub == "location":
            ok_l, out = _run_android_tool(api, ["location"] + dev_args, timeout=35, purpose="/phone location")
            return True, out, "Android 定位" if ok_l else "外设忙碌中"

        return True, f"未知 `/phone` 子命令：`{sub}`\n\n{_PHONE_USAGE}", "参数提示"


PLUGIN = AndroidControlPlugin()
