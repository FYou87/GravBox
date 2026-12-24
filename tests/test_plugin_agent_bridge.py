import contextlib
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


def _ensure_lark_stub_if_missing() -> None:
    """Allow running unit tests on dev hosts without lark-oapi installed while using real SDK when present."""
    try:
        import lark_oapi  # noqa: F401
        return
    except ModuleNotFoundError:
        pass

    lark_mod = types.ModuleType("lark_oapi")
    lark_mod.JSON = types.SimpleNamespace(marshal=lambda x: json.dumps(x))
    lark_mod.LogLevel = types.SimpleNamespace(WARNING="WARNING", INFO="INFO")

    class _DummyBuilder:
        def __getattr__(self, _name):
            return lambda *a, **kw: self

        def build(self):
            return self

    class _DummyReq:
        @classmethod
        def builder(cls):
            return _DummyBuilder()

    lark_mod.Client = _DummyReq
    lark_mod.EventDispatcherHandler = _DummyReq
    lark_mod.ws = types.SimpleNamespace(Client=lambda *a, **kw: types.SimpleNamespace(start=lambda: None))

    api_mod = types.ModuleType("lark_oapi.api")
    contact_mod = types.ModuleType("lark_oapi.api.contact")
    contact_v3 = types.ModuleType("lark_oapi.api.contact.v3")
    contact_v3.GetUserRequest = _DummyReq

    im_mod = types.ModuleType("lark_oapi.api.im")
    im_v1 = types.ModuleType("lark_oapi.api.im.v1")
    for cls_name in (
        "CreateChatMembersRequest",
        "CreateChatMembersRequestBody",
        "CreateFileRequest",
        "CreateFileRequestBody",
        "CreateImageRequest",
        "CreateImageRequestBody",
        "CreateMessageRequest",
        "CreateMessageRequestBody",
        "CreateMessageReactionRequest",
        "CreateMessageReactionRequestBody",
        "DeleteMessageReactionRequest",
        "Emoji",
        "GetChatMembersRequest",
        "GetChatRequest",
        "GetMessageRequest",
        "GetMessageResourceRequest",
        "ListChatRequest",
        "ListMessageRequest",
        "P2ImMessageReceiveV1",
        "ReplyMessageRequest",
        "ReplyMessageRequestBody",
    ):
        setattr(im_v1, cls_name, _DummyReq)

    sys.modules["lark_oapi"] = lark_mod
    sys.modules["lark_oapi.api"] = api_mod
    sys.modules["lark_oapi.api.contact"] = contact_mod
    sys.modules["lark_oapi.api.contact.v3"] = contact_v3
    sys.modules["lark_oapi.api.im"] = im_mod
    sys.modules["lark_oapi.api.im.v1"] = im_v1


_ensure_lark_stub_if_missing()

from gravbox import app, backends, commands, feishu_io, models, plugin_ctl, state, workspace  # noqa: E402
from gravbox.plugins import GravBoxPlugin, plugin_manager  # noqa: E402


class PluginAgentBridgeTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="gravbox_bridge_ut_")
        root = Path(self.tmp.name)
        self.base_dir = root / "base"
        self.spaces_dir = root / "spaces"
        self.plugins_dir = self.base_dir / "plugins"
        self.plugins_dir.mkdir(parents=True)
        (self.base_dir / "media" / "inbox").mkdir(parents=True)
        (self.base_dir / "config.json").write_text(
            json.dumps(
                {
                    "app_id": "cli_test_bridge_id",
                    "app_secret": "TOP_SECRET_NEVER_PRINT_998877",
                    "backend": "agy",
                    "owner_open_ids": ["ou_owner_111111"],
                    "plugins": {
                        "agent_discovery": True,
                        "disabled": [],
                        "config": {
                            "public_echo": {"tag": "PUB_OK"},
                        },
                    },
                }
            ),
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
        state.STATIC_INACCESSIBLE_PATHS = ("/root", str(self.base_dir), "/etc/systemd/system")
        state.cfg = state.load_config()
        state.bot_open_id = "ou_bot_000000"
        state.bot_name = "GravBoxBot"
        state.contact_api_disabled = True
        state.chat_api_disabled = True
        state.chat_history_api_disabled = True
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
        app._android_gateway = None
        for p in self._posix_patches:
            p.stop()
        for k, v in self.orig_attrs.items():
            setattr(state, k, v)
        self.tmp.cleanup()

    def _build_contexts(self):
        _, ctx_owner = workspace.build_request_context("oc_owner_p2p", "p2p", "ou_owner_111111")
        _, ctx_guest = workspace.build_request_context("oc_guest_p2p", "p2p", "ou_guest_aaaaaa")
        _, ctx_owner_grp = workspace.build_request_context("oc_grp_111111", "group", "ou_owner_111111")
        _, ctx_guest_grp = workspace.build_request_context("oc_grp_111111", "group", "ou_guest_aaaaaa")
        assert ctx_owner and ctx_guest and ctx_owner_grp and ctx_guest_grp
        return ctx_owner, ctx_guest, ctx_owner_grp, ctx_guest_grp

    def test_build_agent_plugins_context_strict_rbac_and_toggle(self) -> None:
        class OwnerSecretPlugin(GravBoxPlugin):
            name = "vault_ops"
            version = "1.0.0"
            description = "Owner host diagnostics"
            scope = "owner"
            commands = {"/vault"}
            agent_instructions = "Run `/vault check` or `python3 tools/vault_ctl.py` for host status."

        class PublicCalcPlugin(GravBoxPlugin):
            name = "public_calc"
            version = "1.0.0"
            description = "Public calculator"
            scope = "all"
            commands = {"/calc"}
            agent_instructions = "Invoke `/calc <expr>` when user asks for quick math."

        class HookOnlyPlugin(GravBoxPlugin):
            name = "silent_hook"
            scope = "all"

        api = commands.build_plugin_api()
        plugin_manager.load_all(api=api, force=True)
        plugin_manager.register_plugin(OwnerSecretPlugin(), api=api)
        plugin_manager.register_plugin(PublicCalcPlugin(), api=api)
        plugin_manager.register_plugin(HookOnlyPlugin(), api=api)

        ctx_owner, ctx_guest, ctx_owner_grp, ctx_guest_grp = self._build_contexts()

        # Owner p2p sees BOTH owner and public plugins plus plugin_ctl CLI hint, not silent_hook
        owner_block = plugin_manager.build_agent_plugins_context(ctx_owner)
        self.assertIn("[当前权限可用的已加载插件能力]", owner_block)
        self.assertIn("[/当前权限可用的已加载插件能力]", owner_block)
        self.assertIn("vault_ops", owner_block)
        self.assertIn("/vault", owner_block)
        self.assertIn("vault_ctl.py", owner_block)
        self.assertIn("public_calc", owner_block)
        self.assertIn("/calc", owner_block)
        self.assertIn("[[PLUGIN:", owner_block)
        self.assertIn("gravbox.plugin_ctl", owner_block)
        self.assertNotIn("silent_hook", owner_block)

        # Guest p2p, Owner-in-Group, and Guest-in-Group MUST NEVER see owner plugin or plugin_ctl!
        for non_owner_ctx in (ctx_guest, ctx_owner_grp, ctx_guest_grp):
            blk = plugin_manager.build_agent_plugins_context(non_owner_ctx)
            self.assertIn("[当前权限可用的已加载插件能力]", blk)
            self.assertIn("public_calc", blk)
            self.assertIn("/calc", blk)
            self.assertIn("[[PLUGIN:", blk)
            for forbidden in ("vault_ops", "/vault", "vault_ctl.py", "gravbox.plugin_ctl"):
                self.assertNotIn(forbidden, blk)

        # Disabling `plugins.agent_discovery` suppresses context injection completely
        state.cfg["plugins"]["agent_discovery"] = False
        self.assertEqual(plugin_manager.build_agent_plugins_context(ctx_owner), "")
        self.assertEqual(plugin_manager.build_agent_plugins_context(ctx_guest), "")

        # When only an owner plugin exists and discovery is on, non-owner contexts get empty ""
        state.cfg["plugins"]["agent_discovery"] = True
        plugin_manager.reset()
        plugin_manager.load_all(api=api, force=True)
        plugin_manager.register_plugin(OwnerSecretPlugin(), api=api)
        self.assertNotEqual(plugin_manager.build_agent_plugins_context(ctx_owner), "")
        self.assertEqual(plugin_manager.build_agent_plugins_context(ctx_guest), "")
        self.assertEqual(plugin_manager.build_agent_plugins_context(ctx_owner_grp), "")

    def test_on_before_agent_run_block_model_override_rbac_and_resilience(self) -> None:
        class GuardBlockPlugin(GravBoxPlugin):
            name = "guard_block"
            scope = "all"

            def on_before_agent_run(self, ctx, prompt, model, api):
                if "FORBIDDEN_PHRASE" in prompt:
                    return {"block": True, "reply": "Blocked by policy plugin.", "title": "Policy Guard"}
                return None

        class OwnerModelRouterPlugin(GravBoxPlugin):
            name = "owner_router"
            scope = "owner"

            def on_before_agent_run(self, ctx, prompt, model, api):
                if "USE_FAST" in prompt:
                    return {"model": "gemini-2.5-flash", "prompt": f"[ROUTED] {prompt}"}
                return None

        class BrokenPreRunPlugin(GravBoxPlugin):
            name = "broken_prerun"
            scope = "all"

            def on_before_agent_run(self, ctx, prompt, model, api):
                raise RuntimeError("pre-run explosion")

        api = commands.build_plugin_api()
        plugin_manager.load_all(api=api, force=True)
        plugin_manager.register_plugin(BrokenPreRunPlugin(), api=api)
        plugin_manager.register_plugin(GuardBlockPlugin(), api=api)
        plugin_manager.register_plugin(OwnerModelRouterPlugin(), api=api)

        ctx_owner, ctx_guest, ctx_owner_grp, _ = self._build_contexts()

        # 1. Blocked turn sends plugin reply and NEVER invokes run_agent
        sent_cards: list[tuple[str, str | None]] = []
        with mock.patch.object(
            app, "run_agent", side_effect=AssertionError("run_agent MUST NOT be called when blocked!")
        ), mock.patch.object(
            feishu_io,
            "send_reply",
            side_effect=lambda cid, mid, text, **kw: sent_cards.append((text, kw.get("title"))),
        ):
            ok_blk = app._process_message_locked(ctx_guest, "om_blk_1", "please do FORBIDDEN_PHRASE now")
        self.assertTrue(ok_blk)
        self.assertEqual(sent_cards, [("Blocked by policy plugin.", "Policy Guard")])

        # 2. Owner model + prompt override passes model_override to run_agent
        agent_calls: list[dict] = []

        def fake_run_agent(prompt, conv_id, req_ctx, model_override=None):
            agent_calls.append({"prompt": prompt, "model_override": model_override, "owner": req_ctx.is_owner_p2p})
            return True, "Done", "cid_ov"

        with mock.patch.object(app, "run_agent", side_effect=fake_run_agent), mock.patch.object(
            feishu_io, "send_reply"
        ):
            app._process_message_locked(ctx_owner, "om_ov_1", "USE_FAST summarize")
            # Guest and Owner-in-Group MUST NOT trigger owner_router!
            app._process_message_locked(ctx_guest, "om_ov_2", "USE_FAST summarize")
            app._process_message_locked(ctx_owner_grp, "om_ov_3", "USE_FAST summarize")

        self.assertEqual(len(agent_calls), 3)
        self.assertEqual(agent_calls[0]["model_override"], "gemini-2.5-flash")
        self.assertTrue(agent_calls[0]["prompt"].startswith("[ROUTED] "))

        self.assertIsNone(agent_calls[1]["model_override"])
        self.assertNotIn("[ROUTED]", agent_calls[1]["prompt"])

        self.assertIsNone(agent_calls[2]["model_override"])
        self.assertNotIn("[ROUTED]", agent_calls[2]["prompt"])

    def test_extract_plugin_invocations_and_end_to_end_rbac_and_media_order(self) -> None:
        # 1. Pure extraction: skips fenced blocks, tilde fences, inline backticks, placeholders; caps at 2
        sample = (
            "说明例子：`[[PLUGIN:/ignored_inline]]`\n"
            "```markdown\n"
            "[[PLUGIN:/ignored_fence]]\n"
            "```\n"
            "~~~text\n"
            "[[PLUGIN:/ignored_tilde]]\n"
            "~~~\n"
            "模板：[[PLUGIN:...]] 和 [[PLUGIN:/指令 参数]]\n"
            "开始执行！\n"
            "[[PLUGIN:/first arg1 arg2]]\n"
            "[[PLUGIN:/second]]\n"
            "[[PLUGIN:/third_over_cap]]"
        )
        cleaned, cmds = app.extract_plugin_invocations(sample)
        self.assertEqual(cmds, ["/first arg1 arg2", "/second"])
        self.assertIn("`[[PLUGIN:/ignored_inline]]`", cleaned)
        self.assertIn("[[PLUGIN:/ignored_fence]]", cleaned)
        self.assertIn("[[PLUGIN:/ignored_tilde]]", cleaned)
        self.assertNotIn("[[PLUGIN:/first", cleaned)
        self.assertNotIn("[[PLUGIN:/second]]", cleaned)
        self.assertNotIn("[[PLUGIN:/third_over_cap]]", cleaned)

        # 2. End-to-end execution + strict RBAC + ordering BEFORE on_after_reply & media extraction
        owner_invocations: list[str] = []
        after_reply_seen: list[str] = []

        class OwnerSnapPlugin(GravBoxPlugin):
            name = "owner_snap"
            scope = "owner"
            commands = {"/snap"}

            def handle_command(self, ctx, cmd, parts, raw_text, api):
                owner_invocations.append(raw_text)
                return True, "Shot ok\n[[IMAGE:/tmp/demo_shot.png]]", "Snap"

        class PublicEchoPlugin(GravBoxPlugin):
            name = "public_echo"
            scope = "all"
            commands = {"/echo"}

            def handle_command(self, ctx, cmd, parts, raw_text, api):
                tag = api.get_plugin_config(self.name).get("tag", "ECHO")
                arg = " ".join(parts[1:]) if len(parts) > 1 else ""
                return True, f"{tag}:{arg}", "Echo"

            def on_after_reply(self, ctx, reply, api):
                after_reply_seen.append(reply)
                return f"{reply}\n[AFTER_OK]"

        api = commands.build_plugin_api()
        plugin_manager.load_all(api=api, force=True)
        plugin_manager.register_plugin(OwnerSnapPlugin(), api=api)
        plugin_manager.register_plugin(PublicEchoPlugin(), api=api)

        ctx_owner, ctx_guest, ctx_owner_grp, _ = self._build_contexts()

        # Reserved core commands MUST be rejected even for Owner p2p
        for reserved in ("/status", "/block aaaaaa", "/new", "/help", "/plugins"):
            h_res, r_res, _ = plugin_manager.invoke_plugin_command_for_agent(ctx_owner, reserved, api)
            self.assertFalse(h_res)
            self.assertEqual(r_res, "")

        # Owner invokes both /snap (returns [[IMAGE:...]]) and /echo in one reply
        sent_owner: list[str] = []
        with mock.patch.object(
            app,
            "run_agent",
            return_value=(True, "正在处理：\n[[PLUGIN:/snap grid]]\n[[PLUGIN:/echo hi]]", "cid_p1"),
        ), mock.patch.object(
            feishu_io, "send_reply", side_effect=lambda cid, mid, text, **kw: sent_owner.append(text)
        ):
            app._process_message_locked(ctx_owner, "om_p1", "截图并回显")

        self.assertEqual(owner_invocations, ["/snap grid"])
        self.assertEqual(len(sent_owner), 1)
        # Verify plugin output (including [[IMAGE:...]]) was attached BEFORE on_after_reply!
        self.assertIn("[[IMAGE:/tmp/demo_shot.png]]", after_reply_seen[0])
        self.assertIn("PUB_OK:hi", after_reply_seen[0])
        self.assertIn("[[IMAGE:/tmp/demo_shot.png]]", sent_owner[0])
        self.assertTrue(sent_owner[0].endswith("[AFTER_OK]"))
        self.assertNotIn("[[PLUGIN:", sent_owner[0])

        # Guest & Owner-in-Group attempting [[PLUGIN:/snap]] MUST be denied with zero handler call & zero leakage!
        for non_owner_ctx in (ctx_guest, ctx_owner_grp):
            sent_non: list[str] = []
            with mock.patch.object(
                app,
                "run_agent",
                return_value=(True, "尝试执行\n[[PLUGIN:/snap]]\n[[PLUGIN:/echo safe]]", "cid_p2"),
            ), mock.patch.object(
                feishu_io, "send_reply", side_effect=lambda cid, mid, text, **kw: sent_non.append(text)
            ):
                app._process_message_locked(non_owner_ctx, "om_p2", "试试")

            # owner_invocations unchanged (still only the single owner p2p call)!
            self.assertEqual(len(owner_invocations), 1)
            self.assertIn("PUB_OK:safe", sent_non[0])
            self.assertNotIn("demo_shot.png", sent_non[0])
            self.assertNotIn("[[PLUGIN:", sent_non[0])

    def test_plugin_ctl_cli_list_run_reserved_rejection_and_no_secret_leak(self) -> None:
        # Install a real drop-in plugin + shipped sysinfo.example.py into temp base_dir/plugins
        sysinfo_src = (REPO_ROOT / "plugins" / "sysinfo.example.py").read_text(encoding="utf-8")
        (self.plugins_dir / "sysinfo.py").write_text(sysinfo_src, encoding="utf-8")
        (self.plugins_dir / "demo_cli.py").write_text(
            "from gravbox.plugins import GravBoxPlugin\n"
            "class DemoCliPlugin(GravBoxPlugin):\n"
            "    name = 'demo_cli'\n"
            "    version = '1.1.0'\n"
            "    description = 'CLI helper test plugin'\n"
            "    scope = 'owner'\n"
            "    commands = {'/demo'}\n"
            "    agent_instructions = 'Use /demo <arg> to echo arguments.'\n"
            "    def handle_command(self, ctx, cmd, parts, raw_text, api):\n"
            "        if cmd == '/demo':\n"
            "            return True, f'DEMO:{ctx.is_owner_p2p}:{\" \".join(parts[1:])}', 'Demo'\n"
            "        return False, '', None\n"
            "PLUGIN = DemoCliPlugin()\n",
            encoding="utf-8",
        )

        # 1. `list` text output
        out_buf, err_buf = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out_buf), contextlib.redirect_stderr(err_buf):
            rc = plugin_ctl.main(["list"])
        self.assertEqual(rc, 0)
        list_out = out_buf.getvalue()
        self.assertIn("demo_cli", list_out)
        self.assertIn("/demo", list_out)
        self.assertIn("Use /demo <arg>", list_out)
        self.assertIn("sysinfo", list_out)
        self.assertNotIn("TOP_SECRET_NEVER_PRINT_998877", list_out)
        self.assertNotIn("cli_test_bridge_id", list_out)

        # 2. `list --json` valid JSON & zero secrets
        out_buf, err_buf = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out_buf), contextlib.redirect_stderr(err_buf):
            rc_j = plugin_ctl.main(["list", "--json"])
        self.assertEqual(rc_j, 0)
        parsed = json.loads(out_buf.getvalue())
        names = {item["name"] for item in parsed}
        self.assertIn("demo_cli", names)
        self.assertIn("sysinfo", names)
        self.assertNotIn("TOP_SECRET_NEVER_PRINT_998877", out_buf.getvalue())

        # 3. `run /demo hello --flag` forwards args verbatim (including flags!)
        out_buf, err_buf = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out_buf), contextlib.redirect_stderr(err_buf):
            rc_r = plugin_ctl.main(["run", "/demo", "hello", "--flag"])
        self.assertEqual(rc_r, 0)
        self.assertIn("DEMO:True:hello --flag", out_buf.getvalue())

        # 4. `run /ping` runs shipped sysinfo plugin seamlessly
        out_buf, err_buf = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out_buf), contextlib.redirect_stderr(err_buf):
            rc_p = plugin_ctl.main(["run", "/ping"])
        self.assertEqual(rc_p, 0)
        self.assertIn("pong", out_buf.getvalue())

        # 5. Core reserved commands rejected cleanly
        out_buf, err_buf = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out_buf), contextlib.redirect_stderr(err_buf):
            rc_bad = plugin_ctl.main(["run", "/status"])
        self.assertNotEqual(rc_bad, 0)
        self.assertEqual(out_buf.getvalue().strip(), "")

    def test_backward_compat_status_sandbox_mode_plugins_badge_and_config_files(self) -> None:
        # 1. Existing plugin with NO agent_instructions and NO on_before_agent_run behaves identically
        class LegacyStylePlugin(GravBoxPlugin):
            name = "legacy_style"
            scope = "all"

            def on_before_prompt(self, ctx, prompt, api):
                return f"[LEGACY] {prompt}"

            def on_after_reply(self, ctx, reply, api):
                return f"{reply} [LEGACY_END]"

        class GuidedPlugin(GravBoxPlugin):
            name = "guided_plugin"
            scope = "owner"
            commands = {"/guide"}
            agent_instructions = "Helpful instructions for agent."

        api = commands.build_plugin_api()
        plugin_manager.load_all(api=api, force=True)
        plugin_manager.register_plugin(LegacyStylePlugin(), api=api)

        ctx_owner, ctx_guest, _, _ = self._build_contexts()

        # Legacy 3-arg mock of run_agent (matches all existing test suites!) MUST still work untouched
        seen_prompts: list[str] = []
        sent_replies: list[str] = []

        def legacy_three_arg_run_agent(prompt, conv_id, req_ctx):
            seen_prompts.append(prompt)
            return True, "HELLO", "cid_leg"

        with mock.patch.object(app, "run_agent", side_effect=legacy_three_arg_run_agent), mock.patch.object(
            feishu_io, "send_reply", side_effect=lambda cid, mid, text, **kw: sent_replies.append(text)
        ):
            app._process_message_locked(ctx_guest, "om_leg", "hi")

        self.assertEqual(seen_prompts[0], "[LEGACY] hi")
        self.assertEqual(sent_replies[0], "HELLO [LEGACY_END]")

        # 2. `/plugins` shows Agent guidance badge for plugins with agent_instructions
        plugin_manager.register_plugin(GuidedPlugin(), api=api)
        h_pl, r_pl, _ = commands.handle_builtin_command(ctx_owner, "/plugins")
        self.assertTrue(h_pl)
        self.assertIn("guided_plugin", r_pl)
        self.assertIn("Agent指南", r_pl)
        self.assertIn("legacy_style", r_pl)

        # 3. `/status` displays sandbox mode safely (both default fallback & local mode)
        with mock.patch.object(backends.get_guest_backend(), "check_guest_auth", return_value="OK"):
            h_s1, r_s1, _ = commands.handle_builtin_command(ctx_owner, "/status")
        self.assertTrue(h_s1)
        self.assertIn("沙箱模式", r_s1)

        with mock.patch.object(state, "get_sandbox_mode", create=True, return_value="local"), mock.patch.object(
            backends.get_guest_backend(), "check_guest_auth", return_value="OK"
        ):
            h_s2, r_s2, _ = commands.handle_builtin_command(ctx_owner, "/status")
        self.assertTrue(h_s2)
        self.assertIn("`local`", r_s2)

        # 4. Android gateway shutdown hook stops cleanly without raising
        stopped = []
        app._android_gateway = types.SimpleNamespace(stop=lambda: stopped.append(True))
        with mock.patch.object(app.sandbox, "stop_all_active_guest_units"), mock.patch.object(
            sys, "exit", side_effect=SystemExit(0)
        ):
            with self.assertRaises(SystemExit):
                app._handle_shutdown(15, None)
        self.assertEqual(stopped, [True])
        self.assertIsNone(app._android_gateway)

        # 5. config.example.json & requirements.txt contract verification
        cfg_example = json.loads((REPO_ROOT / "config.example.json").read_text(encoding="utf-8"))
        self.assertEqual(cfg_example.get("sandbox_mode"), "auto")
        self.assertTrue(cfg_example.get("plugins", {}).get("agent_discovery"))
        agw = cfg_example.get("android_gateway") or {}
        self.assertFalse(agw.get("enabled"))
        self.assertEqual(agw.get("host"), "127.0.0.1")
        self.assertEqual(agw.get("port"), 8766)
        self.assertEqual(agw.get("rpc_port"), 8767)
        self.assertIn("public_ws_url", agw)
        self.assertIn("data_dir", agw)

        reqs = (REPO_ROOT / "requirements.txt").read_text(encoding="utf-8")
        self.assertIn("websockets>=12.0", reqs)


if __name__ == "__main__":
    unittest.main(verbosity=2)
