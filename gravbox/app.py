"""Message processing pipeline, Feishu WebSocket event dispatcher, and process lifecycle."""

from __future__ import annotations

import json
import signal
import sys
import threading
import time

import lark_oapi as lark
from lark_oapi.api.im.v1 import P2ImMessageReceiveV1

from . import backends, commands, feishu_io, memory_bridge, models, sandbox, state, subagents, workspace
from .plugins import plugin_manager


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


def process_message(
    ctx: state.RequestContext,
    msg_id: str,
    text: str,
    image_keys: list[str] | None = None,
    file_items: list[tuple[str, str]] | None = None,
    read_reaction_id: str | None = None,
) -> None:
    api = commands.build_plugin_api()
    plugin_manager.ensure_loaded(api=api)

    # Fast lock-free path for control/task/model/lock-free plugin commands
    first_tok = (text or "").strip().split()[0].lower() if (text or "").strip() else ""
    lock_free_set = state.LOCK_FREE_CMDS | plugin_manager.get_lock_free_commands()
    if not image_keys and not file_items and first_tok in lock_free_set:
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
                return
        except Exception as exc:
            finished_lock_free = True
            state.log.exception("lock-free command error key=%s cmd=%s", ctx.session_key[:24], first_tok)
            err_txt = f"⚠️ 指令执行异常：`{exc}`" if ctx.is_owner_p2p else "⚠️ 指令执行异常，请稍后重试。"
            try:
                feishu_io.send_reply(ctx.chat_id, msg_id, err_txt, title="执行异常", template="orange")
            except Exception:
                pass
            return
        finally:
            if finished_lock_free and read_reaction_id is not None:
                feishu_io.delete_reaction(msg_id, read_reaction_id)
                if ok:
                    feishu_io.add_reaction(msg_id, "DONE", fallbacks=state.DONE_REACTION_CANDIDATES[1:])

    lock = state.get_session_lock(ctx.session_key)
    ok = False
    try:
        with lock:
            ok = _process_message_locked(ctx, msg_id, text, image_keys, file_items, api=api)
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


def _process_message_locked(
    ctx: state.RequestContext,
    msg_id: str,
    text: str,
    image_keys: list[str] | None = None,
    file_items: list[tuple[str, str]] | None = None,
    api=None,
) -> bool:
    eff_api = api or commands.build_plugin_api()
    plugin_manager.ensure_loaded(api=eff_api)

    chown_guest = not ctx.is_owner_p2p
    img_paths: list[str] = []
    img_errs: list[str] = []
    for ik in (image_keys or [])[:4]:
        path, err = feishu_io.download_message_image(msg_id, ik, ctx.inbox_dir, chown_guest=chown_guest)
        if path:
            img_paths.append(path)
        else:
            img_errs.append(f"图片({ik[-8:]}): {err}")

    rx_file_paths: list[str] = []
    file_errs: list[str] = []
    for fk, fname in (file_items or [])[:2]:
        path, err = feishu_io.download_message_file(msg_id, fk, ctx.inbox_dir, fname, chown_guest=chown_guest)
        if path:
            rx_file_paths.append(path)
        else:
            label = fname or fk[-8:]
            file_errs.append(f"文件({label}): {err}")

    media_errs = img_errs + file_errs
    has_requested_media = bool(image_keys or file_items)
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

    if not has_requested_media:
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

    # Bidirectional scoped memory bridge (host-side read-only injection):
    # - Group chat: inject sender identity + read-only personal memory (Owner strictly PROFILE.md only)
    # - Private chat: inject read-only public MEMORY.md of non-blocked groups this user belongs to
    if ctx.chat_type == "group":
        agent_prompt = memory_bridge.build_group_prompt_with_speaker_memory(ctx, prompt_text)
    else:
        agent_prompt = memory_bridge.build_dm_prompt_with_group_memories(ctx, prompt_text)

    # Plugin pre-prompt middleware (strictly scoped by plugin.scope)
    agent_prompt = plugin_manager.run_before_prompt(ctx, agent_prompt, eff_api)

    with state.sessions_lock:
        sessions = state.load_sessions()
        conv_id = sessions.get(ctx.session_key)
        if not conv_id and ctx.legacy_session_key and ctx.legacy_session_key in sessions:
            conv_id = sessions.pop(ctx.legacy_session_key)
            sessions[ctx.session_key] = conv_id
            state.save_sessions(sessions)
            state.log.info(
                "Migrated legacy owner session %s -> %s",
                ctx.legacy_session_key[:10],
                ctx.session_key[:24],
            )

    backend = backends.get_backend_for_context(ctx)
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
                msg_id,
                f"⏳ 任务较复杂，仍在当前会话后台执行中（单轮上限 {state.AGY_TIMEOUT_SECS // 60} 分钟，不会重置上下文），完成后马上发你…",
                title=None,
                template="wathet",
            )

    hint_t = threading.Thread(target=_notify_slow, daemon=True)
    hint_t.start()
    try:
        ok, reply, new_cid = run_agent(agent_prompt, conv_id, ctx)

        # STRICT ALLOWLIST: ONLY retry with a fresh conversation if the error explicitly
        # indicates the saved conversation ID itself does not exist / is corrupted.
        if not ok and conv_id and backend.is_invalid_conversation_error(reply):
            state.log.warning("saved conv=%s invalid (%s), retrying fresh conversation", conv_id[:8], reply[:120])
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
            sessions[ctx.session_key] = new_cid
            state.save_sessions(sessions)

    # Check if main agent delegated a heavy task to an async background subagent via [[SUBAGENT:...]]
    if ok:
        reply, bg_prompts = subagents.extract_subagent_tasks(reply)
        if bg_prompts:
            sp_ok, tid, sp_err = subagents.spawn_background_subagent(ctx, msg_id, bg_prompts[0])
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
        # Plugin post-reply middleware (strictly scoped by plugin.scope)
        reply = plugin_manager.run_after_reply(ctx, reply, eff_api)

    guest_req_uid: int | None = None
    if not ctx.is_owner_p2p:
        try:
            guest_req_uid = state.get_guest_uid_gid()[0]
        except Exception:
            guest_req_uid = None

    feishu_io.send_reply(
        ctx.chat_id,
        msg_id,
        reply,
        title=None if ok else "执行提示",
        template="blue" if ok else "orange",
        image_allowed_roots=ctx.image_allowed_roots,
        file_allowed_roots=ctx.file_allowed_roots,
        strict_no_symlink=not ctx.is_owner_p2p,
        require_uid=guest_req_uid,
        base_dir=ctx.workspace_dir,
    )
    return ok


