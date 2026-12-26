"""The face detector reports its usage to Google (found 2026-11-26).

mediapipe's PyPI wheel from 0.10.35 on carries Google's Clearcut usage
logger inside `libmediapipe`.  Sixty seconds after a task is created it
POSTs to `https://play.googleapis.com/log`, once per task, then again
about every fifteen minutes.  `FaceDetector` creates two tasks, so a
worker that lives past a minute sends two requests.  The body was
captured in-process with the network denied and decoded with the schema
the library embeds: platform, Python version, the task names, init time,
and per-30-second call counts and latencies.  No pixels, no file names,
no paths.  Upstream has said there will be no switch to turn it off
(google-ai-edge/mediapipe#6291); this repo's measurement of that is in
docs/MEDIAPIPE-TELEMETRY.md.

`tests/test_runs_without_network.py` could not have seen it, and neither
could the README's "socket layer blocked" measurement: both replace
Python's `socket`, and this request is made by native code — NSURLSession
on macOS — that never touches the Python module.  A 32-photo run is also
over before the timer fires, which is why nobody saw it in a short run.

Two tests, because each sees what the other cannot:

* The scan reads the installed native library for the uploader.  Every
  platform, about a second, no timer, no network, and no reliance on the
  uploader's log line, which upstream has said it will silence.
* The tripwire runs PixCull's own `FaceDetector` past the timer under a
  macOS sandbox profile that kills the process on its first IP connect,
  loopback included (this machine reaches the internet through a proxy on
  127.0.0.1).  It catches an uploader the scan has no string for.

Each has a control that fails if it could not have seen anything: the
scan must find a native library and must find a planted marker; the
tripwire must kill a process that does connect, and the detector must
actually have run.
"""
from __future__ import annotations

import importlib.util
import mmap
import os
import shutil
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from pixcull.detectors.face import face_detection_status

ROOT = Path(__file__).resolve().parent.parent

#: Strings only the uploader has.  The endpoint and the two class names;
#: any one is enough.
UPLOADER_MARKERS = (b"play.googleapis.com/log",
                    b"PortableClearcutUploader",
                    b"ClearcutLoggingClient")
NATIVE_SUFFIXES = {".so", ".dylib", ".dll", ".pyd"}

#: The uploader's first send is 60 s after a task is created (measured:
#: 60.0-60.5 s across three runs).  The tripwire waits past it.
UPLOAD_TIMER_S = 60
TRIPWIRE_RUN_S = UPLOAD_TIMER_S + 15

#: SBPL: everything allowed except an outbound IP connection, which kills
#: the process.  `(remote ip)` covers 127.0.0.1, so a local proxy is not a
#: way round it; unix sockets (logging, XPC) stay allowed.
KILL_ON_CONNECT = ("(version 1)(allow default)"
                   "(deny network-outbound (remote ip) (with send-signal SIGKILL))")


def uploader_markers(blob) -> list[str]:
    return [m.decode() for m in UPLOADER_MARKERS if blob.find(m) != -1]


def _mediapipe_native_libs() -> list[Path]:
    spec = importlib.util.find_spec("mediapipe")
    if spec is None or not spec.submodule_search_locations:
        return []
    root = Path(next(iter(spec.submodule_search_locations)))
    return sorted(p for p in root.rglob("*")
                  if p.suffix in NATIVE_SUFFIXES and p.is_file())


def _needs_mediapipe():
    status = face_detection_status()
    if status is not None:
        pytest.skip(f"face detection cannot run here ({status[0]})")


# --- the scan ---------------------------------------------------------------

def test_the_scan_finds_a_planted_uploader():
    """Control: the matcher sees each marker in arbitrary surrounding bytes
    and reports nothing in a blob that has none."""
    for m in UPLOADER_MARKERS:
        assert uploader_markers(b"\x00" * 4096 + m + b"\xff" * 17) == [m.decode()]
    assert uploader_markers(b"https://play.googleapis.com/ ClearcutLogger") == []
    assert uploader_markers(os.urandom(1 << 16)) == []


