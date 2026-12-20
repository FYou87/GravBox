"""Asynchronous background subagent orchestration (`/task`, `/bg`, `[[SUBAGENT:...]]`)."""

from __future__ import annotations

import os
from pathlib import Path
import re
import signal
import subprocess
import threading
import time
from typing import Any
import uuid

from . import backends, feishu_io, media, models, sandbox, state
from .group_bus import (
    extract_handoff_requests,
    group_bus,
    is_placeholder_directive_body,
    iter_balanced_directives,
)
from .plugins import plugin_manager


def _notify_subagent_turn_complete(
    ctx: state.RequestContext,
    task: state.BackgroundTask,
    backend_name: str,
    ok: bool,
    reply_text: str,
    dt: float,
    is_timeout: bool = False,
) -> None:
    try:
        from . import commands

        api = commands.build_plugin_api()
        plugin_manager.ensure_loaded(api=api)
        plugin_manager.run_turn_complete(
            ctx,
            {
                "user_text": (task.prompt or "")[:1500],
                "reply_text": (reply_text or "")[:2000],
                "ok": bool(ok),
                "dt": float(dt),
                "backend": backend_name,
                "bot_handle": group_bus.get_bot_handle(),
                "source": "subagent",
                "msg_id": task.reply_to_msg_id or f"bg_{task.task_id}",
                "task_id": task.task_id,
                "is_timeout": bool(is_timeout),
            },
            api,
        )
    except Exception:
        pass


def task_matches_context(task: state.BackgroundTask, ctx: state.RequestContext) -> bool:
    """Scope group tasks by `chat_id` (unifying `group:` and `group_owner:`) and DM tasks by `session_key`."""
    if ctx.chat_type == "group":
        return task.chat_type == "group" and task.chat_id == ctx.chat_id
    return task.session_key == ctx.session_key


def extract_subagent_tasks(text: str) -> tuple[str, list[str]]:
    """
    Extract up to 1 genuine `[[SUBAGENT:...]]` block from an interactive reply and strip it cleanly.
    Ignores Markdown code blocks/inline backticks and pure placeholders, and preserves nested
    `[[FILE:...]]` / `[[IMAGE:...]]` / `[[HANDOFF:...]]` markers inside the task body.
    """
    if not text or "[[SUBAGENT:" not in text:
        return text, []
    matches = iter_balanced_directives(text, "[[SUBAGENT:")
    if not matches:
        return text, []
    found: list[str] = []
    out_parts: list[str] = []
    last = 0
    for start, end, inner in matches:
        out_parts.append(text[last:start])
        body = (inner or "").strip()
        if is_placeholder_directive_body(body):
            out_parts.append(text[start:end])
        else:
            if len(found) < 1:
                found.append(body)
        last = end
    out_parts.append(text[last:])
    cleaned = re.sub(r"\n{3,}", "\n\n", "".join(out_parts)).strip()
    return cleaned, found


def _prune_bg_tasks() -> None:
    if len(state.bg_tasks) <= 80:
        return
    finished = sorted(
        (t for t in state.bg_tasks.values() if t.status not in ("queued", "running")),
        key=lambda t: t.finished_at or t.created_at,
    )
    for old in finished[: max(0, len(state.bg_tasks) - 80)]:
        state.bg_tasks.pop(old.task_id, None)


