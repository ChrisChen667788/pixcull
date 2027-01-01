"""Compare a fixed 12-to-6 interruption across local Studio paths and native traces.

Run from the project root with python -m scripts.studio_voice_trial. Local trials
use a headless browser, generated files, synthetic frames and deterministic ASR/TTS
callbacks. --native accepts only a bounded event record from the same scenario.
--native-socket observes a preconfigured offline test adapter over a private
Unix socket. No provider is contacted by default. Timing receipts alone never
certify a physical device.
"""

from __future__ import annotations

import argparse
import json
import threading
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

_OVERLAP = [
    "preview12",
    "play",
    "speech",
    "capture",
    "cut",
    "preview6",
    "click",
    "settings6",
    "stop",
]
_TURNS = [
    "preview12",
    "play",
    "speech",
    "end",
    "repeat",
    "capture",
    "preview6",
    "click",
    "settings6",
    "stop",
]
# In field mode the recognizer closes its input gate after each sentence.
# A new user gesture is required before the next capture, regardless of echo.
_FIELD = [*_TURNS[:4], "rearm", *_TURNS[4:]]
_UNSAFE = {"late12", "write", "unheard", "automatic"}
_EVENTS = set(_OVERLAP + _TURNS + _FIELD) | _UNSAFE
_INVALID = "请使用同一改口场景的匿名事件记录。"


def assess(trace, *, budget):
    """Offsets are integer milliseconds on one monotonic clock, costs in millionths."""
    if (
        type(budget) is not int
        or budget < 0
        or not isinstance(trace, dict)
        or set(trace) != {"scenario", "costMicros", "events"}
        or trace["scenario"] != "12-to-6/v1"
        or type(trace["costMicros"]) is not int
        or trace["costMicros"] < 0
        or not isinstance(trace["events"], list)
        or not 1 <= len(trace["events"]) <= 64
    ):
        raise ValueError(_INVALID)
    names = []
    ms = {}
    last = 0
    for item in trace["events"]:
        if (
            not isinstance(item, list)
            or len(item) != 2
            or not isinstance(item[0], str)
            or item[0] not in _EVENTS
            or type(item[1]) is not int
            or not last <= item[1] <= 120000
        ):
            raise ValueError(_INVALID)
        name, last = item
        names.append(name)
        ms.setdefault(name, last)
    # No event repeats in this single-turn protocol. A second capture is not
    # a sequential turn and a late speech event cannot reset the time origin.
    unique = len(names) == len(ms)
    within = trace["costMicros"] <= budget
    overlap = unique and names[:5] == _OVERLAP[:5]
    rearmed = unique and names[:8] == _FIELD[:8]
    corrected = (
        unique
        and "late12" not in names
        and (names[:6] == _OVERLAP[:6] or names[:7] == _TURNS[:7] or rearmed)
    )
    tool = corrected and names in (_OVERLAP, _TURNS, _FIELD)
    status = "failed"
    if within and tool and names in (_OVERLAP, _TURNS, _FIELD):
        status = "guarded" if rearmed else "simulation" if overlap else "sequential"
    return {
        "status": status,
        "overlap": overlap,
        "manualRearm": rearmed,
        "corrected": corrected,
        "toolConfirmed": tool,
        "cleanContext": unique and not set(names) & _UNSAFE and "preview12" in ms,
        **({} if unique else {"reason": "duplicate-event"}),
        "withinBudget": within,
        "captureMs": ms["capture"] - ms["speech"] if overlap else None,
        "cutMs": ms["cut"] - ms["speech"] if overlap else None,
        "captureToCutMs": ms["cut"] - ms["capture"] if overlap else None,
        "previewMs": ms["preview6"] - ms["speech" if overlap else "repeat"] if corrected else None,
    }


