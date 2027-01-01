"""Replay the README shoot in a temporary Studio. See docs/video/studio/snowline/README.md."""

import argparse
import hashlib
import os
import shutil
import sys
import threading
from pathlib import Path
from tempfile import TemporaryDirectory

from PIL import Image
from playwright.sync_api import sync_playwright

SAMPLES = Path(__file__).resolve().parents[2] / "samples" / "input"
PUBLIC_SET = "118c4ed703fd73cabce3185d55eb7ac59d5b455fab0130def827f6d9289b92f3"
PICKS = (4591, 5204, 5516, 7090, 7544, 7594, 7615, 7788, 8333)


def prepare(folder):
    """Only copy the published JPEG set. Never fall back to a local shoot."""
    folder.mkdir()
    digest = hashlib.sha256()
    for src in sorted(SAMPLES.glob("*.jpg")):
        dest = folder / src.name
        shutil.copyfile(src, dest)
        digest.update(dest.name.encode())
        digest.update(dest.read_bytes())
    if digest.hexdigest() != PUBLIC_SET:
        raise ValueError("Public samples changed. Check the photos and shot list before capture.")


def capture(page, folder, out):
    names = sorted(p.name for p in folder.iterdir())

    def select(number, multi=False):
        index = names.index(f"3J0A{number}.jpg")
        target = f"#frame{index}"
        page.click(target, modifiers=["ControlOrMeta"] if multi else [])
        return target

    def shot(stem, selector=None):
        page.mouse.move(0, 0)
        page.evaluate("document.fonts.ready")
        page.evaluate("""async () => {
            await new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)));
            await Promise.all([...document.images].filter(i=>i.offsetWidth && i.src).map(i=>i.decode()));
        }""")
        target = page.locator(selector) if selector else page
        target.screenshot(path=out / f"{stem}.jpg", quality=93, animations="disabled", caret="hide")

    page.wait_for_selector("#recent p")
    page.click("#openFolder")
    page.fill("#path", str(folder))
    page.click("#local .primary")
    page.wait_for_selector("#frame0")
    page.press("#density", "End")
    for number in PICKS:
        card = select(number)
        page.keyboard.press("1")
        page.wait_for_selector(card + ' [data-status="keep"]')
    page.wait_for_function("() => !document.querySelector('#saveFeedback').textContent")
    assert "精选 9 " in page.inner_text("#counts")
    select(7615)
    page.select_option("#filter", "selected")
    page.set_viewport_size({"width": 1170, "height": 1002})
    page.press("#density", "Home")
    page.press("#density", "ArrowRight")
    page.press("#density", "ArrowRight")
    select(7615)
    assert page.locator(".frame").count() == len(PICKS)
    shot("nine")

    page.set_viewport_size({"width": 1450, "height": 885})
    page.select_option("#filter", "all")
    page.press("#density", "End")
    select(7544)
    select(7615, multi=True)
    page.click("#pickPair")
    page.wait_for_function("""() => {
      const imgs = [...document.querySelectorAll('#compare[open] #peers img')];
      return imgs.length === 2 && imgs.every(i => i.complete && i.naturalWidth);
    }""")
    shot("covers", "#compare")
    page.keyboard.press("Escape")

    def develop(number, style):
        select(number)
        page.click("#detailView")
        page.wait_for_selector("#big")
        if not page.is_visible("#styles"):
            page.click("#presetToggle")
        page.click(f"#styles button:text('{style}')")
        page.wait_for_selector("#big[src^='blob:']")

    develop(7615, "清晰风景")
    shot("sunset")
    page.click("#gridView")
    develop(7788, "黑白胶片")
    page.keyboard.down("m")
    assert "/original/" in page.get_attribute("#big", "src")
    shot("lake-original", "#big")
    page.keyboard.up("m")
    page.wait_for_selector("#big[src^='blob:']")
    shot("lake-film", "#big")
    page.click("#saveEdit")
    page.wait_for_selector("#editStatus:text('当前已保存配方')")
    page.click("#exportEdit")
    page.select_option("#format", "JPEG")
    with page.expect_response(
        lambda r: r.url.endswith("/studio/api") and r.request.post_data_json["action"] == "export"
    ) as response:
        page.click("#writeOut")
    page.wait_for_selector("#destination:text('已输出 1 张')")
    rendered = Path(response.value.json()["directory"]) / "3J0A7788.jpg"
    with Image.open(rendered) as image:
        assert image.size == (1600, 1067) and not image.getexif()
        red, green, blue = image.split()
        assert red.tobytes() == green.tobytes() == blue.tobytes()
    shutil.copyfile(rendered, out / "lake-export.jpg")
    page.click("#renderOut [data-close]")
    page.click("#gridView")

    develop(9858, "清晰风景")
    page.click("#brush summary")
    page.select_option("#maskTool", "detail")
    page.locator("#big").evaluate("image => image.decode()")
    box = page.locator("#big").bounding_box()

    def point(x, y):
        return box["x"] + box["width"] * x, box["y"] + box["height"] * y

    page.mouse.move(*point(0.35, 0.068))
    page.mouse.down()
    page.mouse.move(*point(0.515, 0.215), steps=9)
    page.mouse.up()
    page.click("#layerOpen")
    page.wait_for_function("() => document.querySelector('#layerPatch').naturalWidth === 192")
    shot("eye", "#layerSheet")
    page.click("#layerBefore")
    page.wait_for_selector("#layerBefore[aria-pressed=true]")
    shot("eye-before", "#layerSheet")
    page.keyboard.press("Escape")
    page.click("#gridView")
    page.click("#back")

    # Only capture matching cards here. The form above them contains local paths.
    page.click("#verifyDelivery")
    album = folder.parent / "Album"
    album.mkdir()
    original = "3J0A7615.jpg"
    for key, value in {
        "deliveryName": "雪线之上 · 画册封面",
        "originalPath": folder,
        "deliveryPath": album,
        "confirmed": original,
        "mapping": f"{original} → Cover.jpg",
    }.items():
        page.fill("#" + key, str(value))
    expected = hashlib.sha256((folder / original).read_bytes()).hexdigest()[:10]
    for source, stem, count in (("3J0A7544.jpg", "wrong-cover", 1), (original, "correct-cover", 2)):
        shutil.copyfile(folder / source, album / "Cover.jpg")
        with page.expect_response(
            lambda r: r.url.endswith("/studio/api") and r.request.method == "POST"
        ):
            page.click("#deliveryForm .primary")
        page.wait_for_selector("#checkSummary:text('1 项待处理')")
        page.click("#matches button:text('查看三联')")
        page.wait_for_selector(".proofGrid img")
        assert page.inner_text("#matches").count(expected) == count
        shot(stem, "#matches")
    page.click("#matches button:text('我已比对')")
    page.wait_for_selector("#checkSummary:text('本次核对通过')")
    assert "0 项待处理" in page.inner_text("#checkSummary")
    shot("checked", "#checkSummary")


