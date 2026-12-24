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
import asyncio
import collections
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
import threading
import time
from typing import Any
from urllib.parse import parse_qs, urlparse

log = logging.getLogger("gravbox.mobile_node")

APP_VERSION = "1.0.0"
PLATFORM_ID = "termux-node"

VALID_MODES: tuple[str, ...] = ("peripheral", "server", "dual")
VALID_BACKENDS: tuple[str, ...] = ("agy", "opencode", "claude", "codex", "zcode", "dsh")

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
    {"device_token", "token", "app_secret", "secret", "password", "pair_code", "authorization"}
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
    """Check Termux, Termux:API, ADB, websockets, and LocalAndroidDriver readiness."""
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


def _run_cmd_no_leak(cmd: list[str], timeout: float = 2.0) -> tuple[int, str]:
    """Run a short-lived CLI wrapper and kill its whole process group on timeout.

    Prevents Termux `/usr/bin/termux-*` shell wrappers from leaking orphaned
    `libexec/termux-api` child processes when Termux:API is blocked by OEM Doze/Autostart,
    which would otherwise accumulate toward Android 12+ Phantom Process Killer limits.
    """
    popen_kwargs: dict[str, Any] = {
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.PIPE,
        "stderr": subprocess.PIPE,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
    }
    if os.name == "posix":
        popen_kwargs["start_new_session"] = True
    proc = subprocess.Popen(cmd, **popen_kwargs)
    try:
        stdout, _ = proc.communicate(timeout=timeout)
        return proc.returncode or 0, stdout or ""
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
            proc.communicate(timeout=1.0)
        except Exception:
            pass
        return -1, ""


def collect_device_telemetry() -> dict[str, Any]:
    """Best-effort, non-fatal telemetry collection for status_update payloads."""
    battery: int | None = None
    charging: bool | None = None
    screen_size: list[int] = []
    foreground_app = ""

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


