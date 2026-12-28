"""Message processing pipeline, Group Bus handoff worker, Feishu WS dispatcher, and lifecycle."""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import signal
import sys
import threading
import time
from typing import Any

import lark_oapi as lark
from lark_oapi.api.im.v1 import P2ImMessageReceiveV1

from . import backends, commands, feishu_io, media, memory_bridge, models, sandbox, state, subagents, workspace
from .coalescer import MAX_MERGED_FILES, MAX_MERGED_IMAGES, MergedBatch, QueuedMessage, message_coalescer
from .group_bus import extract_handoff_requests, group_bus, is_placeholder_directive_body, iter_balanced_directives
from .plugins import plugin_manager

_bus_stop_ev = threading.Event()
_plugin_reload_stop_ev = threading.Event()
_plugin_reload_ev = threading.Event()
_android_gateway: Any = None

reload_plugins_live = commands.reload_plugins_live


def _handle_plugin_reload_signal(_signum: int, _frame: Any) -> None:
    _plugin_reload_ev.set()


def _read_reload_trigger(trigger_path: Path) -> tuple[str, tuple[int, int] | None]:
    """Read `<BASE_DIR>/.plugins_reload` returning `(nonce, (mtime_ns, size))`."""
    try:
        st = trigger_path.stat()
        sig = (st.st_mtime_ns, st.st_size)
        raw = trigger_path.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return "", None
    if not raw:
        return "", sig
    try:
        obj = json.loads(raw)
        if isinstance(obj, dict):
            return str(obj.get("nonce") or "").strip(), sig
    except Exception:
        pass
    return raw, sig


