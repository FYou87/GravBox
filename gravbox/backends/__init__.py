"""Agent CLI backend abstraction (`agy`, `opencode`, `codex`, `claude`, `dsh`)."""

from .agy import AgyBackend
from .base import AgentBackend
from .claude import ClaudeBackend
from .codex import CodexBackend
from .dsh import DshBackend
from .opencode import OpenCodeBackend
from .registry import (
    get_backend,
    get_backend_for_context,
    get_guest_backend,
    get_owner_backend,
    list_backends,
    register_backend,
    unregister_backend,
)

__all__ = [
    "AgentBackend",
    "AgyBackend",
    "ClaudeBackend",
    "CodexBackend",
    "DshBackend",
    "OpenCodeBackend",
    "get_backend",
    "get_backend_for_context",
    "get_guest_backend",
    "get_owner_backend",
    "list_backends",
    "register_backend",
    "unregister_backend",
]
