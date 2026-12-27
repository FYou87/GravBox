"""
GravBox Autonomous Idle-Life Plugin (`/life`).

Simulates a living, self-governed agent during idle time when no user tasks or background jobs
are running — deciding its own schedule & pace, browsing X/web or playing on a paired Android
phone (browsing, liking & bookmarking allowed), recording a full daily Markdown & JSON diary,
and optionally chatting with registered sibling GravBox bots via `group_bus`.

Enable it by:
  1. Copying this template into `<BASE_DIR>/plugins/autonomy.py` (or toggling it in Android App -> Plugins):
       cp plugins/autonomy.example.py plugins/autonomy.py
       sudo systemctl restart feishu-agy.service
  2. Turning it on from your Owner private chat:
       /life on

Core Design & Hard Guardrails:
  1. Self-Determined Timing:
       - No rigid cron schedule. After every autonomous session, the bot decides its own next
         activity (`browse_x`, `play_phone`, `web_study`, `peer_bot_chat`, `journal_reflect`,
         `rest_sleep`) and `next_wake_mins` (e.g. short curiosity loop vs long rest/sleep),
         clamped only by safe engineering bounds (`min_wake_mins`..`max_wake_mins`).
  2. Dual-Layer Quota Control (LLM Self-Pacing + Hard Python Enforcement):
       - Daily point budget (`daily_budget_points`), max active runs (`max_daily_actions`),
         peer-bot chat cap (`max_daily_peer_chats`), and Owner share cap (`max_daily_owner_shares`).
       - Real-time budget telemetry is injected into every autonomous prompt so the bot budgets
         its own day and enters low-power / rest mode proactively.
       - Hard Python circuit breakers strictly prevent overspending even if the LLM asks for more.
       - Optional `preferred_backend` / `preferred_model` routes idle runs to a low-cost model.
  3. Likes & Bookmarks Allowed:
       - On X/web and whitelisted Android browsing apps, the bot may browse, scroll, search,
         watch/read, screenshot, **like (点赞)**, and **bookmark/favorite (收藏)**, logging each
         item to its daily diary.
  4. Daily Life Journal:
       - Persists `<BASE_DIR>/life_diary/YYYY-MM-DD.md` + `YYYY-MM-DD.json` + `state.json`
         recording every activity, cost, mood, energy, liked/bookmarked items, peer exchanges,
         and an automatic Daily Summary (`## 今日小结`).
  5. Peer-Bot Socializing with Mutual Quota Control:
       - Registered sibling GravBox bots exchange short notes via `group_bus` KV inbox
         (`autonomy_peer`), strictly verified against `bus_bots`, deducting quota on BOTH sender
         and receiver, with a hard `max_peer_chain_hops` cap (default 2) to prevent ping-pong loops.
  6. IRONCLAD Stranger Isolation:
       - NEVER DMs, replies, comments, posts publicly, calls, texts, or emails ANY human stranger
         on any platform.
       - Code-enforced Android app blocklist rejects all messaging/payment/private apps (WeChat,
         QQ, WhatsApp, Telegram, SMS, Phone, Contacts, Mail, Alipay, Banks, Settings, Gallery).
       - Code-enforced Feishu outbound gate ONLY ever messages the verified Owner DM `chat_id`.

Optional `config.json` -> `plugins.config.autonomy`:
  {
    "enabled_by_default": false,
    "tz_offset_hours": 8,
    "daily_budget_points": 20,
    "max_daily_actions": 10,
    "max_daily_peer_chats": 4,
    "max_daily_owner_shares": 2,
    "min_owner_share_gap_mins": 120,
    "min_idle_mins": 15,
    "min_wake_mins": 10,
    "max_wake_mins": 480,
    "initial_wake_mins": 5,
    "low_budget_ratio": 0.25,
    "max_peer_chain_hops": 2,
    "min_peer_chat_gap_mins": 20,
    "min_phone_battery": 35,
    "quiet_hours": "",
    "preferred_backend": "",
    "preferred_model": "",
    "action_timeout_secs": 150,
    "poll_secs": 30,
    "auto_start_scheduler": true,
    "inject_prompt_hint": true,
    "allowed_phone_apps": [
      "X", "Twitter", "Bilibili", "哔哩哔哩", "抖音", "小红书", "知乎", "YouTube", "Chrome", "GitHub"
    ],
    "activity_costs": {
      "rest_sleep": 0,
      "journal_reflect": 1,
      "peer_bot_chat": 1,
      "web_study": 2,
      "browse_x": 2,
      "play_phone": 3
    }
  }
"""

from __future__ import annotations

import datetime
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import threading
import time
from typing import Any
from urllib.parse import urlparse
import uuid

from gravbox import backends, state
from gravbox.plugins import GravBoxPlugin, PluginAPI
from gravbox.state import RequestContext

_PEER_KV_NS = "autonomy_peer"

_DEFAULT_ACTIVITY_COSTS: dict[str, int] = {
    "rest_sleep": 0,
    "journal_reflect": 1,
    "peer_bot_chat": 1,
    "web_study": 2,
    "browse_x": 2,
    "play_phone": 3,
}

_ACTIVITY_LABELS: dict[str, str] = {
    "rest_sleep": "休眠小憩",
    "journal_reflect": "整理思考与日记",
    "peer_bot_chat": "同机伙伴交流",
    "web_study": "网上冲浪/学习",
    "browse_x": "刷推/逛动态",
    "play_phone": "玩手机逛内容",
}

_ACTIVITY_ALIASES: dict[str, str] = {
    "auto": "auto",
    "x": "browse_x",
    "twitter": "browse_x",
    "browse_x": "browse_x",
    "刷推": "browse_x",
    "phone": "play_phone",
    "play_phone": "play_phone",
    "玩手机": "play_phone",
    "手机": "play_phone",
    "study": "web_study",
    "web": "web_study",
    "web_study": "web_study",
    "冲浪": "web_study",
    "peer": "peer_bot_chat",
    "bot": "peer_bot_chat",
    "peer_bot_chat": "peer_bot_chat",
    "交流": "peer_bot_chat",
    "reflect": "journal_reflect",
    "journal": "journal_reflect",
    "journal_reflect": "journal_reflect",
    "日记": "journal_reflect",
    "rest": "rest_sleep",
    "sleep": "rest_sleep",
    "rest_sleep": "rest_sleep",
    "休息": "rest_sleep",
}

_DEFAULT_ALLOWED_PHONE_APPS: tuple[str, ...] = (
    "X",
    "Twitter",
    "Bilibili",
    "哔哩哔哩",
    "抖音",
    "小红书",
    "知乎",
    "YouTube",
    "Chrome",
    "GitHub",
)

# Hard-blocked apps: messaging, calls, contacts, mail, payment, banking, system/private vaults.
# NEVER allowed in autonomous mode even if misconfigured.
_FORBIDDEN_PHONE_APP_KEYWORDS: tuple[str, ...] = (
    "wechat",
    "weixin",
    "com.tencent.mm",
    "微信",
    "qq",
    "com.tencent.mobileqq",
    "whatsapp",
    "telegram",
    "signal",
    "discord",
    "line",
    "messenger",
    "feishu",
    "lark",
    "飞书",
    "dingtalk",
    "钉钉",
    "slack",
    "sms",
    "mms",
    "messaging",
    "短信",
    "信息",
    "dialer",
    "phone",
    "电话",
    "通话",
    "contacts",
    "通讯录",
    "联系人",
    "mail",
    "gmail",
    "outlook",
    "邮箱",
    "邮件",
    "alipay",
    "支付宝",
    "bank",
    "银行",
    "wallet",
    "钱包",
    "pay",
    "支付",
    "binance",
    "okx",
    "coinbase",
    "bybit",
    "broker",
    "证券",
    "券商",
    "settings",
    "设置",
    "gallery",
    "photos",
    "相册",
    "图库",
    "authenticator",
    "1password",
    "bitwarden",
    "keepass",
)

_QUIET_RANGE_RE = re.compile(r"^(\d{1,2}):(\d{2})\s*[-~到至]\s*(\d{1,2}):(\d{2})$")
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_LIFE_PLAN_BLOCK_RE = re.compile(r"\[\[LIFE_PLAN:(.*?)\]\]", re.DOTALL)

_SECRET_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\b(?:sk|pk|rk|ak|ghp|gho|glpat|xoxb|xoxp|AIza)[-_A-Za-z0-9]{12,}\b"),
    re.compile(r"\bcli_[a-zA-Z0-9]{12,}\b"),
    re.compile(r"(?i)\b(?:app_secret|api_key|access_token|refresh_token|private_key|password|passwd)\s*[:=]\s*\S+"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._\-]{16,}"),
)

_AUTONOMY_AGENT_INSTRUCTIONS = (
    "仅管理员私聊可用：通过 `/life` 管理机器人的自主闲暇生活状态（`/life` 查看状态与剩余额度、"
    "`/life on|off` 启停、`/life now [auto|x|phone|study|peer|reflect|rest]` 立即执行一次、"
    "`/life diary [YYYY-MM-DD]` 查看每日生活日志与点赞收藏、`/life summary [YYYY-MM-DD]` 查看/生成今日小结、"
    "`/life budget <每日点数> [最大次数] [Bot交流上限]` 调整额度、`/life apps [list|set ...]` 管理手机浏览白名单、"
    "`/life peer [list|<bot> <消息>]` 查看或联系同机协作 Bot）。"
    "自主行为铁律：允许浏览/点赞/收藏并每日记账，严格遵守额度上限，允许与同机已注册 Bot 交流，严禁以任何方式私自联系陌生人类。"
)

_LIFE_USAGE = (
    "**自主闲暇生活插件用法（仅管理员私聊）**\n"
    "- `/life` 或 `/life status`：查看当前自主状态、心情精力、剩余额度与下次自定唤醒时间\n"
    "- `/life on` · `/life off`：开启 / 关闭空闲自主生活模式\n"
    "- `/life now [auto|x|phone|study|peer|reflect|rest]`：立刻执行一次自主活动（默认由机器人自选）\n"
    "- `/life diary [YYYY-MM-DD]`：查看今天或指定日期的活动流水、点赞与收藏记录\n"
    "- `/life summary [YYYY-MM-DD]`：查看或即时刷新当日生活小结\n"
    "- `/life budget <每日点数> [每日次数上限] [每日Bot交流上限]`：动态调整每日额度上限\n"
    "- `/life apps [list|set App1,App2,...]`：查看或设置手机允许浏览的娱乐/阅读白名单（自动屏蔽通讯与支付类 App）\n"
    "- `/life peer [list|<bot_handle> <内容>]`：查看同机在线伙伴或手动发送一条计入额度的伙伴留言"
)


def _local_dt(now: float, tz_offset_hours: float) -> datetime.datetime:
    tz = datetime.timezone(datetime.timedelta(hours=float(tz_offset_hours)))
    return datetime.datetime.fromtimestamp(float(now), tz=tz)


def _parse_quiet_range(raw: str) -> tuple[int, int] | None:
    m = _QUIET_RANGE_RE.fullmatch((raw or "").strip())
    if not m:
        return None
    sh, sm, eh, em = (int(m.group(i)) for i in range(1, 5))
    if not (0 <= sh <= 23 and 0 <= sm <= 59 and 0 <= eh <= 23 and 0 <= em <= 59):
        return None
    return sh * 60 + sm, eh * 60 + em


