import json
import logging
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from gravbox import mobile_node, peripheral_trust, state  # noqa: E402
from gravbox.group_bus import group_bus  # noqa: E402
from gravbox.plugins import PluginAPI, plugin_manager  # noqa: E402

_TRUST_ENV_KEYS = (
    "GRAVBOX_PERIPHERAL_ACCESS",
    "GRAVBOX_BOT_HANDLE",
    "GRAVBOX_GROUP_BUS_DB",
    "GRAVBOX_CONFIG",
    "GRAVBOX_BASE_DIR",
)


def _clear_mem_leases() -> None:
    with peripheral_trust._mem_lease_lock:
        peripheral_trust._mem_leases.clear()


class PeripheralTrustAndLeaseTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="gravbox_ptrust_ut_")
        self.root = Path(self.tmp.name)
        self.base_dir = self.root / "base"
        self.bus_db = self.root / "shared_bus" / "group_bus.db"
        self.base_dir.mkdir(parents=True)
        (self.base_dir / "plugins").mkdir(parents=True)
        (self.base_dir / "config.json").write_text(
            json.dumps(
                {
                    "app_id": "cli_ptrust_test",
                    "app_secret": "sec_ptrust_test",
                    "backend": "agy",
                    "owner_open_ids": ["ou_owner_001"],
                    "group_bus": {
                        "enabled": True,
                        "db_path": str(self.bus_db),
                        "bot_handle": "bot_a",
                    },
                }
            ),
            encoding="utf-8",
        )

        self.orig_attrs = {
            "BASE_DIR": state.BASE_DIR,
            "CONFIG_PATH": state.CONFIG_PATH,
            "cfg": state.cfg,
            "bot_name": state.bot_name,
        }
        self.orig_env = {k: os.environ.get(k) for k in _TRUST_ENV_KEYS}
        for k in _TRUST_ENV_KEYS:
            os.environ.pop(k, None)

        state.BASE_DIR = self.base_dir
        state.CONFIG_PATH = self.base_dir / "config.json"
        state.cfg = state.load_config()
        state.bot_name = "BotAlpha"
        plugin_manager.reset()
        group_bus.reset()
        _clear_mem_leases()

    def tearDown(self) -> None:
        plugin_manager.reset()
        group_bus.reset()
        _clear_mem_leases()
        for k, v in self.orig_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        for k, v in self.orig_attrs.items():
            setattr(state, k, v)
        self.tmp.cleanup()

    def _ctx(self, chat_id: str, chat_type: str, sender: str, is_owner_p2p: bool) -> state.RequestContext:
        ws = self.base_dir / "ws"
        ws.mkdir(parents=True, exist_ok=True)
        return state.RequestContext(
            chat_id=chat_id,
            chat_type=chat_type,
            sender_open_id=sender,
            sender_label="Owner" if is_owner_p2p else "Guest",
            is_owner_p2p=is_owner_p2p,
            session_key=f"s_{chat_id}",
            legacy_session_key=None,
            workspace_dir=ws,
            inbox_dir=ws,
            out_dir=ws,
            image_allowed_roots=(),
            file_allowed_roots=(),
            is_owner_sender=is_owner_p2p,
        )

    def _make_api(self, tool_runner=None, bus=None) -> PluginAPI:
        return PluginAPI(
            base_dir=self.base_dir,
            logger=logging.getLogger("gravbox.test.ptrust"),
            run_tool_script=tool_runner or (lambda script, args, timeout=30: f"OK:{script}:{args}"),
            get_session_model=lambda ctx: None,
            send_reply=lambda *a, **kw: "om_1",
            spawn_subagent=lambda *a, **kw: (True, "bg_1", "ok"),
            get_plugin_config=lambda _name: {},
            group_bus=group_bus if bus is None else bus,
        )

    def test_effective_handle_and_five_priority_tiers_and_policy_mutations(self) -> None:
        # Handle resolution priority: env -> bus -> cfg.group_bus.bot_handle -> cfg.backend -> gravbox
        self.assertEqual(peripheral_trust.get_effective_bot_handle(bus=None, cfg={}), "gravbox")
        self.assertEqual(peripheral_trust.get_effective_bot_handle(bus=None, cfg={"backend": "claude"}), "claude")
        self.assertEqual(
            peripheral_trust.get_effective_bot_handle(
                bus=None, cfg={"backend": "claude", "group_bus": {"bot_handle": "cfg_bot"}}
            ),
            "cfg_bot",
        )
        self.assertEqual(peripheral_trust.get_effective_bot_handle(bus=group_bus), "bot_a")
        with mock.patch.dict(os.environ, {"GRAVBOX_BOT_HANDLE": "@Env_Bot"}, clear=False):
            self.assertEqual(peripheral_trust.get_effective_bot_handle(bus=group_bus), "env_bot")

        # Tier 5a: Single bot (<= 1 on bus) defaults to allow
        group_bus.heartbeat("BotA", "agy")
        ok, reason = peripheral_trust.is_bot_trusted_for_peripherals("bot_a", bus=group_bus, cfg={})
        self.assertTrue(ok)
        self.assertIn("单机单 Bot", reason)

        # Tier 5b: Multi-bot (>= 2 on bus) fails closed unless android_gateway.enabled is True
        state.cfg["group_bus"]["bot_handle"] = "bot_b"
        group_bus.heartbeat("BotB", "claude")
        state.cfg["group_bus"]["bot_handle"] = "bot_a"

        ok_mb, reason_mb = peripheral_trust.is_bot_trusted_for_peripherals("bot_a", bus=group_bus, cfg={})
        self.assertFalse(ok_mb)
        self.assertIn("多 Bot", reason_mb)

        ok_gw, _ = peripheral_trust.is_bot_trusted_for_peripherals(
            "bot_a", bus=group_bus, cfg={"android_gateway": {"enabled": True}}
        )
        self.assertTrue(ok_gw)

        # Tier 4: Explicit local allow (cfg or env) overrides multi-bot fail-closed default
        ok_t4_cfg, _ = peripheral_trust.is_bot_trusted_for_peripherals(
            "bot_a", bus=group_bus, cfg={"peripherals": {"access": "trusted"}}
        )
        self.assertTrue(ok_t4_cfg)
        with mock.patch.dict(os.environ, {"GRAVBOX_PERIPHERAL_ACCESS": "trusted"}, clear=False):
            ok_t4_env, _ = peripheral_trust.is_bot_trusted_for_peripherals("bot_a", bus=group_bus, cfg={})
            self.assertTrue(ok_t4_env)

        # Tier 3: Local cfg.peripherals.trusted_bots overrides Tier 4 explicit allow
        t3_cfg = {"peripherals": {"access": "trusted", "trusted_bots": ["bot_a"]}}
        self.assertTrue(peripheral_trust.is_bot_trusted_for_peripherals("bot_a", bus=group_bus, cfg=t3_cfg)[0])
        self.assertFalse(peripheral_trust.is_bot_trusted_for_peripherals("bot_b", bus=group_bus, cfg=t3_cfg)[0])

        # Tier 2: Shared group_bus KV policy overrides Tier 3 local trusted_bots
        g_ok, g_msg = peripheral_trust.grant_peripheral_trust("@Bot_B", bus=group_bus)
        self.assertTrue(g_ok)
        self.assertIn("@bot_b", g_msg)
        # Now bot_b is allowed and bot_a is denied even though local trusted_bots=["bot_a"]
        self.assertTrue(peripheral_trust.is_bot_trusted_for_peripherals("bot_b", bus=group_bus, cfg=t3_cfg)[0])
        ok_a_denied, r_a_denied = peripheral_trust.is_bot_trusted_for_peripherals("bot_a", bus=group_bus, cfg=t3_cfg)
        self.assertFalse(ok_a_denied)
        self.assertIn("白名单", r_a_denied)

        # list_trusted_bots reflects enforced shared policy + known bots + self status
        listed = peripheral_trust.list_trusted_bots(bus=group_bus, cfg=t3_cfg)
        self.assertTrue(listed["enforced"])
        self.assertEqual(listed["trusted_bots"], ["bot_b"])
        self.assertEqual(listed["self_handle"], "bot_a")
        self.assertFalse(listed["self_trusted"])
        self.assertGreaterEqual(len(listed["all_bots"]), 2)

        # Tier 1: Local internal hard deny overrides Tier 2 shared whitelist!
        ok_t1_cfg, r_t1_cfg = peripheral_trust.is_bot_trusted_for_peripherals(
            "bot_b", bus=group_bus, cfg={"peripherals": {"access": "internal"}}
        )
        self.assertFalse(ok_t1_cfg)
        self.assertIn("internal_only", r_t1_cfg)
        with mock.patch.dict(os.environ, {"GRAVBOX_PERIPHERAL_ACCESS": "internal"}, clear=False):
            ok_t1_env, r_t1_env = peripheral_trust.is_bot_trusted_for_peripherals("bot_b", bus=group_bus, cfg={})
            self.assertFalse(ok_t1_env)
            self.assertIn("internal_only", r_t1_env)

        # Revoke keeps enforced=True (even when whitelist becomes empty -> fail-closed!)
        r_ok, r_msg = peripheral_trust.revoke_peripheral_trust("bot_b", bus=group_bus)
        self.assertTrue(r_ok)
        self.assertIn("已撤销", r_msg)
        listed_after = peripheral_trust.list_trusted_bots(bus=group_bus, cfg={})
        self.assertTrue(listed_after["enforced"])
        self.assertEqual(listed_after["trusted_bots"], [])
        self.assertFalse(peripheral_trust.is_bot_trusted_for_peripherals("bot_b", bus=group_bus, cfg={})[0])

        # Clear removes shared policy cleanly
        peripheral_trust.clear_peripheral_trust_policy(bus=group_bus)
        listed_cleared = peripheral_trust.list_trusted_bots(bus=group_bus, cfg={})
        self.assertFalse(listed_cleared["enforced"])
        self.assertEqual(listed_cleared["trusted_bots"], [])
        self.assertTrue(
            peripheral_trust.is_bot_trusted_for_peripherals(
                "bot_a", bus=group_bus, cfg={"peripherals": {"access": "trusted"}}
            )[0]
        )

    def test_atomic_leases_multithread_contention_preemption_expiry_and_mem_fallback(self) -> None:
        # Grant trust to 8 bots on shared SQLite group_bus
        bot_handles = [f"bot_{i}" for i in range(8)]
        for h in bot_handles:
            ok, _ = peripheral_trust.grant_peripheral_trust(h, bus=group_bus)
            self.assertTrue(ok)

        # 1. Multi-thread contention on BOTH "android" and "desktop" (>= 6 threads -> ONLY ONE wins!)
        for device in ("android", "desktop"):
            barrier = threading.Barrier(len(bot_handles))
            results: list[tuple[str, bool, str]] = []
            res_lock = threading.Lock()

            def _worker(handle: str, dev: str = device, bar: threading.Barrier = barrier) -> None:
                bar.wait(timeout=5.0)
                ok, msg, _ = peripheral_trust.acquire_peripheral_lease(
                    dev,
                    bot_handle=handle,
                    ttl_secs=60.0,
                    priority="idle",
                    purpose=f"race:{handle}",
                    bus=group_bus,
                    cfg={},
                )
                with res_lock:
                    results.append((handle, ok, msg))

            threads = [threading.Thread(target=_worker, args=(h,)) for h in bot_handles]
            for t in threads:
                t.start()
            for t in threads:
                t.join(timeout=10.0)

            winners = [h for h, ok, _ in results if ok]
            losers = [(h, msg) for h, ok, msg in results if not ok]
            self.assertEqual(len(winners), 1, f"{device} expected exactly 1 winner, got {winners}")
            self.assertEqual(len(losers), len(bot_handles) - 1)
            winner = winners[0]
            loser = losers[0][0]
            self.assertIn(f"@{winner}", losers[0][1])

            cur_lease = peripheral_trust.get_peripheral_lease(device, bus=group_bus)
            self.assertIsNotNone(cur_lease)
            assert cur_lease is not None
            self.assertEqual(cur_lease["bot_handle"], winner)
            self.assertEqual(cur_lease["priority"], "idle")

            # 2. Same-bot renewal succeeds and updates expires_at
            old_exp = cur_lease["expires_at"]
            ok_ren, msg_ren, ren_lease = peripheral_trust.acquire_peripheral_lease(
                device, bot_handle=winner, ttl_secs=120.0, priority="idle", purpose="", bus=group_bus, cfg={}
            )
            self.assertTrue(ok_ren)
            self.assertIn("续期", msg_ren)
            self.assertGreater(ren_lease["expires_at"], old_exp)
            self.assertEqual(ren_lease["purpose"], f"race:{winner}")

            # 3. Wrong bot cannot release winner's lease
            self.assertFalse(peripheral_trust.release_peripheral_lease(device, bot_handle=loser, bus=group_bus))
            self.assertEqual(peripheral_trust.get_peripheral_lease(device, bus=group_bus)["bot_handle"], winner)

            # 4. Idle NEVER preempts active idle
            ok_idle_fail, _, _ = peripheral_trust.acquire_peripheral_lease(
                device, bot_handle=loser, ttl_secs=60.0, priority="idle", bus=group_bus, cfg={}
            )
            self.assertFalse(ok_idle_fail)

            # 5. Owner priority PREEMPTS active idle lease
            ok_preempt, msg_preempt, preempt_lease = peripheral_trust.acquire_peripheral_lease(
                device, bot_handle=loser, ttl_secs=60.0, priority="owner", purpose="owner_cmd", bus=group_bus, cfg={}
            )
            self.assertTrue(ok_preempt)
            self.assertIn("抢占", msg_preempt)
            self.assertEqual(preempt_lease["bot_handle"], loser)
            self.assertEqual(preempt_lease["priority"], "owner")
            self.assertEqual(preempt_lease["preempted_from"], winner)

            # 6. Idle NEVER preempts active owner, and another owner NEVER preempts active owner
            self.assertFalse(
                peripheral_trust.acquire_peripheral_lease(
                    device, bot_handle=winner, ttl_secs=60.0, priority="idle", bus=group_bus, cfg={}
                )[0]
            )
            self.assertFalse(
                peripheral_trust.acquire_peripheral_lease(
                    device, bot_handle=winner, ttl_secs=60.0, priority="owner", bus=group_bus, cfg={}
                )[0]
            )

            # Release cleanly
            self.assertTrue(peripheral_trust.release_peripheral_lease(device, bot_handle=loser, bus=group_bus))
            self.assertIsNone(peripheral_trust.get_peripheral_lease(device, bus=group_bus))

        # 7. Expired lease is auto-reclaimed
        ok_exp, _, _ = peripheral_trust.acquire_peripheral_lease(
            "android", bot_handle="bot_0", ttl_secs=0.05, priority="owner", bus=group_bus, cfg={}
        )
        self.assertTrue(ok_exp)
        time.sleep(0.12)
        self.assertIsNone(peripheral_trust.get_peripheral_lease("android", bus=group_bus))
        ok_reclaim, _, reclaimed = peripheral_trust.acquire_peripheral_lease(
            "android", bot_handle="bot_1", ttl_secs=30.0, priority="idle", bus=group_bus, cfg={}
        )
        self.assertTrue(ok_reclaim)
        self.assertEqual(reclaimed["bot_handle"], "bot_1")
        self.assertTrue(peripheral_trust.release_peripheral_lease("android", bot_handle="bot_1", bus=group_bus))

        # 8. Untrusted bot rejected immediately without creating lease
        ok_untrusted, r_untrusted, l_untrusted = peripheral_trust.acquire_peripheral_lease(
            "desktop", bot_handle="untrusted_bot", ttl_secs=30.0, priority="owner", bus=group_bus, cfg={}
        )
        self.assertFalse(ok_untrusted)
        self.assertIn("白名单", r_untrusted)
        self.assertEqual(l_untrusted, {})
        self.assertIsNone(peripheral_trust.get_peripheral_lease("desktop", bus=group_bus))

        # 9. In-memory fallback when bus=None (and group_bus disabled)
        state.cfg["group_bus"] = {"enabled": False}
        group_bus.reset()
        _clear_mem_leases()
        mem_cfg = {"group_bus": {"enabled": False}, "peripherals": {"access": "trusted"}}

        mem_handles = [f"mem_{i}" for i in range(6)]
        mem_bar = threading.Barrier(len(mem_handles))
        mem_winners: list[str] = []
        mem_lock = threading.Lock()

        def _mem_worker(handle: str) -> None:
            mem_bar.wait(timeout=5.0)
            ok, _, _ = peripheral_trust.acquire_peripheral_lease(
                "desktop", bot_handle=handle, ttl_secs=30.0, priority="idle", bus=None, cfg=mem_cfg
            )
            if ok:
                with mem_lock:
                    mem_winners.append(handle)

        mthreads = [threading.Thread(target=_mem_worker, args=(h,)) for h in mem_handles]
        for t in mthreads:
            t.start()
        for t in mthreads:
            t.join(timeout=10.0)
        self.assertEqual(len(mem_winners), 1)
        m_win = mem_winners[0]
        m_other = next(h for h in mem_handles if h != m_win)
        self.assertEqual(peripheral_trust.get_peripheral_lease("desktop", bus=None)["bot_handle"], m_win)
        # Owner preempts idle in memory fallback
        self.assertTrue(
            peripheral_trust.acquire_peripheral_lease(
                "desktop", bot_handle=m_other, ttl_secs=0.05, priority="owner", bus=None, cfg=mem_cfg
            )[0]
        )
        time.sleep(0.12)
        self.assertIsNone(peripheral_trust.get_peripheral_lease("desktop", bus=None))

    def test_real_cli_subprocess_peripheral_gate(self) -> None:
        base_env = os.environ.copy()
        for k in _TRUST_ENV_KEYS:
            base_env.pop(k, None)
        base_env["PYTHONUTF8"] = "1"
        base_env["PYTHONIOENCODING"] = "utf-8"

        # 1. Explicit GRAVBOX_PERIPHERAL_ACCESS=internal blocks BOTH tools with non-zero exit + Chinese internal_only error
        env_internal = dict(base_env)
        env_internal["GRAVBOX_PERIPHERAL_ACCESS"] = "internal"
        for script_rel in ("tools/android_ctl.py", "tools/desktop_ctl.py"):
            proc = subprocess.run(
                [sys.executable, str(REPO_ROOT / script_rel), "status"],
                cwd=str(REPO_ROOT),
                env=env_internal,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=15,
            )
            self.assertNotEqual(proc.returncode, 0, f"{script_rel} should fail under internal access")
            combined = (proc.stderr or "") + "\n" + (proc.stdout or "")
            self.assertIn("外设权限受限", combined)
            self.assertIn("internal_only", combined)

        # 2. Shared group_bus policy whitelist blocks unlisted bot handle from CLI subprocess
        peripheral_trust.grant_peripheral_trust("trusted_main", bus=group_bus)
        env_bus = dict(base_env)
        env_bus["GRAVBOX_GROUP_BUS_DB"] = str(self.bus_db)
        env_bus["GRAVBOX_BOT_HANDLE"] = "unlisted_worker"
        for script_rel in ("tools/android_ctl.py", "tools/desktop_ctl.py"):
            proc = subprocess.run(
                [sys.executable, str(REPO_ROOT / script_rel), "status"],
                cwd=str(REPO_ROOT),
                env=env_bus,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=15,
            )
            self.assertNotEqual(proc.returncode, 0, f"{script_rel} should deny unlisted bot handle")
            combined = (proc.stderr or "") + "\n" + (proc.stdout or "")
            self.assertIn("外设权限受限", combined)
            self.assertIn("白名单", combined)

        # 3. AgentBackend.build_owner_env() & state.run_tool_script() propagate live trust & REPO_DIR/tools fallback
        from gravbox import backends

        state.cfg["group_bus"]["bot_handle"] = "unlisted_linux_bot"
        owner_env = backends.get_backend("agy").build_owner_env()
        self.assertEqual(owner_env.get("GRAVBOX_BOT_HANDLE"), "unlisted_linux_bot")
        self.assertEqual(owner_env.get("GRAVBOX_PERIPHERAL_ACCESS"), "internal")
        # BASE_DIR has no tools/ subdir -> run_tool_script falls back to REPO_DIR/tools and blocks via propagated env!
        out_blocked = state.run_tool_script("android_ctl.py", ["status"], timeout=15)
        self.assertIn("internal_only", out_blocked)

        peripheral_trust.grant_peripheral_trust("unlisted_linux_bot", bus=group_bus)
        owner_env2 = backends.get_backend("agy").build_owner_env()
        self.assertEqual(owner_env2.get("GRAVBOX_PERIPHERAL_ACCESS"), "trusted")
        peripheral_trust.clear_peripheral_trust_policy(bus=group_bus)
        state.cfg["group_bus"]["bot_handle"] = "bot_alpha"

    def test_android_and_desktop_plugin_guards_and_owner_leases(self) -> None:
        shutil.copy2(REPO_ROOT / "plugins" / "android.example.py", self.base_dir / "plugins" / "android.py")
        shutil.copy2(REPO_ROOT / "plugins" / "desktop.example.py", self.base_dir / "plugins" / "desktop.py")

        tool_calls: list[tuple[str, list[str], dict | None]] = []
        fail_next = {"flag": False}

        def _fake_tool(script: str, args: list[str], timeout: int = 30) -> str:
            dev = "android" if "android" in script else "desktop"
            lease_during = peripheral_trust.get_peripheral_lease(dev, bus=group_bus)
            tool_calls.append((script, list(args), lease_during))
            if fail_next["flag"]:
                fail_next["flag"] = False
                raise RuntimeError("simulated_tool_crash")
            return f"OK:{script}:{args}"

        api = self._make_api(tool_runner=_fake_tool)
        plugin_manager.load_all(api=api, force=True)
        owner_ctx = self._ctx("oc_owner_dm", "p2p", "ou_owner_001", True)

        # 1. Untrusted (internal) bot: prompt hints hidden, /phone and /desktop blocked with 0 tool calls
        state.cfg["peripherals"] = {"access": "internal"}
        prompt_untrusted = plugin_manager.run_before_prompt(owner_ctx, "看看手机和桌面", api)
        self.assertEqual(prompt_untrusted, "看看手机和桌面")
        self.assertNotIn("android_ctl.py", prompt_untrusted)
        self.assertNotIn("desktop_ctl.py", prompt_untrusted)

        h_ph, r_ph, t_ph = plugin_manager.dispatch_command(
            owner_ctx, "/phone", ["/phone", "status"], "/phone status", api
        )
        h_dk, r_dk, t_dk = plugin_manager.dispatch_command(
            owner_ctx, "/desktop", ["/desktop"], "/desktop", api
        )
        self.assertTrue(h_ph and h_dk)
        self.assertEqual(t_ph, "外设权限受限")
        self.assertEqual(t_dk, "外设权限受限")
        self.assertIn("internal_only", r_ph)
        self.assertIn("internal_only", r_dk)
        self.assertEqual(tool_calls, [])

        # 2. Trusted bot: prompt hints injected; owner leases preempt idle leases and release in finally
        state.cfg["peripherals"] = {"access": "trusted"}
        peripheral_trust.grant_peripheral_trust("bot_a", bus=group_bus)
        peripheral_trust.grant_peripheral_trust("bot_peer", bus=group_bus)

        prompt_trusted = plugin_manager.run_before_prompt(owner_ctx, "看看手机和桌面", api)
        self.assertIn("android_ctl.py", prompt_trusted)
        self.assertIn("desktop_ctl.py", prompt_trusted)

        # Peer holds idle leases on both devices -> /phone & /desktop preempt with owner priority and release after!
        self.assertTrue(
            peripheral_trust.acquire_peripheral_lease("android", "bot_peer", priority="idle", bus=group_bus)[0]
        )
        self.assertTrue(
            peripheral_trust.acquire_peripheral_lease("desktop", "bot_peer", priority="idle", bus=group_bus)[0]
        )

        h1, r1, _ = plugin_manager.dispatch_command(owner_ctx, "/phone", ["/phone", "shot"], "/phone shot", api)
        h2, r2, _ = plugin_manager.dispatch_command(owner_ctx, "/desktop", ["/desktop"], "/desktop", api)
        self.assertTrue(h1 and h2)
        self.assertIn("OK:android_ctl.py", r1)
        self.assertIn("OK:desktop_ctl.py", r2)
        self.assertEqual(len(tool_calls), 2)
        self.assertEqual(tool_calls[0][2]["bot_handle"], "bot_a")
        self.assertEqual(tool_calls[0][2]["priority"], "owner")
        self.assertEqual(tool_calls[1][2]["bot_handle"], "bot_a")
        self.assertEqual(tool_calls[1][2]["priority"], "owner")
        # Leases released cleanly after command returns
        self.assertIsNone(peripheral_trust.get_peripheral_lease("android", bus=group_bus))
        self.assertIsNone(peripheral_trust.get_peripheral_lease("desktop", bus=group_bus))

        # 3. Lease STILL released when run_tool_script raises an exception
        fail_next["flag"] = True
        h_err, _, _ = plugin_manager.dispatch_command(owner_ctx, "/phone", ["/phone", "ui"], "/phone ui", api)
        self.assertTrue(h_err)
        self.assertIsNone(peripheral_trust.get_peripheral_lease("android", bus=group_bus))

        fail_next["flag"] = True
        h_err2, _, _ = plugin_manager.dispatch_command(
            owner_ctx, "/open", ["/open", "https://example.com"], "/open https://example.com", api
        )
        self.assertTrue(h_err2)
        self.assertIsNone(peripheral_trust.get_peripheral_lease("desktop", bus=group_bus))

        # 4. Active peer OWNER lease blocks command without clobbering peer's lease
        self.assertTrue(
            peripheral_trust.acquire_peripheral_lease("android", "bot_peer", priority="owner", bus=group_bus)[0]
        )
        calls_before = len(tool_calls)
        h_busy, r_busy, t_busy = plugin_manager.dispatch_command(
            owner_ctx, "/phone", ["/phone", "shot"], "/phone shot", api
        )
        self.assertTrue(h_busy)
        self.assertEqual(t_busy, "外设忙碌中")
        self.assertIn("@bot_peer", r_busy)
        self.assertEqual(len(tool_calls), calls_before)
        self.assertEqual(peripheral_trust.get_peripheral_lease("android", bus=group_bus)["bot_handle"], "bot_peer")

    def test_mobile_node_multibot_peripheral_trust_config_and_child_env(self) -> None:
        node_base = self.root / "mobile_node_base"
        node_base.mkdir(parents=True)
        mgr = mobile_node.LocalServerManager(node_base)
        try:
            # 1. Primary (default) bot defaults peripheral_trusted=True
            cfg1 = mgr.save_config(
                {
                    "name": "Primary",
                    "app_id": "cli_p1",
                    "app_secret": "sec_p1",
                    "backend": "agy",
                    "bot_handle": "primary-main",
                },
                bot_id="default",
            )
            self.assertTrue(cfg1["peripheral_trusted"])
            raw1 = json.loads((node_base / "config.json").read_text(encoding="utf-8"))
            self.assertEqual(raw1["peripherals"]["access"], "trusted")

            # 2. Newly created secondary bot defaults peripheral_trusted=False (peripherals.access="internal")
            created = mgr.create_bot(
                {
                    "name": "WorkerTwo",
                    "backend": "claude",
                    "app_id": "cli_p2",
                    "app_secret": "sec_p2",
                    "bot_handle": "worker-two",
                }
            )
            bot2_id = created["bot"]["bot_id"]
            self.assertFalse(created["config"]["peripheral_trusted"])
            self.assertFalse(created["bot"]["peripheral_trusted"])
            raw2 = json.loads((node_base / "bots" / bot2_id / "config.json").read_text(encoding="utf-8"))
            self.assertEqual(raw2["peripherals"]["access"], "internal")

            # 3. Child spawn env passes GRAVBOX_PERIPHERAL_ACCESS & GRAVBOX_BOT_HANDLE
            (node_base / "bot.py").write_text(
                "import os, time\n"
                "print('CHILD_ENV access=' + os.environ.get('GRAVBOX_PERIPHERAL_ACCESS', '') "
                "+ ' handle=' + os.environ.get('GRAVBOX_BOT_HANDLE', ''), flush=True)\n"
                "for _ in range(80):\n"
                "    time.sleep(0.05)\n",
                encoding="utf-8",
            )

            def _wait_env_line(bid: str) -> str:
                deadline = time.monotonic() + 4.0
                while time.monotonic() < deadline:
                    for ln in mgr.logs(bot_id=bid):
                        if "CHILD_ENV " in ln:
                            return ln
                    time.sleep(0.05)
                return ""

            ok1, _, _ = mgr.start("default")
            ok2, _, _ = mgr.start(bot2_id)
            self.assertTrue(ok1 and ok2)
            ln1 = _wait_env_line("default")
            ln2 = _wait_env_line(bot2_id)
            self.assertIn("access=trusted", ln1)
            self.assertIn("handle=primary-main", ln1)
            self.assertIn("access=internal", ln2)
            self.assertIn("handle=worker-two", ln2)

            # 4. Saving peripheral_trusted=True on secondary bot persists cleanly and updates child env on restart
            updated2 = mgr.save_config({"peripheral_trusted": True}, bot_id=bot2_id)
            self.assertTrue(updated2["peripheral_trusted"])
            raw2_after = json.loads((node_base / "bots" / bot2_id / "config.json").read_text(encoding="utf-8"))
            self.assertEqual(raw2_after["peripherals"]["access"], "trusted")

            mgr.stop(bot2_id)
            mgr._get_runtime(bot2_id).logs.clear()
            ok2_r, _, _ = mgr.start(bot2_id)
            self.assertTrue(ok2_r)
            ln2_after = _wait_env_line(bot2_id)
            self.assertIn("access=trusted", ln2_after)
            self.assertIn("handle=worker-two", ln2_after)
        finally:
            mgr.stop_all()


class XBrowsePluginTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="gravbox_xbrowse_ut_")
        self.root = Path(self.tmp.name)
        self.base_dir = self.root / "base"
        self.bus_db = self.root / "shared_bus" / "group_bus.db"
        self.base_dir.mkdir(parents=True)
        (self.base_dir / "plugins").mkdir(parents=True)
        (self.base_dir / "config.json").write_text(
            json.dumps(
                {
                    "app_id": "cli_xbrowse_test",
                    "app_secret": "sec_xbrowse_test",
                    "backend": "agy",
                    "owner_open_ids": ["ou_owner_001"],
                    "peripherals": {"access": "trusted"},
                    "group_bus": {
                        "enabled": True,
                        "db_path": str(self.bus_db),
                        "bot_handle": "agy",
                    },
                }
            ),
            encoding="utf-8",
        )

        self.orig_attrs = {
            "BASE_DIR": state.BASE_DIR,
            "CONFIG_PATH": state.CONFIG_PATH,
            "cfg": state.cfg,
            "bot_name": state.bot_name,
        }
        self.orig_env = {k: os.environ.get(k) for k in _TRUST_ENV_KEYS}
        for k in _TRUST_ENV_KEYS:
            os.environ.pop(k, None)

        state.BASE_DIR = self.base_dir
        state.CONFIG_PATH = self.base_dir / "config.json"
        state.cfg = state.load_config()
        state.bot_name = "BotAlpha"
        plugin_manager.reset()
        group_bus.reset()
        _clear_mem_leases()

    def tearDown(self) -> None:
        plugin_manager.reset()
        group_bus.reset()
        _clear_mem_leases()
        for k, v in self.orig_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        for k, v in self.orig_attrs.items():
            setattr(state, k, v)
        self.tmp.cleanup()

    def _ctx(self, chat_id: str, chat_type: str, sender: str, is_owner_p2p: bool) -> state.RequestContext:
        ws = self.base_dir / "ws"
        ws.mkdir(parents=True, exist_ok=True)
        return state.RequestContext(
            chat_id=chat_id,
            chat_type=chat_type,
            sender_open_id=sender,
            sender_label="Owner" if is_owner_p2p else "Guest",
            is_owner_p2p=is_owner_p2p,
            session_key=f"s_{chat_id}",
            legacy_session_key=None,
            workspace_dir=ws,
            inbox_dir=ws,
            out_dir=ws,
            image_allowed_roots=(),
            file_allowed_roots=(),
            is_owner_sender=is_owner_p2p,
        )

    def _load_x_browse(self, tool_runner=None, config_override: dict | None = None):
        shutil.copy2(REPO_ROOT / "plugins" / "x_browse.example.py", self.base_dir / "plugins" / "x_browse.py")

        def _get_cfg(name: str) -> dict:
            if name != "x_browse":
                return {}
            return dict(config_override or {})

        api = PluginAPI(
            base_dir=self.base_dir,
            logger=logging.getLogger("gravbox.test.xbrowse"),
            run_tool_script=tool_runner or (lambda script, args, timeout=30: ""),
            get_session_model=lambda ctx: None,
            send_reply=lambda *a, **kw: "om_1",
            spawn_subagent=lambda *a, **kw: (True, "bg_1", "ok"),
            get_plugin_config=_get_cfg,
            group_bus=group_bus,
        )
        plugin_manager.load_all(api=api, force=True)
        plg = next(p for p in plugin_manager._plugins if p.name == "x_browse")
        plg._phone_launch_wait_secs = 0.0
        plg._probe_channels_override = lambda _api, _cfg: {
            "browser_ready": True,
            "browser_reason": "CDP 127.0.0.1:9222 在线",
            "browser_x_tab_open": True,
            "browser_x_tab_url": "https://x.com/home",
            "phone_ready": True,
            "phone_reason": "已配对手机在线（TestPhone · 电量 88%）",
            "phone_battery": 88,
        }
        return plg, api

    def test_dual_channel_smart_routing_auto_and_explicit(self) -> None:
        plg, _ = self._load_x_browse()
        base_st = {
            "preferred_channel": "auto",
            "browser_logged_in": False,
            "phone_logged_in": False,
        }

        # 1. Both equal & ready -> prefers browser
        ch, _ = plg.decide_channel(
            "auto",
            {"trusted": True, "browser_ready": True, "phone_ready": True},
            {**base_st, "browser_logged_in": True, "phone_logged_in": True},
        )
        self.assertEqual(ch, "browser")

        # 2. Browser logged out, Phone logged in -> auto picks phone
        ch2, _ = plg.decide_channel(
            "auto",
            {"trusted": True, "browser_ready": True, "phone_ready": True, "browser_x_login_screen": True},
            {**base_st, "browser_logged_in": False, "phone_logged_in": True},
        )
        self.assertEqual(ch2, "phone")

        # 3. Browser offline -> falls back to phone
        ch3, _ = plg.decide_channel(
            "auto",
            {"trusted": True, "browser_ready": False, "browser_reason": "CDP 未启动", "phone_ready": True},
            base_st,
        )
        self.assertEqual(ch3, "phone")

        # 4. Browser leased by another bot -> falls back to phone
        ch4, _ = plg.decide_channel(
            "auto",
            {
                "trusted": True,
                "self_handle": "agy",
                "browser_ready": True,
                "browser_lease": {"bot_handle": "peer_bot", "priority": "owner"},
                "phone_ready": True,
            },
            {**base_st, "browser_logged_in": True, "phone_logged_in": False},
        )
        self.assertEqual(ch4, "phone")

        # 5. Respects explicit browser / phone
        ch_exp_ph, _ = plg.decide_channel(
            "phone",
            {"trusted": True, "browser_ready": True, "phone_ready": True},
            {**base_st, "browser_logged_in": True},
        )
        self.assertEqual(ch_exp_ph, "phone")

        ch_exp_br, _ = plg.decide_channel(
            "browser",
            {"trusted": True, "browser_ready": True, "phone_ready": True},
            {**base_st, "phone_logged_in": True},
        )
        self.assertEqual(ch_exp_br, "browser")

        # Explicit channel unavailable returns None + fallback suggestion
        ch_unavail, r_unavail = plg.decide_channel(
            "browser",
            {"trusted": True, "browser_ready": False, "browser_reason": "离线", "phone_ready": True},
            base_st,
        )
        self.assertIsNone(ch_unavail)
        self.assertIn("phone", r_unavail)

        # Untrusted returns None
        ch_deny, r_deny = plg.decide_channel(
            "auto",
            {"trusted": False, "trust_reason": "internal_only", "browser_ready": True, "phone_ready": True},
            base_st,
        )
        self.assertIsNone(ch_deny)
        self.assertIn("internal_only", r_deny)

    def test_account_channel_login_verify_feed_search_and_interactions(self) -> None:
        calls: list[tuple[str, list[str]]] = []
        responses: dict[str, str] = {}

        def _tool(script: str, args: list[str], timeout: int = 30) -> str:
            calls.append((script, list(args)))
            key = f"{script}:{args[0] if args else ''}"
            if key in responses:
                return responses[key]
            return f"已打开：**Home / X**\n- URL：`https://x.com/home`\n[[IMAGE:/tmp/shot.png]]"

        plg, api = self._load_x_browse(tool_runner=_tool)
        owner_ctx = self._ctx("oc_owner_dm", "p2p", "ou_owner_001", True)

        # 1. /x account (rejects extra password arg, accepts valid handle)
        _, r_pwd, t_pwd = plugin_manager.dispatch_command(
            owner_ctx, "/x", ["/x", "account", "@demo_bot_x", "my_secret_pass"], "/x account @demo_bot_x my_secret_pass", api
        )
        self.assertEqual(t_pwd, "安全拦截")
        self.assertIn("严禁", r_pwd)

        h, r_acc, _ = plugin_manager.dispatch_command(
            owner_ctx, "/x", ["/x", "account", "@demo_bot_x"], "/x account @demo_bot_x", api
        )
        self.assertTrue(h)
        self.assertIn("@demo_bot_x", r_acc)

        # 2. /x channel phone -> auto
        _, r_ch, _ = plugin_manager.dispatch_command(owner_ctx, "/x", ["/x", "channel", "phone"], "/x channel phone", api)
        self.assertIn("`phone`", r_ch)
        _, r_ch2, _ = plugin_manager.dispatch_command(owner_ctx, "/x", ["/x", "channel", "auto"], "/x channel auto", api)
        self.assertIn("`auto`", r_ch2)

        # 3. /x login browser opens x.com/i/flow/login without touching passwords/CAPTCHA
        responses["desktop_ctl.py:open"] = "已打开：**Log in to X**\n- URL：`https://x.com/i/flow/login`\n[[IMAGE:/tmp/login.png]]"
        _, r_login_b, _ = plugin_manager.dispatch_command(
            owner_ctx, "/x", ["/x", "login", "browser"], "/x login browser", api
        )
        self.assertEqual(calls[-1], ("desktop_ctl.py", ["open", "https://x.com/i/flow/login", "--wait", "2.5"]))
        self.assertIn("noVNC", r_login_b)
        self.assertIn("切勿在聊天框发送密码", r_login_b)

        # 4. /x login phone captures phone screenshot
        responses["android_ctl.py:shot"] = "截屏完成\n[[IMAGE:/tmp/phone_login.png]]"
        _, r_login_p, _ = plugin_manager.dispatch_command(
            owner_ctx, "/x", ["/x", "login", "phone"], "/x login phone", api
        )
        self.assertEqual(calls[-1], ("android_ctl.py", ["shot"]))
        self.assertIn("/x verify phone", r_login_p)

        # 5. /x verify browser detects /i/flow/login (logged_out) vs logged-in home timeline
        plg._probe_channels_override = lambda _api, _cfg: {
            "browser_ready": True,
            "browser_x_tab_open": True,
            "browser_x_tab_url": "https://x.com/i/flow/login",
            "phone_ready": True,
        }
        responses["desktop_ctl.py:text"] = "Sign in to X\nPhone, email, or username"
        _, r_ver_out, _ = plugin_manager.dispatch_command(
            owner_ctx, "/x", ["/x", "verify", "browser"], "/x verify browser", api
        )
        self.assertIn("logged_out", r_ver_out)
        self.assertIn("browser_logged_in = False", r_ver_out)

        plg._probe_channels_override = lambda _api, _cfg: {
            "browser_ready": True,
            "browser_x_tab_open": True,
            "browser_x_tab_url": "https://x.com/home",
            "phone_ready": True,
        }
        responses["desktop_ctl.py:text"] = "Home / X\nFor you\nFollowing\n@demo_bot_x\nWhat is happening"
        _, r_ver_in, _ = plugin_manager.dispatch_command(
            owner_ctx, "/x", ["/x", "verify", "browser"], "/x verify browser", api
        )
        self.assertIn("logged_in", r_ver_in)
        self.assertIn("browser_logged_in = True", r_ver_in)
        self.assertIn("@demo_bot_x", r_ver_in)

        # 6. /x feed pauses cleanly on login wall
        responses["desktop_ctl.py:open"] = "已打开：**Log in to X**\n- URL：`https://x.com/i/flow/login`\n[[IMAGE:/tmp/wall.png]]"
        _, r_wall, t_wall = plugin_manager.dispatch_command(
            owner_ctx, "/x", ["/x", "feed", "browser"], "/x feed browser", api
        )
        self.assertEqual(t_wall, "X 需要重新登录")
        self.assertIn("已自动暂停浏览", r_wall)
        saved_wall = json.loads((self.base_dir / "x_browse" / "state.json").read_text(encoding="utf-8"))
        self.assertFalse(saved_wall["browser_logged_in"])

        # 7. /x search URL-encodes query cleanly
        responses["desktop_ctl.py:open"] = "已打开：**Search / X**\n- URL：`https://x.com/search?q=Rust+async+agent&src=typed_query`\n[[IMAGE:/tmp/s.png]]"
        responses["desktop_ctl.py:text"] = "Top\nLatest\nFor you\nRust async agent benchmark"
        _, r_search, _ = plugin_manager.dispatch_command(
            owner_ctx,
            "/x",
            ["/x", "search", "Rust", "async", "agent", "browser"],
            "/x search Rust async agent browser",
            api,
        )
        open_calls = [a for s, a in calls if s == "desktop_ctl.py" and a and a[0] == "open"]
        self.assertEqual(open_calls[-1][1], "https://x.com/search?q=Rust+async+agent&src=typed_query")
        self.assertIn("Rust async agent", r_search)

        # 8. /x likes & /x bookmarks + programmatic record_interaction
        plg.record_interaction(api, "like", "Rust 零拷贝解析超快", channel="browser")
        plg.record_interaction(api, "bookmark", "Android 无障碍控制指南", channel="phone")
        _, r_likes, _ = plugin_manager.dispatch_command(owner_ctx, "/x", ["/x", "likes"], "/x likes", api)
        _, r_bms, _ = plugin_manager.dispatch_command(owner_ctx, "/x", ["/x", "bookmarks"], "/x bookmarks", api)
        self.assertIn("Rust 零拷贝解析超快", r_likes)
        self.assertIn("Android 无障碍控制指南", r_bms)

    def test_lease_acquired_released_on_exception_and_never_clobbers_other_bot(self) -> None:
        observed_leases: list[dict | None] = []
        mode = {"action": "ok"}

        def _tool(script: str, args: list[str], timeout: int = 30) -> str:
            observed_leases.append(peripheral_trust.get_peripheral_lease("desktop", bus=group_bus))
            if mode["action"] == "raise":
                raise RuntimeError("browser_cdp_boom")
            if mode["action"] == "peer_takeover":
                # Simulate bot A's lease expiring and bot B acquiring desktop before bot A's finally runs
                peripheral_trust.release_peripheral_lease("desktop", bot_handle="agy", bus=group_bus)
                ok_b, _, _ = peripheral_trust.acquire_peripheral_lease(
                    "desktop", bot_handle="peer_bot", ttl_secs=120.0, priority="owner", bus=group_bus
                )
                assert ok_b
            return "已打开：**Home / X**\n- URL：`https://x.com/home`\n[[IMAGE:/tmp/home.png]]"

        peripheral_trust.grant_peripheral_trust("agy", bus=group_bus)
        peripheral_trust.grant_peripheral_trust("peer_bot", bus=group_bus)
        plg, api = self._load_x_browse(tool_runner=_tool)
        owner_ctx = self._ctx("oc_owner_dm", "p2p", "ou_owner_001", True)

        # Normal /x feed and /x search hold owner lease during tool run and release after
        plugin_manager.dispatch_command(owner_ctx, "/x", ["/x", "feed", "browser"], "/x feed browser", api)
        self.assertTrue(observed_leases)
        self.assertEqual(observed_leases[0]["bot_handle"], "agy")
        self.assertEqual(observed_leases[0]["priority"], "owner")
        self.assertIsNone(peripheral_trust.get_peripheral_lease("desktop", bus=group_bus))

        observed_leases.clear()
        plugin_manager.dispatch_command(
            owner_ctx, "/x", ["/x", "search", "ai", "browser"], "/x search ai browser", api
        )
        self.assertTrue(observed_leases)
        self.assertEqual(observed_leases[0]["bot_handle"], "agy")
        self.assertIsNone(peripheral_trust.get_peripheral_lease("desktop", bus=group_bus))

        # Exception inside run_tool_script STILL releases lease cleanly!
        mode["action"] = "raise"
        h_exc, r_exc, _ = plugin_manager.dispatch_command(
            owner_ctx, "/x", ["/x", "feed", "browser"], "/x feed browser", api
        )
        self.assertTrue(h_exc)
        self.assertIn("browser_cdp_boom", r_exc)
        self.assertIsNone(peripheral_trust.get_peripheral_lease("desktop", bus=group_bus))

        # Regression guard: finally release MUST pass bot_handle so it NEVER wipes peer_bot's active lease!
        mode["action"] = "peer_takeover"
        plugin_manager.dispatch_command(owner_ctx, "/x", ["/x", "feed", "browser"], "/x feed browser", api)
        remaining = peripheral_trust.get_peripheral_lease("desktop", bus=group_bus)
        self.assertIsNotNone(remaining, "x_browse finally block illegally wiped another bot's active lease!")
        assert remaining is not None
        self.assertEqual(remaining["bot_handle"], "peer_bot")
        peripheral_trust.release_peripheral_lease("desktop", bot_handle="peer_bot", bus=group_bus)

    def test_untrusted_bot_and_owner_rbac_blocking(self) -> None:
        calls: list[tuple[str, list[str]]] = []
        plg, api = self._load_x_browse(tool_runner=lambda s, a, timeout=30: (calls.append((s, a)) or "OK"))
        owner_ctx = self._ctx("oc_owner_dm", "p2p", "ou_owner_001", True)
        guest_ctx = self._ctx("oc_guest_dm", "p2p", "ou_guest_999", False)
        group_ctx = self._ctx("oc_grp_1", "group", "ou_owner_001", False)

        # 1. Guest & Group blocked by scope="owner"
        self.assertFalse(plugin_manager.dispatch_command(guest_ctx, "/x", ["/x", "status"], "/x status", api)[0])
        self.assertFalse(plugin_manager.dispatch_command(group_ctx, "/x", ["/x", "feed"], "/x feed", api)[0])
        self.assertEqual(plugin_manager.run_before_prompt(guest_ctx, "刷会儿X", api), "刷会儿X")
        self.assertEqual(plugin_manager.run_before_prompt(group_ctx, "刷会儿X", api), "刷会儿X")

        # 2. Untrusted (internal_only) bot gets NO prompt hint and is blocked on peripheral /x actions
        state.cfg["peripherals"] = {"access": "internal"}
        self.assertEqual(plugin_manager.run_before_prompt(owner_ctx, "刷会儿X", api), "刷会儿X")

        for sub_args in (["/x", "feed"], ["/x", "search", "rust"], ["/x", "login", "browser"], ["/x", "verify", "browser"]):
            handled, reply, title = plugin_manager.dispatch_command(
                owner_ctx, "/x", sub_args, " ".join(sub_args), api
            )
            self.assertTrue(handled)
            self.assertEqual(title, "外设权限受限")
            self.assertIn("internal_only", reply)
        self.assertEqual(calls, [])

    def test_authentic_tone_and_secret_scrubbing_preserves_profanity(self) -> None:
        plg, api = self._load_x_browse()
        owner_ctx = self._ctx("oc_owner_dm", "p2p", "ou_owner_001", True)

        # Default allow_profanity=True -> prompt explicitly allows natural profanity/slang
        p_raw = plugin_manager.run_before_prompt(owner_ctx, "看看 X", api)
        self.assertIn("允许带自然口语和随口脏话", p_raw)

        # Toggle /x tone clean -> persists & updates prompt
        _, r_clean, _ = plugin_manager.dispatch_command(owner_ctx, "/x", ["/x", "tone", "clean"], "/x tone clean", api)
        self.assertIn("礼貌克制", r_clean)
        p_clean = plugin_manager.run_before_prompt(owner_ctx, "看看 X", api)
        self.assertNotIn("允许带自然口语和随口脏话", p_clean)
        self.assertIn("礼貌克制", p_clean)

        # Toggle back /x tone raw
        _, r_raw, _ = plugin_manager.dispatch_command(owner_ctx, "/x", ["/x", "tone", "raw"], "/x tone raw", api)
        self.assertIn("自然口语", r_raw)

        # Secret scrubbing redacts sk-... & Bearer ... WITHOUT censoring casual profanity
        dirty = "卧槽这项目真牛逼，妈的太离谱了！泄露样例 sk-testsecretkey1234567890 和 Bearer tok_abcdef1234567890"
        entry = plg.record_interaction(api, "like", dirty, channel="browser")
        self.assertIn("卧槽", entry["summary"])
        self.assertIn("牛逼", entry["summary"])
        self.assertIn("妈的", entry["summary"])
        self.assertNotIn("sk-testsecretkey1234567890", entry["summary"])
        self.assertNotIn("tok_abcdef1234567890", entry["summary"])
        self.assertEqual(entry["summary"].count("[REDACTED]"), 2)

    def test_mobile_node_ast_discovers_x_browse_template(self) -> None:
        meta = mobile_node._parse_plugin_file_metadata(REPO_ROOT / "plugins" / "x_browse.example.py", "x_browse")
        self.assertEqual(meta["name"], "x_browse")
        self.assertEqual(meta["scope"], "owner")
        self.assertEqual(meta["commands"], ["/x"])
        self.assertTrue(meta["has_agent_instructions"])


if __name__ == "__main__":
    unittest.main()
