"""DeepSeek Harness (`dsh`) CLI backend implementation."""

from __future__ import annotations

import json
import os
from pathlib import Path

from .. import state
from .base import AgentBackend

_DSH_INVALID_CONV_PHRASES = (
    "session not found",
    "unknown session",
    "invalid session",
    "no such session",
)


class DshBackend(AgentBackend):
    """GravBox backend powered by DeepSeek Harness (`dsh --profile headless`)."""

    name = "dsh"
    display_name = "DeepSeek Harness (dsh)"
    default_models: tuple[tuple[str, str], ...] = (
        ("deepseek-chat", "DeepSeek Chat"),
        ("deepseek-reasoner", "DeepSeek Reasoner"),
    )
    inner_subagent_hint: str = (
        "若任务包含多个独立子模块或调研方向，请先拆解清晰步骤并逐项验证落地（若当前环境支持内置子代理工具也可并发拆分），完成后统一汇总交付。"
    )

    def _build_headless_cmd(
        self,
        bin_path: str,
        prompt: str,
        conv_id: str | None,
        model: str | None,
    ) -> list[str]:
        with state.cfg_lock:
            profile = str(state.cfg.get("dsh_profile") or "headless").strip() or "headless"
            mode = str(state.cfg.get("dsh_mode") or "danger-full-access").strip() or "danger-full-access"
            extra_args = state.cfg.get("dsh_extra_args") or []

        cmd = [
            bin_path,
            "--profile",
            profile,
            "--json",
            "--mode",
            mode,
        ]
        if model:
            cmd += ["--model", str(model)]
        if conv_id:
            cmd += ["--session-id", conv_id]
        if isinstance(extra_args, list):
            cmd.extend(str(a) for a in extra_args if str(a).strip())
        cmd += ["--", prompt]
        return cmd

    def build_owner_cmd(
        self,
        prompt: str,
        conv_id: str | None,
        model: str | None,
        timeout_secs: int,
    ) -> list[str]:
        bin_path = self._resolve_owner_bin(state.OWNER_DSH_BIN, "dsh")
        return self._build_headless_cmd(bin_path, prompt, conv_id, model)

    def build_guest_inner_cmd(
        self,
        prompt: str,
        conv_id: str | None,
        model: str | None,
        timeout_secs: int,
    ) -> list[str]:
        bin_path = self._resolve_guest_bin(state.GUEST_DSH_BIN, state.OWNER_DSH_BIN, "dsh")
        return self._build_headless_cmd(bin_path, prompt, conv_id, model)

    def check_sandbox_ready(self) -> tuple[bool, str]:
        if state.is_local_sandbox_mode():
            bin_path = self._resolve_guest_bin(state.GUEST_DSH_BIN, state.OWNER_DSH_BIN, "dsh")
            if not os.path.isfile(bin_path):
                return False, f"local guest_dsh={bin_path}"
            return True, ""
        if not os.path.isfile(state.SYSTEMD_RUN_BIN) or not os.path.isfile(state.GUEST_DSH_BIN):
            return (
                False,
                f"systemd-run={state.SYSTEMD_RUN_BIN} guest_dsh={state.GUEST_DSH_BIN}",
            )
        return True, ""

    def is_invalid_conversation_error(self, reply: str) -> bool:
        low = (reply or "").lower()
        return super().is_invalid_conversation_error(reply) or any(
            k in low for k in _DSH_INVALID_CONV_PHRASES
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
        chunks: list[str] = []
        final_result = ""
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

            for key in ("session_id", "sessionID", "conversation_id"):
                val = ev.get(key)
                if isinstance(val, str) and val.strip():
                    new_cid = val.strip()
                    break

            ev_type = str(ev.get("type") or "").lower()
            if ev_type in ("error", "failed"):
                err_obj = ev.get("error") or ev.get("message")
                if isinstance(err_obj, dict):
                    error_msg = str(err_obj.get("message") or json.dumps(err_obj, ensure_ascii=False))
                elif err_obj:
                    error_msg = str(err_obj)
            elif ev_type in ("result", "final", "done", "assistant", "message"):
                for k in ("result", "response", "text", "content"):
                    v = ev.get(k)
                    if isinstance(v, str) and v.strip():
                        final_result = v.strip()
                        break
            elif ev_type in ("text", "text_delta", "delta"):
                delta = ev.get("delta") or ev.get("text") or ev.get("content")
                if isinstance(delta, str) and delta:
                    chunks.append(delta)
            else:
                # Single-object JSON format (e.g. {"response": "...", "session_id": "..."})
                if ev.get("error"):
                    err_obj = ev.get("error")
                    error_msg = (
                        str(err_obj.get("message") or json.dumps(err_obj, ensure_ascii=False))
                        if isinstance(err_obj, dict)
                        else str(err_obj)
                    )
                else:
                    for k in ("response", "result", "text"):
                        v = ev.get(k)
                        if isinstance(v, str) and v.strip():
                            final_result = v.strip()
                            break

        reply_text = (final_result or "".join(chunks)).strip()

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
            if any(k in low_e for k in ("401", "unauthorized", "api key", "invalid_api_key", "login", "auth")):
                state.log.error("dsh auth error: %s", error_msg[:300])
                if not is_owner_p2p:
                    return False, "⚠️ AI 助手服务尚未完成 DeepSeek Harness 账号/密钥授权，请联系管理员处理。", new_cid
                return False, f"DeepSeek Harness (dsh) 授权异常：{error_msg}", new_cid
            if any(k in low_e for k in ("429", "402", "insufficient", "balance", "rate limit", "quota")):
                state.log.warning("dsh quota/rate error: %s", error_msg[:300])
                if not is_owner_p2p:
                    return False, "⚠️ 当前模型触发限流或余额不足，请稍后重试或联系管理员处理。", new_cid
                return False, f"⚠️ DeepSeek Harness (dsh) 限流/余额异常：{error_msg}", new_cid
            if not is_owner_p2p:
                if self.is_invalid_conversation_error(error_msg):
                    return False, f"DeepSeek Harness 返回异常：{error_msg}", new_cid
                state.log.error("guest dsh error: %s", error_msg[:300])
                return False, "⚠️ 本轮处理遇到异常，请稍后重试或发送 `/new` 开启新对话。", new_cid
            return False, f"DeepSeek Harness (dsh) 返回异常：{error_msg}", new_cid

        if returncode == 0 and raw_out and not saw_json:
            return True, raw_out, new_cid

        combined = (raw_err or raw_out or f"rc={returncode}")[:600]
        state.log.error(
            "dsh failed owner=%s rc=%s stderr=%s stdout=%s",
            is_owner_p2p,
            returncode,
            raw_err[:300],
            raw_out[:300],
        )
        if not is_owner_p2p:
            return False, "⚠️ AI 助手调用失败，请稍后重试。", new_cid
        return False, f"DeepSeek Harness (dsh) 调用失败：{combined}", new_cid

    def check_guest_auth(self) -> str:
        try:
            if state.is_local_sandbox_mode():
                if (os.environ.get("DEEPSEEK_API_KEY") or "").strip():
                    return "已配置 API Key"
                home_dir = str(Path.home())
                for cand in (
                    os.path.join(home_dir, ".dsh"),
                    os.path.join(home_dir, ".config", "dsh"),
                ):
                    if os.path.isdir(cand) and os.listdir(cand):
                        return "已初始化配置"
                return "未配置密钥"
            env_file = os.path.join(state.GUEST_HOME, ".gravbox_guest.env")
            if os.path.isfile(env_file):
                with open(env_file, encoding="utf-8", errors="ignore") as f:
                    if "DEEPSEEK_API_KEY=" in f.read():
                        return "已配置 API Key"
            for cand in (
                os.path.join(state.GUEST_HOME, ".dsh"),
                os.path.join(state.GUEST_HOME, ".config", "dsh"),
            ):
                if os.path.isdir(cand) and os.listdir(cand):
                    return "已初始化配置"
            return "未配置密钥"
        except Exception:
            return "未知"