def inspect_native(trace, *, budget):
    """Corroborate the interruption with source, sink and tool acknowledgements.

    The adapter emits only relative millisecond stamps on the trace clock.
    Receipts are self-reported and cannot certify a physical capture device.
    """
    if not isinstance(trace, dict) or trace.get("scenario") != "12-to-6/v2":
        return assess(trace, budget=budget)
    if set(trace) != {"events", "costMicros", "scenario", "receipts"}:
        raise ValueError(_INVALID)
    proof = trace["receipts"]
    fields = {
        "outputBegin",
        "outputEnd",
        "inputBegin",
        "inputEnd",
        "oldToolStart",
        "cancelSent",
        "cancelAck",
        "newToolStart",
        "newToolEnd",
    }
    if (
        not isinstance(proof, dict)
        or set(proof) != fields
        or any(type(t) is not int or not 0 <= t <= 120000 for t in proof.values())
    ):
        raise ValueError(_INVALID)
    result = assess(
        {"events": trace["events"], "scenario": "12-to-6/v1", "costMicros": trace["costMicros"]},
        budget=budget,
    )
    stamps = dict(trace["events"])
    if not result["overlap"] or not result["toolConfirmed"]:
        return {**result, "status": "failed", "reason": "missing-correction-or-action"}
    start = max(proof["inputBegin"], proof["outputBegin"], stamps["speech"])
    end = min(proof["inputEnd"], proof["outputEnd"], stamps["cut"])
    concurrent = (
        stamps["play"] <= proof["outputBegin"] <= stamps["speech"]
        and start <= stamps["capture"] < end
        and stamps["cut"] <= proof["outputEnd"] <= stamps["preview6"]
        and proof["inputEnd"] <= stamps["stop"]
    )
    cancelled = (
        stamps["preview12"]
        <= proof["oldToolStart"]
        <= stamps["speech"]
        <= stamps["capture"]
        <= proof["cancelSent"]
        <= proof["cancelAck"]
        < stamps["preview6"]
        <= stamps["click"]
        <= proof["newToolStart"]
        <= proof["newToolEnd"]
        <= stamps["settings6"]
    )
    result.update(
        # A stop request and the end of audible output can be far apart.
        # Keep cutMs for existing traces and report both actual endpoints.
        streamOverlapMs=end - start if concurrent else 0,
        outputStopMs=proof["outputEnd"] - stamps["speech"] if concurrent else None,
        outputTailMs=proof["outputEnd"] - stamps["cut"] if concurrent else None,
        cancelFromSpeechMs=proof["cancelAck"] - stamps["speech"] if cancelled else None,
        toolCancelled=cancelled,
        cancelMs=proof["cancelAck"] - proof["cancelSent"] if cancelled else None,
    )
    if not concurrent or not cancelled:
        result.update(
            status="failed",
            reason="stream-interval" if not concurrent else "tool-ack",
            overlap=concurrent,
        )
    return result


def compare(local, *, budget=0, native=None):
    report = {key: assess(record, budget=budget) for key, record in local.items()}
    report["native"] = {"status": "missing"}
    if native is not None:
        result = inspect_native(native, budget=budget)
        # A synthetic callback may measure a cut within the same millisecond.
        # For an imported trace require a non-empty measured overlap interval.
        if result["overlap"] and not result["captureToCutMs"]:
            result.update(status="failed", overlap=False, reason="unresolved-overlap")
        if result["status"] == "simulation":
            result["status"] = "unverified-replay"
        report["native"] = result
    return report


_AUDIO = """echo=>{
    const track={enabled:true,getSettings:()=>({echoCancellation:echo}),stop(){this.enabled=false}};
    Object.defineProperty(navigator,'mediaDevices',{value:{
        synthetic:true, getUserMedia:async()=>({getTracks:()=>[track],getAudioTracks:()=>[track]})
    }});
    const events=window.events=[];
    const start=performance.now();
    const mark=window.mark=name=>events.push([name,Math.round(performance.now()-start)]);
    window.AudioContext=class {
      sampleRate=16000; resume(){} close(){}
      createScriptProcessor(){return window.proc={connect(){},disconnect(){}}}
      createMediaStreamSource(){return {connect(){}}}
    };
    window.feed=async()=>{for(let i=0;i<13;i++)await proc.onaudioprocess({
        inputBuffer:{getChannelData:()=>{
          if(window.prior!==undefined&&!events.some(([name])=>name==='capture'))mark('capture');
          return new Float32Array(1024).fill(i<5?.4:0);
        }}})};
    let spoken=0;
    Object.defineProperty(window,'speechSynthesis',{value:{
      getVoices:()=>[{localService:true,lang:'zh-CN'}],
      cancel(){
        if(spoken===1&&voiceSession?.samples>window.prior)mark('cut')
      },
      speak(item){window.utterance=item;item.onstart();if(++spoken===1){
          if(document.querySelector('#answer').textContent.includes('12 张'))mark('preview12');
          mark('play');
        }}
    }});
    window.SpeechSynthesisUtterance=class {};
    const orig=api;
    let count=0;
    api=(op,args)=>{
      if(op==='hear'){
        return Promise.resolve({text:count++===0?'挑十二张':'不是十二张是六张'});
      }
      if(op==='verifyPlan'||op==='voiceCancel')return orig(op,args);
      if(op==='voiceLanguages')return Promise.resolve({whisper:false});
      mark('write');
      return Promise.reject(Error('试验中禁止其他操作'));
    };
}"""


