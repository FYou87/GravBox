"""
GravBox Multi-Bot External Peripheral Trust Authorization & Exclusive Hardware Lease Arbitration.

Implements a fail-closed two-tier peripheral access model:
  - Trusted Bot(s) may control external devices (Android phone, host virtual desktop/browser).
  - All other bots stay internal-only (chat, coding, web research, diary, peer-bot banter).

Also provides cross-process atomic hardware mutual-exclusion leases (`android`, `desktop`)
backed by SQLite `BEGIN IMMEDIATE` on `group_bus._connect()` (`bus_kv` table), with a clean
in-memory thread-lock fallback when `group_bus` is None or disabled.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import sqlite3
import threading
import time
from typing import Any

from . import state

PERIPHERAL_TRUST_NAMESPACE = "peripheral_trust"
POLICY_KEY = "policy"
VALID_DEVICES: tuple[str, ...] = ("android", "desktop")

_ERR_INTERNAL_ONLY = "该 Bot 处于仅内部模式 (internal_only)，禁止操作外部设备"
_ERR_NOT_IN_WHITELIST = "未在可信任外设 Bot 白名单中，仅限内部任务（管理员可用 /life trust add <bot> 授权）"
_ERR_MULTIBOT_DEFAULT = "多 Bot 环境下默认仅内部运行，需管理员授权可信任外设权限"

_mem_lease_lock = threading.RLock()
_mem_leases: dict[str, dict[str, Any]] = {}


def _normalize_handle(raw: Any) -> str:
    s = str(raw or "").strip().lstrip("@").strip().lower()
    return re.sub(r"[^a-z0-9._\-]", "", s)[:32]


def _normalize_device(device: Any) -> str:
    return str(device or "").strip().lower()


def _normalize_access(raw: Any) -> str:
    val = str(raw or "").strip().lower()
    if val in ("internal", "internal_only"):
        return "internal"
    if val == "trusted":
        return "trusted"
    return ""


def _resolve_cfg(cfg: dict[str, Any] | None) -> dict[str, Any]:
    if isinstance(cfg, dict):
        return cfg
    with state.cfg_lock:
        return dict(state.cfg) if isinstance(state.cfg, dict) else {}


def _is_bus_enabled(bus: Any) -> bool:
    if bus is None:
        return False
    fn = getattr(bus, "is_enabled", None)
    if callable(fn):
        try:
            return bool(fn())
        except Exception:
            return False
    return False


def _resolve_bus(
    bus: Any | None,
    *,
    cfg: dict[str, Any] | None = None,
    read_only: bool = False,
) -> Any | None:
    """Resolve explicit or default `group_bus` safely without polluting an unconfigured repo dir."""
    if bus is not None:
        return bus if _is_bus_enabled(bus) else None

    if isinstance(cfg, dict):
        gb_in_cfg = cfg.get("group_bus")
        if isinstance(gb_in_cfg, dict) and gb_in_cfg.get("enabled") is False:
            return None

    try:
        from .group_bus import group_bus as default_bus
    except Exception:
        return None

    if not _is_bus_enabled(default_bus):
        return None

    with state.cfg_lock:
        has_state_cfg = bool(state.cfg)
    has_env_db = bool((os.environ.get("GRAVBOX_GROUP_BUS_DB") or "").strip())
    custom_base = state.BASE_DIR != state.REPO_DIR
    try:
        db_path = default_bus.get_db_path()
        db_exists = db_path.is_file()
    except Exception:
        db_exists = False

    if not (has_state_cfg or has_env_db or custom_base or db_exists):
        return None
    if read_only and not db_exists:
        return None
    return default_bus


def _parse_policy_json(raw: str) -> dict[str, Any]:
    if not raw or not raw.strip():
        return {"enforced": False, "trusted_bots": []}
    try:
        data = json.loads(raw)
    except Exception:
        return {"enforced": False, "trusted_bots": []}
    if not isinstance(data, dict):
        return {"enforced": False, "trusted_bots": []}
    enforced = bool(data.get("enforced", False))
    raw_list = data.get("trusted_bots")
    trusted: list[str] = []
    if isinstance(raw_list, list):
        for item in raw_list:
            h = _normalize_handle(item)
            if h and h not in trusted:
                trusted.append(h)
    return {"enforced": enforced, "trusted_bots": trusted}


def _read_bus_policy(bus: Any | None) -> dict[str, Any]:
    if not _is_bus_enabled(bus):
        return {"enforced": False, "trusted_bots": []}
    get_kv = getattr(bus, "get_kv", None)
    if not callable(get_kv):
        return {"enforced": False, "trusted_bots": []}
    try:
        raw = str(get_kv(PERIPHERAL_TRUST_NAMESPACE, POLICY_KEY, "") or "")
    except Exception:
        return {"enforced": False, "trusted_bots": []}
    return _parse_policy_json(raw)


def _extract_local_trusted_bots(cfg: dict[str, Any]) -> list[str]:
    periph = cfg.get("peripherals")
    if not isinstance(periph, dict):
        return []
    raw_list = periph.get("trusted_bots")
    if isinstance(raw_list, str):
        items = re.split(r"[,;，；\s]+", raw_list)
    elif isinstance(raw_list, (list, tuple, set)):
        items = list(raw_list)
    else:
        return []
    out: list[str] = []
    for item in items:
        h = _normalize_handle(item)
        if h and h not in out:
            out.append(h)
    return out


def get_effective_bot_handle(bus: Any | None = None, cfg: dict[str, Any] | None = None) -> str:
    """Resolve effective bot handle: env GRAVBOX_BOT_HANDLE -> bus.get_bot_handle() -> cfg.group_bus.bot_handle -> cfg.backend -> 'gravbox'."""
    env_h = _normalize_handle(os.environ.get("GRAVBOX_BOT_HANDLE"))
    if env_h:
        return env_h

    if bus is not None:
        fn = getattr(bus, "get_bot_handle", None)
        if callable(fn):
            try:
                bus_h = _normalize_handle(fn())
                if bus_h:
                    return bus_h
            except Exception:
                pass

    eff_cfg = _resolve_cfg(cfg)
    gb = eff_cfg.get("group_bus")
    if isinstance(gb, dict):
        cfg_h = _normalize_handle(gb.get("bot_handle"))
        if cfg_h:
            return cfg_h

    backend_h = _normalize_handle(eff_cfg.get("backend"))
    if backend_h:
        return backend_h

    return "gravbox"


def is_bot_trusted_for_peripherals(
    bot_handle: str | None = None,
    *,
    bus: Any | None = None,
    cfg: dict[str, Any] | None = None,
) -> tuple[bool, str]:
    """
    Determine whether `bot_handle` (or the current bot) is trusted to control external peripherals.

    Fail-closed priority order:
      1) Explicit local deny (`cfg.peripherals.access == "internal"` or env `GRAVBOX_PERIPHERAL_ACCESS == "internal"`)
      2) Shared `group_bus` KV policy (`namespace="peripheral_trust"`, `key="policy"`)
      3) Local `cfg.peripherals.trusted_bots` non-empty whitelist
      4) Explicit local allow (`cfg.peripherals.access == "trusted"` or env `GRAVBOX_PERIPHERAL_ACCESS == "trusted"`)
      5) Auto fallback: multi-bot (`>= 2` bots on bus) allows ONLY if `cfg.android_gateway.enabled is True`;
         single-bot (`<= 1` bot) defaults to allow.
    """
    eff_cfg = _resolve_cfg(cfg)
    handle = _normalize_handle(bot_handle) if bot_handle else get_effective_bot_handle(bus=bus, cfg=eff_cfg)
    if not handle:
        handle = "gravbox"

    periph = eff_cfg.get("peripherals") if isinstance(eff_cfg.get("peripherals"), dict) else {}
    local_access = _normalize_access(periph.get("access"))
    env_access = _normalize_access(os.environ.get("GRAVBOX_PERIPHERAL_ACCESS"))

    # 1) Explicit local deny
    if local_access == "internal" or env_access == "internal":
        return False, _ERR_INTERNAL_ONLY

    # 2) Shared group_bus KV policy
    eff_bus = _resolve_bus(bus, cfg=cfg, read_only=True)
    policy = _read_bus_policy(eff_bus)
    if policy["enforced"] or policy["trusted_bots"]:
        if handle in policy["trusted_bots"]:
            return True, f"已列入共享外设信任白名单 (@{handle})"
        return False, _ERR_NOT_IN_WHITELIST

    # 3) Local cfg.peripherals.trusted_bots non-empty whitelist
    local_trusted = _extract_local_trusted_bots(eff_cfg)
    if local_trusted:
        if handle in local_trusted:
            return True, f"已列入本机外设信任白名单 (@{handle})"
        return False, f"Bot @{handle} 未在本机外设白名单中，仅限内部任务"

    # 4) Explicit local allow
    if local_access == "trusted" or env_access == "trusted":
        return True, "本机已显式授权操控外部设备"

    # 5) Auto fallback (fail-closed in multi-bot environments)
    if _is_bus_enabled(eff_bus):
        list_fn = getattr(eff_bus, "list_all_bots", None)
        all_bots: list[dict[str, Any]] = []
        if callable(list_fn):
            try:
                raw_bots = list_fn()
                if isinstance(raw_bots, list):
                    all_bots = raw_bots
            except Exception:
                all_bots = []
        if len(all_bots) >= 2:
            ag = eff_cfg.get("android_gateway")
            if isinstance(ag, dict) and ag.get("enabled") is True:
                return True, "多 Bot 环境下本机已启用 Android 网关，默认允许操控外部设备"
            return False, _ERR_MULTIBOT_DEFAULT

    return True, "单机单 Bot 默认允许"


def list_trusted_bots(bus: Any | None = None, cfg: dict[str, Any] | None = None) -> dict[str, Any]:
    """Return peripheral trust policy, known bots, and self trust status."""
    eff_cfg = _resolve_cfg(cfg)
    eff_bus = _resolve_bus(bus, cfg=cfg, read_only=True)
    policy = _read_bus_policy(eff_bus)

    enforced = bool(policy["enforced"])
    trusted_bots = list(policy["trusted_bots"])
    if not enforced and not trusted_bots:
        local_trusted = _extract_local_trusted_bots(eff_cfg)
        if local_trusted:
            enforced = True
            trusted_bots = local_trusted

    all_bots: list[dict[str, Any]] = []
    if _is_bus_enabled(eff_bus):
        list_fn = getattr(eff_bus, "list_all_bots", None)
        if callable(list_fn):
            try:
                raw_bots = list_fn()
                if isinstance(raw_bots, list):
                    all_bots = raw_bots
            except Exception:
                all_bots = []

    self_handle = get_effective_bot_handle(bus=bus, cfg=eff_cfg)
    self_trusted, self_reason = is_bot_trusted_for_peripherals(self_handle, bus=bus, cfg=eff_cfg)

    return {
        "enforced": enforced,
        "trusted_bots": trusted_bots,
        "all_bots": all_bots,
        "self_handle": self_handle,
        "self_trusted": bool(self_trusted),
        "self_reason": str(self_reason),
    }


def _mutate_bus_policy(bus: Any, mutator: Any) -> tuple[bool, dict[str, Any], str]:
    """Atomically read-modify-write the shared `peripheral_trust/policy` KV row."""
    connect_fn = getattr(bus, "_connect", None)
    bus_lock = getattr(bus, "_lock", None) or _mem_lease_lock

    if callable(connect_fn):
        with bus_lock:
            for attempt in range(3):
                conn = connect_fn()
                try:
                    conn.execute("BEGIN IMMEDIATE")
                    row = conn.execute(
                        "SELECT value FROM bus_kv WHERE namespace = ? AND key = ?",
                        (PERIPHERAL_TRUST_NAMESPACE, POLICY_KEY),
                    ).fetchone()
                    current = _parse_policy_json(str(row["value"]) if row else "")
                    updated = mutator(current)
                    payload = json.dumps(
                        {
                            "enforced": bool(updated["enforced"]),
                            "trusted_bots": list(updated["trusted_bots"]),
                            "updated_at": time.time(),
                        },
                        ensure_ascii=False,
                    )
                    conn.execute(
                        """
                        INSERT INTO bus_kv(namespace, key, value, updated_at)
                        VALUES (?, ?, ?, ?)
                        ON CONFLICT(namespace, key) DO UPDATE SET
                            value=excluded.value,
                            updated_at=excluded.updated_at
                        """,
                        (PERIPHERAL_TRUST_NAMESPACE, POLICY_KEY, payload, time.time()),
                    )
                    conn.execute("COMMIT")
                    return True, updated, ""
                except sqlite3.OperationalError as exc:
                    try:
                        conn.execute("ROLLBACK")
                    except Exception:
                        pass
                    if "locked" in str(exc).lower() and attempt < 2:
                        time.sleep(0.05 * (attempt + 1))
                        continue
                    return False, {"enforced": False, "trusted_bots": []}, f"写入外设信任策略失败：{exc}"
                except Exception as exc:
                    try:
                        conn.execute("ROLLBACK")
                    except Exception:
                        pass
                    return False, {"enforced": False, "trusted_bots": []}, f"写入外设信任策略失败：{exc}"
                finally:
                    conn.close()

    # Fallback for custom/mock bus exposing get_kv/set_kv without _connect
    set_kv = getattr(bus, "set_kv", None)
    if not callable(set_kv):
        return False, {"enforced": False, "trusted_bots": []}, "群聊协作总线不支持 KV 写入"
    with bus_lock:
        current = _read_bus_policy(bus)
        updated = mutator(current)
        payload = json.dumps(
            {
                "enforced": bool(updated["enforced"]),
                "trusted_bots": list(updated["trusted_bots"]),
                "updated_at": time.time(),
            },
            ensure_ascii=False,
        )
        set_kv(PERIPHERAL_TRUST_NAMESPACE, POLICY_KEY, payload)
        return True, updated, ""


def grant_peripheral_trust(bot_handle: str, *, bus: Any | None = None) -> tuple[bool, str]:
    """Normalize `bot_handle`, add it to the shared `group_bus` peripheral trust whitelist, and enable enforcement."""
    handle = _normalize_handle(bot_handle)
    if not handle:
        return False, "请提供有效的 Bot 标识（bot_handle）"

    eff_bus = _resolve_bus(bus, read_only=False)
    if not _is_bus_enabled(eff_bus):
        return False, "群聊协作总线（group_bus）未启用，无法写入跨 Bot 外设信任策略"

    def _add(cur: dict[str, Any]) -> dict[str, Any]:
        trusted = list(cur["trusted_bots"])
        if handle not in trusted:
            trusted.append(handle)
        return {"enforced": True, "trusted_bots": trusted}

    ok, updated, err = _mutate_bus_policy(eff_bus, _add)
    if not ok:
        return False, err
    names = "、".join(f"@{h}" for h in updated["trusted_bots"])
    return True, f"已授权 @{handle} 操控外部设备（当前可信任白名单：{names}）"


def revoke_peripheral_trust(bot_handle: str, *, bus: Any | None = None) -> tuple[bool, str]:
    """Remove `bot_handle` from the shared `group_bus` peripheral trust whitelist while keeping `enforced=True`."""
    handle = _normalize_handle(bot_handle)
    if not handle:
        return False, "请提供有效的 Bot 标识（bot_handle）"

    eff_bus = _resolve_bus(bus, read_only=False)
    if not _is_bus_enabled(eff_bus):
        return False, "群聊协作总线（group_bus）未启用，无法更新跨 Bot 外设信任策略"

    removed_flag = {"removed": False}

    def _remove(cur: dict[str, Any]) -> dict[str, Any]:
        trusted = [h for h in cur["trusted_bots"] if h != handle]
        removed_flag["removed"] = len(trusted) != len(cur["trusted_bots"])
        return {"enforced": True, "trusted_bots": trusted}

    ok, updated, err = _mutate_bus_policy(eff_bus, _remove)
    if not ok:
        return False, err
    if removed_flag["removed"]:
        rem = "、".join(f"@{h}" for h in updated["trusted_bots"]) if updated["trusted_bots"] else "（空）"
        return True, f"已撤销 @{handle} 的外部设备操控权限，恢复仅内部模式（当前白名单：{rem}）"
    return True, f"@{handle} 已不在外设信任白名单中（严格白名单已保持开启）"


def clear_peripheral_trust_policy(*, bus: Any | None = None) -> None:
    """Clear the shared `group_bus` peripheral trust policy KV entry."""
    eff_bus = _resolve_bus(bus, read_only=False)
    if not _is_bus_enabled(eff_bus):
        return
    del_kv = getattr(eff_bus, "delete_kv", None)
    if callable(del_kv):
        try:
            del_kv(PERIPHERAL_TRUST_NAMESPACE, POLICY_KEY)
        except Exception:
            pass


def _parse_lease_json(raw: str) -> dict[str, Any] | None:
    if not raw or not raw.strip():
        return None
    try:
        data = json.loads(raw)
    except Exception:
        return None
    if not isinstance(data, dict):
        return None
    holder = _normalize_handle(data.get("bot_handle") or data.get("holder"))
    if not holder:
        return None
    try:
        expires_at = float(data.get("expires_at") or 0.0)
    except (TypeError, ValueError):
        return None
    data["bot_handle"] = holder
    data["holder"] = holder
    data["expires_at"] = expires_at
    data["priority"] = str(data.get("priority") or "idle").strip().lower()
    return data


def _arbitrate_lease(
    existing: dict[str, Any] | None,
    *,
    device: str,
    handle: str,
    ttl: float,
    priority: str,
    purpose: str,
    now: float,
) -> tuple[bool, str, dict[str, Any], bool]:
    """
    Pure lease arbitration decision.
    Returns `(ok, msg, lease_dict, should_write)`.
    """
    active = existing
    if active is not None and float(active.get("expires_at") or 0.0) <= now:
        active = None

    clean_purpose = str(purpose or "").strip()[:200]
    new_lease: dict[str, Any] = {
        "device": device,
        "bot_handle": handle,
        "holder": handle,
        "priority": priority,
        "purpose": clean_purpose,
        "acquired_at": now,
        "expires_at": now + ttl,
        "ttl_secs": ttl,
    }

    if active is None:
        return True, f"已获取 {device} 外设租约 (@{handle})", new_lease, True

    cur_holder = _normalize_handle(active.get("bot_handle") or active.get("holder"))
    cur_prio = str(active.get("priority") or "idle").strip().lower()

    if cur_holder == handle:
        if not clean_purpose and active.get("purpose"):
            new_lease["purpose"] = str(active["purpose"])[:200]
        return True, f"已续期 {device} 外设租约 (@{handle})", new_lease, True

    if priority == "owner" and cur_prio == "idle":
        new_lease["preempted_from"] = cur_holder
        return True, f"管理员操作已抢占 @{cur_holder} 的空闲 {device} 外设租约", new_lease, True

    rem = max(1, int(round(float(active["expires_at"]) - now)))
    return (
        False,
        f"{device} 外设正被 @{cur_holder} 占用中（优先级：{cur_prio}，剩余约 {rem}s）",
        dict(active),
        False,
    )


def acquire_peripheral_lease(
    device: str,
    bot_handle: str | None = None,
    *,
    ttl_secs: float = 180.0,
    priority: str = "idle",
    purpose: str = "",
    bus: Any | None = None,
    cfg: dict[str, Any] | None = None,
) -> tuple[bool, str, dict[str, Any]]:
    """
    Atomically acquire an exclusive hardware lease for `device` (`"android"` or `"desktop"`).

    Enforces:
      - Peripheral trust check first (untrusted/internal bots rejected immediately).
      - Expired leases (`expires_at <= now`) auto-cleared.
      - Same bot re-acquiring renews TTL cleanly.
      - `"owner"` priority can preempt another bot's `"idle"` lease; `"idle"` NEVER preempts.
    """
    dev = _normalize_device(device)
    if dev not in VALID_DEVICES:
        return False, f"不支持的外设设备类型：{device}（仅支持 android / desktop）", {}

    eff_cfg = _resolve_cfg(cfg)
    handle = _normalize_handle(bot_handle) if bot_handle else get_effective_bot_handle(bus=bus, cfg=eff_cfg)
    if not handle:
        handle = "gravbox"

    trusted, trust_reason = is_bot_trusted_for_peripherals(handle, bus=bus, cfg=eff_cfg)
    if not trusted:
        return False, trust_reason, {}

    prio = str(priority or "idle").strip().lower()
    if prio not in ("idle", "owner"):
        prio = "idle"
    ttl = max(0.01, min(float(ttl_secs), 86400.0))
    lease_key = f"lease:{dev}"
    now = time.time()

    eff_bus = _resolve_bus(bus, cfg=cfg, read_only=False)
    connect_fn = getattr(eff_bus, "_connect", None) if eff_bus is not None else None

    # Primary path: SQLite BEGIN IMMEDIATE on group_bus._connect()
    if eff_bus is not None and callable(connect_fn):
        bus_lock = getattr(eff_bus, "_lock", None) or _mem_lease_lock
        with bus_lock:
            for attempt in range(3):
                conn = connect_fn()
                try:
                    conn.execute("BEGIN IMMEDIATE")
                    row = conn.execute(
                        "SELECT value FROM bus_kv WHERE namespace = ? AND key = ?",
                        (PERIPHERAL_TRUST_NAMESPACE, lease_key),
                    ).fetchone()
                    existing = _parse_lease_json(str(row["value"]) if row else "")
                    ok, msg, lease_dict, should_write = _arbitrate_lease(
                        existing,
                        device=dev,
                        handle=handle,
                        ttl=ttl,
                        priority=prio,
                        purpose=purpose,
                        now=time.time(),
                    )
                    if should_write:
                        conn.execute(
                            """
                            INSERT INTO bus_kv(namespace, key, value, updated_at)
                            VALUES (?, ?, ?, ?)
                            ON CONFLICT(namespace, key) DO UPDATE SET
                                value=excluded.value,
                                updated_at=excluded.updated_at
                            """,
                            (
                                PERIPHERAL_TRUST_NAMESPACE,
                                lease_key,
                                json.dumps(lease_dict, ensure_ascii=False),
                                time.time(),
                            ),
                        )
                    conn.execute("COMMIT")
                    return ok, msg, lease_dict
                except sqlite3.OperationalError as exc:
                    try:
                        conn.execute("ROLLBACK")
                    except Exception:
                        pass
                    if "locked" in str(exc).lower() and attempt < 2:
                        time.sleep(0.05 * (attempt + 1))
                        continue
                    return False, f"外设租约加锁冲突，请稍后重试：{exc}", {}
                except Exception as exc:
                    try:
                        conn.execute("ROLLBACK")
                    except Exception:
                        pass
                    return False, f"获取外设租约异常：{exc}", {}
                finally:
                    conn.close()

    # Fallback path: in-memory thread lock (when bus is None/disabled or lacks SQLite _connect)
    with _mem_lease_lock:
        existing = _mem_leases.get(dev)
        if existing is not None and float(existing.get("expires_at") or 0.0) <= now:
            _mem_leases.pop(dev, None)
            existing = None
        ok, msg, lease_dict, should_write = _arbitrate_lease(
            existing,
            device=dev,
            handle=handle,
            ttl=ttl,
            priority=prio,
            purpose=purpose,
            now=now,
        )
        if should_write:
            _mem_leases[dev] = dict(lease_dict)
        return ok, msg, lease_dict


def release_peripheral_lease(
    device: str,
    bot_handle: str | None = None,
    *,
    bus: Any | None = None,
) -> bool:
    """Release an active lease on `device` iff holder matches `bot_handle` or `bot_handle is None`."""
    dev = _normalize_device(device)
    if dev not in VALID_DEVICES:
        return False

    target_handle = _normalize_handle(bot_handle) if bot_handle is not None else None
    lease_key = f"lease:{dev}"
    eff_bus = _resolve_bus(bus, read_only=False)
    connect_fn = getattr(eff_bus, "_connect", None) if eff_bus is not None else None

    if eff_bus is not None and callable(connect_fn):
        bus_lock = getattr(eff_bus, "_lock", None) or _mem_lease_lock
        with bus_lock:
            for attempt in range(3):
                conn = connect_fn()
                try:
                    conn.execute("BEGIN IMMEDIATE")
                    row = conn.execute(
                        "SELECT value FROM bus_kv WHERE namespace = ? AND key = ?",
                        (PERIPHERAL_TRUST_NAMESPACE, lease_key),
                    ).fetchone()
                    existing = _parse_lease_json(str(row["value"]) if row else "")
                    if existing is None:
                        if row is not None:
                            conn.execute(
                                "DELETE FROM bus_kv WHERE namespace = ? AND key = ?",
                                (PERIPHERAL_TRUST_NAMESPACE, lease_key),
                            )
                        conn.execute("COMMIT")
                        return False
                    now = time.time()
                    if float(existing.get("expires_at") or 0.0) <= now:
                        conn.execute(
                            "DELETE FROM bus_kv WHERE namespace = ? AND key = ?",
                            (PERIPHERAL_TRUST_NAMESPACE, lease_key),
                        )
                        conn.execute("COMMIT")
                        return False
                    cur_holder = _normalize_handle(existing.get("bot_handle") or existing.get("holder"))
                    if target_handle is not None and cur_holder != target_handle:
                        conn.execute("COMMIT")
                        return False
                    conn.execute(
                        "DELETE FROM bus_kv WHERE namespace = ? AND key = ?",
                        (PERIPHERAL_TRUST_NAMESPACE, lease_key),
                    )
                    conn.execute("COMMIT")
                    return True
                except sqlite3.OperationalError as exc:
                    try:
                        conn.execute("ROLLBACK")
                    except Exception:
                        pass
                    if "locked" in str(exc).lower() and attempt < 2:
                        time.sleep(0.05 * (attempt + 1))
                        continue
                    return False
                except Exception:
                    try:
                        conn.execute("ROLLBACK")
                    except Exception:
                        pass
                    return False
                finally:
                    conn.close()

    with _mem_lease_lock:
        existing = _mem_leases.get(dev)
        if existing is None:
            return False
        if float(existing.get("expires_at") or 0.0) <= time.time():
            _mem_leases.pop(dev, None)
            return False
        cur_holder = _normalize_handle(existing.get("bot_handle") or existing.get("holder"))
        if target_handle is not None and cur_holder != target_handle:
            return False
        _mem_leases.pop(dev, None)
        return True


def get_peripheral_lease(device: str, *, bus: Any | None = None) -> dict[str, Any] | None:
    """Return active unexpired lease dict for `device`, or `None` (auto-clearing expired rows)."""
    dev = _normalize_device(device)
    if dev not in VALID_DEVICES:
        return None

    lease_key = f"lease:{dev}"
    eff_bus = _resolve_bus(bus, read_only=True)
    connect_fn = getattr(eff_bus, "_connect", None) if eff_bus is not None else None

    if eff_bus is not None and callable(connect_fn):
        bus_lock = getattr(eff_bus, "_lock", None) or _mem_lease_lock
        with bus_lock:
            try:
                conn = connect_fn()
                try:
                    row = conn.execute(
                        "SELECT value FROM bus_kv WHERE namespace = ? AND key = ?",
                        (PERIPHERAL_TRUST_NAMESPACE, lease_key),
                    ).fetchone()
                    existing = _parse_lease_json(str(row["value"]) if row else "")
                    if existing is None:
                        return None
                    if float(existing.get("expires_at") or 0.0) <= time.time():
                        try:
                            conn.execute(
                                "DELETE FROM bus_kv WHERE namespace = ? AND key = ?",
                                (PERIPHERAL_TRUST_NAMESPACE, lease_key),
                            )
                        except Exception:
                            pass
                        return None
                    return dict(existing)
                finally:
                    conn.close()
            except Exception:
                return None

    with _mem_lease_lock:
        existing = _mem_leases.get(dev)
        if existing is None:
            return None
        if float(existing.get("expires_at") or 0.0) <= time.time():
            _mem_leases.pop(dev, None)
            return None
        return dict(existing)


def _load_cli_cfg_best_effort() -> dict[str, Any]:
    """Load in-memory `state.cfg`, or safely read configured JSON file in subprocess CLI runs."""
    with state.cfg_lock:
        if isinstance(state.cfg, dict) and state.cfg:
            return dict(state.cfg)

    cand_paths: list[Path] = []
    env_cfg = (os.environ.get("GRAVBOX_CONFIG") or os.environ.get("FEISHU_AGY_CONFIG") or "").strip()
    if env_cfg:
        cand_paths.append(Path(env_cfg))
    env_base = (os.environ.get("GRAVBOX_BASE_DIR") or os.environ.get("FEISHU_AGY_BASE_DIR") or "").strip()
    if env_base:
        cand_paths.append(Path(env_base) / "config.json")

    for path in cand_paths:
        try:
            if path.is_file():
                raw = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    return raw
        except Exception:
            continue
    return {}


def check_cli_peripheral_trust(device: str) -> tuple[bool, str]:
    """
    Lightweight peripheral trust gate for `tools/android_ctl.py` and `tools/desktop_ctl.py`.

    Checks `GRAVBOX_PERIPHERAL_ACCESS` env first (`internal` -> denied), then consults
    `state.cfg` / configured `config.json` and `group_bus` when `GRAVBOX_BOT_HANDLE` or
    bot runtime config is present — never crashing standalone CLI invocations.
    """
    _ = _normalize_device(device)
    env_access = _normalize_access(os.environ.get("GRAVBOX_PERIPHERAL_ACCESS"))
    if env_access == "internal":
        return False, _ERR_INTERNAL_ONLY

    try:
        cfg = _load_cli_cfg_best_effort()
        periph = cfg.get("peripherals") if isinstance(cfg.get("peripherals"), dict) else {}
        if _normalize_access(periph.get("access")) == "internal":
            return False, _ERR_INTERNAL_ONLY

        env_handle = _normalize_handle(os.environ.get("GRAVBOX_BOT_HANDLE"))
        env_bus_db = (os.environ.get("GRAVBOX_GROUP_BUS_DB") or "").strip()
        gb_cfg = cfg.get("group_bus") if isinstance(cfg.get("group_bus"), dict) else {}
        has_local_policy = bool(periph)
        has_bus_cfg = bool(gb_cfg.get("bot_handle") or gb_cfg.get("db_path"))

        if not env_handle and not env_bus_db and not has_local_policy and not has_bus_cfg:
            return True, "命令行独立运行允许"

        # Consult group_bus only if its DB file already exists (never create stray DBs from CLI)
        bus_obj: Any | None = None
        try:
            from .group_bus import group_bus as default_bus

            if default_bus.is_enabled():
                raw_db = str(gb_cfg.get("db_path") or env_bus_db or "").strip()
                db_path = Path(raw_db) if raw_db else default_bus.get_db_path()
                if db_path.is_file():
                    if raw_db and db_path != default_bus.get_db_path():
                        # Query that explicit DB path directly without mutating global state.cfg
                        bus_obj = _ReadOnlyBusView(db_path, handle=env_handle or _normalize_handle(gb_cfg.get("bot_handle")))
                    else:
                        bus_obj = default_bus
        except Exception:
            bus_obj = None

        return is_bot_trusted_for_peripherals(bot_handle=env_handle or None, bus=bus_obj, cfg=cfg)
    except Exception:
        # Never crash standalone CLI invocations due to missing/malformed runtime files
        return True, "命令行独立运行回退允许"


class _ReadOnlyBusView:
    """Minimal read-only SQLite view over an explicit `group_bus.db` path for subprocess CLI checks."""

    def __init__(self, db_path: Path, handle: str = "") -> None:
        self._db_path = db_path
        self._handle = handle

    def is_enabled(self) -> bool:
        return self._db_path.is_file()

    def get_bot_handle(self) -> str:
        return self._handle

    def get_kv(self, namespace: str, key: str, default: str = "") -> str:
        try:
            conn = sqlite3.connect(str(self._db_path), timeout=3.0)
            conn.row_factory = sqlite3.Row
            try:
                row = conn.execute(
                    "SELECT value FROM bus_kv WHERE namespace = ? AND key = ?",
                    (namespace, key),
                ).fetchone()
                return str(row["value"]) if row else default
            finally:
                conn.close()
        except Exception:
            return default

    def list_all_bots(self) -> list[dict[str, Any]]:
        try:
            conn = sqlite3.connect(str(self._db_path), timeout=3.0)
            conn.row_factory = sqlite3.Row
            try:
                rows = conn.execute(
                    "SELECT bot_handle, bot_name, backend, bot_open_id, bot_app_id, last_seen "
                    "FROM bus_bots ORDER BY last_seen DESC"
                ).fetchall()
                return [dict(r) for r in rows]
            finally:
                conn.close()
        except Exception:
            return []
