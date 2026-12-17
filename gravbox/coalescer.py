"""
Consecutive-message coalescer (debounce + busy-queue batching) for Feishu IM bursts.

Solves two real-world IM UX issues without hurting command responsiveness:
  1. Rapid-fire bursts (e.g. 3 half-sentences sent in 2s, or image followed 2s later by text)
     are merged into a single coherent agent turn via a short sliding debounce window.
  2. Follow-up messages sent while the agent is busy running a previous turn accumulate while
     waiting for `session_lock`, then merge into ONE single turn instead of N serial LLM calls.

Safety & isolation invariants:
  - Strictly keyed by `(chat_id, sender_open_id)` so group messages from different speakers
    are NEVER merged together (preserving per-speaker identity and memory_bridge isolation).
  - Slash commands & control commands bypass coalescing (0ms latency); `/new` and `/stop`
    cleanly discard any buffered unsent fragments and clear their `Typing` reactions.
  - Lock hierarchy is strictly `session_lock -> coalescer._mu` (O(1) pop only), making
    deadlocks impossible.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import threading
import time
from typing import Any, Callable

from . import state

DEFAULT_DEBOUNCE_SECS = 1.8
DEFAULT_MEDIA_DEBOUNCE_SECS = 2.5
DEFAULT_MAX_WAIT_SECS = 6.0
DEFAULT_MAX_MESSAGES = 8
MAX_MERGED_IMAGES = 6
MAX_MERGED_FILES = 3


@dataclass
class QueuedMessage:
    chat_id: str
    chat_type: str
    sender_open_id: str
    msg_id: str
    text: str
    image_keys: list[str] = field(default_factory=list)
    file_items: list[tuple[str, str]] = field(default_factory=list)
    parent_id: str = ""
    smart_passive: bool = False
    is_explicit_mention: bool = True


@dataclass
class MergedBatch:
    chat_id: str
    chat_type: str
    sender_open_id: str
    msg_id: str
    msg_ids: list[str]
    text: str
    image_keys: list[str]
    file_items: list[tuple[str, str]]
    parent_id: str
    smart_passive: bool
    count: int
    is_explicit_mention: bool = True
    image_sources: list[tuple[str, str]] = field(default_factory=list)
    file_sources: list[tuple[str, str, str]] = field(default_factory=list)
    reactions: list[tuple[str, str]] = field(default_factory=list)


@dataclass
class _Bucket:
    chat_id: str
    chat_type: str
    sender_open_id: str
    items: list[QueuedMessage] = field(default_factory=list)
    reactions: list[tuple[str, str]] = field(default_factory=list)
    first_at: float = 0.0
    deadline: float = 0.0
    worker_active: bool = False
    typing_attached: bool = False


def merge_queued_messages(
    items: list[QueuedMessage],
    reactions: list[tuple[str, str]] | None = None,
) -> MergedBatch:
    """Merge 1..N consecutive messages from the same `(chat_id, sender_open_id)` into one batch."""
    if not items:
        raise ValueError("Cannot merge empty message list")

    texts = [m.text.strip() for m in items if (m.text or "").strip()]
    merged_text = "\n".join(texts)

    img_keys: list[str] = []
    img_sources: list[tuple[str, str]] = []
    seen_imgs: set[str] = set()
    for m in items:
        for ik in m.image_keys:
            if ik and ik not in seen_imgs and len(img_keys) < MAX_MERGED_IMAGES:
                seen_imgs.add(ik)
                img_keys.append(ik)
                img_sources.append((m.msg_id, ik))

    file_items: list[tuple[str, str]] = []
    file_sources: list[tuple[str, str, str]] = []
    seen_files: set[str] = set()
    for m in items:
        for fk, fn in m.file_items:
            if fk and fk not in seen_files and len(file_items) < MAX_MERGED_FILES:
                seen_files.add(fk)
                file_items.append((fk, fn))
                file_sources.append((m.msg_id, fk, fn))

    parent_id = next((m.parent_id for m in items if m.parent_id), "")
    smart_passive = all(m.smart_passive for m in items)
    is_explicit = any(m.is_explicit_mention for m in items)
    last = items[-1]

    return MergedBatch(
        chat_id=last.chat_id,
        chat_type=last.chat_type,
        sender_open_id=last.sender_open_id,
        msg_id=last.msg_id,
        msg_ids=[m.msg_id for m in items],
        text=merged_text,
        image_keys=img_keys,
        file_items=file_items,
        parent_id=parent_id,
        smart_passive=smart_passive,
        count=len(items),
        is_explicit_mention=is_explicit,
        image_sources=img_sources,
        file_sources=file_sources,
        reactions=list(reactions or []),
    )


class MessageCoalescer:
    """Thread-safe per-(chat_id, sender_open_id) debounce & busy-queue message coalescer."""

    def __init__(self) -> None:
        self._mu = threading.Lock()
        self._cond = threading.Condition(self._mu)
        self._buckets: dict[tuple[str, str], _Bucket] = {}
        self._stopped = False

    def get_settings(self) -> tuple[bool, float, float, float, int]:
        with state.cfg_lock:
            raw = state.cfg.get("message_coalesce")
        cfg = raw if isinstance(raw, dict) else {}
        enabled = bool(cfg.get("enabled", True))
        debounce = max(0.0, min(float(cfg.get("debounce_secs", DEFAULT_DEBOUNCE_SECS)), 15.0))
        media_debounce = max(debounce, min(float(cfg.get("media_debounce_secs", DEFAULT_MEDIA_DEBOUNCE_SECS)), 15.0))
        max_wait = max(media_debounce, min(float(cfg.get("max_wait_secs", DEFAULT_MAX_WAIT_SECS)), 30.0))
        max_msgs = max(1, min(int(cfg.get("max_messages", DEFAULT_MAX_MESSAGES)), 20))
        return enabled, debounce, media_debounce, max_wait, max_msgs

    def is_enabled(self) -> bool:
        enabled, debounce, _, _, _ = self.get_settings()
        return enabled and debounce > 0.0

    def reset(self) -> None:
        with self._cond:
            self._stopped = False
            self._buckets.clear()
            self._cond.notify_all()

    def stop(self) -> list[tuple[str, str]]:
        """Stop all waiting drainers cleanly on shutdown and return any active reactions to clear."""
        dangling: list[tuple[str, str]] = []
        with self._cond:
            self._stopped = True
            for b in self._buckets.values():
                dangling.extend(b.reactions)
                b.reactions.clear()
                b.items.clear()
            self._cond.notify_all()
        return dangling

    def discard(self, chat_id: str, sender_open_id: str) -> list[tuple[str, str]]:
        """Discard pending unsent messages for `(chat_id, sender_open_id)` (e.g., on `/new`)."""
        key = (chat_id, sender_open_id)
        with self._cond:
            b = self._buckets.get(key)
            if not b:
                return []
            rx = list(b.reactions)
            b.items.clear()
            b.reactions.clear()
            b.typing_attached = False
            b.first_at = 0.0
            b.deadline = 0.0
            self._cond.notify_all()
            return rx

    def discard_chat(self, chat_id: str) -> list[tuple[str, str]]:
        """Discard all pending unsent messages in `chat_id` (e.g., on `/stop`)."""
        rx: list[tuple[str, str]] = []
        with self._cond:
            for (cid, _), b in self._buckets.items():
                if cid == chat_id:
                    rx.extend(b.reactions)
                    b.items.clear()
                    b.reactions.clear()
                    b.typing_attached = False
                    b.first_at = 0.0
                    b.deadline = 0.0
            self._cond.notify_all()
        return rx

    def submit(
        self,
        item: QueuedMessage,
        run_batch: Callable[[str, str, str, Callable[[], MergedBatch | None]], None],
        on_attach_typing: Callable[[str, str, str, str], str | None] | None = None,
        on_clear_reaction: Callable[[str, str], None] | None = None,
        on_supersede: Callable[[list[QueuedMessage]], None] | None = None,
    ) -> None:
        """
        Enqueue a message and start a drainer thread if one is not already active for its bucket.

        Bucket policy:
          - DM (`p2p`) and explicit `@bot` group messages: per-`(chat_id, sender_open_id)` bucket
            so every user who directly addresses the bot is answered individually and never dropped.
          - Non-`@` group chatter (`free` / `smart` mode): single live slot `(chat_id, "__group_live__")`.
            Consecutive messages from the SAME speaker merge naturally; when a DIFFERENT speaker
            speaks later while earlier casual chatter is still waiting, the superseded messages
            are handed to `on_supersede` (archived quietly into the shared timeline) so the bot
            responds naturally to the latest live flow instead of mechanically clearing a stale queue.
        """
        _, debounce, media_debounce, max_wait, max_msgs = self.get_settings()
        is_media_only = not (item.text or "").strip() and bool(item.image_keys or item.file_items)
        delay = media_debounce if is_media_only else debounce
        now = time.monotonic()
        is_group_live_slot = item.chat_type == "group" and not item.is_explicit_mention
        key = (item.chat_id, "__group_live__") if is_group_live_slot else (item.chat_id, item.sender_open_id)

        spawn_worker = False
        superseded_items: list[QueuedMessage] = []
        superseded_rx: list[tuple[str, str]] = []
        with self._cond:
            if self._stopped:
                return
            b = self._buckets.get(key)
            if b is None:
                b = _Bucket(
                    chat_id=item.chat_id,
                    chat_type=item.chat_type,
                    sender_open_id=item.sender_open_id,
                )
                self._buckets[key] = b
            elif is_group_live_slot and b.items and b.sender_open_id != item.sender_open_id:
                # Newer live speaker in non-@ group mode supersedes stale casual chatter
                superseded_items = list(b.items)
                superseded_rx = list(b.reactions)
                b.items.clear()
                b.reactions.clear()
                b.typing_attached = False
                b.first_at = 0.0
                b.sender_open_id = item.sender_open_id

            if not b.items:
                b.first_at = now
                b.typing_attached = False
                b.sender_open_id = item.sender_open_id
            b.items.append(item)
            if len(b.items) >= max_msgs:
                b.deadline = now
            else:
                b.deadline = min(now + delay, b.first_at + max_wait)
            if not b.worker_active:
                b.worker_active = True
                spawn_worker = True
            self._cond.notify_all()

        if superseded_items and on_supersede is not None:
            threading.Thread(target=on_supersede, args=(superseded_items,), daemon=True).start()
        if superseded_rx and on_clear_reaction is not None:
            def _clear_old(rx_list: list[tuple[str, str]]) -> None:
                for mid, rid in rx_list:
                    try:
                        on_clear_reaction(mid, rid)
                    except Exception:
                        pass
            threading.Thread(target=_clear_old, args=(superseded_rx,), daemon=True).start()

        if spawn_worker:
            t = threading.Thread(
                target=self._drain_loop,
                args=(key, run_batch, on_attach_typing, on_clear_reaction),
                daemon=True,
            )
            t.start()

    def _pop_batch_locked(self, key: tuple[str, str]) -> MergedBatch | None:
        b = self._buckets.get(key)
        if not b or not b.items:
            return None
        items = list(b.items)
        rx = list(b.reactions)
        b.items.clear()
        b.reactions.clear()
        b.first_at = 0.0
        b.deadline = 0.0
        b.typing_attached = False
        return merge_queued_messages(items, reactions=rx)

    def _drain_loop(
        self,
        key: tuple[str, str],
        run_batch: Callable[[str, str, str, Callable[[], MergedBatch | None]], None],
        on_attach_typing: Callable[[str, str, str, str], str | None] | None,
        on_clear_reaction: Callable[[str, str], None] | None = None,
    ) -> None:
        chat_id, sender_open_id = key
        try:
            while True:
                # Phase 1: Atomically inspect bucket or exit (never leaves a race with submit())
                attach_target: tuple[str, str, str] | None = None
                chat_type = "p2p"
                cur_sender = sender_open_id
                with self._cond:
                    b = self._buckets.get(key)
                    if self._stopped or not b or not b.items:
                        if b is not None:
                            b.worker_active = False
                            if not b.items:
                                self._buckets.pop(key, None)
                        return
                    chat_type = b.chat_type
                    cur_sender = b.sender_open_id
                    if (
                        on_attach_typing is not None
                        and not b.typing_attached
                        and any(not x.smart_passive for x in b.items)
                    ):
                        first_non_smart = next(x for x in b.items if not x.smart_passive)
                        b.typing_attached = True
                        attach_target = (first_non_smart.msg_id, b.chat_type, first_non_smart.sender_open_id)

                if attach_target is not None and on_attach_typing is not None:
                    rid = on_attach_typing(chat_id, attach_target[1], attach_target[2], attach_target[0])
                    if rid:
                        orphan = False
                        with self._cond:
                            b = self._buckets.get(key)
                            if b is not None and b.items and not self._stopped and any(x.msg_id == attach_target[0] for x in b.items):
                                b.reactions.append((attach_target[0], rid))
                            else:
                                orphan = True
                        if orphan and on_clear_reaction is not None:
                            try:
                                on_clear_reaction(attach_target[0], rid)
                            except Exception:
                                pass

                # Phase 2: Wait until sliding debounce deadline expires (or max_messages hit)
                with self._cond:
                    while True:
                        b = self._buckets.get(key)
                        if self._stopped or not b or not b.items:
                            if b is not None:
                                b.worker_active = False
                                if not b.items:
                                    self._buckets.pop(key, None)
                            return
                        _, _, _, _, max_msgs = self.get_settings()
                        if len(b.items) >= max_msgs:
                            break
                        rem = b.deadline - time.monotonic()
                        if rem <= 0:
                            break
                        self._cond.wait(timeout=rem)
                    chat_type = b.chat_type
                    cur_sender = b.sender_open_id

                # Phase 3: Hand off to caller which acquires `session_lock` and then calls `pop_batch()`
                # so any extra messages arriving while blocked on `session_lock` are merged too!
                def _pop_batch() -> MergedBatch | None:
                    with self._cond:
                        return self._pop_batch_locked(key)

                run_batch(chat_id, chat_type, cur_sender, _pop_batch)
        except Exception:
            state.log.exception("coalescer drain_loop error chat=%s sender=%s", chat_id[:10], sender_open_id[:10])
            with self._cond:
                b = self._buckets.get(key)
                if b is not None:
                    b.worker_active = False
                    if not b.items:
                        self._buckets.pop(key, None)


message_coalescer = MessageCoalescer()
