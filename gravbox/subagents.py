"""Asynchronous background subagent orchestration (`/task`, `/bg`, `[[SUBAGENT:...]]`)."""

from __future__ import annotations

import io
import os
from pathlib import Path
import re
import signal
import subprocess
import threading
import time
from typing import Any
import uuid

from . import backends, feishu_io, media, memory_bridge, models, sandbox, state
from .group_bus import (
    extract_handoff_requests,
    group_bus,
    is_placeholder_directive_body,
    iter_balanced_directives,
)
from .plugins import plugin_manager

_DEFAULT_AUTO_SUBAGENT_BACKENDS = ("opencode", "zcode")
_AUTO_SUBAGENT_SKIP_SCAN_DIRS = frozenset({
    ".git",
    "node_modules",
    "__pycache__",
    ".venv",
    "venv",
    "target",
    ".next",
    ".cache",
    ".pytest_cache",
    ".tools",
    "inbox",
})
_TRIGGER_LABELS = {
    "manual": "手动 /task",
    "model": "模型派发",
    "auto_explicit": "口语转后台",
    "auto_handoff": "重接棒自动后台",
    "auto_heavy": "重任务自动后台",
    "auto_retry_timeout": "超时续跑后台",
}

_FOREGROUND_ONLY_RE = re.compile(
    r"(?:不要|别|不用|勿)(?:走|用|转|放|开)?后台|前台(?:直接)?(?:跑|做|回复|执行)|直接(?:在这里)?回复我?"
)
_PROGRESS_QUERY_RE = re.compile(
    r"(?:后台|子\s*agent|子代理|任务).{0,14}(?:进度|到哪|哪一步|状态|干啥|干到哪|做完|完了|好了|怎么样|情况|结果)"
    r"|(?:进度|到哪|干到哪).{0,8}(?:后台|子\s*agent|子代理|任务)",
    re.I,
)
_EXPLICIT_BG_RE = re.compile(
    r"(?:(?:放|转|丢|扔|切)到?后台.{0,6}(?:跑|做|写|执行|处理|生成|搞|建|改|查|把|重构|编译|测试|渲染|分析|整理)"
    r"|开个?(?:后台)?子\s*(?:agent|代理).{0,6}(?:跑|做|写|执行|处理|生成|搞|建|改|查|把|重构|编译|测试|渲染|分析|整理)"
    r"|异步(?:帮我|去)?(?:执行|处理|跑|做|写|生成))",
    re.I,
)
_RETRY_CONTINUE_RE = re.compile(
    r"^(?:继续|接着|接着做|接着来|接着跑|继续做|继续跑|继续完成|重试|再试一次|再跑一次|continue|resume|retry)\b",
    re.I,
)
_HEAVY_ACTION_RE = re.compile(
    r"开发|编写|实现|搭建|构建|重构|重写|制作|生成|创建|设计并实现|全面审查|深度审查|全量|批量|渲染|打包|编译|部署|压测|跑完|测试并修复|修复所有|"
    r"\b(?:build|implement|refactor|rewrite|generate|render|compile|scaffold|audit)\b",
    re.I,
)
_HEAVY_SCOPE_RE = re.compile(
    r"完整(?:的)?(?:项目|系统|网页|页面|应用|前端|后端|工具|看板|报告|文档|方案|脚本|代码|流程|演示|游戏)|"
    r"多文件|多页面|全栈|脚手架|架构|多模块|交互式|可视化|仪表盘|仪表板|看板|压缩包|截图验收|无头浏览器|"
    r"单元测试|集成测试|端到端|代码审查|./media/out|./shared/|media/out|"
    r"\b(?:three\.?js|react|vue|next\.?js|html5?|pptx?|pdf|zip|headless|chrome|playwright|code\s*review|e2e|unit\s*tests?)\b",
    re.I,
)
_HEAVY_DELIVERY_RE = re.compile(
    r"并(?:测试|验证|验收|截图|运行|编译|打包|交付|发群|发我|发给我|交棒|输出|保存)|"
    r"完成后.{0,18}(?:发|交棒|handoff|保存|输出|汇报)|"
    r"(?:保存到|放到|写入).{0,24}(?:media/out|shared|目录|文件)|"
    r"\[\[handoff|全部测试|打包发|生成截图|截图验证",
    re.I,
)
_LIGHT_QUESTION_RE = re.compile(
    r"^(?:请问|问一下|问下|查一下|查下|看看|帮我看看|解释一下|解释下|介绍一下|总结一下|翻译一下|啥意思|什么意思|为什么|怎么看|怎么样|有没有|能不能|是不是|评价一下|聊聊|说说|吐槽|对比一下|区别是什么)"
)
_FOLLOWUP_TWEAK_RE = re.compile(
    r"^(?:把刚才|把上面|把那个|刚才那个|上面那个|改一下|改下|微调一下|换个|换一下|加一行|删掉|再问一下|顺便问|顺便看看)"
)


