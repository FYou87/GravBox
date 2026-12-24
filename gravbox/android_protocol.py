"""Shared protocol constants, pairing/token crypto, UI formatting, and sensitive-screen detection
for GravBox Android peripheral nodes and local Android drivers."""

from __future__ import annotations

import datetime
import hashlib
import hmac
import io
import os
from pathlib import Path
import re
import secrets
import tempfile
from typing import Any

# Granular permission keys enforced on-device (sms/camera/location fail-closed False by default)
PERMISSION_KEYS: tuple[str, ...] = (
    "screen",
    "input",
    "notify",
    "sms",
    "camera",
    "location",
)

DEFAULT_PERMISSIONS: dict[str, bool] = {
    "screen": True,
    "input": True,
    "notify": True,
    "sms": False,
    "camera": False,
    "location": False,
}

# Exact action -> required device permission map (None means always allowed when not paused)
ACTION_PERMISSION_MAP: dict[str, str | None] = {
    "status": None,
    "shot": "screen",
    "ui": "screen",
    "tap": "input",
    "swipe": "input",
    "type": "input",
    "key": "input",
    "open": "input",
    "clip_set": "input",
    "notify": "notify",
    "clip_get": "notify",
    "sms": "sms",
    "photo": "camera",
    "location": "location",
}

PAIR_CODE_TTL_SECS: int = 300
PAIR_MAX_FAILURES: int = 5

# Unambiguous uppercase alphabet (omits 0/O/1/I)
_PAIR_ALPHABET = "23456789ABCDEFGHJKLMNPQRSTUVWXYZ"
_PAIR_CLEAN_RE = re.compile(r"[\s\-_]+")

# Keywords and app package indicators that trigger an automatic Agent PAUSE warning
SENSITIVE_KEYWORDS: tuple[str, ...] = (
    # Chinese financial / auth / verification keywords
    "支付密码",
    "交易密码",
    "输入密码",
    "登录密码",
    "手势密码",
    "指纹支付",
    "面容支付",
    "刷脸支付",
    "确认支付",
    "立即支付",
    "确认付款",
    "收银台",
    "付款码",
    "转账",
    "提现",
    "银行卡",
    "网银",
    "验证码",
    "短信验证",
    "图形验证",
    "滑块验证",
    "安全验证",
    "人机验证",
    "二次验证",
    "实名认证",
    "身份证号",
    # English financial / auth / verification keywords
    "password",
    "passcode",
    "pin code",
    "enter pin",
    "two-factor",
    "2fa",
    "authenticator",
    "one-time code",
    "otp",
    "verification code",
    "captcha",
    "recaptcha",
    "hcaptcha",
    "confirm payment",
    "pay now",
    "checkout",
    "bank transfer",
    "credit card",
    "cvv",
    "wallet",
    # Sensitive financial / password-manager Android package indicators
    "com.eg.android.alipaygphone",
    "com.unionpay",
    "com.icbc",
    "com.chinamworld",
    "com.cmbchina",
    "com.bankcomm",
    "com.abchina",
    "com.ccb",
    "com.psbc",
    "com.paypal.android",
    "com.venmo",
    "com.squareup.cash",
    "com.google.android.apps.walletnfcrel",
    "com.google.android.apps.authenticator2",
    "com.authy.authy",
    "com.azure.authenticator",
    "com.x8bit.bitwarden",
    "com.onepassword",
    "com.agilebits.onepassword",
    "keepass",
)

_MAX_SAVED_SHOTS = 40


def generate_pair_code() -> str:
    """Generate a single-use 8-character pair code formatted as `GB-XXXX-XXXX`."""
    part1 = "".join(secrets.choice(_PAIR_ALPHABET) for _ in range(4))
    part2 = "".join(secrets.choice(_PAIR_ALPHABET) for _ in range(4))
    return f"GB-{part1}-{part2}"


def normalize_pair_code(raw: str) -> str:
    """
    Normalize a user-entered pair code to canonical `GB-XXXX-XXXX` uppercase form,
    ignoring spaces, dashes, and underscores, with optional `GB` prefix.
    Returns `""` if the input cannot represent an 8-character alphanumeric code.
    """
    cleaned = _PAIR_CLEAN_RE.sub("", str(raw or "").strip().upper())
    if not cleaned:
        return ""
    if cleaned.startswith("GB") and len(cleaned) == 10:
        body = cleaned[2:]
    elif len(cleaned) == 8:
        body = cleaned
    else:
        return ""
    if not body.isalnum():
        return ""
    return f"GB-{body[:4]}-{body[4:]}"


def generate_device_id() -> str:
    """Generate a random device identifier (`dev_<8hex>`)."""
    return f"dev_{secrets.token_hex(4)}"


def generate_device_token() -> str:
    """Generate a 256-bit hex device bearer token (64 hex chars)."""
    return secrets.token_hex(32)


