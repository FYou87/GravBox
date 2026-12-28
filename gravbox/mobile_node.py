"""GravBox Mobile PWA UI & Android/Termux Peripheral Node Daemon.

Runs a loopback-only HTTP server (default ``127.0.0.1:8765``) serving the
self-contained mobile PWA dashboard and JSON control API, manages outbound
WebSocket pairing/authentication/command execution for Mode A (Remote
Peripheral), enforces local emergency stop (``paused``) and granular
on-device permissions before dispatching commands to the local Android driver,
persists a capped JSONL audit log (``0600``), and optionally configures and
supervises a local Mode B GravBox server (``bot.py``) subprocess on Termux.

CLI usage::

    python3 -m gravbox.mobile_node [--host 127.0.0.1] [--port 8765] \
        [--data-dir <dir>] [--base-dir <dir>]
"""

from __future__ import annotations

import argparse
import ast
import asyncio
import collections
from concurrent.futures import ThreadPoolExecutor
import datetime
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import inspect
import json
import logging
import os
from pathlib import Path
import platform
import re
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from typing import Any
from urllib.parse import parse_qs, urlparse

log = logging.getLogger("gravbox.mobile_node")

APP_VERSION = "1.0.0"
PLATFORM_ID = "termux-node"

VALID_MODES: tuple[str, ...] = ("peripheral", "server", "dual")
VALID_BACKENDS: tuple[str, ...] = ("agy", "opencode", "claude", "codex", "zcode", "dsh")
DEFAULT_BOT_ID = "default"
_BOT_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")
_PLUGIN_ID_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}$")
_ANSI_ESCAPE_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]|\x1b\][^\x07]*\x07")
_AUTH_URL_RE = re.compile(r"https://[^\s\"'<>)\]]+")
_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")

BACKEND_SPECS: dict[str, dict[str, Any]] = {
    "agy": {
        "id": "agy",
        "display_name": "Antigravity (agy)",
        "bin_name": "agy",
        "oauth_cmd": "agy login --no-browser",
        "install_cmd": "curl -fsSL https://antigravity.google/cli/install.sh | bash",
        "api_key_env": "",
        "api_key_envs": (),
        "auth_check_args": ("login", "--status"),
        "cred_rel_paths": (),
    },
    "opencode": {
        "id": "opencode",
        "display_name": "OpenCode (opencode)",
        "bin_name": "opencode",
        "oauth_cmd": "opencode --standalone auth login",
        "install_cmd": "pkg install -y opencode || curl -fsSL https://opencode.ai/install | bash",
        "api_key_env": "",
        "api_key_envs": (),
        "auth_check_args": ("--standalone", "auth", "list"),
        "cred_rel_paths": (".local/share/opencode/auth.json", ".config/opencode/auth.json"),
    },
    "claude": {
        "id": "claude",
        "display_name": "Claude Code (claude)",
        "bin_name": "claude",
        "oauth_cmd": "claude login",
        "install_cmd": "npm install -g @anthropic-ai/claude-code",
        "api_key_env": "ANTHROPIC_API_KEY",
        "api_key_envs": ("ANTHROPIC_API_KEY",),
        "auth_check_args": ("auth", "status"),
        "cred_rel_paths": (".claude/.credentials.json", ".claude.json"),
    },
    "codex": {
        "id": "codex",
        "display_name": "OpenAI Codex (codex)",
        "bin_name": "codex",
        "oauth_cmd": "codex login",
        "install_cmd": "npm install -g @openai/codex",
        "api_key_env": "OPENAI_API_KEY",
        "api_key_envs": ("OPENAI_API_KEY",),
        "auth_check_args": ("login", "status"),
        "cred_rel_paths": (".codex/auth.json",),
    },
    "zcode": {
        "id": "zcode",
        "display_name": "ZCode (zcode)",
        "bin_name": "zcode",
        "oauth_cmd": "zcode",
        "install_cmd": "npm install -g @zhipu-ai/zcode",
        "api_key_env": "ZHIPU_API_KEY",
        "api_key_envs": ("ZCODE_API_KEY", "ZAI_API_KEY", "ZHIPU_API_KEY"),
        "auth_check_args": (),
        "cred_rel_paths": (".zcode/v2/provider_config.json", ".zcode/auth.json"),
    },
    "dsh": {
        "id": "dsh",
        "display_name": "DeepSeek Harness (dsh)",
        "bin_name": "dsh",
        "oauth_cmd": "",
        "install_cmd": "",
        "api_key_env": "DEEPSEEK_API_KEY",
        "api_key_envs": ("DEEPSEEK_API_KEY",),
        "auth_check_args": (),
        "cred_rel_paths": (".dsh/auth.json", ".dsh/config.json"),
    },
}

AUDIT_RING_CAP = 500
SERVER_LOG_RING_CAP = 200
DEFAULT_HEARTBEAT_INTERVAL_SECS = 20.0
MAX_HTTP_BODY_BYTES = 256 * 1024
WS_MAX_MESSAGE_BYTES = 16 * 1024 * 1024

PACKAGE_DIR = Path(__file__).resolve().parent
REPO_DIR = PACKAGE_DIR.parent
MOBILE_UI_DIR = PACKAGE_DIR / "mobile_ui"

# Exact protocol fallback constants (kept identical to gravbox.android_protocol
# so standalone tests and parallel builds work even before android_protocol loads).
_FALLBACK_DEFAULT_PERMISSIONS: dict[str, bool] = {
    "screen": True,
    "input": True,
    "notify": True,
    "sms": False,
    "camera": False,
    "location": False,
}

_FALLBACK_ACTION_PERMISSION_MAP: dict[str, str | None] = {
    "status": None,
    "shot": "screen",
    "ui": "screen",
    "tap": "input",
    "swipe": "input",
    "type": "input",
    "key": "input",
    "open": "input",
    "clip_set": "input",
    "notify": "notify",
    "clip_get": "notify",
    "sms": "sms",
    "photo": "camera",
    "location": "location",
}

_SECRET_PARAM_KEYS = frozenset(
    {
        "device_token",
        "token",
        "app_secret",
        "secret",
        "password",
        "pair_code",
        "authorization",
        "api_key",
        "anthropic_api_key",
        "openai_api_key",
        "deepseek_api_key",
        "zhipu_api_key",
        "zcode_api_key",
        "zai_api_key",
    }
)


def get_default_permissions() -> dict[str, bool]:
    """Return canonical default permissions (importing from android_protocol if available)."""
    try:
        from gravbox import android_protocol  # type: ignore[import-not-found]

        proto_defaults = getattr(android_protocol, "DEFAULT_PERMISSIONS", None)
        if isinstance(proto_defaults, dict):
            merged = dict(_FALLBACK_DEFAULT_PERMISSIONS)
            for k in _FALLBACK_DEFAULT_PERMISSIONS:
                if k in proto_defaults:
                    merged[k] = bool(proto_defaults[k])
            return merged
    except Exception:
        pass
    return dict(_FALLBACK_DEFAULT_PERMISSIONS)


def get_action_permission_map() -> dict[str, str | None]:
    """Return canonical action -> permission map (importing from android_protocol if available)."""
    try:
        from gravbox import android_protocol  # type: ignore[import-not-found]

        proto_map = getattr(android_protocol, "ACTION_PERMISSION_MAP", None)
        if isinstance(proto_map, dict):
            merged = dict(_FALLBACK_ACTION_PERMISSION_MAP)
            for k, v in proto_map.items():
                merged[str(k)] = None if v is None else str(v)
            return merged
    except Exception:
        pass
    return dict(_FALLBACK_ACTION_PERMISSION_MAP)


def _now_str() -> str:
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _chmod_private(path: Path) -> None:
    if os.name == "posix":
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass


def _atomic_write_text(path: Path, text: str, private: bool = True) -> None:
    """Atomically write UTF-8 text to ``path``, applying ``0600`` on POSIX."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    if os.name == "posix" and private:
        fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(text)
                fh.flush()
                os.fsync(fh.fileno())
        except Exception:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
            raise
    else:
        try:
            with open(tmp, "w", encoding="utf-8") as fh:
                fh.write(text)
                fh.flush()
        except Exception:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
            raise
    os.replace(tmp, path)
    if private:
        _chmod_private(path)


def _atomic_write_json(path: Path, payload: dict[str, Any], private: bool = True) -> None:
    _atomic_write_text(path, json.dumps(payload, ensure_ascii=False, indent=2) + "\n", private=private)


def normalize_ws_url(raw_url: str) -> str:
    """Normalize and validate a WebSocket endpoint URL."""
    url = str(raw_url or "").strip()
    if not url:
        raise ValueError("server_ws_url_required")
    if url.startswith("https://"):
        url = "wss://" + url[len("https://") :]
    elif url.startswith("http://"):
        url = "ws://" + url[len("http://") :]
    parsed = urlparse(url)
    if parsed.scheme not in ("ws", "wss"):
        raise ValueError("invalid_ws_scheme")
    if not parsed.netloc:
        raise ValueError("invalid_ws_host")
    if not parsed.path or parsed.path == "/":
        base = url.rstrip("/")
        if parsed.query:
            base, _, query = url.partition("?")
            url = f"{base.rstrip('/')}/ws?{query}"
        else:
            url = f"{base}/ws"
    return url


def format_pair_code(raw_code: str) -> str:
    """Format user-entered pairing code into canonical ``GB-XXXX-XXXX`` when possible."""
    text = str(raw_code or "").strip().upper()
    if not text:
        raise ValueError("pair_code_required")
    cleaned = re.sub(r"[\s\-_]+", "", text)
    if cleaned.startswith("GB") and len(cleaned) == 10:
        body = cleaned[2:]
        return f"GB-{body[:4]}-{body[4:]}"
    if len(cleaned) == 8:
        return f"GB-{cleaned[:4]}-{cleaned[4:]}"
    return text


def summarize_params(params: Any, max_chars: int = 180) -> str:
    """Produce a safe, secret-redacted single-line summary of command params."""
    if params is None:
        return ""
    if isinstance(params, dict):
        if not params:
            return ""
        parts: list[str] = []
        for k, v in params.items():
            key_str = str(k)
            if key_str.lower() in _SECRET_PARAM_KEYS:
                parts.append(f"{key_str}=[REDACTED]")
                continue
            if isinstance(v, (dict, list)):
                val_str = json.dumps(v, ensure_ascii=False)
            else:
                val_str = str(v)
            if len(val_str) > 64:
                val_str = val_str[:61] + "..."
            parts.append(f"{key_str}={val_str}")
        summary = ", ".join(parts)
    else:
        summary = str(params)
    summary = re.sub(r"[\r\n\t]+", " ", summary).strip()
    if len(summary) > max_chars:
        summary = summary[: max_chars - 3] + "..."
    return summary


def _is_loopback_ws_url(ws_url: str) -> bool:
    try:
        host = (urlparse(ws_url).hostname or "").strip().lower()
    except Exception:
        return False
    return host in ("127.0.0.1", "localhost", "::1")


def _ws_connect_kwargs(ws_url: str) -> dict[str, Any]:
    """Build version-safe kwargs for ``websockets.connect`` across v12-v16+."""
    import websockets

    kwargs: dict[str, Any] = {
        "open_timeout": 10,
        "ping_interval": 20,
        "ping_timeout": 20,
        "close_timeout": 5,
        "max_size": WS_MAX_MESSAGE_BYTES,
    }
    try:
        sig = inspect.signature(websockets.connect)
        if "proxy" in sig.parameters and _is_loopback_ws_url(ws_url):
            # websockets v15+ enables system proxy auto-detection by default;
            # disable it for loopback targets so local VPN/HTTP_PROXY never hijacks ws://127.0.0.1.
            kwargs["proxy"] = None
    except Exception:
        pass
    return kwargs


def is_termux_env() -> bool:
    if os.environ.get("TERMUX_VERSION"):
        return True
    prefix = os.environ.get("PREFIX", "")
    if "com.termux" in prefix:
        return True
    try:
        return Path("/data/data/com.termux").exists()
    except OSError:
        return False


def probe_environment() -> dict[str, Any]:
    """Check Termux, ADB, websockets, LocalAndroidDriver, and optional legacy CLI readiness."""
    termux_flag = is_termux_env()
    termux_api_cmds = (
        "termux-battery-status",
        "termux-notification-list",
        "termux-clipboard-get",
        "termux-sms-list",
        "termux-camera-photo",
        "termux-location",
    )
    available_termux_cmds = [c for c in termux_api_cmds if shutil.which(c)]
    adb_bin = shutil.which("adb")
    adb_connected = False
    adb_device_count = 0
    if adb_bin:
        try:
            proc = subprocess.run(
                [adb_bin, "devices"],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=4.0,
                check=False,
            )
            if proc.returncode == 0:
                lines = [ln.strip() for ln in proc.stdout.splitlines()[1:] if ln.strip()]
                ready = [ln for ln in lines if ln.endswith("\tdevice") or " device" in ln]
                adb_device_count = len(ready)
                adb_connected = adb_device_count > 0
        except Exception:
            adb_connected = False

    ws_available = False
    try:
        import websockets  # noqa: F401

        ws_available = True
    except Exception:
        ws_available = False

    driver_available = False
    try:
        from gravbox.android_driver import LocalAndroidDriver  # type: ignore[import-not-found]  # noqa: F401

        driver_available = True
    except Exception:
        driver_available = False

    return {
        "is_termux": termux_flag,
        "termux_api_ready": len(available_termux_cmds) > 0,
        "termux_api_commands": available_termux_cmds,
        "adb_installed": bool(adb_bin),
        "adb_connected": adb_connected,
        "adb_device_count": adb_device_count,
        "websockets_ready": ws_available,
        "local_driver_ready": driver_available,
        "platform": sys.platform,
        "python_version": platform.python_version(),
    }


def _run_cmd_no_leak(
    cmd: list[str],
    timeout: float = 2.0,
    env: dict[str, str] | None = None,
) -> tuple[int, str]:
    """Run a short-lived CLI wrapper and kill its whole process group on timeout.

    Uses an unbuffered temporary file for stdout rather than a pipe so an orphaned
    grandchild process inheriting stdout can never deadlock ``wait()`` / ``communicate()``,
    and kills the full process group on timeout to avoid Termux Phantom Process leaks.
    """
    with tempfile.TemporaryFile(mode="w+b") as out_fh:
        popen_kwargs: dict[str, Any] = {
            "stdin": subprocess.DEVNULL,
            "stdout": out_fh,
            "stderr": subprocess.DEVNULL,
        }
        if env is not None:
            popen_kwargs["env"] = env
        if os.name == "posix":
            popen_kwargs["start_new_session"] = True
        proc = subprocess.Popen(cmd, **popen_kwargs)
        try:
            rc = proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            try:
                if os.name == "posix" and hasattr(os, "killpg"):
                    os.killpg(proc.pid, signal.SIGKILL)
                else:
                    proc.kill()
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
            try:
                proc.wait(timeout=0.5)
            except Exception:
                pass
            return -1, ""
        out_fh.seek(0)
        raw = out_fh.read(65536)
        return rc or 0, raw.decode("utf-8", errors="replace")


def _read_sysfs_battery(
    base_path: Path = Path("/sys/class/power_supply/battery"),
) -> tuple[int | None, bool | None]:
    """Read battery percentage and charging flag natively from Linux/Android sysfs."""
    battery: int | None = None
    charging: bool | None = None
    try:
        cap_file = base_path / "capacity"
        if cap_file.is_file():
            raw_cap = cap_file.read_text(encoding="utf-8", errors="ignore").strip()
            if raw_cap:
                battery = max(0, min(100, int(float(raw_cap))))
    except Exception:
        battery = None
    try:
        status_file = base_path / "status"
        if status_file.is_file():
            status_val = status_file.read_text(encoding="utf-8", errors="ignore").strip().upper()
            if status_val in ("CHARGING", "FULL"):
                charging = True
            elif status_val in ("DISCHARGING", "NOT CHARGING"):
                charging = False
    except Exception:
        charging = None
    return battery, charging


def collect_device_telemetry() -> dict[str, Any]:
    """Best-effort, non-fatal telemetry collection for status_update payloads."""
    battery, charging = _read_sysfs_battery()
    screen_size: list[int] = []
    foreground_app = ""

    if battery is None:
        battery_cmd = shutil.which("termux-battery-status")
        if battery_cmd:
            try:
                rc, out = _run_cmd_no_leak([battery_cmd], timeout=2.0)
                if rc == 0 and out.strip():
                    info = json.loads(out)
                    if isinstance(info, dict):
                        pct = info.get("percentage")
                        if isinstance(pct, (int, float)):
                            battery = max(0, min(100, int(pct)))
                        status_val = str(info.get("status", "")).upper()
                        plugged = str(info.get("plugged", "")).upper()
                        if status_val:
                            charging = status_val == "CHARGING" or (plugged not in ("", "UNPLUGGED"))
            except Exception:
                pass

    return {
        "battery": battery,
        "charging": charging,
        "screen_size": screen_size,
        "foreground_app": foreground_app,
    }


class _FallbackAndroidDriver:
    """Clean fallback stub used when ``gravbox.android_driver`` is not yet installed."""

    def execute(
        self,
        action: str,
        params: dict[str, Any] | None = None,
        permissions: dict[str, bool] | None = None,
        paused: bool = False,
    ) -> dict[str, Any]:
        if paused:
            return {"ok": False, "code": 403, "error": "paused_by_device"}
        action_map = get_action_permission_map()
        req_perm = action_map.get(action)
        if action not in action_map:
            return {"ok": False, "code": 501, "error": f"unsupported_action:{action}"}
        if req_perm is not None and permissions is not None and not bool(permissions.get(req_perm, False)):
            return {"ok": False, "code": 403, "error": f"permission_disabled_on_device:{req_perm}"}
        if action == "status":
            telemetry = collect_device_telemetry()
            return {
                "ok": True,
                "data": {
                    "platform": PLATFORM_ID,
                    "app_version": APP_VERSION,
                    "driver": "fallback_stub",
                    **telemetry,
                },
            }
        return {
            "ok": False,
            "code": 501,
            "error": f"local_driver_unavailable:{action}",
        }


def load_local_driver() -> Any:
    """Lazily load ``gravbox.android_driver.LocalAndroidDriver``, falling back cleanly."""
    try:
        from gravbox.android_driver import LocalAndroidDriver  # type: ignore[import-not-found]

        return LocalAndroidDriver()
    except Exception:
        return _FallbackAndroidDriver()


class AuditLog:
    """Thread-safe JSONL audit log with a ring cap of 500 entries and ``0600`` mode."""

    def __init__(self, path: Path, cap: int = AUDIT_RING_CAP) -> None:
        self.path = path
        self.cap = max(10, int(cap))
        self._lock = threading.Lock()
        self._entries: collections.deque[dict[str, Any]] = collections.deque(maxlen=self.cap)
        self._file_line_count = 0
        self._load()

    def _load(self) -> None:
        if not self.path.is_file():
            return
        loaded: list[dict[str, Any]] = []
        try:
            with open(self.path, "r", encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    text = line.strip()
                    if not text:
                        continue
                    try:
                        obj = json.loads(text)
                        if isinstance(obj, dict):
                            loaded.append(obj)
                    except json.JSONDecodeError:
                        continue
        except OSError:
            return
        self._file_line_count = len(loaded)
        for item in loaded[-self.cap :]:
            self._entries.append(item)
        if self._file_line_count > self.cap:
            self._rewrite_locked()

    def _rewrite_locked(self) -> None:
        lines = [json.dumps(item, ensure_ascii=False) for item in self._entries]
        content = ("\n".join(lines) + "\n") if lines else ""
        _atomic_write_text(self.path, content, private=True)
        self._file_line_count = len(self._entries)

    def record(
        self,
        *,
        action: str,
        params: Any = None,
        status: str = "ok",
        duration_ms: int = 0,
        error: str = "",
        req_id: str = "",
        source: str = "remote",
    ) -> dict[str, Any]:
        """Record an audit entry and persist to JSONL."""
        norm_status = status if status in ("ok", "blocked", "error") else "error"
        entry: dict[str, Any] = {
            "timestamp": _now_str(),
            "epoch": round(time.time(), 3),
            "req_id": str(req_id or ""),
            "source": str(source or "remote"),
            "action": str(action or ""),
            "params": summarize_params(params),
            "ok": norm_status == "ok",
            "blocked": norm_status == "blocked",
            "status": norm_status,
            "duration_ms": max(0, int(duration_ms)),
            "error": str(error or ""),
        }
        line = json.dumps(entry, ensure_ascii=False) + "\n"
        with self._lock:
            self._entries.append(entry)
            self._file_line_count += 1
            self.path.parent.mkdir(parents=True, exist_ok=True)
            if self._file_line_count > self.cap or not self.path.exists():
                self._rewrite_locked()
            else:
                try:
                    if os.name == "posix":
                        fd = os.open(str(self.path), os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
                        with os.fdopen(fd, "a", encoding="utf-8") as fh:
                            fh.write(line)
                    else:
                        with open(self.path, "a", encoding="utf-8") as fh:
                            fh.write(line)
                    _chmod_private(self.path)
                except OSError:
                    self._rewrite_locked()
        return entry

    def recent(self, limit: int = 100) -> list[dict[str, Any]]:
        """Return up to ``limit`` newest entries (newest first)."""
        lim = max(1, min(self.cap, int(limit)))
        with self._lock:
            items = list(self._entries)
        items.reverse()
        return items[:lim]

    def total(self) -> int:
        with self._lock:
            return len(self._entries)

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()
            self._rewrite_locked()


def _parse_env_file(path: Path) -> dict[str, str]:
    """Parse a simple KEY=VALUE `.env` file safely (never logs values)."""
    if not path.is_file():
        return {}
    out: dict[str, str] = {}
    try:
        for raw_line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#"):
                continue
            if line.startswith("export "):
                line = line[7:].strip()
            if "=" not in line:
                continue
            key, val = line.split("=", 1)
            key = key.strip()
            val = val.strip()
            if not key or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key):
                continue
            if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
                val = val[1:-1]
            out[key] = val
    except OSError:
        return {}
    return out


def _upsert_env_secret(path: Path, key: str, value: str) -> None:
    """Atomically set or update ``KEY=VALUE`` in a ``0600`` `.env` file."""
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key):
        raise ValueError(f"invalid_env_key:{key}")
    clean_val = str(value).strip()
    if any(ch in clean_val for ch in ("\r", "\n", "\x00")):
        raise ValueError("invalid_env_value")
    existing_lines: list[str] = []
    if path.is_file():
        try:
            existing_lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            existing_lines = []
    new_lines: list[str] = []
    replaced = False
    key_prefix = f"{key}="
    export_prefix = f"export {key}="
    for ln in existing_lines:
        stripped = ln.strip()
        if stripped.startswith(key_prefix) or stripped.startswith(export_prefix):
            if not replaced:
                new_lines.append(f"{key}={clean_val}")
                replaced = True
            continue
        new_lines.append(ln)
    if not replaced:
        new_lines.append(f"{key}={clean_val}")
    _atomic_write_text(path, "\n".join(new_lines) + "\n", private=True)


def _resolve_backend_bin(bin_name: str) -> str:
    home = Path.home()
    candidates: list[Path] = [home / ".local" / "bin" / bin_name]
    prefix = (os.environ.get("PREFIX") or "").strip()
    if prefix:
        candidates.append(Path(prefix) / "bin" / bin_name)
    candidates.append(Path("/usr/local/bin") / bin_name)
    for cand in candidates:
        try:
            if cand.is_file():
                return str(cand)
        except OSError:
            continue
    found = shutil.which(bin_name)
    return found or ""


def _probe_single_backend(
    backend_id: str,
    env_values: dict[str, str],
    *,
    run_cli_check: bool = True,
) -> dict[str, Any]:
    spec = BACKEND_SPECS[backend_id]
    bin_path = _resolve_backend_bin(spec["bin_name"])
    installed = bool(bin_path)

    api_key_envs: tuple[str, ...] = spec["api_key_envs"]
    has_api_key = False
    for k in api_key_envs:
        if (os.environ.get(k) or "").strip() or (env_values.get(k) or "").strip():
            has_api_key = True
            break

    auth_ready = False
    auth_status = "not_installed" if not installed else "unknown"
    auth_detail = ""
    logged_in_email = ""

    if has_api_key:
        auth_ready = True
        auth_status = "api_key"
        auth_detail = "API Key configured"

    if not auth_ready:
        home = Path.home()
        for rel in spec["cred_rel_paths"]:
            try:
                if (home / rel).is_file():
                    auth_ready = True
                    auth_status = "ready"
                    auth_detail = f"~/{rel}"
                    break
            except OSError:
                continue

    if installed and not auth_ready and run_cli_check and spec["auth_check_args"]:
        check_env = os.environ.copy()
        check_env.update(env_values)
        rc, out = _run_cmd_no_leak([bin_path, *spec["auth_check_args"]], timeout=1.5, env=check_env)
        clean_out = _ANSI_ESCAPE_RE.sub("", out or "").strip()
        email_m = _EMAIL_RE.search(clean_out)
        if email_m:
            logged_in_email = email_m.group(0)
        if backend_id == "opencode":
            # OpenCode prints configured providers; even unauthenticated, free models may work
            if rc == 0 and clean_out and "no credentials" not in clean_out.lower() and "0 credentials" not in clean_out.lower():
                auth_ready = True
                auth_status = "ready"
                auth_detail = logged_in_email or "OAuth / Provider ready"
            else:
                auth_status = "unauthenticated"
                auth_detail = "Not logged in (free models may still work)"
        elif rc == 0:
            auth_ready = True
            auth_status = "ready"
            auth_detail = logged_in_email or "Logged in"
        elif rc == -1:
            auth_status = "unknown"
            auth_detail = "Auth check timed out"
        else:
            auth_status = "unauthenticated"
            auth_detail = "Not logged in"
    elif installed and not auth_ready:
        auth_status = "unauthenticated"
        auth_detail = "API Key or login required"

    return {
        "id": backend_id,
        "display_name": spec["display_name"],
        "installed": installed,
        "bin_path": bin_path,
        "auth_ready": auth_ready,
        "auth_status": auth_status,
        "auth_detail": auth_detail,
        "email": logged_in_email,
        "has_api_key": has_api_key,
        "api_key_env": spec["api_key_env"],
        "oauth_cmd": spec["oauth_cmd"],
        "install_cmd": spec["install_cmd"],
    }


def _extract_ast_str(node: ast.AST, mod_consts: dict[str, str] | None = None) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.Name) and mod_consts and node.id in mod_consts:
        return mod_consts[node.id]
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left = _extract_ast_str(node.left, mod_consts)
        right = _extract_ast_str(node.right, mod_consts)
        if left is not None and right is not None:
            return left + right
    return None


def _extract_ast_str_list(node: ast.AST) -> list[str]:
    if isinstance(node, (ast.Set, ast.List, ast.Tuple)):
        out: list[str] = []
        for elt in node.elts:
            s = _extract_ast_str(elt)
            if s and s.strip():
                out.append(s.strip())
        return sorted(set(out))
    return []


def _parse_plugin_file_metadata(path: Path, default_id: str) -> dict[str, Any]:
    """Safely inspect a GravBox plugin `.py` file via AST without executing it."""
    meta: dict[str, Any] = {
        "id": default_id,
        "name": default_id,
        "version": "1.0.0",
        "scope": "owner",
        "commands": [],
        "description": "",
        "has_agent_instructions": False,
    }
    try:
        src = path.read_text(encoding="utf-8", errors="replace")
        tree = ast.parse(src, filename=str(path))
    except Exception:
        return meta

    mod_consts: dict[str, str] = {}
    for top in tree.body:
        if isinstance(top, ast.Assign) and len(top.targets) == 1 and isinstance(top.targets[0], ast.Name):
            s = _extract_ast_str(top.value, mod_consts)
            if s is not None:
                mod_consts[top.targets[0].id] = s

    for node in tree.body:
        if not isinstance(node, ast.ClassDef):
            continue
        is_plugin_cls = False
        for base in node.bases:
            if isinstance(base, ast.Name) and base.id == "GravBoxPlugin":
                is_plugin_cls = True
            elif isinstance(base, ast.Attribute) and base.attr == "GravBoxPlugin":
                is_plugin_cls = True
        if not is_plugin_cls:
            continue
        for stmt in node.body:
            target_name: str | None = None
            val_node: ast.AST | None = None
            if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1 and isinstance(stmt.targets[0], ast.Name):
                target_name = stmt.targets[0].id
                val_node = stmt.value
            elif isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name) and stmt.value is not None:
                target_name = stmt.target.id
                val_node = stmt.value
            if not target_name or val_node is None:
                continue
            if target_name == "name":
                s = _extract_ast_str(val_node, mod_consts)
                if s and s.strip():
                    meta["name"] = s.strip()
            elif target_name == "version":
                s = _extract_ast_str(val_node, mod_consts)
                if s and s.strip():
                    meta["version"] = s.strip()
            elif target_name == "description":
                s = _extract_ast_str(val_node, mod_consts)
                if s is not None:
                    meta["description"] = s.strip()
            elif target_name == "scope":
                s = _extract_ast_str(val_node, mod_consts)
                if s and s.strip().lower() in ("owner", "all"):
                    meta["scope"] = s.strip().lower()
            elif target_name == "commands":
                meta["commands"] = _extract_ast_str_list(val_node)
            elif target_name == "agent_instructions":
                s = _extract_ast_str(val_node, mod_consts)
                if s and s.strip():
                    meta["has_agent_instructions"] = True
        break
    return meta


def _is_secret_key(key: str) -> bool:
    low = str(key or "").strip().lower()
    if low in _SECRET_PARAM_KEYS:
        return True
    return any(tok in low for tok in ("secret", "token", "password", "api_key", "apikey"))


def _redact_plugin_config(obj: Any) -> Any:
    if isinstance(obj, dict):
        out: dict[str, Any] = {}
        for k, v in obj.items():
            if _is_secret_key(str(k)):
                out[str(k)] = "[REDACTED]" if v else ""
            else:
                out[str(k)] = _redact_plugin_config(v)
        return out
    if isinstance(obj, list):
        return [_redact_plugin_config(x) for x in obj]
    return obj


def _merge_plugin_config_preserving_redacted(existing: Any, incoming: dict[str, Any]) -> dict[str, Any]:
    prev = existing if isinstance(existing, dict) else {}
    out: dict[str, Any] = {}
    for k, v in incoming.items():
        ks = str(k)
        if _is_secret_key(ks) and v == "[REDACTED]" and ks in prev:
            out[ks] = prev[ks]
        elif isinstance(v, dict) and isinstance(prev.get(ks), dict):
            out[ks] = _merge_plugin_config_preserving_redacted(prev[ks], v)
        else:
            out[ks] = v
    return out


class _AuthSession:
    """Managed background CLI OAuth login session (captures auth URL & accepts callback code)."""

    def __init__(self, session_id: str, backend: str, proc: subprocess.Popen[bytes], master_fd: int | None = None) -> None:
        self.session_id = session_id
        self.backend = backend
        self.proc = proc
        self.master_fd = master_fd
        self.created_at = time.monotonic()
        self.lines: collections.deque[str] = collections.deque(maxlen=120)
        self.auth_url: str = ""
        self.email: str = ""
        self.lock = threading.Lock()


class LocalAuthSessionManager:
    """Runs OAuth CLI login sessions cleanly so the native App can open the browser & paste codes."""

    _OAUTH_ARGV: dict[str, tuple[str, ...]] = {
        "agy": ("login", "--no-browser"),
        "claude": ("login",),
        "codex": ("login",),
        "opencode": ("--standalone", "auth", "login"),
    }

    def __init__(self, server_mgr: LocalServerManager) -> None:
        self._server_mgr = server_mgr
        self._lock = threading.RLock()
        self._sessions: dict[str, _AuthSession] = {}

    def _cleanup_stale_locked(self) -> None:
        now = time.monotonic()
        stale = [sid for sid, s in self._sessions.items() if (now - s.created_at) > 300.0]
        for sid in stale:
            sess = self._sessions.pop(sid, None)
            if sess is not None:
                self._terminate_session(sess)

    def _terminate_session(self, sess: _AuthSession) -> None:
        try:
            if sess.proc.poll() is None:
                if os.name == "posix" and hasattr(os, "killpg"):
                    try:
                        os.killpg(sess.proc.pid, signal.SIGTERM)
                    except Exception:
                        sess.proc.terminate()
                else:
                    sess.proc.terminate()
                try:
                    sess.proc.wait(timeout=2.0)
                except subprocess.TimeoutExpired:
                    sess.proc.kill()
        except Exception:
            pass
        if sess.proc.stdin is not None:
            try:
                sess.proc.stdin.close()
            except Exception:
                pass
        if sess.master_fd is not None:
            try:
                os.close(sess.master_fd)
            except OSError:
                pass
            sess.master_fd = None

    def _ingest_text(self, sess: _AuthSession, text: str) -> None:
        cleaned = _ANSI_ESCAPE_RE.sub("", text).replace("\r", "\n")
        for raw_ln in cleaned.splitlines():
            ln = raw_ln.strip()
            if not ln:
                continue
            with sess.lock:
                sess.lines.append(ln[:300])
                if not sess.auth_url:
                    um = _AUTH_URL_RE.search(ln)
                    if um:
                        sess.auth_url = um.group(0).rstrip(".,;:")
                em = _EMAIL_RE.search(ln)
                if em and "example.com" not in em.group(0).lower():
                    sess.email = em.group(0)

    def _read_pty_loop(self, sess: _AuthSession, fd: int) -> None:
        try:
            while True:
                try:
                    chunk = os.read(fd, 4096)
                except OSError:
                    break
                if not chunk:
                    break
                self._ingest_text(sess, chunk.decode("utf-8", errors="replace"))
        finally:
            self._server_mgr.invalidate_backends_cache()

    def _read_pipe_loop(self, sess: _AuthSession) -> None:
        stream = sess.proc.stdout
        if stream is None:
            return
        try:
            for raw in stream:
                self._ingest_text(sess, raw.decode("utf-8", errors="replace"))
        except Exception:
            pass
        finally:
            try:
                stream.close()
            except Exception:
                pass
            self._server_mgr.invalidate_backends_cache()

    def start(self, backend: str, cmd_override: list[str] | None = None) -> dict[str, Any]:
        be = str(backend or "").strip().lower()
        if be not in VALID_BACKENDS:
            raise ValueError(f"invalid_backend:{be}")

        if cmd_override is not None:
            argv = list(cmd_override)
        else:
            args = self._OAUTH_ARGV.get(be)
            if not args:
                raise ValueError(f"oauth_not_supported:{be}")
            bin_path = _resolve_backend_bin(BACKEND_SPECS[be]["bin_name"])
            if not bin_path:
                raise FileNotFoundError(f"cli_not_installed:{be}")
            argv = [bin_path, *args]

        env = os.environ.copy()
        env["NO_COLOR"] = "1"
        env["TERM"] = "dumb"
        env["BROWSER"] = "true"

        master_fd: int | None = None
        slave_fd: int | None = None
        use_pty = False
        if os.name == "posix" and cmd_override is None:
            try:
                import pty

                master_fd, slave_fd = pty.openpty()
                use_pty = True
            except Exception:
                master_fd = None
                slave_fd = None

        try:
            if use_pty and master_fd is not None and slave_fd is not None:
                proc = subprocess.Popen(
                    argv,
                    stdin=slave_fd,
                    stdout=slave_fd,
                    stderr=slave_fd,
                    env=env,
                    start_new_session=True,
                )
                os.close(slave_fd)
                slave_fd = None
            else:
                popen_kw: dict[str, Any] = {
                    "stdin": subprocess.PIPE,
                    "stdout": subprocess.PIPE,
                    "stderr": subprocess.STDOUT,
                    "env": env,
                }
                if os.name == "posix":
                    popen_kw["start_new_session"] = True
                proc = subprocess.Popen(argv, **popen_kw)
        except Exception as exc:
            if slave_fd is not None:
                try:
                    os.close(slave_fd)
                except OSError:
                    pass
            if master_fd is not None:
                try:
                    os.close(master_fd)
                except OSError:
                    pass
            raise RuntimeError(f"auth_spawn_failed:{exc}") from exc

        sid = f"auth_{uuid.uuid4().hex[:12]}"
        sess = _AuthSession(sid, be, proc, master_fd=master_fd)
        with self._lock:
            self._cleanup_stale_locked()
            # Cancel any previous session for the same backend
            for old_sid in [k for k, v in self._sessions.items() if v.backend == be]:
                old = self._sessions.pop(old_sid, None)
                if old is not None:
                    self._terminate_session(old)
            self._sessions[sid] = sess

        if use_pty and master_fd is not None:
            threading.Thread(target=self._read_pty_loop, args=(sess, master_fd), daemon=True).start()
        else:
            threading.Thread(target=self._read_pipe_loop, args=(sess,), daemon=True).start()

        # Brief settle so fast CLIs emit the OAuth URL on the very first response
        deadline = time.monotonic() + 0.8
        while time.monotonic() < deadline:
            with sess.lock:
                if sess.auth_url or sess.proc.poll() is not None:
                    break
            time.sleep(0.05)

        return self.status(sid)

    def status(self, session_id: str) -> dict[str, Any]:
        sid = str(session_id or "").strip()
        with self._lock:
            sess = self._sessions.get(sid)
        if sess is None:
            raise FileNotFoundError(f"auth_session_not_found:{sid}")
        rc = sess.proc.poll()
        running = rc is None
        with sess.lock:
            lines = list(sess.lines)
            auth_url = sess.auth_url
            email = sess.email
        auth_ready = (not running and rc == 0)
        return {
            "ok": True,
            "session_id": sid,
            "backend": sess.backend,
            "running": running,
            "exit_code": rc,
            "auth_url": auth_url,
            "email": email,
            "auth_ready": auth_ready,
            "lines": lines[-40:],
        }

    def submit_code(self, session_id: str, code: str) -> dict[str, Any]:
        sid = str(session_id or "").strip()
        clean_code = str(code or "").strip()
        if not clean_code or any(ch in clean_code for ch in ("\r", "\n", "\x00")):
            raise ValueError("invalid_auth_code")
        with self._lock:
            sess = self._sessions.get(sid)
        if sess is None:
            raise FileNotFoundError(f"auth_session_not_found:{sid}")
        if sess.proc.poll() is not None:
            return self.status(sid)

        payload = (clean_code + "\n").encode("utf-8")
        try:
            if sess.master_fd is not None:
                os.write(sess.master_fd, payload)
            elif sess.proc.stdin is not None:
                sess.proc.stdin.write(payload)
                sess.proc.stdin.flush()
        except Exception as exc:
            raise RuntimeError(f"auth_submit_failed:{exc}") from exc

        # Wait briefly for completion
        deadline = time.monotonic() + 1.5
        while time.monotonic() < deadline and sess.proc.poll() is None:
            time.sleep(0.08)
        self._server_mgr.invalidate_backends_cache()
        return self.status(sid)

    def cancel(self, session_id: str) -> dict[str, Any]:
        sid = str(session_id or "").strip()
        with self._lock:
            sess = self._sessions.pop(sid, None)
        if sess is not None:
            self._terminate_session(sess)
        return {"ok": True, "session_id": sid, "cancelled": True}

    def close_all(self) -> None:
        with self._lock:
            items = list(self._sessions.values())
            self._sessions.clear()
        for sess in items:
            self._terminate_session(sess)


class _BotRuntime:
    """Runtime process handle and 200-line log ring for one managed local bot."""

    def __init__(self, log_cap: int = SERVER_LOG_RING_CAP) -> None:
        self.proc: subprocess.Popen[str] | None = None
        self.started_at: float | None = None
        self.logs: collections.deque[str] = collections.deque(maxlen=max(20, int(log_cap)))
        self.reader_thread: threading.Thread | None = None
        self.needs_restart: bool = False


class LocalServerManager:
    """Manages one or more local Mode B ``bot.py`` instances, backend auth checks, and plugins."""

    def __init__(self, base_dir: Path, log_cap: int = SERVER_LOG_RING_CAP) -> None:
        self.base_dir = base_dir
        self._log_cap = max(20, int(log_cap))
        self._lock = threading.RLock()
        self._runtimes: dict[str, _BotRuntime] = {DEFAULT_BOT_ID: _BotRuntime(self._log_cap)}
        self._backends_cache_ts: dict[str, float] = {}
        self._backends_cache: dict[str, list[dict[str, Any]]] = {}

    @property
    def config_path(self) -> Path:
        return self.base_dir / "config.json"

    @property
    def bot_script_path(self) -> Path:
        return self.base_dir / "bot.py"

    @property
    def bots_root_dir(self) -> Path:
        return self.base_dir / "bots"

    @property
    def registry_path(self) -> Path:
        return self.base_dir / "mobile_bots.json"

    def _normalize_bot_id(self, bot_id: str | None) -> str:
        raw = str(bot_id or DEFAULT_BOT_ID).strip().lower()
        if not raw or raw == DEFAULT_BOT_ID:
            return DEFAULT_BOT_ID
        if not _BOT_ID_RE.fullmatch(raw):
            raise ValueError(f"invalid_bot_id:{raw}")
        return raw

    def bot_dir(self, bot_id: str | None = DEFAULT_BOT_ID) -> Path:
        bid = self._normalize_bot_id(bot_id)
        if bid == DEFAULT_BOT_ID:
            return self.base_dir
        return self.bots_root_dir / bid

    def bot_config_path(self, bot_id: str | None = DEFAULT_BOT_ID) -> Path:
        return self.bot_dir(bot_id) / "config.json"

    def bot_env_path(self, bot_id: str | None = DEFAULT_BOT_ID) -> Path:
        return self.bot_dir(bot_id) / ".env"

    def _get_runtime(self, bot_id: str) -> _BotRuntime:
        with self._lock:
            rt = self._runtimes.get(bot_id)
            if rt is None:
                rt = _BotRuntime(self._log_cap)
                self._runtimes[bot_id] = rt
            return rt

    def _load_registry(self) -> dict[str, dict[str, Any]]:
        if not self.registry_path.is_file():
            return {}
        try:
            raw = json.loads(self.registry_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                bots = raw.get("bots")
                if isinstance(bots, dict):
                    return {str(k): dict(v) for k, v in bots.items() if isinstance(v, dict)}
        except Exception:
            pass
        return {}

    def _save_registry(self, bots_meta: dict[str, dict[str, Any]]) -> None:
        _atomic_write_json(self.registry_path, {"bots": bots_meta}, private=True)

    def _all_bot_ids(self) -> list[str]:
        ids: list[str] = [DEFAULT_BOT_ID]
        reg = self._load_registry()
        for bid in reg:
            if bid != DEFAULT_BOT_ID and _BOT_ID_RE.fullmatch(bid) and bid not in ids:
                ids.append(bid)
        if self.bots_root_dir.is_dir():
            for child in sorted(self.bots_root_dir.iterdir()):
                if child.is_dir() and _BOT_ID_RE.fullmatch(child.name) and child.name != DEFAULT_BOT_ID:
                    if child.name not in ids and (child / "config.json").is_file():
                        ids.append(child.name)
        return ids

    def _append_log(self, line: str, bot_id: str = DEFAULT_BOT_ID) -> None:
        cleaned = line.rstrip("\r\n")
        if not cleaned:
            return
        with self._lock:
            self._get_runtime(bot_id).logs.append(cleaned)

    def _read_stream(self, proc: subprocess.Popen[str], bot_id: str) -> None:
        stream = proc.stdout
        if stream is None:
            return
        try:
            for line in stream:
                self._append_log(line, bot_id=bot_id)
        except Exception:
            pass
        finally:
            try:
                stream.close()
            except Exception:
                pass
            rc = proc.poll()
            if rc is not None:
                self._append_log(f"[mobile_node:{bot_id}] bot.py exited with code {rc}", bot_id=bot_id)

    def read_raw_config(self, bot_id: str | None = DEFAULT_BOT_ID) -> dict[str, Any]:
        cfg_path = self.bot_config_path(bot_id)
        if not cfg_path.is_file():
            return {}
        try:
            data = json.loads(cfg_path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def _bot_display_name(self, bot_id: str, raw: dict[str, Any], reg: dict[str, dict[str, Any]]) -> str:
        meta = reg.get(bot_id) or {}
        name = str(meta.get("name") or "").strip()
        if name:
            return name
        gb = raw.get("group_bus") if isinstance(raw.get("group_bus"), dict) else {}
        handle = str(gb.get("bot_handle") or "").strip()
        if handle:
            return handle
        if bot_id == DEFAULT_BOT_ID:
            return "Primary Bot"
        return bot_id

    def _effective_env_for_bot(self, bot_id: str) -> dict[str, str]:
        merged = _parse_env_file(self.base_dir / ".env")
        if bot_id != DEFAULT_BOT_ID:
            merged.update(_parse_env_file(self.bot_env_path(bot_id)))
        return merged

    def _has_api_key_for_backend(self, bot_id: str, backend: str) -> bool:
        spec = BACKEND_SPECS.get(backend)
        if not spec or not spec["api_key_envs"]:
            return False
        env_vals = self._effective_env_for_bot(bot_id)
        return any((os.environ.get(k) or "").strip() or (env_vals.get(k) or "").strip() for k in spec["api_key_envs"])

    def _resolve_peripheral_trusted(self, bid: str, raw: dict[str, Any]) -> bool:
        """Resolve effective peripheral trust: explicit peripherals.access -> android_gateway.enabled -> default bot."""
        periph = raw.get("peripherals") if isinstance(raw.get("peripherals"), dict) else {}
        access = str(periph.get("access") or "").strip().lower()
        if access == "trusted":
            return True
        if access in ("internal", "internal_only"):
            return False
        ag_raw = raw.get("android_gateway") if isinstance(raw.get("android_gateway"), dict) else {}
        if bool(ag_raw.get("enabled", False)):
            return True
        return bid == DEFAULT_BOT_ID

    def get_redacted_config(self, bot_id: str | None = DEFAULT_BOT_ID) -> dict[str, Any]:
        """Return safe Mode B server configuration — NEVER includes ``app_secret`` or ``api_key``."""
        bid = self._normalize_bot_id(bot_id)
        raw = self.read_raw_config(bid)
        reg = self._load_registry()
        ag_raw = raw.get("android_gateway") if isinstance(raw.get("android_gateway"), dict) else {}
        gb_raw = raw.get("group_bus") if isinstance(raw.get("group_bus"), dict) else {}
        p_raw = raw.get("plugins") if isinstance(raw.get("plugins"), dict) else {}
        secret_val = str(raw.get("app_secret") or "").strip()
        owner_ids = raw.get("owner_open_ids")
        if not isinstance(owner_ids, list):
            owner_ids = []
        raw_aliases = raw.get("bot_aliases")
        if not isinstance(raw_aliases, list):
            raw_aliases = []
        backend = str(raw.get("backend") or "agy").strip().lower()
        if backend not in VALID_BACKENDS:
            backend = "agy"
        return {
            "bot_id": bid,
            "name": self._bot_display_name(bid, raw, reg),
            "bot_handle": str(gb_raw.get("bot_handle") or "").strip(),
            "bot_aliases": [str(x).strip() for x in raw_aliases if str(x).strip()],
            "sandbox_mode": str(raw.get("sandbox_mode") or "local"),
            "backend": backend,
            "app_id": str(raw.get("app_id") or ""),
            "has_app_secret": bool(secret_val),
            "has_api_key": self._has_api_key_for_backend(bid, backend),
            "api_key_env": BACKEND_SPECS[backend]["api_key_env"],
            "unified_brain": bool(raw.get("unified_brain", False)),
            "peripheral_trusted": self._resolve_peripheral_trusted(bid, raw),
            "owner_open_ids": [str(x).strip() for x in owner_ids if str(x).strip()],
            "android_gateway": {
                "enabled": bool(ag_raw.get("enabled", False)),
                "host": str(ag_raw.get("host") or "127.0.0.1"),
                "port": int(ag_raw.get("port") or 8766),
                "rpc_port": int(ag_raw.get("rpc_port") or 8767),
                "public_ws_url": str(ag_raw.get("public_ws_url") or ""),
                "data_dir": str(ag_raw.get("data_dir") or ""),
            },
            "plugins": {
                "agent_discovery": bool(p_raw.get("agent_discovery", True)),
                "disabled": [str(x).strip() for x in (p_raw.get("disabled") or []) if str(x).strip()],
            },
        }

    def save_config(self, updates: dict[str, Any], bot_id: str | None = DEFAULT_BOT_ID) -> dict[str, Any]:
        """Persist Mode B ``config.json`` with ``sandbox_mode='local'`` and secret preservation."""
        if not isinstance(updates, dict):
            raise ValueError("invalid_config_payload")
        bid = self._normalize_bot_id(updates.get("bot_id") if bot_id == DEFAULT_BOT_ID and "bot_id" in updates else bot_id)
        bdir = self.bot_dir(bid)
        bdir.mkdir(parents=True, exist_ok=True)
        cfg_path = self.bot_config_path(bid)

        existing = self.read_raw_config(bid)
        cfg = dict(existing)

        # Always enforce Termux/mobile local sandbox mode on Mode B saves.
        cfg["sandbox_mode"] = "local"

        if "backend" in updates:
            backend = str(updates["backend"] or "").strip().lower()
            if backend not in VALID_BACKENDS:
                raise ValueError(f"invalid_backend:{backend}")
            cfg["backend"] = backend
        elif "backend" not in cfg:
            cfg["backend"] = "agy"

        if "app_id" in updates:
            cfg["app_id"] = str(updates["app_id"] or "").strip()
        elif "app_id" not in cfg:
            cfg["app_id"] = ""

        # Optional app_secret: only overwrite when a non-empty value is supplied.
        if "app_secret" in updates:
            new_secret = str(updates["app_secret"] or "").strip()
            if new_secret:
                cfg["app_secret"] = new_secret
        elif "app_secret" not in cfg:
            cfg["app_secret"] = ""

        if "unified_brain" in updates:
            cfg["unified_brain"] = bool(updates["unified_brain"])
        elif "unified_brain" not in cfg:
            cfg["unified_brain"] = False

        if "owner_open_ids" in updates:
            raw_owners = updates["owner_open_ids"]
            if isinstance(raw_owners, str):
                owners = [x.strip() for x in re.split(r"[\s,;，；]+", raw_owners) if x.strip()]
            elif isinstance(raw_owners, list):
                owners = [str(x).strip() for x in raw_owners if str(x).strip()]
            else:
                owners = []
            cfg["owner_open_ids"] = list(dict.fromkeys(owners))
        elif "owner_open_ids" not in cfg:
            cfg["owner_open_ids"] = []

        if "bot_handle" in updates:
            handle = re.sub(r"[^a-zA-Z0-9._\-]", "", str(updates.get("bot_handle") or "").strip().lower())[:32]
            prev_gb = cfg.get("group_bus") if isinstance(cfg.get("group_bus"), dict) else {}
            gb_merged = dict(prev_gb)
            gb_merged["enabled"] = bool(gb_merged.get("enabled", True))
            gb_merged["bot_handle"] = handle
            cfg["group_bus"] = gb_merged

        if "bot_aliases" in updates:
            raw_al = updates["bot_aliases"]
            if isinstance(raw_al, str):
                aliases = [x.strip() for x in re.split(r"[,;，；\n]+", raw_al) if x.strip()]
            elif isinstance(raw_al, list):
                aliases = [str(x).strip() for x in raw_al if str(x).strip()]
            else:
                aliases = []
            cfg["bot_aliases"] = list(dict.fromkeys(aliases))
        elif "bot_aliases" not in cfg:
            cfg["bot_aliases"] = []

        if "android_gateway" in updates and isinstance(updates["android_gateway"], dict):
            prev_ag = cfg.get("android_gateway") if isinstance(cfg.get("android_gateway"), dict) else {}
            ag_in = updates["android_gateway"]
            merged_ag = {
                "enabled": bool(ag_in.get("enabled", prev_ag.get("enabled", False))),
                "host": str(ag_in.get("host", prev_ag.get("host", "127.0.0.1")) or "127.0.0.1").strip(),
                "port": int(ag_in.get("port", prev_ag.get("port", 8766)) or 8766),
                "rpc_port": int(ag_in.get("rpc_port", prev_ag.get("rpc_port", 8767)) or 8767),
                "public_ws_url": str(ag_in.get("public_ws_url", prev_ag.get("public_ws_url", "")) or "").strip(),
                "data_dir": str(ag_in.get("data_dir", prev_ag.get("data_dir", "")) or "").strip(),
            }
            cfg["android_gateway"] = merged_ag
            # Exclusive local peripheral host binding: if this bot enables android_gateway on port P,
            # automatically release port P from any other local bot so two bots never collide on 8766.
            if merged_ag["enabled"]:
                target_port = merged_ag["port"]
                for other_id in self._all_bot_ids():
                    if other_id == bid:
                        continue
                    other_cfg_path = self.bot_config_path(other_id)
                    if not other_cfg_path.is_file():
                        continue
                    other_cfg = self.read_raw_config(other_id)
                    other_ag = other_cfg.get("android_gateway")
                    if (
                        isinstance(other_ag, dict)
                        and bool(other_ag.get("enabled", False))
                        and int(other_ag.get("port") or 8766) == target_port
                    ):
                        other_ag_copy = dict(other_ag)
                        other_ag_copy["enabled"] = False
                        other_cfg["android_gateway"] = other_ag_copy
                        _atomic_write_json(other_cfg_path, other_cfg, private=True)
                        with self._lock:
                            ort = self._get_runtime(other_id)
                            if ort.proc is not None and ort.proc.poll() is None:
                                ort.needs_restart = True
        elif "android_gateway" not in cfg:
            cfg["android_gateway"] = {
                "enabled": False,
                "host": "127.0.0.1",
                "port": 8766,
                "rpc_port": 8767,
                "public_ws_url": "",
                "data_dir": "",
            }

        prev_periph = cfg.get("peripherals") if isinstance(cfg.get("peripherals"), dict) else {}
        periph_merged = dict(prev_periph)
        ag_enabled = bool((cfg.get("android_gateway") or {}).get("enabled", False))
        if "peripheral_trusted" in updates:
            periph_merged["access"] = "trusted" if bool(updates["peripheral_trusted"]) else "internal"
        elif isinstance(updates.get("peripherals"), dict) and "access" in updates["peripherals"]:
            raw_acc = str(updates["peripherals"].get("access") or "").strip().lower()
            if raw_acc == "trusted":
                periph_merged["access"] = "trusted"
            elif raw_acc in ("internal", "internal_only"):
                periph_merged["access"] = "internal"
        elif str(periph_merged.get("access") or "").strip().lower() not in ("trusted", "internal"):
            periph_merged["access"] = "trusted" if (bid == DEFAULT_BOT_ID or ag_enabled) else "internal"
        elif (
            "android_gateway" in updates
            and isinstance(updates["android_gateway"], dict)
            and bool(updates["android_gateway"].get("enabled", False))
        ):
            periph_merged["access"] = "trusted"
        cfg["peripherals"] = periph_merged

        # Optional per-bot API key written privately (0600) to `<bot_dir>/.env`
        if "api_key" in updates:
            new_api_key = str(updates.get("api_key") or "").strip()
            if new_api_key:
                eff_backend = str(cfg.get("backend") or "agy")
                env_key = BACKEND_SPECS.get(eff_backend, {}).get("api_key_env", "")
                if env_key:
                    _upsert_env_secret(self.bot_env_path(bid), env_key, new_api_key)
                    with self._lock:
                        self._backends_cache.pop(bid, None)
                        self._backends_cache_ts.pop(bid, None)

        if "name" in updates:
            display_name = str(updates.get("name") or "").strip()[:48]
            with self._lock:
                reg = self._load_registry()
                entry = dict(reg.get(bid) or {})
                if display_name:
                    entry["name"] = display_name
                entry.setdefault("created_at", int(time.time()))
                reg[bid] = entry
                self._save_registry(reg)

        _atomic_write_json(cfg_path, cfg, private=True)
        with self._lock:
            rt = self._get_runtime(bid)
            if rt.proc is not None and rt.proc.poll() is None:
                rt.needs_restart = True
        return self.get_redacted_config(bid)

    def create_bot(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Create a new isolated bot instance under ``bots/<bot_id>/``."""
        if not isinstance(payload, dict):
            raise ValueError("invalid_bot_payload")
        raw_name = str(payload.get("name") or "").strip()[:48]
        raw_id = str(payload.get("bot_id") or payload.get("id") or "").strip().lower()
        if not raw_id:
            # Generate clean slug from name or backend
            backend_part = str(payload.get("backend") or "bot").strip().lower()
            if backend_part not in VALID_BACKENDS:
                backend_part = "bot"
            ascii_slug = re.sub(r"[^a-z0-9]+", "-", raw_name.lower()).strip("-")[:20]
            base_slug = ascii_slug if ascii_slug and ascii_slug != DEFAULT_BOT_ID else f"{backend_part}-bot"
            existing_ids = set(self._all_bot_ids())
            cand = base_slug
            idx = 2
            while cand in existing_ids or cand == DEFAULT_BOT_ID or not _BOT_ID_RE.fullmatch(cand):
                cand = f"{base_slug[:26]}-{idx}"
                idx += 1
            bot_id = cand
        else:
            bot_id = self._normalize_bot_id(raw_id)
            if bot_id == DEFAULT_BOT_ID:
                raise ValueError("reserved_bot_id:default")
            if bot_id in self._all_bot_ids():
                raise ValueError(f"bot_already_exists:{bot_id}")

        display_name = raw_name or bot_id
        with self._lock:
            reg = self._load_registry()
            reg[bot_id] = {"name": display_name, "created_at": int(time.time())}
            self._save_registry(reg)

        save_payload = dict(payload)
        save_payload["bot_id"] = bot_id
        save_payload["name"] = display_name
        if not save_payload.get("bot_handle"):
            save_payload["bot_handle"] = bot_id
        cfg = self.save_config(save_payload, bot_id=bot_id)
        return {
            "bot": self.bot_summary(bot_id),
            "config": cfg,
            "bots": self.list_bots(),
        }

    def delete_bot(self, bot_id: str) -> list[dict[str, Any]]:
        bid = self._normalize_bot_id(bot_id)
        if bid == DEFAULT_BOT_ID:
            raise ValueError("cannot_delete_default_bot")
        if bid not in self._all_bot_ids():
            raise ValueError(f"bot_not_found:{bid}")
        self.stop(bid)
        bdir = self.bot_dir(bid)
        if bdir.is_dir():
            shutil.rmtree(bdir, ignore_errors=True)
        with self._lock:
            self._runtimes.pop(bid, None)
            self._backends_cache.pop(bid, None)
            self._backends_cache_ts.pop(bid, None)
            reg = self._load_registry()
            if bid in reg:
                reg.pop(bid, None)
                self._save_registry(reg)
        return self.list_bots()

    def collect_known_owner_open_ids(self) -> list[str]:
        """Collect all configured or auto-bound Owner Open IDs across all local bots."""
        found: list[str] = []
        seen: set[str] = set()
        for bid in self._all_bot_ids():
            raw = self.read_raw_config(bid)
            owners = raw.get("owner_open_ids")
            if isinstance(owners, list):
                for oid in owners:
                    s = str(oid or "").strip()
                    if s and s not in seen:
                        seen.add(s)
                        found.append(s)
            acl_path = self.bot_dir(bid) / "users_acl.json"
            if acl_path.is_file():
                try:
                    acl = json.loads(acl_path.read_text(encoding="utf-8"))
                    users = acl.get("users") if isinstance(acl, dict) else None
                    if isinstance(users, dict):
                        for oid, info in users.items():
                            if isinstance(info, dict) and str(info.get("role") or "").lower() == "owner":
                                s = str(oid).strip()
                                if s and s not in seen:
                                    seen.add(s)
                                    found.append(s)
                except Exception:
                    pass
        return found

    def status(self, bot_id: str | None = DEFAULT_BOT_ID) -> dict[str, Any]:
        bid = self._normalize_bot_id(bot_id)
        with self._lock:
            rt = self._get_runtime(bid)
            proc = rt.proc
            running = proc is not None and proc.poll() is None
            pid = proc.pid if running and proc is not None else None
            exit_code = None if running else (proc.returncode if proc is not None else None)
            started_at = rt.started_at if running else None
            uptime = int(max(0.0, time.time() - started_at)) if started_at else None
            needs_restart = bool(rt.needs_restart) if running else False

        cfg_path = self.bot_config_path(bid)
        raw_cfg = self.read_raw_config(bid)
        has_secret = bool(str(raw_cfg.get("app_secret") or "").strip())
        return {
            "bot_id": bid,
            "running": running,
            "pid": pid,
            "exit_code": exit_code,
            "started_at": started_at,
            "uptime_secs": uptime,
            "config_exists": cfg_path.is_file(),
            "bot_py_exists": self.bot_script_path.is_file(),
            "has_app_secret": has_secret,
            "needs_restart": needs_restart,
        }

    def bot_summary(self, bot_id: str) -> dict[str, Any]:
        bid = self._normalize_bot_id(bot_id)
        st = self.status(bid)
        cfg = self.get_redacted_config(bid)
        plug_info = self.list_plugins(bid)
        enabled_plugins = sum(1 for item in plug_info["plugins"] if item["enabled"])
        return {
            "bot_id": bid,
            "is_default": bid == DEFAULT_BOT_ID,
            "name": cfg["name"],
            "bot_handle": cfg["bot_handle"],
            "bot_aliases": cfg["bot_aliases"],
            "backend": cfg["backend"],
            "app_id": cfg["app_id"],
            "has_app_secret": cfg["has_app_secret"],
            "has_api_key": cfg["has_api_key"],
            "owner_open_ids": cfg["owner_open_ids"],
            "unified_brain": cfg["unified_brain"],
            "peripheral_trusted": bool(cfg["peripheral_trusted"]),
            "android_gateway_enabled": bool(cfg["android_gateway"]["enabled"]),
            "android_gateway_port": int(cfg["android_gateway"]["port"]),
            "running": st["running"],
            "pid": st["pid"],
            "exit_code": st["exit_code"],
            "uptime_secs": st["uptime_secs"],
            "config_exists": st["config_exists"],
            "needs_restart": st["needs_restart"],
            "plugins_enabled_count": enabled_plugins,
            "plugins_total_count": len(plug_info["plugins"]),
        }

    def list_bots(self) -> list[dict[str, Any]]:
        return [self.bot_summary(bid) for bid in self._all_bot_ids()]

    def running_count(self) -> int:
        count = 0
        for bid in self._all_bot_ids():
            if self.status(bid)["running"]:
                count += 1
        return count

    def invalidate_backends_cache(self) -> None:
        with self._lock:
            self._backends_cache.clear()
            self._backends_cache_ts.clear()

    def probe_backends(self, bot_id: str | None = DEFAULT_BOT_ID, force: bool = False) -> list[dict[str, Any]]:
        bid = self._normalize_bot_id(bot_id)
        now = time.monotonic()
        with self._lock:
            if not force and bid in self._backends_cache and (now - self._backends_cache_ts.get(bid, 0.0)) < 15.0:
                return [dict(item) for item in self._backends_cache[bid]]
        env_vals = self._effective_env_for_bot(bid)
        with ThreadPoolExecutor(max_workers=len(VALID_BACKENDS)) as pool:
            futs = [pool.submit(_probe_single_backend, b, env_vals, run_cli_check=True) for b in VALID_BACKENDS]
            results = [f.result() for f in futs]
        with self._lock:
            self._backends_cache[bid] = results
            self._backends_cache_ts[bid] = now
        return [dict(item) for item in results]

    def start(self, bot_id: str | None = DEFAULT_BOT_ID) -> tuple[bool, str, dict[str, Any]]:
        bid = self._normalize_bot_id(bot_id)
        with self._lock:
            rt = self._get_runtime(bid)
            if rt.proc is not None and rt.proc.poll() is None:
                return True, "already_running", self.status(bid)
        if not self.bot_script_path.is_file():
            return False, f"bot_py_not_found:{self.bot_script_path}", self.status(bid)
        cfg_path = self.bot_config_path(bid)
        if not cfg_path.is_file():
            return False, "config_json_not_found", self.status(bid)

        raw_cfg = self.read_raw_config(bid)
        if not str(raw_cfg.get("app_id") or "").strip() or not str(raw_cfg.get("app_secret") or "").strip():
            return False, "missing_app_id_or_secret", self.status(bid)

        bdir = self.bot_dir(bid)
        bdir.mkdir(parents=True, exist_ok=True)
        env = os.environ.copy()
        # Inject repo-level + per-bot `.env` secrets cleanly into the child process only
        env.update(self._effective_env_for_bot(bid))
        env["GRAVBOX_BASE_DIR"] = str(bdir)
        env["GRAVBOX_CONFIG"] = str(cfg_path)
        env["GRAVBOX_SPACES_DIR"] = str(bdir / "spaces")
        env["GRAVBOX_SANDBOX_MODE"] = "local"
        env["GRAVBOX_SHARED_PLUGINS_DIR"] = str(self.base_dir / "plugins")
        env["PYTHONUNBUFFERED"] = "1"
        gb_cfg = raw_cfg.get("group_bus") if isinstance(raw_cfg.get("group_bus"), dict) else {}
        if not str(gb_cfg.get("db_path") or "").strip():
            env["GRAVBOX_GROUP_BUS_DB"] = str(self.base_dir / "shared_group_bus.db")
        cfg_handle = str(gb_cfg.get("bot_handle") or "").strip()
        if cfg_handle:
            env["GRAVBOX_BOT_HANDLE"] = cfg_handle
        elif bid != DEFAULT_BOT_ID:
            env["GRAVBOX_BOT_HANDLE"] = bid
        else:
            env.pop("GRAVBOX_BOT_HANDLE", None)
        env["GRAVBOX_PERIPHERAL_ACCESS"] = (
            "trusted" if self._resolve_peripheral_trusted(bid, raw_cfg) else "internal"
        )

        try:
            proc = subprocess.Popen(
                [sys.executable, str(self.bot_script_path)],
                cwd=str(self.base_dir),
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
        except Exception as exc:
            self._append_log(f"[mobile_node:{bid}] failed to start bot.py: {exc}", bot_id=bid)
            return False, f"spawn_failed:{exc}", self.status(bid)

        with self._lock:
            rt = self._get_runtime(bid)
            rt.proc = proc
            rt.started_at = time.time()
            rt.needs_restart = False
            rt.logs.append(f"[mobile_node:{bid}] started bot.py (pid={proc.pid})")
            reader = threading.Thread(
                target=self._read_stream,
                args=(proc, bid),
                name=f"gravbox-server-log-reader-{bid}",
                daemon=True,
            )
            rt.reader_thread = reader
            reader.start()

        return True, "started", self.status(bid)

    def stop(self, bot_id: str | None = DEFAULT_BOT_ID, timeout: float = 5.0) -> dict[str, Any]:
        bid = self._normalize_bot_id(bot_id)
        with self._lock:
            rt = self._get_runtime(bid)
            proc = rt.proc
        if proc is not None and proc.poll() is None:
            self._append_log(f"[mobile_node:{bid}] stopping bot.py (pid={proc.pid})", bot_id=bid)
            try:
                proc.terminate()
                proc.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                try:
                    proc.kill()
                    proc.wait(timeout=2.0)
                except Exception:
                    pass
            except Exception:
                pass
        with self._lock:
            self._get_runtime(bid).needs_restart = False
        return self.status(bid)

    def restart(self, bot_id: str | None = DEFAULT_BOT_ID) -> tuple[bool, str, dict[str, Any]]:
        bid = self._normalize_bot_id(bot_id)
        self.stop(bid)
        return self.start(bid)

    def stop_all(self, timeout: float = 5.0) -> None:
        with self._lock:
            bids = list(self._runtimes.keys())
        for bid in bids:
            try:
                self.stop(bid, timeout=timeout)
            except Exception:
                pass

    def logs(self, limit: int = SERVER_LOG_RING_CAP, bot_id: str | None = DEFAULT_BOT_ID) -> list[str]:
        bid = self._normalize_bot_id(bot_id)
        lim = max(1, min(self._log_cap, int(limit)))
        with self._lock:
            items = list(self._get_runtime(bid).logs)
        return items[-lim:]

    # ── Plugin Discovery & Per-Bot Management ─────────────────────────────

    def _scan_plugin_catalog(self, bot_id: str) -> dict[str, dict[str, Any]]:
        """Discover built-in templates (`*.example.py`) and installed plugins (`*.py`)."""
        catalog: dict[str, dict[str, Any]] = {}
        shared_dir = self.base_dir / "plugins"
        bot_plugins_dir = self.bot_dir(bot_id) / "plugins"

        if shared_dir.is_dir():
            for ex_file in sorted(shared_dir.glob("*.example.py")):
                pid = ex_file.name[: -len(".example.py")]
                if not _PLUGIN_ID_RE.fullmatch(pid):
                    continue
                meta = _parse_plugin_file_metadata(ex_file, pid)
                meta["installed"] = False
                meta["has_template"] = True
                meta["source"] = "builtin"
                meta["template_path"] = str(ex_file)
                catalog[pid] = meta

            for py_file in sorted(shared_dir.glob("*.py")):
                fname = py_file.name
                if fname.startswith("_") or fname.endswith(".example.py"):
                    continue
                pid = py_file.stem
                if not _PLUGIN_ID_RE.fullmatch(pid):
                    continue
                meta = _parse_plugin_file_metadata(py_file, pid)
                prev = catalog.get(pid)
                meta["installed"] = True
                meta["has_template"] = bool(prev and prev.get("has_template"))
                meta["source"] = "builtin" if meta["has_template"] else "custom"
                if prev and prev.get("template_path"):
                    meta["template_path"] = prev["template_path"]
                catalog[pid] = meta

        if bot_id != DEFAULT_BOT_ID and bot_plugins_dir.is_dir():
            for py_file in sorted(bot_plugins_dir.glob("*.py")):
                fname = py_file.name
                if fname.startswith("_") or fname.endswith(".example.py"):
                    continue
                pid = py_file.stem
                if not _PLUGIN_ID_RE.fullmatch(pid):
                    continue
                meta = _parse_plugin_file_metadata(py_file, pid)
                prev = catalog.get(pid)
                meta["installed"] = True
                meta["has_template"] = bool(prev and prev.get("has_template"))
                meta["source"] = "custom"
                catalog[pid] = meta

        return catalog

    def list_plugins(self, bot_id: str | None = DEFAULT_BOT_ID) -> dict[str, Any]:
        bid = self._normalize_bot_id(bot_id)
        raw_cfg = self.read_raw_config(bid)
        p_cfg = raw_cfg.get("plugins") if isinstance(raw_cfg.get("plugins"), dict) else {}
        disabled_set = {str(x).strip().lower() for x in (p_cfg.get("disabled") or []) if str(x).strip()}
        enabled_whitelist = {str(x).strip().lower() for x in (p_cfg.get("enabled") or []) if str(x).strip()}
        cfg_map = p_cfg.get("config") if isinstance(p_cfg.get("config"), dict) else {}
        agent_discovery = bool(p_cfg.get("agent_discovery", True))

        catalog = self._scan_plugin_catalog(bid)
        items: list[dict[str, Any]] = []
        for pid in sorted(catalog.keys(), key=lambda k: (0 if catalog[k]["source"] == "builtin" else 1, k)):
            meta = catalog[pid]
            keys = {pid.lower(), str(meta["name"]).lower()}
            allowed = not bool(keys & disabled_set) and (not enabled_whitelist or bool(keys & enabled_whitelist))
            is_enabled = bool(meta["installed"]) and allowed
            raw_p_conf = cfg_map.get(meta["name"]) or cfg_map.get(pid) or {}
            safe_conf = _redact_plugin_config(raw_p_conf) if isinstance(raw_p_conf, dict) else {}
            items.append(
                {
                    "id": pid,
                    "name": meta["name"],
                    "version": meta["version"],
                    "scope": meta["scope"],
                    "commands": meta["commands"],
                    "description": meta["description"],
                    "has_agent_instructions": bool(meta["has_agent_instructions"]),
                    "installed": bool(meta["installed"]),
                    "has_template": bool(meta["has_template"]),
                    "enabled": is_enabled,
                    "source": meta["source"],
                    "config": safe_conf,
                }
            )

        st = self.status(bid)
        return {
            "ok": True,
            "bot_id": bid,
            "bot_running": bool(st["running"]),
            "needs_restart": bool(st["needs_restart"]),
            "hot_reloaded": False,
            "agent_discovery": agent_discovery,
            "plugins": items,
        }

    def _trigger_bot_plugin_reload(self, bid: str, timeout: float = 2.0) -> tuple[bool, str]:
        """Signal a live `bot.py` process to hot-reload plugins and wait for its ack."""
        bid = self._normalize_bot_id(bid)
        with self._lock:
            rt = self._get_runtime(bid)
            proc = rt.proc
        if proc is None or proc.poll() is not None:
            return False, "bot_not_running"

        bdir = self.bot_dir(bid)
        bdir.mkdir(parents=True, exist_ok=True)
        nonce = uuid.uuid4().hex
        trigger_path = bdir / ".plugins_reload"
        ack_path = bdir / ".plugins_reload_ack.json"

        try:
            _atomic_write_json(trigger_path, {"nonce": nonce, "ts": time.time()}, private=True)
        except Exception as exc:
            log.warning("Failed to write plugin reload trigger for %s: %s", bid, exc)
            return False, "reload_timeout_or_error"

        if hasattr(signal, "SIGUSR1"):
            try:
                pid = getattr(proc, "pid", None)
                if isinstance(pid, int) and pid > 0:
                    os.kill(pid, signal.SIGUSR1)
            except (ProcessLookupError, PermissionError, OSError):
                pass

        def _check_ack() -> tuple[bool, bool]:
            if not ack_path.is_file():
                return False, False
            try:
                ack = json.loads(ack_path.read_text(encoding="utf-8"))
                if isinstance(ack, dict) and str(ack.get("nonce") or "") == nonce:
                    return True, bool(ack.get("ok"))
            except Exception:
                pass
            return False, False

        deadline = time.monotonic() + max(0.05, float(timeout))
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                return False, "reload_timeout_or_error"
            matched, ack_ok = _check_ack()
            if matched:
                return (True, "hot_reloaded") if ack_ok else (False, "reload_timeout_or_error")
            time.sleep(0.05)

        matched, ack_ok = _check_ack()
        if matched and ack_ok:
            return True, "hot_reloaded"
        return False, "reload_timeout_or_error"

    def toggle_plugin(
        self,
        *,
        plugin_id: str,
        enabled: bool,
        bot_id: str | None = DEFAULT_BOT_ID,
    ) -> dict[str, Any]:
        bid = self._normalize_bot_id(bot_id)
        pid = str(plugin_id or "").strip()
        if not _PLUGIN_ID_RE.fullmatch(pid):
            raise ValueError(f"invalid_plugin_id:{pid}")

        catalog = self._scan_plugin_catalog(bid)
        meta = catalog.get(pid)
        if meta is None:
            raise FileNotFoundError(f"plugin_not_found:{pid}")

        shared_dir = self.base_dir / "plugins"
        target_py = shared_dir / f"{pid}.py"
        newly_installed = False

        if enabled and not meta["installed"]:
            template_py = shared_dir / f"{pid}.example.py"
            if not template_py.is_file():
                raise FileNotFoundError(f"plugin_template_not_found:{pid}")
            shared_dir.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(template_py, target_py)
            newly_installed = True

        keys_to_match = {pid.lower(), str(meta["name"]).lower()}

        # If newly activated from template into shared plugins/, keep other bots' effective state unchanged
        if newly_installed:
            for other_id in self._all_bot_ids():
                if other_id == bid:
                    continue
                other_cfg_path = self.bot_config_path(other_id)
                if not other_cfg_path.is_file():
                    continue
                other_cfg = self.read_raw_config(other_id)
                other_p = dict(other_cfg.get("plugins") or {}) if isinstance(other_cfg.get("plugins"), dict) else {}
                other_enabled = {str(x).strip().lower() for x in (other_p.get("enabled") or []) if str(x).strip()}
                if other_enabled and (other_enabled & keys_to_match):
                    continue
                other_disabled = [str(x).strip() for x in (other_p.get("disabled") or []) if str(x).strip()]
                if not ({x.lower() for x in other_disabled} & keys_to_match):
                    other_disabled.append(pid)
                    other_p["disabled"] = other_disabled
                    other_cfg["plugins"] = other_p
                    _atomic_write_json(other_cfg_path, other_cfg, private=True)

        # Update target bot's config.json
        bdir = self.bot_dir(bid)
        bdir.mkdir(parents=True, exist_ok=True)
        cfg = self.read_raw_config(bid)
        cfg.setdefault("sandbox_mode", "local")
        p_cfg = dict(cfg.get("plugins") or {}) if isinstance(cfg.get("plugins"), dict) else {}
        disabled_list = [str(x).strip() for x in (p_cfg.get("disabled") or []) if str(x).strip()]

        if enabled:
            disabled_list = [x for x in disabled_list if x.lower() not in keys_to_match]
            if isinstance(p_cfg.get("enabled"), list) and p_cfg["enabled"]:
                en_list = [str(x).strip() for x in p_cfg["enabled"] if str(x).strip()]
                if not ({x.lower() for x in en_list} & keys_to_match):
                    en_list.append(pid)
                p_cfg["enabled"] = en_list
        else:
            if not ({x.lower() for x in disabled_list} & keys_to_match):
                disabled_list.append(pid)
            if isinstance(p_cfg.get("enabled"), list) and p_cfg["enabled"]:
                p_cfg["enabled"] = [
                    str(x).strip()
                    for x in p_cfg["enabled"]
                    if str(x).strip() and str(x).strip().lower() not in keys_to_match
                ]

        p_cfg["disabled"] = disabled_list
        p_cfg.setdefault("agent_discovery", True)
        cfg["plugins"] = p_cfg
        _atomic_write_json(self.bot_config_path(bid), cfg, private=True)

        hot_reloaded = False
        with self._lock:
            rt = self._get_runtime(bid)
            is_alive = rt.proc is not None and rt.proc.poll() is None
        if is_alive:
            ok_reload, _ = self._trigger_bot_plugin_reload(bid)
            if ok_reload:
                hot_reloaded = True
                self._append_log(f"[mobile_node:{bid}] hot-reloaded plugins (no restart)", bot_id=bid)
            else:
                with self._lock:
                    rt = self._get_runtime(bid)
                    if rt.proc is not None and rt.proc.poll() is None:
                        rt.needs_restart = True

        res = self.list_plugins(bid)
        res["hot_reloaded"] = bool(hot_reloaded)
        return res

    def update_plugin_settings(
        self,
        *,
        bot_id: str | None = DEFAULT_BOT_ID,
        agent_discovery: bool | None = None,
        plugin_id: str | None = None,
        config: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        bid = self._normalize_bot_id(bot_id)
        bdir = self.bot_dir(bid)
        bdir.mkdir(parents=True, exist_ok=True)
        cfg = self.read_raw_config(bid)
        cfg.setdefault("sandbox_mode", "local")
        p_cfg = dict(cfg.get("plugins") or {}) if isinstance(cfg.get("plugins"), dict) else {}

        if agent_discovery is not None:
            p_cfg["agent_discovery"] = bool(agent_discovery)

        if plugin_id is not None:
            pid = str(plugin_id or "").strip()
            if not _PLUGIN_ID_RE.fullmatch(pid):
                raise ValueError(f"invalid_plugin_id:{pid}")
            if not isinstance(config, dict):
                raise ValueError("plugin_config_object_required")
            catalog = self._scan_plugin_catalog(bid)
            meta = catalog.get(pid)
            cfg_key = str(meta["name"]) if meta else pid
            cfg_map = dict(p_cfg.get("config") or {}) if isinstance(p_cfg.get("config"), dict) else {}
            prev_val = cfg_map.get(cfg_key) or cfg_map.get(pid) or {}
            cfg_map[cfg_key] = _merge_plugin_config_preserving_redacted(prev_val, config)
            p_cfg["config"] = cfg_map

        cfg["plugins"] = p_cfg
        _atomic_write_json(self.bot_config_path(bid), cfg, private=True)

        hot_reloaded = False
        with self._lock:
            rt = self._get_runtime(bid)
            is_alive = rt.proc is not None and rt.proc.poll() is None
        if is_alive:
            ok_reload, _ = self._trigger_bot_plugin_reload(bid)
            if ok_reload:
                hot_reloaded = True
                self._append_log(f"[mobile_node:{bid}] hot-reloaded plugins (no restart)", bot_id=bid)
            else:
                with self._lock:
                    rt = self._get_runtime(bid)
                    if rt.proc is not None and rt.proc.poll() is None:
                        rt.needs_restart = True

        res = self.list_plugins(bid)
        res["hot_reloaded"] = bool(hot_reloaded)
        return res


class MobileNode:
    """Core state machine, WebSocket peripheral client, and Mode B supervisor."""

    def __init__(
        self,
        *,
        data_dir: Path,
        base_dir: Path | None = None,
        driver: Any | None = None,
        heartbeat_interval: float = DEFAULT_HEARTBEAT_INTERVAL_SECS,
        auto_connect: bool = True,
    ) -> None:
        self.data_dir = Path(data_dir)
        self.base_dir = Path(base_dir) if base_dir is not None else REPO_DIR
        self.state_path = self.data_dir / "mobile_node.json"
        self.audit_path = self.data_dir / "audit_log.jsonl"
        self.heartbeat_interval = max(1.0, float(heartbeat_interval))

        self._lock = threading.RLock()
        self._driver_override = driver
        self._driver_cached: Any | None = None
        self.audit = AuditLog(self.audit_path, cap=AUDIT_RING_CAP)
        self.server_mgr = LocalServerManager(self.base_dir, log_cap=SERVER_LOG_RING_CAP)
        self.auth_mgr = LocalAuthSessionManager(self.server_mgr)

        self._state: dict[str, Any] = self._load_state()
        self._connection_status: str = "disconnected"
        self._last_error: str = ""
        self._connected_at: float | None = None
        self._last_pong_at: float | None = None

        self._env_cache_ts: float = 0.0
        self._env_cache: dict[str, Any] | None = None

        # Background WS loop coordination
        self._ws_lock = threading.Lock()
        self._ws_thread: threading.Thread | None = None
        self._ws_stop_event = threading.Event()
        self._ws_loop: asyncio.AbstractEventLoop | None = None
        self._ws_status_dirty: asyncio.Event | None = None
        self._ws_active_conn: Any | None = None
        self._ws_generation: int = 0

        if auto_connect and self.can_auto_connect():
            self.start_ws_loop()

    def _default_device_name(self) -> str:
        if is_termux_env():
            return "Android-Termux"
        host = socket.gethostname().strip()
        return host or "GravBox-Mobile"

    def _default_state(self) -> dict[str, Any]:
        return {
            "mode": "peripheral",
            "server_ws_url": "",
            "device_name": self._default_device_name(),
            "device_id": "",
            "device_token": "",
            "label": "",
            "paused": False,
            "permissions": get_default_permissions(),
        }

    def _load_state(self) -> dict[str, Any]:
        state = self._default_state()
        if not self.state_path.is_file():
            self.data_dir.mkdir(parents=True, exist_ok=True)
            _atomic_write_json(self.state_path, state, private=True)
            return state
        try:
            raw = json.loads(self.state_path.read_text(encoding="utf-8"))
        except Exception:
            raw = {}
        if not isinstance(raw, dict):
            raw = {}

        mode = str(raw.get("mode") or "peripheral").strip().lower()
        state["mode"] = mode if mode in VALID_MODES else "peripheral"
        state["server_ws_url"] = str(raw.get("server_ws_url") or "").strip()
        state["device_name"] = str(raw.get("device_name") or "").strip() or self._default_device_name()
        state["device_id"] = str(raw.get("device_id") or "").strip()
        state["device_token"] = str(raw.get("device_token") or "").strip()
        state["label"] = str(raw.get("label") or "").strip()
        state["paused"] = bool(raw.get("paused", False))

        perms = get_default_permissions()
        raw_perms = raw.get("permissions")
        if isinstance(raw_perms, dict):
            for key in perms:
                if key in raw_perms:
                    perms[key] = bool(raw_perms[key])
        state["permissions"] = perms
        return state

    def _persist_state_locked(self) -> None:
        _atomic_write_json(self.state_path, self._state, private=True)

    def _get_driver(self) -> Any:
        if self._driver_override is not None:
            return self._driver_override
        if self._driver_cached is None:
            self._driver_cached = load_local_driver()
        return self._driver_cached

    def can_auto_connect(self) -> bool:
        with self._lock:
            return (
                self._state["mode"] in ("peripheral", "dual")
                and bool(self._state["server_ws_url"])
                and bool(self._state["device_id"])
                and bool(self._state["device_token"])
                and self._connection_status != "revoked"
            )

    def get_environment(self, force: bool = False) -> dict[str, Any]:
        now = time.monotonic()
        if not force and self._env_cache is not None and (now - self._env_cache_ts) < 15.0:
            return dict(self._env_cache)
        info = probe_environment()
        self._env_cache = info
        self._env_cache_ts = now
        return dict(info)

    def get_public_state(self, refresh_env: bool = False) -> dict[str, Any]:
        """Return safe node state — NEVER contains ``device_token`` or ``app_secret``."""
        with self._lock:
            mode = self._state["mode"]
            server_ws_url = self._state["server_ws_url"]
            device_id = self._state["device_id"]
            device_name = self._state["device_name"]
            label = self._state["label"]
            has_token = bool(self._state["device_token"])
            paused = bool(self._state["paused"])
            permissions = dict(self._state["permissions"])
            conn_status = self._connection_status
            last_error = self._last_error
            connected_at = self._connected_at
            last_pong_at = self._last_pong_at

        srv_status = self.server_mgr.status(DEFAULT_BOT_ID)
        bots_list = self.server_mgr.list_bots()
        running_bots_count = sum(1 for b in bots_list if b.get("running"))
        return {
            "ok": True,
            "mode": mode,
            "connection_status": conn_status,
            "last_error": last_error,
            "connected_at": connected_at,
            "last_pong_at": last_pong_at,
            "device_id": device_id,
            "device_name": device_name,
            "label": label,
            "server_ws_url": server_ws_url,
            "paired": bool(device_id and has_token),
            "has_token": has_token,
            "has_app_secret": bool(srv_status.get("has_app_secret", False)),
            "paused": paused,
            "permissions": permissions,
            "environment": self.get_environment(force=refresh_env),
            "server": srv_status,
            "bots": bots_list,
            "running_bots_count": running_bots_count,
            "known_owner_open_ids": self.server_mgr.collect_known_owner_open_ids(),
            "recent_logs": self.server_mgr.logs(limit=40, bot_id=DEFAULT_BOT_ID),
            "audit_count": self.audit.total(),
            "app_version": APP_VERSION,
            "platform": PLATFORM_ID,
        }

    def set_mode(self, mode: str) -> dict[str, Any]:
        norm = str(mode or "").strip().lower()
        if norm not in VALID_MODES:
            raise ValueError(f"invalid_mode:{norm}")
        with self._lock:
            prev = self._state["mode"]
            self._state["mode"] = norm
            self._persist_state_locked()
        self.audit.record(
            action="mode_switch",
            params={"from": prev, "to": norm},
            status="ok",
            source="local",
        )
        if norm == "server":
            self.stop_ws_loop()
        elif self.can_auto_connect():
            self.start_ws_loop()
        return self.get_public_state()

    def set_paused(self, paused: bool | None = None) -> dict[str, Any]:
        with self._lock:
            new_val = (not bool(self._state["paused"])) if paused is None else bool(paused)
            self._state["paused"] = new_val
            self._persist_state_locked()
        self.audit.record(
            action="pause" if new_val else "resume",
            params={"paused": new_val},
            status="ok",
            source="local",
        )
        self.push_status_update_now()
        return self.get_public_state()

    def set_permissions(self, updates: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(updates, dict):
            raise ValueError("invalid_permissions_payload")
        if "permissions" in updates and isinstance(updates["permissions"], dict):
            updates = updates["permissions"]
        changed: dict[str, bool] = {}
        with self._lock:
            perms = dict(self._state["permissions"])
            for key in list(perms.keys()):
                if key in updates:
                    val = bool(updates[key])
                    if perms[key] != val:
                        changed[key] = val
                    perms[key] = val
            self._state["permissions"] = perms
            self._persist_state_locked()
        self.audit.record(
            action="permissions_update",
            params=changed or perms,
            status="ok",
            source="local",
        )
        self.push_status_update_now()
        return self.get_public_state()

    def pair(
        self,
        *,
        server_ws_url: str,
        pair_code: str,
        device_name: str | None = None,
        timeout: float = 10.0,
    ) -> tuple[bool, int, dict[str, Any]]:
        """Execute WS pairing handshake, save credentials (0600), and start reconnect loop."""
        t0 = time.monotonic()
        try:
            ws_url = normalize_ws_url(server_ws_url)
            code = format_pair_code(pair_code)
        except ValueError as exc:
            err = str(exc)
            self.audit.record(action="pair", params={"server_ws_url": server_ws_url}, status="error", error=err, source="local")
            return False, HTTPStatus.BAD_REQUEST, {"ok": False, "error": err}

        with self._lock:
            eff_name = str(device_name or "").strip() or self._state["device_name"] or self._default_device_name()
            perms = dict(self._state["permissions"])

        # Stop any active loop before performing a fresh pairing handshake.
        self.stop_ws_loop()

        pair_msg = {
            "type": "pair",
            "pair_code": code,
            "device_name": eff_name,
            "platform": PLATFORM_ID,
            "app_version": APP_VERSION,
            "permissions": perms,
        }

        try:
            reply = asyncio.run(self._pair_handshake_async(ws_url, pair_msg, timeout=timeout))
        except Exception as exc:
            dur = int((time.monotonic() - t0) * 1000)
            err = f"pair_connect_failed:{exc}"
            self.audit.record(
                action="pair",
                params={"server_ws_url": ws_url, "device_name": eff_name},
                status="error",
                duration_ms=dur,
                error=err,
                source="local",
            )
            return False, HTTPStatus.BAD_GATEWAY, {"ok": False, "error": err}

        dur = int((time.monotonic() - t0) * 1000)
        if not isinstance(reply, dict) or reply.get("type") != "paired":
            err = "invalid_pair_response"
            self.audit.record(
                action="pair",
                params={"server_ws_url": ws_url},
                status="error",
                duration_ms=dur,
                error=err,
                source="local",
            )
            return False, HTTPStatus.BAD_GATEWAY, {"ok": False, "error": err}

        if not reply.get("ok"):
            err = str(reply.get("error") or "pair_rejected")
            self.audit.record(
                action="pair",
                params={"server_ws_url": ws_url},
                status="blocked",
                duration_ms=dur,
                error=err,
                source="local",
            )
            status_code = HTTPStatus.TOO_MANY_REQUESTS if err == "rate_limited" else HTTPStatus.FORBIDDEN
            return False, status_code, {"ok": False, "error": err}

        device_id = str(reply.get("device_id") or "").strip()
        device_token = str(reply.get("device_token") or "").strip()
        label = str(reply.get("label") or eff_name).strip()
        if not device_id or not device_token:
            err = "missing_device_credentials"
            self.audit.record(
                action="pair",
                params={"server_ws_url": ws_url},
                status="error",
                duration_ms=dur,
                error=err,
                source="local",
            )
            return False, HTTPStatus.BAD_GATEWAY, {"ok": False, "error": err}

        with self._lock:
            self._state["server_ws_url"] = ws_url
            self._state["device_name"] = eff_name
            self._state["device_id"] = device_id
            self._state["device_token"] = device_token
            self._state["label"] = label
            if self._state["mode"] == "server":
                self._state["mode"] = "dual"
            self._connection_status = "connecting"
            self._last_error = ""
            self._persist_state_locked()

        self.audit.record(
            action="pair",
            params={"server_ws_url": ws_url, "device_id": device_id, "label": label},
            status="ok",
            duration_ms=dur,
            source="local",
        )
        self.start_ws_loop()
        # Never expose device_token in HTTP response!
        return (
            True,
            HTTPStatus.OK,
            {
                "ok": True,
                "device_id": device_id,
                "device_name": eff_name,
                "label": label,
                "has_token": True,
                "state": self.get_public_state(),
            },
        )

    async def _pair_handshake_async(
        self, ws_url: str, pair_msg: dict[str, Any], timeout: float = 10.0
    ) -> dict[str, Any]:
        import websockets

        kwargs = _ws_connect_kwargs(ws_url)
        kwargs["open_timeout"] = timeout
        async with websockets.connect(ws_url, **kwargs) as ws:
            await ws.send(json.dumps(pair_msg, ensure_ascii=False))
            raw = await asyncio.wait_for(ws.recv(), timeout=timeout)
            if isinstance(raw, bytes):
                raw = raw.decode("utf-8", errors="replace")
            return json.loads(raw)

    def disconnect(self) -> dict[str, Any]:
        self.stop_ws_loop()
        with self._lock:
            if self._connection_status != "revoked":
                self._connection_status = "disconnected"
            self._connected_at = None
        self.audit.record(action="disconnect", status="ok", source="local")
        return self.get_public_state()

    def reconnect(self) -> tuple[bool, dict[str, Any]]:
        with self._lock:
            paired = bool(self._state["server_ws_url"] and self._state["device_id"] and self._state["device_token"])
            if not paired:
                return False, {"ok": False, "error": "not_paired"}
            self._connection_status = "connecting"
            self._last_error = ""
        self.stop_ws_loop()
        self.start_ws_loop()
        self.audit.record(action="reconnect", status="ok", source="local")
        return True, self.get_public_state()

    def unpair(self) -> dict[str, Any]:
        self.stop_ws_loop()
        with self._lock:
            prev_id = self._state.get("device_id", "")
            self._state["device_id"] = ""
            self._state["device_token"] = ""
            self._state["label"] = ""
            self._connection_status = "disconnected"
            self._last_error = ""
            self._connected_at = None
            self._last_pong_at = None
            self._persist_state_locked()
        self.audit.record(action="unpair", params={"device_id": prev_id}, status="ok", source="local")
        return self.get_public_state()

    def handle_command(self, msg: dict[str, Any]) -> dict[str, Any]:
        """Enforce local emergency stop + granular permissions, dispatch to driver, and audit."""
        t0 = time.monotonic()
        req_id = str(msg.get("req_id") or "")
        action = str(msg.get("action") or "").strip().lower()
        params = msg.get("params") if isinstance(msg.get("params"), dict) else {}

        with self._lock:
            paused = bool(self._state["paused"])
            permissions = dict(self._state["permissions"])

        # 1. Emergency stop gate (highest priority, enforced BEFORE any driver call)
        if paused:
            dur = int((time.monotonic() - t0) * 1000)
            self.audit.record(
                action=action,
                params=params,
                status="blocked",
                duration_ms=dur,
                error="paused_by_device",
                req_id=req_id,
                source="remote",
            )
            return {
                "type": "cmd_result",
                "req_id": req_id,
                "ok": False,
                "code": 403,
                "error": "paused_by_device",
            }

        # 2. Action & granular permission gate
        action_map = get_action_permission_map()
        if action not in action_map:
            dur = int((time.monotonic() - t0) * 1000)
            err = f"unsupported_action:{action}"
            self.audit.record(
                action=action,
                params=params,
                status="error",
                duration_ms=dur,
                error=err,
                req_id=req_id,
                source="remote",
            )
            return {
                "type": "cmd_result",
                "req_id": req_id,
                "ok": False,
                "code": 501,
                "error": err,
            }

        req_perm = action_map[action]
        if req_perm is not None and not bool(permissions.get(req_perm, False)):
            dur = int((time.monotonic() - t0) * 1000)
            err = f"permission_disabled_on_device:{req_perm}"
            self.audit.record(
                action=action,
                params=params,
                status="blocked",
                duration_ms=dur,
                error=err,
                req_id=req_id,
                source="remote",
            )
            return {
                "type": "cmd_result",
                "req_id": req_id,
                "ok": False,
                "code": 403,
                "error": err,
            }

        # 3. Execute via local driver
        driver = self._get_driver()
        try:
            raw_res = driver.execute(action, params, permissions=permissions, paused=False)
            if not isinstance(raw_res, dict):
                raw_res = {"ok": False, "code": 500, "error": "invalid_driver_response"}
        except Exception as exc:
            raw_res = {"ok": False, "code": 500, "error": f"driver_exception:{exc}"}

        dur = int((time.monotonic() - t0) * 1000)
        ok = bool(raw_res.get("ok", False))
        if ok:
            result: dict[str, Any] = {
                "type": "cmd_result",
                "req_id": req_id,
                "ok": True,
                "data": raw_res.get("data") if raw_res.get("data") is not None else {},
            }
            if raw_res.get("image_b64"):
                result["image_b64"] = str(raw_res["image_b64"])
                result["image_mime"] = str(raw_res.get("image_mime") or "image/png")
            elif raw_res.get("image_mime"):
                result["image_mime"] = str(raw_res["image_mime"])
            if raw_res.get("sensitive_warning"):
                result["sensitive_warning"] = str(raw_res["sensitive_warning"])
            self.audit.record(
                action=action,
                params=params,
                status="ok",
                duration_ms=dur,
                error="",
                req_id=req_id,
                source="remote",
            )
            return result

        code = int(raw_res.get("code") or 500)
        err = str(raw_res.get("error") or "driver_error")
        audit_status = "blocked" if code == 403 else "error"
        self.audit.record(
            action=action,
            params=params,
            status=audit_status,
            duration_ms=dur,
            error=err,
            req_id=req_id,
            source="remote",
        )
        out: dict[str, Any] = {
            "type": "cmd_result",
            "req_id": req_id,
            "ok": False,
            "code": code,
            "error": err,
        }
        if raw_res.get("data") is not None:
            out["data"] = raw_res["data"]
        return out

    def _build_auth_payload(self) -> dict[str, Any]:
        telemetry = collect_device_telemetry()
        with self._lock:
            return {
                "type": "auth",
                "device_id": self._state["device_id"],
                "device_token": self._state["device_token"],
                "device_name": self._state["device_name"],
                "platform": PLATFORM_ID,
                "permissions": dict(self._state["permissions"]),
                "battery": telemetry["battery"],
                "paused": bool(self._state["paused"]),
            }

    def _build_status_update_payload(self) -> dict[str, Any]:
        telemetry = collect_device_telemetry()
        with self._lock:
            return {
                "type": "status_update",
                "permissions": dict(self._state["permissions"]),
                "paused": bool(self._state["paused"]),
                "battery": telemetry["battery"],
                "charging": telemetry["charging"],
                "screen_size": telemetry["screen_size"],
                "foreground_app": telemetry["foreground_app"],
            }

    def start_ws_loop(self) -> None:
        with self._ws_lock:
            if self._ws_thread is not None and self._ws_thread.is_alive():
                return
            self._ws_stop_event.clear()
            self._ws_generation += 1
            gen = self._ws_generation
            thread = threading.Thread(
                target=self._run_ws_thread,
                args=(gen,),
                name=f"gravbox-mobile-ws-{gen}",
                daemon=True,
            )
            self._ws_thread = thread
            thread.start()

    def stop_ws_loop(self, timeout: float = 3.0) -> None:
        with self._ws_lock:
            self._ws_stop_event.set()
            loop = self._ws_loop
            conn = self._ws_active_conn
            dirty = self._ws_status_dirty
            thread = self._ws_thread
            if loop is not None and not loop.is_closed():
                if dirty is not None:
                    try:
                        loop.call_soon_threadsafe(dirty.set)
                    except RuntimeError:
                        pass
                if conn is not None:
                    try:
                        asyncio.run_coroutine_threadsafe(conn.close(), loop)
                    except RuntimeError:
                        pass
        if thread is not None and thread.is_alive() and thread is not threading.current_thread():
            thread.join(timeout=timeout)
        with self._ws_lock:
            if self._ws_thread is thread and (thread is None or not thread.is_alive()):
                self._ws_thread = None

    def push_status_update_now(self) -> None:
        """Immediately trigger a ``status_update`` push on the active WS connection."""
        with self._ws_lock:
            loop = self._ws_loop
            dirty = self._ws_status_dirty
        if loop is not None and dirty is not None and not loop.is_closed():
            try:
                loop.call_soon_threadsafe(dirty.set)
            except RuntimeError:
                pass

    def _run_ws_thread(self, generation: int) -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        dirty_event = asyncio.Event()
        with self._ws_lock:
            self._ws_loop = loop
            self._ws_status_dirty = dirty_event
        try:
            loop.run_until_complete(self._ws_reconnect_loop(dirty_event))
        except Exception as exc:
            log.debug("WS loop exited with exception: %s", exc)
        finally:
            with self._ws_lock:
                self._ws_active_conn = None
                if self._ws_loop is loop:
                    self._ws_loop = None
                if self._ws_status_dirty is dirty_event:
                    self._ws_status_dirty = None
            try:
                pending = asyncio.all_tasks(loop)
                for task in pending:
                    task.cancel()
                if pending:
                    loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
            except Exception:
                pass
            loop.close()

    async def _sleep_interruptible(self, seconds: float) -> None:
        deadline = time.monotonic() + max(0.05, seconds)
        while not self._ws_stop_event.is_set() and time.monotonic() < deadline:
            await asyncio.sleep(min(0.15, max(0.02, deadline - time.monotonic())))

    async def _ws_reconnect_loop(self, dirty_event: asyncio.Event) -> None:
        try:
            import websockets
        except ImportError:
            with self._lock:
                self._connection_status = "disconnected"
                self._last_error = "websockets_not_installed"
            return

        backoff = 1.0
        while not self._ws_stop_event.is_set():
            with self._lock:
                ws_url = self._state["server_ws_url"]
                device_id = self._state["device_id"]
                device_token = self._state["device_token"]
                mode = self._state["mode"]

            if not (ws_url and device_id and device_token) or mode == "server":
                with self._lock:
                    if self._connection_status != "revoked":
                        self._connection_status = "disconnected"
                return

            with self._lock:
                self._connection_status = "connecting"

            try:
                kwargs = _ws_connect_kwargs(ws_url)
                async with websockets.connect(ws_url, **kwargs) as ws:
                    with self._ws_lock:
                        self._ws_active_conn = ws

                    auth_msg = await asyncio.to_thread(self._build_auth_payload)
                    await ws.send(json.dumps(auth_msg, ensure_ascii=False))
                    raw_reply = await asyncio.wait_for(ws.recv(), timeout=10.0)
                    if isinstance(raw_reply, bytes):
                        raw_reply = raw_reply.decode("utf-8", errors="replace")
                    reply = json.loads(raw_reply)

                    if not (isinstance(reply, dict) and reply.get("type") == "authed" and reply.get("ok")):
                        err = str((reply or {}).get("error") or "unauthorized") if isinstance(reply, dict) else "invalid_auth_reply"
                        self.audit.record(action="auth", status="blocked", error=err, source="remote")
                        with self._lock:
                            self._connected_at = None
                            self._last_error = err
                            if err == "revoked":
                                self._connection_status = "revoked"
                            else:
                                self._connection_status = "disconnected"
                        if err == "revoked":
                            return
                        await self._sleep_interruptible(backoff)
                        backoff = min(30.0, backoff * 2.0)
                        continue

                    backoff = 1.0
                    with self._lock:
                        self._connection_status = "connected"
                        self._connected_at = time.time()
                        self._last_error = ""
                    dirty_event.clear()

                    send_lock = asyncio.Lock()

                    async def _safe_send(payload: dict[str, Any]) -> None:
                        text = json.dumps(payload, ensure_ascii=False)
                        async with send_lock:
                            await ws.send(text)

                    async def _heartbeat_task() -> None:
                        while not self._ws_stop_event.is_set():
                            try:
                                await asyncio.wait_for(dirty_event.wait(), timeout=self.heartbeat_interval)
                                dirty_event.clear()
                            except asyncio.TimeoutError:
                                pass
                            if self._ws_stop_event.is_set():
                                break
                            status_msg = await asyncio.to_thread(self._build_status_update_payload)
                            await _safe_send(status_msg)

                    async def _dispatch_cmd(cmd_msg: dict[str, Any]) -> None:
                        result = await asyncio.to_thread(self.handle_command, cmd_msg)
                        try:
                            await _safe_send(result)
                        except Exception:
                            pass

                    async def _recv_task() -> None:
                        cmd_tasks: set[asyncio.Task[Any]] = set()
                        try:
                            async for raw_msg in ws:
                                if self._ws_stop_event.is_set():
                                    break
                                if isinstance(raw_msg, bytes):
                                    raw_msg = raw_msg.decode("utf-8", errors="replace")
                                try:
                                    msg = json.loads(raw_msg)
                                except json.JSONDecodeError:
                                    continue
                                if not isinstance(msg, dict):
                                    continue
                                mtype = msg.get("type")
                                if mtype == "pong":
                                    with self._lock:
                                        self._last_pong_at = time.time()
                                elif mtype == "ping":
                                    await _safe_send({"type": "pong", "ts": int(time.time())})
                                elif mtype == "cmd":
                                    task = asyncio.create_task(_dispatch_cmd(msg))
                                    cmd_tasks.add(task)
                                    task.add_done_callback(cmd_tasks.discard)
                        finally:
                            for t in list(cmd_tasks):
                                t.cancel()
                            if cmd_tasks:
                                await asyncio.gather(*cmd_tasks, return_exceptions=True)

                    hb = asyncio.create_task(_heartbeat_task())
                    rx = asyncio.create_task(_recv_task())
                    done, pending = await asyncio.wait({hb, rx}, return_when=asyncio.FIRST_COMPLETED)
                    for task in pending:
                        task.cancel()
                    await asyncio.gather(*pending, return_exceptions=True)
                    for task in done:
                        if not task.cancelled():
                            exc = task.exception()
                            if exc is not None:
                                raise exc
                    if not self._ws_stop_event.is_set():
                        with self._lock:
                            if self._connection_status != "revoked":
                                self._connection_status = "disconnected"
                            self._connected_at = None
                        await self._sleep_interruptible(backoff)
                        backoff = min(30.0, backoff * 2.0)
            except asyncio.CancelledError:
                break
            except Exception as exc:
                if not self._ws_stop_event.is_set():
                    with self._lock:
                        if self._connection_status != "revoked":
                            self._connection_status = "disconnected"
                        self._connected_at = None
                        self._last_error = str(exc)
                    await self._sleep_interruptible(backoff)
                    backoff = min(30.0, backoff * 2.0)
            finally:
                with self._ws_lock:
                    self._ws_active_conn = None

        with self._lock:
            if self._connection_status != "revoked":
                self._connection_status = "disconnected"
            self._connected_at = None

    def shutdown(self) -> None:
        """Gracefully stop WS client, OAuth sessions, and all Mode B server subprocesses."""
        self.stop_ws_loop()
        self.auth_mgr.close_all()
        self.server_mgr.stop_all()


class MobileNodeHTTPServer(ThreadingHTTPServer):
    """Threaded stdlib HTTP server holding a reference to the ``MobileNode`` instance."""

    allow_reuse_address = True
    daemon_threads = True

    def __init__(
        self,
        server_address: tuple[str, int],
        node: MobileNode,
        ui_dir: Path | None = None,
    ) -> None:
        self.node = node
        self.ui_dir = Path(ui_dir) if ui_dir is not None else MOBILE_UI_DIR
        super().__init__(server_address, MobileNodeRequestHandler)


class MobileNodeRequestHandler(BaseHTTPRequestHandler):
    """HTTP handler serving the Mobile PWA assets and JSON control API."""

    protocol_version = "HTTP/1.1"
    server: MobileNodeHTTPServer

    def log_message(self, format: str, *args: Any) -> None:
        log.debug("HTTP %s - " + format, self.address_string(), *args)

    def _send_bytes(
        self,
        body: bytes,
        *,
        status: int = HTTPStatus.OK,
        content_type: str = "application/octet-stream",
        extra_headers: dict[str, str] | None = None,
    ) -> None:
        self.send_response(int(status))
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        if extra_headers:
            for k, v in extra_headers.items():
                self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _send_json(self, payload: dict[str, Any], status: int = HTTPStatus.OK) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self._send_bytes(
            body,
            status=status,
            content_type="application/json; charset=utf-8",
            extra_headers={"Cache-Control": "no-store"},
        )

    def _serve_ui_file(
        self,
        filename: str,
        content_type: str,
        extra_headers: dict[str, str] | None = None,
    ) -> None:
        target = self.server.ui_dir / filename
        if not target.is_file():
            self._send_json({"ok": False, "error": f"asset_not_found:{filename}"}, status=HTTPStatus.NOT_FOUND)
            return
        body = target.read_bytes()
        headers = {"Cache-Control": "no-cache"}
        if extra_headers:
            headers.update(extra_headers)
        self._send_bytes(body, status=HTTPStatus.OK, content_type=content_type, extra_headers=headers)

    def _is_origin_allowed(self) -> bool:
        origin = (self.headers.get("Origin") or "").strip()
        if not origin:
            return True
        parsed = urlparse(origin)
        host = (parsed.hostname or "").lower()
        return parsed.scheme in ("http", "https") and host in ("127.0.0.1", "localhost", "::1")

    def _read_json_body(self) -> tuple[bool, dict[str, Any]]:
        raw_len = self.headers.get("Content-Length")
        if not raw_len:
            return True, {}
        try:
            length = int(raw_len)
        except ValueError:
            self._send_json({"ok": False, "error": "invalid_content_length"}, status=HTTPStatus.BAD_REQUEST)
            return False, {}
        if length < 0 or length > MAX_HTTP_BODY_BYTES:
            self._send_json({"ok": False, "error": "payload_too_large"}, status=HTTPStatus.REQUEST_ENTITY_TOO_LARGE)
            return False, {}
        if length == 0:
            return True, {}
        raw = self.rfile.read(length)
        try:
            data = json.loads(raw.decode("utf-8"))
        except Exception:
            self._send_json({"ok": False, "error": "invalid_json"}, status=HTTPStatus.BAD_REQUEST)
            return False, {}
        if not isinstance(data, dict):
            self._send_json({"ok": False, "error": "json_object_required"}, status=HTTPStatus.BAD_REQUEST)
            return False, {}
        return True, data

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path
        query = parse_qs(parsed.query)
        node = self.server.node

        if path in ("/", "/index.html"):
            self._serve_ui_file("index.html", "text/html; charset=utf-8")
            return
        if path == "/manifest.json":
            self._serve_ui_file("manifest.json", "application/manifest+json; charset=utf-8")
            return
        if path == "/sw.js":
            self._serve_ui_file(
                "sw.js",
                "application/javascript; charset=utf-8",
                extra_headers={"Service-Worker-Allowed": "/"},
            )
            return

        if path == "/api/state":
            refresh = (query.get("refresh", ["0"])[0] in ("1", "true", "yes"))
            self._send_json(node.get_public_state(refresh_env=refresh))
            return

        if path == "/api/audit":
            try:
                limit = int(query.get("limit", ["100"])[0])
            except ValueError:
                limit = 100
            entries = node.audit.recent(limit=limit)
            self._send_json({"ok": True, "entries": entries, "total": node.audit.total()})
            return

        if path == "/api/server/config":
            bot_id = (query.get("bot_id", [DEFAULT_BOT_ID])[0] or DEFAULT_BOT_ID).strip()
            try:
                cfg = node.server_mgr.get_redacted_config(bot_id=bot_id)
            except ValueError as exc:
                self._send_json({"ok": False, "error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
                return
            self._send_json({"ok": True, "config": cfg})
            return

        if path == "/api/server/logs":
            bot_id = (query.get("bot_id", [DEFAULT_BOT_ID])[0] or DEFAULT_BOT_ID).strip()
            try:
                limit = int(query.get("limit", [str(SERVER_LOG_RING_CAP)])[0])
            except ValueError:
                limit = SERVER_LOG_RING_CAP
            try:
                srv = node.server_mgr.status(bot_id=bot_id)
                log_lines = node.server_mgr.logs(limit=limit, bot_id=bot_id)
            except ValueError as exc:
                self._send_json({"ok": False, "error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
                return
            self._send_json(
                {
                    "ok": True,
                    "bot_id": srv["bot_id"],
                    "running": srv["running"],
                    "pid": srv["pid"],
                    "logs": log_lines,
                }
            )
            return

        if path == "/api/bots":
            with_backends = query.get("with_backends", ["0"])[0] in ("1", "true", "yes")
            refresh = query.get("refresh", ["0"])[0] in ("1", "true", "yes")
            bot_id = (query.get("bot_id", [DEFAULT_BOT_ID])[0] or DEFAULT_BOT_ID).strip()
            resp: dict[str, Any] = {
                "ok": True,
                "bots": node.server_mgr.list_bots(),
                "known_owner_open_ids": node.server_mgr.collect_known_owner_open_ids(),
            }
            if with_backends:
                try:
                    resp["backends"] = node.server_mgr.probe_backends(bot_id=bot_id, force=refresh)
                except ValueError as exc:
                    self._send_json({"ok": False, "error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
                    return
            self._send_json(resp)
            return

        if path == "/api/backends":
            bot_id = (query.get("bot_id", [DEFAULT_BOT_ID])[0] or DEFAULT_BOT_ID).strip()
            refresh = query.get("refresh", ["0"])[0] in ("1", "true", "yes")
            try:
                backends_info = node.server_mgr.probe_backends(bot_id=bot_id, force=refresh)
            except ValueError as exc:
                self._send_json({"ok": False, "error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
                return
            self._send_json({"ok": True, "bot_id": bot_id, "backends": backends_info})
            return

        if path == "/api/plugins":
            bot_id = (query.get("bot_id", [DEFAULT_BOT_ID])[0] or DEFAULT_BOT_ID).strip()
            try:
                res = node.server_mgr.list_plugins(bot_id=bot_id)
            except ValueError as exc:
                self._send_json({"ok": False, "error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
                return
            self._send_json(res)
            return

        if path == "/api/auth/status":
            sid = (query.get("session_id", [""])[0] or "").strip()
            try:
                res = node.auth_mgr.status(sid)
            except FileNotFoundError as exc:
                self._send_json({"ok": False, "error": str(exc)}, status=HTTPStatus.NOT_FOUND)
                return
            self._send_json(res)
            return

        self._send_json({"ok": False, "error": "not_found"}, status=HTTPStatus.NOT_FOUND)

    def do_POST(self) -> None:
        if not self._is_origin_allowed():
            self._send_json({"ok": False, "error": "forbidden_origin"}, status=HTTPStatus.FORBIDDEN)
            return

        parsed = urlparse(self.path)
        path = parsed.path
        node = self.server.node

        ok_body, payload = self._read_json_body()
        if not ok_body:
            return

        if path == "/api/mode":
            try:
                state = node.set_mode(str(payload.get("mode") or ""))
            except ValueError as exc:
                self._send_json({"ok": False, "error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
                return
            self._send_json({"ok": True, "mode": state["mode"], "state": state})
            return

        if path == "/api/pair":
            ok, status_code, res = node.pair(
                server_ws_url=str(payload.get("server_ws_url") or ""),
                pair_code=str(payload.get("pair_code") or ""),
                device_name=payload.get("device_name"),
            )
            self._send_json(res, status=status_code)
            return

        if path == "/api/disconnect":
            state = node.disconnect()
            self._send_json({"ok": True, "state": state})
            return

        if path == "/api/reconnect":
            ok, res = node.reconnect()
            if not ok:
                self._send_json(res, status=HTTPStatus.BAD_REQUEST)
                return
            self._send_json({"ok": True, "state": res})
            return

        if path == "/api/unpair":
            state = node.unpair()
            self._send_json({"ok": True, "state": state})
            return

        if path == "/api/pause":
            paused_arg = payload["paused"] if "paused" in payload else None
            state = node.set_paused(paused=None if paused_arg is None else bool(paused_arg))
            self._send_json({"ok": True, "paused": state["paused"], "state": state})
            return

        if path == "/api/permissions":
            try:
                state = node.set_permissions(payload)
            except ValueError as exc:
                self._send_json({"ok": False, "error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
                return
            self._send_json({"ok": True, "permissions": state["permissions"], "state": state})
            return

        if path == "/api/audit/clear":
            node.audit.clear()
            self._send_json({"ok": True, "entries": [], "total": 0})
            return

        if path == "/api/server/config":
            bot_id = str(payload.get("bot_id") or DEFAULT_BOT_ID).strip()
            try:
                redacted = node.server_mgr.save_config(payload, bot_id=bot_id)
            except ValueError as exc:
                self._send_json({"ok": False, "error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
                return
            self._send_json({"ok": True, "config": redacted, "bots": node.server_mgr.list_bots()})
            return

        if path in ("/api/server/start", "/api/bots/start"):
            bot_id = str(payload.get("bot_id") or DEFAULT_BOT_ID).strip()
            try:
                ok, msg, srv = node.server_mgr.start(bot_id=bot_id)
            except ValueError as exc:
                self._send_json({"ok": False, "error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
                return
            status_code = HTTPStatus.OK if ok else HTTPStatus.BAD_REQUEST
            self._send_json(
                {"ok": ok, "message": msg, "server": srv, "bots": node.server_mgr.list_bots()},
                status=status_code,
            )
            return

        if path in ("/api/server/stop", "/api/bots/stop"):
            bot_id = str(payload.get("bot_id") or DEFAULT_BOT_ID).strip()
            try:
                srv = node.server_mgr.stop(bot_id=bot_id)
            except ValueError as exc:
                self._send_json({"ok": False, "error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
                return
            self._send_json({"ok": True, "server": srv, "bots": node.server_mgr.list_bots()})
            return

        if path in ("/api/server/restart", "/api/bots/restart"):
            bot_id = str(payload.get("bot_id") or DEFAULT_BOT_ID).strip()
            try:
                ok, msg, srv = node.server_mgr.restart(bot_id=bot_id)
            except ValueError as exc:
                self._send_json({"ok": False, "error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
                return
            status_code = HTTPStatus.OK if ok else HTTPStatus.BAD_REQUEST
            self._send_json(
                {"ok": ok, "message": msg, "server": srv, "bots": node.server_mgr.list_bots()},
                status=status_code,
            )
            return

        if path == "/api/bots":
            try:
                created = node.server_mgr.create_bot(payload)
            except ValueError as exc:
                self._send_json({"ok": False, "error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
                return
            self._send_json({"ok": True, **created})
            return

        if path == "/api/bots/update":
            bot_id = str(payload.get("bot_id") or DEFAULT_BOT_ID).strip()
            try:
                cfg = node.server_mgr.save_config(payload, bot_id=bot_id)
                bot_info = node.server_mgr.bot_summary(bot_id)
            except ValueError as exc:
                self._send_json({"ok": False, "error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
                return
            self._send_json({"ok": True, "bot": bot_info, "config": cfg, "bots": node.server_mgr.list_bots()})
            return

        if path == "/api/bots/delete":
            bot_id = str(payload.get("bot_id") or "").strip()
            try:
                bots_after = node.server_mgr.delete_bot(bot_id)
            except ValueError as exc:
                self._send_json({"ok": False, "error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
                return
            self._send_json({"ok": True, "bots": bots_after})
            return

        if path == "/api/plugins/toggle":
            bot_id = str(payload.get("bot_id") or DEFAULT_BOT_ID).strip()
            plugin_id = str(payload.get("plugin_id") or "").strip()
            if "enabled" not in payload:
                self._send_json({"ok": False, "error": "enabled_required"}, status=HTTPStatus.BAD_REQUEST)
                return
            try:
                res = node.server_mgr.toggle_plugin(
                    plugin_id=plugin_id,
                    enabled=bool(payload["enabled"]),
                    bot_id=bot_id,
                )
            except FileNotFoundError as exc:
                self._send_json({"ok": False, "error": str(exc)}, status=HTTPStatus.NOT_FOUND)
                return
            except ValueError as exc:
                self._send_json({"ok": False, "error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
                return
            self._send_json(res)
            return

        if path == "/api/plugins/settings":
            bot_id = str(payload.get("bot_id") or DEFAULT_BOT_ID).strip()
            agent_disc = payload["agent_discovery"] if "agent_discovery" in payload else None
            plugin_id = str(payload["plugin_id"]).strip() if "plugin_id" in payload and payload["plugin_id"] is not None else None
            p_conf = payload.get("config") if "config" in payload else None
            try:
                res = node.server_mgr.update_plugin_settings(
                    bot_id=bot_id,
                    agent_discovery=None if agent_disc is None else bool(agent_disc),
                    plugin_id=plugin_id,
                    config=p_conf,
                )
            except ValueError as exc:
                self._send_json({"ok": False, "error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
                return
            self._send_json(res)
            return

        if path == "/api/auth/start":
            backend = str(payload.get("backend") or "").strip().lower()
            try:
                res = node.auth_mgr.start(backend)
            except FileNotFoundError as exc:
                self._send_json({"ok": False, "error": str(exc)}, status=HTTPStatus.NOT_FOUND)
                return
            except ValueError as exc:
                self._send_json({"ok": False, "error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
                return
            except RuntimeError as exc:
                self._send_json({"ok": False, "error": str(exc)}, status=HTTPStatus.INTERNAL_SERVER_ERROR)
                return
            self._send_json(res)
            return

        if path == "/api/auth/submit":
            sid = str(payload.get("session_id") or "").strip()
            code_val = str(payload.get("code") or "")
            try:
                res = node.auth_mgr.submit_code(sid, code_val)
            except FileNotFoundError as exc:
                self._send_json({"ok": False, "error": str(exc)}, status=HTTPStatus.NOT_FOUND)
                return
            except ValueError as exc:
                self._send_json({"ok": False, "error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
                return
            except RuntimeError as exc:
                self._send_json({"ok": False, "error": str(exc)}, status=HTTPStatus.INTERNAL_SERVER_ERROR)
                return
            self._send_json(res)
            return

        if path == "/api/auth/cancel":
            sid = str(payload.get("session_id") or "").strip()
            self._send_json(node.auth_mgr.cancel(sid))
            return

        self._send_json({"ok": False, "error": "not_found"}, status=HTTPStatus.NOT_FOUND)


def create_server(
    *,
    host: str = "127.0.0.1",
    port: int = 8765,
    data_dir: Path | None = None,
    base_dir: Path | None = None,
    driver: Any | None = None,
    heartbeat_interval: float = DEFAULT_HEARTBEAT_INTERVAL_SECS,
    auto_connect: bool = True,
) -> MobileNodeHTTPServer:
    """Instantiate a ``MobileNode`` and bind a ``MobileNodeHTTPServer``."""
    eff_base = Path(base_dir) if base_dir is not None else Path(os.environ.get("GRAVBOX_BASE_DIR") or str(REPO_DIR))
    eff_data = Path(data_dir) if data_dir is not None else Path(
        os.environ.get("GRAVBOX_MOBILE_DATA_DIR") or str(eff_base / "mobile_node_data")
    )
    node = MobileNode(
        data_dir=eff_data,
        base_dir=eff_base,
        driver=driver,
        heartbeat_interval=heartbeat_interval,
        auto_connect=auto_connect,
    )
    return MobileNodeHTTPServer((host, int(port)), node)


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python3 -m gravbox.mobile_node",
        description="GravBox Mobile PWA UI & Android/Termux Peripheral Node Daemon",
    )
    parser.add_argument(
        "--host",
        default="127.0.0.1",
        help="Bind host (default: 127.0.0.1; keep loopback-only for local safety)",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=8765,
        help="Bind TCP port (default: 8765)",
    )
    parser.add_argument(
        "--data-dir",
        default="",
        help="Directory for mobile_node.json and audit_log.jsonl",
    )
    parser.add_argument(
        "--base-dir",
        default="",
        help="GravBox repository/base directory containing bot.py and config.json",
    )
    parser.add_argument(
        "--auto-start-server",
        action="store_true",
        help="Automatically start local Mode B bot.py under LocalServerManager if config.json exists",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        stream=sys.stdout,
    )
    args = build_arg_parser().parse_args(argv)
    base_dir = Path(args.base_dir).resolve() if args.base_dir else REPO_DIR
    data_dir = Path(args.data_dir).resolve() if args.data_dir else (base_dir / "mobile_node_data")

    if args.host not in ("127.0.0.1", "localhost", "::1"):
        log.warning("Binding mobile_node to non-loopback host %s — ensure firewall/TLS protection!", args.host)

    httpd = create_server(
        host=args.host,
        port=args.port,
        data_dir=data_dir,
        base_dir=base_dir,
        auto_connect=True,
    )
    actual_host, actual_port = httpd.server_address[:2]
    log.info("GravBox Mobile PWA running at http://%s:%s (data=%s)", actual_host, actual_port, data_dir)

    if args.auto_start_server and httpd.node.server_mgr.config_path.is_file():
        ok_srv, msg_srv, _ = httpd.node.server_mgr.start()
        if ok_srv:
            log.info("Auto-started local Mode B server (%s)", msg_srv)
        else:
            log.warning("Could not auto-start local Mode B server (%s); configure & start via PWA UI", msg_srv)

    stop_once = threading.Event()

    def _handle_signal(signum: int, _frame: Any) -> None:
        if stop_once.is_set():
            return
        stop_once.set()
        log.info("Received signal %s, shutting down mobile_node...", signum)
        threading.Thread(target=httpd.shutdown, daemon=True).start()

    for sig_name in ("SIGINT", "SIGTERM"):
        sig = getattr(signal, sig_name, None)
        if sig is not None:
            try:
                signal.signal(sig, _handle_signal)
            except (ValueError, OSError):
                pass

    try:
        httpd.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        pass
    finally:
        httpd.node.shutdown()
        httpd.server_close()
        log.info("GravBox Mobile PWA stopped.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
