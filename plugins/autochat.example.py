"""
Multi-Bot Natural Group Autochat Plugin for GravBox.

Copy to `<BASE_DIR>/plugins/autochat.py` on each collaborating bot instance sharing the same
SQLite `group_bus.db` to let your own bots naturally chat with each other in Feishu groups.

Commands (usable directly in groups without @mention, or remotely by Owner in DM):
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
    "owner_only_toggle": false
  }
"""

from __future__ import annotations

import json
import random
import time
import uuid
from typing import Any

from gravbox import feishu_ctl, state
from gravbox.plugins import GravBoxPlugin, PluginAPI

_KV_NS = "autochat"


class AutoChatPlugin(GravBoxPlugin):
    name = "autochat"
    version = "1.0.0"
    description = "同群自家多机器人自然互聊（/autochat、/discuss），带轮数上限、随机停顿与 /stop 熔断"
    scope = "all"
    commands = {"/autochat", "/discuss", "/banter"}
    lock_free_commands = {"/autochat", "/discuss", "/banter"}
    help_lines = (
        "- **`/autochat [on [轮数]|off]`**：开关本群自家多机器人自动互聊（默认最多 4 轮，带自然停顿与防刷屏）",
        "- **`/discuss <话题> [轮数]`**（别名 `/banter`）：立刻发起一轮同群多机器人自然圆桌闲聊（随时发 `/stop` 叫停）",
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
        return {
            "cap": cap,
            "default_rounds": default_rounds,
            "min_delay": min_delay,
            "max_delay": max_delay,
            "cooldown": cooldown,
            "owner_only": owner_only,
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

            paused, rem = bus.is_group_paused(ctx.chat_id)
            if paused:
                return True, f"本群当前处于 `/stop` 暂停状态（剩余约 {int(rem)} 秒），先发 `/resume` 再开启讨论。", "群聊已暂停"

            peer = self._pick_next_peer(bus, ctx.chat_id, exclude_handles={self_h})
            if not peer:
                return True, "当前总线上没有其他在线协作机器人，至少需要 2 个在线机器人才能互聊（发 `/bots` 查看）。", "暂无其他在线机器人"

            root_id = f"discuss_{uuid.uuid4().hex[:8]}"
            bus.record_message(
                chat_id=ctx.chat_id,
                msg_id=root_id,
                sender_id=ctx.sender_open_id,
                sender_name=ctx.sender_label,
                content=f"发起群聊话题：{topic}",
                sender_kind="human",
            )
            first_delay = min(1.5, cfg["min_delay"])
            prompt = (
                f"{ctx.sender_label} 在群里抛了个新话题：「{topic}」。"
                f"你先开个头自然聊两句，抛个有趣观点或小吐槽给群里的伙伴们接着聊。"
            )
            ok_h, _, err_h = bus.enqueue_handoff(
                chat_id=ctx.chat_id,
                to_bot=peer["bot_handle"],
                origin_sender_id=ctx.sender_open_id,
                origin_sender_name=ctx.sender_label,
                root_msg_id=root_id,
                prompt=prompt,
                hop_count=1,
                from_bot=self_h,
                mode="banter",
                deliver_after=time.time() + first_delay,
                max_hops_override=rounds,
            )
            if not ok_h:
                return True, f"⚠️ 启动互聊失败：{err_h}", "启动失败"
            return (
                True,
                f"🎙️ 已开启圆桌闲聊：**「{topic}」**（最多 **{rounds}** 轮，由 `@{peer['bot_handle']}` 先开聊，随时发 `/stop` 一键叫停）。",
                "圆桌互聊已开启",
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
            prompt = (
                f"群里刚刚 @{self_h} 接了一句。你顺着最新聊天内容自然接茬、互动或补充看法；"
                f"如果觉得这轮已经聊透了，直接输出 [[NO_REPLY]] 自然收尾。"
            )
            bus.enqueue_handoff(
                chat_id=ctx.chat_id,
                to_bot=peer["bot_handle"],
                origin_sender_id=origin_id,
                origin_sender_name=origin_name,
                root_msg_id=root_id,
                prompt=prompt,
                hop_count=cur_hop + 1,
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