def generate_req_id() -> str:
    """Generate a unique RPC command request ID (`req_<12hex>`)."""
    return f"req_{secrets.token_hex(6)}"


def hash_token(token: str) -> str:
    """Return SHA-256 hex digest of a device bearer token (never persist raw tokens)."""
    return hashlib.sha256(str(token or "").encode("utf-8")).hexdigest()


def verify_token(token: str, stored_hash: str) -> bool:
    """Constant-time verification of a plaintext bearer token against its stored SHA-256 hex digest."""
    if not token or not stored_hash:
        return False
    expected = str(stored_hash).strip().lower()
    if len(expected) != 64:
        return False
    return hmac.compare_digest(hash_token(token), expected)


def normalize_permissions(raw: dict[str, Any] | None = None) -> dict[str, bool]:
    """Return a clean permissions dict merged with fail-closed `DEFAULT_PERMISSIONS`."""
    out = dict(DEFAULT_PERMISSIONS)
    if isinstance(raw, dict):
        for key in PERMISSION_KEYS:
            if key in raw:
                out[key] = bool(raw[key])
    return out


def check_action_allowed(
    action: str,
    permissions: dict[str, Any] | None = None,
    paused: bool = False,
) -> tuple[bool, int, str]:
    """
    Check whether `action` is allowed under current device `paused` state and `permissions`.
    Returns `(allowed, http_like_code, error_code)`.
    """
    if paused:
        return False, 403, "paused_by_device"
    act = str(action or "").strip().lower()
    if act not in ACTION_PERMISSION_MAP:
        return False, 400, f"unknown_action:{act}"
    req_perm = ACTION_PERMISSION_MAP[act]
    if req_perm is None:
        return True, 200, ""
    norm = normalize_permissions(permissions)
    if not norm.get(req_perm, False):
        return False, 403, f"permission_disabled_on_device:{req_perm}"
    return True, 200, ""


def detect_sensitive_context(
    text_or_app: str = "",
    ui_nodes: list[dict[str, Any]] | None = None,
) -> str:
    """
    Detect payment, banking, password, 2FA, or CAPTCHA screens from foreground app/text
    and/or parsed accessibility UI nodes. Returns a non-empty warning banner if sensitive,
    or `""` otherwise.
    """
    reasons: list[str] = []
    haystacks: list[str] = []

    if text_or_app:
        haystacks.append(str(text_or_app))

    if ui_nodes:
        for node in ui_nodes:
            if not isinstance(node, dict):
                continue
            if node.get("password") or node.get("is_password") or node.get("isPassword"):
                if "password_field" not in reasons:
                    reasons.append("password_field")
            for field_name in ("text", "desc", "content_desc", "contentDesc", "resource_id", "resourceId", "package"):
                val = node.get(field_name)
                if val:
                    haystacks.append(str(val))

    combined_low = "\n".join(haystacks).lower()
    if combined_low:
        for kw in SENSITIVE_KEYWORDS:
            if kw.lower() in combined_low:
                if kw not in reasons:
                    reasons.append(kw)
                if len(reasons) >= 3:
                    break

    if not reasons:
        return ""
    matched = ", ".join(reasons[:3])
    return (
        f"⚠️ 敏感页面告警（命中：{matched}）：检测到可能涉及密码/支付/转账/银行/验证码界面。"
        "请立即暂停所有自动化操作，将当前画面回传管理员并等待管理员人工处理！"
    )


def overlay_coordinate_grid(png_bytes: bytes, step: int = 100) -> bytes:
    """
    Draw a semi-transparent coordinate grid (every `step` px) on PNG/JPEG image bytes
    so Vision models can locate tap coordinates accurately.
    Gracefully returns `png_bytes` unchanged if Pillow is unavailable or decoding fails.
    """
    if not png_bytes:
        return png_bytes
    try:
        from PIL import Image, ImageDraw, ImageFont
    except ImportError:
        return png_bytes

    step = max(40, min(int(step), 400))
    try:
        with Image.open(io.BytesIO(png_bytes)) as src:
            img = src.convert("RGBA")
        w, h = img.size
        overlay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        draw = ImageDraw.Draw(overlay)
        font = ImageFont.load_default()

        for x in range(step, w, step):
            draw.line([(x, 0), (x, h)], fill=(255, 59, 48, 125), width=1)
            draw.rectangle([(x + 2, 2), (x + 38, 16)], fill=(0, 0, 0, 180))
            draw.text((x + 4, 4), str(x), fill=(255, 230, 0, 255), font=font)

        for y in range(step, h, step):
            draw.line([(0, y), (w, y)], fill=(255, 59, 48, 125), width=1)
            draw.rectangle([(2, y + 2), (38, y + 16)], fill=(0, 0, 0, 180))
            draw.text((4, y + 4), str(y), fill=(255, 230, 0, 255), font=font)

        combined = Image.alpha_composite(img, overlay).convert("RGB")
        buf = io.BytesIO()
        combined.save(buf, format="PNG")
        return buf.getvalue()
    except Exception:
        return png_bytes


