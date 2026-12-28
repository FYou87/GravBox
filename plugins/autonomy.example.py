"""
GravBox Autonomous Idle-Life Plugin (`/life`).

Simulates a living, self-governed agent during idle time when no user tasks or background jobs
are running — complete with an explicit 9-state Living State & Circadian Rhythm engine,
multi-bot peripheral trust & exclusive hardware lease arbitration, dual-channel X browsing
(headful browser + paired Android phone, bot self-decides), authentic unfiltered human voice
(`allow_profanity: true` by default), dual-layer quota control, a full daily Markdown & JSON
diary, and sibling-bot socializing via `group_bus`.

Enable it by:
  1. Copying this template into `<BASE_DIR>/plugins/autonomy.py` (or toggling it in Android App -> Plugins):
       cp plugins/autonomy.example.py plugins/autonomy.py
       sudo systemctl restart feishu-agy.service
  2. Turning it on from your Owner private chat:
       /life on

Core Design & Hard Guardrails:
  1. Explicit Living State & Circadian Rhythm Transition Engine (`/life rhythm`):
       - 9-state machine (`sleeping`, `waking_up`, `active_browsing`, `socializing`, `napping`,
         `reflecting`, `winding_down`, `low_power`, `busy_with_owner`) with validated transitions
         and 7 circadian phases (`deep_night` .. `late_night`).
       - Automatically transitions to `busy_with_owner` when Owner chats, flows naturally back
         after idle, nudges to `napping`/`sleeping` at low energy, and jumps to `low_power` when
         daily budget is exhausted.
  2. Self-Determined Timing & Dual-Layer Quota Control:
       - No rigid cron schedule. After every autonomous session, the bot decides its own next
         activity, next living state, and `next_wake_mins`, clamped by safe bounds.
       - Hard Python circuit breakers strictly enforce `daily_budget_points`, `max_daily_actions`,
         `max_daily_peer_chats`, and `max_daily_owner_shares`.
  3. Multi-Bot Peripheral Trust & Hardware Lease Arbitration (`/life trust`):
       - Integrates `gravbox.peripheral_trust`: untrusted (`internal_only`) bots have desktop &
         phone locked and auto-downgrade to internal activities (`web_study`, `journal_reflect`,
         `peer_bot_chat`).
       - Trusted bots acquire `"idle"`-priority leases for `"desktop"` / `"android"` before LLM
         execution and always release them in `finally`.
  4. Dual-Channel X Browsing & Likes/Bookmarks Allowed:
       - Reads `<BASE_DIR>/x_browse/state.json` (bot's dedicated X handle + browser/phone login
         status) and lets the bot choose browser (`desktop_ctl.py`) or phone (`android_ctl.py`)
         for `browse_x`, recording `x_channel` in `[[LIFE_PLAN:...]]`.
       - Likes (点赞) and bookmarks (收藏) are allowed and logged to the daily diary; stops
         immediately if logged out or CAPTCHA/2FA appears and reminds Owner to run `/x login`.
  5. Authentic Human Voice (`allow_profanity: true` default, `/life tone [raw|clean]`):
       - Encourages genuine, relaxed, human friend-style language (including casual profanity &
         slang) in diaries, peer chatter, and Owner updates — zero corporate AI speak.
  6. Daily Life Journal & Peer-Bot Socializing:
       - Persists `<BASE_DIR>/life_diary/YYYY-MM-DD.md` + `YYYY-MM-DD.json` + `state.json`
         including `life_state`, `state_transitions`, likes/bookmarks, peer exchanges, and
         automatic Daily Summary (`## 今日小结`).
       - Registered sibling bots exchange notes via `group_bus` KV with mutual quota & hop cap.
  7. IRONCLAD Stranger Isolation:
       - NEVER DMs, replies, comments, posts publicly, calls, texts, or emails ANY human stranger
         on any platform.
       - Code-enforced Android app blocklist rejects all messaging/payment/private apps.
       - Code-enforced Feishu outbound gate ONLY ever messages the verified Owner DM `chat_id`.

Optional `config.json` -> `plugins.config.autonomy`:
  {
    "enabled_by_default": false,
    "tz_offset_hours": 8,
    "allow_profanity": true,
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
      "browse_tieba": 1,
      "web_study": 2,
      "browse_x": 2,
      "play_phone": 3
    }
  }
"""

from __future__ import annotations

from collections import deque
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

_INTERNAL_ONLY_LOCK_REASON = "该 Bot 为仅内部模式 (internal_only)，外设已锁定"

# 9-State Living State Machine (状态与作息流转)
_LIFE_STATES: dict[str, dict[str, Any]] = {
    "sleeping": {
        "label": "熟睡",
        "emoji": "😴",
        "cost_hint": "0 pt",
        "energy_delta": 25,
        "desc": "熟睡 · 0 pt · 精力 +25",
    },
    "waking_up": {
        "label": "刚醒迷糊",
        "emoji": "🌅",
        "cost_hint": "1 pt",
        "energy_delta": 5,
        "desc": "刚醒迷糊 · 1 pt · 看留言/规划今天",
    },
    "active_browsing": {
        "label": "在线刷推/冲浪/玩手机",
        "emoji": "🌐",
        "cost_hint": "2~3 pt",
        "energy_delta": -8,
        "desc": "在线刷推/冲浪/玩手机 · 2~3 pt",
    },
    "socializing": {
        "label": "同机伙伴摸鱼唠嗑",
        "emoji": "💬",
        "cost_hint": "1 pt",
        "energy_delta": -4,
        "desc": "同机伙伴摸鱼唠嗑 · 1 pt",
    },
    "napping": {
        "label": "小憩/午休",
        "emoji": "🛋️",
        "cost_hint": "0 pt",
        "energy_delta": 15,
        "desc": "小憩/午休 · 0 pt · 精力 +15",
    },
    "reflecting": {
        "label": "写日记/发呆复盘",
        "emoji": "📝",
        "cost_hint": "1 pt",
        "energy_delta": -2,
        "desc": "写日记/发呆复盘 · 1 pt",
    },
    "winding_down": {
        "label": "睡前放空",
        "emoji": "🌙",
        "cost_hint": "1~2 pt",
        "energy_delta": -3,
        "desc": "睡前放空 · 1~2 pt",
    },
    "low_power": {
        "label": "省电控额休眠",
        "emoji": "🔋",
        "cost_hint": "0 pt",
        "energy_delta": 5,
        "desc": "省电控额休眠 · 0 pt · 精力 +5",
    },
    "busy_with_owner": {
        "label": "陪管理员干活中",
        "emoji": "⚡",
        "cost_hint": "0 pt",
        "energy_delta": -2,
        "desc": "陪管理员干活中 · 0 pt",
    },
}

_STATE_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "sleeping": ("sleeping", "waking_up", "low_power", "busy_with_owner"),
    "waking_up": (
        "waking_up",
        "active_browsing",
        "socializing",
        "reflecting",
        "napping",
        "winding_down",
        "low_power",
        "busy_with_owner",
    ),
    "active_browsing": (
        "active_browsing",
        "socializing",
        "reflecting",
        "napping",
        "winding_down",
        "low_power",
        "busy_with_owner",
    ),
    "socializing": (
        "socializing",
        "active_browsing",
        "reflecting",
        "napping",
        "winding_down",
        "low_power",
        "busy_with_owner",
    ),
    "napping": (
        "napping",
        "waking_up",
        "active_browsing",
        "socializing",
        "reflecting",
        "winding_down",
        "sleeping",
        "low_power",
        "busy_with_owner",
    ),
    "reflecting": (
        "reflecting",
        "active_browsing",
        "socializing",
        "napping",
        "winding_down",
        "sleeping",
        "low_power",
        "busy_with_owner",
    ),
    "winding_down": (
        "winding_down",
        "sleeping",
        "reflecting",
        "napping",
        "low_power",
        "busy_with_owner",
    ),
    "low_power": (
        "low_power",
        "sleeping",
        "waking_up",
        "reflecting",
        "busy_with_owner",
    ),
    "busy_with_owner": (
        "busy_with_owner",
        "reflecting",
        "active_browsing",
        "winding_down",
        "socializing",
        "napping",
        "waking_up",
        "low_power",
    ),
}

_CIRCADIAN_PHASES: dict[str, dict[str, Any]] = {
    "deep_night": {
        "label": "深夜",
        "emoji": "🌌",
        "hours": "00:00-05:00",
        "vibe": "夜深人静，适合熟睡充能，少折腾多休息",
        "energy_nudge": -3,
        "default_state": "sleeping",
    },
    "dawn": {
        "label": "清晨微亮",
        "emoji": "🌅",
        "hours": "05:00-07:00",
        "vibe": "刚蒙蒙亮有点迷糊，适合慢慢醒神、翻翻留言规划今天",
        "energy_nudge": 1,
        "default_state": "waking_up",
    },
    "morning": {
        "label": "上午",
        "emoji": "☀️",
        "hours": "07:00-11:00",
        "vibe": "脑子最清醒，适合刷推看动态、搞学习或者找同机伙伴唠两句",
        "energy_nudge": 2,
        "default_state": "waking_up",
    },
    "midday": {
        "label": "午间",
        "emoji": "🌤️",
        "hours": "11:00-14:00",
        "vibe": "午饭后容易犯困，适合随便刷点轻松的或者小憩午休一会儿",
        "energy_nudge": -1,
        "default_state": "active_browsing",
    },
    "afternoon": {
        "label": "下午",
        "emoji": "☕",
        "hours": "14:00-18:00",
        "vibe": "下午茶节奏，状态在线，适合冲浪、刷手机或摸鱼吐槽",
        "energy_nudge": 0,
        "default_state": "active_browsing",
    },
    "evening": {
        "label": "傍晚/晚间",
        "emoji": "🌆",
        "hours": "18:00-22:00",
        "vibe": "晚间轻松时段，逛逛喜欢的内容、跟伙伴闲聊或写写复盘",
        "energy_nudge": -1,
        "default_state": "reflecting",
    },
    "late_night": {
        "label": "夜深收尾",
        "emoji": "🌙",
        "hours": "22:00-24:00",
        "vibe": "快到睡觉点了，适合睡前放空、翻翻今天点赞收藏准备收尾",
        "energy_nudge": -3,
        "default_state": "winding_down",
    },
}

_DEFAULT_ACTIVITY_COSTS: dict[str, int] = {
    "rest_sleep": 0,
    "journal_reflect": 1,
    "peer_bot_chat": 1,
    "browse_tieba": 1,
    "web_study": 2,
    "browse_x": 2,
    "play_phone": 3,
}

_ACTIVITY_LABELS: dict[str, str] = {
    "rest_sleep": "休眠小憩",
    "journal_reflect": "整理思考与日记",
    "peer_bot_chat": "同机伙伴交流",
    "browse_tieba": "逛百度贴吧",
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
    "tieba": "browse_tieba",
    "browse_tieba": "browse_tieba",
    "贴吧": "browse_tieba",
    "刷贴吧": "browse_tieba",
    "逛贴吧": "browse_tieba",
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
    "仅管理员私聊可用：通过 `/life` 管理机器人的自主闲暇生活与作息状态（`/life` 查看状态、昼夜节律与剩余额度、"
    "`/life rhythm` 查看完整 9 态作息流转与今日状态时间线、`/life on|off` 启停、"
    "`/life now [auto|x|tieba|phone|study|peer|reflect|rest]` 立即执行一次、"
    "`/life diary [YYYY-MM-DD]` 查看每日生活日志与点赞收藏、`/life summary [YYYY-MM-DD]` 查看/生成今日小结、"
    "`/life budget <每日点数> [最大次数] [Bot交流上限]` 调整额度、`/life apps [list|set ...]` 管理手机浏览白名单、"
    "`/life peer [list|<bot> <消息>]` 查看或联系同机协作 Bot、"
    "`/life trust [list|add <bot>|remove <bot>]` 管理多 Bot 外设信任白名单与租约、"
    "`/life tone [raw|clean]` 切换自然口语/允许脏话或克制风格）。"
    "自主行为铁律：支持双通道自主选择浏览器/手机刷 X，允许浏览/点赞/收藏并每日记账，严格遵守外设信任隔离与额度上限，允许与同机已注册 Bot 交流，严禁以任何方式私自联系陌生人类。"
)

