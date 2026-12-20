import json
import os
from pathlib import Path
import sys
import tempfile
import types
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
from gravbox.plugins import plugin_manager  # noqa: E402


class MemoryBridgeTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="gravbox_mb_ut_")
        root = Path(self.tmp.name)
        self.base_dir = root / "base"
        self.spaces_dir = root / "spaces"
        self.base_dir.mkdir(parents=True)
        (self.base_dir / "media" / "inbox").mkdir(parents=True)
        (self.base_dir / "MEMORY.md").write_text("TOP_SECRET_OWNER_PRIVATE_MEMORY", encoding="utf-8")
        (self.base_dir / "config.json").write_text(
            json.dumps({
                "app_id": "cli_test",
                "app_secret": "sec_test",
                "owner_open_ids": ["ou_owner_111111"],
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
            "STATIC_INACCESSIBLE_PATHS": state.STATIC_INACCESSIBLE_PATHS,
            "cfg": state.cfg,
            "bot_open_id": state.bot_open_id,
            "bot_name": state.bot_name,
            "contact_api_disabled": state.contact_api_disabled,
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
        state.STATIC_INACCESSIBLE_PATHS = ("/root", str(self.base_dir), "/etc/systemd/system")
        state.cfg = state.load_config()
        state.bot_open_id = "ou_bot_000000"
        state.bot_name = "GravBoxBot"
        state.contact_api_disabled = True
        state.api_client = None
        plugin_manager.reset()

        self._posix_patches: list = []
        if not IS_POSIX:
            state.guest_uid_gid = (988, 988)
            p_chown = mock.patch.object(os, "chown", create=True)
            p_chown.start()
            self._posix_patches.append(p_chown)

    def tearDown(self) -> None:
        plugin_manager.reset()
        for p in self._posix_patches:
            p.stop()
        for k, v in self.orig_attrs.items():
            setattr(state, k, v)
        self.tmp.cleanup()

    def test_dm_to_group_speaker_memory_scoping_and_sharememory_toggle(self) -> None:
        _, ctx_alice_dm = workspace.build_request_context("oc_p2p_a", "p2p", "ou_alice_aaaaaa")
        _, ctx_bob_dm = workspace.build_request_context("oc_p2p_b", "p2p", "ou_bob_bbbbbb")
        _, ctx_charlie_dm = workspace.build_request_context("oc_p2p_c", "p2p", "ou_charlie_ccc")
        assert ctx_alice_dm and ctx_bob_dm and ctx_charlie_dm

        (ctx_alice_dm.workspace_dir / "MEMORY.md").write_text(
            "# 长期记忆\n- Alice 偏好 Rust 和短回答。\n", encoding="utf-8"
        )
        (ctx_bob_dm.workspace_dir / "MEMORY.md").write_text(
            "# 长期记忆\n- Bob 是产品经理，关注移动端体验。\n", encoding="utf-8"
        )
        # Charlie leaves untouched boilerplate template

        _, ctx_alice_g = workspace.build_request_context("oc_grp_111111", "group", "ou_alice_aaaaaa")
        _, ctx_bob_g = workspace.build_request_context("oc_grp_111111", "group", "ou_bob_bbbbbb")
        _, ctx_charlie_g = workspace.build_request_context("oc_grp_111111", "group", "ou_charlie_ccc")
        assert ctx_alice_g and ctx_bob_g and ctx_charlie_g

        prompts: list[str] = []

        def fake_run_agent(prompt, conv_id, req_ctx):
            prompts.append(prompt)
            return True, "ok", "conv_g1"

        with mock.patch.object(app, "run_agent", side_effect=fake_run_agent), mock.patch.object(feishu_io, "send_reply"):
            app._process_message_locked(ctx_alice_g, "om_1", "聊聊架构")
            app._process_message_locked(ctx_bob_g, "om_2", "看看交互")
            app._process_message_locked(ctx_charlie_g, "om_3", "大家好")

        # Alice gets ONLY Alice's memory
        self.assertIn("Alice 偏好 Rust", prompts[0])
        self.assertNotIn("Bob 是产品经理", prompts[0])

        # Bob gets ONLY Bob's memory
        self.assertIn("Bob 是产品经理", prompts[1])
        self.assertNotIn("Alice 偏好 Rust", prompts[1])

        # Charlie has untouched template -> zero background block injected
        self.assertNotIn("[当前发言人的个人背景", prompts[2])

        # Alice turns off /sharememory -> no longer injected
        h, r, _ = commands.handle_builtin_command(ctx_alice_g, "/sharememory off")
        self.assertTrue(h)
        self.assertIn("已关闭", r)

        prompts.clear()
        with mock.patch.object(app, "run_agent", side_effect=fake_run_agent), mock.patch.object(feishu_io, "send_reply"):
            app._process_message_locked(ctx_alice_g, "om_4", "再聊一句")
        self.assertNotIn("Alice 偏好 Rust", prompts[0])
        self.assertNotIn("[当前发言人的个人背景", prompts[0])

        # Re-enable + set custom PROFILE.md -> PROFILE.md takes precedence over MEMORY.md
        commands.handle_builtin_command(ctx_alice_dm, "/sharememory on")
        h_p, r_p, _ = commands.handle_builtin_command(ctx_alice_dm, "/profile Alice 公开名片：后端架构师")
        self.assertTrue(h_p)
        self.assertIn("已保存", r_p)

        # /profile blocked from editing inside group
        h_pg, r_pg, _ = commands.handle_builtin_command(ctx_alice_g, "/profile 尝试在群里改")
        self.assertTrue(h_pg)
        self.assertIn("请私聊", r_pg)

        prompts.clear()
        with mock.patch.object(app, "run_agent", side_effect=fake_run_agent), mock.patch.object(feishu_io, "send_reply"):
            app._process_message_locked(ctx_alice_g, "om_5", "继续")
        self.assertIn("后端架构师", prompts[0])
        self.assertNotIn("Alice 偏好 Rust", prompts[0])

    def test_owner_private_memory_never_leaks_into_group_only_profile_allowed(self) -> None:
        _, ctx_owner_dm = workspace.build_request_context("oc_owner_p2p", "p2p", "ou_owner_111111")
        _, ctx_owner_g = workspace.build_request_context("oc_grp_111111", "group", "ou_owner_111111")
        assert ctx_owner_dm and ctx_owner_g

        # Without PROFILE.md, Owner's BASE_DIR/MEMORY.md MUST NEVER enter group!
        p1 = memory_bridge.build_group_prompt_with_speaker_memory(ctx_owner_g, "看看方案")
        self.assertNotIn("TOP_SECRET_OWNER_PRIVATE_MEMORY", p1)
        self.assertNotIn("[当前发言人的个人背景", p1)

        # After setting Owner PROFILE.md via /profile, ONLY PROFILE.md enters group, still never MEMORY.md
        h, r, _ = commands.handle_builtin_command(ctx_owner_dm, "/profile 我是项目负责人，结论先行")
        self.assertTrue(h)
        self.assertIn("已保存", r)

        p2 = memory_bridge.build_group_prompt_with_speaker_memory(ctx_owner_g, "继续讨论")
        self.assertIn("项目负责人", p2)
        self.assertIn("公开画像 PROFILE.md", p2)
        self.assertNotIn("TOP_SECRET_OWNER_PRIVATE_MEMORY", p2)

        # Turning /sharememory off hides even Owner PROFILE.md
        commands.handle_builtin_command(ctx_owner_dm, "/sharememory off")
        p3 = memory_bridge.build_group_prompt_with_speaker_memory(ctx_owner_g, "最后一句")
        self.assertNotIn("项目负责人", p3)
        self.assertNotIn("TOP_SECRET_OWNER_PRIVATE_MEMORY", p3)

    def test_public_group_memory_syncs_to_member_dms_only_with_strict_isolation(self) -> None:
        _, ctx_owner_dm = workspace.build_request_context("oc_owner_p2p", "p2p", "ou_owner_111111")
        _, ctx_alice_dm = workspace.build_request_context("oc_p2p_a", "p2p", "ou_alice_aaaaaa")
        _, ctx_bob_dm = workspace.build_request_context("oc_p2p_b", "p2p", "ou_bob_bbbbbb")
        _, ctx_charlie_dm = workspace.build_request_context("oc_p2p_c", "p2p", "ou_charlie_ccc")
        assert ctx_owner_dm and ctx_alice_dm and ctx_bob_dm and ctx_charlie_dm

        # Personal secrets in DM
        (ctx_alice_dm.workspace_dir / "MEMORY.md").write_text("ALICE_PRIVATE_DM_SECRET", encoding="utf-8")
        (ctx_bob_dm.workspace_dir / "MEMORY.md").write_text("BOB_PRIVATE_DM_SECRET", encoding="utf-8")

        # Group G1: Owner + Alice + Bob
        _, g1_o = workspace.build_request_context("oc_grp_111111", "group", "ou_owner_111111")
        _, g1_a = workspace.build_request_context("oc_grp_111111", "group", "ou_alice_aaaaaa")
        _, g1_b = workspace.build_request_context("oc_grp_111111", "group", "ou_bob_bbbbbb")
        assert g1_o and g1_a and g1_b
        (g1_a.workspace_dir / "MEMORY.md").write_text("# 群聊长期记忆\n- G1_PUBLIC_DECISION_ALPHA\n", encoding="utf-8")

        # Group G2: Bob ONLY
        _, g2_b = workspace.build_request_context("oc_grp_222222", "group", "ou_bob_bbbbbb")
        assert g2_b
        (g2_b.workspace_dir / "MEMORY.md").write_text("# 群聊长期记忆\n- G2_PUBLIC_DECISION_BETA\n", encoding="utf-8")

        # Group G3: Alice participates, then Owner blocks G3
        _, g3_a = workspace.build_request_context("oc_grp_333333", "group", "ou_alice_aaaaaa")
        assert g3_a
        (g3_a.workspace_dir / "MEMORY.md").write_text("# 群聊长期记忆\n- G3_BLOCKED_CONTENT\n", encoding="utf-8")
        commands.handle_builtin_command(ctx_owner_dm, "/blockgroup 333333")

        # Alice DM: sees G1 only; NEVER sees G2, G3, or Bob's DM secret
        alice_dm_prompt = memory_bridge.build_dm_prompt_with_group_memories(ctx_alice_dm, "把群里的方案细化下")
        self.assertIn("G1_PUBLIC_DECISION_ALPHA", alice_dm_prompt)
        self.assertNotIn("G2_PUBLIC_DECISION_BETA", alice_dm_prompt)
        self.assertNotIn("G3_BLOCKED_CONTENT", alice_dm_prompt)
        self.assertNotIn("BOB_PRIVATE_DM_SECRET", alice_dm_prompt)

        # Bob DM: sees BOTH G1 and G2; NEVER sees Alice's DM secret
        bob_dm_prompt = memory_bridge.build_dm_prompt_with_group_memories(ctx_bob_dm, "总结一下我在群里的待办")
        self.assertIn("G1_PUBLIC_DECISION_ALPHA", bob_dm_prompt)
        self.assertIn("G2_PUBLIC_DECISION_BETA", bob_dm_prompt)
        self.assertNotIn("ALICE_PRIVATE_DM_SECRET", bob_dm_prompt)

        # Charlie DM: member of NO groups -> completely untouched prompt
        charlie_dm_prompt = memory_bridge.build_dm_prompt_with_group_memories(ctx_charlie_dm, "你好")
        self.assertEqual(charlie_dm_prompt, "你好")
        self.assertNotIn("G1_PUBLIC_DECISION_ALPHA", charlie_dm_prompt)
        self.assertNotIn("ALICE_PRIVATE_DM_SECRET", charlie_dm_prompt)

        # Owner DM: participated in G1 -> sees G1 public memory
        owner_dm_prompt = memory_bridge.build_dm_prompt_with_group_memories(ctx_owner_dm, "回顾一下群里定的事")
        self.assertIn("G1_PUBLIC_DECISION_ALPHA", owner_dm_prompt)
        self.assertNotIn("G2_PUBLIC_DECISION_BETA", owner_dm_prompt)

    def test_symlink_memory_file_is_rejected_and_group_direct_cmds_work(self) -> None:
        _, ctx_alice_dm = workspace.build_request_context("oc_p2p_a", "p2p", "ou_alice_aaaaaa")
        assert ctx_alice_dm
        if IS_POSIX:
            sym_prof = ctx_alice_dm.workspace_dir / "PROFILE.md"
            sym_prof.symlink_to(self.base_dir / "MEMORY.md")
            _, excerpt = memory_bridge.read_speaker_memory_for_group("ou_alice_aaaaaa")
            self.assertNotIn("TOP_SECRET_OWNER_PRIVATE_MEMORY", excerpt)

        empty_msg = types.SimpleNamespace(mentions=[])
        self.assertTrue(feishu_io.is_group_message_for_bot(empty_msg, "/sharememory off", []))
        self.assertTrue(feishu_io.is_group_message_for_bot(empty_msg, "/profile", []))

    def test_live_group_timeline_to_dm_and_option1_safe_dm_recent_to_group(self) -> None:
        from gravbox.group_bus import group_bus

        state.cfg["group_bus"] = {
            "enabled": True,
            "db_path": str(self.base_dir / "bus" / "group_bus.db"),
            "bot_handle": "agy",
            "max_hops": 5,
        }
        group_bus.heartbeat("MainBot", "agy", "ou_bot_000000")

        _, ctx_owner_dm = workspace.build_request_context("oc_owner_p2p", "p2p", "ou_owner_111111")
        _, ctx_alice_dm = workspace.build_request_context("oc_p2p_a", "p2p", "ou_alice_aaaaaa")
        _, ctx_bob_dm = workspace.build_request_context("oc_p2p_b", "p2p", "ou_bob_bbbbbb")
        _, ctx_charlie_dm = workspace.build_request_context("oc_p2p_c", "p2p", "ou_charlie_ccc")
        _, ctx_owner_g = workspace.build_request_context("oc_grp_live1", "group", "ou_owner_111111")
        _, ctx_alice_g = workspace.build_request_context("oc_grp_live1", "group", "ou_alice_aaaaaa")
        _, ctx_bob_g = workspace.build_request_context("oc_grp_live1", "group", "ou_bob_bbbbbb")
        assert ctx_owner_dm and ctx_alice_dm and ctx_bob_dm and ctx_charlie_dm and ctx_owner_g and ctx_alice_g and ctx_bob_g

        # 1. Group -> DM live timeline works EVEN WHEN group MEMORY.md is still untouched!
        group_bus.record_message(
            chat_id="oc_grp_live1",
            msg_id="om_g_live_1",
            sender_id="ou_alice_aaaaaa",
            sender_name="Alice",
            content="大家觉得新版本发布定在周五怎么样？",
            sender_kind="human",
        )
        group_bus.record_message(
            chat_id="oc_grp_live1",
            msg_id="om_g_live_2",
            sender_id="ou_bot_oc",
            sender_name="DevBot",
            content="周五下午发版最稳妥，周四先跑完压测。",
            sender_kind="bot",
            bot_handle="opencode",
        )

        owner_dm_p = memory_bridge.build_dm_prompt_with_group_memories(ctx_owner_dm, "刚才群里聊啥了？")
        self.assertIn("【近期群聊实时记录】", owner_dm_p)
        self.assertIn("周五下午发版最稳妥", owner_dm_p)

        alice_dm_p = memory_bridge.build_dm_prompt_with_group_memories(ctx_alice_dm, "帮我整理群里刚定的排期")
        self.assertIn("周四先跑完压测", alice_dm_p)

        # Charlie is NOT in oc_grp_live1 -> ZERO leakage!
        charlie_dm_p = memory_bridge.build_dm_prompt_with_group_memories(ctx_charlie_dm, "你好")
        self.assertEqual(charlie_dm_p, "你好")
        self.assertNotIn("周五下午发版", charlie_dm_p)

        # 2. Guest A & Guest B DM -> Group live sync with strict per-user isolation + token redaction
        memory_bridge.record_dm_exchange(ctx_alice_dm, "我们周末打算去莫干山露营", "很棒，记得带上防风帐篷和头灯！")
        memory_bridge.record_dm_exchange(ctx_alice_dm, "顺便帮看下 Bearer eyJhbGciOiJIUzI1NiJ9123456 对不对", "已检查格式")
        memory_bridge.record_dm_exchange(ctx_bob_dm, "我在排查 Go 服务内存泄漏", "建议用 pprof 抓 heap 快照定位")

        p_alice_g = memory_bridge.build_group_prompt_with_speaker_memory(ctx_alice_g, "我准备出发啦")
        self.assertIn("莫干山露营", p_alice_g)
        self.assertIn("防风帐篷", p_alice_g)
        self.assertIn("[REDACTED]", p_alice_g)
        self.assertNotIn("eyJhbGciOiJIUzI1NiJ9123456", p_alice_g)
        self.assertNotIn("pprof", p_alice_g)

        p_bob_g = memory_bridge.build_group_prompt_with_speaker_memory(ctx_bob_g, "问题好像定位到了")
        self.assertIn("pprof", p_bob_g)
        self.assertNotIn("莫干山露营", p_bob_g)

        # 3. Owner Option-1 safe auto-sync: non-sensitive DM bridges to Owner's own group turns ONLY;
        #    live trading positions / credentials NEVER bridge, and NEVER enter Guest turns!
        memory_bridge.record_dm_exchange(ctx_owner_dm, "群里的看板后续可以加个暗黑模式切换", "好主意，用 CSS 变量切换最干净")
        memory_bridge.record_dm_exchange(ctx_owner_dm, "帮我查一下实盘持仓保证金和强平价", "当前实盘多单仓位 5000U，强平价 82000")
        memory_bridge.record_dm_exchange(ctx_owner_dm, "设置 api_key=sk-topsecret987654321", "已更新密钥配置")

        p_owner_g = memory_bridge.build_group_prompt_with_speaker_memory(ctx_owner_g, "刚说的那个前端想法咱们在群里定下")
        self.assertIn("暗黑模式切换", p_owner_g)
        self.assertIn("CSS 变量切换", p_owner_g)
        self.assertNotIn("实盘多单仓位", p_owner_g)
        self.assertNotIn("82000", p_owner_g)
        self.assertNotIn("sk-topsecret987654321", p_owner_g)
        self.assertNotIn("TOP_SECRET_OWNER_PRIVATE_MEMORY", p_owner_g)

        # Guest speaking in group NEVER sees Owner's DM turns (not even non-sensitive ones!)
        p_alice_g2 = memory_bridge.build_group_prompt_with_speaker_memory(ctx_alice_g, "看看大家聊啥")
        self.assertNotIn("暗黑模式切换", p_alice_g2)
        self.assertNotIn("实盘多单仓位", p_alice_g2)

        # `/sharememory clear` clears only the caller's dm_recent buffer
        h_clr, r_clr, _ = commands.handle_builtin_command(ctx_alice_dm, "/sharememory clear")
        self.assertTrue(h_clr)
        self.assertIn("已清空", r_clr)
        p_alice_after = memory_bridge.build_group_prompt_with_speaker_memory(ctx_alice_g, "再聊一句")
        self.assertNotIn("莫干山露营", p_alice_after)
        # Bob's buffer is completely unaffected
        p_bob_still = memory_bridge.build_group_prompt_with_speaker_memory(ctx_bob_g, "还在吗")
        self.assertIn("pprof", p_bob_still)


if __name__ == "__main__":
    unittest.main(verbosity=2)
