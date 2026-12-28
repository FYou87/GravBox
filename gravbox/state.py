"""Shared runtime configuration, paths, dataclasses, locks, and atomic JSON stores."""

from __future__ import annotations

import collections
from dataclasses import dataclass, field
import datetime
import hashlib
import json
import logging
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from typing import Any

try:
    import pwd
except ImportError:  # pragma: no cover (non-Unix dev hosts)
    pwd = None  # type: ignore[assignment]

PACKAGE_DIR = Path(__file__).resolve().parent
REPO_DIR = PACKAGE_DIR.parent

def is_android_termux() -> bool:
    """Return True when running inside an Android Termux environment."""
    if (os.environ.get("TERMUX_VERSION") or "").strip():
        return True
    if "com.termux" in (os.environ.get("PREFIX") or ""):
        return True
    return os.path.exists("/data/data/com.termux")


def get_temp_dir() -> Path:
    """Return the active OS temporary directory (e.g. `$PREFIX/tmp` on Termux or `/tmp` on Linux)."""
    env_tmp = (os.environ.get("TMPDIR") or "").strip()
    if env_tmp:
        return Path(env_tmp)
    if is_android_termux():
        prefix = (os.environ.get("PREFIX") or "/data/data/com.termux/files/usr").strip()
        tdir = Path(prefix) / "tmp"
        try:
            tdir.mkdir(parents=True, exist_ok=True)
        except Exception:
            pass
        return tdir
    return Path(tempfile.gettempdir())


def _resolve_default_spaces_dir() -> Path:
    env_spaces = (os.environ.get("GRAVBOX_SPACES_DIR") or os.environ.get("FEISHU_AGY_SPACES_DIR") or "").strip()
    if env_spaces:
        return Path(env_spaces)
    if is_android_termux():
        return BASE_DIR / "spaces"
    return Path("/opt/feishu-agy-spaces")


def _dedupe_roots(*roots: str) -> tuple[str, ...]:
    out: list[str] = []
    for r in roots:
        if r and r not in out:
            out.append(r)
    return tuple(out)


BASE_DIR = Path(os.environ.get("GRAVBOX_BASE_DIR") or os.environ.get("FEISHU_AGY_BASE_DIR") or str(REPO_DIR))
SPACES_DIR = _resolve_default_spaces_dir()
USERS_SPACES_DIR = SPACES_DIR / "users"
GROUPS_SPACES_DIR = SPACES_DIR / "groups"


def _resolve_default_config_path() -> Path:
    env_cfg = (os.environ.get("GRAVBOX_CONFIG") or os.environ.get("FEISHU_AGY_CONFIG") or "").strip()
    if env_cfg:
        return Path(env_cfg)
    primary = BASE_DIR / "config.json"
    legacy = BASE_DIR / "feishu_bot.json"
    if not primary.is_file() and legacy.is_file():
        return legacy
    return primary


CONFIG_PATH = _resolve_default_config_path()
SESSIONS_PATH = BASE_DIR / "sessions.json"
ACL_PATH = BASE_DIR / "users_acl.json"

OWNER_AGY_BIN = os.environ.get("AGY_BIN", str(Path.home() / ".local" / "bin" / "agy"))
GUEST_AGY_BIN = os.environ.get("GUEST_AGY_BIN", "/usr/local/bin/agy")
OWNER_OPENCODE_BIN = os.environ.get("OPENCODE_BIN", "/usr/local/bin/opencode")
GUEST_OPENCODE_BIN = os.environ.get("GUEST_OPENCODE_BIN", "/usr/local/bin/opencode")
OWNER_CODEX_BIN = os.environ.get("CODEX_BIN", "/usr/local/bin/codex")
GUEST_CODEX_BIN = os.environ.get("GUEST_CODEX_BIN", "/usr/local/bin/codex")
OWNER_CLAUDE_BIN = os.environ.get("CLAUDE_BIN", "/usr/local/bin/claude")
GUEST_CLAUDE_BIN = os.environ.get("GUEST_CLAUDE_BIN", "/usr/local/bin/claude")
OWNER_DSH_BIN = os.environ.get("DSH_BIN", "/usr/local/bin/dsh")
GUEST_DSH_BIN = os.environ.get("GUEST_DSH_BIN", "/usr/local/bin/dsh")
OWNER_ZCODE_BIN = os.environ.get("ZCODE_BIN", "/usr/local/bin/zcode")
GUEST_ZCODE_BIN = os.environ.get("GUEST_ZCODE_BIN", "/usr/local/bin/zcode")
SYSTEMD_RUN_BIN = os.environ.get("SYSTEMD_RUN_BIN", "/usr/bin/systemd-run")