class LocalServerManager:
    """Manages the local Mode B ``bot.py`` process and captures a 200-line log ring."""

    def __init__(self, base_dir: Path, log_cap: int = SERVER_LOG_RING_CAP) -> None:
        self.base_dir = base_dir
        self._lock = threading.Lock()
        self._proc: subprocess.Popen[str] | None = None
        self._started_at: float | None = None
        self._logs: collections.deque[str] = collections.deque(maxlen=max(20, int(log_cap)))
        self._reader_thread: threading.Thread | None = None

    @property
    def config_path(self) -> Path:
        return self.base_dir / "config.json"

    @property
    def bot_script_path(self) -> Path:
        return self.base_dir / "bot.py"

    def _append_log(self, line: str) -> None:
        cleaned = line.rstrip("\r\n")
        if not cleaned:
            return
        with self._lock:
            self._logs.append(cleaned)

    def _read_stream(self, proc: subprocess.Popen[str]) -> None:
        stream = proc.stdout
        if stream is None:
            return
        try:
            for line in stream:
                self._append_log(line)
        except Exception:
            pass
        finally:
            try:
                stream.close()
            except Exception:
                pass
            rc = proc.poll()
            if rc is not None:
                self._append_log(f"[mobile_node] bot.py exited with code {rc}")

    def read_raw_config(self) -> dict[str, Any]:
        if not self.config_path.is_file():
            return {}
        try:
            data = json.loads(self.config_path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def get_redacted_config(self) -> dict[str, Any]:
        """Return safe Mode B server configuration — NEVER includes ``app_secret``."""
        raw = self.read_raw_config()
        ag_raw = raw.get("android_gateway") if isinstance(raw.get("android_gateway"), dict) else {}
        secret_val = str(raw.get("app_secret") or "").strip()
        owner_ids = raw.get("owner_open_ids")
        if not isinstance(owner_ids, list):
            owner_ids = []
        return {
            "sandbox_mode": str(raw.get("sandbox_mode") or "local"),
            "backend": str(raw.get("backend") or "agy"),
            "app_id": str(raw.get("app_id") or ""),
            "has_app_secret": bool(secret_val),
            "unified_brain": bool(raw.get("unified_brain", False)),
            "owner_open_ids": [str(x).strip() for x in owner_ids if str(x).strip()],
            "android_gateway": {
                "enabled": bool(ag_raw.get("enabled", False)),
                "host": str(ag_raw.get("host") or "127.0.0.1"),
                "port": int(ag_raw.get("port") or 8766),
                "rpc_port": int(ag_raw.get("rpc_port") or 8767),
                "public_ws_url": str(ag_raw.get("public_ws_url") or ""),
                "data_dir": str(ag_raw.get("data_dir") or ""),
            },
        }

    def save_config(self, updates: dict[str, Any]) -> dict[str, Any]:
        """Persist Mode B ``config.json`` with ``sandbox_mode='local'`` and secret preservation."""
        if not isinstance(updates, dict):
            raise ValueError("invalid_config_payload")
        existing = self.read_raw_config()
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
                owners = [x.strip() for x in re.split(r"[\s,;]+", raw_owners) if x.strip()]
            elif isinstance(raw_owners, list):
                owners = [str(x).strip() for x in raw_owners if str(x).strip()]
            else:
                owners = []
            cfg["owner_open_ids"] = owners
        elif "owner_open_ids" not in cfg:
            cfg["owner_open_ids"] = []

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
        elif "android_gateway" not in cfg:
            cfg["android_gateway"] = {
                "enabled": False,
                "host": "127.0.0.1",
                "port": 8766,
                "rpc_port": 8767,
                "public_ws_url": "",
                "data_dir": "",
            }

        _atomic_write_json(self.config_path, cfg, private=True)
        return self.get_redacted_config()

    def status(self) -> dict[str, Any]:
        with self._lock:
            proc = self._proc
            running = proc is not None and proc.poll() is None
            pid = proc.pid if running and proc is not None else None
            exit_code = None if running else (proc.returncode if proc is not None else None)
            started_at = self._started_at if running else None
            uptime = int(max(0.0, time.time() - started_at)) if started_at else None

        raw_cfg = self.read_raw_config()
        has_secret = bool(str(raw_cfg.get("app_secret") or "").strip())
        return {
            "running": running,
            "pid": pid,
            "exit_code": exit_code,
            "started_at": started_at,
            "uptime_secs": uptime,
            "config_exists": self.config_path.is_file(),
            "bot_py_exists": self.bot_script_path.is_file(),
            "has_app_secret": has_secret,
        }

    def start(self) -> tuple[bool, str, dict[str, Any]]:
        with self._lock:
            if self._proc is not None and self._proc.poll() is None:
                return True, "already_running", self.status()
        if not self.bot_script_path.is_file():
            return False, f"bot_py_not_found:{self.bot_script_path}", self.status()
        if not self.config_path.is_file():
            return False, "config_json_not_found", self.status()

        env = os.environ.copy()
        env["GRAVBOX_BASE_DIR"] = str(self.base_dir)
        env["GRAVBOX_CONFIG"] = str(self.config_path)
        env["GRAVBOX_SANDBOX_MODE"] = "local"
        env["PYTHONUNBUFFERED"] = "1"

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
            self._append_log(f"[mobile_node] failed to start bot.py: {exc}")
            return False, f"spawn_failed:{exc}", self.status()

        with self._lock:
            self._proc = proc
            self._started_at = time.time()
            self._logs.append(f"[mobile_node] started bot.py (pid={proc.pid})")
            reader = threading.Thread(
                target=self._read_stream,
                args=(proc,),
                name="gravbox-server-log-reader",
                daemon=True,
            )
            self._reader_thread = reader
            reader.start()

        return True, "started", self.status()

    def stop(self, timeout: float = 5.0) -> dict[str, Any]:
        with self._lock:
            proc = self._proc
        if proc is not None and proc.poll() is None:
            self._append_log(f"[mobile_node] stopping bot.py (pid={proc.pid})")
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
        return self.status()

    def logs(self, limit: int = SERVER_LOG_RING_CAP) -> list[str]:
        lim = max(1, min(SERVER_LOG_RING_CAP, int(limit)))
        with self._lock:
            items = list(self._logs)
        return items[-lim:]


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

        srv_status = self.server_mgr.status()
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
            "recent_logs": self.server_mgr.logs(limit=40),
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
        """Gracefully stop WS client and Mode B server subprocess."""
        self.stop_ws_loop()
        self.server_mgr.stop()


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
            self._send_json({"ok": True, "config": node.server_mgr.get_redacted_config()})
            return

        if path == "/api/server/logs":
            try:
                limit = int(query.get("limit", [str(SERVER_LOG_RING_CAP)])[0])
            except ValueError:
                limit = SERVER_LOG_RING_CAP
            srv = node.server_mgr.status()
            self._send_json(
                {
                    "ok": True,
                    "running": srv["running"],
                    "pid": srv["pid"],
                    "logs": node.server_mgr.logs(limit=limit),
                }
            )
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
            try:
                redacted = node.server_mgr.save_config(payload)
            except ValueError as exc:
                self._send_json({"ok": False, "error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
                return
            self._send_json({"ok": True, "config": redacted})
            return

        if path == "/api/server/start":
            ok, msg, srv = node.server_mgr.start()
            status_code = HTTPStatus.OK if ok else HTTPStatus.BAD_REQUEST
            self._send_json({"ok": ok, "message": msg, "server": srv}, status=status_code)
            return

        if path == "/api/server/stop":
            srv = node.server_mgr.stop()
            self._send_json({"ok": True, "server": srv})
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
