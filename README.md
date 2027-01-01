<a id="pixcull-ai-photo-culling-for-professional-photographers"></a>

# PixCull

**AI culling & delivery checks for photographers**

[简体中文](#中文) · [Portraits](#portraits) · [Video](#video) · [Try the sample shoot](#try-the-sample-shoot) · [Download v3.170.0](https://github.com/ChrisChen667788/pixcull/releases/tag/v3.170.0) · [ModelScope](https://www.modelscope.cn/models/haozi667788/pixcull)

**The client picked the sunset. Which of these two photos is in `Cover.jpg`?**

<img src="docs/video/studio/snowline/covers.jpg" width="100%" alt="PixCull Studio comparing two cover options. A shows sunlit hills below blue clouds. B catches the last orange light on a snow peak." />

*Two frames from the [32-photo sample shoot](samples/input). These two frames are shown in the [4.0.0.dev1 source preview](#development-preview) on macOS. The interface is in Simplified Chinese.*

<p align="center">
  <a href="https://github.com/ChrisChen667788/pixcull/actions/workflows/tests.yml"><img alt="tests" src="https://img.shields.io/github/actions/workflow/status/ChrisChen667788/pixcull/tests.yml?branch=main&label=tests&style=flat-square" /></a>
  <a href="./LICENSE"><img alt="MIT License" src="https://img.shields.io/badge/license-MIT-blue.svg?style=flat-square" /></a>
  <img alt="Python" src="https://img.shields.io/badge/python-3.11%20%7C%203.12%20%7C%203.13-3776AB.svg?style=flat-square&logo=python&logoColor=white" />
  <img alt="Platform" src="https://img.shields.io/badge/macOS-Apple%20Silicon-000.svg?style=flat-square&logo=apple" />
  <a href="https://github.com/ChrisChen667788/pixcull/releases/latest"><img alt="latest release" src="https://img.shields.io/github/v/release/ChrisChen667788/pixcull?style=flat-square&color=dcb87e" /></a>
</p>

## Watch a selection in 31 seconds

[**Watch the full cut**](docs/video/studio/field-notes/studio.mp4) · [19 full-size screenshots](docs/video/studio/field-notes/README.md) · [Local speech timings](docs/video/studio/field-notes/README.md#timing)

[![Comparing four mountain photographs at the same zoom in PixCull Studio](docs/video/studio/field-notes/peaks.gif)](docs/video/studio/field-notes/compare.mp4)

| [00:00 · Compare four peaks](docs/video/studio/field-notes/compare.mp4) | [00:07 · Pick the moving vehicle](docs/video/studio/field-notes/point.mp4) | [00:18 · Try black and white](docs/video/studio/field-notes/recipe.mp4) |
| --- | --- | --- |
| Check the ridge at the same scale. | Type “the one on the right” and verify the target. | Inspect the other frames before syncing. |

These silent clips use the sample shoot and are edited for pace. [Try the same steps locally](docs/CONTINUOUS-DEVELOPMENT.md).

## From contact sheet to cover

In Studio you can group similar shots, check focus at the same scale and keep your own picks. For this layout, [nine frames](docs/video/studio/snowline/nine.jpg) were marked by hand. A leaves room for the hills. B brings the summit forward. For this example the client chose **B · 3J0A7615.jpg**.

Select B and try **清晰风景**. Hold **M** to see the original. The preset adds contrast, saturation and sharpening. The orange light was already there.

<img src="docs/video/studio/snowline/sunset.jpg" width="100%" alt="The sunset frame in Studio with the landscape preset selected, the filmstrip and the recipe controls visible." />

### Before you deliver

The delivery folder contains exactly one file named `Cover.jpg`. In the left panel it contains A. Studio shows the approved original beside the proposed cover. **Check the picture before confirming the match.**

| Wrong photograph | Corrected copy, awaiting confirmation |
| --- | --- |
| ![Approved sunset beside the blue mountain in Cover.jpg](docs/video/studio/snowline/wrong-cover.jpg) | ![The approved sunset and the replacement now match, with identical digest prefixes](docs/video/studio/snowline/correct-cover.jpg) |

After replacing the copy and confirming the match, the [same list showed zero open items](docs/video/studio/snowline/checked.jpg). Nothing was sent. **v3.170.0 checks filenames** against picks and cancellations. The side-by-side content check above needs the source preview.

[Replay the cover mix-up](docs/video/studio/snowline/README.md) · [Try the stable filename check](docs/video/studio/README.md)

### A print for the inside spread

The colour version holds the cool blue of the lake. Switch to monochrome to see how much the foreground rocks draw the eye away from the peaks.

| Original · hold M | Black & white film · release M |
| --- | --- |
| ![Blue lake with a cloud bank over distant snow peaks](docs/video/studio/snowline/lake-original.jpg) | ![The same frame with the black and white film recipe in Studio](docs/video/studio/snowline/lake-film.jpg) |

[Open the actual 1600 × 1067 JPEG export](docs/video/studio/snowline/lake-export.jpg) · [Inspect the source](samples/input/3J0A7788.jpg)

<details>
<summary>Wildlife · check an eye at 100% before sharpening the whole frame</summary>

One manually drawn mask covers the middle bird’s eye and beak. Toggle the detail layer while keeping the same 192 × 192 pixel patch in view. Watch the edge of the eyelid and the texture around the beak.

| [Layer off](docs/video/studio/snowline/eye-before.jpg) | [Layer on](docs/video/studio/snowline/eye.jpg) |
| --- | --- |
| ![Eye detail layer disabled](docs/video/studio/snowline/eye-before.jpg) | ![Eye detail layer enabled with the same area under the loupe](docs/video/studio/snowline/eye.jpg) |

</details>

<a id="portraits"></a>

### Portraits · check the face, then the retouch

The inspector found no blink or face blur. The frame still triggered a shadow clipping warning. Check the face before rejecting the photograph.

| [Face and exposure checks · v3.170.0](docs/video/studio/portrait/face-check.png) | [Local skin adjustment · 4.0.0.dev1](docs/video/studio/portrait/skin-on.png) |
| --- | --- |
| ![Face selected in Studio, with clear eyes and a shadow clipping warning](docs/video/studio/portrait/face-check.png) | ![A hand-drawn skin adjustment with a 192 × 192 pixel detail view](docs/video/studio/portrait/skin-on.png) |

Inspect the same 100% crop with the [layer off](docs/video/studio/portrait/skin-off.png) and [layer on](docs/video/studio/portrait/skin-on.png). The effect is subtle. The two screenshots above show different tools. Both use the public NASA portrait of Eileen Collins from `scikit-image`.

<a id="video"></a>

### Video · preview a grade on the same frame

In the classic player, the red hat is easy to pick out against the snow. Switch to the black-and-white LUT and watch the hat and trees in the main frame and the candidate strip. Both images show previews.

| [Original colour](docs/screenshots/18-video-review.png) | [Black-and-white preview](docs/screenshots/19-video-grade.png) |
| --- | --- |
| ![Snow scene in colour with the candidate strip and temporal score](docs/screenshots/18-video-review.png) | ![Same frame and candidate thumbnails with the monochrome LUT applied](docs/screenshots/19-video-grade.png) |

<details>
<summary>Photo and video timeline · edit by transcript</summary>

![Photo strips and two video cards in capture order](docs/screenshots/23-video-timeline.png)

Choose a moment on the timeline. In the transcript editor, cut a line or a few words and check the remaining duration before exporting the edit list.

![A real clip with a cut line, a word selection and the EDL export control](docs/screenshots/24-transcript-edit.png)

The [clip builder](scripts/brand/make_demo_clip.py) prepares the footage. Automatic face masking can miss a face. New captures require manual review of every visible frame and an entry in [demo-clip-frames.tsv](docs/demo-clip-frames.tsv).

</details>

<a id="quick-start"></a>

## Try the sample shoot

Use Python 3.11–3.13 on macOS or Linux. The commands below use the **stable release**. To reproduce the screenshots, replace `--branch v3.170.0` with `--branch main` in a separate checkout. Installation and first-time model downloads need a connection.

```bash
git clone --depth 1 --branch v3.170.0 https://github.com/ChrisChen667788/pixcull.git
cd pixcull
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install ".[face]"
python -m pixcull serve --no-open
```

1. Open [Studio](http://127.0.0.1:8770/studio). If the port changes, append `/studio` to the address printed in the terminal.
2. Choose **打开本机目录** and enter the absolute path to `samples/input`. Use **开始挑图** to request nine suggestions or use **1 / 2 / 3** for keep, maybe and cull.
3. Select frames 021 and 023 with Cmd-click or Ctrl-click. Choose **比片**, then press **Z** to inspect both at 1:1. Use **Esc** to return.
4. Keep editing in Studio or export XMP ratings and labels for Lightroom or Capture One. For darktable, back up sidecars first and use `pixcull export RUN_DIR --naming darktable`.

On headless Linux, install `libgl1 libglib2.0-0` for OpenCV and `fonts-wqy-microhei` for Chinese, Japanese or Korean watermarks and contact sheets. For the classic upload page open `/?classic=1`.

## Development preview

**4.0.0.dev1** adds the original-to-export review shown above, local masks and a preview before syncing adjustments. [Personal model setup](docs/STUDIO-MODELS.md) is optional. Independent blind reviews, physical multi-camera trials and native duplex speech tests remain open.

- **Protect the brief.** Review conditional publication requests in Chinese, English or Japanese before counting a photo as delivered. [See the original wording](docs/video/studio/field-notes/21-clarify.jpg) and [the restriction](docs/video/studio/field-notes/22-assign.jpg).
- **Check the second copy.** Flag interrupted JPEG transfers and ambiguous duplicates across two card inventories. Review remaining people in group shots one by one.
- **Spend less time waiting for a first command.** Median first Chinese decode fell from **3.503 s to 1.539 s** across six paired synthetic replays on an M1 Max. The separate capture-to-preview median was **5.276 s** without preloading (three runs). [Method and limits](docs/video/studio/field-notes/README.md#timing).

[Preview setup](docs/CONTINUOUS-DEVELOPMENT.md) · [Editing and delivery](docs/STUDIO-v3.175.md) · [Roadmap](docs/ROADMAP-200.md)

## What's new

**v3.170** — Compare two to four frames at once, combine picks with quality flags and save a recipe as a new file. [Studio](docs/STUDIO-v3.170.md) also checks the finished folder against confirmed and cancelled filenames.

**v3.154** — See client choices that conflict with your final selection first. Run `pixcull review RUN_DIR --out review.html` to make a searchable offline report. Keep it private because it includes filenames.

**v2.94** — [Blind labelling](docs/JUDGING.md) lets you make your own choices before seeing the scores. Use the disagreements to decide what deserves a second look.

**v2.87** — Share a client proof sheet so favourites can come back to the photographer for review.

Earlier releases are in [the changelog](CHANGELOG.md), including upgrade notes and fixes.

## Security and privacy

The walkthrough works without a cloud key. Keep the server on `127.0.0.1`. For local scoring, run `pixcull run /path/to/shoot --vlm-mode off`. With a MiniMax key and recorded consent, a later run can upload photos. macOS can also read the key from Keychain. Clearing the environment variable alone is insufficient.

When the cloud judge runs, `vlm_authority` defaults to `primary` and can change either verdict. Use `pixcull m3 consent --revoke` to withdraw saved consent. [Data handling](SECURITY.md) · [Offline setup and evaluation](docs/JUDGING.md) · [Face detector upgrade](docs/MEDIAPIPE-TELEMETRY.md)

## What you get today

<details>
<summary>Explore the scoring, review, export and video tools</summary>

<div align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)"
            srcset="docs/brand/pixcull-hero-dark.svg" />
    <source media="(prefers-color-scheme: light)"
            srcset="docs/brand/pixcull-hero-light.svg" />
    <img src="docs/brand/pixcull-hero-dark.svg"
         alt="6 real frames laid out as a strip, five of them desaturated and dimmed. The 4th stands proud at full colour inside amber crop brackets, carrying a green badge reading 保留 0.84. The frame beside it is the same view five seconds later, scored 0.76, tied to it by a line — the choice this tool exists to make and to explain."
         width="100%" />
  </picture>
</div>

The scored strip above comes from the bundled sample run. Two mountain photographs taken five seconds apart can serve different purposes in a spread.

1. **Six-axis scores.** Review technique, subject, composition, light, moment and aesthetics. The per-axis models learned mainly from rule-generated labels.
2. **Per-genre verticals.** Landscape, wildlife, birds, wedding, travel, cosplay, kids, pets, events and sports.
   These 10 verticals adjust thresholds and tolerances. Personal weighting comes from your own
   corrections. Set `PIXCULL_VERTICAL_AXIS_PRIOR=1` to start with suggested genre weights until enough corrections are available.
3. **Advice.** Read the reasons behind a verdict, strengths, weaknesses and suggestions.
4. **Face groups.** Cluster faces locally and manage a library across shoots.
5. **Location groups.** Use available GPS data to find frames made near one another.
6. **Burst ranking.** Review the suggested peak while keeping the other frames available.
7. **Cull reasons.** Record issues such as missed focus or duplicates and filter by them.
8. **Similar frames.** Review up to five neighbours and pin candidates for comparison.
9. **A/B view.** Select a pair and zoom both frames together.
10. **Focus check.** Pan across a higher-resolution view at 1:1.
11. **Exports.** Write XMP ratings and labels, create IPTC captions or package an HTML gallery.
12. **iOS companion.** Build the Swift source in `mobile/PixCullCompanion` with Xcode.
13. **Tethering.** Watch an editor’s capture folder. Partial scores survive interruption.
14. **Folder sync.** Mirror selected settings between computers through a shared folder.
15. **Personal review queue.** Label borderline decisions first. [Measure the trade-offs](docs/JUDGING.md) on a held-out shoot.
16. **Team profiles.** Separate individual preferences and share genre settings.
17. **Video review.** Locate candidate moments and use the optional `shots` extra to split at shot boundaries.
18. **Text-based editing.** With optional transcription dependencies, export subtitles or make a rough cut and export an EDL.

[Feature inventory](docs/README-CLAIMS.md) · [Classic interface guide](docs/USER-GUIDE.md) · [Review evidence](docs/JUDGING.md) · [Architecture](docs/ARCHITECTURE.md)

</details>

<details>
<summary>Watch the short films · English and 中文</summary>

<p align="center">
  <a href="https://cdn.jsdelivr.net/gh/ChrisChen667788/pixcull@main/docs/video/one-print/EN.mp4"><img src="docs/video/one-print/EN.jpg" alt="Only one print. Can PixCull learn your eye?" width="100%" /></a><br/>
  <b>Only one print. Can PixCull learn your eye?</b><br/>
  <a href="https://cdn.jsdelivr.net/gh/ChrisChen667788/pixcull@main/docs/video/one-print/EN.mp4">60s · English subtitles</a> · <a href="https://cdn.jsdelivr.net/gh/ChrisChen667788/pixcull@main/docs/video/one-print/CN.mp4">中文放映版</a><br/>
  <a href="https://github.com/ChrisChen667788/pixcull/raw/main/docs/video/one-print/EN-1080p.mp4">1080p</a> · <a href="https://github.com/ChrisChen667788/pixcull/raw/main/docs/video/one-print/Vertical.mp4">Vertical</a> · <a href="docs/video/one-print/README.md">Press kit</a><br/>
  <sub>Five reference photos. Two new pairs. PixCull V1 style matching. Mandarin audio.</sub>
</p>

The story in *Only One Print* is fictional. The scores use five reference photographs. The 30-second film below illustrates the workflow.

https://github.com/user-attachments/assets/69eddc6b-24d3-406a-ace5-2ed3a5b44e67

[Play the 30-second film](https://cdn.jsdelivr.net/gh/ChrisChen667788/pixcull@main/docs/video/pixcull-30s.mp4) · [Film notes](docs/video/README.md)

</details>

[Contributing](CONTRIBUTING.md) · [MIT license](LICENSE) · [@ChrisChen667788](https://github.com/ChrisChen667788)

---

<a id="中文"></a>

## 摄影师的 AI 选片与交付核对工作台

[下载 v3.170.0](https://github.com/ChrisChen667788/pixcull/releases/tag/v3.170.0) · [人像](#人像) · [视频](#视频) · [快速开始](#快速开始) · [工作台操作指南](docs/STUDIO-v3.170.md) · [English](#pixcull-ai-photo-culling-for-professional-photographers)

**客户选了晚霞那张。交付目录里的 `Cover.jpg`，对应的是哪一张？**

![工作台同步比片。左侧 A 是蓝色云层下的金色山坡，右侧 B 是晚霞照亮的雪峰。](docs/video/studio/snowline/covers.jpg)

*以下画面来自 4.0.0.dev1 源码预览版，使用 [32 张公开样片](samples/input) 在 macOS 本机截取。正式版 v3.170.0 支持比片和文件名核对，原片与成品的画面对照需要预览版。*

### 31 秒看完一次选片

[**观看完整实录**](docs/video/studio/field-notes/studio.mp4) · [19 张实机截图](docs/video/studio/field-notes/README.md) · [语音实测数据](docs/video/studio/field-notes/README.md#timing)

[![四张候选同步放大，检查云和雪线交界](docs/video/studio/field-notes/peaks.gif)](docs/video/studio/field-notes/compare.mp4)

| [00:00 · 四图比片](docs/video/studio/field-notes/compare.mp4) | [00:07 · 指定右图](docs/video/studio/field-notes/point.mp4) | [00:18 · 黑白试色](docs/video/studio/field-notes/recipe.mp4) |
| --- | --- | --- |
| 同倍率看雪峰边缘 | 看公路上挪了位置的车，输入指令后核对照片 | 同步前先看另外几张会变成什么样 |

视频使用公开样片，已剪去等待时间。试着从[两张全景](docs/video/studio/field-notes/05-desert.jpg)里找到车辆，再[放大核对](docs/video/studio/field-notes/06-desert-crop.jpg)。

### 从九张候选里选一张封面

把拍得相近的照片放在一起，按 **Z** 同步放大检查细节。左边能看清山坡上的光影，适合做跨页。右边把视线收在山尖，更适合这次的封面。从[手选的九张照片](docs/video/studio/snowline/nine.jpg)中选出这两张，假设客户确认的是 B。

在「精修预览」里点「清晰风景」，再按住 **M** 看原片。晚霞是拍摄时的光线，配方调整了对比度、饱和度和锐度。

![打开晚霞雪峰的精修预览，右侧展示清晰风景配方和各项参数。](docs/video/studio/snowline/sunset.jpg)

### 名字对了，照片也对吗？

把 `3J0A7615.jpg` 登记为封面，再故意把 A 的副本命名为 `Cover.jpg`。打开「独立核对成品」，填入原片目录和文件名映射，点「查看三联」。左边是客户确认的原片，右边是准备发出的文件。

| 放错副本 | 换回晚霞，等待人工确认 |
| --- | --- |
| ![核对时发现原片是晚霞，成品却是蓝天雪山](docs/video/studio/snowline/wrong-cover.jpg) | ![修正后两侧均为晚霞，文件摘要前缀一致](docs/video/studio/snowline/correct-cover.jpg) |

**改名的副本仍需目视确认。** 本次换回正确照片，人工比对后才显示 [0 项待处理](docs/video/studio/snowline/checked.jpg)。工作台不会自动发送照片。[复现这次核对](docs/video/studio/snowline/README.md) · [正式版如何检查漏交和取消后仍在的文件](docs/video/studio/README.md)

### 同一张湖景，彩色还是黑白？

彩色版保留了雪山和湖面的冷调。切到黑白后，前景的石头更显眼。先按住 **M** 来回看，再决定是否应用配方、输出新副本。

| 按住 M · 原图 | 松开 M · 黑白胶片 |
| --- | --- |
| ![蓝色湖面与远处的雪山](docs/video/studio/snowline/lake-original.jpg) | ![同一张湖景的黑白配方预览](docs/video/studio/snowline/lake-film.jpg) |

[查看实际导出的 1600 × 1067 JPEG](docs/video/studio/snowline/lake-export.jpg) · [查看原始样片](samples/input/3J0A7788.jpg)

<details>
<summary>野生动物摄影 · 放大到 100%，检查眼部和喙部边缘</summary>

对中间那只鸟的眼部手动画一笔蒙版，切换调整层。右侧始终显示同一块 192 × 192 像素的取景区域，便于检查锐化是否过重。

| [关闭眼部细节](docs/video/studio/snowline/eye-before.jpg) | [开启眼部细节](docs/video/studio/snowline/eye.jpg) |
| --- | --- |
| ![关闭眼部局部调整，右侧显示放大区域](docs/video/studio/snowline/eye-before.jpg) | ![开启同一局部调整，右侧取景位置保持不变](docs/video/studio/snowline/eye.jpg) |

</details>

<a id="人像"></a>

### 人像 · 先看眼神，再看肤质

这张照片的闭眼和人脸模糊检查都显示正常，画面暗部却触发了欠曝提醒。先看脸上的光，再决定要不要淘汰。

| [主角与曝光检查 · v3.170.0](docs/video/studio/portrait/face-check.png) | [局部精修 · 4.0.0.dev1](docs/video/studio/portrait/skin-on.png) |
| --- | --- |
| ![工作台框出人脸，右侧显示闭眼和模糊正常、欠曝风险](docs/video/studio/portrait/face-check.png) | ![手绘一笔皮肤蒙版，右侧显示 192 × 192 像素的面部细节](docs/video/studio/portrait/skin-on.png) |

两张截图分别展示检测和精修。要看磨皮前后的细微变化，可对照同一块 100% 取景区域的[关闭此层](docs/video/studio/portrait/skin-off.png)与[当前效果](docs/video/studio/portrait/skin-on.png)。样片为 `scikit-image` 收录的 NASA 宇航员 Eileen Collins 公开肖像。

<a id="视频"></a>

### 视频 · 同一帧试两种色调

雪地里的红帽子很抢眼。切到黑白后，看看它和树林的明暗关系。经典审片界面的主画面与候选缩略图会一起切换，两张实机图均为调色预览。

| [原始色彩](docs/screenshots/18-video-review.png) | [黑白 LUT 预览](docs/screenshots/19-video-grade.png) |
| --- | --- |
| ![彩色雪地视频、候选片段和时间评分曲线](docs/screenshots/18-video-review.png) | ![同一帧切换黑白调色，候选缩略图同步变化](docs/screenshots/19-video-grade.png) |

<details>
<summary>查看照片与视频混排时间线、按文字剪辑的实机截图</summary>

![同一时间线上按拍摄时间排列的照片组和两段视频](docs/screenshots/23-video-timeline.png)

在时间线上找到片段，打开转录面板，删掉一整句或几个词。核对剩余时长后，可导出 EDL 剪辑清单。

![经典版转录面板显示整句删减、词级剪辑和 EDL 导出](docs/screenshots/24-transcript-edit.png)

转录示例使用真实视频。自动遮挡可能漏掉人脸，重拍前须逐帧人工核查并记录在[审阅表](docs/demo-clip-frames.tsv)中。

</details>

## 快速开始

以下命令在 macOS 或 Linux 上安装带样片的正式版源码。要复现上面的截图，请在单独的目录里把第一行的 `--branch v3.170.0` 换成 `--branch main`。支持 Python 3.11–3.13，首次安装和下载模型需要联网。

```bash
git clone --depth 1 --branch v3.170.0 https://github.com/ChrisChen667788/pixcull.git
cd pixcull
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install ".[face]"
python -m pixcull serve --no-open
```

1. 打开[本机工作台](http://127.0.0.1:8770/studio)。若端口不同，在终端显示的地址后加 `/studio`。
2. 点「打开本机目录」，粘贴 `samples/input` 的绝对路径。点「开始挑图」可设定目标张数，也可以按 **1 / 2 / 3** 手动保留、待定或淘汰。
3. 按住 Cmd 或 Ctrl 选中第 021 和 023 张，点「比片」，按 **Z** 同步放大，按 **Esc** 返回。
4. 继续在工作台里调色，或导出 XMP 星级和色标，再到 Lightroom 或 Capture One 精修。使用 darktable 时，先备份已有侧车，再运行 `pixcull export RUN_DIR --naming darktable`。

无桌面 Linux 环境需要 `libgl1 libglib2.0-0`。中文水印和联系表建议安装 `fonts-wqy-microhei`。经典上传页仍可从 `/?classic=1` 进入。

## 最近更新

**这次更新最值得试的三个细节**

- **交付前先处理限制条件。** 中日英清单里出现“本人确认后发布”等条件时，回到[原句](docs/video/studio/field-notes/21-clarify.jpg)核实，再[标记限制](docs/video/studio/field-notes/22-assign.jpg)。合影还能按疑似漏检或未核对的人逐个补查。
- **备份时查清少了哪一份。** 拦截未传完的 JPEG，核对两份存储卡清单。重复照片有多种对应关系时展示组内数量，留给摄影师判断。
- **本地中文首句解码中位耗时缩短 56.1%。** M1 Max 上 6 组配对合成回放，从 **3.503 秒降至 1.539 秒**。另测 3 次未预载操作，从采集到看到预览的中位耗时为 **5.276 秒**。[测试方法与适用范围](docs/video/studio/field-notes/README.md#timing)

**4.0.0.dev1 源码预览**　原片与成品并排复核、局部蒙版、批量同步前预览和[个人模型配置](docs/STUDIO-MODELS.md)。独立盲评、实体多机位和原生全双工语音仍待实测。[试用说明](docs/CONTINUOUS-DEVELOPMENT.md) · [路线图](docs/ROADMAP-200.md)

- **v3.170**　[摄影工作台](docs/STUDIO-v3.170.md)把组合筛选、连拍分组、两到四张同步比片、配方输出和交付文件名核对串在一起。
- **v3.154**　运行 `pixcull review RUN_DIR --out review.html`，在离线报告中优先复核客户选择与摄影师终选有冲突的照片。报告含文件名，请妥善保管。
- **v2.94**　盲标时先隐藏评分和推荐，保留自己的取舍，再回看分歧。
- **v2.87**　客户可以离线浏览带水印的看片页，选出喜欢的照片，把清单交还摄影师。

更早的版本记录在[更新日志](modelscope/CHANGELOG.md)，按功能阶段整理，升级注意事项和修复细节也保留在内。

## 交付与隐私

这组案例无需云端密钥。服务建议保持监听 `127.0.0.1`。本机评分可用 `pixcull run /path/to/shoot --vlm-mode off`。配置了 MiniMax 密钥并授权后，后续运行可能沿用授权上传照片。macOS 还会读取钥匙串，仅清空环境变量无法保证关闭云端判图。

云端判图开启时，`vlm_authority` 默认为 `primary`，模型可以改变保留或淘汰的判定。用 `pixcull m3 consent --revoke` 撤销已保存的授权。[数据说明](SECURITY.md) · [如何评估选片结果](docs/JUDGING.zh-CN.md)

<details>
<summary>更多工作流与工具</summary>

**10 种细分领域 (verticals)。** 风光 · 野生动物 · 拍鸟 · 婚纱 · 旅拍写真 · cosplay · 儿童 · 宠物 · 活动 · 运动。题材会影响判定阈值。

1. **联机拍摄**　监听 Lightroom 或 Capture One 的联机目录，边拍边看初选结果。
2. **客户看片**　运行 `pixcull proof-sheet RUN_DIR --out proof` 生成离线看片页。分享前先检查内容。
3. **个人审美**　使用 `pixcull m3 label --folder photos --limit 150` 做盲标，再核对误删和漏选。
4. **视频审片**　提取候选片段，搭配可选的转录组件按文字粗剪并导出 EDL。
5. **iOS 伴侣**　提供 Swift 源码，需要自行用 Xcode 编译。

</details>

[观看短片《只剩一张相纸》](https://cdn.jsdelivr.net/gh/ChrisChen667788/pixcull@main/docs/video/one-print/CN.mp4) · [系统架构](docs/ARCHITECTURE.md)

[使用手册](docs/USER-GUIDE.md) · [参与贡献](CONTRIBUTING.md) · [MIT 许可](LICENSE) · [作者](https://github.com/ChrisChen667788)
