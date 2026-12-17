"""Feishu Open Platform API I/O: cards, reactions, media uploads/downloads, and mention parsing."""

from __future__ import annotations

import datetime
import json
from pathlib import Path
import re

import lark_oapi as lark
from lark_oapi.api.contact.v3 import GetUserRequest
from lark_oapi.api.im.v1 import (
    CreateFileRequest,
    CreateFileRequestBody,
    CreateImageRequest,
    CreateImageRequestBody,
    CreateMessageRequest,
    CreateMessageRequestBody,
    CreateMessageReactionRequest,
    CreateMessageReactionRequestBody,
    DeleteMessageReactionRequest,
    Emoji,
    GetChatRequest,
    GetMessageRequest,
    GetMessageResourceRequest,
    ReplyMessageRequest,
    ReplyMessageRequestBody,
)

from . import media, state


def fetch_bot_info() -> None:
    """Fetch this bot's own open_id & name via Feishu bot/v3/info so group @mentions match accurately."""
    if not state.api_client:
        return
    try:
        req = (
            lark.BaseRequest.builder()
            .http_method(lark.HttpMethod.GET)
            .uri("/open-apis/bot/v3/info/")
            .token_types({lark.AccessTokenType.TENANT})
            .build()
        )
        resp = state.api_client.request(req)
        if resp.success() and resp.raw and resp.raw.content:
            payload = json.loads(resp.raw.content.decode("utf-8"))
            binfo = payload.get("bot") or {}
            state.bot_open_id = str(binfo.get("open_id") or "").strip()
            state.bot_name = str(binfo.get("app_name") or "").strip()
            state.log.info(
                "Loaded bot identity: name=%r open_id=%s",
                state.bot_name,
                state.bot_open_id[:12] + "..." if state.bot_open_id else "(empty)",
            )
        else:
            state.log.warning(
                "fetch_bot_info unsuccessful: code=%s msg=%s",
                getattr(resp, "code", "?"),
                getattr(resp, "msg", "?"),
            )
    except Exception as exc:
        state.log.warning("fetch_bot_info error (non-fatal): %s", exc)


def fetch_feishu_user_name(open_id: str) -> str | None:
    """Best-effort lookup of Feishu display name via contact.v3.user.get; disables cleanly if scope missing."""
    if state.contact_api_disabled or not state.api_client or not open_id:
        return None
    try:
        req = (
            GetUserRequest.builder()
            .user_id(open_id)
            .user_id_type("open_id")
            .build()
        )
        resp = state.api_client.contact.v3.user.get(req)
        if resp.success() and resp.data and resp.data.user and resp.data.user.name:
            return str(resp.data.user.name).strip()
        code = getattr(resp, "code", None)
        if code in (99991672, 99991663, 99991668, 40003, 40004):
            state.contact_api_disabled = True
            state.log.info("Feishu contact API scope unavailable (code=%s); using alias/id fallback.", code)
        else:
            state.log.debug("contact.v3.user.get non-success open_id=%s code=%s", open_id[:10], code)
    except Exception as exc:
        state.log.debug("contact.v3.user.get error: %s", exc)
    return None


def fetch_feishu_chat_name(chat_id: str) -> str | None:
    """Best-effort lookup of Feishu group chat title via im.v1.chat.get; disables cleanly if scope missing."""
    if state.chat_api_disabled or not state.api_client or not chat_id:
        return None
    try:
        req = GetChatRequest.builder().chat_id(chat_id).build()
        resp = state.api_client.im.v1.chat.get(req)
        if resp.success() and resp.data and getattr(resp.data, "name", None):
            return str(resp.data.name).strip()
        code = getattr(resp, "code", None)
        if code in (99991672, 99991663, 99991668, 40003, 40004):
            state.chat_api_disabled = True
            state.log.info("Feishu chat.get API scope unavailable (code=%s); using /groupname fallback.", code)
    except Exception as exc:
        state.log.debug("im.v1.chat.get error: %s", exc)
    return None


