"""Local Android execution driver via ADB (with optional headless CLI fallbacks).

Used by both Mode B (GravBox running natively inside Android Termux) and Mode A
(`gravbox/mobile_node.py` running as a Termux peripheral node).
Enforces on-device emergency stop (`paused`) and granular `permissions` before
running any system command.
"""

from __future__ import annotations

import base64
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import signal
import subprocess
import tempfile
from typing import Any
import xml.etree.ElementTree as ET

from .android_protocol import (
    ACTION_PERMISSION_MAP,
    DEFAULT_PERMISSIONS,
    check_action_allowed,
    detect_sensitive_context,
    format_ui_tree,
    overlay_coordinate_grid,
)

ANDROID_KEYCODES: dict[str, str] = {
    "home": "3",
    "back": "4",
    "call": "5",
    "endcall": "6",
    "up": "19",
    "down": "20",
    "left": "21",
    "right": "22",
    "center": "23",
    "volup": "24",
    "volume_up": "24",
    "voldown": "25",
    "volume_down": "25",
    "power": "26",
    "camera": "27",
    "clear": "28",
    "tab": "61",
    "space": "62",
    "enter": "66",
    "return": "66",
    "del": "67",
    "backspace": "67",
    "menu": "82",
    "search": "84",
    "playpause": "85",
    "mute": "91",
    "pageup": "92",
    "pagedown": "93",
    "esc": "111",
    "escape": "111",
    "recents": "187",
    "recent": "187",
    "appswitch": "187",
    "overview": "187",
    "paste": "279",
}

TERMUX_TOOLS: tuple[str, ...] = (
    "termux-battery-status",
    "termux-notification-list",
    "termux-sms-list",
    "termux-clipboard-get",
    "termux-clipboard-set",
    "termux-camera-photo",
    "termux-location",
    "termux-open-url",
)

_BOUNDS_RE = re.compile(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]")
_WM_SIZE_RE = re.compile(r"(\d+)\s*x\s*(\d+)")
_FG_APP_RE = re.compile(r"([A-Za-z0-9_]+(?:\.[A-Za-z0-9_]+)+/[A-Za-z0-9_.$]+)")
_SAFE_ADB_ASCII_RE = re.compile(r"^[A-Za-z0-9._:@/+,=? -]+$")
_SAFE_PACKAGE_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z0-9_]+)+$")
_SAFE_KEYCODE_NAME_RE = re.compile(r"^KEYCODE_[A-Z0-9_]+$")
_FORBIDDEN_URL_SCHEMES = ("javascript:", "file:", "data:", "content:", "chrome://")


def parse_uiautomator_xml(xml_text: str) -> list[dict[str, Any]]:
    """
    Parse Android `uiautomator dump` XML into compact node dicts with center `(cx, cy)`
    coordinates and accessibility/password metadata.
    """
    if not xml_text:
        return []
    start = xml_text.find("<hierarchy")
    if start < 0:
        start = xml_text.find("<?xml")
    if start > 0:
        xml_text = xml_text[start:]
    end = xml_text.rfind("</hierarchy>")
    if end >= 0:
        xml_text = xml_text[: end + len("</hierarchy>")]

    try:
        root = ET.fromstring(xml_text.strip())
    except ET.ParseError:
        return []

    nodes: list[dict[str, Any]] = []
    for elem in root.iter("node"):
        attrib = elem.attrib
        text = (attrib.get("text") or "").strip()
        desc = (attrib.get("content-desc") or "").strip()
        res_id = (attrib.get("resource-id") or "").strip()
        cls = (attrib.get("class") or "").strip()
        pkg = (attrib.get("package") or "").strip()
        clickable = attrib.get("clickable") == "true"
        scrollable = attrib.get("scrollable") == "true"
        password = attrib.get("password") == "true"
        checkable = attrib.get("checkable") == "true"
        focusable = attrib.get("focusable") == "true"
        editable = "EditText" in cls or "AutoComplete" in cls

        if not (text or desc or clickable or editable or password or checkable or scrollable):
            continue

        bounds_raw = attrib.get("bounds") or ""
        m = _BOUNDS_RE.search(bounds_raw)
        if not m:
            continue
        x1, y1, x2, y2 = int(m.group(1)), int(m.group(2)), int(m.group(3)), int(m.group(4))
        if x2 <= x1 or y2 <= y1:
            continue
        cx = (x1 + x2) // 2
        cy = (y1 + y2) // 2

        nodes.append(
            {
                "text": text,
                "desc": desc,
                "resource_id": res_id,
                "class": cls,
                "package": pkg,
                "clickable": clickable,
                "editable": editable,
                "scrollable": scrollable,
                "focusable": focusable,
                "password": password,
                "bounds": [x1, y1, x2, y2],
                "cx": cx,
                "cy": cy,
            }
        )
    return nodes


