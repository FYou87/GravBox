"""Backend-agnostic Linux systemd-run fail-closed mount/cgroup and local Termux sandbox helpers."""

from __future__ import annotations

import os
from pathlib import Path
import re
import signal
import subprocess

from . import state

_LOCAL_ENV_PASSTHROUGH_KEYS = (
    "PREFIX",
    "LD_LIBRARY_PATH",
    "LANG",
    "LC_ALL",
    "TERM",
    "USER",
    "SSL_CERT_FILE",
    "SSL_CERT_DIR",
    "CURL_CA_BUNDLE",
    "ANDROID_DATA",
    "ANDROID_ROOT",
    "XDG_CONFIG_HOME",
    "XDG_DATA_HOME",
    "XDG_CACHE_HOME",
    "OPENAI_API_KEY",
    "OPENAI_BASE_URL",
    "ANTHROPIC_API_KEY",
    "ANTHROPIC_BASE_URL",
    "DEEPSEEK_API_KEY",
    "GEMINI_API_KEY",
    "ZCODE_API_KEY",
    "ZAI_API_KEY",
    "ZHIPU_API_KEY",
)
_WINDOWS_ENV_PASSTHROUGH_KEYS = (
    "SYSTEMROOT",
    "COMSPEC",
    "TEMP",
    "TMP",
    "USERPROFILE",
    "PATHEXT",
    "WINDIR",
)


def build_local_sandbox_env(extra_env: dict[str, str] | None = None) -> dict[str, str]:
    """
    Build a clean runtime environment for local-mode execution (Android Termux / non-systemd).
    Preserves Termux/OS runtime essentials (`HOME`, `PREFIX`, `TMPDIR`, `LD_LIBRARY_PATH`, `PATH`
    with `~/.local/bin` and `$PREFIX/bin`, `NO_PROXY=*`) without leaking Feishu bot credentials.
    """
    home_dir = os.environ.get("HOME") or str(Path.home())
    env: dict[str, str] = {
        "HOME": home_dir,
        "TMPDIR": os.environ.get("TMPDIR") or str(state.get_temp_dir()),
        "NO_PROXY": "*",
    }
    keys = _LOCAL_ENV_PASSTHROUGH_KEYS + (_WINDOWS_ENV_PASSTHROUGH_KEYS if os.name == "nt" else ())
    for key in keys:
        val = os.environ.get(key)
        if val is not None:
            env[key] = val

    path_entries: list[str] = [str(Path(home_dir) / ".local" / "bin")]
    prefix = (os.environ.get("PREFIX") or "").strip()
    if prefix:
        path_entries.append(str(Path(prefix) / "bin"))
    raw_path = os.environ.get("PATH") or ("/usr/local/bin:/usr/bin:/bin" if os.name == "posix" else "")
    for seg in raw_path.split(os.pathsep):
        if seg and seg not in path_entries:
            path_entries.append(seg)
    env["PATH"] = os.pathsep.join(path_entries)

    if extra_env:
        for ek, ev in extra_env.items():
            if ek and ev is not None:
                env[ek] = str(ev)
    env.pop("CLAUDECODE", None)
    return env


def terminate_process_group(proc: subprocess.Popen | None, *, force: bool = False) -> None:
    """Terminate a child subprocess and its process group cleanly (POSIX killpg with fallback)."""
    if proc is None:
        return
    sig = getattr(signal, "SIGKILL", signal.SIGTERM) if force else signal.SIGTERM
    try:
        if hasattr(os, "killpg") and os.name == "posix":
            os.killpg(proc.pid, sig)
        elif force:
            proc.kill()
        else:
            proc.terminate()
    except Exception:
        try:
            if force:
                proc.kill()
            else:
                proc.terminate()
        except Exception:
            pass


def _parse_size_bytes(raw: str) -> int:
    s = (raw or "").strip().upper()
    if not s or s in ("0", "OFF", "NONE", "FALSE"):
        return 0
    m = re.fullmatch(r"(\d+)\s*([KMG]?)(?:B)?", s)
    if not m:
        return 0
    num = int(m.group(1))
    mult = {"": 1, "K": 1024, "M": 1024 * 1024, "G": 1024 * 1024 * 1024}[m.group(2)]
    return num * mult


def collect_inaccessible_paths() -> list[str]:
    """Static + configured sensitive roots always hidden from guest/group mount namespaces."""
    candidates: list[str] = list(state.STATIC_INACCESSIBLE_PATHS)
    env_extra = os.environ.get("FEISHU_SANDBOX_INACCESSIBLE_PATHS", "").strip()
    if env_extra:
        candidates.extend(p.strip() for p in env_extra.split(":") if p.strip())
    with state.cfg_lock:
        cfg_extra = state.cfg.get("sandbox_inaccessible_paths") or []
    if isinstance(cfg_extra, list):
        candidates.extend(str(p).strip() for p in cfg_extra if str(p).strip())
    deduped: list[str] = []
    for p in candidates:
        if p not in deduped and os.path.exists(p):
            deduped.append(p)
    return deduped


