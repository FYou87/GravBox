"""Built-in universal commands, Owner admin commands, and RBAC-enforced plugin command routing."""

from __future__ import annotations

import copy
import re
import subprocess
import threading
import time
from typing import Any

from . import backends, feishu_ctl, feishu_io, memory_bridge, models, state, subagents
from .group_bus import group_bus
from .plugins import PluginAPI, plugin_manager

_plugin_reload_lock = threading.Lock()


def _get_plugin_config(plugin_name: str) -> dict[str, Any]:
    with state.cfg_lock:
        p_cfg = state.cfg.get("plugins") or {}
        if not isinstance(p_cfg, dict):
            return {}
        cfg_map = p_cfg.get("config") or {}
        if not isinstance(cfg_map, dict):
            return {}
        val = cfg_map.get(plugin_name) or cfg_map.get(plugin_name.lower()) or {}
        return dict(val) if isinstance(val, dict) else {}


def build_plugin_api() -> PluginAPI:
    return PluginAPI(
        base_dir=state.BASE_DIR,
        logger=state.log,
        run_tool_script=state.run_tool_script,
        get_session_model=models.get_session_model,
        send_reply=feishu_io.send_reply,
        spawn_subagent=subagents.spawn_background_subagent,
        get_plugin_config=_get_plugin_config,
        group_bus=group_bus,
    )


def reload_plugins_live(api: PluginAPI | None = None) -> dict[str, Any]:
    """Thread-safely reload `plugins` config from disk and hot-reload plugins without restarting."""
    with _plugin_reload_lock:
        try:
            fresh_cfg = state.load_config()
        except Exception as exc:
            state.log.warning("Live plugin reload failed to read config: %s", exc)
            return {
                "ok": False,
                "error": str(exc),
                "loaded": [item["name"] for item in plugin_manager.list_plugins()],
                "errors": plugin_manager.get_load_errors(),
                "ts": time.time(),
            }

        with state.cfg_lock:
            if "plugins" in fresh_cfg:
                raw_p = fresh_cfg.get("plugins")
                state.cfg["plugins"] = copy.deepcopy(raw_p) if isinstance(raw_p, dict) else {}
            else:
                state.cfg.pop("plugins", None)

        eff_api = api or build_plugin_api()
        plugin_manager.load_all(api=eff_api, force=True)
        loaded_names = [item["name"] for item in plugin_manager.list_plugins()]
        errors = plugin_manager.get_load_errors()
        ts = time.time()
        state.log.info(
            "Live plugin reload completed: loaded=%s errors=%d",
            loaded_names,
            len(errors),
        )
        return {
            "ok": True,
            "loaded": loaded_names,
            "errors": errors,
            "ts": ts,
        }


def hid_fallback(ctx: state.RequestContext) -> str:
    return f"relay_{state.short_id(ctx.chat_id)}_{int(time.time())}"


def _match_id_key(mapping: dict, query: str) -> tuple[str | None, str]:
    q = (query or "").strip()
    if not q:
        return None, "缺少 ID 参数。"
    if q in mapping:
        return q, ""
    matches = [k for k in mapping if k.endswith(q) or k.startswith(q)]
    if len(matches) == 1:
        return matches[0], ""
    if len(matches) > 1:
        sample = ", ".join(f"`{m}`" for m in matches[:5])
        return None, f"匹配到多个 ID，请输入更完整的前/后缀：{sample}"
    return None, f"未找到匹配的 ID：`{q}`（可先发 `/users` 查看列表）。"


