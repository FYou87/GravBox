"""GravBox Android Peripheral WebSocket Gateway & Loopback RPC Server.

Accepts outbound WebSocket connections from remote Android peripherals (native APK
or Termux node) on `/ws`, enforces single-use pair codes with brute-force lockout,
SHA-256 hashed bearer tokens, device revocation, and exposes a localhost-only
authenticated HTTP RPC server for `tools/android_ctl.py` and `/phone`.
"""

from __future__ import annotations

import asyncio
import base64
from dataclasses import dataclass, field
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import secrets
import threading
import time
from typing import Any
import urllib.error
from urllib.parse import urlsplit
import urllib.request

from . import state
from .android_protocol import (
    DEFAULT_PERMISSIONS,
    PAIR_CODE_TTL_SECS,
    PAIR_MAX_FAILURES,
    detect_sensitive_context,
    generate_device_id,
    generate_device_token,
    generate_pair_code,
    generate_req_id,
    hash_token,
    normalize_pair_code,
    normalize_permissions,
    save_screenshot_bytes,
    verify_token,
)

DEFAULT_WS_HOST = "127.0.0.1"
DEFAULT_WS_PORT = 8766
DEFAULT_RPC_PORT = 8767
WS_MAX_MESSAGE_BYTES = 16 * 1024 * 1024  # 16 MiB for full-resolution base64 screenshots
MAX_RPC_BODY_BYTES = 2 * 1024 * 1024


def _chmod_safe(path: Path, mode: int) -> None:
    try:
        if os.name == "posix":
            os.chmod(path, mode)
    except OSError:
        pass


def _read_config_gateway_section() -> dict[str, Any]:
    with state.cfg_lock:
        gw = state.cfg.get("android_gateway")
        if isinstance(gw, dict) and gw:
            return dict(gw)
    if state.CONFIG_PATH.is_file():
        try:
            raw = json.loads(state.CONFIG_PATH.read_text(encoding="utf-8"))
            if isinstance(raw, dict) and isinstance(raw.get("android_gateway"), dict):
                return dict(raw["android_gateway"])
        except Exception:
            pass
    return {}


def resolve_gateway_settings(cfg: dict[str, Any] | None = None) -> dict[str, Any]:
    """Resolve Android gateway host, ws port, loopback rpc port, public_ws_url, and data_dir."""
    src = dict(cfg) if isinstance(cfg, dict) else _read_config_gateway_section()

    host = str(
        os.environ.get("GRAVBOX_ANDROID_WS_HOST")
        or src.get("host")
        or DEFAULT_WS_HOST
    ).strip()

    if "port" in src and src["port"] is not None:
        port = int(src["port"])
    elif os.environ.get("GRAVBOX_ANDROID_WS_PORT"):
        port = int(os.environ["GRAVBOX_ANDROID_WS_PORT"])
    else:
        port = DEFAULT_WS_PORT

    if "rpc_port" in src and src["rpc_port"] is not None:
        rpc_port = int(src["rpc_port"])
    elif os.environ.get("GRAVBOX_ANDROID_RPC_PORT"):
        rpc_port = int(os.environ["GRAVBOX_ANDROID_RPC_PORT"])
    else:
        rpc_port = (port + 1) if port > 0 else 0

    public_ws_url = str(
        os.environ.get("GRAVBOX_ANDROID_PUBLIC_WS_URL")
        or src.get("public_ws_url")
        or ""
    ).strip()

    raw_data_dir = str(
        src.get("data_dir")
        or os.environ.get("GRAVBOX_ANDROID_DATA_DIR")
        or ""
    ).strip()
    data_dir = Path(raw_data_dir) if raw_data_dir else (state.BASE_DIR / "android_data")

    return {
        "host": host,
        "port": port,
        "rpc_port": rpc_port,
        "public_ws_url": public_ws_url,
        "data_dir": data_dir,
    }


def _extract_ws_path(ws: Any, explicit_path: str | None) -> str:
    if explicit_path is not None:
        raw = str(explicit_path)
    else:
        req = getattr(ws, "request", None)
        if req is not None and getattr(req, "path", None) is not None:
            raw = str(req.path)
        else:
            raw = str(getattr(ws, "path", "/ws") or "/ws")
    return urlsplit(raw).path or "/"


def _extract_remote_ip(ws: Any) -> str:
    try:
        addr = getattr(ws, "remote_address", None)
        if isinstance(addr, (tuple, list)) and addr:
            return str(addr[0])
    except Exception:
        pass
    return "unknown"


@dataclass
class _ConnectedDevice:
    device_id: str
    ws: Any
    label: str = ""
    device_name: str = ""
    platform: str = ""
    app_version: str = ""
    permissions: dict[str, bool] = field(default_factory=lambda: dict(DEFAULT_PERMISSIONS))
    battery: int | None = None
    charging: bool | None = None
    paused: bool = False
    screen_size: list[int] | None = None
    foreground_app: str = ""
    connected_at: float = field(default_factory=time.time)
    last_seen: float = field(default_factory=time.time)
    remote_ip: str = ""


