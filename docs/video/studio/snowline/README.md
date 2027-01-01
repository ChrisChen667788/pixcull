# Snowline · 雪线之上

[PixCull](../../../../README.md) · [样片 / Samples](../../../../samples/input) · [v3.170.0 演示 / Stable walkthrough](../README.md)

These are real captures from the **4.0.0.dev1 source preview** in Chromium on macOS. The client brief is fictional. The nine picks were made with keyboard shortcuts. This demonstration measures neither automatic ranking nor processing speed. Only the public JPEGs bundled with the repository were used.

这次演示用一组公开的旅行照片做一本画册。委托情景为虚构，选片、局部调整、输出和交付复核均来自本机工作台。拍摄素材的授权范围与仓库样片一致。

## 01 · The contact sheet / 九张候选

Open a copy of `samples/input`. Press **1** on each of the following filenames and switch to **精选**. The count should read 9 of 32. The quality detector is idle.

打开 `samples/input` 的临时副本。以下九张均按 **1** 保留，切到「精选」并把图库调成三列。右侧的「人工判决」为 9，未运行自动质量检测。

| 第一行 | 第二行 | 第三行 |
| --- | --- | --- |
| 3J0A4591.jpg | 3J0A7090.jpg | 3J0A7615.jpg |
| 3J0A5204.jpg | 3J0A7544.jpg | 3J0A7788.jpg |
| 3J0A5516.jpg | 3J0A7594.jpg | 3J0A8333.jpg |

![Nine manually kept photographs in the three-column gallery](nine.jpg)

## 02 · The cover / 封面

Select `3J0A7544.jpg` and `3J0A7615.jpg`. Open **比片**. Choose the sunset for the example. In the editor, **清晰风景** previews contrast +11, saturation +18 and sharpness +30. Leave the cover preview unsaved.

按住 Cmd 或 Ctrl 选择蓝天和晚霞两张雪山。比片后选晚霞，进入「精修预览」试用「清晰风景」。本例未将该配方应用到封面，交付核对用的是公开样片的直接副本。

![Side-by-side comparison of both covers](covers.jpg)

![The selected sunset with a landscape recipe preview](sunset.jpg)

## 03 · A monochrome print / 黑白内页

Open `3J0A7788.jpg`, choose **黑白胶片** and hold **M**. Release to see the preview, then apply the recipe and export a separate JPEG. [Open the actual file](lake-export.jpg).

「查看原图」和「调整后预览」都截自同一个显示区域。点击「应用配方」，再点「输出副本」选择 JPEG。上方链接是实际输出的 1600 × 1067 文件。

| Original · 原片 | Preview · 黑白胶片 |
| --- | --- |
| ![Original lake](lake-original.jpg) | ![Monochrome preview](lake-film.jpg) |

## 04 · Feather detail / 羽毛和眼部细节

For `3J0A9858.jpg` use **清晰风景**. Draw one **眼部细节** mask over the middle bird and open the 100% layer comparison. Toggle the layer while watching the same patch.

选「局部调整」里的「眼部细节」，在中间那只鸟的眼睛和喙上画一个椭圆。打开「分层对比」，保持取景框位置，切换「关闭此层」和「当前效果」。蒙版由人手指定，这里检查的是草稿。

| Off · 关闭此层 | On · 当前效果 |
| --- | --- |
| ![Detail layer disabled](eye-before.jpg) | ![Detail layer enabled](eye.jpg) |

## 05 · The wrong file / 交付复核

Use a new empty folder. Put a **copy** of `3J0A7544.jpg` there under the name `Cover.jpg`. Open the independent delivery check, point it at the originals and the new folder and enter the following list. Leave cancellations empty.

请另建一个空目录，仅在里面操作副本。将蓝天雪山的副本命名为 `Cover.jpg`。从首页进入「独立核对成品」，分别指定公开样片目录和临时成品目录。取消清单留空。

| Field / 字段 | Value / 内容 |
| --- | --- |
| Project / 项目 | 雪线之上 · 画册封面 |
| List / 清单版号 | 1 |
| Approved / 确认 | `3J0A7615.jpg` |
| Mapping / 映射 | `3J0A7615.jpg → Cover.jpg` |

Open the comparison and leave the mismatched file unconfirmed. Replace **only the temporary copy** with the approved sunset under the same name. Recheck version 1, inspect both images, then acknowledge the corrected match.

第一次核对可看到不同的画面和摘要前缀。不要在这一步确认。把临时副本换成晚霞照片，保留 `Cover.jpg` 这个名字，用同一份清单复查。看到「需人工比对」后，点「查看三联」核实一致，再点「我已比对，确认对应」。

| Original mismatch · 误放蓝天 | After replacement · 换回晚霞 |
| --- | --- |
| ![Different photos and digests](wrong-cover.jpg) | ![Matching photos and digests, still awaiting confirmation](correct-cover.jpg) |

![Version 1, zero unresolved items after human confirmation. No automatic send.](checked.jpg)

## Reproduce / 重拍

Run from the repository root in a development environment with PixCull, Playwright and Chromium installed. The output directory must be new. Review the images before copying them into this directory.

在装有 PixCull、Playwright 和 Chromium 的开发环境中，从仓库根目录运行以下命令。脚本会核对公开样片集合的摘要、使用临时用户目录和本机随机端口、检查黑白导出与错片复核。输出目录须为新目录，审阅后再替换本页文件。

```bash
python -m scripts.brand.capture_snowline ./snowline-preview
```

[Capture script / 重拍脚本](../../../../scripts/brand/capture_snowline.py)
