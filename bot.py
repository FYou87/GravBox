#!/usr/bin/env python3
"""
24/7 Feishu <-> Antigravity CLI (agy) Multi-User Long-Connection Bot Daemon

Security & isolation model:
- Owner private chat (p2p): runs in BASE_DIR with full admin commands, personal memory,
  and optional Owner-only custom command plugins (`custom_commands.py`).
- Guest private chat (p2p): physically isolated workspace under `<SPACES_DIR>/users/<open_id>/`,
  executed as low-privilege user `agy-guest` inside a strict `systemd-run` mount/cgroup sandbox.
- Group chat (group): physically isolated workspace under `<SPACES_DIR>/groups/<chat_id>/`,
  shared conversation per group with sender identity injected, ALWAYS downgraded to `agy-guest`
  sandbox (even when Owner speaks in the group).
"""

import collections
from dataclasses import dataclass
import datetime
import importlib.util
import json
import logging
import os
try:
    import pwd
except ImportError:  # pragma: no cover (non-Unix dev hosts)
    pwd = None  # type: ignore[assignment]
import re
import signal
import shutil
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path

import lark_oapi as lark
from lark_oapi.api.contact.v3 import GetUserRequest
from lark_oapi.api.im.v1 import (
    CreateFileRequest,
    CreateFileRequestBody,
    CreateImageRequest,
    CreateImageRequestBody,
    CreateMessageRequest,
    CreateMessageRequestBody,
    CreateMessageReactionRequest,
    CreateMessageReactionRequestBody,
    DeleteMessageReactionRequest,
    Emoji,
    GetMessageResourceRequest,
    P2ImMessageReceiveV1,
    ReplyMessageRequest,
    ReplyMessageRequestBody,
)

BASE_DIR = Path(os.environ.get("FEISHU_AGY_BASE_DIR", str(Path(__file__).resolve().parent)))
SPACES_DIR = Path(os.environ.get("FEISHU_AGY_SPACES_DIR", "/opt/feishu-agy-spaces"))
USERS_SPACES_DIR = SPACES_DIR / "users"
GROUPS_SPACES_DIR = SPACES_DIR / "groups"


def _resolve_default_config_path() -> Path:
    env_cfg = os.environ.get("FEISHU_AGY_CONFIG", "").strip()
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
SYSTEMD_RUN_BIN = os.environ.get("SYSTEMD_RUN_BIN", "/usr/bin/systemd-run")

GUEST_USER = os.environ.get("GUEST_USER", "agy-guest")
GUEST_GROUP = os.environ.get("GUEST_GROUP", "agy-guest")
GUEST_HOME = os.environ.get("GUEST_HOME", "/home/agy-guest")
GUEST_MEMORY_MAX = os.environ.get("GUEST_MEMORY_MAX", "2048M")
GUEST_CPU_QUOTA = os.environ.get("GUEST_CPU_QUOTA", "150%")
GUEST_TASKS_MAX = os.environ.get("GUEST_TASKS_MAX", "256")
GUEST_MAX_CONCURRENT = int(os.environ.get("GUEST_MAX_CONCURRENT", "4"))
GUEST_BG_MAX_CONCURRENT = int(os.environ.get("GUEST_BG_MAX_CONCURRENT", "3"))

AGY_TIMEOUT_SECS = int(os.environ.get("AGY_TIMEOUT_SECS", "600"))
BG_TASK_TIMEOUT_SECS = int(os.environ.get("BG_TASK_TIMEOUT_SECS", "900"))
BG_MAX_PER_SESSION = int(os.environ.get("BG_MAX_PER_SESSION", "2"))
PROGRESS_HINT_SECS = int(os.environ.get("PROGRESS_HINT_SECS", "90"))
MAX_CARD_CHARS = 3600
CONTACT_CACHE_TTL_SECS = 24 * 3600
MODEL_CATALOG_TTL_SECS = 3600

# Minimal fallback if `agy models` cannot be queried at startup.
# At runtime, `get_available_models()` dynamically discovers all models from `agy models`.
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
)

OWNER_IMAGE_ALLOWED_ROOTS = (f"{BASE_DIR}/", f"{Path.home()}/.gemini/", "/tmp/")
OWNER_FILE_ALLOWED_ROOTS = (f"{BASE_DIR}/media/", "/tmp/")

# Backward-compatible aliases
IMAGE_ALLOWED_ROOTS = OWNER_IMAGE_ALLOWED_ROOTS
FILE_ALLOWED_ROOTS = OWNER_FILE_ALLOWED_ROOTS
AGY_BIN = OWNER_AGY_BIN

OWNER_ONLY_CMDS = {
    "/status",
    "/users",
    "/alias",
    "/block",
    "/unblock",
    "/blockgroup",
    "/unblockgroup",
    "/resetuser",
    "/setmodel",
}

_custom_plugin_loaded: bool = False
_custom_plugin_mod = None
_custom_plugin_lock = threading.Lock()


def _load_custom_plugin():
    """Optionally load `<BASE_DIR>/custom_commands.py` for Owner-only custom slash commands."""
    global _custom_plugin_loaded, _custom_plugin_mod
    if _custom_plugin_loaded:
        return _custom_plugin_mod
    with _custom_plugin_lock:
        if _custom_plugin_loaded:
            return _custom_plugin_mod
        _custom_plugin_loaded = True
        plugin_path = BASE_DIR / "custom_commands.py"
        if not plugin_path.is_file():
            return None
        try:
            spec = importlib.util.spec_from_file_location("feishu_agy_custom_commands", str(plugin_path))
            if spec and spec.loader:
                mod = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(mod)
                extra_cmds = getattr(mod, "OWNER_COMMANDS", None) or ()
                for c in extra_cmds:
                    if isinstance(c, str) and c.startswith("/"):
                        OWNER_ONLY_CMDS.add(c.lower())
                _custom_plugin_mod = mod
                log.info("Loaded custom_commands.py (%d owner commands)", len(extra_cmds))
        except Exception as exc:
            log.warning("Failed to load custom_commands.py: %s", exc)
        return _custom_plugin_mod

GUEST_P2P_GEMINI_TEMPLATE = """# 飞书 AI 助手工作规范（个人独立空间）

你是一个直接、靠谱、简洁、实事求是的中文 AI 助手，通过飞书私聊与当前用户对话。

## 工作空间与长期记忆
- 你当前的工作目录是该用户的**专属隔离目录**，包含：
  - `./MEMORY.md`：该用户的长期记忆文件。
  - `./media/inbox/`：用户通过飞书发来的图片或文件会下载到这里，收到提示时请先用 `read_file` 查看再回答。
  - `./media/out/`：如果你需要生成图片、图表或文件发回给用户，请保存到 `./media/out/`，并在回复末尾用 `[[IMAGE:<绝对路径>]]` 或 `[[FILE:<绝对路径>]]` 标记（系统会自动上传并发送到飞书）。
- 当用户表达偏好、背景信息或明确要求「记住某件事」时，请精炼更新 `./MEMORY.md`，避免冗长堆砌；必要时先读取 `./MEMORY.md` 保持连贯性。

## 长任务与子 Agent 协作规范
- **不卡主聊天（外层后台子 Agent 派发）**：遇到明显耗时较长（预计 >1 分钟）的重任务——如完整项目开发、3D 建模/渲染、批量文档处理、多维度深度调研——不要在主对话里同步硬跑阻塞聊天。先用 1~2 句简短回复确认已接单并说明会后台执行，然后在回复末尾附一行：
  `[[SUBAGENT:这里写给后台子 Agent 的完整清晰任务指令（含交付物保存到 ./media/out/ 并附 [[FILE:...]] / [[IMAGE:...]] 的要求）]]`
  系统会自动剥离标记并在后台异步拉起子 Agent，期间用户可继续正常聊天，完成后自动推送结果。普通问答和几十秒内可完成的任务直接回答，不要小题大做。
- **内部子 Agent 拆分（`invoke_subagent`）**：当你在后台子 Agent（或复杂单轮）中执行多文件、多步骤、多角度调研任务时，优先使用内置 `invoke_subagent` 将独立子任务并行或隔离拆解（轻量查阅/搜索可用 `flash`），完成后统一汇总交付成品。

## 边界与原则
- 严格仅在当前工作目录内读写文件，不访问系统目录、宿主机配置或任何凭据路径。
- 回答简洁直给、实事求是，不确定时直接说明，不编造事实。
"""

GUEST_P2P_MEMORY_TEMPLATE = """# 长期记忆

（记录用户的称呼、偏好、常用背景和重要约定，保持精炼。）
"""

GROUP_GEMINI_TEMPLATE = """# 飞书群聊 AI 助手工作规范（群独立空间）

你是一个直接、靠谱、简洁、实事求是的中文 AI 助手，在当前飞书群聊中协助多位群成员。

## 群聊多发言人规则
- 本群所有成员共用当前上下文；**每条用户消息开头都会标注发送者身份**，格式为：
  `[群消息 | 发送者: <昵称或标识> | id=<短ID>]`
- 回复时务必看清是谁在说话，准确区分不同成员的观点、需求和任务，不要把 A 成员说的话张冠李戴到 B 成员身上。
- 需要点名回应或区分任务归属时，直接称呼对方昵称。

## 工作空间与群记忆
- 当前目录是本群的**专属隔离目录**，包含：
  - `./MEMORY.md`：本群共享的长期记忆（按成员或主题分点记录群共识、分工、项目背景与偏好，务必标清对应成员）。
  - `./media/inbox/`：群成员随消息发来的图片或文件，请先用 `read_file` 查看再回答。
  - `./media/out/`：若需回传生成的图片或文件，保存到 `./media/out/` 并在回复末尾附加 `[[IMAGE:<绝对路径>]]` 或 `[[FILE:<绝对路径>]]`。

## 长任务与子 Agent 协作规范
- **不卡群聊（外层后台子 Agent）**：遇到耗时 >1 分钟的重任务（完整代码编写、3D 建模、深度调研、批量生成文档），先简短回复已派给后台执行并在末尾附一行 `[[SUBAGENT:<完整任务指令，含输出保存到 ./media/out/ 并带 [[FILE:...]] / [[IMAGE:...]]>]]`，避免阻塞群内其他成员对话。
- **内部拆解（`invoke_subagent`）**：在后台子 Agent 或复杂任务中主动调用 `invoke_subagent` 拆分多模块工作，完成后汇总结果发群。

## 边界与原则
- 严格仅在当前群工作目录内读写文件，不访问系统目录、宿主机配置或任何凭据路径。
- 回答简洁克制、不刷屏、不编造事实。
"""

GROUP_MEMORY_TEMPLATE = """# 群聊长期记忆

（记录本群背景、成员分工与重要约定，涉及具体人员时请标明昵称/ID。）
"""

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    stream=sys.stdout,
)
log = logging.getLogger("feishu-agy")

# Global state
_cfg_lock = threading.Lock()
_sessions_lock = threading.Lock()
_acl_lock = threading.Lock()
_seen_lock = threading.Lock()
_chat_locks_guard = threading.Lock()
_workspace_lock = threading.Lock()
_guest_units_lock = threading.Lock()
_models_lock = threading.Lock()
_bg_tasks_lock = threading.Lock()
_guest_semaphore = threading.Semaphore(GUEST_MAX_CONCURRENT)
_guest_bg_semaphore = threading.Semaphore(GUEST_BG_MAX_CONCURRENT)

_seen_msg_ids: collections.deque[str] = collections.deque(maxlen=600)
_seen_msg_set: set[str] = set()
_chat_locks: dict[str, threading.Lock] = {}
_active_guest_units: set[str] = set()
_models_cache: tuple[float, list[tuple[str, str]]] = (0.0, [])
_bg_tasks: dict[str, "BackgroundTask"] = {}
_SUBAGENT_MARKER_RE = re.compile(r"\[\[SUBAGENT:(.*?)\]\]", re.DOTALL)
_api_client: lark.Client | None = None
_cfg: dict = {}
_started_at = time.time()
_bot_open_id: str = ""
_bot_name: str = ""
_contact_api_disabled: bool = False
_guest_uid_gid: tuple[int, int] | None = None
_resolved_reactions: dict[str, str] = {}

READ_REACTION_CANDIDATES = ("Typing", "OnIt", "Get", "OK", "THUMBSUP")
DONE_REACTION_CANDIDATES = ("DONE", "OK", "THUMBSUP")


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


def _now_str() -> str:
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _safe_space_id(raw_id: str, prefix: str) -> str:
    """Strictly sanitize an open_id or chat_id for use as a single directory name."""
    s = (raw_id or "").strip()
    if re.fullmatch(r"[A-Za-z0-9_-]{4,80}", s):
        return s
    cleaned = re.sub(r"[^A-Za-z0-9_-]", "_", s)[:40] or prefix
    import hashlib

    digest = hashlib.sha256(s.encode("utf-8")).hexdigest()[:12]
    return f"{cleaned}_{digest}"


def _short_id(raw_id: str) -> str:
    s = (raw_id or "").strip()
    return s[-6:] if len(s) >= 6 else (s or "unknown")


def _get_guest_uid_gid() -> tuple[int, int]:
    global _guest_uid_gid
    if _guest_uid_gid is not None:
        return _guest_uid_gid
    if pwd is None:
        raise RuntimeError("pwd module unavailable on this OS")
    pw = pwd.getpwnam(GUEST_USER)
    _guest_uid_gid = (pw.pw_uid, pw.pw_gid)
    return _guest_uid_gid


def load_config() -> dict:
    data: dict = {}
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

    if not data.get("app_id") or not data.get("app_secret"):
        raise ValueError("Config must contain non-empty app_id and app_secret")
    return data


