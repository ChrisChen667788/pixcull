"""Bound gallery and preview reads before any source volume access."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from itertools import count
from threading import Condition, Event
from time import monotonic

from pixcull.studio_resources import budget

_MIB = 1024 * 1024
_LIMITS = (0, 1, 4, 8, 16)
_DEFAULT = (8, "recent", 4)


@dataclass
class _Picture:
    data: bytes
    stamp: object
    large: bool
    created: int
    accessed: int


class ThumbnailPool:
    def __init__(self, timeout=12):
        self.condition = Condition()
        self.entries = {}
        self.hits = 0
        self.settings = {}
        self.epochs = {}
        self.active = set()
        self.waiting = Counter()
        self.ticks = count()
        self.timeout = timeout

    def _trim(self, project, cap):
        def priority(key):
            # Keep both clocks across a policy change.
            item = self.entries[key]
            order = self.settings.get(key[0], _DEFAULT)[1]
            return item.accessed if order == "recent" else item.created

        keys = [key for key in self.entries if key[0] == project]
        size = sum(len(self.entries[k].data) for k in keys)
        if size > cap:
            for key in sorted(keys, key=priority):
                size -= len(self.entries.pop(key).data)
                if size <= cap:
                    break
        # Large previews must not turn the previous count bound into gigabytes.
        total = sum(len(v.data) for v in self.entries.values())
        while len(self.entries) > 128 or total > 128 * _MIB:
            total -= len(self.entries.pop(min(self.entries, key=priority)).data)

    def control(self, project, req):
        action = req["action"]
        with self.condition:
            if action == "thumbPolicy":
                mib, order, parallel = req.get("mib"), req.get("order"), req.get("parallel")
                if (
                    type(mib) is not int
                    or mib not in _LIMITS
                    or order not in ("recent", "oldest")
                    or type(parallel) is not int
                    or parallel not in (1, 2, 4)
                ):
                    raise ValueError("请选择有效的缓存和读取设置")
                if "mode" in req:
                    budget.configure(project, req["mode"])
                self.settings[project] = (mib, order, parallel)
                self._trim(project, mib * _MIB)
            elif action == "thumbClear":
                if req.get("confirm") is not True:
                    raise ValueError("请确认只清空本项目预览缓存")
                self._trim(project, 0)
            elif action not in ("thumbStatus", "thumbCancel"):
                raise ValueError("未知预览操作")
            if action in ("thumbClear", "thumbCancel", "thumbPolicy"):
                previous = self.epochs.pop(project, None)
                if previous is not None:
                    previous.set()
                    budget.wake()
                self.condition.notify_all()
            mib, order, parallel = self.settings.get(project, _DEFAULT)
            cached = [pic for key, pic in self.entries.items() if key[0] == project]
            return {
                "mib": mib,
                "order": order,
                "parallel": parallel,
                "count": len(cached),
                "bytes": sum(len(pic.data) for pic in cached),
                "largeCount": sum(pic.large for pic in cached),
                "largeBytes": sum(len(pic.data) for pic in cached if pic.large),
                "active": sum(k[0] == project for k in self.active),
                "waiting": sum(1 for k in self.waiting if k[0] == project and k not in self.active),
            }

    def _hit(self, entry, stamp):
        cached = self.entries.get(entry)
        if not cached:
            return None
        if cached.stamp != stamp:
            del self.entries[entry]
            return None
        cached.accessed = next(self.ticks)
        self.hits += 1
        return cached.data

    def get(
        self, project, key, load, *, probe=None, large=False, retain=True, timeout=None,
        render_timeout=None,
    ):
        """Serialize one logical view. File probes run inside both limits, including on cache hits."""
        entry = (project, key)
        deadline = monotonic() + (self.timeout if timeout is None else timeout)
        with self.condition:
            stop = self.epochs.setdefault(project, Event())
            mib, _, parallel = self.settings.get(project, _DEFAULT)
            self.waiting[entry] += 1
            try:
                while True:
                    if stop.is_set():
                        raise ValueError("本次预览请求已取消")
                    if retain and probe is None and (data := self._hit(entry, None)) is not None:
                        return data
                    remaining = deadline - monotonic()
                    if remaining <= 0:
                        raise ValueError("预览排队超时，请检查连接后重试")
                    if (
                        entry not in self.active
                        and sum(k[0] == project for k in self.active) < parallel
                    ):
                        self.active.add(entry)
                        break
                    self.condition.wait(remaining)
            finally:
                self.waiting[entry] -= 1
                if not self.waiting[entry]:
                    del self.waiting[entry]

        def check():
            if stop.is_set():
                raise ValueError("本次预览请求已取消")
            if monotonic() >= deadline:
                raise ValueError("预览读取超时，请检查连接后重试")

        try:
            with budget.slot(project, large=large, deadline=deadline, cancelled=stop):
                check()
                stamp = probe() if probe else None
                with self.condition:
                    check()
                    if retain and (data := self._hit(entry, stamp)) is not None:
                        return data
                if render_timeout is not None:
                    # A native decode cannot be preempted here. Do not discard a
                    # completed pair just because the queue consumed its budget.
                    # Neither admission nor the initial source check gets extra time.
                    deadline = monotonic() + render_timeout
                data = load()
                check()
                if probe and stamp != probe():
                    raise ValueError("预览生成期间原片或配方已变化，请重新核对")
            with self.condition:
                check()
                if retain and 0 < len(data) <= mib * _MIB:
                    tick = next(self.ticks)
                    self.entries[entry] = _Picture(data, stamp, large, tick, tick)
                    self._trim(project, mib * _MIB)
                return data
        finally:
            with self.condition:
                self.active.remove(entry)
                self.condition.notify_all()


pool = ThumbnailPool()