def _build_subagent_prompt(
    task: state.BackgroundTask,
    ctx: state.RequestContext,
    backend: backends.AgentBackend,
) -> str:
    """Build backend-aware background subagent prompt (no hardcoded single-CLI tool names)."""
    sender_note = (
        f"（群聊发起人：{ctx.sender_label} | id={state.short_id(ctx.sender_open_id)}）"
        if ctx.chat_type == "group"
        else ""
    )
    inner_rule = backend.inner_subagent_hint
    if ctx.is_owner_p2p:
        return (
            f"你正在作为后台异步子 Agent 执行长任务 `#{task.task_id}`{sender_note}。\n"
            f"规则：\n"
            f"1. {inner_rule}\n"
            f"2. 若产出图片或交付文件，保存到 `{state.BASE_DIR}/media/` 并在最终回复末尾附 `[[IMAGE:<路径>]]` 或 `[[FILE:<路径>]]`。\n"
            f"3. 完成后直接输出清晰的结果总结与交付物说明，不要在回复里再输出 `[[SUBAGENT:...]]`。\n\n"
            f"【任务内容】\n{task.prompt}"
        )
    if ctx.unsandboxed:
        return (
            f"你正在作为宿主机非沙箱后台异步子 Agent 执行管理员/老大在群里派发的长任务 `#{task.task_id}`{sender_note}。\n"
            f"规则：\n"
            f"1. {inner_rule}\n"
            f"2. 同群协作机器人的共享文件已自动同步至当前工作区 `./shared/`；若产出图片或交付文件，优先保存到当前群工作区 `./media/out/`（需要给同群其他机器人读取的文件同时放到 `./shared/`），并在最终回复末尾附 `[[FILE:<路径>]]` 或 `[[IMAGE:<路径>]]`。\n"
            f"3. 回复将公开发到群聊，切勿输出凭据、密钥或未要求的私密持仓信息，不要再输出 `[[SUBAGENT:...]]`。如任务明确要求完成后交棒给同群其他协作机器人，可在最终回复末尾附一行 `[[HANDOFF:@<目标标识>:<清晰内容>]]`。\n\n"
            f"【任务内容】\n{task.prompt}"
        )
    if ctx.chat_type == "group":
        return (
            f"你正在作为后台异步子 Agent 执行群聊长任务 `#{task.task_id}`{sender_note}。\n"
            f"规则：\n"
            f"1. {inner_rule}\n"
            f"2. 同群协作机器人的共享文件已自动同步至当前工作区 `./shared/`；请把最终交付文件（网页、文档、JSON、图片等）保存到 `./media/out/`（需要给同群其他机器人读取的文件同时放到 `./shared/`），并在最终回复末尾附 `[[FILE:<路径>]]` 或 `[[IMAGE:<路径>]]` 以便自动发到飞书。\n"
            f"3. 严格只在当前工作目录内操作，不要在回复里再输出 `[[SUBAGENT:...]]`。如任务明确要求完成后交棒给同群其他协作机器人，可在最终回复末尾附一行 `[[HANDOFF:@<目标标识>:<清晰内容>]]`。\n\n"
            f"【任务内容】\n{task.prompt}"
        )
    return (
        f"你正在作为后台异步子 Agent 执行长任务 `#{task.task_id}`{sender_note}。\n"
        f"规则：\n"
        f"1. {inner_rule}\n"
        f"2. 请把最终交付文件（如网页、压缩包、文档、图片）保存到当前工作区的 `./media/out/` 目录，并在最终回复末尾附上 `[[FILE:<路径>]]` 或 `[[IMAGE:<路径>]]` 标记以便自动发到飞书。\n"
        f"3. 严格只在当前工作目录内操作，不要在回复里再输出 `[[SUBAGENT:...]]`。\n\n"
        f"【任务内容】\n{task.prompt}"
    )


