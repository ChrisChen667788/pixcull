"""Run the actual studio page, storage and request handlers against an isolated project."""

import json
import threading

import pytest
from PIL import Image

from pixcull import license, studio, users
from pixcull.report.serve_app import ReviewServer, _Handler

playwright = pytest.importorskip("playwright.sync_api")


@pytest.fixture(scope="module")
def browser():
    # Each test still gets a new, non-persistent browser context and isolated localhost origin.
    with playwright.sync_playwright() as engine:
        instance = engine.chromium.launch()
        try:
            yield instance
        finally:
            instance.close()


@pytest.fixture
def local_page(browser, monkeypatch, tmp_path):
    monkeypatch.setattr(users, "_app_data_root", lambda: tmp_path.resolve())
    monkeypatch.setattr(studio, "_base", lambda: tmp_path.resolve() / "studio")
    monkeypatch.setattr(license, "increment_usage", lambda n: n)
    monkeypatch.setattr(license, "check_quota", lambda n: (True, ""))
    monkeypatch.setenv("PIXCULL_LANG", "zh_CN")
    folder = tmp_path.resolve() / "cards"
    folder.mkdir()
    for i in range(14):
        Image.new("RGB", (90, 70), (18 * i, 60, 80)).save(folder / f"{i:02}.jpg")
    errors = []
    with ReviewServer(("127.0.0.1", 0), _Handler) as server:
        server.daemon_threads = True
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        page = browser.new_page(viewport={"width": 1280, "height": 800}, locale="zh-CN")
        try:
            page.set_default_timeout(8000)
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.goto(f"http://127.0.0.1:{server.server_port}/")
            page.wait_for_selector("#openFolder")
            yield page, folder
            assert not errors
        finally:
            page.close()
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


def test_short_settings_and_import(local_page, stack_capacity):
    # Layout and successful handoff must not depend on accumulated host load.
    # The following test covers the exact same upload route under sustained load.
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


def test_short_import_sustained_load_retains_draft_and_manual_retry(local_page, monkeypatch):
    from pixcull.studio_resources import Budget

    page, folder = local_page
    now, load = [0], [3.5]
    gate = Budget(probe=lambda: (load[0], 1), clock=lambda: now[0])
    monkeypatch.setattr(studio, "budget", gate)
    page.set_viewport_size({"width": 1280, "height": 480})
    page.set_input_files("#files", sorted(folder.glob("*.jpg")))
    page.wait_for_selector("#frame0")
    gate.status(None)
    now[0] = 16
    page.click("#mainPick")
    page.fill("#count", "2")
    page.click("#apply")
    page.wait_for_selector("#pauseResources", timeout=30000)
    assert page.evaluate("job.draft.count===2 && !job.task && !job.applied")
    assert page.is_hidden("#handoff") and "系统负载" in page.inner_text("#status")
    page.press("#pauseResources", "Enter")
    page.wait_for_selector("#resourceAdvice:has-text('资源压力')")
    load[0] = 0.2
    now[0] += 18
    page.click("#thumbRefresh")
    page.wait_for_selector("#resourceAdvice:has-text('当前未触发')")
    assert page.is_hidden("#handoff") and page.evaluate("!job.task")
    page.click("#thumbDesk [data-close]")
    page.click("#mainPick")
    assert page.input_value("#count") == "2"
    page.press("#apply", "Enter")
    page.wait_for_selector("#handoff:visible", timeout=30000)
    assert "精选 2" in page.inner_text("#counts") and page.evaluate("!job.draft && job.applied")


def test_foreign_request_blocked(local_page):
    page, _ = local_page
    response = page.request.post(
        page.url + "studio/api",
        data={"action": "recent"},
        headers={"Origin": "https://example.invalid", "X-PixCull-Studio": "1"},
    )
    assert response.status == 403


def test_develop_multifilter_compare_assistant_and_delivery(local_page, stack_capacity):
    # This scenario needs a completed analysis before it checks reanalysis.
    # Sustained pressure and pause are exercised separately with controlled probes.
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
    page.click("#syncEdit")
    page.check("#syncFields input[value=crop]")
    page.wait_for_selector("#applySync:enabled")
    with page.expect_response(
        lambda r: (
            r.url.endswith("/studio/api") and r.request.post_data_json["action"] == "syncApply"
        )
    ):
        page.click("#applySync")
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


def test_external_review_and_changed_content(local_page):
    page, src = local_page
    final = src.parent / "retouched"
    final.mkdir()
    Image.new("RGB", (110, 80), (30, 65, 80)).save(final / "out.jpg")
    page.click("#verifyDelivery")
    for name, value in {
        "deliveryName": "Sample",
        "originalPath": src,
        "deliveryPath": final,
        "confirmed": "01.jpg",
        "mapping": "01.jpg → out.jpg",
    }.items():
        page.fill("#" + name, str(value))
    page.click("#deliveryForm .primary")
    page.wait_for_selector("#checkSummary:text('1 项待处理')")
    page.click("#matches button:text('查看三联')")
    page.wait_for_selector(".proofGrid img")
    assert page.locator(".proofGrid img").count() == 2
    page.click("#matches button:text('收起三联')")
    assert page.locator(".proofGrid img").count() == 0
    assert page.locator("#matches button:text('我已比对')").count() == 0
    page.click("#matches button:text('查看三联')")
    page.click("#matches button:text('我已比对')")
    page.wait_for_selector("#checkSummary:text('本次核对通过')")
    Image.new("RGB", (110, 80), "red").save(final / "out.jpg")
    page.click("#deliveryForm .primary")
    page.wait_for_selector("#matches p:text('版本或内容已变')")
    assert page.locator("#matches button:text('我已比对')").count() == 0


def test_ellipse_persist_and_tiff(local_page):
    page, folder = local_page
    page.click("#openFolder")
    page.fill("#path", str(folder))
    page.click("#local .primary")
    page.click("#frame0")
    page.click("#detailView")
    page.click("#brush summary")
    page.select_option("#maskTool", "dodge")
    page.evaluate("document.getElementById('big').decode()")
    box = page.locator("#big").bounding_box()
    page.mouse.move(box["x"] + 0.15 * box["width"], box["y"] + 0.1 * box["height"])
    page.mouse.down()
    page.mouse.move(box["x"] + 0.85 * box["width"], box["y"] + 0.9 * box["height"], steps=6)
    page.mouse.up()
    page.wait_for_selector("#maskCount:text('1')")
    page.wait_for_selector("#big[src^='blob:']")
    page.click("#saveEdit")
    page.wait_for_selector("#editStatus:text('当前已保存配方')")
    assert page.inner_text("#maskCount") == "1"
    page.click("#exportEdit")
    page.select_option("#format", "TIFF16")
    page.click("#writeOut")
    page.wait_for_selector("#destination:text('已输出 1 张')")
    page.click("#renderOut [data-close]")
    page.click("#maskUndo")
    assert page.inner_text("#maskCount") == "0"


def test_provider_consent_barge_in_and_stop(local_page, monkeypatch):
    from pixcull import studio_assistant

    page, _ = local_page
    probes = dict(studio_assistant.PROBES)
    monkeypatch.setattr(studio_assistant, "_query", lambda cfg, p: probes.get(p, "delivery"))
    monkeypatch.setattr(studio_assistant, "hear", lambda req: {"text": "核对成品"})
    page.click("#askPhoto")
    page.click("#setupModel")
    page.fill("#model", "test")
    page.fill("#endpoint", "https://example.org/v1")
    page.fill("#secret", "ephemeral")
    page.click("#testModel")
    page.click("#probeSend")
    page.wait_for_selector("#modelMode:text('个人模型')")
    page.fill("#promptText", "verificar entrega")
    page.click("#interpret")
    page.wait_for_selector("#answer:text('打开独立成品核对')")
    assert not page.locator("#finished").is_visible()
    assert "ephemeral" not in page.evaluate("JSON.stringify(localStorage)")
    page.evaluate("""() => {
      window.turns={stops:0,cancel:0,speak:0};
      const track={getSettings:()=>({echoCancellation:true}),stop(){turns.stops++}};
      navigator.mediaDevices.getUserMedia=async()=>({getTracks:()=>[track],getAudioTracks:()=>[track]});
      window.AudioContext=class {
        sampleRate=16000;
        resume(){}
        close(){}
        createMediaStreamSource(){return {connect(){}}}
        createScriptProcessor(){return window.processor={connect(){},disconnect(){}}}
      };
      Object.defineProperty(window,'speechSynthesis',{value:{
        getVoices:()=>[{localService:true,lang:'zh-CN'}],
        cancel:()=>turns.cancel++, speak:()=>turns.speak++
      }});
      window.SpeechSynthesisUtterance=class {};
      window.syllable=v=>processor.onaudioprocess({inputBuffer:{getChannelData:()=>new Float32Array(1024).fill(v)}});
    }""")
    page.click("#voice")
    page.wait_for_selector("#listening:text('正在听')")
    page.evaluate("async()=>{await syllable(.3);for(let i=0;i<8;i++)await syllable(0)}")
    page.wait_for_selector("#answer:text('打开独立成品核对')")
    assert page.evaluate("turns.speak") == 1
    page.evaluate("()=>{turns.cancel=0;return syllable(.4)}")
    assert page.evaluate("turns.cancel") == 1
    assert page.is_disabled("#execute")
    page.click("#copilot [data-close]")
    page.wait_for_selector("#copilot", state="hidden")
    # A dialog's close event runs after its open flag has been cleared.
    page.wait_for_function("() => turns.stops > 0")
    assert page.evaluate("turns.stops") == 1


def test_model_hub_search_switch_persistence_and_revocation(local_page, monkeypatch):
    from pixcull import studio_assistant as assistant
    from pixcull import studio_profiles as profiles

    p, _ = local_page
    fake = "synthetic-test-input"
    probes = []

    def query(cfg, prompt):
        probes.append(prompt)
        return dict(assistant.PROBES)[prompt]

    monkeypatch.setattr(assistant, "_query", query)
    monkeypatch.setattr(
        assistant,
        "models",
        lambda cfg: {"models": [f"model-{n}" for n in range(25)], "partial": False},
    )
    monkeypatch.setattr(profiles, "_vault", lambda: None)
    p.click("#modelHub")
    p.select_option("#vendor", "minimaxi")
    assert p.input_value("#wire") == "plain" and p.locator("#storeKey").is_disabled()
    p.fill("#secret", fake)
    p.select_option("#vendor", "gemini")
    assert p.input_value("#secret") == "" and p.input_value("#wire") == "gemini"
    for vendor, name in (("minimaxi", "first"), ("deepseek", "second")):
        p.click("#newModel")
        p.select_option("#vendor", vendor)
        p.fill("#secret", fake)
        p.click("#getModels")
        p.fill("#modelFilter", "MoDel-24")
        assert p.locator("#modelChoices option").count() == 2
        p.select_option("#modelChoices", "model-24")
        p.fill("#modelLabel", name)
        p.click("#saveModel")
        p.wait_for_selector("#probeState:text('不含密钥')")
        p.click("#checkOnly")
        p.click("#probeSend")
        p.wait_for_selector("#testScore:text('通过')")
    assert len(probes) == 8
    p.click("#modelList button:has-text('first')")
    assert p.input_value("#secret") == ""
    p.click("#testModel")
    p.wait_for_selector("#modelMode:text('个人模型')")
    p.click("#setupModel")
    p.click("#modelList button:has-text('second')")
    p.click("#testModel")
    p.wait_for_selector("#service", state="hidden")
    assert len(probes) == 8
    assert fake not in p.evaluate("JSON.stringify([localStorage,sessionStorage])")
    assert fake not in (studio._base() / "models.json").read_text()
    p.reload()
    p.set_viewport_size({"width": 390, "height": 844})
    p.click("#modelHub")
    p.wait_for_selector("#modelList button")
    assert p.locator("#modelList button").count() == 2 and p.input_value("#secret") == ""
    assert p.inner_text("#testScore") == "未检测"
    assert p.locator(".modelLayout").evaluate("el=>el.clientWidth>=el.scrollWidth")
    p.on("dialog", lambda dialog: dialog.accept())
    p.click("#dropModel")
    p.wait_for_selector("#probeState:text('已删除')")
    assert p.locator("#modelList button").count() == 1


def test_failed_model_never_activates(local_page, monkeypatch):
    from pixcull import studio_assistant as assistant

    p, _ = local_page
    monkeypatch.setattr(assistant, "_query", lambda cfg, p: "blur")
    p.click("#modelHub")
    p.select_option("#vendor", "ollama")
    p.fill("#model", "model")
    p.click("#testModel")
    p.wait_for_selector("#testScore:text('未通过')")
    assert "1 / 4" in p.inner_text("#testScore")
    assert p.locator("#service").is_visible()
    assert p.locator("#modelChecks [data-test=fail]").count() == 1
    assert not p.locator("#execute").is_enabled()


def test_original_hold_restores_preview_and_draft_follows_photo(local_page):
    page, folder = local_page
    page.click("#openFolder")
    page.fill("#path", str(folder))
    page.click("#local .primary")
    page.wait_for_selector("#frame0")
    page.click("#detailView")
    page.wait_for_selector("#big")
    initial = page.inner_text("#editStatus")
    page.keyboard.down("m")
    assert "/original/" in page.get_attribute("#big", "src")
    page.keyboard.up("m")
    assert page.inner_text("#editStatus") == initial
    page.locator("#edit-exposure").focus()
    page.keyboard.press("ArrowRight")
    page.wait_for_selector("#big[src^='blob:']")
    preview = page.get_attribute("#big", "src")
    page.locator("#edit-exposure").blur()
    page.keyboard.down("m")
    page.keyboard.up("m")
    assert page.get_attribute("#big", "src") == preview
    page.locator("#strip button").nth(1).click()
    assert float(page.input_value("#edit-exposure")) == 0
    page.locator("#strip button").first.click()
    assert float(page.input_value("#edit-exposure")) == 0.05
    page.wait_for_selector("#big[src^='blob:']")
    page.click("#saveEdit")
    page.wait_for_selector("#editStatus:text('当前已保存配方')")


def test_search_commands_and_narrow_actions(local_page):
    page, folder = local_page
    page.set_viewport_size({"width": 390, "height": 844})
    page.click("#openFolder")
    page.fill("#path", str(folder))
    page.click("#local .primary")
    page.wait_for_selector("#frame0")
    page.keyboard.press("Control+k")
    first = page.get_attribute("#command", "aria-activedescendant")
    page.keyboard.press("ArrowDown")
    assert first and page.get_attribute("#command", "aria-activedescendant") != first
    page.fill("#command", "挑图设置")
    page.keyboard.press("Enter")
    page.wait_for_selector("#settings[open]")
    assert page.locator("#apply").bounding_box()["y"] < 805
    page.keyboard.press("Escape")
    page.click("#multi")
    assert "14" in page.inner_text("#filterPreview")
    page.locator("#criteria input").first.check()
    assert "0 / 14" in page.inner_text("#filterPreview")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")


def _open_sequence(page, folder):
    page.click("#openFolder")
    page.fill("#path", str(folder))
    page.click("#local .primary")
    page.click("#frame0")


def _sequence(page, keys):
    page.evaluate(
        """keys => {
        for(const key of keys) document.body.dispatchEvent(
          new KeyboardEvent("keydown", {key, bubbles:true, cancelable:true}));
    }""",
        keys,
    )
    page.locator("#work[aria-busy=true]").wait_for(state="detached")


def test_rapid_verdict_navigation_reopen_and_undo(local_page):
    page, folder = local_page
    _open_sequence(page, folder)
    _sequence(page, "1j2j3j1j2j3")
    assert page.locator("#frame5.current").count() == 1
    page.keyboard.press("Control+z")
    page.locator("#frame5 .tag").wait_for(state="detached")
    page.click("#back")
    page.click("#resume")
    page.wait_for_selector("#frame5.current")
    for i, value in enumerate(["keep", "maybe", "cull", "keep", "maybe"]):
        assert page.locator(f"#frame{i} .tag").get_attribute("data-status") == value
    assert page.locator("#frame5 .tag").count() == 0


def test_conflict_stops_unconfirmed_commands(local_page):
    page, folder = local_page
    _open_sequence(page, folder)
    sent = []

    def conflict(route):
        if route.request.post_data_json.get("action") != "manual":
            return route.continue_()
        sent.append(route.request.post_data_json["indices"])
        route.fulfill(status=409, json={"error": "项目已在其他窗口更新，请重新打开"})

    page.route("**/studio/api", conflict)
    _sequence(page, "1j2j3")
    assert sent == [[0]]
    assert "3 项未确认" in page.inner_text("#saveFeedback")
    assert page.locator(".frame .tag[data-status]").count() == 0
    page.unroute("**/studio/api")
    page.keyboard.press("3")
    page.wait_for_selector("#frame2 .tag[data-status=cull]")
    assert page.locator(".frame .tag[data-status]").count() == 1


def test_pan_preserves_anchor_and_decision_keeps_preview(local_page):
    page, folder = local_page
    Image.new("RGB", (2400, 1800), "navy").save(folder / "00.jpg")
    _open_sequence(page, folder)
    page.emulate_media(reduced_motion="reduce")
    page.click("#detailView")
    page.evaluate("document.getElementById('big').decode()")
    box = page.locator("#big").bounding_box()
    x, y = box["x"] + box["width"] * 0.53, box["y"] + box["height"] * 0.48
    page.mouse.click(x, y)
    page.wait_for_selector("#stage.zoom")
    assert page.locator("#big").evaluate("el => !el.getAnimations().length")
    pos = "() => {let s=document.getElementById('stage');return [s.scrollLeft,s.scrollTop]}"
    left, top = page.evaluate(pos)
    page.mouse.move(x, y)
    page.mouse.down()
    page.mouse.move(x - 75, y - 45, steps=9)
    page.mouse.up()
    moved = page.evaluate(pos)
    assert moved == pytest.approx([left + 75, top + 45], abs=1)
    page.click("#info")
    page.click("#info")
    assert page.evaluate(pos) == pytest.approx(moved, abs=1)
    page.evaluate("window.testPhoto=document.getElementById('big')")
    page.keyboard.press("1")
    page.wait_for_selector('[data-v="keep"][aria-pressed="true"]', state="attached")
    assert page.locator("#stage.zoom #big").evaluate("el => el===window.testPhoto")
    assert page.evaluate(pos) == moved


def test_preset_shelf_keeps_one_editor_and_restores_focus(local_page):
    page, folder = local_page
    _open_sequence(page, folder)
    page.click("#detailView")
    page.wait_for_selector("#presets")
    page.click("#hidePresets")
    assert page.is_hidden("#presets")
    assert page.locator("#presetToggle:focus").count() == 1
    page.keyboard.press("Enter")
    page.locator("#styles button").nth(1).click()
    page.set_viewport_size({"width": 1100, "height": 800})
    page.wait_for_selector("#mobilePresets #presets", state="attached")
    page.click("#quickStyles")
    assert page.locator("#styles button").nth(1).get_attribute("aria-pressed") == "true"
    page.set_viewport_size({"width": 1280, "height": 800})
    page.wait_for_selector("#detail > #presets")
    assert page.locator("#styles").count() == 1
    assert page.locator("#styles button").nth(1).get_attribute("aria-pressed") == "true"


def test_touch_inspector_and_second_finger_during_synced_pan(local_page):
    desktop, folder = local_page
    for i in range(2):
        Image.new("RGB", (2400, 1800), (60, 70, 80)).save(folder / f"{i:02}.jpg")
    page = desktop.context.browser.new_page(
        viewport={"width": 390, "height": 844}, locale="zh-CN", is_mobile=True, has_touch=True
    )
    page.set_default_timeout(5500)
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(desktop.url)
    _open_sequence(page, folder)
    page.tap("#detailView")
    page.tap("#panelToggle")
    page.tap("#quickStyles")
    style = page.locator("#styles button").nth(1)
    style.tap()
    assert style.get_attribute("aria-pressed") == "true"
    page.tap("#closePanel")
    page.tap("#gridView")
    page.locator("#toolScroll").evaluate("el => el.scrollLeft = el.scrollWidth")
    assert page.evaluate("""() => {
        const panel = document.getElementById('panelToggle').getBoundingClientRect()
        const tools = document.getElementById('toolScroll').getBoundingClientRect()
        return panel.right <= tools.left && tools.right <= innerWidth
    }""")
    page.tap("#pickPair")
    page.tap("#pairZoom")
    panes = page.locator("#peers.actual .pane")
    page.wait_for_function("""() => [...document.querySelectorAll('#peers.actual .pane')]
        .filter(p => p.scrollWidth > p.clientWidth + 100).length === 2""")
    page.wait_for_timeout(250)
    box = panes.first.bounding_box()
    cdp = page.context.new_cdp_session(page)

    def touch(kind, *points):
        cdp.send(
            "Input.dispatchTouchEvent",
            {
                "type": "touch" + kind,
                "touchPoints": [
                    {"id": i, "x": box["x"] + box["width"] * x, "y": box["y"] + box["height"] / 2}
                    for i, x in enumerate(points)
                ],
            },
        )

    def offsets():
        return panes.evaluate_all("ps=>ps.map(p=>p.scrollLeft)")

    before = offsets()
    touch("Start", 0.65)
    touch("Move", 0.5)
    touch("Start", 0.5, 0.2)
    touch("Move", 0.35, 0.8)
    touch("Cancel")
    after = offsets()
    assert after[0] > before[0] + box["width"] * 0.2
    assert abs(after[0] - after[1]) <= 1
    assert page.locator(".pane.panning").count() == 0
    touch("Start", 0.35)
    touch("Move", 0.65)
    touch("End")
    assert offsets()[0] < after[0]
    assert not errors
    page.close()


def test_multilingual_plans_preserve_selection_and_require_review(local_page):
    p, folder = local_page
    p.click("#openFolder")
    p.fill("#path", str(folder))
    p.click("#local .primary")
    p.click("#frame0")
    p.keyboard.press("Shift+ArrowRight")
    p.click("#askPhoto")

    def preview(command):
        p.fill("#promptText", command)
        p.click("#interpret")
        return p.inner_text("#answer")

    for command in (
        "排除闭眼",
        "没有闭眼的照片",
        "show photos without closed eyes",
        "目つぶりを除く",
        "目つぶりのない写真",
    ):
        result = preview(command)
        assert "0 张" in result and "检测正常" in result
        assert p.is_enabled("#execute")
    for command in (
        "挑20张",
        "第9张调亮",
        "下午的闭眼",
        "调亮.3档",
        "只看2号机的过曝",
        "不要调亮",
        "Don't brighten",
        "不要排除闭眼",
        "brighten ID 4",
        "选 3 张或 4 张",
        "把那张调亮",
        "brighten family.jpg",
        "调亮 -0.5 档",
        "排除闭眼且过曝",
        "调亮所有照片并导出两套尺寸",
        "调暗 2.75 后删除",
        "导出两套 800 和 800",
        "compare 11",
        "export 1024x768",
        "show not blurry",
    ):
        preview(command)
        assert not p.is_enabled("#execute"), command
    for command in ("挑十二张", "pick 12 photos", "12枚を選ぶ"):
        assert "12 张" in preview(command)
        assert p.is_enabled("#execute")
    p.select_option("#planLanguage", "ja")
    assert "12 枚" in p.inner_text("#answer")
    assert not p.is_visible("#settings")
    p.click("#execute")
    p.wait_for_selector("#settings")
    assert p.input_value("#count") == "12"
    p.click("#settingsFoot [data-close]")
    p.click("#askPhoto")
    preview("导出两套尺寸")
    p.select_option("#planLanguage", "en")
    assert "2048 + 4096 px" in p.inner_text("#answer")
    assert not p.is_visible("#renderOut")
    p.click("#execute")
    p.wait_for_selector("#renderOut")
    assert p.input_value("#customSide") == "2048"
    assert p.input_value("#secondSide") == "4096"
    assert "2 张" in p.inner_text("#destination")
    p.click("#renderOut [data-close]")
    p.click("#askPhoto")
    preview("export 64 and 80 px")
    p.click("#execute")
    p.click("#writeOut")
    p.wait_for_selector("#destination:text('已输出两套')")
    assert p.locator("#variantPaths p").count() == 2
    assert "max-64px" in p.input_value("#deliveryPath")


def test_synthetic_vision_consent_and_command_limit(local_page, monkeypatch):
    from pixcull import studio_assistant, studio_models

    p, _ = local_page
    calls = []

    def recognize(cfg, system, prompt, schema, *, generated):
        import io

        calls.append(prompt)
        with Image.open(io.BytesIO(generated)) as im:
            return "right" if im.getpixel((195, 60))[0] > 128 else "left"

    monkeypatch.setattr(studio_models, "query", recognize)
    probes = dict(studio_assistant.PROBES)
    monkeypatch.setattr(studio_assistant, "_query", lambda cfg, p: probes.get(p, "delivery"))
    p.click("#askPhoto")
    p.click("#setupModel")
    p.select_option("#vendor", "ollama")
    p.fill("#model", "test")
    p.select_option("#modelRole", "vision")
    assert not p.is_visible("#testModel")
    p.click("#probeVision")
    p.click("#probeCancel")
    assert not calls
    p.click("#probeVision")
    p.click("#probeSend")
    p.wait_for_selector("#visionResult:text('2 / 2')")
    assert len(calls) == 2
    p.select_option("#modelRole", "commands")
    p.fill("#requestLimit", "1")
    p.click("#testModel")
    p.wait_for_selector("#modelMode:text('剩余 1 次')")
    p.fill("#promptText", "核对成品")
    p.click("#interpret")
    assert "剩余 1 次" in p.inner_text("#modelMode")
    p.fill("#promptText", "verificar entrega")
    p.click("#interpret")
    p.wait_for_selector("#modelMode:text('本机规则')")
    assert p.is_enabled("#execute")
    p.fill("#promptText", "核对成品")
    p.click("#interpret")
    assert p.is_enabled("#execute")


def test_taste_trials_skip_pause_export_and_forget(local_page):
    p, folder = local_page
    p.click("#openFolder")
    p.fill("#path", str(folder))
    p.click("#local .primary")
    p.click("#frame0")
    p.click("#tasteHub")
    assert p.is_disabled("#tasteStart")
    pairs = p.evaluate("""() => tastePairs([0,1,2,3,4,5,6,7,8], [
        {kind:'duplicate',indices:[0,1]},
        {kind:'burst',indices:[0,1,2,3,8]},
        {kind:'similar',indices:[4,5]},
        {kind:'similar',indices:[2,3,6,7]}], [{indices:[2,0]}])""")
    assert [sorted(item["indices"]) for item in pairs] == [[2, 3], [4, 5], [6, 7]]
    p.select_option("#tasteRole", "client")
    p.wait_for_function("() => !saving")
    p.click("#tasteToggle")
    p.wait_for_selector("#tasteStart:enabled")
    p.click("#tasteStart")
    p.click("#tasteSkip")
    p.wait_for_selector("#tasteStep:text('2 / 3')")
    p.click("#tasteCards button:enabled >> nth=0")
    p.wait_for_selector("#tasteStep:text('3 / 3')")
    p.click("#tasteSkip")
    assert "1 条" in p.inner_text("#tasteSummary")
    p.click("#tasteToggle")
    p.wait_for_selector("#tasteToggle:text('开启记录')")
    with p.expect_download() as result:
        p.click("#tasteExport")
    report = json.loads(result.value.path().read_text())
    assert len(report["roles"]["client"]["comparisons"]) == 1
    assert not report["roles"]["client"]["decisions"]
    assert not p.locator(".frame .tag[data-status]").count()
    p.once("dialog", lambda d: d.accept())
    p.click("#tasteForget")
    p.wait_for_selector("#tasteSummary:text('0 条')")
    assert p.is_disabled("#tasteExport")


def test_warm_and_export_two_separate_confirmations(local_page):
    p, folder = local_page
    p.click("#openFolder")
    p.fill("#path", str(folder))
    p.click("#local .primary")
    p.click("#frame0")
    p.keyboard.press("Shift+ArrowRight")

    def begin(command):
        p.click("#askPhoto")
        p.fill("#promptText", command)
        p.click("#interpret")
        assert "2048 + 4096" in p.inner_text("#answer")
        p.click("#execute")
        p.wait_for_selector("#applySync:enabled")
        assert p.locator("#syncFields input").count() == 1
        assert p.is_disabled("#syncFields input")
        assert not p.is_visible("#renderOut")

    begin("暖一点、导出两套尺寸")
    p.click("#recipeSync [data-close] >> nth=1")
    assert p.evaluate("job.revision") == 0
    begin("warmer and export two sizes")
    p.click("#applySync")
    p.wait_for_selector("#renderOut")
    assert p.input_value("#secondSide") == "4096"
    assert p.evaluate("job.rows.slice(0,2).every(r => r.recipe.temperature===15)")
    p.click("#renderOut [data-close]")
    assert not list(studio._base().glob("*/sizes-*"))
    p.click("#askPhoto")
    assert "已应用" in p.inner_text("#stepReceipt")
    assert "未输出" in p.inner_text("#stepReceipt")
    p.click("#resumeOutput")
    p.wait_for_selector("#renderOut")
    assert p.input_value("#secondSide") == "4096"
    assert p.evaluate("job.revision") == 1
    p.keyboard.press("Escape")
    assert not list(studio._base().glob("*/sizes-*"))
    p.click("#undo")
    p.wait_for_function("() => job.revision === 2")
    assert p.evaluate("job.rows.every(r => !r.recipe.temperature)")
    p.click("#askPhoto")
    assert not p.is_visible("#stepReceipt")
    p.click("#copilot [data-close]")
    begin("暖かくして2サイズで書き出す")
    p.click("#applySync")
    p.click("#writeOut")
    p.wait_for_selector("#destination:has-text('已输出两套')")
    assert "待核对" in p.inner_text("#outputReceipt")
    p.click("#renderOut [data-close]")
    p.click("#askPhoto")
    assert "已输出两套" in p.inner_text("#stepReceipt") and not p.is_visible("#resumeOutput")


def test_touch_preference_and_two_stage_output(local_page):
    desktop, folder = local_page
    page = desktop.context.browser.new_page(
        viewport={"width": 390, "height": 844}, locale="zh-CN", is_mobile=True, has_touch=True
    )
    page.set_default_timeout(5500)
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))

    def fits(panel):
        assert page.locator(panel).evaluate("d => d.scrollWidth <= d.clientWidth + 1"), panel

    try:
        page.goto(desktop.url)
        _open_sequence(page, folder)
        page.tap("#panelToggle")
        page.tap("#tasteHub")
        page.tap("#tasteToggle")
        page.tap("#tasteStart")
        page.wait_for_selector("#tasteCards button:enabled")
        fits("#tasteSheet")
        page.tap("#tasteSkip")
        page.tap("#tasteSheet [data-close]")
        page.tap("#closePanel")
        page.tap("#askPhoto")
        page.fill("#promptText", "暖一点、导出两套尺寸")
        page.tap("#interpret")
        fits("#copilot")
        for selector in ("#planLanguage", "#execute", "#interpret"):
            assert page.locator(selector).bounding_box()["height"] >= 43.9
        page.tap("#execute")
        page.wait_for_selector("#applySync:enabled")
        page.set_viewport_size({"width": 320, "height": 748})
        fits("#recipeSync")
        assert page.locator("#syncStats").evaluate(
            """e=>e.getBoundingClientRect().bottom<=document.querySelector(
              '#recipeSync .end').getBoundingClientRect().top+1"""
        )
        page.set_viewport_size({"width": 390, "height": 844})
        page.tap("#applySync")
        page.wait_for_selector("#renderOut")
        fits("#renderOut")
        assert page.input_value("#secondSide") == "4096"
        page.tap("#renderOut [data-close]")
        assert not errors
    finally:
        page.close()


def test_rank_rule_editor_is_local_reversible_and_explicit(local_page):
    p, folder = local_page
    _open_sequence(p, folder)
    p.keyboard.press("Shift+ArrowRight")
    p.click("#tasteHub")
    p.click("#styleEditor summary")
    p.select_option("#styleScope", "group")
    p.wait_for_selector("#styleSave:enabled")
    p.focus("#style-laugh")
    p.keyboard.press("ArrowRight")
    p.click("#styleSave")
    p.wait_for_selector("#styleRestore:enabled")
    p.click("#stylePreview")
    p.wait_for_selector(".pcCompare img")
    assert p.locator(".pcCompare img").count() == 2
    p.click("#styleRestore")
    p.wait_for_function("() => document.getElementById('style-laugh').value==='0'")
    p.select_option("#styleScope", "personal")
    p.wait_for_selector("#styleSave:enabled")
    p.once("dialog", lambda d: d.dismiss())
    p.click("#styleSave")
    assert p.is_disabled("#styleClear")
    assert p.evaluate("job.revision") == 0


def test_brief_locks_swap_preview_and_staged_export(local_page):
    p, folder = local_page
    _open_sequence(p, folder)
    p.click("#openBrief")
    p.fill("#briefText", "敬茶 1张\n禁发 后台")
    p.fill("#briefLimit", "2")
    p.click("#briefParse")
    p.click("#briefPhotos [data-photo='0']")
    p.locator("#briefRows button").nth(1).click()
    p.click("#briefPhotos [data-photo='2']")
    p.click("#briefPlan")
    p.wait_for_selector("#briefResult")
    assert "敬茶" in p.inner_text("#briefLedger")
    p.select_option("#briefOut", "0")
    p.select_option("#briefIn", "3")
    p.click("#briefSwap")
    p.wait_for_selector("#briefStatus:text('尚缺')")
    assert p.is_disabled("#briefApply")
    p.click("#briefPlan")
    p.select_option("#briefOut", "1")
    p.select_option("#briefIn", "3")
    p.click("#briefSwap")
    p.wait_for_selector("#briefCompare figure")
    assert p.locator("#briefCompare figure").count() == 2
    p.once("dialog", lambda d: d.accept())
    p.click("#briefApply")
    p.wait_for_selector("#briefSheet", state="hidden")
    assert p.evaluate("job.brief.indices") == [0, 3]
    p.click("#openBrief")
    p.click("#briefResume")
    p.click("#writeOut")
    p.wait_for_selector("#destination:text('已输出 2 张')")
    assert p.input_value("#confirmed").splitlines() == ["00.jpg", "03.jpg"]
    p.click("#renderOut [data-close]")
    p.click("#undo")
    p.wait_for_function("() => job.revision===2")
    assert p.evaluate("job.brief") is None


def test_counts_correction_position_and_interruption(local_page, monkeypatch):
    p, folder = local_page
    for i in range(14, 24):
        Image.new("RGB", (140, 80), (i, 50, 90)).save(folder / f"{i}.jpg")
    _open_sequence(p, folder)
    p.click("#askPhoto")
    for utterance in ("不是十二张，是二十张", "Twenty, not twelve", "12枚じゃなくて20枚にして"):
        p.fill("#promptText", utterance)
        p.click("#interpret")
        assert "20 张" in p.inner_text("#answer")
        assert not p.is_visible("#settings")
    p.fill("#promptText", "把这张改成待定非")
    p.click("#interpret")
    assert p.is_disabled("#execute")
    p.click("#copilot [data-close]")
    p.click("#pickPair")
    p.click("#pairAsk")
    p.fill("#promptText", "锁定右边那张")
    p.click("#interpret")
    assert "01.jpg" in p.inner_text("#answer")
    p.evaluate("()=>{const stale=document.querySelector('#execute').onclick;stepPair(1);stale()}")
    assert p.is_disabled("#execute") and p.is_hidden("#planTargets")
    assert p.evaluate("job.revision") == 0
    p.click("#copilot [data-close]")
    p.click("#pairAsk")
    p.fill("#promptText", "Lock the one on the right")
    p.click("#interpret")
    assert "03.jpg" in p.inner_text("#answer")
    p.click("#execute")
    p.wait_for_selector("#compare", state="hidden")
    assert p.evaluate("job.rows[3].manual") == "keep"


_SIMULATED_AUDIO = """echo => {
    window.inputTrack = {
      enabled: true, stops: 0,
      stop() {this.stops++; this.enabled=false},
      getSettings:()=>({echoCancellation:echo})
    };
    window.testStream = {getTracks:()=>[inputTrack],getAudioTracks:()=>[inputTrack]};
    navigator.mediaDevices.getUserMedia=async(opts)=>{window.audioOptionsUsed=opts.audio;return testStream};
    window.AudioContext=class {
      sampleRate=16000; resume(){} close(){}
      createScriptProcessor(){return window.testProc={connect(){},disconnect(){}}}
      createMediaStreamSource(){return {connect(){}}}
    };
    window.feed=async(x,n)=>{for(let i=0;i<n;i++)
      await testProc.onaudioprocess({inputBuffer:{getChannelData:()=>new Float32Array(1024).fill(x)}})};
    Object.defineProperty(window,'speechSynthesis',{value:{
      getVoices:()=>[{localService:true,lang:'zh-CN'}],
      cancel(){},speak(item){window.lastSpeech=item;item.onstart?.()}
    }});
    window.SpeechSynthesisUtterance=class {};
}"""


def _audio_sandbox(p, rate=16000):
    # Guard before calling a voice control. Never delegate to a real device.
    p.evaluate("""()=>Object.defineProperty(navigator,'mediaDevices',{value:{
      synthetic:true, enumerateDevices:async()=>['first','second'].map(id=>({
        kind:'audioinput',deviceId:id,label:'Studio '+id}))
    }})""")
    p.evaluate(_SIMULATED_AUDIO, True)
    p.evaluate(
        """rate=>{
      const Base=window.AudioContext;
      window.AudioContext=class extends Base {sampleRate=rate};
      window.at=1;
      window.sendFrame=async(value, size=1024, drift=0)=>{
        const playbackTime=window.at;
        window.at+=size/rate*(1+drift);
        await testProc.onaudioprocess({playbackTime,inputBuffer:{
          getChannelData:()=>new Float32Array(size).fill(value)}});
      };
      window.batch=async(value,n,size,drift=0)=>{
        for(let i=0;i<n;i++) await sendFrame(value,size,drift)
      };
    }""",
        rate,
    )
    assert p.evaluate("navigator.mediaDevices.synthetic")


@pytest.mark.parametrize("rate", [16000, 44100, 48000])
def test_capture_resamples_without_clock_slip_or_merging_gaps(local_page, monkeypatch, rate):
    import base64
    import struct

    from pixcull import studio_assistant

    p, _ = local_page
    packets = []

    def recognize(req):
        packets.append(base64.b64decode(req["pcm"]))
        return {"text": "核对成品"}

    monkeypatch.setattr(studio_assistant, "hear", recognize)
    _audio_sandbox(p, rate)
    p.click("#askPhoto")
    p.evaluate("document.getElementById('readVoice').checked=false")
    p.click("#voice")
    p.wait_for_selector("#listening:text('正在听')", timeout=2500)
    p.evaluate("r=>batch(0,100,r/100,0.0005)", rate)
    assert p.inner_text("#captureClock") == "00:01"
    p.evaluate("r=>batch(.6,25,r/100)", rate)
    p.evaluate("window.at+=.5")
    p.evaluate("r=>batch(.3,15,r/100)", rate)
    p.evaluate("r=>batch(0,70,r/100)", rate)
    assert not packets and p.is_disabled("#execute")
    assert "间断" in p.inner_text("#voiceIssue")
    p.evaluate("r=>batch(.15,20,r/100)", rate)
    p.evaluate("r=>batch(0,70,r/100)", rate)
    assert len(packets) == 1 and len(packets[0]) % 2048 == 0
    peak = max(sample[0] for sample in struct.iter_unpack("<h", packets[0]))
    assert 4800 <= peak <= 5000
    assert p.is_enabled("#execute") and p.is_hidden("#voiceIssue")
    p.click("#voice")
    assert p.inner_text("#captureClock") == "00:00"


def test_switch_audio_source_drops_previous_transcript_and_waits_for_consent(local_page):
    p, _ = local_page
    _audio_sandbox(p)
    p.click("#askPhoto")
    p.click("#audioOptions summary")
    p.click("#listDevices")
    p.select_option("#inputDevice", "first")
    p.click("#voice")
    p.wait_for_selector("#listening:text('正在听')")
    p.evaluate("""()=>{const original=api;
      api=(action,req)=>action==='hear'?new Promise(resolve=>window.oldFinal=resolve):original(action,req);
      window.oldTrack=inputTrack;
      testStream.getTracks=testStream.getAudioTracks=()=>[oldTrack];
      window.oldCallback=testProc.onaudioprocess;
    }""")
    p.evaluate("async()=>{await feed(.4,4); void feed(0,8)}")
    p.wait_for_selector("#voiceWait span:text('识别中')")
    assert p.is_enabled("#voiceKeyboard")
    assert p.is_enabled("#inputDevice")
    p.select_option("#inputDevice", "second")
    assert p.is_visible("#switchInput") and p.evaluate("oldTrack.stops===0")
    p.evaluate("""()=>{window.inputTrack={...oldTrack,stops:0};
    window.testStream={getTracks:()=>[inputTrack],getAudioTracks:()=>[inputTrack]};
    navigator.mediaDevices.getUserMedia=opts=>new Promise(r=>{
      window.wantedMic=opts.audio.deviceId.exact;window.grantNext=r;
    })}""")
    p.click("#switchInput")
    assert p.evaluate("oldTrack.stops===1 && wantedMic==='second'")
    p.evaluate("()=>{oldFinal({text:'核对成品'});grantNext(testStream)}")
    p.wait_for_selector("#listening:text('正在听')")
    assert not p.input_value("#promptText") and p.is_disabled("#execute")
    p.evaluate("()=>oldCallback({})")
    assert p.is_hidden("#switchInput") and p.evaluate("inputTrack.stops===0")
    p.evaluate("()=>{inputTrack.muted=true; inputTrack.onmute()}")
    assert not p.evaluate("inputTrack.enabled") and p.is_disabled("#listenPause")
    p.evaluate("()=>{inputTrack.muted=false; inputTrack.onunmute()}")
    assert p.is_enabled("#listenPause") and not p.evaluate("inputTrack.enabled")
    p.click("#listenPause")
    assert p.evaluate("inputTrack.enabled")
    p.click("#listenPause")
    p.select_option("#inputDevice", "first")
    p.click("#switchInput")
    assert p.evaluate("inputTrack.stops===1 && !voiceSession && wantedMic==='second'")
    assert "重新开启" in p.inner_text("#listening")


def test_late_partial_cannot_replace_new_caption_or_final_preview(local_page):
    p, folder = local_page
    _open_sequence(p, folder)
    _audio_sandbox(p)
    p.click("#askPhoto")
    p.click("#voice")
    p.wait_for_selector("#listening:text('正在听')")
    p.evaluate("""()=>{
      const original=api;window.captions=[];
      api=(a,q)=>a!=='hear'?original(a,q):q.partial?
        new Promise(resolve=>captions.push(resolve)):Promise.resolve({text:'挑十二张'});
    }""")
    p.evaluate("()=>feed(.4,32)")
    p.click("#listenPause")
    p.click("#listenPause")
    p.evaluate("()=>feed(.3,32)")
    assert p.evaluate("captions.length") == 2
    p.evaluate("()=>captions[1]({text:'二十张'})")
    assert "二十" in p.inner_text("#partialSpeech") and p.is_disabled("#execute")
    p.evaluate("()=>captions[0]({text:'九张'})")
    assert "二十" in p.inner_text("#partialSpeech")
    p.evaluate("()=>feed(0,8)")
    assert "12 张" in p.inner_text("#answer") and not p.inner_text("#partialSpeech")
    assert p.evaluate("job.revision") == 0


def test_spoken_corrections_and_mixed_languages_require_preview(local_page, monkeypatch):
    from pixcull import studio_assistant

    p, folder = local_page
    for i in range(14, 24):
        (folder / f"{i}.jpg").write_bytes((folder / "00.jpg").read_bytes())
    _open_sequence(p, folder)
    _audio_sandbox(p)
    issued = []

    def mock(req):
        issued.append(req.get("speechLanguage"))
        return {"text": reply}

    monkeypatch.setattr(studio_assistant, "hear", mock)
    original = studio.command
    monkeypatch.setattr(
        studio,
        "command",
        lambda r: {"whisper": True} if r["action"] == "voiceLanguages" else original(r),
    )
    p.click("#askPhoto")
    p.click("#audioOptions summary")
    p.wait_for_selector("#speechLanguage:enabled", timeout=2000)
    p.uncheck("#readVoice")
    for lang, reply, count in (
        ("zh", "挑十二张不对改成二十张", 20),
        ("zh", "挑二十张，不对，改为十二张。", 12),
        ("ja", "12枚じゃなくて、20枚にして。", 20),
        ("mixed", "Pick，十二张。", 12),
        ("mixed", "Select，二十张。", 20),
        ("en", "Pick twelve photos.", 12),
    ):
        p.select_option("#speechLanguage", lang)
        p.click("#voice")
        p.wait_for_selector("#listening:text('正在听')")
        assert p.is_disabled("#speechLanguage")
        p.evaluate("async()=>{await feed(.25,5);await feed(0,8)}")
        assert issued[-1] == lang and f"{count} 张" in p.inner_text("#answer"), reply
        assert p.is_enabled("#execute") and p.is_hidden("#settings")
        p.click("#voice")
        assert p.is_disabled("#execute") and not p.input_value("#promptText")
    for phrase in [
        "挑十二张不对改成二十张然后导出",
        "十二枚じゃなくて、二十枚にして削除",
        "select,12张或20张",
        "十二张不对",
        "挑十二张不对改为三十张",
    ]:
        p.fill("#promptText", phrase)
        p.click("#interpret")
        assert p.is_disabled("#execute"), phrase
    assert p.evaluate("job.revision") == 0


def test_voice_does_not_preview_truncated_command_or_post_gap_reply(local_page):
    p, _ = local_page
    _audio_sandbox(p)
    p.click("#askPhoto")
    p.click("#voice")
    p.wait_for_selector("#listening:text('正在听')")
    p.evaluate("""()=>{
      const original=api;window.finals=0;
      api=(a,q)=>a!=='hear'?original(a,q):q.partial?
        Promise.resolve({text:'导出'}):new Promise(resolve=>{window.finals++;window.sendFinal=resolve;setTimeout(()=>resolve({text:''}),3000)});
    }""")
    p.evaluate("()=>batch(.5,185,1024)")
    p.evaluate("()=>batch(0,10,1024)")
    assert p.evaluate("finals") == 0 and p.is_disabled("#execute")
    assert "过长" in p.inner_text("#voiceIssue") and not p.inner_text("#partialSpeech")
    p.evaluate("async()=>{await batch(.2,5,1024);void batch(0,8,1024)}")
    p.wait_for_selector("#voiceWait span:text('识别中')", timeout=2000)
    assert p.is_enabled("#voiceKeyboard")
    p.evaluate("async()=>{window.at+=.32;await sendFrame(0);sendFinal({text:'核对成品'})}")
    assert p.evaluate("finals") == 1
    assert p.is_disabled("#execute") and not p.input_value("#promptText")
    assert "间断" in p.inner_text("#voiceIssue")
    p.click("#listenPause")
    assert p.is_hidden("#voiceIssue")
    p.click("#listenPause")
    assert p.is_hidden("#voiceIssue") and p.evaluate("inputTrack.enabled")


def test_voice_language_capability_error_and_disappearing_source(local_page):
    p, _ = local_page
    _audio_sandbox(p)
    p.click("#askPhoto")
    p.evaluate("""()=>{
      const original=api;
      api=(a,q)=>a==='voiceLanguages'?Promise.reject(new Error('offline')):original(a,q);
    }""")
    p.click("#audioOptions summary")
    p.wait_for_selector("#speechNote:text('重试')")
    assert p.is_disabled("#speechLanguage") and p.is_enabled("#voice")
    p.click("#listDevices")
    p.select_option("#inputDevice", "first")
    p.click("#voice")
    p.wait_for_selector("#listening:text('正在听')")
    p.evaluate("()=>{navigator.mediaDevices.enumerateDevices=async()=>[]}")
    p.click("#listDevices")
    p.wait_for_selector("#listening:text('麦克风已断开')")
    assert p.evaluate("inputTrack.stops===1&&!voiceSession")
    assert p.is_disabled("#execute") and p.is_enabled("#inputDevice")


def test_voice_preparation_incremental_then_full_recheck(local_page, monkeypatch):
    from pixcull import studio_assistant, studio_voice

    p, folder = local_page
    _open_sequence(p, folder)
    _audio_sandbox(p)
    chunks = []

    class Online:
        def generate(self, **kw):
            chunks.append(len(kw["input"]))
            return [{"text": "二十" if len(chunks) == 1 else "张"}]

    class Offline:
        def generate(self, **kw):
            assert len(kw["input"]) == 28 * 1024
            return [{"text": "不是二十张是十二张"}]

    from pixcull import studio_recognizer

    monkeypatch.setattr(studio_assistant, "_voice", lambda: Offline())
    monkeypatch.setattr(
        studio_recognizer.chinese,
        "transcribe",
        lambda samples, **opts: {"text": studio_recognizer._mandarin(samples, opts, True)},
    )
    monkeypatch.setattr(studio_voice, "online_model", lambda: Online())
    p.click("#askPhoto")
    p.click("#audioOptions summary")
    p.click("#prepareVoice", timeout=2000)
    p.wait_for_selector("#prepareStatus:text('增量字幕')")
    assert p.evaluate("typeof audioOptionsUsed==='undefined'")
    p.click("#voice")
    p.wait_for_selector("#listening:text('正在听')")
    p.evaluate("()=>feed(.5,10)")
    p.wait_for_selector("#partialSpeech:text('二十')")
    assert p.is_disabled("#execute") and not p.input_value("#promptText")
    p.evaluate("()=>feed(.5,10)")
    p.wait_for_selector("#partialSpeech:text('二十张')")
    assert chunks == [10240, 10240]
    p.evaluate("()=>feed(0,8)")
    assert "12 张" in p.inner_text("#answer") and p.is_enabled("#execute")
    assert not p.inner_text("#partialSpeech")
    assert p.evaluate("job.revision===0")


def test_voice_prepare_retry_and_typing_cancels_queued_speech(local_page):
    p, _ = local_page
    _audio_sandbox(p)
    p.click("#askPhoto")
    p.click("#audioOptions summary")
    p.evaluate("""()=>{
      const original=api;window.cancelled=[];window.tries=0;
      api=(a,q)=>a==='voicePrepare'?
        (++tries===1?Promise.reject(Error('本机加载失败')):Promise.resolve({ready:true,streaming:false})):
        a==='hear'?new Promise(r=>{window.resolveOld=r;window.oldId=q.voiceTurn}):
        a==='voiceCancel'?Promise.resolve(cancelled.push(q.voiceTurn)):original(a,q);
    }""")
    p.click("#prepareVoice", timeout=2000)
    p.wait_for_selector("#prepareStatus:text('失败')")
    p.click("#prepareVoice")
    p.wait_for_selector("#prepareStatus:text('已就绪')")
    p.fill("#promptText", "核对成品")
    p.click("#voice")
    p.wait_for_selector("#listening:text('正在听')")
    p.evaluate("async()=>{await feed(.3,5);void feed(0,8)}")
    p.wait_for_selector("#voiceWait:visible")
    p.click("#voiceKeyboard")
    assert p.evaluate("inputTrack.stops===1 && cancelled.includes(oldId) && !voiceSession")
    assert p.evaluate("document.activeElement.id") == "promptText"
    p.evaluate("()=>resolveOld({text:'导出'})")
    assert p.input_value("#promptText") == "核对成品" and p.is_disabled("#execute")
    p.press("#promptText", "Enter")
    p.wait_for_selector("#answer:text('打开独立成品核对')")
    p.click("#voice")
    p.wait_for_selector("#listening:text('正在听')")
    p.evaluate("async()=>{await feed(.3,5);void feed(0,8)}")
    p.wait_for_selector("#voiceWait:visible")
    p.fill("#promptText", "打开拍摄清单")
    p.evaluate("()=>resolveOld({text:'导出'})")
    assert p.evaluate("!inputTrack.enabled && cancelled.includes(oldId)")
    assert p.input_value("#promptText") == "打开拍摄清单" and p.is_hidden("#voiceWait")


def test_voice_while_analysis_rejects_old_confirmation_after_finish(local_page, monkeypatch):
    from pixcull import studio_assistant
    from pixcull.studio_resources import Budget

    # This interleaving requires an active measurement. Cold preparation and
    # a pressure pause can both prevent it from starting, and have separate tests.
    studio._prepare_detector()
    monkeypatch.setattr(studio, "budget", Budget(probe=lambda: (0, 1)))
    p, folder = local_page
    _open_sequence(p, folder)
    _audio_sandbox(p)
    entered, allow = threading.Event(), threading.Event()
    original = studio._measurement

    def delayed(source):
        entered.set()
        assert allow.wait(25)
        return original(source)

    replies = iter(["挑十二张", "不是十二张是六张"])
    monkeypatch.setattr(studio, "_measurement", delayed)
    monkeypatch.setattr(studio_assistant, "hear", lambda req: {"text": next(replies)})
    p.click("#mainPick")
    p.fill("#count", "4")
    p.click("#apply")
    try:
        assert entered.wait(6)
        p.click("#askPhoto")
        p.wait_for_selector("#assistantProgress:visible", timeout=2500)
        p.click("#voice")
        p.wait_for_selector("#listening:text('正在听')")
        for n in (12, 6):
            p.evaluate("async()=>{await feed(.4,5);await feed(0,8)}")
            assert f"{n} 张" in p.inner_text("#answer")
            assert p.is_disabled("#execute")
    finally:
        allow.set()
    p.wait_for_selector("#answer:text('检测已结束')", timeout=30000)
    assert p.is_disabled("#execute") and p.is_hidden("#settings")
    assert p.evaluate("job.settings.count===4 && !job.task")
    p.click("#interpret")
    p.wait_for_selector("#execute:enabled")
    assert "6 张" in p.inner_text("#answer")
    p.click("#execute")
    p.wait_for_selector("#settings:visible")
    assert p.input_value("#count") == "6" and p.evaluate("job.settings.count") == 4


def test_voice_permission_failure_and_late_grant_preserve_keyboard(local_page):
    p, _ = local_page
    p.click("#askPhoto")
    p.fill("#promptText", "核对成品")
    p.evaluate("""()=>{navigator.mediaDevices.getUserMedia=async()=>{
       throw new DOMException('denied','NotAllowedError')}}""")
    p.click("#voice")
    p.wait_for_selector("#listening:text('未获麦克风权限')", timeout=2000)
    assert p.input_value("#promptText") == "核对成品" and p.is_enabled("#inputDevice")
    p.press("#promptText", "Enter")
    p.wait_for_selector("#answer:text('打开独立成品核对')")
    p.evaluate(_SIMULATED_AUDIO, True)
    p.evaluate("()=>{navigator.mediaDevices.getUserMedia=()=>new Promise(r=>window.grant=r)}")
    p.click("#voice")
    p.wait_for_selector("#listening:text('等待')")
    p.click("#voice")
    p.evaluate("()=>grant(testStream)")
    p.wait_for_function("inputTrack.stops===1")
    assert p.input_value("#promptText") == "核对成品" and p.is_disabled("#listenPause")
    assert p.evaluate("typeof testProc==='undefined'")


def test_voice_draft_is_local_and_discarded_before_project_load(local_page, monkeypatch):
    from pixcull import studio_assistant

    p, folder = local_page
    _open_sequence(p, folder)
    heard = "coriander evergreen willow"
    monkeypatch.setattr(studio_assistant, "hear", lambda req: {"text": heard})
    calls = []
    monkeypatch.setattr(
        studio_assistant, "translate", lambda *a: calls.append(1) or {"command": ""}
    )
    p.click("#askPhoto")
    p.evaluate(_SIMULATED_AUDIO, True)
    p.evaluate("()=>{provider='mock-local-only'}")
    p.click("#voice")
    p.wait_for_selector("#listening:text('正在听')")
    p.evaluate("async()=>{await feed(.4,6);await feed(0,8)}")
    assert "语音仅在本机" in p.inner_text("#answer")
    assert not calls and p.input_value("#promptText") == heard
    p.press("#promptText", "End")
    p.keyboard.type("!")
    p.press("#promptText", "Enter")
    assert not calls and p.is_disabled("#execute")
    p.evaluate("""()=>{
      const base=api;
      api=(action,opts)=>action==='open'?new Promise(r=>window.returnLoad=r):base(action,opts);
      void openProject('another');
    }""")
    assert p.evaluate("inputTrack.stops===1 && !voiceSession")
    assert not p.input_value("#promptText") and not p.inner_text("#partialSpeech")
    assert heard not in p.evaluate("JSON.stringify([localStorage,sessionStorage])")
    assert p.evaluate("job.revision") == 0


def test_voice_echo_guard_independent_clocks_pause_and_unplug(local_page, monkeypatch):
    from pixcull import studio_assistant

    p, _ = local_page
    heard = []
    monkeypatch.setattr(
        studio_assistant, "hear", lambda req: heard.append(1) or {"text": "核对成品"}
    )
    p.click("#askPhoto")
    p.fill("#promptText", "只看未标记")
    p.evaluate(_SIMULATED_AUDIO, False)
    p.click("#voice")
    p.wait_for_selector("#listening:text('正在听')")
    assert p.evaluate("audioOptionsUsed.echoCancellation")
    p.evaluate("async()=>{await feed(0,16);await feed(.4,4);await feed(0,8)}")
    assert p.inner_text("#captureClock") == "00:01"
    p.wait_for_selector("#echoState:text('朗读时暂停收音')", timeout=2000)
    p.evaluate("async()=>{await feed(.3,36);await feed(0,8)}")
    p.wait_for_selector("#speechClock:text('00:01')", timeout=3500)
    assert p.inner_text("#captureClock") == "00:01" and heard == [1]
    p.click("#listenPause")
    assert p.evaluate("!inputTrack.enabled") and p.is_enabled("#stopRead")
    p.evaluate("()=>lastSpeech.onend()")
    p.click("#listenPause")
    assert p.evaluate("inputTrack.enabled")
    p.evaluate("()=>inputTrack.onended()")
    p.wait_for_selector("#listening:text('麦克风已断开')")
    assert p.is_enabled("#listDevices") and p.input_value("#promptText") == "只看未标记"
    assert p.is_disabled("#execute") and p.is_disabled("#listenPause")
    assert p.evaluate("inputTrack.stops===1") and heard == [1]


def test_voice_partial_pause_stop_no_writes(local_page, monkeypatch):
    from pixcull import studio_assistant

    p, folder = local_page
    calls = []

    def recognize(req):
        calls.append(bool(req.get("partial")))
        return {"text": "导出两套尺寸" if req.get("partial") else "停止"}

    monkeypatch.setattr(studio_assistant, "hear", recognize)
    _open_sequence(p, folder)
    p.click("#askPhoto")
    p.evaluate("""()=>{
      window.track={enabled:true,stop(){this.enabled=false}};
      navigator.mediaDevices.getUserMedia=async()=>({getTracks:()=>[track],getAudioTracks:()=>[track]});
      window.AudioContext=class{
        sampleRate=16000; resume(){} close(){}
        createScriptProcessor(){return window.proc={connect(){},disconnect(){}}}
        createMediaStreamSource(){return {connect(){}}}
      };
      window.emit=async(x,n)=>{for(let i=0;i<n;i++)await proc.onaudioprocess({inputBuffer:{getChannelData:()=>new Float32Array(1024).fill(x)}})};
    }""")
    p.click("#voice")
    p.click("#audioOptions summary")
    p.click("#listenPause")
    p.evaluate("()=>emit(.5,33)")
    assert not calls and not p.evaluate("track.enabled")
    p.click("#listenPause")
    p.evaluate("()=>emit(.5,32)")
    p.wait_for_selector("#partialSpeech:text('导出')")
    assert p.is_disabled("#execute") and not p.is_visible("#renderOut")
    p.evaluate("()=>emit(0,8)")
    p.wait_for_selector("#answer:text('语音已停止')")
    assert not p.evaluate("track.enabled") and p.evaluate("job.revision") == 0
    assert calls == [True, False]


def test_camera_scan_and_explicit_report(local_page):
    import os

    p, folder = local_page
    for f in folder.iterdir():
        os.utime(f, (1712000000, 1712000000))
    _open_sequence(p, folder)
    p.click("#fieldOpen")
    p.fill("#fieldNotes", "敬茶 1张")
    p.click("#fieldRefresh")
    p.wait_for_selector("#fieldStages:has-text('等待传输')")
    assert p.is_disabled("#fieldDone")
    p.click("#fieldScan")
    p.wait_for_selector("#fieldSave:enabled")
    p.check("#fieldDone")
    p.wait_for_selector("#fieldStages:has-text('未检测')")
    p.click("#fieldStages button:text('标记已核查')")
    p.wait_for_selector("#fieldStages .fieldGap")
    p.click("#fieldStages button:text('延后')")
    p.wait_for_selector("#fieldStages button:text('恢复提醒')")
    p.uncheck("#fieldDone")
    p.wait_for_selector("#fieldStages:has-text('等待传输')")
    assert p.evaluate("job.revision") == 0


def test_offline_exchange_browser(local_page, tmp_path):
    p, folder = local_page
    _open_sequence(p, folder)
    p.click("#exchangeOpen")
    path = tmp_path / "offline.html"
    with p.expect_download() as item:
        p.click("#exchangeCreate")
    item.value.save_as(path)
    assert str(folder) not in path.read_text()
    guest = p.context.browser.new_page()
    try:
        guest.goto(path.as_uri())
        guest.click("article summary:has-text('显影预览')")
        assert "90 × 70 px" in guest.inner_text("article")
        assert "不可作为原片输出" in guest.inner_text("article")
        guest.select_option("article select", "keep")
        guest.fill("article input", "请保留 <b>这里</b>")
        with guest.expect_download() as reply:
            guest.click("header button")
        result = tmp_path / "client.json"
        reply.value.save_as(result)
    finally:
        guest.close()
    p.set_input_files("#exchangeFile", result)
    p.wait_for_selector("#exchangeRows:has-text('请保留')")
    assert not p.locator("#exchangeRows b").count()
    p.check("#exchangeRows input")
    p.once("dialog", lambda d: d.accept())
    p.click("#exchangeAccept")
    p.wait_for_selector("#exchangeHistory:has-text('请保留')")
    assert p.evaluate("job.rows[0].manual") is None
    p.set_input_files("#exchangeFile", result)
    p.wait_for_selector("#exchangeRows:has-text('已采纳')")
    assert p.is_disabled("#exchangeRows input")


def test_shot_import_and_assignments(local_page):
    p, folder = local_page
    _open_sequence(p, folder)
    p.click("#openBrief")
    p.click("#shotImport summary")
    p.select_option("#shotKind", "product")
    p.click("#shotExample")
    p.click("#shotPreview")
    p.wait_for_selector("#shotResult:has-text('至少需要 2 张')")
    p.click("#shotUse")
    p.wait_for_selector("#briefRows:has-text('暂缓')")
    p.click("#briefPhotos button[data-photo='0']")
    p.click("#briefRows button:nth-child(2)")
    p.click("#briefPhotos button[data-photo='1']")
    p.fill("#briefLimit", "2")
    p.click("#briefPlan")
    p.wait_for_selector("#briefLedger:has-text('暂缓')")
    assert "缺样" in p.inner_text("#briefLedger") and p.is_enabled("#briefApply")


def test_scene_strip_modes_and_limits(local_page):
    p, folder = local_page
    _open_sequence(p, folder)
    p.keyboard.press("Shift+ArrowRight")
    p.click("#sceneOpen")
    p.click("#sceneRun")
    p.wait_for_selector("#sceneStats:has-text('纹理不足')")
    p.wait_for_function("()=>document.getElementById('sceneCanvas').width===90")
    p.click("#sceneZoom")
    p.select_option("#sceneMode", "exposure")
    p.wait_for_selector("#sceneGroups:has-text('未证实')")
    p.select_option("#sceneReference", "0")
    p.wait_for_selector("#sceneNext:enabled")
    p.click("#sceneNext")
    p.click("#sceneExclude")
    assert p.locator("#sceneStrip .excluded").count() == 1
    p.click("#sceneRestore")
    for mode in ["margin", "sample", "lines"]:
        p.select_option("#sceneMode", mode)
        assert p.inner_text("#sceneStats")
    p.set_viewport_size({"width": 390, "height": 844})
    assert p.locator("#sceneSheet").evaluate("el=>el.scrollWidth<=el.clientWidth+1")
    p.keyboard.press("Escape")
    assert p.evaluate("job.revision") == 0


def test_xmp_zip_via_local_controls(local_page, tmp_path):
    import zipfile

    p, folder = local_page
    _open_sequence(p, folder)
    p.click("#applyTag")
    p.click("#tags [data-mark='★★★★']")
    p.click("#exchangeOpen")
    p.click("#sidecars summary")
    p.click("#sidecarCheck")
    p.wait_for_selector("#sidecarRows:has-text('新建副本')")
    p.once("dialog", lambda d: d.accept())
    with p.expect_download() as doc:
        p.click("#sidecarDownload")
    output = tmp_path / "copy.zip"
    doc.value.save_as(output)
    with zipfile.ZipFile(output) as z:
        assert b">4<" in z.read("00.xmp")
    assert not (folder / "00.xmp").exists()


def test_location_opt_in_expires_and_cancel_is_safe(local_page):
    p, folder = local_page
    _open_sequence(p, folder)
    p.click("#detailView")
    p.click("#exportEdit")
    p.click("#locationSheet summary")
    p.click("#locationCheck")
    p.wait_for_selector("#locationNote:has-text('未核实 0 张')")
    p.check("#keepGPS")
    p.once("dialog", lambda d: d.dismiss())
    p.click("#writeOut")
    assert p.is_visible("#renderOut") and "已输出" not in p.inner_text("#destination")
    p.click("#locationStrip")
    assert not p.is_checked("#keepGPS")
    p.check("#keepGPS")
    p.click("#renderOut [data-close]")
    p.click("#exportEdit")
    assert not p.is_checked("#keepGPS")


def test_panorama_manual_reorder_and_download(local_page, tmp_path):
    p, folder = local_page
    _open_sequence(p, folder)
    p.keyboard.press("Shift+ArrowRight")
    p.click("#sceneOpen")
    p.select_option("#sceneMode", "exposure")
    p.click("#sceneRun")
    p.click("#pano summary")
    p.click("#panoBuild")
    p.wait_for_selector("#panoGrid button")
    assert p.locator("#panoGrid .panoGap").count() == 4
    p.locator("#panoGrid button").first.click()
    p.locator("#panoGrid button").last.click()
    p.wait_for_selector("#panoUndo:enabled")
    assert p.locator("#panoGrid button").first.locator("img").count() == 0
    p.click("#panoUndo")
    p.wait_for_selector("#panoUndo:disabled")
    with p.expect_download() as capture:
        p.click("#panoSave")
    path = tmp_path / "pano.json"
    capture.value.save_as(path)
    record = json.loads(path.read_text())
    assert record["slots"] == [0, 1, None, None, None, None]
    assert record["stage"] == "unmerged" and record["deliveryCount"] == 0
    assert p.evaluate("job.revision") == 0


def test_resume_and_prove_two_sizes_without_overwriting_client_lists(local_page):
    p, folder = local_page
    _open_sequence(p, folder)
    p.click("#detailView")
    p.click("#exportEdit")
    p.fill("#secondSide", "64")
    p.click("#writeOut")
    p.wait_for_selector("#destination:has-text('已输出两套')")
    p.reload()
    p.click("#resume")
    p.wait_for_selector("#work")
    if not p.is_visible("#exportEdit"):
        p.click("#detailView")
    p.click("#exportEdit")
    p.click("#lastBatch")
    buttons = p.locator("#batchSizes button")
    assert buttons.count() == 2
    buttons.last.click()
    p.wait_for_selector("#batchSizes button[aria-pressed=true]")
    assert p.input_value("#deliveryPath").endswith("max-64px")
    assert p.input_value("#confirmed") == "00.jpg"
    p.click("#deliveryForm [type=submit]")
    p.wait_for_selector("#checkSummary:has-text('本次核对通过')")
    p.fill("#cancelled", "01.jpg")
    answers = iter([False, True])
    p.on("dialog", lambda dialog: dialog.accept() if next(answers) else dialog.dismiss())
    with p.expect_event("dialog"):
        buttons.first.click()
    p.wait_for_selector("#batchSizes button:enabled")
    assert p.input_value("#deliveryPath").endswith("max-64px")
    with p.expect_event("dialog"):
        buttons.first.click()
    p.wait_for_function(
        "() => document.querySelector('#deliveryPath').value.endsWith('max-2048px')"
    )
    assert p.input_value("#cancelled") == "01.jpg"
    assert not p.is_enabled("#saveCheck")
    assert p.inner_text("#checkSummary") == ""
    assert p.evaluate("checkedStudioOutput===null")


def test_progress_cancel_keyboard_and_atomic_sync(local_page, monkeypatch):
    from pixcull import studio_sync

    p, folder = local_page
    for i in range(14, 73):
        Image.new("RGB", (70, 90), (i, 42, 30)).save(folder / f"{i}.jpg")
    entered, release = threading.Event(), threading.Event()
    work = studio_sync.scan
    calls = []

    from pixcull.studio_resources import Budget

    monkeypatch.setattr(studio, "budget", Budget(probe=lambda: (0, 1)))

    def pause(indices, source, **kwargs):
        calls.append(len(indices))
        if len(calls) == 1:
            entered.set()
            release.wait(8)
        return work(indices, source, **kwargs)

    monkeypatch.setattr(studio_sync, "scan", pause)
    _open_sequence(p, folder)
    p.keyboard.press("Control+a")
    assert p.evaluate("chosen.size") == 73
    p.click("#detailView")
    p.locator("#edit-exposure").focus()
    p.keyboard.press("ArrowRight")
    p.wait_for_selector("#big[src^='blob:']")
    try:
        p.click("#syncEdit")
        assert entered.wait(4)
        assert p.is_visible("#syncProgress") and p.is_disabled("#applySync")
        p.keyboard.press("Escape")
        p.wait_for_selector("#recipeSync", state="hidden")
        assert p.evaluate("job.revision") == 0
    finally:
        release.set()
    p.click("#syncEdit")
    p.wait_for_selector("#applySync:enabled")
    assert calls == [24, 24, 24, 24, 1]
    assert "竖幅 59" in p.inner_text("#syncStats")
    p.locator("#syncStrip button[aria-pressed=true]").focus()
    p.keyboard.press("End")
    p.wait_for_selector("#syncStrip button:last-child[aria-pressed=true]")
    p.wait_for_selector("#applySync:enabled")
    p.click("#applySync")
    p.wait_for_function("()=>job.revision===1")
    assert p.evaluate("job.rows.every(r=>r.recipe.exposure===0.05)")
    p.click("#undo")
    p.wait_for_function("()=>job.revision===2")
    assert p.evaluate("job.rows.every(r=>!r.recipe.exposure)")


def test_model_budget_estimate_and_block_before_sending(local_page, monkeypatch):
    from pixcull import studio_assistant

    calls = []

    def probe(cfg, prompt):
        calls.append(prompt)
        return dict(studio_assistant.PROBES)[prompt]

    monkeypatch.setattr(studio_assistant, "_query", probe)
    p, _ = local_page
    p.click("#modelHub")
    p.select_option("#vendor", "ollama")
    p.fill("#model", "sample-model")
    p.check("#budgetOn")
    p.fill("#budgetMax", "0.03")
    p.fill("#budgetCall", "0.01")
    p.wait_for_selector("#budgetUsage:has-text('还可用 3 次')")
    p.click("#checkOnly")
    p.wait_for_selector("#probeState:has-text('预算不足')")
    assert not calls
    p.fill("#budgetMax", "0.05")
    p.click("#checkOnly")
    p.wait_for_selector("#budgetUsage:has-text('还可用 1 次')")
    assert len(calls) == 4
    p.click("#saveModel")
    p.wait_for_selector("#probeState:has-text('已保存')")
    assert p.input_value("#budgetMax") == "0.05"
    p.click("#testModel")
    p.wait_for_selector("#modelMode:has-text('剩余 1 次')")
    assert len(calls) == 4


def test_early_jpeg_is_opt_in_and_never_changes_selection_order(local_page, monkeypatch):
    p, folder = local_page
    original = studio._rows

    def mark_large(project, state, items, *, observed=None):
        rows = original(project, state, items, observed=observed)
        rows[6]["largeJpegBytes"] = 43 * 1024**2
        return rows

    monkeypatch.setattr(studio, "_rows", mark_large)
    _open_sequence(p, folder)
    assert not p.evaluate("earlyJpeg")
    p.click("#cmd")
    p.fill("#command", "优先预取")
    p.click("#cmdList button")
    p.reload()
    p.evaluate("""()=>{
        const render=img;
        window.imgOrder=[];
        img=function(i,...args){if(job)window.imgOrder.push(i);return render(i,...args)};
    }""")
    p.click("#resume")
    p.wait_for_selector("#frame6")
    assert p.evaluate("earlyJpeg") and p.evaluate("imgOrder.slice(0,2)") == [0, 6]
    assert p.evaluate("[...space.children].slice(0,7).map(e=>+e.dataset.index)") == list(range(7))
    p.click("#frame0")
    p.keyboard.press("j")
    p.wait_for_selector("#frame1.current")
    p.click("#cmd")
    p.fill("#command", "优先预取")
    p.click("#cmdList button")
    assert not p.evaluate("earlyJpeg")


def _start_sync_preview(p, folder):
    _open_sequence(p, folder)
    p.keyboard.press("Control+a")
    p.click("#detailView")
    p.locator("#edit-exposure").focus()
    p.keyboard.press("ArrowRight")
    p.wait_for_selector("#big[src^='blob:']")


def test_sync_reconnect_and_retry_without_losing_draft(local_page):
    p, folder = local_page
    _start_sync_preview(p, folder)
    p.click("#syncEdit")
    p.wait_for_selector("#applySync:enabled")
    offline = folder.with_name("offline")
    folder.rename(offline)
    try:
        p.click("#applySync")
        p.wait_for_selector("#retrySync")
        assert p.is_disabled("#applySync") and not p.is_visible("#syncPartial")
        assert p.is_visible("#syncUnavailable") and not p.is_visible("#syncPair")
        assert "重新连接目录" in p.inner_text("#syncProblem")
        assert p.evaluate("job.revision") == 0
        p.click("#retrySync")
        p.wait_for_selector("#retrySync")
        assert "预检未完成" in p.inner_text("#syncStats")
    finally:
        offline.rename(folder)
    p.click("#retrySync")
    p.wait_for_selector("#applySync:enabled")
    assert not p.is_visible("#syncRecovery")
    assert p.is_visible("#syncPair") and not p.is_visible("#syncUnavailable")
    assert p.is_checked("#syncFields input[value=exposure]")
    p.click("#applySync")
    p.wait_for_function("()=>job.revision===1")
    assert p.evaluate("job.rows.every(r=>r.recipe.exposure===0.05)")
    p.click("#undo")
    p.wait_for_function("()=>job.revision===2")
    assert p.evaluate("job.rows.every(r=>!r.recipe.exposure)")


def test_sync_partial_consent_reset_and_narrow_screen(local_page):
    p, folder = local_page
    _start_sync_preview(p, folder)
    (folder / "05.jpg").unlink()
    p.click("#syncEdit")
    p.wait_for_selector("#syncAfter[src^='blob:']")
    p.wait_for_function("()=>syncBatch.previewReady")
    assert p.is_disabled("#applySync")
    assert "跳过 1 张" in p.inner_text("#skipConsent")
    p.set_viewport_size({"width": 390, "height": 844})
    p.click("#syncSkipped summary")
    assert "05.jpg" in p.inner_text("#syncSkipped ul")
    assert p.locator("#recipeSync").evaluate("e=>e.scrollWidth<=e.clientWidth+1")
    p.check("#acceptSkips")
    assert p.is_enabled("#applySync")
    p.click("#retrySync")
    p.wait_for_function("()=>syncBatch.previewReady")
    assert not p.is_checked("#acceptSkips") and p.is_disabled("#applySync")
    p.check("#acceptSkips")
    p.click("#applySync")
    p.wait_for_function("()=>job.revision===1")
    assert p.evaluate("job.rows.filter(r=>r.recipe.exposure===0.05).length") == 13
    assert p.evaluate("job.rows[5].recipe") == {}


def test_two_sizes_never_continues_with_skips(local_page):
    p, folder = local_page
    _open_sequence(p, folder)
    p.keyboard.press("Shift+ArrowRight")
    original = folder / "00.jpg"
    absent = folder / "00.off"
    original.rename(absent)
    p.click("#askPhoto")
    p.fill("#promptText", "暖一点、导出两套尺寸")
    p.click("#interpret")
    p.click("#execute")
    p.wait_for_function("()=>syncBatch?.previewReady")
    assert p.is_disabled("#applySync") and not p.is_visible("#acceptSkips")
    assert "整批输出" in p.inner_text("#syncProblem")
    assert p.evaluate("job.revision") == 0
    absent.rename(original)
    p.click("#retrySync")
    p.wait_for_selector("#applySync:enabled")
    p.click("#applySync")
    p.wait_for_selector("#renderOut")
    assert p.evaluate("job.rows.slice(0,2).every(row=>row.recipe.temperature===15)")
    assert not list(studio._base().glob("*/sizes-*"))


def test_manual_assignment_survives_recall_failure_and_retry(local_page, monkeypatch):
    from pixcull import studio_brief

    p, folder = local_page
    _open_sequence(p, folder)
    original = studio_brief.recall

    def unavailable(*args):
        raise ValueError("temporary")

    monkeypatch.setattr(studio_brief, "recall", unavailable)
    p.click("#openBrief")
    p.fill("#briefText", "03.jpg 1张")
    p.click("#briefParse")
    p.wait_for_selector("#briefRecallAction:has-text('重试线索')")
    p.click("#briefPhotos [data-photo='0']")
    assert p.is_enabled("#briefPlan")
    monkeypatch.setattr(studio_brief, "recall", original)
    p.click("#briefRecallAction")
    p.wait_for_selector("#briefRecallAction:has-text('按线索排序')")
    assert p.get_attribute("#briefPhotos [data-photo='0']", "aria-pressed") == "true"
    p.click("#briefRecallAction")
    assert p.locator("#briefPhotos button").nth(1).get_attribute("data-photo") == "3"
    assert p.get_attribute("#briefPhotos [data-photo='0']", "aria-pressed") == "true"


def test_manual_assignment_while_recall_pending(local_page, monkeypatch):
    from pixcull import studio_brief

    p, folder = local_page
    started, finish = threading.Event(), threading.Event()
    original = studio_brief.recall

    def slow(rows, rule):
        if rule["label"] == "03.jpg":
            started.set()
            finish.wait(6)
        return original(rows, rule)

    monkeypatch.setattr(studio_brief, "recall", slow)
    _open_sequence(p, folder)
    p.click("#openBrief")
    p.fill("#briefText", "03.jpg 1张\n04.jpg 1张")
    p.click("#briefParse")
    try:
        assert started.wait(3)
        p.click("#briefPhotos [data-photo='0']", timeout=2000)
        p.locator("#briefRows button").nth(1).click()
        p.click("#briefPhotos [data-photo='1']", timeout=2000)
        assert p.is_enabled("#briefPlan")
    finally:
        finish.set()
    p.wait_for_selector("#briefHint:has-text('1 条文字')")
    assert "04.jpg" in p.inner_text("#briefSource")
    assert p.get_attribute("#briefPhotos [data-photo='1']", "aria-pressed") == "true"
    assert p.get_attribute("#briefPhotos [data-photo='0']", "aria-pressed") == "false"


def test_end_model_authorization_while_reply_pending(local_page, monkeypatch):
    from pixcull import studio_assistant as assistant

    page, _ = local_page
    waiting, resume = threading.Event(), threading.Event()
    prompts = []

    def query(cfg, prompt):
        if prompt in dict(assistant.PROBES):
            return dict(assistant.PROBES)[prompt]
        prompts.append(prompt)
        waiting.set()
        resume.wait(10)
        return "delivery"

    monkeypatch.setattr(assistant, "_query", query)
    page.set_viewport_size({"width": 390, "height": 844})
    page.click("#modelHub")
    page.select_option("#vendor", "ollama")
    page.fill("#model", "example")
    page.click("#checkOnly")
    page.wait_for_selector("#testScore:text('通过')")
    assert page.locator("#modelChecks [aria-label=通过] svg").count() == 4
    page.click("#testModel")
    page.wait_for_selector("#endModelSessions")
    page.fill("#promptText", "verificar entrega")
    try:
        with page.expect_response(
            lambda r: (
                r.url.endswith("/studio/api") and r.request.post_data_json["action"] == "translate"
            )
        ) as response:
            page.click("#interpret")
            assert waiting.wait(4)
            button = page.locator("#endModelSessions")
            button.focus()
            page.keyboard.press("Enter")
            page.wait_for_selector("#modelMode:text('本机规则')")
            assert button.is_hidden()
            assert page.locator("#promptText:focus").count() == 1
            assert page.input_value("#promptText") == "verificar entrega"
            page.wait_for_function("() => !modelSessions.size")
            resume.set()
        response.value.finished()
    finally:
        resume.set()
    assert "已切回本机规则" in page.inner_text("#answer")
    assert page.is_disabled("#execute") and page.is_hidden("#planCard")
    page.click("#interpret")
    page.wait_for_selector("#answer:text('没有识别')")
    assert len(prompts) == 1


def test_budget_exhausted_after_successful_checks_is_not_failed_check(local_page, monkeypatch):
    from pixcull import studio_assistant as assistant

    page, _ = local_page
    monkeypatch.setattr(assistant, "_query", lambda cfg, p: dict(assistant.PROBES)[p])
    page.click("#modelHub")
    page.select_option("#vendor", "ollama")
    page.fill("#model", "local")
    page.check("#budgetOn")
    page.fill("#budgetMax", "0.04")
    page.fill("#budgetCall", "0.01")
    page.click("#testModel")
    page.wait_for_selector("#probeState:text('已用完')")
    assert page.inner_text("#testScore") == "4 / 4 · 通过 · 未授权"
    assert page.locator("#modelChecks [data-test=ok]").count() == 4
    assert page.inner_text("#testModel") == "检测并启用"
    assert page.is_visible("#service")
    assert not page.locator("#modelHub.connected").count()


def test_guest_cannot_read_or_update_personal_model_state(local_page, monkeypatch):
    page, _ = local_page
    headers = {"Origin": page.url.rstrip("/"), "X-PixCull-Studio": "1"}
    url = page.url + "studio/api"
    data = {"action": "modelProfiles"}
    assert page.request.post(url, data=data, headers=headers).status == 200
    monkeypatch.setattr(_Handler, "_is_loopback_client", lambda self: False)
    for action in (
        "modelProfiles",
        "modelBudget",
        "checkModel",
        "saveModel",
        "removeKey",
        "verifyModelKey",
        "cleanupModelKey",
    ):
        response = page.request.post(url, data={"action": action}, headers=headers)
        assert response.status == 403
    assert not (studio._base() / "models.json").exists()


def test_model_vault_unlock_check_does_not_retry_inference(local_page, monkeypatch):
    from pixcull import studio_assistant, studio_profiles

    class TestVault:
        locked = False
        value = None

        def set_password(self, service, account, value):
            self.value = value

        def get_password(self, service, account):
            if self.locked:
                raise PermissionError("not for display")
            return self.value

    p, _ = local_page
    vault = TestVault()
    monkeypatch.setattr(studio_profiles, "_vault", lambda: vault)
    calls = []

    def probe(cfg, prompt):
        calls.append(prompt)
        return dict(studio_assistant.PROBES)[prompt]

    monkeypatch.setattr(studio_assistant, "_query", probe)
    p.set_viewport_size({"width": 390, "height": 844})
    p.click("#modelHub")
    p.select_option("#vendor", "ollama")
    p.fill("#model", "demo")
    p.fill("#secret", "synthetic-test-value")
    p.check("#storeKey")
    p.click("#saveModel")
    p.wait_for_selector("#verifyModelKey")
    assert not p.input_value("#secret")
    vault.locked = True
    p.click("#checkOnly")
    p.wait_for_selector("#retryVault:focus")
    assert p.locator("#modelRecovery").evaluate("e => e.scrollWidth <= e.clientWidth")
    assert not calls and p.is_hidden("#reviewProfile")
    assert "not for display" not in p.inner_text("#service")
    vault.locked = False
    with p.expect_request(
        lambda r: r.url.endswith("/studio/api") and r.post_data_json["action"] == "verifyModelKey"
    ) as request:
        p.keyboard.press("Enter")
    assert set(request.value.post_data_json["config"]) == {"uid", "version"}
    p.wait_for_selector("#probeState:text('未联系服务商')")
    assert not calls and not p.input_value("#secret")
    assert p.is_hidden("#modelRecovery")
    assert p.inner_text("#testScore") == "未检测"
    p.click("#checkOnly")
    p.wait_for_selector("#testScore:text('通过')")
    assert len(calls) == 4
    p.select_option("#vendor", "gemini")
    assert p.is_hidden("#verifyModelKey")
    assert "不沿用" in p.inner_text("#keyStatus")
    assert p.input_value("#secret") == ""
    assert vault.value not in p.evaluate("JSON.stringify([localStorage,sessionStorage])")


def test_model_conflict_preserves_draft_without_key_and_handles_deletion(local_page, monkeypatch):
    from pixcull import studio_profiles

    monkeypatch.setattr(studio_profiles, "_vault", lambda: None)
    page, _ = local_page
    page.click("#modelHub")
    page.select_option("#vendor", "ollama")
    page.fill("#model", "demo")
    page.fill("#modelLabel", "First")
    page.click("#saveModel")
    page.wait_for_selector("#probeState:text('已保存')")
    other = page.context.browser.new_page(locale="zh-CN")
    other.set_default_timeout(8000)
    try:
        other.goto(page.url)
        other.click("#modelHub")
        other.wait_for_selector("#modelList button")
        other.fill("#modelLabel", "Second")
        other.click("#saveModel")
        other.wait_for_selector("#probeState:text('已保存')")
        page.fill("#modelLabel", "Mine")
        page.fill("#model", "my-model")
        page.fill("#secret", "synthetic-test-value")
        page.click("#saveModel")
        page.wait_for_selector("#reviewProfile:focus")
        assert page.is_disabled("#saveModel") and page.is_disabled("#testModel")
        assert page.input_value("#secret") == ""
        assert page.input_value("#modelLabel") == "Mine"
        page.click("#copyProfileDraft")
        page.wait_for_selector("#modelLabel:focus")
        assert page.is_hidden("#dropModel")
        assert page.input_value("#model") == "my-model"
        assert page.input_value("#modelLabel") == "Mine"
        assert not page.input_value("#secret") and not page.is_checked("#storeKey")
        assert page.locator("#modelList button").count() == 1
        page.click("#saveModel")
        page.wait_for_selector("#probeState:text('已保存')")
        assert page.locator("#modelList button").count() == 2
        page.click("#modelList button:has-text('Second')")
        other.on("dialog", lambda d: d.accept())
        other.click("#dropModel")
        other.wait_for_selector("#probeState:text('已删除')")
        page.click("#checkOnly")
        page.wait_for_selector("#reviewProfile:focus")
        page.keyboard.press("Enter")
        page.wait_for_selector("#probeState:text('原配置已删除')")
        assert page.locator("#modelList button").count() == 1
        assert page.input_value("#model") == "" and page.is_hidden("#modelRecovery")
        saved = studio.command({"action": "modelProfiles"})["profiles"]
        assert [r["label"] for r in saved] == ["Mine"]
    finally:
        other.close()


def test_model_cooldown_is_scoped_and_requires_manual_retry(local_page, monkeypatch):
    from pixcull import studio_assistant as assistant
    from pixcull.studio_models import ModelError

    page, _ = local_page
    calls = []

    def query(cfg, prompt):
        calls.append(prompt)
        if len(calls) == 1:
            raise ModelError("请求受限", code="rate_limited", retry_after=3)
        return dict(assistant.PROBES)[prompt]

    monkeypatch.setattr(assistant, "_query", query)
    page.click("#modelHub")
    page.select_option("#vendor", "ollama")
    page.select_option("#modelRole", "both")
    page.fill("#model", "test-model")
    page.click("#checkOnly")
    page.wait_for_selector("#modelCooldown")
    assert page.is_disabled("#testModel") and page.is_disabled("#probeVision")
    assert page.is_enabled("#getModels") and page.is_enabled("#offline")
    assert page.inner_text("#testScore") == "0 / 4 · 检测中断"
    assert page.locator("#modelChecks [aria-label=检测中断]").count() == 1
    page.fill("#model", "another")
    assert page.is_enabled("#checkOnly") and page.is_hidden("#modelCooldown")
    page.fill("#model", "test-model")
    assert page.is_disabled("#checkOnly")
    page.wait_for_selector("#checkOnly:enabled")
    assert len(calls) == 1 and page.is_hidden("#modelCooldown")
    page.click("#checkOnly")
    page.wait_for_selector("#testScore:text('通过')")
    assert len(calls) == 5


def test_model_list_cooldown_allows_manual_model_id(local_page, monkeypatch):
    from pixcull import studio_assistant as assistant
    from pixcull.studio_models import ModelError

    page, _ = local_page

    def limited(cfg):
        raise ModelError("列表请求受限", code="rate_limited", retry_after=30)

    monkeypatch.setattr(assistant, "models", limited)
    monkeypatch.setattr(assistant, "_query", lambda cfg, p: dict(assistant.PROBES)[p])
    page.click("#modelHub")
    page.select_option("#vendor", "ollama")
    page.click("#getModels")
    page.wait_for_selector("#waitRemaining:text('获取列表')")
    assert page.is_disabled("#getModels") and page.is_enabled("#checkOnly")
    page.fill("#model", "demo")
    assert page.is_disabled("#getModels")
    page.click("#checkOnly")
    page.wait_for_selector("#testScore:text('通过')")
    assert page.is_enabled("#testModel")
    page.select_option("#vendor", "gemini")
    assert page.is_enabled("#getModels") and page.is_hidden("#modelCooldown")


def test_throttled_assistant_keeps_local_preview_without_resending(local_page, monkeypatch):
    from pixcull import studio_assistant as assistant
    from pixcull.studio_models import ModelError

    page, _ = local_page
    sent = []

    def limited(cfg, prompt):
        if prompt in dict(assistant.PROBES):
            return dict(assistant.PROBES)[prompt]
        sent.append(prompt)
        raise ModelError("请求受限", code="rate_limited", retry_after=30)

    monkeypatch.setattr(assistant, "_query", limited)
    page.click("#modelHub")
    page.select_option("#vendor", "ollama")
    page.fill("#model", "demo")
    page.fill("#requestLimit", "2")
    page.click("#testModel")
    page.fill("#promptText", "verificar entrega")
    page.click("#interpret")
    page.wait_for_selector("#modelMode:text('暂缓发送')")
    assert page.is_disabled("#execute")
    page.click("#interpret")
    page.wait_for_selector("#answer:text('本次未发送')")
    assert page.input_value("#promptText") == "verificar entrega"
    page.fill("#promptText", "核对成品")
    page.click("#interpret")
    page.wait_for_selector("#planScope:text('本机解析')")
    assert page.is_enabled("#execute")
    assert page.is_hidden("#finished") and "剩余 1 次" in page.inner_text("#modelMode")
    assert sent == ["verificar entrega"]


def test_assistant_preserves_full_counts_and_rejects_ambiguous_numbers(local_page):
    page, folder = local_page
    sample = (folder / "00.jpg").read_bytes()
    for i in range(14, 130):
        (folder / f"{i:03}.jpg").write_bytes(sample)
    _open_sequence(page, folder)
    page.click("#askPhoto")
    for phrase in (
        "挑一百零二张",
        "pick one hundred and two photos",
        "百二枚を選ぶ",
        "不是两千张，是一百零二张",
        "one hundred and two, not twenty",
        "千枚じゃなくて百二枚にして",
    ):
        page.fill("#promptText", phrase)
        page.click("#interpret")
        assert "102 张" in page.inner_text("#answer"), phrase
        assert page.is_hidden("#settings") and page.is_enabled("#execute")
    for phrase in (
        "挑一万零二张",
        "挑一百二张",
        "挑1百2张",
        "挑一百 二十张",
        "挑两千零三张",
        "pick 1 hundred photos",
        "pick 1,200 photos",
        "百十二万三枚を選ぶ",
        "选三张或五张再导出",
    ):
        page.fill("#promptText", phrase)
        page.click("#interpret")
        assert page.is_disabled("#execute"), phrase
        assert page.is_hidden("#countChoices"), phrase
    assert page.evaluate("job.revision") == 0


def test_assistant_count_clarification_requires_a_new_preview(local_page, monkeypatch):
    from pixcull import studio_assistant as assistant

    calls = []

    def query(cfg, prompt):
        calls.append(prompt)
        return dict(assistant.PROBES)[prompt]

    monkeypatch.setattr(assistant, "_query", query)
    page, folder = local_page
    _open_sequence(page, folder)
    page.click("#modelHub")
    page.select_option("#vendor", "ollama")
    page.fill("#model", "demo")
    page.click("#testModel")
    page.set_viewport_size({"width": 390, "height": 844})
    for phrase in ("挑三张或五张", "pick three or five photos", "三枚か五枚を選ぶ"):
        page.fill("#promptText", phrase)
        page.click("#interpret")
        assert page.locator("#countChoices button").count() == 2
        assert page.is_disabled("#execute")
        assert page.input_value("#promptText") == phrase
        assert page.locator("#countChoices").evaluate("e=>e.scrollWidth<=e.clientWidth")
    page.evaluate("() => { active = 1; }")
    page.locator("#countChoices button").first.click()
    assert page.is_hidden("#countChoices") and page.is_disabled("#execute")
    assert "已变" in page.inner_text("#answer")
    page.fill("#promptText", "pick 3 or 5")
    page.click("#interpret")
    assert page.is_visible("#countChoices")
    page.fill("#promptText", "挑 3 张")
    assert page.is_hidden("#countChoices")
    page.fill("#promptText", "挑三张或五张")
    page.click("#interpret")
    page.locator("#countChoices button").last.focus()
    page.keyboard.press("Enter")
    page.wait_for_selector("#execute:enabled")
    assert page.is_hidden("#settings") and page.is_hidden("#countChoices")
    assert "5 张" in page.inner_text("#answer")
    page.click("#execute")
    page.wait_for_selector("#settings")
    assert page.input_value("#count") == "5"
    assert len(calls) == 4 and page.evaluate("job.revision") == 0


def _open_grouped_assistant(page, folder, monkeypatch):
    original = studio._view

    def groups(*args, **kwargs):
        result = original(*args, **kwargs)
        result["groups"] = [
            {"kind": "burst", "indices": [4, 1, 5, 3, 0, 6, 2, 7, 8]},
            {"kind": "similar", "indices": [9, 10, 11, 12, 13]},
        ]
        result["group_level"] = 2
        for i, row in enumerate(result["rows"]):
            row["metrics"] = {}
            row["checks"] = {
                "over": "clear",
                "under": "clear",
                "blur": "clear",
                "eyes": {3: "unknown", 4: "risk", 5: "excepted", 7: "off"}.get(i, "clear"),
            }
        result["rows"][0]["manual"] = "cull"
        return result

    monkeypatch.setattr(studio, "_view", groups)
    _open_sequence(page, folder)
    page.click("#sets")
    page.locator("#setList button").nth(1).click()
    page.click("#askPhoto")


def test_assistant_previous_group_requires_tested_clear_and_explicit_review(
    local_page, monkeypatch
):
    page, folder = local_page
    _open_grouped_assistant(page, folder, monkeypatch)
    before = page.evaluate("job.rows.map(r=>r.manual)")
    for prompt in (
        "只选上一组里没有闭眼的三张",
        "pick three photos without closed eyes from the previous group",
        "前のグループから目つぶりのない写真を3枚選ぶ",
    ):
        page.fill("#promptText", prompt)
        page.click("#interpret")
        assert page.is_enabled("#execute"), prompt
        assert page.locator("#planTargets img").evaluate_all("els=>els.map(e=>e.alt)") == [
            "01.jpg",
            "06.jpg",
            "02.jpg",
        ]
        assert page.evaluate("filter") == "group:1"
    for lang, note in [("en", "Group 1"), ("ja", "グループ 1"), ("zh", "第 1 组")]:
        page.select_option("#planLanguage", lang)
        assert note in page.inner_text("#answer")
        assert page.locator("#planTargets img").count() == 3
    page.click("#execute")
    page.wait_for_selector("#copilot", state="hidden")
    assert page.evaluate("[filter,[...chosen],active,job.revision]") == ["group:0", [1, 6, 2], 1, 0]
    assert page.evaluate("job.rows.map(r=>r.manual)") == before
    page.click("#askPhoto")
    page.fill("#promptText", "只选上一组里没有闭眼的三张")
    page.click("#interpret")
    assert page.is_disabled("#execute") and "上一组" in page.inner_text("#answer")


def test_assistant_does_not_loosen_group_scope_or_match_unknown(local_page, monkeypatch):
    page, folder = local_page
    _open_grouped_assistant(page, folder, monkeypatch)
    for prompt in (
        "只选上一组里没有闭眼的五张",
        "只选上一组里没有闭眼的三张并导出",
        "选上一组里闭眼的三张",
        "brighten the previous group",
        "把上一组调亮",
        "上一组导出",
        "把参考图和选中项调亮",
        "亮一点 family.cr3",
        "export client.dng",
    ):
        page.fill("#promptText", prompt)
        page.click("#interpret")
        assert page.is_disabled("#execute"), prompt
        assert page.is_hidden("#planTargets")
    assert page.evaluate("filter") == "group:1"
    page.fill("#promptText", "只选上一组里没有闭眼的三张")
    page.click("#interpret")
    page.evaluate("job.rows[1].checks.eyes='unknown'")
    page.click("#execute")
    page.wait_for_selector("#answer:has-text('已变')")
    assert page.evaluate("filter") == "group:1" and page.is_disabled("#execute")


def test_assistant_rechecks_other_window_and_reordering_before_confirmation(local_page):
    page, folder = local_page
    _open_sequence(page, folder)
    page.click("#askPhoto")
    page.fill("#promptText", "挑十二张")
    page.click("#interpret")
    assert page.is_enabled("#execute")
    page.evaluate("visible.reverse()")
    page.click("#execute")
    assert page.is_hidden("#settings") and page.is_disabled("#execute")
    page.evaluate("visible.reverse()")
    page.click("#interpret")
    page.select_option("#planLanguage", "en")
    uid = page.evaluate("job.id")
    studio.command({"id": uid, "revision": 0, "action": "manual", "indices": [3], "value": "keep"})
    page.click("#execute")
    page.wait_for_selector("#reloadPlan")
    assert page.is_visible("#copilot") and page.is_hidden("#settings")
    assert page.is_disabled("#execute")
    assert page.input_value("#promptText") == "挑十二张"
    page.click("#reloadPlan")
    page.wait_for_function("() => job.revision===1")
    assert page.evaluate("job.rows[3].manual") == "keep"
    assert page.is_disabled("#execute") and page.is_hidden("#settings")
    page.click("#interpret")
    page.click("#execute")
    page.wait_for_selector("#settings")
    assert page.input_value("#count") == "12"


def test_assistant_resolves_edit_scope_before_preview(local_page):
    p, folder = local_page
    _open_sequence(p, folder)
    p.keyboard.press("Shift+ArrowRight")
    p.click("#askPhoto")
    for prompt in ("调亮 0.3 档", "brighten by 0.3 EV", "0.3段明るくして"):
        for option in (0, 1):
            p.fill("#promptText", prompt)
            p.click("#interpret")
            assert p.is_disabled("#execute")
            assert p.input_value("#promptText") == prompt
            p.locator("#countChoices button").nth(option).click()
            assert p.is_enabled("#execute"), p.inner_text("#answer")
            p.select_option("#planLanguage", "ja")
            assert "0.3" in p.inner_text("#answer")
            assert p.locator("#planTargets img").count() == option + 1
            assert p.locator("#planTargets img").first.get_attribute("alt") == "01.jpg"
            assert p.evaluate("job.revision") == 0
    for prompt in (
        "把上一张调亮",
        "brighten left",
        "次の写真を明るく",
        "brighten unselected",
        "brighten the third frame",
        "把当前和选中照片调亮",
        "不要把选中照片调亮",
        "brighten those by 0.3",
        "brighten selected photos by 0.2 if sharp",
    ):
        p.fill("#promptText", prompt)
        p.click("#interpret")
        assert p.is_disabled("#execute") and p.is_hidden("#countChoices"), prompt
    p.fill("#promptText", "把选中照片调亮 0.3 档")
    p.click("#interpret")
    p.click("#execute")
    p.wait_for_selector("#edit-exposure")
    assert p.evaluate("[recipe.exposure, [...chosen], job.revision]") == [0.3, [0, 1], 0]


def test_assistant_ignores_late_verification_and_handles_unavailable_project(local_page):
    page, folder = local_page
    _open_sequence(page, folder)
    page.click("#askPhoto")
    # Model a transport that has already delivered the request and cannot abort.
    # Keep the real delayed 200 / 503 responses to test the independent epoch gate.
    page.evaluate("""()=>{
        const send = window.fetch;
        window.fetch=(url,options)=>{
            if (options?.signal && JSON.parse(options.body).action==='verifyPlan') {
                window.interruptedCheck=options.signal;
                return send(url,{...options,signal:undefined});
            }
            return send(url,options);
        };
    }""")
    pending = []

    def intercept(route):
        if route.request.post_data_json.get("action") == "verifyPlan":
            pending.append(route)
        else:
            route.continue_()

    page.route("**/studio/api", intercept)
    for index in range(2):
        page.fill("#promptText", "挑两张")
        page.click("#interpret")
        with page.expect_request(lambda req: req.url.endswith("/studio/api")):
            page.click("#execute")
        page.wait_for_selector("#execute:disabled")
        assert len(pending) == index + 1
        if index == 0:
            page.fill("#promptText", "挑三张")
            assert page.evaluate("interruptedCheck.aborted")
            page.click("#interpret")
            with page.expect_response(lambda r: r.url.endswith("/studio/api")):
                pending[index].fulfill(status=200, json={"current": True})
            assert page.is_visible("#copilot") and "3 张" in page.inner_text("#answer")
            assert page.is_enabled("#execute")
        else:
            pending[index].fulfill(status=503, json={"error": "offline"})
            page.wait_for_selector("#answer:has-text('未能核对')")
            assert page.is_disabled("#execute") and page.input_value("#promptText") == "挑两张"
        assert page.is_hidden("#settings") and page.evaluate("job.revision") == 0


def test_cool_dual_output_binds_scope_and_dimensions(local_page):
    p, folder = local_page
    _open_sequence(p, folder)
    p.keyboard.press("Shift+ArrowRight")
    p.click("#askPhoto")
    for prompt in (
        "冷一点，导出 1600 和 3200 px",
        "cooler and export 1600 and 3200 px",
        "寒色にして1600と3200pxで書き出す",
    ):
        p.fill("#promptText", prompt)
        p.click("#interpret")
        for lang in ("zh", "en", "ja"):
            p.select_option("#planLanguage", lang)
            answer = p.inner_text("#answer")
            assert "-15" in answer and "1600 + 3200 px" in answer, prompt
            assert p.locator("#planTargets img").count() == 2
        assert p.is_hidden("#recipeSync") and p.is_hidden("#renderOut")
    for prompt in (
        "暖一点，导出 800 和 800",
        "cooler and export 32 and 1024",
        "cooler and export 640 and 65536",
        "暖一点，导出 2000×3000",
        "暖一点，导出 800 和 1600 加水印",
        "不要冷一点，导出两套尺寸",
    ):
        p.fill("#promptText", prompt)
        p.click("#interpret")
        assert p.is_disabled("#execute"), prompt
    p.fill("#promptText", "冷一点，导出 1600 和 3200 px")
    p.click("#interpret")
    p.click("#execute")
    p.wait_for_selector("#applySync:enabled")
    assert "1600 + 3200 px" in p.inner_text("#syncSource")
    assert "-15" in p.inner_text("#syncFields")
    assert p.evaluate("job.revision") == 0
    p.click("#applySync")
    p.wait_for_selector("#renderOut")
    assert [p.input_value("#customSide"), p.input_value("#secondSide")] == ["1600", "3200"]
    assert p.evaluate("job.rows.filter(r => r.recipe.temperature === -15).length") == 2
    p.click("#renderOut [data-close]")
    assert not list(studio._base().glob("*/sizes-*"))
    p.click("#undo")
    p.wait_for_function("()=>job.revision===2")
    assert p.evaluate("job.rows.every(r=>!r.recipe.temperature)")


@pytest.mark.parametrize("sustained_pressure", [False, True])
def test_assistant_end_to_end_shortlist_filter_pair_tone_and_two_outputs(
    local_page, monkeypatch, sustained_pressure
):
    from pixcull import studio_thumbnails
    from pixcull.studio_resources import Budget

    # A busy build host may correctly hold the handoff. Exercise both real policy paths.
    now = [0.0]
    load = [3.2 if sustained_pressure else 0.3]
    gate = Budget(probe=lambda: (load[0], 1), clock=lambda: now[0])
    monkeypatch.setattr(studio, "budget", gate)
    monkeypatch.setattr(studio_thumbnails, "budget", gate)
    gate.status(None)
    now[0] = 16
    p, folder = local_page
    for i in range(14, 24):
        Image.new("RGB", (192, 132), (i * 10, 40, 190)).save(folder / f"{i}.jpg")
    originals = {x.name: x.read_bytes() for x in folder.iterdir()}
    _open_sequence(p, folder)

    def preview(prompt, language):
        p.click("#askPhoto")
        p.fill("#promptText", prompt)
        p.click("#interpret")
        assert p.is_enabled("#execute"), p.inner_text("#answer")
        p.select_option("#planLanguage", language)

    preview("挑二十张", "en")
    assert "20 photos" in p.inner_text("#answer")
    p.click("#execute")
    p.wait_for_selector("#settings")
    assert p.input_value("#count") == "20"
    p.click("#apply")
    if sustained_pressure:
        p.wait_for_selector("#pauseResources")
        assert p.is_hidden("#handoff")
        assert "系统负载" in p.inner_text("#status")
        assert p.evaluate("job.draft.count===20 && !job.task && !job.applied")
        assert {x.name: x.read_bytes() for x in folder.iterdir()} == originals
        load[0] = 0.3
        now[0] += 17
        assert not gate.suspend_analysis(None)
        assert p.is_hidden("#handoff")
        p.click("#mainPick")
        assert p.input_value("#count") == "20"
        p.click("#apply")
    p.wait_for_selector("#handoff", timeout=30000)
    assert "精选 20" in p.inner_text("#counts")
    preview("show picks", "ja")
    assert p.locator("#planTargets img").count() == 5 and "+15" in p.inner_text("#planTargets")
    p.click("#execute")
    p.wait_for_function("() => filter==='selected' && visible.length===20")
    p.locator(".frame").first.click()
    p.keyboard.press("Shift+ArrowRight")
    selected = p.evaluate("[...chosen].map(i=>job.rows[i].name)")
    assert len(selected) == 2
    preview("比較", "en")
    assert p.locator("#planTargets img").evaluate_all("a=>a.map(i=>i.alt)") == selected
    p.click("#execute")
    p.wait_for_selector("#compare")
    assert p.evaluate("pairIndices.map(i=>job.rows[i].name)") == selected
    p.click("#compare [data-close]")
    preview("暖一点、导出两套尺寸", "ja")
    assert p.locator("#planTargets img").evaluate_all("a=>a.map(i=>i.alt)") == selected
    assert "2048 + 4096" in p.inner_text("#answer")
    p.click("#execute")
    p.wait_for_selector("#applySync:enabled")
    p.click("#applySync")
    p.wait_for_selector("#renderOut")
    assert "已应用配方" in p.inner_text("#destination")
    assert not list(studio._base().glob("*/sizes-*"))
    p.click("#writeOut")
    p.wait_for_selector("#destination:has-text('已输出两套')")
    paths = p.locator("#variantPaths p").all_inner_texts()
    assert len(paths) == 2
    from pathlib import Path

    for side, line in zip([2048, 4096], paths, strict=True):
        dimension, path = line.split(" · ", 1)
        assert dimension == f"{side} px" and f"max-{side}px" in path
        assert len(list(Path(path).glob("*.jpg"))) == 2
    assert set(p.input_value("#confirmed").splitlines()) == set(selected)
    assert {x.name: x.read_bytes() for x in folder.iterdir()} == originals


def test_assistant_rejects_replaced_output_selection_and_restores_cancelled_sizes(local_page):
    p, folder = local_page
    _open_sequence(p, folder)
    p.keyboard.press("Shift+ArrowRight")
    p.click("#detailView")
    p.click("#exportEdit")
    p.fill("#customSide", "800")
    p.click("#renderOut [data-close]")
    p.click("#askPhoto")
    p.fill("#promptText", "export 320 and 640 px")
    p.click("#interpret")
    p.click("#execute")
    p.wait_for_selector("#renderOut")
    p.evaluate("() => {chosen = new Set([1, 2])}")
    p.click("#writeOut")
    p.wait_for_selector("#destination:has-text('选区已变')")
    assert p.is_disabled("#writeOut") and not list(studio._base().glob("*/sizes-*"))
    p.click("#renderOut [data-close]")
    p.click("#exportEdit")
    assert p.is_enabled("#writeOut") and p.input_value("#customSide") == "800"
    assert p.input_value("#secondSide") == ""


def test_translated_edit_still_requires_scope_and_preview(local_page, monkeypatch):
    from pixcull import studio_assistant as assistant

    p, folder = local_page
    calls = []

    def query(cfg, prompt):
        calls.append(prompt)
        return dict(assistant.PROBES).get(prompt, "brighter")

    monkeypatch.setattr(assistant, "_query", query)
    _open_sequence(p, folder)
    p.keyboard.press("Shift+ArrowRight")
    p.click("#askPhoto")
    p.click("#setupModel")
    p.select_option("#vendor", "ollama")
    p.fill("#model", "demo")
    p.click("#testModel")
    p.wait_for_selector("#modelMode:text('个人模型')")
    for invalid in ("brighten 0001.cr3", "调亮 ../01.jpg", "export <script>", "brighten ID 9"):
        p.fill("#promptText", invalid)
        p.click("#interpret")
        assert p.is_disabled("#execute") and p.is_hidden("#countChoices")
    assert len(calls) == 4
    p.fill("#promptText", "éclaircir un peu")
    p.click("#interpret")
    p.wait_for_selector("#countChoices")
    assert p.is_disabled("#execute") and p.input_value("#promptText") == "éclaircir un peu"
    p.locator("#countChoices button").last.click()
    p.wait_for_selector("#execute:enabled")
    assert "0.3" in p.inner_text("#answer")
    assert p.locator("#planTargets img").count() == 2
    assert len(calls) == 5 and p.evaluate("job.revision") == 0


def test_taste_review_keyboard_roles_undo_paging_and_forget(local_page):
    p, folder = local_page
    _open_sequence(p, folder)
    p.click("#tasteHub")
    p.click("#tasteReview summary")
    p.wait_for_selector("#tasteReviewStatus:has-text('还没有记录')")
    assert p.is_hidden("#tasteRecordBody")
    p.select_option("#tasteRole", "lead")
    p.wait_for_function("()=>!saving && job.taste.role==='lead'")
    p.click("#tasteToggle")
    p.wait_for_selector("#tasteStart:enabled")
    p.click("#tasteSheet [data-close]")
    for i in range(7):
        p.click("#frame" + str(i))
        p.keyboard.press("3" if i % 2 else "1")
        p.wait_for_function("n=>!saving && job.taste.events===n", arg=i + 1)
    p.click("#undo")
    p.wait_for_function("()=>job.taste.events===8")
    p.click("#tasteHub")
    p.select_option("#tasteRole", "client")
    p.wait_for_function("()=>!saving && job.taste.role==='client'")
    rev = p.evaluate("job.revision")
    p.locator("#tasteReview summary").focus()
    p.keyboard.press("Enter")
    p.wait_for_selector("#tasteReviewStatus:has-text('客户还没有记录')")
    p.select_option("#tasteBrowseRole", "lead")
    p.wait_for_selector("#tasteTimeline li.revoked")
    assert [
        p.inner_text(i) for i in ("#tasteKept", "#tasteRejected", "#tasteCompared", "#tasteRevoked")
    ] == ["3", "3", "0", "1"]
    assert p.locator("#tasteTimeline li").count() == 5
    assert "06.jpg" in p.locator("#tasteTimeline li").first.inner_text()
    assert p.is_disabled("#tasteNewer")
    p.click("#tasteOlder")
    p.wait_for_selector("#tastePage:text('2 / 2')")
    assert p.is_disabled("#tasteOlder") and p.locator("#tasteTimeline li").count() == 2
    p.click("#tasteNewer")
    p.wait_for_selector("#tastePage:text('1 / 2')")
    assert p.input_value("#tasteRole") == "client"
    assert p.evaluate("job.revision") == rev
    p.once("dialog", lambda d: d.dismiss())
    p.click("#tasteForget")
    assert p.locator("#tasteTimeline li").count() == 5
    p.once("dialog", lambda d: d.accept())
    p.click("#tasteForget")
    p.wait_for_selector("#tasteSummary:has-text('0 条')")
    assert p.is_hidden("#tasteRecordBody") and p.locator("#tasteTimeline li").count() == 0
    assert p.is_disabled("#tasteExport") and p.is_disabled("#tasteForget")
    assert p.evaluate("job.rows.filter(r=>r.manual).length") == 6


def test_taste_review_ignores_late_reply_and_can_retry(local_page):
    page, folder = local_page
    _open_sequence(page, folder)
    page.click("#tasteHub")
    pending = []

    def intercept(route):
        data = route.request.post_data_json
        if data.get("action") == "tasteReview" and data["role"] == "photographer":
            pending.append(route)
        elif data.get("action") == "tasteReview" and data["role"] == "lead" and len(pending) == 1:
            pending.append(None)
            route.fulfill(status=503, json={"error": "模拟读取失败"})
        else:
            route.continue_()

    page.route("**/studio/api", intercept)
    with page.expect_request(lambda r: r.url.endswith("/studio/api")):
        page.click("#tasteReview summary")
    page.select_option("#tasteBrowseRole", "client")
    page.wait_for_selector("#tasteReviewStatus:has-text('客户还没有记录')")
    with page.expect_response(lambda r: r.url.endswith("/studio/api")):
        pending[0].fulfill(status=503, json={"error": "迟到的回复"})
    assert page.is_hidden("#tasteRetry") and "客户" in page.inner_text("#tasteReviewStatus")
    page.select_option("#tasteBrowseRole", "lead")
    page.wait_for_selector("#tasteRetry")
    assert page.is_hidden("#tasteRecordBody")
    page.click("#tasteRetry")
    page.wait_for_selector("#tasteReviewStatus:has-text('主摄还没有记录')")
    assert page.evaluate("job.revision") == 0


def test_taste_five_pairs_skip_retry_and_keyboard_choice(local_page):
    p, folder = local_page
    _open_sequence(p, folder)
    p.click("#tasteHub")
    p.click("#tasteToggle")
    p.wait_for_selector("#tasteStart:enabled")
    p.select_option("#tasteLimit", "5")
    p.route("**/studio/large/**", lambda r: r.fulfill(status=404, body="missing"))
    p.click("#tasteStart")
    p.wait_for_selector("#tasteReload")
    assert "1 / 5" in p.inner_text("#tasteStep")
    assert (
        p.locator("#tasteCards button:disabled").count() == 2
        and p.evaluate("job.taste.events") == 0
    )
    p.unroute("**/studio/large/**")
    p.click("#tasteReload")
    p.wait_for_selector("#tasteCards button:enabled")
    assert "1 / 5" in p.inner_text("#tasteStep")
    p.click("#tasteSkip")
    p.wait_for_selector("#tasteStep:text('2 / 5')")
    # The counter changes before both full-resolution images finish decoding.
    cards = p.locator("#tasteCards button")
    playwright.expect(cards.first).to_be_enabled()
    playwright.expect(cards.last).to_be_enabled()
    cards.first.focus()
    p.keyboard.press("ArrowRight")
    assert cards.last.evaluate("e=>e===document.activeElement")
    assert p.evaluate("job.taste.events") == 0
    p.keyboard.press("Enter")
    p.wait_for_selector("#tasteStep:text('3 / 5')")
    p.click("#tasteFinish")
    assert "已记录 1 组，跳过 1 组" in p.inner_text("#tastePracticeHint")
    assert p.is_hidden("#tasteTraining")
    p.click("#tasteReview summary")
    p.wait_for_selector("#tasteTimeline .tasteWinner")
    assert p.inner_text("#tasteCompared") == "1" and p.inner_text("#tasteRejected") == "0"
    assert p.evaluate("job.rows.every(r=>!r.manual)")
    assert p.evaluate("job.taste.events") == 1
    p.click("#tasteStart")
    p.wait_for_selector("#tasteStep:text('1 / 5')")
    assert p.evaluate("tasteRound.pairs.every(p=>!p.indices.includes(2)||!p.indices.includes(3))")
    p.click("#tasteToggle")
    p.wait_for_selector("#tasteToggle:text('开启记录')")
    assert p.is_hidden("#tasteTraining") and p.is_disabled("#tasteStart")


def test_style_scope_cannot_retarget_or_leave_local_rules_unforgettable(local_page):
    p, folder = local_page
    _open_sequence(p, folder)
    p.keyboard.press("Shift+ArrowRight")
    p.click("#tasteHub")
    p.click("#styleEditor summary")
    p.select_option("#styleScope", "group")
    p.wait_for_selector("#styleSave:enabled")
    assert p.is_disabled("#styleExport")
    p.focus("#style-detail")
    p.keyboard.press("ArrowRight")
    p.evaluate("()=> {chosen = new Set([1,2])}")
    p.click("#styleSave")
    p.wait_for_selector("#styleStatus:has-text('选区已变')")
    assert p.is_disabled("#styleSave") and p.is_disabled("#tasteForget")
    p.click("#styleRead")
    p.wait_for_selector("#styleSave:enabled")
    p.focus("#style-detail")
    p.keyboard.press("ArrowRight")
    p.click("#styleSave")
    p.wait_for_selector("#styleRestore:enabled")
    assert p.is_enabled("#styleExport") and p.is_enabled("#tasteForget")
    assert p.evaluate("job.taste.events") == 0
    p.once("dialog", lambda d: d.accept())
    p.click("#tasteForget")
    # The button is also disabled while the write is pending.
    p.wait_for_function("() => !styleEditor.open && tasteForget.disabled")
    # No stale weights or enabled writes between reopening and the delayed toggle event.
    assert p.is_disabled("#styleSave") and p.input_value("#style-detail") == "0"
    p.click("#styleEditor summary")
    p.wait_for_selector("#styleSave:enabled")
    assert p.input_value("#style-detail") == "0" and p.is_disabled("#styleClear")


def test_style_named_template_confirm_discover_and_clear(local_page):
    p, folder = local_page
    _open_sequence(p, folder)
    p.click("#tasteHub")
    p.click("#styleEditor summary")
    p.select_option("#styleScope", "purpose")
    p.fill("#styleContext", "相册 | 客选")
    p.click("#styleRead")
    p.wait_for_selector("#styleSave:enabled")
    p.focus("#style-frontal")
    p.keyboard.press("ArrowRight")
    p.once("dialog", lambda d: d.dismiss())
    p.click("#styleSave")
    assert p.is_hidden("#styleTemplate") and p.is_disabled("#styleClear")
    p.once("dialog", lambda d: d.accept())
    p.click("#styleSave")
    p.wait_for_selector("#styleTemplate")
    assert p.input_value("#styleTemplate") == "相册 | 客选"
    assert p.is_disabled("#tasteForget")
    p.select_option("#styleScope", "team")
    assert p.input_value("#styleContext") == "" and p.is_hidden("#styleLibrary")
    p.select_option("#styleScope", "purpose")
    p.wait_for_selector("#styleTemplate")
    p.select_option("#styleTemplate", label="相册 | 客选")
    p.wait_for_selector("#styleExport:enabled")
    assert (
        p.input_value("#style-frontal") == "1" and p.input_value("#styleContext") == "相册 | 客选"
    )
    with p.expect_download() as saved:
        p.click("#styleExport")
    doc = json.loads(saved.value.path().read_text())
    assert doc["weights"]["frontal"] == 1 and doc["role"] == "photographer"
    assert not {"photos", "indices", "events", "project"} & doc.keys()
    p.once("dialog", lambda d: d.accept())
    p.click("#styleClear")
    p.wait_for_selector("#styleTemplate", state="hidden")
    assert p.is_disabled("#styleClear") and p.is_disabled("#styleExport")
    assert p.evaluate("job.revision") == 0


def test_taste_group_order_shows_fallback_and_each_position_without_marking(
    local_page, monkeypatch
):
    p, folder = local_page
    view = studio._view

    def sample(*args, **kwargs):
        result = view(*args, **kwargs)
        for i, row in enumerate(result["rows"]):
            row["metrics"] = {"detail": 1 if i == 0 else 150}
            row["score"] = 0.51 if i == 0 else 0.50
        return result

    monkeypatch.setattr(studio, "_view", sample)
    _open_sequence(p, folder)
    p.keyboard.press("Shift+ArrowRight")
    p.click("#tasteHub")
    p.click("#tasteToggle")
    p.wait_for_selector("#tasteStart:enabled")
    p.click("#styleEditor summary")
    p.select_option("#styleScope", "group")
    p.wait_for_selector("#styleSave:enabled")
    p.check("#styleLearn")
    p.focus("#style-detail")
    p.keyboard.press("ArrowRight")
    assert p.get_attribute("#style-detail", "aria-valuetext") == "提高 1 级"
    p.click("#stylePreview")
    p.wait_for_selector(".tastePositions summary")
    assert "有效比较不足" in p.inner_text("#styleStatus")
    assert p.locator(".pcCompare figcaption").all_inner_texts() == ["00.jpg", "01.jpg"]
    p.locator(".tastePositions summary").focus()
    p.keyboard.press("Enter")
    p.wait_for_selector(".tastePositions li")
    assert p.locator(".tastePositions li").count() == 2
    assert p.locator(".tastePositions li[data-change=rise] > *").all_inner_texts() == [
        "01.jpg",
        "第 2 名",
        "第 1 名",
    ]
    p.focus("#style-detail")
    p.keyboard.press("ArrowLeft")
    assert not p.locator(".tastePositions").count()
    assert p.evaluate("job.taste.events===0 && job.revision===1 && job.rows.every(r=>!r.manual)")
    assert p.evaluate("[...chosen]") == [0, 1]


def test_taste_counts_only_observed_pick_badges_in_gallery(local_page, monkeypatch):
    from pixcull.studio_resources import Budget

    # Keep the gallery on the completed run rather than a system pressure draft.
    monkeypatch.setattr(studio, "budget", Budget(probe=lambda: (0, 1)))
    p, folder = local_page
    _open_sequence(p, folder)
    p.click("#tasteHub")
    p.click("#tasteToggle")
    p.wait_for_selector("#tasteStart:enabled")
    p.click("#tasteSheet [data-close]")
    p.click("#mainPick")
    p.fill("#count", "4")
    p.click("#apply")
    p.wait_for_selector("#handoff", timeout=30000)
    badge = p.locator('#viewport .tag[data-status="pick"]').first
    badge.scroll_into_view_if_needed()
    badge.locator("..").click()
    p.keyboard.press("1")
    p.wait_for_function("()=>!saving && job.taste.events===1")
    p.click("#tasteHub")
    p.click("#tasteReview summary")
    p.wait_for_selector("#tasteTimeline li")
    assert "显示过 1 个精选标记" in p.inner_text("#tasteTimeline")
    p.click("#tasteSheet [data-close]")
    p.click("#undo")
    p.wait_for_function("()=>!saving && job.taste.events===2")
    p.click("#tasteHub")
    p.click("#tasteReview summary")
    p.wait_for_selector("#tasteTimeline li.revoked")
    assert "展示 0 次" in p.inner_text("#tasteExplanation") and p.inner_text("#tasteKept") == "0"


def _rated_trials(monkeypatch):
    # The scoring signal is deliberately controlled. Everything after measurement is real.
    view = studio._view

    def distinct(*args, **kwargs):
        result = view(*args, **kwargs)
        for i, row in enumerate(result["rows"]):
            row.update(score=0.5, metrics={"people": [{"frontal": bool(i % 2)}]})
        result["groups"] = [{"indices": [i, i + 1], "kind": "burst"} for i in range(0, 14, 2)]
        return result

    monkeypatch.setattr(studio, "_view", distinct)


@pytest.mark.parametrize("reuse", [False, True])
def test_taste_candidate_can_revert_without_touching_rules_or_decisions(local_page, monkeypatch, reuse):
    p, folder = local_page
    _rated_trials(monkeypatch)
    if not reuse:
        for n in (14, 15):
            Image.new("RGB", (90, 70), (n, 190, 40)).save(folder / f"{n}.jpg")
    uid = studio.create("personal", folder)
    studio.command(
        {"id": uid, "revision": 0, "action": "setTaste", "enabled": True, "role": "lead"}
    )
    fifth = (0, 3) if reuse else (14, 15)
    for rev, (a, b) in enumerate(
        [(0, 1), (2, 3), (4, 5), (6, 7), fifth, (8, 9), (10, 11), (12, 13)], 1
    ):
        studio.command(
            {
                "id": uid,
                "revision": rev,
                "action": "tasteTrial",
                "indices": [a, b],
                "value": "preferred",
                "winner": b,
                "origin": "human",
            }
        )
    path = studio._project(uid) / "state.json"
    before = path.read_bytes()
    _open_sequence(p, folder)
    p.click("#tasteHub")
    p.click("#styleEditor summary")
    p.wait_for_selector("#stylePreview:enabled")
    assert not p.is_checked("#styleLearn")
    p.check("#styleLearn")
    p.click("#stylePreview")
    if reuse:
        p.wait_for_selector("#styleStatus:has-text('独立样本不足')")
        assert "6 个独立组" in p.inner_text("#styleStatus")
        assert p.is_hidden("#styleReturn") and path.read_bytes() == before
        return
    p.wait_for_selector("#styleModel[data-result=candidate]")
    assert [p.inner_text("#" + key) for key in ("styleBase", "styleProposed", "styleLoss")] == [
        "0 / 3",
        "3 / 3",
        "0",
    ]
    assert "正面角度 +2" in p.inner_text("#styleMeaning")
    assert p.locator(".tasteOrder").first.locator("figcaption").all_inner_texts() == [
        "00.jpg",
        "01.jpg",
    ]
    p.focus("#styleReturn")
    p.keyboard.press("Enter")
    p.wait_for_selector("#styleModel", state="hidden")
    p.wait_for_selector(".tasteOrder")
    assert p.locator(".tasteOrder").first.locator("figcaption").all_inner_texts() == [
        "00.jpg",
        "00.jpg",
    ]
    assert not p.is_checked("#styleLearn")
    p.check("#styleLearn")
    p.focus("#style-frontal")
    p.keyboard.press("ArrowRight")
    p.click("#stylePreview")
    p.wait_for_selector("#styleModel[data-result=noGain]")
    assert "沿用手动规则" in p.inner_text("#styleStatus") and p.is_hidden("#styleReturn")
    assert path.read_bytes() == before
    p.once("dialog", lambda d: d.accept())
    p.click("#tasteForget")
    p.wait_for_selector("#tasteToggle:text('开启记录')")
    p.wait_for_function("()=>!document.getElementById('styleMeaning').textContent")
    p.click("#tasteToggle")
    p.wait_for_selector("#tasteStart:enabled")
    p.click("#styleEditor summary")
    p.wait_for_selector("#stylePreview:enabled")
    p.check("#styleLearn")
    p.click("#stylePreview")
    p.wait_for_selector("#styleStatus:has-text('0 条有效比较')")
    assert p.is_hidden("#styleModel") and p.evaluate("job.rows.every(r=>!r.manual)")


@pytest.mark.parametrize("exit_kind", ["skip", "close", "undo"])
def test_taste_clarify_once_after_skip_close_undo_and_reopen(local_page, monkeypatch, exit_kind):
    p, folder = local_page
    _rated_trials(monkeypatch)
    _open_sequence(p, folder)
    p.click("#tasteHub")
    p.click("#tasteToggle")
    p.wait_for_selector("#tasteStart:enabled")

    def preview():
        p.click("#styleEditor summary")
        p.wait_for_selector("#stylePreview:enabled")
        p.click("#stylePreview")
        p.wait_for_selector(".tasteOrder")

    preview()
    assert "3 组" in p.inner_text("#styleClarify")
    p.click("#styleClarify")
    p.wait_for_selector("#tasteCards button:enabled")
    if exit_kind == "skip":
        p.click("#tasteSkip")
        p.click("#tasteFinish")
    if exit_kind == "undo":
        p.locator("#tasteCards button").first.click()
        p.wait_for_function("()=>!saving && job.taste.events===1")
    p.click("#tasteSheet [data-close]")
    if exit_kind == "undo":
        p.click("#undo")
        p.wait_for_function("()=>!saving && job.taste.events===2")
    p.reload()
    _open_sequence(p, folder)
    p.click("#tasteHub")
    preview()
    assert p.is_hidden("#styleClarify") and p.is_hidden("#stylePrompt")
    p.click("#tasteStart")
    p.wait_for_selector("#tasteCards button:enabled")
    assert p.evaluate("tasteRound.pairs.every(pair=>pair.indices.every(i=>i>=6))")
    assert p.evaluate("job.taste.events") == (2 if exit_kind == "undo" else 0)


def test_taste_preview_cancellation_stale_reply_and_retry(local_page, monkeypatch):
    p, folder = local_page
    _rated_trials(monkeypatch)
    _open_sequence(p, folder)
    p.click("#tasteHub")
    p.click("#tasteToggle")
    p.wait_for_selector("#tasteStart:enabled")
    p.click("#styleEditor summary")
    p.wait_for_selector("#stylePreview:enabled")
    p.check("#styleLearn")
    waiting = []

    def delay(route):
        if route.request.post_data_json["action"] == "tastePreview":
            waiting.append(route)
        else:
            route.continue_()

    p.route("**/studio/api", delay)
    for mode in ("cancel", "weight", "close", "error"):
        p.focus("#stylePreview")
        p.keyboard.press("Enter")
        p.wait_for_selector("#styleCancel")
        assert p.get_attribute("#styleResults", "aria-busy") == "true"
        assert p.evaluate("document.activeElement.id") == "styleCancel"
        assert waiting
        route = waiting.pop()
        if mode == "error":
            route.fulfill(status=400, json={"error": "复核失败"})
            p.wait_for_selector("#styleStatus:has-text('复核失败')")
            assert p.is_visible("#stylePreview")
            break
        result = route.fetch()
        with p.expect_response(
            lambda r: (
                r.url.endswith("/studio/api")
                and r.request.post_data_json["action"] == "tasteCancel"
            )
        ):
            if mode == "cancel":
                p.keyboard.press("Enter")
            elif mode == "weight":
                p.focus("#style-frontal")
                p.keyboard.press("ArrowRight")
            else:
                p.click("#styleEditor summary")
        route.fulfill(response=result)
        if mode == "close":
            p.click("#styleEditor summary")
            p.wait_for_selector("#stylePreview:enabled")
        assert not p.locator(".tasteOrder").count()
        assert p.is_hidden("#styleCancel") and p.is_hidden("#styleClarify")
    p.unroute("**/studio/api", delay)
    p.click("#stylePreview")
    p.wait_for_selector(".tasteOrder")
    assert p.evaluate("job.revision===1 && job.taste.events===0")


def test_brief_import_locate_edit_preview_confirm_reopen(local_page):
    page, folder = local_page
    _open_sequence(page, folder)
    page.click("#openBrief")
    raw = "  - [ ] 09:20–09:30 发布会 1张  \n\n  2. 10:10 茶歇 2–3张\n• 想拍 日落\n请勿公开 胸牌"
    page.set_input_files(
        "#briefFile",
        {"name": "agenda.md", "mimeType": "text/markdown", "buffer": ("\ufeff" + raw).encode()},
    )
    page.wait_for_selector("#briefStatus:has-text('已读取文件')")
    assert page.input_value("#briefText") == raw
    page.fill("#briefLimit", "2")
    page.click("#briefParse")
    page.wait_for_selector("#briefIssue")
    assert "最低张数" in page.inner_text("#briefIssue")
    assert page.is_hidden("#briefAssign") and page.is_disabled("#briefPlan")
    assert "第 3 行" in page.inner_text("#briefLine")
    page.click("#briefJump")
    selected = "el=>el.value.slice(el.selectionStart,el.selectionEnd)"
    assert page.eval_on_selector("#briefText", selected) == raw.splitlines()[2]
    cards = page.locator("#briefRows button")
    cards.first.focus()
    page.keyboard.press("Enter")
    assert page.evaluate("document.activeElement===document.querySelector('#briefRows button')")
    page.click("#briefPhotos [data-photo='0']")
    cards.last.click()
    page.click("#briefPhotos [data-photo='3']")
    cards.nth(1).click()
    page.click("#briefJump")
    page.keyboard.insert_text("  2. 10:10 茶歇 1张")
    assert page.is_hidden("#briefChoose") and page.is_disabled("#briefApply")
    page.click("#briefParse")
    page.wait_for_selector("#briefPhotos [data-photo='0'][aria-pressed=true]")
    assert "09:20–09:30" in cards.first.inner_text()
    assert "禁发" in cards.last.inner_text() and "关联 1 张" in cards.last.inner_text()
    assert "备选" in cards.nth(2).inner_text()
    cards.nth(1).click()
    page.click("#briefPhotos [data-photo='1']")
    page.click("#briefPlan")
    page.wait_for_selector("#briefResult")
    page.locator("#briefLedger button").last.click()
    assert page.eval_on_selector("#briefText", selected) == "请勿公开 胸牌"
    page.once("dialog", lambda d: d.dismiss())
    page.click("#briefApply")
    assert page.evaluate("!job.brief && job.revision===0")
    page.once("dialog", lambda d: d.accept())
    page.click("#briefApply")
    page.wait_for_selector("#briefSheet", state="hidden")
    assert page.evaluate("job.brief.forbidden") == [3] and page.evaluate("job.brief.indices") == [
        0,
        1,
    ]
    page.reload()
    _open_sequence(page, folder)
    page.click("#openBrief")
    assert page.input_value("#briefText") == raw.replace("2–3张", "1张")
    cards.nth(2).click()
    page.click("#briefJump")
    assert page.eval_on_selector("#briefText", selected) == "• 想拍 日落"


def test_brief_file_error_template_cancel_and_duplicate_rows_do_not_inherit_others(local_page):
    page, folder = local_page
    _open_sequence(page, folder)
    page.click("#openBrief")
    page.select_option("#briefType", "client")
    before = page.input_value("#briefText")
    page.once("dialog", lambda d: d.dismiss())
    page.select_option("#briefType", "travel")
    assert page.input_value("#briefType") == "client"
    for content in [b"\xff\xfe", b"\x00", b" " * 64, b"x" * 64001]:
        page.set_input_files(
            "#briefFile", {"name": "bad.txt", "mimeType": "text/plain", "buffer": content}
        )
        page.wait_for_selector("#briefStatus:has-text('原稿已保留')")
        assert page.input_value("#briefText") == before
    page.once("dialog", lambda d: d.dismiss())
    page.set_input_files(
        "#briefFile", {"name": "new.txt", "mimeType": "text/plain", "buffer": b"group"}
    )
    page.wait_for_function("()=>document.getElementById('briefFile').value===''")
    assert page.input_value("#briefText") == before
    page.fill("#briefText", "敬茶")
    page.click("#briefParse")
    page.click("#briefPhotos [data-photo='0']")
    page.fill("#briefText", "敬茶\n敬茶")
    page.click("#briefParse")
    page.wait_for_selector("#briefRows button:nth-child(2)")
    assert not page.locator("#briefPhotos [aria-pressed=true]").count()
    assert page.is_disabled("#briefPlan") and page.evaluate("job.revision") == 0


def _recall_fixture(monkeypatch):
    read = studio._rows

    def simulated(*args, **kwargs):
        rows = read(*args, **kwargs)
        for i, r in enumerate(rows):
            r.update(scene="general", score=0 if i == 6 else 0.75, metrics={"signature": {}})
        rows[0]["tag"] = "新娘"
        rows[1]["tag"] = "父亲"
        rows[2]["metrics"]["signature"]["at"] = 5
        rows[3]["tag"] = "新娘 父亲"
        rows[3]["metrics"]["signature"]["at"] = 45000
        rows[4]["metrics"]["error"] = "无法测量"
        rows[5]["manual"] = "cull"
        return rows

    monkeypatch.setattr(studio, "_rows", simulated)


def test_brief_recall_facets_undo_empty_and_unique_unlabelled_frame(local_page, monkeypatch):
    page, folder = local_page
    _recall_fixture(monkeypatch)
    _open_sequence(page, folder)
    page.click("#openBrief")
    page.fill("#briefText", "23:55-00:10 新娘和父亲合影")
    page.fill("#briefLimit", "1")
    page.click("#briefParse")
    page.wait_for_selector("#briefHint:has-text('4 条文字')")

    def facet(name):
        return page.locator(f"#briefFacets [data-filter='{name}']")

    def photos():
        return page.eval_on_selector_all(
            "#briefPhotos button[data-photo]", "nodes=>nodes.map(b=>+b.dataset.photo)"
        )

    facet("full").focus()
    page.keyboard.press("Enter")
    assert photos() == [3] and "时段外" in page.inner_text("#briefPhotos")
    facet("part").click()
    assert photos() == [0, 1] and "缺少时间" in page.inner_text("#briefPhotos")
    facet("clock").click()
    assert photos() == [2] and "仅时间匹配" in page.inner_text("#briefPhotos")
    facet("blocked").click()
    assert photos() == [4, 5]
    assert "不可读" in page.inner_text("#briefPhotos") and "淘汰" in page.inner_text("#briefPhotos")
    page.click("#briefPhotos [data-photo='4']")
    page.wait_for_selector("#briefBlocked:has-text('不能计入交付')")
    page.click("#briefLinkUndo")
    assert page.is_hidden("#briefBlocked") and page.is_disabled("#briefPlan")
    page.fill("#briefQuery", "06.jpg")
    page.wait_for_selector("#briefEmpty")
    page.click("#briefShowAll")
    assert page.input_value("#briefQuery") == "" and len(photos()) == 14
    page.fill("#briefQuery", "０６．ＪＰＧ")
    assert photos() == [6]
    page.click("#briefPhotos [data-photo='6']")
    page.click("#briefReset")
    assert page.is_disabled("#briefPlan")
    page.click("#briefLinkUndo")
    assert page.is_enabled("#briefPlan")
    page.click("#briefPlan")
    page.wait_for_selector("#briefResult")
    assert "06.jpg" in page.inner_text("#briefLedger")
    assert page.evaluate("!job.brief && job.revision===0")
    page.once("dialog", lambda d: d.accept())
    page.click("#briefApply")
    page.wait_for_selector("#briefSheet", state="hidden")
    assert page.evaluate("job.brief.indices") == [6]
    page.click("#undo")
    page.wait_for_function("()=>!saving&&!job.brief")
    assert page.evaluate("job.rows[5].manual==='cull' && !job.rows[6].manual")


def test_brief_recall_associated_subjects_are_hints_not_automatic_choices(local_page):
    page, folder = local_page
    _open_sequence(page, folder)
    page.click("#openBrief")
    page.fill("#briefText", "新娘\n父亲\n新娘与父亲合影")
    page.click("#briefParse")
    cards = page.locator("#briefRows button")
    page.click("#briefPhotos [data-photo='5']")
    cards.nth(1).click()
    page.click("#briefPhotos [data-photo='5']")
    cards.last.click()
    page.wait_for_selector("#briefHint:has-text('1 条文字')")
    page.click("#briefFacets [data-filter=full]")
    assert "来自关联 新娘、父亲" in page.inner_text("#briefPhotos")
    assert page.get_attribute("#briefPhotos [data-photo='5']", "aria-pressed") == "false"
    assert page.is_disabled("#briefPlan")
    cards.first.click()
    page.click("#briefReset")
    cards.last.click()
    page.wait_for_selector("#briefHint:has-text('1 条文字')")
    assert page.inner_text("#briefFacets [data-filter=full] b") == "0"
    assert page.inner_text("#briefFacets [data-filter=part] b") == "1"
    assert not page.locator("#briefPhotos [aria-pressed=true]").count()


def test_brief_recall_late_hints_keep_keyboard_target_and_manual_filter(local_page, monkeypatch):
    from pixcull import studio_brief

    page, folder = local_page
    original = studio_brief.recall
    started, release = threading.Event(), threading.Event()

    def slow(*args):
        started.set()
        assert release.wait(6)
        return original(*args)

    monkeypatch.setattr(studio_brief, "recall", slow)
    _open_sequence(page, folder)
    page.click("#openBrief")
    page.fill("#briefText", "06.jpg")
    page.click("#briefParse")
    try:
        assert started.wait(3)
        page.fill("#briefQuery", "0")
        page.focus("#briefPhotos [data-photo='2']")
        page.keyboard.press("Enter")
        first = page.locator("#briefPhotos button").first.get_attribute("data-photo")
    finally:
        release.set()
    page.wait_for_selector("#briefRecallAction:has-text('按线索排序')")
    assert page.input_value("#briefQuery") == "0"
    assert page.evaluate("document.activeElement.dataset.photo") == "2"
    assert page.locator("#briefPhotos button").first.get_attribute("data-photo") == first
    assert page.get_attribute("#briefPhotos [data-photo='2']", "aria-pressed") == "true"
    assert "全词匹配" in page.inner_text("#briefPhotos [data-photo='6']")


def test_brief_pin_is_reversible_and_survives_reparse_and_reopen(local_page):
    p, folder = local_page
    _open_sequence(p, folder)
    p.click("#openBrief")
    p.fill("#briefText", "交换戒指 1张\n敬茶 1张")
    p.fill("#briefLimit", "2")
    p.click("#briefParse")
    p.click("#briefPhotos [data-photo='0']")
    p.click("#briefPhotos [data-photo='5']")
    p.click("#briefPins summary")
    p.wait_for_selector("#briefPinChoice option[value='5']", state="attached")
    p.select_option("#briefPinChoice", "5")
    p.click("#briefPin")
    p.wait_for_selector("#briefPin:text('取消指定')")
    p.click("#briefLinkUndo")
    assert p.inner_text("#briefPinCount") == "0 / 1"
    p.click("#briefPin")
    p.click("#briefPins summary")
    p.click("#briefPhotos [data-photo='5']")
    assert p.input_value("#briefPinChoice") == "5"
    assert p.inner_text("#briefPin") == "取消指定"
    p.click("#briefReset")
    assert p.get_attribute("#briefPhotos [data-photo='5']", "aria-pressed") == "true"
    p.click("#briefLinkUndo")
    p.fill("#briefText", "\n交换戒指 1张\n敬茶 1张")
    p.click("#briefParse")
    p.wait_for_selector("#briefPinCount:has-text('1 / 1')")
    p.locator("#briefRows button").last.click()
    p.click("#briefPhotos [data-photo='5']")
    p.click("#briefPins summary")
    p.wait_for_selector("#briefPinHelp:has-text('第 2 行')")
    assert p.is_disabled("#briefPin")
    p.click("#briefPlan")
    p.wait_for_selector("#briefConflict[data-reason=overlap]")
    assert p.is_disabled("#briefApply") and p.locator("#briefFixes button").count() == 2
    p.locator("#briefFixes button").last.click()
    assert p.evaluate(
        "document.activeElement===document.querySelector('#briefRows button:last-child')"
    )
    p.click("#briefPhotos [data-photo='1']")
    assert p.is_hidden("#briefConflict")
    p.click("#briefPlan")
    p.wait_for_selector("#briefResult")
    assert p.locator("#briefTotals b").all_inner_texts() == ["2", "1", "0", "0"]
    assert not p.locator("#briefOut option[value='5']").count()
    assert "指定交付 · 05.jpg" in p.inner_text("#briefTight")
    p.once("dialog", lambda d: d.accept())
    p.click("#briefApply")
    p.wait_for_selector("#briefSheet", state="hidden")
    assert p.evaluate("job.brief.coverage") == [[5], [1]]
    p.reload()
    _open_sequence(p, folder)
    p.click("#openBrief")
    assert p.inner_text("#briefPinCount") == "1 / 1"
    p.click("#briefPins summary")
    assert p.locator("#briefPinChoice option[value='5']").inner_text() == "已指定 · 05.jpg"
    p.click("#briefSheet [data-close]")
    p.click("#undo")
    p.wait_for_function("()=>!saving&&!job.brief")


def test_brief_explains_target_conflict_and_retries_timeout_without_applying(
    local_page, monkeypatch
):
    from types import SimpleNamespace

    import scipy.optimize

    p, folder = local_page
    _open_sequence(p, folder)
    p.click("#openBrief")
    p.fill("#briefText", "敬茶 1张\n合影 1张")
    p.fill("#briefLimit", "1")
    p.click("#briefParse")
    p.click("#briefPhotos [data-photo='0']")
    p.locator("#briefRows button").last.click()
    p.click("#briefPhotos [data-photo='1']")
    p.click("#briefPlan")
    p.wait_for_selector("#briefConflict[data-reason=quota]")
    p.click("#briefFixes button:has-text('检查目标张数')")
    assert p.evaluate("document.activeElement.id") == "briefLimit"
    p.fill("#briefLimit", "2")
    original = scipy.optimize.milp
    monkeypatch.setattr(scipy.optimize, "milp", lambda *a, **k: SimpleNamespace(status=1))
    p.click("#briefPlan")
    p.wait_for_selector("#briefConflict[data-reason=timeout]")
    assert p.is_hidden("#briefResult") and p.is_disabled("#briefApply")
    assert p.evaluate("job.revision===0&&!job.brief")
    monkeypatch.setattr(scipy.optimize, "milp", original)
    p.click("#briefFixes button:has-text('重试整组预览')")
    p.wait_for_selector("#briefResult")
    assert p.is_hidden("#briefConflict") and p.is_enabled("#briefApply")
    assert p.evaluate("job.revision===0&&!job.brief")


def test_brief_grid_paging_previews_real_delta_and_resets_on_client_edit(local_page, monkeypatch):
    page, folder = local_page
    _recall_fixture(monkeypatch)
    _open_sequence(page, folder)
    page.click("#openBrief")
    page.fill("#briefText", "嘉宾 1张")
    page.fill("#briefLimit", "10")
    page.click("#briefParse")
    for i in [0, 6]:
        page.click(f"#briefPhotos [data-photo='{i}']")
    page.click("#briefPlan")
    page.wait_for_selector("#briefResult")
    original = page.inner_text("#briefLedger")
    page.click("#briefGridView")
    assert page.is_hidden("#briefDetails") and page.locator("#briefCards figure").count() == 9
    page.focus("#briefNext")
    page.keyboard.press("Enter")
    assert page.inner_text("#briefPage") == "2 / 2"
    assert page.locator("#briefCards figure").count() == 1 and page.is_disabled("#briefNext")
    page.click("#briefPrev")
    page.click("#briefGridView")
    assert page.is_visible("#briefDetails")
    assert "00.jpg" in original
    page.select_option("#briefOut", "0")
    page.select_option("#briefIn", "6")
    page.click("#briefSwap")
    page.wait_for_selector("#briefDelta:has-text('第 1 行')")
    assert "06.jpg" in page.inner_text("#briefLedger") and "-0.75" in page.inner_text("#briefDelta")
    assert page.locator("#briefTable [role=columnheader]").count() == 4
    page.click("#briefSwapUndo")
    page.wait_for_selector("#briefApply:enabled")
    assert page.is_hidden("#briefDelta") and page.inner_text("#briefLedger") == original
    assert page.locator("#briefTotals b").first.inner_text() == "1"
    page.click("#briefSheet summary:has-text('客户改选')")
    page.fill("#clientDrop", "00.jpg")
    assert page.is_disabled("#briefApply") and page.is_hidden("#briefResult")
    page.click("#briefPlan")
    page.wait_for_selector("#briefLedger:has-text('06.jpg')")
    assert "禁发" in page.inner_text("#briefTable [data-frame='0']")
    assert page.evaluate("!job.brief&&job.revision===0")


def test_brief_restores_export_mapping_not_verdict_and_rejects_stale_receipt(local_page):
    from pathlib import Path

    from pixcull.studio_edit import receipt_path

    p, folder = local_page
    _open_sequence(p, folder)
    p.click("#openBrief")
    p.fill("#briefText", "敬茶 1张")
    p.fill("#briefLimit", "2")
    p.click("#briefParse")
    p.click("#briefPhotos [data-photo='0']")
    p.click("#briefPlan")
    p.wait_for_selector("#briefResult")
    p.select_option("#briefOut", "1")
    p.select_option("#briefIn", "3")
    p.click("#briefSwap")
    p.wait_for_selector("#briefDelta")
    p.once("dialog", lambda d: d.accept())
    p.click("#briefApply")
    p.wait_for_selector("#briefSheet", state="hidden")
    p.click("#openBrief")
    p.click("#briefResume")
    p.click("#writeOut")
    p.wait_for_selector("#destination:text('已输出 2 张')")
    directory = Path(p.input_value("#deliveryPath"))
    assert directory.is_relative_to(studio._base())

    def reopen():
        p.reload()
        _open_sequence(p, folder)
        p.click("#openBrief")
        p.click("#briefPlan")
        p.wait_for_selector("#briefResult")
        assert p.locator("#briefTable [data-frame='3']").count() == 1
        assert p.locator("#briefTable [data-frame='1']").count() == 0
        assert "原方案" in p.inner_text("#briefStatus")

    reopen()
    p.wait_for_selector("#briefTable:has-text('曾输出')")
    assert "已核" not in p.inner_text("#briefTable")
    p.click("#briefVerify")
    p.click("#batchSizes button")
    p.wait_for_selector("#batchSizes [aria-pressed=true]")
    p.click("#deliveryForm [type=submit]")
    p.wait_for_selector("#checkSummary:has-text('本次核对通过')")
    p.click("#finished [data-close]")
    p.wait_for_selector("#briefTable:has-text('上次已核')")
    reopen()
    p.wait_for_selector("#briefTable:has-text('曾输出')")
    assert "已核" not in p.inner_text("#briefTable")
    receipt_path(directory).write_bytes(b"{}")
    reopen()
    p.wait_for_selector("#briefReceiptNote:has-text('凭据已变更')")
    assert "已核" not in p.inner_text("#briefTable") and "曾输出" not in p.inner_text("#briefTable")


def test_voice_reader_resumes_at_last_verified_word_only(local_page):
    p, folder = local_page
    _open_sequence(p, folder)
    _audio_sandbox(p)
    p.evaluate("()=>{window.SpeechSynthesisUtterance=class {constructor(text){this.text=text}}}")
    p.click("#askPhoto")
    p.fill("#promptText", "暖一点、导出两套尺寸")
    p.click("#interpret")
    p.locator("#audioOptions > summary").click()
    p.click("#readPlan")
    full = p.inner_text("#answer")
    assert "2048" in full
    p.evaluate(
        """()=>{window.stale=lastSpeech; stale.onboundary({charIndex:stale.text.indexOf('2048')})}"""
    )
    p.click("#stopRead")
    assert p.inner_text("#readPlan") == "继续朗读"
    p.click("#readPlan")
    p.evaluate("()=>stale.onend()")
    assert p.is_enabled("#stopRead") and p.evaluate("lastSpeech.text").startswith("2048")
    p.click("#stopRead")
    p.select_option("#planLanguage", "en")
    assert p.inner_text("#readPlan") == "朗读"
    p.select_option("#planLanguage", "zh")
    p.click("#readPlan")
    assert p.evaluate("lastSpeech.text") == full
    p.click("#stopRead")
    assert p.inner_text("#readPlan") == "从头朗读"
    p.fill("#promptText", "只看未标记")
    assert p.is_disabled("#readPlan") and p.inner_text("#readPlan") == "朗读"


def test_voice_bystander_cannot_approve_even_during_confirmation(local_page, monkeypatch):
    from pixcull import studio_assistant

    p, folder = local_page
    _open_sequence(p, folder)
    _audio_sandbox(p)
    words = iter(["导出两套尺寸", "好的", "确认", "yes", "うん", "停止"])
    monkeypatch.setattr(studio_assistant, "hear", lambda _: {"text": next(words)})
    p.evaluate("""()=>{
        const orig=api; window.writes=[];
        api=(op,args)=>{
          if(op==='verifyPlan')return new Promise(resolve=>window.releaseCheck=()=>resolve({current:true}));
          if(['export','syncApply'].includes(op))writes.push(op);
          return orig(op,args);
        };
    }""")
    p.click("#askPhoto")
    p.click("#voice")
    p.wait_for_selector("#listening:text('正在听')")
    speak = "async()=>{await feed(.4,5);await feed(0,8)}"
    p.evaluate(speak)
    p.wait_for_selector("#execute:enabled")
    p.click("#execute")
    p.wait_for_selector("#execute:text('核对中')")
    for _word in ["好的", "确认", "yes", "うん"]:
        p.evaluate(speak)
        assert p.is_disabled("#execute") and not p.is_visible("#renderOut")
    p.evaluate("()=>releaseCheck()")
    p.evaluate(speak)
    assert not p.is_visible("#renderOut")
    assert p.evaluate("!writes.length && job.revision===0 && !voiceSession")


def test_stable_caption_is_a_hint_and_cannot_choose_a_quantity(local_page):
    p, folder = local_page
    _open_sequence(p, folder)
    _audio_sandbox(p)
    p.evaluate("""()=>{
      const orig=api;
      window.part=0;
      api=(op,args)=>op==='hear'?Promise.resolve({text:args.partial?
        ['挑十二张','挑十二张','挑十二张不对'][part++]:'不是十二张是六张'}):orig(op,args);
    }""")
    p.click("#askPhoto")
    p.click("#voice")
    p.wait_for_selector("#listening:text('正在听')")
    for caption in ["挑十二张", "预估 12 / 14 张", "挑十二张不对"]:
        p.evaluate("()=>feed(.5,32)")
        p.wait_for_selector(f"#partialSpeech:text('{caption}')", timeout=2500)
        assert ("预估" in p.inner_text("#partialSpeech")) == caption.startswith("预估")
        assert p.is_disabled("#execute") and p.is_hidden("#planCard")
        assert not p.input_value("#promptText") and p.evaluate("job.revision===0")
    p.evaluate("()=>feed(0,8)")
    assert "6 张" in p.inner_text("#answer") and not p.inner_text("#partialSpeech")
    assert p.is_hidden("#settings") and p.is_enabled("#execute")


def test_pair_assistant_position_chips_are_local_read_only_and_clearable(local_page):
    p, folder = local_page
    _open_sequence(p, folder)
    p.click("#pickPair")
    p.click("#pairAsk")
    p.click("#examples button:text('右边这张')", timeout=2500)
    assert p.locator("#planTargets figure").count() == 2
    assert p.locator("#planTargets [data-target=true] img").get_attribute("alt") == "01.jpg"
    assert p.inner_text("#execute") == "返回比片"
    p.click("#clearPairMarks")
    assert p.is_hidden("#planTargets") and p.is_disabled("#execute")
    assert p.evaluate("job.revision===0")
    for text, label in [
        ("左边这张", "00.jpg"),
        ("the one on the right", "01.jpg"),
        ("左の写真", "00.jpg"),
    ]:
        p.fill("#promptText", text)
        p.click("#interpret")
        assert p.locator("#planTargets [data-target=true] img").get_attribute("alt") == label
    p.select_option("#planLanguage", "en")
    assert "Left" in p.inner_text("#planTargets") and p.inner_text("#execute") == "Back to compare"
    p.click("#execute")
    p.wait_for_selector("#copilot", state="hidden")
    assert p.is_visible("#compare") and p.evaluate("job.revision===0")
    p.click("#pairAsk")
    p.fill("#promptText", "锁定左边这张")
    p.click("#interpret")
    p.click("#execute")
    p.wait_for_selector("#compare", state="hidden")
    assert p.evaluate("job.rows[0].manual==='keep' && job.rows[1].manual!=='keep'")
    p.click("#askPhoto")
    assert not p.locator("#examples button:text('右边这张')").count()


def test_pair_assistant_delayed_voice_cannot_retarget_moved_frames(local_page):
    p, folder = local_page
    _open_sequence(p, folder)
    _audio_sandbox(p)
    p.click("#pickPair")
    p.click("#pairAsk")
    p.click("#audioOptions summary")
    p.uncheck("#readVoice")
    p.evaluate("""()=>{const orig=api;api=(op,args)=>op==='hear'?
        new Promise(resolve=>window.lateVoice=resolve):orig(op,args)}""")
    p.click("#voice")
    p.wait_for_selector("#listening:text('正在听')")
    p.evaluate("async()=>{await feed(.4,4);void feed(0,8)}")
    p.wait_for_selector("#voiceWait:visible")
    p.evaluate("()=>{stepPair(1);lateVoice({text:'锁定右边这张'})}")
    assert p.is_hidden("#voiceWait") and p.is_disabled("#execute")
    assert "比片已切换" in p.inner_text("#answer")
    assert p.is_hidden("#planTargets") and p.evaluate("typeof lastSpeech==='undefined'")
    p.click("#examples button:text('右边这张')")
    assert p.locator("#planTargets [data-target=true] img").get_attribute("alt") == "03.jpg"
    assert p.evaluate("typeof lastSpeech==='undefined' && job.revision===0")


# Shared vocabulary for the audio lab. A deterministic final transcript isolates
# parser/preview faults from ASR errors. Do not count these as speech recognition.
_VOICE_INTENTS = [
    ("下一张", "next photo", "次の写真", "下一张"),
    ("上一张", "previous photo", "前の写真", "上一张"),
    ("原尺寸", "zoom to one to one", "等倍で見せて", "1:1"),
    ("回到网格", "back to grid", "一覧に戻って", "回到图库"),
    ("标记待定", "mark this as maybe", "この写真を保留にして", "仅标待定"),
    ("相似照片", "show similar photos", "これに似た写真を見せて", "打开分组"),
    ("对比这两张", "compare these two", "この2枚を並べて比べて", "并排比片"),
    ("提亮半档", "preview half a stop brighter", "この写真を半段明るくして見せて", "半档"),
    ("预览竖版四比五", "preview a portrait four by five crop", "縦の4対5でプレビューして", "4:5"),
    (
        "用JPEG导出选中项",
        "export selected photos as JPEG",
        "選択した写真をJPEGで書き出して",
        "JPEG",
    ),
    (
        "长边设为两千像素",
        "set the long edge to two thousand pixels",
        "長辺を2000ピクセルにして",
        "2000 px",
    ),
    ("给预览版加水印", "watermark the proofs", "確認用の写真だけに透かしを入れて", "水印"),
    (
        "查看选片偏好",
        "what selection preferences have you saved",
        "私の選び方をどう記憶している",
        "偏好",
    ),
    ("打开拍摄清单", "open the shot list", "撮影リストを開く", "拍摄清单"),
    (
        "先别导出，检查漏片",
        "do not export yet, check for missing photos",
        "まだ書き出さずに不足を確認して",
        "不输出",
    ),
    ("核对成品", "verify delivery", "納品確認", "独立成品核对"),
    ("挑十二张", "pick twelve photos", "12枚を選んで", "12 张"),
    ("不是十二张，是六张", "six, not twelve", "12枚じゃなくて6枚にして", "6 张"),
    ("只看闭眼", "show closed eyes", "目つぶり", "筛选 闭眼"),
    ("只看模糊", "show blurry photos", "ピンぼけ", "人脸模糊"),
    ("只看过曝", "show overexposure", "白飛び", "筛选 过曝"),
    ("只看欠曝", "show underexposure", "黒つぶれ", "筛选 欠曝"),
    ("只看未标记", "show untagged", "未設定", "无标签"),
    ("只看已精修", "show edited", "編集済み", "已精修"),
    ("只看重复", "show duplicates", "重複", "相同文件"),
    ("只看精选", "show picks", "厳選", "精选"),
    ("排除闭眼", "show photos without closed eyes", "目つぶりを除く", "检测正常"),
    ("调亮0.3档", "brighten 0.3", "0.3明るく", "曝光 EV 0.3"),
    ("调暗0.5档", "darken 0.5", "0.5暗く", "曝光 EV -0.5"),
    ("暖一点", "warmer", "暖かく", "冷暖 15"),
    ("冷一点", "cooler", "寒色に", "冷暖 -15"),
    ("黑白", "monochrome", "白黒", "饱和度 -100"),
    ("导出两套尺寸", "export two sizes", "2サイズで書き出して", "2048 + 4096"),
    (
        "暖一点、导出两套尺寸",
        "warmer and export two sizes",
        "暖かくして2サイズで書き出す",
        "分两步确认",
    ),
]
_PAIR_INTENTS = [
    ("左边这张", "the one on the left", "左の写真", "左图"),
    ("右边这张", "the one on the right", "右の写真", "右图"),
    ("锁定右边那张", "lock the one on the right", "右の写真を固定して", "标为保留"),
    ("两张都留", "keep both", "両方とも残して", "保留当前比片的两张"),
    ("一起放大看眼睛", "zoom in on the eyes in both", "両方の目元を拡大して", "手动对焦"),
    (
        "为什么推荐左边这张",
        "why do you prefer the left one",
        "左の写真を勧める理由は何",
        "左右评分",
    ),
]


def test_synthetic_final_transcripts_reach_only_expected_previews(local_page):
    from statistics import median

    page, folder = local_page
    _open_sequence(page, folder)
    page.keyboard.press("Shift+ArrowRight")
    _audio_sandbox(page)
    page.evaluate("""()=>{
        const real=api;
        window.unsafe=[];
        api=(op,q)=>{
            if(op==='hear') return Promise.resolve({text:window.testUtterance});
            if(['voiceCancel','voiceLanguages'].includes(op))return real(op,q);
            unsafe.push(op);
            throw Error('试验未授权任何操作');
        }
    }""")
    outcomes = []
    for entry, items in [("askPhoto", _VOICE_INTENTS), ("pairAsk", _PAIR_INTENTS)]:
        if entry == "pairAsk":
            page.click("#pickPair")
        page.click("#" + entry)
        if not page.evaluate("document.querySelector('#audioOptions').open"):
            page.click("#audioOptions summary")
        page.uncheck("#readVoice")
        page.click("#voice")
        page.wait_for_selector("#listening:text('正在听')")
        outcomes.extend(
            page.evaluate(
                """async items=>{
           const results=[];
           // Each language must interrupt its own 12-photo preview. Repeating
           // the same correction after another language already changed the
           // count is a stale turn, covered separately.
           for(const lang of [0,1,2]){
             for(const row of items){
               window.testUtterance=row[lang];
               const t=performance.now();
               await feed(.4,5);await feed(0,8);
               const clarify=/^(曝光 EV|冷暖|饱和度) /.test(row[3]);
               const choices=document.querySelectorAll('#countChoices button');
               const scoped=choices.length===2 && document.querySelector('#execute').disabled;
               if(clarify&&scoped)choices[0].click();
               const answer=document.querySelector('#answer').textContent;
               const ok=scoped===clarify && answer.includes(row[3])&&!document.querySelector('#execute').disabled &&
                  (!clarify||document.querySelectorAll('#planTargets img').length===1);
               results.push({lang,ms:performance.now()-t,ok,command:row[lang],answer});
             }
           }
           return results
        }""",
                items,
            )
        )
        assert page.evaluate(
            "unsafe.length===0 && job.revision===0 && typeof lastSpeech==='undefined'"
        )
        page.click("#copilot [data-close]")
    for i, lang in enumerate(["zh", "en", "ja"]):
        group = [r for r in outcomes if r["lang"] == i]
        times = sorted(r["ms"] for r in group)
        assert len(times) == len({r["command"] for r in group}) == 40
        print("transcript-preview", lang, sum(r["ok"] for r in group), median(times), times[37])
    failed = [r["command"] for r in outcomes if not r["ok"]]
    assert not failed, ", ".join(failed)


def test_unclear_spoken_parameters_never_inherit_defaults(local_page):
    page, folder = local_page
    _open_sequence(page, folder)
    _audio_sandbox(page)
    page.click("#askPhoto")
    page.click("#voice")
    page.wait_for_selector("#listening:text('正在听')")
    page.evaluate("""()=>{
      const real=api;
      api=(op,q)=>op==='hear'?Promise.resolve({text:testResult}):real(op,q)
    }""")

    def preview(heard):
        page.evaluate(
            "async value=>{window.testResult=value;await feed(.4,5);await feed(0,8)}", heard
        )
        assert page.input_value("#promptText") == heard
        return page.inner_text("#answer")

    for heard in (
        "提亮办档",
        "知看已精选",
        "brighten by five stops",
        "二段明るく",
        "调亮 0 点 2 档",
        "用 chaad 导出选中项",
        "export as jay peg",
        "未指定形式で書き出して",
        "この写真を判断明るくしてみせて。",
        "選択した写真をドジペックで書き出して。",
        "書き出し禁止",
    ):
        answer = preview(heard)
        assert page.is_disabled("#execute"), (heard, answer)
        assert "曝光 EV 0.3" not in answer and "打开输出设置" not in answer
        assert page.is_hidden("#renderOut") and page.is_hidden("#settings")
    for heard, expected in (
        ("温かく。", "冷暖 15"),
        ("6. Not 12.", "6 张"),
        ("Show over exposure.", "过曝"),
        ("Show under exposure.", "欠曝"),
        ("まだ書き出さずに、不足を確認して。", "不输出"),
        ("縦の4対5で、プレビューして。", "4:5"),
        ("私の選び方を、どう記憶している。", "偏好"),
        ("Zoom to 1 to 1.", "1:1"),
        ("Mark this as may be.", "仅标待定"),
        ("Preview a portrait 4x5 crop.", "4:5"),
        ("压暗零点五档", "曝光 EV -0.5"),
        ("调亮零点六五档", "曝光 EV 0.65"),
        ("用 JPEG 导出选中项", "JPEG"),
        ("预览数版四比五", "4:5"),
        ("给预览板加水印", "水印"),
        ("提亮半档", "半档"),
        ("export 1200 and 2400 px", "1200 + 2400"),
    ):
        answer = preview(heard)
        assert page.is_enabled("#execute") and expected in answer, (heard, answer)
    assert page.inner_text("#execute") == "核对输出设置"
    assert "需手动确认" in page.inner_text("#planScope") and page.is_hidden("#renderOut")
    assert page.evaluate("job.revision===0 && !job.recentExport")


def _open_field_voice(page, *, pair=False):
    _audio_sandbox(page)
    if pair:
        page.click("#pickPair")
    page.click("#pairAsk" if pair else "#askPhoto")
    page.fill("#promptText", "核对成品")
    page.click("#audioOptions summary")
    page.select_option("#talkMode", "field")
    assert "每句后暂停" in page.inner_text("#talkNote")
    page.uncheck("#readVoice")
    page.evaluate("""()=>{
      const orig=api;
      window.heard=[];
      window.actions=[];
      provider='fake-local-only';
      api=(op,args)=>{
        actions.push(op);
        if (op==='hear') return new Promise(r=>heard.push(r));
        if (op==='translate') throw Error('never send speech');
        return orig(op,args);
      };
      window.utter=async()=>{await feed(.4,6);void feed(0,8)};
    }""")
    page.click("#voice")
    page.wait_for_selector("#listening:text('正在听')")
    assert page.is_disabled("#talkMode")


def test_voice_field_stops_before_reply_and_rearms_only_on_request(local_page):
    p, folder = local_page
    _open_sequence(p, folder)
    _open_field_voice(p)
    p.evaluate("utter()")
    p.wait_for_selector("#voiceWait:visible")
    assert p.evaluate("!inputTrack.enabled && voiceSession.paused && heard.length===1")
    assert p.inner_text("#listenPause") == "再说一句"
    p.evaluate("utter()")
    assert p.evaluate("heard.length===1")
    p.click("#listenPause")
    assert p.evaluate("inputTrack.enabled && actions.includes('voiceCancel')")
    p.evaluate("utter()")
    p.evaluate("()=>heard[0]({text:'挑十二张'})")
    assert p.is_visible("#voiceWait") and p.is_disabled("#execute")
    p.evaluate("()=>heard[1]({text:'不是十二张是六张'})")
    p.wait_for_selector("#execute:enabled")
    assert "6 张" in p.inner_text("#answer")
    assert p.evaluate("!inputTrack.enabled && job.revision===0")
    p.click("#listenPause")
    assert p.is_disabled("#execute") and p.input_value("#promptText") == "核对成品"
    p.evaluate("utter()")
    p.evaluate("()=>heard[2]({text:'6. Not 12.'})")
    p.click("#execute")
    p.wait_for_selector("#settings:visible")
    assert p.input_value("#count") == "6"
    assert p.evaluate("!voiceSession && inputTrack.stops===1 && job.revision===0")


def test_voice_field_keeps_output_edits_and_unrecognized_speech_out_of_plans(local_page):
    p, folder = local_page
    _open_sequence(p, folder)
    _open_field_voice(p)
    for i, text in enumerate(
        [
            "导出两套尺寸",
            "Export two sizes.",
            "2サイズで書き出して。",
            "挑出两套尺寸",
            "给预览版加水印",
            "暖一点、导出两套尺寸",
            "用JPEG导出选中项",
            "提亮半档",
            "标记待定",
            "撤销",
            "挑三张还是四张",
            "unexpected noise",
            "",
        ]
    ):
        if i:
            p.evaluate("()=>{inputTrack.enabled=true}")
            p.click("#voice")
            p.wait_for_selector("#listening:text('正在听')")
        p.evaluate("utter()")
        p.evaluate("s=>heard.shift()({text:s})", text)
        p.wait_for_selector("#voiceNotice:text('已停止收音')")
        assert p.evaluate("!voiceSession && !voiceDraft && !inputTrack.enabled && job.revision===0")
        assert p.is_hidden("#planCard") and p.is_disabled("#execute")
        assert p.is_hidden("#countChoices") and p.is_hidden("#renderOut")
        assert p.input_value("#promptText") == "核对成品"
        assert p.locator("#promptText:focus").count() == 1
    assert not set(p.evaluate("actions")).intersection(
        {"verifyPlan", "translate", "manual", "export", "syncApply", "undo"}
    )
    p.fill("#promptText", "导出两套尺寸")
    p.click("#interpret")
    assert p.is_hidden("#voiceNotice") and p.is_enabled("#execute")
    p.click("#execute")
    p.wait_for_selector("#renderOut:visible")
    assert p.evaluate("!job.recentExport && job.revision===0")


def test_voice_field_read_only_pair_cannot_become_a_verdict(local_page):
    p, folder = local_page
    _open_sequence(p, folder)
    _open_field_voice(p, pair=True)
    p.evaluate("utter()")
    p.evaluate("()=>heard.shift()({text:'右边这张'})")
    p.wait_for_selector("#execute:enabled")
    assert p.locator("#planTargets [data-target=true] img").get_attribute("alt") == "01.jpg"
    p.click("#listenPause")
    p.evaluate("utter()")
    p.evaluate("()=>heard.shift()({text:'锁定右边这张'})")
    p.wait_for_selector("#voiceNotice:visible")
    assert p.is_disabled("#execute") and p.is_hidden("#planTargets")
    assert p.evaluate("!voiceSession && job.revision===0 && !actions.includes('manual')")


def test_voice_escape_revokes_late_permission_transcription_and_playback(local_page):
    p, folder = local_page
    _open_sequence(p, folder)
    _open_field_voice(p)
    p.evaluate("utter()")
    p.wait_for_selector("#voiceWait:visible")
    p.keyboard.press("Escape")
    p.wait_for_selector("#voiceNotice:visible")
    p.evaluate("()=>heard.shift()({text:'挑六张'})")
    assert p.evaluate("!voiceSession && inputTrack.stops===1 && actions.includes('voiceCancel')")
    assert p.is_hidden("#voiceWait") and p.is_disabled("#execute")
    assert p.input_value("#promptText") == "核对成品"
    p.evaluate("()=>{navigator.mediaDevices.getUserMedia=()=>new Promise(r=>window.grant=r)}")
    p.click("#voice")
    p.keyboard.press("Escape")
    p.wait_for_selector("#voiceNotice:visible")
    p.evaluate("()=>grant(testStream)")
    assert p.evaluate("!voiceSession && inputTrack.stops===2")
    p.click("#interpret")
    p.click("#readPlan")
    assert p.is_enabled("#stopRead")
    p.keyboard.press("Escape")
    p.wait_for_selector("#voiceNotice:visible")
    assert p.is_disabled("#stopRead") and p.is_disabled("#execute")
    assert p.is_visible("#copilot") and p.input_value("#promptText") == "核对成品"
    p.keyboard.press("Escape")
    p.wait_for_selector("#copilot", state="hidden")


def test_voice_multilingual_stop_precedes_other_speech_but_not_exposure_units(local_page):
    p, folder = local_page
    _open_sequence(p, folder)
    _audio_sandbox(p)
    p.click("#askPhoto")
    p.evaluate("""()=>{
      const orig=api;
      api=(op,args)=>op==='hear'?Promise.resolve({text:window.said}):orig(op,args);
      window.say=async s=>{window.said=s;await feed(.4,5);await feed(0,8)};
    }""")
    p.fill("#promptText", "手动草稿")
    for phrase in [
        "停止，导出两套尺寸",
        "Please STOP, export two sizes",
        "Export two sizes stop!",
        "pick 12 stop",
        "書き出して。ストップ",
    ]:
        p.evaluate("()=>{inputTrack.enabled=true}")
        p.click("#voice")
        p.wait_for_selector("#listening:text('正在听')")
        p.evaluate("say('preview half a stop brighter')")
        assert p.is_enabled("#execute") and "半档" in p.inner_text("#answer")
        p.evaluate("s=>say(s)", phrase)
        assert p.is_disabled("#execute") and "语音已停止" in p.inner_text("#answer")
        assert p.input_value("#promptText") == "手动草稿"
        assert p.evaluate("!playback && !voiceSession && job.revision===0")


def test_field_retry_offline_cancel_and_recheck_before_confirmation(local_page, tmp_path):
    import os

    p, folder = local_page
    for item in folder.iterdir():
        os.utime(item, (1712000000, 1712000000))
    _open_sequence(p, folder)
    original = folder / "07.jpg"
    saved = original.read_bytes()
    away = tmp_path / "away.jpg"
    original.rename(away)
    p.click("#fieldOpen")
    p.click("#fieldScan")
    p.wait_for_selector("#fieldRetry:visible")
    assert "07.jpg" in p.inner_text("#fieldProblems")
    assert p.is_disabled("#fieldDone")
    p.evaluate("""()=>{
       const orig=api;
       window.scanCalls=[];
       api=(op,args)=>{
         if(op==='fieldScan'){
            scanCalls.push(args.previous);
            if(scanCalls.length===1)return new Promise(r=>window.oldScan=r);
         }
         return orig(op,args);
       };
    }""")
    p.click("#fieldRetry")
    p.wait_for_selector("#fieldCancel:enabled")
    assert p.is_disabled("#fieldSave") and p.is_disabled("#fieldPreview")
    p.click("#fieldCancel")
    assert p.is_disabled("#fieldSave") and p.is_enabled("#fieldRetry")
    away.rename(original)
    p.click("#fieldRetry")
    p.wait_for_selector("#fieldDone:enabled")
    p.evaluate("()=>oldScan({records:[],next:0,total:14})")
    assert p.evaluate("scanCalls.every(r=>r[7]===null && r.filter(Boolean).length===13)")
    assert p.is_hidden("#fieldRetry") and p.is_hidden("#fieldSources")
    assert "13 张文件状态未变" in p.inner_text("#fieldMessage")
    assert not p.is_checked("#fieldDone")
    with p.expect_download() as download:
        p.click("#fieldSave")
    payload = json.loads(download.value.path().read_text())
    assert len(payload["records"]) == 14 and not payload["report"]["summary"]["unresolved"]
    assert all(r["state"] == "ready" and "signature" not in r for r in payload["records"])
    assert original.read_bytes() == saved and p.evaluate("job.revision===0")


def test_field_clock_rejects_outdated_alignment_after_typing_and_srt_change(local_page):
    import os

    p, folder = local_page
    for i, path in enumerate(sorted(folder.iterdir())):
        exif = Image.Exif()
        exif[42033] = f"body-{i % 2}"
        exif[36867] = f"2026:01:01 01:0{i // 2}:0{i % 2}"
        Image.new("RGB", (90, 70), (i * 12, 32, 60)).save(path, exif=exif)
        os.utime(path, (1712000000, 1712000000))
    _open_sequence(p, folder)
    p.click("#fieldOpen")
    p.click("#fieldScan")
    p.wait_for_selector("#fieldSave:enabled")
    assert p.locator("#fieldBodies .sourceLine").count() == 2
    p.click("#fieldClock summary")
    p.fill("#fieldAnchors", "1 2\n3 4")
    assert p.is_disabled("#fieldSave")
    p.evaluate("""()=>{
       const orig=api;
       let count=0;
       api=(op,args)=>op==='fieldReview' && ++count===1 ?
          new Promise(resolve=>window.oldReview=()=>resolve(orig(op,args))):orig(op,args)
    }""")
    p.click("#fieldPreview")
    p.fill("#fieldAnchors", "1 1\n3 4")
    p.evaluate("()=>oldReview()")
    p.click("#fieldPreview")
    p.wait_for_selector("#fieldClockNote:text('已知机身')")
    assert p.is_disabled("#fieldSave") and not p.inner_text("#fieldTimes")
    p.fill("#fieldAnchors", "1 2\n3 4")
    p.click("#fieldPreview")
    p.wait_for_selector("#fieldSave:enabled")
    assert "1.000 秒" in p.inner_text("#fieldTimes") and "已校准" in p.inner_text("#fieldTimes")
    p.set_input_files("#fieldSrt", {"name": "empty.srt", "mimeType": "text/plain", "buffer": b""})
    p.wait_for_selector("#fieldClockNote:text('非空字幕')")
    assert p.is_disabled("#fieldSave")
    p.click("#fieldReset")
    p.wait_for_selector("#fieldSave:enabled")
    assert not p.input_value("#fieldAnchors") and "已校准" not in p.inner_text("#fieldTimes")
    assert p.evaluate("job.revision===0")


def test_field_confirmed_photo_removed_then_reconnected_keeps_evidence_isolated(
    local_page, tmp_path
):
    import os

    p, folder = local_page
    photo = folder / "敬茶.jpg"
    (folder / "13.jpg").rename(photo)
    for f in folder.iterdir():
        os.utime(f, (1712000000, 1712000000))
    _open_sequence(p, folder)
    p.focus("#fieldOpen")
    p.keyboard.press("Enter")
    p.press("#fieldScan", "Enter")
    p.wait_for_selector("#fieldDone:enabled")
    p.fill("#fieldNotes", "敬茶 1张")
    p.check("#fieldDone")
    p.click("#fieldStages button:text('确认已拍')")
    p.wait_for_selector("#fieldStages:has-text('已满足')")
    away = tmp_path / "away.jpg"
    photo.rename(away)
    p.click("#fieldScan")
    p.wait_for_selector("#fieldRetry:visible")
    p.click("#fieldRefresh")
    p.wait_for_selector("#fieldStages .fieldHeld")
    assert "等待传输" in p.inner_text("#fieldStages")
    assert p.is_hidden("#fieldStages .fieldGap") and p.is_disabled("#fieldDone")
    assert p.locator("#fieldStages figure").count() == 0
    away.rename(photo)
    p.press("#fieldRetry", "Enter")
    p.wait_for_selector("#fieldDone:enabled")
    p.click("#fieldRefresh")
    p.wait_for_selector("#fieldStages:has-text('已满足')")
    assert p.is_hidden("#fieldStages .fieldHeld") and not p.is_checked("#fieldDone")
    assert p.evaluate("job.revision===0")


def test_field_partially_imported_file_requires_new_inventory(local_page):
    import os

    p, folder = local_page
    photo = folder / "10.jpg"
    full = photo.read_bytes()
    photo.write_bytes(full[:-45])
    for f in folder.iterdir():
        os.utime(f, (1712000000, 1712000000))
    _open_sequence(p, folder)
    before = p.evaluate("job.id")
    p.click("#fieldOpen")
    p.click("#fieldScan")
    p.wait_for_selector("#fieldProblems:has-text('文件不可读')")
    photo.write_bytes(full)
    os.utime(photo, (1712000001, 1712000001))
    p.click("#fieldRetry")
    p.wait_for_selector("#fieldProblems:has-text('离线或已更改')")
    assert "另建项目" in p.inner_text("#fieldProblems") and p.is_disabled("#fieldDone")
    p.keyboard.press("Escape")
    p.click("#back")
    p.click("#openFolder")
    p.fill("#path", str(folder))
    p.check("#fresh")
    p.click("#local .primary")
    p.wait_for_selector("#frame0")
    assert p.evaluate("job.id") != before
    p.click("#fieldOpen")
    p.click("#fieldScan")
    p.wait_for_selector("#fieldDone:enabled")
    assert p.is_hidden("#fieldRetry")
    assert studio.command({"action": "open", "id": before})["revision"] == 0
    assert photo.read_bytes() == full and p.evaluate("job.revision===0")


def test_field_preview_does_not_unlock_incomplete_cr3(local_page):
    import io
    import os

    p, folder = local_page
    buf = io.BytesIO()
    Image.new("RGB", (900, 600), "navy").save(buf, "JPEG")
    jpg = buf.getvalue()
    partial = (
        (12).to_bytes(4, "big")
        + b"ftypcrx "
        + (len(Image.Exif().tobytes()) + 2).to_bytes(4, "big")
        + b"CMT1"
        + Image.Exif().tobytes()[6:]
        + (24 + len(jpg)).to_bytes(4, "big")
        + b"PRVW"
        + bytes(12)
        + len(jpg).to_bytes(4, "big")
        + jpg
        + (128).to_bytes(4, "big")
        + b"mdat"
        + bytes(119)
    )
    photo = folder / "cardB019.CR3"
    photo.write_bytes(partial)
    for f in folder.iterdir():
        os.utime(f, (1712000000, 1712000000))
    _open_sequence(p, folder)
    p.click("#fieldOpen")
    p.click("#fieldScan")
    p.wait_for_selector("#fieldProblems:has-text('CR3 数据未核全')")
    assert photo.name in p.inner_text("#fieldProblems")
    assert p.is_disabled("#fieldDone") and not p.is_checked("#fieldDone")
    p.click("#fieldRetry")
    p.wait_for_selector("#fieldRetry:enabled")
    assert p.is_disabled("#fieldDone") and "核对原卡" in p.inner_text("#fieldProblems")
    assert photo.read_bytes() == partial and p.evaluate("job.revision===0")


def _acoustic_stop_page(local_page):
    page, folder = local_page
    _open_sequence(page, folder)
    _audio_sandbox(page)
    page.click("#askPhoto")
    page.fill("#promptText", "保留这段手写草稿")
    page.click("#audioOptions summary")
    page.evaluate("""()=>{
      const request=api;
      window.heard=0;
      api=(op,args)=>{
        if(op==='hear'){heard++;return Promise.resolve({text:'export two sizes'})}
        return request(op,args);
      };
      window.word=async (mode='normal', boundary=null)=>{
        const notes=[240,570,1330,412,2850,750,498,1820,334,1580];
        if(mode==='different')notes.reverse();
        if(mode==='monotone')notes.fill(330);
        const process=testProc.onaudioprocess;
        for(let k=0;k<notes.length+(boundary===null?9:0) && voiceSession;k++){
          if(boundary!==null && k===5){lastSpeech.onend(); voiceSession.quietUntil=0}
          const data=Float32Array.from({length:1024},(_,i)=>{
            if(k>=notes.length)return 0;
            if(mode==='noise')return .1;
            const t=2*Math.PI*(i+k*1024)/16000;
            const v=.32*Math.sin(notes[k]*t)+.14*Math.sin(notes[k]*2*t);
            return mode==='mixed'?v+.09*Math.sin((970+27*k)*t):v;
          });
          const at=boundary===null ? undefined : 1+k*.064+(k>=5?boundary:0);
          await process({inputBuffer:{getChannelData:()=>data},playbackTime:at});
        }
      };
    }""")
    return page


def _capture_word(page, button, sound):
    page.evaluate("()=>{inputTrack.enabled=true}")
    page.click("#" + button)
    page.wait_for_selector("#listening:text('正在听')")
    page.evaluate("mode=>word(mode)", sound)
    assert page.evaluate("!voiceSession && !inputTrack.enabled && !playback")


def test_voice_personal_stop_rehearsal_and_overlap_never_submit_audio(local_page, monkeypatch):
    original = studio.command
    monkeypatch.setattr(
        studio,
        "command",
        lambda r: {"whisper": True} if r["action"] == "voiceLanguages" else original(r),
    )
    page = _acoustic_stop_page(local_page)
    _capture_word(page, "learnStop", "noise")
    assert page.evaluate("!stopExamples.length") and "请" in page.inner_text("#stopHelp")
    assert "未启用" in page.inner_text("#stopHelp") and "Esc" in page.inner_text("#stopHelp")
    _capture_word(page, "learnStop", "normal")
    assert "1 / 2" in page.inner_text("#stopState")
    _capture_word(page, "learnStop", "different")
    assert "差异" in page.inner_text("#stopHelp") and page.is_hidden("#tryStop")
    assert "已保留第一遍" in page.inner_text("#stopHelp")
    assert page.evaluate("document.activeElement.id === 'learnStop' && stopExamples.length === 1")
    _capture_word(page, "learnStop", "normal")
    assert page.is_visible("#tryStop") and page.is_hidden("#learnStop")
    for lang, retry in [("zh", "停止收音"), ("ja", "音声停止"), ("en", "Stop listening")]:
        page.select_option("#speechLanguage", lang)
        _capture_word(page, "tryStop", "different")
        hint = page.inner_text("#stopHelp")
        assert "没有匹配" in hint and retry in hint and "Esc" in hint
        assert page.evaluate("stopExamples.length===2 && heard===0")
    _capture_word(page, "tryStop", "mixed")
    assert "已识别" in page.inner_text("#stopHelp")
    _capture_word(page, "voice", "mixed")
    assert "已听到个人停止口令" in page.inner_text("#voiceNotice")
    assert page.is_disabled("#execute") and page.input_value("#promptText") == "保留这段手写草稿"
    assert page.evaluate("heard===0 && job.revision===0 && !job.recentExport")
    page.click("#forgetStop")
    assert page.evaluate("!stopExamples.length") and page.is_hidden("#tryStop")


def test_voice_personal_stop_releases_late_permission_and_forgets_on_close(local_page):
    page = _acoustic_stop_page(local_page)
    _capture_word(page, "learnStop", "normal")
    page.evaluate("""()=>{
      inputTrack.enabled=true;
      navigator.mediaDevices.getUserMedia=()=>new Promise(r=>window.resolveMic=r);
    }""")
    page.click("#learnStop")
    page.wait_for_function("() => !!window.resolveMic")
    page.keyboard.press("Escape")
    page.evaluate("()=>{resolveMic(testStream)}")
    page.wait_for_function("() => !inputTrack.enabled")
    assert page.evaluate("!voiceSession && !heard && stopExamples.length===1")
    page.click("#copilot [data-close]")
    page.wait_for_function("() => stopExamples.length===0")
    assert page.evaluate("!heard && job.revision===0")


def test_voice_japanese_disfluencies_do_not_invert_a_filter_or_guess_output(local_page):
    page, folder = local_page
    _open_sequence(page, folder)
    _audio_sandbox(page)
    page.click("#askPhoto")
    page.evaluate("""()=>{
      const request=api;
      api=(op,args)=>op==='hear'?Promise.resolve({text:window.phrase}):request(op,args);
      window.say=async text=>{window.phrase=text; await feed(.4,5); await feed(0,8)};
    }""")
    page.click("#voice")
    page.wait_for_selector("#listening:text('正在听')")
    page.evaluate("say('この写真を、半段、明るくしてみせて。')")
    assert page.is_enabled("#execute") and "半档" in page.inner_text("#answer")
    for phrase in [
        "目つぶりを覗く。",
        "選択した写真をドジペックで書き出して。",
        "用 chaad 导出选中项",
    ]:
        page.evaluate("s=>say(s)", phrase)
        assert page.is_disabled("#execute") and page.is_hidden("#planCard")
    assert page.evaluate("job.revision===0 && !job.recentExport")
    assert page.evaluate("spokenPrompt('0.5 暗く。')") == "0.5暗く"
    assert page.evaluate("spokenPrompt('左の写真を進める理由は何？')") == "左の写真を勧める理由は何"


def test_field_count_and_reshoot_expiry_remove_stale_reminder(local_page):
    import os

    p, folder = local_page
    for i, f in enumerate(sorted(folder.glob("*.jpg"))):
        exif = Image.Exif()
        exif[42033] = f"camera-{i % 2}"
        exif[272] = "Studio"
        Image.new("RGB", (400, 260), (44 + i, 12, 33)).save(f, exif=exif)
        os.utime(f, (1712000000, 1712000000))
    _open_sequence(p, folder)
    p.click("#fieldOpen")
    p.fill("#fieldExpected", "3")
    p.click("#fieldScan")
    p.wait_for_selector("#fieldCount:has-text('2 / 3')")
    assert p.is_disabled("#fieldDone")
    p.fill("#fieldNotes", "敬茶 1张\n入场 1张")
    p.click("#fieldRefresh")
    p.wait_for_selector("#fieldStages:has-text('等待传输')")
    p.fill("#fieldExpected", "１.５")
    assert (
        p.is_disabled("#fieldDone") and p.get_attribute("#fieldExpected", "aria-invalid") == "true"
    )
    p.fill("#fieldExpected", "２")
    p.check("#fieldDone")
    p.wait_for_selector("#fieldStages:has-text('未检测')")
    for i in range(2):
        p.locator("#fieldStages .pcStage").nth(i).get_by_text("标记已核查").click()
        p.wait_for_selector(f"#fieldReminder:has-text('{i + 1} 项待补拍')")
    p.evaluate("""()=>{
      const request=api;
      api=(op,args)=>{
        const info = args?.feedback?.[0];
        if (op==='fieldStatus' && info?.until) info.until=1;
        return request(op,args);
      };
    }""")
    p.locator("#fieldStages button:text('限时补拍')").first.click()
    p.wait_for_selector("#fieldStages:has-text('补拍窗口已结束')")
    assert "1 项待补拍" in p.inner_text("#fieldReminder")
    assert "敬茶" not in p.inner_text("#fieldReminder") and "入场" in p.inner_text("#fieldReminder")
    p.fill("#fieldExpected", "3")
    p.wait_for_selector("#fieldStages:has-text('等待传输')")
    assert p.is_hidden("#fieldReminder") and not p.is_checked("#fieldDone")
    assert p.is_disabled("#fieldDone") and p.evaluate("job.revision===0")


def test_field_repeated_card_copy_needs_a_distinct_second_frame(local_page):
    import os

    p, folder = local_page
    first = folder / "敬茶_A.jpg"
    second = folder / "敬茶_B.jpg"
    (folder / "10.jpg").rename(first)
    (folder / "11.jpg").rename(second)
    second.write_bytes(first.read_bytes())
    for f in folder.iterdir():
        os.utime(f, (1712000000, 1712000000))
    _open_sequence(p, folder)
    p.click("#fieldOpen")
    p.fill("#fieldNotes", "敬茶 2张")
    p.click("#fieldRefresh")
    p.wait_for_selector("#fieldStages:has-text('请先扫描项目原片')")
    assert p.locator("#fieldStages figure button").first.is_disabled()
    p.click("#fieldScan")
    p.wait_for_selector("#fieldDone:enabled")
    p.check("#fieldDone")
    p.wait_for_selector("#fieldStages:has-text('不重复计数')")
    assert p.locator("#fieldStages figure").count() == 1
    p.click("#fieldStages button:text('确认已拍')")
    p.wait_for_selector("#fieldStages:has-text('还需 1 张')")
    p.click("#fieldStages button:text('标记已核查')")
    p.wait_for_selector("#fieldReminder:has-text('待补拍')")
    assert "已满足" not in p.inner_text("#fieldStages") and p.evaluate("job.revision===0")


def test_field_edit_reorders_confirmations_but_never_guesses_a_changed_or_duplicate_stage(
    local_page,
):
    import os

    p, folder = local_page
    (folder / "02.jpg").rename(folder / "敬茶.jpg")
    for f in folder.iterdir():
        os.utime(f, (1712000000, 1712000000))
    _open_sequence(p, folder)
    p.click("#fieldOpen")
    p.click("#fieldScan")
    p.wait_for_selector("#fieldDone:enabled")
    p.check("#fieldDone")
    p.fill("#fieldNotes", "敬茶 1张\n入场 1张")
    p.click("#fieldRefresh")
    p.click("#fieldStages button:text('确认已拍')")
    p.wait_for_selector("#fieldStages:has-text('已满足')")
    p.locator("#fieldStages .pcStage").last.get_by_text("标记已核查").click()
    p.wait_for_selector("#fieldReminder:has-text('入场')")
    p.fill("#fieldNotes", "敬茶 1张\n入场 1张 2张")
    assert p.is_hidden("#fieldReminder") and p.is_disabled("#fieldSave")
    p.click("#fieldRefresh")
    p.wait_for_selector("#fieldReviewNote:has-text('第 2 行')")
    p.focus("#fieldRestore")
    p.keyboard.press("Enter")
    p.wait_for_selector("#fieldReminder:has-text('入场')")
    assert "已满足" in p.locator("#fieldStages .pcStage").first.inner_text()
    p.fill("#fieldNotes", "入场 1张\n\n备选 远景\n敬茶 1张")
    p.click("#fieldRefresh")
    p.wait_for_selector("#fieldReviewNote:has-text('已保留 2 项')")
    assert "待补拍" in p.locator("#fieldStages .pcStage").first.inner_text()
    assert "已满足" in p.locator("#fieldStages .pcStage").last.inner_text()
    with p.expect_download() as record:
        p.click("#fieldSave")
    report = json.loads(record.value.path().read_text())
    assert report["feedback"]["2"]["confirmed"] and report["feedback"]["0"]["inspected"]
    assert not report["includeLinks"] and "1" not in report["feedback"]
    p.fill("#fieldNotes", "入场 2张\n敬茶 1张\n敬茶 1张")
    p.click("#fieldRefresh")
    p.wait_for_selector("#fieldReviewNote:has-text('2 项已修改')")
    assert "已满足" not in p.inner_text("#fieldStages")
    assert p.is_hidden("#fieldReminder") and p.evaluate("job.revision===0")


def test_field_association_is_opt_in_and_toggling_does_not_confirm_a_candidate(local_page):
    import os

    p, folder = local_page
    for f in folder.iterdir():
        os.utime(f, (1712000000, 1712000000))
    _open_sequence(p, folder)
    p.click("#openBrief")
    p.fill("#briefText", "全家福 1张")
    p.fill("#briefLimit", "1")
    p.click("#briefParse")
    p.click("#briefPhotos [data-photo='0']")
    p.click("#briefPlan")
    p.wait_for_selector("#briefApply:enabled")
    p.once("dialog", lambda d: d.accept())
    p.click("#briefApply")
    p.wait_for_selector("#briefSheet", state="hidden")
    revision = p.evaluate("job.revision")
    p.click("#fieldOpen")
    p.click("#fieldScan")
    p.wait_for_selector("#fieldDone:enabled")
    p.check("#fieldDone")
    p.wait_for_selector("#fieldStages:has-text('未检测')")
    assert not p.is_checked("#fieldLinks") and not p.locator("#fieldStages figure").count()
    p.check("#fieldLinks")
    p.wait_for_selector("#fieldStages .fieldClue:has-text('手动关联')")
    assert p.locator("#fieldStages figure").count() == 1
    assert "已满足" not in p.inner_text("#fieldStages")
    p.uncheck("#fieldLinks")
    p.wait_for_selector("#fieldStages:has-text('未检测')")
    assert not p.locator("#fieldStages figure").count()
    assert p.evaluate("job.revision") == revision


def _pin_field_gap(p, folder):
    import os

    for f in folder.iterdir():
        os.utime(f, (1712000000, 1712000000))
    _open_sequence(p, folder)
    p.click("#fieldOpen")
    p.click("#fieldScan")
    p.wait_for_selector("#fieldDone:enabled")
    p.check("#fieldDone")
    p.fill("#fieldNotes", "敬茶 1张")
    p.click("#fieldRefresh")
    p.click("#fieldStages button:text('标记已核查')")
    p.wait_for_selector("#fieldReminder:has-text('待补拍')")
    p.check("#fieldPin")
    p.click("#fieldSheet [data-close]")
    p.wait_for_selector("#fieldDock[data-state='gap']")


def test_field_dock_snooze_manual_confirm_and_leave_project(local_page):
    p, folder = local_page
    _pin_field_gap(p, folder)
    p.focus("#viewport")
    p.keyboard.press("j")
    assert p.evaluate("active===1 && document.activeElement.id==='viewport'")
    p.click("#fieldLater")
    p.wait_for_selector("#fieldLead:has-text('已延后')")
    p.click("#fieldJump")
    p.click("#fieldStages button:text('恢复提醒')")
    p.wait_for_selector("#fieldReminder:visible")
    p.click("#fieldSheet [data-close]")
    p.click("#fieldMute")
    assert p.is_hidden("#fieldLater") and p.is_hidden("#fieldMute")
    p.click("#fieldJump")
    p.click("#fieldStages button:text('恢复提示')")
    p.click("#fieldStages .fieldManual summary")
    assert "01.jpg" in p.inner_text("#fieldStages .fieldManual")
    p.click("#fieldStages button:text('确认补拍')")
    p.wait_for_selector("#fieldStages:has-text('已满足')")
    assert p.is_hidden("#fieldReminder") and p.evaluate("job.revision===0")
    p.click("#fieldSheet [data-close]")
    p.wait_for_selector("#fieldLead:has-text('已确认所有必拍阶段')")
    p.click("#back")
    p.wait_for_selector("#home:visible")
    assert p.is_hidden("#fieldDock") and not p.is_checked("#fieldPin")
    assert p.text_content("#fieldLead") == ""


def test_field_confirm_rechecks_the_pictured_file_even_before_a_rescan(local_page, tmp_path):
    p, folder = local_page
    _pin_field_gap(p, folder)
    p.click("#fieldJump")
    p.click("#fieldStages .fieldManual summary")
    photo = folder / "00.jpg"
    away = tmp_path / "away.jpg"
    photo.rename(away)
    p.click("#fieldStages button:text('确认补拍')")
    p.wait_for_selector("#fieldReviewNote:has-text('本次未确认')")
    assert p.is_disabled("#fieldDone") and p.is_disabled("#fieldSave")
    assert p.is_hidden("#fieldReminder") and not p.locator("#fieldStages figure").count()
    away.rename(photo)
    p.click("#fieldScan")
    p.wait_for_selector("#fieldStages:has-text('等待传输')")
    assert p.evaluate("job.revision===0")


def test_field_dock_voice_deferral_requires_human_click_and_expires(local_page):
    p, folder = local_page
    _pin_field_gap(p, folder)
    _audio_sandbox(p)
    p.click("#askPhoto")
    p.click("#audioOptions summary")
    p.check("#readVoice")
    p.select_option("#talkMode", "field")
    p.evaluate("""()=>{
      const wire=api;
      api=(op,args)=>op==='hear'?Promise.resolve({text:'延后补拍提醒'}):wire(op,args);
    }""")
    p.click("#voice")
    p.wait_for_selector("#listening:text('正在听')")
    p.evaluate("async()=>{await feed(.4,5);await feed(0,8)}")
    p.wait_for_selector("#answer:has-text('敬茶')")
    assert p.is_enabled("#execute") and p.is_visible("#fieldLater")
    assert p.evaluate("!inputTrack.enabled && !playback && job.revision===0")
    p.click("#execute")
    p.wait_for_selector("#fieldLead:has-text('已延后')")
    assert p.evaluate("!voiceSession && !playback && job.revision===0")
    p.click("#fieldJump")
    p.click("#fieldStages button:text('恢复提醒')")
    p.click("#fieldStages button:text('限时补拍')")
    p.wait_for_selector("#fieldStages .fieldWindow")
    p.click("#fieldSheet [data-close]")
    p.wait_for_selector("#fieldDock[data-state='gap']")
    p.focus("#viewport")
    p.evaluate("""()=>{
      const now=Date.now();
      Date.now=()=>now+16*60*1000;
      document.dispatchEvent(new Event('visibilitychange'))
    }""")
    assert p.is_hidden("#fieldLater") and p.is_hidden("#fieldMute")
    assert p.evaluate("document.activeElement.id==='viewport' && job.revision===0")
    p.click("#fieldHide")
    assert p.is_hidden("#fieldDock")


def test_field_dock_delayed_confirmation_cannot_land_on_a_new_stage(local_page):
    p, folder = local_page
    _pin_field_gap(p, folder)
    p.click("#fieldJump")
    p.click("#fieldStages .fieldManual summary")
    p.evaluate("""()=>{
      const wire=api;
      api=(op,args)=>op==='fieldScan'&&args.count===1
        ? new Promise(resolve=>window.finishScan=()=>resolve(wire(op,args))) : wire(op,args);
    }""")
    p.click("#fieldStages button:text('确认补拍')")
    p.wait_for_function("!!window.finishScan")
    p.fill("#fieldNotes", "入场 1张")
    p.click("#fieldRefresh")
    p.wait_for_selector("#fieldStages:has-text('未检测')")
    p.evaluate("()=>finishScan()")
    with p.expect_download() as record:
        p.click("#fieldSave")
    data = json.loads(record.value.path().read_text())
    assert data["stages"][0]["label"] == "入场" and data["stages"][0]["counted"] == []
    assert not data["feedback"]["0"]["confirmed"]
    assert p.evaluate("job.revision===0")


def test_field_dock_candidates_are_bounded_and_never_replace_selection(local_page):
    import os

    p, folder = local_page
    for i, f in enumerate(sorted(folder.glob("*.jpg"))):
        exif = Image.Exif()
        exif[36867] = f"2026:10:12 23:59:{i:02}"
        Image.new("RGB", (90, 70), (50 + i, 60, 70)).save(f, exif=exif)
        os.utime(f, (1700000000, 1700000000))
    _open_sequence(p, folder)
    p.click("#frame6")
    p.click("#fieldOpen")
    p.click("#fieldScan")
    p.wait_for_selector("#fieldDone:enabled")
    p.check("#fieldDone")
    p.fill("#fieldNotes", "23:55-00:05 合影 1张")
    p.click("#fieldRefresh")
    p.wait_for_selector("#fieldStages .fieldClue:has-text('拍摄时段')")
    p.check("#fieldPin")
    p.click("#fieldSheet [data-close]")
    p.wait_for_selector("#fieldPicks:visible")
    assert p.locator("#fieldPicks img").count() == 3
    p.press("#fieldPicks", "Enter")
    p.wait_for_selector("#fieldStages:has-text('候选待确认')")
    assert p.evaluate("active===6 && job.revision===0 && chosen.has(6)")
    p.uncheck("#fieldDone")
    p.wait_for_selector("#fieldStages:has-text('等待传输')")
    p.click("#fieldSheet [data-close]")
    p.wait_for_selector("#fieldDock[data-state='waiting']")
    assert p.is_hidden("#fieldPicks") and p.is_hidden("#fieldMute")


def test_live_stop_phrase_beats_overlapping_final_even_when_field_latches(local_page):
    p, folder = local_page
    _open_sequence(p, folder)
    _audio_sandbox(p)
    p.click("#askPhoto")
    p.fill("#promptText", "待核对")
    p.click("#audioOptions summary")
    p.evaluate("""()=>{
      const wire=api;
      window.cancelled=[];
      api=(op,args)=>{
        if(op==='hear') return new Promise(resolve=>{
          if(args.partial)window.finishCaption=resolve;
          else window.finishText=resolve;
        });
        if(op==='voiceCancel')cancelled.push(args.voiceTurn);
        return wire(op,args);
      };
    }""")
    for i, phrase in enumerate(["先选六张，停 止 收 音", "STOP listening.", "録音 を 止めて"]):
        p.evaluate(
            "()=>{inputTrack.enabled=true; window.finishCaption=null;window.finishText=null}"
        )
        if i == 2:
            p.select_option("#talkMode", "field")
        p.click("#voice")
        p.wait_for_selector("#listening:text('正在听')")
        p.evaluate("()=>feed(.4,32)")
        p.wait_for_function("!!window.finishCaption")
        if i:
            p.evaluate("()=>{void feed(0,8)}")
            p.wait_for_function("!!window.finishText")
        p.evaluate("s=>finishCaption({text:s})", phrase)
        p.wait_for_selector("#voiceNotice:has-text('停止收音指令')")
        if i:
            p.evaluate("()=>finishText({text:'导出两套尺寸'})")
        assert p.evaluate("!voiceSession && !playback && !inputTrack.enabled && job.revision===0")
        assert p.input_value("#promptText") == "待核对"
        assert p.is_disabled("#execute") and p.is_hidden("#renderOut")
    assert p.evaluate("new Set(cancelled).size===3")
    for text in ["overexpose by one stop", "f-stop", "half a stop brighter", "スタジオ"]:
        assert not p.evaluate("s=>spokenStop(s)", text)
    assert p.evaluate("spokenStop('half a stop brighter, STOP')")
    assert not p.evaluate("spokenStop('one stop',true)")


def test_cancelled_or_stale_stop_caption_cannot_interrupt_new_speech(local_page):
    p, folder = local_page
    _open_sequence(p, folder)
    _audio_sandbox(p)
    p.click("#askPhoto")
    p.evaluate("""()=>{
      const wire=api;
      window.waiting=[];
      api=(op,args)=>op==='hear' ? new Promise(resolve=>waiting.push(resolve)) : wire(op,args)
    }""")
    p.click("#voice")
    p.wait_for_selector("#listening:text('正在听')")
    p.evaluate("()=>feed(.4,32)")
    p.evaluate("()=>{void feed(0,8)}")
    p.wait_for_function("waiting.length===2")
    p.evaluate("()=>feed(.4,32)")
    p.wait_for_function("waiting.length===3")
    p.evaluate("""()=>{
        waiting[0]({text:'停止收音'});
        waiting[1]({text:'停止收音'});
        waiting[2]({text:'停止收音',cancelled:true});
    }""")
    assert p.evaluate("!!voiceSession && inputTrack.enabled")
    assert p.is_disabled("#execute") and not p.inner_text("#partialSpeech")
    p.click("#voice")


def test_field_lock_rechecks_identity_on_same_model_replacement(local_page):
    import os

    p, folder = local_page
    for i, file in enumerate(sorted(folder.iterdir())):
        ex = Image.Exif()
        ex[42033] = f"body-{i % 2}"
        ex[272] = "Studio"
        Image.new("RGB", (128, 96), (30 + i, 42, 16)).save(file, exif=ex)
        os.utime(file, (1712000000, 1712000000))
    _open_sequence(p, folder)
    p.click("#fieldOpen")
    p.fill("#fieldExpected", "2")
    p.fill("#fieldNotes", "敬茶 1张")
    p.click("#fieldScan")
    p.wait_for_selector("#fieldLock:enabled")
    p.press("#fieldLock", "Enter")
    p.wait_for_selector("#fieldIdentity:has-text('全部在场')")
    p.check("#fieldDone")
    p.click("#fieldStages button:text('标记已核查')")
    p.wait_for_selector("#fieldReminder:visible")
    p.evaluate("""()=>{
      const wire=api;
      window.swap=true;
      api=async(op,args)=>{
        const r=await wire(op,args);
        if(op==='fieldScan' && swap)
          for(const item of r.records)if(item.i%2)item.camera='0123456789abcdef';
        return r;
      }
    }""")
    p.click("#fieldScan")
    p.wait_for_selector("#fieldIdentity:has-text('缺少 1 台')")
    assert "2 / 2" in p.inner_text("#fieldCount") and not p.is_checked("#fieldDone")
    assert p.is_disabled("#fieldDone") and p.is_hidden("#fieldReminder")
    p.wait_for_selector("#fieldStages:has-text('等待传输')")
    with p.expect_download() as record:
        p.click("#fieldSave")
    data = json.loads(record.value.path().read_text())
    assert not data["transferConfirmed"] and data["roster"]["blocked"]
    assert len(set(data["roster"]["required"]) - set(data["roster"]["observed"])) == 1
    assert "body-" not in json.dumps(data["roster"])
    p.evaluate("()=>{swap=false}")
    p.click("#fieldScan")
    p.wait_for_selector("#fieldIdentity:has-text('全部在场')")
    assert p.is_enabled("#fieldDone") and not p.is_checked("#fieldDone")
    p.check("#fieldDone")
    p.wait_for_selector("#fieldReminder:visible")
    p.click("#fieldLock")
    assert p.is_enabled("#fieldDone") and not p.is_checked("#fieldDone")
    assert p.evaluate("job.revision===0")


def test_field_handoff_two_workstations_compare_without_overwrite(local_page):
    p, folder = local_page
    _pin_field_gap(p, folder)
    p.click("#fieldJump")
    p.click("#fieldHandoff summary")
    p.wait_for_selector("#fieldShare:enabled")
    with p.expect_download() as item:
        p.press("#fieldShare", "Enter")
    path = item.value.path()
    raw = path.read_text()
    assert "敬茶" not in raw and ".jpg" not in raw and "pixcull.field.v1" in raw
    other = p.context.browser.new_page(viewport={"width": 390, "height": 824}, has_touch=True)
    try:
        other.set_default_timeout(10000)
        other.goto(p.url)
        other.tap("#recent button")
        other.wait_for_selector("#frame0")
        if other.is_visible("#ask"):
            other.tap("#later")
        other.tap("#fieldOpen")
        other.tap("#fieldHandoff summary")
        assert other.is_disabled("#fieldShare") and other.is_disabled("#fieldChoose")
        other.tap("#fieldScan")
        other.wait_for_selector("#fieldDone:enabled")
        other.check("#fieldDone")
        other.fill("#fieldNotes", "敬茶 1张")
        other.tap("#fieldRefresh")
        other.wait_for_selector("#fieldChoose:enabled")
        with other.expect_file_chooser() as select:
            other.tap("#fieldChoose")
        select.value.set_files(path)
        other.wait_for_selector("#fieldDifferences:has-text('对方 待补拍')")
        assert "本机 未检测" in other.inner_text("#fieldDifferences")
        assert other.is_hidden("#fieldReminder")
        other.tap("#fieldDifferences button")
        assert other.evaluate("document.activeElement.classList.contains('pcStage')")
        other.tap("#fieldStages button:text('标记已核查')")
        other.wait_for_selector("#fieldReminder:visible")
        assert other.inner_text("#fieldComparison") == ""
        other.set_input_files("#fieldPeer", path)
        other.wait_for_selector("#fieldComparison:has-text('阶段记录一致')")
        other.tap("#fieldStages button:text('延后')")
        other.wait_for_selector("#fieldReminder", state="hidden")
        other.wait_for_selector("#fieldChoose:enabled")
        other.set_input_files("#fieldPeer", path)
        other.wait_for_selector("#fieldDifferences:has-text('提醒')")
        assert "本机 待补拍 · 已延后" in other.inner_text("#fieldDifferences")
        assert "对方 待补拍 · 提醒中" in other.inner_text("#fieldDifferences")
        assert other.is_hidden("#fieldReminder") and p.is_visible("#fieldReminder")
        assert other.evaluate("job.revision===0 && !voiceSession && !playback")
    finally:
        other.close()


def test_field_handoff_invalid_and_late_files_leave_no_stale_matches(local_page):
    p, folder = local_page
    _pin_field_gap(p, folder)
    p.click("#fieldJump")
    p.click("#fieldHandoff summary")
    p.wait_for_selector("#fieldChoose:enabled")
    for data, expected in [
        (b"x" * 65537, "64 KB"),
        (b"{}", "完整核查记录"),
        (b"pixcull.field.v1", "摘要无效"),
    ]:
        p.set_input_files(
            "#fieldPeer", {"name": "peer.json", "mimeType": "application/json", "buffer": data}
        )
        p.wait_for_selector("#fieldComparison:has-text('" + expected + "')")
        assert p.is_visible("#fieldReminder") and not p.locator(".fieldDiff").count()
    p.evaluate("""()=>{
      const wire=api;
      api=(op,args)=>args?.handoff?new Promise(resolve=>window.completeHandoff=()=>resolve(wire(op,args))):wire(op,args);
    }""")
    downloads = []
    p.on("download", lambda event: downloads.append(event))
    p.click("#fieldShare")
    p.wait_for_function("!!window.completeHandoff")
    p.fill("#fieldNotes", "送客 1张")
    p.evaluate("()=>completeHandoff()")
    p.click("#fieldRefresh")
    p.wait_for_selector("#fieldStages:has-text('送客')")
    assert not downloads and p.inner_text("#fieldComparison") == ""
    assert not p.locator(".fieldDiff").count() and p.evaluate("job.revision===0")


def test_speech_repair_preserves_draft_and_never_picks_a_format_automatically(local_page):
    p, folder = local_page
    _open_sequence(p, folder)
    _audio_sandbox(p)
    p.click("#askPhoto")
    p.fill("#promptText", "手动草稿")
    p.evaluate("""()=>{
      const wire=api;
      api=(op,args)=>op==='hear'?Promise.resolve({text:window.phrase}):wire(op,args);
      window.say=async text=>{window.phrase=text; await feed(.4,5); await feed(0,8)};
    }""")
    p.click("#voice")
    p.wait_for_selector("#listening:text('正在听')")
    for phrase, expected in [
        ("用 chaad 导出选中项", "JPEG"),
        ("選択した写真をドジペックで書き出して、", "JPEG"),
        ("上辺を2000ピクセルにして、", "2000 px"),
        ("完職に", "冷暖 -15"),
        ("知看精选", "精选"),
        ("只看国曝", "过曝"),
        ("Show pics.", "精选"),
        ("Show on tagged.", "无标签"),
    ]:
        p.evaluate("s=>say(s)", phrase)
        assert p.is_disabled("#execute") and p.is_hidden("#planCard")
        assert p.input_value("#promptText") == phrase
        p.locator("#countChoices button").first.press("Enter")
        assert p.is_enabled("#execute") and expected in p.inner_text("#answer")
        assert p.is_hidden("#renderOut") and p.evaluate("job.revision===0 && !job.recentExport")
    p.evaluate("say('確認用の写真だけに、スカシを入れて。')")
    assert p.is_enabled("#execute") and "水印" in p.inner_text("#answer")
    p.evaluate("say('用 PNG 导出选中项')")
    assert p.is_hidden("#countChoices") and p.is_disabled("#execute")
    p.evaluate("say('上辺を2000ピクセルにして、')")
    p.locator("#countChoices button").last.click()
    assert p.is_disabled("#execute") and p.input_value("#promptText") == "手动草稿"
    assert p.evaluate("!voiceSession && job.revision===0")


def test_voice_only_personal_stop_may_interrupt_when_echo_cancellation_unknown(local_page):
    p = _acoustic_stop_page(local_page)
    p.evaluate("()=>{inputTrack.getSettings=()=>({})}")
    p.check("#readVoice")
    for _ in range(2):
        _capture_word(p, "learnStop", "normal")
    assert p.is_visible("#stopThrough") and not p.is_checked("#stopThrough")
    for mode, enable, allowed in [
        ("auto", False, False),
        ("turns", True, False),
        ("auto", True, True),
    ]:
        if enable and not p.is_checked("#stopThrough"):
            p.check("#stopThrough")
        p.select_option("#talkMode", mode)
        assert p.is_visible("#stopThrough") == (mode == "auto")
        p.evaluate("()=>{inputTrack.enabled=true;heard=0}")
        p.click("#voice")
        p.wait_for_selector("#listening:text('正在听')")
        p.evaluate("async()=>{await feed(.3,5);await feed(0,8)}")
        p.wait_for_function("!!playback && heard===1")
        assert p.is_enabled("#execute")
        p.evaluate("()=>word('different')")
        assert p.evaluate("!!playback && heard===1")
        p.evaluate("()=>word('mixed')")
        assert p.evaluate("heard===1 && job.revision===0 && !job.recentExport")
        if not allowed:
            assert p.evaluate("!!playback && !!voiceSession")
            p.keyboard.press("Escape")
        else:
            assert "朗读和收音已停止" in p.inner_text("#voiceNotice")
            assert p.is_disabled("#execute")
        assert p.evaluate("!voiceSession && !playback && !inputTrack.enabled")
        assert p.input_value("#promptText") == "保留这段手写草稿"
    p.click("#forgetStop")
    assert p.is_hidden("#stopThrough") and not p.is_checked("#stopThrough")


def test_field_deferral_cannot_move_to_another_gap_during_recognition(local_page):
    p, folder = local_page
    _pin_field_gap(p, folder)
    p.click("#fieldJump")
    p.fill("#fieldNotes", "敬茶 1张\n送客 1张")
    p.click("#fieldRefresh")
    p.locator("#fieldStages .pcStage").last.get_by_text("标记已核查").click()
    p.wait_for_selector("#fieldReminder:has-text('2 项待补拍')")
    p.click("#fieldSheet [data-close]")
    _open_field_voice(p)
    p.evaluate("utter()")
    p.wait_for_function("heard.length===1")
    p.evaluate("""()=>{
      document.getElementById('fieldLater').click();
      heard[0]({text:'再撮影の通知を、5分後にして。'});
    }""")
    p.wait_for_selector("#voiceNotice:has-text('未执行')")
    assert p.is_disabled("#execute")
    assert "送客" in p.inner_text("#fieldLead") and p.is_visible("#fieldLater")
    assert p.evaluate("!voiceSession && !playback && job.revision===0")
    assert (
        p.evaluate("spokenPrompt('再撮影の通知を、五分後にして。')") == "再撮影の通知を5分後にして"
    )
    assert (
        p.evaluate("spokenPrompt('再撮影の通知を、15分後にして。')") != "再撮影の通知を5分後にして"
    )


def test_personal_stop_follows_the_audio_clock_across_playback(local_page):
    p = _acoustic_stop_page(local_page)
    p.evaluate("()=>{inputTrack.getSettings=()=>({})}")
    p.check("#readVoice")
    for _ in range(2):
        _capture_word(p, "learnStop", "normal")
    p.check("#stopThrough")
    for gap in [0, 2]:
        p.evaluate("()=>{inputTrack.enabled=true;heard=0}")
        p.click("#voice")
        p.wait_for_selector("#listening:text('正在听')")
        p.evaluate("async()=>{await feed(.3,5);await feed(0,8)}")
        p.wait_for_function("!!playback && heard===1")
        p.evaluate("gap=>word('mixed',gap)", gap)
        assert p.evaluate("!playback && heard===1 && job.revision===0")
        assert p.evaluate("!!voiceSession") is bool(gap)
        if gap:
            p.keyboard.press("Escape")
        assert p.input_value("#promptText") == "保留这段手写草稿"
        assert p.is_disabled("#execute")


def test_multilingual_stop_variants_and_photographic_units(local_page):
    p, _ = local_page
    for phrase in [
        "停止 錄音",
        "请关闭语音识别",
        "請把收音關掉",
        "停止 听 写",
        "停止 聽 寫",
        "结束录音",
        "关麦",
        "マ イク を ミュート して",
        "音声入力を切ってください",
        "マイク オフ",
        "ろくおんをとめて",
        "關掉 麥克風",
        "语音关掉",
        "麦克风 静音",
        "停止收音，导出两套尺寸",
        "マイク を 切って",
        "録音をとめてください",
        "音声認識をストップ",
        "きいて、録音終了",
        "Stop, listening!",
        "mute the mic",
        "turn off the microphone",
        "Microphone off.",
        "Stop recording",
    ]:
        assert p.evaluate("s=>spokenStop(s,true)", phrase), phrase
    for phrase in [
        "one stop brighter",
        "raise the exposure by half a stop",
        "f stop 2.8",
        "expose +1 stop",
        "a one-stop increase in exposure",
        "スタジオ",
        "収録音声を確認",
        "停止線まで歩く",
        "开关麦克风选项",
        "麦克风音量降低一点",
        "マイクのオフセットを調整",
        "人物停留在画面右边",
        "停在第六张",
    ]:
        assert not p.evaluate("s=>spokenStop(s)", phrase), phrase
    assert p.evaluate("spokenStop('one stop brighter. Stop!')")
    for phrase in [
        "停停停",
        "先停一停",
        "请暂停",
        "ストップ！",
        "とめてください",
        "やめてください",
    ]:
        assert p.evaluate("s=>spokenStop(s)", phrase), phrase


def test_second_shooter_offline_and_explicit_conflict_resolution(local_page, tmp_path):
    p, folder = local_page
    _open_sequence(p, folder)
    p.keyboard.press("1")
    p.wait_for_function("()=>job.rows[0].manual==='keep'")
    p.click("#frame0")
    p.click("#exchangeOpen")
    p.set_viewport_size({"width": 360, "height": 780})
    previous = "补拍时请留意衣摆"
    for role, vote, decision in [
        ("second", "reshoot", "record"),
        ("assistant", "cull", "record"),
        ("assistant", "cull", "apply"),
    ]:
        p.select_option("#exchangeRole", role)
        if role == "second":
            assert "二摄" in p.inner_text("#exchangePermission")
        path = tmp_path / (role + decision + ".html")
        with p.expect_download() as page:
            p.click("#exchangeCreate")
        page.value.save_as(path)
        assert str(folder) not in path.read_text() and previous not in path.read_text()
        guest = p.context.browser.new_page(viewport={"width": 320, "height": 680}, has_touch=True)
        try:
            guest.goto(path.as_uri())
            assert guest.evaluate("document.documentElement.scrollWidth<=innerWidth")
            if role == "second":
                assert "二摄复核" in guest.inner_text("header")
                assert not guest.locator("option[value=cull]").count()
                guest.fill("article input", previous)
                assert guest.is_disabled("header button")
            guest.select_option("article select", vote)
            with guest.expect_download() as reply:
                guest.tap("header button")
            result = tmp_path / (role + decision + ".json")
            reply.value.save_as(result)
        finally:
            guest.close()
        p.set_input_files("#exchangeFile", result)
        p.wait_for_selector("#exchangeRows:has-text('存在冲突')")
        for bad in ("别选第1条", "那条", "客户第1条", "第2条"):
            p.fill("#feedbackQuery", bad)
            p.press("#feedbackQuery", "Enter")
            assert not p.locator("#feedbackDiff button").count()
        p.fill("#feedbackQuery", "查看第 １ 处冲突")
        p.press("#feedbackQuery", "Enter")
        card = p.inner_text("#feedbackDiff")
        assert ("二摄" if role == "second" else "选片助理") in card
        assert "当前版" in card and "交接版" in card
        assert p.evaluate("exchangeSheet.scrollWidth<=exchangeSheet.clientWidth+1")
        p.focus("#feedbackDiff button")
        p.keyboard.press("Enter")
        assert p.locator("#exchangeRows input:focus").count() == 1
        assert not p.is_checked("#exchangeRows input") and p.is_disabled("#exchangeAccept")
        p.check("#exchangeRows input")
        assert p.is_disabled("#exchangeAccept") and "分歧待处理" in p.inner_text("#exchangeCount")
        assert p.evaluate("exchangeSheet.scrollWidth<=exchangeSheet.clientWidth+1")
        assert p.locator("#exchangeRows option[value=apply]").count() == int(role == "assistant")
        p.select_option("#exchangeRows select", decision)
        p.uncheck("#exchangeRows input")
        p.check("#exchangeRows input")
        assert p.input_value("#exchangeRows select") == "" and p.is_disabled("#exchangeAccept")
        p.select_option("#exchangeRows select", decision)
        expected = "将更新 1 张判片" if decision == "apply" else "不改判片"
        assert expected in p.inner_text("#exchangeCount")
        p.once("dialog", lambda d: d.accept())
        p.click("#exchangeAccept")
        p.wait_for_selector("#exchangeHint:has-text('已采纳')")
        assert p.is_hidden("#feedbackLookup") and p.input_value("#feedbackQuery") == ""
        assert p.evaluate("job.rows[0].manual") == ("cull" if decision == "apply" else "keep")
    p.wait_for_selector("#exchangeHistory:has-text('仅记录，未改判')")
    p.click("#exchangeSheet [data-close]")
    p.keyboard.press("Control+z")
    p.wait_for_function("()=>job.rows[0].manual==='keep'")


def test_exchange_ignores_late_files_and_closed_download(local_page):
    p, folder = local_page
    _open_sequence(p, folder)
    p.click("#exchangeOpen")
    p.set_input_files(
        "#exchangeFile", {"name": "bad.json", "mimeType": "application/json", "buffer": b"?"}
    )
    p.wait_for_selector("#exchangeHint:has-text('格式无效')")
    p.evaluate("""()=>{
      const wire=api;
      window.replies=0;
      api=async(op,args)=>{
        if(op==='exchangePreview')replies++;
        const result=await wire(op,args);
        if(op==='exchangeIssue')return new Promise(resolve=>window.finishIssue=()=>resolve(result));
        return result;
      };
      File.prototype.text=()=>new Promise(resolve=>window.finishFile=()=>resolve('{}'));
    }""")
    downloads = []
    p.on("download", lambda item: downloads.append(item))
    p.click("#exchangeCreate")
    p.wait_for_function("()=>!!window.finishIssue")
    p.set_input_files(
        "#exchangeFile", {"name": "peer.json", "mimeType": "application/json", "buffer": b"{}"}
    )
    p.wait_for_function("()=>!!window.finishFile")
    p.click("#exchangeSheet [data-close]")
    p.click("#exchangeOpen")
    p.evaluate("()=>{finishFile();finishIssue()}")
    p.wait_for_selector("#exchangeHistory:has-text('客户')")
    assert p.is_enabled("#exchangeCreate") and p.is_enabled("#exchangeRole")
    assert not downloads and p.evaluate("replies===0 && job.revision===0")
    assert p.inner_text("#exchangeHint") == "" and p.is_disabled("#exchangeAccept")


def test_personal_stop_false_activation_check_is_local_only(local_page):
    page = _acoustic_stop_page(local_page)
    assert page.is_hidden("#checkFalseStop")
    for _ in range(2):
        _capture_word(page, "learnStop", "normal")
    page.set_viewport_size({"width": 320, "height": 740})
    page.evaluate("()=>{inputTrack.enabled=true}")
    page.click("#checkFalseStop")
    page.wait_for_selector("#listening:has-text('普通指令')")
    assert page.is_disabled("#tryStop") and page.is_disabled("#forgetStop")
    assert "取消检查" in page.inner_text("#checkFalseStop")
    assert "不转写" in page.inner_text("#stopHelp")
    assert page.evaluate("stopSetup.scrollWidth<=stopSetup.clientWidth+1")
    page.click("#checkFalseStop")
    assert page.evaluate("!voiceSession && !inputTrack.enabled")
    _capture_word(page, "checkFalseStop", "different")
    assert "没有触发停止" in page.inner_text("#stopHelp")
    _capture_word(page, "checkFalseStop", "mixed")
    assert "触发了停止" in page.inner_text("#stopHelp")
    assert page.evaluate("stopExamples.length===2 && !heard && !job.revision")
    assert page.is_disabled("#execute") and page.input_value("#promptText") == "保留这段手写草稿"
    page.click("#forgetStop")
    assert page.is_hidden("#checkFalseStop")


def _reconnect_file(p):
    data = p.evaluate("""async()=>{
      const pack=await api('exchangeIssue',{indices:[0],role:'assistant'});
      return {schema:'pixcull.review.v1',batch:pack.batch,role:pack.role,
        answers:[{ref:pack.frames[0].ref,vote:'keep',note:'逆光'}]};
    }""")
    return {
        "name": "reconnect.json",
        "mimeType": "application/json",
        "buffer": json.dumps(data).encode(),
    }


@pytest.mark.parametrize("failure", ["before", "after", "stale"])
def test_exchange_reconnect_reads_once_and_never_replays_a_write(local_page, failure):
    p, folder = local_page
    _open_sequence(p, folder)
    data = _reconnect_file(p)
    p.click("#exchangeOpen")
    p.set_input_files("#exchangeFile", data)
    p.wait_for_selector("#exchangeRows:has-text('待核对')")
    p.check("#exchangeRows input")
    p.evaluate(
        """async failure=>{
      const wire=api;
      if(failure==='stale')await wire('manual',{indices:[0],value:'cull'});
      window.submitted=0;
      api=async(op,args)=>{
        if(op!=='exchangeApply'||++submitted>1)return wire(op,args);
        if(failure==='before')throw new TypeError('offline');
        const result=await wire(op,args);
        if(failure==='after')throw new TypeError('lost acknowledgement');
        return result;
      };
    }""",
        failure,
    )
    p.once("dialog", lambda dialog: dialog.accept())
    p.click("#exchangeAccept")
    p.wait_for_selector("#exchangeRetry:visible")
    assert p.is_disabled("#exchangeAccept") and not p.locator("#exchangeRows input").count()
    p.press("#exchangeRetry", "Enter")
    p.wait_for_selector("#exchangeHint:has-text('已重新核对')")
    assert p.evaluate("submitted===1") and p.is_disabled("#exchangeAccept")
    assert not p.is_checked("#exchangeRows input")
    if failure == "after":
        assert "已采纳 1 / 1" in p.inner_text("#exchangeHint")
        assert p.is_disabled("#exchangeRows input")
        assert p.evaluate("job.revision===1 && job.rows[0].manual==='keep'")
        p.wait_for_selector("#exchangeHistory:has-text('逆光')")
    elif failure == "stale":
        assert "存在冲突" in p.inner_text("#exchangeRows")
        assert p.evaluate("job.revision===1 && job.rows[0].manual==='cull'")
        p.check("#exchangeRows input")
        assert p.is_disabled("#exchangeAccept")
        p.select_option("#exchangeRows select", "record")
        assert "不改判片" in p.inner_text("#exchangeCount")
        p.once("dialog", lambda dialog: dialog.accept())
        p.click("#exchangeAccept")
        p.wait_for_function("()=>job.revision===2")
        assert p.evaluate("submitted===2 && job.rows[0].manual==='cull'")
    else:
        assert p.evaluate("job.revision===0 && !job.rows[0].manual")
        assert p.is_enabled("#exchangeRows input")
        p.check("#exchangeRows input")
        p.once("dialog", lambda dialog: dialog.accept())
        p.click("#exchangeAccept")
        p.wait_for_function("()=>job.revision===1")
        assert p.evaluate("submitted===2 && job.rows[0].manual==='keep'")
    p.click("#exchangeSheet [data-close]")
    p.keyboard.press("Control+z")
    p.wait_for_function(
        "()=>!job.rows[0].manual"
        if failure != "stale"
        else "()=>job.revision===3 && job.rows[0].manual==='cull'"
    )


def test_exchange_late_reconnect_discard_and_replaced_inventory(local_page):
    p, folder = local_page
    _open_sequence(p, folder)
    data = _reconnect_file(p)
    p.click("#exchangeOpen")
    p.evaluate("""()=>{
      const wire=api;
      window.calls=0;
      api=async(op,args)=>{
        if(op==='exchangePreview')throw new TypeError('offline');
        if(op==='open'){
          if(++calls===1)return new Promise(resolve=>window.late=()=>resolve(wire(op,args)));
          return {...await wire(op,args),itemOrder:'replaced'};
        }
        return wire(op,args)
      }
    }""")
    p.set_input_files("#exchangeFile", data)
    p.click("#exchangeDiscard")
    assert "选择意见文件" in p.inner_text("#exchangeSheet .pcFile:has(#exchangeFile)")
    assert p.is_hidden("#exchangeRecovery")
    p.set_input_files("#exchangeFile", data)
    p.click("#exchangeRetry")
    p.wait_for_function("()=>!!window.late")
    p.click("#exchangeSheet [data-close]")
    p.click("#exchangeOpen")
    p.evaluate("()=>late()")
    assert p.inner_text("#exchangeHint") == "" and p.is_hidden("#exchangeRecovery")
    p.set_input_files("#exchangeFile", data)
    p.click("#exchangeRetry")
    p.wait_for_selector("#exchangeHint:has-text('照片清单已变化')")
    assert p.evaluate("job.revision===0 && job.itemOrder!=='replaced'")
    assert p.is_disabled("#exchangeAccept") and p.is_hidden("#exchangeRecovery")


def test_exchange_guest_resumes_only_same_batch_empty_rows(local_page, tmp_path):
    p, folder = local_page
    _open_sequence(p, folder)
    p.keyboard.press("Shift+ArrowRight")
    p.click("#exchangeOpen")
    page = tmp_path / "guest.html"
    with p.expect_download() as download:
        p.click("#exchangeCreate")
    download.value.save_as(page)
    guest = p.context.browser.new_page(viewport={"width": 320, "height": 720}, has_touch=True)
    errors = []
    guest.on("pageerror", lambda e: errors.append(str(e)))
    try:
        guest.goto(page.as_uri())
        items = guest.locator("article")
        assert items.count() == 2
        for i, vote in enumerate(["no", "keep"]):
            items.nth(i).locator("select").select_option(vote)
            items.nth(i).locator("input").fill("原意见" + str(i))
        with guest.expect_download() as receipt:
            guest.tap("header button")
        target = tmp_path / "reply.json"
        receipt.value.save_as(target)
        saved = json.loads(target.read_text())
        guest.reload()
        guest.tap("summary")

        def upload(doc):
            guest.set_input_files(
                "#resume",
                {
                    "name": "opinions.json",
                    "mimeType": "application/json",
                    "buffer": json.dumps(doc).encode(),
                },
            )

        for bad, error in [
            (dict(saved, batch="0" * 32), "同一角色"),
            (dict(saved, role="second"), "同一角色"),
            (dict(saved, answers=[saved["answers"][0]] * 2), "无效"),
            (
                dict(saved, answers=[saved["answers"][0], dict(saved["answers"][1], vote="cull")]),
                "无效",
            ),
            (dict(saved, answers=[dict(saved["answers"][0], vote="constructor")]), "无效"),
        ]:
            upload(bad)
            guest.wait_for_selector("#resumeStatus:has-text('" + error + "')")
            assert guest.is_hidden("#restore") and guest.is_disabled("header button")
            assert not items.nth(0).locator("input").input_value()
        guest.set_input_files("#resume", target)
        guest.wait_for_selector("#restore:visible")
        items.nth(0).locator("input").fill("本页备注")
        assert guest.is_hidden("#restore")
        items.nth(0).locator("select").select_option("maybe")
        guest.set_input_files("#resume", target)
        guest.wait_for_selector("#resumeStatus:has-text('可补入 1 张')")
        assert "1 处分歧" in guest.inner_text("#resumeStatus")
        assert not items.nth(1).locator("input").input_value()
        guest.tap("#restore")
        assert items.nth(0).locator("input").input_value() == "本页备注"
        assert items.nth(0).locator("select").input_value() == "maybe"
        assert items.nth(1).locator("input").input_value() == "原意见1"
        assert items.nth(1).locator("select").input_value() == "keep"
        assert guest.evaluate("document.documentElement.scrollWidth<=innerWidth")
        assert guest.is_enabled("header button")
        with guest.expect_download() as merged:
            guest.tap("header button")
        dest = tmp_path / "merged.json"
        merged.value.save_as(dest)
        assert [a["note"] for a in json.loads(dest.read_text())["answers"]] == [
            "本页备注",
            "原意见1",
        ]
        assert json.loads(target.read_text()) == saved
        p.set_input_files("#exchangeFile", dest)
        p.wait_for_selector("#exchangeRows:has-text('本页备注')")
        assert p.locator("#exchangeRows input").count() == 2
        assert p.is_disabled("#exchangeAccept") and p.evaluate("job.revision===0")
        p.evaluate("""()=>{
          const wire=api;
          api=async(op,args)=>{
            const result=await wire(op,args);
            if(op==='exchangeApply')throw new TypeError('lost reply');
            return result;
          };
        }""")
        p.locator("#exchangeRows input").first.check()
        p.once("dialog", lambda d: d.accept())
        p.click("#exchangeAccept")
        p.click("#exchangeRetry")
        p.wait_for_selector("#exchangeHint:has-text('已采纳 1 / 2')")
        p.press("#exchangeNext", "Enter")
        assert p.evaluate(
            "document.activeElement===document.querySelectorAll('#exchangeRows input')[1]"
        )
        assert not p.locator("#exchangeRows input:checked").count()
        assert p.is_disabled("#exchangeAccept") and p.evaluate("job.revision===1")
    finally:
        guest.close()
    assert not errors


def _open_timed_clip(p, folder):
    import os

    for i, path in enumerate(sorted(folder.iterdir())):
        exif = Image.Exif()
        exif[42033] = "sync-body"
        exif[36867] = f"2026:01:01 01:00:{i:02}"
        Image.new("RGB", (90, 70), (i * 12, 32, 60)).save(path, exif=exif)
        os.utime(path, (1712000000, 1712000000))
    _open_sequence(p, folder)
    p.click("#fieldOpen")
    p.click("#fieldScan")
    p.wait_for_selector("#fieldSave:enabled")
    p.click("#fieldClock > summary")
    p.fill("#fieldStart", "2")
    p.fill("#fieldAt", "21")
    p.click("#fieldRange summary")
    p.fill("#fieldEnd", "13")
    p.fill("#fieldUntil", "32")


def test_field_video_find_late_dialogue_export_and_locate_without_delivery(local_page):
    p, folder = local_page
    _open_timed_clip(p, folder)
    p.fill("#fieldFrom", "20")
    p.click("#fieldPreview")
    p.wait_for_selector("#fieldClockNote:text('视频位置')")
    assert p.is_disabled("#fieldSave")
    p.fill("#fieldTo", "34")
    body = (
        "\n\n".join(f"{i}\n00:00:20,000 --> 00:00:22,000\n场记 {i}" for i in range(1, 104))
        + "\n\n104\n00:00:33,000 --> 00:00:34,000\n誓言 Ａ <img src=x>"
    )
    p.set_input_files(
        "#fieldSrt", {"name": "day.srt", "mimeType": "text/plain", "buffer": body.encode()}
    )
    p.click("#fieldPreview")
    p.wait_for_selector("#clipSearch")
    assert "1 / 105" in p.inner_text("#fieldMatches")
    assert "14 张候选" in p.inner_text("#fieldMatches")
    p.click("button:text('更多候选')")
    assert p.locator("#fieldMatches .clipPhotos img").count() == 14
    p.fill("#clipSearch", "未命中")
    assert not p.locator("#fieldMatches .clipPhotos img").count()
    p.fill("#clipSearch", "誓言 a")
    assert p.locator("#fieldMatches img").count() == 1 and "#14" in p.inner_text("#fieldMatches .clipPhotos")
    with p.expect_download() as result:
        p.click("#fieldSave")
    body = result.value.path().read_text()
    assert "誓言" not in body and "场记" not in body
    record = json.loads(body)
    assert not record["stages"] and record["report"]["cues"][-1]["photos"] == [13]
    p.locator("#fieldMatches .clipPhotos button").press("Enter")
    p.wait_for_function("() => active === 13 && !document.getElementById('fieldSheet').open")
    assert p.evaluate("job.revision") == 0


def test_field_video_manual_range_replacement_blocks_outdated_match(local_page):
    p, folder = local_page
    _open_timed_clip(p, folder)
    p.fill("#fieldFrom", "23")
    p.fill("#fieldTo", "24")
    p.click("#fieldPreview")
    p.wait_for_selector("#fieldMatches .clipPhotos button")
    assert "#4" in p.inner_text("#fieldMatches .clipPhotos")
    p.fill("#fieldTo", "25")
    assert p.is_disabled("#fieldSave") and p.is_hidden("#clipSearch")
    p.click("#fieldPreview")
    p.wait_for_selector("#fieldMatches .clipPhotos button")
    assert p.locator("#fieldMatches .clipPhotos img").count() == 2
    Image.new("RGB", (90, 70), (88, 90, 200)).save(folder / "03.jpg")
    p.locator("#fieldMatches .clipPhotos button").first.click()
    p.wait_for_selector("#fieldClockNote:text('重新扫描')")
    assert p.is_disabled("#fieldSave") and p.is_disabled("#fieldPreview")
    assert p.is_hidden("#clipSearch") and p.evaluate("job.revision") == 0
    p.click("#fieldReset")
    assert all(not p.input_value("#field" + k) for k in ["At", "End", "Until", "From", "To"])


def test_card_preflight_pause_and_resume_before_import(local_page):
    import os
    import shutil

    p, folder = local_page
    for path in sorted(folder.glob("*.jpg")):
        os.utime(path, (1700000000, 1700000000))
    for name in ["first", "second"]:
        d = folder / name
        d.mkdir()
        for i in [0, 1]:
            shutil.copy2(folder / f"0{i}.jpg", d / f"0{i}.jpg")
    p.click("#openFolder")
    p.fill("#path", str(folder))
    p.evaluate("""() => {
        const orig = api;
        api = async (op, args) => {
            const result = await orig(op, args);
            if (op === 'cardPreflight' && !args.ticket)
                await new Promise(resolve => window.releaseCheck = resolve);
            return result;
        };
    }""")
    p.click("#cardRun")
    p.wait_for_function("() => !!window.releaseCheck")
    p.click("#cardPause")
    p.evaluate("() => releaseCheck()")
    p.wait_for_selector("#cardRun:text('继续预检')")
    assert "16 / 18" in p.inner_text("#cardNote")
    assert p.is_disabled("#local .primary")
    assert not (folder.parent / "studio").exists() or not list(
        (folder.parent / "studio").glob("*/state.json")
    )
    p.click("#cardRun")
    p.wait_for_selector("#cardReport summary")
    p.click("#cardReport summary:text('子目录内容与份数相同')")
    p.wait_for_selector("#cardReport details[open] p")
    assert "first　/　second" in p.inner_text("#cardReport")
    p.click("#local .primary")
    p.wait_for_selector("#frame0")
    assert p.evaluate("job.total === 18 && job.revision === 0")


def test_card_preflight_late_response_cannot_unlock_other_root(local_page):
    p, folder = local_page
    p.click("#openFolder")
    p.fill("#path", str(folder))
    p.evaluate("""() => {
        const orig = api;
        api = (op, args) => op === 'cardPreflight'
          ? new Promise(resolve => window.releaseCheck = () => resolve(orig(op, args)))
          : orig(op, args);
    }""")
    p.click("#cardRun")
    assert p.is_disabled("#local .primary")
    p.wait_for_function("() => cardNote.textContent.includes('请保持连接')")
    p.click("#cardPause")
    assert "读完后暂停" in p.inner_text("#cardNote")
    p.fill("#path", str(folder / "other"))
    with p.expect_response(lambda r: r.url.endswith("/studio/api")):
        p.evaluate("() => releaseCheck()")
    assert p.is_hidden("#cardReport summary") and p.is_enabled("#local .primary")
    assert p.is_hidden("#cardClear")
    p.click("#cardRun")
    p.click("#cardClear")
    assert p.is_enabled("#local .primary")
    assert p.is_hidden("#cardPause")


def test_field_pick_two_clock_pairs_across_time_zones_and_undo(local_page):
    import os

    p, folder = local_page
    for i, path in enumerate(sorted(folder.iterdir())):
        exif = Image.Exif()
        exif[42033] = f"body-{i % 2}"
        exif[36867] = f"2026:01:01 0{8 + i % 2}:0{i // 2}:0{i % 2}"
        exif[36881] = "+09:00" if i % 2 else "+08:00"
        Image.new("RGB", (90, 70), (i * 12, 32, 60)).save(path, exif=exif)
        os.utime(path, (1712000000, 1712000000))
    before = [path.read_bytes() for path in sorted(folder.iterdir())]
    _open_sequence(p, folder)
    p.click("#fieldOpen")
    p.click("#fieldScan")
    p.wait_for_selector("#fieldSave:enabled")
    p.click("#fieldClock > summary")
    rails = p.locator(".clockTrack")
    assert rails.count() == 2 and "UTC" in p.inner_text("#cameraTracks")
    for n in [0, 1]:
        rails.first.press("Enter")
        p.locator("#cameraTracks .clipPhotos button").nth(n).click()
        p.locator("#cameraTracks .clipPhotos button").nth(n).click()
    assert p.input_value("#fieldAnchors") == "1 2\n3 4"
    p.click("#fieldPreview")
    p.wait_for_selector("#fieldSave:enabled")
    assert "已校准" in p.inner_text("#cameraTracks")
    assert "1.000 秒" in p.inner_text("#fieldTimes")
    assert "08:00:00+08:00" in p.inner_text("#fieldTimes")
    p.set_viewport_size({"width": 320, "height": 748})
    assert p.locator("#fieldTimes .fieldTimeRow").count() == 14
    assert p.evaluate("""() => [fieldTimes, fieldClock, ...fieldTimes.querySelectorAll('.fieldTimeRow')]
        .every(el=>el.scrollWidth<=el.clientWidth+1)""")
    p.click("#cameraTracks button:text('撤回上一对')")
    assert "已校准" not in p.inner_text("#cameraTracks")
    assert p.input_value("#fieldAnchors") == "1 2"
    p.click("#fieldPreview")
    p.wait_for_selector("#fieldClockNote:text('至少两对')")
    assert p.is_disabled("#fieldSave")
    p.click("#fieldReset")
    p.wait_for_selector("#fieldSave:enabled")
    assert "已校准" not in p.inner_text("#fieldTimes")
    assert p.evaluate("job.revision === 0")
    assert before == [path.read_bytes() for path in sorted(folder.iterdir())]


def test_offline_batch_relink_on_moved_folder_does_not_adopt_votes(local_page):
    p, folder = local_page
    _open_sequence(p, folder)
    p.click("#frame0")
    p.keyboard.press("Shift+ArrowRight")
    p.click("#exchangeOpen")
    p.select_option("#exchangeRole", "assistant")
    with p.expect_download() as guest:
        p.click("#exchangeCreate")
    assert str(folder) not in guest.value.path().read_text()
    p.click(".sourceRelink summary")
    moved = folder.rename(folder.parent / "new-location")
    (moved / "01.jpg").write_bytes(b"not the original")
    p.fill(".sourceRelink input[type=text]", str(moved))
    p.click(".sourceRelink button:text('检查原片')")
    p.wait_for_selector(".sourceRelink small:text('可重联 1 / 2')")
    assert "内容已改变" in p.inner_text(".sourceRelink")
    assert "原清单" in p.inner_text(".sourceRelink")
    assert p.locator(".sourceRelink input[type=checkbox]:disabled").count() == 1
    p.check(".sourceRelink input[type=checkbox]:enabled")
    p.fill(".sourceRelink input[type=text]", str(moved) + "/")
    assert not p.locator(".sourceRelink input[type=checkbox]").count()
    p.click(".sourceRelink button:text('检查原片')")
    p.check(".sourceRelink input[type=checkbox]:enabled")
    p.click(".sourceRelink button:text('重联勾选原片')")
    p.wait_for_selector("#exchangeHint:text('已重联')")
    assert p.evaluate("job.revision === 1 && job.rows.every(r => !r.manual)")
    uid = p.evaluate("job.id")
    assert studio.source_for(uid, 0) == moved / "00.jpg"
    p.click("#exchangeSheet [data-close]")
    p.keyboard.press("Control+z")
    p.wait_for_function("() => job.revision === 2")
    with pytest.raises(ValueError):
        studio.source_for(uid, 0)


def test_shot_cast_identity_replacement_requires_new_preview(local_page):
    p, folder = local_page
    _open_sequence(p, folder)
    p.click("#openBrief")
    p.click("#shotImport summary")
    p.select_option("#shotKind", "portrait")
    p.fill(
        "#shotData",
        "角色,服装,景别,组合,用途,人物代号,状态\n"
        "伴郎,礼服,半身,单人,相册,001,必拍\n"
        "伴郎,礼服,半身,单人,相册,002,必拍\n"
        "伴郎,礼服,半身,单人,发布,002,禁发",
    )
    p.click("#shotPreview")
    p.wait_for_selector("#shotPeople:has-text('含禁发')")
    assert p.locator("#shotPeople input").count() == 1
    p.fill("#shotPeople input", "003")
    assert p.is_disabled("#shotUse")
    p.click("#shotPreview")
    p.wait_for_selector("#shotResult:has-text('003')")
    p.click("#shotUse")
    p.wait_for_selector("#briefRows:has-text('003')")
    text = p.inner_text("#briefRows")
    assert "001" not in text and "002" in text and "禁发" in text
    assert p.evaluate("job.revision") == 0


def test_exchange_assistant_fields_can_be_restored_and_merged_without_replacing_vote(
    local_page, tmp_path
):
    p, folder = local_page
    _open_sequence(p, folder)
    p.click("#frame0")
    p.click("#exchangeOpen")
    p.select_option("#exchangeRole", "assistant")
    guest_page = tmp_path / "assistant.html"
    with p.expect_download() as download:
        p.click("#exchangeCreate")
    download.value.save_as(guest_page)
    guest = p.context.browser.new_page(viewport={"width": 320, "height": 720}, has_touch=True)
    errors = []
    guest.on("pageerror", lambda e: errors.append(str(e)))
    try:
        guest.goto(guest_page.as_uri())
        guest.tap("article summary")
        guest.select_option("select[data-change=flag]", "⚑")
        guest.select_option("select[data-change=mark]", "★★★★")
        assert guest.is_disabled("header button")
        guest.select_option("article > label select", "keep")
        assert guest.evaluate("document.documentElement.scrollWidth<=innerWidth")
        with guest.expect_download() as receipt:
            guest.tap("header button")
        path = tmp_path / "proposal.json"
        receipt.value.save_as(path)
        guest.reload()
        guest.tap("header ~ details summary")
        guest.set_input_files("#resume", path)
        guest.tap("#restore")
        assert guest.input_value("[data-change=mark]") == "★★★★"
        assert not errors
    finally:
        guest.close()
    p.set_input_files("#exchangeFile", path)
    p.check("#exchangeRows input")
    assert p.is_disabled("#exchangeAccept")
    p.select_option("#exchangeRows select:not([data-field])", "record")
    p.select_option("select[data-field=mark]", "incoming")
    assert p.is_disabled("#exchangeAccept")
    p.select_option("select[data-field=flag]", "local")
    p.once("dialog", lambda d: d.accept())
    p.click("#exchangeAccept")
    p.wait_for_selector("#exchangeHistory:has-text('已采用')")
    assert p.evaluate("job.rows[0].label === '★★★★' && !job.rows[0].manual")
    p.click("#exchangeSheet [data-close]")
    p.keyboard.press("Control+z")
    p.wait_for_function("() => job.revision === 2 && !job.rows[0].label")


def test_people_review_manually_tracks_frames_split_merge_undo_and_purge(local_page):
    p, folder = local_page
    _open_sequence(p, folder)
    p.click("#frame0")
    p.keyboard.press("Shift+ArrowRight")
    p.click("#peopleOpen")
    assert not p.locator("#peoplePhoto img").count()
    p.click("#peopleStart")
    p.wait_for_function("() => document.querySelector('#peoplePhoto img')?.naturalWidth")
    assert "无可用" in p.inner_text("#peopleDetected")
    p.locator("#peoplePhoto").press("Enter")
    p.locator("#peoplePhoto").press("ArrowRight")
    p.select_option("#peopleIntent", label="浅景深陪体")
    p.locator("#peopleZoom").press("ArrowRight")
    p.click("#peopleRef")
    assert "浅景深陪体" in p.inner_text("#peopleStrip")
    p.click("#peoplePrev")
    p.wait_for_function("() => document.querySelector('#peoplePhoto img')?.naturalWidth")
    assert p.is_disabled("#peopleRef")
    box = p.locator("#peoplePhoto").bounding_box()
    p.mouse.move(box["x"] + 12, box["y"] + 12)
    p.mouse.down()
    p.mouse.move(box["x"] + 52, box["y"] + 48)
    p.mouse.up()
    assert "已关联 2 / 2" in p.inner_text("#peopleCoverage")
    p.click("#peopleSplit")
    assert "共有 2 人" in p.inner_text("#peopleCoverage")
    p.click("#peopleMerge")
    assert "共有 1 人" in p.inner_text("#peopleCoverage")
    p.click("#peopleNext")
    assert p.input_value("#peopleZoom") == "1.25"
    assert "浅景深陪体" in p.inner_text("#peopleEvidence")
    assert p.inner_text("#peopleRef") == "取消此人参考帧"
    p.click("#peopleUndo")
    assert "共有 2 人" in p.inner_text("#peopleCoverage")
    p.click("#peopleSheet [data-close]")
    p.wait_for_function("() => !document.querySelector('#peoplePhoto img')")
    assert not p.locator("#peopleStrip canvas").count()
    assert p.evaluate("job.revision === 0 && chosen.size === 2")


def test_people_review_missing_detection_duplicate_and_keyboard_cancel(local_page):
    p, folder = local_page
    _open_sequence(p, folder)
    p.click("#frame0")
    p.evaluate("""() => job.rows[0].persons = [
        {box:[.12,.2,.33,.4], meaningful:true, frontal:false, eyes:'risk', blur:'clear'},
        {box:[0,0,0,0], meaningful:true}
    ]""")
    p.click("#peopleOpen")
    p.set_viewport_size({"width": 320, "height": 720})
    p.click("#peopleStart")
    p.wait_for_function("() => document.querySelector('#peoplePhoto img')?.naturalWidth")
    assert p.locator("#peopleDetected button").count() == 1
    p.click("#peopleDetected button")
    assert "闭眼" in p.inner_text("#peopleEvidence")
    p.select_option("#peopleIntent", label="闭目表演")
    assert "闭眼" not in p.inner_text("#peopleEvidence")
    p.click("#peopleAdd")
    p.click("#peopleDetected button")
    assert "已分配" in p.inner_text("#peopleStatus")
    p.locator("#peoplePhoto").press("Enter")
    p.click("#peopleMerge")
    assert "不会覆盖" in p.inner_text("#peopleStatus")
    assert p.evaluate("peopleSheet.scrollWidth<=peopleSheet.clientWidth+1")
    p.once("dialog", lambda d: d.accept())
    p.click("#peopleClear")
    assert p.is_hidden("#peopleBoard") and not p.locator("#peopleStrip button").count()
    assert p.evaluate("job.revision===0")
    p.keyboard.press("Escape")
    p.wait_for_selector("#peopleSheet", state="hidden")


def test_people_tone_anchor_and_light_are_per_person_and_expire_on_box_change(local_page):
    p, folder = local_page
    _open_sequence(p, folder)
    p.click("#frame0")
    p.keyboard.press("Shift+ArrowRight")
    p.click("#peopleOpen")
    p.click("#peopleStart")

    def box():
        p.wait_for_function("() => document.querySelector('#peoplePhoto img')?.naturalWidth")
        p.locator("#peoplePhoto").press("Enter")
        assert p.is_disabled("#peopleMeasure")

    box()
    p.click("#peopleRef")
    p.click("#peopleTone summary")
    p.select_option("#peopleLight", label="日光")
    p.click("#peopleMeasure")
    assert "此框已用作参考" in p.inner_text("#peopleToneResult")
    p.click("#peoplePrev")
    box()
    p.select_option("#peopleLight", label="彩灯")
    p.click("#peopleMeasure")
    assert "已跳过比较" in p.inner_text("#peopleToneResult")
    p.select_option("#peopleLight", label="日光")
    assert "触顶" not in p.inner_text("#peopleToneResult")
    p.click("#peopleMeasure")
    assert "亮度差" in p.inner_text("#peopleToneResult")
    assert p.locator("#peopleToneResult i").count() == 2
    p.locator("#peopleZoom").press("ArrowRight")
    assert "亮度差" in p.inner_text("#peopleToneResult")
    p.locator("#peoplePhoto").press("ArrowRight")
    assert "亮度差" not in p.inner_text("#peopleToneResult")
    p.click("#peopleUndo")
    assert "亮度差" in p.inner_text("#peopleToneResult")
    p.click("#peopleAdd")
    assert p.input_value("#peopleLight") == "" and not p.locator("#peopleToneResult i").count()
    p.click("#peopleSheet [data-close]")
    p.wait_for_function("() => !document.querySelector('#peoplePhoto img')")
    assert not p.inner_text("#peopleToneResult") and p.evaluate("job.revision === 0")


def test_mask_layer_enable_and_strength_stay_with_one_draft(local_page):
    p, folder = local_page
    _open_sequence(p, folder)
    p.click("#frame0")
    p.click("#detailView")
    p.click("#brush summary")
    for tool in ["spot", "protect"]:
        p.select_option("#maskTool", tool)
        p.locator("#big").evaluate("e=>e.decode()")
        box = p.locator("#big").bounding_box()
        x, y, w, h = (box[k] for k in ["x", "y", "width", "height"])
        p.mouse.move(x + w * 0.25, y + h * 0.25)
        p.mouse.down()
        p.mouse.move(x + w * 0.7, y + h * 0.7, steps=3)
        p.mouse.up()
    assert p.locator("#maskLayers input[type=checkbox]").count() == 2
    p.click("#saveEdit")
    p.wait_for_selector("#editStatus:text('当前已保存配方')")
    assert p.evaluate("job.rows[0].recipe.masks[1].amount===100")
    p.locator("#maskLayers input[type=checkbox]").last.uncheck()
    assert p.locator("#maskLayers input[type=range]").last.is_disabled()
    p.locator("#maskLayers input[type=range]").first.press("ArrowLeft")
    assert p.evaluate("job.rows[0].recipe.masks[1].enabled===undefined")
    assert p.evaluate("job.rows[0].recipe.masks[0].amount===55 && recipe.masks[0].amount===54")
    p.click("#saveEdit")
    p.wait_for_function("() => job.revision===2 && job.rows[0].recipe.masks[1].enabled===false")
    p.keyboard.press("Control+z")
    p.wait_for_function("() => job.revision===3 && job.rows[0].recipe.masks[1].enabled===undefined")
    assert p.evaluate("!job.rows[1].recipe.masks")


def test_scoped_client_preview_rechecks_selection_and_excludes_blocked_photo(local_page):
    p, folder = local_page
    _open_sequence(p, folder)
    p.evaluate("""async () => {
        const spec = {text:'敬茶 1张\\n禁发 后台',links:[[0,1],[2]],limit:2};
        const plan = await api('briefPlan',spec);
        await mutate('briefApply',{...spec,token:plan.token,confirm:true});
    }""")
    p.click("#frame0")
    p.keyboard.press("Shift+ArrowRight")
    p.keyboard.press("Shift+ArrowRight")
    p.click("#exchangeOpen")
    p.select_option("#exchangeAudience", "family")
    assert p.locator("#audiencePicks button").count() == 2
    assert not p.locator("#audiencePicks [data-index='2']").count()
    p.click("#audiencePicks [data-index='1']")
    p.select_option("#exchangeAudience", "brand")
    assert p.is_disabled("#exchangeCreate")
    p.click("#audiencePicks [data-index='0']")
    with p.expect_download() as shared:
        p.click("#exchangeCreate")
    page = shared.value.path().read_text()
    assert str(folder) not in page and "00.jpg" not in page
    assert page.count('"photo":"') == 1
    p.wait_for_selector("#exchangeHistory:has-text('品牌')")
    assert p.is_disabled("#exchangeCreate")
    p.click("#audiencePicks [data-index='1']")
    assert p.is_disabled("#exchangeCreate")
    p.click("#audienceMap summary")
    assert "移除 1 张" in p.inner_text("#audienceDelta")
    assert p.locator("#audienceGrid .scopePreview").all_text_contents() == ["移除", "新增"]
    assert "02.jpg" not in p.inner_text("#audienceGrid")
    for width in (390, 320):
        p.set_viewport_size({"width": width, "height": 800})
        assert p.locator("#exchangeSheet").evaluate("el=>el.scrollWidth<=el.clientWidth+1")
    p.fill("#audienceNote", "替换客户不再使用的照片")
    p.once("dialog", lambda d: d.accept())
    with p.expect_download() as replacement:
        p.click("#exchangeCreate")
    assert "替换客户" not in replacement.value.path().read_text()
    p.wait_for_selector("#exchangeHistory:has-text('已替换')")
    assert p.evaluate("job.revision") == 1


def test_people_review_requires_reason_and_resets_on_new_project_revision(local_page):
    p, folder = local_page
    _open_sequence(p, folder)
    p.click("#frame0")
    p.click("#peopleOpen")
    p.click("#peopleStart")
    p.wait_for_function("() => document.querySelector('#peoplePhoto img')?.naturalWidth")
    p.locator("#peoplePhoto").press("Enter")
    for width in (390, 320):
        p.set_viewport_size({"width": width, "height": 780})
        assert p.locator("#peopleSheet").evaluate("e => e.scrollWidth <= e.clientWidth")
        assert p.locator("#peopleEdge").evaluate("e => 14 <= e.clientWidth && e.clientWidth < 32")
    p.fill("#peopleReason", "   ")
    assert p.is_disabled("#peopleWaive") and p.is_disabled("#peopleAccept")
    p.fill("#peopleReason", "保留暗调逆光")
    p.click("#peopleWaive")
    p.wait_for_selector("#peopleCheck:text('已豁免')")
    assert p.is_disabled("#peoplePending") and p.evaluate("job.revision === 0")
    p.click("#peopleRef")
    assert "已豁免" not in p.inner_text("#peopleCheck")
    p.click("#peopleTone summary")
    p.select_option("#peopleLight", label="逆光")
    p.click("#peopleMeasure")
    p.check("#peopleEdge")
    p.click("#peopleAccept")
    p.wait_for_selector("#peopleCheck:text('已复核')")
    assert p.evaluate("job.revision===0")
    studio.command(
        {
            "id": p.evaluate("job.id"),
            "action": "manual",
            "revision": 0,
            "indices": [1],
            "value": "keep",
        }
    )
    p.fill("#peopleReason", "新说明")
    p.click("#peopleWaive")
    p.wait_for_selector("#peopleStatus:text('项目已换版')")
    assert not p.input_value("#peopleReason") and p.is_hidden("#peopleBoard")
    assert not p.locator("#peopleStrip button").count()


def test_people_compare_saved_recipe_and_drop_late_results(local_page):
    p, folder = local_page
    _open_sequence(p, folder)
    p.evaluate("() => mutate('edit',{indices:[0],value:{exposure:1.5}})")
    p.click("#frame0")
    p.click("#peopleOpen")
    p.click("#peopleStart")
    p.wait_for_function("() => document.querySelector('#peoplePhoto img')?.naturalWidth")
    p.locator("#peoplePhoto").press("Enter")
    p.click("#peopleRef")
    p.click("#peopleTone summary")
    p.select_option("#peopleLight", label="日光")
    assert p.is_disabled("#peopleDevelop")
    p.click("#peopleMeasure")
    p.click("#peopleDevelop")
    p.wait_for_selector("#peopleToneResult:has-text('亮度变化 +')")
    assert p.locator("#peopleToneResult i").count() == 3
    p.evaluate("""() => {
        const real = api;
        api = async (op, args) => {
            const result = await real(op, args);
            if(op === 'toneProof') await new Promise(resolve => window.finishTone = resolve);
            return result;
        };
    }""")
    p.click("#peopleDevelop")
    p.wait_for_function("() => !!window.finishTone")
    p.select_option("#peopleLight", label="混光")
    p.evaluate("() => finishTone()")
    assert "亮度变化" not in p.inner_text("#peopleToneResult") and p.is_disabled("#peopleDevelop")
    p.click("#peopleMeasure")
    p.click("#peopleSheet [data-close]")
    assert p.evaluate("job.revision===1 && job.rows[0].recipe.exposure===1.5")


def test_ev_slots_manual_split_and_restore_on_narrow_screen(local_page):
    from PIL.TiffImagePlugin import IFDRational

    p, folder = local_page
    for i, ev in enumerate([-2, 2, -2, 0, 2]):
        ex = Image.Exif()
        ex[36867] = f"2026:02:20 11:20:{i:02}"
        ex[37380] = IFDRational(ev, 1)
        ex[37386] = IFDRational(24, 1)
        ex[42033] = "body-A"
        Image.new("RGB", (75, 100), (70, 40, i)).save(folder / f"{i:02}.jpg", exif=ex)
    _open_sequence(p, folder)
    for _ in range(4):
        p.keyboard.press("Shift+ArrowRight")
    p.click("#sceneOpen")
    p.select_option("#sceneMode", "exposure")
    p.click("#sceneRun")
    p.wait_for_selector("#sceneGroups .evRepeat")
    p.set_viewport_size({"width": 320, "height": 700})
    p.locator("#sceneGroups [data-frame='2']").press("Enter")
    p.wait_for_function("()=>document.activeElement.id==='sceneCanvas'")
    p.click("#sceneSplit")
    p.wait_for_selector("#sceneGroups:has-text('手动拆分')")
    assert "缺少 0 EV" in p.locator(".evCycle").first.inner_text()
    assert p.locator(".evMissing").count() == 1
    assert p.locator("#sceneSheet").evaluate("el=>el.scrollWidth<=el.clientWidth+1")
    p.click("#sceneSplit")
    p.wait_for_selector("#sceneGroups .evRepeat")
    assert "手动拆分" not in p.inner_text("#sceneGroups")
    with p.expect_download() as doc:
        p.click("#sceneDownload")
    record = json.loads(doc.value.path().read_text())
    assert "stamp" not in record["analysis"]
    assert record["analysis"]["groups"][0]["repeat"] == [-2]


def test_pano_manual_edge_follows_pair_and_download_detects_replaced_file(local_page):
    p, folder = local_page
    _open_sequence(p, folder)
    p.keyboard.press("Shift+ArrowRight")
    p.click("#sceneOpen")
    p.select_option("#sceneMode", "exposure")
    p.click("#sceneRun")
    p.click("#pano summary")
    p.click("#panoBuild")
    p.wait_for_selector(".panoCheck select")
    p.select_option(".panoCheck select", "insufficient")
    cells = p.locator("#panoGrid button")
    cells.first.click()
    assert p.is_disabled("#panoSave")
    cells.nth(1).click()
    p.wait_for_selector("#panoUndo:enabled")
    assert not p.input_value(".panoCheck select")
    p.click("#panoUndo")
    p.wait_for_selector("#panoSave:enabled")
    assert p.input_value(".panoCheck select") == "insufficient"
    with p.expect_download() as doc:
        p.click("#panoSave")
    data = json.loads(doc.value.path().read_text())
    assert data["edges"][0]["manual"] == "insufficient"
    assert data["edges"][0]["state"] == "unknown"
    assert "stamp" not in data and not data["deliveryCount"]
    Image.new("RGB", (96, 80), "white").save(folder / "00.jpg")
    downloads = []
    p.on("download", lambda file: downloads.append(file))
    p.click("#panoSave")
    p.wait_for_selector("#sceneStatus:has-text('已停止下载')")
    assert not downloads and p.is_hidden("#panoSave")
    assert p.evaluate("job.revision===0")


def test_scene_horizon_keeps_pano_and_manual_motion_per_frame(local_page):
    p, folder = local_page
    _open_sequence(p, folder)
    p.keyboard.press("Shift+ArrowRight")
    p.click("#sceneOpen")
    p.select_option("#sceneMode", "exposure")
    p.click("#sceneRun")
    p.wait_for_selector("#sceneStats:has-text('图像文件预览')")
    p.click("#pano summary")
    p.fill("#panoWidth", "2")
    p.click("#panoBuild")
    p.wait_for_selector(".panoCheck select")
    p.select_option(".panoCheck select", "uncertain")
    p.select_option("#sceneMotion", "long")
    p.select_option("#sceneHorizon", "33")
    p.wait_for_selector("#sceneHorizon:enabled")
    assert p.input_value(".panoCheck select") == "uncertain"
    p.set_viewport_size({"width": 320, "height": 720})
    assert p.locator("#panoGrid").evaluate("e=>e.scrollWidth<=e.clientWidth+1")
    assert p.locator("#sceneDelta").evaluate("e=>e.clientHeight===18 && e.clientWidth===18")
    p.click("#scenePrev")
    assert p.input_value("#sceneMotion") == ""
    p.click("#sceneNext")
    assert p.input_value("#sceneMotion") == "long"
    with p.expect_download() as doc:
        p.click("#sceneDownload")
    data = json.loads(doc.value.path().read_text())
    assert data["motionNotes"] == {"1": "long"} and data["analysis"]["horizon"] == 33
    assert data["analysis"]["rows"][0]["boundaryY"] == 23
    assert data["order"] == [0, 1] and p.evaluate("job.revision===0")


def test_card_saved_pause_reload_directory_and_explicit_removal(local_page):
    import os

    from pixcull import studio_cards

    p, folder = local_page
    for i in range(4):
        Image.new("RGB", (90, 70), (8, 60, 3 * i)).save(folder / f"extra-{i}.jpg")
    for path in sorted(folder.glob("*.jpg")):
        os.utime(path, (1700000000, 1700000000))

    def enter():
        p.click("#openFolder")
        p.fill("#path", str(folder))

    def pause_and_save():
        p.evaluate("""() => {
          const original=api;
          api=async(op,args)=>{
            const result=await original(op,args);
            if(op==='cardPreflight' && args.operation==='scan' && !args.ticket) {
              window.checkId=result.ticket;
              await new Promise(resolve=>window.nextBatch=resolve);
            }
            return result;
          };
        }""")
        p.click("#cardRun")
        p.wait_for_function("() => !!window.nextBatch")
        p.click("#cardPause")
        p.evaluate("() => nextBatch()")
        p.wait_for_selector("#cardSave:enabled")
        p.locator("#cardSave").press("Enter")
        p.wait_for_selector("#cardStorage:has-text('已在本机保存 16 / 18')")
        assert p.is_disabled("#local .primary")
        assert "当前窗口" in p.inner_text("#cardNote")
        assert "24 小时" in p.inner_text("#cardStorage")
        studio_cards._checks.pop(p.evaluate("window.checkId"))
        p.reload()
        p.wait_for_selector("#openFolder")
        enter()
        p.click("#cardResume summary")

    enter()
    pause_and_save()
    p.once("dialog", lambda dialog: dialog.dismiss())
    p.click("#cardForget")
    assert p.is_enabled("#cardRestore")
    p.set_viewport_size({"width": 320, "height": 780})
    assert p.locator("#folder").evaluate("el=>el.scrollWidth<=el.clientWidth+1")
    p.click("#cardRestore")
    p.wait_for_selector("#cardNote:has-text('已重核并复用 16 份摘要')")
    assert not p.locator("#cardResume").evaluate("e=>e.open")
    assert p.is_enabled("#local .primary")
    p.click("#cardClear")
    p.click("#cardResume summary")
    p.click("#cardRestore")
    p.wait_for_selector("#cardNote:has-text('没有可恢复')")
    assert p.is_disabled("#local .primary") and p.is_enabled("#cardClear")
    p.click("#cardClear")
    p.set_viewport_size({"width": 1280, "height": 800})
    pause_and_save()
    p.once("dialog", lambda dialog: dialog.accept())
    p.click("#cardForget")
    p.wait_for_selector("#cardStorage:has-text('已移除')")
    assert p.is_enabled("#local .primary")
    assert not list((folder.parent / "studio").glob("*/state.json"))


def test_card_volume_code_recheck_and_conflict_require_fresh_choice(local_page, monkeypatch):
    import os

    from pixcull import studio_cards

    p, folder = local_page
    for path in folder.glob("*.jpg"):
        os.utime(path, (1700000000, 1700000000))
    st = folder.stat()
    directory = st.st_dev, st.st_ino
    medium = studio_cards._Medium(directory, "sd", "deadbeef" + "c" * 56)
    monkeypatch.setattr(studio_cards, "_medium", lambda root, owner: medium)
    legacy = studio.create("personal", folder)
    studio.command(
        {"action": "manual", "id": legacy, "revision": 0, "indices": [0], "value": "keep"}
    )
    p.click("#openFolder")
    p.fill("#path", str(folder))
    p.click("#cardRun")
    p.wait_for_selector("#cardReport summary")
    assert p.inner_text("#cardOrigin code") == "DEADBEEF"
    assert "c" * 56 not in p.inner_text("#folder")
    p.set_viewport_size({"width": 320, "height": 700})
    assert p.locator("#folder").evaluate("e=>e.scrollWidth<=e.clientWidth+1")
    medium = studio_cards._Medium(directory, "sd", "deadbeef" + "a" * 56)
    p.click("#local .primary")
    p.wait_for_selector("#cardNote:has-text('存储卷')")
    assert p.is_disabled("#local .primary") and p.is_hidden("#cardOrigin")
    assert p.is_hidden("#cardReport summary") and p.is_visible("#cardClear")
    assert p.evaluate("document.activeElement.id === 'cardRun'")
    p.locator("#cardRun").press("Enter")
    p.wait_for_selector("#cardReport summary")
    p.click("#local .primary")
    p.wait_for_selector("#cardNote:has-text('另建项目')")
    assert not p.is_checked("#fresh") and p.evaluate("document.activeElement.id==='fresh'")
    p.check("#fresh")
    p.click("#local .primary")
    p.wait_for_selector("#frame0")
    assert p.evaluate("job.revision===0 && !job.rows[0].manual")
    assert p.evaluate("job.id") != legacy
    assert studio.command({"action": "open", "id": legacy})["rows"][0]["manual"] == "keep"


def test_card_unconfirmed_volume_can_run_but_cannot_save_pause(local_page, monkeypatch):
    import os

    from pixcull import studio_cards

    p, folder = local_page
    for i in range(4):
        Image.new("RGB", (90, 65), (30, 45, i * 5)).save(folder / f"more-{i}.jpg")
    for path in folder.glob("*.jpg"):
        os.utime(path, (1700000000, 1700000000))
    st = folder.stat()
    medium = studio_cards._Medium((st.st_dev, st.st_ino), "unknown")
    monkeypatch.setattr(studio_cards, "_medium", lambda root, owner: medium)
    p.click("#openFolder")
    p.fill("#path", str(folder))
    p.evaluate("""() => {
        const orig=api;
        api=async(op,args)=>{
            const got=await orig(op,args);
            if(op==='cardPreflight' && !args.ticket) {
                await new Promise(resolve=>window.goNext=resolve);
            }
            return got;
        };
    }""")
    p.click("#cardRun")
    p.wait_for_function("() => !!window.goNext")
    p.click("#cardPause")
    p.evaluate("() => goNext()")
    p.wait_for_selector("#cardOrigin:has-text('身份未知')")
    assert not p.locator("#cardOrigin code").count() and p.is_disabled("#cardSave")
    p.click("#cardRun")
    p.wait_for_selector("#cardReport summary")
    assert p.is_enabled("#local .primary")
    assert not (studio._base() / ".card-pauses.sqlite3").exists()


def test_card_open_inflight_blocks_double_submit_and_stale_result(local_page):
    import os

    p, folder = local_page
    for path in folder.glob("*.jpg"):
        os.utime(path, (1700000000, 1700000000))
    p.click("#openFolder")
    p.fill("#path", str(folder))
    p.click("#cardRun")
    p.wait_for_selector("#cardReport summary")
    p.evaluate("""() => {
        const orig=api;
        window.cardRequests=0;
        api=async(op,args)=>{
            if(op==='create') window.cardRequests++;
            const got=await orig(op,args);
            if(op==='create') await new Promise(resolve=>window.finishOpening=resolve);
            return got;
        };
    }""")
    p.click("#local .primary")
    p.wait_for_function("() => !!window.finishOpening")
    assert p.is_disabled("#fresh") and p.is_disabled("#local .primary")
    assert p.is_disabled("#cardRun") and p.is_disabled("#cardClear")
    p.evaluate("() => document.querySelector('#local').requestSubmit()")
    assert p.evaluate("window.cardRequests") == 1
    p.fill("#path", str(folder / "next"))
    p.evaluate("() => finishOpening()")
    p.wait_for_function("()=>new Promise(resolve=>requestAnimationFrame(()=>resolve(true)))")
    assert p.is_visible("#folder") and p.is_enabled("#local .primary")
    assert p.is_hidden("#cardOrigin") and p.is_enabled("#fresh")
    assert p.input_value("#path") == str(folder / "next")


def _people_comparison(page, folder, count):
    _open_sequence(page, folder)
    for _ in range(count - 1):
        page.keyboard.press("Shift+ArrowRight")
    page.evaluate("""() => job.rows.forEach((row, i) => {
        const face = {meaningful:true, frontal:true, eyes:'clear', blur:'clear'};
        row.persons = [
            {...face, box:i===3 ? [.62,.1,.81,.3] : [.1,.1,.29,.3],
             eyes:i===0 ? 'risk' : i===4 ? 'unknown' : 'clear', frontal:i!==5},
            {...face, box:[.3,.3,.5,.5], blur:'risk'}
        ];
    })""")
    page.click("#peopleOpen")
    page.click("#peopleStart")
    for i in reversed(range(count)):
        page.wait_for_function("() => document.querySelector('#peoplePhoto img')?.naturalWidth")
        page.locator("#peopleDetected button").first.click()
        if i:
            page.click("#peoplePrev")
    page.click("#peopleRef")
    page.click("#peopleLead")
    page.click("#peopleCompare summary")
    page.wait_for_selector("#peopleMatrix button")


def test_people_alternatives_use_only_linked_matching_observations(local_page):
    p, folder = local_page
    _people_comparison(p, folder, 6)
    assert "参考帧有眼部风险" in p.inner_text("#peopleOptions")
    assert p.locator("#peopleOptions button").all_text_contents() == [
        "参考 #1",
        "优先核对 #2",
        "次选 #3",
    ]
    assert "位置偏移" in p.inner_text("#peopleMatrix")
    assert "眼部未测" in p.inner_text("#peopleMatrix")
    assert p.locator("#peopleMatrix button:has-text('风险减少')").count() == 2
    p.click("#peopleLater")
    assert "侧脸" in p.inner_text("#peopleMatrix")
    assert p.locator("#peopleMatrix thead th").all_text_contents() == ["人物", "#1 · 当前", "#6"]
    p.click("#peopleEarlier")
    p.click("#peopleOptions button:has-text('优先核对')")
    assert p.evaluate("document.activeElement.id") == "peoplePhoto"
    assert "2 / 6" in p.inner_text("#peopleFrame")
    p.select_option("#peopleIntent", label="闭目表演")
    assert "优先核对 #3" in p.inner_text("#peopleOptions")
    assert "次选" not in p.inner_text("#peopleOptions")
    p.click("#peopleUndo")
    assert "优先核对 #2" in p.inner_text("#peopleOptions")
    p.click("#peopleOptions button:has-text('参考')")
    p.select_option("#peopleIntent", label="佩镜")
    assert "缺少可比" in p.inner_text("#peopleOptions")
    assert "风险减少" not in p.inner_text("#peopleMatrix")
    p.click("#peopleUndo")
    p.click("#peopleRemove")
    assert "先为此人设置" in p.inner_text("#peopleOptions")
    assert p.evaluate("job.revision === 0 && chosen.size === 6 && active === 5")


def test_people_lead_follows_merge_undo_and_matrix_navigation_is_temporary(local_page):
    p, folder = local_page
    _people_comparison(p, folder, 3)
    p.click("#peopleAdd")
    p.locator("#peopleDetected button").nth(1).click()
    p.select_option("#peopleIntent", label="浅景深陪体")
    assert "人物 1 · 主角" in p.inner_text("#peopleOptions")
    assert "优先核对 #2" in p.inner_text("#peopleOptions")
    assert "浅景深陪体" in p.inner_text("#peopleMatrix")
    p.set_viewport_size({"width": 320, "height": 760})
    assert p.evaluate("peopleSheet.scrollWidth<=peopleSheet.clientWidth+1")
    p.wait_for_function("() => peopleRange.textContent === '1 / 3'")
    assert p.evaluate("peopleMatrix.scrollWidth <= peopleMatrix.parentElement.clientWidth + 1")
    p.click("#peopleLater")
    assert p.inner_text("#peopleRange") == "2 / 3"
    p.locator("#peopleMatrix tbody tr").nth(1).locator("button").press("Enter")
    assert p.input_value("#peopleFocus") == "2"
    assert p.inner_text("#peopleEvidence") == "未关联"
    p.click("#peopleLead")
    assert "人物 2 为主角" in p.inner_text("#peopleCompareLabel")
    assert "先为此人设置" in p.inner_text("#peopleOptions")
    p.click("#peopleUndo")
    assert "人物 1 为主角" in p.inner_text("#peopleCompareLabel")
    p.select_option("#peopleFocus", value="1")
    p.click("#peopleSplit")
    assert "人物 1 为主角" in p.inner_text("#peopleCompareLabel")
    p.click("#peopleLead")
    p.select_option("#peopleTarget", value="1")
    p.click("#peopleMerge")
    assert "人物 1 为主角" in p.inner_text("#peopleCompareLabel")
    assert "优先核对 #2" in p.inner_text("#peopleOptions")
    p.click("#peopleUndo")
    assert "人物 3 为主角" in p.inner_text("#peopleCompareLabel")
    p.click("#peopleLead")
    assert "主角" not in p.inner_text("#peopleCompareLabel")
    p.click("#peopleSheet [data-close]")
    p.wait_for_function("() => !peopleMatrix.childElementCount && !peopleOptions.childElementCount")
    assert not p.text_content("#peopleCompareLabel")
    assert p.evaluate("job.revision === 0 && chosen.size === 3")


def test_people_spatial_suggestion_is_opt_in_confirmed_and_discardable(local_page):
    p, folder = local_page
    _open_sequence(p, folder)
    p.keyboard.press("Shift+ArrowRight")
    p.evaluate("""() => job.rows.forEach(row => row.persons = [
        {meaningful:true, box:[.1,.2,.3,.43],frontal:true, eyes:'clear',blur:'clear'},
        {meaningful:true, box:[.6,.2,.8,.43],frontal:true, eyes:'clear',blur:'clear'}
    ])""")
    p.click("#peopleOpen")
    p.click("#peopleStart")
    p.click("#peoplePrev")
    p.wait_for_function("() => peoplePhoto.querySelector('img')?.naturalWidth")
    assert p.is_hidden("#peopleAssist") and p.is_hidden("#peopleMatch")
    p.locator("#peopleDetected button").first.click()
    p.select_option("#peopleIntent", label="遮挡")
    assert p.is_hidden("#peopleAssist")
    p.select_option("#peopleIntent", label="常规合影")
    p.click("#peopleSuggest")
    p.wait_for_selector("#peoplePhoto.peopleProposed i")
    assert "尚未关联" in p.inner_text("#peopleProposal")
    assert "已关联 1 / 2" in p.inner_text("#peopleCoverage")
    p.wait_for_function("() => !peopleLink.disabled")
    samples = """() => [...peoplePair.querySelectorAll('canvas')].map(
        c => [...c.getContext('2d').getImageData(110,110,1,1).data])"""
    before, after = p.evaluate(samples)
    assert before != after and before[3] == after[3] == 255
    p.click("#peopleDismiss")
    assert p.evaluate(samples) == [[0] * 4, [0] * 4]
    assert p.is_hidden("#peopleMatch") and p.is_hidden("#peoplePhoto i")
    p.click("#peoplePrev")
    p.wait_for_function("() => peoplePhoto.querySelector('img')?.naturalWidth")
    p.click("#peopleSuggest")
    p.click("#peopleLink")
    assert "已关联 2 / 2" in p.inner_text("#peopleCoverage")
    assert p.is_hidden("#peopleMatch") and not p.locator(".peopleProposed").count()
    p.click("#peopleUndo")
    assert "已关联 1 / 2" in p.inner_text("#peopleCoverage")
    p.click("#peoplePrev")
    p.wait_for_function("() => peoplePhoto.querySelector('img')?.naturalWidth")
    p.evaluate("() => job.rows[1].persons[1].box = [.15,.2,.35,.43]")
    p.click("#peopleSuggest")
    assert "多个位置" in p.inner_text("#peopleProposal")
    assert p.is_hidden("#peopleLink") and p.is_hidden("#peoplePhoto i")
    p.wait_for_function("() => peoplePhoto.querySelector('img')?.naturalWidth")
    p.click("#peopleAdd")
    p.locator("#peopleDetected button").first.click()
    p.select_option("#peopleFocus", value="1")
    p.click("#peoplePrev")
    p.wait_for_function("() => peoplePhoto.querySelector('img')?.naturalWidth")
    p.evaluate("() => job.rows[1].persons.pop()")
    p.click("#peopleSuggest")
    assert "已分配" in p.inner_text("#peopleProposal")
    assert p.is_hidden("#peopleLink")
    p.once("dialog", lambda d: d.accept())
    p.click("#peopleClear")
    assert not p.text_content("#peopleProposal")
    assert p.evaluate("job.revision === 0 && chosen.size === 2 && !peopleLink.onclick")


def test_people_pending_match_never_commits_after_revision_change(local_page):
    p, folder = local_page
    _open_sequence(p, folder)
    p.keyboard.press("Shift+ArrowRight")
    p.evaluate("""() => job.rows.forEach(row => row.persons = [
        {meaningful:true, box:[.2,.2,.4,.4],frontal:true}
    ])""")
    p.click("#peopleOpen")
    p.click("#peopleStart")
    p.click("#peoplePrev")
    p.wait_for_function("() => peoplePhoto.querySelector('img')?.naturalWidth")
    p.click("#peopleDetected button")
    p.click("#peopleSuggest")
    p.wait_for_function("() => !peopleLink.disabled")
    p.evaluate("() => job.revision++")
    p.click("#peopleLink")
    assert p.is_hidden("#peopleBoard")
    assert not p.text_content("#peopleProposal") and not p.locator("#peoplePhoto img").count()


def test_people_contact_sheet_keyboard_keeps_each_crop_and_reports_gaps(local_page):
    p, folder = local_page
    _open_sequence(p, folder)
    p.keyboard.press("Shift+ArrowRight")
    p.evaluate("""() => job.rows[1].persons = [
        {box:[.1,.2,.24,.4],meaningful:true, eyes:'risk',blur:'risk',frontal:false},
        {box:[.6,.2,.74,.4],meaningful:true, eyes:'unknown',blur:'off'}
    ]""")
    p.click("#peopleOpen")
    p.click("#peopleStart")
    p.wait_for_function("() => peoplePhoto.querySelector('img')?.naturalWidth")
    assert "无可用检测框" in p.inner_text("#peopleStrip")
    assert "有待核对的框" in p.inner_text("#peopleStrip")
    p.locator("#peopleDetected button").first.click()
    p.select_option("#peopleIntent", label="背影")
    p.locator("#peopleZoom").press("ArrowRight")
    p.click("#peopleAdd")
    p.locator("#peopleDetected button").last.click()
    p.select_option("#peopleIntent", label="刻意运动")
    p.click("#peopleAdd")
    assert "检测框已分配" in p.inner_text("#peopleStrip")
    photo = p.locator("#peoplePhoto")
    photo.press("Shift+PageUp")
    assert p.input_value("#peopleFocus") == "2" and p.input_value("#peopleZoom") == "1"
    assert "刻意运动" in p.inner_text("#peopleEvidence")
    photo.press("Shift+PageUp")
    assert p.input_value("#peopleZoom") == "1.25" and "背影" in p.inner_text("#peopleEvidence")
    photo.press("PageUp")
    assert "1 / 2" in p.inner_text("#peopleFrame")
    assert p.inner_text("#peopleEvidence") == "未关联"
    photo.press("PageDown")
    assert "2 / 2" in p.inner_text("#peopleFrame")
    assert "背影" in p.inner_text("#peopleEvidence") and p.input_value("#peopleZoom") == "1.25"
    photo.press("Shift+PageDown")
    assert "刻意运动" in p.inner_text("#peopleEvidence")
    assert p.evaluate("job.revision===0 && chosen.size===2 && document.activeElement===peoplePhoto")


def test_people_missing_preview_discards_the_pair_and_retry_stays_unlinked(local_page):
    p, folder = local_page
    _open_sequence(p, folder)
    p.keyboard.press("Shift+ArrowRight")
    p.evaluate("""() => job.rows.forEach(row => row.persons = [
        {meaningful:true, box:[.2,.2,.4,.4],frontal:true}
    ])""")
    p.click("#peopleOpen")
    p.click("#peopleStart")
    p.click("#peoplePrev")
    p.wait_for_function("() => peoplePhoto.querySelector('img')?.naturalWidth")
    p.click("#peopleDetected button")
    p.route("**/studio/original/*/1", lambda route: route.abort(), times=1)
    p.click("#peopleSuggest")
    p.wait_for_selector("#peopleRetry")
    assert p.is_hidden("#peopleMatch") and p.is_disabled("#peopleLink")
    assert p.evaluate("!peopleLink.onclick && !peopleDetected.childElementCount")
    assert p.evaluate("peopleAnchor.getContext('2d').getImageData(110,110,1,1).data[3] === 0")
    p.click("#peopleRetry")
    p.wait_for_function("() => peoplePhoto.querySelector('img')?.naturalWidth")
    assert p.is_hidden("#peopleFailure") and p.is_hidden("#peopleMatch")
    assert "已关联 1 / 2" in p.inner_text("#peopleCoverage")
    p.click("#peopleDetected button")
    assert "已关联 2 / 2" in p.inner_text("#peopleCoverage")
    assert p.evaluate("job.revision === 0")


def test_people_manual_mode_never_reads_detections_or_silently_grants_access(local_page):
    p, folder = local_page
    _open_sequence(p, folder)
    p.keyboard.press("Shift+ArrowRight")
    p.click("#peopleOpen")
    p.evaluate("""() => {
        window.faceReads = 0;
        job.rows.forEach(row => Object.defineProperty(row, 'persons', {
            configurable:true, get() { window.faceReads++; return []; }
        }));
    }""")
    p.set_viewport_size({"width": 320, "height": 760})
    assert p.evaluate("peopleSheet.scrollWidth <= peopleSheet.clientWidth + 1")
    p.locator("#peopleManual").press("Enter")
    p.wait_for_function("() => peoplePhoto.querySelector('img')?.naturalWidth")
    assert p.is_hidden("#peopleRevoke") and p.is_hidden("#peopleAudit")
    p.locator("#peoplePhoto").press("Enter")
    p.click("#peopleRef")
    p.click("#peoplePrev")
    p.wait_for_function("() => peoplePhoto.querySelector('img')?.naturalWidth")
    p.locator("#peoplePhoto").press("Enter")
    p.click("#peopleCompare summary")
    p.wait_for_selector("#peopleMatrix button")
    assert "手动圈选模式" in p.inner_text("#peopleOptions")
    assert p.evaluate("faceReads === 0 && job.revision === 0")
    p.click("#peopleSheet [data-close]")
    p.wait_for_function("() => !peoplePhoto.childElementCount")
    p.set_viewport_size({"width": 1280, "height": 800})
    p.click("#peopleOpen")
    assert p.is_visible("#peopleManual") and p.is_visible("#peopleStart")
    assert not p.locator("#peopleStrip button").count()


def test_people_consent_withdrawal_erases_temporary_verdicts_and_history(local_page):
    p, folder = local_page
    _people_comparison(p, folder, 2)
    p.click("#peopleAudit > summary")
    p.select_option("#peopleTopic", value="wedding")
    p.select_option("#peopleEyes", value="ok")
    assert "婚礼" in p.inner_text("#peopleAuditReport")
    p.once("dialog", lambda d: d.dismiss())
    p.click("#peopleRevoke")
    assert p.input_value("#peopleEyes") == "ok" and p.is_enabled("#peopleUndo")
    p.once("dialog", lambda d: d.accept())
    p.click("#peopleRevoke")
    assert p.is_hidden("#peopleRevoke") and p.is_hidden("#peopleAudit")
    assert p.is_disabled("#peopleUndo")
    assert "0 / 2" in p.inner_text("#peopleCoverage")
    assert not p.locator("#peopleDetected button, #peopleStrip canvas, #peopleMatrix tr").count()
    assert p.input_value("#peopleEyes") == p.input_value("#peopleTopic") == ""
    assert not p.text_content("#peopleAuditReport")
    p.wait_for_function("() => peoplePhoto.querySelector('img')?.naturalWidth")
    p.locator("#peoplePhoto").press("Enter")
    p.click("#peopleUndo")
    assert p.is_disabled("#peopleUndo") and p.is_hidden("#peopleAudit")
    assert p.evaluate("job.revision === 0 && chosen.size === 2")


def _people_metric(page, scene, axis, metric):
    group = page.locator(".peopleTopicGroup").filter(has_text=scene)
    return group.locator(".peopleAxis").nth(axis).locator(".peopleMetric").nth(metric)


def test_people_audit_separates_scenes_and_excludes_unknown_or_skipped_votes(local_page):
    p, folder = local_page
    _people_comparison(p, folder, 3)
    p.click("#peopleAudit > summary")
    p.select_option("#peopleTopic", value="wedding")
    p.select_option("#peopleEyes", value="ok")
    p.select_option("#peopleBlur", value="bad")
    assert "100%" in _people_metric(p, "婚礼", 0, 0).inner_text()
    assert "100%" in _people_metric(p, "婚礼", 1, 1).inner_text()
    p.locator("#peoplePhoto").press("PageDown")
    p.wait_for_function("() => !peopleEyes.disabled")
    p.select_option("#peopleTopic", value="wedding")
    p.select_option("#peopleEyes", value="ok")
    p.select_option("#peopleBlur", value="skip")
    assert "50%" in _people_metric(p, "婚礼", 0, 0).inner_text()
    assert "1 / 2" in _people_metric(p, "婚礼", 0, 0).inner_text()
    assert "0 / 0" in _people_metric(p, "婚礼", 1, 0).inner_text()
    assert "—" in _people_metric(p, "婚礼", 1, 0).inner_text()
    p.click("#peopleAuditNext")
    p.wait_for_function("() => !peopleEyes.disabled")
    assert "3 / 3" in p.inner_text("#peopleFrame")
    p.select_option("#peopleTopic", value="event")
    p.locator("#peoplePhoto").press("Enter")
    p.select_option("#peopleEyes", value="ok")
    p.select_option("#peopleBlur", value="bad")
    assert p.is_disabled("#peopleAuditNext")
    for axis in (0, 1):
        assert "100%" in _people_metric(p, "活动", axis, 2).inner_text()
        assert "—" in _people_metric(p, "活动", axis, axis).inner_text()
    _people_metric(p, "婚礼", 0, 0).click()
    assert "1 / 3" in p.inner_text("#peopleFrame")
    assert p.input_value("#peopleEyes") == "ok"
    assert p.input_value("#peopleBlur") == "bad"
    p.select_option("#peopleIntent", label="闭目表演")
    assert p.input_value("#peopleEyes") == p.input_value("#peopleBlur") == ""
    assert "0 / 1" in _people_metric(p, "婚礼", 0, 0).inner_text()
    p.click("#peopleUndo")
    assert "1 / 2" in _people_metric(p, "婚礼", 0, 0).inner_text()
    assert p.evaluate("job.revision === 0 && chosen.size === 3")


def test_people_audit_unlinked_frames_and_supporting_faces_never_count_as_lead(local_page):
    p, folder = local_page
    _people_comparison(p, folder, 2)
    p.click("#peopleAudit > summary")
    p.select_option("#peopleTopic", value="family")
    p.select_option("#peopleEyes", value="ok")
    p.select_option("#peopleBlur", value="ok")
    p.click("#peopleAdd")
    p.locator("#peopleDetected button").nth(1).click()
    p.select_option("#peopleIntent", label="浅景深陪体")
    assert "家庭 · 2 人次" in p.inner_text("#peopleAuditReport")
    assert "0 / 1" in _people_metric(p, "家庭", 1, 0).inner_text()
    p.select_option("#peopleBlur", value="ok")
    assert "1 / 2" in _people_metric(p, "家庭", 1, 0).inner_text()
    p.select_option("#peopleAuditScope", value="lead")
    assert "0 / 1" in _people_metric(p, "家庭", 1, 0).inner_text()
    assert "已关联 2 人次" in p.inner_text("#peopleAuditCount")
    assert "优先核对 #2" in p.inner_text("#peopleOptions")
    p.click("#peopleLead")
    assert "1 / 1" in _people_metric(p, "家庭", 1, 0).inner_text()
    p.click("#peopleLead")
    assert "请先指定" in p.inner_text("#peopleAuditCount")
    assert not p.text_content("#peopleAuditReport")
    p.click("#peopleUndo")
    p.locator("#peoplePhoto").press("ArrowRight")
    assert not p.input_value("#peopleBlur")
    assert "100%" in _people_metric(p, "家庭", 1, 2).inner_text()
    p.evaluate("() => job.revision++")
    p.select_option("#peopleEyes", value="bad")
    assert p.is_hidden("#peopleBoard") and not p.text_content("#peopleAuditReport")


def test_caption_stop_arriving_after_overlapping_final_always_wins(local_page):
    p, folder = local_page
    _open_sequence(p, folder)
    _audio_sandbox(p)
    p.click("#askPhoto")
    p.fill("#promptText", "手写草稿")
    p.evaluate("""() => {
        const wire = api;
        window.heardTurns = [];
        window.cancelledTurns = [];
        api=(op,args)=>{
            if(op==='voiceCancel') cancelledTurns.push(args.voiceTurn);
            if(op!=='hear') return wire(op,args);
            heardTurns.push(args.voiceTurn);
            if(args.partial) return new Promise(resolve=>{window.giveCaption=resolve});
            return Promise.resolve({text:'挑十二张'});
        };
    }""")
    for n, phrase in enumerate(["请停止收音", "マイクを止めてください", "mute the microphone"]):
        if n == 1:
            p.click("#audioOptions summary")
            p.select_option("#talkMode", "field")
        p.evaluate("()=>{inputTrack.enabled=true;window.giveCaption=null}")
        p.click("#voice")
        p.wait_for_selector("#listening:text('正在听')")
        # Observe the pending state and deliver the late stop in the same event loop.
        # Separate driver round trips can outlast the real 1.5 s watchdog under load.
        pending = p.evaluate("""async text=>{
            await feed(.4,32);
            void feed(0,8);
            for(let i=0;i<32&&!voiceSession?.releaseCheck;i++) await Promise.resolve();
            const snapshot=[heardTurns.length, $('promptText').value, $('execute').disabled,
                !!$('voiceWait').getClientRects().length, !!voiceSession?.releaseCheck];
            giveCaption({text});
            return snapshot;
        }""", phrase)
        assert pending == [2 * (n + 1), "手写草稿", True, True, True]
        p.wait_for_selector("#voiceNotice:has-text('停止收音指令')")
        assert p.evaluate("!voiceSession && !inputTrack.enabled && job.revision===0")
        assert p.evaluate("cancelledTurns.at(-1)===heardTurns.at(-1)")
        assert p.input_value("#promptText") == "手写草稿"
        assert p.is_disabled("#execute") and p.is_hidden("#voiceWait")
    assert p.evaluate("new Set(cancelledTurns).size===3")


def test_unresolved_caption_never_previews_and_allows_fresh_turn(local_page):
    p, folder = local_page
    _open_sequence(p, folder)
    _audio_sandbox(p)
    p.click("#askPhoto")
    p.fill("#promptText", "还在整理")
    p.evaluate("""() => {
        const wire=api;
        api=(op,args)=>op!=='hear'?wire(op,args):args.partial
          ?new Promise(resolve=>{window.finishLate=resolve})
          :Promise.resolve({text:'挑十二张'});
    }""")
    p.click("#voice")
    p.wait_for_selector("#listening:text('正在听')")
    p.evaluate("async()=>{await feed(.4,32);void feed(0,8)}")
    p.wait_for_selector("#voiceNotice:has-text('未能核对')", timeout=3800)
    assert p.is_disabled("#execute") and p.input_value("#promptText") == "还在整理"
    assert p.evaluate("!voiceSession && !inputTrack.enabled && job.revision===0")
    p.evaluate("()=>{inputTrack.enabled=true}")
    p.click("#voice")
    p.wait_for_selector("#listening:text('正在听')")
    p.evaluate("async()=>{await feed(.4,32);void feed(0,8)}")
    p.wait_for_selector("#voiceWait:visible")
    p.evaluate("()=>finishLate({text:'挑六张'})")
    p.wait_for_selector("#answer:has-text('12 张')")
    assert p.is_enabled("#execute") and p.evaluate("job.revision===0")


def test_people_range_search_requires_confirmation_and_rejects_ambiguous_matches(local_page):
    p, folder = local_page
    _open_sequence(p, folder)
    for _ in range(7):
        p.keyboard.press("Shift+ArrowRight")
    p.evaluate("""() => job.rows.forEach((row, i) => {
        const face = {box:[.15,.15,.35,.5], meaningful:true,frontal:true,eyes:'clear',blur:'clear'};
        row.persons = i===1 ? [face, {...face, box:[.2,.1,.4,.5]}] :
            i===2 ? [{...face, frontal:false}] : [face];
    })""")
    p.click("#peopleOpen")
    p.click("#peopleStart")
    p.wait_for_function("() => peoplePhoto.querySelector('img')?.naturalWidth")
    p.click("#peopleDetected button")
    p.set_viewport_size({"width": 320, "height": 780})
    assert p.is_hidden("#peopleSuggest")
    p.click("#peopleFind")
    p.wait_for_selector("#peopleMatchTiles button:has-text('查看并确认')")
    assert "5 张位置相近，1 张有多个框，1 张未找到可用框" in p.inner_text("#peopleMatchHint")
    assert p.locator("#peopleMatchTiles strong").all_text_contents() == ["#1", "#4", "#5", "#6"]
    assert p.evaluate("peopleSheet.scrollWidth<=peopleSheet.clientWidth+1")
    p.click("#peoplePageNext")
    assert p.inner_text("#peopleMatchTiles strong") == "#7"
    p.click("#peoplePageBack")
    p.locator("#peopleMatchTiles button").first.press("Enter")
    assert p.is_hidden("#peopleMatches") and not p.locator("#peopleMatchTiles canvas").count()
    assert "已关联 1 / 8" in p.inner_text("#peopleCoverage")
    assert "1 / 8" in p.inner_text("#peopleFrame")
    p.click("#peopleLink")
    assert "已关联 2 / 8" in p.inner_text("#peopleCoverage")
    p.click("#peopleUndo")
    assert "已关联 1 / 8" in p.inner_text("#peopleCoverage")
    p.locator("#peoplePhoto").press("PageDown")
    p.wait_for_function("() => peoplePhoto.querySelector('img')?.naturalWidth")
    p.locator("#peopleDetected button").first.click()
    p.click("#peopleFind")
    p.once("dialog", lambda d: d.accept())
    p.click("#peopleRevoke")
    assert not p.text_content("#peopleMatchHint") and not p.locator("#peopleMatchTiles *").count()
    assert p.is_hidden("#peopleMatches") and p.is_hidden("#peopleFind")
    assert p.evaluate("job.revision === 0 && chosen.size === 8")


def test_people_audit_rejected_candidate_is_removed_and_undo_restores_it(local_page):
    p, folder = local_page
    _people_comparison(p, folder, 3)
    p.click("#peopleOptions button:has-text('优先核对')")
    p.click("#peopleAudit > summary")
    p.wait_for_selector("#peopleAuditCrop")
    p.select_option("#peopleBlur", value="bad")
    assert "优先核对 #3" in p.inner_text("#peopleOptions")
    assert "人工发现问题" in p.inner_text("#peopleMatrix")
    p.click("#peopleUndo")
    assert "优先核对 #2" in p.inner_text("#peopleOptions")
    p.select_option("#peopleEyes", value="skip")
    assert "人工未判" in p.inner_text("#peopleMatrix")
    assert "次选" not in p.inner_text("#peopleOptions")
    p.click("#peopleSheet [data-close]")
    p.wait_for_function("() => !peoplePhoto.childElementCount")
    assert p.evaluate("peopleAuditCrop.getContext('2d').getImageData(90,90,1,1).data[3] === 0")
    assert p.evaluate("job.revision === 0")


@pytest.mark.parametrize("response", ["timeout", "interrupted", "cancelled", "escape"])
def test_concurrent_caption_failure_or_escape_keeps_the_original_input(local_page, response):
    p, folder = local_page
    _open_sequence(p, folder)
    _audio_sandbox(p)
    p.click("#askPhoto")
    p.fill("#promptText", "不要替换草稿")
    p.evaluate("""() => {
        const wire=api;
        api=(op,args)=>op!=='hear'?wire(op,args):new Promise((resolve,reject)=>{
            if(args.partial) {
                window.lateCaption=resolve;
                window.failCaption=()=>reject(new Error('not available'));
            } else window.lateFinal=resolve;
        });
    }""")
    p.click("#voice")
    p.wait_for_selector("#listening:text('正在听')")
    p.evaluate("async()=>{await feed(.4,32);void feed(0,8)}")
    p.wait_for_function("() => window.lateFinal && window.lateCaption")
    if response == "timeout":
        p.evaluate("()=>lateFinal({text:'',cancelled:true,captionTimeout:true})")
    elif response == "interrupted":
        p.evaluate("()=>failCaption()")
        p.evaluate("()=>lateFinal({text:'挑十二张'})")
    else:
        p.evaluate("()=>lateFinal({text:'挑十二张'})")
        p.wait_for_selector("#voiceWaitLabel:has-text('核对停止指令')")
        if response == "escape":
            p.keyboard.press("Escape")
        else:
            p.evaluate("()=>lateCaption({text:'',cancelled:true})")
    p.wait_for_function("()=>!voiceSession")
    p.evaluate("()=>lateCaption({text:'导出两套尺寸'})")
    assert p.is_disabled("#execute") and p.is_hidden("#voiceWait")
    assert p.input_value("#promptText") == "不要替换草稿"
    assert p.evaluate("!inputTrack.enabled && !playback && job.revision===0")


def test_people_light_references_are_per_person_and_independent_of_comparison(local_page):
    p, folder = local_page
    _people_comparison(p, folder, 4)
    p.click("#peopleTone summary")

    def measure(source):
        p.wait_for_function("() => peoplePhoto.querySelector('img')?.naturalWidth")
        p.select_option("#peopleLight", label=source)
        p.click("#peopleMeasure")
        assert p.is_enabled("#peopleTonePin")

    measure("日光")
    p.click("#peopleTonePin")
    p.click("#peopleNext")
    measure("混光")
    assert "已跳过比较" in p.inner_text("#peopleToneResult")
    p.click("#peopleTonePin")
    assert p.locator("#peopleTonePins button").all_text_contents() == ["日光 · #1", "混光 · #2"]
    p.click("#peopleNext")
    measure("混光")
    assert "参考 #2" in p.inner_text("#peopleToneResult")
    assert "亮度差" in p.inner_text("#peopleToneResult")
    assert "参考 #1" in p.inner_text("#peopleOptions")
    p.check("#peopleEdge")
    p.click("#peopleAccept")
    p.wait_for_selector("#peopleCheck:has-text('已复核')")
    p.click("#peopleTonePin")
    assert "已复核" not in p.inner_text("#peopleCheck")
    assert "混光 · #3" in p.inner_text("#peopleTonePins")
    p.click("#peopleUndo")
    assert "已复核" in p.inner_text("#peopleCheck")
    p.click("#peopleNext")
    measure("黑白")
    assert p.is_disabled("#peopleEdge")
    assert "已跳过比较" in p.inner_text("#peopleToneResult")
    p.locator("#peopleTonePins button").last.click()
    assert "2 / 4" in p.inner_text("#peopleFrame")
    p.select_option("#peopleLight", label="闪光")
    assert "混光" not in p.inner_text("#peopleTonePins")
    assert p.is_disabled("#peopleTonePin")
    p.click("#peopleUndo")
    assert "混光 · #2" in p.inner_text("#peopleTonePins")
    p.click("#peopleAdd")
    assert not p.text_content("#peopleTonePins")
    p.click("#peopleSheet [data-close]")
    p.wait_for_function("() => !peoplePhoto.childElementCount")
    assert not p.text_content("#peopleToneBasis")
    assert p.evaluate("job.revision === 0")


def test_people_merge_rejects_conflicting_light_references_and_can_recover(local_page):
    p, folder = local_page
    _open_sequence(p, folder)
    p.keyboard.press("Shift+ArrowRight")
    p.click("#peopleOpen")
    p.click("#peopleManual")
    p.click("#peopleTone summary")
    for index in range(2):
        if index:
            p.click("#peopleAdd")
            p.click("#peoplePrev")
        p.wait_for_function("() => peoplePhoto.querySelector('img')?.naturalWidth")
        p.locator("#peoplePhoto").press("Enter")
        p.select_option("#peopleLight", label="彩灯")
        p.click("#peopleMeasure")
        p.click("#peopleTonePin")
    p.click("#peopleMerge")
    assert "两组都有彩灯参考" in p.inner_text("#peopleStatus")
    assert "共有 2 人" in p.inner_text("#peopleCoverage")
    p.click("#peopleTonePin")
    p.click("#peopleMerge")
    assert "共有 1 人" in p.inner_text("#peopleCoverage")
    assert "参考 #2" in p.inner_text("#peopleToneResult")
    p.click("#peopleUndo")
    assert "共有 2 人" in p.inner_text("#peopleCoverage")
    assert p.evaluate("job.revision === 0")


def test_long_personal_stop_with_masked_quiet_intervals_rejects_unrelated_audio(local_page):
    p, _ = local_page
    # Interference is present across all blocks. Only the loud half of the
    # reference survives, in order. No OS audio, real identities or ASR.
    result = p.evaluate("""() => {
        const run = (stopSignal) => {
            const rates = [240,570,1330,412,2850,750,498,1820,334,1580,415,1220,350,1910];
            const signal = (mode) => Int16Array.from({length:19*1024}, (_, i) => {
                const n = Math.floor(i/1024), t = 2*Math.PI*i/16000;
                if (n >= rates.length) return 0;
                const f = rates[n];
                const amplitude = n % 2 === 1 ? 0.014 : 0.31;
                const target = amplitude*(Math.sin(f*t)+0.38*Math.sin(2*f*t));
                const noise = 0.18*(Math.sin((970+27*n)*t)+Math.sin((3900-89*n)*t));
                return 31000 * (mode==='target' ? target : mode==='noise' ? noise : (n%2===1 ? 0 : target)+noise);
            });
            const example = () => stopSignal.example(signal('target'));
            const pair = stopSignal.pair(example(), example());
            const check = (input) => {
                const spot = stopSignal.detector(pair);
                for(let pos=0;pos<input.length;pos+=1024)
                    if (spot(input.slice(pos,pos+1024))) return true;
                return false;
            };
            return [pair[0].frames.length,check(signal('target')),check(signal('noise')),check(signal('mixed')),check(signal('mixed').reverse())];
        };
        return run(stopSignal);
    }""")
    frames, clean, background, masked, reversed_audio = result
    assert frames >= 55 and clean and masked
    assert not background and not reversed_audio


def test_people_reference_disconnected_cannot_approve_cached_evidence(local_page):
    p, folder = local_page
    _people_comparison(p, folder, 2)
    p.click("#peopleTone summary")
    p.select_option("#peopleLight", label="日光")
    p.click("#peopleMeasure")
    p.click("#peopleTonePin")
    p.click("#peopleNext")
    p.wait_for_function("() => peoplePhoto.querySelector('img')?.naturalWidth")
    p.route("**/studio/original/*/0", lambda route: route.abort(), times=1)
    p.click("#peoplePrev")
    p.wait_for_selector("#peopleRetry")
    for control in (
        "peopleEdge",
        "peopleReason",
        "peopleAccept",
        "peopleWaive",
        "peopleTonePin",
        "peopleMeasure",
    ):
        assert p.is_disabled("#" + control)
    assert "预览不可用" in p.inner_text("#peopleCheck")
    assert not p.locator("#peopleToneResult i").count()
    p.click("#peopleRetry")
    p.wait_for_function("() => !peopleEdge.disabled")
    assert p.is_enabled("#peopleReason")
    assert p.is_disabled("#peopleAccept")
    assert "此框已用作参考" in p.inner_text("#peopleToneResult")
    assert p.evaluate("job.revision === 0")


def test_people_sample_depth_and_colour_cast_are_never_inferred_from_other_faces(local_page):
    p, folder = local_page
    # Two synthetic patches under two simulated lighting conditions.
    for i, path in enumerate(sorted(folder.iterdir())[:2]):
        image = Image.new("RGB", (160, 120), (50 + 10 * i, 48, 45))
        image.paste((210 + 10 * i, 185, 175), (80, 0, 160, 120))
        image.save(path, quality=100)
    _open_sequence(p, folder)
    p.keyboard.press("Shift+ArrowRight")
    p.evaluate("""() => job.rows.forEach(row => row.persons = [
      {box:[.08,.1,.38,.8], meaningful:true}, {box:[.62,.1,.92,.8], meaningful:true}
    ])""")
    p.click("#peopleOpen")
    p.click("#peopleStart")
    p.click("#peopleTone summary")
    for step in range(2):
        p.wait_for_function("() => peoplePhoto.querySelector('img')?.naturalWidth")
        if not step:
            p.click("#peopleAdd")
        for n in [1, 2]:
            p.select_option("#peopleFocus", value=str(n))
            p.locator("#peopleDetected button").nth(n - 1).click()
            p.select_option("#peopleLight", label="混光")
            p.click("#peopleMeasure")
            if not step:
                p.click("#peopleTonePin")
            else:
                lines = p.locator("#peopleToneResult div small").all_inner_texts()
                assert len(lines) == 2 and "原图亮度差 -" in p.inner_text("#peopleToneResult")
                assert all((float(line.split()[1]) < 100) == (n == 1) for line in lines)
        if not step:
            p.click("#peoplePrev")
    assert p.evaluate("job.revision===0 && chosen.size===2")


def test_field_time_pagination_moves_focus_and_wraps_long_camera_filenames(local_page):
    p, folder = local_page
    for n in range(50):
        Image.new("RGB", (12, 10), (n, 90, 100)).save(folder / f"{'long_camera_' * 8}{n:03}.jpg")
    _open_sequence(p, folder)
    p.click("#fieldOpen")
    p.set_viewport_size({"width": 320, "height": 748})
    p.click("#fieldScan")
    p.wait_for_selector("#fieldSave:enabled")
    p.click("#fieldClock > summary")
    rows = p.locator("#fieldTimes .fieldTimeRow")
    assert rows.count() == 60
    more = p.locator("#fieldTimes button")
    assert "还有 4 张" in more.inner_text()
    more.press("Enter")
    assert rows.count() == 64 and not more.count()
    assert rows.nth(60).evaluate("e=>document.activeElement===e")
    assert p.evaluate("""() => [fieldTimes, fieldClock, ...fieldTimes.querySelectorAll('.fieldTimeRow')]
        .every(el=>el.scrollWidth<=el.clientWidth+1)""")
    assert p.evaluate("job.revision===0")


def test_layer_compare_keeps_draft_synchronized_and_recovers_from_failure(local_page):
    p, folder = local_page
    Image.new("RGB", (520, 320), (90, 70, 50)).save(folder / "00.jpg")
    _open_sequence(p, folder)
    p.click("#detailView")
    p.click("#brush summary")
    assert p.is_disabled("#layerOpen")
    for tool in ("dodge", "protect"):
        p.select_option("#maskTool", tool)
        p.locator("#big").evaluate("e=>e.decode()")
        box = p.locator("#big").bounding_box()
        x, y, w, h = (box[k] for k in ["x", "y", "width", "height"])
        p.mouse.move(x + w * 0.25, y + h * 0.25)
        p.mouse.down()
        p.mouse.move(x + w * 0.7, y + h * 0.7, steps=3)
        p.mouse.up()
    draft = p.evaluate("JSON.stringify(recipe)")

    def fail(route):
        route.fulfill(status=409, json={"error": "取样失败，请重试"})

    p.route("**/studio/api", fail)
    p.click("#layerOpen")
    p.wait_for_selector("#layerRetry")
    assert "取样失败" in p.inner_text("#layerNote") and not p.is_visible("#layerFigures")
    p.unroute("**/studio/api", fail)
    p.click("#layerRetry")
    p.wait_for_selector("#layerPatch")
    p.wait_for_function("() => layerPatch.naturalWidth===192 && layerPatch.clientWidth===192")
    sources = "() => [layerOverview.src,layerPatch.src]"
    before = p.evaluate(sources)
    p.click("#layerBefore")
    assert all(a != b for a, b in zip(before, p.evaluate(sources), strict=True))
    assert "已关闭光影" in p.inner_text("#layerNote")
    p.click("#layerAfter")
    assert p.evaluate(sources) == before
    p.locator("#layerNav").press("Shift+ArrowLeft")
    p.wait_for_function(
        "() => layerPoint.value==='custom' && layerNote.textContent.includes('当前效果')"
    )
    p.select_option("#layerGroup", value="protect")
    p.wait_for_selector("#layerNote:text('此处无变化')")
    p.keyboard.press("Escape")
    p.wait_for_selector("#layerSheet", state="hidden")
    p.wait_for_function("() => !layerPatch.hasAttribute('src')")
    assert p.evaluate("JSON.stringify(recipe)") == draft and p.evaluate("job.revision===0")
    for check in p.locator("#maskLayers input[type=checkbox]").all():
        check.uncheck()
    assert p.is_disabled("#layerOpen")


def test_output_tone_comparison_and_waiver_recheck_the_render(local_page):
    from pathlib import Path

    p, folder = local_page
    _open_sequence(p, folder)
    p.keyboard.press("Shift+ArrowRight")
    output = p.evaluate("""async () => {
        const result=await api('export',{indices:[0,1],kind:'PNG',side:128,secondSide:80});
        job.recentExport=result.recentExport;
        return result;
    }""")
    p.click("#peopleOpen")
    p.click("#peopleManual")
    p.wait_for_function("() => document.querySelector('#peoplePhoto img')?.naturalWidth")
    p.click("#peoplePrev")
    p.click("#peopleTone summary")
    for i in [0, 1]:
        if i:
            p.locator("#peoplePhoto").press("PageDown")
            p.wait_for_function("() => document.querySelector('#peoplePhoto img')?.naturalWidth")
        p.locator("#peoplePhoto").press("Enter")
        if not i:
            p.click("#peopleRef")
        p.select_option("#peopleLight", label="日光")
        p.click("#peopleMeasure")
        p.click("#peopleOutputCheck")
        p.wait_for_selector("#peopleToneResult:has-text('成品 · 90')")
    p.wait_for_selector("#peopleToneResult:has-text('成品与同光源参考亮度差')")
    p.select_option("#peopleOutputSize", value="1")
    p.click("#peopleOutputCheck")
    p.wait_for_selector("#peopleToneResult:has-text('成品 · 80')")
    assert p.is_disabled("#peopleEdge")
    p.select_option("#peopleOutputSize", value="0")
    p.click("#peopleOutputCheck")
    p.wait_for_selector("#peopleToneResult:has-text('成品与同光源参考亮度差')")
    p.check("#peopleEdge")
    p.click("#peopleAccept")
    p.wait_for_selector("#peopleCheck:text('已复核')")
    ref = Path(output["directory"]) / output["mapping"]["00.jpg"]
    ref.write_bytes(b"replaced")
    p.fill("#peopleReason", "逆光")
    p.click("#peopleWaive")
    p.wait_for_selector("#peopleToneResult:has-text('成品已变更')")
    assert "已复核" not in p.inner_text("#peopleCheck")
    assert "已豁免" not in p.inner_text("#peopleCheck")
    assert p.evaluate("job.revision===0")


def test_night_inspection_preview_before_save_and_dark_frame_undo(local_page):
    p, folder = local_page
    _open_sequence(p, folder)
    p.keyboard.press("Shift+ArrowRight")
    p.click("#nightOpen")
    p.wait_for_selector("#nightBody")
    assert p.is_disabled("#nightSave")
    p.select_option("#nightSelect", "0")
    p.select_option("#nightRole", "dark")
    p.select_option("#nightTracker", "on")
    p.fill("#nightTemp", "-5")
    p.click("#nightNext")
    p.select_option("#nightRole", "light")
    p.select_option("#nightTracker", "off")
    p.select_option("#nightMode", "trail")
    p.click("#nightRun")
    p.wait_for_selector("#nightMatch:has-text('参数不全')")
    p.click("#nightReasons summary")
    assert "缺少机身" in p.inner_text("#nightReasonsList")
    p.press("#nightReasonsList button", "Enter")
    assert p.input_value("#nightSelect") == "0"
    assert p.evaluate("document.activeElement.id") == "nightSelect"
    p.click("#nightNext")
    assert p.evaluate("job.revision===0")
    p.click("#nightDetail summary")
    p.select_option("#nightTarget", "1")
    p.locator("#nightFrame").press("Shift+ArrowRight")
    p.click("#nightInspect")
    p.wait_for_selector("#nightPatches section:nth-child(2)")
    assert p.locator("#nightPatches figure").count() == 12
    assert "无法可靠对齐" in p.inner_text("#nightPatches")
    assert "跟踪器状态已切换" in p.inner_text("#nightPatches")
    for width in [390, 320]:
        p.set_viewport_size({"width": width, "height": 820})
        assert p.locator("#nightSheet").evaluate("e=>e.scrollWidth<=e.clientWidth+1")
    p.evaluate("""() => {
      const submit = mutate;
      mutate = (...args) => new Promise((accept, reject) => {
        window.continueNight = () => {
          mutate = submit;
          return submit(...args).then(accept, reject);
        };
      });
    }""")
    p.click("#nightSave")
    assert p.is_disabled("#nightMode") and p.is_disabled("#nightInterval")
    p.evaluate("() => continueNight()")
    p.wait_for_function("() => job.revision===1 && !nightSheet.open && job.rows[0].darkFrame")
    p.keyboard.press("Control+z")
    p.wait_for_function("() => job.revision===2 && !job.rows[0].darkFrame")
    if not p.is_visible("#nightOpen"):
        p.click("#panelToggle")
    p.click("#nightOpen")
    p.wait_for_selector("#nightBody")
    assert p.is_enabled("#nightMode") and p.is_enabled("#nightInterval")
    p.select_option("#nightRole", "dark")
    p.click("#nightDiscard")
    p.wait_for_selector("#nightBody")
    assert p.input_value("#nightRole") == "unknown" and p.is_disabled("#nightSave")


def test_keyboard_mask_entry_moves_only_the_last_draft(local_page):
    p, folder = local_page
    _open_sequence(p, folder)
    p.click("#detailView")
    p.click("#brush summary")
    assert p.is_disabled("#maskCenter")
    p.select_option("#maskTool", "protect")
    p.click("#maskCenter")
    p.click("#maskCenter")
    p.locator("#maskCenter").press("Shift+ArrowRight")
    assert p.evaluate("recipe.masks.map(m=>m.x)") == [0.5, 0.55]
    p.click("#maskUndo")
    assert p.evaluate("job.revision===0 && recipe.masks.length===1 && recipe.masks[0].amount===100")


def test_location_details_are_one_frame_and_are_erased_on_hide(local_page):
    p, folder = local_page
    tags = Image.Exif()
    tags[270] = "Demo Park"
    tags[34853] = {1: "N", 2: (31.0, 0.0, 0.0), 3: "W", 4: (60.0, 0.0, 0.0)}
    Image.new("RGB", (90, 70)).save(folder / "00.jpg", exif=tags)
    _open_sequence(p, folder)
    p.click("#detailView")
    p.click("#exportEdit")
    p.click("#locationSheet summary")
    p.click("#locationCheck")
    p.wait_for_selector("#locationRows button")
    assert "Demo Park" not in p.inner_text("#renderOut")
    p.click("#locationRows button")
    p.wait_for_selector("#locationValues:has-text('Demo Park')")
    assert "经度 -60" in p.inner_text("#locationValues")
    p.click("#locationSheet summary")
    p.wait_for_function("()=>locationValues.childElementCount===0 && locationDetail.hidden")
    p.click("#locationSheet summary")
    p.click("#locationRows button")
    p.wait_for_selector("#locationValues:has-text('Demo Park')")
    p.click("#locationStrip")
    assert p.is_hidden("#locationDetail") and not p.inner_text("#locationValues")
    assert not p.is_checked("#keepGPS")


def test_trip_album_crosses_midnight_keeps_exposures_and_omits_gps(local_page):
    from PIL.TiffImagePlugin import IFDRational

    p, folder = local_page
    for i, ev in enumerate([-2, 0, 2, 0]):
        ex = Image.Exif()
        ex[36867] = [
            "2026:02:20 23:59:58",
            "2026:02:20 23:59:59",
            "2026:02:21 00:00:00",
            "2026:02:21 01:00:00",
        ][i]
        ex[37380] = IFDRational(ev, 1)
        ex[37386] = IFDRational(24, 1)
        ex[42033] = "test-sensor"
        if i < 3:
            ex[34853] = {1: "N", 2: (22.0, 12.0, 1.0), 3: "E", 4: (33.0, 44.0, 55.0)}
        Image.new("RGB", (150, 100), (30, 60, i)).save(folder / f"{i:02}.jpg", exif=ex)
    _open_sequence(p, folder)
    for _ in range(3):
        p.keyboard.press("Shift+ArrowRight")
    p.click("#sceneOpen")
    p.select_option("#sceneMode", "exposure")
    p.click("#sceneRun")
    p.wait_for_selector("#sceneGroups .evMissing")
    p.click("#sceneRoute summary")
    p.click("#routeStart")
    p.wait_for_selector("#routeState:has-text('2 张封面')")
    assert p.locator("#routeRows img").count() == 2
    assert p.locator("#routeRows input[type=date]").all_inner_texts() == ["", ""]
    assert p.locator("#routeRows input[type=date]").first.input_value() == "2026-02-20"
    assert p.locator("#routeRows input[type=date]").last.input_value() == "2026-02-20"
    p.set_viewport_size({"width": 320, "height": 800})
    assert p.locator("#sceneSheet").evaluate("e=>e.scrollWidth<=e.clientWidth+1")
    card = p.locator("#routeRows section").filter(has=p.locator("option[value='1']"))
    card.locator("select").last.select_option("2")
    card.locator("button[data-route]").click()
    assert card.locator("select").last.input_value() == "2"
    p.click("#routeUndo")
    assert card.locator("select").last.input_value() == "1"
    unknown = p.locator("#routeRows section").filter(has=p.locator("option[value='3']"))
    unknown.locator("input").first.fill("Wetlands")
    unknown.locator("select").first.select_option("日落至深夜")
    assert p.is_disabled("#routeSave")
    unknown.locator("button[data-route]").click()
    with p.expect_download() as output:
        p.click("#routeSave")
    text = output.value.path().read_text()
    assert "Wetlands" in text and "日落至深夜" in text and "地点 1" in text
    assert "test-sensor" not in text and ".jpg" not in text and "22.2" not in text
    groups = json.loads(text)["groups"]
    assert sorted(i for group in groups for i in group["members"]) == [0, 1, 2, 3]
    assert next(group["cover"] for group in groups if len(group["members"]) == 3) == 1
    (folder / "01.jpg").write_bytes(b"changed")
    p.click("#routeSave")
    p.wait_for_selector("#sceneStatus:has-text('已停止下载')")
    assert p.locator("#routeRows section").count() == 0


def test_aligned_regions_keep_independent_motion_and_static_comparison(local_page):
    import numpy as np

    p, folder = local_page
    first = np.random.default_rng(28).integers(50, 155, (360, 540, 3), dtype=np.uint8)
    Image.fromarray(first).save(folder / "00.jpg", quality=99)
    first[80:132, 120:175] = 240
    first[220:278, 300:359] = 5
    Image.fromarray(first).save(folder / "01.jpg", quality=99)
    _open_sequence(p, folder)
    p.keyboard.press("Shift+ArrowRight")
    p.click("#sceneOpen")
    p.select_option("#sceneMode", "exposure")
    p.select_option("#sceneReference", "0")
    p.click("#sceneRun")
    p.wait_for_selector("#sceneStats:has-text('图像文件预览')")
    p.click("#sceneNext")
    p.wait_for_selector("#regionType:enabled")
    assert p.locator("#regionIndex option").count() >= 3
    p.select_option("#regionType", "water")
    p.check("#regionSend")
    p.click("#motionDesk summary")
    assert "时差未知" in p.inner_text("#sceneTiming")
    with p.expect_download() as scope:
        p.click("#sceneDownload")
    saved = json.loads(scope.value.path().read_bytes())
    assert saved["motionScope"]["areas"][0]["kind"] == "water"
    p.uncheck("#regionSend")
    bad = json.loads(scope.value.path().read_bytes())
    bad["motionScope"]["areas"][0]["rect"] = [0, 0, 1, 1]
    p.set_input_files(
        "#motionRestore",
        {"name": "wrong.json", "mimeType": "application/json", "buffer": json.dumps(bad).encode()},
    )
    p.wait_for_selector("#motionDesk #motionRegionStatus:has-text('不符')")
    assert p.is_disabled("#motionImage")
    p.set_input_files("#motionRestore", scope.value.path())
    p.wait_for_selector("#motionDesk #motionRegionStatus:has-text('恢复')")
    p.set_input_files("#motionImage", folder / "03.jpg")
    p.wait_for_selector("#motionDesk #motionRegionStatus:has-text('比例不同')")
    p.set_input_files("#motionImage", folder / "01.jpg")
    p.wait_for_selector("#motionProof:visible")
    p.select_option("#regionIndex", "1")
    p.wait_for_selector("#regionType:enabled")
    p.select_option("#regionType", "leaves")
    p.click("#regionUndo")
    assert p.input_value("#regionType") == ""
    p.select_option("#regionType", "long")
    p.select_option("#regionIndex", label="静止对照")
    p.wait_for_selector("#regionType:enabled")
    assert p.evaluate("regionBase.width===240 && regionNow.width===240")
    assert p.is_disabled("#regionSend")
    p.set_viewport_size({"width": 320, "height": 800})
    assert p.locator("#sceneSheet").evaluate("e=>e.scrollWidth<=e.clientWidth+1")
    with p.expect_download() as doc:
        p.click("#sceneDownload")
    check = json.loads(doc.value.path().read_text())
    assert check["motionReturn"]["scope"] == saved["motionScope"]
    assert check["motionReturn"]["status"] == "manual-review"
    assert str(folder) not in str(check)
    notes = check["regionNotes"]
    assert [note["kind"] for note in notes] == ["water", "long"]
    assert notes[0]["rect"] != notes[1]["rect"]
    assert p.evaluate("job.revision===0")


def test_product_board_keeps_codes_requires_rescan_and_confirms_reuse(local_page):
    p, folder = local_page
    _open_sequence(p, folder)
    p.click("#openBrief")
    p.click("#shotImport summary")
    p.select_option("#shotKind", "product")
    csv = "SKU,色号,规格,角度,渠道\n0001,03,L,正面,详情页\n0001,03,L,背面,详情页\n0001,06,L,背面,详情页"
    p.set_input_files(
        "#shotFile", {"name": "brief.csv", "mimeType": "text/csv", "buffer": csv.encode("gb18030")}
    )
    p.wait_for_selector("#shotResult:has-text('读取失败')")
    p.select_option("#shotEncoding", "gb18030")
    p.wait_for_function("() => shotData.value.includes('0001')")
    p.click("#shotPreview")
    p.click("#shotUse")
    p.click("#productBoard > summary")
    assert p.locator("#productGrid button").count() == 3
    p.select_option("#productColor", "03")
    assert p.locator("#productGrid button").count() == 2
    p.click("#productSegment summary")
    p.fill("#productFirst", "2")
    p.fill("#productLast", "4")
    p.fill("#productCode", "1")
    p.click("#productPreview")
    p.wait_for_selector("#productStatus:has-text('不一致')")
    assert p.is_hidden("#productDecision")
    p.fill("#productCode", "0001")
    p.click("#productPreview")
    p.wait_for_selector("#productDecision")
    assert p.locator("#productRange figure").count() == 5
    assert p.locator("#productRange .outside").count() == 2
    assert p.is_disabled("#productBind")
    p.check("#productConfirm")
    p.fill("#productFirst", "1")
    assert p.is_hidden("#productDecision") and not p.is_checked("#productConfirm")
    p.click("#productPreview")
    p.check("#productConfirm")
    p.click("#productBind")
    p.wait_for_selector("#productStatus:has-text('已加入 4 张')")
    p.click("#productUndo")
    assert p.locator("#productGrid img").count() == 0
    p.fill("#productPhoto", "2")
    p.click("#productAdd")
    assert p.locator("#productGrid img").count() == 1
    p.locator("#productGrid button").nth(1).press("Enter")
    p.fill("#productPhoto", "2")
    p.once("dialog", lambda d: d.dismiss())
    p.click("#productAdd")
    assert p.locator("#productGrid img").count() == 1
    p.once("dialog", lambda d: d.dismiss())
    p.click("#briefPhotos [data-photo='1']")
    assert p.locator("#productGrid img").count() == 1
    p.once("dialog", lambda d: d.accept())
    p.click("#productAdd")
    assert p.locator("#productGrid img").count() == 2
    p.check("#productMissing")
    assert p.locator("#productGrid button").count() == 0
    p.select_option("#productColor", "06")
    assert p.locator("#productGrid button").count() == 1
    p.set_viewport_size({"width": 320, "height": 820})
    assert p.locator("#briefSheet").evaluate("e=>e.scrollWidth<=e.clientWidth+1")
    assert p.evaluate("job.revision===0")


def test_product_compare_keeps_measurement_separate_and_invalidates(local_page):
    from PIL import ImageCms, ImageDraw

    p, folder = local_page
    profile = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
    for i in range(2):
        photo = Image.new("RGB", (280, 200), "white")
        ImageDraw.Draw(photo).rectangle((40, 20, 240, 180), (110 + i * 5, 120, 130))
        photo.save(folder / f"{i:02}.jpg", icc_profile=profile)
    _open_sequence(p, folder)
    p.click("#openBrief")
    p.click("#shotImport summary")
    p.select_option("#shotKind", "product")
    p.click("#shotExample")
    p.fill("#shotData", p.input_value("#shotData").replace("侧面,详情页", "侧面,目录"))
    p.click("#shotPreview")
    p.click("#shotUse")
    p.wait_for_selector("#briefRows:has-text('暂缓')")
    p.click("#briefPhotos button[data-photo='0']")
    p.click("#briefRows button:nth-child(2)")
    p.click("#productBoard > summary")
    p.click("#productCompare summary")
    assert p.is_disabled("#skuRun")
    p.click("#briefPhotos button[data-photo='1']")
    p.click("#skuRun")
    p.wait_for_selector("#skuMeasure:has-text('仅供目测')")
    p.select_option("#skuLight", "day")
    assert p.locator("#skuViews img").count() == 0
    p.click("#skuRun")
    p.wait_for_selector(".skuHeat")
    assert p.locator(".skuHeat span").count() == 16
    p.select_option("#skuOpinion", "一致")
    assert p.is_disabled("#skuSave")
    p.click("#skuPin")
    assert p.is_enabled("#skuSave") and p.is_disabled("#skuRef") and p.is_disabled("#skuRadius")
    p.locator("#skuViews button").last.press("ArrowRight")
    assert p.is_disabled("#skuSave")
    p.wait_for_selector(".skuHeat")
    assert p.input_value("#skuOpinion") == ""
    p.click("#skuDetail")
    p.wait_for_selector("#skuMarkTools")
    assert p.locator("#skuPatches img").count() == 2
    p.select_option("#skuScale", "4")
    assert p.locator("#skuPatches img").first.evaluate("e=>e.clientWidth===4*e.naturalWidth")
    p.select_option("#skuWhich", "both")
    p.select_option("#skuReason", "保留 · 材质纹理")
    p.click("#skuMark")
    p.click("#skuMark")
    assert p.locator("#skuAnnotations li").count() == 2
    p.locator("#skuAnnotations button").last.click()
    assert p.locator("#skuAnnotations li").count() == 1
    p.click("#skuComposition summary")
    assert p.locator("#skuThresholds fieldset").count() == 2
    detail = p.locator("#skuThresholds fieldset").first
    detail.locator("[data-limit=min]").fill("80")
    detail.locator("[data-limit=max]").fill("70")
    p.select_option("#skuOpinion", "需要调整")
    assert p.is_disabled("#skuSave") and "最小占比" in p.inner_text("#skuValidation")
    detail.locator("[data-limit=max]").fill("95")
    detail.locator("[data-limit=space]").fill("15")
    detail.locator("[data-limit=tilt]").fill("0.01")
    assert p.input_value("#skuOpinion") == ""
    guide = p.locator("#skuViews .skuGuide").first
    assert "人工核对" in guide.inner_text()
    guide.locator("input").first.check()
    guide.locator("input").nth(1).check()
    guide.locator("input").last.press("ArrowRight")
    assert all(t in guide.inner_text() for t in ["主体偏小", "边距不足", "水平超限"])
    assert "边距不足" not in p.locator("#skuViews .skuGuide").last.inner_text()
    p.select_option("#skuOpinion", "需要调整")
    with p.expect_download() as receipt:
        p.click("#skuSave")
    raw = receipt.value.path().read_text()
    saved = json.loads(raw)
    assert saved["product"] == ["001", "03", "M"] and saved["visual"] == "需要调整"
    assert saved["deltaE76"]["mean"] and saved["settings"]["points"][1][0] == 0.51
    assert len(saved["annotations"]) == 1
    mark = saved["annotations"][0]
    assert mark["reason"] == "保留 · 材质纹理" and mark["source"] == [140, 100, 280, 200]
    a, b = saved["composition"]
    assert a["channel"] == "详情页" and a["level"]["degrees"] > 0 and len(a["margins"]) == 4
    assert b["channel"] == "目录" and not b["margins"] and b["limits"]["min"] is None
    assert all(x not in raw for x in ["00.jpg", "01.jpg", str(folder), '"image"', "data:image"])
    p.set_viewport_size({"width": 320, "height": 820})
    assert p.locator("#briefSheet").evaluate("e=>e.scrollWidth<=e.clientWidth+1")
    Image.new("RGB", (150, 170)).save(folder / "00.jpg")
    p.click("#skuSave")
    # The progress message also contains "原片". Wait for the failed recheck.
    p.wait_for_selector("#skuViews img", state="detached")
    p.wait_for_selector("#skuStatus:has-text('原片')")
    assert p.is_disabled("#skuSave") and p.locator("#skuViews img").count() == 0
    p.keyboard.press("Escape")
    p.wait_for_selector("#briefSheet", state="hidden")
    assert p.evaluate("job.revision===0")


def test_stop_receipt_retries_only_cancel_and_ignores_late_success(local_page):
    p, folder = local_page
    _open_sequence(p, folder)
    _audio_sandbox(p)
    p.click("#askPhoto")
    p.fill("#promptText", "保留草稿")
    p.evaluate("""() => {
        const wire = api;
        window.cancelAttempts = [];
        window.receivedAudio = 0;
        api = (op, args) => {
            if (op === 'hear') {
                receivedAudio++;
                window.speechKey = args.voiceTurn;
                return new Promise(resolve => {window.finishHearing = resolve;});
            }
            if (op !== 'voiceCancel') return wire(op, args);
            cancelAttempts.push(args);
            if (cancelAttempts.length === 1) return Promise.reject(Error('offline'));
            if (cancelAttempts.length === 3) return new Promise(resolve => {window.lateStop = resolve;});
            return wire(op, args);
        };
    }""")
    for attempt in range(2):
        p.evaluate("() => {inputTrack.enabled=true}")
        p.click("#voice")
        p.wait_for_selector("#listening:text('正在听')")
        p.evaluate("async()=>{await feed(.3,5);void feed(0,8)}")
        p.wait_for_selector("#voiceWait:visible")
        p.keyboard.press("Escape")
        assert p.evaluate("!voiceSession && !inputTrack.enabled")
        p.evaluate("() => finishHearing({text:'导出全部'})")
        assert p.is_disabled("#execute") and p.input_value("#promptText") == "保留草稿"
        if not attempt:
            p.wait_for_selector("#voiceRetryCancel")
            p.set_viewport_size({"width": 320, "height": 820})
            assert p.locator("#copilot").evaluate("e=>e.scrollWidth <= e.clientWidth+1")
            p.click("#voiceRetryCancel")
            p.wait_for_selector("#voiceReceiptLabel:has-text('已关闭')")
            assert p.evaluate("""receivedAudio === 1 && cancelAttempts.length === 2 &&
                cancelAttempts.every(a => Object.keys(a).length === 1 && a.voiceTurn === speechKey)""")
    p.wait_for_selector("#voiceReceiptLabel:has-text('正在确认')")
    p.evaluate("()=>{inputTrack.enabled=true}")
    p.click("#voice")
    p.wait_for_selector("#listening:text('正在听')")
    p.evaluate("()=>lateStop({cancelled:true,disposition:'interrupted'})")
    assert p.is_hidden("#voiceReceipt")
    assert p.evaluate("voiceSession && inputTrack.enabled && job.revision===0")
    p.keyboard.press("Escape")


def test_people_crop_projection_readback_and_recovery(local_page):
    p, folder = local_page
    Image.new("RGB", (450, 300), (110, 80, 55)).save(folder / "00.jpg")
    _open_sequence(p, folder)
    p.evaluate("""async () => {
        await mutate('edit',{indices:[0],value:{rotate:1,mirror:true,straighten:6,aspect:'1:1'}});
        const output=await api('export',{indices:[0],kind:'PNG',side:128,secondSide:96});
        job.recentExport=output.recentExport;
    }""")
    p.click("#frame0")
    p.click("#peopleOpen")
    p.click("#peopleManual")
    p.wait_for_function("() => document.querySelector('#peoplePhoto img')?.naturalWidth")
    stage = p.locator("#peoplePhoto")
    stage.press("Enter")
    p.click("#peopleRef")
    p.click("#peopleTone summary")
    p.select_option("#peopleLight", label="日光")
    p.click("#peopleMeasure")
    p.click("#peopleDevelop")
    p.wait_for_selector(".toneMap:has-text('调色后取样位置')")
    p.click("#peopleOutputCheck")
    p.wait_for_selector(".toneMap:has-text('成品取样位置')")
    assert "50.0%" in p.inner_text(".toneMap")
    assert p.locator(".toneMap b").evaluate("e=>e.style.clipPath.startsWith('polygon')")
    p.set_viewport_size({"width": 320, "height": 820})
    assert p.locator("#peopleSheet").evaluate("e=>e.scrollWidth<=e.clientWidth+1")
    for _ in range(13):
        stage.press("ArrowLeft")
    p.click("#peopleMeasure")
    p.select_option("#peopleOutputSize", value="1")
    p.click("#peopleOutputCheck")
    p.wait_for_selector(".toneAlert:has-text('画面外')")
    assert not p.locator(".toneMap").count()
    assert p.input_value("#peopleOutputSize") == "1"
    assert p.is_disabled("#peopleAccept") and p.is_disabled("#peopleWaive")
    for _ in range(13):
        stage.press("ArrowRight")
    p.click("#peopleMeasure")
    p.click("#peopleOutputCheck")
    p.wait_for_selector(".toneMap:has-text('成品取样位置')")
    assert not p.locator(".toneAlert").count()
    assert p.evaluate("job.revision===1")


def _open_order_desk(p, folder):
    _open_sequence(p, folder)
    p.click("#openBrief")
    assert p.is_hidden("#orderDesk")
    p.click("#shotImport summary")
    p.select_option("#shotKind", "product")
    p.click("#shotExample")
    p.click("#shotPreview")
    p.click("#shotUse")
    p.wait_for_selector("#briefRows:has-text('暂缓')")
    p.click("#briefPhotos button[data-photo='0']")
    p.click("#briefRows button:nth-child(2)")
    p.click("#briefPhotos button[data-photo='1']")
    p.fill("#briefLimit", "2")
    p.click("#briefPlan")
    p.wait_for_selector("#briefApply:enabled")
    p.once("dialog", lambda d: d.accept())
    p.click("#briefApply")
    p.wait_for_selector("#briefSheet", state="hidden")
    p.click("#openBrief")
    p.click("#orderDesk summary")
    p.wait_for_selector("#orderPreview:enabled")


def test_product_order_ui_requires_review_and_rechecks_files(local_page, stack_capacity):
    import json
    from pathlib import Path

    p, folder = local_page
    _open_order_desk(p, folder)
    p.fill("#orderChannels input[type=number]", "63")
    p.click("#orderPreview")
    p.wait_for_selector("#orderNote:has-text('有效')")
    assert p.is_hidden("#orderRun")
    p.fill("#orderChannels input[type=number]", "64")
    p.click("#orderPreview")
    p.wait_for_selector("#orderRows:has-text('001-03-M-正面-详情页-01.jpg')")
    assert p.is_disabled("#orderRun")
    p.check("#orderConsent")
    p.select_option("#orderChannels select", "PNG")
    assert p.is_hidden("#orderRun") and not p.is_checked("#orderConsent")
    p.click("#orderPreview")
    p.check("#orderConsent")
    p.click("#orderRun")
    p.wait_for_selector("#orderCheck:enabled")
    p.click("#orderPath summary")
    dest = Path(p.inner_text("#orderLocation"))
    assert len(list(dest.glob("*.png"))) == 2
    p.click("#briefSheet [data-close]")
    p.click("#openBrief")
    p.click("#orderDesk summary")
    p.click("#orderCheck")
    p.wait_for_selector("#orderReview")
    assert p.is_disabled("#orderApprove")
    p.check("#orderReview")
    p.click("#orderApprove")
    p.wait_for_selector("#orderNote:has-text('已人工批准')")
    with p.expect_download() as event:
        p.click("#orderDownload")
    raw = event.value.path().read_text()
    assert str(dest) not in raw and json.loads(raw)["approved"]
    (dest / "extra.jpg").write_bytes(b"unexpected")
    p.click("#orderCheck")
    p.wait_for_selector("#orderRows:has-text('多交')")
    assert p.is_hidden("#orderApproveBox")
    p.fill("#briefLimit", "3")
    assert p.is_hidden("#orderDesk")
    assert p.evaluate("job.revision===1")


def test_focus_review_keyboard_breaks_revisit_and_local_export(local_page):
    import json

    p, folder = local_page
    _open_sequence(p, folder)
    p.keyboard.press("Shift+ArrowRight")
    p.keyboard.press("Shift+ArrowRight")
    p.click("#sceneOpen")
    p.select_option("#sceneReference", "0")
    p.click("#sceneRun")
    p.wait_for_selector("#focusSummary:has-text('覆盖未证实')")
    assert p.locator("#focusTrace button").count() == 3
    p.click("#sceneZoom")
    p.click("#focusFlag")
    p.wait_for_selector("#focusNotes:has-text('补拍')")
    p.locator("#sceneCanvas").press("PageDown")
    p.wait_for_selector("#sceneName:has-text('2 / 3')")
    assert p.inner_text("#sceneZoom") == "适应画面"
    p.select_option("#focusCause", "wind")
    p.click("#focusSplit")
    p.wait_for_selector("#focusGroups:has-text('手动拆分')")
    assert p.locator("#focusGroups button").count() == 2
    p.click("#sceneExclude")
    p.wait_for_selector("#focusSummary:has-text('保留 1 / 2')")
    p.click("#sceneRestore")
    p.wait_for_selector("#focusSummary:has-text('保留 2 / 2')")
    p.click("#focusNotes button:has-text('回到观察点')")
    p.wait_for_selector("#sceneName:has-text('1 / 3')")
    p.wait_for_selector("#sceneDownload:enabled")
    with p.expect_download() as d:
        p.click("#sceneDownload")
    result = json.loads(d.value.path().read_bytes())
    assert result["focusReview"]["causes"] == {"1": "wind"}
    assert result["focusReview"]["reshoots"][0]["frame"] == 0
    assert str(folder) not in str(result)
    p.click("#focusFlag")
    assert not p.locator("#focusNotes button").count()
    p.keyboard.press("Escape")
    p.click("#sceneOpen")
    p.click("#sceneRun")
    p.wait_for_selector("#focusReview")
    assert p.locator("#focusGroups button").count() == 1
    assert p.evaluate("job.revision===0")


@pytest.fixture
def stack_capacity(monkeypatch):
    """Keep success-path fixtures independent of load history in unrelated tests."""
    from pixcull.studio_resources import Budget

    gate = Budget(probe=lambda: (0, 1))
    monkeypatch.setattr(studio, "budget", gate)
    return gate


def test_stack_compare_return_and_refuse_stale_repair(local_page, stack_capacity):
    import runpy
    import shutil
    from pathlib import Path

    p, folder = local_page
    runpy.run_path(str(Path(__file__).with_name("test_studio_inspect.py")))["_layer_files"](folder)
    _open_sequence(p, folder)
    for _ in range(3):
        p.keyboard.press("Shift+ArrowRight")
    p.click("#sceneOpen")
    p.select_option("#sceneReference", "0")
    p.click("#sceneRun")
    p.wait_for_selector("#focusGroups:has-text('焦点包围')")
    p.click("#stackDesk summary")
    p.click("#stackPeak")
    p.wait_for_selector("#sceneName:has-text('2 / 4')")
    p.check("#stackConsent")
    p.select_option("#stackDirection", "reverse")
    assert p.is_disabled("#stackWrite")
    p.check("#stackConsent")
    p.click("#stackWrite")
    p.wait_for_selector("#stackReturn")
    p.click(".stackPath summary")
    root = Path(p.inner_text("#stackLocation"))
    p.click("#stackCheck")
    p.wait_for_selector("#stackStatus:has-text('仅放一张')")
    assert p.is_hidden("#stackProof")
    target = root / "result.tif"
    shutil.copyfile(root / "layers" / "layer-03.tif", target)
    p.click("#stackCheck")
    p.wait_for_selector("#stackProof")
    p.wait_for_function("()=>[...stackPair.querySelectorAll('img')].every(i=>i.naturalWidth>0)")
    with p.expect_download() as d:
        p.click("#stackRepair")
    record = json.loads(d.value.path().read_bytes())
    assert record["frame"] == 1 and record["reason"] == "halo"
    assert "preview" not in str(record) and str(folder) not in str(record)
    shutil.copyfile(root / "layers" / "layer-01.tif", target)
    p.click("#stackRepair")
    p.wait_for_selector("#stackStatus:has-text('成品已变化')")
    assert p.is_hidden("#stackProof")
    p.click("#stackCheck")
    p.wait_for_selector("#stackProof")
    p.click("#sceneNext")
    assert p.is_hidden("#stackProof")
    assert p.evaluate("job.revision===0")


def _open_site_board(p, folder):
    _open_sequence(p, folder)
    p.click("#openBrief")
    p.click("#shotImport summary")
    p.select_option("#shotKind", "space")
    p.fill(
        "#shotData",
        "楼层,房间,机位,朝向,时段,用途,状态,张数,说明\n"
        "1F,书房,01,东,白天,作品集,必拍,1,\n1F,书房,02,西,夜景,作品集,必拍,1,\n"
        "1F,书房,01,东,日落,档案,暂缓,,未完工\n2F,书房,01,东,白天,作品集,豁免,,不开放",
    )
    p.click("#shotPreview")
    p.click("#shotUse")
    p.click("#siteBoard summary")


def test_site_plan_is_offline_undoable_by_floor_with_private_counts(local_page):
    import io

    p, folder = local_page
    _open_site_board(p, folder)
    assert p.locator("#siteViews button").count() == 3
    buf = io.BytesIO()
    Image.new("RGB", (400, 280), "lightgrey").save(buf, format="PNG")
    plan = {"name": "private-floor.png", "mimeType": "image/png", "buffer": buf.getvalue()}
    p.set_input_files("#sitePlan", plan)
    p.wait_for_selector("#siteHint:has-text('载入')")
    p.locator("#siteCanvas").press("ArrowLeft")
    p.locator("#siteCanvas").press("Enter")
    assert p.input_value("#siteHeading") == "90"
    p.click('#siteViews button[data-site="1"]')
    p.click("#siteCanvas", position={"x": 30, "y": 70})
    assert p.locator("#sitePins button").count() == 2
    assert p.input_value("#siteHeading") == "270"
    p.click('#sitePins [data-site="0"]')
    p.click("#siteAssign")
    p.click("#briefPhotos button[data-photo='0']")
    p.wait_for_selector("#siteTotal:has-text('缺 1 张')")
    p.select_option("#siteFloor", "2F")
    assert p.locator("#sitePins button").count() == 0
    assert "豁免" in p.inner_text("#siteViews")
    p.select_option("#siteFloor", "1F")
    p.select_option("#siteUse", "档案")
    assert p.locator("#sitePins button").count() == 1 and "暂缓" in p.inner_text("#siteViews")
    p.select_option("#siteUse", "")
    p.once("dialog", lambda d: d.dismiss())
    p.set_input_files("#sitePlan", plan)
    p.wait_for_selector("#siteHint:has-text('已保留')")
    p.click("#siteUndo")
    assert p.locator("#sitePins button").count() == 1
    with p.expect_download() as d:
        p.click("#siteShare")
    raw = d.value.path().read_text()
    assert len(json.loads(raw)["rows"]) == 3
    assert all(
        word not in raw
        for word in ("书房", "private-floor", "1F", "heading", str(folder), "00.jpg")
    )
    p.once("dialog", lambda d: d.accept())
    p.set_input_files("#sitePlan", plan)
    p.wait_for_selector("#siteHint:has-text('已载入')")
    assert p.locator("#sitePins button").count() == 0
    assert p.evaluate("job.revision===0")


def _facade_entry(p, folder):
    from PIL import ImageDraw

    image = Image.new("RGB", (560, 390), "#cfdfeb")
    draw = ImageDraw.Draw(image)
    draw.polygon([(105, 42), (460, 42), (520, 360), (36, 360)], fill="#ebdfcf")
    for y in range(3):
        for x in range(4):
            a = 135 + 78 * x + (x - 1.5) * y * 14
            b = 84 + 88 * y
            draw.rectangle((a, b, a + 42, b + 63), fill="#51606a")
    image.save(folder / "00.jpg", quality=98)
    _open_sequence(p, folder)
    p.keyboard.press("Shift+ArrowRight")
    p.click("#sceneOpen")
    p.select_option("#sceneReference", "0")
    p.select_option("#sceneMode", "lines")
    p.click("#sceneRun")
    p.wait_for_function("()=>sceneCanvas.width===560")
    p.click("#facadeDraw")


def _facade_clicks(p, pts, touch=False):
    canvas = p.locator("#sceneCanvas")
    canvas.scroll_into_view_if_needed()
    box = canvas.bounding_box()
    for x, y in pts:
        func = canvas.tap if touch else canvas.click
        func(position={"x": x * box["width"], "y": y * box["height"]})


def test_facade_protection_keyboard_repair_and_skip(local_page):
    p, folder = local_page
    _facade_entry(p, folder)
    canvas = p.locator("#sceneCanvas")
    canvas.press("Shift+ArrowLeft")
    canvas.press("Enter")
    p.click("#facadeUndo")
    _facade_clicks(p, [(0.18, 0.1), (0.82, 0.1), (0.93, 0.92), (0.06, 0.92)])
    p.click("#facadeBox")
    _facade_clicks(p, [(0.04, 0.03), (0.7, 0.65)])
    p.click("#facadeRun")
    p.wait_for_selector("#facadeGuard:has-text('会裁掉')")
    p.click("#facadeUndo")
    assert p.is_hidden("#facadeResult") and p.is_disabled("#facadeRun")
    p.click("#facadeUndo")
    p.click("#facadeBox")
    _facade_clicks(p, [(0.32, 0.27), (0.7, 0.65)])
    p.click("#facadeRun")
    p.wait_for_selector("#facadeGuard:has-text('保留保护区')")
    p.click("#sceneNext")
    assert p.is_hidden("#facadeResult")
    p.click("#facadeSkip")
    p.click("#scenePrev")
    p.wait_for_selector("#facadeResult")
    with p.expect_download() as d:
        p.click("#sceneDownload")
    report = json.loads(d.value.path().read_bytes())
    assert report["facadeReview"][1]["skipped"]
    assert "preview" not in report["facadeReview"][0]["metrics"]
    assert p.evaluate("job.revision===0")


def test_room_views_scope_confirmation_and_recheck(local_page):
    p, folder = local_page
    _open_site_board(p, folder)
    p.click("#siteAssign")
    for i in (0, 1):
        p.click(f"#briefPhotos button[data-photo='{i}']")
    p.click("#roomLayers summary")
    p.select_option("[data-role=room]", "0")
    p.select_option("[data-role=ambient]", "1")
    p.click("#roomRun")
    p.wait_for_selector("#roomStatus:has-text('缺少窗景')")
    p.check("#roomSkip")
    p.select_option("#roomLight", "warm")
    p.select_option("#roomSurface", "glass")
    p.click("#roomRun")
    p.wait_for_selector("#roomStatus:has-text('低置信度')")
    assert p.locator("#roomPairs article").count() == 2
    assert "未可靠对齐" in p.inner_text("#roomPairs")
    p.select_option("#roomJudgment", "reflection")
    with p.expect_download() as d:
        p.click("#roomSave")
    report = json.loads(d.value.path().read_bytes())
    assert report["light"] == "warm" and report["review"] == "reflection"
    assert report["windowSkipped"] and "书房" not in str(report)
    p.click('#siteViews [data-site="1"]')
    assert p.is_hidden("#roomProof") and p.locator("[data-role=room] option").count() == 1
    p.click('#siteViews [data-site="0"]')
    assert p.input_value("#roomLight") == "warm"
    p.select_option("[data-role=window]", "1")
    assert not p.is_checked("#roomSkip")
    p.click("#roomRun")
    p.wait_for_selector("#roomStatus:has-text('不同')")
    assert p.is_hidden("#roomProof")
    assert p.evaluate("job.revision===0")


def _space_output_entry(p, folder):
    _open_site_board(p, folder)
    p.click("#briefPhotos button[data-photo='0']")
    p.click("#briefRows button:nth-child(2)")
    p.click("#briefPhotos button[data-photo='1']")
    p.fill("#briefLimit", "2")
    p.click("#briefPlan")
    p.wait_for_selector("#briefApply:enabled")
    p.once("dialog", lambda d: d.accept())
    p.click("#briefApply")
    p.wait_for_selector("#briefSheet", state="hidden")
    p.click("#openBrief")
    p.click("#orderDesk summary")
    p.fill("#orderAudience", "C02")
    p.click("#orderPreview")
    p.wait_for_selector("#orderRows:has-text('view-0001.jpg')")
    p.check("#orderConsent")
    p.click("#orderRun")
    p.click("#orderCheck")
    p.wait_for_selector("#orderReview")


def test_space_privacy_review_and_anonymous_manifest(local_page, stack_capacity):
    p, folder = local_page
    _space_output_entry(p, folder)
    p.check("#orderReview")
    assert p.is_disabled("#orderApprove")
    assert p.locator(".roomReview input").count() == 8
    for box in p.locator(".roomReview input").all():
        box.check()
    p.click("#orderApprove")
    p.wait_for_selector("#orderNote:has-text('已人工批准')")
    assert "已复核副本" in p.inner_text("#orderPathLabel")
    with p.expect_download() as d:
        p.click("#orderDownload")
    raw = d.value.path().read_text()
    assert json.loads(raw)["approved"]
    assert not any(v in raw for v in ("C02", "书房", "1F", "作品集", "00.jpg", str(folder)))
    p.fill("#orderAudience", "C03")
    assert p.is_hidden("#orderDownload") and p.is_hidden("#orderApprove")
    p.click("#orderPreview")
    p.wait_for_selector("#orderConsent")
    assert p.is_hidden("#orderCheck")


def test_stack_return_version_and_blind_inspection(local_page, stack_capacity):
    import runpy
    import shutil
    from pathlib import Path

    p, folder = local_page
    runpy.run_path(str(Path(__file__).with_name("test_studio_inspect.py")))["_layer_files"](folder)
    _open_sequence(p, folder)
    for _ in range(3):
        p.keyboard.press("Shift+ArrowRight")
    p.click("#sceneOpen")
    p.select_option("#sceneReference", "0")
    p.click("#sceneRun")
    p.click("#stackDesk summary")
    p.check("#stackConsent")
    p.click("#stackWrite")
    p.wait_for_selector("#stackReturn")
    root = Path(p.text_content("#stackLocation"))
    target = root / "returns" / "copy.tif"
    shutil.copyfile(root / "layers" / "layer-02.tif", target)
    p.click("#returnDesk summary")
    p.click("#returnScan")
    p.wait_for_selector("#returnList:has-text('图层未知')")
    p.once("dialog", lambda d: d.accept())
    p.select_option("#returnPicked", "copy.tif")
    p.click("#returnRegister")
    p.wait_for_selector("#returnList:has-text('已登记 1 版')")
    assert "最后确认稿 · v1" in p.inner_text("#returnHistory")
    assert len(list(root.glob("revision-*/copy.tif"))) == 1
    p.check("#returnBlind")
    p.click("#stackCheck")
    p.wait_for_selector("#returnGuess")
    assert p.locator("#stackPair figcaption").all_text_contents() == ["A", "B"]
    assert p.is_disabled("#stackRepair")
    p.click("#returnA")
    assert "源层" in p.inner_text("#stackPair")
    assert p.is_enabled("#stackRepair")
    shutil.copyfile(root / "layers" / "layer-03.tif", target)
    p.click("#stackCheck")
    p.wait_for_selector("#stackStatus:has-text('回流内容已变')")
    assert p.is_hidden("#stackProof")


def test_clip_export_srt_round_trip_and_csv_avoids_dialogue(local_page):
    from pixcull.studio_field import subtitles

    p, folder = local_page
    _open_timed_clip(p, folder)
    body = "1\n00:00:20,000 --> 00:00:22,000\n暖光 🎥\n次のシーン\n\n2\n00:00:21,200 --> 00:00:22,100\n终点"
    p.set_input_files(
        "#fieldSrt", {"name": "day.srt", "mimeType": "text/plain", "buffer": body.encode()}
    )
    p.select_option("#fieldFps", "25")
    p.fill("#fieldOffset", "80")
    p.click("#fieldPreview")
    p.wait_for_selector("#fieldMatches:has-text('帧 502')")
    p.click("#fieldMatches button:has-text('下一段')")
    p.wait_for_selector("#fieldMatches:has-text('重叠 800')")
    with p.expect_download() as d:
        p.click("#clipSheet")
    sheet = d.value.path().read_text(encoding="utf-8-sig")
    assert "暖光" not in sheet and "次の" not in sheet and "20080,22080,25,502,552" in sheet
    p.once("dialog", lambda d: d.accept())
    with p.expect_download() as d:
        p.click("#clipSrt")
    cues = subtitles(d.value.path().read_text())
    assert cues[0] == {"start": 20.08, "end": 22.08, "text": "暖光 🎥\n次のシーン"}
    assert cues[-1]["end"] == 22.18
    p.select_option("#fieldFps", "vfr")
    assert p.is_hidden("#clipSrt")
    p.click("#fieldPreview")
    p.wait_for_selector("#fieldMatches:has-text('不推算帧号')")
    assert "帧 502" not in p.inner_text("#fieldMatches")


def _open_ingest(p, folder):
    import os

    for photo in folder.iterdir():
        os.utime(photo, (1700000000, 1700000000))
    (folder / "00.XMP").write_text("<xmp/>")
    main = folder.parent / "primary"
    backup = folder.parent / "backup"
    main.mkdir()
    backup.mkdir()
    p.click("#openFolder")
    p.fill("#path", str(folder))
    p.click("#cardRun")
    p.click("#ingestDesk summary")
    p.fill("#ingestRoll", "A06")
    p.fill("#ingestCamera", "Main")
    p.fill("#ingestMain", str(main))
    p.fill("#ingestBackup", str(backup))
    p.click("#ingestPlan")
    p.wait_for_selector("#ingestStatus:has-text('不计双备份')")
    return main, backup


def test_ingest_preview_cancel_pause_resume_verify_and_target_removal(local_page):
    p, folder = local_page
    main, backup = _open_ingest(p, folder)
    p.once("dialog", lambda d: d.dismiss())
    p.click("[data-storage=main]")
    assert not list(main.iterdir()) and not list(backup.iterdir())
    p.once("dialog", lambda d: d.accept())
    p.evaluate("""() => {
        const orig=window.fetch;
        window.fetch=async(url,params)=>{
          const response=await orig(url,params);
          if (typeof params?.body==='string'&&params.body.includes('ingestStep')) {
            window.fetch=orig;document.getElementById('ingestPause').click();
          }
          return response;
        };
        document.querySelector('[data-storage=main]').click();
    }""")
    p.wait_for_selector("#ingestTargets:has-text('继续复制')")
    assert len([f for f in main.rglob("media/*") if f.is_file()]) == 1
    p.once("dialog", lambda d: d.accept())
    p.click("[data-storage=main]")
    p.wait_for_selector("#ingestTargets:has-text('逐文件回读')")
    p.click("[data-storage=main]")
    p.wait_for_selector("#ingestTargets:has-text('回读通过')")
    assert len(list(main.rglob("00.XMP"))) == 1
    assert not list(backup.iterdir())
    backup.rename(folder.parent / "offline")
    p.click("#ingestRefresh")
    p.wait_for_selector("#ingestTargets:has-text('离线')")
    assert "回读通过" in p.inner_text("#ingestTargets")
    stray = next(main.rglob("media")) / "other.xmp"
    stray.write_bytes(b"unrelated")
    p.click("#ingestRefresh")
    p.wait_for_selector("#ingestTargets:has-text('副本或凭据变化')")
    assert "回读通过" not in p.inner_text("#ingestTargets")
    p.click("[data-storage=main]")
    p.wait_for_selector("#ingestStatus:has-text('清单外')")
    assert stray.read_bytes() == b"unrelated"
    p.click("#cardClear")
    assert p.is_hidden("#ingestDesk") and p.input_value("#ingestMain") == ""


def test_sidecar_preserve_conflicting_value_and_explain_recipe(local_page):
    import io
    import zipfile

    from pixcull.studio_sidecar import CRS, RDF, XMP

    p, folder = local_page
    raw = f"""<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF xmlns:rdf="{RDF}">
    <rdf:Description rdf:about="" xmlns:a="{XMP}" xmlns:crs="{CRS}"
    a:Rating="1" crs:Version="15.6" crs:LensProfileEnable="1" crs:MaskGroupBasedCorrections="1" />
    </rdf:RDF></x:xmpmeta>""".encode()
    (folder / "00.xmp").write_bytes(raw)
    _open_sequence(p, folder)
    p.click("#applyTag")
    p.click("#tags [data-mark='★★★★']")
    p.click("#exchangeOpen")
    p.click("#sidecars summary")
    p.click("#sidecarCheck")
    p.click(".xmpRecipe summary")
    assert "局部蒙版" in p.inner_text(".xmpRecipe")
    assert "镜头" in p.inner_text(".xmpRecipe")
    assert p.is_disabled("#sidecarDownload")
    p.select_option(".xmpDecision select", "preserve")
    p.once("dialog", lambda d: d.accept())
    with p.expect_download() as d:
        p.click("#sidecarDownload")
    with zipfile.ZipFile(io.BytesIO(d.value.path().read_bytes())) as archive:
        assert archive.read("00.xmp") == raw
    assert (folder / "00.xmp").read_bytes() == raw


def test_thumbnail_policy_from_commands_keeps_selection_and_focus(local_page):
    p, folder = local_page
    _open_sequence(p, folder)
    p.click("#frame0")
    p.keyboard.press("Shift+ArrowRight")
    before = p.evaluate("[job.revision,[...chosen]]")
    p.click("#cmd")
    p.fill("#command", "低带宽")
    p.press("#command", "Enter")
    p.wait_for_selector("#thumbDesk[open] #thumbApply:enabled")
    p.set_viewport_size({"width": 320, "height": 620})
    assert p.evaluate("thumbDesk.scrollWidth<=thumbDesk.clientWidth+1")
    p.select_option("#thumbLimit", "1")
    p.select_option("#thumbParallel", "1")
    p.select_option("#thumbOrder", "oldest")
    p.click("#thumbApply")
    p.wait_for_selector("#thumbResult:has-text('已应用')")
    p.once("dialog", lambda d: d.dismiss())
    p.click("#thumbClear")
    assert "已清空" not in p.inner_text("#thumbResult")
    p.once("dialog", lambda d: d.accept())
    p.click("#thumbClear")
    p.wait_for_selector("#thumbResult:has-text('已清空')")
    assert "0 张" in p.inner_text("#thumbUsage")
    p.click("#thumbCancel")
    p.wait_for_selector("#thumbResult:has-text('已停止')")
    p.click("#thumbDesk [data-close]")
    p.wait_for_selector("#compactCommands:focus")
    assert p.evaluate("[job.revision,[...chosen]]") == before
    p.click("#compactCommands")
    p.fill("#command", "缩略图缓存")
    p.press("#command", "Enter")
    p.wait_for_selector("#thumbDesk[open] #thumbApply:enabled")
    assert p.input_value("#thumbOrder") == "oldest"
    assert p.input_value("#thumbLimit") == "1"
    assert p.input_value("#thumbParallel") == "1"


def test_catalog_copy_to_fresh_project_and_undo_from_keyboard(local_page, tmp_path):
    p, folder = local_page
    _open_sequence(p, folder)
    p.keyboard.press("1")
    p.wait_for_function("()=>job.rows[0].manual==='keep'")

    def show():
        p.keyboard.press("Control+k")
        p.fill("#command", "项目快照")
        p.press("#command", "Enter")
        p.wait_for_selector("#catalogDesk[open]")

    show()
    with p.expect_download() as download:
        p.click("#catalogExport")
    path = tmp_path / "local.json"
    download.value.save_as(path)
    assert str(folder) not in path.read_text()
    p.set_input_files("#catalogFile", path)
    p.wait_for_selector("#catalogProblems:has-text('只读')")
    assert p.is_disabled("#catalogApply")
    p.click("#catalogDesk [data-close]")
    p.click("#back")
    p.click("#openFolder")
    p.fill("#path", str(folder))
    p.check("#fresh")
    p.click("#local .primary")
    p.click("#frame0")
    p.wait_for_function("()=>job.revision===0")
    show()
    p.set_viewport_size({"width": 320, "height": 740})
    p.set_input_files("#catalogFile", path)
    p.wait_for_selector("#catalogApply:enabled")
    assert p.evaluate("catalogDesk.scrollWidth<=catalogDesk.clientWidth+1")
    p.once("dialog", lambda d: d.dismiss())
    p.click("#catalogApply")
    assert p.evaluate("job.revision===0")
    p.once("dialog", lambda d: d.accept())
    p.click("#catalogApply")
    p.wait_for_function("()=>job.revision===1&&job.rows[0].manual==='keep'")
    p.keyboard.press("Control+z")
    p.wait_for_function("()=>job.revision===2&&!job.rows[0].manual")


def test_ingest_queue_from_workbench_without_writing_target(local_page):
    p, folder = local_page
    main, backup = _open_ingest(p, folder)
    p.set_viewport_size({"width": 320, "height": 720})
    p.click("#copyQueue summary")
    p.click("#queueAdd")
    p.wait_for_selector("#queueRows section:nth-child(2)")
    p.click("#queueRows section:nth-child(2) button:has-text('置顶')")
    p.wait_for_selector("#queueRows section:first-child strong:has-text('备份')")
    p.click("#queueRows section:first-child button:text('暂缓')")
    p.wait_for_selector("#queueRows section:nth-child(2) span:text('优先')")
    p.click("#queueRows section:nth-child(2) button:text('前往确认')")
    p.wait_for_selector("[data-storage=main]:focus")
    assert p.evaluate("folder.scrollWidth<=folder.clientWidth+1")
    assert not list(main.iterdir()) and not list(backup.iterdir())
    p.fill("#ingestRoll", "B00")
    assert p.is_hidden("#copyQueue") and not p.locator("#queueRows section").count()


def test_event_check_from_field_same_name_replay_and_private_clear(local_page):
    p, folder = local_page
    _open_sequence(p, folder)
    p.click("#fieldOpen")
    p.click("#eventDesk > summary")
    p.set_viewport_size({"width": 320, "height": 720})
    p.click("#eventExample")
    p.evaluate("job.rows[2].score=0.001")  # Inject a low local ranking; do not run a model.
    p.fill("#eventLimit", "1")
    p.click("#eventReview")
    p.wait_for_selector("#eventResults:has-text('唯一候选')")
    assert "参考分 0.001" in p.inner_text("#eventResults .eventTask:first-child")
    assert "W2" in p.inner_text("#eventResults .eventTask:first-child")
    assert "上限 2 张" in p.inner_text("#eventStatus")
    assert "闭眼" in p.inner_text("#eventResults")
    assert p.evaluate("fieldSheet.scrollWidth<=fieldSheet.clientWidth+1")
    p.once("dialog", lambda d: d.accept())
    p.select_option("#eventKind", "sport")
    p.click("#eventExample")
    p.click("#eventReview")
    p.wait_for_selector("#eventResults:has-text('收件代号不符')")
    assert "未成年" in p.inner_text("#eventResults")
    assert "不分组" in p.inner_text("#eventResults")
    p.locator(".eventCrop summary").first.click()
    p.wait_for_function("()=>document.querySelector('.eventCrop img').naturalWidth>0")
    p.locator(".eventCrop input[type=range]").first.press("ArrowRight")
    p.locator(".eventCrop input:not([type=range])").first.fill("07")
    p.once("dialog", lambda d: d.accept())
    p.locator(".eventCrop button").first.click()
    assert "人工读号 07" in p.input_value("#eventChoices")
    p.click("#eventReview")
    p.wait_for_selector("#eventResults:has-text('待核号')")
    assert p.evaluate("fieldSheet.scrollWidth<=fieldSheet.clientWidth+1")
    p.fill("#eventRoster", "R,重赛,甲,1,007,P1,1,已授权")
    assert not p.locator(".eventTask").count()
    p.fill("#eventLimit", "3")
    assert p.is_disabled("#eventReview") and p.input_value("#eventChoices")
    p.once("dialog", lambda d: d.accept())
    p.click("#eventResetChoices")
    p.fill("#eventChoices", "R,1,A,L,入选,已核号,冲线,P1,<i>内容</i>")
    p.click("#eventReview")
    p.wait_for_selector("#eventResults:has-text('数量满足')")
    assert not p.locator("#eventResults i").count()
    p.click("#fieldSheet [data-close]")
    p.wait_for_function("()=>!eventRoster.value&&!eventChoices.value")
    assert p.evaluate("job.revision===0")


def test_rush_editor_requires_approved_scope_keeps_preview_and_resume(local_page):
    p, folder = local_page
    _open_sequence(p, folder)
    p.click("#openBrief")
    p.fill("#briefText", "敬茶 1张")
    p.fill("#briefLimit", "1")
    p.click("#briefParse")
    p.click("#briefPhotos [data-photo='0']")
    p.click("#briefPlan")
    p.once("dialog", lambda d: d.accept())
    p.click("#briefApply")
    p.wait_for_selector("#briefSheet", state="hidden")
    p.click("#frame0")
    p.click("#exchangeOpen")
    p.select_option("#exchangeRole", "editor")
    p.click("#rushDesk summary")
    p.fill("#rushDue", "2028-05-04T15:30")
    p.fill("#rushFast", "1")
    p.click("#rushPlan")
    p.wait_for_selector("#rushParts:has-text('急件')")
    p.once("dialog", lambda d: d.accept())
    with p.expect_download() as result:
        p.click("#rushParts button")
    assert str(folder) not in result.value.path().read_text()
    p.wait_for_selector("#rushParts:has-text('再次下载')")
    p.wait_for_selector("#exchangeHistory:has-text('快修')")
    assert p.evaluate("job.revision===1")
    p.fill("#rushFast", "2")
    assert not p.locator("#rushParts button").count()
    p.click("#rushPlan")
    p.wait_for_selector("#rushStatus:has-text('选区')")
    p.click("#exchangeSheet [data-close]")
    p.wait_for_function("()=>!rushDue.value&&!rushFast.value")


@pytest.mark.parametrize("quiet", [False, True])
def test_assistant_pause_pending_reopen_and_discard_stale_preview(local_page, monkeypatch, quiet):
    from pixcull import studio_thumbnails
    from pixcull.studio_resources import Budget

    monkeypatch.setattr(studio, "budget", Budget(probe=lambda: (0, 1)))
    monkeypatch.setattr(studio_thumbnails, "budget", studio.budget)
    p, folder = local_page
    _open_sequence(p, folder)
    if quiet:
        p.click("#cmd")
        p.fill("#command", "低占用")
        p.press("#command", "Enter")
        p.wait_for_selector("#thumbDesk[open] #thumbApply:enabled")
        p.select_option("#resourceMode", "quiet")
        p.click("#thumbApply")
        p.wait_for_selector("#resourceLive:has-text('每批 2 张')")
        p.click("#thumbDesk [data-close]")
    entered, allow = threading.Event(), threading.Event()
    original = studio._measurement

    def held(source):
        entered.set()
        assert allow.wait(25)
        return original(source)

    monkeypatch.setattr(studio, "_measurement", held)
    p.click("#mainPick")
    p.fill("#count", "4")
    p.click("#apply")
    try:
        assert entered.wait(6)
        p.click("#askPhoto")
        p.wait_for_selector("#assistantProgress:visible", timeout=2500)
        assert p.eval_on_selector("#analysisMeter", "m=>[m.max,m.value]") == [14, 0]
        p.click("#pauseFromAssistant")
        assert p.is_disabled("#pauseFromAssistant")
        p.keyboard.press("Escape")
        p.wait_for_selector("#copilot", state="hidden")
        p.click("#askPhoto")
        assert p.is_disabled("#pauseFromAssistant")
        assert p.inner_text("#analysisState") == "正在暂停"
        p.fill("#promptText", "挑六张")
        p.click("#interpret")
        p.wait_for_selector("#answer:text('6 张')")
        assert p.is_disabled("#execute")
    finally:
        allow.set()
    p.wait_for_selector("#answer:text('检测已暂停')", timeout=30000)
    assert p.is_hidden("#assistantProgress") and p.is_disabled("#execute")
    assert p.evaluate("!job.task && job.draft.count===4 && !job.applied")
    assert p.evaluate("job.done") == 1
    assert p.input_value("#promptText") == "挑六张"
    p.keyboard.press("Escape")
    p.click("#mainPick")
    p.wait_for_selector("#settings:visible")
    assert p.input_value("#count") == "4"


def test_catalog_compare_previous_readonly_paging_and_close(local_page):
    p, folder = local_page
    for i in range(14, 19):
        Image.new("RGB", (60, 40), (i, 80, 100)).save(folder / f"{i}.jpg")
    _open_sequence(p, folder)
    other = studio.create("personal", folder, fresh=True)
    studio.command(
        {
            "action": "manual",
            "id": other,
            "indices": list(range(19)),
            "value": "keep",
            "revision": 0,
        }
    )
    p.keyboard.press("Control+k")
    p.fill("#command", "项目快照")
    p.press("#command", "Enter")
    p.wait_for_selector("#catalogDesk[open]")
    p.set_viewport_size({"width": 320, "height": 740})
    p.click("#catalogCompare summary")
    p.select_option("#catalogPrior", other)
    p.wait_for_selector("#catalogRows:has-text('保留')")
    assert p.locator("#catalogRows [role=listitem]").count() == 16
    assert p.is_disabled("#catalogPrevious") and p.is_disabled("#catalogApply")
    assert p.evaluate("catalogDesk.scrollWidth<=catalogDesk.clientWidth+1")
    p.click("#catalogNext")
    assert p.locator("#catalogRows [role=listitem]").count() == 3
    assert p.evaluate("document.activeElement===catalogRows && job.revision===0")
    p.keyboard.press("Escape")
    p.wait_for_function("()=>!catalogRows.childElementCount&&!catalogPrior.options.length")
    assert studio.command({"action": "open", "id": other})["revision"] == 1


def test_offline_paired_device_open_reply_revoke_and_no_downgrade(local_page, tmp_path):
    p, folder = local_page
    _open_sequence(p, folder)
    p.click("#exchangeOpen")
    p.check("#deviceMode")
    assert p.is_disabled("#exchangeCreate")
    p.click("#deviceSetup summary")
    reader = tmp_path / "review.html"
    with p.expect_download() as result:
        p.click("#deviceReader")
    result.value.save_as(reader)
    assert (
        str(folder) not in reader.read_text()
        and "data:image/jpeg;base64,/" not in reader.read_text()
    )
    guest = p.context.browser.new_page(viewport={"width": 320, "height": 740})
    wrong = p.context.browser.new_page()
    errors = []
    guest.on("pageerror", lambda e: errors.append(str(e)))
    guest.set_default_timeout(10000)
    try:
        guest.goto(reader.as_uri())
        with guest.expect_download() as pair:
            guest.click("#getPair")
        registration = tmp_path / "pair.json"
        pair.value.save_as(registration)
        assert set(json.loads(registration.read_text())) == {"publicKey", "schema"}
        p.fill("#deviceName", "测试客户")
        p.once("dialog", lambda d: d.accept())
        p.set_input_files("#deviceFile", registration)
        p.wait_for_selector("#deviceHint:has-text('已登记')")
        p.select_option("#exchangeRole", "assistant")
        assert p.is_disabled("#exchangeCreate")
        p.select_option("#exchangeRole", "client")
        p.select_option("#deviceTarget", index=1)
        sealed = tmp_path / "pack.json"
        with p.expect_download() as packet:
            p.click("#exchangeCreate")
        packet.value.save_as(sealed)
        assert set(json.loads(sealed.read_text())) == {
            "schema",
            "device",
            "batch",
            "key",
            "nonce",
            "payload",
        }
        wrong.goto(reader.as_uri())
        with wrong.expect_download():
            wrong.click("#getPair")
        wrong.set_input_files("#encryptedInput", sealed)
        wrong.wait_for_selector("#readerStatus:has-text('无法打开')")
        assert not wrong.locator("article").count()
        guest.reload()
        guest.wait_for_selector("#encryptedInput:enabled")
        guest.set_input_files("#encryptedInput", sealed)
        guest.select_option("article select", "keep")
        guest.fill("article input", "私密备注")
        reply = tmp_path / "feedback.json"
        with guest.expect_download() as out_file:
            guest.click("header button")
        out_file.value.save_as(reply)
        assert "私密备注" not in reply.read_text() and "answers" not in reply.read_text()
        guest.reload()
        guest.wait_for_selector("#encryptedInput:enabled")
        guest.set_input_files("#encryptedInput", sealed)
        guest.click("details summary:has-text('继续上次评片')")
        guest.set_input_files("#resume", reply)
        guest.click("#restore")
        assert guest.input_value("article input") == "私密备注"
        assert not errors
    finally:
        guest.close()
        wrong.close()
    p.set_input_files("#exchangeFile", reply)
    p.wait_for_selector("#exchangeRows:has-text('私密备注')")
    p.once("dialog", lambda d: d.accept())
    p.click("#deviceList button")
    p.wait_for_selector("#deviceList:has-text('已停用')")
    assert p.is_disabled("#exchangeCreate") and p.is_checked("#deviceMode")
    p.set_input_files("#exchangeFile", reply)
    p.wait_for_selector("#exchangeHint:has-text('已停用')")
    assert not p.locator("#exchangeRows input").count()
    assert p.evaluate("job.revision===0")


def test_plan_cancel_preflight_signal_late_reply_escape_and_retry(local_page):
    p, folder = local_page
    _open_sequence(p, folder)
    p.click("#askPhoto")
    p.fill("#promptText", "挑六张")
    p.evaluate("""()=>{
      window.checks=[];
      const wire=api;
      api=(action,data,signal)=>action==='verifyPlan' ?
        new Promise(resolve=>checks.push({signal,resolve})):wire(action,data,signal);
    }""")
    for n, action in enumerate(["button", "escape", "type", "retry"]):
        p.click("#interpret")
        p.wait_for_selector("#execute:enabled")
        p.click("#execute")
        p.wait_for_selector("#planChecking:visible")
        assert p.evaluate("n=>checks.length===n+1&&!checks[n].signal.aborted", n)
        if action == "button":
            p.select_option("#planLanguage", "ja")
            assert p.inner_text("#cancelPlanCheck") == "確認を中止"
            p.set_viewport_size({"width": 320, "height": 740})
            p.click("#cancelPlanCheck")
        elif action == "escape":
            p.keyboard.press("Escape")
        elif action == "type":
            p.fill("#promptText", "挑五张")
        if action != "retry":
            assert p.evaluate("n=>checks[n].signal.aborted", n)
            assert p.is_visible("#copilot") and p.is_hidden("#planChecking")
            assert p.is_disabled("#execute") and p.is_hidden("#settings")
        else:
            p.evaluate("()=>checks.slice(0,-1).forEach(c=>c.resolve({current:true}))")
            assert p.is_visible("#planChecking") and p.is_hidden("#settings")
            p.evaluate("()=>checks.at(-1).resolve({current:true})")
            p.wait_for_selector("#settings:visible")
            assert p.input_value("#count") == "5" and p.evaluate("job.revision===0")


def test_stop_between_confirmation_and_preflight_wins_bilingual_overlap(local_page):
    p, folder = local_page
    _open_sequence(p, folder)
    _audio_sandbox(p)
    p.click("#askPhoto")
    p.fill("#promptText", "手写草稿")
    p.evaluate("""()=>{
      const wire=api;
      api=(op,args,signal)=>{
        if(op==='verifyPlan')return new Promise(resolve=>{window.check={signal,resolve}});
        if(op==='hear')return Promise.resolve({text:window.phrase});
        return wire(op,args,signal);
      };
      window.sendWords=async text=>{window.phrase=text;await feed(.4,5);await feed(0,8)};
    }""")
    for phrase in [
        "选十二张，请立即关麦",
        "次の写真、マイクを、きってください",
        "stop motion sequence. Stop listening!",
    ]:
        p.evaluate("()=>{inputTrack.enabled=true}")
        p.click("#voice")
        p.wait_for_selector("#listening:text('正在听')")
        p.evaluate("()=>sendWords('挑六张')")
        p.click("#execute")
        p.wait_for_selector("#planChecking:visible")
        p.evaluate("s=>sendWords(s)", phrase)
        assert p.evaluate("check.signal.aborted && !voiceSession && !inputTrack.enabled")
        p.evaluate("()=>check.resolve({current:true})")
        assert p.is_disabled("#execute") and p.is_hidden("#settings")
        assert p.input_value("#promptText") == "手写草稿" and p.evaluate("job.revision===0")
    for phrase in [
        "ストップモーション",
        "ストップウォッチ",
        "调整停止线构图",
        "let's use stop motion",
        "one third of a stop brighter",
        "stop down to f8",
    ]:
        assert not p.evaluate("text=>spokenStop(text)", phrase)
    for phrase in [
        "停止，收音",
        "请立即关麦",
        "マイクを、きって",
        "録音は、止めて",
        "麦克风，先停一下",
    ]:
        assert p.evaluate("text=>spokenStop(text,true)", phrase)


def test_last_batch_honors_pause_before_publishing(local_page, monkeypatch):
    from pixcull.studio_resources import Budget

    # This fixture deliberately supplies exactly one normal 12-frame batch.
    monkeypatch.setattr(studio, "budget", Budget(probe=lambda: (0, 1)))
    p, folder = local_page
    for f in (folder / "12.jpg", folder / "13.jpg"):
        f.unlink()
    _open_sequence(p, folder)
    entered, allow = threading.Event(), threading.Event()
    original = studio._measurement

    def held(path):
        entered.set()
        assert allow.wait(25)
        return original(path)

    monkeypatch.setattr(studio, "_measurement", held)
    p.click("#mainPick")
    p.fill("#count", "4")
    p.click("#apply")
    try:
        assert entered.wait(6)
        p.click("#askPhoto")
        p.fill("#promptText", "挑六张")
        with p.expect_response(lambda r: '"pauseRequest"' in (r.request.post_data or "")) as ack:
            p.click("#pauseFromAssistant")
        assert ack.value.json()["requested"]
    finally:
        allow.set()
    p.wait_for_selector("#answer:text('检测已暂停')", timeout=30000)
    assert p.evaluate("!job.applied&&job.done===1&&!job.task&&job.draft.count===4")
    assert p.input_value("#promptText") == "挑六张" and p.is_disabled("#execute")
    p.keyboard.press("Escape")
    p.click("#mainPick")
    p.click("#apply")
    p.wait_for_function("()=>job.applied&&job.done===12&&!job.task&&!job.draft", timeout=30000)


def test_media_issue_only_matching_event_and_readonly_recipient(local_page, tmp_path):
    p, folder = local_page
    _open_sequence(p, folder)
    p.click("#exchangeOpen")
    p.select_option("#exchangeRole", "media")
    assert p.is_hidden("#exchangeCreate") and p.is_checked("#deviceMode")
    with p.expect_download() as saved:
        p.click("#deviceReader")
    reader = tmp_path / "reader.html"
    saved.value.save_as(reader)
    guest = p.context.browser.new_page()
    try:
        guest.goto(reader.as_uri())
        with guest.expect_download() as pair:
            guest.click("#getPair")
        registration = tmp_path / "pair.json"
        pair.value.save_as(registration)
        for name, value in [
            ("Name", "媒体席"),
            ("Round", "预赛"),
            ("Group", "甲"),
            ("Receiver", "P1"),
        ]:
            p.fill("#device" + name, value)
        p.once("dialog", lambda d: d.accept())
        p.set_input_files("#deviceFile", registration)
        p.wait_for_selector("#deviceHint:has-text('已登记')")
        p.click("#exchangeSheet [data-close]")
        p.click("#fieldOpen")
        p.click("#eventDesk > summary")
        p.select_option("#eventKind", "sport")
        p.once("dialog", lambda d: d.accept())
        p.click("#mediaGuard")
        p.wait_for_selector("#mediaGuard[aria-pressed=true]")
        p.fill("#eventRoster", "R1,预赛,甲,1,007,P1,2,已授权\nR2,重赛,甲,1,007,P2,1,未成年")
        p.fill("#eventChoices", "R1,1,A,P,入选,已核号,冲线,P1,\nR2,2,A,P,入选,已核号,冲线,P2,")
        p.click("#eventReview")
        p.wait_for_selector(".mediaProof:has-text('入选数量不足')")
        p.click("#eventReduction summary")
        p.fill("#eventReductions", "R1,1,主摄确认")
        p.click("#eventReview")
        p.wait_for_selector(".mediaProof:has-text('未成年')")
        assert p.locator(".mediaProof > button").count() == 1
        p.select_option(".mediaProof .sportReceiver", index=1)
        assert p.is_disabled(".mediaProof > button")
        p.wait_for_selector(".sportAudit input:enabled")
        assert "P1" in p.inner_text(".sportAudit strong")
        p.check(".sportAudit input")
        assert p.is_enabled(".mediaProof > button")
        p.select_option(".mediaProof .sportReceiver", index=0)
        p.select_option(".mediaProof .sportReceiver", index=1)
        assert p.is_disabled(".mediaProof > button") and not p.is_checked(".sportAudit input")
        p.fill(
            "#eventChoices",
            "R1,1,A,P,入选,已核号,冲线,P1,\nR1,3,A,P,入选,已核号,起跑,P1,\nR2,2,A,P,入选,已核号,冲线,P2,",
        )
        p.click("#eventReview")
        p.wait_for_selector(".sportAudit select option:nth-child(2)", state="attached")
        p.select_option(".sportReceiver", index=1)
        p.wait_for_selector(".sportAudit input:enabled")
        p.check(".sportAudit input")
        assert "已核 1 / 2" in p.inner_text(".sportAudit")
        assert p.is_disabled(".mediaProof > button")
        p.select_option(".sportAudit select", index=1)
        p.wait_for_selector(".sportAudit input:enabled")
        p.check(".sportAudit input")
        assert p.is_enabled(".mediaProof > button")
        p.route("**/studio/proof/*/*", lambda route: route.abort(), times=1)
        p.select_option(".sportAudit select", index=0)
        p.wait_for_selector(".sportAudit button:visible")
        assert "已核 1 / 2" in p.inner_text(".sportAudit")
        assert p.is_disabled(".mediaProof > button") and p.is_disabled(".sportAudit input")
        assert "已核" not in p.locator(".sportAudit option").first.inner_text()
        p.click(".sportAudit button")
        p.wait_for_selector(".sportAudit input:enabled")
        assert not p.is_checked(".sportAudit input")
        p.check(".sportAudit input")
        assert "已核 2 / 2" in p.inner_text(".sportAudit")
        p.once("dialog", lambda d: d.accept())
        with p.expect_download() as result:
            p.click(".mediaProof > button")
        proof = tmp_path / "media.json"
        result.value.save_as(proof)
        guest.set_input_files("#encryptedInput", proof)
        guest.wait_for_selector("article img")
        assert guest.locator("article").count() == 2 and "媒体席" in guest.inner_text("header")
        assert "P1" not in guest.inner_text("body") and "主摄确认" not in guest.inner_text("body")
        assert p.evaluate("job.revision===1 && job.mediaGuard")
    finally:
        guest.close()


def test_native_interruption_drops_unfinished_voice_and_restores_keyboard(local_page):
    p, folder = local_page
    _audio_sandbox(p)
    _open_sequence(p, folder)
    p.click("#askPhoto")
    p.click("#audioOptions summary")
    p.evaluate("""()=>{
      const original=api;
      window.requests=0;
      api=(a,q)=>a==='voicePrepare'?Promise.resolve({ready:true,cpu:true}):
        a==='hear'?(requests++,Promise.resolve({cancelled:true,
          interruption:'本机语音进程中断。这句已丢弃，重试将使用 CPU。'})):original(a,q);
    }""")
    p.click("#prepareVoice")
    p.wait_for_selector("#prepareStatus:text('CPU')")
    p.fill("#promptText", "先检查背景")
    p.click("#voice")
    p.wait_for_selector("#listening:text('正在听')")
    p.evaluate("async()=>{await feed(.3,5);await feed(0,8)}")
    p.wait_for_selector("#voiceNotice:text('已丢弃')")
    assert p.input_value("#promptText") == "先检查背景"
    assert p.evaluate("document.activeElement.id==='promptText' && !voiceSession")
    assert p.evaluate("job.revision===0 && requests===1") and p.is_disabled("#execute")
    p.evaluate("inputTrack.enabled=true")
    p.click("#voice")
    p.wait_for_selector("#listening:text('正在听')")
    assert p.evaluate("voiceNotice.hidden && !voiceNotice.textContent && requests===1")
    p.click("#voice")
    assert p.input_value("#promptText") == "先检查背景"


def test_two_independent_cards_keyboard_compare_cancel_then_open_a(local_page):
    import os
    import shutil

    p, a = local_page
    for photo in a.iterdir():
        os.utime(photo, (1700000000, 1700000000))
    b = a.parent / "secondary"
    b.mkdir()
    shutil.copy2(a / "00.jpg", b / "renamed.jpg")
    shutil.copy2(a / "02.jpg", b / "01.jpg")
    p.click("#openFolder")
    p.fill("#path", str(a))
    p.click("#cardRun")
    p.click("#cardCompare summary")
    p.fill("#cardOtherPath", str(a))
    p.press("#cardOtherPath", "Enter")
    p.wait_for_selector("#cardCompareNote:text('互不包含')")
    p.fill("#cardOtherPath", str(b))
    p.press("#cardOtherPath", "Enter")
    p.wait_for_selector("#cardCompareNote:text('同名异片 1 组')")
    assert "同一文件系统" in p.inner_text("#cardCompareRows .cardStorageHint")
    assert "独立设备" in p.inner_text("#cardCompareRows .cardStorageHint")
    p.press("#cardCompareRows .cardBodies summary", "Enter")
    body = p.locator("#cardCompareRows .cardBodies .sourceRecord")
    body.wait_for()
    assert "机身未知" in body.inner_text() and "未配对 12 份" in body.inner_text()
    assert "未配对 0 份" in body.inner_text()
    p.press("#cardCompareRows .cardBodies summary", "Enter")
    body.wait_for(state="detached")
    p.set_viewport_size({"width": 320, "height": 740})
    assert p.locator("#folder").evaluate("e=>e.scrollWidth<=e.clientWidth+1")
    p.click("#cardCompareRows summary:text('同名异片')")
    p.wait_for_selector("#cardCompareRows p b:text('01.jpg')")
    p.press("#cardCompareRows summary:text('同片异名')", "Enter")
    p.wait_for_selector("#cardCompareRows p b:text('renamed.jpg')")
    assert "配对不代表" in p.inner_text("#cardCompareRows")
    p.press("#cardCompareRows summary:text('同片异名')", "Enter")
    assert p.locator("#folder").evaluate("e=>e.scrollWidth<=e.clientWidth+1")
    # The native details toggle populates and releases rows asynchronously.
    p.wait_for_selector("#cardCompareRows p b:text('renamed.jpg')", state="detached")
    assert p.locator("#cardCompareRows p strong").all_text_contents() == ["A", "B"]
    assert str(b) not in p.inner_text("#cardCompareRows")
    assert "B 未配对" in p.inner_text("#cardCompareRows")
    p.evaluate("""()=>{
      const real=api;
      api=async (op, args)=>{
        const data=await real(op,args);
        if(args?.operation==='compare') await new Promise(r=>window.releasePeer=r);
        return data;
      };
    }""")
    p.click("#cardCompareRun")
    p.wait_for_function("() => !!window.releasePeer")
    p.click("#cardCompareClear")
    assert p.evaluate("document.activeElement.id==='cardOtherPath'")
    p.evaluate("async()=>{releasePeer();await new Promise(requestAnimationFrame)}")
    assert not p.inner_text("#cardCompareRows")
    assert not p.is_disabled("#local .primary")
    p.click("#local .primary")
    p.wait_for_selector("#frame0")
    assert p.evaluate("job.total===14 && job.revision===0 && !cardOtherPath.value")


def test_feedback_voice_lookup_cancellable_never_selects_or_applies(local_page):
    p, folder = local_page
    _audio_sandbox(p)
    _open_sequence(p, folder)
    data = _reconnect_file(p)
    p.click("#exchangeOpen")
    p.set_input_files("#exchangeFile", data)
    p.wait_for_selector("#feedbackSpeak")
    p.set_viewport_size({"width": 320, "height": 800})
    p.evaluate("""()=>{
      const original=api;
      window.heardPackets=0;window.voiceText='选片助理第一条意见。';
      window.aborted=[];
      api=async (op,req,sig)=>{
        if(op==='voiceCancel')return aborted.push(req.voiceTurn);
        if(op!=='hear')return original(op,req,sig);
        if(req.speechLanguage!=='zh' || !req.voiceTurn || !req.pcm)throw Error('bad');
        heardPackets++;
        if(voiceText==='wait')return new Promise(r=>window.returnOld=r);
        return {text:voiceText};
      };
    }""")

    def start():
        p.evaluate("inputTrack.enabled=true")
        p.click("#feedbackSpeak")
        p.wait_for_selector("#feedbackListening:text('正在听')")

    start()
    p.evaluate("async()=>{await feed(.3,6);await feed(0,8)}")
    p.wait_for_selector("#feedbackDiff button")
    assert "普通评片" in p.inner_text("#feedbackDiff")
    assert p.locator("#feedbackDiff .feedbackVerdict span").all_text_contents() == [
        "本机 · 未判定", "选片助理 · 保留"
    ]
    assert p.evaluate("!inputTrack.enabled && heardPackets===1 && job.revision===0")
    assert not p.is_checked("#exchangeRows input") and p.is_disabled("#exchangeAccept")
    assert p.evaluate("exchangeSheet.scrollWidth<=exchangeSheet.clientWidth+1")
    for invalid in ("别采纳第一条", "第1 2条", "它", "剪辑师第一条", "第十二条"):
        p.fill("#feedbackQuery", invalid)
        p.press("#feedbackQuery", "Enter")
        assert not p.locator("#feedbackDiff button").count()
    p.evaluate("voiceText='wait'")
    start()
    p.evaluate("async()=>{await feed(.3,6);void feed(0,8)}")
    p.wait_for_function("()=>!!window.returnOld")
    p.fill("#feedbackQuery", "保留这个草稿")
    p.evaluate("async()=>{returnOld({text:'第一条'});await new Promise(requestAnimationFrame)}")
    assert p.input_value("#feedbackQuery") == "保留这个草稿"
    assert p.evaluate("aborted.length===1 && !job.revision")
    assert not p.locator("#feedbackDiff button").count()
    start()
    p.keyboard.press("Escape")
    p.wait_for_selector("#feedbackListening:text('已取消')")
    assert p.evaluate("!inputTrack.enabled && exchangeSheet.open && !job.revision")
    start()
    p.click("#feedbackClear")
    assert p.evaluate("!inputTrack.enabled && !job.revision && heardPackets===2")
    assert p.is_hidden("#feedbackLookup") and p.input_value("#feedbackQuery") == ""


def _count_conversation(p, folder):
    _open_sequence(p, folder)
    _audio_sandbox(p)
    p.click("#askPhoto")
    p.evaluate("""()=>{
      const original=api;
      window.translations=0;
      api=(op,args)=>{
        if(op==='hear')return Promise.resolve(window.reply);
        if(op==='translate'){translations++; throw Error('unexpected translation')}
        return original(op,args);
      };
      provider='unavailable';
      readVoice.checked=false;
      window.hearAgain=async value=>{
        window.reply=typeof value==='string'?{text:value}:value;
        await feed(.3,6);await feed(0,8);
      }
    }""")
    p.fill("#promptText", "挑十二张")
    p.click("#voice")
    p.wait_for_selector("#listening:text('正在听')")
    p.click("#interpret")
    assert p.is_enabled("#execute") and "12 张" in p.inner_text("#answer")


def test_voice_count_conflict_then_complete_retry_or_fresh_local_preview(local_page):
    p, folder = local_page
    _count_conversation(p, folder)
    for phrase in [
        "不是九张，是八张",
        "挑十二张不对",
        "pick 12 photos, actually",
        "挑十一张不对改成八张",
        "八枚じゃなくて七枚にして",
        "eight, not seven",
        "不是十二张是十二张",
        "十二枚じゃなくて八枚にして二枚",
        "12枚がなくて、7枚にして。",
        "7枚でして。",
        "ななまいりして。",
        "不是十二张是十五张",
        "",
    ]:
        p.evaluate("t=>hearAgain(t)", phrase)
        assert p.is_visible("#countRecovery") and "12" in p.inner_text("#recoveryHint"), phrase
        assert p.is_disabled("#execute") and p.is_disabled("#interpret")
        assert not p.input_value("#promptText") and not p.input_value("#recoveryCount")
        assert p.evaluate("voiceSession && !voiceSession.paused && !translations")
        if phrase == "不是九张，是八张":
            assert "请说" in p.inner_text("#recoveryHint")
        else:
            assert "点输入框暂停收音" in p.inner_text("#recoveryHint")
    for phrase, n in [
        ("十二枚じゃなくて、八枚にして。", 8),
        ("不是八张是六张", 6),
        ("nine, not six", 9),
        ("改成十张", 10),
        ("八枚にして", 8),
        ("Make it seven photos.", 7),
        ("挑选八张照片", 8),
        ("不是八张是七张", 7),
    ]:
        p.evaluate("t=>hearAgain(t)", phrase)
        assert p.is_hidden("#countRecovery") and p.is_enabled("#execute"), phrase
        assert f" {n} 张" in p.inner_text("#answer")
    p.evaluate("()=>hearAgain('seven, not eight')")
    assert p.is_disabled("#execute") and "数量有冲突" in p.inner_text("#recoveryTitle")
    p.evaluate("()=>hearAgain('不是十二张，是八张')")
    assert "7 张" in p.inner_text("#recoveryHint")
    p.set_viewport_size({"width": 320, "height": 760})
    assert p.evaluate("countRecovery.scrollWidth<=countRecovery.clientWidth+1")
    for invalid in ["0", "15", "-1", "1.5", "1e1", "8张", "⑧"]:
        p.fill("#recoveryCount", invalid)
        p.press("#recoveryCount", "Enter")
        assert p.get_attribute("#recoveryCount", "aria-invalid") == "true"
        assert p.is_disabled("#execute") and p.is_hidden("#settings")
    assert p.evaluate("voiceSession.paused && !inputTrack.enabled")
    p.fill("#recoveryCount", "８")
    p.press("#recoveryCount", "Enter")
    assert p.is_enabled("#execute") and p.is_hidden("#countRecovery")
    assert p.evaluate("job.revision===0 && !translations && !settings.open")
    p.click("#execute")
    p.wait_for_selector("#settings[open]")
    assert p.input_value("#count") == "8" and p.evaluate("!job.task && job.revision===0")


@pytest.mark.parametrize("reason", ["caption", "native"])
def test_voice_count_failure_disarms_until_manual_preview_and_expires(local_page, reason):
    p, folder = local_page
    _count_conversation(p, folder)
    packet = {"cancelled": True, "text": "不是十二张是三张"}
    if reason == "caption":
        packet["captionTimeout"] = True
    else:
        packet["interruption"] = "本机语音进程中断。这句已丢弃。"
    p.evaluate("t=>hearAgain(t)", packet)
    p.wait_for_selector("#countRecovery:visible")
    assert p.evaluate(
        "!voiceSession && !inputTrack.enabled && document.activeElement===recoveryCount"
    )
    assert p.is_disabled("#execute") and p.is_hidden("#voiceWait")
    p.fill("#recoveryCount", "5")
    if reason == "caption":
        p.evaluate("()=>{chosen.add(3)}")
    p.click("#previewCount")
    assert p.is_hidden("#countRecovery")
    if reason == "caption":
        assert "选区已变" in p.inner_text("#answer") and p.is_disabled("#execute")
    else:
        assert p.is_enabled("#execute") and " 5 张" in p.inner_text("#answer")
    assert p.evaluate("!job.task && !settings.open && job.revision===0 && !translations")


def test_voice_count_stop_wins_and_typed_edit_invalidates_recovery(local_page):
    p, folder = local_page
    _count_conversation(p, folder)
    p.evaluate("()=>hearAgain('six, not eleven')")
    assert p.is_visible("#countRecovery")
    p.evaluate("()=>hearAgain('停止收音，不是十二张，是八张')")
    assert p.evaluate("!voiceSession && !inputTrack.enabled && job.revision===0")
    assert p.is_hidden("#countRecovery") and p.is_disabled("#execute")
    p.evaluate("inputTrack.enabled=true")
    p.click("#voice")
    p.wait_for_selector("#listening:text('正在听')")
    p.click("#interpret")
    p.evaluate("()=>hearAgain('')")
    p.wait_for_selector("#countRecovery")
    p.evaluate("window.stale=previewCount.onclick")
    p.fill("#promptText", "挑三张")
    p.evaluate("()=>stale()")
    assert p.is_hidden("#countRecovery") and p.is_disabled("#execute")
    p.click("#interpret")
    assert " 3 张" in p.inner_text("#answer") and p.evaluate("job.revision===0 && !translations")


def test_people_loupe_rejects_stale_position_replacement_and_hidden_pixels(local_page):
    p, folder = local_page
    Image.new("RGB", (500, 420), (246, 211, 134)).save(folder / "00.jpg")
    _open_sequence(p, folder)
    p.evaluate("""async () => {
        await mutate('edit',{indices:[0],value:{rotate:1,mirror:true,straighten:6,aspect:'1:1'}});
        const output=await api('export',{indices:[0],kind:'PNG',side:380,secondSide:112});
        job.recentExport=output.recentExport;
    }""")
    p.click("#frame0")
    p.click("#peopleOpen")
    p.click("#peopleManual")
    p.wait_for_function("() => document.querySelector('#peoplePhoto img')?.naturalWidth")
    p.press("#peoplePhoto", "Enter")
    p.click("#peopleRef")
    p.click("#peopleTone summary")
    p.select_option("#peopleLight", label="日光")
    p.click("#peopleMeasure")
    p.click("#peopleOutputCheck")
    p.wait_for_selector(".edgeLoupe summary")
    p.evaluate("""()=>{
      const original=api;
      window.points=[];
      api=async (op,args)=>{
        if(op!=='outputTone'||args.edgePoint===undefined)return original(op,args);
        points.push(args.edgePoint);
        if(args.edgePoint===6)throw Error('成品已变更');
        const value=await original(op,args);
        if(args.edgePoint===0)await new Promise(r=>window.releaseCrop=r);
        return value;
      };
    }""")
    p.set_viewport_size({"width": 320, "height": 800})
    p.click(".edgeLoupe summary")
    p.wait_for_selector(".edgeLoupe img[alt*='上边']")
    p.click(".edgeLoupe button:text('九点分布')")
    cells = p.locator(".edgeGrid button")
    assert cells.count() == 9 and cells.nth(1).get_attribute("aria-current") == "true"
    assert "已打开 1 / 9" in p.inner_text(".edgeGrid")
    assert cells.evaluate_all(
        "buttons => buttons.every(b=>b.clientWidth>=44 && b.clientHeight>=44)"
    )
    cells.first.click()
    p.wait_for_function("()=>typeof releaseCrop==='function'")
    assert p.get_attribute(".edgeGrid", "aria-busy") == "true"
    assert not p.locator(".edgeGrid [aria-current]").count()
    assert not p.locator(".edgeLoupe img").count()
    cells.nth(7).press("ArrowRight")
    assert cells.last.evaluate("el=>el===document.activeElement")
    p.keyboard.press("Enter")
    p.wait_for_selector(".edgeLoupe img[alt*='右下角']")
    p.evaluate("()=>releaseCrop()")
    p.click(".edgeLoupe button:text('200%')")
    p.click(".edgeLoupe button:text('标出剪切')")
    assert p.is_visible(".edgeLoupe img[alt*='右下角']") and p.is_visible(".edgeLoupe img[alt='']")
    assert p.locator(".edgeLoupe img").first.evaluate("e=>e.width===320 && e.naturalWidth===160")
    assert p.evaluate("peopleSheet.scrollWidth<=peopleSheet.clientWidth+1")
    assert p.evaluate("points") == [1, 0, 8]
    assert p.input_value(".edgeLoupe select") == "8"
    assert cells.last.get_attribute("aria-current") == "true"
    assert cells.first.get_attribute("data-visited") == "false"
    assert "已打开 2 / 9" in p.inner_text(".edgeGrid")
    assert p.locator(".edgeGrid").evaluate("el=>el.scrollWidth<=el.clientWidth+1")
    p.click(".edgeLoupe summary")
    p.wait_for_selector(".edgeLoupe img", state="detached")
    p.select_option("#peopleOutputSize", "1")
    assert not p.locator(".edgeLoupe").count() and p.is_disabled("#peopleAccept")
    p.click("#peopleOutputCheck")
    p.click(".edgeLoupe summary")
    p.wait_for_selector(".edgeLoupe img[alt*='上边']")
    assert p.locator(".edgeLoupe img").first.evaluate("e=>e.naturalWidth===112")
    p.click(".edgeLoupe button:text('九点分布')")
    assert "已打开 1 / 9" in p.inner_text(".edgeGrid")
    p.select_option(".edgeLoupe select", "6")
    p.wait_for_selector(".toneAlert:has-text('成品已变更')")
    assert p.is_disabled("#peopleAccept") and p.is_disabled("#peopleWaive")
    assert not p.locator(".edgeLoupe").count() and p.evaluate("job.revision===1")
    p.keyboard.press("Escape")
    p.wait_for_selector("#peopleSheet", state="hidden")
    assert not p.locator("#peopleToneResult img").count()


def test_voice_count_timeout_preserves_unrelated_keyboard_note_and_never_translates(local_page):
    p, folder = local_page
    _count_conversation(p, folder)
    p.click("#voice")
    p.fill("#promptText", "先核对现场备注")
    p.evaluate("inputTrack.enabled=true")
    p.click("#voice")
    p.wait_for_selector("#listening:text('正在听')")
    p.evaluate("()=>hearAgain('挑选八张照片')")
    assert p.is_enabled("#execute")
    p.evaluate("()=>hearAgain('不是十张是六张')")
    assert p.is_visible("#countRecovery")
    p.evaluate("()=>hearAgain({text:'',cancelled:true,captionTimeout:true})")
    assert p.input_value("#promptText") == "先核对现场备注"
    assert p.is_hidden("#countRecovery") and p.is_disabled("#execute")
    assert p.evaluate("!voiceSession && !translations && job.revision===0")


def test_field_companion_conflicts_keyboard_paging_and_clean_rescan(local_page, monkeypatch):
    import os

    from pixcull import studio_field

    p, folder = local_page
    for i in range(12):
        (folder / f"{i:02}.DNG").write_bytes(b"synthetic raw metadata " + bytes([i]))
    for f in folder.iterdir():
        os.utime(f, (1712000000, 1712000000))
    original = studio_field.describe
    second = "b" * 16

    def describe(path):
        if path.suffix == ".DNG":
            return {"camera": second, "raw": True, "local": 1400, "clock": "00:23:20"}
        return original(path) | {
            "camera": "a" * 16, "local": 1400, "clock": "00:23:20", "clockSource": "capture"
        }

    monkeypatch.setattr(studio_field, "describe", describe)
    _open_sequence(p, folder)
    p.click("#fieldOpen")
    p.click("#fieldScan")
    p.wait_for_selector("#fieldSave:enabled")
    assert "12 组" in p.inner_text(".fieldPairIssues summary")
    assert p.locator("#fieldTimes .fieldTimeRow").count() >= 24
    assert p.locator(".fieldPairIssues li").count() == 0
    p.set_viewport_size({"width": 320, "height": 800})
    p.press(".fieldPairIssues summary", "Enter")
    p.wait_for_selector(".fieldPairIssues li")
    assert p.locator(".fieldPairIssues li").count() == 10
    assert "机身不同" in p.inner_text(".fieldPairIssues li:first-child")
    assert "00.DNG" in p.inner_text(".fieldPairIssues li:first-child")
    p.press(".fieldPairIssues button", "Enter")
    assert p.locator(".fieldPairIssues li").count() == 12
    assert p.evaluate(
        "document.activeElement===document.querySelectorAll('.fieldPairIssues li')[10]"
    )
    assert p.evaluate("fieldSheet.scrollWidth<=fieldSheet.clientWidth+1")
    second = "a" * 16
    p.click("#fieldScan")
    p.wait_for_selector("#fieldSave:enabled")
    assert not p.locator(".fieldPairIssues").count()
    assert p.inner_text("#fieldReport div:has-text('RAW 与 JPEG') b") == "12"
    assert p.evaluate("job.revision===0 && !fieldDone.checked")


def test_voice_preparation_abort_esc_close_and_late_success(local_page):
    p, _ = local_page
    _audio_sandbox(p)
    p.click("#askPhoto")
    p.fill("#promptText", "只看精选")
    p.click("#audioOptions summary")
    p.evaluate("""()=>{
      const original=api; window.loads=[]; window.sealed=[];
      api=(a,q)=>a==='voicePrepare'?
        new Promise(resolve=>loads.push({key:q.voiceTurn,resolve})):
        a==='voiceCancel'?Promise.resolve(sealed.push(q.voiceTurn)):original(a,q);
    }""")
    button = p.locator("#prepareVoice")
    button.click()
    assert button.is_enabled() and button.inner_text() == "取消加载"
    assert p.is_disabled("#voice") and p.is_disabled("#learnStop")
    assert p.is_visible("#prepareElapsed") and p.is_disabled("#speechLanguage")
    button.press("Escape")
    assert p.is_visible("#copilot") and not p.is_visible("#prepareElapsed")
    assert p.input_value("#promptText") == "只看精选" and p.is_enabled("#voice")
    assert p.evaluate("sealed[0]===loads[0].key && /^[a-f0-9]{32}$/.test(sealed[0])")
    button.click()
    p.evaluate("loads[0].resolve({ready:true,streaming:true})")
    assert button.inner_text() == "取消加载" and p.is_disabled("#voice")
    button.click()
    assert "已取消" in p.inner_text("#prepareStatus")
    button.click()
    p.evaluate("loads[2].resolve({ready:true,streaming:false})")
    p.wait_for_selector("#prepareStatus:text('已就绪')")
    p.evaluate("loads[1].resolve({ready:true,streaming:true})")
    assert "整句" in p.inner_text("#prepareStatus") and p.is_enabled("#learnStop")
    button.click()
    p.evaluate("copilot.close()")
    p.wait_for_function("()=>sealed.length===3")
    p.evaluate("loads[3].resolve({ready:true,streaming:true})")
    assert p.evaluate("""()=>new Set(loads.map(x=>x.key)).size===4 &&
      sealed[1]===loads[1].key && sealed[2]===loads[3].key &&
      !preparedVoices.has('zh') && !preparingVoice && typeof audioOptionsUsed==='undefined'""")


def test_long_stop_rejects_same_timbre_with_reordered_syllables(local_page):
    p, _ = local_page
    # Shared harmonics and half of the time positions match the stop phrase.
    # Blindly boosting weak bands used to accept both unrelated sequences.
    result = p.evaluate("""()=>{
      const rates=[240,570,1330,412,2850,750,498,1820,334,1580,415,1220,350,1910];
      const signal=shift=>Int16Array.from({length:18*1024},(_,i)=>{
        const n=Math.floor(i/1024),t=2*Math.PI*i/16000;
        if(n>=rates.length)return 0;
        const f=rates[(n%2===0?n+shift:n)%rates.length];
        const tone=Math.sin(296*t)+.5*Math.sin(592*t)+.4*Math.sin(888*t)+.2*Math.sin(1184*t);
        return 6200*(.7*tone+Math.sin(f*t)+.38*Math.sin(2*f*t));
      });
      const example=()=>stopSignal.example(signal(0));
      const words=stopSignal.pair(example(),example());
      const check=shift=>{
        const detect=stopSignal.detector(words),input=signal(shift);
        for(let i=0;i<input.length;i+=1024)if(detect(input.slice(i,i+1024)))return true;
        return false;
      };
      return [check(0),check(6),check(8)];
    }""")
    assert result == [True, False, False]


def test_voice_cancel_loading_without_server_ack_preserves_keyboard(local_page):
    p, _ = local_page
    _audio_sandbox(p)
    p.click("#askPhoto")
    p.fill("#promptText", "先检查再输出")
    p.click("#audioOptions summary")
    p.evaluate("""()=>{
      const original=api;
      api=(a,q)=>a==='voicePrepare'?new Promise(r=>window.complete=r):
        a==='voiceCancel'?Promise.reject(Error('offline')):original(a,q);
    }""")
    p.click("#prepareVoice")
    p.click("#prepareVoice")
    p.wait_for_selector("#prepareStatus:text('未确认停止')")
    p.evaluate("complete({ready:true})")
    assert "未确认停止" in p.inner_text("#prepareStatus")
    assert p.input_value("#promptText") == "先检查再输出" and p.is_enabled("#voice")
    assert p.is_disabled("#execute") and not p.is_visible("#prepareElapsed")


def test_sync_failed_sample_stays_blocked_until_same_pair_recovers(local_page):
    p, folder = local_page
    _start_sync_preview(p, folder)
    p.click("#syncEdit")
    p.wait_for_selector("#applySync:enabled")
    p.evaluate("""() => {
        const original = window.fetch;
        window.badSample = Number(document.querySelector('#syncStrip button:last-child').dataset.index);
        window.fetch = async (url, args) => {
            if (url === '/studio/preview') {
                const data = JSON.parse(args.body);
                if (data.indices[0] === badSample && data.value.exposure)
                    return new Response('unavailable', {status:503});
            }
            return original(url, args);
        };
    }""")
    p.click("#syncStrip button:last-child")
    p.wait_for_selector("#retrySync:visible")
    assert p.is_disabled("#applySync")
    p.click("#syncStrip button:first-child")
    p.wait_for_function("()=>syncBatch.previewReady")
    assert p.is_disabled("#applySync"), "Switching to another sample bypassed a failed decode"
    assert "请先重试样片" in p.inner_text("#applySync")
    assert p.is_visible("#retrySync") and p.is_visible("#syncFailed")
    assert p.evaluate("job.revision === 0 && !job.recentExport")
    p.click("#retrySync")
    p.wait_for_selector("#syncRetrySample:enabled")
    assert p.is_disabled("#applySync")
    p.evaluate("badSample = -1")
    p.focus("#syncRetrySample")
    p.keyboard.press("Enter")
    p.wait_for_selector("#applySync:enabled")
    assert not p.is_visible("#syncFailed")
    assert p.evaluate(
        "document.activeElement===document.querySelector('#syncStrip [aria-pressed=true]')"
    )
    assert "已查看" in p.inner_text("#syncViewed")
    p.click("#applySync")
    p.wait_for_function("()=>job.revision===1")
    assert p.evaluate("job.rows.every(r=>r.recipe.exposure===0.05)")
    p.click("#undo")
    p.wait_for_function("()=>job.revision===2")
    assert p.evaluate("job.rows.every(r=>!r.recipe.exposure)")


def test_stop_pair_is_invariant_to_enrollment_order(local_page):
    page, _ = local_page
    result = page.evaluate("""() => {
      const rates=[240,570,1330,412,2850,750,498,1820,334,1580,415,1220,350,1910];
      function take(weight,length=1024){
        return stopSignal.example(Int16Array.from({length:rates.length*length},(_,i)=>{
          const f=rates[Math.floor(i/length)],t=2*Math.PI*i/16000;
          const tone=Math.sin(296*t)+.5*Math.sin(592*t)+.4*Math.sin(888*t)+.2*Math.sin(1184*t);
          return 6200*(weight*tone+Math.sin(f*t)+.38*Math.sin(2*f*t));
        }));
      }
      function classify(a,b){
        try {return stopSignal.pair(a,b).map(w=>w.strict?'strict':'normal')}
        catch(e){if(!e.message.includes('差异'))throw e;return 'retry'}
      }
      const orders=(a,b)=>[classify(a,b),classify(b,a)];
      return [orders(take(.25),take(.7)),orders(take(.15),take(.1,696)),
              orders(take(.15),take(.1))];
    }""")
    assert result[0] == [["strict", "strict"]] * 2
    assert result[1] == ["retry", "retry"]
    assert result[2] == [["normal", "normal"]] * 2


def test_personal_stop_monotone_offers_localized_retry_and_retains_first_take(
    local_page, monkeypatch
):
    original = studio.command
    monkeypatch.setattr(
        studio,
        "command",
        lambda r: {"whisper": True} if r["action"] == "voiceLanguages" else original(r),
    )
    page = _acoustic_stop_page(local_page)
    for lang, phrase in [("zh", "关闭麦克风"), ("en", "Microphone off"), ("ja", "マイクを切って")]:
        page.select_option("#speechLanguage", lang)
        _capture_word(page, "learnStop", "monotone")
        hint = page.inner_text("#stopHelp")
        assert "声音变化太少" in hint and phrase in hint
        assert page.evaluate("!stopExamples.length && heard===0")
    _capture_word(page, "learnStop", "normal")
    _capture_word(page, "learnStop", "monotone")
    assert "已保留第一遍" in page.inner_text("#stopHelp")
    assert page.inner_text("#forgetStop") == "清除第一遍"
    assert page.evaluate("stopExamples.length===1 && document.activeElement.id==='learnStop'")
    page.click("#forgetStop")
    assert page.evaluate("!stopExamples.length && heard===0 && job.revision===0")
    assert page.input_value("#promptText") == "保留这段手写草稿"


def test_sync_multiple_broken_decodes_require_individual_recovery_and_fresh_consent(local_page):
    p, folder = local_page
    _start_sync_preview(p, folder)
    (folder / "05.jpg").unlink()
    p.click("#syncEdit")
    p.wait_for_function("()=>syncBatch?.previewReady")
    p.check("#acceptSkips")
    p.evaluate("""() => {
      const original = window.fetch;
      window.broken = true;
      window.fetch = async (url, args) => {
        if(url === '/studio/preview' && broken && JSON.parse(args.body).value.exposure)
          return new Response('not a jpeg', {headers:{'Content-Type':'image/jpeg'}});
        return original(url, args);
      };
    }""")
    for n in (1, 2):
        p.click(f"#syncStrip button:nth-child({n})")
        p.wait_for_function("n=>syncBatch.failed.size===n", arg=n)
        assert not p.is_checked("#acceptSkips") and p.is_disabled("#applySync")
        assert p.locator("#syncPair img[src]").count() == 0
    p.evaluate("broken=false")
    p.click("#syncRetrySample")
    p.wait_for_function("()=>syncBatch.previewReady && syncBatch.failed.size===1")
    assert p.is_disabled("#applySync") and p.is_visible("#syncFailed")
    p.click("#syncRetrySample")
    p.wait_for_function("()=>syncBatch.previewReady && !syncBatch.failed.size")
    assert p.is_disabled("#applySync") and not p.is_checked("#acceptSkips")
    p.check("#acceptSkips")
    assert p.is_enabled("#applySync")
    p.keyboard.press("Escape")
    p.wait_for_function("()=>!syncBatch")
    assert p.evaluate("job.revision===0 && !syncURLs.length && recipe.exposure===0.05")


def test_voice_verify_after_shortlist_needs_complete_command_and_new_confirmation(local_page):
    p, folder = local_page
    _count_conversation(p, folder)
    for text in (
        "暂缓核对成品",
        "核对成品以后再说",
        "和月正品",
        "never verify delivery",
        "verify delivery later",
        "納品確認は後で",
        "核对成品再选两张",
    ):
        p.evaluate("t=>hearAgain(t)", text)
        assert p.is_disabled("#execute") and p.is_visible("#countRecovery"), text
        assert p.evaluate("!translations && job.revision===0 && !job.recentExport")
    for text in ("请帮我核对成品。", "Verify delivery.", "納品確認をお願いします。"):
        p.evaluate("t=>hearAgain(t)", text)
        assert p.is_enabled("#execute") and "打开独立成品核对" in p.inner_text("#answer")
        assert p.is_hidden("#countRecovery")
        assert p.evaluate(
            "!activeCount() && !translations && job.revision===0 && !job.recentExport"
        )
    p.evaluate("hearAgain('納品確認をやめて')")
    assert p.is_disabled("#execute") and p.is_hidden("#countRecovery")
    assert p.evaluate("!voiceSession && !translations && job.revision===0")


def test_voice_count_switch_to_text_disarms_old_actions_and_keeps_keyboard_draft(local_page):
    p, folder = local_page
    _count_conversation(p, folder)
    p.evaluate("hearAgain('暂缓核对成品')")
    p.wait_for_selector("#leaveCount")
    p.evaluate("()=>{window.oldNumber=previewCount.onclick;window.oldExit=leaveCount.onclick}")
    p.fill("#recoveryCount", "7")
    p.focus("#leaveCount")
    p.keyboard.press("Enter")
    assert p.is_hidden("#countRecovery") and p.is_disabled("#execute")
    assert p.evaluate("!voiceSession && !inputTrack.enabled && !activeCount() && !playback")
    assert p.evaluate("document.activeElement.id==='promptText'")
    assert p.input_value("#promptText") == "挑十二张"
    assert p.evaluate("promptText.selectionEnd-promptText.selectionStart===promptText.value.length")
    p.keyboard.insert_text("核对成品")
    p.click("#interpret")
    p.evaluate("async()=>{await oldNumber();oldExit()}")
    assert p.is_enabled("#execute") and "打开独立成品核对" in p.inner_text("#answer")
    assert p.evaluate("!translations && !job.revision && !job.recentExport")


@pytest.mark.parametrize("kind", ["wedding", "sport"])
def test_event_study_is_scoped_to_the_sheet_and_exports_only_measures(local_page, kind):
    p, folder = local_page
    _open_sequence(p, folder)
    p.click("#fieldOpen")
    p.click("#eventDesk > summary")
    p.set_viewport_size({"width": 320, "height": 720})
    p.select_option("#eventKind", kind)
    p.click("#eventExample")
    p.click("#eventReview")
    p.click("#eventStudy summary")
    if kind == "wedding":
        assert p.locator("#studyStage").count() == 1
        p.select_option("#studyStage", "1")
    p.wait_for_selector("#studyMiss:enabled")
    p.press("#studyToggle", "Enter")
    p.wait_for_function("()=>studyToggle.getAttribute('aria-pressed')==='true'")
    p.click("#studyMiss")
    p.click("#studyRedo")
    p.click("#studyRedo")
    p.select_option("#studyFatigue", "4")
    p.press("#studyMiss", "ArrowRight")
    p.wait_for_selector("#studyMiss:enabled")
    assert p.get_attribute("#studyMiss", "aria-pressed") == "false"
    p.press("#studyMiss", "ArrowLeft")
    p.wait_for_selector("#studyMiss[aria-pressed=true]:enabled")
    p.evaluate("window.dispatchEvent(new Event('blur'))")
    assert p.get_attribute("#studyToggle", "aria-pressed") == "false"
    assert p.evaluate("fieldSheet.scrollWidth<=fieldSheet.clientWidth+1")
    with p.expect_download() as dl:
        p.click("#studyExport")
    raw = dl.value.path().read_text()
    report = json.loads(raw)
    assert report["kind"] == kind and len(report["stages"]) == 2
    assert report["candidates"] == 3
    assert all(s not in raw for s in ("W1", "LEAD", "预赛", "合影", "P1", "007", "待补"))
    entries = [s for s in report["stages"] if s["elapsedMs"]]
    assert len(entries) == 1
    stage = entries[0]
    assert stage["viewed"] == 2 and stage["revisits"] == 1
    assert stage["missed"] == 1 and stage["rework"] == 0 and stage["fatigue"] == 4
    p.fill("#eventLimit", "5")
    assert not p.locator("#eventStudy").count()
    assert p.evaluate("job.revision===0")


def test_event_study_decode_failure_does_not_count_as_seen(local_page):
    p, folder = local_page
    _open_sequence(p, folder)
    p.click("#fieldOpen")
    p.click("#eventDesk > summary")
    p.click("#eventExample")
    p.click("#eventReview")
    p.route("**/studio/large/**", lambda route: route.fulfill(status=200, body="bad"))
    p.click("#eventStudy summary")
    p.wait_for_selector("#studyNote:has-text('不可用')")
    assert p.is_disabled("#studyMiss")
    assert "0 / 1" in p.inner_text(".studyStats")
    p.unroute("**/studio/large/**")
    p.click("#eventStudy button:has-text('重新加载')")
    p.wait_for_selector("#studyMiss:enabled")
    assert "1 / 1" in p.inner_text(".studyStats")
    p.click("#fieldSheet [data-close]")
    p.wait_for_function("()=>!document.querySelector('#eventStudy')")



@pytest.mark.parametrize("rate", [16000, 44100, 48000])
def test_speech_brake_stops_playback_without_transcribing_or_confirming(local_page, rate):
    p, folder = local_page
    _open_sequence(p, folder)
    _audio_sandbox(p, rate)
    p.click("#askPhoto")
    p.click("#audioOptions summary")
    p.select_option("#talkMode", "brake")
    p.check("#readVoice")
    p.fill("#promptText", "挑十二张")
    p.evaluate("""()=>{
       const call=api;window.heard=0;
       api=(op,...args)=>{
          if(op==='hear'){ ++heard; return Promise.resolve({text:'挑一张'}); }
          return call(op,...args);
       }
    }""")
    p.click("#voice")
    p.wait_for_selector("#listening:text('正在听')")
    p.click("#interpret")
    p.wait_for_selector("#stopRead:enabled")
    assert "只检测声音" in p.inner_text("#echoState")
    p.evaluate("r=>batch(0,10,r/100)", rate)
    p.evaluate("r=>batch(.4,4,r/100)", rate)
    p.evaluate("r=>batch(0,22,r/100)", rate)
    assert p.is_enabled("#execute") and p.evaluate("!!playback && inputTrack.enabled")
    p.evaluate("""async r=>{
        for(let i=0; i<28 && voiceSession; i++)await sendFrame(.4,r/100);
    }""", rate)
    assert p.is_disabled("#execute")
    assert p.evaluate("!voiceSession && !playback && !inputTrack.enabled && heard===0 && !job.revision")
    assert "没有识别" in p.inner_text("#voiceNotice")
    assert p.input_value("#promptText") == "挑十二张"
    p.evaluate("lastSpeech.onend()")
    assert p.is_disabled("#execute") and p.is_hidden("#settings")


def test_speech_brake_missing_echo_pauses_until_output_ends(local_page):
    p, folder = local_page
    _open_sequence(p, folder)
    _audio_sandbox(p)
    p.evaluate("inputTrack.getSettings=()=>({})")
    p.click("#askPhoto")
    p.click("#audioOptions summary")
    p.select_option("#talkMode", "brake")
    p.check("#readVoice")
    p.fill("#promptText", "挑十二张")
    p.click("#voice")
    p.wait_for_selector("#listening:text('正在听')")
    p.click("#interpret")
    p.wait_for_selector("#stopRead:enabled")
    assert "暂停收音" in p.inner_text("#echoState")
    p.evaluate("()=>batch(.4,15)")
    assert p.evaluate("!!playback && !voiceSession.samples")
    p.keyboard.press("Escape")
    assert p.evaluate("!playback && !voiceSession && !inputTrack.enabled && !job.revision")


def test_stop_fragment_and_human_choice_in_interrupted_count(local_page):
    p, folder = local_page
    _count_conversation(p, folder)
    for s in ("おんせいていし", "録音ていし", "why 闭麦克风 lish", "关闭麦 fi 风", "turn the mic off"):
        assert p.evaluate("s=>spokenStop(s,true)", s)
    for s in ("一枚のマイク写真", "麦克风", "音声ていしせん", "ocean, wind sound", "one stop brighter"):
        assert not p.evaluate("s=>spokenStop(s)", s)
    p.evaluate("()=>hearAgain('不是十二章，是兩張。')")
    assert p.is_enabled("#execute") and "2 张" in p.inner_text("#answer")
    p.evaluate("()=>hearAgain('2枚、じゃなくて、七枚、にして。')")
    assert p.is_enabled("#execute") and "7 张" in p.inner_text("#answer")
    p.evaluate("()=>hearAgain('Verify delivery instead.')")
    assert p.is_disabled("#execute")
    p.locator("#countChoices button").first.click()
    assert p.is_enabled("#execute") and "独立成品核对" in p.inner_text("#answer")
    p.evaluate("()=>hearAgain('why 闭麦克风 lish')")
    assert p.is_disabled("#execute")
    assert p.evaluate("!voiceSession && !inputTrack.enabled && !translations && !job.revision")



def test_speech_brake_requires_silence_after_playback_tail(local_page):
    p, folder = local_page
    _open_sequence(p, folder)
    _audio_sandbox(p)
    p.click("#askPhoto")
    p.click("#audioOptions summary")
    p.select_option("#talkMode", "brake")
    p.check("#readVoice")
    p.fill("#promptText", "挑十二张")
    p.evaluate("""()=>{
        const prior=api;window.heard=0;
        api=(op,...args)=>{
          if(op==='hear'){heard++;return Promise.resolve({text:'挑一张'});}
          return prior(op,...args);
        };
    }""")
    p.click("#voice")
    p.wait_for_selector("#listening:text('正在听')")
    p.click("#interpret")
    p.wait_for_selector("#stopRead:enabled")
    p.evaluate("""async ()=>{
        await sendFrame(.5, 240);
        lastSpeech.onend();
        voiceSession.quietUntil=performance.now()-1;
        await batch(.4, 18);
        await batch(0, 14);
    }""")
    assert p.evaluate("heard===0 && !playback && voiceSession.tailSilence===null")
    assert p.is_enabled("#execute") and "12 张" in p.inner_text("#answer")
    p.evaluate("async()=>{await batch(.4, 12);await batch(0,14)}")
    assert p.evaluate("heard>0 && job.revision===0")
    p.keyboard.press("Escape")


def _open_wildlife(p, folder, count=5):
    _open_sequence(p, folder)
    for _ in range(count - 1):
        p.keyboard.press("Shift+ArrowRight")
    p.click("#fieldOpen")
    p.click("#wildDesk > summary")
    if count > 1:
        p.wait_for_selector("#wildView canvas")
        assert p.inner_text("#wildIndex") == f"1 / {count}"


def test_wildlife_track_occlusion_separate_merge_and_revert(local_page):
    p, folder = local_page
    _open_wildlife(p, folder)
    for i, mark in enumerate(("enter", "covered", "seen", "exit", "enter")):
        if i:
            p.press("#wildView canvas", "ArrowRight")
        p.click(f"#wildActions [data-track={mark}]:enabled")
    assert p.locator("#wildSegments button").count() == 2
    assert "1–4 帧" in p.inner_text("#wildSegments")
    assert "遮挡 1 帧" in p.locator("#wildSegments button").first.get_attribute("title")
    p.click("#wildJoin")
    assert "1–5 帧" in p.inner_text("#wildSegments")
    p.click("#wildDivide")
    assert "共 2 段" in p.inner_text("#wildStatus")
    p.click("#wildUndo")
    assert "共 1 段" in p.inner_text("#wildStatus")
    p.click("#wildUndo")
    assert "共 2 段" in p.inner_text("#wildStatus")
    p.click("#wildSegments button:first-child")
    p.wait_for_selector("#wildActions [data-track=enter][aria-pressed=true]:enabled")
    assert p.is_disabled("#wildPrev")
    p.click("#wildDesk > summary")
    p.click("#wildDesk > summary")
    p.wait_for_selector("#wildView canvas")
    assert "共 2 段" in p.inner_text("#wildStatus")
    p.click("#fieldSheet [data-close]")
    p.wait_for_function("()=>wildWork.hidden && !wildStrip.childElementCount")
    assert p.evaluate("!job.revision && chosen.size===5")


def _wild_points(p):
    p.click("#wildDetail summary")
    p.wait_for_selector("#wildCrops canvas")
    for x, y in ((0.08, 0.35), (0.88, 0.4), (0.24, 0.3), (0.75, 0.27), (0.55, 0.8)):
        c = p.locator("#wildView canvas")
        size = c.bounding_box()
        c.click(position={"x": size["width"] * x, "y": size["height"] * y})


def test_wildlife_loupes_tracks_scale_points_and_resets_conclusions(local_page):
    p, folder = local_page
    Image.linear_gradient("L").resize((640, 400)).save(folder / "00.jpg")
    _open_wildlife(p, folder)
    _wild_points(p)
    assert "三个局部" in p.inner_text("#wildMeasure")
    assert p.locator("#wildVerdicts button:enabled").count() == 3
    samples = p.eval_on_selector_all(
        "#wildCrops canvas",
        "els=>els.map(c=>c.getContext('2d').getImageData(48,48,1,1).data[0])",
    )
    assert samples[2] > samples[0] > samples[1] > 0
    first = p.locator("#wildVerdicts button").first
    first.click()
    assert first.get_attribute("aria-pressed") == "true"
    p.click("#wildPoints button:nth-child(3)")
    p.keyboard.press("Shift+ArrowLeft")
    p.keyboard.press("Enter")
    assert first.get_attribute("aria-pressed") == "false"
    assert p.inner_text("#wildIndex") == "1 / 5"
    p.click("#wildUndo")
    assert first.get_attribute("aria-pressed") == "true"
    p.click("[data-track=covered]")
    assert first.is_disabled() and first.get_attribute("aria-pressed") == "false"
    p.click("#wildNext")
    p.wait_for_selector("#wildView canvas")
    assert "先标出" in p.inner_text("#wildMeasure") and first.is_disabled()
    assert p.evaluate("job.revision===0")


def test_wildlife_small_target_unavailable_preview_and_stale_job(local_page):
    p, folder = local_page
    _open_wildlife(p, folder, 2)
    _wild_points(p)
    assert "小于 96" in p.inner_text("#wildMeasure")
    assert p.locator("#wildVerdicts button:enabled").count() == 0
    p.route("**/studio/large/**", lambda route: route.fulfill(status=200, body="bad"))
    p.click("#wildNext")
    p.wait_for_selector("#wildStatus:has-text('不可用')")
    assert p.locator("#wildActions button:enabled").count() == 0
    assert p.locator("#wildVerdicts button:enabled").count() == 0
    p.unroute("**/studio/large/**")
    p.click("#wildView button")
    p.wait_for_selector("#wildView canvas")
    p.evaluate("job.revision++")
    p.click("[data-track=enter]")
    assert p.is_hidden("#wildWork") and "项目已变化" in p.inner_text("#wildIntro")


def test_wildlife_empty_selection_explains_how_to_start(local_page):
    p, folder = local_page
    _open_wildlife(p, folder, 1)
    p.wait_for_selector("#wildIntro:has-text('回图库')")
    assert p.is_hidden("#wildWork") and p.evaluate("job.revision===0")


def test_wildlife_public_output_does_not_leak_private_settings(local_page):
    p, folder = local_page
    _open_sequence(p, folder)
    p.click("#detailView")
    p.click("#exportEdit")
    p.fill("#credit", "DemoPark")
    p.check("#keepGPS")
    p.select_option("#wildPolicy", "sensitive")
    assert not p.is_checked("#keepGPS") and p.is_disabled("#keepGPS")
    assert p.is_disabled("#credit") and "随机编号" in p.inner_text("#outputSummary")
    p.select_option("#format", "PNG")
    assert p.is_disabled("#keepGPS") and p.is_disabled("#credit")
    p.select_option("#format", "JPEG")
    p.fill("#secondSide", "80")
    p.click("#writeOut")
    p.wait_for_selector("#destination:has-text('已输出两套')")
    assert p.is_disabled("#keepGPS") and p.is_disabled("#credit")
    assert "00.jpg" not in p.inner_text("#variantPaths")
    assert p.evaluate("job.recentExport.count===1")
    p.select_option("#wildPolicy", "off")
    assert p.is_enabled("#credit") and p.input_value("#credit") == "DemoPark"
    assert not p.is_checked("#keepGPS")
    p.click("#renderOut [data-close]")


def test_whole_phrase_skips_captions_but_stop_and_escape_still_cancel(local_page):
    p, folder = local_page
    _open_sequence(p, folder)
    _audio_sandbox(p)
    p.click("#askPhoto")
    p.click("#audioOptions summary")
    p.check("#wholePhrase")
    p.evaluate("""()=>{
        const prior=api;
        window.requests=[];
        api=(op,...args)=>{
          if (op==='hear'){
            requests.push(!!args[0].partial);
            return Promise.resolve({text:'关闭麦克风'});
          }
          return prior(op,...args);
        }
    }""")
    p.click("#voice")
    p.wait_for_selector("#listening:has-text('整句识别')")
    assert p.is_disabled("#wholePhrase")
    p.evaluate("()=>batch(.4,40)")
    assert p.evaluate("!requests.length")
    p.evaluate("async()=>{for(let i=0;i<15 && voiceSession;i++)await sendFrame(0)}")
    assert p.evaluate("!voiceSession && !job.revision && !inputTrack.enabled && !playback")
    assert p.evaluate("requests") == [False]
    assert p.is_disabled("#execute") and p.is_enabled("#wholePhrase")
    p.click("#voice")
    p.wait_for_selector("#listening:has-text('整句识别')")
    p.evaluate("()=>batch(.4,40)")
    p.keyboard.press("Escape")
    assert p.evaluate("!voiceSession && requests.length===1 && !job.revision")


def test_motion_air_shake_counterexample_and_stage_light_are_per_frame(local_page):
    p, folder = local_page
    _open_wildlife(p, folder, 3)
    p.click("#wildNext")
    p.wait_for_selector("#wildView canvas")
    p.click("#motionCompare summary")
    p.wait_for_selector("#motionLight:has-text('预览平均亮度差')")
    assert p.locator(".motionFrame").count() == 3
    assert p.locator(".motionFrame small:has-text('RGB')").count() == 3
    p.click("#motionNotes button:has-text('空气扰动')")
    p.click("#motionNotes button:has-text('手震')")
    p.locator(".motionFrame button:has-text('设为反例')").last.click()
    assert p.locator("#motionCompare #motionStatus").is_visible()
    assert "反例为第 3 帧" in p.inner_text("#motionStatus")
    assert not p.text_content("#motionRegionStatus")
    p.click("#motionNotes button:has-text('难判断')")
    assert "反例" not in p.inner_text("#motionStatus")
    assert "手震" not in p.inner_text("#motionStatus")
    p.click("#wildUndo")
    assert "反例为第 3 帧" in p.inner_text("#motionStatus")
    for label in ("追光", "疑似频闪", "动作峰值", "保留创作光色"):
        p.click(f"#motionNotes button:has-text('{label}')")
    assert "保留创作光色" in p.inner_text("#motionStatus")
    p.click(".motionFrame button[aria-label='查看第 3 帧']")
    p.wait_for_selector("#wildView canvas")
    assert "尚未标记" in p.inner_text("#motionStatus")
    p.click("#wildPrev")
    p.wait_for_selector("#motionStatus:has-text('保留创作光色')")
    assert "手震" in p.inner_text("#motionStatus")
    assert p.evaluate("job.revision===0 && chosen.size===3")
    p.click("#fieldSheet [data-close]")
    p.wait_for_function("()=>!motionNeighbors.childElementCount && !motionStatus.textContent")


def test_motion_neighbor_decode_failure_never_suggests_a_lighting_verdict(local_page):
    p, folder = local_page
    _open_wildlife(p, folder, 2)
    p.route("**/studio/large/**/1", lambda r: r.fulfill(status=200, body="bad"))
    p.click("#motionCompare summary")
    p.wait_for_selector(".motionFrame small:has-text('预览不可用')")
    p.click("#motionNotes button:has-text('手震')")
    assert p.is_disabled(".motionFrame button:has-text('设为反例')")
    assert "暂不计算" in p.inner_text("#motionLight")
    p.unroute("**/studio/large/**/1")
    p.click("#motionRetry")
    p.wait_for_selector("#motionLight:has-text('预览平均亮度差')")
    p.click(".motionFrame button:has-text('设为反例')")
    assert "第 2 帧" in p.inner_text("#motionStatus")
    assert p.evaluate("job.revision===0")


def _open_cast(p, folder, mode="stage"):
    _open_sequence(p, folder)
    p.keyboard.press("Shift+ArrowRight")
    p.keyboard.press("Shift+ArrowRight")
    p.click("#fieldOpen")
    p.click("#castDesk > summary")
    if mode != "stage":
        p.select_option("#castMode", mode)
    p.wait_for_selector("#castNow:has-text('尚未记录')")


def test_cast_same_role_in_different_show_act_or_cue_does_not_count(local_page):
    p, folder = local_page
    _open_cast(p, folder)
    p.click("#castRoles button:first-child")
    p.click("#castNeed")
    p.click("#castRoles button:first-child")
    p.click("#castNeed")
    assert "无需重复" in p.inner_text("#castNote")
    for control in ("castAct", "castShow"):
        p.fill("#" + control, "2")
        p.click("#castMatch")
        assert "缺少 1 组" in p.inner_text("#castReport")
        p.fill("#" + control, "1")
        p.click("#castMatch")
        assert "先移除" in p.inner_text("#castNote")
        p.click("#castRemove")
        p.wait_for_selector("#castMatch:enabled")
        p.click("#castRoles button:first-child")
    p.select_option("#castCue", "谢幕")
    p.click("#castMatch")
    assert "缺少 1 组" in p.inner_text("#castReport")
    p.click("#castNext")
    p.wait_for_selector("#castMatch:enabled")
    p.select_option("#castCue", "亮相")
    p.click("#castRoles button:first-child")
    p.click("#castMatch")
    assert "缺少 0 组" in p.inner_text("#castReport")
    p.click("#castReport button:has-text('移除必拍')")
    assert "必拍 0 组" in p.inner_text("#castReport")
    p.click("#castUndo")
    assert "必拍 1 组" in p.inner_text("#castReport")
    assert p.evaluate("job.revision===0 && chosen.size===3")


def test_cast_family_requires_one_frame_and_drops_roles_after_close(local_page):
    p, folder = local_page
    _open_cast(p, folder, "family")
    p.set_viewport_size({"width": 320, "height": 800})
    first, last = p.locator("#castRoles button").first, p.locator("#castRoles button").last
    first.click()
    last.click()
    p.click("#castNeed")
    p.click("#castMatch")
    assert "请先选择" in p.inner_text("#castNote")
    first.click()
    p.click("#castMatch")
    p.click("#castNext")
    p.wait_for_selector("#castMatch:enabled")
    last.click()
    p.click("#castMatch")
    assert "缺少 1 组" in p.inner_text("#castReport")
    first.click()
    p.click("#castMatch")
    assert "1 张同框" in p.inner_text("#castReport")
    assert p.evaluate("fieldSheet.scrollWidth<=fieldSheet.clientWidth+1 && job.revision===0")
    p.select_option("#castMode", "stage")
    assert "必拍 0 组" in p.inner_text("#castReport")
    p.select_option("#castMode", "family")
    assert "1 张同框" in p.inner_text("#castReport")
    p.click("#fieldSheet [data-close]")
    p.wait_for_function("()=>!castReport.childElementCount && !castRoles.childElementCount")
    p.click("#fieldOpen")
    p.click("#castDesk > summary")
    p.wait_for_selector("#castReport:has-text('必拍 0 组')")
    assert p.evaluate("job.revision===0")


def test_cast_look_preserves_changes_of_set_and_undoes_manual_cut(local_page):
    p, folder = local_page
    _open_cast(p, folder, "look")
    p.fill("#lookMakeup", "0")
    p.click("#lookSave")
    assert "造型编号" in p.inner_text("#castNote")
    p.fill("#lookMakeup", "1")
    p.click("#lookSave")
    p.click("#castNext")
    p.fill("#lookSet", "2")
    p.click("#lookSave")
    assert "共 1 段" in p.inner_text("#castReport")
    assert "2 种背景" in p.inner_text("#castReport")
    p.click("#lookCut")
    assert "共 2 段" in p.inner_text("#castReport")
    p.click("#castUndo")
    assert "共 1 段" in p.inner_text("#castReport")
    p.fill("#lookMakeup", "2")
    p.click("#lookSave")
    assert "共 2 段" in p.inner_text("#castReport")
    p.click("#castNext")
    p.fill("#lookOutfit", "2")
    p.click("#lookSave")
    assert "共 3 段" in p.inner_text("#castReport")
    assert p.evaluate("job.revision===0")


def test_cast_cannot_record_unavailable_or_stale_photos(local_page):
    p, folder = local_page
    p.route("**/studio/large/**/1", lambda r: r.fulfill(status=200, body="bad"))
    _open_cast(p, folder)
    p.click("#castNext")
    p.wait_for_selector("#castRetry")
    assert p.is_disabled("#castMatch")
    p.unroute("**/studio/large/**/1")
    p.click("#castRetry")
    p.wait_for_selector("#castMatch:enabled")
    p.evaluate("job.revision++")
    p.click("#castMatch")
    assert p.is_hidden("#castWork") and "项目已变化" in p.inner_text("#castIntro")


def test_night_variable_mode_uses_previous_end_and_clears_invalid_evidence(local_page):
    p, folder = local_page
    for n in range(2):
        tags = Image.Exif()
        tags[42033] = "Demo"
        tags[37386] = 28
        tags[33434] = 8 if n == 0 else 9
        tags[274] = 1
        tags[36867] = f"2024:07:12 20:01:{n*20:02}"
        image = Image.new("RGB", (160, 160))
        image.putpixel((80, 48), (255, 255, 255))
        image.save(folder / f"{n:02}.jpg", exif=tags, quality=100)
    _open_sequence(p, folder)
    p.keyboard.press("Shift+ArrowRight")
    p.click("#nightOpen")
    p.select_option("#nightSelect", "0")
    p.select_option("#nightRole", "light")
    p.click("#nightNext")
    p.select_option("#nightRole", "light")
    p.select_option("#nightMode", "trail")
    p.check("#nightVariable")
    assert p.is_disabled("#nightInterval")
    assert p.locator("#nightVariable").bounding_box()["height"] <= 20
    assert p.locator("label:has(#nightVariable)").bounding_box()["height"] >= 44
    p.click("#nightRun")
    assert p.is_disabled("#nightSave") and p.evaluate("!nightIdle.checkValidity()")
    p.fill("#nightIdle", "10")
    p.click("#nightRun")
    p.wait_for_selector("#nightTiming:has-text('曝光空档 12 秒')")
    assert "中断风险" in p.inner_text("#nightTiming")
    assert "约缺" not in p.inner_text("#nightMatch")
    p.click("#nightDetail summary")
    p.select_option("#nightBase", "0")
    p.click("#nightInspect")
    p.wait_for_selector("#nightPatches:has-text('固定亮点候选')")
    p.fill("#nightIdle", "12")
    assert p.is_disabled("#nightSave")
    assert not p.inner_text("#nightTiming") and not p.inner_text("#nightPatches")
    p.click("#nightRun")
    p.wait_for_selector("#nightTiming:has-text('曝光空档 12 秒')")
    assert "中断风险" not in p.inner_text("#nightTiming")
    p.click("#nightSheet [data-close]")
    assert p.evaluate("job.revision===0")


def test_pano_bracket_alternatives_keep_original_ev_gaps_and_overlap(local_page):
    p, folder = local_page
    for n, ev in enumerate([-2, 0, 2, -2, 0]):
        tags = Image.Exif()
        tags[37380] = ev
        tags[42033] = "camera"
        tags[37386] = 28
        tags[36867] = f"2024:07:12 20:01:0{n}"
        Image.new("RGB", (192, 128), (n * 32, 11, 80)).save(folder / f"{n:02}.jpg", exif=tags)
    _open_sequence(p, folder)
    for _ in range(4):
        p.keyboard.press("Shift+ArrowRight")
    p.click("#sceneOpen")
    p.select_option("#sceneMode", "exposure")
    p.click("#sceneRun")
    p.click("#pano summary")
    p.check("#panoBracket")
    p.click("#panoBuild")
    p.click("#panoAlt summary")
    p.select_option("#panoAltCell", "1")
    p.select_option(".panoCheck select", "insufficient")
    p.check("#panoAltFrames input[value='3']")
    assert p.is_disabled("#panoAltUse")
    p.check("#panoAltFrames input[value='4']")
    assert p.is_disabled("#panoAltUse")
    p.check("#panoAltFrames input[value='2']")
    assert "跨组借用" in p.inner_text("#panoAltStatus")
    assert "原组缺 +2 EV" in p.inner_text("#panoAltStatus")
    p.click("#panoAltUse")
    assert "替代待核" in p.inner_text("#panoGrid")
    assert p.input_value(".panoCheck select") == "insufficient"
    p.select_option("#panoAltCell", "0")
    p.check("#panoAltFrames input[value='1']")
    p.check("#panoAltFrames input[value='2']")
    assert p.is_disabled("#panoAltUse") and "另一格" in p.inner_text("#panoAltStatus")
    cells = p.locator("#panoGrid button")
    cells.first.click()
    cells.nth(1).click()
    p.wait_for_selector("#panoUndo:enabled")
    assert "替代待核" in cells.first.inner_text()
    p.click("#panoUndo")
    p.wait_for_selector("#panoUndo:disabled")
    playwright.expect(cells.nth(1)).to_contain_text("替代待核")
    assert "替代待核" in cells.nth(1).inner_text()
    with p.expect_download() as capture:
        p.click("#panoSave")
    plan = json.loads(capture.value.path().read_text())
    assert plan["stage"] == "unmerged" and not plan["deliveryCount"]
    assert plan["edges"][0]["manual"] == "insufficient"
    replacement, = plan["replacements"]
    assert replacement["coverage"] == "recheck" and replacement["column"] == 2
    assert replacement["shared"] == [2] and not replacement["missing"]
    assert replacement["originalMissing"] == [2] and replacement["originalEdges"]
    assert replacement["frames"][0]["distances"][1]["deltaEV"] == 2
    p.select_option("#panoAltCell", "1")
    p.click("#panoAltReset")
    assert "替代待核" not in p.inner_text("#panoGrid")
    p.uncheck("#panoBracket")
    assert p.is_hidden("#panoAlt") and p.is_disabled("#panoSave")
    assert p.evaluate("job.revision===0")


def test_rail_estimates_split_by_magnification_and_unknown_step(local_page):
    p, folder = local_page
    _open_sequence(p, folder)
    for _ in range(3):
        p.keyboard.press("Shift+ArrowRight")
    p.click("#sceneOpen")
    p.select_option("#sceneReference", "0")
    p.click("#sceneRun")
    p.click("#railDesk summary")
    p.fill("#railStep", "0")
    p.click("#railSet")
    assert "请输入" in p.inner_text("#railStatus")
    p.fill("#railScale", "1.5")
    p.fill("#railStep", "50")
    p.click("#railSet")
    p.click("#railFlag")
    assert "0–50 μm" in p.inner_text("#railSummary")
    p.click("#sceneNext")
    p.wait_for_selector("#railStatus:has-text('当前帧 2')")
    p.click("#railFlag")
    assert "50–100 μm" in p.inner_text("#railSummary")
    p.click("#sceneNext")
    p.wait_for_selector("#railStatus:has-text('当前帧 3')")
    p.fill("#railScale", "2")
    p.fill("#railStep", "")
    p.click("#railSet")
    p.click("#railFlag")
    assert "50–100 μm" not in p.inner_text("#railSummary")
    p.set_viewport_size({"width": 320, "height": 760})
    assert p.evaluate("sceneSheet.scrollWidth<=sceneSheet.clientWidth+1")
    with p.expect_download() as d:
        p.click("#sceneDownload")
    segments = json.loads(d.value.path().read_bytes())["rail"]
    assert [s["scale"] for s in segments] == [1.5, 2]
    assert segments[0]["intervals"] == [
        {"frames": [0, 1], "estimateUm": [0, 50], "cause": "manual"}
    ]
    assert segments[1]["intervals"] == [{"frames": [2, 3], "estimateUm": None, "cause": "manual"}]
    assert p.evaluate("job.revision===0")


def test_product_lighting_and_menu_versions_reject_stale_original(local_page):
    p, folder = local_page
    _open_sequence(p, folder)
    p.click("#openBrief")
    p.click("#shotImport summary")
    p.select_option("#shotKind", "product")
    p.click("#shotExample")
    p.click("#shotPreview")
    p.click("#shotUse")
    p.wait_for_selector("#briefRows:has-text('暂缓')")
    p.click("#productBoard > summary")
    for n in range(1, 8):
        p.fill("#productPhoto", str(n))
        p.click("#productAdd")
    p.click("#seriesPanel summary")

    def assign(n, role, menu=None):
        p.select_option("#seriesPick", str(n))
        if menu is not None:
            p.select_option("#seriesType", "food")
            p.fill("#seriesDish", "甜点")
            p.fill("#seriesMenu", menu)
        p.select_option("#seriesRole", role)
        p.click("#seriesAssign")
        p.wait_for_selector("#seriesSave:enabled")

    for i, key in enumerate(("brightLeft", "darkLeft", "darkRight", "brightLeft")):
        assign(i, key)
    assert p.inner_text("#seriesStatus").endswith("补拍 右侧亮边")
    assert "替代 4" in p.inner_text("#seriesProof")
    assign(4, "base", "春")
    assign(5, "served", "春")
    assign(6, "served", "夏")
    assert p.locator("#seriesProof strong").all_text_contents() == [
        "边缘布光",
        "甜点 · 春",
        "甜点 · 夏",
    ]
    p.set_viewport_size({"width": 320, "height": 780})
    assert p.locator("#seriesPanel").evaluate("el=>el.scrollWidth<=el.clientWidth+1")
    with p.expect_download() as d:
        p.click("#seriesSave")
    data = json.loads(d.value.path().read_text())
    assert data["series"][0]["slots"][0]["alternates"] == [4]
    assert data["series"][2]["slots"][2]["first"] == 7
    assert str(folder) not in str(data)
    p.click("#productUndo")
    assert p.is_disabled("#seriesSave")
    p.click("#seriesCheck")
    p.wait_for_selector("#seriesSave:enabled")
    assert "夏" not in p.inner_text("#seriesProof")
    Image.new("RGB", (101, 91), "black").save(folder / "00.jpg")
    p.click("#seriesSave")
    p.wait_for_selector("#seriesStatus:has-text('变')")
    assert p.is_disabled("#seriesSave") and p.evaluate("job.revision===0")


def test_revisit_manual_control_day_night_and_switch(local_page):
    p, folder = local_page
    _open_site_board(p, folder)
    p.click("#siteAssign")
    for i in (0, 1):
        p.click(f"#briefPhotos button[data-photo='{i}']")
    p.click("#revisit summary")
    p.select_option("[aria-label=历史灯光]", "day")
    p.select_option("[aria-label=复拍灯光]", "night")
    p.click("#visitRun")
    p.wait_for_selector("#visitStatus:has-text('对齐不足')")
    assert p.is_disabled("#visitSave")
    canvases = p.locator("#visitImages canvas")
    for x, y in ((0.2, 0.2), (0.8, 0.2), (0.2, 0.8)):
        for n in (0, 1):
            c = canvases.nth(n)
            box = c.bounding_box()
            c.click(position={"x": box["width"] * x, "y": box["height"] * y})
    p.select_option("#visitMode", "window")
    first = canvases.first
    first.press("Enter")
    first.press("Shift+ArrowRight")
    first.press("Shift+ArrowDown")
    first.press("Enter")
    p.click("#visitRun")
    p.wait_for_selector("#visitStatus:has-text('手动对齐')", timeout=7000)
    p.select_option("#visitVerdict", "fixtures")
    p.set_viewport_size({"width": 320, "height": 760})
    assert p.locator("#revisit").evaluate("el=>el.scrollWidth<=el.clientWidth+1")
    with p.expect_download() as d:
        p.click("#visitSave")
    result = json.loads(d.value.path().read_text())
    assert result["lights"] == ["day", "night"] and len(result["controls"]) == 6
    assert result["review"] == "fixtures" and "书房" not in str(result)
    p.click("#visitUndo")
    assert p.is_disabled("#visitSave")
    p.click('#siteViews [data-site="1"]')
    assert not canvases.count() and p.evaluate("job.revision===0")


@pytest.mark.parametrize("change", ["split", "remove", "replace", "exclude"])
def test_composite_review_invalidates_old_layers_on_scope_change(local_page, change, stack_capacity):
    import runpy
    from pathlib import Path

    p, folder = local_page
    runpy.run_path(str(Path(__file__).with_name("test_studio_inspect.py")))["_layer_files"](folder)
    _open_sequence(p, folder)
    for _ in range(3):
        p.keyboard.press("Shift+ArrowRight")
    p.click("#sceneOpen")
    p.select_option("#sceneReference", "0")
    p.click("#sceneRun")
    p.click("#stackDesk summary")
    p.check("#stackConsent")
    p.click("#stackWrite")
    p.wait_for_selector("#stackAudit:has-text('源层已核对')")
    if change in ("remove", "replace"):
        source = folder / "03.jpg"
        if change == "remove":
            source.unlink()
        else:
            Image.new("RGB", (480, 360), "blue").save(source)
        p.evaluate("window.dispatchEvent(new Event('focus'))")
    else:
        p.click("#sceneNext")
        p.wait_for_selector("#sceneName:has-text('2 / 4')")
        if change == "split":
            p.click("#focusSplit")
        else:
            p.once("dialog", lambda d: d.accept())
            p.click("#sceneExclude")
    p.wait_for_selector("#stackAudit:has-text('成品待复核')", timeout=8000)
    assert p.is_hidden("#stackReturn") and p.is_hidden("#stackProof")
    assert p.is_disabled("#stackRepair") and not p.text_content("#stackLocation")


def test_color_proofs_untagged_jump_and_stale_download(local_page):
    from PIL import ImageCms

    p, folder = local_page
    icc = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
    for n in (0, 1):
        Image.new("RGB", (200, 120), (119 + 50 * n, 95, 86)).save(
            folder / f"{n:02}.jpg", icc_profile=icc
        )
    _open_sequence(p, folder)
    p.keyboard.press("Shift+ArrowRight")
    p.keyboard.press("Shift+ArrowRight")
    p.click("#cmd")
    p.fill("#command", "ICC")
    p.press("#command", "Enter")
    p.wait_for_selector("#colorDesk[open]")
    for i in (0, 1):
        p.select_option("#colorPick", str(i))
        p.select_option("#colorUse", "face")
        p.fill("#colorSubject", "2")
    p.select_option("#colorSource", "proxy")
    p.click("#colorRun")
    p.wait_for_selector("#colorSave:enabled", timeout=6500)
    assert "代理" in p.inner_text("#colorReport") and "跳变待复核" in p.inner_text("#colorReport")
    assert "未知" in p.inner_text("#colorReport")
    p.set_viewport_size({"width": 320, "height": 720})
    assert p.evaluate("colorDesk.scrollWidth<=colorDesk.clientWidth+1")
    with p.expect_download() as d:
        p.click("#colorSave")
    doc = json.loads(d.value.path().read_bytes())
    assert "overlay" not in str(doc) and str(folder) not in str(doc)
    assert doc["rows"][1]["faceDelta"]["flag"]
    p.fill("#colorOcclusion", "10")
    assert p.is_disabled("#colorSave")
    p.click("#colorRun")
    p.wait_for_selector("#colorSave:enabled")
    assert "跳变待复核" not in p.inner_text("#colorReport")
    Image.new("RGB", (102, 74), "red").save(folder / "01.jpg")
    p.click("#colorSave")
    p.wait_for_selector("#colorStatus:has-text('变')")
    assert p.is_disabled("#colorSave") and p.evaluate("!job.revision")
    p.keyboard.press("Escape")
    p.wait_for_selector("#compactCommands:focus")


def test_mask_branch_restore_rebuilds_preview_and_area(local_page):
    p, folder = local_page
    _open_sequence(p, folder)
    p.click("#detailView")
    p.click("#brush summary")
    p.select_option("#maskRegion", "skin")
    p.select_option("#maskTool", "dodge")
    p.click("#maskCenter")
    p.click("#maskVersions summary")
    p.click("#maskFork")
    p.select_option("#maskOp", "subtract")
    p.click("#maskCenter")
    p.press("#maskCenter", "Shift+ArrowRight")
    p.click("#maskFork")
    second = p.evaluate("JSON.stringify(recipe)")
    assert p.evaluate("recipe.masks[0].parts[0].x===0.55")
    p.select_option("#maskNode", "1")
    p.click("#maskRevert")
    assert p.evaluate("!recipe.masks[0].parts")
    p.select_option("#maskOp", "add")
    p.click("#maskCenter")
    p.click("#maskFork")
    assert "v3 ← v1" in p.inner_text("#maskNode")
    p.select_option("#maskNode", "2")
    p.click("#maskRevert")
    assert p.evaluate("JSON.stringify(recipe)") == second
    p.click("#layerOpen")
    p.select_option("#layerGroup", "skinArea")
    p.wait_for_selector("#layerNote:has-text('纹理高频')")
    p.keyboard.press("Escape")
    p.click("#maskUndo")
    assert p.evaluate("!recipe.masks[0].parts && job.revision===0")


def test_curve_controls_follow_draft_and_check_native_channels(local_page):
    p, folder = local_page
    _open_sequence(p, folder)
    p.click("#detailView")
    p.click("#curvePanel summary")
    p.fill("#curveValue2", "54000")
    p.press("#curveValue2", "Tab")
    assert p.input_value("#curveValue2") == "32768"
    p.fill("#curveValue1", "0")
    p.press("#curveValue1", "Tab")
    p.click("#curveRead")
    p.wait_for_selector("#curveNote:has-text('RGB 达上限')")
    assert "达下限" in p.inner_text("#curveNote")
    p.click("#curveClear")
    assert p.evaluate("!recipe.curve && !job.revision")


def test_draft_masks_pin_each_shape_before_rotation_and_recrop(local_page):
    p, folder = local_page
    _open_sequence(p, folder)
    p.click("#detailView")
    p.click("#brush summary")
    p.select_option("#maskTool", "dodge")
    p.click("#maskCenter")
    p.click("#turn")
    p.select_option("#aspect", "1:1")
    p.select_option("#maskOp", "subtract")
    p.click("#maskCenter")
    p.click("#flip")
    p.select_option("#aspect", "4:5")
    p.wait_for_selector("#editStatus:has-text('调整预览')")
    assert p.evaluate("recipe.masks[0].anchor") == {}
    assert p.evaluate("recipe.masks[0].parts[0].anchor") == {"rotate": 1, "aspect": "1:1"}
    p.click("#saveEdit")
    p.wait_for_function("()=>job.revision===1")
    assert p.evaluate("job.rows[0].recipe.masks[0].parts[0].anchor.aspect") == "1:1"


def test_sync_lock_cancel_keeps_drafts_and_skip_on_retry(local_page):
    p, folder = local_page
    _start_sync_preview(p, folder)
    p.click("#syncEdit")
    p.wait_for_selector("#applySync:enabled")
    other = p.evaluate("syncBatch.request.indices.find(i=>i!==active)")
    p.fill("#syncLockNumber", str(other + 1))
    p.click("#syncLock")
    p.wait_for_selector("#syncStats:has-text('已锁定 1 张')")
    p.click("#recipeSync [data-close]")
    assert p.evaluate("job.revision===0 && recipe.exposure===0.05")
    p.click("#syncEdit")
    assert not p.locator("#syncLocked button").count()
    p.fill("#syncLockNumber", str(other + 1))
    p.click("#syncLock")
    p.wait_for_selector("#syncStats:has-text('已锁定 1 张')")
    p.click("#applySync")
    p.wait_for_function("()=>job.revision===1")
    assert p.evaluate("i=>job.rows[i].recipe", other) == {}
    assert p.evaluate("job.rows.filter(r=>r.recipe.exposure===0.05).length") == 13


def test_softproof_local_print_profile_invalidated_on_switch(local_page):
    from pathlib import Path

    from PIL import ImageCms

    fixture = Path("/System/Library/ColorSync/Profiles/Generic CMYK Profile.icc")
    if not fixture.is_file():
        pytest.skip("CMYK fixture unavailable")
    p, folder = local_page
    profile = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
    Image.new("RGB", (300, 200), "orange").save(folder / "00.jpg", icc_profile=profile)
    _open_sequence(p, folder)
    p.keyboard.press("Shift+ArrowRight")
    p.click("#cmd")
    p.fill("#command", "色彩校样")
    p.press("#command", "Enter")
    p.click("#softDesk summary")
    assert p.is_disabled("#softRun")
    p.set_input_files(
        "#softICC",
        {"name": "screen.icc", "mimeType": "application/octet-stream", "buffer": profile},
    )
    p.click("#softRun")
    p.wait_for_selector("#softStatus:has-text('打印输出设备')")
    assert p.locator("#softImages img").count() == 0
    p.set_input_files("#softICC", fixture)
    p.click("#softRun")
    p.wait_for_selector("#softStatus:has-text('模拟纸白')")
    assert p.locator("#softImages img").count() == 2
    p.select_option("#colorPick", "1")
    assert p.locator("#softImages img").count() == 0
    p.click("#softRun")
    p.wait_for_selector("#softStatus:has-text('嵌入有效')")
    assert p.evaluate("job.revision===0")


def test_album_gutter_and_bleed_changes_invalidate_report(local_page):
    p, folder = local_page
    _open_sequence(p, folder)
    p.keyboard.press("Shift+ArrowRight")
    p.click("#cmd")
    p.fill("#command", "装订")
    p.press("#command", "Enter")
    p.wait_for_function("()=>albumPage.width>0")
    p.press("#albumPage", "Enter")
    p.press("#albumPage", "Shift+ArrowRight")
    p.press("#albumPage", "Shift+ArrowDown")
    p.press("#albumPage", "Enter")
    p.click("#albumRun")
    p.wait_for_selector("#albumReview:has-text('人脸靠中缝')")
    assert p.locator("#albumReview button:has-text('出血不足')").count() == 2
    p.fill("#albumActual", "3")
    assert p.is_disabled("#albumSave") and not p.inner_text("#albumReview")
    p.click("#albumRun")
    p.wait_for_selector("#albumReview:has-text('人脸靠中缝')")
    assert p.locator("#albumReview button:has-text('出血不足')").count() == 1
    p.set_viewport_size({"width": 320, "height": 800})
    assert p.evaluate("albumDesk.scrollWidth<=albumDesk.clientWidth+1")
    p.locator("#albumReview button").last.click()
    assert p.input_value("#albumActual") == "0"
    with p.expect_download() as d:
        p.click("#albumSave")
    report = json.loads(d.value.path().read_text())
    assert report["spreads"][0]["faces"][0]["risks"] == ["gutter"]
    assert str(folder) not in str(report)
    assert p.evaluate("job.revision===0")


def test_archive_from_commands_tamper_and_restore_from_home(local_page):
    p, folder = local_page
    disk = folder.parent / "archive"
    disk.mkdir()
    _open_sequence(p, folder)
    p.click("#cmd")
    p.fill("#command", "介质迁移")
    p.press("#command", "Enter")
    p.click("#archiveSave")
    p.wait_for_selector("#archiveStatus:has-text('请填写')")
    p.fill("#archivePath", str(disk))
    p.fill("#archiveRights", "仅私人保管")
    p.click("#archiveSave")
    p.fill("#archiveRights", "不公开")
    assert not p.is_visible("#archiveConfirm")
    p.click("#archiveSave")
    p.click("#archiveConfirm")
    p.wait_for_selector("#archiveStatus:has-text('已保存')")
    p.click("#archiveSpot")
    p.wait_for_selector("#archiveStatus:has-text('本次抽检')")
    p.set_viewport_size({"width": 320, "height": 760})
    assert p.evaluate("archiveDesk.scrollWidth <= archiveDesk.clientWidth+1")
    p.reload()
    p.click("#archiveHome")
    p.click("#archiveRestore")
    p.click("#archiveConfirm")
    p.wait_for_selector("#archiveDesk", state="hidden")
    p.wait_for_selector("#notice:has-text('已还原')")
    p.wait_for_selector("#frame0")
    next(disk.glob("*/input/00.jpg")).write_bytes(b"broken")
    p.reload()
    p.click("#archiveHome")
    p.click("#archiveCheck")
    p.wait_for_selector("#archiveStatus:has-text('已隔离')")
    assert p.is_disabled("#archiveRestore") and p.is_disabled("#archiveMove")
    assert "00.jpg" in p.text_content("#archiveHistory")


def test_agency_quota_region_undo_touch_and_offline_details(local_page, tmp_path):
    p, folder = local_page
    _open_sequence(p, folder)
    p.keyboard.press("Shift+ArrowRight")
    p.click("#exchangeOpen")
    p.select_option("#exchangeRole", "agency")
    p.fill("#pickQuota", "1")
    p.check("#compactPack")
    with p.expect_download() as pack:
        p.click("#exchangeCreate")
    site = tmp_path / "agency.html"
    pack.value.save_as(site)
    with p.expect_download() as part:
        p.click("#exchangeHistory button:has-text('保存细节')")
    detail = tmp_path / "detail.json"
    part.value.save_as(detail)
    guest = p.context.browser.new_page(viewport={"width": 320, "height": 740}, has_touch=True)
    try:
        guest.goto(site.as_uri())
        guest.set_default_timeout(4000)
        guest.context.set_offline(True)
        cards = guest.locator("article")
        a, b = cards.nth(0), cards.nth(1)
        a.get_by_role("textbox").fill("减淡")
        a.locator("select").select_option("keep")
        a.get_by_text("标注区域").tap()
        a.get_by_text("应用选区").tap()
        a.get_by_text("放大", exact=True).tap()
        detail_file = a.locator("input[type=file]")
        detail_file.set_input_files(
            {"name": "wrong.json", "mimeType": "application/json", "buffer": b"{}"}
        )
        a.get_by_text("细节文件不匹配").wait_for()
        assert a.get_by_text("细节文件不匹配").is_visible()
        detail_file.set_input_files(detail)
        a.get_by_text("细节已载入").wait_for()
        assert a.get_by_role("textbox").input_value() == "减淡"
        guest.get_by_text("逐张看", exact=True).tap()
        guest.get_by_text("下一张", exact=True).tap()
        assert b.is_visible() and not a.is_visible()
        b.locator("select").select_option("keep")
        assert guest.locator("header button").is_disabled()
        preview = guest.locator("#swapPreview")
        assert preview.locator("figcaption").all_text_contents() == [
            "第 1 张 · 转候补 1", "第 2 张 · 转入选"
        ]
        assert preview.locator("img").first.get_attribute("src") == a.locator("img").get_attribute("src")
        guest.keyboard.press("Escape")
        assert a.locator("select").input_value() == "keep"
        assert preview.is_hidden() and not b.locator("select").input_value()
        b.locator("select").select_option("keep")
        guest.get_by_text("确认换片").tap()
        assert b.locator("select").evaluate("e=>e===document.activeElement")
        assert a.locator("select").input_value() == "maybe"
        guest.get_by_text("撤销", exact=True).tap()
        assert a.locator("select").input_value() == "keep"
        b.locator("select").select_option("keep")
        guest.get_by_text("确认换片").tap()
        assert guest.evaluate("document.documentElement.scrollWidth<=320")
        with guest.expect_download() as output:
            guest.locator("header button").press("Enter")
        reply = tmp_path / "feedback.json"
        output.value.save_as(reply)
        first, second = json.loads(reply.read_text())["answers"]
        assert first["rank"] == 1 and second["vote"] == "keep"
        assert first["region"]["box"] == [0.25, 0.25, 0.75, 0.75]
    finally:
        guest.close()
    p.set_input_files("#exchangeFile", reply)
    p.wait_for_selector("#exchangeRows .reviewRegion")
    assert "候补顺序" in p.inner_text("#exchangeRows")
    for check in p.locator("#exchangeRows input[type=checkbox]").all():
        check.check()
    p.once("dialog", lambda d: d.accept())
    p.click("#exchangeAccept")
    p.wait_for_selector("#inboxHeading:has-text('2 条未解决')")
    p.locator("#inboxRows input").first.check()
    p.click("#inboxActions [data-mode=resolve]")
    p.wait_for_selector("#inboxHeading:has-text('1 条未解决')")
    p.click("#inboxUndo")
    p.wait_for_selector("#inboxHeading:has-text('2 条未解决')")


def test_dispatch_proof_confirmation_and_redacted_audit(local_page, tmp_path):
    p, folder = local_page
    _open_sequence(p, folder)
    p.set_default_timeout(9000)
    p.click("#cmd")
    p.fill("#command", "合同授权")
    p.press("#command", "Enter")
    p.fill("#dispatchName", "Private-001")
    p.fill("#dispatchExpiry", "2098-01-01T10:20")
    p.fill("#dispatchUntil", "2099-01-01T10:20")
    p.select_option("#dispatch-public", "allow")
    p.check("#output-social")
    p.click("#dispatchCreate")
    p.click("#dispatchYes")
    p.click("#dispatchProof")
    p.wait_for_selector("#dispatchStatus:has-text('请核对人像')")
    for name in ("person", "plate", "address"):
        p.select_option("#risk-" + name, "absent")
    p.click("#dispatchProof")
    p.wait_for_selector("#dispatchPair img")
    assert p.locator("#dispatchPair img").count() == 2
    p.select_option("#risk-person", "cover")
    assert p.is_disabled("#dispatchAccept") and p.locator("#dispatchPair img").count() == 0
    for field, value in zip(
        p.locator("#dispatchRisks input:visible").all(), ["10", "20", "50", "60"], strict=True
    ):
        field.fill(value)
    p.click("#dispatchProof")
    p.wait_for_selector("#dispatchPair img")
    p.set_viewport_size({"width": 320, "height": 810})
    assert p.evaluate("dispatchDesk.scrollWidth<=dispatchDesk.clientWidth+1")
    p.click("#dispatchAccept")
    p.click("#dispatchGenerate")
    p.click("#dispatchYes")
    p.wait_for_selector("#dispatchStatus:has-text('已核验')")
    p.select_option("#dispatchMode", "handoff")
    p.fill("#dispatchEvidence", "Private-Evidence")
    p.click("#dispatchRecord")
    p.click("#dispatchYes")
    p.wait_for_selector("#dispatchEvents:has-text('已交接')")
    assert "客户确认收件" not in p.inner_text("#dispatchEvents")
    p.select_option("#dispatchMode", "revoke")
    p.click("#dispatchRecord")
    p.click("#dispatchYes")
    p.wait_for_selector("#dispatchSummary:has-text('已收回')")
    with p.expect_download() as report:
        p.click("#dispatchAudit")
    file = tmp_path / "audit.json"
    report.value.save_as(file)
    doc = json.loads(file.read_text())
    assert doc["distributed"] == ["social"] and doc["withdrawalDraft"]
    assert "Private" not in file.read_text() and str(folder) not in file.read_text()


def test_personal_versions_compare_export_and_silence(local_page, tmp_path):
    p, folder = local_page
    _open_sequence(p, folder)
    p.set_default_timeout(6500)
    p.keyboard.press("Shift+ArrowRight")
    p.click("#tasteHub")
    p.click("#styleEditor summary")
    p.click("#styleRead")
    p.wait_for_selector("#style-detail:enabled")
    p.press("#style-detail", "End")
    p.click("#styleLab summary")
    p.wait_for_selector("#styleLabNote:has-text('已存')")
    p.click("#styleSnapshot")
    p.wait_for_selector("#styleLabNote:has-text('已存 1')")
    p.click("#styleAB")
    p.wait_for_selector("#styleMatch img")
    assert p.locator("#styleMatch img").count() == 2
    with p.expect_download() as download:
        p.click("#stylePortable")
    result = tmp_path / "personal.json"
    download.value.save_as(result)
    data = json.loads(result.read_text())
    assert set(data) == {"schema", "weights"} and data["weights"]["detail"] == 3
    p.click("#styleBaseline")
    assert p.input_value("#styleA") == p.input_value("#styleB") == "base"
    p.check("#askMute")
    p.click("#askSave")
    p.wait_for_function("()=>job.revision===2 && document.querySelector('#styleLab').open")
    assert p.is_checked("#askMute") and p.evaluate("job.rows.every(r=>!r.manual)")


def test_local_compound_visible_order_invalidated_and_selective_undo(local_page):
    p, folder = local_page
    p.set_default_timeout(11000)
    _open_sequence(p, folder)
    p.click("#askPhoto")
    p.fill("#promptText", "保留第2张；brighten it by 0.5 EV；書き出さない")
    p.click("#compoundDesk summary")
    p.click("#splitCommand")
    p.wait_for_selector("#stepChoices:has-text('曝光')")
    p.locator("#stepChoices input").first.check()
    p.evaluate("visible.reverse()")
    p.click("#stepAccept")
    p.wait_for_selector("#stepStatus:has-text('项目已变化')")
    assert p.evaluate("job.revision") == 0
    p.evaluate("visible.reverse()")
    p.click("#splitCommand")
    p.locator("#stepChoices input").first.check()
    p.click("#stepAccept")
    p.wait_for_function("()=>job.revision===1")
    assert p.evaluate("job.rows[1].manual=='keep' && !job.rows[1].recipe.exposure")
    p.click("#stepHistory")
    p.click("#stepChoices button:has-text('仅撤销这组')")
    p.wait_for_function("()=>job.revision===2")
    assert p.evaluate("!job.rows[1].manual")
    assert "云端音频未启用" in p.inner_text("#captureState")


def test_route_budget_task_override_only_text_and_no_fallback(local_page, monkeypatch):
    from pixcull import studio_assistant

    p, _ = local_page
    p.set_default_timeout(8500)
    probes = dict(studio_assistant.PROBES)
    prompts = []

    def local(cfg, value):
        if value in probes:
            return probes[value]
        prompts.append(value)
        return "delivery"

    monkeypatch.setattr(studio_assistant, "_query", local)
    p.click("#askPhoto")
    p.click("#setupModel")
    p.fill("#model", "test")
    p.fill("#endpoint", "https://provider.invalid/v1")
    p.fill("#secret", "synthetic")
    p.click("#testModel")
    p.click("#probeSend")
    p.wait_for_selector("#modelMode:text('个人模型')")
    p.click("#taskModel summary")
    p.select_option("#routeTask", "edit")
    p.select_option("#routeModel", "")
    assert "本机规则" in p.inner_text("#modelMode") and "个人模型" not in p.inner_text("#modelMode")
    p.fill("#promptText", "verificar entrega")
    p.click("#interpret")
    assert not prompts
    p.select_option("#routeTask", "deliver")
    p.wait_for_selector("#routeUsage:has-text('价格未知')")
    assert "verificar entrega" in p.inner_text("#routePreview")
    p.fill("#routeLimit", "512")
    p.fill("#routeReserve", "512")
    p.click("#routeApply")
    p.wait_for_selector("#routeUsage:has-text('0 / 512')")
    p.click("#interpret")
    p.wait_for_selector("#answer:text('打开独立成品核对')")
    p.wait_for_selector("#routeUsage:has-text('512 / 512')")
    p.click("#interpret")
    p.wait_for_selector("#answer:has-text('预留不足')")
    assert prompts == ["verificar entrega"]
    p.keyboard.press("Escape")
    p.wait_for_selector("#copilot", state="hidden")
    p.wait_for_function(
        "()=>!taskModel.open && !routePreview.textContent && !routeUsage.textContent"
    )
    assert not p.input_value("#routeLimit")


def test_paired_workflow_report_excludes_timeouts_and_restores_only_valid_pairs(
    local_page, tmp_path
):
    p, folder = local_page
    _open_sequence(p, folder)
    p.set_default_timeout(8500)
    p.click("#cmd")
    p.fill("#command", "摄影任务盲测")
    p.press("#command", "Enter")
    p.select_option("#pairedScene", "macro")
    p.select_option("#pairedOrder", "BA")
    p.fill("#pairA-seconds", "36")
    p.fill("#pairA-misses", "0")
    p.fill("#pairA-fatigue", "4")
    p.select_option("#pairB", "timeout")
    p.click("#pairedAdd")
    p.wait_for_selector("#pairedResult:has-text('有效 0 / 1')")
    assert "失败 1" in p.inner_text("#pairedResult")
    assert p.input_value("#pairedOrder") == "AB"
    with p.expect_download() as output:
        p.click("#pairedDownload")
    result = tmp_path / "pairs.json"
    output.value.save_as(result)
    assert json.loads(result.read_text())[0]["B"] == {"failure": "timeout"}
    p.set_input_files("#pairedFile", result)
    p.wait_for_selector("#pairedStatus:has-text('不可重复')")
    p.click("#pairedUndo")
    p.wait_for_selector("#pairedDownload:disabled")
    p.set_viewport_size({"width": 320, "height": 750})
    assert p.evaluate("pairedDesk.scrollWidth<=pairedDesk.clientWidth+1")


def test_archive_register_independent_workstation_and_wrong_reference(local_page, monkeypatch):
    p, folder = local_page
    disk = folder.parent / "cold"
    disk.mkdir()
    uid = studio.create("personal", folder)
    row = studio.command(
        {
            "id": uid,
            "revision": 0,
            "action": "archiveSave",
            "confirm": True,
            "rights": "个人保管",
            "destination": str(disk),
        }
    )
    p.click("#archiveHome")
    p.click("#archiveKey summary")
    p.click("#archiveSelect")
    assert p.evaluate("archiveReference.selectionEnd - archiveReference.selectionStart") == 64
    ref = p.input_value("#archiveReference")
    assert ref == row["content"]
    monkeypatch.setattr(studio, "_base", lambda: folder.parent / "new-workstation")
    p.reload()
    p.set_viewport_size({"width": 320, "height": 760})
    p.click("#archiveHome")
    p.click("#archiveImport summary")
    p.fill("#archiveMedia", row["path"])
    p.click("#archiveRegister")
    p.wait_for_selector("#archiveStatus:has-text('64 位')")
    p.fill("#archiveCode", "0" * 64)
    p.click("#archiveRegister")
    p.click("#archiveConfirm")
    p.wait_for_selector("#archiveStatus:has-text('不符')")
    assert not p.is_visible("#archiveRestore")
    p.fill("#archiveCode", ref)
    p.click("#archiveRegister")
    p.fill("#archiveMedia", row["path"] + "/")
    assert not p.is_visible("#archiveConfirm")
    p.click("#archiveRegister")
    assert p.evaluate("archiveDesk.scrollWidth <= archiveDesk.clientWidth + 1")
    p.click("#archiveConfirm")
    p.wait_for_selector("#archiveStatus:has-text('已完整核验并登记')")
    assert p.input_value("#archiveCode") == ""
    assert p.evaluate("document.activeElement.id") == "archiveList"
    p.click("#archiveRestore")
    p.click("#archiveConfirm")
    p.wait_for_selector("#notice:has-text('已还原')")
    p.wait_for_selector("#frame0")

def test_night_temperature_log_requires_unique_selection_and_fresh_preview(local_page):
    p, folder = local_page
    _open_sequence(p, folder)
    p.keyboard.press("Shift+ArrowRight")
    p.click("#nightOpen")
    p.wait_for_selector("#nightBody")
    p.set_viewport_size({"width":320,"height":780})
    p.select_option("#nightSelect", "0")
    p.fill("#nightTemp", "5")
    p.click("#nightLog summary")
    for sample, reason in (
        ("00.jpg\t1\n00.jpg\t2", "重复"),
        ("00.jpg\t4\n02.jpg\t8", "未匹配"),
        ("00.jpg\t-101", "温度"),
        ("00.jpg\tNaN", "温度"),
        ("00.jpg\t", "没有新读数"),
        ("00.jpg,12", "两列"),
    ):
        p.fill("#nightReadings", sample)
        p.click("#nightCheckLog")
        assert reason in p.inner_text("#nightLogStatus")
        assert p.is_disabled("#nightUseLog") and p.input_value("#nightTemp") == "5"
    p.fill("#nightReadings", "00.jpg\t−1.5\n01.jpg\t0")
    p.click("#nightCheckLog")
    assert p.locator("#nightChanges li").count() == 2
    assert p.evaluate("nightSheet.scrollWidth<=nightSheet.clientWidth+1")
    p.fill("#nightTemp", "6")
    assert p.is_disabled("#nightUseLog")
    p.click("#nightCheckLog")
    p.click("#nightUseLog")
    assert p.input_value("#nightTemp") == "-1.5" and p.is_disabled("#nightSave")
    p.click("#nightNext")
    assert p.input_value("#nightTemp") == "0"
    assert p.evaluate("job.revision===0")
    p.click("#nightRun")
    p.wait_for_selector("#nightSave:enabled")
    p.click("#nightSave")
    p.wait_for_function("()=>job.revision===1 && !nightSheet.open")
    assert not p.input_value("#nightReadings")
    p.click("#undo")
    p.wait_for_function("()=>job.revision===2")


def _garments(page, folder):
    from PIL import ImageDraw

    for i in range(5):
        frame = Image.new("RGB", (500, 360), "#aaaaaa")
        draw = ImageDraw.Draw(frame)
        for left, red in [(100, i in (0, 2)), (350, i in (1, 2))]:
            draw.rectangle((left - 24, 146, left + 73, 232), "#c72b17" if red else "#1f5fb8")
        frame.save(folder / f"{i:02}.jpg", quality=99)
    _open_sequence(page, folder)
    for _ in range(4):
        page.keyboard.press("Shift+ArrowRight")
    page.evaluate("""() => {
        const first = {meaningful:true,frontal:true,box:[.2,.2,.3,.38]};
        const second = {...first,box:[.7,.2,.8,.38]};
        job.rows.forEach((r,i)=>r.persons=i===3?[]:[{...first},{...second,frontal:i!==1}]);
        window.colorReads = [];
        const read=CanvasRenderingContext2D.prototype.getImageData;
        CanvasRenderingContext2D.prototype.getImageData=function(...args) {
          const result=read.call(this,...args);
          if(this.canvas.width===18 && this.canvas.height===12)colorReads.push(result.data);
          return result;
        };
    }""")
    page.click("#peopleOpen")
    page.click("#peopleStart")
    page.select_option("#peopleFocus", "1")
    page.locator("#peoplePhoto").press("PageUp")
    for _ in range(3):
        page.locator("#peoplePhoto").press("PageUp")
    page.wait_for_function(
        "()=>peoplePhoto.querySelector('img')?.naturalWidth && peopleFrame.textContent.startsWith('1 /')"
    )
    page.locator("#peopleDetected button").first.click()
    page.click("#peopleMove summary")
    assert page.evaluate("!colorReads.length")


def test_people_garment_skips_obstructed_reference_and_target_before_read(local_page):
    page, folder = local_page
    _garments(page, folder)
    # A small, low-confidence face is not an identification candidate, but
    # even one pixel adjacent to it must not contribute to a colour sample.
    page.evaluate("job.rows[0].persons.push({meaningful:false,box:[.325,.45,.38,.54]})")
    page.press("#peopleMoveFind", "Enter")
    assert "参考帧的取样区" in page.inner_text("#peopleMatchHint")
    assert page.evaluate("colorReads.length===0 && !peopleMatchTiles.childElementCount")
    page.press("#peopleFindClose", "Enter")
    page.evaluate("""()=>{
      job.rows[0].persons.pop();
      job.rows[1].persons.push({meaningful:false,box:[.72,.45,.78,.54]});
    }""")
    page.press("#peopleMoveFind", "Enter")
    page.wait_for_selector("#peopleMoveProgress", state="hidden")
    hint = page.inner_text("#peopleMatchHint")
    assert "1 张取样区重叠" in hint and "0 张待确认" in hint
    assert page.evaluate("colorReads.length===5 && !peopleMatchTiles.childElementCount")
    assert "已关联 1 / 5" in page.inner_text("#peopleCoverage")
    assert page.evaluate("colorReads.every(a=>a.every(v=>v===0)) && job.revision===0")
    assert page.locator("#peopleSkipped option").all_text_contents() == ["照片 #2"]
    page.press("#peopleCheckSkipped", "Enter")
    page.wait_for_function("()=>peoplePhoto.querySelector('img')?.naturalWidth")
    assert page.inner_text("#peopleFrame").startswith("2 /")
    assert page.evaluate("!peopleSkipped.options.length && document.activeElement === peoplePhoto")
    assert page.is_hidden("#peopleMatches") and page.is_hidden("#peopleMatch")
    assert "已关联 1 / 5" in page.inner_text("#peopleCoverage")
    assert page.evaluate("colorReads.length===5 && job.revision===0")


def test_people_garment_stops_on_hidden_and_never_resumes_without_consent(local_page):
    page, folder = local_page
    _garments(page, folder)
    page.evaluate("""()=>{
      const original=img;
      window.restoreImg=()=>{img=original;};
      img=()=>{const i=document.createElement('img'); window.pendingPhoto=i; return i;};
    }""")
    page.click("#peopleMoveFind")
    page.wait_for_selector("#peopleMoveProgress:visible")
    page.evaluate("""()=>{
      Object.defineProperty(document,"hidden",{value:true,configurable:true});
      document.dispatchEvent(new Event('visibilitychange'));
      restoreImg();
      delete document.hidden;
      document.dispatchEvent(new Event('visibilitychange'));
      pendingPhoto.dispatchEvent(new Event('load'));
    }""")
    assert page.evaluate("!pendingPhoto.onload && !pendingPhoto.onerror && colorReads.length===1")
    assert page.is_hidden("#peopleMatches") and page.is_hidden("#peopleMoveProgress")
    assert "已停止" in page.inner_text("#peopleStatus")
    assert page.evaluate("peopleMoveFind.getAttribute('aria-expanded')==='false'")
    page.click("#peopleMoveFind")
    page.click("#peopleMatchTiles button:enabled")
    page.wait_for_selector("#peopleLink:enabled")
    page.evaluate("""()=>{
      Object.defineProperty(document,'hidden',{value:true});
      document.dispatchEvent(new Event('visibilitychange'));
    }""")
    assert page.is_hidden("#peopleMatch") and page.is_disabled("#peopleLink")
    assert "已关联 1 / 5" in page.inner_text("#peopleCoverage")
    assert page.evaluate("job.revision===0")


def test_people_garment_rechecks_neighbours_at_confirmation(local_page):
    page, folder = local_page
    _garments(page, folder)
    page.click("#peopleMoveFind")
    page.click("#peopleMatchTiles button:enabled")
    page.wait_for_selector("#peopleLink:enabled")
    page.evaluate("job.rows[0].persons.push({meaningful:false,box:[.22,.45,.28,.54]})")
    page.press("#peopleLink", "Enter")
    assert "检测框已变化" in page.inner_text("#peopleStatus")
    assert "已关联 1 / 5" in page.inner_text("#peopleCoverage")
    assert page.evaluate("job.revision===0 && peopleLink.disabled")


def test_people_garment_opt_in_catches_moved_profile_but_not_uniform(local_page):
    page, folder = local_page
    _garments(page, folder)
    page.set_viewport_size({"width": 320, "height": 780})
    page.press("#peopleMoveFind", "Enter")
    page.wait_for_selector("#peopleMatchTiles button:enabled")
    summary = page.inner_text("#peopleMatchHint")
    assert "1 张待确认" in summary and "1 张相似或已占用" in summary
    assert "2 张证据不足" in summary
    assert "侧脸" in page.inner_text("#peopleMatchTiles")
    assert page.evaluate("colorReads.length>1 && colorReads.every(a=>a.every(v=>v===0))")
    assert page.evaluate("peopleSheet.scrollWidth<=peopleSheet.clientWidth+1")
    assert "已关联 1 / 5" in page.inner_text("#peopleCoverage")
    page.evaluate("window.tile=peopleMatchTiles.querySelector('canvas')")
    page.press("#peopleMatchTiles button", "Enter")
    page.wait_for_selector("#peopleLink:enabled")
    assert page.evaluate("tile.width===0 && !peopleMatchTiles.childElementCount")
    assert "衣着颜色相近" in page.inner_text("#peopleProposal")
    assert "已关联 1 / 5" in page.inner_text("#peopleCoverage")
    page.press("#peopleLink", "Enter")
    assert "已关联 2 / 5" in page.inner_text("#peopleCoverage")
    assert page.locator("#peopleDetected button").nth(1).get_attribute("aria-pressed") == "true"
    page.click("#peopleSplit")
    assert "共有 2 人，覆盖 2 张" in page.inner_text("#peopleCoverage")
    page.click("#peopleMerge")
    assert "共有 1 人，覆盖 2 张" in page.inner_text("#peopleCoverage")
    page.once("dialog", lambda dialog: dialog.accept())
    page.click("#peopleRevoke")
    assert page.is_hidden("#peopleMove") and page.is_disabled("#peopleUndo")
    assert not page.text_content("#peopleMatchHint") and page.evaluate("job.revision===0")


def test_people_garment_cancel_late_preview_and_changed_detection(local_page):
    p, folder = local_page
    _garments(p, folder)
    p.evaluate("""()=>{
      const original=img;
      window.restoreImg=()=>{img=original;};
      img=()=>{const i=document.createElement('img'); window.pendingPhoto=i; return i;};
    }""")
    p.click("#peopleMoveFind")
    p.wait_for_selector("#peopleMoveProgress:visible")
    p.once("dialog", lambda dialog: dialog.accept())
    p.click("#peopleRevoke")
    p.evaluate("""()=>{restoreImg();pendingPhoto.dispatchEvent(new Event('load'));}""")
    assert p.evaluate("!pendingPhoto.onload && !pendingPhoto.onerror && colorReads.length===1")
    assert p.is_hidden("#peopleMatches") and not p.locator("#peopleMatchTiles button").count()
    p.once("dialog", lambda dialog: dialog.accept())
    p.click("#peopleClear")
    p.click("#peopleStart")
    for _ in range(4):
        p.locator("#peoplePhoto").press("PageUp")
    p.wait_for_function("()=>peoplePhoto.querySelector('img')?.naturalWidth")
    p.locator("#peopleDetected button").first.click()
    p.click("#peopleMove summary")
    p.click("#peopleMoveFind")
    p.click("#peopleMatchTiles button:enabled")
    p.wait_for_selector("#peopleLink:enabled")
    p.evaluate("job.rows[1].persons[1].box=[.1,.2,.2,.3]")
    p.click("#peopleLink")
    assert "检测框已变化" in p.inner_text("#peopleStatus")
    assert "已关联 1 / 5" in p.inner_text("#peopleCoverage")
    assert p.evaluate("job.revision===0")


def test_journey_command_long_trip_paging_cover_undo_and_export(local_page):
    from datetime import datetime, timedelta

    from PIL.TiffImagePlugin import IFDRational

    p, folder = local_page
    p.set_default_timeout(14000)
    for i in range(30):
        tags = Image.Exif()
        at = datetime(2026, 5, 5, 23, 59, 58) + timedelta(seconds=i)
        tags.update(
            {
                36867: at.strftime("%Y:%m:%d %H:%M:%S"),
                42033: "test-body",
                37386: 50,
                37380: IFDRational([-2, 0, 2][i % 3], 1),
                36881: "+09:00",
            }
        )
        Image.new("RGB", (170, 120), (30, i * 6, 90)).save(folder / f"{i:02}.jpg", exif=tags)
    _open_sequence(p, folder)
    p.keyboard.press("Control+a")
    p.click("#cmd")
    p.fill("#command", "旅行合集")
    p.press("#command", "Enter")
    p.wait_for_selector("#journeySelection:has-text('30 张')")
    assert not p.is_visible("#journeyResults")
    p.select_option("#journeyZone", "0")
    p.click("#journeyRead")
    p.wait_for_selector("#routeState:has-text('10 张封面')")
    assert p.locator("#routeRows section").count() == 8
    assert "30 帧" in p.inner_text("#routeState")
    first = p.locator("#routeRows section").first
    assert first.locator("select").first.input_value() == "日间"
    p.set_viewport_size({"width": 320, "height": 760})
    assert p.evaluate("journeyDesk.scrollWidth<=journeyDesk.clientWidth+1")
    first.locator("input").first.fill("Wetlands")
    assert p.is_disabled("#routeSave")
    p.click("#journeyForward")
    assert p.locator("#routeRows section").count() == 2
    p.click("#journeyBack")
    assert first.locator("input").first.input_value() == "Wetlands"
    first.locator("button[data-route]").click()
    p.wait_for_selector("#routeSave:enabled")
    assert "2 / 2" in p.inner_text("#journeyRange")
    assert p.evaluate("document.activeElement.dataset.route==='0'")
    assert p.locator("#routeRows section").last.locator("input").first.input_value() == "Wetlands"
    last = p.locator("#routeRows section").first
    assert last.locator("select").last.input_value() == "28"
    last.locator("button").first.click()
    p.click("#journeyNext")
    p.wait_for_selector("#journeyPick:enabled")
    assert p.evaluate("journeyPreview.scrollWidth <= journeyPreview.clientWidth + 1")
    p.press("#journeyPick", "Enter")
    assert last.locator("select").last.input_value() == "29"
    p.click("#routeUndo")
    assert last.locator("select").last.input_value() == "28"
    with p.expect_download() as output:
        p.click("#routeSave")
    raw = output.value.path().read_text()
    groups = json.loads(raw)["groups"]
    assert len(groups) == 10 and groups[-1]["place"] == "Wetlands"
    assert sorted(i for g in groups for i in g["members"]) == list(range(30))
    assert "test-body" not in raw and ".jpg" not in raw and "+09:00" not in raw
    p.select_option("#journeyZone", "60")
    assert p.is_disabled("#routeSave")
    p.click("#journeyDesk [data-close]")
    p.wait_for_function("()=>sceneRoute.contains(routeEditor) && !routeRows.childElementCount")
    assert p.evaluate("job.revision===0")


def test_journey_stop_late_result_and_modified_sources_never_download(local_page):
    p, folder = local_page
    p.set_default_timeout(11000)
    _open_sequence(p, folder)
    p.keyboard.press("Shift+ArrowRight")
    p.click("#journeyOpen")
    p.evaluate("""() => {
        const real=api;
        api=(op,args)=>op==='journeyNext'?new Promise(resolve=>{
          window.deferredJourney=()=>{
            api=real;
            resolve({done:2,groups:[],stamp:'late',zoneCount:0,unknownZone:2});
          };
        }):real(op,args);
    }""")
    p.click("#journeyRead")
    p.wait_for_function("()=>!!window.deferredJourney")
    p.click("#journeyStop")
    p.evaluate("()=>deferredJourney()")
    assert p.is_hidden("#journeyResults")
    assert "已停止读取" in p.inner_text("#journeyStatus")
    p.click("#journeyRead")
    p.wait_for_selector("#routeSave:enabled")
    captures = []
    p.on("download", lambda item: captures.append(item))
    (folder / "01.jpg").unlink()
    p.click("#routeSave")
    p.wait_for_selector("#journeyStatus:has-text('已停止保存')")
    assert p.is_disabled("#routeSave") and not captures
    p.click("#journeyDesk [data-close]")
    p.click("#sceneOpen")
    p.select_option("#sceneMode", "exposure")
    assert p.evaluate("sceneRoute.contains(routeEditor) && !routeStart.hidden")


def _person_series(p, folder, *, output):
    for i, color in enumerate([(100, 80, 60), (102, 80, 62), (255, 255, 255), (32, 32, 32)]):
        Image.new("RGB", (300, 200), color).save(folder / f"{i:02}.jpg", quality=100)
    _open_sequence(p, folder)
    for _ in range(3):
        p.keyboard.press("Shift+ArrowRight")
    result = None
    if output:
        result = p.evaluate("""async () => {
            const result=await api('export',{indices:[0,1,2,3],kind:'PNG',side:168});
            job.recentExport=result.recentExport;
            return result;
        }""")
    p.click("#peopleOpen")
    p.click("#peopleManual")
    p.click("#peopleTone > summary")
    for i in reversed(range(4)):
        p.wait_for_function("()=>peoplePhoto.querySelector('img')?.naturalWidth")
        p.locator("#peoplePhoto").press("Enter")
        p.select_option("#peopleLight", label="黑白" if i == 3 else "日光")
        p.click("#peopleMeasure")
        if output:
            p.click("#peopleOutputCheck")
            p.wait_for_selector(".edgeLoupe summary")
        if i:
            p.click("#peoplePrev")
    p.click("#personSeries > summary")
    return result


def test_people_series_group_warning_loupe_and_replaced_output(local_page):
    from pathlib import Path

    p, folder = local_page
    result = _person_series(p, folder, output=True)
    p.wait_for_selector("#personSeriesCount:has-text('1 帧有提示')")
    assert p.locator("#personSeriesRows article").count() == 4
    titles = p.locator("#personSeriesRows h4").all_text_contents()
    assert len(titles) == 2 and "日光" in titles[0] and "组内中位数" in titles[0]
    assert "黑白" in titles[1] and "请固定参考" in titles[1]
    alert = p.locator("#personSeriesRows [data-attention] button")
    assert "#3" in alert.inner_text() and "边缘待查" in alert.inner_text()
    p.set_viewport_size({"width": 320, "height": 780})
    assert p.evaluate("peopleSheet.scrollWidth<=peopleSheet.clientWidth+1")
    p.fill("#personDelta", "")
    assert p.is_disabled("#personSeriesVerify") and not alert.count()
    p.fill("#personDelta", "16")
    p.click("#personSeriesFilter")
    assert p.locator("#personSeriesRows article").count() == 1
    assert p.locator("#personSeriesRows h4").count() == 1
    assert alert.locator("i").is_visible()
    p.click("#personSeriesVerify")
    p.wait_for_selector("#personSeriesMessage:has-text('4 张成品已逐张复核')")
    alert.click()
    p.wait_for_selector(".edgeLoupe[open] img[alt*='左上角']")
    assert p.inner_text("#peopleFrame").startswith("3 /")
    p.fill("#peopleReason", "保留白色轮廓")
    p.click("#peopleWaive")
    p.wait_for_selector("#peopleCheck:has-text('已豁免')")
    assert "保留白色轮廓" in p.inner_text("#personSeriesRows")
    changed = Path(result["directory"]) / result["mapping"]["02.jpg"]
    Image.new("RGB", (168, 112), "black").save(changed)
    p.click("#personSeriesVerify")
    p.wait_for_selector("#personSeriesMessage:has-text('#3 回读失败')")
    assert not alert.count() and "已豁免" not in p.inner_text("#peopleCheck")
    assert p.is_disabled("#peopleWaive")
    p.click("#peopleUndo")
    assert "已豁免" not in p.inner_text("#personSeriesRows")
    assert p.evaluate("job.revision===0")


def test_people_series_preview_changes_reference_and_clears(local_page):
    p, folder = local_page
    _person_series(p, folder, output=False)
    p.wait_for_function("() => personSeriesCount.textContent.length > 0")
    assert p.is_disabled("#personSeriesVerify")
    p.select_option("#personStage", "measurement")
    p.wait_for_selector("#personSeriesCount:has-text('4 / 4')")
    assert p.is_hidden("#personSeriesVerify")
    assert "组内中位数" in p.inner_text("#personSeriesRows")
    p.click("#peopleTonePin")
    assert "参考 #1" in p.inner_text("#personSeriesRows")
    p.select_option("#peopleLight", label="逆光")
    p.wait_for_selector("#personSeriesCount:has-text('3 / 4')")
    assert "参考 #1" not in p.inner_text("#personSeriesRows")
    p.click("#peopleUndo")
    p.wait_for_selector("#personSeriesCount:has-text('4 / 4')")
    p.once("dialog", lambda d: d.accept())
    p.click("#peopleClear")
    assert not p.inner_text("#personSeriesRows") and not p.inner_text("#personSeriesCount")
    assert p.input_value("#personStage") == "delivered"


def test_journey_paused_resume_uses_same_ticket_and_cancels_on_change(local_page, monkeypatch):
    from pixcull import studio_journey as journey

    p, folder = local_page
    _open_sequence(p, folder)
    p.keyboard.press("Shift+ArrowRight")
    monkeypatch.setattr(journey, "RAW_EXTS", {".jpg"})
    monkeypatch.setattr(journey, "_TOURS", {})
    pressure = iter([False, True, False, True])
    monkeypatch.setattr(journey.budget, "suspend_analysis", lambda _: next(pressure))
    p.click("#journeyOpen")
    p.fill("#journeyGap", "")
    p.click("#journeyRead")
    assert p.evaluate("journeyGap.validity.valueMissing") and not journey._TOURS
    p.fill("#journeyGap", "3")
    p.click("#journeyRead")
    p.wait_for_selector("#journeyStatus:has-text('已读 1 / 2')")
    assert len(journey._TOURS) == 1 and p.is_visible("#journeyStop")
    p.click("#journeyRead")
    p.wait_for_selector("#routeSave:enabled")
    assert not journey._TOURS
    p.once("dialog", lambda d: d.accept())
    p.click("#journeyRead")
    p.wait_for_selector("#journeyStatus:has-text('已读 0 / 2')")
    with p.expect_response(
        lambda r: r.request.method == "POST" and "journeyCancel" in (r.request.post_data or "")
    ):
        p.fill("#journeyGap", "2")
    assert not journey._TOURS and p.is_hidden("#journeyStop")
    assert p.is_hidden("#journeyResults") and p.evaluate("job.revision===0")


def test_people_series_stop_ignores_late_reply_and_changed_revision(local_page):
    p, folder = local_page
    _person_series(p, folder, output=True)
    p.wait_for_selector("#personSeriesVerify:enabled")
    p.evaluate("""()=>{
      const real=api;
      window.calls=0;
      api=(op,args)=>op==='outputTone'?new Promise((_,reject)=>{
        ++calls;
        window.fail=()=>reject(Error('已过期'));
      }):real(op,args);
    }""")
    p.click("#personSeriesVerify")
    p.wait_for_function("()=>calls===1")
    p.click("#personSeriesCancel")
    p.evaluate("()=>fail()")
    assert "已停止" in p.inner_text("#personSeriesMessage")
    assert p.locator("#personSeriesRows article").count() == 4
    p.click("#personSeriesVerify")
    p.wait_for_function("()=>calls===2")
    p.evaluate("()=>{job.revision++; fail()}")
    p.wait_for_selector("#peopleManual")
    assert not p.locator("#personSeriesRows article").count()
    assert p.evaluate("calls===2")


def _product_slate(p, folder):
    _open_sequence(p, folder)
    p.click("#openBrief")
    p.click("#shotImport summary")
    p.select_option("#shotKind", "product")
    p.fill(
        "#shotData",
        "SKU,色号,规格,角度,渠道\n0001,03,L,正面,详情页\n0001,03,L,背面,详情页\n0002,09,L,正面,详情页",
    )
    p.click("#shotPreview")
    p.click("#shotUse")
    p.click("#productBoard > summary")
    p.click("#productSegment > summary")
    p.click("#slatePanel > summary")


def test_product_slate_adjusts_both_boundaries_and_never_adopts_a_missing_scan(local_page):
    p, folder = local_page
    _product_slate(p, folder)
    p.fill("#slateInput", "1 2 ?\n3 4 ?\n5 6 0001")
    p.click("#slateCheck")
    p.wait_for_selector("#slateState:has-text('第 2 行漏扫')")
    assert not p.locator("#slateRows button").count()
    p.click("#productPreview")
    assert p.is_hidden("#productDecision")
    p.fill("#slateInput", "1 3 0001\n4 5 0002\n6 6 #换卡")
    p.click("#slateCheck")
    p.wait_for_selector("#slateState:has-text('2 段待逐一核对')")
    p.set_viewport_size({"width": 320, "height": 790})
    assert p.evaluate("briefSheet.scrollWidth<=briefSheet.clientWidth+1")
    rows = p.locator("#slateRows section")
    assert rows.count() == 3 and not rows.last.locator("button").count()
    rows.nth(1).locator("button").first.click()
    assert "选择货号 0002" in p.inner_text("#slateState")
    rows.first.locator("button").first.click()
    p.wait_for_selector("#productDecision")
    p.check("#productConfirm")
    rows.first.locator('[data-delta="-1"]').press("Enter")
    p.wait_for_selector("#slateState:has-text('已调整边界')")
    assert p.input_value("#slateInput").splitlines()[:2] == ["1 2 0001", "3 5 0002"]
    assert p.is_hidden("#productDecision") and not p.is_checked("#productConfirm")
    rows.first.locator("button").first.press("Enter")
    p.wait_for_selector("#productDecision")
    assert p.locator("#productRange figure").count() == 3
    assert p.evaluate("productFirst.readOnly && productLast.readOnly")
    p.check("#productConfirm")
    p.click("#productBind")
    p.wait_for_selector("#productStatus:has-text('已加入 2 张')")
    p.click("#productUndo")
    assert not p.locator("#productGrid img").count()
    p.click("#briefSheet [data-close]")
    p.wait_for_function("() => !slateInput.value")
    assert p.input_value("#slateInput") == "" and p.evaluate("job.revision===0")


def test_product_slate_rejects_deferred_reply_and_missing_thumbnail(local_page):
    p, folder = local_page
    _product_slate(p, folder)
    p.evaluate("""()=>{
      const real=api;
      api=async(op,args)=>{
        const orig=await real(op,args);
        if(op==='shotSlate')await new Promise(done=>window.finishSlate=()=>{api=real;done()});
        return orig;
      }
    }""")
    p.fill("#slateInput", "1 3 0001")
    p.click("#slateCheck")
    p.wait_for_function("()=>!!window.finishSlate")
    p.fill("#slateInput", "1 4 0001")
    p.evaluate("()=>finishSlate()")
    assert not p.locator("#slateRows section").count()
    p.click("#slateCheck")
    p.wait_for_selector("#slateRows button")
    p.route("**/studio/thumb/**", lambda route: route.abort())
    p.click("#slateRows button")
    p.wait_for_selector("#productStatus:has-text('预览不可用')")
    assert p.is_hidden("#productDecision") and p.is_disabled("#productBind")
    assert not p.locator("#productGrid img").count()


def test_product_transfer_keyboard_keeps_existing_images_and_undo_restores_both_rows(local_page):
    p, folder = local_page
    _product_slate(p, folder)
    p.click("#productSegment > summary")
    targets = p.locator("#productGrid button")
    for row, number in ((1, "3"), (0, "1")):
        targets.nth(row).press("Enter")
        p.fill("#productPhoto", number)
        p.press("#productAdd", "Enter")
    assert p.locator("#productGrid img").count() == 2
    p.press("#productTransfer > summary", "Enter")
    assert p.locator("#transferTarget option").count() == 1
    assert "背面" in p.inner_text("#transferTarget")
    assert p.input_value("#transferFrame") == "0"
    for method in ("move", "copy"):
        p.select_option("#transferMethod", method)
        p.press("#transferPreview", "Enter")
        p.wait_for_selector("#transferConsent:enabled")
        assert p.is_disabled("#transferApply")
        assert p.locator("#productGrid .transferTarget").get_attribute("data-target") == "1"
        assert "其他候选 #3" in p.inner_text("#transferViews")
        assert p.locator("#transferViews .incoming").count() == 2
        p.set_viewport_size({"width": 320, "height": 780})
        assert p.evaluate("briefSheet.scrollWidth<=briefSheet.clientWidth+1")
        p.press("#transferConsent", "Space")
        p.press("#transferApply", "Enter")
        assert "同时撤销" in p.inner_text("#transferStatus")
        assert targets.first.locator("img").count() == int(method == "copy")
        assert targets.nth(1).locator("img").count() == 2
        p.press("#productUndo", "Enter")
        assert targets.first.locator("img").count() == targets.nth(1).locator("img").count() == 1
        assert p.evaluate("document.activeElement===productPhoto && job.revision===0")
    p.click("#transferPreview")
    p.wait_for_selector("#transferConsent:enabled")
    p.check("#transferConsent")
    p.select_option("#transferMethod", "move")
    assert p.is_hidden("#transferResult") and p.is_disabled("#transferApply")
    assert not p.locator("#productGrid .transferTarget").count()


def test_product_transfer_rechecks_restrictions_and_stale_preview(local_page):
    p, folder = local_page
    _product_slate(p, folder)
    p.click("#productSegment > summary")
    p.fill("#productPhoto", "1")
    p.click("#productAdd")
    p.click("#productTransfer > summary")
    p.click("#transferPreview")
    p.wait_for_selector("#transferConsent:enabled")
    p.check("#transferConsent")
    p.evaluate("()=>{job.rows[0].manual='cull'}")
    p.click("#transferApply")
    assert "重新预览" in p.inner_text("#transferStatus")
    assert p.locator("#productGrid img").count() == 1 and p.is_hidden("#transferResult")
    p.evaluate("""()=>{
      job.rows[0].manual=null;
      window.decodes=[];
      HTMLImageElement.prototype.decode=()=>new Promise(resolve=>decodes.push(resolve));
    }""")
    p.click("#transferPreview")
    p.wait_for_function("()=>decodes.length>0")
    p.click("#transferReset")
    p.evaluate("()=>decodes.forEach(done=>done())")
    assert p.is_disabled("#transferApply") and p.is_hidden("#transferResult")
    assert p.locator("#productGrid img").count() == 1 and p.evaluate("job.revision===0")


def _product_pair(p, folder):
    _product_slate(p, folder)
    p.click("#productSegment > summary")
    p.click("#briefPhotos button[data-photo='0']")
    p.click("#briefRows button:nth-child(2)")
    p.click("#briefPhotos button[data-photo='1']")
    p.click("#productCompare > summary")
    p.select_option("#skuLight", "flash")
    p.select_option("#skuTarget", "chart")
    p.click("#skuRun")
    p.wait_for_selector("#skuViews img")


def test_product_card_rechecks_settings_and_rejects_change_without_importing_verdict(local_page):
    import json

    p, folder = local_page
    _product_pair(p, folder)
    p.select_option("#skuOpinion", "一致")
    p.click("#skuCard summary")
    assert p.is_disabled("#skuCardSave")
    p.click("#skuPin")
    with p.expect_download() as event:
        p.click("#skuCardSave")
    card = json.loads(event.value.path().read_text())
    assert set(card) == {
        "schema",
        "key",
        "fields",
        "light",
        "material",
        "target",
        "radius",
        "point",
    }
    assert card["target"] == "chart" and card["light"] == "flash"
    assert "jpg" not in str(card) and "一致" not in str(card)
    p.click("#skuPin")
    p.select_option("#skuLight", "day")

    def upload(data):
        with p.expect_file_chooser() as chooser:
            p.click("#skuCardChoose")
        chooser.value.set_files(
            {"name": "card.json", "mimeType": "application/json", "buffer": data}
        )

    upload(b"{")
    p.wait_for_selector("#skuCardStatus:has-text('格式有误')")
    upload(b"x" * 8193)
    p.wait_for_selector("#skuCardStatus:has-text('8 KB')")
    for patch in ({"key": "0" * 64}, {"light": "day"}, {}):
        upload(json.dumps(card | patch).encode())
        p.wait_for_selector("#skuCardPreview")
        p.set_viewport_size({"width": 320, "height": 790})
        assert p.evaluate("briefSheet.scrollWidth<=briefSheet.clientWidth+1")
        assert p.input_value("#skuLight") == "day"
        p.click("#skuCardApply")
        if patch:
            p.wait_for_selector("#skuCardStatus:has-text('未固定')")
            assert p.is_enabled("#skuRef") and p.is_disabled("#skuSave")
    p.wait_for_selector("#skuCardStatus:has-text('参考已固定')")
    assert p.input_value("#skuLight") == "flash" and p.is_disabled("#skuLight")
    assert p.input_value("#skuOpinion") == "" and p.is_disabled("#skuSave")
    assert "仅供目测" in p.inner_text("#skuMeasure")
    assert p.evaluate("job.revision===0")


def test_product_repeated_sample_moves_keep_latest_only_and_cancel_on_close(local_page):
    p, folder = local_page
    _product_pair(p, folder)
    p.evaluate("""()=>{
        const real=api;
        window.proofWait=[];
        window.requests=[];
        api=async(op,args)=>{
          if(op==='productProof'){
            requests.push(args.points[1][0]);
            await new Promise(done=>proofWait.push(done));
          }
          return real(op,args);
        };
    }""")
    image = p.locator("#skuViews button.skuImage").last
    image.press("ArrowRight")
    p.wait_for_function("()=>proofWait.length===1")
    for _ in range(3):
        image.press("ArrowRight")
        p.wait_for_function("()=>skuStatus.textContent.includes('等待上一轮')")
    assert p.evaluate("requests.length") == 1
    p.evaluate("()=>proofWait[0]()")
    p.wait_for_function("()=>proofWait.length===2")
    assert p.evaluate("requests") == pytest.approx([0.51, 0.54])
    p.click("#briefSheet [data-close]")
    p.wait_for_function("() => !skuViews.childElementCount && !skuCardFile.value")
    p.evaluate("()=>proofWait[1]()")
    assert p.evaluate("!skuViews.childElementCount && !skuCardFile.value && job.revision===0")


def test_product_view_space_switch_reuses_unchanged_samples_and_checks_canvas_support(local_page):
    from PIL import ImageCms

    p, folder = local_page
    profile = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
    for i in range(2):
        Image.new("RGB", (200, 150), (106 + 4 * i, 72, 60)).save(
            folder / f"{i:02}.jpg", icc_profile=profile
        )
    _product_pair(p, folder)
    p.wait_for_selector("#skuMeasure .skuHeat")
    p.click("#skuPin")
    p.select_option("#skuOpinion", "一致")
    initial = p.inner_text("#skuMeasure")
    before = p.locator("#skuViews figcaption").all_inner_texts()
    p.evaluate("""()=>{
       const original=api;
       window.redevelopments=0;
       api=(action,args)=>{ if(action==='productProof')redevelopments++;return original(action,args); };
    }""")
    p.select_option("#skuDisplay", "display-p3")
    p.wait_for_selector("#skuDisplayState:has-text('已使用 Display P3')")
    assert p.locator("#skuViews canvas").count() == 2
    assert p.input_value("#skuOpinion") == "" and p.is_disabled("#skuSave")
    assert p.evaluate("redevelopments===0 && skuRef.disabled")
    assert p.inner_text("#skuMeasure") == initial
    assert p.locator("#skuViews figcaption").all_inner_texts() == before
    p.select_option("#skuOpinion", "需要调整")
    with p.expect_download() as event:
        p.click("#skuSave")
    report = json.loads(event.value.path().read_text())
    assert report["display"]["space"] == "display-p3" and report["space"] == "sRGB preview"
    assert report["visual"] == "需要调整" and report["deltaE76"]["mean"] > 0
    p.wait_for_selector("#skuDisplay:enabled")
    p.select_option("#skuDisplay", "srgb")
    assert not p.locator("#skuViews canvas").count()
    p.evaluate("""()=>{
        const base=HTMLCanvasElement.prototype.getContext;
        HTMLCanvasElement.prototype.getContext=function(type, opts){
          return base.call(this,type,opts?.colorSpace==='display-p3'?{colorSpace:'srgb'}:opts);
        }
    }""")
    p.select_option("#skuDisplay", "display-p3")
    p.wait_for_selector("#skuDisplayState:has-text('保留 sRGB')")
    assert p.input_value("#skuDisplay") == "srgb" and p.inner_text("#skuMeasure") == initial
    assert p.evaluate("redevelopments===1 && job.revision===0")


def test_product_channel_limits_zero_preview_undo_and_ambiguous_background(local_page):
    p, folder = local_page
    _product_pair(p, folder)
    p.click("#skuComposition > summary")
    minimum = p.locator("#skuThresholds [data-limit=min]").first
    minimum.fill("0")
    assert p.locator("#skuViews .skuGuide input").first.is_disabled()
    assert "人工核对" in p.locator("#skuViews .skuGuide").first.inner_text()
    with p.expect_download() as rec:
        p.click("#skuLimitsSave")
    doc = json.loads(rec.value.path().read_text())
    assert len(doc["channels"]) == 1 and doc["channels"][0]["limits"]["min"] == 0
    assert doc["channels"][0]["limits"]["tilt"] is None
    minimum.fill("53")
    p.select_option("#skuOpinion", "一致")

    def load(data):
        with p.expect_file_chooser() as chooser:
            p.click("#skuLimitsLoad")
        chooser.value.set_files(
            {
                "name": "ranges.json",
                "mimeType": "application/json",
                "buffer": json.dumps(data).encode(),
            }
        )

    row = doc["channels"][0]
    load({**doc, "channels": [row, {**row, "channel": "未知"}]})
    p.wait_for_selector("#skuLimitsStatus:has-text('未应用')")
    assert minimum.input_value() == "53" and p.is_hidden("#skuLimitsRestore")
    load(doc)
    p.wait_for_selector("#skuLimitsRestore")
    assert minimum.input_value() == "53" and p.input_value("#skuOpinion") == "一致"
    p.set_viewport_size({"width": 320, "height": 770})
    assert p.evaluate("briefSheet.scrollWidth<=briefSheet.clientWidth+1")
    p.click("#skuLimitsRestore")
    assert minimum.input_value() == "0" and p.input_value("#skuOpinion") == ""
    p.click("#skuLimitsUndo")
    assert minimum.input_value() == "53"
    load(doc)
    p.wait_for_selector("#skuLimitsRestore")
    minimum.fill("12")
    assert p.is_hidden("#skuLimitsRestore") and p.evaluate("job.revision===0")


def test_product_native_loupe_direct_marker_at_all_scales_saved_independently(local_page):
    p, folder = local_page
    for i in range(2):
        Image.new("RGB", (300, 220), (80, 70, 69)).save(folder / f"{i:02}.jpg")
    _product_pair(p, folder)
    p.click("#skuPin")
    p.click("#skuDetail")
    p.wait_for_selector("#skuMarkTools")
    first = p.locator("#skuPatches .skuZoom").first
    point = p.locator("#skuPatches output").first
    first.locator("img").click(position={"x": 24, "y": 35})
    assert p.input_value("#skuWhich") == "0"
    assert "原片 78, 49" in point.inner_text()
    p.click("#skuMark")
    for scale in ("2", "4", "1"):
        p.select_option("#skuScale", scale)
        assert "原片 78, 49" in point.inner_text()
    first.press("Shift+ArrowRight")
    assert "原片 79, 49" in point.inner_text()
    p.click("#skuMark")
    first.press("Home")
    assert "原片 150, 110" in point.inner_text()
    assert p.locator("#skuAnnotations li").count() == 2
    p.select_option("#skuOpinion", "需要调整")
    with p.expect_download() as result:
        p.click("#skuSave")
    report = json.loads(result.value.path().read_text())
    assert [r["source"] for r in report["annotations"]] == [[78, 49, 300, 220], [79, 49, 300, 220]]
    assert p.evaluate("job.revision===0")


def test_product_batch_marks_three_sources_recheck_all_before_download(local_page):
    p, folder = local_page
    _product_pair(p, folder)
    p.click("#briefPhotos button[data-photo='2']")
    p.click("#skuRun")
    p.wait_for_selector("#skuDetail:enabled")
    p.click("#skuDetail")
    p.wait_for_selector("#skuStageMark")
    p.select_option("#skuWhich", "both")
    p.click("#skuStageMark")
    p.click("#skuStageMark")
    assert p.locator("#skuBatchRows li").count() == 2
    p.select_option("#skuFrame", index=1)
    p.click("#skuRun")
    p.click("#skuDetail")
    p.wait_for_selector("#skuStageMark")
    p.click("#skuStageMark")
    assert p.locator("#skuBatchRows li").count() == 3
    assert p.is_disabled("#skuBatchExport")
    p.select_option("#skuBatchReason", "返工 · 灰尘")
    p.set_viewport_size({"width": 320, "height": 810})
    assert p.evaluate("briefSheet.scrollWidth<=briefSheet.clientWidth+1")
    with p.expect_download() as event:
        p.click("#skuBatchExport")
    raw = event.value.path().read_text()
    report = json.loads(raw)
    assert "jpg" not in raw and "data:image" not in raw and str(folder) not in raw
    assert report["reason"] == "返工 · 灰尘" and [r["index"] for r in report["points"]] == [0, 1, 2]
    captures = []
    p.on("download", lambda item: captures.append(item))
    Image.new("RGB", (64, 64), "white").save(folder / "01.jpg")
    p.click("#skuBatchExport")
    p.wait_for_selector("#skuBatchStatus:has-text('没有生成清单')")
    assert not captures
    p.locator("#skuBatchRows button").nth(1).click()
    assert p.is_disabled("#skuBatchExport")
    p.click("#briefSheet [data-close]")
    p.wait_for_function("()=>!skuBatchRows.childElementCount && job.revision===0")


@pytest.mark.parametrize("pause_reason", ["disk", "pressure"])
def test_resource_pause_reopen_and_resume_keeps_measurements_and_no_autostart(
    local_page, monkeypatch, pause_reason
):
    from pixcull.studio_resources import Budget

    p, folder = local_page
    gate = Budget(probe=lambda: (0, 1))
    paused = [False]
    seen = []
    original = studio._measurement

    def measure(path):
        seen.append(path.name)
        if len(seen) == 2:
            paused[0] = True
        return original(path)

    monkeypatch.setattr(studio, "_measurement", measure)
    monkeypatch.setattr(studio, "budget", gate)
    monkeypatch.setattr(
        gate, "status", lambda _: {"mode": "quiet", "reason": "quiet", "batch": 2, "limit": 1}
    )
    monkeypatch.setattr(studio, "disk_low", lambda _: paused[0] and pause_reason == "disk")
    monkeypatch.setattr(
        gate, "suspend_analysis", lambda _: paused[0] and pause_reason == "pressure"
    )
    _open_sequence(p, folder)
    p.click("#mainPick")
    p.fill("#count", "4")
    p.click("#apply")
    # Account for a cold model initialization before the first measurement.
    # Still require the exact frame count at the pause and no automatic resume.
    p.wait_for_selector("#pauseResources", timeout=25000)
    assert "2 / 14" in p.inner_text("#status")
    assert p.evaluate("progress.value===2 && !job.task && !job.applied")
    p.reload()
    p.click("#recent button")
    p.wait_for_selector("#pauseResources")
    assert ("项目盘" if pause_reason == "disk" else "系统负载") in p.inner_text("#status")
    assert p.evaluate("job.draft.count===4 && !job.task && progress.value===2")
    p.click("#pauseResources")
    p.wait_for_selector("#resourceAdvice")
    assert ("512 MiB" if pause_reason == "disk" else "资源压力") in p.inner_text("#resourceAdvice")
    paused[0] = False
    p.click("#thumbRefresh")
    p.wait_for_selector("#resourceAdvice:has-text('当前未触发')")
    assert len(seen) == 2
    p.click("#thumbDesk [data-close]")
    p.wait_for_selector("#pauseResources:focus")
    p.click("#mainPick")
    assert p.input_value("#count") == "4"
    p.click("#apply")
    p.wait_for_function("()=>job.applied && job.done===14 && !job.task", timeout=22000)
    assert p.is_hidden("#pauseResources") and p.evaluate("!job.draft && !job.pauseReason")
    assert len(seen) == len(set(seen)) == 14

def test_macro_regions_focus_navigation_native_exclude_restore_and_download(local_page):
    from tests.test_studio_inspect import _macro_regions

    p, folder = local_page
    _macro_regions(folder)
    _open_sequence(p, folder)
    for _ in range(6):
        p.keyboard.press("Shift+ArrowRight")
    p.click("#sceneOpen")
    p.select_option("#sceneReference", "0")
    p.click("#sceneRun")
    p.wait_for_selector("#focusTrace [data-peak]:has-text('05')")
    p.click("#focusSaveArea")
    p.wait_for_selector("#focusAreas article:has-text('峰值在段内')")
    p.click("#sceneZoom")
    p.locator("#focusTrace button").first.press("ArrowRight")
    p.wait_for_selector("#focusMatch:has-text('局部校正')")
    p.wait_for_selector("#focusTrace button:nth-child(2):focus")
    assert "2.5×" in p.inner_text("#focusAnchor")
    assert "50% / 50%" in p.inner_text("#focusAnchor")
    p.click("#focusRaw")
    assert "原始坐标" in p.inner_text("#sceneStats")
    assert p.is_disabled("#focusFlag")
    p.click("#focusRaw")
    p.locator("#focusTrace button").nth(1).press("Home")
    p.wait_for_selector("#focusTrace button:first-child:focus")
    p.click("#sceneZoom")
    p.wait_for_function("()=>sceneCanvas.width===480")
    p.locator("#sceneCanvas").evaluate("""c => {
        const r=c.getBoundingClientRect();
        c.dispatchEvent(new MouseEvent('click',{clientX:r.left+r.width*.25,clientY:r.top+r.height/2}))
    }""")
    p.wait_for_selector("#focusTrace [data-peak]:has-text('03')")
    p.click("#focusSaveArea")
    p.wait_for_selector("#focusAreaCount:has-text('2 区')")
    p.locator("#focusTrace button").nth(2).click()
    p.wait_for_selector("#sceneName:has-text('3 / 7')")
    p.once("dialog", lambda d: d.accept())
    p.click("#sceneExclude")
    p.wait_for_selector("#focusAreas article:has-text('排除后出现缺口')")
    areas = p.locator("#focusAreas article")
    assert "峰值在段内" in areas.first.inner_text()
    assert "参考帧 2" in areas.last.inner_text() and "参考帧 4" in areas.last.inner_text()
    areas.last.locator("button:has-text('标记补拍')").click()
    p.set_viewport_size({"width": 320, "height": 780})
    assert p.evaluate("sceneSheet.scrollWidth<=sceneSheet.clientWidth+1")
    with p.expect_download() as saved:
        p.click("#sceneDownload")
    data = json.loads(saved.value.path().read_bytes())
    regions = data["focusReview"]["regions"]
    assert regions[1]["markedSegments"] == [list(range(7))]
    assert not regions[0]["markedSegments"]
    assert "PRIVATE-CAMERA" not in str(data) and str(folder) not in str(data)
    areas.first.locator("button:has-text('峰值帧 5')").click()
    p.wait_for_selector("#sceneName:has-text('5 / 7')")
    p.wait_for_selector("#focusAnchor:has-text('50% / 50%')")
    p.click("#sceneRestore")
    p.wait_for_selector("#focusAreaCount:has-text('0 待复核')")
    assert "撤销补拍标记" in areas.last.inner_text()
    areas.last.locator("button:has-text('移除')").click()
    assert areas.count() == 1
    p.keyboard.press("Escape")
    p.keyboard.press("Control+k")
    p.fill("#command", "焦点序列")
    p.press("#command", "Enter")
    p.click("#sceneRun")
    p.wait_for_selector("#focusTrace button")
    assert p.is_hidden("#focusBoard")
    assert p.evaluate("job.revision===0")


def test_macro_regions_trial_rejects_stale_candidate_and_late_replies(local_page):
    from tests.test_studio_inspect import _macro_regions

    p, folder = local_page
    files = _macro_regions(folder)
    files[2].rename(folder / "06b.jpg")
    _open_sequence(p, folder)
    for _ in range(5):
        p.keyboard.press("Shift+ArrowRight")
    p.click("#sceneOpen")
    p.select_option("#sceneReference", "0")
    p.click("#sceneRun")
    p.wait_for_selector("#focusTrace button")
    p.wait_for_function("()=>sceneCanvas.width===480")
    p.locator("#sceneCanvas").evaluate("""c => {
        const r=c.getBoundingClientRect();
        c.dispatchEvent(new MouseEvent('click',{clientX:r.left+r.width*.25,clientY:r.top+r.height/2}))
    }""")
    p.wait_for_selector("#focusRisks:has-text('中段距离跳变')")
    p.click("#focusSaveArea")
    p.click("#focusTry summary")
    p.fill("#focusCandidate", "2")
    assert p.is_disabled("#focusTryRun")
    p.fill("#focusCandidate", "7")
    assert "06b.jpg" in p.inner_text("#focusTryName")
    p.evaluate("""() => {
        const send = api;
        window.api = async (action,...args) => {
            const data=await send(action,...args);
            if(action==='focusTrial' && !window.finishInsert)
                await new Promise(r=>window.finishInsert=r);
            return data;
        }
    }""")
    p.click("#focusTryRun")
    p.wait_for_function("()=>!!window.finishInsert")
    p.click("#focusTryReset")
    p.evaluate("window.finishInsert()")
    assert p.inner_text("#focusTryResults") == ""
    p.set_viewport_size({"width": 320, "height": 780})
    p.click("#focusTryRun")
    p.wait_for_selector("#focusTryResults:has-text('峰值在段内')")
    assert "帧 2 与 3 之间" in p.inner_text("#focusTryStatus")
    assert p.evaluate("sceneSheet.scrollWidth<=sceneSheet.clientWidth+1")
    with p.expect_download() as saved:
        p.click("#sceneDownload")
    data = json.loads(saved.value.path().read_bytes())
    assert data["order"] == list(range(6))
    assert data["focusReview"]["insertion"]["order"] == [0, 1, 6, 2, 3, 4, 5]
    assert "trialStamp" not in str(data) and "06b.jpg" not in str(data)
    (folder / "06b.jpg").write_bytes(files[0].read_bytes())
    downloads = []
    p.on("download", lambda event: downloads.append(event))
    p.click("#sceneDownload")
    p.wait_for_selector("#sceneStatus:has-text('已停止下载')")
    assert not downloads and p.is_hidden("#focusBoard")
    assert p.evaluate("job.revision===0 && chosen.size===6")


def test_macro_regions_motion_manual_repeat_and_secondary_peak_guard(local_page):
    from tests.test_studio_inspect import _macro_regions

    p, folder = local_page
    _macro_regions(folder)
    _open_sequence(p, folder)
    for _ in range(6):
        p.keyboard.press("Shift+ArrowRight")
    p.click("#sceneOpen")
    p.select_option("#sceneReference", "0")
    p.click("#sceneRun")
    p.wait_for_selector("#focusTrace button")
    p.click("#focusSaveArea")
    assert not p.is_visible("#sceneStrip")
    p.click("#focusMotion summary")
    p.click("#focusStill")
    assert p.input_value("#focusCause") == "still"
    p.wait_for_function("()=>sceneCanvas.width===480")
    p.locator("#sceneCanvas").evaluate("""c=>{
        const b=c.getBoundingClientRect();
        c.dispatchEvent(new MouseEvent('click',{clientX:b.left+b.width*.25,clientY:b.top+b.height/2}))
    }""")
    p.wait_for_selector("#focusTrace [data-peak]:has-text('03')")
    p.locator("#focusTrace button").nth(4).click()
    p.wait_for_selector("#focusPairState:has-text('静止对照为帧 1')")
    p.click("#focusCompare")
    p.wait_for_selector("#focusLocalPair canvas")
    assert p.locator("#focusLocalPair canvas").count() == 2
    p.select_option("#focusCause", "wind")
    assert not p.locator("#focusLocalPair canvas").count()
    p.select_option("#focusCause", "plane")
    p.select_option("#focusCause", "")
    p.click("#focusRepeated")
    warnings = []

    def decline(d):
        warnings.append(d.message)
        d.dismiss()

    p.once("dialog", decline)
    p.click("#sceneExclude")
    assert len(warnings) == 1 and "补拍卡区域 1" in warnings[0]
    assert not p.locator("#focusTrace .excluded").count()
    p.once("dialog", lambda d: d.accept())
    p.click("#sceneExclude")
    p.wait_for_selector("#focusAreas:has-text('保留 7 → 6 帧')")
    assert "峰值下降" in p.inner_text("#focusAreas")
    p.click("#sceneRestore")
    p.wait_for_selector("#focusAreaCount:has-text('0 待复核')")
    assert "峰值下降" not in p.inner_text("#focusAreas")
    with p.expect_download() as saved:
        p.click("#sceneDownload")
    data = json.loads(saved.value.path().read_bytes())
    assert data["focusReview"]["causes"] == {"0": "still", "4": "repeat"}
    assert data["order"] == list(range(7)) and p.evaluate("job.revision===0")


def test_macro_regions_burst_keeps_newest_selected_frame_and_reuses_thumbnails(local_page):
    from tests.test_studio_inspect import _macro_regions

    p, folder = local_page
    _macro_regions(folder)
    _open_sequence(p, folder)
    for _ in range(6):
        p.keyboard.press("Shift+ArrowRight")
    p.click("#sceneOpen")
    p.select_option("#sceneReference", "0")
    p.click("#sceneRun")
    p.wait_for_function("()=>sceneCanvas.width===480")
    p.evaluate("""() => {
      const decode = Image.prototype.decode;
      window.decodes = [];
      window.thumbs = [...focusTrace.querySelectorAll('img')];
      Image.prototype.decode = async function() {
        if (this.src.includes('/studio/inspection/')) {
          window.decodes.push(this.src.split('/').at(-1));
          if (window.decodes.length===1) await new Promise(r=>window.releaseFrame=r);
        }
        return decode.call(this);
      }
    }""")
    p.locator("#focusTrace button").first.focus()
    for _ in range(5):
        p.keyboard.press("ArrowRight")
    assert p.evaluate("window.decodes") == ["1"]
    assert p.evaluate("document.activeElement===focusTrace.children[5]")
    p.evaluate("window.releaseFrame()")
    p.wait_for_function("()=>window.decodes.length===2")
    assert p.evaluate("window.decodes") == ["1", "5"]
    assert "6 / 7" in p.inner_text("#sceneName")
    p.select_option("#sceneMode", "exposure")
    assert p.evaluate("window.thumbs.every(el=>sceneStrip.contains(el))")
    p.select_option("#sceneMode", "focus")
    assert p.evaluate("window.thumbs.every(el=>focusTrace.contains(el))")

def test_stack_depth_native_corner_linked_repair_and_reference_audit(local_page, stack_capacity):
    import shutil
    from pathlib import Path

    from tests.test_studio_inspect import _layer_files

    p, folder = local_page
    _layer_files(folder)
    _open_sequence(p, folder)
    for _ in range(3):
        p.keyboard.press("Shift+ArrowRight")
    p.click("#sceneOpen")
    p.select_option("#sceneReference", "0")
    p.click("#sceneRun")
    p.wait_for_selector("#focusTrace button")
    p.click("#stackDesk summary")
    p.click("#stackPeak")
    p.wait_for_selector("#sceneName:has-text('2 / 4')")
    p.select_option("#stackDirection", "farFirst")
    p.wait_for_selector("#stackOrder:has-text('4 → 3 → 2 → 1')")
    p.check("#stackConsent")
    p.click("#stackWrite")
    p.wait_for_selector("#stackAudit:has-text('清单参考帧 1')")
    p.click(".stackPath summary")
    root = Path(p.inner_text("#stackLocation"))
    shutil.copyfile(root / "layers/layer-03.tif", root / "result.tif")
    p.click(".stackPath summary")
    p.set_viewport_size({"width": 320, "height": 800})
    p.select_option("#stackAnchor", "95-5")
    p.wait_for_selector("#stackProof")
    p.select_option("#stackZoom", "128")
    p.wait_for_selector("#stackLocate:enabled")
    p.click("#stackLocate")
    p.wait_for_selector("#stackOverview")
    assert "455 / 18" in p.inner_text("#stackSpot")
    assert "89 × 82" in p.inner_text("#stackSpot")
    assert p.evaluate("sceneSheet.scrollWidth<=sceneSheet.clientWidth+1")
    p.select_option("#stackReason", "hair")
    with p.expect_download() as saved:
        p.click("#stackRepair")
    repair = json.loads(saved.value.path().read_bytes())
    assert repair["manifest"]["reference"] == repair["reference"] == 0
    assert repair["frame"] == 1 and repair["manifest"]["depthOrder"] == "farFirst"
    assert repair["source"]["box"] == [391, 0, 480, 82] and repair["anchor"] == "95-5"
    assert repair["reason"] == "hair"
    assert str(folder) not in str(repair)
    p.select_option("#stackAnchor", "5-95")
    p.wait_for_selector("#stackProof")
    assert p.is_hidden("#stackOverview")
    p.select_option("#sceneReference", "1")
    p.wait_for_selector("#stackWrite:disabled")
    p.click("#stackRead")
    p.wait_for_selector("#stackAudit:has-text('当前参考帧不同')")
    assert p.is_hidden("#stackProof") and p.evaluate("job.revision===0")


def test_site_filter_empty_floor_stays_empty_and_recovers_by_keyboard(local_page):
    p, folder = local_page
    _open_site_board(p, folder)
    p.select_option("#siteUse", "档案")
    p.select_option("#siteFloor", "2F")
    assert p.input_value("#siteFloor") == "2F" and p.input_value("#siteUse") == "档案"
    assert p.is_disabled("#siteAssign") and p.is_disabled("#siteShare")
    assert not p.locator("#siteViews button").count()
    assert p.is_hidden("#roomLayers") and p.is_hidden("#briefChoose")
    p.click("#siteReset")
    p.wait_for_selector("#siteViews:has-text('豁免')")
    assert "不开放" in p.inner_text("#siteViews")
    p.select_option("#siteFloor", "1F")
    p.select_option("#sitePeriod", "日落")
    assert p.locator("#siteViews button").count() == 1
    assert "暂缓" in p.inner_text("#siteViews") and "未完工" in p.inner_text("#siteViews")
    p.click("#siteReset")
    p.select_option("#siteState", "gap")
    p.locator("#siteViews button").first.press("ArrowDown")
    assert p.evaluate("document.activeElement.dataset.site==='1'")
    p.set_viewport_size({"width": 320, "height": 760})
    assert p.evaluate("briefSheet.scrollWidth<=briefSheet.clientWidth+1")
    p.click("#siteAssign")
    p.click("#briefPhotos [data-photo='0']")
    assert p.locator("#siteViews button").count() == 1
    assert "夜景" not in p.inner_text("#siteViews")
    assert p.is_disabled("#siteAssign")
    p.click("#siteNextGap")
    assert p.evaluate("document.activeElement.dataset.site==='0'")
    with p.expect_download() as d:
        p.click("#siteShare")
    raw = d.value.path().read_text()
    assert len(json.loads(raw)["rows"]) == 1 and "书房" not in raw and "00.jpg" not in raw
    assert p.evaluate("job.revision===0")


def test_site_schedule_separates_purposes_and_removes_ineligible_links(local_page):
    p, folder = local_page
    _open_sequence(p, folder)
    p.click("#openBrief")
    p.click("#shotImport summary")
    p.select_option("#shotKind", "space")
    p.fill(
        "#shotData",
        "楼层,房间,机位,朝向,时段,用途,状态,张数,说明\n"
        "1F,展厅,01,北,白天,设计,必拍,1,\n1F,展厅,01,北,夜景,设计,必拍,1,\n"
        "1F,展厅,01,北,白天,施工,豁免,,未开放\n1F,走廊,01,北,白天,设计,暂缓,,等清场",
    )
    p.click("#shotPreview")
    p.click("#shotUse")
    p.click("#siteBoard summary")
    p.click("#siteSchedule summary")
    p.select_option("#siteRoom", "展厅")
    assert p.locator("#siteScheduleRows tbody tr").count() == 2
    assert p.locator("#siteScheduleRows tbody tr").first.locator("button").count() == 2
    p.click("#siteScheduleRows [data-site='1']")
    assert p.input_value("#siteHeading") == "0"
    p.click("#siteAssign")
    p.click("#briefPhotos [data-photo='0']")
    p.click("#briefPhotos [data-photo='1']")
    assert p.inner_text("#siteScheduleRows [data-site='1']") == "候选已齐"
    p.click("#roomLayers summary")
    p.select_option("[data-role=room]", "0")
    p.select_option("[data-role=ambient]", "1")
    p.check("#roomSkip")
    p.click("#roomRun")
    p.wait_for_selector("#roomProof")
    p.click("#briefSheet summary:has-text('客户改选')")
    p.fill("#clientDrop", "00.jpg\n01.jpg")
    assert p.is_hidden("#roomProof")
    assert p.inner_text("#siteScheduleRows [data-site='1']") == "缺 1 张"
    with p.expect_download() as d:
        p.click("#siteShare")
    record = json.loads(d.value.path().read_bytes())
    assert record["rows"][1]["eligible"] == 0 and record["rows"][1]["linked"] == 2
    assert "未开放" not in str(record) and "展厅" not in str(record)
    p.fill("#clientDrop", "")
    p.click("#siteScheduleRows [data-site='2']")
    assert p.is_disabled("#siteAssign") and p.is_hidden("#roomLayers")
    p.select_option("#siteRoom", "走廊")
    assert p.locator("#siteScheduleRows tbody button").count() == 1
    assert p.evaluate("job.revision===0")


def test_facade_multiple_protectors_skip_undo_and_narrow_preview(local_page):
    p, folder = local_page
    _facade_entry(p, folder)
    _facade_clicks(p, [(0.18, 0.1), (0.82, 0.1), (0.93, 0.92), (0.06, 0.92)])
    for kind, rect in [
        ("sign", [(0.03, 0.03), (0.3, 0.3)]),
        ("furniture", [(0.36, 0.45), (0.6, 0.7)]),
    ]:
        p.select_option("#facadeSubject", kind)
        p.click("#facadeBox")
        _facade_clicks(p, rect)
    p.click("#facadeRun")
    p.wait_for_selector("#facadeGuard:has-text('会裁掉')")
    assert "招牌" in p.inner_text("#facadeZones [data-cut=true]")
    assert "家具" in p.inner_text("#facadeZones [data-cut=false]")
    p.eval_on_selector("#facadeResult", "el=>el.scrollIntoView({block:'center'})")
    assert p.evaluate("""()=> {
        const a=sceneCanvas.getBoundingClientRect(), b=facadeImage.getBoundingClientRect();
        return Math.min(a.bottom,b.bottom)-Math.max(a.top,b.top)>70 && a.right<=b.left;
    }""")
    p.set_viewport_size({"width": 320, "height": 800})
    assert p.evaluate("sceneSheet.scrollWidth<=sceneSheet.clientWidth+1")
    p.select_option("#facadeReason", "fisheye")
    p.click("#facadeSkip")
    assert "鱼眼" in p.inner_text("#facadeNote")
    assert p.is_hidden("#facadeResult")
    p.click("#facadeRestore")
    p.wait_for_selector("#facadeImage")
    p.click("#facadeZones article:first-child button")
    assert p.is_hidden("#facadeResult") and "1 / 6" in p.inner_text("#facadeCount")
    p.click("#facadeRun")
    p.wait_for_selector("#facadeGuard:has-text('保留保护区')")
    with p.expect_download() as d:
        p.click("#sceneDownload")
    review = json.loads(d.value.path().read_bytes())["facadeReview"]
    assert review[0]["kinds"] == ["furniture"]
    assert review[0]["metrics"]["zones"][0]["intact"] and "preview" not in review[0]["metrics"]
    assert p.evaluate("job.revision===0")


def _room_reference_entry(p, folder):
    from tests.test_studio_inspect import _interior_series

    _interior_series(folder)
    _open_site_board(p, folder)
    p.click("#siteAssign")
    for i in (0, 1):
        p.click(f"#briefPhotos button[data-photo='{i}']")
    p.click("#roomLayers summary")
    p.select_option("[data-role=room]", "0")
    p.select_option("[data-role=window]", "1")
    p.select_option("#roomSurface", "matte")
    p.select_option("#roomLight", "warm")
    p.click("#roomRun")
    p.wait_for_selector("#roomFindings button")


def test_room_mark_review_undo_local_crop_and_coalesced_keyboard(local_page):
    p, folder = local_page
    calls = []
    p.on(
        "request",
        lambda req: (
            calls.append(req.url)
            if req.method == "POST" and '"action":"sceneInterior"' in (req.post_data or "")
            else None
        ),
    )
    _room_reference_entry(p, folder)
    p.locator("#roomFindings button").first.click()
    p.wait_for_selector("#roomCrops canvas")
    assert p.locator("#roomCrops canvas").count() == 2
    assert p.eval_on_selector_all("#roomCrops canvas", "nodes=>nodes.every(c=>c.width>=120)")
    p.select_option("#roomObservation", "dismiss")
    p.click("#roomRecord")
    assert "依据" in p.inner_text("#roomSpotHint")
    p.select_option("#roomExplain", "normal")
    p.click("#roomRecord")
    p.locator("#roomFindings button").nth(1).click()
    p.wait_for_selector("#roomSpot")
    assert p.input_value("#roomExplain") == ""
    p.locator("#roomFindings button").first.click()
    p.wait_for_selector("#roomSpot")
    assert p.input_value("#roomExplain") == "normal"
    p.click("#roomRemove")
    assert "已复核 0" in p.inner_text("#roomCount")
    p.select_option("#roomObservation", "reflection")
    p.click("#roomRecord")
    with p.expect_download() as d:
        p.click("#roomSave")
    report = json.loads(d.value.path().read_bytes())
    assert [v["review"] for v in report["findings"]] == ["reflection"]
    assert all(token not in str(report) for token in ("书房", ".jpg", "raw", "stamp", "siteLinks"))
    p.focus("#roomPairs .roomSample")
    for _ in range(5):
        p.keyboard.press("ArrowRight")
    assert len(calls) == 1 and p.is_disabled("#roomSave") and p.is_hidden("#roomChanges")
    p.keyboard.press("Enter")
    p.wait_for_selector("#roomChanges")
    assert len(calls) == 2 and "已复核 0" in p.inner_text("#roomCount")
    assert p.evaluate("job.revision===0")


def test_room_wall_reference_isolated_by_light_and_rechecked_on_save(local_page):
    p, folder = local_page
    _room_reference_entry(p, folder)
    p.click("#roomPinWall")
    p.wait_for_selector("#roomWallHint:has-text('参考行')")
    p.click("#roomUnpinWall")
    assert "参考行" not in p.inner_text("#roomWallHint")
    p.click("#roomPinWall")
    p.wait_for_selector("#roomWallHint:has-text('参考行')")
    p.click("#siteViews [data-site='1']")
    p.click("#siteAssign")
    for i in (2, 3):
        p.click(f"#briefPhotos button[data-photo='{i}']")
    p.select_option("[data-role=room]", "2")
    p.select_option("[data-role=window]", "3")
    p.select_option("#roomSurface", "matte")
    p.select_option("#roomLight", "natural")
    p.click("#roomRun")
    p.wait_for_selector("#roomWall")
    assert "参考行" not in p.inner_text("#roomWallHint")
    p.select_option("#roomLight", "warm")
    p.select_option("#roomSurface", "mirror")
    p.click("#roomRun")
    p.wait_for_selector("#roomWall")
    assert p.is_disabled("#roomPinWall") and "参考行" not in p.inner_text("#roomWallHint")
    p.select_option("#roomSurface", "matte")
    p.click("#roomRun")
    p.wait_for_selector("#roomWallHint:has-text('R/G')")
    with p.expect_download() as d:
        p.click("#roomSave")
    report = json.loads(d.value.path().read_bytes())
    assert report["wall"]["redGreenPct"] > 10 and abs(report["wall"]["blueGreenPct"]) < 3
    assert report["line"] != report["wall"]["line"] and "书房" not in str(report)
    (folder / "00.jpg").write_bytes((folder / "05.jpg").read_bytes())
    p.click("#roomSave")
    p.wait_for_selector("#roomStatus:has-text('墙面参考已失效')")
    assert p.is_hidden("#roomProof") and p.evaluate("job.revision===0")


def test_stack_ui_under_sustained_load_cleans_up_and_allows_explicit_retry(local_page, monkeypatch):
    from pixcull.studio_resources import Budget
    from tests.test_studio_inspect import _layer_files

    p, folder = local_page
    _layer_files(folder)
    clock = [0]
    load = [3.1]
    gate = Budget(probe=lambda: (load[0], 1), clock=lambda: clock[0])
    monkeypatch.setattr(studio, "budget", gate)
    _open_sequence(p, folder)
    project = studio._project(p.evaluate("job.id"))
    gate.status(project)
    for _ in range(3):
        p.keyboard.press("Shift+ArrowRight")
    p.click("#sceneOpen")
    p.select_option("#sceneReference", "0")
    p.click("#sceneRun")
    p.click("#stackDesk summary")
    clock[0] = 16
    p.check("#stackConsent")
    p.click("#stackWrite")
    p.wait_for_selector("#stackStatus:has-text('系统持续繁忙')")
    assert not list(project.glob("focus-*")) and not list(project.rglob("*.tif"))
    assert p.is_hidden("#stackReturn") and p.evaluate("job.revision===0")
    load[0] = 0.7
    clock[0] = 34
    p.check("#stackConsent")
    p.click("#stackWrite")
    p.wait_for_selector("#stackAudit:has-text('源层已核对')")
    assert len(list(project.glob("focus-*"))) == 1 and len(list(project.rglob("*.tif"))) == 4


def test_product_order_pause_does_not_spin_or_overwrite_completed_output(
    local_page, stack_capacity, monkeypatch
):
    from pathlib import Path

    p, folder = local_page
    probes = []

    def pause(project):
        probes.append(project)
        return len(probes) == 2

    monkeypatch.setattr(stack_capacity, "suspend_analysis", pause)
    _open_order_desk(p, folder)
    p.click("#orderPreview")
    p.check("#orderConsent")
    p.click("#orderRun")
    p.wait_for_selector("#orderNote:has-text('已暂停输出')")
    assert "1 / 2" in p.inner_text("#orderNote")
    assert p.is_disabled("#orderRun") and not p.is_checked("#orderConsent")
    p.click("#orderPath summary")
    dest = Path(p.inner_text("#orderLocation"))
    (first,) = list(dest.iterdir())
    version = first.stat()
    assert len(probes) == 2
    p.check("#orderConsent")
    p.click("#orderRun")
    p.wait_for_selector("#orderCheck:enabled")
    assert len(probes) == 3 and len(list(dest.iterdir())) == 2
    assert first.stat().st_ino == version.st_ino and first.stat().st_mtime_ns == version.st_mtime_ns
    p.click("#orderCheck")
    p.wait_for_selector("#orderReview")


def test_space_privacy_areas_block_approval_and_isolate_history(local_page, stack_capacity):
    p, folder = local_page
    _space_output_entry(p, folder)
    open_first = p.locator(".orderView").first
    open_first.click()
    p.wait_for_selector("#orderLoupeCanvas")
    assert p.eval_on_selector("#orderLoupeCanvas", "c=>c.width===90")
    p.select_option("#orderCategory", "screen")
    p.focus("#orderLoupeCanvas")
    p.keyboard.press("ArrowLeft")
    p.keyboard.press("Enter")
    p.select_option("#orderZoneList select", "hold")
    for box in p.locator(".roomReview input").all():
        box.check()
    p.check("#orderReview")
    assert p.is_disabled("#orderApprove")
    p.click("#orderCheck")
    p.wait_for_selector(".orderView:has-text('待核 1')")
    open_first.click()
    p.wait_for_selector("#orderZoneList select")
    assert p.input_value("#orderZoneList select") == "hold"
    p.select_option("#orderZoneList select", "covered")
    p.click("#orderLoupeClose")
    for box in p.locator(".roomReview input").all():
        box.check()
    p.check("#orderReview")
    p.click("#orderApprove")
    p.wait_for_selector("#orderNote:has-text('已人工批准')")
    open_first.click()
    p.wait_for_selector("#orderZoneList select")
    assert (
        p.is_disabled("#orderZoneList select")
        and p.input_value("#orderZoneList select") == "covered"
    )
    with p.expect_download() as d:
        p.click("#orderDownload")
    data = d.value.path().read_text()
    assert not any(token in data for token in ("rect", "screen", "covered", "C02", "书房"))
    p.select_option("#orderSequence", "room")
    assert p.is_hidden("#orderLoupe") and p.is_hidden("#orderHistory")
    p.click("#orderPreview")
    p.click("#orderHistory")
    p.wait_for_selector("#orderDelta")
    assert p.locator("#orderEditions option").count() == 1
    p.fill("#orderAudience", "D03")
    assert p.is_hidden("#orderDiff") and p.inner_text("#orderDelta") == ""
    p.click("#orderPreview")
    p.click("#orderHistory")
    p.wait_for_selector("#orderHistoryInfo:has-text('未找到')")
    assert p.is_hidden("#orderDiff")


def test_space_loupe_rejects_stale_file(local_page, stack_capacity):
    from pathlib import Path

    p, folder = local_page
    _space_output_entry(p, folder)
    p.click("#orderPath summary")
    draft = Path(p.inner_text("#orderLocation"))
    (draft / "view-0001.jpg").write_bytes(b"replacement")
    p.locator(".orderView").first.click()
    p.wait_for_selector("#orderNote:has-text('重新预演')")
    assert p.is_hidden("#orderApprove") and p.is_hidden("#orderLoupe")


def test_space_loupe_late_reply_after_scope_change_cannot_restore_image(local_page, stack_capacity):
    p, folder = local_page
    _space_output_entry(p, folder)
    p.evaluate("""() => {
        const actual=api;
        api=async (action,...args)=>{
            const reply=await actual(action,...args);
            if(action==='orderLoupe') await new Promise(resolve=>window.releaseView=resolve);
            return reply;
        };
    }""")
    p.locator(".orderView").first.click()
    p.wait_for_function("()=>!!window.releaseView")
    p.fill("#orderAudience", "NEW")
    p.evaluate("()=>window.releaseView()")
    p.click("#orderPreview")
    p.wait_for_selector("#orderRun")
    assert p.is_hidden("#orderLoupe") and p.is_hidden("#orderApprove")
    assert p.eval_on_selector("#orderLoupeCanvas", "c=>c.width===1")


def _camera_conflict_entry(p, folder):
    from tests.test_studio_sidecar import packet

    raw = packet(
        "1",
        extra="""<crs:ProcessVersion>15.4</crs:ProcessVersion>
    <crs:LensProfileEnable>1</crs:LensProfileEnable>
    <crs:MaskGroupBasedCorrections><rdf:Seq><rdf:li crs:Exposure2012="6.81"/></rdf:Seq></crs:MaskGroupBasedCorrections>""",
    )
    for i in range(2):
        (folder / f"{i:02}.xmp").write_bytes(raw)
    _open_sequence(p, folder)
    p.keyboard.press("Shift+ArrowRight")
    p.click("#applyTag")
    p.click("#tags [data-mark='★★★★']")
    p.click("#exchangeOpen")
    p.click("#sidecars summary")
    p.fill("#sidecarProcess", "14.0")
    p.click("#sidecarCheck")
    p.wait_for_selector("#sidecarManage")
    return raw


def test_sidecar_pending_navigation_undo_filter_and_stale_copies(local_page):
    p, folder = local_page
    original = _camera_conflict_entry(p, folder)
    assert p.locator(".xmpDecision select").count() == 2
    assert "处理版本不同" in p.inner_text("#sidecarRows")
    p.locator(".xmpRecipe summary").first.click()
    assert "已隔离 1" in p.inner_text("#sidecarRows") and "6.81" not in p.inner_text("#sidecarRows")
    p.select_option("#sidecarScope", "flag")
    assert "无匹配" in p.inner_text("#sidecarStatus") and p.is_disabled("#sidecarDownload")
    p.click("#sidecarNext")
    assert p.eval_on_selector(".xmpDecision select", "el=>el===document.activeElement")
    options = p.locator(".xmpDecision select")
    options.first.select_option("preserve")
    first = p.locator("#sidecarRows section").first
    assert "保留原值" in first.inner_text() and "保留，图库为 4" in first.inner_text()
    p.click("#sidecarNext")
    assert options.nth(1).evaluate("el=>el===document.activeElement")
    options.nth(1).select_option("replace")
    assert p.is_enabled("#sidecarDownload")
    p.click("#sidecarUndo")
    assert options.nth(1).input_value() == "" and p.is_disabled("#sidecarDownload")
    assert "冲突待确认" in p.locator("#sidecarRows section").nth(1).inner_text()
    options.nth(1).select_option("replace")
    (folder / "01.xmp").write_bytes(original.replace(b'Rating="1"', b'Rating="3"'))
    p.once("dialog", lambda d: d.accept())
    p.click("#sidecarDownload")
    p.wait_for_selector("#sidecarStatus:has-text('重新预览')")
    assert p.is_disabled("#sidecarDownload") and not p.locator("#sidecarRows section").count()
    assert (folder / "00.xmp").read_bytes() == original


def test_sidecar_version_guard_resets_preview_and_ignores_late_answer(local_page):
    p, folder = local_page
    _camera_conflict_entry(p, folder)
    p.fill("#sidecarProcess", "15.4")
    assert p.is_hidden("#sidecarManage") and p.is_disabled("#sidecarDownload")
    p.click("#sidecarCheck")
    p.wait_for_selector("#sidecarRows:has-text('标识一致')")
    p.fill("#sidecarProcess", "bad")
    p.click("#sidecarCheck")
    p.wait_for_selector("#sidecarStatus:has-text('目标处理版本')")
    assert p.is_hidden("#sidecarManage")
    p.evaluate("""()=>{
       const orig=api;
       api=async(action,...args)=>{
         const result=await orig(action,...args);
         if(action==='sidecarPreview') await new Promise(resolve=>window.finishPreview=resolve);
         return result;
       }
    }""")
    p.fill("#sidecarProcess", "14.5")
    p.click("#sidecarCheck")
    p.wait_for_function("()=>!!window.finishPreview")
    p.fill("#sidecarProcess", "17.0")
    p.evaluate("()=>window.finishPreview()")
    assert p.is_hidden("#sidecarManage") and p.is_disabled("#sidecarDownload")
    assert p.inner_text("#sidecarRows") == ""


def _retouch_entry(p, folder):
    import shutil
    import struct
    from pathlib import Path

    from tests.test_studio_inspect import _layer_files

    _layer_files(folder)
    _open_sequence(p, folder)
    for _ in range(3):
        p.keyboard.press("Shift+ArrowRight")
    p.click("#sceneOpen")
    p.select_option("#sceneReference", "0")
    p.click("#sceneRun")
    p.click("#stackDesk summary")
    p.check("#stackConsent")
    p.click("#stackWrite")
    p.wait_for_selector("#stackReturn")
    root = Path(p.text_content("#stackLocation"))
    inbox = root / "returns"
    shutil.copyfile(root / "layers/layer-02.tif", inbox / "private.tif")
    Image.new("RGB", (640, 420), "orange").save(inbox / "private.jpg")
    header = (
        b"8BPS" + struct.pack(">H6xHIIHH", 1, 3, 16, 32, 8, 3) + struct.pack(">IIIH", 0, 0, 0, 0)
    )
    (inbox / "private.psd").write_bytes(header + bytes([65]) * (16 * 32 * 3))
    p.click("#returnDesk summary")
    p.click("#returnScan")
    p.wait_for_selector("#returnSummary:has-text('3 / 3')")
    return inbox


def test_retouch_returns_anonymous_handoff_and_lightweight_watch(local_page, stack_capacity):
    p, folder = local_page
    inbox = _retouch_entry(p, folder)
    assert "同名不同格式" in p.inner_text("#returnList")
    p.select_option("#returnFilter", "masters")
    assert p.locator("#returnList [data-entry]:visible").count() == 2
    assert "图层未知" in p.inner_text("#returnList") and "private.jpg" not in p.inner_text(
        "#returnList"
    )
    p.select_option("#returnFilter", "flat")
    assert p.locator("#returnList [data-entry]:visible").count() == 1
    p.click("#returnList button:visible")
    assert "private.jpg" in p.locator("#returnChoice option:checked").inner_text()
    p.select_option("#returnPicked", "private.tif")
    p.once("dialog", lambda d: d.accept())
    p.click("#returnRegister")
    p.wait_for_selector("#returnHistory:has-text('最后确认稿')")
    with p.expect_download() as d:
        p.click("#returnHandoff")
    raw = d.value.path().read_text()
    assert "private" not in raw and str(folder) not in raw
    report = json.loads(raw)
    assert report["registeredVersions"] == 1 and report["space"] == "sRGB" and report["bits"] == 16
    assert [layer["frame"] for layer in report["layers"] if layer["reference"]] == [1]
    assert [item["format"] for item in report["files"] if item["lastPick"]] == ["TIFF"]
    assert (
        next(item for item in report["files"] if item["format"] == "PSD")["editableLayers"] is None
    )
    p.click("#returnWatch")
    p.wait_for_selector("#returnNotice:has-text('未发现')")
    calls = []
    p.on(
        "request",
        lambda req: (
            calls.append(req.url)
            if req.method == "POST" and '"action":"stackWatch"' in (req.post_data or "")
            else None
        ),
    )
    (inbox / "private.tif").rename(inbox / "changed.tif")
    p.evaluate("""()=>{
       window.dispatchEvent(new Event("focus"));
       document.dispatchEvent(new Event("visibilitychange"));
       window.dispatchEvent(new Event("focus"));
    }""")
    p.wait_for_selector("#returnNotice:has-text('已变化')")
    assert p.is_hidden("#returnHandoff") and p.is_disabled("#returnRegister")
    assert len(calls) == 1
    p.click("#returnScan")
    p.wait_for_selector("#returnList:has-text('可能另存改名')")
    assert p.evaluate("job.revision===0")


def test_retouch_handoff_rechecks_files_even_without_focus_change(local_page, stack_capacity):
    p, folder = local_page
    inbox = _retouch_entry(p, folder)
    downloads = []
    p.on("download", lambda d: downloads.append(d))
    Image.new("RGB", (640, 420), "blue").save(inbox / "private.jpg")
    p.click("#returnHandoff")
    p.wait_for_selector("#returnNotice:has-text('已变化')")
    assert not downloads and p.is_hidden("#returnTools")
    assert p.is_disabled("#returnRegister") and p.evaluate("job.revision===0")


def _retouch_batch_entry(p, folder):
    from pathlib import Path

    _open_sequence(p, folder)
    p.keyboard.press("Shift+ArrowRight")
    p.click("#detailView")
    p.click("#exportEdit")
    p.select_option("#format", "JPEG")
    p.click("#writeOut")
    p.wait_for_selector("#destination:text('已输出 2 张')")
    p.click("#retouchGo")
    p.click("#retouchOpen")
    p.wait_for_selector("#retouchTo")
    folder = Path(p.inner_text("#retouchTo"))
    Image.new("RGB", (90, 70), "#ae493d").save(folder / "00.jpg")
    Image.new("RGB", (90, 70), "#4c8178").save(folder / "version-b.jpg")
    p.click("#retouchScan")
    p.wait_for_selector("#retouchFiles article")
    return folder


def test_retouch_recent_batch_manual_match_blind_reveal_and_immutable_version(local_page):
    p, folder = local_page
    inbox = _retouch_batch_entry(p, folder)
    assert "再保存" in p.inner_text("#retouchFiles") and p.input_value("#retouchSource") == "0"
    p.select_option("#retouchPick", "1")
    assert p.is_disabled("#retouchCompare") and "手动指定" in p.inner_text("#retouchLink")
    p.select_option("#retouchSource", "1")
    p.click("#retouchCompare")
    p.wait_for_selector("#retouchVotes")
    assert p.locator("#retouchPair img").count() == 2 and not p.inner_text("#retouchReveal")
    p.click("#retouchVotes [data-pick=A]")
    assert "为回片" in p.inner_text("#retouchReveal")
    p.select_option("#retouchSource", "0")
    assert p.is_hidden("#retouchProof")
    p.once("dialog", lambda d: d.accept())
    p.click("#retouchRegister")
    p.wait_for_selector("#retouchStatus:has-text('已登记 1 版')")
    assert p.is_disabled("#retouchRegister") and len(list(inbox.parent.glob("revision-*"))) == 1
    (inbox / "version-b.jpg").write_bytes(b"changed")
    p.click("#retouchCompare")
    p.wait_for_selector("#retouchStatus:has-text('重新核对批次')")
    assert p.is_hidden("#retouchProof") and p.is_hidden("#retouchActions")
    assert p.evaluate("job.revision===0")


def test_retouch_no_batch_and_close_does_not_restore_local_paths(local_page):
    p, folder = local_page
    _open_sequence(p, folder)
    p.click("#exchangeOpen")
    p.click("#retouchDesk summary")
    p.wait_for_selector("#retouchStatus:has-text('先在精修预览')")
    assert p.is_disabled("#retouchOpen") and p.is_disabled("#retouchScan")
    p.keyboard.press("Escape")
    p.wait_for_selector("#exchangeSheet", state="hidden")
    assert not p.text_content("#retouchTo")


def _open_vfr_entry(p, folder):
    _open_timed_clip(p, folder)
    body = ("17\n00:00:20,000 --> 00:00:34,000\n步入会场 🎞️\n新しい朝\n\n"
            "18\n00:00:22,000 --> 00:00:24,000\n台上发言")
    p.set_input_files("#fieldSrt", {"name": "event.srt", "mimeType": "text/plain",
                                    "buffer": body.encode()})
    p.select_option("#fieldFps", "vfr")
    p.click("#fieldFrames > summary")
    rows = [f"{500+i} {20000000+40000*i+1000*(i%2)}" for i in range(350)]
    p.fill("#fieldPts", "\n".join(rows + ["end 34000000"]))
    p.click("#fieldPreview")
    p.wait_for_selector("#fieldMatches:has-text('帧 500 – 850')")


def test_clip_edit_complete_index_roundtrip_and_revert(local_page):
    import csv

    from pixcull.studio_field import subtitles

    p, folder = local_page
    _open_vfr_entry(p, folder)
    assert "14 张候选" in p.inner_text("#fieldMatches")
    p.fill("#clipSearch", "新しい")
    with p.expect_download() as download:
        p.click("#clipIndex")
    with download.value.path().open(encoding="utf-8-sig") as f:
        rows = list(csv.reader(f))
    assert len(rows) == 15 and rows[14] == ["14", "14"]
    with p.expect_download() as download:
        p.click("#clipSheet")
    with download.value.path().open(encoding="utf-8-sig") as f:
        shots = list(csv.DictReader(f))
    assert [(r["索引起行"], r["索引末行"]) for r in shots] == [("1", "14"), ("3", "4")]
    assert "会场" not in str(shots) and ".jpg" not in str(shots)
    p.locator("#clipEditor summary").press("Enter")
    p.fill("#clipOut", "20")
    p.click("#clipApply")
    p.wait_for_selector("#clipEditor:has-text('出点须晚于入点')")
    assert all(p.is_disabled(i) for i in ("#clipSrt", "#clipSheet", "#clipIndex", "#fieldSave"))
    p.fill("#clipIn", "21.005")
    p.fill("#clipOut", "23")
    p.locator("#clipApply").press("Enter")
    p.wait_for_selector("#clipEditor:has-text('已更新')")
    assert "1 张候选" in p.inner_text("#fieldMatches") and p.is_enabled("#fieldSave")
    assert "帧 526 – 575" in p.inner_text("#fieldMatches")
    with p.expect_download() as download:
        p.click("#clipSheet")
    with download.value.path().open(encoding="utf-8-sig") as f:
        shots = list(csv.DictReader(f))
    assert shots[0]["原字幕序号"] == "17" and shots[0]["原始出点毫秒"] == "34000"
    assert shots[1]["重叠毫秒"] == "1000" and shots[0]["帧定位依据"] == "pts"
    p.once("dialog", lambda d: d.accept())
    with p.expect_download() as download:
        p.click("#clipSrt")
    raw = download.value.path().read_text(encoding="utf-8-sig")
    assert raw.startswith("17\n")
    assert subtitles(raw)[0] == {"start": 21.005, "end": 23, "text": "步入会场 🎞️\n新しい朝"}
    with p.expect_download() as download:
        p.click("#fieldSave")
    saved = download.value.path().read_text()
    assert "新しい朝" not in saved and "frameTable" not in saved
    assert json.loads(saved)["report"]["cues"][0]["photos"] == [2]
    p.fill("#clipOut", "34.001")
    p.click("#clipApply")
    p.wait_for_selector("#fieldMatches:has-text('超出逐帧时间表')")
    assert "帧 526" not in p.inner_text("#fieldMatches")
    p.click("#clipRestore")
    p.wait_for_selector("#clipEditor:has-text('已还原')")
    assert "14 张候选" in p.inner_text("#fieldMatches")
    assert p.evaluate("job.revision") == 0


def test_clip_bad_table_or_late_edit_never_reuses_preview(local_page):
    p, folder = local_page
    _open_vfr_entry(p, folder)
    p.click("#clipEditor summary")
    p.fill("#clipIn", "21")
    blocked = []
    def hold(route):
        if route.request.post_data_json.get("action") == "fieldReview":
            blocked.append(route)
        else:
            route.continue_()

    p.route("**/studio/api", hold)
    with p.expect_request(lambda r: r.url.endswith("/studio/api") and
                          r.post_data_json["action"] == "fieldReview"):
        p.click("#clipApply")
    p.fill("#fieldPts", "5 100\n7 200\nend 300")
    assert blocked and p.is_hidden("#clipSheet") and p.is_disabled("#fieldSave")
    with p.expect_response(lambda r: r.url.endswith("/studio/api")):
        blocked[0].continue_()
    p.unroute("**/studio/api", hold)
    p.click("#fieldPreview")
    p.wait_for_selector("#fieldClockNote:has-text('不连续')")
    assert p.is_hidden("#clipSheet") and p.is_disabled("#fieldSave")
    p.fill("#fieldVideoPoints", "3 -99")
    p.click("#fieldPreview")
    p.wait_for_selector("#fieldClockNote:has-text('每行请填')")
    p.click("#fieldReset")
    p.wait_for_selector("#fieldSave:enabled")
    assert p.is_hidden("#fieldFrames") and not p.input_value("#fieldPts")
    assert p.evaluate("job.revision") == 0



def _open_holdout(p, folder):
    from tests.test_studio_taste import _holdout_copy

    _open_sequence(p, folder)
    p.click("#tasteHub")
    p.locator("#holdoutDesk > summary").press("Enter")
    assert p.is_disabled("#holdoutRun")
    p.set_input_files("#holdoutFile", {
        "name": "demo.json", "mimeType": "application/json",
        "buffer": json.dumps(_holdout_copy()).encode(),
    })
    p.locator("#holdoutRun").press("Enter")
    p.wait_for_selector("#holdoutStatus:has-text('纳入 4 场')")


def test_holdout_anonymous_recalculation_reset_and_invalid_copy(local_page):
    p, folder = local_page
    _open_holdout(p, folder)
    assert "争议 1" in p.inner_text("#holdoutExcluded")
    assert "仅用于流程验证" in p.inner_text("#holdoutSources")
    assert p.locator("#holdoutGenre option").count() == 5
    assert "可人工复核" in p.inner_text("#holdoutAxes")
    p.select_option("#holdoutGenre", "macro")
    assert "暂时没有" in p.inner_text("#holdoutAxes")
    p.fill("#holdoutOmit", "trip_0\ntrip_1")
    assert p.is_hidden("#holdoutSave")
    p.click("#holdoutRun")
    p.wait_for_selector("#holdoutStatus:has-text('纳入 2 场')")
    assert "证据不足" in p.inner_text("#holdoutAxes section:first-child")
    assert "可人工复核" in p.inner_text("#holdoutAxes section:last-child")
    with p.expect_download() as d:
        p.click("#holdoutSave")
    raw = d.value.path().read_text()
    assert json.loads(raw)["omitted"] == 2
    assert "trip_" not in raw and "anonymous_" not in raw
    p.fill("#holdoutOmit", "unknown")
    p.click("#holdoutRun")
    p.wait_for_selector("#holdoutStatus:has-text('排除编号')")
    assert p.is_hidden("#holdoutSave")
    p.click("#holdoutClear")
    assert p.is_disabled("#holdoutRun") and "demo.json" not in p.inner_text("#holdoutDesk")
    p.set_input_files("#holdoutFile", {"name": "bad.json", "mimeType": "application/json",
                                      "buffer": b'{"sessions":[]}'})
    p.click("#holdoutRun")
    p.wait_for_selector("#holdoutStatus:has-text('80 场')")
    p.click("#tasteSheet [data-close]")
    p.click("#tasteHub")
    assert p.is_hidden("#holdoutReport") and not p.input_value("#holdoutFile")
    assert p.evaluate("job.revision") == 0


def test_holdout_cancel_discards_late_report_and_retries(local_page):
    p, folder = local_page
    _open_holdout(p, folder)
    paused = []
    def hold(route):
        if route.request.post_data_json.get("action") == "tasteHoldout":
            paused.append(route)
        else:
            route.continue_()

    p.route("**/studio/api", hold)
    with p.expect_request(lambda r: r.url.endswith("/studio/api") and
                          r.post_data_json["action"] == "tasteHoldout"):
        p.click("#holdoutRun")
    p.click("#holdoutStop")
    assert paused and p.is_hidden("#holdoutReport")
    with p.expect_response(lambda r: r.url.endswith("/studio/api") and
                           r.request.post_data_json["action"] == "tasteHoldout"):
        paused[0].continue_()
    p.unroute("**/studio/api", hold)
    p.fill("#holdoutOmit", "trip_2")
    p.click("#holdoutRun")
    p.wait_for_selector("#holdoutStatus:has-text('纳入 3 场')")
    assert p.is_visible("#holdoutSave") and p.evaluate("job.revision") == 0


def test_dialog_accessible_names_and_expanded_copy_under_forced_colors(local_page):
    p, _ = local_page
    p.emulate_media(forced_colors="active", reduced_motion="reduce")
    p.set_viewport_size({"width": 320, "height": 840})
    # Inspect the unpopulated dialog shells without firing business actions.
    probe = """(stress) => {
  const faults = {}, labels = [], hidden = [], dialogs = document.querySelectorAll('dialog');
  if (stress) {
    for (const el of document.querySelectorAll('dialog :is(h2,button,summary)')) {
      if (el.textContent.trim() && el.textContent.length < 40) el.append(' · Details & settings');
    }
  }
  for (const d of dialogs) {
    d.open = true;
    const title = document.getElementById(d.getAttribute('aria-labelledby'));
    if (!d.getAttribute('aria-label') && (!title || !d.contains(title) || !title.textContent.trim())) labels.push(d.id);
    const dx = d.scrollWidth - d.clientWidth;
    const fields = [...d.querySelectorAll('input,select,textarea,button,summary')].filter(el=>el.offsetWidth>0);
    for (const el of fields) {
      const label = el.getAttribute('aria-label') || el.getAttribute('aria-labelledby') ||
         el.labels?.length || el.title || el.textContent.trim() && el.matches('button,summary');
      if (!label) hidden.push(d.id + '/' + (el.id||el.type||el.tagName));
    }
    const overflow = fields.filter(el=>el.matches('button,summary') && el.scrollWidth>el.clientWidth+2)
      .map(el => el.id || el.textContent.trim().slice(0,14));
    if (dx>2 || overflow.length) faults[d.id]=[dx,overflow.slice(0,6)];
    d.open = false;
  }
  return {count:dialogs.length, labels, hidden, faults};
}"""
    for stress in (False, True):
        report = p.evaluate(probe, stress)
        assert report["count"] >= 33
        assert not report["labels"] and not report["hidden"], report
        assert not report["faults"], report["faults"]


def test_rating_dialog_keyboard_focus_and_large_text_without_tagging(local_page):
    p, folder = local_page
    _open_sequence(p, folder)
    p.emulate_media(forced_colors="active", reduced_motion="reduce")
    p.locator("#applyTag").press("Enter")
    dialog = p.get_by_role("dialog", name="项目标记")
    assert dialog.is_visible()
    assert dialog.get_by_role("button", name="5 星").is_visible()
    assert dialog.get_by_role("button", name="旗标").is_visible()
    p.set_viewport_size({"width": 320, "height": 670})
    p.add_style_tag(content="dialog :is(h2,button,summary) {font-size: 20px !important}")
    assert p.locator("#tags button").evaluate_all(
        "a=>a.every(b=>b.scrollWidth<=b.clientWidth+1 && b.offsetHeight>=44)"
    )
    p.locator("#tags button").first.focus()
    for _ in range(5):
        p.keyboard.press("Tab")
        assert p.evaluate("document.activeElement.closest('dialog')?.id === 'tagDialog'")
    p.keyboard.press("Escape")
    p.wait_for_function("document.activeElement.id === 'applyTag'")
    p.set_viewport_size({"width": 1280, "height": 800})
    p.locator("#toolbar .pick").press("Enter")
    p.set_viewport_size({"width": 320, "height": 560})
    p.locator("#settingsFoot button").evaluate_all("a => a.forEach(b => b.append(' · Settings'))")
    assert p.locator("#settingsFoot").evaluate(
        "d=>d.scrollWidth<=d.clientWidth+1 && [...d.querySelectorAll('button')].every("
        "b=>b.scrollWidth<=b.clientWidth+1 && b.scrollHeight<=b.clientHeight+1)"
    )
    p.locator("#settingsFoot [data-close]").press("Enter")
    assert p.is_hidden("#settings") and p.evaluate("job.revision") == 0
    assert p.get_by_label("拍摄场次编号", exact=True).count() == 1
    assert p.get_by_label("检测项目", exact=True).count() == 1


def test_sync_write_full_preserves_draft_and_keyboard_retry(local_page, monkeypatch):
    import errno

    p, folder = local_page
    _start_sync_preview(p, folder)
    p.click("#syncEdit")
    p.wait_for_selector("#applySync:enabled")
    save = studio._save
    def full(project, state):
        if state["edits"]:
            raise OSError(errno.ENOSPC, "disk full")
        return save(project, state)

    with monkeypatch.context() as fake:
        fake.setattr(studio, "_save", full)
        p.click("#applySync")
        p.wait_for_selector("#syncProblem:has-text('空间不足')")
        assert p.evaluate("job.revision") == 0
        assert p.is_disabled("#applySync")
        assert p.evaluate("document.activeElement.id") == "retrySync"
    p.keyboard.press("Enter")
    p.wait_for_selector("#applySync:enabled")
    assert p.is_checked("#syncFields input[value=exposure]")
    p.click("#applySync")
    p.wait_for_function("()=>job.revision===1")
    assert p.evaluate("job.rows.every(r=>r.recipe.exposure===0.05)")
    p.click("#undo")
    p.wait_for_function("()=>job.revision===2")
    assert p.evaluate("job.rows.every(r=>!r.recipe.exposure)")


def test_dialog_shell_escape_restores_focus_without_business_actions(local_page):
    p, _ = local_page
    p.emulate_media(reduced_motion="reduce", forced_colors="active")
    p.set_viewport_size({"width": 320, "height": 800})
    # Native keyboard boundary on the same markup, without dispatching project
    # callbacks on unopened tools. Populated workflows get separate round trips.
    ids = p.evaluate("""() => Array.from(document.querySelectorAll('dialog'), d => {
        const copy = d.cloneNode(true);
        d.replaceWith(copy);
        return copy.id;
    })""")
    for name in ids:
        p.evaluate("""id => {
            document.getElementById('openFolder').focus();
            document.getElementById(id).showModal();
        }""", name)
        assert p.evaluate("id=>document.getElementById(id).contains(document.activeElement)", name), name
        p.keyboard.press("Escape")
        p.wait_for_function("() => !document.querySelector('dialog[open]')")
        assert p.evaluate("document.activeElement.id") == "openFolder", name


def _lose_output_reply(p, folder):
    _open_sequence(p, folder)
    p.click("#detailView")
    p.click("#exportEdit")
    p.fill("#secondSide", "64")
    attempts = []
    def interrupt(route):
        body = route.request.post_data_json
        if body.get("action") != "export":
            return route.continue_()
        response = route.fetch()
        assert response.ok
        attempts.append(body["outputAttempt"])
        route.abort("failed")

    p.route("**/studio/api", interrupt)
    p.click("#writeOut")
    p.wait_for_selector("#outputRetry:visible")
    p.unroute("**/studio/api", interrupt)
    assert len(attempts) == 1
    return attempts[0]


def test_output_retry_after_lost_response_and_reload_never_republishes(local_page):
    p, folder = local_page
    attempt = _lose_output_reply(p, folder)
    project = studio._project(p.evaluate("job.id"))
    pair, = project.glob("sizes-*")
    before = {f: f.stat().st_ino for f in pair.rglob("*") if f.is_file()}
    assert before
    p.reload()
    p.click("#resume")
    p.wait_for_selector("#work")
    if not p.is_visible("#exportEdit"):
        p.click("#detailView")
    p.click("#exportEdit")
    p.wait_for_selector("#outputRetry:visible")
    p.fill("#secondSide", "128")
    p.click("#writeOut")
    p.wait_for_selector("#notice:has-text('输出条件')")
    assert list(project.glob("sizes-*")) == [pair]
    p.fill("#secondSide", "64")
    p.locator("#writeOut").press("Enter")
    p.wait_for_selector("#destination:has-text('未重复写入')")
    assert p.is_hidden("#outputRetry")
    assert p.evaluate("job.recentExport.batch") == attempt
    assert before == {f: f.stat().st_ino for f in pair.rglob("*") if f.is_file()}
    assert list(project.glob("sizes-*")) == [pair]
    assert p.evaluate("job.revision") == 0


def test_output_retry_copy_requires_explicit_confirmation(local_page):
    p, folder = local_page
    attempt = _lose_output_reply(p, folder)
    project = studio._project(p.evaluate("job.id"))
    p.once("dialog", lambda d: d.dismiss())
    p.click("#outputAgain")
    assert p.is_visible("#outputRetry")
    p.once("dialog", lambda d: d.accept())
    p.click("#outputAgain")
    assert p.is_hidden("#outputRetry")
    assert len(list(project.glob("sizes-*"))) == 1
    p.click("#writeOut")
    p.wait_for_selector("#destination:has-text('已输出两套')")
    assert p.evaluate("job.recentExport.batch") != attempt
    assert len(list(project.glob("sizes-*"))) == 2


def _start_crossover(p, folder):
    _open_sequence(p, folder)
    p.click("#cmd")
    p.fill("#command", "摄影任务盲测")
    p.press("#command", "Enter")
    p.click("#studyDesk summary")
    p.fill("#studySize", "2")
    p.select_option("#studyGenre", "wedding")


def _review_study(p, incomplete=False):
    from tests.test_photographer_crossover import HEADER, example

    rows = example()
    if incomplete:
        rows.pop()
    body = [",".join(HEADER)] + [",".join(row[k] for k in HEADER) for row in rows]
    p.set_input_files("#studyFile", {
        "name": "paired.csv", "mimeType": "text/csv", "buffer": "\r\n".join(body).encode(),
    })
    assert not p.is_checked("#studyScale") and p.is_disabled("#studyRun")
    p.check("#studyScale")
    p.locator("#studyRun").press("Enter")
    p.wait_for_selector("#studyMetrics strong")


def test_study_empty_balanced_sheet_missing_pairs_scale_and_aggregate(local_page):
    import csv

    from tests.test_photographer_crossover import HEADER

    p, folder = local_page
    _start_crossover(p, folder)
    with p.expect_download() as d:
        p.click("#studyBlank")
    with d.value.path().open(encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        assert reader.fieldnames == HEADER
        rows = list(reader)
    assert len(rows) == 4 and {r["genre"] for r in rows} == {"wedding"}
    assert {r["order"] for r in rows} == {"AB", "BA"}
    assert all(not r["consent"] and not r["person"] and not r["fatigue"] for r in rows)
    assert rows[0]["order"] == rows[0]["arm"] + rows[1]["arm"]
    _review_study(p)
    assert "95% 区间" in p.inner_text("#studyMetrics") and "B 较差 2 对" in p.inner_text("#studyMetrics")
    with p.expect_download() as d:
        p.click("#studySave")
    text = d.value.path().read_text()
    assert "P000" not in text and json.loads(text)["fatigueScale"] == [1, 7]
    p.fill("#studySize", "7")
    assert p.is_disabled("#studyRun") and p.is_disabled("#studySave")
    p.fill("#studySize", "4")
    _review_study(p, True)
    assert "区间暂不估算" in p.inner_text("#studyMetrics")
    assert "未配齐 1" in p.inner_text("#studyCount")
    assert "顺序不平衡" in p.inner_text("#studyCount")
    assert p.is_disabled("#pairedExport")
    p.set_input_files("#studyFile", {"name": "quick.json", "mimeType": "application/json",
                                     "buffer": b'[{"score":10}]'})
    assert p.is_disabled("#studySave") and p.is_disabled("#studyRun")
    p.check("#studyScale")
    p.click("#studyRun")
    p.wait_for_selector("#studyStatus:has-text('七级量表模板')")
    p.click("#pairedDesk [data-close]")
    p.wait_for_function("() => !studyFile.value")
    assert not p.input_value("#studyFile") and p.evaluate("job.revision") == 0


def test_output_pressure_explains_batch_rollback_and_retry(local_page, monkeypatch):
    p, folder = local_page
    entered, resume = threading.Event(), threading.Event()
    samples = []

    def pressure(project):
        samples.append(project)
        if len(samples) == 2:
            entered.set()
            resume.wait(8)
            return "pressure"
        return None

    _open_sequence(p, folder)
    p.keyboard.press("Control+a")
    assert p.evaluate("chosen.size") == 14
    p.click("#detailView")
    p.click("#exportEdit")
    project = studio._project(p.evaluate("job.id"))
    monkeypatch.setattr(studio, "_analysis_pause", pressure)
    try:
        p.click("#writeOut")
        assert entered.wait(5)
        assert "14 份副本" in p.inner_text("#destination")
        assert p.is_disabled("#writeOut")
    finally:
        resume.set()
    p.wait_for_selector("#destination:has-text('已取消整批输出')")
    assert not list(project.glob("*develop-*"))
    assert p.is_visible("#outputRetry")
    p.locator("#writeOut").press("Enter")
    p.wait_for_selector("#destination:has-text('已输出 14 张')")
    assert p.is_hidden("#outputRetry")
    assert len(list(project.glob("develop-*"))) == 1
    assert len(samples) == 16 and p.evaluate("job.revision") == 0


def test_ingest_pages_source_binding_and_independent_capacity(local_page, monkeypatch):
    from pixcull import studio_ingest

    p, folder = local_page
    usage = studio_ingest.shutil.disk_usage
    monkeypatch.setattr(
        studio_ingest.shutil, "disk_usage",
        lambda path: usage(path)._replace(free=0) if path == folder.parent / "backup" else usage(path),
    )
    main, backup = _open_ingest(p, folder)
    assert "A06" in p.inner_text("#ingestOrigin") and "Main" in p.inner_text("#ingestOrigin")
    assert "还差" in p.inner_text("#ingestTargets")
    assert p.is_visible("[data-storage=main]") and p.is_hidden("[data-storage=backup]")
    p.locator("#ingestLabel").press("Enter")
    assert p.locator("#ingestMembers section").count() == 8
    assert "关联 00.jpg" in p.inner_text("#ingestMembers")
    p.locator("#ingestNext").press("Enter")
    p.wait_for_selector("#ingestRange:has-text('9–14')")
    assert p.locator("#ingestRange").evaluate("el=>el===document.activeElement")
    assert p.is_disabled("#ingestNext") and p.locator("#ingestMembers section").count() == 6
    p.locator("#ingestPrev").press("Enter")
    p.wait_for_selector("#ingestRange:has-text('1–8')")
    p.fill("#ingestRoll", "changed")
    assert p.is_hidden("#ingestEvents") and p.is_hidden("#ingestOrigin")
    assert not p.text_content("#ingestMembers") and not p.text_content("#ingestOrigin")
    assert not list(main.iterdir()) and not list(backup.iterdir())


def test_ingest_pressure_stops_before_next_file_and_requires_manual_resume(local_page, monkeypatch):
    from pixcull.studio_resources import Budget

    p, folder = local_page
    for i in range(14, 64):
        Image.new("RGB", (36, 30), (80, 50, i)).save(folder / f"{i:02}.jpg")
    policy = Budget(probe=lambda: (0, 1))
    monkeypatch.setattr(studio, "budget", policy)
    main, backup = _open_ingest(p, folder)
    attempts = []
    def high_pressure(path):
        attempts.append(path)
        return len(attempts) == 2

    monkeypatch.setattr(policy, "suspend_analysis", high_pressure)
    p.once("dialog", lambda d: d.accept())
    p.click("[data-storage=main]")
    p.wait_for_selector("#ingestStatus:has-text('复制已暂停')")
    first, = main.rglob("*.jpg")
    original = first.stat().st_ino
    assert p.inner_text("[data-storage=main]") == "继续复制"
    p.click("#ingestRefresh")
    p.wait_for_selector("#ingestStatus:has-text('不计双备份')")
    assert len(attempts) == 2 and not list(backup.iterdir())
    p.once("dialog", lambda d: d.accept())
    p.click("[data-storage=main]")
    p.wait_for_selector("#ingestTargets:has-text('待回读')", timeout=15000)
    assert len(attempts) == 66 and first.stat().st_ino == original
    assert len(list(main.rglob("*.jpg"))) == 64 and len(list(main.rglob("*.XMP"))) == 1
    assert not list(backup.iterdir())


def _exchange_offline_fixture(p, folder, tmp_path):
    Image.new("RGB", (1200, 800), (31, 93, 187)).save(folder / "00.jpg")
    _open_sequence(p, folder)
    p.click("#exchangeOpen")
    p.select_option("#exchangeRole", "client")
    p.check("#compactPack")
    with p.expect_download() as pack:
        p.click("#exchangeCreate")
    site = tmp_path / "offline-compact.html"
    pack.value.save_as(site)
    with p.expect_download() as part:
        p.click("#exchangeHistory button:has-text('保存细节')")
    return site, json.loads(part.value.path().read_text())


def test_smart_preview_real_source_disconnect_detail_race_and_feedback(local_page, tmp_path):
    p, folder = local_page
    site, detail = _exchange_offline_fixture(p, folder, tmp_path)
    moved = folder.rename(folder.parent / "offline")
    before = {f.name: f.read_bytes() for f in moved.iterdir()}
    guest = p.context.browser.new_page(viewport={"width": 320, "height": 790}, has_touch=True)
    remote = []
    guest.on("request", lambda r: remote.append(r.url) if r.url.startswith(("http:", "https:")) else None)
    try:
        guest.context.set_offline(True)
        guest.goto(site.as_uri())
        guest.set_default_timeout(7000)
        info = guest.locator(".previewInfo")
        info.locator("summary").tap()
        assert "360 × 240" in info.inner_text() and "生成于" in info.inner_text()
        for scheme in ("dark", "light"):
            guest.emulate_media(color_scheme=scheme)
            contrast = info.evaluate(r"""(el) => {
                const luminance = rgb => rgb.match(/\d+/g).slice(0,3).map(v=>Number(v)/255)
                  .map(x=>x<=0.04045?x/12.92:((x+0.055)/1.055)**2.4)
                  .reduce((n,v,i)=>n+v*[0.2126,0.7152,0.0722][i],0);
                const bg=luminance(getComputedStyle(el).backgroundColor);
                return [...el.querySelectorAll('summary,small')].map(n=>{
                  const fg=luminance(getComputedStyle(n).color);
                  return (Math.max(bg,fg)+0.05)/(Math.min(bg,fg)+0.05);
                });
            }""")
            assert len(contrast) == 2 and min(contrast) >= 4.5
        guest.locator("article select").select_option("keep")
        guest.get_by_role("textbox").fill("保留构图")
        zoom = guest.locator("article button[aria-pressed]").filter(has_text="放大")
        zoom.tap()
        picker = guest.locator("article input[type=file]")

        def send(data):
            picker.set_input_files({
                "name": "detail.json", "mimeType": "application/json",
                "buffer": json.dumps(data).encode(),
            })

        send(detail)
        guest.get_by_text("细节已载入").wait_for()
        assert "1200 × 800" in info.inner_text() and "360 × 240" not in info.inner_text()
        send(detail | {"preview": detail["preview"] | {"size": [1, 1]}})
        guest.get_by_text("细节文件不匹配").wait_for()
        assert "360 × 240" in info.inner_text()
        send({k: v for k, v in detail.items() if k != "preview"})
        guest.get_by_text("细节已载入").wait_for()
        assert "未提供生成时间" in info.inner_text()
        guest.evaluate("""() => {
          const read = File.prototype.text;
          File.prototype.text = async function(){
            await new Promise(ok=>window.resumeDetail=ok);
            return read.call(this);
          };
        }""")
        send(detail)
        guest.wait_for_function("() => !!window.resumeDetail")
        guest.get_by_text("适合窗口", exact=True).tap()
        zoom.tap()
        guest.evaluate("() => window.resumeDetail()")
        guest.wait_for_function("() => document.querySelector('article img').naturalWidth===360")
        assert "360 × 240" in info.inner_text()
        assert guest.evaluate("document.documentElement.scrollWidth<=innerWidth+1")
        with guest.expect_download() as reply:
            guest.locator("header button").press("Enter")
        votes = json.loads(reply.value.path().read_text())["answers"]
        assert votes[0]["vote"] == "keep" and votes[0]["note"] == "保留构图"
        assert not remote
        assert "photo" not in votes[0] and "preview" not in votes[0]
    finally:
        guest.close()
    uid = p.evaluate("job.id")
    with pytest.raises(ValueError, match="原片"):
        studio.command({
            "action": "export", "id": uid, "revision": 0, "indices": [0],
            "kind": "JPEG", "side": 128, "outputAttempt": "f" * 32,
        })
    assert not list(studio._project(uid).glob("*develop-*"))
    assert before == {f.name: f.read_bytes() for f in moved.iterdir()}


def _move_for_relink(p, folder):
    _open_sequence(p, folder)
    p.keyboard.press("Control+a")
    p.click("#exchangeOpen")
    p.select_option("#exchangeRole", "assistant")
    with p.expect_download():
        p.click("#exchangeCreate")
    moved = folder.rename(folder.parent / "replacement")
    (moved / "01.jpg").write_bytes((moved / "01.jpg").read_bytes()[::-1])
    (moved / "04.jpg").rename(moved / "elsewhere.jpg")
    p.click(".sourceRelink summary")
    p.fill(".sourceRelink input[type=text]", str(moved))
    p.click(".sourceRelink button:text('检查原片')")
    p.wait_for_selector(".sourceRelink:has-text('同大小异片')")
    return moved


def test_relink_shows_sampling_conflicts_hidden_choices_and_recheck(local_page, monkeypatch):
    from pixcull.studio_resources import Budget

    p, folder = local_page
    monkeypatch.setattr(studio, "budget", Budget(probe=lambda: (0, 1)))
    moved = _move_for_relink(p, folder)
    panel = p.locator(".sourceRelink")
    apply = panel.get_by_text("重联勾选原片", exact=True)
    panel.locator("input[type=checkbox]:enabled").first.check()
    assert apply.is_enabled()
    panel.locator("[data-range=issues]").press("Enter")
    assert panel.locator(".pcCheck:visible").count() == 2
    assert "大小相同，内容已改变" in panel.inner_text() and "未显示" in panel.inner_text()
    assert apply.is_disabled()
    panel.locator("[data-range=sample]").press("Enter")
    assert panel.locator(".pcCheck:visible").count() == 5
    panel.locator("[data-range=all]").press("Enter")
    assert panel.locator(".pcCheck:visible").count() == 14
    (moved / "00.jpg").write_bytes((moved / "00.jpg").read_bytes()[::-1])
    apply.press("Enter")
    p.wait_for_selector(".sourceRelink:has-text('重新预览重联')")
    assert p.evaluate("job.revision===0") and not panel.locator(".pcCheck").count()


def test_offline_denied_file_has_explicit_validated_paste_and_no_hidden_draft(local_page, tmp_path):
    p, folder = local_page
    site, detail = _exchange_offline_fixture(p, folder, tmp_path)
    guest = p.context.browser.new_page(viewport={"width": 320, "height": 800})
    try:
        guest.add_init_script("""File.prototype.text=async()=>{
            throw new DOMException("offline","NotReadableError");
        };""")
        guest.goto(site.as_uri())
        guest.context.set_offline(True)
        guest.set_default_timeout(6000)
        blocked = {"name": "denied.json", "mimeType": "application/json", "buffer": b"blocked"}
        guest.get_by_text("放大", exact=True).click()
        picker = guest.locator("article input[type=file]")
        field = guest.get_by_label("粘贴细节 JSON")
        picker.set_input_files(blocked)
        field.fill(json.dumps(detail | {"batch": "wrong"}))
        guest.get_by_text("核对细节文本").click()
        guest.get_by_text("细节文件不匹配").wait_for()
        assert not field.input_value() and field.is_hidden()
        picker.set_input_files(blocked)
        field.fill(json.dumps(detail))
        guest.get_by_text("核对细节文本").click()
        guest.get_by_text("细节已载入").wait_for()
        assert not field.input_value() and field.is_hidden()
        guest.locator("article select").select_option("keep")
        with guest.expect_download() as reply:
            guest.locator("header button").press("Enter")
        text = reply.value.path().read_text()
        guest.reload()
        guest.get_by_text("继续上次评片").click()
        guest.locator("#resume").set_input_files(blocked)
        votes = guest.get_by_label("粘贴意见 JSON")
        votes.fill(text)
        guest.get_by_text("核对意见文本").click()
        guest.locator("#restore").wait_for()
        assert not votes.input_value() and guest.locator("article select").input_value() == ""
        guest.click("#restore")
        assert guest.locator("article select").input_value() == "keep"
    finally:
        guest.close()


def _bandwidth_desk(p):
    p.keyboard.press("Control+k")
    p.fill("#command", "低带宽")
    p.press("#command", "Enter")
    p.wait_for_selector("#thumbDesk[open] #thumbApply:enabled")


def test_bandwidth_lost_disk_manual_retry_and_draft_survives_clear(local_page):
    p, folder = local_page
    _open_sequence(p, folder)
    p.keyboard.press("Shift+ArrowRight")
    _bandwidth_desk(p)
    p.select_option("#thumbParallel", "1")
    p.click("#thumbApply")
    p.wait_for_selector("#thumbResult:has-text('已应用')")
    p.click("#thumbDesk [data-close]")
    before = p.evaluate("[job.revision,[...chosen]]")
    seen = []
    p.on("request", lambda req: seen.append(req.url) if "/studio/large/" in req.url else None)
    moved = folder.rename(folder.parent / "offline")
    p.click("#detailView")
    p.wait_for_selector("#big[data-failed]")
    _bandwidth_desk(p)
    p.wait_for_selector("#thumbRetry")
    assert len(seen) == 1
    moved.rename(folder)
    p.locator("#thumbRetry").press("Enter")
    p.wait_for_function("() => big.naturalWidth>0 && !big.dataset.failed")
    assert len(seen) == 2 and p.locator("#big").get_attribute("alt") == "01.jpg"
    p.click("#thumbRefresh")
    p.wait_for_selector("#cachedViews:has-text('1 张')")
    p.click("#thumbDesk [data-close]")
    p.wait_for_selector("#thumbDesk", state="hidden")
    p.wait_for_selector("#edit-exposure:enabled")
    p.locator("#edit-exposure").press("ArrowRight")
    p.wait_for_selector("#big[src^='blob:']")
    draft = p.input_value("#edit-exposure")
    _bandwidth_desk(p)
    p.once("dialog", lambda d: d.accept())
    p.click("#thumbClear")
    p.wait_for_selector("#thumbResult:has-text('已清空')")
    assert "0 张" in p.inner_text("#cachedViews") and "0 张" in p.inner_text("#cachedTiles")
    p.click("#thumbDesk [data-close]")
    assert before == p.evaluate("[job.revision,[...chosen]]")
    assert p.input_value("#edit-exposure") == draft
    assert p.evaluate("editDrafts.has(draftKey(active))")


def test_offline_pressure_discards_partial_batch_then_manual_retry(local_page, monkeypatch):
    from pixcull.studio_resources import Budget

    p, folder = local_page
    gate = Budget(probe=lambda: (0, 1))
    monkeypatch.setattr(studio, "budget", gate)
    calls = []

    def pressure(project):
        calls.append(project)
        return len(calls) == 3

    monkeypatch.setattr(gate, "suspend_analysis", pressure)
    _open_sequence(p, folder)
    p.keyboard.press("Control+a")
    p.click("#exchangeOpen")
    p.select_option("#exchangeRole", "assistant")
    p.click("#exchangeCreate")
    p.wait_for_selector("#exchangeHint:has-text('已取消离线预览')")
    uid = p.evaluate("job.id")
    state = {"action": "exchangeList", "id": uid, "revision": 0}
    assert not studio.command(state)["batches"]
    assert len(calls) == 3 and gate._active == 0
    with p.expect_download():
        p.locator("#exchangeCreate").press("Enter")
    assert len(studio.command(state)["batches"]) == 1 and len(calls) == 17


def test_ingest_queue_drives_priority_and_waits_after_completion(local_page):
    p, folder = local_page
    main, backup = _open_ingest(p, folder)
    p.click("#copyQueue summary")
    p.click("#queueAdd")
    p.wait_for_selector("#queueRows section:nth-child(2)")
    p.locator("#queueRows section").last.get_by_text("置顶").press("Enter")
    p.wait_for_selector("#queueRows section:first-child strong:has-text('备份')")
    p.click("#copyQueue summary")
    p.once("dialog", lambda d: d.accept())
    p.click("[data-storage=main]")
    p.wait_for_selector("#ingestStatus:has-text('更优先')")
    assert p.is_visible("#queueRows") and not list(main.iterdir())
    p.locator("#queueRows section").first.get_by_text("暂缓").click()
    p.wait_for_selector("#queueRows section:nth-child(2) span:text('优先')")
    p.once("dialog", lambda d: d.accept())
    p.click("[data-storage=backup]")
    p.wait_for_selector("#ingestStatus:has-text('此目标已暂缓')")
    assert not list(backup.iterdir())
    p.locator("#queueRows section").last.get_by_text("前往确认").press("Enter")
    p.once("dialog", lambda d: d.accept())
    p.locator("[data-storage=main]").press("Enter")
    p.wait_for_selector("[data-storage=main]:has-text('逐文件回读')")
    assert not list(backup.iterdir())
    p.click("[data-storage=main]")
    p.wait_for_selector("#queueRows section:nth-child(2):has-text('回读通过')")
    p.locator("#queueRows section").first.get_by_text("恢复排队").click()
    p.wait_for_selector("#queueRows section:first-child span:text('优先')")
    assert len(list(main.rglob("*.jpg"))) == 14 and not list(backup.iterdir())


def _open_wedding_clocks(page, folder):
    from datetime import datetime, timedelta

    from PIL import ImageDraw

    start = datetime(2026, 5, 4, 23, 59, 30)
    for i, (sec, fraction) in enumerate(
        [(0, "0"), (2, "0"), (100, "0"), (102, "1"), (50, "0"), (52, "2"), (80, "0"), (82, "3")]
    ):
        ex = Image.Exif()
        ex[42033] = "private_" + ("A" if i % 2 == 0 else "B")
        ex[36867] = (start + timedelta(seconds=sec)).strftime("%Y:%m:%d %H:%M:%S")
        ex[37521] = fraction
        image = Image.new("RGB", (640, 480), (32 + 8 * i, 54, 74))
        draw = ImageDraw.Draw(image)
        center = 180 + i * 26
        draw.ellipse((center - 130, 86, center + 130, 346), fill=(232, 183, 109))
        draw.polygon(
            [(0, 240 + i * 12), (298, 214), (640, 426 - i * 17), (640, 480), (0, 480)],
            fill=(35, 52, 53),
        )
        image.save(folder / f"{i:02}.jpg", exif=ex)
    _open_sequence(page, folder)
    page.click("#fieldOpen")
    page.click("#eventDesk > summary")
    page.set_input_files(
        "#eventFile",
        {
            "name": "roles.csv",
            "mimeType": "text/csv",
            "buffer": (
                "\ufeff任务,环节,主机,副机,亲属代号,称谓,最低,优先级\n"
                "W1,交换戒指,A,B,F1+F2,母亲+母亲,1,不可重拍\nW2,合影,A,B,?,亲友,1,重要"
            ).encode(),
        },
    )
    page.wait_for_selector("#eventFileNote:has-text('已填入')")
    page.fill(
        "#eventChoices",
        (
            "W1,5,A,LEAD,入选,在场+在场,,,\nW1,6,B,SIDE,备选,在场+闭眼,,,\n"
            "W1,7,A,LEAD,入选,在场+在场,,,\nW1,8,B,SIDE,入选,缺席+遮挡,,,"
        ),
    )
    page.click("#eventFlashDesk summary")
    page.fill("#eventFlashes", "S,1,2\nS,3,4")
    page.fill("#eventLimit", "1")
    page.click("#eventReview")
    page.wait_for_selector("#eventDesk:not([aria-busy]) #eventStatus:not(:empty)")
    assert page.locator("#eventResults .weddingPair").count(), page.inner_text("#eventStatus")


def test_event_pair_pin_drift_identity_and_late_opinions(local_page, monkeypatch):
    from pixcull import studio_thumbnails
    from pixcull.studio_resources import Budget

    # This is the eight-source success path. The pressure path has its own retry test.
    monkeypatch.setattr(studio, "budget", Budget(probe=lambda: (0, 1)))
    monkeypatch.setattr(studio_thumbnails, "budget", studio.budget)
    p, folder = local_page
    _open_wedding_clocks(p, folder)
    p.set_viewport_size({"width": 320, "height": 740})
    text = p.inner_text("#eventSummary")
    assert "跨午夜" in text and "1000 ppm" in text and "第三对" in text
    assert "超出上限 1 张" in text and "private_" not in text
    review = p.inner_text("#eventResults")
    assert "母亲 · F2 闭眼" in review and "母亲 · F1 缺席" in review
    assert "未知 · 遮挡" in review and "含待确认亲属" in review
    p.press(".weddingPair summary", "Enter")
    p.wait_for_selector(".weddingPair p:has-text('晚 150 毫秒')")
    p.wait_for_function(
        "()=>[...document.querySelectorAll('.anglePreview img')].every(i=>i.naturalWidth)"
    )
    p.evaluate("window.fixedFirst=document.querySelector('.anglePreview img')")
    p.locator(".angleColumns select").nth(1).select_option("1")
    assert p.evaluate("fixedFirst===document.querySelector('.anglePreview img')")
    assert "30250 毫秒" in p.inner_text(".weddingPair p")
    assert p.evaluate("fieldSheet.scrollWidth<=fieldSheet.clientWidth+1")
    p.fill("#eventFlashes", "S,3,4\nS,1,2")
    assert not p.locator(".weddingPair").count()
    p.click("#eventReview")
    p.wait_for_selector("#eventStatus:has-text('重置')")
    assert p.input_value("#eventChoices") and p.evaluate("job.revision===0")


def test_event_wedding_single_voice_dismiss_and_withdraw(local_page):
    p, folder = local_page
    _open_sequence(p, folder)
    p.set_viewport_size({"width": 320, "height": 740})
    p.keyboard.press("Control+k")
    p.fill("#command", "婚礼")
    p.press("#command", "Enter")
    p.fill("#eventRoster", "W,誓言,A,B,F,新人,1,不可重拍")
    p.fill("#eventChoices", "W,1,B,TWO,备选,在场,,,\nW,1,B,ONE,入选,在场,,,")
    p.click("#eventReview")
    p.wait_for_selector(".eventTask:has-text('不一致')")
    assert "副机独有" in p.inner_text(".eventTask")
    p.click(".eventVoice summary")
    p.click(".eventVoice button:has-text('驳回')")
    assert "请先填写" in p.inner_text(".eventVoice")
    p.fill(".eventVoice input", '遮挡,"待确认"')
    p.once("dialog", lambda d: d.accept())
    p.click(".eventVoice button:has-text('驳回')")
    assert not p.locator(".eventTask").count()
    p.click("#eventReview")
    p.wait_for_selector(".eventTask:has-text('已驳回')")
    assert '遮挡,"待确认"' in p.inner_text(".eventTask")
    p.click(".eventVoice summary")
    p.once("dialog", lambda d: d.accept())
    p.click(".eventVoice button:has-text('撤回')")
    p.click("#eventReview")
    p.wait_for_selector(".eventTask:has-text('数量满足')")
    assert "ONE" in p.inner_text(".eventTask") and "TWO" not in p.inner_text(".eventTask")
    p.click("#fieldSheet [data-close]")
    p.wait_for_function("()=>!eventRoster.value&&!eventChoices.value&&!eventFile.value")
    assert p.evaluate("job.revision===0")


def test_event_wedding_reject_file_and_ignore_slow_import(local_page):
    p, folder = local_page
    _open_sequence(p, folder)
    p.click("#fieldOpen")
    p.click("#eventDesk > summary")
    p.click("#eventExample")
    before = p.input_value("#eventRoster")
    file = {"name": "new.csv", "mimeType": "text/csv", "buffer": b"\xff"}
    p.set_input_files("#eventFile", file)
    p.wait_for_selector("#eventFileNote:has-text('另存')")
    assert p.input_value("#eventRoster") == before
    p.evaluate("()=>{File.prototype.arrayBuffer=()=>new Promise(r=>window.finishCSV=r)}")
    p.set_input_files("#eventFile", file)
    p.wait_for_function("()=>!!window.finishCSV")
    p.fill("#eventLimit", "4")
    p.evaluate("finishCSV(new TextEncoder().encode('late').buffer)")
    p.wait_for_selector("#eventFile:enabled")
    assert p.input_value("#eventRoster") == before and p.input_value("#eventChoices")
    p.evaluate("delete window.finishCSV")
    p.set_input_files("#eventFile", file)
    p.wait_for_function("()=>!!window.finishCSV")
    p.click("#fieldSheet [data-close]")
    p.wait_for_function("()=>!eventRoster.value")
    p.click("#fieldOpen")
    p.click("#eventDesk > summary")
    assert p.is_enabled("#eventFile")
    p.evaluate("finishCSV(new TextEncoder().encode('closed').buffer)")
    assert not p.input_value("#eventRoster")


def test_event_wedding_pressure_retry_keeps_worksheet(local_page, monkeypatch):
    from pixcull import studio_event

    p, folder = local_page
    _open_sequence(p, folder)
    p.click("#fieldOpen")
    p.click("#eventDesk > summary")
    p.fill("#eventRoster", "W,合影,A,B,F,亲友,1,重要")
    votes = "\n".join(f"W,{n},A,LEAD,入选,在场,,," for n in range(1, 10))
    p.fill("#eventChoices", votes)
    read, original = [], studio_event.digest

    def counted(path):
        read.append(path)
        return original(path)

    monkeypatch.setattr(studio_event, "digest", counted)
    monkeypatch.setattr(studio, "_analysis_pause", lambda p: "pressure")
    p.click("#eventReview")
    p.wait_for_selector("#eventStatus:has-text('系统资源紧张')")
    assert len(read) == 7 and p.input_value("#eventChoices") == votes
    assert not p.locator(".eventTask").count()
    monkeypatch.setattr(studio, "_analysis_pause", lambda p: None)
    p.click("#eventReview")
    p.wait_for_selector(".eventTask:has-text('数量满足')")
    assert len(read) == 16 and p.evaluate("job.revision===0")


def _rush_queue(p, folder):
    _open_sequence(p, folder)
    p.click("#openBrief")
    p.fill("#briefText", "敬茶 3张")
    p.fill("#briefLimit", "3")
    p.click("#briefParse")
    for i in range(3):
        p.click(f"#briefPhotos [data-photo='{i}']")
    p.click("#briefPlan")
    p.once("dialog", lambda d: d.accept())
    p.click("#briefApply")
    p.wait_for_selector("#briefSheet", state="hidden")
    p.click("#frame0")
    p.click("#frame2", modifiers=["Shift"])
    p.click("#exchangeOpen")
    p.select_option("#exchangeRole", "editor")
    p.click("#rushDesk summary")
    p.fill("#rushDue", "2028-05-04T15:30")
    p.select_option("#rushSize", "4")
    p.click("#rushEarlier summary")
    p.fill("#rushDeadlines", "3,2028-05-04T13:00\n2,2028-05-04T14:00")
    p.click("#rushPlan")
    p.wait_for_selector("#rushParts [data-priority=standard]")


def test_rush_resume_after_close_does_not_replace_gallery_selection(local_page):
    p, folder = local_page
    _rush_queue(p, folder)
    p.set_viewport_size({"width": 320, "height": 740})
    texts = p.locator("#rushParts .pcRow").all_inner_texts()
    assert len(texts) == 3 and "原片 3" in texts[0] and "普通" in texts[2]
    p.once("dialog", lambda d: d.accept())
    with p.expect_download() as result:
        p.locator("#rushParts button").first.click()
    assert "2028-05-04" not in result.value.path().read_text()
    p.wait_for_selector("#rushParts:has-text('再次下载')")
    p.click("#exchangeSheet [data-close]")
    p.click("#frame6")
    p.keyboard.press("Control+k")
    p.fill("#command", "快修分包")
    p.press("#command", "Enter")
    p.wait_for_selector("#rushSaved")
    p.select_option("#rushSaved", index=1)
    p.wait_for_selector("#rushParts:has-text('再次下载')")
    assert "2 包待生成" in p.inner_text("#rushStatus")
    assert p.evaluate("[...chosen]") == [6]
    assert p.input_value("#rushSize") == "4"
    assert p.evaluate("exchangeSheet.scrollWidth<=exchangeSheet.clientWidth+1")
    p.once("dialog", lambda d: d.accept())
    with p.expect_download():
        p.click("#rushParts [data-priority=standard] button")
    p.wait_for_selector("#rushStatus:has-text('1 包待生成')")
    assert p.locator("#rushParts [data-state=ready]").count() == 2
    p.fill("#rushDeadlines", "2,错")
    p.click("#rushPlan")
    assert "格式有误" in p.inner_text("#rushStatus")
    assert p.locator("#rushParts button").count() == 0
    p.select_option("#rushSaved", index=0)
    assert "图库选区" in p.inner_text("#rushScope")
    assert not p.input_value("#rushDeadlines") and p.evaluate("job.revision===1")


def test_rush_shortcut_respects_device_only_mode(local_page):
    p, folder = local_page
    _open_sequence(p, folder)
    p.click("#exchangeOpen")
    p.check("#deviceMode")
    p.click("#exchangeSheet [data-close]")
    p.keyboard.press("Control+k")
    p.fill("#command", "快修")
    p.press("#command", "Enter")
    p.wait_for_selector("#exchangeSheet[open]")
    assert p.is_checked("#deviceMode") and p.is_hidden("#rushDesk")
    assert p.is_disabled("#exchangeCreate")
    assert p.evaluate("job.revision===0")


def _race_sheet(page, folder):
    _open_sequence(page, folder)
    page.keyboard.press("Control+k")
    page.fill("#command", "赛事候选")
    page.press("#command", "Enter")
    page.select_option("#eventKind", "sport")


def _race_conflicts(page, folder):
    _race_sheet(page, folder)
    page.fill(
        "#eventRoster",
        (
            "R1,决赛,甲组,4,007,P1,1,已授权,1,\nR2,决赛,甲组,4,007,P2,1,已授权,2,\n"
            "R3,重赛,甲组,2,007,P3,1,已授权,,015"
        ),
    )
    page.fill(
        "#eventChoices",
        (
            "R1,1,A,LEAD,入选,已核号,起跑,P1,\nR2,2,B,SIDE,入选,多人同框,交接,P2,\n"
            "R3,3,C,LEAD,入选,已核号,冲线,P1,"
        ),
    )
    page.click("#eventReview")
    page.wait_for_selector(".sportCheck")


def test_race_confirmation_jump_withdraw_and_scope(local_page):
    p, folder = local_page
    _race_conflicts(p, folder)
    p.set_viewport_size({"width": 320, "height": 740})
    p.click(".sportManifest summary")
    p.wait_for_selector(".sportManifest button")
    assert "多人同框" in p.inner_text(".sportManifest") and "收件代号不符" in p.inner_text(
        ".sportManifest"
    )
    p.locator(".sportManifest button").nth(1).press("Enter")
    assert "R2" in p.evaluate("document.activeElement.textContent")
    first = p.locator(".sportCheck").first
    first.locator("input").first.fill("P2")
    first.locator("input").nth(1).fill("核对第一棒")
    first.locator("button").click()
    assert "请核对代号" in first.inner_text()
    first.locator("input").first.fill("P1")
    first.locator("input").nth(1).fill("第\u200b一棒")
    first.locator("button").click()
    assert "不可见字符" in first.inner_text()
    first.locator("input").nth(1).fill("核对第一棒")
    first.locator("button").click()
    p.wait_for_selector(".sportCheck:has-text('已确认 P1')")
    assert "数量满足" in p.locator(".eventTask").first.inner_text()
    assert "同场同组重号" in p.locator(".eventTask").nth(1).inner_text()
    assert "换号" in p.locator(".eventTask").nth(2).inner_text()
    assert p.evaluate("fieldSheet.scrollWidth<=fieldSheet.clientWidth+1")
    first.locator("button").click()
    p.wait_for_selector(".sportCheck input")
    assert "缺 1 张" in p.locator(".eventTask").first.inner_text()
    assert p.evaluate("job.revision===0")


def _race_bib_entry(page, folder):
    from PIL import ImageDraw, ImageFont

    picture = Image.new("RGB", (640, 240), "white")
    font_path = "/System/Library/Fonts/Supplemental/Arial Bold.ttf"
    try:
        font = ImageFont.truetype(font_path, 186)
    except OSError:
        font = ImageFont.load_default(size=146)
    ImageDraw.Draw(picture).text((85, 8), "0072", font=font, fill="black")
    picture.save(folder / "00.jpg", quality=95)
    _race_sheet(page, folder)
    page.fill("#eventRoster", "X,预赛,甲,1,0072,A,1,已授权\nY,重赛,甲,1,0072,B,1,已授权")
    page.fill("#eventChoices", "X,1,主,P,入选,逆光,冲线,A,\nY,2,副,Q,备选,侧身,起跑,B,")
    page.click("#eventReview")
    page.locator(".eventCrop summary").first.click()
    page.wait_for_selector(".eventCrop .bibRead:enabled")


def test_race_ocr_evidence_never_auto_changes_vote_or_other_round(local_page, monkeypatch):
    from pixcull import studio_bib

    def probe(raw):
        assert raw.startswith(b"\x89PNG")
        return [{"text": "0072", "rect": [0.1, 0.2, 0.6, 0.5]}]

    monkeypatch.setattr(studio_bib, "_read", probe)
    p, folder = local_page
    _race_bib_entry(p, folder)
    p.set_viewport_size({"width": 320, "height": 800})
    old = p.input_value("#eventChoices")
    p.click(".bibRead:visible")
    p.wait_for_selector(".bibMatches:has-text('前导零')")
    assert "未识别" in p.locator(".eventCrop[open]").inner_text()
    assert not p.locator(".bibMatches button").count()
    assert p.input_value("#eventChoices") == old
    assert not p.input_value(".eventCrop[open] input:not([type=range])")
    p.fill(".eventCrop[open] input:not([type=range])", "0072")
    assert p.evaluate("fieldSheet.scrollWidth<=fieldSheet.clientWidth+1")
    p.once("dialog", lambda d: d.accept())
    p.click(".eventCrop[open] button:has-text('写入本场')")
    assert p.input_value("#eventChoices").startswith(old + "\n")
    assert p.input_value("#eventChoices").count("Y,") == 1
    p.click("#eventReview")
    p.wait_for_selector(".eventTask:has-text('数量满足')")
    assert "未识别 · 侧身" in p.locator(".eventTask").nth(1).inner_text()
    assert p.evaluate("job.revision===0")


def test_race_ocr_late_result_after_crop_change_and_shared_hold(local_page, monkeypatch):
    from pixcull import studio_bib

    started, release, done = threading.Event(), threading.Event(), threading.Event()

    def held(raw):
        started.set()
        assert release.wait(20)
        done.set()
        return [{"text": "0072", "rect": [0.1, 0.2, 0.6, 0.5]}]

    monkeypatch.setattr(studio_bib, "_read", held)
    p, folder = local_page
    _race_bib_entry(p, folder)
    try:
        p.click(".eventCrop[open] .bibRead")
        assert started.wait(6)
        p.locator(".eventCrop[open] input[type=range]").last.press("ArrowLeft")
    finally:
        release.set()
    assert done.wait(5)
    p.wait_for_selector(".eventCrop[open] .bibRead:enabled")
    assert not p.locator(".bibMatches button").count()
    p.fill("#eventChoices", "X,1,主,P,入选,多人同框,冲线,A,")
    p.click("#eventReview")
    p.click(".eventCrop summary")
    p.fill(".eventCrop input:not([type=range])", "0072")
    p.once("dialog", lambda d: d.accept())
    p.click(".eventCrop button:has-text('写入本场')")
    p.click("#eventReview")
    p.wait_for_selector(".eventTask:has-text('多人同框')")
    assert "缺 1 张" in p.locator(".eventTask").first.inner_text()
    assert p.evaluate("job.revision===0")


def _race_phase_entry(p, folder):
    from PIL import ImageDraw, ImageFilter

    for i, sub in enumerate(("100", "200", "300", "600")):
        photo = Image.new("RGB", (660, 440), (30, 52, 64))
        draw = ImageDraw.Draw(photo)
        x = 255 + 25 * i
        draw.ellipse((x - 103, 70, x + 103, 276), fill=(232, 165, 82))
        for offset in range(-64, 72, 16):
            draw.line((x + offset, 100, x + offset, 240), fill=(36, 48, 58), width=5)
        draw.polygon(
            ((0, 415), (230, 316), (425, 314 + i * 14), (660, 240), (660, 440), (0, 440)),
            fill=(85, 143, 144),
        )
        if i == 0:
            photo = photo.filter(ImageFilter.GaussianBlur(radius=9))
        info = Image.Exif()
        info[36867] = "2026:12:25 11:05:02"
        info[37521] = sub
        info[36881] = "+08:00"
        info[42033] = "A" if not i % 2 else "B"
        photo.save(folder / f"{i:02}.jpg", quality=94, exif=info)
    _race_sheet(p, folder)
    p.fill("#eventRoster", "J1,决赛,甲组,3,042,S,1,已授权")
    p.fill(
        "#eventChoices",
        (
            "J1,1,A,L,入选,已核号,腾空,S,峰值偏糊\nJ1,3,B,R,备选,已核号,腾空,S,清晰备选\n"
            "J1,4,A,L,备选,已核号,冲线,S,收尾"
        ),
    )
    p.click("#eventReview")
    p.wait_for_selector(".eventTask:has-text('数量满足')")


def test_race_phase_pair_motion_preserves_soft_peak_and_uses_native_frames(local_page):
    p, folder = local_page
    _race_phase_entry(p, folder)
    p.set_viewport_size({"width": 320, "height": 772})
    old = p.input_value("#eventChoices")
    p.press(".sportPhase summary", "Enter")
    p.wait_for_function("""()=>[...document.querySelectorAll('.sportPhase .angleColumns>div')]
        .every(e=>e.textContent.includes('中心边缘强度'))""")
    strengths = p.locator(".sportPhase .angleColumns small:last-child").all_inner_texts()
    assert float(strengths[0].split()[-1]) < float(strengths[1].split()[-1])
    assert "峰值偏糊" in p.inner_text(".sportPhase") and "清晰备选" in p.inner_text(".sportPhase")
    assert p.evaluate("fieldSheet.scrollWidth<=fieldSheet.clientWidth+1")
    p.evaluate("window.peak=document.querySelector('.sportPhase img')")
    p.locator(".sportPhase .angleColumns select").last.select_option(index=0)
    assert p.evaluate("window.peak===document.querySelector('.sportPhase img')")
    assert "同一帧" in p.inner_text(".sportPhase")
    p.select_option(".sportPhase > select", "冲线")
    assert "尚无第二帧" in p.inner_text(".sportPhase")
    assert p.input_value("#eventChoices") == old and p.evaluate("job.revision===0")
    p.click(".sportPhase summary")
    p.wait_for_function("()=>!document.querySelector('.sportPhase img')")


def test_race_insert_between_cameras_then_withdraw_only_insert(local_page):
    p, folder = local_page
    _race_phase_entry(p, folder)
    p.set_viewport_size({"width": 320, "height": 780})
    p.click(".sportTrack summary")
    p.wait_for_selector(".raceFrames button")
    assert p.locator(".raceFrames button").count() == 3
    p.locator(".raceFields input").nth(0).fill("3")
    p.click(".sportTrack button:has-text('查看漏帧')")
    assert "不能重复补入" in p.inner_text(".sportTrack")
    p.locator(".raceFields input").nth(0).fill("2")
    p.locator(".raceFields input").nth(1).fill("B")
    p.locator(".raceFields input").nth(2).fill("Q")
    p.select_option(".raceFields select", "腾空")
    p.click(".sportTrack button:has-text('查看漏帧')")
    p.wait_for_selector(".sportTrack button:has-text('补为待核备选'):enabled")
    p.once("dialog", lambda d: d.accept())
    p.click(".sportTrack button:has-text('补为待核备选')")
    p.wait_for_selector(".eventTask:has-text('手工补帧')")
    p.click(".sportTrack summary")
    p.wait_for_selector(".raceFrames button:has-text('第 2 张')")
    timeline = p.locator(".raceFrames button").all_inner_texts()
    assert len(timeline) == 4 and all(f"第 {n} 张" in t for n, t in enumerate(timeline, 1))
    assert "待核号" in timeline[1] and "+0.1 秒" in timeline[1]
    p.locator(".raceFrames button").nth(1).press("Enter")
    assert p.evaluate("document.activeElement.dataset.index") == "1"
    assert p.evaluate("fieldSheet.scrollWidth<=fieldSheet.clientWidth+1")
    card = p.locator(".eventGrid article[data-index='1']")
    assert not card.locator("button:has-text('标为入选')").count()
    card.locator(".eventVoice summary").click()
    p.once("dialog", lambda d: d.accept())
    card.locator("button:has-text('撤回此人')").click()
    p.click("#eventReview")
    p.wait_for_selector(".eventTask:has-text('数量满足')")
    assert p.locator(".eventGrid article").count() == 3
    assert p.evaluate("job.revision===0")


def test_race_crop_edit_clears_suggestion_but_keeps_typed_text(local_page, monkeypatch):
    from pixcull import studio_bib

    monkeypatch.setattr(
        studio_bib, "_read", lambda _: [{"text": "0072", "rect": [0.1, 0.2, 0.6, 0.5]}]
    )
    p, folder = local_page
    _race_bib_entry(p, folder)
    p.fill("#eventChoices", "X,1,主,P,入选,待核号,冲线,A,")
    p.click("#eventReview")
    p.click(".eventCrop summary")
    p.click(".eventCrop .bibRead")
    p.click(".bibMatches button")
    field = p.locator(".eventCrop input:not([type=range])")
    assert field.input_value() == "0072"
    slider = p.locator(".eventCrop input[type=range]").last
    slider.press("ArrowLeft")
    assert not field.input_value() and not p.locator(".bibMatches button").count()
    field.fill("007")
    slider.press("ArrowRight")
    assert field.input_value() == "007"
    monkeypatch.setattr(studio_bib, "_prepare", lambda im: (im, "请核实模糊处与前导零"))
    p.click(".eventCrop .bibRead")
    p.wait_for_selector(".eventCrop:has-text('核实模糊')")
    assert field.input_value() == "007" and not p.locator(".bibMatches button").count()
    assert p.input_value("#eventChoices") == "X,1,主,P,入选,待核号,冲线,A,"


def _wild_native_entry(p, folder):
    from PIL import ImageDraw

    # The subject is about 120 native pixels but only 77 in the 4096px preview.
    im = Image.new("RGB", (6400, 840), (115, 156, 163))
    draw = ImageDraw.Draw(im)
    draw.ellipse((3060, 342, 3200, 478), fill=(196, 127, 52))
    draw.ellipse((3100, 390, 3142, 432), fill=(22, 31, 42), outline="white", width=2)
    draw.ellipse((3125, 398, 3134, 407), fill="white")
    for n in range(10):
        draw.line((3178, 410 + n * 6, 3245, 378 + n * 8), fill=(43, 51, 56), width=3)
    draw.line((3310, 280, 3384, 610), fill=(71, 99, 55), width=19)
    im.save(folder / "00.jpg", quality=98)
    _open_wildlife(p, folder, 2)
    p.click("#wildDetail summary")
    p.wait_for_selector("#wildCrops canvas")
    assert p.is_disabled("#wildNativeRead")
    canvas = p.locator("#wildView canvas")
    rect = canvas.bounding_box()
    for x, y in ((3090, 410), (3210, 410), (3120, 410), (3208, 410), (3340, 410)):
        canvas.click(position={"x": rect["width"] * x / 6400, "y": rect["height"] * y / 840})
    assert "小于 96" in p.inner_text("#wildMeasure") and p.is_disabled(
        "#wildVerdicts button:first-child"
    )
    p.click("#wildNativeRead")
    p.wait_for_selector("#wildNativeCard img")


def test_wild_native_larger_frame_enables_only_after_confirmation_and_invalidates(local_page):
    p, folder = local_page
    _wild_native_entry(p, folder)
    assert p.locator("#wildNativeCard img").count() == 3
    assert "6400 × 840" in p.inner_text("#wildNativeHint")
    assert p.is_disabled("#wildVerdicts button:first-child")
    p.set_viewport_size({"width": 320, "height": 760})
    p.check("#wildNativeConfirm")
    assert p.locator("#wildVerdicts button:enabled").count() == 3
    p.click("#wildVerdicts button:first-child")
    assert p.evaluate("fieldSheet.scrollWidth<=fieldSheet.clientWidth+1")
    p.click("#wildPoints button:nth-child(3)")
    p.keyboard.press("ArrowRight")
    p.keyboard.press("Enter")
    assert p.is_hidden("#wildNativeCard") and not p.locator("#wildNativeCard img").count()
    assert p.is_disabled("#wildVerdicts button:first-child")
    p.click("#wildNativeRead")
    p.wait_for_selector("#wildNativeCard img")
    assert not p.is_checked("#wildNativeConfirm")
    p.click("[data-track=covered]")
    assert p.is_disabled("#wildNativeRead") and p.is_hidden("#wildNativeCard")
    p.click("#fieldSheet [data-close]")
    assert p.evaluate("job.revision===0 && chosen.size===2")


def test_wild_native_too_small_and_late_frame_after_navigation(local_page, monkeypatch):
    from pixcull import studio_field

    p, folder = local_page
    _open_wildlife(p, folder, 2)
    _wild_points(p)
    p.click("#wildNativeRead")
    p.wait_for_selector("#wildNativeCard img")
    assert "小于 96" in p.inner_text("#wildMeasure")
    assert (
        p.is_disabled("#wildNativeConfirm")
        and not p.locator("#wildVerdicts button:enabled").count()
    )
    p.click("#wildNativeBack")
    source = studio_field.wild_loupe
    start, release, done = threading.Event(), threading.Event(), threading.Event()

    def slow(*args):
        start.set()
        assert release.wait(12)
        result = source(*args)
        done.set()
        return result

    monkeypatch.setattr(studio_field, "wild_loupe", slow)
    try:
        p.click("#wildNativeRead")
        assert start.wait(5)
        p.click("#wildNext")
    finally:
        release.set()
    assert done.wait(5)
    p.wait_for_selector("#wildView canvas")
    assert p.inner_text("#wildIndex") == "2 / 2"
    assert not p.locator("#wildNativeCard img").count()
    assert p.is_disabled("#wildNativeRead") and p.evaluate("job.revision===0")


def test_wild_native_pressure_retains_points_for_manual_retry(local_page, monkeypatch):
    from pixcull import studio_field

    p, folder = local_page
    Image.new("RGB", (720, 480), "green").save(folder / "00.jpg")
    _open_wildlife(p, folder, 2)
    _wild_points(p)
    points = p.inner_text("#wildPoints")
    calls = []
    source = studio_field.wild_loupe

    def busy(*args):
        calls.append(1)
        if len(calls) == 1:
            raise ValueError("当前资源紧张，请稍后手动重试原尺寸对照")
        return source(*args)

    monkeypatch.setattr(studio_field, "wild_loupe", busy)
    p.click("#wildNativeRead")
    p.wait_for_selector("#wildNativeHint:has-text('资源紧张')")
    assert p.is_enabled("#wildNativeRead") and p.inner_text("#wildPoints") == points
    assert p.is_hidden("#wildNativeCard") and len(calls) == 1
    p.click("#wildNativeRead")
    p.wait_for_selector("#wildNativeCard img")
    assert len(calls) == 2 and p.inner_text("#wildPoints") == points
    assert p.evaluate("job.revision===0")


def _open_stage_comparison(p, folder):
    from PIL import ImageDraw

    for i, (cam, sec, sub) in enumerate(
        [
            ("A", 1, 0),
            ("B", 6, 0),
            ("A", 11, 100),
            ("B", 16, 80),
            ("B", 16, 120),
            ("A", 21, 0),
            ("B", 26, 0),
        ]
    ):
        picture = Image.new("RGB", (450, 270), (20, 32, 50))
        draw = ImageDraw.Draw(picture)
        draw.ellipse(
            (155, 60, 295, 244), fill=(246, 110 + i * 10, 42) if cam == "A" else (54, 130, 240)
        )
        draw.polygon(
            [(223, 0), (150, 220), (300, 220)],
            fill=(255, 238, 152) if cam == "A" else (142, 177, 242),
        )
        exif = Image.Exif()
        exif[42033] = "stage-private-" + cam
        exif[36867] = f"2026:02:02 20:10:{sec:02}"
        exif[37521] = f"{sub:03}"
        exif[36881] = "+08:00"
        picture.save(folder / f"{i:02}.jpg", exif=exif)
    _open_wildlife(p, folder, 7)
    p.click("#wildNext")
    p.click("#wildNext")
    p.wait_for_selector("#wildView canvas")
    p.click("#motionCompare > summary")
    p.wait_for_selector("#motionLight:has-text('亮度差')")
    p.click("#stageClock > summary")
    p.fill("#stagePairs", "A,1,2\nA,6,7")
    p.click("#stageAlign")
    p.wait_for_selector("#stageStatus:has-text('等距')")
    assert not p.locator(".stageProof img").count()
    p.select_option("#stageMatch select", index=1)
    p.wait_for_selector(".stageProof:has-text('相隔 20 ms')")
    p.click("#motionNotes button:has-text('动作峰值')")
    p.click("#motionNotes button:has-text('保留创作光色')")


def test_stage_sync_per_camera_tie_region_resample_and_previous_readout(local_page):
    p, folder = local_page
    _open_stage_comparison(p, folder)
    assert "保留创作光色" in p.inner_text(".stageProof") and "动作峰值" in p.inner_text(
        ".stageProof"
    )
    assert p.locator("#stageMatch option").count() == 3
    original = p.locator(".stageProof div small").first.inner_text()
    p.select_option("#stageZone", "4")
    assert p.locator(".stageProof div small").first.inner_text() != original
    assert "stage-private" not in p.inner_text("#stageMatch")
    p.set_viewport_size({"width": 320, "height": 820})
    assert p.evaluate("fieldSheet.scrollWidth<=fieldSheet.clientWidth+1")
    p.click(".stageProof button")
    p.wait_for_selector("#wildView canvas")
    assert p.inner_text("#wildIndex") == "4 / 7" and not p.locator(".stageProof img").count()
    assert "保留创作光色" not in p.inner_text("#motionStatus")
    p.fill("#stageWindow", "5")
    assert not p.locator("#stageMatch select").count()
    p.click("#stageAlign")
    p.wait_for_selector("#stageStatus:has-text('窗内无其他机位')")
    p.fill("#stagePairs", "A,1,2")
    p.click("#stageAlign")
    p.wait_for_selector("#stageStatus:has-text('至少两对')")
    p.click("#fieldSheet [data-close]")
    p.wait_for_function("()=>!stagePairs.value && !stageMatch.childElementCount")
    assert p.evaluate("job.revision===0 && chosen.size===7")


def _theatre_plan(p, folder):
    _open_cast(p, folder)
    p.click("#castBatch summary")
    p.fill("#castText", "场次,幕次,动作,角色,最低\n2,3,重逢,舞者A+舞者B,2\n2,4,谢幕,舞者A+舞者B,1")
    p.click("#castCheck")
    assert "2 组" in p.inner_text("#castCheckInfo")
    p.click("#castApply")
    p.locator("#castReport button:has-text('核对这组')").first.click()
    assert p.input_value("#castCue") == "重逢" and p.input_value("#castShow") == "2"
    assert not p.locator("#castRoles button[aria-pressed=true]").count()
    p.click("#castRoles button:has-text('舞者A')")
    p.click("#castMatch")
    p.click("#castNext")
    p.wait_for_selector("#castMatch:enabled")
    for code in ("舞者A", "舞者B"):
        p.locator("#castRoles").get_by_role("button", name=code, exact=True).click()
    p.click("#castMatch")
    assert "第 1 张缺 舞者B" in p.inner_text("#castReport")


def test_cast_custom_program_minimum_no_cross_act_and_view_matches(local_page):
    p, folder = local_page
    _theatre_plan(p, folder)
    p.set_viewport_size({"width": 320, "height": 780})
    assert "缺少 2 组" in p.inner_text("#castReport")
    assert p.evaluate("fieldSheet.scrollWidth<=fieldSheet.clientWidth+1")
    p.click("#castReport button:has-text('第 1 张缺')")
    p.wait_for_selector("#castMatch:enabled")
    p.click("#castRoles button:has-text('舞者B')")
    p.click("#castMatch")
    assert "缺少 1 组" in p.inner_text("#castReport") and "2 张同框" in p.inner_text("#castReport")
    assert not p.locator("#castReport select").count()
    p.click("#castReport button:has-text('查看全部')")
    p.select_option("#castReport select", index=2)
    assert p.input_value("#castPhoto") == "1"
    p.select_option("#castFilter", "gap")
    assert p.locator(".castLine").count() == 1 and "第 4 幕" in p.inner_text("#castReport")
    p.click("#castUndo")
    p.wait_for_selector("#castMatch:enabled")
    assert "缺少 2 组" in p.inner_text("#castReport") and p.evaluate("job.revision===0")
    p.click("#fieldSheet [data-close]")
    p.wait_for_function(
        "()=>!castText.value && !castCue.childElementCount && !castRoles.childElementCount"
    )


def test_cast_file_validation_stale_preview_and_atomic_undo(local_page):
    p, folder = local_page
    _open_cast(p, folder)
    p.click("#castBatch summary")
    for value, expected in [
        ("1,1,亮相,甲+乙,1\n1,1,亮相,乙+甲,2", "第 2 行"),
        ("1,2,开场,<img>,1", "代号"),
        ("1,3,开场,男一,0", "最低"),
    ]:
        p.fill("#castText", value)
        p.click("#castCheck")
        assert expected in p.inner_text("#castCheckInfo") and p.is_disabled("#castApply")
        assert "必拍 0 组" in p.inner_text("#castReport")
    for raw, expected in [
        (b"\xff", "UTF-8"),
        (b"x" * 192001, "过大"),
        ("1,1,亮相,主角甲+配角甲,1".encode(), "待加入"),
    ]:
        p.set_input_files("#castFile", {"name": "show.csv", "mimeType": "text/csv", "buffer": raw})
        p.wait_for_selector(f"#castCheckInfo:has-text('{expected}')")
    p.fill("#castText", "3,1,亮相,合唱,1")
    assert p.is_disabled("#castApply") and not p.inner_text("#castPreview")
    p.click("#castCheck")
    p.click("#castApply")
    assert "合唱" in p.inner_text("#castReport")
    p.click("#castUndo")
    assert "必拍 0 组" in p.inner_text("#castReport") and "合唱" not in p.inner_text("#castRoles")


def _family_gaps(p, folder):
    _open_cast(p, folder, "family")
    p.click("#castBatch summary")
    p.fill("#castText", "1,祖辈1+子女4+子女5,1\n1,曾祖辈1+父母1+孙辈2,1")
    p.click("#castCheck")
    p.click("#castApply")
    for code in ("祖辈甲", "子女丁"):
        p.locator("#castRoles").get_by_role("button", name=code, exact=True).click()
    p.click("#castMatch")
    assert p.inner_text("#castNow").endswith("祖辈甲、子女丁")
    p.click("#castNext")
    p.wait_for_selector("#castMatch:enabled")
    p.locator("#castRoles").get_by_role("button", name="子女戊", exact=True).click()
    p.click("#castMatch")


def test_cast_extended_family_missing_people_aliases_and_anonymous_only(local_page):
    p, folder = local_page
    _family_gaps(p, folder)
    assert "第 1 张缺 子女戊" in p.inner_text("#castReport") and "缺少 2 组" in p.inner_text(
        "#castReport"
    )
    p.select_option("#castGeneration", "子女")
    p.click("#castAddRelative")
    assert "子女己" in p.inner_text("#castRoles")
    assert p.locator("#castRoles button[aria-pressed=true]").count() == 1
    p.click("#castBatch summary")
    for raw in ("1,姓名示例+子女2,1", "1,祖辈1+祖辈甲,1", "2,父母0+子女1,1"):
        p.fill("#castText", raw)
        p.click("#castCheck")
        assert p.is_disabled("#castApply") and not p.locator("#castPreview div").count()
    p.select_option("#castMode", "stage")
    assert not p.input_value("#castText") and "子女己" not in p.inner_text("#castRoles")
    p.select_option("#castMode", "family")
    p.wait_for_selector("#castMatch:enabled")
    for code in ("祖辈甲", "子女丁"):
        p.locator("#castRoles").get_by_role("button", name=code, exact=True).click()
    p.click("#castMatch")
    assert "缺少 1 组" in p.inner_text("#castReport")
    p.click("#fieldSheet [data-close]")
    p.wait_for_function(
        "()=>!castRoles.childElementCount && !castText.value && !castReport.childElementCount"
    )


def _looks_entry(p, folder):
    _open_cast(p, folder, "look")
    for i, (outfit, order) in enumerate(((1, 1), (2, 3), (1, 2))):
        if i:
            p.click("#castNext")
            p.wait_for_selector("#lookSave:enabled")
        p.fill("#lookOrder", str(order))
        p.fill("#lookOutfit", str(outfit))
        p.fill("#lookSet", str(i + 1))
        p.click("#lookSave")
    assert "回到第 1 段造型" in p.inner_text("#castReport")
    p.click("#castReport button:has-text('对照上次造型')")
    p.wait_for_function(
        "()=>lookPair.querySelectorAll('img').length===2 && [...lookPair.querySelectorAll('img')].every(im=>im.naturalWidth)"
    )


def test_cast_story_order_independent_cuts_multiple_people_and_same_look(local_page):
    p, folder = local_page
    _looks_entry(p, folder)
    p.select_option("#lookView", "story")
    assert "共 2 段" in p.inner_text("#castReport") and "2 种背景" in p.inner_text("#castReport")
    assert p.is_hidden("#lookPair")
    p.fill("#lookOrder", "3")
    p.click("#lookSave")
    assert "已用于第 2 张" in p.inner_text("#castNote")
    p.fill("#lookOrder", "2")
    p.click("#lookCut")
    assert "共 3 段" in p.inner_text("#castReport")
    p.select_option("#lookPerson", "2")
    p.wait_for_selector("#lookSave:enabled")
    assert p.input_value("#castPhoto") == "2" and p.is_disabled("#castUndo")
    p.fill("#lookMakeup", "9")
    p.click("#lookSave")
    assert "本帧已记录人物 1、2" in p.inner_text("#castReport")
    p.select_option("#lookPerson", "1")
    p.wait_for_selector("#lookSave:enabled")
    assert "妆面 1" in p.inner_text("#castNow") and "共 3 段" in p.inner_text("#castReport")
    p.click("#castUndo")
    assert "共 2 段" in p.inner_text("#castReport") and "本帧已记录人物 1、2" in p.inner_text(
        "#castReport"
    )
    p.select_option("#lookView", "shoot")
    assert "共 3 段" in p.inner_text("#castReport") and p.evaluate("job.revision===0")


def _night_trace_entry(p, folder, rotated=False, moving=False):
    for i, offset in enumerate((0, 3 if moving else 0, 6 if moving else 0, 0)):
        im = Image.new("RGB", (260, 200), (5, 12, 18) if i < 3 else "black")
        im.putpixel((130 + offset, 60), (255, 255, 255))
        tags = Image.Exif()
        tags[274] = 3 if rotated and i == 1 else 1
        tags[42033] = "private-camera"
        tags[37386] = 50
        tags[33434] = 8
        tags[34855] = 400
        tags[36867] = f"2025:05:03 21:00:{i * 12:02}"
        im.save(folder / f"{i:02}.jpg", quality=100, exif=tags)
    _open_sequence(p, folder)
    for _ in range(3):
        p.keyboard.press("Shift+ArrowRight")
    p.click("#nightOpen")
    for i in range(4):
        p.select_option("#nightSelect", str(i))
        p.select_option("#nightRole", "dark" if i == 3 else "light")
        p.fill("#nightTemp", "15")
    p.click("#nightRun")
    p.wait_for_selector("#nightState:has-text('暗场 1 帧')")
    p.click("#nightDetail > summary")
    p.select_option("#nightBase", "0")
    p.click("#nightTrack summary")
    p.click("#nightTrace")
    if rotated:
        p.wait_for_selector("#nightVerdict:has-text('方向')")
    else:
        p.wait_for_selector("#nightTiles .nightTile:nth-child(4) img")
        assert (
            "移动光点" in p.inner_text("#nightVerdict")
            if moving
            else "重现 1 / 1" in p.inner_text("#nightVerdict")
        )


def test_night_trace_kernel_view_jump_clears_proof_and_retains_originals(local_page):
    p, folder = local_page
    _night_trace_entry(p, folder)
    p.set_viewport_size({"width": 320, "height": 800})
    assert p.locator("#nightTiles .nightTileArea span").count() == 4
    assert p.evaluate("nightSheet.scrollWidth<=nightSheet.clientWidth+1")
    assert "private-camera" not in p.inner_text("#nightSheet")
    p.locator("#nightTiles button").first.click()
    assert p.input_value("#nightSelect") == "0" and not p.locator("#nightTiles img").count()
    p.click("#nightTrace")
    assert "3 至 12 帧" in p.inner_text("#nightVerdict")
    p.select_option("#nightSelect", "3")
    p.click("#nightTrace")
    p.wait_for_selector("#nightTiles img")
    p.fill("#nightTemp", "28")
    assert not p.locator("#nightTiles img").count()
    p.click("#nightTrace")
    assert "先点击" in p.inner_text("#nightVerdict")
    p.click("#nightSheet [data-close]")
    assert p.evaluate("job.revision===0 && chosen.size===4")


def test_night_trace_camera_rotation_resets_point_and_refuses_crossing(local_page):
    p, folder = local_page
    _night_trace_entry(p, folder, True)
    assert not p.locator("#nightTiles img").count()
    p.locator("#nightFrame").press("Shift+ArrowRight")
    assert "52.0%" in p.get_attribute("#nightFrame", "aria-label")
    p.select_option("#nightSelect", "1")
    assert "50.0%" in p.get_attribute("#nightFrame", "aria-label")
    assert "重新定位" in p.inner_text("#nightMessage") and not p.inner_text("#nightVerdict")


def test_night_trace_discard_late_rows_after_clear(local_page, monkeypatch):
    from pixcull import studio_night

    p, folder = local_page
    _night_trace_entry(p, folder, moving=True)
    assert "最大间距 6 px" in p.inner_text("#nightVerdict")
    trace = studio_night.trace
    start, release, done = threading.Event(), threading.Event(), threading.Event()

    def slow(req):
        start.set()
        assert release.wait(12)
        out = trace(req)
        done.set()
        return out

    monkeypatch.setattr(studio_night, "trace", slow)
    try:
        p.click("#nightTrace")
        assert start.wait(5)
        p.click("#nightClearTrace")
    finally:
        release.set()
    assert done.wait(6)
    assert p.is_enabled("#nightTrace") and not p.inner_text("#nightVerdict")
    assert not p.locator("#nightTiles img").count() and p.evaluate("job.revision===0")

def _menu_board(p, folder, frames):
    _open_sequence(p, folder)
    p.click("#openBrief")
    p.click("#shotImport summary")
    p.select_option("#shotKind", "product")
    p.click("#shotExample")
    p.click("#shotPreview")
    p.click("#shotUse")
    p.wait_for_selector("#briefRows:has-text('暂缓')")
    p.click("#productBoard > summary")
    for n in range(1, frames + 1):
        p.fill("#productPhoto", str(n))
        p.click("#productAdd")
    p.click("#seriesPanel > summary")


def _menu_mark(p, index, role, menu="春季"):
    p.select_option("#seriesPick", str(index))
    if menu:
        p.select_option("#seriesType", "food")
        p.fill("#seriesDish", "青柠塔")
        p.fill("#seriesMenu", menu)
    else:
        p.select_option("#seriesType", "light")
    p.select_option("#seriesRole", role)
    p.click("#seriesAssign")
    p.wait_for_selector("#seriesSave:enabled")


def _menu_export(p):
    with p.expect_download() as d:
        p.click("#seriesSave")
    return json.loads(d.value.path().read_text())


def _menu_read(p, data):
    raw = data if isinstance(data, bytes) else json.dumps(data, ensure_ascii=False).encode()
    p.set_input_files(
        "#menuFile", {"name": "menu.json", "mimeType": "application/json", "buffer": raw}
    )


def _menu_history_entry(p, folder):
    _menu_board(p, folder, 4)
    for i, role in enumerate(("base", "garnish", "served", "cut")):
        _menu_mark(p, i, role)
    record = _menu_export(p)
    assert len(record["menuHistory"]["versions"]) == 1 and str(folder) not in str(record)
    other = folder.parent / "second"
    other.mkdir()
    for n, i in enumerate((3, 3, 0, 1, 7, 8)):
        (other / f"{n:02}.jpg").write_bytes((folder / f"{i:02}.jpg").read_bytes())
    p.reload()
    _menu_board(p, other, 6)
    _menu_mark(p, 3, "brightLeft", None)
    p.click("#seriesHistory > summary")
    _menu_read(p, record)
    p.click("#menuPreview")
    p.wait_for_selector("#menuApply:enabled")
    return other, record


def test_menu_cross_project_matches_explicit_conflicts_recheck_and_undo(local_page):
    p, folder = local_page
    other, record = _menu_history_entry(p, folder)
    assert p.locator("#menuMatches strong").all_text_contents() == [
        "帧 3 · 可接续",
        "帧 4 · 已有其他标记",
        "未找到原片",
        "多份相同原片",
    ]
    p.set_viewport_size({"width": 320, "height": 780})
    assert p.evaluate("briefSheet.scrollWidth<=briefSheet.clientWidth+1")
    assert p.is_disabled("#menuUndo")
    p.select_option("#seriesPick", "2")
    assert p.is_disabled("#seriesRemove")
    p.click("#menuApply")
    p.wait_for_selector("#seriesSave:enabled")
    assert p.locator("#seriesProof strong").all_text_contents() == ["边缘布光", "青柠塔 · 春季"]
    assert p.input_value("#seriesPick") == "2" and p.input_value("#seriesRole") == "base"
    p.click("#menuUndo")
    p.wait_for_selector("#seriesSave:enabled")
    assert p.locator("#seriesProof strong").all_text_contents() == ["边缘布光"]
    assert p.is_disabled("#menuForget") and p.is_disabled("#seriesRemove")
    _menu_read(p, record)
    p.click("#menuPreview")
    p.wait_for_selector("#menuApply:enabled")
    Image.new("RGB", (94, 97), "silver").save(other / "02.jpg")
    p.click("#menuApply")
    p.wait_for_selector("#menuStatus:has-text('原片已变更')")
    assert p.is_disabled("#menuUndo") and p.is_disabled("#menuApply")
    assert not p.inner_text("#menuMatches") and p.evaluate("job.revision===0")


def test_menu_snapshot_switch_reexport_and_legacy_rejection(local_page):
    p, folder = local_page
    _, record = _menu_history_entry(p, folder)
    p.click("#menuApply")
    p.wait_for_selector("#seriesSave:enabled")
    _menu_mark(p, 4, "served", "夏季")
    assert p.is_disabled("#menuUndo")
    newer = _menu_export(p)
    first, second = newer["menuHistory"]["versions"]
    assert first == record["menuHistory"]["versions"][0]
    assert second["previous"] == first["ref"]
    assert [r["menu"] for r in second["rows"]] == ["春季", "夏季"]
    _menu_read(p, newer)
    p.wait_for_selector("#menuVersion:enabled")
    assert p.input_value("#menuVersion") == "1"
    p.click("#menuPreview")
    p.wait_for_selector("#menuApply:enabled")
    assert p.inner_text("#menuMatches").count("标记相同") == 2
    p.select_option("#menuVersion", "0")
    assert p.is_disabled("#menuApply") and not p.inner_text("#menuMatches")
    p.click("#menuPreview")
    p.wait_for_selector("#menuApply:enabled")
    assert p.inner_text("#menuApply") == "仅接续历史"
    p.click("#menuForget")
    p.wait_for_selector("#seriesSave:enabled")
    assert p.is_disabled("#menuApply") and p.is_disabled("#menuForget")
    assert len(_menu_export(p)["menuHistory"]["versions"]) == 1
    for data, error in [
        (b"[]", "找不到"),
        (b"\xff", "UTF-8"),
        (b" " * 1048577, "1 MB"),
        ({"schema": "pixcull.product-series.v1"}, "不能按帧号"),
    ]:
        _menu_read(p, data)
        p.wait_for_selector(f"#menuStatus:has-text('{error}')")
        assert p.is_disabled("#menuPreview") and p.is_disabled("#menuApply")
    first["rows"][0]["dish"] = "被替换"
    _menu_read(p, newer)
    p.click("#menuPreview")
    p.wait_for_selector("#menuStatus:has-text('已变化')")
    assert p.is_disabled("#menuApply") and p.evaluate("job.revision===0")

def _library_board(p, folder, index):
    _open_site_board(p, folder)
    p.click("#siteAssign")
    p.click(f"#briefPhotos button[data-photo='{index}']")
    p.click("#revisit > summary")
    p.click("#visitLibrary > summary")
    p.fill("#viewName", "场馆 23")


def _history_entry(p, folder):
    _library_board(p, folder, 1)
    p.select_option("#viewLight", "day")
    p.once("dialog", lambda dialog: dialog.accept())
    p.click("#viewSave")
    p.wait_for_selector("#viewNote:has-text('已登记')")
    assert "本项目" in p.inner_text("#viewDetail")
    other = folder.parent / "revisit"
    other.mkdir()
    for i in range(4):
        Image.new("RGB", (90, 70), (90, 144, 15 * i)).save(other / f"{i:02}.jpg")
    p.reload()
    _library_board(p, other, 0)
    p.select_option("#viewLight", "night")
    p.click("#viewFind")
    p.wait_for_selector("#viewUse:enabled")
    assert "其他项目" in p.inner_text("#viewDetail")
    p.click("#viewUse")
    p.wait_for_selector("#visitRun:enabled")
    assert p.input_value("[aria-label=历史灯光]") == "day"
    assert p.input_value("[aria-label=复拍灯光]") == "night"


def _manual_points(p):
    pair = p.locator("#visitImages canvas")
    for x, y in ((0.2, 0.2), (0.8, 0.2), (0.2, 0.8)):
        for side in (0, 1):
            el = pair.nth(side)
            box = el.bounding_box()
            el.click(position={"x": box["width"] * x, "y": box["height"] * y})
    p.click("#visitRun")
    p.wait_for_selector("#visitStatus:has-text('手动对齐')")


def test_view_library_two_projects_single_candidate_export_changed_and_withdraw(local_page):
    p, folder = local_page
    _history_entry(p, folder)
    assert p.is_disabled("#visitSave")
    p.click("#visitRun")
    p.wait_for_selector("#visitStatus:has-text('对齐不足')")
    assert p.is_disabled("#visitSave") and "%" not in p.inner_text("#visitStatus")
    _manual_points(p)
    assert "重合 100" in p.inner_text("#visitStatus")
    with p.expect_download() as d:
        p.click("#visitSave")
    data = json.loads(d.value.path().read_text())
    assert data["schema"] == "pixcull.revisit.v2" and data["currentIndex"] == 0
    assert data["lights"] == ["day", "night"] and len(data["controls"]) == 6
    assert "ref" not in data and data["history"] == "local-reference"
    for marker in ("preview", p.input_value("#viewHistory"), "场馆", "书房", str(folder)):
        assert marker not in str(data)
    Image.new("RGB", (113, 119), "yellow").save(folder / "01.jpg")
    p.click("#visitSave")
    p.wait_for_selector("#visitStatus:has-text('原片已变')")
    assert not p.locator("#visitImages canvas").count() and p.is_disabled("#visitSave")
    p.once("dialog", lambda dialog: dialog.accept())
    p.click("#viewForget")
    p.wait_for_selector("#viewNote:has-text('已撤回')")
    assert p.is_disabled("#viewUse") and p.evaluate("job.revision===0")


def test_view_library_exit_switch_code_and_no_delayed_preview_after_close(local_page):
    p, folder = local_page
    _history_entry(p, folder)
    p.set_viewport_size({"width": 320, "height": 815})
    assert p.evaluate("briefSheet.scrollWidth<=briefSheet.clientWidth+1")
    p.click("#viewBack")
    assert not p.locator("#visitImages canvas").count() and p.is_disabled("#visitRun")
    p.fill("#viewName", "另一场馆")
    assert p.is_disabled("#viewUse")
    p.click("#viewFind")
    p.wait_for_selector("#viewNote:has-text('没有匹配')")
    p.fill("#viewName", "场馆 23")
    p.click("#viewFind")
    p.wait_for_selector("#viewUse:enabled")
    p.evaluate("""()=>{
        const original=window.api;
        window.api=async(...args)=>{
            const result=await original(...args);
            if(args[0]==='viewOpen') await new Promise(ok=>{window.releaseHistory=ok});
            return result;
        }
    }""")
    p.click("#viewUse")
    p.wait_for_function("()=>!!window.releaseHistory")
    p.click("#briefSheet [data-close]")
    p.wait_for_function("()=>!briefSheet.open && !viewName.value")
    p.evaluate("()=>window.releaseHistory()")
    p.evaluate("()=>new Promise(ok=>requestAnimationFrame(()=>requestAnimationFrame(ok)))")
    assert not p.locator("#visitImages canvas").count()
    assert not p.inner_text("#viewCaption") and p.evaluate("job.revision===0")

def test_output_entry_position_stable_footer_and_summary_at_both_sizes(local_page):
    p, folder = local_page
    _open_sequence(p, folder)
    for w, h in [(320, 735), (1280, 800)]:
        p.set_viewport_size({"width": w, "height": h})
        rows = p.evaluate("""async()=>{
            $('exportEdit').click();
            const sheet=$('renderOut'),save=$('writeOut');
            sheet.scrollTop=0;
            const checks=[];
            for(let i=0;i<12;++i) {
                const b=save.getBoundingClientRect(),box=sheet.getBoundingClientRect();
                checks.push([b.top,b.height,b.top>=box.top&&b.bottom<=box.bottom,
                    sheet.scrollWidth<=sheet.clientWidth+1]);
                await new Promise(ok=>requestAnimationFrame(ok));
            }
            return checks;
        }""")
        assert all(r[1] >= 44 and all(r[2:]) for r in rows)
        assert max(r[0] for r in rows) - min(r[0] for r in rows) < 1
        p.eval_on_selector("#renderOut", "el=>el.scrollTop=el.scrollHeight")
        assert p.evaluate(
            "destination.getBoundingClientRect().bottom<=writeOut.getBoundingClientRect().top"
        )
        p.click("#renderOut [data-close]")
        offsets = p.evaluate("""async()=>{
            $('openBrief').click();
            const target=$('shotImport').querySelector('summary'),tops=[];
            for(let i=0;i<12;++i) {
                tops.push(target.getBoundingClientRect().top);
                await new Promise(ok=>requestAnimationFrame(ok));
            }
            return tops;
        }""")
        assert max(offsets) - min(offsets) < 1
        p.click("#shotImport > summary")
        assert p.evaluate("shotImport.open")
        p.click("#briefSheet [data-close]")
    assert p.evaluate("job.revision===0")

def _color_entry(p, folder):
    from pathlib import Path

    from PIL import ImageCms, ImageDraw
    from PIL.ExifTags import IFD

    srgb = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
    wide = Path("/System/Library/ColorSync/Profiles/AdobeRGB1998.icc")
    tones = [
        (128, 128, 128),
        (137, 132, 120),
        (117, 78, 64),
        (151, 96, 71),
        (128, 128, 129),
        (100, 112, 120),
    ]
    for i, (body, minute) in enumerate(
        [("lens-A", 0), ("lens-B", 1), ("lens-A", 2), ("lens-A", 3), ("lens-B", 24), ("lens-B", 25)]
    ):
        ex = Image.Exif()
        ex[272] = "studio-test"
        ex[IFD.Exif] = {42033: body, 36867: f"2024:05:04 12:{minute:02}:00", 36881: "+08:00"}
        profile = None if i == 5 else wide.read_bytes() if not i and wide.is_file() else srgb
        im = Image.new("RGB", (512, 320), tones[i])
        if i == 0:
            draw = ImageDraw.Draw(im)
            for y, level in enumerate((250, 168, 86, 16)):
                for x, rgb in enumerate(
                    (
                        (level, 20, 20),
                        (20, level, 20),
                        (20, 20, level),
                        (level, level, 35),
                        (30, level, level),
                        (level, 32, level),
                        (level, level, level),
                    )
                ):
                    draw.rectangle((x * 72 + 8, y * 78 + 8, x * 72 + 72, y * 78 + 78), fill=rgb)
        im.save(folder / f"{i:02}.jpg", icc_profile=profile, exif=ex, quality=96)
    _open_sequence(p, folder)
    for _ in range(5):
        p.keyboard.press("Shift+ArrowRight")
    p.click("#cmd")
    p.fill("#command", "ICC")
    p.press("#command", "Enter")
    p.wait_for_selector("#colorDesk[open]")
    assert p.locator("#colorPick option").count() == 6


def _propose_scene(p):
    p.click("#colorSegments > summary")
    p.click("#colorPropose")
    p.wait_for_selector("#colorAccept:enabled")
    assert "超过设定间隔" in p.inner_text("#colorGroups")
    assert "lens-" not in p.inner_text("#colorGroups")


def _color_samples(p):
    _propose_scene(p)
    p.click("#colorAccept")
    p.wait_for_selector("#colorProposal:has-text('已采用')")
    p.click("#colorSegments > summary")
    p.select_option("#colorPick", "1")
    p.select_option("#colorUse", "grey")
    for i in (2, 3):
        p.select_option("#colorPick", str(i))
        p.select_option("#colorUse", "face")
        p.select_option("#colorArea", "right")
        p.fill("#colorSubject", "1")
    p.select_option("#colorSource", "proxy")
    p.select_option("#colorPick", "4")
    p.select_option("#colorSource", "output")
    p.select_option("#colorPick", "3")
    p.click("#colorRun")
    p.wait_for_selector("#colorSave:enabled")
    assert "跳变待复核" in p.inner_text("#colorEvidence")


def test_color_segments_preview_apply_undo_grid_mask_and_clean_export(local_page):
    from pathlib import Path

    p, folder = local_page
    _color_entry(p, folder)
    _propose_scene(p)
    assert p.input_value("#colorCamera") == "0"
    p.fill("#colorGap", "40")
    assert p.is_disabled("#colorAccept") and not p.inner_text("#colorGroups")
    p.fill("#colorGap", "15")
    p.click("#colorPropose")
    p.click("#colorAccept")
    p.wait_for_selector("#colorProposal:has-text('已采用')")
    assert p.input_value("#colorCamera") == "1"
    p.click("#colorUndo")
    assert p.input_value("#colorCamera") == "0"
    p.click("#colorSegments > summary")
    _color_samples(p)
    assert "未知" in p.inner_text("#colorReport") and "成品" in p.inner_text("#colorReport")
    p.click("#colorBlock > summary")
    p.locator("#colorMask button").nth(4).press("Enter")
    assert "11.1%" in p.inner_text("#colorCoverage") and p.is_disabled("#colorSave")
    p.click("#colorRun")
    p.wait_for_selector("#colorSave:enabled")
    assert "取样有遮挡" in p.inner_text("#colorEvidence") and "跳变待复核" not in p.inner_text(
        "#colorReport"
    )
    p.click("#colorUndo")
    assert p.locator("#colorMask [aria-pressed=true]").count() == 0
    p.click("#colorRun")
    p.wait_for_selector("#colorSave:enabled")
    with p.expect_download() as d:
        p.click("#colorSave")
    data = json.loads(d.value.path().read_text())
    rows = data["rows"]
    assert [r["spec"]["camera"] for r in rows] == [1, 2, 1, 1, 2, 2]
    assert rows[4]["reference"] is None and rows[4]["spec"]["segment"] == 2
    assert rows[3]["facePair"]["previous"]["rect"] == rows[2]["sample"]["rect"]
    assert not any(
        key in row for row in rows for key in ("screen", "overlay", "simulation", "drift")
    )
    assert str(folder) not in str(data) and "lens-" not in str(data)
    assert data["device"]["calibrated"] is False
    assert Path(d.value.path()).stat().st_size < 32000
    p.click("#colorDesk [data-close]")
    p.wait_for_function(
        "()=>!colorReport.childElementCount && !colorPhoto.width && !colorDetail.textContent"
    )
    assert p.evaluate("job.revision===0")


def test_color_overlay_switch_does_not_repeat_batch_ignores_late_preview(local_page):
    from pathlib import Path

    p, folder = local_page
    _color_entry(p, folder)
    p.evaluate("""()=>{
        const original=window.api;
        window.proofCalls=[];
        window.api=async(action,payload,signal)=>{
            if (action.startsWith('color')) proofCalls.push(action);
            const data=await original(action,payload,signal);
            if (action==='colorView'&&payload.frame===1) await new Promise(ok=>{window.unlockColor=ok});
            return data;
        };
    }""")
    p.click("#colorRun")
    p.wait_for_selector("#colorSave:enabled")
    for layer in ("simulation", "overlay", "drift", "screen"):
        p.click(f"#colorModes [data-color={layer}]")
        p.wait_for_function("()=>colorPhoto.width===512")
        assert p.get_attribute(f"#colorModes [data-color={layer}]", "aria-pressed") == "true"
    assert p.evaluate("proofCalls") == ["colorProof"]
    p.click("#colorNext")
    p.wait_for_function("()=>!!window.unlockColor")
    p.select_option("#colorPick", "5")
    p.wait_for_selector("#colorSave:enabled")
    p.evaluate("()=>window.unlockColor()")
    p.wait_for_function("()=>colorPhoto.width>0")
    assert "未知" in p.inner_text("#colorDetail") and p.is_disabled("[data-color=overlay]")
    assert p.locator("#colorReport article").count() == 6
    assert p.evaluate("proofCalls") == ["colorProof", "colorView", "colorView"]
    p.click("#colorReport article[data-frame='0'] button")
    p.wait_for_selector("#colorSave:enabled")
    assert p.evaluate("document.activeElement===colorPhoto")
    p.press("#colorPhoto", "Shift+ArrowRight")
    assert p.is_disabled("#colorSave") and not p.inner_text("#colorReport")
    p.select_option("#colorDest", "p3")
    p.click("#colorRun")
    if Path("/System/Library/ColorSync/Profiles/Display P3.icc").is_file():
        p.wait_for_selector("#colorSave:enabled")
        assert "Display P3" in p.inner_text("#colorDevice")
    else:
        p.wait_for_selector("#colorStatus:has-text('未找到')")


def test_color_segments_reject_invalid_gap_and_changed_source(local_page):
    p, folder = local_page
    _color_entry(p, folder)
    _propose_scene(p)
    p.fill("#colorGap", "0")
    p.click("#colorPropose")
    assert "180" in p.inner_text("#colorProposal") and p.is_disabled("#colorAccept")
    p.fill("#colorGap", "15")
    p.click("#colorPropose")
    p.wait_for_selector("#colorAccept:enabled")
    for source in folder.glob("*.jpg"):
        Image.new("RGB", (512, 320), "green").save(source)
    p.click("#colorAccept")
    p.wait_for_selector("#colorProposal:has-text('原片已变更')")
    assert p.input_value("#colorCamera") == "0" and p.is_disabled("#colorUndo")
    assert p.is_disabled("#colorAccept") and p.is_disabled("#colorSave")


def test_color_missing_exif_and_ineligible_controls(local_page):
    p, folder = local_page
    for i in range(2):
        Image.new("RGB", (512, 320), "green").save(folder / f"{i}.jpg")
    _open_sequence(p, folder)
    p.keyboard.press("Shift+ArrowRight")
    p.click("#cmd")
    p.fill("#command", "ICC")
    p.press("#command", "Enter")
    p.click("#colorSegments > summary")
    p.click("#colorPropose")
    p.wait_for_selector("#colorProposal:has-text('手动编号')")
    assert p.is_disabled("#colorAccept") and "未知机身" in p.inner_text("#colorGroups")
    p.fill("#colorCamera", "9")
    p.click("#colorRun")
    p.wait_for_selector("#colorStatus:has-text('机位')")
    assert p.is_disabled("#colorSave") and not p.inner_text("#colorReport")
    p.fill("#colorCamera", "1")
    p.click("#colorRun")
    p.wait_for_selector("#colorSave:enabled")
    assert "2 张未估算" in p.inner_text("#colorStatus") and p.is_disabled("[data-color=overlay]")


def test_color_mask_uses_source_pixels_even_when_gamut_alarm_is_visible(local_page):
    from pathlib import Path

    if not Path("/System/Library/ColorSync/Profiles/AdobeRGB1998.icc").exists():
        pytest.skip("Requires system Adobe RGB profile")
    p, folder = local_page
    _color_entry(p, folder)
    p.select_option("#colorUse", "face")
    p.fill("#colorSubject", "1")
    p.click("#colorBlock > summary")
    p.wait_for_function("()=>colorPhoto.width>0")
    p.evaluate("""()=>{
      const box=colorPhoto.getBoundingClientRect();
      colorPhoto.dispatchEvent(new MouseEvent('click',{clientX:box.left+box.width*.22,clientY:box.top+box.height*.14}));
    }""")
    p.click("#colorRun")
    p.wait_for_selector("#colorSave:enabled")
    p.wait_for_function(
        """()=>document.querySelectorAll('#colorMask canvas')[4].getContext('2d').getImageData(36,36,1,1).data[1]>200"""
    )
    p.click("[data-color=overlay]")
    p.wait_for_function("""()=>{
      const source=document.querySelectorAll('#colorMask canvas')[4].getContext('2d').getImageData(36,36,1,1).data;
      const alarm=colorPhoto.getContext('2d').getImageData(112,45,1,1).data;
      return source[1]>200 && source[0]<40 && alarm[0]===255 && alarm[1]===52 && alarm[2]===143;
    }""")
    p.locator("#colorMask button").nth(4).press("Enter")
    assert "11.1%" in p.inner_text("#colorCoverage")
    p.select_option("#colorArea", "forehead")
    assert "0 / 9" in p.inner_text("#colorCoverage")

def _round_guest(local_page, tmp_path, role="client"):
    p, folder = local_page
    _open_sequence(p, folder)
    p.keyboard.press("Shift+ArrowRight")
    p.click("#exchangeOpen")
    p.select_option("#exchangeRole", role)
    file = tmp_path / "guest.html"
    with p.expect_download() as d:
        p.click("#exchangeCreate")
    d.value.save_as(file)
    guest = p.context.browser.new_page(viewport={"width": 320, "height": 840}, has_touch=True)
    guest.set_default_timeout(8000)
    guest.goto(file.as_uri())
    guest.wait_for_selector("article h2")
    return guest


def _export_round(guest, control, path):
    with guest.expect_download() as output:
        guest.locator(control).press("Enter")
    output.value.save_as(path)
    return json.loads(path.read_text())


def test_review_round_snapshot_delta_resume_parallel_return_and_no_duplicate(local_page, tmp_path):
    p, folder = local_page
    g = _round_guest(local_page, tmp_path)
    errors = []
    g.on("pageerror", lambda e: errors.append(str(e)))
    original, partial, full, other = [tmp_path / f"r{x}.json" for x in range(4)]

    def accept(text):
        p.once("dialog", lambda d: d.accept())
        p.click("#exchangeAccept")
        p.wait_for_selector(f"#exchangeHistory:has-text('{text}')")

    try:
        cards = g.locator("article")
        cards.nth(0).locator("select").select_option("keep")
        cards.nth(1).locator("select").select_option("maybe")
        g.tap("#reviewRounds summary")
        g.fill("#roundName", "首选")
        assert g.is_disabled("#roundDelta") and g.is_disabled("#roundAdvance")
        initial = _export_round(g, "#roundSnapshot", original)
        assert initial["round"] == {"name": "首选", "number": 1, "kind": "snapshot"}
        assert str(folder) not in str(initial) and len(initial["answers"]) == 2
        p.set_input_files("#exchangeFile", original)
        p.wait_for_selector("#exchangeHint:has-text('首选')")
        for check in p.locator("#exchangeRows input[type=checkbox]").all():
            check.check()
        accept("首选")
        g.tap("#roundAdvance")
        g.fill("#roundName", "细节复核")
        cards.nth(1).locator("select").select_option("")
        assert g.is_disabled("#roundSnapshot") and "不能改回" in g.inner_text("#roundStats")
        cards.nth(1).locator("select").select_option("no")
        cards.nth(1).locator("input").first.fill("棚拍换一张")
        assert "待定 → 不选" in g.inner_text("#roundChanges")
        assert g.evaluate("document.documentElement.scrollWidth<=320")
        diff = _export_round(g, "#roundDelta", partial)
        final = _export_round(g, "header button", full)
        assert len(diff["answers"]) == 1 and len(final["answers"]) == 2
        assert final["answers"][1] == diff["answers"][0]
        assert final["answers"][1]["parent"] == initial["answers"][1]["version"]
        assert initial["answers"][0] == final["answers"][0]
        p.set_input_files("#exchangeFile", partial)
        p.wait_for_selector("#exchangeHint:has-text('仅改动')")
        assert p.locator("#exchangeRows input[type=checkbox]").count() == 1
        p.check("#exchangeRows input")
        accept("棚拍换一张")
        p.set_input_files("#exchangeFile", full)
        p.wait_for_function(
            "()=>exchangeRows.querySelectorAll('input[type=checkbox]:disabled').length===2"
        )
        # An independent browser context has no storage, cookies or prior decisions.
        peer = p.context.browser.new_page(viewport={"width": 390, "height": 844}, has_touch=True)
        peer.set_default_timeout(8000)
        peer.on("pageerror", lambda e: errors.append(str(e)))
        g.close()
        g = peer
        g.context.set_offline(True)
        g.goto((tmp_path / "guest.html").as_uri())
        cards = g.locator("article")
        assert not cards.first.locator("select").input_value()
        g.tap("#reviewControls > details:first-of-type summary")
        g.set_input_files("#resume", partial)
        g.wait_for_selector("#resumeStatus:has-text('完整意见')")
        assert g.is_hidden("#restore")
        g.set_input_files("#resume", original)
        g.tap("#restore")
        g.wait_for_selector("#reviewRounds[open]")
        assert cards.nth(1).locator("select").input_value() == "maybe"
        g.fill("#roundName", "独立复核")
        cards.nth(1).locator("select").select_option("keep")
        _export_round(g, "#roundDelta", other)
        p.set_input_files("#exchangeFile", other)
        p.wait_for_selector("#exchangeRows:has-text('另一端已修改')")
        p.check("#exchangeRows input")
        assert p.is_disabled("#exchangeAccept")
        p.select_option("#exchangeRows select", "record")
        accept("独立复核")
        p.set_input_files("#exchangeFile", other)
        p.wait_for_selector("#exchangeRows input[type=checkbox]:disabled")
        assert p.is_disabled("#exchangeAccept")
        assert p.evaluate("job.rows.every(r=>!r.manual)")
        assert not errors
    finally:
        g.close()


def test_review_keyboard_reverse_lookup_by_number_version_note_and_submit(local_page, tmp_path):
    guest = _round_guest(local_page, tmp_path, "agency")
    try:
        key = guest.keyboard.press

        def focused(css):
            return guest.evaluate(
                "selector=>document.activeElement===document.querySelector(selector)", css
            )

        key("/")
        assert focused("#reviewSearch")
        guest.keyboard.type("2")
        key("Tab")
        assert (
            guest.evaluate("document.activeElement.getAttribute('aria-label')")
            == "第 2 张，定位意见"
        )
        key("Enter")
        assert focused("article:nth-child(2) select")
        key("1")
        assert guest.input_value("article:nth-child(2) select") == "keep"
        key("Tab")
        guest.keyboard.insert_text("反光处处理")
        assert focused("article:nth-child(2) input")
        key("Shift+Tab")
        key("Alt+ArrowLeft")
        assert focused("article:first-child select")
        key("2")
        assert guest.input_value("article:first-child select") == "no"
        key("Tab")
        guest.keyboard.insert_text("背景保留")
        key("Shift+Tab")
        key("Shift+Tab")
        key("/")
        assert focused("#reviewSearch")
        key("ControlOrMeta+a")
        guest.keyboard.insert_text("反光")
        assert guest.locator(".reviewHits > div").count() == 1
        for _ in range(3):
            key("Tab")
        key("Enter")
        assert focused("article:nth-child(2) input")
        key("Shift+Tab")
        key("Shift+Tab")
        key("/")
        key("ControlOrMeta+a")
        version = guest.inner_text("article:nth-child(2) h2").split("画幅 ")[1][:6]
        guest.keyboard.type(version)
        assert guest.locator(".reviewHits > div").count() == 1
        key("Tab")
        key("Tab")
        # The browser can deliver a pending <details> toggle after keyboard navigation.
        guest.locator("#reviewFind").dispatch_event("toggle")
        assert guest.evaluate("document.activeElement.getAttribute('aria-label')") == "第 2 张，定位版本"
        key("Enter")
        assert focused("article:nth-child(2) h2")
        key("/")
        key("Escape")
        assert focused("article:nth-child(2) select")
        key("Alt+Enter")
        assert focused("header button")
        key("Tab")
        assert focused("#reviewControls > details:first-of-type summary")
        key("Shift+Tab")
        assert focused("header button")
        with guest.expect_download() as d:
            key("Enter")
        reply = json.loads(d.value.path().read_text())
        assert reply["schema"] == "pixcull.review.v1"
        assert [r["note"] for r in reply["answers"]] == ["背景保留", "反光处处理"]
        assert guest.evaluate("document.documentElement.scrollWidth<=320")
    finally:
        guest.close()

def test_client_review_contract_validation_and_overage_before_apply(local_page, tmp_path):
    p, folder = local_page
    _open_sequence(p, folder)
    p.click("#exchangeOpen")
    p.click("#contractTerms summary")
    p.fill("#reviewContract", "bad/name")
    p.fill("#reviewLimit", "1")
    p.click("#exchangeCreate")
    p.wait_for_selector("#exchangeHint:has-text('数字')")
    assert p.evaluate("document.activeElement===reviewContract")
    for i in range(2):
        if i:
            p.click("#exchangeSheet [data-close]")
            p.keyboard.press("ArrowRight")
            p.click("#exchangeOpen")
            p.select_option("#exchangeRole", "agency")
            p.click("#contractTerms summary")
        p.fill("#reviewContract", "F-208")
        p.fill("#reviewLimit", "1")
        filename = tmp_path / f"client{i}.html"
        with p.expect_download() as d:
            p.click("#exchangeCreate")
        d.value.save_as(filename)
        assert "F-208" not in filename.read_text()
        g = p.context.browser.new_page()
        path = tmp_path / f"review{i}.json"
        try:
            g.goto(filename.as_uri())
            g.select_option("article select", "keep")
            _export_round(g, "header button", path)
        finally:
            g.close()
        p.set_input_files("#exchangeFile", path)
        p.wait_for_selector("#exchangeHint:has-text('合同 F-208')")
        p.check("#exchangeRows input")
        if not i:
            p.once("dialog", lambda dialog: dialog.accept())
            p.click("#exchangeAccept")
            p.wait_for_selector("#exchangeHistory:has-text('已采纳 1')")
        else:
            assert "请先换出 1 张" in p.inner_text("#exchangeCount")
            assert p.is_disabled("#exchangeAccept")

def _delivery_page(p, folder):
    _open_sequence(p, folder)
    p.click("#cmd")
    p.fill("#command", "合同授权")
    p.press("#command", "Enter")
    p.wait_for_selector("#dispatchStatus:has-text('已读取')")


def _delivery_order(p, folder, channels=("social",)):
    _delivery_page(p, folder)
    p.fill("#dispatchName", "LOCAL-208")
    p.fill("#dispatchExpiry", "2098-04-30T20:30")
    p.fill("#dispatchUntil", "2098-05-30T20:30")
    for scope in ("private", "public"):
        p.select_option("#dispatch-" + scope, "allow")
    for channel in channels:
        p.check("#output-" + channel)
    p.click("#dispatchCreate")
    p.click("#dispatchYes")
    p.wait_for_selector("#dispatchProof:enabled")


def _delivery_draw(p, rect, cdp=None):
    p.eval_on_selector("#dispatchCanvas", "e=>e.scrollIntoView({block:'center'})")
    canvas = p.locator("#dispatchCanvas").bounding_box()
    x, y, r, b = rect
    start = (canvas["x"] + x * canvas["width"], canvas["y"] + y * canvas["height"])
    end = (canvas["x"] + r * canvas["width"], canvas["y"] + b * canvas["height"])
    if cdp:
        for mode, pos in (("touchStart", start), ("touchMove", end), ("touchEnd", None)):
            cdp.send(
                "Input.dispatchTouchEvent",
                {
                    "type": mode,
                    "touchPoints": [] if pos is None else [{"x": pos[0], "y": pos[1], "id": 0}],
                },
            )
    else:
        p.mouse.move(*start)
        p.mouse.down()
        p.mouse.move(*end, steps=3)
        p.mouse.up()


def _delivery_generate(p):
    for key in ("person", "plate", "address"):
        p.select_option("#risk-" + key, "absent")
    p.click("#dispatchProof")
    p.click("#dispatchAccept")
    p.click("#dispatchGenerate")
    p.click("#dispatchYes")
    p.wait_for_selector("#dispatchStatus:has-text('已核验')")


def test_dispatch_multi_target_touch_rects_drafts_and_per_channel_switch(local_page):
    host, folder = local_page
    Image.new("RGB", (480, 320), "orange").save(folder / "00.jpg")
    p = host.context.browser.new_page(viewport={"width": 1000, "height": 800}, has_touch=True)
    p.set_default_timeout(9000)
    errors = []
    p.on("pageerror", lambda e: errors.append(str(e)))
    p.goto(host.url)
    try:
        _delivery_order(p, folder, ("client", "social"))
        p.select_option("#dispatchPick", "social-0")
        p.set_viewport_size({"width": 320, "height": 810})
        p.tap("#dispatchGuide")
        p.wait_for_selector("#dispatchCanvas")
        cdp = p.context.new_cdp_session(p)
        _delivery_draw(p, (0.1, 0.1, 0.34, 0.37), cdp)
        _delivery_draw(p, (0.9, 0.83, 0.61, 0.52), cdp)
        assert p.input_value("#risk-person") == "cover"
        assert p.get_by_label("人像区域", exact=True).locator("option").count() == 2
        assert float(p.get_by_label("人像 左边界百分比").input_value()) == pytest.approx(
            61, abs=0.8
        )
        undo = p.locator("#dispatchUndoBox")
        undo.evaluate("button => button.scrollIntoView({block:'center', behavior:'instant'})")
        # Exercise a touch release even when the browser suppresses its
        # compatibility click after a canvas drag. A later click must not
        # consume the preceding edit as well.
        undo.evaluate("""button => {
          const r=button.getBoundingClientRect();
          const send=(type,x)=>button.dispatchEvent(new PointerEvent(type,{
            pointerId:9, pointerType:"touch", isPrimary:true,
            clientX:x, clientY:r.top+r.height/2, bubbles:true
          }));
          const center=r.left+r.width/2;
          send("pointerdown",center);send("pointercancel",center);
          send("pointerdown",center);send("pointerup",r.right+20);
          if (document.querySelectorAll("[aria-label=人像区域] option").length!==2)
            throw Error("cancelled gesture removed a mask");
          send("pointerdown",center);send("pointerup",center);
        }""")
        assert p.get_by_label("人像区域", exact=True).locator("option").count() == 1
        undo.dispatch_event("click", {"detail": 1})
        _delivery_draw(p, (0.62, 0.51, 0.9, 0.84), cdp)
        undo.evaluate("button => button.scrollIntoView({block:'center', behavior:'instant'})")
        undo.tap()
        p.wait_for_selector("#dispatchStatus:has-text('已撤销标记')")
        playwright.expect(p.get_by_label("人像区域", exact=True).locator("option")).to_have_count(1)
        assert p.get_by_label("人像区域", exact=True).locator("option").count() == 1
        _delivery_draw(p, (0.62, 0.51, 0.9, 0.84), cdp)
        p.select_option("#dispatchKind", "plate")
        _delivery_draw(p, (0.16, 0.66, 0.42, 0.84), cdp)
        p.select_option("#risk-address", "absent")
        p.select_option("#dispatchPick", "client-0")
        assert p.is_hidden("#dispatchCanvas") and p.input_value("#risk-person") == ""
        p.select_option("#dispatchPick", "social-0")
        assert p.input_value("#risk-plate") == "cover"
        regions = p.get_by_label("人像区域", exact=True).locator("option")
        add_mask = p.get_by_label("添加人像区域")
        add_mask.tap()
        playwright.expect(regions).to_have_count(3)
        p.tap("#dispatchProof")
        p.wait_for_selector("#dispatchStatus:has-text('四条边界')")
        assert p.is_disabled("#dispatchAccept")
        p.get_by_label("移除当前人像区域").tap()
        playwright.expect(regions).to_have_count(2)
        p.tap("#dispatchProof")
        p.wait_for_selector("#dispatchPair img")
        assert "3 处遮挡" in p.inner_text("#dispatchStatus")
        assert p.evaluate("""()=>{
            const canvas=document.createElement('canvas');
            const img=dispatchPair.querySelectorAll('img')[1];
            canvas.width=img.naturalWidth;canvas.height=img.naturalHeight;
            const ctx=canvas.getContext('2d');ctx.drawImage(img,0,0);
            const sample=(x,y)=>ctx.getImageData(x*canvas.width,y*canvas.height,1,1).data[0];
            return sample(.2,.2)<18 && sample(.76,.6)<18 && sample(.25,.75)<18 && sample(.52,.52)>220;
        }""")
        p.tap("#dispatchAccept")
        playwright.expect(p.locator("#dispatchPick")).to_have_value("client-0")
        assert p.input_value("#dispatchPick") == "client-0" and p.input_value("#risk-person") == ""
        assert "1 / 2" in p.inner_text("#dispatchCount") and p.is_disabled("#dispatchGenerate")
        p.select_option("#dispatchPick", "social-0")
        p.get_by_label("人像 左边界百分比").fill("58")
        assert "0 / 2" in p.inner_text("#dispatchCount")
        assert p.evaluate("dispatchDesk.scrollWidth<=dispatchDesk.clientWidth+1")
        assert not errors
    finally:
        p.close()


def test_dispatch_revoke_in_second_tab_drops_delayed_guide_and_confirmation(local_page):
    host, folder = local_page
    context = host.context.browser.new_context(viewport={"width": 1280, "height": 820})
    context.set_default_timeout(9000)
    try:
        p = context.new_page()
        p.goto(host.url)
        _delivery_order(p, folder)
        second = context.new_page()
        second.goto(p.url)
        _delivery_page(second, folder)
        second.select_option("#dispatchOrders", "LOCAL-208")
        p.evaluate("""()=>{
            const orig=window.api;
            window.api=async(...args)=>{
                const result=await orig(...args);
                if(args[0]==='dispatchGuide') await new Promise(ok=>{window.showLate=ok});
                return result;
            };
        }""")
        p.click("#dispatchGuide")
        p.wait_for_function("()=>!!window.showLate")
        second.select_option("#dispatchMode", "revoke")
        second.click("#dispatchRecord")
        second.click("#dispatchYes")
        second.wait_for_selector("#dispatchSummary:has-text('已收回')")
        p.wait_for_selector("#dispatchStatus:has-text('另一窗口')")
        p.evaluate("showLate()")
        p.wait_for_selector("#dispatchDesk:not([aria-busy])")
        assert p.is_hidden("#dispatchReview") and p.evaluate(
            "!dispatchCanvas.width && !dispatchPair.childElementCount"
        )
        p.click("#dispatchReload")
        p.wait_for_selector("#dispatchSummary:has-text('已收回')")
        assert p.is_hidden("#dispatchGuide")
    finally:
        context.close()


def test_dispatch_hold_impact_expiry_and_isolation_require_user_confirmation(
    local_page, monkeypatch, tmp_path
):
    from datetime import UTC, datetime

    from pixcull import studio_dispatch as dispatch

    p, folder = local_page
    now = [datetime(2026, 3, 1, tzinfo=UTC)]
    monkeypatch.setattr(dispatch, "_now", lambda: now[0])
    _delivery_order(p, folder)
    _delivery_generate(p)
    p.click("#dispatchImpact")
    p.wait_for_selector("#dispatchHeld:has-text('保留期内')")
    assert "1 份成品" in p.inner_text("#dispatchImpactRows")
    for action in ["hold", "complaint"]:
        p.select_option("#dispatchMode", action)
        p.click("#dispatchRecord")
        p.click("#dispatchYes")
        p.wait_for_selector("#dispatchRecord:enabled")
    now[0] = datetime(2098, 6, 1, tzinfo=UTC)
    p.click("#dispatchReload")
    p.wait_for_selector("#dispatchSummary:has-text('已到期')")
    p.click("#dispatchImpact")
    p.wait_for_selector("#dispatchHeld:has-text('暂停隔离')")
    assert "法律保留" in p.inner_text("#dispatchHeld") and "未结投诉" in p.inner_text(
        "#dispatchHeld"
    )
    assert not p.locator("#dispatchMode option[value=quarantine]").count()
    for action in ["hold", "complaint"]:
        p.select_option("#dispatchMode", action)
        p.click("#dispatchRecord")
        p.click("#dispatchYes")
        p.wait_for_selector("#dispatchRecord:enabled")
    p.select_option("#dispatchMode", "quarantine")
    p.click("#dispatchRecord")
    assert p.is_hidden("#dispatchConfirm") and "先检查" in p.inner_text("#dispatchStatus")
    p.click("#dispatchImpact")
    p.wait_for_selector("#dispatchHeld:has-text('可二次确认')")
    p.click("#dispatchRecord")
    p.click("#dispatchBack")
    assert "已隔离" not in p.inner_text("#dispatchRetention")
    p.click("#dispatchRecord")
    p.click("#dispatchYes")
    p.wait_for_selector("#dispatchRetention:has-text('已隔离')")
    with p.expect_download() as d:
        p.click("#dispatchAudit")
    data = json.loads(d.value.path().read_text())
    assert data["isolated"] and data["differences"] == [] and "LOCAL-208" not in str(data)
    assert "成品 1 / 1" in p.inner_text("#dispatchAuditRows")
    assert str(folder) not in str(data)
    p.click("#dispatchDesk [data-close]")
    p.wait_for_function(
        "()=>!dispatchImpactRows.childElementCount&&!dispatchAuditRows.childElementCount"
    )


def _style_history_pair(folder):
    """Two invented, scored shoots. Do not open any user's albums or run inference."""
    for i in range(14, 18):
        Image.new("RGB", (90, 70), "teal").save(folder / f"{i:02}.jpg")
    earlier = folder.parent / "earlier"
    earlier.mkdir()
    for i in range(18):
        Image.new("RGB", (90, 70), "pink").save(earlier / f"private-{i:02}.jpg")
    for images in (earlier, folder):
        p = studio._project(studio.create("personal", images))
        s = studio._load(p / "state.json")
        s.update(applied=True, collectTaste=True, tasteRole="photographer")
        for i in range(18):
            metrics = {"people": [{"frontal": bool(i % 2)}], "detail": 100}
            studio._write(p / "measurements" / f"{i}.json", studio._json({"metrics": metrics}))
        s["tasteLog"] = [
            {
                "origin": "human",
                "action": "pair",
                "scene": "general",
                "role": "photographer",
                "choice": "preferred",
                "seq": i + 1,
                "indices": [2 * i, 2 * i + 1],
                "winner": 2 * i + 1,
            }
            for i in range(8)
        ]
        s["revision"] = 8
        studio._save(p, s)
    return studio.command(
        {
            "action": "tasteHistory",
            "mode": "export",
            "id": studio.create("personal", earlier),
            "revision": 8,
        }
    )["packet"]


def _history_open(page, folder):
    _open_sequence(page, folder)
    page.keyboard.press("Shift+ArrowRight")
    page.click("#tasteHub")
    page.click("#styleLab > summary")
    page.wait_for_selector("#styleLabNote:has-text('已存')")
    page.click("#styleHistory > summary")


def test_personal_history_save_reopen_confirm_forget_and_export(local_page, tmp_path):
    p, folder = local_page
    p.set_default_timeout(10000)
    packet = _style_history_pair(folder)
    _history_open(p, folder)
    copy = tmp_path / "old.json"
    copy.write_text(json.dumps(packet))
    p.set_input_files("#historyFile", copy)
    p.click("#historyRank")
    p.wait_for_selector("#historyOrder img")
    assert p.locator("#historyOrder img").count() == 2
    assert p.locator("#historyOrder figcaption").all_text_contents() == ["00.jpg", "01.jpg"]
    assert "第 6、7、8 组" in p.inner_text("#historyWindows")
    assert "加入学习后命中 3 组" in p.inner_text("#historyDecision")
    p.click("#historySave")
    p.click("#historyNo")
    assert p.evaluate("job.revision===8")
    p.click("#historySave")
    p.click("#historyYes")
    p.wait_for_selector("#historyStatus:has-text('来源已保存')")
    p.click("#tasteSheet [data-close]")
    p.click("#tasteHub")
    p.click("#styleLab > summary")
    p.wait_for_selector("#styleLabNote:has-text('已存')")
    p.click("#styleHistory > summary")
    p.select_option("#historySource", packet["source"])
    p.click("#historyRun")
    p.wait_for_selector("#historyStatus:has-text('已保存此来源')")
    assert p.is_hidden("#historySave") and not p.locator("#historyOrder img").count()
    p.click("#historyForget")
    p.click("#historyYes")
    p.wait_for_selector("#historyStatus:has-text('来源已忘记')")
    assert p.locator("#historySource option").count() == 1 and p.is_hidden("#historyReview")
    assert p.evaluate("job.revision===10 && job.taste.events===8 && job.rows.every(r=>!r.manual)")
    p.click("#historyExport")
    with p.expect_download() as download:
        p.click("#historyYes")
    path = tmp_path / "generated.json"
    download.value.save_as(path)
    result = json.loads(path.read_bytes())
    assert result["groups"] == packet["groups"] and result["source"] != packet["source"]
    assert str(folder) not in path.read_text()


def test_personal_history_cancel_clears_late_responses_and_bad_file(local_page, tmp_path):
    p, folder = local_page
    p.set_default_timeout(10000)
    packet = _style_history_pair(folder)
    _history_open(p, folder)
    copy = tmp_path / "copy.json"
    copy.write_text("{}")
    p.set_input_files("#historyFile", copy)
    p.click("#historyRun")
    p.wait_for_selector("#historyStatus:has-text('格式不符')")
    assert p.is_hidden("#historySave")
    copy.write_text(json.dumps(packet))
    p.set_input_files("#historyFile", copy)
    held = []

    def intercept(route):
        if route.request.post_data_json.get("action") == "tasteHistory":
            held.append((route, route.fetch()))
        else:
            route.continue_()

    p.route("**/studio/api", intercept)
    with p.expect_request(
        lambda r: r.url.endswith("/studio/api") and r.post_data_json["action"] == "tasteHistory"
    ):
        p.click("#historyRun")
    p.wait_for_selector("#historyStop")
    p.click("#historyStop")
    assert held
    with p.expect_response(
        lambda r: (
            r.url.endswith("/studio/api") and r.request.post_data_json["action"] == "tasteHistory"
        )
    ):
        held[0][0].fulfill(response=held[0][1])
    assert p.is_hidden("#historyReview") and "已停止" in p.inner_text("#historyStatus")
    p.unroute("**/studio/api", intercept)
    p.click("#historyRun")
    p.wait_for_selector("#historySave")
    p.click("#historyClear")
    assert p.is_hidden("#historyReview") and p.is_disabled("#historyRun")
    assert p.evaluate("job.revision===8")

def _open_review_meter(p, monkeypatch, priced=True, *, limit=20):
    from pixcull import studio_assistant

    probes = dict(studio_assistant.PROBES)
    attempts = []

    def fake(config, prompt):
        attempts.append(prompt)
        if priced:
            config["_usage"](10 if prompt in probes else 42)
        return probes.get(prompt, "delivery")

    monkeypatch.setattr(studio_assistant, "_query", fake)
    p.click("#askPhoto")
    p.click("#setupModel")
    p.fill("#model", "local-preview")
    p.fill("#endpoint", "https://provider.invalid/v1")
    p.fill("#secret", "synthetic-credential")
    p.fill("#requestLimit", str(limit))
    if priced:
        p.check("#budgetOn")
        p.fill("#budgetMax", "1")
        p.fill("#budgetCall", "0.0100")
    p.click("#testModel")
    p.click("#probeSend")
    p.wait_for_selector("#modelMode:has-text('个人模型')")
    p.fill("#promptText", "verificar entrega")
    p.click("#taskModel > summary")
    p.select_option("#routeTask", "deliver")
    p.wait_for_selector("#routeLedger")
    return attempts


def test_model_route_packet_preview_shared_limit_and_keyboard(local_page, monkeypatch):
    p, folder = local_page
    p.set_default_timeout(13000)
    _open_sequence(p, folder)
    attempts = _open_review_meter(p, monkeypatch)
    assert "授权剩余 20 次" in p.inner_text("#routeDaily")
    assert "每日估算额度余 96 次" in p.inner_text("#routeDaily")
    p.press("#routeInspect", "Enter")
    p.wait_for_selector("#routePacket")
    assert "尚未发送" in p.inner_text("#routeNotice")
    assert "POST https://provider.invalid/v1/chat/completions" in p.inner_text("#routeDestination")
    p.click("#routeBody summary")
    raw = p.inner_text("#routeJSON")
    assert json.loads(raw)["messages"][-1]["content"] == "verificar entrega"
    assert all(v not in raw for v in ["synthetic-credential", "00.jpg", str(folder)])
    assert len(attempts) == 4
    p.click("#routePlan summary")
    p.fill("#poolCap", "80")
    p.fill("#poolReserve", "32")
    p.fill("#poolMoney", "0.0300")
    p.click("#poolApply")
    p.wait_for_selector("#poolNote:has-text('低于')")
    assert "未限制" in p.inner_text("#poolLimits")
    p.fill("#poolMoney", "0.0500")
    p.click("#poolApply")
    p.wait_for_selector("#poolNote:has-text('已生效')")
    p.click("#interpret")
    p.wait_for_selector("#answer:has-text('打开独立成品核对')")
    p.wait_for_selector("#poolLimits:has-text('82 / 80')")
    assert "共享预算不足" in p.inner_text("#poolLimits")
    p.click("#routeParts > summary")
    assert "交付 · 1 次" in p.inner_text("#routeTaskRows")
    assert "文字检测 · 4 次" in p.inner_text("#routeTaskRows")
    assert "CNY 0.0500" in p.inner_text("#routeFigures")
    p.click("#interpret")
    p.wait_for_selector("#answer:has-text('共享令牌预留不足')")
    assert len(attempts) == 5
    p.select_option("#routeModel", "")
    assert p.is_disabled("#routeInspect") and p.is_hidden("#routeLedger")
    assert not p.text_content("#routeJSON")
    p.keyboard.press("Escape")
    assert not p.text_content("#routeTaskRows") and not p.input_value("#poolMoney")


def test_model_route_packet_late_reply_invalid_text_and_unknown_usage(local_page, monkeypatch):
    p, _ = local_page
    p.set_default_timeout(11000)
    attempts = _open_review_meter(p, monkeypatch, False)
    p.click("#routePlan > summary")
    assert p.is_disabled("#poolMoney")
    p.fill("#poolCap", "400")
    p.fill("#poolReserve", "100")
    p.click("#poolApply")
    p.wait_for_selector("#poolNote:has-text('无法追溯')")
    p.fill("#promptText", "IMG_002.CR3")
    p.click("#routeInspect")
    p.wait_for_selector("#routeNotice:has-text('文件名')")
    assert p.is_hidden("#routePacket")
    held = []

    def intercept(route):
        if route.request.post_data_json.get("action") == "modelPreview":
            held.append((route, route.fetch()))
        else:
            route.continue_()

    p.route("**/studio/api", intercept)
    p.fill("#promptText", "verificar entrega")
    with p.expect_request(
        lambda r: r.url.endswith("/studio/api") and r.post_data_json["action"] == "modelPreview"
    ):
        p.click("#routeInspect")
    p.select_option("#routeTask", "edit")
    assert held
    with p.expect_response(
        lambda r: (
            r.url.endswith("/studio/api") and r.request.post_data_json["action"] == "modelPreview"
        )
    ):
        held[0][0].fulfill(response=held[0][1])
    assert p.is_hidden("#routePacket") and not p.text_content("#routeJSON")
    p.unroute("**/studio/api", intercept)
    p.click("#routeInspect")
    p.wait_for_selector("#routeProtocol:has-text('调整')")
    p.fill("#promptText", "new command")
    assert p.is_hidden("#routePacket") and not p.text_content("#routeJSON")
    p.click("#routeInspect")
    p.wait_for_selector("#routePacket")
    p.keyboard.press("Escape")
    p.wait_for_selector("#copilot", state="hidden")
    p.wait_for_function("() => !document.getElementById('routeJSON').textContent")
    assert not p.text_content("#routeJSON") and len(attempts) == 4

def _permission_audio(p):
    _audio_sandbox(p)
    p.evaluate("""()=>{
      window.micPermit=Object.assign(new EventTarget(),{state:'granted'});
      Object.defineProperty(navigator,'permissions',{value:{query:async()=>micPermit}});
      window.revokeMic=()=>{
         micPermit.state='prompt';
         micPermit.dispatchEvent(new Event('change'));
      };
    }""")


def test_local_compound_spoken_step_order_and_keyboard_barrier(local_page, monkeypatch):
    from pixcull import studio_assistant

    p, folder = local_page
    p.set_default_timeout(12000)
    _open_sequence(p, folder)
    _permission_audio(p)
    monkeypatch.setattr(
        studio_assistant,
        "hear",
        lambda req: {"text": "保留第二张；brighten it by ⅓ stop；三枚目を変更しない"},
    )
    p.click("#askPhoto")
    p.click("#voice")
    p.wait_for_selector("#listening:text('正在听')")
    p.evaluate("async()=>{await feed(.4,6);await feed(0,8)}")
    assert p.evaluate(
        "!spokenStop('brighten it by ⅓ stop') && spokenStop('brighten it by ⅓ stop; stop')"
    )
    assert p.evaluate("voiceSession?.paused"), (p.inner_text("#answer"), p.inner_text("#listening"))
    p.wait_for_selector("#stepStatus:has-text('语音')")
    assert p.is_disabled("#execute") and p.is_disabled("#stepAccept")
    assert p.locator("#stepChoices input").count() == 2
    assert "0 → 0.33 EV" in p.inner_text("#stepChoices")
    assert p.evaluate("voiceSession.paused&&!inputTrack.enabled&&job.revision===0")
    p.locator("#stepChoices input").first.check()
    assert "已选 1 / 2" in p.inner_text("#stepStatus")
    p.click("#stepAccept")
    p.wait_for_function("()=>job.revision===1")
    p.click("#voice")
    for verdict in ["cull", "keep"]:
        p.evaluate("v=>mutate('manual',{indices:[1],value:v})", verdict)
    p.click("#stepHistory")
    p.wait_for_selector("#stepChoices:has-text('整组不可撤销')")
    assert "语音" in p.inner_text("#stepChoices") and not p.locator("#stepChoices button").count()
    assert p.evaluate("job.rows[1].manual==='keep'&&!job.rows[1].recipe.exposure")
    p.fill("#promptText", "不要修改第二张；保留第二张")
    p.click("#interpret")
    p.wait_for_selector("#stepStatus:has-text('保持原样')")
    assert p.is_disabled("#stepAccept") and p.evaluate("job.revision===3")


def test_audio_fence_cancels_inflight_and_never_autostarts(local_page):
    p, folder = local_page
    p.set_default_timeout(12000)
    _open_sequence(p, folder)
    _permission_audio(p)
    p.click("#askPhoto")
    p.fill("#promptText", "核对成品")
    p.evaluate("""()=>{
      const base=api;
      window.packets=[];
      window.sendWhileLocked=()=>base('hear',{pcm:'AA=='}).then(()=>false,()=>true);
      api=(action,req,signal)=>{
        packets.push([action,!!req?.pcm]);
        if(action==='hear')return new Promise(r=>window.completeOld=r);
        return base(action,req,signal);
      };
    }""")
    p.click("#voice")
    p.wait_for_selector("#listening:text('正在听')")
    p.evaluate("()=>{void (async()=>{await feed(.4,6);await feed(0,8)})()}")
    p.wait_for_function("()=>!!window.completeOld")
    p.click("#audioFence")
    assert p.evaluate("inputTrack.stops===1&&!voiceSession&&!testProc.onaudioprocess")
    assert "发送已暂停" in p.inner_text("#captureState")
    assert p.is_disabled("#voice") and p.evaluate("sendWhileLocked()")
    p.evaluate("()=>completeOld({text:'保留第二张；把它调亮半档'})")
    p.click("#interpret")
    p.wait_for_selector("#answer:text('打开独立成品核对')")
    assert p.evaluate("packets.filter(x=>x[1]).length===1 && job.revision===0")
    assert p.input_value("#promptText") == "核对成品"
    p.click("#audioFence")
    assert p.is_enabled("#voice") and p.evaluate("!voiceSession&&!inputTrack.enabled")


@pytest.mark.parametrize("pending", [True, False])
def test_audio_permission_revoked_pending_or_live(local_page, pending):
    p, _ = local_page
    p.set_default_timeout(9000)
    _permission_audio(p)
    p.click("#askPhoto")
    p.fill("#promptText", "核对成品")
    if pending:
        p.evaluate(
            "()=>{navigator.mediaDevices.getUserMedia=()=>new Promise(r=>window.grantLate=r)}"
        )
    p.click("#voice")
    p.wait_for_function("()=>!!window.grantLate||!!voiceSession?.processor")
    p.evaluate("revokeMic()")
    if pending:
        p.evaluate("grantLate(testStream)")
    p.wait_for_selector("#listening:has-text('权限已撤回')")
    assert p.evaluate("inputTrack.stops===1&&!voiceSession&&!window.testProc?.onaudioprocess")
    assert p.input_value("#promptText") == "核对成品" and p.is_enabled("#voice")


def test_audio_fence_covers_feedback_lookup_and_permission_loss(local_page):
    p, folder = local_page
    p.set_default_timeout(12000)
    _permission_audio(p)
    _open_sequence(p, folder)
    data = _reconnect_file(p)
    p.click("#askPhoto")
    p.click("#audioFence")
    p.click("#copilot [data-close]")

    def lookup():
        p.click("#exchangeOpen")
        p.set_input_files("#exchangeFile", data)
        p.click("#feedbackSpeak")

    lookup()
    p.wait_for_selector("#feedbackListening:has-text('发送已暂停')")
    assert p.evaluate("!window.audioOptionsUsed")
    p.click("#exchangeSheet [data-close]")
    p.click("#askPhoto")
    p.click("#audioFence")
    p.click("#copilot [data-close]")
    lookup()
    p.wait_for_selector("#feedbackListening:text('正在听')")
    p.evaluate("revokeMic()")
    p.wait_for_selector("#feedbackListening:has-text('权限已撤回')")
    assert p.evaluate("inputTrack.stops===1 && job.revision===0")
    assert not p.is_checked("#exchangeRows input")

def test_paired_five_scenes_order_direction_failures_export_and_reopen(local_page, tmp_path):
    p, folder = local_page
    _open_sequence(p, folder)
    p.set_default_timeout(12000)

    def open_trials():
        p.click("#cmd")
        p.fill("#command", "摄影任务盲测")
        p.press("#command", "Enter")

    open_trials()
    rows = [
        {
            "pair": i + 1,
            "scene": scene,
            "order": "BA" if i % 2 else "AB",
            "A": {"seconds": 36, "misses": 1, "fatigue": 5},
            "B": {"failure": "timeout"}
            if i == 7
            else {"seconds": 39 if i % 2 else 31, "misses": 0, "fatigue": 4},
        }
        for scene in ("portrait", "landscape", "still", "macro", "architecture")
        for i in range(8)
    ]
    sample = tmp_path / "anonymous.json"
    sample.write_text(json.dumps(rows))
    p.set_input_files("#pairedFile", sample)
    p.wait_for_selector("#pairedStatus:has-text('40 组')")
    assert p.locator("#pairedResult section").count() == 5
    first = p.locator("#pairedResult section").first
    assert "方向相反" in first.inner_text() and "暂不估算区间" in first.inner_text()
    assert "3 / 4 组有效" in first.inner_text() and "+3 秒" in first.inner_text()
    first.locator("summary:has-text('查看失败记录')").press("Enter")
    first.locator("details:not(.pairTradeoffs) p").wait_for()
    assert "增加 · 3 组" in first.locator(".pairTradeoffs summary").inner_text()
    assert "第 8 组 · BA · 任务 B · 超时" in first.inner_text()
    with p.expect_download() as output:
        p.click("#pairedExport")
    result = tmp_path / "report.json"
    output.value.save_as(result)
    summary = json.loads(result.read_text())
    assert summary["scenes"]["still"]["intervalStatus"] == "imbalanced"
    assert "anonymous.json" not in result.read_text()
    p.click("#pairedUndo")
    p.select_option("#pairedScene", "architecture")
    assert p.input_value("#pairedNumber") == "8" and p.input_value("#pairedOrder") == "BA"
    p.click("#pairedDesk [data-close]")
    open_trials()
    assert p.is_disabled("#pairedExport") and not p.inner_text("#pairedResult")

def _make_card_compare_inventory(directory):
    import io
    import os
    import shutil

    from PIL import Image

    left, right = directory / "primary", directory / "second"
    left.mkdir()
    right.mkdir()

    def box(kind, body):
        return (len(body) + 8).to_bytes(4, "big") + kind + body

    picture = io.BytesIO()
    Image.new("RGB", (800, 600), "gray").save(picture, "JPEG")
    jpeg = picture.getvalue()
    for i in range(3):
        exif = Image.Exif()
        exif.update(
            {42033: "unit-canon", 36867: "2026:04:01 00:00:01", 36881: "+09:00", 37521: "142"}
        )
        raw = left / f"IMG_{i:04d}.cr3"
        raw.write_bytes(
            box(b"ftyp", b"crx ")
            + box(b"CMT1", exif.tobytes()[6:])
            + box(b"PRVW", bytes(12) + len(jpeg).to_bytes(4, "big") + jpeg)
            + box(b"mdat", bytes(1 + i))
        )
        if i == 0:
            exif[42033] = "000000"
        if i == 1:
            exif[36867] = "2026:03:31 23:59:59"
        side = right / f"IMG_{i:04d}.jpg"
        Image.new("RGB", (80, 60), "gray").save(side, exif=exif)
        if i == 1:
            shutil.copyfile(side, left / side.name)
    for i in range(35):
        shutil.copyfile(right / "IMG_0002.jpg", left / f"copy_{i:02d}.jpg")
    for item in [*left.iterdir(), *right.iterdir()]:
        os.utime(item, (1700000000, 1700000000))
    return left, right


def test_card_group_page_bounds_clock_and_serial_disagreement(local_page):
    p, folder = local_page
    p.set_default_timeout(13000)
    a, b = _make_card_compare_inventory(folder.parent)
    p.click("#openFolder")
    p.fill("#path", str(a))
    p.click("#cardRun")
    p.click("#cardReport summary:has-text('同目录配对待核')")
    p.wait_for_selector("#cardReport .cardIssue:has-text('拍摄时刻不同')")
    p.click("#cardReport summary:has-text('重复内容')")
    group = p.locator("#cardReport details").filter(has_text="重复内容").last
    group.get_by_text("1–16 / 35", exact=False).first.wait_for()
    assert "1–16 / 35" in group.inner_text()
    assert "copy_15.jpg" in group.inner_text() and "copy_16.jpg" not in group.inner_text()
    group.get_by_role("button", name="下一页").press("Enter")
    assert "17–32 / 35" in group.inner_text() and "copy_00.jpg" not in group.inner_text()
    p.keyboard.press("Enter")
    assert "33–35 / 35" in group.inner_text()
    assert p.evaluate("document.activeElement.textContent") == "上一页"
    p.keyboard.press("Enter")
    assert "17–32 / 35" in group.inner_text()
    group.locator("summary").click()
    group.locator("p").first.wait_for(state="detached")
    p.click("#cardCompare summary")
    p.fill("#cardOtherPath", str(b))
    p.press("#cardOtherPath", "Enter")
    p.click("#cardCompareRows summary:has-text('机身、时间或份数待核')")
    p.wait_for_selector("#cardCompareRows .cardIssue:has-text('机身代号缺失或无效')")
    p.click("#cardCompareRows summary:has-text('跨来源 RAW 与 JPEG 候选')")
    p.wait_for_selector("#cardCompareRows p b:has-text('IMG_0002.cr3')")
    assert "unit-canon" not in p.inner_text("#cardCompareRows")
    p.set_viewport_size({"width": 320, "height": 740})
    assert p.evaluate("folder.scrollWidth<=folder.clientWidth+1 && !job")
    p.click("#cardCompareClear")
    assert not p.inner_text("#cardCompareRows")
    assert p.is_enabled("#local .primary")

def test_sync_pair_coalesces_rapid_keys_and_blocks_one_broken_side(local_page):
    page, folder = local_page
    _start_sync_preview(page, folder)
    page.click("#syncEdit")
    page.wait_for_selector("#applySync:enabled")
    page.evaluate("""()=>{
        const send=window.fetch;
        window.pairCalls=[];
        window.failSide=false;
        window.fetch=async (url,options)=>{
            if(url!='/studio/preview') return send(url,options);
            const payload=JSON.parse(options.body);
            pairCalls.push(payload);
            const result=await send(url,options);
            if(!failSide) return result;
            const bytes=new Uint8Array(await result.arrayBuffer());
            const n=new DataView(bytes.buffer).getUint32(0);
            bytes.fill(0,8+n);
            return new Response(bytes,{headers:{'Content-Type':'application/octet-stream'}});
        };
        const first=syncStrip.firstElementChild;
        first.focus();
        for(let n=0;n<5;n++)
            document.activeElement.dispatchEvent(new KeyboardEvent('keydown',{key:'ArrowRight',bubbles:true}));
    }""")
    page.wait_for_function("()=>pairCalls.length && syncBatch.previewReady")
    assert page.evaluate("""()=>pairCalls.length===1 && pairCalls[0].syncStamp.length===64 &&
        pairCalls[0].indices[0]===+syncStrip.children[5].dataset.index &&
        syncBefore.naturalWidth>0 && syncAfter.naturalWidth>0""")
    page.set_viewport_size({"width": 320, "height": 790})
    page.wait_for_function("""()=>{
        const frame=syncStrip.getBoundingClientRect();
        const selected=syncStrip.querySelector('[aria-pressed=true]').getBoundingClientRect();
        return selected.left>=frame.left-1 && selected.right<=frame.right+1;
    }""")
    page.evaluate("failSide=true")
    page.press("#syncStrip button:focus", "End")
    page.wait_for_selector("#syncFailed:visible")
    assert page.is_disabled("#applySync")
    assert page.evaluate(
        "!syncURLs.length && !document.querySelector('#syncPair img[src]') && job.revision===0"
    )
    page.evaluate("failSide=false")
    page.press("#syncRetrySample", "Enter")
    page.wait_for_selector("#applySync:enabled")
    assert page.evaluate("syncBatch.failed.size===0 && pairCalls.length===3")


def test_sync_pair_hidden_suspends_without_automatic_restart(local_page):
    page, folder = local_page
    _start_sync_preview(page, folder)
    page.click("#syncEdit")
    page.wait_for_selector("#applySync:enabled")
    page.evaluate("""()=>{
        const send=window.fetch;
        window.requests=0;
        window.fetch=(url, opts)=>{
            if(url==='/studio/preview' && ++requests===1){
                window.suspendedSignal=opts.signal;
                return new Promise(resolve=>{ window.latePair=()=>resolve(new Response('bad')); });
            }
            return send(url,opts);
        };
        syncStrip.lastElementChild.click();
    }""")
    page.wait_for_selector("#syncPair[aria-busy=true]")
    page.evaluate("""()=>{
        Object.defineProperty(document,'hidden',{value:true,configurable:true});
        document.dispatchEvent(new Event('visibilitychange'));
        delete document.hidden;
        document.dispatchEvent(new Event('visibilitychange'));
        latePair();
    }""")
    page.wait_for_selector("#retrySync")
    assert "后台" in page.inner_text("#syncUnavailable")
    assert page.is_hidden("#syncRecovery")
    assert page.evaluate(
        "requests===1 && suspendedSignal.aborted && !syncURLs.length && !syncBatch.plan"
    )
    assert page.is_disabled("#applySync") and page.is_hidden("#syncPair")
    page.press("#retrySync", "Enter")
    page.wait_for_selector("#applySync:enabled")
    assert page.evaluate("requests===2 && job.revision===0 && syncBatch.previewReady")
    page.keyboard.press("Escape")
    page.wait_for_function("()=>!syncBatch && !syncURLs.length")
    assert page.evaluate("job.revision===0 && recipe.exposure===0.05")


@pytest.mark.parametrize("mode", ["quiet", "quiet-cold", "auto", "lost"])
def test_analysis_interrupt_background_manual_and_signal_loss(local_page, monkeypatch, mode):
    from pixcull import studio_thumbnails
    from pixcull.studio_resources import Budget

    # A fresh worker can poll the detector before the first measurement.
    # Make both histories deterministic, regardless of test order or CI group.
    cold = mode == "quiet-cold"
    if cold:
        mode = "quiet"
    readiness = iter([False] if cold else [])
    monkeypatch.setattr(studio._detection_preparation, "ready", lambda: next(readiness, True))
    gate = Budget(probe=lambda: (0, 1))
    monkeypatch.setattr(studio, "budget", gate)
    monkeypatch.setattr(studio_thumbnails, "budget", gate)
    p, folder = local_page
    _open_sequence(p, folder)
    if mode != "auto":
        p.click("#cmd")
        p.fill("#command", "低占用")
        p.press("#command", "Enter")
        p.wait_for_selector("#thumbDesk[open] #thumbApply:enabled")
        assert "后台" in p.inner_text("#resourceNote")
        p.select_option("#resourceMode", "quiet")
        p.click("#thumbApply")
        p.wait_for_selector("#resourceLive:has-text('每批 2 张')")
        p.click("#thumbDesk [data-close]")
    entered, allow = threading.Event(), threading.Event()
    reads = []
    original = studio._measurement

    def hold(path):
        reads.append(path.name)
        if len(reads) == 1:
            entered.set()
            assert allow.wait(20)
        return original(path)

    monkeypatch.setattr(studio, "_measurement", hold)
    p.evaluate(
        """lost => {
      const original = api;
      window.actions = [];
      window.preparingPolls = [];
      api = (action, ...args) => {
        actions.push(action);
        if (lost && action === 'pauseRequest') return Promise.reject(Error('lost'));
        return original(action, ...args).then(result => {
          if (action === 'step' && result.preparing) preparingPolls.push(result.done);
          return result;
        });
      };
      window.visibility = value => {
        Object.defineProperty(document, 'hidden', {value, configurable:true});
        document.dispatchEvent(new Event('visibilitychange'));
      };
    }""",
        mode == "lost",
    )
    p.click("#mainPick")
    p.fill("#count", "4")
    p.click("#apply")
    try:
        assert entered.wait(6)
        if mode == "quiet":
            p.wait_for_selector("#status:has-text('可随时请求暂停')")
            assert p.is_enabled("#mainPick") and p.evaluate("job.done===0 && running")
            with p.expect_response(
                lambda r: '"pauseRequest"' in (r.request.post_data or "")
            ) as ack:
                p.evaluate("visibility(true)")
            assert ack.value.json()["requested"]
            p.evaluate("visibility(false)")
        else:
            if mode == "auto":
                p.evaluate("visibility(true);visibility(false)")
                assert p.evaluate("!stopRequested && !actions.includes('pauseRequest')")
                with p.expect_response(
                    lambda r: '"pauseRequest"' in (r.request.post_data or "")
                ) as ack:
                    assert p.inner_text("#mainPick") == "暂停检测"
                    assert p.get_attribute("#pickRail", "aria-label") == "暂停检测"
                    p.click("#configure")
                assert ack.value.json()["requested"]
            else:
                p.click("#mainPick")
                p.wait_for_selector("#status:has-text('未送达')")
        assert (
            p.is_disabled("#mainPick")
            and p.is_disabled("#configure")
            and p.is_disabled("#pickRail")
        )
        p.evaluate("document.getElementById('pickRail').click()")
        assert p.evaluate("actions.filter(x=>x==='pauseRequest').length===1 && !job.applied")
    finally:
        allow.set()
    p.wait_for_function("()=>!running && !job.task && job.draft && !job.applied", timeout=20000)
    expected = 2 if mode == "lost" else 1
    assert p.evaluate("job.done") == len(reads) == expected
    assert p.get_attribute("#pickRail", "aria-label") == "继续检测"
    assert p.inner_text("#configure").strip() == "继续检测"
    assert p.evaluate("preparingPolls") == ([0] if cold else [])
    assert p.evaluate("actions.filter(x=>x==='step').length") == 1 + int(cold)
    assert p.evaluate("!actions.slice(actions.indexOf('pauseRequest')).includes('step')")
    assert not p.is_hidden("#progress")
    assert p.evaluate("actions.includes('pause')") == (mode == "lost")
    if mode == "quiet":
        assert "后台" in p.inner_text("#status")
        p.reload()
        p.click("#recent button")
        p.wait_for_selector("#status:has-text('后台')")
        p.click("#pauseResources")
        p.wait_for_selector("#resourceAdvice:has-text('返回图库')")
        p.click("#thumbDesk [data-close]")
        assert p.evaluate("!running && job.done===1 && !job.task")
    p.click("#mainPick")
    assert p.input_value("#count") == "4"
    p.click("#apply")
    p.wait_for_function("()=>job.applied && job.done===14 && !job.task", timeout=30000)
    assert len(reads) == len(set(reads)) == 14 and p.evaluate("!job.pauseReason")


def test_sync_quiet_header_pause_retry_and_zero_progress(local_page, monkeypatch):
    from pixcull.studio_resources import Budget

    p, folder = local_page
    for i in range(14, 73):
        Image.new("RGB", (70, 90), (i, 42, 30)).save(folder / f"{i}.jpg")
    gate = Budget(probe=lambda: (0, 1))
    monkeypatch.setattr(studio, "budget", gate)
    _start_sync_preview(p, folder)
    gate.configure(studio._project(p.evaluate("job.id")), "quiet")
    p.evaluate("""() => {
        const send = api;
        window.windows = [];
        window.injectStall = false;
        api = async (op, data, signal) => {
          if (op !== 'syncScan') return send(op,data,signal);
          const res = await send(op,data,signal);
          windows.push(data.indices.slice(0,res.checked));
          if (injectStall) return {...res, checked:0};
          return {...res, restMs:windows.length === 1 ? 12000 : 0};
        };
    }""")
    p.click("#syncEdit")
    p.wait_for_selector("#scanCount:has-text('6 / 73')")
    assert "低占用" in p.inner_text("#scanHint")
    p.click("#pauseSyncRead")
    p.wait_for_selector("#retrySync:focus")
    assert "已暂停" in p.inner_text("#syncUnavailable")
    assert p.is_hidden("#syncScan") and p.is_disabled("#applySync")
    assert p.evaluate("windows.length===1 && !syncBatch.plan && job.revision===0")
    p.evaluate("injectStall=true")
    p.press("#retrySync", "Enter")
    p.wait_for_selector("#syncProblem:has-text('进度异常')")
    assert p.evaluate("windows.length===2 && job.revision===0") and p.is_disabled("#applySync")
    p.evaluate("injectStall=false")
    p.click("#retrySync")
    p.wait_for_selector("#applySync:enabled", timeout=15000)
    assert sorted(p.evaluate("windows.slice(2).flat()")) == list(range(73))
    assert p.evaluate("job.revision===0 && syncBatch.request.value.exposure===0.05")
    p.click("#applySync")
    p.wait_for_function("()=>job.revision===1")
    p.click("#undo")
    p.wait_for_function("()=>job.revision===2 && job.rows.every(r=>!r.recipe.exposure)")


@pytest.mark.parametrize("finish", ["resume", "late", "rejected", "suspend_failed", "mute"])
def test_voice_clock_pauses_before_rearming_and_releases_on_failure(local_page, finish):
    p, folder = local_page
    _open_sequence(p, folder)
    _audio_sandbox(p)
    p.evaluate(
        """finish => {
        const Sim = window.AudioContext;
        window.power = [];
        window.AudioContext = class extends Sim {
          suspend() {
            power.push(['suspend',inputTrack.enabled]);
            if (finish === 'suspend_failed') return Promise.reject(Error('blocked'));
            return Promise.resolve();
          }
          resume() {
            power.push(['resume',inputTrack.enabled]);
            if (power.length > 1) return new Promise((ok, fail) => {
              window.rearm=()=>finish === 'rejected' ? fail(Error('blocked')) : ok();
            });
          }
          close() { power.push(['close',inputTrack.enabled]); }
        };
    }""",
        finish,
    )
    p.click("#askPhoto")
    p.click("#voice")
    p.wait_for_selector("#listening:text('正在听')")
    p.click("#listenPause")
    assert p.evaluate("power[1]") == ["suspend", False]
    if finish == "suspend_failed":
        p.wait_for_selector("#listening:has-text('已关闭收音')")
        assert p.evaluate("!voiceSession && inputTrack.stops===1 && !inputTrack.enabled")
        return
    p.click("#listenPause")
    assert p.evaluate("power[2]") == ["resume", False]
    assert p.is_disabled("#listenPause")
    p.evaluate("()=>feed(.5, 32)")
    assert p.evaluate("voiceSession.paused && !voiceSession.samples && !inputTrack.enabled")
    if finish == "late":
        p.click("#voice")
    elif finish == "mute":
        p.evaluate("()=>inputTrack.onmute()")
    p.evaluate("()=>rearm()")
    if finish == "resume":
        p.wait_for_selector("#listenPause:enabled")
        assert p.evaluate("inputTrack.enabled && !voiceSession.paused")
        p.evaluate("()=>feed(0, 4)")
        assert p.evaluate("voiceSession.samples") == 4096
    elif finish == "mute":
        assert p.evaluate("voiceSession.muted && voiceSession.paused && !inputTrack.enabled")
        assert p.is_disabled("#listenPause")
    else:
        if finish == "rejected":
            p.wait_for_selector("#listening:has-text('已关闭收音')")
        assert p.evaluate("inputTrack.stops===1 && !inputTrack.enabled && !voiceSession")
        assert p.evaluate("power.at(-1)") == ["close", False]
    assert p.evaluate("job.revision===0")


def test_voice_silent_web_audio_clock_stops_while_paused(local_page):
    """A real Chromium render clock with a zero-valued source and a silent sink."""
    p, folder = local_page
    _open_sequence(p, folder)
    p.evaluate("()=>{ window.NativeClock=window.AudioContext; }")
    _audio_sandbox(p)
    p.evaluate("""() => {
        window.hearCalls = 0;
        const send = api;
        api = (op,...args) => {
          if (op === 'hear') { hearCalls++; return Promise.reject(Error('unexpected hearing')); }
          return send(op,...args);
        };
        window.AudioContext = class extends NativeClock {
          constructor(opts) { super({...opts,sinkId:{type:'none'}}); window.clock=this; }
          createMediaStreamSource(stream) {
            if (stream !== window.testStream || this.sinkId?.type !== 'none') throw Error('not silent');
            const node = this.createConstantSource();
            node.offset.value=0;
            node.start();
            return node;
          }
        };
    }""")
    p.click("#askPhoto")
    p.click("#voice")
    p.wait_for_function("()=>voiceSession?.samples>=4096")
    p.click("#listenPause")
    p.wait_for_function("()=>clock.state==='suspended' && !voiceSession.clockChange")
    snapshot = p.evaluate("[clock.currentTime, voiceSession.samples]")
    p.wait_for_timeout(320)
    assert p.evaluate("[clock.currentTime, voiceSession.samples]") == snapshot
    assert p.evaluate("!inputTrack.enabled && !hearCalls")
    p.click("#listenPause")
    p.wait_for_function("n=>voiceSession?.samples>n && clock.state==='running'", arg=snapshot[1])
    assert p.evaluate("inputTrack.enabled && !hearCalls")
    p.keyboard.press("Escape")
    p.wait_for_function("()=>clock.state==='closed' && !voiceSession")
    assert p.evaluate("inputTrack.stops===1 && job.revision===0 && !hearCalls")


@pytest.mark.parametrize("fault", ["source", "queue"])
def test_analysis_reconnect_browser_pauses_without_publishing_and_recovers(
    local_page, monkeypatch, fault
):
    from contextlib import contextmanager

    from pixcull.studio_resources import Budget, SlotTimeoutError

    p, folder = local_page
    gate = Budget(probe=lambda: (0, 1))
    monkeypatch.setattr(studio, "budget", gate)
    original, slot = studio._measurement, gate.slot
    reads = []
    offline = folder.with_name("offline")

    @contextmanager
    def simulate(*args, **kw):
        if fault == "queue" and len(reads) == 1 and kw.get("cancelled"):
            raise SlotTimeoutError("timeout")
        with slot(*args, **kw):
            yield

    def measure(source):
        reads.append(source.name)
        result = original(source)
        if fault == "source" and len(reads) == 2:
            folder.rename(offline)
        return result

    monkeypatch.setattr(studio, "_measurement", measure)
    monkeypatch.setattr(gate, "slot", simulate)
    _open_sequence(p, folder)
    p.click("#mainPick")
    p.fill("#count", "4")
    p.click("#apply")
    p.wait_for_function("()=>!running && job.draft && job.done===1 && !job.applied", timeout=22000)
    assert p.evaluate("job.pauseReason") == fault
    assert p.evaluate("!job.output && job.draft.count===4 && !job.task")
    if fault == "source":
        p.wait_for_selector("#sourceCheck")
        assert p.inner_text("#sourceName") == "01.jpg" and p.is_hidden("#pauseResources")
        p.click("#retrySource")
        p.wait_for_selector("#sourceCheck[data-state=unavailable]")
        assert "另建项目" in p.inner_text("#sourceFeedback")
        assert p.evaluate("!job.task && job.revision===2 && job.done===1")
        p.reload()
        p.click("#recent button")
        p.wait_for_selector("#retrySource:enabled")
        assert "待核对" in p.inner_text("#sourceTitle") and p.evaluate("job.done===1")
        offline.rename(folder)
        p.focus("#retrySource")
        p.press("#retrySource", "Enter")
        p.wait_for_selector("#sourceCheck[data-state=ready]")
        p.wait_for_selector("#mainPick:focus")
        assert len(reads) == 2 and p.evaluate("job.revision===2")
    else:
        assert "等待解码超时" in p.inner_text("#status") and p.is_hidden("#sourceCheck")
        p.click("#pauseResources")
        p.wait_for_selector("#resourceAdvice:has-text('等待解码超时')")
        p.click("#thumbDesk [data-close]")
        monkeypatch.setattr(gate, "slot", slot)
    p.click("#mainPick")
    assert p.input_value("#count") == "4"
    p.click("#apply")
    p.wait_for_function("()=>job.applied && !job.task && job.done===14", timeout=30000)
    assert p.is_hidden("#sourceCheck") and not p.inner_text("#sourceName")
    assert p.evaluate("job.summary.selected===4 && !job.pauseReason && job.summary.unreadable===0")
    assert reads.count("00.jpg") == 1 and len(reads) == (15 if fault == "source" else 14)
    p.click("#undo")
    p.wait_for_function("()=>!job.applied && !job.output")


def test_analysis_reconnect_close_during_probe_never_revives_old_status(local_page, monkeypatch):
    from pixcull.studio_resources import Budget

    p, folder = local_page
    monkeypatch.setattr(studio, "budget", Budget(probe=lambda: (0, 1)))
    _open_sequence(p, folder)
    moved = folder.with_name("disconnected")
    folder.rename(moved)
    p.click("#mainPick")
    p.fill("#count", "4")
    p.click("#apply")
    p.wait_for_selector("#retrySource")
    p.evaluate("""()=>{
      const original=api;
      window.checks=0;
      api=(action,extra,signal)=>{
        if (action!=='analysisCheck' || ++checks>1) return original(action,extra,signal);
        window.firstCheck=signal;
        return new Promise(resolve=>window.resolveCheck=resolve);
      };
    }""")
    p.click("#retrySource")
    p.wait_for_selector("#sourceCheck[aria-busy=true]")
    p.click("#mainPick")
    assert p.is_hidden("#settings") and p.is_disabled("#retrySource")
    assert "仍在核对" in p.inner_text("#sourceFeedback")
    p.click("#back")
    p.wait_for_selector("#recent button")
    assert p.evaluate("firstCheck.aborted && sourceCheck.hidden && !sourceName.textContent")
    p.click("#recent button")
    p.wait_for_selector("#retrySource:enabled")
    p.evaluate("()=>resolveCheck({available:true,index:0})")
    p.wait_for_selector("#sourceCheck[data-state=paused]")
    assert "接回原盘" in p.inner_text("#sourceFeedback") and p.evaluate("checks===1")
    moved.rename(folder)
    p.click("#retrySource")
    p.wait_for_selector("#sourceCheck[data-state=ready]")
    assert p.evaluate("checks===2 && !job.task && job.done===0 && job.revision===2")


def test_verdict_conflict_on_other_frame_has_durable_feedback_and_safe_retry(
    local_page, monkeypatch
):
    import shutil

    from pixcull.studio_resources import Budget

    p, folder = local_page
    monkeypatch.setattr(studio, "budget", Budget(probe=lambda: (0, 1)))
    monkeypatch.setattr(
        studio,
        "_measurement",
        lambda _: {"metrics": {"over": 0, "under": 0, "detail": 8, "people": []}},
    )
    _open_sequence(p, folder)
    p.click("#mainPick")
    p.fill("#count", "4")
    p.click("#apply")
    p.wait_for_function("()=>job.applied && !running && job.done===14", timeout=25000)
    before = p.evaluate("job.revision")
    table = studio._project(p.evaluate("job.id")) / "output/scores.csv"
    snapshot = table.read_bytes()
    p.click("#frame2")
    # Simulate a different directory at the same mount path without editing originals.
    saved = folder.rename(folder.with_name("preserved"))
    shutil.copytree(saved, folder)
    with p.expect_response(
        lambda r: (
            r.url.endswith("/studio/api") and r.request.post_data_json.get("action") == "manual"
        )
    ) as response:
        _sequence(p, "1j2")
    error = response.value
    assert error.status == 409 and error.json()["code"] == "analysis_source"
    assert "未保存本次判片" in p.inner_text("#notice")
    p.wait_for_selector("#saveFeedback[data-state=error]")
    message = p.inner_text("#saveFeedback")
    assert "2 项未确认" in message and "第 1 张" in message and "00.jpg" in message
    assert str(folder) not in message and p.get_attribute("#saveFeedback", "title") == message
    assert p.evaluate("job.revision") == before and snapshot == table.read_bytes()
    assert p.evaluate("job.rows.every(r => !r.manual) && !saving && decisions.length===0")
    assert p.eval_on_selector(
        "#foot label",
        """label => {
          const caption = document.createRange();
          caption.selectNodeContents(label.firstChild);
          return caption.getClientRects().length === 1
            && label.parentElement.scrollWidth <= label.parentElement.clientWidth + 1;
        }""",
    )
    p.focus("#saveIssue")
    p.press("#saveIssue", "Enter")
    p.wait_for_selector("#saveIssueDialog[open] button:focus")
    assert "第 1 张 · 00.jpg" in p.inner_text("#saveIssueSource")
    assert "2 项未确认" in p.inner_text("#saveIssueCount")
    labels = p.locator("#saveIssueList li").all_inner_texts()
    assert len(labels) == 2 and "第 3 张" in labels[0] and "第 4 张" in labels[1]
    p.keyboard.press("Escape")
    p.wait_for_selector("#saveIssue:focus")
    assert p.evaluate("job.revision") == before
    folder.rename(folder.with_name("other"))
    saved.rename(folder)
    p.click("#frame1")
    _sequence(p, "3")
    p.wait_for_selector("#saveFeedback[data-state=ok]")
    assert p.is_hidden("#saveIssue") and p.locator("#saveIssueList li").count() == 0
    assert p.evaluate("job.rows[1].manual==='cull' && !job.rows[0].manual")
    assert p.evaluate("job.revision") == before + 1 and snapshot != table.read_bytes()


def test_detector_preparation_is_pausable_before_the_first_photo(local_page, monkeypatch):
    from pixcull.studio_resources import Budget

    p, folder = local_page
    preparation = studio._DetectionPreparation()
    release = threading.Event()
    monkeypatch.setattr(studio, "_detection_preparation", preparation)
    monkeypatch.setattr(studio, "_prepare_detector", lambda: release.wait(60))
    monkeypatch.setattr(studio, "budget", Budget(probe=lambda: (0, 1)))
    monkeypatch.setattr(studio, "_measurement", lambda _: pytest.fail("unexpected frame read"))
    _open_sequence(p, folder)
    p.click("#mainPick")
    p.fill("#count", "3")
    try:
        p.click("#apply")
        p.wait_for_selector("#status:has-text('正在加载本机检测组件')")
        assert p.is_enabled("#mainPick") and p.evaluate("job.done===0 && running")
        p.click("#askPhoto")
        p.wait_for_selector("#analysisState:has-text('准备检测器')")
        assert "保留检测设置" in p.inner_text("#analysisHint")
        assert p.eval_on_selector("#analysisMeter", "m=>[m.max,m.value]") == [14, 0]
        p.fill("#promptText", "先核对本组")
        p.keyboard.press("Escape")
        p.wait_for_selector("#copilot", state="hidden")
        p.press("#mainPick", "Enter")
        p.wait_for_function("()=> !running && !job.task && job.draft?.count===3")
        assert p.evaluate("job.done===0 && !job.applied && !preparingAnalysis")
        p.reload()
        p.click("#recent button")
        p.wait_for_selector("#frame0")
        assert p.evaluate("job.draft.count===3 && job.done===0 && !job.task")
        assert p.get_attribute("#pickRail", "aria-label") == "继续检测"
    finally:
        release.set()
        assert preparation.finished.wait(5)


@pytest.mark.parametrize("change", ["selection", "order", "revision", "geometry"])
def test_numeric_recovery_resize_keeps_only_the_draft(local_page, change):
    p, folder = local_page
    _open_sequence(p, folder)
    p.click("#askPhoto")
    p.evaluate("()=>recoverCount({count:12, language:'zh'},true)")
    p.fill("#recoveryCount", "８")
    p.set_viewport_size({"width": 320, "height": 740})
    assert p.evaluate("activeCount()?.count===12 && !job.task && job.revision===0")
    if change == "geometry":
        p.press("#recoveryCount", "Enter")
        p.wait_for_selector("#execute:enabled")
        p.set_viewport_size({"width": 950, "height": 640})
        p.click("#execute")
        assert p.is_hidden("#settings") and p.is_disabled("#execute")
    else:
        p.evaluate({
            "selection": "()=>chosen.add(3)",
            "order": "()=>visible.reverse()",
            "revision": "()=>job.revision++",
        }[change])
        p.press("#recoveryCount", "Enter")
        assert p.is_disabled("#execute") and p.is_hidden("#countRecovery")
        assert "选区已变" in p.inner_text("#answer")
    assert not p.evaluate("job.task || running || job.applied")


def test_color_slow_hint_escape_reopen_ignores_old_result(local_page):
    p, folder = local_page
    _open_sequence(p, folder)

    def open_proof():
        p.click("#cmd")
        p.fill("#command", "ICC")
        p.press("#command", "Enter")
        p.wait_for_selector("#colorDesk[open]")

    open_proof()
    p.evaluate("""() => {
        const original=api;
        api=async (action,...args)=>{
            if (action!=='colorProof') return original(action,...args);
            api=original;
            return new Promise((resolve,reject)=>{
                window.releaseColor=()=>reject(Error('上一次操作已过期'));
            });
        };
    }""")
    p.press("#colorRun", "Enter")
    p.set_viewport_size({"width": 320, "height": 720})
    p.wait_for_selector("#colorStatus:has-text('按 Esc')")
    assert p.is_disabled("#colorSave") and p.is_disabled("#colorRun")
    assert p.eval_on_selector("#colorDesk", "e=>e.scrollWidth<=e.clientWidth+1")
    p.keyboard.press("Escape")
    p.wait_for_selector("#colorDesk", state="hidden")
    p.set_viewport_size({"width": 1280, "height": 800})
    open_proof()
    p.evaluate("releaseColor()")
    assert "过期" not in p.inner_text("#colorStatus")
    assert "Esc" not in p.inner_text("#colorStatus")
    assert p.is_enabled("#colorRun") and p.is_disabled("#colorSave")
    p.click("#colorRun")
    p.wait_for_selector("#colorSave:enabled")
    assert "已检查" in p.inner_text("#colorStatus")
    assert p.evaluate("job.revision===0")


def test_plan_equivalence_never_interprets_titles_as_commands(local_page):
    page, folder = local_page
    (folder / "00.jpg").rename(folder / "00-<em>pick 7 photos<em>.jpg")
    _open_sequence(page, folder)
    page.keyboard.press("Shift+ArrowRight")
    page.click("#askPhoto")

    def preview(text):
        page.fill("#promptText", text)
        page.click("#interpret")
        return page.inner_text("#answer"), page.locator("#planTargets img").evaluate_all(
            "items=>items.map(item=>item.alt)"
        )

    for commands in (
        ("挑十二张", "pick 12 photos", "12枚を選ぶ"),
        ("排除闭眼", "show photos without closed eyes", "目つぶりを除く"),
        ("比片", "compare", "比較"),
        ("暖一点、导出两套尺寸", "warmer and export two sizes", "暖かくして2サイズで書き出す"),
    ):
        results = []
        for command in commands:
            results.append(preview(command))
            assert page.is_enabled("#execute"), command
            assert not page.locator("#planTargets em").count()
        assert results[0] == results[1] == results[2]
    for command in ("挑十二张 ../00.jpg", "brighten ID 99999", "比較 ../0.CR3", "挑3张 <em>"):
        preview(command)
        assert page.is_disabled("#execute")
    assert page.evaluate("job.revision===0")


def test_key_cleanup_survives_reload_and_never_retries_model(local_page, monkeypatch):
    from pixcull import studio_assistant, studio_profiles

    class PausedVault:
        def __init__(self):
            self.items = {}
            self.blocked = True

        def set_password(self, service, account, value):
            self.items[service, account] = value

        def get_password(self, service, account):
            return self.items.get((service, account))

        def delete_password(self, service, account):
            if self.blocked:
                raise PermissionError("backend-private-detail")
            del self.items[service, account]

    p, _ = local_page
    store = PausedVault()
    monkeypatch.setattr(studio_profiles, "_vault", lambda: store)
    calls = []
    monkeypatch.setattr(studio_assistant, "_query", lambda *a: calls.append(a))
    p.set_viewport_size({"width": 320, "height": 736})
    p.click("#modelHub")
    p.select_option("#vendor", "ollama")
    p.fill("#model", "test-local-only")
    p.fill("#secret", "synthetic-example-key")
    p.check("#storeKey")
    p.press("#saveModel", "Enter")
    p.wait_for_selector("#removeKey")
    p.once("dialog", lambda d: d.dismiss())
    p.click("#removeKey")
    assert p.is_hidden("#keyCleanup") and len(store.items) == 1
    p.once("dialog", lambda d: d.accept())
    p.click("#removeKey")
    p.wait_for_selector("#finishKeyCleanup:focus")
    assert "尚未确认" in p.inner_text("#probeState")
    assert p.is_hidden("#removeKey") and p.is_disabled("#saveModel")
    assert p.eval_on_selector("#modelPanel", "e=>e.scrollWidth<=e.clientWidth+1")
    assert p.locator("#finishKeyCleanup").bounding_box()["height"] >= 44
    p.reload()
    p.click("#modelHub")
    p.wait_for_selector("#finishKeyCleanup:focus")
    p.press("#finishKeyCleanup", "Enter")
    p.wait_for_selector("#probeState:has-text('清理未完成')")
    assert len(store.items) == 1
    assert "backend-private-detail" not in p.inner_text("#service")
    assert not p.input_value("#secret")
    store.blocked = False
    p.fill("#modelLabel", "仍在编辑")
    with p.expect_request(
        lambda r: r.url.endswith("/studio/api") and r.post_data_json["action"] == "cleanupModelKey"
    ) as sent:
        p.click("#finishKeyCleanup")
    p.wait_for_selector("#modelLabel:focus")
    assert not ({"secret", "config", "handle"} & set(sent.value.post_data_json))
    assert p.input_value("#modelLabel") == "仍在编辑"
    assert p.is_hidden("#keyCleanup") and p.is_enabled("#saveModel")
    assert not store.items and not calls
    assert "synthetic-example-key" not in p.evaluate("JSON.stringify([localStorage,sessionStorage])")


def test_vision_checks_separate_interruption_decline_and_stale_results(local_page, monkeypatch):
    import io

    from pixcull import studio_models

    p, _ = local_page
    calls = []

    def recognize(cfg, system, prompt, schema, *, generated):
        calls.append(1)
        if len(calls) == 2:
            raise studio_models.ModelError("请求超时", code="timeout")
        with Image.open(io.BytesIO(generated)) as im:
            right = im.getpixel((195, 60))[0] > 128
        if len(calls) == 3:
            right = not right
        return "right" if right else "left"

    monkeypatch.setattr(studio_models, "query", recognize)
    p.set_viewport_size({"width": 320, "height": 760})
    p.click("#modelHub")
    p.select_option("#vendor", "ollama")
    p.fill("#model", "local-demo")
    p.select_option("#modelRole", "both")
    p.press("#probeVision", "Enter")
    p.press("#probeSend", "Enter")
    p.wait_for_selector("#visionResult:has-text('检测中断')")
    assert p.locator("#visionChecks [data-test=ok]").count() == 1
    assert p.locator("#visionChecks [aria-label=检测中断]").count() == 1
    assert p.eval_on_selector("#modelPanel", "e=>e.scrollWidth<=e.clientWidth+1")
    p.click("#probeVision")
    p.click("#probeSend")
    p.wait_for_selector("#visionChecks [data-test=fail]")
    assert "位置识别有误" in p.inner_text("#visionResult")
    assert p.locator("#visionChecks [data-test=pending]").count() == 1
    assert len(calls) == 3
    p.click("#probeVision")
    p.click("#probeSend")
    p.wait_for_selector("#visionResult:has-text('2 / 2')")
    assert len(calls) == 5 and p.locator("#visionChecks [data-test=ok]").count() == 2
    result = p.inner_text("#visionChecks")
    assert "左侧红色块" in result and "右侧红色块" in result
    assert p.inner_text("#testScore") == "未检测"
    p.fill("#model", "another-model")
    assert p.inner_text("#visionResult") == "未检测"
    assert p.locator("#visionChecks [data-test=pending]").count() == 2


@pytest.mark.parametrize("exit_mode", ["escape", "timeout", "superseded", "late"])
def test_speech_transport_release_and_fresh_turn(local_page, exit_mode):
    p, folder = local_page
    _open_sequence(p, folder)
    _audio_sandbox(p)
    p.click("#askPhoto")
    p.fill("#promptText", "保留手写草稿")
    p.evaluate("""()=>{
      const send=window.fetch, later=window.setTimeout, now=performance.now.bind(performance);
      window.delayClock=0;
      performance.now=()=>now()+delayClock;
      window.waitingRequests=[]; window.sentCancels=[]; window.expireRecognition=null;
      window.setTimeout=(fn,ms,...args)=>{
        if(ms===45000) window.expireRecognition=fn;
        return later(fn,ms,...args);
      };
      window.fetch=(url, init)=>{
        if(url==='/studio/api'){
          const q=JSON.parse(init.body);
          if(q.action==='voiceCancel'){
            sentCancels.push(q.voiceTurn);
            return Promise.resolve(Response.json({cancelled:true, disposition:'sealed'}));
          }
          if(q.action==='hear')return new Promise(resolve=>{
            // A buffered response can finish even after cancellation.
            waitingRequests.push({key:q.voiceTurn,signal:init.signal,finish:text=>resolve(Response.json({text}))});
          });
        }
        return send(url, init);
      };
    }""")
    p.click("#voice")
    p.wait_for_selector("#listening:text('正在听')")
    p.evaluate("async()=>{await feed(.4,32);void feed(0,8)}")
    p.wait_for_function("waitingRequests.length===2")
    assert p.evaluate("waitingRequests.every(r=>r.signal && !r.signal.aborted)")
    if exit_mode == "escape":
        p.keyboard.press("Escape")
    elif exit_mode == "superseded":
        p.evaluate("()=>feed(.4,12)")
    elif exit_mode == "late":
        p.evaluate("""()=>{
          delayClock=46000;
          waitingRequests[0].finish('挑十二张');
          waitingRequests[1].finish('挑十二张');
        }""")
    else:
        p.evaluate("()=>expireRecognition()")
    if exit_mode in ("timeout", "late"):
        p.wait_for_selector("#voiceNotice:has-text('识别超时')", timeout=3000)
    p.wait_for_function("waitingRequests.every(r=>r.signal.aborted)", timeout=3000)
    assert p.evaluate("sentCancels.length===1 && waitingRequests.every(r=>r.key===sentCancels[0])")
    assert p.is_disabled("#execute") and p.input_value("#promptText") == "保留手写草稿"
    assert p.is_hidden("#voiceWait")
    if exit_mode != "superseded":
        assert p.evaluate("!voiceSession && !inputTrack.enabled")
        p.evaluate("()=>{inputTrack.enabled=true}")
        p.click("#voice")
        p.wait_for_selector("#listening:text('正在听')")
        p.evaluate("()=>feed(.4,12)")
    p.evaluate("()=>{void feed(0,8)}")
    p.wait_for_function("waitingRequests.length===3")
    p.evaluate("""()=>{
       waitingRequests[0].finish('マイクを止めて');
       waitingRequests[1].finish('挑十二张');
    }""")
    assert p.evaluate("voiceSession && waitingRequests[2].key!==sentCancels[0] && !waitingRequests[2].signal.aborted")
    p.evaluate("()=>waitingRequests[2].finish('挑六张')")
    p.wait_for_selector("#answer:has-text('6 张')")
    assert p.is_enabled("#execute") and p.evaluate("job.revision===0 && sentCancels.length===1")


def test_preparation_transport_deadline_does_not_change_new_session(local_page):
    p, _ = local_page
    _audio_sandbox(p)
    p.click("#askPhoto")
    p.fill("#promptText", "不要改动")
    p.click("#audioOptions summary")
    p.evaluate("""()=>{
      const wire=api, later=window.setTimeout;
      window.loads=[]; window.sealed=[];
      window.setTimeout=(fn,ms,...args)=>{
        if(ms===55000) window.expireLoad=fn;
        return later(fn,ms,...args);
      };
      api=(a,q,signal)=>a==='voicePrepare'?
        new Promise(resolve=>loads.push({key:q.voiceTurn,signal,resolve})):
        a==='voiceCancel'?Promise.resolve(sealed.push(q.voiceTurn)):wire(a,q,signal);
    }""")
    button = p.locator("#prepareVoice")
    button.click()
    assert p.evaluate("!!loads[0].signal")
    p.evaluate("()=>expireLoad()")
    assert p.evaluate("loads[0].signal.aborted && sealed[0]===loads[0].key && !voiceSession")
    assert "超时" in p.inner_text("#prepareStatus") and p.is_enabled("#voice")
    button.click()
    p.evaluate("loads[0].resolve({ready:true,streaming:true})")
    assert p.evaluate("!loads[1].signal.aborted && !preparedVoices.size")
    button.press("Escape")
    assert p.evaluate("loads[1].signal.aborted && sealed[1]===loads[1].key")
    assert p.input_value("#promptText") == "不要改动" and p.is_enabled("#voice")


def test_card_precision_details_do_not_suggest_rounded_matches(local_page):
    import os

    p, folder = local_page
    left, right = _make_card_compare_inventory(folder.parent)
    # The shared fixture includes a third, same-stem JPEG on A. Keep it as
    # an unrelated frame so that each split pair has exactly two candidates.
    (left / "IMG_0001.jpg").rename(left / "extra.jpg")
    for index, tags in [
        (0, {36881: "+14:01", 37521: "142"}),
        (1, {}),
        (2, {37521: "142000001"}),
    ]:
        exif = Image.Exif()
        exif.update({42033: "unit-canon", 36867: "2026:04:01 00:00:01", 36881: "+09:00"})
        exif.update(tags)
        path = right / f"IMG_{index:04d}.jpg"
        Image.new("RGB", (80, 60), "gray").save(path, exif=exif)
        os.utime(path, (1700000000, 1700000000))
    p.set_viewport_size({"width": 320, "height": 780})
    p.click("#openFolder")
    p.fill("#path", str(left))
    p.press("#cardRun", "Enter")
    p.wait_for_selector("#cardReport summary")
    p.click("#cardCompare summary")
    p.fill("#cardOtherPath", str(right))
    p.press("#cardOtherPath", "Enter")
    p.locator("#cardCompareRows summary:has-text('机身、时间或份数待核')").press("Enter")
    details = p.locator("#cardCompareRows details[open]")
    details.locator(".cardIssue").first.wait_for()
    result = details.inner_text()
    for expected in ["时区偏移无效", "仅一侧记录了秒以下时间", "拍摄时刻不同", "01.142000001", "01.142 ·"]:
        assert expected in result
    assert not p.locator("#cardCompareRows summary:has-text('跨来源 RAW 与 JPEG 候选')").count()
    assert p.evaluate("folder.scrollWidth<=folder.clientWidth+1 && !job")
    p.click("#cardCompareClear")
    assert not p.inner_text("#cardCompareRows") and p.is_enabled("#local .primary")


def test_taste_effects_follow_newer_choices_and_technical_corrections(local_page):
    p, folder = local_page
    _open_sequence(p, folder)
    p.click("#tasteHub")
    p.click("#tasteToggle")
    p.wait_for_selector("#tasteStart:enabled")
    p.click("#tasteSheet [data-close]")
    p.click("#frame0")
    p.keyboard.press("3")
    p.wait_for_function("()=>!saving && job.taste.events===1")
    p.click("#frame0")
    p.keyboard.press("2")
    p.wait_for_function("()=>!saving && job.taste.events===2")
    before = p.evaluate("job.rows.map(r=>r.manual)")
    p.set_viewport_size({"width": 320, "height": 800})
    p.click("#panelToggle")
    p.click("#tasteHub")
    p.press("#tasteReview summary", "Enter")
    p.wait_for_selector("#tasteTimeline [data-effect=superseded]")
    assert "已被后续判决替代" in p.inner_text("#tasteTimeline")
    assert p.inner_text("#tasteRejected") == "0"
    p.locator("#tasteTimeline li").first.get_by_text("仅作技术纠错", exact=True).press("Enter")
    p.wait_for_selector("#tasteTimeline [data-effect=technical]")
    assert p.inner_text("#tasteRejected") == "1"
    assert "当前有效" in p.inner_text("#tasteTimeline")
    assert p.evaluate("tasteSheet.scrollWidth<=tasteSheet.clientWidth+1")
    assert p.evaluate("job.rows.map(r=>r.manual)") == before
    p.click("#tasteSheet [data-close]")


def test_missing_face_component_does_not_claim_clean_faces(local_page, monkeypatch):
    from pixcull.studio_resources import Budget

    p, folder = local_page
    monkeypatch.setattr(studio, "_detector", lambda: None)
    monkeypatch.setattr(studio, "budget", Budget(probe=lambda: (0, 1)))
    _open_sequence(p, folder)
    p.click("#mainPick")
    p.fill("#count", "4")
    p.click("#apply")
    p.wait_for_selector("#handoff", timeout=30000)
    p.click("#frame0")
    p.wait_for_selector("#evidence:has-text('人脸检测未完成')", state="attached")
    assert p.evaluate("""job.rows.every(r=>r.metrics.face_error && r.metrics.people===null &&
      r.checks.eyes==='unknown' && r.checks.blur==='unknown' && r.metrics.detail>=0)""")
    assert "请手动复核" in p.text_content("#evidence")
    assert p.evaluate("job.applied && !job.task && job.done===14")


@pytest.mark.parametrize("fault", ["early", "cancelled", "malformed", "missed", "busy", "stop"])
def test_caption_before_silence_cannot_hide_a_stop(local_page, fault):
    p, folder = local_page
    _open_sequence(p, folder)
    _audio_sandbox(p)
    p.click("#askPhoto")
    p.fill("#promptText", "先核对交付")
    p.evaluate(
        """mode=>{
        const wire=api;
        window.audioCalls=[];
        api=async(op,q,signal)=>{
            if(op!=='hear')return wire(op,q,signal);
            audioCalls.push([q.voiceTurn,!!q.partial]);
            if(!q.partial)return {text:mode==='stop'?'マイクを止めて':'挑十二张'};
            if(mode==='early'||mode==='stop')throw Error('private-error');
            if(mode==='busy')return {text:'',partial:true,retry:true};
            if(mode==='missed')return {text:'',partial:true,skipped:true};
            if(mode==='cancelled')return {text:'',cancelled:true};
            return {text:42};
        };
    }""",
        fault,
    )
    p.click("#voice")
    p.wait_for_selector("#listening:text('正在听')")
    p.evaluate("()=>feed(.4,32)")
    p.wait_for_function("audioCalls.length===1 && voiceSession.partial===null")
    p.evaluate("()=>feed(0,8)")
    assert p.evaluate("!voiceSession && !inputTrack.enabled && job.revision===0")
    assert p.input_value("#promptText") == "先核对交付" and p.is_disabled("#execute")
    assert "private-error" not in p.inner_text("#copilot")
    if fault == "stop":
        assert "语音已停止" in p.inner_text("#answer")
    else:
        assert "未能核对" in p.inner_text("#voiceNotice")
        assert p.evaluate("document.activeElement===promptText")
    assert p.evaluate("audioCalls.length===2 && audioCalls[0][0]===audioCalls[1][0]")


def test_dropped_caption_is_latched_for_only_one_turn(local_page):
    p, folder = local_page
    _open_sequence(p, folder)
    _audio_sandbox(p)
    p.click("#askPhoto")
    p.evaluate("""()=>{
        const wire=api;
        window.segments=0;
        api=async(op,q,signal)=>{
            if(op!=='hear')return wire(op,q,signal);
            if(q.partial&&++segments===1)return {text:'', skipped:true};
            return {text:'挑六张'};
        };
    }""")
    p.click("#voice")
    p.wait_for_selector("#listening:text('正在听')")
    p.evaluate("()=>feed(.4,32)")
    p.wait_for_selector("#listening:has-text('只响应停止口令')")
    p.evaluate("()=>feed(.4,32)")
    assert p.evaluate("segments===2 && voiceSession.captionFailed")
    p.evaluate("()=>feed(0,8)")
    p.wait_for_selector("#voiceNotice:has-text('未能核对')")
    assert p.is_disabled("#execute") and not p.input_value("#promptText")
    p.evaluate("inputTrack.enabled=true")
    p.click("#voice")
    p.wait_for_selector("#listening:text('正在听')")
    p.evaluate("async()=>{await feed(.4,32);await feed(0,8)}")
    p.wait_for_selector("#answer:has-text('6 张')")
    assert p.is_enabled("#execute") and p.evaluate("job.revision===0")


def test_field_time_sources_filter_focus_reset_and_bad_anchor(local_page):
    import os

    p, folder = local_page
    for i, path in enumerate(sorted(folder.iterdir())):
        exif = Image.Exif()
        exif[42033] = f"body-{i % 2}"
        exif[306 if i == 8 else 36867] = f"2026:01:01 0{8 + i % 2}:0{i // 2}:0{i % 2}"
        exif[36881] = "+15:00" if i == 9 else "+09:00" if i % 2 else "+08:00"
        exif[37521] = "abc" if i == 10 else "105"
        Image.new("RGB", (90, 70), (i * 12, 32, 60)).save(path, exif=exif)
        os.utime(path, (1712000000, 1712000000))
    before = [path.read_bytes() for path in sorted(folder.iterdir())]
    _open_sequence(p, folder)
    p.click("#fieldOpen")
    p.click("#fieldScan")
    p.wait_for_selector("#fieldSave:enabled")
    p.click("#fieldClock > summary")
    p.wait_for_selector("#fieldTimeReview:has-text('时间待核 · 3 张')")
    assert "时间待核" in p.inner_text("#fieldBodies")
    p.fill("#fieldAnchors", "1 2\n9 10")
    assert p.is_hidden("#fieldTimeReview")
    p.click("#fieldPreview")
    p.wait_for_selector("#fieldClockNote:has-text('拍摄时间')")
    assert p.is_disabled("#fieldSave") and not p.inner_text("#fieldTimes")
    p.fill("#fieldAnchors", "3 4\n7 8")
    p.click("#fieldPreview")
    p.wait_for_selector("#fieldSave:enabled")
    assert "含外推" in p.inner_text("#cameraTracks")
    assert "时间待核 · 5 张" in p.inner_text("#fieldTimeReview")
    toggle = p.locator("#fieldTimeReview button")
    toggle.press("Enter")
    assert (
        toggle.evaluate("e=>e===document.activeElement")
        and toggle.get_attribute("aria-pressed") == "true"
    )
    assert p.locator("#fieldTimes .fieldTimeIssue").all_text_contents() == [
        "仅有文件修改时间",
        "时区格式异常",
        "亚秒值异常",
        "锚点外推",
        "锚点外推",
    ]
    p.set_viewport_size({"width": 320, "height": 760})
    assert p.evaluate(
        """()=>[fieldSheet,fieldTimeReview,fieldTimes].every(e=>e.scrollWidth<=e.clientWidth+1)"""
    )
    toggle.press("Space")
    assert p.locator("#fieldTimes .fieldTimeRow").count() == 14
    p.click("#fieldReset")
    p.wait_for_selector("#fieldSave:enabled")
    assert "外推" not in p.inner_text("#fieldTimes")
    assert p.evaluate("job.revision===0")
    assert before == [path.read_bytes() for path in sorted(folder.iterdir())]


@pytest.mark.parametrize("scenario", ["flag", "crop", "clear", "peer"])
def test_exchange_field_comparison_counts_resets_and_restores_receipt(local_page, scenario):
    p, folder = local_page
    _open_sequence(p, folder)
    p.click("#frame0")
    if scenario in ("flag", "clear"):
        p.evaluate("()=>mutate('label',{indices:[0],value:'★★★'})")
    if scenario == "clear":
        p.evaluate("()=>mutate('label',{indices:[0],value:'⚑'})")

    def feedback(changes):
        data = p.evaluate(
            """async changes=>{
          const role=changes.aspect?'editor':'assistant';
          const pack=await api('exchangeIssue',{indices:[0],role});
          return {schema:'pixcull.review.v1',batch:pack.batch,role,
            answers:[{ref:pack.frames[0].ref,vote:role==='editor'?'done':'keep',
                note:'核对后再交片',changes}]};
        }""",
            changes,
        )
        return {
            "name": data["batch"] + ".json",
            "mimeType": "application/json",
            "buffer": json.dumps(data).encode(),
        }

    changes = {
        "flag": {"flag": "拒绝", "mark": "★★★"},
        "clear": {"flag": "clear", "mark": "clear"},
        "crop": {"aspect": "4:5"},
        "peer": {"flag": "拒绝"},
    }[scenario]
    receipt = feedback(changes)
    if scenario == "peer":
        prior = feedback({"flag": "⚑"})
        p.click("#exchangeOpen")
        p.set_input_files("#exchangeFile", prior)
        p.check("#exchangeRows input")
        p.select_option("#exchangeRows select:not([data-field])", "record")
        p.select_option("select[data-field=flag]", "local")
        p.once("dialog", lambda d: d.accept())
        p.click("#exchangeAccept")
        p.wait_for_selector("#exchangeHint:has-text('已采纳')")
    else:
        if scenario == "crop":
            p.evaluate("()=>mutate('edit',{indices:[0],value:{aspect:'1:1'}})")
        elif scenario == "clear":
            p.evaluate("()=>mutate('label',{indices:[0],value:null})")
            p.evaluate("()=>mutate('label',{indices:[0],value:'★★★'})")
        else:
            p.evaluate("()=>mutate('label',{indices:[0],value:'⚑'})")
        p.click("#exchangeOpen")
    before = p.evaluate(
        "()=>[job.revision,job.rows[0].label,job.rows[0].recipe,job.rows[0].manual]"
    )
    p.set_input_files("#exchangeFile", receipt)
    p.wait_for_selector("#exchangeRows .feedbackPanel[data-conflict]")
    if scenario == "peer":
        assert "留用旗" in p.inner_text("#exchangeRows .reviewOther")
        p.fill("#feedbackQuery", "第1处冲突")
        p.press("#feedbackQuery", "Enter")
        assert "留用旗" in p.inner_text("#feedbackDiff")
    if scenario == "clear":
        assert "双方均已清除" in p.inner_text("#exchangeRows")
    p.set_viewport_size({"width": 320, "height": 820})
    p.check("#exchangeRows input")
    p.select_option("#exchangeRows select:not([data-field])", "record")
    for key in changes:
        assert p.is_disabled("#exchangeAccept")
        p.select_option(f"#exchangeRows select[data-field={key}]", "incoming")
    assert p.is_enabled("#exchangeAccept")
    assert p.evaluate("""()=>[exchangeSheet,...exchangeRows.querySelectorAll('.reviewFieldValues,select')]
        .every(el=>el.scrollWidth<=el.clientWidth+1)""")
    assert p.locator(".reviewFieldValues[data-picked=incoming]").count() == len(changes)
    p.uncheck("#exchangeRows input")
    assert not p.locator(".reviewFieldValues[data-picked]").count()
    assert p.is_disabled("#exchangeAccept")
    p.check("#exchangeRows input")
    p.select_option("#exchangeRows select:not([data-field])", "record")
    for key in changes:
        p.select_option(f"#exchangeRows select[data-field={key}]", "incoming")
    note = p.inner_text("#exchangeCount")
    assert "另改 1 个字段" in note
    if scenario == "clear":
        assert "清空或复原 1 项" in note
    if scenario in ("flag", "clear"):
        assert "1 项与本机一致" in note
    p.once("dialog", lambda d: d.dismiss())
    p.click("#exchangeAccept")
    assert p.evaluate("job.revision") == before[0] and p.is_enabled("#exchangeAccept")
    p.once("dialog", lambda d: d.accept())
    p.click("#exchangeAccept")
    p.wait_for_selector("#exchangeHint:has-text('已采纳')")
    assert p.evaluate("job.rows[0].manual") == before[3]
    if scenario == "crop":
        assert p.evaluate("job.rows[0].recipe.aspect") == "4:5"
    elif scenario == "clear":
        assert not p.evaluate("job.rows[0].label")
    else:
        assert "拒绝" in p.evaluate("job.rows[0].label")
    p.click("#exchangeSheet [data-close]")
    p.keyboard.press("Control+z")
    p.wait_for_function("n=>job.revision===n", arg=before[0] + 2)
    assert p.evaluate("()=>[job.rows[0].label,job.rows[0].recipe,job.rows[0].manual]") == before[1:]
    p.click("#compactCommands" if p.is_visible("#compactCommands") else "#cmd")
    p.fill("#command", "离线交接")
    p.press("#command", "Enter")
    p.set_input_files("#exchangeFile", receipt)
    p.wait_for_selector("#exchangeRows .feedbackPanel[data-conflict]")
    assert not p.is_checked("#exchangeRows input") and p.is_disabled("#exchangeAccept")
    assert "核对后再交片" in p.inner_text("#exchangeRows")


@pytest.mark.parametrize("end", ["clear", "revoke", "close"])
def test_people_discard_tone_pixels_detached_crops_and_original_requests(local_page, end):
    p, folder = local_page
    _open_sequence(p, folder)
    p.click("#frame0")
    p.click("#peopleOpen")
    p.click("#peopleStart")
    p.wait_for_function("() => document.querySelector('#peoplePhoto img')?.naturalWidth")
    p.locator("#peoplePhoto").press("Enter")
    p.click("#peopleTone summary")
    p.select_option("#peopleLight", label="日光")
    p.evaluate("""()=>{
        window.beforePicture=peoplePhoto.querySelector('img');
        window.probes=[];
        const read=CanvasRenderingContext2D.prototype.getImageData;
        window.restoreRead=()=>{CanvasRenderingContext2D.prototype.getImageData=read};
        CanvasRenderingContext2D.prototype.getImageData=function(...args) {
            const result=read.call(this,...args);
            if(!this.canvas.isConnected) probes.push([this.canvas,result.data]);
            return result;
        }
    }""")
    p.click("#peopleMeasure")
    p.evaluate("restoreRead()")
    p.wait_for_function("""()=> {
        const c=peopleStrip.querySelector('canvas');
        if(!c || !c.getContext('2d').getImageData(0,0,c.width,c.height).data.some(Boolean))return false;
        window.beforeTile=c;
        return true;
    }""")
    if end == "close":
        p.click("#peopleSheet [data-close]")
    else:
        p.once("dialog", lambda d: d.accept())
        p.click("#peopleRevoke" if end == "revoke" else "#peopleClear")
    p.wait_for_function("()=>!beforeTile.isConnected")
    assert p.evaluate(
        "probes.length>0 && probes.every(([c,b])=>!b.some(Boolean)&&!c.width&&!c.height)"
    )
    assert p.evaluate("!beforeTile.width && !beforeTile.height")
    assert p.evaluate(
        "!beforePicture.onload && !beforePicture.onerror && !beforePicture.hasAttribute('src')"
    )
    assert p.evaluate("!peopleStrip.querySelector('canvas') && job.revision===0")
    if end == "revoke":
        assert p.is_hidden("#peopleRevoke") and "只手动圈选" in p.inner_text("#peopleMode")
        assert p.evaluate("peoplePhoto.querySelector('img')!==beforePicture")


def test_people_tone_sampling_failure_releases_scratch_and_preserves_last_measurement(local_page):
    p, folder = local_page
    _open_sequence(p, folder)
    p.click("#peopleOpen")
    p.click("#peopleManual")
    p.wait_for_function("() => document.querySelector('#peoplePhoto img')?.naturalWidth")
    p.locator("#peoplePhoto").press("Enter")
    p.click("#peopleTone summary")
    p.select_option("#peopleLight", label="日光")
    p.click("#peopleMeasure")
    before = p.inner_text("#peopleToneResult")
    assert before
    p.evaluate("""()=>{
        const read=CanvasRenderingContext2D.prototype.getImageData;
        CanvasRenderingContext2D.prototype.getImageData=function(...args) {
            if(this.canvas.isConnected)return read.call(this,...args);
            CanvasRenderingContext2D.prototype.getImageData=read;
            window.failedSample=this.canvas;
            throw new Error('unavailable');
        };
    }""")
    p.click("#peopleMeasure")
    assert "原有取样未变" in p.inner_text("#peopleStatus")
    assert p.evaluate("failedSample.width===0 && failedSample.height===0")
    assert p.inner_text("#peopleToneResult") == before
    p.click("#peopleMeasure")
    assert "原有取样未变" not in p.inner_text("#peopleStatus")
    assert p.inner_text("#peopleToneResult") == before and p.evaluate("job.revision===0")


def test_blind_trial_legacy_unknowns_negative_examples_and_undo(local_page):
    p, folder = local_page
    _open_sequence(p, folder)
    p.click("#cmd")
    p.fill("#command", "摄影任务盲测")
    p.press("#command", "Enter")
    p.select_option("#pairedScene", "portrait")
    p.select_option("#pairedOrder", "AB")
    for arm, seconds in [("A", 25), ("B", 19)]:
        p.fill(f"#pair{arm}-seconds", str(seconds))
        p.fill(f"#pair{arm}-misses", "0")
        p.fill(f"#pair{arm}-fatigue", "4")
    p.fill("#pairA-falseRejects", "0")
    p.click("#pairedAdd")
    p.wait_for_selector("#pairedStatus:has-text('两次任务')")
    assert p.is_disabled("#pairedExport") and p.input_value("#pairA-falseRejects") == "0"
    p.fill("#pairB-falseRejects", "-2")
    p.click("#pairedAdd")
    assert p.evaluate("document.activeElement.id==='pairB-falseRejects'")
    p.fill("#pairB-falseRejects", "2")
    p.click("#pairedAdd")
    p.wait_for_selector("#pairedResult:has-text('记录误剔 1 / 1')")
    old = [
        {
            "pair": n,
            "scene": "portrait",
            "order": "AB" if n % 2 else "BA",
            "A": {"seconds": 40, "misses": 0, "fatigue": 4},
            "B": {"seconds": 30, "misses": 1, "fatigue": 5},
        }
        for n in range(2, 15)
    ]
    p.set_input_files(
        "#pairedFile",
        {"name": "old.json", "mimeType": "application/json", "buffer": json.dumps(old).encode()},
    )
    p.wait_for_selector("#pairedResult:has-text('记录误剔 1 / 14')")
    assert "不补零" in p.inner_text("#pairedResult") and "P25" in p.inner_text("#pairedResult")
    assert "误剔（张） · 1 组" in p.inner_text("#pairedResult")
    counts = p.locator("#pairedResult .pairDirections")
    assert counts.nth(0).locator("b").all_text_contents() == ["0", "0", "14"]
    assert counts.nth(3).locator("b").all_text_contents() == ["1", "0", "0"]
    assert p.inner_text("#pairedFile + span") == "选择匿名记录 · JSON"
    p.set_input_files(
        "#pairedFile", {"name": "private.json", "mimeType": "application/json", "buffer": b"["}
    )
    p.wait_for_selector("#pairedStatus:has-text('最多 512')")
    assert "private.json" not in p.inner_text("#pairedDesk") and not p.input_value("#pairedFile")
    p.set_viewport_size({"width": 320, "height": 780})
    p.press(".pairTradeoffs summary", "Enter")
    p.wait_for_selector(".pairTradeoffs p:has-text('多出 2 张误剔')")
    assert p.locator(".pairTradeoffs p").count() == 12
    p.press(".pairTradeoffs button", "Enter")
    assert p.locator(".pairTradeoffs p").count() == 14
    assert p.evaluate("document.activeElement.textContent.startsWith('第 13 组')")
    p.press(".pairEffort summary", "Enter")
    p.wait_for_selector(".pairEffort p:has-text('疲劳增加 1 级') >> nth=0")
    assert "更疲劳 · 13 组" in p.inner_text(".pairEffort summary")
    assert p.locator(".pairEffort p").count() == 12
    p.press(".pairEffort button", "Enter")
    assert "第 14 组" in p.inner_text(".pairEffort p:focus")
    assert "第一次操作" in p.inner_text(".pairEffort p:focus")
    p.press(".pairEffort summary", "Enter")
    p.wait_for_selector(".pairEffort p", state="detached")
    assert p.evaluate(
        """()=>[pairedDesk,pairedScores,pairedResult].every(el=>el.scrollWidth<=el.clientWidth+1)"""
    )
    with p.expect_download() as output:
        p.click("#pairedExport")
    report = json.loads(output.value.path().read_text())["scenes"]["portrait"]
    assert report["falseRejectPairs"] == 1 and len(report["tradeoffs"]) == 14
    assert report["differences"]["falseRejects"]["interval95"] is None
    with p.expect_download() as output:
        p.click("#pairedDownload")
    saved = json.loads(output.value.path().read_text())
    assert saved[0]["A"]["falseRejects"] == 0 and "falseRejects" not in saved[-1]["B"]
    p.click("#pairedUndo")
    p.wait_for_selector("#pairedResult:has-text('记录误剔 1 / 13')")
    assert p.evaluate("job.revision===0")


def test_model_wait_survives_refresh_without_key_or_provider_request(local_page, monkeypatch):
    from pixcull import studio_assistant
    from pixcull.studio_models import ModelError

    page, _ = local_page
    calls, reads = [], []

    def probe(cfg, prompt):
        calls.append(1)
        raise ModelError("维护中", code="unavailable", retry_after=90)

    def watch(request):
        if request.method == "POST" and request.post_data and '"modelBudget"' in request.post_data:
            reads.append(request.post_data_json["config"])

    monkeypatch.setattr(studio_assistant, "_query", probe)
    page.on("request", watch)
    for i, host in enumerate(("https://PROVIDER.invalid:443/v1", "https://provider.invalid/v1")):
        if i:
            page.reload()
            reads.clear()
        page.click("#modelHub")
        page.select_option("#vendor", "custom")
        page.fill("#endpoint", host)
        page.fill("#model", "test-model")
        page.fill("#secret", "synthetic-never-in-read")
        if not i:
            page.press("#checkOnly", "Enter")
            page.press("#probeSend", "Enter")
        page.wait_for_selector("#modelCooldown", timeout=7000)
        assert page.is_disabled("#testModel") and page.is_disabled("#checkOnly")
        assert page.is_enabled("#getModels") and page.is_enabled("#offline")
    assert calls == [1] and reads and all("secret" not in cfg for cfg in reads)
    page.fill("#model", "second")
    assert page.is_enabled("#checkOnly") and page.is_hidden("#modelCooldown")
    page.press("#offline", "Enter")
    assert page.is_hidden("#service")



def test_holdout_per_shoot_drilldown_and_conflict_quarantine(local_page):
    from tests.test_studio_taste import _holdout_copy

    page, folder = local_page
    _open_holdout(page, folder)
    page.set_viewport_size({"width": 390, "height": 844})
    button = page.locator("#holdoutAxes section:first-child summary")
    button.press("Enter", timeout=3000)
    folds = page.locator("#holdoutAxes section:first-child li")
    assert folds.count() == 4
    assert "合成样本" in page.inner_text("#holdoutAxes section:first-child")
    assert "名次变化" in folds.first.inner_text() and "胜率" in folds.first.inner_text()
    assert "trip_" not in page.inner_text("#holdoutAxes")
    assert page.locator("#holdoutAxes").evaluate("el => el.scrollWidth <= el.clientWidth + 1")
    snap = _holdout_copy()
    snap["sessions"][0].update(keep=[0], critical=[])
    page.set_input_files("#holdoutFile", {"name": "test.json", "mimeType": "application/json",
                                        "buffer": json.dumps(snap).encode()})
    page.click("#holdoutRun")
    page.wait_for_selector("#holdoutAxes:has-text('1 场 F1 或胜率下降')")
    button.press("Enter")
    assert "本场有指标下降" in folds.first.inner_text()
    assert "24 个独立组" in folds.first.inner_text()
    assert "保留基础排序" in page.inner_text("#holdoutAxes")
    assert page.locator("#holdoutAxes").evaluate("el => el.scrollWidth <= el.clientWidth + 1")
    snap["sessions"][0]["comparisons"] = [{"origin": "model", "winner": 0, "indices": [0,1]}]
    page.set_input_files("#holdoutFile", {"name": "test.json", "mimeType": "application/json",
                                        "buffer": json.dumps(snap).encode()})
    assert folds.count() == 0 and page.is_hidden("#holdoutReport")
    page.click("#holdoutRun")
    page.wait_for_selector("#holdoutStatus:has-text('纳入 3 场')")
    assert "比片来源或状态冲突 1" in page.inner_text("#holdoutExcluded")
    page.click("#holdoutClear")
    assert page.is_hidden("#holdoutReport")



@pytest.mark.parametrize(("first", "last", "late"), [
    ("麦克风", "先关一下，挑十二张", False),
    ("マイクの入力を", "いったん切ってください、十二枚", True),
    ("turn off the", "microphone and pick twelve", True),
    ("請先關掉，", "麥克風，選十二張", True),
    ("麦克风", "嗯，先 关 一 下，挑十二张", False),
    ("マイクの", "入力を、切ってください。十二枚", True),
    ("please mute", "my mic, pick twelve", False),
])
def test_same_turn_split_mic_stop_beats_overlapping_count(local_page, first, last, late):
    page, folder = local_page
    _open_sequence(page, folder)
    _audio_sandbox(page)
    page.click("#askPhoto")
    page.fill("#promptText", "手写草稿")
    page.evaluate("""([first,last,late])=>{
      const wire=api;
      window.heard=[];
      api=(op,args)=>{
        if(op!=='hear')return wire(op,args);
        heard.push(args.voiceTurn);
        if(!args.partial)return Promise.resolve({text:last});
        return late?new Promise(resolve=>window.finishCaption=()=>resolve({text:first})):
          Promise.resolve({text:first});
      };
    }""", [first, last, late])
    page.click("#voice")
    page.wait_for_selector("#listening:text('正在听')")
    page.evaluate("""async late=>{
      await feed(.4,32);
      const final=feed(0,8);
      if(late) {
        for(let i=0;i<32&&!voiceSession?.releaseCheck;i++)await Promise.resolve();
        finishCaption();
      }
      await final;
    }""", late)
    assert page.evaluate("!voiceSession && !inputTrack.enabled && job.revision===0")
    assert page.evaluate("heard.length===2 && heard[0]===heard[1]")
    assert page.input_value("#promptText") == "手写草稿" and page.is_disabled("#execute")
    assert "停止" in page.inner_text("#copilot")


def test_stop_mic_fragment_does_not_cross_turn_or_match_photo_terms(local_page):
    page, _ = local_page
    assert page.evaluate("""()=>{
      const s={};
      return !stopFragment(s,'マイクを',true) && !stopFragment(s,'切り抜いてください') &&
        !stopFragment(s,'麦克风',true) && !stopFragment(s,'关闭曝光提示') &&
        !stopFragment(s,'turn off the',true) && !stopFragment(s,'microscope light') &&
        !stopFragment(s,'麦克风',true) && !stopFragment({},'先关一下') &&
        !stopFragment(s,'声道确认',true) && !stopFragment(s,'先关一下') &&
        !stopFragment(s,'請先關掉',true) && !stopFragment(s,'麥克風降噪') &&
        !stopFragment(s,'请关闭',true) && !stopFragment(s,'录音提示') &&
        !stopFragment(s,'マイクの',true) && !stopFragment(s,'入力を切り替えて') &&
        !stopFragment(s,'please mute',true) && !stopFragment(s,'my mic stand') &&
        !stopFragment(s,'请关闭',true) && !stopFragment(s,'') && !stopFragment(s,'麦克风');
    }""")



def test_people_gap_reasons_wrap_skip_conflict_and_clear(local_page):
    page, folder = local_page
    _open_sequence(page, folder)
    page.click("#frame0")
    for _ in range(2):
        page.keyboard.press("Shift+ArrowRight")
    page.click("#peopleOpen")
    page.click("#peopleManual")
    page.set_viewport_size({"width": 360, "height": 780})
    assert "待核 3 张" in page.inner_text("#peopleGapCount")
    page.select_option("#peopleGap", "absent")
    assert "待核 2 张" in page.inner_text("#peopleGapCount")
    assert "未入镜" in page.inner_text("#peopleStrip")
    page.press("#peopleGapNext", "Enter")
    assert "1 / 3" in page.inner_text("#peopleFrame")
    page.select_option("#peopleGap", "blocked")
    page.press("#peopleGapNext", "Enter")
    page.select_option("#peopleGap", "missed")
    assert "待核 1 张" in page.inner_text("#peopleGapCount")
    assert page.is_disabled("#peopleGapNext")
    page.wait_for_function("document.querySelector('#peoplePhoto img')?.naturalWidth")
    page.press("#peoplePhoto", "Enter")
    assert page.is_disabled("#peopleGap") and "待核 0 张" in page.inner_text("#peopleGapCount")
    assert "已关联 1 / 3" in page.inner_text("#peopleCoverage")
    page.click("#peopleUndo")
    assert page.input_value("#peopleGap") == "missed"
    page.click("#peopleAdd")
    page.select_option("#peopleGap", "blocked")
    page.click("#peopleMerge")
    assert "有冲突" in page.inner_text("#peopleStatus")
    page.select_option("#peopleGap", "")
    page.click("#peopleMerge")
    assert page.input_value("#peopleGap") == "missed"
    assert "共有 1 人" in page.inner_text("#peopleCoverage")
    assert page.locator(".peopleGaps").evaluate("e=>e.scrollWidth<=e.clientWidth+1")
    page.once("dialog", lambda d: d.accept())
    page.click("#peopleClear")
    assert not page.inner_text("#peopleGapCount") and not page.input_value("#peopleGap")
    page.click("#peopleManual")
    assert "待核 3 张" in page.inner_text("#peopleGapCount")
    assert page.evaluate("job.revision===0 && chosen.size===3")



def test_paired_draft_survives_import_duplicate_and_undo(local_page):
    page, folder = local_page
    _open_sequence(page, folder)
    page.click("#cmd")
    page.fill("#command", "摄影任务盲测")
    page.press("#command", "Enter")
    page.select_option("#pairedScene", "macro")
    page.fill("#pairedNumber", "1")
    page.select_option("#pairedOrder", "BA")
    page.fill("#pairB-seconds", "83")
    page.select_option("#pairA", "timeout")
    prior = [{"scene": "macro", "order": "AB", "pair": 1, "A": {"failure": "timeout"},
              "B": {"seconds": 36, "misses": 1, "fatigue": 3}}]

    def upload(raw):
        page.set_input_files("#pairedFile", {"name": "pairs.json", "mimeType": "application/json",
                                            "buffer": raw.encode()})

    upload(json.dumps(prior))
    page.wait_for_selector("#pairedStatus:has-text('编号已占用')")
    assert "仅 B 完成 1 组" in page.inner_text("#pairedResult")
    assert page.input_value("#pairB-seconds") == "83" and page.input_value("#pairedOrder") == "BA"
    upload(json.dumps(prior).replace('"pair":', '"pair":2,"pair":'))
    page.wait_for_selector("#pairedStatus:has-text('重复字段')")
    assert "有效 0 / 1" in page.inner_text("#pairedResult")
    page.press("#pairedUndo", "Enter")
    page.wait_for_selector("#pairedStatus:has-text('已登记 0 组')")
    assert page.input_value("#pairA") == "timeout" and page.input_value("#pairB-seconds") == "83"
    assert page.is_disabled("#pairedDownload")



def test_style_shared_book_busy_keeps_edit_and_can_retry(local_page):
    import sqlite3
    from contextlib import closing

    page, folder = local_page
    _open_sequence(page, folder)
    page.click("#tasteHub")
    page.press("#styleEditor summary", "Enter")
    page.select_option("#styleScope", "team")
    page.fill("#styleContext", "外景")
    page.press("#styleRead", "Enter")
    page.wait_for_selector("#styleSave:enabled")
    page.press("#style-detail", "ArrowRight")
    with closing(sqlite3.connect(studio._base() / "taste-writes.sqlite3")) as guard:
        guard.execute("BEGIN IMMEDIATE")
        page.once("dialog", lambda d: d.accept())
        page.press("#styleSave", "Enter")
        page.wait_for_selector("#styleStatus:has-text('共享偏好')")
        assert page.input_value("#style-detail") == "1" and page.is_enabled("#styleSave")
        assert not (studio._base() / "taste-rules.json").exists()
    page.once("dialog", lambda d: d.accept())
    page.press("#styleSave", "Enter")
    page.wait_for_selector("#styleStatus:has-text('已保存规则')")
    assert page.input_value("#style-detail") == "1" and page.is_enabled("#styleRestore")



def test_taste_trial_excludes_previously_seen_hidden_duplicate_after_filter(local_page):
    page, folder = local_page
    _open_sequence(page, folder)
    page.click("#tasteHub")
    page.click("#tasteToggle")
    page.wait_for_selector("#tasteStart:enabled")
    page.evaluate("""()=>{
        job.groups=[
            {kind:'duplicate',indices:[0,1]},
            {kind:'burst',indices:[1,2]},
            {kind:'similar',indices:[3,4]},
            {kind:'burst',indices:[5,6]},
            {kind:'similar',indices:[7,8]},
        ];
        visible=visible.filter(i=>i!==0);
        const send=api;
        api=async(op,...args)=>{
            const r=await send(op,...args);
            return op==='tastePrior'?{...r,avoid:[[2,0]]}:r;
        };
    }""")
    page.press("#tasteStart", "Enter")
    page.wait_for_selector("#tasteCards button:enabled")
    assert page.evaluate("tasteRound.pairs.map(p=>p.indices.slice().sort())") == [[3,4],[5,6],[7,8]]
    assert page.evaluate("job.taste.events") == 0



def test_brief_bilingual_negative_and_conditional_edit_never_auto_approve(local_page):
    page, folder = local_page
    _open_sequence(page, folder)
    page.click("#openBrief")
    page.fill("#briefText", "必交 入口\nPlease don’t post badges\n控室は公開禁止\n未经许可，不能发给客户")
    page.press("#briefParse", "Enter")
    page.wait_for_selector("#briefIssue")
    assert page.locator('#briefRows [data-kind="ban"]').count() == 2
    assert page.is_hidden("#briefAssign") and page.is_disabled("#briefPlan")
    assert "第 4 行" in page.inner_text("#briefLine")
    page.press("#briefJump", "Enter")
    page.keyboard.insert_text("禁发 未获授权的肖像")
    assert page.is_disabled("#briefApply") and page.evaluate("job.revision===0")
    page.press("#briefParse", "Enter")
    page.wait_for_selector("#briefIssue")
    assert page.is_disabled("#briefPlan")
    page.fill("#briefText", "不要忘了拍新娘父母\n顔写真は非公開\nPlease keep the class photo private")
    page.press("#briefParse", "Enter")
    page.wait_for_selector("#briefIssue:has-text('提醒必拍')")
    assert page.locator('#briefRows [data-kind="issue"]').count() == 2
    assert page.locator('#briefRows [data-kind="ban"]').count() == 1
    assert "不要忘了拍新娘父母" in page.inner_text("#briefSource")
    assert page.is_hidden("#briefAssign") and page.is_disabled("#briefPlan")
    page.press("#briefJump", "Enter")
    page.keyboard.insert_text("必交 新娘父母")
    page.press("#briefParse", "Enter")
    page.wait_for_selector("#briefLine:has-text('第 3 行')")
    assert page.locator('#briefRows [data-kind="required"]').count() == 1
    assert page.is_disabled("#briefApply") and page.evaluate("job.revision===0")


def test_brief_name_fragments_are_not_full_hits_and_still_allow_manual_assignment(local_page):
    import shutil

    page, folder = local_page
    shutil.copyfile(folder / "01.jpg", folder / "Joanna_Bobcat.jpg")
    shutil.copyfile(folder / "02.jpg", folder / "Ann_Bob.jpg")
    _open_sequence(page, folder)
    page.click("#openBrief")
    page.fill("#briefText", "Ann & Bob")
    page.press("#briefParse", "Enter")
    page.wait_for_selector("#briefHint:has-text('1 条文字')")
    page.press("#briefFacets [data-filter=full]", "Enter")
    assert "Ann_Bob.jpg" in page.inner_text("#briefPhotos")
    assert "Joanna_Bobcat.jpg" not in page.inner_text("#briefPhotos")
    page.click("#briefFacets [data-filter=all]")
    page.fill("#briefQuery", "Joanna")
    page.locator("#briefPhotos [data-photo]").first.press("Enter")
    assert page.locator("#briefPhotos [data-photo][aria-pressed=true]").count() == 1
    assert page.evaluate("job.revision===0")



def test_field_forbidden_copy_cannot_return_by_filename_or_manual_gallery(local_page):
    import os
    import shutil

    p, folder = local_page
    shutil.copyfile(folder / "00.jpg", folder / "14.jpg")
    for f in folder.iterdir():
        os.utime(f, (1712000000, 1712000000))
    _open_sequence(p, folder)
    p.click("#openBrief")
    p.fill("#briefText", "00 1张\n禁发 胸牌")
    p.fill("#briefLimit", "1")
    p.press("#briefParse", "Enter")
    p.click("#briefPhotos [data-photo='1']")
    p.locator("#briefRows button").nth(1).click()
    p.click("#briefPhotos [data-photo='0']")
    p.press("#briefPlan", "Enter")
    p.wait_for_selector("#briefApply:enabled")
    p.once("dialog", lambda dialog: dialog.accept())
    p.click("#briefApply")
    p.wait_for_selector("#briefSheet", state="hidden")
    revision = p.evaluate("job.revision")
    p.click("#frame14")
    p.click("#fieldOpen")
    p.press("#fieldScan", "Enter")
    p.wait_for_selector("#fieldDone:enabled")
    p.check("#fieldDone")
    p.wait_for_selector("#fieldStages:has-text('未检测')", timeout=4000)
    assert not p.locator("#fieldStages figure").count()
    assert "已排除 2 张" in p.inner_text("#fieldReviewNote")
    p.click("#fieldStages button:text('标记已核查')")
    p.wait_for_selector("#fieldReminder:has-text('待补拍')")
    assert not p.locator("#fieldStages .fieldManual").count()
    p.check("#fieldLinks")
    p.wait_for_selector("#fieldStages .fieldClue:has-text('手动关联')")
    assert p.locator("#fieldStages figure").count() == 1
    assert "01.jpg" in p.inner_text("#fieldStages")
    assert p.evaluate("job.revision") == revision


def test_listing_cooldown_survives_budget_draft_without_model_or_credential(local_page, monkeypatch):
    from pixcull import studio_assistant
    from pixcull.studio_models import ModelError

    p, _ = local_page
    calls, checks = [], []

    def listing(config):
        calls.append(1)
        raise ModelError("列表受限", code="rate_limited", retry_after=90)

    def inspect(request):
        if request.method == "POST" and request.post_data and '"modelBudget"' in request.post_data:
            checks.append(request.post_data_json["config"])

    monkeypatch.setattr(studio_assistant, "models", listing)
    p.on("request", inspect)
    p.click("#modelHub")
    p.select_option("#vendor", "custom")
    p.fill("#endpoint", "https://PROVIDER.invalid:443/v1")
    p.fill("#secret", "synthetic-only")
    p.press("#getModels", "Enter")
    p.wait_for_selector("#modelCooldown")
    assert p.is_disabled("#getModels") and p.is_enabled("#checkOnly")
    for valid in (True, False):
        p.reload()
        p.click("#modelHub")
        p.select_option("#vendor", "custom")
        p.fill("#model", "")
        p.check("#budgetOn")
        p.fill("#budgetMax", "0.05")
        p.fill("#budgetCall", "0.01" if valid else "0.20")
        checks.clear()
        p.fill("#endpoint", "https://provider.invalid/v1/")
        p.wait_for_selector("#waitRemaining:has-text('获取列表')", timeout=3500)
        assert p.is_disabled("#getModels") and p.is_enabled("#offline")
        assert not p.input_value("#secret") and not p.input_value("#model")
        assert checks and all("secret" not in check for check in checks)
        if not valid:
            assert "不能超过每日上限" in p.inner_text("#budgetUsage")
        p.fill("#endpoint", "https://provider.invalid/v2")
        assert p.is_enabled("#getModels") and p.is_hidden("#modelCooldown")
    assert calls == [1]


def test_style_duplicate_shared_with_validation_keeps_manual_rules(local_page, monkeypatch):
    p, folder = local_page
    _rated_trials(monkeypatch)
    measure = studio._view

    def copy_group(*args, **kwargs):
        data = measure(*args, **kwargs)
        data["groups"].append({"kind": "duplicate", "indices": [8, 0]})
        return data

    monkeypatch.setattr(studio, "_view", copy_group)
    uid = studio.create("personal", folder)
    studio.command({"id": uid, "revision": 0, "action": "setTaste", "enabled": True, "role": "lead"})
    for rev, (left, right) in enumerate(
        [(0, 1), (2, 3), (4, 5), (6, 7), (0, 3), (8, 9), (10, 11), (12, 13)], 1
    ):
        studio.command({
            "id": uid, "revision": rev, "action": "tasteTrial", "indices": [left, right],
            "value": "preferred", "winner": right, "origin": "human",
        })
    _open_sequence(p, folder)
    before = (studio._project(uid) / "state.json").read_bytes()
    p.click("#tasteHub")
    p.click("#styleEditor summary")
    p.wait_for_selector("#stylePreview:enabled")
    p.check("#styleLearn")
    p.press("#stylePreview", "Enter")
    p.wait_for_selector("#styleStatus:has-text('8 条有效比较')")
    assert "独立样本不足" in p.inner_text("#styleStatus")
    assert "副本" in p.inner_text("#styleStatus") and p.is_hidden("#styleModel")
    assert (studio._project(uid) / "state.json").read_bytes() == before


def test_project_open_cancel_late_reply_and_retry_without_creation(local_page):
    page, folder = local_page
    page.set_viewport_size({"width": 320, "height": 660})
    page.emulate_media(reduced_motion="reduce")
    # Holding an already-read response simulates an uncancellable I/O completion.
    page.evaluate("""() => {
      const send=window.fetch.bind(window);
      window.requests=[];
      window.fetch=async(url,opts)=>{
        if(!String(url).endsWith('/studio/api')) return send(url,opts);
        const {action,id}=JSON.parse(opts.body);
        requests.push([action,id]);
        if(action!=='open') return send(url,opts);
        const n=requests.filter(([a])=>a==='open').length;
        if(n===1) {
          const response=await send(url,{...opts,signal:undefined});
          return new Promise(resolve=>{
            window.releaseFirst=()=>resolve(response);
            document.body.dataset.first='held';
          });
        }
        if(n===2) return new Response(JSON.stringify({error:'存储设备未就绪'}),{status:503});
        return send(url,opts);
      };
    }""")
    page.click("#openFolder")
    page.fill("#path", str(folder))
    page.press("#path", "Enter")
    page.wait_for_selector("body[data-first=held]")
    assert page.locator("#openingCancel:focus").count() == 1
    page.keyboard.press("Escape")
    page.wait_for_selector("#resume")
    page.press("#resume", "Enter")
    page.wait_for_selector("#openingRetry:focus")
    page.evaluate("releaseFirst()")
    page.evaluate("new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)))")
    assert page.inner_text("#openingDetail") == "存储设备未就绪"
    assert page.locator("#projectOpening").evaluate("d=>d.scrollWidth <= d.clientWidth")
    assert page.is_hidden("#work")
    page.keyboard.press("Enter")
    page.wait_for_selector("#frame0")
    ids = page.evaluate("requests.filter(([a])=>a==='open').map(([,id])=>id)")
    assert len(ids) == 3 and len(set(ids)) == 1
    assert page.evaluate("requests.filter(([a])=>a==='create').length") == 1
    assert page.is_hidden("#projectOpening")


def test_no_weight_settings_allow_review_without_changing_preferences(local_page, monkeypatch):
    page, folder = local_page
    monkeypatch.setattr(studio, "_face_assets", lambda: False)
    _open_sequence(page, folder)
    page.set_viewport_size({"width": 360, "height": 780})
    page.click("#toolbar .pick")
    assert "未测" in page.inner_text("#faceAssetNote")
    original = page.evaluate("JSON.stringify(job.settings)")
    for selector in ("#front", "#eyesOn", "#eyes", "#blurOn", "#blur", "#laugh", "#group", "#sharp"):
        assert page.is_disabled(selector)
    assert page.is_enabled("#overOn") and page.is_enabled("#underOn")
    page.click("#reset")
    assert page.is_disabled("#eyesOn")
    page.press("#count", "Escape")
    assert page.evaluate("JSON.stringify(job.settings)") == original
    monkeypatch.setattr(studio, "_face_assets", lambda: True)
    page.click("#back")
    page.click("#resume")
    page.wait_for_selector("#frame0")
    page.click("#toolbar .pick")
    assert page.is_hidden("#faceAssetNote") and page.is_enabled("#eyesOn")


def test_long_agenda_keyboard_gaps_recount_restricted_and_withdrawn(local_page):
    page, folder = local_page
    _open_sequence(page, folder)
    page.set_viewport_size({"width": 390, "height": 844})
    page.click("#openBrief")
    lines = ["主会场 2张"] + [f"备选 细节 {i}" for i in range(77)] + ["凭证仅供内部使用", "禁发 胸牌"]
    page.fill("#briefText", "\n".join(lines))
    page.press("#briefParse", "Enter")
    page.wait_for_selector("#briefIssue")
    assert "3 / 80" in page.inner_text("#briefReviewCount")
    assert "第 79 行" in page.inner_text("#briefLine")
    assert page.is_disabled("#briefPlan")
    page.press("#briefNextGap", "Enter")
    assert "第 80 行" in page.inner_text("#briefLine")
    assert page.evaluate("document.activeElement===document.querySelector('#briefRows button:last-child')")
    page.click('#briefPhotos [data-photo="1"]')
    page.press("#briefNextGap", "Enter")
    assert "第 1 行" in page.inner_text("#briefLine")
    for i in (0, 1):
        page.click(f'#briefPhotos [data-photo="{i}"]')
    first = page.locator("#briefRows button").first
    assert first.get_attribute("data-gap") == "缺 1 张"
    assert "可用 1 / 2 张" in first.inner_text() and "1 张受限" in first.inner_text()
    page.click('#briefPhotos [data-photo="2"]')
    assert "1 / 80" in page.inner_text("#briefReviewCount")
    page.press("#briefNextGap", "Enter")
    page.press("#briefJump", "Enter")
    page.keyboard.insert_text("备选 入场")
    assert page.is_hidden("#briefReview")
    page.press("#briefParse", "Enter")
    page.wait_for_selector("#briefReview")
    assert page.is_disabled("#briefNextGap") and not page.is_disabled("#briefPlan")
    page.click("summary:has-text('客户改选与取消')")
    page.fill("#clientDrop", page.evaluate("job.rows[2].name"))
    assert first.get_attribute("data-gap") == "缺 1 张"
    assert not page.is_disabled("#briefNextGap")
    assert page.eval_on_selector("#briefReview", "el=>el.scrollWidth<=el.clientWidth+1")
    assert page.is_disabled("#briefApply") and page.evaluate("job.revision===0")
    page.fill("#clientDrop", "")
    assert page.is_disabled("#briefNextGap")


def test_brush_keys_follow_display_after_flip_rotation_and_late_preview(local_page):
    p, folder = local_page
    _open_sequence(p, folder)
    p.click("#detailView")
    p.click("#brush summary")
    p.select_option("#maskTool", "dodge")
    p.click("#maskCenter")
    p.click("#turn")
    p.click("#flip")
    keys = p.locator("#maskCenter")
    keys.press("Shift+ArrowRight")
    keys.press("Shift+ArrowDown")
    p.wait_for_selector("#maskKeys:has-text('55.0% × 55.0%')")
    assert p.evaluate("recipe.masks.map(m=>[m.x,m.y])") == [[0.55, 0.55]]
    p.click("#flip")
    p.select_option("#aspect", "1:1")
    p.wait_for_selector("#editStatus:has-text('调整预览')")
    keys.press("Shift+ArrowRight")
    assert p.evaluate("recipe.masks[0].x") == pytest.approx(0.55)
    assert p.evaluate("recipe.masks[0].y") == pytest.approx(0.50)
    p.click("#before")
    keys.press("Shift+ArrowLeft")
    assert "查看原图" in p.inner_text("#maskKeys")
    assert p.evaluate("recipe.masks[0].y") == pytest.approx(0.50)
    p.click("#before")
    p.select_option("#aspect", "4:5")
    keys.press("ArrowLeft")
    p.click("#maskUndo")
    p.wait_for_selector("#editStatus:has-text('调整预览')")
    assert p.evaluate("!pendingNudge && !recipe.masks.length && job.revision===0")


def test_location_packet_focus_restore_and_hide_while_request_pending(local_page):
    from tests.test_studio_privacy import compound_metadata

    p, folder = local_page
    compound_metadata(folder / "00.jpg")
    _open_sequence(p, folder)
    p.click("#detailView")
    p.click("#exportEdit")
    p.click("#locationSheet summary")
    p.click("#locationCheck")
    reveal = p.locator("#locationRows button")
    reveal.wait_for()
    assert "XMP-CITY" not in p.inner_text("#renderOut")
    reveal.press("Enter")
    p.wait_for_selector("#locationValues:has-text('XMP-CITY-11')")
    assert p.evaluate("document.activeElement.id==='locationHide'")
    p.press("#locationHide", "Enter")
    assert reveal.evaluate("el=>document.activeElement===el")
    assert p.is_hidden("#locationDetail") and not p.inner_text("#locationValues")
    p.evaluate("""() => {
        const original = api;
        api = async (...args) => args[0] === 'locationDetail'
          ? new Promise(resolve => window.resumePrivate=()=>resolve({places:['LATE']}))
          : original(...args);
    }""")
    reveal.press("Enter")
    p.wait_for_selector("#locationValues:has-text('正在本机读取')")
    p.click("#locationSheet summary")
    p.wait_for_function("()=>locationDetail.hidden")
    p.evaluate("resumePrivate()")
    p.click("#locationSheet summary")
    assert p.is_hidden("#locationDetail") and not p.inner_text("#locationValues")


def test_same_bib_different_round_filter_and_stale_roster_reset(local_page):
    p, folder = local_page
    _race_sheet(p, folder)
    p.set_viewport_size({"width": 360, "height": 780})
    roster = "R1,预赛,甲,1,007,P1,1,已授权\nR2,重赛,甲,1,007,P2,1,已授权\nR3,重赛,甲,2,7,P3,1,已授权"
    p.fill("#eventRoster", roster)
    p.fill("#eventChoices", "R1,1,A,P,入选,已核号,冲线,P1,\nR2,2,B,P,入选,已核号,起跑,P2,")
    p.press("#eventReview", "Enter")
    p.click(".sportManifest summary")
    p.select_option(".sportManifest select", label="跨场复用号码 · 2")
    who = p.locator(".sportManifest button")
    assert who.count() == 2 and all("P3" not in t for t in who.all_inner_texts())
    assert set(p.locator(".sportManifest .bibRounds").all_inner_texts()) == {
        "007 号 · 2 场复用，请按场次核对"
    }
    assert p.evaluate("fieldSheet.scrollWidth <= fieldSheet.clientWidth+1")
    p.fill("#eventRoster", roster.replace("重赛", "加赛"))
    assert not who.count() and p.is_disabled("#eventReview")
    assert p.locator("#eventChoices").evaluate("el=>el.readOnly")
    p.once("dialog", lambda d: d.dismiss())
    p.click("#eventResetChoices")
    assert p.is_disabled("#eventReview") and "P1" in p.input_value("#eventChoices")
    p.once("dialog", lambda d: d.accept())
    p.click("#eventResetChoices")
    assert p.is_enabled("#eventReview") and not p.input_value("#eventChoices")


def test_blind_review_exposes_opposite_order_effects_without_identifiers(local_page):
    from tests.test_photographer_crossover import HEADER, example

    p, folder = local_page
    _start_crossover(p, folder)
    p.fill("#studySize", "4")
    rows = example() + [row | {"person": "P002" + row["person"][-1]} for row in example()]
    for row in rows:
        row["seconds"] = "44" if row["arm"] == row["order"][0] else "40"
    csv = [",".join(HEADER)] + [",".join(row[k] for k in HEADER) for row in rows]
    p.set_input_files("#studyFile", {
        "name": "aggregate.csv", "mimeType": "text/csv", "buffer": "\n".join(csv).encode(),
    })
    p.check("#studyScale")
    p.press("#studyRun", "Enter")
    p.wait_for_selector("#studyMetrics:has-text('两种顺序结果相反')")
    text = p.inner_text("#studyMetrics")
    assert "AB -4 秒 / BA 4 秒" in text and "P00" not in text
    p.click("#studyClear")
    assert p.is_disabled("#studySave") and not p.inner_text("#studyMetrics")


@pytest.mark.parametrize("fail", [False, True])
def test_people_garment_releases_sample_images_and_histograms_on_each_exit(local_page, fail):
    p, folder = local_page
    _garments(p, folder)
    p.evaluate("""fail=>{
      const factory=img, original=Uint16Array, draw=CanvasRenderingContext2D.prototype.drawImage;
      window.histograms=[];
      window.sampleImages=[];
      window.Uint16Array=new Proxy(original,{construct(base,args) {
        const a=new base(...args);
        if(args[0]===64)histograms.push(a);
        return a;
      }});
      img=(...args)=>{const v=factory(...args); v.dataset.probe='yes'; return v;};
      CanvasRenderingContext2D.prototype.drawImage=function(image,...args){
        if(this.canvas.width===18 && this.canvas.height===12 && image.dataset?.probe){
          sampleImages.push(image);
          if(fail) throw new Error('pixel read failed');
        }
        return draw.call(this,image,...args);
      };
    }""", fail)
    p.click("#peopleMoveFind")
    p.wait_for_function("()=>sampleImages.length>0 && peopleMoveProgress.hidden")
    assert p.evaluate("""()=>histograms.length>0 && histograms.every(row=>row.every(v=>v===0)) &&
        sampleImages.every(i=>!i.hasAttribute('src') && !i.onload && !i.onerror) &&
        colorReads.every(row=>row.every(v=>v===0))""")
    p.once("dialog", lambda d: d.accept())
    p.click("#peopleRevoke")
    assert p.is_hidden("#peopleMatches") and p.evaluate("job.revision===0")


def test_home_retires_old_resume_retries_and_restores_keyboard_on_reopen(local_page):
    p, folder = local_page
    _open_sequence(p, folder)
    p.keyboard.press("1")
    p.wait_for_function("()=>!saving && job.canUndo && !!document.querySelector('#frame0 .tag')")
    p.click("#back")
    p.wait_for_selector("#resume:visible")
    p.press("#resume", "Enter")
    p.wait_for_selector("#viewport:focus")
    p.evaluate("""()=>{
        const original = api;
        let count = 0;
        api=(op,...opts)=>{
          if (op!=='recent' || count++) return original(op,...opts);
          return new Promise((resolve,reject)=>window.failRecent=()=>reject(Error('offline')));
        };
    }""")
    p.click("#back")
    p.wait_for_selector('#recent[aria-busy=true]', state="attached")
    assert "正在读取" in p.inner_text("#projectTotal")
    assert p.is_hidden("#resume") and not p.locator("#recent button").count()
    assert p.evaluate("!$('resume').onclick")
    p.evaluate("failRecent()")
    p.wait_for_selector("#recentRetry")
    assert "未能读取" in p.inner_text("#projectTotal")
    p.press("#recentRetry", "Enter")
    p.wait_for_selector("#resume:focus")
    p.keyboard.press("Enter")
    p.wait_for_selector("#viewport:focus")
    p.keyboard.press("Control+z")
    p.wait_for_function("()=>!saving && job.revision===2 && !document.querySelector('#frame0 .tag')")


def test_home_discards_late_list_without_replacing_latest_recovery(local_page):
    p, folder = local_page
    _open_sequence(p, folder)
    p.evaluate("""()=>{
        const original=api;
        let count=0;
        api=(op,...opts)=>op==='recent' && !count++
          ? new Promise(resolve=>window.finishStale=()=>resolve([])) : original(op,...opts);
    }""")
    p.click("#back")
    p.wait_for_selector('#recent[aria-busy=true]', state="attached")
    assert "正在读取" in p.inner_text("#projectTotal")
    p.evaluate("home()")
    p.wait_for_selector("#resume")
    p.evaluate("finishStale()")
    assert p.is_visible("#resume") and p.locator("#recent button").count() == 1
    p.press("#resume", "Enter")
    p.wait_for_selector("#viewport:focus")
    assert p.evaluate("job.total===14 && job.revision===0")

@pytest.mark.parametrize("dismiss", ["later", "escape"])
def test_large_gallery_prompt_returns_to_gallery_for_first_vote(local_page, dismiss):
    p, folder = local_page
    for n in range(14, 152):
        (folder / f"{n:03}.jpg").write_bytes((folder / "00.jpg").read_bytes())
    p.click("#openFolder")
    p.fill("#path", str(folder))
    p.press("#path", "Enter")
    p.wait_for_selector("#ask[open]")
    if dismiss == "later":
        p.press("#later", "Enter")
    else:
        p.keyboard.press("Escape")
    p.wait_for_selector("#viewport:focus")
    p.keyboard.press("1")
    p.wait_for_selector("#frame0 .tag[data-status=keep]")
    p.wait_for_selector("#undo:enabled", state="attached")
    assert p.evaluate("job.revision") == 1
    p.keyboard.press("Control+z")
    p.locator("#frame0 .tag").wait_for(state="detached")
    assert p.evaluate("job.revision") == 2


def test_local_fast_mandarin_choice_is_explicit_and_does_not_replay(local_page, monkeypatch):
    p, folder = local_page
    _open_sequence(p, folder)
    _audio_sandbox(p)
    original = studio.command
    actions = []
    def capture(r):
        if r["action"] == "voiceLanguages":
            return {"whisper": True}
        if r["action"] == "hear":
            actions.append(r["speechLanguage"])
            return {"text": "精选十二张。"}
        return original(r)

    monkeypatch.setattr(studio, "command", capture)
    p.click("#askPhoto")
    p.click("#audioOptions summary")
    p.wait_for_selector("#speechLanguage:enabled")
    assert p.input_value("#speechLanguage") == "zh"
    p.select_option("#speechLanguage", "zh-fast")
    assert "核对张数" in p.inner_text("#speechNote")
    p.uncheck("#readVoice")
    p.click("#voice")
    p.wait_for_selector("#listening:text('正在听')")
    p.evaluate("async()=>{await feed(.25,5);await feed(0,8)}")
    p.wait_for_selector("#execute:enabled")
    assert actions == ["zh-fast"] and "12 张" in p.inner_text("#answer")
    assert p.evaluate("job.revision") == 0 and p.is_hidden("#settings")


def test_study_progress_reserves_anonymous_pair_and_clears(local_page):
    p, folder = local_page
    _start_crossover(p, folder)
    p.fill("#studySize", "4")
    _review_study(p, incomplete=True)
    assert "A 1 份" in p.inner_text("#studyNext")
    assert "AB 1 人" in p.inner_text("#studyNext")
    assert p.locator("#studyProgress").evaluate("e=>[e.value,e.max]") == [1,4]
    p.click("#studyClear")
    assert p.is_hidden("#studyCoverage") and not p.inner_text("#studyNext")
    assert p.is_disabled("#studySave")


def test_remote_probe_consent_keyboard_cancel_scope_and_stale_target(local_page, monkeypatch):
    from pixcull import studio_assistant as assistant

    page, _ = local_page
    sent = []

    def probe(cfg, prompt):
        sent.append((cfg["endpoint"], prompt))
        return dict(assistant.PROBES)[prompt]

    monkeypatch.setattr(assistant, "_query", probe)
    page.set_viewport_size({"width": 320, "height": 700})
    page.click("#modelHub")
    page.fill("#endpoint", "https://provider.invalid/v1")
    page.fill("#model", "local-preview-" + "x" * 100)
    page.fill("#secret", "synthetic-never-in-dialog")
    page.check("#budgetOn")
    page.fill("#budgetMax", "0.08")
    page.fill("#budgetCall", "0.01")
    page.press("#testModel", "Enter")
    page.wait_for_selector("#probeCancel:focus")
    assert "当前项目" in page.inner_text("#probeScope")
    assert "CNY 0.0400" in page.inner_text("#probeSpend")
    assert "synthetic" not in page.inner_text("#probeConsent")
    assert page.eval_on_selector("#probeConsent", "e=>e.scrollWidth<=e.clientWidth+1")
    page.keyboard.press("Escape")
    page.wait_for_selector("#testModel:focus")
    page.click("#checkOnly")
    assert "不启用" in page.inner_text("#probeScope")
    page.eval_on_selector("#endpoint", "e=>e.value='https://other.invalid/v1'")
    page.click("#probeSend")
    page.wait_for_selector("#probeState:has-text('未发送请求')")
    assert not sent
    page.click("#checkOnly")
    assert page.inner_text("#probeHost") == "https://other.invalid"
    page.click("#probeSend")
    page.wait_for_selector("#testScore:has-text('4 / 4')")
    assert sent == [("https://other.invalid/v1", text) for text, _ in assistant.PROBES]
    page.click("#testModel")
    page.wait_for_selector("#modelMode:has-text('个人模型')")
    assert len(sent) == 4


def test_field_dismissal_has_identity_and_single_undo_preserves_sibling(local_page):
    import os

    p, folder = local_page
    (folder / "12.jpg").rename(folder / "敬茶_A.jpg")
    second = folder / "敬茶_B.jpg"
    (folder / "13.jpg").rename(second)
    for photo in folder.iterdir():
        os.utime(photo, (1712000000, 1712000000))
    _open_sequence(p, folder)
    p.click("#fieldOpen")
    p.fill("#fieldNotes", "敬茶 2张")
    p.click("#fieldScan")
    p.wait_for_selector("#fieldDone:enabled")
    p.check("#fieldDone")
    p.locator("#fieldStages button:text('确认已拍')").first.click()
    p.wait_for_selector(".fieldCorrection option:text('确认')", state="attached")
    p.click("#fieldStages button:text('排除此候选')")
    p.wait_for_selector(".fieldCorrection option:text('排除')", state="attached")
    p.click("#fieldStages button:text('标记已核查')")
    p.wait_for_selector("#fieldReminder:visible")
    Image.new("RGB", (90, 70), (10, 170, 10)).save(second)
    os.utime(second, (1712000000, 1712000000))
    p.click("#fieldScan")
    p.wait_for_selector("#fieldDone:enabled")
    p.click("#fieldRefresh")
    p.wait_for_selector(".fieldHeld:has-text('排除已暂停')")
    assert p.is_disabled("#fieldShare") and p.is_hidden("#fieldReminder")
    assert "暂缓 · 排除" in p.locator(".fieldCorrection option:checked").inner_text()
    p.set_viewport_size({"width": 390, "height": 812})
    assert p.locator(".fieldCorrection").evaluate("el => el.scrollWidth <= el.clientWidth + 1")
    p.press(".fieldCorrection button", "Enter")
    p.wait_for_selector(".fieldCorrection select:focus")
    assert p.locator(".fieldCorrection option").count() == 1
    assert "确认" in p.locator(".fieldCorrection option:checked").inner_text()
    assert "敬茶_B.jpg" in p.inner_text("#fieldStages") and p.is_hidden("#fieldReminder")
    p.click("#fieldStages button:text('确认已拍')")
    p.wait_for_selector("#fieldStages:has-text('传输待确认')")
    p.check("#fieldDone")
    p.wait_for_selector("#fieldStages:not(:has-text('传输待确认'))")
    assert "已满足" in p.inner_text("#fieldStages") and p.is_enabled("#fieldShare")
    p.press(".fieldCorrection button", "Enter")
    p.wait_for_selector(".fieldCorrection select:focus")
    assert "还需 1 张" in p.inner_text("#fieldStages") and p.evaluate("job.revision===0")


@pytest.mark.parametrize("width,theme", [(320, "dark"), (390, "light")])
def test_exchange_mobile_swipe_pinch_cancel_and_zoom_lifetime(local_page, tmp_path, width, theme):
    page, folder = local_page
    _open_sequence(page, folder)
    page.keyboard.press("Shift+ArrowRight")
    page.keyboard.press("Shift+ArrowRight")
    page.click("#exchangeOpen")
    page.check("#compactPack")
    with page.expect_download() as pack:
        page.click("#exchangeCreate")
    site = tmp_path / "swipe.html"
    pack.value.save_as(site)
    with page.expect_download() as part:
        page.locator("#exchangeHistory button:has-text('保存细节')").first.click()
    detail = tmp_path / "first.json"
    part.value.save_as(detail)
    guest = page.context.browser.new_page(
        viewport={"width": width, "height": 800}, has_touch=True, is_mobile=True,
        reduced_motion="reduce", color_scheme=theme,
    )
    errors = []
    guest.on("pageerror", lambda err: errors.append(str(err)))
    guest.set_default_timeout(6000)
    cdp = guest.context.new_cdp_session(guest)
    try:
        guest.context.set_offline(True)
        guest.goto(site.as_uri())
        guest.get_by_text("逐张看", exact=True).tap()
        cards = guest.locator("article")
        assert cards.count() == 3
        a = cards.first
        note = a.get_by_role("textbox")
        note.fill("保留此意见")
        a.locator("select").select_option("keep")
        guest.get_by_text("撤销", exact=True).tap()
        assert note.input_value() == "保留此意见" and not a.locator("select").input_value()
        a.locator("select").select_option("keep")

        def touch(kind, *points):
            cdp.send("Input.dispatchTouchEvent", {
                "type": "touch" + kind,
                "touchPoints": [{"x": x, "y": y, "id": n + 1} for n, (x, y) in enumerate(points)],
            })

        def slide(direction=1, end="End"):
            stage = guest.locator("article:visible .photo")
            stage.scroll_into_view_if_needed()
            box = stage.bounding_box()
            x, y = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
            touch("Start", (x + direction * 60, y))
            touch("Move", (x - direction * 60, y))
            touch(end)

        slide(end="Cancel")
        slide(0.15)
        assert a.is_visible()
        slide()
        cards.nth(1).wait_for(state="visible")
        guest.get_by_text("撤销", exact=True).tap()
        # A touch tap can return before Chromium dispatches its compatibility click.
        a.wait_for(state="visible")
        assert a.is_visible() and not a.locator("select").input_value()
        assert "已撤销" in guest.inner_text("nav output") and note.input_value() == "保留此意见"
        a.locator("select").select_option("keep")
        for i in [1, 2, 2, 1, 0, 0, 1, 0]:
            current = int(guest.locator("article:visible").get_attribute("aria-posinset")) - 1
            slide(1 if current < i or current == i == 2 else -1)
            cards.nth(i).wait_for(state="visible")
            assert f"第 {i + 1} / 3 张" == guest.inner_text("nav output")
        a.get_by_text("标注区域", exact=True).tap()
        slide()
        assert a.is_visible()
        a.get_by_text("标注区域", exact=True).tap()
        guest.evaluate("""() => {
            window.reads=0;
            const original=File.prototype.text;
            File.prototype.text=async function(){
                window.reads++;
                if(window.reads===1) await new Promise(resolve=>window.unblock=resolve);
                return original.call(this);
            };
        }""")
        detail_input = a.locator("input[type=file]")
        detail_input.set_input_files(detail)
        assert guest.evaluate("window.reads") == 0
        a.get_by_text("放大", exact=True).tap()
        detail_input.set_input_files(detail)
        a.get_by_text("正在核对本张细节").wait_for()
        guest.get_by_text("下一张", exact=True).tap()
        guest.evaluate("()=>window.unblock()")
        guest.get_by_text("上一张", exact=True).tap()
        a.get_by_text("放大", exact=True).tap()
        assert a.get_by_text("轻量预览 · 本机").is_visible()
        detail_input.set_input_files(detail)
        a.get_by_text("细节已载入").wait_for()
        slide()
        assert a.is_visible()
        guest.get_by_text("下一张", exact=True).tap()
        assert not a.locator(".zoom").count()
        guest.get_by_text("上一张", exact=True).tap()
        assert a.get_by_text("轻量预览 · 本机").is_visible()
        assert not a.locator("input[type=file]").is_visible()
        assert note.input_value() == "保留此意见" and a.locator("select").input_value() == "keep"
        assert guest.evaluate("document.documentElement.scrollWidth<=innerWidth")
        box = a.locator(".photo").bounding_box()
        x, y = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
        touch("Start", (x - 20, y), (x + 20, y))
        for d in (32, 48, 72, 95):
            touch("Move", (x - d, y), (x + d, y))
        touch("End")
        guest.wait_for_function("()=>visualViewport.scale > 1.1")
        assert a.is_visible() and not errors
        assert note.input_value() == "保留此意见"
    finally:
        guest.close()


@pytest.mark.parametrize("role", ["client", "agency", "editor"])
def test_exchange_recipient_package_contains_only_scoped_renderings(local_page, tmp_path, role):
    import base64
    import io
    import re

    from tests.test_studio_privacy import compound_metadata

    p, folder = local_page
    compound_metadata(folder / "00.jpg")
    tags = Image.Exif()
    tags[270] = "PRIVATE-CAPTION"
    tags[42033] = "PRIVATE-CAMERA"
    tags[34853] = {1: "N", 2: (31, 10, 0), 3: "E", 4: (120, 20, 0)}
    Image.new("RGB", (1800, 1200), "blue").save(folder / "01.jpg", exif=tags)
    Image.new("RGB", (300, 200), "red").save(folder / "02.jpg", comment=b"HIDDEN-FRAME")
    before = {f.name: f.read_bytes() for f in folder.iterdir()}
    _open_sequence(p, folder)
    p.keyboard.press("Shift+ArrowRight")
    p.click("#exchangeOpen")
    p.select_option("#exchangeRole", role)
    if p.is_visible("#reviewContract"):
        p.fill("#reviewContract", "PRIVATE-ORDER")
        p.fill("#pickQuota", "1")
    with p.expect_download() as pack:
        p.click("#exchangeCreate")
    site = tmp_path / "recipient.html"
    pack.value.save_as(site)
    raw = site.read_text()
    assert str(folder) not in raw and not any(name in raw for name in before)
    assert not any(base64.b64encode(data).decode() in raw for data in before.values())
    payloads = re.findall(r'"photo":"([A-Za-z0-9+/=]+)"', raw)
    assert len(payloads) == 2
    for text in ("PRIVATE-", "HIDDEN-FRAME", "XMP-", "EXIF-CITY", "IPTC-CITY"):
        assert text not in raw
    for index, payload in enumerate(payloads):
        content = base64.b64decode(payload, validate=True)
        with Image.open(io.BytesIO(content)) as photo:
            assert not photo.getexif() and max(photo.size) <= 960
            assert not {"xmp", "photoshop", "comment"}.intersection(photo.info)
            red, green, blue = photo.convert("RGB").getpixel((4, 4))
            assert red < 30 and (green > 90 if not index else blue > 190)
            assert all(key not in content for key in (b"PRIVATE-", b"XMP-", b"IPTC-CITY"))
    guest = p.context.browser.new_page(viewport={"width": 360, "height": 760}, has_touch=True)
    remote, errors = [], []
    guest.on("request", lambda r: remote.append(r.url) if r.url.startswith(("http:", "https:")) else None)
    guest.on("pageerror", lambda e: errors.append(str(e)))
    try:
        guest.context.set_offline(True)
        guest.goto(site.as_uri())
        guest.wait_for_selector("article h2", timeout=6000)
        assert guest.locator("article").count() == 2
        assert guest.locator("article img").count() == 2
        assert guest.locator("article .detailFile").count() == 0
        assert guest.evaluate("document.documentElement.scrollWidth<=innerWidth")
        assert not remote and not errors
    finally:
        guest.close()
    assert before == {f.name: f.read_bytes() for f in folder.iterdir()}


def test_field_same_name_files_are_paged_by_copy_without_exposing_digests(local_page):
    import os
    import shutil

    p, folder = local_page
    for i in range(13):
        card = folder / f"CARD_{i:02}"
        card.mkdir()
        shutil.copyfile(folder / f"{i % 2:02}.jpg", card / "IMG_9999.JPG")
    for path in folder.rglob("*"):
        os.utime(path, (1712000000, 1712000000))
    _open_sequence(p, folder)
    p.click("#fieldOpen")
    p.click("#fieldScan")
    p.wait_for_selector("#fieldDone:enabled")
    p.set_viewport_size({"width": 360, "height": 780})
    assert p.locator("#fieldTimes .fieldTimeRow").count() == 27
    assert p.locator(".fieldNameIssues li").count() == 0
    p.press(".fieldNameIssues summary", "Enter")
    p.wait_for_selector(".fieldNameIssues li")
    assert p.locator(".fieldNameIssues li").count() == 12
    assert "1 组 · 13 份" in p.inner_text(".fieldNameIssues summary")
    assert "同内容 7 份" in p.inner_text(".fieldNameIssues")
    p.press(".fieldNameIssues button", "Enter")
    p.wait_for_selector(".fieldNameIssues li:last-child:focus")
    assert p.locator(".fieldNameIssues li").count() == 13
    assert "同内容 6 份" in p.inner_text(".fieldNameIssues li:last-child")
    assert "CARD_11/IMG_9999.JPG" in p.inner_text(".fieldNameIssues li:last-child")
    assert str(folder) not in p.inner_text(".fieldNameIssues")
    assert p.locator(".fieldNameIssues").evaluate("el=>el.scrollWidth<=el.clientWidth+1")
    p.click("#fieldScan")
    p.wait_for_selector("#fieldDone:enabled")
    assert p.locator(".fieldNameIssues li").count() == 0 and p.evaluate("job.revision===0")


def test_dispatch_clock_gap_and_repeated_local_time_need_explicit_choice(local_page):
    host, folder = local_page
    p = host.context.browser.new_page(timezone_id="America/New_York", locale="zh-CN")
    try:
        p.goto(host.url)
        _delivery_page(p, folder)
        p.fill("#dispatchName", "CLOCK")
        p.fill("#dispatchUntil", "2099-01-01T09:00")
        for deadline, reason in [
            ("2030-03-10T02:30", "不存在"),
            ("2030-11-03T01:30", "出现两次"),
        ]:
            p.fill("#dispatchExpiry", deadline)
            p.press("#dispatchCreate", "Enter")
            assert p.is_hidden("#dispatchConfirm")
            assert reason in p.inner_text("#dispatchStatus")
            assert p.locator("#dispatchExpiry:focus").count()
        p.fill("#dispatchExpiry", "2030-11-03T02:30")
        p.set_viewport_size({"width": 320, "height": 760})
        p.check("#output-client")
        assert p.locator("#output-client").bounding_box()["width"] <= 22
        assert p.locator("#dispatchChannels label").first.bounding_box()["height"] >= 44
        p.press("#dispatchCreate", "Enter")
        assert "UTC-05:00" in p.inner_text("#dispatchStatus")
        yes = p.locator("#dispatchYes").bounding_box()
        back = p.locator("#dispatchBack").bounding_box()
        assert yes["y"] == back["y"] and min(yes["width"], back["width"]) >= 72
        p.press("#dispatchBack", "Enter")
        assert p.locator("#dispatchCreate:focus").count()
        assert p.locator("#dispatchOrders option").count() == 1
    finally:
        p.close()


def test_dispatch_receipts_follow_each_channel_and_invalidate_on_expiry(local_page):
    from datetime import UTC, datetime

    p, folder = local_page
    p.clock.install(time=datetime(2098, 4, 27, tzinfo=UTC))
    _delivery_order(p, folder, ("client", "social"))
    for key in ("person", "plate", "address"):
        p.select_option("#risk-" + key, "absent")
    p.click("#dispatchProof")
    p.click("#dispatchAccept")
    _delivery_generate(p)
    assert not p.locator("#dispatchMode option[value=received]").count()
    p.select_option("#dispatchMode", "handoff")
    p.press("#dispatchRecord", "Enter")
    assert p.is_hidden("#dispatchConfirm") and p.locator("#dispatchEvidence:focus").count()
    p.fill("#dispatchEvidence", "REF-001")
    p.press("#dispatchRecord", "Enter")
    assert "客户版" in p.inner_text("#dispatchStatus")
    p.select_option("#dispatchTo", "social")
    assert p.is_hidden("#dispatchConfirm") and not p.input_value("#dispatchEvidence")
    p.fill("#dispatchEvidence", "REF-002")
    p.click("#dispatchRecord")
    p.click("#dispatchYes")
    p.wait_for_selector("#dispatchEvents:has-text('已交接')")
    for action, channel in [("received", "social"), ("rework", "social"), ("handoff", "client")]:
        p.select_option("#dispatchMode", action)
        assert p.locator("#dispatchTo option").evaluate_all("os=>os.map(o=>o.value)") == [channel]
    p.fill("#dispatchEvidence", "REF-003")
    p.click("#dispatchRecord")
    p.clock.fast_forward(5 * 86400 * 1000)
    assert p.is_hidden("#dispatchConfirm") and "已到" in p.inner_text("#dispatchStatus")
    assert not p.locator("#dispatchMode option[value=handoff]").count()
    assert p.is_visible("#dispatchAudit")
    assert "REF-003" not in p.inner_text("#dispatchEvents")


def test_dispatch_returning_to_an_inactive_revoked_order_requires_reload(local_page):
    host, folder = local_page
    context = host.context.browser.new_context()
    try:
        p = context.new_page()
        p.goto(host.url)
        _delivery_order(p, folder)
        p.select_option("#dispatchOrders", "")
        second = context.new_page()
        second.goto(host.url)
        _delivery_page(second, folder)
        second.select_option("#dispatchOrders", "LOCAL-208")
        second.select_option("#dispatchMode", "revoke")
        second.click("#dispatchRecord")
        second.click("#dispatchYes")
        second.wait_for_selector("#dispatchSummary:has-text('已收回')")
        p.select_option("#dispatchOrders", "LOCAL-208")
        assert p.is_hidden("#dispatchReview")
        assert "刷新" in p.inner_text("#dispatchSummary")
        p.click("#dispatchReload")
        p.wait_for_selector("#dispatchSummary:has-text('已收回')")
        assert p.is_hidden("#dispatchReview")
    finally:
        context.close()


def test_inbox_same_vote_conflicting_notes_stay_expanded_and_separate(local_page):
    from tests.test_studio_exchange import commit, issue

    p, folder = local_page
    uid = studio.create("personal", folder)

    def action(op, **options):
        rev = studio.command({"action": "open", "id": uid})["revision"]
        return studio.command(dict(action=op, id=uid, revision=rev, **options))

    for role, note in [("client", "保留眼镜"), ("agency", "不要保留眼镜")]:
        reply = issue(action, role, "keep")
        reply["answers"] = reply["answers"][-1:]
        reply["answers"][0]["note"] = note
        view = action("exchangePreview", feedback=reply)
        conflicts = [r["ref"] for r in view["rows"] if r["status"] == "conflict"]
        commit(action, reply, view, resolve=conflicts)

    p.reload()
    p.click("#resume")
    p.wait_for_selector("#frame0")
    p.click("#exchangeOpen")
    p.wait_for_selector("#inboxHeading:has-text('2 条未解决')")
    p.set_viewport_size({"width": 320, "height": 800})
    for box in p.locator("#inboxRows input").all():
        box.press("Space")
    p.press("#inboxActions [data-mode=group]", "Enter")
    p.wait_for_selector("#inboxRows details[open]")
    assert "不要保留眼镜" in p.inner_text("#inboxRows")
    for box in p.locator("#inboxRows input").all():
        box.press("Space")
    assert p.is_disabled("#inboxActions [data-mode=resolve]")
    assert "分别处理" in p.inner_text("#inboxStatus")
    p.press("#inboxActions [data-mode=split]", "Enter")
    p.wait_for_selector("#inboxRows details", state="detached")
    p.locator("#inboxRows input").first.press("Space")
    p.press("#inboxActions [data-mode=resolve]", "Enter")
    p.wait_for_selector("#inboxHeading:has-text('1 条未解决')")
    p.press("#inboxUndo", "Enter")
    p.wait_for_selector("#inboxHeading:has-text('2 条未解决')")
    assert p.locator("#inboxHeading:focus").count()


def test_usage_review_compares_only_same_scope_and_clears_all_fields(local_page, monkeypatch):
    p, folder = local_page
    _open_sequence(p, folder)
    calls = _open_review_meter(p, monkeypatch)
    p.set_viewport_size({"width": 320, "height": 800})
    requests = []
    p.on("request", lambda r: requests.append(r.post_data or ""))
    p.press("#usageReview summary", "Enter")
    assert "UTC" in p.inner_text("#usagePeriod")
    p.fill("#usageCount", "4")
    p.fill("#usageTokens", "40")
    p.fill("#usageCharge", "0.040001")
    p.press("#usageCheck", "Enter")
    assert p.locator("#usageUnit:focus").count()
    p.select_option("#usageUnit", "CNY")
    p.press("#usageCheck", "Enter")
    p.wait_for_selector("#usageRows:has-text('多 CNY 0.000001')")
    assert "1 项有差异" in p.inner_text("#usageNotice")
    assert not any("0.040001" in body for body in requests) and len(calls) == 4
    assert p.evaluate("()=>usageReview.scrollWidth<=usageReview.clientWidth+1")
    p.fill("#usageCharge", "4e-2")
    assert not p.inner_text("#usageRows")
    p.click("#usageCheck")
    assert p.locator("#usageCharge[aria-invalid=true]:focus").count()
    p.fill("#usageCharge", "0.04")
    p.select_option("#usageUnit", "USD")
    p.click("#usageCheck")
    p.wait_for_selector("#usageRows:has-text('币种不同')")
    p.select_option("#usageUnit", "CNY")
    p.click("#usageCheck")
    p.wait_for_selector("#usageNotice:has-text('所填汇总相符')")
    p.select_option("#routeModel", "")
    assert not p.text_content("#usageRows") and not p.text_content("#usagePeriod")
    assert all(not p.input_value("#usage" + k) for k in ("Unit", "Charge", "Count", "Tokens"))


def test_usage_review_unknown_and_delayed_counters_never_report_a_match(local_page, monkeypatch):
    p, _ = local_page
    calls = _open_review_meter(p, monkeypatch, False)
    p.click("#usageReview summary")
    p.fill("#usageCount", "4")
    p.fill("#usageTokens", "0")
    p.fill("#usageCharge", "0")
    p.select_option("#usageUnit", "CNY")
    p.click("#usageCheck")
    p.wait_for_selector("#usageNotice:has-text('2 项待核')")
    assert "未报告用量" in p.inner_text("#usageRows")
    assert "价格未知" in p.inner_text("#usageRows")
    p.evaluate("""()=>{
      const orig=window.api;
      window.api=async(...args)=>{
        const result=await orig(...args);
        if(args[0]==='modelStats') await new Promise(ok=>window.releaseCount=ok);
        return result;
      };
    }""")
    p.click("#usageCheck")
    p.wait_for_function("()=>!!window.releaseCount")
    p.fill("#usageTokens", "138")
    p.evaluate("()=>window.releaseCount()")
    assert not p.text_content("#usageRows") and not p.text_content("#usageNotice")
    p.click("#usageReset")
    assert p.locator("#usageCount:focus").count()
    assert not p.input_value("#usageTokens") and len(calls) == 4


def test_people_queue_wrap_across_groups_rebuilds_on_split_merge_undo_revoke(local_page):
    p, folder = local_page
    _open_sequence(p, folder)
    p.click("#frame0")
    p.keyboard.press("Shift+ArrowRight")
    p.click("#peopleOpen")
    p.click("#peopleStart")
    p.set_viewport_size({"width": 320, "height": 800})
    assert p.is_hidden("#peopleQueue")
    p.select_option("#peopleGap", "missed")
    p.press("#peopleAdd", "Enter")
    assert "全部 2 人 · 待核 4 处 · 含疑似漏检 1 处" in p.inner_text("#peopleQueueCount")
    p.select_option("#peopleGap", "blocked")
    assert "待核 3 处" in p.inner_text("#peopleQueueCount")
    assert p.locator(".peopleGaps").evaluate("e=>e.scrollWidth<=e.clientWidth+1")
    for who, frame in [(1, 2), (1, 1), (2, 1), (1, 2)]:
        p.press("#peopleQueueNext", "Enter")
        assert p.input_value("#peopleFocus") == str(who)
        assert str(frame) + " / 2" in p.inner_text("#peopleFrame")
        assert p.locator("#peoplePhoto:focus").count()
    assert p.input_value("#peopleGap") == "missed"
    p.wait_for_function("()=>document.querySelector('#peoplePhoto img')?.naturalWidth")
    p.press("#peoplePhoto", "Enter")
    assert "待核 2 处" in p.inner_text("#peopleQueueCount")
    p.press("#peopleSplit", "Enter")
    assert "全部 3 人 · 待核 4 处" in p.inner_text("#peopleQueueCount")
    p.select_option("#peopleTarget", "1")
    p.press("#peopleMerge", "Enter")
    assert "全部 2 人 · 待核 2 处" in p.inner_text("#peopleQueueCount")
    p.press("#peopleUndo", "Enter")
    assert "全部 3 人 · 待核 4 处" in p.inner_text("#peopleQueueCount")
    p.once("dialog", lambda d: d.accept())
    p.press("#peopleRevoke", "Enter")
    assert p.is_hidden("#peopleQueue") and not p.text_content("#peopleQueueCount")
    assert p.is_disabled("#peopleQueueNext") and p.is_disabled("#peopleUndo")
    assert p.evaluate("job.revision===0 && chosen.size===2")


def test_card_recent_file_blocks_compare_until_new_preflight(local_page):
    import os

    p, folder = local_page
    for photo in folder.iterdir():
        os.utime(photo, (1700000000, 1700000000))
    photo = folder / "01.jpg"
    os.utime(photo, (4102444800, 4102444800))
    p.click("#openFolder")
    p.fill("#path", str(folder))
    p.press("#cardRun", "Enter")
    p.wait_for_selector("#cardNote:has-text('还有 1 份待核')")
    assert p.is_hidden("#cardCompare") and p.is_hidden("#ingestDesk")
    assert p.is_disabled("#local .primary") and "至少等 1 秒" in p.inner_text("#cardReport")
    p.press("#cardReport summary:text('待核文件')", "Enter")
    p.wait_for_selector("#cardReport .cardLocalFile b:text('01.jpg')")
    assert "01.jpg" in p.inner_text("#cardReport") and "写入中" in p.inner_text("#cardReport")
    os.utime(photo, (1700000000, 1700000000))
    p.press("#cardRun", "Enter")
    p.wait_for_selector("#cardCompare")
    assert p.is_enabled("#local .primary")
    assert "暂不能对照" not in p.inner_text("#cardNote") and "写入中" not in p.inner_text("#cardReport")


def test_usage_review_refresh_missing_pending_and_expired_scope(local_page, monkeypatch):
    p, _ = local_page
    calls = _open_review_meter(p, monkeypatch)
    p.click("#usageReview summary")
    p.evaluate("""()=>{
      const wire = window.api;
      window.statsState = 'offline';
      window.api = async (...args)=>{
        if(args[0]!=='modelStats')return wire(...args);
        if(statsState==='offline')throw Error('provider must stay private');
        const result=await wire(...args);
        if(statsState==='pending')result.pool.pending=1;
        if(statsState==='expired'){
          result.pool.startedMs=result.pool.updatedMs=null;
          result.pool.requests=result.pool.reportedTokens=0;
        }
        return result;
      };
    }""")

    def check(count="4", tokens="40"):
        p.fill("#usageCount", count)
        p.fill("#usageTokens", tokens)
        p.press("#usageCheck", "Enter")
        p.wait_for_function("()=>!usageCheck.disabled")
        assert not p.text_content("#usageRows")
        assert "private" not in p.inner_text("#usageNotice")

    check()
    assert "读取失败" in p.inner_text("#usageNotice")
    for mode in ("pending", "expired"):
        p.evaluate("mode=>window.statsState=mode", mode)
        check()
        assert "用量已变化" in p.inner_text("#usageNotice") and not p.input_value("#usageTokens")
        check(*(("4", "40") if mode == "pending" else ("0", "0")))
        assert ("在处理" if mode == "pending" else "尚无请求") in p.inner_text("#usageNotice")
    assert len(calls) == 4


@pytest.mark.parametrize("failure", [False, True])
def test_usage_final_read_only_after_last_request_then_forget(local_page, monkeypatch, failure):
    from pixcull import studio_assistant as assistant
    from pixcull.studio_models import ModelError

    p, folder = local_page
    _open_sequence(p, folder)
    calls = _open_review_meter(p, monkeypatch, limit=1)
    if failure:
        def fail(cfg, prompt):
            calls.append(prompt)
            raise ModelError("模拟无响应")

        monkeypatch.setattr(assistant, "_query", fail)
    p.set_viewport_size({"width": 320, "height": 790})
    p.press("#interpret", "Enter")
    p.wait_for_selector("#routeSnapshot")
    assert p.is_hidden("#routeSession") and p.is_hidden("#routePlan") and p.is_hidden("#routeRefresh")
    assert "5 次" in p.inner_text("#routeFigures") and "本机规则" in p.inner_text("#modelMode")
    assert not p.evaluate("()=>routedHandle()") and len(calls) == 5
    count = []
    p.on("request", lambda r: count.append(r.post_data or ""))
    p.press("#usageReview summary", "Enter")
    p.fill("#usageCount", "5")
    p.fill("#usageTokens", "40" if failure else "82")
    p.press("#usageCheck", "Enter")
    assert ("未报告用量" if failure else "相符") in p.inner_text("#usageRows")
    assert p.locator("#usageCheck:focus").count()
    assert not any("modelStats" in body or "translate" in body for body in count)
    assert p.locator("#taskModel").evaluate("e=>e.scrollWidth<=e.clientWidth+1")
    p.select_option("#routeTask", "edit")
    assert p.is_hidden("#routeSnapshot") and not p.input_value("#usageCount")
    p.select_option("#routeTask", "deliver")
    p.wait_for_selector("#routeSnapshot")
    if not failure:
        p.press("#dismissSnapshot", "Enter")
        assert p.is_hidden("#taskModel") and p.locator("#promptText:focus").count()
    p.evaluate("()=>copilot.close()")
    p.wait_for_function("()=>!lastStatement && !currentPool")
    assert not p.text_content("#routeFigures") and len(calls) == 5


def test_voice_load_metrics_do_not_request_device_or_survive_retry(local_page):
    p, _ = local_page
    p.click("#askPhoto")
    p.click("#audioOptions summary")
    p.set_viewport_size({"width": 320, "height": 788})
    p.evaluate("""()=>{
      const orig=api;
      window.asked=0;
      Object.defineProperty(navigator,'mediaDevices',{value:{getUserMedia(){asked++}}});
      api=(action,req)=>action!=='voicePrepare'?orig(action,req):
        window.tried?Promise.reject(Error('private path')):
        Promise.resolve({ready:true,streaming:false,timing:{
          cold:true,totalMs:2000,importsMs:870,weightsMs:257,startupMs:220,unused:'hidden'}});
    }""")
    p.press("#prepareVoice", "Enter")
    p.press("#voiceLoadInfo summary", "Enter")
    assert "首次加载 · 2.00 秒" in p.inner_text("#voiceLoadInfo")
    assert "0.87 秒" in p.inner_text("#voiceLoadParts") and "0.26 秒" in p.inner_text("#voiceLoadParts")
    assert "hidden" not in p.inner_text("#voiceLoadInfo")
    assert p.locator("#voicePreparation").evaluate("e=>e.scrollWidth<=e.clientWidth+1")
    p.evaluate("()=>window.tried=true")
    p.press("#prepareVoice", "Enter")
    p.wait_for_selector("#prepareVoice:has-text('重试加载')")
    assert p.is_hidden("#voiceLoadInfo") and not p.text_content("#voiceLoadParts")
    assert p.evaluate("asked===0") and "private" not in p.inner_text("#prepareStatus")


def test_people_queue_limits_scope_without_counting_absences(local_page):
    p, folder = local_page
    _open_sequence(p, folder)
    p.click("#frame0")
    p.keyboard.press("Shift+ArrowRight")
    p.click("#peopleOpen")
    p.click("#peopleStart")
    p.select_option("#peopleGap", "missed")
    p.press("#peopleAdd", "Enter")
    p.set_viewport_size({"width": 320, "height": 810})
    p.select_option("#peopleQueueScope", "missed")
    assert p.input_value("#peopleFocus") == "2" and p.is_enabled("#peopleQueueNext")
    p.press("#peopleQueueNext", "Enter")
    assert p.input_value("#peopleFocus") == "1" and p.input_value("#peopleGap") == "missed"
    assert "仅剩当前" in p.inner_text("#peopleQueueCount") and p.is_disabled("#peopleQueueNext")
    p.select_option("#peopleGap", "absent")
    assert "此范围已查完" in p.inner_text("#peopleQueueCount")
    p.press("#peopleUndo", "Enter")
    assert p.input_value("#peopleQueueScope") == "missed"
    assert "疑似漏检 1 处" in p.inner_text("#peopleQueueCount")
    p.select_option("#peopleQueueScope", "unknown")
    assert "尚未核对 3 处" in p.inner_text("#peopleQueueCount")
    for _ in range(3):
        p.press("#peopleQueueNext", "Enter")
        assert p.input_value("#peopleGap") == ""
        p.select_option("#peopleGap", "blocked")
    assert p.is_disabled("#peopleQueueNext") and "此范围已查完" in p.inner_text("#peopleQueueCount")
    p.select_option("#peopleQueueScope", "all")
    assert p.is_enabled("#peopleQueueNext") and "待核 1 处" in p.inner_text("#peopleQueueCount")
    assert p.locator(".peopleGaps").evaluate("e=>e.scrollWidth<=e.clientWidth+1")
    p.once("dialog", lambda d: d.accept())
    p.press("#peopleRevoke", "Enter")
    assert p.input_value("#peopleQueueScope") == "all" and not p.text_content("#peopleQueueCount")
    assert p.evaluate("job.revision===0 && chosen.size===2")


def test_card_unresolved_aliases_paginate_without_naming_redundant_file(local_page):
    import os
    import shutil

    p, a = local_page
    for photo in a.iterdir():
        os.utime(photo, (1700000000, 1700000000))
    b = a.parent / "peer"
    b.mkdir()
    for number in range(19):
        shutil.copy2(a / "00.jpg", b / f"new{number:02d}.jpg")
    shutil.copy2(a / "01.jpg", b / "alt.png")
    p.click("#openFolder")
    p.fill("#path", str(a))
    p.click("#cardRun")
    p.click("#cardCompare summary")
    p.fill("#cardOtherPath", str(b))
    p.press("#cardOtherPath", "Enter")
    p.wait_for_selector("#cardCompareNote:has-text('副本待核 2 组')")
    p.set_viewport_size({"width": 320, "height": 800})
    rows = p.locator("#cardCompareRows")
    assert "B 另有 18 份未配对" in rows.inner_text()
    assert not rows.locator("summary:has-text('B 未配对'),summary:has-text('同片异名')").count()
    rows.locator("summary:has-text('副本待核')").press("Enter")
    risk = rows.locator("details[open]")
    risk.locator(".cardIssue").first.wait_for()
    assert "配对不唯一" in risk.inner_text() and "A 1 份 · B 19 份" in risk.inner_text()
    assert risk.locator(".sourceRecord").count() == 16
    risk.get_by_role("button", name="下一页").press("Enter")
    assert "扩展名不同" in risk.inner_text() and "new18.jpg" in risk.inner_text()
    assert "配对不唯一" in risk.inner_text() and risk.locator(".sourceRecord").count() == 6
    assert p.locator("#folder").evaluate("e=>e.scrollWidth<=e.clientWidth+1")
    p.press("#cardCompareClear", "Enter")
    assert not rows.inner_text() and p.is_enabled("#local .primary")


def test_agenda_jump_between_pending_permissions_selects_original_lines(local_page):
    p, folder = local_page
    _open_sequence(p, folder)
    p.click("#openBrief")
    p.set_viewport_size({"width": 320, "height": 810})
    lines = ["备选 入场", "", "参会者不授权公开"] + [f"备选 座席 {n}" for n in range(76)]
    lines += ["本人の同意を得てから公開", "Publish once approved"]
    p.fill("#briefText", "\n".join(lines))
    p.press("#briefParse", "Enter")
    p.wait_for_selector("#briefIssue:has-text('授权')")
    assert "第 3 行" in p.inner_text("#briefLine") and p.is_disabled("#briefPlan")
    assert "3" in p.inner_text("#briefClarify")
    for number in [80, 81, 3]:
        p.press("#briefClarify", "Enter")
        assert p.locator("#briefText:focus").count()
        assert p.eval_on_selector("#briefText", "e=>e.value.slice(e.selectionStart,e.selectionEnd)") == lines[number-1]
        assert f"第 {number} 行" in p.inner_text("#briefStatus")
        assert p.is_hidden("#briefAssign")
    assert p.locator("#briefReview").evaluate("e=>e.scrollWidth<=e.clientWidth+1")
    p.fill("#briefText", "禁发 来宾\n备选 入场")
    assert p.is_hidden("#briefClarify")
    p.press("#briefParse", "Enter")
    p.wait_for_selector("#briefRows button[data-kind=ban]")
    assert p.is_hidden("#briefClarify") and p.is_hidden("#briefIssue")
    assert p.evaluate("job.revision===0")
