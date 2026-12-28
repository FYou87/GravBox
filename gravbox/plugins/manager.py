"""Plugin auto-discovery, RBAC scope enforcement, and lifecycle dispatch."""

from __future__ import annotations

import importlib.util
import inspect
import os
from pathlib import Path
import sys
import threading
from typing import Any

from .. import state
from .base import GravBoxPlugin, PluginAPI

CORE_RESERVED_COMMANDS: frozenset[str] = frozenset(
    {
        "/new",
        "/reset",
        "新对话",
        "重置对话",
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
)


class _LegacyCustomCommandsPlugin(GravBoxPlugin):
    """Adapter wrapping a v1.0 `<BASE_DIR>/custom_commands.py` file as an Owner-only plugin."""

    name = "custom_commands"
    version = "legacy"
    description = "Legacy custom_commands.py owner-only command hook"
    scope = "owner"

    def __init__(self, mod: Any) -> None:
        self._mod = mod
        raw_cmds = getattr(mod, "OWNER_COMMANDS", None) or ()
        self.commands = {str(c).strip().lower() for c in raw_cmds if str(c).strip()}
        raw_help = getattr(mod, "HELP_LINES", None) or ()
        self.help_lines = [str(line) for line in raw_help if str(line).strip()]

    def handle_command(
        self,
        ctx: state.RequestContext,
        cmd: str,
        parts: list[str],
        raw_text: str,
        api: PluginAPI,
    ) -> tuple[bool, str, str | None]:
        fn = getattr(self._mod, "handle_custom_command", None)
        if not callable(fn):
            return False, "", None
        helpers = {
            "base_dir": api.base_dir,
            "run_tool_script": api.run_tool_script,
            "get_session_model": api.get_session_model,
        }
        return fn(ctx, cmd, parts, raw_text, helpers)


class PluginManager:
    """Discovers, validates, and executes GravBox plugins with strict scope isolation."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._loaded_base_dir: Path | None = None
        self._plugins: list[GravBoxPlugin] = []
        self._sources: dict[str, str] = {}
        self._cmd_map: dict[str, GravBoxPlugin] = {}
        self._owner_commands: set[str] = set()
        self._group_direct_commands: set[str] = set()
        self._lock_free_commands: set[str] = set()
        self._load_errors: dict[str, str] = {}

    def reset(self) -> None:
        with self._lock:
            for p in list(self._plugins):
                try:
                    p.on_unload()
                except Exception as exc:
                    state.log.warning("Plugin %s on_unload error: %s", getattr(p, "name", "?"), exc)
            self._loaded_base_dir = None
            self._plugins.clear()
            self._sources.clear()
            self._cmd_map.clear()
            self._owner_commands.clear()
            self._group_direct_commands.clear()
            self._lock_free_commands.clear()
            self._load_errors.clear()

    def _get_plugin_filter(self) -> tuple[set[str], set[str]]:
        with state.cfg_lock:
            p_cfg = state.cfg.get("plugins") or {}
        if not isinstance(p_cfg, dict):
            return set(), set()
        disabled = {str(x).strip().lower() for x in (p_cfg.get("disabled") or []) if str(x).strip()}
        enabled = {str(x).strip().lower() for x in (p_cfg.get("enabled") or []) if str(x).strip()}
        return enabled, disabled

    def _is_plugin_allowed_by_config(self, name: str, stem: str = "") -> bool:
        enabled, disabled = self._get_plugin_filter()
        keys = {k for k in (name.lower(), stem.lower()) if k}
        if keys & disabled:
            return False
        if enabled and not (keys & enabled):
            return False
        return True

    def register_plugin(
        self,
        plugin: GravBoxPlugin,
        api: PluginAPI | None = None,
        source: str = "runtime",
        stem: str = "",
    ) -> bool:
        with self._lock:
            pname = (plugin.name or stem or plugin.__class__.__name__).strip()
            plugin.name = pname
            if not self._is_plugin_allowed_by_config(pname, stem=stem):
                state.log.info("Skipped disabled plugin %s (source=%s)", pname, source)
                return False

            # Fail-closed scope normalization
            raw_scope = str(getattr(plugin, "scope", "owner") or "owner").strip().lower()
            if raw_scope not in ("owner", "all"):
                state.log.warning(
                    "Plugin %s declared invalid scope %r; forcing fail-closed scope='owner'",
                    pname,
                    raw_scope,
                )
                raw_scope = "owner"
            plugin.scope = raw_scope

            if any(existing.name.lower() == pname.lower() for existing in self._plugins):
                state.log.warning("Duplicate plugin name %r from %s ignored", pname, source)
                return False

            norm_cmds = {str(c).strip().lower() for c in (plugin.commands or ()) if str(c).strip()}
            norm_lock_free = {
                str(c).strip().lower() for c in (plugin.lock_free_commands or ()) if str(c).strip()
            }

            if api is not None:
                try:
                    plugin.on_load(api)
                except Exception as exc:
                    state.log.exception("Plugin %s on_load failed: %s", pname, exc)
                    self._load_errors[pname] = f"on_load error: {exc}"
                    return False

            accepted_cmds: set[str] = set()
            for cmd in sorted(norm_cmds):
                if cmd in CORE_RESERVED_COMMANDS:
                    state.log.warning("Plugin %s cannot override core command %s; ignored", pname, cmd)
                    continue
                if cmd in self._cmd_map:
                    state.log.warning(
                        "Plugin %s command %s conflicts with %s; ignored",
                        pname,
                        cmd,
                        self._cmd_map[cmd].name,
                    )
                    continue
                self._cmd_map[cmd] = plugin
                accepted_cmds.add(cmd)
                if raw_scope == "owner":
                    self._owner_commands.add(cmd)
                else:
                    if cmd.startswith("/"):
                        self._group_direct_commands.add(cmd)
                if cmd in norm_lock_free:
                    self._lock_free_commands.add(cmd)

            plugin.commands = accepted_cmds
            self._plugins.append(plugin)
            self._sources[pname] = source
            state.log.info(
                "Loaded plugin %s v%s (scope=%s, cmds=%s, source=%s)",
                pname,
                plugin.version,
                raw_scope,
                sorted(accepted_cmds),
                source,
            )
            return True

    def _extract_plugins_from_module(self, mod: Any, stem: str) -> list[GravBoxPlugin]:
        if hasattr(mod, "PLUGINS") and isinstance(mod.PLUGINS, (list, tuple)):
            return [p for p in mod.PLUGINS if isinstance(p, GravBoxPlugin)]
        if hasattr(mod, "PLUGIN") and isinstance(mod.PLUGIN, GravBoxPlugin):
            return [mod.PLUGIN]
        factory = getattr(mod, "create_plugin", None)
        if callable(factory):
            res = factory()
            if isinstance(res, GravBoxPlugin):
                return [res]
            if isinstance(res, (list, tuple)):
                return [p for p in res if isinstance(p, GravBoxPlugin)]
        found: list[GravBoxPlugin] = []
        for _, obj in inspect.getmembers(mod, inspect.isclass):
            if issubclass(obj, GravBoxPlugin) and obj is not GravBoxPlugin and obj.__module__ == mod.__name__:
                found.append(obj())
        for inst in found:
            if not inst.name:
                inst.name = stem
        return found

    def load_all(self, api: PluginAPI | None = None, force: bool = False) -> None:
        with self._lock:
            base = state.BASE_DIR
            if not force and self._loaded_base_dir == base:
                return
            if force or (self._loaded_base_dir is not None and self._loaded_base_dir != base):
                self.reset()
            self._loaded_base_dir = base

            plugin_dirs: list[tuple[Path, str]] = [(base / "plugins", "plugins")]
            shared_raw = (os.environ.get("GRAVBOX_SHARED_PLUGINS_DIR") or "").strip()
            if shared_raw:
                try:
                    shared_plugins = Path(shared_raw)
                    if shared_plugins.is_dir() and shared_plugins.resolve() != (base / "plugins").resolve():
                        plugin_dirs.append((shared_plugins, "shared:plugins"))
                except Exception:
                    pass

            seen_stems: set[str] = set()
            for plugins_dir, src_prefix in plugin_dirs:
                if not plugins_dir.is_dir():
                    continue
                for py_file in sorted(plugins_dir.glob("*.py")):
                    fname = py_file.name
                    if fname.startswith("_") or fname.endswith(".example.py"):
                        continue
                    stem = py_file.stem
                    if stem in seen_stems:
                        continue
                    seen_stems.add(stem)
                    _, disabled_set = self._get_plugin_filter()
                    if stem.lower() in disabled_set:
                        state.log.info("Skipped disabled plugin file %s (source=%s)", fname, src_prefix)
                        continue
                    mod_name = f"gravbox_user_plugin_{stem}"
                    try:
                        spec = importlib.util.spec_from_file_location(mod_name, str(py_file))
                        if not spec or not spec.loader:
                            self._load_errors[fname] = "invalid module spec"
                            continue
                        mod = importlib.util.module_from_spec(spec)
                        sys.modules[mod_name] = mod
                        try:
                            spec.loader.exec_module(mod)
                        except Exception:
                            sys.modules.pop(mod_name, None)
                            raise
                        instances = self._extract_plugins_from_module(mod, stem)
                        if not instances:
                            state.log.debug("Plugin file %s exported no GravBoxPlugin instances", fname)
                            continue
                        for inst in instances:
                            self.register_plugin(inst, api=api, source=f"{src_prefix}/{fname}", stem=stem)
                    except Exception as exc:
                        state.log.exception("Failed to load plugin %s: %s", fname, exc)
                        self._load_errors[fname] = str(exc)

            # Backward-compatible legacy `<BASE_DIR>/custom_commands.py`
            legacy_file = base / "custom_commands.py"
            if legacy_file.is_file():
                try:
                    spec = importlib.util.spec_from_file_location("gravbox_legacy_custom_commands", str(legacy_file))
                    if spec and spec.loader:
                        mod = importlib.util.module_from_spec(spec)
                        sys.modules["gravbox_legacy_custom_commands"] = mod
                        try:
                            spec.loader.exec_module(mod)
                        except Exception:
                            sys.modules.pop("gravbox_legacy_custom_commands", None)
                            raise
                        self.register_plugin(
                            _LegacyCustomCommandsPlugin(mod),
                            api=api,
                            source="custom_commands.py",
                            stem="custom_commands",
                        )
                except Exception as exc:
                    state.log.exception("Failed to load legacy custom_commands.py: %s", exc)
                    self._load_errors["custom_commands.py"] = str(exc)

    def ensure_loaded(self, api: PluginAPI | None = None) -> None:
        if self._loaded_base_dir != state.BASE_DIR:
            self.load_all(api=api, force=False)

    def get_owner_commands(self) -> set[str]:
        with self._lock:
            return set(self._owner_commands)

    def get_group_direct_commands(self) -> set[str]:
        with self._lock:
            return set(self._group_direct_commands)

    def get_lock_free_commands(self) -> set[str]:
        with self._lock:
            return set(self._lock_free_commands)

    def get_help_lines(self, ctx: state.RequestContext) -> list[str]:
        with self._lock:
            lines: list[str] = []
            for p in self._plugins:
                if p.scope == "owner" and not ctx.is_owner_p2p:
                    continue
                for line in p.help_lines or ():
                    s = str(line).strip()
                    if s:
                        lines.append(s)
            return lines

    def list_plugins(self) -> list[dict[str, Any]]:
        with self._lock:
            return [
                {
                    "name": p.name,
                    "version": p.version,
                    "scope": p.scope,
                    "commands": sorted(p.commands or ()),
                    "description": p.description,
                    "source": self._sources.get(p.name, "runtime"),
                    "has_agent_instructions": bool(str(getattr(p, "agent_instructions", "") or "").strip()),
                }
                for p in self._plugins
            ]

    def get_load_errors(self) -> dict[str, str]:
        with self._lock:
            return dict(self._load_errors)

    def dispatch_command(
        self,
        ctx: state.RequestContext,
        cmd: str,
        parts: list[str],
        raw_text: str,
        api: PluginAPI,
        scope_filter: str | None = None,
    ) -> tuple[bool, str, str | None]:
        with self._lock:
            plugin = self._cmd_map.get(cmd)
            if plugin is None:
                # Allow legacy custom_commands.py fallback even if OWNER_COMMANDS wasn't declared
                legacy_candidates = [
                    p for p in self._plugins if isinstance(p, _LegacyCustomCommandsPlugin)
                ]
            else:
                legacy_candidates = []

        candidates = [plugin] if plugin is not None else legacy_candidates
        for target in candidates:
            if scope_filter is not None and target.scope != scope_filter:
                continue
            # Defense-in-depth RBAC check
            if target.scope == "owner" and not ctx.is_owner_p2p:
                continue
            try:
                handled, reply, title = target.handle_command(ctx, cmd, parts, raw_text, api)
                if handled:
                    return True, reply, title
            except Exception as exc:
                state.log.exception("Plugin %s error on %s: %s", target.name, cmd, exc)
                err_txt = (
                    f"插件 `{target.name}` 执行 `{cmd}` 异常：{exc}"
                    if ctx.is_owner_p2p
                    else "⚠️ 指令执行异常，请稍后重试。"
                )
                return True, err_txt, "插件异常"
        return False, "", None

    def build_agent_plugins_context(self, ctx: state.RequestContext) -> str:
        """
        Build a compact prompt block advertising authorized loaded plugins for Agent discovery.
        Strict RBAC: `scope == "owner"` plugins are NEVER exposed outside `ctx.is_owner_p2p`.
        """
        with state.cfg_lock:
            p_cfg = state.cfg.get("plugins")
        if isinstance(p_cfg, dict) and not bool(p_cfg.get("agent_discovery", True)):
            return ""

        with self._lock:
            plugins = list(self._plugins)

        entries: list[str] = []
        for p in plugins:
            # Fail-closed RBAC: only `scope == "all"` is visible outside Owner p2p
            if p.scope != "all" and not ctx.is_owner_p2p:
                continue
            cmds = sorted(p.commands or ())
            instr = str(getattr(p, "agent_instructions", "") or "").strip()
            if not cmds and not instr:
                continue
            desc = str(getattr(p, "description", "") or "").strip()
            cmds_txt = ", ".join(f"`{c}`" for c in cmds) if cmds else "无指令"
            header = f"- **{p.name}** ({cmds_txt})"
            if desc:
                header += f"：{desc}"
            if instr:
                entries.append(f"{header}\n  说明：{instr[:600]}")
            else:
                entries.append(header)

        if not entries:
            return ""

        if ctx.is_owner_p2p:
            usage_line = (
                "调用方式：可在回复中输出 `[[PLUGIN:/指令 参数]]`（系统自动按当前权限执行并附回结果），"
                "也可在宿主机命令行执行 `python3 -m gravbox.plugin_ctl list` / `python3 -m gravbox.plugin_ctl run <指令> [参数...]` "
                "或各插件说明中注明的工具 CLI。仅在确实需要插件能力时再调用。"
            )
        else:
            usage_line = (
                "调用方式：如需调用上述授权指令，可在回复中输出 `[[PLUGIN:/指令 参数]]`"
                "（系统将按当前权限执行并附回结果）。仅在确实需要插件能力时再调用。"
            )

        body = "\n".join(entries)
        return (
            "[当前权限可用的已加载插件能力]\n"
            f"{body}\n"
            f"{usage_line}\n"
            "[/当前权限可用的已加载插件能力]"
        )

    def run_before_agent_run(
        self,
        ctx: state.RequestContext,
        prompt: str,
        model: str | None,
        api: PluginAPI,
    ) -> tuple[bool, str, str | None, str, str | None]:
        """
        Run `on_before_agent_run` hooks across authorized plugins.
        Returns `(blocked, reply, title, final_prompt, final_model)`.
        """
        with self._lock:
            plugins = list(self._plugins)
        cur_prompt = prompt
        cur_model = model
        for p in plugins:
            if p.scope != "all" and not ctx.is_owner_p2p:
                continue
            try:
                res = p.on_before_agent_run(ctx, cur_prompt, cur_model, api)
            except Exception as exc:
                state.log.exception("Plugin %s on_before_agent_run error: %s", p.name, exc)
                continue
            if not isinstance(res, dict):
                continue
            if "prompt" in res and isinstance(res["prompt"], str):
                cur_prompt = res["prompt"]
            if "model" in res and isinstance(res["model"], str):
                cur_model = res["model"].strip()
            if res.get("block"):
                blk_reply = str(res.get("reply") or "").strip()
                raw_title = res.get("title")
                blk_title = str(raw_title).strip() if isinstance(raw_title, str) and raw_title.strip() else None
                return True, blk_reply, blk_title, cur_prompt, cur_model
        return False, "", None, cur_prompt, cur_model

    def invoke_plugin_command_for_agent(
        self,
        ctx: state.RequestContext,
        raw_cmd_line: str,
        api: PluginAPI,
    ) -> tuple[bool, str, str | None]:
        """
        Invoke a loaded plugin command on behalf of an Agent (`[[PLUGIN:/cmd args]]` or `plugin_ctl`).
        Strictly rejects empty input, core reserved commands, and any owner-scoped plugin outside Owner p2p.
        """
        clean = (raw_cmd_line or "").strip()
        if not clean:
            return False, "", None
        parts = clean.split()
        cmd = parts[0].lower()
        if cmd in CORE_RESERVED_COMMANDS or cmd in state.OWNER_ONLY_CMDS:
            state.log.warning(
                "Rejected agent plugin invocation of reserved command %r (owner_p2p=%s)",
                cmd,
                ctx.is_owner_p2p,
            )
            return False, "", None

        with self._lock:
            plugin = self._cmd_map.get(cmd)
            is_owner_cmd = cmd in self._owner_commands
            has_legacy = any(isinstance(p, _LegacyCustomCommandsPlugin) for p in self._plugins)

        if plugin is None:
            if not (ctx.is_owner_p2p and has_legacy):
                return False, "", None
            return self.dispatch_command(ctx, cmd, parts, clean, api, scope_filter="owner")

        if (plugin.scope != "all" or is_owner_cmd) and not ctx.is_owner_p2p:
            state.log.warning(
                "Blocked unauthorized agent plugin invocation %r (plugin=%s scope=%s owner_p2p=%s)",
                cmd,
                plugin.name,
                plugin.scope,
                ctx.is_owner_p2p,
            )
            return False, "", None

        scope_filter = None if ctx.is_owner_p2p else "all"
        return self.dispatch_command(ctx, cmd, parts, clean, api, scope_filter=scope_filter)

    def run_before_prompt(
        self,
        ctx: state.RequestContext,
        prompt: str,
        api: PluginAPI,
    ) -> str:
        with self._lock:
            plugins = list(self._plugins)
        cur = prompt
        for p in plugins:
            if p.scope == "owner" and not ctx.is_owner_p2p:
                continue
            try:
                nxt = p.on_before_prompt(ctx, cur, api)
                if isinstance(nxt, str):
                    cur = nxt
            except Exception as exc:
                state.log.exception("Plugin %s on_before_prompt error: %s", p.name, exc)
        return cur

    def run_after_reply(
        self,
        ctx: state.RequestContext,
        reply: str,
        api: PluginAPI,
    ) -> str:
        with self._lock:
            plugins = list(self._plugins)
        cur = reply
        for p in plugins:
            if p.scope == "owner" and not ctx.is_owner_p2p:
                continue
            try:
                nxt = p.on_after_reply(ctx, cur, api)
                if isinstance(nxt, str):
                    cur = nxt
            except Exception as exc:
                state.log.exception("Plugin %s on_after_reply error: %s", p.name, exc)
        return cur

    def run_group_reply_sent(
        self,
        ctx: state.RequestContext,
        reply: str,
        meta: dict[str, Any],
        api: PluginAPI,
    ) -> None:
        if ctx.chat_type != "group":
            return
        with self._lock:
            plugins = list(self._plugins)
        for p in plugins:
            if p.scope == "owner" and not ctx.is_owner_p2p:
                continue
            try:
                p.on_group_reply_sent(ctx, reply, meta, api)
            except Exception as exc:
                state.log.exception("Plugin %s on_group_reply_sent error: %s", p.name, exc)

    def run_turn_complete(
        self,
        ctx: state.RequestContext,
        event: dict[str, Any],
        api: PluginAPI,
    ) -> None:
        """Notify authorized plugins after any interactive, handoff, or background subagent turn finishes."""
        with self._lock:
            plugins = list(self._plugins)
        for p in plugins:
            if p.scope == "owner" and not ctx.is_owner_p2p:
                continue
            try:
                p.on_turn_complete(ctx, event, api)
            except Exception as exc:
                state.log.exception("Plugin %s on_turn_complete error: %s", p.name, exc)

    def has_group_text_match(
        self,
        chat_id: str,
        text: str,
        api: PluginAPI,
    ) -> bool:
        """Return True if any loaded public (`scope="all"`) plugin matches this group text."""
        if not chat_id or not text:
            return False
        with self._lock:
            plugins = [p for p in self._plugins if p.scope == "all"]
        for p in plugins:
            try:
                if p.matches_group_text(chat_id, text, api):
                    return True
            except Exception as exc:
                state.log.exception("Plugin %s matches_group_text error: %s", p.name, exc)
        return False

    def dispatch_group_text(
        self,
        ctx: state.RequestContext,
        text: str,
        meta: dict[str, Any],
        api: PluginAPI,
    ) -> tuple[bool, str, str | None]:
        """Dispatch a matched natural-language group trigger to public (`scope="all"`) plugins."""
        if ctx.chat_type != "group" or not text:
            return False, "", None
        with self._lock:
            plugins = [p for p in self._plugins if p.scope == "all"]
        for p in plugins:
            try:
                handled, reply, title = p.on_group_text_command(ctx, text, meta, api)
                if handled:
                    return True, reply, title
            except Exception as exc:
                state.log.exception("Plugin %s on_group_text_command error: %s", p.name, exc)
        return False, "", None


plugin_manager = PluginManager()
