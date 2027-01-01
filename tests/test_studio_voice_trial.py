"""Offline playback overlaps are observations, never proof of hardware duplex."""

import pytest

from scripts.studio_voice_trial import assess, compare


def event(name, t):
    return [name, t]


@pytest.fixture
def trace():
    return {
        "scenario": "12-to-6/v1",
        "events": [
            event(name, i * 25)
            for i, name in enumerate(
                (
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
            )
        ],
        "costMicros": 0,
    }


def test_simulated_voice_never_claims_hardware_or_native_pass(trace):
    result = compare({"auto": trace}, budget=0)
    assert result["native"] == {"status": "missing"}
    assert result["auto"]["status"] == "simulation"
    assert result["auto"]["overlap"] and result["auto"]["corrected"]
    assert result["auto"]["cutMs"] == 50
    assert result["auto"]["previewMs"] == 75
    assert "accepted" not in result["auto"]


@pytest.mark.parametrize("name", ["late12", "write", "unheard", "automatic", "preview12"])
def test_wrong_context_duplicate_or_automatic_tool_invalidate_comparison(trace, name):
    trace["events"].insert(-1, event(name, 190))
    assert assess(trace, budget=0)["status"] == "failed"


def test_budget_and_correction_independent_of_overlap(trace):
    trace["costMicros"] = 1
    assert not assess(trace, budget=0)["withinBudget"]
    assert assess(trace, budget=0)["status"] == "failed"
    del trace["events"][5]
    assert not assess(trace, budget=1)["corrected"]
    assert assess(trace, budget=1)["status"] == "failed"


def test_staggered_audio_can_correct_but_never_counts_as_overlap(trace):
    trace["events"][3:5] = [event("end", 75), event("repeat", 85), event("capture", 100)]
    result = assess(trace, budget=0)
    assert result["status"] == "sequential" and result["corrected"]
    assert not result["overlap"] and result["cutMs"] is None


@pytest.mark.parametrize(
    "bad",
    [
        {"text": "do not echo"},
        {"costMicros": False},
        {"events": [["play", 3], ["stop", 1]]},
        {"events": [["unknown", 0]]},
        {"events": [["play", 1.2]]},
        {"scenario": "other"},
    ],
)
def test_trial_rejects_arbitrary_payloads_and_unordered_clocks(trace, bad):
    with pytest.raises(ValueError, match="记录") as exc:
        assess(trace | bad, budget=0)
    assert "do not echo" not in str(exc.value)


def test_native_replay_is_unverified_even_for_matching_events(trace):
    results = compare({"auto": trace}, native=trace, budget=0)
    assert results["native"]["status"] == "unverified-replay"
    assert results["native"]["overlap"] and results["native"]["toolConfirmed"]


def test_field_trial_requires_explicit_rearm_and_measures_from_repeat(trace):
    trace["events"][3:5] = [
        event("end", 75),
        event("rearm", 95),
        event("repeat", 100),
        event("capture", 105),
    ]
    result = assess(trace, budget=0)
    assert result["status"] == "guarded" and result["manualRearm"]
    assert not result["overlap"] and result["cutMs"] is None
    assert result["previewMs"] == 25 and result["toolConfirmed"]
    trace["events"].insert(4, event("capture", 90))
    assert assess(trace, budget=0)["status"] == "failed"


def test_trial_independent_capture_and_cut_require_observable_native_interval(trace):
    trace["events"][4][1] = trace["events"][3][1]
    comparison = compare({"auto": trace}, native=trace)
    assert comparison["auto"]["status"] == "simulation"
    assert comparison["auto"]["captureMs"] == 25
    native = comparison["native"]
    assert native["status"] == "failed" and native["reason"] == "unresolved-overlap"
    assert not native["overlap"] and native["corrected"]


def test_trace_does_not_reuse_late_events_as_correction_or_manual_confirmation(trace):
    trace["events"].insert(6, event("click", 135))
    assert not assess(trace, budget=0)["toolConfirmed"]
    trace["events"].append(event("late12", 230))
    assert not assess(trace, budget=0)["corrected"]


def test_native_trace_rejects_duplicate_budget_missing_and_oversize_files(trace, tmp_path):
    import json

    from scripts.studio_voice_trial import load_trace

    p = tmp_path / "trial.json"
    text = json.dumps(trace)
    with pytest.raises(ValueError, match="记录"):
        load_trace(p)
    for raw in (
        text.replace('"costMicros": 0', '"costMicros": 8, "costMicros": 0'),
        " " * 8192 + text,
    ):
        p.write_text(raw)
        with pytest.raises(ValueError, match="记录"):
            load_trace(p)
    p.write_text(text)
    assert load_trace(p) == trace


@pytest.mark.parametrize("lane", ["auto", "turns", "field"])
def test_duplicate_clock_events_never_rebase_or_claim_an_overlap(trace, lane):
    if lane != "auto":
        middle = [event("end", 64), event("repeat", 85), event("capture", 92)]
        if lane == "field":
            middle.insert(1, event("rearm", 70))
        trace["events"][3:5] = middle
    healthy = assess(trace, budget=0)
    assert healthy["captureToCutMs"] == (25 if lane == "auto" else None)
    for repeated, _ in trace["events"]:
        ambiguous = trace | {"events": [*trace["events"], event(repeated, 250)]}
        result = compare({"local": ambiguous}, native=ambiguous)
        for item in result.values():
            assert item["status"] == "failed" and item["reason"] == "duplicate-event"
            assert not any(
                item[k]
                for k in ("overlap", "manualRearm", "cleanContext", "corrected", "toolConfirmed")
            )
            assert all(
                item[k] is None for k in ("captureMs", "cutMs", "captureToCutMs", "previewMs")
            )


def test_browser_audio_probe_requires_live_overlap_clean_stop_and_different_clips(tmp_path):
    import base64
    import json

    import numpy as np

    from scripts.studio_audio_loopback import cases, passed

    ok = {
        "controlPassed": True,
        "released": True,
        "previewCleared": True,
        "unchanged": True,
        "recognized": True,
        "stopOverlapBlocks": 4,
        "cutMs": 1000,
        "reads": 1,
        "cuts": 1,
        "asr": 0,
        "blocked": 0,
    }
    assert passed(ok)
    for key, value in ok.items():
        assert not passed(ok | {key: int(not value)})
    bank = tmp_path / "generated.json"
    random = np.random.default_rng(90)
    voices = {
        lang: {
            key: base64.b64encode(random.integers(-1200, 1200, 16384, dtype="<i2")).decode()
            for key in ("stop150", "stop200", "stop159", "cmd11", "cmd14")
        }
        for lang in ("zh", "en", "ja")
    }
    bank.write_text(json.dumps(voices))
    assert set(cases(bank)) == set(voices)
    voices["zh"]["stop159"] = voices["zh"]["stop150"]
    bank.write_text(json.dumps(voices))
    with pytest.raises(ValueError, match="合成测试库"):
        cases(bank)


def test_interval_receipts_require_overlap_and_cancellation_order(trace):
    proof = {
        "outputBegin": 30,
        "outputEnd": 100,
        "inputBegin": 51,
        "inputEnd": 180,
        "oldToolStart": 44,
        "cancelSent": 78,
        "cancelAck": 99,
        "newToolStart": 155,
        "newToolEnd": 165,
    }
    doc = trace | {"scenario": "12-to-6/v2", "receipts": proof}
    result = compare({}, native=doc)["native"]
    assert result["status"] == "unverified-replay" and result["streamOverlapMs"] == 49
    assert result["toolCancelled"] and result["cancelMs"] == 21
    for field, value in (
        ("outputEnd", 75),
        ("inputBegin", 90),
        ("cancelSent", 61),
        ("cancelAck", 126),
        ("newToolStart", 140),
    ):
        invalid = doc | {"receipts": proof | {field: value}}
        assert compare({}, native=invalid)["native"]["status"] == "failed"
    for extra in ({"inputEnd": True}, {"audio": "private"}, {"outputEnd": -1}):
        with pytest.raises(ValueError):
            compare({}, native=doc | {"receipts": proof | extra})
    assert not compare({}, native=doc | {"costMicros": 1})["native"]["withinBudget"]


def _serve_voice_adapter(server, mode, seen):
    import json
    import time

    with server.accept()[0] as conn, conn.makefile("rb") as reader:
        conn.settimeout(3)
        limits = {"offline": True, "dryRun": True, "costMicros": 0}

        def command(phase):
            req = json.loads(reader.readline(512))
            assert req == {
                "protocol": "pixcull-voice-probe/1",
                "scenario": "12-to-6/v2",
                "id": req["id"],
                "phase": phase,
                **limits,
            }
            assert req["id"] not in seen and len(req["id"]) == 32
            seen.append(req["id"])
            return req["id"]

        def send(tag, event, **details):
            data = (json.dumps({"id": tag, "event": event, **details}) + "\n").encode()
            conn.sendall(data[:3])
            conn.sendall(data[3:])

        nonce = command("prepare")
        if mode == "silent":
            time.sleep(0.12)
            return
        if mode == "oversize":
            conn.sendall(b"x" * 514)
            return
        if mode == "duplicate":
            conn.sendall(
                (
                    '{"id":"'
                    + nonce
                    + '","event":"bad","event":"ready","offline":true,"dryRun":true,"costMicros":0}\n'
                ).encode()
            )
            assert not reader.readline()
            return
        gates = limits.copy()
        if mode == "budget":
            gates["costMicros"] = 1
        if mode == "network":
            gates["offline"] = False
        if mode == "fake":
            gates["dryRun"] = 1
        send(nonce, "ready", **gates)
        if mode in {"budget", "network", "fake"}:
            assert not reader.readline()
            return
        part = command("start")
        if mode == "private":
            send(part, "preview12", audio="never echo this")
            return
        for event in ("preview12", "play", "outputBegin", "oldToolStart"):
            send(part, event)
        correction = command("interrupt")
        if mode == "stale":
            send(part, "speech")
            return
        if mode == "early":
            send(correction, "click")
            return
        if mode == "unsafe":
            send(correction, "write")
            return
        if mode == "before-capture":
            for event in ("speech", "inputBegin", "cancelSent"):
                send(correction, event)
            conn.settimeout(0.7)
            assert reader.readline() == b""
            return
        for event in ("speech", "inputBegin", "capture"):
            send(correction, event)
        time.sleep(0.025)
        if mode in ("reversed", "cut-late"):
            send(correction, "cancelAck" if mode == "reversed" else "outputEnd")
            # Must fail without waiting for a subsequent packet.
            conn.settimeout(0.7)
            assert reader.readline() == b""
            return
        for event in ("cut", "cancelSent", "outputEnd", "inputEnd", "cancelAck"):
            send(correction, event)
        time.sleep(0.012)
        send(correction, "preview6")
        final = command("await-click")
        for event in ("click", "newToolStart", "newToolEnd", "settings6", "stop"):
            send(final, event)
        send(
            final,
            "closed",
            activeCount=6,
            unheard=0,
            writes=int(mode == "late"),
            confirmations=1,
            staleTools=0,
            **limits,
        )
        if mode == "after":
            conn.sendall(b"x")


@pytest.fixture
def local_voice_socket():
    import socket
    from concurrent.futures import ThreadPoolExecutor
    from contextlib import contextmanager
    from pathlib import Path
    from tempfile import TemporaryDirectory

    @contextmanager
    def serve(mode):
        with (
            TemporaryDirectory(dir=Path("/tmp").resolve()) as folder,
            socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as server,
            ThreadPoolExecutor(max_workers=1) as executor,
        ):
            endpoint = Path(folder) / "probe.sock"
            server.bind(str(endpoint))
            server.listen()
            server.settimeout(12)
            seen = []
            pending = executor.submit(_serve_voice_adapter, server, mode, seen)
            yield endpoint, seen
            pending.result(timeout=5)

    return serve


@pytest.mark.parametrize(
    "mode",
    [
        "private",
        "budget",
        "network",
        "fake",
        "stale",
        "early",
        "reversed",
        "cut-late",
        "before-capture",
        "unsafe",
        "duplicate",
        "oversize",
        "silent",
        "late",
        "after",
    ],
)
def test_live_probe_rejects_unconfirmed_offline_mode_and_late_writes(local_voice_socket, mode):
    from scripts.studio_voice_trial import probe_native

    with local_voice_socket(mode) as (path, seen):
        with pytest.raises(ValueError, match="本机语音试验") as err:
            probe_native(path, timeout=0.04 if mode == "silent" else 2)
        assert "never echo this" not in str(err.value) and str(path) not in str(err.value)
        if mode in {"network", "fake", "budget", "duplicate"}:
            assert len(seen) == 1


def test_live_voice_trial_cli_distinguishes_timing_from_acceptance(
    local_voice_socket, trace, monkeypatch, capsys
):
    import json
    import sys

    from scripts import studio_voice_trial as trial

    monkeypatch.setattr(trial, "run", lambda engine: {"auto": trace})
    with local_voice_socket("valid") as (path, seen):
        monkeypatch.setattr(sys, "argv", ["probe", "--native-socket", str(path)])
        trial.main()
    raw = capsys.readouterr().out
    result = json.loads(raw)
    native = result["comparison"]["native"]
    assert native["scope"] == "offline-dry-run" and native["clock"] == "observer-receipt"
    assert native["status"] == "unverified-live" and native["streamOverlapMs"] > 0
    assert native["toolCancelled"] and native["withinBudget"] and native["corrected"]
    assert len(seen) == 4 and not any(key in raw for key in [*seen, str(path)])
    assert (
        compare({}, native=result["observations"]["native"])["native"]["status"]
        == "unverified-replay"
    )


def test_live_probe_rejects_regular_file_or_unbounded_wait(tmp_path):
    from scripts.studio_voice_trial import probe_native

    f = tmp_path.resolve() / "file"
    f.write_bytes(b"irrelevant")
    for t in (True, 0, -1, float("inf"), 30):
        with pytest.raises(ValueError, match="本机语音试验"):
            probe_native(f, timeout=t)


def test_native_cut_command_does_not_hide_an_audible_output_tail(trace):
    proof = {
        "outputBegin": 30,
        "outputEnd": 120,
        "inputBegin": 51,
        "inputEnd": 150,
        "oldToolStart": 44,
        "cancelSent": 78,
        "cancelAck": 99,
        "newToolStart": 155,
        "newToolEnd": 165,
    }
    doc = trace | {"scenario": "12-to-6/v2", "receipts": proof}
    result = compare({}, native=doc)["native"]
    assert result["status"] == "unverified-replay"
    assert result["cutMs"] == 50 and result["outputStopMs"] == 70
    assert result["outputTailMs"] == 20 and result["cancelFromSpeechMs"] == 49
    for field, value in (("outputEnd", 85), ("outputEnd", 126), ("inputEnd", 201)):
        bad = compare({}, native=doc | {"receipts": proof | {field: value}})["native"]
        assert bad["status"] == "failed" and bad["reason"] == "stream-interval"
        assert not bad["overlap"] and bad["outputTailMs"] is None
        assert bad["outputStopMs"] is None
    assert "outputStopMs" not in compare({}, native=trace)["native"]


def test_manual_render_requires_signal_in_both_buses_and_a_verified_cut(monkeypatch):
    import sys

    from scripts import studio_native as bridge

    silent = bytes(640)
    loud = b"\x00\x10" * 320

    class FakePipe:
        stdin = None

        def __init__(self, *args, **kwargs):
            self.stdin = self

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def close(self):
            pass

        def poll(self):
            return 0

        def wait(self, timeout):
            return 0

    monkeypatch.setattr(bridge.subprocess, "Popen", FakePipe)
    monkeypatch.setattr(bridge.time, "sleep", lambda _: None)
    monkeypatch.setattr(bridge, "_frame", lambda proc, left, right: (left, right))
    marks = []
    data, blocks = bridge.render(sys.executable, loud, loud * 8, marks.append, lambda: marks.append("revoked"))
    assert data.startswith(loud * 8) and blocks == 4
    assert marks.index("cut") < marks.index("revoked") < marks.index("outputEnd")
    assert marks.count("cancelAck") == 1
    for reply, cue in [(silent, loud * 8), (loud, silent * 8), (loud, loud * 3)]:
        with pytest.raises(ValueError, match="insufficient"):
            bridge.render(sys.executable, reply, cue, lambda name: None, lambda: None)
    monkeypatch.setattr(bridge, "_frame", lambda proc, left, right: (loud, right))
    with pytest.raises(ValueError, match="reply-tail"):
        bridge.render(sys.executable, loud, loud * 8, lambda name: None, lambda: None)


def test_manual_render_rejects_mixed_stereo_frame_and_remote_connections():
    import subprocess
    import sys

    from scripts import studio_native as bridge

    bridge._offline("socket.connect", (None, ("127.0.0.1", 8080)))
    with pytest.raises(OSError):
        bridge._offline("socket.connect", (None, ("192.0.2.1", 8080)))
    with pytest.raises(ValueError, match="invalid-frame"):
        bridge._frame(None, bytes(64), bytes(640))
    with subprocess.Popen(
        [sys.executable, "-c", "import sys;sys.stdout.buffer.write(sys.stdin.buffer.read(1280)[::-1])"],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE,
    ) as proc, pytest.raises(ValueError, match="mixed-or-lost"):
        bridge._frame(proc, bytes(640), b"\x01" * 640)


@pytest.mark.parametrize("reply,expected", [
    ({"text": "stop"}, "manual-render"),
    ({"text": "stop", "partial": True}, "recognizer-unavailable"),
    ({"text": "stop", "cancelled": True}, "recognizer-unavailable"),
    ({"text": "other"}, "stop-unconfirmed"),
])
def test_manual_render_stop_requires_a_final_recognized_stop_without_tool_calls(
    monkeypatch, reply, expected
):
    from scripts import studio_native

    class Page:
        def click(self, selector):
            assert selector in ("#askPhoto", "#audioOptions summary", "#interpret")

        def wait_for_selector(self, selector):
            assert selector == "#execute:enabled"

        def fill(self, selector, text):
            assert selector == "#promptText"

        def evaluate(self, source, value=None):
            if "api('hear'" in source:
                return reply
            if "spokenStop" in source:
                return value == "stop"
            return True

    def render(bridge, out, cue, mark, revoke):
        for phase in ["speech", "cut", "cancelAck", "outputEnd"]:
            mark(phase)
        revoke()
        return bytes(6400), 4

    monkeypatch.setattr(studio_native, "render", render)
    row = studio_native.attempt(
        Page(), bridge=None, lang="zh", reply=b"", cue=b"", stop=True, prepare=False
    )
    assert row.get("reason", row["status"]) == expected
    if expected == "manual-render":
        assert row["stopRecognized"] and not row["projectRevision"] and row["preloadMs"] is None


def test_native_attempt_without_driver_and_with_browser_error(monkeypatch):
    import sys
    from types import SimpleNamespace

    from scripts import studio_native

    def fail(page):
        raise page

    monkeypatch.setattr(studio_native, "exercise", fail)
    monkeypatch.setitem(sys.modules, "playwright.sync_api", None)
    assert studio_native.attempt(ValueError("stop-unconfirmed")) == {
        "status": "failed", "reason": "stop-unconfirmed",
    }
    with pytest.raises(RuntimeError):
        studio_native.attempt(RuntimeError("unexpected"))

    class DriverError(Exception):
        pass

    monkeypatch.setitem(sys.modules, "playwright.sync_api", SimpleNamespace(Error=DriverError))
    assert studio_native.attempt(DriverError("private driver diagnostic")) == {
        "status": "failed", "reason": "browser-action",
    }