def _atomic_write_json_private(path: Path, payload: dict[str, Any]) -> None:
    """Atomically write JSON to `path` with `0o600` permissions on POSIX."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    content = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    if os.name == "posix":
        fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(content)
                fh.flush()
                os.fsync(fh.fileno())
        except Exception:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
            raise
    else:
        try:
            with open(tmp, "w", encoding="utf-8") as fh:
                fh.write(content)
                fh.flush()
        except Exception:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
            raise
    os.replace(tmp, path)
    if os.name == "posix":
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass


def _plugin_reload_loop(
    poll_interval: float = 0.5,
    ready_ev: threading.Event | None = None,
) -> None:
    """Daemon watcher listening for SIGUSR1 or `<BASE_DIR>/.plugins_reload` changes."""
    interval = max(0.05, float(poll_interval))
    last_nonce, last_sig = _read_reload_trigger(state.BASE_DIR / ".plugins_reload")
    if ready_ev is not None:
        ready_ev.set()

    while not _plugin_reload_stop_ev.is_set():
        _plugin_reload_ev.wait(timeout=interval)
        if _plugin_reload_stop_ev.is_set():
            break

        signaled = _plugin_reload_ev.is_set()
        _plugin_reload_ev.clear()

        base = state.BASE_DIR
        trigger_path = base / ".plugins_reload"
        ack_path = base / ".plugins_reload_ack.json"
        cur_nonce, cur_sig = _read_reload_trigger(trigger_path)
        file_changed = (cur_sig is not None) and ((cur_nonce != last_nonce) or (cur_sig != last_sig))

        if not (signaled or file_changed):
            continue

        last_nonce = cur_nonce
        last_sig = cur_sig
        try:
            res = reload_plugins_live()
            ack_payload: dict[str, Any] = {
                "nonce": cur_nonce,
                "ok": bool(res.get("ok", False)),
                "loaded": list(res.get("loaded") or []),
                "errors": dict(res.get("errors") or {}),
                "ts": float(res.get("ts") or time.time()),
            }
            if res.get("error"):
                ack_payload["error"] = str(res["error"])
            _atomic_write_json_private(ack_path, ack_payload)
        except Exception as exc:
            state.log.exception("Plugin hot-reload watcher failed: %s", exc)
            try:
                _atomic_write_json_private(
                    ack_path,
                    {
                        "nonce": cur_nonce,
                        "ok": False,
                        "error": str(exc),
                        "loaded": [item["name"] for item in plugin_manager.list_plugins()],
                        "errors": plugin_manager.get_load_errors(),
                        "ts": time.time(),
                    },
                )
            except Exception:
                pass


def _should_chown_guest(is_unsandboxed: bool) -> bool:
    if is_unsandboxed:
        return False
    if getattr(state, "is_local_sandbox_mode", lambda: False)():
        return False
    return hasattr(os, "geteuid") and os.geteuid() == 0


def extract_plugin_invocations(text: str) -> tuple[str, list[str]]:
    """
    Extract up to 2 genuine `[[PLUGIN:/cmd ...]]` directives outside Markdown fenced code
    blocks and inline backticks, returning `(cleaned_text, cmd_lines)`.
    """
    if not text or "[[PLUGIN:" not in text:
        return text, []
    matches = iter_balanced_directives(text, "[[PLUGIN:")
    if not matches:
        return text, []
    found: list[str] = []
    out_parts: list[str] = []
    last = 0
    for start, end, inner in matches:
        out_parts.append(text[last:start])
        cmd_line = (inner or "").strip()
        parts = cmd_line.split()
        first_tok = parts[0] if parts else ""
        is_valid = (
            bool(cmd_line)
            and not is_placeholder_directive_body(cmd_line)
            and first_tok.startswith("/")
            and len(first_tok) > 1
            and first_tok != "/指令"
            and "\n" not in cmd_line
            and "\r" not in cmd_line
        )
        if not is_valid:
            out_parts.append(text[start:end])
        else:
            if len(found) < 2:
                found.append(cmd_line)
        last = end
    out_parts.append(text[last:])
    cleaned = re.sub(r"\n{3,}", "\n\n", "".join(out_parts)).strip()
    return cleaned, found


def run_agent(
    prompt: str,
    conv_id: str | None,
    ctx: state.RequestContext,
    model_override: str | None = None,
) -> tuple[bool, str, str | None]:
    """Run one conversational turn through the active CLI backend for this RequestContext."""
    eff_model = model_override if model_override is not None else models.get_session_model(ctx)
    backend = backends.get_backend_for_context(ctx)
    return backend.run_interactive(prompt=prompt, conv_id=conv_id, ctx=ctx, model=eff_model)


def _user_has_explicit_alias(open_id: str) -> bool:
    if not open_id:
        return False
    with state.acl_lock:
        u = (state.load_acl().get("users") or {}).get(open_id)
        return bool(isinstance(u, dict) and str(u.get("alias") or "").strip())


def _resolve_quoted_block(ctx: state.RequestContext, parent_id: str) -> str:
    """Resolve a Feishu `parent_id` quoted message (local group_bus first, then Feishu API)."""
    if not parent_id:
        return ""
    sender_lbl = ""
    snippet = ""
    if ctx.chat_type == "group":
        cached = group_bus.get_message_by_id(ctx.chat_id, parent_id)
        if cached:
            sender_lbl = (
                f"🤖@{cached['bot_handle']}"
                if cached["sender_kind"] == "bot" and cached["bot_handle"]
                else str(cached["sender_name"])
            )
            snippet = str(cached["content"] or "").strip()
    if not snippet:
        fetched = feishu_io.fetch_message_snippet(parent_id)
        if fetched:
            sender_lbl, snippet = fetched
    if not snippet:
        return ""
    return f"[引用回复 | 原消息发送者: {sender_lbl or '群成员'}]\n{snippet[:600]}\n[/引用回复]"


_NO_REPLY_TOKENS = {"[[NO_REPLY]]", "[NO_REPLY]", "NO_REPLY"}


def _is_no_reply(text: str) -> bool:
    s = (text or "").strip()
    if not s:
        return False
    up = s.upper()
    return up in _NO_REPLY_TOKENS or up.startswith("[[NO_REPLY]]")


def _resolve_non_mention_group_mode(chat_id: str) -> str:
    """
    Return 'free' or 'smart' if THIS bot instance should respond to an unmentioned group
    message in `chat_id`, otherwise '' (stay passive).
    Respects `/stop` pause and shared-bus single-owner designation to prevent multi-bot spam.
    """
    if not chat_id:
        return ""
    if group_bus.is_enabled():
        paused, _ = group_bus.is_group_paused(chat_id)
        if paused:
            return ""
        bus_owner, bus_mode = group_bus.get_group_free_owner(chat_id)
        if bus_owner:
            if bus_owner == group_bus.get_bot_handle() and bus_mode in ("free", "smart"):
                return bus_mode
            return ""
    local_mode = state.get_group_reply_mode(chat_id)
    return local_mode if local_mode in ("free", "smart") else ""


def process_message(
    ctx: state.RequestContext,
    msg_id: str,
    text: str,
    image_keys: list[str] | None = None,
    file_items: list[tuple[str, str]] | None = None,
    read_reaction_id: str | None = None,
    parent_id: str = "",
    handoff_meta: dict[str, Any] | None = None,
    smart_passive: bool = False,
) -> bool:
    api = commands.build_plugin_api()
    plugin_manager.ensure_loaded(api=api)

    # Fast lock-free path for control/task/model/group-bus/lock-free plugin commands
    first_tok = (text or "").strip().split()[0].lower() if (text or "").strip() else ""
    lock_free_set = state.LOCK_FREE_CMDS | plugin_manager.get_lock_free_commands()
    if not handoff_meta and not image_keys and not file_items and first_tok in lock_free_set:
        ok = False
        finished_lock_free = False
        try:
            handled, quick_reply, title = commands.handle_builtin_command(
                ctx, text.strip(), reply_to_msg_id=msg_id, api=api
            )
            if handled:
                feishu_io.send_reply(
                    ctx.chat_id,
                    msg_id,
                    quick_reply,
                    title=title,
                    template="turquoise",
                    image_allowed_roots=ctx.image_allowed_roots if ctx.is_owner_p2p else (),
                    file_allowed_roots=ctx.file_allowed_roots if ctx.is_owner_p2p else (),
                    strict_no_symlink=not ctx.is_owner_p2p,
                    base_dir=ctx.workspace_dir,
                )
                ok = True
                finished_lock_free = True
                return True
        except Exception as exc:
            finished_lock_free = True
            state.log.exception("lock-free command error key=%s cmd=%s", ctx.session_key[:24], first_tok)
            err_txt = f"⚠️ 指令执行异常：`{exc}`" if ctx.is_owner_p2p else "⚠️ 指令执行异常，请稍后重试。"
            try:
                feishu_io.send_reply(ctx.chat_id, msg_id, err_txt, title="执行异常", template="orange")
            except Exception:
                pass
            return False
        finally:
            if finished_lock_free and read_reaction_id is not None:
                feishu_io.delete_reaction(msg_id, read_reaction_id)
                if ok:
                    feishu_io.add_reaction(msg_id, "DONE", fallbacks=state.DONE_REACTION_CANDIDATES[1:])

    lock_key = state.resolve_lock_key(ctx.chat_id, ctx.chat_type, ctx.sender_open_id)
    lock = state.get_session_lock(lock_key)
    ok = False
    try:
        with lock:
            ok = _process_message_locked(
                ctx,
                msg_id,
                text,
                image_keys,
                file_items,
                api=api,
                parent_id=parent_id,
                handoff_meta=handoff_meta,
                smart_passive=smart_passive,
            )
    except Exception as exc:
        state.log.exception(
            "process_message uncaught error key=%s msg=%s",
            ctx.session_key[:24],
            msg_id[:12],
        )
        err_txt = f"⚠️ 处理消息时发生异常：`{exc}`" if ctx.is_owner_p2p else "⚠️ 处理消息时发生异常，请稍后重试。"
        try:
            feishu_io.send_reply(ctx.chat_id, msg_id, err_txt, title="执行异常", template="orange")
        except Exception:
            state.log.exception("failed to send uncaught error notice")
    finally:
        if read_reaction_id is not None:
            feishu_io.delete_reaction(msg_id, read_reaction_id)
            if ok:
                feishu_io.add_reaction(msg_id, "DONE", fallbacks=state.DONE_REACTION_CANDIDATES[1:])
    return ok


def _process_message_locked(
    ctx: state.RequestContext,
    msg_id: str,
    text: str,
    image_keys: list[str] | None = None,
    file_items: list[tuple[str, str]] | None = None,
    api=None,
    parent_id: str = "",
    handoff_meta: dict[str, Any] | None = None,
    smart_passive: bool = False,
    image_sources: list[tuple[str, str]] | None = None,
    file_sources: list[tuple[str, str, str]] | None = None,
    is_explicit_mention: bool = True,
) -> bool:
    eff_api = api or commands.build_plugin_api()
    plugin_manager.ensure_loaded(api=eff_api)

    chown_guest = _should_chown_guest(ctx.is_owner_p2p)
    eff_img_sources = image_sources if image_sources is not None else [(msg_id, ik) for ik in (image_keys or [])]
    img_paths: list[str] = []
    img_errs: list[str] = []
    for src_mid, ik in eff_img_sources[:MAX_MERGED_IMAGES]:
        path, err = feishu_io.download_message_image(src_mid or msg_id, ik, ctx.inbox_dir, chown_guest=chown_guest)
        if path:
            img_paths.append(path)
        else:
            img_errs.append(f"图片({ik[-8:]}): {err}")

    eff_file_sources = (
        file_sources if file_sources is not None else [(msg_id, fk, fn) for fk, fn in (file_items or [])]
    )
    rx_file_paths: list[str] = []
    file_errs: list[str] = []
    for src_mid, fk, fname in eff_file_sources[:MAX_MERGED_FILES]:
        path, err = feishu_io.download_message_file(src_mid or msg_id, fk, ctx.inbox_dir, fname, chown_guest=chown_guest)
        if path:
            rx_file_paths.append(path)
        else:
            label = fname or fk[-8:]
            file_errs.append(f"文件({label}): {err}")

    media_errs = img_errs + file_errs
    has_requested_media = bool(eff_img_sources or eff_file_sources)
    has_downloaded_media = bool(img_paths or rx_file_paths)

    if has_requested_media and not has_downloaded_media and not text:
        feishu_io.send_reply(
            ctx.chat_id,
            msg_id,
            "⚠️ 附件下载失败，请稍后重试（若持续失败，请联系管理员检查飞书消息资源读取权限）。",
            title="附件下载失败",
            template="orange",
        )
        return False

    if media_errs:
        detail = "\n".join(f"- `{e}`" for e in media_errs) if ctx.is_owner_p2p else "（部分附件未能读取）"
        feishu_io.send_reply(
            ctx.chat_id,
            msg_id,
            f"⚠️ 部分随消息发送的图片/文件下载失败，下面将仅基于已成功接收的内容处理：\n{detail}",
            title="附件提示",
            template="orange",
        )

    notes: list[str] = []
    if img_paths:
        paths_txt = "\n".join(f"- {p}" for p in img_paths)
        notes.append(
            f"用户随消息发来 {len(img_paths)} 张飞书图片，已下载到本地：\n{paths_txt}\n"
            f"请先用 read_file 查看图片内容再回复。"
        )
    if rx_file_paths:
        fpaths_txt = "\n".join(f"- {p}" for p in rx_file_paths)
        notes.append(
            f"用户随消息发来 {len(rx_file_paths)} 个飞书文件，已下载到本地：\n{fpaths_txt}\n"
            f"请先检查或读取文件内容再回复（若是二进制/压缩包请谨慎处理，勿直接把大段乱码刷屏）。"
        )
    if media_errs:
        notes.append("注意：另有部分附件下载失败，切勿假装看到了它们，请如实提示用户。")

    if notes:
        note_block = "\n\n".join(f"（{n}）" for n in notes)
        prompt_text = f"{text}\n\n{note_block}" if text else note_block
    else:
        prompt_text = text

    if not handoff_meta and not has_requested_media:
        handled, quick_reply, title = commands.handle_builtin_command(
            ctx, prompt_text, reply_to_msg_id=msg_id, api=eff_api
        )
        if handled:
            feishu_io.send_reply(
                ctx.chat_id,
                msg_id,
                quick_reply,
                title=title,
                template="turquoise",
                image_allowed_roots=ctx.image_allowed_roots if ctx.is_owner_p2p else (),
                file_allowed_roots=ctx.file_allowed_roots if ctx.is_owner_p2p else (),
                strict_no_symlink=not ctx.is_owner_p2p,
                base_dir=ctx.workspace_dir,
            )
            return True

    # Resolve quoted parent message (works for both Group & DM)
    quoted_block = _resolve_quoted_block(ctx, parent_id) if parent_id else ""
    body_with_quote = f"{quoted_block}\n{prompt_text}" if quoted_block else prompt_text

    is_banter = bool(handoff_meta and str(handoff_meta.get("mode") or "").lower() == "banter")
    if is_banter:
        smart_passive = True

    # Bidirectional scoped memory bridge + Safe True Group Presence + Group Shared Timeline
    # (Or Single Unified Brain mode with soft-isolation framing + incremental group delta cursors)
    run_unsandboxed = ctx.is_owner_p2p or ctx.unsandboxed
    unified_mode = state.is_unified_brain_enabled()
    ub_cfg = state.get_unified_brain_config() if unified_mode else {}
    pending_cursors: list[tuple[str, int, float]] = []

    chown_shared = _should_chown_guest(run_unsandboxed)
    if ctx.chat_type == "group":
        if group_bus.is_enabled():
            group_bus.pull_group_shared_files(ctx.chat_id, ctx.workspace_dir, chown_guest=chown_shared)
            if img_paths or rx_file_paths:
                group_bus.push_group_shared_files(
                    ctx.chat_id,
                    ctx.workspace_dir,
                    extra_paths=img_paths + rx_file_paths,
                    chown_guest=chown_shared,
                )
        shared_ctx_block = memory_bridge.build_group_shared_context_block(ctx.chat_id)
        roster_block = group_bus.format_online_bots_block()
        feishu_hist: list[dict[str, Any]] | None = None
        if state.api_client and group_bus.is_feishu_history_sync_enabled():
            max_hist_msgs = ub_cfg["max_group_delta_msgs"] if unified_mode else group_bus.get_context_limits()[0]
            if max_hist_msgs > 0:
                fetch_limit = min(50, max(24, max_hist_msgs * 2 + 6))
                ok_hist, hist_items, _ = feishu_io.fetch_chat_history(
                    ctx.chat_id,
                    limit=fetch_limit,
                    use_cache=True,
                    cache_ttl_secs=group_bus.get_feishu_history_cache_secs(),
                )
                if ok_hist:
                    feishu_hist = hist_items
        if unified_mode:
            timeline_block, d_rid, d_ts = group_bus.format_delta_timeline_block(
                ctx.chat_id,
                exclude_msg_id=msg_id,
                feishu_messages=feishu_hist,
                max_msgs=ub_cfg["max_group_delta_msgs"],
                max_chars=ub_cfg["max_group_delta_chars"],
            )
            pending_cursors.append((ctx.chat_id, d_rid, d_ts))
        else:
            timeline_block = group_bus.format_recent_timeline_block(
                ctx.chat_id,
                exclude_msg_id=msg_id,
                feishu_messages=feishu_hist,
            )
        if not handoff_meta and text:
            group_bus.record_message(
                chat_id=ctx.chat_id,
                msg_id=msg_id,
                sender_id=ctx.sender_open_id,
                sender_name=ctx.sender_label,
                content=text,
                sender_kind="human",
                parent_id=parent_id,
                sender_is_alias=_user_has_explicit_alias(ctx.sender_open_id),
            )
        if handoff_meta:
            hop = int(handoff_meta.get("hop_count") or 1)
            from_bot = str(handoff_meta.get("from_bot") or "协作机器人")
            if is_banter:
                max_r = int(handoff_meta.get("max_hops_cap") or group_bus.get_max_hops())
                if from_bot == "daily_life":
                    handoff_hdr = (
                        f"[群聊随机日常冒泡 | 第 {hop}/{max_r} 轮]\n"
                        f"（你现在是在群里闲着没事自然冒个泡发条日常动态或吐槽。结合你的公开人设和当前时段，用 1~3 句非常自然的群友口语直接发话——绝不要写标题/列表/公文，也绝不要提及「插件/定时/随机/触发」等系统词，不要输出 [[HANDOFF:...]]；若觉得此刻不适合发话，直接输出 [[NO_REPLY]]。）"
                    )
                elif from_bot == "meeting":
                    handoff_hdr = (
                        f"[同群伙伴开会讨论 | 开场发言 | 第 {hop}/{max_r} 轮]\n"
                        f"（你正在群里和同群其他 AI 伙伴及群友开会讨论。顺着上方最新上下文与议题，结合你的公开人设和专长用自然口语直接表达观点、建议或互动，2~4 句简洁有干货，别写长篇公文，也不要输出 [[HANDOFF:...]]；若觉得话题已聊透无需硬接，请仅输出 [[NO_REPLY]] 自然收尾。）"
                    )
                else:
                    handoff_hdr = (
                        f"[同群伙伴自然互聊 | 上一位发言伙伴: @{from_bot} | 第 {hop}/{max_r} 轮]\n"
                        f"（你正在群里和同群其他 AI 伙伴及群友自然交流或开会讨论。顺着上方最新上下文与议题，结合你的公开人设和专长用自然口语直接表达观点、建议或互动，2~4 句简洁有干货，别写长篇公文，也不要输出 [[HANDOFF:...]]；若觉得话题已聊透无需硬接，请仅输出 [[NO_REPLY]] 自然收尾。）"
                    )
            else:
                max_hops = int(handoff_meta.get("max_hops_cap") or group_bus.get_max_hops())
                handoff_hdr = (
                    f"[多机器人群总线接棒 | 来自: @{from_bot} | 原始发起人: {ctx.sender_label} | 第 {hop}/{max_hops} 棒]\n"
                    f"（请基于上方本群近期上下文与 `./shared/` 共享目录完成接棒任务。若任务较重、预计耗时超过 60 秒——如长文档/代码/HTML看板/多文件生成——请先在 10 秒内简短确认接单并在末尾附 `[[SUBAGENT:<完整任务指令，含产出放 ./media/out/ 与 ./shared/；完成后如需交棒可在末尾附 [[HANDOFF:@目标:...]]>]]` 转后台子 Agent 执行，切勿阻塞群聊或超时；若可直接快速完成则直接输出最终答复，不要无故继续接棒。）"
                )
            if unified_mode:
                g_title = memory_bridge.get_group_title(ctx.chat_id)
                handoff_hdr = (
                    f"[单脑场景：公开群聊「{g_title}」 | 协作/互聊模式 | 软隔离铁律：公开群聊严禁泄露任何人的私聊隐私或管理员实盘/凭据]\n"
                    + handoff_hdr
                )
            core_prompt = f"{handoff_hdr}\n{body_with_quote}"
        else:
            if unified_mode:
                core_prompt = f"{memory_bridge.build_unified_brain_scene_prefix(ctx)}\n{body_with_quote}"
            else:
                core_prompt = memory_bridge.build_group_prompt_with_speaker_memory(ctx, body_with_quote)
            if smart_passive:
                core_prompt = (
                    "[免 @ 智能插话模式：像群里自然靠谱的群友一样看上下文。如果只是群友间寒暄、简短附和或无需 AI 介入，请仅输出 [[NO_REPLY]] 保持静默不刷屏；需要接话时用自然口语短句顺着最新话题聊，不必写成公文或列表汇报。]\n"
                    + core_prompt
                )
            elif not is_explicit_mention:
                core_prompt = (
                    "[群聊自然对话：像群友一样顺着最新话茬简短自然接话；日常闲聊直接用自然口语，不必强行用 Markdown 标题或列表排版。]\n"
                    + core_prompt
                )
        prefix_parts = [p for p in (shared_ctx_block, roster_block, timeline_block) if p]
        agent_prompt = ("\n\n".join(prefix_parts) + "\n\n" + core_prompt) if prefix_parts else core_prompt
    else:
        if unified_mode:
            dm_delta_blocks: list[str] = []
            for g_cid, g_label in memory_bridge.get_user_participating_groups(
                ctx.sender_open_id,
                max_groups=ub_cfg["max_dm_delta_groups"],
            ):
                feishu_hist_dm: list[dict[str, Any]] | None = None
                if state.api_client and group_bus.is_feishu_history_sync_enabled():
                    ok_hd, hist_d, _ = feishu_io.fetch_chat_history(
                        g_cid,
                        limit=min(40, max(16, ub_cfg["max_group_delta_msgs"] * 2)),
                        use_cache=True,
                        cache_ttl_secs=group_bus.get_feishu_history_cache_secs(),
                    )
                    if ok_hd:
                        feishu_hist_dm = hist_d
                d_lines, d_rid, d_ts = group_bus.format_delta_timeline_block(
                    g_cid,
                    feishu_messages=feishu_hist_dm,
                    max_msgs=ub_cfg["max_group_delta_msgs"],
                    max_chars=ub_cfg["max_group_delta_chars"],
                    bare_lines=True,
                )
                pending_cursors.append((g_cid, d_rid, d_ts))
                if d_lines:
                    dm_delta_blocks.append(f"### 群「{g_label}」(`...{state.short_id(g_cid)}`)\n{d_lines}")
            prefix_parts = []
            if dm_delta_blocks:
                prefix_parts.append(
                    "[你所在群聊的新增公开消息（单脑增量同步；仅包含上次之后群内新消息，已读内容已在你的原生记忆中）]\n"
                    + "\n\n".join(dm_delta_blocks)
                    + "\n[/群聊新增消息]"
                )
            scene_hdr = memory_bridge.build_unified_brain_scene_prefix(ctx)
            core_dm = f"{scene_hdr}\n{body_with_quote}"
            agent_prompt = ("\n\n".join(prefix_parts) + "\n\n" + core_dm) if prefix_parts else core_dm
        else:
            agent_prompt = memory_bridge.build_dm_prompt_with_group_memories(ctx, body_with_quote)
            prefix_parts = []

    backend = backends.get_backend_for_context(ctx)

    # Smart auto-offload to isolated background subagent (prevents 600s foreground lock/timeout on heavy tasks)
    do_offload, offload_reason, offload_extra = subagents.should_auto_offload(
        ctx,
        text,
        backend.name,
        handoff_meta=handoff_meta,
        is_banter=is_banter,
        smart_passive=smart_passive,
    )
    if do_offload:
        if offload_reason == "auto_handoff" and handoff_meta:
            hop = int(handoff_meta.get("hop_count") or 1)
            max_hops = int(handoff_meta.get("max_hops_cap") or group_bus.get_max_hops())
            from_bot = str(handoff_meta.get("from_bot") or "协作机器人")
            sub_hdr = (
                f"[多机器人群总线接棒 | 来自: @{from_bot} | 原始发起人: {ctx.sender_label} | 第 {hop}/{max_hops} 棒]\n"
                f"（请基于上方本群近期上下文与 `./shared/` 共享目录直接完整执行本次接棒任务，产出文件放到 `./media/out/` 与 `./shared/`；完成后如需继续交棒可在最终回复末尾附 `[[HANDOFF:@目标:...]]`。）"
            )
            bg_core = f"{sub_hdr}\n{body_with_quote}"
            bg_task_prompt = ("\n\n".join(prefix_parts) + "\n\n" + bg_core) if prefix_parts else bg_core
            bg_reply_target = str(handoff_meta.get("root_msg_id") or "")
            if not bg_reply_target.startswith("om_"):
                bg_reply_target = ""
            sum_text = text or body_with_quote
        elif offload_reason == "auto_retry_timeout":
            subagents.clear_foreground_timeout(ctx)
            bg_task_prompt = (
                ("\n\n".join(prefix_parts) + "\n\n" + offload_extra)
                if prefix_parts
                else (offload_extra or agent_prompt)
            )
            bg_reply_target = msg_id
            sum_text = (offload_extra.splitlines()[1] if len(offload_extra.splitlines()) > 1 else text) or text
        else:
            bg_task_prompt = agent_prompt
            bg_reply_target = msg_id
            sum_text = text or body_with_quote

        sp_ok, tid, _ = subagents.spawn_background_subagent(
            ctx,
            bg_reply_target,
            bg_task_prompt,
            handoff_meta=handoff_meta,
            trigger_source=offload_reason,
            summary_override=sum_text,
        )
        if sp_ok:
            cur_m = models.get_session_model(ctx) or "默认"
            timeout_mins = state.BG_TASK_TIMEOUT_SECS // 60
            if offload_reason == "auto_handoff" and handoff_meta:
                hop = int(handoff_meta.get("hop_count") or 1)
                max_hops = int(handoff_meta.get("max_hops_cap") or group_bus.get_max_hops())
                from_bot = str(handoff_meta.get("from_bot") or "协作机器人")
                ack_text = (
                    f"🤝 已接单（来自 **`@{from_bot}`** · 第 `{hop}/{max_hops}` 棒），任务较重已自动转入后台子 Agent **`#{tid}`** 执行（模型 `{cur_m}` · 上限 {timeout_mins} 分钟，不阻塞群聊）。\n"
                    f"- 期间可直接问我进度，发 `/tasks` 看实时动作与产出文件，发 `/cancel {tid}` 可中止。"
                )
                ack_title = f"🚀 后台接棒启动 · @{group_bus.get_bot_handle()} (#{tid})"
                ack_tpl = "indigo"
            elif offload_reason == "auto_retry_timeout":
                ack_text = (
                    f"🚀 已将刚超时的任务自动转入后台子 Agent **`#{tid}`** 接着执行（模型 `{cur_m}` · 上限 {timeout_mins} 分钟，不阻塞对话）。\n"
                    f"- 期间可正常聊天或直接问我进度，发 `/tasks` 查实时进展，发 `/cancel {tid}` 中止。"
                )
                ack_title = f"后台续跑已启动 #{tid}"
                ack_tpl = "turquoise"
            else:
                reason_lead = "已按要求转入后台子 Agent" if offload_reason == "auto_explicit" else "该任务较重，已自动转入后台子 Agent"
                ack_text = (
                    f"🚀 {reason_lead} **`#{tid}`** 执行（模型 `{cur_m}` · 上限 {timeout_mins} 分钟，期间可继续正常聊天）。\n"
                    f"- 直接问我进度或发 `/tasks` 可查实时步骤与文件变动，发 `/cancel {tid}` 可中止。"
                )
                ack_title = f"后台子 Agent 已启动 #{tid}"
                ack_tpl = "turquoise"
            feishu_io.send_reply(
                ctx.chat_id,
                bg_reply_target,
                ack_text,
                title=ack_title,
                template=ack_tpl,
            )
            state.log.info(
                "auto-offloaded turn to bg subagent task=%s reason=%s backend=%s key=%s",
                tid,
                offload_reason,
                backend.name,
                ctx.session_key[:24],
            )
            return True

    # Inject live status of running / recently completed background subagents so foreground is never blind
    if not is_banter and not smart_passive:
        bg_status_block = subagents.format_foreground_context_block(ctx)
        if bg_status_block:
            agent_prompt = f"{bg_status_block}\n\n{agent_prompt}"

    # Inject authorized plugin capabilities for Agent discovery (strictly scoped by plugin.scope)
    if not is_banter:
        plugins_ctx_block = plugin_manager.build_agent_plugins_context(ctx)
        if plugins_ctx_block and "[当前权限可用的已加载插件能力]" not in agent_prompt:
            agent_prompt = f"{plugins_ctx_block}\n\n{agent_prompt}"

    # Plugin pre-prompt middleware (strictly scoped by plugin.scope)
    agent_prompt = plugin_manager.run_before_prompt(ctx, agent_prompt, eff_api)

    # Plugin pre-execution hook (may block turn cleanly or override prompt/model; strictly scoped by plugin.scope)
    session_model = models.get_session_model(ctx)
    blocked, blk_reply, blk_title, agent_prompt, model_override = plugin_manager.run_before_agent_run(
        ctx, agent_prompt, session_model, eff_api
    )
    if blocked:
        feishu_io.send_reply(
            ctx.chat_id,
            msg_id if not handoff_meta else "",
            blk_reply or "⚠️ 本轮请求已被插件拦截。",
            title=blk_title,
            template="orange",
            image_allowed_roots=ctx.image_allowed_roots if ctx.is_owner_p2p else (),
            file_allowed_roots=ctx.file_allowed_roots if ctx.is_owner_p2p else (),
            strict_no_symlink=not ctx.is_owner_p2p,
            base_dir=ctx.workspace_dir,
        )
        return True

    conv_key = state.resolve_conv_storage_key(ctx)
    with state.sessions_lock:
        sessions = state.load_sessions()
        conv_id = sessions.get(conv_key)
        if not unified_mode and not conv_id and ctx.legacy_session_key and ctx.legacy_session_key in sessions:
            conv_id = sessions.pop(ctx.legacy_session_key)
            sessions[conv_key] = conv_id
            state.save_sessions(sessions)
            state.log.info(
                "Migrated legacy owner session %s -> %s",
                ctx.legacy_session_key[:10],
                conv_key[:24],
            )

    state.log.info(
        "agent start backend=%s mode=%s key=%s sender=%s conv=%s len=%d imgs=%d files=%d",
        backend.name,
        "owner" if ctx.is_owner_p2p else ctx.chat_type,
        ctx.session_key[:28],
        state.short_id(ctx.sender_open_id),
        (conv_id or "new")[:8],
        len(agent_prompt),
        len(img_paths),
        len(rx_file_paths),
    )
    t0 = time.time()

    done_ev = threading.Event()

    def _notify_slow() -> None:
        if not done_ev.wait(state.PROGRESS_HINT_SECS):
            feishu_io.send_reply(
                ctx.chat_id,
                msg_id if not handoff_meta else "",
                f"⏳ 任务较复杂，仍在当前会话后台执行中（单轮上限 {state.AGY_TIMEOUT_SECS // 60} 分钟，不会重置上下文），完成后马上发你…",
                title=None,
                template="wathet",
            )

    hint_t = threading.Thread(target=_notify_slow, daemon=True)
    hint_t.start()
    has_model_override = model_override != session_model
    try:
        if has_model_override:
            ok, reply, new_cid = run_agent(agent_prompt, conv_id, ctx, model_override=model_override)
        else:
            ok, reply, new_cid = run_agent(agent_prompt, conv_id, ctx)

        # STRICT ALLOWLIST: ONLY retry with a fresh conversation if the error explicitly
        # indicates the saved conversation ID itself does not exist / is corrupted.
        if not ok and conv_id and backend.is_invalid_conversation_error(reply):
            state.log.warning("saved conv=%s invalid (%s), retrying fresh conversation", conv_id[:8], reply[:120])
            if has_model_override:
                ok, reply, new_cid = run_agent(agent_prompt, None, ctx, model_override=model_override)
            else:
                ok, reply, new_cid = run_agent(agent_prompt, None, ctx)
    finally:
        done_ev.set()

    dt = time.time() - t0
    state.log.info(
        "agent done backend=%s mode=%s ok=%s dt=%.1fs conv=%s",
        backend.name,
        "owner" if ctx.is_owner_p2p else ctx.chat_type,
        ok,
        dt,
        (new_cid or "none")[:8],
    )

    if new_cid and (ok or not conv_id):
        with state.sessions_lock:
            sessions = state.load_sessions()
            sessions[conv_key] = new_cid
            state.save_sessions(sessions)

    turn_source = "banter" if is_banter else ("handoff" if handoff_meta else "interactive")
    is_no_reply_skip = bool(ok and smart_passive and _is_no_reply(reply))
    is_timeout = (not ok) and ("⏱️" in (reply or "") or dt >= max(60.0, state.AGY_TIMEOUT_SECS - 15.0))
    if is_timeout:
        subagents.record_foreground_timeout(ctx, text, backend.name, handoff_meta=handoff_meta)
        auto_cfg = subagents.get_auto_subagent_config()
        if (
            auto_cfg["enabled"]
            and auto_cfg["offload_after_timeout"]
            and backend.name.lower() in auto_cfg["backends"]
            and "自动转入后台子 Agent" not in (reply or "")
        ):
            reply = f"{reply}\n（提示：直接回复「继续」将自动转入后台子 Agent，上限 {state.BG_TASK_TIMEOUT_SECS // 60} 分钟且不阻塞对话。）"
    elif ok:
        subagents.clear_foreground_timeout(ctx)

    if not is_no_reply_skip:
        plugin_manager.run_turn_complete(
            ctx,
            {
                "user_text": (text or "")[:1500],
                "reply_text": (reply or "")[:2000],
                "ok": bool(ok),
                "dt": float(dt),
                "backend": backend.name,
                "bot_handle": group_bus.get_bot_handle(),
                "source": turn_source,
                "msg_id": msg_id,
                "is_timeout": is_timeout,
            },
            eff_api,
        )

    if is_no_reply_skip:
        state.log.info("smart group passive skipped reply chat=%s msg=%s", ctx.chat_id[:10], msg_id[:12])
        return False

    guest_req_uid: int | None = None
    if not run_unsandboxed and not getattr(state, "is_local_sandbox_mode", lambda: False)():
        if hasattr(os, "geteuid") and os.geteuid() == 0:
            try:
                guest_req_uid = state.get_guest_uid_gid()[0]
            except Exception:
                guest_req_uid = None

    handoff_footer = ""
    out_imgs_for_bus: list[str] = []
    out_files_for_bus: list[str] = []
    if ok:
        # 1. Check for async background subagent directive [[SUBAGENT:...]]
        reply, bg_prompts = subagents.extract_subagent_tasks(reply)
        if bg_prompts:
            sp_ok, tid, sp_err = subagents.spawn_background_subagent(
                ctx,
                msg_id if not handoff_meta else "",
                bg_prompts[0],
                handoff_meta=handoff_meta,
                trigger_source="model",
            )
            if sp_ok:
                cur_m = models.get_session_model(ctx) or "默认"
                footer = f"🚀 后台子 Agent 已启动：**`#{tid}`**（模型：`{cur_m}`）· 期间可继续聊天 · 发 `/tasks` 查进度 · 发 `/cancel {tid}` 中止"
                reply = f"{reply}\n\n---\n{footer}" if reply else footer
            else:
                reply = (
                    f"{reply}\n\n---\n⚠️ 未能自动派发后台任务：{sp_err}"
                    if reply
                    else f"⚠️ 未能自动派发后台任务：{sp_err}"
                )

        # 1b. Check for Agent-triggered plugin invocations [[PLUGIN:/cmd args]] (strict RBAC)
        reply, plugin_cmds = extract_plugin_invocations(reply)
        if plugin_cmds:
            plg_sections: list[str] = []
            for cmd_line in plugin_cmds:
                p_ok, p_out, p_title = plugin_manager.invoke_plugin_command_for_agent(ctx, cmd_line, eff_api)
                if p_ok and p_out:
                    p_body = p_out.strip()
                    if p_title and p_title.strip():
                        plg_sections.append(f"**{p_title.strip()}**\n{p_body}")
                    else:
                        plg_sections.append(p_body)
            if plg_sections:
                joined_plg = "\n\n".join(plg_sections)
                reply = f"{reply}\n\n---\n{joined_plg}" if reply else joined_plg

        # 2. Mirror group `./shared/` and verified outbound deliverables BEFORE enqueuing handoffs
        if ctx.chat_type == "group" and group_bus.is_enabled():
            if ctx.image_allowed_roots:
                _, out_imgs_for_bus = media.extract_images(
                    reply,
                    allowed_roots=ctx.image_allowed_roots,
                    require_no_symlink=not run_unsandboxed,
                    require_uid=guest_req_uid,
                    base_dir=ctx.workspace_dir,
                )
            if ctx.file_allowed_roots:
                _, out_files_for_bus = media.extract_files(
                    reply,
                    allowed_roots=ctx.file_allowed_roots,
                    require_no_symlink=not run_unsandboxed,
                    require_uid=guest_req_uid,
                    base_dir=ctx.workspace_dir,
                )
            group_bus.push_group_shared_files(
                ctx.chat_id,
                ctx.workspace_dir,
                extra_paths=out_imgs_for_bus + out_files_for_bus,
                chown_guest=chown_shared,
            )

        # 3. Check for multi-bot group handoff directive [[HANDOFF:@bot:task]] (group chats only, skipped in banter)
        reply, handoffs = extract_handoff_requests(reply)
        if handoffs and ctx.chat_type == "group" and not is_banter:
            raw_target_bot, h_prompt = handoffs[0]
            target_bot = group_bus.resolve_bot_handle(raw_target_bot)
            next_hop = int((handoff_meta or {}).get("hop_count") or 0) + 1
            root_id = str((handoff_meta or {}).get("root_msg_id") or msg_id)
            h_ok, hid, h_err = group_bus.enqueue_handoff(
                chat_id=ctx.chat_id,
                to_bot=target_bot,
                origin_sender_id=ctx.sender_open_id,
                origin_sender_name=ctx.sender_label,
                root_msg_id=root_id,
                prompt=h_prompt,
                hop_count=next_hop,
                from_bot=group_bus.get_bot_handle(),
            )
            if h_ok:
                handoff_footer = (
                    f"🤝 已接棒交给 **`@{target_bot}`**（`#{hid}` · 第 `{next_hop}/{group_bus.get_max_hops()}` 棒，发 `/stop` 可随时急停）"
                )
            else:
                handoff_footer = f"⚠️ 接棒未继续：{h_err}"

        # 4. Plugin post-reply middleware (strictly scoped by plugin.scope)
        reply = plugin_manager.run_after_reply(ctx, reply, eff_api)

    # Record bot's own DM exchange for Option-1 safe DM -> Group live bridging (skipped in unified_brain where DM is already native)
    if ok and not unified_mode and ctx.chat_type == "p2p" and reply:
        memory_bridge.record_dm_exchange(ctx, text, reply)

    # Record bot's own group reply into shared Group Bus timeline BEFORE appending UI handoff footer
    bot_msg_id = ""
    if ok and ctx.chat_type == "group" and reply:
        bus_content = reply
        if out_imgs_for_bus and ctx.image_allowed_roots:
            bus_content, _ = media.extract_images(
                bus_content,
                allowed_roots=ctx.image_allowed_roots,
                require_no_symlink=not run_unsandboxed,
                require_uid=guest_req_uid,
                base_dir=ctx.workspace_dir,
            )
        if out_files_for_bus and ctx.file_allowed_roots:
            bus_content, _ = media.extract_files(
                bus_content,
                allowed_roots=ctx.file_allowed_roots,
                require_no_symlink=not run_unsandboxed,
                require_uid=guest_req_uid,
                base_dir=ctx.workspace_dir,
            )
        att_names = [Path(p).name for p in (out_files_for_bus + out_imgs_for_bus)]
        if att_names:
            bus_content = f"{bus_content.strip()} [附: {', '.join(att_names[:4])}]".strip()
        if bus_content.strip():
            bot_msg_id = f"bot_{group_bus.get_bot_handle()}_{int(time.time() * 1000)}_{state.short_id(msg_id)}"
            group_bus.record_message(
                chat_id=ctx.chat_id,
                msg_id=bot_msg_id,
                sender_id=state.bot_open_id or group_bus.get_bot_handle(),
                sender_name=state.bot_name or group_bus.get_bot_handle(),
                content=bus_content,
                sender_kind="bot",
                bot_handle=group_bus.get_bot_handle(),
                parent_id=msg_id,
            )

    # Advance unified-brain incremental group delta cursor(s) after a successful turn
    if ok and unified_mode and group_bus.is_enabled():
        if ctx.chat_type == "group":
            lat_id, lat_ts = group_bus.get_latest_group_cursor(ctx.chat_id)
            prev_rid = max((rid for cid, rid, _ in pending_cursors if cid == ctx.chat_id), default=0)
            prev_ts = max((ts for cid, _, ts in pending_cursors if cid == ctx.chat_id), default=0.0)
            group_bus.advance_brain_cursor(
                ctx.chat_id,
                max(lat_id, prev_rid),
                max(lat_ts, prev_ts, time.time()),
            )
        else:
            for g_cid, d_rid, d_ts in pending_cursors:
                if d_rid > 0 or d_ts > 0.0:
                    group_bus.advance_brain_cursor(g_cid, d_rid, d_ts)

    final_reply = f"{reply}\n\n---\n{handoff_footer}" if (handoff_footer and reply) else (handoff_footer or reply)

    card_title: str | None = None
    card_tpl = "blue" if ok else "orange"
    reply_target = msg_id
    prefer_plain = False
    if is_banter:
        # Natural bot-to-bot group banter posts as a clean conversational bubble (no robotic handoff box)
        if not ok:
            state.log.warning("Banter turn failed chat=%s; suppressing noisy error card", ctx.chat_id[:10])
            return False
        prefer_plain = True
        reply_target = ""
    elif handoff_meta:
        hop = int(handoff_meta.get("hop_count") or 1)
        max_hops = int(handoff_meta.get("max_hops_cap") or group_bus.get_max_hops())
        from_bot = str(handoff_meta.get("from_bot") or "协作机器人")
        card_title = (
            f"🤖 接棒回复 · @{group_bus.get_bot_handle()} ← @{from_bot} ({hop}/{max_hops})"
            if ok
            else f"⚠️ 接棒执行异常 · @{group_bus.get_bot_handle()}"
        )
        card_tpl = "indigo" if ok else "orange"
        reply_target = str(handoff_meta.get("root_msg_id") or "")
        # Only reply to a genuine Feishu message ID (om_...), otherwise post cleanly to chat_id
        if not reply_target.startswith("om_"):
            reply_target = ""
    elif not ok:
        card_title = "执行提示"
    elif ctx.chat_type == "group" and not handoff_footer:
        # Short casual group replies render as natural plain-text bubbles; non-@ chatter posts
        # directly into the group flow without a stiff quote bar unless replying to a quote.
        prefer_plain = True
        if not is_explicit_mention and not parent_id:
            reply_target = ""

    sent_msg_id = feishu_io.send_reply(
        ctx.chat_id,
        reply_target,
        final_reply,
        title=card_title,
        template=card_tpl,
        image_allowed_roots=ctx.image_allowed_roots,
        file_allowed_roots=ctx.file_allowed_roots,
        strict_no_symlink=not run_unsandboxed,
        require_uid=guest_req_uid,
        base_dir=ctx.workspace_dir,
        prefer_plain_text=prefer_plain,
    )
    if ctx.chat_type == "group":
        if bot_msg_id and sent_msg_id:
            group_bus.update_message_id(ctx.chat_id, bot_msg_id, sent_msg_id)
        feishu_io.invalidate_chat_history_cache(ctx.chat_id)
        if ok and reply:
            plugin_manager.run_group_reply_sent(
                ctx,
                reply,
                {
                    "msg_id": msg_id,
                    "sent_msg_id": sent_msg_id,
                    "handoff_meta": handoff_meta,
                    "is_explicit_mention": is_explicit_mention,
                    "smart_passive": smart_passive,
                },
                eff_api,
            )
    return ok


def _execute_bus_handoff(handoff: dict[str, Any]) -> None:
    hid = str(handoff.get("handoff_id") or "")
    chat_id = str(handoff.get("chat_id") or "")
    origin_sender_id = str(handoff.get("origin_sender_id") or "ou_bus_relay")
    origin_sender_name = str(handoff.get("origin_sender_name") or "群成员")
    prompt = str(handoff.get("prompt") or "")
    ok = False
    try:
        # CRITICAL: Bot-to-bot handoffs and autochat ALWAYS execute inside low-privilege sandbox,
        # and skip_user_acl=True prevents foreign Feishu app open_ids from polluting users_acl.json!
        allowed, ctx = workspace.build_request_context(
            chat_id,
            "group",
            origin_sender_id,
            force_sandboxed=True,
            skip_user_acl=True,
            override_sender_label=origin_sender_name,
        )
        if not allowed or not ctx:
            state.log.warning("Group Bus handoff #%s skipped: blocked chat/sender", hid)
            return
        ok = process_message(
            ctx,
            msg_id=f"handoff_{hid}",
            text=prompt,
            handoff_meta=handoff,
        )
    except Exception:
        state.log.exception("Group Bus handoff #%s execution error", hid)
        ok = False
    finally:
        group_bus.finish_handoff(hid, ok=ok)


def _sync_own_bot_groups() -> None:
    """Publish this bot's Feishu group memberships onto group_bus (live chat.list + local ACL)."""
    if not group_bus.is_enabled():
        return
    try:
        ok_c, chats, _ = feishu_io.list_bot_chats(page_size=100, max_items=100)
        if ok_c:
            group_bus.sync_bot_groups([c["chat_id"] for c in chats if c.get("chat_id")], replace=True)
            return
        with state.acl_lock:
            cids = list((state.load_acl().get("groups") or {}).keys())
        if cids:
            group_bus.sync_bot_groups(cids, replace=False)
    except Exception:
        pass