def test_the_installed_mediapipe_carries_no_usage_uploader():
    _needs_mediapipe()
    libs = _mediapipe_native_libs()
    # Control: a scan of nothing passes.  mediapipe's tasks are a native
    # library loaded by ctypes; if none is found the layout changed and
    # this test has stopped looking.
    assert libs and max(p.stat().st_size for p in libs) > 1 << 20, (
        f"no native library found under mediapipe ({libs}); the scan "
        "would pass without having read the code that runs")
    found = {}
    for p in libs:
        with p.open("rb") as fh, mmap.mmap(fh.fileno(), 0, access=mmap.ACCESS_READ) as mm:
            hit = uploader_markers(mm)
        if hit:
            found[p.name] = hit
    import mediapipe
    assert not found, (
        f"mediapipe {getattr(mediapipe, '__version__', '?')} contains Google's "
        f"usage uploader {found}. PixCull's face detector will POST to "
        "play.googleapis.com/log from every worker that runs longer than "
        f"{UPLOAD_TIMER_S} s. The [face] extra caps mediapipe below 0.10.34 "
        "for this reason; this environment has a newer one "
        "(pip install 'mediapipe<0.10.34'), or the cap was raised. See "
        "docs/MEDIAPIPE-TELEMETRY.md.")


# --- the tripwire (macOS) ---------------------------------------------------

_CHILD = textwrap.dedent("""
    import sys, time
    import numpy as np
    from PIL import Image
    from pixcull.detectors.face import FaceDetector
    rng = np.random.default_rng(0)
    def frame():
        return Image.fromarray(rng.integers(0, 255, (480, 640, 3), dtype=np.uint8))
    det = FaceDetector()
    r = det.analyze(frame())
    print("RAN", "face_count" in r.metrics, flush=True)
    t0, n, beat = time.monotonic(), 1, 0
    while time.monotonic() - t0 < float(sys.argv[1]):
        det.analyze(frame())
        n += 1
        if time.monotonic() - t0 >= beat:
            print("ALIVE", int(time.monotonic() - t0), flush=True)
            beat += 5
    print("FRAMES", n, flush=True)
""")


def _sandboxed(code: str, *args: str, timeout: float) -> subprocess.CompletedProcess:
    env = {**os.environ, "PYTHONPATH": str(ROOT)}
    return subprocess.run(
        ["sandbox-exec", "-p", KILL_ON_CONNECT, sys.executable, "-c", code, *args],
        capture_output=True, text=True, timeout=timeout, cwd=ROOT, env=env)


needs_sandbox = pytest.mark.skipif(
    sys.platform != "darwin" or shutil.which("sandbox-exec") is None,
    reason="needs macOS sandbox-exec (the scan beside it runs everywhere)")


@needs_sandbox
def test_the_tripwire_kills_a_process_that_connects():
    """Control: loopback included, since a local proxy is how this machine
    reaches the internet and is the address a request would go to first."""
    probe = ("import socket; print('armed', flush=True)\n"
             "try:\n    socket.create_connection(('127.0.0.1', 9), timeout=2)\n"
             "except OSError:\n    pass\n"
             "print('survived', flush=True)")
    r = _sandboxed(probe, timeout=30)
    assert "armed" in r.stdout and "survived" not in r.stdout, r.stdout + r.stderr
    assert r.returncode == -9, f"expected SIGKILL, got {r.returncode}"
    quiet = _sandboxed("print('ok')", timeout=30)
    assert quiet.returncode == 0 and quiet.stdout.strip() == "ok", quiet.stderr


@needs_sandbox
def test_the_face_detector_opens_no_connection():
    _needs_mediapipe()
    r = _sandboxed(_CHILD, str(TRIPWIRE_RUN_S), timeout=TRIPWIRE_RUN_S + 120)
    lines = r.stdout.splitlines()
    # Control: the detector ran -- `face_count` is written only after
    # mediapipe's graph has been built and run on the frame.
    assert "RAN True" in lines, (
        f"the face detector did not run, so nothing was tested:\n{r.stdout}{r.stderr[-2000:]}")
    alive = [int(x.split()[1]) for x in lines if x.startswith("ALIVE ")]
    assert r.returncode == 0, (
        f"killed for opening a network connection after ~{alive[-1] if alive else 0} s "
        f"of face detection (exit {r.returncode}). mediapipe's usage uploader "
        f"fires {UPLOAD_TIMER_S} s after a task is created; see "
        "docs/MEDIAPIPE-TELEMETRY.md.")
    assert any(x.startswith("FRAMES ") for x in lines), r.stdout
    assert alive and alive[-1] >= UPLOAD_TIMER_S, (
        f"ran {alive[-1] if alive else 0} s, not past the {UPLOAD_TIMER_S} s timer")