def _extract_snippet_from_raw_msg(mtype: str, raw_body: str) -> str:
    try:
        obj = json.loads(raw_body or "{}")
    except Exception:
        obj = {}
    if not isinstance(obj, dict):
        return (raw_body or "").strip()[:400]
    if mtype == "text":
        return str(obj.get("text") or "").strip()[:500]
    if mtype == "post":
        txt, _, _ = parse_post_content(obj)
        return txt[:500]
    if mtype == "interactive":
        # Extract markdown/text strings from Feishu card JSON (v1 or schema 2.0)
        pieces: list[str] = []
        title = ((obj.get("header") or {}).get("title") or {}).get("content")
        if isinstance(title, str) and title.strip():
            pieces.append(title.strip())
        elems = ((obj.get("body") or {}).get("elements")) or obj.get("elements") or []
        if isinstance(elems, list):
            for el in elems:
                if isinstance(el, dict):
                    c = el.get("content") or (el.get("text") or {}).get("content") if isinstance(el.get("text"), dict) else el.get("content")
                    if isinstance(c, str) and c.strip():
                        pieces.append(c.strip())
        return "\n".join(pieces).strip()[:500] or "[交互卡片消息]"
    if mtype == "image":
        return "[图片消息]"
    if mtype == "file":
        fn = str(obj.get("file_name") or "").strip()
        return f"[文件：{fn}]" if fn else "[文件消息]"
    return f"[{mtype or '消息'}]"


def fetch_message_snippet(message_id: str) -> tuple[str, str] | None:
    """
    Best-effort lookup of a quoted (`parent_id`) Feishu message via im.v1.message.get.
    Returns `(sender_label, text_snippet)` or None if unavailable.
    """
    if not state.api_client or not message_id:
        return None
    try:
        req = GetMessageRequest.builder().message_id(message_id).build()
        resp = state.api_client.im.v1.message.get(req)
        if not resp.success() or not resp.data:
            return None
        items = getattr(resp.data, "items", None) or []
        if not items:
            return None
        item = items[0]
        mtype = str(getattr(item, "msg_type", "") or "")
        body = getattr(item, "body", None)
        raw_content = str(getattr(body, "content", "") or "") if body else ""
        snippet = _extract_snippet_from_raw_msg(mtype, raw_content)
        if not snippet:
            return None
        sender = getattr(item, "sender", None)
        stype = str(getattr(sender, "sender_type", "") or "").lower()
        sid = str(getattr(sender, "id", "") or "")
        sender_lbl = "机器人" if stype == "app" else (f"成员_{state.short_id(sid)}" if sid else "群成员")
        return sender_lbl, snippet
    except Exception as exc:
        state.log.debug("im.v1.message.get (%s) ignored: %s", message_id[:12], exc)
        return None


def add_reaction(
    message_id: str,
    emoji_type: str = "Typing",
    fallbacks: tuple[str, ...] = (),
) -> str | None:
    """Attach a Feishu reaction emoji to a message. Returns reaction_id on success, else None."""
    if not state.api_client or not message_id:
        return None
    cached = state.resolved_reactions.get(emoji_type)
    candidates: list[str] = []
    for cand in (cached, emoji_type, *fallbacks):
        if cand and cand not in candidates:
            candidates.append(cand)

    for cand in candidates:
        try:
            req = (
                CreateMessageReactionRequest.builder()
                .message_id(message_id)
                .request_body(
                    CreateMessageReactionRequestBody.builder()
                    .reaction_type(Emoji.builder().emoji_type(cand).build())
                    .build()
                )
                .build()
            )
            resp = state.api_client.im.v1.message_reaction.create(req)
            if resp.success():
                state.resolved_reactions[emoji_type] = cand
                rid = getattr(getattr(resp, "data", None), "reaction_id", None)
                return str(rid or "")
            code = getattr(resp, "code", None)
            msg = getattr(resp, "msg", "")
            if code == 231001:
                state.log.debug("reaction emoji_type=%s invalid (231001), trying fallback", cand)
                continue
            state.log.warning("add_reaction failed emoji=%s code=%s msg=%s", cand, code, msg)
            return None
        except Exception as exc:
            state.log.warning("add_reaction error emoji=%s: %s", cand, exc)
            return None
    return None


def delete_reaction(message_id: str, reaction_id: str | None) -> None:
    """Remove a previously added Feishu reaction emoji."""
    if not state.api_client or not message_id or not reaction_id:
        return
    try:
        req = (
            DeleteMessageReactionRequest.builder()
            .message_id(message_id)
            .reaction_id(reaction_id)
            .build()
        )
        resp = state.api_client.im.v1.message_reaction.delete(req)
        if not resp.success():
            state.log.debug("delete_reaction non-success code=%s", getattr(resp, "code", None))
    except Exception as exc:
        state.log.debug("delete_reaction ignored: %s", exc)


