"""
Global Self-Evolving Knowledge & Lesson Distillation Plugin for GravBox.

Copy to `<BASE_DIR>/plugins/evolve.py` on each collaborating bot instance sharing the same
SQLite `group_bus` directory so all bots continuously learn from real experience — mistakes,
timeouts, user corrections, and technical discoveries — WITHOUT ever altering bot persona
or speaking style ("进化只是了解得更多，不改人设").

How the closed-loop self-evolution works:
  1. Signal Capture (`on_turn_complete`): passively observes every interactive turn, handoff,
     and background subagent (successes, failures, timeouts, user corrections & praise).
  2. Closed-Loop Reinforcement: tracks which lessons were injected into each turn; adjusts
     lesson weights upward on smooth/praised turns and downward on failures or user corrections.
  3. Background LLM Distillation: periodically (or on `/evolve run`) distills accumulated
     high-signal episodes into concise, non-duplicate knowledge lessons (`add` / `merge` /
     `deprecate`), protected by strict persona-preservation guards, secret/PII filters, and
     lossless version snapshots for 1-click `/evolve rollback`.
  4. Relevance-Ranked Retrieval (`on_before_prompt`): injects ONLY the Top-K most relevant
     active lessons (compact budget, skipped on casual banter) so context stays lean and sharp.
  5. Survival-of-the-Fittest Pruning: unused or repeatedly unhelpful unpinned lessons decay
     and archive automatically (`status='pruned'`), keeping the knowledge base clean.

Visibility & Security Invariants:
  - Global lessons (`visibility='global'`) are shared across all bots and all chats.
  - Owner DM private/sensitive operational notes auto-scope to `owner_private` (Owner DM only).
  - Guest DM lessons auto-scope to `session:<open_id>` (strict cross-user DM isolation).
  - Stored in host-side SQLite (`0600` root-only, inside `group_bus` dir which is hidden from
    guest sandboxes via `STATIC_INACCESSIBLE_PATHS`).

Commands (usable in DM and Group without @mention):
  - `/evolve` / `/evolve status`         Show evolution generation, stats & top lessons
  - `/evolve list [query|cat|pruned]`    Browse active (or filtered/pruned) lessons
  - `/evolve add [--private] <lesson>`   Teach a new knowledge/pitfall lesson immediately
  - `/evolve run`                        Trigger an immediate background distillation cycle
  - `/evolve good <id>` / `bad <id>`     Upvote or downvote a lesson's weight
  - `/evolve pin <id>` / `unpin <id>`    Lock/unlock a lesson from decay & pruning (Owner)
  - `/evolve del <id>`                   Archive/remove a lesson (Owner)
  - `/evolve promote <id>` / `demote`    Move a lesson between `owner_private` & `global` (Owner DM)
  - `/evolve history`                    List evolution snapshots & recent cycle summaries
  - `/evolve rollback [snapshot_id]`     Restore knowledge base to a prior snapshot (Owner)
  - `/evolve on` / `/evolve off`         Toggle automatic background distillation (Owner)

Natural-language group triggers (no `/` or `@mention` needed):
  - `全局记住：<知识或避坑经验>` / `进化记住：<经验>` / `记入经验库：<经验>`
  - `进化复盘` / `复盘进化`

Optional `config.json` -> `plugins.config.evolve`:
  {
    "db_path": "",
    "max_inject_lessons": 5,
    "max_inject_chars": 900,
    "max_active_lessons": 80,
    "min_episodes_to_distill": 5,
    "min_high_prio_to_distill": 2,
    "distill_cooldown_mins": 30,
    "distill_timeout_secs": 120,
    "distill_model": "",
    "preferred_distiller": "agy",
    "prune_min_weight": 0.35,
    "prune_unused_days": 45,
    "poll_secs": 60.0,
    "natural_trigger": true,
    "auto_start_scheduler": true
  }
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import tempfile
import threading
import time
import uuid
from typing import Any, Callable

from gravbox import backends, state
from gravbox.plugins import GravBoxPlugin, PluginAPI

_VALID_CATEGORIES = ("knowledge", "pitfall", "workflow", "env", "preference")
_CAT_LABELS = {
    "knowledge": "知识",
    "pitfall": "避坑",
    "workflow": "流程",
    "env": "环境",
    "preference": "偏好",
}

# Strip injected context wrapper blocks so retrieval matches the user's real active query
_INJECTED_BLOCK_RES = (
    re.compile(r"\[机器人共享公开人设与群聊设定.*?\[/机器人人设\]\s*", re.DOTALL),
    re.compile(r"\[本群公共长期记忆.*?\[/本群公共长期记忆\]\s*", re.DOTALL),
    re.compile(r"\[本群近期上下文时间线.*?\[/近期上下文\]\s*", re.DOTALL),
    re.compile(r"\[你参与过的群聊公共记忆.*?\[/群聊公共记忆\]\s*", re.DOTALL),
    re.compile(r"\[当前发言人的个人背景.*?\[/个人背景\]\s*", re.DOTALL),
    re.compile(r"\[宿主机图形桌面与浏览器能力.*?\[/宿主机图形桌面与浏览器能力\]\s*", re.DOTALL),
    re.compile(r"\[自我进化经验库.*?\[/自我进化经验库\]\s*", re.DOTALL),
    re.compile(r"\[同群在线协作机器人：[^\]]+\]\s*"),
)

# Guard 1: NEVER allow evolution to modify persona, speaking style, catchphrases, or character roleplay
_PERSONA_OVERRIDE_RES = (
    re.compile(r"(?:修改|改变|更换|调整|切换|取消|去掉|删掉|弱化|不要保持)(?:机器人|你的|原本|现有)?(?:人设|性格|角色设定|口癖|说话风格|语气风格)"),
    re.compile(r"(?:不要再?|别再?|禁止|停止)(?:卖萌|撒娇|用猫娘|用狐娘|用鲸鱼娘|用二次元|带表情动作|写动作描写|自称本大小姐)"),
    re.compile(r"(?:说话(?:语气|风格)|回复(?:语气|风格)|语气)(?:应该|必须|要|一律)?(?:改成|改为|更严肃|更正式|更冷淡|像客服|不要俏皮)"),
    re.compile(r"^(?:请)?(?:扮演成|切换成|改成)(?:.*?)(?:人设|角色|风格)"),
)

# Guard 2: NEVER store credentials, API keys, OAuth codes, private keys, or secret filenames
_SECRET_LEAK_RES = (
    re.compile(r"\bsk-[A-Za-z0-9_\-]{12,}\b"),
    re.compile(r"\b(?:ghp|gho|github_pat)_[A-Za-z0-9_]{12,}\b"),
    re.compile(r"\b4/0A[A-Za-z0-9_\-]{16,}\b"),
    re.compile(r"BEGIN [A-Z ]*PRIVATE KEY"),
    re.compile(r"(?:app_secret|api[_\-]?key|access[_\-]?token|refresh[_\-]?token|password|passwd|secret_key)\s*[:=]\s*\S{6,}", re.IGNORECASE),
    re.compile(r"\b(?:antigravity-oauth-token|watch_ro_api\.json|live_api\.json|testnet_api\.json|login\.key|provider_config\.json)\b", re.IGNORECASE),
)

# Guard 3: Owner DM private topics auto-scope to `owner_private` so they never leak into group chats
_OWNER_PRIVATE_TOPIC_RE = re.compile(
    r"(?:\b(?:\d{1,3}\.){3}\d{1,3}\b|实盘|持仓|仓位|钱包余额|账户净值|爆仓|杠杆倍数|合约账户|私聊机密|宿主机密码|ssh私钥|root密码)",
    re.IGNORECASE,
)

# Episode signal classifiers (lightweight regex, zero LLM cost per turn)
_CORRECTION_RE = re.compile(
    r"(?:不对|你错了|搞错了|弄错了|理解错了|不是这样|不要这样|别这样|别再|下次注意|以后注意|以后遇到|坑在于|真正原因是|其实是因为|其实应该|你漏了|你忘了|记住了|记住这个)"
)
_PRAISE_RE = re.compile(
    r"^(?:不错|很不错|挺好|很好|可以|稳|牛|牛逼|准确|对了|靠谱|好使|搞定了|赞|完美|谢谢|感谢|厉害|没毛病|就这么干)[！!。.~～呀啊哈\s]*$"
)
_KNOWLEDGE_GAIN_RE = re.compile(
    r"(?:根因|原因在于|解决方案|修复方式|注意[：:]|结论[：:]|实测|坑在于|兼容|限制|规范|约定|依赖|接口要求|参数|路径|权限|报错|超时|workaround|root cause|fix)",
    re.IGNORECASE,
)

# Natural-language group triggers
_NAT_ADD_RE = re.compile(
    r"^(?:全局记住|进化记住|记入经验库|写入经验库|记住这条经验|经验库记住)[：:\s]+(.+)$",
    re.DOTALL,
)
_NAT_RUN_RE = re.compile(
    r"^(?:进化复盘|复盘进化|跑一次进化|开始进化复盘|触发进化复盘)[吧！!。.\s]*$"
)

_ASCII_WORD_RE = re.compile(r"[a-z0-9][a-z0-9._\-/]{1,31}", re.IGNORECASE)
_CJK_RUN_RE = re.compile(r"[\u4e00-\u9fff]{2,}")
_STOP_WORDS = {
    "the", "and", "for", "with", "that", "this", "from", "have", "are", "was", "not", "you", "your",
    "一个", "这个", "那个", "什么", "怎么", "一下", "我们", "你们", "他们", "可以", "需要", "已经", "就是",
    "还是", "如果", "因为", "所以", "但是", "然后", "现在", "刚才", "大家", "群里", "机器人",
}


def _contains_secret(text: str) -> bool:
    s = (text or "").strip()
    if not s:
        return False
    return any(rx.search(s) for rx in _SECRET_LEAK_RES)


def _is_persona_override(text: str) -> bool:
    s = re.sub(r"\s+", " ", (text or "")).strip()
    if not s:
        return False
    return any(rx.search(s) for rx in _PERSONA_OVERRIDE_RES)


def _is_owner_private_topic(text: str) -> bool:
    s = (text or "").strip()
    if not s:
        return False
    return bool(_OWNER_PRIVATE_TOPIC_RE.search(s))


def _extract_tokens(text: str) -> set[str]:
    """Extract normalized ASCII words + CJK character bigrams for fast lexical scoring."""
    s = (text or "").lower()
    toks: set[str] = set()
    for w in _ASCII_WORD_RE.findall(s):
        w_clean = w.strip("._-/")
        if len(w_clean) >= 2 and w_clean not in _STOP_WORDS:
            toks.add(w_clean)
    for run in _CJK_RUN_RE.findall(s):
        if len(run) <= 4 and run not in _STOP_WORDS:
            toks.add(run)
        for i in range(len(run) - 1):
            bg = run[i : i + 2]
            if bg not in _STOP_WORDS:
                toks.add(bg)
    return toks


def _auto_keywords(title: str, lesson: str, limit: int = 8) -> list[str]:
    combined = f"{title} {lesson}"
    seen: list[str] = []
    for w in _ASCII_WORD_RE.findall(combined):
        wl = w.strip("._-/").lower()
        if len(wl) >= 2 and wl not in _STOP_WORDS and wl not in seen:
            seen.append(wl)
    for run in _CJK_RUN_RE.findall(combined):
        seg = run[:6]
        if seg not in _STOP_WORDS and seg not in seen:
            seen.append(seg)
        if len(run) >= 2:
            bg = run[:2]
            if bg not in _STOP_WORDS and bg not in seen:
                seen.append(bg)
    return seen[:limit]


def _jaccard_similarity(a: str, b: str) -> float:
    ta = _extract_tokens(a)
    tb = _extract_tokens(b)
    if not ta or not tb:
        return 0.0
    inter = len(ta & tb)
    union = len(ta | tb)
    return (inter / union) if union else 0.0


def _extract_active_query(prompt: str) -> str:
    """Strip host-injected persona/memory/timeline wrappers to isolate the live turn query."""
    cleaned = prompt or ""
    for rx in _INJECTED_BLOCK_RES:
        cleaned = rx.sub("", cleaned)
    cleaned = cleaned.strip()
    if len(cleaned) > 1200:
        cleaned = cleaned[-1200:]
    return cleaned


def _extract_json_object(raw: str) -> dict[str, Any] | None:
    """Robustly extract a top-level JSON object from LLM output (with or without code fences)."""
    text = (raw or "").strip()
    if not text:
        return None
    # Strip markdown code fence if present
    fence = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.DOTALL | re.IGNORECASE)
    if fence:
        try:
            obj = json.loads(fence.group(1))
            if isinstance(obj, dict):
                return obj
        except Exception:
            pass
    dec = json.JSONDecoder()
    pos = 0
    best: dict[str, Any] | None = None
    while pos < len(text):
        idx = text.find("{", pos)
        if idx < 0:
            break
        try:
            obj, end = dec.raw_decode(text, idx)
            if isinstance(obj, dict) and any(k in obj for k in ("add", "merge", "deprecate")):
                best = obj
            pos = max(end, idx + 1)
        except Exception:
            pos = idx + 1
    return best


class EvolvePlugin(GravBoxPlugin):
    name = "evolve"
    version = "1.0.0"
    description = "全局经验蒸馏与自我进化插件（从踩坑/超时/纠正中沉淀客观知识与避坑规则，按命中率注入与淘汰，不改人设）"
    scope = "all"
    commands = {"/evolve"}
    lock_free_commands = {"/evolve"}
    help_lines = (
        "- **全局自我进化经验库**（只增知识不改人设）：直接说 `全局记住：<经验>` 或 `进化复盘`，机器人们会自动沉淀、共享并在需要时按相关性带入",
        "- **`/evolve [status|list|add|run|good|bad|pin|del|history|rollback|on|off]`**：查看/教学/触发复盘/回滚全局进化经验库",
    )

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._init_db_path: Path | None = None
        self._stop_ev = threading.Event()
        self._thread: threading.Thread | None = None
        self._api: PluginAPI | None = None
        # Per-session tracking for closed-loop reinforcement:
        #   _turn_injected[session_key] = (ts, [lesson_ids]) -> consumed on current on_turn_complete
        #   _prev_injected[session_key] = (ts, [lesson_ids]) -> attributed if NEXT user message is correction/praise
        self._turn_injected: dict[str, tuple[float, list[str]]] = {}
        self._prev_injected: dict[str, tuple[float, list[str]]] = {}
        # Optional test hook to override LLM distillation runner
        self._distill_runner_override: Callable[[str], tuple[bool, str]] | None = None

    @staticmethod
    def _cfg(api: PluginAPI | None) -> dict[str, Any]:
        raw = (api.get_plugin_config("evolve") or {}) if api is not None else {}
        return {
            "db_path": str(raw.get("db_path") or "").strip(),
            "max_inject_lessons": max(1, min(10, int(raw.get("max_inject_lessons", 5)))),
            "max_inject_chars": max(200, min(2400, int(raw.get("max_inject_chars", 900)))),
            "max_active_lessons": max(10, min(300, int(raw.get("max_active_lessons", 80)))),
            "min_episodes_to_distill": max(2, min(40, int(raw.get("min_episodes_to_distill", 5)))),
            "min_high_prio_to_distill": max(1, min(20, int(raw.get("min_high_prio_to_distill", 2)))),
            "distill_cooldown_mins": max(1.0, min(1440.0, float(raw.get("distill_cooldown_mins", 30.0)))),
            "distill_timeout_secs": max(30, min(300, int(raw.get("distill_timeout_secs", 120)))),
            "distill_model": str(raw.get("distill_model") or "").strip(),
            "preferred_distiller": str(raw.get("preferred_distiller", "agy")).strip().lower(),
            "prune_min_weight": max(0.1, min(0.9, float(raw.get("prune_min_weight", 0.35)))),
            "prune_unused_days": max(7.0, min(365.0, float(raw.get("prune_unused_days", 45.0)))),
            "poll_secs": max(5.0, min(600.0, float(raw.get("poll_secs", 60.0)))),
            "natural_trigger": bool(raw.get("natural_trigger", True)),
            "auto_start_scheduler": bool(raw.get("auto_start_scheduler", True)),
        }

    def get_db_path(self, api: PluginAPI | None = None) -> Path:
        eff_api = api or self._api
        cfg = self._cfg(eff_api)
        if cfg["db_path"]:
            return Path(cfg["db_path"])
        bus = eff_api.group_bus if eff_api is not None else None
        if bus is not None and bus.is_enabled():
            try:
                return Path(bus.get_db_path()).parent / "evolve.db"
            except Exception:
                pass
        return state.BASE_DIR / "evolve.db"

    def _connect(self, api: PluginAPI | None = None) -> sqlite3.Connection:
        db_path = self.get_db_path(api)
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

    @staticmethod
    def _init_schema(conn: sqlite3.Connection) -> None:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS evolve_lessons (
                lesson_id TEXT PRIMARY KEY,
                category TEXT NOT NULL DEFAULT 'knowledge',
                title TEXT NOT NULL,
                lesson TEXT NOT NULL,
                keywords TEXT NOT NULL DEFAULT '[]',
                visibility TEXT NOT NULL DEFAULT 'global',
                source_bot TEXT NOT NULL DEFAULT '',
                weight REAL NOT NULL DEFAULT 1.0,
                injected_count INTEGER NOT NULL DEFAULT 0,
                useful_hits INTEGER NOT NULL DEFAULT 0,
                neg_hits INTEGER NOT NULL DEFAULT 0,
                pinned INTEGER NOT NULL DEFAULT 0,
                status TEXT NOT NULL DEFAULT 'active',
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL,
                last_injected_at REAL NOT NULL DEFAULT 0
            );
            CREATE INDEX IF NOT EXISTS idx_ev_status_vis ON evolve_lessons(status, visibility);

            CREATE TABLE IF NOT EXISTS evolve_episodes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                chat_id TEXT NOT NULL,
                chat_type TEXT NOT NULL,
                session_key TEXT NOT NULL,
                visibility TEXT NOT NULL DEFAULT 'global',
                bot_handle TEXT NOT NULL DEFAULT '',
                backend TEXT NOT NULL DEFAULT '',
                source TEXT NOT NULL DEFAULT 'interactive',
                signal TEXT NOT NULL DEFAULT 'knowledge',
                priority INTEGER NOT NULL DEFAULT 1,
                user_text TEXT NOT NULL,
                reply_text TEXT NOT NULL,
                ok INTEGER NOT NULL DEFAULT 1,
                dt REAL NOT NULL DEFAULT 0,
                injected_ids TEXT NOT NULL DEFAULT '[]',
                processed INTEGER NOT NULL DEFAULT 0,
                created_at REAL NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_ep_proc ON evolve_episodes(processed, priority DESC, id DESC);

            CREATE TABLE IF NOT EXISTS evolve_snapshots (
                snapshot_id TEXT PRIMARY KEY,
                generation INTEGER NOT NULL,
                trigger_kind TEXT NOT NULL,
                summary TEXT NOT NULL,
                lessons_json TEXT NOT NULL,
                created_at REAL NOT NULL
            );

            CREATE TABLE IF NOT EXISTS evolve_meta (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );
            """
        )

    def _get_meta(self, conn: sqlite3.Connection, key: str, default: str = "") -> str:
        row = conn.execute("SELECT value FROM evolve_meta WHERE key = ?", (key,)).fetchone()
        return str(row["value"]) if row else default

    def _set_meta(self, conn: sqlite3.Connection, key: str, value: str) -> None:
        conn.execute(
            "INSERT INTO evolve_meta(key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, str(value)),
        )

    def _save_snapshot(
        self,
        conn: sqlite3.Connection,
        trigger_kind: str,
        summary: str,
    ) -> tuple[str, int]:
        gen = int(self._get_meta(conn, "generation", "0") or "0") + 1
        rows = [dict(r) for r in conn.execute("SELECT * FROM evolve_lessons ORDER BY lesson_id ASC").fetchall()]
        snap_id = f"g{gen}_{uuid.uuid4().hex[:6]}"
        conn.execute(
            "INSERT INTO evolve_snapshots(snapshot_id, generation, trigger_kind, summary, lessons_json, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (snap_id, gen, trigger_kind, summary[:400], json.dumps(rows, ensure_ascii=False), time.time()),
        )
        self._set_meta(conn, "generation", str(gen))
        # Retain newest 30 snapshots
        conn.execute(
            "DELETE FROM evolve_snapshots WHERE snapshot_id NOT IN "
            "(SELECT snapshot_id FROM evolve_snapshots ORDER BY created_at DESC LIMIT 30)"
        )
        return snap_id, gen

    def on_load(self, api: PluginAPI) -> None:
        self._api = api
        self._init_db_path = None
        self._stop_ev.clear()
        cfg = self._cfg(api)
        try:
            with self._lock:
                conn = self._connect(api)
                conn.close()
        except Exception as exc:
            state.log.warning("evolve db init warning: %s", exc)
        if not cfg["auto_start_scheduler"]:
            return
        if self._thread is None or not self._thread.is_alive():
            self._thread = threading.Thread(
                target=self._scheduler_loop,
                name="gravbox-evolve",
                daemon=True,
            )
            self._thread.start()

    def on_unload(self) -> None:
        self._stop_ev.set()
        self._thread = None
        self._init_db_path = None

    @staticmethod
    def _is_owner_ctx(ctx: state.RequestContext) -> bool:
        return bool(
            ctx.is_owner_p2p
            or ctx.is_owner_sender
            or state.is_owner_user(ctx.sender_open_id, chat_type=ctx.chat_type)
        )

    @staticmethod
    def _allowed_visibilities(ctx: state.RequestContext) -> tuple[str, ...]:
        if ctx.is_owner_p2p:
            return ("global", "owner_private")
        if ctx.chat_type == "group":
            return ("global",)
        return ("global", f"session:{ctx.sender_open_id}")

    @staticmethod
    def _effective_weight(row: dict[str, Any], now: float) -> float:
        w = float(row.get("weight") or 1.0)
        if int(row.get("pinned") or 0):
            return max(1.0, w)
        last_ts = float(row.get("last_injected_at") or row.get("updated_at") or row.get("created_at") or now)
        days = max(0.0, (now - last_ts) / 86400.0)
        decayed = w * (0.988 ** days)
        return max(0.15, decayed)

    def retrieve_lessons_for_query(
        self,
        ctx: state.RequestContext,
        query: str,
        api: PluginAPI | None = None,
    ) -> list[dict[str, Any]]:
        """Rank active lessons by lexical relevance + empirical utility weight (strictly scoped by visibility)."""
        eff_api = api or self._api
        cfg = self._cfg(eff_api)
        q_clean = (query or "").strip()
        if not q_clean:
            return []
        q_low = q_clean.lower()
        q_toks = _extract_tokens(q_clean)
        vis_list = self._allowed_visibilities(ctx)
        now = time.time()

        with self._lock:
            try:
                conn = self._connect(eff_api)
                try:
                    placeholders = ",".join("?" for _ in vis_list)
                    rows = [
                        dict(r)
                        for r in conn.execute(
                            f"SELECT * FROM evolve_lessons WHERE status = 'active' AND visibility IN ({placeholders})",
                            vis_list,
                        ).fetchall()
                    ]
                finally:
                    conn.close()
            except Exception:
                return []

        if not rows:
            return []

        scored: list[tuple[float, dict[str, Any]]] = []
        for r in rows:
            try:
                kws = json.loads(str(r.get("keywords") or "[]"))
                if not isinstance(kws, list):
                    kws = []
            except Exception:
                kws = []
            kw_hits = 0
            for kw in kws:
                k = str(kw or "").strip().lower()
                if len(k) >= 2 and k in q_low:
                    kw_hits += 1
            kw_score = min(1.0, kw_hits / max(1, min(len(kws), 3))) if kws else 0.0

            lesson_toks = _extract_tokens(f"{r.get('title', '')} {r.get('lesson', '')}")
            if q_toks and lesson_toks:
                overlap = len(q_toks & lesson_toks)
                tok_score = min(1.0, overlap / max(2, min(len(q_toks), 6)))
            else:
                tok_score = 0.0

            lexical = max(kw_score, tok_score * 0.85)
            eff_w = self._effective_weight(r, now)
            is_pinned = bool(int(r.get("pinned") or 0))

            # Filter out irrelevant lessons to keep context lean
            if kw_hits == 0 and lexical < 0.16 and not is_pinned:
                continue
            if is_pinned and kw_hits == 0 and lexical < 0.06:
                # Allow pinned core lessons with a modest base score so up to 2 stay top-of-mind
                score = 0.22 + min(eff_w, 2.5) * 0.05
            else:
                score = lexical * 0.75 + min(eff_w, 2.5) * 0.14 + (0.12 if is_pinned else 0.0)
            scored.append((score, r))

        scored.sort(key=lambda x: (x[0], float(x[1].get("weight") or 1.0)), reverse=True)
        return [item[1] for item in scored[: cfg["max_inject_lessons"]]]

    def on_before_prompt(
        self,
        ctx: state.RequestContext,
        prompt: str,
        api: PluginAPI,
    ) -> str:
        """Inject compact Top-K evolved objective knowledge without altering persona or style."""
        # Skip casual banter / daily-life chatter so spontaneous bubbles stay natural & lightweight
        if "[群聊随机日常冒泡" in prompt or "[同群伙伴自然互聊" in prompt:
            return prompt

        cfg = self._cfg(api)
        query = _extract_active_query(prompt)
        selected = self.retrieve_lessons_for_query(ctx, query, api=api)
        if not selected:
            return prompt

        lines: list[str] = []
        used_chars = 0
        used_ids: list[str] = []
        for r in selected:
            cat = _CAT_LABELS.get(str(r.get("category") or "knowledge"), "经验")
            lid = str(r["lesson_id"])
            text = re.sub(r"\s+", " ", str(r.get("lesson") or "")).strip()
            if not text:
                continue
            line = f"- [{cat}] #{lid}: {text}"
            if used_chars + len(line) > cfg["max_inject_chars"] and lines:
                break
            lines.append(line)
            used_chars += len(line) + 1
            used_ids.append(lid)

        if not lines:
            return prompt

        now = time.time()
        with self._lock:
            self._turn_injected[ctx.session_key] = (now, used_ids)
            if len(self._turn_injected) > 200:
                oldest = sorted(self._turn_injected.items(), key=lambda kv: kv[1][0])[:50]
                for k, _ in oldest:
                    self._turn_injected.pop(k, None)
            try:
                conn = self._connect(api)
                try:
                    for lid in used_ids:
                        conn.execute(
                            "UPDATE evolve_lessons SET injected_count = injected_count + 1, last_injected_at = ? "
                            "WHERE lesson_id = ?",
                            (now, lid),
                        )
                finally:
                    conn.close()
            except Exception:
                pass

        block = (
            "[自我进化经验库（全局累积的客观知识、环境事实与避坑经验；仅作背景参考，绝不改变你原有的人设与说话风格）]\n"
            + "\n".join(lines)
            + "\n[/自我进化经验库]"
        )
        return f"{block}\n\n{prompt}"

    def _adjust_lesson_weights(
        self,
        conn: sqlite3.Connection,
        lesson_ids: list[str],
        delta: float,
        useful_inc: int = 0,
        neg_inc: int = 0,
    ) -> None:
        now = time.time()
        for lid in lesson_ids:
            row = conn.execute(
                "SELECT weight, pinned FROM evolve_lessons WHERE lesson_id = ? AND status = 'active'",
                (lid,),
            ).fetchone()
            if not row:
                continue
            cur_w = float(row["weight"] or 1.0)
            min_w = 0.8 if int(row["pinned"] or 0) else 0.15
            new_w = max(min_w, min(3.0, cur_w + delta))
            conn.execute(
                "UPDATE evolve_lessons SET weight = ?, useful_hits = useful_hits + ?, neg_hits = neg_hits + ?, "
                "updated_at = ? WHERE lesson_id = ?",
                (round(new_w, 4), max(0, useful_inc), max(0, neg_inc), now, lid),
            )

    def on_turn_complete(
        self,
        ctx: state.RequestContext,
        event: dict[str, Any],
        api: PluginAPI,
    ) -> None:
        """Observe every turn outcome, attribute reinforcement feedback, and buffer high-signal episodes."""
        source = str(event.get("source") or "interactive").lower()
        if source == "banter":
            return  # Casual banter does not pollute technical/knowledge evolution episodes

        user_text = str(event.get("user_text") or "").strip()
        reply_text = str(event.get("reply_text") or "").strip()
        ok = bool(event.get("ok", True))
        dt = float(event.get("dt") or 0.0)
        is_timeout = bool(event.get("is_timeout", False))
        backend_name = str(event.get("backend") or "")
        bot_handle = str(event.get("bot_handle") or "")
        now = time.time()

        # Pull injected IDs for current turn and previous turn (within 25 minutes)
        with self._lock:
            cur_rec = self._turn_injected.pop(ctx.session_key, None)
            prev_rec = self._prev_injected.get(ctx.session_key)
            cur_ids = cur_rec[1] if (cur_rec and (now - cur_rec[0]) <= 1800) else []
            prev_ids = prev_rec[1] if (prev_rec and (now - prev_rec[0]) <= 1500) else []
            if cur_ids:
                self._prev_injected[ctx.session_key] = (now, cur_ids)

        is_correction = bool(user_text and source == "interactive" and _CORRECTION_RE.search(user_text))
        is_praise = bool(user_text and source == "interactive" and len(user_text) <= 24 and _PRAISE_RE.fullmatch(user_text))

        # Determine episode visibility (strict secret/privacy scoping)
        combined = f"{user_text}\n{reply_text}"
        if _contains_secret(combined):
            # Never buffer raw secrets into evolution episodes; still apply weight feedback cleanly
            record_episode = False
            ep_vis = "owner_private"
        else:
            record_episode = True
            if ctx.chat_type == "group":
                ep_vis = "global"
            elif ctx.is_owner_p2p:
                ep_vis = "owner_private" if _is_owner_private_topic(combined) else "global"
            else:
                ep_vis = f"session:{ctx.sender_open_id}"

        # Classify signal & priority
        signal = ""
        priority = 0
        if is_timeout:
            signal, priority = "timeout", 3
        elif not ok:
            signal, priority = "failure", 3
        elif is_correction:
            signal, priority = "correction", 3
        elif dt >= 240.0 and source in ("interactive", "handoff"):
            signal, priority = "timeout", 2
        elif ok and len(reply_text) >= 240 and _KNOWLEDGE_GAIN_RE.search(reply_text):
            signal, priority = "knowledge", 2

        with self._lock:
            try:
                conn = self._connect(api)
                try:
                    # 1. Cross-turn attribution on PREVIOUS turn's injected lessons
                    if prev_ids:
                        if is_correction:
                            self._adjust_lesson_weights(conn, prev_ids, delta=-0.18, neg_inc=1)
                        elif is_praise:
                            self._adjust_lesson_weights(conn, prev_ids, delta=+0.18, useful_inc=1)

                    # 2. Current-turn attribution
                    if cur_ids:
                        if not ok or is_timeout:
                            self._adjust_lesson_weights(conn, cur_ids, delta=-0.12, neg_inc=1)
                        elif not is_correction:
                            self._adjust_lesson_weights(conn, cur_ids, delta=+0.05, useful_inc=1)

                    # 3. Buffer high-signal episode for distillation
                    if record_episode and signal and priority > 0:
                        conn.execute(
                            """
                            INSERT INTO evolve_episodes
                                (chat_id, chat_type, session_key, visibility, bot_handle, backend,
                                 source, signal, priority, user_text, reply_text, ok, dt, injected_ids,
                                 processed, created_at)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?)
                            """,
                            (
                                ctx.chat_id,
                                ctx.chat_type,
                                ctx.session_key,
                                ep_vis,
                                bot_handle,
                                backend_name,
                                source,
                                signal,
                                priority,
                                user_text[:900],
                                reply_text[:1200],
                                1 if ok else 0,
                                round(dt, 2),
                                json.dumps(cur_ids, ensure_ascii=False),
                                now,
                            ),
                        )
                        # Keep episode table bounded (max 300 rows)
                        conn.execute(
                            "DELETE FROM evolve_episodes WHERE id NOT IN "
                            "(SELECT id FROM evolve_episodes ORDER BY id DESC LIMIT 300)"
                        )
                finally:
                    conn.close()
            except Exception as exc:
                state.log.debug("evolve on_turn_complete ignored: %s", exc)

    def add_lesson(
        self,
        lesson_text: str,
        api: PluginAPI | None = None,
        category: str = "knowledge",
        title: str = "",
        keywords: list[str] | None = None,
        visibility: str = "global",
        source_bot: str = "",
        pinned: bool = False,
        trigger_kind: str = "add",
        create_snapshot: bool = True,
    ) -> tuple[bool, str, str]:
        """
        Validate, deduplicate/merge, and save one lesson into `evolve_lessons`.
        Returns `(ok, lesson_id, message)`.
        """
        eff_api = api or self._api
        clean_lesson = re.sub(r"\s+", " ", (lesson_text or "")).strip()
        if len(clean_lesson) < 4:
            return False, "", "经验内容太短（至少 4 个字）。"
        if len(clean_lesson) > 260:
            clean_lesson = clean_lesson[:257] + "…"
        if _contains_secret(clean_lesson) or _contains_secret(title):
            return False, "", "⚠️ 检测到疑似凭据/密钥或敏感凭据文件名，已拒绝写入经验库。"
        if _is_persona_override(clean_lesson) or _is_persona_override(title):
            return False, "", "⚠️ 自我进化仅沉淀客观知识与避坑经验，不修改机器人人设或说话风格（如需调人设请私聊用 `/persona`）。"

        eff_cat = category.strip().lower() if category else "knowledge"
        if eff_cat not in _VALID_CATEGORIES:
            eff_cat = "knowledge"
        eff_title = re.sub(r"\s+", " ", (title or "")).strip()[:40] or clean_lesson[:28]
        eff_kws = [str(k).strip().lower() for k in (keywords or []) if str(k).strip()][:8]
        if not eff_kws:
            eff_kws = _auto_keywords(eff_title, clean_lesson)
        eff_vis = visibility or "global"
        if eff_vis == "global" and _is_owner_private_topic(clean_lesson):
            eff_vis = "owner_private"

        now = time.time()
        with self._lock:
            conn = self._connect(eff_api)
            try:
                if create_snapshot:
                    self._save_snapshot(conn, trigger_kind, f"add: {eff_title}")

                # Semantic/lexical dedup within same visibility
                existing = conn.execute(
                    "SELECT lesson_id, title, lesson, keywords, weight FROM evolve_lessons "
                    "WHERE status = 'active' AND visibility = ?",
                    (eff_vis,),
                ).fetchall()
                for ex in existing:
                    sim = _jaccard_similarity(clean_lesson, str(ex["lesson"]))
                    if sim >= 0.62:
                        old_kws = []
                        try:
                            old_kws = json.loads(str(ex["keywords"] or "[]"))
                        except Exception:
                            old_kws = []
                        merged_kws = list(dict.fromkeys([*old_kws, *eff_kws]))[:10]
                        new_w = min(3.0, float(ex["weight"] or 1.0) + 0.25)
                        conn.execute(
                            "UPDATE evolve_lessons SET lesson = ?, keywords = ?, weight = ?, "
                            "pinned = CASE WHEN ? = 1 THEN 1 ELSE pinned END, updated_at = ? "
                            "WHERE lesson_id = ?",
                            (clean_lesson, json.dumps(merged_kws, ensure_ascii=False), round(new_w, 4), 1 if pinned else 0, now, ex["lesson_id"]),
                        )
                        return True, str(ex["lesson_id"]), f"已与相近条目 `#{ex['lesson_id']}` 自动合并强化（权重 → {new_w:.2f}）"

                lid = f"ev_{uuid.uuid4().hex[:6]}"
                conn.execute(
                    """
                    INSERT INTO evolve_lessons
                        (lesson_id, category, title, lesson, keywords, visibility, source_bot,
                         weight, pinned, status, created_at, updated_at, last_injected_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, 1.0, ?, 'active', ?, ?, 0)
                    """,
                    (
                        lid,
                        eff_cat,
                        eff_title,
                        clean_lesson,
                        json.dumps(eff_kws, ensure_ascii=False),
                        eff_vis,
                        source_bot,
                        1 if pinned else 0,
                        now,
                        now,
                    ),
                )
                return True, lid, f"已新增经验 `#{lid}`（{_CAT_LABELS.get(eff_cat, eff_cat)} · {eff_vis}）"
            finally:
                conn.close()

    def _run_llm_distiller(self, prompt: str, api: PluginAPI) -> tuple[bool, str]:
        if self._distill_runner_override is not None:
            return self._distill_runner_override(prompt)
        cfg = self._cfg(api)
        backend = backends.get_owner_backend()
        eff_model = cfg["distill_model"] or None
        timeout_secs = cfg["distill_timeout_secs"]
        cmd = backend.build_owner_cmd(prompt=prompt, conv_id=None, model=eff_model, timeout_secs=timeout_secs)
        env = backend.build_owner_env(model=eff_model)
        try:
            with tempfile.TemporaryDirectory(prefix="gravbox_evolve_") as tmpdir:
                p = subprocess.run(
                    cmd,
                    cwd=tmpdir,
                    env=env,
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    text=True,
                    timeout=timeout_secs + 10,
                )
            ok, reply, _ = backend.parse_output(p.returncode, p.stdout, p.stderr, None, is_owner_p2p=True)
            return ok, reply
        except subprocess.TimeoutExpired:
            return False, "distiller timed out"
        except Exception as exc:
            return False, str(exc)

    def _prune_lessons(self, conn: sqlite3.Connection, cfg: dict[str, Any], now: float) -> list[str]:
        """Archive low-weight or long-unused unpinned lessons and enforce `max_active_lessons`."""
        pruned_ids: list[str] = []
        rows = [dict(r) for r in conn.execute("SELECT * FROM evolve_lessons WHERE status = 'active'").fetchall()]
        survivors: list[tuple[float, dict[str, Any]]] = []
        for r in rows:
            is_pinned = bool(int(r.get("pinned") or 0))
            eff_w = self._effective_weight(r, now)
            last_used = float(r.get("last_injected_at") or r.get("updated_at") or r.get("created_at") or now)
            age_days = max(0.0, (now - last_used) / 86400.0)
            useful = int(r.get("useful_hits") or 0)
            if not is_pinned and (
                eff_w < cfg["prune_min_weight"]
                or (age_days >= cfg["prune_unused_days"] and useful == 0)
            ):
                conn.execute(
                    "UPDATE evolve_lessons SET status = 'pruned', updated_at = ? WHERE lesson_id = ?",
                    (now, r["lesson_id"]),
                )
                pruned_ids.append(str(r["lesson_id"]))
            else:
                survivors.append((eff_w + (10.0 if is_pinned else 0.0), r))

        # Enforce global active cap by pruning lowest-scoring unpinned lessons
        cap = cfg["max_active_lessons"]
        if len(survivors) > cap:
            survivors.sort(key=lambda x: x[0], reverse=True)
            for _, extra in survivors[cap:]:
                if int(extra.get("pinned") or 0):
                    continue
                conn.execute(
                    "UPDATE evolve_lessons SET status = 'pruned', updated_at = ? WHERE lesson_id = ?",
                    (now, extra["lesson_id"]),
                )
                pruned_ids.append(str(extra["lesson_id"]))
        return pruned_ids

    def run_distillation_cycle(
        self,
        api: PluginAPI | None = None,
        trigger_kind: str = "manual",
        force: bool = False,
        now_override: float | None = None,
    ) -> dict[str, Any]:
        """
        Execute one atomic self-evolution distillation + decay/pruning cycle.
        Returns structured report `{ok, skipped, reason, added, merged, deprecated, pruned, generation}`.
        """
        eff_api = api or self._api
        if eff_api is None:
            return {"ok": False, "skipped": True, "reason": "missing api"}
        cfg = self._cfg(eff_api)
        now = time.time() if now_override is None else float(now_override)
        bus = eff_api.group_bus
        self_bot = bus.get_bot_handle() if (bus is not None and bus.is_enabled()) else "gravbox"

        # 1. Atomically acquire distributed distillation lock + fetch pending episodes
        with self._lock:
            conn = self._connect(eff_api)
            try:
                conn.execute("BEGIN IMMEDIATE")
                if not force:
                    enabled = self._get_meta(conn, "enabled", "1")
                    if enabled == "0":
                        conn.execute("COMMIT")
                        return {"ok": True, "skipped": True, "reason": "auto evolution paused"}
                    last_ts = float(self._get_meta(conn, "last_distill_ts", "0") or "0")
                    if last_ts > 0 and (now - last_ts) < cfg["distill_cooldown_mins"] * 60.0:
                        conn.execute("COMMIT")
                        return {"ok": True, "skipped": True, "reason": "cooldown"}

                lock_ts = float(self._get_meta(conn, "distill_lock_ts", "0") or "0")
                if lock_ts > 0 and (now - lock_ts) < 180.0:
                    conn.execute("COMMIT")
                    return {"ok": True, "skipped": True, "reason": "another distillation is running"}

                episodes = [
                    dict(r)
                    for r in conn.execute(
                        "SELECT * FROM evolve_episodes WHERE processed = 0 "
                        "ORDER BY priority DESC, id DESC LIMIT 12"
                    ).fetchall()
                ]
                high_cnt = sum(1 for e in episodes if int(e.get("priority") or 0) >= 3)
                if not force and high_cnt < cfg["min_high_prio_to_distill"] and len(episodes) < cfg["min_episodes_to_distill"]:
                    conn.execute("COMMIT")
                    return {"ok": True, "skipped": True, "reason": "not enough episodes"}

                active_lessons = [
                    dict(r)
                    for r in conn.execute(
                        "SELECT lesson_id, category, title, lesson, visibility, weight, useful_hits, neg_hits "
                        "FROM evolve_lessons WHERE status = 'active' ORDER BY weight DESC LIMIT 40"
                    ).fetchall()
                ]
                self._set_meta(conn, "distill_lock_ts", str(now))
                self._set_meta(conn, "distill_lock_bot", self_bot)
                conn.execute("COMMIT")
            except Exception as exc:
                try:
                    conn.execute("ROLLBACK")
                except Exception:
                    pass
                return {"ok": False, "skipped": False, "reason": str(exc)}
            finally:
                conn.close()

        added_list: list[str] = []
        merged_list: list[str] = []
        deprecated_list: list[str] = []
        pruned_list: list[str] = []
        llm_error = ""
        parsed_ops: dict[str, Any] | None = None

        try:
            if episodes:
                ep_lines: list[str] = []
                for ep in episodes:
                    ep_lines.append(
                        f"- [id={ep['id']} | vis={ep['visibility']} | bot=@{ep['bot_handle']} | "
                        f"signal={ep['signal']} | ok={bool(ep['ok'])} | dt={ep['dt']}s]\n"
                        f"  输入: {ep['user_text'][:360]}\n"
                        f"  输出: {ep['reply_text'][:420]}"
                    )
                cur_lines = [
                    f"- #{r['lesson_id']} [{r['category']}|{r['visibility']}|w={r['weight']:.2f}|+{r['useful_hits']}/-{r['neg_hits']}]: {r['lesson']}"
                    for r in active_lessons
                ] or ["（当前经验库为空）"]

                distill_prompt = (
                    "你是 GravBox 多机器人系统的「客观知识蒸馏引擎」。请从下面的近期交互片段中，提炼真正有长期复用价值的客观经验。\n\n"
                    "【铁律（必须严格遵守）】\n"
                    "1. 绝不改动机器人人设、说话语气、口癖、称呼或性格；只沉淀客观知识、技术事实、环境约束、工作流与避坑教训（进化 = 了解得更多）。\n"
                    "2. 绝不输出任何 API Key、Token、密码、IP、账号余额或私密仓位信息。\n"
                    "3. 宁缺毋滥：若片段里都是琐碎闲聊或没有可复用规律，返回空数组即可；单轮最多新增 3 条，每条 `lesson` 控制在 20~140 字。\n"
                    "4. `visibility` 必须严格沿用对应片段的可见性（`owner_private` 片段提炼的条目必须标 `owner_private`，绝不能升级成 `global`；`session:...` 同理）。\n"
                    "5. 若某条经验已存在且可更精准，优先用 `merge` 更新已有 `lesson_id`，不要重复新增。\n\n"
                    "【当前已有经验库】\n"
                    + "\n".join(cur_lines)
                    + "\n\n【待蒸馏近期片段】\n"
                    + "\n".join(ep_lines)
                    + "\n\n请只输出一个合法 JSON 对象（不要输出任何额外解释）：\n"
                    '{"add":[{"category":"knowledge|pitfall|workflow|env|preference","title":"短标题","lesson":"具体可复用经验","keywords":["关键词1","关键词2"],"visibility":"global|owner_private"}],'
                    '"merge":[{"lesson_id":"ev_xxxxxx","lesson":"合并优化后的经验","keywords":["关键词"]}],'
                    '"deprecate":[{"lesson_id":"ev_xxxxxx","reason":"过时或被证伪的原因"}]}'
                )

                ok_llm, raw_out = self._run_llm_distiller(distill_prompt, eff_api)
                if ok_llm:
                    parsed_ops = _extract_json_object(raw_out)
                    if parsed_ops is None:
                        llm_error = "distiller returned non-JSON output"
                else:
                    llm_error = raw_out[:200]

            # 2. Apply validated operations + decay pruning inside one atomic snapshot cycle
            with self._lock:
                conn = self._connect(eff_api)
                try:
                    has_ops = bool(
                        parsed_ops
                        and (parsed_ops.get("add") or parsed_ops.get("merge") or parsed_ops.get("deprecate"))
                    )
                    if has_ops:
                        self._save_snapshot(conn, trigger_kind, f"distill {len(episodes)} episodes")

                    allowed_ep_vis = {str(e.get("visibility") or "global") for e in episodes} or {"global"}
                    if parsed_ops:
                        # Handle merges
                        for item in (parsed_ops.get("merge") or [])[:4]:
                            if not isinstance(item, dict):
                                continue
                            lid = str(item.get("lesson_id") or "").strip().lstrip("#")
                            new_txt = re.sub(r"\s+", " ", str(item.get("lesson") or "")).strip()[:260]
                            if not lid or len(new_txt) < 4 or _contains_secret(new_txt) or _is_persona_override(new_txt):
                                continue
                            ex = conn.execute(
                                "SELECT lesson_id, keywords, weight, visibility FROM evolve_lessons WHERE lesson_id = ? AND status = 'active'",
                                (lid,),
                            ).fetchone()
                            if not ex:
                                continue
                            if ex["visibility"] == "global" and _is_owner_private_topic(new_txt):
                                continue
                            old_kws = []
                            try:
                                old_kws = json.loads(str(ex["keywords"] or "[]"))
                            except Exception:
                                old_kws = []
                            extra_kws = [str(k).strip().lower() for k in (item.get("keywords") or []) if str(k).strip()]
                            merged_kws = list(dict.fromkeys([*old_kws, *extra_kws, *_auto_keywords("", new_txt)]))[:10]
                            new_w = min(3.0, float(ex["weight"] or 1.0) + 0.20)
                            conn.execute(
                                "UPDATE evolve_lessons SET lesson = ?, keywords = ?, weight = ?, updated_at = ? WHERE lesson_id = ?",
                                (new_txt, json.dumps(merged_kws, ensure_ascii=False), round(new_w, 4), now, lid),
                            )
                            merged_list.append(f"#{lid}: {new_txt[:48]}")

                        # Handle deprecations (never auto-deprecate pinned lessons)
                        for item in (parsed_ops.get("deprecate") or [])[:3]:
                            if not isinstance(item, dict):
                                continue
                            lid = str(item.get("lesson_id") or "").strip().lstrip("#")
                            if not lid:
                                continue
                            cur = conn.execute(
                                "UPDATE evolve_lessons SET status = 'pruned', updated_at = ? "
                                "WHERE lesson_id = ? AND status = 'active' AND pinned = 0",
                                (now, lid),
                            )
                            if cur.rowcount:
                                deprecated_list.append(f"#{lid}")

                        # Handle additions
                        for item in (parsed_ops.get("add") or [])[:3]:
                            if not isinstance(item, dict):
                                continue
                            txt = re.sub(r"\s+", " ", str(item.get("lesson") or "")).strip()[:260]
                            title = re.sub(r"\s+", " ", str(item.get("title") or "")).strip()[:40]
                            cat = str(item.get("category") or "knowledge").strip().lower()
                            vis = str(item.get("visibility") or "global").strip()
                            if vis not in allowed_ep_vis:
                                # Fail-closed: never promote private episode to global automatically
                                vis = "owner_private" if "owner_private" in allowed_ep_vis else next(iter(allowed_ep_vis))
                            kws = item.get("keywords") if isinstance(item.get("keywords"), list) else None
                            ok_a, lid_a, msg_a = self.add_lesson(
                                txt,
                                api=eff_api,
                                category=cat,
                                title=title,
                                keywords=kws,
                                visibility=vis,
                                source_bot=self_bot,
                                create_snapshot=False,
                            )
                            if ok_a:
                                if "合并强化" in msg_a:
                                    merged_list.append(f"#{lid_a}: {txt[:48]}")
                                else:
                                    added_list.append(f"#{lid_a}: {txt[:48]}")

                    pruned_list = self._prune_lessons(conn, cfg, now)

                    # Mark episodes processed ONLY when distillation succeeded (or there were no episodes)
                    if not llm_error and episodes:
                        ep_ids = [int(e["id"]) for e in episodes]
                        placeholders = ",".join("?" for _ in ep_ids)
                        conn.execute(f"UPDATE evolve_episodes SET processed = 1 WHERE id IN ({placeholders})", ep_ids)

                    self._set_meta(conn, "last_distill_ts", str(now))
                    gen = int(self._get_meta(conn, "generation", "0") or "0")
                finally:
                    conn.close()

            state.log.info(
                "evolve cycle done gen=%d trigger=%s eps=%d added=%d merged=%d dep=%d pruned=%d err=%s",
                gen,
                trigger_kind,
                len(episodes),
                len(added_list),
                len(merged_list),
                len(deprecated_list),
                len(pruned_list),
                llm_error or "none",
            )
            return {
                "ok": not bool(llm_error),
                "skipped": False,
                "reason": llm_error,
                "episodes": len(episodes),
                "added": added_list,
                "merged": merged_list,
                "deprecated": deprecated_list,
                "pruned": pruned_list,
                "generation": gen,
            }
        finally:
            with self._lock:
                try:
                    conn = self._connect(eff_api)
                    try:
                        self._set_meta(conn, "distill_lock_ts", "0")
                    finally:
                        conn.close()
                except Exception:
                    pass

    def _should_lead_auto_distill(self, api: PluginAPI) -> bool:
        cfg = self._cfg(api)
        pref = cfg["preferred_distiller"]
        bus = api.group_bus
        if not pref or bus is None or not bus.is_enabled():
            return True
        self_h = bus.get_bot_handle()
        if self_h == pref:
            return True
        online = {str(b.get("bot_handle") or "").strip().lower() for b in bus.list_online_bots()}
        return pref not in online

    def _scheduler_loop(self) -> None:
        self._stop_ev.wait(15.0)
        while not self._stop_ev.is_set():
            api = self._api
            poll = 60.0
            if api is not None:
                try:
                    poll = self._cfg(api)["poll_secs"]
                    if self._should_lead_auto_distill(api):
                        self.run_distillation_cycle(api=api, trigger_kind="auto", force=False)
                except Exception as exc:
                    state.log.debug("evolve scheduler loop ignored: %s", exc)
            self._stop_ev.wait(poll)

    def rollback_to_snapshot(self, api: PluginAPI, snapshot_id: str = "") -> tuple[bool, str]:
        now = time.time()
        with self._lock:
            conn = self._connect(api)
            try:
                if snapshot_id:
                    row = conn.execute(
                        "SELECT * FROM evolve_snapshots WHERE snapshot_id = ? LIMIT 1",
                        (snapshot_id.strip(),),
                    ).fetchone()
                else:
                    row = conn.execute(
                        "SELECT * FROM evolve_snapshots ORDER BY created_at DESC LIMIT 1"
                    ).fetchone()
                if not row:
                    return False, "未找到可回滚的进化快照（发 `/evolve history` 查看历史版本）。"
                snap_lessons = json.loads(str(row["lessons_json"] or "[]"))
                if not isinstance(snap_lessons, list):
                    return False, "快照数据异常，无法回滚。"

                conn.execute("BEGIN IMMEDIATE")
                conn.execute("DELETE FROM evolve_lessons")
                for item in snap_lessons:
                    if not isinstance(item, dict) or not item.get("lesson_id"):
                        continue
                    conn.execute(
                        """
                        INSERT INTO evolve_lessons
                            (lesson_id, category, title, lesson, keywords, visibility, source_bot,
                             weight, injected_count, useful_hits, neg_hits, pinned, status,
                             created_at, updated_at, last_injected_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            item["lesson_id"],
                            item.get("category", "knowledge"),
                            item.get("title", ""),
                            item.get("lesson", ""),
                            item.get("keywords", "[]"),
                            item.get("visibility", "global"),
                            item.get("source_bot", ""),
                            float(item.get("weight", 1.0)),
                            int(item.get("injected_count", 0)),
                            int(item.get("useful_hits", 0)),
                            int(item.get("neg_hits", 0)),
                            int(item.get("pinned", 0)),
                            item.get("status", "active"),
                            float(item.get("created_at", now)),
                            float(item.get("updated_at", now)),
                            float(item.get("last_injected_at", 0.0)),
                        ),
                    )
                conn.execute("COMMIT")
                return (
                    True,
                    f"⏪ 已回滚至快照 **`{row['snapshot_id']}`**（恢复 {len(snap_lessons)} 条记录，原操作：`{row['summary']}`）。",
                )
            except Exception as exc:
                try:
                    conn.execute("ROLLBACK")
                except Exception:
                    pass
                return False, f"回滚失败：{exc}"
            finally:
                conn.close()

    @classmethod
    def parse_natural_intent(cls, text: str) -> dict[str, Any] | None:
        s = (text or "").strip()
        if not s or s.startswith("/") or len(s) > 300:
            return None
        m_add = _NAT_ADD_RE.fullmatch(s)
        if m_add:
            body = (m_add.group(1) or "").strip()
            if body:
                return {"action": "add", "body": body}
        if len(s) <= 24 and _NAT_RUN_RE.fullmatch(s):
            return {"action": "run"}
        return None

    def matches_group_text(self, chat_id: str, text: str, api: PluginAPI) -> bool:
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
        if not self._cfg(api)["natural_trigger"] or ctx.chat_type != "group":
            return False, "", None
        intent = self.parse_natural_intent(text)
        if not intent:
            return False, "", None
        if intent["action"] == "add":
            bus = api.group_bus
            src_bot = bus.get_bot_handle() if (bus is not None and bus.is_enabled()) else "gravbox"
            ok_a, _, msg_a = self.add_lesson(
                intent["body"],
                api=api,
                visibility="global",
                source_bot=src_bot,
            )
            return True, (f"🧠 {msg_a}（全群所有机器人下一轮即可用，不影响人设）。" if ok_a else msg_a), None
        if intent["action"] == "run":
            self._launch_async_manual_distill(ctx, str(meta.get("msg_id") or ""), api)
            return True, "🧠 已启动一轮全局经验蒸馏复盘（后台执行，不卡群聊，完成后汇报新增/合并/淘汰结果）。", None
        return False, "", None

    def _launch_async_manual_distill(
        self,
        ctx: state.RequestContext,
        reply_to_msg_id: str,
        api: PluginAPI,
    ) -> None:
        def _worker() -> None:
            res = self.run_distillation_cycle(api=api, trigger_kind="manual", force=True)
            if res.get("skipped"):
                msg = f"ℹ️ 本次进化复盘未执行：{res.get('reason')}"
                tpl = "wathet"
            elif not res.get("ok"):
                msg = f"⚠️ 进化复盘调用蒸馏引擎失败：`{res.get('reason')}`（已保留待处理记录，下次自动重试；本轮自动淘汰 {len(res.get('pruned') or [])} 条低权经验）。"
                tpl = "orange"
            else:
                lines = [
                    f"**全局自我进化复盘完成（第 `G{res['generation']}` 代 · 分析 {res['episodes']} 条高信号片段）**",
                    f"- 新增经验：**{len(res['added'])}** 条 | 合并强化：**{len(res['merged'])}** 条 | 淘汰/过时：**{len(res['deprecated']) + len(res['pruned'])}** 条",
                ]
                for a in res["added"]:
                    lines.append(f"  - ➕ {a}")
                for m in res["merged"]:
                    lines.append(f"  - 🔄 {m}")
                for d in [*res["deprecated"], *res["pruned"]][:5]:
                    lines.append(f"  - 🧹 归档 `{d}`")
                if not (res["added"] or res["merged"] or res["deprecated"] or res["pruned"]):
                    lines.append("- 近期片段暂无需要新增或修订的通用规律（宁缺毋滥，保持精炼）。")
                lines.append("\n如需撤回本轮进化：`/evolve rollback`")
                msg = "\n".join(lines)
                tpl = "green"
            try:
                api.send_reply(ctx.chat_id, reply_to_msg_id, msg, title="自我进化复盘报告", template=tpl)
            except Exception:
                pass

        threading.Thread(target=_worker, name="gravbox-evolve-run", daemon=True).start()

    def handle_command(
        self,
        ctx: state.RequestContext,
        cmd: str,
        parts: list[str],
        raw_text: str,
        api: PluginAPI,
    ) -> tuple[bool, str, str | None]:
        if cmd != "/evolve":
            return False, "", None

        cfg = self._cfg(api)
        args = parts[1:]
        sub = args[0].strip().lower() if args else "status"
        vis_list = self._allowed_visibilities(ctx)
        is_owner = self._is_owner_ctx(ctx)
        bus = api.group_bus
        src_bot = bus.get_bot_handle() if (bus is not None and bus.is_enabled()) else "gravbox"

        if sub in ("status", "stat", "info"):
            with self._lock:
                conn = self._connect(api)
                try:
                    placeholders = ",".join("?" for _ in vis_list)
                    active_rows = [
                        dict(r)
                        for r in conn.execute(
                            f"SELECT * FROM evolve_lessons WHERE status = 'active' AND visibility IN ({placeholders}) "
                            "ORDER BY pinned DESC, weight DESC, useful_hits DESC",
                            vis_list,
                        ).fetchall()
                    ]
                    pruned_cnt = conn.execute(
                        f"SELECT COUNT(*) AS c FROM evolve_lessons WHERE status = 'pruned' AND visibility IN ({placeholders})",
                        vis_list,
                    ).fetchone()["c"]
                    pending_eps = conn.execute("SELECT COUNT(*) AS c FROM evolve_episodes WHERE processed = 0").fetchone()["c"]
                    high_eps = conn.execute(
                        "SELECT COUNT(*) AS c FROM evolve_episodes WHERE processed = 0 AND priority >= 3"
                    ).fetchone()["c"]
                    gen = int(self._get_meta(conn, "generation", "0") or "0")
                    enabled = self._get_meta(conn, "enabled", "1") != "0"
                    last_ts = float(self._get_meta(conn, "last_distill_ts", "0") or "0")
                finally:
                    conn.close()

            last_txt = time.strftime("%m-%d %H:%M", time.localtime(last_ts)) if last_ts > 0 else "尚未运行"
            badge = "✅ 自动蒸馏运行中" if enabled else "⏸️ 自动蒸馏已暂停"
            lines = [
                f"**全局自我进化经验库**（第 `G{gen}` 代 · {badge}）",
                f"- 生效经验：**{len(active_rows)}/{cfg['max_active_lessons']}** 条 | 已淘汰归档：**{pruned_cnt}** 条 | 待蒸馏片段：**{pending_eps}** 条（高信号 {high_eps}）",
                f"- 上次蒸馏：`{last_txt}` | 每次最多按相关性注入 **{cfg['max_inject_lessons']}** 条（≤{cfg['max_inject_chars']} 字，绝不改人设）",
            ]
            if active_rows:
                lines.append("\n**高权重核心经验（Top 5）**")
                for r in active_rows[:5]:
                    pin_ico = "📌" if int(r.get("pinned") or 0) else ""
                    cat = _CAT_LABELS.get(str(r.get("category") or "knowledge"), "经验")
                    vis_tag = "🔒私密" if r["visibility"] == "owner_private" else ""
                    lines.append(
                        f"- {pin_ico}`#{r['lesson_id']}` [{cat}{vis_tag}] `w={r['weight']:.2f}` (+{r['useful_hits']}/-{r['neg_hits']}) — {r['lesson'][:85]}"
                    )
            else:
                lines.append("\n（经验库尚空：机器人们会在对话踩坑/纠偏中自动学习，或直接发 `/evolve add <经验>` / 说 `全局记住：...` 立即教一条。）")
            lines.append(
                "\n常用指令：`/evolve list [词]` · `/evolve add <经验>` · `/evolve run` · `/evolve good|bad <ID>` · `/evolve pin|del <ID>` · `/evolve history` · `/evolve rollback`"
            )
            return True, "\n".join(lines), "自我进化状态"

        if sub in ("list", "ls", "search"):
            q = raw_text.split(None, 2)[2].strip().lower() if len(raw_text.split(None, 2)) >= 3 else ""
            want_pruned = q in ("pruned", "archived", "已淘汰", "归档")
            status_f = "pruned" if want_pruned else "active"
            with self._lock:
                conn = self._connect(api)
                try:
                    placeholders = ",".join("?" for _ in vis_list)
                    rows = [
                        dict(r)
                        for r in conn.execute(
                            f"SELECT * FROM evolve_lessons WHERE status = ? AND visibility IN ({placeholders}) "
                            "ORDER BY pinned DESC, weight DESC, updated_at DESC",
                            (status_f, *vis_list),
                        ).fetchall()
                    ]
                finally:
                    conn.close()
            if q and not want_pruned:
                rows = [
                    r
                    for r in rows
                    if q in str(r["lesson"]).lower()
                    or q in str(r["title"]).lower()
                    or q == str(r["category"]).lower()
                    or q in str(r["lesson_id"]).lower()
                ]
            if not rows:
                return True, f"未找到匹配的{'归档' if want_pruned else '生效'}经验条目。", "经验列表"
            lines = [f"**{'已淘汰归档' if want_pruned else '生效'}经验列表（共 {len(rows)} 条，展示前 20 条）**"]
            for r in rows[:20]:
                pin_ico = "📌" if int(r.get("pinned") or 0) else ""
                cat = _CAT_LABELS.get(str(r.get("category") or "knowledge"), "经验")
                vis_tag = "🔒" if r["visibility"] != "global" else ""
                lines.append(
                    f"- {pin_ico}{vis_tag}`#{r['lesson_id']}` [{cat}] `w={r['weight']:.2f}` 注入{r['injected_count']}次 (+{r['useful_hits']}/-{r['neg_hits']}) — {r['lesson']}"
                )
            return True, "\n".join(lines), "经验列表"

        if sub in ("add", "learn", "teach"):
            split3 = raw_text.split(None, 2)
            if len(split3) < 3 or not split3[2].strip():
                return True, "用法：`/evolve add [--private] <具体客观知识或避坑经验>`。", "参数提示"
            body = split3[2].strip()
            force_private = False
            if body.startswith("--private "):
                force_private = True
                body = body[len("--private ") :].strip()
            if ctx.chat_type == "group":
                target_vis = "global"
            elif ctx.is_owner_p2p:
                target_vis = "owner_private" if force_private else "global"
            else:
                target_vis = f"session:{ctx.sender_open_id}"
            ok_a, _, msg_a = self.add_lesson(body, api=api, visibility=target_vis, source_bot=src_bot)
            return True, (f"🧠 {msg_a}（下一轮对话即可生效，不影响人设）。" if ok_a else msg_a), ("经验已沉淀" if ok_a else "写入被拒绝")

        if sub in ("run", "distill", "now"):
            self._launch_async_manual_distill(ctx, "", api)
            return True, "🧠 已启动后台全局经验蒸馏复盘（不阻塞聊天，完成后自动推送本轮新增/合并/淘汰报告）。", "开始进化复盘"

        if sub in ("good", "up", "bad", "down"):
            if len(args) < 2:
                return True, f"用法：`/evolve {sub} <经验ID>`（先发 `/evolve list` 查看 ID）。", "参数提示"
            lid = args[1].strip().lstrip("#")
            is_good = sub in ("good", "up")
            with self._lock:
                conn = self._connect(api)
                try:
                    placeholders = ",".join("?" for _ in vis_list)
                    row = conn.execute(
                        f"SELECT lesson_id, weight FROM evolve_lessons WHERE lesson_id = ? AND status = 'active' AND visibility IN ({placeholders})",
                        (lid, *vis_list),
                    ).fetchone()
                    if not row:
                        return True, f"未找到生效经验 `#{lid}`。", "未找到条目"
                    self._adjust_lesson_weights(
                        conn,
                        [lid],
                        delta=+0.30 if is_good else -0.35,
                        useful_inc=1 if is_good else 0,
                        neg_inc=0 if is_good else 1,
                    )
                    new_w = conn.execute("SELECT weight FROM evolve_lessons WHERE lesson_id = ?", (lid,)).fetchone()["weight"]
                finally:
                    conn.close()
            verb = "👍 已强化" if is_good else "👎 已降权"
            return True, f"{verb}经验 `#{lid}`（当前权重 **`{new_w:.2f}`**）。", "权重已更新"

        if sub in ("pin", "unpin"):
            if not is_owner:
                return True, "仅管理员可置顶或取消置顶全局经验。", "权限提示"
            if len(args) < 2:
                return True, f"用法：`/evolve {sub} <经验ID>`。", "参数提示"
            lid = args[1].strip().lstrip("#")
            pin_val = 1 if sub == "pin" else 0
            with self._lock:
                conn = self._connect(api)
                try:
                    cur = conn.execute(
                        "UPDATE evolve_lessons SET pinned = ?, status = 'active', updated_at = ? WHERE lesson_id = ?",
                        (pin_val, time.time(), lid),
                    )
                    if not cur.rowcount:
                        return True, f"未找到经验 `#{lid}`。", "未找到条目"
                finally:
                    conn.close()
            return True, (f"📌 已置顶锁定 `#{lid}`（永不衰减淘汰）。" if pin_val else f"已取消 `#{lid}` 置顶锁定。"), "置顶已更新"

        if sub in ("del", "delete", "rm", "remove"):
            if not is_owner:
                return True, "仅管理员可删除全局经验条目。", "权限提示"
            if len(args) < 2:
                return True, "用法：`/evolve del <经验ID>`。", "参数提示"
            lid = args[1].strip().lstrip("#")
            with self._lock:
                conn = self._connect(api)
                try:
                    row = conn.execute("SELECT lesson_id, title FROM evolve_lessons WHERE lesson_id = ?", (lid,)).fetchone()
                    if not row:
                        return True, f"未找到经验 `#{lid}`。", "未找到条目"
                    self._save_snapshot(conn, "del", f"del #{lid}")
                    conn.execute("UPDATE evolve_lessons SET status = 'deleted', updated_at = ? WHERE lesson_id = ?", (time.time(), lid))
                finally:
                    conn.close()
            return True, f"🗑️ 已移除经验 `#{lid}`（发 `/evolve rollback` 可撤回）。", "已移除经验"

        if sub in ("promote", "demote"):
            if not ctx.is_owner_p2p:
                return True, "仅管理员私聊可调整经验的全局/私密可见性。", "权限提示"
            if len(args) < 2:
                return True, f"用法：`/evolve {sub} <经验ID>`。", "参数提示"
            lid = args[1].strip().lstrip("#")
            new_vis = "global" if sub == "promote" else "owner_private"
            with self._lock:
                conn = self._connect(api)
                try:
                    row = conn.execute("SELECT lesson_id, lesson FROM evolve_lessons WHERE lesson_id = ?", (lid,)).fetchone()
                    if not row:
                        return True, f"未找到经验 `#{lid}`。", "未找到条目"
                    if new_vis == "global" and _contains_secret(str(row["lesson"])):
                        return True, "⚠️ 该条目包含敏感凭据模式，拒绝提升为全局可见。", "安全拦截"
                    conn.execute(
                        "UPDATE evolve_lessons SET visibility = ?, updated_at = ? WHERE lesson_id = ?",
                        (new_vis, time.time(), lid),
                    )
                finally:
                    conn.close()
            return True, f"已将 `#{lid}` 可见性更新为 **`{new_vis}`**。", "可见性已更新"

        if sub in ("history", "hist", "snapshots"):
            with self._lock:
                conn = self._connect(api)
                try:
                    snaps = [
                        dict(r)
                        for r in conn.execute(
                            "SELECT snapshot_id, generation, trigger_kind, summary, created_at "
                            "FROM evolve_snapshots ORDER BY created_at DESC LIMIT 12"
                        ).fetchall()
                    ]
                finally:
                    conn.close()
            if not snaps:
                return True, "暂无进化快照记录。", "进化历史"
            lines = ["**进化版本快照（支持 `/evolve rollback <快照ID>` 一键回滚）**"]
            for s in snaps:
                ts = time.strftime("%m-%d %H:%M", time.localtime(float(s["created_at"])))
                lines.append(f"- `{s['snapshot_id']}` | `G{s['generation']}` | `{s['trigger_kind']}` | {ts} — {s['summary']}")
            return True, "\n".join(lines), "进化历史"

        if sub == "rollback":
            if not is_owner:
                return True, "仅管理员可执行经验库回滚。", "权限提示"
            snap_id = args[1].strip() if len(args) >= 2 else ""
            ok_rb, msg_rb = self.rollback_to_snapshot(api, snapshot_id=snap_id)
            return True, msg_rb, ("回滚完成" if ok_rb else "回滚失败")

        if sub in ("on", "off"):
            if not is_owner:
                return True, "仅管理员可开关自动经验蒸馏。", "权限提示"
            val = "1" if sub == "on" else "0"
            with self._lock:
                conn = self._connect(api)
                try:
                    self._set_meta(conn, "enabled", val)
                finally:
                    conn.close()
            return True, ("✅ 已开启全局自动经验蒸馏。" if sub == "on" else "⏸️ 已暂停自动经验蒸馏（已有经验仍生效，也可手动 `/evolve add` / `/evolve run`）。"), "自动进化开关"

        return True, "用法：`/evolve [status|list|add|run|good|bad|pin|del|history|rollback|on|off]`。", "参数提示"


PLUGIN = EvolvePlugin()
