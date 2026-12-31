"""Capture this checkout's Studio with the public sample shoot in an isolated profile."""

import json
import threading
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from playwright.sync_api import sync_playwright

from pixcull import license, studio
from pixcull.report.serve_app import ReviewServer, _Handler

ROOT = Path(__file__).resolve().parents[1]


def capture(page, out, screens):
    def capture_view(filename, width, height):
        page.set_viewport_size({"width": width, "height": height})
        page.evaluate("document.fonts.ready")
        page.evaluate("""async () => {
            await new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)));
            await Promise.all(Array.from(document.images).filter(img => img.offsetWidth && img.src)
                              .map(img => img.decode()));
        }""")
        page.screenshot(path=str(out / filename), animations="disabled")

    def shot(name):
        spec = screens[name]
        capture_view(f"{name}.png", *spec["size"])
        coords = {}
        for selector in spec["controls"]:
            rect = page.locator(selector).bounding_box()
            coords[selector] = [rect[k] for k in ("x", "y", "width", "height")] if rect else None
        (out / f"{name}.json").write_text(json.dumps(coords, indent=2) + "\n")
        # Keep reference coordinates intact. The README has its own width budget.
        if name in ("grid", "settings"):
            capture_view(f"{name}-public.png", 1660, 980)
            width, height = spec["size"]
            page.set_viewport_size({"width": width, "height": height})

    page.wait_for_selector("#recent p")
    page.screenshot(path=str(out / "start.png"))
    page.click("#openFolder")
    page.fill("#path", str(ROOT / "samples/input"))
    page.click("#local .primary")
    page.wait_for_selector(".frame")
    page.evaluate("Promise.all([...document.querySelectorAll('.frame img')].map(i=>i.decode()))")
    page.screenshot(path=str(out / "workspace.png"))
    page.click("#mainPick")
    shot("settings")
    page.fill("#count", "9")
    page.click("#apply")
    page.wait_for_selector("#handoff:visible", timeout=60000)
    assert "精选 9 " in page.inner_text("#counts")
    shot("grid")
    page.click("#detailView")
    page.evaluate("document.getElementById('big').decode()")
    assert page.evaluate("document.getElementById('big').naturalWidth > 0")
    shot("detail")
    page.click("#back")
    page.wait_for_selector("#resume")
    shot("home")
    page.click("#askPhoto")
    shot("assistant")
    page.keyboard.press("Escape")
    page.click("#resume")
    page.wait_for_selector("#detail:visible")
    page.click("#gridView")
    page.click("#auditNow")
    page.wait_for_selector("#audit:visible")
    report = page.inner_text("#auditStatus")
    assert "9 张" in report and "未验证委托" in report
    page.click("#audit [data-close]")
    page.set_viewport_size({"width": 1440, "height": 900})
    page.click("#frame7")
    page.click("#frame8", modifiers=["Shift"])
    page.click("#pickPair")
    page.wait_for_selector("#compare[open] #peers img")
    assert page.locator("#peers img").count() == 2
    page.evaluate("Promise.all([...document.querySelectorAll('#peers img')].map(i=>i.decode()))")
    page.screenshot(path=str(out / "comparison.png"))
    page.keyboard.press("Escape")
    page.click("#detailView")
    page.click("#styles button:text('清晰风景')")
    page.wait_for_selector("#big[src^='blob:']")
    page.evaluate("document.getElementById('big').decode()")
    assert page.locator("#sliders").bounding_box()["y"] > 0
    page.screenshot(path=str(out / "develop.png"))
    page.click("#askPhoto")
    page.fill("#promptText", "把选中照片调亮 0.3 档")
    page.click("#interpret")
    assert not page.is_disabled("#execute")
    page.screenshot(path=str(out / "instruction.png"))
    page.keyboard.press("Escape")
    page.click("#gridView")
    page.click("#multi")
    page.check("#criteria input[value=selected]")
    page.check("#criteria input[value=issues]")
    page.screenshot(path=str(out / "combination.png"))
    page.keyboard.press("Escape")
    page.click("#back")
    page.click("#verifyDelivery")
    page.fill("#deliveryName", "西行 · 旅行摄影")
    page.fill("#deliveryPath", str(ROOT / "samples/input"))
    names = sorted(p.name for p in (ROOT / "samples/input").iterdir() if p.suffix.lower() == ".jpg")
    page.fill("#confirmed", "\n".join(names[1:] + ["待交付.jpg"]))
    page.fill("#cancelled", names[0])
    page.click("#deliveryForm .primary")
    page.wait_for_selector("#checkSummary:text('2 项待处理')")
    page.screenshot(
        path=str(out / "delivery.png"), mask=[page.locator("#deliveryPath")], mask_color="#303238"
    )
    return report


def run(out):
    out.mkdir(parents=True, exist_ok=True)
    screens = json.loads((ROOT / "docs/studio-reference.json").read_text())["screens"]
    with (
        TemporaryDirectory() as temp,
        patch.object(studio, "_base", lambda: Path(temp).resolve()),
        patch.object(license, "increment_usage", lambda n: 0),
        patch.object(license, "check_quota", lambda n: (True, "")),
        ReviewServer(("127.0.0.1", 0), _Handler) as server,
        sync_playwright() as pw,
    ):
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        browser = pw.chromium.launch()
        try:
            page = browser.new_page(
                locale="zh-CN", viewport={"width": 1440, "height": 900}, device_scale_factor=1
            )
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(f"http://127.0.0.1:{server.server_port}/studio")
            review = capture(page, out, screens)
            assert not errors, errors
            print("Studio verified", review)
        finally:
            browser.close()
            server.shutdown()
            worker.join()


if __name__ == "__main__":
    import sys

    run(Path(sys.argv[1]))
