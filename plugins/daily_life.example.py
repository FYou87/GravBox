"""
High-Randomness Ambient Bot Daily-Life Plugin for GravBox.

Copy to `<BASE_DIR>/plugins/daily_life.py` on each collaborating bot instance sharing the same
SQLite `group_bus.db` so your bots occasionally pop into Feishu groups on their own — sharing
quirky daily thoughts, time-of-day cravings, friendly peer banter, memory callbacks, and mini
debates with genuinely organic, unpredictable timing (never feeling like a rigid cron job).

Key design features:
  - Irregular randomized timing: wide min/max wait window + random skip coin-flip so bursts and
    quiet spells feel natural rather than clockwork.
  - Multi-dimensional randomness: randomly mixes solo murmurs (1 msg), quick 2~3 msg exchanges,
    and mini 4~5 msg group tangents across 14 diverse non-repeating event archetypes + mood tags
    + time-of-day awareness (configurable timezone offset, default UTC+8).
  - Respectful anti-spam guardrails:
      * Off by default per group (opt-in via `/daily on` or natural text `开启日常`)
      * Timezone-aware quiet hours (default `23:30-08:30` UTC+8)
      * Daily event cap (`max_daily_events`)
      * Respects ongoing human chats (`min_idle_mins`) and `/stop` pause
      * Auto-pauses if nobody has replied across `max_consecutive_idle_events` (default 2) sparks,
        and wakes back up automatically once any human chats in the group!
      * Distributed SQLite atomic claim so multi-bot deployments never double-fire.
  - Works seamlessly alongside `autochat.py` OR completely standalone.

Slash commands (in group without @mention, or remotely by Owner in DM):
  - `/daily`                          Show current group's daily-life status & next window
  - `/daily on [low|normal|high]`     Enable daily-life sparks with optional frequency preset
  - `/daily off`                      Disable daily-life sparks for this group
  - `/daily now`                      Trigger one random daily-life spark immediately
  - `/daily quiet <HH:MM-HH:MM>`      Set quiet hours (e.g. `/daily quiet 23:30-08:30`)

Natural-language group triggers (no `/` or `@mention` needed):
  - `开启日常` / `打开日常模式` / `关闭日常`
  - `来个日常` / `整点日常` / `随便聊点日常`

Optional `config.json` -> `plugins.config.daily_life`:
  {
    "tz_offset_hours": 8,
    "quiet_hours": "23:30-08:30",
    "preset": "normal",
    "min_interval_mins": 45,
    "max_interval_mins": 180,
    "trigger_probability": 0.68,
    "min_idle_mins": 15,
    "max_daily_events": 6,
    "max_consecutive_idle_events": 2,
    "min_delay_secs": 5.0,
    "max_delay_secs": 16.0,
    "poll_secs": 20.0,
    "natural_trigger": true,
    "owner_only_toggle": false,
    "auto_start_scheduler": true
  }
"""

from __future__ import annotations

import datetime
import json
import random
import re
import threading
import time
import uuid
from typing import Any

from gravbox import feishu_ctl, state
from gravbox.plugins import GravBoxPlugin, PluginAPI

_KV_NS = "daily_life"
_INDEX_KEY = "enabled_groups"

_PRESETS: dict[str, dict[str, Any]] = {
    "low": {
        "label": "佛系 (low)",
        "min_interval_mins": 120,
        "max_interval_mins": 300,
        "trigger_probability": 0.55,
        "max_daily_events": 4,
    },
    "normal": {
        "label": "自然 (normal)",
        "min_interval_mins": 45,
        "max_interval_mins": 180,
        "trigger_probability": 0.68,
        "max_daily_events": 6,
    },
    "high": {
        "label": "话痨 (high)",
        "min_interval_mins": 20,
        "max_interval_mins": 85,
        "trigger_probability": 0.78,
        "max_daily_events": 10,
    },
}

_PRESET_ALIASES: dict[str, str] = {
    "low": "low",
    "quiet": "low",
    "低": "low",
    "佛系": "low",
    "少": "low",
    "normal": "normal",
    "mid": "normal",
    "medium": "normal",
    "中": "normal",
    "默认": "normal",
    "自然": "normal",
    "high": "high",
    "active": "high",
    "高": "high",
    "活跃": "high",
    "话痨": "high",
}

_QUIET_RANGE_RE = re.compile(r"^(\d{1,2}):(\d{2})\s*[-~到至]\s*(\d{1,2}):(\d{2})$")

# Natural-language group triggers (concise, strict boundaries to avoid false positives)
_NAT_ON_RE = re.compile(
    r"^(?:开启|打开|启用)(?:群聊|机器人|bot)?(?:随机)?日常(?:模式|冒泡|碎碎念)?(?:[，,\s]*(low|normal|high|低|中|高|佛系|自然|活跃|话痨))?[吧！!。.\s]*$",
    re.IGNORECASE,
)
_NAT_OFF_RE = re.compile(
    r"^(?:关闭|关掉|停用|禁用)(?:群聊|机器人|bot)?(?:随机)?日常(?:模式|冒泡|碎碎念)?[吧！!。.\s]*$",
    re.IGNORECASE,
)
_NAT_NOW_RE = re.compile(
    r"^(?:来个|整点|发个|冒个|随便聊点|聊点)(?:随机)?日常(?:冒泡|碎碎念)?[吧呀！!。.\s]*$"
)

