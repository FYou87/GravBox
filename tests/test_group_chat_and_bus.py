import json
import os
from pathlib import Path
import sys
import tempfile
import types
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
    commands,
    feishu_io,
    memory_bridge,
    state,
    workspace,
)
from gravbox.group_bus import extract_handoff_requests, group_bus  # noqa: E402
from gravbox.plugins import plugin_manager  # noqa: E402


class GroupChatAndBusTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="gravbox_gbus_ut_")
        root = Path(self.tmp.name)
        self.base_dir = root / "base"
        self.spaces_dir = root / "spaces"
        self.bus_db = root / "shared_bus" / "group_bus.db"
        self.base_dir.mkdir(parents=True)
        (self.base_dir / "media" / "inbox").mkdir(parents=True)
        (self.base_dir / "config.json").write_text(
            json.dumps({
                "app_id": "cli_test",
                "app_secret": "sec_test",
                "backend": "agy",
                "owner_open_ids": ["ou_owner_111111"],
                "group_bus": {
                    "enabled": True,
                    "db_path": str(self.bus_db),
                    "bot_handle": "agy",
                    "max_hops": 3,
                    "context_messages": 10,
                },
            }),
            encoding="utf-8",
        )

        self.orig_attrs = {
            "BASE_DIR": state.BASE_DIR,
            "SPACES_DIR": state.SPACES_DIR,
            "USERS_SPACES_DIR": state.USERS_SPACES_DIR,
            "GROUPS_SPACES_DIR": state.GROUPS_SPACES_DIR,
            "CONFIG_PATH": state.CONFIG_PATH,
            "SESSIONS_PATH": state.SESSIONS_PATH,
            "ACL_PATH": state.ACL_PATH,
            "cfg": state.cfg,
            "bot_open_id": state.bot_open_id,
            "bot_name": state.bot_name,
            "contact_api_disabled": state.contact_api_disabled,
            "chat_api_disabled": state.chat_api_disabled,
            "api_client": state.api_client,
            "guest_uid_gid": state.guest_uid_gid,
        }

        state.BASE_DIR = self.base_dir
        state.SPACES_DIR = self.spaces_dir
        state.USERS_SPACES_DIR = self.spaces_dir / "users"
        state.GROUPS_SPACES_DIR = self.spaces_dir / "groups"
        state.CONFIG_PATH = self.base_dir / "config.json"
        state.SESSIONS_PATH = self.base_dir / "sessions.json"
        state.ACL_PATH = self.base_dir / "users_acl.json"
        state.cfg = state.load_config()
        state.bot_open_id = "ou_bot_agy_000"
        state.bot_name = "AgyBot"
        state.contact_api_disabled = True
        state.chat_api_disabled = True
        state.api_client = None
        plugin_manager.reset()
        group_bus.reset()

        self._posix_patches: list = []
        if not IS_POSIX:
            state.guest_uid_gid = (988, 988)
            p_chown = mock.patch.object(os, "chown", create=True)
            p_chown.start()
            self._posix_patches.append(p_chown)

    def tearDown(self) -> None:
        plugin_manager.reset()
        group_bus.reset()
        for p in self._posix_patches:
            p.stop()
        for k, v in self.orig_attrs.items():
            setattr(state, k, v)
        self.tmp.cleanup()

    def test_passive_group_timeline_and_strict_cross_group_isolation(self) -> None:
        _, ctx_owner = workspace.build_request_context("oc_owner_p2p", "p2p", "ou_owner_111111")
        _, ctx_a = workspace.build_request_context("oc_grp_alpha", "group", "ou_alice_aaaaaa")
        _, ctx_b = workspace.build_request_context("oc_grp_alpha", "group", "ou_bob_bbbbbb")
        _, ctx_other_g = workspace.build_request_context("oc_grp_beta", "group", "ou_charlie_ccc")
        assert ctx_owner and ctx_a and ctx_b and ctx_other_g

        commands.handle_builtin_command(ctx_owner, "/alias aaaaaa Alice")
        commands.handle_builtin_command(ctx_owner, "/alias bbbbbb Bob")
        commands.handle_builtin_command(ctx_owner, "/block cccccc")

        # Passive human discussion in Alpha (without @bot)
        app._record_passive_group_msg("oc_grp_alpha", "ou_alice_aaaaaa", "om_p1", "接口超时改成 30 秒吧")
        app._record_passive_group_msg("oc_grp_alpha", "ou_bob_bbbbbb", "om_p2", "同意，顺便加上最多 3 次重试")
        # Passive discussion in Beta MUST NOT leak into Alpha
        app._record_passive_group_msg("oc_grp_beta", "ou_bob_bbbbbb", "om_beta_1", "BETA_GROUP_PRIVATE_TOPIC")
        # Blocked user message MUST NOT be recorded
        _, _ = workspace.build_request_context("oc_grp_alpha", "group", "ou_spam_cccccc")
        commands.handle_builtin_command(ctx_owner, "/block cccccc")
        app._record_passive_group_msg("oc_grp_alpha", "ou_spam_cccccc", "om_spam_1", "SPAM_BLOCKED_TEXT")

        prompts: list[str] = []

        def fake_run_agent(prompt, conv_id, req_ctx):
            prompts.append(prompt)
            return True, "好的，我已整理待办。", "conv_alpha_1"

        with mock.patch.object(app, "run_agent", side_effect=fake_run_agent), mock.patch.object(feishu_io, "send_reply"):
            app._process_message_locked(ctx_a, "om_at_1", "帮我们总结刚定好的方案", parent_id="om_p2")

        self.assertEqual(len(prompts), 1)
        p = prompts[0]
        # Sees both passive messages AND quoted parent_id message from local bus!
        self.assertIn("接口超时改成 30 秒吧", p)
        self.assertIn("同意，顺便加上最多 3 次重试", p)
        self.assertIn("[引用回复 | 原消息发送者: Bob]", p)
        # Never leaks Beta group or blocked user spam
        self.assertNotIn("BETA_GROUP_PRIVATE_TOPIC", p)
        self.assertNotIn("SPAM_BLOCKED_TEXT", p)

        # Bot's own reply is also saved to group_bus so sibling bots can see it!
        recent = group_bus.get_recent_messages("oc_grp_alpha")
        bot_msgs = [m for m in recent if m["sender_kind"] == "bot"]
        self.assertEqual(len(bot_msgs), 1)
        self.assertEqual(bot_msgs[0]["bot_handle"], "agy")
        self.assertIn("我已整理待办", bot_msgs[0]["content"])

    def test_quoted_reply_feishu_api_fallback_and_groupname_groupinfo(self) -> None:
        state.chat_api_disabled = False
        with mock.patch.object(feishu_io, "fetch_feishu_chat_name", return_value="研发架构群"):
            _, ctx_g = workspace.build_request_context("oc_grp_dev123", "group", "ou_alice_aaaaaa")
        assert ctx_g

        # Group title auto-populated and shown in /groupinfo
        h_info, r_info, _ = commands.handle_builtin_command(ctx_g, "/groupinfo")
        self.assertTrue(h_info)
        self.assertIn("研发架构群", r_info)

        # /groupname renames it and DM memory sync uses the new friendly title!
        h_rn, r_rn, _ = commands.handle_builtin_command(ctx_g, "/groupname 核心后端评审群")
        self.assertTrue(h_rn)
        self.assertIn("核心后端评审群", r_rn)

        (ctx_g.workspace_dir / "MEMORY.md").write_text("# 群记忆\n- 决定采用 WAL SQLite 总线\n", encoding="utf-8")
        _, ctx_a_dm = workspace.build_request_context("oc_p2p_a", "p2p", "ou_alice_aaaaaa")
        assert ctx_a_dm
        dm_prompt = memory_bridge.build_dm_prompt_with_group_memories(ctx_a_dm, "回顾一下决定")
        self.assertIn("核心后端评审群", dm_prompt)

        # DM quoted reply falls back to Feishu message.get snippet
        prompts: list[str] = []
        with mock.patch.object(
            feishu_io, "fetch_message_snippet", return_value=("成员_123456", "这是之前发过的一段长文案")
        ), mock.patch.object(
            app, "run_agent", side_effect=lambda pr, cid, rc: (prompts.append(pr) or (True, "ok", "c1"))
        ), mock.patch.object(feishu_io, "send_reply"):
            app._process_message_locked(ctx_a_dm, "om_dm_q", "帮我把上面这段翻成英文", parent_id="om_old_parent")

        self.assertIn("[引用回复 | 原消息发送者: 成员_123456]", prompts[0])
        self.assertIn("这是之前发过的一段长文案", prompts[0])

    def test_multibot_group_bus_handoff_chain_and_antiloop_circuit_breakers(self) -> None:
        _, ctx_g = workspace.build_request_context("oc_grp_collab", "group", "ou_alice_aaaaaa")
        assert ctx_g

        # Heartbeat two collaborating bots onto the shared SQLite bus
        group_bus.heartbeat("AgyBot", "agy", "ou_bot_agy_000")
        state.cfg["group_bus"]["bot_handle"] = "opencode"
        group_bus.heartbeat("RedBeanBot", "opencode", "ou_bot_oc_000")
        state.cfg["group_bus"]["bot_handle"] = "agy"

        # /bots lists both online bots
        h_bots, r_bots, _ = commands.handle_builtin_command(ctx_g, "/bots")
        self.assertTrue(h_bots)
        self.assertIn("@agy", r_bots)
        self.assertIn("@opencode", r_bots)

        # 1. Self-handoff strictly blocked!
        ok_self, _, err_self = group_bus.enqueue_handoff(
            "oc_grp_collab", "agy", "ou_alice_aaaaaa", "Alice", "om_root_1", "loop myself", hop_count=1, from_bot="agy"
        )
        self.assertFalse(ok_self)
        self.assertIn("禁止自接棒", err_self)

        # 2. Hop count > max_hops (3) strictly rejected!
        ok_cap, _, err_cap = group_bus.enqueue_handoff(
            "oc_grp_collab", "opencode", "ou_alice_aaaaaa", "Alice", "om_root_1", "too deep", hop_count=4, from_bot="agy"
        )
        self.assertFalse(ok_cap)
        self.assertIn("死循环熔断", err_cap)

        # 3. Bot A replies with [[HANDOFF:@opencode:...]] -> stripped & enqueued -> Bot B claims & runs in low-priv sandbox!
        cleaned, reqs = extract_handoff_requests("接口已写完。\n[[HANDOFF:@opencode:请给接口补全单元测试]]")
        self.assertEqual(cleaned, "接口已写完。")
        self.assertEqual(reqs, [("opencode", "请给接口补全单元测试")])

        sent_a: list[tuple[str, str | None]] = []
        with mock.patch.object(
            app, "run_agent", return_value=(True, "接口已写完。\n[[HANDOFF:@opencode:请给接口补全单元测试]]", "cid_a")
        ), mock.patch.object(
            feishu_io, "send_reply", side_effect=lambda cid, mid, txt, **kw: sent_a.append((txt, kw.get("title")))
        ):
            app._process_message_locked(ctx_g, "om_root_99", "写个接口然后让 opencode 写单测")

        self.assertNotIn("[[HANDOFF:", sent_a[0][0])
        self.assertIn("已接棒交给 **`@opencode`**", sent_a[0][0])

        # Switch perspective to Bot B (@opencode) claiming and executing the handoff
        state.cfg["group_bus"]["bot_handle"] = "opencode"
        claimed = group_bus.claim_next_handoff("opencode")
        self.assertIsNotNone(claimed)
        assert claimed is not None
        self.assertEqual(claimed["from_bot"], "agy")
        self.assertEqual(claimed["hop_count"], 1)

        seen_b_prompts: list[str] = []
        sent_b: list[tuple[str, str | None]] = []

        def fake_bot_b(prompt, conv_id, req_ctx):
            # CRITICAL: Handed-off execution MUST STILL be low-privilege group mode!
            self.assertFalse(req_ctx.is_owner_p2p)
            seen_b_prompts.append(prompt)
            return True, "单元测试已补完并通过！", "cid_b"

        with mock.patch.object(app, "run_agent", side_effect=fake_bot_b), mock.patch.object(
            feishu_io, "send_reply", side_effect=lambda cid, mid, txt, **kw: sent_b.append((txt, kw.get("title")))
        ):
            app._execute_bus_handoff(claimed)

        # Bot B saw Bot A's reply in the shared timeline!
        self.assertIn("🤖@agy: 接口已写完。", seen_b_prompts[0])
        self.assertIn("多机器人群总线接棒 | 来自: @agy", seen_b_prompts[0])
        self.assertIn("接棒回复 · @opencode ← @agy (1/3)", sent_b[0][1] or "")

        # 4. Manual /relay + /stop emergency brake + /resume
        state.cfg["group_bus"]["bot_handle"] = "agy"
        h_rel, r_rel, _ = commands.handle_builtin_command(ctx_g, "/relay opencode 帮我复核文档")
        self.assertTrue(h_rel)
        self.assertIn("已通过内部群总线", r_rel)

        # /stop cancels the pending handoff and pauses group
        h_stop, r_stop, _ = commands.handle_builtin_command(ctx_g, "/stop")
        self.assertTrue(h_stop)
        self.assertIn("急停", r_stop)
        self.assertIn("**1** 个", r_stop)
        self.assertIsNone(group_bus.claim_next_handoff("opencode"))

        # While paused, new /relay is blocked
        _, r_blocked, _ = commands.handle_builtin_command(ctx_g, "/relay opencode 再来一次")
        self.assertIn("暂停状态", r_blocked)

        # /resume lifts the pause
        h_res, r_res, _ = commands.handle_builtin_command(ctx_g, "/resume")
        self.assertTrue(h_res)
        self.assertIn("已恢复", r_res)
        _, r_ok2, _ = commands.handle_builtin_command(ctx_g, "/relay opencode 恢复后再查")
        self.assertIn("已通过内部群总线", r_ok2)

        # 5. Display-name (non-ASCII / partial nickname) resolution & peer roster injection
        group_bus.heartbeat("小蓝助手", "agy", "ou_bot_a")
        state.cfg["group_bus"]["bot_handle"] = "opencode"
        group_bus.heartbeat("小绿助手", "opencode", "ou_bot_b")
        state.cfg["group_bus"]["bot_handle"] = "agy"

        self.assertEqual(group_bus.resolve_bot_handle("@小绿助手"), "opencode")
        self.assertEqual(group_bus.resolve_bot_handle("小绿"), "opencode")
        self.assertEqual(group_bus.resolve_bot_handle("小蓝"), "agy")

        roster = group_bus.format_online_bots_block()
        self.assertIn("@agy（小蓝助手）", roster)
        self.assertIn("@opencode（小绿助手）", roster)

        cleaned_cn, found_cn = extract_handoff_requests("好的！\n[[HANDOFF:@小绿助手:请帮我打个招呼]]")
        self.assertEqual(cleaned_cn, "好的！")
        self.assertEqual(found_cn, [("小绿助手", "请帮我打个招呼")])

        ok_cn, _, err_cn = group_bus.enqueue_handoff("oc_group_bus", "小绿助手", "ou_user1", "Alice", "om_cn", "打个招呼", hop_count=1)
        self.assertTrue(ok_cn, err_cn)
        # Drain previous handoff from r_ok2, then verify Chinese-named handoff lands on opencode
        h1 = group_bus.claim_next_handoff("opencode")
        h2 = group_bus.claim_next_handoff("opencode")
        self.assertIsNotNone(h1)
        self.assertIsNotNone(h2)
        assert h2 is not None
        self.assertEqual(h2["to_bot"], "opencode")
        self.assertEqual(h2["prompt"], "打个招呼")

    def test_group_reply_modes_free_smart_and_anti_collision(self):
        state.cfg["group_bus"]["bot_handle"] = "agy"
        state.bot_open_id = "ou_bot_agy"
        state.bot_name = "BotA"
        _, ctx_g = workspace.build_request_context("oc_group_mode", "group", "ou_user1")
        assert ctx_g is not None

        # 1. Default mode is 'at' (non-@ messages do not trigger)
        self.assertEqual(state.get_group_reply_mode("oc_group_mode"), "at")
        self.assertEqual(app._resolve_non_mention_group_mode("oc_group_mode"), "")

        # 2. Switch to 'free' mode via /groupmode free
        h_free, r_free, _ = commands.handle_builtin_command(ctx_g, "/groupmode free")
        self.assertTrue(h_free)
        self.assertIn("免 `@` 直接聊", r_free)
        self.assertIn("@agy", r_free)
        self.assertEqual(app._resolve_non_mention_group_mode("oc_group_mode"), "free")

        # Explicit @other_bot MUST NOT be hijacked even in free mode!
        other_mention = SimpleNamespace(
            key="@_user_1",
            name="BotB",
            id=SimpleNamespace(open_id="ou_bot_opencode"),
        )
        fake_msg_other = SimpleNamespace(mentions=[other_mention])
        self.assertFalse(feishu_io.is_group_message_for_bot(fake_msg_other, "@_user_1 /groupinfo", []))
        self.assertTrue(feishu_io.has_any_mention(fake_msg_other, []))

        # 3. Handover free-mode ownership to Bot B (@opencode) -> Bot A automatically yields!
        state.cfg["group_bus"]["bot_handle"] = "opencode"
        h_takeover, r_to, _ = commands.handle_builtin_command(ctx_g, "/groupmode free")
        self.assertTrue(h_takeover)
        self.assertIn("@opencode", r_to)
        self.assertEqual(app._resolve_non_mention_group_mode("oc_group_mode"), "free")
        state.cfg["group_bus"]["bot_handle"] = "agy"
        self.assertEqual(app._resolve_non_mention_group_mode("oc_group_mode"), "")

        # 4. Atomic claim_group_message guarantees at most 1 winner per msg_id
        self.assertTrue(group_bus.claim_group_message("oc_group_mode", "om_race_1", bot_handle="agy"))
        self.assertFalse(group_bus.claim_group_message("oc_group_mode", "om_race_1", bot_handle="opencode"))

        # 5. Smart mode: [[NO_REPLY]] suppresses Feishu reply, real answer sends normally
        h_smart, r_smart, _ = commands.handle_builtin_command(ctx_g, "/groupmode smart")
        self.assertTrue(h_smart)
        self.assertIn("智能插话", r_smart)
        self.assertEqual(app._resolve_non_mention_group_mode("oc_group_mode"), "smart")

        sent_smart: list[str] = []
        seen_prompts: list[str] = []

        def fake_smart_quiet(prompt, conv_id, req_ctx):
            seen_prompts.append(prompt)
            return True, "[[NO_REPLY]]", "cid_smart"

        with mock.patch.object(app, "run_agent", side_effect=fake_smart_quiet), mock.patch.object(
            feishu_io, "send_reply", side_effect=lambda cid, mid, txt, **kw: sent_smart.append(txt)
        ):
            ok_q = app.process_message(ctx_g, "om_chatter_1", "哈哈好的", smart_passive=True)
        self.assertFalse(ok_q)
        self.assertEqual(sent_smart, [])
        self.assertIn("免 @ 智能插话模式", seen_prompts[0])

        def fake_smart_answer(prompt, conv_id, req_ctx):
            return True, "可以，帮你查一下。", "cid_smart"

        with mock.patch.object(app, "run_agent", side_effect=fake_smart_answer), mock.patch.object(
            feishu_io, "send_reply", side_effect=lambda cid, mid, txt, **kw: sent_smart.append(txt)
        ):
            ok_a = app.process_message(ctx_g, "om_ask_1", "谁知道 Python 3.12 怎么装？", smart_passive=True)
        self.assertTrue(ok_a)
        self.assertEqual(sent_smart, ["可以，帮你查一下。"])

        # 6. /stop pauses non-@ auto-replies until /resume, and /groupmode at restores @-only
        commands.handle_builtin_command(ctx_g, "/stop")
        self.assertEqual(app._resolve_non_mention_group_mode("oc_group_mode"), "")
        commands.handle_builtin_command(ctx_g, "/resume")
        self.assertEqual(app._resolve_non_mention_group_mode("oc_group_mode"), "smart")

        h_at, r_at, _ = commands.handle_builtin_command(ctx_g, "/groupmode at")
        self.assertTrue(h_at)
        self.assertIn("仅 `@` 触发", r_at)
        self.assertEqual(app._resolve_non_mention_group_mode("oc_group_mode"), "")


if __name__ == "__main__":
    unittest.main(verbosity=2)