def save_config(data: dict) -> None:
    tmp = CONFIG_PATH.with_suffix(".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.chmod(tmp, 0o600)
    os.replace(tmp, CONFIG_PATH)
    os.chmod(CONFIG_PATH, 0o600)


def load_sessions() -> dict:
    if not SESSIONS_PATH.is_file():
        return {}
    try:
        with open(SESSIONS_PATH, encoding="utf-8") as f:
            data = json.load(f)
            return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def save_sessions(sessions: dict) -> None:
    tmp = SESSIONS_PATH.with_suffix(".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(sessions, f, ensure_ascii=False, indent=2)
    os.chmod(tmp, 0o600)
    os.replace(tmp, SESSIONS_PATH)
    os.chmod(SESSIONS_PATH, 0o600)


def load_acl() -> dict:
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


def get_available_models(force_refresh: bool = False) -> list[tuple[str, str]]:
    """Fetch live model list from `agy models` (cached 1h), falling back to DEFAULT_MODEL_CATALOG."""
    global _models_cache
    now = time.time()
    with _models_lock:
        ts, cached = _models_cache
        if not force_refresh and cached and (now - ts) < MODEL_CATALOG_TTL_SECS:
            return list(cached)

    parsed: list[tuple[str, str]] = []
    bin_path = OWNER_AGY_BIN if os.path.isfile(OWNER_AGY_BIN) else GUEST_AGY_BIN
    if os.path.isfile(bin_path):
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
            log.debug("get_available_models fallback: %s", exc)

    result = parsed or list(DEFAULT_MODEL_CATALOG)
    with _models_lock:
        _models_cache = (now, result)
    return list(result)


def resolve_model_choice(query: str, catalog: list[tuple[str, str]]) -> tuple[str | None, str | None, str]:
    """Resolve a user model query (number, exact ID, fuzzy keyword, or default)."""
    q = (query or "").strip()
    if not q:
        return None, None, "缺少模型参数。"
    low = q.lower()
    if low in ("default", "reset", "默认", "clear", "auto"):
        return "", "系统默认", ""

    if q.isdigit():
        idx = int(q)
        if 1 <= idx <= len(catalog):
            mid, label = catalog[idx - 1]
            return mid, label, ""
        return None, None, f"编号超出范围（请输入 `1~{len(catalog)}` 或模型 ID）。"

    for mid, label in catalog:
        if mid.lower() == low:
            return mid, label, ""

    norm_q = re.sub(r"[\s_()\-]+", "", low)
    matches = [
        (mid, label)
        for mid, label in catalog
        if low in mid.lower()
        or low in label.lower()
        or (norm_q and (norm_q in re.sub(r"[\s_()\-]+", "", mid.lower()) or norm_q in re.sub(r"[\s_()\-]+", "", label.lower())))
    ]
    if len(matches) == 1:
        return matches[0][0], matches[0][1], ""
    if len(matches) > 1:
        opts = "\n".join(f"- `{m}`（{lbl}）" for m, lbl in matches[:8])
        return None, None, f"匹配到多个模型，请用编号或更完整名称指定：\n{opts}"
    return None, None, f"未找到模型 `{q}`，发送 `/model` 查看完整列表与编号。"


def get_session_model(ctx: RequestContext) -> str | None:
    """Resolve effective model for this session_key: per-session override > config default > CLI default."""
    with _acl_lock:
        acl = load_acl()
        override = str((acl.get("models") or {}).get(ctx.session_key) or "").strip()
    if override:
        return override
    if ctx.is_owner_p2p:
        m = _cfg.get("model")
    else:
        m = _cfg.get("guest_model") or _cfg.get("model")
    return str(m).strip() if m else None


def set_session_model(session_key: str, model_id: str) -> None:
    with _acl_lock:
        acl = load_acl()
        models = acl.setdefault("models", {})
        if model_id:
            models[session_key] = model_id
        else:
            models.pop(session_key, None)
        save_acl(acl)


def save_acl(data: dict) -> None:
    tmp = ACL_PATH.with_suffix(".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.chmod(tmp, 0o600)
    os.replace(tmp, ACL_PATH)
    os.chmod(ACL_PATH, 0o600)


def get_session_lock(session_key: str) -> threading.Lock:
    with _chat_locks_guard:
        if session_key not in _chat_locks:
            _chat_locks[session_key] = threading.Lock()
        return _chat_locks[session_key]


def mark_seen(msg_id: str) -> bool:
    """Returns True if msg_id is new, False if already seen."""
    with _seen_lock:
        if msg_id in _seen_msg_set:
            return False
        if len(_seen_msg_ids) == _seen_msg_ids.maxlen:
            old = _seen_msg_ids.popleft()
            _seen_msg_set.discard(old)
        _seen_msg_ids.append(msg_id)
        _seen_msg_set.add(msg_id)
        return True


def get_owner_open_ids() -> set[str]:
    with _cfg_lock:
        owners = _cfg.get("owner_open_ids") or _cfg.get("allowed_open_ids") or []
        return {str(x).strip() for x in owners if str(x).strip()}


def is_owner_user(open_id: str, chat_type: str = "p2p") -> bool:
    """Check if open_id is an Owner. Auto-binds ONLY if no owner exists yet on a p2p message."""
    if not open_id:
        return False
    with _cfg_lock:
        owners = _cfg.get("owner_open_ids") or _cfg.get("allowed_open_ids") or []
        if not owners and chat_type == "p2p":
            _cfg["owner_open_ids"] = [open_id]
            if CONFIG_PATH.is_file():
                try:
                    save_config(_cfg)
                    log.info("Auto-bound sole owner open_id=%s...", open_id[:10])
                except Exception as exc:
                    log.warning("Failed to persist owner open_id: %s", exc)
            else:
                log.info("Auto-bound in-memory sole owner open_id=%s... (set FEISHU_OWNER_OPEN_IDS to persist)", open_id[:10])
            return True
        return open_id in owners


def fetch_bot_info() -> None:
    """Fetch this bot's own open_id & name via Feishu bot/v3/info so group @mentions are matched accurately."""
    global _bot_open_id, _bot_name
    if not _api_client:
        return
    try:
        req = (
            lark.BaseRequest.builder()
            .http_method(lark.HttpMethod.GET)
            .uri("/open-apis/bot/v3/info/")
            .token_types({lark.AccessTokenType.TENANT})
            .build()
        )
        resp = _api_client.request(req)
        if resp and resp.success() and resp.raw and resp.raw.content:
            payload = json.loads(resp.raw.content.decode("utf-8"))
            bot = payload.get("bot") or {}
            _bot_open_id = str(bot.get("open_id") or "").strip()
            _bot_name = str(bot.get("app_name") or "").strip()
            log.info("Bot identity loaded: name=%s open_id=%s...", _bot_name, _bot_open_id[:10])
        else:
            log.warning("fetch_bot_info unsuccessful: code=%s msg=%s", getattr(resp, "code", "?"), getattr(resp, "msg", "?"))
    except Exception as exc:
        log.warning("fetch_bot_info error (non-fatal): %s", exc)


def _fetch_feishu_user_name(open_id: str) -> str | None:
    """Best-effort lookup of Feishu display name via contact.v3.user.get; disables cleanly if scope missing."""
    global _contact_api_disabled
    if _contact_api_disabled or not _api_client or not open_id:
        return None
    try:
        req = (
            GetUserRequest.builder()
            .user_id(open_id)
            .user_id_type("open_id")
            .build()
        )
        resp = _api_client.contact.v3.user.get(req)
        if resp.success() and resp.data and resp.data.user and resp.data.user.name:
            return str(resp.data.user.name).strip()
        code = getattr(resp, "code", None)
        # 99991672 / 99991663 / 40003 etc. indicate missing contact scope
        if code in (99991672, 99991663, 99991668, 40003, 40004):
            _contact_api_disabled = True
            log.info("Feishu contact API scope unavailable (code=%s); using alias/id fallback for sender labels.", code)
        else:
            log.debug("contact.v3.user.get non-success open_id=%s code=%s msg=%s", open_id[:10], code, getattr(resp, "msg", ""))
    except Exception as exc:
        log.debug("contact.v3.user.get error: %s", exc)
    return None


def resolve_and_record_acl(
    open_id: str,
    chat_id: str,
    chat_type: str,
    is_owner: bool,
    workspace_dir: Path,
) -> tuple[bool, str]:
    """
    Record/update user & group metadata in users_acl.json, check blocklists,
    and return (allowed, sender_display_label).
    """
    now = _now_str()
    now_ts = int(time.time())
    need_name_lookup = False

    with _acl_lock:
        acl = load_acl()
        users = acl["users"]
        groups = acl["groups"]

        u = users.get(open_id)
        if not isinstance(u, dict):
            u = {
                "alias": "",
                "feishu_name": "",
                "feishu_name_ts": 0,
                "role": "owner" if is_owner else "guest",
                "blocked": False,
                "first_seen": now,
                "last_seen": now,
                "msg_count": 0,
                "workspace": str(BASE_DIR if is_owner else (USERS_SPACES_DIR / _safe_space_id(open_id, "user"))),
            }
            users[open_id] = u
        else:
            u["role"] = "owner" if is_owner else "guest"
            if is_owner:
                u["blocked"] = False
                u["workspace"] = str(BASE_DIR)

        if not is_owner and u.get("blocked"):
            save_acl(acl)
            return False, ""

        if chat_type == "group":
            g = groups.get(chat_id)
            if not isinstance(g, dict):
                g = {
                    "title": "",
                    "blocked": False,
                    "first_seen": now,
                    "last_seen": now,
                    "msg_count": 0,
                    "workspace": str(workspace_dir),
                }
                groups[chat_id] = g
            if g.get("blocked"):
                save_acl(acl)
                return False, ""
            g["last_seen"] = now
            g["msg_count"] = int(g.get("msg_count", 0)) + 1
            g["workspace"] = str(workspace_dir)

        u["last_seen"] = now
        u["msg_count"] = int(u.get("msg_count", 0)) + 1

        alias = str(u.get("alias") or "").strip()
        cached_name = str(u.get("feishu_name") or "").strip()
        cached_ts = int(u.get("feishu_name_ts") or 0)
        if not alias and (not cached_name or (now_ts - cached_ts) > CONTACT_CACHE_TTL_SECS):
            need_name_lookup = True
        save_acl(acl)

    fetched_name = ""
    if need_name_lookup:
        fn = _fetch_feishu_user_name(open_id)
        if fn:
            fetched_name = fn
            with _acl_lock:
                acl = load_acl()
                if open_id in acl["users"]:
                    acl["users"][open_id]["feishu_name"] = fn
                    acl["users"][open_id]["feishu_name_ts"] = now_ts
                    save_acl(acl)

    label = alias or fetched_name or cached_name or f"用户_{_short_id(open_id)}"
    return True, label


def ensure_isolated_workspace(workspace_dir: Path, is_group: bool) -> None:
    """Create and seed an isolated guest/group workspace owned by agy-guest:agy-guest (0700)."""
    uid, gid = _get_guest_uid_gid()

    with _workspace_lock:
        # Ensure parent roots exist with root:root 0711 (traverse-only)
        for parent in (SPACES_DIR, USERS_SPACES_DIR, GROUPS_SPACES_DIR):
            parent.mkdir(parents=True, exist_ok=True)
            try:
                os.chmod(parent, 0o711)
            except Exception:
                pass

        inbox_dir = workspace_dir / "media" / "inbox"
        out_dir = workspace_dir / "media" / "out"
        for d in (workspace_dir, workspace_dir / "media", inbox_dir, out_dir):
            if d.is_symlink():
                raise RuntimeError(f"Refusing symlink workspace dir: {d}")
            d.mkdir(parents=True, exist_ok=True)
            os.chown(d, uid, gid)
            os.chmod(d, 0o700)

        gemini_md = workspace_dir / "GEMINI.md"
        if not gemini_md.exists():
            gemini_md.write_text(
                GROUP_GEMINI_TEMPLATE if is_group else GUEST_P2P_GEMINI_TEMPLATE,
                encoding="utf-8",
            )
            os.chown(gemini_md, uid, gid)
            os.chmod(gemini_md, 0o600)

        memory_md = workspace_dir / "MEMORY.md"
        if not memory_md.exists():
            memory_md.write_text(
                GROUP_MEMORY_TEMPLATE if is_group else GUEST_P2P_MEMORY_TEMPLATE,
                encoding="utf-8",
            )
            os.chown(memory_md, uid, gid)
            os.chmod(memory_md, 0o600)


def build_request_context(chat_id: str, chat_type: str, open_id: str) -> tuple[bool, RequestContext | None]:
    """
    Build routing & security context for an incoming Feishu message.
    Returns (allowed, RequestContext).
    CRITICAL: Group chats ALWAYS run in low-privilege `agy-guest` mode, even when Owner speaks.
    """
    ctype = (chat_type or "").strip().lower()
    if ctype not in ("p2p", "group"):
        log.warning("Ignored unsupported chat_type=%r chat=%s", chat_type, chat_id[:10])
        return False, None

    owner_flag = is_owner_user(open_id, chat_type=ctype)
    is_owner_p2p = (ctype == "p2p") and owner_flag

    if is_owner_p2p:
        workspace_dir = BASE_DIR
        inbox_dir = BASE_DIR / "media" / "inbox"
        out_dir = BASE_DIR / "media"
        session_key = f"p2p:{open_id}:{chat_id}"
        legacy_key: str | None = chat_id
        with _cfg_lock:
            extra_img = tuple(_cfg.get("owner_image_roots") or ())
            extra_file = tuple(_cfg.get("owner_file_roots") or ())
        img_roots = OWNER_IMAGE_ALLOWED_ROOTS + extra_img
        file_roots = OWNER_FILE_ALLOWED_ROOTS + extra_file
    elif ctype == "p2p":
        safe_uid = _safe_space_id(open_id, "user")
        workspace_dir = USERS_SPACES_DIR / safe_uid
        inbox_dir = workspace_dir / "media" / "inbox"
        out_dir = workspace_dir / "media" / "out"
        session_key = f"p2p:{open_id}:{chat_id}"
        legacy_key = None
        ws_root = str(workspace_dir.resolve()) + "/"
        img_roots = (ws_root,)
        file_roots = (ws_root,)
    else:
        # Group chat: ALWAYS isolated low-privilege shared group workspace
        safe_cid = _safe_space_id(chat_id, "group")
        workspace_dir = GROUPS_SPACES_DIR / safe_cid
        inbox_dir = workspace_dir / "media" / "inbox"
        out_dir = workspace_dir / "media" / "out"
        session_key = f"group:{chat_id}"
        legacy_key = None
        ws_root = str(workspace_dir.resolve()) + "/"
        img_roots = (ws_root,)
        file_roots = (ws_root,)

    allowed, sender_label = resolve_and_record_acl(
        open_id=open_id,
        chat_id=chat_id,
        chat_type=ctype,
        is_owner=owner_flag,
        workspace_dir=workspace_dir,
    )
    if not allowed:
        return False, None

    if not is_owner_p2p:
        ensure_isolated_workspace(workspace_dir, is_group=(ctype == "group"))

    return True, RequestContext(
        chat_id=chat_id,
        chat_type=ctype,
        sender_open_id=open_id,
        sender_label=sender_label,
        is_owner_p2p=is_owner_p2p,
        session_key=session_key,
        legacy_session_key=legacy_key,
        workspace_dir=workspace_dir,
        inbox_dir=inbox_dir,
        out_dir=out_dir,
        image_allowed_roots=img_roots,
        file_allowed_roots=file_roots,
    )


def add_reaction(
    message_id: str,
    emoji_type: str = "Typing",
    fallbacks: tuple[str, ...] = (),
) -> str | None:
    """Attach a Feishu reaction emoji to a message. Returns reaction_id on success, else None."""
    if not _api_client or not message_id:
        return None
    cached = _resolved_reactions.get(emoji_type)
    candidates: list[str] = []
    for cand in (cached, emoji_type, *fallbacks):
        if cand and cand not in candidates:
            candidates.append(cand)

    for cand in candidates:
        try:
            req = (
                CreateMessageReactionRequest.builder()
                .message_id(message_id)
                .request_body(
                    CreateMessageReactionRequestBody.builder()
                    .reaction_type(Emoji.builder().emoji_type(cand).build())
                    .build()
                )
                .build()
            )
            resp = _api_client.im.v1.message_reaction.create(req)
            if resp.success():
                _resolved_reactions[emoji_type] = cand
                rid = getattr(getattr(resp, "data", None), "reaction_id", None)
                return str(rid or "")
            code = getattr(resp, "code", None)
            msg = getattr(resp, "msg", "")
            if code == 231001:
                log.debug("reaction emoji_type=%s invalid (231001), trying fallback", cand)
                continue
            log.warning("add_reaction failed emoji=%s code=%s msg=%s", cand, code, msg)
            return None
        except Exception as exc:
            log.warning("add_reaction error emoji=%s: %s", cand, exc)
            return None
    return None


def delete_reaction(message_id: str, reaction_id: str | None) -> None:
    """Remove a previously added Feishu reaction emoji."""
    if not _api_client or not message_id or not reaction_id:
        return
    try:
        req = (
            DeleteMessageReactionRequest.builder()
            .message_id(message_id)
            .reaction_id(reaction_id)
            .build()
        )
        resp = _api_client.im.v1.message_reaction.delete(req)
        if not resp.success():
            log.debug("delete_reaction non-success code=%s msg=%s", getattr(resp, "code", None), getattr(resp, "msg", ""))
    except Exception as exc:
        log.debug("delete_reaction ignored: %s", exc)


def split_chunks(text: str, limit: int = MAX_CARD_CHARS) -> list[str]:
    text = (text or "").strip()
    if not text:
        return ["（无输出内容）"]
    if len(text) <= limit:
        return [text]
    chunks: list[str] = []
    cur = ""
    for para in text.split("\n"):
        cand = f"{cur}\n{para}" if cur else para
        if len(cand) <= limit:
            cur = cand
        else:
            if cur:
                chunks.append(cur)
            while len(para) > limit:
                chunks.append(para[:limit])
                para = para[limit:]
            cur = para
    if cur:
        chunks.append(cur)
    return chunks


def build_card_json(md_text: str, title: str | None = None, template: str = "blue") -> str:
    card: dict = {
        "schema": "2.0",
        "config": {"wide_screen_mode": True},
        "body": {
            "elements": [
                {"tag": "markdown", "content": md_text},
            ]
        },
    }
    if title:
        card["header"] = {
            "title": {"tag": "plain_text", "content": title},
            "template": template,
        }
    return json.dumps(card, ensure_ascii=False)


IMAGE_ALLOWED_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".gif"}
MAX_IMAGE_BYTES = 10 * 1024 * 1024
MAX_IMAGES_PER_REPLY = 5

_IMG_MARKER_RE = re.compile(r"\[\[IMAGE:([^\]]+)\]\]")
_MD_LOCAL_IMG_RE = re.compile(
    r"!\[[^\]]*\]\(((?:file://)?/(?:opt/feishu-agy(?:-spaces)?|root/\.gemini|tmp)/[^\)\s]+)\)"
)


def _is_under_allowed_roots(resolved_path: Path, allowed_roots: tuple[str, ...]) -> bool:
    for root in allowed_roots:
        try:
            root_path = Path(root).resolve()
            if resolved_path.is_relative_to(root_path):
                return True
        except Exception:
            continue
    return False


def _normalize_image_path(
    raw: str,
    allowed_roots: tuple[str, ...] = OWNER_IMAGE_ALLOWED_ROOTS,
    require_no_symlink: bool = False,
    require_uid: int | None = None,
    base_dir: Path | None = None,
) -> str | None:
    s = (raw or "").strip()
    if s.startswith("file://"):
        s = s[7:]
    try:
        raw_p = Path(s)
        if not raw_p.is_absolute() and base_dir is not None:
            raw_p = base_dir / raw_p
        if require_no_symlink and raw_p.is_symlink():
            return None
        p = raw_p.resolve(strict=True)
    except Exception:
        return None
    if not p.is_file():
        return None
    if p.suffix.lower() not in IMAGE_ALLOWED_EXTS:
        return None
    if not _is_under_allowed_roots(p, allowed_roots):
        return None
    if require_uid is not None:
        try:
            if p.stat().st_uid != require_uid:
                return None
        except Exception:
            return None
    return str(p)


def extract_images(
    text: str,
    allowed_roots: tuple[str, ...] = OWNER_IMAGE_ALLOWED_ROOTS,
    require_no_symlink: bool = False,
    require_uid: int | None = None,
    base_dir: Path | None = None,
) -> tuple[str, list[str]]:
    """Extract existing local image paths from [[IMAGE:/path]] or ![alt](/path) syntax within allowed_roots."""
    if not text:
        return "", []
    found: list[str] = []
    seen: set[str] = set()

    def _collect(match: re.Match) -> str:
        norm = _normalize_image_path(
            match.group(1),
            allowed_roots=allowed_roots,
            require_no_symlink=require_no_symlink,
            require_uid=require_uid,
            base_dir=base_dir,
        )
        if not norm:
            return match.group(0)
        if norm not in seen and len(found) < MAX_IMAGES_PER_REPLY:
            seen.add(norm)
            found.append(norm)
        return ""

    cleaned = _IMG_MARKER_RE.sub(_collect, text)
    cleaned = _MD_LOCAL_IMG_RE.sub(_collect, cleaned)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned).strip()
    return cleaned, found


def upload_image(
    image_path: str,
    allowed_roots: tuple[str, ...] = OWNER_IMAGE_ALLOWED_ROOTS,
    require_no_symlink: bool = False,
    require_uid: int | None = None,
    base_dir: Path | None = None,
) -> tuple[str | None, str]:
    if not _api_client:
        return None, "api client not initialized"
    try:
        norm = _normalize_image_path(
            image_path,
            allowed_roots=allowed_roots,
            require_no_symlink=require_no_symlink,
            require_uid=require_uid,
            base_dir=base_dir,
        )
        if not norm:
            return None, f"invalid or disallowed image path: {image_path}"
        p = Path(norm)
        size = p.stat().st_size
        if size <= 0 or size > MAX_IMAGE_BYTES:
            return None, f"image size invalid ({size} bytes)"
        with open(p, "rb") as f:
            req = (
                CreateImageRequest.builder()
                .request_body(
                    CreateImageRequestBody.builder()
                    .image_type("message")
                    .image(f)
                    .build()
                )
                .build()
            )
            resp = _api_client.im.v1.image.create(req)
        if not resp.success() or not resp.data or not resp.data.image_key:
            err = f"code={resp.code} msg={resp.msg}"
            log.warning("upload_image failed (%s): %s", p.name, err)
            return None, err
        return resp.data.image_key, ""
    except Exception as exc:
        log.warning("upload_image error (%s): %s", image_path, exc)
        return None, str(exc)


def send_image(chat_id: str, image_key: str, reply_to_msg_id: str = "") -> tuple[bool, str]:
    if not _api_client or not image_key:
        return False, "missing client or image_key"
    content = json.dumps({"image_key": image_key}, ensure_ascii=False)
    try:
        if reply_to_msg_id:
            req = (
                ReplyMessageRequest.builder()
                .message_id(reply_to_msg_id)
                .request_body(
                    ReplyMessageRequestBody.builder()
                    .msg_type("image")
                    .content(content)
                    .build()
                )
                .build()
            )
            resp = _api_client.im.v1.message.reply(req)
        else:
            req = (
                CreateMessageRequest.builder()
                .receive_id_type("chat_id")
                .request_body(
                    CreateMessageRequestBody.builder()
                    .receive_id(chat_id)
                    .msg_type("image")
                    .content(content)
                    .build()
                )
                .build()
            )
            resp = _api_client.im.v1.message.create(req)
        if not resp.success():
            err = f"code={resp.code} msg={resp.msg}"
            log.warning("send_image failed: %s", err)
            return False, err
        return True, ""
    except Exception as exc:
        log.warning("send_image error: %s", exc)
        return False, str(exc)


FILE_ALLOWED_EXTS = {
    ".zip",
    ".exe",
    ".pdf",
    ".csv",
    ".txt",
    ".md",
    ".tar",
    ".gz",
    ".png",
    ".jpg",
    ".jpeg",
    ".webp",
    ".svg",
    ".html",
    ".htm",
    ".json",
    ".docx",
    ".xlsx",
    ".pptx",
    ".py",
    ".js",
    ".ts",
    ".css",
    ".xml",
    ".yaml",
    ".yml",
}
MAX_FILE_BYTES = 30 * 1024 * 1024
MAX_FILES_PER_REPLY = 3
_FILE_MARKER_RE = re.compile(r"\[\[FILE:([^\]]+)\]\]")


def _normalize_file_path(
    raw: str,
    allowed_roots: tuple[str, ...] = OWNER_FILE_ALLOWED_ROOTS,
    require_no_symlink: bool = False,
    require_uid: int | None = None,
    base_dir: Path | None = None,
) -> str | None:
    s = (raw or "").strip()
    if s.startswith("file://"):
        s = s[7:]
    try:
        raw_p = Path(s)
        if not raw_p.is_absolute() and base_dir is not None:
            raw_p = base_dir / raw_p
        if require_no_symlink and raw_p.is_symlink():
            return None
        p = raw_p.resolve(strict=True)
    except Exception:
        return None
    if not p.is_file():
        return None
    if p.suffix.lower() not in FILE_ALLOWED_EXTS:
        return None
    if not _is_under_allowed_roots(p, allowed_roots):
        return None
    if require_uid is not None:
        try:
            if p.stat().st_uid != require_uid:
                return None
        except Exception:
            return None
    return str(p)


def extract_files(
    text: str,
    allowed_roots: tuple[str, ...] = OWNER_FILE_ALLOWED_ROOTS,
    require_no_symlink: bool = False,
    require_uid: int | None = None,
    base_dir: Path | None = None,
) -> tuple[str, list[str]]:
    if not text:
        return "", []
    found: list[str] = []
    seen: set[str] = set()

    def _collect(match: re.Match) -> str:
        norm = _normalize_file_path(
            match.group(1),
            allowed_roots=allowed_roots,
            require_no_symlink=require_no_symlink,
            require_uid=require_uid,
            base_dir=base_dir,
        )
        if not norm:
            return match.group(0)
        if norm not in seen and len(found) < MAX_FILES_PER_REPLY:
            seen.add(norm)
            found.append(norm)
        return ""

    cleaned = _FILE_MARKER_RE.sub(_collect, text)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned).strip()
    return cleaned, found


