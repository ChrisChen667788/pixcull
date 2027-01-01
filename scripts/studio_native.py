"""macOS native manual-render rehearsal. No device, network inference or live voice.

Compile swiftc scripts/studio_pcm.swift -o /tmp/.../studio_pcm in a private directory.
Run python -m scripts.studio_native BRIDGE with Studio's local ASR paths configured.
Only system-generated speech is accepted. Never print speech, audio or project paths.
"""

from __future__ import annotations

import argparse
import base64
import json
import math
import os
import selectors
import struct
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from scripts.studio_voice_trial import compare, run_cases

_BLOCK = 640
_SILENCE = bytes(_BLOCK)
_CUES = {
    "en": ("Samantha", "Make it six photos."),
    "ja": ("Kyoko", "六枚にして。"),
    "zh": ("Tingting", "不是十二张，是六张。"),
}


def _offline(event, args):
    if event in ("socket.connect", "socket.sendto", "socket.getaddrinfo"):
        address = args[0] if event == "socket.getaddrinfo" else args[1]
        if isinstance(address, tuple):
            address = address[0]
        if address not in (None, "", "localhost", "::1", "127.0.0.1") and not (
            isinstance(address, str) and address.startswith("/")
        ):
            raise OSError("offline trial")


def synthesize(voice, phrase):
    with tempfile.TemporaryDirectory() as base:
        path = Path(base) / "cue.aiff"
        subprocess.run(
            ["/usr/bin/say", "-v", voice, "-r", "160", "-o", path, phrase],
            check=True,
            timeout=40,
            stderr=subprocess.DEVNULL,
        )
        data = subprocess.check_output(
            [
                "ffmpeg",
                "-v",
                "error",
                "-threads",
                "1",
                "-i",
                path,
                "-ac",
                "1",
                "-ar",
                "16000",
                "-f",
                "s16le",
                "-",
            ],
            timeout=30,
            stderr=subprocess.DEVNULL,
        )
    if not 6400 <= len(data) <= 320000 or len(data) % 2:
        raise ValueError("invalid-cue")
    return data


def _frame(proc, reply, utterance):
    if len(reply) != _BLOCK or len(utterance) != _BLOCK:
        raise ValueError("invalid-frame")
    payload = reply + utterance
    proc.stdin.write(payload)
    proc.stdin.flush()
    deadline = time.monotonic() + 5
    data = bytearray()
    with selectors.DefaultSelector() as reader:
        reader.register(proc.stdout, selectors.EVENT_READ)
        while len(data) < len(payload):
            if not reader.select(max(0, deadline - time.monotonic())):
                raise TimeoutError
            chunk = os.read(proc.stdout.fileno(), len(payload) - len(data))
            if not chunk:
                raise EOFError
            data.extend(chunk)
    if data != payload:
        raise ValueError("mixed-or-lost-frame")
    return data[:_BLOCK], data[_BLOCK:]


def audible(pcm):
    return math.sqrt(sum(v * v for (v,) in struct.iter_unpack("<h", pcm)) / 320) > 135


def render(bridge, reply, cue, mark, revoke):
    """Input and reply occupy separate buses. Require real non-silent overlap."""
    offset = 0
    captured = bytearray()
    heard = stopped = tail = False
    consecutive = overlap = 0
    with subprocess.Popen(
        [bridge],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
    ) as proc:
        try:
            _frame(proc, _SILENCE, _SILENCE)
            mark("play")
            first = time.monotonic()
            mark("outputBegin")
            for i in range(0, len(cue) + _BLOCK * 16, _BLOCK):
                time.sleep(max(0, first + i / 32000 - time.monotonic()))
                chunk = cue[i : i + _BLOCK].ljust(_BLOCK, b"\0")
                if i == 0:
                    mark("inputBegin")
                if stopped:
                    out = _SILENCE
                else:
                    out = (reply + reply)[offset : offset + _BLOCK]
                    offset = (offset + _BLOCK) % len(reply)
                rendered, source = _frame(proc, out, chunk)
                captured.extend(source)
                if stopped:
                    if any(rendered):
                        raise ValueError("reply-tail")
                    if not tail:
                        mark("outputEnd")
                        tail = True
                    continue
                if audible(source):
                    consecutive += 1
                    overlap += int(audible(rendered))
                    if not heard:
                        mark("speech")
                        mark("capture")
                        heard = True
                else:
                    consecutive = 0
                if consecutive >= 4:
                    mark("cut")
                    stopped = True
                    mark("cancelSent")
                    revoke()
                    mark("cancelAck")
            mark("inputEnd")
            proc.stdin.close()
            if proc.wait(timeout=5) != 0:
                raise ValueError("native-render-error")
        finally:
            if proc.poll() is None:
                proc.kill()
    if not (heard and stopped and tail and overlap >= 2):
        raise ValueError("insufficient-overlap")
    return bytes(captured), overlap