def format_ui_tree(nodes: list[dict[str, Any]], max_items: int = 60) -> str:
    """Format parsed Android UI accessibility nodes into a compact, LLM-readable list."""
    if not nodes:
        return "（未获取到可交互或带文本的 UI 节点）"

    limit = max(1, int(max_items))
    lines: list[str] = [f"共提取 {len(nodes)} 个 UI 节点（展示前 {min(len(nodes), limit)} 个）："]
    for idx, node in enumerate(nodes[:limit], 1):
        if not isinstance(node, dict):
            continue
        text = str(node.get("text") or "").strip()
        desc = str(node.get("desc") or node.get("content_desc") or node.get("contentDesc") or "").strip()
        res_id = str(node.get("resource_id") or node.get("resourceId") or "").strip()
        if "/" in res_id:
            res_id = res_id.split("/", 1)[1]
        cls = str(node.get("class") or node.get("className") or "").strip()
        if "." in cls:
            cls = cls.rsplit(".", 1)[-1]

        cx = node.get("cx")
        cy = node.get("cy")
        if (cx is None or cy is None) and isinstance(node.get("bounds"), (list, tuple)) and len(node["bounds"]) == 4:
            b = node["bounds"]
            cx = (int(b[0]) + int(b[2])) // 2
            cy = (int(b[1]) + int(b[3])) // 2

        flags: list[str] = []
        if node.get("clickable"):
            flags.append("click")
        if node.get("editable"):
            flags.append("edit")
        if node.get("password") or node.get("is_password") or node.get("isPassword"):
            flags.append("PASSWORD")
        if node.get("scrollable"):
            flags.append("scroll")

        label_parts: list[str] = []
        if text:
            label_parts.append(f'"{text[:60]}"')
        if desc and desc != text:
            label_parts.append(f"desc={desc[:40]}")
        if res_id:
            label_parts.append(f"id={res_id[:36]}")
        if not label_parts and cls:
            label_parts.append(cls)

        coord_str = f"({cx},{cy})" if cx is not None and cy is not None else "(?,?)"
        flag_str = f" [{','.join(flags)}]" if flags else ""
        cls_str = f" <{cls}>" if cls and label_parts and label_parts[0] != cls else ""
        lines.append(f"{idx}. {coord_str}{flag_str} {' '.join(label_parts)}{cls_str}")

    if len(nodes) > limit:
        lines.append(f"...（其余 {len(nodes) - limit} 个节点已省略）")
    return "\n".join(lines)


def get_shot_dir() -> Path:
    """Return private screenshot directory `<tempdir>/gravbox-android-shots` (`0700` on POSIX)."""
    env_dir = (os.environ.get("GRAVBOX_ANDROID_SHOT_DIR") or "").strip()
    shot_dir = Path(env_dir) if env_dir else (Path(tempfile.gettempdir()) / "gravbox-android-shots")
    shot_dir.mkdir(parents=True, exist_ok=True)
    try:
        if os.name == "posix":
            os.chmod(shot_dir, 0o700)
    except OSError:
        pass
    try:
        files = sorted(
            (p for p in shot_dir.iterdir() if p.is_file() and p.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp")),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        for old in files[_MAX_SAVED_SHOTS:]:
            old.unlink(missing_ok=True)
    except Exception:
        pass
    return shot_dir


def save_screenshot_bytes(
    img_bytes: bytes,
    prefix: str = "shot",
    image_mime: str = "image/png",
    grid: bool = False,
) -> Path:
    """Save decoded Android screenshot/photo bytes to `<tempdir>/gravbox-android-shots/` (`0600`)."""
    data = overlay_coordinate_grid(img_bytes) if grid else img_bytes
    mime_low = str(image_mime or "").lower()
    if grid or data.startswith(b"\x89PNG\r\n\x1a\n"):
        ext = ".png"
    elif "jpeg" in mime_low or "jpg" in mime_low or data.startswith(b"\xff\xd8\xff"):
        ext = ".jpg"
    elif "webp" in mime_low or (len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP"):
        ext = ".webp"
    else:
        ext = ".png"

    ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S_%f")[:18]
    suffix_tag = "_grid" if grid else ""
    out_path = get_shot_dir() / f"{prefix}_{ts}{suffix_tag}{ext}"
    tmp_path = out_path.with_suffix(out_path.suffix + ".tmp")
    tmp_path.write_bytes(data)
    try:
        if os.name == "posix":
            os.chmod(tmp_path, 0o600)
    except OSError:
        pass
    os.replace(tmp_path, out_path)
    try:
        if os.name == "posix":
            os.chmod(out_path, 0o600)
    except OSError:
        pass
    return out_path
