"""Per-backend model catalog discovery (with 1h cache) and per-session model persistence."""

from __future__ import annotations

import re
import time

from . import backends, state


def _get_configured_models(backend_name: str) -> list[tuple[str, str]]:
    """Allow optional custom model catalog overrides in `config.json` -> `backend_models.<name>`."""
    with state.cfg_lock:
        bm = state.cfg.get("backend_models")
    if not isinstance(bm, dict):
        return []
    entries = bm.get(backend_name) or bm.get(backend_name.lower())
    if not isinstance(entries, list):
        return []
    out: list[tuple[str, str]] = []
    for item in entries:
        if isinstance(item, str) and item.strip():
            mid = item.strip()
            out.append((mid, mid))
        elif isinstance(item, (list, tuple)) and len(item) >= 2:
            mid, lbl = str(item[0]).strip(), str(item[1]).strip()
            if mid:
                out.append((mid, lbl or mid))
        elif isinstance(item, dict) and item.get("id"):
            mid = str(item["id"]).strip()
            lbl = str(item.get("label") or mid).strip()
            if mid:
                out.append((mid, lbl))
    return out


def get_available_models(
    force_refresh: bool = False,
    backend_name: str | None = None,
) -> list[tuple[str, str]]:
    """
    Fetch live model list for the specified (or default) backend (cached 1h per backend),
    falling back to `config.json` `backend_models`, then `backend.default_models`, then
    `DEFAULT_MODEL_CATALOG`.
    """
    backend = backends.get_backend(backend_name)
    bkey = backend.name
    now = time.time()

    with state.models_lock:
        cached_entry = state.models_cache.get(bkey)
        if not force_refresh and cached_entry:
            ts, cached = cached_entry
            if cached and (now - ts) < state.MODEL_CATALOG_TTL_SECS:
                return list(cached)

    parsed: list[tuple[str, str]] = []
    try:
        parsed = backend.list_models()
    except Exception as exc:
        state.log.debug("get_available_models (%s) fallback: %s", bkey, exc)

    if not parsed:
        parsed = _get_configured_models(bkey)
    if not parsed and backend.default_models:
        parsed = list(backend.default_models)
    result = parsed or list(state.DEFAULT_MODEL_CATALOG)

    with state.models_lock:
        state.models_cache[bkey] = (now, result)
    return list(result)


def resolve_model_choice(query: str, catalog: list[tuple[str, str]]) -> tuple[str | None, str | None, str]:
    """Resolve a user model query (number, exact ID, fuzzy keyword, or default)."""
    q = (query or "").strip()
    if not q:
        return None, None, "缺少模型参数。"
    low = q.lower()
    if low in ("default", "reset", "默认", "clear", "auto"):
        return "", "系统默认", ""

    if q.isdigit():
        idx = int(q)
        if 1 <= idx <= len(catalog):
            mid, label = catalog[idx - 1]
            return mid, label, ""
        return None, None, f"编号超出范围（请输入 `1~{len(catalog)}` 或模型 ID）。"

    for mid, label in catalog:
        if mid.lower() == low:
            return mid, label, ""

    norm_q = re.sub(r"[\s_()\-]+", "", low)
    matches = [
        (mid, label)
        for mid, label in catalog
        if low in mid.lower()
        or low in label.lower()
        or (
            norm_q
            and (
                norm_q in re.sub(r"[\s_()\-]+", "", mid.lower())
                or norm_q in re.sub(r"[\s_()\-]+", "", label.lower())
            )
        )
    ]
    if len(matches) == 1:
        return matches[0][0], matches[0][1], ""
    if len(matches) > 1:
        opts = "\n".join(f"- `{m}`（{lbl}）" for m, lbl in matches[:8])
        return None, None, f"匹配到多个模型，请用编号或更完整名称指定：\n{opts}"
    return None, None, f"未找到模型 `{q}`，发送 `/model` 查看完整列表与编号。"


def get_session_model(ctx: state.RequestContext) -> str | None:
    """Resolve effective model for this session_key: per-session override > config default > CLI default."""
    with state.acl_lock:
        acl = state.load_acl()
        models_map = acl.get("models") or {}
        override = str(models_map.get(ctx.session_key) or "").strip()
        if not override and ctx.chat_type == "group":
            override = str(models_map.get(f"group:{ctx.chat_id}") or "").strip()
    if override:
        return override
    with state.cfg_lock:
        if ctx.is_owner_p2p or ctx.unsandboxed:
            m = state.cfg.get("model")
        else:
            m = state.cfg.get("guest_model") or state.cfg.get("model")
    return str(m).strip() if m else None


def set_session_model(session_key: str, model_id: str) -> None:
    with state.acl_lock:
        acl = state.load_acl()
        models_map = acl.setdefault("models", {})
        if model_id:
            models_map[session_key] = model_id
        else:
            models_map.pop(session_key, None)
        state.save_acl(acl)
