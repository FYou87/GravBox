"""
Built-in Core Owner Feishu Group Management & Persona Sync Controller (NOT a plugin).

Used by:
  1. Built-in Owner-only slash commands in `gravbox/commands.py`
     (`/groups`, `/members`, `/invite`, `/history`, `/persona`).
  2. Host-side Owner DM CLI execution (`python -m gravbox.feishu_ctl ...`), allowing the
     Owner's private DM agent to list groups, inspect members, invite users/bots, read real
     Feishu group history (including external bots), and update shared public `PERSONA.md`
     WITHOUT ever reading or printing credentials (`config.json` / `app_secret`).

Security boundary:
  - In chat routing, all commands are strictly gated behind `ctx.is_owner_p2p == True`.
  - In Linux sandboxes, `BASE_DIR` (containing `config.json` and `gravbox/`) and the shared
    bus DB are `0600/0700 root:root` and listed in `InaccessiblePaths`, so guest/group
    sandboxes can never invoke or access this controller.
"""

from __future__ import annotations

import argparse
import datetime
import sys
from typing import Any

import lark_oapi as lark

from . import feishu_io, memory_bridge, state
from .group_bus import group_bus


def _match_chat_in_items(items: list[tuple[str, str]], query: str) -> tuple[str | None, str, str]:
    """Match a chat by exact ID, unique ID prefix/suffix, exact title, or unique title substring."""
    q = (query or "").strip()
    if not q:
        return None, "", "缺少群聊参数（支持 `chat_id`、后 6 位或群名关键词）。"
    q_low = q.lower()

    # 1. Exact chat_id match
    for cid, title in items:
        if cid == q:
            return cid, title, ""
    # 2. Unique ID prefix/suffix match
    id_hits = [(cid, title) for cid, title in items if cid.endswith(q) or cid.startswith(q)]
    if len(id_hits) == 1:
        return id_hits[0][0], id_hits[0][1], ""
    if len(id_hits) > 1:
        sample = ", ".join(f"`{c}`" for c, _ in id_hits[:5])
        return None, "", f"匹配到多个群 ID，请输入更完整的前/后缀：{sample}"

    # 3. Exact title match (case-insensitive)
    exact_t = [(cid, title) for cid, title in items if title and title.lower() == q_low]
    if len(exact_t) == 1:
        return exact_t[0][0], exact_t[0][1], ""

    # 4. Unique title substring match
    sub_t = [(cid, title) for cid, title in items if title and q_low in title.lower()]
    if len(sub_t) == 1:
        return sub_t[0][0], sub_t[0][1], ""
    if len(sub_t) > 1:
        sample = "、".join(f"**{t}** (`...{state.short_id(c)}`)" for c, t in sub_t[:5])
        return None, "", f"匹配到多个群名，请改用群 ID 后 6 位：{sample}"

    return None, "", ""


def resolve_group_chat(query: str) -> tuple[str | None, str, str]:
    """Resolve a group query against local `users_acl.json` first, then live `im.v1.chat.list`."""
    q = (query or "").strip()
    if not q:
        return None, "", "缺少群聊参数（支持 `chat_id`、后 6 位或群名关键词，可先发 `/groups` 查看）。"

    with state.acl_lock:
        acl = state.load_acl()
        groups_map = acl.get("groups") or {}
    acl_items = [(cid, str((info or {}).get("title") or "").strip()) for cid, info in groups_map.items()]
    cid, title, err = _match_chat_in_items(acl_items, q)
    if cid or err:
        return cid, title, err

    # Fallback to live Feishu chat list (covers brand-new groups not yet in users_acl.json)
    ok_c, live_chats, live_err = feishu_io.list_bot_chats(page_size=100, max_items=100)
    if ok_c and live_chats:
        live_items = [(c["chat_id"], c["name"]) for c in live_chats if c.get("chat_id")]
        cid2, title2, err2 = _match_chat_in_items(live_items, q)
        if cid2 or err2:
            return cid2, title2, err2

    if q.startswith("oc_") and len(q) >= 12:
        return q, "", ""
    extra = f"（实时查群返回：{live_err}）" if (not ok_c and live_err) else ""
    return None, "", f"未找到匹配的群聊：`{q}`（可先发 `/groups` 查看机器人所在群列表）{extra}。"