def upload_file(
    file_path: str,
    allowed_roots: tuple[str, ...] = OWNER_FILE_ALLOWED_ROOTS,
    require_no_symlink: bool = False,
    require_uid: int | None = None,
    base_dir: Path | None = None,
) -> tuple[str | None, str]:
    if not _api_client:
        return None, "api client not initialized"
    try:
        norm = _normalize_file_path(
            file_path,
            allowed_roots=allowed_roots,
            require_no_symlink=require_no_symlink,
            require_uid=require_uid,
            base_dir=base_dir,
        )
        if not norm:
            return None, f"invalid or disallowed file path: {file_path}"
        p = Path(norm)
        size = p.stat().st_size
        if size <= 0 or size > MAX_FILE_BYTES:
            return None, f"file size invalid ({size} bytes)"
        with open(p, "rb") as f:
            req = (
                CreateFileRequest.builder()
                .request_body(
                    CreateFileRequestBody.builder()
                    .file_type("stream")
                    .file_name(p.name)
                    .file(f)
                    .build()
                )
                .build()
            )
            resp = _api_client.im.v1.file.create(req)
        if not resp.success() or not resp.data or not resp.data.file_key:
            err = f"code={resp.code} msg={resp.msg}"
            log.warning("upload_file failed (%s): %s", p.name, err)
            return None, err
        return resp.data.file_key, ""
    except Exception as exc:
        log.warning("upload_file error (%s): %s", file_path, exc)
        return None, str(exc)


def send_file(chat_id: str, file_key: str, reply_to_msg_id: str = "") -> tuple[bool, str]:
    if not _api_client or not file_key:
        return False, "missing client or file_key"
    content = json.dumps({"file_key": file_key}, ensure_ascii=False)
    try:
        if reply_to_msg_id:
            req = (
                ReplyMessageRequest.builder()
                .message_id(reply_to_msg_id)
                .request_body(
                    ReplyMessageRequestBody.builder()
                    .msg_type("file")
                    .content(content)
                    .build()
                )
                .build()
            )
            resp = _api_client.im.v1.message.reply(req)
        else:
            req = (
                CreateMessageRequest.builder()
                .receive_id_type("chat_id")
                .request_body(
                    CreateMessageRequestBody.builder()
                    .receive_id(chat_id)
                    .msg_type("file")
                    .content(content)
                    .build()
                )
                .build()
            )
            resp = _api_client.im.v1.message.create(req)
        if not resp.success():
            err = f"code={resp.code} msg={resp.msg}"
            log.warning("send_file failed: %s", err)
            return False, err
        return True, ""
    except Exception as exc:
        log.warning("send_file error: %s", exc)
        return False, str(exc)