def _run_background_subagent(task: state.BackgroundTask, ctx: state.RequestContext) -> None:
    """Execute a long task asynchronously as an isolated background subagent without blocking main chat."""
    backend = backends.get_backend_for_context(ctx)
    sub_prompt = _build_subagent_prompt(task, ctx, backend)
    try:
        from . import commands

        pre_api = commands.build_plugin_api()
        plugin_manager.ensure_loaded(api=pre_api)
        sub_prompt = plugin_manager.run_before_prompt(ctx, sub_prompt, pre_api)
    except Exception:
        pass

    eff_model = task.model or ""
    ok = False
    reply = ""

    def _exec_proc(cmd: list[str], cwd: str | None, env: dict | None, use_pg: bool) -> tuple[int, str, str]:
        proc = subprocess.Popen(
            cmd,
            cwd=cwd,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            start_new_session=use_pg,
        )
        with state.bg_tasks_lock:
            task.proc = proc
            if task.cancelled:
                if task.unit_name:
                    sandbox.stop_guest_unit(task.unit_name)
                try:
                    if use_pg:
                        os.killpg(proc.pid, signal.SIGTERM)
                    else:
                        proc.terminate()
                except Exception:
                    pass
        try:
            out, err = proc.communicate(timeout=state.BG_TASK_TIMEOUT_SECS + 10)
            return proc.returncode, out or "", err or ""
        except subprocess.TimeoutExpired:
            if task.unit_name:
                sandbox.stop_guest_unit(task.unit_name)
            try:
                if use_pg:
                    os.killpg(proc.pid, signal.SIGTERM)
                else:
                    proc.terminate()
            except Exception:
                pass
            try:
                proc.communicate(timeout=5)
            except Exception:
                pass
            raise

    run_unsandboxed = ctx.is_owner_p2p or ctx.unsandboxed
    if ctx.chat_type == "group" and group_bus.is_enabled():
        group_bus.pull_group_shared_files(ctx.chat_id, ctx.workspace_dir, chown_guest=not run_unsandboxed)
    try:
        if run_unsandboxed:
            with state.bg_tasks_lock:
                if task.cancelled:
                    task.status = "cancelled"
                    task.finished_at = time.time()
                    return
                task.status = "running"
                task.started_at = time.time()
            cmd = backend.build_owner_cmd(
                prompt=sub_prompt,
                conv_id=None,
                model=eff_model or None,
                timeout_secs=state.BG_TASK_TIMEOUT_SECS,
            )
            env = backend.build_owner_env(model=eff_model or None)
            run_cwd = str(state.BASE_DIR if ctx.is_owner_p2p else ctx.workspace_dir)
            try:
                rc, out, err = _exec_proc(cmd, run_cwd, env, use_pg=True)
            finally:
                if not ctx.is_owner_p2p and ctx.chat_type == "group":
                    backend._restore_group_guest_ownership(ctx.workspace_dir)
            ok, reply, _ = backend.parse_output(rc, out, err, None, is_owner_p2p=True)
        else:
            ready, reason = backend.check_sandbox_ready()
            if not ready:
                state.log.error("Background subagent sandbox not ready: %s", reason)
                with state.bg_tasks_lock:
                    task.status = "failed"
                    task.finished_at = time.time()
                feishu_io.send_reply(
                    ctx.chat_id,
                    task.reply_to_msg_id,
                    "⚠️ 沙箱环境未就绪，后台任务未能启动。",
                    title=f"后台任务失败 #{task.task_id}",
                    template="orange",
                )
                return

            with state.guest_bg_semaphore:
                with state.bg_tasks_lock:
                    if task.cancelled:
                        task.status = "cancelled"
                        task.finished_at = time.time()
                        return
                    task.status = "running"
                    task.started_at = time.time()
                    task.unit_name = f"feishu-agy-bg-{task.task_id}"
                with state.guest_units_lock:
                    state.active_guest_units.add(task.unit_name)
                try:
                    cmd = backend.build_guest_cmd(
                        prompt=sub_prompt,
                        conv_id=None,
                        workspace_dir=ctx.workspace_dir,
                        unit_name=task.unit_name,
                        model_override=eff_model,
                        timeout_secs=state.BG_TASK_TIMEOUT_SECS,
                    )
                    rc, out, err = _exec_proc(cmd, None, None, use_pg=False)
                    ok, reply, _ = backend.parse_output(rc, out, err, None, is_owner_p2p=False)
                finally:
                    with state.guest_units_lock:
                        state.active_guest_units.discard(task.unit_name)
    except subprocess.TimeoutExpired:
        with state.bg_tasks_lock:
            if task.cancelled:
                task.status = "cancelled"
                task.finished_at = time.time()
                return
            task.status = "timeout"
            task.finished_at = time.time()
        feishu_io.send_reply(
            ctx.chat_id,
            task.reply_to_msg_id,
            f"⏱️ 后台子 Agent 任务 `#{task.task_id}` 执行超过 {state.BG_TASK_TIMEOUT_SECS // 60} 分钟已自动终止（任务：`{task.summary}`）。可拆小范围后重新派发。",
            title=f"后台任务超时 #{task.task_id}",
            template="orange",
        )
        _notify_subagent_turn_complete(
            ctx,
            task,
            backend.name,
            ok=False,
            reply_text="后台子 Agent 任务超时自动终止",
            dt=float(state.BG_TASK_TIMEOUT_SECS),
            is_timeout=True,
        )
        return
    except Exception as exc:
        state.log.exception("background subagent error task=%s", task.task_id)
        with state.bg_tasks_lock:
            if task.cancelled:
                task.status = "cancelled"
                task.finished_at = time.time()
                return
            task.status = "failed"
            task.finished_at = time.time()
        err_msg = (
            f"⚠️ 后台子 Agent 任务 `#{task.task_id}` 执行异常：`{exc}`"
            if ctx.is_owner_p2p
            else f"⚠️ 后台子 Agent 任务 `#{task.task_id}` 执行遇到异常，请稍后重试。"
        )
        feishu_io.send_reply(
            ctx.chat_id,
            task.reply_to_msg_id,
            err_msg,
            title=f"后台任务异常 #{task.task_id}",
            template="orange",
        )
        _notify_subagent_turn_complete(
            ctx,
            task,
            backend.name,
            ok=False,
            reply_text=f"后台子 Agent 执行异常: {exc}",
            dt=max(0.0, time.time() - (task.started_at or task.created_at)),
            is_timeout=False,
        )
        return

    with state.bg_tasks_lock:
        was_cancelled = task.cancelled
        task.proc = None
        task.finished_at = time.time()
        task.status = "cancelled" if was_cancelled else ("done" if ok else "failed")
        dt = task.finished_at - (task.started_at or task.created_at)
        _prune_bg_tasks()

    if was_cancelled:
        state.log.info("bg subagent cancelled task=%s", task.task_id)
        return

    # Guard against recursive [[SUBAGENT:...]] markers inside background output
    reply, _ = extract_subagent_tasks(reply)
    state.log.info("bg subagent finished task=%s ok=%s dt=%.1fs", task.task_id, ok, dt)
    _notify_subagent_turn_complete(
        ctx,
        task,
        backend.name,
        ok=ok,
        reply_text=reply,
        dt=dt,
        is_timeout=False,
    )

    guest_req_uid: int | None = None
    if not run_unsandboxed:
        try:
            guest_req_uid = state.get_guest_uid_gid()[0]
        except Exception:
            guest_req_uid = None

    handoff_footer = ""
    bus_msg_id = ""
    if ok and ctx.chat_type == "group":
        # 1. Sync `./shared/` and verified outbound deliverables to shared bus BEFORE enqueuing handoffs
        out_imgs: list[str] = []
        out_files: list[str] = []
        bus_clean_reply = reply
        if ctx.image_allowed_roots:
            bus_clean_reply, out_imgs = media.extract_images(
                bus_clean_reply,
                allowed_roots=ctx.image_allowed_roots,
                require_no_symlink=not run_unsandboxed,
                require_uid=guest_req_uid,
                base_dir=ctx.workspace_dir,
            )
        if ctx.file_allowed_roots:
            bus_clean_reply, out_files = media.extract_files(
                bus_clean_reply,
                allowed_roots=ctx.file_allowed_roots,
                require_no_symlink=not run_unsandboxed,
                require_uid=guest_req_uid,
                base_dir=ctx.workspace_dir,
            )
        if group_bus.is_enabled():
            group_bus.push_group_shared_files(
                ctx.chat_id,
                ctx.workspace_dir,
                extra_paths=out_imgs + out_files,
                chown_guest=not run_unsandboxed,
            )

        # 2. Support trailing [[HANDOFF:@bot:...]] from completed background subagent
        reply, handoffs = extract_handoff_requests(reply)
        bus_clean_reply, _ = extract_handoff_requests(bus_clean_reply)
        if handoffs and group_bus.is_enabled():
            raw_target_bot, h_prompt = handoffs[0]
            target_bot = group_bus.resolve_bot_handle(raw_target_bot)
            next_hop = int(task.handoff_hop or 0) + 1
            root_id = task.handoff_root_msg_id or task.reply_to_msg_id or f"bg_{task.task_id}"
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

        # 3. Record finished background subagent output into shared Group Bus timeline
        if group_bus.is_enabled():
            att_names = [Path(p).name for p in (out_files + out_imgs)]
            bus_text = bus_clean_reply.strip()
            if att_names:
                bus_text = f"{bus_text} [附: {', '.join(att_names[:4])}]".strip()
            if bus_text:
                bus_msg_id = f"bot_{group_bus.get_bot_handle()}_{int(time.time() * 1000)}_{task.task_id}"
                group_bus.record_message(
                    chat_id=ctx.chat_id,
                    msg_id=bus_msg_id,
                    sender_id=state.bot_open_id or group_bus.get_bot_handle(),
                    sender_name=state.bot_name or group_bus.get_bot_handle(),
                    content=bus_text,
                    sender_kind="bot",
                    bot_handle=group_bus.get_bot_handle(),
                    parent_id=task.reply_to_msg_id,
                )

    header_meta = f"> 任务 `#{task.task_id}` · 耗时 **{state.format_duration(dt)}** · 模型 `{task.model or '默认'}`"
    if ctx.chat_type == "group":
        header_meta += f" · 发起人 **{ctx.sender_label}**"
    body = f"{header_meta}\n\n{reply}"
    if handoff_footer:
        body = f"{body}\n\n---\n{handoff_footer}"

    sent_msg_id = feishu_io.send_reply(
        ctx.chat_id,
        task.reply_to_msg_id,
        body,
        title=f"✅ 后台子 Agent 完成 (#{task.task_id})" if ok else f"⚠️ 后台子 Agent 异常 (#{task.task_id})",
        template="green" if ok else "orange",
        image_allowed_roots=ctx.image_allowed_roots,
        file_allowed_roots=ctx.file_allowed_roots,
        strict_no_symlink=not run_unsandboxed,
        require_uid=guest_req_uid,
        base_dir=ctx.workspace_dir,
    )
    if ctx.chat_type == "group":
        if bus_msg_id and sent_msg_id:
            group_bus.update_message_id(ctx.chat_id, bus_msg_id, sent_msg_id)
        feishu_io.invalidate_chat_history_cache(ctx.chat_id)


