# PixCull

**AI photo culling and delivery checks for photographers** · [中文介绍](https://github.com/ChrisChen667788/pixcull#中文)

Group similar frames, inspect focus at 1:1 and carry your picks into Lightroom or Capture One. Before sending a job, check the finished folder against the client's latest choices.

![Two cover options in PixCull Studio, one blue and one at sunset](https://raw.githubusercontent.com/ChrisChen667788/pixcull/main/docs/video/studio/snowline/covers.jpg)

[Follow a real Studio session with 32 sample photos](https://github.com/ChrisChen667788/pixcull/blob/main/docs/video/studio/snowline/README.md). Screens show the **4.0.0.dev1 source preview**. The [v3.170.0 release](https://github.com/ChrisChen667788/pixcull/releases/tag/v3.170.0) checks filenames. Comparing a renamed export with the approved original requires the preview.

## Install

Use Python 3.11–3.13 in a virtual environment. The following installs the version available on PyPI. For the Studio walkthrough use the [Git checkout with sample photographs](https://github.com/ChrisChen667788/pixcull#try-the-sample-shoot).

```bash
pip install pixcull
```

Install `pip install 'pixcull[face]'` for face, closed-eye and face-blur checks. On headless Linux install `libgl1 libglib2.0-0` for OpenCV and `fonts-wqy-microhei` for Chinese, Japanese or Korean contact sheets. Some models need a download on first use.

## Quickstart

```bash
# Score a folder locally and review the output before writing sidecars.
pixcull run /path/to/photos -o ./out --vlm-mode off
pixcull serve
```

Back up existing sidecars before exporting. Run the following commands independently.

```bash
# Write XMP sidecars for Lightroom or Capture One.
pixcull export ./out

# Look for candidate moments in a video.
pixcull video clip.mp4 -o ./video-out

pixcull --help
```

## What to review

- **A close call.** Inspect technical quality, subject, composition, light, moment and aesthetics. Compare the burst candidates before choosing.
- **Personal preferences.** Use your own corrections and check the result on a held-out shoot with `pixcull personalize learn`. [Evaluation notes](https://github.com/ChrisChen667788/pixcull/blob/main/docs/JUDGING.md)
- **A print.** Hold M in the Studio editor to compare your recipe with the original. [See the monochrome JPEG from the preview](https://raw.githubusercontent.com/ChrisChen667788/pixcull/main/docs/video/studio/snowline/lake-export.jpg).
- **Video.** With the optional audio model (`pixcull models pull audio-tagger`) the timeline can mark laughter, applause and music. Without the model, audio tagging is unavailable.

## Portraits and video

[Check the face and exposure](https://raw.githubusercontent.com/ChrisChen667788/pixcull/main/docs/video/studio/portrait/face-check.png) in v3.170.0. In the source preview, compare the same skin detail [before](https://raw.githubusercontent.com/ChrisChen667788/pixcull/main/docs/video/studio/portrait/skin-off.png) and [after](https://raw.githubusercontent.com/ChrisChen667788/pixcull/main/docs/video/studio/portrait/skin-on.png) a local adjustment. The portrait is the NASA astronaut sample from `scikit-image`.

The classic player previews the same frame [in colour](https://raw.githubusercontent.com/ChrisChen667788/pixcull/main/docs/screenshots/18-video-review.png) and [in black and white](https://raw.githubusercontent.com/ChrisChen667788/pixcull/main/docs/screenshots/19-video-grade.png). [Mixed timeline](https://raw.githubusercontent.com/ChrisChen667788/pixcull/main/docs/screenshots/23-video-timeline.png) · [Transcript editor](https://raw.githubusercontent.com/ChrisChen667788/pixcull/main/docs/screenshots/24-transcript-edit.png)

## Privacy and upgrades

For local scoring use `--vlm-mode off`. With a configured MiniMax key and recorded consent, subsequent runs can send photos to MiniMax and incur charges. macOS can also read a saved key from Keychain. Use `pixcull m3 consent --revoke` to withdraw consent.

Upgrading an older environment? If `laion_aes` is empty or missing in `scores.csv` from a run before 3.94.1, check the [upgrade notes](https://github.com/ChrisChen667788/pixcull/blob/main/CHANGELOG.md) before rescoring.

[GitHub](https://github.com/ChrisChen667788/pixcull) · [Releases](https://github.com/ChrisChen667788/pixcull/releases) · [ModelScope](https://www.modelscope.cn/models/haozi667788/pixcull) · MIT © Chris Chen