GUEST_USER = os.environ.get("GUEST_USER", "agy-guest")
GUEST_GROUP = os.environ.get("GUEST_GROUP", "agy-guest")
GUEST_HOME = os.environ.get("GUEST_HOME", "/home/agy-guest")
GUEST_MEMORY_MAX = os.environ.get("GUEST_MEMORY_MAX", "2048M")
GUEST_CPU_QUOTA = os.environ.get("GUEST_CPU_QUOTA", "150%")
GUEST_TASKS_MAX = os.environ.get("GUEST_TASKS_MAX", "256")
GUEST_FSIZE_MAX = os.environ.get("GUEST_FSIZE_MAX", "256M")
GUEST_MAX_CONCURRENT = int(os.environ.get("GUEST_MAX_CONCURRENT", "4"))
GUEST_BG_MAX_CONCURRENT = int(os.environ.get("GUEST_BG_MAX_CONCURRENT", "3"))
UNIFIED_BRAIN_SESSION_KEY = "unified_brain"

AGY_TIMEOUT_SECS = int(os.environ.get("AGY_TIMEOUT_SECS", "600"))
BG_TASK_TIMEOUT_SECS = int(os.environ.get("BG_TASK_TIMEOUT_SECS", "900"))
BG_MAX_PER_SESSION = int(os.environ.get("BG_MAX_PER_SESSION", "2"))
PROGRESS_HINT_SECS = int(os.environ.get("PROGRESS_HINT_SECS", "90"))
MAX_CARD_CHARS = 3600
CONTACT_CACHE_TTL_SECS = 24 * 3600
MODEL_CATALOG_TTL_SECS = 3600

# Minimal fallback if the active backend cannot query live models at startup.
DEFAULT_MODEL_CATALOG: tuple[tuple[str, str], ...] = (
    ("gemini-2.5-pro", "Gemini 2.5 Pro"),
    ("gemini-2.5-flash", "Gemini 2.5 Flash"),
    ("claude-sonnet-4-5", "Claude Sonnet 4.5"),
    ("claude-opus-4-5", "Claude Opus 4.5"),
)

# Static base paths always hidden from guest/group mount namespaces.
# Add extra host-specific roots via `sandbox_inaccessible_paths` in config.json
# or env `FEISHU_SANDBOX_INACCESSIBLE_PATHS` (colon-separated).
STATIC_INACCESSIBLE_PATHS = (
    "/root",
    str(BASE_DIR),
    "/etc/systemd/system",
    "/opt/gravbox-desktop",
    "/opt/gravbox-bus",
)

_TEMP_ROOT = tempfile.gettempdir().rstrip("/\\") + "/"
OWNER_IMAGE_ALLOWED_ROOTS = _dedupe_roots(f"{BASE_DIR}/", f"{Path.home()}/.gemini/", "/tmp/", _TEMP_ROOT)
OWNER_FILE_ALLOWED_ROOTS = _dedupe_roots(f"{BASE_DIR}/media/", "/tmp/", _TEMP_ROOT)

OWNER_ONLY_CMDS: set[str] = {
    "/status",
    "/users",
    "/alias",
    "/block",
    "/unblock",
    "/blockgroup",
    "/unblockgroup",
    "/resetuser",
    "/setmodel",
    "/plugins",
    "/plugin",
    "/groups",
    "/members",
    "/invite",
    "/history",
    "/persona",
    "/botnames",
}

READ_REACTION_CANDIDATES = ("Typing", "OnIt", "Get", "OK", "THUMBSUP")
DONE_REACTION_CANDIDATES = ("DONE", "OK", "THUMBSUP")
LOCK_FREE_CMDS = {
    "/model",
    "/models",
    "/task",
    "/bg",
    "/tasks",
    "/cancel",
    "/help",
    "帮助",
    "/status",
    "/users",
    "/plugins",
    "/plugin",
    "/groups",
    "/members",
    "/invite",
    "/history",
    "/persona",
    "/botnames",
    "/sharememory",
    "/profile",
    "/bots",
    "/relay",
    "/stop",
    "/resume",
    "/groupinfo",
    "/groupname",
    "/groupmode",
}

