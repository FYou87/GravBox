import datetime
import json
import logging
import os
from pathlib import Path
import shutil
import sys
import tempfile
import threading
import unittest
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from gravbox import mobile_node, peripheral_trust, state  # noqa: E402
from gravbox.group_bus import group_bus  # noqa: E402
from gravbox.plugins import PluginAPI, plugin_manager  # noqa: E402


class AutonomyPluginTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="gravbox_autonomy_ut_")
        root = Path(self.tmp.name)
        self.base_dir = root / "base"
        self.bus_db = root / "shared_bus" / "group_bus.db"
        self.base_dir.mkdir(parents=True)
        (self.base_dir / "plugins").mkdir(parents=True)
        (self.base_dir / "config.json").write_text(
            json.dumps(
                {
                    "app_id": "cli_autonomy_test",
                    "app_secret": "sec_autonomy_test",
                    "backend": "agy",
                    "owner_open_ids": ["ou_owner_001"],
                    "group_bus": {
                        "enabled": True,
                        "db_path": str(self.bus_db),
                        "bot_handle": "agy",
                    },
                    "plugins": {
                        "config": {
                            "autonomy": {
                                "enabled_by_default": False,
                                "tz_offset_hours": 8,
                                "daily_budget_points": 10,
                                "max_daily_actions": 5,
                                "max_daily_peer_chats": 3,
                                "max_daily_owner_shares": 1,
                                "min_owner_share_gap_mins": 60,
                                "min_idle_mins": 15,
                                "min_wake_mins": 10,
                                "max_wake_mins": 480,
                                "max_peer_chain_hops": 2,
                                "min_peer_chat_gap_mins": 5,
                                "auto_start_scheduler": False,
                            }
                        }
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
        self._env_keys = ("GRAVBOX_PERIPHERAL_ACCESS", "GRAVBOX_BOT_HANDLE", "GRAVBOX_GROUP_BUS_DB")
        self.orig_env = {k: os.environ.get(k) for k in self._env_keys}
        for k in self._env_keys:
            os.environ.pop(k, None)
        state.BASE_DIR = self.base_dir
        state.CONFIG_PATH = self.base_dir / "config.json"
        state.cfg = state.load_config()
        state.bot_name = "BotAlpha"
        with state.bg_tasks_lock:
            state.bg_tasks.clear()
        with state.chat_locks_guard:
            state._chat_locks.clear()
        plugin_manager.reset()
        group_bus.reset()
        with peripheral_trust._mem_lease_lock:
            peripheral_trust._mem_leases.clear()

        self.sent_replies: list[tuple[str, str, str]] = []

    def tearDown(self) -> None:
        plugin_manager.reset()
        group_bus.reset()
        with peripheral_trust._mem_lease_lock:
            peripheral_trust._mem_leases.clear()
        with state.bg_tasks_lock:
            state.bg_tasks.clear()
        with state.chat_locks_guard:
            state._chat_locks.clear()
        for k, v in self.orig_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        for k, v in self.orig_attrs.items():
            setattr(state, k, v)
        self.tmp.cleanup()

    def _make_api(self, base_dir: Path | None = None, config_override: dict | None = None) -> PluginAPI:
        eff_base = base_dir or self.base_dir

        def _get_cfg(name: str) -> dict:
            if name != "autonomy":
                return {}
            base = dict((state.cfg.get("plugins") or {}).get("config", {}).get("autonomy") or {})
            if config_override:
                base.update(config_override)
            return base

        def _send_reply(chat_id: str, reply_to: str, text: str, **kwargs) -> str:
            self.sent_replies.append((chat_id, reply_to, text))
            return "om_sent_1"

        return PluginAPI(
            base_dir=eff_base,
            logger=logging.getLogger("gravbox.test.autonomy"),
            run_tool_script=lambda script, args, timeout=30: "",
            get_session_model=lambda ctx: None,
            send_reply=_send_reply,
            spawn_subagent=lambda *a, **kw: (True, "bg_1", "ok"),
            get_plugin_config=_get_cfg,
            group_bus=group_bus,
        )

    def _load_autonomy(self, config_override: dict | None = None):
        shutil.copy2(REPO_ROOT / "plugins" / "autonomy.example.py", self.base_dir / "plugins" / "autonomy.py")
        api = self._make_api(config_override=config_override)
        plugin_manager.load_all(api=api, force=True)
        plg = next(p for p in plugin_manager._plugins if p.name == "autonomy")
        plg._probe_peripherals_override = lambda _api, _cfg: {
            "desktop_ready": True,
            "desktop_reason": "CDP 127.0.0.1:9222 在线",
            "phone_ready": True,
            "phone_reason": "测试手机在线",
            "phone_battery": 85,
            "phone_paused": False,
        }
        return plg, api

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

    def test_self_determined_timing_and_safe_clamping(self) -> None:
        plg, api = self._load_autonomy()
        owner_ctx = self._ctx("oc_owner_dm", "p2p", "ou_owner_001", True)
        h, reply, _ = plugin_manager.dispatch_command(owner_ctx, "/life", ["/life", "on"], "/life on", api)
        self.assertTrue(h)
        self.assertIn("已开启", reply)

        t0 = datetime.datetime(2026, 12, 27, 14, 0, tzinfo=datetime.timezone(datetime.timedelta(hours=8))).timestamp()

        # 1. Bot chooses its own wake interval (75 mins)
        plg._llm_runner_override = lambda prompt: (
            True,
            '[[LIFE_PLAN:{"summary":"刷了会儿技术时间线","mood":"轻松","energy_delta":-5,'
            '"liked":["Rust 异步调度分享"],"bookmarked":["开源 Agent 架构笔记"],'
            '"next_activity":"web_study","next_wake_mins":75,"next_reason":"过一小时再看看更新"}]]',
        )
        res1 = plg.run_cycle(api=api, requested_activity="browse_x", manual=True, now_override=t0)
        self.assertTrue(res1["ok"])
        self.assertEqual(res1["next_wake_mins"], 75.0)
        self.assertEqual(res1["next_activity"], "web_study")

        # 2. Automatic tick 30 mins later stays asleep until bot's self-chosen wake time
        res_sleep = plg.run_cycle(api=api, manual=False, now_override=t0 + 30 * 60)
        self.assertTrue(res_sleep["skipped"])
        self.assertEqual(res_sleep["reason"], "sleeping_until_next_wake")

        # 3. Hallucinated tiny/huge wake times are clamped safely to [min_wake_mins=10, max_wake_mins=480]
        plg._llm_runner_override = lambda prompt: (
            True,
            '[[LIFE_PLAN:{"summary":"极短测试","mood":"精神","energy_delta":0,"liked":[],"bookmarked":[],'
            '"next_activity":"journal_reflect","next_wake_mins":1,"next_reason":"立刻再来"}]]',
        )
        res_low = plg.run_cycle(api=api, manual=False, now_override=t0 + 76 * 60)
        self.assertFalse(res_low["skipped"])
        self.assertEqual(res_low["next_wake_mins"], 10.0)

        plg._llm_runner_override = lambda prompt: (
            True,
            '[[LIFE_PLAN:{"summary":"超长测试","mood":"犯困","energy_delta":5,"liked":[],"bookmarked":[],'
            '"next_activity":"rest_sleep","next_wake_mins":9999,"next_reason":"冬眠"}]]',
        )
        res_hi = plg.run_cycle(api=api, manual=True, now_override=t0 + 90 * 60)
        self.assertEqual(res_hi["next_wake_mins"], 480.0)

    def test_dual_layer_quota_downgrade_hard_stop_and_day_rollover(self) -> None:
        plg, api = self._load_autonomy(
            config_override={"daily_budget_points": 4, "max_daily_actions": 5}
        )
        owner_ctx = self._ctx("oc_owner_dm", "p2p", "ou_owner_001", True)
        plugin_manager.dispatch_command(owner_ctx, "/life", ["/life", "on"], "/life on", api)

        t0 = datetime.datetime(2026, 12, 27, 15, 0, tzinfo=datetime.timezone(datetime.timedelta(hours=8))).timestamp()
        seen_prompts: list[str] = []

        def _fake_llm(prompt: str):
            seen_prompts.append(prompt)
            return (
                True,
                '[[LIFE_PLAN:{"summary":"看了几个开源项目动态","mood":"专注","energy_delta":-4,'
                '"liked":["项目A"],"bookmarked":["项目B"],"next_activity":"play_phone","next_wake_mins":20,"next_reason":"继续逛"}]]',
            )

        plg._llm_runner_override = _fake_llm

        # Step 1: play_phone costs 3 pts -> remaining 1 pt (enters low-budget telemetry!)
        r1 = plg.run_cycle(api=api, requested_activity="play_phone", manual=True, now_override=t0)
        self.assertEqual(r1["activity"], "play_phone")
        self.assertEqual(r1["cost"], 3)
        self.assertEqual(r1["daily_points_used"], 3)
        self.assertIn("剩余 **1/4 点**", seen_prompts[-1])
        self.assertIn("省电控额模式", seen_prompts[-1])

        # Step 2: play_phone (3 pts) exceeds remaining 1 pt -> auto-downgrades to journal_reflect (1 pt)
        r2 = plg.run_cycle(api=api, requested_activity="play_phone", manual=True, now_override=t0 + 25 * 60)
        self.assertEqual(r2["activity"], "journal_reflect")
        self.assertEqual(r2["cost"], 1)
        self.assertEqual(r2["daily_points_used"], 4)
        self.assertIn("自动降级", r2["summary"])

        # Step 3: Budget now 4/4 -> HARD STOP! LLM must NOT be called!
        calls_before = len(seen_prompts)
        r3 = plg.run_cycle(api=api, requested_activity="browse_x", manual=True, now_override=t0 + 50 * 60)
        self.assertEqual(len(seen_prompts), calls_before)
        self.assertEqual(r3["activity"], "rest_sleep")
        self.assertEqual(r3["cost"], 0)
        self.assertEqual(r3["reason"], "budget_exhausted")

        # Step 4: Next day rollover automatically finalizes yesterday's `## 今日小结` and resets counters
        t_next_day = datetime.datetime(
            2026, 12, 28, 9, 0, tzinfo=datetime.timezone(datetime.timedelta(hours=8))
        ).timestamp()
        r4 = plg.run_cycle(api=api, requested_activity="browse_x", manual=True, now_override=t_next_day)
        self.assertTrue(r4["ok"])
        self.assertEqual(r4["daily_points_used"], 2)
        yesterday_md = (self.base_dir / "life_diary" / "2026-12-27.md").read_text(encoding="utf-8")
        self.assertIn("## 今日小结", yesterday_md)
        self.assertIn("项目A", yesterday_md)
        self.assertIn("项目B", yesterday_md)

        # Step 5: Live `/life budget 25 12 5` updates caps persistently
        h, b_reply, _ = plugin_manager.dispatch_command(
            owner_ctx, "/life", ["/life", "budget", "25", "12", "5"], "/life budget 25 12 5", api
        )
        self.assertTrue(h)
        self.assertIn("25 点", b_reply)
        self.assertIn("12 次活动", b_reply)
        self.assertIn("5 次伙伴交流", b_reply)

    def test_likes_bookmarks_diary_and_secret_scrubbing(self) -> None:
        plg, api = self._load_autonomy()
        owner_ctx = self._ctx("oc_owner_dm", "p2p", "ou_owner_001", True)
        t0 = datetime.datetime(2026, 12, 27, 16, 30, tzinfo=datetime.timezone(datetime.timedelta(hours=8))).timestamp()

        plg._llm_runner_override = lambda prompt: (
            True,
            '[[LIFE_PLAN:{"summary":"在 X 刷到超棒的 Rust 教程，顺手避开了 sk-supersecretkey1234567890 泄露样例",'
            '"mood":"开心","energy_delta":-3,'
            '"liked":["Rust 零拷贝解析技巧","极简 UI 动效合集"],'
            '"bookmarked":["Android 无障碍自动化避坑指南"],'
            '"next_activity":"journal_reflect","next_wake_mins":60,"next_reason":"晚点整理笔记"}]]',
        )
        res = plg.run_cycle(api=api, requested_activity="browse_x", manual=True, now_override=t0)
        self.assertTrue(res["ok"])

        md_text = (self.base_dir / "life_diary" / "2026-12-27.md").read_text(encoding="utf-8")
        self.assertIn("👍 点赞：Rust 零拷贝解析技巧；极简 UI 动效合集", md_text)
        self.assertIn("⭐ 收藏：Android 无障碍自动化避坑指南", md_text)
        self.assertNotIn("sk-supersecretkey1234567890", md_text)
        self.assertIn("[REDACTED]", md_text)

        ledger = json.loads((self.base_dir / "life_diary" / "2026-12-27.json").read_text(encoding="utf-8"))
        self.assertEqual(len(ledger["liked"]), 2)
        self.assertEqual(len(ledger["bookmarked"]), 1)

        _, diary_out, _ = plugin_manager.dispatch_command(
            owner_ctx, "/life", ["/life", "diary", "2026-12-27"], "/life diary 2026-12-27", api
        )
        self.assertIn("Rust 零拷贝解析技巧", diary_out)

        _, sum_out, _ = plugin_manager.dispatch_command(
            owner_ctx, "/life", ["/life", "summary", "2026-12-27"], "/life summary 2026-12-27", api
        )
        self.assertIn("点赞 2 条", sum_out)
        self.assertIn("收藏 1 条", sum_out)

    def test_peer_bot_exchange_mutual_quota_and_hop_cap(self) -> None:
        # Register sibling bots on shared group_bus
        group_bus.heartbeat("BotAlpha", "agy")
        state.cfg["group_bus"]["bot_handle"] = "opencode"
        group_bus.heartbeat("BotBeta", "opencode")
        state.cfg["group_bus"]["bot_handle"] = "agy"

        plg_a, api_a = self._load_autonomy()
        t0 = datetime.datetime(2026, 12, 27, 17, 0, tzinfo=datetime.timezone(datetime.timedelta(hours=8))).timestamp()

        # Bot A sends a message to registered peer @opencode during browse_x (2 + 1 extra peer pt = 3 pts)
        plg_a._llm_runner_override = lambda prompt: (
            True,
            '[[LIFE_PLAN:{"summary":"逛到个新框架顺便跟 @opencode 聊一句","mood":"兴奋","energy_delta":-2,'
            '"liked":[],"bookmarked":[],"next_activity":"rest_sleep","next_wake_mins":60,"next_reason":"歇会儿",'
            '"peer_bot_message":{"target_bot":"opencode","message":"刚看到一个超轻量的状态机写法，你觉得咋样？"}}]]',
        )
        res_a = plg_a.run_cycle(api=api_a, requested_activity="browse_x", manual=True, now_override=t0)
        self.assertTrue(res_a["ok"])
        self.assertTrue(res_a["peer_delivered"])
        self.assertEqual(res_a["daily_points_used"], 3)  # 2 (browse_x) + 1 (extra peer_bot_chat)

        # Switch active bot handle to Bot B (@opencode) with its own base_dir & own quota
        state.cfg["group_bus"]["bot_handle"] = "opencode"
        state.bot_name = "BotBeta"
        base_b = self.base_dir.parent / "base_b"
        base_b.mkdir(parents=True)
        api_b = self._make_api(base_dir=base_b, config_override={"enabled_by_default": True, "daily_budget_points": 5})
        plg_b = plg_a.__class__()
        plg_b._probe_peripherals_override = plg_a._probe_peripherals_override

        # Put Bot B asleep until t0 + 120m -> unread inbox wakes Bot B early because Bot B has quota!
        cfg_b = plg_b._cfg(api_b)
        st_b = plg_b._load_state(api_b, cfg_b, now=t0)
        st_b["enabled"] = True
        st_b["next_wake_ts"] = t0 + 120 * 60
        plg_b._save_state(api_b, st_b)

        seen_b_prompts: list[str] = []

        def _fake_b_llm(prompt: str):
            seen_b_prompts.append(prompt)
            return (
                True,
                '[[LIFE_PLAN:{"summary":"回复了 @agy 的架构想法","mood":"愉快","energy_delta":-1,'
                '"liked":[],"bookmarked":[],"next_activity":"rest_sleep","next_wake_mins":90,"next_reason":"聊完歇会",'
                '"peer_bot_message":{"target_bot":"agy","message":"确实简洁，回头我也试试！"}}]]',
            )

        plg_b._llm_runner_override = _fake_b_llm
        res_b = plg_b.run_cycle(api=api_b, manual=False, now_override=t0 + 60)
        self.assertTrue(res_b["ok"])
        self.assertFalse(res_b["skipped"])
        self.assertEqual(res_b["activity"], "peer_bot_chat")
        self.assertEqual(res_b["daily_points_used"], 1)  # Bot B paid its OWN quota!
        self.assertTrue(res_b["peer_delivered"])
        self.assertIn("超轻量的状态机写法", seen_b_prompts[0])

        # Switch back to Bot A: Bot B's reply is hop=2 (== max_peer_chain_hops=2).
        # If Bot A tries to reply again (hop=3), hard anti-loop guard MUST block it!
        state.cfg["group_bus"]["bot_handle"] = "agy"
        state.bot_name = "BotAlpha"
        plg_a._llm_runner_override = lambda prompt: (
            True,
            '[[LIFE_PLAN:{"summary":"收到了 @opencode 的回复","mood":"开心","energy_delta":0,'
            '"liked":[],"bookmarked":[],"next_activity":"rest_sleep","next_wake_mins":60,"next_reason":"结束对话",'
            '"peer_bot_message":{"target_bot":"opencode","message":"哈哈好的那我们继续聊第三轮"}}]]',
        )
        res_a2 = plg_a.run_cycle(api=api_a, requested_activity="peer_bot_chat", manual=True, now_override=t0 + 600)
        self.assertTrue(res_a2["ok"])
        self.assertFalse(res_a2["peer_delivered"])
        self.assertIn("防循环上限", res_a2["peer_note"])

        # Also verify: if Bot B has exhausted its OWN budget, unread peer mail must NOT wake Bot B or call LLM!
        state.cfg["group_bus"]["bot_handle"] = "agy"
        ok_m, _ = plg_a._deliver_peer_message(
            api_a, plg_a._cfg(api_a), plg_a._load_state(api_a, plg_a._cfg(api_a), now=t0 + 900),
            "opencode", "晚上好呀", hop=1, now=t0 + 900, manual=True
        )
        self.assertTrue(ok_m)

        state.cfg["group_bus"]["bot_handle"] = "opencode"
        st_b2 = plg_b._load_state(api_b, cfg_b, now=t0 + 900)
        st_b2["daily_points_used"] = 5  # Bot B's own 5/5 budget exhausted!
        st_b2["next_wake_ts"] = t0 + 3600
        plg_b._save_state(api_b, st_b2)
        b_calls_before = len(seen_b_prompts)
        res_b_broke = plg_b.run_cycle(api=api_b, manual=False, now_override=t0 + 960)
        self.assertTrue(res_b_broke["skipped"])
        self.assertEqual(res_b_broke["reason"], "sleeping_until_next_wake")
        self.assertEqual(len(seen_b_prompts), b_calls_before)

    def test_stranger_isolation_forbidden_apps_owner_share_and_rbac(self) -> None:
        plg, api = self._load_autonomy()
        owner_ctx = self._ctx("oc_owner_dm", "p2p", "ou_owner_001", True)
        guest_ctx = self._ctx("oc_guest_dm", "p2p", "ou_stranger_999", False)
        group_ctx = self._ctx("oc_group_1", "group", "ou_stranger_999", False)

        # 1. Guest & Group CANNOT invoke `/life`
        self.assertFalse(plugin_manager.dispatch_command(guest_ctx, "/life", ["/life"], "/life", api)[0])
        self.assertFalse(plugin_manager.dispatch_command(group_ctx, "/life", ["/life"], "/life", api)[0])

        # 2. Forbidden messaging/payment/private apps are hard-rejected in `/life apps set`
        h, apps_reply, _ = plugin_manager.dispatch_command(
            owner_ctx,
            "/life",
            ["/life", "apps", "set", "X,WeChat,支付宝,Bilibili,Telegram,短信,抖音,招商银行,相册"],
            "/life apps set X,WeChat,支付宝,Bilibili,Telegram,短信,抖音,招商银行,相册",
            api,
        )
        self.assertTrue(h)
        self.assertIn("X、Bilibili、抖音", apps_reply)
        self.assertIn("已自动拦截敏感/通讯类 App", apps_reply)
        self.assertIn("WeChat", apps_reply)
        self.assertIn("支付宝", apps_reply)

        # 3. Attempting to message an unregistered stranger via peer_bot_message is BLOCKED
        tz8 = datetime.timezone(datetime.timedelta(hours=8))
        t0 = datetime.datetime.now(tz8).replace(hour=18, minute=0, second=0, microsecond=0).timestamp()
        plugin_manager.dispatch_command(owner_ctx, "/life", ["/life", "on"], "/life on", api)
        # Anchor initial wake timestamp to deterministic t0 so the test never drifts with wall-clock dates
        st_tmp = plg._load_state(api, plg._cfg(api))
        st_tmp["next_wake_ts"] = t0 + 5 * 60
        plg._save_state(api, st_tmp)
        plg._llm_runner_override = lambda prompt: (
            True,
            '[[LIFE_PLAN:{"summary":"刷到了有趣新闻","mood":"好奇","energy_delta":-2,'
            '"liked":["开源周报"],"bookmarked":[],"next_activity":"rest_sleep","next_wake_mins":30,"next_reason":"歇会儿",'
            '"peer_bot_message":{"target_bot":"random_human_stranger","message":"你好陌生人"},'
            '"share_with_owner":"刚刷到个你可能感兴趣的新工具！"}]]',
        )
        # First auto tick after initial_wake_mins (5m)
        res = plg.run_cycle(api=api, manual=False, now_override=t0 + 10 * 60)
        self.assertTrue(res["ok"])
        self.assertFalse(res["peer_delivered"])
        self.assertIn("严禁联系外部/陌生人类", res["peer_note"])

        # Owner share went ONLY to verified `oc_owner_dm`, capped at 1/day
        self.assertTrue(res["owner_shared"])
        self.assertEqual(len(self.sent_replies), 1)
        self.assertEqual(self.sent_replies[0][0], "oc_owner_dm")

        # 4. Private life status injects into Owner p2p prompt ONLY, NEVER Guest/Group!
        p_owner = plg.on_before_prompt(owner_ctx, "你刚在干嘛？", api)
        p_guest = plg.on_before_prompt(guest_ctx, "你刚在干嘛？", api)
        p_group = plg.on_before_prompt(group_ctx, "你刚在干嘛？", api)
        self.assertIn("[当前自主闲暇状态", p_owner)
        self.assertIn("开源周报", p_owner)
        self.assertEqual(p_guest, "你刚在干嘛？")
        self.assertEqual(p_group, "你刚在干嘛？")

        # 5. Stray [[LIFE_PLAN:...]] stripped in on_after_reply
        cleaned = plg.on_after_reply(owner_ctx, '嗨！[[LIFE_PLAN:{"summary":"leak"}]]', api)
        self.assertEqual(cleaned, "嗨！")

    def test_idle_gating_respects_busy_tasks_locks_and_user_activity(self) -> None:
        plg, api = self._load_autonomy()
        owner_ctx = self._ctx("oc_owner_dm", "p2p", "ou_owner_001", True)
        t0 = datetime.datetime(2026, 12, 27, 19, 0, tzinfo=datetime.timezone(datetime.timedelta(hours=8))).timestamp()

        # Disabled by default -> skipped
        self.assertEqual(plg.run_cycle(api=api, manual=False, now_override=t0)["reason"], "disabled")

        plugin_manager.dispatch_command(owner_ctx, "/life", ["/life", "on"], "/life on", api)

        # User recently active -> skipped
        plg._last_user_activity_ts = t0
        r_recent = plg.run_cycle(api=api, manual=False, now_override=t0 + 5 * 60)
        self.assertEqual(r_recent["reason"], "user_recently_active")

        # Active background task -> skipped
        plg._last_user_activity_ts = t0 - 3600
        with state.bg_tasks_lock:
            state.bg_tasks["bg_1"] = state.BackgroundTask(
                task_id="bg_1",
                session_key="s1",
                chat_id="oc_owner_dm",
                chat_type="p2p",
                sender_open_id="ou_owner_001",
                sender_label="Owner",
                reply_to_msg_id="",
                is_owner_p2p=True,
                prompt="build",
                summary="build",
                model="default",
                status="running",
            )
        r_bg = plg.run_cycle(api=api, manual=False, now_override=t0 + 10 * 60)
        self.assertTrue(r_bg["reason"].startswith("host_busy:"))
        with state.bg_tasks_lock:
            state.bg_tasks.clear()

        # Active foreground session lock -> skipped
        lk = state.get_session_lock("s_active")
        lk.acquire()
        try:
            r_lk = plg.run_cycle(api=api, manual=False, now_override=t0 + 10 * 60)
            self.assertTrue(r_lk["reason"].startswith("host_busy:"))
        finally:
            lk.release()

    def test_mobile_node_ast_discovers_autonomy_template(self) -> None:
        meta = mobile_node._parse_plugin_file_metadata(REPO_ROOT / "plugins" / "autonomy.example.py", "autonomy")
        self.assertEqual(meta["name"], "autonomy")
        self.assertEqual(meta["scope"], "owner")
        self.assertEqual(meta["commands"], ["/life"])
        self.assertIn("自主闲暇生活", meta["description"])
        self.assertTrue(meta["has_agent_instructions"])

    def test_nine_state_living_rhythm_circadian_bfs_coercion_energy_and_low_power(self) -> None:
        plg, api = self._load_autonomy(
            config_override={"daily_budget_points": 20, "max_daily_actions": 12, "min_idle_mins": 15}
        )
        owner_ctx = self._ctx("oc_owner_dm", "p2p", "ou_owner_001", True)
        tz = datetime.timezone(datetime.timedelta(hours=8))

        # 1. Start in `sleeping` at 04:30 (deep_night); verify on_before_prompt -> busy_with_owner
        t_night = datetime.datetime(2026, 12, 27, 4, 30, tzinfo=tz).timestamp()
        cfg = plg._cfg(api)
        st0 = plg._load_state(api, cfg, now=t_night)
        st0["enabled"] = True
        st0["life_state"] = "sleeping"
        st0["next_wake_ts"] = t_night + 120 * 60
        plg._save_state(api, st0)

        with mock.patch("time.time", return_value=t_night + 60):
            plg.on_before_prompt(owner_ctx, "醒醒干活啦", api)
        st_busy = plg._load_state(api, cfg, now=t_night + 60)
        self.assertEqual(st_busy["life_state"], "busy_with_owner")
        self.assertEqual(st_busy["pre_busy_state"], "sleeping")

        # Post-idle recovery after min_idle_mins (15m): transitions naturally out of busy_with_owner
        r_rec = plg.run_cycle(api=api, manual=False, now_override=t_night + 25 * 60)
        self.assertTrue(r_rec["skipped"])
        self.assertEqual(r_rec["reason"], "sleeping_until_next_wake")
        self.assertEqual(r_rec["prev_life_state"], "busy_with_owner")
        self.assertEqual(r_rec["life_state"], "winding_down")

        # 2. Full circadian chain: sleeping -> waking_up -> active_browsing -> socializing -> napping -> winding_down -> sleeping
        # Reset cleanly to `sleeping` at 06:00 (dawn)
        t_0600 = datetime.datetime(2026, 12, 27, 6, 0, tzinfo=tz).timestamp()
        st = plg._load_state(api, cfg, now=t_0600)
        st["life_state"] = "sleeping"
        st["energy"] = 85
        plg._save_state(api, st)

        def _plan_for(next_state: str, act: str = "web_study", energy_delta: int = -3):
            return lambda _prompt: (
                True,
                json.dumps(
                    {
                        "summary": f"切入 {next_state}",
                        "mood": "自在",
                        "energy_delta": energy_delta,
                        "liked": [],
                        "bookmarked": [],
                        "next_state": next_state,
                        "next_activity": act,
                        "next_wake_mins": 30,
                        "next_reason": f"节律流转至 {next_state}",
                    },
                    ensure_ascii=False,
                ),
            )

        # Invalid direct jump: sleeping -> active_browsing MUST coerce via BFS to waking_up!
        plg._llm_runner_override = _plan_for("active_browsing")
        r_wake = plg.run_cycle(api=api, requested_activity="journal_reflect", manual=True, now_override=t_0600)
        self.assertEqual(r_wake["prev_life_state"], "sleeping")
        self.assertEqual(r_wake["life_state"], "waking_up")
        self.assertEqual(r_wake["circadian_phase"], "dawn")

        # waking_up -> active_browsing (09:00 morning)
        t_0900 = datetime.datetime(2026, 12, 27, 9, 0, tzinfo=tz).timestamp()
        plg._llm_runner_override = _plan_for("active_browsing")
        r_act = plg.run_cycle(api=api, requested_activity="browse_x", manual=True, now_override=t_0900)
        self.assertEqual(r_act["life_state"], "active_browsing")
        self.assertEqual(r_act["circadian_phase"], "morning")

        # active_browsing -> socializing (12:30 midday)
        t_1230 = datetime.datetime(2026, 12, 27, 12, 30, tzinfo=tz).timestamp()
        plg._llm_runner_override = _plan_for("socializing")
        r_soc = plg.run_cycle(api=api, requested_activity="peer_bot_chat", manual=True, now_override=t_1230)
        self.assertEqual(r_soc["life_state"], "socializing")
        self.assertEqual(r_soc["circadian_phase"], "midday")

        # socializing -> napping (13:30 midday)
        t_1330 = datetime.datetime(2026, 12, 27, 13, 30, tzinfo=tz).timestamp()
        plg._llm_runner_override = _plan_for("napping")
        r_nap = plg.run_cycle(api=api, requested_activity="rest_sleep", manual=True, now_override=t_1330)
        self.assertEqual(r_nap["life_state"], "napping")

        # napping -> active_browsing -> invalid jump to sleeping at 22:15 (late_night) coerces via BFS to winding_down!
        t_1600 = datetime.datetime(2026, 12, 27, 16, 0, tzinfo=tz).timestamp()
        plg._llm_runner_override = _plan_for("active_browsing")
        self.assertEqual(
            plg.run_cycle(api=api, requested_activity="web_study", manual=True, now_override=t_1600)["life_state"],
            "active_browsing",
        )
        t_2215 = datetime.datetime(2026, 12, 27, 22, 15, tzinfo=tz).timestamp()
        plg._llm_runner_override = _plan_for("sleeping")
        r_wind = plg.run_cycle(api=api, requested_activity="journal_reflect", manual=True, now_override=t_2215)
        self.assertEqual(r_wind["circadian_phase"], "late_night")
        self.assertEqual(r_wind["life_state"], "winding_down")

        # winding_down -> sleeping (23:15 late_night)
        t_2315 = datetime.datetime(2026, 12, 27, 23, 15, tzinfo=tz).timestamp()
        r_sleep = plg.run_cycle(api=api, requested_activity="rest_sleep", manual=True, now_override=t_2315)
        self.assertEqual(r_sleep["life_state"], "sleeping")

        # 3. Low energy (<= 20) nudges rest (napping during daytime)
        t_1500 = datetime.datetime(2026, 12, 27, 15, 0, tzinfo=tz).timestamp()
        st_low_e = plg._load_state(api, cfg, now=t_1500)
        st_low_e["life_state"] = "active_browsing"
        st_low_e["energy"] = 18
        plg._save_state(api, st_low_e)
        plg._llm_runner_override = _plan_for("active_browsing", energy_delta=0)
        r_tired = plg.run_cycle(api=api, requested_activity="journal_reflect", manual=True, now_override=t_1500)
        self.assertEqual(r_tired["life_state"], "napping")

        # 4. Budget exhaustion transitions directly to low_power without calling LLM
        st_ex = plg._load_state(api, cfg, now=t_1500 + 600)
        st_ex["daily_points_used"] = 20
        plg._save_state(api, st_ex)
        llm_called = {"n": 0}
        plg._llm_runner_override = lambda _p: (llm_called.__setitem__("n", llm_called["n"] + 1) or (True, "{}"))
        r_lp = plg.run_cycle(api=api, requested_activity="web_study", manual=True, now_override=t_1500 + 600)
        self.assertEqual(llm_called["n"], 0)
        self.assertEqual(r_lp["reason"], "budget_exhausted")
        self.assertEqual(r_lp["life_state"], "low_power")

        # 5. Verify /life rhythm output and persisted state_transitions across state.json, YYYY-MM-DD.json & YYYY-MM-DD.md
        with mock.patch("time.time", return_value=t_1500 + 900):
            h_ry, ry_out, _ = plugin_manager.dispatch_command(
                owner_ctx, "/life", ["/life", "rhythm"], "/life rhythm", api
            )
        self.assertTrue(h_ry)
        self.assertIn("作息状态与昼夜节律", ry_out)
        self.assertIn("low_power", ry_out)
        self.assertIn("今日状态流转时间线", ry_out)

        st_disk = json.loads((self.base_dir / "life_diary" / "state.json").read_text(encoding="utf-8"))
        ledger = json.loads((self.base_dir / "life_diary" / "2026-12-27.json").read_text(encoding="utf-8"))
        md_text = (self.base_dir / "life_diary" / "2026-12-27.md").read_text(encoding="utf-8")
        self.assertTrue(st_disk["state_transitions"])
        self.assertGreaterEqual(len(ledger["state_transitions"]), 6)
        self.assertIn("状态流转", md_text)

    def test_peripheral_trust_commands_internal_downgrade_idle_leases_and_gateway_get_probe(self) -> None:
        # Register 2 sibling bots on shared group_bus
        group_bus.heartbeat("BotAlpha", "agy")
        state.cfg["group_bus"]["bot_handle"] = "opencode"
        group_bus.heartbeat("BotBeta", "opencode")
        state.cfg["group_bus"]["bot_handle"] = "agy"

        plg, api = self._load_autonomy()
        owner_ctx = self._ctx("oc_owner_dm", "p2p", "ou_owner_001", True)
        t0 = datetime.datetime(2026, 12, 27, 14, 0, tzinfo=datetime.timezone(datetime.timedelta(hours=8))).timestamp()

        # 1. `/life trust list`, `add`, `remove`
        h_ls, r_ls, _ = plugin_manager.dispatch_command(
            owner_ctx, "/life", ["/life", "trust", "list"], "/life trust list", api
        )
        self.assertTrue(h_ls)
        self.assertIn("🔒 仅内部 Bot", r_ls)

        _, r_add_a, _ = plugin_manager.dispatch_command(
            owner_ctx, "/life", ["/life", "trust", "add", "agy"], "/life trust add agy", api
        )
        self.assertIn("🔓", r_add_a)
        _, r_add_b, _ = plugin_manager.dispatch_command(
            owner_ctx, "/life", ["/life", "trust", "add", "opencode"], "/life trust add opencode", api
        )
        self.assertIn("@opencode", r_add_b)
        _, r_rm_a, _ = plugin_manager.dispatch_command(
            owner_ctx, "/life", ["/life", "trust", "remove", "agy"], "/life trust remove agy", api
        )
        self.assertIn("已撤销", r_rm_a)

        # 2. Untrusted (`agy` revoked) locks out desktop & android and downgrades browse_x / play_phone to internal!
        probe_untrusted = plg._probe_peripherals(api, plg._cfg(api))
        self.assertFalse(probe_untrusted["peripheral_trusted"])
        self.assertFalse(probe_untrusted["desktop_ready"])
        self.assertFalse(probe_untrusted["phone_ready"])
        self.assertIn("internal_only", probe_untrusted["desktop_reason"])

        seen_prompts: list[str] = []

        def _fake_llm(prompt: str):
            seen_prompts.append(prompt)
            return (
                True,
                '[[LIFE_PLAN:{"summary":"内部研究资料","mood":"专注","energy_delta":-2,'
                '"liked":[],"bookmarked":[],"next_activity":"journal_reflect","next_wake_mins":30,"next_reason":"继续"}]]',
            )

        plg._llm_runner_override = _fake_llm
        r_down_x = plg.run_cycle(api=api, requested_activity="browse_x", manual=True, now_override=t0)
        self.assertFalse(r_down_x["peripheral_trusted"])
        self.assertEqual(r_down_x["activity"], "web_study")
        self.assertIsNone(peripheral_trust.get_peripheral_lease("desktop", bus=group_bus))
        self.assertIsNone(peripheral_trust.get_peripheral_lease("android", bus=group_bus))

        r_down_ph = plg.run_cycle(api=api, requested_activity="play_phone", manual=True, now_override=t0 + 60)
        self.assertEqual(r_down_ph["activity"], "web_study")
        self.assertIsNone(peripheral_trust.get_peripheral_lease("android", bus=group_bus))

        # 3. Grant trust back to `agy`: acquires & releases "idle" lease around LLM execution!
        plugin_manager.dispatch_command(owner_ctx, "/life", ["/life", "trust", "add", "agy"], "/life trust add agy", api)
        leases_seen_in_llm: list[dict | None] = []

        def _check_lease_llm(prompt: str):
            leases_seen_in_llm.append(peripheral_trust.get_peripheral_lease("android", bus=group_bus))
            return (
                True,
                '[[LIFE_PLAN:{"summary":"玩了会儿手机","mood":"轻松","energy_delta":-4,'
                '"liked":[],"bookmarked":[],"next_activity":"rest_sleep","next_wake_mins":30,"next_reason":"歇会儿"}]]',
            )

        plg._llm_runner_override = _check_lease_llm
        r_ph_ok = plg.run_cycle(api=api, requested_activity="play_phone", manual=True, now_override=t0 + 120)
        self.assertEqual(r_ph_ok["activity"], "play_phone")
        self.assertEqual(leases_seen_in_llm[-1]["bot_handle"], "agy")
        self.assertEqual(leases_seen_in_llm[-1]["priority"], "idle")
        self.assertIsNone(peripheral_trust.get_peripheral_lease("android", bus=group_bus))

        # 4. When another trusted bot (`opencode`) holds BOTH desktop & android leases, `agy` yields cleanly!
        self.assertTrue(
            peripheral_trust.acquire_peripheral_lease("android", "opencode", priority="idle", bus=group_bus)[0]
        )
        self.assertTrue(
            peripheral_trust.acquire_peripheral_lease("desktop", "opencode", priority="idle", bus=group_bus)[0]
        )
        plg._llm_runner_override = _fake_llm
        r_yield = plg.run_cycle(api=api, requested_activity="play_phone", manual=True, now_override=t0 + 180)
        self.assertNotIn(r_yield["activity"], ("play_phone", "browse_x"))
        # opencode's leases remain intact!
        self.assertEqual(peripheral_trust.get_peripheral_lease("android", bus=group_bus)["bot_handle"], "opencode")
        self.assertEqual(peripheral_trust.get_peripheral_lease("desktop", bus=group_bus)["bot_handle"], "opencode")
        peripheral_trust.release_peripheral_lease("android", "opencode", bus=group_bus)
        peripheral_trust.release_peripheral_lease("desktop", "opencode", bus=group_bus)

        # 5. Regression guard for GET /rpc/status in real `_probe_peripherals` (no override!)
        plg._probe_peripherals_override = None
        rpc_calls: list[tuple[str, dict]] = []

        def _fake_rpc(path: str, **kwargs):
            rpc_calls.append((path, dict(kwargs)))
            self.assertEqual(kwargs.get("method"), "GET")
            self.assertIsNone(kwargs.get("payload"))
            return {"ok": True, "devices": [{"device_id": "dev_1", "label": "LabPhone", "online": True, "battery": 90, "paused": False}]}

        with mock.patch("gravbox.android_gateway.is_gateway_reachable", return_value=True), mock.patch(
            "gravbox.android_gateway.call_gateway_rpc", side_effect=_fake_rpc
        ):
            real_probe = plg._probe_peripherals(api, plg._cfg(api))
        self.assertTrue(rpc_calls)
        self.assertTrue(real_probe["phone_ready"])
        self.assertEqual(real_probe["phone_battery"], 90)

    def test_dual_channel_x_browse_state_integration(self) -> None:
        plg, api = self._load_autonomy()
        owner_ctx = self._ctx("oc_owner_dm", "p2p", "ou_owner_001", True)

        # Write `<BASE_DIR>/x_browse/state.json`
        x_dir = self.base_dir / "x_browse"
        x_dir.mkdir(parents=True, exist_ok=True)
        (x_dir / "state.json").write_text(
            json.dumps(
                {
                    "bot_x_handle": "demo_bot_x",
                    "preferred_channel": "auto",
                    "browser_logged_in": True,
                    "phone_logged_in": False,
                    "last_channel": "browser",
                }
            ),
            encoding="utf-8",
        )

        seen_prompts: list[str] = []

        def _fake_llm(prompt: str):
            seen_prompts.append(prompt)
            return (
                True,
                '[[LIFE_PLAN:{"summary":"用手机切过去刷了会儿 X 热门","mood":"开心","energy_delta":-4,'
                '"x_channel":"phone","next_state":"active_browsing","liked":["AI 架构新论文"],"bookmarked":[],'
                '"next_activity":"journal_reflect","next_wake_mins":45,"next_reason":"晚点整理"}]]',
            )

        plg._llm_runner_override = _fake_llm
        t0 = datetime.datetime(2026, 12, 27, 15, 30, tzinfo=datetime.timezone(datetime.timedelta(hours=8))).timestamp()
        res = plg.run_cycle(api=api, requested_activity="browse_x", manual=True, now_override=t0)
        self.assertTrue(res["ok"])
        self.assertEqual(res["x_channel"], "phone")

        # Prompt surfaced bot X handle, login states, and dual-channel self-choice instructions
        self.assertIn("@demo_bot_x", seen_prompts[0])
        self.assertIn("浏览器通道 (`desktop_ctl.py`)：可用 · 登录态：已登录", seen_prompts[0])
        self.assertIn("手机通道 (`android_ctl.py`)：可用 · 登录态：未确认/未登录", seen_prompts[0])
        self.assertIn("x_channel", seen_prompts[0])

        # Logged cleanly to state.json, YYYY-MM-DD.json, YYYY-MM-DD.md, and /life status
        st_disk = json.loads((self.base_dir / "life_diary" / "state.json").read_text(encoding="utf-8"))
        self.assertEqual(st_disk["last_x_channel"], "phone")
        ledger = json.loads((self.base_dir / "life_diary" / "2026-12-27.json").read_text(encoding="utf-8"))
        self.assertEqual(ledger["entries"][-1]["x_channel"], "phone")
        md_text = (self.base_dir / "life_diary" / "2026-12-27.md").read_text(encoding="utf-8")
        self.assertIn("配对手机", md_text)

        _, st_out, _ = plugin_manager.dispatch_command(owner_ctx, "/life", ["/life", "status"], "/life status", api)
        self.assertIn("@demo_bot_x", st_out)

    def test_authentic_profanity_allowed_voice_tone_toggle_and_secret_redaction(self) -> None:
        plg, api = self._load_autonomy()
        owner_ctx = self._ctx("oc_owner_dm", "p2p", "ou_owner_001", True)
        t0 = datetime.datetime(2026, 12, 27, 16, 0, tzinfo=datetime.timezone(datetime.timedelta(hours=8))).timestamp()

        # 1. Default allow_profanity=True
        cfg = plg._cfg(api)
        self.assertTrue(cfg["allow_profanity"])
        _, tone_cur, _ = plugin_manager.dispatch_command(owner_ctx, "/life", ["/life", "tone"], "/life tone", api)
        self.assertIn("raw", tone_cur)

        # 2. Switch to `/life tone clean` and verify persistence + prompt switches to clean mode
        _, r_clean, _ = plugin_manager.dispatch_command(
            owner_ctx, "/life", ["/life", "tone", "clean"], "/life tone clean", api
        )
        self.assertIn("clean", r_clean)
        st_clean = json.loads((self.base_dir / "life_diary" / "state.json").read_text(encoding="utf-8"))
        self.assertIs(st_clean["allow_profanity_override"], False)

        seen_prompts: list[str] = []

        def _fake_llm(prompt: str):
            seen_prompts.append(prompt)
            return (
                True,
                '[[LIFE_PLAN:{"summary":"卧槽这开源框架真牛逼，妈的太离谱了，顺手屏蔽 sk-fakekey1234567890abcd 和 Bearer tok_1234567890abcdef",'
                '"mood":"嗨翻","energy_delta":-3,"liked":["真tm绝了的调度器"],"bookmarked":[],'
                '"next_activity":"rest_sleep","next_wake_mins":40,"next_reason":"歇会儿"}]]',
            )

        plg._llm_runner_override = _fake_llm
        plg.run_cycle(api=api, requested_activity="journal_reflect", manual=True, now_override=t0)
        self.assertIn("clean 模式", seen_prompts[-1])
        self.assertNotIn("允许自然口癖与脏话", seen_prompts[-1])

        # 3. Switch back to `/life tone raw` and verify prompt explicitly permits casual profanity/slang
        _, r_raw, _ = plugin_manager.dispatch_command(
            owner_ctx, "/life", ["/life", "tone", "raw"], "/life tone raw", api
        )
        self.assertIn("raw", r_raw)
        st_raw = json.loads((self.base_dir / "life_diary" / "state.json").read_text(encoding="utf-8"))
        self.assertIs(st_raw["allow_profanity_override"], True)

        plg.run_cycle(api=api, requested_activity="journal_reflect", manual=True, now_override=t0 + 60)
        self.assertIn("允许自然口癖与脏话", seen_prompts[-1])
        self.assertIn("卧槽", seen_prompts[-1])

        # 4. Diary keeps casual profanity untouched while redacting real secrets!
        md_text = (self.base_dir / "life_diary" / "2026-12-27.md").read_text(encoding="utf-8")
        self.assertIn("卧槽", md_text)
        self.assertIn("牛逼", md_text)
        self.assertIn("妈的", md_text)
        self.assertIn("真tm绝了", md_text)
        self.assertNotIn("sk-fakekey1234567890abcd", md_text)
        self.assertNotIn("tok_1234567890abcdef", md_text)
        self.assertIn("[REDACTED]", md_text)


if __name__ == "__main__":
    unittest.main()