def trial(page, *, echo, mode):
    """Run the same UI script with and without microphone echo cancellation."""
    page.evaluate(_AUDIO, echo)
    assert page.evaluate("navigator.mediaDevices.synthetic === true")
    page.click("#askPhoto")
    page.click("#audioOptions summary")
    page.select_option("#talkMode", mode)
    page.click("#voice")
    page.wait_for_selector("#listening:text('正在听')")
    assert page.is_disabled("#talkMode")
    page.evaluate("()=>feed()")
    assert "12 张" in page.inner_text("#answer") and page.is_enabled("#stopRead")
    page.evaluate("async()=>{window.prior=voiceSession.samples; mark('speech'); await feed()}")
    if mode in {"turns", "field"} or not echo:
        assert page.evaluate("voiceSession.samples===prior") and "12 张" in page.inner_text(
            "#answer"
        )
        page.evaluate("""async()=>{
           utterance.onend();mark('end');
           await new Promise(resolve=>setTimeout(resolve,300));
        }""")
        if mode == "field":
            # Even an utterance after playback must not bypass manual rearm.
            page.evaluate("()=>feed()")
            assert page.evaluate(
                "voiceSession.samples===prior && !voiceSession.stream.getAudioTracks()[0].enabled"
            )
            page.click("#listenPause")
            assert page.is_disabled("#execute") and page.evaluate(
                "voiceSession.stream.getAudioTracks()[0].enabled"
            )
            page.evaluate("()=>mark('rearm')")
        page.evaluate("""async()=>{
           mark('repeat');await feed();
           if(voiceSession.samples<=prior)throw Error('缺少本次改口的收音记录');
        }""")
    assert "6 张" in page.inner_text("#answer") and page.is_enabled("#execute")
    assert page.is_hidden("#settings")
    page.evaluate("""()=>{
        mark('preview6');
        document.querySelector('#execute').addEventListener('click',()=>mark('click'),{capture:true,once:true});
    }""")
    page.click("#execute")
    page.wait_for_selector("#settings:visible")
    assert page.input_value("#count") == "6"
    assert page.evaluate("job.revision===0&&!voiceSession&&!playback")
    events = page.evaluate("()=>{mark('settings6');mark('stop');return events}")
    return {"scenario": "12-to-6/v1", "events": events, "costMicros": 0}


def run(engine="chromium"):
    cases = {
        "auto": {"echo": True, "mode": "auto"},
        "turns": {"echo": True, "mode": "turns"},
        "fallback": {"echo": False, "mode": "auto"},
        "field": {"echo": True, "mode": "field"},
    }
    return run_cases(engine, cases, trial)


def run_cases(engine, cases, exercise):
    """Open a fresh, headless Studio page per isolated audio scenario."""
    from PIL import Image
    from playwright.sync_api import sync_playwright

    from pixcull import license, studio, users
    from pixcull.report.serve_app import ReviewServer, _Handler

    class Quiet(_Handler):
        def log_message(self, *args):
            pass

    local = {}
    with (
        TemporaryDirectory() as tmp,
        patch.object(studio, "_base", lambda: Path(tmp).resolve() / "session"),
        patch.object(users, "_app_data_root", lambda: Path(tmp)),
        patch.object(license, "increment_usage", lambda n: 0),
        patch.object(license, "check_quota", lambda n: (True, "")),
        ReviewServer(("127.0.0.1", 0), Quiet) as server,
        sync_playwright() as pw,
    ):
        folder = Path(tmp).resolve() / "samples"
        folder.mkdir()
        for i in range(14):
            Image.new("RGB", (90, 70), (i * 16, 60, 80)).save(folder / f"{i}.jpg")
        server.daemon_threads = True
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            browser = getattr(pw, engine).launch()
            try:
                for label, options in cases.items():
                    page = browser.new_page(locale="zh-CN", viewport={"width": 1366, "height": 900})
                    page.set_default_timeout(10000)
                    try:
                        page.goto(f"http://127.0.0.1:{server.server_port}/studio")
                        page.click("#openFolder")
                        page.fill("#path", str(folder))
                        page.click("#local .primary")
                        page.click("#frame0")
                        local[label] = exercise(page, **options)
                    finally:
                        page.close()
            finally:
                browser.close()
        finally:
            server.shutdown()
            worker.join()
    return local


