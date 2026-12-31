"""Repeat a local Studio session in fresh temporary projects. No reports, uploads or training."""

from __future__ import annotations

import argparse
import json
import math
import platform
import resource
import statistics
import sys
import tempfile
import threading
import time
from pathlib import Path
from unittest.mock import patch

from playwright.sync_api import sync_playwright

from pixcull import studio, studio_thumbnails, users
from pixcull.report.serve_app import ReviewServer, _Handler


class Quiet(_Handler):
    def log_message(self, *args):
        pass


def summary(values):
    data = sorted(values)
    n = len(data)
    return (
        {
            "n": n,
            "median": round(statistics.median(data), 2),
            "p95": round(data[math.ceil(0.95 * n) - 1], 2),
        }
        if n
        else {"n": 0}
    )


def milliseconds(start):
    return round((time.perf_counter() - start) * 1000, 2)


def benchmark(folder, repeats, limit, *, compare_priority=False, cache_pairs=False):
    if cache_pairs and (compare_priority or repeats < 2 or repeats % 2):
        raise ValueError("冷暖回放需偶数轮次，请与预取对照分别执行")
    if compare_priority and (repeats < 4 or repeats % 4):
        raise ValueError("优先级对照按四轮一组交错运行")
    original = studio._inventory(studio._walk(folder))
    if not original:
        raise ValueError("没有原片可供回放")
    size = min(limit, len(original))
    records = []
    with sync_playwright() as pw, ReviewServer(("127.0.0.1", 0), Quiet) as server:
        server.daemon_threads = True
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        browser = pw.chromium.launch()
        try:
            for number in range(repeats):
                result = {"run": number + 1}
                if cache_pairs:
                    result["cache"] = "warm" if number % 2 else "cold"
                if compare_priority:
                    result["earlyJpeg"] = (False, True, True, False, True, False, False, True)[
                        number % 8
                    ]
                records.append(result)
                with (
                    tempfile.TemporaryDirectory() as tmp,
                    patch.object(studio_thumbnails, "pool", studio_thumbnails.ThumbnailPool()),
                    patch.object(users, "_app_data_root", lambda tmp=tmp: Path(tmp).resolve()),
                    patch.object(studio, "_base", lambda tmp=tmp: Path(tmp).resolve() / "sessions"),
                ):
                    page = browser.new_page(locale="zh-CN", viewport={"width": 1440, "height": 900})
                    errors = []
                    page.on("pageerror", lambda e, errors=errors: errors.append(type(e).__name__))
                    page.set_default_timeout(40000)
                    try:
                        if compare_priority and result["earlyJpeg"]:
                            page.add_init_script(
                                "localStorage.setItem('pixcull.studio.earlyJpeg', 'on')"
                            )
                        if cache_pairs:
                            # Both runs open a pristine existing project. A different
                            # project can no longer warm this project's thumbnail cache.
                            started = time.perf_counter()
                            uid = studio.create("personal", folder)
                            # Opening the primed catalog is not the cost of importing it.
                            result["import"] = milliseconds(started)
                            if number % 2:
                                for i in range(min(12, len(original))):
                                    studio.image(uid, i, False)
                            result["primed"] = studio.command(
                                {"id": uid, "action": "thumbStatus"}
                            )["count"]
                        page.goto(f"http://127.0.0.1:{server.server_port}/studio")
                        if compare_priority and page.evaluate("earlyJpeg") != result["earlyJpeg"]:
                            raise AssertionError("priority flag")
                        page.click("#openFolder")
                        page.fill("#path", str(folder))
                        start = time.perf_counter()
                        page.click("#local .primary")
                        page.wait_for_selector("#frame0")
                        result["gallery"] = milliseconds(start)
                        if page.is_visible("#later"):
                            page.click("#later")
                        page.locator("#frame0 img").first.evaluate("im=>im.decode()")
                        result["first"] = milliseconds(start)
                        if cache_pairs:
                            if page.evaluate("job.id") != uid:
                                raise AssertionError("different catalog")
                            result["cacheHitsAtFirst"] = studio_thumbnails.pool.hits
                            if number % 2 and not result["cacheHitsAtFirst"]:
                                raise AssertionError("expected a warm thumbnail hit")
                        page.click("#frame0")
                        transitions = []
                        verdicts = ["keep", "maybe", "cull"]
                        start = time.perf_counter()
                        for i in range(size):
                            if i:
                                tick = time.perf_counter()
                                page.keyboard.press("j")
                                page.wait_for_selector(f"#frame{i}.current")
                                page.locator(f"#frame{i} img").first.evaluate("im=>im.decode()")
                                transitions.append(milliseconds(tick))
                            page.keyboard.press(str(1 + i % 3))
                        page.wait_for_function("n=>job.revision===n && !decisions.length", arg=size)
                        result["select"] = milliseconds(start)
                        result["next"] = transitions
                        if compare_priority:
                            result["requests"] = page.evaluate(
                                """()=>performance.getEntriesByType("resource")
                                .filter(r=>r.name.includes("/studio/thumb/"))
                                .map(r=>({frame:Number(r.name.split("/").pop())+1,
                                   wait:Math.round(r.requestStart-r.startTime),
                                   firstByte:Math.round(r.responseStart-r.requestStart)}))"""
                            )
                        tick = time.perf_counter()
                        page.keyboard.press("Control+z")
                        page.wait_for_function("n=>job.revision===n+1", arg=size)
                        result["undo"] = milliseconds(tick)
                        if cache_pairs:
                            # Disconnect only this temporary browser, never the host or source drive.
                            page.context.set_offline(True)
                            try:
                                blocked = page.evaluate("""async () => {
                                    try { await api('open'); return false; }
                                    catch (e) { return e instanceof TypeError; }
                                }""")
                                if not blocked:
                                    raise AssertionError("offline probe")
                            finally:
                                page.context.set_offline(False)
                            reconnect = time.perf_counter()
                            saved = page.evaluate("""async () => {
                                const previous = await api('open');
                                return previous.id === job.id && previous.revision === job.revision
                                  && previous.itemOrder === job.itemOrder;
                            }""")
                            if not saved:
                                raise AssertionError("wrong project")
                        page.click("#back")
                        page.wait_for_selector("#resume")
                        tick = time.perf_counter()
                        page.click("#resume")
                        # Virtualized galleries restore the previous frame, not the first row.
                        page.wait_for_selector(f"#frame{size - 1}.current")
                        page.locator(f"#frame{size - 1} img").first.evaluate("im=>im.decode()")
                        result["resume"] = milliseconds(tick)
                        decisions = page.evaluate("n=>job.rows.slice(0,n).map(r=>r.manual)", size)
                        expected = [verdicts[i % 3] for i in range(size - 1)] + [None]
                        if decisions != expected or errors:
                            raise AssertionError("state")
                        if cache_pairs:
                            result["offlineRecovery"] = milliseconds(reconnect)
                            if number % 2 and records[-2]["status"] != "pass":
                                raise AssertionError("cold run failed")
                        result["status"] = "pass"
                    except Exception as err:
                        result.update(status="failed", reason=type(err).__name__)
                    finally:
                        page.close()
        finally:
            browser.close()
            server.shutdown()
            thread.join()
    good = [r for r in records if r["status"] == "pass"]
    if studio._inventory(studio._walk(folder)) != original:
        raise ValueError("原片目录内容有变化，数据无效")
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss

    def metrics(runs):
        return {
            key: summary([r[key] for r in runs])
            for key in ("import", "gallery", "first", "select", "undo", "resume", "offlineRecovery")
            if key not in {"import", "offlineRecovery"} or cache_pairs
        } | {"next": summary([v for r in runs for v in r["next"]])}

    if cache_pairs:
        results = {
            group: metrics([r for r in good if r["cache"] == group]) for group in ("cold", "warm")
        }
    elif compare_priority:
        results = {
            label: metrics([r for r in good if r["earlyJpeg"] is enabled])
            for label, enabled in (("standard", False), ("priority", True))
        }
    else:
        results = metrics(good)
    return {
        "platform": platform.platform(),
        "machine": platform.machine(),
        "importScope": "fresh catalog creation before priming, gallery and first start at reopen"
        if cache_pairs
        else "included in gallery",
        "cacheScope": "fresh project cache, warm preloads up to 12 thumbnails"
        if cache_pairs
        else "isolated per run",
        "recoveryScope": "browser network offline, reconnect, resume and verify"
        if cache_pairs
        else None,
        "browser": browser.version,
        "files": len(original),
        "decisionsPerRun": size,
        "attempts": repeats,
        "failures": repeats - len(good),
        "scope": "milliseconds; new temporary projects, same process; filesystem cache not flushed; max RSS is Python server only",
        "serverPeakMiB": round(peak / (1024**2 if sys.platform == "darwin" else 1024), 1),
        "summary": results,
        "runs": records,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("folder", type=Path)
    parser.add_argument("--repeats", type=int, default=5)
    parser.add_argument("--limit", type=int, default=12)
    parser.add_argument(
        "--compare-priority",
        action="store_true",
        help="交错测试大 JPEG 预取，每组四轮，清除应用缩略图缓存",
    )
    parser.add_argument(
        "--cache-pairs", action="store_true", help="成对执行冷暖缩略图与离线重联回放"
    )
    parser.add_argument(
        "--also", type=Path, action="append", default=[], help="追加独立场次目录，可重复"
    )
    args = parser.parse_args()
    if not 1 <= args.repeats <= 50 or not 2 <= args.limit <= 2000:
        parser.error("重复次数限 1–50，判片数限 2–2000")
    if args.compare_priority and args.repeats % 4:
        parser.error("对照时请用 --repeats 4 或其倍数")
    if args.cache_pairs and (args.compare_priority or args.repeats % 2):
        parser.error("冷暖对照需偶数轮次，不能同时比较预取")
    runs = [
        benchmark(
            folder.resolve(strict=True),
            args.repeats,
            args.limit,
            compare_priority=args.compare_priority,
            cache_pairs=args.cache_pairs,
        )
        for folder in [args.folder, *args.also]
    ]
    result = (
        runs[0]
        if not args.also
        else {"sessions": runs, "failures": sum(r["failures"] for r in runs)}
    )
    print(json.dumps(result, indent=2))
    if result["failures"]:
        raise SystemExit(1)
