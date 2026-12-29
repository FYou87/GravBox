#!/usr/bin/env python3
"""
GravBox Read-Only Baidu Tieba Reader Library & CLI (`tools/tieba_ctl.py`).

Pure Python stdlib (zero Node.js / zero pip dependencies), usable across Linux, Windows,
macOS, and Android Termux — both directly by GravBox Agent CLIs and via `plugins/tieba.py`.

Capabilities (strictly GET read-only; NEVER posts, replies, DMs, or bypasses verification):
  - `forum <kw_or_url>`    Read a Tieba forum's thread list (sticky/good flags, replies, tid)
  - `thread <tid_or_url>`  Read thread floors + inline comments (`--see-lz`, `--no-comments`)
  - `comments <tid> <pid>` Paginate sub-floor comments (楼中楼) for a specific `postId`

Hardened fixes over legacy JS readers:
  1. `see_lz=True` properly forwards `see_lz=1` to `/p/totalComment`.
  2. `--json` trims items structurally when exceeding `max_output_chars`, always emitting valid JSON.
  3. Thread-safe atomic slot-based rate limiter prevents concurrent bursts; `CookieJar` preserves
     intermediate 302 `Set-Cookie` headers and re-applies user `BDUSS`/`STOKEN` after warmup.
  4. Verification detection checks absence of real `.l_post` / `li.j_thread_list` before body
     keyword heuristics, avoiding false positives on normal short posts mentioning "网络不给力".
  5. Safe Unicode entity decoding (`0 <= cp <= 0x10FFFF`), paired `pagelet_html` unwrapping,
     and automatic trailing-"吧" retry fallback.
"""

from __future__ import annotations

import argparse
import datetime
from html.parser import HTMLParser
import http.cookiejar
import json
import os
from pathlib import Path
import re
import sys
import threading
import time
from typing import Any
import urllib.error
from urllib.parse import parse_qs, quote, unquote, urlencode, urlparse
import urllib.request

DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
TIEBA_BASE = "https://tieba.baidu.com"
BAIDU_HOME = "https://www.baidu.com/"
TIEBA_HOME = "https://tieba.baidu.com/"
ACCEPT_HTML = "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"
ACCEPT_JSON = "application/json, text/javascript, */*; q=0.01"

VERIFICATION_MESSAGE = (
    "百度贴吧要求完成安全验证，已停止抓取（不会尝试绕过验证）。"
    "请稍后重试，或在浏览器完成验证后，通过 plugins.config.tieba.cookie 或环境变量 TIEBA_COOKIE 提供有效 Cookie。"
)

_VERIFY_URL_RE = re.compile(
    r"wappass\.baidu\.com|passport\.baidu\.com/v|captcha|tieba\.baidu\.com/(?:verify|security)|verify\.baidu\.com",
    re.IGNORECASE,
)
_VERIFY_TITLE_RE = re.compile(r"安全验证|验证码|百度验证")
_VERIFY_BODY_RE = re.compile(r"百度安全验证|请完成安全验证|请输入验证码|完成下方验证|网络不给力")
_PAGELET_CODE_RE = re.compile(
    r"<code\b([^>]*\bclass\s*=\s*[\"'][^\"']*\bpagelet_html\b[^\"']*[\"'][^>]*)>\s*<!--([\s\S]*?)-->\s*</code>",
    re.IGNORECASE,
)
_MEDIA_UL_RE = re.compile(
    r"<ul\b[^>]*\bclass\s*=\s*[\"'][^\"']*\bthreadlist_media\b[^\"']*[\"'][^>]*>[\s\S]*?</ul>",
    re.IGNORECASE,
)
_NUM_DEC_ENTITY_RE = re.compile(r"&#(\d+);")
_NUM_HEX_ENTITY_RE = re.compile(r"&#x([0-9a-fA-F]+);")
_SCRIPT_STYLE_RE = re.compile(r"<(?:script|style|noscript|template)\b[\s\S]*?</(?:script|style|noscript|template)>", re.IGNORECASE)


class TiebaError(Exception):
    def __init__(self, message: str, code: str = "TIEBA_ERROR") -> None:
        super().__init__(message)
        self.code = code


def _clamp_int(value: Any, fallback: int, lo: int, hi: int) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        return fallback
    return max(lo, min(hi, n))


def _to_int(value: Any) -> int:
    s = re.sub(r"[^\d-]", "", str(value or ""))
    try:
        return int(s)
    except ValueError:
        return 0


def decode_entities_safe(text: str) -> str:
    """Decode HTML entities safely without throwing RangeError/ValueError on malformed codepoints."""
    s = str(text or "")

    def _dec(m: re.Match[str]) -> str:
        try:
            cp = int(m.group(1), 10)
            if 0 <= cp <= 0x10FFFF and not (0xD800 <= cp <= 0xDFFF):
                return chr(cp)
        except Exception:
            pass
        return ""

    def _hex(m: re.Match[str]) -> str:
        try:
            cp = int(m.group(1), 16)
            if 0 <= cp <= 0x10FFFF and not (0xD800 <= cp <= 0xDFFF):
                return chr(cp)
        except Exception:
            pass
        return ""

    s = re.sub(r"&nbsp;", " ", s, flags=re.IGNORECASE)
    s = s.replace("&quot;", '"').replace("&#39;", "'").replace("&#x27;", "'").replace("&apos;", "'")
    s = s.replace("&lt;", "<").replace("&gt;", ">")
    s = _NUM_DEC_ENTITY_RE.sub(_dec, s)
    s = _NUM_HEX_ENTITY_RE.sub(_hex, s)
    s = s.replace("&amp;", "&")
    return s


def _parse_json_attr(raw: str | None) -> dict[str, Any] | None:
    if not raw:
        return None
    for cand in (raw, decode_entities_safe(raw)):
        try:
            obj = json.loads(cand)
            if isinstance(obj, dict):
                return obj
        except Exception:
            continue
    return None


def format_unix_time(value: Any) -> str:
    try:
        n = float(value)
    except (TypeError, ValueError):
        return ""
    if n <= 0:
        return ""
    secs = n / 1000.0 if n > 1e12 else n
    tz = datetime.timezone(datetime.timedelta(hours=8))
    return datetime.datetime.fromtimestamp(secs, tz=tz).strftime("%Y-%m-%d %H:%M")


def _normalize_image_url(raw: str | None) -> str:
    v = str(raw or "").strip()
    if not v or re.match(r"^(?:data|javascript):", v, re.IGNORECASE):
        return ""
    if v.startswith("//"):
        v = "https:" + v
    elif v.startswith("/"):
        v = TIEBA_BASE + v
    return v if re.match(r"^https?://", v, re.IGNORECASE) else ""


def _normalize_link_url(raw: str | None) -> str:
    v = str(raw or "").strip()
    if not v:
        return ""
    if v.startswith("//"):
        v = "https:" + v
    return v if re.match(r"^https?://", v, re.IGNORECASE) else ""


def _should_show_href(absolute: str) -> bool:
    try:
        u = urlparse(absolute)
        host = (u.hostname or "").lower()
        path = u.path or ""
        if host == "tieba.baidu.com" or host.endswith(".tieba.baidu.com"):
            if re.match(r"^/(?:home/main|i/sys/jump|mo/q|f/search|bawu2/)", path, re.IGNORECASE):
                return False
            return True
        if (host == "baidu.com" or host.endswith(".baidu.com")) and re.match(r"^/(?:s|sf)$", path, re.IGNORECASE):
            return False
        return True
    except Exception:
        return False


def _clean_plain_text(text: str) -> str:
    s = str(text or "").replace("\u00a0", " ")
    s = re.sub(r"\r\n?", "\n", s)
    s = re.sub(r"[ \t]+\n", "\n", s)
    s = re.sub(r"\n[ \t]+", "\n", s)
    s = re.sub(r"[ \t]{2,}", " ", s)
    s = re.sub(r"\n{3,}", "\n\n", s)
    return s.strip()


# ---------------------------------------------------------------------------
# Lightweight Stdlib DOM Tree (Zero Third-Party Dependencies)
# ---------------------------------------------------------------------------
_VOID_TAGS = frozenset({"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"})


class _Node:
    __slots__ = ("tag", "attrs", "children", "text", "parent", "classes")

    def __init__(self, tag: str, attrs: dict[str, str] | None = None, text: str = "", parent: "_Node | None" = None) -> None:
        self.tag = tag
        self.attrs = attrs or {}
        self.children: list[_Node] = []
        self.text = text
        self.parent = parent
        cls_raw = self.attrs.get("class", "")
        self.classes = frozenset(c for c in cls_raw.split() if c)

    def attr(self, name: str, default: str = "") -> str:
        return self.attrs.get(name, default)

    def has_class(self, cls: str) -> bool:
        return cls in self.classes

    def iter_descendants(self):
        stack = list(reversed(self.children))
        while stack:
            node = stack.pop()
            yield node
            if node.children:
                stack.extend(reversed(node.children))

    def find_all(self, *, tag: str | None = None, cls: str | None = None) -> list["_Node"]:
        out: list[_Node] = []
        for n in self.iter_descendants():
            if n.tag == "#text":
                continue
            if tag is not None and n.tag != tag:
                continue
            if cls is not None and cls not in n.classes:
                continue
            out.append(n)
        return out

    def find_first(self, *, tag: str | None = None, cls: str | None = None) -> "_Node | None":
        for n in self.iter_descendants():
            if n.tag == "#text":
                continue
            if tag is not None and n.tag != tag:
                continue
            if cls is not None and cls not in n.classes:
                continue
            return n
        return None

    def get_text(self) -> str:
        parts: list[str] = []
        stack = [self]
        while stack:
            n = stack.pop()
            if n.tag == "#text":
                parts.append(n.text)
            elif n.tag in ("script", "style", "noscript", "template"):
                continue
            else:
                if n.children:
                    stack.extend(reversed(n.children))
        return "".join(parts)