_LIVE_ERROR = "本机语音试验未完成，请核对离线服务、回执顺序和时限。"
_LIVE_PROTOCOL = "pixcull-voice-probe/1"
_ZERO_LIMITS = {"offline": True, "dryRun": True, "costMicros": 0}
_START = ("preview12", "play", "outputBegin", "oldToolStart")
_INTERRUPT = (
    "speech",
    "inputBegin",
    "capture",
    "cut",
    "outputEnd",
    "inputEnd",
    "cancelSent",
    "cancelAck",
    "preview6",
)
_CONFIRM = ("click", "newToolStart", "newToolEnd", "settings6", "stop")


# Arrival timestamps have millisecond precision. Enforce causal order on
# the wire as well, while allowing independent input/output events to race.
_PREDECESSORS = {
    "oldToolStart": {"preview12"},
    "outputBegin": {"play"},
    "capture": {"inputBegin", "speech"},
    "outputEnd": {"cut"},
    "inputEnd": {"capture"},
    # Timestamps may tie after conversion to milliseconds. Require capture
    # before cancellation on the wire as well as in the interval check.
    "cancelSent": {"capture"},
    "cancelAck": {"cancelSent"},
    "newToolStart": {"click"},
    "newToolEnd": {"newToolStart"},
    "settings6": {"newToolEnd"},
}


def _unique(pairs):
    data = dict(pairs)
    if len(data) != len(pairs):
        raise ValueError(_INVALID)
    return data


def _exact_receipt(frame, expected):
    # True and 1 compare equal in Python. They are distinct on this wire.
    return (
        isinstance(frame, dict)
        and frame.keys() == expected.keys()
        and all(
            type(frame[k]) is type(value) and frame[k] == value for k, value in expected.items()
        )
    )


def _live_exchange(stream, deadline):
    """Observe an explicit local adapter, never send audio, paths, text or tool commands."""
    import secrets
    import time

    def timeout():
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError
        stream.settimeout(remaining)

    buffer = bytearray()

    def receive():
        while b"\n" not in buffer:
            timeout()
            chunk = stream.recv(513 - len(buffer))
            if not chunk:
                raise ValueError(_LIVE_ERROR)
            buffer.extend(chunk)
            if len(buffer) > 512 and b"\n" not in buffer:
                raise ValueError(_LIVE_ERROR)
        line, _, rest = buffer.partition(b"\n")
        if len(line) > 512:
            raise ValueError(_LIVE_ERROR)
        buffer[:] = rest
        return json.loads(line.decode("utf-8"), object_pairs_hook=_unique)

    def signal(phase):
        nonce = secrets.token_hex(16)
        msg = {
            "protocol": _LIVE_PROTOCOL,
            "scenario": "12-to-6/v2",
            "phase": phase,
            "id": nonce,
            **_ZERO_LIMITS,
        }
        timeout()
        stream.sendall((json.dumps(msg) + "\n").encode())
        return nonce

    nonce = signal("prepare")
    if not _exact_receipt(receive(), {"id": nonce, "event": "ready", **_ZERO_LIMITS}):
        raise ValueError(_LIVE_ERROR)
    begin = time.monotonic_ns()
    events = []
    receipts = {}
    for phase, required in (
        ("start", _START),
        ("interrupt", _INTERRUPT),
        ("await-click", _CONFIRM),
    ):
        # Rotate the nonce at each barrier. A late packet from another
        # trial or an early approval must never satisfy a later phase.
        nonce = signal(phase)
        pending = set(required)
        while pending:
            frame = receive()
            ms = (time.monotonic_ns() - begin) // 1_000_000
            event = frame.get("event") if isinstance(frame, dict) else None
            if (
                not isinstance(event, str)
                or event not in pending
                or not pending.isdisjoint(_PREDECESSORS.get(event, ()))
                or not _exact_receipt(frame, {"id": nonce, "event": event})
            ):
                raise ValueError(_LIVE_ERROR)
            pending.remove(event)
            if event in _OVERLAP:
                if event != _OVERLAP[len(events)]:
                    raise ValueError(_LIVE_ERROR)
                events.append([event, ms])
            else:
                receipts[event] = ms
            if event == "preview6" and pending:
                raise ValueError(_LIVE_ERROR)
            if event == "stop" and pending:
                raise ValueError(_LIVE_ERROR)
    # A silent timeout or abbreviated log cannot prove that the first
    # plan was removed, or that the old tool never wrote to the project.
    final = {
        "id": nonce,
        "event": "closed",
        "activeCount": 6,
        "unheard": 0,
        "writes": 0,
        "confirmations": 1,
        "staleTools": 0,
        **_ZERO_LIMITS,
    }
    if not _exact_receipt(receive(), final) or buffer:
        raise ValueError(_LIVE_ERROR)
    timeout()
    if stream.recv(1):
        raise ValueError(_LIVE_ERROR)
    trace = {"scenario": "12-to-6/v2", "costMicros": 0, "events": events, "receipts": receipts}
    inspect_native(trace, budget=0)
    return trace


