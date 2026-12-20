"""Abstract base class for pluggable CLI agent backends."""

from __future__ import annotations

from abc import ABC, abstractmethod
import json
import os
from pathlib import Path
import re
import subprocess
from typing import Any
import uuid

from .. import sandbox, state

INVALID_CONV_PHRASES = (
    "conversation not found",
    "invalid conversation",
    "no such conversation",
    "conversation does not exist",
    "unknown conversation",
)


class AgentBackend(ABC):
    """
    Base interface for any headless CLI agent backend (e.g. Antigravity `agy`,
    Codex CLI, DeepSeek `dsh`, Claude Code).

    Subclasses only need to define command construction, output parsing, and
    optional model/auth discovery — fail-closed Linux systemd-run sandboxing,
    concurrency semaphores, and orphan cleanup are inherited automatically.
    """

    name: str = "base"
    display_name: str = "Base Agent"
    default_models: tuple[tuple[str, str], ...] = ()
    inner_subagent_hint: str = (
        "若任务包含多个独立子模块或调研方向，优先利用当前引擎内置的子 Agent / 并发工具拆分执行，完成后统一汇总交付。"
    )

    @abstractmethod
    def build_owner_cmd(
        self,
        prompt: str,
        conv_id: str | None,
        model: str | None,
        timeout_secs: int,
    ) -> list[str]:
        """Build CLI argv for trusted Owner p2p execution."""

    @abstractmethod
    def build_guest_inner_cmd(
        self,
        prompt: str,
        conv_id: str | None,
        model: str | None,
        timeout_secs: int,
    ) -> list[str]:
        """Build the inner CLI argv executed inside the systemd-run guest sandbox."""

    @abstractmethod
    def parse_output(
        self,
        returncode: int,
        stdout: str,
        stderr: str,
        conv_id: str | None,
        is_owner_p2p: bool,
    ) -> tuple[bool, str, str | None]:
        """Parse CLI stdout/stderr into `(ok, reply_text, new_conversation_id)`."""

    def build_extra_env(self, model: str | None, is_owner_p2p: bool) -> dict[str, str]:
        """Optional per-invocation extra environment variables (e.g., per-model config overrides)."""
        return {}

    def build_owner_env(self, model: str | None = None) -> dict[str, str]:
        env = os.environ.copy()
        owner_home = str(Path.home())
        env.setdefault("HOME", owner_home)
        env["PATH"] = f"{owner_home}/.local/bin:{env.get('PATH', '')}"
        env["NO_PROXY"] = "*"
        env.update(self.build_extra_env(model=model, is_owner_p2p=True))
        return env

    def build_guest_cmd(
        self,
        prompt: str,
        conv_id: str | None,
        workspace_dir: Path,
        unit_name: str = "",
        model_override: str | None = None,
        timeout_secs: int | None = None,
    ) -> list[str]:
        """Wrap `build_guest_inner_cmd` in the fail-closed systemd-run sandbox."""
        eff_timeout = timeout_secs or state.AGY_TIMEOUT_SECS
        model = (
            model_override
            if model_override is not None
            else (state.cfg.get("guest_model") or state.cfg.get("model"))
        )
        eff_model = str(model) if model else None
        inner_cmd = self.build_guest_inner_cmd(
            prompt=prompt,
            conv_id=conv_id,
            model=eff_model,
            timeout_secs=eff_timeout,
        )
        return sandbox.build_systemd_sandbox_cmd(
            inner_cmd=inner_cmd,
            workspace_dir=workspace_dir,
            unit_name=unit_name,
            timeout_secs=eff_timeout,
            extra_env=self.build_extra_env(model=eff_model, is_owner_p2p=False),
        )

    def check_sandbox_ready(self) -> tuple[bool, str]:
        if not os.path.isfile(state.SYSTEMD_RUN_BIN):
            return False, f"missing systemd-run binary: {state.SYSTEMD_RUN_BIN}"
        return True, ""

    def list_models(self) -> list[tuple[str, str]]:
        """Optional live model catalog discovery. Empty list falls back to DEFAULT_MODEL_CATALOG."""
        return []

    def check_guest_auth(self) -> str:
        """Optional sandbox account authentication status string shown in `/status`."""
        return "未知"

    def is_invalid_conversation_error(self, reply: str) -> bool:
        low = (reply or "").lower()
        return any(k in low for k in INVALID_CONV_PHRASES)

    @staticmethod
    def _format_tool_progress(tool_name: str, tool_input: Any = None) -> str:
        tname = re.sub(r"\s+", " ", str(tool_name or "").strip())[:28]
        if not tname:
            return ""
        target = ""
        if isinstance(tool_input, dict):
            for key in ("filePath", "file_path", "path"):
                val = tool_input.get(key)
                if isinstance(val, str) and val.strip():
                    parts = [p for p in Path(val.strip()).parts if p not in ("/", "\\", ".")]
                    target = "/".join(parts[-2:]) if parts else val.strip()
                    break
            if not target:
                for key in ("command", "cmd", "pattern", "query", "url", "description"):
                    val = tool_input.get(key)
                    if isinstance(val, str) and val.strip():
                        first_line = val.strip().splitlines()[0]
                        first_line = re.sub(
                            r"\b[A-Z0-9_]*(?:KEY|TOKEN|SECRET|PASSWORD)[A-Z0-9_]*=\S+",
                            "[REDACTED]",
                            first_line,
                            flags=re.I,
                        )
                        target = re.sub(r"\s+", " ", first_line).strip()
                        break
        elif isinstance(tool_input, str) and tool_input.strip():
            target = re.sub(r"\s+", " ", tool_input.strip().splitlines()[0]).strip()
        if target:
            if len(target) > 42:
                target = target[:39] + "…"
            return f"工具 {tname} ({target})"
        return f"工具 {tname}"

    def parse_progress_line(self, line: str) -> str | None:
        """
        Optional real-time progress parser for streaming JSONL CLI stdout.
        Returns a short, sanitized progress phrase (or None if not a milestone line).
        """
        s = (line or "").strip()
        if not (s.startswith("{") and s.endswith("}")):
            return None
        try:
            ev = json.loads(s)
        except Exception:
            return None
        if not isinstance(ev, dict):
            return None
        ev_type = str(ev.get("type") or "").lower()
        if ev_type in ("tool_use", "tool_call", "function_call"):
            name = ev.get("name") or ev.get("tool") or ""
            inp = ev.get("input") or ev.get("arguments")
            return self._format_tool_progress(str(name), inp) or None
        if ev_type in ("item.started", "item.completed"):
            item = ev.get("item") if isinstance(ev.get("item"), dict) else {}
            itype = str(item.get("type") or "").lower()
            if itype in ("command_execution", "tool_call", "mcp_tool_call"):
                return self._format_tool_progress(
                    str(item.get("tool") or item.get("name") or "bash"),
                    item.get("command") or item.get("arguments") or item.get("input"),
                ) or None
            if itype in ("file_change", "edit", "write"):
                return self._format_tool_progress("edit", item.get("path") or item.get("file")) or None
        if ev_type == "assistant" and isinstance(ev.get("message"), dict):
            content = ev["message"].get("content")
            if isinstance(content, list):
                for blk in reversed(content):
                    if isinstance(blk, dict) and str(blk.get("type") or "").lower() == "tool_use":
                        return self._format_tool_progress(str(blk.get("name") or ""), blk.get("input")) or None
        if ev_type in ("text_delta", "delta"):
            return "整理回复中"
        return None

    @staticmethod
    def _restore_group_guest_ownership(workspace_dir: Path) -> None:
        """Best-effort keep shared group MEMORY.md, shared/, & media writable by GUEST_USER after an unsandboxed owner turn."""
        try:
            uid, gid = state.get_guest_uid_gid()
        except Exception:
            return
        targets = [
            workspace_dir / "MEMORY.md",
            workspace_dir / "shared",
            workspace_dir / "media",
            workspace_dir / "media" / "out",
        ]
        for t in targets:
            try:
                if t.exists() and not t.is_symlink():
                    os.chown(t, uid, gid)
            except Exception:
                pass
        for sub in (workspace_dir / "shared", workspace_dir / "media" / "out"):
            try:
                if not sub.is_dir() or sub.is_symlink():
                    continue
                stack = [(sub, 0)]
                while stack:
                    cur, depth = stack.pop()
                    for child in cur.iterdir():
                        if child.is_symlink():
                            continue
                        if child.is_file():
                            os.chown(child, uid, gid)
                        elif child.is_dir() and depth < 6 and child.name not in (".git", "node_modules", "__pycache__"):
                            os.chown(child, uid, gid)
                            stack.append((child, depth + 1))
            except Exception:
                pass

    def run_interactive(
        self,
        prompt: str,
        conv_id: str | None,
        ctx: state.RequestContext,
        model: str | None = None,
        timeout_secs: int | None = None,
    ) -> tuple[bool, str, str | None]:
        """Run one synchronous conversational turn for Owner (DM or opted-in unsandboxed group) or sandboxed Guest/Group."""
        eff_timeout = timeout_secs or state.AGY_TIMEOUT_SECS
        run_unsandboxed = ctx.is_owner_p2p or ctx.unsandboxed
        if run_unsandboxed:
            cmd = self.build_owner_cmd(prompt, conv_id, model, eff_timeout)
            env = self.build_owner_env(model=model)
            run_cwd = str(state.BASE_DIR if ctx.is_owner_p2p else ctx.workspace_dir)
            try:
                p = subprocess.run(
                    cmd,
                    cwd=run_cwd,
                    env=env,
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    text=True,
                    timeout=eff_timeout + 10,
                )
            except subprocess.TimeoutExpired:
                return (
                    False,
                    f"⏱️ 本轮执行超过 {eff_timeout // 60} 分钟暂未收尾（已保留当前会话上下文，不会重置）。可直接回复「继续」接着跑，或发 `/task <任务>` 转后台子 Agent（上限 {state.BG_TASK_TIMEOUT_SECS // 60} 分钟且不阻塞对话）。",
                    conv_id,
                )
            except Exception as exc:
                return False, f"调用 {self.name} 失败：{exc}", conv_id
            finally:
                if not ctx.is_owner_p2p and ctx.chat_type == "group":
                    self._restore_group_guest_ownership(ctx.workspace_dir)
            return self.parse_output(p.returncode, p.stdout, p.stderr, conv_id, is_owner_p2p=True)

        ready, reason = self.check_sandbox_ready()
        if not ready:
            state.log.error("Sandbox not ready (%s): %s", self.name, reason)
            return False, "⚠️ 沙箱运行环境未就绪，请联系管理员检查。", conv_id

        unit_name = f"feishu-agy-g-{uuid.uuid4().hex[:12]}"
        cmd = self.build_guest_cmd(
            prompt=prompt,
            conv_id=conv_id,
            workspace_dir=ctx.workspace_dir,
            unit_name=unit_name,
            model_override=model or "",
            timeout_secs=eff_timeout,
        )
        with state.guest_semaphore:
            with state.guest_units_lock:
                state.active_guest_units.add(unit_name)
            try:
                p = subprocess.run(
                    cmd,
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    text=True,
                    timeout=eff_timeout + 10,
                )
            except subprocess.TimeoutExpired:
                sandbox.stop_guest_unit(unit_name)
                return (
                    False,
                    f"⏱️ 本轮处理超过 {eff_timeout // 60} 分钟暂未完成（已保留当前会话上下文）。可直接回复「继续」接着跑，或发 `/task <任务>` 转后台子 Agent（上限 {state.BG_TASK_TIMEOUT_SECS // 60} 分钟且不阻塞对话）。",
                    conv_id,
                )
            except Exception as exc:
                sandbox.stop_guest_unit(unit_name)
                state.log.error("guest systemd-run failed (%s): %s", self.name, exc)
                return False, "⚠️ AI 助手服务调用失败，请稍后重试。", conv_id
            finally:
                with state.guest_units_lock:
                    state.active_guest_units.discard(unit_name)

        return self.parse_output(p.returncode, p.stdout, p.stderr, conv_id, is_owner_p2p=False)