def send_reply(
    chat_id: str,
    reply_to_msg_id: str,
    text: str,
    title: str | None = None,
    template: str = "blue",
    image_allowed_roots: tuple[str, ...] = (),
    file_allowed_roots: tuple[str, ...] = (),
    strict_no_symlink: bool = True,
    require_uid: int | None = None,
    base_dir: Path | None = None,
) -> None:
    if not _api_client:
        return
    if image_allowed_roots:
        cleaned_text, image_paths = extract_images(
            text,
            allowed_roots=image_allowed_roots,
            require_no_symlink=strict_no_symlink,
            require_uid=require_uid,
            base_dir=base_dir,
        )
    else:
        cleaned_text, image_paths = text, []

    if file_allowed_roots:
        cleaned_text, file_paths = extract_files(
            cleaned_text,
            allowed_roots=file_allowed_roots,
            require_no_symlink=strict_no_symlink,
            require_uid=require_uid,
            base_dir=base_dir,
        )
    else:
        file_paths = []

    sent_text = False
    if cleaned_text or (not image_paths and not file_paths):
        chunks = split_chunks(cleaned_text)
        for idx, chunk in enumerate(chunks):
            c_title = title if idx == 0 else None
            card_content = build_card_json(chunk, title=c_title, template=template)
            ok = False
            try:
                if idx == 0 and reply_to_msg_id:
                    req = (
                        ReplyMessageRequest.builder()
                        .message_id(reply_to_msg_id)
                        .request_body(
                            ReplyMessageRequestBody.builder()
                            .msg_type("interactive")
                            .content(card_content)
                            .build()
                        )
                        .build()
                    )
                    resp = _api_client.im.v1.message.reply(req)
                    ok = resp.success()
                    if not ok:
                        log.warning("card reply failed code=%s msg=%s", resp.code, resp.msg)
                else:
                    req = (
                        CreateMessageRequest.builder()
                        .receive_id_type("chat_id")
                        .request_body(
                            CreateMessageRequestBody.builder()
                            .receive_id(chat_id)
                            .msg_type("interactive")
                            .content(card_content)
                            .build()
                        )
                        .build()
                    )
                    resp = _api_client.im.v1.message.create(req)
                    ok = resp.success()
                    if not ok:
                        log.warning("card create failed code=%s msg=%s", resp.code, resp.msg)
            except Exception as exc:
                log.warning("card send error: %s", exc)

            if not ok:
                try:
                    req = (
                        CreateMessageRequest.builder()
                        .receive_id_type("chat_id")
                        .request_body(
                            CreateMessageRequestBody.builder()
                            .receive_id(chat_id)
                            .msg_type("text")
                            .content(json.dumps({"text": chunk}, ensure_ascii=False))
                            .build()
                        )
                        .build()
                    )
                    _api_client.im.v1.message.create(req)
                except Exception as exc2:
                    log.error("plain text fallback failed: %s", exc2)
        sent_text = True

    if image_paths:
        img_errors: list[str] = []
        for idx, img_path in enumerate(image_paths):
            img_key, up_err = upload_image(
                img_path,
                allowed_roots=image_allowed_roots,
                require_no_symlink=strict_no_symlink,
                require_uid=require_uid,
            )
            if not img_key:
                img_errors.append(f"{Path(img_path).name}: {up_err}")
                continue
            reply_id = reply_to_msg_id if (not sent_text and idx == 0) else ""
            ok_img, send_err = send_image(chat_id, img_key, reply_to_msg_id=reply_id)
            if not ok_img:
                img_errors.append(f"{Path(img_path).name}: {send_err}")
        if img_errors:
            warn = "⚠️ 图片发送未成功（若提示权限不足，请在飞书开放平台开启 `im:resource` / `im:resource:upload` 权限）：\n" + "\n".join(
                f"- `{e}`" for e in img_errors
            )
            try:
                req = (
                    CreateMessageRequest.builder()
                    .receive_id_type("chat_id")
                    .request_body(
                        CreateMessageRequestBody.builder()
                        .receive_id(chat_id)
                        .msg_type("interactive")
                        .content(build_card_json(warn, title=None, template="orange"))
                        .build()
                    )
                    .build()
                )
                _api_client.im.v1.message.create(req)
            except Exception as exc3:
                log.error("image error fallback failed: %s", exc3)

    if file_paths:
        file_errors: list[str] = []
        for idx, fpath in enumerate(file_paths):
            file_key, up_err = upload_file(
                fpath,
                allowed_roots=file_allowed_roots,
                require_no_symlink=strict_no_symlink,
                require_uid=require_uid,
            )
            if not file_key:
                file_errors.append(f"{Path(fpath).name}: {up_err}")
                continue
            reply_id = reply_to_msg_id if (not sent_text and not image_paths and idx == 0) else ""
            ok_f, send_err = send_file(chat_id, file_key, reply_to_msg_id=reply_id)
            if not ok_f:
                file_errors.append(f"{Path(fpath).name}: {send_err}")
        if file_errors:
            warn = "⚠️ 文件发送未成功（若提示权限不足，请检查飞书 `im:resource` 权限）：\n" + "\n".join(
                f"- `{e}`" for e in file_errors
            )
            try:
                req = (
                    CreateMessageRequest.builder()
                    .receive_id_type("chat_id")
                    .request_body(
                        CreateMessageRequestBody.builder()
                        .receive_id(chat_id)
                        .msg_type("interactive")
                        .content(build_card_json(warn, title=None, template="orange"))
                        .build()
                    )
                    .build()
                )
                _api_client.im.v1.message.create(req)
            except Exception as exc4:
                log.error("file error fallback failed: %s", exc4)


def run_tool_script(script_name: str, args: list[str] | None = None, timeout: int = 45) -> str:
    cmd = [sys.executable, str(BASE_DIR / "tools" / script_name)] + (args or [])
    try:
        p = subprocess.run(cmd, cwd=str(BASE_DIR), capture_output=True, text=True, timeout=timeout)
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


def _stop_guest_unit(unit_name: str) -> None:
    """Terminate a transient systemd-run unit cleanly so no orphan agy process remains."""
    if not unit_name:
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
        log.debug("stop unit %s ignored: %s", unit_name, exc)


def _stop_all_active_guest_units() -> None:
    with _guest_units_lock:
        units = list(_active_guest_units)
    for u in units:
        _stop_guest_unit(u)
    with _bg_tasks_lock:
        tasks = list(_bg_tasks.values())
    for t in tasks:
        if t.status in ("queued", "running"):
            t.cancelled = True
            if t.unit_name:
                _stop_guest_unit(t.unit_name)
            if t.proc and t.proc.poll() is None:
                try:
                    os.killpg(t.proc.pid, signal.SIGTERM)
                except Exception:
                    try:
                        t.proc.terminate()
                    except Exception:
                        pass


def _collect_inaccessible_paths() -> list[str]:
    """Static + configured sensitive roots always hidden from guest/group mount namespaces."""
    candidates: list[str] = list(STATIC_INACCESSIBLE_PATHS)
    env_extra = os.environ.get("FEISHU_SANDBOX_INACCESSIBLE_PATHS", "").strip()
    if env_extra:
        candidates.extend(p.strip() for p in env_extra.split(":") if p.strip())
    with _cfg_lock:
        cfg_extra = _cfg.get("sandbox_inaccessible_paths") or []
    if isinstance(cfg_extra, list):
        candidates.extend(str(p).strip() for p in cfg_extra if str(p).strip())
    deduped: list[str] = []
    for p in candidates:
        if p not in deduped and os.path.exists(p):
            deduped.append(p)
    return deduped


def build_guest_agy_cmd(
    prompt: str,
    conv_id: str | None,
    workspace_dir: Path,
    unit_name: str = "",
    model_override: str | None = None,
    timeout_secs: int | None = None,
) -> list[str]:
    """
    Construct the fail-closed systemd-run sandboxed command for guest/group agy invocation.
    Uses TemporaryFileSystem over SPACES_DIR + BindPaths for ONLY active workspace_dir so
    no sibling user/group directory (existing or created mid-flight) exists in the namespace.
    """
    ws_str = str(workspace_dir.resolve())
    spaces_str = str(SPACES_DIR.resolve())
    inaccessible = _collect_inaccessible_paths()
    eff_timeout = timeout_secs or AGY_TIMEOUT_SECS

    cmd: list[str] = [
        SYSTEMD_RUN_BIN,
        "--pipe",
        "--wait",
        "--collect",
        "--quiet",
    ]
    if unit_name:
        cmd.append(f"--unit={unit_name}")
    cmd += [
        "-p",
        f"User={GUEST_USER}",
        "-p",
        f"Group={GUEST_GROUP}",
        "-p",
        f"WorkingDirectory={ws_str}",
        "-p",
        f"Environment=HOME={GUEST_HOME}",
        "-p",
        f"Environment=USER={GUEST_USER}",
        "-p",
        f"Environment=PATH={GUEST_HOME}/.local/bin:/usr/local/bin:/usr/bin:/bin",
        "-p",
        "Environment=NO_PROXY=*",
        "-p",
        "ProtectSystem=strict",
        "-p",
        "PrivateTmp=yes",
        "-p",
        "NoNewPrivileges=yes",
        "-p",
        "ProtectKernelTunables=yes",
        "-p",
        "ProtectKernelModules=yes",
        "-p",
        "ProtectControlGroups=yes",
        "-p",
        "RestrictSUIDSGID=yes",
        "-p",
        "CapabilityBoundingSet=",
        "-p",
        f"RuntimeMaxSec={eff_timeout + 15}",
        "-p",
        f"MemoryMax={GUEST_MEMORY_MAX}",
        "-p",
        f"CPUQuota={GUEST_CPU_QUOTA}",
        "-p",
        f"TasksMax={GUEST_TASKS_MAX}",
        "-p",
        f"TemporaryFileSystem={spaces_str}:ro",
        "-p",
        f"BindPaths={ws_str}",
    ]
    for p_inacc in inaccessible:
        cmd += ["-p", f"InaccessiblePaths={p_inacc}"]
    cmd += [
        "-p",
        f"ReadWritePaths={ws_str}",
        "-p",
        f"ReadWritePaths={GUEST_HOME}",
        "--",
        GUEST_AGY_BIN,
        "-p",
        prompt,
        "--output-format",
        "json",
        "--dangerously-skip-permissions",
        "--disable-slash-commands",
        "--print-timeout",
        f"{eff_timeout}s",
    ]
    model = model_override if model_override is not None else (_cfg.get("guest_model") or _cfg.get("model"))
    if model:
        cmd += ["--model", str(model)]
    if conv_id:
        cmd += ["--conversation", conv_id]
    return cmd


def _parse_agy_output(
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
                log.error("guest agy auth error: %s", err_msg[:300])
                return False, "⚠️ AI 助手服务尚未完成账号授权，请联系管理员处理。", new_cid
            if any(
                k in low_e
                for k in (
                    "conversation not found",
                    "invalid conversation",
                    "no such conversation",
                    "conversation does not exist",
                    "unknown conversation",
                )
            ):
                return False, f"Antigravity 返回异常：{err_msg}", new_cid
            log.error("guest agy error: %s", err_msg[:300])
            return False, "⚠️ 本轮处理遇到异常，请稍后重试或发送 `/new` 开启新对话。", new_cid
        return False, f"Antigravity 返回异常：{err_msg}", new_cid

    if returncode == 0 and stdout:
        return True, stdout, conv_id

    combined = (stderr or stdout or f"rc={returncode}")[:600]
    log.error("agy failed owner=%s rc=%s stderr=%s stdout=%s", is_owner_p2p, returncode, stderr[:300], stdout[:300])
    if not is_owner_p2p:
        low_c = combined.lower()
        if any(k in low_c for k in ("not logged in", "unauthenticated", "login", "oauth", "credential")):
            return False, "⚠️ AI 助手服务尚未完成账号授权，请联系管理员处理。", conv_id
        return False, "⚠️ AI 助手调用失败，请稍后重试。", conv_id
    return False, f"Antigravity 调用失败：{combined}", conv_id


def run_agy(
    prompt: str,
    conv_id: str | None,
    ctx: RequestContext,
    model_override: str | None = None,
) -> tuple[bool, str, str | None]:
    """Invoke `agy` in headless JSON mode. Owner runs in BASE_DIR; guests/groups run in systemd-run sandbox."""
    eff_model = model_override if model_override is not None else get_session_model(ctx)
    if ctx.is_owner_p2p:
        cmd = [
            OWNER_AGY_BIN,
            "-p",
            prompt,
            "--output-format",
            "json",
            "--dangerously-skip-permissions",
            "--print-timeout",
            f"{AGY_TIMEOUT_SECS}s",
        ]
        if eff_model:
            cmd += ["--model", str(eff_model)]
        if conv_id:
            cmd += ["--conversation", conv_id]

        env = os.environ.copy()
        owner_home = str(Path.home())
        env.setdefault("HOME", owner_home)
        env["PATH"] = f"{owner_home}/.local/bin:{env.get('PATH', '')}"
        env["NO_PROXY"] = "*"

        try:
            p = subprocess.run(
                cmd,
                cwd=str(BASE_DIR),
                env=env,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=AGY_TIMEOUT_SECS + 15,
            )
        except subprocess.TimeoutExpired:
            return (
                False,
                f"⏱️ 本轮执行超过 {AGY_TIMEOUT_SECS} 秒暂未收尾（已保留当前会话上下文，不会重置）。你可以直接回复「继续」接着跑，或发 `/new` 开新对话。",
                conv_id,
            )
        except Exception as exc:
            return False, f"调用 agy 失败：{exc}", conv_id

        return _parse_agy_output(p.returncode, p.stdout, p.stderr, conv_id, is_owner_p2p=True)

    # Guest / Group: fail-closed sandboxed execution
    if not os.path.isfile(SYSTEMD_RUN_BIN) or not os.path.isfile(GUEST_AGY_BIN):
        log.error("Missing sandbox binary: systemd-run=%s guest_agy=%s", SYSTEMD_RUN_BIN, GUEST_AGY_BIN)
        return False, "⚠️ 沙箱运行环境未就绪，请联系管理员检查。", conv_id

    unit_name = f"feishu-agy-g-{uuid.uuid4().hex[:12]}"
    cmd = build_guest_agy_cmd(
        prompt,
        conv_id,
        ctx.workspace_dir,
        unit_name=unit_name,
        model_override=eff_model or "",
    )
    with _guest_semaphore:
        with _guest_units_lock:
            _active_guest_units.add(unit_name)
        try:
            p = subprocess.run(
                cmd,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=AGY_TIMEOUT_SECS + 20,
            )
        except subprocess.TimeoutExpired:
            _stop_guest_unit(unit_name)
            return (
                False,
                f"⏱️ 本轮处理超过 {AGY_TIMEOUT_SECS} 秒暂未完成（已保留当前会话上下文）。你可以直接回复「继续」，或发 `/new` 开新对话。",
                conv_id,
            )
        except Exception as exc:
            _stop_guest_unit(unit_name)
            log.error("guest systemd-run failed: %s", exc)
            return False, "⚠️ AI 助手服务调用失败，请稍后重试。", conv_id
        finally:
            with _guest_units_lock:
                _active_guest_units.discard(unit_name)

    return _parse_agy_output(p.returncode, p.stdout, p.stderr, conv_id, is_owner_p2p=False)


def extract_subagent_tasks(text: str) -> tuple[str, list[str]]:
    """Extract up to 1 [[SUBAGENT:...]] block from an interactive reply and strip it cleanly."""
    if not text or "[[SUBAGENT:" not in text:
        return text, []
    found: list[str] = []

    def _collect(match: re.Match) -> str:
        body = (match.group(1) or "").strip()
        if body and len(found) < 1:
            found.append(body)
        return ""

    cleaned = _SUBAGENT_MARKER_RE.sub(_collect, text)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned).strip()
    return cleaned, found