def _group_bus_loop() -> None:
    last_hb = 0.0
    last_grp_sync = 0.0
    last_reap = 0.0
    last_brain_bak = 0.0
    while not _bus_stop_ev.is_set():
        try:
            now = time.time()
            if state.is_unified_brain_enabled():
                ub_cfg = state.get_unified_brain_config()
                if (now - last_brain_bak) >= ub_cfg["backup_interval_secs"]:
                    try:
                        with state.sessions_lock:
                            ub_cid = state.load_sessions().get(state.UNIFIED_BRAIN_SESSION_KEY)
                        gb = backends.get_guest_backend()
                        snap = backends.AgentBackend.backup_unified_brain_state(
                            gb.name,
                            conv_id=ub_cid,
                            keep_count=ub_cfg["backup_keep_count"],
                        )
                        if snap:
                            state.log.info("Unified brain backup saved: %s", snap.name)
                    except Exception as exc:
                        state.log.debug("Unified brain backup skipped: %s", exc)
                    last_brain_bak = now
            if group_bus.is_enabled():
                if (now - last_hb) >= 30.0:
                    guest_b = backends.get_guest_backend()
                    with state.cfg_lock:
                        self_aid = str(state.cfg.get("app_id") or "")
                    group_bus.heartbeat(
                        state.bot_name or group_bus.get_bot_handle(),
                        guest_b.name,
                        state.bot_open_id,
                        bot_app_id=self_aid,
                        bot_aliases=state.get_bot_wake_names(),
                    )
                    last_hb = now
                if (now - last_grp_sync) >= 300.0:
                    _sync_own_bot_groups()
                    last_grp_sync = now
                if (now - last_reap) >= 300.0:
                    reaped = group_bus.reap_stale_handoffs(max_age_secs=max(state.AGY_TIMEOUT_SECS + 180, 900))
                    if reaped:
                        state.log.info("Reaped %d stale running group_bus handoff(s)", reaped)
                    last_reap = now
                handoff = group_bus.claim_next_handoff()
                if handoff:
                    t = threading.Thread(target=_execute_bus_handoff, args=(handoff,), daemon=True)
                    t.start()
                    continue
        except Exception as exc:
            state.log.debug("group_bus_loop iteration ignored: %s", exc)
        poll_secs = max(0.3, min(float(group_bus.get_config().get("poll_interval_secs", 1.0)), 10.0))
        _bus_stop_ev.wait(poll_secs)


