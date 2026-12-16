"""Agent CLI backend abstraction (`agy`, `opencode`, future `codex`, `dsh`, `claude`, etc.)."""

from .agy import AgyBackend
from .base import AgentBackend
from .opencode import OpenCodeBackend
from .registry import get_backend, list_backends, register_backend, unregister_backend

__all__ = [
    "AgentBackend",
    "AgyBackend",
    "OpenCodeBackend",
    "get_backend",
    "list_backends",
    "register_backend",
    "unregister_backend",
]
