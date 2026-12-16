import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

try:
    import pwd
except ImportError:
    pwd = None  # type: ignore[assignment]

IS_POSIX = os.name == "posix" and pwd is not None

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))
sys.path.insert(0, str(REPO_ROOT / "tools"))

from gravbox import app, commands, feishu_io, sandbox, state, workspace  # noqa: E402
from gravbox.plugins import plugin_manager  # noqa: E402
import desktop_ctl  # noqa: E402


class DesktopPluginTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="gravbox_desk_ut_")
        root = Path(self.tmp.name)
        self.base_dir = root / "base"
        self.spaces_dir = root / "spaces"
        self.plugins_dir = self.base_dir / "plugins"
        self.plugins_dir.mkdir(parents=True)
        (self.base_dir / "media" / "inbox").mkdir(parents=True)
        (self.base_dir / "config.json").write_text(
            json.dumps({
                "app_id": "cli_test",
                "app_secret": "sec_test",
                "backend": "agy",
                "owner_open_ids": ["ou_owner_111111"],
            }),
            encoding="utf-8",
        )
        # Copy real shipped plugins/desktop.example.py -> plugins/desktop.py
        src_pl = (REPO_ROOT / "plugins" / "desktop.example.py").read_text(encoding="utf-8")
        (self.plugins_dir / "desktop.py").write_text(src_pl, encoding="utf-8")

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

    def test_desktop_plugin_strictly_owner_only_and_hides_from_guests_and_groups(self) -> None:
        _, ctx_owner = workspace.build_request_context("oc_owner_p2p", "p2p", "ou_owner_111111")
        _, ctx_guest = workspace.build_request_context("oc_p2p_a", "p2p", "ou_alice_aaaaaa")
        _, ctx_owner_group = workspace.build_request_context("oc_grp_111111", "group", "ou_owner_111111")
        assert ctx_owner and ctx_guest and ctx_owner_group

        # Owner can invoke /desktop, /open, /shot, /click and gets desktop prompt hint
        tool_calls: list[tuple[str, list[str]]] = []

        def fake_tool(script_name, args=None, timeout=45):
            tool_calls.append((script_name, list(args or [])))
            return f"TOOL_OK:{script_name}:{args}"

        with mock.patch.object(state, "run_tool_script", side_effect=fake_tool):
            h1, r1, _ = commands.handle_builtin_command(ctx_owner, "/desktop")
            h2, r2, _ = commands.handle_builtin_command(ctx_owner, "/open https://example.com grid")
            h3, r3, _ = commands.handle_builtin_command(ctx_owner, "/shot grid")
            h4, r4, _ = commands.handle_builtin_command(ctx_owner, "/click 400 300 double")
            self.assertTrue(h1 and h2 and h3 and h4)
            self.assertIn("TOOL_OK:desktop_ctl.py", r1)
            self.assertEqual(tool_calls[1], ("desktop_ctl.py", ["open", "https://example.com", "--grid"]))
            self.assertEqual(tool_calls[2], ("desktop_ctl.py", ["screen", "--grid"]))
            self.assertEqual(tool_calls[3], ("desktop_ctl.py", ["click", "400", "300", "--double"]))

            # Guest and Owner-in-Group MUST NEVER invoke desktop_ctl.py or see it in /help
            for ctx in (ctx_guest, ctx_owner_group):
                for cmd_str in ("/desktop", "/open https://example.com", "/shot", "/click 10 20", "/type hi", "/key Return"):
                    hb, rb, _ = commands.handle_builtin_command(ctx, cmd_str)
                    self.assertTrue(hb)
                    self.assertIn("未知指令", rb)
                _, help_txt, _ = commands.handle_builtin_command(ctx, "/help")
                self.assertNotIn("/desktop", help_txt)
                self.assertNotIn("/open", help_txt)

        # Prompt hint injected ONLY for Owner p2p, NEVER for Guest or Owner-in-Group!
        seen_prompts: list[str] = []

        def fake_run_agent(prompt, conv_id, req_ctx):
            seen_prompts.append(prompt)
            return True, "ok", "cid_1"

        with mock.patch.object(app, "run_agent", side_effect=fake_run_agent), mock.patch.object(feishu_io, "send_reply"):
            app._process_message_locked(ctx_owner, "om_o", "帮我看网页")
            app._process_message_locked(ctx_guest, "om_g", "帮我看网页")
            app._process_message_locked(ctx_owner_group, "om_gr", "帮我看网页")

        self.assertIn("desktop_ctl.py", seen_prompts[0])
        self.assertNotIn("desktop_ctl.py", seen_prompts[1])
        self.assertNotIn("desktop_ctl.py", seen_prompts[2])

    def test_desktop_url_safety_and_static_sandbox_inaccessible_path(self) -> None:
        self.assertEqual(desktop_ctl._normalize_url("example.com"), "https://example.com")
        for bad_url in ("javascript:alert(1)", "file:///etc/passwd", "data:text/html,hi", "chrome://settings"):
            with self.assertRaises(ValueError):
                desktop_ctl._normalize_url(bad_url)

        self.assertIn("/opt/gravbox-desktop", state.STATIC_INACCESSIBLE_PATHS)
        fake_desk = Path(self.tmp.name) / "gravbox-desktop"
        fake_desk.mkdir()
        state.STATIC_INACCESSIBLE_PATHS = ("/root", str(self.base_dir), "/etc/systemd/system", str(fake_desk))
        inacc = sandbox.collect_inaccessible_paths()
        self.assertIn(str(fake_desk), inacc)


if __name__ == "__main__":
    unittest.main(verbosity=2)