def _record_passive_group_msg(
    chat_id: str,
    sender_open_id: str,
    msg_id: str,
    text: str,
    parent_id: str = "",
) -> None:
    """Silently record a non-@ group human message into the shared timeline (respecting ACL blocks)."""
    try:
        is_alias = False
        with state.acl_lock:
            acl = state.load_acl()
            u = (acl.get("users") or {}).get(sender_open_id)
            g = (acl.get("groups") or {}).get(chat_id)
            if isinstance(u, dict) and u.get("blocked") and not state.is_owner_user(sender_open_id, chat_type="group"):
                return
            if isinstance(g, dict) and g.get("blocked"):
                return
            label = ""
            acl_dirty = False
            if isinstance(u, dict):
                alias_s = str(u.get("alias") or "").strip()
                if alias_s:
                    label = alias_s
                    is_alias = True
                else:
                    label = str(u.get("feishu_name") or "").strip()
                if isinstance(g, dict):
                    u_groups = u.setdefault("groups", [])
                    if isinstance(u_groups, list) and chat_id not in u_groups:
                        u_groups.append(chat_id)
                        acl_dirty = True
                    g_members = g.setdefault("members", [])
                    if isinstance(g_members, list) and sender_open_id not in g_members:
                        g_members.append(sender_open_id)
                        acl_dirty = True
            if acl_dirty:
                state.save_acl(acl)
        if not label:
            label = f"用户_{state.short_id(sender_open_id)}"
        group_bus.record_message(
            chat_id=chat_id,
            msg_id=msg_id,
            sender_id=sender_open_id,
            sender_name=label,
            content=text,
            sender_kind="human",
            parent_id=parent_id,
            sender_is_alias=is_alias,
        )
    except Exception:
        pass