def exercise(page, *, bridge, lang, reply, cue, stop=False, prepare=True):
    page.click("#askPhoto")
    page.click("#audioOptions summary")
    if lang != "zh":
        page.wait_for_selector("#speechLanguage:enabled")
        page.select_option("#speechLanguage", lang)
    preload = time.monotonic()
    if prepare:
        page.click("#prepareVoice")
        page.wait_for_selector("#voicePreparation:not([data-loading=true])", timeout=60000)
        if "已就绪" not in page.inner_text("#prepareStatus"):
            raise ValueError("cold-model")
    preload_ms = round((time.monotonic() - preload) * 1000) if prepare else None
    page.click("#audioOptions summary")

    stamps = {}
    start = time.monotonic_ns()

    def mark(key):
        if key in stamps:
            raise ValueError("duplicate-event")
        stamps[key] = (time.monotonic_ns() - start) // 1_000_000

    def revoke():
        if not page.evaluate("""() => {
            window.beforeCut=activeCount();
            interrupt();
            return beforeCut?.count===12 && !activeCount() && $('execute').disabled &&
                !$('execute').onclick && $('planCard').hidden && job.revision===0;
        }"""):
            raise ValueError("cancel-failed")

    page.fill("#promptText", "挑选十二张")
    page.click("#interpret")
    page.wait_for_selector("#execute:enabled")
    if not page.evaluate("activeCount()?.count===12 && job.revision===0"):
        raise ValueError("no-initial-preview")
    mark("preview12")
    mark("oldToolStart")
    captured, blocks = render(bridge, reply, bytes(3200) + cue, mark, revoke)
    decode = time.monotonic()
    result = page.evaluate(
        "opts => api('hear', {...opts, voiceTurn:voiceTurnId()})",
        {
            "speechLanguage": lang,
            "pcm": base64.b64encode(captured).decode(),
            "countCue": True,
            "measureVoice": True,
        },
    )
    decode_ms = round((time.monotonic() - decode) * 1000)
    if decode_ms >= 45000:
        raise ValueError("ui-deadline")
    if result.get("interruption"):
        raise ValueError("recognition-interrupted")
    if not result.get("text") or result.get("partial") or result.get("cancelled"):
        raise ValueError("recognizer-unavailable")
    if stop:
        # This deliberately tests the production final-utterance classifier,
        # separately from cutting audio on speech onset. No live device is open.
        if not page.evaluate(
            """raw => {
                if (!spokenStop(raw)) return false;
                stopVoice();
                return !activeCount() && $('execute').disabled && !$('execute').onclick &&
                    $('planCard').hidden && !$('settings').open && !voiceSession &&
                    !playback && job.revision === 0;
            }""",
            result["text"],
        ):
            raise ValueError("stop-unconfirmed")
        return {
            "status": "manual-render",
            "scenario": "stop-after-preview",
            "preloadMs": preload_ms,
            "decodeMs": decode_ms,
            "phases": result.get("timing"),
            "overlapBlocks20ms": blocks,
            "cutMs": stamps["cut"] - stamps["speech"],
            "outputStopMs": stamps["outputEnd"] - stamps["speech"],
            "cancelAckMs": stamps["cancelAck"] - stamps["speech"],
            "stopRecognized": True,
            "projectRevision": 0,
        }
    if page.evaluate("raw => spokenStop(raw)", result["text"]):
        raise ValueError("false-stop")
    if not page.evaluate(
        """async value => {
        voiceDraft=true;
        $('promptText').value=value;
        routeScope();
        await interpret(window.beforeCut);
        return activeCount()?.count===6 && !$('execute').disabled && job.revision===0;
    }""",
        result["text"],
    ):
        raise ValueError("correction-not-confirmed")
    mark("preview6")
    page.evaluate("""() => {
        window.trialClicks=0;
        $('execute').addEventListener('click', () => window.trialClicks++, true);
    }""")
    mark("click")
    mark("newToolStart")
    page.click("#execute")
    page.wait_for_selector("#settings:visible")
    mark("newToolEnd")
    if page.input_value("#count") != "6" or not page.evaluate(
        "trialClicks===1 && job.revision===0 && !voiceSession && !playback"
    ):
        raise ValueError("unsafe-tool")
    mark("settings6")
    page.click("#settingsFoot [data-close]")
    mark("stop")
    order = (
        "preview12",
        "play",
        "speech",
        "capture",
        "cut",
        "preview6",
        "click",
        "settings6",
        "stop",
    )
    trace = {
        "scenario": "12-to-6/v2",
        "costMicros": 0,
        "events": [[k, stamps[k]] for k in order],
        "receipts": {k: v for k, v in stamps.items() if k not in order},
    }
    phases = result.get("timing")
    result = compare({}, native=trace)["native"]
    return {
        "status": "manual-render" if result["status"] == "unverified-replay" else "failed",
        "preloadMs": preload_ms,
        "overlapBlocks20ms": blocks,
        "decodeMs": decode_ms,
        "phases": phases,
        "timing": result,
        "trace": trace,
    }


