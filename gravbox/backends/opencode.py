"""OpenCode CLI (`opencode`) backend implementation."""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess

from .. import sandbox, state
from .base import AgentBackend

_MODEL_ID_RE = re.compile(r"^[A-Za-z0-9._\-]+/[A-Za-z0-9._\-:#@]{1,100}$")


class OpenCodeBackend(AgentBackend):
    """GravBox backend powered by the OpenCode CLI (`opencode` v2+)."""

    name = "opencode"
    display_name = "OpenCode (opencode)"
    default_models: tuple[tuple[str, str], ...] = (
        ("opencode/deepseek-v4.1-flash-free", "deepseek-v4.1-flash-free"),
        ("opencode/big-pickle", "big-pickle"),
        ("opencode/mimo-v2.6-flash-free", "mimo-v2.6-flash-free"),
    )
    inner_subagent_hint: str = (
        "若任务包含多个独立子模块、多文件编码或调研方向，优先使用 OpenCode 内置 `task` 子 Agent 工具并行/隔离拆分执行，完成后统一汇总交付。"
    )

    def _build_run_cmd(
        self,
        bin_path: str,
        prompt: str,
        conv_id: str | None,
        model: str | None,
    ) -> list[str]:
        cmd = [
            bin_path,
            "--standalone",
            "run",
            "--format",
            "json",
            "--auto",
        ]
        if model:
            cmd += ["--model", str(model)]
        if conv_id:
            cmd += ["--session", conv_id]
        with state.cfg_lock:
            agent_name = str(state.cfg.get("opencode_agent") or "").strip()
        if agent_name:
            cmd += ["--agent", agent_name]
        # Terminate option parsing so prompts starting with '-' are never misread as flags
        cmd += ["--", prompt]
        return cmd

    def build_owner_cmd(
        self,
        prompt: str,
        conv_id: str | None,
        model: str | None,
        timeout_secs: int,
    ) -> list[str]:
        bin_path = self._resolve_owner_bin(state.OWNER_OPENCODE_BIN, "opencode")
        return self._build_run_cmd(bin_path, prompt, conv_id, model)

    def build_guest_inner_cmd(
        self,
        prompt: str,
        conv_id: str | None,
        model: str | None,
        timeout_secs: int,
    ) -> list[str]:
        bin_path = self._resolve_guest_bin(state.GUEST_OPENCODE_BIN, state.OWNER_OPENCODE_BIN, "opencode")
        return self._build_run_cmd(bin_path, prompt, conv_id, model)

    def check_sandbox_ready(self) -> tuple[bool, str]:
        if state.is_local_sandbox_mode():
            bin_path = self._resolve_guest_bin(state.GUEST_OPENCODE_BIN, state.OWNER_OPENCODE_BIN, "opencode")
            if not os.path.isfile(bin_path):
                return False, f"local guest_opencode={bin_path}"
            return True, ""
        if not os.path.isfile(state.SYSTEMD_RUN_BIN) or not os.path.isfile(state.GUEST_OPENCODE_BIN):
            return (
                False,
                f"systemd-run={state.SYSTEMD_RUN_BIN} guest_opencode={state.GUEST_OPENCODE_BIN}",
            )
        return True, ""

    def prepare_unified_brain_session(self, conv_id: str | None, workspace_dir: Path) -> None:
        """
        OpenCode v2 persists `session_v2.directory` from the turn that created the session and
        queries `/api/location?location[directory]=<saved>` on resume. In `unified_brain` mode,
        rebind that column to the current turn's `workspace_dir` so sandboxed Guest/Group turns
        never fail with `EACCES` on a prior channel's inaccessible directory.
        """
        if not conv_id:
            return
        db_path = Path(state.GUEST_HOME) / ".local" / "share" / "opencode" / "opencode.db"
        if (not db_path.is_file() or db_path.is_symlink()) and state.is_local_sandbox_mode():
            db_path = Path.home() / ".local" / "share" / "opencode" / "opencode.db"
        if not db_path.is_file() or db_path.is_symlink():
            return
        try:
            target_dir = str(workspace_dir.resolve())
        except Exception:
            target_dir = str(workspace_dir)
        conn: sqlite3.Connection | None = None
        try:
            conn = sqlite3.connect(str(db_path), timeout=5.0)
            tables = {
                str(r[0])
                for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
            }
            updated = False
            for tbl in ("session_v2", "session"):
                if tbl in tables:
                    cur = conn.execute(
                        f"UPDATE {tbl} SET directory = ? WHERE id = ?",
                        (target_dir, conv_id),
                    )
                    if cur.rowcount:
                        updated = True
            if updated:
                conn.commit()
        except Exception as exc:
            state.log.debug("OpenCodeBackend.prepare_unified_brain_session skipped: %s", exc)
        finally:
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass
            try:
                if not state.is_local_sandbox_mode():
                    uid, gid = state.get_guest_uid_gid()
                    for suffix in ("", "-wal", "-shm"):
                        fp = db_path.parent / f"{db_path.name}{suffix}"
                        if fp.exists() and not fp.is_symlink():
                            st = fp.lstat()
                            if st.st_uid != uid or st.st_gid != gid:
                                state.safe_chown_guest(fp)
            except Exception:
                pass

    def parse_progress_line(self, line: str) -> str | None:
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
        part = ev.get("part") if isinstance(ev.get("part"), dict) else {}
        part_type = str(part.get("type") or "").lower()
        if ev_type == "tool_use" or part_type == "tool":
            tname = str(part.get("tool") or part.get("name") or ev.get("tool") or "").strip()
            st_obj = part.get("state") if isinstance(part.get("state"), dict) else {}
            inp = st_obj.get("input")
            if not inp and st_obj.get("title") and str(st_obj.get("title")).strip().lower() != tname.lower():
                inp = st_obj.get("title")
            return self._format_tool_progress(tname or "tool", inp) or None
        if ev_type == "text" or part_type == "text":
            return "整理最终回复中"
        if ev_type == "step_start" or part_type == "step-start":
            return "思考与规划中"
        return None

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
        parts_by_id: dict[str, str] = {}
        anon_idx = 0
        error_type = ""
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

            part = ev.get("part") if isinstance(ev.get("part"), dict) else {}
            sid = ev.get("sessionID") or part.get("sessionID")
            if isinstance(sid, str) and sid.strip():
                new_cid = sid.strip()

            ev_type = str(ev.get("type") or "").lower()
            part_type = str(part.get("type") or "").lower()

            if ev_type == "text" or part_type == "text":
                txt = part.get("text")
                if not isinstance(txt, str):
                    txt = ev.get("text")
                if isinstance(txt, str) and txt.strip():
                    pid = str(part.get("id") or f"anon_{anon_idx}")
                    if not part.get("id"):
                        anon_idx += 1
                    parts_by_id[pid] = txt.strip()
            elif ev_type == "error":
                err_obj = ev.get("error")
                if isinstance(err_obj, dict):
                    error_type = str(err_obj.get("type") or "")
                    error_msg = str(err_obj.get("message") or json.dumps(err_obj, ensure_ascii=False))
                elif err_obj:
                    error_msg = str(err_obj)

        reply_text = "\n\n".join(v for v in parts_by_id.values() if v).strip()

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
            low_e = f"{error_type} {error_msg}".lower()
            if any(k in low_e for k in ("free-limit", "freeusagelimit", "rate limit", "429", "quota")):
                state.log.warning("opencode quota/rate limit: %s", error_msg[:300])
                if not is_owner_p2p:
                    return (
                        False,
                        "⚠️ 当前模型触发限流或免费额度上限，请发送 `/model` 切换其他模型，或联系管理员配置模型服务商。",
                        new_cid,
                    )
                return (
                    False,
                    f"⚠️ OpenCode 限流/免费额度已用完：{error_msg}\n（可用 `/model` 换模型，或在宿主机执行 `opencode auth login` 绑定自己的服务商）",
                    new_cid,
                )
            if any(k in low_e for k in ("unauthenticated", "unauthorized", "api key", "login", "credential", "auth")):
                state.log.error("opencode auth error: %s", error_msg[:300])
                if not is_owner_p2p:
                    return False, "⚠️ AI 助手服务尚未完成模型服务商授权，请联系管理员处理。", new_cid
                return False, f"OpenCode 授权异常：{error_msg}", new_cid
            if not is_owner_p2p:
                if self.is_invalid_conversation_error(error_msg):
                    return False, f"OpenCode 返回异常：{error_msg}", new_cid
                state.log.error("guest opencode error: %s", error_msg[:300])
                return False, "⚠️ 本轮处理遇到异常，请稍后重试或发送 `/new` 开启新对话。", new_cid
            return False, f"OpenCode 返回异常：{error_msg}", new_cid

        if returncode == 0 and raw_out and not saw_json:
            return True, raw_out, new_cid

        combined = (raw_err or raw_out or f"rc={returncode}")[:600]
        state.log.error(
            "opencode failed owner=%s rc=%s stderr=%s stdout=%s",
            is_owner_p2p,
            returncode,
            raw_err[:300],
            raw_out[:300],
        )
        if not is_owner_p2p:
            return False, "⚠️ AI 助手调用失败，请稍后重试。", new_cid
        return False, f"OpenCode 调用失败：{combined}", new_cid

    def list_models(self) -> list[tuple[str, str]]:
        parsed: list[tuple[str, str]] = []
        raw_bin = (
            state.OWNER_OPENCODE_BIN
            if os.path.isfile(state.OWNER_OPENCODE_BIN)
            else state.GUEST_OPENCODE_BIN
        )
        bin_path = state.resolve_cli_bin(raw_bin, "opencode")
        if not os.path.isfile(bin_path):
            return parsed
        try:
            env = os.environ.copy()
            env.setdefault("HOME", str(Path.home()))
            if not env.get("TMPDIR") and state.is_android_termux():
                env["TMPDIR"] = str(state.get_temp_dir())
            env["NO_PROXY"] = "*"
            p = subprocess.run(
                [bin_path, "--standalone", "models"],
                env=env,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=15,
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
                        label = mid.split("/", 1)[-1]
                    if _MODEL_ID_RE.fullmatch(mid):
                        parsed.append((mid, label or mid))
        except Exception as exc:
            state.log.debug("OpenCodeBackend.list_models fallback: %s", exc)
        return parsed

    def check_guest_auth(self) -> str:
        try:
            if state.is_local_sandbox_mode():
                bin_path = self._resolve_guest_bin(state.GUEST_OPENCODE_BIN, state.OWNER_OPENCODE_BIN, "opencode")
                if not os.path.isfile(bin_path):
                    return "未就绪"
                p = subprocess.run(
                    [bin_path, "--standalone", "auth", "list"],
                    env=sandbox.build_local_sandbox_env(),
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    text=True,
                    timeout=12,
                )
            else:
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
                        state.GUEST_OPENCODE_BIN,
                        "--standalone",
                        "auth",
                        "list",
                    ],
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    text=True,
                    timeout=12,
                )
            out = (p.stdout or "").strip()
            if p.returncode != 0:
                return "未就绪"
            if not out or "no authenticated" in out.lower():
                return "仅内置免费模型（未绑定服务商）"
            return "已绑定服务商"
        except Exception:
            return "未知"