def resolve_invite_targets(raw_targets: list[str]) -> tuple[dict[str, list[tuple[str, str]]], list[str]]:
    """
    Resolve human or bot invite targets into `{member_id_type: [(id, display_label), ...]}`:
      - `cli_...` -> `app_id`
      - `ou_...` -> `open_id`
      - Registered GravBox bot handle / display name (e.g. `@zcode`, `opencode`, Chinese bot name) -> `app_id`
      - Registered user short ID / alias / Feishu name in `users_acl.json` -> `open_id`
    """
    grouped: dict[str, list[tuple[str, str]]] = {}
    errors: list[str] = []
    seen_pairs: set[tuple[str, str]] = set()

    def _add(id_type: str, target_id: str, label: str) -> None:
        key = (id_type, target_id)
        if key not in seen_pairs:
            seen_pairs.add(key)
            grouped.setdefault(id_type, []).append((target_id, label))

    with state.acl_lock:
        users_map = (state.load_acl().get("users") or {})

    for raw in raw_targets:
        tok = (raw or "").strip().strip(",，;；")
        if not tok:
            continue
        if tok.startswith("cli_") and len(tok) >= 8:
            _add("app_id", tok, f"机器人 `{tok}`")
            continue
        if tok.startswith("ou_") and len(tok) >= 8:
            u = users_map.get(tok) if isinstance(users_map, dict) else None
            nm = str((u or {}).get("alias") or (u or {}).get("feishu_name") or "").strip() if isinstance(u, dict) else ""
            lbl = f"{nm} (`...{state.short_id(tok)}`)" if nm else f"用户 `...{state.short_id(tok)}`"
            _add("open_id", tok, lbl)
            continue

        # Try registered GravBox collaborating bot (handle or display name)
        bot_rec = group_bus.get_bot_record(tok)
        if bot_rec:
            aid = str(bot_rec.get("bot_app_id") or "").strip()
            bh = str(bot_rec.get("bot_handle") or "").strip()
            bn = str(bot_rec.get("bot_name") or bh).strip()
            if aid:
                _add("app_id", aid, f"🤖@{bh}（{bn}）")
            else:
                errors.append(
                    f"找到协作机器人 `@{bh}`（{bn}），但总线尚未记录其 `app_id`（请重启该机器人或直接传入 `cli_...`）。"
                )
            continue

        # Try registered human user in users_acl.json (ID suffix/prefix or alias/feishu_name)
        tok_low = tok.lstrip("@").lower()
        u_id_hits = [oid for oid in users_map if oid.endswith(tok) or oid.startswith(tok)]
        if len(u_id_hits) == 1:
            oid = u_id_hits[0]
            info = users_map.get(oid) or {}
            nm = str(info.get("alias") or info.get("feishu_name") or f"用户_{state.short_id(oid)}")
            _add("open_id", oid, f"{nm} (`...{state.short_id(oid)}`)")
            continue
        if len(u_id_hits) > 1:
            errors.append(f"`{tok}` 匹配到多个用户 ID，请提供更完整的前/后缀。")
            continue

        exact_u: list[tuple[str, str]] = []
        sub_u: list[tuple[str, str]] = []
        for oid, info in users_map.items():
            if not isinstance(info, dict):
                continue
            alias = str(info.get("alias") or "").strip()
            fname = str(info.get("feishu_name") or "").strip()
            disp = alias or fname or f"用户_{state.short_id(oid)}"
            if tok_low in (alias.lower(), fname.lower()):
                exact_u.append((oid, disp))
            elif len(tok_low) >= 2 and (tok_low in alias.lower() or tok_low in fname.lower()):
                sub_u.append((oid, disp))
        if len(exact_u) == 1:
            oid, disp = exact_u[0]
            _add("open_id", oid, f"{disp} (`...{state.short_id(oid)}`)")
            continue
        if len(exact_u) == 0 and len(sub_u) == 1:
            oid, disp = sub_u[0]
            _add("open_id", oid, f"{disp} (`...{state.short_id(oid)}`)")
            continue
        if len(exact_u) > 1 or len(sub_u) > 1:
            errors.append(f"`{tok}` 匹配到多个用户昵称，请改用 `ou_...` 或后 6 位 ID。")
            continue

        errors.append(
            f"无法识别邀请目标 `{tok}`（支持 `cli_...` 机器人 App ID、`ou_...` 用户 Open ID、同机协作机器人名如 `@zcode`，或已登记用户昵称/ID后6位）。"
        )

    return grouped, errors


