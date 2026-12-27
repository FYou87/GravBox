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

from gravbox import app, backends, commands, feishu_io, state, workspace  # noqa: E402
from gravbox.backends import AgentBackend  # noqa: E402
from gravbox.plugins import GravBoxPlugin, plugin_manager  # noqa: E402


class DummyCodexBackend(AgentBackend):
    name = "codex-test"
    display_name = "Codex Test"

    def build_owner_cmd(self, prompt, conv_id, model, timeout_secs):
        cmd = ["/usr/local/bin/codex", "exec", prompt]
        if model:
            cmd += ["--model", model]
        return cmd

    def build_guest_inner_cmd(self, prompt, conv_id, model, timeout_secs):
        cmd = ["/usr/local/bin/codex", "exec", "--sandbox", prompt]
        if model:
            cmd += ["--model", model]
        return cmd

    def parse_output(self, returncode, stdout, stderr, conv_id, is_owner_p2p):
        return (returncode == 0), (stdout or "").strip(), conv_id or "codex_conv_1"

    def list_models(self):
        return [("gpt-5-codex", "GPT-5 Codex")]


class PluginsAndBackendsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="gravbox_pb_ut_")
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
                "plugins": {
                    "disabled": ["disabled_demo"],
                    "config": {
                        "public_greet": {"prefix": "Hola"},
                    },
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
        state.bg_tasks.clear()
        state.recent_fg_timeouts.clear()
        plugin_manager.reset()

        self._posix_patches: list = []
        if not IS_POSIX:
            state.guest_uid_gid = (988, 988)
            p_chown = mock.patch.object(os, "chown", create=True)
            p_chown.start()
            self._posix_patches.append(p_chown)

    def tearDown(self) -> None:
        plugin_manager.reset()
        backends.unregister_backend("codex-test")
        for p in self._posix_patches:
            p.stop()
        for k, v in self.orig_attrs.items():
            setattr(state, k, v)
        self.tmp.cleanup()

    def test_dropin_plugin_autodiscovery_skip_rules_and_disabled_list(self) -> None:
        # Should be skipped: *.example.py and _*.py
        (self.plugins_dir / "ignored.example.py").write_text(
            "raise RuntimeError('example file MUST NOT be imported')\n",
            encoding="utf-8",
        )
        (self.plugins_dir / "_helper.py").write_text(
            "raise RuntimeError('underscore file MUST NOT be imported')\n",
            encoding="utf-8",
        )
        # Should be skipped by config.json plugins.disabled
        (self.plugins_dir / "disabled_demo.py").write_text(
            "from gravbox.plugins import GravBoxPlugin\n"
            "class DisabledPlugin(GravBoxPlugin):\n"
            "    name = 'disabled_demo'\n"
            "    commands = {'/nope'}\n"
            "PLUGIN = DisabledPlugin()\n",
            encoding="utf-8",
        )
        # Owner-only plugin attempting to override core /help (must ignore /help, keep /ops)
        (self.plugins_dir / "ops.py").write_text(
            "from gravbox.plugins import GravBoxPlugin\n"
            "class OpsPlugin(GravBoxPlugin):\n"
            "    name = 'ops'\n"
            "    version = '1.2.0'\n"
            "    description = 'Owner ops tools'\n"
            "    scope = 'owner'\n"
            "    commands = {'/ops', '/help'}\n"
            "    help_lines = ['- **`/ops`**：管理员运维检查']\n"
            "    def handle_command(self, ctx, cmd, parts, raw_text, api):\n"
            "        if cmd == '/ops':\n"
            "            return True, f'OPS_OK:{ctx.sender_open_id}', 'Ops'\n"
            "        return False, '', None\n"
            "PLUGIN = OpsPlugin()\n",
            encoding="utf-8",
        )
        # Public scope='all' plugin reading plugins.config
        (self.plugins_dir / "public_greet.py").write_text(
            "from gravbox.plugins import GravBoxPlugin\n"
            "class PublicGreet(GravBoxPlugin):\n"
            "    name = 'public_greet'\n"
            "    version = '0.9.0'\n"
            "    description = 'Public greeter'\n"
            "    scope = 'all'\n"
            "    commands = {'/hello'}\n"
            "    lock_free_commands = {'/hello'}\n"
            "    help_lines = ['- **`/hello`**：全员打招呼']\n"
            "    def handle_command(self, ctx, cmd, parts, raw_text, api):\n"
            "        if cmd == '/hello':\n"
            "            prefix = api.get_plugin_config(self.name).get('prefix', 'Hi')\n"
            "            return True, f'{prefix} {ctx.sender_label}', 'Greet'\n"
            "        return False, '', None\n"
            "PLUGIN = PublicGreet()\n",
            encoding="utf-8",
        )

        _, ctx_owner = workspace.build_request_context("oc_owner_p2p", "p2p", "ou_owner_111111")
        _, ctx_guest = workspace.build_request_context("oc_p2p_a", "p2p", "ou_alice_aaaaaa")
        _, ctx_group = workspace.build_request_context("oc_group_111111", "group", "ou_owner_111111")
        assert ctx_owner and ctx_guest and ctx_group

        # Owner sees both plugins in /plugins and disabled_demo is excluded
        h_pl, r_pl, _ = commands.handle_builtin_command(ctx_owner, "/plugins")
        self.assertTrue(h_pl)
        self.assertIn("ops", r_pl)
        self.assertIn("public_greet", r_pl)
        self.assertNotIn("disabled_demo", r_pl)

        # Core /help is NOT hijacked
        _, owner_help, _ = commands.handle_builtin_command(ctx_owner, "/help")
        self.assertIn("/ops", owner_help)
        self.assertIn("/hello", owner_help)

        # Owner can call /ops; guest & owner-in-group are blocked and don't see /ops in /help
        h_ops, r_ops, _ = commands.handle_builtin_command(ctx_owner, "/ops")
        self.assertTrue(h_ops)
        self.assertEqual(r_ops, "OPS_OK:ou_owner_111111")

        for ctx in (ctx_guest, ctx_group):
            h_bad, r_bad, _ = commands.handle_builtin_command(ctx, "/ops")
            self.assertTrue(h_bad)
            self.assertIn("未知指令", r_bad)
            _, h_txt, _ = commands.handle_builtin_command(ctx, "/help")
            self.assertNotIn("/ops", h_txt)
            self.assertIn("/hello", h_txt)

            # Public scope='all' plugin works for guests & groups and reads plugins.config
            h_pub, r_pub, _ = commands.handle_builtin_command(ctx, "/hello")
            self.assertTrue(h_pub)
            self.assertTrue(r_pub.startswith("Hola "))

        # Group direct command discovery includes scope='all' /hello but NOT scope='owner' /ops
        empty_msg = types.SimpleNamespace(mentions=[])
        direct = plugin_manager.get_group_direct_commands()
        self.assertTrue(feishu_io.is_group_message_for_bot(empty_msg, "/hello", [], extra_group_cmds=direct))
        self.assertFalse(feishu_io.is_group_message_for_bot(empty_msg, "/ops", [], extra_group_cmds=direct))

        # Lock-free plugin command runs even while session lock is held
        lock = state.get_session_lock(ctx_guest.session_key)
        replies: list[str] = []
        with lock, mock.patch.object(feishu_io, "send_reply", side_effect=lambda *a, **kw: replies.append(a[2])):
            app.process_message(ctx_guest, "om_lf_plugin", "/hello")
        self.assertEqual(len(replies), 1)
        self.assertTrue(replies[0].startswith("Hola "))

    def test_plugin_middleware_hooks_scope_isolation_and_error_resilience(self) -> None:
        class OwnerHookPlugin(GravBoxPlugin):
            name = "owner_hook"
            scope = "owner"

            def on_before_prompt(self, ctx, prompt, api):
                return f"[OWNER_TAG] {prompt}"

            def on_after_reply(self, ctx, reply, api):
                return f"{reply} [OWNER_FOOTER]"

        class PublicHookPlugin(GravBoxPlugin):
            name = "public_hook"
            scope = "all"

            def on_before_prompt(self, ctx, prompt, api):
                return f"[PUB] {prompt}"

            def on_after_reply(self, ctx, reply, api):
                return f"{reply} [PUB_END]"

        class BrokenHookPlugin(GravBoxPlugin):
            name = "broken_hook"
            scope = "all"

            def on_before_prompt(self, ctx, prompt, api):
                raise RuntimeError("boom before")

            def on_after_reply(self, ctx, reply, api):
                raise RuntimeError("boom after")

        api = commands.build_plugin_api()
        plugin_manager.load_all(api=api, force=True)
        plugin_manager.register_plugin(OwnerHookPlugin(), api=api)
        plugin_manager.register_plugin(PublicHookPlugin(), api=api)
        plugin_manager.register_plugin(BrokenHookPlugin(), api=api)

        _, ctx_owner = workspace.build_request_context("oc_owner_p2p", "p2p", "ou_owner_111111")
        _, ctx_guest = workspace.build_request_context("oc_p2p_a", "p2p", "ou_alice_aaaaaa")
        assert ctx_owner and ctx_guest

        seen_prompts: list[str] = []
        sent_replies: list[str] = []

        def fake_run_agent(prompt, conv_id, req_ctx):
            seen_prompts.append(prompt)
            return True, "RAW_REPLY", "conv_1"

        with mock.patch.object(app, "run_agent", side_effect=fake_run_agent), mock.patch.object(
            feishu_io, "send_reply", side_effect=lambda *a, **kw: sent_replies.append(a[2])
        ):
            app._process_message_locked(ctx_owner, "om_o", "hello")
            app._process_message_locked(ctx_guest, "om_g", "hello")

        # Owner gets both owner_hook and public_hook; broken_hook fails safely
        self.assertEqual(seen_prompts[0], "[PUB] [OWNER_TAG] hello")
        self.assertEqual(sent_replies[0], "RAW_REPLY [OWNER_FOOTER] [PUB_END]")

        # Guest MUST NOT run owner_hook, only public_hook
        self.assertEqual(seen_prompts[1], "[PUB] hello")
        self.assertNotIn("OWNER_TAG", seen_prompts[1])
        self.assertEqual(sent_replies[1], "RAW_REPLY [PUB_END]")
        self.assertNotIn("OWNER_FOOTER", sent_replies[1])

    def test_backend_registry_registration_switching_and_sandbox_wrapping(self) -> None:
        self.assertIn("agy", backends.list_backends())
        self.assertEqual(backends.get_backend().name, "agy")

        dummy = DummyCodexBackend()
        backends.register_backend(dummy)
        self.assertIn("codex-test", backends.list_backends())

        state.cfg["backend"] = "codex-test"
        active = backends.get_backend()
        self.assertIs(active, dummy)
        self.assertEqual(active.list_models(), [("gpt-5-codex", "GPT-5 Codex")])

        # Guest command inherits the exact same fail-closed systemd-run sandbox automatically!
        _, ctx_a = workspace.build_request_context("oc_p2p_a", "p2p", "ou_alice_aaaaaa")
        assert ctx_a is not None
        cmd = active.build_guest_cmd("write tests", None, ctx_a.workspace_dir, unit_name="feishu-codex-test")
        self.assertIn("--unit=feishu-codex-test", cmd)
        self.assertIn("ProtectSystem=strict", " ".join(cmd))
        self.assertIn(f"BindPaths={ctx_a.workspace_dir.resolve()}", cmd)
        self.assertIn("/usr/local/bin/codex", cmd)

        # Unknown backend raises clear KeyError
        state.cfg["backend"] = "nonexistent-cli"
        with self.assertRaises(KeyError):
            backends.get_backend()

    def test_dataclass_plugin_and_shipped_sysinfo_example_load_cleanly(self) -> None:
        # Plugin using `from __future__ import annotations` + `@dataclass` requires sys.modules registration
        (self.plugins_dir / "dc_plugin.py").write_text(
            "from __future__ import annotations\n"
            "from dataclasses import dataclass\n"
            "from gravbox.plugins import GravBoxPlugin\n"
            "@dataclass\n"
            "class Item:\n"
            "    label: str\n"
            "class DcPlugin(GravBoxPlugin):\n"
            "    name = 'dc_plugin'\n"
            "    scope = 'all'\n"
            "    commands = {'/dc'}\n"
            "    def handle_command(self, ctx, cmd, parts, raw_text, api):\n"
            "        if cmd == '/dc':\n"
            "            return True, Item(label='ok').label, 'DC'\n"
            "        return False, '', None\n"
            "PLUGIN = DcPlugin()\n",
            encoding="utf-8",
        )
        # Copy the real shipped sysinfo.example.py into plugins/sysinfo.py
        example_src = (REPO_ROOT / "plugins" / "sysinfo.example.py").read_text(encoding="utf-8")
        (self.plugins_dir / "sysinfo.py").write_text(example_src, encoding="utf-8")

        _, ctx_owner = workspace.build_request_context("oc_owner_p2p", "p2p", "ou_owner_111111")
        _, ctx_guest = workspace.build_request_context("oc_p2p_a", "p2p", "ou_alice_aaaaaa")
        assert ctx_owner and ctx_guest

        h_dc, r_dc, _ = commands.handle_builtin_command(ctx_guest, "/dc")
        self.assertTrue(h_dc)
        self.assertEqual(r_dc, "ok")

        h_ping, r_ping, _ = commands.handle_builtin_command(ctx_owner, "/ping")
        self.assertTrue(h_ping)
        self.assertIn("pong", r_ping)

        h_sys, r_sys, _ = commands.handle_builtin_command(ctx_owner, "/sysinfo")
        self.assertTrue(h_sys)
        self.assertIn("Python", r_sys)

        # Guest cannot call owner-scoped /sysinfo
        h_g, r_g, _ = commands.handle_builtin_command(ctx_guest, "/sysinfo")
        self.assertTrue(h_g)
        self.assertIn("未知指令", r_g)

    def test_lock_free_plugin_fallthrough_preserves_read_reaction_until_agent_done(self) -> None:
        class FallthroughPlugin(GravBoxPlugin):
            name = "fallthrough"
            scope = "all"
            commands = {"/maybe"}
            lock_free_commands = {"/maybe"}

            def handle_command(self, ctx, cmd, parts, raw_text, api):
                return False, "", None

        api = commands.build_plugin_api()
        plugin_manager.load_all(api=api, force=True)
        plugin_manager.register_plugin(FallthroughPlugin(), api=api)

        _, ctx_owner = workspace.build_request_context("oc_owner_p2p", "p2p", "ou_owner_111111")
        _, ctx_guest = workspace.build_request_context("oc_p2p_a", "p2p", "ou_alice_aaaaaa")
        assert ctx_owner and ctx_guest

        events: list[str] = []

        def fake_delete(msg_id, rid):
            events.append(f"del:{rid}")

        def fake_add(msg_id, emoji, fallbacks=()):
            events.append(f"add:{emoji}")
            return "rx_done"

        def fake_run_agent(prompt, conv_id, req_ctx):
            events.append("agent_run")
            return True, "agent handled it", "conv_ft"

        with mock.patch.object(feishu_io, "delete_reaction", side_effect=fake_delete), mock.patch.object(
            feishu_io, "add_reaction", side_effect=fake_add
        ), mock.patch.object(app, "run_agent", side_effect=fake_run_agent), mock.patch.object(
            feishu_io, "send_reply"
        ):
            # Owner unhandled slash command falls through to LLM; Typing MUST NOT be deleted early!
            app.process_message(ctx_owner, "om_ft_1", "/maybe ask llm", read_reaction_id="rx_typing")
            self.assertEqual(events, ["agent_run", "del:rx_typing", "add:DONE"])

            # Guest unhandled slash command is still fail-closed intercepted as "未知指令" without calling LLM
            events.clear()
            app.process_message(ctx_guest, "om_ft_2", "/maybe ask llm", read_reaction_id="rx_typing2")
            self.assertEqual(events, ["del:rx_typing2", "add:DONE"])

    def test_agy_backend_run_interactive_and_background_subagent_end_to_end(self) -> None:
        _, ctx_owner = workspace.build_request_context("oc_owner_p2p", "p2p", "ou_owner_111111")
        _, ctx_guest = workspace.build_request_context("oc_p2p_a", "p2p", "ou_alice_aaaaaa")
        assert ctx_owner and ctx_guest

        agy = backends.get_backend("agy")
        fake_stdout = json.dumps({"status": "SUCCESS", "response": "hello from agy", "conversation_id": "cid_999"})
        fake_proc_res = types.SimpleNamespace(returncode=0, stdout=fake_stdout, stderr="")

        with mock.patch("subprocess.run", return_value=fake_proc_res) as m_run:
            ok, reply, cid = agy.run_interactive("ping", None, ctx_owner, model="gemini-2.5-pro")
            self.assertTrue(ok)
            self.assertEqual(reply, "hello from agy")
            self.assertEqual(cid, "cid_999")
            called_cmd = m_run.call_args[0][0]
            self.assertIn("--model", called_cmd)
            self.assertIn("gemini-2.5-pro", called_cmd)

        # Guest sandbox path
        with mock.patch.object(agy, "check_sandbox_ready", return_value=(True, "")), mock.patch(
            "subprocess.run", return_value=fake_proc_res
        ) as m_run_g:
            ok_g, reply_g, cid_g = agy.run_interactive("ping guest", "cid_1", ctx_guest, model="gemini-2.5-flash")
            self.assertTrue(ok_g)
            self.assertEqual(reply_g, "hello from agy")
            self.assertEqual(cid_g, "cid_999")
            called_g = m_run_g.call_args[0][0]
            self.assertEqual(called_g[0], state.SYSTEMD_RUN_BIN)
            self.assertIn("--disable-slash-commands", called_g)

        # Background subagent end-to-end execution
        from gravbox import subagents

        sent_bg: list[tuple[str, str]] = []

        class FakePopen:
            def __init__(self, *a, **kw):
                self.returncode = 0
                self.pid = 99999

            def communicate(self, timeout=None):
                return fake_stdout, ""

            def poll(self):
                return 0

        task = state.BackgroundTask(
            task_id="abc123",
            session_key=ctx_owner.session_key,
            chat_id=ctx_owner.chat_id,
            chat_type="p2p",
            sender_open_id=ctx_owner.sender_open_id,
            sender_label="Owner",
            reply_to_msg_id="om_bg_1",
            is_owner_p2p=True,
            prompt="build demo",
            summary="build demo",
            model="gemini-2.5-pro",
            status="queued",
            created_at=1.0,
        )
        with mock.patch("subprocess.Popen", FakePopen), mock.patch.object(
            feishu_io, "send_reply", side_effect=lambda cid, mid, text, **kw: sent_bg.append((kw.get("title", ""), text))
        ):
            subagents._run_background_subagent(task, ctx_owner)

        self.assertEqual(task.status, "done")
        self.assertEqual(len(sent_bg), 1)
        self.assertIn("#abc123", sent_bg[0][0])
        self.assertIn("hello from agy", sent_bg[0][1])

    def test_opencode_backend_cmd_jsonl_parsing_errors_models_and_agents_md(self) -> None:
        self.assertIn("opencode", backends.list_backends())
        oc = backends.get_backend("opencode")
        self.assertEqual(oc.name, "opencode")

        _, ctx_a = workspace.build_request_context("oc_p2p_a", "p2p", "ou_alice_aaaaaa")
        assert ctx_a is not None
        # Both GEMINI.md and AGENTS.md should be seeded for guest/group workspaces
        self.assertTrue((ctx_a.workspace_dir / "GEMINI.md").is_file())
        self.assertTrue((ctx_a.workspace_dir / "AGENTS.md").is_file())

        owner_cmd = oc.build_owner_cmd("--not-a-flag", "ses_123", "opencode/deepseek-v4.1-flash-free", 600)
        self.assertIn("--standalone", owner_cmd)
        self.assertIn("run", owner_cmd)
        self.assertIn("--format", owner_cmd)
        self.assertIn("json", owner_cmd)
        self.assertIn("--auto", owner_cmd)
        self.assertIn("--session", owner_cmd)
        self.assertIn("ses_123", owner_cmd)
        self.assertEqual(owner_cmd[-2:], ["--", "--not-a-flag"])

        guest_cmd = oc.build_guest_cmd("hi", None, ctx_a.workspace_dir, unit_name="feishu-oc-test", model_override="opencode/big-pickle")
        self.assertIn("--unit=feishu-oc-test", guest_cmd)
        self.assertIn("ProtectSystem=strict", " ".join(guest_cmd))
        self.assertIn("--standalone", guest_cmd)
        self.assertIn("opencode/big-pickle", guest_cmd)

        # Multi-step JSONL parsing with incremental part ID update
        jsonl_ok = "\n".join([
            json.dumps({"type": "step_start", "sessionID": "ses_abc", "part": {"type": "step-start"}}),
            json.dumps({"type": "text", "sessionID": "ses_abc", "part": {"id": "p1", "type": "text", "text": "Part 1"}}),
            json.dumps({"type": "text", "sessionID": "ses_abc", "part": {"id": "p1", "type": "text", "text": "Part 1 final"}}),
            json.dumps({"type": "text", "sessionID": "ses_abc", "part": {"id": "p2", "type": "text", "text": "Part 2"}}),
            json.dumps({"type": "step_finish", "sessionID": "ses_abc", "part": {"type": "step-finish", "reason": "stop"}}),
        ])
        ok, reply, cid = oc.parse_output(0, jsonl_ok, "", None, is_owner_p2p=False)
        self.assertTrue(ok)
        self.assertEqual(cid, "ses_abc")
        self.assertEqual(reply, "Part 1 final\n\nPart 2")

        # Free-limit error handling (guest sanitized vs owner detailed)
        jsonl_limit = json.dumps({
            "type": "error",
            "sessionID": "ses_abc",
            "error": {"type": "provider.free-limit", "message": "Free usage limit reached."},
        })
        ok_g, reply_g, _ = oc.parse_output(1, jsonl_limit, "", None, is_owner_p2p=False)
        self.assertFalse(ok_g)
        self.assertIn("限流", reply_g)
        self.assertNotIn("opencode auth login", reply_g)

        ok_o, reply_o, _ = oc.parse_output(1, jsonl_limit, "", None, is_owner_p2p=True)
        self.assertFalse(ok_o)
        self.assertIn("opencode auth login", reply_o)

        # Models list parsing
        fake_models_out = "opencode/big-pickle\nopencode/deepseek-v4.1-flash-free\n"
        with mock.patch("os.path.isfile", return_value=True), mock.patch(
            "subprocess.run",
            return_value=types.SimpleNamespace(returncode=0, stdout=fake_models_out, stderr=""),
        ):
            m_list = oc.list_models()
            self.assertEqual(
                m_list,
                [
                    ("opencode/big-pickle", "big-pickle"),
                    ("opencode/deepseek-v4.1-flash-free", "deepseek-v4.1-flash-free"),
                ],
            )

    def test_backend_specific_subagent_prompts_and_workspace_templates(self) -> None:
        from gravbox import subagents

        _, ctx_g = workspace.build_request_context("oc_sub_g", "group", "ou_alice_aaaaaa")
        assert ctx_g is not None
        task = state.BackgroundTask(
            task_id="t99999",
            session_key=ctx_g.session_key,
            chat_id=ctx_g.chat_id,
            chat_type="group",
            sender_open_id="ou_alice_aaaaaa",
            sender_label="Alice",
            reply_to_msg_id="om_1",
            is_owner_p2p=False,
            prompt="build full report",
            summary="build full report",
            model="",
        )

        # Each backend gets accurate native inner-subagent guidance without leaking agy-only names
        p_agy = subagents._build_subagent_prompt(task, ctx_g, backends.get_backend("agy"))
        self.assertIn("invoke_subagent", p_agy)

        p_oc = subagents._build_subagent_prompt(task, ctx_g, backends.get_backend("opencode"))
        self.assertIn("`task`", p_oc)
        self.assertNotIn("invoke_subagent", p_oc)

        p_cl = subagents._build_subagent_prompt(task, ctx_g, backends.get_backend("claude"))
        self.assertIn("`Agent` / `Task`", p_cl)
        self.assertNotIn("invoke_subagent", p_cl)

        for other in ("codex", "dsh", "zcode"):
            p_other = subagents._build_subagent_prompt(task, ctx_g, backends.get_backend(other))
            self.assertNotIn("invoke_subagent", p_other)
            self.assertIn("build full report", p_other)

        # Workspace templates match each CLI file convention
        gemini_md = (ctx_g.workspace_dir / "GEMINI.md").read_text(encoding="utf-8")
        claude_md = (ctx_g.workspace_dir / "CLAUDE.md").read_text(encoding="utf-8")
        agents_md = (ctx_g.workspace_dir / "AGENTS.md").read_text(encoding="utf-8")
        self.assertIn("invoke_subagent", gemini_md)
        self.assertIn("`Agent` / `Task`", claude_md)
        self.assertNotIn("invoke_subagent", claude_md)
        self.assertIn("`task`", agents_md)
        self.assertNotIn("invoke_subagent", agents_md)

    def test_zcode_backend_cmd_json_parsing_errors_and_sandbox(self) -> None:
        self.assertIn("zcode", backends.list_backends())
        zc = backends.get_backend("zcode")
        self.assertEqual(zc.name, "zcode")

        _, ctx_a = workspace.build_request_context("oc_p2p_zc", "p2p", "ou_alice_aaaaaa")
        assert ctx_a is not None

        owner_cmd = zc.build_owner_cmd("inspect repo", "sess_123", "glm-5.4", 600)
        self.assertIn("--prompt", owner_cmd)
        self.assertIn("inspect repo", owner_cmd)
        self.assertIn("--mode", owner_cmd)
        self.assertIn("yolo", owner_cmd)
        self.assertIn("--disallowed-tools", owner_cmd)
        self.assertIn("--json", owner_cmd)
        self.assertIn("--no-color", owner_cmd)
        self.assertIn("--resume", owner_cmd)
        self.assertIn("sess_123", owner_cmd)
        # Real zcode v0.18+ does NOT accept --model on argv (uses ZCODE_PERSONAL_PROVIDER_CONFIG_FILE)
        self.assertNotIn("--model", owner_cmd)

        guest_cmd = zc.build_guest_cmd("hi zcode", None, ctx_a.workspace_dir, unit_name="feishu-zc-test", model_override="glm-5.3")
        self.assertIn("--unit=feishu-zc-test", guest_cmd)
        self.assertIn("ProtectSystem=strict", " ".join(guest_cmd))
        self.assertIn("Environment=ZCODE_DATA_BASE_DIR=", " ".join(guest_cmd))
        self.assertIn("--json", guest_cmd)

        # Multi-line pretty JSON preceded by ZCode diagnostic line
        envelope = (
            "ZCode Built-in stale revision=52 source=CDN\n"
            + json.dumps(
                {
                    "sessionId": "sess_abc999",
                    "response": "Found 12 TODO comments.",
                    "usage": {"totalTokens": 1200},
                },
                indent=2,
            )
        )
        ok, reply, cid = zc.parse_output(0, envelope, "", None, is_owner_p2p=False)
        self.assertTrue(ok)
        self.assertEqual(cid, "sess_abc999")
        self.assertEqual(reply, "Found 12 TODO comments.")

        # Auth error sanitized for guest, detailed for owner
        err_env = json.dumps({"sessionId": "sess_abc999", "error": {"message": "401 unauthorized invalid api key"}})
        ok_g, rep_g, _ = zc.parse_output(1, err_env, "", None, is_owner_p2p=False)
        self.assertFalse(ok_g)
        self.assertIn("ZCode 账号授权", rep_g)
        self.assertNotIn("401", rep_g)

        ok_o, rep_o, _ = zc.parse_output(1, err_env, "", None, is_owner_p2p=True)
        self.assertFalse(ok_o)
        self.assertIn("401", rep_o)

        self.assertTrue(zc.is_invalid_conversation_error("Session not found: sess_old"))

    def test_shared_plugins_dir_with_per_bot_disabled_filter(self) -> None:
        shared_dir = Path(self.tmp.name) / "shared_plugins"
        shared_dir.mkdir(parents=True, exist_ok=True)
        (shared_dir / "shared_ok.py").write_text(
            "from gravbox.plugins import GravBoxPlugin\n"
            "class SharedOk(GravBoxPlugin):\n"
            "    name = 'shared_ok'\n"
            "    scope = 'owner'\n"
            "    commands = {'/sharedok'}\n"
            "PLUGIN = SharedOk()\n",
            encoding="utf-8",
        )
        (shared_dir / "disabled_demo.py").write_text(
            "from gravbox.plugins import GravBoxPlugin\n"
            "class DisabledDemo(GravBoxPlugin):\n"
            "    name = 'disabled_demo'\n"
            "    scope = 'owner'\n"
            "    commands = {'/nope'}\n"
            "PLUGIN = DisabledDemo()\n",
            encoding="utf-8",
        )
        with mock.patch.dict(os.environ, {"GRAVBOX_SHARED_PLUGINS_DIR": str(shared_dir)}):
            plugin_manager.load_all(force=True)
            names = {p["name"]: p["source"] for p in plugin_manager.list_plugins()}
        self.assertIn("shared_ok", names)
        self.assertEqual(names["shared_ok"], "shared:plugins/shared_ok.py")
        self.assertNotIn("disabled_demo", names)


if __name__ == "__main__":
    unittest.main(verbosity=2)
