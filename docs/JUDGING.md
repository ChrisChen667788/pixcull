# Checking the model against your own decisions

[Back to PixCull](../README.md) · [中文](JUDGING.zh-CN.md)

Historical evaluation notes. The cloud evaluation commands below send photographs and can incur charges. Use only approved material. The [Studio sample shoot](video/studio/snowline/README.md) needs no cloud judge.

## Disagreement review — how you find out whether the model is right

A model that disagrees with your rules is either smarter than them or
worse than them, and **nothing in a test suite can tell you which.** Only
you can, by looking at the frames.

`pixcull m3 review` builds a page of exactly the frames where that
question is live, and it exists because the alternative failed. This
project had a 608-row label set that had been reviewed and endorsed —
and was therefore *byte-identical to the rule stack's own output*. The
rule scored a perfect 1.000 against its own answers, any model that
differed was guaranteed to look worse, and the comparison was worthless.
Ten minutes on 18 photographs produced the first labels that could
separate the two systems.

```bash
# 1. score a labelled set with the cloud judge
pixcull m3 eval --labels labels.csv --scores run/scores.csv

# 2. build a review page from the disagreements (free — cache only) and
#    serve it at http://127.0.0.1:8731/ — judge each frame, 保存结果
pixcull m3 review --labels labels.csv --scores run/scores.csv \
                  --out ~/review.html

# 3. re-open a page you built earlier
pixcull m3 open ~/review.html

# 4. feed your verdicts back; they override the label sheet.
#    Repeatable — pass one --review per review pass and they merge.
pixcull m3 eval --labels labels.csv --scores run/scores.csv \
                --review ~/pass-1.json --review ~/pass-2.json
```

The page is **served over loopback rather than opened as a file**. On a
`file://` origin a browser blocks the blob download the save button
uses and restricts `localStorage` — silently, both of them, so the
sheet looks alive while recording nothing. The port is fixed because
`localStorage` is keyed by origin: an ephemeral one would show an empty
sheet to a reviewer who had already judged half of it.

Each card shows the photograph, what each system decided, **which
hard-cull flag was overturned**, the model's own reasoning, and its six
axis scores. Two buttons. No scale to calibrate — a reviewer thinking
about a 1–5 rubric has stopped looking at the picture.

Three properties that are not incidental:

- **Review works offline.** The local HTML file includes thumbnails. Keep it private. Generating cloud scores in the earlier step sends photos to the provider.
- **Your verdicts are written to disk**, and mirrored to `localStorage`
  on every click. A closed tab does not cost you the pass you already
  did. (The first version only offered "copy to clipboard". That was
  wrong: ten minutes of a photographer's judgement is the scarcest input
  this system has.)
- **Building the page never spends money.** It reads cached verdicts
  only; a frame the model has not judged is skipped rather than billed.

The same page shape works for any A-vs-B question over images — it takes
a list of `{photo, what A said, what B said, why}` — so a future
comparison between rule versions, or between two models, reuses it
rather than reinventing it.

![The review sheet — three frames where MiniMax M3 and the rule stack
disagreed, each with the model's own reasoning and its six axis scores;
two already judged, one still open](screenshots/24-review-sheet.png)

<details>
<summary>What the blind review found · three passes and their limits</summary>

### What it found

Three passes, and the third one is the only one that can be trusted.

**Passes 1–2 (51 frames) sampled where the two systems disagreed.** That
measures the rule stack only on rows it is already arguing about, so it
flatters whichever side you point it at. It did establish one thing by
direction: M3 was right on 7 of 7 frames it promoted out of a cull, and
on 8 of 19 it wanted to cull from a keep — reliable at rescuing,
unreliable at condemning.

**Pass 3 was blind.** 150 frames from an untouched card, labelled with
the photograph, a serial number and two buttons on screen and nothing
else — then scored, in that order, so the labels cannot echo any system.
The photographer marked 10 for deletion:

| on the 10 frames the photographer would delete | found |
|---|---|
| the rule stack | **2** |
| `vlm_authority=primary` | 1 |
| `vlm_authority=rescue` | 0 |

Both authority modes' macro-F1 deltas have 95% confidence intervals
spanning zero. The rule stack also culls **53 of 150 while the
photographer culls 10** — over-culling by 5.3x.

**Update (v2.64, 394 blind frames).** The 150-frame version of this
section said the job was not solved by anyone. At 2.6x the sample, with
what `maybe` means finally measured rather than assumed, the picture
changed:

| on 493 blind frames | destroys keepers | finds your culls |
|---|---|---|
| rule stack | **157 / 450** | 7 / 43 |
| `rescue` | 26 / 450 | 3 / 43 |
| `primary` | **20 / 450** | **11 / 43** |

`primary` destroys 87% fewer keepers AND finds 57% more of the frames
the photographer wanted deleted. On the first 394 it was a trade — one
cull given up for 111 photographs saved. Adding 100 stratified frames
reversed even that: it now wins on both axes.

