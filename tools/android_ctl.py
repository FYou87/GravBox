#!/usr/bin/env python3
"""
GravBox Android Phone Controller CLI (Owner-only Remote Peripheral & Termux Local Control).

Supports two execution modes seamlessly (`--mode auto|remote|local`):
  - `remote`: dispatches commands via the running `gravbox.android_gateway` loopback RPC
              (`127.0.0.1:8767`, authenticated with `<data_dir>/.rpc_secret`) to a paired
              Android APK or Termux peripheral node.
  - `local`:  runs directly on an Android Termux host via `LocalAndroidDriver` (ADB / optional local CLI).

Usable both by `plugins/android.py` (`/phone ...`) AND directly by the Owner's CLI agent.
"""

from __future__ import annotations

import argparse
import base64
import json
from pathlib import Path
import sys
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from gravbox.android_driver import LocalAndroidDriver  # noqa: E402
from gravbox.android_gateway import call_gateway_rpc, is_gateway_reachable  # noqa: E402
from gravbox.android_protocol import (  # noqa: E402
    DEFAULT_PERMISSIONS,
    format_ui_tree,
    save_screenshot_bytes,
)
from gravbox.peripheral_trust import check_cli_peripheral_trust  # noqa: E402


def _resolve_mode(requested: str) -> str:
    mode = (requested or "auto").strip().lower()
    if mode in ("local", "remote"):
        return mode
    if is_gateway_reachable(timeout=1.0):
        return "remote"
    return "local"


def _format_error(res: dict[str, Any]) -> str:
    err = str(res.get("error") or "unknown_error")
    code = res.get("code", "")
    if err == "paused_by_device":
        return f"⏸️ 手机端已开启紧急暂停（`{err}`），请在手机 App / PWA 中恢复控制后再试。"
    if err.startswith("permission_disabled_on_device:"):
        perm = err.split(":", 1)[1]
        return f"🔒 手机端已关闭 `{perm}` 权限（`{err}`），如需使用请在手机端手动开启该权限。"
    if err == "no_device_connected":
        return "📱 当前没有在线的已配对手机（`no_device_connected`）。请先执行 `/phone pair` 并在手机端完成配对连接。"
    if err.startswith("device_not_found:"):
        return f"❓ 未找到匹配的手机设备（`{err}`），可先运行 `/phone devices` 查看设备列表。"
    if err == "gateway_not_running":
        return "⚠️ Android 网关未运行（请在 `config.json` 中启用 `android_gateway.enabled: true` 并重启 GravBox）。"
    code_hint = f" [code={code}]" if code else ""
    return f"⚠️ Android 操作失败{code_hint}：{err}"


def _exec_action(
    action: str,
    params: dict[str, Any],
    mode: str,
    device: str = "",
    timeout: float = 25.0,
) -> tuple[str, dict[str, Any]]:
    eff_mode = _resolve_mode(mode)
    if eff_mode == "remote":
        try:
            res = call_gateway_rpc(
                "/rpc/exec",
                payload={
                    "device": device,
                    "action": action,
                    "params": params,
                    "timeout": timeout,
                },
                timeout=timeout + 5.0,
            )
        except Exception as exc:
            raise RuntimeError(f"无法连接本机 Android 网关 RPC：{exc}") from exc
        return "remote", res

    driver = LocalAndroidDriver()
    res = driver.execute(action, params=params, permissions=dict(DEFAULT_PERMISSIONS), paused=False)
    return "local", res


def _ensure_ok(res: dict[str, Any]) -> dict[str, Any]:
    if not res.get("ok"):
        raise RuntimeError(_format_error(res))
    return res


def _save_or_get_image(res: dict[str, Any], prefix: str, grid: bool = False) -> Path:
    existing = str(res.get("image_path") or "").strip()
    if existing and Path(existing).is_file():
        return Path(existing)
    img_b64 = str(res.get("image_b64") or "").strip()
    if not img_b64:
        raise RuntimeError("设备未返回图像数据（image_b64 为空）")
    raw_bytes = base64.b64decode(img_b64, validate=False)
    data = res.get("data") if isinstance(res.get("data"), dict) else {}
    already_gridded = bool(data.get("grid"))
    mime = str(res.get("image_mime") or "image/png")
    return save_screenshot_bytes(
        raw_bytes,
        prefix=prefix,
        image_mime=mime,
        grid=bool(grid) and not already_gridded,
    )


def _format_warning_prefix(res: dict[str, Any]) -> str:
    warn = str(res.get("sensitive_warning") or "").strip()
    if not warn:
        return ""
    return f"{warn}\n\n"