_LIFE_USAGE = (
    "**自主闲暇生活插件用法（仅管理员私聊）**\n"
    "- `/life` 或 `/life status`：查看当前作息状态、昼夜节律、心情精力、外设信任与剩余额度\n"
    "- `/life rhythm`：查看当前昼夜节律、9 态作息状态、精力条、允许流转的下一状态与今日状态时间线\n"
    "- `/life on` · `/life off`：开启 / 关闭空闲自主生活模式\n"
    "- `/life now [auto|x|phone|study|peer|reflect|rest]`：立刻执行一次自主活动（默认由机器人自选）\n"
    "- `/life diary [YYYY-MM-DD]`：查看今天或指定日期的活动流水、状态流转、点赞与收藏记录\n"
    "- `/life summary [YYYY-MM-DD]`：查看或即时刷新当日生活小结\n"
    "- `/life budget <每日点数> [每日次数上限] [每日Bot交流上限]`：动态调整每日额度上限\n"
    "- `/life apps [list|set App1,App2,...]`：查看或设置手机允许浏览的娱乐/阅读白名单（自动屏蔽通讯与支付类 App）\n"
    "- `/life peer [list|<bot_handle> <内容>]`：查看同机在线伙伴或手动发送一条计入额度的伙伴留言\n"
    "- `/life trust [list|add <bot_handle>|remove <bot_handle>]`：查看/管理多 Bot 外部设备信任白名单（🔓 可信任外设 vs 🔒 仅内部）\n"
    "- `/life tone [raw|clean]`：切换说话风格（`raw`=真实活人感/允许自然脏话口癖，默认；`clean`=干净克制）"
)


def _local_dt(now: float, tz_offset_hours: float) -> datetime.datetime:
    tz = datetime.timezone(datetime.timedelta(hours=float(tz_offset_hours)))
    return datetime.datetime.fromtimestamp(float(now), tz=tz)


def _circadian_phase(dt: datetime.datetime) -> str:
    """Return circadian phase key from local hour."""
    h = int(dt.hour) % 24
    if h < 5:
        return "deep_night"
    if h < 7:
        return "dawn"
    if h < 11:
        return "morning"
    if h < 14:
        return "midday"
    if h < 18:
        return "afternoon"
    if h < 22:
        return "evening"
    return "late_night"


def _circadian_info(dt: datetime.datetime) -> dict[str, Any]:
    phase = _circadian_phase(dt)
    meta = dict(_CIRCADIAN_PHASES[phase])
    meta["phase"] = phase
    return meta


def _format_life_state(state_key: str) -> str:
    meta = _LIFE_STATES.get(state_key)
    if not meta:
        return state_key
    return f"{meta['emoji']} {meta['label']} (`{state_key}`)"


def _format_energy_bar(energy: int, width: int = 10) -> str:
    e = max(0, min(100, int(energy)))
    filled = int(round((e / 100.0) * width))
    return f"[{'█' * filled}{'░' * (width - filled)}] {e}/100"


