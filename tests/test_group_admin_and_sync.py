import io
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
    feishu_ctl,
    feishu_io,
    memory_bridge,
    state,
    workspace,
)
from gravbox.group_bus import group_bus  # noqa: E402
from gravbox.plugins import plugin_manager  # noqa: E402


def _resp(ok: bool = True, data=None, code: int = 0, msg: str = "ok"):
    return types.SimpleNamespace(
        success=lambda: ok,
        data=data,
        code=code,
        msg=msg,
    )


class GroupAdminAndSafeSyncTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="gravbox_sync_ut_")
        root = Path(self.tmp.name)
        self.base_dir = root / "base"
        self.spaces_dir = root / "spaces"
        self.bus_db = root / "shared_bus" / "group_bus.db"
        self.base_dir.mkdir(parents=True)
        (self.base_dir / "media" / "inbox").mkdir(parents=True)
        (self.base_dir / "MEMORY.md").write_text(
            "# Private Owner Memory\n- TOP_SECRET_WALLET_AND_POSITIONS\n- SERVER_PRIVATE_TOKEN_XYZ\n",
            encoding="utf-8",
        )
        (self.base_dir / "config.json").write_text(
            json.dumps({
                "app_id": "cli_owner_bot_001",
                "app_secret": "sec_ultra_secret_never_print",
                "backend": "agy",
                "owner_open_ids": ["ou_owner_111111"],
                "group_bus": {
                    "enabled": True,
                    "db_path": str(self.bus_db),
                    "bot_handle": "agy",
                    "context_messages": 10,
                    "feishu_history_sync": True,
                    "feishu_history_cache_secs": 12,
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
            "chat_history_api_disabled": state.chat_history_api_disabled,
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
        state.chat_history_api_disabled = False
        state.api_client = None
        feishu_io.invalidate_chat_history_cache()
        plugin_manager.reset()
        group_bus.reset()

        self._posix_patches: list = []
        if not IS_POSIX:
            state.guest_uid_gid = (988, 988)
            p_chown = mock.patch.object(os, "chown", create=True)
            p_chown.start()
            self._posix_patches.append(p_chown)

    def tearDown(self) -> None:
        feishu_io.invalidate_chat_history_cache()
        plugin_manager.reset()
        group_bus.reset()
        for p in self._posix_patches:
            p.stop()
        for k, v in self.orig_attrs.items():
            setattr(state, k, v)
        self.tmp.cleanup()

    def test_owner_only_rbac_blocks_group_admin_cmds_for_guest_and_groups(self) -> None:
        _, ctx_guest = workspace.build_request_context("oc_p2p_guest", "p2p", "ou_guest_aaaaaa")
        _, ctx_owner_group = workspace.build_request_context("oc_grp_111111", "group", "ou_owner_111111")
        _, ctx_guest_group = workspace.build_request_context("oc_grp_111111", "group", "ou_guest_aaaaaa")
        assert ctx_guest and ctx_owner_group and ctx_guest_group

        admin_probes = [
            "/groups",
            "/members 111111",
            "/invite 111111 cli_bot_222",
            "/history 111111",
            "/persona 尝试注入恶意人设",
        ]
        for ctx in (ctx_guest, ctx_owner_group, ctx_guest_group):
            for probe in admin_probes:
                handled, reply, _ = commands.handle_builtin_command(ctx, probe)
                self.assertTrue(handled, f"expected handled block for {probe}")
                self.assertIn("未知指令", reply, f"expected RBAC block for {probe} in {ctx.session_key}")
        self.assertFalse((self.base_dir / "PERSONA.md").exists())

    def test_safe_true_group_presence_persona_and_group_memory_sync_never_leaks_owner_memory(self) -> None:
        _, ctx_owner_dm = workspace.build_request_context("oc_p2p_owner", "p2p", "ou_owner_111111")
        _, ctx_guest_g = workspace.build_request_context("oc_grp_sync01", "group", "ou_guest_aaaaaa")
        _, ctx_owner_g = workspace.build_request_context("oc_grp_sync01", "group", "ou_owner_111111")
        assert ctx_owner_dm and ctx_guest_g and ctx_owner_g

        # Seed group public MEMORY.md
        (ctx_guest_g.workspace_dir / "MEMORY.md").write_text(
            "# 群聊长期记忆\n- 本群约定每周五下午做版本发布。\n",
            encoding="utf-8",
        )

        # Owner updates shared public persona via /persona in DM
        h, r, _ = commands.handle_builtin_command(ctx_owner_dm, "/persona 说话轻松简洁，像靠谱的研发同事，不端着。")
        self.assertTrue(h)
        self.assertIn("已更新机器人共享公开人设", r)

        prompts: list[str] = []

        def fake_run_agent(prompt, conv_id, req_ctx):
            prompts.append(prompt)
            return True, "收到啦", "conv_sync_1"

        with mock.patch.object(app, "run_agent", side_effect=fake_run_agent), mock.patch.object(
            feishu_io, "send_reply", return_value="om_bot_reply_01"
        ):
            app._process_message_locked(ctx_guest_g, "om_g_1", "咱们什么时候发版？")
            app._process_message_locked(ctx_owner_g, "om_g_2", "我来确认下进度")

        self.assertEqual(len(prompts), 2)
        for p in prompts:
            # Both guest and owner turns get live PERSONA.md + live group ./MEMORY.md
            self.assertIn("[机器人共享公开人设与群聊设定", p)
            self.assertIn("像靠谱的研发同事", p)
            self.assertIn("[本群公共长期记忆", p)
            self.assertIn("每周五下午做版本发布", p)
            # CRITICAL INVARIANT: Owner's private MEMORY.md NEVER enters group!
            self.assertNotIn("TOP_SECRET_WALLET_AND_POSITIONS", p)
            self.assertNotIn("SERVER_PRIVATE_TOKEN_XYZ", p)

        # Clearing persona takes effect on the very next turn
        h_clr, r_clr, _ = commands.handle_builtin_command(ctx_owner_dm, "/persona clear")
        self.assertTrue(h_clr)
        self.assertIn("已清空", r_clr)

        prompts.clear()
        with mock.patch.object(app, "run_agent", side_effect=fake_run_agent), mock.patch.object(
            feishu_io, "send_reply", return_value="om_bot_reply_02"
        ):
            app._process_message_locked(ctx_guest_g, "om_g_3", "再问一句")
        self.assertNotIn("[机器人共享公开人设与群聊设定", prompts[0])
        self.assertIn("每周五下午做版本发布", prompts[0])

        # Symlink PERSONA.md -> private MEMORY.md must be strictly rejected
        if IS_POSIX:
            (self.base_dir / "PERSONA.md").symlink_to(self.base_dir / "MEMORY.md")
            self.assertEqual(memory_bridge.read_bot_persona(), "")

    def test_feishu_history_backfill_sees_external_bots_dedups_and_updates_bot_msg_id(self) -> None:
        _, ctx_owner_dm = workspace.build_request_context("oc_p2p_owner", "p2p", "ou_owner_111111")
        _, ctx_alice_g = workspace.build_request_context("oc_grp_hist01", "group", "ou_alice_aaaaaa")
        assert ctx_owner_dm and ctx_alice_g

        # Register sibling GravBox bot with its app_id on shared group_bus
        state.cfg["group_bus"]["bot_handle"] = "zcode"
        group_bus.heartbeat("ZCodeBot", "zcode", "ou_bot_zcode", bot_app_id="cli_zcode_888")
        state.cfg["group_bus"]["bot_handle"] = "agy"
        group_bus.heartbeat("CoreBot", "agy", "ou_bot_agy_000", bot_app_id="cli_owner_bot_001")

        # Local bus already has human msg om_h1 (with generic name) + our previous reply
        group_bus.record_message(
            "oc_grp_hist01", "om_h1", "ou_bob_bbbbbb", "用户_bbbbbb", "先看看监控状态", sender_kind="human"
        )

        # Fake Feishu im.v1.message.list returning newest-first (ByCreateTimeDesc)
        # Uses real Feishu `raw_card_content` compiled AST (`property.elements`) format!
        raw_card = json.dumps({
            "json_card": json.dumps({
                "schema": "2.0",
                "header": {"property": {"title": {"tag": "plain_text", "property": {"content": "外部巡检告警"}}}},
                "body": {
                    "tag": "body",
                    "property": {
                        "elements": [
                            {
                                "tag": "markdown",
                                "property": {
                                    "elements": [
                                        {"tag": "plain_text", "property": {"content": "节点 CPU 负载正常，延迟 "}},
                                        {"tag": "code", "property": {"content": "18ms"}},
                                        {"tag": "br", "property": {}},
                                        {"tag": "plain_text", "property": {"content": "所有服务健康"}},
                                    ],
                                    "markdownElements": [],
                                },
                            }
                        ]
                    },
                },
            }, ensure_ascii=False)
        }, ensure_ascii=False)
        api_items = [
            # deleted message -> must be ignored
            types.SimpleNamespace(
                message_id="om_del",
                msg_type="text",
                deleted=True,
                create_time="1797479099000",
                parent_id="",
                body=types.SimpleNamespace(content=json.dumps({"text": "SHOULD_NOT_APPEAR"})),
                sender=types.SimpleNamespace(sender_type="user", id="ou_x", id_type="open_id", sender_name="X"),
                mentions=[],
            ),
            # system join banner -> skipped in timeline
            types.SimpleNamespace(
                message_id="om_sys",
                msg_type="system",
                deleted=False,
                create_time="1797479095000",
                parent_id="",
                body=types.SimpleNamespace(content=json.dumps({"template": "{from_user} 加入了群聊"})),
                sender=types.SimpleNamespace(sender_type="", id="", id_type="", sender_name=""),
                mentions=[],
            ),
            # external Feishu bot interactive card (raw_card_content)!
            types.SimpleNamespace(
                message_id="om_ext_bot_1",
                msg_type="interactive",
                deleted=False,
                create_time="1797479090000",
                parent_id="",
                body=types.SimpleNamespace(content=raw_card),
                sender=types.SimpleNamespace(
                    sender_type="app", id="cli_ext_monitor_999", id_type="app_id", sender_name="巡检机器人"
                ),
                mentions=[],
            ),
            # sibling GravBox bot message (matched by bot_app_id -> 🤖@zcode)
            types.SimpleNamespace(
                message_id="om_sib_bot_1",
                msg_type="text",
                deleted=False,
                create_time="1797479085000",
                parent_id="",
                body=types.SimpleNamespace(content=json.dumps({"text": "我这边单测全过了"})),
                sender=types.SimpleNamespace(
                    sender_type="app", id="cli_zcode_888", id_type="app_id", sender_name="ZCodeBot"
                ),
                mentions=[],
            ),
            # duplicate of local om_h1 -> must NOT appear twice, and upgrades generic `用户_bbbbbb` -> `BobReal`
            types.SimpleNamespace(
                message_id="om_h1",
                msg_type="text",
                deleted=False,
                create_time="1797479080000",
                parent_id="",
                body=types.SimpleNamespace(content=json.dumps({"text": "先看看监控状态"})),
                sender=types.SimpleNamespace(
                    sender_type="user", id="ou_bob_bbbbbb", id_type="open_id", sender_name="BobReal"
                ),
                mentions=[],
            ),
        ]

        fake_client = mock.MagicMock()
        fake_client.im.v1.message.list.return_value = _resp(True, types.SimpleNamespace(items=api_items))
        state.api_client = fake_client

        prompts: list[str] = []

        def fake_run_agent(prompt, conv_id, req_ctx):
            prompts.append(prompt)
            return True, "我看到了巡检机器人和 zcode 的消息！", "conv_h1"

        with mock.patch.object(app, "run_agent", side_effect=fake_run_agent), mock.patch.object(
            feishu_io, "send_reply", return_value="om_real_sent_777"
        ):
            app._process_message_locked(ctx_alice_g, "om_cur_1", "总结一下刚才群里的机器人汇报")

        self.assertEqual(len(prompts), 1)
        p = prompts[0]
        self.assertIn("🤖巡检机器人: 外部巡检告警 节点 CPU 负载正常，延迟 18ms 所有服务健康", p)
        self.assertIn("🤖@zcode: 我这边单测全过了", p)
        self.assertIn("BobReal: 先看看监控状态", p)
        self.assertEqual(p.count("先看看监控状态"), 1)
        self.assertNotIn("SHOULD_NOT_APPEAR", p)

        # Bot's own recorded group_bus message ID was upgraded to real Feishu `om_real_sent_777`!
        recent = group_bus.get_recent_messages("oc_grp_hist01")
        self.assertTrue(any(m["msg_id"] == "om_real_sent_777" for m in recent))

        # Test graceful scope-error auto-disable for background cache mode
        feishu_io.invalidate_chat_history_cache()
        fake_client.im.v1.message.list.return_value = _resp(False, None, code=99991672, msg="no permission")
        ok_b, _, _ = feishu_io.fetch_chat_history("oc_grp_hist01", limit=10, use_cache=True)
        self.assertFalse(ok_b)
        self.assertTrue(state.chat_history_api_disabled)

    def test_builtin_owner_group_commands_and_feishu_ctl_cli(self) -> None:
        _, ctx_owner_dm = workspace.build_request_context("oc_p2p_owner", "p2p", "ou_owner_111111")
        _, ctx_alice_dm = workspace.build_request_context("oc_p2p_alice", "p2p", "ou_alice_aaaaaa")
        assert ctx_owner_dm and ctx_alice_dm
        commands.handle_builtin_command(ctx_owner_dm, "/alias aaaaaa 小艾")

        # Register sibling bot @zcode with app_id on group_bus
        state.cfg["group_bus"]["bot_handle"] = "zcode"
        group_bus.heartbeat("星辰助手", "zcode", "ou_bot_zcode", bot_app_id="cli_zcode_888")
        state.cfg["group_bus"]["bot_handle"] = "agy"

        fake_client = mock.MagicMock()
        # im.v1.chat.list returns a brand-new group not yet in users_acl.json
        fake_client.im.v1.chat.list.return_value = _resp(
            True,
            types.SimpleNamespace(
                items=[
                    types.SimpleNamespace(
                        chat_id="oc_live_brandnew_999",
                        name="核心测试群",
                        description="",
                        owner_id="ou_owner_111111",
                        chat_mode="group",
                        external=False,
                    )
                ],
                has_more=False,
                page_token="",
            ),
        )
        # im.v1.chat_members.get
        fake_client.im.v1.chat_members.get.return_value = _resp(
            True,
            types.SimpleNamespace(
                items=[
                    types.SimpleNamespace(member_id="ou_owner_111111", member_id_type="open_id", name="管理员A"),
                    types.SimpleNamespace(member_id="ou_alice_aaaaaa", member_id_type="open_id", name="Alice"),
                ],
                has_more=False,
                page_token="",
            ),
        )
        # im.v1.chat_members.create
        create_calls: list[tuple[str, str, list[str]]] = []

        def fake_create_members(req):
            create_calls.append((req.chat_id, req.member_id_type, list(req.request_body.id_list)))
            return _resp(
                True,
                types.SimpleNamespace(invalid_id_list=[], not_existed_id_list=[], pending_approval_id_list=[]),
            )

        fake_client.im.v1.chat_members.create.side_effect = fake_create_members
        # im.v1.message.list for /history
        fake_client.im.v1.message.list.return_value = _resp(
            True,
            types.SimpleNamespace(
                items=[
                    types.SimpleNamespace(
                        message_id="om_hist_1",
                        msg_type="text",
                        deleted=False,
                        create_time="1797479080000",
                        parent_id="",
                        body=types.SimpleNamespace(content=json.dumps({"text": "大家好，外部助手上线了"})),
                        sender=types.SimpleNamespace(
                            sender_type="app", id="cli_ext_001", id_type="app_id", sender_name="外部小助手"
                        ),
                        mentions=[],
                    )
                ]
            ),
        )
        state.api_client = fake_client

        # 1. /groups
        h1, r1, _ = commands.handle_builtin_command(ctx_owner_dm, "/groups")
        self.assertTrue(h1)
        self.assertIn("核心测试群", r1)
        self.assertIn("oc_live_brandnew_999", r1)

        # 2. /members (resolved by group title via live chat.list!)
        h2, r2, _ = commands.handle_builtin_command(ctx_owner_dm, "/members 核心测试群")
        self.assertTrue(h2)
        self.assertIn("管理员A", r2)
        self.assertIn("小艾", r2)

        # 3. /invite mixing bot Chinese display name + raw cli_ app_id + user alias!
        h3, r3, _ = commands.handle_builtin_command(ctx_owner_dm, "/invite 核心测试群 星辰助手 cli_extra_bot_777 小艾")
        self.assertTrue(h3)
        self.assertIn("✅ 已拉入", r3)
        self.assertIn("🤖@zcode", r3)
        self.assertIn("小艾", r3)
        by_type = {t: ids for _, t, ids in create_calls}
        self.assertEqual(by_type["app_id"], ["cli_zcode_888", "cli_extra_bot_777"])
        self.assertEqual(by_type["open_id"], ["ou_alice_aaaaaa"])

        # 4. /history
        h4, r4, _ = commands.handle_builtin_command(ctx_owner_dm, "/history 核心测试群 10")
        self.assertTrue(h4)
        self.assertIn("🤖外部小助手", r4)
        self.assertIn("外部助手上线了", r4)

        # 5. Host CLI `python -m gravbox.feishu_ctl` works and never prints app_secret
        buf = io.StringIO()
        with mock.patch("sys.stdout", buf):
            rc_p = feishu_ctl.main(["persona", "set", "CLI设置的公开人设"])
        self.assertEqual(rc_p, 0)
        self.assertIn("CLI设置的公开人设", memory_bridge.read_bot_persona())
        self.assertNotIn("sec_ultra_secret_never_print", buf.getvalue())

        buf2 = io.StringIO()
        with mock.patch.object(feishu_ctl, "_init_host_client"), mock.patch("sys.stdout", buf2):
            rc_g = feishu_ctl.main(["groups"])
        self.assertEqual(rc_g, 0)
        self.assertIn("核心测试群", buf2.getvalue())
        self.assertNotIn("sec_ultra_secret_never_print", buf2.getvalue())


if __name__ == "__main__":
    unittest.main(verbosity=2)