class _LoopbackRPCServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(self, server_address: tuple[str, int], gateway_ref: "AndroidGateway") -> None:
        self.gateway = gateway_ref
        super().__init__(server_address, _RPCHandler)


class _RPCHandler(BaseHTTPRequestHandler):
    server: _LoopbackRPCServer  # type: ignore[assignment]

    def log_message(self, format: str, *args: Any) -> None:
        state.log.debug("android_gateway rpc: " + format, *args)

    def _send_json(self, status: int, payload: dict[str, Any]) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _check_auth(self) -> bool:
        token = (self.headers.get("X-GravBox-RPC-Token") or "").strip()
        expected = self.server.gateway.rpc_secret
        if not token or not expected or not hmac.compare_digest(token, expected):
            self._send_json(403, {"ok": False, "error": "unauthorized_rpc_token"})
            return False
        return True

    def _read_json_body(self) -> dict[str, Any]:
        raw_len = self.headers.get("Content-Length") or "0"
        try:
            length = int(raw_len)
        except ValueError:
            length = 0
        if length <= 0:
            return {}
        if length > MAX_RPC_BODY_BYTES:
            raise ValueError("rpc_body_too_large")
        data = self.rfile.read(length)
        if not data:
            return {}
        parsed = json.loads(data.decode("utf-8"))
        if not isinstance(parsed, dict):
            raise ValueError("rpc_body_must_be_object")
        return parsed

    def do_GET(self) -> None:  # noqa: N802
        if not self._check_auth():
            return
        path = urlsplit(self.path).path
        gw = self.server.gateway
        try:
            if path == "/rpc/status":
                self._send_json(200, gw.get_status())
                return
            if path == "/rpc/devices":
                self._send_json(200, {"ok": True, "devices": gw.list_devices()})
                return
            self._send_json(404, {"ok": False, "error": "not_found"})
        except Exception as exc:
            self._send_json(500, {"ok": False, "error": str(exc)})

    def do_POST(self) -> None:  # noqa: N802
        if not self._check_auth():
            return
        path = urlsplit(self.path).path
        gw = self.server.gateway
        try:
            body = self._read_json_body()
        except Exception as exc:
            self._send_json(400, {"ok": False, "error": str(exc)})
            return

        try:
            if path == "/rpc/pair":
                label = str(body.get("label") or "").strip()
                res = gw.create_pair_code(label=label)
                self._send_json(200, {"ok": True, **res})
                return
            if path == "/rpc/revoke":
                query = str(body.get("device_id") or body.get("device") or "").strip()
                res = gw.revoke_device(query)
                status = 200 if res.get("ok") else 404
                self._send_json(status, res)
                return
            if path == "/rpc/exec":
                action = str(body.get("action") or "").strip()
                params = body.get("params") if isinstance(body.get("params"), dict) else {}
                device = str(body.get("device") or "").strip()
                timeout = float(body.get("timeout", 25.0))
                res = gw.dispatch_command(action=action, params=params, device=device, timeout=timeout)
                self._send_json(200, res)
                return
            self._send_json(404, {"ok": False, "error": "not_found"})
        except Exception as exc:
            self._send_json(500, {"ok": False, "error": str(exc)})


