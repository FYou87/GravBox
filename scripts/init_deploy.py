#!/usr/bin/env python3
"""
GravBox Interactive First-Time Deployment Wizard.

Allows choosing ANY supported CLI agent backend (`agy`, `opencode`, `codex`,
`claude`, `dsh`, `zcode`) as the default/Admin agent (and optionally a different backend
for Guests/Groups), generates `config.json` (0600), seeds workspace templates
(`GEMINI.md`, `AGENTS.md`, `CLAUDE.md`, `MEMORY.md`, `PROFILE.md`), and prints
exact next commands for your chosen engine.

Usage:
  Interactive:      python3 scripts/init_deploy.py
  Non-interactive:  python3 scripts/init_deploy.py --backend claude --app-id cli_xxx --app-secret sec_xxx
"""

from __future__ import annotations

import argparse
import getpass
import json
import os
from pathlib import Path
import shutil
import sys

BACKENDS: list[tuple[str, str, str, str]] = [
    (
        "agy",
        "Google Antigravity CLI (agy) [默认推荐]",
        "agy login --no-browser",
        "su -s /bin/bash - agy-guest -c '/usr/local/bin/agy login --no-browser'",
    ),
    (
        "opencode",
        "OpenCode CLI (opencode) [内置免费模型 + 多模型聚合]",
        "opencode auth login",
        "su -s /bin/bash - agy-guest -c '/usr/local/bin/opencode --standalone auth login'",
    ),
    (
        "codex",
        "OpenAI Codex CLI (codex)",
        "codex login  (或设置 OPENAI_API_KEY)",
        "su -s /bin/bash - agy-guest -c '/usr/local/bin/codex login'  (或写入 /home/agy-guest/.gravbox_guest.env)",
    ),
    (
        "claude",
        "Anthropic Claude Code CLI (claude)",
        "claude login  (或设置 ANTHROPIC_API_KEY)",
        "su -s /bin/bash - agy-guest -c '/usr/local/bin/claude login'  (或写入 /home/agy-guest/.gravbox_guest.env)",
    ),
    (
        "dsh",
        "DeepSeek Harness CLI (dsh)",
        "配置 DEEPSEEK_API_KEY（或 dsh 配置）",
        "将 DEEPSEEK_API_KEY=... 写入 /home/agy-guest/.gravbox_guest.env (chmod 0600, chown agy-guest)",
    ),
    (
        "zcode",
        "Z.ai / Zhipu ZCode CLI (zcode) [GLM-5.4 编程引擎]",
        "配置 ~/.zcode/v2/provider_config.json（或 ZCODE_API_KEY / ZAI_API_KEY）",
        "复制 ~/.zcode 凭据给 agy-guest 或将 ZCODE_API_KEY=... 写入 /home/agy-guest/.gravbox_guest.env (chmod 0600)",
    ),
]
BACKEND_MAP = {item[0]: item for item in BACKENDS}


def _is_android_termux() -> bool:
    if (os.environ.get("TERMUX_VERSION") or "").strip():
        return True
    if "com.termux" in (os.environ.get("PREFIX") or ""):
        return True
    return os.path.exists("/data/data/com.termux")


def _resolve_sandbox_mode(raw_mode: str | None) -> str:
    mode = (raw_mode or "auto").strip().lower()
    if mode not in ("auto", "systemd", "local"):
        raise ValueError(f"Unsupported sandbox_mode {mode!r}; choose from auto, systemd, local")
    if mode in ("systemd", "local"):
        return mode
    if _is_android_termux():
        return "local"
    systemd_bin = os.environ.get("SYSTEMD_RUN_BIN", "/usr/bin/systemd-run")
    if os.name == "posix" and hasattr(os, "geteuid") and os.geteuid() == 0 and os.path.isfile(systemd_bin):
        return "systemd"
    return "local"


def _prompt(msg: str, default: str = "", secret: bool = False) -> str:
    suffix = f" [{default}]" if default and not secret else ""
    prompt_str = f"{msg}{suffix}: "
    raw = getpass.getpass(prompt_str) if secret else input(prompt_str)
    val = raw.strip()
    return val if val else default


def _choose_backend(title: str, default_key: str = "agy") -> str:
    print(f"\n{title}")
    for idx, (key, label, _, _) in enumerate(BACKENDS, 1):
        mark = " *" if key == default_key else ""
        print(f"  {idx}. {key:<9} — {label}{mark}")
    while True:
        choice = _prompt("输入编号或名称", default=default_key).lower()
        if choice.isdigit():
            i = int(choice)
            if 1 <= i <= len(BACKENDS):
                return BACKENDS[i - 1][0]
        if choice in BACKEND_MAP:
            return choice
        print(f"无效选择：{choice!r}，请输入 1~{len(BACKENDS)} 或 {', '.join(BACKEND_MAP)}。")


