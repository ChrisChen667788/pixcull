# Local development record · 3.105–3.154

[Task and acceptance table](ROADMAP-v3.105-v3.154.md) · [Market evidence](COMPETITIVE-2026Q4.md)

## First block through 3.114

The original 3.88 charter's last item moved twice. The detached c8601a5
tree supplies the privacy changes, including attribution and measurement
notes in MEDIAPIPE-TELEMETRY.md. Local verification used MediaPipe 0.10.33.
No new claims about Linux, Windows, other wheels or replacement detectors.

The CLI already prints a LAN URL when listening on all interfaces. The
share dialog warns about local-only URLs and suppresses automatic copying.
LAN polling remains in use. Experimental WebRTC code remains disconnected.
Observers have no authority over scoring. No new plugin axes were activated.
Legacy licences need reissue before enabling quotas. The public verifier
is deliberately unprovisioned. No commercial signing keys were created.

Use `python scripts/measure_pose_signal.py --base LABEL_ROOT --model MODEL.task`
for the six-sheet study layout, or `--measurements TABLE.csv` for an earlier
feature capture. The caller supplies the model and private evaluation data.
All 756 images read. Of 323 person detections outside landscape, one shoot
had no culls and was omitted from AUC testing. Train on other shoots, fit
scaling on training data only. Outcome is cull versus other labels.

|held out|n|previous baseline / plus pose|rerun baseline / plus pose|pose alone|
|---|---:|---|---|---:|
|burst|17|.583 / .683|.583 / .650|.633|
|event|53|.758 / .674|.766 / .702|.410|
|portrait|32|.786 / .768|.786 / .768|.411|
|portrait 2|148|.686 / .606|.684 / .608|.533|

The saved measurement table and the fresh detector run give identical
rounded AUC with this script. The prior study's numbers differ slightly.
The cause has not been isolated. Three changes are negative and the sole
positive group has 17 frames. Pose is not a scoring input. No inference
about fashion or dance follows from this sample.

## Local review and delivery

Run against the output directory containing scores.csv. Use trusted run
directories. The metadata contains paths to originals. JSON and HTML include
names, decisions and client selections. Keep them private. No embeddings,
image pixels, client comments or original path columns are exported.
The delivery folder contains original files, including their original EXIF.

```sh
pixcull review RUN_DIR --out review.html
pixcull review RUN_DIR --issue client_conflict --out conflicts.csv
pixcull review RUN_DIR --threshold 0.5 --margin 0.05 --issue borderline --out border.json
pixcull review RUN_DIR --scope union --naming darktable --hashes --deep --strict --out baseline.json
pixcull review RUN_DIR --scope union --naming darktable --hashes --previous baseline.json --out changes.json
pixcull review RUN_DIR --scope union --naming darktable --deep --deliver NEW_FOLDER --out delivery.json
```

The default scope is keep. Client and union scopes block if a requested
frame is still marked maybe or cull. Resolve it in the review workspace.
Report filters do not change selection or totals. Differences need complete
JSON reports and compare content only where both have hashes. Set
`--max-bytes` for a byte ceiling. Blocking findings with strict or delivery
mode return 3 after writing the report. Invalid input returns 1. Output
names must be unused. Hashing reads full files. Deep verification covers
common raster formats only. Unsupported codecs remain explicitly unverified.
Copies include original photos only. No XMP or client notes are bundled.
A failed digest check prevents delivery. Filesystems without hard links
cannot publish reports or deliveries via this path.

Use `pixcull export RUN_DIR --naming darktable` for appended extensions.
Existing third-party darktable XML only receives missing rating/label
fields. Native application import, physical camera tethering, public issue
replies, package upload and repository publication are separate operations.
