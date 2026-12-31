"""Offline overlap rehearsal against the actual Studio stop detector, without ASR.

Run python -m scripts.studio_stop_trial FOLDER with Node available. The folder
contains six consented, distinct 16 kHz mono PCM16 WAV takes: learn1, learn2,
stop (held out), control (no stop), background1 and background2 (no stop).
No microphone, playback, network, transcripts or exported waveforms. Delays
are synthetic audio block endpoints, not real microphone or UI latency.
"""

from __future__ import annotations

import argparse
import base64
import json
import subprocess
import wave
from pathlib import Path

import numpy as np

_NAMES = ("learn1", "learn2", "stop", "control", "background1", "background2")
_RATE = 16000
_INVALID = "请提供 6 段不同的 16 kHz 单声道 PCM16 WAV，每段 0.2 至 6 秒，且包含有效声音。"
_SOURCE = Path(__file__).resolve().parents[1] / "pixcull/report/templates/studio_stop.js"
# Only the handler registrations need a DOM stub. Execute the shipped detector
# including its calibration gates. No file paths or user input enter JS source.
_RUN = """
const samples = JSON.parse(require('node:fs').readFileSync(0, 'utf8'));
const unpack = s => {
  const buf = Buffer.from(s, 'base64');
  const pcm = new Int16Array(buf.length / 2);
  for (let i=0; i<pcm.length; i++) pcm[i]=buf.readInt16LE(i*2);
  return pcm;
};
const words = stopSignal.pair(...samples.learn.map(s => stopSignal.example(unpack(s))));
const times = samples.trials.map(s => {
  const pcm = unpack(s), detect = stopSignal.detector(words);
  for (let i=0; i<pcm.length; i+=1024) {
    const frame = new Int16Array(1024);
    frame.set(pcm.subarray(i,i+1024));
    if (detect(frame)) return i/16+64;
  }
  return null;
});
process.stdout.write(JSON.stringify(times));
"""


def _take(path):
    try:
        if path.is_symlink() or not path.is_file() or path.stat().st_size > 256 * 1024:
            raise ValueError(_INVALID)
        with wave.open(str(path), "rb") as stream:
            count = stream.getnframes()
            if (
                stream.getnchannels() != 1
                or stream.getframerate() != _RATE
                or stream.getsampwidth() != 2
                or not _RATE // 5 <= count <= 6 * _RATE
            ):
                raise ValueError(_INVALID)
            pcm = stream.readframes(count)
    except (EOFError, OSError, wave.Error, ValueError):
        raise ValueError(_INVALID) from None
    if len(pcm) != count * 2:
        raise ValueError(_INVALID)
    x = np.frombuffer(pcm, dtype="<i2").astype(np.float64)
    if x.std() < 64:
        raise ValueError(_INVALID)
    return x


def _mix(a, b, delay_ms, ratio):
    # Compare at a known relative RMS. Scale the whole mix once, never clip.
    start = delay_ms * 16
    result = np.zeros(max(len(a), start + len(b)))
    result[: len(a)] = a / np.sqrt(np.mean(a * a))
    result[start : start + len(b)] += b * ratio / np.sqrt(np.mean(b * b))
    return result * (29000 / max(1, np.max(np.abs(result))))


def _encode(samples):
    return base64.b64encode(samples.astype("<i2").tobytes()).decode("ascii")


def _classify(onset, wanted, hit):
    if hit is None:
        return "miss" if wanted else "quiet"
    if not wanted or hit <= onset:
        return "falseStop"
    return "hit"


def detect_trials(request):
    """Classify prerecorded synthetic clips without invoking speech recognition."""
    source = "const $ = () => ({});\n" + _SOURCE.read_text(encoding="utf-8") + "\n" + _RUN
    try:
        result = subprocess.run(
            ["node", "-e", source],
            input=json.dumps(request),
            text=True,
            capture_output=True,
            check=True,
            timeout=60,
        )
        times = json.loads(result.stdout)
    except (OSError, subprocess.SubprocessError, ValueError):
        raise ValueError("无法完成离线试验，请检查 Node 和两段口令示范。") from None
    if not isinstance(times, list) or len(times) != len(request["trials"]):
        raise ValueError(_INVALID)
    return times


def run(folder):
    clips = {name: _take(folder / (name + ".wav")) for name in _NAMES}
    if len({x.tobytes() for x in clips.values()}) != len(clips):
        raise ValueError(_INVALID)
    background = clips["background1"]
    crowd = _mix(background, clips["background2"], 315, 1)
    trials = []
    inputs = []
    for mode, bed in (("single", background), ("crowd", crowd), ("echo", crowd)):
        trials.append({"mode": mode, "delayMs": 0, "gain": None, "wanted": False})
        inputs.append(_encode(_mix(bed, bed, 61, 0.22) if mode == "echo" else bed))
        for delay in (125, 550):
            for gain in (0.55, 1, 1.75):
                for sample in ("stop", "control"):
                    mixed = _mix(bed, clips[sample], delay, 1 / gain)
                    if mode == "echo":
                        mixed = _mix(mixed, mixed, 61, 0.22)
                    inputs.append(_encode(mixed))
                    trials.append(
                        {"mode": mode, "delayMs": delay, "gain": gain, "wanted": sample == "stop"}
                    )
    request = {"learn": [_encode(clips[k]) for k in _NAMES[:2]], "trials": inputs}
    times = detect_trials(request)
    for trial, hit in zip(trials, times, strict=True):
        trial["blockEndMs"] = hit
        trial["result"] = _classify(trial["delayMs"], trial["wanted"], hit)
    return {"syntheticMix": True, "trials": trials}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    args = parser.parse_args()
    try:
        result = run(args.folder)
    except ValueError as err:
        parser.error(str(err))
    print(json.dumps(result, indent=2))
    if any(t["result"] in ("miss", "falseStop") for t in result["trials"]):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