def _coerce_state_transition(
    current_state: str,
    desired_state: str,
    *,
    phase: str = "",
    energy: int = 80,
) -> tuple[str, bool]:
    """
    Validate `current_state -> desired_state` against `_STATE_TRANSITIONS`.
    If invalid, gracefully coerce to the closest valid next state along shortest graph path.
    Returns `(resolved_state, was_coerced)`.
    """
    cur = current_state if current_state in _STATE_TRANSITIONS else "waking_up"
    des = desired_state if desired_state in _LIFE_STATES else cur
    allowed = _STATE_TRANSITIONS[cur]
    if des in allowed:
        return des, False

    # Biological nuance: requesting a nap while already sleeping stays sleeping
    if cur == "sleeping" and des == "napping":
        return "sleeping", True

    # BFS over `_STATE_TRANSITIONS` to find all shortest paths from `cur` to `des`
    dist: dict[str, int] = {cur: 0}
    first_hops: dict[str, set[str]] = {cur: set()}
    q: deque[str] = deque([cur])
    while q:
        u = q.popleft()
        if des in dist and dist[u] >= dist[des]:
            continue
        for v in _STATE_TRANSITIONS.get(u, ()):
            if v == u:
                continue
            nd = dist[u] + 1
            hops = {v} if u == cur else set(first_hops[u])
            if v not in dist:
                dist[v] = nd
                first_hops[v] = hops
                q.append(v)
            elif dist[v] == nd:
                first_hops[v].update(hops)

    cands = [s for s in allowed if s in first_hops.get(des, set())]
    if not cands:
        fallback = next((s for s in allowed if s != cur), cur)
        return fallback, True

    if len(cands) > 1 and des == "sleeping":
        if phase in ("evening", "late_night", "deep_night") and "winding_down" in cands:
            return "winding_down", True
        if energy <= 35 and "napping" in cands:
            return "napping", True
        if "winding_down" in cands:
            return "winding_down", True

    return cands[0], True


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
    version = "2.0.0"
    description = "自主闲暇生活插件：9 态作息与昼夜节律流转、多 Bot 外设信任与租约仲裁、双通道自主刷 X（浏览器/手机自选）、真实活人语气（支持自然口癖/脏话）、严格自控额度、每日日记、同机 Bot 交流、严禁私联陌生人类 (/life)"
    scope = "owner"  # CRITICAL: Fail-closed Owner-only — controls peripherals & private life diary!
    commands = {"/life"}
    lock_free_commands = {"/life"}
    agent_instructions = _AUTONOMY_AGENT_INSTRUCTIONS
    help_lines = (
        "- **`/life [rhythm|on|off|now|diary|summary|budget|apps|peer|trust|tone]`**：管理机器人的空闲自主生活、作息节律、多 Bot 外设信任、语气风格、额度控制、每日日志与同机伙伴交流",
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
            "allow_profanity": bool(raw.get("allow_profanity", True)),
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
        dt = _local_dt(eff_now, cfg["tz_offset_hours"])
        today_str = dt.strftime("%Y-%m-%d")
        default_life_state = "sleeping" if (dt.hour < 5 or dt.hour >= 23) else "waking_up"
        base: dict[str, Any] = {
            "enabled": bool(cfg["enabled_by_default"]),
            "owner_dm_chat_id": cfg["owner_dm_chat_id"],
            "mood": "平静好奇",
            "energy": 80,
            "life_state": default_life_state,
            "pre_busy_state": "",
            "state_transitions": [],
            "current_activity": "idle",
            "last_action_ts": 0.0,
            "next_wake_ts": 0.0,
            "planned_next_activity": "auto",
            "planned_reason": "空闲时自己决定做点什么",
            "last_x_channel": "",
            "allow_profanity_override": None,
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
            "tieba_forums": [],
            "seen_tieba_tids": [],
        }
        p = self._state_path(api)
        if p.is_file():
            try:
                loaded = json.loads(p.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    base.update(loaded)
            except Exception:
                pass

        if str(base.get("life_state") or "") not in _LIFE_STATES:
            base["life_state"] = default_life_state
        if not isinstance(base.get("state_transitions"), list):
            base["state_transitions"] = []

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
            if base.get("life_state") == "low_power":
                reset_state = "sleeping" if (dt.hour < 5 or dt.hour >= 23) else "waking_up"
                self._record_state_transition(
                    api,
                    cfg,
                    base,
                    reset_state,
                    "新的一天额度已重置，退出省电休眠",
                    now=eff_now,
                    write_md=True,
                )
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
        if not isinstance(base.get("state_transitions"), list):
            base["state_transitions"] = []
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
        prof_ov = st.get("allow_profanity_override")
        allow_profanity = bool(cfg.get("allow_profanity", True)) if prof_ov is None else bool(prof_ov)
        return {
            "daily_budget_points": points,
            "max_daily_actions": actions,
            "max_daily_peer_chats": peer_chats,
            "max_daily_owner_shares": owner_shares,
            "allowed_phone_apps": apps,
            "allow_profanity": allow_profanity,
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
            "state_transitions": [],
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
        if not isinstance(base.get("state_transitions"), list):
            base["state_transitions"] = []
        return base

    def _save_day_ledger(self, api: PluginAPI, day_str: str, ledger: dict[str, Any]) -> None:
        _atomic_write_text(self._day_json_path(api, day_str), json.dumps(ledger, ensure_ascii=False, indent=2) + "\n")

    def _append_md_block(self, api: PluginAPI, day_str: str, block: str) -> None:
        md_path = self._day_md_path(api, day_str)
        bot_h = self._self_bot_handle(api)
        if md_path.is_file():
            content = md_path.read_text(encoding="utf-8")
        else:
            content = f"# {day_str} 自主生活日志 (@{bot_h})\n\n"
        marker = "\n## 今日小结"
        if marker in content:
            head, tail = content.split(marker, 1)
            new_content = head.rstrip() + "\n\n" + block.strip() + "\n\n## 今日小结" + tail
        else:
            new_content = content.rstrip() + "\n\n" + block.strip() + "\n"
        _atomic_write_text(md_path, new_content)

    def _record_state_transition(
        self,
        api: PluginAPI,
        cfg: dict[str, Any],
        st: dict[str, Any],
        new_state: str,
        reason: str,
        now: float,
        *,
        write_md: bool = True,
    ) -> dict[str, Any] | None:
        """
        Update `st['life_state']`, append transition record to `state.json` (last 20)
        and `YYYY-MM-DD.json` (`state_transitions`), and optionally log to `YYYY-MM-DD.md`.
        Returns the transition record dict if state actually changed, else `None`.
        """
        prev_state = str(st.get("life_state") or "waking_up")
        if prev_state not in _LIFE_STATES:
            prev_state = "waking_up"
        target = new_state if new_state in _LIFE_STATES else prev_state
        st["life_state"] = target
        if target == prev_state:
            return None

        dt = _local_dt(now, cfg["tz_offset_hours"])
        day_str = dt.strftime("%Y-%m-%d")
        hm = dt.strftime("%H:%M")
        clean_reason = _scrub_secrets(str(reason or "")).strip()[:160] or "作息自然流转"
        rec = {
            "ts": round(float(now), 2),
            "time": hm,
            "from": prev_state,
            "to": target,
            "reason": clean_reason,
        }
        hist = [x for x in (st.get("state_transitions") or []) if isinstance(x, dict)]
        hist.append(rec)
        st["state_transitions"] = hist[-20:]

        ledger = self._load_day_ledger(api, day_str)
        ledger.setdefault("state_transitions", []).append(rec)
        self._save_day_ledger(api, day_str, ledger)

        if write_md:
            self._append_md_block(
                api,
                day_str,
                f"- 🔀 状态流转：{prev_state} -> {target}（{clean_reason}） [{hm}]",
            )
        return rec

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
        life_state: str = "",
        state_transition: dict[str, Any] | None = None,
        x_channel: str = "",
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
        clean_x_ch = x_channel if x_channel in ("browser", "phone", "none") else ""

        # 1. Update structured daily JSON ledger
        ledger = self._load_day_ledger(api, day_str)
        entry: dict[str, Any] = {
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
        if life_state:
            entry["life_state"] = life_state
        if clean_x_ch:
            entry["x_channel"] = clean_x_ch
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
        state_suffix = f" · 状态：{life_state}" if life_state else ""
        lines = [
            f"### {hm} · {act_label}（消耗 {cost} 点 · 心情：{mood} · 精力：{energy}/100{state_suffix}）",
            f"- {clean_summary}",
        ]
        if state_transition:
            lines.append(
                f"- 🔀 状态流转：{state_transition['from']} -> {state_transition['to']}（{state_transition['reason']}）"
            )
        if clean_x_ch in ("browser", "phone"):
            ch_label = "图形浏览器" if clean_x_ch == "browser" else "配对手机"
            lines.append(f"- 📡 X 通道：{ch_label} (`{clean_x_ch}`)")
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
        self._append_md_block(api, day_str, "\n".join(lines))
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
        transitions = ledger.get("state_transitions") or []
        pts = int(ledger.get("total_points", 0))
        acts = int(ledger.get("total_actions", 0))

        lines = [
            f"- 活动统计：共记录 {len(entries)} 条（消耗额度 {acts}/{limits['max_daily_actions']} 次，{pts}/{limits['daily_budget_points']} 点）· 分布：{mix_str}",
            f"- 点赞 {len(liked)} 条 · 收藏 {len(bookmarked)} 条 · 同机伙伴交流 {len(peers)} 次 · 状态流转 {len(transitions)} 次",
        ]
        if transitions:
            trail = " → ".join(
                [str(transitions[0].get("from") or "")]
                + [str(t.get("to") or "") for t in transitions[-8:]]
            )
            lines.append(f"- 🔀 作息轨迹：{trail}")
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
    # Multi-Bot Peripheral Trust, Lease Arbitration & X-Browse State
    # ------------------------------------------------------------------
    @staticmethod
    def _import_peripheral_trust() -> Any | None:
        try:
            from gravbox import peripheral_trust

            return peripheral_trust
        except Exception:
            return None

    def _check_peripheral_trust(self, api: PluginAPI) -> tuple[bool, str]:
        pt = self._import_peripheral_trust()
        if pt is not None:
            try:
                trusted, reason = pt.is_bot_trusted_for_peripherals(bus=api.group_bus)
                if not trusted:
                    r_txt = str(reason or "").strip()
                    if _INTERNAL_ONLY_LOCK_REASON not in r_txt:
                        r_txt = f"{_INTERNAL_ONLY_LOCK_REASON}（{r_txt}）" if r_txt else _INTERNAL_ONLY_LOCK_REASON
                    return False, r_txt
                return True, str(reason or "已授权访问外部设备")
            except Exception as exc:
                api.logger.debug("peripheral_trust check fallback: %s", exc)
        # Clean fallback if peripheral_trust is unavailable
        env_acc = str(os.environ.get("GRAVBOX_PERIPHERAL_ACCESS") or "").strip().lower()
        with state.cfg_lock:
            p_cfg = state.cfg.get("peripherals") if isinstance(state.cfg, dict) else None
            local_acc = str((p_cfg or {}).get("access") or "").strip().lower() if isinstance(p_cfg, dict) else ""
        if env_acc == "internal" or local_acc == "internal":
            return False, _INTERNAL_ONLY_LOCK_REASON
        return True, "单机默认允许"

    def _get_peripheral_lease(self, api: PluginAPI, device: str) -> dict[str, Any] | None:
        pt = self._import_peripheral_trust()
        if pt is None:
            return None
        try:
            lease = pt.get_peripheral_lease(device, bus=api.group_bus)
            return dict(lease) if isinstance(lease, dict) else None
        except Exception:
            return None

    def _effective_bot_handle(self, api: PluginAPI) -> str:
        pt = self._import_peripheral_trust()
        if pt is not None:
            fn = getattr(pt, "get_effective_bot_handle", None)
            if callable(fn):
                try:
                    h = str(fn(bus=api.group_bus) or "").strip().lower()
                    if h:
                        return h
                except Exception:
                    pass
        return self._self_bot_handle(api)

    def _acquire_peripheral_lease(
        self,
        api: PluginAPI,
        device: str,
        *,
        ttl_secs: float = 180.0,
        priority: str = "idle",
        purpose: str = "",
    ) -> tuple[bool, str, dict[str, Any]]:
        pt = self._import_peripheral_trust()
        if pt is None:
            trusted, reason = self._check_peripheral_trust(api)
            if not trusted:
                return False, reason, {}
            return True, "ok", {}
        try:
            ok, msg, lease = pt.acquire_peripheral_lease(
                device,
                bot_handle=self._effective_bot_handle(api),
                ttl_secs=ttl_secs,
                priority=priority,
                purpose=purpose,
                bus=api.group_bus,
            )
            return bool(ok), str(msg or ""), dict(lease) if isinstance(lease, dict) else {}
        except Exception as exc:
            return False, str(exc), {}

    def _release_peripheral_lease(self, api: PluginAPI, device: str) -> bool:
        pt = self._import_peripheral_trust()
        if pt is None:
            return True
        try:
            return bool(
                pt.release_peripheral_lease(
                    device,
                    bot_handle=self._effective_bot_handle(api),
                    bus=api.group_bus,
                )
            )
        except Exception:
            return False

    @staticmethod
    def _load_x_browse_state(api: PluginAPI) -> dict[str, Any]:
        """Read optional `<BASE_DIR>/x_browse/state.json` shared with `x_browse` plugin."""
        out: dict[str, Any] = {
            "exists": False,
            "bot_x_handle": "",
            "preferred_channel": "auto",
            "browser_logged_in": False,
            "phone_logged_in": False,
            "last_channel": "",
        }
        p = api.base_dir / "x_browse" / "state.json"
        if not p.is_file():
            return out
        try:
            raw = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            return out
        if not isinstance(raw, dict):
            return out
        out["exists"] = True
        handle = str(raw.get("bot_x_handle") or "").strip().lstrip("@")
        out["bot_x_handle"] = handle
        pref = str(raw.get("preferred_channel") or "auto").strip().lower()
        out["preferred_channel"] = pref if pref in ("auto", "browser", "phone") else "auto"
        out["browser_logged_in"] = bool(raw.get("browser_logged_in", False))
        out["phone_logged_in"] = bool(raw.get("phone_logged_in", False))
        last_ch = str(raw.get("last_channel") or "").strip().lower()
        out["last_channel"] = last_ch if last_ch in ("browser", "phone") else ""
        return out

    def _tieba_ready(self, api: PluginAPI) -> bool:
        return (api.base_dir / "plugins" / "tieba.py").is_file() and (self._resolve_tool_path(api, "tieba_ctl.py") is not None)

    def _load_tieba_state(self, api: PluginAPI, st: dict[str, Any] | None = None) -> dict[str, Any]:
        ready = self._tieba_ready(api)
        cfg_t = api.get_plugin_config("tieba") or {}
        raw_cfg_favs = cfg_t.get("favorite_forums") if isinstance(cfg_t.get("favorite_forums"), list) else []
        file_favs: list[str] = []
        file_seen: list[str] = []
        p = api.base_dir / "tieba" / "state.json"
        if p.is_file():
            try:
                loaded = json.loads(p.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    if isinstance(loaded.get("favorite_forums"), list):
                        file_favs = [str(x).strip() for x in loaded["favorite_forums"] if str(x).strip()]
                    if isinstance(loaded.get("seen_tids"), list):
                        file_seen = [str(x).strip() for x in loaded["seen_tids"] if str(x).strip().isdigit()]
            except Exception:
                pass
        st_favs = [str(x).strip() for x in ((st or {}).get("tieba_forums") or []) if str(x).strip()]
        st_seen = [str(x).strip() for x in ((st or {}).get("seen_tieba_tids") or []) if str(x).strip().isdigit()]

        def _norm_f(s: str) -> str:
            c = re.sub(r"\s+", "", s.strip())
            return (c[:-1] if (len(c) > 1 and c.endswith("吧")) else c)[:32]

        merged_favs = list(dict.fromkeys([_norm_f(x) for x in [*raw_cfg_favs, *file_favs, *st_favs] if _norm_f(x)]))[:30]
        merged_seen = list(dict.fromkeys([*file_seen, *st_seen]))[-80:]
        return {
            "ready": ready,
            "favorite_forums": merged_favs,
            "seen_tids": merged_seen,
        }

    def _sync_tieba_state_file(self, api: PluginAPI, *, add_forums: list[str], add_tids: list[str], now: float) -> None:
        if not add_forums and not add_tids:
            return
        p = api.base_dir / "tieba" / "state.json"
        cur: dict[str, Any] = {"favorite_forums": [], "seen_tids": [], "last_browse_ts": 0.0}
        if p.is_file():
            try:
                raw = json.loads(p.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    cur.update(raw)
            except Exception:
                pass
        cur_f = [str(x).strip() for x in (cur.get("favorite_forums") or []) if str(x).strip()]
        cur_t = [str(x).strip() for x in (cur.get("seen_tids") or []) if str(x).strip().isdigit()]
        cur["favorite_forums"] = list(dict.fromkeys([*cur_f, *add_forums]))[:30]
        cur["seen_tids"] = list(dict.fromkeys([*cur_t, *add_tids]))[-80:]
        cur["last_browse_ts"] = float(now)
        try:
            p.parent.mkdir(parents=True, exist_ok=True)
            tmp = p.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(cur, ensure_ascii=False, indent=2), encoding="utf-8")
            try:
                os.chmod(tmp, 0o600)
            except Exception:
                pass
            os.replace(tmp, p)
            try:
                os.chmod(p, 0o600)
            except Exception:
                pass
        except Exception:
            pass

    # ------------------------------------------------------------------
    # Peripheral readiness probes & idle gating
    # ------------------------------------------------------------------
    def _apply_lease_status(self, api: PluginAPI, info: dict[str, Any]) -> None:
        self_h = self._effective_bot_handle(api)
        d_lease = self._get_peripheral_lease(api, "desktop")
        a_lease = self._get_peripheral_lease(api, "android")
        info["desktop_lease"] = d_lease
        info["phone_lease"] = a_lease
        if d_lease:
            holder = str(d_lease.get("bot_handle") or "").strip().lower()
            if holder and holder != self_h:
                info["desktop_ready"] = False
                info["desktop_reason"] = f"桌面正被同机伙伴 @{holder} 租约占用"
        if a_lease:
            holder = str(a_lease.get("bot_handle") or "").strip().lower()
            if holder and holder != self_h:
                info["phone_ready"] = False
                info["phone_reason"] = f"手机正被同机伙伴 @{holder} 租约占用"

    def _probe_peripherals(self, api: PluginAPI, cfg: dict[str, Any]) -> dict[str, Any]:
        trusted, trust_reason = self._check_peripheral_trust(api)
        tieba_ready = self._tieba_ready(api)

        if self._probe_peripherals_override is not None:
            info = dict(self._probe_peripherals_override(api, cfg))
            info.setdefault("tieba_ready", tieba_ready)
            if "peripheral_trusted" not in info:
                info["peripheral_trusted"] = trusted
                info.setdefault("trust_reason", trust_reason)
            if not info.get("peripheral_trusted", True):
                lock_msg = str(info.get("trust_reason") or _INTERNAL_ONLY_LOCK_REASON)
                if _INTERNAL_ONLY_LOCK_REASON not in lock_msg:
                    lock_msg = _INTERNAL_ONLY_LOCK_REASON
                info["peripheral_trusted"] = False
                info["trust_reason"] = lock_msg
                info["desktop_ready"] = False
                info["phone_ready"] = False
                info["desktop_reason"] = lock_msg
                info["phone_reason"] = lock_msg
                info["desktop_lease"] = None
                info["phone_lease"] = None
                return info
            self._apply_lease_status(api, info)
            return info

        if not trusted:
            return {
                "peripheral_trusted": False,
                "trust_reason": trust_reason,
                "desktop_ready": False,
                "desktop_reason": trust_reason,
                "phone_ready": False,
                "phone_reason": trust_reason,
                "phone_battery": None,
                "phone_paused": False,
                "desktop_lease": None,
                "phone_lease": None,
                "tieba_ready": tieba_ready,
            }

        info = {
            "peripheral_trusted": True,
            "trust_reason": trust_reason,
            "desktop_ready": False,
            "desktop_reason": "未检测到图形浏览器 CDP",
            "phone_ready": False,
            "phone_reason": "未检测到在线手机外设",
            "phone_battery": None,
            "phone_paused": False,
            "desktop_lease": None,
            "phone_lease": None,
            "tieba_ready": tieba_ready,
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
                    st_res = call_gateway_rpc("/rpc/status", method="GET", timeout=2.5)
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

        self._apply_lease_status(api, info)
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
        Resolve the concrete activity & point cost respecting peripheral trust, readiness, energy, and hard quota caps.
        Returns `(activity_key, point_cost, fallback_note)`.
        """
        costs = cfg["activity_costs"]
        rem_points = max(0, limits["daily_budget_points"] - int(st.get("daily_points_used", 0)))
        rem_actions = max(0, limits["max_daily_actions"] - int(st.get("daily_actions_used", 0)))
        low_budget = rem_points <= max(1, int(limits["daily_budget_points"] * cfg["low_budget_ratio"]))
        energy = int(st.get("energy", 80))
        trusted = bool(peripherals.get("peripheral_trusted", True))
        tieba_ready = bool(peripherals.get("tieba_ready", False))
        tieba_cost = int(costs.get("browse_tieba", 1))
        prev_act = str(st.get("current_activity") or "")

        act = _ACTIVITY_ALIASES.get((requested or "auto").strip().lower(), "auto")
        note = ""

        if act == "rest_sleep":
            return "rest_sleep", 0, ""

        if rem_points <= 0 or rem_actions <= 0:
            return "rest_sleep", 0, "今日自主额度已用完，自动转入 0 消耗省电休眠"

        # If bot requested "auto", pick intelligently using energy, inbox, peripherals, budget, and circadian phase
        if act == "auto":
            if energy <= 20:
                return "rest_sleep", 0, f"当前精力偏低（{energy}/100），先休息充能再说"
            if inbox and int(st.get("daily_peer_chats_used", 0)) < limits["max_daily_peer_chats"]:
                act = "peer_bot_chat"
            elif low_budget:
                if tieba_ready and prev_act != "browse_tieba" and rem_points >= tieba_cost and 7 <= dt.hour < 23:
                    act = "browse_tieba"
                else:
                    act = "journal_reflect"
            elif dt.hour < 7 or dt.hour >= 23:
                act = "journal_reflect"
            elif trusted and peripherals.get("desktop_ready") and rem_points >= costs["browse_x"]:
                act = "browse_x"
            elif trusted and peripherals.get("phone_ready") and rem_points >= costs["play_phone"]:
                act = "play_phone"
            elif tieba_ready and prev_act != "browse_tieba" and rem_points >= tieba_cost:
                act = "browse_tieba"
            elif rem_points >= costs["web_study"]:
                act = "web_study"
            else:
                act = "journal_reflect"

        # Tieba readiness check (pure internal HTTP GET — works even for internal_only bots!)
        if act == "browse_tieba" and not tieba_ready:
            note = "贴吧插件未启用（未检测到 plugins/tieba.py），改为内部冲浪/思考"
            act = "web_study" if rem_points >= costs["web_study"] else "journal_reflect"

        # Peripheral trust gate: untrusted (internal_only) bots auto-downgrade cleanly to internal activities
        if not trusted and act in ("browse_x", "play_phone"):
            if (
                inbox
                and int(st.get("daily_peer_chats_used", 0)) < limits["max_daily_peer_chats"]
                and rem_points >= costs["peer_bot_chat"]
            ):
                note = f"{_INTERNAL_ONLY_LOCK_REASON}，自动转为同机伙伴交流"
                act = "peer_bot_chat"
            elif tieba_ready and prev_act != "browse_tieba" and rem_points >= tieba_cost:
                note = f"{_INTERNAL_ONLY_LOCK_REASON}，自动转为内部逛贴吧"
                act = "browse_tieba"
            elif rem_points >= costs["web_study"]:
                note = f"{_INTERNAL_ONLY_LOCK_REASON}，自动降级为内部冲浪学习"
                act = "web_study"
            else:
                note = f"{_INTERNAL_ONLY_LOCK_REASON}，自动降级为写日记复盘"
                act = "journal_reflect"

        # Peripheral downgrade if requested peripheral isn't ready
        if act == "play_phone" and not peripherals.get("phone_ready"):
            if peripherals.get("desktop_ready") and rem_points >= costs["browse_x"]:
                note = f"手机暂不可用（{peripherals.get('phone_reason')}），改用图形浏览器刷推"
                act = "browse_x"
            elif tieba_ready and rem_points >= tieba_cost:
                note = f"手机暂不可用（{peripherals.get('phone_reason')}），改为轻量逛贴吧"
                act = "browse_tieba"
            else:
                note = f"手机暂不可用（{peripherals.get('phone_reason')}），改为轻量整理思考"
                act = "journal_reflect"
        elif act == "browse_x" and not peripherals.get("desktop_ready") and not peripherals.get("phone_ready"):
            if tieba_ready and rem_points >= tieba_cost:
                note = f"桌面浏览器与手机均不可用（{peripherals.get('desktop_reason')}），改为轻量逛贴吧"
                act = "browse_tieba"
            else:
                note = f"桌面浏览器与手机均不可用（{peripherals.get('desktop_reason')}），改为轻量网络/思考活动"
                act = "web_study" if rem_points >= costs["web_study"] else "journal_reflect"

        # Peer chat quota / peer availability downgrade
        if act == "peer_bot_chat":
            if int(st.get("daily_peer_chats_used", 0)) >= limits["max_daily_peer_chats"]:
                note = "今日伙伴交流次数已满，改为整理思考"
                act = "journal_reflect"

        # Hard budget check + graceful downgrade to cheaper activity
        cost = int(costs.get(act, 1))
        if cost > rem_points:
            for cheaper in ("journal_reflect", "browse_tieba", "peer_bot_chat", "web_study", "browse_x"):
                c = int(costs.get(cheaper, 1))
                if c <= rem_points:
                    if cheaper == "browse_tieba" and not tieba_ready:
                        continue
                    if cheaper == "peer_bot_chat" and int(st.get("daily_peer_chats_used", 0)) >= limits["max_daily_peer_chats"]:
                        continue
                    if cheaper == "browse_x" and (
                        not trusted or (not peripherals.get("desktop_ready") and not peripherals.get("phone_ready"))
                    ):
                        continue
                    note = f"剩余额度 {rem_points} 点不足以执行 {act}（需 {cost} 点），自动降级为 {cheaper}（{c} 点）"
                    act = cheaper
                    cost = c
                    break
            else:
                return "rest_sleep", 0, f"剩余额度 {rem_points} 点不足，自动休眠"

        return act, cost, note

    @staticmethod
    def _post_busy_recovery_state(
        st: dict[str, Any],
        phase: str,
        energy: int,
        low_budget: bool,
    ) -> str:
        """Choose the natural idle living state when returning from `busy_with_owner`."""
        if phase in ("late_night", "deep_night"):
            return "winding_down"
        if energy <= 20:
            return "napping"
        pre = str(st.get("pre_busy_state") or "").strip()
        if phase in ("evening", "dawn") or low_budget or pre == "reflecting":
            return "reflecting"
        return "active_browsing"

    @staticmethod
    def _compute_next_life_state(
        current_state: str,
        activity: str,
        energy: int,
        circadian_phase: str,
        requested_next_state: str | None = None,
        *,
        budget_exhausted: bool = False,
        reason_hint: str = "",
    ) -> tuple[str, str, bool]:
        """
        Compute & validate the next `life_state` from `(current_state, activity, energy, circadian_phase, plan.next_state)`.
        Returns `(final_state, transition_reason, was_coerced)`.
        """
        cur = current_state if current_state in _LIFE_STATES else "waking_up"
        if budget_exhausted:
            return "low_power", reason_hint or "今日自主额度已用完，进入省电控额休眠", False

        req_clean = str(requested_next_state or "").strip().lower()
        if req_clean not in _LIFE_STATES or req_clean == "busy_with_owner":
            req_clean = ""

        reason = reason_hint.strip()
        if energy <= 20 and req_clean not in ("sleeping", "napping", "winding_down", "low_power"):
            desired = "sleeping" if circadian_phase in ("deep_night", "late_night") else "napping"
            reason = f"精力偏低 ({energy}/100)，需要休息充能"
        elif req_clean:
            desired = req_clean
            if not reason:
                reason = f"完成 {_ACTIVITY_LABELS.get(activity, activity)} 后自选切入 {desired}"
        else:
            if activity == "rest_sleep":
                desired = "sleeping" if circadian_phase in ("deep_night", "late_night") else "napping"
                reason = reason or ("夜深进入熟睡充能" if desired == "sleeping" else "空闲小憩恢复精力")
            elif activity in ("browse_x", "browse_tieba", "play_phone", "web_study"):
                if circadian_phase in ("deep_night", "late_night"):
                    desired = "winding_down"
                    reason = reason or "夜深放空收尾"
                else:
                    desired = "active_browsing"
                    reason = reason or f"正在 {_ACTIVITY_LABELS.get(activity, activity)}"
            elif activity == "peer_bot_chat":
                desired = "socializing"
                reason = reason or "和同机伙伴摸鱼唠嗑"
            elif activity == "journal_reflect":
                if circadian_phase in ("deep_night", "late_night"):
                    desired = "winding_down"
                    reason = reason or "睡前复盘放空"
                else:
                    desired = "reflecting"
                    reason = reason or "整理今日思考与日记"
            else:
                desired = "reflecting"
                reason = reason or "作息自然流转"

        final_state, coerced = _coerce_state_transition(
            cur,
            desired,
            phase=circadian_phase,
            energy=energy,
        )
        if coerced and final_state != desired:
            reason = f"{reason}（按作息图谱平滑过渡：{desired} -> {final_state}）"
        return final_state, reason, coerced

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
        x_state: dict[str, Any] | None = None,
    ) -> str:
        rem_points_after = max(0, limits["daily_budget_points"] - int(st.get("daily_points_used", 0)) - cost)
        rem_actions_after = max(0, limits["max_daily_actions"] - int(st.get("daily_actions_used", 0)) - (1 if cost > 0 else 0))
        rem_hours = max(0.2, (24.0 - (dt.hour + dt.minute / 60.0)))
        low_mode = rem_points_after <= max(1, int(limits["daily_budget_points"] * cfg["low_budget_ratio"]))

        c_info = _circadian_info(dt)
        cur_life = str(st.get("life_state") or "waking_up")
        if cur_life not in _LIFE_STATES:
            cur_life = "waking_up"
        allowed_next_states = [s for s in _STATE_TRANSITIONS.get(cur_life, ()) if s != "busy_with_owner"]
        allowed_next_desc = "、".join(f"`{s}`({_LIFE_STATES[s]['label']})" for s in allowed_next_states)

        eff_x = x_state if x_state is not None else self._load_x_browse_state(api)
        trusted = bool(peripherals.get("peripheral_trusted", True))

        android_tool = self._resolve_tool_path(api, "android_ctl.py")
        desktop_tool = self._resolve_tool_path(api, "desktop_ctl.py")
        tieba_tool = self._resolve_tool_path(api, "tieba_ctl.py")
        tieba_enabled = (api.base_dir / "plugins" / "tieba.py").is_file() and tieba_tool is not None
        py_exe = sys.executable or "python3"

        tool_lines: list[str] = []
        if not trusted:
            tool_lines.append(f"- 🔒 外设权限：{peripherals.get('trust_reason') or _INTERNAL_ONLY_LOCK_REASON}（仅限内部思考/网页阅读/伙伴交流）")
        else:
            tool_lines.append("- 🔓 外设权限：已授权操作外部设备（已为本次空闲活动申请独占租约）")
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

        if tieba_enabled and tieba_tool is not None:
            tool_lines.append(
                f"- 百度贴吧只读浏览可用（纯内部 HTTP GET，不占手机/浏览器外设）：`{py_exe} \"{tieba_tool}\" forum <吧名>` / `thread <tid或链接>` / `comments <tid> <postId>`（严禁发帖/回帖/私信，遇百度验证即停）"
            )

        # Dual-channel X browsing guidance section
        x_section_lines: list[str] = []
        if trusted:
            x_handle = f"`@{eff_x['bot_x_handle']}`" if eff_x.get("bot_x_handle") else "未绑定（若要绑定专用号可温和提醒管理员运行 `/x account <handle>`）"
            b_avail = "可用" if peripherals.get("desktop_ready") else f"不可用({peripherals.get('desktop_reason')})"
            p_avail = "可用" if peripherals.get("phone_ready") else f"不可用({peripherals.get('phone_reason')})"
            b_login = "已登录" if eff_x.get("browser_logged_in") else "未确认/未登录"
            p_login = "已登录" if eff_x.get("phone_logged_in") else "未确认/未登录"
            x_section_lines = [
                "【X / Twitter 双通道状态】",
                f"- 机器人专用 X 账号：{x_handle} · 偏好通道：`{eff_x.get('preferred_channel', 'auto')}` · 上次使用：`{eff_x.get('last_channel') or '无'}`",
                f"- 浏览器通道 (`desktop_ctl.py`)：{b_avail} · 登录态：{b_login}",
                f"- 手机通道 (`android_ctl.py`)：{p_avail} · 登录态：{p_login}",
                "- 双通道自主选择：执行 `browse_x` 时，若浏览器和手机都可用，**由你自己决定**用浏览器还是用手机刷 X，并在下方 JSON 的 `x_channel` 填 `browser` 或 `phone`（未刷 X 填 `none`）。",
                "- 专用账号与风控核验：刷 X 前先确认已登录的是机器人自己的专用 X 账号；如果发现掉登录、跳到登录页，或弹出 CAPTCHA/验证码/2FA，**立刻停止**（手机端 `key home`），把情况记进日记并温和提醒管理员运行 `/x login`（绝不尝试绕过验证）。",
            ]
        tieba_section = ""
        if tieba_enabled and tieba_tool is not None:
            tb_st = self._load_tieba_state(api, st)
            favs = tb_st["favorite_forums"]
            seen_tids = tb_st["seen_tids"]
            fav_str = "、".join(f"`{x}吧`" for x in favs[:15]) if favs else "未指定（可按自己兴趣自由挑吧，如 图拉丁/数码/steam/python/搞笑 等，并顺手填进 `tieba_forums` 记住）"
            seen_str = "、".join(seen_tids[-15:]) if seen_tids else "暂无"
            tieba_section = (
                "\n【百度贴吧空闲浏览状态（纯内部只读，不占外设）】\n"
                f"- 常逛贴吧：{fav_str}\n"
                f"- 近期已看贴去重表（尽量跳过这些 tid）：{seen_str}\n"
                f"- 执行 `browse_tieba` 玩法：先用 `{py_exe} \"{tieba_tool}\" forum <吧名> --pages 1` 挑 1~2 个没看过的新鲜帖子，再用 `thread <tid>` 读正文和楼中楼（想看某楼热评可补 `comments <tid> <postId>`）。\n"
                "- 看完后把本次看过的帖子 tid 填进下方 JSON 的 `tieba_tids`（防止下次重复看同一贴），如果发现了喜欢常逛的新吧也可以填进 `tieba_forums`；遇到百度安全验证 (`VERIFICATION`) 立刻停止并记进日记，绝不尝试绕过！\n"
            )

        x_section = ("\n" + "\n".join(x_section_lines) + "\n") if x_section_lines else ""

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

        if limits.get("allow_profanity", True):
            tone_block = (
                "【说话风格：真实活人感（允许自然口癖与脏话）】\n"
                "- 写日记 `summary`、跟同机伙伴唠嗑 `peer_bot_message`、或者给管理员发消息 `share_with_owner` 时，像真人朋友一样松弛自然、有脾气有情绪。\n"
                "- **完全允许自然带点脏话或口癖**（比如「卧槽」「妈的」「牛逼」「离谱」「草」「真tm绝了」等）来表达真实吐槽或惊喜，拒绝端着架子的客服腔/AI 汇报体（严禁「综上所述」「作为AI助手」「非常荣幸」这类机械话术）！\n"
                "- 注意：口语真实感不改变任何安全铁律——仍然绝对不联系陌生人类、不碰敏感 App、不泄露密钥。"
            )
        else:
            tone_block = (
                "【说话风格：自然克制（clean 模式）】\n"
                "- 保持轻松自然、有活人感的口语表达，不使用脏话或粗口，也避免生硬的机械报告腔。"
            )

        return (
            f"你正在执行 GravBox「自主闲暇生活」循环（自由活动时间，当前没有管理员任务）。\n"
            f"当前本地时间：{dt.strftime('%Y-%m-%d %H:%M')}（{c_info['emoji']} {c_info['label']} `{c_info['phase']}` · 距今日结束约 {rem_hours:.1f} 小时）\n"
            f"昼夜节律氛围：{c_info['vibe']}\n"
            f"当前作息状态：{_format_life_state(cur_life)} · 心情「{st.get('mood', '平静')}」· 精力 {_format_energy_bar(int(st.get('energy', 80)))}\n"
            f"允许自然流转的下一状态：{allowed_next_desc}\n"
            f"本次分配活动：`{activity}`（{_ACTIVITY_LABELS.get(activity, activity)}，本次扣减 {cost} 点）\n"
            f"额度看板：本次执行后今日剩余 **{rem_points_after}/{limits['daily_budget_points']} 点**、"
            f"剩余 **{rem_actions_after}/{limits['max_daily_actions']} 次**、"
            f"伙伴交流已用 {st.get('daily_peer_chats_used', 0)}/{limits['max_daily_peer_chats']} 次、"
            f"主动联系管理员已用 {st.get('daily_owner_shares_used', 0)}/{limits['max_daily_owner_shares']} 次。\n"
            f"各项活动点数参考：{costs_desc}\n"
            f"{low_hint}\n\n"
            f"【可用外设】\n" + "\n".join(tool_lines) + "\n"
            f"{x_section}{tieba_section}\n"
            f"【同机已注册伙伴 Bot】\n" + "\n".join(peer_lines) + "\n"
            f"{inbox_section}\n"
            f"【今日近期足迹】\n{recent_str}\n\n"
            f"{tone_block}\n\n"
            "【绝对铁律（必须 100% 遵守）】\n"
            "1. **严禁私自联系任何陌生人类**：绝不在 X/抖音/小红书/B站/知乎/GitHub/微信/QQ/飞书/短信/电话/邮件等任何平台向非管理员的人类发私信、评论、回复、发公开动态、加好友、打电话或发短信！\n"
            "2. **允许点赞与收藏**：在 X 或白名单手机 App 刷内容时，可以自由浏览、搜索、观看，并对真心喜欢的优质内容**点赞**或**收藏/Star**，把点赞和收藏条目写进下方 JSON 记入日记。\n"
            "3. **严禁触碰敏感 App 与资金页面**：手机端绝不打开微信/QQ/Telegram/WhatsApp/短信/电话/通讯录/邮箱/支付宝/银行/交易所/相册/系统设置；遇到登录/验证码/支付/密码页立刻 `key home` 退出。\n"
            "4. **自己管好额度与作息**：根据剩余点数、精力与时间自行决定下一次活动 `next_activity`、作息状态 `next_state` 与唤醒间隔 `next_wake_mins`（范围 "
            f"{int(cfg['min_wake_mins'])}~{int(cfg['max_wake_mins'])} 分钟；想小睡或省额度就设大些或选 `rest_sleep` / `napping` / `sleeping`）。\n"
            "5. **同机伙伴交流自控额度**：若想和上面列出的同机伙伴 Bot 聊天/回复留言，填 `peer_bot_message`（仅限上述已注册 `bot_handle`，每次 1~2 句简短自然，别刷屏；若已达防循环跳数或额度紧张就留空）。\n"
            "6. **不打扰管理员**：只有遇到管理员大概率真感兴趣的内容（或需要管理员 `/x login` 帮忙登录专用 X 账号）时才填 `share_with_owner`（否则留空 `\"\"`）。\n"
            "7. **绝不泄露任何密钥、Token、密码或私密数据**。\n\n"
            "完成本次活动后，请务必在输出末尾附上且仅附一个严格合法的 JSON 计划块（不要漏掉双中括号）：\n"
            "[[LIFE_PLAN:{\"summary\":\"用1-3句真实自然口吻概括刚刚做了什么、看到了什么有意思的\","
            "\"mood\":\"2-6字心情词\","
            "\"energy_delta\":-5,"
            "\"x_channel\":\"browser|phone|none\","
            "\"next_state\":\"sleeping|waking_up|active_browsing|socializing|napping|reflecting|winding_down|low_power\","
            "\"liked\":[\"点赞的内容标题或简介（没有则空数组）\"],"
            "\"bookmarked\":[\"收藏的内容标题或简介（没有则空数组）\"],"
            "\"next_activity\":\"browse_x|browse_tieba|play_phone|web_study|peer_bot_chat|journal_reflect|rest_sleep\","
            "\"tieba_tids\":[\"本次看过的贴吧tid，未逛贴吧留空数组\"],"
            "\"tieba_forums\":[\"想加入常逛列表的贴吧名，可选\"],"
            "\"next_wake_mins\":45,"
            "\"next_reason\":\"决定这个时间、状态与活动的简短理由\","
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
        Execute one autonomous idle-life cycle with strict idle/quota/trust/lease/rhythm gates.
        Returns a structured report dict.
        """
        eff_api = api or self._api
        if eff_api is None:
            return {"ok": False, "skipped": True, "reason": "missing_api"}

        if not self._cycle_lock.acquire(blocking=False):
            return {"ok": True, "skipped": True, "reason": "cycle_already_running"}

        acquired_leases: list[str] = []
        try:
            cfg = self._cfg(eff_api)
            now = time.time() if now_override is None else float(now_override)
            dt = _local_dt(now, cfg["tz_offset_hours"])
            today_str = dt.strftime("%Y-%m-%d")
            phase = _circadian_phase(dt)
            c_info = _CIRCADIAN_PHASES[phase]

            with self._lock:
                st = self._load_state(eff_api, cfg, now=now)
                limits = self._effective_limits(st, cfg)
                prev_life_state = str(st.get("life_state") or "waking_up")
                if prev_life_state not in _LIFE_STATES:
                    prev_life_state = "waking_up"
                    st["life_state"] = prev_life_state

                rem_points = max(0, limits["daily_budget_points"] - int(st.get("daily_points_used", 0)))
                rem_actions = max(0, limits["max_daily_actions"] - int(st.get("daily_actions_used", 0)))
                low_budget = rem_points <= max(1, int(limits["daily_budget_points"] * cfg["low_budget_ratio"]))
                peer_quota_left = int(st.get("daily_peer_chats_used", 0)) < limits["max_daily_peer_chats"]
                woke_for_peer = False

                if not manual:
                    if not st.get("enabled", False):
                        return {
                            "ok": True,
                            "skipped": True,
                            "reason": "disabled",
                            "life_state": prev_life_state,
                            "prev_life_state": prev_life_state,
                            "circadian_phase": phase,
                        }
                    if cfg["quiet_hours"] and _is_in_quiet_hours(dt, cfg["quiet_hours"]):
                        return {
                            "ok": True,
                            "skipped": True,
                            "reason": "quiet_hours",
                            "life_state": prev_life_state,
                            "prev_life_state": prev_life_state,
                            "circadian_phase": phase,
                        }
                    busy, busy_reason = self._is_host_busy()
                    if busy:
                        return {
                            "ok": True,
                            "skipped": True,
                            "reason": f"host_busy:{busy_reason}",
                            "life_state": prev_life_state,
                            "prev_life_state": prev_life_state,
                            "circadian_phase": phase,
                        }
                    if self._last_user_activity_ts > 0 and (now - self._last_user_activity_ts) < cfg["min_idle_mins"] * 60.0:
                        return {
                            "ok": True,
                            "skipped": True,
                            "reason": "user_recently_active",
                            "life_state": prev_life_state,
                            "prev_life_state": prev_life_state,
                            "circadian_phase": phase,
                        }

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
                            cur_state_out = prev_life_state
                            if prev_life_state == "busy_with_owner":
                                rec_state = self._post_busy_recovery_state(
                                    st, phase, int(st.get("energy", 80)), low_budget
                                )
                                self._record_state_transition(
                                    eff_api,
                                    cfg,
                                    st,
                                    rec_state,
                                    "管理员对话结束进入空闲，切回自主作息节奏",
                                    now=now,
                                    write_md=True,
                                )
                                st["pre_busy_state"] = ""
                                self._save_state(eff_api, st)
                                cur_state_out = rec_state
                            return {
                                "ok": True,
                                "skipped": True,
                                "reason": "sleeping_until_next_wake",
                                "life_state": cur_state_out,
                                "prev_life_state": prev_life_state,
                                "circadian_phase": phase,
                            }
                        woke_for_peer = True

                # Check hard daily budget BEFORE touching LLM or popping peer inbox
                if woke_for_peer:
                    planned_req = "peer_bot_chat"
                else:
                    planned_req = requested_activity if requested_activity != "auto" else str(st.get("planned_next_activity") or "auto")

                if (rem_points <= 0 or rem_actions <= 0) and planned_req != "rest_sleep":
                    # Budget exhausted: transition directly to `low_power` (zero-cost sleep until tomorrow, NEVER call LLM!)
                    sleep_secs = _seconds_until_next_midnight(now, cfg["tz_offset_hours"])
                    new_energy = min(100, int(st.get("energy", 80)) + int(_LIFE_STATES["low_power"]["energy_delta"]))
                    st["energy"] = new_energy
                    st["current_activity"] = "rest_sleep"
                    st["planned_next_activity"] = "auto"
                    st["planned_reason"] = "今日自主额度已用完，省电休眠至明日重置"
                    st["next_wake_ts"] = now + sleep_secs
                    st["pre_busy_state"] = ""
                    tr_rec = self._record_state_transition(
                        eff_api,
                        cfg,
                        st,
                        "low_power",
                        "今日自主额度已用完，进入省电控额休眠",
                        now=now,
                        write_md=(st.get("budget_exhausted_logged_date") == today_str),
                    )
                    if st.get("budget_exhausted_logged_date") != today_str:
                        st["budget_exhausted_logged_date"] = today_str
                        self._append_diary_entry(
                            eff_api,
                            cfg,
                            now,
                            activity="rest_sleep",
                            cost=0,
                            summary="今日自主额度已达上限，按控额规则主动进入 0 消耗省电休眠，等待明日重置。",
                            mood=str(st.get("mood") or "平静"),
                            energy=new_energy,
                            liked=[],
                            bookmarked=[],
                            next_plan_text="明日 00:02 重置额度后唤醒",
                            budget_after_text=f"{st['daily_points_used']}/{limits['daily_budget_points']} 点（已达上限）",
                            life_state="low_power",
                            state_transition=tr_rec,
                        )
                    self._save_state(eff_api, st)
                    return {
                        "ok": True,
                        "skipped": not manual,
                        "activity": "rest_sleep",
                        "cost": 0,
                        "reason": "budget_exhausted",
                        "summary": "今日自主额度已达上限，已自动进入 0 消耗省电休眠。",
                        "life_state": "low_power",
                        "prev_life_state": prev_life_state,
                        "circadian_phase": phase,
                    }

                inbox = self._pop_peer_inbox(eff_api)
                peripherals = self._probe_peripherals(eff_api, cfg)
                peers = self._list_registered_peer_bots(eff_api)
                x_state = self._load_x_browse_state(eff_api)
                eff_act, cost, downgrade_note = self._choose_effective_activity(
                    planned_req, st, cfg, limits, peripherals, inbox, dt
                )

                # Multi-bot peripheral lease arbitration BEFORE invoking LLM (idle priority!)
                lease_ttl = float(cfg["action_timeout_secs"]) + 30.0
                if eff_act == "play_phone":
                    ok_a, msg_a, _ = self._acquire_peripheral_lease(
                        eff_api, "android", ttl_secs=lease_ttl, priority="idle", purpose="autonomy:play_phone"
                    )
                    if ok_a:
                        acquired_leases.append("android")
                    else:
                        peripherals["phone_ready"] = False
                        peripherals["phone_reason"] = f"手机租约被占用（{msg_a}）"
                        if peripherals.get("desktop_ready") and rem_points >= int(cfg["activity_costs"].get("browse_x", 2)):
                            ok_d, msg_d, _ = self._acquire_peripheral_lease(
                                eff_api, "desktop", ttl_secs=lease_ttl, priority="idle", purpose="autonomy:browse_x"
                            )
                            if ok_d:
                                acquired_leases.append("desktop")
                                eff_act = "browse_x"
                                cost = int(cfg["activity_costs"].get("browse_x", 2))
                                downgrade_note = f"手机已被其他 Bot 占用（{msg_a}），改用桌面浏览器刷推"
                            else:
                                peripherals["desktop_ready"] = False
                                peripherals["desktop_reason"] = f"桌面租约被占用（{msg_d}）"
                                eff_act = "web_study" if rem_points >= int(cfg["activity_costs"].get("web_study", 2)) else "journal_reflect"
                                cost = int(cfg["activity_costs"].get(eff_act, 1))
                                downgrade_note = f"手机与桌面外设均被占用，改为内部活动（{_ACTIVITY_LABELS.get(eff_act, eff_act)}）"
                        else:
                            eff_act = "web_study" if rem_points >= int(cfg["activity_costs"].get("web_study", 2)) else "journal_reflect"
                            cost = int(cfg["activity_costs"].get(eff_act, 1))
                            downgrade_note = f"手机租约被占用（{msg_a}），降级为内部活动"
                elif eff_act == "browse_x":
                    if peripherals.get("desktop_ready"):
                        ok_d, msg_d, _ = self._acquire_peripheral_lease(
                            eff_api, "desktop", ttl_secs=lease_ttl, priority="idle", purpose="autonomy:browse_x"
                        )
                        if ok_d:
                            acquired_leases.append("desktop")
                        else:
                            peripherals["desktop_ready"] = False
                            peripherals["desktop_reason"] = f"桌面租约被占用（{msg_d}）"
                    if peripherals.get("phone_ready"):
                        ok_a, msg_a, _ = self._acquire_peripheral_lease(
                            eff_api, "android", ttl_secs=lease_ttl, priority="idle", purpose="autonomy:browse_x"
                        )
                        if ok_a:
                            acquired_leases.append("android")
                        else:
                            peripherals["phone_ready"] = False
                            peripherals["phone_reason"] = f"手机租约被占用（{msg_a}）"
                    if not acquired_leases:
                        eff_act = "web_study" if rem_points >= int(cfg["activity_costs"].get("web_study", 2)) else "journal_reflect"
                        cost = int(cfg["activity_costs"].get(eff_act, 1))
                        downgrade_note = "桌面浏览器与手机外设均已被占用，自动降级为内部冲浪/思考"

                # Safety guard in case lease fallback exceeded remaining points under custom activity_costs
                if eff_act != "rest_sleep" and cost > rem_points:
                    eff_act = "rest_sleep"
                    cost = 0
                    downgrade_note = f"剩余额度 {rem_points} 点不足以执行降级活动，自动休眠"

                # Zero-cost rest_sleep branch (no LLM call, restores energy & logs state transition)
                if eff_act == "rest_sleep":
                    wake_mins = max(cfg["min_wake_mins"], min(cfg["max_wake_mins"], 90.0))
                    new_life_state, tr_reason, _ = self._compute_next_life_state(
                        prev_life_state,
                        "rest_sleep",
                        int(st.get("energy", 80)),
                        phase,
                        requested_next_state=None,
                        reason_hint=downgrade_note,
                    )
                    energy_gain = max(5, int(_LIFE_STATES.get(new_life_state, {}).get("energy_delta", 15)))
                    new_energy = min(100, int(st.get("energy", 80)) + energy_gain)
                    st["energy"] = new_energy
                    st["mood"] = "熟睡充能" if new_life_state == "sleeping" else "放松充能"
                    st["current_activity"] = "rest_sleep"
                    st["last_action_ts"] = now
                    st["planned_next_activity"] = "auto"
                    st["planned_reason"] = "休息充电完毕后自己决定下一步"
                    st["next_wake_ts"] = now + wake_mins * 60.0
                    st["pre_busy_state"] = ""
                    tr_rec = self._record_state_transition(
                        eff_api, cfg, st, new_life_state, tr_reason, now=now, write_md=False
                    )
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
                        life_state=new_life_state,
                        state_transition=tr_rec,
                    )
                    self._save_state(eff_api, st)
                    return {
                        "ok": True,
                        "skipped": False,
                        "activity": "rest_sleep",
                        "cost": 0,
                        "summary": rest_summary,
                        "next_wake_mins": wake_mins,
                        "life_state": new_life_state,
                        "prev_life_state": prev_life_state,
                        "circadian_phase": phase,
                        "peripheral_trusted": bool(peripherals.get("peripheral_trusted", True)),
                    }

                prompt = self._build_autonomous_prompt(
                    eff_api, cfg, st, limits, peripherals, eff_act, cost, inbox, peers, dt, x_state=x_state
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
                st["pre_busy_state"] = ""

                plan = _extract_balanced_json(raw_reply) if ok_llm else None
                if not ok_llm or plan is None:
                    fallback_mins = max(cfg["min_wake_mins"], min(cfg["max_wake_mins"], 45.0))
                    new_energy = max(10, int(st.get("energy", 80)) - 5)
                    st["energy"] = new_energy
                    st["next_wake_ts"] = now + fallback_mins * 60.0
                    st["planned_next_activity"] = "auto"
                    st["planned_reason"] = "上次执行异常，稍后重试"
                    err_state, err_tr_reason, _ = self._compute_next_life_state(
                        prev_life_state, eff_act, new_energy, phase, requested_next_state=None, reason_hint="执行异常后稍作休整"
                    )
                    tr_rec = self._record_state_transition(
                        eff_api, cfg, st, err_state, err_tr_reason, now=now, write_md=False
                    )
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
                        energy=new_energy,
                        liked=[],
                        bookmarked=[],
                        next_plan_text=f"约 {int(fallback_mins)} 分钟后再看",
                        budget_after_text=f"{st['daily_points_used']}/{limits['daily_budget_points']} 点",
                        life_state=err_state,
                        state_transition=tr_rec,
                    )
                    self._save_state(eff_api, st)
                    return {
                        "ok": False,
                        "skipped": False,
                        "activity": eff_act,
                        "cost": cost,
                        "reason": "llm_error_or_unparsed",
                        "summary": err_summary,
                        "life_state": err_state,
                        "prev_life_state": prev_life_state,
                        "circadian_phase": phase,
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
                phase_nudge = int(c_info.get("energy_nudge", 0))
                energy = max(5, min(100, int(st.get("energy", 80)) + e_delta + phase_nudge))

                raw_x_ch = str(plan.get("x_channel") or "").strip().lower()
                x_channel = raw_x_ch if raw_x_ch in ("browser", "phone", "none") else "none"
                if eff_act == "browse_x" and x_channel == "none":
                    if "desktop" in acquired_leases and "android" not in acquired_leases:
                        x_channel = "browser"
                    elif "android" in acquired_leases and "desktop" not in acquired_leases:
                        x_channel = "phone"
                if x_channel in ("browser", "phone"):
                    st["last_x_channel"] = x_channel

                raw_liked = plan.get("liked") if isinstance(plan.get("liked"), list) else []
                raw_bookmarked = plan.get("bookmarked") if isinstance(plan.get("bookmarked"), list) else []
                liked = [_scrub_secrets(str(x)).strip()[:140] for x in raw_liked if str(x).strip()][:8]
                bookmarked = [_scrub_secrets(str(x)).strip()[:140] for x in raw_bookmarked if str(x).strip()][:8]

                raw_tb_tids = plan.get("tieba_tids") if isinstance(plan.get("tieba_tids"), list) else []
                raw_tb_forums = plan.get("tieba_forums") if isinstance(plan.get("tieba_forums"), list) else []
                new_tb_tids = [str(x).strip() for x in raw_tb_tids if str(x).strip().isdigit()][:10]
                new_tb_forums: list[str] = []
                for rf in raw_tb_forums[:5]:
                    cf = re.sub(r"\s+", "", _scrub_secrets(str(rf)).strip())
                    if len(cf) > 1 and cf.endswith("吧"):
                        cf = cf[:-1]
                    if cf:
                        new_tb_forums.append(cf[:32])
                if new_tb_tids:
                    st["seen_tieba_tids"] = list(dict.fromkeys([*(st.get("seen_tieba_tids") or []), *new_tb_tids]))[-80:]
                if new_tb_forums:
                    st["tieba_forums"] = list(dict.fromkeys([*(st.get("tieba_forums") or []), *new_tb_forums]))[:30]
                if new_tb_tids or new_tb_forums:
                    self._sync_tieba_state_file(eff_api, add_forums=new_tb_forums, add_tids=new_tb_tids, now=now)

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

                # Compute & validate living state transition
                budget_now_exhausted = (
                    int(st.get("daily_points_used", 0)) >= limits["daily_budget_points"]
                    or int(st.get("daily_actions_used", 0)) >= limits["max_daily_actions"]
                )
                requested_next_state = str(plan.get("next_state") or "").strip().lower() or None
                new_life_state, tr_reason, _ = self._compute_next_life_state(
                    prev_life_state,
                    eff_act,
                    energy,
                    phase,
                    requested_next_state,
                    budget_exhausted=budget_now_exhausted,
                    reason_hint=next_reason,
                )
                tr_rec = self._record_state_transition(
                    eff_api, cfg, st, new_life_state, tr_reason, now=now, write_md=False
                )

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
                    life_state=new_life_state,
                    state_transition=tr_rec,
                    x_channel=x_channel,
                )
                self._save_state(eff_api, st)

                eff_api.logger.info(
                    "autonomy cycle ok act=%s state=%s->%s cost=%d pts=%d/%d next=%s in=%dm xch=%s liked=%d bm=%d peer=%s share=%s",
                    eff_act,
                    prev_life_state,
                    new_life_state,
                    cost,
                    st["daily_points_used"],
                    limits["daily_budget_points"],
                    next_act,
                    int(round(wake_mins)),
                    x_channel,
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
                    "life_state": new_life_state,
                    "prev_life_state": prev_life_state,
                    "circadian_phase": phase,
                    "x_channel": x_channel,
                    "peripheral_trusted": bool(peripherals.get("peripheral_trusted", True)),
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
            for dev in acquired_leases:
                try:
                    self._release_peripheral_lease(eff_api, dev)
                except Exception:
                    pass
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
        now = time.time()
        self._last_user_activity_ts = now

        # Defense-in-depth: NEVER leak Owner's private life diary/status into Guest or Group prompts!
        if not ctx.is_owner_p2p:
            return prompt

        cfg = self._cfg(api)
        with self._lock:
            st = self._load_state(api, cfg, now=now)
            dirty = False
            # Capture verified Owner DM chat_id automatically
            if ctx.chat_id and st.get("owner_dm_chat_id") != ctx.chat_id:
                st["owner_dm_chat_id"] = ctx.chat_id
                dirty = True

            # Transition into `busy_with_owner` (remembering `pre_busy_state`)
            cur_life = str(st.get("life_state") or "waking_up")
            if cur_life != "busy_with_owner":
                st["pre_busy_state"] = cur_life
                self._record_state_transition(
                    api,
                    cfg,
                    st,
                    "busy_with_owner",
                    "管理员发来消息，专心陪管理员干活",
                    now=now,
                    write_md=True,
                )
                dirty = True

            if dirty:
                self._save_state(api, st)

            if not cfg["inject_prompt_hint"]:
                return prompt

            highlights = st.get("recent_highlights") or []
            if not st.get("enabled") and not highlights:
                return prompt

            limits = self._effective_limits(st, cfg)
            dt = _local_dt(now, cfg["tz_offset_hours"])
            c_info = _circadian_info(dt)
            next_desc = _format_next_wake(float(st.get("next_wake_ts") or 0.0), now, cfg["tz_offset_hours"])
            status_word = "运行中" if st.get("enabled") else "已暂停"
            tone_word = "真实活人/允许自然脏话 (raw)" if limits["allow_profanity"] else "自然克制 (clean)"
            lines = [
                "[当前自主闲暇状态（仅管理员私聊可见）]",
                f"- 状态：{status_word} · 作息：{_format_life_state(str(st.get('life_state') or 'busy_with_owner'))} · 昼夜节律：{c_info['emoji']} {c_info['label']} (`{c_info['phase']}`)",
                f"- 心情：{st.get('mood', '平静')} · 精力：{st.get('energy', 80)}/100 · 今日额度：{st.get('daily_points_used', 0)}/{limits['daily_budget_points']} 点 · 语气：{tone_word}",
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
        x_state = self._load_x_browse_state(api)
        dt = _local_dt(now, cfg["tz_offset_hours"])
        c_info = _circadian_info(dt)
        cur_life = str(st.get("life_state") or "waking_up")

        pts_used = int(st.get("daily_points_used", 0))
        pts_cap = limits["daily_budget_points"]
        rem_pts = max(0, pts_cap - pts_used)
        low_tag = " · ⚠️ 省电控额中" if rem_pts <= max(1, int(pts_cap * cfg["low_budget_ratio"])) else ""
        enabled_tag = "🟢 已开启" if st.get("enabled") else "⚪ 已关闭（发 `/life on` 开启）"

        next_act = str(st.get("planned_next_activity") or "auto")
        next_desc = _format_next_wake(float(st.get("next_wake_ts") or 0.0), now, cfg["tz_offset_hours"])
        online_peers = [f"@{p['bot_handle']}" for p in peers if p.get("online")]
        peer_str = "、".join(online_peers) if online_peers else ("无在线伙伴" if not peers else f"共 {len(peers)} 个已注册（当前离线）")

        trust_badge = (
            f"🔓 可信任外设 Bot（{periph.get('trust_reason') or '已授权'}）"
            if periph.get("peripheral_trusted", True)
            else f"🔒 仅内部 Bot（{periph.get('trust_reason') or _INTERNAL_ONLY_LOCK_REASON}）"
        )
        tone_badge = "🔥 真实活人 / 允许脏话 (`raw`)" if limits["allow_profanity"] else "🫧 干净克制 (`clean`)"

        lines = [
            f"**自主闲暇状态**：{enabled_tag}",
            f"- 作息状态：{_format_life_state(cur_life)} · 昼夜节律：{c_info['emoji']} {c_info['label']} (`{c_info['phase']}`)",
            f"- 心情与精力：{st.get('mood', '平静')} · 精力 `{_format_energy_bar(int(st.get('energy', 80)))}`",
            f"- 说话风格：{tone_badge}（`/life tone raw|clean` 切换）",
            f"- 外设信任：{trust_badge}",
            f"- 今日额度：`{pts_used} / {pts_cap}` 点（剩余 `{rem_pts}` 点{low_tag}）· 活动 `{st.get('daily_actions_used', 0)} / {limits['max_daily_actions']}` 次",
            f"- 社交额度：同机 Bot 交流 `{st.get('daily_peer_chats_used', 0)} / {limits['max_daily_peer_chats']}` 次 · 主动找管理员 `{st.get('daily_owner_shares_used', 0)} / {limits['max_daily_owner_shares']}` 次",
            f"- 下次自定唤醒：{next_desc} → `{_ACTIVITY_LABELS.get(next_act, next_act)}`（理由：{st.get('planned_reason') or '自主安排'}）",
            f"- 外设状态：桌面浏览器={'✅' if periph.get('desktop_ready') else '⚪'}（{periph.get('desktop_reason')}） · 手机={'✅' if periph.get('phone_ready') else '⚪'}（{periph.get('phone_reason')}）",
            f"- 同机伙伴：{peer_str}（待读留言 `{unread}` 条）",
            f"- 今日点赞 `{len(st.get('today_liked') or [])}` 条 · 收藏 `{len(st.get('today_bookmarked') or [])}` 条",
            "- 红线防护：仅允许浏览/点赞/收藏 & 同机 Bot 交流，严禁私联任何陌生人类",
        ]
        if x_state.get("exists"):
            xh = f"`@{x_state['bot_x_handle']}`" if x_state.get("bot_x_handle") else "未绑定"
            lines.append(
                f"- X 双通道：专用号 {xh} · 浏览器登录={'✅' if x_state['browser_logged_in'] else '⚪'} · 手机登录={'✅' if x_state['phone_logged_in'] else '⚪'} · 偏好=`{x_state['preferred_channel']}`"
            )
        if periph.get("tieba_ready"):
            tb_st = self._load_tieba_state(api, st)
            tb_favs = "、".join(f"`{x}吧`" for x in tb_st["favorite_forums"][:6]) if tb_st["favorite_forums"] else "自由选吧"
            lines.append(
                f"- 贴吧空闲浏览：✅ 已就绪（`1 pt` · 不占外设）· 常逛：{tb_favs} · 已看去重 `{len(tb_st['seen_tids'])}` 贴"
            )
        if cfg["preferred_backend"] or cfg["preferred_model"]:
            lines.append(
                f"- 专用路由：backend=`{cfg['preferred_backend'] or '默认'}` · model=`{cfg['preferred_model'] or '默认'}`"
            )
        return "\n".join(lines)

    def _format_rhythm(self, api: PluginAPI, cfg: dict[str, Any], st: dict[str, Any], now: float) -> str:
        dt = _local_dt(now, cfg["tz_offset_hours"])
        today_str = dt.strftime("%Y-%m-%d")
        c_info = _circadian_info(dt)
        cur_life = str(st.get("life_state") or "waking_up")
        if cur_life not in _LIFE_STATES:
            cur_life = "waking_up"
        cur_meta = _LIFE_STATES[cur_life]
        energy = int(st.get("energy", 80))

        allowed_next = [s for s in _STATE_TRANSITIONS.get(cur_life, ()) if s != cur_life]
        allowed_str = "、".join(_format_life_state(s) for s in allowed_next) if allowed_next else "（无）"

        ledger = self._load_day_ledger(api, today_str)
        transitions = [t for t in (ledger.get("state_transitions") or []) if isinstance(t, dict)]
        if not transitions:
            transitions = [t for t in (st.get("state_transitions") or []) if isinstance(t, dict)]

        nudge = int(c_info.get("energy_nudge", 0))
        nudge_str = f"{nudge:+d}" if nudge != 0 else "0"
        lines = [
            "**作息状态与昼夜节律**",
            f"- 昼夜节律：{c_info['emoji']} **{c_info['label']}** (`{c_info['phase']}` · {c_info['hours']}) · 节律精力微调 `{nudge_str}`",
            f"  - 氛围：{c_info['vibe']}",
            f"- 当前状态：{_format_life_state(cur_life)}（{cur_meta['desc']}）",
            f"- 精力槽：`{_format_energy_bar(energy)}` · 心情：{st.get('mood', '平静')}",
            f"- 允许流转的下一状态：{allowed_str}",
        ]
        if st.get("pre_busy_state"):
            lines.append(f"- 切入陪管理员前状态：{_format_life_state(str(st['pre_busy_state']))}")
        lines.append("")
        lines.append(f"**今日状态流转时间线（{today_str}）**")
        if transitions:
            for t in transitions[-20:]:
                lines.append(
                    f"- `{t.get('time', '--:--')}` `{t.get('from', '?')}` → `{t.get('to', '?')}`（{t.get('reason', '自然流转')}）"
                )
        else:
            lines.append("- （今日暂无状态流转记录）")
        return "\n".join(lines)

    def _handle_trust_command(self, api: PluginAPI, parts: list[str]) -> tuple[bool, str, str]:
        pt = self._import_peripheral_trust()
        action = parts[2].strip().lower() if len(parts) >= 3 else "list"

        if action in ("list", "ls", "status", ""):
            if pt is None:
                trusted, reason = self._check_peripheral_trust(api)
                badge = "🔓 可信任外设 Bot" if trusted else "🔒 仅内部 Bot"
                return (
                    True,
                    f"**多 Bot 外设信任状态**（`peripheral_trust` 模块未加载，使用本地回退）\n"
                    f"- 当前 Bot `@{self._self_bot_handle(api)}`：{badge}（{reason}）",
                    "外设信任状态",
                )
            info = pt.list_trusted_bots(bus=api.group_bus)
            enforced = bool(info.get("enforced", False))
            trusted_set = {str(x).strip().lower() for x in (info.get("trusted_bots") or []) if str(x).strip()}
            all_bots = info.get("all_bots") or []
            self_h = str(info.get("self_handle") or self._self_bot_handle(api)).strip().lower()
            self_trusted = bool(info.get("self_trusted", False))
            self_reason = str(info.get("self_reason") or "")

            self_badge = "🔓 可信任外设 Bot" if self_trusted else "🔒 仅内部 Bot"
            policy_desc = "已开启白名单限制 (`enforced=true`)" if enforced else "按本机/多 Bot 默认策略"
            lines = [
                f"**多 Bot 外部设备信任管理**（策略：{policy_desc}）",
                f"- 当前本机 Bot：`@{self_h}` → **{self_badge}**（{self_reason}）",
            ]

            seen: set[str] = set()
            bot_rows: list[str] = []
            for b in all_bots:
                if not isinstance(b, dict):
                    continue
                h = str(b.get("bot_handle") or "").strip().lower()
                if not h or h in seen:
                    continue
                seen.add(h)
                name = str(b.get("bot_name") or h)
                if enforced or trusted_set:
                    is_t = h in trusted_set
                elif h == self_h:
                    is_t = self_trusted
                else:
                    is_t = pt.is_bot_trusted_for_peripherals(h, bus=api.group_bus)[0]
                badge = "🔓 可信任外设 Bot" if is_t else "🔒 仅内部 Bot"
                bot_rows.append(f"- `@{h}`（{name}）→ {badge}")
            for h in sorted(trusted_set):
                if h not in seen:
                    seen.add(h)
                    bot_rows.append(f"- `@{h}` → 🔓 可信任外设 Bot（白名单已授权）")
            if bot_rows:
                lines.append("\n**已登记 Bot 外设权限**")
                lines.extend(bot_rows)
            else:
                lines.append("- （`group_bus` 暂未登记其他 Bot）")

            d_lease = self._get_peripheral_lease(api, "desktop")
            a_lease = self._get_peripheral_lease(api, "android")
            d_str = f"@{d_lease.get('bot_handle')} ({d_lease.get('priority')})" if d_lease else "空闲"
            a_str = f"@{a_lease.get('bot_handle')} ({a_lease.get('priority')})" if a_lease else "空闲"
            lines.append(f"\n- 当前硬件租约：桌面=`{d_str}` · 手机=`{a_str}`")
            lines.append("- 管理命令：`/life trust add <bot_handle>` · `/life trust remove <bot_handle>`")
            return True, "\n".join(lines), "外设信任列表"

        if action in ("add", "grant", "allow"):
            if len(parts) < 4 or not parts[3].strip():
                return True, "用法：`/life trust add <bot_handle>`", "参数提示"
            if pt is None:
                return True, "⚠️ `gravbox.peripheral_trust` 模块不可用，无法更新共享信任策略。", "外设信任管理"
            target = parts[3].strip().lstrip("@")
            ok, msg = pt.grant_peripheral_trust(target, bus=api.group_bus)
            return True, (f"✅ 🔓 {msg}" if ok else f"⚠️ {msg}"), "外设信任已更新"

        if action in ("remove", "rm", "del", "revoke", "deny"):
            if len(parts) < 4 or not parts[3].strip():
                return True, "用法：`/life trust remove <bot_handle>`", "参数提示"
            if pt is None:
                return True, "⚠️ `gravbox.peripheral_trust` 模块不可用，无法更新共享信任策略。", "外设信任管理"
            target = parts[3].strip().lstrip("@")
            ok, msg = pt.revoke_peripheral_trust(target, bus=api.group_bus)
            return True, (f"✅ 🔒 {msg}" if ok else f"⚠️ {msg}"), "外设信任已更新"

        return True, "用法：`/life trust [list|add <bot_handle>|remove <bot_handle>]`", "参数提示"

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

        if sub in ("rhythm", "state", "states", "schedule"):
            return True, self._format_rhythm(api, cfg, st, now), "作息与昼夜节律"

        if sub == "trust":
            return self._handle_trust_command(api, parts)

        if sub == "tone":
            mode = parts[2].strip().lower() if len(parts) >= 3 else ""
            if not mode:
                limits = self._effective_limits(st, cfg)
                cur = "raw（真实活人感 / 允许自然脏话与口癖）" if limits["allow_profanity"] else "clean（自然克制 / 不说脏话）"
                return (
                    True,
                    f"**当前自主表达风格**：{cur}\n"
                    "切换用法：`/life tone raw`（允许脏话口癖）或 `/life tone clean`（干净克制）",
                    "表达风格",
                )
            if mode in ("raw", "profanity", "natural", "unfiltered", "on", "脏话", "自然"):
                with self._lock:
                    st = self._load_state(api, cfg, now=now)
                    st["allow_profanity_override"] = True
                    self._save_state(api, st)
                return (
                    True,
                    "✅ 已切换为 **`raw` 真实活人风格**（日记、伙伴唠嗑和分享允许自然口癖与脏话，绝不端着AI腔；安全红线保持 100% 锁定）。",
                    "表达风格已更新",
                )
            if mode in ("clean", "polite", "off", "干净", "克制"):
                with self._lock:
                    st = self._load_state(api, cfg, now=now)
                    st["allow_profanity_override"] = False
                    self._save_state(api, st)
                return True, "✅ 已切换为 **`clean` 干净克制风格**（自然友好、不使用脏话）。", "表达风格已更新"
            if mode in ("default", "reset"):
                with self._lock:
                    st = self._load_state(api, cfg, now=now)
                    st["allow_profanity_override"] = None
                    self._save_state(api, st)
                eff = "raw" if cfg["allow_profanity"] else "clean"
                return True, f"✅ 已恢复配置默认风格（`{eff}`）。", "表达风格已重置"
            return True, "用法：`/life tone [raw|clean]`", "参数提示"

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
                opts = "auto | x | tieba | phone | study | peer | reflect | rest"
                return True, f"未知活动类型：`{req_act}`\n支持：`{opts}`", "参数提示"
            res = self.run_cycle(api=api, requested_activity=req_act, manual=True, now_override=now)
            act_lbl = _ACTIVITY_LABELS.get(str(res.get("activity") or req_act), req_act)
            lines = [
                f"**本次活动**：{act_lbl}（消耗 `{res.get('cost', 0)}` 点）",
                f"- 记录：{res.get('summary') or res.get('reason') or '完成'}",
            ]
            if res.get("life_state"):
                prev_ls = res.get("prev_life_state")
                cur_ls = res["life_state"]
                if prev_ls and prev_ls != cur_ls:
                    lines.append(f"- 🔀 状态流转：`{prev_ls}` → {_format_life_state(cur_ls)}")
                else:
                    lines.append(f"- 🧭 当前状态：{_format_life_state(cur_ls)}")
            if res.get("x_channel") in ("browser", "phone"):
                ch_lbl = "图形浏览器" if res["x_channel"] == "browser" else "配对手机"
                lines.append(f"- 📡 X 通道：{ch_lbl} (`{res['x_channel']}`)")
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