class _DOMBuilder(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=False)
        self.root = _Node("#root")
        self.cur = self.root

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        adict = {k.lower(): decode_entities_safe(v) if v is not None else "" for k, v in attrs}
        node = _Node(t, adict, parent=self.cur)
        self.cur.children.append(node)
        if t not in _VOID_TAGS:
            self.cur = node

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        adict = {k.lower(): decode_entities_safe(v) if v is not None else "" for k, v in attrs}
        self.cur.children.append(_Node(t, adict, parent=self.cur))

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in _VOID_TAGS:
            return
        # Walk up to closest matching open tag (handles unclosed HTML gracefully)
        walker: _Node | None = self.cur
        depth = 0
        while walker is not None and walker is not self.root and depth < 32:
            if walker.tag == t:
                self.cur = walker.parent or self.root
                return
            walker = walker.parent
            depth += 1

    def handle_data(self, data: str) -> None:
        if data:
            self.cur.children.append(_Node("#text", text=data, parent=self.cur))

    def handle_entityref(self, name: str) -> None:
        self.cur.children.append(_Node("#text", text=decode_entities_safe(f"&{name};"), parent=self.cur))

    def handle_charref(self, name: str) -> None:
        self.cur.children.append(_Node("#text", text=decode_entities_safe(f"&#{name};"), parent=self.cur))


def _parse_dom(html: str) -> _Node:
    b = _DOMBuilder()
    b.feed(str(html or ""))
    b.close()
    return b.root


def _collect_node_text(node: _Node, parts: list[str], images: list[str]) -> None:
    if node.tag == "#text":
        parts.append(node.text)
        return
    if node.tag in ("script", "style", "noscript", "template"):
        return
    if node.tag == "br":
        parts.append("\n")
        return
    if node.tag == "img":
        cls = node.attr("class")
        alt = node.attr("alt").strip()
        src = node.attr("src").strip()
        data_orig = node.attr("data-original").strip()
        raw_src = (data_orig or src) if (not src or src.lower().startswith("data:")) else (src or data_orig)
        is_emoji = bool(
            re.search(r"BDE_Smiley|emoticon|smiley|face", cls, re.IGNORECASE)
            or re.search(r"image_emoticon|editor/images|face/", raw_src, re.IGNORECASE)
        )
        if is_emoji:
            parts.append(f"[{alt}]" if alt else "[表情]")
            return
        img_url = _normalize_image_url(raw_src)
        if img_url and img_url not in images:
            images.append(img_url)
        parts.append("[图片]")
        return
    if node.tag == "a":
        has_img = node.find_first(tag="img") is not None
        if not has_img:
            href = _normalize_link_url(node.attr("href"))
            label = re.sub(r"\s+", " ", node.get_text()).strip()
            if href and _should_show_href(href) and label != href:
                parts.append(f"{label} ({href})" if label else href)
            else:
                parts.append(label)
            return
    for ch in node.children:
        _collect_node_text(ch, parts, images)
    if node.tag in ("p", "div", "li", "blockquote", "tr"):
        parts.append("\n")


def convert_html_to_text(html: str) -> tuple[str, list[str]]:
    if not html:
        return "", []
    root = _parse_dom(html)
    parts: list[str] = []
    images: list[str] = []
    for ch in root.children:
        _collect_node_text(ch, parts, images)
    return _clean_plain_text("".join(parts)), images


def unwrap_pagelets(html: str) -> str:
    """Safely unwrap paired `<code class="...pagelet_html..."><!-- ... --></code>` blocks."""
    return _PAGELET_CODE_RE.sub(lambda m: f"<div{m.group(1)}>{m.group(2)}</div>", str(html or ""))


def looks_like_verification(url: str, body: str, content_type: str = "") -> bool:
    """
    Detect Baidu security-verification interstitials accurately without false-positiving
    on genuine short posts that happen to mention words like '网络不给力'.
    """
    if _VERIFY_URL_RE.search(str(url or "")):
        return True
    if "json" in (content_type or "").lower():
        return False

    html = str(body or "")
    tm = re.search(r"<title[^>]*>([\s\S]*?)</title>", html, re.IGNORECASE)
    title = re.sub(r"\s+", " ", decode_entities_safe(tm.group(1))).strip() if tm else ""
    if _VERIFY_TITLE_RE.search(title):
        return True

    if not re.search(r"<html\b|<title\b", html, re.IGNORECASE):
        return False

    # Fix #4: If the HTML actually contains genuine Tieba thread floors or forum list items,
    # NEVER misclassify a short post mentioning "网络不给力" as a CAPTCHA wall!
    unwrapped = unwrap_pagelets(html)
    if re.search(r'class\s*=\s*["\'][^"\']*\b(?:l_post|j_thread_list)\b', unwrapped, re.IGNORECASE):
        return False

    stripped = _SCRIPT_STYLE_RE.sub(" ", html)
    plain = re.sub(r"\s+", " ", decode_entities_safe(re.sub(r"<[^>]+>", " ", stripped))).strip()
    if len(plain) <= 8000 and _VERIFY_BODY_RE.search(plain):
        return True
    return False


# ---------------------------------------------------------------------------
# URL & Input Parsing
# ---------------------------------------------------------------------------
def parse_thread_url(raw: str) -> dict[str, Any]:
    s = str(raw or "").strip()
    res: dict[str, Any] = {"tid": "", "page": None, "see_lz": None}
    if not s:
        return res
    m = re.search(r"(?:tieba\.baidu\.com)?/p/(\d+)", s, re.IGNORECASE) or re.search(r"[?&](?:tid|kz)=(\d+)", s, re.IGNORECASE)
    if m:
        res["tid"] = m.group(1)
    elif s.isdigit():
        res["tid"] = s

    cand = s
    if not re.match(r"^[a-z][a-z0-9+.-]*://", cand, re.IGNORECASE):
        if re.match(r"^(?:www\.)?tieba\.baidu\.com/", cand, re.IGNORECASE):
            cand = "https://" + cand
        elif cand.startswith("/p/"):
            cand = TIEBA_BASE + cand
    try:
        u = urlparse(cand)
        qs = parse_qs(u.query)
        if "pn" in qs and not re.match(r"^/mo/q/", u.path or "", re.IGNORECASE):
            pn = _to_int(qs["pn"][0])
            if pn >= 1:
                res["page"] = pn
        if "see_lz" in qs:
            v = qs["see_lz"][0].lower()
            if v in ("1", "true"):
                res["see_lz"] = True
            elif v in ("0", "false"):
                res["see_lz"] = False
        if not res["tid"]:
            for k in ("tid", "kz"):
                if k in qs and qs[k][0].isdigit():
                    res["tid"] = qs[k][0]
                    break
    except Exception:
        pass
    return res