def build_systemd_sandbox_cmd(
    inner_cmd: list[str],
    workspace_dir: Path,
    unit_name: str = "",
    timeout_secs: int | None = None,
    extra_env: dict[str, str] | None = None,
) -> list[str]:
    """
    Wrap any CLI agent invocation (`agy`, `codex`, `dsh`, `claude`, ...) in a fail-closed
    systemd-run mount & cgroup sandbox:
      - TemporaryFileSystem=<SPACES_DIR>:ro + BindPaths=<own_workspace> eliminates sibling visibility
      - ProtectSystem=strict + PrivateTmp + NoNewPrivileges + empty CapabilityBoundingSet
      - InaccessiblePaths hides sensitive host directories
      - MemoryMax / CPUQuota / TasksMax / RuntimeMaxSec enforce hard resource limits
    """
    ws_str = str(workspace_dir.resolve())
    spaces_str = str(state.SPACES_DIR.resolve())
    inaccessible = collect_inaccessible_paths()
    eff_timeout = timeout_secs or state.AGY_TIMEOUT_SECS

    cmd: list[str] = [
        state.SYSTEMD_RUN_BIN,
        "--pipe",
        "--wait",
        "--collect",
        "--quiet",
    ]
    if unit_name:
        cmd.append(f"--unit={unit_name}")
    cmd += [
        "-p", f"User={state.GUEST_USER}",
        "-p", f"Group={state.GUEST_GROUP}",
        "-p", f"WorkingDirectory={ws_str}",
        "-p", f"Environment=HOME={state.GUEST_HOME}",
        "-p", f"Environment=USER={state.GUEST_USER}",
        "-p", f"Environment=PATH={state.GUEST_HOME}/.local/bin:/usr/local/bin:/usr/bin:/bin",
        "-p", "Environment=NO_PROXY=*",
    ]
    if extra_env:
        for ek, ev in extra_env.items():
            if ek and ev is not None:
                cmd += ["-p", f"Environment={ek}={ev}"]
    guest_env_file = os.path.join(state.GUEST_HOME, ".gravbox_guest.env")
    if os.path.isfile(guest_env_file):
        cmd += ["-p", f"EnvironmentFile=-{guest_env_file}"]
    cmd += [
        "-p", "ProtectSystem=strict",
        "-p", "PrivateTmp=yes",
        "-p", "NoNewPrivileges=yes",
        "-p", "ProtectKernelTunables=yes",
        "-p", "ProtectKernelModules=yes",
        "-p", "ProtectControlGroups=yes",
        "-p", "RestrictSUIDSGID=yes",
        "-p", "CapabilityBoundingSet=",
        "-p", f"RuntimeMaxSec={eff_timeout + 45}",
        "-p", f"MemoryMax={state.GUEST_MEMORY_MAX}",
        "-p", f"CPUQuota={state.GUEST_CPU_QUOTA}",
        "-p", f"TasksMax={state.GUEST_TASKS_MAX}",
    ]
    fsize_bytes = _parse_size_bytes(state.GUEST_FSIZE_MAX)
    if fsize_bytes > 0:
        cmd += ["-p", f"LimitFSIZE={fsize_bytes}"]
    cmd += [
        "-p", f"TemporaryFileSystem={spaces_str}:ro",
        "-p", f"BindPaths={ws_str}",
    ]
    for p_inacc in inaccessible:
        cmd += ["-p", f"InaccessiblePaths={p_inacc}"]
    cmd += [
        "-p", f"ReadWritePaths={ws_str}",
        "-p", f"ReadWritePaths={state.GUEST_HOME}",
        "--",
        *inner_cmd,
    ]
    return cmd


def stop_guest_unit(unit_name: str) -> None:
    """Terminate a transient systemd-run unit cleanly so no orphan CLI process remains."""
    if not unit_name or state.is_local_sandbox_mode():
        return
    try:
        subprocess.run(
            ["systemctl", "stop", f"{unit_name}.service"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=10,
        )
    except Exception as exc:
        state.log.debug("stop unit %s ignored: %s", unit_name, exc)


def stop_all_active_guest_units() -> None:
    with state.guest_units_lock:
        units = list(state.active_guest_units)
    for u in units:
        stop_guest_unit(u)
    with state.bg_tasks_lock:
        tasks = list(state.bg_tasks.values())
    for t in tasks:
        if t.status in ("queued", "running"):
            t.cancelled = True
            if t.unit_name:
                stop_guest_unit(t.unit_name)
            if t.proc and t.proc.poll() is None:
                terminate_process_group(t.proc)
