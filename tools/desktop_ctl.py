#!/usr/bin/env python3
"""
GravBox Graphical Browser & Virtual Desktop Controller (Owner-only Computer Use).

Controls a headful Chrome instance (via Playwright over CDP on 127.0.0.1:9222)
and the full Linux Xvfb virtual desktop (`DISPLAY=:99`) via `xdotool` + `scrot`.

Usable both by `plugins/desktop.py` slash commands AND directly by any Owner CLI
agent (`agy`, `opencode`, `codex`, `claude`, `dsh`).
"""

from __future__ import annotations

import argparse
import datetime
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import time
import urllib.request

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from gravbox.peripheral_trust import check_cli_peripheral_trust  # noqa: E402

DISPLAY = os.environ.get("GRAVBOX_DISPLAY", ":99")
CDP_URL = os.environ.get("GRAVBOX_CDP_URL", "http://127.0.0.1:9222")
VNC_PORT = int(os.environ.get("GRAVBOX_VNC_PORT", "5900"))
NOVNC_PORT = int(os.environ.get("GRAVBOX_NOVNC_PORT", "6080"))
SHOT_DIR = Path(os.environ.get("GRAVBOX_DESKTOP_SHOT_DIR", "/tmp/gravbox-desktop-shots"))
MAX_SHOTS = 40


def _x_env() -> dict[str, str]:
    env = os.environ.copy()
    env["DISPLAY"] = DISPLAY
    return env


def _port_open(host: str, port: int, timeout: float = 0.8) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def _cdp_tabs() -> list[dict]:
    try:
        with urllib.request.urlopen(f"{CDP_URL}/json/list", timeout=2.0) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="ignore"))
        if isinstance(data, list):
            return [t for t in data if isinstance(t, dict) and t.get("type") == "page"]
    except Exception:
        pass
    return []