def _scope_key_for_context(ctx: state.RequestContext) -> str:
    return f"group:{ctx.chat_id}" if ctx.chat_type == "group" else ctx.session_key


def get_auto_subagent_config() -> dict[str, Any]:
    with state.cfg_lock:
        raw = state.cfg.get("auto_subagent")
        raw_d = dict(raw) if isinstance(raw, dict) else {}
    raw_backends = raw_d.get("backends")
    if isinstance(raw_backends, (list, tuple, set)):
        bset = tuple(str(x).strip().lower() for x in raw_backends if str(x).strip())
    else:
        bset = _DEFAULT_AUTO_SUBAGENT_BACKENDS
    return {
        "enabled": bool(raw_d.get("enabled", True)),
        "backends": bset,
        "offload_heavy_handoffs": bool(raw_d.get("offload_heavy_handoffs", True)),
        "offload_heavy_direct": bool(raw_d.get("offload_heavy_direct", True)),
        "offload_after_timeout": bool(raw_d.get("offload_after_timeout", True)),
        "timeout_retry_window_secs": max(60, min(int(raw_d.get("timeout_retry_window_secs", 900)), 3600)),
        "recent_completed_window_secs": max(120, min(int(raw_d.get("recent_completed_window_secs", 1200)), 7200)),
    }


def scan_recent_workspace_files(
    workspace_dir: Path | str,
    since_ts: float,
    max_items: int = 8,
) -> list[str]:
    """Bounded fast scan of regular files created/modified in `workspace_dir` since `since_ts`."""
    if not workspace_dir:
        return []
    root = Path(workspace_dir)
    if not root.is_dir() or root.is_symlink():
        return []
    found: list[tuple[float, str]] = []
    stack: list[tuple[Path, Path, int]] = [(root, Path(), 0)]
    visited = 0
    max_entries = 450
    cutoff = max(0.0, since_ts - 1.0)
    while stack and visited < max_entries:
        cur, rel, depth = stack.pop()
        try:
            entries = list(cur.iterdir())
        except Exception:
            continue
        for entry in entries:
            visited += 1
            if visited > max_entries:
                break
            name = entry.name
            if not name or name.startswith(".") or entry.is_symlink():
                continue
            if entry.is_dir():
                if depth < 5 and name.lower() not in _AUTO_SUBAGENT_SKIP_SCAN_DIRS:
                    stack.append((entry, rel / name, depth + 1))
                continue
            if not entry.is_file():
                continue
            try:
                st = entry.stat()
                if st.st_mtime >= cutoff and st.st_size > 0:
                    found.append((st.st_mtime, (rel / name).as_posix()))
            except Exception:
                continue
    found.sort(key=lambda x: x[0], reverse=True)
    return [p for _, p in found[:max_items]]