def _write_secure_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    try:
        os.chmod(tmp, 0o600)
    except Exception:
        pass
    os.replace(tmp, path)
    try:
        os.chmod(path, 0o600)
    except Exception:
        pass


def _seed_owner_templates(repo_dir: Path, base_dir: Path) -> list[str]:
    seeded: list[str] = []
    tpl_dir = repo_dir / "templates"
    rules_tpl = tpl_dir / "GEMINI.owner.example.md"
    mem_tpl = tpl_dir / "MEMORY.owner.example.md"
    prof_tpl = tpl_dir / "PROFILE.owner.example.md"

    if rules_tpl.is_file():
        for name in ("GEMINI.md", "AGENTS.md", "CLAUDE.md"):
            dst = base_dir / name
            if not dst.exists():
                shutil.copy2(rules_tpl, dst)
                try:
                    os.chmod(dst, 0o600)
                except Exception:
                    pass
                seeded.append(name)

    for src, name in ((mem_tpl, "MEMORY.md"), (prof_tpl, "PROFILE.md")):
        dst = base_dir / name
        if src.is_file() and not dst.exists():
            shutil.copy2(src, dst)
            try:
                os.chmod(dst, 0o600)
            except Exception:
                pass
            seeded.append(name)
    return seeded


def run_wizard(args: argparse.Namespace) -> dict:
    repo_dir = Path(__file__).resolve().parent.parent
    base_dir = Path(args.base_dir).resolve() if args.base_dir else repo_dir
    interactive = not args.non_interactive and sys.stdin.isatty()

    if args.backend:
        owner_backend = args.backend.strip().lower()
        if owner_backend not in BACKEND_MAP:
            raise ValueError(f"Unsupported backend {owner_backend!r}; choose from {', '.join(BACKEND_MAP)}")
    elif interactive:
        owner_backend = _choose_backend("请选择管理员（默认）使用的 CLI Agent 引擎：", default_key="agy")
    else:
        owner_backend = "agy"

    if args.guest_backend:
        guest_backend = args.guest_backend.strip().lower()
        if guest_backend not in BACKEND_MAP:
            raise ValueError(f"Unsupported guest_backend {guest_backend!r}; choose from {', '.join(BACKEND_MAP)}")
    elif interactive:
        split_ans = _prompt("访客/群聊沙箱是否使用与管理员相同的 Agent？(y/n)", default="y").lower()
        if split_ans in ("n", "no"):
            guest_backend = _choose_backend("请选择访客/群聊沙箱使用的 CLI Agent 引擎：", default_key=owner_backend)
        else:
            guest_backend = owner_backend
    else:
        guest_backend = owner_backend

    app_id = (args.app_id or "").strip()
    app_secret = (args.app_secret or "").strip()
    if interactive:
        if not app_id:
            app_id = _prompt("请输入飞书 App ID (cli_...)")
        if not app_secret:
            app_secret = _prompt("请输入飞书 App Secret（输入时隐藏）", secret=True)
    if not app_id or not app_secret:
        raise ValueError("必须提供非空的 --app-id 与 --app-secret（或在交互终端输入）。")

    owner_ids: list[str] = []
    if args.owner_open_id:
        owner_ids = [x.strip() for x in args.owner_open_id.split(",") if x.strip()]
    elif interactive:
        raw_oid = _prompt("管理员 Feishu open_id（留空则首位私聊自动绑定）", default="")
        owner_ids = [x.strip() for x in raw_oid.split(",") if x.strip()]

    extra_inacc: list[str] = []
    if args.inaccessible:
        extra_inacc = [x.strip() for x in args.inaccessible.split(",") if x.strip()]
    elif interactive:
        raw_inacc = _prompt("额外对访客沙箱隐藏的宿主机路径（逗号分隔，可留空）", default="")
        extra_inacc = [x.strip() for x in raw_inacc.split(",") if x.strip()]

    raw_sandbox_mode = getattr(args, "sandbox_mode", None) or "auto"
    sandbox_mode = _resolve_sandbox_mode(raw_sandbox_mode)
    is_termux = _is_android_termux()

    enable_sysinfo = bool(args.enable_sysinfo)
    if interactive and not args.enable_sysinfo:
        ans_pl = _prompt("是否立即启用示例管理员插件 plugins/sysinfo.py (/ping, /sysinfo)？(y/n)", default="y").lower()
        enable_sysinfo = ans_pl in ("y", "yes", "")

    cfg: dict = {
        "app_id": app_id,
        "app_secret": app_secret,
        "backend": owner_backend,
        "owner_open_ids": owner_ids,
        "sandbox_inaccessible_paths": extra_inacc,
        "owner_image_roots": [],
        "owner_file_roots": [],
        "status_services": [],
        "memory_bridge": {
            "dm_to_group": True,
            "group_to_dm": True,
            "max_dm_chars": 1500,
            "max_group_chars": 1000,
            "max_groups_in_dm": 3,
        },
        "plugins": {
            "disabled": [],
            "config": {},
        },
    }
    if sandbox_mode == "local":
        cfg["sandbox_mode"] = "local"
    elif str(raw_sandbox_mode).strip().lower() == "systemd":
        cfg["sandbox_mode"] = "systemd"
    if guest_backend != owner_backend:
        cfg["owner_backend"] = owner_backend
        cfg["guest_backend"] = guest_backend

    cfg_path = base_dir / "config.json"
    _write_secure_json(cfg_path, cfg)
    seeded = _seed_owner_templates(repo_dir, base_dir)

    if enable_sysinfo:
        src_pl = repo_dir / "plugins" / "sysinfo.example.py"
        dst_pl = base_dir / "plugins" / "sysinfo.py"
        if src_pl.is_file() and not dst_pl.exists():
            dst_pl.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src_pl, dst_pl)
            try:
                os.chmod(dst_pl, 0o600)
            except Exception:
                pass

    owner_auth_hint = BACKEND_MAP[owner_backend][2]
    guest_auth_hint = BACKEND_MAP[guest_backend][3]
    setup_flag = owner_backend if owner_backend == guest_backend else "all"

    print("\n================ GravBox 初始化完成 ================")
    print(f"- 配置文件：  {cfg_path} (权限 0600)")
    print(f"- 运行模式：  {sandbox_mode}" + (" (Android/Termux)" if is_termux else ""))
    print(f"- 管理员后端：{owner_backend} ({BACKEND_MAP[owner_backend][1]})")
    print(f"- 沙箱后端：  {guest_backend} ({BACKEND_MAP[guest_backend][1]})")
    if seeded:
        print(f"- 已初始化模板：{', '.join(seeded)}")
    print("\n下一步（按顺序执行）：")
    if sandbox_mode == "local":
        print(f"  1. 完成 CLI 账号授权（无需 root / agy-guest）： {owner_auth_hint}")
        print("  2. 启动 GravBox（Android Termux 推荐带保活锁）： termux-wake-lock && bash start_termux.sh")
        print("     或直接运行：                                  python3 bot.py")
        print("  3. 可选：启动手机控制台 PWA（127.0.0.1:8765）：   python3 -m gravbox.mobile_node")
        print("  4. Android 12+ 保活与无线 ADB 指南：             详见 docs/ANDROID_TERMUX.md")
    else:
        print(f"  1. 初始化 Linux 沙箱用户与二进制： sudo bash scripts/setup_guest.sh --backend {setup_flag}")
        print(f"  2. 管理员账号授权：               {owner_auth_hint}")
        print(f"  3. 沙箱访客账号授权：             {guest_auth_hint}")
        print("  4. 安装并启动 systemd 服务：      详见 docs/DEPLOYMENT.md")
    return cfg