def _is_simple_adb_ascii(text: str) -> bool:
    """Return True only when `text` can be safely passed to `adb shell input text`."""
    return bool(text) and text.isascii() and bool(_SAFE_ADB_ASCII_RE.fullmatch(text))


class LocalAndroidDriver:
    """Local Android device controller backed by `adb` and optional headless CLI fallbacks."""

    def __init__(self, adb_serial: str | None = None, adb_bin: str | None = None) -> None:
        self._adb_serial = (adb_serial or "").strip() or None
        self._adb_bin = (adb_bin or "").strip() or None

    def _find_adb(self) -> str | None:
        if self._adb_bin:
            return self._adb_bin
        return shutil.which("adb")

    def _resolve_adb_serial(self) -> str | None:
        if self._adb_serial:
            return self._adb_serial
        env_serial = (os.environ.get("GRAVBOX_ADB_SERIAL") or "").strip()
        if env_serial:
            return env_serial
        adb = self._find_adb()
        if not adb:
            return None
        try:
            proc = subprocess.run(
                [adb, "devices"],
                capture_output=True,
                text=True,
                timeout=6,
            )
            if proc.returncode != 0:
                return None
            for line in (proc.stdout or "").splitlines():
                parts = line.strip().split()
                if len(parts) >= 2 and parts[1] == "device":
                    return parts[0]
        except Exception:
            return None
        return None

    def _adb_base(self) -> list[str]:
        adb = self._find_adb()
        if not adb:
            raise FileNotFoundError("adb 未安装或不在 PATH 中（Termux 请执行 `pkg install android-tools` 并完成无线调试配对）")
        cmd = [adb]
        serial = self._resolve_adb_serial()
        if serial:
            cmd.extend(["-s", serial])
        return cmd

    def _run_adb_text(self, *args: str, timeout: float = 15.0) -> subprocess.CompletedProcess[str]:
        cmd = self._adb_base() + list(args)
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)

    def _run_adb_bytes(self, *args: str, timeout: float = 15.0) -> subprocess.CompletedProcess[bytes]:
        cmd = self._adb_base() + list(args)
        return subprocess.run(cmd, capture_output=True, timeout=timeout)

    def probe_environment(self) -> dict[str, Any]:
        """Inspect local ADB and optional legacy Termux CLI binary readiness."""
        adb_path = self._find_adb()
        serial = self._resolve_adb_serial() if adb_path else None
        termux_avail = {name: bool(shutil.which(name)) for name in TERMUX_TOOLS}
        return {
            "adb_available": bool(adb_path),
            "adb_serial": serial or "",
            "adb_connected": bool(serial),
            "termux_api": termux_avail,
            "termux_api_ready": any(termux_avail.values()),
        }

    def _get_foreground_app(self) -> str:
        if not self._find_adb():
            return ""
        for cmd in (
            ("shell", "dumpsys", "window", "displays"),
            ("shell", "dumpsys", "window"),
            ("shell", "dumpsys", "activity", "activities"),
        ):
            try:
                proc = self._run_adb_text(*cmd, timeout=5.0)
                if proc.returncode != 0 or not proc.stdout:
                    continue
                for line in proc.stdout.splitlines():
                    if any(k in line for k in ("mCurrentFocus", "mFocusedApp", "topResumedActivity", "mResumedActivity")):
                        m = _FG_APP_RE.search(line)
                        if m:
                            return m.group(1)
            except Exception:
                continue
        return ""

    def _get_screen_size(self) -> list[int] | None:
        if not self._find_adb():
            return None
        try:
            proc = self._run_adb_text("shell", "wm", "size", timeout=5.0)
            if proc.returncode == 0 and proc.stdout:
                matches = _WM_SIZE_RE.findall(proc.stdout)
                if matches:
                    w, h = matches[-1]
                    return [int(w), int(h)]
        except Exception:
            pass
        return None

    def _get_battery_info(self) -> dict[str, Any]:
        t_bat = shutil.which("termux-battery-status")
        if t_bat:
            try:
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
                proc = subprocess.Popen([t_bat], **popen_kwargs)
                try:
                    stdout, _ = proc.communicate(timeout=3.0)
                except subprocess.TimeoutExpired:
                    try:
                        if os.name == "posix" and hasattr(os, "killpg"):
                            os.killpg(proc.pid, signal.SIGKILL)
                        else:
                            proc.kill()
                    except Exception:
                        pass
                    try:
                        proc.communicate(timeout=1.0)
                    except Exception:
                        pass
                    stdout = ""
                if proc.returncode == 0 and (stdout or "").strip():
                    data = json.loads(stdout)
                    if isinstance(data, dict):
                        status_str = str(data.get("status") or "").upper()
                        return {
                            "battery": data.get("percentage"),
                            "charging": status_str in ("CHARGING", "FULL"),
                            "plugged": str(data.get("plugged") or ""),
                            "temperature": data.get("temperature"),
                        }
            except Exception:
                pass
        if self._find_adb():
            try:
                proc = self._run_adb_text("shell", "dumpsys", "battery", timeout=5.0)
                if proc.returncode == 0 and proc.stdout:
                    level = None
                    charging = None
                    for line in proc.stdout.splitlines():
                        low = line.strip().lower()
                        if low.startswith("level:"):
                            val = low.split(":", 1)[1].strip()
                            if val.isdigit():
                                level = int(val)
                        elif low.startswith(("ac powered:", "usb powered:", "wireless powered:")):
                            if "true" in low:
                                charging = True
                    return {"battery": level, "charging": bool(charging) if charging is not None else False}
            except Exception:
                pass
        return {"battery": None, "charging": None}

    def execute(
        self,
        action: str,
        params: dict[str, Any] | None = None,
        permissions: dict[str, Any] | None = None,
        paused: bool = False,
    ) -> dict[str, Any]:
        """
        Execute a local Android action with strict emergency-stop and permission enforcement.
        Returns a protocol-compatible result dict (`ok`, `data`, optional `image_b64`, `image_mime`,
        `sensitive_warning`, or `code` + `error`).
        """
        act = str(action or "").strip().lower()
        eff_perms = DEFAULT_PERMISSIONS if permissions is None else permissions
        allowed, code, err = check_action_allowed(act, permissions=eff_perms, paused=bool(paused))
        if not allowed:
            return {"ok": False, "code": code, "error": err}

        p = params if isinstance(params, dict) else {}
        handlers = {
            "status": self._act_status,
            "shot": self._act_shot,
            "ui": self._act_ui,
            "tap": self._act_tap,
            "swipe": self._act_swipe,
            "type": self._act_type,
            "key": self._act_key,
            "open": self._act_open,
            "notify": self._act_notify,
            "sms": self._act_sms,
            "clip_get": self._act_clip_get,
            "clip_set": self._act_clip_set,
            "photo": self._act_photo,
            "location": self._act_location,
        }
        fn = handlers.get(act)
        if fn is None:
            return {"ok": False, "code": 501, "error": f"unsupported_action:{act}"}
        try:
            return fn(p)
        except FileNotFoundError as exc:
            return {"ok": False, "code": 501, "error": str(exc)}
        except ValueError as exc:
            return {"ok": False, "code": 400, "error": str(exc)}
        except subprocess.TimeoutExpired:
            return {"ok": False, "code": 504, "error": f"timeout:{act}"}
        except Exception as exc:
            return {"ok": False, "code": 500, "error": str(exc)}

    def _act_status(self, _params: dict[str, Any]) -> dict[str, Any]:
        env_info = self.probe_environment()
        bat = self._get_battery_info()
        screen_size = self._get_screen_size()
        fg_app = self._get_foreground_app()
        return {
            "ok": True,
            "data": {
                "platform": "termux-local",
                "battery": bat.get("battery"),
                "charging": bat.get("charging"),
                "screen_size": screen_size,
                "foreground_app": fg_app,
                "adb_available": env_info["adb_available"],
                "adb_connected": env_info["adb_connected"],
                "adb_serial": env_info["adb_serial"],
                "termux_api_ready": env_info["termux_api_ready"],
                "termux_api": env_info["termux_api"],
            },
            "sensitive_warning": detect_sensitive_context(fg_app),
        }

    def _act_shot(self, params: dict[str, Any]) -> dict[str, Any]:
        proc = self._run_adb_bytes("exec-out", "screencap", "-p", timeout=20.0)
        if proc.returncode != 0 or not proc.stdout:
            err = (proc.stderr or b"").decode("utf-8", errors="ignore").strip()
            return {"ok": False, "code": 500, "error": f"screencap_failed:{err or proc.returncode}"}
        raw_png = proc.stdout
        if not raw_png.startswith(b"\x89PNG\r\n\x1a\n"):
            return {"ok": False, "code": 500, "error": "screencap_invalid_png"}
        use_grid = bool(params.get("grid", False))
        final_bytes = overlay_coordinate_grid(raw_png) if use_grid else raw_png
        fg_app = self._get_foreground_app()
        warn = detect_sensitive_context(fg_app)
        return {
            "ok": True,
            "data": {
                "foreground_app": fg_app,
                "grid": use_grid,
                "bytes": len(final_bytes),
            },
            "image_b64": base64.b64encode(final_bytes).decode("ascii"),
            "image_mime": "image/png",
            "sensitive_warning": warn,
        }

    def _act_ui(self, params: dict[str, Any]) -> dict[str, Any]:
        xml_text = ""
        proc = self._run_adb_text("exec-out", "uiautomator", "dump", "/dev/tty", timeout=20.0)
        if proc.returncode == 0 and "<hierarchy" in (proc.stdout or ""):
            xml_text = proc.stdout
        else:
            dump_path = "/sdcard/window_dump.xml"
            p_dump = self._run_adb_text("shell", "uiautomator", "dump", dump_path, timeout=20.0)
            if p_dump.returncode != 0:
                err = (p_dump.stderr or p_dump.stdout or "").strip()
                return {"ok": False, "code": 500, "error": f"uiautomator_failed:{err or p_dump.returncode}"}
            p_cat = self._run_adb_text("exec-out", "cat", dump_path, timeout=15.0)
            try:
                self._run_adb_text("shell", "rm", "-f", dump_path, timeout=5.0)
            except Exception:
                pass
            if p_cat.returncode != 0 or "<hierarchy" not in (p_cat.stdout or ""):
                return {"ok": False, "code": 500, "error": "uiautomator_empty_dump"}
            xml_text = p_cat.stdout

        nodes = parse_uiautomator_xml(xml_text)
        max_items = max(10, min(int(params.get("max_items", 60)), 150))
        fg_app = self._get_foreground_app()
        warn = detect_sensitive_context(fg_app, nodes)
        return {
            "ok": True,
            "data": {
                "foreground_app": fg_app,
                "count": len(nodes),
                "nodes": nodes[:max_items],
                "summary": format_ui_tree(nodes, max_items=max_items),
            },
            "sensitive_warning": warn,
        }

    def _act_tap(self, params: dict[str, Any]) -> dict[str, Any]:
        x = int(params["x"])
        y = int(params["y"])
        if not (0 <= x <= 10000 and 0 <= y <= 10000):
            raise ValueError(f"coordinate_out_of_range:({x},{y})")
        proc = self._run_adb_text("shell", "input", "tap", str(x), str(y), timeout=10.0)
        if proc.returncode != 0:
            err = (proc.stderr or proc.stdout or "").strip()
            return {"ok": False, "code": 500, "error": f"tap_failed:{err or proc.returncode}"}
        return {"ok": True, "data": {"x": x, "y": y}}

    def _act_swipe(self, params: dict[str, Any]) -> dict[str, Any]:
        x1, y1 = int(params["x1"]), int(params["y1"])
        x2, y2 = int(params["x2"]), int(params["y2"])
        ms = max(50, min(int(params.get("duration_ms", 300)), 5000))
        for v in (x1, y1, x2, y2):
            if not (0 <= v <= 10000):
                raise ValueError(f"coordinate_out_of_range:{v}")
        proc = self._run_adb_text(
            "shell", "input", "swipe", str(x1), str(y1), str(x2), str(y2), str(ms), timeout=12.0
        )
        if proc.returncode != 0:
            err = (proc.stderr or proc.stdout or "").strip()
            return {"ok": False, "code": 500, "error": f"swipe_failed:{err or proc.returncode}"}
        return {"ok": True, "data": {"x1": x1, "y1": y1, "x2": x2, "y2": y2, "duration_ms": ms}}

    def _act_type(self, params: dict[str, Any]) -> dict[str, Any]:
        text = str(params.get("text") or "")
        enter = bool(params.get("enter", False))
        if not text:
            raise ValueError("empty_text")

        method = ""
        if _is_simple_adb_ascii(text):
            escaped = text.replace(" ", "%s")
            proc = self._run_adb_text("shell", "input", "text", escaped, timeout=15.0)
            if proc.returncode != 0:
                err = (proc.stderr or proc.stdout or "").strip()
                return {"ok": False, "code": 500, "error": f"input_text_failed:{err or proc.returncode}"}
            method = "adb_input_text"
        else:
            # Chinese / Unicode / special characters: clipboard + KEYCODE_PASTE (279)
            clip_ok = False
            t_clip = shutil.which("termux-clipboard-set")
            if t_clip:
                p_clip = subprocess.run(
                    [t_clip],
                    input=text,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    timeout=10.0,
                )
                if p_clip.returncode == 0:
                    clip_ok = True
                    method = "termux_clipboard_paste"
            if not clip_ok and self._find_adb():
                # Fallback on Android 12+ via `adb shell cmd clipboard set` (shell-quoted)
                p_adb_clip = self._run_adb_text(
                    "shell", "cmd", "clipboard", "set", "text", shlex.quote(text), timeout=10.0
                )
                if p_adb_clip.returncode == 0:
                    clip_ok = True
                    method = "adb_clipboard_paste"
            if not clip_ok:
                return {
                    "ok": False,
                    "code": 501,
                    "error": "clipboard_paste_unavailable:use_gravbox_app_or_android12_adb_clipboard",
                }
            p_paste = self._run_adb_text("shell", "input", "keyevent", "279", timeout=10.0)
            if p_paste.returncode != 0:
                err = (p_paste.stderr or p_paste.stdout or "").strip()
                return {"ok": False, "code": 500, "error": f"paste_keyevent_failed:{err or p_paste.returncode}"}

        if enter:
            p_ent = self._run_adb_text("shell", "input", "keyevent", "66", timeout=10.0)
            if p_ent.returncode != 0:
                err = (p_ent.stderr or p_ent.stdout or "").strip()
                return {"ok": False, "code": 500, "error": f"enter_keyevent_failed:{err or p_ent.returncode}"}

        return {"ok": True, "data": {"length": len(text), "method": method, "enter": enter}}

    def _act_key(self, params: dict[str, Any]) -> dict[str, Any]:
        raw = str(params.get("name") or params.get("key") or "").strip()
        if not raw:
            raise ValueError("empty_key_name")
        low = raw.lower()
        if low in ANDROID_KEYCODES:
            keycode = ANDROID_KEYCODES[low]
        elif raw.isdigit():
            keycode = raw
        elif _SAFE_KEYCODE_NAME_RE.fullmatch(raw.upper()):
            keycode = raw.upper()
        else:
            raise ValueError(f"unsupported_key:{raw}")
        proc = self._run_adb_text("shell", "input", "keyevent", keycode, timeout=10.0)
        if proc.returncode != 0:
            err = (proc.stderr or proc.stdout or "").strip()
            return {"ok": False, "code": 500, "error": f"keyevent_failed:{err or proc.returncode}"}
        return {"ok": True, "data": {"key": raw, "keycode": keycode}}

    def _act_open(self, params: dict[str, Any]) -> dict[str, Any]:
        target = str(params.get("target") or params.get("url") or "").strip()
        if not target:
            raise ValueError("empty_target")
        low = target.lower()
        if low.startswith(_FORBIDDEN_URL_SCHEMES):
            raise ValueError(f"forbidden_url_scheme:{target.split(':', 1)[0]}")

        is_url = "://" in target or target.startswith(("www.", "http://", "https://"))
        if is_url:
            url = target if "://" in target else f"https://{target}"
            if any(c in url for c in ("\n", "\r", "\x00")):
                raise ValueError("invalid_url_characters")
            t_open = shutil.which("termux-open-url")
            if t_open:
                proc = subprocess.run([t_open, url], capture_output=True, text=True, timeout=12.0)
                if proc.returncode == 0:
                    return {"ok": True, "data": {"target": url, "method": "termux-open-url"}}
            proc = self._run_adb_text(
                "shell", "am", "start", "-a", "android.intent.action.VIEW", "-d", shlex.quote(url), timeout=12.0
            )
            if proc.returncode != 0:
                err = (proc.stderr or proc.stdout or "").strip()
                return {"ok": False, "code": 500, "error": f"open_url_failed:{err or proc.returncode}"}
            return {"ok": True, "data": {"target": url, "method": "adb_am_start"}}

        if not _SAFE_PACKAGE_RE.fullmatch(target):
            raise ValueError(f"invalid_package_name:{target}")
        proc = self._run_adb_text(
            "shell", "monkey", "-p", target, "-c", "android.intent.category.LAUNCHER", "1", timeout=12.0
        )
        if proc.returncode != 0:
            err = (proc.stderr or proc.stdout or "").strip()
            return {"ok": False, "code": 500, "error": f"open_app_failed:{err or proc.returncode}"}
        return {"ok": True, "data": {"target": target, "method": "adb_monkey"}}

    def _act_notify(self, params: dict[str, Any]) -> dict[str, Any]:
        tool = shutil.which("termux-notification-list")
        if not tool:
            return {"ok": False, "code": 501, "error": "termux_notification_list_unavailable"}
        proc = subprocess.run([tool], capture_output=True, text=True, timeout=12.0)
        if proc.returncode != 0:
            err = (proc.stderr or proc.stdout or "").strip()
            return {"ok": False, "code": 500, "error": f"notify_failed:{err or proc.returncode}"}
        raw = json.loads(proc.stdout or "[]")
        items = raw if isinstance(raw, list) else []
        limit = max(1, min(int(params.get("limit", 25)), 50))
        return {"ok": True, "data": {"notifications": items[:limit], "count": len(items)}}

    def _act_sms(self, params: dict[str, Any]) -> dict[str, Any]:
        tool = shutil.which("termux-sms-list")
        if not tool:
            return {"ok": False, "code": 501, "error": "termux_sms_list_unavailable"}
        limit = max(1, min(int(params.get("limit", 10)), 50))
        proc = subprocess.run([tool, "-l", str(limit)], capture_output=True, text=True, timeout=15.0)
        if proc.returncode != 0:
            err = (proc.stderr or proc.stdout or "").strip()
            return {"ok": False, "code": 500, "error": f"sms_failed:{err or proc.returncode}"}
        raw = json.loads(proc.stdout or "[]")
        items = raw if isinstance(raw, list) else []
        return {"ok": True, "data": {"messages": items[:limit], "count": len(items)}}

    def _act_clip_get(self, _params: dict[str, Any]) -> dict[str, Any]:
        tool = shutil.which("termux-clipboard-get")
        if not tool:
            return {"ok": False, "code": 501, "error": "termux_clipboard_get_unavailable"}
        proc = subprocess.run([tool], capture_output=True, text=True, encoding="utf-8", timeout=10.0)
        if proc.returncode != 0:
            err = (proc.stderr or proc.stdout or "").strip()
            return {"ok": False, "code": 500, "error": f"clip_get_failed:{err or proc.returncode}"}
        return {"ok": True, "data": {"text": proc.stdout or ""}}

    def _act_clip_set(self, params: dict[str, Any]) -> dict[str, Any]:
        text = str(params.get("text") or "")
        tool = shutil.which("termux-clipboard-set")
        if not tool:
            return {"ok": False, "code": 501, "error": "termux_clipboard_set_unavailable"}
        proc = subprocess.run(
            [tool],
            input=text,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=10.0,
        )
        if proc.returncode != 0:
            err = (proc.stderr or proc.stdout or "").strip()
            return {"ok": False, "code": 500, "error": f"clip_set_failed:{err or proc.returncode}"}
        return {"ok": True, "data": {"length": len(text)}}

    def _act_photo(self, params: dict[str, Any]) -> dict[str, Any]:
        tool = shutil.which("termux-camera-photo")
        if not tool:
            return {"ok": False, "code": 501, "error": "termux_camera_photo_unavailable"}
        cam = str(params.get("camera") or "back").strip().lower()
        cam_id = "1" if cam in ("front", "1") else "0"
        fd, tmp_name = tempfile.mkstemp(prefix="gravbox_cam_", suffix=".jpg")
        os.close(fd)
        tmp_path = Path(tmp_name)
        try:
            proc = subprocess.run([tool, "-c", cam_id, str(tmp_path)], capture_output=True, text=True, timeout=20.0)
            if proc.returncode != 0 or not tmp_path.is_file() or tmp_path.stat().st_size == 0:
                err = (proc.stderr or proc.stdout or "").strip()
                return {"ok": False, "code": 500, "error": f"photo_failed:{err or proc.returncode}"}
            img_bytes = tmp_path.read_bytes()
        finally:
            tmp_path.unlink(missing_ok=True)
        return {
            "ok": True,
            "data": {"camera": "front" if cam_id == "1" else "back", "bytes": len(img_bytes)},
            "image_b64": base64.b64encode(img_bytes).decode("ascii"),
            "image_mime": "image/jpeg",
            "sensitive_warning": "",
        }

    def _act_location(self, params: dict[str, Any]) -> dict[str, Any]:
        tool = shutil.which("termux-location")
        if not tool:
            return {"ok": False, "code": 501, "error": "termux_location_unavailable"}
        provider = str(params.get("provider") or "network").strip().lower()
        if provider not in ("gps", "network", "passive"):
            provider = "network"
        proc = subprocess.run([tool, "-p", provider], capture_output=True, text=True, timeout=25.0)
        if proc.returncode != 0:
            err = (proc.stderr or proc.stdout or "").strip()
            return {"ok": False, "code": 500, "error": f"location_failed:{err or proc.returncode}"}
        data = json.loads(proc.stdout or "{}")
        if not isinstance(data, dict):
            data = {"raw": data}
        return {"ok": True, "data": data}
