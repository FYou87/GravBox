"""Z.ai / Zhipu ZCode CLI (`zcode`) backend implementation."""

from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path

from .. import state
from .base import AgentBackend

_ZCODE_INVALID_CONV_PHRASES = (
    "session not found",
    "unknown session",
    "invalid session",
    "no such session",
    "could not find session",
)
_MODEL_ID_RE = re.compile(r"^[A-Za-z0-9._\-/:]{2,80}$")


class ZCodeBackend(AgentBackend):
    """GravBox backend powered by the Z.ai / Zhipu ZCode CLI (`zcode --prompt ... --json`)."""

    name = "zcode"
    display_name = "ZCode (zcode)"
    default_models: tuple[tuple[str, str], ...] = (
        ("glm-5.4", "GLM-5.4"),
        ("glm-5.3", "GLM-5.3"),
        ("glm-4.7", "GLM-4.7"),
    )
    inner_subagent_hint: str = (
        "若任务包含多个独立子模块、多文件编码或调研方向，优先使用 ZCode 内置子代理/规划拆解能力并行推进，完成后统一验证并汇总交付。"
    )

    def _build_prompt_cmd(
        self,
        bin_path: str,
        prompt: str,
        conv_id: str | None,
        model: str | None,
    ) -> list[str]:
        with state.cfg_lock:
            mode = str(state.cfg.get("zcode_mode") or "yolo").strip() or "yolo"
            extra_args = state.cfg.get("zcode_extra_args") or []

        cmd = [
            bin_path,
            "--prompt",
            prompt,
            "--mode",
            mode,
            "--json",
        ]
        if model:
            cmd += ["--model", str(model)]
        if conv_id:
            cmd += ["--resume", conv_id]
        if isinstance(extra_args, list):
            cmd.extend(str(a) for a in extra_args if str(a).strip())
        return cmd

    def build_owner_cmd(
        self,
        prompt: str,
        conv_id: str | None,
        model: str | None,
        timeout_secs: int,
    ) -> list[str]:
        return self._build_prompt_cmd(state.OWNER_ZCODE_BIN, prompt, conv_id, model)

    def build_guest_inner_cmd(
        self,
        prompt: str,
        conv_id: str | None,
        model: str | None,
        timeout_secs: int,
    ) -> list[str]:
        return self._build_prompt_cmd(state.GUEST_ZCODE_BIN, prompt, conv_id, model)

    def check_sandbox_ready(self) -> tuple[bool, str]:
        if not os.path.isfile(state.SYSTEMD_RUN_BIN) or not os.path.isfile(state.GUEST_ZCODE_BIN):
            return (
                False,
                f"systemd-run={state.SYSTEMD_RUN_BIN} guest_zcode={state.GUEST_ZCODE_BIN}",
            )
        return True, ""

    def is_invalid_conversation_error(self, reply: str) -> bool:
        low = (reply or "").lower()
        return super().is_invalid_conversation_error(reply) or any(
            k in low for k in _ZCODE_INVALID_CONV_PHRASES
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
        final_response = ""
        error_msg = ""
        saw_json = False

        # Try full JSON envelope first (standard `zcode --prompt ... --json` output)
        parsed_objs: list[dict] = []
        if raw_out.startswith("{") and raw_out.endswith("}"):
            try:
                obj = json.loads(raw_out)
                if isinstance(obj, dict):
                    parsed_objs.append(obj)
            except Exception:
                pass

        # Fallback: NDJSON streaming lines
        if not parsed_objs:
            for line in raw_out.splitlines():
                line = line.strip()
                if not (line.startswith("{") and line.endswith("}")):
                    continue
                try:
                    obj = json.loads(line)
                    if isinstance(obj, dict):
                        parsed_objs.append(obj)
                except Exception:
                    continue

        for ev in parsed_objs:
            saw_json = True
            for key in ("sessionId", "session_id", "conversation_id"):
                val = ev.get(key)
                if isinstance(val, str) and val.strip():
                    new_cid = val.strip()
                    break

            if ev.get("error"):
                err_obj = ev.get("error")
                if isinstance(err_obj, dict):
                    error_msg = str(err_obj.get("message") or json.dumps(err_obj, ensure_ascii=False))
                else:
                    error_msg = str(err_obj)
                continue

            ev_type = str(ev.get("type") or "").lower()
            if ev_type in ("text_delta", "delta"):
                delta = ev.get("delta") or ev.get("text") or ev.get("content")
                if isinstance(delta, str) and delta:
                    chunks.append(delta)
            else:
                for k in ("response", "result", "text", "content"):
                    v = ev.get(k)
                    if isinstance(v, str) and v.strip():
                        final_response = v.strip()
                        break

        reply_text = (final_response or "".join(chunks)).strip()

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
            if any(k in low_e for k in ("401", "unauthorized", "api key", "invalid_api_key", "login", "auth", "credential")):
                state.log.error("zcode auth error: %s", error_msg[:300])
                if not is_owner_p2p:
                    return False, "⚠️ AI 助手服务尚未完成 ZCode 账号授权，请联系管理员处理。", new_cid
                return False, f"ZCode 授权异常：{error_msg}", new_cid
            if any(k in low_e for k in ("429", "402", "rate limit", "quota", "insufficient", "balance")):
                state.log.warning("zcode rate/quota error: %s", error_msg[:300])
                if not is_owner_p2p:
                    return False, "⚠️ 当前模型触发限流或额度上限，请稍后重试或用 `/model` 切换模型。", new_cid
                return False, f"⚠️ ZCode 限流/额度异常：{error_msg}", new_cid
            if not is_owner_p2p:
                if self.is_invalid_conversation_error(error_msg):
                    return False, f"ZCode 返回异常：{error_msg}", new_cid
                state.log.error("guest zcode error: %s", error_msg[:300])
                return False, "⚠️ 本轮处理遇到异常，请稍后重试或发送 `/new` 开启新对话。", new_cid
            return False, f"ZCode 返回异常：{error_msg}", new_cid

        if returncode == 0 and raw_out and not saw_json:
            return True, raw_out, new_cid

        combined = (raw_err or raw_out or f"rc={returncode}")[:600]
        state.log.error(
            "zcode failed owner=%s rc=%s stderr=%s stdout=%s",
            is_owner_p2p,
            returncode,
            raw_err[:300],
            raw_out[:300],
        )
        if not is_owner_p2p:
            return False, "⚠️ AI 助手调用失败，请稍后重试。", new_cid
        return False, f"ZCode 调用失败：{combined}", new_cid

    def list_models(self) -> list[tuple[str, str]]:
        parsed: list[tuple[str, str]] = []
        bin_path = (
            state.OWNER_ZCODE_BIN
            if os.path.isfile(state.OWNER_ZCODE_BIN)
            else state.GUEST_ZCODE_BIN
        )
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
                    if not line:
                        continue
                    if "\t" in line:
                        mid, label = line.split("\t", 1)
                        mid, label = mid.strip(), label.strip()
                    else:
                        mid = line.split()[0].strip()
                        label = mid
                    if _MODEL_ID_RE.fullmatch(mid):
                        parsed.append((mid, label or mid))
        except Exception as exc:
            state.log.debug("ZCodeBackend.list_models fallback: %s", exc)
        return parsed

    def check_guest_auth(self) -> str:
        try:
            env_file = os.path.join(state.GUEST_HOME, ".gravbox_guest.env")
            if os.path.isfile(env_file):
                with open(env_file, encoding="utf-8", errors="ignore") as f:
                    body = f.read()
                if any(k in body for k in ("ZCODE_API_KEY=", "ZAI_API_KEY=", "ZHIPU_API_KEY=")):
                    return "已配置 API Key"
            cred_candidates = (
                os.path.join(state.GUEST_HOME, ".zcode", "v2", "credentials.json"),
                os.path.join(state.GUEST_HOME, ".zcode", "v2", "provider_config.json"),
                os.path.join(state.GUEST_HOME, ".zcode", "credentials.json"),
            )
            if any(os.path.isfile(p) for p in cred_candidates):
                return "已登录 (.zcode)"
            return "未登录"
        except Exception:
            return "未知"
