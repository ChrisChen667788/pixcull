"""Local speech configuration and transcript guardrails. No microphones or downloads."""

import base64
import sys
from types import SimpleNamespace

import pytest

from pixcull import studio, studio_recognizer
from pixcull import studio_assistant as assistant
from tests import studio_worker_fakes


@pytest.fixture(autouse=True)
def _inline_chinese(monkeypatch):
    """Inject test weights locally. Worker lifecycle tests replace the worker itself."""

    def run(samples, *, on_ready=None, **opts):
        if on_ready:
            on_ready()
        return {"text": studio_recognizer._mandarin(samples, opts, True)}

    monkeypatch.setattr(studio_recognizer.chinese, "transcribe", run)


def signal(**kw):
    return {"action": "hear", "pcm": base64.b64encode(bytes(16000)).decode()} | kw


def test_recognition_languages_use_only_configured_local_files(monkeypatch, tmp_path):
    monkeypatch.setenv("PIXCULL_MLX_WHISPER_MODEL", "org/remote-model")
    monkeypatch.setattr(assistant, "_voice", lambda: pytest.fail("wrong backend"))
    calls = []

    def decode(samples, **opts):
        calls.append(opts)
        assert len(samples) == 8000
        return {"text": "12枚じゃなくて、20枚にして。"}

    monkeypatch.setitem(sys.modules, "mlx_whisper", SimpleNamespace(transcribe=decode))
    monkeypatch.setattr(studio_recognizer.recognizer, "transcribe", decode)
    assert studio.command({"action": "voiceLanguages"})["whisper"] is False
    with pytest.raises(ValueError, match="本机多语种"):
        studio.command(signal(speechLanguage="ja", model=str(tmp_path)))
    monkeypatch.setenv("PIXCULL_MLX_WHISPER_MODEL", str(tmp_path))
    (tmp_path / "config.json").write_text("{}")
    assert studio.command({"action": "voiceLanguages"})["whisper"] is False
    (tmp_path / "weights.safetensors").write_bytes(b"fixture")
    assert studio.command({"action": "voiceLanguages"}) == {"whisper": True}
    for locale, actual in [("ja", "ja"), ("mixed", "zh"), ("zh-fast", "zh"), ("en", "en")]:
        reply = studio.command(signal(speechLanguage=locale, partial=True, path="ignore"))
        assert reply["partial"] and "12枚" in reply["text"]
        assert calls[-1]["path_or_hf_repo"] == str(tmp_path.resolve())
        assert calls[-1]["language"] == actual
        if locale == "ja":
            assert all(s in calls[-1]["initial_prompt"] for s in ("目つぶりを除く", "ストップ"))
        else:
            assert "ストップ" not in calls[-1]["initial_prompt"]
        assert not calls[-1]["condition_on_previous_text"]
    assert len(calls) == 4
    for cue, lang, partial, field in [
        (True, "ja", False, False),
        ("seven", "ja", False, False),
        (True, "ja", True, False),
        (True, "en", False, False),
        (True, "ja", False, True),
    ]:
        studio.command(signal(speechLanguage=lang, countCue=cue, partial=partial, fieldCue=field))
        prompt = calls[-1]["initial_prompt"]
        assert ("じゃなくて" in prompt) is (
            cue is True and lang == "ja" and not field and not partial
        )
        assert "seven" not in prompt and not any(c.isdigit() for c in prompt)
    for cue in (True, False, "private-name"):
        studio.command(signal(speechLanguage="ja", fieldCue=cue))
        prompt = calls[-1]["initial_prompt"]
        assert ("再撮影" in prompt) is (cue is True)
        assert "private-name" not in prompt


@pytest.mark.parametrize("lang", ["auto", "zh_CN", "../model", None, [], True])
def test_invalid_language_never_loads_a_model(monkeypatch, lang):
    monkeypatch.setattr(assistant, "_voice", lambda: pytest.fail("loaded"))
    with pytest.raises(ValueError, match="识别语言"):
        studio.command(signal(speechLanguage=lang))