macro-F1 +28.9 points, 95% CI [+14.7, +41.9].

The second batch is 100 frames rather than 1000. Stratifying on the
local `score_final` (its low band carries 2.4x the cull rate) and
weighting each row by stratum population / stratum sampled yields
roughly twice the information per frame labelled, at a fifth of the
scoring cost. 400 simulations confirm the weighting recovers the true
rate.

The rule stack auto-deletes 131 frames of which 126 are keepers — a 96%
error rate on the one action that cannot be undone. `primary` cuts that
to 15, finds one fewer cull, and asks for 195 second looks. Macro-F1
+14.6 points, 95% CI [+6.8, +23.1].

**`vlm_authority` now ships `primary`.** Whether the judge runs at all is
decided from your machine (see *What a default run actually does* below);
this is what it may do once it runs.

Two blind passes established what `maybe` means, because the metric had
been guessing: on frames the photographer kept, 58 of 60 `maybe`s were
"worth another look after a crop" (97%); on frames they culled, 13 of
16 were genuine misses (81%). The old scoring counted every `maybe` as
a miss and, on these 394 frames, that penalised `primary` for 179
correct answers — enough to rank it LAST of three modes.

**The trade is real and it is yours to accept**: 111 photographs saved
from deletion, one cull missed, 164 more frames to glance at. If you
would rather the tool delete confidently and lose keepers, `--vlm-mode
off` restores the rule stack alone.

**Update (v2.67): what the evidence block is worth.** Before the judge
looks at the photograph it is handed a block of local detector numbers.
That design shipped in v2.48 and had never once been tested. Four arms
over the same 493 blind frames, identical but for the evidence sent:

| evidence sent with the image | macro-F1 | destroys keepers | finds culls |
|---|---|---|---|
| technical — sharpness, clipping, faces, burst (ships) | **0.695** | **21** | **28** |
| composition — thirds, lead room, figure/ground, balance, … | 0.666 | 40 | 29 |
| both | 0.525 | 34 | 7 |
| nothing at all — the control nobody had run | 0.544 | 12 | 7 |

Paired bootstrap against the shipped arm: `both` −17.0 [−30.8, −1.5] and
sending nothing −15.1 [−28.9, −0.4] are significantly worse.
`composition` −2.9 [−9.3, +3.3] is not separable on macro-F1 — and is
refused anyway, because it destroys 40 keepers against 21 to find one
more cull. macro-F1 is symmetric; a photographer is not.

Three things follow. **The evidence block earns its place** — sending
nothing costs 15.1 points with the interval clear of zero, which is the
first evidence that v2.48's design does anything at all. **More evidence
is not better evidence** — `both` is worse than either half and worse
than sending nothing, and not by going timid: it still culls 5.5% of
frames and tracks the shipped arm 69% of the time, but its cull
precision collapses from 0.58 to 0.17. Twelve numeric fields make a
confidently wrong judge, not a better-informed one. And **a
population-level discriminator is not a per-frame signal** — composition
separates this photographer's culls by −0.82σ, yet handing the judge
those same numbers makes every individual call worse.

Nothing shipped differently. What changed is that the default is no
longer a guess, and a test now fails if the shipped arm and the recorded
winner drift apart. Full result, and the two harness mistakes that
nearly buried it: [docs/EVIDENCE-AB-RESULT.md](EVIDENCE-AB-RESULT.md).

---

**Original (150 frames):** the headline job is not solved, by the rules
or by the model.

</details>

### What a default run actually does

Stated precisely, because two earlier versions of this paragraph were
wrong in the direction that matters. `pixcull run` resolves the judge
from your machine, not from a fixed default:

| your machine | a bare `pixcull run` |
|---|---|
| no MiniMax key | **on-device only, nothing is sent** |
| key, consent never given | prompts once; declining, or any non-interactive run, stays on-device |
| key **and** consent recorded | **uploads** — the run prints that it is doing so |

> **Unsetting `MINIMAX_API_KEY` is not enough to force a local run.** On
> macOS the key is also looked up in the keychain, because that is where
> the app stores it so a GUI launch with no shell environment can still
> find it. `env -u MINIMAX_API_KEY pixcull run …` will still go to the
> cloud if a keychain entry exists and consent was given once before.
> **`--vlm-mode off` is the switch that holds**, and since v3.69
> `PIXCULL_VLM_MODE=off` is the same switch, for scripts and CI. The
> line the run prints before it starts — "Judging with MiniMax M3 —
> photos are uploaded" — is the thing to read.

So a key plus one recorded consent is enough for photos to leave the
machine on every subsequent run. `pixcull m3 consent --revoke` undoes
it; `--vlm-mode off` overrides per run.

**Authority is a separate switch, and it ships `primary`:** when the judge
runs, it may overrule the rule stack either way. Two settings give it less:

```bash
pixcull run shoot/ --vlm-mode minimax --vlm-authority rescue   # may only overturn a hard cull
pixcull run shoot/ --vlm-mode minimax --vlm-authority off      # scores and explains; the rule stack decides
```

From v2.58 to v2.64 it shipped `off`, after a 150-frame blind pass in which
the judge found 1 of the photographer's 10 culls, an interval spanning
zero. The 394 blind frames above are why it is `primary` again: the rule
stack deletes 126 keepers there, `primary` 15.

Two things fall out of that 150-frame pass, both uncomfortable:

* **The detector flags do not predict this photographer's culls.**
  Against a 6.7% baseline: `no_clear_subject` 6.0% (0.9x — worse than
  chance), `severely_underexposed` 0%, `severely_blurry` 0%. Frames
  carrying **no flag at all** are the most-culled group, at 8.3%.
* **The culled frames are not defective.** They are sharper than
  average, pass technical checks more often, and none are in a burst.
  The one discriminator is composition. This photographer deletes
  editorially weak pictures — which is what a detector cannot see and
  what the model was supposed to be for.

### Fit the boundary to your eye — `pixcull calibrate`

The rule stack ships one keep/cull threshold for everybody. On the
blind pass it culled 53 of 150 frames where the photographer culled 10.

```bash
pixcull m3 label --folder shoot/ --limit 150        # blind, free
pixcull run shoot/ --output run/ --vlm-mode off
pixcull calibrate --labels ~/Downloads/blind-review.json \
                  --scores run/scores.csv            # reports; --write saves
```

It reports before it writes, because a profile changes every future
run. On the first real calibration the report was **negative and
useful**: a -0.080 shift moved 26 decisions and changed neither the
over-culling nor the recall, because every one of those 53 culls fires
on a hard flag and a score shift cannot reach a flag.

So it names the lever instead of stopping there:

```
The threshold cannot help here. All 53 of the rule's culls fire on hard flags.
flags that fire often and predict your culls poorly (baseline 6.7%):
    no_clear_subject   fired 84, of those you culled 5  (6.0%, 0.9x)
```

Where the evidence supports it, the command proposes per-scene
exemptions — `(flag, scene)`, because `no_clear_subject` is meaningless
for a landscape and load-bearing for a portrait. Proposals need at
least 8 firings in that scene: one shoot is a fact about one shoot.
Accepted exemptions live in your profile, never in the shipped
defaults, and can only ever widen tolerance — the worst a wrong profile
can do is keep a frame, never destroy one.

Labelling is keyboard-driven: <kbd>K</kbd> keeps, <kbd>X</kbd> culls,
<kbd>U</kbd> undoes the last one, <kbd>S</kbd> saves. It resumes where
you left off, because a properly powered pass is ~1250 frames.

<details>
<summary>How the evaluation set was built and how to reproduce the comparison</summary>

### The dataset, by provenance

1102 photographs from the owner's own library have entered this
measurement. They are not equally useful, and the difference is the
whole story of this repository:

| provenance | frames | usable as ground truth |
|---|---|---|
| **blind** — judged before anything was scored | **494** | **yes** |
| review — judged with a system verdict on screen | 103 | direction only (selection bias) |
| circular — label *is* the rule stack's decision | 305 | no |
| circular — label *is* the pipeline's output | 200 | no |

Half of it is unusable, and every one of those 505 frames looked like a
dataset until someone checked. The blind pass is the only tier that can
rank two systems, and the photographer re-judged 150 of its frames a
second time with **zero disagreements**, so its label noise is close to
nil.

Machine side: 408 frames scored by MiniMax M3, 1002 through the local
pipeline (72 detector columns each).

### How to reproduce this on your own library

```bash
pixcull m3 label --folder /path/to/shoot --limit 150   # blind, free
pixcull run /path/to/shoot --output run/ --vlm-mode off
pixcull m3 eval --labels ~/Downloads/blind-review.json --scores run/scores.csv
```

The eval refuses to rank a sample that cannot support a ranking: labels
copied from the rule stack, a sample with no `cull` ground truth, an
authority mode that never fired, or an interval that spans zero each
produce a named refusal instead of a number.

</details>

## Acknowledgements

**[MiniMax M3](https://www.minimaxi.com/)** is the vision judge behind
every cloud measurement in this repository. The evaluation here is
often unflattering to it — that is the point of an evaluation — and it
is worth being explicit that the model made the measurement possible at
all: 800+ scored frames, a reasoning model whose
`<think>` output is what let the six-axis rubric be checked rather than
trusted, and an API that never once returned a malformed verdict in the
whole campaign.

Where the numbers say the rule stack wins, they say so about a
photographer with a 7% cull rate on coastal and documentary work. They
are not a verdict on the model in general, and this report will keep
saying whatever the next blind pass says.

Also gratefully used: OpenAI CLIP, U²-Net (rembg), InsightFace,
MediaPipe, pyiqa, FunASR/Paraformer, and PySceneDetect.