def _is_in_quiet_hours(dt: datetime.datetime, quiet_str: str) -> bool:
    parsed = _parse_quiet_range(quiet_str)
    if not parsed:
        return False
    start_m, end_m = parsed
    cur_m = dt.hour * 60 + dt.minute
    if start_m == end_m:
        return False
    if start_m < end_m:
        return start_m <= cur_m < end_m
    return cur_m >= start_m or cur_m < end_m


def _scrub_secrets(text: str) -> str:
    s = str(text or "")
    for pat in _SECRET_PATTERNS:
        s = pat.sub("[REDACTED]", s)
    return s


def _is_forbidden_phone_app(name: str) -> bool:
    low = re.sub(r"\s+", "", (name or "").strip().lower())
    if not low:
        return True
    for kw in _FORBIDDEN_PHONE_APP_KEYWORDS:
        if kw in low:
            return True
    return False


def _sanitize_phone_apps(raw_apps: Any) -> tuple[list[str], list[str]]:
    """Filter an app list into `(accepted_apps, rejected_apps)` using hard forbidden keywords."""
    if isinstance(raw_apps, str):
        items = [x.strip() for x in re.split(r"[,，;；\n]+", raw_apps) if x.strip()]
    elif isinstance(raw_apps, (list, tuple)):
        items = [str(x).strip() for x in raw_apps if str(x).strip()]
    else:
        items = list(_DEFAULT_ALLOWED_PHONE_APPS)

    accepted: list[str] = []
    rejected: list[str] = []
    seen: set[str] = set()
    for item in items:
        clean = item[:40].strip()
        key = clean.lower()
        if not clean or key in seen:
            continue
        seen.add(key)
        if _is_forbidden_phone_app(clean):
            rejected.append(clean)
        else:
            accepted.append(clean)
    return accepted, rejected


def _atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write(text)
        fh.flush()
    if os.name == "posix":
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
    os.replace(tmp, path)
    if os.name == "posix":
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass


def _extract_balanced_json(text: str) -> dict[str, Any] | None:
    """Extract the first valid JSON object from raw LLM output (supports [[LIFE_PLAN:{...}]] and ```json)."""
    if not text:
        return None
    candidates: list[str] = []
    # 1. Explicit [[LIFE_PLAN:{...}]] block (prefer last occurrence if multiple)
    for m in reversed(list(_LIFE_PLAN_BLOCK_RE.finditer(text))):
        candidates.append(m.group(1).strip())
    # 2. Fenced ```json block
    for m in reversed(list(re.finditer(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.DOTALL | re.IGNORECASE))):
        candidates.append(m.group(1).strip())
    # 3. Raw text fallback
    candidates.append(text.strip())

    for cand in candidates:
        try:
            obj = json.loads(cand)
            if isinstance(obj, dict):
                return obj
        except Exception:
            pass
        # Balanced brace scan from the last '{' or first '{'
        n = len(cand)
        for start in (i for i, ch in enumerate(cand) if ch == "{"):
            depth = 0
            in_str = False
            esc = False
            for j in range(start, n):
                ch = cand[j]
                if in_str:
                    if esc:
                        esc = False
                    elif ch == "\\":
                        esc = True
                    elif ch == '"':
                        in_str = False
                    continue
                if ch == '"':
                    in_str = True
                elif ch == "{":
                    depth += 1
                elif ch == "}":
                    depth -= 1
                    if depth == 0:
                        snippet = cand[start : j + 1]
                        try:
                            obj = json.loads(snippet)
                            if isinstance(obj, dict):
                                return obj
                        except Exception:
                            break
                        break
    return None


def _strip_life_plan_markers(text: str) -> str:
    if not text or "[[LIFE_PLAN:" not in text:
        return text
    cleaned = _LIFE_PLAN_BLOCK_RE.sub("", text)
    return re.sub(r"\n{3,}", "\n\n", cleaned).strip()


def _format_next_wake(ts: float, now: float, tz_offset: float) -> str:
    if ts <= 0:
        return "待首次唤醒"
    dt = _local_dt(ts, tz_offset)
    diff = int(round((ts - now) / 60.0))
    if diff <= 0:
        return f"{dt.strftime('%H:%M')}（即将执行）"
    if diff < 60:
        return f"{dt.strftime('%H:%M')}（约 {diff} 分钟后）"
    hrs, mins = divmod(diff, 60)
    return f"{dt.strftime('%m-%d %H:%M')}（约 {hrs} 小时 {mins} 分钟后）"


def _seconds_until_next_midnight(now: float, tz_offset: float) -> float:
    dt = _local_dt(now, tz_offset)
    nxt = (dt + datetime.timedelta(days=1)).replace(hour=0, minute=2, second=0, microsecond=0)
    return max(60.0, (nxt - dt).total_seconds())