def _format_device_line(dev: dict[str, Any]) -> str:
    dev_id = dev.get("device_id") or "?"
    label = dev.get("label") or dev.get("device_name") or dev_id
    platform = dev.get("platform") or "unknown"
    if dev.get("revoked"):
        status = "🚫 已吊销"
    elif dev.get("online"):
        status = "⏸️ 在线(已急停)" if dev.get("paused") else "🟢 在线"
    else:
        status = "⚪ 离线"

    extras: list[str] = []
    if dev.get("battery") is not None:
        chg = "⚡" if dev.get("charging") else ""
        extras.append(f"电量 {dev['battery']}%{chg}")
    if dev.get("screen_size"):
        sz = dev["screen_size"]
        if isinstance(sz, list) and len(sz) == 2:
            extras.append(f"{sz[0]}x{sz[1]}")
    perms = dev.get("permissions") if isinstance(dev.get("permissions"), dict) else {}
    enabled_perms = [k for k, v in perms.items() if v]
    if enabled_perms:
        extras.append("权限:" + ",".join(enabled_perms))
    if dev.get("foreground_app"):
        extras.append(f"前台:`{dev['foreground_app']}`")
    extra_str = (" | " + " · ".join(extras)) if extras else ""
    return f"- **{label}** (`{dev_id}`, {platform}) — {status}{extra_str}"


def cmd_status(args: argparse.Namespace) -> str:
    eff_mode = _resolve_mode(args.mode)
    if eff_mode == "remote":
        if args.device:
            _, res = _exec_action("status", {}, mode="remote", device=args.device, timeout=15.0)
            _ensure_ok(res)
            data = res.get("data") or {}
            lines = [
                f"**Android 设备状态（`{res.get('device_id') or args.device}`）**",
                f"- 电量：{data.get('battery')}%{'（充电中）' if data.get('charging') else ''}"
                if data.get("battery") is not None
                else "- 电量：未知",
            ]
            if data.get("screen_size"):
                lines.append(f"- 分辨率：{data['screen_size'][0]}x{data['screen_size'][1]}")
            if data.get("foreground_app"):
                lines.append(f"- 前台应用：`{data['foreground_app']}`")
            return _format_warning_prefix(res) + "\n".join(lines)

        st = call_gateway_rpc("/rpc/status", method="GET", timeout=10.0)
        _ensure_ok(st)
        lines = [
            "**GravBox Android 远控网关状态（Remote 模式）**",
            f"- WebSocket 入口：`{st.get('ws_url')}`（在线设备：{st.get('connected_count', 0)} / 已配对：{st.get('paired_count', 0)}）",
            f"- 有效配对码：{st.get('active_pair_codes', 0)} 个",
        ]
        devices = st.get("devices") or []
        if devices:
            lines.append("\n**设备列表**")
            for dev in devices:
                lines.append(_format_device_line(dev))
        else:
            lines.append("\n提示：发送 `/phone pair [设备名]` 生成 8 位配对码，在手机 App 或 Termux PWA 中输入配对。")
        return "\n".join(lines)

    _, res = _exec_action("status", {}, mode="local", timeout=15.0)
    _ensure_ok(res)
    data = res.get("data") or {}
    lines = [
        "**Android 本机状态（Termux Local 模式）**",
        f"- ADB：`{'✅ 已连接 (' + data.get('adb_serial', '') + ')' if data.get('adb_connected') else ('⚠️ 未连接设备' if data.get('adb_available') else '❌ 未安装 adb')}`",
        f"- 设备外设：`{'✅ GravBox App 原生支持（本地 CLI 亦可用）' if data.get('termux_api_ready') else '✅ 由 GravBox App 原生提供'}`",
    ]
    if data.get("battery") is not None:
        lines.append(f"- 电量：{data['battery']}%{' ⚡充电中' if data.get('charging') else ''}")
    if data.get("screen_size"):
        lines.append(f"- 分辨率：{data['screen_size'][0]}x{data['screen_size'][1]}")
    if data.get("foreground_app"):
        lines.append(f"- 前台应用：`{data['foreground_app']}`")
    return _format_warning_prefix(res) + "\n".join(lines)


def cmd_devices(_args: argparse.Namespace) -> str:
    try:
        res = call_gateway_rpc("/rpc/devices", method="GET", timeout=10.0)
    except Exception as exc:
        raise RuntimeError(
            f"无法连接 Android 网关 RPC（请确认 `config.json` 中已启用 `android_gateway.enabled: true`）：{exc}"
        ) from exc
    _ensure_ok(res)
    devices = res.get("devices") or []
    if not devices:
        return "当前暂无已配对的 Android 设备。发送 `/phone pair [备注名]` 生成单次配对码。"
    lines = [f"**已配对 Android 设备（{len(devices)} 台）**"]
    for dev in devices:
        lines.append(_format_device_line(dev))
    return "\n".join(lines)


