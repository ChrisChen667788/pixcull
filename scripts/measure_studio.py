"""Offline Chromium probe of the installed/local workbench with disposable JPEG fixtures.

Run with PYTHONPATH=. python scripts/measure_studio.py PATH. No real library or quota changes.
"""

from __future__ import annotations

import json
import math
import platform
import statistics
import threading
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from PIL import Image
from playwright.sync_api import sync_playwright

from pixcull import studio
from pixcull.report.serve_app import ReviewServer, _Handler


class ProbeHandler(_Handler):
    def log_message(self, *args):
        pass


def percentiles(samples):
    return {
        "count": len(samples),
        "p50": round(statistics.median(samples), 2),
        "p95": round(sorted(samples)[math.ceil(len(samples) * 0.95) - 1], 2),
        "all": samples,
    }


def wait(page, expression):
    for _ in range(200):
        if page.evaluate(expression):
            return
        page.wait_for_timeout(50)
    raise AssertionError(expression)


def fixtures(root, n):
    folder = root / str(n)
    folder.mkdir()
    for i in range(n):
        Image.new("RGB", (480, 320), (i % 255, (i // 255) * 10, 80)).save(
            folder / f"shot-{i:05}.jpg"
        )
    return str(folder)


def run(path):
    path.mkdir(exist_ok=True, parents=True)
    result = {
        "host": platform.platform(),
        "fixture": "synthetic solid 480x320 JPEG, local directory",
        "unit": "ms",
        "errors": [],
        "failed_first12": 0,
    }
    with TemporaryDirectory() as tmp, sync_playwright() as pw:
        base = Path(tmp).resolve()
        browser = pw.chromium.launch()
        result["browser"] = browser.version
        folders = {n: fixtures(base, n) for n in (149, 150, 151, 1000, 5000)}
        server = ReviewServer(("127.0.0.1", 0), ProbeHandler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        url = f"http://127.0.0.1:{server.server_port}/studio"

        def fresh():
            page = browser.new_page(viewport={"width": 1440, "height": 900}, locale="zh-CN")
            page.on("pageerror", lambda e: result["errors"].append(str(e)))
            page.set_default_timeout(15000)
            page.goto(url)
            return page

        def start(page, n):
            page.click("#openFolder")
            page.fill("#path", folders[n])
            page.click("#local .primary")
            page.wait_for_selector(".frame")

        try:
            with patch.object(studio, "_base", lambda: base / "projects"):
                page = fresh()
                for n in (149, 150, 151):
                    start(page, n)
                    wait(page, "document.querySelector('#position').textContent.length > 0")
                    if n >= 150:
                        page.click("#later")
                    else:
                        assert not page.locator("#ask").is_visible()
                    page.click("#back")
                    page.click("#resume")
                    page.wait_for_selector(".frame")
                    assert not page.locator("#ask").is_visible()
                    page.click("#back")
                result["threshold_reopen"] = [149, 150, 151]
                page.close()
                first = []
                for i in range(5):
                    with patch.object(studio, "_base", lambda i=i: base / f"fresh-{i}"):
                        # This fresh project directory has its own empty thumbnail cache.
                        page = fresh()
                        start(page, 1000)
                        wait(
                            page,
                            "performance.getEntriesByName('studio.first12').length+performance.getEntriesByName('studio.first12_failed').length>0",
                        )
                        samples = page.evaluate(
                            "performance.getEntriesByName('studio.first12').map(v=>v.duration)"
                        )
                        if samples:
                            first.append(samples[0])
                        else:
                            result["failed_first12"] += 1
                        page.close()
                result["first12"] = percentiles(first) if first else None
                page = fresh()
                start(page, 5000)
                page.click("#later")
                page.wait_for_timeout(500)
                times = page.evaluate("""async()=>{
                  const v=document.querySelector('#viewport'), frames=[];
                  let last;
                  for(let i=0;i<=200;i++){
                    const now=await new Promise(requestAnimationFrame);
                    if(last)frames.push(now-last);
                    v.scrollTop+=72;
                    last=now;
                  }
                  return frames
                }""")
                result["continuous_scroll"] = percentiles(times)
                result["mounted_end_cards"] = page.locator(".frame").count()
                assert result["mounted_end_cards"] < 100
                page.keyboard.press("End")
                page.wait_for_selector("#frame4999")
                page.keyboard.press("Home")
                page.wait_for_selector("#frame0")
                page.evaluate("""async()=>{
                  await new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)));
                  performance.clearMeasures();
                  for (let i=0;i<100;i++){
                    document.body.dispatchEvent(new KeyboardEvent('keydown',{key:i%2?'k':'j',bubbles:true}));
                    await new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)));
                  }
                }""")
                result["selection"] = percentiles(
                    page.evaluate(
                        "performance.getEntriesByName('studio.selection').map(v=>v.duration)"
                    )
                )
                for i in range(100):
                    page.select_option("#filter", "manual" if i % 2 == 0 else "all")
                wait(page, "performance.getEntriesByName('studio.filter').length>=100")
                result["filter"] = percentiles(
                    page.evaluate(
                        "performance.getEntriesByName('studio.filter').map(v=>v.duration)"
                    )
                )
                wait(
                    page,
                    "[...document.querySelectorAll('.frame img')].every(i=>i.complete&&i.naturalWidth)",
                )
                assert not result["errors"]
                assert not result["failed_first12"] and len(first) == 5
                assert result["selection"]["count"] == result["filter"]["count"] == 100
        finally:
            browser.close()
            server.shutdown()
            server.server_close()
            (path / "performance.json").write_text(json.dumps(result, indent=2))
    print(
        {
            k: ({a: b for a, b in v.items() if a != "all"} if isinstance(v, dict) else v)
            for k, v in result.items()
        }
    )


if __name__ == "__main__":
    import sys

    run(Path(sys.argv[1]))
