"""
Example GravBox drop-in plugin (Owner-only).

Enable it by copying to `plugins/sysinfo.py` and restarting the service:
    cp plugins/sysinfo.example.py plugins/sysinfo.py
    sudo systemctl restart gravbox

Files ending in `*.example.py` or starting with `_` are ignored by the loader,
and `plugins/*.py` (except `*.example.py`) is gitignored so your private plugins
are never committed by accident.
"""

from __future__ import annotations

import platform
import shutil

from gravbox.plugins import GravBoxPlugin, PluginAPI
from gravbox.state import RequestContext


class SysInfoPlugin(GravBoxPlugin):
    name = "sysinfo"
    version = "1.0.0"
    description = "Owner-only host health check (/ping, /sysinfo)"
    scope = "owner"  # "owner" (default, Owner p2p only) or "all" (guests & groups allowed)
    commands = {"/ping", "/sysinfo"}
    lock_free_commands = {"/ping", "/sysinfo"}
    help_lines = [
        "- **`/ping` · `/sysinfo`**：检查宿主机连通性与磁盘摘要（示例插件）",
    ]

    def handle_command(
        self,
        ctx: RequestContext,
        cmd: str,
        parts: list[str],
        raw_text: str,
        api: PluginAPI,
    ) -> tuple[bool, str, str | None]:
        if cmd == "/ping":
            return True, "pong ✅ (GravBox plugin system active)", "Ping"

        if cmd == "/sysinfo":
            du = shutil.disk_usage(api.base_dir)
            free_gb = du.free / (1024 ** 3)
            total_gb = du.total / (1024 ** 3)
            msg = (
                f"- 系统：`{platform.system()} {platform.release()}` ({platform.machine()})\n"
                f"- Python：`{platform.python_version()}`\n"
                f"- 工作目录磁盘剩余：**{free_gb:.1f} GB** / {total_gb:.1f} GB"
            )
            return True, msg, "宿主机摘要"

        return False, "", None


PLUGIN = SysInfoPlugin()