def test_busy_partial_is_skipped_and_final_input_is_never_truncated(monkeypatch):
    class Model:
        def generate(self, **kwargs):
            words = set(kwargs["hotword"].split())
            assert {"停止", "过曝", "精修", "冷暖", "核对成品", "成品核对", "关闭麦克风"} <= words
            return [{"text": "挑十二张" + "嗯" * 361 + "不要选"}]

    monkeypatch.setattr(assistant, "_voice", lambda: Model())
    with assistant._voice_lock:
        assert studio.command(signal(partial=True)) == {"text": "", "partial": True}
        key = "3f" * 16
        assert studio.command(signal(partial=True, voiceTurn=key)) == {
            "text": "", "partial": True, "skipped": True
        }
        assert studio.command({"action": "voiceCancel", "voiceTurn": key})["cancelled"]
    with pytest.raises(ValueError, match="过长"):
        studio.command(signal())
    for raw in ("字典第十二章", "这本书第十二章", "p 十二章"):
        assert assistant.speech_text(raw) == raw
    assert assistant.speech_text("select 二十章") == "select 二十张"
    assert assistant.speech_text("挑十二章不对改成二十章") == "挑十二张不对改成二十张"


def test_decode_failure_is_local_and_releases_audio_lock(monkeypatch):
    def broken():
        raise RuntimeError("private/path")

    monkeypatch.setattr(assistant, "_voice", broken)
    with pytest.raises(ValueError, match="本机语音") as exc:
        studio.command(signal())
    assert "private" not in str(exc.value)
    assert not assistant._voice_lock.locked()


def test_incremental_captions_are_isolated_and_final_pass_uses_whole_utterance(monkeypatch):
    from pixcull import studio_voice as voice

    calls = []

    class Stream:
        def generate(self, **opts):
            calls.append(len(opts["input"]))
            cache = opts["cache"]
            cache["n"] = cache.get("n", 0) + 1
            return [{"text": str(cache["n"])}]

    class Full:
        def generate(self, **opts):
            assert len(opts["input"]) == 30720
            return [{"text": "挑十二张"}]

    monkeypatch.setattr(voice, "online_model", lambda: Stream())
    monkeypatch.setattr(assistant, "_voice", lambda: Full())
    a, b = "a" * 32, "b" * 32

    def chunk(turn, start):
        return signal(
            voiceTurn=turn,
            partial=True,
            streamOffset=start,
            pcm=base64.b64encode(bytes(20480)).decode(),
        )

    try:
        assert studio.command(chunk(a, 0))["text"] == "1"
        assert studio.command(chunk(b, 0))["text"] == "1"
        assert studio.command(chunk(a, 10240))["text"] == "12"
        assert calls == [10240, 10240, 10240]
        with pytest.raises(ValueError, match="顺序"):
            studio.command(chunk(b, 18000))
        result = studio.command(signal(voiceTurn=a, pcm=base64.b64encode(bytes(61440)).decode()))
        assert result == {"text": "挑十二张", "partial": False}
        assert not voice.turns.active(a)
        assert studio.command(chunk(a, 0))["cancelled"]
    finally:
        for turn in (a, b):
            studio.command({"action": "voiceCancel", "voiceTurn": turn})