def refresh_task_touched_files(task: state.BackgroundTask, *, force: bool = False) -> list[str]:
    """Refresh `task.touched_files` (throttled to at most once every 3s unless forced)."""
    now = time.time()
    with state.bg_tasks_lock:
        ws = task.workspace_dir
        since_ts = task.started_at or task.created_at
        if not force and (now - task.last_file_scan_at) < 3.0:
            return list(task.touched_files)
    if not ws:
        return []
    files = scan_recent_workspace_files(ws, since_ts, max_items=8)
    with state.bg_tasks_lock:
        task.touched_files = files
        task.last_file_scan_at = now
        if files and not task.last_activity_at:
            task.last_activity_at = now
    return files


def record_foreground_timeout(
    ctx: state.RequestContext,
    user_text: str,
    backend_name: str,
    handoff_meta: dict[str, Any] | None = None,
) -> None:
    skey = _scope_key_for_context(ctx)
    now = time.time()
    recent_files = scan_recent_workspace_files(ctx.workspace_dir, now - state.AGY_TIMEOUT_SECS - 30, max_items=8)
    with state.bg_tasks_lock:
        state.recent_fg_timeouts[skey] = {
            "ts": now,
            "prompt": (user_text or "").strip()[:2500],
            "backend": (backend_name or "").strip().lower(),
            "touched_files": recent_files,
            "handoff_meta": dict(handoff_meta) if isinstance(handoff_meta, dict) else None,
        }
        stale = [k for k, v in state.recent_fg_timeouts.items() if (now - float(v.get("ts") or 0)) > 3600]
        for k in stale:
            state.recent_fg_timeouts.pop(k, None)


def clear_foreground_timeout(ctx: state.RequestContext) -> None:
    skey = _scope_key_for_context(ctx)
    with state.bg_tasks_lock:
        state.recent_fg_timeouts.pop(skey, None)


def get_recent_foreground_timeout(
    ctx: state.RequestContext,
    window_secs: int | None = None,
) -> dict[str, Any] | None:
    cfg = get_auto_subagent_config()
    eff_win = window_secs if window_secs is not None else cfg["timeout_retry_window_secs"]
    skey = _scope_key_for_context(ctx)
    now = time.time()
    with state.bg_tasks_lock:
        rec = state.recent_fg_timeouts.get(skey)
        if not rec:
            return None
        if (now - float(rec.get("ts") or 0)) > eff_win:
            state.recent_fg_timeouts.pop(skey, None)
            return None
        return dict(rec)


def _score_heavy_task(raw: str) -> int:
    score = 0
    if _HEAVY_ACTION_RE.search(raw):
        score += 1
    if _HEAVY_SCOPE_RE.search(raw):
        score += 2
    if _HEAVY_DELIVERY_RE.search(raw):
        score += 1
    if len(raw) >= 160:
        score += 1
    if raw.count("\n") >= 3 or (re.search(r"(?:^|\n)\s*1[\.、)]", raw) and re.search(r"(?:^|\n)\s*2[\.、)]", raw)):
        score += 1
    return score