class AutonomyPlugin(GravBoxPlugin):
    name = "autonomy"
    version = "1.0.0"
    description = "自主闲暇生活插件：空闲自决作息、刷推/玩手机（可点赞收藏）、严格自控额度、每日日记、同机 Bot 交流、严禁私联陌生人类 (/life)"
    scope = "owner"  # CRITICAL: Fail-closed Owner-only — controls peripherals & private life diary!
    commands = {"/life"}
    lock_free_commands = {"/life"}
    agent_instructions = _AUTONOMY_AGENT_INSTRUCTIONS
    help_lines = (
        "- **`/life [on|off|now|diary|summary|budget|apps|peer]`**：管理机器人的空闲自主生活、额度控制、每日日志与同机伙伴交流",
    )

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._cycle_lock = threading.Lock()
        self._stop_ev = threading.Event()
        self._thread: threading.Thread | None = None
        self._api: PluginAPI | None = None
        self._last_user_activity_ts: float = 0.0
        # Injectable test hooks (never exposed to users)
        self._llm_runner_override: Any = None
        self._probe_peripherals_override: Any = None

    # ------------------------------------------------------------------
    # Config & paths
    # ------------------------------------------------------------------
    @staticmethod
    def _cfg(api: PluginAPI) -> dict[str, Any]:
        raw = api.get_plugin_config("autonomy") or {}
        tz_offset = max(-12.0, min(14.0, float(raw.get("tz_offset_hours", 8.0))))
        daily_budget = max(1, min(500, int(raw.get("daily_budget_points", 20))))
        max_actions = max(1, min(100, int(raw.get("max_daily_actions", 10))))
        max_peer_chats = max(0, min(30, int(raw.get("max_daily_peer_chats", 4))))
        max_owner_shares = max(0, min(10, int(raw.get("max_daily_owner_shares", 2))))
        min_owner_share_gap = max(10.0, min(1440.0, float(raw.get("min_owner_share_gap_mins", 120.0))))
        min_idle = max(0.0, min(720.0, float(raw.get("min_idle_mins", 15.0))))
        min_wake = max(5.0, min(240.0, float(raw.get("min_wake_mins", 10.0))))
        max_wake = max(min_wake, min(1440.0, float(raw.get("max_wake_mins", 480.0))))
        init_wake = max(1.0, min(max_wake, float(raw.get("initial_wake_mins", 5.0))))
        low_ratio = max(0.05, min(0.8, float(raw.get("low_budget_ratio", 0.25))))
        max_hops = max(1, min(4, int(raw.get("max_peer_chain_hops", 2))))
        min_peer_gap = max(1.0, min(480.0, float(raw.get("min_peer_chat_gap_mins", 20.0))))
        min_batt = max(10, min(90, int(raw.get("min_phone_battery", 35))))
        timeout_secs = max(30, min(600, int(raw.get("action_timeout_secs", 150))))
        poll_secs = max(5.0, min(300.0, float(raw.get("poll_secs", 30.0))))
        quiet_hours = str(raw.get("quiet_hours", "") or "").strip()
        if quiet_hours and not _parse_quiet_range(quiet_hours):
            quiet_hours = ""

        costs = dict(_DEFAULT_ACTIVITY_COSTS)
        raw_costs = raw.get("activity_costs")
        if isinstance(raw_costs, dict):
            for k, v in raw_costs.items():
                if k in costs:
                    try:
                        costs[k] = max(0, min(50, int(v)))
                    except Exception:
                        pass
        costs["rest_sleep"] = 0  # rest_sleep is always zero-cost

        allowed_apps, _ = _sanitize_phone_apps(raw.get("allowed_phone_apps", list(_DEFAULT_ALLOWED_PHONE_APPS)))
        if not allowed_apps:
            allowed_apps = list(_DEFAULT_ALLOWED_PHONE_APPS)

        return {
            "enabled_by_default": bool(raw.get("enabled_by_default", False)),
            "tz_offset_hours": tz_offset,
            "daily_budget_points": daily_budget,
            "max_daily_actions": max_actions,
            "max_daily_peer_chats": max_peer_chats,
            "max_daily_owner_shares": max_owner_shares,
            "min_owner_share_gap_mins": min_owner_share_gap,
            "min_idle_mins": min_idle,
            "min_wake_mins": min_wake,
            "max_wake_mins": max_wake,
            "initial_wake_mins": init_wake,
            "low_budget_ratio": low_ratio,
            "max_peer_chain_hops": max_hops,
            "min_peer_chat_gap_mins": min_peer_gap,
            "min_phone_battery": min_batt,
            "quiet_hours": quiet_hours,
            "preferred_backend": str(raw.get("preferred_backend") or "").strip().lower(),
            "preferred_model": str(raw.get("preferred_model") or "").strip(),
            "owner_dm_chat_id": str(raw.get("owner_dm_chat_id") or "").strip(),
            "action_timeout_secs": timeout_secs,
            "poll_secs": poll_secs,
            "auto_start_scheduler": bool(raw.get("auto_start_scheduler", True)),
            "inject_prompt_hint": bool(raw.get("inject_prompt_hint", True)),
            "allowed_phone_apps": allowed_apps,
            "activity_costs": costs,
        }

    @staticmethod
    def _diary_dir(api: PluginAPI) -> Path:
        d = api.base_dir / "life_diary"
        d.mkdir(parents=True, exist_ok=True)
        if os.name == "posix":
            try:
                os.chmod(d, 0o700)
            except OSError:
                pass
        return d

    @classmethod
    def _workspace_dir(cls, api: PluginAPI) -> Path:
        ws = cls._diary_dir(api) / "workspace"
        ws.mkdir(parents=True, exist_ok=True)
        return ws

    @classmethod
    def _state_path(cls, api: PluginAPI) -> Path:
        return cls._diary_dir(api) / "state.json"

    @classmethod
    def _day_md_path(cls, api: PluginAPI, day_str: str) -> Path:
        return cls._diary_dir(api) / f"{day_str}.md"

    @classmethod
    def _day_json_path(cls, api: PluginAPI, day_str: str) -> Path:
        return cls._diary_dir(api) / f"{day_str}.json"

    @staticmethod
    def _resolve_tool_path(api: PluginAPI, script_name: str) -> Path | None:
        for cand in (api.base_dir / "tools" / script_name, state.REPO_DIR / "tools" / script_name):
            if cand.is_file():
                return cand
        return None

    @staticmethod
    def _self_bot_handle(api: PluginAPI) -> str:
        bus = api.group_bus
        if bus is not None and bus.is_enabled():
            h = str(bus.get_bot_handle() or "").strip().lower()
            if h:
                return h
        with state.cfg_lock:
            b = str(state.cfg.get("backend") or "gravbox").strip().lower()
        return b or "gravbox"

    # ------------------------------------------------------------------
    # Persistent state & daily ledger
    # ------------------------------------------------------------------
    def _load_state(self, api: PluginAPI, cfg: dict[str, Any], now: float | None = None) -> dict[str, Any]:
        eff_now = time.time() if now is None else float(now)
        today_str = _local_dt(eff_now, cfg["tz_offset_hours"]).strftime("%Y-%m-%d")
        base: dict[str, Any] = {
            "enabled": bool(cfg["enabled_by_default"]),
            "owner_dm_chat_id": cfg["owner_dm_chat_id"],
            "mood": "平静好奇",
            "energy": 80,
            "current_activity": "idle",
            "last_action_ts": 0.0,
            "next_wake_ts": 0.0,
            "planned_next_activity": "auto",
            "planned_reason": "空闲时自己决定做点什么",
            "daily_date": today_str,
            "daily_points_used": 0,
            "daily_actions_used": 0,
            "daily_peer_chats_used": 0,
            "daily_owner_shares_used": 0,
            "last_owner_share_ts": 0.0,
            "last_peer_chat_by_bot": {},
            "budget_exhausted_logged_date": "",
            "budget_override": {},
            "allowed_phone_apps_override": [],
            "recent_highlights": [],
            "today_liked": [],
            "today_bookmarked": [],
        }
        p = self._state_path(api)
        if p.is_file():
            try:
                loaded = json.loads(p.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    base.update(loaded)
            except Exception:
                pass

        # Day rollover: finalize yesterday's summary before resetting daily counters
        prev_day = str(base.get("daily_date") or "").strip()
        if prev_day and prev_day != today_str:
            try:
                self._write_daily_summary_section(api, prev_day, cfg, base)
            except Exception:
                pass
            base["daily_date"] = today_str
            base["daily_points_used"] = 0
            base["daily_actions_used"] = 0
            base["daily_peer_chats_used"] = 0
            base["daily_owner_shares_used"] = 0
            base["today_liked"] = []
            base["today_bookmarked"] = []
            base["energy"] = min(100, max(75, int(base.get("energy", 80)) + 20))
            base["budget_exhausted_logged_date"] = ""
            self._save_state(api, base)

        if not isinstance(base.get("last_peer_chat_by_bot"), dict):
            base["last_peer_chat_by_bot"] = {}
        if not isinstance(base.get("budget_override"), dict):
            base["budget_override"] = {}
        if not isinstance(base.get("allowed_phone_apps_override"), list):
            base["allowed_phone_apps_override"] = []
        if not isinstance(base.get("recent_highlights"), list):
            base["recent_highlights"] = []
        if not isinstance(base.get("today_liked"), list):
            base["today_liked"] = []
        if not isinstance(base.get("today_bookmarked"), list):
            base["today_bookmarked"] = []
        return base

    def _save_state(self, api: PluginAPI, st: dict[str, Any]) -> None:
        _atomic_write_text(self._state_path(api), json.dumps(st, ensure_ascii=False, indent=2) + "\n")

    @staticmethod
    def _effective_limits(st: dict[str, Any], cfg: dict[str, Any]) -> dict[str, Any]:
        ov = st.get("budget_override") if isinstance(st.get("budget_override"), dict) else {}
        points = max(1, min(500, int(ov.get("daily_budget_points", cfg["daily_budget_points"]))))
        actions = max(1, min(100, int(ov.get("max_daily_actions", cfg["max_daily_actions"]))))
        peer_chats = max(0, min(30, int(ov.get("max_daily_peer_chats", cfg["max_daily_peer_chats"]))))
        owner_shares = max(0, min(10, int(ov.get("max_daily_owner_shares", cfg["max_daily_owner_shares"]))))
        apps_ov = st.get("allowed_phone_apps_override")
        if isinstance(apps_ov, list) and apps_ov:
            apps, _ = _sanitize_phone_apps(apps_ov)
            if not apps:
                apps = list(cfg["allowed_phone_apps"])
        else:
            apps = list(cfg["allowed_phone_apps"])
        return {
            "daily_budget_points": points,
            "max_daily_actions": actions,
            "max_daily_peer_chats": peer_chats,
            "max_daily_owner_shares": owner_shares,
            "allowed_phone_apps": apps,
        }

    def _load_day_ledger(self, api: PluginAPI, day_str: str) -> dict[str, Any]:
        p = self._day_json_path(api, day_str)
        base: dict[str, Any] = {
            "date": day_str,
            "bot_handle": self._self_bot_handle(api),
            "entries": [],
            "liked": [],
            "bookmarked": [],
            "peer_exchanges": [],
            "total_points": 0,
            "total_actions": 0,
        }
        if p.is_file():
            try:
                raw = json.loads(p.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    base.update(raw)
            except Exception:
                pass
        return base

    def _save_day_ledger(self, api: PluginAPI, day_str: str, ledger: dict[str, Any]) -> None:
        _atomic_write_text(self._day_json_path(api, day_str), json.dumps(ledger, ensure_ascii=False, indent=2) + "\n")

    def _append_diary_entry(
        self,
        api: PluginAPI,
        cfg: dict[str, Any],
        now: float,
        *,
        activity: str,
        cost: int,
        summary: str,
        mood: str,
        energy: int,
        liked: list[str],
        bookmarked: list[str],
        peer_note: str = "",
        next_plan_text: str = "",
        budget_after_text: str = "",
    ) -> dict[str, Any]:
        dt = _local_dt(now, cfg["tz_offset_hours"])
        day_str = dt.strftime("%Y-%m-%d")
        hm = dt.strftime("%H:%M")
        act_label = _ACTIVITY_LABELS.get(activity, activity)

        clean_summary = _scrub_secrets(summary).strip()[:500] or "按计划完成一次闲暇活动。"
        clean_liked = [_scrub_secrets(str(x)).strip()[:140] for x in liked if str(x).strip()][:8]
        clean_bookmarked = [_scrub_secrets(str(x)).strip()[:140] for x in bookmarked if str(x).strip()][:8]
        clean_peer = _scrub_secrets(peer_note).strip()[:240]
        clean_next = _scrub_secrets(next_plan_text).strip()[:160]

        # 1. Update structured daily JSON ledger
        ledger = self._load_day_ledger(api, day_str)
        entry = {
            "ts": round(now, 2),
            "time": hm,
            "activity": activity,
            "activity_label": act_label,
            "cost": int(cost),
            "mood": mood,
            "energy": int(energy),
            "summary": clean_summary,
            "liked": clean_liked,
            "bookmarked": clean_bookmarked,
            "peer_note": clean_peer,
            "next_plan": clean_next,
        }
        ledger.setdefault("entries", []).append(entry)
        for item in clean_liked:
            if item not in ledger["liked"]:
                ledger["liked"].append(item)
        for item in clean_bookmarked:
            if item not in ledger["bookmarked"]:
                ledger["bookmarked"].append(item)
        if clean_peer:
            ledger.setdefault("peer_exchanges", []).append(f"[{hm}] {clean_peer}")
        ledger["total_points"] = int(ledger.get("total_points", 0)) + int(cost)
        if cost > 0:
            ledger["total_actions"] = int(ledger.get("total_actions", 0)) + 1
        self._save_day_ledger(api, day_str, ledger)

        # 2. Update human-readable Markdown diary (insert before `## 今日小结` if present)
        md_path = self._day_md_path(api, day_str)
        bot_h = self._self_bot_handle(api)
        if md_path.is_file():
            content = md_path.read_text(encoding="utf-8")
        else:
            content = f"# {day_str} 自主生活日志 (@{bot_h})\n\n"

        lines = [
            f"### {hm} · {act_label}（消耗 {cost} 点 · 心情：{mood} · 精力：{energy}/100）",
            f"- {clean_summary}",
        ]
        if clean_liked:
            lines.append("- 👍 点赞：" + "；".join(clean_liked))
        if clean_bookmarked:
            lines.append("- ⭐ 收藏：" + "；".join(clean_bookmarked))
        if clean_peer:
            lines.append(f"- 🤖 伙伴交流：{clean_peer}")
        if budget_after_text:
            lines.append(f"- 💰 额度：{budget_after_text}")
        if clean_next:
            lines.append(f"- ⏰ 下次计划：{clean_next}")
        block = "\n".join(lines) + "\n\n"

        marker = "\n## 今日小结"
        if marker in content:
            head, tail = content.split(marker, 1)
            new_content = head.rstrip() + "\n\n" + block + "## 今日小结" + tail
        else:
            new_content = content.rstrip() + "\n\n" + block
        _atomic_write_text(md_path, new_content)
        return entry

    def _build_daily_summary_markdown(
        self,
        api: PluginAPI,
        day_str: str,
        cfg: dict[str, Any],
        st: dict[str, Any] | None = None,
    ) -> str:
        ledger = self._load_day_ledger(api, day_str)
        entries = ledger.get("entries") or []
        eff_st = st if st is not None else self._load_state(api, cfg)
        limits = self._effective_limits(eff_st, cfg)

        act_counts: dict[str, int] = {}
        for e in entries:
            lbl = str(e.get("activity_label") or e.get("activity") or "活动")
            act_counts[lbl] = act_counts.get(lbl, 0) + 1
        mix_str = "、".join(f"{k}×{v}" for k, v in act_counts.items()) if act_counts else "暂无记录"

        liked = ledger.get("liked") or []
        bookmarked = ledger.get("bookmarked") or []
        peers = ledger.get("peer_exchanges") or []
        pts = int(ledger.get("total_points", 0))
        acts = int(ledger.get("total_actions", 0))

        lines = [
            f"- 活动统计：共记录 {len(entries)} 条（消耗额度 {acts}/{limits['max_daily_actions']} 次，{pts}/{limits['daily_budget_points']} 点）· 分布：{mix_str}",
            f"- 点赞 {len(liked)} 条 · 收藏 {len(bookmarked)} 条 · 同机伙伴交流 {len(peers)} 次",
        ]
        if entries:
            highlights = [f"{e.get('time', '')} {e.get('summary', '')[:72]}" for e in entries[-5:]]
            lines.append("- 主要足迹：")
            for h in highlights:
                lines.append(f"  - {h}")
        if liked:
            lines.append("- 👍 今日点赞：" + "；".join(str(x) for x in liked[:8]))
        if bookmarked:
            lines.append("- ⭐ 今日收藏：" + "；".join(str(x) for x in bookmarked[:8]))
        if peers:
            lines.append("- 🤖 同机伙伴交流：" + "；".join(str(x) for x in peers[:6]))
        return "\n".join(lines)

    def _write_daily_summary_section(
        self,
        api: PluginAPI,
        day_str: str,
        cfg: dict[str, Any],
        st: dict[str, Any] | None = None,
    ) -> str:
        summary_body = self._build_daily_summary_markdown(api, day_str, cfg, st)
        md_path = self._day_md_path(api, day_str)
        bot_h = self._self_bot_handle(api)
        if md_path.is_file():
            content = md_path.read_text(encoding="utf-8")
        else:
            content = f"# {day_str} 自主生活日志 (@{bot_h})\n\n"
        marker = "\n## 今日小结"
        if marker in content:
            head, _ = content.split(marker, 1)
            updated = head.rstrip() + f"\n\n## 今日小结\n{summary_body}\n"
        elif content.startswith("## 今日小结"):
            updated = f"## 今日小结\n{summary_body}\n"
        else:
            updated = content.rstrip() + f"\n\n## 今日小结\n{summary_body}\n"
        _atomic_write_text(md_path, updated)
        return summary_body

    # ------------------------------------------------------------------
    # Peer-Bot Social Bus (STRICTLY registered sibling bots, ZERO strangers!)
    # ------------------------------------------------------------------
    def _list_registered_peer_bots(self, api: PluginAPI) -> list[dict[str, Any]]:
        bus = api.group_bus
        if bus is None or not bus.is_enabled():
            return []
        self_h = self._self_bot_handle(api)
        online = bus.list_online_bots() or []
        all_bots = bus.list_all_bots() or []
        online_set = {str(b.get("bot_handle") or "").strip().lower() for b in online}
        peers: list[dict[str, Any]] = []
        seen: set[str] = set()
        for b in [*online, *all_bots]:
            h = str(b.get("bot_handle") or "").strip().lower()
            if not h or h == self_h or h in seen:
                continue
            seen.add(h)
            rec = dict(b)
            rec["online"] = h in online_set
            peers.append(rec)
        return peers

    def _resolve_registered_peer(self, api: PluginAPI, raw_target: str) -> dict[str, Any] | None:
        """Verify `raw_target` is a real registered sibling GravBox bot (NEVER an unknown/human target)."""
        q = (raw_target or "").strip().lstrip("@").lower()
        if not q:
            return None
        bus = api.group_bus
        if bus is None or not bus.is_enabled():
            return None
        self_h = self._self_bot_handle(api)
        resolved = str(bus.resolve_bot_handle(q) or "").strip().lower()
        peers = self._list_registered_peer_bots(api)
        for p in peers:
            ph = str(p.get("bot_handle") or "").strip().lower()
            pn = str(p.get("bot_name") or "").strip().lower()
            if ph == self_h:
                continue
            if ph == resolved or ph == q or (pn and pn == q):
                return p
        return None

    def _pop_peer_inbox(self, api: PluginAPI) -> list[dict[str, Any]]:
        bus = api.group_bus
        if bus is None or not bus.is_enabled():
            return []
        self_h = self._self_bot_handle(api)
        key = f"inbox:{self_h}"
        raw = bus.get_kv(_PEER_KV_NS, key, "")
        if not raw:
            return []
        try:
            items = json.loads(raw)
        except Exception:
            items = []
        if not isinstance(items, list) or not items:
            return []
        bus.set_kv(_PEER_KV_NS, key, "[]")
        return [m for m in items if isinstance(m, dict)]

    def _peek_peer_inbox_count(self, api: PluginAPI) -> int:
        bus = api.group_bus
        if bus is None or not bus.is_enabled():
            return 0
        self_h = self._self_bot_handle(api)
        raw = bus.get_kv(_PEER_KV_NS, f"inbox:{self_h}", "")
        if not raw:
            return 0
        try:
            items = json.loads(raw)
            return len(items) if isinstance(items, list) else 0
        except Exception:
            return 0

    def _deliver_peer_message(
        self,
        api: PluginAPI,
        cfg: dict[str, Any],
        st: dict[str, Any],
        target_raw: str,
        message: str,
        *,
        hop: int = 1,
        now: float | None = None,
        manual: bool = False,
    ) -> tuple[bool, str]:
        """Deliver a quota-checked note to a registered sibling bot via `group_bus` KV."""
        eff_now = time.time() if now is None else float(now)
        bus = api.group_bus
        if bus is None or not bus.is_enabled():
            return False, "group_bus 未启用，无法与其他 Bot 交流。"

        peer = self._resolve_registered_peer(api, target_raw)
        if peer is None:
            return False, f"目标 `{target_raw}` 不是已注册的同机 GravBox 伙伴，已拦截（严禁联系外部/陌生人类）。"

        limits = self._effective_limits(st, cfg)
        if hop > cfg["max_peer_chain_hops"]:
            return False, f"同机伙伴对话链已达防循环上限（{cfg['max_peer_chain_hops']} 跳），本轮仅记录不回发。"

        if not manual and int(st.get("daily_peer_chats_used", 0)) >= limits["max_daily_peer_chats"]:
            return False, f"今日同机伙伴交流已达上限（{limits['max_daily_peer_chats']} 次），节省额度跳过发送。"

        peer_h = str(peer.get("bot_handle") or "").strip().lower()
        last_map = st.get("last_peer_chat_by_bot") or {}
        last_ts = float(last_map.get(peer_h) or 0.0)
        if not manual and last_ts > 0 and (eff_now - last_ts) < cfg["min_peer_chat_gap_mins"] * 60.0:
            rem = int((cfg["min_peer_chat_gap_mins"] * 60.0 - (eff_now - last_ts)) / 60.0) + 1
            return False, f"与 @{peer_h} 刚刚交流过，冷却中（剩余约 {rem} 分钟）。"

        clean_msg = _scrub_secrets(re.sub(r"\s+", " ", (message or "")).strip())[:300]
        if len(clean_msg) < 2:
            return False, "消息内容为空。"

        self_h = self._self_bot_handle(api)
        self_name = (state.bot_name or self_h).strip()
        key = f"inbox:{peer_h}"
        existing_raw = bus.get_kv(_PEER_KV_NS, key, "")
        inbox: list[dict[str, Any]] = []
        if existing_raw:
            try:
                parsed = json.loads(existing_raw)
                if isinstance(parsed, list):
                    inbox = [x for x in parsed if isinstance(x, dict)]
            except Exception:
                inbox = []

        inbox.append(
            {
                "id": f"peer_{uuid.uuid4().hex[:8]}",
                "from_bot": self_h,
                "from_name": self_name,
                "to_bot": peer_h,
                "text": clean_msg,
                "hop": int(hop),
                "created_at": round(eff_now, 2),
            }
        )
        inbox = inbox[-20:]
        bus.set_kv(_PEER_KV_NS, key, json.dumps(inbox, ensure_ascii=False))

        st["daily_peer_chats_used"] = int(st.get("daily_peer_chats_used", 0)) + 1
        last_map[peer_h] = eff_now
        st["last_peer_chat_by_bot"] = last_map
        return True, f"已向同机伙伴 @{peer_h} 留言（hop={hop}）：{clean_msg}"

    # ------------------------------------------------------------------
    # Peripheral readiness probes & idle gating
    # ------------------------------------------------------------------
    def _probe_peripherals(self, api: PluginAPI, cfg: dict[str, Any]) -> dict[str, Any]:
        if self._probe_peripherals_override is not None:
            return dict(self._probe_peripherals_override(api, cfg))

        info: dict[str, Any] = {
            "desktop_ready": False,
            "desktop_reason": "未检测到图形浏览器 CDP",
            "phone_ready": False,
            "phone_reason": "未检测到在线手机外设",
            "phone_battery": None,
            "phone_paused": False,
        }

        # 1. Check graphical desktop Chrome CDP port
        desktop_tool = self._resolve_tool_path(api, "desktop_ctl.py")
        if desktop_tool is not None:
            cdp_url = os.environ.get("GRAVBOX_CDP_URL", "http://127.0.0.1:9222")
            try:
                u = urlparse(cdp_url)
                host = u.hostname or "127.0.0.1"
                port = int(u.port or 9222)
                with socket.create_connection((host, port), timeout=0.6):
                    info["desktop_ready"] = True
                    info["desktop_reason"] = f"CDP {host}:{port} 在线"
            except OSError:
                info["desktop_reason"] = "图形浏览器未启动"

        # 2. Check Android peripheral (gateway RPC or local Termux)
        android_tool = self._resolve_tool_path(api, "android_ctl.py")
        if android_tool is not None:
            try:
                from gravbox.android_gateway import call_gateway_rpc, is_gateway_reachable

                if is_gateway_reachable(timeout=0.8):
                    st_res = call_gateway_rpc("/rpc/status", payload={}, timeout=2.5)
                    devs = st_res.get("devices") if isinstance(st_res, dict) else None
                    online_devs = [d for d in (devs or []) if isinstance(d, dict) and d.get("online")]
                    if online_devs:
                        d0 = online_devs[0]
                        paused = bool(d0.get("paused", False))
                        batt = d0.get("battery")
                        batt_int = int(batt) if isinstance(batt, (int, float)) else None
                        info["phone_paused"] = paused
                        info["phone_battery"] = batt_int
                        if paused:
                            info["phone_reason"] = "手机端处于紧急暂停"
                        elif batt_int is not None and batt_int < cfg["min_phone_battery"]:
                            info["phone_reason"] = f"手机电量偏低（{batt_int}% < {cfg['min_phone_battery']}%）"
                        else:
                            info["phone_ready"] = True
                            info["phone_reason"] = f"已配对手机在线（{d0.get('label') or d0.get('device_id', 'phone')}）"
                    else:
                        info["phone_reason"] = "网关在线但暂无已连接手机"
                elif state.is_android_termux():
                    info["phone_ready"] = True
                    info["phone_reason"] = "本机 Android Termux 环境可用"
            except Exception as exc:
                info["phone_reason"] = f"探测跳过（{exc}）"

        return info

    def _is_host_busy(self) -> tuple[bool, str]:
        # 1. Check active background tasks
        with state.bg_tasks_lock:
            for t in state.bg_tasks.values():
                if getattr(t, "status", "") in ("queued", "running"):
                    return True, f"存在运行中后台任务 ({t.task_id})"
        # 2. Non-blocking probe of any active foreground chat session lock
        with state.chat_locks_guard:
            locks_snapshot = list(state._chat_locks.items())
        for skey, lk in locks_snapshot:
            if lk.locked():
                return True, f"存在进行中的对话会话 ({skey[:16]})"
        return False, ""

    # ------------------------------------------------------------------
    # LLM invocation & prompt builder
    # ------------------------------------------------------------------
    def _run_autonomous_llm(self, prompt: str, api: PluginAPI, cfg: dict[str, Any]) -> tuple[bool, str]:
        if self._llm_runner_override is not None:
            return self._llm_runner_override(prompt)
        backend = (
            backends.get_backend(cfg["preferred_backend"])
            if cfg["preferred_backend"]
            else backends.get_owner_backend()
        )
        eff_model = cfg["preferred_model"] or None
        timeout_secs = cfg["action_timeout_secs"]
        cmd = backend.build_owner_cmd(prompt=prompt, conv_id=None, model=eff_model, timeout_secs=timeout_secs)
        env = backend.build_owner_env(model=eff_model)
        ws = self._workspace_dir(api)
        try:
            p = subprocess.run(
                cmd,
                cwd=str(ws),
                env=env,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=timeout_secs + 10,
            )
            ok, reply, _ = backend.parse_output(p.returncode, p.stdout, p.stderr, None, is_owner_p2p=True)
            return ok, reply
        except subprocess.TimeoutExpired:
            return False, f"autonomous action timed out ({timeout_secs}s)"
        except Exception as exc:
            return False, str(exc)

    def _choose_effective_activity(
        self,
        requested: str,
        st: dict[str, Any],
        cfg: dict[str, Any],
        limits: dict[str, Any],
        peripherals: dict[str, Any],
        inbox: list[dict[str, Any]],
        dt: datetime.datetime,
    ) -> tuple[str, int, str]:
        """
        Resolve the concrete activity & point cost respecting peripheral readiness and hard quota caps.
        Returns `(activity_key, point_cost, fallback_note)`.
        """
        costs = cfg["activity_costs"]
        rem_points = max(0, limits["daily_budget_points"] - int(st.get("daily_points_used", 0)))
        rem_actions = max(0, limits["max_daily_actions"] - int(st.get("daily_actions_used", 0)))
        low_budget = rem_points <= max(1, int(limits["daily_budget_points"] * cfg["low_budget_ratio"]))

        act = _ACTIVITY_ALIASES.get((requested or "auto").strip().lower(), "auto")
        note = ""

        if act == "rest_sleep":
            return "rest_sleep", 0, ""

        if rem_points <= 0 or rem_actions <= 0:
            return "rest_sleep", 0, "今日自主额度已用完，自动转入 0 消耗休眠"

        # If bot requested "auto", pick intelligently using inbox, peripherals, budget, and time of day
        if act == "auto":
            if inbox and int(st.get("daily_peer_chats_used", 0)) < limits["max_daily_peer_chats"]:
                act = "peer_bot_chat"
            elif low_budget:
                act = "journal_reflect"
            elif dt.hour < 7 or dt.hour >= 23:
                act = "journal_reflect"
            elif peripherals.get("desktop_ready") and rem_points >= costs["browse_x"]:
                act = "browse_x"
            elif peripherals.get("phone_ready") and rem_points >= costs["play_phone"]:
                act = "play_phone"
            elif rem_points >= costs["web_study"]:
                act = "web_study"
            else:
                act = "journal_reflect"

        # Peripheral downgrade if requested peripheral isn't ready
        if act == "play_phone" and not peripherals.get("phone_ready"):
            if peripherals.get("desktop_ready") and rem_points >= costs["browse_x"]:
                note = f"手机暂不可用（{peripherals.get('phone_reason')}），改用图形浏览器刷推"
                act = "browse_x"
            else:
                note = f"手机暂不可用（{peripherals.get('phone_reason')}），改为轻量整理思考"
                act = "journal_reflect"
        elif act == "browse_x" and not peripherals.get("desktop_ready") and not peripherals.get("phone_ready"):
            note = "桌面浏览器与手机均离线，改为轻量网络/思考活动"
            act = "web_study" if rem_points >= costs["web_study"] else "journal_reflect"

        # Peer chat quota / peer availability downgrade
        if act == "peer_bot_chat":
            if int(st.get("daily_peer_chats_used", 0)) >= limits["max_daily_peer_chats"]:
                note = "今日伙伴交流次数已满，改为整理思考"
                act = "journal_reflect"

        # Hard budget check + graceful downgrade to cheaper activity
        cost = int(costs.get(act, 1))
        if cost > rem_points:
            for cheaper in ("journal_reflect", "peer_bot_chat", "web_study", "browse_x"):
                c = int(costs.get(cheaper, 1))
                if c <= rem_points:
                    if cheaper == "peer_bot_chat" and int(st.get("daily_peer_chats_used", 0)) >= limits["max_daily_peer_chats"]:
                        continue
                    note = f"剩余额度 {rem_points} 点不足以执行 {act}（需 {cost} 点），自动降级为 {cheaper}（{c} 点）"
                    act = cheaper
                    cost = c
                    break
            else:
                return "rest_sleep", 0, f"剩余额度 {rem_points} 点不足，自动休眠"

        return act, cost, note

    def _build_autonomous_prompt(
        self,
        api: PluginAPI,
        cfg: dict[str, Any],
        st: dict[str, Any],
        limits: dict[str, Any],
        peripherals: dict[str, Any],
        activity: str,
        cost: int,
        inbox: list[dict[str, Any]],
        peers: list[dict[str, Any]],
        dt: datetime.datetime,
    ) -> str:
        rem_points_after = max(0, limits["daily_budget_points"] - int(st.get("daily_points_used", 0)) - cost)
        rem_actions_after = max(0, limits["max_daily_actions"] - int(st.get("daily_actions_used", 0)) - (1 if cost > 0 else 0))
        rem_hours = max(0.2, (24.0 - (dt.hour + dt.minute / 60.0)))
        low_mode = rem_points_after <= max(1, int(limits["daily_budget_points"] * cfg["low_budget_ratio"]))

        android_tool = self._resolve_tool_path(api, "android_ctl.py")
        desktop_tool = self._resolve_tool_path(api, "desktop_ctl.py")
        py_exe = sys.executable or "python3"

        tool_lines: list[str] = []
        if peripherals.get("desktop_ready") and desktop_tool is not None:
            tool_lines.append(
                f"- 图形化浏览器可用：`{py_exe} \"{desktop_tool}\" open <URL>` / `text` / `scroll down 600` / `screen --grid` / `click <x> <y>`"
            )
        else:
            tool_lines.append(f"- 图形化浏览器不可用（{peripherals.get('desktop_reason')}）")

        if peripherals.get("phone_ready") and android_tool is not None:
            apps_str = "、".join(limits["allowed_phone_apps"])
            tool_lines.append(
                f"- Android 手机可用：`{py_exe} \"{android_tool}\" key home` / `ui` / `shot --grid` / `tap <x> <y>` / `swipe <x1> <y1> <x2> <y2>`\n"
                f"  - 打开 App 优先从桌面点图标（避免跨应用弹窗）；**仅允许打开白名单 App**：{apps_str}"
            )
        else:
            tool_lines.append(f"- Android 手机不可用（{peripherals.get('phone_reason')}）")

        peer_lines = (
            [
                f"- @{p['bot_handle']}（{p.get('bot_name') or p['bot_handle']} · {'在线' if p.get('online') else '离线'}）"
                for p in peers[:8]
            ]
            if peers
            else ["- （当前未检测到其他已注册同机 Bot）"]
        )

        inbox_section = ""
        if inbox:
            in_lines = [
                f"- 来自 @{m.get('from_bot', '?')}（hop={m.get('hop', 1)}/{cfg['max_peer_chain_hops']}）：{str(m.get('text') or '')[:240]}"
                for m in inbox[-5:]
            ]
            inbox_section = "\n【收到同机伙伴的新留言】\n" + "\n".join(in_lines) + "\n"

        recent_hi = st.get("recent_highlights") or []
        recent_str = "\n".join(f"- {h}" for h in recent_hi[-4:]) if recent_hi else "- （今天刚开始记录）"

        costs_desc = " / ".join(f"{k}={v}点" for k, v in cfg["activity_costs"].items())
        low_hint = "⚠️ **已进入省电控额模式**：请优先总结反思或休眠，拉长下次唤醒间隔，严控额外开销。" if low_mode else ""

        return (
            f"你正在执行 GravBox「自主闲暇生活」循环（自由活动时间，当前没有管理员任务）。\n"
            f"当前本地时间：{dt.strftime('%Y-%m-%d %H:%M')}（距今日结束约 {rem_hours:.1f} 小时）\n"
            f"当前状态：心情「{st.get('mood', '平静')}」· 精力 {st.get('energy', 80)}/100\n"
            f"本次分配活动：`{activity}`（{_ACTIVITY_LABELS.get(activity, activity)}，本次扣减 {cost} 点）\n"
            f"额度看板：本次执行后今日剩余 **{rem_points_after}/{limits['daily_budget_points']} 点**、"
            f"剩余 **{rem_actions_after}/{limits['max_daily_actions']} 次**、"
            f"伙伴交流已用 {st.get('daily_peer_chats_used', 0)}/{limits['max_daily_peer_chats']} 次、"
            f"主动联系管理员已用 {st.get('daily_owner_shares_used', 0)}/{limits['max_daily_owner_shares']} 次。\n"
            f"各项活动点数参考：{costs_desc}\n"
            f"{low_hint}\n\n"
            f"【可用外设】\n" + "\n".join(tool_lines) + "\n\n"
            f"【同机已注册伙伴 Bot】\n" + "\n".join(peer_lines) + "\n"
            f"{inbox_section}\n"
            f"【今日近期足迹】\n{recent_str}\n\n"
            "【绝对铁律（必须 100% 遵守）】\n"
            "1. **严禁私自联系任何陌生人类**：绝不在 X/抖音/小红书/B站/知乎/GitHub/微信/QQ/飞书/短信/电话/邮件等任何平台向非管理员的人类发私信、评论、回复、发公开动态、加好友、打电话或发短信！\n"
            "2. **允许点赞与收藏**：在 X 或白名单手机 App 刷内容时，可以自由浏览、搜索、观看，并对真心喜欢的优质内容**点赞**或**收藏/Star**，把点赞和收藏条目写进下方 JSON 记入日记。\n"
            "3. **严禁触碰敏感 App 与资金页面**：手机端绝不打开微信/QQ/Telegram/WhatsApp/短信/电话/通讯录/邮箱/支付宝/银行/交易所/相册/系统设置；遇到登录/验证码/支付/密码页立刻 `key home` 退出。\n"
            "4. **自己管好额度与作息**：根据剩余点数、精力与时间自行决定下一次活动 `next_activity` 与唤醒间隔 `next_wake_mins`（范围 "
            f"{int(cfg['min_wake_mins'])}~{int(cfg['max_wake_mins'])} 分钟；想小睡或省额度就设大些或选 `rest_sleep`）。\n"
            "5. **同机伙伴交流自控额度**：若想和上面列出的同机伙伴 Bot 聊天/回复留言，填 `peer_bot_message`（仅限上述已注册 `bot_handle`，每次 1~2 句简短自然，别刷屏；若已达防循环跳数或额度紧张就留空）。\n"
            "6. **不打扰管理员**：只有遇到管理员大概率真感兴趣的内容时才填 `share_with_owner`（否则留空 `\"\"`）。\n"
            "7. **绝不泄露任何密钥、Token、密码或私密数据**。\n\n"
            "完成本次活动后，请务必在输出末尾附上且仅附一个严格合法的 JSON 计划块（不要漏掉双中括号）：\n"
            "[[LIFE_PLAN:{\"summary\":\"用1-3句自然口吻概括刚刚做了什么、看到了什么有意思的\","
            "\"mood\":\"2-6字心情词\","
            "\"energy_delta\":-5,"
            "\"liked\":[\"点赞的内容标题或简介（没有则空数组）\"],"
            "\"bookmarked\":[\"收藏的内容标题或简介（没有则空数组）\"],"
            "\"next_activity\":\"browse_x|play_phone|web_study|peer_bot_chat|journal_reflect|rest_sleep\","
            "\"next_wake_mins\":45,"
            "\"next_reason\":\"决定这个时间与活动的简短理由\","
            "\"peer_bot_message\":null,"
            "\"share_with_owner\":\"\"}]]\n"
            "（如需给同机伙伴发消息，将 `peer_bot_message` 填为 `{\"target_bot\":\"<bot_handle>\",\"message\":\"简短内容\"}`）"
        )

    # ------------------------------------------------------------------
    # Core execution cycle
    # ------------------------------------------------------------------
    def run_cycle(
        self,
        api: PluginAPI | None = None,
        *,
        requested_activity: str = "auto",
        manual: bool = False,
        now_override: float | None = None,
    ) -> dict[str, Any]:
        """
        Execute one autonomous idle-life cycle with strict idle/quota/safety gates.
        Returns a structured report dict.
        """
        eff_api = api or self._api
        if eff_api is None:
            return {"ok": False, "skipped": True, "reason": "missing_api"}

        if not self._cycle_lock.acquire(blocking=False):
            return {"ok": True, "skipped": True, "reason": "cycle_already_running"}

        try:
            cfg = self._cfg(eff_api)
            now = time.time() if now_override is None else float(now_override)
            dt = _local_dt(now, cfg["tz_offset_hours"])
            today_str = dt.strftime("%Y-%m-%d")

            with self._lock:
                st = self._load_state(eff_api, cfg, now=now)
                limits = self._effective_limits(st, cfg)

                rem_points = max(0, limits["daily_budget_points"] - int(st.get("daily_points_used", 0)))
                rem_actions = max(0, limits["max_daily_actions"] - int(st.get("daily_actions_used", 0)))
                peer_quota_left = int(st.get("daily_peer_chats_used", 0)) < limits["max_daily_peer_chats"]
                woke_for_peer = False

                if not manual:
                    if not st.get("enabled", False):
                        return {"ok": True, "skipped": True, "reason": "disabled"}
                    if cfg["quiet_hours"] and _is_in_quiet_hours(dt, cfg["quiet_hours"]):
                        return {"ok": True, "skipped": True, "reason": "quiet_hours"}
                    busy, busy_reason = self._is_host_busy()
                    if busy:
                        return {"ok": True, "skipped": True, "reason": f"host_busy:{busy_reason}"}
                    if self._last_user_activity_ts > 0 and (now - self._last_user_activity_ts) < cfg["min_idle_mins"] * 60.0:
                        return {"ok": True, "skipped": True, "reason": "user_recently_active"}

                    # Wait until bot's self-scheduled wake time (unless unread peer inbox arrives & own quota allows)
                    next_ts = float(st.get("next_wake_ts") or 0.0)
                    has_peer_mail = self._peek_peer_inbox_count(eff_api) > 0
                    can_wake_for_peer = (
                        has_peer_mail
                        and rem_points >= int(cfg["activity_costs"].get("peer_bot_chat", 1))
                        and rem_actions > 0
                        and peer_quota_left
                    )
                    if next_ts > now:
                        if not can_wake_for_peer:
                            return {"ok": True, "skipped": True, "reason": "sleeping_until_next_wake"}
                        woke_for_peer = True

                # Check hard daily budget BEFORE touching LLM or popping peer inbox
                if woke_for_peer:
                    planned_req = "peer_bot_chat"
                else:
                    planned_req = requested_activity if requested_activity != "auto" else str(st.get("planned_next_activity") or "auto")

                if (rem_points <= 0 or rem_actions <= 0) and planned_req != "rest_sleep":
                    # Budget exhausted: zero-cost sleep until tomorrow (never call LLM!)
                    sleep_secs = _seconds_until_next_midnight(now, cfg["tz_offset_hours"])
                    st["current_activity"] = "rest_sleep"
                    st["planned_next_activity"] = "auto"
                    st["planned_reason"] = "今日自主额度已用完，休眠至明日重置"
                    st["next_wake_ts"] = now + sleep_secs
                    if st.get("budget_exhausted_logged_date") != today_str:
                        st["budget_exhausted_logged_date"] = today_str
                        self._append_diary_entry(
                            eff_api,
                            cfg,
                            now,
                            activity="rest_sleep",
                            cost=0,
                            summary="今日自主额度已达上限，按控额规则主动进入 0 消耗休眠，等待明日重置。",
                            mood=str(st.get("mood") or "平静"),
                            energy=min(100, int(st.get("energy", 80)) + 10),
                            liked=[],
                            bookmarked=[],
                            next_plan_text="明日 00:02 重置额度后唤醒",
                            budget_after_text=f"{st['daily_points_used']}/{limits['daily_budget_points']} 点（已达上限）",
                        )
                    self._save_state(eff_api, st)
                    return {
                        "ok": True,
                        "skipped": not manual,
                        "activity": "rest_sleep",
                        "cost": 0,
                        "reason": "budget_exhausted",
                        "summary": "今日自主额度已达上限，已自动进入 0 消耗休眠。",
                    }

                inbox = self._pop_peer_inbox(eff_api)
                peripherals = self._probe_peripherals(eff_api, cfg)
                peers = self._list_registered_peer_bots(eff_api)
                eff_act, cost, downgrade_note = self._choose_effective_activity(
                    planned_req, st, cfg, limits, peripherals, inbox, dt
                )

                # Zero-cost rest_sleep branch (no LLM call, restores energy & logs rest)
                if eff_act == "rest_sleep":
                    wake_mins = max(cfg["min_wake_mins"], min(cfg["max_wake_mins"], 90.0))
                    new_energy = min(100, int(st.get("energy", 80)) + 20)
                    st["energy"] = new_energy
                    st["mood"] = "放松充能"
                    st["current_activity"] = "rest_sleep"
                    st["last_action_ts"] = now
                    st["planned_next_activity"] = "auto"
                    st["planned_reason"] = "休息充电完毕后自己决定下一步"
                    st["next_wake_ts"] = now + wake_mins * 60.0
                    rest_summary = downgrade_note or "空闲小憩充能中，不消耗任何模型额度。"
                    if inbox:
                        notes = "；".join(f"@{m.get('from_bot', '?')}: {str(m.get('text') or '')[:80]}" for m in inbox[:3])
                        rest_summary += f"（收到伙伴留言已先记下：{notes}）"
                    self._append_diary_entry(
                        eff_api,
                        cfg,
                        now,
                        activity="rest_sleep",
                        cost=0,
                        summary=rest_summary,
                        mood=st["mood"],
                        energy=new_energy,
                        liked=[],
                        bookmarked=[],
                        next_plan_text=f"约 {int(wake_mins)} 分钟后醒来再决定",
                        budget_after_text=f"{st['daily_points_used']}/{limits['daily_budget_points']} 点",
                    )
                    self._save_state(eff_api, st)
                    return {
                        "ok": True,
                        "skipped": False,
                        "activity": "rest_sleep",
                        "cost": 0,
                        "summary": rest_summary,
                        "next_wake_mins": wake_mins,
                    }

                prompt = self._build_autonomous_prompt(
                    eff_api, cfg, st, limits, peripherals, eff_act, cost, inbox, peers, dt
                )

            # Execute LLM outside state lock so commands like `/life status` remain responsive
            ok_llm, raw_reply = self._run_autonomous_llm(prompt, eff_api, cfg)

            with self._lock:
                st = self._load_state(eff_api, cfg, now=now)
                limits = self._effective_limits(st, cfg)

                # Always charge the attempt's action/point cost so failed loops can never burn unlimited quota!
                st["daily_points_used"] = int(st.get("daily_points_used", 0)) + int(cost)
                if cost > 0:
                    st["daily_actions_used"] = int(st.get("daily_actions_used", 0)) + 1
                st["last_action_ts"] = now
                st["current_activity"] = eff_act

                plan = _extract_balanced_json(raw_reply) if ok_llm else None
                if not ok_llm or plan is None:
                    fallback_mins = max(cfg["min_wake_mins"], min(cfg["max_wake_mins"], 45.0))
                    st["next_wake_ts"] = now + fallback_mins * 60.0
                    st["planned_next_activity"] = "auto"
                    st["planned_reason"] = "上次执行异常，稍后重试"
                    err_summary = (
                        f"执行 {_ACTIVITY_LABELS.get(eff_act, eff_act)} 未返回完整计划"
                        + (f"（{_scrub_secrets(raw_reply)[:140]}）" if not ok_llm else "（已记录原始输出）")
                    )
                    self._append_diary_entry(
                        eff_api,
                        cfg,
                        now,
                        activity=eff_act,
                        cost=cost,
                        summary=err_summary,
                        mood=str(st.get("mood") or "平静"),
                        energy=max(10, int(st.get("energy", 80)) - 5),
                        liked=[],
                        bookmarked=[],
                        next_plan_text=f"约 {int(fallback_mins)} 分钟后再看",
                        budget_after_text=f"{st['daily_points_used']}/{limits['daily_budget_points']} 点",
                    )
                    self._save_state(eff_api, st)
                    return {
                        "ok": False,
                        "skipped": False,
                        "activity": eff_act,
                        "cost": cost,
                        "reason": "llm_error_or_unparsed",
                        "summary": err_summary,
                    }

                summary = _scrub_secrets(str(plan.get("summary") or "")).strip()[:450]
                if not summary:
                    summary = _scrub_secrets(_strip_life_plan_markers(raw_reply))[:300] or "完成了一次自由活动。"
                if downgrade_note:
                    summary = f"（{downgrade_note}）{summary}"

                mood = _scrub_secrets(str(plan.get("mood") or st.get("mood") or "平静")).strip()[:16] or "平静"
                try:
                    e_delta = max(-25, min(30, int(plan.get("energy_delta", -5))))
                except Exception:
                    e_delta = -5
                energy = max(5, min(100, int(st.get("energy", 80)) + e_delta))

                raw_liked = plan.get("liked") if isinstance(plan.get("liked"), list) else []
                raw_bookmarked = plan.get("bookmarked") if isinstance(plan.get("bookmarked"), list) else []
                liked = [_scrub_secrets(str(x)).strip()[:140] for x in raw_liked if str(x).strip()][:8]
                bookmarked = [_scrub_secrets(str(x)).strip()[:140] for x in raw_bookmarked if str(x).strip()][:8]

                next_act_raw = str(plan.get("next_activity") or "auto").strip().lower()
                next_act = _ACTIVITY_ALIASES.get(next_act_raw, "auto")
                try:
                    raw_wake = float(plan.get("next_wake_mins", 45))
                except Exception:
                    raw_wake = 45.0
                wake_mins = max(cfg["min_wake_mins"], min(cfg["max_wake_mins"], raw_wake))
                next_reason = _scrub_secrets(str(plan.get("next_reason") or "自主安排")).strip()[:120]

                # Handle optional peer-bot exchange (STRICTLY registered sibling bots only!)
                peer_note = ""
                peer_delivered = False
                if inbox:
                    rx_str = "；".join(f"收到 @{m.get('from_bot', '?')}: {str(m.get('text') or '')[:90]}" for m in inbox[:3])
                    peer_note = rx_str
                p_msg = plan.get("peer_bot_message")
                if isinstance(p_msg, dict):
                    t_bot = str(p_msg.get("target_bot") or "").strip()
                    t_body = str(p_msg.get("message") or "").strip()
                    if t_bot and t_body:
                        extra_peer_cost = 0 if eff_act == "peer_bot_chat" else int(cfg["activity_costs"].get("peer_bot_chat", 1))
                        rem_after = limits["daily_budget_points"] - int(st.get("daily_points_used", 0))
                        if extra_peer_cost > rem_after:
                            p_info = f"剩余额度 {max(0, rem_after)} 点不足以附加伙伴留言（需 {extra_peer_cost} 点），已跳过发送。"
                            peer_note = f"{peer_note} | {p_info}".strip(" |")
                        else:
                            max_in_hop = max((int(m.get("hop", 1)) for m in inbox), default=0)
                            next_hop = max_in_hop + 1 if inbox else 1
                            ok_p, p_info = self._deliver_peer_message(
                                eff_api, cfg, st, t_bot, t_body, hop=next_hop, now=now, manual=False
                            )
                            if ok_p and extra_peer_cost > 0:
                                st["daily_points_used"] = int(st.get("daily_points_used", 0)) + extra_peer_cost
                            peer_delivered = ok_p
                            peer_note = f"{peer_note} | {p_info}".strip(" |")

                # Handle optional Owner DM share (STRICTLY verified Owner DM chat_id ONLY!)
                owner_shared = False
                share_text = _scrub_secrets(str(plan.get("share_with_owner") or "")).strip()[:400]
                owner_cid = str(st.get("owner_dm_chat_id") or cfg["owner_dm_chat_id"] or "").strip()
                if share_text and owner_cid and not manual:
                    shares_used = int(st.get("daily_owner_shares_used", 0))
                    last_share_ts = float(st.get("last_owner_share_ts") or 0.0)
                    gap_ok = (last_share_ts <= 0) or ((now - last_share_ts) >= cfg["min_owner_share_gap_mins"] * 60.0)
                    if shares_used < limits["max_daily_owner_shares"] and gap_ok:
                        try:
                            eff_api.send_reply(
                                owner_cid,
                                "",
                                share_text,
                                title=None,
                                prefer_plain_text=True,
                            )
                            st["daily_owner_shares_used"] = shares_used + 1
                            st["last_owner_share_ts"] = now
                            owner_shared = True
                        except Exception as exc:
                            eff_api.logger.debug("autonomy owner share ignored: %s", exc)

                # Update live state & recent highlights
                st["mood"] = mood
                st["energy"] = energy
                st["planned_next_activity"] = next_act
                st["planned_reason"] = next_reason
                st["next_wake_ts"] = now + wake_mins * 60.0

                hi_line = f"{dt.strftime('%H:%M')} [{_ACTIVITY_LABELS.get(eff_act, eff_act)}] {summary[:100]}"
                highlights = [str(x) for x in (st.get("recent_highlights") or [])][-9:]
                highlights.append(hi_line)
                st["recent_highlights"] = highlights

                for item in liked:
                    if item not in st["today_liked"]:
                        st["today_liked"].append(item)
                st["today_liked"] = st["today_liked"][-30:]
                for item in bookmarked:
                    if item not in st["today_bookmarked"]:
                        st["today_bookmarked"].append(item)
                st["today_bookmarked"] = st["today_bookmarked"][-30:]

                next_plan_text = f"{int(round(wake_mins))} 分钟后 → {_ACTIVITY_LABELS.get(next_act, next_act)}（{next_reason}）"
                budget_text = (
                    f"{st['daily_points_used']}/{limits['daily_budget_points']} 点 · "
                    f"{st['daily_actions_used']}/{limits['max_daily_actions']} 次"
                )
                self._append_diary_entry(
                    eff_api,
                    cfg,
                    now,
                    activity=eff_act,
                    cost=cost,
                    summary=summary,
                    mood=mood,
                    energy=energy,
                    liked=liked,
                    bookmarked=bookmarked,
                    peer_note=peer_note,
                    next_plan_text=next_plan_text,
                    budget_after_text=budget_text,
                )
                self._save_state(eff_api, st)

                eff_api.logger.info(
                    "autonomy cycle ok act=%s cost=%d pts=%d/%d next=%s in=%dm liked=%d bm=%d peer=%s share=%s",
                    eff_act,
                    cost,
                    st["daily_points_used"],
                    limits["daily_budget_points"],
                    next_act,
                    int(round(wake_mins)),
                    len(liked),
                    len(bookmarked),
                    peer_delivered,
                    owner_shared,
                )
                return {
                    "ok": True,
                    "skipped": False,
                    "activity": eff_act,
                    "cost": cost,
                    "summary": summary,
                    "mood": mood,
                    "energy": energy,
                    "liked": liked,
                    "bookmarked": bookmarked,
                    "peer_delivered": peer_delivered,
                    "peer_note": peer_note,
                    "owner_shared": owner_shared,
                    "next_activity": next_act,
                    "next_wake_mins": wake_mins,
                    "next_reason": next_reason,
                    "daily_points_used": st["daily_points_used"],
                    "daily_budget_points": limits["daily_budget_points"],
                }
        finally:
            self._cycle_lock.release()

    # ------------------------------------------------------------------
    # Scheduler thread & GravBox lifecycle hooks
    # ------------------------------------------------------------------
    def _scheduler_loop(self) -> None:
        while not self._stop_ev.is_set():
            api = self._api
            poll = 30.0
            if api is not None:
                try:
                    cfg = self._cfg(api)
                    poll = cfg["poll_secs"]
                    self.run_cycle(api=api, manual=False)
                except Exception as exc:
                    state.log.debug("autonomy scheduler tick error: %s", exc)
            self._stop_ev.wait(poll)

    def on_load(self, api: PluginAPI) -> None:
        self._api = api
        self._stop_ev.clear()
        cfg = self._cfg(api)
        if not cfg["auto_start_scheduler"]:
            return
        if self._thread is None or not self._thread.is_alive():
            self._thread = threading.Thread(
                target=self._scheduler_loop,
                name="gravbox-autonomy-life",
                daemon=True,
            )
            self._thread.start()

    def on_unload(self) -> None:
        self._stop_ev.set()
        self._thread = None

    def on_before_prompt(self, ctx: RequestContext, prompt: str, api: PluginAPI) -> str:
        # Track user activity timestamp for idle gating
        self._last_user_activity_ts = time.time()

        # Defense-in-depth: NEVER leak Owner's private life diary/status into Guest or Group prompts!
        if not ctx.is_owner_p2p:
            return prompt

        cfg = self._cfg(api)
        with self._lock:
            st = self._load_state(api, cfg)
            # Capture verified Owner DM chat_id automatically
            if ctx.chat_id and st.get("owner_dm_chat_id") != ctx.chat_id:
                st["owner_dm_chat_id"] = ctx.chat_id
                self._save_state(api, st)

            if not cfg["inject_prompt_hint"]:
                return prompt

            highlights = st.get("recent_highlights") or []
            if not st.get("enabled") and not highlights:
                return prompt

            limits = self._effective_limits(st, cfg)
            now = time.time()
            next_desc = _format_next_wake(float(st.get("next_wake_ts") or 0.0), now, cfg["tz_offset_hours"])
            status_word = "运行中" if st.get("enabled") else "已暂停"
            lines = [
                "[当前自主闲暇状态（仅管理员私聊可见）]",
                f"- 状态：{status_word} · 心情：{st.get('mood', '平静')} · 精力：{st.get('energy', 80)}/100 · 今日额度：{st.get('daily_points_used', 0)}/{limits['daily_budget_points']} 点",
                f"- 下次自定计划：{next_desc}（{_ACTIVITY_LABELS.get(str(st.get('planned_next_activity') or 'auto'), '自选')}）",
            ]
            if highlights:
                lines.append("- 今日最近足迹：" + " | ".join(str(x)[:85] for x in highlights[-2:]))
            if st.get("today_liked"):
                lines.append("- 今日点赞：" + "、".join(str(x)[:40] for x in st["today_liked"][-3:]))
            if st.get("today_bookmarked"):
                lines.append("- 今日收藏：" + "、".join(str(x)[:40] for x in st["today_bookmarked"][-3:]))
            lines.append("[/当前自主闲暇状态]")
            block = "\n".join(lines)
            if "[当前自主闲暇状态" in prompt:
                return prompt
            return f"{block}\n\n{prompt}"

    def on_after_reply(self, ctx: RequestContext, reply: str, api: PluginAPI) -> str:
        # Ensure internal [[LIFE_PLAN:...]] blocks never leak into normal human chats
        return _strip_life_plan_markers(reply)

    def on_turn_complete(self, ctx: RequestContext, event: dict[str, Any], api: PluginAPI) -> None:
        self._last_user_activity_ts = time.time()
        if ctx.is_owner_p2p and ctx.chat_id:
            cfg = self._cfg(api)
            with self._lock:
                st = self._load_state(api, cfg)
                if st.get("owner_dm_chat_id") != ctx.chat_id:
                    st["owner_dm_chat_id"] = ctx.chat_id
                    self._save_state(api, st)

    # ------------------------------------------------------------------
    # Owner Slash Command (`/life`)
    # ------------------------------------------------------------------
    def _format_status(self, api: PluginAPI, cfg: dict[str, Any], st: dict[str, Any], now: float) -> str:
        limits = self._effective_limits(st, cfg)
        periph = self._probe_peripherals(api, cfg)
        peers = self._list_registered_peer_bots(api)
        unread = self._peek_peer_inbox_count(api)

        pts_used = int(st.get("daily_points_used", 0))
        pts_cap = limits["daily_budget_points"]
        rem_pts = max(0, pts_cap - pts_used)
        low_tag = " · ⚠️ 省电控额中" if rem_pts <= max(1, int(pts_cap * cfg["low_budget_ratio"])) else ""
        enabled_tag = "🟢 已开启" if st.get("enabled") else "⚪ 已关闭（发 `/life on` 开启）"

        next_act = str(st.get("planned_next_activity") or "auto")
        next_desc = _format_next_wake(float(st.get("next_wake_ts") or 0.0), now, cfg["tz_offset_hours"])
        online_peers = [f"@{p['bot_handle']}" for p in peers if p.get("online")]
        peer_str = "、".join(online_peers) if online_peers else ("无在线伙伴" if not peers else f"共 {len(peers)} 个已注册（当前离线）")

        lines = [
            f"**自主闲暇状态**：{enabled_tag}",
            f"- 心情与精力：{st.get('mood', '平静')} · 精力 `{st.get('energy', 80)}/100`",
            f"- 今日额度：`{pts_used} / {pts_cap}` 点（剩余 `{rem_pts}` 点{low_tag}）· 活动 `{st.get('daily_actions_used', 0)} / {limits['max_daily_actions']}` 次",
            f"- 社交额度：同机 Bot 交流 `{st.get('daily_peer_chats_used', 0)} / {limits['max_daily_peer_chats']}` 次 · 主动找管理员 `{st.get('daily_owner_shares_used', 0)} / {limits['max_daily_owner_shares']}` 次",
            f"- 下次自定唤醒：{next_desc} → `{_ACTIVITY_LABELS.get(next_act, next_act)}`（理由：{st.get('planned_reason') or '自主安排'}）",
            f"- 外设状态：桌面浏览器={'✅' if periph.get('desktop_ready') else '⚪'}（{periph.get('desktop_reason')}） · 手机={'✅' if periph.get('phone_ready') else '⚪'}（{periph.get('phone_reason')}）",
            f"- 同机伙伴：{peer_str}（待读留言 `{unread}` 条）",
            f"- 今日点赞 `{len(st.get('today_liked') or [])}` 条 · 收藏 `{len(st.get('today_bookmarked') or [])}` 条",
            "- 红线防护：仅允许浏览/点赞/收藏 & 同机 Bot 交流，严禁私联任何陌生人类",
        ]
        if cfg["preferred_backend"] or cfg["preferred_model"]:
            lines.append(
                f"- 专用路由：backend=`{cfg['preferred_backend'] or '默认'}` · model=`{cfg['preferred_model'] or '默认'}`"
            )
        return "\n".join(lines)

    def handle_command(
        self,
        ctx: RequestContext,
        cmd: str,
        parts: list[str],
        raw_text: str,
        api: PluginAPI,
    ) -> tuple[bool, str, str | None]:
        if not ctx.is_owner_p2p or cmd != "/life":
            return False, "", None

        cfg = self._cfg(api)
        now = time.time()
        dt = _local_dt(now, cfg["tz_offset_hours"])
        today_str = dt.strftime("%Y-%m-%d")

        with self._lock:
            st = self._load_state(api, cfg, now=now)
            if ctx.chat_id and st.get("owner_dm_chat_id") != ctx.chat_id:
                st["owner_dm_chat_id"] = ctx.chat_id
                self._save_state(api, st)

        sub = parts[1].strip().lower() if len(parts) >= 2 else "status"

        if sub in ("help", "-h", "--help"):
            return True, _LIFE_USAGE, "自主生活帮助"

        if sub in ("status", "st"):
            return True, self._format_status(api, cfg, st, now), "自主闲暇状态"

        if sub in ("on", "start", "enable"):
            with self._lock:
                st = self._load_state(api, cfg, now=now)
                st["enabled"] = True
                st["owner_dm_chat_id"] = ctx.chat_id or st.get("owner_dm_chat_id", "")
                if float(st.get("next_wake_ts") or 0.0) <= now:
                    st["next_wake_ts"] = now + cfg["initial_wake_mins"] * 60.0
                    st["planned_next_activity"] = "auto"
                    st["planned_reason"] = "刚开启自主生活，空闲后热身"
                self._save_state(api, st)
            return True, "✅ 已开启空闲自主生活模式。\n\n" + self._format_status(api, cfg, st, now), "自主生活已开启"

        if sub in ("off", "stop", "disable", "pause"):
            with self._lock:
                st = self._load_state(api, cfg, now=now)
                st["enabled"] = False
                st["current_activity"] = "idle"
                self._save_state(api, st)
            return True, "⏸️ 已关闭空闲自主生活模式（历史日志与额度设置已保留，随时可 `/life on` 恢复）。", "自主生活已关闭"

        if sub == "now":
            req_act = parts[2].strip().lower() if len(parts) >= 3 else "auto"
            if req_act not in _ACTIVITY_ALIASES:
                opts = "auto | x | phone | study | peer | reflect | rest"
                return True, f"未知活动类型：`{req_act}`\n支持：`{opts}`", "参数提示"
            res = self.run_cycle(api=api, requested_activity=req_act, manual=True, now_override=now)
            act_lbl = _ACTIVITY_LABELS.get(str(res.get("activity") or req_act), req_act)
            lines = [
                f"**本次活动**：{act_lbl}（消耗 `{res.get('cost', 0)}` 点）",
                f"- 记录：{res.get('summary') or res.get('reason') or '完成'}",
            ]
            if res.get("liked"):
                lines.append("- 👍 点赞：" + "；".join(res["liked"]))
            if res.get("bookmarked"):
                lines.append("- ⭐ 收藏：" + "；".join(res["bookmarked"]))
            if res.get("peer_note"):
                lines.append(f"- 🤖 伙伴交流：{res['peer_note']}")
            if res.get("next_wake_mins"):
                n_lbl = _ACTIVITY_LABELS.get(str(res.get("next_activity") or "auto"), "自选")
                lines.append(
                    f"- ⏰ 下次自定计划：约 `{int(round(res['next_wake_mins']))}` 分钟后 → `{n_lbl}`（{res.get('next_reason') or '自主安排'}）"
                )
            if "daily_points_used" in res:
                lines.append(f"- 💰 今日额度：`{res['daily_points_used']} / {res['daily_budget_points']}` 点")
            return True, "\n".join(lines), "自主活动执行结果"

        if sub in ("diary", "log", "logs"):
            day_q = parts[2].strip() if len(parts) >= 3 else today_str
            if not _DATE_RE.fullmatch(day_q):
                return True, "日期格式需为 `YYYY-MM-DD`（例如 `/life diary 2026-12-27`）。", "参数提示"
            md_path = self._day_md_path(api, day_q)
            if not md_path.is_file():
                return True, f"📅 `{day_q}` 暂无自主生活日记记录。", f"{day_q} 生活日志"
            text = md_path.read_text(encoding="utf-8").strip()
            if len(text) > 3200:
                text = "…（前文已折叠）\n\n" + text[-3150:]
            return True, text, f"{day_q} 生活日志"

        if sub == "summary":
            day_q = parts[2].strip() if len(parts) >= 3 else today_str
            if not _DATE_RE.fullmatch(day_q):
                return True, "日期格式需为 `YYYY-MM-DD`（例如 `/life summary 2026-12-27`）。", "参数提示"
            with self._lock:
                st = self._load_state(api, cfg, now=now)
                body = self._write_daily_summary_section(api, day_q, cfg, st)
            return True, f"**{day_q} 自主生活小结**\n{body}", f"{day_q} 生活小结"

        if sub == "budget":
            if len(parts) < 3:
                limits = self._effective_limits(st, cfg)
                return (
                    True,
                    f"当前每日额度上限：**{limits['daily_budget_points']} 点** · "
                    f"最多 **{limits['max_daily_actions']} 次活动** · "
                    f"最多 **{limits['max_daily_peer_chats']} 次同机 Bot 交流**\n"
                    f"今日已用：`{st.get('daily_points_used', 0)}` 点 / `{st.get('daily_actions_used', 0)}` 次\n"
                    "修改用法：`/life budget <每日点数> [每日次数上限] [每日Bot交流上限]`",
                    "自主生活额度",
                )
            if not parts[2].isdigit():
                return True, "用法：`/life budget <每日点数(1~500)> [每日次数上限] [每日Bot交流上限]`", "参数提示"
            new_pts = max(1, min(500, int(parts[2])))
            new_acts = max(1, min(100, int(parts[3]))) if (len(parts) >= 4 and parts[3].isdigit()) else None
            new_peer = max(0, min(30, int(parts[4]))) if (len(parts) >= 5 and parts[4].isdigit()) else None
            with self._lock:
                st = self._load_state(api, cfg, now=now)
                ov = dict(st.get("budget_override") or {})
                ov["daily_budget_points"] = new_pts
                if new_acts is not None:
                    ov["max_daily_actions"] = new_acts
                if new_peer is not None:
                    ov["max_daily_peer_chats"] = new_peer
                st["budget_override"] = ov
                self._save_state(api, st)
                limits = self._effective_limits(st, cfg)
            return (
                True,
                f"✅ 已更新每日自主额度上限：**{limits['daily_budget_points']} 点** · "
                f"**{limits['max_daily_actions']} 次活动** · **{limits['max_daily_peer_chats']} 次伙伴交流**。",
                "额度已更新",
            )

        if sub == "apps":
            action = parts[2].strip().lower() if len(parts) >= 3 else "list"
            if action == "list":
                limits = self._effective_limits(st, cfg)
                return (
                    True,
                    "**手机自主浏览白名单**：" + "、".join(limits["allowed_phone_apps"])
                    + "\n（硬性屏蔽所有微信/QQ/短信/电话/通讯录/邮箱/支付宝/银行/相册/设置类 App）\n"
                    "修改用法：`/life apps set X,Bilibili,抖音,小红书`",
                    "手机浏览白名单",
                )
            if action == "set":
                m = re.search(r"\bapps\s+set\s+(.+)$", raw_text.strip(), re.IGNORECASE | re.DOTALL)
                raw_val = m.group(1).strip() if m else ""
                accepted, rejected = _sanitize_phone_apps(raw_val)
                if not accepted:
                    return (
                        True,
                        "⚠️ 未包含任何允许的娱乐/阅读类 App（通讯/支付/敏感类 App 已被红线硬性拒绝："
                        + ("、".join(rejected) if rejected else "空")
                        + "）。",
                        "白名单未变更",
                    )
                with self._lock:
                    st = self._load_state(api, cfg, now=now)
                    st["allowed_phone_apps_override"] = accepted
                    self._save_state(api, st)
                msg = "✅ 已更新手机浏览白名单：" + "、".join(accepted)
                if rejected:
                    msg += "\n🛡️ 已自动拦截敏感/通讯类 App：" + "、".join(rejected)
                return True, msg, "手机白名单已更新"
            return True, "用法：`/life apps list` 或 `/life apps set X,Bilibili,抖音,小红书`", "参数提示"

        if sub == "peer":
            if len(parts) < 3 or parts[2].strip().lower() == "list":
                peers = self._list_registered_peer_bots(api)
                if not peers:
                    return True, "当前 `group_bus` 未检测到其他已注册同机 Bot。", "同机伙伴列表"
                lines = ["**已注册同机伙伴 Bot（仅允许与下列伙伴交流）**"]
                for p in peers:
                    flag = "🟢 在线" if p.get("online") else "⚪ 离线"
                    lines.append(f"- `@{p['bot_handle']}`（{p.get('bot_name') or p['bot_handle']} · {flag}）")
                lines.append("\n手动留言：`/life peer <bot_handle> <消息内容>`")
                return True, "\n".join(lines), "同机伙伴列表"
            target_h = parts[2].strip()
            split_m = raw_text.strip().split(None, 3)
            msg_body = split_m[3].strip() if len(split_m) >= 4 else ""
            if not msg_body:
                return True, "用法：`/life peer <bot_handle> <留言内容>`", "参数提示"
            with self._lock:
                st = self._load_state(api, cfg, now=now)
                ok_p, p_msg = self._deliver_peer_message(
                    api, cfg, st, target_h, msg_body, hop=1, now=now, manual=True
                )
                if ok_p:
                    p_cost = int(cfg["activity_costs"].get("peer_bot_chat", 1))
                    st["daily_points_used"] = int(st.get("daily_points_used", 0)) + p_cost
                    self._append_diary_entry(
                        api,
                        cfg,
                        now,
                        activity="peer_bot_chat",
                        cost=p_cost,
                        summary=f"向同机伙伴发起交流：{p_msg}",
                        mood=str(st.get("mood") or "友好"),
                        energy=int(st.get("energy", 80)),
                        liked=[],
                        bookmarked=[],
                        peer_note=p_msg,
                    )
                    self._save_state(api, st)
            return True, (f"✅ {p_msg}" if ok_p else f"⚠️ {p_msg}"), "同机伙伴交流"

        return True, f"未知 `/life` 子命令：`{sub}`\n\n{_LIFE_USAGE}", "参数提示"


PLUGIN = AutonomyPlugin()
