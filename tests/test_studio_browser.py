"""Run the actual studio page, storage and request handlers against an isolated project."""

import json
import threading

import pytest
from PIL import Image

from pixcull import license, studio
from pixcull.report.serve_app import ReviewServer, _Handler

playwright = pytest.importorskip("playwright.sync_api")


@pytest.fixture
def local_page(monkeypatch, tmp_path):
    monkeypatch.setattr(studio, "_base", lambda: tmp_path.resolve() / "studio")
    monkeypatch.setattr(license, "increment_usage", lambda n: n)
    monkeypatch.setattr(license, "check_quota", lambda n: (True, ""))
    monkeypatch.setenv("PIXCULL_LANG", "zh_CN")
    folder = tmp_path.resolve() / "cards"
    folder.mkdir()
    for i in range(14):
        Image.new("RGB", (90, 70), (18 * i, 60, 80)).save(folder / f"{i:02}.jpg")
    errors = []
    with (
        ReviewServer(("127.0.0.1", 0), _Handler) as server,
        playwright.sync_playwright() as engine,
    ):
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        browser = engine.chromium.launch()
        try:
            page = browser.new_page(viewport={"width": 1280, "height": 800}, locale="zh-CN")
            page.set_default_timeout(8000)
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.goto(f"http://127.0.0.1:{server.server_port}/")
            page.wait_for_selector("#openFolder")
            yield page, folder
            assert not errors
        finally:
            browser.close()
            server.shutdown()
            worker.join()


def test_shortcuts_and_recovery(local_page):
    page, folder = local_page
    page.click("[data-mode=commission]")
    page.click("#openFolder")
    page.fill("#path", str(folder))
    page.click("#local .primary")
    page.click("#frame0")
    press = page.keyboard.press
    press("j")
    page.wait_for_selector("#frame1.current")
    press("k")
    press("Shift+ArrowRight")
    assert page.locator(".frame[aria-selected=true]").count() == 2
    press("\\")
    assert page.locator("#peers figure").count() == 2
    press("Escape")
    press("1")
    page.wait_for_selector("#frame1 .tag")
    assert page.inner_text("#counts").startswith("共 14 张 · 精选 2")
    press("Control+z")
    page.wait_for_selector("#frame1 .tag", state="detached")
    assert page.locator(".frame[aria-selected=true]").count() == 2
    press("h")
    page.wait_for_selector("#exif:visible")
    press("Escape")
    press("z")
    page.wait_for_selector("#stage.zoom")
    press("Escape")
    press("Escape")
    page.click("#frame3")
    press("1")
    page.wait_for_selector("#frame3 .tag")
    page.select_option("#filter", "manual")
    page.click("#detailView")
    stage = page.locator("#stage").bounding_box()
    foot = page.locator("#foot").bounding_box()
    strip = page.locator("#strip").bounding_box()
    assert stage["x"] == 0 and stage["width"] > 650
    shelf = page.locator("#presets").bounding_box()
    assert shelf["width"] >= 180 and abs(stage["width"] - shelf["x"]) < 1
    assert abs(foot["y"] + foot["height"] - strip["y"]) < 1
    assert 39 <= foot["y"] - stage["y"] - stage["height"] <= 58
    page.click("#back")
    page.click("#resume")
    page.wait_for_selector("#detail:visible")
    assert page.input_value("#filter") == "manual"
    assert page.inner_text("#name") == "03.jpg"
    page.select_option("#filter", "issues")
    page.wait_for_selector("#empty")
    assert page.get_attribute("#big", "src") is None
    assert "已选 0" in page.inner_text("#position")
    page.click("#clear")
    page.click("#theme")
    assert page.get_attribute("html", "data-theme") == "light"
    page.click("#classic")
    assert "classic=1" in page.url
    assert not page.locator("#mainPick").count()