def should_auto_offload(
    ctx: state.RequestContext,
    user_text: str,
    backend_name: str,
    *,
    handoff_meta: dict[str, Any] | None = None,
    is_banter: bool = False,
    smart_passive: bool = False,
) -> tuple[bool, str, str]:
    """
    High-precision classifier deciding whether a turn should auto-offload to an isolated
    background subagent (`BG_TASK_TIMEOUT_SECS`) instead of blocking the foreground session lock.

    Returns `(should_offload, reason, extra_context_note)`.
    """
    cfg = get_auto_subagent_config()
    if not cfg["enabled"]:
        return False, "", ""
    if is_banter or smart_passive:
        return False, "", ""
    raw = (user_text or "").strip()
    if not raw:
        return False, "", ""
    if _FOREGROUND_ONLY_RE.search(raw):
        return False, "", ""
    if _PROGRESS_QUERY_RE.search(raw) and not _EXPLICIT_BG_RE.search(raw):
        return False, "", ""

    with state.bg_tasks_lock:
        active_cnt = sum(
            1
            for t in state.bg_tasks.values()
            if task_matches_context(t, ctx) and t.status in ("queued", "running")
        )
    if active_cnt >= state.BG_MAX_PER_SESSION:
        return False, "", ""

    # 1. Explicit natural-language background delegation ("放后台帮我写...", "开个子agent去跑...")
    if not handoff_meta and len(raw) >= 12 and _EXPLICIT_BG_RE.search(raw):
        return True, "auto_explicit", ""

    bname = (backend_name or "").strip().lower()
    if bname not in cfg["backends"]:
        return False, "", ""

    # 2. Post-timeout continuation retry ("继续" / "重试" after a recent foreground timeout)
    if cfg["offload_after_timeout"] and not handoff_meta:
        rec = get_recent_foreground_timeout(ctx, window_secs=cfg["timeout_retry_window_secs"])
        if rec:
            prev_prompt = str(rec.get("prompt") or "").strip()
            is_continue_cmd = bool(_RETRY_CONTINUE_RE.match(raw)) and len(raw) <= 120
            is_similar_resend = (
                bool(prev_prompt)
                and len(raw) >= 24
                and (raw[:20] == prev_prompt[:20] or prev_prompt[:24] in raw)
            )
            if is_continue_cmd or is_similar_resend:
                parts = []
                if prev_prompt:
                    parts.append(f"【刚在前台超时的原任务】\n{prev_prompt}")
                touched = rec.get("touched_files") or scan_recent_workspace_files(
                    ctx.workspace_dir, float(rec.get("ts") or time.time()) - state.AGY_TIMEOUT_SECS - 30, max_items=8
                )
                if touched:
                    parts.append(
                        "【工作区已存在/近期改过的文件（请先检查已有进度接着完成，勿从零重做）】\n- "
                        + "\n- ".join(touched)
                    )
                if is_continue_cmd:
                    parts.append(f"【用户续跑指令】\n{raw}")
                return True, "auto_retry_timeout", "\n\n".join(parts)

    score = _score_heavy_task(raw)
    has_delivery = bool(_HEAVY_DELIVERY_RE.search(raw))
    is_light_q = bool(_LIGHT_QUESTION_RE.match(raw)) and not has_delivery

    # 3. Heavy group bus task handoff
    if handoff_meta:
        if not cfg["offload_heavy_handoffs"]:
            return False, "", ""
        eff_score = score - (2 if is_light_q else 0)
        if len(raw) >= 24 and eff_score >= 2:
            return True, "auto_handoff", ""
        return False, "", ""

    # 4. Direct unmistakably heavy engineering/build/deliverable request
    if not cfg["offload_heavy_direct"]:
        return False, "", ""
    if len(raw) < 28:
        return False, "", ""
    if is_light_q:
        return False, "", ""
    if _FOLLOWUP_TWEAK_RE.match(raw) and score < 4:
        return False, "", ""
    if score >= 3 and _HEAVY_ACTION_RE.search(raw) and (_HEAVY_SCOPE_RE.search(raw) or has_delivery):
        return True, "auto_heavy", ""
    return False, "", ""