def format_groups_report() -> tuple[bool, str]:
    ok, chats, err = feishu_io.list_bot_chats(page_size=50, max_items=100)
    if not ok:
        return (
            False,
            f"⚠️ 调取飞书群列表失败：`{err}`\n（请确认飞书应用已开启 `im:chat:readonly` 或 `im:chat` 权限并已发布生效。）",
        )
    with state.acl_lock:
        acl_groups = (state.load_acl().get("groups") or {})
    lines = [f"**飞书机器人所在群聊（实时接口共 {len(chats)} 个）**"]
    if not chats:
        lines.append("- （当前尚未加入任何飞书群聊）")
    else:
        for idx, c in enumerate(chats, 1):
            cid = c["chat_id"]
            name = c["name"] or f"未命名群_{state.short_id(cid)}"
            ginfo = acl_groups.get(cid) if isinstance(acl_groups, dict) else None
            flags: list[str] = []
            if isinstance(ginfo, dict):
                if ginfo.get("blocked"):
                    flags.append("🚫已封禁")
                rm = str(ginfo.get("reply_mode") or "").strip()
                if rm:
                    flags.append(f"模式 `{rm}`")
                cnt = int(ginfo.get("msg_count") or 0)
                if cnt:
                    flags.append(f"互动 {cnt}")
            if c.get("external"):
                flags.append("外部群")
            meta = f" | {' · '.join(flags)}" if flags else ""
            lines.append(f"{idx}. **{name}** (`...{state.short_id(cid)}` / `{cid}`){meta}")
    lines.append(
        "\n常用群管：`/members <群后6位或群名>` · `/invite <群> <@机器人|cli_...|ou_...|昵称>` · `/history <群> [条数]`"
    )
    return True, "\n".join(lines)


def format_members_report(chat_query: str) -> tuple[bool, str]:
    cid, title, err = resolve_group_chat(chat_query)
    if not cid:
        return False, err
    ok, members, merr = feishu_io.list_chat_members(cid)
    if not ok:
        return (
            False,
            f"⚠️ 拉取群 `...{state.short_id(cid)}` 成员失败：`{merr}`\n（请确认已开启 `im:chat.members:read` / `im:chat:readonly` 权限。）",
        )
    with state.acl_lock:
        users_map = (state.load_acl().get("users") or {})
    owners = state.get_owner_open_ids()
    disp_title = title or f"群_{state.short_id(cid)}"
    lines = [f"**群成员列表：{disp_title}** (`...{state.short_id(cid)}` · 共 {len(members)} 人)"]
    if not members:
        lines.append("- （暂无可见成员）")
    else:
        for idx, m in enumerate(members[:80], 1):
            mid = m["member_id"]
            mname = m["name"] or f"成员_{state.short_id(mid)}"
            u = users_map.get(mid) if isinstance(users_map, dict) else None
            alias = str((u or {}).get("alias") or "").strip() if isinstance(u, dict) else ""
            role = " · Owner" if mid in owners else ""
            alias_tag = f"（备注：{alias}）" if alias and alias != mname else ""
            lines.append(f"{idx}. **{mname}**{alias_tag}{role} — `...{state.short_id(mid)}` (`{mid}`)")
        if len(members) > 80:
            lines.append(f"…（其余 {len(members) - 80} 人已省略）")
    lines.append("\n提示：飞书 `chat_members.get` 接口主要返回人类成员；同机协作机器人列表请发 `/bots`。")
    return True, "\n".join(lines)