def split_chunks(text: str, limit: int = state.MAX_CARD_CHARS) -> list[str]:
    text = (text or "").strip()
    if not text:
        return ["（无输出内容）"]
    if len(text) <= limit:
        return [text]
    chunks: list[str] = []
    cur = ""
    for para in text.split("\n"):
        cand = f"{cur}\n{para}" if cur else para
        if len(cand) <= limit:
            cur = cand
        else:
            if cur:
                chunks.append(cur)
            while len(para) > limit:
                chunks.append(para[:limit])
                para = para[limit:]
            cur = para
    if cur:
        chunks.append(cur)
    return chunks


def build_card_json(md_text: str, title: str | None = None, template: str = "blue") -> str:
    card: dict = {
        "schema": "2.0",
        "config": {"wide_screen_mode": True},
        "body": {
            "elements": [
                {"tag": "markdown", "content": md_text},
            ]
        },
    }
    if title:
        card["header"] = {
            "title": {"tag": "plain_text", "content": title},
            "template": template,
        }
    return json.dumps(card, ensure_ascii=False)


def upload_image(
    image_path: str,
    allowed_roots: tuple[str, ...] | None = None,
    require_no_symlink: bool = False,
    require_uid: int | None = None,
    base_dir: Path | None = None,
) -> tuple[str | None, str]:
    if not state.api_client:
        return None, "api client not initialized"
    try:
        norm = media.normalize_image_path(
            image_path,
            allowed_roots=allowed_roots,
            require_no_symlink=require_no_symlink,
            require_uid=require_uid,
            base_dir=base_dir,
        )
        if not norm:
            return None, f"invalid or disallowed image path: {image_path}"
        p = Path(norm)
        size = p.stat().st_size
        if size <= 0 or size > media.MAX_IMAGE_BYTES:
            return None, f"image size invalid ({size} bytes)"
        with open(p, "rb") as f:
            req = (
                CreateImageRequest.builder()
                .request_body(
                    CreateImageRequestBody.builder()
                    .image_type("message")
                    .image(f)
                    .build()
                )
                .build()
            )
            resp = state.api_client.im.v1.image.create(req)
        if not resp.success() or not resp.data or not resp.data.image_key:
            err = f"code={resp.code} msg={resp.msg}"
            state.log.warning("upload_image failed (%s): %s", p.name, err)
            return None, err
        return resp.data.image_key, ""
    except Exception as exc:
        state.log.warning("upload_image error (%s): %s", image_path, exc)
        return None, str(exc)


def send_image(chat_id: str, image_key: str, reply_to_msg_id: str = "") -> tuple[bool, str]:
    if not state.api_client or not image_key:
        return False, "missing client or image_key"
    content = json.dumps({"image_key": image_key}, ensure_ascii=False)
    try:
        if reply_to_msg_id:
            req = (
                ReplyMessageRequest.builder()
                .message_id(reply_to_msg_id)
                .request_body(
                    ReplyMessageRequestBody.builder()
                    .msg_type("image")
                    .content(content)
                    .build()
                )
                .build()
            )
            resp = state.api_client.im.v1.message.reply(req)
        else:
            req = (
                CreateMessageRequest.builder()
                .receive_id_type("chat_id")
                .request_body(
                    CreateMessageRequestBody.builder()
                    .receive_id(chat_id)
                    .msg_type("image")
                    .content(content)
                    .build()
                )
                .build()
            )
            resp = state.api_client.im.v1.message.create(req)
        if not resp.success():
            err = f"code={resp.code} msg={resp.msg}"
            state.log.warning("send_image failed: %s", err)
            return False, err
        return True, ""
    except Exception as exc:
        state.log.warning("send_image error: %s", exc)
        return False, str(exc)


