"""Backend registry mapping backend names (e.g. `agy`, future `codex`/`dsh`) to implementations."""

from __future__ import annotations

from .. import state
from .agy import AgyBackend
from .base import AgentBackend
from .opencode import OpenCodeBackend

_BACKENDS: dict[str, AgentBackend] = {
    "agy": AgyBackend(),
    "opencode": OpenCodeBackend(),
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
