"""OpenAI Codex CLI (`codex`) backend implementation."""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess

from .. import sandbox, state
from .base import AgentBackend

_CODEX_INVALID_CONV_PHRASES = (
    "thread not found",
    "session not found",
    "unknown thread",
    "no such session",
    "invalid thread",
)


class CodexBackend(AgentBackend):
    """GravBox backend powered by the OpenAI Codex CLI (`codex exec`)."""

    name = "codex"
    display_name = "OpenAI Codex (codex)"
    default_models: tuple[tuple[str, str], ...] = (
        ("gpt-5.4", "GPT-5.4"),
        ("gpt-5-codex", "GPT-5 Codex"),
        ("o4-mini", "o4-mini"),
        ("o3", "o3"),
    )
    inner_subagent_hint: str = (
        "若任务包含多个独立子模块或调研方向，请先清晰规划子步骤并合理拆分执行（若当前环境支持内置子代理工具也可并行委派），完成后统一验证并汇总交付。"
    )

    def _build_exec_cmd(
        self,
        bin_path: str,
        prompt: str,
        conv_id: str | None,
        model: str | None,
        is_owner: bool,
    ) -> list[str]:
        with state.cfg_lock:
            sandbox_mode = str(state.cfg.get("codex_approval_flag") or "").strip()
        # Inside GravBox's outer systemd-run kernel sandbox (NoNewPrivileges + empty caps),
        # Codex's nested sandbox can hit EPERM, so default to bypassing nested sandbox while
        # Linux kernel namespaces enforce isolation.
        approval_flag = sandbox_mode or "--dangerously-bypass-approvals-and-sandbox"

        if conv_id:
            cmd = [
                bin_path,
                "exec",
                "resume",
                "--json",
                approval_flag,
                "--skip-git-repo-check",
            ]
            if model:
                cmd += ["--model", str(model)]
            cmd += [conv_id, prompt]
            return cmd

        cmd = [
            bin_path,
            "exec",
            "--json",
            approval_flag,
            "--skip-git-repo-check",
        ]
        if model:
            cmd += ["--model", str(model)]
        cmd += ["--", prompt]
        return cmd

    def build_owner_cmd(
        self,
        prompt: str,
        conv_id: str | None,
        model: str | None,
        timeout_secs: int,
    ) -> list[str]:
        bin_path = self._resolve_owner_bin(state.OWNER_CODEX_BIN, "codex")
        return self._build_exec_cmd(bin_path, prompt, conv_id, model, is_owner=True)

    def build_guest_inner_cmd(
        self,
        prompt: str,
        conv_id: str | None,
        model: str | None,
        timeout_secs: int,
    ) -> list[str]:
        bin_path = self._resolve_guest_bin(state.GUEST_CODEX_BIN, state.OWNER_CODEX_BIN, "codex")
        return self._build_exec_cmd(bin_path, prompt, conv_id, model, is_owner=False)

    def check_sandbox_ready(self) -> tuple[bool, str]:
        if state.is_local_sandbox_mode():
            bin_path = self._resolve_guest_bin(state.GUEST_CODEX_BIN, state.OWNER_CODEX_BIN, "codex")
            if not os.path.isfile(bin_path):
                return False, f"local guest_codex={bin_path}"
            return True, ""
        if not os.path.isfile(state.SYSTEMD_RUN_BIN) or not os.path.isfile(state.GUEST_CODEX_BIN):
            return (
                False,
                f"systemd-run={state.SYSTEMD_RUN_BIN} guest_codex={state.GUEST_CODEX_BIN}",
            )
        return True, ""

    def is_invalid_conversation_error(self, reply: str) -> bool:
        low = (reply or "").lower()
        return super().is_invalid_conversation_error(reply) or any(
            k in low for k in _CODEX_INVALID_CONV_PHRASES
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

        new_cid = conv_id
        messages: list[str] = []
        error_msg = ""
        saw_json = False

        for line in raw_out.splitlines():
            line = line.strip()
            if not (line.startswith("{") and line.endswith("}")):
                continue
            try:
                ev = json.loads(line)
            except Exception:
                continue
            if not isinstance(ev, dict):
                continue
            saw_json = True

            ev_type = str(ev.get("type") or "").lower()
            tid = ev.get("thread_id") or ev.get("session_id")
            if isinstance(tid, str) and tid.strip():
                new_cid = tid.strip()

            if ev_type == "item.completed":
                item = ev.get("item")
                if isinstance(item, dict) and str(item.get("type") or "").lower() == "agent_message":
                    txt = item.get("text")
                    if isinstance(txt, str) and txt.strip():
                        messages.append(txt.strip())
                    elif isinstance(item.get("content"), list):
                        parts = [
                            str(blk.get("text") or "").strip()
                            for blk in item["content"]
                            if isinstance(blk, dict) and str(blk.get("text") or "").strip()
                        ]
                        if parts:
                            messages.append("\n".join(parts))
            elif ev_type in ("error", "turn.failed"):
                err_obj = ev.get("error") or ev.get("message")
                if isinstance(err_obj, dict):
                    error_msg = str(err_obj.get("message") or json.dumps(err_obj, ensure_ascii=False))
                elif err_obj:
                    error_msg = str(err_obj)

        reply_text = "\n\n".join(messages).strip()

        if reply_text and not error_msg and returncode == 0:
            return True, reply_text, new_cid

        if reply_text and (error_msg or returncode != 0):
            shown_err = (error_msg or raw_err or f"rc={returncode}") if is_owner_p2p else "执行中断"
            return (
                False,
                f"{reply_text}\n\n---\n⚠️ 本轮未完全收尾（{shown_err}），**当前会话上下文已保留**，直接回复「继续」即可接着执行。",
                new_cid,
            )

        if error_msg:
            low_e = error_msg.lower()
            if any(k in low_e for k in ("401", "unauthorized", "invalid_api_key", "api key", "login", "not logged in")):
                state.log.error("codex auth error: %s", error_msg[:300])
                if not is_owner_p2p:
                    return False, "⚠️ AI 助手服务尚未完成 OpenAI Codex 账号授权，请联系管理员处理。", new_cid
                return False, f"Codex 授权异常：{error_msg}", new_cid
            if any(k in low_e for k in ("429", "rate limit", "quota", "insufficient_quota")):
                state.log.warning("codex rate/quota error: %s", error_msg[:300])
                if not is_owner_p2p:
                    return False, "⚠️ 当前模型触发限流或额度上限，请稍后重试或用 `/model` 切换模型。", new_cid
                return False, f"⚠️ Codex 触发限流/额度上限：{error_msg}", new_cid
            if not is_owner_p2p:
                if self.is_invalid_conversation_error(error_msg):
                    return False, f"Codex 返回异常：{error_msg}", new_cid
                state.log.error("guest codex error: %s", error_msg[:300])
                return False, "⚠️ 本轮处理遇到异常，请稍后重试或发送 `/new` 开启新对话。", new_cid
            return False, f"Codex 返回异常：{error_msg}", new_cid

        if returncode == 0 and raw_out and not saw_json:
            return True, raw_out, new_cid

        combined = (raw_err or raw_out or f"rc={returncode}")[:600]
        state.log.error(
            "codex failed owner=%s rc=%s stderr=%s stdout=%s",
            is_owner_p2p,
            returncode,
            raw_err[:300],
            raw_out[:300],
        )
        if not is_owner_p2p:
            return False, "⚠️ AI 助手调用失败，请稍后重试。", new_cid
        return False, f"Codex 调用失败：{combined}", new_cid

    def check_guest_auth(self) -> str:
        # Check either `codex login status` or presence of guest auth.json / guest env file
        try:
            if state.is_local_sandbox_mode():
                auth_file = os.path.join(str(Path.home()), ".codex", "auth.json")
                if os.path.isfile(auth_file):
                    return "已登录 (.codex/auth.json)"
                if (os.environ.get("OPENAI_API_KEY") or "").strip():
                    return "已配置 API Key"
                bin_path = self._resolve_guest_bin(state.GUEST_CODEX_BIN, state.OWNER_CODEX_BIN, "codex")
                if not os.path.isfile(bin_path):
                    return "未就绪"
                p = subprocess.run(
                    [bin_path, "login", "status"],
                    env=sandbox.build_local_sandbox_env(),
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    text=True,
                    timeout=10,
                )
                return "已登录" if p.returncode == 0 else "未登录"
            env_file = os.path.join(state.GUEST_HOME, ".gravbox_guest.env")
            auth_file = os.path.join(state.GUEST_HOME, ".codex", "auth.json")
            if os.path.isfile(auth_file):
                return "已登录 (.codex/auth.json)"
            if os.path.isfile(env_file):
                with open(env_file, encoding="utf-8", errors="ignore") as f:
                    if "OPENAI_API_KEY=" in f.read():
                        return "已配置 API Key"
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
                    state.GUEST_CODEX_BIN,
                    "login",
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
