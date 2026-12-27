"""
GravBox Owner-Only Dedicated X / Twitter Dual-Channel Browsing Plugin (`/x`).

Provides smart dual-channel X browsing across headful desktop Chrome (`tools/desktop_ctl.py`)
and paired Android phones (`tools/android_ctl.py`), letting the bot dynamically pick the best
free, logged-in channel (or follow Owner's preference), while strictly honoring multi-bot
peripheral trust and exclusive hardware leases (`gravbox/peripheral_trust.py`).

Enable it by:
  1. Copying this template into `<BASE_DIR>/plugins/x_browse.py` (or toggling it in Android App -> Plugins):
       cp plugins/x_browse.example.py plugins/x_browse.py
       sudo systemctl restart feishu-agy.service
  2. Binding the bot's dedicated X account and signing in from Owner private chat:
       /x account @your_bot_handle
       /x login browser   # or: /x login phone
       /x verify browser  # or: /x verify phone

Security & Safety Redlines:
  - Strictly `scope = "owner"` (fail-closed): NEVER visible or callable in Guest p2p or Group chats.
  - Enforces `gravbox.peripheral_trust`: untrusted (`internal_only`) bots see NO X browsing tools
    and cannot invoke `desktop_ctl.py` / `android_ctl.py`.
  - Acquires exclusive `"owner"` peripheral leases (`desktop` / `android`) around every active
    browsing/login/verify action and ALWAYS releases them in `finally`.
  - NEVER stores raw X passwords and NEVER attempts to bypass CAPTCHA, 2FA, or Cloudflare challenges.
  - Allows browsing, searching, reading, liking (点赞), and bookmarking (收藏); STRICTLY FORBIDS
    posting tweets, replying, quoting, DMing, or following any human stranger.
  - Supports natural, authentic human reactions (including casual profanity/slang when
    `allow_profanity: true`, the default) while strictly scrubbing secrets/tokens/passwords.

Optional `config.json` -> `plugins.config.x_browse`:
  {
    "bot_x_handle": "",
    "preferred_channel": "auto",
    "min_phone_battery": 20,
    "cdp_url": "http://127.0.0.1:9222",
    "novnc_port": 6080,
    "lease_ttl_secs": 180,
    "allow_profanity": true,
    "inject_prompt_hint": true,
    "max_recent_interactions": 50
  }
"""

from __future__ import annotations

import datetime
import json
import os
from pathlib import Path
import re
import socket
import threading
import time
from typing import Any
from urllib.parse import quote_plus, urlparse
import urllib.request

from gravbox import state
from gravbox.plugins import GravBoxPlugin, PluginAPI
from gravbox.state import RequestContext

_X_HOME_URL = "https://x.com/home"
_X_LOGIN_URL = "https://x.com/i/flow/login"
_X_SEARCH_URL_TMPL = "https://x.com/search?q={query}&src=typed_query"

_CHANNEL_ALIASES: dict[str, str] = {
    "auto": "auto",
    "自动": "auto",
    "browser": "browser",
    "desktop": "browser",
    "chrome": "browser",
    "web": "browser",
    "浏览器": "browser",
    "桌面": "browser",
    "phone": "phone",
    "android": "phone",
    "mobile": "phone",
    "app": "phone",
    "手机": "phone",
}

_X_HANDLE_RE = re.compile(r"^[A-Za-z0-9_]{1,15}$")
_URL_RE = re.compile(r"https?://[^\s`'\"<>)\]]+")
_UI_COORD_RE = re.compile(r"\((\d+)\s*,\s*(\d+)\)")
_UI_BOUNDS_RE = re.compile(r"\[(\d+)\s*,\s*(\d+)\]\s*\[(\d+)\s*,\s*(\d+)\]")

_SECRET_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\b(?:sk|pk|rk|ak|ghp|gho|glpat|xoxb|xoxp|AIza)[-_A-Za-z0-9]{12,}\b"),
    re.compile(r"\bcli_[A-Za-z0-9]{10,}\b"),
    re.compile(
        r"(?i)\b(?:app_secret|api_key|access_token|refresh_token|private_key|"
        r"password|passwd|auth_token|x_password|ct0|cookie)\s*[:=]\s*\S+"
    ),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._\-]{12,}"),
)

_LOGIN_URL_MARKERS: tuple[str, ...] = (
    "/i/flow/login",
    "/i/flow/signup",
    "/login",
    "/logout",
    "/account/access",
    "/account/login_verification",
)

_AUTH_URL_MARKERS: tuple[str, ...] = (
    "/home",
    "/explore",
    "/notifications",
    "/messages",
    "/i/bookmarks",
    "/i/lists",
    "/search",
    "/compose",
)

_CHALLENGE_KEYWORDS: tuple[str, ...] = (
    "verify you are human",
    "human verification",
    "arkose",
    "funcaptcha",
    "recaptcha",
    "hcaptcha",
    "cloudflare",
    "just a moment",
    "confirm your identity",
    "confirmation code",
    "verification code",
    "two-factor",
    "2fa",
    "unusual login activity",
    "suspicious login",
    "authenticate your account",
    "人机验证",
    "图形验证码",
    "安全验证",
    "输入验证码",
    "两步验证",
    "二次验证",
    "安全告警",
)

_BROWSER_LOGIN_TEXT_MARKERS: tuple[str, ...] = (
    "sign in to x",
    "log in to x",
    "sign in to twitter",
    "log in to twitter",
    "登录 x",
    "加入 x",
    "join today",
    "happening now",
    "phone, email, or username",
    "手机号码、邮件地址或用户名",
    "enter your password",
    "输入你的密码",
)

_BROWSER_TIMELINE_MARKERS: tuple[str, ...] = (
    "for you",
    "following",
    "what is happening",
    "what's happening",
    "bookmarks",
    "notifications",
    "explore",
    "为你推荐",
    "正在关注",
    "有什么新鲜事",
    "书签",
    "通知",
    "主页 / x",
    "home / x",
)

_PHONE_LOGIN_MARKERS: tuple[str, ...] = (
    "sign in",
    "log in",
    "create account",
    "phone, email, or username",
    "enter your password",
    "forgot password",
    "登录",
    "创建账号",
    "注册",
    "输入密码",
    "忘记密码",
    "password",
)

_PHONE_TIMELINE_MARKERS: tuple[str, ...] = (
    "for you",
    "following",
    '"home"',
    "desc=home",
    "home tab",
    "search and explore",
    "notifications",
    "bookmarks",
    "grok",
    "new post",
    "为你推荐",
    "正在关注",
    "主页",
    "探索",
    "通知",
    "书签",
    "发帖",
)

_TOOL_ERROR_MARKERS: tuple[str, ...] = (
    "脚本执行失败",
    "执行超时",
    "执行异常",
    "操作失败",
    "无法连接",
    "no_device_connected",
    "paused_by_device",
    "gateway_not_running",
    "permission_disabled_on_device",
)

# Pure module-level string literal (AST-discoverable by gravbox/mobile_node.py!)
_X_BROWSE_AGENT_INSTRUCTIONS = (
    "仅管理员私聊且已获外设信任授权的 Bot 可用：通过 `/x` 或自主选择桌面浏览器 (`python3 tools/desktop_ctl.py`)"
    " 与 Android 手机 (`python3 tools/android_ctl.py`) 双通道刷 X / 推特"
    "（支持 `/x status`、`/x account <handle>`、`/x channel <auto|browser|phone>`、`/x login [browser|phone]`、"
    "`/x verify [browser|phone]`、`/x feed [auto|browser|phone]`、`/x search <关键词> [auto|browser|phone]`、"
    "`/x likes`、`/x bookmarks`）。"
    "操作前先确认已登录机器人专属 X 账号，遇到退出登录/验证码/2FA/Cloudflare 立即暂停并请管理员人工处理；"
    "允许浏览、搜索、点赞、收藏，严禁发推、回复、引用转发、私信或关注任何陌生人类。"
)

_X_USAGE = (
    "**X / 推特双通道浏览用法（仅管理员私聊）**\n"
    "- `/x` 或 `/x status`：查看外设信任状态、已绑定机器人 X 账号、浏览器与手机就绪/登录/租约状态及近期互动\n"
    "- `/x account <handle>`：绑定或查看机器人专属 X 账号（仅填用户名，严禁输入密码）\n"
    "- `/x channel <auto|browser|phone>`：切换偏好通道（默认 `auto` 由机器人自动择优）\n"
    "- `/x login [browser|phone]`：打开登录页或截屏，引导管理员通过 noVNC 或手机亲自登录机器人专属账号\n"
    "- `/x verify [browser|phone]`：实时检测浏览器标签页或手机 UI 是否已登录并更新登录态\n"
    "- `/x feed [auto|browser|phone]`：获取外设租约后打开 X 主页时间线并返回截图与摘要\n"
    "- `/x search <关键词> [auto|browser|phone]`：在 X 搜索关键词并返回截图与摘要\n"
    "- `/x likes` · `/x bookmarks`：查看（或 `add <摘要>` 记录）近期点赞与收藏\n"
    "- `/x tone [raw|clean]`：切换分享观感时的语气（默认 `raw` 允许自然口语与脏话）\n"
    "- `/x help`：显示本帮助\n\n"
    "安全红线：允许浏览、搜索、点赞、收藏；**严禁**发推、回复、引用转发、私信或关注任何陌生人类；"
    "遇到登录页/验证码/2FA 立即暂停并交由管理员人工处理。"
)


def _load_peripheral_trust() -> Any | None:
    try:
        from gravbox import peripheral_trust  # type: ignore[import-not-found]

        return peripheral_trust
    except Exception:
        return None


def scrub_secrets(text: str) -> str:
    """Scrub API keys, tokens, passwords, and cookies without censoring casual profanity."""
    s = str(text or "")
    for pat in _SECRET_PATTERNS:
        s = pat.sub("[REDACTED]", s)
    return s


# Underscore alias for internal/test convenience
_scrub_secrets = scrub_secrets


def _normalize_channel(raw: str) -> str | None:
    key = (raw or "").strip().lower()
    if not key:
        return "auto"
    return _CHANNEL_ALIASES.get(key)


def _lease_holder(lease: dict[str, Any] | None) -> str:
    if not isinstance(lease, dict):
        return ""
    for k in ("bot_handle", "holder", "owner", "bot"):
        val = str(lease.get(k) or "").strip().lower()
        if val:
            return val
    return ""


def _is_x_host(url: str) -> bool:
    try:
        host = (urlparse(url).hostname or "").strip().lower()
    except Exception:
        return False
    return host == "x.com" or host.endswith(".x.com") or host == "twitter.com" or host.endswith(".twitter.com")


def _extract_urls(text: str) -> list[str]:
    if not text:
        return []
    return _URL_RE.findall(text)


def _looks_like_tool_error(out: str) -> bool:
    low = (out or "").strip().lower()
    if not low:
        return True
    for marker in _TOOL_ERROR_MARKERS:
        if marker in low:
            return True
    return False


