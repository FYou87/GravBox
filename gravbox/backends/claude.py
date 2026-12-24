"""Anthropic Claude Code CLI (`claude`) backend implementation."""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess

from .. import sandbox, state
from .base import AgentBackend

_CLAUDE_INVALID_CONV_PHRASES = (
    "no conversation found",
    "session not found",
    "invalid session",
    "could not find session",
)


class ClaudeBackend(AgentBackend):
    """GravBox backend powered by the Anthropic Claude Code CLI (`claude -p`)."""

    name = "claude"
    display_name = "Claude Code (claude)"
    default_models: tuple[tuple[str, str], ...] = (
        ("sonnet", "Claude Sonnet (alias)"),
        ("opus", "Claude Opus (alias)"),
        ("haiku", "Claude Haiku (alias)"),
        ("claude-sonnet-4-5", "Claude Sonnet 4.5"),
        ("claude-opus-4-5", "Claude Opus 4.5"),
    )
    inner_subagent_hint: str = (
        "若任务包含多个独立子模块、多文件编码或调研方向，优先使用 Claude Code 内置 `Agent` / `Task` 子代理工具并行拆分执行，完成后统一汇总交付。"
    )

    def _build_print_cmd(
        self,
        bin_path: str,
        prompt: str,
        conv_id: str | None,
        model: str | None,
    ) -> list[str]:
        cmd = [
            bin_path,
            "-p",
            prompt,
            "--output-format",
            "json",
            "--dangerously-skip-permissions",
        ]
        if model:
            cmd += ["--model", str(model)]
        if conv_id:
            cmd += ["--resume", conv_id]
        return cmd

    def build_owner_env(self, model: str | None = None) -> dict[str, str]:
        env = super().build_owner_env(model=model)
        # Avoid nested-session guard if daemon inherited CLAUDECODE from a shell
        env.pop("CLAUDECODE", None)
        return env

    def build_owner_cmd(
        self,
        prompt: str,
        conv_id: str | None,
        model: str | None,
        timeout_secs: int,
    ) -> list[str]:
        bin_path = self._resolve_owner_bin(state.OWNER_CLAUDE_BIN, "claude")
        return self._build_print_cmd(bin_path, prompt, conv_id, model)

    def build_guest_inner_cmd(
        self,
        prompt: str,
        conv_id: str | None,
        model: str | None,
        timeout_secs: int,
    ) -> list[str]:
        bin_path = self._resolve_guest_bin(state.GUEST_CLAUDE_BIN, state.OWNER_CLAUDE_BIN, "claude")
        return self._build_print_cmd(bin_path, prompt, conv_id, model)

    def check_sandbox_ready(self) -> tuple[bool, str]:
        if state.is_local_sandbox_mode():
            bin_path = self._resolve_guest_bin(state.GUEST_CLAUDE_BIN, state.OWNER_CLAUDE_BIN, "claude")
            if not os.path.isfile(bin_path):
                return False, f"local guest_claude={bin_path}"
            return True, ""
        if not os.path.isfile(state.SYSTEMD_RUN_BIN) or not os.path.isfile(state.GUEST_CLAUDE_BIN):
            return (
                False,
                f"systemd-run={state.SYSTEMD_RUN_BIN} guest_claude={state.GUEST_CLAUDE_BIN}",
            )
        return True, ""

    def is_invalid_conversation_error(self, reply: str) -> bool:
        low = (reply or "").lower()
        return super().is_invalid_conversation_error(reply) or any(
            k in low for k in _CLAUDE_INVALID_CONV_PHRASES
        )

    def parse_output(
        self,
        returncode: int,
        stdout: str,
        stderr: str,
        conv_id: str | None,
        is_owner_p2p: bool,
    ) -> tuple[bool, str, str | None]:
        raw_out = (stdout or "").strip()
        raw_err = (stderr or "").strip()

        parsed = None
        if raw_out.startswith("{") and raw_out.endswith("}"):
            try:
                parsed = json.loads(raw_out)
            except Exception:
                parsed = None
        if parsed is None:
            for line in reversed(raw_out.splitlines()):
                line = line.strip()
                if line.startswith("{") and line.endswith("}"):
                    try:
                        obj = json.loads(line)
                        if isinstance(obj, dict):
                            parsed = obj
                            break
                    except Exception:
                        continue

        if isinstance(parsed, dict):
            new_cid = str(parsed.get("session_id") or "").strip() or conv_id
            is_error = bool(parsed.get("is_error"))
            result_txt = str(parsed.get("result") or "").strip()
            if not is_error and result_txt and returncode == 0:
                return True, result_txt, new_cid
            if not is_error and returncode == 0 and str(parsed.get("subtype") or "").lower() == "success":
                return True, result_txt or "（任务已完成，无文本输出）", new_cid

            err_msg = str(parsed.get("error") or result_txt or raw_err or f"rc={returncode}")
            low_e = err_msg.lower()
            if any(k in low_e for k in ("401", "invalid api key", "authentication", "not logged in", "oauth", "login")):
                state.log.error("claude auth error: %s", err_msg[:300])
                if not is_owner_p2p:
                    return False, "⚠️ AI 助手服务尚未完成 Claude Code 账号授权，请联系管理员处理。", new_cid
                return False, f"Claude Code 授权异常：{err_msg}", new_cid
            if any(k in low_e for k in ("429", "rate limit", "overloaded", "quota", "credit")):
                state.log.warning("claude rate/quota error: %s", err_msg[:300])
                if not is_owner_p2p:
                    return False, "⚠️ 当前模型触发限流或额度上限，请稍后重试或用 `/model` 切换模型。", new_cid
                return False, f"⚠️ Claude Code 限流/额度异常：{err_msg}", new_cid
            if not is_owner_p2p:
                if self.is_invalid_conversation_error(err_msg):
                    return False, f"Claude Code 返回异常：{err_msg}", new_cid
                state.log.error("guest claude error: %s", err_msg[:300])
                return False, "⚠️ 本轮处理遇到异常，请稍后重试或发送 `/new` 开启新对话。", new_cid
            return False, f"Claude Code 返回异常：{err_msg}", new_cid

        if returncode == 0 and raw_out:
            return True, raw_out, conv_id

        combined = (raw_err or raw_out or f"rc={returncode}")[:600]
        state.log.error(
            "claude failed owner=%s rc=%s stderr=%s stdout=%s",
            is_owner_p2p,
            returncode,
            raw_err[:300],
            raw_out[:300],
        )
        if not is_owner_p2p:
            return False, "⚠️ AI 助手调用失败，请稍后重试。", conv_id
        return False, f"Claude Code 调用失败：{combined}", conv_id

    def check_guest_auth(self) -> str:
        try:
            if state.is_local_sandbox_mode():
                if (os.environ.get("ANTHROPIC_API_KEY") or "").strip():
                    return "已配置 API Key"
                home_dir = str(Path.home())
                cred_candidates = (
                    os.path.join(home_dir, ".claude", ".credentials.json"),
                    os.path.join(home_dir, ".claude.json"),
                )
                if any(os.path.isfile(p) for p in cred_candidates):
                    return "已登录 (.claude)"
                bin_path = self._resolve_guest_bin(state.GUEST_CLAUDE_BIN, state.OWNER_CLAUDE_BIN, "claude")
                if not os.path.isfile(bin_path):
                    return "未就绪"
                p = subprocess.run(
                    [bin_path, "auth", "status"],
                    env=sandbox.build_local_sandbox_env(),
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    text=True,
                    timeout=10,
                )
                return "已登录" if p.returncode == 0 else "未登录"
            env_file = os.path.join(state.GUEST_HOME, ".gravbox_guest.env")
            if os.path.isfile(env_file):
                with open(env_file, encoding="utf-8", errors="ignore") as f:
                    if "ANTHROPIC_API_KEY=" in f.read():
                        return "已配置 API Key"
            cred_candidates = (
                os.path.join(state.GUEST_HOME, ".claude", ".credentials.json"),
                os.path.join(state.GUEST_HOME, ".claude.json"),
            )
            if any(os.path.isfile(p) for p in cred_candidates):
                return "已登录 (.claude)"
            p = subprocess.run(
                [
                    state.SYSTEMD_RUN_BIN,
                    "--pipe",
                    "--wait",
                    "--collect",
                    "--quiet",
                    "-p",
                    f"User={state.GUEST_USER}",
                    "-p",
                    f"Group={state.GUEST_GROUP}",
                    "-p",
                    f"Environment=HOME={state.GUEST_HOME}",
                    "-p",
                    "ProtectSystem=strict",
                    "-p",
                    f"ReadWritePaths={state.GUEST_HOME}",
                    "--",
                    state.GUEST_CLAUDE_BIN,
                    "auth",
                    "status",
                ],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=10,
            )
            return "已登录" if p.returncode == 0 else "未登录"
        except Exception:
            return "未知"