_COALESCE_BYPASS_WORDS = {"帮助", "新对话", "重置对话"}


def _should_bypass_coalesce(text: str, image_keys: list[str], file_items: list[tuple[str, str]]) -> bool:
    """Slash commands and built-in control phrases execute immediately (0ms debounce)."""
    if image_keys or file_items:
        return False
    s = (text or "").strip()
    if not s:
        return False
    first = s.split()[0].lower()
    return first.startswith("/") or first in _COALESCE_BYPASS_WORDS


def _clear_reactions_quiet(reactions: list[tuple[str, str]]) -> None:
    for mid, rid in reactions:
        if mid and rid:
            feishu_io.delete_reaction(mid, rid)


def _attach_early_typing(chat_id: str, chat_type: str, sender_open_id: str, msg_id: str) -> str | None:
    """Attach an immediate Typing reaction during debounce ONLY if the user/group is not blocked."""
    try:
        with state.acl_lock:
            acl = state.load_acl()
            u = (acl.get("users") or {}).get(sender_open_id)
            g = (acl.get("groups") or {}).get(chat_id)
            if (
                isinstance(u, dict)
                and u.get("blocked")
                and not state.is_owner_user(sender_open_id, chat_type=chat_type)
            ):
                return None
            if chat_type == "group" and isinstance(g, dict) and g.get("blocked"):
                return None
        return feishu_io.add_reaction(msg_id, "Typing", fallbacks=state.READ_REACTION_CANDIDATES[1:])
    except Exception:
        return None