def cmd_pair(args: argparse.Namespace) -> str:
    label = " ".join(args.label).strip() if isinstance(args.label, list) else str(args.label or "").strip()
    try:
        res = call_gateway_rpc("/rpc/pair", payload={"label": label}, timeout=10.0)
    except Exception as exc:
        raise RuntimeError(
            f"无法生成配对码（请确认 `config.json` 中已启用 `android_gateway.enabled: true` 并重启服务）：{exc}"
        ) from exc
    _ensure_ok(res)
    code = res.get("pair_code", "")
    ttl = int(res.get("ttl_secs", 300))
    ws_url = res.get("ws_url", "")
    lbl = res.get("label") or "（自动使用手机设备名）"
    return (
        "**Android 手机配对码（单次有效）**\n"
        f"- 配对码：**`{code}`**\n"
        f"- 设备备注：{lbl}\n"
        f"- 网关地址：`{ws_url}`\n"
        f"- 有效期：{ttl // 60} 分钟（连续输错 5 次将自动失效并锁定）\n\n"
        "请在手机端 GravBox App 或 Termux PWA 中输入网关地址和配对码完成绑定。"
    )


def cmd_revoke(args: argparse.Namespace) -> str:
    target = str(args.target or "").strip()
    if not target:
        raise ValueError("请提供要吊销的设备 ID 或名称")
    try:
        res = call_gateway_rpc("/rpc/revoke", payload={"device_id": target}, timeout=10.0)
    except Exception as exc:
        raise RuntimeError(f"无法连接 Android 网关 RPC：{exc}") from exc
    _ensure_ok(res)
    return f"🚫 已吊销设备 **{res.get('label') or target}**（`{res.get('device_id')}`）的访问令牌并立即断开连接。"


def cmd_shot(args: argparse.Namespace) -> str:
    _, res = _exec_action("shot", {"grid": bool(args.grid)}, mode=args.mode, device=args.device, timeout=25.0)
    _ensure_ok(res)
    img_path = _save_or_get_image(res, prefix="shot", grid=bool(args.grid))
    data = res.get("data") if isinstance(res.get("data"), dict) else {}
    fg = data.get("foreground_app") or ""
    fg_hint = f"（前台：`{fg}`）" if fg else ""
    grid_hint = "（带 100px 坐标网格）" if args.grid else ""
    return f"{_format_warning_prefix(res)}Android 当前截屏{grid_hint}{fg_hint}：\n[[IMAGE:{img_path}]]"


def cmd_ui(args: argparse.Namespace) -> str:
    _, res = _exec_action("ui", {}, mode=args.mode, device=args.device, timeout=25.0)
    _ensure_ok(res)
    data = res.get("data") if isinstance(res.get("data"), dict) else {}
    fg = str(data.get("foreground_app") or "").strip()
    summary = str(data.get("summary") or "").strip()
    if not summary and isinstance(data.get("nodes"), list):
        summary = format_ui_tree(data["nodes"])
    header = f"**Android UI 控件树**{f'（前台：`{fg}`）' if fg else ''}\n"
    return f"{_format_warning_prefix(res)}{header}{summary or '（无节点）'}"


def cmd_tap(args: argparse.Namespace) -> str:
    x, y = int(args.x), int(args.y)
    _, res = _exec_action("tap", {"x": x, "y": y}, mode=args.mode, device=args.device, timeout=15.0)
    _ensure_ok(res)
    return f"👆 已点击 Android 坐标 `({x}, {y})`。"


def cmd_swipe(args: argparse.Namespace) -> str:
    params = {
        "x1": int(args.x1),
        "y1": int(args.y1),
        "x2": int(args.x2),
        "y2": int(args.y2),
        "duration_ms": int(args.ms),
    }
    _, res = _exec_action("swipe", params, mode=args.mode, device=args.device, timeout=15.0)
    _ensure_ok(res)
    return (
        f"👉 已滑动 `({params['x1']}, {params['y1']}) -> ({params['x2']}, {params['y2']})`"
        f"（耗时 {params['duration_ms']}ms）。"
    )


