import argparse
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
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
sys.path.insert(0, str(REPO_ROOT / "scripts"))

from gravbox import (  # noqa: E402
    app,
    backends,
    commands,
    feishu_io,
    models,
    sandbox,
    state,
    workspace,
)
from gravbox.plugins import plugin_manager  # noqa: E402
import init_deploy  # noqa: E402


class AllBackendsAndStressTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="gravbox_v15_ut_")
        root = Path(self.tmp.name)
        self.base_dir = root / "base"
        self.spaces_dir = root / "spaces"
        self.guest_home = root / "guest_home"
        self.base_dir.mkdir(parents=True)
        self.guest_home.mkdir(parents=True)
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

        self.orig_attrs = {
            "BASE_DIR": state.BASE_DIR,
            "SPACES_DIR": state.SPACES_DIR,
            "USERS_SPACES_DIR": state.USERS_SPACES_DIR,
            "GROUPS_SPACES_DIR": state.GROUPS_SPACES_DIR,
            "CONFIG_PATH": state.CONFIG_PATH,
            "SESSIONS_PATH": state.SESSIONS_PATH,
            "ACL_PATH": state.ACL_PATH,
            "GUEST_HOME": state.GUEST_HOME,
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
        state.GUEST_HOME = str(self.guest_home)
        state.STATIC_INACCESSIBLE_PATHS = ("/root", str(self.base_dir), "/etc/systemd/system")
        state.cfg = state.load_config()
        state.models_cache.clear()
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
        state.models_cache.clear()
        for p in self._posix_patches:
            p.stop()
        for k, v in self.orig_attrs.items():
            setattr(state, k, v)
        self.tmp.cleanup()

    def test_all_five_backends_registered_and_codex_claude_dsh_specs(self) -> None:
        avail = backends.list_backends()
        for name in ("agy", "opencode", "codex", "claude", "dsh"):
            self.assertIn(name, avail)

        _, ctx_guest = workspace.build_request_context("oc_p2p_a", "p2p", "ou_alice_aaaaaa")
        assert ctx_guest is not None
        # All 3 instruction files seeded for multi-backend compatibility
        for fname in ("GEMINI.md", "AGENTS.md", "CLAUDE.md"):
            self.assertTrue((ctx_guest.workspace_dir / fname).is_file())

        # --- 1. CodexBackend ---
        codex = backends.get_backend("codex")
        cmd_new = codex.build_owner_cmd("--weird-prompt", None, "gpt-5.4", 600)
        self.assertEqual(cmd_new[1:3], ["exec", "--json"])
        self.assertEqual(cmd_new[-2:], ["--", "--weird-prompt"])
        cmd_res = codex.build_owner_cmd("continue", "0199a213-thread", "gpt-5-codex", 600)
        self.assertEqual(cmd_res[1:4], ["exec", "resume", "--json"])
        self.assertEqual(cmd_res[-2:], ["0199a213-thread", "continue"])

        codex_jsonl = "\n".join([
            json.dumps({"type": "thread.started", "thread_id": "0199a213-thread"}),
            json.dumps({"type": "item.completed", "item": {"id": "i1", "type": "reasoning", "text": "hidden"}}),
            json.dumps({"type": "item.completed", "item": {"id": "i2", "type": "agent_message", "text": "Codex reply"}}),
            json.dumps({"type": "turn.completed"}),
        ])
        ok, reply, cid = codex.parse_output(0, codex_jsonl, "", None, is_owner_p2p=False)
        self.assertTrue(ok)
        self.assertEqual(reply, "Codex reply")
        self.assertEqual(cid, "0199a213-thread")
        self.assertTrue(codex.is_invalid_conversation_error("Error: thread not found"))

        codex_err = json.dumps({"type": "turn.failed", "error": {"message": "401 Unauthorized invalid_api_key"}})
        ok_ce, rep_ce, _ = codex.parse_output(1, codex_err, "", None, is_owner_p2p=False)
        self.assertFalse(ok_ce)
        self.assertIn("授权", rep_ce)
        self.assertNotIn("invalid_api_key", rep_ce)

        # --- 2. ClaudeBackend ---
        claude = backends.get_backend("claude")
        with mock.patch.dict(os.environ, {"CLAUDECODE": "1"}, clear=False):
            env = claude.build_owner_env()
            self.assertNotIn("CLAUDECODE", env)

        c_cmd = claude.build_owner_cmd("audit code", "sid_claude_1", "sonnet", 600)
        self.assertIn("--output-format", c_cmd)
        self.assertIn("--resume", c_cmd)
        self.assertIn("sid_claude_1", c_cmd)
        self.assertIn("--dangerously-skip-permissions", c_cmd)

        claude_json = json.dumps({
            "type": "result",
            "subtype": "success",
            "is_error": False,
            "result": "Claude reply OK",
            "session_id": "sid_claude_2",
        })
        ok_cl, rep_cl, cid_cl = claude.parse_output(0, claude_json, "", None, is_owner_p2p=True)
        self.assertTrue(ok_cl)
        self.assertEqual(rep_cl, "Claude reply OK")
        self.assertEqual(cid_cl, "sid_claude_2")
        self.assertTrue(claude.is_invalid_conversation_error("No conversation found with session ID"))

        claude_err = json.dumps({"type": "result", "is_error": True, "result": "429 rate limit exceeded"})
        ok_cle, rep_cle, _ = claude.parse_output(1, claude_err, "", None, is_owner_p2p=False)
        self.assertFalse(ok_cle)
        self.assertIn("限流", rep_cle)

        # --- 3. DshBackend ---
        dsh = backends.get_backend("dsh")
        d_cmd = dsh.build_guest_inner_cmd("fix tests", "dsh_ses_9", "deepseek-reasoner", 600)
        self.assertIn("--profile", d_cmd)
        self.assertIn("headless", d_cmd)
        self.assertIn("--session-id", d_cmd)
        self.assertIn("dsh_ses_9", d_cmd)
        self.assertEqual(d_cmd[-2:], ["--", "fix tests"])

        dsh_jsonl = "\n".join([
            json.dumps({"type": "text_delta", "session_id": "dsh_ses_10", "delta": "Hello "}),
            json.dumps({"type": "text_delta", "session_id": "dsh_ses_10", "delta": "DeepSeek!"}),
        ])
        ok_d, rep_d, cid_d = dsh.parse_output(0, dsh_jsonl, "", None, is_owner_p2p=False)
        self.assertTrue(ok_d)
        self.assertEqual(rep_d, "Hello DeepSeek!")
        self.assertEqual(cid_d, "dsh_ses_10")

        dsh_bal_err = json.dumps({"type": "error", "error": {"message": "402 Insufficient Balance"}})
        ok_de, rep_de, _ = dsh.parse_output(1, dsh_bal_err, "", None, is_owner_p2p=False)
        self.assertFalse(ok_de)
        self.assertIn("余额", rep_de)

    def test_guest_env_file_allowlist_and_split_owner_guest_backends(self) -> None:
        _, ctx_owner = workspace.build_request_context("oc_owner_p2p", "p2p", "ou_owner_111111")
        _, ctx_guest = workspace.build_request_context("oc_p2p_a", "p2p", "ou_alice_aaaaaa")
        assert ctx_owner and ctx_guest

        # Without guest env file, EnvironmentFile must NOT appear
        cmd_no_env = sandbox.build_systemd_sandbox_cmd(["/usr/local/bin/dsh"], ctx_guest.workspace_dir)
        self.assertFalse(any("EnvironmentFile=" in x for x in cmd_no_env))

        # With guest-owned .gravbox_guest.env, ONLY that guest env file is passed (never host .env!)
        guest_env = self.guest_home / ".gravbox_guest.env"
        guest_env.write_text("DEEPSEEK_API_KEY=sk-guest-demo\n", encoding="utf-8")
        cmd_with_env = sandbox.build_systemd_sandbox_cmd(["/usr/local/bin/dsh"], ctx_guest.workspace_dir)
        self.assertIn(f"EnvironmentFile=-{guest_env}", cmd_with_env)
        self.assertFalse(any(str(self.base_dir) in x and "EnvironmentFile=" in x for x in cmd_with_env))

        # Split backends: Owner=claude, Guest=codex, plus custom backend_models override
        state.cfg["owner_backend"] = "claude"
        state.cfg["guest_backend"] = "codex"
        state.cfg["backend_models"] = {"codex": [["gpt-5.4-custom", "GPT-5.4 Custom"]]}
        state.models_cache.clear()

        self.assertEqual(backends.get_backend_for_context(ctx_owner).name, "claude")
        self.assertEqual(backends.get_backend_for_context(ctx_guest).name, "codex")

        # Per-backend /model catalog isolation & dynamic /help titles
        _, owner_m, _ = commands.handle_builtin_command(ctx_owner, "/model")
        _, guest_m, _ = commands.handle_builtin_command(ctx_guest, "/model")
        self.assertIn("Claude Code (claude)", owner_m)
        self.assertIn("sonnet", owner_m)
        self.assertIn("OpenAI Codex (codex)", guest_m)
        self.assertIn("gpt-5.4-custom", guest_m)
        self.assertNotIn("gpt-5.4-custom", owner_m)

        _, owner_help, _ = commands.handle_builtin_command(ctx_owner, "/help")
        _, guest_help, _ = commands.handle_builtin_command(ctx_guest, "/help")
        self.assertIn("Claude Code (claude)", owner_help)
        self.assertIn("OpenAI Codex (codex)", guest_help)

        with mock.patch.object(backends.get_backend("codex"), "check_guest_auth", return_value="已配置 API Key"):
            _, status_txt, _ = commands.handle_builtin_command(ctx_owner, "/status")
        self.assertIn("Owner=`claude` / Guest=`codex`", status_txt)

    def test_first_time_init_deploy_wizard_non_interactive(self) -> None:
        out_dir = Path(self.tmp.name) / "fresh_deploy"
        out_dir.mkdir()
        ns = argparse.Namespace(
            backend="claude",
            guest_backend="dsh",
            app_id="cli_wizard_test",
            app_secret="sec_wizard_test",
            owner_open_id="ou_wiz_owner",
            inaccessible="/srv/secret1,/srv/secret2",
            base_dir=str(out_dir),
            enable_sysinfo=True,
            non_interactive=True,
        )
        cfg = init_deploy.run_wizard(ns)
        self.assertEqual(cfg["backend"], "claude")
        self.assertEqual(cfg["owner_backend"], "claude")
        self.assertEqual(cfg["guest_backend"], "dsh")
        self.assertEqual(cfg["owner_open_ids"], ["ou_wiz_owner"])
        self.assertEqual(cfg["sandbox_inaccessible_paths"], ["/srv/secret1", "/srv/secret2"])

        cfg_file = out_dir / "config.json"
        self.assertTrue(cfg_file.is_file())
        if IS_POSIX:
            self.assertEqual(oct(cfg_file.stat().st_mode)[-3:], "600")
        for fname in ("GEMINI.md", "AGENTS.md", "CLAUDE.md", "MEMORY.md", "PROFILE.md"):
            self.assertTrue((out_dir / fname).is_file(), f"missing seeded template {fname}")
        self.assertTrue((out_dir / "plugins" / "sysinfo.py").is_file())

    def test_concurrency_dedup_acl_race_session_lock_and_corrupt_json_resilience(self) -> None:
        # 1. 20-thread duplicate message_id stress test
        dedup_wins = []
        barrier = threading.Barrier(20)

        def race_dedup():
            barrier.wait()
            if state.mark_seen("om_race_unique_999"):
                dedup_wins.append(1)

        threads = [threading.Thread(target=race_dedup) for _ in range(20)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(len(dedup_wins), 1)

        # 2. 10-user parallel workspace & ACL provisioning race
        errors: list[Exception] = []
        ok_users: list[str] = []
        b10 = threading.Barrier(10)

        def spawn_user(i: int):
            try:
                b10.wait()
                ok, ctx = workspace.build_request_context(f"oc_race_{i}", "p2p", f"ou_race_user_{i:04d}")
                if ok and ctx and ctx.workspace_dir.is_dir():
                    ok_users.append(ctx.sender_open_id)
            except Exception as exc:
                errors.append(exc)

        ts = [threading.Thread(target=spawn_user, args=(i,)) for i in range(10)]
        for t in ts:
            t.start()
        for t in ts:
            t.join()
        self.assertEqual(errors, [])
        self.assertEqual(len(ok_users), 10)
        acl = state.load_acl()
        self.assertEqual(len(acl["users"]), 10)

        # 3. Same-session serialization vs lock-free parallel responsiveness
        _, ctx_a = workspace.build_request_context("oc_serial_a", "p2p", "ou_serial_aaaa")
        assert ctx_a
        entered_first = threading.Event()
        release_first = threading.Event()
        order: list[str] = []

        def slow_agent(prompt, conv_id, req_ctx):
            order.append(f"start:{prompt}")
            if prompt == "msg1":
                entered_first.set()
                release_first.wait(timeout=5)
            order.append(f"end:{prompt}")
            return True, f"reply:{prompt}", "cid_ser"

        with mock.patch.object(app, "run_agent", side_effect=slow_agent), mock.patch.object(feishu_io, "send_reply"):
            t1 = threading.Thread(target=app.process_message, args=(ctx_a, "om_s1", "msg1"))
            t1.start()
            self.assertTrue(entered_first.wait(timeout=3))

            t2 = threading.Thread(target=app.process_message, args=(ctx_a, "om_s2", "msg2"))
            t2.start()
            time.sleep(0.05)
            # While msg1 holds the lock and msg2 waits, lock-free /tasks finishes immediately!
            t0 = time.time()
            app.process_message(ctx_a, "om_lf", "/tasks")
            self.assertLess(time.time() - t0, 1.0)

            release_first.set()
            t1.join(timeout=5)
            t2.join(timeout=5)

        self.assertEqual(order, ["start:msg1", "end:msg1", "start:msg2", "end:msg2"])

        # 4. Corrupted JSON graceful recovery
        state.SESSIONS_PATH.write_text("{corrupt json...", encoding="utf-8")
        state.ACL_PATH.write_text("not-a-json", encoding="utf-8")
        self.assertEqual(state.load_sessions(), {})
        recovered_acl = state.load_acl()
        self.assertIn("users", recovered_acl)
        self.assertIn("groups", recovered_acl)
        self.assertIn("models", recovered_acl)

    def test_invalid_conversation_retry_allowlist_does_not_reset_on_transient_errors(self) -> None:
        _, ctx_owner = workspace.build_request_context("oc_owner_p2p", "p2p", "ou_owner_111111")
        assert ctx_owner
        state.save_sessions({ctx_owner.session_key: "conv_existing_123"})

        # Case A: Transient 429 error MUST NOT retry with conv_id=None or wipe saved session
        calls_a: list[str | None] = []

        def fake_transient(prompt, conv_id, req_ctx):
            calls_a.append(conv_id)
            return False, "⚠️ 429 rate limit exceeded", conv_id

        with mock.patch.object(app, "run_agent", side_effect=fake_transient), mock.patch.object(feishu_io, "send_reply"):
            app._process_message_locked(ctx_owner, "om_t1", "hello")
        self.assertEqual(calls_a, ["conv_existing_123"])
        self.assertEqual(state.load_sessions().get(ctx_owner.session_key), "conv_existing_123")

        # Case B: Explicit "conversation not found" DOES retry fresh (conv_id=None) and updates saved ID
        calls_b: list[str | None] = []

        def fake_invalid_conv(prompt, conv_id, req_ctx):
            calls_b.append(conv_id)
            if conv_id is not None:
                return False, "Antigravity 返回异常：conversation not found", conv_id
            return True, "fresh reply", "conv_brand_new_456"

        with mock.patch.object(app, "run_agent", side_effect=fake_invalid_conv), mock.patch.object(
            feishu_io, "send_reply"
        ):
            app._process_message_locked(ctx_owner, "om_t2", "hello again")
        self.assertEqual(calls_b, ["conv_existing_123", None])
        self.assertEqual(state.load_sessions().get(ctx_owner.session_key), "conv_brand_new_456")


if __name__ == "__main__":
    unittest.main(verbosity=2)
