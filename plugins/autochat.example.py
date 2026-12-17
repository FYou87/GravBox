"""
Multi-Bot Natural Group Autochat & Roundtable Meeting Plugin for GravBox.

Copy to `<BASE_DIR>/plugins/autochat.py` on each collaborating bot instance sharing the same
SQLite `group_bus.db` to let your own bots naturally hold meetings or chat with each other in
Feishu groups — triggered either by slash commands OR natural Chinese text!

Natural-language triggers in group chats (no `/` command or `@mention` required):
  - `开会讨论一下 <议题> [N轮]` / `大家开个会聊聊 <议题>` / `你们几个讨论下 <议题>` / `圆桌讨论 <议题>` / `头脑风暴 <议题>`
  - `散会` / `结束讨论` / `停止讨论` / `别聊了` (active only while a discussion or autochat is running)
  - `开启互聊 [N轮]` / `关闭互聊`

Slash commands (also supported in groups without @mention, or remotely by Owner in DM):
  - `/autochat`                    Show current group's autochat status & online peers
  - `/autochat on [rounds]`        Enable automatic multi-bot banter (default 4 rounds, max 10)
  - `/autochat off`                Disable autochat & cancel queued banter in this group
  - `/discuss <topic> [rounds]`    Kick off a natural multi-bot conversation right now (alias `/banter`)

Optional `config.json` -> `plugins.config.autochat`:
  {
    "default_rounds": 4,
    "max_rounds_cap": 10,
    "min_delay_secs": 3.0,
    "max_delay_secs": 7.0,
    "cooldown_secs": 20.0,
    "owner_only_toggle": false,
    "natural_trigger": true
  }
"""

from __future__ import annotations

import json
import random
import re
import time
import uuid
from typing import Any

from gravbox import feishu_ctl, state
from gravbox.plugins import GravBoxPlugin, PluginAPI

_KV_NS = "autochat"

_CN_NUM_MAP = {
    "一": 1,
    "二": 2,
    "两": 2,
    "三": 3,
    "四": 4,
    "五": 5,
    "六": 6,
    "七": 7,
    "八": 8,
    "九": 9,
    "十": 10,
}

_STOP_PHRASE_RE = re.compile(
    r"^(?:好了|行了|可以了|先)?[，,\s]*(?:散会|结束(?:讨论|会议|开会|互聊)|停止(?:讨论|会议|开会|互聊)|暂停(?:讨论|会议|开会|互聊)|别聊了|先别聊了|不用聊了)[吧啦呀啊！!。.\s]*$"
)
_TOGGLE_ON_RE = re.compile(
    r"^(?:开启|打开|启用)(?:群聊|多机|自动|自由)?(?:互聊|自动互聊|自由互聊)(?:[，,\s]*(?:聊|最多)?(\d{1,2}|[一二两三四五六七八九十])\s*轮?)?[吧！!。.\s]*$"
)
_TOGGLE_OFF_RE = re.compile(
    r"^(?:关闭|关掉|禁用|停用)(?:群聊|多机|自动|自由)?(?:互聊|自动互聊|自由互聊)[吧！!。.\s]*$"
)

# Anti-false-positive guards for casual personal schedules / past-tense mentions of meetings
_FALSE_POSITIVE_MEETING_RES = (
    re.compile(
        r"(?:我去|我要去|要去|得去|正在|我在|我刚|刚才|昨天|上午|下午|晚上|今晚|今天|明天|后天|周[一二三四五六日天]|\d+点|[两三四五六七八九十]点).*?(?:开会|开个会|讨论)"
    ),
    re.compile(r"(?:开会|开个会|讨论|聊|商量)(?:了|完|过|得|的(?:时候|方案|内容|结果|纪要)|吗[？?]?$)"),
    re.compile(r"(?:开会|开个会|讨论)[？?]$"),
    re.compile(r"(?:什么时候|几点|要不要|还|别|不要|不用|没法|不能)(?:去)?(?:开会|开个会|讨论)"),
)