def _prune_bg_tasks() -> None:
    if len(_bg_tasks) <= 80:
        return
    finished = sorted(
        (t for t in _bg_tasks.values() if t.status not in ("queued", "running")),
        key=lambda t: t.finished_at or t.created_at,
    )
    for old in finished[: max(0, len(_bg_tasks) - 80)]:
        _bg_tasks.pop(old.task_id, None)


def _format_duration(secs: float) -> str:
    s = max(0, int(secs))
    if s < 60:
        return f"{s}s"
    return f"{s // 60}m{s % 60:02d}s"


def _run_background_subagent(task: BackgroundTask, ctx: RequestContext) -> None:
    """Execute a long task asynchronously as an isolated background subagent without blocking main chat."""
    sender_note = f"（群聊发起人：{ctx.sender_label} | id={_short_id(ctx.sender_open_id)}）" if ctx.chat_type == "group" else ""
    if ctx.is_owner_p2p:
        sub_prompt = (
            f"你正在作为后台异步子 Agent 执行长任务 `#{task.task_id}`{sender_note}。\n"
            f"规则：\n"
            f"1. 若任务包含多个独立子模块或调研方向，优先使用内置 `invoke_subagent` 并行/隔离拆分（轻量检索用 `flash`），最后统一汇总。\n"
            f"2. 若产出图片或交付文件，保存到 `{BASE_DIR}/media/` 并在最终回复末尾附 `[[IMAGE:<路径>]]` 或 `[[FILE:<路径>]]`。\n"
            f"3. 完成后直接输出清晰的结果总结与交付物说明。\n\n"
            f"【任务内容】\n{task.prompt}"
        )
    else:
        sub_prompt = (
            f"你正在作为后台异步子 Agent 执行长任务 `#{task.task_id}`{sender_note}。\n"
            f"规则：\n"
            f"1. 若任务包含多个独立子模块、多文件编码或调研方向，优先使用内置 `invoke_subagent` 并行/隔离拆分（轻量查阅/搜索用 `flash`），完成后汇总交付。\n"
            f"2. 请把最终交付文件（如网页、压缩包、文档、图片）保存到当前工作区的 `./media/out/` 目录，并在最终回复末尾附上 `[[FILE:<路径>]]` 或 `[[IMAGE:<路径>]]` 标记以便自动发到飞书。\n"
            f"3. 严格只在当前工作目录内操作，不要在回复里再输出 `[[SUBAGENT:...]]`。\n\n"
            f"【任务内容】\n{task.prompt}"
        )

    eff_model = task.model or ""
    ok = False
    reply = ""

    def _exec_proc(cmd: list[str], cwd: str | None, env: dict | None, use_pg: bool) -> tuple[int, str, str]:
        proc = subprocess.Popen(
            cmd,
            cwd=cwd,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            start_new_session=use_pg,
        )
        with _bg_tasks_lock:
            task.proc = proc
            if task.cancelled:
                if task.unit_name:
                    _stop_guest_unit(task.unit_name)
                try:
                    if use_pg:
                        os.killpg(proc.pid, signal.SIGTERM)
                    else:
                        proc.terminate()
                except Exception:
                    pass
        try:
            out, err = proc.communicate(timeout=BG_TASK_TIMEOUT_SECS + 20)
            return proc.returncode, out or "", err or ""
        except subprocess.TimeoutExpired:
            if task.unit_name:
                _stop_guest_unit(task.unit_name)
            try:
                if use_pg:
                    os.killpg(proc.pid, signal.SIGTERM)
                else:
                    proc.terminate()
            except Exception:
                pass
            try:
                proc.communicate(timeout=5)
            except Exception:
                pass
            raise

    try:
        if ctx.is_owner_p2p:
            with _bg_tasks_lock:
                if task.cancelled:
                    task.status = "cancelled"
                    task.finished_at = time.time()
                    return
                task.status = "running"
                task.started_at = time.time()
            cmd = [
                OWNER_AGY_BIN,
                "-p",
                sub_prompt,
                "--output-format",
                "json",
                "--dangerously-skip-permissions",
                "--print-timeout",
                f"{BG_TASK_TIMEOUT_SECS}s",
            ]
            if eff_model:
                cmd += ["--model", eff_model]
            env = os.environ.copy()
            owner_home = str(Path.home())
            env.setdefault("HOME", owner_home)
            env["PATH"] = f"{owner_home}/.local/bin:{env.get('PATH', '')}"
            env["NO_PROXY"] = "*"
            rc, out, err = _exec_proc(cmd, str(BASE_DIR), env, use_pg=True)
            ok, reply, _ = _parse_agy_output(rc, out, err, None, is_owner_p2p=True)
        else:
            if not os.path.isfile(SYSTEMD_RUN_BIN) or not os.path.isfile(GUEST_AGY_BIN):
                with _bg_tasks_lock:
                    task.status = "failed"
                    task.finished_at = time.time()
                send_reply(ctx.chat_id, task.reply_to_msg_id, "⚠️ 沙箱环境未就绪，后台任务未能启动。", title=f"后台任务失败 #{task.task_id}", template="orange")
                return

            with _guest_bg_semaphore:
                with _bg_tasks_lock:
                    if task.cancelled:
                        task.status = "cancelled"
                        task.finished_at = time.time()
                        return
                    task.status = "running"
                    task.started_at = time.time()
                    task.unit_name = f"feishu-agy-bg-{task.task_id}"
                with _guest_units_lock:
                    _active_guest_units.add(task.unit_name)
                try:
                    cmd = build_guest_agy_cmd(
                        sub_prompt,
                        None,
                        ctx.workspace_dir,
                        unit_name=task.unit_name,
                        model_override=eff_model,
                        timeout_secs=BG_TASK_TIMEOUT_SECS,
                    )
                    rc, out, err = _exec_proc(cmd, None, None, use_pg=False)
                    ok, reply, _ = _parse_agy_output(rc, out, err, None, is_owner_p2p=False)
                finally:
                    with _guest_units_lock:
                        _active_guest_units.discard(task.unit_name)
    except subprocess.TimeoutExpired:
        with _bg_tasks_lock:
            if task.cancelled:
                task.status = "cancelled"
                task.finished_at = time.time()
                return
            task.status = "timeout"
            task.finished_at = time.time()
        send_reply(
            ctx.chat_id,
            task.reply_to_msg_id,
            f"⏱️ 后台子 Agent 任务 `#{task.task_id}` 执行超过 {BG_TASK_TIMEOUT_SECS // 60} 分钟已自动终止（任务：`{task.summary}`）。可拆小范围后重新派发。",
            title=f"后台任务超时 #{task.task_id}",
            template="orange",
        )
        return
    except Exception as exc:
        log.exception("background subagent error task=%s", task.task_id)
        with _bg_tasks_lock:
            if task.cancelled:
                task.status = "cancelled"
                task.finished_at = time.time()
                return
            task.status = "failed"
            task.finished_at = time.time()
        err_msg = f"⚠️ 后台子 Agent 任务 `#{task.task_id}` 执行异常：`{exc}`" if ctx.is_owner_p2p else f"⚠️ 后台子 Agent 任务 `#{task.task_id}` 执行遇到异常，请稍后重试。"
        send_reply(ctx.chat_id, task.reply_to_msg_id, err_msg, title=f"后台任务异常 #{task.task_id}", template="orange")
        return

    with _bg_tasks_lock:
        was_cancelled = task.cancelled
        task.proc = None
        task.finished_at = time.time()
        task.status = "cancelled" if was_cancelled else ("done" if ok else "failed")
        dt = task.finished_at - (task.started_at or task.created_at)
        _prune_bg_tasks()

    if was_cancelled:
        log.info("bg subagent cancelled task=%s", task.task_id)
        return

    # Guard against recursive [[SUBAGENT:...]] markers inside background output
    reply, _ = extract_subagent_tasks(reply)
    log.info("bg subagent finished task=%s ok=%s dt=%.1fs", task.task_id, ok, dt)

    header_meta = f"> 任务 `#{task.task_id}` · 耗时 **{_format_duration(dt)}** · 模型 `{task.model or '默认'}`"
    if ctx.chat_type == "group":
        header_meta += f" · 发起人 **{ctx.sender_label}**"
    body = f"{header_meta}\n\n{reply}"

    guest_req_uid: int | None = None
    if not ctx.is_owner_p2p:
        try:
            guest_req_uid = _get_guest_uid_gid()[0]
        except Exception:
            guest_req_uid = None

    send_reply(
        ctx.chat_id,
        task.reply_to_msg_id,
        body,
        title=f"✅ 后台子 Agent 完成 (#{task.task_id})" if ok else f"⚠️ 后台子 Agent 异常 (#{task.task_id})",
        template="green" if ok else "orange",
        image_allowed_roots=ctx.image_allowed_roots,
        file_allowed_roots=ctx.file_allowed_roots,
        strict_no_symlink=not ctx.is_owner_p2p,
        require_uid=guest_req_uid,
        base_dir=ctx.workspace_dir,
    )


def spawn_background_subagent(
    ctx: RequestContext,
    reply_to_msg_id: str,
    task_prompt: str,
    model_override: str | None = None,
) -> tuple[bool, str, str]:
    """Launch an async background subagent task for ctx. Returns (ok, task_id, error_msg)."""
    clean_prompt = (task_prompt or "").strip()
    if not clean_prompt:
        return False, "", "任务描述不能为空。"

    eff_model = model_override if model_override is not None else (get_session_model(ctx) or "")
    summary = re.sub(r"\s+", " ", clean_prompt)[:60]
    if len(clean_prompt) > 60:
        summary += "…"

    with _bg_tasks_lock:
        active_for_session = [
            t for t in _bg_tasks.values()
            if t.session_key == ctx.session_key and t.status in ("queued", "running")
        ]
        if len(active_for_session) >= BG_MAX_PER_SESSION:
            ids = ", ".join(f"`#{t.task_id}`" for t in active_for_session)
            return (
                False,
                "",
                f"当前已有 {len(active_for_session)} 个后台子 Agent 正在运行（{ids}，单会话上限 {BG_MAX_PER_SESSION} 个）。请等待完成或发 `/cancel <任务ID>` 中止后再派发。",
            )
        task_id = uuid.uuid4().hex[:6]
        task = BackgroundTask(
            task_id=task_id,
            session_key=ctx.session_key,
            chat_id=ctx.chat_id,
            chat_type=ctx.chat_type,
            sender_open_id=ctx.sender_open_id,
            sender_label=ctx.sender_label,
            reply_to_msg_id=reply_to_msg_id,
            is_owner_p2p=ctx.is_owner_p2p,
            prompt=clean_prompt,
            summary=summary,
            model=eff_model,
            status="queued",
            created_at=time.time(),
        )
        _bg_tasks[task_id] = task
        _prune_bg_tasks()

    t = threading.Thread(target=_run_background_subagent, args=(task, ctx), daemon=True)
    t.start()
    log.info("bg subagent spawned task=%s key=%s model=%s", task_id, ctx.session_key[:24], eff_model or "default")
    return True, task_id, ""


def cancel_background_subagent(ctx: RequestContext, raw_task_id: str) -> tuple[bool, str]:
    tid = (raw_task_id or "").strip().lstrip("#").lower()
    if not tid:
        return False, "用法：`/cancel <任务ID>`（先发 `/tasks` 查看运行中的任务 ID）。"
    with _bg_tasks_lock:
        task = _bg_tasks.get(tid)
        if not task:
            return False, f"未找到任务 `#{tid}`。"
        if not ctx.is_owner_p2p and task.session_key != ctx.session_key:
            return False, f"未找到任务 `#{tid}`。"
        if task.status not in ("queued", "running"):
            return False, f"任务 `#{tid}` 当前状态为 `{task.status}`，无需中止。"
        task.cancelled = True
        task.status = "cancelled"
        task.finished_at = time.time()
        unit = task.unit_name
        proc = task.proc
        is_owner = task.is_owner_p2p

    if unit:
        _stop_guest_unit(unit)
    if proc and proc.poll() is None:
        try:
            if is_owner:
                os.killpg(proc.pid, signal.SIGTERM)
            else:
                proc.terminate()
        except Exception:
            pass
    return True, f"已中止后台子 Agent 任务 `#{tid}`（{task.summary}）。"


def _match_id_key(mapping: dict, query: str) -> tuple[str | None, str]:
    q = (query or "").strip()
    if not q:
        return None, "缺少 ID 参数。"
    if q in mapping:
        return q, ""
    matches = [k for k in mapping if k.endswith(q) or k.startswith(q)]
    if len(matches) == 1:
        return matches[0], ""
    if len(matches) > 1:
        sample = ", ".join(f"`{m}`" for m in matches[:5])
        return None, f"匹配到多个 ID，请输入更完整的前/后缀：{sample}"
    return None, f"未找到匹配的 ID：`{q}`（可先发 `/users` 查看列表）。"


