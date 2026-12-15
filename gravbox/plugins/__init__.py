"""GravBox drop-in plugin system (`plugins/*.py` + legacy `custom_commands.py`)."""

from .base import GravBoxPlugin, PluginAPI
from .manager import PluginManager, plugin_manager

__all__ = ["GravBoxPlugin", "PluginAPI", "PluginManager", "plugin_manager"]