VALID_GROUP_REPLY_MODES = ("at", "free", "smart")

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    stream=sys.stdout,
)
log = logging.getLogger("gravbox")

# Shared locks & process-wide mutable runtime state
cfg_lock = threading.Lock()
sessions_lock = threading.Lock()
acl_lock = threading.Lock()
seen_lock = threading.Lock()
chat_locks_guard = threading.Lock()
workspace_lock = threading.Lock()
guest_units_lock = threading.Lock()
models_lock = threading.Lock()
bg_tasks_lock = threading.Lock()
guest_semaphore = threading.Semaphore(GUEST_MAX_CONCURRENT)
guest_bg_semaphore = threading.Semaphore(GUEST_BG_MAX_CONCURRENT)

_seen_msg_ids: collections.deque[str] = collections.deque(maxlen=600)
_seen_msg_set: set[str] = set()
_chat_locks: dict[str, threading.Lock] = {}
active_guest_units: set[str] = set()
models_cache: dict[str, tuple[float, list[tuple[str, str]]]] = {}
bg_tasks: dict[str, "BackgroundTask"] = {}
recent_fg_timeouts: dict[str, dict[str, Any]] = {}
api_client: Any = None
cfg: dict[str, Any] = {}
started_at: float = time.time()
bot_open_id: str = ""
bot_name: str = ""
contact_api_disabled: bool = False
chat_api_disabled: bool = False
chat_history_api_disabled: bool = False
guest_uid_gid: tuple[int, int] | None = None
resolved_reactions: dict[str, str] = {}


@dataclass(frozen=True)
class RequestContext:
    chat_id: str
    chat_type: str  # "p2p" or "group"
    sender_open_id: str
    sender_label: str
    is_owner_p2p: bool
    session_key: str
    legacy_session_key: str | None
    workspace_dir: Path
    inbox_dir: Path
    out_dir: Path
    image_allowed_roots: tuple[str, ...]
    file_allowed_roots: tuple[str, ...]
    is_owner_sender: bool = False
    unsandboxed: bool = False


@dataclass
class BackgroundTask:
    task_id: str
    session_key: str
    chat_id: str
    chat_type: str
    sender_open_id: str
    sender_label: str
    reply_to_msg_id: str
    is_owner_p2p: bool
    prompt: str
    summary: str
    model: str
    status: str = "queued"
    created_at: float = 0.0
    started_at: float = 0.0
    finished_at: float = 0.0
    unit_name: str = ""
    proc: subprocess.Popen | None = None
    cancelled: bool = False
    handoff_hop: int = 0
    handoff_root_msg_id: str = ""
    workspace_dir: str = ""
    backend_name: str = ""
    trigger_source: str = "manual"
    current_action: str = ""
    recent_actions: list[str] = field(default_factory=list)
    steps_count: int = 0
    last_activity_at: float = 0.0
    touched_files: list[str] = field(default_factory=list)
    last_file_scan_at: float = 0.0
    result_summary: str = ""
    delivered_files: list[str] = field(default_factory=list)


def now_str() -> str:
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def format_duration(secs: float) -> str:
    s = max(0, int(secs))
    if s < 60:
        return f"{s}s"
    return f"{s // 60}m{s % 60:02d}s"


def safe_space_id(raw_id: str, prefix: str) -> str:
    """Strictly sanitize an open_id or chat_id for use as a single directory name."""
    s = (raw_id or "").strip()
    if re.fullmatch(r"[A-Za-z0-9_-]{4,80}", s):
        return s
    cleaned = re.sub(r"[^A-Za-z0-9_-]", "_", s)[:40] or prefix
    digest = hashlib.sha256(s.encode("utf-8")).hexdigest()[:12]
    return f"{cleaned}_{digest}"


def short_id(raw_id: str) -> str:
    s = (raw_id or "").strip()
    return s[-6:] if len(s) >= 6 else (s or "unknown")