def test_short_settings_and_import(local_page):
    page, folder = local_page
    page.set_input_files("#files", sorted(folder.glob("*.jpg")))
    page.wait_for_selector("#frame0")
    state = next(studio._base().glob("*/state.json"))
    before = state.read_bytes()
    for width, height in ((1280, 480), (390, 844), (1440, 900), (2560, 1440)):
        page.set_viewport_size({"width": width, "height": height})
        page.click("#toolbar .pick")
        page.fill("#count", "2")
        page.select_option("#scene", "event")
        page.click("#reset")
        assert not page.input_value("#count")
        assert page.input_value("#scene") == "general"
        page.click("#underOn")
        assert page.is_disabled("#under")
        assert page.locator("#apply").evaluate("""b=>{
            const r=b.getBoundingClientRect();
            return r.right<=innerWidth && r.bottom<=innerHeight &&
              document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)===b
        }""")
        page.click("#settingsFoot [data-close]")
        assert state.read_bytes() == before
    page.click("#mainPick")
    page.fill("#count", "2")
    page.click("#apply")
    page.wait_for_selector("#handoff:visible", timeout=30000)
    assert "精选 2" in page.inner_text("#counts")
    assert json.loads(state.read_text())["settings"]["count"] == 2
    page.click("#auditNow")
    page.wait_for_selector("#audit:visible")
    assert "未验证委托" in page.inner_text("#auditStatus")
    assert "2 张" in page.inner_text("#auditStatus")


def test_foreign_request_blocked(local_page):
    page, _ = local_page
    response = page.request.post(
        page.url + "studio/api",
        data={"action": "recent"},
        headers={"Origin": "https://example.invalid", "X-PixCull-Studio": "1"},
    )
    assert response.status == 403


def test_develop_multifilter_compare_assistant_and_delivery(local_page):
    page, folder = local_page
    page.click("#openFolder")
    page.fill("#path", str(folder))
    page.click("#local .primary")
    page.click("#frame0")
    page.keyboard.press("Shift+ArrowRight")
    page.click("#applyTag")
    page.click("[data-mark=Red]")
    page.wait_for_selector("#tagDialog", state="hidden")
    page.click("#multi")
    page.check('#criteria input[value="tag:Red"]')
    page.check("#criteria input[value=color]")
    page.select_option("#logic", "and")
    page.click("#filterRun")
    assert page.locator(".frame").count() == 2
    page.click("#pickPair")
    page.click("#pairZoom")
    assert page.locator("#peers.actual img").count() == 2
    page.click("[data-choice=different]")
    page.wait_for_selector("#compare", state="hidden")
    page.click("#frame0")
    page.keyboard.press("Shift+ArrowRight")
    page.click("#detailView")
    page.click("#askPhoto")
    page.fill("#promptText", "把选中照片调亮 0.3 档")
    page.click("#interpret")
    assert "2 张" in page.inner_text("#answer")
    page.click("#execute")
    page.wait_for_selector("#big[src^='blob:']")
    assert page.input_value("#edit-exposure") == "0.3"
    page.select_option("#aspect", "1:1")
    with page.expect_response(
        lambda r: r.url.endswith("/studio/api") and r.request.post_data_json["action"] == "edit"
    ):
        page.click("#syncEdit")
    page.wait_for_selector("#editStatus:text('当前已保存配方')")
    page.click("#exportEdit")
    page.select_option("#format", "PNG")
    page.click("#writeOut")
    page.wait_for_selector("#destination:text('已输出 2 张')")
    page.click("#renderOut [data-close]")
    page.click("#back")
    page.click("#verifyDelivery")
    assert page.locator("#mapping").count() == 1
    assert len(page.input_value("#mapping").splitlines()) == 2
    page.fill("#deliveryName", "Demo")
    page.click("#deliveryForm .primary")
    page.wait_for_selector("#checkSummary:text('0 项待处理')")
    page.fill("#releaseNumber", "2")
    page.fill("#mapping", "")
    page.click("#deliveryForm .primary")
    page.wait_for_selector("#matches p:text('缺片')")
    page.click("#finished [data-close]")
    page.click("#resume")
    page.wait_for_selector("#detail:visible")
    page.click("#gridView")
    page.select_option("#filter", "all")
    page.click("#sets")
    page.click("#scanSet")
    page.wait_for_selector("#setList p:text('共 ')")
    page.click("#cluster [data-close]")
    page.click("#mainPick")
    page.fill("#count", "6")
    page.click("#apply")
    page.wait_for_selector("#handoff:visible", timeout=30000)
    page.click("#mainPick")
    page.fill("#count", "3")
    page.click("#apply")
    page.wait_for_selector("#confirmRun:visible")
    assert "移出精选 · 3" in page.inner_text("#runChanges")
    page.click("#confirmRun [data-close]")
    page.click("#settingsFoot [data-close]")
    assert "精选 6" in page.inner_text("#counts")
    page.click("#mainPick")
    page.fill("#count", "3")
    page.click("#apply")
    page.click("#acceptRun")
    page.wait_for_selector("#counts:text('精选 3')")
