# PixCull

**AI photo culling for working photographers.**
Six calibrated scoring axes · burst folding · style-aware personalization ·
Lightroom / Capture One round-trip. **Judged by MiniMax M3, with the local measurements handed to it as evidence — or fully on-device with `--vlm-mode off`.**

AI 摄影分拣:6 轴评分 · 连拍折叠 · 个性化学习 · Lr/C1 双向 round-trip。
MiniMax M3 云端判图,本机实测指标作为证据一并送入;`--vlm-mode off` 可全程不出网。

![PixCull results grid](https://raw.githubusercontent.com/ChrisChen667788/pixcull/main/docs/screenshots/01-results-grid.png)

> **Upgrade to 3.94.1: earlier releases lose a scoring axis on a new install.**
> Before 3.94.1 the aesthetic axis failed to load wherever setuptools was 82 or
> newer (setuptools 82, February 2026, removed a module one of PixCull's
> dependencies imports), and runs scored five of the six axes with only a
> warning in the log. torch has required a recent setuptools since 2.13 (July
> 2026), so every new installation since then was affected, every install from
> PyPI included. `pip install -U pixcull`, then re-run the shoots that matter:
> a `scores.csv` whose `laion_aes` column is empty or missing was scored without
> the aesthetic axis.

## Install

```bash
pip install pixcull
```

Faces, closed eyes and face blur are checked with MediaPipe, an optional
extra: `pip install 'pixcull[face]'`. Without it a run says so and the
other checks are unchanged.

On a Linux machine with no desktop (a server, a container), OpenCV also
needs two system libraries: `sudo apt-get install libgl1 libglib2.0-0`. A
Chinese, Japanese or Korean watermark or contact-sheet title also needs a font
with those characters: `sudo apt-get install fonts-wqy-microhei`.

Python 3.11–3.13. First run downloads the optional scoring models to
`~/.pixcull/models/`; the measurements they make run on-device and are
Apple-silicon accelerated. Whether the *judge* is local or cloud is a
separate question — see the last two bullets below.

**Upgrading from 3.53.1?** The dependency floor moved to numpy 2 and
torch 2.7, and five other things behave differently. [Read the upgrade notes first](https://github.com/ChrisChen667788/pixcull/blob/main/CHANGELOG.md#upgrading-from-3531--read-this-first).

## Quickstart

```bash
# score a folder of photos (JPG / RAW) — keep/maybe/cull + per-axis rubric
pixcull run /path/to/photos -o ./out

# write the decisions back as XMP sidecars for Lightroom / Capture One
# (sidecars land next to each original; -t collected gathers them instead)
pixcull export ./out

# score a video → temporal windows + reel candidates
pixcull video clip.mp4 -o ./out

# fold near-duplicates, build a contact sheet, learn your taste, …
pixcull --help
```

```bash
# open the review workspace in your browser (v2.31 — now packaged)
pixcull serve
```

The pip package ships the full scoring engine, the CLI **and** the
interactive review workspace: keyboard-first grid, ⌘K palette, per-axis
"why" explanations, n-way compare, maybe-resolution queue, XMP export.
`pixcull serve` stores runs under `~/.pixcull/runs` by default
(`--root` to change, `--host 0.0.0.0` to share on a trusted LAN).

![PixCull lightbox](https://raw.githubusercontent.com/ChrisChen667788/pixcull/main/docs/screenshots/03-lightbox.png)

## Highlights

- **Glass-box scoring** — every keep/cull carries a per-axis breakdown
  (technical / subject / composition / light / moment / aesthetic) and a
  plain-language "why", not just a number.
- **Learns your taste** — corrections feed a personal profile that tilts
  the axis weights and the keep/cull boundary toward your own calls.
  Measured on the author's own blind labels across five shoots, on a shoot
  it had not seen it agrees with them more often (67% to 74% of
  photographs), nearly all of it on the one shoot where they culled most
  frames, while keep-F1 falls from 0.743 to 0.716;
  `pixcull personalize learn` reports the held-out figure for your
  corrections, with cull recall beside it.
- **Burst & near-dup folding** — stacks collapse to the peak frame with a
  one-key compare.
- **Video too** — temporal scoring and reel-candidate detection with the
  same glass-box treatment. With the optional audio model
  (`pixcull models pull audio-tagger`, 16 MB) it also marks laughter,
  applause and music on the timeline; without it, it says it did not listen.
- **13 UI languages**, dark/light studio-neutral themes, WCAG-conscious.
- **You choose where it runs** — with a MiniMax key configured, cloud judging is the default and your photos are uploaded to MiniMax (it asks once, and declining keeps you on-device); with no key, a bare `pixcull run` never leaves the machine. `--vlm-mode off` forces the on-device path outright. No telemetry either way.
- **Cloud judging needs a funded MiniMax account.** It is their API and their bill, paid with your own key. Without balance the API returns 402 and PixCull falls back to the on-device rule stack, so nothing breaks; it just stops being the thing the first bullet describes. `pixcull m3 doctor` tells you which of those you are in, and distinguishes 'no balance' from 'bad key' — they look identical otherwise.

## Links

- [GitHub + full README](https://github.com/ChrisChen667788/pixcull)
- [Releases](https://github.com/ChrisChen667788/pixcull/releases)
- [ModelScope mirror](https://www.modelscope.cn/models/haozi667788/pixcull)

© Chris Chen · [MIT + NO CLAUDE (MITNC-1.0)](https://github.com/ChrisChen667788/pixcull/blob/main/LICENSE)

PixCull is source-available. Section 2 excludes Anthropic and related parties.
See [License scope](https://github.com/ChrisChen667788/pixcull/blob/main/LICENSE-SCOPE.md) for earlier versions and third-party materials.