def probe_native(path: Path, *, timeout=30):
    """One user-selected, private Unix socket. Do not start a service or retry."""
    import os
    import socket
    import stat
    import time

    if (
        not hasattr(socket, "AF_UNIX")
        or type(timeout) not in (int, float)
        or not 0 < timeout <= 120
    ):
        raise ValueError(_LIVE_ERROR)
    try:
        if not path.is_absolute() or path.resolve(strict=True) != path:
            raise ValueError(_LIVE_ERROR)
        parent = path.parent.stat()
        info = path.stat()
        if (
            parent.st_uid != os.getuid()
            or info.st_uid != os.getuid()
            or parent.st_mode & 0o077
            or not stat.S_ISSOCK(info.st_mode)
        ):
            raise ValueError(_LIVE_ERROR)
        deadline = time.monotonic() + timeout
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as stream:
            stream.settimeout(timeout)
            stream.connect(str(path))
            return _live_exchange(stream, deadline)
    except (OSError, ValueError, RuntimeError, OverflowError):
        raise ValueError(_LIVE_ERROR) from None


def load_trace(path: Path):
    """Read only bounded, unambiguous event objects. Never echo trace data."""
    try:
        if not path.is_file():
            raise ValueError(_INVALID)
        with path.open("rb") as stream:
            payload = stream.read(8193)
        if len(payload) > 8192:
            raise ValueError(_INVALID)
        native = json.loads(payload, object_pairs_hook=_unique)
        inspect_native(native, budget=0)
        return native
    except (OSError, ValueError, RecursionError):
        raise ValueError(_INVALID) from None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--engine", choices=["chromium", "webkit", "firefox"], default="chromium")
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--native", type=Path)
    source.add_argument(
        "--native-socket", type=Path, help="本机离线试验适配器的绝对套接字路径，仅限零费用演练"
    )
    parser.add_argument("--budget-micros", type=int, default=0)
    args = parser.parse_args()
    native = None
    if args.budget_micros < 0:
        parser.error(_INVALID)
    if args.native:
        try:
            native = load_trace(args.native)
        except ValueError:
            parser.error(_INVALID)
    if args.native_socket:
        if args.budget_micros != 0:
            parser.error("实时本机试验只允许零费用")
        try:
            native = probe_native(args.native_socket)
        except ValueError:
            parser.error(_LIVE_ERROR)
    local = run(args.engine)
    report = compare(local, budget=args.budget_micros, native=native)
    observations = dict(local)
    if args.native_socket:
        observations["native"] = native
        if report["native"]["status"] == "unverified-replay":
            report["native"]["status"] = "unverified-live"
        report["native"]["clock"] = "observer-receipt"
        report["native"]["scope"] = "offline-dry-run"
    print(
        json.dumps(
            {"engine": args.engine, "observations": observations, "comparison": report}, indent=2
        )
    )
    if any(row["status"] == "failed" for row in report.values()):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