def spawn_background_subagent(
    ctx: state.RequestContext,
    reply_to_msg_id: str,
    task_prompt: str,
    model_override: str | None = None,
    handoff_meta: dict[str, Any] | None = None,
) -> tuple[bool, str, str]:
    """Launch an async background subagent task for ctx. Returns `(ok, task_id, error_msg)`."""
    clean_prompt = (task_prompt or "").strip()
    if not clean_prompt:
        return False, "", "任务描述不能为空。"

    eff_model = model_override if model_override is not None else (models.get_session_model(ctx) or "")
    summary = re.sub(r"\s+", " ", clean_prompt)[:60]
    if len(clean_prompt) > 60:
        summary += "…"

    with state.bg_tasks_lock:
        active_for_session = [
            t
            for t in state.bg_tasks.values()
            if task_matches_context(t, ctx) and t.status in ("queued", "running")
        ]
        if len(active_for_session) >= state.BG_MAX_PER_SESSION:
            ids = ", ".join(f"`#{t.task_id}`" for t in active_for_session)
            return (
                False,
                "",
                f"当前已有 {len(active_for_session)} 个后台子 Agent 正在运行（{ids}，单会话上限 {state.BG_MAX_PER_SESSION} 个）。请等待完成或发 `/cancel <任务ID>` 中止后再派发。",
            )
        task_id = uuid.uuid4().hex[:6]
        task = state.BackgroundTask(
            task_id=task_id,
            session_key=ctx.session_key,
            chat_id=ctx.chat_id,
            chat_type=ctx.chat_type,
            sender_open_id=ctx.sender_open_id,
            sender_label=ctx.sender_label,
            reply_to_msg_id=reply_to_msg_id,
            is_owner_p2p=ctx.is_owner_p2p or ctx.unsandboxed,
            prompt=clean_prompt,
            summary=summary,
            model=eff_model,
            status="queued",
            created_at=time.time(),
            handoff_hop=int((handoff_meta or {}).get("hop_count") or 0),
            handoff_root_msg_id=str((handoff_meta or {}).get("root_msg_id") or ""),
        )
        state.bg_tasks[task_id] = task
        _prune_bg_tasks()

    t = threading.Thread(target=_run_background_subagent, args=(task, ctx), daemon=True)
    t.start()
    state.log.info(
        "bg subagent spawned task=%s key=%s model=%s",
        task_id,
        ctx.session_key[:24],
        eff_model or "default",
    )
    return True, task_id, ""


def cancel_background_subagent(ctx: state.RequestContext, raw_task_id: str) -> tuple[bool, str]:
    tid = (raw_task_id or "").strip().lstrip("#").lower()
    if not tid:
        return False, "用法：`/cancel <任务ID>`（先发 `/tasks` 查看运行中的任务 ID）。"
    with state.bg_tasks_lock:
        task = state.bg_tasks.get(tid)
        if not task:
            return False, f"未找到任务 `#{tid}`。"
        if not ctx.is_owner_p2p and not task_matches_context(task, ctx):
            return False, f"未找到任务 `#{tid}`。"
        if task.status not in ("queued", "running"):
            return False, f"任务 `#{tid}` 当前状态为 `{task.status}`，无需中止。"
        task.cancelled = True
        task.status = "cancelled"
        task.finished_at = time.time()
        unit = task.unit_name
        proc = task.proc
        is_owner = task.is_owner_p2p

    if unit:
        sandbox.stop_guest_unit(unit)
    if proc and proc.poll() is None:
        try:
            if is_owner:
                os.killpg(proc.pid, signal.SIGTERM)
            else:
                proc.terminate()
        except Exception:
            pass
    return True, f"已中止后台子 Agent 任务 `#{tid}`（{task.summary}）。"