def upload_file(
    file_path: str,
    allowed_roots: tuple[str, ...] | None = None,
    require_no_symlink: bool = False,
    require_uid: int | None = None,
    base_dir: Path | None = None,
) -> tuple[str | None, str]:
    if not state.api_client:
        return None, "api client not initialized"
    try:
        norm = media.normalize_file_path(
            file_path,
            allowed_roots=allowed_roots,
            require_no_symlink=require_no_symlink,
            require_uid=require_uid,
            base_dir=base_dir,
        )
        if not norm:
            return None, f"invalid or disallowed file path: {file_path}"
        p = Path(norm)
        size = p.stat().st_size
        if size <= 0 or size > media.MAX_FILE_BYTES:
            return None, f"file size invalid ({size} bytes)"
        with open(p, "rb") as f:
            req = (
                CreateFileRequest.builder()
                .request_body(
                    CreateFileRequestBody.builder()
                    .file_type("stream")
                    .file_name(p.name)
                    .file(f)
                    .build()
                )
                .build()
            )
            resp = state.api_client.im.v1.file.create(req)
        if not resp.success() or not resp.data or not resp.data.file_key:
            err = f"code={resp.code} msg={resp.msg}"
            state.log.warning("upload_file failed (%s): %s", p.name, err)
            return None, err
        return resp.data.file_key, ""
    except Exception as exc:
        state.log.warning("upload_file error (%s): %s", file_path, exc)
        return None, str(exc)


def send_file(chat_id: str, file_key: str, reply_to_msg_id: str = "") -> tuple[bool, str]:
    if not state.api_client or not file_key:
        return False, "missing client or file_key"
    content = json.dumps({"file_key": file_key}, ensure_ascii=False)
    try:
        if reply_to_msg_id:
            req = (
                ReplyMessageRequest.builder()
                .message_id(reply_to_msg_id)
                .request_body(
                    ReplyMessageRequestBody.builder()
                    .msg_type("file")
                    .content(content)
                    .build()
                )
                .build()
            )
            resp = state.api_client.im.v1.message.reply(req)
        else:
            req = (
                CreateMessageRequest.builder()
                .receive_id_type("chat_id")
                .request_body(
                    CreateMessageRequestBody.builder()
                    .receive_id(chat_id)
                    .msg_type("file")
                    .content(content)
                    .build()
                )
                .build()
            )
            resp = state.api_client.im.v1.message.create(req)
        if not resp.success():
            err = f"code={resp.code} msg={resp.msg}"
            state.log.warning("send_file failed: %s", err)
            return False, err
        return True, ""
    except Exception as exc:
        state.log.warning("send_file error: %s", exc)
        return False, str(exc)


_RICH_MD_RE = re.compile(r"(```|\*\*|^#{1,6}\s|^\|.+\||^[-*+]\s|^\d+\.\s)", re.MULTILINE)


def _should_send_plain_text(cleaned_text: str, max_chars: int = 280) -> bool:
    """Use natural Feishu plain-text bubbles for short conversational replies without rich Markdown."""
    if max_chars <= 0:
        return False
    s = (cleaned_text or "").strip()
    if not s or len(s) > max_chars:
        return False
    if _RICH_MD_RE.search(s):
        return False
    return True


