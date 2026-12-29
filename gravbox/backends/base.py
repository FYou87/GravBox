"""Abstract base class for pluggable CLI agent backends."""

from __future__ import annotations

from abc import ABC, abstractmethod
import datetime
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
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

    @staticmethod
    def _resolve_owner_bin(configured: str, cmd_name: str) -> str:
        return state.resolve_cli_bin(configured, cmd_name)

    @staticmethod
    def _resolve_guest_bin(guest_configured: str, owner_configured: str, cmd_name: str) -> str:
        if state.is_local_sandbox_mode():
            if guest_configured and os.path.isfile(guest_configured):
                return guest_configured
            if owner_configured and os.path.isfile(owner_configured):
                return owner_configured
            return state.resolve_cli_bin(guest_configured, cmd_name)
        return guest_configured

    def build_owner_env(self, model: str | None = None) -> dict[str, str]:
        env = os.environ.copy()
        owner_home = str(Path.home())
        use_unified_guest_home = state.is_unified_brain_enabled() and os.path.isdir(state.GUEST_HOME)
        eff_home = state.GUEST_HOME if use_unified_guest_home else owner_home
        env["HOME"] = eff_home
        path_parts = [f"{owner_home}/.local/bin"]
        if use_unified_guest_home:
            env["XDG_DATA_HOME"] = f"{eff_home}/.local/share"
            env["XDG_CONFIG_HOME"] = f"{eff_home}/.config"
            env["XDG_CACHE_HOME"] = f"{eff_home}/.cache"
            path_parts.append(f"{eff_home}/.local/bin")
        prefix = (os.environ.get("PREFIX") or "").strip()
        if not prefix and state.is_android_termux():
            prefix = "/data/data/com.termux/files/usr"
            env["PREFIX"] = prefix
        if prefix:
            path_parts.append(f"{prefix}/bin")
        if env.get("PATH"):
            path_parts.append(env["PATH"])
        env["PATH"] = os.pathsep.join(path_parts)
        if not env.get("TMPDIR") and state.is_android_termux():
            env["TMPDIR"] = str(state.get_temp_dir())
        env["NO_PROXY"] = "*"
        env.setdefault("GRAVBOX_BASE_DIR", str(state.BASE_DIR))
        env.setdefault("GRAVBOX_CONFIG", str(state.CONFIG_PATH))
        # Propagate active bot identity & live peripheral trust state into Owner LLM subprocesses
        # so direct CLI invocations (`tools/android_ctl.py`, `tools/desktop_ctl.py`) enforce the
        # exact same fail-closed trust policy on Linux systemd & Android Termux alike.
        try:
            from .. import peripheral_trust
            from ..group_bus import group_bus

            eff_handle = peripheral_trust.get_effective_bot_handle(bus=group_bus)
            if eff_handle:
                env["GRAVBOX_BOT_HANDLE"] = eff_handle
            env["GRAVBOX_BASE_DIR"] = str(state.BASE_DIR)
            env["GRAVBOX_CONFIG"] = str(state.CONFIG_PATH)
            if group_bus.is_enabled():
                env["GRAVBOX_GROUP_BUS_DB"] = str(group_bus.get_db_path())
            trusted, _ = peripheral_trust.is_bot_trusted_for_peripherals(eff_handle, bus=group_bus)
            env["GRAVBOX_PERIPHERAL_ACCESS"] = "trusted" if trusted else "internal"
        except Exception:
            pass
        env.update(self.build_extra_env(model=model, is_owner_p2p=not use_unified_guest_home))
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
        if state.is_local_sandbox_mode():
            return True, ""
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
        if state.is_local_sandbox_mode():
            return
        targets = [
            workspace_dir / "MEMORY.md",
            workspace_dir / "shared",
            workspace_dir / "media",
            workspace_dir / "media" / "out",
        ]
        for t in targets:
            try:
                state.safe_chown_guest(t)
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
                            state.safe_chown_guest(child)
                        elif child.is_dir() and depth < 6 and child.name not in (".git", "node_modules", "__pycache__"):
                            state.safe_chown_guest(child)
                            stack.append((child, depth + 1))
            except Exception:
                pass

    @staticmethod
    def _restore_unified_brain_guest_ownership(backend_name: str) -> None:
        """
        After an unsandboxed (`root`) turn runs with `HOME=GUEST_HOME` under `unified_brain: true`,
        restore ownership of any newly created/root-owned CLI session files back to `GUEST_USER`
        so subsequent sandboxed turns can seamlessly read & write the same conversation DB.
        """
        if not state.is_unified_brain_enabled() or state.is_local_sandbox_mode():
            return
        try:
            uid, gid = state.get_guest_uid_gid()
        except Exception:
            return
        guest_home = Path(state.GUEST_HOME)
        if not guest_home.is_dir() or guest_home.is_symlink():
            return
        bname = (backend_name or "").strip().lower()
        rel_dirs_map: dict[str, tuple[str, ...]] = {
            "agy": (".gemini/antigravity-cli",),
            "opencode": (".local/share/opencode", ".config/opencode", ".cache/opencode"),
            "zcode": (".zcode",),
            "codex": (".codex",),
            "claude": (".claude",),
            "dsh": (".dsh",),
        }
        rel_dirs = rel_dirs_map.get(bname, (".gemini/antigravity-cli", ".local/share/opencode", ".zcode"))
        for rel in rel_dirs:
            target = guest_home / rel
            if not target.exists() or target.is_symlink():
                continue
            try:
                st = target.lstat()
                if st.st_uid != uid or st.st_gid != gid:
                    state.safe_chown_guest(target)
            except Exception:
                continue
            stack: list[tuple[Path, int]] = [(target, 0)]
            visited = 0
            while stack and visited < 4000:
                cur, depth = stack.pop()
                try:
                    entries = list(cur.iterdir())
                except Exception:
                    continue
                for child in entries:
                    visited += 1
                    if visited > 4000:
                        break
                    if child.is_symlink():
                        continue
                    try:
                        st_c = child.lstat()
                        if st_c.st_uid != uid or st_c.st_gid != gid:
                            state.safe_chown_guest(child)
                    except Exception:
                        continue
                    if child.is_dir() and depth < 6:
                        stack.append((child, depth + 1))

    @staticmethod
    def backup_unified_brain_state(
        backend_name: str,
        conv_id: str | None = None,
        keep_count: int = 6,
    ) -> Path | None:
        """
        Host-side rolling snapshot backup of `/home/agy-guest` unified-brain session DB & auth
        files into `BASE_DIR/backups/unified_brain/<timestamp>/` (0700/0600, root-only, hidden
        from guest sandboxes). Uses hot SQLite backup for `.db` files so live WAL DBs stay intact.
        """
        guest_home = Path(state.GUEST_HOME)
        if not guest_home.is_dir() or guest_home.is_symlink():
            return None
        bname = (backend_name or "").strip().lower()
        max_file_bytes = 128 * 1024 * 1024
        sources: list[tuple[Path, str]] = []

        if bname == "agy":
            base_cli = guest_home / ".gemini" / "antigravity-cli"
            tok = base_cli / "antigravity-oauth-token-unified"
            if tok.is_file() and not tok.is_symlink():
                sources.append((tok, "agy/antigravity-oauth-token-unified"))
            cdir = base_cli / "conversations"
            if cdir.is_dir() and not cdir.is_symlink() and conv_id:
                for f in cdir.iterdir():
                    if f.is_file() and not f.is_symlink() and f.name.startswith(conv_id) and f.suffix == ".db":
                        sources.append((f, f"agy/conversations/{f.name}"))
        elif bname == "opencode":
            oc_data = guest_home / ".local" / "share" / "opencode"
            for fn in ("opencode.db", "auth.json"):
                fp = oc_data / fn
                if fp.is_file() and not fp.is_symlink():
                    sources.append((fp, f"opencode/{fn}"))
        elif bname == "zcode":
            zdir = guest_home / ".zcode"
            pcfg = zdir / "v2" / "provider_config.json"
            if pcfg.is_file() and not pcfg.is_symlink():
                sources.append((pcfg, "zcode/provider_config.json"))
            if zdir.is_dir() and not zdir.is_symlink() and conv_id:
                # Bounded walk for active session file(s) matching conv_id
                stack: list[tuple[Path, int]] = [(zdir, 0)]
                visited = 0
                while stack and visited < 1500:
                    cur, depth = stack.pop()
                    try:
                        entries = list(cur.iterdir())
                    except Exception:
                        continue
                    for ch in entries:
                        visited += 1
                        if visited > 1500 or ch.is_symlink():
                            continue
                        if ch.is_file() and conv_id in ch.name:
                            rel = ch.relative_to(zdir).as_posix()
                            sources.append((ch, f"zcode/{rel}"))
                        elif ch.is_dir() and depth < 4:
                            stack.append((ch, depth + 1))

        if not sources:
            return None

        backup_root = state.BASE_DIR / "backups" / "unified_brain"
        ts_dir = backup_root / datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
        copied = 0
        try:
            backup_root.mkdir(parents=True, exist_ok=True)
            os.chmod(backup_root, 0o700)
            ts_dir.mkdir(parents=True, exist_ok=True)
            os.chmod(ts_dir, 0o700)
            for src, rel_dst in sources:
                try:
                    st = src.stat()
                    if st.st_size <= 0 or st.st_size > max_file_bytes:
                        continue
                    dst = ts_dir / rel_dst
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    os.chmod(dst.parent, 0o700)
                    if src.suffix.lower() == ".db":
                        src_conn = sqlite3.connect(f"file:{src}?mode=ro", uri=True, timeout=5.0)
                        dst_conn = sqlite3.connect(str(dst), timeout=5.0)
                        try:
                            src_conn.backup(dst_conn)
                        finally:
                            dst_conn.close()
                            src_conn.close()
                    else:
                        shutil.copy2(src, dst)
                    os.chmod(dst, 0o600)
                    copied += 1
                except Exception as exc:
                    state.log.debug("backup_unified_brain_state skipped %s: %s", src.name, exc)
            if copied == 0:
                shutil.rmtree(ts_dir, ignore_errors=True)
                return None
            # Retain newest `keep_count` snapshots
            snaps = sorted([d for d in backup_root.iterdir() if d.is_dir() and not d.is_symlink()], key=lambda p: p.name)
            for old in snaps[: max(0, len(snaps) - max(1, keep_count))]:
                shutil.rmtree(old, ignore_errors=True)
            return ts_dir
        except Exception as exc:
            state.log.debug("backup_unified_brain_state ignored: %s", exc)
            return None

    def prepare_unified_brain_session(self, conv_id: str | None, workspace_dir: Path) -> None:
        """
        Optional pre-turn hook invoked when `unified_brain` is enabled and resuming an existing
        `conv_id`. Backends whose persisted session metadata pins a working directory (e.g.,
        OpenCode `session_v2.directory`) override this so each turn binds strictly to the current
        channel's `workspace_dir` instead of failing `EACCES` on a previous channel's path.
        """
        return None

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
            run_cwd_path = state.BASE_DIR if ctx.is_owner_p2p else ctx.workspace_dir
            if state.is_unified_brain_enabled() and conv_id:
                self.prepare_unified_brain_session(conv_id, run_cwd_path)
            cmd = self.build_owner_cmd(prompt, conv_id, model, eff_timeout)
            env = self.build_owner_env(model=model)
            run_cwd = str(run_cwd_path)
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
                if state.is_unified_brain_enabled():
                    self._restore_unified_brain_guest_ownership(self.name)
            return self.parse_output(p.returncode, p.stdout, p.stderr, conv_id, is_owner_p2p=True)

        ready, reason = self.check_sandbox_ready()
        if not ready:
            state.log.error("Sandbox not ready (%s): %s", self.name, reason)
            return False, "⚠️ 沙箱运行环境未就绪，请联系管理员检查。", conv_id

        if state.is_local_sandbox_mode():
            cfg_model = state.cfg.get("guest_model") or state.cfg.get("model")
            eff_model = str(model) if model else (str(cfg_model) if cfg_model else None)
            inner_cmd = self.build_guest_inner_cmd(
                prompt=prompt,
                conv_id=conv_id,
                model=eff_model,
                timeout_secs=eff_timeout,
            )
            env = sandbox.build_local_sandbox_env(
                extra_env=self.build_extra_env(model=eff_model, is_owner_p2p=False),
            )
            with state.guest_semaphore:
                if state.is_unified_brain_enabled() and conv_id:
                    self.prepare_unified_brain_session(conv_id, ctx.workspace_dir)
                proc: subprocess.Popen | None = None
                try:
                    proc = subprocess.Popen(
                        inner_cmd,
                        cwd=str(ctx.workspace_dir),
                        env=env,
                        stdin=subprocess.DEVNULL,
                        stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE,
                        text=True,
                        start_new_session=True,
                    )
                    out, err = proc.communicate(timeout=eff_timeout + 10)
                except subprocess.TimeoutExpired:
                    sandbox.terminate_process_group(proc, force=False)
                    if proc is not None:
                        try:
                            proc.communicate(timeout=5)
                        except Exception:
                            sandbox.terminate_process_group(proc, force=True)
                            try:
                                proc.communicate(timeout=2)
                            except Exception:
                                pass
                    return (
                        False,
                        f"⏱️ 本轮处理超过 {eff_timeout // 60} 分钟暂未完成（已保留当前会话上下文）。可直接回复「继续」接着跑，或发 `/task <任务>` 转后台子 Agent（上限 {state.BG_TASK_TIMEOUT_SECS // 60} 分钟且不阻塞对话）。",
                        conv_id,
                    )
                except Exception as exc:
                    if proc is not None and proc.poll() is None:
                        sandbox.terminate_process_group(proc, force=True)
                    state.log.error("guest local sandbox failed (%s): %s", self.name, exc)
                    return False, "⚠️ AI 助手服务调用失败，请稍后重试。", conv_id
            return self.parse_output(proc.returncode, out or "", err or "", conv_id, is_owner_p2p=False)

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
            if state.is_unified_brain_enabled() and conv_id:
                self.prepare_unified_brain_session(conv_id, ctx.workspace_dir)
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
