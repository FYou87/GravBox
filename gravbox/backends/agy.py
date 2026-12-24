"""Google Antigravity CLI (`agy`) backend implementation."""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import subprocess

from .. import sandbox, state
from .base import AgentBackend


class AgyBackend(AgentBackend):
    """Default GravBox backend powered by the Google Antigravity CLI (`agy`)."""

    name = "agy"
    display_name = "Antigravity (agy)"
    default_models: tuple[tuple[str, str], ...] = state.DEFAULT_MODEL_CATALOG
    inner_subagent_hint: str = (
        "若任务包含多个独立子模块、多文件编码或调研方向，优先使用内置 `invoke_subagent` 并行/隔离拆分（轻量查阅/搜索可用 `flash`），完成后统一汇总交付。"
    )

    def build_owner_cmd(
        self,
        prompt: str,
        conv_id: str | None,
        model: str | None,
        timeout_secs: int,
    ) -> list[str]:
        bin_path = self._resolve_owner_bin(state.OWNER_AGY_BIN, "agy")
        cmd = [
            bin_path,
            "-p",
            prompt,
            "--output-format",
            "json",
            "--dangerously-skip-permissions",
            "--print-timeout",
            f"{timeout_secs}s",
        ]
        if model:
            cmd += ["--model", str(model)]
        if conv_id:
            cmd += ["--conversation", conv_id]
        return cmd

    def build_guest_inner_cmd(
        self,
        prompt: str,
        conv_id: str | None,
        model: str | None,
        timeout_secs: int,
    ) -> list[str]:
        bin_path = self._resolve_guest_bin(state.GUEST_AGY_BIN, state.OWNER_AGY_BIN, "agy")
        cmd = [
            bin_path,
            "-p",
            prompt,
            "--output-format",
            "json",
            "--dangerously-skip-permissions",
            "--disable-slash-commands",
            "--print-timeout",
            f"{timeout_secs}s",
        ]
        if model:
            cmd += ["--model", str(model)]
        if conv_id:
            cmd += ["--conversation", conv_id]
        return cmd

    def check_sandbox_ready(self) -> tuple[bool, str]:
        if state.is_local_sandbox_mode():
            bin_path = self._resolve_guest_bin(state.GUEST_AGY_BIN, state.OWNER_AGY_BIN, "agy")
            if not os.path.isfile(bin_path):
                return False, f"local guest_agy={bin_path}"
            return True, ""
        if not os.path.isfile(state.SYSTEMD_RUN_BIN) or not os.path.isfile(state.GUEST_AGY_BIN):
            return (
                False,
                f"systemd-run={state.SYSTEMD_RUN_BIN} guest_agy={state.GUEST_AGY_BIN}",
            )
        return True, ""

    def parse_output(
        self,
        returncode: int,
        stdout: str,
        stderr: str,
        conv_id: str | None,
        is_owner_p2p: bool,
    ) -> tuple[bool, str, str | None]:
        stdout = (stdout or "").strip()
        stderr = (stderr or "").strip()
        parsed = None
        for line in reversed(stdout.splitlines()):
            line = line.strip()
            if line.startswith("{") and line.endswith("}"):
                try:
                    parsed = json.loads(line)
                    break
                except Exception:
                    continue

        if parsed:
            new_cid = parsed.get("conversation_id") or conv_id
            status = str(parsed.get("status", "")).upper()
            partial_resp = str(parsed.get("response", "") or "").strip()
            if status == "SUCCESS" or (partial_resp and not parsed.get("error")):
                return True, partial_resp, new_cid
            err_msg = str(parsed.get("error") or stderr or stdout or f"status={status}")
            if partial_resp:
                shown_err = err_msg if is_owner_p2p else "执行中断"
                return (
                    False,
                    f"{partial_resp}\n\n---\n⚠️ 本轮未完全收尾（{shown_err}），**当前会话上下文已保留**，直接回复「继续」即可接着执行。",
                    new_cid,
                )
            if not is_owner_p2p:
                low_e = err_msg.lower()
                if any(k in low_e for k in ("not logged in", "unauthenticated", "login", "oauth", "credential")):
                    state.log.error("guest agy auth error: %s", err_msg[:300])
                    return False, "⚠️ AI 助手服务尚未完成账号授权，请联系管理员处理。", new_cid
                if self.is_invalid_conversation_error(err_msg):
                    return False, f"Antigravity 返回异常：{err_msg}", new_cid
                state.log.error("guest agy error: %s", err_msg[:300])
                return False, "⚠️ 本轮处理遇到异常，请稍后重试或发送 `/new` 开启新对话。", new_cid
            return False, f"Antigravity 返回异常：{err_msg}", new_cid

        if returncode == 0 and stdout:
            return True, stdout, conv_id

        combined = (stderr or stdout or f"rc={returncode}")[:600]
        state.log.error(
            "agy failed owner=%s rc=%s stderr=%s stdout=%s",
            is_owner_p2p,
            returncode,
            stderr[:300],
            stdout[:300],
        )
        if not is_owner_p2p:
            low_c = combined.lower()
            if any(k in low_c for k in ("not logged in", "unauthenticated", "login", "oauth", "credential")):
                return False, "⚠️ AI 助手服务尚未完成账号授权，请联系管理员处理。", conv_id
            return False, "⚠️ AI 助手调用失败，请稍后重试。", conv_id
        return False, f"Antigravity 调用失败：{combined}", conv_id

    def list_models(self) -> list[tuple[str, str]]:
        parsed: list[tuple[str, str]] = []
        raw_bin = state.OWNER_AGY_BIN if os.path.isfile(state.OWNER_AGY_BIN) else state.GUEST_AGY_BIN
        bin_path = state.resolve_cli_bin(raw_bin, "agy")
        if not os.path.isfile(bin_path):
            return parsed
        try:
            env = os.environ.copy()
            env.setdefault("HOME", str(Path.home()))
            env["NO_PROXY"] = "*"
            p = subprocess.run(
                [bin_path, "models"],
                env=env,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=12,
            )
            if p.returncode == 0 and p.stdout:
                for line in p.stdout.splitlines():
                    line = line.strip()
                    if not line or "\t" not in line:
                        continue
                    mid, label = line.split("\t", 1)
                    mid = mid.strip()
                    label = label.strip()
                    if re.fullmatch(r"[A-Za-z0-9._\-]{2,80}", mid):
                        parsed.append((mid, label or mid))
        except Exception as exc:
            state.log.debug("AgyBackend.list_models fallback: %s", exc)
        return parsed

    def check_guest_auth(self) -> str:
        try:
            if state.is_local_sandbox_mode():
                bin_path = self._resolve_guest_bin(state.GUEST_AGY_BIN, state.OWNER_AGY_BIN, "agy")
                if not os.path.isfile(bin_path):
                    return "未就绪"
                p = subprocess.run(
                    [bin_path, "login", "--status"],
                    env=sandbox.build_local_sandbox_env(),
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    text=True,
                    timeout=10,
                )
                return "已登录" if p.returncode == 0 else "未登录"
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
                    f"Environment=USER={state.GUEST_USER}",
                    "-p",
                    "ProtectSystem=strict",
                    "-p",
                    f"ReadWritePaths={state.GUEST_HOME}",
                    "--",
                    state.GUEST_AGY_BIN,
                    "login",
                    "--status",
                ],
                capture_output=True,
                text=True,
                timeout=10,
            )
            return "已登录" if p.returncode == 0 else "未登录"
        except Exception:
            return "未知"
