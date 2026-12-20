import json
import os
from pathlib import Path
import sys
import tempfile
import time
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
    sandbox,
    state,
    subagents,
    workspace,
)
from gravbox.group_bus import extract_handoff_requests, group_bus  # noqa: E402
from gravbox.plugins import plugin_manager  # noqa: E402


class TimelineSubagentAndSharedSyncTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="gravbox_v22_ut_")
        root = Path(self.tmp.name)
        self.base_dir = root / "base"
        self.spaces_dir = root / "spaces"
        self.bus_db = root / "shared_bus" / "group_bus.db"
        self.base_dir.mkdir(parents=True)
        (self.base_dir / "media" / "inbox").mkdir(parents=True)
        (self.base_dir / "config.json").write_text(
            json.dumps({
                "app_id": "cli_test_agy",
                "app_secret": "sec_test_agy",
                "backend": "agy",
                "owner_open_ids": ["ou_owner_111111"],
                "owner_group_unsandboxed": True,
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
        state.bot_name = "CoreBot"
        state.contact_api_disabled = True
        state.chat_api_disabled = True
        state.api_client = None
        with state.bg_tasks_lock:
            state.bg_tasks.clear()
        plugin_manager.reset()
        group_bus.reset()

        self._posix_patches: list = []
        if not IS_POSIX:
            state.guest_uid_gid = (988, 988)
            p_chown = mock.patch.object(os, "chown", create=True)
            p_chown.start()
            self._posix_patches.append(p_chown)

    def tearDown(self) -> None:
        with state.bg_tasks_lock:
            state.bg_tasks.clear()
        plugin_manager.reset()
        group_bus.reset()
        for p in self._posix_patches:
            p.stop()
        for k, v in self.orig_attrs.items():
            setattr(state, k, v)
        self.tmp.cleanup()

    def test_code_aware_balanced_handoff_and_subagent_extraction(self) -> None:
        # Inline backtick placeholder must be ignored while real trailing handoff is captured
        reply = (
            "刚刚排障看到触发格式是 `[[HANDOFF:@zcode:...]]`，示例代码：\n"
            "```markdown\n[[HANDOFF:@opencode:示例不要触发]]\n```\n"
            "现在正式交棒给你：\n"
            "[[HANDOFF:@zcode:请按总设完成结构设计与 BOM 输出]]"
        )
        cleaned, reqs = extract_handoff_requests(reply)
        self.assertEqual(reqs, [("zcode", "请按总设完成结构设计与 BOM 输出")])
        self.assertIn("`[[HANDOFF:@zcode:...]]`", cleaned)
        self.assertIn("[[HANDOFF:@opencode:示例不要触发]]", cleaned)
        self.assertNotIn("请按总设完成结构设计与 BOM 输出", cleaned)

        # Bare placeholder without backticks is never dispatched
        c_ph, r_ph = extract_handoff_requests("可以用 [[HANDOFF:@zcode:...]] 交棒")
        self.assertEqual(r_ph, [])
        self.assertIn("[[HANDOFF:@zcode:...]]", c_ph)

        # Nested [[FILE:...]] and [[HANDOFF:...]] inside [[SUBAGENT:...]] must NOT truncate at inner ]]
        sub_reply = (
            "收到，先转后台执行以免卡群聊！\n"
            "[[SUBAGENT:生成完整看板放到 ./media/out/board.html 并附 [[FILE:./media/out/board.html]]，"
            "完成后附 [[HANDOFF:@opencode:请验收最终看板]]]]"
        )
        cleaned_sub, bg_tasks = subagents.extract_subagent_tasks(sub_reply)
        self.assertEqual(cleaned_sub, "收到，先转后台执行以免卡群聊！")
        self.assertEqual(len(bg_tasks), 1)
        self.assertIn("[[FILE:./media/out/board.html]]", bg_tasks[0])
        self.assertIn("[[HANDOFF:@opencode:请验收最终看板]]", bg_tasks[0])
        # After stripping SUBAGENT, outer reply contains NO premature HANDOFF!
        _, outer_handoffs = extract_handoff_requests(cleaned_sub)
        self.assertEqual(outer_handoffs, [])

        # Inline backtick [[SUBAGENT:...]] example is ignored
        c_ex, bg_ex = subagents.extract_subagent_tasks("可以用 `[[SUBAGENT:长任务描述]]` 派发后台")
        self.assertEqual(bg_ex, [])
        self.assertIn("`[[SUBAGENT:长任务描述]]`", c_ex)

    def test_timeline_filters_noise_folds_attachments_adds_timestamps_and_upgrades_names(self) -> None:
        _, ctx_owner_dm = workspace.build_request_context("oc_p2p_owner", "p2p", "ou_owner_111111")
        _, _ = workspace.build_request_context("oc_grp_tl01", "group", "ou_owner_111111")
        _, _ = workspace.build_request_context("oc_grp_tl01", "group", "ou_guest_870b22")
        assert ctx_owner_dm
        commands.handle_builtin_command(ctx_owner_dm, "/alias 111111 Boss")
        commands.handle_builtin_command(ctx_owner_dm, "/alias 870b22 GuestStar")

        # 1. Multi-bot race: weaker generic name written first, then real name/alias upgrades it
        group_bus.record_message("oc_grp_tl01", "om_u1", "ou_other_app_guest", "用户_870b22", "第二版怎么样？", sender_kind="human")
        group_bus.record_message("oc_grp_tl01", "om_u1", "ou_guest_870b22", "GuestStar", "第二版怎么样？", sender_kind="human", sender_is_alias=True)
        # Reverse order: alias written first, non-alias arrives later -> MUST NOT downgrade!
        group_bus.record_message("oc_grp_tl01", "om_u2", "ou_owner_111111", "Boss", "加快进度", sender_kind="human", sender_is_alias=True)
        group_bus.record_message("oc_grp_tl01", "om_u2", "ou_other_app_owner", "RealName", "加快进度", sender_kind="human", sender_is_alias=False)

        m1 = group_bus.get_message_by_id("oc_grp_tl01", "om_u1")
        m2 = group_bus.get_message_by_id("oc_grp_tl01", "om_u2")
        assert m1 and m2
        self.assertEqual(m1["sender_name"], "GuestStar")
        self.assertEqual(m2["sender_name"], "Boss")

        # 2. Feishu backfill noise filtering + attachment folding + [HH:MM] timestamps
        base_ts = 1797493600.0
        state.cfg["group_bus"]["bot_handle"] = "zcode"
        group_bus.heartbeat("ZBot", "zcode", "ou_bot_z", bot_app_id="cli_z_999")
        state.cfg["group_bus"]["bot_handle"] = "agy"

        feishu_msgs = [
            # Transient slow progress card -> MUST BE FILTERED
            {
                "msg_id": "om_noise_1",
                "sender_id": "cli_z_999",
                "sender_type": "app",
                "sender_name": "ZBot",
                "content": "⏳ 任务较复杂，仍在当前会话后台执行中（单轮上限 10 分钟，不会重置上下文），完成后马上发你…",
                "created_at": base_ts + 1,
            },
            # Transient error card -> MUST BE FILTERED
            {
                "msg_id": "om_noise_2",
                "sender_id": "cli_z_999",
                "sender_type": "app",
                "sender_name": "ZBot",
                "content": "⚠️ 接棒执行异常 · @zcode ⚠️ AI 助手调用失败，请稍后重试。",
                "created_at": base_ts + 2,
            },
            # Human message mentioning error wording -> MUST BE KEPT
            {
                "msg_id": "om_human_err",
                "sender_id": "ou_owner_111111",
                "sender_type": "user",
                "sender_name": "RealName",
                "content": "执行提示 刚才为什么报异常了？",
                "created_at": base_ts + 3,
            },
            # Substantive bot reply followed immediately by 2 standalone file rows -> FOLDED!
            {
                "msg_id": "om_z_reply",
                "sender_id": "cli_z_999",
                "sender_type": "app",
                "sender_name": "ZBot",
                "content": "第二棒成品已交付完成。",
                "created_at": base_ts + 10,
            },
            {
                "msg_id": "om_z_f1",
                "sender_id": "cli_z_999",
                "sender_type": "app",
                "sender_name": "ZBot",
                "content": "[文件：spec_v2.md]",
                "created_at": base_ts + 12,
            },
            {
                "msg_id": "om_z_f2",
                "sender_id": "cli_z_999",
                "sender_type": "app",
                "sender_name": "ZBot",
                "content": "[文件：bom.json]",
                "created_at": base_ts + 13,
            },
        ]
        tl = group_bus.format_recent_timeline_block("oc_grp_tl01", feishu_messages=feishu_msgs)
        self.assertNotIn("任务较复杂", tl)
        self.assertNotIn("接棒执行异常", tl)
        self.assertIn("Boss: 执行提示 刚才为什么报异常了？", tl)
        self.assertIn("🤖@zcode: 第二棒成品已交付完成。 [附: spec_v2.md, bom.json]", tl)
        self.assertNotIn("[文件：spec_v2.md]", tl)
        self.assertNotIn("[文件：bom.json]", tl)
        self.assertIn("GuestStar: 第二版怎么样？", tl)
        self.assertIn("Boss: 加快进度", tl)
        # Verify [HH:MM] timestamp formatting
        expected_hm = time.strftime("%H:%M", time.localtime(base_ts + 10))
        self.assertIn(f"- [{expected_hm}] 🤖@zcode:", tl)

    def test_group_shared_dir_sync_isolation_and_symlink_rejection(self) -> None:
        ws_a = self.spaces_dir / "bot_a" / "groups" / "oc_grp_share1"
        ws_b = self.spaces_dir / "bot_b" / "groups" / "oc_grp_share1"
        ws_other = self.spaces_dir / "bot_b" / "groups" / "oc_grp_other2"
        for ws in (ws_a, ws_b, ws_other):
            (ws / "shared").mkdir(parents=True)
            (ws / "media" / "out").mkdir(parents=True)

        (ws_a / "shared" / "design.md").write_text("design v1", encoding="utf-8")
        # Nested project subdirectory files MUST sync recursively!
        nested_src = ws_a / "shared" / "proj_alpha" / "src" / "calc.ts"
        nested_src.parent.mkdir(parents=True)
        nested_src.write_text("export const x = 42;\n", encoding="utf-8")
        # Heavy/junk dirs (node_modules, .git) and transient video (.mp4) MUST be skipped!
        (ws_a / "shared" / "proj_alpha" / "node_modules" / "pkg").mkdir(parents=True)
        (ws_a / "shared" / "proj_alpha" / "node_modules" / "pkg" / "index.js").write_text("junk", encoding="utf-8")
        (ws_a / "shared" / "proj_alpha" / ".git").mkdir(parents=True)
        (ws_a / "shared" / "proj_alpha" / ".git" / "HEAD").write_text("ref: refs/heads/main", encoding="utf-8")
        (ws_a / "shared" / "render_preview.mp4").write_bytes(b"fake_video_bytes")
        out_json = ws_a / "media" / "out" / "bom.json"
        out_json.write_text('{"parts": 42}', encoding="utf-8")

        # Secret file outside workspace + symlink file + symlink dir inside shared/ MUST be ignored
        secret_dir = self.base_dir / "secret_dir"
        secret_dir.mkdir(parents=True, exist_ok=True)
        secret_file = secret_dir / "secret.txt"
        secret_file.write_text("TOP_SECRET", encoding="utf-8")
        if IS_POSIX:
            (ws_a / "shared" / "evil_link.txt").symlink_to(secret_file)
            (ws_a / "shared" / "evil_dir").symlink_to(secret_dir)

        pushed = group_bus.push_group_shared_files("oc_grp_share1", ws_a, extra_paths=[str(out_json)], chown_guest=False)
        self.assertGreaterEqual(pushed, 3)

        pulled_b = group_bus.pull_group_shared_files("oc_grp_share1", ws_b, chown_guest=False)
        self.assertEqual(pulled_b, 3)
        self.assertEqual((ws_b / "shared" / "design.md").read_text(encoding="utf-8"), "design v1")
        self.assertEqual((ws_b / "shared" / "proj_alpha" / "src" / "calc.ts").read_text(encoding="utf-8"), "export const x = 42;\n")
        self.assertEqual((ws_b / "shared" / "bom.json").read_text(encoding="utf-8"), '{"parts": 42}')
        self.assertFalse((ws_b / "shared" / "evil_link.txt").exists())
        self.assertFalse((ws_b / "shared" / "evil_dir").exists())
        self.assertFalse((ws_b / "shared" / "proj_alpha" / "node_modules").exists())
        self.assertFalse((ws_b / "shared" / "proj_alpha" / ".git").exists())
        self.assertFalse((ws_b / "shared" / "render_preview.mp4").exists())

        # Default max_hops when unset in config is 5
        saved_mh = state.cfg["group_bus"].pop("max_hops", None)
        try:
            self.assertEqual(group_bus.get_max_hops(), 5)
        finally:
            if saved_mh is not None:
                state.cfg["group_bus"]["max_hops"] = saved_mh

        # Group 2 MUST NEVER see Group 1's shared files
        pulled_other = group_bus.pull_group_shared_files("oc_grp_other2", ws_other, chown_guest=False)
        self.assertEqual(pulled_other, 0)
        self.assertEqual(list((ws_other / "shared").iterdir()), [])

    def test_reap_stale_running_handoffs_and_timeout_ordering(self) -> None:
        ok_h, hid, _ = group_bus.enqueue_handoff(
            "oc_grp_reap", "zcode", "ou_u1", "User1", "om_r1", "long task", hop_count=1, from_bot="agy"
        )
        self.assertTrue(ok_h)
        claimed = group_bus.claim_next_handoff("zcode")
        self.assertIsNotNone(claimed)

        # Startup reap for zcode clears its own orphaned running handoff
        cleared = group_bus.reap_stale_handoffs(bot_handle="zcode")
        self.assertEqual(cleared, 1)
        # Re-running finds 0
        self.assertEqual(group_bus.reap_stale_handoffs(bot_handle="zcode"), 0)

        # Sandbox RuntimeMaxSec (eff_timeout + 45) must strictly exceed Python subprocess timeout (eff_timeout + 10)
        ws = self.spaces_dir / "groups" / "oc_grp_reap"
        ws.mkdir(parents=True, exist_ok=True)
        cmd = sandbox.build_systemd_sandbox_cmd(["echo", "hi"], ws, unit_name="test-u", timeout_secs=600)
        self.assertIn("RuntimeMaxSec=645", cmd)

    def test_unified_group_tasks_and_subagent_handoff_bus_closure(self) -> None:
        _, ctx_owner_g = workspace.build_request_context("oc_grp_sub1", "group", "ou_owner_111111")
        _, ctx_guest_g = workspace.build_request_context("oc_grp_sub1", "group", "ou_guest_aaaaaa")
        assert ctx_owner_g and ctx_guest_g
        self.assertEqual(ctx_owner_g.session_key, "group_owner:oc_grp_sub1")
        self.assertEqual(ctx_guest_g.session_key, "group:oc_grp_sub1")

        # Seed a running task under group:<cid> (guest/handoff) and verify group_owner:<cid> sees & can cancel it
        t_fake = state.BackgroundTask(
            task_id="abc123",
            session_key=ctx_guest_g.session_key,
            chat_id=ctx_guest_g.chat_id,
            chat_type="group",
            sender_open_id=ctx_guest_g.sender_open_id,
            sender_label="GuestA",
            reply_to_msg_id="om_g_1",
            is_owner_p2p=False,
            prompt="heavy task",
            summary="heavy task",
            model="default",
            status="running",
            created_at=time.time(),
            started_at=time.time(),
        )
        with state.bg_tasks_lock:
            state.bg_tasks["abc123"] = t_fake

        h_tasks, r_tasks, _ = commands.handle_builtin_command(ctx_owner_g, "/tasks")
        self.assertTrue(h_tasks)
        self.assertIn("#abc123", r_tasks)

        ok_can, msg_can = subagents.cancel_background_subagent(ctx_owner_g, "abc123")
        self.assertTrue(ok_can, msg_can)
        self.assertEqual(t_fake.status, "cancelled")

        # Verify completed group background subagent records to group_bus AND triggers trailing [[HANDOFF:...]]
        state.cfg["group_bus"]["bot_handle"] = "opencode"
        group_bus.heartbeat("OpenCodeBot", "opencode", "ou_bot_oc")
        state.cfg["group_bus"]["bot_handle"] = "agy"

        deliverable = ctx_guest_g.workspace_dir / "media" / "out" / "report.md"
        deliverable.write_text("# Done", encoding="utf-8")
        t_done = state.BackgroundTask(
            task_id="fin789",
            session_key=ctx_guest_g.session_key,
            chat_id=ctx_guest_g.chat_id,
            chat_type="group",
            sender_open_id=ctx_guest_g.sender_open_id,
            sender_label="GuestA",
            reply_to_msg_id="",
            is_owner_p2p=False,
            prompt="generate report",
            summary="generate report",
            model="",
            status="queued",
            created_at=time.time(),
            handoff_hop=1,
            handoff_root_msg_id="om_orig_999",
        )
        with state.bg_tasks_lock:
            state.bg_tasks["fin789"] = t_done

        fake_backend = mock.MagicMock()
        fake_backend.inner_subagent_hint = "hint"
        fake_backend.check_sandbox_ready.return_value = (True, "")
        fake_backend.build_guest_cmd.return_value = ["true"]
        fake_backend.parse_output.return_value = (
            True,
            f"报告完成！\n[[FILE:{deliverable}]]\n[[HANDOFF:@opencode:请验收 report.md]]",
            None,
        )

        fake_proc = mock.MagicMock()
        fake_proc.returncode = 0
        fake_proc.communicate.return_value = ("ok", "")

        sent_cards: list[str] = []
        with mock.patch.object(subagents.backends, "get_backend_for_context", return_value=fake_backend), mock.patch.object(
            subagents.subprocess, "Popen", return_value=fake_proc
        ), mock.patch.object(
            feishu_io, "send_reply", side_effect=lambda cid, mid, body, **kw: (sent_cards.append(body) or "om_bg_sent_1")
        ), mock.patch.object(
            state, "get_guest_uid_gid", return_value=(os.getuid() if hasattr(os, "getuid") else 988, 988)
        ):
            subagents._run_background_subagent(t_done, ctx_guest_g)

        # 1. Card contains handoff footer & stripped raw directive
        self.assertEqual(len(sent_cards), 1)
        self.assertIn("已接棒交给 **`@opencode`**", sent_cards[0])
        self.assertNotIn("[[HANDOFF:", sent_cards[0])
        # 2. Group bus recorded the finished subagent output with real Feishu om_bg_sent_1
        recent = group_bus.get_recent_messages(ctx_guest_g.chat_id)
        self.assertTrue(any(m["msg_id"] == "om_bg_sent_1" and "报告完成" in m["content"] for m in recent))
        # 3. Handoff enqueued for @opencode with hop_count=2 and preserved root_msg_id!
        claimed_next = group_bus.claim_next_handoff("opencode")
        self.assertIsNotNone(claimed_next)
        assert claimed_next is not None
        self.assertEqual(claimed_next["hop_count"], 2)
        self.assertEqual(claimed_next["root_msg_id"], "om_orig_999")
        self.assertIn("验收 report.md", claimed_next["prompt"])
        # 4. Deliverable was auto-mirrored to shared bus dir!
        shared_dir = group_bus.get_shared_group_dir(ctx_guest_g.chat_id)
        self.assertTrue((shared_dir / "report.md").is_file())


if __name__ == "__main__":
    unittest.main()