def handle_admin_command(
    ctx: state.RequestContext,
    cmd: str,
    parts: list[str],
    raw_text: str,
) -> tuple[bool, str, str | None]:
    """Owner-only user/group/plugin management commands (only reachable when ctx.is_owner_p2p is True)."""
    if cmd == "/groups":
        _, report = feishu_ctl.format_groups_report()
        return True, report, "飞书群聊列表"

    if cmd == "/members":
        split2 = raw_text.split(None, 1)
        if len(split2) < 2 or not split2[1].strip():
            return True, "用法：`/members <群chat_id或后6位或群名关键词>`（先发 `/groups` 查看群列表）。", "参数提示"
        _, report = feishu_ctl.format_members_report(split2[1].strip())
        return True, report, "群成员列表"

    if cmd == "/invite":
        if len(parts) < 3:
            return (
                True,
                "用法：`/invite <群chat_id或后6位或群名> <目标1> [目标2 ...]`\n"
                "目标支持：`cli_...`（飞书机器人 App ID）、`ou_...`（用户 Open ID）、同机协作机器人标识或昵称（如 `@zcode`、`@opencode`）、或已登记用户的昵称/ID后6位。",
                "参数提示",
            )
        _, report = feishu_ctl.execute_invite_report(parts[1].strip(), parts[2:])
        return True, report, "群聊邀请结果"

    if cmd == "/history":
        if len(parts) < 2:
            return True, "用法：`/history <群chat_id或后6位或群名> [条数，默认15，上限50]`。", "参数提示"
        limit = 15
        chat_q = parts[1].strip()
        if len(parts) >= 3:
            if parts[-1].isdigit():
                limit = int(parts[-1])
                chat_q = " ".join(parts[1:-1]).strip()
            else:
                chat_q = " ".join(parts[1:]).strip()
        _, report = feishu_ctl.format_history_report(chat_q, limit=limit)
        return True, report, "飞书真实群消息"

    if cmd == "/persona":
        split2 = raw_text.split(None, 1)
        body = split2[1].strip() if len(split2) >= 2 else ""
        _, reply_txt, title_txt = feishu_ctl.format_persona_command(ctx, body)
        return True, reply_txt, title_txt

    if cmd == "/botnames":
        split2 = raw_text.split(None, 1)
        body = split2[1].strip() if len(split2) >= 2 else ""
        _, reply_txt, title_txt = feishu_ctl.format_botnames_command(body)
        return True, reply_txt, title_txt

    if cmd in ("/plugins", "/plugin"):
        sub = parts[1].strip().lower() if len(parts) >= 2 else ""
        if sub in ("reload", "refresh", "重载", "刷新"):
            res = reload_plugins_live()
            if not res.get("ok"):
                return (
                    True,
                    f"⚠️ 插件热重载失败：`{res.get('error', 'unknown')}`（当前已加载插件保持不变）。",
                    "插件热重载失败",
                )
            loaded = plugin_manager.list_plugins()
            errors = res.get("errors") or {}
            lines = [f"🔄 **插件已热重载生效（无需重启，已加载 {len(loaded)} 个）**"]
            if not loaded:
                lines.append("- （暂无已加载插件）")
            else:
                for item in loaded:
                    cmds_txt = ", ".join(f"`{c}`" for c in item["commands"]) or "（仅 Hook）"
                    scope_badge = "🔒Owner" if item["scope"] == "owner" else "🌐All"
                    agent_badge = " | 🤖Agent指南" if item.get("has_agent_instructions") else ""
                    desc = f" — {item['description']}" if item["description"] else ""
                    lines.append(
                        f"- **{item['name']}** `v{item['version']}` | {scope_badge}{agent_badge} | 指令：{cmds_txt}{desc} (`{item['source']}`)"
                    )
            if errors:
                lines.append("\n**加载失败**")
                for name, err in errors.items():
                    lines.append(f"- `{name}`：{err}")
            return True, "\n".join(lines), "插件已热重载"

        loaded = plugin_manager.list_plugins()
        errors = plugin_manager.get_load_errors()
        lines = [f"**已加载插件（{len(loaded)} 个）**"]
        if not loaded:
            lines.append("- （暂无已加载插件；将 `*.py` 放入 `plugins/` 目录即可自动加载，参考 `plugins/sysinfo.example.py`）")
        else:
            for item in loaded:
                cmds_txt = ", ".join(f"`{c}`" for c in item["commands"]) or "（仅 Hook）"
                scope_badge = "🔒Owner" if item["scope"] == "owner" else "🌐All"
                agent_badge = " | 🤖Agent指南" if item.get("has_agent_instructions") else ""
                desc = f" — {item['description']}" if item["description"] else ""
                lines.append(
                    f"- **{item['name']}** `v{item['version']}` | {scope_badge}{agent_badge} | 指令：{cmds_txt}{desc} (`{item['source']}`)"
                )
        if errors:
            lines.append("\n**加载失败**")
            for name, err in errors.items():
                lines.append(f"- `{name}`：{err}")
        lines.append("\n配置提示：修改 `config.json` 中 `plugins` 后发送 `/plugins reload` 即可零重启热重载生效。")
        return True, "\n".join(lines), "插件列表"

    if cmd == "/users":
        with state.acl_lock:
            acl = state.load_acl()
        users = acl.get("users") or {}
        groups = acl.get("groups") or {}
        models_map = acl.get("models") or {}
        owners = state.get_owner_open_ids()

        lines = ["**已登记用户（私聊自动隔离目录）**"]
        if not users:
            lines.append("- （暂无记录）")
        else:
            sorted_u = sorted(users.items(), key=lambda kv: str(kv[1].get("last_seen", "")), reverse=True)
            for oid, info in sorted_u[:40]:
                role = "Owner" if oid in owners else "Guest"
                name = info.get("alias") or info.get("feishu_name") or f"用户_{state.short_id(oid)}"
                st_txt = "🚫已封禁" if info.get("blocked") else "✅正常"
                cnt = info.get("msg_count", 0)
                last_t = info.get("last_seen", "-")
                u_model = next((m for sk, m in models_map.items() if sk.startswith(f"p2p:{oid}:") and m), "")
                m_tag = f" | 模型 `{u_model}`" if u_model else ""
                lines.append(
                    f"- **{name}** (`...{state.short_id(oid)}`) | {role} | {st_txt} | 消息 {cnt}{m_tag} | 最近 {last_t}"
                )

        lines.append("\n**已登记群聊（每群独立目录，强制低权限沙箱）**")
        if not groups:
            lines.append("- （暂无群聊记录）")
        else:
            sorted_g = sorted(groups.items(), key=lambda kv: str(kv[1].get("last_seen", "")), reverse=True)
            for cid, info in sorted_g[:30]:
                st_txt = "🚫已封禁" if info.get("blocked") else "✅正常"
                cnt = info.get("msg_count", 0)
                last_t = info.get("last_seen", "-")
                g_model = models_map.get(f"group:{cid}", "")
                m_tag = f" | 模型 `{g_model}`" if g_model else ""
                g_title = str(info.get("title") or "").strip()
                g_disp = f"**{g_title}** (`...{state.short_id(cid)}`)" if g_title else f"群 `...{state.short_id(cid)}` (`{cid}`)"
                lines.append(
                    f"- {g_disp} | {st_txt} | 消息 {cnt}{m_tag} | 最近 {last_t}"
                )

        lines.append(
            "\n管理指令：`/alias <后6位> <昵称>` · `/setmodel <后6位> <编号|模型|default>` · `/block <后6位>` · `/unblock <后6位>` · `/blockgroup <后6位>` · `/resetuser <后6位>`"
        )
        return True, "\n".join(lines), "用户与群聊列表"

    if cmd == "/setmodel":
        split3 = raw_text.split(None, 2)
        if len(split3) < 3:
            return True, "用法：`/setmodel <open_id或chat_id或后6位> <编号|模型ID|default>`。", "参数提示"
        target_q = split3[1].strip()
        model_q = split3[2].strip()
        with state.acl_lock:
            acl = state.load_acl()
            matched_u, _ = _match_id_key(acl.get("users") or {}, target_q)
            matched_g, _ = _match_id_key(acl.get("groups") or {}, target_q)
        target_keys: list[str] = []
        target_is_owner_only = False
        if matched_g:
            target_keys.append(f"group:{matched_g}")
        if matched_u:
            with state.sessions_lock:
                sess = state.load_sessions()
            for sk in sess:
                if sk.startswith(f"p2p:{matched_u}:"):
                    target_keys.append(sk)
            if not matched_g and matched_u in state.get_owner_open_ids():
                target_is_owner_only = True
        target_backend = backends.get_owner_backend() if target_is_owner_only else backends.get_guest_backend()
        catalog = models.get_available_models(backend_name=target_backend.name)
        mid, mlabel, merr = models.resolve_model_choice(model_q, catalog)
        if merr or mid is None:
            return True, merr or "无效模型。", "参数提示"
        if not target_keys:
            return True, f"未找到 `{target_q}` 对应的活跃会话 Key（需对方先发过至少一条消息）。", "未找到会话"
        for sk in target_keys:
            models.set_session_model(sk, mid)
        shown = f"`{mid}`（{mlabel}）" if mid else "**系统默认**"
        return True, f"已为 `{target_keys[0]}` 设置模型：{shown}。", "模型已设置"

    if cmd == "/alias":
        split3 = raw_text.split(None, 2)
        if len(split3) < 3:
            return True, "用法：`/alias <open_id或后6位> <昵称>`（如 `/alias a3f9c2 张三`）。", "参数提示"
        target_q = split3[1].strip()
        nickname = split3[2].strip()
        if not nickname or len(nickname) > 32:
            return True, "昵称长度需在 1~32 字符之间。", "参数提示"
        with state.acl_lock:
            acl = state.load_acl()
            matched, err = _match_id_key(acl["users"], target_q)
            if not matched:
                return True, err, "未找到用户"
            acl["users"][matched]["alias"] = nickname
            state.save_acl(acl)
        return True, f"已将用户 `...{state.short_id(matched)}` 的昵称设为 **{nickname}**（群聊发言标识立即生效）。", "昵称已更新"

    if cmd in ("/block", "/unblock"):
        if len(parts) < 2:
            return True, f"用法：`{cmd} <open_id或后6位>`。", "参数提示"
        do_block = cmd == "/block"
        owners = state.get_owner_open_ids()
        with state.acl_lock:
            acl = state.load_acl()
            matched, err = _match_id_key(acl["users"], parts[1])
            if not matched:
                return True, err, "未找到用户"
            if do_block and matched in owners:
                return True, "无法封禁管理员（Owner）账号。", "操作拒绝"
            acl["users"][matched]["blocked"] = do_block
            state.save_acl(acl)
        verb = "已封禁" if do_block else "已解封"
        return True, f"{verb}用户 `...{state.short_id(matched)}`。", f"用户{verb}"

    if cmd in ("/blockgroup", "/unblockgroup"):
        if len(parts) < 2:
            return True, f"用法：`{cmd} <chat_id或后6位>`。", "参数提示"
        do_block = cmd == "/blockgroup"
        with state.acl_lock:
            acl = state.load_acl()
            matched, err = _match_id_key(acl["groups"], parts[1])
            if not matched:
                return True, err, "未找到群聊"
            acl["groups"][matched]["blocked"] = do_block
            state.save_acl(acl)
        verb = "已封禁" if do_block else "已解封"
        return True, f"{verb}群聊 `...{state.short_id(matched)}`。", f"群聊{verb}"

    if cmd == "/resetuser":
        if len(parts) < 2:
            return True, "用法：`/resetuser <open_id或chat_id或后6位>`。", "参数提示"
        q = parts[1].strip()
        if len(q) < 4:
            return True, "为防误清会话，请输入至少 4 位 ID 前/后缀（如后 6 位）。", "参数提示"

        def _session_key_matches(sk: str, query: str) -> bool:
            if sk == query:
                return True
            segs = sk.split(":")
            id_segs = segs[1:] if segs and segs[0] in ("p2p", "group") else segs
            return any(seg == query or seg.endswith(query) or seg.startswith(query) for seg in id_segs)

        with state.sessions_lock:
            s = state.load_sessions()
            to_del = [k for k in s if _session_key_matches(k, q)]
            if len(to_del) > 1 and q not in s:
                sample = ", ".join(f"`{k}`" for k in to_del[:5])
                return True, f"匹配到多个会话，请输入更完整的 ID：{sample}", "匹配不唯一"
            for k in to_del:
                s.pop(k, None)
            if to_del:
                state.save_sessions(s)
        if not to_del:
            return True, f"未在活跃会话中找到匹配 `{q}` 的记录。", "会话重置"
        return True, f"已清空会话 `{to_del[0]}` 的上下文。", "会话已重置"

    return False, "", None