def send_reply(
    chat_id: str,
    reply_to_msg_id: str,
    text: str,
    title: str | None = None,
    template: str = "blue",
    image_allowed_roots: tuple[str, ...] = (),
    file_allowed_roots: tuple[str, ...] = (),
    strict_no_symlink: bool = True,
    require_uid: int | None = None,
    base_dir: Path | None = None,
    prefer_plain_text: bool = False,
) -> None:
    if not state.api_client:
        return
    if image_allowed_roots:
        cleaned_text, image_paths = media.extract_images(
            text,
            allowed_roots=image_allowed_roots,
            require_no_symlink=strict_no_symlink,
            require_uid=require_uid,
            base_dir=base_dir,
        )
    else:
        cleaned_text, image_paths = text, []

    if file_allowed_roots:
        cleaned_text, file_paths = media.extract_files(
            cleaned_text,
            allowed_roots=file_allowed_roots,
            require_no_symlink=strict_no_symlink,
            require_uid=require_uid,
            base_dir=base_dir,
        )
    else:
        file_paths = []

    with state.cfg_lock:
        plain_limit = int(state.cfg.get("group_plain_text_max_chars", 280))
    use_plain = (
        prefer_plain_text
        and not title
        and not image_paths
        and not file_paths
        and _should_send_plain_text(cleaned_text, max_chars=plain_limit)
    )

    sent_text = False
    if cleaned_text or (not image_paths and not file_paths):
        if use_plain:
            plain_payload = json.dumps({"text": cleaned_text.strip()}, ensure_ascii=False)
            ok_p = False
            try:
                if reply_to_msg_id:
                    req = (
                        ReplyMessageRequest.builder()
                        .message_id(reply_to_msg_id)
                        .request_body(
                            ReplyMessageRequestBody.builder()
                            .msg_type("text")
                            .content(plain_payload)
                            .build()
                        )
                        .build()
                    )
                    resp = state.api_client.im.v1.message.reply(req)
                else:
                    req = (
                        CreateMessageRequest.builder()
                        .receive_id_type("chat_id")
                        .request_body(
                            CreateMessageRequestBody.builder()
                            .receive_id(chat_id)
                            .msg_type("text")
                            .content(plain_payload)
                            .build()
                        )
                        .build()
                    )
                    resp = state.api_client.im.v1.message.create(req)
                ok_p = resp.success()
                if not ok_p:
                    state.log.warning("plain text send failed code=%s msg=%s", resp.code, resp.msg)
            except Exception as exc:
                state.log.warning("plain text send error: %s", exc)
            if ok_p:
                sent_text = True

        if not sent_text:
            chunks = split_chunks(cleaned_text)
            for idx, chunk in enumerate(chunks):
                c_title = title if idx == 0 else None
                card_content = build_card_json(chunk, title=c_title, template=template)
                ok = False
                try:
                    if idx == 0 and reply_to_msg_id:
                        req = (
                            ReplyMessageRequest.builder()
                            .message_id(reply_to_msg_id)
                            .request_body(
                                ReplyMessageRequestBody.builder()
                                .msg_type("interactive")
                                .content(card_content)
                                .build()
                            )
                            .build()
                        )
                        resp = state.api_client.im.v1.message.reply(req)
                        ok = resp.success()
                        if not ok:
                            state.log.warning("card reply failed code=%s msg=%s", resp.code, resp.msg)
                    else:
                        req = (
                            CreateMessageRequest.builder()
                            .receive_id_type("chat_id")
                            .request_body(
                                CreateMessageRequestBody.builder()
                                .receive_id(chat_id)
                                .msg_type("interactive")
                                .content(card_content)
                                .build()
                            )
                            .build()
                        )
                        resp = state.api_client.im.v1.message.create(req)
                        ok = resp.success()
                        if not ok:
                            state.log.warning("card create failed code=%s msg=%s", resp.code, resp.msg)
                except Exception as exc:
                    state.log.warning("card send error: %s", exc)

                if not ok:
                    try:
                        req = (
                            CreateMessageRequest.builder()
                            .receive_id_type("chat_id")
                            .request_body(
                                CreateMessageRequestBody.builder()
                                .receive_id(chat_id)
                                .msg_type("text")
                                .content(json.dumps({"text": chunk}, ensure_ascii=False))
                                .build()
                            )
                            .build()
                        )
                        state.api_client.im.v1.message.create(req)
                    except Exception as exc2:
                        state.log.error("plain text fallback failed: %s", exc2)
            sent_text = True

    if image_paths:
        img_errors: list[str] = []
        for idx, img_path in enumerate(image_paths):
            img_key, up_err = upload_image(
                img_path,
                allowed_roots=image_allowed_roots,
                require_no_symlink=strict_no_symlink,
                require_uid=require_uid,
            )
            if not img_key:
                img_errors.append(f"{Path(img_path).name}: {up_err}")
                continue
            reply_id = reply_to_msg_id if (not sent_text and idx == 0) else ""
            ok_img, send_err = send_image(chat_id, img_key, reply_to_msg_id=reply_id)
            if not ok_img:
                img_errors.append(f"{Path(img_path).name}: {send_err}")
        if img_errors:
            warn = "⚠️ 图片发送未成功（若提示权限不足，请在飞书开放平台开启 `im:resource` / `im:resource:upload` 权限）：\n" + "\n".join(
                f"- `{e}`" for e in img_errors
            )
            try:
                req = (
                    CreateMessageRequest.builder()
                    .receive_id_type("chat_id")
                    .request_body(
                        CreateMessageRequestBody.builder()
                        .receive_id(chat_id)
                        .msg_type("interactive")
                        .content(build_card_json(warn, title=None, template="orange"))
                        .build()
                    )
                    .build()
                )
                state.api_client.im.v1.message.create(req)
            except Exception as exc3:
                state.log.error("image error fallback failed: %s", exc3)

    if file_paths:
        file_errors: list[str] = []
        for idx, fpath in enumerate(file_paths):
            file_key, up_err = upload_file(
                fpath,
                allowed_roots=file_allowed_roots,
                require_no_symlink=strict_no_symlink,
                require_uid=require_uid,
            )
            if not file_key:
                file_errors.append(f"{Path(fpath).name}: {up_err}")
                continue
            reply_id = reply_to_msg_id if (not sent_text and not image_paths and idx == 0) else ""
            ok_f, send_err = send_file(chat_id, file_key, reply_to_msg_id=reply_id)
            if not ok_f:
                file_errors.append(f"{Path(fpath).name}: {send_err}")
        if file_errors:
            warn = "⚠️ 文件发送未成功（若提示权限不足，请检查飞书 `im:resource` 权限）：\n" + "\n".join(
                f"- `{e}`" for e in file_errors
            )
            try:
                req = (
                    CreateMessageRequest.builder()
                    .receive_id_type("chat_id")
                    .request_body(
                        CreateMessageRequestBody.builder()
                        .receive_id(chat_id)
                        .msg_type("interactive")
                        .content(build_card_json(warn, title=None, template="orange"))
                        .build()
                    )
                    .build()
                )
                state.api_client.im.v1.message.create(req)
            except Exception as exc4:
                state.log.error("file error fallback failed: %s", exc4)


