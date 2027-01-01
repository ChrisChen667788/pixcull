"""Keep a native speech decoder failure out of the local Studio server.

Only the recognizer runs here. No project, request object, browser session or
credential is part of the protocol. The caller holds the Studio voice lock.
"""

from __future__ import annotations

import atexit
import multiprocessing
import os
import sys
import time
from array import array
from functools import partial

_RETRY = "本机语音进程中断。这句已丢弃，请重新加载模型或改用文字。"
_FALLBACK = "本机语音进程中断。这句已丢弃，重试将使用 CPU，也可改用文字。"


class RecognitionCancelledError(Exception):
    """The owner ended this turn. Never retry or change the selected device."""


class RecognitionInterruptedError(ValueError):
    """The interrupted utterance must never be replayed."""


def _offline(event, _args):
    if event in {"socket.connect", "socket.getaddrinfo", "socket.sendto"}:
        raise RuntimeError("offline")


class _DeferSignal:
    """Delay only SciPy's optional alignment routines in the isolated ASR worker."""

    @staticmethod
    def find_spec(fullname, path, target=None):
        if fullname != "scipy.signal" or target is not None:
            return None
        from importlib.machinery import PathFinder, SourceFileLoader
        from importlib.util import LazyLoader

        spec = PathFinder.find_spec(fullname, path)
        if spec is None or not isinstance(spec.loader, SourceFileLoader):
            return None
        spec.loader = LazyLoader(spec.loader)
        return spec


def _whisper_imports():
    # mlx_whisper imports its word timestamp code even for short commands.
    # Use the real loader on first access. Never replace a dependency with a
    # stub or change import order for the server, a custom loader or a reload.
    from importlib.machinery import PathFinder

    defer = (
        multiprocessing.current_process().daemon
        and "mlx_whisper" not in sys.modules
        and "scipy.signal" not in sys.modules
        and PathFinder in sys.meta_path
    )
    if defer:
        sys.meta_path.insert(sys.meta_path.index(PathFinder), _DeferSignal)
    try:
        from mlx_whisper import transcribe
        from mlx_whisper.transcribe import ModelHolder

        return transcribe, ModelHolder
    finally:
        if defer:
            sys.meta_path.remove(_DeferSignal)


def _ms(start):
    return (time.perf_counter_ns() - start) // 1_000_000


def _whisper(samples, options, cpu, *, phases=None):
    start = time.perf_counter_ns()
    import mlx.core as mx

    if cpu:
        mx.set_default_device(mx.cpu)
    transcribe, holder = _whisper_imports()
    if phases is not None:
        phases["importsMs"] = _ms(start)
    if samples is None or phases is not None:
        start = time.perf_counter_ns()
        dtype = mx.float16 if options.get("fp16", True) else mx.float32
        holder.get_model(options["path_or_hf_repo"], dtype)
        if phases is not None:
            phases["weightsMs"] = _ms(start)
    if samples is None:
        return ""
    start = time.perf_counter_ns()
    text = transcribe(samples, **options)["text"]
    if phases is not None:
        phases["recognizeMs"] = _ms(start)
    return text


def _mandarin(samples, options, cpu):
    from pixcull.studio_assistant import _voice

    model = _voice()
    if samples is None:
        return ""
    return model.generate(
        input=samples,
        hotword=(
            "停止 停止收音 过曝 欠曝 闭眼 选片 比片 模糊 精选 精修 已精修 只看 只看过曝 "
            "只看精选 重复 提亮 半档 调暗 调亮 冷暖 水印 输出 原尺寸 JPEG 导出 选中项 "
            "核对成品 成品核对 关闭麦克风"
        ),
    )[0]["text"]


def _audio_packet(samples):
    # Unpickling an ndarray can trigger an import in a cold child before
    # recv() returns. Use a native buffer for the workbench's mono float PCM.
    if samples is None or getattr(samples, "ndim", None) != 1:
        return samples
    view = memoryview(samples)
    pcm = array("f")
    if view.format != "f" or view.itemsize != pcm.itemsize or not view.c_contiguous:
        return samples
    pcm.frombytes(view.cast("B"))
    return pcm


def _serve(pipe, cpu, *, decode=_whisper):
    sys.addaudithook(_offline)
    os.environ["HF_HUB_OFFLINE"] = "1"
    # Native libraries can print diagnostics on import. Never mix them into
    # the parent's JSON report, and never forward input or errors over IPC.
    sys.stdout = sys.stderr
    try:
        while True:
            pipe.send("ready")
            try:
                samples, options = pipe.recv()
            except EOFError:
                break
            try:
                if samples is None or isinstance(samples, array):
                    # Load the array library during an empty model preload,
                    # before the parent starts the live caption deadline.
                    import numpy as np

                    if samples is not None:
                        samples = np.frombuffer(samples, dtype=np.float32)
                if decode is _whisper and options.pop("_measure", False):
                    phases = {}
                    result = decode(samples, options, cpu, phases=phases)
                    pipe.send((result, phases) if isinstance(result, str) else None)
                else:
                    result = decode(samples, options, cpu)
                    pipe.send(result if isinstance(result, str) else None)
            except Exception:
                pipe.send(None)
            finally:
                samples = options = result = None
    finally:
        pipe.close()