def cmd_type(args: argparse.Namespace) -> str:
    text = str(args.text or "")
    _, res = _exec_action(
        "type",
        {"text": text, "enter": bool(args.enter)},
        mode=args.mode,
        device=args.device,
        timeout=20.0,
    )
    _ensure_ok(res)
    data = res.get("data") if isinstance(res.get("data"), dict) else {}
    method = data.get("method") or ""
    extra = f"（{method}{' + Enter' if args.enter else ''}）" if method else ("（+ Enter）" if args.enter else "")
    return f"⌨️ 已输入文本（{len(text)} 字符）{extra}。"


def cmd_key(args: argparse.Namespace) -> str:
    name = str(args.name or "").strip()
    _, res = _exec_action("key", {"name": name}, mode=args.mode, device=args.device, timeout=15.0)
    _ensure_ok(res)
    return f"🔘 已发送系统按键 `{name}`。"


def cmd_open(args: argparse.Namespace) -> str:
    target = str(args.target or "").strip()
    _, res = _exec_action("open", {"target": target}, mode=args.mode, device=args.device, timeout=20.0)
    _ensure_ok(res)
    return f"🚀 已打开 `{target}`。"


def cmd_notify(args: argparse.Namespace) -> str:
    _, res = _exec_action("notify", {"limit": int(args.limit)}, mode=args.mode, device=args.device, timeout=15.0)
    _ensure_ok(res)
    data = res.get("data") if isinstance(res.get("data"), dict) else {}
    items = data.get("notifications") if isinstance(data.get("notifications"), list) else []
    if not items:
        return "🔔 当前没有可读通知。"
    lines = [f"**手机通知列表（{len(items)} 条）**"]
    for idx, item in enumerate(items[:25], 1):
        if not isinstance(item, dict):
            continue
        pkg = item.get("packageName") or item.get("package") or ""
        title = str(item.get("title") or "").strip()
        content = str(item.get("content") or item.get("text") or "").strip()
        lines.append(f"{idx}. [{pkg}] **{title or '(无标题)'}** — {content[:120]}")
    return "\n".join(lines)


def cmd_sms(args: argparse.Namespace) -> str:
    _, res = _exec_action("sms", {"limit": int(args.limit)}, mode=args.mode, device=args.device, timeout=20.0)
    _ensure_ok(res)
    data = res.get("data") if isinstance(res.get("data"), dict) else {}
    items = data.get("messages") if isinstance(data.get("messages"), list) else []
    if not items:
        return "💬 未读取到短信。"
    lines = [f"**最近短信（{len(items)} 条）**"]
    for idx, msg in enumerate(items[: args.limit], 1):
        if not isinstance(msg, dict):
            continue
        sender = msg.get("number") or msg.get("address") or msg.get("sender") or "未知"
        received = msg.get("received") or msg.get("date") or ""
        body = str(msg.get("body") or msg.get("text") or "").strip().replace("\n", " ")
        lines.append(f"{idx}. `{sender}` ({received}): {body[:160]}")
    return "\n".join(lines)


def cmd_clip(args: argparse.Namespace) -> str:
    if args.text is None:
        _, res = _exec_action("clip_get", {}, mode=args.mode, device=args.device, timeout=15.0)
        _ensure_ok(res)
        data = res.get("data") if isinstance(res.get("data"), dict) else {}
        text = str(data.get("text") or "")
        return f"📋 手机剪贴板内容：\n```\n{text[:2000]}\n```" if text else "📋 手机剪贴板为空。"
    _, res = _exec_action("clip_set", {"text": args.text}, mode=args.mode, device=args.device, timeout=15.0)
    _ensure_ok(res)
    return f"📋 已写入手机剪贴板（{len(args.text)} 字符）。"


def cmd_photo(args: argparse.Namespace) -> str:
    _, res = _exec_action(
        "photo",
        {"camera": args.camera},
        mode=args.mode,
        device=args.device,
        timeout=30.0,
    )
    _ensure_ok(res)
    img_path = _save_or_get_image(res, prefix="photo", grid=False)
    cam_label = "前置" if args.camera == "front" else "后置"
    return f"{_format_warning_prefix(res)}📷 Android {cam_label}摄像头拍照：\n[[IMAGE:{img_path}]]"


def cmd_location(args: argparse.Namespace) -> str:
    _, res = _exec_action(
        "location",
        {"provider": args.provider},
        mode=args.mode,
        device=args.device,
        timeout=30.0,
    )
    _ensure_ok(res)
    data = res.get("data") if isinstance(res.get("data"), dict) else {}
    if "latitude" in data and "longitude" in data:
        lat = data.get("latitude")
        lon = data.get("longitude")
        acc = data.get("accuracy")
        alt = data.get("altitude")
        parts = [f"纬度 `{lat}`", f"经度 `{lon}`"]
        if acc is not None:
            parts.append(f"精度 `{acc}m`")
        if alt is not None:
            parts.append(f"海拔 `{alt}m`")
        return "📍 手机当前位置：" + " · ".join(parts)
    return "📍 手机定位结果：\n```json\n" + json.dumps(data, ensure_ascii=False, indent=2) + "\n```"


