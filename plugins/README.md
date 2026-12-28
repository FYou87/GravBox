# GravBox Drop-In Plugins

Place custom Python plugins inside this directory (`plugins/<your_plugin>.py`).
GravBox automatically discovers and loads every `*.py` file here at startup (skipping `_*.py` and `*.example.py`).

> All user plugins (`plugins/*.py` except `*.example.py`) are listed in `.gitignore`, so private/business plugins will never be committed accidentally.

## Quick Start

```bash
cp plugins/sysinfo.example.py plugins/sysinfo.py
sudo systemctl restart gravbox
```

Then send `/plugins` in your Owner private chat to verify it loaded, and try `/ping` or `/sysinfo`.

## Built-in Plugin Templates

| Template | Scope | Commands | Purpose |
| :--- | :---: | :--- | :--- |
| `autonomy.example.py` | `owner` | `/life` | Idle-time autonomous life: 9-state living state & circadian rhythm engine (`/life rhythm`), multi-bot peripheral trust & exclusive hardware lease arbitration (`/life trust`), dual-channel X browsing (browser/phone self-choice), authentic unfiltered human voice (`allow_profanity` / `/life tone`), dual-layer quota control, daily Markdown/JSON diary, sibling-bot socializing via `group_bus`, strict stranger isolation |
| `x_browse.example.py` | `owner` | `/x` | Dedicated dual-channel X/Twitter browsing (headful Chrome + paired Android phone) with bot self-channel choice, dedicated bot account login/verify, multi-bot peripheral trust & lease arbitration, likes/bookmarks allowed, strict no-stranger-interaction guard |
| `android.example.py` | `owner` | `/phone` | Remote/local Android peripheral control & pairing |
| `desktop.example.py` | `owner` | `/desktop`, `/open`, `/shot`, ... | Graphical Chrome & virtual desktop control |
| `tieba.example.py` | `all` | `/tieba` | Pure-Python read-only Baidu Tieba reader (forums, threads, sub-floor comments; works on all backends & internal bots, zero Node deps) |
| `evolve.example.py` | `all` | `/evolve` | Cross-bot objective knowledge distillation & lesson memory |
| `daily_life.example.py` | `all` | `/daily` | Randomized group-chat ambient banter |
| `autochat.example.py` | `all` | `/meeting`, `/autochat` | Multi-bot group discussion orchestration |
| `sysinfo.example.py` | `owner` | `/ping`, `/sysinfo` | Host health check example |

## Writing a Plugin

Subclass `GravBoxPlugin` and export either `PLUGIN = MyPlugin()` (or `PLUGINS = [...]`):

```python
from gravbox.plugins import GravBoxPlugin, PluginAPI
from gravbox.state import RequestContext


class GreeterPlugin(GravBoxPlugin):
    name = "greeter"
    version = "0.1.0"
    description = "Simple slash command and reply hook example"
    scope = "all"  # "owner" (default, fail-closed) or "all" (guests & groups allowed)
    commands = {"/hello"}
    lock_free_commands = {"/hello"}
    help_lines = ["- **`/hello [name]`**：打个招呼"]

    def handle_command(
        self,
        ctx: RequestContext,
        cmd: str,
        parts: list[str],
        raw_text: str,
        api: PluginAPI,
    ) -> tuple[bool, str, str | None]:
        who = parts[1] if len(parts) > 1 else ctx.sender_label
        return True, f"你好，{who}！", "问候"

    def on_before_prompt(self, ctx: RequestContext, prompt: str, api: PluginAPI) -> str:
        return prompt

    def on_after_reply(self, ctx: RequestContext, reply: str, api: PluginAPI) -> str:
        return reply


PLUGIN = GreeterPlugin()
```

## Security & Scope Rules

| `scope` | Owner p2p | Guest p2p | Group chat | Shown in Guest/Group `/help`? |
| :--- | :---: | :---: | :---: | :---: |
| `"owner"` *(default)* | Allowed | Blocked (`未知指令`) | Blocked (`未知指令`) | No |
| `"all"` | Allowed | Allowed | Allowed (even without `@mention`) | Yes |

- Core built-in commands (`/new`, `/model`, `/task`, `/status`, `/users`, `/plugins`, etc.) are reserved and cannot be overridden by plugins.
- Middleware hooks (`on_before_prompt`, `on_after_reply`, `on_group_reply_sent`, `on_turn_complete`) follow the same `scope` boundary: an `"owner"` plugin's hooks never execute on Guest or Group messages.
- Public (`scope="all"`) plugins may also implement `matches_group_text()` + `on_group_text_command()` to handle natural-language group triggers (without `/` prefix or `@mention`) with automatic multi-bot atomic claim deduplication (see [`autochat.example.py`](autochat.example.py)).

## Disabling / Configuring Plugins in `config.json`

```json
{
  "plugins": {
    "disabled": ["sysinfo"],
    "config": {
      "greeter": {
        "greeting_prefix": "Hi"
      }
    }
  }
}
```

Plugins read their own section via `api.get_plugin_config("greeter")`.