def get_sandbox_mode() -> str:
    """
    Resolve effective sandbox mode: `"systemd"` (Linux root kernel sandbox) or `"local"`
    (Android Termux / non-root / non-systemd direct process execution).
    Reads `cfg.get("sandbox_mode")` or env `GRAVBOX_SANDBOX_MODE` (`"auto"` | `"systemd"` | `"local"`).
    """
    with cfg_lock:
        raw_cfg = str(cfg.get("sandbox_mode") or "").strip().lower()
    raw_env = str(os.environ.get("GRAVBOX_SANDBOX_MODE") or "").strip().lower()
    if raw_cfg in ("systemd", "local"):
        return raw_cfg
    if raw_env in ("systemd", "local"):
        return raw_env
    if (
        os.name == "posix"
        and hasattr(os, "geteuid")
        and os.geteuid() == 0
        and os.path.isfile(SYSTEMD_RUN_BIN)
        and not is_android_termux()
    ):
        return "systemd"
    return "local"


def is_local_sandbox_mode() -> bool:
    """Return True when GravBox runs guest/group turns in local (non-systemd) mode."""
    return get_sandbox_mode() == "local"


def resolve_cli_bin(configured: str, cmd_name: str) -> str:
    """Resolve a CLI executable path, checking configured path, `~/.local/bin`, `$PREFIX/bin`, and `PATH`."""
    if configured and os.path.isfile(configured):
        return configured
    candidates: list[Path] = [Path.home() / ".local" / "bin" / cmd_name]
    prefix = (os.environ.get("PREFIX") or "").strip()
    if prefix:
        candidates.append(Path(prefix) / "bin" / cmd_name)
    for cand in candidates:
        if os.path.isfile(cand):
            return str(cand)
    found = shutil.which(cmd_name)
    if found:
        return found
    return configured


def get_guest_uid_gid() -> tuple[int, int]:
    global guest_uid_gid
    if is_local_sandbox_mode():
        if os.name == "posix" and hasattr(os, "getuid") and hasattr(os, "getgid"):
            return (os.getuid(), os.getgid())
        return (0, 0)
    if guest_uid_gid is not None:
        return guest_uid_gid
    if pwd is None:
        raise RuntimeError("pwd module unavailable on this OS")
    pw = pwd.getpwnam(GUEST_USER)
    guest_uid_gid = (pw.pw_uid, pw.pw_gid)
    return guest_uid_gid


def safe_chown_guest(path: Path) -> None:
    """Chown a non-symlink path to `GUEST_USER` in root systemd mode; no-op in local or non-root mode."""
    if is_local_sandbox_mode():
        return
    if os.name != "posix" or not hasattr(os, "geteuid") or os.geteuid() != 0 or not hasattr(os, "chown"):
        return
    p = path if isinstance(path, Path) else Path(path)
    if p.is_symlink() or not p.exists():
        return
    uid, gid = get_guest_uid_gid()
    os.chown(p, uid, gid)


def load_config() -> dict[str, Any]:
    data: dict[str, Any] = {}
    if CONFIG_PATH.is_file():
        with open(CONFIG_PATH, encoding="utf-8") as f:
            raw = json.load(f)
            if isinstance(raw, dict):
                data.update(raw)
    elif not (os.environ.get("FEISHU_APP_ID") and os.environ.get("FEISHU_APP_SECRET")):
        raise FileNotFoundError(
            f"Missing {CONFIG_PATH} (copy config.example.json -> config.json or set FEISHU_APP_ID / FEISHU_APP_SECRET)"
        )

    if os.environ.get("FEISHU_APP_ID"):
        data["app_id"] = os.environ["FEISHU_APP_ID"].strip()
    if os.environ.get("FEISHU_APP_SECRET"):
        data["app_secret"] = os.environ["FEISHU_APP_SECRET"].strip()
    if os.environ.get("FEISHU_OWNER_OPEN_IDS"):
        ids = [x.strip() for x in os.environ["FEISHU_OWNER_OPEN_IDS"].split(",") if x.strip()]
        if ids:
            data["owner_open_ids"] = ids
    if os.environ.get("GRAVBOX_BACKEND"):
        data["backend"] = os.environ["GRAVBOX_BACKEND"].strip().lower()
    if os.environ.get("GRAVBOX_OWNER_BACKEND"):
        data["owner_backend"] = os.environ["GRAVBOX_OWNER_BACKEND"].strip().lower()
    if os.environ.get("GRAVBOX_GUEST_BACKEND"):
        data["guest_backend"] = os.environ["GRAVBOX_GUEST_BACKEND"].strip().lower()
    if os.environ.get("GRAVBOX_SANDBOX_MODE"):
        data["sandbox_mode"] = os.environ["GRAVBOX_SANDBOX_MODE"].strip().lower()

    if not data.get("app_id") or not data.get("app_secret"):
        raise ValueError("Config must contain non-empty app_id and app_secret")
    return data