class LocalRecognizer:
    def __init__(self, target=_serve, timeout=30, *, cpu_only=False, preload_timeout=None):
        self._failed = []
        self._retry_at = 0.0
        self.warm = False
        self.target = target
        self.timeout = timeout
        self.preload_timeout = timeout if preload_timeout is None else preload_timeout
        self.pipe = self.process = None
        self.cpu = cpu_only or os.environ.get("PIXCULL_MLX_DEVICE") == "cpu"

    def close(self, *, abort=False):
        self.warm = False
        atexit.unregister(self.close)
        pipe, process = self.pipe, self.process
        self.pipe = self.process = None
        if pipe is not None:
            pipe.close()
        if process is not None and process.pid:
            if not abort:
                process.join(timeout=1.5)
            if process.is_alive():
                process.terminate()
                process.join(timeout=0.5)
            if process.is_alive():
                process.kill()
                process.join(timeout=1)
            if not process.is_alive():
                process.close()

    def _abort_turn(self):
        self.close(abort=True)
        now = time.monotonic()
        self._failed = [stamp for stamp in self._failed if now - stamp < 90]
        self._failed.append(now)
        if len(self._failed) >= 3:
            self._retry_at = now + 60
            self._failed.clear()

    def _start(self):
        ctx = multiprocessing.get_context("spawn")
        self.pipe, child = ctx.Pipe()
        self.process = ctx.Process(target=self.target, args=(child, self.cpu), daemon=True)
        try:
            self.process.start()
            # Run before multiprocessing terminates daemon children at shutdown.
            atexit.unregister(self.close)
            atexit.register(self.close)
        finally:
            child.close()

    def _receive(self, cancel_event, *, preload=False):
        deadline = time.monotonic() + (self.preload_timeout if preload else self.timeout)
        while True:
            if cancel_event is not None and cancel_event.is_set():
                raise RecognitionCancelledError
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError
            if self.pipe.poll(min(0.05, remaining) if cancel_event is not None else remaining):
                return self.pipe.recv()

    def transcribe(self, samples, *, cancel_event=None, on_ready=None, timing=None, **options):
        if cancel_event is not None and cancel_event.is_set():
            raise RecognitionCancelledError
        if self.pipe is None and time.monotonic() < self._retry_at:
            raise RecognitionInterruptedError(
                "本机语音频繁中断，已暂停加载。这句已丢弃，请稍后重试或改用文字。"
            )
        started = time.perf_counter_ns() if timing is not None else None
        cold = not self.warm
        measured = timing is not None and self.target is _serve
        # A short utterance can reach the final pass before the first caption.
        # Keep PCM in the parent until the cold decoder has accepted an empty
        # preload. The longer disk budget never applies to a live audio packet.
        if not self.warm and samples is not None and (
            on_ready is not None or self.preload_timeout > self.timeout
        ):
            self.transcribe(None, cancel_event=cancel_event, timing=timing, **options)
        if cancel_event is not None and cancel_event.is_set():
            raise RecognitionCancelledError
        if on_ready is not None:
            on_ready()
        try:
            spawning = self.pipe is None
            if spawning:
                self._start()
            # Do not send a large buffer into a worker that is still starting.
            if self._receive(cancel_event) != "ready":
                raise EOFError
            if cancel_event is not None and cancel_event.is_set():
                raise RecognitionCancelledError
            startup = _ms(started) if spawning and started is not None else 0
            if measured:
                options["_measure"] = True
            self.pipe.send((_audio_packet(samples), options))
            result = self._receive(cancel_event, preload=samples is None and not self.warm)
        except RecognitionCancelledError:
            # The voice lock still binds this child to the cancelled turn.
            # Do not let an unread result become the next turn's handshake.
            self._abort_turn()
            raise
        except (EOFError, OSError, RuntimeError, AssertionError):
            self._abort_turn()
            if cancel_event is not None and cancel_event.is_set():
                raise RecognitionCancelledError from None
            first = not self.cpu
            self.cpu = True
            raise RecognitionInterruptedError(_FALLBACK if first else _RETRY) from None
        # A result and a cancellation can arrive in the same poll interval.
        # The pipe is drained here, so the worker remains safe to reuse.
        if cancel_event is not None and cancel_event.is_set():
            raise RecognitionCancelledError
        phases = {}
        if measured and isinstance(result, tuple) and len(result) == 2:
            result, phases = result
        if not isinstance(result, str):
            raise ValueError("本机模型不可用")
        if timing is not None:
            # The caller supplies a fresh dictionary for this operation.
            # A short first caption can contain an earlier empty preload.
            timing.setdefault("cold", cold)
            timing.setdefault("startupMs", startup)
            timing["totalMs"] = _ms(started)
            if isinstance(phases, dict):
                for name in ("importsMs", "weightsMs", "recognizeMs"):
                    value = phases.get(name)
                    if type(value) is int and 0 <= value <= timing["totalMs"]:
                        timing[name] = timing.get(name, 0) + value
        self.warm = True
        return {"text": result}


recognizer = LocalRecognizer()
# Only a cold, empty preload may wait longer for disk IO. Audio, caption
# deadlines, the turn lifetime and cancellation polling stay bounded as before.
chinese = LocalRecognizer(partial(_serve, decode=_mandarin), cpu_only=True, preload_timeout=50)