def _archive_superseded_group_msgs(items: list[QueuedMessage]) -> None:
    """Silently archive superseded non-@ group chatter into the shared timeline for context."""
    for m in items:
        if m.text:
            _record_passive_group_msg(m.chat_id, m.sender_open_id, m.msg_id, m.text, m.parent_id)


def _run_coalesced_batch(
    chat_id: str,
    chat_type: str,
    sender_open_id: str,
    pop_batch,
) -> None:
    """
    Acquire `session_lock`, then atomically drain buffered consecutive messages and process
    them as ONE turn. For group live slots, builds `ctx` using the popped batch's actual
    `sender_open_id` so superseded speakers never bleed identity or ACL across users.
    """
    batch: MergedBatch | None = None
    reactions: list[tuple[str, str]] = []
    ok = False
    try:
        lock_key = state.resolve_lock_key(chat_id, chat_type, sender_open_id)
        lock = state.get_session_lock(lock_key)
        with lock:
            batch = pop_batch()
            if batch is None:
                return
            reactions = list(batch.reactions)
            allowed, ctx = workspace.build_request_context(chat_id, chat_type, batch.sender_open_id)
            if not allowed or not ctx:
                state.log.warning(
                    "Blocked coalesced batch sender=%s chat=%s type=%s",
                    batch.sender_open_id[:10],
                    chat_id[:10],
                    chat_type,
                )
                return
            # If early Typing wasn't attached (e.g. upgraded from smart_passive -> explicit @), attach now
            if not batch.smart_passive and not reactions:
                rid = feishu_io.add_reaction(batch.msg_id, "Typing", fallbacks=state.READ_REACTION_CANDIDATES[1:])
                if rid:
                    reactions.append((batch.msg_id, rid))
            if batch.count > 1:
                state.log.info(
                    "Coalesced %d consecutive msgs chat=%s sender=%s text_len=%d imgs=%d files=%d",
                    batch.count,
                    chat_id[:10],
                    state.short_id(batch.sender_open_id),
                    len(batch.text),
                    len(batch.image_sources),
                    len(batch.file_sources),
                )
            api = commands.build_plugin_api()
            ok = _process_message_locked(
                ctx,
                batch.msg_id,
                batch.text,
                batch.image_keys,
                batch.file_items,
                api=api,
                parent_id=batch.parent_id,
                smart_passive=batch.smart_passive,
                image_sources=batch.image_sources,
                file_sources=batch.file_sources,
                is_explicit_mention=batch.is_explicit_mention,
            )
    except Exception as exc:
        state.log.exception(
            "run_coalesced_batch error chat=%s sender=%s",
            chat_id[:10],
            (batch.sender_open_id if batch else sender_open_id)[:10],
        )
        if batch is not None:
            is_owner_p2p = (chat_type == "p2p") and state.is_owner_user(batch.sender_open_id, chat_type="p2p")
            err_txt = f"⚠️ 处理消息时发生异常：`{exc}`" if is_owner_p2p else "⚠️ 处理消息时发生异常，请稍后重试。"
            try:
                feishu_io.send_reply(chat_id, batch.msg_id, err_txt, title="执行异常", template="orange")
            except Exception:
                state.log.exception("failed to send coalesced error notice")
    finally:
        _clear_reactions_quiet(reactions)
        if ok and batch is not None and not batch.smart_passive:
            feishu_io.add_reaction(batch.msg_id, "DONE", fallbacks=state.DONE_REACTION_CANDIDATES[1:])