def execute_invite_report(chat_query: str, raw_targets: list[str]) -> tuple[bool, str]:
    cid, title, err = resolve_group_chat(chat_query)
    if not cid:
        return False, err
    grouped, parse_errs = resolve_invite_targets(raw_targets)
    if not grouped:
        return False, "未能解析出任何有效邀请目标：\n" + "\n".join(f"- {e}" for e in parse_errs)

    disp_title = title or f"群_{state.short_id(cid)}"
    lines = [f"**群聊邀请结果：{disp_title}** (`...{state.short_id(cid)}`)"]
    any_ok = False
    for id_type, pairs in grouped.items():
        ids = [p[0] for p in pairs]
        lbl_map = {p[0]: p[1] for p in pairs}
        ok_i, res, ierr = feishu_io.invite_chat_members(cid, ids, member_id_type=id_type)
        if not ok_i:
            lines.append(
                f"- ❌ 调用飞书 `chat_members.create`（`{id_type}`）失败：`{ierr}`"
                f"（请确认已开启 `im:chat.members:write` 权限，且被拉机器人已发布并开启机器人能力）"
            )
            continue
        any_ok = True
        invited = res.get("invited") or []
        invalid = res.get("invalid_id_list") or []
        not_ex = res.get("not_existed_id_list") or []
        pending = res.get("pending_approval_id_list") or []
        if invited:
            lines.append("- ✅ 已拉入：" + "、".join(lbl_map.get(x, f"`{x}`") for x in invited))
            if id_type == "app_id":
                bots_by_aid = group_bus.list_known_bots_by_app_id()
                for x in invited:
                    rec = bots_by_aid.get(x)
                    if rec and rec.get("bot_handle"):
                        group_bus.record_bot_group(cid, bot_handle=rec["bot_handle"])
        if pending:
            lines.append("- ⏳ 等待群主审批：" + "、".join(lbl_map.get(x, f"`{x}`") for x in pending))
        if invalid:
            lines.append("- ⚠️ 无效/不在可用范围：" + "、".join(lbl_map.get(x, f"`{x}`") for x in invalid))
        if not_ex:
            lines.append("- ⚠️ 不存在 ID：" + "、".join(lbl_map.get(x, f"`{x}`") for x in not_ex))

    if parse_errs:
        lines.append("\n**未识别的目标**")
        for pe in parse_errs:
            lines.append(f"- {pe}")
    return any_ok, "\n".join(lines)


def format_history_report(chat_query: str, limit: int = 15) -> tuple[bool, str]:
    cid, title, err = resolve_group_chat(chat_query)
    if not cid:
        return False, err
    eff_limit = max(1, min(int(limit), 50))
    ok, items, herr = feishu_io.fetch_chat_history(cid, limit=eff_limit, use_cache=False)
    if not ok:
        return (
            False,
            f"⚠️ 拉取群 `...{state.short_id(cid)}` 飞书历史消息失败：`{herr}`\n"
            f"（请确认飞书应用已开启 `im:message.group_msg` / `im:message:readonly` 权限并已发布。）",
        )
    with state.acl_lock:
        users_map = (state.load_acl().get("users") or {})
    bots_by_app_id = group_bus.list_known_bots_by_app_id()
    disp_title = title or f"群_{state.short_id(cid)}"
    lines = [f"**飞书真实群消息记录：{disp_title}** (`...{state.short_id(cid)}` · 最近 {len(items)} 条，含外部机器人)"]
    if not items:
        lines.append("- （暂无可读消息记录）")
    else:
        for m in items:
            ts_str = ""
            if m.get("created_at"):
                try:
                    ts_str = datetime.datetime.fromtimestamp(float(m["created_at"])).strftime("%m-%d %H:%M")
                except Exception:
                    ts_str = ""
            sender_lbl = group_bus.resolve_feishu_sender_label(m, users_map, bots_by_app_id)
            body = " ".join(str(m.get("content") or "").split())
            if len(body) > 220:
                body = body[:217] + "…"
            prefix = f"[{ts_str}] " if ts_str else ""
            lines.append(f"- {prefix}**{sender_lbl}**：{body}")
    return True, "\n".join(lines)


