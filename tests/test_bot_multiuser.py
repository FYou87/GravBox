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
    backends,
    commands,
    feishu_io,
    media,
    models,
    sandbox,
    state,
    subagents,
    workspace,
)
from gravbox.plugins import plugin_manager  # noqa: E402


class FakeMention:
    def __init__(self, key: str, open_id: str, name: str):
        self.key = key
        self.id = types.SimpleNamespace(open_id=open_id)
        self.name = name


class MultiUserBotTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="gravbox_ut_")
        root = Path(self.tmp.name)
        self.base_dir = root / "base"
        self.spaces_dir = root / "spaces"
        self.extra_secret_dir = root / "private_host_dir"
        self.base_dir.mkdir(parents=True)
        self.extra_secret_dir.mkdir(parents=True)
        (self.base_dir / "media" / "inbox").mkdir(parents=True)
        (self.base_dir / "MEMORY.md").write_text("OWNER_PRIVATE_MEMORY", encoding="utf-8")
        (self.base_dir / "config.json").write_text(
            json.dumps({
                "app_id": "cli_test",
                "app_secret": "sec_test",
                "owner_open_ids": ["ou_owner_111111"],
                "sandbox_inaccessible_paths": [str(self.extra_secret_dir)],
            }),
            encoding="utf-8",
        )
        (self.base_dir / "sessions.json").write_text(
            json.dumps({"oc_owner_p2p": "conv_legacy_owner_999"}),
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
            "OWNER_ONLY_CMDS": set(state.OWNER_ONLY_CMDS),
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
        state.bot_name = "AntigravityBot"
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
        state.bg_tasks.clear()
        state.recent_fg_timeouts.clear()
        for p in self._posix_patches:
            p.stop()
        for k, v in self.orig_attrs.items():
            setattr(state, k, v)
        self.tmp.cleanup()

    def test_owner_p2p_routing_and_legacy_session_migration(self) -> None:
        ok, ctx = workspace.build_request_context("oc_owner_p2p", "p2p", "ou_owner_111111")
        self.assertTrue(ok)
        assert ctx is not None
        self.assertTrue(ctx.is_owner_p2p)
        self.assertEqual(ctx.workspace_dir, self.base_dir)
        self.assertEqual(ctx.session_key, "p2p:ou_owner_111111:oc_owner_p2p")
        self.assertEqual(ctx.legacy_session_key, "oc_owner_p2p")

        seen_calls: list[tuple[str, str | None]] = []

        def fake_run_agent(prompt, conv_id, req_ctx):
            seen_calls.append((prompt, conv_id))
            return True, "ok", conv_id or "conv_new"

        with mock.patch.object(app, "run_agent", side_effect=fake_run_agent), mock.patch.object(feishu_io, "send_reply"):
            app._process_message_locked(ctx, "om_1", "hello owner")

        self.assertEqual(seen_calls, [("hello owner", "conv_legacy_owner_999")])
        s = state.load_sessions()
        self.assertNotIn("oc_owner_p2p", s)
        self.assertEqual(s["p2p:ou_owner_111111:oc_owner_p2p"], "conv_legacy_owner_999")
        if IS_POSIX:
            self.assertEqual(oct(state.SESSIONS_PATH.stat().st_mode)[-3:], "600")

    def test_guest_p2p_isolation_and_permissions(self) -> None:
        ok_a, ctx_a = workspace.build_request_context("oc_p2p_a", "p2p", "ou_alice_aaaaaa")
        ok_b, ctx_b = workspace.build_request_context("oc_p2p_b", "p2p", "ou_bob_bbbbbb")
        self.assertTrue(ok_a and ok_b)
        assert ctx_a is not None and ctx_b is not None

        self.assertFalse(ctx_a.is_owner_p2p)
        self.assertFalse(ctx_b.is_owner_p2p)
        self.assertNotEqual(ctx_a.workspace_dir, ctx_b.workspace_dir)
        self.assertNotEqual(ctx_a.session_key, ctx_b.session_key)

        for ctx in (ctx_a, ctx_b):
            if IS_POSIX and os.geteuid() == 0:
                guest_pw = pwd.getpwnam(state.GUEST_USER)
                self.assertEqual(ctx.workspace_dir.stat().st_uid, guest_pw.pw_uid)
                self.assertEqual(oct(ctx.workspace_dir.stat().st_mode)[-3:], "700")
            gem = (ctx.workspace_dir / "GEMINI.md").read_text(encoding="utf-8")
            mem = (ctx.workspace_dir / "MEMORY.md").read_text(encoding="utf-8")
            self.assertIn("专属隔离目录", gem)
            self.assertIn("长期记忆", mem)
            self.assertNotIn("OWNER_PRIVATE_MEMORY", mem)

    def test_group_chat_forces_low_privilege_even_for_owner_and_shares_context(self) -> None:
        ok_o, ctx_o = workspace.build_request_context("oc_group_111111", "group", "ou_owner_111111")
        ok_a, ctx_a = workspace.build_request_context("oc_group_111111", "group", "ou_alice_aaaaaa")
        self.assertTrue(ok_o and ok_a)
        assert ctx_o is not None and ctx_a is not None

        # CRITICAL: Owner inside group MUST be downgraded to low-privilege!
        self.assertFalse(ctx_o.is_owner_p2p)
        self.assertFalse(ctx_a.is_owner_p2p)
        self.assertEqual(ctx_o.workspace_dir, ctx_a.workspace_dir)
        self.assertEqual(ctx_o.session_key, "group:oc_group_111111")
        self.assertEqual(ctx_a.session_key, "group:oc_group_111111")

        _, owner_p2p = workspace.build_request_context("oc_owner_p2p", "p2p", "ou_owner_111111")
        assert owner_p2p is not None
        handled, reply, _ = commands.handle_builtin_command(owner_p2p, "/alias aaaaaa Alice")
        self.assertTrue(handled)
        self.assertIn("Alice", reply)

        _, ctx_a2 = workspace.build_request_context("oc_group_111111", "group", "ou_alice_aaaaaa")
        assert ctx_a2 is not None
        prompts: list[str] = []

        def fake_run_agent(prompt, conv_id, req_ctx):
            prompts.append(prompt)
            return True, "ok", "conv_grp_1"

        with mock.patch.object(app, "run_agent", side_effect=fake_run_agent), mock.patch.object(feishu_io, "send_reply"):
            app._process_message_locked(ctx_o, "om_g1", "我先说方案A")
            app._process_message_locked(ctx_a2, "om_g2", "我补充方案B")

        self.assertEqual(len(prompts), 2)
        self.assertIn("身份: 👑管理员/老大（飞书 open_id 已验证）", prompts[0])
        self.assertIn("id=111111]", prompts[0])
        self.assertIn("我先说方案A", prompts[0])
        self.assertIn("发送者: Alice | 身份: 普通群成员（非管理员） | id=aaaaaa]", prompts[1])
        self.assertIn("我补充方案B", prompts[1])

    def test_group_mentions_and_stripping(self) -> None:
        m_bot = FakeMention("@_user_1", "ou_bot_000000", "AntigravityBot")
        m_bob = FakeMention("@_user_2", "ou_bob_bbbbbb", "Bob")

        msg_only_bob = types.SimpleNamespace(mentions=[m_bob])
        self.assertFalse(feishu_io.is_group_message_for_bot(msg_only_bob, "@_user_2 明天开会", []))
        self.assertFalse(feishu_io.is_group_message_for_bot(msg_only_bob, "/status", []))

        msg_bot_and_bob = types.SimpleNamespace(mentions=[m_bot, m_bob])
        self.assertTrue(feishu_io.is_group_message_for_bot(msg_bot_and_bob, "@_user_1 总结 @_user_2 刚才的话", []))
        stripped = feishu_io.strip_bot_mentions("@_user_1 总结 @_user_2 刚才的话", [m_bot, m_bob])
        self.assertEqual(stripped, "总结 @Bob 刚才的话")

        msg_no_mention = types.SimpleNamespace(mentions=[])
        self.assertTrue(feishu_io.is_group_message_for_bot(msg_no_mention, "/new", []))
        self.assertTrue(feishu_io.is_group_message_for_bot(msg_no_mention, "/help", []))

    def test_command_rbac_blocks_admin_for_guests_and_groups(self) -> None:
        _, ctx_guest = workspace.build_request_context("oc_p2p_a", "p2p", "ou_alice_aaaaaa")
        _, ctx_owner_in_group = workspace.build_request_context("oc_group_111111", "group", "ou_owner_111111")
        assert ctx_guest is not None and ctx_owner_in_group is not None

        with mock.patch.object(state, "run_tool_script", side_effect=AssertionError("MUST NOT RUN TOOL")):
            for ctx in (ctx_guest, ctx_owner_in_group):
                for forbidden in (
                    "/status",
                    "/users",
                    "/plugins",
                    "/block aaaaaa",
                    "/alias aaaaaa X",
                    "/setmodel aaaaaa 1",
                    "/resetuser aaaaaa",
                ):
                    handled, reply, _ = commands.handle_builtin_command(ctx, forbidden)
                    self.assertTrue(handled, f"{forbidden} should be intercepted")
                    self.assertIn("未知指令", reply)

                handled, help_txt, _ = commands.handle_builtin_command(ctx, "/help")
                self.assertTrue(handled)
                for leak_word in ("/status", "/users", "/plugins", "/block", "/setmodel", "管理员模式"):
                    self.assertNotIn(leak_word, help_txt)

    def test_legacy_custom_commands_plugin_owner_only_and_rbac(self) -> None:
        plugin_code = (
            'OWNER_COMMANDS = {"/secretping"}\n'
            'HELP_LINES = ["- **`/secretping`**：内部测试指令"]\n'
            'def handle_custom_command(ctx, cmd, parts, raw_text, helpers):\n'
            '    if cmd == "/secretping":\n'
            '        return True, f"PONG:{ctx.sender_open_id}", "插件回复"\n'
            '    return False, "", None\n'
        )
        (self.base_dir / "custom_commands.py").write_text(plugin_code, encoding="utf-8")

        _, ctx_owner = workspace.build_request_context("oc_owner_p2p", "p2p", "ou_owner_111111")
        _, ctx_guest = workspace.build_request_context("oc_p2p_a", "p2p", "ou_alice_aaaaaa")
        _, ctx_owner_group = workspace.build_request_context("oc_group_111111", "group", "ou_owner_111111")
        assert ctx_owner and ctx_guest and ctx_owner_group

        h, reply, title = commands.handle_builtin_command(ctx_owner, "/secretping")
        self.assertTrue(h)
        self.assertEqual(reply, "PONG:ou_owner_111111")
        self.assertEqual(title, "插件回复")
        _, owner_help, _ = commands.handle_builtin_command(ctx_owner, "/help")
        self.assertIn("/secretping", owner_help)

        for ctx in (ctx_guest, ctx_owner_group):
            h_bad, r_bad, _ = commands.handle_builtin_command(ctx, "/secretping")
            self.assertTrue(h_bad)
            self.assertIn("未知指令", r_bad)
            _, h_txt, _ = commands.handle_builtin_command(ctx, "/help")
            self.assertNotIn("/secretping", h_txt)

    def test_env_var_config_and_extra_sandbox_inaccessible_paths(self) -> None:
        env_dir = Path(self.tmp.name) / "env_only_secret"
        env_dir.mkdir()
        missing_cfg = Path(self.tmp.name) / "does_not_exist.json"
        state.CONFIG_PATH = missing_cfg
        with mock.patch.dict(os.environ, {
            "FEISHU_APP_ID": "cli_from_env",
            "FEISHU_APP_SECRET": "sec_from_env",
            "FEISHU_OWNER_OPEN_IDS": "ou_env_owner_1,ou_env_owner_2",
            "FEISHU_SANDBOX_INACCESSIBLE_PATHS": str(env_dir),
            "GRAVBOX_BACKEND": "agy",
        }, clear=False):
            loaded_cfg = state.load_config()
            self.assertEqual(loaded_cfg["app_id"], "cli_from_env")
            self.assertEqual(loaded_cfg["app_secret"], "sec_from_env")
            self.assertEqual(loaded_cfg["owner_open_ids"], ["ou_env_owner_1", "ou_env_owner_2"])
            self.assertEqual(loaded_cfg["backend"], "agy")
            inacc = sandbox.collect_inaccessible_paths()
            self.assertIn(str(env_dir), inacc)
            self.assertIn(str(self.extra_secret_dir), inacc)

    def test_block_unblock_and_cannot_block_owner(self) -> None:
        _, ctx_owner = workspace.build_request_context("oc_owner_p2p", "p2p", "ou_owner_111111")
        _, _ = workspace.build_request_context("oc_p2p_a", "p2p", "ou_alice_aaaaaa")
        _, _ = workspace.build_request_context("oc_group_111111", "group", "ou_alice_aaaaaa")
        assert ctx_owner is not None

        _, r = commands.handle_builtin_command(ctx_owner, "/block 111111")[:2]
        self.assertIn("无法封禁", r)

        _, r = commands.handle_builtin_command(ctx_owner, "/block aaaaaa")[:2]
        self.assertIn("已封禁", r)
        ok, ctx_blocked = workspace.build_request_context("oc_p2p_a", "p2p", "ou_alice_aaaaaa")
        self.assertFalse(ok)
        self.assertIsNone(ctx_blocked)

        _, r = commands.handle_builtin_command(ctx_owner, "/unblock aaaaaa")[:2]
        self.assertIn("已解封", r)
        ok, _ = workspace.build_request_context("oc_p2p_a", "p2p", "ou_alice_aaaaaa")
        self.assertTrue(ok)

        _, r = commands.handle_builtin_command(ctx_owner, "/blockgroup 111111")[:2]
        self.assertIn("已封禁", r)
        ok_g, _ = workspace.build_request_context("oc_group_111111", "group", "ou_owner_111111")
        self.assertFalse(ok_g)

    def test_outbound_media_exfiltration_blocked(self) -> None:
        _, ctx_a = workspace.build_request_context("oc_p2p_a", "p2p", "ou_alice_aaaaaa")
        _, ctx_b = workspace.build_request_context("oc_p2p_b", "p2p", "ou_bob_bbbbbb")
        assert ctx_a is not None and ctx_b is not None

        guest_uid, guest_gid = state.get_guest_uid_gid()
        check_uid = guest_uid if (IS_POSIX and os.geteuid() == 0) else None

        good_img = ctx_a.out_dir / "chart.png"
        good_img.write_bytes(b"\x89PNG\r\n\x1a\n1234")
        if IS_POSIX and os.geteuid() == 0:
            os.chown(good_img, guest_uid, guest_gid)

        vectors = [
            f"[[FILE:{self.base_dir / 'MEMORY.md'}]]",
            f"[[FILE:{ctx_b.workspace_dir / 'MEMORY.md'}]]",
            f"[[FILE:{ctx_a.workspace_dir}/../ou_bob_bbbbbb/MEMORY.md]]",
            f"[[IMAGE:{good_img}]]",
        ]
        if IS_POSIX:
            root_file = ctx_a.out_dir / "root_owned.txt"
            root_file.write_text("root_secret", encoding="utf-8")
            sym_owner = ctx_a.out_dir / "leak_owner.md"
            sym_owner.symlink_to(self.base_dir / "MEMORY.md")
            sym_dir = ctx_a.out_dir / "bob_link"
            sym_dir.symlink_to(ctx_b.workspace_dir)
            vectors.extend([
                f"[[FILE:{sym_owner}]]",
                f"[[FILE:{sym_dir / 'MEMORY.md'}]]",
            ])
            if os.geteuid() == 0:
                vectors.append(f"[[FILE:{root_file}]]")

        attack_text = "\n".join(vectors)
        _, imgs = media.extract_images(
            attack_text,
            allowed_roots=ctx_a.image_allowed_roots,
            require_no_symlink=True,
            require_uid=check_uid,
        )
        _, files = media.extract_files(
            attack_text,
            allowed_roots=ctx_a.file_allowed_roots,
            require_no_symlink=True,
            require_uid=check_uid,
        )
        self.assertEqual(imgs, [str(good_img.resolve())])
        self.assertEqual(files, [])

    def test_systemd_run_cmd_hides_siblings_and_sensitive_roots(self) -> None:
        _, ctx_a = workspace.build_request_context("oc_p2p_a", "p2p", "ou_alice_aaaaaa")
        _, ctx_b = workspace.build_request_context("oc_p2p_b", "p2p", "ou_bob_bbbbbb")
        _, ctx_g = workspace.build_request_context("oc_group_111111", "group", "ou_alice_aaaaaa")
        assert ctx_a is not None and ctx_b is not None and ctx_g is not None

        agy_backend = backends.get_backend("agy")
        cmd = agy_backend.build_guest_cmd("hi", "conv_123", ctx_a.workspace_dir, unit_name="feishu-agy-g-test01")
        joined = " ".join(cmd)
        self.assertIn("--unit=feishu-agy-g-test01", cmd)
        self.assertIn(f"User={state.GUEST_USER}", joined)
        self.assertIn("ProtectSystem=strict", joined)
        self.assertIn("PrivateTmp=yes", joined)
        self.assertIn("NoNewPrivileges=yes", joined)
        self.assertIn("CapabilityBoundingSet=", joined)
        self.assertIn(f"RuntimeMaxSec={state.AGY_TIMEOUT_SECS + 45}", cmd)
        self.assertIn("--disable-slash-commands", cmd)
        self.assertIn("--dangerously-skip-permissions", cmd)
        self.assertNotIn("--sandbox", cmd)
        self.assertIn(f"InaccessiblePaths={self.base_dir}", cmd)
        self.assertIn(f"InaccessiblePaths={self.extra_secret_dir}", cmd)
        self.assertIn(f"TemporaryFileSystem={state.SPACES_DIR.resolve()}:ro", cmd)
        self.assertIn(f"BindPaths={ctx_a.workspace_dir.resolve()}", cmd)
        self.assertNotIn(f"BindPaths={ctx_b.workspace_dir.resolve()}", cmd)
        self.assertIn(f"ReadWritePaths={ctx_a.workspace_dir.resolve()}", cmd)

    def test_safe_space_id_blocks_path_traversal(self) -> None:
        s = state.safe_space_id("../../../etc/passwd", "user")
        self.assertNotIn("/", s)
        self.assertNotIn("..", s)
        self.assertTrue(len(s) >= 8)

    def test_reaction_fallback_and_read_to_done_lifecycle(self) -> None:
        state.resolved_reactions.clear()
        created: list[str] = []
        deleted: list[tuple[str, str]] = []

        def fake_create(req):
            et = req.request_body.reaction_type.emoji_type
            created.append(et)
            if et == "Typing":
                return types.SimpleNamespace(success=lambda: False, code=231001, msg="invalid", data=None)
            return types.SimpleNamespace(
                success=lambda: True,
                code=0,
                msg="ok",
                data=types.SimpleNamespace(reaction_id=f"rx_{et}"),
            )

        def fake_delete(req):
            deleted.append((req.message_id, req.reaction_id))
            return types.SimpleNamespace(success=lambda: True, code=0, msg="ok")

        fake_client = types.SimpleNamespace(
            im=types.SimpleNamespace(
                v1=types.SimpleNamespace(
                    message_reaction=types.SimpleNamespace(create=fake_create, delete=fake_delete)
                )
            )
        )
        state.api_client = fake_client

        rid = feishu_io.add_reaction("om_rx_1", "Typing", fallbacks=("OnIt", "OK"))
        self.assertEqual(rid, "rx_OnIt")
        self.assertEqual(created, ["Typing", "OnIt"])
        self.assertEqual(state.resolved_reactions.get("Typing"), "OnIt")

        _, ctx = workspace.build_request_context("oc_p2p_a", "p2p", "ou_alice_aaaaaa")
        assert ctx is not None
        with mock.patch.object(app, "run_agent", return_value=(True, "hi", "conv_1")), mock.patch.object(
            feishu_io, "send_reply"
        ):
            app.process_message(ctx, "om_rx_1", "hello", read_reaction_id=rid)

        self.assertEqual(deleted, [("om_rx_1", "rx_OnIt")])
        self.assertEqual(created[-1], "DONE")

    def test_relative_paths_and_html_ext_and_traversal_blocked(self) -> None:
        _, ctx_a = workspace.build_request_context("oc_p2p_a", "p2p", "ou_alice_aaaaaa")
        _, ctx_b = workspace.build_request_context("oc_p2p_b", "p2p", "ou_bob_bbbbbb")
        assert ctx_a is not None and ctx_b is not None
        guest_uid, guest_gid = state.get_guest_uid_gid()
        check_uid = guest_uid if (IS_POSIX and os.geteuid() == 0) else None

        sub = ctx_a.workspace_dir / "demo_web"
        sub.mkdir()
        html_f = sub / "index.html"
        html_f.write_text("<h1>ok</h1>", encoding="utf-8")
        rel_img = ctx_a.out_dir / "rel.png"
        rel_img.write_bytes(b"\x89PNG\r\n\x1a\n1234")
        if IS_POSIX and os.geteuid() == 0:
            os.chown(sub, guest_uid, guest_gid)
            os.chown(html_f, guest_uid, guest_gid)
            os.chown(rel_img, guest_uid, guest_gid)

        text = (
            "[[FILE:./demo_web/index.html]]\n"
            "[[FILE:../ou_bob_bbbbbb/MEMORY.md]]\n"
            "[[IMAGE:./media/out/rel.png]]"
        )
        _, imgs = media.extract_images(
            text,
            allowed_roots=ctx_a.image_allowed_roots,
            require_no_symlink=True,
            require_uid=check_uid,
            base_dir=ctx_a.workspace_dir,
        )
        _, files = media.extract_files(
            text,
            allowed_roots=ctx_a.file_allowed_roots,
            require_no_symlink=True,
            require_uid=check_uid,
            base_dir=ctx_a.workspace_dir,
        )
        self.assertEqual(imgs, [str(rel_img.resolve())])
        self.assertEqual(files, [str(html_f.resolve())])

    def test_alias_substring_bug_and_resetuser_safety(self) -> None:
        _, ctx_owner = workspace.build_request_context("oc_owner_p2p", "p2p", "ou_owner_111111")
        _, _ = workspace.build_request_context("oc_p2p_as", "p2p", "ou_user_1234as")
        _, _ = workspace.build_request_context("oc_p2p_b", "p2p", "ou_bob_bbbbbb")
        assert ctx_owner is not None

        handled, reply, _ = commands.handle_builtin_command(ctx_owner, "/alias 1234as 小明 同学")
        self.assertTrue(handled)
        self.assertIn("**小明 同学**", reply)
        self.assertNotIn("1234as 小明", reply)

        state.save_sessions({
            "p2p:ou_user_1234as:oc_p2p_as": "c1",
            "p2p:ou_bob_bbbbbb:oc_p2p_b": "c2",
        })
        _, r_short = commands.handle_builtin_command(ctx_owner, "/resetuser p2p")[:2]
        self.assertIn("至少 4 位", r_short)
        self.assertEqual(len(state.load_sessions()), 2)

        _, r_ambig = commands.handle_builtin_command(ctx_owner, "/resetuser oc_p2p_")[:2]
        self.assertIn("匹配到多个", r_ambig)
        self.assertEqual(len(state.load_sessions()), 2)

        _, r_exact = commands.handle_builtin_command(ctx_owner, "/resetuser bbbbbb")[:2]
        self.assertIn("已清空", r_exact)
        self.assertEqual(list(state.load_sessions().keys()), ["p2p:ou_user_1234as:oc_p2p_as"])

    def test_post_placeholder_mention_resolution(self) -> None:
        m_bot = FakeMention("@_user_1", "ou_bot_000000", "AntigravityBot")
        raw_post = {
            "title": "",
            "content": [[
                {"tag": "at", "user_id": "@_user_1", "user_name": "AntigravityBot"},
                {"tag": "text", "text": " 帮我看图 "},
                {"tag": "emotion", "emoji_type": "THUMBSUP"},
            ]],
        }
        txt, imgs, at_ids = feishu_io.parse_post_content(raw_post, mentions=[m_bot])
        self.assertEqual(txt, "帮我看图 [THUMBSUP]")
        self.assertEqual(at_ids, ["ou_bot_000000"])
        self.assertTrue(feishu_io.is_group_message_for_bot(types.SimpleNamespace(mentions=[]), txt, at_ids))

    def test_per_session_model_switch_isolation_and_setmodel(self) -> None:
        _, ctx_owner = workspace.build_request_context("oc_owner_p2p", "p2p", "ou_owner_111111")
        _, ctx_a = workspace.build_request_context("oc_p2p_a", "p2p", "ou_alice_aaaaaa")
        _, ctx_b = workspace.build_request_context("oc_p2p_b", "p2p", "ou_bob_bbbbbb")
        _, ctx_g = workspace.build_request_context("oc_group_111111", "group", "ou_alice_aaaaaa")
        assert ctx_owner and ctx_a and ctx_b and ctx_g

        with mock.patch.object(models, "get_available_models", return_value=list(state.DEFAULT_MODEL_CATALOG)):
            h, r, _ = commands.handle_builtin_command(ctx_a, "/model 4")
            self.assertTrue(h)
            self.assertIn("claude-opus-4-5", r)
            self.assertEqual(models.get_session_model(ctx_a), "claude-opus-4-5")
            self.assertIsNone(models.get_session_model(ctx_owner))
            self.assertIsNone(models.get_session_model(ctx_b))
            self.assertIsNone(models.get_session_model(ctx_g))

            h, r, _ = commands.handle_builtin_command(ctx_g, "/model sonnet-4-5")
            self.assertTrue(h)
            self.assertEqual(models.get_session_model(ctx_g), "claude-sonnet-4-5")
            self.assertEqual(models.get_session_model(ctx_a), "claude-opus-4-5")

            agy_backend = backends.get_backend("agy")
            cmd_a = agy_backend.build_guest_cmd(
                "hi", None, ctx_a.workspace_dir, model_override=models.get_session_model(ctx_a)
            )
            self.assertIn("--model", cmd_a)
            self.assertIn("claude-opus-4-5", cmd_a)

            h, r, _ = commands.handle_builtin_command(ctx_a, "/setmodel bbbbbb 1")
            self.assertTrue(h)
            self.assertIn("未知指令", r)

            h, r, _ = commands.handle_builtin_command(ctx_a, "/model default")
            self.assertTrue(h)
            self.assertIsNone(models.get_session_model(ctx_a))

    def test_background_subagent_dispatch_isolation_cap_and_cancel(self) -> None:
        with state.bg_tasks_lock:
            state.bg_tasks.clear()
        _, ctx_a = workspace.build_request_context("oc_p2p_a", "p2p", "ou_alice_aaaaaa")
        _, ctx_b = workspace.build_request_context("oc_p2p_b", "p2p", "ou_bob_bbbbbb")
        assert ctx_a and ctx_b

        cleaned, prompts = subagents.extract_subagent_tasks("好的，我安排后台跑。\n[[SUBAGENT:做个3D地球仪网页\n并打包]]")
        self.assertEqual(cleaned, "好的，我安排后台跑。")
        self.assertEqual(prompts, ["做个3D地球仪网页\n并打包"])

        with mock.patch.object(subagents, "_run_background_subagent"):
            ok1, tid1, _ = subagents.spawn_background_subagent(ctx_a, "om_1", "任务1")
            ok2, tid2, _ = subagents.spawn_background_subagent(ctx_a, "om_2", "任务2")
            ok3, _, err3 = subagents.spawn_background_subagent(ctx_a, "om_3", "任务3")
            self.assertTrue(ok1 and ok2)
            self.assertFalse(ok3)
            self.assertIn("上限", err3)

            _, r_bob_list, _ = commands.handle_builtin_command(ctx_b, "/tasks")
            self.assertNotIn(tid1, r_bob_list)
            ok_bob_cancel, msg_bob_cancel = subagents.cancel_background_subagent(ctx_b, tid1)
            self.assertFalse(ok_bob_cancel)
            self.assertIn("未找到", msg_bob_cancel)

            _, r_alice_list, _ = commands.handle_builtin_command(ctx_a, "/tasks")
            self.assertIn(tid1, r_alice_list)
            self.assertIn(tid2, r_alice_list)
            ok_c, msg_c = subagents.cancel_background_subagent(ctx_a, tid1)
            self.assertTrue(ok_c)
            self.assertIn("已中止", msg_c)

            empty_msg = types.SimpleNamespace(mentions=[])
            for gcmd in ("/model", "/task 调研", "/bg 调研", "/tasks", "/cancel abc123"):
                self.assertTrue(feishu_io.is_group_message_for_bot(empty_msg, gcmd, []))

    def test_lock_free_tasks_command_runs_while_session_locked(self) -> None:
        _, ctx_a = workspace.build_request_context("oc_p2p_a", "p2p", "ou_alice_aaaaaa")
        assert ctx_a
        lock = state.get_session_lock(ctx_a.session_key)
        replies: list[str] = []
        with lock, mock.patch.object(feishu_io, "send_reply", side_effect=lambda *a, **kw: replies.append(a[2])):
            app.process_message(ctx_a, "om_lf_1", "/tasks")
        self.assertEqual(len(replies), 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
