import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))

from gravbox import app, backends, commands, feishu_io, state, subagents, workspace  # noqa: E402
from gravbox.group_bus import group_bus  # noqa: E402


class AutoSubagentAndVisibilityTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="gravbox_5b_ut_"))
        self._saved_state = {
            "BASE_DIR": state.BASE_DIR,
            "SPACES_DIR": state.SPACES_DIR,
            "USERS_SPACES_DIR": state.USERS_SPACES_DIR,
            "GROUPS_SPACES_DIR": state.GROUPS_SPACES_DIR,
            "CONFIG_PATH": state.CONFIG_PATH,
            "SESSIONS_PATH": state.SESSIONS_PATH,
            "ACL_PATH": state.ACL_PATH,
            "cfg": dict(state.cfg),
            "bot_open_id": state.bot_open_id,
            "bot_name": state.bot_name,
            "bg_tasks": dict(state.bg_tasks),
            "recent_fg_timeouts": dict(state.recent_fg_timeouts),
        }
        state.BASE_DIR = self.tmp
        state.SPACES_DIR = self.tmp / "spaces"
        state.USERS_SPACES_DIR = state.SPACES_DIR / "users"
        state.GROUPS_SPACES_DIR = state.SPACES_DIR / "groups"
        state.SPACES_DIR.mkdir(parents=True, exist_ok=True)
        state.CONFIG_PATH = self.tmp / "config.json"
        state.SESSIONS_PATH = self.tmp / "sessions.json"
        state.ACL_PATH = self.tmp / "users_acl.json"
        state.bot_open_id = "ou_bot_oc"
        state.bot_name = "DevBot"
        state.bg_tasks.clear()
        state.recent_fg_timeouts.clear()
        state.cfg.clear()
        state.cfg.update(
            {
                "backend": "opencode",
                "owner_open_ids": ["ou_owner_111111"],
                "group_bus": {
                    "enabled": True,
                    "db_path": str(self.tmp / "bus" / "group_bus.db"),
                    "bot_handle": "opencode",
                    "max_hops": 5,
                },
                "auto_subagent": {
                    "enabled": True,
                    "backends": ["opencode", "zcode"],
                    "offload_heavy_handoffs": True,
                    "offload_heavy_direct": True,
                    "offload_after_timeout": True,
                    "timeout_retry_window_secs": 900,
                    "recent_completed_window_secs": 1200,
                },
            }
        )
        group_bus.heartbeat("DevBot", "opencode", "ou_bot_oc")
        self._guest_patch = mock.patch.object(
            state,
            "get_guest_uid_gid",
            return_value=(os.getuid() if hasattr(os, "getuid") else 0, os.getgid() if hasattr(os, "getgid") else 0),
        )
        self._guest_patch.start()

    def tearDown(self):
        self._guest_patch.stop()
        state.bg_tasks.clear()
        state.bg_tasks.update(self._saved_state["bg_tasks"])
        state.recent_fg_timeouts.clear()
        state.recent_fg_timeouts.update(self._saved_state["recent_fg_timeouts"])
        state.BASE_DIR = self._saved_state["BASE_DIR"]
        state.SPACES_DIR = self._saved_state["SPACES_DIR"]
        state.USERS_SPACES_DIR = self._saved_state["USERS_SPACES_DIR"]
        state.GROUPS_SPACES_DIR = self._saved_state["GROUPS_SPACES_DIR"]
        state.CONFIG_PATH = self._saved_state["CONFIG_PATH"]
        state.SESSIONS_PATH = self._saved_state["SESSIONS_PATH"]
        state.ACL_PATH = self._saved_state["ACL_PATH"]
        state.bot_open_id = self._saved_state["bot_open_id"]
        state.bot_name = self._saved_state["bot_name"]
        state.cfg.clear()
        state.cfg.update(self._saved_state["cfg"])
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _make_ctx(self, chat_id: str, chat_type: str, sender_id: str, is_owner: bool = False) -> state.RequestContext:
        ws = self.tmp / "ws" / f"{chat_type}_{chat_id}_{sender_id}"
        (ws / "media" / "inbox").mkdir(parents=True, exist_ok=True)
        (ws / "media" / "out").mkdir(parents=True, exist_ok=True)
        (ws / "shared").mkdir(parents=True, exist_ok=True)
        skey = f"group:{chat_id}" if chat_type == "group" else f"p2p:{sender_id}:{chat_id}"
        return state.RequestContext(
            chat_id=chat_id,
            chat_type=chat_type,
            sender_open_id=sender_id,
            sender_label="Alice" if not is_owner else "Owner",
            is_owner_p2p=(chat_type == "p2p" and is_owner),
            session_key=skey,
            legacy_session_key=None,
            workspace_dir=ws,
            inbox_dir=ws / "media" / "inbox",
            out_dir=ws / "media" / "out",
            image_allowed_roots=(str(ws / "media" / "out"), str(ws / "shared")),
            file_allowed_roots=(str(ws / "media" / "out"), str(ws / "shared")),
            is_owner_sender=is_owner,
            unsandboxed=(chat_type == "p2p" and is_owner),
        )

    def test_classifier_zero_false_positives_and_high_precision_hits(self):
        ctx_g = self._make_ctx("oc_grp_cls", "group", "ou_alice_1")

        # 1. Negative cases that MUST NEVER auto-offload
        negatives = [
            ("你好", "opencode", None, False, False),
            ("今天天气不错啊哈哈哈", "zcode", None, False, False),
            ("写个 5 行 python 脚本算复利", "opencode", None, False, False),
            ("帮我解释一下为什么这个异步锁会死锁，有没有更简单的替代思路？", "opencode", None, False, False),
            ("把刚才那个网页的标题颜色改成蓝色就行，其他先别动", "zcode", None, False, False),
            ("你后台那个任务现在做到哪一步了？快写完了吗？", "opencode", None, False, False),
            ("不要走后台，前台直接帮我用 React 写一个完整的 3D 看板项目并跑单元测试发给我", "opencode", None, False, False),
            ("你对上面这个方案怎么看？补充两条风险建议就行", "opencode", {"from_bot": "agy", "hop_count": 1}, False, False),
            ("帮我用 Three.js 编写完整项目并截图验收放到 ./media/out/ 发给我", "opencode", None, True, False),
            ("帮我用 Three.js 编写完整项目并截图验收放到 ./media/out/ 发给我", "opencode", None, False, True),
            # Non-configured backend (`agy`) does not auto-offload heavy direct prompts unless explicitly asked
            ("帮我用 HTML + Three.js 编写一个完整的 3D 太阳系可视化项目，带截图验收并放到 ./media/out/ 发给我", "agy", None, False, False),
        ]
        for prompt, bname, hmeta, is_banter, passive in negatives:
            off, reason, _ = subagents.should_auto_offload(
                ctx_g,
                prompt,
                bname,
                handoff_meta=hmeta,
                is_banter=is_banter,
                smart_passive=passive,
            )
            self.assertFalse(off, f"False positive offload ({reason}) for: {prompt!r}")

        # 2. Explicit natural-language background delegation works even on `agy`
        off_exp, reason_exp, _ = subagents.should_auto_offload(
            ctx_g,
            "放后台帮我把 ./shared/demo 项目重构一遍并跑单元测试",
            "agy",
        )
        self.assertTrue(off_exp)
        self.assertEqual(reason_exp, "auto_explicit")

        # 3. Heavy direct task on opencode/zcode -> auto_heavy
        off_dir, reason_dir, _ = subagents.should_auto_offload(
            ctx_g,
            "帮我用 HTML + Three.js 编写一个完整的 3D 太阳系可视化项目，带交互控制面板和截图验收，把文件保存到 ./media/out/ 发给我",
            "opencode",
        )
        self.assertTrue(off_dir)
        self.assertEqual(reason_dir, "auto_heavy")

        # 4. Heavy task handoff -> auto_handoff
        off_ho, reason_ho, _ = subagents.should_auto_offload(
            ctx_g,
            "根据 ./shared/design.md 编写完整的 React 看板代码，构建并通过 headless Chrome 截图验证保存到 ./media/out/，完成后交棒给 @zcode",
            "zcode",
            handoff_meta={"from_bot": "agy", "hop_count": 1, "mode": "task"},
        )
        self.assertTrue(off_ho)
        self.assertEqual(reason_ho, "auto_handoff")

        # 5. Capacity guard: when BG_MAX_PER_SESSION tasks are already running, fall back gracefully
        for i in range(state.BG_MAX_PER_SESSION):
            state.bg_tasks[f"busy{i}"] = state.BackgroundTask(
                task_id=f"busy{i}",
                session_key=ctx_g.session_key,
                chat_id=ctx_g.chat_id,
                chat_type="group",
                sender_open_id=ctx_g.sender_open_id,
                sender_label="Alice",
                reply_to_msg_id="om_1",
                is_owner_p2p=False,
                prompt="running",
                summary="running",
                model="",
                status="running",
                created_at=time.time(),
            )
        off_cap, _, _ = subagents.should_auto_offload(
            ctx_g,
            "根据 ./shared/design.md 编写完整的 React 看板代码并截图验收放 ./media/out/",
            "opencode",
            handoff_meta={"from_bot": "agy", "hop_count": 1, "mode": "task"},
        )
        self.assertFalse(off_cap)

    def test_opencode_and_base_progress_line_parsing_and_redaction(self):
        oc = backends.get_backend("opencode")
        line_start = json.dumps({"type": "step_start", "part": {"type": "step-start"}})
        self.assertEqual(oc.parse_progress_line(line_start), "思考与规划中")

        line_write = json.dumps(
            {
                "type": "tool_use",
                "part": {
                    "type": "tool",
                    "tool": "write",
                    "state": {
                        "status": "completed",
                        "input": {"path": "/opt/secret-host/workspaces/g1/shared/app.tsx", "content": "x"},
                        "title": "write",
                    },
                },
            }
        )
        prog_w = oc.parse_progress_line(line_write)
        self.assertEqual(prog_w, "工具 write (shared/app.tsx)")
        self.assertNotIn("/opt/secret-host", prog_w)

        line_bash = json.dumps(
            {
                "type": "tool_use",
                "part": {
                    "type": "tool",
                    "tool": "bash",
                    "state": {
                        "status": "completed",
                        "input": {"command": "API_KEY=sk-123456 pytest -q"},
                    },
                },
            }
        )
        prog_b = oc.parse_progress_line(line_bash)
        self.assertIn("工具 bash", prog_b)
        self.assertNotIn("sk-123456", prog_b)
        self.assertIn("[REDACTED]", prog_b)

        line_text = json.dumps({"type": "text", "part": {"type": "text", "text": "done"}})
        self.assertEqual(oc.parse_progress_line(line_text), "整理最终回复中")

        # Generic base backend parser (e.g. codex / claude)
        codex = backends.get_backend("codex")
        cx_line = json.dumps({"type": "item.completed", "item": {"type": "command_execution", "command": "npm run build"}})
        self.assertEqual(codex.parse_progress_line(cx_line), "工具 bash (npm run build)")

    def test_streaming_subagent_live_telemetry_foreground_visibility_and_isolation(self):
        ctx_a = self._make_ctx("oc_dm_a", "p2p", "ou_alice_1", is_owner=True)
        ctx_b = self._make_ctx("oc_dm_b", "p2p", "ou_bob_2", is_owner=False)

        # Idle -> zero extra tokens
        self.assertEqual(subagents.format_foreground_context_block(ctx_a), "")

        # Real child python script simulating streaming OpenCode JSONL + creating a workspace file mid-run
        script_path = self.tmp / "fake_streaming_oc.py"
        out_file = ctx_a.workspace_dir / "shared" / "solar.html"
        flag_file = self.tmp / "proceed.flag"
        script_path.write_text(
            "import json, pathlib, sys, time\n"
            f"p = pathlib.Path({str(out_file)!r})\n"
            f"flag = pathlib.Path({str(flag_file)!r})\n"
            "print(json.dumps({'type': 'step_start', 'part': {'type': 'step-start'}}), flush=True)\n"
            "p.parent.mkdir(parents=True, exist_ok=True)\n"
            "p.write_text('<h1>Solar</h1>', encoding='utf-8')\n"
            "print(json.dumps({'type': 'tool_use', 'part': {'type': 'tool', 'tool': 'write', "
            "'state': {'status': 'completed', 'input': {'path': str(p)}}}}), flush=True)\n"
            "deadline = time.time() + 8.0\n"
            "while not flag.exists() and time.time() < deadline:\n"
            "    time.sleep(0.05)\n"
            "print(json.dumps({'type': 'text', 'sessionID': 'ses_live_1', 'part': {'id': 'p1', 'type': 'text', "
            "'text': '太阳系页面已生成并保存在 ./shared/solar.html'}}), flush=True)\n",
            encoding="utf-8",
        )

        oc = backends.get_backend("opencode")
        sent_cards: list[tuple[str, str]] = []
        with mock.patch.object(oc, "build_owner_cmd", return_value=[sys.executable, "-u", str(script_path)]), mock.patch.object(
            feishu_io, "send_reply", side_effect=lambda cid, mid, body, **kw: sent_cards.append((kw.get("title", ""), body))
        ):
            ok_sp, tid, err = subagents.spawn_background_subagent(
                ctx_a,
                "om_dm_1",
                "编写完整 3D 太阳系可视化网页",
                trigger_source="auto_heavy",
            )
            self.assertTrue(ok_sp, err)

            # Poll briefly until streaming progress + file creation are captured mid-flight
            deadline = time.time() + 5.0
            fg_block = ""
            while time.time() < deadline:
                fg_block = subagents.format_foreground_context_block(ctx_a)
                if "工具 write (shared/solar.html)" in fg_block and "shared/solar.html" in fg_block:
                    break
                time.sleep(0.05)

            self.assertIn(f"#{tid}", fg_block)
            self.assertIn("工具 write (shared/solar.html)", fg_block)
            self.assertIn("shared/solar.html", fg_block)
            self.assertIn("重任务自动后台", fg_block)

            # User B in another DM MUST NOT see User A's background task!
            self.assertEqual(subagents.format_foreground_context_block(ctx_b), "")

            # `/tasks` shows live current action + touched files
            handled, tasks_txt, _ = commands.handle_builtin_command(ctx_a, "/tasks")
            self.assertTrue(handled)
            self.assertIn("自动后台", tasks_txt)
            self.assertIn("工具 write (shared/solar.html)", tasks_txt)
            self.assertIn("shared/solar.html", tasks_txt)

            # Release child process to complete
            flag_file.write_text("go", encoding="utf-8")
            deadline2 = time.time() + 5.0
            while time.time() < deadline2:
                if state.bg_tasks[tid].status == "done" and sent_cards:
                    break
                time.sleep(0.05)

            self.assertEqual(state.bg_tasks[tid].status, "done")
            self.assertEqual(len(sent_cards), 1)
            self.assertIn("太阳系页面已生成", sent_cards[0][1])

            # After completion, foreground still sees the recently finished summary & delivered file!
            fg_after = subagents.format_foreground_context_block(ctx_a)
            self.assertIn("刚结束", fg_after)
            self.assertIn("solar.html", fg_after)
            self.assertIn("太阳系页面已生成", fg_after)

    def test_auto_handoff_nonblocking_foreground_chat_and_post_timeout_retry(self):
        ctx_g = self._make_ctx("oc_grp_live", "group", "ou_alice_1")
        sent_msgs: list[tuple[str, str, str]] = []
        fg_prompts_seen: list[str] = []

        # Hold the spawned background subagent so we can test foreground non-blocking chat during its run
        bg_started = threading.Event()
        bg_release = threading.Event()

        def fake_bg_runner(task, ctx):
            with state.bg_tasks_lock:
                task.status = "running"
                task.started_at = time.time()
                task.current_action = "工具 edit (shared/dashboard.html)"
                task.steps_count = 4
            (ctx.workspace_dir / "shared" / "dashboard.html").write_text("<html>ok</html>", encoding="utf-8")
            bg_started.set()
            bg_release.wait(timeout=5.0)
            with state.bg_tasks_lock:
                task.status = "done"
                task.finished_at = time.time()
                task.delivered_files = ["shared/dashboard.html"]
                task.result_summary = "已完成看板并验收通过"

        def fake_run_agent(prompt, conv_id, ctx, model_override=None):
            fg_prompts_seen.append(prompt)
            return True, "后台 #task 正在改 shared/dashboard.html，已跑 4 步啦。", "cid_fg_1"

        with mock.patch.object(subagents, "_run_background_subagent", side_effect=fake_bg_runner), mock.patch.object(
            app, "run_agent", side_effect=fake_run_agent
        ), mock.patch.object(
            feishu_io,
            "send_reply",
            side_effect=lambda cid, mid, text, **kw: (sent_msgs.append((mid, kw.get("title") or "", text)) or "om_sent_1"),
        ):
            # 1. Heavy group handoff auto-offloads immediately WITHOUT calling foreground run_agent
            ok_ho = app._process_message_locked(
                ctx_g,
                "handoff_h1",
                "根据 ./shared/design.md 编写完整的 React 仪表盘页面并截图验收保存到 ./media/out/，完成后交棒给 @zcode",
                handoff_meta={"from_bot": "agy", "hop_count": 1, "max_hops_cap": 5, "root_msg_id": "om_root_1", "mode": "task"},
            )
            self.assertTrue(ok_ho)
            self.assertEqual(len(fg_prompts_seen), 0)
            self.assertTrue(bg_started.wait(timeout=3.0))
            self.assertEqual(len(sent_msgs), 1)
            self.assertEqual(sent_msgs[0][0], "om_root_1")
            self.assertIn("已自动转入后台子 Agent", sent_msgs[0][2])

            # 2. While background subagent is running, human asks progress in foreground -> non-blocking & fully aware!
            ok_q = app._process_message_locked(ctx_g, "om_q_1", "后台写到哪一步了？")
            self.assertTrue(ok_q)
            self.assertEqual(len(fg_prompts_seen), 1)
            self.assertIn("[本会话后台子 Agent 实时状态", fg_prompts_seen[0])
            self.assertIn("工具 edit (shared/dashboard.html)", fg_prompts_seen[0])
            self.assertIn("shared/dashboard.html", fg_prompts_seen[0])

            bg_release.set()

        # Wait briefly for fake bg thread to mark done
        time.sleep(0.1)

        # 3. Post-timeout retry: simulate a foreground timeout, then user says "继续" -> auto-offloads!
        ctx_dm = self._make_ctx("oc_dm_to", "p2p", "ou_alice_1")
        spawned_prompts: list[tuple[str, str]] = []

        def fake_timeout_agent(prompt, conv_id, ctx, model_override=None):
            return False, "⏱️ 本轮处理超过 10 分钟暂未完成（已保留当前会话上下文）。", conv_id

        def fake_spawn(ctx, reply_to_msg_id, task_prompt, **kw):
            spawned_prompts.append((kw.get("trigger_source", ""), task_prompt))
            return True, "rty999", ""

        with mock.patch.object(app, "run_agent", side_effect=fake_timeout_agent), mock.patch.object(
            feishu_io,
            "send_reply",
            side_effect=lambda cid, mid, text, **kw: (sent_msgs.append((mid, kw.get("title") or "", text)) or "om_sent_2"),
        ):
            ok_to = app._process_message_locked(ctx_dm, "om_to_1", "帮我梳理一遍这个复杂模块的接口并补齐文档")
            self.assertFalse(ok_to)
            self.assertIn("直接回复「继续」将自动转入后台子 Agent", sent_msgs[-1][2])

        # Write a partial file left over by the timed-out run
        (ctx_dm.workspace_dir / "shared" / "api_draft.md").write_text("# draft", encoding="utf-8")

        with mock.patch.object(subagents, "spawn_background_subagent", side_effect=fake_spawn), mock.patch.object(
            app, "run_agent", side_effect=AssertionError("should not run foreground on timeout retry!")
        ), mock.patch.object(
            feishu_io,
            "send_reply",
            side_effect=lambda cid, mid, text, **kw: (sent_msgs.append((mid, kw.get("title") or "", text)) or "om_sent_3"),
        ):
            ok_cont = app._process_message_locked(ctx_dm, "om_to_2", "继续")
            self.assertTrue(ok_cont)
            self.assertEqual(len(spawned_prompts), 1)
            self.assertEqual(spawned_prompts[0][0], "auto_retry_timeout")
            self.assertIn("帮我梳理一遍这个复杂模块的接口并补齐文档", spawned_prompts[0][1])
            self.assertIn("shared/api_draft.md", spawned_prompts[0][1])
            self.assertIn("#rty999", sent_msgs[-1][2])


if __name__ == "__main__":
    unittest.main()
