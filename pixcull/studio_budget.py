"""Optional user-defined daily inference allowance. This is not provider billing."""

import hashlib
import json
import math
import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from time import time as _now

from pixcull.studio_models import ModelError


def parse(data):
    if data is None:
        return None
    if (
        not isinstance(data, dict)
        or data.keys() != {"currency", "daily", "perCall"}
        or data["currency"] not in ("CNY", "USD")
        or any(type(data[k]) is not int or not 1 <= data[k] <= 10**10 for k in ("daily", "perCall"))
        or data["perCall"] > data["daily"]
    ):
        raise ModelError("请填写每日估算上限和每次预留，均需大于零，每次不能超过每日上限")
    return data.copy()


def _slots(cfg, *scope):
    """Keep legacy charges readable while writing one key per HTTP destination."""
    from pixcull.studio_models import endpoint
    from pixcull.studio_usage import origin

    raw = cfg["endpoint"]
    parsed = endpoint(raw)
    base = origin(cfg)
    path = parsed.path.rstrip("/")
    addresses = [base + path, raw]
    default = 443 if parsed.scheme == "https" else 80
    if parsed.port in (None, default):
        addresses.append(f"{base}:{default}{path}")
        if ":" not in parsed.hostname:
            addresses.extend((f"{base}.{path}", f"{base}.:{default}{path}"))
    return [
        hashlib.sha256(json.dumps([address, *scope]).encode()).hexdigest()
        for address in dict.fromkeys(addresses)
    ]


def waits(root, cfg):
    """Local status only. No credentials or provider connections are needed."""
    delays = {"listing": _limit(root, cfg, listing=True, inspect=True)}
    if cfg.get("model"):
        delays["model"] = _limit(root, cfg, inspect=True)
    return {key: seconds for key, seconds in delays.items() if seconds}


def _limit(root, cfg, *, listing=False, delay=0, inspect=False):
    """Persist only a destination digest and time, shared by Studio processes."""
    path = root / "model-limits.sqlite3"
    slots = _slots(cfg, None if listing else cfg["model"])
    try:
        if path.is_symlink():
            raise OSError
        if not delay and not path.exists():
            return
        root.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(path, timeout=2)) as con, con:
            con.execute(
                "CREATE TABLE IF NOT EXISTS cooldown(slot TEXT PRIMARY KEY, until_time REAL NOT NULL)"
            )
            now = _now()
            if delay:
                con.execute("DELETE FROM cooldown WHERE until_time <= ?", (now,))
                con.execute(
                    "INSERT INTO cooldown VALUES(?,?) ON CONFLICT(slot) DO UPDATE SET "
                    "until_time=max(until_time,excluded.until_time)",
                    (slots[0], now + delay),
                )
                return
            until = max(
                (
                    con.execute("SELECT until_time FROM cooldown WHERE slot=?", (slot,)).fetchone()
                    or (0,)
                )[0]
                for slot in slots
            )
            if until > now:
                remaining = math.ceil(until - now)
                if inspect:
                    return remaining
                raise ModelError(
                    f"请求受限，{remaining} 秒后可手动重试。本次未发送请求",
                    code="rate_limited",
                    retry_after=remaining,
                )
    except (OSError, sqlite3.Error, TypeError, OverflowError) as exc:
        raise ModelError("无法核实本机限流记录，请检查目录权限", code="limit_store") from exc


def dispatch(root, cfg, send, *args, listing=False, **kwargs):
    """Inference checks the cooldown before reserving its budget. Lists are unmetered."""
    if listing:
        _limit(root, cfg, listing=True)
    try:
        return send(cfg, *args, **kwargs)
    except ModelError as exc:
        if exc.code in ("rate_limited", "unavailable") and exc.retry_after:
            _limit(root, cfg, listing=listing, delay=exc.retry_after)
        raise