_MEETING_PATTERN_A = re.compile(
    r"^(?:(?:大家|各位|咱们|我们|你们(?:几个|三个|俩|几位|几个伙伴|自己|一起|各自)?|全员)[，,\s]*)?"
    r"(?:来|现在|先|一起|直接|开始|发起|开启)?"
    r"(?:"
    r"(?:开个?会吧?|碰个头)(?:[，,\s：:]*(?:讨论|聊聊|聊|商量|议|辩论|探讨|研究|说说|评审)(?:一下|下|一聊|两句|几句)?[，,\s：:]*(.*)|[，,\s：:]+(.*)|$)"
    r"|(?:圆桌(?:讨论|会议|闲聊)|头脑风暴)(?:一下|下)?[，,\s：:]*(.*)"
    r")$"
)
_MEETING_PATTERN_B = re.compile(
    r"^(?:大家|各位|咱们|你们(?:几个|三个|俩|几位|自己|一起|互相)?|全员)[，,\s]*"
    r"(?:来|先|一起|互相|自己|各自)?"
    r"(?:"
    r"(?:讨论|聊聊|商量|辩论|探讨|头脑风暴|碰一下|唠唠)(?:一下|下|一聊|两句|几句|一会|会儿)?[，,\s：:]*(.*)"
    r"|(?:聊|唠)(?:一下|下|一聊|两句|几句|一会|会儿)[，,\s：:]*(.*)"
    r")$"
)
_MEETING_PATTERN_C = re.compile(
    r"^(?:一起)?(?:讨论(?:一下|下)|圆桌讨论|头脑风暴(?:一下|下))[，,\s：:]*(.+)$"
)
_ROUNDS_SUFFIX_RE = re.compile(
    r"[，,\s（(]*(?:聊|讨论|最多|限制|共|来|控制在|不超过|别超过)?\s*(\d{1,2}|[一二两三四五六七八九十])\s*轮[吧呀啊！!。.)）\s]*$"
)


def _parse_rounds_token(tok: str) -> int | None:
    s = (tok or "").strip()
    if not s:
        return None
    if s.isdigit():
        return int(s)
    return _CN_NUM_MAP.get(s)


def _extract_leading_bot_handle(bus: Any, chat_id: str, text: str) -> tuple[str, str]:
    """
    If `text` starts with a known online bot's wake alias or display name in `chat_id`
    (e.g. `小星，你们开会讨论一下...`), return `(bot_handle, remaining_text)`.
    """
    if not bus or not chat_id or not text:
        return "", text
    online = bus.list_online_bots_in_chat(chat_id) if hasattr(bus, "list_online_bots_in_chat") else bus.list_online_bots()
    s = text.strip()
    candidates: list[tuple[int, str, str]] = []
    for b in online:
        h = str(b.get("bot_handle") or "").strip().lower()
        if not h:
            continue
        names: list[str] = []
        raw_aliases = b.get("bot_aliases")
        if isinstance(raw_aliases, str) and raw_aliases.strip():
            try:
                parsed = json.loads(raw_aliases)
                if isinstance(parsed, list):
                    names.extend(str(x).strip() for x in parsed if str(x).strip())
            except Exception:
                pass
        bn = str(b.get("bot_name") or "").strip()
        if bn:
            names.append(bn)
        names.append(h)
        for nm in names:
            if nm:
                candidates.append((len(nm), nm, h))
    # Longest match first
    candidates.sort(key=lambda x: x[0], reverse=True)
    s_low = s.lower()
    for _, nm, h in candidates:
        nm_low = nm.lower()
        if s_low.startswith(nm_low):
            rest = s[len(nm) :]
            if not rest:
                continue
            # Require separator or CJK continuation (not splitting an ASCII word)
            if nm.isascii() and rest[0].isascii() and (rest[0].isalnum() or rest[0] == "_"):
                continue
            rest_clean = rest.lstrip(" ，,、：:!！?？")
            if rest_clean:
                return h, rest_clean
    return "", s