def _dispatch_group_text_plugin_worker(
    chat_id: str,
    sender_open_id: str,
    msg_id: str,
    clean_text: str,
    parent_id: str = "",
) -> None:
    """Lock-free worker for natural-language public plugin triggers (e.g. meeting/discussion phrases)."""
    try:
        allowed, ctx = workspace.build_request_context(chat_id, "group", sender_open_id)
        if not allowed or not ctx:
            return
        api = commands.build_plugin_api()
        plugin_manager.ensure_loaded(api=api)
        handled, reply, title = plugin_manager.dispatch_group_text(
            ctx,
            clean_text,
            {"msg_id": msg_id, "parent_id": parent_id},
            api,
        )
        if handled and reply:
            feishu_io.send_reply(
                ctx.chat_id,
                msg_id if title else "",
                reply,
                title=title,
                template="turquoise",
                prefer_plain_text=(title is None),
            )
    except Exception:
        state.log.exception("group text plugin worker error chat=%s msg=%s", chat_id[:10], msg_id[:12])


def _dispatch_worker(
    chat_id: str,
    chat_type: str,
    sender_open_id: str,
    msg_id: str,
    text: str,
    image_keys: list[str],
    file_items: list[tuple[str, str]],
    unsupported_mtype: str = "",
    parent_id: str = "",
    smart_passive: bool = False,
) -> None:
    try:
        allowed, ctx = workspace.build_request_context(chat_id, chat_type, sender_open_id)
        if not allowed or not ctx:
            state.log.warning(
                "Blocked message sender=%s chat=%s type=%s",
                sender_open_id[:10],
                chat_id[:10],
                chat_type,
            )
            return
        if unsupported_mtype:
            if chat_type == "p2p":
                feishu_io.send_reply(
                    chat_id,
                    msg_id,
                    f"目前支持文字、图片、图文混排与文件消息（暂不支持 `{unsupported_mtype}` 类型）。",
                    title=None,
                    template="orange",
                )
            return
        read_reaction_id = (
            None
            if smart_passive
            else feishu_io.add_reaction(msg_id, "Typing", fallbacks=state.READ_REACTION_CANDIDATES[1:])
        )
        process_message(
            ctx,
            msg_id,
            text,
            image_keys,
            file_items,
            read_reaction_id=read_reaction_id,
            parent_id=parent_id,
            smart_passive=smart_passive,
        )
    except Exception:
        state.log.exception("dispatch_worker error chat=%s msg=%s", chat_id[:10], msg_id[:12])


