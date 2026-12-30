# Two views of a mountain road · 一组山路照片的两次核对

[English overview](../../../README.md#try-the-sample-shoot) · [中文介绍](../../../README.md#中文) · [Public sample photos](../../../samples/input)

The [banner](masthead.png) uses the PixCull crop mark and three public samples, `3J0A5204.jpg`, `3J0A5516.jpg` and `3J0A7235.jpg`. The highlighted photograph is the client’s choice in the example below.

## Reproduce the comparison

The four frames of [shortlist.gif](shortlist.gif) come from the v3.170.0 Studio on macOS in Chromium. The bilingual strip above the interface is a caption. Each view holds for three seconds. The sequence does not measure processing speed.

1. Open the sample directory in Studio. Ask for nine picks. This demonstration used all 32 JPEGs and no cloud judge.
2. In the gallery, choose `3J0A5204.jpg` and Shift-click `3J0A5516.jpg`. Open **比片**, then press **Z** to inspect both buses at 1:1. Return to the fitted view with **Z**.
3. Leave comparison with **Esc**. Select the second photo, enter **精修预览** and try **清晰风景**. Leave without applying to keep the recipe unchanged.

## Try the delivery check with disposable copies

Use a new, empty folder. Keep the two original sample photos in place. From Studio’s home screen, open **独立核对成品**, select that folder and use version 1 for both checks.

| Input | Value |
| --- | --- |
| Project | 丹霞公路 · 画册选片 |
| Confirmed | `3J0A5516.jpg` |
| Cancelled | `3J0A5204.jpg` |

Copy only the cancelled JPEG into the folder and run the check. [Two issues](check.png) appear. Move that copy out of the folder and copy in the approved JPEG. Run the same list again to see [zero filename issues](recheck.png). The paths in the two captures are masked. Open the finished image and inspect the contents before delivery.

## 中文复现步骤

[12 秒动图](shortlist.gif) 由 v3.170.0 本机截图串联，顶栏为后加的中英字幕。每屏停留 3 秒，不能用来估计处理速度。

1. 以 32 张公开样片为输入，选择 9 张。回到全部照片，按住 Shift 选中第 008 和 009 张。进入比片，按 Z 同步放大。再按一次 Z 恢复，按 Esc 退出。
2. 选中第二张，打开精修预览，试用「清晰风景」。只看效果时无需应用配方。
3. 新建一个空的临时文件夹，只放入一份 `3J0A5204.jpg` 的副本。打开「独立核对成品」。版号填 1，确认清单填 `3J0A5516.jpg`，取消记录填 `3J0A5204.jpg`，点击「核对文件」。
4. 第一次会同时发现「取消后仍在」和「缺片」。把临时副本移出该目录，放入 `3J0A5516.jpg` 的副本，不修改名单与版号，点击复核。此时文件名核对显示 0 项待处理，内容仍需人工确认。

## Screens from local development · 本地开发截图

[Batch review](sync-preview.png) and [personal stop phrase setup](voice-preview.png) were captured separately from 4.0.0.dev1 using the same public photographs. Neither screen is part of the v3.170.0 walkthrough. No microphone or external model was used to capture them.

批量同步复核与个人停止口令设置截图来自本地开发包，未包含在 v3.170.0。截图没有启动麦克风，也没有调用外部模型。

### What was on screen · 截图条件

- [Cover review](proof-preview.png) uses the second landscape as the requested original and a copy of the first as the cover. The operator left the mismatch unresolved.
- [Two sources](sources-preview.png) uses two temporary directories on one file system. The identical name was intentional. This does not test physical card replacement.
- [Personal models](profile-preview.png) shows an unconfigured provider preset with the credential store disabled in an isolated profile. No provider was contacted.

三联核对保留人工判断。双来源示例用同一卷上的两个临时目录制造同名异片，未验证实体换卡。个人模型页面使用隔离的空配置，系统密钥库在演示中关闭。所有照片均来自仓库公开样片。