def _dispatch_worker(
    chat_id: str,
    chat_type: str,
    sender_open_id: str,
    msg_id: str,
    text: str,
    image_keys: list[str],
    file_items: list[tuple[str, str]],
    unsupported_mtype: str = "",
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
        read_reaction_id = feishu_io.add_reaction(msg_id, "Typing", fallbacks=state.READ_REACTION_CANDIDATES[1:])
        process_message(ctx, msg_id, text, image_keys, file_items, read_reaction_id=read_reaction_id)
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
        if ev.sender and ev.sender.sender_id:
            sender_open_id = ev.sender.sender_id.open_id or ""
        if not sender_open_id:
            return

        chat_id = msg.chat_id or ""
        chat_type = (getattr(msg, "chat_type", None) or "").strip().lower()
        if not chat_id or chat_type not in ("p2p", "group"):
            state.log.warning("Ignored message with invalid chat_id/chat_type=%r", chat_type)
            return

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
                    args=(chat_id, chat_type, sender_open_id, msg_id, "", [], [], mtype),
                    daemon=True,
                )
                t.start()
            return

        plugin_manager.ensure_loaded(api=commands.build_plugin_api())
        if chat_type == "group" and not feishu_io.is_group_message_for_bot(
            msg,
            text,
            post_at_ids,
            extra_group_cmds=plugin_manager.get_group_direct_commands(),
        ):
            state.log.debug("Ignored group msg not directed at bot chat=%s msg=%s", chat_id[:10], msg_id[:12])
            return

        if text and msg.mentions:
            text = feishu_io.strip_bot_mentions(text, msg.mentions)
        if not text and not image_keys and not file_items:
            return

        t = threading.Thread(
            target=_dispatch_worker,
            args=(chat_id, chat_type, sender_open_id, msg_id, text, image_keys, file_items, ""),
            daemon=True,
        )
        t.start()
    except Exception as exc:
        state.log.exception("on_message_receive error: %s", exc)


def _handle_shutdown(signum, _frame) -> None:
    state.log.info("Received signal %s, stopping active guest sandbox units...", signum)
    sandbox.stop_all_active_guest_units()
    plugin_manager.reset()
    sys.exit(0)


def main() -> None:
    signal.signal(signal.SIGTERM, _handle_shutdown)
    signal.signal(signal.SIGINT, _handle_shutdown)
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

    event_handler = (
        lark.EventDispatcherHandler.builder("", "")
        .register_p2_im_message_receive_v1(on_message_receive)
        .register_p2_im_message_message_read_v1(lambda _d: None)
        .build()
    )

    ws_client = lark.ws.Client(
        app_id,
        app_secret,
        event_handler=event_handler,
        log_level=lark.LogLevel.WARNING,
    )
    state.log.info(
        "Starting GravBox (owner_backend=%s guest_backend=%s plugins=%d guest_user=%s spaces=%s)...",
        owner_backend.name,
        guest_backend.name,
        len(plugin_manager.list_plugins()),
        state.GUEST_USER,
        state.SPACES_DIR,
    )
    ws_client.start()
