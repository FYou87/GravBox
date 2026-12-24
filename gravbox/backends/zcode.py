"""Z.ai / Zhipu ZCode CLI (`zcode`) backend implementation."""

from __future__ import annotations

import copy
import json
import os
from pathlib import Path
import re

from .. import state
from .base import AgentBackend

_ZCODE_INVALID_CONV_PHRASES = (
    "session not found",
    "unknown session",
    "invalid session",
    "no such session",
    "could not find session",
)
_SAFE_MODEL_RE = re.compile(r"[^A-Za-z0-9._\-]")


class ZCodeBackend(AgentBackend):
    """GravBox backend powered by the Z.ai / Zhipu ZCode CLI (`zcode --prompt ... --json`)."""

    name = "zcode"
    display_name = "ZCode (zcode)"
    default_models: tuple[tuple[str, str], ...] = (
        ("glm-5.4", "GLM-5.4"),
        ("glm-5.3", "GLM-5.3"),
        ("glm-5.3-flash", "GLM-5.3 Flash"),
        ("glm-5-turbo", "GLM-5 Turbo"),
        ("glm-4.7", "GLM-4.7"),
        ("glm-4.5-air", "GLM-4.5 Air"),
    )
    inner_subagent_hint: str = (
        "若任务包含多个独立子模块、多文件编码或调研方向，优先使用 ZCode 内置子代理/规划拆解能力并行推进，完成后统一验证并汇总交付。"
    )

    def _prepare_model_override_file(self, home_dir: Path, model: str, chown_guest: bool) -> str | None:
        """
        ZCode CLI v0.18+ selects models via `~/.zcode/v2/provider_config.json` and supports
        per-invocation override via `ZCODE_PERSONAL_PROVIDER_CONFIG_FILE`. Generate a safe
        0600 per-model config file so concurrent sessions never race on the shared config.
        """
        base_cfg = home_dir / ".zcode" / "v2" / "provider_config.json"
        if not base_cfg.is_file():
            return None
        try:
            raw = json.loads(base_cfg.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                return None
            cfg_body = raw.get("config")
            if not isinstance(cfg_body, dict):
                return None
            sel = cfg_body.get("defaultModelSelection")
            if isinstance(sel, dict) and str(sel.get("modelId") or "").strip() == model:
                return None

            cloned = copy.deepcopy(raw)
            c_body = cloned["config"]
            c_sel = c_body.setdefault("defaultModelSelection", {})
            c_sel["modelId"] = model
            if not c_sel.get("providerId"):
                rules = (c_body.get("providerConfigRules") or {}).get("providerRules") or []
                if rules and isinstance(rules[0], dict) and rules[0].get("providerId"):
                    c_sel["providerId"] = rules[0]["providerId"]

            # Ensure model is present in personalModelIds of the target provider
            target_pid = c_sel.get("providerId")
            for rule in (c_body.get("providerConfigRules") or {}).get("providerRules") or []:
                if isinstance(rule, dict) and (not target_pid or rule.get("providerId") == target_pid):
                    p_ids = (rule.get("config") or {}).get("personalModelIds")
                    if isinstance(p_ids, list) and model not in p_ids:
                        p_ids.append(model)
                    break

            safe_m = _SAFE_MODEL_RE.sub("_", model)[:48] or "custom"
            out_path = base_cfg.parent / f"provider_config.model_{safe_m}.json"
            tmp = out_path.with_suffix(".tmp")
            tmp.write_text(json.dumps(cloned, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            os.chmod(tmp, 0o600)
            if chown_guest:
                state.safe_chown_guest(tmp)
            os.replace(tmp, out_path)
            os.chmod(out_path, 0o600)
            if chown_guest:
                state.safe_chown_guest(out_path)
            return str(out_path)
        except Exception as exc:
            state.log.warning("ZCode model override file failed (%s): %s", model, exc)
            return None

    def build_extra_env(self, model: str | None, is_owner_p2p: bool) -> dict[str, str]:
        use_host_home = is_owner_p2p or (state.is_local_sandbox_mode() and not os.path.isdir(state.GUEST_HOME))
        home_dir = Path.home() if use_host_home else Path(state.GUEST_HOME)
        env: dict[str, str] = {"ZCODE_DATA_BASE_DIR": str(home_dir)}
        if model:
            override = self._prepare_model_override_file(home_dir, str(model).strip(), chown_guest=not use_host_home)
            if override:
                env["ZCODE_PERSONAL_PROVIDER_CONFIG_FILE"] = override
        return env

    def _build_prompt_cmd(
        self,
        bin_path: str,
        prompt: str,
        conv_id: str | None,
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
            "--disallowed-tools",
            "AskUserQuestion",
            "EnterPlanMode",
            "ExitPlanMode",
            "--json",
            "--no-color",
        ]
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
        bin_path = self._resolve_owner_bin(state.OWNER_ZCODE_BIN, "zcode")
        return self._build_prompt_cmd(bin_path, prompt, conv_id)

    def build_guest_inner_cmd(
        self,
        prompt: str,
        conv_id: str | None,
        model: str | None,
        timeout_secs: int,
    ) -> list[str]:
        bin_path = self._resolve_guest_bin(state.GUEST_ZCODE_BIN, state.OWNER_ZCODE_BIN, "zcode")
        return self._build_prompt_cmd(bin_path, prompt, conv_id)

    def check_sandbox_ready(self) -> tuple[bool, str]:
        if state.is_local_sandbox_mode():
            bin_path = self._resolve_guest_bin(state.GUEST_ZCODE_BIN, state.OWNER_ZCODE_BIN, "zcode")
            if not os.path.isfile(bin_path):
                return False, f"local guest_zcode={bin_path}"
            return True, ""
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

        # ZCode may print diagnostic lines before a pretty-printed multi-line JSON object
        # (e.g. "ZCode Built-in skipped (not-due)\n{\n  \"sessionId\": ...\n}").
        # Decode all top-level JSON objects cleanly via JSONDecoder.raw_decode.
        parsed_objs: list[dict] = []
        dec = json.JSONDecoder()
        pos = 0
        n = len(raw_out)
        while pos < n:
            idx = raw_out.find("{", pos)
            if idx < 0:
                break
            try:
                obj, end = dec.raw_decode(raw_out, idx)
                if isinstance(obj, dict):
                    parsed_objs.append(obj)
                pos = max(end, idx + 1)
            except Exception:
                pos = idx + 1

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
        """Read configured personalModelIds from ~/.zcode/v2/provider_config.json (fast, offline)."""
        parsed: list[tuple[str, str]] = []
        seen: set[str] = set()
        for home_cand in (Path.home(), Path(state.GUEST_HOME)):
            cfg_p = home_cand / ".zcode" / "v2" / "provider_config.json"
            if not cfg_p.is_file():
                continue
            try:
                data = json.loads(cfg_p.read_text(encoding="utf-8"))
                rules = ((data.get("config") or {}).get("providerConfigRules") or {}).get("providerRules") or []
                for rule in rules:
                    if not isinstance(rule, dict):
                        continue
                    pname = str(rule.get("providerName") or rule.get("providerId") or "").strip()
                    mids = (rule.get("config") or {}).get("personalModelIds") or []
                    for mid in mids:
                        m = str(mid).strip()
                        if m and m not in seen:
                            seen.add(m)
                            label = f"{m} ({pname})" if pname else m
                            parsed.append((m, label))
                if parsed:
                    break
            except Exception as exc:
                state.log.debug("ZCodeBackend.list_models read failed: %s", exc)
        return parsed

    def check_guest_auth(self) -> str:
        try:
            if state.is_local_sandbox_mode():
                if any((os.environ.get(k) or "").strip() for k in ("ZCODE_API_KEY", "ZAI_API_KEY", "ZHIPU_API_KEY")):
                    return "已配置 API Key"
                home_dir = str(Path.home())
                cred_candidates = (
                    os.path.join(home_dir, ".zcode", "v2", "provider_config.json"),
                    os.path.join(home_dir, ".zcode", "v2", "credentials.json"),
                    os.path.join(home_dir, ".zcode", "credentials.json"),
                )
                if any(os.path.isfile(p) for p in cred_candidates):
                    return "已配置 (.zcode)"
                return "未登录"
            env_file = os.path.join(state.GUEST_HOME, ".gravbox_guest.env")
            if os.path.isfile(env_file):
                with open(env_file, encoding="utf-8", errors="ignore") as f:
                    body = f.read()
                if any(k in body for k in ("ZCODE_API_KEY=", "ZAI_API_KEY=", "ZHIPU_API_KEY=")):
                    return "已配置 API Key"
            cred_candidates = (
                os.path.join(state.GUEST_HOME, ".zcode", "v2", "provider_config.json"),
                os.path.join(state.GUEST_HOME, ".zcode", "v2", "credentials.json"),
                os.path.join(state.GUEST_HOME, ".zcode", "credentials.json"),
            )
            if any(os.path.isfile(p) for p in cred_candidates):
                return "已配置 (.zcode)"
            return "未登录"
        except Exception:
            return "未知"