def allowance(root, cfg, *, required=0, reserve=False):
    """Reserve before dispatch, including failed attempts. No prompts, hostnames or keys on disk."""
    if reserve or required:
        _limit(root, cfg)
    rule = cfg.get("budget")
    if rule is None:
        return None
    slots = _slots(cfg, cfg["model"], rule["currency"])
    cost = rule["perCall"]
    try:
        root.mkdir(exist_ok=True, parents=True)
        db = root / "model-budget.sqlite3"
        if db.is_symlink():
            raise OSError
        with closing(sqlite3.connect(db, timeout=2)) as con, con:
            con.execute("BEGIN IMMEDIATE")
            day = datetime.now(UTC).date().isoformat()
            con.execute(
                "CREATE TABLE IF NOT EXISTS allowance(day TEXT,slot TEXT,used INTEGER NOT NULL,PRIMARY KEY(day,slot))"
            )
            charges = [
                (
                    con.execute(
                        "SELECT used FROM allowance WHERE day=? AND slot=?", (day, slot)
                    ).fetchone()
                    or (0,)
                )[0]
                for slot in slots
            ]
            if any(type(charge) is not int or charge < 0 for charge in charges):
                raise ModelError("本机预算记录异常，未发送请求")
            used = sum(charges)
            available = max(0, rule["daily"] - used) // cost
            if available < max(required, int(reserve)):
                raise ModelError(
                    f"今日估算预算不足，剩余可用 {available} 次。已停止发送请求", code="budget"
                )
            if reserve:
                used += cost
                con.execute("DELETE FROM allowance WHERE day<?", (day,))
            # In this same transaction fold any legacy spellings actually found.
            # Subsequent reads using a different spelling must not lose or double them.
            if any(charges[1:]):
                con.executemany(
                    "DELETE FROM allowance WHERE day=? AND slot=?",
                    ((day, slot) for slot in slots[1:]),
                )
            if reserve or any(charges[1:]):
                con.execute("INSERT OR REPLACE INTO allowance VALUES(?,?,?)", (day, slots[0], used))
            return {**rule, "used": used, "available": available - int(reserve), "day": day}
    except (OSError, sqlite3.Error) as exc:
        raise ModelError("无法核实本机预算，未发送请求") from exc


# Counters live only as long as an authorized handle. Provider billing remains
# authoritative. No prompts, request bodies, tokens or photos are logged.
def counters(session):
    rule = session["config"].get("budget")
    return {
        "requests": session.get("calls", 0),
        "reservedTokens": session.get("reservedTokens", 0),
        "reportedTokens": session.get("reportedTokens", 0),
        "unknown": session.get("unreported", 0),
        "currency": rule["currency"] if rule else None,
        "reservedCost": rule["perCall"] * session.get("calls", 0) if rule else None,
        "cap": session.get("tokenCap"),
        "reserve": session.get("tokenReserve"),
    }


def plan(session, limit, reserve):
    if (
        type(limit) is not int
        or type(reserve) is not int
        or not 1 <= reserve <= limit <= 10000000
        or session["busy"]
    ):
        raise ModelError("请输入正整数。单次预留不能超过会话上限。")
    old = session.get("tokenCap")
    if old is None and session.get("unreported", 0):
        raise ModelError("先前请求的令牌用量未知，无法追溯预留。请重新授权后设置上限。")
    if limit < session.get("reservedTokens", 0):
        raise ModelError("上限低于本次授权已占用的令牌，请核对后重试。")
    if old and (limit > old or reserve < session["tokenReserve"]):
        raise ModelError("本次授权只允许收紧预算，请重新授权后调整")
    session.update(tokenCap=limit, tokenReserve=reserve)
    return counters(session)


def reserve_command(session, root):
    reserve = session.get("tokenReserve", 0)
    used = session.get("reservedTokens", 0)
    if reserve and used + reserve > session["tokenCap"]:
        raise ModelError("会话令牌预留不足，未发送。请使用本机规则。")
    allowance(root, session["config"], reserve=True)
    session["reservedTokens"] = used + reserve
    session["calls"] = session.get("calls", 0) + 1
    return reserve


def reported(packet):
    if not isinstance(packet, dict):
        return None
    row = packet.get("usage")
    if not isinstance(row, dict):
        row = packet.get("usageMetadata")
    if not isinstance(row, dict):
        row = packet

    def valid(n):
        return type(n) is int and 0 <= n <= 10**9

    for name in ("total_tokens", "totalTokenCount"):
        if valid(row.get(name)):
            return row[name]
    for a, b in (
        ("input_tokens", "output_tokens"),
        ("prompt_tokens", "completion_tokens"),
        ("prompt_eval_count", "eval_count"),
    ):
        if valid(row.get(a)) and valid(row.get(b)):
            return row[a] + row[b]
    return None