def handle_builtin_command(
    ctx: state.RequestContext,
    text: str,
    reply_to_msg_id: str = "",
    api: PluginAPI | None = None,
) -> tuple[bool, str, str | None]:
    low = text.strip()
    parts = low.split()
    cmd = parts[0].lower() if parts else ""
    eff_api = api or build_plugin_api()
    plugin_manager.ensure_loaded(api=eff_api)

    # 1. Universal core commands available to everyone (Owner, Guest p2p, Group)
    if cmd in ("/new", "/reset", "新对话", "重置对话"):
        if state.is_unified_brain_enabled():
            is_boss = ctx.is_owner_p2p or ctx.is_owner_sender or state.is_owner_user(ctx.sender_open_id, chat_type=ctx.chat_type)
            if not is_boss:
                return (
                    True,
                    "当前机器人处于「单脑软隔离模式」，仅管理员可重置全局主脑会话；日常聊新话题直接说就行。",
                    "单脑保护",
                )
            with state.sessions_lock:
                s = state.load_sessions()
                s.pop(state.UNIFIED_BRAIN_SESSION_KEY, None)
                state.save_sessions(s)
            group_bus.reset_brain_cursors()
            return (
                True,
                "已重置全局统一主脑会话（`unified_brain`）及群增量游标，下一条消息将开启全新主脑（长期 `MEMORY.md` / `PERSONA.md` / `evolve.db` 不受影响）。",
                "主脑已重置",
            )
        with state.sessions_lock:
            s = state.load_sessions()
            s.pop(ctx.session_key, None)
            if ctx.chat_type == "group":
                s.pop(f"group:{ctx.chat_id}", None)
                s.pop(f"group_owner:{ctx.chat_id}", None)
            if ctx.legacy_session_key:
                s.pop(ctx.legacy_session_key, None)
            state.save_sessions(s)
        if ctx.chat_type == "group":
            return True, "已清空本群当前对话上下文，下一条 `@机器人` 消息将开启全新对话（本群 `MEMORY.md` 长期记忆不受影响）。", "群会话已重置"
        return True, "已开启全新对话，之前上下文已清空。直接发消息即可开始。", "会话已重置"

    if cmd in ("/model", "/models"):
        active_backend = backends.get_backend_for_context(ctx)
        catalog = models.get_available_models(backend_name=active_backend.name)
        if len(parts) < 2:
            cur = models.get_session_model(ctx)
            cur_txt = f"`{cur}`" if cur else "**系统默认**"
            lines = [f"当前后端：`{active_backend.display_name}` | 当前会话模型：{cur_txt}", ""]
            for idx, (mid, label) in enumerate(catalog, 1):
                mark = " ✅" if cur and mid == cur else ""
                lines.append(f"{idx}. `{mid}` — {label}{mark}")
            lines.append("\n切换方式：`/model <编号|模型ID|关键词>`（如 `/model 2`、`/model default` 恢复默认）。")
            return True, "\n".join(lines), "模型切换"
        model_q = low.split(None, 1)[1].strip()
        mid, mlabel, merr = models.resolve_model_choice(model_q, catalog)
        if merr or mid is None:
            return True, merr or "无效模型。", "模型切换"
        model_key = f"group:{ctx.chat_id}" if ctx.chat_type == "group" else ctx.session_key
        models.set_session_model(model_key, mid)
        if mid:
            return True, f"已切换当前会话模型为 **`{mid}`**（{mlabel}），下一条消息及后台子 Agent 立即生效（不影响其他用户）。", "模型已切换"
        return True, "已恢复当前会话为 **系统默认模型**，下一条消息立即生效。", "模型已重置"

    if cmd in ("/task", "/bg"):
        split2 = low.split(None, 1)
        if len(split2) < 2 or not split2[1].strip():
            return True, "用法：`/task <长任务描述>`（示例：`/task 写一个带导出功能的网页并打包发我`）。派发后不卡当前聊天，后台子 Agent 跑完自动推送结果。", "后台子 Agent"
        task_prompt = split2[1].strip()
        ok_sp, tid, err_sp = subagents.spawn_background_subagent(ctx, reply_to_msg_id, task_prompt)
        if not ok_sp:
            return True, err_sp, "任务未启动"
        cur_m = models.get_session_model(ctx) or "默认"
        task_preview = re.sub(r"\s+", " ", task_prompt)[:120]
        return (
            True,
            f"🚀 已派发后台子 Agent 执行长任务：**`#{tid}`**\n"
            f"- 模型：`{cur_m}`\n"
            f"- 任务：{task_preview}\n"
            f"- 期间你可以继续正常聊天（不阻塞），完成后自动推送结果与附件。\n"
            f"- 随时发 `/tasks` 查进度，发 `/cancel {tid}` 中止。",
            f"后台子 Agent 已启动 #{tid}",
        )

    if cmd == "/tasks":
        show_all = ctx.is_owner_p2p and len(parts) > 1 and parts[1].lower() == "all"
        with state.bg_tasks_lock:
            items = [
                t
                for t in state.bg_tasks.values()
                if show_all or subagents.task_matches_context(t, ctx)
            ]
        items.sort(key=lambda t: t.created_at, reverse=True)
        if not items:
            return True, "当前没有后台子 Agent 任务记录。发送 `/task <任务内容>` 可派发后台长任务。", "后台任务列表"
        icon_map = {
            "queued": "⏳排队中",
            "running": "🔄执行中",
            "done": "✅已完成",
            "failed": "❌失败",
            "timeout": "⏱️超时",
            "cancelled": "🛑已中止",
        }
        now = time.time()
        lines = ["**后台子 Agent 任务列表**"]
        for t in items[:15]:
            touched = subagents.refresh_task_touched_files(t, force=False) if t.status == "running" else []
            with state.bg_tasks_lock:
                elapsed = (t.finished_at or now) - (t.started_at or t.created_at)
                who = f" | {t.sender_label}" if (show_all or ctx.chat_type == "group") else ""
                trig_badge = " | 自动后台" if str(t.trigger_source or "").startswith("auto_") else ""
                cur_act = t.current_action
                steps = t.steps_count
                delivered = list(t.delivered_files)
                st_str = icon_map.get(t.status, t.status)
                model_str = t.model or "默认"
                summary_str = t.summary
            lines.append(
                f"- `#{t.task_id}` {st_str} | {state.format_duration(elapsed)} | `{model_str}`{trig_badge}{who} — {summary_str}"
            )
            if t.status == "running":
                details: list[str] = []
                if cur_act:
                    details.append(f"当前：{cur_act}" + (f"（{steps}步）" if steps > 0 else ""))
                if touched:
                    details.append(f"近期文件：`{', '.join(touched[:4])}`")
                if details:
                    lines.append(f"  ↳ {' | '.join(details)}")
            elif delivered:
                lines.append(f"  ↳ 产出文件：`{', '.join(delivered[:4])}`")
        lines.append("\n中止运行中任务：`/cancel <任务ID>`")
        return True, "\n".join(lines), "后台任务列表"

    if cmd == "/cancel":
        if len(parts) < 2:
            return True, "用法：`/cancel <任务ID>`（先发 `/tasks` 查看 ID）。", "参数提示"
        ok_c, msg_c = subagents.cancel_background_subagent(ctx, parts[1])
        return True, msg_c, "任务已中止" if ok_c else "中止失败"

    if cmd == "/sharememory":
        is_owner = state.is_owner_user(ctx.sender_open_id, chat_type=ctx.chat_type)
        if len(parts) < 2:
            cur = memory_bridge.get_user_share_memory_flag(ctx.sender_open_id)
            st_txt = "✅ 已开启" if cur else "🔒 已关闭"
            if is_owner:
                rule_txt = (
                    "（管理员安全策略：私密 `MEMORY.md` **永不进群**；开启时仅只读带入公开画像 `PROFILE.md` "
                    "以及自动过滤持仓/密钥后的近期非敏感私聊衔接，可用 `/profile` 管理画像或 `/sharememory clear` 清空近期私聊缓冲）"
                )
            else:
                rule_txt = (
                    "（开启时，你在群里发言会自动只读带入你的 `PROFILE.md` / 私聊 `MEMORY.md` 及与本机器人的近期私聊摘要；"
                    "关闭后群聊完全不读取你的私聊记忆；私聊间始终严格隔离）"
                )
            return (
                True,
                f"你的「跨群个人记忆只读带入」当前状态：**{st_txt}**\n{rule_txt}\n\n切换方式：`/sharememory on`、`/sharememory off` 或 `/sharememory clear`。",
                "跨群记忆设置",
            )
        arg = parts[1].strip().lower()
        if arg in ("on", "true", "1", "open", "开", "开启"):
            memory_bridge.set_user_share_memory_flag(ctx.sender_open_id, True)
            extra = "（管理员仅只读带入 `PROFILE.md` 与自动脱敏后的近期非敏感私聊衔接，私密 `MEMORY.md` 绝不进群）" if is_owner else "（之后你在群里发言时，机器人将只读参考你的个人记忆与近期私聊摘要）"
            return True, f"✅ 已开启跨群个人记忆带入{extra}。", "跨群记忆已开启"
        if arg in ("off", "false", "0", "close", "关", "关闭"):
            memory_bridge.set_user_share_memory_flag(ctx.sender_open_id, False)
            return True, "🔒 已关闭跨群个人记忆带入（后续你在群里发言时，机器人不会读取你的私聊记忆、画像或近期私聊摘要）。", "跨群记忆已关闭"
        if arg in ("clear", "reset", "清空"):
            memory_bridge.clear_recent_dm(ctx.sender_open_id)
            return True, "🧹 已清空你的「近期私聊跨群衔接缓冲」（不影响长期 `MEMORY.md` 或 `PROFILE.md`）。", "缓冲已清空"
        return True, "用法：`/sharememory [on|off|clear]`。", "参数提示"

    if cmd == "/profile":
        if ctx.chat_type != "p2p":
            return True, "请私聊机器人使用 `/profile` 查看或修改你的跨群公开画像（群内不直接读写个人画像）。", "公开画像"
        split2 = low.split(None, 1)
        if len(split2) < 2 or not split2[1].strip():
            cur_prof = memory_bridge.read_user_profile(ctx)
            is_owner = ctx.is_owner_p2p
            tip = (
                "管理员的私密 `MEMORY.md` 永不进群，只有 `PROFILE.md` 会在你于群里发言时只读带入。"
                if is_owner
                else "若设置了 `PROFILE.md`，你在群里发言时会优先只读带入它（代替整个私聊 `MEMORY.md`）。"
            )
            if cur_prof:
                return True, f"**当前公开画像 (`PROFILE.md`)**\n\n{cur_prof}\n\n---\n更新：`/profile <内容>` · 清空：`/profile clear`", "公开画像"
            return True, f"当前尚未设置 `PROFILE.md`。\n{tip}\n\n设置方式：`/profile 我是张三，负责前端与 Python，回答尽量简洁`", "公开画像"
        body = split2[1].strip()
        if body.lower() in ("clear", "reset", "清空", "删除"):
            ok_p, msg_p = memory_bridge.write_user_profile(ctx, "")
        else:
            ok_p, msg_p = memory_bridge.write_user_profile(ctx, body)
        return True, msg_p, "公开画像已更新" if ok_p else "操作失败"

    if cmd == "/bots":
        bots = group_bus.list_online_bots()
        self_h = group_bus.get_bot_handle()
        max_hops = group_bus.get_max_hops()
        paused, rem = group_bus.is_group_paused(ctx.chat_id) if ctx.chat_type == "group" else (False, 0.0)
        lines = [f"**群聊协作总线在线机器人（本机标识：`@{self_h}` · 最大接棒 {max_hops} 棒）**"]
        if not bots:
            active_b = backends.get_backend_for_context(ctx)
            lines.append(f"- **`@{self_h}`**（{state.bot_name or '本机器人'}）| 后端 `{active_b.name}` | ✅ 当前在线")
        else:
            for b in bots:
                me = "（当前）" if b["bot_handle"] == self_h else ""
                lines.append(f"- **`@{b['bot_handle']}`**{me}（{b['bot_name']}）| 后端 `{b['backend']}` | ✅ 在线")
        if ctx.chat_type == "group":
            st_line = f"⏸️ 本群已 `/stop` 暂停（剩余约 {int(rem)}s，发 `/resume` 恢复）" if paused else "✅ 本群协作接棒正常"
            lines.append(f"\n{st_line}\n用法：`/relay <机器人标识> <任务>` · `/stop` 急停 · `/resume` 恢复")
        return True, "\n".join(lines), "在线协作机器人"

    if cmd == "/stop":
        cancelled_handoffs = group_bus.stop_group(ctx.chat_id, by_label=ctx.sender_label, pause_secs=300) if ctx.chat_type == "group" else 0
        # Also cancel any queued/running background subagent tasks in THIS session
        cancelled_bg = 0
        with state.bg_tasks_lock:
            own_task_ids = [
                t.task_id
                for t in state.bg_tasks.values()
                if subagents.task_matches_context(t, ctx) and t.status in ("queued", "running")
            ]
        for tid in own_task_ids:
            ok_c, _ = subagents.cancel_background_subagent(ctx, tid)
            if ok_c:
                cancelled_bg += 1
        if ctx.chat_type == "group":
            return (
                True,
                f"🛑 已执行群聊急停：中止待处理接棒 **{cancelled_handoffs}** 个、后台任务 **{cancelled_bg}** 个，并暂停本群机器人接棒 5 分钟（发送 `/resume` 可立即恢复）。",
                "群聊已急停",
            )
        return True, f"🛑 已中止当前会话运行中的后台任务 **{cancelled_bg}** 个。", "已中止"

    if cmd == "/resume":
        if ctx.chat_type == "group":
            group_bus.resume_group(ctx.chat_id)
            return True, "▶️ 已恢复本群机器人协作接棒。", "已恢复协作"
        return True, "当前私聊无需恢复群聊协作状态。", "提示"

    if cmd == "/relay":
        if ctx.chat_type != "group":
            return True, "`/relay <机器人标识> <任务>` 仅在群聊中使用（先发 `/bots` 查看同群在线机器人）。", "参数提示"
        split3 = low.split(None, 2)
        if len(split3) < 3 or not split3[2].strip():
            return True, "用法：`/relay <机器人标识> <任务描述>`（示例：`/relay opencode 帮我给刚才的代码补单测`；先发 `/bots` 查在线标识）。", "参数提示"
        target_bot = group_bus.resolve_bot_handle(split3[1])
        task_text = split3[2].strip()
        ok_h, hid, err_h = group_bus.enqueue_handoff(
            chat_id=ctx.chat_id,
            to_bot=target_bot,
            origin_sender_id=ctx.sender_open_id,
            origin_sender_name=ctx.sender_label,
            root_msg_id=reply_to_msg_id or hid_fallback(ctx),
            prompt=task_text,
            hop_count=1,
            from_bot=group_bus.get_bot_handle(),
        )
        if not ok_h:
            return True, f"⚠️ 无法派发接棒：{err_h}", "接棒未发送"
        return (
            True,
            f"🤝 已通过内部群总线将任务转交给 **`@{target_bot}`**（接棒 ID `#{hid}`，第 `1/{group_bus.get_max_hops()}` 棒）。对方接棒后将直接在群内回复，随时可发 `/stop` 急停。",
            "已转交协作机器人",
        )

    if cmd == "/groupinfo":
        if ctx.chat_type != "group":
            return True, "`/groupinfo` 仅在群聊中使用。", "提示"
        with state.acl_lock:
            acl = state.load_acl()
            g = (acl.get("groups") or {}).get(ctx.chat_id) or {}
        title = str(g.get("title") or "").strip() or f"群_{state.short_id(ctx.chat_id)}"
        members = g.get("members") or []
        cur_m = models.get_session_model(ctx) or "系统默认"
        active_b = backends.get_backend_for_context(ctx)
        tl_cnt = group_bus.count_messages(ctx.chat_id)
        paused, rem = group_bus.is_group_paused(ctx.chat_id)
        bots = group_bus.list_online_bots()
        bot_names = ", ".join(f"`@{b['bot_handle']}`" for b in bots) or f"`@{group_bus.get_bot_handle()}`"
        share_me = "✅开启" if memory_bridge.get_user_share_memory_flag(ctx.sender_open_id) else "🔒关闭"
        pause_txt = f"⏸️ 已暂停（剩 {int(rem)}s）" if paused else "✅ 正常"
        bus_owner, bus_mode = group_bus.get_group_free_owner(ctx.chat_id)
        local_mode = state.get_group_reply_mode(ctx.chat_id)
        eff_mode = bus_mode if (bus_owner == group_bus.get_bot_handle()) else ("at" if bus_owner else local_mode)
        mode_labels = {"at": "仅 `@` 触发 (`at`)", "free": "免 `@` 直接聊 (`free`)", "smart": "免 `@` 智能插话 (`smart`)"}
        owner_note = f" · 本群免 `@` 响应：`@{bus_owner}`" if bus_owner else ""
        owner_unsandbox_tag = (
            " · 老大发言：宿主机非沙箱（普通群友仍走沙箱）"
            if state.is_owner_group_unsandboxed_enabled(ctx.chat_id)
            else " · 全员沙箱隔离"
        )
        msg = (
            f"**群聊档案：{title}** (`...{state.short_id(ctx.chat_id)}`)\n"
            f"- 当前后端：`{active_b.display_name}` | 群模型：`{cur_m}`{owner_unsandbox_tag}\n"
            f"- 群触发模式：{mode_labels.get(eff_mode, eff_mode)}{owner_note}\n"
            f"- 已互动成员：**{len(members)}** 人 | 群近期上下文记录：**{tl_cnt}** 条\n"
            f"- 你的个人记忆进群状态：{share_me}（`/sharememory on|off`）\n"
            f"- 群协作总线：{pause_txt} | 在线机器人：{bot_names}\n"
            f"- 常用群指令：`/groupmode [at|free|smart]` · `/groupname <新群名>` · `/bots` · `/relay <bot> <任务>` · `/stop` · `/resume`"
        )
        return True, msg, "群聊信息"

    if cmd == "/groupname":
        if ctx.chat_type == "group":
            split2 = low.split(None, 1)
            if len(split2) < 2 or not split2[1].strip():
                return True, "用法：`/groupname <群名称>`（设置后，在私聊同步群记忆与 `/groupinfo` 中显示友好名称）。", "参数提示"
            new_title = split2[1].strip()
            if len(new_title) > 40:
                return True, "群名称长度需在 1~40 字符之间。", "参数提示"
            with state.acl_lock:
                acl = state.load_acl()
                g = acl.setdefault("groups", {}).setdefault(ctx.chat_id, {})
                g["title"] = new_title
                g["custom_title"] = True
                state.save_acl(acl)
            return True, f"已将本群显示名称设为 **{new_title}**（回私聊同步公共群记忆时也会显示该名称）。", "群名已更新"
        if ctx.is_owner_p2p:
            split3 = low.split(None, 2)
            if len(split3) < 3 or not split3[2].strip():
                return True, "用法：`/groupname <群chat_id或后6位> <群名称>`。", "参数提示"
            with state.acl_lock:
                acl = state.load_acl()
                matched, err = _match_id_key(acl.get("groups") or {}, split3[1].strip())
                if not matched:
                    return True, err, "未找到群聊"
                acl["groups"][matched]["title"] = split3[2].strip()[:40]
                acl["groups"][matched]["custom_title"] = True
                state.save_acl(acl)
            return True, f"已将群 `...{state.short_id(matched)}` 名称设为 **{split3[2].strip()[:40]}**。", "群名已更新"
        return True, "请在群内发送 `/groupname <名称>` 设置群显示名。", "参数提示"

    if cmd == "/groupmode":
        mode_desc = {
            "at": "仅 `@` 触发（`at`）：必须 `@机器人` 才回复，其他消息静默记入上下文",
            "free": "免 `@` 直接聊（`free`）：群里直接发消息就会回复；显式 `@` 其他人或其他机器人时绝不抢答",
            "smart": "免 `@` 智能插话（`smart`）：直接发消息由模型判断是否需介入，纯群友闲聊自动静默不刷屏",
        }
        self_h = group_bus.get_bot_handle()
        if ctx.chat_type == "group":
            if len(parts) < 2:
                bus_owner, bus_mode = group_bus.get_group_free_owner(ctx.chat_id)
                local_mode = state.get_group_reply_mode(ctx.chat_id)
                eff_mode = bus_mode if (bus_owner == self_h) else ("at" if bus_owner else local_mode)
                owner_txt = f"`@{bus_owner}`（`{bus_mode}`）" if bus_owner else "无（全部仅 `@` 触发）"
                return (
                    True,
                    f"**当前群触发模式**（本机器人 `@{self_h}`）：**`{eff_mode}`**\n"
                    f"- 本群免 `@` 主响应机器人：{owner_txt}\n\n"
                    f"可选模式：\n"
                    f"- `/groupmode at` — {mode_desc['at']}\n"
                    f"- `/groupmode free` — {mode_desc['free']}\n"
                    f"- `/groupmode smart` — {mode_desc['smart']}\n"
                    f"\n提示：多机器人同群时，对谁发 `@某机器人 /groupmode free` 即由谁接管免 `@` 响应（防抢答）；免 `@` 需飞书开放平台开启 `im:message.group_msg` 权限。",
                    "群触发模式",
                )
            raw_m = parts[1].strip().lower()
            alias_map = {
                "at": "at",
                "mention": "at",
                "off": "at",
                "close": "at",
                "关": "at",
                "free": "free",
                "all": "free",
                "on": "free",
                "open": "free",
                "开": "free",
                "smart": "smart",
                "auto": "smart",
                "智能": "smart",
            }
            new_m = alias_map.get(raw_m)
            if not new_m:
                return True, "用法：`/groupmode [at|free|smart]`（`at`=仅 `@` 回复，`free`=免 `@` 直接聊，`smart`=免 `@` 智能插话）。", "参数提示"
            state.set_group_reply_mode(ctx.chat_id, new_m)
            if new_m in ("free", "smart"):
                group_bus.set_group_free_owner(ctx.chat_id, self_h, new_m)
                return (
                    True,
                    f"✅ 已将本群切换为 **{mode_desc[new_m]}**\n"
                    f"- 本群免 `@` 主响应已绑定为 **`@{self_h}`**（同群其他机器人自动退让，不会同时抢答；显式 `@` 其他机器人仍会精准路由给对方）。\n"
                    f"- 随时可发 `/groupmode at` 恢复仅 `@` 回复，或 `@其他机器人 /groupmode {new_m}` 切换主响应。",
                    "群触发模式已更新",
                )
            group_bus.set_group_free_owner(ctx.chat_id, "", "at")
            return True, f"🔒 已恢复本群为 **{mode_desc['at']}**。", "群触发模式已更新"

        if ctx.is_owner_p2p:
            if len(parts) < 3:
                return True, "用法：`/groupmode <群chat_id或后6位> <at|free|smart>`。", "参数提示"
            raw_m = parts[2].strip().lower()
            if raw_m not in state.VALID_GROUP_REPLY_MODES:
                return True, "模式仅支持：`at`、`free`、`smart`。", "参数提示"
            with state.acl_lock:
                acl = state.load_acl()
                matched, err = _match_id_key(acl.get("groups") or {}, parts[1].strip())
            if not matched:
                return True, err, "未找到群聊"
            state.set_group_reply_mode(matched, raw_m)
            if raw_m in ("free", "smart"):
                group_bus.set_group_free_owner(matched, self_h, raw_m)
            else:
                group_bus.set_group_free_owner(matched, "", "at")
            return True, f"已将群 `...{state.short_id(matched)}` 的触发模式设为 **`{raw_m}`**（本机 `@{self_h}`）。", "群触发模式已更新"
        return True, "请在群内发送 `/groupmode [at|free|smart]` 切换群触发模式。", "参数提示"

    if cmd in ("/help", "帮助"):
        active_backend = backends.get_backend_for_context(ctx)
        plugin_help_lines = plugin_manager.get_help_lines(ctx)
        plugin_help = ("\n".join(plugin_help_lines) + "\n") if plugin_help_lines else ""

        if not ctx.is_owner_p2p:
            if ctx.chat_type == "group":
                msg = (
                    f"**GravBox（{active_backend.display_name}）飞书群聊助手 · 使用说明**\n"
                    "- **群内对话**：`@机器人` 后直接发文字、图片、图文或文件即可对话\n"
                    "- **跨群认识与公共记忆**：群内共享公共记忆并自动识别发言人（可只读衔接你的个人背景；自动保留近期群上下文与引用回复；回私聊也能同步查阅本群公共记忆）\n"
                    "- **`/groupinfo` · `/groupname <名>` · `/groupmode [at|free|smart]`**：查看群状态、命名群聊或切换免 `@` 触发模式\n"
                    "- **`/bots` · `/relay <bot> <任务>` · `/stop` · `/resume`**：多机器人同群协作、手动接棒与急停熔断\n"
                    "- **`/sharememory [on|off]`**：控制你在群里发言时是否只读带入你的私聊记忆（私聊间始终严格隔离）\n"
                    "- **`/model [编号|模型|default]`**：查看或自由切换本群模型（独立生效，不影响私聊）\n"
                    "- **`/task <长任务>`**（别名 `/bg`）：派发后台异步子 Agent 执行耗时任务，不卡群聊\n"
                    "- **`/tasks` · `/cancel <ID>`**：查看本群后台任务进度或中止任务\n"
                    f"{plugin_help}"
                    "- **`/new`**：清空本群当前对话上下文，开启全新对话\n"
                    "- **`/help`**：查看本使用说明"
                )
            else:
                msg = (
                    f"**GravBox（{active_backend.display_name}）飞书 AI 助手 · 使用说明**\n"
                    "- **直接发消息**：支持自然语言问答、图片、图文混排与文件分析\n"
                    "- **专属隔离记忆 + 公共群同步**：你的私聊记忆与附件和其他用户完全物理隔离；你参与过的群聊公共记忆可只读同步到你的私聊\n"
                    "- **`/sharememory [on|off]`** · **`/profile [内容|clear]`**：控制群聊是否带入你的私聊记忆，或单独设置跨群公开画像\n"
                    "- **`/model [编号|模型|default]`**：查看或自由切换你的个人模型（不影响其他用户）\n"
                    "- **`/task <长任务>`**（别名 `/bg`）：派发后台异步子 Agent 跑长任务（如写项目/建模/深度调研），期间可继续聊天，完成后自动推送\n"
                    "- **`/tasks` · `/cancel <ID>`**：查看后台任务进度或中止任务\n"
                    f"{plugin_help}"
                    "- **`/new`**：清空当前对话上下文，开启全新对话\n"
                    "- **`/help`**：查看本使用说明"
                )
            return True, msg, "使用说明"

        msg = (
            f"**GravBox（{active_backend.display_name}）管理员模式 · 可用方式**\n"
            "- **直接发自然语言 / 图片 / 图文 / 文件**：支持连续上下文、图片识别、附件分析与回传（自动只读同步你所在群的公共记忆）\n"
            "- **`/persona [内容|clear]`** · **`/botnames [set|add|del|on|off]`**：管理共享公开人设 `PERSONA.md` 与群聊免 `@` 叫名触发别名\n"
            "- **`/profile [内容|clear]`** · **`/sharememory [on|off]`**：设置管理员跨群公开画像（私密 `MEMORY.md` 永不进群）\n"
            "- **`/groups` · `/members <群>` · `/invite <群> <人或机器人>` · `/history <群> [条数]`**：内置飞书群管（查群、查成员、拉人/拉机器人进群、读含外部机器人的真实群历史）\n"
            "- **`/model [编号|模型|default]`**：查看或自由切换当前模型（`/setmodel` 可给他人设置）\n"
            "- **`/task <长任务>`**（`/bg`）· **`/tasks [all]`** · **`/cancel <ID>`**：派发/管理后台异步子 Agent\n"
            f"{plugin_help}"
            "- **`/plugins [reload]`**：查看已加载插件及作用域，或零重启热重载插件\n"
            "- **`/users` · `/alias` · `/block` · `/unblock` · `/blockgroup` · `/resetuser`**：多用户与群聊管理\n"
            "- **`/new`**：清空当前上下文，开启全新对话\n"
            "- **`/status`**：查看机器人、后端引擎、多用户隔离与宿主机运行状态"
        )
        return True, msg, "使用说明"

    # 2. Public (`scope="all"`) plugin commands available to Owner, Guest p2p, and Group
    handled_pub, pub_reply, pub_title = plugin_manager.dispatch_command(
        ctx, cmd, parts, low, eff_api, scope_filter="all"
    )
    if handled_pub:
        return True, pub_reply, pub_title

    # 3. Non-owner or group chat: strictly block all owner/custom slash commands without leaking existence
    if not ctx.is_owner_p2p:
        owner_plugin_cmds = plugin_manager.get_owner_commands()
        if cmd in state.OWNER_ONLY_CMDS or cmd in owner_plugin_cmds or (cmd.startswith("/") and len(cmd) > 1):
            return True, "未知指令，发送 `/help` 查看可用命令，或直接发消息与我对话。", "指令提示"
        return False, "", None

    # 4. Owner p2p only below this line
    handled_admin, admin_reply, admin_title = handle_admin_command(ctx, cmd, parts, low)
    if handled_admin:
        return True, admin_reply, admin_title

    if cmd == "/status":
        up_min = int((time.time() - state.started_at) / 60)
        conv_key = state.resolve_conv_storage_key(ctx)
        with state.sessions_lock:
            s = state.load_sessions()
            cid = (
                s.get(conv_key)
                or (s.get(ctx.legacy_session_key) if (ctx.legacy_session_key and not state.is_unified_brain_enabled()) else None)
                or "无（下条消息自动新建）"
            )
            total_sessions = len(s)
        with state.acl_lock:
            acl = state.load_acl()
            u_cnt = len(acl.get("users") or {})
            g_cnt = len(acl.get("groups") or {})
        owner_backend = backends.get_owner_backend()
        guest_backend = backends.get_guest_backend()
        guest_auth = guest_backend.check_guest_auth()
        backend_desc = (
            f"`{owner_backend.display_name}`"
            if owner_backend.name == guest_backend.name
            else f"Owner=`{owner_backend.name}` / Guest=`{guest_backend.name}`"
        )
        with state.cfg_lock:
            monitored_svcs = [str(x).strip() for x in (state.cfg.get("status_services") or []) if str(x).strip()]
        svc_line = ""
        if monitored_svcs:
            try:
                svc = (
                    subprocess.run(
                        ["systemctl", "is-active", *monitored_svcs],
                        capture_output=True,
                        text=True,
                        timeout=5,
                    )
                    .stdout.strip()
                    .splitlines()
                )
                svc_txt = " / ".join(
                    f"{name}={svc[idx] if idx < len(svc) else '?'}"
                    for idx, name in enumerate(monitored_svcs)
                )
            except Exception:
                svc_txt = "未知"
            svc_line = f"\n- 关联服务状态：`{svc_txt}`"
        with state.bg_tasks_lock:
            active_bg = sum(1 for t in state.bg_tasks.values() if t.status in ("queued", "running"))
        cur_m = models.get_session_model(ctx) or "默认"
        plugin_cnt = len(plugin_manager.list_plugins())
        brain_mode_txt = "单脑软隔离 (`unified_brain`)" if state.is_unified_brain_enabled() else "多会话隔离"
        sandbox_mode = getattr(state, "get_sandbox_mode", lambda: "systemd")()
        sandbox_acct_txt = (
            f"本地模式（`{sandbox_mode}`）"
            if sandbox_mode == "local"
            else f"沙箱账号 `{state.GUEST_USER}`"
        )
        msg = (
            f"- 机器人在线时长：**{up_min} 分钟** | 后端：{backend_desc} | 插件：**{plugin_cnt}** 个\n"
            f"- 记忆模式：{brain_mode_txt} | 沙箱模式：`{sandbox_mode}` | 当前会话 ID：`{cid}`（全站活跃会话数：{total_sessions}）\n"
            f"- 当前模型：`{cur_m}` | 运行中后台子 Agent：**{active_bg}** 个\n"
            f"- 多用户隔离：已登记 **{u_cnt}** 用户 / **{g_cnt}** 群聊 | {sandbox_acct_txt}：`{guest_auth}`"
            f"{svc_line}"
        )
        return True, msg, "运行状态"

    # 5. Owner-only (`scope="owner"`) plugin commands & legacy custom_commands.py
    handled_own, own_reply, own_title = plugin_manager.dispatch_command(
        ctx, cmd, parts, low, eff_api, scope_filter="owner"
    )
    if handled_own:
        return True, own_reply, own_title

    return False, "", None