def download_message_image(
    message_id: str,
    image_key: str,
    inbox_dir: Path,
    chown_guest: bool = False,
) -> tuple[str | None, str]:
    if not state.api_client or not message_id or not image_key:
        return None, "missing message_id or image_key"
    try:
        req = (
            GetMessageResourceRequest.builder()
            .message_id(message_id)
            .file_key(image_key)
            .type("image")
            .build()
        )
        resp = state.api_client.im.v1.message_resource.get(req)
        if not resp.success() or not resp.file:
            err = f"code={resp.code} msg={resp.msg}"
            state.log.warning("download_message_image failed (%s): %s", image_key[:16], err)
            return None, err
        data = resp.file.read(media.MAX_IMAGE_BYTES + 1)
        if not data:
            return None, "empty image payload"
        if len(data) > media.MAX_IMAGE_BYTES:
            return None, f"image exceeds {media.MAX_IMAGE_BYTES // (1024 * 1024)}MB limit"
        ext = media.guess_image_ext(data, getattr(resp, "file_name", None))
        safe_key = re.sub(r"[^a-zA-Z0-9_-]", "", image_key)[-12:] or "img"
        ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        out_path = media.write_inbox_bytes(inbox_dir, f"rx_{ts}_{safe_key}{ext}", data, chown_guest=chown_guest)
        return str(out_path), ""
    except Exception as exc:
        state.log.warning("download_message_image error (%s): %s", image_key[:16], exc)
        return None, str(exc)


def download_message_file(
    message_id: str,
    file_key: str,
    inbox_dir: Path,
    file_name: str = "",
    chown_guest: bool = False,
) -> tuple[str | None, str]:
    if not state.api_client or not message_id or not file_key:
        return None, "missing message_id or file_key"
    try:
        req = (
            GetMessageResourceRequest.builder()
            .message_id(message_id)
            .file_key(file_key)
            .type("file")
            .build()
        )
        resp = state.api_client.im.v1.message_resource.get(req)
        if not resp.success() or not resp.file:
            err = f"code={resp.code} msg={resp.msg}"
            state.log.warning("download_message_file failed (%s): %s", file_key[:16], err)
            return None, err
        data = resp.file.read(media.MAX_INBOX_FILE_BYTES + 1)
        if not data:
            return None, "empty file payload"
        if len(data) > media.MAX_INBOX_FILE_BYTES:
            return None, f"file exceeds {media.MAX_INBOX_FILE_BYTES // (1024 * 1024)}MB limit"
        raw_name = Path((file_name or getattr(resp, "file_name", None) or "attachment.bin")).name
        safe_name = re.sub(r"[^\w.\-]", "_", raw_name).lstrip(".") or "attachment.bin"
        if len(safe_name) > 80:
            stem, suf = Path(safe_name).stem[:64], Path(safe_name).suffix[:16]
            safe_name = f"{stem}{suf}"
        safe_key = re.sub(r"[^a-zA-Z0-9_-]", "", file_key)[-10:] or "file"
        ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        out_path = media.write_inbox_bytes(
            inbox_dir,
            f"rx_{ts}_{safe_key}_{safe_name}",
            data,
            chown_guest=chown_guest,
        )
        return str(out_path), ""
    except Exception as exc:
        state.log.warning("download_message_file error (%s): %s", file_key[:16], exc)
        return None, str(exc)


