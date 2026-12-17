"""Backend registry mapping backend names (`agy`, `opencode`, `codex`, `claude`, `dsh`, `zcode`) to implementations."""

from __future__ import annotations

from .. import state
from .agy import AgyBackend
from .base import AgentBackend
from .claude import ClaudeBackend
from .codex import CodexBackend
from .dsh import DshBackend
from .opencode import OpenCodeBackend
from .zcode import ZCodeBackend

_BACKENDS: dict[str, AgentBackend] = {
    "agy": AgyBackend(),
    "opencode": OpenCodeBackend(),
    "codex": CodexBackend(),
    "claude": ClaudeBackend(),
    "dsh": DshBackend(),
    "zcode": ZCodeBackend(),
}


def register_backend(backend: AgentBackend) -> None:
    key = (backend.name or "").strip().lower()
    if not key:
        raise ValueError("AgentBackend.name must be non-empty")
    _BACKENDS[key] = backend


def unregister_backend(name: str) -> None:
    key = (name or "").strip().lower()
    _BACKENDS.pop(key, None)


def list_backends() -> list[str]:
    return sorted(_BACKENDS.keys())


def get_backend(name: str | None = None) -> AgentBackend:
    if name is None:
        with state.cfg_lock:
            raw = state.cfg.get("backend") or "agy"
    else:
        raw = name
    key = str(raw).strip().lower() or "agy"
    backend = _BACKENDS.get(key)
    if backend is None:
        avail = ", ".join(list_backends())
        raise KeyError(f"Unknown GravBox backend {key!r} (available: {avail})")
    return backend


def get_owner_backend() -> AgentBackend:
    """Resolve the configured Admin/Owner backend (`owner_backend` > `backend` > `agy`)."""
    with state.cfg_lock:
        raw = state.cfg.get("owner_backend") or state.cfg.get("backend") or "agy"
    return get_backend(str(raw))


def get_guest_backend() -> AgentBackend:
    """Resolve the configured Guest/Group sandbox backend (`guest_backend` > `backend` > `agy`)."""
    with state.cfg_lock:
        raw = state.cfg.get("guest_backend") or state.cfg.get("backend") or "agy"
    return get_backend(str(raw))


def get_backend_for_context(ctx: state.RequestContext) -> AgentBackend:
    """Return the active backend for this RequestContext (supports split Owner vs Guest backends)."""
    return get_owner_backend() if (ctx.is_owner_p2p or ctx.unsandboxed) else get_guest_backend()
