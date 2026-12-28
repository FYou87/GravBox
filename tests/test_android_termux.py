import argparse
import contextlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import types
import unittest
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))
sys.path.insert(0, str(REPO_ROOT / "scripts"))


def _ensure_optional_lark_stub() -> None:
    """Allow running Termux/local-mode unit tests on minimal dev hosts without lark_oapi installed."""
    try:
        import lark_oapi  # noqa: F401
        return
    except ModuleNotFoundError:
        pass

    class _DummyPkg(types.ModuleType):
        def __getattr__(self, _name: str):
            return type(_name, (), {"builder": classmethod(lambda cls: mock.MagicMock())})

    for mod_name in (
        "lark_oapi",
        "lark_oapi.api",
        "lark_oapi.api.contact",
        "lark_oapi.api.contact.v3",
        "lark_oapi.api.im",
        "lark_oapi.api.im.v1",
    ):
        if mod_name not in sys.modules:
            sys.modules[mod_name] = _DummyPkg(mod_name)


_ensure_optional_lark_stub()

from gravbox import (  # noqa: E402
    backends,
    feishu_io,
    media,
    memory_bridge,
    sandbox,
    state,
    subagents,
    workspace,
)
from gravbox.group_bus import group_bus  # noqa: E402
from gravbox.plugins import plugin_manager  # noqa: E402
import init_deploy  # noqa: E402


class AndroidTermuxTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="gravbox_termux_ut_")
        root = Path(self.tmp.name)
        self.base_dir = root / "base"
        self.spaces_dir = root / "spaces"
        self.fake_home = root / "home"
        self.fake_prefix = root / "termux_usr"
        self.base_dir.mkdir(parents=True)
        self.fake_home.mkdir(parents=True)
        (self.fake_home / ".local" / "bin").mkdir(parents=True)
        (self.fake_prefix / "bin").mkdir(parents=True)
        (self.base_dir / "media" / "inbox").mkdir(parents=True)
        (self.base_dir / "config.json").write_text(
            json.dumps({
                "app_id": "cli_termux_test",
                "app_secret": "sec_termux_test",
                "backend": "agy",
                "sandbox_mode": "local",
                "owner_open_ids": ["ou_owner_111111"],
                "group_bus": {
                    "enabled": True,
                    "db_path": str(root / "bus" / "group_bus.db"),
                    "bot_handle": "agy",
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
            "SYSTEMD_RUN_BIN": state.SYSTEMD_RUN_BIN,
            "OWNER_AGY_BIN": state.OWNER_AGY_BIN,
            "GUEST_AGY_BIN": state.GUEST_AGY_BIN,
            "OWNER_OPENCODE_BIN": state.OWNER_OPENCODE_BIN,
            "GUEST_OPENCODE_BIN": state.GUEST_OPENCODE_BIN,
            "OWNER_CLAUDE_BIN": state.OWNER_CLAUDE_BIN,
            "GUEST_CLAUDE_BIN": state.GUEST_CLAUDE_BIN,
            "OWNER_CODEX_BIN": state.OWNER_CODEX_BIN,
            "GUEST_CODEX_BIN": state.GUEST_CODEX_BIN,
            "OWNER_DSH_BIN": state.OWNER_DSH_BIN,
            "GUEST_DSH_BIN": state.GUEST_DSH_BIN,
            "OWNER_ZCODE_BIN": state.OWNER_ZCODE_BIN,
            "GUEST_ZCODE_BIN": state.GUEST_ZCODE_BIN,
            "cfg": dict(state.cfg),
            "bot_open_id": state.bot_open_id,
            "bot_name": state.bot_name,
            "contact_api_disabled": state.contact_api_disabled,
            "api_client": state.api_client,
            "guest_uid_gid": state.guest_uid_gid,
            "bg_tasks": dict(state.bg_tasks),
        }

        state.BASE_DIR = self.base_dir
        state.SPACES_DIR = self.spaces_dir
        state.USERS_SPACES_DIR = self.spaces_dir / "users"
        state.GROUPS_SPACES_DIR = self.spaces_dir / "groups"
        state.CONFIG_PATH = self.base_dir / "config.json"
        state.SESSIONS_PATH = self.base_dir / "sessions.json"
        state.ACL_PATH = self.base_dir / "users_acl.json"
        state.cfg = state.load_config()
        state.bot_open_id = "ou_bot_termux"
        state.bot_name = "TermuxBot"
        state.contact_api_disabled = True
        state.api_client = None
        state.guest_uid_gid = None
        state.bg_tasks.clear()
        plugin_manager.reset()
        group_bus.reset()

    def tearDown(self) -> None:
        plugin_manager.reset()
        group_bus.reset()
        state.bg_tasks.clear()
        state.bg_tasks.update(self.orig_attrs["bg_tasks"])
        for k, v in self.orig_attrs.items():
            if k in ("cfg", "bg_tasks"):
                continue
            setattr(state, k, v)
        state.cfg = dict(self.orig_attrs["cfg"])
        self.tmp.cleanup()

    def test_is_android_termux_detection_and_default_spaces_and_temp_roots(self) -> None:
        clean_env = {k: v for k, v in os.environ.items() if k not in ("TERMUX_VERSION", "PREFIX")}
        with mock.patch.dict(os.environ, clean_env, clear=True), mock.patch("os.path.exists", return_value=False):
            self.assertFalse(state.is_android_termux())

        with mock.patch.dict(os.environ, {**clean_env, "TERMUX_VERSION": "0.118.1"}, clear=True), mock.patch(
            "os.path.exists", return_value=False
        ):
            self.assertTrue(state.is_android_termux())

        with mock.patch.dict(
            os.environ, {**clean_env, "PREFIX": "/data/data/com.termux/files/usr"}, clear=True
        ), mock.patch("os.path.exists", return_value=False):
            self.assertTrue(state.is_android_termux())

        with mock.patch.dict(os.environ, clean_env, clear=True), mock.patch(
            "os.path.exists", side_effect=lambda p: str(p) == "/data/data/com.termux"
        ):
            self.assertTrue(state.is_android_termux())

        # Default spaces dir under Termux vs normal Linux
        no_spaces_env = {
            k: v
            for k, v in clean_env.items()
            if k not in ("GRAVBOX_SPACES_DIR", "FEISHU_AGY_SPACES_DIR")
        }
        with mock.patch.dict(os.environ, {**no_spaces_env, "TERMUX_VERSION": "0.118.1"}, clear=True):
            self.assertEqual(state._resolve_default_spaces_dir(), state.BASE_DIR / "spaces")

        with mock.patch.dict(os.environ, no_spaces_env, clear=True), mock.patch("os.path.exists", return_value=False):
            self.assertEqual(state._resolve_default_spaces_dir(), Path("/opt/feishu-agy-spaces"))

        # Temp dir & allowed roots include tempdir and /tmp/ without duplicates
        self.assertEqual(state.get_temp_dir(), Path(tempfile.gettempdir()))
        expected_tmp = tempfile.gettempdir().rstrip("/\\") + "/"
        self.assertIn("/tmp/", state.OWNER_IMAGE_ALLOWED_ROOTS)
        self.assertIn(expected_tmp, state.OWNER_IMAGE_ALLOWED_ROOTS)
        self.assertEqual(len(state.OWNER_IMAGE_ALLOWED_ROOTS), len(set(state.OWNER_IMAGE_ALLOWED_ROOTS)))
        self.assertIn("/tmp/", state.OWNER_FILE_ALLOWED_ROOTS)
        self.assertIn(expected_tmp, state.OWNER_FILE_ALLOWED_ROOTS)
        self.assertEqual(len(state.OWNER_FILE_ALLOWED_ROOTS), len(set(state.OWNER_FILE_ALLOWED_ROOTS)))

    def test_get_sandbox_mode_auto_systemd_local_and_env(self) -> None:
        base_env = {k: v for k, v in os.environ.items() if k != "GRAVBOX_SANDBOX_MODE"}

        # 1. Explicit config values
        state.cfg["sandbox_mode"] = "local"
        with mock.patch.dict(os.environ, base_env, clear=True):
            self.assertEqual(state.get_sandbox_mode(), "local")
            self.assertTrue(state.is_local_sandbox_mode())

        state.cfg["sandbox_mode"] = "systemd"
        with mock.patch.dict(os.environ, base_env, clear=True):
            self.assertEqual(state.get_sandbox_mode(), "systemd")
            self.assertFalse(state.is_local_sandbox_mode())

        # 2. Env GRAVBOX_SANDBOX_MODE when cfg is auto/unset
        state.cfg["sandbox_mode"] = "auto"
        with mock.patch.dict(os.environ, {**base_env, "GRAVBOX_SANDBOX_MODE": "local"}, clear=True):
            self.assertEqual(state.get_sandbox_mode(), "local")
        with mock.patch.dict(os.environ, {**base_env, "GRAVBOX_SANDBOX_MODE": "systemd"}, clear=True):
            self.assertEqual(state.get_sandbox_mode(), "systemd")

        # 3. Auto detection: Linux root + systemd-run + not Termux -> systemd
        state.cfg.pop("sandbox_mode", None)
        with mock.patch.dict(os.environ, base_env, clear=True), mock.patch.object(os, "name", "posix"), mock.patch.object(
            os, "geteuid", return_value=0, create=True
        ), mock.patch("os.path.isfile", return_value=True), mock.patch.object(
            state, "is_android_termux", return_value=False
        ):
            self.assertEqual(state.get_sandbox_mode(), "systemd")

        # 4. Auto detection: Termux even if euid==0 & systemd-run existed -> local
        with mock.patch.dict(os.environ, base_env, clear=True), mock.patch.object(os, "name", "posix"), mock.patch.object(
            os, "geteuid", return_value=0, create=True
        ), mock.patch("os.path.isfile", return_value=True), mock.patch.object(
            state, "is_android_termux", return_value=True
        ):
            self.assertEqual(state.get_sandbox_mode(), "local")

        # 5. Auto detection: non-root Linux -> local
        with mock.patch.dict(os.environ, base_env, clear=True), mock.patch.object(os, "name", "posix"), mock.patch.object(
            os, "geteuid", return_value=1000, create=True
        ), mock.patch("os.path.isfile", return_value=True), mock.patch.object(
            state, "is_android_termux", return_value=False
        ):
            self.assertEqual(state.get_sandbox_mode(), "local")

        # 6. Auto detection: root Linux without systemd-run -> local
        with mock.patch.dict(os.environ, base_env, clear=True), mock.patch.object(os, "name", "posix"), mock.patch.object(
            os, "geteuid", return_value=0, create=True
        ), mock.patch("os.path.isfile", return_value=False), mock.patch.object(
            state, "is_android_termux", return_value=False
        ):
            self.assertEqual(state.get_sandbox_mode(), "local")

    def test_resolve_cli_bin_search_order_and_fallback(self) -> None:
        configured_bin = Path(self.tmp.name) / "explicit_agy"
        configured_bin.write_text("#!/bin/sh\n", encoding="utf-8")
        missing_cfg = str(Path(self.tmp.name) / "nonexistent_bin")

        # 1. Existing configured path wins immediately
        self.assertEqual(state.resolve_cli_bin(str(configured_bin), "agy"), str(configured_bin))

        # 2. ~/.local/bin/<cmd>
        local_bin = self.fake_home / ".local" / "bin" / "demo_cli"
        local_bin.write_text("#!/bin/sh\n", encoding="utf-8")
        with mock.patch.object(Path, "home", return_value=self.fake_home), mock.patch.dict(
            os.environ, {"PREFIX": str(self.fake_prefix)}, clear=False
        ), mock.patch.object(shutil, "which", return_value=None):
            self.assertEqual(state.resolve_cli_bin(missing_cfg, "demo_cli"), str(local_bin))

        # 3. $PREFIX/bin/<cmd>
        prefix_bin = self.fake_prefix / "bin" / "prefix_cli"
        prefix_bin.write_text("#!/bin/sh\n", encoding="utf-8")
        with mock.patch.object(Path, "home", return_value=self.fake_home), mock.patch.dict(
            os.environ, {"PREFIX": str(self.fake_prefix)}, clear=False
        ), mock.patch.object(shutil, "which", return_value=None):
            self.assertEqual(state.resolve_cli_bin(missing_cfg, "prefix_cli"), str(prefix_bin))

        # 4. shutil.which(<cmd>)
        with mock.patch.object(Path, "home", return_value=self.fake_home), mock.patch.dict(
            os.environ, {"PREFIX": str(self.fake_prefix)}, clear=False
        ), mock.patch.object(shutil, "which", return_value="/custom/path/which_cli"):
            self.assertEqual(state.resolve_cli_bin(missing_cfg, "which_cli"), "/custom/path/which_cli")

        # 5. Fallback to configured string when not found anywhere
        with mock.patch.object(Path, "home", return_value=self.fake_home), mock.patch.dict(
            os.environ, {"PREFIX": str(self.fake_prefix)}, clear=False
        ), mock.patch.object(shutil, "which", return_value=None):
            self.assertEqual(state.resolve_cli_bin(missing_cfg, "totally_missing_cli"), missing_cfg)

    def test_get_guest_uid_gid_and_safe_chown_guest(self) -> None:
        sample = self.base_dir / "sample.txt"
        sample.write_text("ok", encoding="utf-8")

        # Local mode: returns current uid/gid (POSIX) or (0, 0) (non-POSIX), never calls pwd.getpwnam or os.chown
        state.cfg["sandbox_mode"] = "local"
        state.guest_uid_gid = (9999, 9999)  # stale cached value must be ignored in local mode
        with mock.patch.object(os, "chown", side_effect=AssertionError("MUST NOT CHOWN"), create=True):
            if os.name == "posix":
                self.assertEqual(state.get_guest_uid_gid(), (os.getuid(), os.getgid()))
            else:
                self.assertEqual(state.get_guest_uid_gid(), (0, 0))
            state.safe_chown_guest(sample)

        # Systemd mode non-root: safe_chown_guest is a no-op
        state.cfg["sandbox_mode"] = "systemd"
        with mock.patch.object(os, "name", "posix"), mock.patch.object(
            os, "geteuid", return_value=1000, create=True
        ), mock.patch.object(os, "chown", side_effect=AssertionError("MUST NOT CHOWN"), create=True):
            state.safe_chown_guest(sample)

        # Systemd mode root: calls os.chown with guest uid/gid (and skips symlinks)
        state.guest_uid_gid = None
        fake_pw = types.SimpleNamespace(pw_uid=1234, pw_gid=1234)
        fake_pwd = types.SimpleNamespace(getpwnam=mock.MagicMock(return_value=fake_pw))
        with mock.patch.object(state, "pwd", fake_pwd), mock.patch.object(os, "name", "posix"), mock.patch.object(
            os, "geteuid", return_value=0, create=True
        ), mock.patch.object(os, "chown", create=True) as m_chown:
            self.assertEqual(state.get_guest_uid_gid(), (1234, 1234))
            fake_pwd.getpwnam.assert_called_once_with(state.GUEST_USER)
            state.safe_chown_guest(sample)
            m_chown.assert_called_once_with(sample, 1234, 1234)

            # Symlinks must be skipped even as root in systemd mode
            m_chown.reset_mock()
            fake_sym = mock.MagicMock(spec=Path)
            fake_sym.is_symlink.return_value = True
            fake_sym.exists.return_value = True
            state.safe_chown_guest(fake_sym)
            m_chown.assert_not_called()

    def test_workspace_media_memory_and_group_bus_work_in_local_mode_without_agy_guest(self) -> None:
        state.cfg["sandbox_mode"] = "local"
        state.guest_uid_gid = None
        failing_pwd = types.SimpleNamespace(getpwnam=mock.MagicMock(side_effect=KeyError("no agy-guest")))

        with mock.patch.object(state, "pwd", failing_pwd):
            # 1. Guest & Group workspaces seed cleanly without agy-guest
            ok_u, ctx_u = workspace.build_request_context("oc_dm_alice", "p2p", "ou_alice_aaaaaa")
            ok_g, ctx_g = workspace.build_request_context("oc_grp_local1", "group", "ou_alice_aaaaaa")
            self.assertTrue(ok_u and ok_g)
            assert ctx_u and ctx_g
            self.assertTrue((ctx_u.workspace_dir / "GEMINI.md").is_file())
            self.assertTrue((ctx_u.workspace_dir / "MEMORY.md").is_file())
            self.assertTrue((ctx_g.workspace_dir / "shared").is_dir())

            # 2. media.write_inbox_bytes + require_uid work seamlessly in local mode
            saved = media.write_inbox_bytes(ctx_u.inbox_dir, "rx_test.png", b"\x89PNG\r\n\x1a\n1234", chown_guest=True)
            self.assertTrue(saved.is_file())
            out_img = ctx_u.out_dir / "chart.png"
            out_img.write_bytes(b"\x89PNG\r\n\x1a\n5678")
            req_uid = state.get_guest_uid_gid()[0]
            _, imgs = media.extract_images(
                f"done [[IMAGE:{out_img}]]",
                allowed_roots=ctx_u.image_allowed_roots,
                require_no_symlink=True,
                require_uid=req_uid,
                base_dir=ctx_u.workspace_dir,
            )
            self.assertEqual(imgs, [str(out_img.resolve())])

            # 3. memory_bridge.write_user_profile works for guest in local mode
            ok_prof, _ = memory_bridge.write_user_profile(ctx_u, "Android Termux Tester")
            self.assertTrue(ok_prof)
            self.assertIn("Android Termux Tester", memory_bridge.read_user_profile(ctx_u))

            # 4. group_bus shared file pull/push works in local mode
            (ctx_g.workspace_dir / "shared" / "note.txt").write_text("hello termux", encoding="utf-8")
            pushed = group_bus.push_group_shared_files("oc_grp_local1", ctx_g.workspace_dir, chown_guest=True)
            self.assertEqual(pushed, 1)
            ws_other = self.spaces_dir / "groups" / "oc_grp_local1_peer"
            ws_other.mkdir(parents=True)
            pulled = group_bus.pull_group_shared_files("oc_grp_local1", ws_other, chown_guest=True)
            self.assertEqual(pulled, 1)
            self.assertEqual((ws_other / "shared" / "note.txt").read_text(encoding="utf-8"), "hello termux")

            failing_pwd.getpwnam.assert_not_called()

    def test_check_sandbox_ready_across_all_six_backends_local_and_systemd(self) -> None:
        backend_specs = [
            ("agy", "OWNER_AGY_BIN", "GUEST_AGY_BIN"),
            ("opencode", "OWNER_OPENCODE_BIN", "GUEST_OPENCODE_BIN"),
            ("claude", "OWNER_CLAUDE_BIN", "GUEST_CLAUDE_BIN"),
            ("codex", "OWNER_CODEX_BIN", "GUEST_CODEX_BIN"),
            ("dsh", "OWNER_DSH_BIN", "GUEST_DSH_BIN"),
            ("zcode", "OWNER_ZCODE_BIN", "GUEST_ZCODE_BIN"),
        ]
        state.SYSTEMD_RUN_BIN = str(Path(self.tmp.name) / "missing_systemd_run")

        # Local mode: does NOT require SYSTEMD_RUN_BIN, only checks resolved CLI binary
        state.cfg["sandbox_mode"] = "local"
        for bname, owner_attr, guest_attr in backend_specs:
            b = backends.get_backend(bname)
            fake_bin = self.fake_prefix / "bin" / bname
            fake_bin.write_text("#!/bin/sh\n", encoding="utf-8")
            setattr(state, owner_attr, str(Path(self.tmp.name) / f"no_owner_{bname}"))
            setattr(state, guest_attr, str(Path(self.tmp.name) / f"no_guest_{bname}"))

            # Resolves via $PREFIX/bin/<cmd> without systemd-run
            with mock.patch.object(Path, "home", return_value=self.fake_home), mock.patch.dict(
                os.environ, {"PREFIX": str(self.fake_prefix)}, clear=False
            ), mock.patch.object(shutil, "which", return_value=None):
                ok, reason = b.check_sandbox_ready()
                self.assertTrue(ok, f"{bname} should be ready in local mode: {reason}")

            # Missing binary fails clearly in local mode
            fake_bin.unlink()
            with mock.patch.object(Path, "home", return_value=self.fake_home), mock.patch.dict(
                os.environ, {"PREFIX": str(self.fake_prefix)}, clear=False
            ), mock.patch.object(shutil, "which", return_value=None):
                ok_miss, reason_miss = b.check_sandbox_ready()
                self.assertFalse(ok_miss, f"{bname} should fail when binary missing in local mode")
                self.assertIn("local", reason_miss)

        # Systemd mode: requires SYSTEMD_RUN_BIN even if CLI binary exists
        state.cfg["sandbox_mode"] = "systemd"
        fake_agy = Path(self.tmp.name) / "real_guest_agy"
        fake_agy.write_text("#!/bin/sh\n", encoding="utf-8")
        state.GUEST_AGY_BIN = str(fake_agy)
        ok_sys, reason_sys = backends.get_backend("agy").check_sandbox_ready()
        self.assertFalse(ok_sys)
        self.assertIn("systemd-run", reason_sys)

    def test_local_mode_run_interactive_clean_env_timeout_and_check_guest_auth(self) -> None:
        state.cfg["sandbox_mode"] = "local"
        state.SYSTEMD_RUN_BIN = str(Path(self.tmp.name) / "missing_systemd_run")
        _, ctx_guest = workspace.build_request_context("oc_dm_guest_run", "p2p", "ou_alice_aaaaaa")
        assert ctx_guest is not None

        # 1. Real subprocess execution via local mode Popen (clean env, cwd=workspace_dir, no systemd-run)
        fake_cli_script = Path(self.tmp.name) / "fake_agy_local.py"
        fake_cli_script.write_text(
            "import json, os, sys\n"
            "payload = {\n"
            "    'cwd': os.getcwd(),\n"
            "    'home': os.environ.get('HOME', ''),\n"
            "    'prefix': os.environ.get('PREFIX', ''),\n"
            "    'ld': os.environ.get('LD_LIBRARY_PATH', ''),\n"
            "    'no_proxy': os.environ.get('NO_PROXY', ''),\n"
            "    'path': os.environ.get('PATH', ''),\n"
            "    'leaked_secret': os.environ.get('FEISHU_APP_SECRET', ''),\n"
            "}\n"
            "print(json.dumps({'status': 'SUCCESS', 'response': json.dumps(payload), 'conversation_id': 'cid_local_1'}))\n",
            encoding="utf-8",
        )

        agy = backends.get_backend("agy")
        with mock.patch.object(agy, "check_sandbox_ready", return_value=(True, "")), mock.patch.object(
            agy,
            "build_guest_inner_cmd",
            return_value=[sys.executable, str(fake_cli_script)],
        ), mock.patch.dict(
            os.environ,
            {
                "PREFIX": str(self.fake_prefix),
                "LD_LIBRARY_PATH": "/data/data/com.termux/files/usr/lib",
                "FEISHU_APP_SECRET": "TOP_SECRET_MUST_NOT_LEAK",
            },
            clear=False,
        ):
            ok, reply, cid = agy.run_interactive("hello local", None, ctx_guest, model="gemini-2.5-flash")
        self.assertTrue(ok, reply)
        self.assertEqual(cid, "cid_local_1")
        data = json.loads(reply)
        self.assertEqual(Path(data["cwd"]).resolve(), ctx_guest.workspace_dir.resolve())
        self.assertEqual(data["prefix"], str(self.fake_prefix))
        self.assertEqual(data["ld"], "/data/data/com.termux/files/usr/lib")
        self.assertEqual(data["no_proxy"], "*")
        self.assertIn(str(self.fake_prefix / "bin"), data["path"])
        self.assertEqual(data["leaked_secret"], "")

        # 2. Timeout path terminates process group cleanly without systemd-run
        fake_proc = mock.MagicMock()
        fake_proc.pid = 42424
        fake_proc.communicate.side_effect = [subprocess.TimeoutExpired(cmd=["agy"], timeout=5), ("", "")]
        with mock.patch.object(agy, "check_sandbox_ready", return_value=(True, "")), mock.patch.object(
            agy, "build_guest_inner_cmd", return_value=["/bin/agy", "-p", "hi"]
        ), mock.patch("subprocess.Popen", return_value=fake_proc) as m_popen, mock.patch.object(
            sandbox, "terminate_process_group"
        ) as m_term:
            ok_to, rep_to, cid_to = agy.run_interactive("slow", "cid_keep", ctx_guest, timeout_secs=60)
        self.assertFalse(ok_to)
        self.assertIn("超过", rep_to)
        self.assertEqual(cid_to, "cid_keep")
        self.assertTrue(m_popen.call_args.kwargs.get("start_new_session"))
        self.assertEqual(m_popen.call_args.kwargs.get("cwd"), str(ctx_guest.workspace_dir))
        m_term.assert_called_once_with(fake_proc, force=False)

        # 3. check_guest_auth in local mode runs CLI directly (no systemd-run)
        fake_agy_bin = self.fake_prefix / "bin" / "agy"
        fake_agy_bin.write_text("#!/bin/sh\n", encoding="utf-8")
        state.GUEST_AGY_BIN = str(fake_agy_bin)
        with mock.patch(
            "subprocess.run", return_value=types.SimpleNamespace(returncode=0, stdout="logged in", stderr="")
        ) as m_auth:
            auth_status = agy.check_guest_auth()
        self.assertEqual(auth_status, "已登录")
        self.assertEqual(m_auth.call_args[0][0], [str(fake_agy_bin), "login", "--status"])

        # OpenCode local auth check (no systemd-run)
        fake_oc_bin = self.fake_prefix / "bin" / "opencode"
        fake_oc_bin.write_text("#!/bin/sh\n", encoding="utf-8")
        state.GUEST_OPENCODE_BIN = str(fake_oc_bin)
        with mock.patch(
            "subprocess.run", return_value=types.SimpleNamespace(returncode=0, stdout="openai: active", stderr="")
        ) as m_oc_auth:
            oc_status = backends.get_backend("opencode").check_guest_auth()
        self.assertEqual(oc_status, "已绑定服务商")
        self.assertEqual(m_oc_auth.call_args[0][0], [str(fake_oc_bin), "--standalone", "auth", "list"])

        # Claude, Codex, Dsh, ZCode local auth checks (no systemd-run)
        with mock.patch.dict(
            os.environ,
            {
                "ANTHROPIC_API_KEY": "sk-ant-demo",
                "OPENAI_API_KEY": "sk-openai-demo",
                "DEEPSEEK_API_KEY": "sk-ds-demo",
                "ZCODE_API_KEY": "sk-zc-demo",
            },
            clear=False,
        ), mock.patch.object(Path, "home", return_value=self.fake_home):
            self.assertEqual(backends.get_backend("claude").check_guest_auth(), "已配置 API Key")
            self.assertEqual(backends.get_backend("codex").check_guest_auth(), "已配置 API Key")
            self.assertEqual(backends.get_backend("dsh").check_guest_auth(), "已配置 API Key")
            self.assertEqual(backends.get_backend("zcode").check_guest_auth(), "已配置 API Key")

        # Claude & Codex direct CLI fallback in local mode when no env/cred file exists
        clean_keys_env = {
            k: v
            for k, v in os.environ.items()
            if k not in ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "DEEPSEEK_API_KEY", "ZCODE_API_KEY")
        }
        fake_cl_bin = self.fake_prefix / "bin" / "claude"
        fake_cl_bin.write_text("#!/bin/sh\n", encoding="utf-8")
        state.GUEST_CLAUDE_BIN = str(fake_cl_bin)
        with mock.patch.dict(os.environ, clean_keys_env, clear=True), mock.patch.object(
            Path, "home", return_value=self.fake_home
        ), mock.patch(
            "subprocess.run", return_value=types.SimpleNamespace(returncode=0, stdout="ok", stderr="")
        ) as m_cl_auth:
            self.assertEqual(backends.get_backend("claude").check_guest_auth(), "已登录")
            self.assertEqual(m_cl_auth.call_args[0][0], [str(fake_cl_bin), "auth", "status"])

    def test_background_subagent_runs_directly_in_local_mode_without_systemd(self) -> None:
        state.cfg["sandbox_mode"] = "local"
        _, ctx_guest = workspace.build_request_context("oc_dm_bg_local", "p2p", "ou_alice_aaaaaa")
        assert ctx_guest is not None

        script = Path(self.tmp.name) / "fake_bg_local.py"
        script.write_text(
            "import json, os\n"
            "print(json.dumps({'status': 'SUCCESS', 'response': 'bg_cwd=' + os.getcwd(), 'conversation_id': 'c1'}))\n",
            encoding="utf-8",
        )
        agy = backends.get_backend("agy")
        task = state.BackgroundTask(
            task_id="loc123",
            session_key=ctx_guest.session_key,
            chat_id=ctx_guest.chat_id,
            chat_type="p2p",
            sender_open_id=ctx_guest.sender_open_id,
            sender_label="Alice",
            reply_to_msg_id="om_bg_loc",
            is_owner_p2p=False,
            prompt="do work",
            summary="do work",
            model="",
            status="queued",
            created_at=1.0,
        )
        sent: list[str] = []
        with mock.patch.object(agy, "check_sandbox_ready", return_value=(True, "")), mock.patch.object(
            agy, "build_guest_inner_cmd", return_value=[sys.executable, str(script)]
        ), mock.patch.object(
            agy, "build_guest_cmd", side_effect=AssertionError("MUST NOT CALL systemd build_guest_cmd in local mode")
        ), mock.patch.object(
            feishu_io, "send_reply", side_effect=lambda cid, mid, text, **kw: sent.append(text)
        ):
            subagents._run_background_subagent(task, ctx_guest)

        self.assertEqual(task.status, "done")
        self.assertEqual(task.unit_name, "")
        self.assertEqual(len(sent), 1)
        self.assertIn(str(ctx_guest.workspace_dir.resolve()), sent[0])

    def test_init_deploy_sandbox_mode_local_and_termux_autodetect(self) -> None:
        out_dir = Path(self.tmp.name) / "termux_deploy"
        out_dir.mkdir()
        ns = argparse.Namespace(
            backend="agy",
            guest_backend=None,
            sandbox_mode="local",
            app_id="cli_local_wiz",
            app_secret="sec_local_wiz",
            owner_open_id="ou_local_owner",
            inaccessible="",
            base_dir=str(out_dir),
            enable_sysinfo=False,
            non_interactive=True,
        )
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            cfg = init_deploy.run_wizard(ns)
        output = buf.getvalue()
        self.assertEqual(cfg.get("sandbox_mode"), "local")
        written = json.loads((out_dir / "config.json").read_text(encoding="utf-8"))
        self.assertEqual(written.get("sandbox_mode"), "local")
        self.assertIn("start_termux.sh", output)
        self.assertIn("ANDROID_TERMUX.md", output)
        self.assertNotIn("setup_guest.sh", output)
        self.assertNotIn("su -s /bin/bash - agy-guest", output)

        # Auto mode on Termux also selects local
        out_dir2 = Path(self.tmp.name) / "termux_auto"
        out_dir2.mkdir()
        ns_auto = argparse.Namespace(
            backend="claude",
            guest_backend=None,
            sandbox_mode="auto",
            app_id="cli_auto_wiz",
            app_secret="sec_auto_wiz",
            owner_open_id="",
            inaccessible="",
            base_dir=str(out_dir2),
            enable_sysinfo=False,
            non_interactive=True,
        )
        buf2 = io.StringIO()
        with mock.patch.dict(os.environ, {"TERMUX_VERSION": "0.118.1"}, clear=False), contextlib.redirect_stdout(buf2):
            cfg2 = init_deploy.run_wizard(ns_auto)
        self.assertEqual(cfg2.get("sandbox_mode"), "local")
        self.assertIn("Android/Termux", buf2.getvalue())

    def test_install_termux_script_and_docs_hygiene(self) -> None:
        installer = REPO_ROOT / "scripts" / "install_termux.sh"
        doc = REPO_ROOT / "docs" / "ANDROID_TERMUX.md"
        self.assertTrue(installer.is_file())
        self.assertTrue(doc.is_file())
        raw_sh = installer.read_bytes()
        self.assertNotIn(b"\r\n", raw_sh, "install_termux.sh must use Unix LF line endings")
        sh_text = raw_sh.decode("utf-8")
        self.assertIn("https://antigravity.google/cli/install.sh", sh_text)
        self.assertIn("termux-wake-lock", sh_text)
        self.assertIn("termux-wake-unlock", sh_text)
        self.assertIn("allow-external-apps=true", sh_text)
        self.assertIn("termux-reload-settings", sh_text)
        self.assertNotIn("termux-api", sh_text)
        self.assertIn("max_phantom_processes", sh_text)
        self.assertIn("start_termux.sh", sh_text)
        doc_text = doc.read_text(encoding="utf-8")
        self.assertIn("Mode A", doc_text)
        self.assertIn("Mode B", doc_text)
        self.assertIn("/phone pair", doc_text)
        self.assertIn("adb pair", doc_text)
        self.assertNotIn("`termux-api`", doc_text)
        self.assertIn("allow-external-apps=true", doc_text)


if __name__ == "__main__":
    unittest.main(verbosity=2)
