import os
from pathlib import Path
import shutil
import sqlite3
import sys
import tempfile
import time
import unittest
from unittest import mock

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))

from gravbox import app, backends, commands, feishu_io, memory_bridge, models, sandbox, state, subagents, workspace  # noqa: E402
from gravbox.group_bus import group_bus  # noqa: E402


class UnifiedBrainTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="gravbox_ub_ut_"))
        self.fake_guest_home = self.tmp / "fake_guest_home"
        self.fake_guest_home.mkdir(parents=True, exist_ok=True)
        self._saved = {
            "BASE_DIR": state.BASE_DIR,
            "SPACES_DIR": state.SPACES_DIR,
            "USERS_SPACES_DIR": state.USERS_SPACES_DIR,
            "GROUPS_SPACES_DIR": state.GROUPS_SPACES_DIR,
            "CONFIG_PATH": state.CONFIG_PATH,
            "SESSIONS_PATH": state.SESSIONS_PATH,
            "ACL_PATH": state.ACL_PATH,
            "GUEST_HOME": state.GUEST_HOME,
            "GUEST_FSIZE_MAX": state.GUEST_FSIZE_MAX,
            "cfg": dict(state.cfg),
            "bot_open_id": state.bot_open_id,
            "bot_name": state.bot_name,
            "contact_api_disabled": state.contact_api_disabled,
            "api_client": state.api_client,
            "bg_tasks": dict(state.bg_tasks),
            "recent_fg_timeouts": dict(state.recent_fg_timeouts),
        }
        state.BASE_DIR = self.tmp / "base"
        state.BASE_DIR.mkdir(parents=True, exist_ok=True)
        (state.BASE_DIR / "media" / "inbox").mkdir(parents=True, exist_ok=True)
        state.SPACES_DIR = self.tmp / "spaces"
        state.USERS_SPACES_DIR = state.SPACES_DIR / "users"
        state.GROUPS_SPACES_DIR = state.SPACES_DIR / "groups"
        state.SPACES_DIR.mkdir(parents=True, exist_ok=True)
        state.CONFIG_PATH = state.BASE_DIR / "config.json"
        state.SESSIONS_PATH = state.BASE_DIR / "sessions.json"
        state.ACL_PATH = state.BASE_DIR / "users_acl.json"
        state.GUEST_HOME = str(self.fake_guest_home)
        state.bot_open_id = "ou_bot_ub"
        state.bot_name = "UnifiedBot"
        state.contact_api_disabled = True
        state.api_client = None
        state.bg_tasks.clear()
        state.recent_fg_timeouts.clear()
        state.cfg.clear()
        state.cfg.update(
            {
                "backend": "opencode",
                "owner_open_ids": ["ou_owner_111111"],
                "owner_group_unsandboxed": True,
                "unified_brain": True,
                "group_bus": {
                    "enabled": True,
                    "db_path": str(self.tmp / "bus" / "group_bus.db"),
                    "bot_handle": "opencode",
                    "max_hops": 5,
                },
            }
        )
        group_bus.heartbeat("UnifiedBot", "opencode", "ou_bot_ub")
        self._uid_patch = mock.patch.object(
            state,
            "get_guest_uid_gid",
            return_value=(os.getuid() if hasattr(os, "getuid") else 0, os.getgid() if hasattr(os, "getgid") else 0),
        )
        self._uid_patch.start()

    def tearDown(self):
        self._uid_patch.stop()
        state.bg_tasks.clear()
        state.bg_tasks.update(self._saved["bg_tasks"])
        state.recent_fg_timeouts.clear()
        state.recent_fg_timeouts.update(self._saved["recent_fg_timeouts"])
        for k, v in self._saved.items():
            if k in ("cfg", "bg_tasks", "recent_fg_timeouts"):
                continue
            setattr(state, k, v)
        state.cfg.clear()
        state.cfg.update(self._saved["cfg"])
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_unified_brain_shared_conv_preserved_channel_isolation_and_scene_framing(self):
        _, ctx_owner_dm = workspace.build_request_context("oc_dm_owner", "p2p", "ou_owner_111111")
        _, ctx_alice_dm = workspace.build_request_context("oc_dm_alice", "p2p", "ou_alice_aaaaaa")
        _, ctx_bob_dm = workspace.build_request_context("oc_dm_bob", "p2p", "ou_bob_bbbbbb")
        _, ctx_owner_g = workspace.build_request_context("oc_grp_ub1", "group", "ou_owner_111111")
        _, ctx_alice_g = workspace.build_request_context("oc_grp_ub1", "group", "ou_alice_aaaaaa")
        assert ctx_owner_dm and ctx_alice_dm and ctx_bob_dm and ctx_owner_g and ctx_alice_g

        # 1. All channels resolve to ONE unified conv storage key & lock key,
        #    while preserving distinct channel session_keys and isolated workspace_dirs!
        for c in (ctx_owner_dm, ctx_alice_dm, ctx_bob_dm, ctx_owner_g, ctx_alice_g):
            self.assertEqual(state.resolve_conv_storage_key(c), state.UNIFIED_BRAIN_SESSION_KEY)
            self.assertEqual(state.resolve_lock_key(c.chat_id, c.chat_type, c.sender_open_id), state.UNIFIED_BRAIN_SESSION_KEY)
        self.assertNotEqual(ctx_alice_dm.session_key, ctx_bob_dm.session_key)
        self.assertNotEqual(ctx_alice_dm.workspace_dir, ctx_bob_dm.workspace_dir)
        self.assertFalse(ctx_alice_dm.unsandboxed)
        self.assertFalse(ctx_alice_g.unsandboxed)
        self.assertTrue(ctx_owner_dm.unsandboxed)
        self.assertTrue(ctx_owner_g.unsandboxed)

        # Model overrides remain per-channel (Guest A setting model does not overwrite Owner DM model)
        models.set_session_model(ctx_alice_dm.session_key, "opencode/big-pickle")
        self.assertEqual(models.get_session_model(ctx_alice_dm), "opencode/big-pickle")
        self.assertIsNone(models.get_session_model(ctx_owner_dm))

        # 2. Cross-channel turns ALL share the EXACT same conv_id (`conv_unified_1`)
        calls: list[tuple[str | None, str]] = []

        def fake_run(prompt, conv_id, ctx, model_override=None):
            calls.append((conv_id, prompt))
            return True, "收到啦", conv_id or "conv_unified_1"

        with mock.patch.object(app, "run_agent", side_effect=fake_run), mock.patch.object(feishu_io, "send_reply"):
            app._process_message_locked(ctx_owner_dm, "om_1", "私聊开个小玩笑：今晚吃烤肉")
            app._process_message_locked(ctx_alice_dm, "om_2", "我明天去爬山")
            app._process_message_locked(ctx_owner_g, "om_3", "群里接一下刚那个梗")

        self.assertEqual([c[0] for c in calls], [None, "conv_unified_1", "conv_unified_1"])
        self.assertIn("[单脑场景：一对一私聊", calls[0][1])
        self.assertIn("👑管理员/老大", calls[0][1])
        self.assertIn("[单脑场景：一对一私聊", calls[1][1])
        self.assertIn("严禁向", calls[1][1])
        self.assertIn("严禁读取或修改 $HOME", calls[1][1])
        self.assertIn("[单脑场景：公开群聊", calls[2][1])
        self.assertIn("自然接梗互动", calls[2][1])

        saved = state.load_sessions()
        self.assertEqual(saved.get(state.UNIFIED_BRAIN_SESSION_KEY), "conv_unified_1")
        # In unified_brain mode, dm_recent files are NOT redundantly created
        self.assertFalse((state.BASE_DIR / "dm_recent").exists())

    def test_incremental_group_delta_cursor_zero_redundancy_and_reset(self):
        _, ctx_owner_dm = workspace.build_request_context("oc_dm_owner", "p2p", "ou_owner_111111")
        _, ctx_owner_g = workspace.build_request_context("oc_grp_delta", "group", "ou_owner_111111")
        assert ctx_owner_dm and ctx_owner_g

        # Two unseen messages arrive in group from Alice and sibling @agy
        group_bus.record_message("oc_grp_delta", "om_g1", "ou_alice", "Alice", "周五发版怎么样？", sender_kind="human")
        group_bus.record_message("oc_grp_delta", "om_g2", "ou_bot_agy", "Agy", "赞成周五下午发版。", sender_kind="bot", bot_handle="agy")

        prompts: list[str] = []

        def fake_run(prompt, conv_id, ctx, model_override=None):
            prompts.append(prompt)
            return True, "好主意，我也赞成。", conv_id or "conv_u2"

        with mock.patch.object(app, "run_agent", side_effect=fake_run), mock.patch.object(feishu_io, "send_reply"):
            # Turn 1 (DM): receives ONLY the 2 unseen group messages via delta cursor
            app._process_message_locked(ctx_owner_dm, "om_d1", "刚才群里聊啥了？")
            self.assertIn("周五发版怎么样", prompts[-1])
            self.assertIn("赞成周五下午发版", prompts[-1])

            # Turn 2 (DM immediately after): ZERO unseen messages -> NO redundant group dump!
            app._process_message_locked(ctx_owner_dm, "om_d2", "那顺便帮我看下日志")
            self.assertNotIn("周五发版怎么样", prompts[-1])
            self.assertNotIn("[你所在群聊的新增公开消息", prompts[-1])

            # Turn 3 (New message from Bob in group, then Owner speaks in group):
            # ONLY Bob's new message appears in delta (NOT Alice's already-ingested message!)
            group_bus.record_message("oc_grp_delta", "om_g3", "ou_bob", "Bob", "测试环境已经绿了！", sender_kind="human")
            app._process_message_locked(ctx_owner_g, "om_g4", "太好了可以准备发版")
            self.assertIn("测试环境已经绿了", prompts[-1])
            self.assertNotIn("周五发版怎么样", prompts[-1])

            # Turn 4 (Another group msg immediately after): bot's own previous reply NOT echoed back!
            app._process_message_locked(ctx_owner_g, "om_g5", "还有谁要补充吗")
            self.assertNotIn("好主意，我也赞成", prompts[-1])

    def test_new_command_rbac_and_status_in_unified_brain(self):
        _, ctx_owner_dm = workspace.build_request_context("oc_dm_owner", "p2p", "ou_owner_111111")
        _, ctx_alice_dm = workspace.build_request_context("oc_dm_alice", "p2p", "ou_alice_aaaaaa")
        assert ctx_owner_dm and ctx_alice_dm

        state.save_sessions({state.UNIFIED_BRAIN_SESSION_KEY: "conv_keep_me"})
        group_bus.advance_brain_cursor("oc_grp_1", 42, 12345.0)

        # Guest CANNOT wipe the unified brain!
        h_g, r_g, t_g = commands.handle_builtin_command(ctx_alice_dm, "/new")
        self.assertTrue(h_g)
        self.assertEqual(t_g, "单脑保护")
        self.assertEqual(state.load_sessions().get(state.UNIFIED_BRAIN_SESSION_KEY), "conv_keep_me")

        # `/status` shows unified brain badge and conv_id
        h_s, r_s, _ = commands.handle_builtin_command(ctx_owner_dm, "/status")
        self.assertTrue(h_s)
        self.assertIn("单脑软隔离", r_s)
        self.assertIn("conv_keep_me", r_s)

        # Owner CAN reset unified brain and cursors
        h_o, r_o, _ = commands.handle_builtin_command(ctx_owner_dm, "/new")
        self.assertTrue(h_o)
        self.assertIn("已重置全局统一主脑", r_o)
        self.assertNotIn(state.UNIFIED_BRAIN_SESSION_KEY, state.load_sessions())
        self.assertEqual(group_bus.get_brain_cursor("oc_grp_1"), (0, 0.0))

    def test_owner_env_guest_home_limitfsize_and_hot_sqlite_backup(self):
        # 1. Owner env redirects HOME & ZCODE_DATA_BASE_DIR to GUEST_HOME when unified_brain is ON
        oc = backends.get_backend("opencode")
        env_oc = oc.build_owner_env()
        self.assertEqual(env_oc["HOME"], str(self.fake_guest_home))
        self.assertEqual(env_oc["XDG_DATA_HOME"], f"{self.fake_guest_home}/.local/share")

        zc = backends.get_backend("zcode")
        env_zc = zc.build_owner_env()
        self.assertEqual(env_zc["HOME"], str(self.fake_guest_home))
        self.assertEqual(env_zc["ZCODE_DATA_BASE_DIR"], str(self.fake_guest_home))

        # 2. Sandbox enforces LimitFSIZE (256M = 268435456 bytes)
        ws = self.tmp / "spaces" / "groups" / "g1"
        ws.mkdir(parents=True, exist_ok=True)
        scmd = sandbox.build_systemd_sandbox_cmd(["true"], ws, unit_name="u1", timeout_secs=60)
        self.assertIn("LimitFSIZE=268435456", scmd)

        # 3. Host-side hot SQLite backup works cleanly under WAL mode & respects 0600 + pruning
        cli_dir = self.fake_guest_home / ".gemini" / "antigravity-cli"
        conv_dir = cli_dir / "conversations"
        conv_dir.mkdir(parents=True, exist_ok=True)
        (cli_dir / "antigravity-oauth-token-unified").write_text("dummy_tok", encoding="utf-8")
        db_file = conv_dir / "conv_hot_1234.db"
        conn = sqlite3.connect(str(db_file))
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("CREATE TABLE t (x TEXT)")
        conn.execute("INSERT INTO t VALUES ('hello_brain')")
        conn.commit()
        conn.close()

        snap = backends.AgentBackend.backup_unified_brain_state("agy", conv_id="conv_hot_1234", keep_count=2)
        self.assertIsNotNone(snap)
        assert snap is not None
        self.assertTrue((snap / "agy" / "antigravity-oauth-token-unified").is_file())
        backed_db = snap / "agy" / "conversations" / "conv_hot_1234.db"
        self.assertTrue(backed_db.is_file())
        c2 = sqlite3.connect(str(backed_db))
        row = c2.execute("SELECT x FROM t").fetchone()
        c2.close()
        self.assertEqual(row, ("hello_brain",))

    def test_opencode_prepare_unified_brain_session_rebinds_directory(self):
        oc_dir = self.fake_guest_home / ".local" / "share" / "opencode"
        oc_dir.mkdir(parents=True, exist_ok=True)
        oc_db = oc_dir / "opencode.db"
        conn = sqlite3.connect(str(oc_db))
        conn.execute("CREATE TABLE session_v2 (id TEXT PRIMARY KEY, directory TEXT NOT NULL)")
        conn.execute("INSERT INTO session_v2 VALUES ('ses_ub_test', '/opt/inaccessible-owner-base')")
        conn.commit()
        conn.close()

        guest_ws = self.tmp / "spaces" / "users" / "ou_bob"
        guest_ws.mkdir(parents=True, exist_ok=True)
        oc = backends.get_backend("opencode")
        oc.prepare_unified_brain_session("ses_ub_test", guest_ws)

        c2 = sqlite3.connect(str(oc_db))
        row = c2.execute("SELECT directory FROM session_v2 WHERE id = 'ses_ub_test'").fetchone()
        c2.close()
        self.assertEqual(row, (str(guest_ws.resolve()),))


if __name__ == "__main__":
    unittest.main()