def parse_forum_url(raw: str) -> dict[str, Any]:
    s = str(raw or "").strip()
    res: dict[str, Any] = {"kw": "", "page": None}
    if not s:
        return res
    cand = s
    if not re.match(r"^[a-z][a-z0-9+.-]*://", cand, re.IGNORECASE):
        if cand.startswith("//"):
            cand = "https:" + cand
        elif re.match(r"^(?:www\.)?tieba\.baidu\.com/", cand, re.IGNORECASE):
            cand = "https://" + cand
        elif cand.startswith("/f?"):
            cand = TIEBA_BASE + cand
    try:
        u = urlparse(cand)
        qs = parse_qs(u.query)
        if "kw" in qs and qs["kw"][0].strip():
            res["kw"] = unquote(qs["kw"][0]).strip()
        if "pn" in qs:
            pn = max(0, _to_int(qs["pn"][0]))
            res["page"] = (pn // 50) + 1
    except Exception:
        pass
    return res


# ---------------------------------------------------------------------------
# HTML / JSON Parsers
# ---------------------------------------------------------------------------
def parse_thread_page(html: str, *, tid: str = "", page: int = 1) -> dict[str, Any]:
    expected = str(tid or "").strip()
    root = _parse_dom(html)
    posts: list[dict[str, Any]] = []
    forum_id = ""
    thread_id = expected

    for node in root.find_all(cls="l_post"):
        field = _parse_json_attr(node.attr("data-field"))
        if not field or not isinstance(field.get("content"), dict) or not isinstance(field.get("author"), dict):
            continue
        content = field["content"]
        author = field["author"]
        post_tid = str(content.get("thread_id") or "").strip()
        if expected and post_tid and post_tid != expected:
            continue
        if content.get("post_id") is None and not content.get("content"):
            continue
        if not thread_id and post_tid:
            thread_id = post_tid

        raw_c = content.get("content") if isinstance(content.get("content"), str) else ""
        content_text, images = convert_html_to_text(raw_c)
        if not content_text and not images:
            fb = node.find_first(cls="d_post_content")
            if fb is not None:
                p2: list[str] = []
                i2: list[str] = []
                for ch in fb.children:
                    _collect_node_text(ch, p2, i2)
                content_text, images = _clean_plain_text("".join(p2)), i2

        tails = [re.sub(r"\s+", " ", el.get_text()).strip() for el in node.find_all(cls="tail-info")]
        tails = [t for t in tails if t]
        span_texts: list[str] = []
        for wrap in node.find_all(cls="post-tail-wrap"):
            for sp in wrap.find_all(tag="span"):
                st = re.sub(r"\s+", " ", sp.get_text()).strip()
                if st:
                    span_texts.append(st)

        date_src = next((t for t in [*tails, *span_texts] if re.search(r"\d{4}[-/年]\d{1,2}[-/月]\d{1,2}", t)), "")
        dm = re.search(r"\d{4}[-/年]\d{1,2}[-/月]\d{1,2}(?:[日号]?\s*\d{1,2}:\d{2})?", date_src)
        post_time = dm.group(0) if dm else ""
        client_str = next((t for t in tails if t.startswith("来自")), "")
        ip_raw = next((t for t in span_texts if t.startswith("IP属地")), "")
        ip_loc = re.sub(r"^IP属地[:：]?\s*", "", ip_raw).strip()

        uname = str(author.get("user_name") or "").strip()
        nick = str(author.get("user_nickname") or "").strip()
        dname_el = node.find_first(cls="d_name")
        displayed = (nick or uname or (dname_el.get_text().strip() if dname_el else "") or "匿名用户").strip()
        floor_no = _to_int(content.get("post_no")) or (len(posts) + 1)

        post: dict[str, Any] = {
            "postId": str(content.get("post_id") or ""),
            "floor": floor_no,
            "author": displayed or "匿名用户",
            "authorId": str(author.get("user_id") or ""),
            "time": post_time,
            "client": client_str,
            "ipLocation": ip_loc,
            "content": content_text,
            "images": images,
            "commentCount": _to_int(content.get("comment_num")),
        }
        if uname and uname != displayed:
            post["authorUserName"] = uname
        if content.get("is_fold"):
            post["isFold"] = True
        if content.get("forum_id") is not None and not forum_id:
            forum_id = str(content["forum_id"])
        posts.append(post)

    if not posts:
        plain = re.sub(r"\s+", " ", root.get_text()).strip()
        t_el = root.find_first(tag="title")
        ptitle = re.sub(r"\s+", " ", t_el.get_text()).strip() if t_el else ""
        suffix = f"（tid={expected}）" if expected else ""
        for phrase in (
            "抱歉，您访问的贴子被隐藏",
            "该贴已被删除",
            "该帖子已被删除",
            "该主题已被删除",
            "帖子不存在",
            "贴子不存在",
            "您要访问的帖子不存在",
            "此贴已被删除",
        ):
            if phrase in plain or phrase in ptitle:
                raise TiebaError(f"无法读取帖子{suffix}：{phrase}（可能已被删除、隐藏或需要登录）。", "NOT_FOUND")
        if "贴吧404" in ptitle:
            raise TiebaError(f"无法读取帖子{suffix}：贴吧返回 404 页面。", "NOT_FOUND")
        raise TiebaError(f"未在页面中找到楼层内容{suffix}，贴吧页面结构可能已变化或该帖无法公开访问。", "PARSE_ERROR")

    if not forum_id:
        fm = (
            re.search(r'forum_id["\']?\s*[:=]\s*["\']?(\d+)', html, re.IGNORECASE)
            or re.search(r'forum\s*:\s*\{[^}]*\bid["\']?\s*:\s*["\']?(\d+)', html, re.IGNORECASE)
            or re.search(r"/mo/q/postreport\?[^\"']*fid=(\d+)", html, re.IGNORECASE)
        )
        if fm:
            forum_id = fm.group(1)

    t_el = root.find_first(tag="title")
    page_title = re.sub(r"\s+", " ", t_el.get_text()).strip() if t_el else ""
    title_el = root.find_first(cls="core_title_txt")
    title = re.sub(r"\s+", " ", (title_el.attr("title") or title_el.get_text())).strip() if title_el else ""
    if not title:
        title = re.sub(r"【[^【】]*吧】\s*$", "", re.sub(r"_百度贴吧.*$", "", page_title, flags=re.IGNORECASE)).strip()
    if int(page) > 1:
        title = re.sub(r"^回复\s*[:：]\s*", "", title).strip()

    forum_display = ""
    f_el = root.find_first(tag="a", cls="card_title_fname") or root.find_first(cls="card_title_fname")
    if f_el is not None:
        forum_display = (f_el.attr("title").strip() or re.sub(r"\s+", " ", f_el.get_text()).strip())
        forum_display = re.sub(r"^[<‹]\s*返回", "", forum_display).strip()
    if not forum_display:
        fm2 = re.search(r"【([^【】]+吧)】_百度贴吧", page_title)
        if fm2:
            forum_display = fm2.group(1)
        else:
            first_seg = re.split(r"[-_]", page_title)[0].strip()
            if first_seg.endswith("吧"):
                forum_display = first_seg
    if forum_display and not forum_display.endswith("吧"):
        forum_display += "吧"
    forum_name = forum_display[:-1] if forum_display.endswith("吧") else forum_display

    total_replies: int | None = None
    total_pages: int | None = None
    for el in root.find_all(cls="l_reply_num"):
        txt = re.sub(r"\s+", "", el.get_text())
        rm = re.search(r"(\d[\d,]*)回复贴.*?共(\d[\d,]*)页", txt)
        if rm:
            total_replies = _to_int(rm.group(1))
            total_pages = _to_int(rm.group(2))
            break
    if total_pages is None:
        max_pn = 0
        for a in root.find_all(tag="a"):
            href = a.attr("href")
            if expected and f"/p/{expected}" not in href:
                continue
            pm = re.search(r"[?&]pn=(\d+)", href)
            if pm:
                max_pn = max(max_pn, _to_int(pm.group(1)))
        total_pages = max(1, max_pn)
    total_pages = max(1, total_pages)

    return {
        "tid": thread_id,
        "title": title,
        "forumName": forum_name,
        "forumDisplayName": forum_display or (f"{forum_name}吧" if forum_name else ""),
        "forumId": forum_id,
        "totalReplies": total_replies,
        "totalPages": total_pages,
        "posts": posts,
    }


def parse_forum_page(html: str, *, kw: str = "") -> dict[str, Any]:
    cleaned = _MEDIA_UL_RE.sub("", unwrap_pagelets(html))
    root = _parse_dom(cleaned)
    seen: set[str] = set()
    threads: list[dict[str, Any]] = []

    for li in root.find_all(tag="li", cls="j_thread_list"):
        field = _parse_json_attr(li.attr("data-field")) or {}
        link = li.find_first(tag="a", cls="j_th_tit")
        if link is None:
            link = next((a for a in li.find_all(tag="a") if "/p/" in a.attr("href")), None)
        href = link.attr("href") if link is not None else ""
        tid = str(field.get("id") or li.attr("data-tid") or "").strip()
        if not tid:
            tm = re.search(r"/p/(\d+)", href)
            if tm:
                tid = tm.group(1)
        if not tid or tid in seen:
            continue
        title = re.sub(r"\s+", " ", (link.attr("title") or link.get_text())).strip() if link is not None else ""
        if not title:
            continue

        rep_el = li.find_first(cls="threadlist_rep_num")
        replies = _to_int(field["reply_num"]) if field.get("reply_num") is not None else _to_int(rep_el.get_text() if rep_el else "")
        auth_el = li.find_first(cls="frs-author-name")
        author = re.sub(
            r"\s+",
            " ",
            str(field.get("author_nickname") or field.get("author_name") or (auth_el.get_text() if auth_el else "")),
        ).strip()
        dt_el = li.find_first(cls="threadlist_reply_date")
        last_time = re.sub(r"\s+", " ", dt_el.get_text()).strip() if dt_el else ""
        is_top = bool(
            field.get("is_top") in (1, True)
            or li.has_class("thread_top")
            or li.has_class("j_thread_list_top")
            or li.find_first(cls="icon-top") is not None
        )
        is_good = bool(
            field.get("is_good") in (1, True)
            or li.has_class("thread_good")
            or li.find_first(cls="icon-good") is not None
        )

        seen.add(tid)
        item: dict[str, Any] = {
            "tid": tid,
            "title": title,
            "author": author,
            "replies": replies,
            "lastTime": last_time,
            "isTop": is_top,
            "isGood": is_good,
        }
        if field.get("first_post_id") is not None:
            item["firstPostId"] = str(field["first_post_id"])
        threads.append(item)

    t_el = root.find_first(tag="title")
    page_title = re.sub(r"\s+", " ", t_el.get_text()).strip() if t_el else ""
    f_el = root.find_first(tag="a", cls="card_title_fname") or root.find_first(cls="card_title_fname")
    forum_display = re.sub(r"\s+", " ", f_el.get_text()).strip() if f_el else ""
    if not forum_display:
        first_seg = re.split(r"[-_]", page_title)[0].strip()
        if first_seg.endswith("吧"):
            forum_display = first_seg
    if forum_display and not forum_display.endswith("吧"):
        forum_display += "吧"
    forum_name = forum_display[:-1] if forum_display.endswith("吧") else str(kw or "").rstrip("吧")

    full_text = re.sub(r"\s+", " ", root.get_text())
    tm_t = re.search(r"共有主题数\s*([\d,]+)\s*个", full_text)
    tm_p = re.search(r"贴子数\s*([\d,]+)\s*篇", full_text)
    topics = _to_int(tm_t.group(1)) if tm_t else None
    total_posts = _to_int(tm_p.group(1)) if tm_p else None

    if topics is not None:
        total_pages = max(1, (topics + 49) // 50)
    else:
        max_pn = 0
        for a in root.find_all(tag="a"):
            href = a.attr("href")
            if not re.search(r"/f(?:/good)?\?", href):
                continue
            pm = re.search(r"[?&]pn=(\d+)", href)
            if pm:
                max_pn = max(max_pn, _to_int(pm.group(1)))
        total_pages = (max_pn // 50) + 1 if max_pn > 0 else 1

    if not threads:
        label = f"（{kw}）" if kw else ""
        for phrase in ("该吧不存在", "抱歉，该吧不存在", "您访问的贴吧不存在", "贴吧不存在", "尚未建立", "本吧暂无帖子", "还没有帖子"):
            if phrase in full_text:
                raise TiebaError(f"无法读取贴吧{label}：{phrase}。", "NOT_FOUND")
        if topics != 0:
            raise TiebaError(f"未在页面中找到主题列表{label}，贴吧页面结构可能已变化或该吧无法公开访问。", "PARSE_ERROR")

    return {
        "kw": forum_name or str(kw or ""),
        "forumName": forum_name,
        "forumDisplayName": forum_display or (f"{forum_name}吧" if forum_name else ""),
        "topics": topics,
        "totalPosts": total_posts,
        "totalPages": total_pages,
        "threads": threads,
    }


def parse_total_comments(payload: Any) -> dict[str, dict[str, Any]]:
    result: dict[str, dict[str, Any]] = {}
    if not isinstance(payload, dict):
        return result
    if payload.get("errno") is not None and _to_int(payload.get("errno")) != 0:
        detail = f"，{payload.get('errmsg')}" if payload.get("errmsg") else ""
        raise TiebaError(f"读取楼中楼失败：贴吧接口返回错误（errno={payload.get('errno')}{detail}）。", "API_ERROR")
    data_obj = payload.get("data")
    clist = data_obj.get("comment_list") if isinstance(data_obj, dict) else None
    if not isinstance(clist, dict):
        return result
    for pid, info in clist.items():
        if not isinstance(info, dict):
            continue
        raw_items = info.get("comment_info") if isinstance(info.get("comment_info"), list) else []
        items: list[dict[str, Any]] = []
        for it in raw_items:
            if not isinstance(it, dict):
                continue
            txt, _ = convert_html_to_text(str(it.get("content") or ""))
            author = str(it.get("show_nickname") or it.get("username") or "匿名用户").strip() or "匿名用户"
            items.append(
                {
                    "commentId": str(it.get("comment_id") or ""),
                    "author": author,
                    "userId": str(it.get("user_id") or ""),
                    "time": format_unix_time(it.get("now_time")),
                    "content": txt,
                }
            )
        total = _to_int(info.get("comment_num")) if info.get("comment_num") is not None else len(items)
        result[str(pid)] = {"total": max(total, len(items)), "items": items}
    return result


def parse_comment_page(html: str) -> dict[str, Any]:
    root = _parse_dom(html)
    comments: list[dict[str, Any]] = []
    for li in root.find_all(cls="lzl_single_post"):
        field = _parse_json_attr(li.attr("data-field")) or {}
        c_el = li.find_first(cls="lzl_content_main")
        p_txt: list[str] = []
        p_img: list[str] = []
        if c_el is not None:
            for ch in c_el.children:
                _collect_node_text(ch, p_txt, p_img)
        content = _clean_plain_text("".join(p_txt))
        t_el = li.find_first(cls="lzl_time")
        ctime = re.sub(r"\s+", " ", t_el.get_text()).strip() if t_el else ""
        showname = str(field.get("showname") or "").strip()
        uname = str(field.get("user_name") or "").strip()
        cid = str(field.get("spid") or "").strip()
        if not cid:
            a_name = next((a.attr("name").strip() for a in li.find_all(tag="a") if a.attr("name").strip()), "")
            cid = a_name
        item: dict[str, Any] = {
            "commentId": cid,
            "author": showname or uname or "匿名用户",
            "time": ctime,
            "content": content,
        }
        if uname and uname != item["author"]:
            item["userName"] = uname
        comments.append(item)

    total: int | None = None
    total_pages: int | None = None
    for el in root.find_all(cls="lzl_li_pager"):
        field = _parse_json_attr(el.attr("data-field"))
        if field and field.get("total_num") is not None:
            total = _to_int(field.get("total_num"))
            total_pages = max(1, _to_int(field.get("total_page")) or 1)
            break
    return {
        "comments": comments,
        "total": total if total is not None else len(comments),
        "totalPages": total_pages if total_pages is not None else 1,
    }


# ---------------------------------------------------------------------------
# Thread-Safe HTTP Client (CookieJar + Atomic Slot Throttling)
# ---------------------------------------------------------------------------
def _decode_bytes(data: bytes, content_type: str) -> str:
    m = re.search(r'charset\s*=\s*["\']?([^;"\'\s]+)', content_type or "", re.IGNORECASE)
    cs = (m.group(1) if m else "utf-8").lower()
    enc = "gb18030" if cs in ("gbk", "gb2312", "gb_2312", "gb18030") else "utf-8"
    try:
        return data.decode(enc, errors="replace")
    except LookupError:
        return data.decode("utf-8", errors="replace")


def _parse_cookie_string(raw: str) -> dict[str, str]:
    s = re.sub(r"^cookie\s*:\s*", "", str(raw or "").strip(), flags=re.IGNORECASE)
    out: dict[str, str] = {}
    for part in re.split(r";\s*|\r?\n", s):
        if "=" not in part:
            continue
        k, v = part.split("=", 1)
        k = k.strip()
        if k:
            out[k] = v.strip()
    return out


class TiebaClient:
    def __init__(
        self,
        *,
        cookie: str = "",
        request_delay_ms: int = 800,
        timeout_ms: int = 15000,
        user_agent: str = DEFAULT_USER_AGENT,
        fetch_override: Any = None,
    ) -> None:
        self.user_agent = user_agent or DEFAULT_USER_AGENT
        self.request_delay_ms = _clamp_int(request_delay_ms, 800, 0, 10000)
        self.timeout_ms = _clamp_int(timeout_ms, 15000, 3000, 60000)
        self._user_cookies = _parse_cookie_string(cookie)
        self._jar = http.cookiejar.CookieJar()
        self._opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self._jar))
        self._fetch_override = fetch_override

        self._warmup_lock = threading.Lock()
        self._ready = False
        # Fix #3a: Atomic slot reservation prevents concurrent calls from bursting simultaneously
        self._throttle_lock = threading.Lock()
        self._next_allowed_ts = 0.0

        self._apply_user_cookies()

    def _set_cookie(self, name: str, value: str, domain: str = ".baidu.com") -> None:
        c = http.cookiejar.Cookie(
            version=0,
            name=name,
            value=value,
            port=None,
            port_specified=False,
            domain=domain,
            domain_specified=True,
            domain_initial_dot=domain.startswith("."),
            path="/",
            path_specified=True,
            secure=False,
            expires=None,
            discard=True,
            comment=None,
            comment_url=None,
            rest={},
            rfc2109=False,
        )
        self._jar.set_cookie(c)

    def _apply_user_cookies(self) -> None:
        for k, v in self._user_cookies.items():
            self._set_cookie(k, v, domain=".baidu.com")
        self._set_cookie("TIEBA_NEW_PC", "0", domain=".baidu.com")

    def get_cookie_map(self) -> dict[str, str]:
        return {c.name: c.value for c in self._jar}

    def _reserve_throttle_slot(self) -> None:
        if self.request_delay_ms <= 0:
            return
        delay_s = self.request_delay_ms / 1000.0
        with self._throttle_lock:
            now = time.monotonic()
            slot = max(now, self._next_allowed_ts)
            self._next_allowed_ts = slot + delay_s
        wait = slot - time.monotonic()
        if wait > 0:
            time.sleep(wait)

    def ensure_ready(self) -> None:
        if self._ready:
            return
        with self._warmup_lock:
            if self._ready:
                return
            self._apply_user_cookies()
            self._request_with_retry(BAIDU_HOME, skip_throttle=True, headers={"Accept": ACCEPT_HTML})
            self._request_with_retry(TIEBA_HOME, skip_throttle=True, headers={"Accept": ACCEPT_HTML, "Referer": BAIDU_HOME})
            # Fix #3b: Re-apply user-supplied cookies (BDUSS/STOKEN) & TIEBA_NEW_PC=0 AFTER warmup!
            self._apply_user_cookies()
            self._ready = True

    def _request_once(self, url: str, *, headers: dict[str, str] | None = None, skip_throttle: bool = False) -> dict[str, Any]:
        if not skip_throttle:
            self._reserve_throttle_slot()

        req_headers = {
            "User-Agent": self.user_agent,
            "Accept": ACCEPT_HTML,
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.5",
        }
        if headers:
            req_headers.update(headers)

        if self._fetch_override is not None:
            status, final_url, body_text, ctype = self._fetch_override(url, req_headers, self.get_cookie_map())
        else:
            req = urllib.request.Request(url, headers=req_headers, method="GET")
            try:
                with self._opener.open(req, timeout=self.timeout_ms / 1000.0) as resp:
                    status = int(getattr(resp, "status", 200))
                    final_url = str(resp.geturl() or url)
                    ctype = str(resp.headers.get("Content-Type") or "")
                    raw = resp.read()
                    body_text = _decode_bytes(raw, ctype)
            except urllib.error.HTTPError as exc:
                status = int(exc.code)
                final_url = str(getattr(exc, "url", None) or url)
                ctype = str(exc.headers.get("Content-Type") or "") if exc.headers else ""
                raw = exc.read() if hasattr(exc, "read") else b""
                body_text = _decode_bytes(raw, ctype)
            except TimeoutError as exc:
                raise TiebaError(f"请求贴吧超时（{self.timeout_ms} ms）", "TIMEOUT") from exc
            except Exception as exc:
                raise TiebaError(f"请求贴吧失败：{exc}", "NETWORK") from exc

        if self._ready:
            self._set_cookie("TIEBA_NEW_PC", "0", domain=".baidu.com")

        if looks_like_verification(final_url, body_text, ctype):
            raise TiebaError(VERIFICATION_MESSAGE, "VERIFICATION")
        if status == 403:
            raise TiebaError(
                "贴吧拒绝访问（HTTP 403）。可稍后重试，或通过 plugins.config.tieba.cookie / TIEBA_COOKIE 提供有效 Cookie。",
                "FORBIDDEN",
            )
        if status == 429:
            raise TiebaError("贴吧提示请求过于频繁（HTTP 429），请稍后再试。", "RATE_LIMIT")
        if status >= 500:
            raise TiebaError(f"贴吧服务暂时不可用（HTTP {status}），请稍后重试。", "HTTP_5XX")
        if status < 200 or status >= 400:
            raise TiebaError(f"贴吧请求失败（HTTP {status}）：{final_url}", "HTTP_ERROR")
        return {"status": status, "url": final_url, "text": body_text, "content_type": ctype}

    def _request_with_retry(self, url: str, *, headers: dict[str, str] | None = None, skip_throttle: bool = False) -> dict[str, Any]:
        for attempt in range(2):
            try:
                return self._request_once(url, headers=headers, skip_throttle=skip_throttle)
            except TiebaError as exc:
                if exc.code in ("NETWORK", "HTTP_5XX") and attempt == 0:
                    time.sleep(1.0)
                    continue
                raise
        raise TiebaError("请求贴吧失败", "NETWORK")

    def get_html(self, url: str, *, referer: str = "", headers: dict[str, str] | None = None) -> str:
        self.ensure_ready()
        h = dict(headers or {})
        if referer:
            h["Referer"] = referer
        return str(self._request_with_retry(url, headers=h)["text"])

    def get_json(self, url: str, *, referer: str = "", headers: dict[str, str] | None = None) -> Any:
        self.ensure_ready()
        h = {"Accept": ACCEPT_JSON, "X-Requested-With": "XMLHttpRequest", **(headers or {})}
        if referer:
            h["Referer"] = referer
        txt = str(self._request_with_retry(url, headers=h)["text"])
        try:
            return json.loads(txt)
        except Exception as exc:
            raise TiebaError(f"贴吧返回的数据不是有效的 JSON：{txt[:120]}", "PARSE_ERROR") from exc


# ---------------------------------------------------------------------------
# High-Level Runners (Text & Structurally-Valid Truncated JSON)
# ---------------------------------------------------------------------------
def _truncate_text(text: str, max_chars: int, hint: str) -> str:
    if len(text) <= max_chars:
        return text
    suffix = f"\n\n…（输出超过 {max_chars} 字符已截断。{hint}）"
    budget = max(0, max_chars - len(suffix))
    cut = text[:budget]
    lb = cut.rfind("\n")
    if lb > budget * 0.6:
        cut = cut[:lb]
    return cut + suffix


def _dump_valid_json_within_limit(data: dict[str, Any], list_key: str, max_chars: int, hint: str) -> str:
    """Fix #2: Structurally trim list items so `--json` NEVER returns truncated/corrupt JSON."""
    raw = json.dumps(data, ensure_ascii=False, indent=2)
    if len(raw) <= max_chars:
        return raw

    trimmed = dict(data)
    items = list(data.get(list_key) or [])
    warnings = list(data.get("warnings") or [])
    orig_count = len(items)
    trimmed["truncated"] = True
    warnings.append(f"JSON 输出超过 {max_chars} 字符，已按条裁剪保留前部分数据（原 {orig_count} 条）。{hint}")
    trimmed["warnings"] = warnings

    # Binary search largest prefix that fits within max_chars
    lo, hi, best = 0, len(items), ""
    while lo <= hi:
        mid = (lo + hi) // 2
        trimmed[list_key] = items[:mid]
        cand = json.dumps(trimmed, ensure_ascii=False, indent=2)
        if len(cand) <= max_chars:
            best = cand
            lo = mid + 1
        else:
            hi = mid - 1
    if best:
        return best
    trimmed[list_key] = []
    return json.dumps(trimmed, ensure_ascii=False, indent=2)


def run_thread(
    client: TiebaClient,
    *,
    tid_or_url: str,
    page: int | None = None,
    pages: int = 1,
    see_lz: bool | None = None,
    with_comments: bool = True,
    as_json: bool = False,
    max_pages_per_call: int = 5,
    max_output_chars: int = 40000,
) -> str:
    parsed_src = parse_thread_url(tid_or_url)
    tid = parsed_src["tid"]
    if not tid or not tid.isdigit():
        raise TiebaError("请提供有效的帖子 ID（纯数字）或贴吧帖子链接。", "INVALID_INPUT")

    eff_see_lz = see_lz if isinstance(see_lz, bool) else bool(parsed_src["see_lz"] is True)
    start_page = max(1, int(page)) if page is not None else max(1, int(parsed_src["page"] or 1))
    req_pages = max(1, int(pages))
    allowed_pages = min(req_pages, max_pages_per_call)
    warnings: list[str] = []
    if req_pages > max_pages_per_call:
        warnings.append(f"单次最多读取 {max_pages_per_call} 页，已限制为 {max_pages_per_call} 页。")

    first_page: dict[str, Any] | None = None
    fetched_pages: list[int] = []
    all_posts: list[dict[str, Any]] = []
    stop_further = False

    for idx in range(allowed_pages):
        if stop_further:
            break
        pno = start_page + idx
        if first_page is not None and pno > first_page["totalPages"]:
            warnings.append(f"帖子共 {first_page['totalPages']} 页，已读取到最后一页。")
            break

        qs = {"pn": str(pno)}
        if eff_see_lz:
            qs["see_lz"] = "1"
        page_url = f"{TIEBA_BASE}/p/{tid}?{urlencode(qs)}"
        try:
            html = client.get_html(page_url, referer=TIEBA_HOME)
            parsed = parse_thread_page(html, tid=tid, page=pno)
        except TiebaError as exc:
            if idx > 0:
                warnings.append(f"读取第 {pno} 页时中断：{exc}")
                if exc.code == "VERIFICATION":
                    stop_further = True
                break
            raise

        if first_page is None:
            first_page = parsed
            if start_page > parsed["totalPages"]:
                raise TiebaError(
                    f"第 {start_page} 页超出范围：该帖共 {parsed['totalPages']} 页{'（只看楼主）' if eff_see_lz else ''}。",
                    "INVALID_INPUT",
                )

        if with_comments and not stop_further:
            if not parsed["forumId"]:
                warnings.append(f"未能获取第 {pno} 页的 fid，已跳过该页楼中楼。")
            else:
                # Fix #1: Forward eff_see_lz properly (`see_lz=1` when see_lz=True)!
                c_url = (
                    f"{TIEBA_BASE}/p/totalComment?tid={tid}&fid={quote(parsed['forumId'])}"
                    f"&pn={pno}&see_lz={1 if eff_see_lz else 0}&_={int(time.time() * 1000)}"
                )
                try:
                    c_json = client.get_json(c_url, referer=page_url)
                    c_map = parse_total_comments(c_json)
                    for post in parsed["posts"]:
                        info = c_map.get(post["postId"])
                        if info:
                            post["commentsTotal"] = info["total"]
                            post["comments"] = info["items"]
                        elif post.get("commentCount", 0) > 0:
                            post["commentsTotal"] = post["commentCount"]
                            post["comments"] = []
                except TiebaError as exc:
                    warnings.append(f"读取第 {pno} 页楼中楼失败：{exc}")
                    if exc.code == "VERIFICATION":
                        stop_further = True

        fetched_pages.append(pno)
        for post in parsed["posts"]:
            post["page"] = pno
            all_posts.append(post)

    assert first_page is not None
    qs0 = {"pn": str(start_page)}
    if eff_see_lz:
        qs0["see_lz"] = "1"
    data: dict[str, Any] = {
        "tid": tid,
        "title": first_page["title"],
        "forum": first_page["forumName"],
        "forumDisplayName": first_page["forumDisplayName"],
        "forumId": first_page["forumId"],
        "url": f"{TIEBA_BASE}/p/{tid}?{urlencode(qs0)}",
        "seeLz": eff_see_lz,
        "withComments": with_comments,
        "totalReplies": first_page["totalReplies"],
        "totalPages": first_page["totalPages"],
        "requestedPage": start_page,
        "fetchedPages": fetched_pages,
        "posts": all_posts,
        "warnings": warnings,
    }

    hint = "可减少 --pages、加 --no-comments 或分页读取。"
    if as_json:
        return _dump_valid_json_within_limit(data, "posts", max_output_chars, hint)

    fid_part = f"，fid：{data['forumId']}" if data["forumId"] else ""
    lines = [
        f"【帖子】{data['title'] or '（无标题）'}",
        f"贴吧：{data['forumDisplayName'] or '未知贴吧'}（tid：{tid}{fid_part}）",
        f"分页：第 {'、'.join(str(x) for x in fetched_pages)} 页 / 共 {data['totalPages']} 页 | 回复数：{data['totalReplies'] if data['totalReplies'] is not None else '未知'}"
        + (" | 只看楼主" if eff_see_lz else "")
        + (" | 含楼中楼" if with_comments else ""),
        f"链接：{data['url']}",
    ]
    if warnings:
        lines.append("\n⚠️ 提示：\n" + "\n".join(f"- {w}" for w in warnings))
    for post in all_posts:
        lines.append(f"\n────── 第 {post['page']} 页 · {post['floor']}楼 | postId: {post['postId']} ──────")
        meta = [f"作者：{post['author']}" + (f"（ID: {post['authorId']}）" if post.get("authorId") else "")]
        if post.get("time"):
            meta.append(f"时间：{post['time']}")
        if post.get("client"):
            meta.append(post["client"])
        if post.get("ipLocation"):
            meta.append(f"IP属地：{post['ipLocation']}")
        lines.append(" | ".join(meta))
        lines.append(f"内容：{post.get('content') or '（无文字内容）'}")
        if post.get("images"):
            lines.append("图片：\n" + "\n".join(f"- {im}" for im in post["images"]))
        if with_comments and post.get("comments"):
            tot = post.get("commentsTotal") or len(post["comments"])
            more = f"，已显示 {len(post['comments'])} 条（更多用 comments {tid} {post['postId']}）" if tot > len(post["comments"]) else ""
            lines.append(f"楼中楼（共 {tot} 条{more}）：")
            for cm in post["comments"]:
                when = f" {cm['time']}" if cm.get("time") else ""
                lines.append(f"  - {cm['author']}{when}：{cm.get('content') or '（空）'}")
    return _truncate_text("\n".join(lines), max_output_chars, hint)


def run_forum(
    client: TiebaClient,
    *,
    kw_or_url: str,
    page: int | None = None,
    pages: int = 1,
    as_json: bool = False,
    max_pages_per_call: int = 5,
    max_output_chars: int = 40000,
) -> str:
    raw = str(kw_or_url or "").strip()
    url_page: int | None = None
    if re.search(r"tieba\.baidu\.com|^https?://|^/f\?", raw, re.IGNORECASE):
        p = parse_forum_url(raw)
        kw = p["kw"]
        url_page = p["page"]
    else:
        kw = raw
    if not kw:
        raise TiebaError("请提供贴吧名（如 杭州）或贴吧链接。", "INVALID_INPUT")

    # Fix #5b: Try stripping trailing "吧" first (e.g. "孙笑川吧" -> "孙笑川"), falling back to raw kw on NOT_FOUND
    eff_kw = kw[:-1] if (len(kw) > 1 and kw.endswith("吧")) else kw
    start_page = max(1, int(page)) if page is not None else max(1, int(url_page or 1))
    req_pages = max(1, int(pages))
    allowed_pages = min(req_pages, max_pages_per_call)
    warnings: list[str] = []
    if req_pages > max_pages_per_call:
        warnings.append(f"单次最多读取 {max_pages_per_call} 页，已限制为 {max_pages_per_call} 页。")

    first_page: dict[str, Any] | None = None
    fetched_pages: list[int] = []
    all_threads: list[dict[str, Any]] = []
    stop_further = False

    for idx in range(allowed_pages):
        if stop_further:
            break
        pno = start_page + idx
        if first_page is not None and pno > first_page["totalPages"]:
            warnings.append(f"该吧共 {first_page['totalPages']} 页主题，已到最后一页。")
            break

        f_url = f"{TIEBA_BASE}/f?kw={quote(eff_kw)}&ie=utf-8&pn={(pno - 1) * 50}"
        try:
            html = client.get_html(f_url, referer=TIEBA_HOME)
            parsed = parse_forum_page(html, kw=eff_kw)
        except TiebaError as exc:
            if idx == 0 and exc.code == "NOT_FOUND" and eff_kw != kw:
                eff_kw = kw
                f_url = f"{TIEBA_BASE}/f?kw={quote(eff_kw)}&ie=utf-8&pn={(pno - 1) * 50}"
                html = client.get_html(f_url, referer=TIEBA_HOME)
                parsed = parse_forum_page(html, kw=eff_kw)
            elif idx > 0:
                warnings.append(f"读取第 {pno} 页时中断：{exc}")
                if exc.code == "VERIFICATION":
                    stop_further = True
                break
            else:
                raise

        if first_page is None:
            first_page = parsed
            if start_page > parsed["totalPages"]:
                raise TiebaError(f"第 {start_page} 页超出范围：该吧共 {parsed['totalPages']} 页。", "INVALID_INPUT")

        fetched_pages.append(pno)
        for th in parsed["threads"]:
            th["page"] = pno
            all_threads.append(th)

    assert first_page is not None
    data: dict[str, Any] = {
        "kw": first_page["kw"],
        "forum": first_page["forumName"],
        "forumDisplayName": first_page["forumDisplayName"],
        "topics": first_page["topics"],
        "totalPosts": first_page["totalPosts"],
        "totalPages": first_page["totalPages"],
        "url": f"{TIEBA_BASE}/f?kw={quote(eff_kw)}&ie=utf-8&pn={(start_page - 1) * 50}",
        "requestedPage": start_page,
        "fetchedPages": fetched_pages,
        "threads": all_threads,
        "warnings": warnings,
    }

    hint = "可减少 --pages 分页读取。"
    if as_json:
        return _dump_valid_json_within_limit(data, "threads", max_output_chars, hint)

    lines = [
        f"【贴吧】{data['forumDisplayName'] or eff_kw}（kw：{data['kw']}）",
        f"主题总数：{data['topics'] if data['topics'] is not None else '未知'} | 贴子数：{data['totalPosts'] if data['totalPosts'] is not None else '未知'} | 总页数：{data['totalPages']}（每页 50 条）",
        f"已读页码：第 {'、'.join(str(x) for x in fetched_pages)} 页",
        f"链接：{data['url']}",
    ]
    if warnings:
        lines.append("\n⚠️ 提示：\n" + "\n".join(f"- {w}" for w in warnings))
    last_p = None
    for i, th in enumerate(all_threads, 1):
        if th["page"] != last_p:
            lines.append(f"\n── 第 {th['page']} 页 ──")
            last_p = th["page"]
        flags = ("[置顶] " if th.get("isTop") else "") + ("[精品] " if th.get("isGood") else "")
        lines.append(
            f"{i}. {flags}{th['title']} | tid：{th['tid']} | 作者：{th.get('author') or '未知'} | 回复：{th.get('replies', 0)} | 最后回复：{th.get('lastTime') or '-'}"
        )
    return _truncate_text("\n".join(lines), max_output_chars, hint)


def run_comments(
    client: TiebaClient,
    *,
    tid_or_url: str,
    post_id: str,
    page: int = 1,
    pages: int = 1,
    as_json: bool = False,
    max_pages_per_call: int = 5,
    max_output_chars: int = 40000,
) -> str:
    tid = parse_thread_url(tid_or_url)["tid"]
    pid = str(post_id or "").strip()
    if not tid or not tid.isdigit():
        raise TiebaError("请提供有效的帖子 ID（tid，纯数字）。", "INVALID_INPUT")
    if not pid or not pid.isdigit():
        raise TiebaError("请提供有效的楼层 postId（纯数字）。", "INVALID_INPUT")

    start_page = max(1, int(page))
    req_pages = max(1, int(pages))
    allowed_pages = min(req_pages, max_pages_per_call)
    warnings: list[str] = []
    if req_pages > max_pages_per_call:
        warnings.append(f"单次最多读取 {max_pages_per_call} 页，已限制为 {max_pages_per_call} 页。")

    first: dict[str, Any] | None = None
    fetched_pages: list[int] = []
    all_comments: list[dict[str, Any]] = []

    for idx in range(allowed_pages):
        pno = start_page + idx
        if first is not None and pno > first["totalPages"]:
            warnings.append(f"该楼层楼中楼共 {first['totalPages']} 页，已到最后一页。")
            break
        c_url = f"{TIEBA_BASE}/p/comment?tid={tid}&pid={pid}&pn={pno}&see_lz=0"
        try:
            html = client.get_html(
                c_url,
                referer=f"{TIEBA_BASE}/p/{tid}?pn=1",
                headers={"X-Requested-With": "XMLHttpRequest", "Accept": "text/html, */*; q=0.01"},
            )
        except TiebaError as exc:
            if idx > 0:
                warnings.append(f"读取第 {pno} 页楼中楼时中断：{exc}")
                break
            raise
        parsed = parse_comment_page(html)
        if first is None:
            first = parsed
            if start_page > parsed["totalPages"]:
                raise TiebaError(
                    f"第 {start_page} 页超出范围：该楼层楼中楼共 {parsed['totalPages']} 页（共 {parsed['total']} 条）。",
                    "INVALID_INPUT",
                )
        fetched_pages.append(pno)
        for cm in parsed["comments"]:
            cm["page"] = pno
            all_comments.append(cm)
        if pno >= parsed["totalPages"]:
            break

    data: dict[str, Any] = {
        "tid": tid,
        "postId": pid,
        "total": first["total"] if first else len(all_comments),
        "totalPages": first["totalPages"] if first else 1,
        "url": f"{TIEBA_BASE}/p/{tid}?pn=1",
        "requestedPage": start_page,
        "fetchedPages": fetched_pages,
        "comments": all_comments,
        "warnings": warnings,
    }
    hint = "可减少 --pages 逐页读取。"
    if as_json:
        return _dump_valid_json_within_limit(data, "comments", max_output_chars, hint)

    lines = [
        f"【楼中楼】tid：{tid} | 楼层 postId：{pid}",
        f"分页：第 {'、'.join(str(x) for x in fetched_pages)} 页 / 共 {data['totalPages']} 页 | 共 {data['total']} 条 | 本次返回 {len(all_comments)} 条",
        f"链接：{data['url']}",
    ]
    if warnings:
        lines.append("\n⚠️ 提示：\n" + "\n".join(f"- {w}" for w in warnings))
    if not all_comments:
        lines.append("\n（该楼层暂无楼中楼回复）")
    else:
        for i, cm in enumerate(all_comments, 1):
            when = f" | {cm['time']}" if cm.get("time") else ""
            lines.append(f"{i}. {cm['author']}{when}：{cm.get('content') or '（空）'}")
    return _truncate_text("\n".join(lines), max_output_chars, hint)


def _load_cookie_from_config() -> str:
    env_c = (os.environ.get("TIEBA_COOKIE") or "").strip()
    if env_c:
        return env_c
    candidates: list[Path] = []
    cfg_env = (os.environ.get("GRAVBOX_CONFIG") or "").strip()
    if cfg_env:
        candidates.append(Path(cfg_env))
    base_env = (os.environ.get("GRAVBOX_BASE_DIR") or "").strip()
    script_root = Path(__file__).resolve().parent.parent
    for root in (Path(base_env) if base_env else None, Path("."), script_root):
        if root is None:
            continue
        candidates.append(root / "config.json")
        candidates.append(root / "feishu_bot.json")
    seen: set[str] = set()
    for cand in candidates:
        try:
            key = str(cand.resolve())
        except Exception:
            key = str(cand)
        if key in seen:
            continue
        seen.add(key)
        try:
            if cand.is_file():
                cfg = json.loads(cand.read_text(encoding="utf-8"))
                c = (((cfg.get("plugins") or {}).get("config") or {}).get("tieba") or {}).get("cookie")
                if isinstance(c, str) and c.strip():
                    return c.strip()
        except Exception:
            continue
    return ""


# ---------------------------------------------------------------------------
# Authenticated Personal Read-Only Parsers & Runners (Owner-Only in Plugin)
# ---------------------------------------------------------------------------
_AUTH_REQUIRED_MSG = (
    "需要已登录的百度贴吧 Cookie 才能查看个人收藏、关注与消息。"
    "请通过 plugins.config.tieba.cookie 或环境变量 TIEBA_COOKIE 配置有效登录态。"
)


def get_userinfo(client: TiebaClient, *, require_login: bool = False) -> dict[str, Any]:
    """Fetch current Baidu Tieba login identity via `/f/user/json_userinfo`."""
    payload = client.get_json(f"{TIEBA_BASE}/f/user/json_userinfo", referer=TIEBA_HOME)
    data = payload.get("data") if isinstance(payload, dict) else None
    is_login = bool(isinstance(data, dict) and data.get("is_login"))
    if require_login and not is_login:
        raise TiebaError(_AUTH_REQUIRED_MSG, "AUTH_REQUIRED")
    if not isinstance(data, dict):
        data = {}
    return {
        "isLogin": is_login,
        "userName": str(data.get("user_name_weak") or "").strip(),
        "displayName": str(data.get("show_nickname") or data.get("user_name_show") or data.get("user_name_weak") or "").strip(),
        "itiebaId": str(data.get("user_itieba_id") or "").strip(),
        "portrait": str(data.get("user_portrait") or "").strip(),
    }


def parse_mylike_page(html: str) -> dict[str, Any]:
    """Parse `/f/like/mylike?pn=<page>` table of followed Tieba forums."""
    root = _parse_dom(unwrap_pagelets(html))
    forums: list[dict[str, Any]] = []
    seen: set[str] = set()
    for tr in root.find_all(tag="tr"):
        tds = tr.find_all(tag="td")
        if len(tds) < 3:
            continue
        link = tds[0].find_first(tag="a")
        if link is None:
            continue
        href = link.attr("href")
        if "/f?" not in href and "kw=" not in href:
            continue
        name = re.sub(r"\s+", " ", (link.attr("title") or link.get_text())).strip()
        if not name:
            continue
        norm_name = name[:-1] if (len(name) > 1 and name.endswith("吧")) else name
        if norm_name in seen:
            continue
        seen.add(norm_name)

        exp_el = tds[1].find_first(cls="cur_exp") or tds[1]
        exp_val = _to_int(exp_el.get_text())
        lv_el = tds[2].find_first(cls="like_badge_lv")
        title_el = tds[2].find_first(cls="like_badge_title")
        level = _to_int(lv_el.get_text()) if lv_el else 0
        badge_title = re.sub(r"\s+", " ", title_el.get_text()).strip() if title_el else ""
        forums.append(
            {
                "forum": norm_name,
                "forumDisplayName": f"{norm_name}吧",
                "level": level,
                "exp": exp_val,
                "badgeTitle": badge_title,
                "url": f"{TIEBA_BASE}/f?kw={quote(norm_name)}&ie=utf-8",
            }
        )

    max_pn = 1
    for a in root.find_all(tag="a"):
        href = a.attr("href")
        if "/f/like/mylike" not in href:
            continue
        pm = re.search(r"[?&]pn=(\d+)", href)
        if pm:
            max_pn = max(max_pn, _to_int(pm.group(1)))

    return {"forums": forums, "totalPages": max(1, max_pn)}


def parse_storethread_page(html: str) -> dict[str, Any]:
    """Parse `/i/i/storethread?pn=<page>` list of bookmarked Tieba threads."""
    root = _parse_dom(unwrap_pagelets(html))
    items: list[dict[str, Any]] = []
    seen: set[str] = set()
    for li in root.find_all(tag="li", cls="feed_item"):
        t_link = li.find_first(tag="a", cls="itb_thread")
        if t_link is None:
            t_link = next((a for a in li.find_all(tag="a") if "/p/" in a.attr("href")), None)
        if t_link is None:
            continue
        href = t_link.attr("href")
        tm = re.search(r"/p/(\d+)", href)
        tid = tm.group(1) if tm else ""
        if not tid or tid in seen:
            continue
        seen.add(tid)

        title = re.sub(r"\s+", " ", (t_link.attr("title") or t_link.get_text())).strip()
        user_el = li.find_first(tag="a", cls="itb_user")
        author = re.sub(r"\s+", " ", user_el.get_text()).strip() if user_el else ""
        col3 = li.find_first(cls="favth_col3")
        col3_txt = re.sub(r"\s+", " ", col3.get_text()).strip() if col3 else ""
        has_new = li.find_first(cls="j_favth_item_new") is not None
        kw_el = li.find_first(tag="a", cls="itb_kw")
        forum_name = re.sub(r"\s+", " ", kw_el.get_text()).strip() if kw_el else ""
        items.append(
            {
                "tid": tid,
                "title": title or f"帖子 {tid}",
                "author": author,
                "forum": forum_name,
                "status": col3_txt,
                "hasNewReply": has_new,
                "url": f"{TIEBA_BASE}/p/{tid}",
            }
        )

    max_pn = 1
    for a in root.find_all(tag="a"):
        href = a.attr("href")
        if "/i/i/storethread" not in href:
            continue
        pm = re.search(r"[?&]pn=(\d+)", href)
        if pm:
            max_pn = max(max_pn, _to_int(pm.group(1)))

    return {"threads": items, "totalPages": max(1, max_pn)}


def parse_replyme_page(html: str) -> dict[str, Any]:
    """Parse `/i/i/replyme?pn=<page>` list of replies to current user."""
    root = _parse_dom(unwrap_pagelets(html))
    replies: list[dict[str, Any]] = []
    for li in root.find_all(tag="li", cls="feed_item"):
        u_wrap = li.find_first(cls="replyme_user")
        c_wrap = li.find_first(cls="replyme_content")
        if u_wrap is None and c_wrap is None:
            continue
        author_raw = re.sub(r"\s+", " ", u_wrap.get_text()).strip() if u_wrap else ""
        author = re.sub(r"[:：]\s*$", "", author_raw).strip() or "匿名用户"
        content = re.sub(r"\s+", " ", c_wrap.get_text()).strip() if c_wrap else ""

        t_link = li.find_first(tag="a", cls="itb_thread")
        u_link = u_wrap.find_first(tag="a") if u_wrap else None
        c_link = c_wrap.find_first(tag="a") if c_wrap else None
        href = (t_link.attr("href") if t_link else "") or (c_link.attr("href") if c_link else "") or (u_link.attr("href") if u_link else "")
        tm = re.search(r"/p/(\d+)", href)
        tid = tm.group(1) if tm else ""
        pm_id = re.search(r"[?&]pid=(\d+)", href)
        pid = pm_id.group(1) if pm_id else ""

        thread_title = re.sub(r"\s+", " ", (t_link.attr("title") or t_link.get_text())).strip() if t_link else ""
        kw_el = li.find_first(tag="a", cls="itb_kw")
        forum_name = re.sub(r"\s+", " ", kw_el.get_text()).strip() if kw_el else ""
        time_el = li.find_first(cls="replyme_time")
        rtime = re.sub(r"\s+", " ", time_el.get_text()).strip() if time_el else ""
        if not rtime:
            li_txt = re.sub(r"\s+", " ", li.get_text())
            dm = re.search(r"(?:\d{4}-\d{1,2}-\d{1,2}(?:\s+\d{1,2}:\d{2})?|\d{1,2}-\d{1,2}\s+\d{1,2}:\d{2}|\d{1,2}:\d{2})", li_txt)
            if dm:
                rtime = dm.group(0)
        replies.append(
            {
                "author": author,
                "content": content,
                "tid": tid,
                "postId": pid,
                "threadTitle": thread_title,
                "forum": forum_name,
                "time": rtime,
                "url": f"{TIEBA_BASE}/p/{tid}" if tid else "",
            }
        )

    max_pn = 1
    for a in root.find_all(tag="a"):
        href = a.attr("href")
        if "/i/i/replyme" not in href:
            continue
        pm = re.search(r"[?&]pn=(\d+)", href)
        if pm:
            max_pn = max(max_pn, _to_int(pm.group(1)))

    return {"replies": replies, "totalPages": max(1, max_pn)}


def parse_myposts_json(payload: Any) -> dict[str, Any]:
    """Parse `/home/get/getthread` JSON response for user's authored posts/threads."""
    if not isinstance(payload, dict):
        raise TiebaError("贴吧个人发帖接口返回格式异常。", "PARSE_ERROR")
    if payload.get("no") not in (None, 0, "0"):
        raise TiebaError(f"读取个人发帖失败（no={payload.get('no')}，{payload.get('error') or ''}）。", "API_ERROR")
    data = payload.get("data") if isinstance(payload.get("data"), dict) else {}
    raw_list = data.get("thread_list") if isinstance(data.get("thread_list"), list) else []
    posts: list[dict[str, Any]] = []
    for it in raw_list:
        if not isinstance(it, dict):
            continue
        tid = str(it.get("thread_id") or "").strip()
        pid = str(it.get("post_id") or "").strip()
        title = _clean_plain_text(decode_entities_safe(str(it.get("title") or "")))
        raw_c = str(it.get("content") or it.get("abstract") or "")
        content_txt, _ = convert_html_to_text(raw_c) if "<" in raw_c else (_clean_plain_text(decode_entities_safe(raw_c)), [])
        ctime = it.get("create_time")
        ctime_str = format_unix_time(ctime) if str(ctime or "").isdigit() else str(ctime or "").strip()
        posts.append(
            {
                "tid": tid,
                "postId": pid,
                "forum": str(it.get("forum_name") or "").strip(),
                "title": title,
                "content": content_txt,
                "isThread": bool(it.get("is_thread") in (1, True, "1")),
                "time": ctime_str,
                "url": f"{TIEBA_BASE}/p/{tid}" if tid else "",
            }
        )
    return {"posts": posts, "hasMore": bool(data.get("has_more"))}


def run_me(client: TiebaClient, *, as_json: bool = False) -> str:
    """Inspect current Baidu Tieba login identity and followed-forum count."""
    u = get_userinfo(client, require_login=True)
    mylike_count = 0
    try:
        ml_html = client.get_html(f"{TIEBA_BASE}/f/like/mylike?pn=1", referer=TIEBA_HOME)
        ml = parse_mylike_page(ml_html)
        mylike_count = len(ml["forums"])
        mylike_pages = ml["totalPages"]
    except Exception:
        mylike_pages = 1
    data = {
        **u,
        "mylikePage1Count": mylike_count,
        "mylikeTotalPages": mylike_pages,
    }
    if as_json:
        return json.dumps(data, ensure_ascii=False, indent=2)
    page_hint = f"（共 {mylike_pages} 页）" if mylike_pages > 1 else ""
    return "\n".join(
        [
            "【贴吧当前登录态】✅ 已登录",
            f"- 昵称：{u['displayName'] or u['userName'] or '（未知）'}",
            f"- 账号名：{u['userName'] or '（未返回）'}",
            f"- 关注贴吧：第 1 页 {mylike_count} 个{page_hint}（用 `/tieba mylike` 查看完整列表）",
            "- 可用个人只读命令：`/tieba store`（收藏贴）· `/tieba mylike`（关注的吧）· `/tieba myposts`（我的发帖）· `/tieba replyme`（回复我的）",
        ]
    )


def run_mylike(
    client: TiebaClient,
    *,
    page: int = 1,
    pages: int = 1,
    as_json: bool = False,
    max_pages_per_call: int = 5,
    max_output_chars: int = 40000,
) -> tuple[str, list[str]]:
    """Fetch user's followed forums; returns `(formatted_output, list_of_forum_names)`."""
    get_userinfo(client, require_login=True)
    start_page = max(1, int(page))
    allowed = min(max(1, int(pages)), max_pages_per_call)
    warnings: list[str] = []
    if int(pages) > max_pages_per_call:
        warnings.append(f"单次最多读取 {max_pages_per_call} 页，已限制为 {max_pages_per_call} 页。")

    all_forums: list[dict[str, Any]] = []
    fetched: list[int] = []
    total_pages = 1
    for idx in range(allowed):
        pno = start_page + idx
        if idx > 0 and pno > total_pages:
            break
        html = client.get_html(f"{TIEBA_BASE}/f/like/mylike?pn={pno}", referer=TIEBA_HOME)
        parsed = parse_mylike_page(html)
        if idx == 0:
            total_pages = parsed["totalPages"]
        fetched.append(pno)
        all_forums.extend(parsed["forums"])
        if not parsed["forums"] or pno >= total_pages:
            break

    names = [f["forum"] for f in all_forums]
    data: dict[str, Any] = {
        "requestedPage": start_page,
        "fetchedPages": fetched,
        "totalPages": total_pages,
        "forums": all_forums,
        "warnings": warnings,
    }
    hint = "可分页读取（如 page=2）。"
    if as_json:
        return _dump_valid_json_within_limit(data, "forums", max_output_chars, hint), names

    lines = [
        f"【我关注的贴吧】第 {'、'.join(str(x) for x in fetched)} 页 / 共 {total_pages} 页 | 本次返回 {len(all_forums)} 个",
    ]
    if warnings:
        lines.append("⚠️ " + "；".join(warnings))
    if not all_forums:
        lines.append("（当前页暂无关注的贴吧）")
    else:
        for i, f in enumerate(all_forums, 1):
            badge = f" · {f['badgeTitle']}" if f.get("badgeTitle") else ""
            lines.append(f"{i}. {f['forumDisplayName']} | Lv.{f['level']}{badge} | 经验 {f['exp']}")
    return _truncate_text("\n".join(lines), max_output_chars, hint), names


def run_store(
    client: TiebaClient,
    *,
    page: int = 1,
    pages: int = 1,
    as_json: bool = False,
    max_pages_per_call: int = 5,
    max_output_chars: int = 40000,
) -> str:
    """Fetch user's bookmarked/stored Tieba threads (`/i/i/storethread`)."""
    get_userinfo(client, require_login=True)
    start_page = max(1, int(page))
    allowed = min(max(1, int(pages)), max_pages_per_call)
    warnings: list[str] = []
    if int(pages) > max_pages_per_call:
        warnings.append(f"单次最多读取 {max_pages_per_call} 页，已限制为 {max_pages_per_call} 页。")

    all_items: list[dict[str, Any]] = []
    fetched: list[int] = []
    total_pages = 1
    for idx in range(allowed):
        pno = start_page + idx
        if idx > 0 and pno > total_pages:
            break
        html = client.get_html(f"{TIEBA_BASE}/i/i/storethread?pn={pno}", referer=TIEBA_HOME)
        parsed = parse_storethread_page(html)
        if idx == 0:
            total_pages = parsed["totalPages"]
        fetched.append(pno)
        all_items.extend(parsed["threads"])
        if not parsed["threads"] or pno >= total_pages:
            break

    data: dict[str, Any] = {
        "requestedPage": start_page,
        "fetchedPages": fetched,
        "totalPages": total_pages,
        "threads": all_items,
        "warnings": warnings,
    }
    hint = "可分页读取（如 page=2）。"
    if as_json:
        return _dump_valid_json_within_limit(data, "threads", max_output_chars, hint)

    lines = [
        f"【我的贴吧收藏】第 {'、'.join(str(x) for x in fetched)} 页 / 共 {total_pages} 页 | 本次返回 {len(all_items)} 贴",
    ]
    if warnings:
        lines.append("⚠️ " + "；".join(warnings))
    if not all_items:
        lines.append("（当前页暂无收藏贴）")
    else:
        for i, it in enumerate(all_items, 1):
            new_tag = "[有新回复] " if it.get("hasNewReply") else ""
            auth_part = f" | 作者：{it['author']}" if it.get("author") else ""
            st_part = f" | {it['status']}" if it.get("status") else ""
            lines.append(f"{i}. {new_tag}{it['title']} | tid：{it['tid']}{auth_part}{st_part}")
    return _truncate_text("\n".join(lines), max_output_chars, hint)


def run_myposts(
    client: TiebaClient,
    *,
    page: int = 1,
    pages: int = 1,
    as_json: bool = False,
    max_pages_per_call: int = 5,
    max_output_chars: int = 40000,
) -> str:
    """Fetch user's authored Tieba threads/posts (`/home/get/getthread`)."""
    u = get_userinfo(client, require_login=True)
    uname = u["userName"]
    if not uname:
        raise TiebaError("未能获取当前登录用户名，无法查询个人发帖。", "API_ERROR")
    start_page = max(1, int(page))
    allowed = min(max(1, int(pages)), max_pages_per_call)
    warnings: list[str] = []
    if int(pages) > max_pages_per_call:
        warnings.append(f"单次最多读取 {max_pages_per_call} 页，已限制为 {max_pages_per_call} 页。")

    all_posts: list[dict[str, Any]] = []
    fetched: list[int] = []
    has_more = False
    for idx in range(allowed):
        pno = start_page + idx
        url = f"{TIEBA_BASE}/home/get/getthread?un={quote(uname)}&pn={pno}&ie=utf-8"
        payload = client.get_json(url, referer=TIEBA_HOME)
        parsed = parse_myposts_json(payload)
        fetched.append(pno)
        all_posts.extend(parsed["posts"])
        has_more = parsed["hasMore"]
        if not parsed["posts"] or not has_more:
            break

    data: dict[str, Any] = {
        "requestedPage": start_page,
        "fetchedPages": fetched,
        "hasMore": has_more,
        "posts": all_posts,
        "warnings": warnings,
    }
    hint = "可分页读取（如 page=2）。"
    if as_json:
        return _dump_valid_json_within_limit(data, "posts", max_output_chars, hint)

    more_txt = "（还有更多）" if has_more else "（已到底）"
    lines = [
        f"【我的贴吧发帖】第 {'、'.join(str(x) for x in fetched)} 页 | 本次返回 {len(all_posts)} 条{more_txt}",
    ]
    if warnings:
        lines.append("⚠️ " + "；".join(warnings))
    if not all_posts:
        lines.append("（暂无发帖记录）")
    else:
        for i, p in enumerate(all_posts, 1):
            kind = "[主题]" if p.get("isThread") else "[回复]"
            fname = f"[{p['forum']}吧] " if p.get("forum") else ""
            when = f" | {p['time']}" if p.get("time") else ""
            snippet = (p.get("content") or "")[:90]
            body = f" — {snippet}" if snippet and snippet != p.get("title") else ""
            lines.append(f"{i}. {kind} {fname}{p['title'] or '（无标题）'} | tid：{p['tid']}{when}{body}")
    return _truncate_text("\n".join(lines), max_output_chars, hint)


def run_replyme(
    client: TiebaClient,
    *,
    page: int = 1,
    pages: int = 1,
    as_json: bool = False,
    max_pages_per_call: int = 5,
    max_output_chars: int = 40000,
) -> str:
    """Fetch replies to the current logged-in user (`/i/i/replyme`)."""
    get_userinfo(client, require_login=True)
    start_page = max(1, int(page))
    allowed = min(max(1, int(pages)), max_pages_per_call)
    warnings: list[str] = []
    if int(pages) > max_pages_per_call:
        warnings.append(f"单次最多读取 {max_pages_per_call} 页，已限制为 {max_pages_per_call} 页。")

    all_replies: list[dict[str, Any]] = []
    fetched: list[int] = []
    total_pages = 1
    for idx in range(allowed):
        pno = start_page + idx
        if idx > 0 and pno > total_pages:
            break
        html = client.get_html(f"{TIEBA_BASE}/i/i/replyme?pn={pno}", referer=TIEBA_HOME)
        parsed = parse_replyme_page(html)
        if idx == 0:
            total_pages = parsed["totalPages"]
        fetched.append(pno)
        all_replies.extend(parsed["replies"])
        if not parsed["replies"] or pno >= total_pages:
            break

    data: dict[str, Any] = {
        "requestedPage": start_page,
        "fetchedPages": fetched,
        "totalPages": total_pages,
        "replies": all_replies,
        "warnings": warnings,
    }
    hint = "可分页读取（如 page=2）。"
    if as_json:
        return _dump_valid_json_within_limit(data, "replies", max_output_chars, hint)

    lines = [
        f"【贴吧回复我的】第 {'、'.join(str(x) for x in fetched)} 页 / 共 {total_pages} 页 | 本次返回 {len(all_replies)} 条",
    ]
    if warnings:
        lines.append("⚠️ " + "；".join(warnings))
    if not all_replies:
        lines.append("（暂无回复通知）")
    else:
        for i, r in enumerate(all_replies, 1):
            fname = f"[{r['forum']}吧] " if r.get("forum") else ""
            when = f" {r['time']}" if r.get("time") else ""
            th_part = f"（帖：{r['threadTitle']} · tid：{r['tid']}）" if r.get("tid") else ""
            lines.append(f"{i}. {fname}{r['author']}{when}：{r.get('content') or '（空）'} {th_part}".strip())
    return _truncate_text("\n".join(lines), max_output_chars, hint)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="GravBox Read-Only Baidu Tieba Reader CLI")
    parser.add_argument("--delay-ms", type=int, default=800, help="Min request interval in ms (default 800)")
    parser.add_argument("--timeout-ms", type=int, default=15000, help="HTTP timeout in ms (default 15000)")
    parser.add_argument("--max-chars", type=int, default=40000, help="Max output chars (default 40000)")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_f = sub.add_parser("forum", help="Read forum thread list")
    p_f.add_argument("target", help="Forum name (e.g. 杭州) or forum URL")
    p_f.add_argument("--page", type=int, default=None)
    p_f.add_argument("--pages", type=int, default=1)
    p_f.add_argument("--json", action="store_true", dest="as_json")

    p_t = sub.add_parser("thread", help="Read thread posts and comments")
    p_t.add_argument("target", help="Thread tid or URL")
    p_t.add_argument("--page", type=int, default=None)
    p_t.add_argument("--pages", type=int, default=1)
    p_t.add_argument("--see-lz", action="store_true")
    p_t.add_argument("--no-comments", action="store_true")
    p_t.add_argument("--json", action="store_true", dest="as_json")

    p_c = sub.add_parser("comments", help="Read sub-floor comments (楼中楼)")
    p_c.add_argument("tid", help="Thread tid or URL")
    p_c.add_argument("post_id", help="Floor postId")
    p_c.add_argument("--page", type=int, default=1)
    p_c.add_argument("--pages", type=int, default=1)
    p_c.add_argument("--json", action="store_true", dest="as_json")

    p_me = sub.add_parser("me", help="Check current logged-in Tieba account (requires Cookie)")
    p_me.add_argument("--json", action="store_true", dest="as_json")

    for cname, chelp in (
        ("store", "Read my bookmarked/stored Tieba threads (requires Cookie)"),
        ("mylike", "Read my followed Tieba forums (requires Cookie)"),
        ("myposts", "Read my authored Tieba posts/threads (requires Cookie)"),
        ("replyme", "Read replies to me on Tieba (requires Cookie)"),
    ):
        pc = sub.add_parser(cname, help=chelp)
        pc.add_argument("--page", type=int, default=1)
        pc.add_argument("--pages", type=int, default=1)
        pc.add_argument("--json", action="store_true", dest="as_json")

    args = parser.parse_args(argv)
    client = TiebaClient(
        cookie=_load_cookie_from_config(),
        request_delay_ms=args.delay_ms,
        timeout_ms=args.timeout_ms,
    )
    try:
        if args.cmd == "forum":
            out = run_forum(
                client,
                kw_or_url=args.target,
                page=args.page,
                pages=args.pages,
                as_json=args.as_json,
                max_output_chars=args.max_chars,
            )
        elif args.cmd == "thread":
            out = run_thread(
                client,
                tid_or_url=args.target,
                page=args.page,
                pages=args.pages,
                see_lz=True if args.see_lz else None,
                with_comments=not args.no_comments,
                as_json=args.as_json,
                max_output_chars=args.max_chars,
            )
        elif args.cmd == "comments":
            out = run_comments(
                client,
                tid_or_url=args.tid,
                post_id=args.post_id,
                page=args.page,
                pages=args.pages,
                as_json=args.as_json,
                max_output_chars=args.max_chars,
            )
        elif args.cmd == "me":
            out = run_me(client, as_json=args.as_json)
        elif args.cmd == "store":
            out = run_store(
                client,
                page=args.page,
                pages=args.pages,
                as_json=args.as_json,
                max_output_chars=args.max_chars,
            )
        elif args.cmd == "mylike":
            out, _ = run_mylike(
                client,
                page=args.page,
                pages=args.pages,
                as_json=args.as_json,
                max_output_chars=args.max_chars,
            )
        elif args.cmd == "myposts":
            out = run_myposts(
                client,
                page=args.page,
                pages=args.pages,
                as_json=args.as_json,
                max_output_chars=args.max_chars,
            )
        else:
            out = run_replyme(
                client,
                page=args.page,
                pages=args.pages,
                as_json=args.as_json,
                max_output_chars=args.max_chars,
            )
        print(out)
        return 0
    except TiebaError as exc:
        print(f"⚠️ [{exc.code}] {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
