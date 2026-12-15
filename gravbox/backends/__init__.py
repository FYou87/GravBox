"""Agent CLI backend abstraction (`agy`, future `codex`, `dsh`, `claude`, etc.)."""

from .agy import AgyBackend
from .base import AgentBackend
from .registry import get_backend, list_backends, register_backend, unregister_backend

__all__ = [
    "AgentBackend",
    "AgyBackend",
    "get_backend",
    "list_backends",
    "register_backend",
    "unregister_backend",
]
