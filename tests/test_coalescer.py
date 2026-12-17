import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest import mock

try:
    import pwd
except ImportError:
    pwd = None  # type: ignore[assignment]

IS_POSIX = os.name == "posix" and pwd is not None

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from gravbox import (  # noqa: E402
    app,
    coalescer,
    feishu_io,
    group_bus,
    state,
)
from gravbox.plugins import plugin_manager  # noqa: E402


def _make_feishu_event(
    chat_id: str,
    chat_type: str,
    sender_open_id: str,
    msg_id: str,
    mtype: str,
    content_obj: dict,
    parent_id: str = "",
    mentions=None,
):
    msg = SimpleNamespace(
        message_id=msg_id,
        chat_id=chat_id,
        chat_type=chat_type,
        message_type=mtype,
        content=json.dumps(content_obj, ensure_ascii=False),
        parent_id=parent_id,
        mentions=mentions or [],
    )
    sender = SimpleNamespace(sender_id=SimpleNamespace(open_id=sender_open_id))
    return SimpleNamespace(event=SimpleNamespace(message=msg, sender=sender))


@unittest.skipUnless(IS_POSIX, "POSIX uid/gid sandbox workspace tests require Linux/macOS")
class MessageCoalescerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.base_dir = self.root / "base"
        self.spaces_dir = self.root / "spaces"
        self.base_dir.mkdir(parents=True, exist_ok=True)
        self.spaces_dir.mkdir(parents=True, exist_ok=True)

        self.orig = {
            "BASE_DIR": state.BASE_DIR,
            "SPACES_DIR": state.SPACES_DIR,
            "USERS_SPACES_DIR": state.USERS_SPACES_DIR,
            "GROUPS_SPACES_DIR": state.GROUPS_SPACES_DIR,
            "CONFIG_PATH": state.CONFIG_PATH,
            "SESSIONS_PATH": state.SESSIONS_PATH,
            "ACL_PATH": state.ACL_PATH,
            "cfg": dict(state.cfg),
            "guest_uid_gid": state.guest_uid_gid,
            "bot_open_id": state.bot_open_id,
            "bot_name": state.bot_name,
            "contact_api_disabled": state.contact_api_disabled,
            "chat_api_disabled": state.chat_api_disabled,
        }

        state.BASE_DIR = self.base_dir
        state.SPACES_DIR = self.spaces_dir
        state.USERS_SPACES_DIR = self.spaces_dir / "users"
        state.GROUPS_SPACES_DIR = self.spaces_dir / "groups"
        state.CONFIG_PATH = self.base_dir / "config.json"
        state.SESSIONS_PATH = self.base_dir / "sessions.json"
        state.ACL_PATH = self.base_dir / "users_acl.json"
        state.guest_uid_gid = (os.getuid(), os.getgid())
        state.bot_open_id = "ou_bot_self"
        state.bot_name = "TestBot"
        state.contact_api_disabled = True
        state.chat_api_disabled = True
        state.cfg = {
            "app_id": "cli_test",
            "app_secret": "sec_test",
            "owner_open_ids": ["ou_owner_1"],
            "backend": "agy",
            "group_bus": {
                "enabled": True,
                "bot_handle": "agy",
                "db_path": str(self.root / "bus.db"),
                "max_hops": 3,
            },
            "message_coalesce": {
                "enabled": True,
                "debounce_secs": 0.12,
                "media_debounce_secs": 0.18,
                "max_wait_secs": 0.60,
                "max_messages": 6,
            },
        }
        state._seen_msg_ids.clear()
        state._seen_msg_set.clear()
        state._chat_locks.clear()
        plugin_manager.reset()
        group_bus.group_bus.reset()
        coalescer.message_coalescer.reset()

    def tearDown(self) -> None:
        coalescer.message_coalescer.stop()
        coalescer.message_coalescer.reset()
        group_bus.group_bus.reset()
        plugin_manager.reset()
        for k, v in self.orig.items():
            setattr(state, k, v)
        self.tmp.cleanup()

    def test_burst_text_and_image_then_text_preserve_source_msg_id(self) -> None:
        calls: list[dict] = []
        dl_calls: list[tuple[str, str]] = []
        replies: list[tuple[str, str]] = []
        added_rx: list[tuple[str, str]] = []
        deleted_rx: list[tuple[str, str]] = []
        done_ev = threading.Event()

        def fake_run(prompt, conv_id, ctx):
            calls.append({"prompt": prompt, "sender": ctx.sender_open_id})
            return True, "收到图片和三句文字！", "cid_1"

        def fake_dl_img(mid, ik, inbox_dir, chown_guest=False):
            dl_calls.append((mid, ik))
            p = inbox_dir / f"{ik}.png"
            inbox_dir.mkdir(parents=True, exist_ok=True)
            p.write_bytes(b"\x89PNG\r\n\x1a\nfake")
            return str(p), ""

        def fake_reply(chat_id, reply_to_msg_id, text, **kw):
            replies.append((reply_to_msg_id, text))
            done_ev.set()

        def fake_add_rx(mid, emoji="Typing", fallbacks=()):
            added_rx.append((mid, emoji))
            return f"rx_{mid}_{emoji}"

        def fake_del_rx(mid, rid):
            deleted_rx.append((mid, rid))

        with mock.patch.object(app, "run_agent", side_effect=fake_run), \
             mock.patch.object(feishu_io, "download_message_image", side_effect=fake_dl_img), \
             mock.patch.object(feishu_io, "send_reply", side_effect=fake_reply), \
             mock.patch.object(feishu_io, "add_reaction", side_effect=fake_add_rx), \
             mock.patch.object(feishu_io, "delete_reaction", side_effect=fake_del_rx):
            # User sends an image first, then 2 text bubbles 40ms apart (quoted on bubble 2)
            app.on_message_receive(_make_feishu_event("oc_dm1", "p2p", "ou_owner_1", "om_img_1", "image", {"image_key": "img_k1"}))
            time.sleep(0.04)
            app.on_message_receive(_make_feishu_event("oc_dm1", "p2p", "ou_owner_1", "om_txt_2", "text", {"text": "帮我看看这张图"}))
            time.sleep(0.04)
            app.on_message_receive(_make_feishu_event("oc_dm1", "p2p", "ou_owner_1", "om_txt_3", "text", {"text": "顺便总结重点"}))

            self.assertTrue(done_ev.wait(timeout=3.0), "coalesced batch did not complete in time")
            time.sleep(0.05)

        # Must invoke agent ONCE with both text lines + downloaded image
        self.assertEqual(len(calls), 1)
        self.assertIn("帮我看看这张图\n顺便总结重点", calls[0]["prompt"])
        self.assertIn("img_k1.png", calls[0]["prompt"])
        # CRITICAL: Feishu image download MUST use om_img_1 (its own msg_id), NOT om_txt_3!
        self.assertEqual(dl_calls, [("om_img_1", "img_k1")])
        # Reply card threads under the latest message (om_txt_3)
        self.assertEqual(replies[0][0], "om_txt_3")
        # Early Typing on om_img_1 was deleted, DONE placed on latest om_txt_3
        self.assertIn(("om_img_1", "Typing"), added_rx)
        self.assertIn(("om_img_1", "rx_om_img_1_Typing"), deleted_rx)
        self.assertIn(("om_txt_3", "DONE"), added_rx)

    def test_busy_queue_coalescing_merges_arrivals_during_active_turn(self) -> None:
        turn1_started = threading.Event()
        release_turn1 = threading.Event()
        turn2_done = threading.Event()
        prompts: list[str] = []

        def fake_run(prompt, conv_id, ctx):
            prompts.append(prompt)
            if len(prompts) == 1:
                turn1_started.set()
                release_turn1.wait(timeout=3.0)
                return True, "第一轮完成", "cid_busy"
            return True, "第二轮合并完成", "cid_busy"

        def fake_reply(chat_id, reply_to_msg_id, text, **kw):
            if "第二轮合并完成" in text:
                turn2_done.set()

        with mock.patch.object(app, "run_agent", side_effect=fake_run), \
             mock.patch.object(feishu_io, "send_reply", side_effect=fake_reply), \
             mock.patch.object(feishu_io, "add_reaction", return_value="rx_1"), \
             mock.patch.object(feishu_io, "delete_reaction"):
            # Turn 1
            app.on_message_receive(_make_feishu_event("oc_dm_busy", "p2p", "ou_owner_1", "om_t1", "text", {"text": "任务一"}))
            self.assertTrue(turn1_started.wait(timeout=2.0))

            # While Turn 1 is still running, user sends 3 separate follow-ups spaced > debounce_secs
            app.on_message_receive(_make_feishu_event("oc_dm_busy", "p2p", "ou_owner_1", "om_q1", "text", {"text": "补充1"}))
            time.sleep(0.05)
            app.on_message_receive(_make_feishu_event("oc_dm_busy", "p2p", "ou_owner_1", "om_q2", "text", {"text": "补充2"}))
            time.sleep(0.18)  # Even after debounce expires, drainer is blocked on session_lock!
            app.on_message_receive(_make_feishu_event("oc_dm_busy", "p2p", "ou_owner_1", "om_q3", "text", {"text": "补充3"}))
            time.sleep(0.03)

            release_turn1.set()
            self.assertTrue(turn2_done.wait(timeout=3.0), "merged turn 2 did not finish")
            time.sleep(0.20)

        self.assertEqual(len(prompts), 2)
        self.assertIn("任务一", prompts[0])
        self.assertIn("补充1\n补充2\n补充3", prompts[1])

    def test_group_chat_never_merges_different_speakers(self) -> None:
        bot_mention = SimpleNamespace(key="@_user_1", name="TestBot", id=SimpleNamespace(open_id="ou_bot_self"))
        seen: list[tuple[str, str]] = []
        done_two = threading.Event()

        def fake_run(prompt, conv_id, ctx):
            seen.append((ctx.sender_open_id, prompt))
            if len(seen) >= 2:
                done_two.set()
            return True, f"ok for {ctx.sender_open_id}", "cid_grp"

        with mock.patch.object(app, "run_agent", side_effect=fake_run), \
             mock.patch.object(feishu_io, "send_reply"), \
             mock.patch.object(feishu_io, "add_reaction", return_value="rx_g"), \
             mock.patch.object(feishu_io, "delete_reaction"):
            app.on_message_receive(_make_feishu_event("oc_grp1", "group", "ou_alice", "om_a1", "text", {"text": "@_user_1 我是A第一句"}, mentions=[bot_mention]))
            app.on_message_receive(_make_feishu_event("oc_grp1", "group", "ou_bob", "om_b1", "text", {"text": "@_user_1 我是B第一句"}, mentions=[bot_mention]))
            app.on_message_receive(_make_feishu_event("oc_grp1", "group", "ou_alice", "om_a2", "text", {"text": "@_user_1 我是A第二句"}, mentions=[bot_mention]))

            self.assertTrue(done_two.wait(timeout=3.0), "both speakers did not finish")
            time.sleep(0.20)

        self.assertEqual(len(seen), 2)
        by_sender = {s: p for s, p in seen}
        # Extract the speaker's own `[群消息 | 发送者: ...]` payload (excluding shared timeline prefix)
        alice_body = by_sender["ou_alice"].split("[群消息 |", 1)[1]
        bob_body = by_sender["ou_bob"].split("[群消息 |", 1)[1]
        self.assertIn("我是A第一句\n我是A第二句", alice_body)
        self.assertNotIn("我是B", alice_body)
        self.assertIn("我是B第一句", bob_body)
        self.assertNotIn("我是A", bob_body)

    def test_slash_command_bypasses_debounce_and_new_discards_buffered_fragments(self) -> None:
        run_calls: list[str] = []
        replies: list[str] = []
        new_done = threading.Event()
        deleted_rx: list[tuple[str, str]] = []

        def fake_run(prompt, conv_id, ctx):
            run_calls.append(prompt)
            return True, "should not run", "cid_x"

        def fake_reply(chat_id, reply_to_msg_id, text, **kw):
            replies.append(text)
            if "全新对话" in text:
                new_done.set()

        with mock.patch.object(app, "run_agent", side_effect=fake_run), \
             mock.patch.object(feishu_io, "send_reply", side_effect=fake_reply), \
             mock.patch.object(feishu_io, "add_reaction", return_value="rx_frag"), \
             mock.patch.object(feishu_io, "delete_reaction", side_effect=lambda m, r: deleted_rx.append((m, r))):
            state.cfg["message_coalesce"]["debounce_secs"] = 0.40
            app.on_message_receive(_make_feishu_event("oc_dm_new", "p2p", "ou_owner_1", "om_frag", "text", {"text": "半截废话"}))
            time.sleep(0.06)
            t0 = time.monotonic()
            app.on_message_receive(_make_feishu_event("oc_dm_new", "p2p", "ou_owner_1", "om_new", "text", {"text": "/new"}))
            self.assertTrue(new_done.wait(timeout=1.0), "/new did not bypass debounce")
            dt = time.monotonic() - t0
            self.assertLess(dt, 0.30, "/new should execute immediately without waiting for debounce")
            time.sleep(0.45)

        # Buffered fragment MUST have been discarded and NEVER sent to agent!
        self.assertEqual(run_calls, [])
        self.assertTrue(any("全新对话" in r for r in replies))
        self.assertIn(("om_frag", "rx_frag"), deleted_rx)

    def test_group_non_mention_supersedes_stale_chatter_and_uses_plain_text_bubble(self) -> None:
        # Turn on free mode for this group on our bot (@agy)
        state.set_group_reply_mode("oc_grp_live", "free")
        group_bus.group_bus.set_group_free_owner("oc_grp_live", "agy", "free")

        seen: list[tuple[str, str]] = []
        sent_calls: list[dict] = []
        done_ev = threading.Event()

        def fake_run(prompt, conv_id, ctx):
            seen.append((ctx.sender_open_id, prompt))
            return True, "哈哈去海底捞不错呀！", "cid_live"

        def fake_reply(chat_id, reply_to_msg_id, text, **kw):
            sent_calls.append({"reply_to": reply_to_msg_id, "text": text, "prefer_plain": kw.get("prefer_plain_text")})
            done_ev.set()

        with mock.patch.object(app, "run_agent", side_effect=fake_run), \
             mock.patch.object(feishu_io, "send_reply", side_effect=fake_reply), \
             mock.patch.object(feishu_io, "add_reaction", return_value="rx_live"), \
             mock.patch.object(feishu_io, "delete_reaction"):
            # Alice speaks without @, 30ms later Bob speaks twice without @ -> Alice's casual line
            # should be superseded into passive timeline, and ONLY Bob gets 1 natural reply!
            app.on_message_receive(_make_feishu_event("oc_grp_live", "group", "ou_alice", "om_l1", "text", {"text": "今天好累啊"}))
            time.sleep(0.03)
            app.on_message_receive(_make_feishu_event("oc_grp_live", "group", "ou_bob", "om_l2", "text", {"text": "今晚吃火锅吗"}))
            time.sleep(0.03)
            app.on_message_receive(_make_feishu_event("oc_grp_live", "group", "ou_bob", "om_l3", "text", {"text": "去海底捞吧"}))

            self.assertTrue(done_ev.wait(timeout=3.0), "live group turn did not finish")
            time.sleep(0.25)

        # Must run ONLY ONCE for Bob (NOT twice for Alice + Bob!)
        self.assertEqual(len(seen), 1)
        self.assertEqual(seen[0][0], "ou_bob")
        self.assertIn("今晚吃火锅吗\n去海底捞吧", seen[0][1])
        # Alice's superseded remark was archived into shared group timeline for context
        self.assertIn("今天好累啊", seen[0][1])
        # Non-@ casual chime prefers plain-text bubble and does not force a quote bar
        self.assertTrue(sent_calls[0]["prefer_plain"])
        self.assertEqual(sent_calls[0]["reply_to"], "")

        # Verify plain-text vs rich-markdown classifier directly
        self.assertTrue(feishu_io._should_send_plain_text("哈哈没问题，待会见！", max_chars=280))
        self.assertFalse(feishu_io._should_send_plain_text("```python\nprint(1)\n```", max_chars=280))
        self.assertFalse(feishu_io._should_send_plain_text("**标题**\n- 项目1", max_chars=280))
        self.assertFalse(feishu_io._should_send_plain_text("x" * 300, max_chars=280))


if __name__ == "__main__":
    unittest.main(verbosity=2)
