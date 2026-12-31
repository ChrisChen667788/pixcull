"""Offline layout tests. OS coverage and Playwright engine coverage are distinct."""

import json
import platform
import threading
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from playwright.sync_api import Error, sync_playwright

from pixcull import studio
from pixcull.report.serve_app import ReviewServer, _Handler


def measure(browser, engine, url, out):
    checks = []
    for width, height, scale, touch in [
        (1280, 800, 1, False),
        (1440, 900, 2, False),
        (390, 844, 2, True),
    ]:
        errors = []
        page = browser.new_page(
            locale="zh-CN",
            viewport={"width": width, "height": height},
            device_scale_factor=scale,
            has_touch=touch,
        )
        page.set_default_timeout(13000)
        page.on("pageerror", lambda e, errors=errors: errors.append(str(e)))
        name = f"{engine}-{width}"
        row = {
            "viewport": [width, height],
            "scale": scale,
            "touch": touch,
            "browser": browser.version,
            "engine": engine,
        }
        try:
            page.goto(url)
            page.wait_for_selector("#resume")
            assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
            for i in range(2):
                start = time.perf_counter()
                if touch:
                    page.tap("#resume")
                else:
                    page.click("#resume")
                page.wait_for_selector(".frame")
                page.evaluate(
                    "Promise.all([...document.querySelectorAll('.frame img')].slice(0,6).map(i=>i.decode()))"
                )
                row["reopen_ms" if i else "first_ms"] = round(
                    1000 * (time.perf_counter() - start), 1
                )
                if i == 0:
                    page.click("#back")
            page.click("#frame0")
            page.keyboard.press("j")
            page.wait_for_selector("#frame1.current")
            for theme in ["dark", "light"]:
                if theme == "light":
                    page.click("#theme")
                assert page.get_attribute("html", "data-theme") == theme
                page.click("#toolbar .pick")
                page.evaluate(
                    """()=>{document.getElementById('sceneHelp').textContent='Only keep frames in which the main subject is in sharp focus and everyone is looking at the camera. 主役の表情とピントを優先します。'}"""
                )
                assert page.locator("#apply").evaluate(
                    """b=>{const r=b.getBoundingClientRect();return r.bottom<=innerHeight&&r.right<=innerWidth&&document.elementFromPoint(r.x+10,r.y+20)===b}"""
                )
                assert page.locator("#settingsBody").evaluate("n=>n.scrollWidth<=n.clientWidth+1")
                page.screenshot(path=str(out / f"{name}-{theme}.png"))
                page.click("#settingsFoot [data-close]")
            # Exercise the live focus path, including a real coarse pointer in
            # browser simulation. No raw images or user decisions are persisted.
            if touch:
                page.tap("#panelToggle")
                page.tap("#sceneOpen")
            else:
                page.click("#sceneOpen")
            page.select_option("#sceneMode", "exposure")
            page.click("#sceneRun")
            page.wait_for_function("()=>document.getElementById('sceneCanvas').width !== 300")
            assert page.locator("#sceneSheet").evaluate("el=>el.scrollWidth<=el.clientWidth+1")
            page.click("#pano summary")
            page.click("#panoBuild")
            page.wait_for_selector("#panoGrid button")
            assert page.locator("#sceneSheet").evaluate("el=>el.scrollWidth<=el.clientWidth+1")
            page.select_option("#sceneMode", "sample")
            page.click("#sceneZoom")
            page.keyboard.press("Escape")
            page.wait_for_selector("#sceneSheet", state="hidden")
            page.wait_for_function("()=>document.activeElement.id==='sceneOpen'")
            page.click("#exchangeOpen")
            page.wait_for_selector("#exchangeHistory small")
            assert page.locator("#exchangeSheet").evaluate("el=>el.scrollWidth<=el.clientWidth+1")
            page.click("#exchangeSheet [data-close]")
            if touch:
                page.tap("#closePanel")
            page.click("#openBrief")
            page.click("#shotImport summary")
            page.select_option("#shotKind", "product")
            page.click("#shotExample")
            page.click("#shotPreview")
            page.wait_for_selector("#shotUse:enabled")
            assert page.locator("#briefSheet").evaluate("el=>el.scrollWidth<=el.clientWidth+1")
            page.keyboard.press("Escape")
            page.click("#fieldOpen")
            assert page.locator("#fieldSheet").evaluate("el=>el.scrollWidth<=el.clientWidth+1")
            page.keyboard.press("Escape")
            # Local arithmetic only. The dummy model is never queried or saved.
            page.click("#modelHub")
            page.select_option("#vendor", "ollama")
            page.fill("#model", "local-demo")
            page.select_option("#modelRole", "both")
            page.check("#budgetOn")
            page.fill("#budgetMax", "2.50")
            page.fill("#budgetCall", "0.05")
            page.wait_for_selector("#budgetUsage:has-text('还可用 50 次')")
            assert page.locator("#modelChecks [aria-label=未检测] svg").count() == 4
            assert page.locator("#newModel svg").count() == 1
            assert page.locator("#service [data-close] svg").count() == 1
            assert page.evaluate(
                """()=>Array.from(document.querySelectorAll(
                '#service,#modelPanel,#modelFields,#budgetInputs,#budgetAmounts,.modelInput button,#modelChecks > div'
                )).every(e=>e.scrollWidth<=e.clientWidth+1)"""
            )
            page.keyboard.press("Escape")
            row["checks"] = [
                "settings",
                "scene",
                "panorama",
                "focus-return",
                "exchange",
                "shots",
                "field",
                "model-budget",
                "model-status",
            ]
            assert not errors, errors
            row["status"] = "pass"
        except (Error, AssertionError) as e:
            row.update(status="regression", reason=str(e)[:140])
            page.screenshot(path=str(out / f"{name}-issue.png"))
        finally:
            page.close()
        checks.append(row)
        print(name, row["status"], flush=True)
    return checks


def run(out, engines):
    out.mkdir(parents=True, exist_ok=True)
    checks = []
    with (
        TemporaryDirectory() as tmp,
        patch.object(studio, "_base", lambda: Path(tmp).resolve()),
        ReviewServer(("127.0.0.1", 0), _Handler) as srv,
        sync_playwright() as pw,
    ):
        studio.create("personal", Path(__file__).resolve().parents[1] / "samples/input")
        worker = threading.Thread(target=srv.serve_forever, daemon=True)
        worker.start()
        try:
            for engine in engines:
                try:
                    browser = getattr(pw, engine).launch()
                except Error:
                    checks.append(
                        {"engine": engine, "status": "unknown", "reason": "engine unavailable"}
                    )
                    continue
                try:
                    checks.extend(
                        measure(browser, engine, f"http://127.0.0.1:{srv.server_port}/studio", out)
                    )
                finally:
                    browser.close()
        finally:
            srv.shutdown()
            worker.join()
    (out / "matrix.json").write_text(
        json.dumps({"os": platform.platform(), "checks": checks}, indent=2)
    )
    if any(c["status"] == "regression" for c in checks) or not any(
        c["status"] == "pass" for c in checks
    ):
        raise SystemExit(1)


if __name__ == "__main__":
    import sys

    run(Path(sys.argv[1]), sys.argv[2:] or ["chromium", "webkit", "firefox"])
