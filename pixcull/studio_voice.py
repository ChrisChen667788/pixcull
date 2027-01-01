"""Ephemeral short-utterance coordination for the loopback studio.

Only incremental Chinese captions use an encoder cache. A full pass on the
original utterance is always required before proposing a user action.
"""

from __future__ import annotations

import os
import re
import threading
import time
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

STREAM_MODEL = "speech_paraformer-large_asr_nat-zh-cn-16k-common-vocab8404-online"
_stream_lock = threading.Lock()


@dataclass
class Turn:
    cancelled: threading.Event = field(default_factory=threading.Event)
    cache: dict = field(default_factory=dict)
    caption: str = ""
    interruption: str = ""
    offset: int = 0
    final: bool = False
    caption_running: bool = False
    loading: bool = False
    load_budget: float = 30
    closing: bool = False
    preparing: bool = False


class Turns:
    """Expire abandoned input even when a tab disappears without sending cancel."""

    def __init__(self, lifetime=60, caption_timeout=1.5):
        self._lock = threading.Condition()
        self.caption_timeout = caption_timeout
        self._active = {}
        self._closed = {}
        self._blocked_until = 0
        self.lifetime = lifetime

    @staticmethod
    def _validate(key):
        if not isinstance(key, str) or not re.fullmatch("[0-9a-f]{32}", key):
            raise ValueError("语音轮次无效，请重新说一次。")

    def begin(self, key, *, preparing=False):
        self._validate(key)
        with self._lock:
            now = time.monotonic()
            if self._closed.get(key, 0) > now:
                return None
            if key in self._active and (preparing or self._active[key][0].preparing):
                return None
            if key not in self._active:
                if now < self._blocked_until or len(self._active) >= 16:
                    raise ValueError("语音通道忙，请改用文字。")
                state = Turn(preparing=preparing)
                alarm = threading.Timer(self.lifetime, self.end, args=(key, state))
                alarm.daemon = True
                self._active[key] = (state, alarm)
                alarm.start()
            return self._active[key][0]

    def active(self, key):
        with self._lock:
            return key in self._active

    def end(self, key, expected=None):
        self._validate(key)
        with self._lock:
            state, timer = self._active.get(key, (None, None))
            if expected is not None and state is not expected:
                return
            if state is not None:
                del self._active[key]
                timer.cancel()
                state.cache.clear()
                state.caption = ""
                state.cancelled.set()
                self._lock.notify_all()
            # A cancellation may arrive before the speech request on another socket.
            now = time.monotonic()
            self._closed = {k: t for k, t in self._closed.items() if t > now}
            if key in self._closed:
                return "closed"
            if len(self._closed) >= 512:
                # Discarding a still-live cancellation would admit a delayed
                # request as new. Keep existing turns, pause admission instead.
                self._blocked_until = now + 60
            else:
                self._closed[key] = now + 60
            return "interrupted" if state is not None else "sealed"

    def start_caption(self, state, *, loading=False, load_budget=30):
        with self._lock:
            if state.caption_running or state.closing or state.cancelled.is_set():
                return False
            state.caption_running = True
            state.loading = loading
            state.load_budget = min(self.lifetime, load_budget)
            return True

    def decoder_ready(self, state):
        with self._lock:
            state.loading = False
            self._lock.notify_all()

    def end_caption(self, state):
        with self._lock:
            state.loading = False
            state.caption_running = False
            self._lock.notify_all()

    def finish(self, state):
        # Preserve a running stop-bearing caption until its decoder has
        # returned. The condition releases the registry for unrelated turns.
        with self._lock:
            if state.closing or state.cancelled.is_set():
                return False
            state.closing = True
            # Cold startup can outlast the entire utterance after an abort.
            # The caption deadline starts only when the worker has its weights.
            if not self._lock.wait_for(
                lambda: not state.loading or state.cancelled.is_set(), timeout=state.load_budget
            ):
                raise TimeoutError
            if not self._lock.wait_for(
                lambda: not state.caption_running or state.cancelled.is_set(),
                timeout=self.caption_timeout,
            ):
                raise TimeoutError
            if state.cancelled.is_set():
                return False
            state.final = True
            state.cache.clear()
            state.caption = ""
            return True

    def extend(self, state, samples, offset):
        if not _stream_lock.acquire(blocking=False):
            return {"text": "", "partial": True, "retry": True}
        try:
            with self._lock:
                if state.final or state.cancelled.is_set():
                    return cancelled()
                if offset != state.offset or offset + len(samples) > 192000:
                    raise ValueError("字幕片段顺序已变，请重新说一次。")
                # Only the running inference owns this dictionary. Cancellation
                # cannot mutate it under native code or resurrect discarded audio.
                cache, state.cache = state.cache, {}
            model = None
            try:
                model = online_model()
                if model is None:
                    raise ValueError
                delta = model.generate(
                    input=samples,
                    cache=cache,
                    is_final=False,
                    chunk_size=[0, 10, 5],
                    encoder_chunk_look_back=4,
                    decoder_chunk_look_back=1,
                )[0]["text"]
                if not isinstance(delta, str):
                    raise ValueError
            except Exception:
                raise ValueError("本机流式字幕暂停，整句仍会复核。") from None
            finally:
                # Some FunASR releases keep a reference in the shared options.
                getattr(model, "kwargs", {}).pop("cache", None)
            with self._lock:
                if state.final or state.cancelled.is_set():
                    return cancelled()
                state.offset += len(samples)
                state.cache = cache
                state.caption = (state.caption + delta)[:360]
                return {"text": state.caption, "partial": True, "nextOffset": state.offset}
        finally:
            _stream_lock.release()


