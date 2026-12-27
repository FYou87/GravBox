import datetime
import json
import logging
from pathlib import Path
import shutil
import sys
import tempfile
import threading
import unittest

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from gravbox import mobile_node, state  # noqa: E402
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

        self.sent_replies: list[tuple[str, str, str]] = []

    def tearDown(self) -> None:
        plugin_manager.reset()
        group_bus.reset()
        with state.bg_tasks_lock:
            state.bg_tasks.clear()
        with state.chat_locks_guard:
            state._chat_locks.clear()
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
        t0 = datetime.datetime(2026, 12, 27, 18, 0, tzinfo=datetime.timezone(datetime.timedelta(hours=8))).timestamp()
        plugin_manager.dispatch_command(owner_ctx, "/life", ["/life", "on"], "/life on", api)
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


if __name__ == "__main__":
    unittest.main()