def _has_challenge_signal(text: str) -> bool:
    low = (text or "").lower()
    return any(kw in low for kw in _CHALLENGE_KEYWORDS)


def _classify_x_tab(url: str, title: str = "") -> tuple[bool, bool | None]:
    """Return `(is_login_screen, logged_in_live)` for an open x.com/twitter.com browser tab."""
    low_url = (url or "").strip().lower()
    low_title = (title or "").strip().lower()
    if not low_url or not _is_x_host(low_url):
        return False, None

    path = (urlparse(low_url).path or "/").rstrip("/") or "/"
    if any(m in path for m in _LOGIN_URL_MARKERS):
        return True, False
    if any(m in low_title for m in ("log in to x", "sign in to x", "登录 x", "log in / x")):
        return True, False
    if any(path == m or path.startswith(m + "/") for m in _AUTH_URL_MARKERS):
        return False, True
    if any(m in low_title for m in ("home / x", "主页 / x", "explore / x", "bookmarks / x", "notifications / x")):
        return False, True
    if path == "/" and any(m in low_title for m in ("it’s what’s happening", "it's what's happening", "正在发生")):
        return True, False
    return False, None


def _analyze_browser_x_login(probe_url: str, output_text: str, bot_handle: str = "") -> dict[str, Any]:
    """Analyze browser URL & visible text to determine X login / challenge state."""
    urls = _extract_urls(output_text)
    eff_url = next((u for u in urls if _is_x_host(u)), "") or (probe_url if _is_x_host(probe_url) else "")
    low_text = (output_text or "").lower()

    if _looks_like_tool_error(output_text) and not eff_url:
        return {
            "status": "error",
            "logged_in": False,
            "url": eff_url,
            "handle_matched": False,
            "detail": "未能读取浏览器页面（工具执行异常或未响应）",
        }

    if _has_challenge_signal(output_text) or (eff_url and "/account/access" in eff_url.lower()):
        return {
            "status": "challenge",
            "logged_in": False,
            "url": eff_url,
            "handle_matched": False,
            "detail": "检测到登录验证 / 验证码 / 2FA / Cloudflare 挑战页面，已自动暂停，请管理员人工接管",
        }

    is_login_tab, live_logged_in = _classify_x_tab(eff_url, "")
    if is_login_tab:
        return {
            "status": "logged_out",
            "logged_in": False,
            "url": eff_url,
            "handle_matched": False,
            "detail": f"当前停留在 X 登录页（`{eff_url}`），尚未登录",
        }

    has_login_text = any(m in low_text for m in _BROWSER_LOGIN_TEXT_MARKERS)
    has_timeline_text = any(m in low_text for m in _BROWSER_TIMELINE_MARKERS)
    clean_handle = (bot_handle or "").strip().lstrip("@").lower()
    handle_matched = bool(clean_handle and f"@{clean_handle}" in low_text)

    if has_login_text and not has_timeline_text:
        return {
            "status": "logged_out",
            "logged_in": False,
            "url": eff_url,
            "handle_matched": False,
            "detail": "页面显示 X 登录提示，尚未登录机器人专属账号",
        }

    if live_logged_in is True or (eff_url and has_timeline_text) or handle_matched:
        detail = f"已确认处于 X 登录态（`{eff_url or _X_HOME_URL}`）"
        if clean_handle:
            detail += f" · 页面检测到 `@{clean_handle}`" if handle_matched else f" · 请核对当前账号确为 `@{clean_handle}`"
        return {
            "status": "logged_in",
            "logged_in": True,
            "url": eff_url,
            "handle_matched": handle_matched,
            "detail": detail,
        }

    if not eff_url:
        return {
            "status": "not_on_x",
            "logged_in": False,
            "url": "",
            "handle_matched": False,
            "detail": "当前浏览器焦点页不是 X / Twitter 页面",
        }

    return {
        "status": "unknown",
        "logged_in": False,
        "url": eff_url,
        "handle_matched": handle_matched,
        "detail": f"页面位于 `{eff_url}`，但未能明确识别主页时间线，请目视截图或重新执行 `/x verify browser`",
    }


def _analyze_phone_x_login(ui_text: str, bot_handle: str = "") -> dict[str, Any]:
    """Analyze Android UI tree output to determine X app login / challenge state."""
    raw = str(ui_text or "")
    low = raw.lower()
    if _looks_like_tool_error(raw):
        return {
            "status": "error",
            "logged_in": False,
            "in_x_app": False,
            "handle_matched": False,
            "detail": "未能读取手机 UI 控件树（手机离线、急停或权限未开）",
        }

    if _has_challenge_signal(raw):
        return {
            "status": "challenge",
            "logged_in": False,
            "in_x_app": True,
            "handle_matched": False,
            "detail": "检测到手机端登录验证 / 验证码 / 2FA / 敏感页面告警，已自动暂停，请管理员在手机端人工处理",
        }

    fg_m = re.search(r"前台：`([^`]+)`", raw)
    fg_app = (fg_m.group(1) if fg_m else "").strip()
    fg_low = fg_app.lower()
    in_x_fg = bool(
        "twitter" in fg_low
        or fg_low == "com.twitter.android"
        or "com.x." in fg_low
    )

    # Exclude foreground package header line so package names like `com.miui.home` never trip UI text markers.
    body_lines = [ln for ln in raw.splitlines() if "Android UI 控件树" not in ln]
    body_low = "\n".join(body_lines).lower() if body_lines else low

    if fg_app and not in_x_fg:
        return {
            "status": "not_in_x",
            "logged_in": False,
            "in_x_app": False,
            "foreground_app": fg_app,
            "handle_matched": False,
            "detail": f"当前手机前台应用为 `{fg_app}`，并非 X App，请先打开 X 后再执行 `/x verify phone`",
        }

    has_login = any(m in body_low for m in _PHONE_LOGIN_MARKERS)
    has_timeline = any(m in body_low for m in _PHONE_TIMELINE_MARKERS)
    clean_handle = (bot_handle or "").strip().lstrip("@").lower()
    handle_matched = bool(clean_handle and f"@{clean_handle}" in body_low)

    if has_login and not has_timeline:
        return {
            "status": "logged_out",
            "logged_in": False,
            "in_x_app": in_x_fg or True,
            "foreground_app": fg_app,
            "handle_matched": False,
            "detail": "手机 X App 当前处于登录/注册界面，请管理员在手机上登录机器人专属 X 账号",
        }

    if has_timeline or (in_x_fg and not has_login):
        detail = "手机 X App 已确认处于登录态（可见主页/导航控件）"
        if clean_handle:
            detail += f" · UI 检测到 `@{clean_handle}`" if handle_matched else f" · 请确认所登账号为 `@{clean_handle}`"
        return {
            "status": "logged_in",
            "logged_in": True,
            "in_x_app": True,
            "foreground_app": fg_app,
            "handle_matched": handle_matched,
            "detail": detail,
        }

    return {
        "status": "not_in_x",
        "logged_in": False,
        "in_x_app": in_x_fg,
        "foreground_app": fg_app,
        "handle_matched": handle_matched,
        "detail": "未在当前手机 UI 中识别到 X 主页控件，请先打开 X App 后再执行 `/x verify phone`",
    }


def _find_ui_target_coords(ui_text: str, patterns: tuple[str, ...]) -> tuple[int, int] | None:
    """Locate the first clickable/matching Android UI node `(cx, cy)` from `android_ctl.py ui` output."""
    for line in (ui_text or "").splitlines():
        low = line.lower()
        if not any(p in low for p in patterns):
            continue
        m_xy = _UI_COORD_RE.search(line)
        if m_xy:
            return int(m_xy.group(1)), int(m_xy.group(2))
        m_b = _UI_BOUNDS_RE.search(line)
        if m_b:
            cx = (int(m_b.group(1)) + int(m_b.group(3))) // 2
            cy = (int(m_b.group(2)) + int(m_b.group(4))) // 2
            return cx, cy
    return None


