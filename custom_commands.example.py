"""
Optional Owner-Only Custom Slash Command Plugin Example.

Usage:
  1. Copy this file to `custom_commands.py` in your bot's BASE_DIR.
  2. Define `OWNER_COMMANDS`, `HELP_LINES`, and `handle_custom_command(...)`.
  3. Restart `feishu-agy.service`.

Security guarantee:
  - Commands declared in `OWNER_COMMANDS` are automatically registered into
    `bot.OWNER_ONLY_CMDS` and are ONLY reachable in Owner private chat (`p2p`).
  - Guest users and group chats receive a generic unknown-command response and
    never see `HELP_LINES` in `/help`.
"""

import platform
import shutil
import subprocess
from typing import Any

OWNER_COMMANDS = {
    "/ping",
    "/sysinfo",
}

HELP_LINES = [
    "- **`/ping`**：快速测试自定义插件响应",
    "- **`/sysinfo`**：查看宿主机系统负载与磁盘空间（自定义插件示例）",
]


def handle_custom_command(
    ctx: Any,
    cmd: str,
    parts: list[str],
    raw_text: str,
    helpers: dict[str, Any],
) -> tuple[bool, str, str | None]:
    """Return `(handled, reply_markdown, card_title)`."""
    if cmd == "/ping":
        return True, f"Pong! Custom plugin is active in `{helpers['base_dir']}`.", "插件状态"

    if cmd == "/sysinfo":
        usage = shutil.disk_usage(str(helpers["base_dir"]))
        free_gb = usage.free / (1024 ** 3)
        total_gb = usage.total / (1024 ** 3)
        try:
            uptime = subprocess.check_output(["uptime", "-p"], text=True, timeout=3).strip()
        except Exception:
            uptime = "N/A"
        body = (
            f"- Host: `{platform.node()}` ({platform.system()} {platform.release()})\n"
            f"- Uptime: `{uptime}`\n"
            f"- Disk (`{helpers['base_dir']}`): `{free_gb:.1f} GB` free / `{total_gb:.1f} GB` total"
        )
        return True, body, "宿主机概览"

    return False, "", None
