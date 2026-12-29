import datetime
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

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))
sys.path.insert(0, str(REPO_ROOT / "tools"))

import tieba_ctl  # noqa: E402
from gravbox import mobile_node, state  # noqa: E402
from gravbox.plugins import PluginAPI, plugin_manager  # noqa: E402


def _sample_thread_html(
    *,
    tid: str = "1234567890",
    title: str = "测试帖子标题",
    forum_display: str = "示例吧",
    fid: str = "98765",
    posts: list[tuple[str, int, str, str]] | None = None,
    total_replies: int = 12,
    total_pages: int = 2,
) -> str:
    if posts is None:
        posts = [
            ("100001", 1, "楼主小明", "第一楼正文内容<br>换行继续"),
            ("100002", 2, "路人乙", "二楼回复内容"),
        ]
    post_blocks: list[str] = []
    for pid, floor, author, content in posts:
        df = json.dumps(
            {
                "author": {"user_id": int(pid) + 10, "user_name": author, "user_nickname": author},
                "content": {
                    "post_id": int(pid),
                    "post_no": floor,
                    "comment_num": 1 if floor == 1 else 0,
                    "date": "2026-12-28 10:00",
                    "open_type": "android",
                },
            },
            ensure_ascii=False,
        ).replace('"', "&quot;")
        post_blocks.append(
            f"""
            <div class="l_post l_post_bright" data-field="{df}">
              <div class="d_author"><a class="p_author_name">{author}</a></div>
              <div class="d_post_content_main">
                <div id="post_content_{pid}" class="d_post_content j_d_post_content">{content}</div>
                <div class="post-tail-wrap">
                  <span class="tail-info">IP属地:浙江</span>
                  <span class="tail-info">来自Android客户端</span>
                  <span class="tail-info">{floor}楼</span>
                  <span class="tail-info">2026-12-28 10:00</span>
                </div>
              </div>
            </div>
            """
        )
    return f"""<!DOCTYPE html>
<html>
<head><title>{title}【{forum_display}】_百度贴吧</title></head>
<body>
<script>var PageData = {{ forum: {{ id: {fid}, name: "{forum_display[:-1]}" }}, thread: {{ thread_id: {tid} }} }};</script>
<a class="card_title_fname" title="{forum_display}">{forum_display}</a>
<h3 class="core_title_txt" title="{title}">{title}</h3>
<li class="l_reply_num"><span>{total_replies}</span>回复贴，共<span>{total_pages}</span>页</li>
{''.join(post_blocks)}
</body>
</html>"""


def _sample_forum_html(
    *,
    kw: str = "示例",
    threads: list[tuple[str, str, str, int, bool, bool]] | None = None,
    total_pages: int = 3,
) -> str:
    if threads is None:
        threads = [
            ("200001", "置顶公告贴", "吧主", 88, True, False),
            ("200002", "精品讨论贴", "热心吧友", 42, False, True),
            ("200003", "普通水贴", "路人甲", 5, False, False),
        ]
    items: list[str] = []
    for tid, title, author, replies, is_top, is_good in threads:
        cls = "j_thread_list clearfix" + (" thread_top" if is_top else "")
        good_tag = '<i class="icon-good"></i>' if is_good else ""
        items.append(
            f"""
            <li class="{cls}" data-tid="{tid}">
              <span class="threadlist_rep_num">{replies}</span>
              <div class="threadlist_title">{good_tag}<a class="j_th_tit" href="/p/{tid}" title="{title}">{title}</a></div>
              <div class="threadlist_abs">摘要内容 {title}</div>
              <ul class="threadlist_media"><li><img src="https://img.example.com/thumb.jpg"/></li></ul>
              <span class="tb_icon_author" title="主题作者: {author}"><a class="frs-author-name">{author}</a></span>
              <span class="threadlist_reply_date">10:30</span>
            </li>
            """
        )
    inner = f'<ul id="thread_list">{"".join(items)}</ul><div id="frs_list_pager"><a class="last" href="/f?kw={kw}&pn={(total_pages - 1) * 50}">尾页</a></div>'
    return f"""<!DOCTYPE html>
<html>
<head><title>{kw}吧-百度贴吧</title></head>
<body>
<a class="card_title_fname">{kw}吧</a>
<span class="card_menNum">12,345</span>
<span class="card_infoNum">67,890</span>
<div class="th_footer_l">共有主题数<span class="red_text">150</span>个，贴子数<span class="red_text">980</span>篇</div>
<code class="pagelet_html" id="pagelet_html_frs-list/pagelet/thread_list" style="display:none;"><!--{inner}--></code>
</body>
</html>"""