class AutoChatPlugin(GravBoxPlugin):
    name = "autochat"
    version = "1.1.0"
    description = "同群自家多机器人自然互聊与文字开会讨论（支持直接说「开会讨论一下…」「散会」及 /autochat、/discuss）"
    scope = "all"
    commands = {"/autochat", "/discuss", "/banter"}
    lock_free_commands = {"/autochat", "/discuss", "/banter"}
    help_lines = (
        "- **文字开会 / 圆桌讨论**（免命令免 `@`）：直接说 `开会讨论一下 <议题> [N轮]`、`你们几个聊聊 <议题>`、`散会` 即可随时开会或收尾",
        "- **`/autochat [on [轮数]|off]`**：开关本群自家多机器人自动互聊（默认最多 4 轮，带自然停顿与防刷屏）",
        "- **`/discuss <话题> [轮数]`**（别名 `/banter`）：指令版发起同群多机器人圆桌闲聊（随时发 `/stop` 或说「散会」叫停）",
    )

    @staticmethod
    def _cfg(api: PluginAPI) -> dict[str, Any]:
        raw = api.get_plugin_config("autochat") or {}
        cap = max(1, min(int(raw.get("max_rounds_cap", 10)), 10))
        default_rounds = max(1, min(int(raw.get("default_rounds", 4)), cap))
        min_delay = max(0.0, min(float(raw.get("min_delay_secs", 3.0)), 30.0))
        max_delay = max(min_delay, min(float(raw.get("max_delay_secs", 7.0)), 60.0))
        cooldown = max(0.0, min(float(raw.get("cooldown_secs", 20.0)), 600.0))
        owner_only = bool(raw.get("owner_only_toggle", False))
        natural_trigger = bool(raw.get("natural_trigger", True))
        return {
            "cap": cap,
            "default_rounds": default_rounds,
            "min_delay": min_delay,
            "max_delay": max_delay,
            "cooldown": cooldown,
            "owner_only": owner_only,
            "natural_trigger": natural_trigger,
        }

    @classmethod
    def parse_natural_intent(
        cls,
        bus: Any,
        chat_id: str,
        text: str,
        default_rounds: int,
        cap: int,
    ) -> dict[str, Any] | None:
        """
        Parse natural-language group discussion/meeting intent with strict anti-false-positive guards.
        Returns a dict like:
          - `{"action": "stop"}` (only when banter is active or autochat is enabled)
          - `{"action": "on", "rounds": int | None}`
          - `{"action": "off"}`
          - `{"action": "discuss", "topic": str, "rounds": int | None, "preferred_bot": str, "is_meeting": bool}`
        or `None` for normal conversation.
        """
        s = (text or "").strip()
        if not s or s.startswith("/") or len(s) > 220 or "\n\n" in s:
            return None
        one_line = re.sub(r"\s+", " ", s).strip()

        # 1. Stop phrase (ONLY active when a discussion is currently running or continuous autochat is on)
        if len(one_line) <= 22 and _STOP_PHRASE_RE.fullmatch(one_line):
            st = cls._load_group_state(bus, chat_id, default_rounds)
            if st["enabled"] or bus.has_active_banter(chat_id):
                return {"action": "stop"}
            return None

        # 2. Continuous autochat toggle phrases
        if len(one_line) <= 32:
            m_on = _TOGGLE_ON_RE.fullmatch(one_line)
            if m_on:
                r_val = _parse_rounds_token(m_on.group(1) or "")
                return {"action": "on", "rounds": max(1, min(r_val, cap)) if r_val else None}
            if _TOGGLE_OFF_RE.fullmatch(one_line):
                return {"action": "off"}

        # 3. Strip optional leading bot name (remembering it as preferred round-1 speaker!)
        preferred_bot, body = _extract_leading_bot_handle(bus, chat_id, one_line)

        # Reject casual personal schedules / past-tense references / schedule questions
        for guard_re in _FALSE_POSITIVE_MEETING_RES:
            if guard_re.search(body):
                return None

        raw_topic: str | None = None
        is_meeting = False
        m_a = _MEETING_PATTERN_A.fullmatch(body)
        if m_a:
            raw_topic = next((g.strip() for g in m_a.groups() if g is not None), "")
            is_meeting = True
        else:
            m_b = _MEETING_PATTERN_B.fullmatch(body)
            if m_b:
                raw_topic = next((g.strip() for g in m_b.groups() if g is not None), "")
                is_meeting = any(k in body for k in ("讨论", "商量", "辩论", "探讨", "头脑风暴", "评审"))
            else:
                m_c = _MEETING_PATTERN_C.fullmatch(body)
                if m_c:
                    raw_topic = (m_c.group(1) or "").strip()
                    is_meeting = True

        if raw_topic is None:
            return None

        rounds: int | None = None
        topic = raw_topic.strip(" ，,：:。！!？?")
        m_r = _ROUNDS_SUFFIX_RE.search(topic)
        if m_r:
            r_val = _parse_rounds_token(m_r.group(1) or "")
            if r_val:
                rounds = max(1, min(r_val, cap))
                topic = topic[: m_r.start()].strip(" ，,：:。！!？?")
        # Also allow bare trailing topic like "聊5轮" with no other words
        if not topic and m_r:
            topic = ""
        # Strip leading filler connectors like "一下" / "下" / "关于"
        topic = re.sub(r"^(?:一下|下|关于)[，,\s：:]*", "", topic).strip()
        return {
            "action": "discuss",
            "topic": topic,
            "rounds": rounds,
            "preferred_bot": preferred_bot,
            "is_meeting": is_meeting,
        }

    @staticmethod
    def _load_group_state(bus: Any, chat_id: str, default_rounds: int) -> dict[str, Any]:
        raw = bus.get_kv(_KV_NS, f"grp:{chat_id}", "")
        if raw:
            try:
                data = json.loads(raw)
                if isinstance(data, dict):
                    return {
                        "enabled": bool(data.get("enabled", False)),
                        "max_rounds": max(1, min(int(data.get("max_rounds", default_rounds)), 10)),
                        "last_trigger_ts": float(data.get("last_trigger_ts", 0.0)),
                    }
            except Exception:
                pass
        return {"enabled": False, "max_rounds": default_rounds, "last_trigger_ts": 0.0}

    @staticmethod
    def _save_group_state(bus: Any, chat_id: str, data: dict[str, Any]) -> None:
        bus.set_kv(_KV_NS, f"grp:{chat_id}", json.dumps(data, ensure_ascii=False))

    @staticmethod
    def _pick_next_peer(bus: Any, chat_id: str, exclude_handles: set[str]) -> dict[str, Any] | None:
        """Choose the next online sibling bot IN THIS CHAT, rotating least-recently-spoken first."""
        online = bus.list_online_bots_in_chat(chat_id) if hasattr(bus, "list_online_bots_in_chat") else bus.list_online_bots()
        candidates = [
            b
            for b in online
            if str(b.get("bot_handle") or "").strip().lower() not in exclude_handles
        ]
        if not candidates:
            return None
        if len(candidates) == 1:
            return candidates[0]

        recent = bus.get_recent_messages(chat_id, limit=12)
        last_pos: dict[str, int] = {}
        for idx, m in enumerate(recent):
            if m.get("sender_kind") == "bot" and m.get("bot_handle"):
                last_pos[str(m["bot_handle"]).strip().lower()] = idx

        # Sort by oldest appearance in recent timeline (never-spoken = -1 first), tie-break randomly
        scored: list[tuple[int, float, dict[str, Any]]] = []
        for b in candidates:
            h = str(b.get("bot_handle") or "").strip().lower()
            scored.append((last_pos.get(h, -1), random.random(), b))
        scored.sort(key=lambda x: (x[0], x[1]))
        return scored[0][2]

    def _can_toggle(self, ctx: state.RequestContext, cfg: dict[str, Any]) -> bool:
        if not cfg["owner_only"]:
            return True
        return ctx.is_owner_p2p or ctx.is_owner_sender or state.is_owner_user(ctx.sender_open_id, chat_type=ctx.chat_type)

    def _start_discussion(
        self,
        ctx: state.RequestContext,
        bus: Any,
        cfg: dict[str, Any],
        topic: str,
        rounds: int | None,
        msg_id: str = "",
        raw_text: str = "",
        preferred_bot: str = "",
        is_meeting: bool = False,
        natural: bool = False,
    ) -> tuple[bool, str, str | None]:
        self_h = bus.get_bot_handle()
        paused, rem = bus.is_group_paused(ctx.chat_id)
        if paused:
            return (
                True,
                f"本群当前处于 `/stop` 暂停状态（剩余约 {int(rem)} 秒），先发 `/resume` 再开启讨论。",
                None if natural else "群聊已暂停",
            )

        online = (
            bus.list_online_bots_in_chat(ctx.chat_id)
            if hasattr(bus, "list_online_bots_in_chat")
            else bus.list_online_bots()
        )
        if len(online) < 2:
            return (
                True,
                "当前总线上没有其他在线协作机器人，至少需要 2 个在线机器人才能开会讨论（发 `/bots` 查看）。",
                None if natural else "暂无其他在线机器人",
            )

        eff_rounds = rounds
        if eff_rounds is None:
            if is_meeting and natural:
                # Default natural meeting gives every online bot up to 2 turns (e.g. 6 rounds for 3 bots)
                eff_rounds = min(cfg["cap"], max(cfg["default_rounds"], len(online) * 2))
            else:
                eff_rounds = cfg["default_rounds"]
        eff_rounds = max(1, min(int(eff_rounds), cfg["cap"]))

        peer: dict[str, Any] | None = None
        if preferred_bot:
            pref_low = preferred_bot.strip().lower()
            for b in online:
                if str(b.get("bot_handle") or "").strip().lower() == pref_low:
                    peer = b
                    break
        if peer is None:
            peer = self._pick_next_peer(bus, ctx.chat_id, exclude_handles={self_h})
        if peer is None:
            return (
                True,
                "当前总线上没有其他在线协作机器人，至少需要 2 个在线机器人才能互聊（发 `/bots` 查看）。",
                None if natural else "暂无其他在线机器人",
            )

        target_handle = str(peer["bot_handle"]).strip().lower()
        from_tag = "meeting" if target_handle == self_h else self_h
        root_id = msg_id or f"discuss_{uuid.uuid4().hex[:8]}"
        recorded_txt = raw_text.strip() if raw_text.strip() else (f"发起群聊话题：{topic}" if topic else "发起群内开会讨论")
        bus.record_message(
            chat_id=ctx.chat_id,
            msg_id=root_id,
            sender_id=ctx.sender_open_id,
            sender_name=ctx.sender_label,
            content=recorded_txt,
            sender_kind="human",
        )
        first_delay = min(1.5, cfg["min_delay"])
        if topic:
            if is_meeting:
                prompt = (
                    f"{ctx.sender_label} 在群里召集大家开会讨论，议题：「{topic}」。"
                    f"请你作为首位发言人，先结合你的专长和人设抛出核心观点、可行思路或关键槽点（简洁有干货，2~4 句），方便同群伙伴接着补充或碰撞。"
                )
            else:
                prompt = (
                    f"{ctx.sender_label} 在群里抛了个新话题：「{topic}」。"
                    f"你先开个头自然聊两句，抛个有趣观点或小吐槽给群里的伙伴们接着聊。"
                )
        else:
            prompt = (
                f"{ctx.sender_label} 在群里召集大家围绕刚才群里的最新上下文开会讨论。"
                f"请你作为首位发言人，先概括一下当前焦点并抛出你的核心看法或建议，引出其他同群伙伴继续讨论。"
            )
        ok_h, _, err_h = bus.enqueue_handoff(
            chat_id=ctx.chat_id,
            to_bot=target_handle,
            origin_sender_id=ctx.sender_open_id,
            origin_sender_name=ctx.sender_label,
            root_msg_id=root_id,
            prompt=prompt,
            hop_count=1,
            from_bot=from_tag,
            mode="banter",
            deliver_after=time.time() + first_delay,
            max_hops_override=eff_rounds,
        )
        if not ok_h:
            return True, f"⚠️ 启动讨论失败：{err_h}", None if natural else "启动失败"

        peer_disp = str(peer.get("bot_name") or "").strip()
        who_first = f"`@{target_handle}`（{peer_disp}）" if (peer_disp and peer_disp.lower() != target_handle) else f"`@{target_handle}`"
        if natural:
            topic_disp = f"「{topic}」" if topic else "（按群内最新话题）"
            mode_word = "开会讨论" if is_meeting else "圆桌闲聊"
            return (
                True,
                f"🎙️ 收到，开始{mode_word}{topic_disp}（{len(online)} 位伙伴 · 最多 {eff_rounds} 轮，由 {who_first} 先发言；随时说「散会」或发 `/stop` 结束）。",
                None,
            )
        return (
            True,
            f"🎙️ 已开启圆桌闲聊：**「{topic}」**（最多 **{eff_rounds}** 轮，由 `@{target_handle}` 先开聊，随时发 `/stop` 或说「散会」一键叫停）。",
            "圆桌互聊已开启",
        )

    def matches_group_text(
        self,
        chat_id: str,
        text: str,
        api: PluginAPI,
    ) -> bool:
        bus = api.group_bus
        if bus is None or not bus.is_enabled():
            return False
        cfg = self._cfg(api)
        if not cfg["natural_trigger"]:
            return False
        return (
            self.parse_natural_intent(bus, chat_id, text, cfg["default_rounds"], cfg["cap"])
            is not None
        )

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
        intent = self.parse_natural_intent(bus, ctx.chat_id, text, cfg["default_rounds"], cfg["cap"])
        if not intent:
            return False, "", None

        action = intent["action"]
        if action == "stop":
            cancelled = bus.cancel_group_banter(ctx.chat_id)
            bus.stop_group(ctx.chat_id, by_label=ctx.sender_label, pause_secs=60)
            extra = f"（已取消 {cancelled} 条待发轮次）" if cancelled else ""
            return True, f"👌 收到，散会！已停止本轮讨论{extra}。", None

        if action == "on":
            if not self._can_toggle(ctx, cfg):
                return True, "当前配置仅允许管理员开关多机互聊。", None
            st = self._load_group_state(bus, ctx.chat_id, cfg["default_rounds"])
            rounds = intent.get("rounds") or st["max_rounds"]
            st["enabled"] = True
            st["max_rounds"] = rounds
            self._save_group_state(bus, ctx.chat_id, st)
            return (
                True,
                f"✅ 已开启本群多机自动互聊（单轮最多 {rounds} 句自动收尾；随时说「散会」或「关闭互聊」停止）。",
                None,
            )

        if action == "off":
            if not self._can_toggle(ctx, cfg):
                return True, "当前配置仅允许管理员开关多机互聊。", None
            st = self._load_group_state(bus, ctx.chat_id, cfg["default_rounds"])
            st["enabled"] = False
            self._save_group_state(bus, ctx.chat_id, st)
            cancelled = bus.cancel_group_banter(ctx.chat_id)
            extra = f"（已取消 {cancelled} 条待发互聊）" if cancelled else ""
            return True, f"🔒 已关闭本群多机自动互聊{extra}。", None

        if action == "discuss":
            return self._start_discussion(
                ctx=ctx,
                bus=bus,
                cfg=cfg,
                topic=str(intent.get("topic") or ""),
                rounds=intent.get("rounds"),
                msg_id=str(meta.get("msg_id") or ""),
                raw_text=text,
                preferred_bot=str(intent.get("preferred_bot") or ""),
                is_meeting=bool(intent.get("is_meeting", False)),
                natural=True,
            )

        return False, "", None

    def handle_command(
        self,
        ctx: state.RequestContext,
        cmd: str,
        parts: list[str],
        raw_text: str,
        api: PluginAPI,
    ) -> tuple[bool, str, str | None]:
        bus = api.group_bus
        if bus is None or not bus.is_enabled():
            return True, "⚠️ 群聊协作总线（`group_bus`）未启用，无法进行多机器人互聊。", "互聊插件"

        cfg = self._cfg(api)
        self_h = bus.get_bot_handle()

        if cmd == "/autochat":
            target_cid = ctx.chat_id if ctx.chat_type == "group" else ""
            args = parts[1:]

            # Owner DM remote control: `/autochat <chat_query> [on|off] [rounds]`
            if ctx.chat_type != "group":
                if not ctx.is_owner_p2p:
                    return True, "`/autochat` 请在群聊中使用。", "互聊插件"
                if not args:
                    return True, "用法（私聊远程控制）：`/autochat <群后6位或群名> <on|off> [轮数]`。", "互聊插件"
                cid, _, err = feishu_ctl.resolve_group_chat(args[0])
                if not cid:
                    return True, err, "未找到群聊"
                target_cid = cid
                args = args[1:]

            st = self._load_group_state(bus, target_cid, cfg["default_rounds"])
            online = (
                bus.list_online_bots_in_chat(target_cid)
                if (target_cid and hasattr(bus, "list_online_bots_in_chat"))
                else bus.list_online_bots()
            )
            peers_txt = "、".join(f"`@{b['bot_handle']}`（{b['bot_name']}）" for b in online) or f"`@{self_h}`"

            if not args:
                badge = "✅ 已开启" if st["enabled"] else "🔒 已关闭"
                return (
                    True,
                    f"**自家多机器人互聊状态**：{badge}\n"
                    f"- 单轮无人插话上限：**{st['max_rounds']}** 句 | 自然停顿：**{cfg['min_delay']:.0f}~{cfg['max_delay']:.0f}s** | 冷却：**{int(cfg['cooldown'])}s**\n"
                    f"- 总线在线伙伴：{peers_txt}\n\n"
                    f"常用指令：\n"
                    f"- `/autochat on [轮数]`（默认 {cfg['default_rounds']} 轮，上限 {cfg['cap']}）\n"
                    f"- `/autochat off`（关闭并取消排队中的互聊）\n"
                    f"- `/discuss <话题> [轮数]`（立刻发起一轮圆桌闲聊）\n"
                    f"- `/stop`（随时全员急停）",
                    "多机互聊状态",
                )

            action = args[0].strip().lower()
            if not self._can_toggle(ctx, cfg):
                return True, "当前配置仅允许管理员（Owner）开关多机互聊。", "权限提示"

            if action in ("on", "open", "true", "1", "开", "开启"):
                rounds = st["max_rounds"]
                if len(args) >= 2 and args[1].isdigit():
                    rounds = max(1, min(int(args[1]), cfg["cap"]))
                st["enabled"] = True
                st["max_rounds"] = rounds
                self._save_group_state(bus, target_cid, st)
                peer_cnt = sum(1 for b in online if b["bot_handle"] != self_h)
                warn = (
                    "\n⚠️ 当前总线上暂未检测到其他在线伙伴，请确保其他机器人已启动并挂载 `autochat.py` 且指向同一 `group_bus.db`。"
                    if peer_cnt == 0
                    else ""
                )
                return (
                    True,
                    f"✅ 已开启本群**自家多机器人自然互聊**（单轮最多 **{rounds}** 句自动收尾，回复间隔 {cfg['min_delay']:.0f}~{cfg['max_delay']:.0f}s，纯气泡自然接话；随时发 `/stop` 叫停或 `/autochat off` 关闭）。{warn}",
                    "已开启多机互聊",
                )

            if action in ("off", "close", "false", "0", "关", "关闭"):
                st["enabled"] = False
                self._save_group_state(bus, target_cid, st)
                cancelled = bus.cancel_group_banter(target_cid)
                extra = f"（已顺带取消 {cancelled} 条待发互聊）" if cancelled else ""
                return True, f"🔒 已关闭本群自家多机器人自动互聊{extra}。", "已关闭多机互聊"

            return True, "用法：`/autochat [on [轮数]|off]`。", "参数提示"

        if cmd in ("/discuss", "/banter"):
            if ctx.chat_type != "group":
                return True, "`/discuss <话题> [轮数]` 请在群聊中使用。", "参数提示"
            split2 = raw_text.split(None, 1)
            if len(split2) < 2 or not split2[1].strip():
                return True, f"用法：`/discuss <话题> [轮数]`（示例：`/discuss 今晚吃火锅还是烧烤 4`，默认 {cfg['default_rounds']} 轮，上限 {cfg['cap']}）。", "参数提示"

            rest = split2[1].strip()
            toks = rest.split()
            rounds = cfg["default_rounds"]
            if len(toks) >= 2 and toks[-1].isdigit():
                rounds = max(1, min(int(toks[-1]), cfg["cap"]))
                topic = " ".join(toks[:-1]).strip()
            else:
                topic = rest
            if not topic:
                return True, "话题内容不能为空。", "参数提示"

            return self._start_discussion(
                ctx=ctx,
                bus=bus,
                cfg=cfg,
                topic=topic,
                rounds=rounds,
                natural=False,
            )

        return False, "", None

    def on_group_reply_sent(
        self,
        ctx: state.RequestContext,
        reply: str,
        meta: dict[str, Any],
        api: PluginAPI,
    ) -> None:
        bus = api.group_bus
        if bus is None or not bus.is_enabled() or ctx.chat_type != "group":
            return
        paused, _ = bus.is_group_paused(ctx.chat_id)
        if paused:
            return

        cfg = self._cfg(api)
        self_h = bus.get_bot_handle()
        handoff_meta = meta.get("handoff_meta")

        # 1. Continuing an active banter chain (triggered by /discuss or passive /autochat)
        if isinstance(handoff_meta, dict):
            if str(handoff_meta.get("mode") or "").lower() != "banter":
                return  # Never hijack explicit `/relay` or `[[HANDOFF:...]]` task handoffs
            cur_hop = int(handoff_meta.get("hop_count") or 1)
            max_rounds = max(1, min(int(handoff_meta.get("max_hops_cap") or cfg["default_rounds"]), cfg["cap"]))
            if cur_hop >= max_rounds:
                return
            peer = self._pick_next_peer(bus, ctx.chat_id, exclude_handles={self_h})
            if not peer:
                return
            delay = random.uniform(cfg["min_delay"], cfg["max_delay"]) if cfg["max_delay"] > 0 else 0.0
            root_id = str(handoff_meta.get("root_msg_id") or meta.get("msg_id") or "")
            origin_id = str(handoff_meta.get("origin_sender_id") or ctx.sender_open_id)
            origin_name = str(handoff_meta.get("origin_sender_name") or ctx.sender_label)
            next_hop = cur_hop + 1
            if next_hop >= max_rounds:
                prompt = (
                    f"群里刚刚 @{self_h} 发了言。这是本轮讨论的最后 1 棒（第 {next_hop}/{max_rounds} 轮），"
                    f"请顺着前面各位伙伴的观点自然补充一句并给个精炼收尾小结（简洁自然，别写公文）；"
                    f"如果觉得前面已经收尾完毕，直接输出 [[NO_REPLY]]。"
                )
            else:
                prompt = (
                    f"群里刚刚 @{self_h} 发了言。请顺着最新讨论内容自然接茬、补充不同视角、碰撞想法或互动；"
                    f"如果觉得这轮已经聊透了，直接输出 [[NO_REPLY]] 自然收尾。"
                )
            bus.enqueue_handoff(
                chat_id=ctx.chat_id,
                to_bot=peer["bot_handle"],
                origin_sender_id=origin_id,
                origin_sender_name=origin_name,
                root_msg_id=root_id,
                prompt=prompt,
                hop_count=next_hop,
                from_bot=self_h,
                mode="banter",
                deliver_after=time.time() + delay,
                max_hops_override=max_rounds,
            )
            return

        # 2. Human-triggered group reply -> start round 1 ONLY if `/autochat on` is enabled for this group
        st = self._load_group_state(bus, ctx.chat_id, cfg["default_rounds"])
        if not st["enabled"]:
            return
        now = time.time()
        if cfg["cooldown"] > 0 and (now - st["last_trigger_ts"]) < cfg["cooldown"]:
            return
        if bus.has_active_banter(ctx.chat_id):
            return

        peer = self._pick_next_peer(bus, ctx.chat_id, exclude_handles={self_h})
        if not peer:
            return

        st["last_trigger_ts"] = now
        self._save_group_state(bus, ctx.chat_id, st)
        delay = random.uniform(cfg["min_delay"], cfg["max_delay"]) if cfg["max_delay"] > 0 else 0.0
        prompt = (
            f"刚刚 {ctx.sender_label} 在群里聊到新话题，@{self_h} 刚回了一句。"
            f"请结合上方上下文自然插一句嘴、接个梗或补充不同视角；若觉得没必要接话，只输出 [[NO_REPLY]]。"
        )
        bus.enqueue_handoff(
            chat_id=ctx.chat_id,
            to_bot=peer["bot_handle"],
            origin_sender_id=ctx.sender_open_id,
            origin_sender_name=ctx.sender_label,
            root_msg_id=str(meta.get("sent_msg_id") or meta.get("msg_id") or ""),
            prompt=prompt,
            hop_count=1,
            from_bot=self_h,
            mode="banter",
            deliver_after=now + delay,
            max_hops_override=st["max_rounds"],
        )


PLUGIN = AutoChatPlugin()
