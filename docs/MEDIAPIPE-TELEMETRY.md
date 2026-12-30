# MediaPipe reports usage to Google (measured 2026-11-26)

PixCull's face detector is MediaPipe's `FaceDetector` plus `FaceLandmarker`,
installed by `pip install "pixcull[face]"`. From mediapipe 0.10.35 the PyPI
wheel ships Google's Clearcut usage logger inside `libmediapipe`, and it sends
from the process that runs the detector. Nothing PixCull sets turns it off.

Upstream's position, from a maintainer on google-ai-edge/mediapipe#6291
(2026-07-06): telemetry is rolling out on every platform, there will be no
official API to disable it, input data is never sent, and the alternatives are
building the SDK from source or blocking the host. MediaPipe's terms of service
(last modified 2026-04-07) list what is collected: engagement, inference counts
and performance, app ID and "general characteristics" of the processed media,
and the host system and version.

## What was observed

All runs used synthetic frames (gradients and noise). No photograph was used.

Watching the local proxy's connection log, a process running PixCull's
`FaceDetector.analyze` in a loop opened two HTTPS connections to
`play.googleapis.com:443` exactly 60 s after the tasks were created, one per
task, each about 2.2 KB up and 5.5 KB down. `PoseLandmarker` behaves the same,
one connection. On macOS the request goes through NSURLSession, so it follows
the system proxy rather than `HTTPS_PROXY`.

The log line people notice comes after a successful send, not instead of one:

    Failed to send to clearcut: FAILED_PRECONDITION: Not valid for uploading until: <t>

`<t>` was 15 minutes after the send that had just completed (5.4 KB came
back on that connection). The uploader tries again roughly every minute and
refuses locally until then, which is the line above.

## What the request contains

The body was captured inside the process, before it reached the network
stack, with every outbound connection denied by `sandbox-exec`, so nothing
left the machine while it was recorded. It is an uncompressed protobuf `POST
https://play.googleapis.com/log`, User-Agent `proc_python MacOSX/<os
version>`, 214 bytes for the two face tasks. Decoded with the schema the
library itself embeds (`logs.proto.mediapipe.MediaPipeLogExtension`):

| field | value sent |
|---|---|
| platform | `MAC` |
| host environment, host version | `PYTHON`, the Python version (`3.12.12`) |
| app id, app version | empty |
| solution | `TASKS_FACEDETECTOR`, `TASKS_FACELANDMARKER` |
| events | session start (with init latency, ms); every 30 s an invocation report: call count, average and peak latency, elapsed time, dropped count |
| timestamps | each event's time and the request time, in ms |
| zwieback cookie | empty |

No pixels, no file names, no paths, no detection results. The schema has no
field for any of them. The network layer still gives Google the sender's IP
address and the fact that this machine runs MediaPipe, and the call counts say
roughly how many photographs went through the detector and when.

## When it fires, and why short runs looked clean

The first send is 60 s after a task is created, in that process. `pixcull
run` creates the tasks inside each worker on the first photograph. A worker
that finishes and exits inside a minute sends nothing, and exit does not flush.
Two `--vlm-mode off` runs of 60 and 120 synthetic frames with four workers
finished with each worker's face tasks alive 49-60 s, and sent nothing. At 240
frames (130 s) every worker outlived the timer: eight requests, two from each
worker, 60 s after its face tasks were created, each body carrying that
worker's detector and landmarker call counts. A real shoot keeps workers alive
far longer than that.

So the README's 32-photo offline measurement was right about that run for two
reasons, one of them luck: the run ended before the timer, and the probe
replaced Python's `socket`, which this request never touches.
`tests/test_runs_without_network.py` has the same blind spot by construction.

## What does not stop it

Python's side of the Tasks API hands the native library a `BaseOptions` struct
with a model path, a delegate, the host environment and version, and a CA
bundle path. Setting the host environment to unknown, or pointing the CA bundle
at a file that does not exist, changed nothing: the uploader built and sent the
same request. There is no environment variable for it in the wheel.

What does stop it is the network: a sandbox that denies outbound connections
(the detector keeps working and the uploader logs `Failed to send to
clearcut: INTERNAL`), or a block on `play.googleapis.com`.

## Versions

| mediapipe | uploader | source |
|---|---|---|
| 0.10.21 | absent | the reporter on #6291 (no connections or log lines) |
| 0.10.33 | absent | checked here on the macOS arm64 wheel, see below |
| 0.10.35 | present | measured here |
| 1.x | present | third-party scan; 1.0.1 also aborts on a headless Mac |

The 0.10.33 macOS wheel (sha256 `f8dd00af…`, matching PyPI) was checked
three ways. Its `libmediapipe.dylib` has none of the uploader's strings
(endpoint, `clearcut`, `playlog`, `GTMSessionFetcher`, `NSURLSession`) and
does not link CFNetwork or Security; the analytics proto definitions are
still compiled in, with nothing that sends them. Its `BaseOptions` has no CA
bundle field and the package does not depend on `certifi`, both of which
0.10.35 added for the uploader's TLS. And the tripwire passed with it.

PixCull's face output is the same on both. On the astronaut fixture and the
32 sample frames, every face metric to four decimals, every flag and every
box matched between 0.10.33 and 0.10.35.

The 240-frame `pixcull run --vlm-mode off` that sent eight requests on
0.10.35 sent none on 0.10.33, with each worker's face tasks alive 203-211 s
and the same Keep/Maybe/Cull counts. That run needs `PIXCULL_DETECTOR_CACHE=0`
to mean anything: with a warm cache the first attempt analysed 240 frames in
1.5 s, no detector ran, and "no requests" would have been true of anything.

The Linux and Windows 0.10.33 wheels were not downloaded here. The hermetic
CI lane installs the `[face]` extra on Linux and runs the scan, so a Linux
wheel with the uploader fails there. No lane runs Windows.

## Tests

`tests/test_face_detector_sends_nothing.py`. The scan reads the installed
native library for the uploader's endpoint and class names, on every platform,
in about a second. The tripwire runs PixCull's `FaceDetector` past the 60 s
timer under a macOS sandbox profile that kills the process on its first IP
connect, loopback included. Each has a control that fails if it could not have
seen anything. With 0.10.35 installed both fail, the tripwire at 55-60 s;
with 0.10.33 both pass, the tripwire after 75 s of detection.