def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument(
        "--mode",
        choices=("auto", "remote", "local"),
        default=argparse.SUPPRESS,
        help="Execution mode: auto (default), remote (gateway RPC), or local (Termux ADB/API)",
    )
    common.add_argument(
        "--device",
        "-d",
        default=argparse.SUPPRESS,
        help="Target paired device ID or label (remote mode)",
    )

    p = argparse.ArgumentParser(
        description="GravBox Android Phone Controller (Remote Peripheral & Termux Local)",
        parents=[common],
    )
    p.set_defaults(mode="auto", device="")
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("status", parents=[common], help="Show gateway / Android device status")
    sub.add_parser("devices", parents=[common], help="List paired Android devices")

    p_pair = sub.add_parser("pair", parents=[common], help="Generate a single-use 8-char pair code")
    p_pair.add_argument("label", nargs="*", help="Optional human-readable label for the phone")

    p_rev = sub.add_parser("revoke", parents=[common], help="Revoke a paired device token")
    p_rev.add_argument("target", help="Device ID, label, or device name")

    p_shot = sub.add_parser("shot", parents=[common], help="Capture Android screen screenshot")
    p_shot.add_argument("--grid", action="store_true", help="Overlay 100px coordinate grid")

    sub.add_parser("ui", parents=[common], help="Dump interactive Android UI hierarchy tree")

    p_tap = sub.add_parser("tap", parents=[common], help="Tap screen coordinate (x, y)")
    p_tap.add_argument("x", type=int)
    p_tap.add_argument("y", type=int)

    p_sw = sub.add_parser("swipe", parents=[common], help="Swipe from (x1, y1) to (x2, y2)")
    p_sw.add_argument("x1", type=int)
    p_sw.add_argument("y1", type=int)
    p_sw.add_argument("x2", type=int)
    p_sw.add_argument("y2", type=int)
    p_sw.add_argument("ms", nargs="?", type=int, default=300)

    p_ty = sub.add_parser("type", parents=[common], help="Type text (Chinese-safe via clipboard paste)")
    p_ty.add_argument("text")
    p_ty.add_argument("--enter", action="store_true", help="Press Enter after typing")

    p_key = sub.add_parser("key", parents=[common], help="Send Android system key (home/back/enter/recents/...)")
    p_key.add_argument("name")

    p_open = sub.add_parser("open", parents=[common], help="Open URL or launch Android app package")
    p_open.add_argument("target")

    p_not = sub.add_parser("notify", parents=[common], help="Read recent phone notifications")
    p_not.add_argument("--limit", type=int, default=20)

    p_sms = sub.add_parser("sms", parents=[common], help="Read recent SMS messages (requires sms permission)")
    p_sms.add_argument("--limit", type=int, default=10)

    p_clip = sub.add_parser("clip", parents=[common], help="Read or write phone clipboard")
    p_clip.add_argument("text", nargs="?", default=None)

    p_pho = sub.add_parser("photo", parents=[common], help="Take photo with phone camera")
    p_pho.add_argument("--camera", choices=("back", "front"), default="back")

    p_loc = sub.add_parser("location", parents=[common], help="Read current GPS/network location")
    p_loc.add_argument("--provider", choices=("network", "gps", "passive"), default="network")

    return p


def run_cli(argv: list[str] | None = None) -> str:
    parser = build_parser()
    args = parser.parse_args(argv)
    ok, reason = check_cli_peripheral_trust("android")
    if not ok:
        raise PermissionError(f"🔒 外设权限受限：{reason}")
    handlers = {
        "status": cmd_status,
        "devices": cmd_devices,
        "pair": cmd_pair,
        "revoke": cmd_revoke,
        "shot": cmd_shot,
        "ui": cmd_ui,
        "tap": cmd_tap,
        "swipe": cmd_swipe,
        "type": cmd_type,
        "key": cmd_key,
        "open": cmd_open,
        "notify": cmd_notify,
        "sms": cmd_sms,
        "clip": cmd_clip,
        "photo": cmd_photo,
        "location": cmd_location,
    }
    return handlers[args.cmd](args)


def main(argv: list[str] | None = None) -> None:
    try:
        print(run_cli(argv))
    except Exception as exc:
        print(str(exc), file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
