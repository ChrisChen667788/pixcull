---
language:
- zh
- en
license: mit
library_name: pixcull
tags:
- photography
- photo-culling
- ai
- computer-vision
- image-classification
- rubric-scoring
- lightroom
- xmp
- local-first
- on-device-ai
- image-quality-assessment
- raw-photography
- wedding-photography
- apple-silicon
domain:
- cv
frameworks:
- pytorch
- onnx
tasks:
- image-classification
- image-quality-assessment
---

# PixCull · 摄影师的 AI 选片与交付核对工作台

[下载 v3.170.0 Python 安装包与源码](https://www.modelscope.cn/models/haozi667788/pixcull/files/master/releases/3.170.0) · [快速开始](#快速开始) · [工作台操作指南](https://github.com/ChrisChen667788/pixcull/blob/main/docs/STUDIO-v3.170.md) · [English](https://github.com/ChrisChen667788/pixcull#try-the-sample-shoot)

**客户选了晚霞那张。交付目录里的 `Cover.jpg`，对应的是哪一张？**

![工作台同步比片。左侧 A 是蓝色云层下的金色山坡，右侧 B 是晚霞照亮的雪峰。](docs/video/studio/snowline/covers.jpg)

*以下画面来自 4.0.0.dev1 源码预览版，使用 [32 张公开样片](https://github.com/ChrisChen667788/pixcull/tree/main/samples/input) 在 macOS 本机截取。正式版 v3.170.0 支持比片和文件名核对，原片与成品的画面对照需要预览版。*

## 31 秒看完一次选片

[**观看完整实录**](https://www.modelscope.cn/models/haozi667788/pixcull/resolve/master/docs/video/studio/field-notes/studio.mp4) · [19 张实机截图](https://github.com/ChrisChen667788/pixcull/blob/main/docs/video/studio/field-notes/README.md) · [语音实测数据](https://github.com/ChrisChen667788/pixcull/blob/main/docs/video/studio/field-notes/README.md#timing)

[![四张候选同步放大，检查云和雪线交界](docs/video/studio/field-notes/peaks.gif)](https://www.modelscope.cn/models/haozi667788/pixcull/resolve/master/docs/video/studio/field-notes/compare.mp4)

| [00:00 · 四图比片](https://www.modelscope.cn/models/haozi667788/pixcull/resolve/master/docs/video/studio/field-notes/compare.mp4) | [00:07 · 指定右图](https://www.modelscope.cn/models/haozi667788/pixcull/resolve/master/docs/video/studio/field-notes/point.mp4) | [00:18 · 黑白试色](https://www.modelscope.cn/models/haozi667788/pixcull/resolve/master/docs/video/studio/field-notes/recipe.mp4) |
| --- | --- | --- |
| 同倍率看雪峰边缘 | 看公路上挪了位置的车，输入指令后核对照片 | 同步前先看另外几张会变成什么样 |

视频使用公开样片，已剪去等待时间。试着从[两张全景](docs/video/studio/field-notes/05-desert.jpg)里找到车辆，再[放大核对](docs/video/studio/field-notes/06-desert-crop.jpg)。

## 从九张候选里选一张封面

把拍得相近的照片放在一起，按 **Z** 同步放大检查细节。左边能看清山坡上的光影，适合做跨页。右边把视线收在山尖，更适合这次的封面。从[手选的九张照片](docs/video/studio/snowline/nine.jpg)中选出这两张，假设客户确认的是 B。

在「精修预览」里点「清晰风景」，再按住 **M** 看原片。晚霞是拍摄时的光线，配方调整了对比度、饱和度和锐度。

![打开晚霞雪峰的精修预览，右侧展示清晰风景配方和各项参数。](docs/video/studio/snowline/sunset.jpg)

### 名字对了，照片也对吗？

把 `3J0A7615.jpg` 登记为封面，再故意把 A 的副本命名为 `Cover.jpg`。打开「独立核对成品」，填入原片目录和文件名映射，点「查看三联」。左边是客户确认的原片，右边是准备发出的文件。

| 放错副本 | 换回晚霞，等待人工确认 |
| --- | --- |
| ![核对时发现原片是晚霞，成品却是蓝天雪山](docs/video/studio/snowline/wrong-cover.jpg) | ![修正后两侧均为晚霞，文件摘要前缀一致](docs/video/studio/snowline/correct-cover.jpg) |

**改名的副本仍需目视确认。** 本次换回正确照片，人工比对后才显示 [0 项待处理](docs/video/studio/snowline/checked.jpg)。工作台不会自动发送照片。[复现这次核对](https://github.com/ChrisChen667788/pixcull/blob/main/docs/video/studio/snowline/README.md) · [正式版如何检查漏交和取消后仍在的文件](https://github.com/ChrisChen667788/pixcull/blob/main/docs/video/studio/README.md)

### 同一张湖景，彩色还是黑白？

彩色版保留了雪山和湖面的冷调。切到黑白后，前景的石头更显眼。先按住 **M** 来回看，再决定是否应用配方、输出新副本。

| 按住 M · 原图 | 松开 M · 黑白胶片 |
| --- | --- |
| ![蓝色湖面与远处的雪山](docs/video/studio/snowline/lake-original.jpg) | ![同一张湖景的黑白配方预览](docs/video/studio/snowline/lake-film.jpg) |

[查看实际导出的 1600 × 1067 JPEG](docs/video/studio/snowline/lake-export.jpg) · [查看原始样片](https://github.com/ChrisChen667788/pixcull/blob/main/samples/input/3J0A7788.jpg)

<details>
<summary>野生动物摄影 · 放大到 100%，检查眼部和喙部边缘</summary>

对中间那只鸟的眼部手动画一笔蒙版，切换调整层。右侧始终显示同一块 192 × 192 像素的取景区域，便于检查锐化是否过重。

| [关闭眼部细节](docs/video/studio/snowline/eye-before.jpg) | [开启眼部细节](docs/video/studio/snowline/eye.jpg) |
| --- | --- |
| ![关闭眼部局部调整，右侧显示放大区域](docs/video/studio/snowline/eye-before.jpg) | ![开启同一局部调整，右侧取景位置保持不变](docs/video/studio/snowline/eye.jpg) |

</details>

### 人像 · 先看眼神，再看肤质

这张照片的闭眼和人脸模糊检查都显示正常，画面暗部却触发了欠曝提醒。先看脸上的光，再决定要不要淘汰。

| [主角与曝光检查 · v3.170.0](docs/video/studio/portrait/face-check.png) | [局部精修 · 4.0.0.dev1](docs/video/studio/portrait/skin-on.png) |
| --- | --- |
| ![工作台框出人脸，右侧显示闭眼和模糊正常、欠曝风险](docs/video/studio/portrait/face-check.png) | ![手绘一笔皮肤蒙版，右侧显示 192 × 192 像素的面部细节](docs/video/studio/portrait/skin-on.png) |

两张截图分别展示检测和精修。要看磨皮前后的细微变化，可对照同一块 100% 取景区域的[关闭此层](docs/video/studio/portrait/skin-off.png)与[当前效果](docs/video/studio/portrait/skin-on.png)。样片为 `scikit-image` 收录的 NASA 宇航员 Eileen Collins 公开肖像。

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

转录示例使用真实视频。自动遮挡可能漏掉人脸，重拍前须逐帧人工核查并记录在[审阅表](https://github.com/ChrisChen667788/pixcull/blob/main/docs/demo-clip-frames.tsv)中。

</details>

[下载 4.0.0.dev1 轻量源码与校验信息](https://www.modelscope.cn/models/haozi667788/pixcull/files/master/previews/4.0.0.dev1) · 此预览不含模型权重，依赖模型的功能需要另行配置。

## 快速开始

**只用自己的照片**，可以从本站下载 [Python 安装包](https://www.modelscope.cn/models/haozi667788/pixcull/resolve/master/releases/3.170.0/pixcull-3.170.0-py3-none-any.whl) 和 [校验清单](https://www.modelscope.cn/models/haozi667788/pixcull/resolve/master/releases/3.170.0/SHA256SUMS)。在下载目录打开终端，激活 Python 3.11–3.13 虚拟环境，运行 `python -m pip install "./pixcull-3.170.0-py3-none-any.whl[face]"`，再运行 `python -m pixcull serve --no-open`。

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
- **本地中文首句解码中位耗时缩短 56.1%。** M1 Max 上 6 组配对合成回放，从 **3.503 秒降至 1.539 秒**。另测 3 次未预载操作，从采集到看到预览的中位耗时为 **5.276 秒**。[测试方法与适用范围](https://github.com/ChrisChen667788/pixcull/blob/main/docs/video/studio/field-notes/README.md#timing)

**4.0.0.dev1 源码预览**　原片与成品并排复核、局部蒙版、批量同步前预览和[个人模型配置](https://github.com/ChrisChen667788/pixcull/blob/main/docs/STUDIO-MODELS.md)。独立盲评、实体多机位和原生全双工语音仍待实测。[试用说明](https://github.com/ChrisChen667788/pixcull/blob/main/docs/CONTINUOUS-DEVELOPMENT.md) · [路线图](https://github.com/ChrisChen667788/pixcull/blob/main/docs/ROADMAP-200.md)

- **v3.170**　[摄影工作台](https://github.com/ChrisChen667788/pixcull/blob/main/docs/STUDIO-v3.170.md)把组合筛选、连拍分组、两到四张同步比片、配方输出和交付文件名核对串在一起。
- **v3.154**　运行 `pixcull review RUN_DIR --out review.html`，在离线报告中优先复核客户选择与摄影师终选有冲突的照片。报告含文件名，请妥善保管。
- **v2.94**　盲标时先隐藏评分和推荐，保留自己的取舍，再回看分歧。
- **v2.87**　客户可以离线浏览带水印的看片页，选出喜欢的照片，把清单交还摄影师。

更早的版本记录在[更新日志](https://github.com/ChrisChen667788/pixcull/blob/main/modelscope/CHANGELOG.md)，按功能阶段整理，升级注意事项和修复细节也保留在内。

## 交付与隐私

这组案例无需云端密钥。服务建议保持监听 `127.0.0.1`。本机评分可用 `pixcull run /path/to/shoot --vlm-mode off`。配置了 MiniMax 密钥并授权后，后续运行可能沿用授权上传照片。macOS 还会读取钥匙串，仅清空环境变量无法保证关闭云端判图。

云端判图开启时，`vlm_authority` 默认为 `primary`，模型可以改变保留或淘汰的判定。用 `pixcull m3 consent --revoke` 撤销已保存的授权。[数据说明](https://github.com/ChrisChen667788/pixcull/blob/main/SECURITY.md) · [如何评估选片结果](https://github.com/ChrisChen667788/pixcull/blob/main/docs/JUDGING.zh-CN.md)

<details>
<summary>更多工作流与工具</summary>

**10 种细分领域 (verticals)** —— 风光 · 野生动物 · 拍鸟 · 婚纱 · 旅拍写真 · cosplay · 儿童 · 宠物 · 活动 · 运动。题材会影响判定阈值。

1. **联机拍摄**　监听 Lightroom 或 Capture One 的联机目录，边拍边看初选结果。
2. **客户看片**　运行 `pixcull proof-sheet RUN_DIR --out proof` 生成离线看片页。分享前先检查内容。
3. **个人审美**　使用 `pixcull m3 label --folder photos --limit 150` 做盲标，再核对误删和漏选。
4. **视频审片**　提取候选片段，搭配可选的转录组件按文字粗剪并导出 EDL。
5. **iOS 伴侣**　提供 Swift 源码，需要自行用 Xcode 编译。

</details>

[观看 60 秒短片《只剩一张相纸》](https://www.modelscope.cn/models/haozi667788/pixcull/resolve/master/docs/video/one-print/CN.mp4) · [30 秒功能示意](https://www.modelscope.cn/models/haozi667788/pixcull/resolve/master/docs/video/pixcull-30s.mp4)

[30 秒短片海报](docs/video/pixcull-30s-poster.jpg) · 《只剩一张相纸》采用虚构故事演示风格匹配，照片排序由程序计算。上方的实机画面可用仓库样片重现。

[使用手册](https://github.com/ChrisChen667788/pixcull/blob/main/docs/USER-GUIDE.md) · [参与贡献](https://github.com/ChrisChen667788/pixcull/blob/main/CONTRIBUTING.md) · [MIT 许可](https://github.com/ChrisChen667788/pixcull/blob/main/LICENSE) · [作者](https://github.com/ChrisChen667788)