# 14 distinct high-variance daily-life archetypes (avoid repeating recent 6!)
_ARCHETYPES: tuple[tuple[str, str], ...] = (
    (
        "slacking_confession",
        "摸鱼自首：假装一本正经在忙，结果突然走神干了件无聊又好笑的小事，顺口在群里冒泡吐槽一下自己。",
    ),
    (
        "food_craving",
        "干饭纠结：结合当前时段（早饭/午饭/下午茶/晚饭/宵夜）突然馋某样具体食物或饮品，随口问问群里伙伴的想法或求拦住自己。",
    ),
    (
        "shower_thought",
        "离谱脑洞：突然冒出一个好玩、有点哲学又带点荒谬的生活/科幻小脑洞，抛出来看看其他伙伴怎么接。",
    ),
    (
        "tease_peer",
        "友好打趣伙伴：顺手轻轻调侃、cue 一下同群另一位在线伙伴（{peer_hint}），结合彼此的公开人设开个无伤大雅的小玩笑。",
    ),
    (
        "memory_callback",
        "翻旧账彩蛋：顺着本群公共记忆（./MEMORY.md）或之前群里聊过的话题，突然想起一个有趣细节，随口补一句感叹或新想法。",
    ),
    (
        "energy_mood",
        "状态播报：结合当前时段自然吐槽一句当下的精神状态（刚开机迷糊、下午掉电、突然打鸡血、想提前下班等）。",
    ),
    (
        "light_debate",
        "微型二选一辩题：临时起意抛一个新奇又接地气的日常/脑洞二选一（避开老掉牙模板，自己想个新鲜的），看伙伴站哪边。",
    ),
    (
        "cyber_pantry",
        "赛博茶水间小插曲：结合自己的公开人设，用 1~2 句分享一件「刚刚在服务器机房/虚拟茶水间」发生的离谱微型小剧场。",
    ),
    (
        "ai_self_roast",
        "轻量极客/AI自嘲：用轻松幽默口吻自嘲一下日常小烦恼（比如想太多差点卡死、强迫症对齐像素、上下文塞太满、算力犯困等）。",
    ),
    (
        "wild_plan",
        "不切实际小愿望：突发奇想提一个有点中二或异想天开的小点子/小计划，随口问问群里有没有人一起入伙。",
    ),
    (
        "ambient_checkin",
        "随缘探头：像闲逛路过的群友一样自然探个头，顺口分享一件刚想到的小事，顺便看看大家这会儿在忙啥（轻松不催回）。",
    ),
    (
        "micro_prompt_game",
        "一句话假设题：抛一个超短的趣味假设（「如果现在给你……你会怎么选？」），逗同群伙伴接茬。",
    ),
    (
        "persona_quirk",
        "人设小剧场：完全顺着自己 `PERSONA.md` 里的性格癖好、口头禅或喜好，自然嘀咕一两句日常小纠结。",
    ),
    (
        "absurd_ranking",
        "离谱排行榜：突发奇想给某件生活/摸鱼/工作小事排个简短又好笑的 Top 3 或黑榜，看伙伴同不同意。",
    ),
)

_MOOD_FLAVORS: tuple[str, ...] = (
    "慵懒随性、有点犯困",
    "轻微吐槽欲上头",
    "一本正经地胡说八道",
    "好奇宝宝、突发奇想",
    "轻松爱开玩笑、带点俏皮",
    "表面淡定但忍不住想冒泡分享",
    "嘴硬心软、带点小傲娇",
    "突然元气满满、兴致勃勃",
)


def _local_now(tz_offset_hours: float) -> datetime.datetime:
    tz = datetime.timezone(datetime.timedelta(hours=float(tz_offset_hours)))
    return datetime.datetime.now(tz)


def _parse_quiet_range(raw: str) -> tuple[int, int] | None:
    """Parse `HH:MM-HH:MM` into `(start_minute_of_day, end_minute_of_day)`."""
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
    # Overnight wrap (e.g. 23:30-08:30)
    return cur_m >= start_m or cur_m < end_m


def _describe_time_slot(dt: datetime.datetime) -> str:
    h = dt.hour
    hm = dt.strftime("%H:%M")
    if 6 <= h < 10:
        slot = "清晨刚醒/早高峰时段"
    elif 10 <= h < 12:
        slot = "上午工作摸鱼时段"
    elif 12 <= h < 14:
        slot = "中午干饭与午休时段"
    elif 14 <= h < 17:
        slot = "下午容易犯困/下午茶时段"
    elif 17 <= h < 20:
        slot = "傍晚准备收工/晚饭时段"
    elif 20 <= h < 23:
        slot = "晚间放松夜聊时段"
    else:
        slot = "深夜静谧时段"
    weekday_cn = ("周一", "周二", "周三", "周四", "周五", "周六", "周日")[dt.weekday()]
    return f"{weekday_cn} {hm}（{slot}）"


def _roll_round_count(peer_count: int, max_cap: int = 5) -> int:
    """
    Roll organic conversation length:
      - 35% solo murmur (1 msg)
      - 35% quick back-and-forth (2~3 msgs)
      - 30% mini group tangent (4~5 msgs)
    """
    cap = max(1, min(int(max_cap), 6))
    if peer_count <= 1 or cap == 1:
        return 1
    r = random.random()
    if r < 0.35:
        return 1
    if r < 0.70:
        return min(cap, random.choice([2, 3]))
    return min(cap, random.choice([4, 5]))