def _ensure_shot_dir() -> Path:
    SHOT_DIR.mkdir(parents=True, exist_ok=True)
    try:
        files = sorted(
            (p for p in SHOT_DIR.iterdir() if p.is_file() and p.suffix == ".png"),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        for old in files[MAX_SHOTS:]:
            old.unlink(missing_ok=True)
    except Exception:
        pass
    return SHOT_DIR


def _new_shot_path(prefix: str = "shot") -> Path:
    ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S_%f")[:18]
    return _ensure_shot_dir() / f"{prefix}_{ts}.png"


def _overlay_grid(png_path: Path, step: int = 100) -> Path:
    """Draw a semi-transparent coordinate grid (every `step` px) so Vision models can click accurately."""
    try:
        from PIL import Image, ImageDraw, ImageFont
    except ImportError:
        return png_path

    img = Image.open(png_path).convert("RGBA")
    w, h = img.size
    overlay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    font = ImageFont.load_default()

    for x in range(step, w, step):
        draw.line([(x, 0), (x, h)], fill=(255, 59, 48, 120), width=1)
        draw.rectangle([(x + 2, 2), (x + 34, 16)], fill=(0, 0, 0, 175))
        draw.text((x + 4, 4), str(x), fill=(255, 230, 0, 255), font=font)

    for y in range(step, h, step):
        draw.line([(0, y), (w, y)], fill=(255, 59, 48, 120), width=1)
        draw.rectangle([(2, y + 2), (34, y + 16)], fill=(0, 0, 0, 175))
        draw.text((4, y + 4), str(y), fill=(255, 230, 0, 255), font=font)

    combined = Image.alpha_composite(img, overlay).convert("RGB")
    grid_path = png_path.with_name(png_path.stem + "_grid.png")
    combined.save(grid_path, "PNG")
    return grid_path


def _normalize_url(raw_url: str) -> str:
    u = (raw_url or "").strip()
    if not u:
        raise ValueError("URL 不能为空")
    low = u.lower()
    if low.startswith(("javascript:", "file:", "data:", "chrome://")):
        raise ValueError(f"出于安全限制，不允许直接打开协议：{u.split(':', 1)[0]}")
    if "://" not in u:
        u = "https://" + u
    return u


def _capture_screen(with_grid: bool = False) -> Path:
    out = _new_shot_path("screen")
    if shutil.which("scrot"):
        subprocess.run(
            ["scrot", "-o", str(out)],
            env=_x_env(),
            check=True,
            capture_output=True,
            text=True,
            timeout=15,
        )
    elif shutil.which("import"):
        subprocess.run(
            ["import", "-window", "root", str(out)],
            env=_x_env(),
            check=True,
            capture_output=True,
            text=True,
            timeout=15,
        )
    else:
        raise RuntimeError("未安装 scrot 或 ImageMagick import，请先运行 sudo bash scripts/setup_desktop.sh")
    if with_grid:
        return _overlay_grid(out)
    return out


def _with_active_page(fn):
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        raise RuntimeError("未安装 playwright，请先运行 sudo bash scripts/setup_desktop.sh") from exc

    with sync_playwright() as pw:
        browser = pw.chromium.connect_over_cdp(CDP_URL, timeout=10000)
        if not browser.contexts:
            ctx = browser.new_context(viewport={"width": 1280, "height": 800})
        else:
            ctx = browser.contexts[0]
        pages = [p for p in ctx.pages if not p.is_closed()]
        page = pages[-1] if pages else ctx.new_page()
        return fn(ctx, page)


def cmd_status(_args: argparse.Namespace) -> str:
    xvfb_ok = Path(f"/tmp/.X11-unix/X{DISPLAY.lstrip(':')}").exists()
    cdp_ok = _port_open("127.0.0.1", 9222)
    vnc_ok = _port_open("127.0.0.1", VNC_PORT)
    novnc_ok = _port_open("127.0.0.1", NOVNC_PORT)
    tabs = _cdp_tabs() if cdp_ok else []

    lines = [
        "**GravBox 图形化桌面 & 浏览器状态**",
        f"- 虚拟显示器 `Xvfb {DISPLAY}`：{'✅ 运行中' if xvfb_ok else '❌ 未运行'}",
        f"- 有头 Chrome CDP (`127.0.0.1:9222`)：{'✅ 运行中' if cdp_ok else '❌ 未运行'}（标签页：{len(tabs)} 个）",
        f"- VNC (`127.0.0.1:{VNC_PORT}`)：{'✅ 运行中' if vnc_ok else '❌ 未运行'} | noVNC (`127.0.0.1:{NOVNC_PORT}`)：{'✅ 运行中' if novnc_ok else '❌ 未运行'}",
    ]
    if tabs:
        cur = tabs[0]
        lines.append(f"- 当前焦点页：**{cur.get('title') or '(无标题)'}** (`{cur.get('url') or ''}`)")
    lines.append(
        "\n实时看屏 / 人工接管（通过 SSH 安全隧道，端口不暴露公网）：\n"
        f"`ssh -L {NOVNC_PORT}:127.0.0.1:{NOVNC_PORT} root@<服务器IP>` → 浏览器打开 `http://127.0.0.1:{NOVNC_PORT}/vnc.html`"
    )
    return "\n".join(lines)


def cmd_open(args: argparse.Namespace) -> str:
    url = _normalize_url(args.url)

    def _run(_ctx, page):
        page.bring_to_front()
        page.goto(url, wait_until="domcontentloaded", timeout=30000)
        time.sleep(min(max(args.wait, 0.2), 10.0))
        shot = _new_shot_path("browser")
        page.screenshot(path=str(shot), full_page=bool(args.full))
        if args.grid:
            shot = _overlay_grid(shot)
        return page.title(), page.url, shot

    title, final_url, shot = _with_active_page(_run)
    return f"已打开：**{title or '(无标题)'}**\n- URL：`{final_url}`\n[[IMAGE:{shot}]]"


def cmd_tabs(_args: argparse.Namespace) -> str:
    tabs = _cdp_tabs()
    if not tabs:
        return "当前没有打开的浏览器标签页（或 Chrome CDP 未启动）。"
    lines = [f"**当前浏览器标签页（{len(tabs)} 个）**"]
    for idx, t in enumerate(tabs, 1):
        lines.append(f"{idx}. **{t.get('title') or '(无标题)'}** — `{t.get('url') or ''}`")
    return "\n".join(lines)


def cmd_tab(args: argparse.Namespace) -> str:
    idx = int(args.index)

    def _run(ctx, _page):
        pages = [p for p in ctx.pages if not p.is_closed()]
        if idx < 1 or idx > len(pages):
            raise ValueError(f"标签页编号超出范围（1~{len(pages)}）")
        target = pages[idx - 1]
        target.bring_to_front()
        time.sleep(0.3)
        shot = _new_shot_path("tab")
        target.screenshot(path=str(shot))
        return target.title(), target.url, shot

    title, url, shot = _with_active_page(_run)
    return f"已切换到标签页 #{idx}：**{title or '(无标题)'}** (`{url}`)\n[[IMAGE:{shot}]]"


def cmd_bclick(args: argparse.Namespace) -> str:
    target = args.target.strip()

    def _run(_ctx, page):
        page.bring_to_front()
        if target.startswith(("css=", "xpath=", "#", ".", "[")) or " > " in target:
            sel = target[4:] if target.startswith("css=") else target
            page.locator(sel).first.click(timeout=10000)
        else:
            loc = page.get_by_text(target, exact=False).first
            if loc.count() > 0:
                loc.click(timeout=10000)
            else:
                page.locator(target).first.click(timeout=10000)
        time.sleep(0.8)
        shot = _new_shot_path("bclick")
        page.screenshot(path=str(shot))
        return page.title(), page.url, shot

    title, url, shot = _with_active_page(_run)
    return f"已点击 `{target}` → **{title}** (`{url}`)\n[[IMAGE:{shot}]]"


def cmd_btype(args: argparse.Namespace) -> str:
    selector = args.selector.strip()
    text = args.text

    def _run(_ctx, page):
        page.bring_to_front()
        loc = page.locator(selector).first
        loc.click(timeout=10000)
        loc.fill(text, timeout=10000)
        if args.enter:
            loc.press("Enter")
            time.sleep(1.0)
        else:
            time.sleep(0.4)
        shot = _new_shot_path("btype")
        page.screenshot(path=str(shot))
        return page.title(), page.url, shot

    title, url, shot = _with_active_page(_run)
    return f"已输入到 `{selector}` → **{title}** (`{url}`)\n[[IMAGE:{shot}]]"


def cmd_text(args: argparse.Namespace) -> str:
    limit = max(200, min(int(args.max_chars), 12000))

    def _run(_ctx, page):
        title = page.title()
        url = page.url
        body = page.evaluate("() => (document.body && document.body.innerText) ? document.body.innerText : ''")
        links = page.evaluate(
            """() => Array.from(document.querySelectorAll('a[href]')).slice(0, 25).map(a => ({
                text: (a.innerText || '').trim().slice(0, 60),
                href: a.href
            })).filter(x => x.text)"""
        )
        return title, url, str(body or ""), links

    title, url, body, links = _with_active_page(_run)
    trimmed = body.strip()[:limit]
    out = [f"**{title}** (`{url}`)", "", trimmed or "（页面无可见文本）"]
    if links:
        out.append("\n**页面主要链接**")
        for lk in links[:15]:
            out.append(f"- {lk['text']}: {lk['href']}")
    return "\n".join(out)


def cmd_scroll(args: argparse.Namespace) -> str:
    direction = args.direction.lower()
    px = max(100, min(int(args.px), 4000))
    dy = px if direction == "down" else -px

    def _run(_ctx, page):
        page.bring_to_front()
        page.mouse.wheel(0, dy)
        time.sleep(0.5)
        shot = _new_shot_path("scroll")
        page.screenshot(path=str(shot))
        return page.title(), shot

    title, shot = _with_active_page(_run)
    return f"已向{'下' if dy > 0 else '上'}滚动 {abs(dy)}px（{title}）\n[[IMAGE:{shot}]]"


def cmd_screen(args: argparse.Namespace) -> str:
    if args.browser_only:
        def _run(_ctx, page):
            page.bring_to_front()
            shot = _new_shot_path("browser")
            page.screenshot(path=str(shot), full_page=bool(args.full))
            if args.grid:
                shot = _overlay_grid(shot)
            return shot

        shot = _with_active_page(_run)
        return f"浏览器当前画面{'（带 100px 坐标网格）' if args.grid else ''}：\n[[IMAGE:{shot}]]"

    shot = _capture_screen(with_grid=bool(args.grid))
    return f"虚拟桌面当前画面（`DISPLAY={DISPLAY}`{'，带 100px 坐标网格' if args.grid else ''}）：\n[[IMAGE:{shot}]]"


def _require_xdotool() -> None:
    if not shutil.which("xdotool"):
        raise RuntimeError("未安装 xdotool，请先运行 sudo bash scripts/setup_desktop.sh")


def cmd_click(args: argparse.Namespace) -> str:
    _require_xdotool()
    x, y = int(args.x), int(args.y)
    if not (0 <= x <= 4096 and 0 <= y <= 4096):
        raise ValueError(f"坐标越界：({x}, {y})")
    btn = "3" if args.right else "1"
    cmd = ["xdotool", "mousemove", "--sync", str(x), str(y), "click"]
    if args.double:
        cmd += ["--repeat", "2", "--delay", "80"]
    cmd.append(btn)
    subprocess.run(cmd, env=_x_env(), check=True, timeout=10)
    time.sleep(0.5)
    shot = _capture_screen(with_grid=bool(args.grid))
    kind = "右键点击" if args.right else ("双击" if args.double else "点击")
    return f"已在虚拟桌面 ({x}, {y}) 执行{kind}：\n[[IMAGE:{shot}]]"


def cmd_type(args: argparse.Namespace) -> str:
    _require_xdotool()
    text = args.text
    if not text:
        raise ValueError("输入文本不能为空")
    # ASCII uses xdotool type directly; non-ASCII (e.g. Chinese) pastes reliably via xclip + Ctrl+v
    if text.isascii():
        subprocess.run(
            ["xdotool", "type", "--clearmodifiers", "--delay", "20", "--", text],
            env=_x_env(),
            check=True,
            timeout=15,
        )
    elif shutil.which("xclip"):
        subprocess.run(
            ["xclip", "-selection", "clipboard"],
            input=text.encode("utf-8"),
            env=_x_env(),
            check=True,
            timeout=10,
        )
        subprocess.run(
            ["xdotool", "key", "--clearmodifiers", "ctrl+v"],
            env=_x_env(),
            check=True,
            timeout=10,
        )
    else:
        subprocess.run(
            ["xdotool", "type", "--clearmodifiers", "--delay", "25", "--", text],
            env=_x_env(),
            check=True,
            timeout=15,
        )
    if args.enter:
        subprocess.run(["xdotool", "key", "--clearmodifiers", "Return"], env=_x_env(), check=True, timeout=10)
    time.sleep(0.5)
    shot = _capture_screen(with_grid=bool(args.grid))
    return f"已输入文本（{len(text)} 字符）：\n[[IMAGE:{shot}]]"


def cmd_key(args: argparse.Namespace) -> str:
    _require_xdotool()
    combo = args.combo.strip()
    if not combo:
        raise ValueError("按键名不能为空")
    subprocess.run(
        ["xdotool", "key", "--clearmodifiers", combo],
        env=_x_env(),
        check=True,
        timeout=10,
    )
    time.sleep(0.5)
    shot = _capture_screen(with_grid=bool(args.grid))
    return f"已发送按键 `{combo}`：\n[[IMAGE:{shot}]]"


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="GravBox Graphical Browser & Virtual Desktop Controller")
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("status", help="Show Xvfb/Chrome/VNC/noVNC status")

    p_open = sub.add_parser("open", help="Open URL in headful Chrome and screenshot")
    p_open.add_argument("url")
    p_open.add_argument("--wait", type=float, default=1.5)
    p_open.add_argument("--full", action="store_true")
    p_open.add_argument("--grid", action="store_true")

    sub.add_parser("tabs", help="List open Chrome tabs")
    p_tab = sub.add_parser("tab", help="Switch Chrome tab by 1-based index")
    p_tab.add_argument("index", type=int)

    p_bc = sub.add_parser("bclick", help="Click element in Chrome by CSS selector or visible text")
    p_bc.add_argument("target")

    p_bt = sub.add_parser("btype", help="Fill input element in Chrome by CSS selector")
    p_bt.add_argument("selector")
    p_bt.add_argument("text")
    p_bt.add_argument("--enter", action="store_true")

    p_txt = sub.add_parser("text", help="Extract visible text and links from active Chrome page")
    p_txt.add_argument("--max-chars", type=int, default=3000)

    p_sc = sub.add_parser("scroll", help="Scroll active Chrome page")
    p_sc.add_argument("direction", choices=("up", "down"))
    p_sc.add_argument("px", nargs="?", type=int, default=600)

    p_scr = sub.add_parser("screen", help="Capture full virtual desktop (or browser) screenshot")
    p_scr.add_argument("--grid", action="store_true", help="Overlay 100px coordinate grid for Vision clicking")
    p_scr.add_argument("--browser-only", action="store_true")
    p_scr.add_argument("--full", action="store_true")

    p_clk = sub.add_parser("click", help="Click virtual desktop coordinate (x, y) via xdotool")
    p_clk.add_argument("x", type=int)
    p_clk.add_argument("y", type=int)
    p_clk.add_argument("--right", action="store_true")
    p_clk.add_argument("--double", action="store_true")
    p_clk.add_argument("--grid", action="store_true")

    p_ty = sub.add_parser("type", help="Type text into active GUI window via xdotool/xclip")
    p_ty.add_argument("text")
    p_ty.add_argument("--enter", action="store_true")
    p_ty.add_argument("--grid", action="store_true")

    p_key = sub.add_parser("key", help="Send key/hotkey combo (e.g. Return, ctrl+l, ctrl+w)")
    p_key.add_argument("combo")
    p_key.add_argument("--grid", action="store_true")

    return p


def main(argv: list[str] | None = None) -> None:
    parser = build_parser()
    args = parser.parse_args(argv)
    ok, reason = check_cli_peripheral_trust("desktop")
    if not ok:
        print(f"🔒 外设权限受限：{reason}", file=sys.stderr)
        sys.exit(1)
    handlers = {
        "status": cmd_status,
        "open": cmd_open,
        "tabs": cmd_tabs,
        "tab": cmd_tab,
        "bclick": cmd_bclick,
        "btype": cmd_btype,
        "text": cmd_text,
        "scroll": cmd_scroll,
        "screen": cmd_screen,
        "click": cmd_click,
        "type": cmd_type,
        "key": cmd_key,
    }
    try:
        print(handlers[args.cmd](args))
    except Exception as exc:
        print(f"⚠️ 桌面/浏览器操作失败：{exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