def main() -> None:
    parser = argparse.ArgumentParser(description="GravBox interactive first-time deployment wizard")
    parser.add_argument("--backend", help="Default / Admin backend: agy, opencode, codex, claude, dsh, zcode")
    parser.add_argument("--guest-backend", help="Optional separate Guest/Group sandbox backend")
    parser.add_argument(
        "--sandbox-mode",
        choices=("auto", "systemd", "local"),
        default="auto",
        help="Sandbox execution mode: auto (default), systemd (Linux root), or local (Android Termux / non-root)",
    )
    parser.add_argument("--app-id", help="Feishu App ID")
    parser.add_argument("--app-secret", help="Feishu App Secret")
    parser.add_argument("--owner-open-id", help="Comma-separated Owner Feishu open_id(s)")
    parser.add_argument("--inaccessible", help="Comma-separated extra host paths hidden from guest sandbox")
    parser.add_argument("--base-dir", help="Target GravBox base directory (default: repo root)")
    parser.add_argument("--enable-sysinfo", action="store_true", help="Copy plugins/sysinfo.example.py -> plugins/sysinfo.py")
    parser.add_argument("--non-interactive", action="store_true", help="Fail instead of prompting on stdin")
    args = parser.parse_args()
    try:
        run_wizard(args)
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