class AndroidGateway:
    """WebSocket peripheral gateway + authenticated loopback RPC server."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._running: bool = False
        self._ws_host: str = DEFAULT_WS_HOST
        self._ws_port: int = DEFAULT_WS_PORT
        self._rpc_port: int = DEFAULT_RPC_PORT
        self._public_ws_url: str = ""
        self._data_dir: Path = state.BASE_DIR / "android_data"
        self._rpc_secret: str = ""

        # Persistent device registry (keyed by device_id; stores ONLY token_hash)
        self._devices: dict[str, dict[str, Any]] = {}
        # Active single-use pair codes (keyed by normalized `GB-XXXX-XXXX`)
        self._pair_codes: dict[str, dict[str, Any]] = {}
        # Failed pairing timestamps per client IP
        self._ip_pair_failures: dict[str, list[float]] = {}
        # Active WebSocket sessions (keyed by device_id)
        self._connections: dict[str, _ConnectedDevice] = {}
        # Pending command futures: req_id -> (device_id, asyncio.Future, action, params)
        self._pending_cmds: dict[str, tuple[str, Any, str, dict[str, Any]]] = {}

        # Background threads & servers
        self._loop: asyncio.AbstractEventLoop | None = None
        self._ws_server: Any = None
        self._ws_thread: threading.Thread | None = None
        self._rpc_server: _LoopbackRPCServer | None = None
        self._rpc_thread: threading.Thread | None = None

    @property
    def is_running(self) -> bool:
        with self._lock:
            return self._running

    @property
    def ws_host(self) -> str:
        return self._ws_host

    @property
    def ws_port(self) -> int:
        return self._ws_port

    @property
    def rpc_port(self) -> int:
        return self._rpc_port

    @property
    def data_dir(self) -> Path:
        return self._data_dir

    @property
    def rpc_secret(self) -> str:
        return self._rpc_secret

    @property
    def devices_file(self) -> Path:
        return self._data_dir / "android_devices.json"

    @property
    def rpc_secret_file(self) -> Path:
        return self._data_dir / ".rpc_secret"

    def get_public_ws_url(self) -> str:
        if self._public_ws_url:
            return self._public_ws_url
        host = self._ws_host if self._ws_host not in ("0.0.0.0", "::", "") else "127.0.0.1"
        return f"ws://{host}:{self._ws_port}/ws"

    def _ensure_data_dir(self) -> None:
        self._data_dir.mkdir(parents=True, exist_ok=True)
        _chmod_safe(self._data_dir, 0o700)

    def _ensure_rpc_secret(self) -> str:
        self._ensure_data_dir()
        sec_file = self.rpc_secret_file
        if sec_file.is_file():
            try:
                existing = sec_file.read_text(encoding="utf-8").strip()
                if len(existing) >= 32:
                    _chmod_safe(sec_file, 0o600)
                    return existing
            except Exception:
                pass
        secret = secrets.token_hex(32)
        tmp = sec_file.with_suffix(".tmp")
        tmp.write_text(secret, encoding="utf-8")
        _chmod_safe(tmp, 0o600)
        os.replace(tmp, sec_file)
        _chmod_safe(sec_file, 0o600)
        return secret

    def _load_devices(self) -> None:
        path = self.devices_file
        if not path.is_file():
            self._devices = {}
            return
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            devs = raw.get("devices") if isinstance(raw, dict) else None
            if isinstance(devs, dict):
                self._devices = {str(k): dict(v) for k, v in devs.items() if isinstance(v, dict)}
            else:
                self._devices = {}
        except Exception as exc:
            state.log.warning("Failed to load %s: %s", path, exc)
            self._devices = {}

    def _save_devices(self) -> None:
        self._ensure_data_dir()
        path = self.devices_file
        tmp = path.with_suffix(".tmp")
        payload = {"devices": self._devices}
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        _chmod_safe(tmp, 0o600)
        os.replace(tmp, path)
        _chmod_safe(path, 0o600)

    def start(self, cfg: dict[str, Any] | None = None) -> bool:
        """Start the WebSocket gateway thread and localhost-only RPC server thread."""
        with self._lock:
            if self._running:
                return True
            settings = resolve_gateway_settings(cfg)
            self._ws_host = settings["host"]
            self._ws_port = settings["port"]
            self._rpc_port = settings["rpc_port"]
            self._public_ws_url = settings["public_ws_url"]
            self._data_dir = settings["data_dir"]
            self._ensure_data_dir()
            self._rpc_secret = self._ensure_rpc_secret()
            self._load_devices()
            self._pair_codes.clear()
            self._ip_pair_failures.clear()
            self._connections.clear()
            self._pending_cmds.clear()

        try:
            import websockets  # noqa: F401
        except ImportError as exc:
            raise RuntimeError("Missing `websockets` package (pip install 'websockets>=12.0')") from exc

        ready_ev = threading.Event()
        startup_err: list[BaseException] = []

        def _ws_thread_main() -> None:
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            self._loop = loop
            try:
                loop.run_until_complete(self._start_ws_server(ready_ev))
                loop.run_forever()
            except BaseException as exc:
                startup_err.append(exc)
                ready_ev.set()
            finally:
                try:
                    pending = asyncio.all_tasks(loop)
                    for task in pending:
                        task.cancel()
                    if pending:
                        loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
                except Exception:
                    pass
                try:
                    loop.close()
                except Exception:
                    pass
                self._loop = None

        ws_thread = threading.Thread(target=_ws_thread_main, name="gravbox-android-ws", daemon=True)
        ws_thread.start()
        if not ready_ev.wait(timeout=10.0):
            self.stop()
            raise RuntimeError("Timed out starting Android WebSocket gateway")
        if startup_err:
            self.stop()
            raise RuntimeError(f"Failed to start Android WebSocket gateway: {startup_err[0]}") from startup_err[0]

        try:
            rpc_server = _LoopbackRPCServer(("127.0.0.1", self._rpc_port), self)
            self._rpc_port = int(rpc_server.server_address[1])
            self._rpc_server = rpc_server
            rpc_thread = threading.Thread(
                target=rpc_server.serve_forever,
                kwargs={"poll_interval": 0.25},
                name="gravbox-android-rpc",
                daemon=True,
            )
            rpc_thread.start()
        except Exception:
            self._ws_thread = ws_thread
            self.stop()
            raise

        with self._lock:
            self._ws_thread = ws_thread
            self._rpc_thread = rpc_thread
            self._running = True

        state.log.info(
            "Android gateway started (ws=%s:%d/ws, rpc=127.0.0.1:%d, data=%s)",
            self._ws_host,
            self._ws_port,
            self._rpc_port,
            self._data_dir,
        )
        return True

    async def _start_ws_server(self, ready_ev: threading.Event) -> None:
        import websockets

        srv = await websockets.serve(
            self._handle_ws,
            self._ws_host,
            self._ws_port,
            max_size=WS_MAX_MESSAGE_BYTES,
            ping_interval=20,
            ping_timeout=20,
        )
        self._ws_server = srv
        if srv.sockets:
            self._ws_port = int(srv.sockets[0].getsockname()[1])
        ready_ev.set()

    def stop(self) -> None:
        """Stop both the loopback RPC server and the WebSocket gateway cleanly."""
        with self._lock:
            self._running = False
            rpc_srv = self._rpc_server
            rpc_thread = self._rpc_thread
            ws_thread = self._ws_thread
            loop = self._loop
            self._rpc_server = None
            self._rpc_thread = None
            self._ws_thread = None

        if rpc_srv is not None:
            try:
                rpc_srv.shutdown()
            except Exception:
                pass
            try:
                rpc_srv.server_close()
            except Exception:
                pass
        if rpc_thread is not None and rpc_thread.is_alive():
            rpc_thread.join(timeout=3.0)

        if loop is not None and not loop.is_closed():
            try:
                fut = asyncio.run_coroutine_threadsafe(self._shutdown_ws_async(), loop)
                fut.result(timeout=4.0)
            except Exception:
                pass
            try:
                loop.call_soon_threadsafe(loop.stop)
            except Exception:
                pass

        if ws_thread is not None and ws_thread.is_alive():
            ws_thread.join(timeout=4.0)

        with self._lock:
            self._connections.clear()
            self._pending_cmds.clear()
            self._ws_server = None

    async def _shutdown_ws_async(self) -> None:
        with self._lock:
            conns = list(self._connections.values())
            pending = list(self._pending_cmds.items())
            self._connections.clear()
            self._pending_cmds.clear()
            srv = self._ws_server
            self._ws_server = None

        for _, (_, fut, _, _) in pending:
            if not fut.done():
                fut.set_result({"ok": False, "code": 503, "error": "gateway_stopped"})

        for conn in conns:
            try:
                await conn.ws.close(code=1001, reason="gateway_shutdown")
            except Exception:
                pass

        if srv is not None:
            try:
                srv.close()
                await srv.wait_closed()
            except Exception:
                pass

    # --- Pairing, Registry & Status Management ---

    def _prune_expired_pair_codes_locked(self, now: float) -> None:
        expired = [k for k, v in self._pair_codes.items() if now >= float(v.get("expires_at", 0))]
        for k in expired:
            self._pair_codes.pop(k, None)

    def create_pair_code(self, label: str = "") -> dict[str, Any]:
        """Generate a single-use 8-char pair code (`GB-XXXX-XXXX`, TTL 300s)."""
        now = time.time()
        clean_label = str(label or "").strip()[:64]
        with self._lock:
            self._prune_expired_pair_codes_locked(now)
            code = generate_pair_code()
            norm = normalize_pair_code(code)
            while norm in self._pair_codes:
                code = generate_pair_code()
                norm = normalize_pair_code(code)
            expires_at = now + PAIR_CODE_TTL_SECS
            self._pair_codes[norm] = {
                "code": code,
                "label": clean_label,
                "created_at": now,
                "expires_at": expires_at,
                "failures": 0,
            }
        return {
            "pair_code": code,
            "label": clean_label,
            "expires_at": int(expires_at),
            "ttl_secs": PAIR_CODE_TTL_SECS,
            "ws_url": self.get_public_ws_url(),
        }

    def list_devices(self) -> list[dict[str, Any]]:
        """List all paired devices (redacted: NEVER exposes `token_hash`)."""
        with self._lock:
            out: list[dict[str, Any]] = []
            for dev_id, rec in sorted(self._devices.items()):
                live = self._connections.get(dev_id)
                out.append(
                    {
                        "device_id": dev_id,
                        "label": rec.get("label") or "",
                        "device_name": (live.device_name if live else rec.get("device_name")) or "",
                        "platform": (live.platform if live else rec.get("platform")) or "",
                        "app_version": (live.app_version if live else rec.get("app_version")) or "",
                        "online": live is not None,
                        "revoked": bool(rec.get("revoked", False)),
                        "paused": bool(live.paused) if live else False,
                        "battery": live.battery if live else None,
                        "charging": live.charging if live else None,
                        "screen_size": live.screen_size if live else None,
                        "foreground_app": live.foreground_app if live else "",
                        "permissions": dict(live.permissions) if live else normalize_permissions(rec.get("permissions")),
                        "created_at": rec.get("created_at"),
                        "last_seen": live.last_seen if live else rec.get("last_seen"),
                    }
                )
            return out

    def get_status(self) -> dict[str, Any]:
        devices = self.list_devices()
        online = [d for d in devices if d["online"]]
        with self._lock:
            self._prune_expired_pair_codes_locked(time.time())
            active_codes = len(self._pair_codes)
        return {
            "ok": True,
            "running": self.is_running,
            "ws_host": self._ws_host,
            "ws_port": self._ws_port,
            "rpc_port": self._rpc_port,
            "ws_url": self.get_public_ws_url(),
            "connected_count": len(online),
            "paired_count": len(devices),
            "active_pair_codes": active_codes,
            "devices": devices,
        }

    def _resolve_device_id_locked(self, query: str, online_only: bool = False) -> tuple[str | None, str]:
        q = str(query or "").strip()
        pool = self._connections if online_only else self._devices
        if not pool:
            return None, "no_device_connected" if online_only else "no_paired_devices"
        if not q:
            if online_only:
                if len(self._connections) == 1:
                    return next(iter(self._connections.keys())), ""
                best = max(self._connections.values(), key=lambda c: c.last_seen)
                return best.device_id, ""
            return None, "missing_device_id"

        if q in pool:
            return q, ""
        q_low = q.lower()
        matches: list[str] = []
        for dev_id in pool:
            rec = self._devices.get(dev_id) or {}
            live = self._connections.get(dev_id)
            candidates = [
                dev_id,
                str(rec.get("label") or ""),
                str(rec.get("device_name") or ""),
                str(live.label if live else ""),
                str(live.device_name if live else ""),
            ]
            if any(c and (c.lower() == q_low or dev_id.lower().startswith(q_low) or dev_id.lower().endswith(q_low)) for c in candidates):
                matches.append(dev_id)
        if len(matches) == 1:
            return matches[0], ""
        if len(matches) > 1:
            return None, f"ambiguous_device:{','.join(matches[:5])}"
        return None, f"device_not_found:{q}"

    def revoke_device(self, query: str) -> dict[str, Any]:
        """Revoke a paired device by ID/label/name and immediately drop any active WebSocket."""
        ws_to_close = None
        with self._lock:
            dev_id, err = self._resolve_device_id_locked(query, online_only=False)
            if not dev_id:
                return {"ok": False, "error": err}
            rec = self._devices[dev_id]
            rec["revoked"] = True
            rec["revoked_at"] = time.time()
            self._save_devices()
            live = self._connections.pop(dev_id, None)
            if live is not None:
                ws_to_close = live.ws
            self._fail_pending_for_device_locked(dev_id, "device_revoked")
            label = rec.get("label") or rec.get("device_name") or dev_id
            loop = self._loop

        if ws_to_close is not None and loop is not None and not loop.is_closed():
            async def _close_revoked(sock: Any) -> None:
                try:
                    await sock.close(code=4001, reason="revoked")
                except Exception:
                    pass

            try:
                asyncio.run_coroutine_threadsafe(_close_revoked(ws_to_close), loop)
            except Exception:
                pass
        return {"ok": True, "device_id": dev_id, "label": label, "revoked": True}

    def _fail_pending_for_device_locked(self, device_id: str, error_code: str) -> None:
        loop = self._loop
        to_remove = [rid for rid, info in self._pending_cmds.items() if info[0] == device_id]
        for rid in to_remove:
            _, fut, _, _ = self._pending_cmds.pop(rid)
            if loop is not None and not loop.is_closed():
                def _resolve(f: Any = fut) -> None:
                    if not f.done():
                        f.set_result({"ok": False, "code": 503, "error": error_code})

                try:
                    loop.call_soon_threadsafe(_resolve)
                except Exception:
                    pass

    # --- WebSocket Protocol Handler ---

    async def _handle_ws(self, ws: Any, path: str | None = None) -> None:
        req_path = _extract_ws_path(ws, path)
        if req_path not in ("/ws", "/ws/"):
            try:
                await ws.close(code=1008, reason="invalid_path")
            except Exception:
                pass
            return

        remote_ip = _extract_remote_ip(ws)
        authed_device_id: str | None = None
        try:
            async for raw_msg in ws:
                if isinstance(raw_msg, bytes):
                    try:
                        raw_msg = raw_msg.decode("utf-8")
                    except Exception:
                        continue
                try:
                    msg = json.loads(raw_msg)
                except Exception:
                    continue
                if not isinstance(msg, dict):
                    continue

                mtype = str(msg.get("type") or "").strip().lower()
                if mtype == "pair":
                    resp = self._process_pair_message(msg, remote_ip)
                    await ws.send(json.dumps(resp, ensure_ascii=False))
                    continue

                if mtype == "auth":
                    resp, dev_id, old_ws = self._process_auth_message(msg, ws, remote_ip)
                    await ws.send(json.dumps(resp, ensure_ascii=False))
                    if resp.get("ok") and dev_id:
                        authed_device_id = dev_id
                        if old_ws is not None and old_ws is not ws:
                            try:
                                await old_ws.close(code=4002, reason="replaced_by_new_connection")
                            except Exception:
                                pass
                    else:
                        await ws.close(code=4003, reason=str(resp.get("error") or "unauthorized"))
                        return
                    continue

                if not authed_device_id:
                    await ws.send(json.dumps({"type": "error", "ok": False, "error": "unauthenticated"}))
                    await ws.close(code=4003, reason="unauthenticated")
                    return

                if mtype == "status_update":
                    self._process_status_update(authed_device_id, msg)
                    await ws.send(json.dumps({"type": "pong", "ts": int(time.time())}))
                    continue

                if mtype == "cmd_result":
                    self._process_cmd_result(authed_device_id, msg)
                    continue
        except Exception as exc:
            state.log.debug("Android WS session ended (%s): %s", authed_device_id or remote_ip, exc)
        finally:
            if authed_device_id:
                with self._lock:
                    cur = self._connections.get(authed_device_id)
                    if cur is not None and cur.ws is ws:
                        self._connections.pop(authed_device_id, None)
                        self._fail_pending_for_device_locked(authed_device_id, "device_disconnected")

    def _process_pair_message(self, msg: dict[str, Any], remote_ip: str) -> dict[str, Any]:
        now = time.time()
        raw_code = str(msg.get("pair_code") or "")
        norm_code = normalize_pair_code(raw_code)

        with self._lock:
            self._prune_expired_pair_codes_locked(now)

            # Check IP brute-force window
            ip_fails = [t for t in self._ip_pair_failures.get(remote_ip, []) if now - t < PAIR_CODE_TTL_SECS]
            self._ip_pair_failures[remote_ip] = ip_fails
            if len(ip_fails) >= PAIR_MAX_FAILURES:
                return {"type": "paired", "ok": False, "error": "rate_limited"}

            entry = self._pair_codes.get(norm_code) if norm_code else None
            if entry is None or now >= float(entry.get("expires_at", 0)):
                if norm_code:
                    self._pair_codes.pop(norm_code, None)
                ip_fails.append(now)
                self._ip_pair_failures[remote_ip] = ip_fails
                # Also count failures against active codes and burn any code hitting PAIR_MAX_FAILURES
                burned_keys: list[str] = []
                for k, v in self._pair_codes.items():
                    v["failures"] = int(v.get("failures", 0)) + 1
                    if v["failures"] >= PAIR_MAX_FAILURES:
                        burned_keys.append(k)
                for k in burned_keys:
                    self._pair_codes.pop(k, None)
                if len(ip_fails) >= PAIR_MAX_FAILURES:
                    return {"type": "paired", "ok": False, "error": "rate_limited"}
                return {"type": "paired", "ok": False, "error": "invalid_or_expired_code"}

            # Valid code: immediately burn so it is strictly single-use
            self._pair_codes.pop(norm_code, None)

            device_id = generate_device_id()
            while device_id in self._devices:
                device_id = generate_device_id()
            device_token = generate_device_token()
            device_name = str(msg.get("device_name") or "").strip()[:80] or device_id
            platform = str(msg.get("platform") or "android-apk").strip()[:40]
            app_version = str(msg.get("app_version") or "1.0.0").strip()[:32]
            perms = normalize_permissions(msg.get("permissions"))
            label = str(entry.get("label") or "").strip() or device_name

            self._devices[device_id] = {
                "device_id": device_id,
                "label": label,
                "device_name": device_name,
                "platform": platform,
                "app_version": app_version,
                "token_hash": hash_token(device_token),
                "permissions": perms,
                "created_at": now,
                "last_seen": now,
                "revoked": False,
            }
            self._save_devices()

        return {
            "type": "paired",
            "ok": True,
            "device_id": device_id,
            "device_token": device_token,
            "label": label,
        }

    def _process_auth_message(
        self,
        msg: dict[str, Any],
        ws: Any,
        remote_ip: str,
    ) -> tuple[dict[str, Any], str | None, Any]:
        device_id = str(msg.get("device_id") or "").strip()
        device_token = str(msg.get("device_token") or "").strip()
        now = time.time()

        with self._lock:
            rec = self._devices.get(device_id)
            if not rec:
                return {"type": "authed", "ok": False, "error": "unauthorized"}, None, None
            if rec.get("revoked"):
                return {"type": "authed", "ok": False, "error": "revoked"}, None, None
            if not verify_token(device_token, str(rec.get("token_hash") or "")):
                return {"type": "authed", "ok": False, "error": "unauthorized"}, None, None

            device_name = str(msg.get("device_name") or rec.get("device_name") or device_id).strip()[:80]
            platform = str(msg.get("platform") or rec.get("platform") or "").strip()[:40]
            app_version = str(msg.get("app_version") or rec.get("app_version") or "").strip()[:32]
            perms = normalize_permissions(msg.get("permissions") if "permissions" in msg else rec.get("permissions"))
            battery = msg.get("battery")
            charging = msg.get("charging")
            paused = bool(msg.get("paused", False))
            screen_size = msg.get("screen_size") if isinstance(msg.get("screen_size"), list) else None
            fg_app = str(msg.get("foreground_app") or "").strip()[:160]

            rec["device_name"] = device_name
            if platform:
                rec["platform"] = platform
            if app_version:
                rec["app_version"] = app_version
            rec["permissions"] = perms
            rec["last_seen"] = now
            self._save_devices()

            old_conn = self._connections.get(device_id)
            old_ws = old_conn.ws if old_conn is not None else None
            self._connections[device_id] = _ConnectedDevice(
                device_id=device_id,
                ws=ws,
                label=str(rec.get("label") or device_name),
                device_name=device_name,
                platform=platform,
                app_version=app_version,
                permissions=perms,
                battery=int(battery) if isinstance(battery, (int, float)) else None,
                charging=bool(charging) if isinstance(charging, bool) else None,
                paused=paused,
                screen_size=screen_size,
                foreground_app=fg_app,
                connected_at=now,
                last_seen=now,
                remote_ip=remote_ip,
            )

        return {"type": "authed", "ok": True, "device_id": device_id}, device_id, old_ws

    def _process_status_update(self, device_id: str, msg: dict[str, Any]) -> None:
        now = time.time()
        with self._lock:
            conn = self._connections.get(device_id)
            if conn is None:
                return
            conn.last_seen = now
            if isinstance(msg.get("permissions"), dict):
                conn.permissions = normalize_permissions(msg["permissions"])
            if "paused" in msg:
                conn.paused = bool(msg["paused"])
            if isinstance(msg.get("battery"), (int, float)):
                conn.battery = int(msg["battery"])
            if isinstance(msg.get("charging"), bool):
                conn.charging = bool(msg["charging"])
            if isinstance(msg.get("screen_size"), list) and len(msg["screen_size"]) == 2:
                try:
                    conn.screen_size = [int(msg["screen_size"][0]), int(msg["screen_size"][1])]
                except Exception:
                    pass
            if "foreground_app" in msg:
                conn.foreground_app = str(msg.get("foreground_app") or "").strip()[:160]
            rec = self._devices.get(device_id)
            if rec is not None:
                rec["last_seen"] = now
                rec["permissions"] = dict(conn.permissions)

    def _process_cmd_result(self, device_id: str, msg: dict[str, Any]) -> None:
        req_id = str(msg.get("req_id") or "").strip()
        if not req_id:
            return
        with self._lock:
            entry = self._pending_cmds.get(req_id)
            if entry is None:
                return
            expected_dev, fut, action, params = entry
            if expected_dev != device_id:
                # Never allow another device to spoof a command response
                return
            self._pending_cmds.pop(req_id, None)

        res: dict[str, Any] = {
            "ok": bool(msg.get("ok", False)),
            "req_id": req_id,
            "device_id": device_id,
        }
        if res["ok"]:
            data = msg.get("data")
            res["data"] = data if isinstance(data, dict) else ({} if data is None else {"value": data})
            img_b64 = str(msg.get("image_b64") or "").strip()
            img_mime = str(msg.get("image_mime") or "image/png").strip()
            if img_b64:
                res["image_b64"] = img_b64
                res["image_mime"] = img_mime
                try:
                    raw_bytes = base64.b64decode(img_b64, validate=False)
                    already_gridded = isinstance(res["data"], dict) and bool(res["data"].get("grid"))
                    saved = save_screenshot_bytes(
                        raw_bytes,
                        prefix="photo" if action == "photo" else "shot",
                        image_mime=img_mime,
                        grid=bool(params.get("grid", False)) and not already_gridded,
                    )
                    res["image_path"] = str(saved)
                except Exception as exc:
                    state.log.warning("Failed to save screenshot for %s: %s", req_id, exc)
            warn = str(msg.get("sensitive_warning") or "").strip()
            if not warn and isinstance(res["data"], dict):
                fg = str(res["data"].get("foreground_app") or "")
                nodes = res["data"].get("nodes") if isinstance(res["data"].get("nodes"), list) else None
                warn = detect_sensitive_context(fg, nodes)
            res["sensitive_warning"] = warn
        else:
            res["code"] = int(msg.get("code", 500))
            res["error"] = str(msg.get("error") or "command_failed")

        if not fut.done():
            fut.set_result(res)

    # --- Command Dispatch ---

    def dispatch_command(
        self,
        action: str,
        params: dict[str, Any] | None = None,
        device: str = "",
        timeout: float = 25.0,
    ) -> dict[str, Any]:
        """Send an RPC command to a connected Android device and await its `cmd_result`."""
        act = str(action or "").strip().lower()
        p = dict(params) if isinstance(params, dict) else {}
        timeout = max(1.0, min(float(timeout), 120.0))

        with self._lock:
            if not self._running or self._loop is None or self._loop.is_closed():
                return {"ok": False, "code": 503, "error": "gateway_not_running"}
            dev_id, err = self._resolve_device_id_locked(device, online_only=True)
            if not dev_id:
                code = 503 if err == "no_device_connected" else 404
                return {"ok": False, "code": code, "error": err}
            conn = self._connections[dev_id]
            ws = conn.ws
            loop = self._loop

        req_id = generate_req_id()

        async def _send_and_wait() -> dict[str, Any]:
            fut: asyncio.Future[dict[str, Any]] = asyncio.get_running_loop().create_future()
            with self._lock:
                self._pending_cmds[req_id] = (dev_id, fut, act, p)
            payload = {
                "type": "cmd",
                "req_id": req_id,
                "action": act,
                "params": p,
            }
            try:
                await ws.send(json.dumps(payload, ensure_ascii=False))
                return await asyncio.wait_for(fut, timeout=timeout)
            except asyncio.TimeoutError:
                return {"ok": False, "code": 504, "error": f"command_timeout:{act}"}
            except Exception as exc:
                return {"ok": False, "code": 503, "error": f"send_failed:{exc}"}
            finally:
                with self._lock:
                    self._pending_cmds.pop(req_id, None)

        cfut = asyncio.run_coroutine_threadsafe(_send_and_wait(), loop)
        try:
            return cfut.result(timeout=timeout + 2.0)
        except Exception as exc:
            return {"ok": False, "code": 504, "error": f"dispatch_error:{exc}"}


# Module-level singleton started by `gravbox/app.py` when `android_gateway.enabled` is True
gateway = AndroidGateway()


def _load_rpc_secret(data_dir: Path, rpc_secret: str | None = None) -> str:
    if rpc_secret:
        return rpc_secret.strip()
    env_sec = (os.environ.get("GRAVBOX_ANDROID_RPC_SECRET") or "").strip()
    if env_sec:
        return env_sec
    sec_file = data_dir / ".rpc_secret"
    if not sec_file.is_file():
        raise FileNotFoundError(f"Missing Android gateway RPC secret: {sec_file}")
    return sec_file.read_text(encoding="utf-8").strip()


def call_gateway_rpc(
    path: str,
    payload: dict[str, Any] | None = None,
    method: str | None = None,
    rpc_port: int | None = None,
    data_dir: Path | str | None = None,
    rpc_secret: str | None = None,
    timeout: float = 30.0,
) -> dict[str, Any]:
    """
    Call the local `AndroidGateway` loopback HTTP RPC server (`127.0.0.1:<rpc_port>`)
    authenticated via `<data_dir>/.rpc_secret`.
    """
    settings = resolve_gateway_settings()
    eff_port = settings["rpc_port"] if rpc_port is None else int(rpc_port)
    eff_dir = settings["data_dir"] if data_dir is None else Path(data_dir)
    secret = _load_rpc_secret(eff_dir, rpc_secret=rpc_secret)

    eff_method = (method or ("POST" if payload is not None else "GET")).upper()
    url = f"http://127.0.0.1:{eff_port}{path}"
    data_bytes = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    headers = {
        "X-GravBox-RPC-Token": secret,
        "Accept": "application/json",
    }
    if data_bytes is not None:
        headers["Content-Type"] = "application/json; charset=utf-8"

    req = urllib.request.Request(url, data=data_bytes, headers=headers, method=eff_method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            parsed = json.loads(raw)
            return parsed if isinstance(parsed, dict) else {"ok": True, "data": parsed}
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        try:
            parsed = json.loads(body)
            if isinstance(parsed, dict):
                parsed.setdefault("http_status", exc.code)
                return parsed
        except Exception:
            pass
        return {"ok": False, "code": exc.code, "error": body or str(exc)}


def is_gateway_reachable(
    rpc_port: int | None = None,
    data_dir: Path | str | None = None,
    rpc_secret: str | None = None,
    timeout: float = 1.0,
) -> bool:
    """Return True if the local Android gateway loopback RPC endpoint is reachable and healthy."""
    try:
        res = call_gateway_rpc(
            "/rpc/status",
            method="GET",
            rpc_port=rpc_port,
            data_dir=data_dir,
            rpc_secret=rpc_secret,
            timeout=timeout,
        )
        return bool(res.get("ok"))
    except Exception:
        return False
