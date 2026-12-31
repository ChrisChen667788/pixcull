"""Interaction checks for the dense secondary surfaces, including actual hit targets."""

import shutil
import threading
from io import BytesIO

import pytest

from pixcull import studio, users
from pixcull.report import serve_app as app

pw = pytest.importorskip("playwright.sync_api")


@pytest.fixture(scope="module")
def browser():
    with pw.sync_playwright() as driver:
        instance = driver.chromium.launch()
        yield instance
        instance.close()


@pytest.fixture
def site(browser, tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("PIXCULL_LANG", "zh_CN")
    monkeypatch.setattr(studio, "_base", lambda: tmp_path / "studio")
    monkeypatch.setattr(users, "_app_data_root", lambda: tmp_path)
    root = tmp_path / "demo"
    root.mkdir()
    monkeypatch.setattr(app, "_DEMO_ROOT", root)
    with app.ReviewServer(("127.0.0.1", 0), app._Handler) as server:
        server.daemon_threads = True
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        page = browser.new_page(locale="zh-CN")
        page.set_default_timeout(8000)
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        try:
            yield page, f"http://127.0.0.1:{server.server_port}"
            assert not errors
        finally:
            page.close()
            server.shutdown()
            worker.join()


def test_table_sort_keeps_focus_and_last_column(site):
    page, host = site
    stats = {
        "rss_bytes": 100,
        "active_runs": 2,
        "disk_total_bytes": 200,
        "disk_free_bytes": 500,
        "disk_total_partition_bytes": 1000,
        "run_row_counts": {"A": 12, "B": 4},
        "disk_per_run": {"A": 144, "B": 800},
    }
    page.route("**/admin/perf.json", lambda r: r.fulfill(json=stats))
    page.goto(host + "/admin/perf")
    page.wait_for_selector("#dtBody td")
    col = page.locator('#dtHeadRow th[data-key="rows"]')
    col.locator("button").focus()
    for state, label in (("ascending", "B"), ("descending", "A"), ("none", "A")):
        page.keyboard.press("Enter")
        assert col.get_attribute("aria-sort") == state
        assert col.locator("button:focus").count() == 1
        assert page.locator("#dtBody td").first.inner_text().strip() == label
    page.locator("#dtColsBtn").press("Space")
    assert page.get_attribute("#dtColsBtn", "aria-expanded") == "true"
    boxes = page.locator("#dtColsMenu input:checked")
    for _ in range(boxes.count() - 1):
        boxes.first.uncheck()
    assert boxes.count() == 1 and boxes.first.is_disabled()
    page.keyboard.press("Escape")
    assert page.locator("#dtColsBtn:focus").count() == 1
    assert not page.is_visible("#dtColsMenu")
    page.reload()
    assert page.locator("#dtHeadRow th").count() == 1
    page.click("#dtResetBtn")
    assert page.locator("#dtHeadRow th").count() == 4


def test_subjects_guide_and_tools_stay_in_each_card(site):
    page, host = site
    page.goto(host + "/verticals")
    page.wait_for_selector("#guideNext:focus")
    page.keyboard.press("Tab")
    assert page.locator("#guideSkip:focus").count()
    page.keyboard.press("Escape")
    page.wait_for_selector(".vcard")
    assert not page.locator("main").evaluate("el=>el.inert")
    page.locator('[data-filter="empty"]').press("Enter")
    assert page.locator(".vtab[aria-pressed=true]").count() == 1
    assert page.locator(".vcard .vicon svg").count() == page.locator(".vcard").count() > 1
    for width in (1440, 1024, 390, 320):
        page.set_viewport_size({"width": width, "height": 844})
        assert page.evaluate("""() => [...document.querySelectorAll('.vactions :is(button,a)')].every(el=>{
            let box=el.getBoundingClientRect(),parent=el.closest('.vcard').getBoundingClientRect();
            return box.left>=parent.left && box.right<=parent.right && box.height>=28;
        })""")
    page.locator(".vstats .clickable").first.press("Enter")
    page.wait_for_selector(".drop-zone:visible")
    with page.expect_file_chooser():
        page.locator(".drop-zone:visible").first.press("Space")


def test_shared_portfolio_has_keyboard_return_path(site):
    page, host = site
    html = app._Handler._render_share_html(
        None,
        "case",
        "demo",
        "PixCull",
        "A",
        "B",
        "2026",
        "",
        [{"filename": f"{n}.jpg", "chapter": "One"} for n in (1, 2)],
        {"n_keeps": 2, "total": 2, "ratio": 1.0, "n_total": 2},
        [],
    )
    page.route(
        host + "/sample", lambda r: r.fulfill(body=html, content_type="text/html; charset=utf-8")
    )
    page.route("**/*jpg*", lambda r: r.abort())
    page.goto(host + "/sample")
    page.locator(".ph-card").first.press("Enter")
    assert page.locator("#phLbClose:focus").count() == 1
    page.keyboard.press("Shift+Tab")
    assert page.locator("#phLbNext:focus").count() == 1
    page.keyboard.press("ArrowRight")
    assert "2.jpg" in page.get_attribute("#phLbImg", "src")
    page.keyboard.press("Escape")
    assert page.locator(".ph-card").first.evaluate("e=>document.activeElement===e")
    assert page.locator("#phLb").evaluate("e=>e.inert")


def test_first_review_controls_are_actually_clickable(site):
    from tests.test_visual_smoke import _FIXTURE, RUN

    page, host = site
    from PIL import Image

    shutil.copytree(_FIXTURE, app._DEMO_ROOT / RUN)
    image = BytesIO()
    Image.new("RGB", (500, 600), "gray").save(image, "JPEG")
    for path in ("thumb", "full"):
        page.route(
            f"**/{path}/**", lambda r: r.fulfill(body=image.getvalue(), content_type="image/jpeg")
        )
    page.add_init_script("localStorage.setItem('pixcull_onboarded_v1','1')")
    page.goto(host + "/results/" + RUN)
    page.locator("#grid .card .thumb").first.click()
    page.wait_for_selector("#lightbox.show #lbClose")
    for width in (1440, 860, 768, 390, 320):
        page.set_viewport_size({"width": width, "height": 844})
        assert page.locator("#lbClose").is_visible()
        missed = page.evaluate("""() =>
        [...document.querySelectorAll('#lbClose,.rotate-grp button,.zoom-btn,#lbPrev,#lbNext')]
        .filter(el=>el.offsetWidth).flatMap(el=>{
          const r=el.getBoundingClientRect();
          const hit=document.elementFromPoint(r.x+r.width/2,r.y+r.height/2);
          return el.contains(hit)?[]:[el.id+" under "+(hit?.id||hit?.className)];
        })""")
        assert not missed, (width, missed)
    page.click("#lbClose")
    assert not page.is_visible("#lightbox")


def _open_review(site):
    from PIL import Image

    from tests.test_visual_smoke import _FIXTURE, RUN

    page, host = site
    shutil.copytree(_FIXTURE, app._DEMO_ROOT / RUN)
    buf = BytesIO()
    Image.new("RGB", (720, 480), "gray").save(buf, "JPEG")
    for source in ("thumb", "full"):
        page.route(
            f"**/{source}/**", lambda r: r.fulfill(body=buf.getvalue(), content_type="image/jpeg")
        )
    page.add_init_script("""localStorage.setItem("pixcull_onboarded_v1","1");
        localStorage.setItem("pixcull_seen_transparency_v1","1")""")
    page.goto(host + "/results/" + RUN)
    page.wait_for_selector("#grid .card")
    return page


def test_export_menu_hit_test_and_command_focus(site):
    page = _open_review(site)
    for width in (1440, 390, 320):
        page.set_viewport_size({"width": width, "height": 740})
        page.locator("#exportMenuBtn").focus()
        page.keyboard.press("ArrowDown")
        page.wait_for_selector("#darktableNaming:focus")
        page.keyboard.press("ArrowDown")
        page.wait_for_selector("#exportZipBtn:focus")
        page.locator("#shareLinkBtn").click(trial=True)
        assert page.locator("#exportMenuPanel").evaluate(
            "el=>el.getBoundingClientRect().left>=0 && el.getBoundingClientRect().right<=innerWidth"
        )
        page.keyboard.press("Escape")
        page.wait_for_selector("#exportMenuBtn:focus")
    page.keyboard.press("Control+k")
    page.wait_for_selector("#cmdkInput:focus")
    page.fill("#cmdkInput", "keep")
    page.wait_for_selector("#cmdkOption0[aria-selected=true] .pcIcon")
    assert page.get_attribute("#cmdkInput", "aria-activedescendant") == "cmdkOption0"
    page.keyboard.press("Escape")
    page.wait_for_selector("#exportMenuBtn:focus")


def test_batch_and_share_confirm_only_on_submit(site):
    page = _open_review(site)
    writes = []
    page.on("request", lambda r: writes.append(r.url) if r.method == "POST" else None)
    page.click("#exportMenuBtn")
    page.click("#shareLinkBtn")
    page.fill("#shareDetails [name=client]", "Review example")
    page.keyboard.press("Enter")
    assert page.is_visible("#shareDetails")
    page.keyboard.press("Escape")
    page.wait_for_selector("#shareDetails", state="hidden")
    page.click("#batchBtn")
    page.fill("#batchScore [name=keep]", "0.1")
    assert page.locator("#batchScore .pcApply").is_disabled()
    page.fill("#batchScore [name=keep]", "0.7")
    assert "保留" in page.inner_text("#batchSummary")
    page.click("#batchScore [data-dismiss]")
    assert not [url for url in writes if "/share/" in url or "/annotation/" in url]


def test_compare_cancel_and_rejected_save(site):
    page = _open_review(site)
    writes = []

    def fail(route):
        writes.append(route.request.url)
        route.fulfill(status=409, json={"error": "conflict"})

    page.route("**/annotation/**", fail)
    for index in (0, 1):
        page.locator("#grid .card .thumb").nth(index).click(modifiers=["Shift"])
    page.keyboard.press("Enter")
    page.wait_for_selector("#cmpModal.show")
    page.locator(".cmp-best-btn").first.click()
    page.wait_for_selector("#compareConfirm[open]")
    page.keyboard.press("Escape")
    page.wait_for_selector("#compareConfirm", state="hidden")
    assert page.is_visible("#cmpModal") and not writes
    target = page.locator(".cmp-pick-pill[aria-pressed=false]").first
    target.click()
    page.wait_for_selector("#toastStack .toast.error")
    assert len(writes) == 1
    assert target.get_attribute("aria-pressed") == "false"
    page.keyboard.press("Escape")
    page.wait_for_selector("#cmpModal", state="hidden")


def test_delivery_bucket_keyboard_reorder_and_restore(site):
    page = _open_review(site)
    page.click("#bucketsToggleBtn")
    for name in ("Family", "Highlights"):
        page.fill("#newBucketName", name)
        page.keyboard.press("Enter")
    page.locator(".bk-grip").last.focus()
    page.keyboard.press("ArrowUp")
    assert page.locator(".bk-grip:focus").count() == 1
    assert page.locator(".bk-item").first.get_attribute("data-bucket") == "Highlights"
    page.keyboard.press("Escape")
    page.reload()
    page.wait_for_selector("#grid .card")
    page.click("#bucketsToggleBtn")
    assert page.locator(".bk-item").first.get_attribute("data-bucket") == "Highlights"


def test_language_switch_keeps_bucket_icons_query_and_composition(site):
    page = _open_review(site)
    page.click("#bucketsToggleBtn")
    page.fill("#newBucketName", "仪式")
    page.locator("#newBucketName").evaluate("""e => e.dispatchEvent(
        new KeyboardEvent("keydown", {key:"Enter", isComposing:true, bubbles:true}))""")
    assert page.locator(".bk-item").count() == 0
    page.keyboard.press("Enter")
    page.fill("#newBucketName", "仪式")
    page.keyboard.press("Enter")
    assert page.locator(".bk-item").count() == 1
    assert page.locator(".bk-grip:focus").count() == 1
    page.click("#bucketsCloseBtn")
    page.keyboard.press("Control+k")
    page.fill("#cmdkInput", "lang.en")
    page.keyboard.press("Enter")
    page.wait_for_selector('html[lang^="en"]')
    page.click("#bucketsToggleBtn")
    assert page.inner_text("#newBucketBtn").strip() == "New"
    assert page.locator("#newBucketBtn svg").count() == 1
    assert page.inner_text(".bk-name bdi") == "仪式"
    assert page.inner_text('[data-bk-action="copy"]') == "Copy filenames"
    page.click("#bucketsCloseBtn")
    page.keyboard.press("Control+k")
    page.fill("#cmdkInput", "maybe")
    assert "maybes" in page.inner_text("#cmdkOption0").lower()
    page.fill("#cmdkInput", "missing-entry-111111")
    assert "No matching actions" in page.inner_text(".cmdk-empty")
    assert page.locator("#cmdkInput").get_attribute("aria-activedescendant") is None


def test_caption_error_leaves_export_control_intact(site):
    page = _open_review(site)
    page.route("**/auto_caption", lambda r: r.fulfill(status=503, json={"error": "offline"}))
    page.click("#exportMenuBtn")
    before = page.inner_text("#captionBtn")
    page.click("#captionBtn")
    page.wait_for_selector("#captionBtn:not([aria-busy]):enabled .pcIcon", state="attached")
    assert page.locator("#captionBtn").text_content().strip() == before.strip()