turns = Turns()


def cancelled():
    return {"text": "", "cancelled": True}


@lru_cache(maxsize=1)
def _load_online(directory):
    from funasr import AutoModel

    return AutoModel(
        model=str(directory),
        device="cpu",
        ncpu=2,
        disable_update=True,
        trust_remote_code=False,
        disable_pbar=True,
    )


def online_model():
    root = Path(os.environ.get("MODELSCOPE_CACHE", Path.home() / ".cache" / "modelscope"))
    for base in (root / "hub", root):
        directory = base / "models" / "iic" / STREAM_MODEL
        if all(
            (directory / name).is_file()
            for name in (
                "model.pt",
                "configuration.json",
                "config.yaml",
                "tokens.json",
                "seg_dict",
                "am.mvn",
            )
        ):
            return _load_online(directory)
    return None


def prepare(lang, key=None):
    """A preflight may be cancelled but can never consume a microphone turn."""
    from pixcull.studio_recognizer import RecognitionCancelledError

    state = turns.begin(key, preparing=True) if key is not None else None
    if key is not None and state is None:
        return cancelled()
    try:
        result = _prepare(lang, state.cancelled if state else None)
        return cancelled() if state and state.cancelled.is_set() else result
    except RecognitionCancelledError:
        return cancelled()
    finally:
        if state:
            turns.end(key, state)


def _prepare(lang, cancel_event):
    from pixcull import studio_assistant as assistant
    from pixcull.studio_recognizer import (
        RecognitionCancelledError,
        RecognitionInterruptedError,
        chinese,
        recognizer,
    )

    if not isinstance(lang, str) or (lang != "zh" and lang not in assistant._WHISPER_HINTS):
        raise ValueError("请选择支持的本机识别语言")
    if not assistant._voice_lock.acquire(blocking=False):
        raise ValueError("本机识别正在使用中，请稍后重试。")
    timing = {}
    try:
        if lang == "zh":
            chinese.transcribe(None, cancel_event=cancel_event, timing=timing)
        else:
            directory = assistant._local_whisper()
            if directory is None:
                raise ValueError
            recognizer.transcribe(
                None, cancel_event=cancel_event, path_or_hf_repo=str(directory), timing=timing
            )
    except (RecognitionInterruptedError, RecognitionCancelledError):
        raise
    except Exception:
        raise ValueError("无法加载本机识别模型。请检查权重，或继续输入文字。") from None
    finally:
        assistant._voice_lock.release()
    streaming = False
    if cancel_event is not None and cancel_event.is_set():
        return cancelled()
    if lang == "zh" and _stream_lock.acquire(blocking=False):
        try:
            streaming = online_model() is not None
        except Exception:
            # The optional caption engine must not disable whole-utterance mode.
            streaming = False
        finally:
            _stream_lock.release()
    result = {"ready": True, "streaming": streaming}
    if timing:
        result["timing"] = timing
    if lang != "zh" and recognizer.cpu:
        result["cpu"] = True
    return result