def _check_guest_agy_login() -> str:
    try:
        p = subprocess.run(
            [
                SYSTEMD_RUN_BIN,
                "--pipe",
                "--wait",
                "--collect",
                "--quiet",
                "-p",
                f"User={GUEST_USER}",
                "-p",
                f"Group={GUEST_GROUP}",
                "-p",
                f"Environment=HOME={GUEST_HOME}",
                "-p",
                f"Environment=USER={GUEST_USER}",
                "-p",
                "ProtectSystem=strict",
                "-p",
                f"ReadWritePaths={GUEST_HOME}",
                "--",
                GUEST_AGY_BIN,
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


def handle_admin_command(ctx: RequestContext, cmd: str, parts: list[str], raw_text: str) -> tuple[bool, str, str | None]:
    """Owner-only user/group management commands (only reachable when ctx.is_owner_p2p is True)."""
    if cmd == "/users":
        with _acl_lock:
            acl = load_acl()
        users = acl.get("users") or {}
        groups = acl.get("groups") or {}
        models_map = acl.get("models") or {}
        owners = get_owner_open_ids()

        lines: list[str] = ["**已登记用户（私聊自动隔离目录）**"]
        if not users:
            lines.append("- （暂无记录）")
        else:
            sorted_u = sorted(users.items(), key=lambda kv: str(kv[1].get("last_seen", "")), reverse=True)
            for oid, info in sorted_u[:40]:
                role = "Owner" if oid in owners else "Guest"
                name = info.get("alias") or info.get("feishu_name") or f"用户_{_short_id(oid)}"
                state = "🚫已封禁" if info.get("blocked") else "✅正常"
                cnt = info.get("msg_count", 0)
                last_t = info.get("last_seen", "-")
                u_model = next((m for sk, m in models_map.items() if sk.startswith(f"p2p:{oid}:") and m), "")
                m_tag = f" | 模型 `{u_model}`" if u_model else ""
                lines.append(f"- **{name}** (`...{_short_id(oid)}`) | {role} | {state} | 消息 {cnt}{m_tag} | 最近 {last_t}")

        lines.append("\n**已登记群聊（每群独立目录，强制低权限沙箱）**")
        if not groups:
            lines.append("- （暂无群聊记录）")
        else:
            sorted_g = sorted(groups.items(), key=lambda kv: str(kv[1].get("last_seen", "")), reverse=True)
            for cid, info in sorted_g[:30]:
                state = "🚫已封禁" if info.get("blocked") else "✅正常"
                cnt = info.get("msg_count", 0)
                last_t = info.get("last_seen", "-")
                g_model = models_map.get(f"group:{cid}", "")
                m_tag = f" | 模型 `{g_model}`" if g_model else ""
                lines.append(f"- 群 `...{_short_id(cid)}` (`{cid}`) | {state} | 消息 {cnt}{m_tag} | 最近 {last_t}")

        lines.append("\n管理指令：`/alias <后6位> <昵称>` · `/setmodel <后6位> <编号|模型|default>` · `/block <后6位>` · `/unblock <后6位>` · `/blockgroup <后6位>` · `/resetuser <后6位>`")
        return True, "\n".join(lines), "用户与群聊列表"

    if cmd == "/setmodel":
        split3 = raw_text.split(None, 2)
        if len(split3) < 3:
            return True, "用法：`/setmodel <open_id或chat_id或后6位> <编号|模型ID|default>`。", "参数提示"
        target_q = split3[1].strip()
        model_q = split3[2].strip()
        catalog = get_available_models()
        mid, mlabel, merr = resolve_model_choice(model_q, catalog)
        if merr or mid is None:
            return True, merr or "无效模型。", "参数提示"
        with _acl_lock:
            acl = load_acl()
            # Try matching user or group, then find matching session_key(s) in sessions/models
            matched_u, _ = _match_id_key(acl.get("users") or {}, target_q)
            matched_g, _ = _match_id_key(acl.get("groups") or {}, target_q)
        target_keys: list[str] = []
        if matched_g:
            target_keys.append(f"group:{matched_g}")
        if matched_u:
            with _sessions_lock:
                sess = load_sessions()
            for sk in sess:
                if sk.startswith(f"p2p:{matched_u}:"):
                    target_keys.append(sk)
        if not target_keys:
            return True, f"未找到 `{target_q}` 对应的活跃会话 Key（需对方先发过至少一条消息）。", "未找到会话"
        for sk in target_keys:
            set_session_model(sk, mid)
        shown = f"`{mid}`（{mlabel}）" if mid else "**系统默认**"
        return True, f"已为 `{target_keys[0]}` 设置模型：{shown}。", "模型已设置"

    if cmd == "/alias":
        split3 = raw_text.split(None, 2)
        if len(split3) < 3:
            return True, "用法：`/alias <open_id或后6位> <昵称>`（如 `/alias a3f9c2 张三`）。", "参数提示"
        target_q = split3[1].strip()
        nickname = split3[2].strip()
        if not nickname or len(nickname) > 32:
            return True, "昵称长度需在 1~32 字符之间。", "参数提示"
        with _acl_lock:
            acl = load_acl()
            matched, err = _match_id_key(acl["users"], target_q)
            if not matched:
                return True, err, "未找到用户"
            acl["users"][matched]["alias"] = nickname
            save_acl(acl)
        return True, f"已将用户 `...{_short_id(matched)}` 的昵称设为 **{nickname}**（群聊发言标识立即生效）。", "昵称已更新"

    if cmd in ("/block", "/unblock"):
        if len(parts) < 2:
            return True, f"用法：`{cmd} <open_id或后6位>`。", "参数提示"
        do_block = cmd == "/block"
        owners = get_owner_open_ids()
        with _acl_lock:
            acl = load_acl()
            matched, err = _match_id_key(acl["users"], parts[1])
            if not matched:
                return True, err, "未找到用户"
            if do_block and matched in owners:
                return True, "无法封禁管理员（Owner）账号。", "操作拒绝"
            acl["users"][matched]["blocked"] = do_block
            save_acl(acl)
        verb = "已封禁" if do_block else "已解封"
        return True, f"{verb}用户 `...{_short_id(matched)}`。", f"用户{verb}"

    if cmd in ("/blockgroup", "/unblockgroup"):
        if len(parts) < 2:
            return True, f"用法：`{cmd} <chat_id或后6位>`。", "参数提示"
        do_block = cmd == "/blockgroup"
        with _acl_lock:
            acl = load_acl()
            matched, err = _match_id_key(acl["groups"], parts[1])
            if not matched:
                return True, err, "未找到群聊"
            acl["groups"][matched]["blocked"] = do_block
            save_acl(acl)
        verb = "已封禁" if do_block else "已解封"
        return True, f"{verb}群聊 `...{_short_id(matched)}`。", f"群聊{verb}"

    if cmd == "/resetuser":
        if len(parts) < 2:
            return True, "用法：`/resetuser <open_id或chat_id或后6位>`。", "参数提示"
        q = parts[1].strip()
        if len(q) < 4:
            return True, "为防误清会话，请输入至少 4 位 ID 前/后缀（如后 6 位）。", "参数提示"

        def _session_key_matches(sk: str, query: str) -> bool:
            if sk == query:
                return True
            segs = sk.split(":")
            # Only match against actual open_id / chat_id segments, never 'p2p' / 'group'
            id_segs = segs[1:] if segs and segs[0] in ("p2p", "group") else segs
            return any(seg == query or seg.endswith(query) or seg.startswith(query) for seg in id_segs)

        with _sessions_lock:
            s = load_sessions()
            to_del = [k for k in s if _session_key_matches(k, q)]
            if len(to_del) > 1 and q not in s:
                sample = ", ".join(f"`{k}`" for k in to_del[:5])
                return True, f"匹配到多个会话，请输入更完整的 ID：{sample}", "匹配不唯一"
            for k in to_del:
                s.pop(k, None)
            if to_del:
                save_sessions(s)
        if not to_del:
            return True, f"未在活跃会话中找到匹配 `{q}` 的记录。", "会话重置"
        return True, f"已清空会话 `{to_del[0]}` 的上下文。", "会话已重置"

    return False, "", None


def handle_builtin_command(ctx: RequestContext, text: str, reply_to_msg_id: str = "") -> tuple[bool, str, str | None]:
    low = text.strip()
    parts = low.split()
    cmd = parts[0].lower() if parts else ""

    # Universal commands available to everyone (Owner, Guest p2p, Group)
    if cmd in ("/new", "/reset", "新对话", "重置对话"):
        with _sessions_lock:
            s = load_sessions()
            s.pop(ctx.session_key, None)
            if ctx.legacy_session_key:
                s.pop(ctx.legacy_session_key, None)
            save_sessions(s)
        if ctx.chat_type == "group":
            return True, "已清空本群当前对话上下文，下一条 `@机器人` 消息将开启全新对话（本群 `MEMORY.md` 长期记忆不受影响）。", "群会话已重置"
        return True, "已开启全新对话，之前上下文已清空。直接发消息即可开始。", "会话已重置"

    if cmd in ("/model", "/models"):
        catalog = get_available_models()
        if len(parts) < 2:
            cur = get_session_model(ctx)
            cur_txt = f"`{cur}`" if cur else "**系统默认**"
            lines = [f"当前会话模型：{cur_txt}", ""]
            for idx, (mid, label) in enumerate(catalog, 1):
                mark = " ✅" if cur and mid == cur else ""
                lines.append(f"{idx}. `{mid}` — {label}{mark}")
            lines.append("\n切换方式：`/model <编号|模型ID|关键词>`（如 `/model 2`、`/model opus-high`、`/model default` 恢复默认）。")
            return True, "\n".join(lines), "模型切换"
        model_q = low.split(None, 1)[1].strip()
        mid, mlabel, merr = resolve_model_choice(model_q, catalog)
        if merr or mid is None:
            return True, merr or "无效模型。", "模型切换"
        set_session_model(ctx.session_key, mid)
        if mid:
            return True, f"已切换当前会话模型为 **`{mid}`**（{mlabel}），下一条消息及后台子 Agent 立即生效（不影响其他用户）。", "模型已切换"
        return True, "已恢复当前会话为 **系统默认模型**，下一条消息立即生效。", "模型已重置"

    if cmd in ("/task", "/bg"):
        split2 = low.split(None, 1)
        if len(split2) < 2 or not split2[1].strip():
            return True, "用法：`/task <长任务描述>`（示例：`/task 写一个带导出功能的网页并打包发我`）。派发后不卡当前聊天，后台子 Agent 跑完自动推送结果。", "后台子 Agent"
        task_prompt = split2[1].strip()
        ok_sp, tid, err_sp = spawn_background_subagent(ctx, reply_to_msg_id, task_prompt)
        if not ok_sp:
            return True, err_sp, "任务未启动"
        cur_m = get_session_model(ctx) or "默认"
        task_preview = re.sub(r"\s+", " ", task_prompt)[:120]
        return (
            True,
            f"🚀 已派发后台子 Agent 执行长任务：**`#{tid}`**\n"
            f"- 模型：`{cur_m}`\n"
            f"- 任务：{task_preview}\n"
            f"- 期间你可以继续正常聊天（不阻塞），完成后自动推送结果与附件。\n"
            f"- 随时发 `/tasks` 查进度，发 `/cancel {tid}` 中止。",
            f"后台子 Agent 已启动 #{tid}",
        )

    if cmd == "/tasks":
        show_all = ctx.is_owner_p2p and len(parts) > 1 and parts[1].lower() == "all"
        with _bg_tasks_lock:
            items = [
                t for t in _bg_tasks.values()
                if show_all or t.session_key == ctx.session_key
            ]
        items.sort(key=lambda t: t.created_at, reverse=True)
        if not items:
            return True, "当前没有后台子 Agent 任务记录。发送 `/task <任务内容>` 可派发后台长任务。", "后台任务列表"
        icon_map = {
            "queued": "⏳排队中",
            "running": "🔄执行中",
            "done": "✅已完成",
            "failed": "❌失败",
            "timeout": "⏱️超时",
            "cancelled": "🛑已中止",
        }
        now = time.time()
        lines = ["**后台子 Agent 任务列表**"]
        for t in items[:15]:
            elapsed = (t.finished_at or now) - (t.started_at or t.created_at)
            who = f" | {t.sender_label}" if (show_all or ctx.chat_type == "group") else ""
            lines.append(
                f"- `#{t.task_id}` {icon_map.get(t.status, t.status)} | {_format_duration(elapsed)} | `{t.model or '默认'}`{who} — {t.summary}"
            )
        lines.append("\n中止运行中任务：`/cancel <任务ID>`")
        return True, "\n".join(lines), "后台任务列表"

    if cmd == "/cancel":
        if len(parts) < 2:
            return True, "用法：`/cancel <任务ID>`（先发 `/tasks` 查看 ID）。", "参数提示"
        ok_c, msg_c = cancel_background_subagent(ctx, parts[1])
        return True, msg_c, "任务已中止" if ok_c else "中止失败"

    if cmd in ("/help", "帮助"):
        if not ctx.is_owner_p2p:
            if ctx.chat_type == "group":
                msg = (
                    "**Antigravity 飞书群聊助手 · 使用说明**\n"
                    "- **群内对话**：`@机器人` 后直接发文字、图片、图文或文件即可对话\n"
                    "- **群共享记忆**：本群共用上下文并自动识别发言人，可让我记住群内约定或背景\n"
                    "- **`/model [编号|模型|default]`**：查看或自由切换本群模型（独立生效，不影响私聊）\n"
                    "- **`/task <长任务>`**（别名 `/bg`）：派发后台异步子 Agent 执行耗时任务，不卡群聊\n"
                    "- **`/tasks` · `/cancel <ID>`**：查看本群后台任务进度或中止任务\n"
                    "- **`/new`**：清空本群当前对话上下文，开启全新对话\n"
                    "- **`/help`**：查看本使用说明"
                )
            else:
                msg = (
                    "**Antigravity 飞书 AI 助手 · 使用说明**\n"
                    "- **直接发消息**：支持自然语言问答、图片、图文混排与文件分析\n"
                    "- **专属独立记忆**：你的对话记录、长期记忆与附件与其他用户完全物理隔离\n"
                    "- **`/model [编号|模型|default]`**：查看或自由切换你的个人模型（不影响其他用户）\n"
                    "- **`/task <长任务>`**（别名 `/bg`）：派发后台异步子 Agent 跑长任务（如写项目/建模/深度调研），期间可继续聊天，完成后自动推送\n"
                    "- **`/tasks` · `/cancel <ID>`**：查看后台任务进度或中止任务\n"
                    "- **`/new`**：清空当前对话上下文，开启全新对话\n"
                    "- **`/help`**：查看本使用说明"
                )
            return True, msg, "使用说明"

        plugin = _load_custom_plugin()
        plugin_help = ""
        if plugin is not None:
            raw_lines = getattr(plugin, "HELP_LINES", None) or ()
            if raw_lines:
                plugin_help = "\n".join(str(line) for line in raw_lines) + "\n"

        msg = (
            "**Antigravity 飞书助手（管理员模式）· 可用方式**\n"
            "- **直接发自然语言 / 图片 / 图文 / 文件**：支持连续上下文、图片识别、附件分析与回传\n"
            "- **`/model [编号|模型|default]`**：查看或自由切换当前模型（`/setmodel` 可给他人设置）\n"
            "- **`/task <长任务>`**（`/bg`）· **`/tasks [all]`** · **`/cancel <ID>`**：派发/管理后台异步子 Agent\n"
            f"{plugin_help}"
            "- **`/users` · `/alias` · `/block` · `/unblock` · `/blockgroup` · `/resetuser`**：多用户与群聊管理\n"
            "- **`/new`**：清空当前上下文，开启全新对话\n"
            "- **`/status`**：查看机器人、多用户隔离与宿主机运行状态"
        )
        return True, msg, "使用说明"

    # Non-owner or group chat: strictly block all owner/custom slash commands without leaking their existence
    if not ctx.is_owner_p2p:
        _load_custom_plugin()
        if cmd in OWNER_ONLY_CMDS or (cmd.startswith("/") and len(cmd) > 1):
            return True, "未知指令，发送 `/help` 查看可用命令，或直接发消息与我对话。", "指令提示"
        return False, "", None

    # Owner p2p only below this line
    handled_admin, admin_reply, admin_title = handle_admin_command(ctx, cmd, parts, low)
    if handled_admin:
        return True, admin_reply, admin_title

    if cmd == "/status":
        up_min = int((time.time() - _started_at) / 60)
        with _sessions_lock:
            s = load_sessions()
            cid = s.get(ctx.session_key) or (s.get(ctx.legacy_session_key) if ctx.legacy_session_key else None) or "无（下条消息自动新建）"
            total_sessions = len(s)
        with _acl_lock:
            acl = load_acl()
            u_cnt = len(acl.get("users") or {})
            g_cnt = len(acl.get("groups") or {})
        guest_auth = _check_guest_agy_login()
        with _cfg_lock:
            monitored_svcs = [str(x).strip() for x in (_cfg.get("status_services") or []) if str(x).strip()]
        svc_line = ""
        if monitored_svcs:
            try:
                svc = subprocess.run(
                    ["systemctl", "is-active", *monitored_svcs],
                    capture_output=True, text=True, timeout=5,
                ).stdout.strip().splitlines()
                svc_txt = " / ".join(
                    f"{name}={svc[idx] if idx < len(svc) else '?'}"
                    for idx, name in enumerate(monitored_svcs)
                )
            except Exception:
                svc_txt = "未知"
            svc_line = f"\n- 关联服务状态：`{svc_txt}`"
        with _bg_tasks_lock:
            active_bg = sum(1 for t in _bg_tasks.values() if t.status in ("queued", "running"))
        cur_m = get_session_model(ctx) or "默认"
        msg = (
            f"- 机器人在线时长：**{up_min} 分钟**\n"
            f"- 当前会话 ID：`{cid}`（全站活跃会话数：{total_sessions}）\n"
            f"- 当前模型：`{cur_m}` | 运行中后台子 Agent：**{active_bg}** 个\n"
            f"- 多用户隔离：已登记 **{u_cnt}** 用户 / **{g_cnt}** 群聊 | 沙箱账号 `{GUEST_USER}`：`{guest_auth}`"
            f"{svc_line}"
        )
        return True, msg, "运行状态"

    # Optional Owner-only custom command plugin (`custom_commands.py`)
    plugin = _load_custom_plugin()
    if plugin is not None and callable(getattr(plugin, "handle_custom_command", None)):
        helpers = {
            "base_dir": BASE_DIR,
            "run_tool_script": run_tool_script,
            "get_session_model": get_session_model,
        }
        try:
            handled_c, reply_c, title_c = plugin.handle_custom_command(ctx, cmd, parts, low, helpers)
            if handled_c:
                return True, reply_c, title_c
        except Exception as exc:
            log.exception("custom_commands.py error on %s: %s", cmd, exc)
            return True, f"自定义指令 `{cmd}` 执行异常：{exc}", "插件异常"

    return False, "", None


MAX_INBOX_IMAGES = 60
MAX_INBOX_FILE_BYTES = 20 * 1024 * 1024


def _guess_image_ext(data: bytes, file_name: str | None = None) -> str:
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if data.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ".webp"
    if data[:4] in (b"GIF8",):
        return ".gif"
    if file_name:
        ext = Path(file_name).suffix.lower()
        if ext in IMAGE_ALLOWED_EXTS:
            return ext
    return ".png"


def _prune_inbox(inbox_dir: Path) -> None:
    try:
        if not inbox_dir.is_dir():
            return
        files = sorted(
            (p for p in inbox_dir.iterdir() if p.is_file() and not p.is_symlink()),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        for old in files[MAX_INBOX_IMAGES:]:
            old.unlink(missing_ok=True)
    except Exception:
        pass


def _write_inbox_bytes(inbox_dir: Path, filename: str, data: bytes, chown_guest: bool) -> Path:
    if inbox_dir.is_symlink():
        raise RuntimeError(f"Refusing symlink inbox_dir: {inbox_dir}")
    inbox_dir.mkdir(parents=True, exist_ok=True)
    out_path = inbox_dir / filename
    if out_path.is_symlink():
        raise RuntimeError(f"Refusing symlink target: {out_path}")
    out_path.write_bytes(data)
    os.chmod(out_path, 0o600)
    if chown_guest:
        uid, gid = _get_guest_uid_gid()
        os.chown(out_path, uid, gid)
    _prune_inbox(inbox_dir)
    return out_path


def download_message_image(
    message_id: str,
    image_key: str,
    inbox_dir: Path,
    chown_guest: bool = False,
) -> tuple[str | None, str]:
    if not _api_client or not message_id or not image_key:
        return None, "missing message_id or image_key"
    try:
        req = (
            GetMessageResourceRequest.builder()
            .message_id(message_id)
            .file_key(image_key)
            .type("image")
            .build()
        )
        resp = _api_client.im.v1.message_resource.get(req)
        if not resp.success() or not resp.file:
            err = f"code={resp.code} msg={resp.msg}"
            log.warning("download_message_image failed (%s): %s", image_key[:16], err)
            return None, err
        data = resp.file.read(MAX_IMAGE_BYTES + 1)
        if not data:
            return None, "empty image payload"
        if len(data) > MAX_IMAGE_BYTES:
            return None, f"image exceeds {MAX_IMAGE_BYTES // (1024 * 1024)}MB limit"
        ext = _guess_image_ext(data, getattr(resp, "file_name", None))
        safe_key = re.sub(r"[^a-zA-Z0-9_-]", "", image_key)[-12:] or "img"
        ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        out_path = _write_inbox_bytes(inbox_dir, f"rx_{ts}_{safe_key}{ext}", data, chown_guest=chown_guest)
        return str(out_path), ""
    except Exception as exc:
        log.warning("download_message_image error (%s): %s", image_key[:16], exc)
        return None, str(exc)


def download_message_file(
    message_id: str,
    file_key: str,
    inbox_dir: Path,
    file_name: str = "",
    chown_guest: bool = False,
) -> tuple[str | None, str]:
    if not _api_client or not message_id or not file_key:
        return None, "missing message_id or file_key"
    try:
        req = (
            GetMessageResourceRequest.builder()
            .message_id(message_id)
            .file_key(file_key)
            .type("file")
            .build()
        )
        resp = _api_client.im.v1.message_resource.get(req)
        if not resp.success() or not resp.file:
            err = f"code={resp.code} msg={resp.msg}"
            log.warning("download_message_file failed (%s): %s", file_key[:16], err)
            return None, err
        data = resp.file.read(MAX_INBOX_FILE_BYTES + 1)
        if not data:
            return None, "empty file payload"
        if len(data) > MAX_INBOX_FILE_BYTES:
            return None, f"file exceeds {MAX_INBOX_FILE_BYTES // (1024 * 1024)}MB limit"
        raw_name = Path((file_name or getattr(resp, "file_name", None) or "attachment.bin")).name
        safe_name = re.sub(r"[^\w.\-]", "_", raw_name).lstrip(".") or "attachment.bin"
        if len(safe_name) > 80:
            stem, suf = Path(safe_name).stem[:64], Path(safe_name).suffix[:16]
            safe_name = f"{stem}{suf}"
        safe_key = re.sub(r"[^a-zA-Z0-9_-]", "", file_key)[-10:] or "file"
        ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        out_path = _write_inbox_bytes(
            inbox_dir,
            f"rx_{ts}_{safe_key}_{safe_name}",
            data,
            chown_guest=chown_guest,
        )
        return str(out_path), ""
    except Exception as exc:
        log.warning("download_message_file error (%s): %s", file_key[:16], exc)
        return None, str(exc)


def parse_post_content(raw_content: dict, mentions=None) -> tuple[str, list[str], list[str]]:
    """Extract plain text, image_keys, and mentioned open_ids/user_ids from Feishu post (rich text) JSON."""
    mention_map: dict[str, str] = {}
    for m in mentions or []:
        mkey = getattr(m, "key", "") or ""
        mid = getattr(getattr(m, "id", None), "open_id", "") or ""
        if mkey and mid:
            mention_map[mkey] = mid

    body = raw_content
    if "content" not in body:
        for loc in ("zh_cn", "en_us", "ja_jp"):
            if isinstance(body.get(loc), dict):
                body = body[loc]
                break
    lines: list[str] = []
    img_keys: list[str] = []
    at_user_ids: list[str] = []
    title = str(body.get("title") or "").strip()
    if title:
        lines.append(title)
    rows = body.get("content") or []
    if isinstance(rows, list):
        for para in rows:
            if not isinstance(para, list):
                continue
            buf: list[str] = []
            for elem in para:
                if not isinstance(elem, dict):
                    continue
                tag = elem.get("tag")
                if tag in ("text", "a"):
                    t = str(elem.get("text") or "")
                    if t:
                        buf.append(t)
                elif tag == "img":
                    ik = str(elem.get("image_key") or "").strip()
                    if ik and ik not in img_keys and len(img_keys) < 4:
                        img_keys.append(ik)
                elif tag == "emotion":
                    etype = str(elem.get("emoji_type") or "").strip()
                    if etype:
                        buf.append(f"[{etype}]")
                elif tag == "at":
                    raw_uid = str(elem.get("user_id") or "").strip()
                    uid = mention_map.get(raw_uid, raw_uid)
                    nm = str(elem.get("user_name") or "").strip()
                    if uid:
                        at_user_ids.append(uid)
                    # Skip injecting the bot's own @name into prompt text; keep human @mentions
                    if nm and not (_bot_open_id and uid == _bot_open_id) and not (_bot_name and nm == _bot_name):
                        buf.append(f"@{nm}")
            line = "".join(buf).strip()
            if line:
                lines.append(line)
    return "\n".join(lines).strip(), img_keys, at_user_ids


def is_group_message_for_bot(msg, text: str, post_at_ids: list[str]) -> bool:
    """Decide whether a group message is directed at this bot."""
    mentions = getattr(msg, "mentions", None) or []
    if _bot_open_id:
        for m in mentions:
            mid = getattr(getattr(m, "id", None), "open_id", "") or ""
            if mid == _bot_open_id:
                return True
        if _bot_open_id in post_at_ids:
            return True
    else:
        # Fallback if bot/v3/info was unavailable at startup
        if mentions or post_at_ids:
            return True

    # Allow explicit universal slash commands in group even without @mention
    stripped = (text or "").strip()
    first = stripped.split()[0].lower() if stripped else ""
    if first in ("/new", "/reset", "/help", "/model", "/models", "/task", "/bg", "/tasks", "/cancel"):
        return True
    return False


def strip_bot_mentions(text: str, mentions) -> str:
    """Remove bot @mention placeholders while turning human @mention placeholders into @Name."""
    if not text or not mentions:
        return text
    out = text
    for m in mentions:
        key = getattr(m, "key", "") or ""
        if not key:
            continue
        mid = getattr(getattr(m, "id", None), "open_id", "") or ""
        mname = (getattr(m, "name", "") or "").strip()
        is_bot_mention = bool(_bot_open_id and mid == _bot_open_id) or (
            not _bot_open_id and bool(_bot_name and mname == _bot_name)
        )
        if is_bot_mention or not mname:
            out = out.replace(key, "")
        else:
            out = out.replace(key, f"@{mname}")
    return re.sub(r"[ \t]{2,}", " ", out).strip()


LOCK_FREE_CMDS = {"/model", "/models", "/task", "/bg", "/tasks", "/cancel", "/help", "帮助", "/status", "/users"}


def process_message(
    ctx: RequestContext,
    msg_id: str,
    text: str,
    image_keys: list[str] | None = None,
    file_items: list[tuple[str, str]] | None = None,
    read_reaction_id: str | None = None,
) -> None:
    # Fast lock-free path for control/task/model commands so they never wait behind an active agy turn
    first_tok = (text or "").strip().split()[0].lower() if (text or "").strip() else ""
    if not image_keys and not file_items and first_tok in LOCK_FREE_CMDS:
        ok = False
        try:
            handled, quick_reply, title = handle_builtin_command(ctx, text.strip(), reply_to_msg_id=msg_id)
            if handled:
                send_reply(
                    ctx.chat_id,
                    msg_id,
                    quick_reply,
                    title=title,
                    template="turquoise",
                    image_allowed_roots=ctx.image_allowed_roots if ctx.is_owner_p2p else (),
                    file_allowed_roots=ctx.file_allowed_roots if ctx.is_owner_p2p else (),
                    strict_no_symlink=not ctx.is_owner_p2p,
                    base_dir=ctx.workspace_dir,
                )
                ok = True
                return
        except Exception as exc:
            log.exception("lock-free command error key=%s cmd=%s", ctx.session_key[:24], first_tok)
            err_txt = f"⚠️ 指令执行异常：`{exc}`" if ctx.is_owner_p2p else "⚠️ 指令执行异常，请稍后重试。"
            try:
                send_reply(ctx.chat_id, msg_id, err_txt, title="执行异常", template="orange")
            except Exception:
                pass
            return
        finally:
            if read_reaction_id is not None:
                delete_reaction(msg_id, read_reaction_id)
                if ok:
                    add_reaction(msg_id, "DONE", fallbacks=DONE_REACTION_CANDIDATES[1:])

    lock = get_session_lock(ctx.session_key)
    ok = False
    try:
        with lock:
            ok = _process_message_locked(ctx, msg_id, text, image_keys, file_items)
    except Exception as exc:
        log.exception(
            "process_message uncaught error key=%s msg=%s",
            ctx.session_key[:24],
            msg_id[:12],
        )
        err_txt = f"⚠️ 处理消息时发生异常：`{exc}`" if ctx.is_owner_p2p else "⚠️ 处理消息时发生异常，请稍后重试。"
        try:
            send_reply(ctx.chat_id, msg_id, err_txt, title="执行异常", template="orange")
        except Exception:
            log.exception("failed to send uncaught error notice")
    finally:
        if read_reaction_id is not None:
            delete_reaction(msg_id, read_reaction_id)
            if ok:
                add_reaction(msg_id, "DONE", fallbacks=DONE_REACTION_CANDIDATES[1:])


def _process_message_locked(
    ctx: RequestContext,
    msg_id: str,
    text: str,
    image_keys: list[str] | None = None,
    file_items: list[tuple[str, str]] | None = None,
) -> bool:
    chown_guest = not ctx.is_owner_p2p
    img_paths: list[str] = []
    img_errs: list[str] = []
    for ik in (image_keys or [])[:4]:
        path, err = download_message_image(msg_id, ik, ctx.inbox_dir, chown_guest=chown_guest)
        if path:
            img_paths.append(path)
        else:
            img_errs.append(f"图片({ik[-8:]}): {err}")

    rx_file_paths: list[str] = []
    file_errs: list[str] = []
    for fk, fname in (file_items or [])[:2]:
        path, err = download_message_file(msg_id, fk, ctx.inbox_dir, fname, chown_guest=chown_guest)
        if path:
            rx_file_paths.append(path)
        else:
            label = fname or fk[-8:]
            file_errs.append(f"文件({label}): {err}")

    media_errs = img_errs + file_errs
    has_requested_media = bool(image_keys or file_items)
    has_downloaded_media = bool(img_paths or rx_file_paths)

    if has_requested_media and not has_downloaded_media and not text:
        send_reply(
            ctx.chat_id,
            msg_id,
            "⚠️ 附件下载失败，请稍后重试（若持续失败，请联系管理员检查飞书消息资源读取权限）。",
            title="附件下载失败",
            template="orange",
        )
        return False

    if media_errs:
        detail = "\n".join(f"- `{e}`" for e in media_errs) if ctx.is_owner_p2p else "（部分附件未能读取）"
        send_reply(
            ctx.chat_id,
            msg_id,
            f"⚠️ 部分随消息发送的图片/文件下载失败，下面将仅基于已成功接收的内容处理：\n{detail}",
            title="附件提示",
            template="orange",
        )

    notes: list[str] = []
    if img_paths:
        paths_txt = "\n".join(f"- {p}" for p in img_paths)
        notes.append(
            f"用户随消息发来 {len(img_paths)} 张飞书图片，已下载到本地：\n{paths_txt}\n"
            f"请先用 read_file 查看图片内容再回复。"
        )
    if rx_file_paths:
        fpaths_txt = "\n".join(f"- {p}" for p in rx_file_paths)
        notes.append(
            f"用户随消息发来 {len(rx_file_paths)} 个飞书文件，已下载到本地：\n{fpaths_txt}\n"
            f"请先检查或读取文件内容再回复（若是二进制/压缩包请谨慎处理，勿直接把大段乱码刷屏）。"
        )
    if media_errs:
        notes.append(
            "注意：另有部分附件下载失败，切勿假装看到了它们，请如实提示用户。"
        )

    if notes:
        note_block = "\n\n".join(f"（{n}）" for n in notes)
        prompt_text = f"{text}\n\n{note_block}" if text else note_block
    else:
        prompt_text = text

    if not has_requested_media:
        handled, quick_reply, title = handle_builtin_command(ctx, prompt_text, reply_to_msg_id=msg_id)
        if handled:
            send_reply(
                ctx.chat_id,
                msg_id,
                quick_reply,
                title=title,
                template="turquoise",
                image_allowed_roots=ctx.image_allowed_roots if ctx.is_owner_p2p else (),
                file_allowed_roots=ctx.file_allowed_roots if ctx.is_owner_p2p else (),
                strict_no_symlink=not ctx.is_owner_p2p,
                base_dir=ctx.workspace_dir,
            )
            return True

    # Inject sender identity for group chats so shared conversation distinguishes participants
    agy_prompt = prompt_text
    if ctx.chat_type == "group":
        agy_prompt = f"[群消息 | 发送者: {ctx.sender_label} | id={_short_id(ctx.sender_open_id)}]\n{prompt_text}"

    with _sessions_lock:
        sessions = load_sessions()
        conv_id = sessions.get(ctx.session_key)
        # Seamless one-time migration of Owner's legacy chat_id session key
        if not conv_id and ctx.legacy_session_key and ctx.legacy_session_key in sessions:
            conv_id = sessions.pop(ctx.legacy_session_key)
            sessions[ctx.session_key] = conv_id
            save_sessions(sessions)
            log.info("Migrated legacy owner session %s -> %s", ctx.legacy_session_key[:10], ctx.session_key[:24])

    log.info(
        "agy start mode=%s key=%s sender=%s conv=%s len=%d imgs=%d files=%d",
        "owner" if ctx.is_owner_p2p else ctx.chat_type,
        ctx.session_key[:28],
        _short_id(ctx.sender_open_id),
        (conv_id or "new")[:8],
        len(agy_prompt),
        len(img_paths),
        len(rx_file_paths),
    )
    t0 = time.time()

    done_ev = threading.Event()

    def _notify_slow() -> None:
        if not done_ev.wait(PROGRESS_HINT_SECS):
            send_reply(
                ctx.chat_id,
                msg_id,
                f"⏳ 任务较复杂，仍在当前会话后台执行中（单轮上限 {AGY_TIMEOUT_SECS // 60} 分钟，不会重置上下文），完成后马上发你…",
                title=None,
                template="wathet",
            )

    hint_t = threading.Thread(target=_notify_slow, daemon=True)
    hint_t.start()
    try:
        ok, reply, new_cid = run_agy(agy_prompt, conv_id, ctx)

        # STRICT ALLOWLIST: ONLY retry with a fresh conversation if the error explicitly
        # indicates the saved conversation ID itself does not exist / is corrupted.
        low_reply = reply.lower()
        is_invalid_conv = any(
            k in low_reply
            for k in (
                "conversation not found",
                "invalid conversation",
                "no such conversation",
                "conversation does not exist",
                "unknown conversation",
            )
        )
        if not ok and conv_id and is_invalid_conv:
            log.warning("saved conv=%s invalid (%s), retrying fresh conversation", conv_id[:8], reply[:120])
            ok, reply, new_cid = run_agy(agy_prompt, None, ctx)
    finally:
        done_ev.set()

    dt = time.time() - t0
    log.info("agy done mode=%s ok=%s dt=%.1fs conv=%s", "owner" if ctx.is_owner_p2p else ctx.chat_type, ok, dt, (new_cid or "none")[:8])

    if new_cid and (ok or not conv_id):
        with _sessions_lock:
            sessions = load_sessions()
            sessions[ctx.session_key] = new_cid
            save_sessions(sessions)

    # Check if main agent delegated a heavy task to an async background subagent via [[SUBAGENT:...]]
    if ok:
        reply, bg_prompts = extract_subagent_tasks(reply)
        if bg_prompts:
            sp_ok, tid, sp_err = spawn_background_subagent(ctx, msg_id, bg_prompts[0])
            if sp_ok:
                cur_m = get_session_model(ctx) or "默认"
                footer = f"🚀 后台子 Agent 已启动：**`#{tid}`**（模型：`{cur_m}`）· 期间可继续聊天 · 发 `/tasks` 查进度 · 发 `/cancel {tid}` 中止"
                reply = f"{reply}\n\n---\n{footer}" if reply else footer
            else:
                reply = f"{reply}\n\n---\n⚠️ 未能自动派发后台任务：{sp_err}" if reply else f"⚠️ 未能自动派发后台任务：{sp_err}"

    guest_req_uid: int | None = None
    if not ctx.is_owner_p2p:
        try:
            guest_req_uid = _get_guest_uid_gid()[0]
        except Exception:
            guest_req_uid = None

    send_reply(
        ctx.chat_id,
        msg_id,
        reply,
        title=None if ok else "执行提示",
        template="blue" if ok else "orange",
        image_allowed_roots=ctx.image_allowed_roots,
        file_allowed_roots=ctx.file_allowed_roots,
        strict_no_symlink=not ctx.is_owner_p2p,
        require_uid=guest_req_uid,
        base_dir=ctx.workspace_dir,
    )
    return ok


def _dispatch_worker(
    chat_id: str,
    chat_type: str,
    sender_open_id: str,
    msg_id: str,
    text: str,
    image_keys: list[str],
    file_items: list[tuple[str, str]],
    unsupported_mtype: str = "",
) -> None:
    try:
        allowed, ctx = build_request_context(chat_id, chat_type, sender_open_id)
        if not allowed or not ctx:
            log.warning("Blocked message sender=%s chat=%s type=%s", sender_open_id[:10], chat_id[:10], chat_type)
            return
        if unsupported_mtype:
            if chat_type == "p2p":
                send_reply(
                    chat_id,
                    msg_id,
                    f"目前支持文字、图片、图文混排与文件消息（暂不支持 `{unsupported_mtype}` 类型）。",
                    title=None,
                    template="orange",
                )
            return
        # Mark message immediately as read/processing (before waiting on session lock)
        read_reaction_id = add_reaction(msg_id, "Typing", fallbacks=READ_REACTION_CANDIDATES[1:])
        process_message(ctx, msg_id, text, image_keys, file_items, read_reaction_id=read_reaction_id)
    except Exception:
        log.exception("dispatch_worker error chat=%s msg=%s", chat_id[:10], msg_id[:12])


def on_message_receive(data: P2ImMessageReceiveV1) -> None:
    try:
        ev = data.event
        if not ev or not ev.message:
            return
        msg = ev.message
        msg_id = msg.message_id or ""
        if not msg_id or not mark_seen(msg_id):
            return

        sender_open_id = ""
        if ev.sender and ev.sender.sender_id:
            sender_open_id = ev.sender.sender_id.open_id or ""
        if not sender_open_id:
            return

        chat_id = msg.chat_id or ""
        chat_type = (getattr(msg, "chat_type", None) or "").strip().lower()
        if not chat_id or chat_type not in ("p2p", "group"):
            log.warning("Ignored message with invalid chat_id/chat_type=%r", chat_type)
            return

        mtype = msg.message_type or ""
        try:
            raw_content = json.loads(msg.content or "{}")
        except Exception:
            raw_content = {}
        if not isinstance(raw_content, dict):
            raw_content = {}
        text = ""
        image_keys: list[str] = []
        file_items: list[tuple[str, str]] = []
        post_at_ids: list[str] = []

        if mtype == "text":
            text = str(raw_content.get("text", "")).strip()
        elif mtype == "image":
            ik = str(raw_content.get("image_key", "")).strip()
            if ik:
                image_keys.append(ik)
        elif mtype == "file":
            fk = str(raw_content.get("file_key", "")).strip()
            fn = str(raw_content.get("file_name", "")).strip()
            if fk:
                file_items.append((fk, fn))
        elif mtype == "post":
            text, image_keys, post_at_ids = parse_post_content(raw_content, mentions=msg.mentions)
        elif mtype == "sticker":
            if chat_type == "p2p":
                text = "（用户发来了一个飞书大表情/表情包；飞书服务端接口暂不支持机器人读取表情包原图画面，请结合当前对话上下文简短自然回应，切勿假装看到了具体画面。）"
            else:
                # Group standalone stickers cannot @mention the bot
                return
        else:
            if chat_type == "p2p":
                t = threading.Thread(
                    target=_dispatch_worker,
                    args=(chat_id, chat_type, sender_open_id, msg_id, "", [], [], mtype),
                    daemon=True,
                )
                t.start()
            return

        # In group chats, only respond when @mentioned or explicit /new /help command
        if chat_type == "group" and not is_group_message_for_bot(msg, text, post_at_ids):
            log.debug("Ignored group msg not directed at bot chat=%s msg=%s", chat_id[:10], msg_id[:12])
            return

        if text and msg.mentions:
            text = strip_bot_mentions(text, msg.mentions)
        if not text and not image_keys and not file_items:
            return

        # Dispatch asynchronously so WS callback returns immediately (<50ms)
        t = threading.Thread(
            target=_dispatch_worker,
            args=(chat_id, chat_type, sender_open_id, msg_id, text, image_keys, file_items, ""),
            daemon=True,
        )
        t.start()
    except Exception as exc:
        log.exception("on_message_receive error: %s", exc)


def _handle_shutdown(signum, _frame) -> None:
    log.info("Received signal %s, stopping active guest sandbox units...", signum)
    _stop_all_active_guest_units()
    sys.exit(0)


def main() -> None:
    global _api_client, _cfg
    signal.signal(signal.SIGTERM, _handle_shutdown)
    signal.signal(signal.SIGINT, _handle_shutdown)
    _cfg = load_config()
    app_id = _cfg["app_id"]
    app_secret = _cfg["app_secret"]

    _api_client = (
        lark.Client.builder()
        .app_id(app_id)
        .app_secret(app_secret)
        .log_level(lark.LogLevel.WARNING)
        .build()
    )
    fetch_bot_info()

    event_handler = (
        lark.EventDispatcherHandler.builder("", "")
        .register_p2_im_message_receive_v1(on_message_receive)
        .register_p2_im_message_message_read_v1(lambda _d: None)
        .build()
    )

    ws_client = lark.ws.Client(
        app_id,
        app_secret,
        event_handler=event_handler,
        log_level=lark.LogLevel.WARNING,
    )
    log.info(
        "Starting Feishu multi-user bot (owner_agy=%s guest_agy=%s guest_user=%s spaces=%s)...",
        OWNER_AGY_BIN,
        GUEST_AGY_BIN,
        GUEST_USER,
        SPACES_DIR,
    )
    ws_client.start()


if __name__ == "__main__":
    main()
