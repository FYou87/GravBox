import json
import os
from pathlib import Path
import stat
import sys
import tempfile
import threading
import time
import types
import unittest
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


def _ensure_optional_lark_stub() -> None:
    """Allow running unit tests on dev hosts without lark_oapi installed while using real SDK when present."""
    try:
        import lark_oapi  # noqa: F401
        return
    except ModuleNotFoundError:
        pass

    class _DummyPkg(types.ModuleType):
        def __getattr__(self, name: str):
            return types.SimpleNamespace()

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

from gravbox import app, commands, mobile_node, state  # noqa: E402
from gravbox.plugins import PluginManager, plugin_manager  # noqa: E402


class _FakeAliveProc:
    """Minimal Popen-like stub representing a live `bot.py` process."""

    def __init__(self, pid: int = 999999) -> None:
        self.pid = pid
        self.returncode: int | None = None

    def poll(self) -> int | None:
        return self.returncode


def _make_ctx(
    base_dir: Path,
    *,
    is_owner_p2p: bool,
    chat_type: str = "p2p",
    sender_open_id: str = "ou_owner_001",
    chat_id: str = "oc_chat_001",
) -> state.RequestContext:
    return state.RequestContext(
        chat_id=chat_id,
        chat_type=chat_type,
        sender_open_id=sender_open_id,
        sender_label="Owner" if is_owner_p2p else "User",
        is_owner_p2p=is_owner_p2p,
        session_key=f"{chat_type}:{sender_open_id}:{chat_id}",
        legacy_session_key=None,
        workspace_dir=base_dir,
        inbox_dir=base_dir / "media" / "inbox",
        out_dir=base_dir / "media",
        image_allowed_roots=(f"{base_dir}/",),
        file_allowed_roots=(f"{base_dir}/media/",),
        is_owner_sender=(sender_open_id == "ou_owner_001"),
        unsandboxed=is_owner_p2p,
    )


class PluginHotReloadTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="gravbox_hot_reload_ut_")
        self.base_dir = Path(self.tmp.name)
        self.plugins_dir = self.base_dir / "plugins"
        self.plugins_dir.mkdir(parents=True, exist_ok=True)
        self.cfg_path = self.base_dir / "config.json"

        self._orig_base_dir = state.BASE_DIR
        self._orig_cfg_path = state.CONFIG_PATH
        self._orig_cfg = dict(state.cfg)
        self._orig_shared_env = os.environ.get("GRAVBOX_SHARED_PLUGINS_DIR")

        os.environ.pop("GRAVBOX_SHARED_PLUGINS_DIR", None)
        state.BASE_DIR = self.base_dir
        state.CONFIG_PATH = self.cfg_path
        plugin_manager.reset()
        app._plugin_reload_stop_ev.clear()
        app._plugin_reload_ev.clear()

    def tearDown(self) -> None:
        app._plugin_reload_stop_ev.set()
        app._plugin_reload_ev.set()
        plugin_manager.reset()
        state.BASE_DIR = self._orig_base_dir
        state.CONFIG_PATH = self._orig_cfg_path
        with state.cfg_lock:
            state.cfg = dict(self._orig_cfg)
        if self._orig_shared_env is not None:
            os.environ["GRAVBOX_SHARED_PLUGINS_DIR"] = self._orig_shared_env
        else:
            os.environ.pop("GRAVBOX_SHARED_PLUGINS_DIR", None)
        self.tmp.cleanup()

    def _write_config(self, cfg_obj: dict) -> None:
        self.cfg_path.write_text(json.dumps(cfg_obj, ensure_ascii=False, indent=2), encoding="utf-8")

    def test_load_all_force_calls_on_unload_stops_scheduler_and_reloads_config(self) -> None:
        # Plugin 1: spawns a real daemon thread in on_load and stops it cleanly in on_unload
        (self.plugins_dir / "sched_demo.py").write_text(
            "import threading\n"
            "from gravbox.plugins import GravBoxPlugin\n"
            "class SchedDemoPlugin(GravBoxPlugin):\n"
            "    name = 'sched_demo'\n"
            "    version = '1.0.0'\n"
            "    scope = 'owner'\n"
            "    commands = {'/sched'}\n"
            "    lock_free_commands = {'/sched'}\n"
            "    def __init__(self):\n"
            "        self.stop_ev = threading.Event()\n"
            "        self.thread = None\n"
            "        self.unloaded = False\n"
            "        self.tag = ''\n"
            "    def on_load(self, api):\n"
            "        self.tag = str(api.get_plugin_config('sched_demo').get('tag', 'default'))\n"
            "        def _loop():\n"
            "            while not self.stop_ev.is_set():\n"
            "                self.stop_ev.wait(0.05)\n"
            "        self.thread = threading.Thread(target=_loop, daemon=True)\n"
            "        self.thread.start()\n"
            "    def on_unload(self):\n"
            "        self.unloaded = True\n"
            "        self.stop_ev.set()\n"
            "        if self.thread is not None:\n"
            "            self.thread.join(timeout=2.0)\n"
            "    def handle_command(self, ctx, cmd, parts, raw_text, api):\n"
            "        return True, f'tag={self.tag}', 'Sched'\n",
            encoding="utf-8",
        )
        # Plugin 2: initially disabled
        (self.plugins_dir / "second_tool.py").write_text(
            "from gravbox.plugins import GravBoxPlugin\n"
            "class SecondToolPlugin(GravBoxPlugin):\n"
            "    name = 'second_tool'\n"
            "    version = '0.1.0'\n"
            "    scope = 'all'\n"
            "    commands = {'/second'}\n"
            "    def handle_command(self, ctx, cmd, parts, raw_text, api):\n"
            "        return True, 'second-ok', 'Second'\n",
            encoding="utf-8",
        )

        with state.cfg_lock:
            state.cfg = {
                "app_id": "cli_test",
                "app_secret": "sec_test",
                "plugins": {
                    "disabled": ["second_tool"],
                    "config": {"sched_demo": {"tag": "v1"}},
                },
            }

        pm = PluginManager()
        api = commands.build_plugin_api()
        pm.load_all(api=api, force=True)

        self.assertEqual([p["name"] for p in pm.list_plugins()], ["sched_demo"])
        self.assertIn("/sched", pm.get_owner_commands())
        self.assertIn("/sched", pm.get_lock_free_commands())
        self.assertNotIn("/second", pm.get_group_direct_commands())

        first_inst = pm._plugins[0]
        first_thread = first_inst.thread
        self.assertIsNotNone(first_thread)
        self.assertTrue(first_thread.is_alive())
        self.assertEqual(first_inst.tag, "v1")

        # Update config: enable second_tool & change sched_demo config tag -> v2
        with state.cfg_lock:
            state.cfg["plugins"] = {
                "disabled": [],
                "config": {"sched_demo": {"tag": "v2"}},
            }

        pm.load_all(api=api, force=True)

        # Previous plugin MUST have been unloaded and its scheduler thread stopped!
        self.assertTrue(first_inst.unloaded)
        self.assertFalse(first_thread.is_alive())

        loaded_names = sorted(p["name"] for p in pm.list_plugins())
        self.assertEqual(loaded_names, ["sched_demo", "second_tool"])
        new_sched = next(p for p in pm._plugins if p.name == "sched_demo")
        self.assertIsNot(new_sched, first_inst)
        self.assertEqual(new_sched.tag, "v2")
        self.assertTrue(new_sched.thread.is_alive())
        self.assertIn("/second", pm.get_group_direct_commands())

        # Disable sched_demo and reload -> thread stops and commands are cleared
        with state.cfg_lock:
            state.cfg["plugins"]["disabled"] = ["sched_demo"]

        second_thread = new_sched.thread
        pm.load_all(api=api, force=True)
        self.assertTrue(new_sched.unloaded)
        self.assertFalse(second_thread.is_alive())
        self.assertEqual([p["name"] for p in pm.list_plugins()], ["second_tool"])
        self.assertNotIn("/sched", pm.get_owner_commands())
        self.assertNotIn("/sched", pm.get_lock_free_commands())
        pm.reset()

    def test_reload_plugins_live_updates_only_plugins_and_preserves_core_cfg(self) -> None:
        (self.plugins_dir / "alpha.py").write_text(
            "from gravbox.plugins import GravBoxPlugin\n"
            "class AlphaPlugin(GravBoxPlugin):\n"
            "    name = 'alpha'\n"
            "    version = '1.0.0'\n"
            "    scope = 'all'\n"
            "    commands = {'/alpha'}\n"
            "    agent_instructions = 'Use /alpha for greetings'\n"
            "    def handle_command(self, ctx, cmd, parts, raw_text, api):\n"
            "        g = api.get_plugin_config('alpha').get('greeting', 'default')\n"
            "        return True, f'alpha:{g}', 'Alpha'\n"
            "    def on_before_prompt(self, ctx, prompt, api):\n"
            "        g = api.get_plugin_config('alpha').get('greeting', 'default')\n"
            "        return f'[{g}] {prompt}'\n",
            encoding="utf-8",
        )
        (self.plugins_dir / "beta.py").write_text(
            "from gravbox.plugins import GravBoxPlugin\n"
            "class BetaPlugin(GravBoxPlugin):\n"
            "    name = 'beta'\n"
            "    version = '1.0.0'\n"
            "    scope = 'owner'\n"
            "    commands = {'/beta'}\n"
            "    def handle_command(self, ctx, cmd, parts, raw_text, api):\n"
            "        return True, 'beta-active', 'Beta'\n",
            encoding="utf-8",
        )

        self._write_config(
            {
                "app_id": "cli_disk_v1",
                "app_secret": "sec_disk_v1",
                "backend": "agy",
                "plugins": {
                    "disabled": ["beta"],
                    "agent_discovery": True,
                    "config": {"alpha": {"greeting": "hi-v1"}},
                },
            }
        )
        with state.cfg_lock:
            state.cfg = {
                "app_id": "cli_live_conn",
                "app_secret": "sec_live_conn",
                "backend": "agy",
                "live_runtime_marker": "preserve-me",
                "plugins": {
                    "disabled": ["beta"],
                    "agent_discovery": True,
                    "config": {"alpha": {"greeting": "hi-v1"}},
                },
            }

        self.assertIs(app.reload_plugins_live, commands.reload_plugins_live)
        owner_ctx = _make_ctx(self.base_dir, is_owner_p2p=True)
        api = commands.build_plugin_api()
        plugin_manager.load_all(api=api, force=True)

        self.assertIn("alpha", plugin_manager.build_agent_plugins_context(owner_ctx))
        self.assertEqual(plugin_manager.run_before_prompt(owner_ctx, "hello", api), "[hi-v1] hello")
        self.assertFalse(plugin_manager.dispatch_command(owner_ctx, "/beta", ["/beta"], "/beta", api)[0])

        # Modify config.json on disk: change core fields AND plugins section
        self._write_config(
            {
                "app_id": "cli_changed_on_disk",
                "app_secret": "sec_changed_on_disk",
                "backend": "claude",
                "plugins": {
                    "disabled": [],
                    "agent_discovery": False,
                    "config": {"alpha": {"greeting": "hi-v2"}},
                },
            }
        )

        res = app.reload_plugins_live()
        self.assertTrue(res["ok"])
        self.assertEqual(sorted(res["loaded"]), ["alpha", "beta"])
        self.assertEqual(res["errors"], {})
        self.assertIsInstance(res["ts"], float)

        # Core & live runtime keys MUST remain untouched!
        with state.cfg_lock:
            self.assertEqual(state.cfg["app_id"], "cli_live_conn")
            self.assertEqual(state.cfg["app_secret"], "sec_live_conn")
            self.assertEqual(state.cfg["backend"], "agy")
            self.assertEqual(state.cfg["live_runtime_marker"], "preserve-me")
            self.assertFalse(state.cfg["plugins"]["agent_discovery"])

        # Active commands, hooks, and agent_discovery reflect reloaded plugins section immediately
        ok_a, rep_a, _ = plugin_manager.dispatch_command(owner_ctx, "/alpha", ["/alpha"], "/alpha", api)
        self.assertTrue(ok_a)
        self.assertEqual(rep_a, "alpha:hi-v2")

        ok_b, rep_b, _ = plugin_manager.dispatch_command(owner_ctx, "/beta", ["/beta"], "/beta", api)
        self.assertTrue(ok_b)
        self.assertEqual(rep_b, "beta-active")

        self.assertEqual(plugin_manager.run_before_prompt(owner_ctx, "hello", api), "[hi-v2] hello")
        self.assertEqual(plugin_manager.build_agent_plugins_context(owner_ctx), "")

        # Malformed config.json fails closed without crashing or wiping active plugins
        self.cfg_path.write_text("{not valid json", encoding="utf-8")
        bad_res = app.reload_plugins_live()
        self.assertFalse(bad_res["ok"])
        self.assertIn("error", bad_res)
        self.assertEqual(sorted(p["name"] for p in plugin_manager.list_plugins()), ["alpha", "beta"])

    def test_end_to_end_watcher_handshake_toggle_settings_and_fallback(self) -> None:
        (self.plugins_dir / "alpha.example.py").write_text(
            "from gravbox.plugins import GravBoxPlugin\n"
            "class AlphaPlugin(GravBoxPlugin):\n"
            "    name = 'alpha'\n"
            "    version = '1.0.0'\n"
            "    description = 'Alpha demo plugin'\n"
            "    scope = 'all'\n"
            "    commands = {'/alpha'}\n"
            "    def handle_command(self, ctx, cmd, parts, raw_text, api):\n"
            "        return True, 'alpha-ok', 'Alpha'\n",
            encoding="utf-8",
        )
        (self.plugins_dir / "beta.py").write_text(
            "from gravbox.plugins import GravBoxPlugin\n"
            "class BetaPlugin(GravBoxPlugin):\n"
            "    name = 'beta'\n"
            "    version = '1.0.0'\n"
            "    description = 'Beta demo plugin'\n"
            "    scope = 'owner'\n"
            "    commands = {'/beta'}\n"
            "    def handle_command(self, ctx, cmd, parts, raw_text, api):\n"
            "        mode = api.get_plugin_config('beta').get('mode', 'std')\n"
            "        return True, f'beta:{mode}', 'Beta'\n",
            encoding="utf-8",
        )

        self._write_config(
            {
                "app_id": "cli_e2e_1",
                "app_secret": "sec_e2e_1",
                "backend": "agy",
                "sandbox_mode": "local",
                "plugins": {"disabled": [], "agent_discovery": True, "config": {}},
            }
        )
        with state.cfg_lock:
            state.cfg = state.load_config()
        plugin_manager.load_all(api=commands.build_plugin_api(), force=True)
        self.assertEqual([p["name"] for p in plugin_manager.list_plugins()], ["beta"])

        mgr = mobile_node.LocalServerManager(self.base_dir)
        # Default list_plugins schema includes hot_reloaded=False
        init_list = mgr.list_plugins("default")
        self.assertIn("hot_reloaded", init_list)
        self.assertFalse(init_list["hot_reloaded"])

        # Attach fake live child process
        fake_proc = _FakeAliveProc(pid=999999)
        with mgr._lock:
            rt = mgr._get_runtime("default")
            rt.proc = fake_proc
            rt.started_at = time.time()
            rt.needs_restart = False

        # Start real `_plugin_reload_loop` watcher
        app._plugin_reload_stop_ev.clear()
        app._plugin_reload_ev.clear()
        ready_ev = threading.Event()
        watcher = threading.Thread(
            target=app._plugin_reload_loop,
            kwargs={"poll_interval": 0.05, "ready_ev": ready_ev},
            daemon=True,
        )
        watcher.start()
        self.assertTrue(ready_ev.wait(timeout=2.0))

        try:
            # 1. toggle_plugin ON -> hot-reloaded without restart!
            with mock.patch("os.kill", side_effect=lambda _pid, _sig: app._handle_plugin_reload_signal(_sig, None)):
                res_on = mgr.toggle_plugin(plugin_id="alpha", enabled=True, bot_id="default")

            self.assertTrue(res_on["ok"])
            self.assertTrue(res_on["bot_running"])
            self.assertTrue(res_on["hot_reloaded"])
            self.assertFalse(res_on["needs_restart"])
            self.assertEqual(sorted(p["name"] for p in plugin_manager.list_plugins()), ["alpha", "beta"])

            logs = mgr.logs(bot_id="default")
            self.assertTrue(
                any("[mobile_node:default] hot-reloaded plugins (no restart)" in ln for ln in logs),
                f"Expected hot-reload log line, got: {logs}",
            )

            ack_path = self.base_dir / ".plugins_reload_ack.json"
            self.assertTrue(ack_path.is_file())
            if os.name == "posix":
                self.assertEqual(stat.S_IMODE(ack_path.stat().st_mode), 0o600)
            ack_data = json.loads(ack_path.read_text(encoding="utf-8"))
            self.assertTrue(ack_data["ok"])
            self.assertEqual(sorted(ack_data["loaded"]), ["alpha", "beta"])

            # 2. update_plugin_settings -> hot-reloaded without restart!
            with mock.patch("os.kill", side_effect=lambda _pid, _sig: app._handle_plugin_reload_signal(_sig, None)):
                res_cfg = mgr.update_plugin_settings(
                    bot_id="default",
                    agent_discovery=False,
                    plugin_id="beta",
                    config={"mode": "turbo"},
                )

            self.assertTrue(res_cfg["ok"])
            self.assertTrue(res_cfg["hot_reloaded"])
            self.assertFalse(res_cfg["needs_restart"])
            self.assertFalse(res_cfg["agent_discovery"])

            owner_ctx = _make_ctx(self.base_dir, is_owner_p2p=True)
            ok_b, rep_b, _ = plugin_manager.dispatch_command(
                owner_ctx, "/beta", ["/beta"], "/beta", commands.build_plugin_api()
            )
            self.assertTrue(ok_b)
            self.assertEqual(rep_b, "beta:turbo")

            # 3. Pre-existing needs_restart=True from a core config edit is preserved!
            mgr.save_config({"backend": "claude"}, bot_id="default")
            self.assertTrue(mgr.status("default")["needs_restart"])

            with mock.patch("os.kill", side_effect=lambda _pid, _sig: app._handle_plugin_reload_signal(_sig, None)):
                res_off = mgr.toggle_plugin(plugin_id="beta", enabled=False, bot_id="default")

            self.assertTrue(res_off["hot_reloaded"])
            self.assertTrue(res_off["needs_restart"])
            self.assertEqual([p["name"] for p in plugin_manager.list_plugins()], ["alpha"])
        finally:
            # Clean shutdown of watcher thread
            app._plugin_reload_stop_ev.set()
            app._plugin_reload_ev.set()
            watcher.join(timeout=2.0)
            self.assertFalse(watcher.is_alive())

        # 4. Graceful fallback when child does NOT ack -> hot_reloaded=False & needs_restart=True
        with mgr._lock:
            mgr._get_runtime("default").needs_restart = False

        ok_direct, reason_direct = mgr._trigger_bot_plugin_reload("default", timeout=0.12)
        self.assertFalse(ok_direct)
        self.assertEqual(reason_direct, "reload_timeout_or_error")

        orig_trigger = mgr._trigger_bot_plugin_reload
        with mock.patch.object(
            mgr, "_trigger_bot_plugin_reload", side_effect=lambda bid, timeout=0.12: orig_trigger(bid, timeout=0.12)
        ):
            res_fb_toggle = mgr.toggle_plugin(plugin_id="beta", enabled=True, bot_id="default")
        self.assertFalse(res_fb_toggle["hot_reloaded"])
        self.assertTrue(res_fb_toggle["needs_restart"])

        with mgr._lock:
            mgr._get_runtime("default").needs_restart = False
        with mock.patch.object(
            mgr, "_trigger_bot_plugin_reload", side_effect=lambda bid, timeout=0.12: orig_trigger(bid, timeout=0.12)
        ):
            res_fb_settings = mgr.update_plugin_settings(bot_id="default", agent_discovery=True)
        self.assertFalse(res_fb_settings["hot_reloaded"])
        self.assertTrue(res_fb_settings["needs_restart"])

        # 5. Verify PWA index.html includes hot-reload toast & restart banner handling
        pwa_html = (REPO_ROOT / "gravbox" / "mobile_ui" / "index.html").read_text(encoding="utf-8")
        self.assertIn("插件已热重载生效（无需重启）", pwa_html)
        self.assertIn("hot_reloaded", pwa_html)
        self.assertIn("needs_restart", pwa_html)

    def test_plugins_reload_command_rbac(self) -> None:
        (self.plugins_dir / "good_one.py").write_text(
            "from gravbox.plugins import GravBoxPlugin\n"
            "class GoodOnePlugin(GravBoxPlugin):\n"
            "    name = 'good_one'\n"
            "    version = '1.2.3'\n"
            "    description = 'Good plugin'\n"
            "    scope = 'owner'\n"
            "    commands = {'/good'}\n"
            "    def handle_command(self, ctx, cmd, parts, raw_text, api):\n"
            "        return True, 'good', 'Good'\n",
            encoding="utf-8",
        )
        (self.plugins_dir / "broken_one.py").write_text(
            "raise RuntimeError('boom_import_err')\n",
            encoding="utf-8",
        )
        self._write_config(
            {
                "app_id": "cli_rbac",
                "app_secret": "sec_rbac",
                "owner_open_ids": ["ou_owner_001"],
                "plugins": {"disabled": ["good_one", "broken_one"]},
            }
        )
        with state.cfg_lock:
            state.cfg = state.load_config()
        plugin_manager.load_all(api=commands.build_plugin_api(), force=True)
        self.assertEqual(plugin_manager.list_plugins(), [])

        # Enable both on disk (without reloading yet)
        self._write_config(
            {
                "app_id": "cli_rbac",
                "app_secret": "sec_rbac",
                "owner_open_ids": ["ou_owner_001"],
                "plugins": {"disabled": []},
            }
        )

        guest_ctx = _make_ctx(self.base_dir, is_owner_p2p=False, chat_type="p2p", sender_open_id="ou_guest_999")
        group_ctx = _make_ctx(self.base_dir, is_owner_p2p=False, chat_type="group", sender_open_id="ou_owner_001")
        owner_ctx = _make_ctx(self.base_dir, is_owner_p2p=True, chat_type="p2p", sender_open_id="ou_owner_001")

        # 1. Guest p2p MUST be rejected for both `/plugins reload` and `/plugin reload`
        for cmd_text in ("/plugins reload", "/plugin reload"):
            handled, reply, title = commands.handle_builtin_command(guest_ctx, cmd_text)
            self.assertTrue(handled)
            self.assertEqual(title, "指令提示")
            self.assertIn("未知指令", reply)
            self.assertNotIn("热重载", reply)
        self.assertEqual(plugin_manager.list_plugins(), [])

        # 2. Group chat (even from Owner open_id) MUST be rejected
        for cmd_text in ("/plugins reload", "/plugin reload"):
            handled, reply, title = commands.handle_builtin_command(group_ctx, cmd_text)
            self.assertTrue(handled)
            self.assertEqual(title, "指令提示")
            self.assertIn("未知指令", reply)
        self.assertEqual(plugin_manager.list_plugins(), [])

        # 3. Owner p2p `/plugins reload` succeeds and reports loaded plugins + errors
        handled, reply, title = commands.handle_builtin_command(owner_ctx, "/plugins reload")
        self.assertTrue(handled)
        self.assertEqual(title, "插件已热重载")
        self.assertIn("good_one", reply)
        self.assertIn("broken_one.py", reply)
        self.assertIn("boom_import_err", reply)
        self.assertEqual([p["name"] for p in plugin_manager.list_plugins()], ["good_one"])

        # 4. Owner p2p `/plugin reload` alias also works
        self._write_config(
            {
                "app_id": "cli_rbac",
                "app_secret": "sec_rbac",
                "owner_open_ids": ["ou_owner_001"],
                "plugins": {"disabled": ["broken_one"]},
            }
        )
        handled2, reply2, title2 = commands.handle_builtin_command(owner_ctx, "/plugin reload")
        self.assertTrue(handled2)
        self.assertEqual(title2, "插件已热重载")
        self.assertIn("good_one", reply2)
        self.assertNotIn("boom_import_err", reply2)
        self.assertEqual(plugin_manager.get_load_errors(), {})


if __name__ == "__main__":
    unittest.main()
