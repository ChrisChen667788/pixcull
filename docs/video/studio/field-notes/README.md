# Field notes · 从 32 张样片到一张印刷稿

[**31 秒工作台实录 · Watch the cut**](studio.mp4)　[四图比片 8s](compare.mp4)　[指定照片 13s](point.mp4)　[同步前检查 13s](recipe.mp4)　[性能记录](#timing)

**PixCull Studio 4.0.0.dev1** · macOS / Apple M1 Max · Chromium · 简体中文界面

Follow one shoot through selection, editing and a delivery brief. The 19 stills show actual controls and intermediate states. The silent clips are edited for pace. Use the [timing data](voice.json) for latency. The pictures come from the [32 published JPEGs](../../../../samples/input), with no client files, live microphone or external model service involved.

[打开工作台](../../../CONTINUOUS-DEVELOPMENT.md)后导入公开样片。以下是一次本地操作记录，清单里的客户要求为示例。视频剪掉了等待和重复操作，单独片段保留了较长的检查时间。点击图片可查看原尺寸。

[![32 张照片的接触表，已选中四张雪峰候选](01-contact.jpg)](01-contact.jpg)

## 01　Which peak holds detail? · 先看边缘，再看整张

[![四图同步放大并移动到山脊处](peaks.gif)](compare.mp4)

Select `7544`, `7594`, `7615` and `8333` by filename suffix. Open Compare and toggle **Z**. Look along the skyline before choosing a frame for print.

| [构图 · Four candidates](03-four.jpg) | [同步放大 · Matched zoom](04-pixels.jpg) |
| --- | --- |
| [![四幅雪山在深色比片台并排展示](03-four.jpg)](03-four.jpg) | [![放大云、雪线和山体交界](04-pixels.jpg)](04-pixels.jpg) |

换到浅色界面，用相同方法比较四张湖景。先看地平线，再检查水面细纹。下文用最后一张 `7802` 试黑白。

| [湖岸的取景 · Light workspace](08-lake.jpg) | [湖面细节 · Shoreline detail](09-lake-crop.jpg) |
| --- | --- |
| [![四张湖景使用相同的浅色底衬](08-lake.jpg)](08-lake.jpg) | [![放大后观察远岸和水面的细节](09-lake-crop.jpg)](09-lake-crop.jpg) |

## 02　The one on the right · 两张照片只差一辆车的位置

| [先看全图 · Wide](05-desert.jpg) | [再找车辆 · Detail](06-desert-crop.jpg) |
| --- | --- |
| [![两片相近的彩色岩层和公路](05-desert.jpg)](05-desert.jpg) | [![同一段路上车辆的位置变化](06-desert-crop.jpg)](06-desert-crop.jpg) |

Open **[the targeting clip](point.mp4)**. With `5516` on the left and `5520` on the right, enter `the one on the right`. Check the highlighted thumbnail and the filename before confirming.

在比片窗口发出指令后，核对目标是否为 `3J0A5520.jpg`。下图记录的是确认前的状态。

[![右图被识别为唯一操作目标，保留确认按钮](07-target.jpg)](07-target.jpg)

## 03　Preview a recipe · 先试一张，再同步

[![湖景切换黑白胶片预设并打开同步预览](film.gif)](recipe.mp4)

| [彩色 · Before](10-before.jpg) | [黑白胶片 · After](11-after.jpg) |
| --- | --- |
| [![湖面保留原有色彩](10-before.jpg)](10-before.jpg) | [![同一构图套用黑白胶片](11-after.jpg)](11-after.jpg) |

Check the reference and recipients before applying the look. 这次停在同步预览，避免一次试色影响其他候选片。

[![核对参考图、目标和即将同步的参数](13-check.jpg)](13-check.jpg)

## 04　Dodge locally · 岩层与公路分开调

| [清晰风景 · Global look](14-colour.jpg) | [方形裁切与局部提亮 · Crop and brush](16-mask.jpg) |
| --- | --- |
| [![彩色山体风景套用清晰风景预设](14-colour.jpg)](14-colour.jpg) | [![切换方形裁切并在前景画一笔](16-mask.jpg)](16-mask.jpg) |

Toggle the local adjustment while watching the same patch at 100%. 下面两张来自局部检查窗，先看路面的亮度，再检查车身轮廓有没有被一起提亮。

| [隐藏这笔 · Off](18-local-off.jpg) | [启用这笔 · On](17-local.jpg) |
| --- | --- |
| [![隐藏局部笔触后的像素视图](18-local-off.jpg)](18-local-off.jpg) | [![启用局部笔触后的同一位置](17-local.jpg)](17-local.jpg) |

## 05　Read the target list · 这条指令会改几张？

Type `把选中照片调亮 0.3 档`. Check both targets, confirm and read the exposure slider. These examples use the built-in command parser. No cloud key is required.

| [先核对两张缩略图 · Review](19-command.jpg) | [确认后核对曝光值 · Inspect](20-exposure.jpg) |
| --- | --- |
| [![本地指令解释为调整两张照片的曝光](19-command.jpg)](19-command.jpg) | [![执行后在调整栏回读曝光值加零点三档](20-exposure.jpg)](20-exposure.jpg) |

## 06　Treat permission separately · 拍到不等于可以发布

The sample brief requests one sunset and two reflections. A separate clause requires the traveller’s approval. Flag the portrait restriction and return to the outstanding sunset. A parsed brief cannot grant consent.

演示中将“旅行者肖像须经本人确认后发布”手动标为限制项。仍需人工取得许可，日落与倒影两项也需分别关联照片。

| [原句待澄清 · Ambiguous line](21-clarify.jpg) | [标记限制后回看必交项 · Review obligations](22-assign.jpg) |
| --- | --- |
| [![四条要求中有一条发布条件需要澄清](21-clarify.jpg)](21-clarify.jpg) | [![把第三条设为限制项，回到尚缺一张的日落要求](22-assign.jpg)](22-assign.jpg) |

<a id="timing"></a>

## Local speech timing · 第一句要等多久？

The [recognizer](../../../../pixcull/studio_recognizer.py) defers loading the signal-processing module used for word timestamps until needed. Apple M1 Max, locally cached MLX Whisper small, Chinese quick mode, the same synthesized input, alternating runs of the previous and updated development code. The recognition process starts afresh each time. OS caches and machine load can vary.

| 路径 · Scope | 旧开发快照 P50 | 当前预览 P50 | 样本 |
| --- | ---: | ---: | --- |
| 首句解码 · First decode | 3.503 s | **1.539 s** | 6 对，6 对均缩短，转写一致 |
| 分段计时开启 · Timing breakdown | 1.853 s | **1.083 s** | 4 对，单独运行 |
| 未预载到界面显示预览 · Capture to preview | — | **5.276 s** | 3 次，范围 5.210–8.858 s |

[原始耗时与停止结果 · JSON](voice.json) · [运行与限制](../../../CONTINUOUS-DEVELOPMENT.md) · [回到项目首页](../../../../README.md)

首句解码中位耗时缩短 56.1%。界面等待还包含采集和生成预览，两组数据独立测量。对照组为修改前的开发代码。以上结果仅适用于这台机器的合成语音回放，未覆盖真人重叠发言、原生全双工或其他设备。