def attempt(page, **options):
    # run_cases loads Playwright for real browser sessions. A replay can use
    # an offline page adapter without installing or importing a browser driver.
    browser_error = getattr(sys.modules.get("playwright.sync_api"), "Error", ())

    try:
        return exercise(page, **options)
    except browser_error:
        return {"status": "failed", "reason": "browser-action"}
    except (ValueError, EOFError, OSError, subprocess.SubprocessError) as exc:
        reason = str(exc) if isinstance(exc, ValueError) else ""
        return {
            "status": "failed",
            "reason": reason
            if reason.isascii() and reason.replace("-", "").isalpha() and len(reason) <= 32
            else type(exc).__name__,
        }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bridge", type=Path)
    parser.add_argument("--stops", action="store_true", help="Also check explicit stop commands")
    parser.add_argument("--direct", action="store_true", help="Do not preload the voice models")
    parser.add_argument("--fast-zh", action="store_true", help="Use local Whisper for Chinese")
    parser.add_argument("--only-zh", action="store_true", help="Isolate a Mandarin cold run")
    args = parser.parse_args()
    if sys.platform != "darwin" or args.bridge.is_symlink() or not args.bridge.is_file():
        parser.error("需要本机编译的 macOS 手动渲染桥")
    sys.addaudithook(_offline)
    reply = synthesize(
        "Samantha", "Here is the preview for twelve photos. Please check the selection."
    )
    cases = {
        lang: {
            "bridge": args.bridge.resolve(),
            "lang": "zh-fast" if args.fast_zh and lang == "zh" else lang,
            "reply": reply,
            "cue": synthesize(*cue),
        }
        for lang, cue in _CUES.items() if not args.only_zh or lang == "zh"
    }
    if args.stops:
        commands = {"en": "Stop listening.", "ja": "マイクを止めて。", "zh": "停止收音。"}
        for lang, phrase in commands.items():
            if lang not in cases:
                continue
            cases[lang + "-stop"] = cases[lang] | {
                "stop": True,
                "cue": synthesize(_CUES[lang][0], phrase),
            }
    for case in cases.values():
        case["prepare"] = not args.direct
    rows = run_cases("chromium", cases, attempt)
    print(
        json.dumps(
            {
                "scope": "AVAudioEngine-offline-local-ASR",
                "physicalDevice": False,
                "nativeSpeechModel": False,
                "automatedClick": True,
                "explicitPreload": not args.direct,
                "mandarinEngine": "mlx-whisper" if args.fast_zh else "paraformer",
                "rows": rows,
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return int(any(row["status"] != "manual-render" for row in rows.values()))


if __name__ == "__main__":
    sys.exit(main())