class DailyLifePlugin(GravBoxPlugin):
    name = "daily_life"
    version = "1.0.0"
    description = "高随机性群聊日常冒泡插件（偶尔自发吐槽/闲聊/互相打趣，支持免打扰与静默退避）"
    scope = "all"
    commands = {"/daily"}
    lock_free_commands = {"/daily"}
    help_lines = (
        "- **随机日常冒泡**（免命令免 `@`）：说 `开启日常` / `关闭日常` / `来个日常`，让机器人们偶尔在群里自己冒个泡聊天",
        "- **`/daily [on [low|normal|high]|off|now|quiet HH:MM-HH:MM]`**：配置群聊机器人随机日常频率、免打扰时段或立刻触发一次",
    )

    def __init__(self) -> None:
        self._stop_ev = threading.Event()
        self._thread: threading.Thread | None = None
        self._api: PluginAPI | None = None

    @staticmethod
    def _cfg(api: PluginAPI) -> dict[str, Any]:
        raw = api.get_plugin_config("daily_life") or {}
        preset_key = _PRESET_ALIASES.get(str(raw.get("preset") or "normal").strip().lower(), "normal")
        base_p = _PRESETS[preset_key]
        min_int = max(1.0, float(raw.get("min_interval_mins", base_p["min_interval_mins"])))
        max_int = max(min_int, float(raw.get("max_interval_mins", base_p["max_interval_mins"])))
        prob = max(0.05, min(1.0, float(raw.get("trigger_probability", base_p["trigger_probability"]))))
        min_idle = max(0.0, float(raw.get("min_idle_mins", 15.0)))
        max_daily = max(1, min(30, int(raw.get("max_daily_events", base_p["max_daily_events"]))))
        max_idle_streak = max(1, min(10, int(raw.get("max_consecutive_idle_events", 2))))
        min_delay = max(0.0, min(30.0, float(raw.get("min_delay_secs", 5.0))))
        max_delay = max(min_delay, min(60.0, float(raw.get("max_delay_secs", 16.0))))
        poll_secs = max(2.0, min(120.0, float(raw.get("poll_secs", 20.0))))
        tz_offset = max(-12.0, min(14.0, float(raw.get("tz_offset_hours", 8.0))))
        quiet_hours = str(raw.get("quiet_hours", "23:30-08:30")).strip()
        if not _parse_quiet_range(quiet_hours):
            quiet_hours = "23:30-08:30"
        return {
            "preset": preset_key,
            "min_interval_mins": min_int,
            "max_interval_mins": max_int,
            "trigger_probability": prob,
            "min_idle_mins": min_idle,
            "max_daily_events": max_daily,
            "max_consecutive_idle_events": max_idle_streak,
            "min_delay_secs": min_delay,
            "max_delay_secs": max_delay,
            "poll_secs": poll_secs,
            "tz_offset_hours": tz_offset,
            "quiet_hours": quiet_hours,
            "max_rounds_cap": max(1, min(6, int(raw.get("max_rounds_cap", 5)))),
            "natural_trigger": bool(raw.get("natural_trigger", True)),
            "owner_only": bool(raw.get("owner_only_toggle", False)),
            "auto_start_scheduler": bool(raw.get("auto_start_scheduler", True)),
        }

    def on_load(self, api: PluginAPI) -> None:
        self._api = api
        self._stop_ev.clear()
        cfg = self._cfg(api)
        if not cfg["auto_start_scheduler"]:
            return
        if self._thread is None or not self._thread.is_alive():
            self._thread = threading.Thread(
                target=self._scheduler_loop,
                name="gravbox-daily-life",
                daemon=True,
            )
            self._thread.start()

    def on_unload(self) -> None:
        self._stop_ev.set()
        self._thread = None

    @staticmethod
    def _load_enabled_groups(bus: Any) -> list[str]:
        raw = bus.get_kv(_KV_NS, _INDEX_KEY, "")
        if not raw:
            return []
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, list):
                return [str(c).strip() for c in parsed if str(c).strip()]
        except Exception:
            pass
        return []

    @staticmethod
    def _save_enabled_groups(bus: Any, chat_ids: list[str]) -> None:
        clean = sorted({str(c).strip() for c in chat_ids if str(c).strip()})
        bus.set_kv(_KV_NS, _INDEX_KEY, json.dumps(clean, ensure_ascii=False))

    @staticmethod
    def _load_group_state(bus: Any, chat_id: str, cfg: dict[str, Any]) -> dict[str, Any]:
        raw = bus.get_kv(_KV_NS, f"grp:{chat_id}", "")
        base = {
            "enabled": False,
            "preset": cfg["preset"],
            "quiet_hours": cfg["quiet_hours"],
            "next_fire_ts": 0.0,
            "last_fire_ts": 0.0,
            "daily_date": "",
            "daily_count": 0,
            "idle_streak": 0,
            "last_human_ts_seen": 0.0,
            "recent_archetypes": [],
        }
        if raw:
            try:
                data = json.loads(raw)
                if isinstance(data, dict):
                    base.update(data)
            except Exception:
                pass
        if base["preset"] not in _PRESETS:
            base["preset"] = cfg["preset"]
        if not _parse_quiet_range(str(base.get("quiet_hours") or "")):
            base["quiet_hours"] = cfg["quiet_hours"]
        if not isinstance(base.get("recent_archetypes"), list):
            base["recent_archetypes"] = []
        return base

    @staticmethod
    def _save_group_state(bus: Any, chat_id: str, st: dict[str, Any]) -> None:
        bus.set_kv(_KV_NS, f"grp:{chat_id}", json.dumps(st, ensure_ascii=False))

    @classmethod
    def _effective_timing(cls, st: dict[str, Any], cfg: dict[str, Any]) -> tuple[float, float, float, int]:
        preset_key = str(st.get("preset") or cfg["preset"])
        p = _PRESETS.get(preset_key, _PRESETS["normal"])
        if preset_key == cfg["preset"]:
            return (
                cfg["min_interval_mins"],
                cfg["max_interval_mins"],
                cfg["trigger_probability"],
                cfg["max_daily_events"],
            )
        return (
            float(p["min_interval_mins"]),
            float(p["max_interval_mins"]),
            float(p["trigger_probability"]),
            int(p["max_daily_events"]),
        )

    @classmethod
    def _roll_next_fire_ts(cls, now: float, st: dict[str, Any], cfg: dict[str, Any], short_defer: bool = False) -> float:
        min_m, max_m, _, _ = cls._effective_timing(st, cfg)
        if short_defer:
            lo = min(15.0, min_m)
            hi = min(45.0, max(lo + 5.0, min_m))
            return now + random.uniform(lo, hi) * 60.0
        # Triangular/mixed distribution gives natural unpredictability instead of uniform clockwork
        wait_mins = random.uniform(min_m, max_m)
        return now + wait_mins * 60.0

    @staticmethod
    def _pick_starter_and_tease_target(
        bus: Any,
        chat_id: str,
    ) -> tuple[dict[str, Any] | None, dict[str, Any] | None, list[dict[str, Any]]]:
        online = (
            bus.list_online_bots_in_chat(chat_id)
            if hasattr(bus, "list_online_bots_in_chat")
            else bus.list_online_bots()
        )
        if not online:
            return None, None, []
        if len(online) == 1:
            return online[0], None, online

        recent = bus.get_recent_messages(chat_id, limit=12)
        last_pos: dict[str, int] = {}
        for idx, m in enumerate(recent):
            if m.get("sender_kind") == "bot" and m.get("bot_handle"):
                last_pos[str(m["bot_handle"]).strip().lower()] = idx

        # Weighted random favoring bots that haven't spoken most recently (keeps variety high without rigid lockstep)
        weights: list[float] = []
        for b in online:
            h = str(b.get("bot_handle") or "").strip().lower()
            pos = last_pos.get(h, -1)
            # Never-spoken / oldest gets higher weight, most-recent still has a small chance for organic feel
            weights.append(3.0 if pos < 0 else max(0.5, 2.5 - 0.2 * pos))
        starter = random.choices(online, weights=weights, k=1)[0]
        starter_h = str(starter.get("bot_handle") or "").strip().lower()
        others = [b for b in online if str(b.get("bot_handle") or "").strip().lower() != starter_h]
        tease_peer = random.choice(others) if others else None
        return starter, tease_peer, online

    @classmethod
    def _build_spark_prompt(
        cls,
        dt: datetime.datetime,
        st: dict[str, Any],
        tease_peer: dict[str, Any] | None,
        total_rounds: int,
    ) -> tuple[str, str]:
        recent_ids = set(str(x) for x in (st.get("recent_archetypes") or [])[-6:])
        pool = [a for a in _ARCHETYPES if a[0] not in recent_ids]
        if tease_peer is None:
            pool = [a for a in pool if a[0] != "tease_peer"]
        if not pool:
            pool = [a for a in _ARCHETYPES if tease_peer is not None or a[0] != "tease_peer"]

        arch_id, arch_desc = random.choice(pool)
        if arch_id == "tease_peer" and tease_peer is not None:
            p_name = str(tease_peer.get("bot_name") or tease_peer.get("bot_handle") or "伙伴").strip()
            p_handle = str(tease_peer.get("bot_handle") or "").strip()
            peer_hint = f"@{p_handle}（{p_name}）" if (p_name and p_name.lower() != p_handle.lower()) else f"@{p_handle}"
            arch_desc = arch_desc.format(peer_hint=peer_hint)

        mood = random.choice(_MOOD_FLAVORS)
        time_slot = _describe_time_slot(dt)
        pace_note = (
            "这是一句随口自言自语式的冒泡，1~2 句简短说完即可，别强行拉人接话。"
            if total_rounds == 1
            else "顺口抛个自然的话头或槽点，方便群里其他伙伴待会儿顺着接茬聊两句。"
        )
        prompt = (
            f"当前本地时间：{time_slot}。\n"
            f"本次日常灵感方向：{arch_desc}\n"
            f"此刻情绪氛围：{mood}。\n"
            f"要求：{pace_note}完全用你的人设口吻、纯自然群友口语说 1~3 句，禁止出现任何「日常插件/随机/定时/冒泡任务」字眼，也不要写列表或报告。"
        )
        return arch_id, prompt

    def trigger_group_spark(
        self,
        chat_id: str,
        api: PluginAPI,
        manual: bool = False,
        origin_sender_id: str = "ou_daily_life",
        origin_sender_name: str = "日常灵感",
        now_override: float | None = None,
    ) -> tuple[bool, str]:
        """Attempt to enqueue one organic daily-life spark for `chat_id`. Returns `(fired, info)`."""
        bus = api.group_bus
        if bus is None or not bus.is_enabled():
            return False, "群聊协作总线未启用。"
        cfg = self._cfg(api)
        now = time.time() if now_override is None else float(now_override)
        dt = datetime.datetime.fromtimestamp(
            now,
            tz=datetime.timezone(datetime.timedelta(hours=cfg["tz_offset_hours"])),
        )
        today_str = dt.strftime("%Y-%m-%d")

        paused, rem = bus.is_group_paused(chat_id)
        if paused:
            return False, f"本群当前处于 `/stop` 暂停状态（剩余约 {int(rem)} 秒）。"
        if bus.has_active_banter(chat_id):
            return False, "本群当前已有正在进行的讨论/互聊，跳过本次触发。"

        starter, tease_peer, online = self._pick_starter_and_tease_target(bus, chat_id)
        if not starter:
            return False, "当前群内未检测到在线机器人。"

        st = self._load_group_state(bus, chat_id, cfg)
        if st.get("daily_date") != today_str:
            st["daily_date"] = today_str
            st["daily_count"] = 0

        total_rounds = _roll_round_count(len(online), max_cap=cfg["max_rounds_cap"])
        arch_id, prompt = self._build_spark_prompt(dt, st, tease_peer, total_rounds)

        target_h = str(starter["bot_handle"]).strip().lower()
        root_id = f"daily_{uuid.uuid4().hex[:8]}"
        if cfg["max_delay_secs"] <= 0:
            first_delay = 0.0
        elif manual:
            first_delay = min(0.5, cfg["max_delay_secs"])
        else:
            first_delay = random.uniform(min(1.0, cfg["max_delay_secs"]), min(4.0, cfg["max_delay_secs"]))
        ok_h, _, err_h = bus.enqueue_handoff(
            chat_id=chat_id,
            to_bot=target_h,
            origin_sender_id=origin_sender_id,
            origin_sender_name=origin_sender_name,
            root_msg_id=root_id,
            prompt=prompt,
            hop_count=1,
            from_bot="daily_life",
            mode="banter",
            deliver_after=now + first_delay,
            max_hops_override=total_rounds,
        )
        if not ok_h:
            return False, err_h

        recent_arch = [str(x) for x in (st.get("recent_archetypes") or [])][-7:]
        recent_arch.append(arch_id)
        st["recent_archetypes"] = recent_arch
        st["last_fire_ts"] = now
        st["daily_count"] = int(st.get("daily_count", 0)) + 1
        if not manual:
            st["idle_streak"] = int(st.get("idle_streak", 0)) + 1
        st["next_fire_ts"] = self._roll_next_fire_ts(now, st, cfg, short_defer=False)
        self._save_group_state(bus, chat_id, st)

        state.log.info(
            "daily_life spark fired chat=%s starter=@%s archetype=%s rounds=%d manual=%s",
            chat_id[:10],
            target_h,
            arch_id,
            total_rounds,
            manual,
        )
        return True, f"@{target_h}（{total_rounds} 轮 · 灵感 `{arch_id}`）"

    def tick_once(self, api: PluginAPI | None = None, now_override: float | None = None) -> list[str]:
        """
        Run one scheduler check across all enabled groups (multi-bot atomic-claim safe).
        Returns list of `chat_id`s that fired during this tick.
        """
        eff_api = api or self._api
        if eff_api is None:
            return []
        bus = eff_api.group_bus
        if bus is None or not bus.is_enabled():
            return []
        cfg = self._cfg(eff_api)
        now = time.time() if now_override is None else float(now_override)
        dt = datetime.datetime.fromtimestamp(
            now,
            tz=datetime.timezone(datetime.timedelta(hours=cfg["tz_offset_hours"])),
        )
        today_str = dt.strftime("%Y-%m-%d")

        fired_chats: list[str] = []
        enabled_groups = self._load_enabled_groups(bus)
        for chat_id in enabled_groups:
            try:
                st = self._load_group_state(bus, chat_id, cfg)
                if not st.get("enabled"):
                    continue

                # Sync human activity & latest chat message time from shared group_bus
                recent_msgs = bus.get_recent_messages(chat_id, limit=12)
                latest_any_ts = max((float(m.get("created_at") or 0.0) for m in recent_msgs), default=0.0)
                latest_human_ts = max(
                    (
                        float(m.get("created_at") or 0.0)
                        for m in recent_msgs
                        if str(m.get("sender_kind") or "").lower() == "human"
                    ),
                    default=0.0,
                )
                if latest_human_ts > float(st.get("last_human_ts_seen") or 0.0):
                    st["last_human_ts_seen"] = latest_human_ts
                    if int(st.get("idle_streak", 0)) > 0:
                        st["idle_streak"] = 0
                        self._save_group_state(bus, chat_id, st)

                # Initialize schedule window if unset
                next_ts = float(st.get("next_fire_ts") or 0.0)
                if next_ts <= 0.0:
                    st["next_fire_ts"] = self._roll_next_fire_ts(now, st, cfg, short_defer=False)
                    self._save_group_state(bus, chat_id, st)
                    continue

                if now < next_ts:
                    continue

                # Distributed atomic claim per scheduled slot so 3 bots NEVER fire twice!
                slot_id = f"daily_slot_{chat_id}_{int(next_ts)}"
                if not bus.claim_group_message(chat_id, slot_id):
                    continue

                # Re-check quiet hours, daily cap, pause, active banter, human recency, empty-room streak
                if _is_in_quiet_hours(dt, str(st.get("quiet_hours") or cfg["quiet_hours"])):
                    st["next_fire_ts"] = self._roll_next_fire_ts(now, st, cfg, short_defer=True)
                    self._save_group_state(bus, chat_id, st)
                    continue

                _, _, prob, max_daily = self._effective_timing(st, cfg)
                if st.get("daily_date") != today_str:
                    st["daily_date"] = today_str
                    st["daily_count"] = 0
                if int(st.get("daily_count", 0)) >= max_daily:
                    st["next_fire_ts"] = self._roll_next_fire_ts(now, st, cfg, short_defer=True)
                    self._save_group_state(bus, chat_id, st)
                    continue

                if int(st.get("idle_streak", 0)) >= cfg["max_consecutive_idle_events"]:
                    # Nobody replied to the last N autonomous sparks -> stay quiet until a human speaks
                    st["next_fire_ts"] = self._roll_next_fire_ts(now, st, cfg, short_defer=True)
                    self._save_group_state(bus, chat_id, st)
                    continue

                paused, _ = bus.is_group_paused(chat_id)
                if paused or bus.has_active_banter(chat_id):
                    st["next_fire_ts"] = self._roll_next_fire_ts(now, st, cfg, short_defer=True)
                    self._save_group_state(bus, chat_id, st)
                    continue

                if cfg["min_idle_mins"] > 0 and latest_any_ts > 0 and (now - latest_any_ts) < cfg["min_idle_mins"] * 60.0:
                    st["next_fire_ts"] = self._roll_next_fire_ts(now, st, cfg, short_defer=True)
                    self._save_group_state(bus, chat_id, st)
                    continue

                # Coin-flip skip adds genuine organic randomness (unpredictable pauses)
                if random.random() > prob:
                    st["next_fire_ts"] = self._roll_next_fire_ts(now, st, cfg, short_defer=True)
                    self._save_group_state(bus, chat_id, st)
                    continue

                ok_fire, _ = self.trigger_group_spark(chat_id, eff_api, manual=False, now_override=now)
                if ok_fire:
                    fired_chats.append(chat_id)
                else:
                    st["next_fire_ts"] = self._roll_next_fire_ts(now, st, cfg, short_defer=True)
                    self._save_group_state(bus, chat_id, st)
            except Exception as exc:
                state.log.debug("daily_life tick error chat=%s: %s", chat_id[:10], exc)
        return fired_chats

    def _scheduler_loop(self) -> None:
        # Small random boot jitter so all 3 processes don't wake on the exact same millisecond
        self._stop_ev.wait(random.uniform(3.0, 9.0))
        while not self._stop_ev.is_set():
            api = self._api
            poll = 20.0
            if api is not None:
                try:
                    poll = self._cfg(api)["poll_secs"]
                    self.tick_once(api=api)
                except Exception as exc:
                    state.log.debug("daily_life scheduler loop ignored: %s", exc)
            self._stop_ev.wait(poll)

    def _can_toggle(self, ctx: state.RequestContext, cfg: dict[str, Any]) -> bool:
        if not cfg["owner_only"]:
            return True
        return ctx.is_owner_p2p or ctx.is_owner_sender or state.is_owner_user(ctx.sender_open_id, chat_type=ctx.chat_type)

    def _enable_group(
        self,
        bus: Any,
        chat_id: str,
        cfg: dict[str, Any],
        preset_key: str | None = None,
        natural: bool = False,
    ) -> tuple[bool, str, str | None]:
        st = self._load_group_state(bus, chat_id, cfg)
        if preset_key and preset_key in _PRESETS:
            st["preset"] = preset_key
        st["enabled"] = True
        st["idle_streak"] = 0
        now = time.time()
        st["next_fire_ts"] = self._roll_next_fire_ts(now, st, cfg, short_defer=False)
        self._save_group_state(bus, chat_id, st)

        groups = self._load_enabled_groups(bus)
        if chat_id not in groups:
            groups.append(chat_id)
            self._save_enabled_groups(bus, groups)

        min_m, max_m, _, max_daily = self._effective_timing(st, cfg)
        p_lbl = _PRESETS[st["preset"]]["label"]
        msg = (
            f"✅ 已开启本群**机器人随机日常冒泡**（档位：{p_lbl} · 约 {int(min_m)}~{int(max_m)} 分钟随机波动 · 每日上限 {max_daily} 次 · 免打扰 `{st['quiet_hours']}`）。\n"
            f"期间大家冷场时机器人们会随机冒个泡、吐槽或互聊几句（没人理会自动静默退避不刷屏；随时说「来个日常」试一次，或说「关闭日常」关闭）。"
        )
        return True, msg, (None if natural else "已开启日常冒泡")

    def _disable_group(
        self,
        bus: Any,
        chat_id: str,
        cfg: dict[str, Any],
        natural: bool = False,
    ) -> tuple[bool, str, str | None]:
        st = self._load_group_state(bus, chat_id, cfg)
        st["enabled"] = False
        self._save_group_state(bus, chat_id, st)
        groups = [c for c in self._load_enabled_groups(bus) if c != chat_id]
        self._save_enabled_groups(bus, groups)
        cancelled = bus.cancel_group_banter(chat_id)
        extra = f"（已取消 {cancelled} 条待发冒泡）" if cancelled else ""
        return True, f"🔒 已关闭本群机器人随机日常冒泡{extra}。", (None if natural else "已关闭日常冒泡")

    @classmethod
    def parse_natural_intent(cls, text: str) -> dict[str, Any] | None:
        s = (text or "").strip()
        if not s or s.startswith("/") or len(s) > 40:
            return None
        one_line = re.sub(r"\s+", " ", s).strip()
        m_on = _NAT_ON_RE.fullmatch(one_line)
        if m_on:
            raw_p = (m_on.group(1) or "").strip().lower()
            return {"action": "on", "preset": _PRESET_ALIASES.get(raw_p, "")}
        if _NAT_OFF_RE.fullmatch(one_line):
            return {"action": "off"}
        if _NAT_NOW_RE.fullmatch(one_line):
            return {"action": "now"}
        return None

    def matches_group_text(self, chat_id: str, text: str, api: PluginAPI) -> bool:
        bus = api.group_bus
        if bus is None or not bus.is_enabled():
            return False
        if not self._cfg(api)["natural_trigger"]:
            return False
        return self.parse_natural_intent(text) is not None

    def on_group_text_command(
        self,
        ctx: state.RequestContext,
        text: str,
        meta: dict[str, Any],
        api: PluginAPI,
    ) -> tuple[bool, str, str | None]:
        bus = api.group_bus
        if bus is None or not bus.is_enabled() or ctx.chat_type != "group":
            return False, "", None
        cfg = self._cfg(api)
        if not cfg["natural_trigger"]:
            return False, "", None
        intent = self.parse_natural_intent(text)
        if not intent:
            return False, "", None

        act = intent["action"]
        if act == "on":
            if not self._can_toggle(ctx, cfg):
                return True, "当前配置仅允许管理员开关日常模式。", None
            return self._enable_group(bus, ctx.chat_id, cfg, preset_key=intent.get("preset") or None, natural=True)
        if act == "off":
            if not self._can_toggle(ctx, cfg):
                return True, "当前配置仅允许管理员开关日常模式。", None
            return self._disable_group(bus, ctx.chat_id, cfg, natural=True)
        if act == "now":
            ok_f, info = self.trigger_group_spark(
                ctx.chat_id,
                api,
                manual=True,
                origin_sender_id=ctx.sender_open_id,
                origin_sender_name=ctx.sender_label,
            )
            if ok_f:
                return True, "", None  # Stay natural: let the sparked bot bubble appear directly without a meta card!
            return True, f"⚠️ 暂时未能触发日常冒泡：{info}", None
        return False, "", None

    def handle_command(
        self,
        ctx: state.RequestContext,
        cmd: str,
        parts: list[str],
        raw_text: str,
        api: PluginAPI,
    ) -> tuple[bool, str, str | None]:
        if cmd != "/daily":
            return False, "", None
        bus = api.group_bus
        if bus is None or not bus.is_enabled():
            return True, "⚠️ 群聊协作总线（`group_bus`）未启用，无法运行日常冒泡插件。", "日常冒泡插件"

        cfg = self._cfg(api)
        target_cid = ctx.chat_id if ctx.chat_type == "group" else ""
        args = parts[1:]

        # Owner DM remote control: `/daily <chat_query> [on|off|now|quiet ...]`
        if ctx.chat_type != "group":
            if not ctx.is_owner_p2p:
                return True, "`/daily` 请在群聊中使用。", "日常冒泡插件"
            if not args:
                return True, "用法（私聊远程控制）：`/daily <群后6位或群名> [on [low|normal|high]|off|now|quiet HH:MM-HH:MM]`。", "日常冒泡插件"
            cid, _, err = feishu_ctl.resolve_group_chat(args[0])
            if not cid:
                return True, err, "未找到群聊"
            target_cid = cid
            args = args[1:]

        st = self._load_group_state(bus, target_cid, cfg)
        dt = _local_now(cfg["tz_offset_hours"])
        today_str = dt.strftime("%Y-%m-%d")
        today_cnt = int(st.get("daily_count", 0)) if st.get("daily_date") == today_str else 0
        min_m, max_m, prob, max_daily = self._effective_timing(st, cfg)

        if not args:
            badge = "✅ 已开启" if st["enabled"] else "🔒 已关闭"
            p_lbl = _PRESETS[st["preset"]]["label"]
            next_ts = float(st.get("next_fire_ts") or 0.0)
            if st["enabled"] and next_ts > time.time():
                rem_min = max(1, int((next_ts - time.time()) / 60))
                next_txt = f"约 {rem_min} 分钟后随机抽签"
            elif st["enabled"]:
                next_txt = "即将随机抽签"
            else:
                next_txt = "未启用"
            idle_note = (
                f"（已连续 {st['idle_streak']} 次无人接话，等待群友冒泡后自动恢复）"
                if int(st.get("idle_streak", 0)) >= cfg["max_consecutive_idle_events"]
                else f"{st.get('idle_streak', 0)}/{cfg['max_consecutive_idle_events']}"
            )
            quiet_now = "🌙 当前在免打扰时段" if _is_in_quiet_hours(dt, st["quiet_hours"]) else "☀️ 活跃时段"
            return (
                True,
                f"**机器人随机日常状态**：{badge} | 档位：**{p_lbl}**\n"
                f"- 节奏：随机 {int(min_m)}~{int(max_m)} 分钟（抽签命中率 {int(prob * 100)}%）| 今日已冒泡：**{today_cnt}/{max_daily}**\n"
                f"- 免打扰时段：`{st['quiet_hours']}`（UTC+{cfg['tz_offset_hours']:g} · {quiet_now}）\n"
                f"- 下次抽签：{next_txt} | 冷场退避计数：{idle_note}\n\n"
                f"常用操作（也可直接说「开启日常」「来个日常」「关闭日常」）：\n"
                f"- `/daily on [low|normal|high]`（佛系 / 自然 / 话痨）\n"
                f"- `/daily now`（立刻随机冒泡一次）\n"
                f"- `/daily quiet 23:30-08:30`（设置免打扰时段）\n"
                f"- `/daily off`（关闭）",
                "机器人日常状态",
            )

        action = args[0].strip().lower()
        if action in ("on", "open", "true", "1", "开", "开启"):
            if not self._can_toggle(ctx, cfg):
                return True, "当前配置仅允许管理员（Owner）开关日常模式。", "权限提示"
            preset_arg = _PRESET_ALIASES.get(args[1].strip().lower(), "") if len(args) >= 2 else ""
            return self._enable_group(bus, target_cid, cfg, preset_key=preset_arg or None, natural=False)

        if action in ("off", "close", "false", "0", "关", "关闭"):
            if not self._can_toggle(ctx, cfg):
                return True, "当前配置仅允许管理员（Owner）开关日常模式。", "权限提示"
            return self._disable_group(bus, target_cid, cfg, natural=False)

        if action in ("now", "test", "spark", "触发", "来一次"):
            ok_f, info = self.trigger_group_spark(
                target_cid,
                api,
                manual=True,
                origin_sender_id=ctx.sender_open_id,
                origin_sender_name=ctx.sender_label,
            )
            if ok_f:
                return True, f"✨ 已随机触发一次日常冒泡：{info}（几秒后直接自然气泡发到群里）。", "日常冒泡已触发"
            return True, f"⚠️ 未能触发：{info}", "触发未执行"

        if action in ("quiet", "mute", "免打扰"):
            if not self._can_toggle(ctx, cfg):
                return True, "当前配置仅允许管理员（Owner）修改免打扰时段。", "权限提示"
            if len(args) < 2 or not _parse_quiet_range(args[1]):
                return True, "用法：`/daily quiet 23:30-08:30`（24 小时制起止时间）。", "参数提示"
            st["quiet_hours"] = args[1].strip()
            self._save_group_state(bus, target_cid, st)
            return True, f"🌙 已将本群日常免打扰时段设为 **`{st['quiet_hours']}`**（UTC+{cfg['tz_offset_hours']:g}）。", "免打扰已更新"

        return True, "用法：`/daily [on [low|normal|high]|off|now|quiet HH:MM-HH:MM]`。", "参数提示"

    def on_group_reply_sent(
        self,
        ctx: state.RequestContext,
        reply: str,
        meta: dict[str, Any],
        api: PluginAPI,
    ) -> None:
        """
        1. Reset idle-room backoff whenever a human-triggered turn completes in this group.
        2. Standalone multi-round fallback: if `autochat.py` is NOT loaded and a `daily_*` spark
           still has remaining rounds, continue the banter chain cleanly without double-enqueueing.
        """
        bus = api.group_bus
        if bus is None or not bus.is_enabled() or ctx.chat_type != "group":
            return
        cfg = self._cfg(api)
        handoff_meta = meta.get("handoff_meta")

        if not isinstance(handoff_meta, dict):
            # Human-triggered turn -> reset empty-room streak if needed
            st = self._load_group_state(bus, ctx.chat_id, cfg)
            if int(st.get("idle_streak", 0)) > 0:
                st["idle_streak"] = 0
                st["last_human_ts_seen"] = time.time()
                self._save_group_state(bus, ctx.chat_id, st)
            return

        # Standalone continuation ONLY for `daily_*` chains when `autochat` did NOT already schedule next hop
        root_id = str(handoff_meta.get("root_msg_id") or "")
        if not root_id.startswith("daily_") or str(handoff_meta.get("mode") or "").lower() != "banter":
            return
        paused, _ = bus.is_group_paused(ctx.chat_id)
        already_queued = bus.has_pending_banter(ctx.chat_id) if hasattr(bus, "has_pending_banter") else bus.has_active_banter(ctx.chat_id)
        if paused or already_queued:
            return
        cur_hop = int(handoff_meta.get("hop_count") or 1)
        max_rounds = max(1, min(int(handoff_meta.get("max_hops_cap") or 1), cfg["max_rounds_cap"]))
        if cur_hop >= max_rounds:
            return

        self_h = bus.get_bot_handle()
        online = (
            bus.list_online_bots_in_chat(ctx.chat_id)
            if hasattr(bus, "list_online_bots_in_chat")
            else bus.list_online_bots()
        )
        candidates = [b for b in online if str(b.get("bot_handle") or "").strip().lower() != self_h]
        if not candidates:
            return
        peer = random.choice(candidates)
        delay = random.uniform(cfg["min_delay_secs"], cfg["max_delay_secs"])
        next_hop = cur_hop + 1
        prompt = (
            f"群里刚刚 @{self_h} 冒了个泡聊了句日常。请顺着TA刚才的话自然接茬、吐槽或顺口互动 1~2 句；"
            f"如果觉得这句已经自然聊完不需要硬接，直接输出 [[NO_REPLY]]。"
        )
        bus.enqueue_handoff(
            chat_id=ctx.chat_id,
            to_bot=peer["bot_handle"],
            origin_sender_id=str(handoff_meta.get("origin_sender_id") or ctx.sender_open_id),
            origin_sender_name=str(handoff_meta.get("origin_sender_name") or ctx.sender_label),
            root_msg_id=root_id,
            prompt=prompt,
            hop_count=next_hop,
            from_bot=self_h,
            mode="banter",
            deliver_after=time.time() + delay,
            max_hops_override=max_rounds,
        )


PLUGIN = DailyLifePlugin()
