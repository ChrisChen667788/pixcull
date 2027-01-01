"""Demand-driven studio limits. No background polling or host setting changes."""

from __future__ import annotations

import os
import shutil
import sys
import threading
import time
from contextlib import contextmanager
from functools import lru_cache


@lru_cache(maxsize=1)
def _sysctl():
    import ctypes

    return ctypes.CDLL(None).sysctlbyname


def pressure():
    if sys.platform != "darwin":
        return None
    import ctypes

    value = ctypes.c_int()
    size = ctypes.c_size_t(ctypes.sizeof(value))
    try:
        if (
            _sysctl()(
                b"kern.memorystatus_vm_pressure_level",
                ctypes.byref(value),
                ctypes.byref(size),
                None,
                0,
            )
            == 0
        ):
            return value.value
    except (OSError, AttributeError):
        pass
    return None


def disk_low(project):
    try:
        return shutil.disk_usage(project).free < 512 * 1024**2
    except OSError:
        return False


def sample():
    try:
        load = os.getloadavg()[0] / max(1, os.cpu_count() or 1)
    except (AttributeError, OSError):
        load = None
    return load, pressure()


def spare_for_prewarm():
    """Take a single startup reading. No retry thread competes with the first gallery."""
    load, memory = sample()
    return memory not in (2, 4) and load is not None and 0 <= load < 1.2


def rest_ms(reason, elapsed):
    if reason == "load":
        return max(35, min(1000, elapsed // 2))
    if reason in ("memory", "quiet"):
        return max(160, min(2000, elapsed))
    return 0


class SlotCancelledError(ValueError):
    """A waiting caller was released before any decoder slot was granted."""


class SlotTimeoutError(ValueError):
    """A local decode queue exhausted its wait budget."""


class Budget:
    """Share decode capacity across projects. Finish in-flight work on downgrade."""

    def __init__(self, probe=sample, clock=time.monotonic):
        self._probe = probe
        self._clock = clock
        self._condition = threading.Condition()
        self._next = self._hold = float("-inf")
        self._reason = None
        self._large = self._active = 0
        self._quiet = set()
        self._critical_since = None
        self._critical = False

    def configure(self, project, mode):
        with self._condition:
            if mode == "quiet":
                self._quiet.add(project)
            elif mode == "auto":
                self._quiet.discard(project)
            else:
                raise ValueError("请选择自动或低占用模式")
            self._condition.notify_all()

    def status(self, project):
        with self._condition:
            now = self._clock()
            if now >= self._next:
                load, memory = self._probe()
                # Never count a long idle/suspended interval as continuous load.
                if now > self._next + 20 or load is None or load < 3:
                    self._critical_since = None
                if load is not None and load >= 3 and self._critical_since is None:
                    self._critical_since = now
                self._critical = memory == 4 or (
                    self._critical_since is not None and now - self._critical_since >= 15
                )
                self._next = now + 3
                high = memory in (2, 4)
                if high or (load is not None and load >= 1.2):
                    self._reason = "memory" if high else "load"
                    self._hold = now + 15
                elif now >= self._hold and (load is None or load <= 0.85):
                    self._reason = None
            quiet = project in self._quiet
            reason = "quiet" if quiet else self._reason
            lanes = 1 if reason else min(4, max(1, (os.cpu_count() or 2) // 2))
            return {
                "mode": "quiet" if quiet else "auto",
                "reason": reason,
                "limit": lanes,
                "batch": 2 if reason else 12,
            }

    def suspend_analysis(self, project):
        with self._condition:
            self.status(project)
            return self._critical

    def wake(self):
        """Wake cancelled waiters without waiting for a busy decoder to finish."""
        with self._condition:
            self._condition.notify_all()

    @contextmanager
    def slot(self, project, *, large=False, deadline=None, cancelled=None):
        with self._condition:
            while True:
                if cancelled is not None and cancelled.is_set():
                    raise SlotCancelledError("预览排队已取消")
                remaining = None if deadline is None else deadline - self._clock()
                if remaining is not None and remaining <= 0:
                    raise SlotTimeoutError("预览排队超时，请稍后重试")
                if self._active < self.status(project)["limit"] and not (large and self._large):
                    break
                self._condition.wait(remaining)
            self._active += 1
            self._large += large
        try:
            yield
        finally:
            with self._condition:
                self._active -= 1
                self._large -= large
                self._condition.notify_all()


budget = Budget()