def format_foreground_context_block(ctx: state.RequestContext) -> str:
    """
    Build a concise live status block of running & recently completed background subagents
    for `ctx` to inject into foreground turns. Returns `''` when no relevant tasks exist
    so idle chats pay zero extra tokens.
    """
    cfg = get_auto_subagent_config()
    recent_win = cfg["recent_completed_window_secs"]
    now = time.time()
    with state.bg_tasks_lock:
        matched = [t for t in state.bg_tasks.values() if task_matches_context(t, ctx)]
    if not matched:
        return ""

    active = [t for t in matched if t.status in ("queued", "running")]
    recent_done = [
        t
        for t in matched
        if t.status not in ("queued", "running") and (now - (t.finished_at or t.created_at)) <= recent_win
    ]
    if not active and not recent_done:
        return ""

    active.sort(key=lambda t: t.created_at)
    recent_done.sort(key=lambda t: t.finished_at or t.created_at, reverse=True)

    lines = ["[本会话后台子 Agent 实时状态（宿主机同步，仅作知情参考）]"]
    for t in active[:4]:
        touched = refresh_task_touched_files(t, force=False) if t.status == "running" else []
        with state.bg_tasks_lock:
            st_lbl = "排队中" if t.status == "queued" else "运行中"
            elapsed = state.format_duration(now - (t.started_at or t.created_at))
            cur_act = t.current_action
            steps = t.steps_count
            trig = _TRIGGER_LABELS.get(t.trigger_source, t.trigger_source)
            model_lbl = t.model or "默认"
            summary = t.summary
        lines.append(f"- {st_lbl} `#{t.task_id}`（已耗时 {elapsed} | {trig} | 模型 `{model_lbl}` | 任务：{summary}）")
        if cur_act:
            step_s = f"（已执行 {steps} 步）" if steps > 0 else ""
            lines.append(f"  · 最新进展：{cur_act}{step_s}")
        if touched:
            lines.append(f"  · 近期写入/修改文件：{', '.join(touched[:6])}")

    icon_map = {"done": "✅完成", "failed": "❌失败", "timeout": "⏱️超时", "cancelled": "🛑已中止"}
    for t in recent_done[:3]:
        with state.bg_tasks_lock:
            age_secs = max(0, int(now - (t.finished_at or t.created_at)))
            age_txt = f"{age_secs}秒前" if age_secs < 60 else f"{age_secs // 60}分钟前"
            dur_txt = state.format_duration((t.finished_at or now) - (t.started_at or t.created_at))
            st_icon = icon_map.get(t.status, t.status)
            summary = t.summary
            delivered = list(t.delivered_files)
            res_sum = t.result_summary
        lines.append(f"- 刚结束 `#{t.task_id}`（{age_txt} | {st_icon} | 耗时 {dur_txt} | 任务：{summary}）")
        if delivered:
            lines.append(f"  · 已交付/产出文件：{', '.join(delivered[:6])}")
        if res_sum:
            lines.append(f"  · 结果摘要：{res_sum[:220]}")

    lines.append(
        "（提示：若用户询问后台进度，请直接基于上方真实状态如实回复；切勿在前台重复执行正在运行的同任务或重复派发相同后台任务；若子 Agent 刚完成交付，可直接衔接其已产出文件继续协助。）"
    )
    out = "\n".join(lines)
    if len(out) > 1500:
        out = out[:1460].rstrip() + "\n…（更多请发 `/tasks` 查看）"
    return out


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

    if not task.workspace_dir:
        task.workspace_dir = str(ctx.workspace_dir)
    if not task.backend_name:
        task.backend_name = backend.name

    def _record_progress(prog: str | None) -> None:
        if not prog:
            return
        now_ts = time.time()
        with state.bg_tasks_lock:
            shown = prog
            if prog == "思考与规划中":
                last_tool = next((a for a in reversed(task.recent_actions) if a.startswith("工具 ")), "")
                if last_tool:
                    shown = f"思考下一步（上一步：{last_tool}）"
            task.current_action = shown
            task.last_activity_at = now_ts
            task.steps_count += 1
            if not task.recent_actions or task.recent_actions[-1] != prog:
                task.recent_actions.append(prog)
                if len(task.recent_actions) > 8:
                    task.recent_actions = task.recent_actions[-8:]

    def _exec_proc(cmd: list[str], cwd: str | None, env: dict | None, use_pg: bool) -> tuple[int, str, str]:
        proc = subprocess.Popen(
            cmd,
            cwd=cwd,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
            start_new_session=use_pg,
        )
        with state.bg_tasks_lock:
            task.proc = proc
            if task.cancelled:
                if task.unit_name:
                    sandbox.stop_guest_unit(task.unit_name)
                try:
                    if use_pg:
                        sandbox.terminate_process_group(proc, force=False)
                    else:
                        proc.terminate()
                except Exception:
                    pass

        # Use streaming line-by-line capture on real Popen pipes for live progress telemetry;
        # fall back seamlessly to communicate() for simplified test mocks.
        if isinstance(getattr(proc, "stdout", None), io.IOBase) and isinstance(getattr(proc, "stderr", None), io.IOBase):
            out_chunks: list[str] = []
            err_chunks: list[str] = []
            max_out_chars = 32 * 1024 * 1024
            max_err_chars = 2 * 1024 * 1024

            def _read_stdout() -> None:
                total = 0
                try:
                    assert proc.stdout is not None
                    for line in proc.stdout:
                        if total < max_out_chars:
                            out_chunks.append(line)
                            total += len(line)
                        try:
                            _record_progress(backend.parse_progress_line(line))
                        except Exception:
                            pass
                except Exception:
                    pass
                finally:
                    try:
                        if proc.stdout:
                            proc.stdout.close()
                    except Exception:
                        pass

            def _read_stderr() -> None:
                total = 0
                try:
                    assert proc.stderr is not None
                    for line in proc.stderr:
                        if total < max_err_chars:
                            err_chunks.append(line)
                            total += len(line)
                except Exception:
                    pass
                finally:
                    try:
                        if proc.stderr:
                            proc.stderr.close()
                    except Exception:
                        pass

            t_out = threading.Thread(target=_read_stdout, daemon=True)
            t_err = threading.Thread(target=_read_stderr, daemon=True)
            t_out.start()
            t_err.start()
            try:
                rc = proc.wait(timeout=state.BG_TASK_TIMEOUT_SECS + 10)
                t_out.join(timeout=5)
                t_err.join(timeout=5)
                return rc, "".join(out_chunks), "".join(err_chunks)
            except subprocess.TimeoutExpired:
                if task.unit_name:
                    sandbox.stop_guest_unit(task.unit_name)
                try:
                    if use_pg:
                        sandbox.terminate_process_group(proc, force=False)
                    else:
                        proc.terminate()
                except Exception:
                    pass
                try:
                    proc.wait(timeout=5)
                except Exception:
                    try:
                        if use_pg:
                            sandbox.terminate_process_group(proc, force=True)
                        else:
                            proc.kill()
                    except Exception:
                        pass
                t_out.join(timeout=2)
                t_err.join(timeout=2)
                raise

        try:
            out, err = proc.communicate(timeout=state.BG_TASK_TIMEOUT_SECS + 10)
            for line in (out or "").splitlines():
                try:
                    _record_progress(backend.parse_progress_line(line))
                except Exception:
                    pass
            return proc.returncode, out or "", err or ""
        except subprocess.TimeoutExpired:
            if task.unit_name:
                sandbox.stop_guest_unit(task.unit_name)
            try:
                if use_pg:
                    sandbox.terminate_process_group(proc, force=False)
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
        group_bus.pull_group_shared_files(
            ctx.chat_id,
            ctx.workspace_dir,
            chown_guest=(not run_unsandboxed) and (not state.is_local_sandbox_mode()),
        )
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
                if state.is_unified_brain_enabled():
                    backend._restore_unified_brain_guest_ownership(backend.name)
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

            use_local = state.is_local_sandbox_mode()
            with state.guest_bg_semaphore:
                with state.bg_tasks_lock:
                    if task.cancelled:
                        task.status = "cancelled"
                        task.finished_at = time.time()
                        return
                    task.status = "running"
                    task.started_at = time.time()
                    task.unit_name = "" if use_local else f"feishu-agy-bg-{task.task_id}"
                if task.unit_name:
                    with state.guest_units_lock:
                        state.active_guest_units.add(task.unit_name)
                try:
                    if use_local:
                        cfg_m = state.cfg.get("guest_model") or state.cfg.get("model")
                        local_model = eff_model or (str(cfg_m) if cfg_m else None)
                        cmd = backend.build_guest_inner_cmd(
                            prompt=sub_prompt,
                            conv_id=None,
                            model=local_model,
                            timeout_secs=state.BG_TASK_TIMEOUT_SECS,
                        )
                        env = sandbox.build_local_sandbox_env(
                            extra_env=backend.build_extra_env(model=local_model, is_owner_p2p=False),
                        )
                        rc, out, err = _exec_proc(cmd, str(ctx.workspace_dir), env, use_pg=True)
                    else:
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
                    if task.unit_name:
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
            task.result_summary = f"执行超过 {state.BG_TASK_TIMEOUT_SECS // 60} 分钟已自动终止"
        refresh_task_touched_files(task, force=True)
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
            task.result_summary = f"执行异常: {str(exc)[:180]}"
        refresh_task_touched_files(task, force=True)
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
    out_imgs: list[str] = []
    out_files: list[str] = []
    clean_for_summary = reply
    if ok:
        if ctx.image_allowed_roots:
            clean_for_summary, out_imgs = media.extract_images(
                clean_for_summary,
                allowed_roots=ctx.image_allowed_roots,
                require_no_symlink=not run_unsandboxed,
                require_uid=guest_req_uid,
                base_dir=ctx.workspace_dir,
            )
        if ctx.file_allowed_roots:
            clean_for_summary, out_files = media.extract_files(
                clean_for_summary,
                allowed_roots=ctx.file_allowed_roots,
                require_no_symlink=not run_unsandboxed,
                require_uid=guest_req_uid,
                base_dir=ctx.workspace_dir,
            )

    if ok and ctx.chat_type == "group":
        # 1. Sync `./shared/` and verified outbound deliverables to shared bus BEFORE enqueuing handoffs
        bus_clean_reply = clean_for_summary
        if group_bus.is_enabled():
            group_bus.push_group_shared_files(
                ctx.chat_id,
                ctx.workspace_dir,
                extra_paths=out_imgs + out_files,
                chown_guest=(not run_unsandboxed) and (not state.is_local_sandbox_mode()),
            )

        # 2. Support trailing [[HANDOFF:@bot:...]] from completed background subagent
        reply, handoffs = extract_handoff_requests(reply)
        bus_clean_reply, _ = extract_handoff_requests(bus_clean_reply)
        clean_for_summary = bus_clean_reply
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

    final_touched = refresh_task_touched_files(task, force=True)
    delivered_names = [Path(p).name for p in (out_files + out_imgs)]
    if not delivered_names and final_touched:
        delivered_names = final_touched[:6]
    compact_summary = re.sub(r"\s+", " ", (clean_for_summary or reply or "").strip())[:260]
    with state.bg_tasks_lock:
        task.delivered_files = delivered_names[:8]
        task.result_summary = compact_summary
    if ok and ctx.chat_type == "p2p" and compact_summary:
        memory_bridge.record_dm_exchange(ctx, task.summary, compact_summary)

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
    trigger_source: str = "manual",
    summary_override: str = "",
) -> tuple[bool, str, str]:
    """Launch an async background subagent task for ctx. Returns `(ok, task_id, error_msg)`."""
    clean_prompt = (task_prompt or "").strip()
    if not clean_prompt:
        return False, "", "任务描述不能为空。"

    eff_model = model_override if model_override is not None else (models.get_session_model(ctx) or "")
    sum_src = (summary_override or clean_prompt).strip()
    summary = re.sub(r"\s+", " ", sum_src)[:90]
    if len(sum_src) > 90:
        summary += "…"

    bname = ""
    try:
        bname = backends.get_backend_for_context(ctx).name
    except Exception:
        bname = ""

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
            workspace_dir=str(ctx.workspace_dir),
            backend_name=bname,
            trigger_source=trigger_source or "manual",
        )
        state.bg_tasks[task_id] = task
        _prune_bg_tasks()

    t = threading.Thread(target=_run_background_subagent, args=(task, ctx), daemon=True)
    t.start()
    state.log.info(
        "bg subagent spawned task=%s key=%s model=%s trigger=%s",
        task_id,
        ctx.session_key[:24],
        eff_model or "default",
        trigger_source or "manual",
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
            if is_owner or not unit:
                sandbox.terminate_process_group(proc, force=False)
            else:
                proc.terminate()
        except Exception:
            pass
    return True, f"已中止后台子 Agent 任务 `#{tid}`（{task.summary}）。"