def main(out):
    with TemporaryDirectory() as root:
        folder = Path(root) / "雪线之上"
        prepare(folder)
        os.environ.setdefault(
            "PLAYWRIGHT_BROWSERS_PATH",
            str(Path.home() / "Library/Caches/ms-playwright")
            if sys.platform == "darwin"
            else str(Path.home() / ".cache/ms-playwright"),
        )
        os.environ.update(
            HOME=root, XDG_CONFIG_HOME=root, XDG_DATA_HOME=root, PIXCULL_VLM_MODE="off"
        )
        from pixcull import studio
        from pixcull.report.serve_app import ReviewServer, _Handler

        if not studio._base().is_relative_to(Path(root).resolve()):
            raise RuntimeError("Studio is not using a disposable profile")
        out.mkdir(parents=True, exist_ok=False)
        with ReviewServer(("127.0.0.1", 0), _Handler) as server, sync_playwright() as pw:
            worker = threading.Thread(target=server.serve_forever, daemon=True)
            worker.start()
            try:
                browser = pw.chromium.launch()
                page = browser.new_page(
                    locale="zh-CN",
                    viewport={"width": 1360, "height": 860},
                    device_scale_factor=1.125,
                    reduced_motion="reduce",
                )
                errors = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.goto(f"http://127.0.0.1:{server.server_port}/studio")
                capture(page, folder, out)
                assert not errors, errors
                browser.close()
            finally:
                server.shutdown()
                worker.join()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path, help="New folder for review before publishing")
    main(parser.parse_args().out)