def format_persona_command(
    ctx: state.RequestContext | None,
    body: str,
    allow_host_cli: bool = False,
) -> tuple[bool, str, str]:
    cleaned = (body or "").strip()
    if not cleaned:
        cur = memory_bridge.read_bot_persona(max_chars=4000)
        if cur:
            return (
                True,
                f"**当前机器人共享公开人设 (`PERSONA.md`)**\n\n{cur}\n\n---\n"
                f"更新：`/persona <人设与群聊规则>` · 清空：`/persona clear`\n"
                f"（所有群聊下一条消息实时只读同步；管理员私密 `MEMORY.md` 依然绝对隔离永不进群。）",
                "机器人共享人设",
            )
        return (
            True,
            "当前尚未设置 `PERSONA.md`。\n"
            "设置后，所有群聊会自动实时只读同步这份公开人设与说话风格，而你的私密 `MEMORY.md` 永远不会进入群聊。\n\n"
            "用法：`/persona <人设描述>`（清空：`/persona clear`）",
            "机器人共享人设",
        )
    if cleaned.lower() in ("clear", "reset", "清空", "删除"):
        ok_p, msg_p = memory_bridge.write_bot_persona(ctx, "", allow_host_cli=allow_host_cli)
    else:
        ok_p, msg_p = memory_bridge.write_bot_persona(ctx, cleaned, allow_host_cli=allow_host_cli)
    return ok_p, msg_p, "人设已更新" if ok_p else "操作失败"


def _init_host_client() -> None:
    state.cfg = state.load_config()
    state.api_client = (
        lark.Client.builder()
        .app_id(state.cfg["app_id"])
        .app_secret(state.cfg["app_secret"])
        .log_level(lark.LogLevel.ERROR)
        .build()
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m gravbox.feishu_ctl",
        description="GravBox core Owner host CLI for Feishu group management & PERSONA.md sync.",
    )
    sub = parser.add_subparsers(dest="action", required=True)

    sub.add_parser("groups", help="List Feishu groups this bot belongs to")

    p_mem = sub.add_parser("members", help="List members of a Feishu group")
    p_mem.add_argument("chat", help="chat_id, last 6 chars, or group title keyword")

    p_inv = sub.add_parser("invite", help="Invite user(s) and/or bot(s) into a Feishu group")
    p_inv.add_argument("chat", help="chat_id, last 6 chars, or group title keyword")
    p_inv.add_argument("targets", nargs="+", help="cli_... app_id, ou_... open_id, @bot handle/name, or user alias/suffix")

    p_hist = sub.add_parser("history", help="Fetch real Feishu group message history (including external bots)")
    p_hist.add_argument("chat", help="chat_id, last 6 chars, or group title keyword")
    p_hist.add_argument("--limit", "-n", type=int, default=15, help="Number of recent messages (1-50, default 15)")

    p_per = sub.add_parser("persona", help="View, update, or clear shared public PERSONA.md")
    p_per.add_argument("mode", nargs="?", default="get", choices=("get", "set", "clear"))
    p_per.add_argument("content", nargs="*", help="New persona content (for mode=set)")

    args = parser.parse_args(argv)
    if args.action == "persona":
        if args.mode == "get":
            _, txt, _ = format_persona_command(None, "", allow_host_cli=True)
            print(txt)
            return 0
        if args.mode == "clear":
            ok, txt, _ = format_persona_command(None, "clear", allow_host_cli=True)
            print(txt)
            return 0 if ok else 1
        new_body = " ".join(args.content).strip()
        if not new_body:
            print("用法：python -m gravbox.feishu_ctl persona set <公开人设内容>", file=sys.stderr)
            return 2
        ok, txt, _ = format_persona_command(None, new_body, allow_host_cli=True)
        print(txt)
        return 0 if ok else 1

    _init_host_client()
    if args.action == "groups":
        ok, txt = format_groups_report()
    elif args.action == "members":
        ok, txt = format_members_report(args.chat)
    elif args.action == "invite":
        ok, txt = execute_invite_report(args.chat, args.targets)
    elif args.action == "history":
        ok, txt = format_history_report(args.chat, limit=args.limit)
    else:
        return 2

    print(txt)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