def on_message_receive(data: P2ImMessageReceiveV1) -> None:
    try:
        ev = data.event
        if not ev or not ev.message:
            return
        msg = ev.message
        msg_id = msg.message_id or ""
        if not msg_id or not state.mark_seen(msg_id):
            return

        sender_open_id = ""
        sender_type = ""
        if ev.sender:
            sender_type = str(getattr(ev.sender, "sender_type", "") or "").strip().lower()
            if ev.sender.sender_id:
                sender_open_id = ev.sender.sender_id.open_id or ""
        # CRITICAL ANTI-LOOP GUARD: Ignore bot/app/system messages delivered via Feishu WS!
        # Sibling bots collaborate strictly via `group_bus` (with round caps & /stop circuit breaker),
        # and external bots are already read safely via `im.v1.message.list` timeline backfill.
        if sender_type and sender_type != "user":
            state.log.debug("Ignored non-user Feishu WS event sender_type=%r msg=%s", sender_type, msg_id[:12])
            return
        if not sender_open_id:
            return
        if state.bot_open_id and sender_open_id == state.bot_open_id:
            return

        chat_id = msg.chat_id or ""
        chat_type = (getattr(msg, "chat_type", None) or "").strip().lower()
        if not chat_id or chat_type not in ("p2p", "group"):
            state.log.warning("Ignored message with invalid chat_id/chat_type=%r", chat_type)
            return
        if chat_type == "group" and group_bus.is_recorded_bot_message(chat_id, msg_id):
            state.log.debug("Ignored already-recorded bot msg on group_bus chat=%s msg=%s", chat_id[:10], msg_id[:12])
            return

        parent_id = str(getattr(msg, "parent_id", "") or "").strip()
        mtype = msg.message_type or ""
        try:
            raw_content = json.loads(msg.content or "{}")
        except Exception:
            raw_content = {}
        if not isinstance(raw_content, dict):
            raw_content = {}
        text = ""
        image_keys: list[str] = []
        file_items: list[tuple[str, str]] = []
        post_at_ids: list[str] = []

        if mtype == "text":
            text = str(raw_content.get("text", "")).strip()
        elif mtype == "image":
            ik = str(raw_content.get("image_key", "")).strip()
            if ik:
                image_keys.append(ik)
        elif mtype == "file":
            fk = str(raw_content.get("file_key", "")).strip()
            fn = str(raw_content.get("file_name", "")).strip()
            if fk:
                file_items.append((fk, fn))
        elif mtype == "post":
            text, image_keys, post_at_ids = feishu_io.parse_post_content(raw_content, mentions=msg.mentions)
        elif mtype == "sticker":
            if chat_type == "p2p":
                text = "（用户发来了一个飞书大表情/表情包；飞书服务端接口暂不支持机器人读取表情包原图画面，请结合当前对话上下文简短自然回应，切勿假装看到了具体画面。）"
            else:
                return
        else:
            if chat_type == "p2p":
                t = threading.Thread(
                    target=_dispatch_worker,
                    args=(chat_id, chat_type, sender_open_id, msg_id, "", [], [], mtype, parent_id),
                    daemon=True,
                )
                t.start()
            return

        plugin_api = commands.build_plugin_api()
        plugin_manager.ensure_loaded(api=plugin_api)
        smart_passive = False
        is_explicit_mention = True
        if chat_type == "group":
            group_bus.record_bot_group(chat_id)
            explicitly_for_bot = feishu_io.is_group_message_for_bot(
                msg,
                text,
                post_at_ids,
                extra_group_cmds=plugin_manager.get_group_direct_commands(),
            )
            has_mentions = feishu_io.has_any_mention(msg, post_at_ids)
            clean_group_text = feishu_io.strip_bot_mentions(text, msg.mentions) if (text and msg.mentions) else text
            # Natural-language group plugin triggers (e.g. "开会讨论一下...", "散会") without `/` prefix
            if (
                clean_group_text
                and not image_keys
                and not file_items
                and not clean_group_text.startswith("/")
                and (not has_mentions or explicitly_for_bot)
                and plugin_manager.has_group_text_match(chat_id, clean_group_text, plugin_api)
            ):
                if group_bus.claim_group_message(chat_id, f"plg_txt_{msg_id}"):
                    t_plg = threading.Thread(
                        target=_dispatch_group_text_plugin_worker,
                        args=(chat_id, sender_open_id, msg_id, clean_group_text, parent_id),
                        daemon=True,
                    )
                    t_plg.start()
                return
            if explicitly_for_bot and not has_mentions:
                # Bare slash command in a multi-bot group: deduplicate /groupmode & public plugin cmds
                toks = (text or "").strip().split()
                first_bare = toks[0].lower() if toks else ""
                if first_bare == "/groupmode":
                    if len(toks) >= 2 and toks[1].strip().lower() in ("at", "mention", "off", "close", "关"):
                        state.set_group_reply_mode(chat_id, "at")
                    if not group_bus.claim_group_message(chat_id, f"cmd_gm_{msg_id}"):
                        return
                elif first_bare and first_bare in plugin_manager.get_group_direct_commands():
                    if not group_bus.claim_group_message(chat_id, f"cmd_pub_{msg_id}"):
                        return
            elif not explicitly_for_bot:
                matched_wake_name = (
                    state.match_wake_name(text, state.get_bot_wake_names())
                    if (not has_mentions and text and state.is_bot_name_trigger_enabled())
                    else None
                )
                if matched_wake_name:
                    smart_passive = state.get_bot_name_trigger_mode() == "smart"
                    is_explicit_mention = True
                    state.log.info(
                        "Name-triggered group msg chat=%s matched=%r msg=%s",
                        chat_id[:10],
                        matched_wake_name,
                        msg_id[:12],
                    )
                else:
                    # Do NOT hijack via free/smart mode if the message calls another sibling bot by name!
                    other_named_bot = (
                        group_bus.matches_other_bot_name_in_chat(chat_id, text, exclude_handle=group_bus.get_bot_handle())
                        if (not has_mentions and text)
                        else None
                    )
                    free_mode = (
                        _resolve_non_mention_group_mode(chat_id)
                        if (not has_mentions and not other_named_bot and (text or image_keys or file_items))
                        else ""
                    )
                    if free_mode in ("free", "smart") and group_bus.claim_group_message(chat_id, msg_id):
                        smart_passive = free_mode == "smart"
                        is_explicit_mention = False
                    else:
                        # Passively record human discussion into local Group Bus timeline for future @mentions
                        passive_txt = feishu_io.strip_bot_mentions(text, msg.mentions) if (text and msg.mentions) else text
                        if passive_txt:
                            t_rec = threading.Thread(
                                target=_record_passive_group_msg,
                                args=(chat_id, sender_open_id, msg_id, passive_txt, parent_id),
                                daemon=True,
                            )
                            t_rec.start()
                        state.log.debug("Recorded passive group msg chat=%s msg=%s", chat_id[:10], msg_id[:12])
                        return

        if text and msg.mentions:
            text = feishu_io.strip_bot_mentions(text, msg.mentions)
        if not text and not image_keys and not file_items:
            return

        if message_coalescer.is_enabled() and not _should_bypass_coalesce(text, image_keys, file_items):
            message_coalescer.submit(
                QueuedMessage(
                    chat_id=chat_id,
                    chat_type=chat_type,
                    sender_open_id=sender_open_id,
                    msg_id=msg_id,
                    text=text,
                    image_keys=image_keys,
                    file_items=file_items,
                    parent_id=parent_id,
                    smart_passive=smart_passive,
                    is_explicit_mention=is_explicit_mention,
                ),
                run_batch=_run_coalesced_batch,
                on_attach_typing=_attach_early_typing,
                on_clear_reaction=feishu_io.delete_reaction,
                on_supersede=_archive_superseded_group_msgs,
            )
            return

        # Instant 0ms path for slash commands (and clean discard of stale fragments on /new or /stop)
        first_cmd = (text or "").strip().split()[0].lower() if (text or "").strip() else ""
        discarded_rx: list[tuple[str, str]] = []
        if first_cmd in ("/new", "/reset", "新对话", "重置对话"):
            discarded_rx = message_coalescer.discard(chat_id, sender_open_id)
        elif chat_type == "group" and first_cmd == "/stop":
            discarded_rx = message_coalescer.discard_chat(chat_id)
        if discarded_rx:
            threading.Thread(target=_clear_reactions_quiet, args=(discarded_rx,), daemon=True).start()

        t = threading.Thread(
            target=_dispatch_worker,
            args=(chat_id, chat_type, sender_open_id, msg_id, text, image_keys, file_items, "", parent_id, smart_passive),
            daemon=True,
        )
        t.start()
    except Exception as exc:
        state.log.exception("on_message_receive error: %s", exc)


def _handle_shutdown(signum, _frame) -> None:
    global _android_gateway
    state.log.info("Received signal %s, stopping active guest sandbox units...", signum)
    _plugin_reload_stop_ev.set()
    _plugin_reload_ev.set()
    _bus_stop_ev.set()
    _clear_reactions_quiet(message_coalescer.stop())
    if _android_gateway is not None:
        try:
            stop_fn = getattr(_android_gateway, "stop", None)
            if callable(stop_fn):
                stop_fn()
        except Exception as exc:
            state.log.debug("Android gateway stop ignored: %s", exc)
        _android_gateway = None
    sandbox.stop_all_active_guest_units()
    plugin_manager.reset()
    sys.exit(0)


def main() -> None:
    global _android_gateway
    signal.signal(signal.SIGTERM, _handle_shutdown)
    signal.signal(signal.SIGINT, _handle_shutdown)
    if hasattr(signal, "SIGUSR1"):
        try:
            signal.signal(signal.SIGUSR1, _handle_plugin_reload_signal)
        except (ValueError, OSError):
            pass
    state.cfg = state.load_config()
    app_id = state.cfg["app_id"]
    app_secret = state.cfg["app_secret"]

    state.api_client = (
        lark.Client.builder()
        .app_id(app_id)
        .app_secret(app_secret)
        .log_level(lark.LogLevel.WARNING)
        .build()
    )
    feishu_io.fetch_bot_info()

    owner_backend = backends.get_owner_backend()
    guest_backend = backends.get_guest_backend()
    plugin_manager.load_all(api=commands.build_plugin_api(), force=True)

    _plugin_reload_stop_ev.clear()
    _plugin_reload_ev.clear()
    reload_t = threading.Thread(
        target=_plugin_reload_loop,
        name="gravbox-plugin-reload",
        daemon=True,
    )
    reload_t.start()

    agw_cfg = state.cfg.get("android_gateway")
    if isinstance(agw_cfg, dict) and agw_cfg.get("enabled"):
        try:
            from . import android_gateway as _agw_mod

            gw = getattr(_agw_mod, "gateway", None)
            if gw is not None and callable(getattr(gw, "start", None)):
                gw.start()
                _android_gateway = gw
                state.log.info("Android peripheral gateway started")
        except Exception as exc:
            state.log.warning("Failed to start Android peripheral gateway: %s", exc)

    if group_bus.is_enabled():
        _bus_stop_ev.clear()
        reaped_boot = group_bus.reap_stale_handoffs(bot_handle=group_bus.get_bot_handle())
        if reaped_boot:
            state.log.info("Cleared %d orphaned running handoff(s) for @%s on startup", reaped_boot, group_bus.get_bot_handle())
        group_bus.heartbeat(
            state.bot_name or group_bus.get_bot_handle(),
            guest_backend.name,
            state.bot_open_id,
            bot_app_id=app_id,
            bot_aliases=state.get_bot_wake_names(),
        )
        _sync_own_bot_groups()
        bus_t = threading.Thread(target=_group_bus_loop, daemon=True)
        bus_t.start()

    ev_builder = (
        lark.EventDispatcherHandler.builder("", "")
        .register_p2_im_message_receive_v1(on_message_receive)
        .register_p2_im_message_message_read_v1(lambda _d: None)
    )
    if hasattr(ev_builder, "register_p2_im_chat_member_bot_added_v1"):
        ev_builder = ev_builder.register_p2_im_chat_member_bot_added_v1(
            lambda _d: threading.Thread(target=_sync_own_bot_groups, daemon=True).start()
        )
    if hasattr(ev_builder, "register_p2_im_chat_member_bot_deleted_v1"):
        ev_builder = ev_builder.register_p2_im_chat_member_bot_deleted_v1(
            lambda _d: threading.Thread(target=_sync_own_bot_groups, daemon=True).start()
        )
    event_handler = ev_builder.build()

    ws_client = lark.ws.Client(
        app_id,
        app_secret,
        event_handler=event_handler,
        log_level=lark.LogLevel.WARNING,
    )
    sandbox_mode = getattr(state, "get_sandbox_mode", lambda: "systemd")()
    state.log.info(
        "Starting GravBox v%s (owner_backend=%s guest_backend=%s sandbox=%s bot_handle=@%s plugins=%d guest_user=%s spaces=%s)...",
        "2.0.0",
        owner_backend.name,
        guest_backend.name,
        sandbox_mode,
        group_bus.get_bot_handle(),
        len(plugin_manager.list_plugins()),
        state.GUEST_USER,
        state.SPACES_DIR,
    )
    ws_client.start()
