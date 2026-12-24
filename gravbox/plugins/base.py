"""Base classes and public helper API for GravBox plugins."""

from __future__ import annotations

from dataclasses import dataclass
import logging
from pathlib import Path
from typing import Any, Callable

from .. import state


@dataclass(frozen=True)
class PluginAPI:
    """Safe runtime helpers injected into plugins during lifecycle hooks."""

    base_dir: Path
    logger: logging.Logger
    run_tool_script: Callable[..., str]
    get_session_model: Callable[[state.RequestContext], str | None]
    send_reply: Callable[..., Any]
    spawn_subagent: Callable[..., tuple[bool, str, str]]
    get_plugin_config: Callable[[str], dict[str, Any]]
    group_bus: Any = None


class GravBoxPlugin:
    """
    Base class for drop-in GravBox plugins placed under `<BASE_DIR>/plugins/*.py`.

    Attributes:
        name: Unique plugin identifier (defaults to module stem or class name).
        version: Human-readable version string.
        description: One-line description displayed in `/plugins`.
        scope:
            - `"owner"` (default, fail-closed): Only reachable in Owner p2p chat;
              hidden from Guest/Group `/help` and completely invisible to non-owners.
            - `"all"`: Callable by Owner, Guest p2p, and Group chats (also allowed
              in groups without `@mention`).
        commands: Slash commands owned by this plugin (e.g. `{"/ping", "/sysinfo"}`).
        lock_free_commands: Optional subset of `commands` that execute without waiting
            for an in-flight conversational turn on the same session lock.
        help_lines: Markdown bullet lines shown inside `/help` for authorized scopes.
        agent_instructions: Optional concise guidance telling the AI Agent when and how
            to use this plugin (injected strictly for authorized scopes only).
    """

    name: str = ""
    version: str = "0.1.0"
    description: str = ""
    scope: str = "owner"
    commands: set[str] | tuple[str, ...] = ()
    lock_free_commands: set[str] | tuple[str, ...] = ()
    help_lines: list[str] | tuple[str, ...] = ()
    agent_instructions: str = ""

    def on_load(self, api: PluginAPI) -> None:
        """Called once when the plugin is loaded."""

    def on_unload(self) -> None:
        """Called when the plugin manager resets or shuts down."""

    def handle_command(
        self,
        ctx: state.RequestContext,
        cmd: str,
        parts: list[str],
        raw_text: str,
        api: PluginAPI,
    ) -> tuple[bool, str, str | None]:
        """Handle a slash command claimed in `commands`. Return `(handled, reply, title)`."""
        return False, "", None

    def on_before_prompt(
        self,
        ctx: state.RequestContext,
        prompt: str,
        api: PluginAPI,
    ) -> str:
        """Optional middleware to transform or enrich the prompt before sending to the backend."""
        return prompt

    def on_before_agent_run(
        self,
        ctx: state.RequestContext,
        prompt: str,
        model: str | None,
        api: PluginAPI,
    ) -> dict[str, Any] | None:
        """Optional pre-execution hook. Return None to pass through unchanged, or a dict with any of:
        {'block': True, 'reply': '...', 'title': '...'}, {'model': '<override>'}, {'prompt': '<new_prompt>'}."""
        return None

    def on_after_reply(
        self,
        ctx: state.RequestContext,
        reply: str,
        api: PluginAPI,
    ) -> str:
        """Optional middleware to post-process the backend reply before sending to Feishu."""
        return reply

    def on_group_reply_sent(
        self,
        ctx: state.RequestContext,
        reply: str,
        meta: dict[str, Any],
        api: PluginAPI,
    ) -> None:
        """Optional hook called after this bot sends a reply in a group chat."""

    def on_turn_complete(
        self,
        ctx: state.RequestContext,
        event: dict[str, Any],
        api: PluginAPI,
    ) -> None:
        """
        Optional hook called after every conversational turn or background subagent finishes
        (both successes and failures/timeouts, in DM and Group chats).
        `event` includes: `user_text`, `reply_text`, `ok`, `dt`, `backend`, `bot_handle`,
        `source` ('interactive'|'handoff'|'banter'|'subagent'), `msg_id`, `is_timeout`.
        """

    def matches_group_text(
        self,
        chat_id: str,
        text: str,
        api: PluginAPI,
    ) -> bool:
        """
        Lightweight pre-check for public (`scope="all"`) plugins that want to intercept
        natural-language group triggers (without `/` prefix). Only called for non-slash
        group text messages; returning True allows atomic multi-bot claim before dispatch.
        """
        return False

    def on_group_text_command(
        self,
        ctx: state.RequestContext,
        text: str,
        meta: dict[str, Any],
        api: PluginAPI,
    ) -> tuple[bool, str, str | None]:
        """
        Handle a natural-language group trigger matched by `matches_group_text`.
        Return `(handled, reply, title)` (use `title=None` for a clean plain-text bubble).
        """
        return False, "", None