def save_config(data: dict[str, Any]) -> None:
    tmp = CONFIG_PATH.with_suffix(".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.chmod(tmp, 0o600)
    os.replace(tmp, CONFIG_PATH)
    os.chmod(CONFIG_PATH, 0o600)


def load_sessions() -> dict[str, str]:
    if not SESSIONS_PATH.is_file():
        return {}
    try:
        with open(SESSIONS_PATH, encoding="utf-8") as f:
            data = json.load(f)
            return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def save_sessions(sessions: dict[str, str]) -> None:
    tmp = SESSIONS_PATH.with_suffix(".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(sessions, f, ensure_ascii=False, indent=2)
    os.chmod(tmp, 0o600)
    os.replace(tmp, SESSIONS_PATH)
    os.chmod(SESSIONS_PATH, 0o600)


def load_acl() -> dict[str, Any]:
    if not ACL_PATH.is_file():
        return {"users": {}, "groups": {}, "models": {}}
    try:
        with open(ACL_PATH, encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            return {"users": {}, "groups": {}, "models": {}}
        data.setdefault("users", {})
        data.setdefault("groups", {})
        data.setdefault("models", {})
        return data
    except Exception:
        return {"users": {}, "groups": {}, "models": {}}


def save_acl(acl: dict[str, Any]) -> None:
    tmp = ACL_PATH.with_suffix(".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(acl, f, ensure_ascii=False, indent=2)
    os.chmod(tmp, 0o600)
    os.replace(tmp, ACL_PATH)
    os.chmod(ACL_PATH, 0o600)


def get_group_reply_mode(chat_id: str) -> str:
    """Return per-group reply mode for this bot instance: 'at' (default), 'free', or 'smart'."""
    with cfg_lock:
        default_mode = str(cfg.get("default_group_reply_mode") or "at").strip().lower()
    if default_mode not in VALID_GROUP_REPLY_MODES:
        default_mode = "at"
    if not chat_id:
        return default_mode
    with acl_lock:
        acl = load_acl()
        g = (acl.get("groups") or {}).get(chat_id)
        if isinstance(g, dict):
            mode = str(g.get("reply_mode") or "").strip().lower()
            if mode in VALID_GROUP_REPLY_MODES:
                return mode
    return default_mode


def set_group_reply_mode(chat_id: str, mode: str) -> str:
    """Persist per-group reply mode ('at' | 'free' | 'smart') in users_acl.json."""
    clean = (mode or "at").strip().lower()
    if clean not in VALID_GROUP_REPLY_MODES:
        clean = "at"
    with acl_lock:
        acl = load_acl()
        g = acl.setdefault("groups", {}).setdefault(chat_id, {})
        g["reply_mode"] = clean
        save_acl(acl)
    return clean


def get_session_lock(session_key: str) -> threading.Lock:
    with chat_locks_guard:
        if session_key not in _chat_locks:
            _chat_locks[session_key] = threading.Lock()
        return _chat_locks[session_key]


def mark_seen(msg_id: str) -> bool:
    """Return True if msg_id is new; False if duplicate."""
    with seen_lock:
        if msg_id in _seen_msg_set:
            return False
        if len(_seen_msg_ids) == _seen_msg_ids.maxlen:
            old = _seen_msg_ids.popleft()
            _seen_msg_set.discard(old)
        _seen_msg_ids.append(msg_id)
        _seen_msg_set.add(msg_id)
        return True


def get_owner_open_ids() -> set[str]:
    with cfg_lock:
        owners = cfg.get("owner_open_ids") or cfg.get("allowed_open_ids") or []
        return {str(x).strip() for x in owners if str(x).strip()}


def is_owner_group_unsandboxed_enabled(chat_id: str = "") -> bool:
    """
    Return True if Owner-sent messages in `chat_id` are explicitly opted-in to run
    unsandboxed on the host (`owner_group_unsandboxed: true`, fail-closed False by default).
    Non-owner group members ALWAYS remain inside the Linux kernel sandbox regardless of this flag.
    """
    with cfg_lock:
        enabled = bool(cfg.get("owner_group_unsandboxed", False))
        allow_groups = [str(x).strip() for x in (cfg.get("owner_unsandboxed_groups") or []) if str(x).strip()]
    if not enabled:
        return False
    if allow_groups and chat_id:
        return chat_id in allow_groups
    return True


def get_unified_brain_config() -> dict[str, Any]:
    """
    Return normalized configuration for opt-in Single Unified Brain mode (`unified_brain`).
    Fail-closed False by default for OSS / multi-tenant deployments; trusted friend/team
    fleets can set `"unified_brain": true` (or a dict) so one bot shares one continuous
    conversation across DMs & groups with soft privacy rules while keeping Linux sandboxes intact.
    """
    with cfg_lock:
        raw = cfg.get("unified_brain", False)
    if isinstance(raw, bool):
        enabled = raw
        d: dict[str, Any] = {}
    elif isinstance(raw, dict):
        enabled = bool(raw.get("enabled", True))
        d = raw
    else:
        enabled = bool(raw)
        d = {}
    return {
        "enabled": enabled,
        "max_group_delta_msgs": max(5, min(int(d.get("max_group_delta_msgs", 30)), 80)),
        "max_group_delta_chars": max(600, min(int(d.get("max_group_delta_chars", 4500)), 12000)),
        "max_dm_delta_groups": max(1, min(int(d.get("max_dm_delta_groups", 3)), 6)),
        "backup_interval_secs": max(300, min(int(d.get("backup_interval_secs", 3600)), 86400)),
        "backup_keep_count": max(2, min(int(d.get("backup_keep_count", 6)), 20)),
    }


def is_unified_brain_enabled() -> bool:
    return bool(get_unified_brain_config()["enabled"])


def resolve_conv_storage_key(ctx: RequestContext) -> str:
    """Return the `sessions.json` key used to persist/resume the underlying CLI conversation ID."""
    if is_unified_brain_enabled():
        return UNIFIED_BRAIN_SESSION_KEY
    return ctx.session_key


def resolve_lock_key(chat_id: str, chat_type: str, sender_open_id: str) -> str:
    """Return the serialization lock key for a turn (global single-brain lock when `unified_brain` is on)."""
    if is_unified_brain_enabled():
        return UNIFIED_BRAIN_SESSION_KEY
    return f"group:{chat_id}" if chat_type == "group" else f"p2p:{sender_open_id}:{chat_id}"


_ASCII_WORD_CHAR_RE = re.compile(r"[A-Za-z0-9_]")


def is_bot_name_trigger_enabled() -> bool:
    """Return True if unmentioned group messages containing this bot's name/alias should wake it."""
    with cfg_lock:
        return bool(cfg.get("bot_name_trigger_enabled", True))


def get_bot_name_trigger_mode() -> str:
    """Return 'always' (default) or 'smart' (LLM may emit [[NO_REPLY]]) for name-triggered group messages."""
    with cfg_lock:
        raw = str(cfg.get("bot_name_trigger_mode") or "always").strip().lower()
    return "smart" if raw == "smart" else "always"


def get_bot_aliases() -> list[str]:
    """Return configured custom wake aliases (`bot_aliases`) with length >= 2, deduplicated."""
    with cfg_lock:
        raw = cfg.get("bot_aliases") or []
    if isinstance(raw, str):
        raw = re.split(r"[,，\s]+", raw)
    out: list[str] = []
    seen_low: set[str] = set()
    for item in raw:
        s = str(item or "").strip()
        if len(s) < 2 or len(s) > 32:
            continue
        low = s.lower()
        if low not in seen_low:
            seen_low.add(low)
            out.append(s)
    return out


def get_bot_wake_names() -> list[str]:
    """Return all active wake names for this bot: configured `bot_aliases` + Feishu `bot_name`."""
    names = get_bot_aliases()
    seen_low = {n.lower() for n in names}
    bn = (bot_name or "").strip()
    if len(bn) >= 2 and bn.lower() not in seen_low:
        names.append(bn)
    return names


def match_wake_name(text: str, names: list[str]) -> str | None:
    """
    Match any bot wake name/alias in `text` (case-insensitive).
    Enforces ASCII word boundaries on leading/trailing ASCII identifier edges so e.g. `agy`
    never false-triggers inside `strategy`, while matching `找agy聊聊` and CJK names naturally.
    """
    s = (text or "").strip()
    if not s or not names or s.startswith("/"):
        return None
    candidates = sorted(
        {str(n or "").strip() for n in names if len(str(n or "").strip()) >= 2},
        key=len,
        reverse=True,
    )
    for alias in candidates:
        esc = re.escape(alias)
        prefix = r"(?<![A-Za-z0-9_])" if _ASCII_WORD_CHAR_RE.match(alias[0]) else ""
        suffix = r"(?![A-Za-z0-9_])" if _ASCII_WORD_CHAR_RE.match(alias[-1]) else ""
        if re.search(f"{prefix}{esc}{suffix}", s, flags=re.IGNORECASE):
            return alias
    return None


def is_owner_user(open_id: str, chat_type: str = "p2p") -> bool:
    """Check if open_id is an Owner. Auto-binds ONLY if no owner exists yet on a p2p message."""
    if not open_id:
        return False
    with cfg_lock:
        owners = cfg.get("owner_open_ids") or cfg.get("allowed_open_ids") or []
        if not owners and chat_type == "p2p":
            cfg["owner_open_ids"] = [open_id]
            if CONFIG_PATH.is_file():
                try:
                    save_config(cfg)
                    log.info("Auto-bound sole owner open_id=%s...", open_id[:10])
                except Exception as exc:
                    log.warning("Failed to persist owner open_id: %s", exc)
            else:
                log.info("Auto-bound in-memory sole owner open_id=%s... (set FEISHU_OWNER_OPEN_IDS to persist)", open_id[:10])
            return True
        return open_id in owners


def run_tool_script(script_name: str, args: list[str] | None = None, timeout: int = 45) -> str:
    """Execute a helper Python script inside `<BASE_DIR>/tools/` (or `<REPO_DIR>/tools/` fallback)."""
    script_path = BASE_DIR / "tools" / script_name
    if not script_path.is_file():
        repo_fallback = REPO_DIR / "tools" / script_name
        if repo_fallback.is_file():
            script_path = repo_fallback
    cmd = [sys.executable, str(script_path)] + (args or [])
    env = os.environ.copy()
    env["GRAVBOX_BASE_DIR"] = str(BASE_DIR)
    env["GRAVBOX_CONFIG"] = str(CONFIG_PATH)
    try:
        from . import peripheral_trust
        from .group_bus import group_bus

        eff_handle = peripheral_trust.get_effective_bot_handle(bus=group_bus)
        if eff_handle:
            env["GRAVBOX_BOT_HANDLE"] = eff_handle
        if group_bus.is_enabled():
            env["GRAVBOX_GROUP_BUS_DB"] = str(group_bus.get_db_path())
        trusted, _ = peripheral_trust.is_bot_trusted_for_peripherals(eff_handle, bus=group_bus)
        env["GRAVBOX_PERIPHERAL_ACCESS"] = "trusted" if trusted else "internal"
    except Exception:
        pass
    try:
        p = subprocess.run(cmd, cwd=str(BASE_DIR), env=env, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        log.warning("tool script timeout: %s (>%ds)", script_name, timeout)
        return f"⏱️ 脚本 `{script_name}` 执行超时（>{timeout}s），请稍后重试。"
    except Exception as exc:
        log.warning("tool script error (%s): %s", script_name, exc)
        return f"脚本 `{script_name}` 执行异常：{exc}"
    out = (p.stdout or "").strip()
    err = (p.stderr or "").strip()
    if p.returncode != 0:
        return f"脚本执行失败 (rc={p.returncode}):\n{err or out}"
    return out or "（无输出）"
