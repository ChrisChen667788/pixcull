"""Short-lived provider budgets shared by Studio authorizations in one process.

Only numeric counters and opaque scope IDs survive revocation. A separate daily
per-model allowance remains authoritative across processes and restarts.
"""

import threading
import time
from copy import deepcopy
from dataclasses import dataclass

from pixcull.studio_models import ModelError, endpoint
from pixcull.studio_proof import token

_clock = time.monotonic
_BOOKS = {}
_LOCK = threading.Lock()
_TTL = 1800
_TASKS = ("pick", "edit", "deliver")


def task(req):
    name = req.get("task", "pick")
    if name not in _TASKS or req.get("origin", "typed") != "typed":
        raise ModelError("个人模型只接受键入的选片、调整或交付指令。")
    return name


def origin(cfg):
    url = endpoint(cfg["endpoint"])
    host = url.hostname.rstrip(".")
    default = 443 if url.scheme == "https" else 80
    port = "" if url.port in (None, default) else f":{url.port}"
    return f"{url.scheme}://{f'[{host}]' if ':' in host else host}{port}"


def _empty():
    return {
        "requests": 0,
        "pending": 0,
        "failed": 0,
        "reportedTokens": 0,
        "reservedTokens": 0,
        "unknown": 0,
        "costs": {},
        "unpriced": 0,
    }


def _wall_ms():
    # Wall time is for comparing provider windows. Expiry uses monotonic time.
    return time.time_ns() // 1_000_000


def _get(root, project, cfg):
    key = token(str(root), project, origin(cfg))
    now = _clock()
    for stale in [k for k, v in _BOOKS.items() if not v["pending"] and v["expires"] <= now]:
        del _BOOKS[stale]
    if key not in _BOOKS:
        # Never evict an active cap to make room for a new authorization.
        if len(_BOOKS) >= 512:
            raise ModelError("同时使用的项目与服务过多，请等待旧会话结束。")
        _BOOKS[key] = {
            **_empty(),
            "expires": now + _TTL,
            "startedMs": None,
            "updatedMs": None,
            "tasks": {},
            "cap": None,
            "reserve": None,
            "money": None,
            "currency": None,
        }
    return _BOOKS[key]


def _public(book, cfg):
    result = deepcopy(book)
    result.pop("expires")
    rule = cfg.get("budget")
    result.update(
        origin=origin(cfg),
        currentCurrency=rule["currency"] if rule else None,
        currentCost=rule["perCall"] if rule else None,
    )
    return result


def summary(session):
    with _LOCK:
        cfg = session["config"]
        return _public(_get(session["root"], session["project"], cfg), cfg)


def limit(session, req):
    """Caps may only tighten until the group has been idle for half an hour."""
    cap, reserve = req.get("limit"), req.get("reserve")
    money, currency = req.get("money"), req.get("currency")
    cfg = session["config"]
    with _LOCK:
        book = _get(session["root"], session["project"], cfg)
        if book["pending"]:
            raise ModelError("共享服务仍有请求在处理中，请结束后再调整。")
        if cap is None and money is None:
            raise ModelError("请指定共享令牌上限或费用上限。")
        if cap is not None or reserve is not None:
            if type(cap) is not int or type(reserve) is not int or not 1 <= reserve <= cap <= 10**8:
                raise ModelError("共享令牌上限和每次预留必须为正整数，预留不能超过上限。")
            if book["unknown"] and book["cap"] is None:
                raise ModelError("本项目有未报告用量，无法追溯共享预留。可在新授权内单独限定。")
            if cap < book["reservedTokens"]:
                raise ModelError("上限低于已占用的共享令牌。")
            if book["cap"] and (cap > book["cap"] or reserve < book["reserve"]):
                raise ModelError("共享预算只允许收紧。")
        if money is not None:
            rule = cfg.get("budget")
            if (
                not rule
                or book["unpriced"]
                or rule["currency"] != currency
                or set(book["costs"]) - {currency}
            ):
                raise ModelError("价格未知或币种不同，无法设置共享费用上限。")
            if type(money) is not int or not 1 <= money <= 10**10:
                raise ModelError("请填写正数费用上限，最多四位小数。")
            if money < book["costs"].get(currency, 0):
                raise ModelError("费用上限低于本项目已预留金额。")
            if book["money"] and money > book["money"]:
                raise ModelError("共享预算只允许收紧。")
        if cap is not None:
            book.update(cap=cap, reserve=reserve)
        if money is not None:
            book.update(money=money, currency=currency)
        book["expires"] = _clock() + _TTL
        return _public(book, cfg)


def _check(book, cfg, count):
    if book["cap"] and book["reservedTokens"] + count * book["reserve"] > book["cap"]:
        raise ModelError("本项目共享令牌预留不足，未发送。可改用本机规则。", code="budget")
    if book["money"]:
        rule = cfg.get("budget")
        if not rule or rule["currency"] != book["currency"]:
            raise ModelError("共享费用已受限。此授权价格未知或币种不同，未发送。", code="budget")
        if book["costs"].get(book["currency"], 0) + rule["perCall"] * count > book["money"]:
            raise ModelError("本项目共享费用预留不足，未发送。可改用本机规则。", code="budget")


def preflight(root, project, cfg, count):
    with _LOCK:
        _check(_get(root, project, cfg), cfg, count)


@dataclass
class Attempt:
    book: dict
    part: dict
    reserve: int
    observed: int | None = None

    def observe(self, total):
        if type(total) is int and 0 <= total <= 2 * 10**9:
            self.observed = total

    def finish(self, failed):
        with _LOCK:
            for row in (self.book, self.part):
                row["pending"] -= 1
                row["failed"] += int(failed)
                if self.observed is None:
                    row["unknown"] += 1
                else:
                    row["reportedTokens"] += self.observed
                    row["reservedTokens"] += max(0, self.observed - self.reserve)
            self.book["updatedMs"] = _wall_ms()
            self.book["expires"] = _clock() + _TTL


def begin(root, project, cfg, category, authorize):
    """Check the shared cap and reserve daily/handle budgets before counting an attempt."""
    with _LOCK:
        book = _get(root, project, cfg)
        _check(book, cfg, 1)
        approved = authorize()
        book["updatedMs"] = _wall_ms()
        if book["startedMs"] is None:
            book["startedMs"] = book["updatedMs"]
        part = book["tasks"].setdefault(category, _empty())
        reserve = book["reserve"] or 0
        rule = cfg.get("budget")
        for row in (book, part):
            row["pending"] += 1
            row["requests"] += 1
            row["reservedTokens"] += reserve
            if rule is None:
                row["unpriced"] += 1
            else:
                costs, cur = row["costs"], rule["currency"]
                costs[cur] = costs.get(cur, 0) + rule["perCall"]
        return Attempt(book, part, reserve), approved