def parse_post_content(raw_content: dict, mentions=None) -> tuple[str, list[str], list[str]]:
    """Extract plain text, image_keys, and mentioned open_ids from Feishu post (rich text) JSON."""
    mention_map: dict[str, str] = {}
    for m in mentions or []:
        mkey = getattr(m, "key", "") or ""
        mid = getattr(getattr(m, "id", None), "open_id", "") or ""
        if mkey and mid:
            mention_map[mkey] = mid

    body = raw_content
    if "content" not in body:
        for loc in ("zh_cn", "en_us", "ja_jp"):
            if isinstance(body.get(loc), dict):
                body = body[loc]
                break
    lines: list[str] = []
    img_keys: list[str] = []
    at_user_ids: list[str] = []
    title = str(body.get("title") or "").strip()
    if title:
        lines.append(title)
    rows = body.get("content") or []
    if isinstance(rows, list):
        for para in rows:
            if not isinstance(para, list):
                continue
            buf: list[str] = []
            for elem in para:
                if not isinstance(elem, dict):
                    continue
                tag = elem.get("tag")
                if tag in ("text", "a"):
                    t = str(elem.get("text") or "")
                    if t:
                        buf.append(t)
                elif tag == "img":
                    ik = str(elem.get("image_key") or "").strip()
                    if ik and ik not in img_keys and len(img_keys) < 4:
                        img_keys.append(ik)
                elif tag == "emotion":
                    etype = str(elem.get("emoji_type") or "").strip()
                    if etype:
                        buf.append(f"[{etype}]")
                elif tag == "at":
                    raw_uid = str(elem.get("user_id") or "").strip()
                    uid = mention_map.get(raw_uid, raw_uid)
                    nm = str(elem.get("user_name") or "").strip()
                    if uid:
                        at_user_ids.append(uid)
                    if nm and not (state.bot_open_id and uid == state.bot_open_id) and not (state.bot_name and nm == state.bot_name):
                        buf.append(f"@{nm}")
            line = "".join(buf).strip()
            if line:
                lines.append(line)
    return "\n".join(lines).strip(), img_keys, at_user_ids


def has_any_mention(msg, post_at_ids: list[str] | None = None) -> bool:
    """Return True if a Feishu group message explicitly @mentions anyone (human or bot)."""
    mentions = getattr(msg, "mentions", None) or []
    return bool(mentions or post_at_ids)


def is_group_message_for_bot(msg, text: str, post_at_ids: list[str], extra_group_cmds: set[str] | None = None) -> bool:
    """Decide whether a group message is explicitly directed at this bot."""
    mentions = getattr(msg, "mentions", None) or []
    if state.bot_open_id:
        for m in mentions:
            mid = getattr(getattr(m, "id", None), "open_id", "") or ""
            if mid == state.bot_open_id:
                return True
        if state.bot_open_id in post_at_ids:
            return True
        # Explicitly mentions someone else (another bot or human) — never hijack it
        if mentions or post_at_ids:
            return False
    else:
        if mentions or post_at_ids:
            return True

    stripped = (text or "").strip()
    first = stripped.split()[0].lower() if stripped else ""
    direct_cmds = {
        "/new",
        "/reset",
        "/help",
        "/model",
        "/models",
        "/task",
        "/bg",
        "/tasks",
        "/cancel",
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
    if extra_group_cmds:
        direct_cmds |= extra_group_cmds
    return first in direct_cmds


def strip_bot_mentions(text: str, mentions) -> str:
    """Remove bot @mention placeholders while turning human @mention placeholders into @Name."""
    if not text or not mentions:
        return text
    out = text
    for m in mentions:
        key = getattr(m, "key", "") or ""
        if not key:
            continue
        mid = getattr(getattr(m, "id", None), "open_id", "") or ""
        mname = (getattr(m, "name", "") or "").strip()
        is_bot_mention = bool(state.bot_open_id and mid == state.bot_open_id) or (
            not state.bot_open_id and bool(state.bot_name and mname == state.bot_name)
        )
        if is_bot_mention or not mname:
            out = out.replace(key, "")
        else:
            out = out.replace(key, f"@{mname}")
    return re.sub(r"[ \t]{2,}", " ", out).strip()