class TiebaCtlTests(unittest.TestCase):
    def test_url_parsers(self) -> None:
        t1 = tieba_ctl.parse_thread_url("https://tieba.baidu.com/p/9876543210?see_lz=1&pn=3")
        self.assertEqual(t1, {"tid": "9876543210", "page": 3, "see_lz": True})

        t2 = tieba_ctl.parse_thread_url("12345678")
        self.assertEqual(t2, {"tid": "12345678", "page": None, "see_lz": None})

        t3 = tieba_ctl.parse_thread_url("https://tieba.baidu.com/f?kz=55667788&pn=2")
        self.assertEqual(t3["tid"], "55667788")
        self.assertEqual(t3["page"], 2)

        f1 = tieba_ctl.parse_forum_url("https://tieba.baidu.com/f?kw=%E6%9D%AD%E5%B7%9E&ie=utf-8&pn=100")
        self.assertEqual(f1["kw"], "杭州")
        self.assertEqual(f1["page"], 3)

    def test_parse_thread_and_forum_and_comments(self) -> None:
        th = tieba_ctl.parse_thread_page(_sample_thread_html(), tid="1234567890", page=1)
        self.assertEqual(th["title"], "测试帖子标题")
        self.assertEqual(th["forumDisplayName"], "示例吧")
        self.assertEqual(th["forumId"], "98765")
        self.assertEqual(th["totalReplies"], 12)
        self.assertEqual(th["totalPages"], 2)
        self.assertEqual(len(th["posts"]), 2)
        self.assertEqual(th["posts"][0]["author"], "楼主小明")
        self.assertIn("第一楼正文内容", th["posts"][0]["content"])
        self.assertEqual(th["posts"][0]["ipLocation"], "浙江")

        fm = tieba_ctl.parse_forum_page(_sample_forum_html(kw="示例"), kw="示例")
        self.assertEqual(fm["forumDisplayName"], "示例吧")
        self.assertEqual(fm["topics"], 150)
        self.assertEqual(fm["totalPosts"], 980)
        self.assertEqual(fm["totalPages"], 3)
        self.assertEqual(len(fm["threads"]), 3)
        self.assertTrue(fm["threads"][0]["isTop"])
        self.assertTrue(fm["threads"][1]["isGood"])
        self.assertEqual(fm["threads"][1]["tid"], "200002")

        tc = tieba_ctl.parse_total_comments(
            {
                "errno": 0,
                "data": {
                    "comment_list": {
                        "100001": {
                            "comment_num": 5,
                            "comment_info": [
                                {
                                    "comment_id": "9001",
                                    "show_nickname": "楼中楼用户",
                                    "user_id": "777",
                                    "now_time": 1766900000,
                                    "content": "说得对 &amp; 支持",
                                }
                            ],
                        }
                    }
                },
            }
        )
        self.assertEqual(tc["100001"]["total"], 5)
        self.assertEqual(tc["100001"]["items"][0]["content"], "说得对 & 支持")

        cp_html = """
        <li class="lzl_single_post" data-field="{&quot;spid&quot;:&quot;8801&quot;,&quot;showname&quot;:&quot;甲&quot;}">
          <span class="lzl_content_main">测试楼中楼</span>
          <span class="lzl_time">2026-12-28 11:00</span>
        </li>
        <li class="lzl_li_pager" data-field="{&quot;total_num&quot;:12,&quot;total_page&quot;:2}"></li>
        """
        cp = tieba_ctl.parse_comment_page(cp_html)
        self.assertEqual(cp["total"], 12)
        self.assertEqual(cp["totalPages"], 2)
        self.assertEqual(cp["comments"][0]["commentId"], "8801")
        self.assertEqual(cp["comments"][0]["content"], "测试楼中楼")

    def test_bugfix_1_see_lz_forwarded_to_total_comment(self) -> None:
        requested_urls: list[str] = []

        def fake_fetch(url: str, headers: dict[str, str], cookies: dict[str, str]):
            requested_urls.append(url)
            if "/p/totalComment" in url:
                return 200, url, json.dumps({"errno": 0, "data": {"comment_list": {}}}), "application/json"
            if "/p/1234567890" in url:
                return 200, url, _sample_thread_html(), "text/html; charset=utf-8"
            return 200, url, "<html><body>ok</body></html>", "text/html; charset=utf-8"

        cli = tieba_ctl.TiebaClient(request_delay_ms=0, fetch_override=fake_fetch)
        out = tieba_ctl.run_thread(cli, tid_or_url="1234567890", see_lz=True, with_comments=True)
        self.assertIn("只看楼主", out)
        tc_urls = [u for u in requested_urls if "/p/totalComment" in u]
        self.assertEqual(len(tc_urls), 1)
        self.assertIn("see_lz=1", tc_urls[0])
        self.assertNotIn("see_lz=0", tc_urls[0])

    def test_bugfix_2_json_truncation_stays_valid_json(self) -> None:
        many_posts = [(str(100000 + i), i, f"用户{i}", "这是一段很长的测试楼层内容" * 20) for i in range(1, 25)]

        def fake_fetch(url: str, headers: dict[str, str], cookies: dict[str, str]):
            if "/p/1234567890" in url:
                return 200, url, _sample_thread_html(posts=many_posts, total_pages=1), "text/html; charset=utf-8"
            return 200, url, "<html><body>ok</body></html>", "text/html; charset=utf-8"

        cli = tieba_ctl.TiebaClient(request_delay_ms=0, fetch_override=fake_fetch)
        raw_json = tieba_ctl.run_thread(
            cli,
            tid_or_url="1234567890",
            with_comments=False,
            as_json=True,
            max_output_chars=1500,
        )
        parsed = json.loads(raw_json)  # MUST be valid JSON, never sliced mid-string!
        self.assertTrue(parsed.get("truncated"))
        self.assertLessEqual(len(raw_json), 1500)
        self.assertLess(len(parsed["posts"]), len(many_posts))

    def test_bugfix_3_atomic_throttle_and_user_cookie_preservation(self) -> None:
        timestamps: list[float] = []
        ts_lock = threading.Lock()
        seen_after_warmup: list[dict[str, str]] = []

        cli_holder: list[tieba_ctl.TiebaClient] = []

        def fake_fetch(url: str, headers: dict[str, str], cookies: dict[str, str]):
            if url in (tieba_ctl.BAIDU_HOME, tieba_ctl.TIEBA_HOME):
                # Simulate warmup trying to overwrite user BDUSS and TIEBA_NEW_PC
                cli_holder[0]._set_cookie("BDUSS", "warmup_guest_override")
                cli_holder[0]._set_cookie("TIEBA_NEW_PC", "1")
                return 200, url, "<html><body>home</body></html>", "text/html; charset=utf-8"
            with ts_lock:
                timestamps.append(time.monotonic())
                seen_after_warmup.append(dict(cookies))
            return 200, url, _sample_thread_html(), "text/html; charset=utf-8"

        cli = tieba_ctl.TiebaClient(
            cookie="BDUSS=my_real_bduss; STOKEN=my_real_stoken",
            request_delay_ms=100,
            fetch_override=fake_fetch,
        )
        cli_holder.append(cli)
        cli.ensure_ready()

        # Run 3 concurrent requests across threads; atomic slot spacing must keep them >= ~0.08s apart
        errors: list[Exception] = []

        def worker() -> None:
            try:
                cli.get_html("https://tieba.baidu.com/p/1234567890?pn=1")
            except Exception as exc:
                errors.append(exc)

        threads = [threading.Thread(target=worker) for _ in range(3)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=5)
        self.assertFalse(errors)
        self.assertEqual(len(timestamps), 3)
        timestamps.sort()
        self.assertGreaterEqual(timestamps[2] - timestamps[0], 0.16)
        # User cookie must survive warmup!
        self.assertEqual(seen_after_warmup[0].get("BDUSS"), "my_real_bduss")
        self.assertEqual(seen_after_warmup[0].get("STOKEN"), "my_real_stoken")
        self.assertEqual(seen_after_warmup[0].get("TIEBA_NEW_PC"), "0")

    def test_bugfix_4_verification_no_false_positive_on_normal_thread(self) -> None:
        # Normal short thread whose post body happens to mention "网络不给力" & "请输入验证码"
        normal_html = _sample_thread_html(
            posts=[("100001", 1, "楼主", "今天网速好差，一直提示网络不给力和请输入验证码")],
            total_pages=1,
        )
        self.assertFalse(tieba_ctl.looks_like_verification("https://tieba.baidu.com/p/1234567890", normal_html))

        # Real Baidu verification page (no .l_post / j_thread_list)
        verify_html = "<html><head><title>百度安全验证</title></head><body>网络不给力，请稍后重试，请完成安全验证</body></html>"
        self.assertTrue(tieba_ctl.looks_like_verification("https://tieba.baidu.com/p/1234567890", verify_html))
        self.assertTrue(tieba_ctl.looks_like_verification("https://wappass.baidu.com/static/captcha/tuxing.html", "<html></html>"))

    def test_bugfix_5_malformed_entities_and_trailing_ba_fallback(self) -> None:
        # Fix #5a: malformed numeric HTML entity must NOT crash
        decoded = tieba_ctl.decode_entities_safe("&#99999999; &#x110000; &#65; &amp; &#x4E2D;")
        self.assertIn("A & 中", decoded)
        self.assertNotIn("&#99999999;", decoded)

        # Fix #5b: "星巴克吧" tries "星巴克" first; if NOT_FOUND, retries with original "星巴克吧"
        seen_urls: list[str] = []

        def fake_fetch(url: str, headers: dict[str, str], cookies: dict[str, str]):
            seen_urls.append(url)
            if "/f?kw=" in url:
                if "kw=%E6%98%9F%E5%B7%B4%E5%85%8B&" in url:
                    return 200, url, "<html><body>抱歉，您访问的贴吧不存在</body></html>", "text/html; charset=utf-8"
                return 200, url, _sample_forum_html(kw="星巴克吧"), "text/html; charset=utf-8"
            return 200, url, "<html><body>home</body></html>", "text/html; charset=utf-8"

        cli = tieba_ctl.TiebaClient(request_delay_ms=0, fetch_override=fake_fetch)
        out = tieba_ctl.run_forum(cli, kw_or_url="星巴克吧")
        self.assertIn("置顶公告贴", out)
        f_urls = [u for u in seen_urls if "/f?kw=" in u]
        self.assertEqual(len(f_urls), 2)

    def test_cli_help_exits_zero(self) -> None:
        proc = subprocess.run(
            [sys.executable, str(REPO_ROOT / "tools" / "tieba_ctl.py"), "--help"],
            capture_output=True,
            text=True,
            timeout=15,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("forum", proc.stdout)
        self.assertIn("thread", proc.stdout)
        self.assertIn("comments", proc.stdout)

    def test_load_cookie_resolves_script_parent_from_unrelated_cwd(self) -> None:
        with tempfile.TemporaryDirectory(prefix="gravbox_tb_cwd_") as tmp:
            root = Path(tmp)
            bot_dir = root / "bot_home"
            tools_dir = bot_dir / "tools"
            work_dir = root / "unrelated_workspace"
            tools_dir.mkdir(parents=True)
            work_dir.mkdir(parents=True)
            (bot_dir / "feishu_bot.json").write_text(
                json.dumps({"plugins": {"config": {"tieba": {"cookie": "BDUSS=from_script_root; STOKEN=abc"}}}}),
                encoding="utf-8",
            )
            fake_script = tools_dir / "tieba_ctl.py"
            old_cwd = os.getcwd()
            old_file = tieba_ctl.__file__
            old_env = {k: os.environ.pop(k, None) for k in ("TIEBA_COOKIE", "GRAVBOX_CONFIG", "GRAVBOX_BASE_DIR")}
            try:
                os.chdir(work_dir)
                tieba_ctl.__file__ = str(fake_script)
                loaded = tieba_ctl._load_cookie_from_config()
                self.assertEqual(loaded, "BDUSS=from_script_root; STOKEN=abc")
            finally:
                os.chdir(old_cwd)
                tieba_ctl.__file__ = old_file
                for k, v in old_env.items():
                    if v is not None:
                        os.environ[k] = v


class TiebaPluginIntegrationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="gravbox_tieba_ut_")
        root = Path(self.tmp.name)
        self.base_dir = root / "base"
        (self.base_dir / "plugins").mkdir(parents=True)
        shutil.copy2(REPO_ROOT / "plugins" / "tieba.example.py", self.base_dir / "plugins" / "tieba.py")
        (self.base_dir / "config.json").write_text(
            json.dumps(
                {
                    "app_id": "cli_tieba_test",
                    "app_secret": "sec_tieba_test",
                    "backend": "opencode",
                    "owner_open_ids": ["ou_owner_001"],
                    "plugins": {
                        "config": {
                            "tieba": {
                                "cookie": "BDUSS=owner_secret_cookie_123",
                                "allow_cookie_in_groups": False,
                                "owner_only": False,
                                "request_delay_ms": 200,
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
        }
        state.BASE_DIR = self.base_dir
        state.CONFIG_PATH = self.base_dir / "config.json"
        state.cfg = state.load_config()
        plugin_manager.reset()
        self.api = self._make_api()
        plugin_manager.load_all(api=self.api, force=True)
        self.plugin = next(p for p in plugin_manager._plugins if p.name == "tieba")
        self.assertIsNotNone(self.plugin)

    def _make_api(self) -> PluginAPI:
        def _get_cfg(name: str) -> dict:
            return dict(((state.cfg.get("plugins") or {}).get("config") or {}).get(name) or {})

        return PluginAPI(
            base_dir=self.base_dir,
            logger=logging.getLogger("gravbox.test.tieba"),
            run_tool_script=lambda script, args, timeout=30: "",
            get_session_model=lambda ctx: None,
            send_reply=lambda chat_id, reply_to, text, **kw: "om_sent_1",
            spawn_subagent=lambda *a, **kw: (True, "bg_1", "ok"),
            get_plugin_config=_get_cfg,
            group_bus=None,
        )

    def tearDown(self) -> None:
        plugin_manager.reset()
        for k, v in self.orig_attrs.items():
            setattr(state, k, v)
        self.tmp.cleanup()

    def _ctx(self, *, is_owner_p2p: bool) -> state.RequestContext:
        ws = self.base_dir / "ws"
        ws.mkdir(parents=True, exist_ok=True)
        return state.RequestContext(
            chat_id="oc_p2p" if is_owner_p2p else "oc_group_1",
            chat_type="p2p" if is_owner_p2p else "group",
            sender_open_id="ou_owner_001" if is_owner_p2p else "ou_other_999",
            sender_label="owner" if is_owner_p2p else "guest",
            is_owner_p2p=is_owner_p2p,
            session_key="p2p:oc_p2p" if is_owner_p2p else "group:oc_group_1",
            legacy_session_key=None,
            workspace_dir=ws,
            inbox_dir=ws,
            out_dir=ws,
            image_allowed_roots=(str(ws),),
            file_allowed_roots=(str(ws),),
            is_owner_sender=is_owner_p2p,
        )

    def test_ast_metadata_discovery(self) -> None:
        meta = mobile_node._parse_plugin_file_metadata(REPO_ROOT / "plugins" / "tieba.example.py", "tieba")
        self.assertEqual(meta["name"], "tieba")
        self.assertEqual(meta["version"], "1.0.0")
        self.assertEqual(meta["scope"], "all")
        self.assertIn("/tieba", meta["commands"])
        self.assertTrue(meta["has_agent_instructions"])

    def test_owner_vs_group_cookie_isolation_and_prompt_hint(self) -> None:
        cfg = self.plugin._cfg(self.api)
        owner_cli = self.plugin._get_client(self.api, cfg, use_cookie=True)
        group_cli = self.plugin._get_client(self.api, cfg, use_cookie=False)
        self.assertEqual(owner_cli.get_cookie_map().get("BDUSS"), "owner_secret_cookie_123")
        self.assertNotIn("BDUSS", group_cli.get_cookie_map())

        # Prompt hint only injected for Owner private chat
        p_owner = self.plugin.on_before_prompt(self._ctx(is_owner_p2p=True), "帮我看看杭州吧", self.api)
        self.assertIn("[百度贴吧只读浏览能力]", p_owner)
        # Idempotent
        self.assertEqual(self.plugin.on_before_prompt(self._ctx(is_owner_p2p=True), p_owner, self.api), p_owner)
        # Never injected for group/non-owner
        p_group = self.plugin.on_before_prompt(self._ctx(is_owner_p2p=False), "帮我看看杭州吧", self.api)
        self.assertEqual(p_group, "帮我看看杭州吧")

    def test_command_dispatch_auto_detect_and_owner_only(self) -> None:
        def fake_fetch(url: str, headers: dict[str, str], cookies: dict[str, str]):
            if "/f?kw=" in url:
                return 200, url, _sample_forum_html(kw="杭州"), "text/html; charset=utf-8"
            if "/p/totalComment" in url:
                return 200, url, json.dumps({"errno": 0, "data": {"comment_list": {}}}), "application/json"
            if "/p/1234567890" in url:
                return 200, url, _sample_thread_html(), "text/html; charset=utf-8"
            if "/p/comment?" in url:
                return 200, url, '<li class="lzl_single_post"><span class="lzl_content_main">楼中楼测试</span></li>', "text/html; charset=utf-8"
            return 200, url, "<html><body>home</body></html>", "text/html; charset=utf-8"

        self.plugin._client_override = tieba_ctl.TiebaClient(request_delay_ms=0, fetch_override=fake_fetch)

        # Help
        ok, out, _ = self.plugin.handle_command(self._ctx(is_owner_p2p=True), "/tieba", ["/tieba"], "/tieba", self.api)
        self.assertTrue(ok)
        self.assertIn("/tieba forum", out)

        # Bare forum name auto-detect
        ok, out, title = self.plugin.handle_command(self._ctx(is_owner_p2p=True), "/tieba", ["/tieba", "杭州"], "/tieba 杭州", self.api)
        self.assertTrue(ok)
        self.assertEqual(title, "百度贴吧 · 主题列表")
        self.assertIn("置顶公告贴", out)

        # Bare tid auto-detect with flags
        ok, out, title = self.plugin.handle_command(
            self._ctx(is_owner_p2p=True),
            "/tieba",
            ["/tieba", "1234567890", "lz", "nocomment"],
            "/tieba 1234567890 lz nocomment",
            self.api,
        )
        self.assertTrue(ok)
        self.assertEqual(title, "百度贴吧 · 帖子正文")
        self.assertIn("测试帖子标题", out)
        self.assertIn("只看楼主", out)

        # Comments subcommand
        ok, out, title = self.plugin.handle_command(
            self._ctx(is_owner_p2p=False),
            "/tieba",
            ["/tieba", "comments", "1234567890", "100001"],
            "/tieba comments 1234567890 100001",
            self.api,
        )
        self.assertTrue(ok)
        self.assertEqual(title, "百度贴吧 · 楼中楼")
        self.assertIn("楼中楼测试", out)

        # owner_only gate blocks non-owner
        state.cfg["plugins"]["config"]["tieba"]["owner_only"] = True
        ok, out, _ = self.plugin.handle_command(self._ctx(is_owner_p2p=False), "/tieba", ["/tieba", "杭州"], "/tieba 杭州", self.api)
        self.assertTrue(ok)
        self.assertIn("仅管理员私聊可用", out)

    def test_autonomy_prompt_exposes_tieba_even_for_internal_only_bot(self) -> None:
        shutil.copy2(REPO_ROOT / "plugins" / "autonomy.example.py", self.base_dir / "plugins" / "autonomy.py")
        plugin_manager.reset()
        auto_api = self._make_api()
        plugin_manager.load_all(api=auto_api, force=True)
        auto_plugin = next(p for p in plugin_manager._plugins if p.name == "autonomy")
        self.assertIsNotNone(auto_plugin)
        cfg = auto_plugin._cfg(auto_api)
        st = auto_plugin._load_state(auto_api, cfg)
        limits = auto_plugin._effective_limits(st, cfg)
        dt = datetime.datetime(2026, 12, 28, 14, 0, tzinfo=datetime.timezone(datetime.timedelta(hours=8)))

        # Even when peripheral_trusted=False (internal_only), tieba_ctl.py is still available!
        prompt = auto_plugin._build_autonomous_prompt(
            auto_api,
            cfg,
            st,
            limits,
            peripherals={"peripheral_trusted": False, "trust_reason": "仅限内部"},
            activity="browse_web",
            cost=1,
            inbox=[],
            peers=[],
            dt=dt,
        )
        self.assertIn("tieba_ctl.py", prompt)
        self.assertIn("百度贴吧只读浏览可用", prompt)

        # Remove plugins/tieba.py -> hint disappears cleanly
        (self.base_dir / "plugins" / "tieba.py").unlink()
        prompt_without = auto_plugin._build_autonomous_prompt(
            auto_api,
            cfg,
            st,
            limits,
            peripherals={"peripheral_trusted": False, "trust_reason": "仅限内部"},
            activity="browse_web",
            cost=1,
            inbox=[],
            peers=[],
            dt=dt,
        )
        self.assertNotIn("tieba_ctl.py", prompt_without)

    def test_tieba_fav_commands_and_first_class_idle_browse_tieba(self) -> None:
        # 1. `/tieba fav` management (Owner allowed, group blocked from mutating)
        ok, out, _ = self.plugin.handle_command(
            self._ctx(is_owner_p2p=False),
            "/tieba",
            ["/tieba", "fav", "add", "图拉丁"],
            "/tieba fav add 图拉丁",
            self.api,
        )
        self.assertTrue(ok)
        self.assertIn("仅限管理员私聊", out)

        ok, out, _ = self.plugin.handle_command(
            self._ctx(is_owner_p2p=True),
            "/tieba",
            ["/tieba", "fav", "add", "图拉丁吧", "数码"],
            "/tieba fav add 图拉丁吧 数码",
            self.api,
        )
        self.assertTrue(ok)
        self.assertIn("图拉丁吧", out)
        self.assertIn("数码吧", out)

        # 2. First-class `browse_tieba` in autonomy works even for internal_only bots (1 pt, dedup + forum sync)
        shutil.copy2(REPO_ROOT / "plugins" / "autonomy.example.py", self.base_dir / "plugins" / "autonomy.py")
        plugin_manager.reset()
        auto_api = self._make_api()
        plugin_manager.load_all(api=auto_api, force=True)
        auto_plugin = next(p for p in plugin_manager._plugins if p.name == "autonomy")
        auto_plugin._probe_peripherals_override = lambda _api, _cfg: {
            "peripheral_trusted": False,
            "trust_reason": "仅内部模式",
            "desktop_ready": False,
            "phone_ready": False,
        }
        seen_prompts: list[str] = []

        def fake_llm(prompt: str):
            seen_prompts.append(prompt)
            return (
                True,
                '[[LIFE_PLAN:{"summary":"逛了图拉丁吧看到一个离谱装机贴","mood":"乐子人","energy_delta":-3,'
                '"x_channel":"none","next_state":"active_browsing","liked":[],"bookmarked":["图拉丁神贴"],'
                '"next_activity":"browse_tieba","next_wake_mins":60,"next_reason":"待会再逛逛",'
                '"tieba_tids":["88881111","88882222"],"tieba_forums":["显卡吧"],'
                '"peer_bot_message":null,"share_with_owner":""}]]',
            )

        auto_plugin._llm_runner_override = fake_llm
        tz8 = datetime.timezone(datetime.timedelta(hours=8))
        t0 = datetime.datetime.now(tz8).replace(hour=15, minute=0, second=0, microsecond=0).timestamp()
        res = auto_plugin.run_cycle(api=auto_api, requested_activity="tieba", manual=True, now_override=t0)
        self.assertTrue(res["ok"])
        self.assertEqual(res["activity"], "browse_tieba")
        self.assertEqual(res["cost"], 1)
        self.assertEqual(res["life_state"], "active_browsing")
        self.assertEqual(len(seen_prompts), 1)
        self.assertIn("百度贴吧空闲浏览状态", seen_prompts[0])
        self.assertIn("图拉丁吧", seen_prompts[0])

        # Verify dedup tid & bot-discovered forum synced to tieba/state.json and next prompt!
        tb_state = json.loads((self.base_dir / "tieba" / "state.json").read_text(encoding="utf-8"))
        self.assertIn("88881111", tb_state["seen_tids"])
        self.assertIn("显卡", tb_state["favorite_forums"])

        # `/life` status displays Tieba readiness & count
        ok_s, status_text, _ = auto_plugin.handle_command(
            self._ctx(is_owner_p2p=True), "/life", ["/life"], "/life", auto_api
        )
        self.assertTrue(ok_s)
        self.assertIn("贴吧空闲浏览：✅ 已就绪", status_text)
        self.assertIn("已看去重 `2` 贴", status_text)

        # Next cycle with bot-planned `next_activity="browse_tieba"` honors self-plan AND receives seen_tids dedup list
        res2 = auto_plugin.run_cycle(api=auto_api, requested_activity="auto", manual=True, now_override=t0 + 3600)
        self.assertTrue(res2["ok"])
        self.assertEqual(res2["activity"], "browse_tieba")
        self.assertIn("88881111", seen_prompts[1])

        # When planned_next_activity is "auto", after `browse_tieba` it naturally alternates to `web_study`
        st_cur = auto_plugin._load_state(auto_api, auto_plugin._cfg(auto_api), now=t0 + 5400)
        st_cur["planned_next_activity"] = "auto"
        auto_plugin._save_state(auto_api, st_cur)
        res2b = auto_plugin.run_cycle(api=auto_api, requested_activity="auto", manual=True, now_override=t0 + 5400)
        self.assertTrue(res2b["ok"])
        self.assertEqual(res2b["activity"], "web_study")

        # 3. When plugins/tieba.py is removed, requesting `browse_tieba` downgrades cleanly
        (self.base_dir / "plugins" / "tieba.py").unlink()
        res3 = auto_plugin.run_cycle(api=auto_api, requested_activity="tieba", manual=True, now_override=t0 + 7200)
        self.assertTrue(res3["ok"])
        self.assertEqual(res3["activity"], "web_study")

    def test_personal_commands_parsers_sync_auth_and_strict_owner_rbac(self) -> None:
        mylike_html = """
        <table>
          <tr>
            <td><a href="/f?kw=%E5%9B%BE%E6%8B%89%E4%B8%81" title="图拉丁">图拉丁</a></td>
            <td><a class="cur_exp" href="/f/like/level?kw=x">1234</a></td>
            <td><a class="like_badge"><div class="like_badge_title">装机大佬</div><div class="like_badge_lv">9</div></a></td>
            <td></td>
          </tr>
          <tr>
            <td><a href="/f?kw=python" title="python">python</a></td>
            <td><a class="cur_exp" href="/f/like/level?kw=y">320</a></td>
            <td><a class="like_badge"><div class="like_badge_title">码农</div><div class="like_badge_lv">6</div></a></td>
            <td></td>
          </tr>
        </table>
        <a href="/f/like/mylike?&pn=2">下一页</a>
        """
        store_html = """
        <ul>
          <li class="feed_item clearfix feed_favts">
            <div class="favth_col1"><span class="favth_item_title"><a class="itb_thread" href="/p/90001122" title="神级装机攻略">神级装机攻略</a></span></div>
            <div class="favth_col2"><span class="favth_item_author"><a class="itb_user" href="/home/main">作者甲</a></span></div>
            <div class="favth_col3"><a class="j_favth_item_new" href="/p/90001122?pid=1">有新回复</a></div>
          </li>
        </ul>
        <a href="/i/i/storethread?&pn=2">下一页</a>
        """
        replyme_html = """
        <ul>
          <li class="feed_item clearfix feed_replyme">
            <div class="replyme_user"><a href="/p/90001122?pid=555">热心吧友：</a></div>
            <div class="replyme_content"><a href="/p/90001122?pid=555">确实牛逼！</a></div>
            <div class="feed_from"><a class="itb_thread" href="/p/90001122" title="神级装机攻略">神级装机攻略</a><a class="itb_kw" href="/f?kw=x">图拉丁</a> 12-29 14:20</div>
          </li>
        </ul>
        <a href="/i/i/replyme?&pn=3">尾页</a>
        """
        myposts_json = {
            "no": 0,
            "error": "成功",
            "data": {
                "has_more": True,
                "thread_list": [
                    {
                        "thread_id": 77889900,
                        "post_id": 11223344,
                        "is_thread": 1,
                        "create_time": 1766900000,
                        "forum_name": "图拉丁",
                        "title": "晒一下新配的机器",
                        "content": "运行很稳",
                    }
                ],
            },
        }
        logged_in = {"flag": True}

        def fake_fetch(url: str, headers: dict[str, str], cookies: dict[str, str]):
            if "/f/user/json_userinfo" in url:
                if logged_in["flag"]:
                    body = json.dumps({"no": 0, "data": {"is_login": 1, "user_name_weak": "demo_user", "show_nickname": "示例昵称"}})
                else:
                    body = json.dumps({"no": 0, "data": {"is_login": 0}})
                return 200, url, body, "application/json"
            if "/f/like/mylike" in url:
                return 200, url, mylike_html, "text/html; charset=utf-8"
            if "/i/i/storethread" in url:
                return 200, url, store_html, "text/html; charset=utf-8"
            if "/i/i/replyme" in url:
                return 200, url, replyme_html, "text/html; charset=utf-8"
            if "/home/get/getthread" in url:
                return 200, url, json.dumps(myposts_json, ensure_ascii=False), "application/json"
            return 200, url, "<html><body>home</body></html>", "text/html; charset=utf-8"

        self.plugin._client_override = tieba_ctl.TiebaClient(request_delay_ms=0, fetch_override=fake_fetch)

        # 1. Strict Owner RBAC: ALL personal commands MUST be blocked in group even if allow_cookie_in_groups=True
        state.cfg["plugins"]["config"]["tieba"]["allow_cookie_in_groups"] = True
        for cmd_name in ("me", "store", "mylike", "myposts", "replyme"):
            ok, out, _ = self.plugin.handle_command(
                self._ctx(is_owner_p2p=False),
                "/tieba",
                ["/tieba", cmd_name],
                f"/tieba {cmd_name}",
                self.api,
            )
            self.assertTrue(ok)
            self.assertIn("仅限管理员私聊", out, f"RBAC failed for {cmd_name}")

        # 2. Owner p2p succeeds for all 5 personal commands
        ok, out_me, _ = self.plugin.handle_command(self._ctx(is_owner_p2p=True), "/tieba", ["/tieba", "me"], "/tieba me", self.api)
        self.assertTrue(ok)
        self.assertIn("示例昵称", out_me)
        self.assertIn("第 1 页 2 个", out_me)

        ok, out_st, _ = self.plugin.handle_command(self._ctx(is_owner_p2p=True), "/tieba", ["/tieba", "store"], "/tieba store", self.api)
        self.assertTrue(ok)
        self.assertIn("神级装机攻略", out_st)
        self.assertIn("[有新回复]", out_st)
        self.assertIn("90001122", out_st)

        ok, out_ml, _ = self.plugin.handle_command(
            self._ctx(is_owner_p2p=True), "/tieba", ["/tieba", "mylike", "sync"], "/tieba mylike sync", self.api
        )
        self.assertTrue(ok)
        self.assertIn("图拉丁吧", out_ml)
        self.assertIn("Lv.9", out_ml)
        self.assertIn("已同步 2 个关注贴吧", out_ml)
        tb_st = json.loads((self.base_dir / "tieba" / "state.json").read_text(encoding="utf-8"))
        self.assertIn("图拉丁", tb_st["favorite_forums"])
        self.assertIn("python", tb_st["favorite_forums"])

        ok, out_mp, _ = self.plugin.handle_command(self._ctx(is_owner_p2p=True), "/tieba", ["/tieba", "myposts"], "/tieba myposts", self.api)
        self.assertTrue(ok)
        self.assertIn("晒一下新配的机器", out_mp)
        self.assertIn("77889900", out_mp)

        ok, out_rm, _ = self.plugin.handle_command(self._ctx(is_owner_p2p=True), "/tieba", ["/tieba", "replyme"], "/tieba replyme", self.api)
        self.assertTrue(ok)
        self.assertIn("热心吧友", out_rm)
        self.assertIn("确实牛逼！", out_rm)

        # 3. Logged-out cookie fails cleanly with AUTH_REQUIRED
        logged_in["flag"] = False
        ok, out_unauth, _ = self.plugin.handle_command(self._ctx(is_owner_p2p=True), "/tieba", ["/tieba", "store"], "/tieba store", self.api)
        self.assertTrue(ok)
        self.assertIn("AUTH_REQUIRED", out_unauth)


if __name__ == "__main__":
    unittest.main()