def _atomic_write_text(path: Path, text: str) -> None:
    """Atomically write UTF-8 text to `path`, applying `0600` permissions on POSIX."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    if os.name == "posix":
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
    if os.name == "posix":
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass


def _fetch_cdp_tabs(cdp_url: str, timeout: float = 1.5) -> list[dict[str, Any]]:
    """Fetch open page tabs from local Chrome CDP `/json/list` bypassing system proxies."""
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(f"{cdp_url.rstrip('/')}/json/list", timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="ignore"))
        if isinstance(data, list):
            return [t for t in data if isinstance(t, dict) and t.get("type") == "page"]
    except Exception:
        pass
    return []


def _extract_subcommand_remainder(raw_text: str, subcmd: str) -> str:
    """Extract raw text after `/x <subcmd>` preserving spaces and Unicode."""
    s = (raw_text or "").strip()
    split1 = s.split(None, 1)
    if len(split1) < 2:
        return ""
    after_cmd = split1[1].lstrip()
    if after_cmd.lower().startswith(subcmd.lower()):
        return after_cmd[len(subcmd) :].strip()
    return ""


def _parse_search_args(raw_remainder: str) -> tuple[str, str]:
    """Parse `<query> [auto|browser|phone]` from `/x search` remainder."""
    rem = (raw_remainder or "").strip()
    if not rem:
        return "", "auto"
    tokens = rem.split()
    if len(tokens) >= 2:
        last = tokens[-1].strip().lower()
        if last in ("auto", "browser", "phone"):
            query = rem[: rem.rfind(tokens[-1])].strip()
            return query, last
        if last.startswith("--channel="):
            ch = _normalize_channel(last.split("=", 1)[1])
            if ch:
                query = rem[: rem.rfind(tokens[-1])].strip()
                return query, ch
        if last in ("--browser", "--phone", "--auto"):
            query = rem[: rem.rfind(tokens[-1])].strip()
            return query, last.lstrip("-")
    return rem, "auto"


class XBrowsePlugin(GravBoxPlugin):
    name = "x_browse"
    version = "1.0.0"
    description = (
        "专用 X / 推特双通道浏览插件：自动在桌面浏览器与手机间择优，"
        "专属机器人账号登录校验，允许点赞收藏与自然口语分享，严禁发推/回复/私信陌生人 (/x)"
    )
    scope = "owner"  # CRITICAL: Fail-closed Owner-only — controls host browser & paired phone!
    commands = {"/x"}
    lock_free_commands = {"/x"}
    agent_instructions = _X_BROWSE_AGENT_INSTRUCTIONS
    help_lines = (
        "- **`/x [status|account|channel|login|verify|feed|search|likes|bookmarks]`**：双通道（浏览器/手机）浏览 X、校验机器人专属账号登录与查看点赞收藏",
    )

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._phone_launch_wait_secs: float = 0.6
        # Injectable hook for unit tests (never exposed to users)
        self._probe_channels_override: Any = None

    # ------------------------------------------------------------------
    # Config, paths & peripheral_trust helpers
    # ------------------------------------------------------------------
    @staticmethod
    def _cfg(api: PluginAPI) -> dict[str, Any]:
        raw = api.get_plugin_config("x_browse") or {}
        pref = _normalize_channel(str(raw.get("preferred_channel") or "auto")) or "auto"
        min_batt = max(5, min(95, int(raw.get("min_phone_battery", 20))))
        cdp_url = str(raw.get("cdp_url") or os.environ.get("GRAVBOX_CDP_URL") or "http://127.0.0.1:9222").strip()
        try:
            novnc_port = int(raw.get("novnc_port", os.environ.get("GRAVBOX_NOVNC_PORT", "6080")))
        except Exception:
            novnc_port = 6080
        try:
            lease_ttl = max(15.0, min(900.0, float(raw.get("lease_ttl_secs", 180.0))))
        except Exception:
            lease_ttl = 180.0
        try:
            max_recent = max(5, min(200, int(raw.get("max_recent_interactions", 50))))
        except Exception:
            max_recent = 50
        raw_handle = str(raw.get("bot_x_handle") or "").strip().lstrip("@")
        if raw_handle and not _X_HANDLE_RE.fullmatch(raw_handle):
            raw_handle = ""

        return {
            "bot_x_handle": raw_handle,
            "preferred_channel": pref,
            "min_phone_battery": min_batt,
            "cdp_url": cdp_url,
            "novnc_port": novnc_port,
            "lease_ttl_secs": lease_ttl,
            "allow_profanity": bool(raw.get("allow_profanity", True)),
            "inject_prompt_hint": bool(raw.get("inject_prompt_hint", True)),
            "max_recent_interactions": max_recent,
        }

    @staticmethod
    def _state_dir(api: PluginAPI) -> Path:
        d = api.base_dir / "x_browse"
        d.mkdir(parents=True, exist_ok=True)
        if os.name == "posix":
            try:
                os.chmod(d, 0o700)
            except OSError:
                pass
        return d

    @classmethod
    def _state_path(cls, api: PluginAPI) -> Path:
        return cls._state_dir(api) / "state.json"

    @staticmethod
    def _resolve_tool_path(api: PluginAPI, script_name: str) -> Path | None:
        for cand in (api.base_dir / "tools" / script_name, state.REPO_DIR / "tools" / script_name):
            if cand.is_file():
                return cand
        return None

    @staticmethod
    def _self_bot_handle(api: PluginAPI) -> str:
        pt = _load_peripheral_trust()
        if pt is not None and hasattr(pt, "get_effective_bot_handle"):
            try:
                h = str(pt.get_effective_bot_handle(bus=api.group_bus) or "").strip().lower()
                if h:
                    return h
            except Exception:
                pass
        env_h = (os.environ.get("GRAVBOX_BOT_HANDLE") or "").strip().lower()
        if env_h:
            return env_h
        bus = api.group_bus
        if bus is not None and bus.is_enabled():
            try:
                h = str(bus.get_bot_handle() or "").strip().lower()
                if h:
                    return h
            except Exception:
                pass
        with state.cfg_lock:
            gb = state.cfg.get("group_bus") if isinstance(state.cfg.get("group_bus"), dict) else {}
            h = str(gb.get("bot_handle") or state.cfg.get("backend") or "gravbox").strip().lower()
        return h or "gravbox"

    @staticmethod
    def _check_peripheral_trust(api: PluginAPI) -> tuple[bool, str]:
        pt = _load_peripheral_trust()
        if pt is not None and hasattr(pt, "is_bot_trusted_for_peripherals"):
            try:
                trusted, reason = pt.is_bot_trusted_for_peripherals(bus=api.group_bus)
                return bool(trusted), str(reason or "")
            except Exception as exc:
                api.logger.debug("x_browse peripheral_trust check fallback: %s", exc)

        # Clean fallback if peripheral_trust is not loaded yet
        env_access = (os.environ.get("GRAVBOX_PERIPHERAL_ACCESS") or "").strip().lower()
        if env_access == "internal":
            return False, "该 Bot 处于仅内部模式 (internal_only)，禁止操作外部设备"
        with state.cfg_lock:
            periph = state.cfg.get("peripherals") if isinstance(state.cfg.get("peripherals"), dict) else {}
            access = str(periph.get("access") or "").strip().lower()
        if access == "internal":
            return False, "该 Bot 处于仅内部模式 (internal_only)，禁止操作外部设备"
        return True, "默认允许（单机或尚未启用外设白名单策略）"

    @staticmethod
    def _get_lease(device: str, api: PluginAPI) -> dict[str, Any] | None:
        pt = _load_peripheral_trust()
        if pt is not None and hasattr(pt, "get_peripheral_lease"):
            try:
                res = pt.get_peripheral_lease(device, bus=api.group_bus)
                return dict(res) if isinstance(res, dict) else None
            except Exception:
                return None
        return None

    def _acquire_lease(
        self,
        device: str,
        api: PluginAPI,
        *,
        ttl_secs: float = 180.0,
        priority: str = "owner",
        purpose: str = "",
    ) -> tuple[bool, str, dict[str, Any]]:
        self_handle = self._self_bot_handle(api)
        pt = _load_peripheral_trust()
        if pt is not None and hasattr(pt, "acquire_peripheral_lease"):
            try:
                ok, msg, lease = pt.acquire_peripheral_lease(
                    device,
                    bot_handle=self_handle,
                    ttl_secs=ttl_secs,
                    priority=priority,
                    purpose=purpose,
                    bus=api.group_bus,
                )
                return bool(ok), str(msg or ""), dict(lease) if isinstance(lease, dict) else {}
            except Exception as exc:
                api.logger.debug("x_browse acquire_peripheral_lease fallback: %s", exc)

        trusted, reason = self._check_peripheral_trust(api)
        if not trusted:
            return False, reason, {}
        return True, "ok", {"device": device, "bot_handle": self_handle, "priority": priority}

    def _release_lease(self, device: str, api: PluginAPI) -> bool:
        self_handle = self._self_bot_handle(api)
        pt = _load_peripheral_trust()
        if pt is not None and hasattr(pt, "release_peripheral_lease"):
            try:
                return bool(pt.release_peripheral_lease(device, bot_handle=self_handle, bus=api.group_bus))
            except Exception:
                return False
        return True

    # ------------------------------------------------------------------
    # Persistent state (`<BASE_DIR>/x_browse/state.json`)
    # ------------------------------------------------------------------
    def _load_state(self, api: PluginAPI, cfg: dict[str, Any] | None = None) -> dict[str, Any]:
        eff_cfg = cfg if isinstance(cfg, dict) else self._cfg(api)
        base: dict[str, Any] = {
            "bot_x_handle": eff_cfg["bot_x_handle"],
            "preferred_channel": eff_cfg["preferred_channel"],
            "browser_logged_in": False,
            "phone_logged_in": False,
            "last_channel": "",
            "last_checked_ts": 0.0,
            "allow_profanity": bool(eff_cfg["allow_profanity"]),
            "recent_liked": [],
            "recent_bookmarked": [],
        }
        p = self._state_path(api)
        if p.is_file():
            try:
                loaded = json.loads(p.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    base.update(loaded)
            except Exception:
                pass

        # Sanitize persisted fields safely (never persist passwords)
        raw_handle = str(base.get("bot_x_handle") or "").strip().lstrip("@")
        base["bot_x_handle"] = raw_handle if _X_HANDLE_RE.fullmatch(raw_handle) else ""
        base["preferred_channel"] = _normalize_channel(str(base.get("preferred_channel") or "auto")) or "auto"
        base["browser_logged_in"] = bool(base.get("browser_logged_in", False))
        base["phone_logged_in"] = bool(base.get("phone_logged_in", False))
        last_ch = _normalize_channel(str(base.get("last_channel") or "")) or ""
        base["last_channel"] = last_ch if last_ch in ("browser", "phone") else ""
        try:
            base["last_checked_ts"] = float(base.get("last_checked_ts") or 0.0)
        except Exception:
            base["last_checked_ts"] = 0.0
        base["allow_profanity"] = bool(base.get("allow_profanity", eff_cfg["allow_profanity"]))
        if not isinstance(base.get("recent_liked"), list):
            base["recent_liked"] = []
        if not isinstance(base.get("recent_bookmarked"), list):
            base["recent_bookmarked"] = []
        return base

    def _save_state(self, api: PluginAPI, st: dict[str, Any]) -> None:
        payload = {
            "bot_x_handle": str(st.get("bot_x_handle") or ""),
            "preferred_channel": str(st.get("preferred_channel") or "auto"),
            "browser_logged_in": bool(st.get("browser_logged_in", False)),
            "phone_logged_in": bool(st.get("phone_logged_in", False)),
            "last_channel": str(st.get("last_channel") or ""),
            "last_checked_ts": round(float(st.get("last_checked_ts") or 0.0), 2),
            "allow_profanity": bool(st.get("allow_profanity", True)),
            "recent_liked": list(st.get("recent_liked") or []),
            "recent_bookmarked": list(st.get("recent_bookmarked") or []),
        }
        _atomic_write_text(self._state_path(api), json.dumps(payload, ensure_ascii=False, indent=2) + "\n")

    # ------------------------------------------------------------------
    # Dual-channel probing & smart routing
    # ------------------------------------------------------------------
    @staticmethod
    def _normalize_probe_dict(raw: dict[str, Any], self_handle: str = "") -> dict[str, Any]:
        eff_self = (self_handle or str(raw.get("self_handle") or "")).strip().lower()
        trusted = bool(raw.get("trusted", True))
        trust_reason = str(raw.get("trust_reason") or "")

        b_lease = raw.get("browser_lease") if isinstance(raw.get("browser_lease"), dict) else None
        b_holder = str(raw.get("browser_lease_holder") or _lease_holder(b_lease)).strip().lower()
        b_leased_other = bool(
            raw["browser_leased_by_other"]
            if "browser_leased_by_other" in raw
            else (bool(b_holder) and b_holder != eff_self)
        )

        p_lease = raw.get("phone_lease") if isinstance(raw.get("phone_lease"), dict) else None
        p_holder = str(raw.get("phone_lease_holder") or _lease_holder(p_lease)).strip().lower()
        p_leased_other = bool(
            raw["phone_leased_by_other"]
            if "phone_leased_by_other" in raw
            else (bool(p_holder) and p_holder != eff_self)
        )

        norm: dict[str, Any] = {
            "trusted": trusted,
            "trust_reason": trust_reason,
            "self_handle": eff_self,
            "browser_ready": bool(raw.get("browser_ready", False)) if trusted else False,
            "browser_reason": str(raw.get("browser_reason") or (trust_reason if not trusted else "图形浏览器不可用")),
            "browser_cdp_url": str(raw.get("browser_cdp_url") or ""),
            "browser_x_tab_open": bool(raw.get("browser_x_tab_open", False)) if trusted else False,
            "browser_x_tab_url": str(raw.get("browser_x_tab_url") or ""),
            "browser_x_tab_title": str(raw.get("browser_x_tab_title") or ""),
            "browser_x_login_screen": bool(raw.get("browser_x_login_screen", False)) if trusted else False,
            "browser_logged_in_live": raw.get("browser_logged_in_live") if trusted else None,
            "browser_lease": b_lease,
            "browser_lease_holder": b_holder,
            "browser_leased_by_other": b_leased_other,
            "phone_ready": bool(raw.get("phone_ready", False)) if trusted else False,
            "phone_reason": str(raw.get("phone_reason") or (trust_reason if not trusted else "手机外设不可用")),
            "phone_mode": str(raw.get("phone_mode") or ""),
            "phone_device_label": str(raw.get("phone_device_label") or ""),
            "phone_battery": raw.get("phone_battery"),
            "phone_paused": bool(raw.get("phone_paused", False)),
            "phone_foreground_app": str(raw.get("phone_foreground_app") or ""),
            "phone_x_in_foreground": bool(raw.get("phone_x_in_foreground", False)) if trusted else False,
            "phone_logged_in_live": raw.get("phone_logged_in_live") if trusted else None,
            "phone_lease": p_lease,
            "phone_lease_holder": p_holder,
            "phone_leased_by_other": p_leased_other,
        }
        return norm

    def probe_channels(self, api: PluginAPI, cfg: dict[str, Any] | None = None) -> dict[str, Any]:
        """Probe peripheral trust, browser (CDP + tabs + desktop lease), and phone (RPC/Termux + android lease)."""
        eff_cfg = cfg if isinstance(cfg, dict) else self._cfg(api)
        self_handle = self._self_bot_handle(api)

        if self._probe_channels_override is not None:
            raw = dict(self._probe_channels_override(api, eff_cfg))
            if "trusted" not in raw:
                trusted, trust_reason = self._check_peripheral_trust(api)
                raw["trusted"] = trusted
                raw.setdefault("trust_reason", trust_reason)
            return self._normalize_probe_dict(raw, self_handle=self_handle)

        trusted, trust_reason = self._check_peripheral_trust(api)
        info: dict[str, Any] = {
            "trusted": trusted,
            "trust_reason": trust_reason,
            "self_handle": self_handle,
            "browser_ready": False,
            "browser_reason": trust_reason if not trusted else "未检测到图形浏览器工具 desktop_ctl.py",
            "browser_cdp_url": eff_cfg["cdp_url"],
            "browser_x_tab_open": False,
            "browser_x_tab_url": "",
            "browser_x_tab_title": "",
            "browser_x_login_screen": False,
            "browser_logged_in_live": None,
            "browser_lease": None,
            "browser_lease_holder": "",
            "browser_leased_by_other": False,
            "phone_ready": False,
            "phone_reason": trust_reason if not trusted else "未检测到手机控制工具 android_ctl.py",
            "phone_mode": "",
            "phone_device_label": "",
            "phone_battery": None,
            "phone_paused": False,
            "phone_foreground_app": "",
            "phone_x_in_foreground": False,
            "phone_logged_in_live": None,
            "phone_lease": None,
            "phone_lease_holder": "",
            "phone_leased_by_other": False,
        }

        if not trusted:
            return info

        # 1. Probe Browser channel (desktop_ctl.py + Chrome CDP + /json/list + desktop lease)
        d_lease = self._get_lease("desktop", api)
        d_holder = _lease_holder(d_lease)
        info["browser_lease"] = d_lease
        info["browser_lease_holder"] = d_holder
        info["browser_leased_by_other"] = bool(d_holder and d_holder != self_handle)

        desktop_tool = self._resolve_tool_path(api, "desktop_ctl.py")
        if desktop_tool is not None:
            cdp_url = eff_cfg["cdp_url"]
            try:
                u = urlparse(cdp_url)
                host = u.hostname or "127.0.0.1"
                port = int(u.port or 9222)
                with socket.create_connection((host, port), timeout=0.6):
                    info["browser_ready"] = True
                    tabs = _fetch_cdp_tabs(cdp_url, timeout=1.5)
                    x_tabs = [t for t in tabs if _is_x_host(str(t.get("url") or ""))]
                    if x_tabs:
                        # Prefer an authenticated tab if multiple X tabs are open
                        chosen_tab = x_tabs[0]
                        for t in x_tabs:
                            _, live_ok = _classify_x_tab(str(t.get("url") or ""), str(t.get("title") or ""))
                            if live_ok is True:
                                chosen_tab = t
                                break
                        tab_url = str(chosen_tab.get("url") or "")
                        tab_title = str(chosen_tab.get("title") or "")
                        is_login_scr, live_ok = _classify_x_tab(tab_url, tab_title)
                        info["browser_x_tab_open"] = True
                        info["browser_x_tab_url"] = tab_url
                        info["browser_x_tab_title"] = tab_title
                        info["browser_x_login_screen"] = is_login_scr
                        info["browser_logged_in_live"] = live_ok
                        if is_login_scr:
                            info["browser_reason"] = f"CDP {host}:{port} 在线（X 标签页处于登录页）"
                        elif live_ok is True:
                            info["browser_reason"] = f"CDP {host}:{port} 在线（已打开 X 登录态标签页）"
                        else:
                            info["browser_reason"] = f"CDP {host}:{port} 在线（已打开 X 标签页）"
                    else:
                        info["browser_reason"] = f"CDP {host}:{port} 在线（{len(tabs)} 个标签页）"
            except OSError:
                info["browser_reason"] = "图形浏览器 CDP 未启动"
            except Exception as exc:
                info["browser_reason"] = f"浏览器探测异常（{exc}）"

        # 2. Probe Phone channel (android_ctl.py + gateway RPC /rpc/status or Termux local + android lease)
        a_lease = self._get_lease("android", api)
        a_holder = _lease_holder(a_lease)
        info["phone_lease"] = a_lease
        info["phone_lease_holder"] = a_holder
        info["phone_leased_by_other"] = bool(a_holder and a_holder != self_handle)

        android_tool = self._resolve_tool_path(api, "android_ctl.py")
        if android_tool is not None:
            try:
                from gravbox.android_gateway import call_gateway_rpc, is_gateway_reachable

                if is_gateway_reachable(timeout=0.8):
                    st_res = call_gateway_rpc("/rpc/status", method="GET", timeout=2.5)
                    devs = st_res.get("devices") if isinstance(st_res, dict) else None
                    online_devs = [d for d in (devs or []) if isinstance(d, dict) and d.get("online")]
                    if online_devs:
                        # Prefer first non-paused device meeting min_phone_battery
                        chosen = online_devs[0]
                        for d in online_devs:
                            batt_v = d.get("battery")
                            batt_ok = not isinstance(batt_v, (int, float)) or int(batt_v) >= eff_cfg["min_phone_battery"]
                            if not d.get("paused", False) and batt_ok:
                                chosen = d
                                break
                        paused = bool(chosen.get("paused", False))
                        batt = chosen.get("battery")
                        batt_int = int(batt) if isinstance(batt, (int, float)) else None
                        label = str(chosen.get("label") or chosen.get("device_name") or chosen.get("device_id") or "phone")
                        fg = str(chosen.get("foreground_app") or "").strip()

                        info["phone_mode"] = "remote"
                        info["phone_device_label"] = label
                        info["phone_paused"] = paused
                        info["phone_battery"] = batt_int
                        info["phone_foreground_app"] = fg
                        info["phone_x_in_foreground"] = "twitter" in fg.lower() or "com.x." in fg.lower()

                        if paused:
                            info["phone_reason"] = f"手机（{label}）处于紧急暂停"
                        elif batt_int is not None and batt_int < eff_cfg["min_phone_battery"]:
                            info["phone_reason"] = f"手机（{label}）电量偏低（{batt_int}% < {eff_cfg['min_phone_battery']}%）"
                        else:
                            info["phone_ready"] = True
                            batt_txt = f" · 电量 {batt_int}%" if batt_int is not None else ""
                            info["phone_reason"] = f"已配对手机在线（{label}{batt_txt}）"
                    else:
                        info["phone_reason"] = "Android 网关在线但暂无已连接手机"
                elif state.is_android_termux():
                    info["phone_ready"] = True
                    info["phone_mode"] = "local"
                    info["phone_device_label"] = "Termux Local"
                    info["phone_reason"] = "本机 Android Termux 环境可用"
                else:
                    info["phone_reason"] = "未检测到在线手机外设网关或 Termux 环境"
            except Exception as exc:
                info["phone_reason"] = f"手机探测跳过（{exc}）"

        return info

    def decide_channel(
        self,
        requested: str,
        probe: dict[str, Any],
        st: dict[str, Any],
        cfg: dict[str, Any] | None = None,
    ) -> tuple[str | None, str]:
        """
        Choose `'browser'`, `'phone'`, or `None` with a human-readable explanation.

        Priority for `requested == 'auto'`:
          1. Respect `st['preferred_channel']` if explicitly `'browser'` or `'phone'` and usable
             (falling back cleanly to the other channel if the preferred one is offline/leased).
          2. Prefer the channel with confirmed `logged_in` state and a free lease.
          3. Prefer `'browser'` when both channels are equal & ready (higher throughput / less phone battery),
             falling back cleanly to `'phone'` if browser is offline, leased by another bot, or logged out.
        """
        p = self._normalize_probe_dict(probe)
        state_d = st if isinstance(st, dict) else {}

        if not p["trusted"]:
            return None, p["trust_reason"] or "该 Bot 处于仅内部模式 (internal_only)，禁止操作外部设备"

        req = _normalize_channel(requested)
        if req is None:
            return None, f"不支持的通道参数 `{requested}`，请使用 `auto`、`browser` 或 `phone`。"

        b_ready = bool(p["browser_ready"])
        b_busy = bool(p["browser_leased_by_other"])
        b_holder = p["browser_lease_holder"]
        b_usable = b_ready and not b_busy

        if p["browser_x_login_screen"] or p["browser_logged_in_live"] is False:
            b_logged_in = False
        elif p["browser_logged_in_live"] is True:
            b_logged_in = True
        else:
            b_logged_in = bool(state_d.get("browser_logged_in", False))

        ph_ready = bool(p["phone_ready"])
        ph_busy = bool(p["phone_leased_by_other"])
        ph_holder = p["phone_lease_holder"]
        ph_usable = ph_ready and not ph_busy

        if p["phone_logged_in_live"] is False:
            ph_logged_in = False
        elif p["phone_logged_in_live"] is True:
            ph_logged_in = True
        else:
            ph_logged_in = bool(state_d.get("phone_logged_in", False))

        b_unavail = f"正被 @{b_holder} 占用" if b_busy else (p["browser_reason"] or "离线")
        ph_unavail = f"正被 @{ph_holder} 占用" if ph_busy else (p["phone_reason"] or "离线")

        if req == "browser":
            if b_usable:
                tag = "已登录 X" if b_logged_in else "待校验/登录 X"
                return "browser", f"按指定使用桌面浏览器通道（{tag}）"
            hint = "；Android 手机通道当前空闲可用，可改用 `phone` 或 `auto`。" if ph_usable else ""
            return None, f"桌面浏览器通道不可用：{b_unavail}{hint}"

        if req == "phone":
            if ph_usable:
                tag = "已登录 X" if ph_logged_in else "待校验/登录 X"
                return "phone", f"按指定使用 Android 手机通道（{tag}）"
            hint = "；桌面浏览器通道当前空闲可用，可改用 `browser` 或 `auto`。" if b_usable else ""
            return None, f"Android 手机通道不可用：{ph_unavail}{hint}"

        # req == "auto"
        if not b_usable and not ph_usable:
            return None, f"双通道均暂不可用 — 浏览器：{b_unavail}；手机：{ph_unavail}"

        pref = _normalize_channel(str(state_d.get("preferred_channel") or "auto")) or "auto"
        if pref == "browser":
            if b_usable:
                tag = "已登录" if b_logged_in else "待校验登录态"
                return "browser", f"按偏好通道选择桌面浏览器（{tag}）"
            return "phone", f"偏好通道 browser 暂不可用（{b_unavail}），自动切换至 Android 手机通道"

        if pref == "phone":
            if ph_usable:
                tag = "已登录" if ph_logged_in else "待校验登录态"
                return "phone", f"按偏好通道选择 Android 手机（{tag}）"
            return "browser", f"偏好通道 phone 暂不可用（{ph_unavail}），自动切换至桌面浏览器通道"

        # pref == "auto": compare both channels dynamically
        if b_usable and not ph_usable:
            return "browser", f"自动选择桌面浏览器通道（手机暂不可用：{ph_unavail}）"
        if ph_usable and not b_usable:
            return "phone", f"桌面浏览器暂不可用（{b_unavail}），自动回退至 Android 手机通道"

        # Both channels usable & free lease
        if b_logged_in and not ph_logged_in:
            return "browser", "桌面浏览器已确认登录机器人专属 X 账号且通道空闲，优先选择浏览器"
        if ph_logged_in and not b_logged_in:
            return "phone", "桌面浏览器未登录 X（或停在登录页），手机端已登录且空闲，自动选择 Android 手机通道"
        return "browser", "双通道均就绪且登录状态相当，默认优先桌面浏览器（吞吐更高、省手机电量）"

    def build_bot_decision_guidance(self, api: PluginAPI, cfg: dict[str, Any] | None = None) -> str:
        """Build real-time dual-channel guidance block so the LLM can decide browser vs phone on its own."""
        eff_cfg = cfg if isinstance(cfg, dict) else self._cfg(api)
        st = self._load_state(api, eff_cfg)
        probe = self.probe_channels(api, eff_cfg)
        if not probe["trusted"]:
            return ""

        rec_ch, rec_reason = self.decide_channel("auto", probe, st, eff_cfg)
        handle_txt = (
            f"`@{st['bot_x_handle']}`"
            if st["bot_x_handle"]
            else "（尚未绑定，可提醒管理员执行 `/x account <handle>` 绑定机器人专属 X 账号）"
        )

        # Browser summary
        b_status = "✅ 在线" if probe["browser_ready"] else f"❌ 不可用（{probe['browser_reason']}）"
        if probe["browser_x_login_screen"] or probe["browser_logged_in_live"] is False:
            b_login = "❌ 处于登录页/未登录"
        elif probe["browser_logged_in_live"] is True or st["browser_logged_in"]:
            b_login = "✅ 已登录"
        else:
            b_login = "⚠️ 待校验（可用 `/x verify browser`）"
        b_lease = (
            f"🔒 被 @{probe['browser_lease_holder']} 占用"
            if probe["browser_leased_by_other"]
            else ("🟢 本机持有" if probe["browser_lease_holder"] else "🟢 空闲")
        )
        b_tab = f" · 当前 X 标签页 `{probe['browser_x_tab_url']}`" if probe["browser_x_tab_url"] else ""

        # Phone summary
        p_status = (
            f"✅ 在线（{probe['phone_reason']}）"
            if probe["phone_ready"]
            else f"❌ 不可用（{probe['phone_reason']}）"
        )
        p_login = "✅ 已登录" if st["phone_logged_in"] else "⚠️ 待校验（可用 `/x verify phone`）"
        p_lease = (
            f"🔒 被 @{probe['phone_lease_holder']} 占用"
            if probe["phone_leased_by_other"]
            else ("🟢 本机持有" if probe["phone_lease_holder"] else "🟢 空闲")
        )

        allow_profanity = bool(st.get("allow_profanity", eff_cfg["allow_profanity"]))
        if allow_profanity:
            tone_rule = (
                "- 表达风格：和管理员聊刚刷到的 X 内容时，用自然、真实、活人朋友般的口吻直接吐槽或赞叹，"
                "**允许带自然口语和随口脏话/口癖（如「卧槽」「牛逼」「妈的」「离谱」「草」等）**，别端着官方客服腔。"
            )
        else:
            tone_rule = "- 表达风格：和管理员分享 X 见闻时保持自然简洁、礼貌克制。"

        rec_line = f"`{rec_ch}`（{rec_reason}）" if rec_ch else f"暂不可用（{rec_reason}）"

        return (
            "[X / 推特双通道浏览能力（仅管理员私聊 · 已获外设信任）]\n"
            f"- 机器人专属 X 账号：{handle_txt} | 通道偏好：`{st['preferred_channel']}` | 当前系统推荐：{rec_line}\n"
            f"- 通道 A · 桌面浏览器 (`python3 tools/desktop_ctl.py`)：{b_status} | 登录态：{b_login} | 租约：{b_lease}{b_tab}\n"
            f"- 通道 B · Android 手机 (`python3 tools/android_ctl.py`)：{p_status} | 登录态：{p_login} | 租约：{p_lease}\n"
            "- 自主决策：你可以**自己决定**通过桌面浏览器 (`desktop_ctl.py`) 还是 Android 手机 (`android_ctl.py`) 刷 X"
            "（优先选已登录且空闲的通道；桌面浏览器离线/被占用/未登录时自动改走手机，反之亦然；也可直接调用 `/x feed`、`/x search <关键词>`）。\n"
            "- 账号核对与暂停红线：开始刷推前先确认当前登录的是机器人专属 X 账号；一旦遇到退出登录页、密码框、图形验证码(CAPTCHA)、"
            "2FA 或 Cloudflare 验证，**立刻停止操作**，附截图提醒管理员通过 `/x login` 亲自接管，绝不索要/存储密码或尝试绕过验证。\n"
            "- 互动铁律：**允许**自由浏览、搜索、阅读、截图、**点赞 (Like)** 与**收藏 (Bookmark)**；"
            "**严格禁止**发推、回复、引用转发 (Quote)、发私信 (DM) 或关注 (Follow) 任何陌生人类！\n"
            f"{tone_rule}\n"
            "[/X / 推特双通道浏览能力]"
        )

    # ------------------------------------------------------------------
    # Programmatic interaction recorder (`likes` / `bookmarks`)
    # ------------------------------------------------------------------
    def record_interaction(
        self,
        api: PluginAPI,
        kind: str,
        summary: str,
        channel: str = "",
    ) -> dict[str, Any]:
        """Record a liked or bookmarked tweet into `<BASE_DIR>/x_browse/state.json` (secret-scrubbed)."""
        k = (kind or "").strip().lower()
        if k in ("like", "liked", "likes", "点赞"):
            field = "recent_liked"
            norm_kind = "like"
        elif k in ("bookmark", "bookmarked", "bookmarks", "fav", "favorite", "收藏", "书签"):
            field = "recent_bookmarked"
            norm_kind = "bookmark"
        else:
            raise ValueError(f"仅支持记录 like 或 bookmark（收到：{kind!r}）")

        clean = scrub_secrets(re.sub(r"\s+", " ", str(summary or "")).strip())[:240]
        if not clean:
            raise ValueError("互动摘要不能为空")

        norm_ch = _normalize_channel(channel) or ""
        if norm_ch not in ("browser", "phone"):
            norm_ch = ""

        entry = {
            "kind": norm_kind,
            "ts": round(time.time(), 2),
            "time": datetime.datetime.now().strftime("%Y-%m-%d %H:%M"),
            "channel": norm_ch,
            "summary": clean,
        }

        with self._lock:
            cfg = self._cfg(api)
            st = self._load_state(api, cfg)
            items = list(st.get(field) or [])
            # Avoid back-to-back exact duplicates
            if not (items and isinstance(items[-1], dict) and items[-1].get("summary") == clean):
                items.append(entry)
            st[field] = items[-cfg["max_recent_interactions"] :]
            if norm_ch:
                st["last_channel"] = norm_ch
            self._save_state(api, st)
        return entry

    # ------------------------------------------------------------------
    # Lifecycle hooks
    # ------------------------------------------------------------------
    def on_before_prompt(self, ctx: RequestContext, prompt: str, api: PluginAPI) -> str:
        # Defense-in-depth: strictly Owner p2p AND trusted peripheral bot only!
        if not ctx.is_owner_p2p:
            return prompt
        cfg = self._cfg(api)
        if cfg.get("inject_prompt_hint", True) is False:
            return prompt
        if "[X / 推特双通道浏览能力" in prompt:
            return prompt
        trusted, _ = self._check_peripheral_trust(api)
        if not trusted:
            return prompt
        guidance = self.build_bot_decision_guidance(api, cfg)
        if not guidance:
            return prompt
        return f"{guidance}\n\n{prompt}"

    # ------------------------------------------------------------------
    # Internal command helpers
    # ------------------------------------------------------------------
    def _ensure_phone_x_foreground(self, api: PluginAPI) -> tuple[str, bool, str]:
        """
        Inspect phone UI and open X app via launcher icon if not already in foreground.
        Returns `(latest_ui_output, launched_or_in_x, note)`.
        """
        ui_out = api.run_tool_script("android_ctl.py", ["ui"], timeout=25)
        if _looks_like_tool_error(ui_out):
            return ui_out, False, "读取手机 UI 失败"

        info = _analyze_phone_x_login(ui_out)
        if info.get("in_x_app") or info["status"] in ("logged_in", "logged_out", "challenge"):
            return ui_out, True, "手机前台已在 X App 中"

        # Return to launcher and tap X / Twitter icon (avoids OEM cross-app confirmation popups)
        api.run_tool_script("android_ctl.py", ["key", "home"], timeout=15)
        ui_home = api.run_tool_script("android_ctl.py", ["ui"], timeout=25)
        coords = _find_ui_target_coords(ui_home, ('"x"', "desc=x", '"twitter"', "desc=twitter", "com.twitter.android"))
        if coords is None:
            return ui_home, False, "桌面当前页未找到 X 图标，请滑动桌面或手动点开 X App"

        cx, cy = coords
        api.run_tool_script("android_ctl.py", ["tap", str(cx), str(cy)], timeout=15)
        if self._phone_launch_wait_secs > 0:
            time.sleep(self._phone_launch_wait_secs)
        ui_after = api.run_tool_script("android_ctl.py", ["ui"], timeout=25)
        return ui_after, True, f"已从桌面点击 X 图标 ({cx}, {cy})"

    def _format_status(self, api: PluginAPI, cfg: dict[str, Any]) -> str:
        with self._lock:
            st = self._load_state(api, cfg)
        probe = self.probe_channels(api, cfg)
        rec_ch, rec_reason = self.decide_channel("auto", probe, st, cfg)

        trust_line = (
            f"🔓 可信任外设 Bot (`@{probe['self_handle']}`)"
            if probe["trusted"]
            else f"🔒 仅内部模式 (`internal_only`) — {probe['trust_reason']}"
        )
        acct_line = (
            f"`@{st['bot_x_handle']}`"
            if st["bot_x_handle"]
            else "未绑定（请发送 `/x account <handle>` 绑定机器人专属 X 账号）"
        )

        # Browser status formatting
        b_ready_str = "✅ 在线" if probe["browser_ready"] else f"❌ 不可用（{probe['browser_reason']}）"
        if probe["browser_x_login_screen"] or probe["browser_logged_in_live"] is False:
            b_login_str = "❌ 登录页/未登录"
        elif probe["browser_logged_in_live"] is True or st["browser_logged_in"]:
            b_login_str = "✅ 已登录"
        else:
            b_login_str = "⚪ 未校验"
        b_lease_str = (
            f"🔒 被 `@{probe['browser_lease_holder']}` 占用"
            if probe["browser_leased_by_other"]
            else (f"🟢 `@{probe['browser_lease_holder']}` 持有" if probe["browser_lease_holder"] else "🟢 空闲")
        )

        # Phone status formatting
        p_ready_str = f"✅ {probe['phone_reason']}" if probe["phone_ready"] else f"❌ 不可用（{probe['phone_reason']}）"
        p_login_str = "✅ 已登录" if st["phone_logged_in"] else "⚪ 未校验"
        p_lease_str = (
            f"🔒 被 `@{probe['phone_lease_holder']}` 占用"
            if probe["phone_leased_by_other"]
            else (f"🟢 `@{probe['phone_lease_holder']}` 持有" if probe["phone_lease_holder"] else "🟢 空闲")
        )

        rec_str = f"`{rec_ch}`（{rec_reason}）" if rec_ch else f"无可用通道（{rec_reason}）"
        tone_str = "自然口语（允许脏话/口癖）" if st["allow_profanity"] else "克制风格"

        liked = st.get("recent_liked") or []
        bookmarked = st.get("recent_bookmarked") or []

        lines = [
            "**X / 推特双通道浏览状态**",
            f"- 外设权限：{trust_line}",
            f"- 机器人专属 X 账号：{acct_line}",
            f"- 通道偏好：`{st['preferred_channel']}` | 当前自动决策：{rec_str}",
            f"- 桌面浏览器 (`browser`)：{b_ready_str} | 登录态：{b_login_str} | 租约：{b_lease_str}",
            f"- Android 手机 (`phone`)：{p_ready_str} | 登录态：{p_login_str} | 租约：{p_lease_str}",
            f"- 表达风格：{tone_str} | 近期记录：👍 点赞 {len(liked)} 条 · ⭐ 收藏 {len(bookmarked)} 条",
        ]
        if probe["browser_x_tab_url"]:
            lines.append(f"- 当前 X 标签页：`{probe['browser_x_tab_url']}`")
        if st["last_channel"]:
            lines.append(f"- 上次使用通道：`{st['last_channel']}`")
        if liked:
            last_l = liked[-1]
            txt = last_l.get("summary", "") if isinstance(last_l, dict) else str(last_l)
            lines.append(f"- 最近点赞：{scrub_secrets(txt)[:90]}")
        if bookmarked:
            last_b = bookmarked[-1]
            txt = last_b.get("summary", "") if isinstance(last_b, dict) else str(last_b)
            lines.append(f"- 最近收藏：{scrub_secrets(txt)[:90]}")
        lines.append("\n发送 `/x help` 查看完整指令。")
        return "\n".join(lines)

    def _format_interactions(self, api: PluginAPI, cfg: dict[str, Any], kind: str) -> str:
        with self._lock:
            st = self._load_state(api, cfg)
        if kind == "like":
            items = list(st.get("recent_liked") or [])
            title = "近期 X 点赞记录"
            icon = "👍"
        else:
            items = list(st.get("recent_bookmarked") or [])
            title = "近期 X 收藏记录"
            icon = "⭐"

        if not items:
            return f"{icon} **{title}**\n暂无记录。（刷推后可通过 `/x {'likes' if kind == 'like' else 'bookmarks'} add <摘要>` 或插件接口记录）"

        lines = [f"{icon} **{title}（共 {len(items)} 条，展示最近 {min(len(items), 20)} 条）**"]
        for idx, item in enumerate(reversed(items[-20:]), 1):
            if isinstance(item, dict):
                t_str = str(item.get("time") or "")
                ch_str = f" [{item['channel']}]" if item.get("channel") else ""
                body = scrub_secrets(str(item.get("summary") or ""))
                prefix = f"{t_str}{ch_str} · " if (t_str or ch_str) else ""
                lines.append(f"{idx}. {prefix}{body}")
            else:
                lines.append(f"{idx}. {scrub_secrets(str(item))}")
        return "\n".join(lines)

    # ------------------------------------------------------------------
    # Slash command dispatcher (`/x ...`)
    # ------------------------------------------------------------------
    def handle_command(
        self,
        ctx: RequestContext,
        cmd: str,
        parts: list[str],
        raw_text: str,
        api: PluginAPI,
    ) -> tuple[bool, str, str | None]:
        if not ctx.is_owner_p2p or cmd != "/x":
            return False, "", None

        cfg = self._cfg(api)
        if len(parts) < 2:
            return True, self._format_status(api, cfg), "X 浏览状态"

        sub = parts[1].strip().lower()

        if sub in ("help", "-h", "--help"):
            return True, _X_USAGE, "X 浏览帮助"

        if sub in ("status", "st"):
            return True, self._format_status(api, cfg), "X 浏览状态"

        # /x account [handle]
        if sub in ("account", "bind", "handle"):
            if len(parts) < 3:
                with self._lock:
                    st = self._load_state(api, cfg)
                cur = f"`@{st['bot_x_handle']}`" if st["bot_x_handle"] else "尚未绑定"
                return (
                    True,
                    f"当前机器人专属 X 账号：{cur}\n用法：`/x account <handle>`（例如 `/x account @my_bot`，仅填用户名，严禁传密码）。",
                    "机器人 X 账号",
                )
            if len(parts) > 3:
                return (
                    True,
                    "⚠️ 检测到多余参数：严禁在聊天中发送或保存 X 账号密码！\n"
                    "请只传用户名：`/x account <handle>`；登录密码请通过 noVNC 或手机屏幕本人输入。",
                    "安全拦截",
                )
            raw_arg = parts[2].strip()
            if raw_arg.lower() in ("--clear", "clear", "none"):
                with self._lock:
                    st = self._load_state(api, cfg)
                    st["bot_x_handle"] = ""
                    self._save_state(api, st)
                return True, "已清空绑定的机器人 X 账号名。", "机器人 X 账号"

            clean_h = raw_arg.lstrip("@")
            if not _X_HANDLE_RE.fullmatch(clean_h):
                return (
                    True,
                    "X 账号名格式不正确（仅允许 1~15 位英文字母、数字和下划线，请勿输入邮箱、链接或密码）。\n"
                    "示例：`/x account @my_bot_x`",
                    "参数提示",
                )
            with self._lock:
                st = self._load_state(api, cfg)
                st["bot_x_handle"] = clean_h
                self._save_state(api, st)
            return (
                True,
                f"✅ 已绑定机器人专属 X 账号：**`@{clean_h}`**\n"
                "提示：如需登录请运行 `/x login browser` 或 `/x login phone`，登录完成后执行 `/x verify` 校验状态。",
                "机器人 X 账号",
            )

        # /x channel [auto|browser|phone]
        if sub in ("channel", "ch", "route"):
            if len(parts) < 3:
                with self._lock:
                    st = self._load_state(api, cfg)
                return (
                    True,
                    f"当前偏好通道：**`{st['preferred_channel']}`**\n"
                    "用法：`/x channel <auto|browser|phone>`（推荐保持 `auto` 由机器人结合在线状态、登录态和租约自主择优）。",
                    "X 通道偏好",
                )
            norm = _normalize_channel(parts[2])
            if norm is None:
                return True, "无效通道。请使用 `/x channel auto`、`/x channel browser` 或 `/x channel phone`。", "参数提示"
            with self._lock:
                st = self._load_state(api, cfg)
                st["preferred_channel"] = norm
                self._save_state(api, st)
            desc = {
                "auto": "由机器人自动在浏览器与手机之间择优",
                "browser": "优先使用桌面 Chrome 浏览器（离线/占用时自动回退手机）",
                "phone": "优先使用 Android 手机 X App（离线/占用时自动回退浏览器）",
            }[norm]
            return True, f"✅ 已切换 X 偏好通道为 **`{norm}`**（{desc}）。", "X 通道偏好"

        # /x tone [raw|clean]
        if sub == "tone":
            if len(parts) < 3:
                with self._lock:
                    st = self._load_state(api, cfg)
                cur = "raw（自然口语，允许脏话/口癖）" if st["allow_profanity"] else "clean（克制风格）"
                return True, f"当前表达风格：**{cur}**\n用法：`/x tone raw` 或 `/x tone clean`。", "表达风格"
            mode = parts[2].strip().lower()
            if mode in ("raw", "on", "true", "profanity", "自然"):
                val = True
            elif mode in ("clean", "off", "false", "polite", "克制"):
                val = False
            else:
                return True, "用法：`/x tone raw`（允许自然口语与脏话）或 `/x tone clean`（礼貌克制）。", "参数提示"
            with self._lock:
                st = self._load_state(api, cfg)
                st["allow_profanity"] = val
                self._save_state(api, st)
            return (
                True,
                f"✅ 已切换 X 分享语气为 **{'自然口语（允许脏话/口癖）' if val else '礼貌克制'}**。",
                "表达风格",
            )

        # /x likes [add <summary>] & /x bookmarks [add <summary>]
        if sub in ("likes", "like"):
            if len(parts) >= 3 and parts[2].lower() == "add":
                rem = _extract_subcommand_remainder(raw_text, parts[1])
                body = rem[3:].strip() if rem.lower().startswith("add") else ""
                if not body:
                    return True, "用法：`/x likes add <点赞推文摘要>`", "参数提示"
                with self._lock:
                    st = self._load_state(api, cfg)
                entry = self.record_interaction(api, "like", body, channel=st.get("last_channel", ""))
                return True, f"👍 已记录点赞：{entry['summary']}", "X 点赞记录"
            return True, self._format_interactions(api, cfg, "like"), "X 点赞记录"

        if sub in ("bookmarks", "bookmark", "favs"):
            if len(parts) >= 3 and parts[2].lower() == "add":
                rem = _extract_subcommand_remainder(raw_text, parts[1])
                body = rem[3:].strip() if rem.lower().startswith("add") else ""
                if not body:
                    return True, "用法：`/x bookmarks add <收藏推文摘要>`", "参数提示"
                with self._lock:
                    st = self._load_state(api, cfg)
                entry = self.record_interaction(api, "bookmark", body, channel=st.get("last_channel", ""))
                return True, f"⭐ 已记录收藏：{entry['summary']}", "X 收藏记录"
            return True, self._format_interactions(api, cfg, "bookmark"), "X 收藏记录"

        # ------------------------------------------------------------------
        # Commands below touch external peripherals -> strict trust + lease!
        # ------------------------------------------------------------------
        with self._lock:
            st = self._load_state(api, cfg)
        probe = self.probe_channels(api, cfg)
        if not probe["trusted"]:
            return True, f"🔒 {probe['trust_reason']}", "外设权限受限"

        # /x login [browser|phone]
        if sub == "login":
            req_raw = parts[2] if len(parts) >= 3 else "auto"
            target_ch, reason = self.decide_channel(req_raw, probe, st, cfg)
            if target_ch is None:
                return True, f"⚠️ 无法发起 X 登录引导：{reason}", "X 登录不可用"

            device = "desktop" if target_ch == "browser" else "android"
            ok_lease, lease_msg, _ = self._acquire_lease(
                device, api, ttl_secs=cfg["lease_ttl_secs"], priority="owner", purpose="x_login"
            )
            if not ok_lease:
                return True, f"🔒 无法获取 `{device}` 外设租约：{lease_msg}", "外设占用中"

            acct_hint = (
                f"机器人专属账号 **`@{st['bot_x_handle']}`**"
                if st["bot_x_handle"]
                else "机器人专属 X 账号（建议先用 `/x account <handle>` 绑定账号名）"
            )
            try:
                if target_ch == "browser":
                    out = api.run_tool_script(
                        "desktop_ctl.py",
                        ["open", _X_LOGIN_URL, "--wait", "2.5"],
                        timeout=45,
                    )
                    with self._lock:
                        st = self._load_state(api, cfg)
                        st["last_channel"] = "browser"
                        st["last_checked_ts"] = time.time()
                        self._save_state(api, st)
                    novnc = cfg["novnc_port"]
                    guide = (
                        f"**请在 noVNC 中亲自登录 {acct_hint}**\n"
                        f"- 通道选择：`browser`（{reason}）\n"
                        f"- SSH 隧道：`ssh -L {novnc}:127.0.0.1:{novnc} <user>@<host>` → 浏览器打开 `http://127.0.0.1:{novnc}/vnc.html`\n"
                        "- 安全提醒：请直接在图形界面输入账号密码并完成 2FA / 验证码，**切勿在聊天框发送密码**。\n"
                        "- 登录完成后发送 `/x verify browser` 校验并激活登录态。\n\n"
                        f"{scrub_secrets(out)}"
                    )
                    return True, guide, "X 浏览器登录引导"

                # phone channel
                out = api.run_tool_script("android_ctl.py", ["shot"], timeout=30)
                with self._lock:
                    st = self._load_state(api, cfg)
                    st["last_channel"] = "phone"
                    st["last_checked_ts"] = time.time()
                    self._save_state(api, st)
                guide = (
                    f"**请在已配对手机上亲自登录 {acct_hint}**\n"
                    f"- 通道选择：`phone`（{reason}）\n"
                    "- 操作步骤：在手机桌面直接点开 X App，亲自输入机器人专属账号完成登录与 2FA / 验证码验证（**切勿在聊天框发送密码**）。\n"
                    "- 登录完成后发送 `/x verify phone` 校验并激活登录态。\n\n"
                    f"{scrub_secrets(out)}"
                )
                return True, guide, "X 手机登录引导"
            finally:
                self._release_lease(device, api)

        # /x verify [browser|phone]
        if sub == "verify":
            if len(parts) >= 3:
                req_raw = parts[2]
                target_ch, reason = self.decide_channel(req_raw, probe, st, cfg)
            else:
                # Prefer last used channel if it is usable; else auto-decide
                if st["last_channel"] in ("browser", "phone"):
                    target_ch, reason = self.decide_channel(st["last_channel"], probe, st, cfg)
                    if target_ch is None:
                        target_ch, reason = self.decide_channel("auto", probe, st, cfg)
                else:
                    target_ch, reason = self.decide_channel("auto", probe, st, cfg)

            if target_ch is None:
                return True, f"⚠️ 无法校验 X 登录状态：{reason}", "X 校验不可用"

            device = "desktop" if target_ch == "browser" else "android"
            ok_lease, lease_msg, _ = self._acquire_lease(
                device, api, ttl_secs=cfg["lease_ttl_secs"], priority="owner", purpose="x_verify"
            )
            if not ok_lease:
                return True, f"🔒 无法获取 `{device}` 外设租约：{lease_msg}", "外设占用中"

            try:
                if target_ch == "browser":
                    txt_out = api.run_tool_script("desktop_ctl.py", ["text", "--max-chars", "1500"], timeout=25)
                    analysis = _analyze_browser_x_login(probe["browser_x_tab_url"], txt_out, st["bot_x_handle"])
                    extra_shot = ""
                    if analysis["status"] == "not_on_x":
                        # Active tab isn't X; navigate to x.com/home to verify live session
                        open_out = api.run_tool_script(
                            "desktop_ctl.py", ["open", _X_HOME_URL, "--wait", "2.5"], timeout=45
                        )
                        extra_shot = scrub_secrets(open_out)
                        analysis = _analyze_browser_x_login("", open_out, st["bot_x_handle"])
                        if analysis["status"] == "unknown":
                            txt_out2 = api.run_tool_script("desktop_ctl.py", ["text", "--max-chars", "1500"], timeout=25)
                            analysis = _analyze_browser_x_login(analysis["url"], txt_out2, st["bot_x_handle"])

                    now = time.time()
                    with self._lock:
                        st = self._load_state(api, cfg)
                        if analysis["status"] == "logged_in":
                            st["browser_logged_in"] = True
                        elif analysis["status"] in ("logged_out", "challenge"):
                            st["browser_logged_in"] = False
                        st["last_channel"] = "browser"
                        st["last_checked_ts"] = now
                        self._save_state(api, st)

                    icon = "✅" if analysis["logged_in"] else ("⏸️" if analysis["status"] == "challenge" else "❌")
                    lines = [
                        f"{icon} **浏览器 X 登录校验结果**",
                        f"- 状态：`{analysis['status']}` — {analysis['detail']}",
                        f"- 持久化登录态：`browser_logged_in = {st['browser_logged_in']}`",
                    ]
                    if not analysis["logged_in"]:
                        lines.append("- 下一步：请先执行 `/x login browser` 通过 noVNC 亲自登录，再运行 `/x verify browser`。")
                    if extra_shot:
                        lines.append("\n" + extra_shot)
                    return True, "\n".join(lines), "X 浏览器登录校验"

                # phone channel
                ui_out = api.run_tool_script("android_ctl.py", ["ui"], timeout=30)
                analysis = _analyze_phone_x_login(ui_out, st["bot_x_handle"])
                now = time.time()
                with self._lock:
                    st = self._load_state(api, cfg)
                    if analysis["status"] == "logged_in":
                        st["phone_logged_in"] = True
                    elif analysis["status"] in ("logged_out", "challenge"):
                        st["phone_logged_in"] = False
                    st["last_channel"] = "phone"
                    st["last_checked_ts"] = now
                    self._save_state(api, st)

                icon = "✅" if analysis["logged_in"] else ("⏸️" if analysis["status"] == "challenge" else "❌")
                lines = [
                    f"{icon} **手机 X 登录校验结果**",
                    f"- 状态：`{analysis['status']}` — {analysis['detail']}",
                    f"- 持久化登录态：`phone_logged_in = {st['phone_logged_in']}`",
                ]
                if not analysis["logged_in"]:
                    lines.append("- 下一步：请先在手机端打开 X App 登录机器人专属账号（可发 `/x login phone`），再运行 `/x verify phone`。")
                return True, "\n".join(lines), "X 手机登录校验"
            finally:
                self._release_lease(device, api)

        # /x feed [auto|browser|phone]
        if sub in ("feed", "home", "timeline"):
            req_raw = parts[2] if len(parts) >= 3 else "auto"
            target_ch, reason = self.decide_channel(req_raw, probe, st, cfg)
            if target_ch is None:
                return True, f"⚠️ 无法打开 X 时间线：{reason}", "X 浏览不可用"

            device = "desktop" if target_ch == "browser" else "android"
            ok_lease, lease_msg, _ = self._acquire_lease(
                device, api, ttl_secs=cfg["lease_ttl_secs"], priority="owner", purpose="x_feed"
            )
            if not ok_lease:
                return True, f"🔒 无法获取 `{device}` 外设租约：{lease_msg}", "外设占用中"

            try:
                if target_ch == "browser":
                    open_out = api.run_tool_script(
                        "desktop_ctl.py", ["open", _X_HOME_URL, "--wait", "2.5"], timeout=45
                    )
                    chk = _analyze_browser_x_login("", open_out, st["bot_x_handle"])
                    if chk["status"] in ("logged_out", "challenge"):
                        with self._lock:
                            st = self._load_state(api, cfg)
                            st["browser_logged_in"] = False
                            st["last_channel"] = "browser"
                            st["last_checked_ts"] = time.time()
                            self._save_state(api, st)
                        return (
                            True,
                            f"⏸️ **已自动暂停浏览（浏览器）**\n"
                            f"- 原因：{chk['detail']}\n"
                            "- 请执行 `/x login browser` 通过 noVNC 亲自登录后，再发送 `/x verify browser`。\n\n"
                            f"{scrub_secrets(open_out)}",
                            "X 需要重新登录",
                        )

                    digest_out = ""
                    if not _looks_like_tool_error(open_out):
                        txt_raw = api.run_tool_script("desktop_ctl.py", ["text", "--max-chars", "1600"], timeout=25)
                        chk2 = _analyze_browser_x_login(chk["url"], txt_raw, st["bot_x_handle"])
                        if chk2["status"] in ("logged_out", "challenge"):
                            with self._lock:
                                st = self._load_state(api, cfg)
                                st["browser_logged_in"] = False
                                st["last_channel"] = "browser"
                                st["last_checked_ts"] = time.time()
                                self._save_state(api, st)
                            return (
                                True,
                                f"⏸️ **已自动暂停浏览（浏览器）**\n"
                                f"- 原因：{chk2['detail']}\n"
                                "- 请执行 `/x login browser` 通过 noVNC 亲自登录后，再发送 `/x verify browser`。\n\n"
                                f"{scrub_secrets(open_out)}",
                                "X 需要重新登录",
                            )
                        if not _looks_like_tool_error(txt_raw):
                            digest_out = scrub_secrets(txt_raw)[:1200]
                        if chk["logged_in"] or chk2["logged_in"]:
                            with self._lock:
                                st = self._load_state(api, cfg)
                                st["browser_logged_in"] = True
                                st["last_channel"] = "browser"
                                st["last_checked_ts"] = time.time()
                                self._save_state(api, st)
                    else:
                        with self._lock:
                            st = self._load_state(api, cfg)
                            st["last_channel"] = "browser"
                            self._save_state(api, st)

                    acct_txt = f"`@{st['bot_x_handle']}`" if st["bot_x_handle"] else "未绑定"
                    parts_out = [
                        f"**X 主页时间线（通道：`browser` · 账号：{acct_txt}）**",
                        f"- 路由说明：{reason}",
                        "",
                        scrub_secrets(open_out),
                    ]
                    if digest_out:
                        parts_out.extend(["", "**页面文本摘要**", digest_out])
                    return True, "\n".join(parts_out), "X 时间线"

                # phone channel
                ui_out, in_x, nav_note = self._ensure_phone_x_foreground(api)
                shot_out = api.run_tool_script("android_ctl.py", ["shot"], timeout=30)
                chk = _analyze_phone_x_login(ui_out, st["bot_x_handle"])
                if chk["status"] in ("logged_out", "challenge"):
                    with self._lock:
                        st = self._load_state(api, cfg)
                        st["phone_logged_in"] = False
                        st["last_channel"] = "phone"
                        st["last_checked_ts"] = time.time()
                        self._save_state(api, st)
                    return (
                        True,
                        f"⏸️ **已自动暂停浏览（手机）**\n"
                        f"- 原因：{chk['detail']}\n"
                        "- 请在手机上亲自登录机器人专属 X 账号，完成后发送 `/x verify phone`。\n\n"
                        f"{scrub_secrets(shot_out)}",
                        "X 需要重新登录",
                    )

                with self._lock:
                    st = self._load_state(api, cfg)
                    if chk["logged_in"]:
                        st["phone_logged_in"] = True
                    st["last_channel"] = "phone"
                    st["last_checked_ts"] = time.time()
                    self._save_state(api, st)

                acct_txt = f"`@{st['bot_x_handle']}`" if st["bot_x_handle"] else "未绑定"
                digest = scrub_secrets(ui_out)[:1000] if not _looks_like_tool_error(ui_out) else ""
                lines = [
                    f"**X 主页时间线（通道：`phone` · 账号：{acct_txt}）**",
                    f"- 路由说明：{reason}",
                    f"- 导航状态：{nav_note}",
                    "",
                    scrub_secrets(shot_out),
                ]
                if not in_x:
                    lines.append("\n提示：未能自动从桌面首屏找到 X 图标，可滑动桌面或手动打开 X 后再试。")
                if digest:
                    lines.extend(["", "**手机 UI 摘要**", digest])
                return True, "\n".join(lines), "X 时间线"
            finally:
                self._release_lease(device, api)

        # /x search <query> [auto|browser|phone]
        if sub in ("search", "s", "find"):
            rem = _extract_subcommand_remainder(raw_text, parts[1])
            query, req_ch = _parse_search_args(rem)
            if not query:
                return (
                    True,
                    "用法：`/x search <关键词> [auto|browser|phone]`（示例：`/x search Rust agent browser`）。",
                    "参数提示",
                )

            target_ch, reason = self.decide_channel(req_ch, probe, st, cfg)
            if target_ch is None:
                return True, f"⚠️ 无法执行 X 搜索：{reason}", "X 搜索不可用"

            device = "desktop" if target_ch == "browser" else "android"
            ok_lease, lease_msg, _ = self._acquire_lease(
                device, api, ttl_secs=cfg["lease_ttl_secs"], priority="owner", purpose="x_search"
            )
            if not ok_lease:
                return True, f"🔒 无法获取 `{device}` 外设租约：{lease_msg}", "外设占用中"

            safe_q = scrub_secrets(query)
            try:
                if target_ch == "browser":
                    search_url = _X_SEARCH_URL_TMPL.format(query=quote_plus(query))
                    open_out = api.run_tool_script(
                        "desktop_ctl.py", ["open", search_url, "--wait", "2.5"], timeout=45
                    )
                    chk = _analyze_browser_x_login("", open_out, st["bot_x_handle"])
                    if chk["status"] in ("logged_out", "challenge"):
                        with self._lock:
                            st = self._load_state(api, cfg)
                            st["browser_logged_in"] = False
                            st["last_channel"] = "browser"
                            st["last_checked_ts"] = time.time()
                            self._save_state(api, st)
                        return (
                            True,
                            f"⏸️ **已自动暂停搜索（浏览器）**\n"
                            f"- 原因：{chk['detail']}\n"
                            "- 请执行 `/x login browser` 登录后再搜索。\n\n"
                            f"{scrub_secrets(open_out)}",
                            "X 需要重新登录",
                        )

                    digest_out = ""
                    if not _looks_like_tool_error(open_out):
                        txt_raw = api.run_tool_script("desktop_ctl.py", ["text", "--max-chars", "1600"], timeout=25)
                        chk2 = _analyze_browser_x_login(chk["url"], txt_raw, st["bot_x_handle"])
                        if chk2["status"] in ("logged_out", "challenge"):
                            with self._lock:
                                st = self._load_state(api, cfg)
                                st["browser_logged_in"] = False
                                st["last_channel"] = "browser"
                                st["last_checked_ts"] = time.time()
                                self._save_state(api, st)
                            return (
                                True,
                                f"⏸️ **已自动暂停搜索（浏览器）**\n"
                                f"- 原因：{chk2['detail']}\n"
                                "- 请执行 `/x login browser` 登录后再搜索。\n\n"
                                f"{scrub_secrets(open_out)}",
                                "X 需要重新登录",
                            )
                        if not _looks_like_tool_error(txt_raw):
                            digest_out = scrub_secrets(txt_raw)[:1200]

                    with self._lock:
                        st = self._load_state(api, cfg)
                        st["last_channel"] = "browser"
                        st["last_checked_ts"] = time.time()
                        self._save_state(api, st)

                    lines = [
                        f"**X 搜索结果：`{safe_q}`（通道：`browser`）**",
                        f"- 路由说明：{reason}",
                        f"- 搜索链接：`{search_url}`",
                        "",
                        scrub_secrets(open_out),
                    ]
                    if digest_out:
                        lines.extend(["", "**搜索结果文本摘要**", digest_out])
                    return True, "\n".join(lines), "X 搜索"

                # phone channel
                ui_out, in_x, nav_note = self._ensure_phone_x_foreground(api)
                chk = _analyze_phone_x_login(ui_out, st["bot_x_handle"])
                if chk["status"] in ("logged_out", "challenge"):
                    shot_out = api.run_tool_script("android_ctl.py", ["shot"], timeout=30)
                    with self._lock:
                        st = self._load_state(api, cfg)
                        st["phone_logged_in"] = False
                        st["last_channel"] = "phone"
                        st["last_checked_ts"] = time.time()
                        self._save_state(api, st)
                    return (
                        True,
                        f"⏸️ **已自动暂停搜索（手机）**\n"
                        f"- 原因：{chk['detail']}\n"
                        "- 请在手机上登录后再试。\n\n"
                        f"{scrub_secrets(shot_out)}",
                        "X 需要重新登录",
                    )

                search_step_note = nav_note
                latest_ui = ui_out
                if in_x:
                    tab_xy = _find_ui_target_coords(
                        latest_ui,
                        ("search and explore", "desc=search", '"search"', "搜索", "探索", "id=search", "id=query_view"),
                    )
                    if tab_xy is not None:
                        api.run_tool_script("android_ctl.py", ["tap", str(tab_xy[0]), str(tab_xy[1])], timeout=15)
                        if self._phone_launch_wait_secs > 0:
                            time.sleep(self._phone_launch_wait_secs)
                        ui_search = api.run_tool_script("android_ctl.py", ["ui"], timeout=25)
                        input_xy = _find_ui_target_coords(
                            ui_search,
                            ("search x", "search twitter", "搜索 x", "[edit]", "id=query_view", "id=search_src_text"),
                        )
                        if input_xy is not None:
                            api.run_tool_script("android_ctl.py", ["tap", str(input_xy[0]), str(input_xy[1])], timeout=15)
                        api.run_tool_script("android_ctl.py", ["type", query, "--enter"], timeout=25)
                        if self._phone_launch_wait_secs > 0:
                            time.sleep(self._phone_launch_wait_secs)
                        latest_ui = api.run_tool_script("android_ctl.py", ["ui"], timeout=25)
                        search_step_note = f"{nav_note} → 已输入关键词 `{safe_q}` 并回车"
                    else:
                        search_step_note = f"{nav_note} → 未自动定位到搜索入口按钮，已回传当前截屏"

                shot_out = api.run_tool_script("android_ctl.py", ["shot"], timeout=30)
                with self._lock:
                    st = self._load_state(api, cfg)
                    st["last_channel"] = "phone"
                    st["last_checked_ts"] = time.time()
                    self._save_state(api, st)

                digest = scrub_secrets(latest_ui)[:1000] if not _looks_like_tool_error(latest_ui) else ""
                lines = [
                    f"**X 搜索结果：`{safe_q}`（通道：`phone`）**",
                    f"- 路由说明：{reason}",
                    f"- 操作轨迹：{search_step_note}",
                    "",
                    scrub_secrets(shot_out),
                ]
                if digest:
                    lines.extend(["", "**手机 UI 摘要**", digest])
                return True, "\n".join(lines), "X 搜索"
            finally:
                self._release_lease(device, api)

        return True, f"未知 `/x` 子命令：`{sub}`\n\n{_X_USAGE}", "参数提示"


PLUGIN = XBrowsePlugin()


# Module-level helper wrappers for convenient programmatic & test imports
def probe_channels(api: PluginAPI, cfg: dict[str, Any] | None = None) -> dict[str, Any]:
    return PLUGIN.probe_channels(api, cfg)


def decide_channel(
    requested: str,
    probe: dict[str, Any],
    st: dict[str, Any],
    cfg: dict[str, Any] | None = None,
) -> tuple[str | None, str]:
    return PLUGIN.decide_channel(requested, probe, st, cfg)


def build_bot_decision_guidance(api: PluginAPI, cfg: dict[str, Any] | None = None) -> str:
    return PLUGIN.build_bot_decision_guidance(api, cfg)


def record_interaction(api: PluginAPI, kind: str, summary: str, channel: str = "") -> dict[str, Any]:
    return PLUGIN.record_interaction(api, kind, summary, channel=channel)
