"""Strict outbound media/file anti-exfiltration validation and inbound inbox helpers."""

from __future__ import annotations

import os
from pathlib import Path
import re

from . import state

IMAGE_ALLOWED_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".gif"}
MAX_IMAGE_BYTES = 10 * 1024 * 1024
MAX_IMAGES_PER_REPLY = 5

FILE_ALLOWED_EXTS = {
    ".zip", ".exe", ".pdf", ".csv", ".txt", ".md", ".tar", ".gz",
    ".png", ".jpg", ".jpeg", ".webp", ".svg", ".html", ".htm",
    ".json", ".docx", ".xlsx", ".pptx", ".py", ".js", ".ts",
    ".css", ".xml", ".yaml", ".yml",
}
MAX_FILE_BYTES = 30 * 1024 * 1024
MAX_FILES_PER_REPLY = 3

MAX_INBOX_IMAGES = 60
MAX_INBOX_FILE_BYTES = 20 * 1024 * 1024

_IMG_MARKER_RE = re.compile(r"\[\[IMAGE:([^\]]+)\]\]")
_MD_LOCAL_IMG_RE = re.compile(r"!\[[^\]]*\]\(((?:file://)?/[^\)\s]+)\)")
_FILE_MARKER_RE = re.compile(r"\[\[FILE:([^\]]+)\]\]")


def _is_under_allowed_roots(resolved_path: Path, allowed_roots: tuple[str, ...]) -> bool:
    for root in allowed_roots:
        try:
            root_path = Path(root).resolve()
            if resolved_path.is_relative_to(root_path):
                return True
        except Exception:
            continue
    return False


def _normalize_media_path(
    raw: str,
    allowed_exts: set[str],
    allowed_roots: tuple[str, ...],
    require_no_symlink: bool = False,
    require_uid: int | None = None,
    base_dir: Path | None = None,
) -> str | None:
    s = (raw or "").strip()
    if s.startswith("file://"):
        s = s[7:]
    try:
        raw_p = Path(s)
        if not raw_p.is_absolute() and base_dir is not None:
            raw_p = base_dir / raw_p
        if require_no_symlink and raw_p.is_symlink():
            return None
        p = raw_p.resolve(strict=True)
    except Exception:
        return None
    if not p.is_file():
        return None
    if p.suffix.lower() not in allowed_exts:
        return None
    if not _is_under_allowed_roots(p, allowed_roots):
        return None
    if require_uid is not None and os.name == "posix":
        try:
            if p.stat().st_uid != require_uid:
                return None
        except Exception:
            return None
    return str(p)


def normalize_image_path(
    raw: str,
    allowed_roots: tuple[str, ...] | None = None,
    require_no_symlink: bool = False,
    require_uid: int | None = None,
    base_dir: Path | None = None,
) -> str | None:
    roots = state.OWNER_IMAGE_ALLOWED_ROOTS if allowed_roots is None else allowed_roots
    return _normalize_media_path(
        raw,
        allowed_exts=IMAGE_ALLOWED_EXTS,
        allowed_roots=roots,
        require_no_symlink=require_no_symlink,
        require_uid=require_uid,
        base_dir=base_dir,
    )


def normalize_file_path(
    raw: str,
    allowed_roots: tuple[str, ...] | None = None,
    require_no_symlink: bool = False,
    require_uid: int | None = None,
    base_dir: Path | None = None,
) -> str | None:
    roots = state.OWNER_FILE_ALLOWED_ROOTS if allowed_roots is None else allowed_roots
    return _normalize_media_path(
        raw,
        allowed_exts=FILE_ALLOWED_EXTS,
        allowed_roots=roots,
        require_no_symlink=require_no_symlink,
        require_uid=require_uid,
        base_dir=base_dir,
    )


def extract_images(
    text: str,
    allowed_roots: tuple[str, ...] | None = None,
    require_no_symlink: bool = False,
    require_uid: int | None = None,
    base_dir: Path | None = None,
) -> tuple[str, list[str]]:
    """Extract verified local image paths from [[IMAGE:...]] or ![alt](/path) syntax."""
    if not text:
        return "", []
    found: list[str] = []
    seen: set[str] = set()

    def _collect(match: re.Match) -> str:
        norm = normalize_image_path(
            match.group(1),
            allowed_roots=allowed_roots,
            require_no_symlink=require_no_symlink,
            require_uid=require_uid,
            base_dir=base_dir,
        )
        if not norm:
            return match.group(0)
        if norm not in seen and len(found) < MAX_IMAGES_PER_REPLY:
            seen.add(norm)
            found.append(norm)
        return ""

    cleaned = _IMG_MARKER_RE.sub(_collect, text)
    cleaned = _MD_LOCAL_IMG_RE.sub(_collect, cleaned)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned).strip()
    return cleaned, found


def extract_files(
    text: str,
    allowed_roots: tuple[str, ...] | None = None,
    require_no_symlink: bool = False,
    require_uid: int | None = None,
    base_dir: Path | None = None,
) -> tuple[str, list[str]]:
    """Extract verified local file paths from [[FILE:...]] syntax."""
    if not text:
        return "", []
    found: list[str] = []
    seen: set[str] = set()

    def _collect(match: re.Match) -> str:
        norm = normalize_file_path(
            match.group(1),
            allowed_roots=allowed_roots,
            require_no_symlink=require_no_symlink,
            require_uid=require_uid,
            base_dir=base_dir,
        )
        if not norm:
            return match.group(0)
        if norm not in seen and len(found) < MAX_FILES_PER_REPLY:
            seen.add(norm)
            found.append(norm)
        return ""

    cleaned = _FILE_MARKER_RE.sub(_collect, text)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned).strip()
    return cleaned, found


def guess_image_ext(data: bytes, file_name: str | None = None) -> str:
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if data.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ".webp"
    if data[:4] in (b"GIF8",):
        return ".gif"
    if file_name:
        ext = Path(file_name).suffix.lower()
        if ext in IMAGE_ALLOWED_EXTS:
            return ext
    return ".png"


def prune_inbox(inbox_dir: Path) -> None:
    try:
        if not inbox_dir.is_dir():
            return
        files = sorted(
            (p for p in inbox_dir.iterdir() if p.is_file() and not p.is_symlink()),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        for old in files[MAX_INBOX_IMAGES:]:
            old.unlink(missing_ok=True)
    except Exception:
        pass


def write_inbox_bytes(inbox_dir: Path, filename: str, data: bytes, chown_guest: bool) -> Path:
    if inbox_dir.is_symlink():
        raise RuntimeError(f"Refusing symlink inbox_dir: {inbox_dir}")
    inbox_dir.mkdir(parents=True, exist_ok=True)
    out_path = inbox_dir / filename
    if out_path.is_symlink():
        raise RuntimeError(f"Refusing symlink target: {out_path}")
    out_path.write_bytes(data)
    try:
        os.chmod(out_path, 0o600)
    except Exception:
        pass
    if chown_guest:
        state.safe_chown_guest(out_path)
    prune_inbox(inbox_dir)
    return out_path