def test_cancellation_is_immediate_while_waiting_and_rejects_late_replies(monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    from pixcull import studio_voice as voice

    running, release, waiting = Event(), Event(), Event()
    hits = []
    a, b = "c" * 32, "d" * 32
    original = voice.turns.begin

    def begin(key):
        state = original(key)
        if key == b:
            waiting.set()
        return state

    class Full:
        def generate(self, **opts):
            hits.append(1)
            running.set()
            assert release.wait(5)
            return [{"text": "导出"}]

    monkeypatch.setattr(voice.turns, "begin", begin)
    monkeypatch.setattr(assistant, "_voice", lambda: Full())
    with ThreadPoolExecutor(2) as pool:
        first = pool.submit(studio.command, signal(voiceTurn=a))
        try:
            assert running.wait(3)
            second = pool.submit(studio.command, signal(voiceTurn=b))
            assert waiting.wait(2)
            for key in [b, a]:
                receipt = studio.command({"action": "voiceCancel", "voiceTurn": key})
                assert receipt == {"cancelled": True, "disposition": "interrupted"}
                assert not voice.turns.active(key)
            assert second.result(timeout=1)["cancelled"]
        finally:
            release.set()
        assert first.result(timeout=2)["cancelled"]
        assert hits == [1]


def test_sessions_expire_without_persisting_captions_and_reject_oversized_chunks():
    from pixcull import studio_voice as voice

    bank = voice.Turns(lifetime=0.05)
    key = "e" * 32
    state = bank.begin(key)
    state.cache["temporary"] = "not retained"
    state.caption = "private"
    assert state.cancelled.wait(2)
    assert not bank.active(key) and not state.cache and not state.caption
    assert bank.begin(key) is None
    with pytest.raises(ValueError):
        studio.command({"action": "voiceCancel", "voiceTurn": "/outside"})
    with pytest.raises(ValueError):
        studio.command(signal(voiceTurn="f" * 32, partial=True, streamOffset=True))


def test_prepare_uses_no_microphone_and_survives_missing_stream_weights(monkeypatch):
    from pixcull import studio_voice as voice

    invoked = []
    monkeypatch.setattr(assistant, "_voice", lambda: invoked.append("complete"))
    monkeypatch.setattr(voice, "online_model", lambda: None)
    status = studio.command({"action": "voicePrepare", "speechLanguage": "zh"})
    assert invoked == ["complete"] and status == {"ready": True, "streaming": False}
    with pytest.raises(ValueError):
        studio.command({"action": "voicePrepare", "speechLanguage": "other"})


@pytest.mark.parametrize("mode", ["zh", "stream", "ja"])
def test_concurrent_final_preserves_already_running_stop_caption(mode, monkeypatch, tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    from pixcull import studio_voice as voice

    arrived, release, finishing = Event(), Event(), Event()
    bank = voice.Turns(caption_timeout=4)
    monkeypatch.setattr(voice, "turns", bank)
    finish = bank.finish

    def wait_for_caption(state):
        finishing.set()
        return finish(state)

    monkeypatch.setattr(bank, "finish", wait_for_caption)
    stop = "マイクを切って" if mode == "ja" else "停止收音"

    def transcribe(data, **opts):
        if len(data) == 10240:
            arrived.set()
            assert release.wait(5)
            return {"text": stop}
        assert len(data) == 20480
        return {"text": "挑十二张"}

    model = SimpleNamespace(generate=lambda **opts: [transcribe(opts["input"])])
    monkeypatch.setattr(voice, "online_model", lambda: model)
    monkeypatch.setattr(assistant, "_voice", lambda: model)
    monkeypatch.setattr(assistant, "_local_whisper", lambda: tmp_path)
    monkeypatch.setattr(studio_recognizer.recognizer, "transcribe", transcribe)
    key = "2" * 32
    params = {"voiceTurn": key, "speechLanguage": "ja" if mode == "ja" else "zh"}
    caption = signal(**params, partial=True, pcm=base64.b64encode(bytes(20480)).decode())
    if mode == "stream":
        caption["streamOffset"] = 0
    whole = signal(**params, pcm=base64.b64encode(bytes(40960)).decode())
    with ThreadPoolExecutor(2) as pool:
        partial = pool.submit(studio.command, caption)
        try:
            assert arrived.wait(2)
            final = pool.submit(studio.command, whole)
            assert finishing.wait(2)
            assert not final.done()
        finally:
            release.set()
        assert partial.result(timeout=2)["text"] == stop
        assert final.result(timeout=2)["text"] == "挑十二张"
        assert not bank.active(key)
        assert studio.command(caption)["cancelled"]


def test_caption_deadline_cancels_both_passes_and_purges_state(monkeypatch):
    from pixcull import studio_voice as voice

    bank = voice.Turns(caption_timeout=0.01)
    monkeypatch.setattr(voice, "turns", bank)
    monkeypatch.setattr(assistant, "_voice", lambda: pytest.fail("unexpected model load"))
    key = "3" * 32
    state = bank.begin(key)
    state.caption = "temporary"
    state.cache["item"] = 1
    assert bank.start_caption(state)
    assert not bank.start_caption(state)
    result = studio.command(signal(voiceTurn=key))
    assert result == {"text": "", "cancelled": True, "captionTimeout": True}
    assert not bank.active(key) and state.cancelled.is_set()
    assert not state.caption and not state.cache
    bank.end_caption(state)
    assert bank.begin(key) is None


def test_cancel_unblocks_final_waiting_for_caption_without_delay():
    from concurrent.futures import ThreadPoolExecutor

    from pixcull import studio_voice as voice

    bank = voice.Turns(caption_timeout=5)
    key = "4" * 32
    state = bank.begin(key)
    assert bank.start_caption(state)
    with ThreadPoolExecutor(1) as pool:
        waiting = pool.submit(bank.finish, state)
        try:
            assert not waiting.done()
            bank.end(key)
            assert not waiting.result(timeout=1)
            assert not bank.active(key)
        finally:
            bank.end_caption(state)


def test_cancel_before_capture_and_saturation_never_reopen_pending_turn(monkeypatch):
    from pixcull import studio_voice as voice

    clock = [100.0]
    registry = voice.Turns()
    monkeypatch.setattr(voice, "turns", registry)
    monkeypatch.setattr(voice, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    active = registry.begin("f" * 32)
    request = {"action": "voiceCancel", "voiceTurn": "0" * 32}
    assert studio.command(request) == {"cancelled": True, "disposition": "sealed"}
    assert studio.command(request) == {"cancelled": True, "disposition": "closed"}
    for i in range(1, 513):
        registry.end(f"{i:032x}")
    assert studio.command(signal(voiceTurn=request["voiceTurn"])) == {"text": "", "cancelled": True}
    assert registry.begin("f" * 32) is active
    with pytest.raises(ValueError, match="通道忙"):
        registry.begin(f"{512:032x}")
    registry.end("f" * 32)
    assert active.cancelled.is_set()
    clock[0] += 61
    assert registry.begin("a" * 32)
    registry.end("a" * 32)


def test_lost_native_worker_discards_turn_keeps_server_next_turn_cpu(tmp_path, monkeypatch):
    from pixcull import studio_voice

    monkeypatch.setattr(studio_voice, "turns", studio_voice.Turns())
    monkeypatch.delenv("PIXCULL_MLX_DEVICE", raising=False)
    worker = studio_recognizer.LocalRecognizer(studio_worker_fakes.recognizer_stub, timeout=8)
    monkeypatch.setattr(studio_recognizer, "recognizer", worker)
    monkeypatch.setattr(assistant, "_local_whisper", lambda: tmp_path)
    phrase = signal(voiceTurn="e" * 32, speechLanguage="ja")
    try:
        interrupted = studio.command(phrase | {"partial": True})
        assert interrupted["cancelled"] and "CPU" in interrupted["interruption"]
        assert not interrupted["text"] and worker.process is None
        whole = studio.command(phrase)
        assert whole == interrupted and worker.process is None
        assert studio.command({"action": "voicePrepare", "speechLanguage": "ja"})["cpu"]
        pid = worker.process.pid
        assert studio.command(phrase | {"voiceTurn": "d" * 32})["text"] == "8000"
        with pytest.raises(ValueError, match="本机语音"):
            studio.command(signal(speechLanguage="en"))
        assert worker.process.pid == pid and worker.process.is_alive()
    finally:
        worker.close()
    assert worker.process is None and worker.pipe is None


def test_stalled_worker_is_stopped_instead_of_reusing_audio():
    worker = studio_recognizer.LocalRecognizer(studio_worker_fakes.stalled_recognizer, timeout=0.75)
    with pytest.raises(studio_recognizer.RecognitionInterruptedError, match="已丢弃"):
        worker.transcribe(None)
    assert worker.cpu and worker.process is None and worker.pipe is None


@pytest.mark.parametrize("trigger", ["cancel", "deadline"])
def test_inflight_decode_releases_next_turn_before_worker_timeout(trigger, tmp_path, monkeypatch):
    import multiprocessing
    import time
    from concurrent.futures import ThreadPoolExecutor
    from functools import partial

    from pixcull import studio_voice

    entered = multiprocessing.get_context("spawn").Event()
    worker = studio_recognizer.LocalRecognizer(
        partial(studio_worker_fakes.interruptible_stub, entered), timeout=12
    )
    worker.cpu = trigger == "deadline"
    monkeypatch.setattr(studio_recognizer, "recognizer", worker)
    monkeypatch.setattr(assistant, "_local_whisper", lambda: tmp_path)
    monkeypatch.setattr(studio_voice, "turns", studio_voice.Turns(caption_timeout=0.1))
    key = "b" * 32
    request = signal(voiceTurn=key, speechLanguage="ja")
    with ThreadPoolExecutor(max_workers=2) as pool:
        try:
            slow = pool.submit(studio.command, request | {"partial": trigger == "deadline"})
            assert entered.wait(8)
            original = worker.process.pid
            next_turn = signal(voiceTurn="9" * 32, speechLanguage="en")
            waiting = pool.submit(studio.command, next_turn)
            start = time.monotonic()
            if trigger == "cancel":
                result = studio.command({"action": "voiceCancel", "voiceTurn": key})
                assert result["disposition"] == "interrupted"
            else:
                assert studio.command(request)["captionTimeout"]
            assert slow.result(timeout=3) == studio_voice.cancelled()
            assert time.monotonic() - start < 3
            assert waiting.result(timeout=8)["text"] == "pick eight photos"
            assert worker.cpu is (trigger == "deadline")
            assert worker.process.pid != original
            current = worker.process.pid
            assert studio.command(request) == studio_voice.cancelled()
            assert worker.process.pid == current and worker.process.is_alive()
        finally:
            studio_voice.turns.end(key)
            pool.shutdown(wait=True)
            worker.close()


def _isolated_mandarin(monkeypatch, *, loading):
    import multiprocessing
    from functools import partial

    from pixcull import studio_voice

    ctx = multiprocessing.get_context("spawn")
    entered, resume = ctx.Event(), ctx.Event()
    worker = studio_recognizer.LocalRecognizer(
        partial(studio_worker_fakes.mandarin_stub, loading, entered, resume),
        timeout=12,
        cpu_only=True,
    )
    monkeypatch.setattr(studio_recognizer, "chinese", worker)
    monkeypatch.setattr(studio_voice, "online_model", lambda: None)
    monkeypatch.setattr(studio_voice, "turns", studio_voice.Turns(caption_timeout=0.08))
    return worker, entered, resume


@pytest.mark.parametrize("phase", ["prepare", "caption", "full", "cold"])
def test_chinese_abort_frees_worker_without_waiting_for_native_return(monkeypatch, phase):
    from concurrent.futures import ThreadPoolExecutor

    from pixcull import studio_voice

    worker, entered, _ = _isolated_mandarin(monkeypatch, loading=phase in ("prepare", "cold"))
    key = "6" * 32
    prepare = {"action": "voicePrepare", "voiceTurn": key}
    request = signal(voiceTurn=key, partial=phase in ("caption", "cold"))
    cancel = {"action": "voiceCancel", "voiceTurn": key}
    with ThreadPoolExecutor(2) as pool:
        try:
            pending = pool.submit(studio.command, prepare if phase == "prepare" else request)
            assert entered.wait(6)
            assert studio.command(prepare) == studio_voice.cancelled()
            if phase == "prepare":
                assert studio.command(request) == studio_voice.cancelled()
            assert studio.command(cancel)["disposition"] == "interrupted"
            assert pending.result(timeout=3) == studio_voice.cancelled()
            assert not assistant._voice_lock.locked() and not worker.warm
            assert worker.process is None and worker.pipe is None
            assert studio.command(prepare) == studio_voice.cancelled()
            assert studio.command(request) == studio_voice.cancelled()
            assert studio.command(prepare | {"voiceTurn": "8" * 32})["ready"]
            assert worker.warm
            assert studio.command(signal(voiceTurn="9" * 32))["text"] == "停止收音"
            assert studio.command(cancel)["disposition"] == "closed"
            assert worker.process.is_alive()
        finally:
            studio_voice.turns.end(key)
            worker.close()


def test_cold_caption_preserves_stop_without_relaxing_decode_timeout(monkeypatch):
    from concurrent.futures import ThreadPoolExecutor, TimeoutError

    from pixcull import studio_voice

    worker, entered, resume = _isolated_mandarin(monkeypatch, loading=True)
    key = "d" * 32
    with ThreadPoolExecutor(2) as pool:
        try:
            partial = pool.submit(studio.command, signal(voiceTurn=key, partial=True))
            assert entered.wait(6)
            final = pool.submit(
                studio.command,
                signal(voiceTurn=key, pcm=base64.b64encode(bytes(32000)).decode()),
            )
            with pytest.raises(TimeoutError):
                final.result(timeout=0.3)
            resume.set()
            assert partial.result(timeout=3)["text"] == "停止收音"
            assert final.result(timeout=3)["text"] == "挑七张"
            assert not studio_voice.turns.active(key)
            assert worker.warm and worker.process.is_alive()
        finally:
            resume.set()
            studio_voice.turns.end(key)
            worker.close()


def test_extra_preload_time_only_applies_to_cold_empty_model(monkeypatch):
    budgets = []
    messages = iter(["ready", "", "ready", "", "ready", "ok"])
    pipe = SimpleNamespace(
        poll=lambda t: budgets.append(t) or True,
        recv=lambda: next(messages),
        send=lambda _: None,
    )
    worker = studio_recognizer.LocalRecognizer(timeout=3, preload_timeout=8)
    worker.pipe = pipe
    monkeypatch.setattr(studio_recognizer.time, "monotonic", lambda: 0)
    worker.transcribe(None)
    worker.transcribe(None)
    assert worker.transcribe([0])["text"] == "ok"
    assert budgets == [3, 8, 3, 3, 3, 3]


def test_actual_spawned_voice_pipe_preserves_pcm_and_language_between_calls():
    import hashlib
    from functools import partial

    import numpy as np

    worker = studio_recognizer.LocalRecognizer(
        partial(studio_recognizer._serve, decode=studio_worker_fakes.inspect_pcm), cpu_only=True
    )
    ready = []
    try:
        for language, size in (("zh", 8000), ("ja", 192000), ("en", 3200)):
            pcm = np.linspace(-1, 1, size, dtype=np.float32)
            expected = language + "/" + hashlib.sha256(pcm.tobytes()).hexdigest()
            assert worker.transcribe(
                pcm, on_ready=lambda: ready.append(worker.process.pid), language=language
            ) == {"text": expected}
        assert worker.warm and ready == [worker.process.pid] * 3
    finally:
        worker.close()


def test_cold_direct_utterance_prepares_once_and_never_extends_audio_deadline(monkeypatch):
    sent, budgets = [], []
    answers = iter(["ready", "", "ready", "停止", "ready", "下一张"])
    worker = studio_recognizer.LocalRecognizer(timeout=3, preload_timeout=8)
    worker.pipe = SimpleNamespace(
        poll=lambda t: budgets.append(t) or True,
        recv=lambda: next(answers),
        send=sent.append,
    )
    monkeypatch.setattr(studio_recognizer.time, "monotonic", lambda: 0)
    assert worker.transcribe([1])["text"] == "停止"
    assert worker.transcribe([2])["text"] == "下一张"
    assert sent == [(None, {}), ([1], {}), ([2], {})]
    assert budgets == [3, 8, 3, 3, 3, 3]


@pytest.mark.parametrize("during", ["preload", "audio"])
def test_cancel_during_last_poll_discards_late_reply_and_never_replays(during):
    import threading

    sent = []
    cancelled = threading.Event()
    worker = studio_recognizer.LocalRecognizer(timeout=3, preload_timeout=8)
    answers = iter(["ready", "", "ready", "late", "ready", "next"])

    def receive():
        reply = next(answers)
        if reply == ("" if during == "preload" else "late"):
            cancelled.set()
        return reply

    worker.pipe = SimpleNamespace(poll=lambda _: True, recv=receive, send=sent.append)
    with pytest.raises(studio_recognizer.RecognitionCancelledError):
        worker.transcribe([1], cancel_event=cancelled)
    assert sent == [(None, {})] + ([] if during == "preload" else [([1], {})])
    if during == "audio":
        assert worker.transcribe([2])["text"] == "next"
        assert sent.count(([1], {})) == 1


def test_caption_waits_for_model_only_before_strict_stop_deadline(monkeypatch):
    from pixcull.studio_voice import Turns

    registry = Turns(lifetime=60, caption_timeout=1.5)
    key = "0" * 32
    state = registry.begin(key)
    waits = []

    def wait(predicate, timeout):
        waits.append(timeout)
        if len(waits) == 1:
            registry.decoder_ready(state)
        else:
            registry.end_caption(state)
        return predicate()

    try:
        assert registry.start_caption(state, loading=True, load_budget=50)
        monkeypatch.setattr(registry._lock, "wait_for", wait)
        assert registry.finish(state)
        assert waits == [50, 1.5]
    finally:
        registry.end(key)

def test_fast_zh_preload_and_failure_are_local_and_never_retranscribed(monkeypatch, tmp_path):
    calls = []
    monkeypatch.setattr(assistant, "_local_whisper", lambda: tmp_path)

    def local(samples, **kwargs):
        calls.append((samples is None, kwargs))
        if samples is not None:
            raise ValueError("invalid")
        return {"text": ""}

    monkeypatch.setattr(studio_recognizer.recognizer, "transcribe", local)
    monkeypatch.setattr(studio_recognizer.chinese, "transcribe", lambda *a, **kw: pytest.fail())
    result = studio.command({"action": "voicePrepare", "speechLanguage": "zh-fast"})
    assert result["ready"] and not result["streaming"]
    with pytest.raises(ValueError, match="MLX Whisper"):
        studio.command(signal(speechLanguage="zh-fast", initial_prompt="private prompt"))
    assert [s for s, _ in calls] == [True, False]
    assert calls[1][1]["language"] == "zh" and "private" not in calls[1][1]["initial_prompt"]
    with pytest.raises(ValueError, match="流式"):
        studio.command(signal(speechLanguage="zh-fast", streamOffset=0, partial=True))


def test_alignment_import_uses_real_source_only_when_accessed(tmp_path, monkeypatch):
    import importlib.util

    path = tmp_path / "signal"
    path.mkdir()
    (path / "__init__.py").write_text("loaded = 17\n")
    loader = studio_recognizer._DeferSignal
    search = [str(tmp_path)]
    assert loader.find_spec("other.signal", search) is None
    assert loader.find_spec("scipy.signal", search, object()) is None
    spec = loader.find_spec("scipy.signal", search)
    assert isinstance(spec.loader, importlib.util.LazyLoader)
    signal = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, spec.name, signal)
    namespace = vars(signal)
    spec.loader.exec_module(signal)
    assert "loaded" not in namespace
    assert signal.loaded == 17


def test_whisper_import_restores_finders_after_failed_import(monkeypatch):
    import builtins

    original = builtins.__import__
    initial = list(sys.meta_path)
    monkeypatch.delitem(sys.modules, "mlx_whisper", raising=False)
    monkeypatch.delitem(sys.modules, "scipy.signal", raising=False)
    monkeypatch.setattr(studio_recognizer.multiprocessing, "current_process",
                        lambda: SimpleNamespace(daemon=True))

    def fail(name, *args, **kwargs):
        if name == "mlx_whisper":
            assert studio_recognizer._DeferSignal in sys.meta_path
            raise ImportError("local package unavailable")
        return original(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", fail)
    with pytest.raises(ImportError):
        studio_recognizer._whisper_imports()
    assert sys.meta_path == initial


def test_phase_report_limits_metadata_and_distinguishes_preload_and_warm():
    client = studio_recognizer.LocalRecognizer()
    messages = iter([
        "ready", ("", {"weightsMs": 0, "importsMs": 0, "path": "private", "recognizeMs": True}),
        "ready", ("ok", {"recognizeMs": 0, "weightsMs": -1, "importsMs": 10**12}),
        "ready", "not measured",
    ])
    sent = []
    client.pipe = SimpleNamespace(poll=lambda _: True, recv=lambda: next(messages), send=sent.append)
    cold, warm = {}, {}
    assert client.transcribe(None, timing=cold) == {"text": ""}
    assert client.transcribe(b"a", timing=warm) == {"text": "ok"}
    assert client.transcribe(b"b") == {"text": "not measured"}
    assert cold == {"cold": True, "startupMs": 0, "totalMs": cold["totalMs"], "weightsMs": 0, "importsMs": 0}
    assert warm == {"cold": False, "startupMs": 0, "totalMs": warm["totalMs"], "recognizeMs": 0}
    assert [opts for _, opts in sent] == [{"_measure": True}, {"_measure": True}, {}]
