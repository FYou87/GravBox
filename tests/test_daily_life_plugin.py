import datetime
import json
import os
from pathlib import Path
import shutil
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
    state,
    workspace,
)
from gravbox.group_bus import group_bus  # noqa: E402
from gravbox.plugins import plugin_manager  # noqa: E402


class DailyLifePluginTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="gravbox_daily_ut_")
        root = Path(self.tmp.name)
        self.base_dir = root / "base"
        self.spaces_dir = root / "spaces"
        self.bus_db = root / "shared_bus" / "group_bus.db"
        self.base_dir.mkdir(parents=True)
        (self.base_dir / "media" / "inbox").mkdir(parents=True)
        (self.base_dir / "plugins").mkdir(parents=True)
        (self.base_dir / "config.json").write_text(
            json.dumps({
                "app_id": "cli_daily_001",
                "app_secret": "sec_daily_test",
                "backend": "agy",
                "owner_open_ids": ["ou_owner_111111"],
                "group_bus": {
                    "enabled": True,
                    "db_path": str(self.bus_db),
                    "bot_handle": "agy",
                    "max_hops": 3,
                    "context_messages": 10,
                    "feishu_history_sync": False,
                },
                "plugins": {
                    "config": {
                        "daily_life": {
                            "tz_offset_hours": 8,
                            "quiet_hours": "23:30-08:30",
                            "preset": "normal",
                            "min_interval_mins": 30,
                            "max_interval_mins": 60,
                            "trigger_probability": 1.0,
                            "min_idle_mins": 10,
                            "max_daily_events": 3,
                            "max_consecutive_idle_events": 2,
                            "min_delay_secs": 0.0,
                            "max_delay_secs": 0.0,
                            "auto_start_scheduler": False,
                        },
                        "autochat": {
                            "default_rounds": 3,
                            "min_delay_secs": 0.0,
                            "max_delay_secs": 0.0,
                            "cooldown_secs": 0.0,
                        },
                    }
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
        state.bot_name = "StarBot"
        state.contact_api_disabled = True
        state.chat_api_disabled = True
        state.chat_history_api_disabled = True
        state.api_client = None
        plugin_manager.reset()
        group_bus.reset()

        self._posix_patches: list = []
        if not IS_POSIX:
            state.guest_uid_gid = (988, 988)
            p_chown = mock.patch.object(os, "chown", create=True)
            p_chown.start()
            self._posix_patches.append(p_chown)

    def tearDown(self) -> None:
        plugin_manager.reset()
        group_bus.reset()
        for p in self._posix_patches:
            p.stop()
        for k, v in self.orig_attrs.items():
            setattr(state, k, v)
        self.tmp.cleanup()

    def _register_bots(self, chat_id: str) -> None:
        for handle, name in (("agy", "StarBot"), ("opencode", "WhaleBot"), ("zcode", "FoxBot")):
            state.cfg["group_bus"]["bot_handle"] = handle
            group_bus.heartbeat(name, handle, f"ou_bot_{handle}")
            group_bus.sync_bot_groups([chat_id], bot_handle=handle, replace=True)
        state.cfg["group_bus"]["bot_handle"] = "agy"

    def test_commands_natural_triggers_quiet_hours_idle_backoff_and_atomic_claim(self) -> None:
        shutil.copy2(REPO_ROOT / "plugins" / "daily_life.example.py", self.base_dir / "plugins" / "daily_life.py")
        api = commands.build_plugin_api()
        plugin_manager.load_all(api=api, force=True)
        plg = next(p for p in plugin_manager._plugins if p.name == "daily_life")

        cid = "oc_grp_daily01"
        self._register_bots(cid)
        _, ctx_g = workspace.build_request_context(cid, "group", "ou_owner_111111")
        assert ctx_g

        # 1. Natural-language parsing positives & negatives
        self.assertEqual(plg.parse_natural_intent("开启日常"), {"action": "on", "preset": ""})
        self.assertEqual(plg.parse_natural_intent("打开机器人日常 话痨"), {"action": "on", "preset": "high"})
        self.assertEqual(plg.parse_natural_intent("关闭日常模式"), {"action": "off"})
        self.assertEqual(plg.parse_natural_intent("来个日常"), {"action": "now"})
        self.assertEqual(plg.parse_natural_intent("整点日常冒泡吧"), {"action": "now"})
        self.assertIsNone(plg.parse_natural_intent("我的日常工作很多"))
        self.assertIsNone(plg.parse_natural_intent("今天日常太忙了"))

        # 2. `/daily` default off -> enable via `/daily on normal` & adjust quiet hours
        h0, r0, _ = commands.handle_builtin_command(ctx_g, "/daily")
        self.assertTrue(h0)
        self.assertIn("已关闭", r0)

        h1, r1, _ = commands.handle_builtin_command(ctx_g, "/daily on normal")
        self.assertTrue(h1)
        self.assertIn("已开启", r1)

        h_q, r_q, _ = commands.handle_builtin_command(ctx_g, "/daily quiet 23:00-08:00")
        self.assertTrue(h_q)
        self.assertIn("23:00-08:00", r_q)

        # 3. Quiet hours guard (02:00 UTC+8 MUST NOT fire!)
        tz8 = datetime.timezone(datetime.timedelta(hours=8))
        ts_night = datetime.datetime(2026, 12, 18, 2, 0, tzinfo=tz8).timestamp()
        st = plg._load_group_state(group_bus, cid, plg._cfg(api))
        st["next_fire_ts"] = ts_night - 60
        plg._save_group_state(group_bus, cid, st)
        self.assertEqual(plg.tick_once(api=api, now_override=ts_night), [])

        # 4. Active daytime (yesterday 15:00 UTC+8 so deliver_after <= real time.time()) -> fires ONCE!
        ts_day = datetime.datetime(2026, 12, 17, 15, 0, tzinfo=tz8).timestamp()
        st = plg._load_group_state(group_bus, cid, plg._cfg(api))
        st["next_fire_ts"] = ts_day - 10
        plg._save_group_state(group_bus, cid, st)

        with mock.patch("random.random", return_value=0.10):  # solo murmur (1 round) + prob pass
            fired1 = plg.tick_once(api=api, now_override=ts_day)
        self.assertEqual(fired1, [cid])
        # Second bot process ticking right after sees updated next_fire_ts -> 0 fires
        self.assertEqual(plg.tick_once(api=api, now_override=ts_day + 1), [])

        # Claim the enqueued spark and finish it so no banter is active
        claimed = None
        for cand in ("agy", "opencode", "zcode"):
            c = group_bus.claim_next_handoff(cand)
            if c:
                claimed = c
                break
        self.assertIsNotNone(claimed)
        assert claimed is not None
        self.assertEqual(claimed["from_bot"], "daily_life")
        self.assertEqual(claimed["mode"], "banter")
        self.assertTrue(claimed["root_msg_id"].startswith("daily_"))
        group_bus.finish_handoff(claimed["handoff_id"], ok=True)

        # 5. Fire 2nd idle spark -> hits max_consecutive_idle_events (2) -> 3rd tick MUST stay silent until a human speaks!
        st = plg._load_group_state(group_bus, cid, plg._cfg(api))
        st["next_fire_ts"] = ts_day + 3600
        plg._save_group_state(group_bus, cid, st)
        with mock.patch("random.random", return_value=0.10):
            fired2 = plg.tick_once(api=api, now_override=ts_day + 3605)
        self.assertEqual(fired2, [cid])
        for cand in ("agy", "opencode", "zcode"):
            c = group_bus.claim_next_handoff(cand)
            if c:
                group_bus.finish_handoff(c["handoff_id"], ok=True)

        # 3rd scheduled tick while still no human message -> blocked by idle_streak == 2!
        st = plg._load_group_state(group_bus, cid, plg._cfg(api))
        self.assertEqual(st["idle_streak"], 2)
        st["next_fire_ts"] = ts_day + 7200
        plg._save_group_state(group_bus, cid, st)
        with mock.patch("random.random", return_value=0.10):
            self.assertEqual(plg.tick_once(api=api, now_override=ts_day + 7205), [])

        # Human speaks in the group (at ts_day + 8000) -> idle_streak resets -> fires again after min_idle_mins!
        with mock.patch("time.time", return_value=ts_day + 8000):
            group_bus.record_message(cid, "om_human_wake", "ou_owner_111111", "Boss", "哈哈你们在聊啥", sender_kind="human")
        st = plg._load_group_state(group_bus, cid, plg._cfg(api))
        st["next_fire_ts"] = ts_day + 9000
        plg._save_group_state(group_bus, cid, st)
        with mock.patch("random.random", return_value=0.10):
            fired3 = plg.tick_once(api=api, now_override=ts_day + 9010)
        self.assertEqual(fired3, [cid])

        # Clean up & test `/daily off`
        h_off, r_off, _ = commands.handle_builtin_command(ctx_g, "/daily off")
        self.assertTrue(h_off)
        self.assertIn("已关闭", r_off)

    def test_standalone_multi_round_and_autochat_coexistence_no_double_queue(self) -> None:
        # Part A: Standalone daily_life (NO autochat.py) continues multi-round daily_* spark cleanly
        shutil.copy2(REPO_ROOT / "plugins" / "daily_life.example.py", self.base_dir / "plugins" / "daily_life.py")
        api = commands.build_plugin_api()
        plugin_manager.load_all(api=api, force=True)
        plg = next(p for p in plugin_manager._plugins if p.name == "daily_life")

        cid = "oc_grp_daily_chain"
        self._register_bots(cid)

        # Force 2-round spark via random mock
        with mock.patch("random.random", return_value=0.50), mock.patch("random.choice", side_effect=lambda seq: seq[0]):
            ok_f, _ = plg.trigger_group_spark(cid, api, manual=True)
        self.assertTrue(ok_f)

        claimed1 = None
        winner1 = ""
        for cand in ("agy", "opencode", "zcode"):
            state.cfg["group_bus"]["bot_handle"] = cand
            c = group_bus.claim_next_handoff(cand)
            if c:
                claimed1 = c
                winner1 = cand
                break
        self.assertIsNotNone(claimed1)
        assert claimed1 is not None
        self.assertEqual(claimed1["max_hops_cap"], 2)

        seen_prompts: list[str] = []
        sent: list[dict] = []

        def fake_agent(prompt, conv_id, req_ctx):
            seen_prompts.append(prompt)
            return True, f"{winner1} 随口冒个泡！", "c_d1"

        def fake_send(chat_id, reply_to, txt, **kw):
            sent.append({"txt": txt, "title": kw.get("title"), "plain": kw.get("prefer_plain_text")})
            return f"om_d_{len(sent)}"

        with mock.patch.object(app, "run_agent", side_effect=fake_agent), mock.patch.object(
            feishu_io, "send_reply", side_effect=fake_send
        ):
            app._execute_bus_handoff(claimed1)

        # Clean daily_life prompt header (never fake `@daily_life` peer!) and plain-text bubble!
        self.assertIn("[群聊随机日常冒泡 | 第 1/2 轮]", seen_prompts[0])
        self.assertNotIn("@daily_life", seen_prompts[0])
        self.assertTrue(sent[0]["plain"])
        self.assertIsNone(sent[0]["title"])

        # Exactly 1 hop-2 banter queued by standalone daily_life!
        pending_after_1 = []
        for cand in ("agy", "opencode", "zcode"):
            c = group_bus.claim_next_handoff(cand)
            if c:
                pending_after_1.append((cand, c))
        self.assertEqual(len(pending_after_1), 1)
        self.assertEqual(pending_after_1[0][1]["hop_count"], 2)
        group_bus.finish_handoff(pending_after_1[0][1]["handoff_id"], ok=True)

        # Part B: Coexistence with autochat.py -> STILL queues ONLY 1 hop-2 (zero double-enqueue!)
        shutil.copy2(REPO_ROOT / "plugins" / "autochat.example.py", self.base_dir / "plugins" / "autochat.py")
        plugin_manager.load_all(api=api, force=True)
        plg2 = next(p for p in plugin_manager._plugins if p.name == "daily_life")

        with mock.patch("random.random", return_value=0.50), mock.patch("random.choice", side_effect=lambda seq: seq[0]):
            ok_f2, _ = plg2.trigger_group_spark(cid, api, manual=True)
        self.assertTrue(ok_f2)

        claimed_co = None
        for cand in ("agy", "opencode", "zcode"):
            state.cfg["group_bus"]["bot_handle"] = cand
            c = group_bus.claim_next_handoff(cand)
            if c:
                claimed_co = c
                break
        assert claimed_co is not None
        with mock.patch.object(app, "run_agent", return_value=(True, "一起冒泡！", "c_d2")), mock.patch.object(
            feishu_io, "send_reply", side_effect=fake_send
        ):
            app._execute_bus_handoff(claimed_co)

        # Count ALL pending banter rows across all bots -> MUST BE EXACTLY 1 (never 2!)
        total_pending = 0
        for cand in ("agy", "opencode", "zcode"):
            while True:
                c = group_bus.claim_next_handoff(cand)
                if not c:
                    break
                total_pending += 1
                group_bus.finish_handoff(c["handoff_id"], ok=True)
        self.assertEqual(total_pending, 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
