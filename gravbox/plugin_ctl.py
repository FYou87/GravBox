"""Owner host CLI helper for discovering and invoking loaded GravBox plugins safely.

Usage:
    python3 -m gravbox.plugin_ctl list [--json]
    python3 -m gravbox.plugin_ctl run <cmd> [args...]

Security:
    - Intended strictly for Owner host-side usage (never mounted inside guest sandboxes).
    - Invokes commands strictly through `plugin_manager` (core reserved commands rejected).
    - NEVER prints secrets, tokens, or raw `config.json` contents.
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from typing import Any

from . import state
from .group_bus import group_bus
from .plugins import PluginAPI, plugin_manager


def _get_plugin_config_safe(plugin_name: str) -> dict[str, Any]:
    with state.cfg_lock:
        p_cfg = state.cfg.get("plugins") or {}
        if not isinstance(p_cfg, dict):
            return {}
        cfg_map = p_cfg.get("config") or {}
        if not isinstance(cfg_map, dict):
            return {}
        val = cfg_map.get(plugin_name) or cfg_map.get(plugin_name.lower()) or {}
        return dict(val) if isinstance(val, dict) else {}


def build_owner_context() -> state.RequestContext:
    """Build a synthetic host Owner p2p RequestContext without mutating users_acl.json."""
    owners = sorted(state.get_owner_open_ids())
    owner_id = owners[0] if owners else "ou_cli_owner"
    with state.cfg_lock:
        extra_img = tuple(state.cfg.get("owner_image_roots") or ())
        extra_file = tuple(state.cfg.get("owner_file_roots") or ())
    return state.RequestContext(
        chat_id="oc_cli_owner",
        chat_type="p2p",
        sender_open_id=owner_id,
        sender_label="Owner",
        is_owner_p2p=True,
        session_key=f"p2p:{owner_id}:oc_cli_owner",
        legacy_session_key=None,
        workspace_dir=state.BASE_DIR,
        inbox_dir=state.BASE_DIR / "media" / "inbox",
        out_dir=state.BASE_DIR / "media",
        image_allowed_roots=state.OWNER_IMAGE_ALLOWED_ROOTS + extra_img,
        file_allowed_roots=state.OWNER_FILE_ALLOWED_ROOTS + extra_file,
        is_owner_sender=True,
        unsandboxed=True,
    )


def build_cli_plugin_api() -> PluginAPI:
    """Build a PluginAPI for CLI invocation (works even if Feishu SDK is unavailable)."""
    try:
        from . import commands

        return commands.build_plugin_api()
    except Exception:
        pass

    try:
        from . import models

        get_model_fn = models.get_session_model
    except Exception:
        get_model_fn = lambda _ctx: None  # noqa: E731

    return PluginAPI(
        base_dir=state.BASE_DIR,
        logger=state.log,
        run_tool_script=state.run_tool_script,
        get_session_model=get_model_fn,
        send_reply=lambda *a, **kw: "",
        spawn_subagent=lambda *a, **kw: (False, "", "subagent unavailable in CLI mode"),
        get_plugin_config=_get_plugin_config_safe,
        group_bus=group_bus,
    )


def _load_config_quietly() -> None:
    """Load GravBox config into `state.cfg` without ever printing config contents or secrets."""
    try:
        cfg = state.load_config()
        with state.cfg_lock:
            state.cfg = cfg
    except (FileNotFoundError, ValueError):
        with state.cfg_lock:
            if not isinstance(state.cfg, dict):
                state.cfg = {}


def _collect_safe_plugin_list() -> list[dict[str, Any]]:
    """Return non-secret metadata for all currently loaded plugins."""
    items: list[dict[str, Any]] = []
    with plugin_manager._lock:
        for p in plugin_manager._plugins:
            items.append(
                {
                    "name": p.name,
                    "version": p.version,
                    "scope": p.scope,
                    "commands": sorted(p.commands or ()),
                    "description": str(getattr(p, "description", "") or "").strip(),
                    "agent_instructions": str(getattr(p, "agent_instructions", "") or "").strip(),
                    "source": plugin_manager._sources.get(p.name, "runtime"),
                }
            )
    return items


def format_plugin_list(items: list[dict[str, Any]], as_json: bool = False) -> str:
    if as_json:
        return json.dumps(items, ensure_ascii=False, indent=2)
    if not items:
        return "No loaded plugins found."
    lines: list[str] = [f"Loaded plugins ({len(items)}):"]
    for item in items:
        cmds = ", ".join(item["commands"]) if item["commands"] else "(hooks only)"
        desc = f" — {item['description']}" if item["description"] else ""
        lines.append(f"- {item['name']} v{item['version']} [{item['scope']}] {cmds}{desc}")
        if item["agent_instructions"]:
            lines.append(f"  instructions: {item['agent_instructions']}")
    return "\n".join(lines)


def _build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python3 -m gravbox.plugin_ctl",
        description="Owner host CLI helper to list or invoke loaded GravBox plugins.",
    )
    sub = parser.add_subparsers(dest="action", required=True)

    p_list = sub.add_parser("list", help="List loaded plugins, commands, and agent instructions.")
    p_list.add_argument("--json", action="store_true", dest="as_json", help="Emit JSON metadata.")

    p_run = sub.add_parser("run", help="Invoke a loaded plugin command as Owner.")
    p_run.add_argument("cmd", help="Plugin command (e.g. /ping, /sysinfo, /phone).")
    p_run.add_argument("args", nargs=argparse.REMAINDER, help="Optional command arguments.")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_arg_parser()
    ns = parser.parse_args(argv)

    root_logger = logging.getLogger()
    prev_state_level = state.log.level
    prev_root_level = root_logger.level
    prev_streams: list[tuple[logging.StreamHandler, Any]] = []
    for h in root_logger.handlers:
        if isinstance(h, logging.StreamHandler) and getattr(h, "stream", None) is sys.stdout:
            prev_streams.append((h, h.stream))
            h.stream = sys.stderr
    state.log.setLevel(logging.WARNING)
    root_logger.setLevel(logging.WARNING)

    try:
        _load_config_quietly()
        ctx = build_owner_context()
        api = build_cli_plugin_api()
        plugin_manager.load_all(api=api, force=True)

        if ns.action == "list":
            items = _collect_safe_plugin_list()
            print(format_plugin_list(items, as_json=bool(ns.as_json)))
            return 0

        if ns.action == "run":
            raw_parts = [ns.cmd, *(ns.args or [])]
            raw_line = " ".join(p for p in raw_parts if p is not None).strip()
            if not raw_line:
                print("Error: empty command.", file=sys.stderr)
                return 2
            first_tok = raw_line.split()[0]
            if not first_tok.startswith("/"):
                cand = f"/{first_tok.lower()}"
                with plugin_manager._lock:
                    if cand in plugin_manager._cmd_map:
                        rest = raw_line[len(first_tok) :]
                        raw_line = f"{cand}{rest}"

            handled, reply, title = plugin_manager.invoke_plugin_command_for_agent(ctx, raw_line, api)
            if not handled:
                print(f"Command not handled or rejected: {first_tok}", file=sys.stderr)
                return 1
            if title and title.strip() and reply and reply.strip():
                print(f"[{title.strip()}]\n{reply.strip()}")
            elif reply:
                print(reply.strip())
            return 0

        return 2
    finally:
        plugin_manager.reset()
        state.log.setLevel(prev_state_level)
        root_logger.setLevel(prev_root_level)
        for h, orig_stream in prev_streams:
            h.stream = orig_stream


if __name__ == "__main__":
    raise SystemExit(main())
