"""
GravBox Group Shared Timeline & Multi-Bot Collaboration Bus (SQLite WAL).

Capabilities:
  1. Passive Group Context Timeline: records recent group messages (humans + bots)
     so when a bot is `@mentioned`, it sees recent group conversation context even
     from messages that did not `@mention` it, and across multiple bots in the same group.
  2. Quoted Message Lookup: resolves `parent_id` instantly from local group history
     before falling back to Feishu API.
  3. Multi-Bot Handoff Bus (v2.0): enables structured bot-to-bot collaboration in
     shared Feishu groups (`[[HANDOFF:@<bot>:<task>]]` and `/relay <bot> <task>`)
     without hitting Feishu's native bot-to-bot webhook suppression.
  4. Hard Anti-Loop Circuit Breakers:
       - Strict `max_hops` cap per `root_msg_id` chain (default 3, max 6)
       - Self-handoff strictly rejected
       - Per-group `/stop` emergency brake cancels queued handoffs & pauses the group
       - Host-side DB only (0600 root:root, NEVER mounted into guest sandboxes),
         always strictly filtered by `chat_id`.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import sqlite3
import threading
import time
import uuid
from typing import Any

from . import state

_HANDOFF_MARKER_RE = re.compile(r"\[\[HANDOFF:@?([^\s:\[\]]{1,32}):(.*?)\]\]", re.DOTALL)
_DEFAULT_MAX_HOPS = 3
_MAX_ALLOWED_HOPS = 6
_MAX_BANTER_HOPS = 10
_MAX_MSGS_PER_GROUP = 200
_DEFAULT_CONTEXT_MSGS = 12
_DEFAULT_CONTEXT_CHARS = 2200
_HEARTBEAT_TTL_SECS = 90


def extract_handoff_requests(text: str) -> tuple[str, list[tuple[str, str]]]:
    """Extract up to 1 `[[HANDOFF:@bot:task]]` directive from a reply and strip it cleanly."""
    if not text or "[[HANDOFF:" not in text:
        return text, []
    found: list[tuple[str, str]] = []

    def _collect(match: re.Match) -> str:
        target = (match.group(1) or "").strip().lower()
        body = (match.group(2) or "").strip()
        if target and body and len(found) < 1:
            found.append((target, body))
        return ""

    cleaned = _HANDOFF_MARKER_RE.sub(_collect, text)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned).strip()
    return cleaned, found


class GroupBus:
    """Thread-safe, multi-process-safe SQLite WAL group timeline & multi-bot handoff bus."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._init_db_path: Path | None = None

    def get_config(self) -> dict[str, Any]:
        with state.cfg_lock:
            raw = state.cfg.get("group_bus")
        return dict(raw) if isinstance(raw, dict) else {}

    def is_enabled(self) -> bool:
        return bool(self.get_config().get("enabled", True))

    def get_bot_handle(self) -> str:
        cfg = self.get_config()
        raw = str(cfg.get("bot_handle") or os.environ.get("GRAVBOX_BOT_HANDLE") or "").strip().lower()
        if raw and re.fullmatch(r"[a-z0-9._\-]{1,32}", raw):
            return raw
        with state.cfg_lock:
            bname = str(state.cfg.get("guest_backend") or state.cfg.get("backend") or "agy").strip().lower()
        return re.sub(r"[^a-z0-9._\-]", "", bname)[:24] or "gravbox"

    def get_max_hops(self) -> int:
        raw = int(self.get_config().get("max_hops", _DEFAULT_MAX_HOPS))
        return max(1, min(raw, _MAX_ALLOWED_HOPS))

    def get_context_limits(self) -> tuple[int, int]:
        cfg = self.get_config()
        max_msgs = max(0, min(int(cfg.get("context_messages", _DEFAULT_CONTEXT_MSGS)), 30))
        max_chars = max(200, min(int(cfg.get("context_chars", _DEFAULT_CONTEXT_CHARS)), 6000))
        return max_msgs, max_chars

    def is_feishu_history_sync_enabled(self) -> bool:
        return bool(self.get_config().get("feishu_history_sync", True))

    def get_feishu_history_cache_secs(self) -> float:
        raw = float(self.get_config().get("feishu_history_cache_secs", 12.0))
        return max(0.0, min(raw, 120.0))

    def get_db_path(self) -> Path:
        cfg = self.get_config()
        raw = str(cfg.get("db_path") or os.environ.get("GRAVBOX_GROUP_BUS_DB") or "").strip()
        if raw:
            return Path(raw)
        return state.BASE_DIR / "group_bus.db"

    def reset(self) -> None:
        with self._lock:
            self._init_db_path = None

    def _connect(self) -> sqlite3.Connection:
        db_path = self.get_db_path()
        db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(db_path), timeout=10.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=5000")
        conn.execute("PRAGMA synchronous=NORMAL")
        if self._init_db_path != db_path:
            self._init_schema(conn)
            try:
                os.chmod(db_path, 0o600)
            except Exception:
                pass
            self._init_db_path = db_path
        return conn

    def _init_schema(self, conn: sqlite3.Connection) -> None:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS group_messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                chat_id TEXT NOT NULL,
                msg_id TEXT NOT NULL UNIQUE,
                sender_id TEXT NOT NULL,
                sender_name TEXT NOT NULL,
                sender_kind TEXT NOT NULL DEFAULT 'human',
                bot_handle TEXT NOT NULL DEFAULT '',
                content TEXT NOT NULL,
                parent_id TEXT NOT NULL DEFAULT '',
                created_at REAL NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_gm_chat_id ON group_messages(chat_id, id DESC);

            CREATE TABLE IF NOT EXISTS bus_bots (
                bot_handle TEXT PRIMARY KEY,
                bot_name TEXT NOT NULL,
                backend TEXT NOT NULL,
                bot_open_id TEXT NOT NULL DEFAULT '',
                bot_app_id TEXT NOT NULL DEFAULT '',
                bot_aliases TEXT NOT NULL DEFAULT '[]',
                last_seen REAL NOT NULL
            );

            CREATE TABLE IF NOT EXISTS bus_group_state (
                chat_id TEXT PRIMARY KEY,
                paused_until REAL NOT NULL DEFAULT 0,
                paused_by TEXT NOT NULL DEFAULT '',
                updated_at REAL NOT NULL DEFAULT 0
            );

            CREATE TABLE IF NOT EXISTS bus_handoffs (
                handoff_id TEXT PRIMARY KEY,
                chat_id TEXT NOT NULL,
                from_bot TEXT NOT NULL,
                to_bot TEXT NOT NULL,
                origin_sender_id TEXT NOT NULL,
                origin_sender_name TEXT NOT NULL,
                root_msg_id TEXT NOT NULL,
                hop_count INTEGER NOT NULL,
                prompt TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending',
                mode TEXT NOT NULL DEFAULT 'handoff',
                deliver_after REAL NOT NULL DEFAULT 0,
                max_hops_cap INTEGER NOT NULL DEFAULT 0,
                created_at REAL NOT NULL,
                claimed_at REAL NOT NULL DEFAULT 0,
                finished_at REAL NOT NULL DEFAULT 0
            );
            CREATE INDEX IF NOT EXISTS idx_bh_poll ON bus_handoffs(to_bot, status, created_at ASC);

            CREATE TABLE IF NOT EXISTS bus_kv (
                namespace TEXT NOT NULL,
                key TEXT NOT NULL,
                value TEXT NOT NULL,
                updated_at REAL NOT NULL,
                PRIMARY KEY(namespace, key)
            );

            CREATE TABLE IF NOT EXISTS bus_bot_groups (
                bot_handle TEXT NOT NULL,
                chat_id TEXT NOT NULL,
                last_seen REAL NOT NULL,
                PRIMARY KEY(bot_handle, chat_id)
            );
            CREATE INDEX IF NOT EXISTS idx_bbg_chat ON bus_bot_groups(chat_id);

            CREATE TABLE IF NOT EXISTS bus_group_free_mode (
                chat_id TEXT PRIMARY KEY,
                bot_handle TEXT NOT NULL DEFAULT '',
                mode TEXT NOT NULL DEFAULT 'at',
                updated_at REAL NOT NULL DEFAULT 0
            );

            CREATE TABLE IF NOT EXISTS bus_msg_claims (
                msg_id TEXT PRIMARY KEY,
                chat_id TEXT NOT NULL,
                bot_handle TEXT NOT NULL,
                claimed_at REAL NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_bmc_ts ON bus_msg_claims(claimed_at);
            """
        )
        # Idempotent migrations for pre-v2.1 group_bus.db
        cols = {str(r[1]) for r in conn.execute("PRAGMA table_info(bus_bots)").fetchall()}
        if "bot_app_id" not in cols:
            conn.execute("ALTER TABLE bus_bots ADD COLUMN bot_app_id TEXT NOT NULL DEFAULT ''")
        if "bot_aliases" not in cols:
            conn.execute("ALTER TABLE bus_bots ADD COLUMN bot_aliases TEXT NOT NULL DEFAULT '[]'")
        hcols = {str(r[1]) for r in conn.execute("PRAGMA table_info(bus_handoffs)").fetchall()}
        if "mode" not in hcols:
            conn.execute("ALTER TABLE bus_handoffs ADD COLUMN mode TEXT NOT NULL DEFAULT 'handoff'")
        if "deliver_after" not in hcols:
            conn.execute("ALTER TABLE bus_handoffs ADD COLUMN deliver_after REAL NOT NULL DEFAULT 0")
        if "max_hops_cap" not in hcols:
            conn.execute("ALTER TABLE bus_handoffs ADD COLUMN max_hops_cap INTEGER NOT NULL DEFAULT 0")

    def heartbeat(
        self,
        bot_name: str,
        backend_name: str,
        bot_open_id: str = "",
        bot_app_id: str = "",
        bot_aliases: list[str] | None = None,
    ) -> None:
        if not self.is_enabled():
            return
        handle = self.get_bot_handle()
        now = time.time()
        aliases_json = json.dumps(bot_aliases, ensure_ascii=False) if bot_aliases is not None else ""
        with self._lock:
            try:
                conn = self._connect()
                try:
                    conn.execute(
                        """
                        INSERT INTO bus_bots(bot_handle, bot_name, backend, bot_open_id, bot_app_id, bot_aliases, last_seen)
                        VALUES (?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(bot_handle) DO UPDATE SET
                            bot_name=excluded.bot_name,
                            backend=excluded.backend,
                            bot_open_id=CASE WHEN excluded.bot_open_id != '' THEN excluded.bot_open_id ELSE bus_bots.bot_open_id END,
                            bot_app_id=CASE WHEN excluded.bot_app_id != '' THEN excluded.bot_app_id ELSE bus_bots.bot_app_id END,
                            bot_aliases=CASE WHEN excluded.bot_aliases != '' THEN excluded.bot_aliases ELSE bus_bots.bot_aliases END,
                            last_seen=excluded.last_seen
                        """,
                        (handle, bot_name or handle, backend_name, bot_open_id or "", bot_app_id or "", aliases_json or "[]", now),
                    )
                finally:
                    conn.close()
            except Exception as exc:
                state.log.debug("group_bus heartbeat ignored: %s", exc)

    def list_online_bots(self, ttl_secs: int = _HEARTBEAT_TTL_SECS) -> list[dict[str, Any]]:
        if not self.is_enabled():
            return []
        cutoff = time.time() - ttl_secs
        with self._lock:
            try:
                conn = self._connect()
                try:
                    rows = conn.execute(
                        "SELECT bot_handle, bot_name, backend, bot_open_id, bot_app_id, bot_aliases, last_seen "
                        "FROM bus_bots WHERE last_seen >= ? ORDER BY bot_handle ASC",
                        (cutoff,),
                    ).fetchall()
                    return [dict(r) for r in rows]
                finally:
                    conn.close()
            except Exception:
                return []

    def matches_other_bot_name_in_chat(
        self,
        chat_id: str,
        text: str,
        exclude_handle: str = "",
    ) -> str | None:
        """
        Return the handle of another online sibling bot in `chat_id` if `text` explicitly calls
        one of that peer bot's display names or configured wake aliases (prevents free/smart hijack).
        """
        if not text or not chat_id or not self.is_enabled():
            return None
        self_h = (exclude_handle or self.get_bot_handle()).strip().lower()
        peers = self.list_online_bots_in_chat(chat_id)
        for p in peers:
            ph = str(p.get("bot_handle") or "").strip().lower()
            if not ph or ph == self_h:
                continue
            names: list[str] = []
            raw_aliases = p.get("bot_aliases")
            if isinstance(raw_aliases, str) and raw_aliases.strip():
                try:
                    parsed = json.loads(raw_aliases)
                    if isinstance(parsed, list):
                        names.extend(str(x).strip() for x in parsed if str(x).strip())
                except Exception:
                    pass
            p_name = str(p.get("bot_name") or "").strip()
            if p_name:
                names.append(p_name)
            if state.match_wake_name(text, names):
                return ph
        return None

    def sync_bot_groups(self, chat_ids: list[str], bot_handle: str | None = None, replace: bool = False) -> None:
        """Record which Feishu group `chat_id`s this bot belongs to on the shared bus."""
        if not self.is_enabled():
            return
        h = (bot_handle or self.get_bot_handle()).strip().lower()
        if not h:
            return
        clean = sorted({str(c).strip() for c in (chat_ids or []) if str(c).strip()})
        now = time.time()
        with self._lock:
            try:
                conn = self._connect()
                try:
                    if replace:
                        conn.execute("DELETE FROM bus_bot_groups WHERE bot_handle = ?", (h,))
                    for cid in clean:
                        conn.execute(
                            """
                            INSERT INTO bus_bot_groups(bot_handle, chat_id, last_seen)
                            VALUES (?, ?, ?)
                            ON CONFLICT(bot_handle, chat_id) DO UPDATE SET last_seen=excluded.last_seen
                            """,
                            (h, cid, now),
                        )
                finally:
                    conn.close()
            except Exception as exc:
                state.log.debug("group_bus sync_bot_groups ignored: %s", exc)

    def record_bot_group(self, chat_id: str, bot_handle: str | None = None) -> None:
        if chat_id:
            self.sync_bot_groups([chat_id], bot_handle=bot_handle, replace=False)

    def list_online_bots_in_chat(self, chat_id: str, ttl_secs: int = _HEARTBEAT_TTL_SECS) -> list[dict[str, Any]]:
        """
        Return online bots known to belong to `chat_id`.
        If no bot has recorded group-membership data at all yet, falls back to `list_online_bots()`.
        """
        online = self.list_online_bots(ttl_secs=ttl_secs)
        if not online or not chat_id:
            return online
        with self._lock:
            try:
                conn = self._connect()
                try:
                    total_row = conn.execute("SELECT COUNT(*) AS c FROM bus_bot_groups").fetchone()
                    if not total_row or int(total_row["c"]) == 0:
                        return online
                    rows = conn.execute(
                        "SELECT bot_handle FROM bus_bot_groups WHERE chat_id = ?",
                        (chat_id,),
                    ).fetchall()
                    in_chat = {str(r["bot_handle"]).strip().lower() for r in rows}
                finally:
                    conn.close()
            except Exception:
                return online
        if not in_chat:
            return []
        return [b for b in online if str(b.get("bot_handle") or "").strip().lower() in in_chat]

    def list_all_bots(self) -> list[dict[str, Any]]:
        if not self.is_enabled():
            return []
        with self._lock:
            try:
                conn = self._connect()
                try:
                    rows = conn.execute(
                        "SELECT bot_handle, bot_name, backend, bot_open_id, bot_app_id, last_seen "
                        "FROM bus_bots ORDER BY last_seen DESC"
                    ).fetchall()
                    return [dict(r) for r in rows]
                finally:
                    conn.close()
            except Exception:
                return []

    def list_known_bots_by_app_id(self) -> dict[str, dict[str, Any]]:
        out: dict[str, dict[str, Any]] = {}
        for row in self.list_all_bots():
            aid = str(row.get("bot_app_id") or "").strip()
            if aid:
                out[aid] = row
        return out

    def get_bot_record(self, raw_target: str) -> dict[str, Any] | None:
        """Resolve a bot handle or display name to its full `bus_bots` record (including `bot_app_id`)."""
        handle = self.resolve_bot_handle(raw_target)
        if not handle:
            return None
        for row in self.list_all_bots():
            if str(row.get("bot_handle") or "").strip().lower() == handle:
                return row
        return None

    def resolve_bot_handle(self, raw_target: str) -> str:
        """Resolve a bot handle OR display name (including Chinese/partial names) to a registered `bot_handle`."""
        q = (raw_target or "").strip().lstrip("@")
        if not q:
            return ""
        q_low = q.lower()
        if not self.is_enabled():
            return q_low
        with self._lock:
            try:
                conn = self._connect()
                try:
                    rows = conn.execute(
                        "SELECT bot_handle, bot_name, last_seen FROM bus_bots ORDER BY last_seen DESC"
                    ).fetchall()
                finally:
                    conn.close()
            except Exception:
                return q_low

        # 1. Exact handle match
        for r in rows:
            h = str(r["bot_handle"] or "").strip().lower()
            if h == q_low:
                return h
        # 2. Exact display name match
        for r in rows:
            nm = str(r["bot_name"] or "").strip().lower()
            if nm and nm == q_low:
                return str(r["bot_handle"] or "").strip().lower()
        # 3. Unique substring match (for natural nicknames or partial display names)
        if len(q_low) >= 2:
            sub_matches: list[str] = []
            for r in rows:
                h = str(r["bot_handle"] or "").strip().lower()
                nm = str(r["bot_name"] or "").strip().lower()
                if q_low in nm or q_low in h:
                    if h not in sub_matches:
                        sub_matches.append(h)
            if len(sub_matches) == 1:
                return sub_matches[0]
        return q_low

    def format_online_bots_block(self) -> str:
        """Return a compact 1-line peer roster when >=1 peer bot is online on the shared bus."""
        bots = self.list_online_bots()
        if not bots:
            return ""
        self_h = self.get_bot_handle()
        self_desc = f"@{self_h}"
        peers: list[str] = []
        for b in bots:
            h = str(b.get("bot_handle") or "").strip()
            nm = str(b.get("bot_name") or "").strip()
            tag = f"@{h}（{nm}）" if (nm and nm.lower() != h.lower()) else f"@{h}"
            if h == self_h:
                self_desc = tag
            else:
                peers.append(tag)
        if not peers:
            return ""
        return (
            f"[同群在线协作机器人：你是 {self_desc}；其他在线伙伴：{'、'.join(peers)}。"
            f"若群成员明确要求与对方对话或将任务转交给对方，在回复末尾附一行 [[HANDOFF:@<标识>:<清晰内容>]] 即可通过内部总线交棒]"
        )

    def record_message(
        self,
        chat_id: str,
        msg_id: str,
        sender_id: str,
        sender_name: str,
        content: str,
        sender_kind: str = "human",
        bot_handle: str = "",
        parent_id: str = "",
    ) -> None:
        if not self.is_enabled() or not chat_id or not msg_id:
            return
        clean = (content or "").strip()
        if not clean:
            return
        clean = clean[:2000]
        now = time.time()
        with self._lock:
            try:
                conn = self._connect()
                try:
                    conn.execute(
                        """
                        INSERT OR IGNORE INTO group_messages
                            (chat_id, msg_id, sender_id, sender_name, sender_kind, bot_handle, content, parent_id, created_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            chat_id,
                            msg_id,
                            sender_id or "",
                            sender_name or "未知成员",
                            sender_kind,
                            bot_handle or "",
                            clean,
                            parent_id or "",
                            now,
                        ),
                    )
                    # Prune old rows per group to bound disk size
                    conn.execute(
                        """
                        DELETE FROM group_messages
                        WHERE chat_id = ? AND id NOT IN (
                            SELECT id FROM group_messages WHERE chat_id = ? ORDER BY id DESC LIMIT ?
                        )
                        """,
                        (chat_id, chat_id, _MAX_MSGS_PER_GROUP),
                    )
                finally:
                    conn.close()
            except Exception as exc:
                state.log.debug("group_bus record_message ignored: %s", exc)

    def update_message_id(self, chat_id: str, old_msg_id: str, new_msg_id: str) -> None:
        """Replace a synthetic bot msg_id with the real Feishu `om_...` message_id for exact API dedup."""
        if not self.is_enabled() or not chat_id or not old_msg_id or not new_msg_id or old_msg_id == new_msg_id:
            return
        with self._lock:
            try:
                conn = self._connect()
                try:
                    conn.execute(
                        "UPDATE OR IGNORE group_messages SET msg_id = ? WHERE chat_id = ? AND msg_id = ?",
                        (new_msg_id, chat_id, old_msg_id),
                    )
                finally:
                    conn.close()
            except Exception as exc:
                state.log.debug("group_bus update_message_id ignored: %s", exc)

    def get_message_by_id(self, chat_id: str, msg_id: str) -> dict[str, Any] | None:
        if not self.is_enabled() or not chat_id or not msg_id:
            return None
        with self._lock:
            try:
                conn = self._connect()
                try:
                    row = conn.execute(
                        "SELECT msg_id, sender_id, sender_name, sender_kind, bot_handle, content, created_at "
                        "FROM group_messages WHERE chat_id = ? AND msg_id = ? LIMIT 1",
                        (chat_id, msg_id),
                    ).fetchone()
                    return dict(row) if row else None
                finally:
                    conn.close()
            except Exception:
                return None

    def is_recorded_bot_message(self, chat_id: str, msg_id: str) -> bool:
        """Return True if `msg_id` was already written into `group_bus` as a bot message."""
        row = self.get_message_by_id(chat_id, msg_id)
        return bool(row and str(row.get("sender_kind") or "").lower() == "bot")

    def get_recent_messages(
        self,
        chat_id: str,
        limit: int | None = None,
        exclude_msg_id: str = "",
    ) -> list[dict[str, Any]]:
        if not self.is_enabled() or not chat_id:
            return []
        max_msgs, _ = self.get_context_limits()
        eff_limit = max_msgs if limit is None else max(0, limit)
        if eff_limit == 0:
            return []
        with self._lock:
            try:
                conn = self._connect()
                try:
                    if exclude_msg_id:
                        rows = conn.execute(
                            "SELECT msg_id, sender_id, sender_name, sender_kind, bot_handle, content, created_at "
                            "FROM group_messages WHERE chat_id = ? AND msg_id != ? ORDER BY id DESC LIMIT ?",
                            (chat_id, exclude_msg_id, eff_limit),
                        ).fetchall()
                    else:
                        rows = conn.execute(
                            "SELECT msg_id, sender_id, sender_name, sender_kind, bot_handle, content, created_at "
                            "FROM group_messages WHERE chat_id = ? ORDER BY id DESC LIMIT ?",
                            (chat_id, eff_limit),
                        ).fetchall()
                    return [dict(r) for r in reversed(rows)]
                finally:
                    conn.close()
            except Exception:
                return []

    def count_messages(self, chat_id: str) -> int:
        if not self.is_enabled() or not chat_id:
            return 0
        with self._lock:
            try:
                conn = self._connect()
                try:
                    row = conn.execute(
                        "SELECT COUNT(*) AS c FROM group_messages WHERE chat_id = ?",
                        (chat_id,),
                    ).fetchone()
                    return int(row["c"]) if row else 0
                finally:
                    conn.close()
            except Exception:
                return 0

    def resolve_feishu_sender_label(
        self,
        msg: dict[str, Any],
        users_map: dict[str, Any] | None = None,
        bots_by_app_id: dict[str, dict[str, Any]] | None = None,
    ) -> str:
        """Resolve a human/bot display tag for an `im.v1.message.list` record."""
        stype = str(msg.get("sender_type") or "").strip().lower()
        sid = str(msg.get("sender_id") or "").strip()
        sname = str(msg.get("sender_name") or "").strip()
        if stype == "app":
            with state.cfg_lock:
                self_app_id = str(state.cfg.get("app_id") or "").strip()
            if self_app_id and sid == self_app_id:
                return f"🤖@{self.get_bot_handle()}"
            bmap = bots_by_app_id if bots_by_app_id is not None else self.list_known_bots_by_app_id()
            if sid and sid in bmap:
                return f"🤖@{bmap[sid]['bot_handle']}"
            if sname:
                return f"🤖{sname}"
            return f"🤖外部机器人_{state.short_id(sid)}" if sid else "🤖机器人"
        if users_map and sid:
            u = users_map.get(sid)
            if isinstance(u, dict):
                lbl = str(u.get("alias") or u.get("feishu_name") or "").strip()
                if lbl:
                    return lbl
        if sname:
            return sname
        return f"用户_{state.short_id(sid)}" if sid else "群成员"

    def format_recent_timeline_block(
        self,
        chat_id: str,
        exclude_msg_id: str = "",
        feishu_messages: list[dict[str, Any]] | None = None,
    ) -> str:
        """
        Build a compact recent group timeline snippet merging local `group_bus` records
        with optional live Feishu `im.v1.message.list` messages (including external bots!).
        """
        max_msgs, max_chars = self.get_context_limits()
        if max_msgs == 0:
            return ""
        local_msgs = self.get_recent_messages(chat_id, limit=max_msgs, exclude_msg_id=exclude_msg_id)
        entries: list[dict[str, Any]] = []
        seen_ids: set[str] = set()
        for idx, m in enumerate(local_msgs):
            mid = str(m.get("msg_id") or "").strip()
            if exclude_msg_id and mid == exclude_msg_id:
                continue
            tag = f"🤖@{m['bot_handle']}" if m["sender_kind"] == "bot" and m["bot_handle"] else str(m["sender_name"])
            entries.append({
                "msg_id": mid,
                "tag": tag,
                "content": str(m.get("content") or ""),
                "created_at": float(m.get("created_at") or 0.0),
                "seq": idx,
                "source": "bus",
            })
            if mid:
                seen_ids.add(mid)

        if feishu_messages:
            with state.acl_lock:
                users_map = (state.load_acl().get("users") or {})
            bots_by_app_id = self.list_known_bots_by_app_id()
            base_seq = len(entries)
            for idx, fm in enumerate(feishu_messages):
                mid = str(fm.get("msg_id") or "").strip()
                if exclude_msg_id and mid == exclude_msg_id:
                    continue
                if mid and mid in seen_ids:
                    # Upgrade generic local `用户_xxxxxx` label if Feishu returned real sender_name
                    fm_name = str(fm.get("sender_name") or "").strip()
                    if fm_name:
                        for ex in entries:
                            if ex["msg_id"] == mid and ex["tag"].startswith("用户_"):
                                ex["tag"] = self.resolve_feishu_sender_label(fm, users_map, bots_by_app_id)
                                break
                    continue
                content = str(fm.get("content") or "").strip()
                if not content:
                    continue
                tag = self.resolve_feishu_sender_label(fm, users_map, bots_by_app_id)
                f_ts = float(fm.get("created_at") or 0.0)
                norm_prefix = re.sub(r"\s+", " ", content)[:40]
                # Fuzzy-dedup against legacy synthetic `bot_<handle>_...` records within 30s
                dup_synth = False
                if str(fm.get("sender_type") or "").lower() == "app":
                    for ex in entries:
                        if (
                            ex["source"] == "bus"
                            and ex["msg_id"].startswith("bot_")
                            and ex["tag"] == tag
                            and re.sub(r"\s+", " ", ex["content"])[:40] == norm_prefix
                            and (f_ts == 0.0 or ex["created_at"] == 0.0 or abs(ex["created_at"] - f_ts) <= 30.0)
                        ):
                            dup_synth = True
                            break
                if dup_synth:
                    continue
                entries.append({
                    "msg_id": mid,
                    "tag": tag,
                    "content": content,
                    "created_at": f_ts,
                    "seq": base_seq + idx,
                    "source": "feishu",
                })
                if mid:
                    seen_ids.add(mid)
            entries.sort(key=lambda e: (e["created_at"], e["seq"]))
            if len(entries) > max_msgs:
                entries = entries[-max_msgs:]

        if not entries:
            return ""

        lines: list[str] = []
        used = 0
        for e in reversed(entries):
            snippet = re.sub(r"\s+", " ", str(e["content"])).strip()
            if len(snippet) > 320:
                snippet = snippet[:317] + "…"
            line = f"- {e['tag']}: {snippet}"
            if used + len(line) > max_chars and lines:
                break
            lines.append(line)
            used += len(line) + 1

        if not lines:
            return ""
        lines.reverse()
        return (
            "[本群近期上下文时间线（含未 @ 你的群友讨论、其他协作机器人与外部机器人回复，供衔接语境）]\n"
            + "\n".join(lines)
            + "\n[/近期上下文]"
        )

    def is_group_paused(self, chat_id: str) -> tuple[bool, float]:
        if not self.is_enabled() or not chat_id:
            return False, 0.0
        now = time.time()
        with self._lock:
            try:
                conn = self._connect()
                try:
                    row = conn.execute(
                        "SELECT paused_until FROM bus_group_state WHERE chat_id = ?",
                        (chat_id,),
                    ).fetchone()
                    if row and float(row["paused_until"]) > now:
                        return True, float(row["paused_until"]) - now
                    return False, 0.0
                finally:
                    conn.close()
            except Exception:
                return False, 0.0

    def stop_group(self, chat_id: str, by_label: str, pause_secs: int = 300) -> int:
        """Emergency brake: cancel all pending handoffs for `chat_id` and pause handoffs for `pause_secs`."""
        if not self.is_enabled() or not chat_id:
            return 0
        now = time.time()
        until = now + max(30, pause_secs)
        with self._lock:
            try:
                conn = self._connect()
                try:
                    cur = conn.execute(
                        "UPDATE bus_handoffs SET status='cancelled', finished_at=? "
                        "WHERE chat_id = ? AND status = 'pending'",
                        (now, chat_id),
                    )
                    cancelled = cur.rowcount or 0
                    conn.execute(
                        """
                        INSERT INTO bus_group_state(chat_id, paused_until, paused_by, updated_at)
                        VALUES (?, ?, ?, ?)
                        ON CONFLICT(chat_id) DO UPDATE SET
                            paused_until=excluded.paused_until,
                            paused_by=excluded.paused_by,
                            updated_at=excluded.updated_at
                        """,
                        (chat_id, until, by_label or "", now),
                    )
                    return cancelled
                finally:
                    conn.close()
            except Exception:
                return 0

    def resume_group(self, chat_id: str) -> None:
        if not self.is_enabled() or not chat_id:
            return
        now = time.time()
        with self._lock:
            try:
                conn = self._connect()
                try:
                    conn.execute(
                        """
                        INSERT INTO bus_group_state(chat_id, paused_until, paused_by, updated_at)
                        VALUES (?, 0, '', ?)
                        ON CONFLICT(chat_id) DO UPDATE SET
                            paused_until=0,
                            paused_by='',
                            updated_at=excluded.updated_at
                        """,
                        (chat_id, now),
                    )
                finally:
                    conn.close()
            except Exception:
                pass

    def enqueue_handoff(
        self,
        chat_id: str,
        to_bot: str,
        origin_sender_id: str,
        origin_sender_name: str,
        root_msg_id: str,
        prompt: str,
        hop_count: int = 1,
        from_bot: str | None = None,
        mode: str = "handoff",
        deliver_after: float = 0.0,
        max_hops_override: int | None = None,
    ) -> tuple[bool, str, str]:
        """
        Enqueue a bot-to-bot handoff (or natural `mode='banter'` turn) with hard anti-loop guards:
          - Rejects self-handoff
          - Rejects when group is paused via `/stop`
          - Rejects when `hop_count > max_hops`
        Returns `(ok, handoff_id, error_message)`.
        """
        if not self.is_enabled():
            return False, "", "群聊协作总线未启用。"
        src = (from_bot or self.get_bot_handle()).strip().lower()
        dst = self.resolve_bot_handle(to_bot)
        clean_prompt = (prompt or "").strip()
        eff_mode = "banter" if str(mode or "").strip().lower() == "banter" else "handoff"
        if not dst or not clean_prompt:
            return False, "", "接棒目标机器人和任务内容不能为空。"
        if dst == src:
            return False, "", f"禁止自接棒（`@{src}` 不能接棒给自己，防止死循环）。"
        if max_hops_override is not None:
            hard_cap = _MAX_BANTER_HOPS if eff_mode == "banter" else _MAX_ALLOWED_HOPS
            max_hops = max(1, min(int(max_hops_override), hard_cap))
        else:
            max_hops = self.get_max_hops()
        if hop_count > max_hops:
            return False, "", f"已触发死循环熔断上限（最多连续接棒 {max_hops} 棒，已停止继续转交）。"
        paused, rem = self.is_group_paused(chat_id)
        if paused:
            return False, "", f"本群协作接棒已处于 `/stop` 暂停状态（剩余约 {int(rem)} 秒，发 `/resume` 恢复）。"

        hid = uuid.uuid4().hex[:8]
        now = time.time()
        eff_deliver = max(0.0, float(deliver_after or 0.0))
        with self._lock:
            try:
                conn = self._connect()
                try:
                    conn.execute(
                        """
                        INSERT INTO bus_handoffs
                            (handoff_id, chat_id, from_bot, to_bot, origin_sender_id, origin_sender_name,
                             root_msg_id, hop_count, prompt, status, mode, deliver_after, max_hops_cap, created_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?, ?, ?)
                        """,
                        (
                            hid,
                            chat_id,
                            src,
                            dst,
                            origin_sender_id or "",
                            origin_sender_name or "群成员",
                            root_msg_id or hid,
                            hop_count,
                            clean_prompt[:4000],
                            eff_mode,
                            eff_deliver,
                            max_hops,
                            now,
                        ),
                    )
                finally:
                    conn.close()
                return True, hid, ""
            except Exception as exc:
                return False, "", f"写入接棒队列失败：{exc}"

    def claim_next_handoff(self, bot_handle: str | None = None) -> dict[str, Any] | None:
        """Atomically claim one due pending handoff targeted at `bot_handle`."""
        if not self.is_enabled():
            return None
        target = (bot_handle or self.get_bot_handle()).strip().lower()
        now = time.time()
        with self._lock:
            try:
                conn = self._connect()
                try:
                    conn.execute("BEGIN IMMEDIATE")
                    row = conn.execute(
                        """
                        SELECT h.* FROM bus_handoffs h
                        LEFT JOIN bus_group_state s ON s.chat_id = h.chat_id
                        WHERE h.to_bot = ? AND h.status = 'pending'
                          AND COALESCE(h.deliver_after, 0) <= ?
                          AND COALESCE(s.paused_until, 0) <= ?
                        ORDER BY h.created_at ASC
                        LIMIT 1
                        """,
                        (target, now, now),
                    ).fetchone()
                    if not row:
                        conn.execute("COMMIT")
                        return None
                    conn.execute(
                        "UPDATE bus_handoffs SET status='running', claimed_at=? WHERE handoff_id=?",
                        (now, row["handoff_id"]),
                    )
                    conn.execute("COMMIT")
                    return dict(row)
                except Exception:
                    try:
                        conn.execute("ROLLBACK")
                    except Exception:
                        pass
                    return None
                finally:
                    conn.close()
            except Exception:
                return None

    def has_active_banter(self, chat_id: str) -> bool:
        """Return True if `chat_id` already has a pending or recently-running banter turn."""
        if not self.is_enabled() or not chat_id:
            return False
        now = time.time()
        stale_cutoff = now - 300.0
        with self._lock:
            try:
                conn = self._connect()
                try:
                    row = conn.execute(
                        """
                        SELECT 1 FROM bus_handoffs
                        WHERE chat_id = ? AND mode = 'banter'
                          AND (status = 'pending' OR (status = 'running' AND claimed_at >= ?))
                        LIMIT 1
                        """,
                        (chat_id, stale_cutoff),
                    ).fetchone()
                    return row is not None
                finally:
                    conn.close()
            except Exception:
                return False

    def cancel_group_banter(self, chat_id: str) -> int:
        """Cancel all pending banter turns for `chat_id`."""
        if not self.is_enabled() or not chat_id:
            return 0
        now = time.time()
        with self._lock:
            try:
                conn = self._connect()
                try:
                    cur = conn.execute(
                        "UPDATE bus_handoffs SET status='cancelled', finished_at=? "
                        "WHERE chat_id = ? AND mode = 'banter' AND status = 'pending'",
                        (now, chat_id),
                    )
                    return cur.rowcount or 0
                finally:
                    conn.close()
            except Exception:
                return 0

    def get_kv(self, namespace: str, key: str, default: str = "") -> str:
        if not self.is_enabled() or not namespace or not key:
            return default
        with self._lock:
            try:
                conn = self._connect()
                try:
                    row = conn.execute(
                        "SELECT value FROM bus_kv WHERE namespace = ? AND key = ?",
                        (namespace, key),
                    ).fetchone()
                    return str(row["value"]) if row else default
                finally:
                    conn.close()
            except Exception:
                return default

    def set_kv(self, namespace: str, key: str, value: str) -> None:
        if not self.is_enabled() or not namespace or not key:
            return
        with self._lock:
            try:
                conn = self._connect()
                try:
                    conn.execute(
                        """
                        INSERT INTO bus_kv(namespace, key, value, updated_at)
                        VALUES (?, ?, ?, ?)
                        ON CONFLICT(namespace, key) DO UPDATE SET
                            value=excluded.value,
                            updated_at=excluded.updated_at
                        """,
                        (namespace, key, str(value), time.time()),
                    )
                finally:
                    conn.close()
            except Exception as exc:
                state.log.debug("group_bus set_kv ignored: %s", exc)

    def delete_kv(self, namespace: str, key: str) -> None:
        if not self.is_enabled() or not namespace or not key:
            return
        with self._lock:
            try:
                conn = self._connect()
                try:
                    conn.execute("DELETE FROM bus_kv WHERE namespace = ? AND key = ?", (namespace, key))
                finally:
                    conn.close()
            except Exception:
                pass

    def finish_handoff(self, handoff_id: str, ok: bool) -> None:
        if not self.is_enabled() or not handoff_id:
            return
        with self._lock:
            try:
                conn = self._connect()
                try:
                    conn.execute(
                        "UPDATE bus_handoffs SET status=?, finished_at=? WHERE handoff_id=?",
                        ("done" if ok else "failed", time.time(), handoff_id),
                    )
                finally:
                    conn.close()
            except Exception:
                pass

    def get_group_free_owner(self, chat_id: str) -> tuple[str, str]:
        """Return `(bot_handle, mode)` for the group's designated non-@ responder, or `('', 'at')`."""
        if not self.is_enabled() or not chat_id:
            return "", "at"
        with self._lock:
            try:
                conn = self._connect()
                try:
                    row = conn.execute(
                        "SELECT bot_handle, mode FROM bus_group_free_mode WHERE chat_id = ?",
                        (chat_id,),
                    ).fetchone()
                    if not row:
                        return "", "at"
                    h = str(row["bot_handle"] or "").strip().lower()
                    m = str(row["mode"] or "at").strip().lower()
                    if m not in ("free", "smart") or not h:
                        return "", "at"
                    return h, m
                finally:
                    conn.close()
            except Exception:
                return "", "at"

    def set_group_free_owner(self, chat_id: str, bot_handle: str, mode: str) -> None:
        """
        Designate or clear the single non-@ free/smart responder for `chat_id` on the shared bus.
        Prevents multiple bots in the same group from double-replying to unmentioned messages.
        """
        if not self.is_enabled() or not chat_id:
            return
        m = (mode or "at").strip().lower()
        h = (bot_handle or "").strip().lower()
        now = time.time()
        with self._lock:
            try:
                conn = self._connect()
                try:
                    if m in ("free", "smart") and h:
                        conn.execute(
                            """
                            INSERT INTO bus_group_free_mode(chat_id, bot_handle, mode, updated_at)
                            VALUES (?, ?, ?, ?)
                            ON CONFLICT(chat_id) DO UPDATE SET
                                bot_handle=excluded.bot_handle,
                                mode=excluded.mode,
                                updated_at=excluded.updated_at
                            """,
                            (chat_id, h, m, now),
                        )
                    else:
                        if h:
                            conn.execute(
                                "DELETE FROM bus_group_free_mode WHERE chat_id = ? AND bot_handle = ?",
                                (chat_id, h),
                            )
                        else:
                            conn.execute(
                                "DELETE FROM bus_group_free_mode WHERE chat_id = ?",
                                (chat_id,),
                            )
                finally:
                    conn.close()
            except Exception as exc:
                state.log.debug("group_bus set_group_free_owner ignored: %s", exc)

    def claim_group_message(self, chat_id: str, msg_id: str, bot_handle: str | None = None) -> bool:
        """
        Atomically claim a group `msg_id` across all bots sharing this SQLite bus.
        Returns True ONLY to the first winning bot (guarantees zero multi-bot double replies).
        """
        if not msg_id:
            return False
        if not self.is_enabled():
            return True
        h = (bot_handle or self.get_bot_handle()).strip().lower()
        now = time.time()
        with self._lock:
            try:
                conn = self._connect()
                try:
                    cur = conn.execute(
                        "INSERT OR IGNORE INTO bus_msg_claims(msg_id, chat_id, bot_handle, claimed_at) "
                        "VALUES (?, ?, ?, ?)",
                        (msg_id, chat_id or "", h, now),
                    )
                    won = (cur.rowcount or 0) == 1
                    # Bound table size by pruning claims older than 24h
                    conn.execute("DELETE FROM bus_msg_claims WHERE claimed_at < ?", (now - 86400,))
                    return won
                finally:
                    conn.close()
            except Exception:
                return True


group_bus = GroupBus()
