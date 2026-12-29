"""
GravBox Read-Only Baidu Tieba Reader Plugin (`/tieba`).

Pure Python stdlib (zero Node.js / zero pip dependencies) — works identically across ALL
GravBox backends (`agy`, `opencode`, `codex`, `claude`, `dsh`, `zcode`), both Linux servers
and Android Termux, and does NOT require external phone/desktop peripheral trust!

Enable it by:
  1. Copying this template into `<BASE_DIR>/plugins/tieba.py` (or toggling it in Android App -> Plugins):
       cp plugins/tieba.example.py plugins/tieba.py
       sudo systemctl restart feishu-agy.service

Security & Compliance:
  - Strictly HTTP GET read-only (NEVER posts, replies, DMs, or contacts strangers).
  - NEVER attempts to bypass Baidu security verification / CAPTCHA — stops cleanly and informs user.
  - Owner's optional `plugins.config.tieba.cookie` / `TIEBA_COOKIE` is NEVER printed to output
    and by default is ONLY used for Owner private chat (`allow_cookie_in_groups: false`).

Optional `config.json` -> `plugins.config.tieba`:
  {
    "cookie": "",
    "allow_cookie_in_groups": false,
    "owner_only": false,
    "favorite_forums": [],
    "request_delay_ms": 800,
    "max_pages_per_call": 5,
    "timeout_ms": 15000,
    "max_output_chars": 12000,
    "inject_prompt_hint": true
  }
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import sys
import threading
import time
from typing import Any

from gravbox import state
from gravbox.plugins import GravBoxPlugin, PluginAPI
from gravbox.state import RequestContext

_TIEBA_AGENT_INSTRUCTIONS = (
    "百度贴吧只读浏览能力（纯内部 HTTP GET，不占手机/浏览器外设，所有后端均可用）："
    "管理员私聊可直接执行 `python3 tools/tieba_ctl.py forum <吧名或链接> [--page N] [--pages M] [--json]`、"
    "`python3 tools/tieba_ctl.py thread <tid或链接> [--page N] [--pages M] [--see-lz] [--no-comments] [--json]`、"
    "`python3 tools/tieba_ctl.py comments <tid> <postId> [--page N] [--pages M] [--json]`，"
    "以及已配登录态后的个人只读命令 `me`（登录态）、`store`（我的收藏贴）、`mylike`（我关注的吧）、`myposts`（我的发帖）、`replyme`（回复我的），"
    "或由用户发 `/tieba <吧名|帖子链接|tid|comments|me|store|mylike|myposts|replyme|fav>` 读取。"
    "合规红线：仅只读抓取，严禁发帖/回帖/私信陌生人；遇到百度安全验证立即停止并提示用户，绝不绕过验证。"
)

_OWNER_TIEBA_PROMPT_HINT = f"""[百度贴吧只读浏览能力]
{_TIEBA_AGENT_INSTRUCTIONS}
[/百度贴吧只读浏览能力]"""

_TIEBA_USAGE = (
    "**百度贴吧只读浏览用法（`/tieba`）**\n"
    "- `/tieba <吧名>` 或 `/tieba forum <吧名或吧链接> [page=1] [pages=1]`：查看某个吧的主题列表\n"
    "- `/tieba <帖子tid或链接>` 或 `/tieba thread <tid或链接> [page=1] [pages=1] [lz] [nocomment]`：读取帖子楼层与楼中楼\n"
    "- `/tieba comments <tid> <postId> [page=1] [pages=1]`：翻页查看指定楼层的楼中楼\n"
    "- `/tieba fav [list|add <吧名...>|rm <吧名>|clear]`：管理空闲自动刷贴吧时的常逛吧列表\n"
    "- **个人只读命令（严格仅管理员私聊可用，需已配置 Cookie）**：\n"
    "  - `/tieba me`：查看当前登录账号状态\n"
    "  - `/tieba store [page=1] [pages=1]`：查看我的贴吧收藏贴\n"
    "  - `/tieba mylike [page=1] [pages=1] [sync]`：查看我关注的吧（加 `sync` 一键同步到常逛列表）\n"
    "  - `/tieba myposts [page=1] [pages=1]`：查看我的发帖记录\n"
    "  - `/tieba replyme [page=1] [pages=1]`：查看回复我的消息\n"
    "- 仅只读浏览（不发帖/不回帖/不绕过百度安全验证）。"
)


def _normalize_forum_name(raw: str) -> str:
    s = re.sub(r"\s+", "", str(raw or "").strip())
    if len(s) > 1 and s.endswith("吧"):
        s = s[:-1]
    return s[:32]


def _tieba_state_path(base_dir: Path) -> Path:
    return base_dir / "tieba" / "state.json"


def _load_tieba_state(base_dir: Path) -> dict[str, Any]:
    default: dict[str, Any] = {
        "favorite_forums": [],
        "seen_tids": [],
        "last_browse_ts": 0.0,
    }
    p = _tieba_state_path(base_dir)
    if p.is_file():
        try:
            raw = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                default.update(raw)
        except Exception:
            pass
    default["favorite_forums"] = [
        _normalize_forum_name(x) for x in (default.get("favorite_forums") or []) if _normalize_forum_name(x)
    ][:30]
    default["seen_tids"] = [str(x).strip() for x in (default.get("seen_tids") or []) if str(x).strip().isdigit()][-80:]
    return default


def _save_tieba_state(base_dir: Path, st: dict[str, Any]) -> None:
    p = _tieba_state_path(base_dir)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(st, ensure_ascii=False, indent=2), encoding="utf-8")
    try:
        os.chmod(tmp, 0o600)
    except Exception:
        pass
    os.replace(tmp, p)
    try:
        os.chmod(p, 0o600)
    except Exception:
        pass


def _import_tieba_ctl(api: PluginAPI | None = None) -> Any:
    """Import `tools.tieba_ctl` cleanly whether running from repo root or per-bot Mode B dir."""
    for base in (api.base_dir if api is not None else state.BASE_DIR, state.REPO_DIR):
        tools_dir = base / "tools"
        if (tools_dir / "tieba_ctl.py").is_file():
            s_dir = str(tools_dir)
            if s_dir not in sys.path:
                sys.path.insert(0, s_dir)
            break
    import tieba_ctl  # type: ignore[import-not-found]

    return tieba_ctl


def _parse_kv_flags(tokens: list[str]) -> dict[str, Any]:
    out: dict[str, Any] = {"page": None, "pages": 1, "see_lz": None, "with_comments": True, "as_json": False}
    for tok in tokens:
        low = tok.strip().lower()
        if not low:
            continue
        if low in ("lz", "see_lz", "--see-lz", "只看楼主"):
            out["see_lz"] = True
        elif low in ("nocomment", "nocomments", "--no-comments", "无楼中楼"):
            out["with_comments"] = False
        elif low in ("json", "--json"):
            out["as_json"] = True
        elif low.startswith("page=") and low[5:].isdigit():
            out["page"] = max(1, int(low[5:]))
        elif low.startswith("p=") and low[2:].isdigit():
            out["page"] = max(1, int(low[2:]))
        elif low.startswith("pages=") and low[6:].isdigit():
            out["pages"] = max(1, int(low[6:]))
        elif low.isdigit() and out["page"] is None:
            out["page"] = max(1, int(low))
    return out


class TiebaReaderPlugin(GravBoxPlugin):
    name = "tieba"
    version = "1.0.0"
    description = "百度贴吧只读浏览插件：支持所有后端读取吧列表、帖子正文与楼中楼，零 Node 依赖，不绕过安全验证 (/tieba)"
    scope = "all"
    commands = {"/tieba"}
    lock_free_commands = {"/tieba"}
    agent_instructions = _TIEBA_AGENT_INSTRUCTIONS
    help_lines = (
        "- **`/tieba <吧名|帖子链接|tid|comments tid postId>`**：只读浏览百度贴吧主题列表、帖子楼层与楼中楼",
    )

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._clients: dict[tuple[str, int, int], Any] = {}
        self._client_override: Any = None  # Injectable for unit tests

    @staticmethod
    def _cfg(api: PluginAPI) -> dict[str, Any]:
        raw = api.get_plugin_config("tieba") or {}
        cookie = str(raw.get("cookie") or "").strip() or (os.environ.get("TIEBA_COOKIE") or "").strip()
        raw_favs = raw.get("favorite_forums")
        cfg_favs = (
            [_normalize_forum_name(x) for x in raw_favs if _normalize_forum_name(x)][:30]
            if isinstance(raw_favs, list)
            else []
        )
        return {
            "cookie": cookie,
            "allow_cookie_in_groups": bool(raw.get("allow_cookie_in_groups", False)),
            "owner_only": bool(raw.get("owner_only", False)),
            "favorite_forums": cfg_favs,
            "request_delay_ms": max(200, min(10000, int(raw.get("request_delay_ms", 800)))),
            "max_pages_per_call": max(1, min(20, int(raw.get("max_pages_per_call", 5)))),
            "timeout_ms": max(3000, min(60000, int(raw.get("timeout_ms", 15000)))),
            "max_output_chars": max(1000, min(100000, int(raw.get("max_output_chars", 12000)))),
            "inject_prompt_hint": bool(raw.get("inject_prompt_hint", True)),
        }

    def _get_client(self, api: PluginAPI, cfg: dict[str, Any], *, use_cookie: bool) -> Any:
        if self._client_override is not None:
            return self._client_override
        ctl = _import_tieba_ctl(api)
        eff_cookie = cfg["cookie"] if use_cookie else ""
        key = (eff_cookie, cfg["request_delay_ms"], cfg["timeout_ms"])
        with self._lock:
            cli = self._clients.get(key)
            if cli is None:
                cli = ctl.TiebaClient(
                    cookie=eff_cookie,
                    request_delay_ms=cfg["request_delay_ms"],
                    timeout_ms=cfg["timeout_ms"],
                )
                self._clients[key] = cli
            return cli

    def on_before_prompt(self, ctx: RequestContext, prompt: str, api: PluginAPI) -> str:
        # Only Owner p2p has direct host CLI access to `tools/tieba_ctl.py`
        if not ctx.is_owner_p2p:
            return prompt
        cfg = self._cfg(api)
        if not cfg["inject_prompt_hint"]:
            return prompt
        if "tools/tieba_ctl.py" in prompt or "[百度贴吧只读浏览能力]" in prompt:
            return prompt
        return f"{_OWNER_TIEBA_PROMPT_HINT}\n\n{prompt}"

    def handle_command(
        self,
        ctx: RequestContext,
        cmd: str,
        parts: list[str],
        raw_text: str,
        api: PluginAPI,
    ) -> tuple[bool, str, str | None]:
        if cmd != "/tieba":
            return False, "", None
        cfg = self._cfg(api)
        if cfg["owner_only"] and not ctx.is_owner_p2p:
            return True, "🔒 当前 `/tieba` 插件配置为仅管理员私聊可用。", "权限提示"

        if len(parts) < 2 or parts[1].strip().lower() in ("help", "-h", "--help"):
            return True, _TIEBA_USAGE, "百度贴吧浏览帮助"

        sub = parts[1].strip()
        sub_low = sub.lower()

        if sub_low in ("fav", "favs", "favorites", "常逛"):
            action = parts[2].strip().lower() if len(parts) >= 3 else "list"
            with self._lock:
                st = _load_tieba_state(api.base_dir)
                merged = list(dict.fromkeys([*cfg["favorite_forums"], *st["favorite_forums"]]))
                if action in ("list", "ls", "show"):
                    fav_text = "、".join(f"`{x}吧`" for x in merged) if merged else "（未指定，空闲刷贴吧时由 Bot 自由选吧）"
                    seen_cnt = len(st.get("seen_tids") or [])
                    return (
                        True,
                        f"**常逛贴吧列表**：{fav_text}\n"
                        f"- 已记录去重帖子：`{seen_cnt}` 贴（空闲自动刷贴吧时会优先跳过已看贴）\n"
                        "- 管理用法：`/tieba fav add <吧名1> [吧名2...]` · `/tieba fav rm <吧名>` · `/tieba fav clear`",
                        "常逛贴吧列表",
                    )
                if not ctx.is_owner_p2p:
                    return True, "🔒 修改常逛贴吧列表仅限管理员私聊操作。", "权限提示"
                if action in ("add", "set", "+"):
                    raw_names = [tok for tok in parts[3:] for tok in re.split(r"[,，、\s]+", tok) if tok.strip()]
                    added = [_normalize_forum_name(x) for x in raw_names if _normalize_forum_name(x)]
                    if not added:
                        return True, "用法：`/tieba fav add <吧名1> [吧名2...]`（如 `/tieba fav add 图拉丁 显卡`）", "参数提示"
                    new_list = list(dict.fromkeys([*st["favorite_forums"], *added]))[:30]
                    st["favorite_forums"] = new_list
                    st["last_browse_ts"] = float(st.get("last_browse_ts") or time.time())
                    _save_tieba_state(api.base_dir, st)
                    all_now = list(dict.fromkeys([*cfg["favorite_forums"], *new_list]))
                    return (
                        True,
                        "✅ 已更新常逛贴吧：" + "、".join(f"`{x}吧`" for x in all_now),
                        "常逛贴吧已更新",
                    )
                if action in ("rm", "del", "remove", "-"):
                    raw_names = [tok for tok in parts[3:] for tok in re.split(r"[,，、\s]+", tok) if tok.strip()]
                    targets = {_normalize_forum_name(x) for x in raw_names if _normalize_forum_name(x)}
                    if not targets:
                        return True, "用法：`/tieba fav rm <吧名>`", "参数提示"
                    st["favorite_forums"] = [x for x in st["favorite_forums"] if x not in targets]
                    _save_tieba_state(api.base_dir, st)
                    all_now = list(dict.fromkeys([*cfg["favorite_forums"], *st["favorite_forums"]]))
                    rem_str = "、".join(f"`{x}吧`" for x in all_now) if all_now else "（已清空，由 Bot 自由选吧）"
                    return True, f"✅ 已移除指定贴吧。当前列表：{rem_str}", "常逛贴吧已更新"
                if action == "clear":
                    st["favorite_forums"] = []
                    _save_tieba_state(api.base_dir, st)
                    return True, "✅ 已清空动态常逛贴吧列表（`config.json` 中静态配置不受影响）。", "常逛贴吧已清空"
                return True, "用法：`/tieba fav [list|add <吧名...>|rm <吧名>|clear]`", "参数提示"

        if sub_low in ("me", "whoami", "info", "我的"):
            if not ctx.is_owner_p2p:
                return True, "🔒 查看贴吧个人登录态、收藏、关注与消息记录仅限管理员私聊使用。", "权限提示"
            ctl = _import_tieba_ctl(api)
            client = self._get_client(api, cfg, use_cookie=True)
            flags = _parse_kv_flags(parts[2:])
            try:
                return True, ctl.run_me(client, as_json=flags["as_json"]), "百度贴吧 · 登录状态"
            except ctl.TiebaError as exc:
                return True, f"⚠️ [{exc.code}] {exc}", "百度贴吧读取提示"

        if sub_low in ("store", "stores", "bookmark", "bookmarks", "收藏", "我的收藏"):
            if not ctx.is_owner_p2p:
                return True, "🔒 查看贴吧个人登录态、收藏、关注与消息记录仅限管理员私聊使用。", "权限提示"
            ctl = _import_tieba_ctl(api)
            client = self._get_client(api, cfg, use_cookie=True)
            flags = _parse_kv_flags(parts[2:])
            try:
                out = ctl.run_store(
                    client,
                    page=flags["page"] or 1,
                    pages=flags["pages"],
                    as_json=flags["as_json"],
                    max_pages_per_call=cfg["max_pages_per_call"],
                    max_output_chars=cfg["max_output_chars"],
                )
                return True, out, "百度贴吧 · 我的收藏"
            except ctl.TiebaError as exc:
                return True, f"⚠️ [{exc.code}] {exc}", "百度贴吧读取提示"

        if sub_low in ("mylike", "likes", "following", "关注", "关注的吧", "我喜欢的吧"):
            if not ctx.is_owner_p2p:
                return True, "🔒 查看贴吧个人登录态、收藏、关注与消息记录仅限管理员私聊使用。", "权限提示"
            ctl = _import_tieba_ctl(api)
            client = self._get_client(api, cfg, use_cookie=True)
            extra_tokens = [t.strip().lower() for t in parts[2:]]
            do_sync = any(t in ("sync", "--sync", "同步") for t in extra_tokens)
            flags = _parse_kv_flags(parts[2:])
            try:
                out, forum_names = ctl.run_mylike(
                    client,
                    page=flags["page"] or 1,
                    pages=flags["pages"],
                    as_json=flags["as_json"],
                    max_pages_per_call=cfg["max_pages_per_call"],
                    max_output_chars=cfg["max_output_chars"],
                )
                if do_sync and forum_names and not flags["as_json"]:
                    with self._lock:
                        st = _load_tieba_state(api.base_dir)
                        normed = [_normalize_forum_name(x) for x in forum_names if _normalize_forum_name(x)]
                        st["favorite_forums"] = list(dict.fromkeys([*st["favorite_forums"], *normed]))[:30]
                        st["last_browse_ts"] = float(st.get("last_browse_ts") or time.time())
                        _save_tieba_state(api.base_dir, st)
                    out += f"\n\n✅ 已同步 {len(forum_names)} 个关注贴吧到空闲常逛列表（`/tieba fav` 查看）。"
                return True, out, "百度贴吧 · 我关注的吧"
            except ctl.TiebaError as exc:
                return True, f"⚠️ [{exc.code}] {exc}", "百度贴吧读取提示"

        if sub_low in ("myposts", "posts", "mytie", "发帖", "我的发帖"):
            if not ctx.is_owner_p2p:
                return True, "🔒 查看贴吧个人登录态、收藏、关注与消息记录仅限管理员私聊使用。", "权限提示"
            ctl = _import_tieba_ctl(api)
            client = self._get_client(api, cfg, use_cookie=True)
            flags = _parse_kv_flags(parts[2:])
            try:
                out = ctl.run_myposts(
                    client,
                    page=flags["page"] or 1,
                    pages=flags["pages"],
                    as_json=flags["as_json"],
                    max_pages_per_call=cfg["max_pages_per_call"],
                    max_output_chars=cfg["max_output_chars"],
                )
                return True, out, "百度贴吧 · 我的发帖"
            except ctl.TiebaError as exc:
                return True, f"⚠️ [{exc.code}] {exc}", "百度贴吧读取提示"

        if sub_low in ("replyme", "replies", "mentions", "回复我的", "消息"):
            if not ctx.is_owner_p2p:
                return True, "🔒 查看贴吧个人登录态、收藏、关注与消息记录仅限管理员私聊使用。", "权限提示"
            ctl = _import_tieba_ctl(api)
            client = self._get_client(api, cfg, use_cookie=True)
            flags = _parse_kv_flags(parts[2:])
            try:
                out = ctl.run_replyme(
                    client,
                    page=flags["page"] or 1,
                    pages=flags["pages"],
                    as_json=flags["as_json"],
                    max_pages_per_call=cfg["max_pages_per_call"],
                    max_output_chars=cfg["max_output_chars"],
                )
                return True, out, "百度贴吧 · 回复我的"
            except ctl.TiebaError as exc:
                return True, f"⚠️ [{exc.code}] {exc}", "百度贴吧读取提示"

        ctl = _import_tieba_ctl(api)
        use_cookie = ctx.is_owner_p2p or cfg["allow_cookie_in_groups"]
        client = self._get_client(api, cfg, use_cookie=use_cookie)

        try:
            if sub_low in ("forum", "f", "吧"):
                if len(parts) < 3:
                    return True, "用法：`/tieba forum <吧名或吧链接> [page=1] [pages=1]`", "参数提示"
                flags = _parse_kv_flags(parts[3:])
                out = ctl.run_forum(
                    client,
                    kw_or_url=parts[2],
                    page=flags["page"],
                    pages=flags["pages"],
                    as_json=flags["as_json"],
                    max_pages_per_call=cfg["max_pages_per_call"],
                    max_output_chars=cfg["max_output_chars"],
                )
                return True, out, "百度贴吧 · 主题列表"

            if sub_low in ("thread", "t", "p", "贴", "帖"):
                if len(parts) < 3:
                    return True, "用法：`/tieba thread <tid或帖子链接> [page=1] [pages=1] [lz] [nocomment]`", "参数提示"
                flags = _parse_kv_flags(parts[3:])
                out = ctl.run_thread(
                    client,
                    tid_or_url=parts[2],
                    page=flags["page"],
                    pages=flags["pages"],
                    see_lz=flags["see_lz"],
                    with_comments=flags["with_comments"],
                    as_json=flags["as_json"],
                    max_pages_per_call=cfg["max_pages_per_call"],
                    max_output_chars=cfg["max_output_chars"],
                )
                return True, out, "百度贴吧 · 帖子正文"

            if sub_low in ("comments", "comment", "c", "lzl", "楼中楼"):
                if len(parts) < 4:
                    return True, "用法：`/tieba comments <tid> <postId> [page=1] [pages=1]`", "参数提示"
                flags = _parse_kv_flags(parts[4:])
                out = ctl.run_comments(
                    client,
                    tid_or_url=parts[2],
                    post_id=parts[3],
                    page=flags["page"] or 1,
                    pages=flags["pages"],
                    as_json=flags["as_json"],
                    max_pages_per_call=cfg["max_pages_per_call"],
                    max_output_chars=cfg["max_output_chars"],
                )
                return True, out, "百度贴吧 · 楼中楼"

            # Smart auto-detect: tid / thread URL -> thread; forum URL / bare forum name -> forum
            flags = _parse_kv_flags(parts[2:])
            if sub.isdigit() or re.search(r"/p/\d+|[?&](?:tid|kz)=\d+", sub, re.IGNORECASE):
                out = ctl.run_thread(
                    client,
                    tid_or_url=sub,
                    page=flags["page"],
                    pages=flags["pages"],
                    see_lz=flags["see_lz"],
                    with_comments=flags["with_comments"],
                    as_json=flags["as_json"],
                    max_pages_per_call=cfg["max_pages_per_call"],
                    max_output_chars=cfg["max_output_chars"],
                )
                return True, out, "百度贴吧 · 帖子正文"

            out = ctl.run_forum(
                client,
                kw_or_url=sub,
                page=flags["page"],
                pages=flags["pages"],
                as_json=flags["as_json"],
                max_pages_per_call=cfg["max_pages_per_call"],
                max_output_chars=cfg["max_output_chars"],
            )
            return True, out, "百度贴吧 · 主题列表"

        except ctl.TiebaError as exc:
            return True, f"⚠️ [{exc.code}] {exc}", "百度贴吧读取提示"
        except Exception as exc:
            api.logger.warning("tieba plugin error: %s", exc)
            return True, f"⚠️ 贴吧读取异常：{exc}", "百度贴吧异常"


PLUGIN = TiebaReaderPlugin()
