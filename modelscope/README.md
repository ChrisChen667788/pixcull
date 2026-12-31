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

![PixCull · AI 选片与交付核对，三张风景样片中间一张被选中](docs/video/studio/masthead.png)

[![GitHub](https://img.shields.io/badge/GitHub-ChrisChen667788%2Fpixcull-181717.svg?style=flat-square&logo=github)](https://github.com/ChrisChen667788/pixcull)
[![MIT License](https://img.shields.io/badge/license-MIT-blue.svg?style=flat-square)](https://github.com/ChrisChen667788/pixcull/blob/main/LICENSE)
![Python](https://img.shields.io/badge/python-3.11%20%7C%203.12%20%7C%203.13-3776AB.svg?style=flat-square&logo=python&logoColor=white)
![云端判图](https://img.shields.io/badge/MiniMax%20M3-云端判图%20·%20可切纯本地-dcb87e.svg?style=flat-square)
[![最新发布版](https://img.shields.io/github/v/release/ChrisChen667788/pixcull?style=flat-square&color=dcb87e)](https://github.com/ChrisChen667788/pixcull/releases/latest)

# PixCull · 摄影师的 AI 选片与交付核对工作台

客户要的是 9 张照片。你选好了 9 张，交付目录里也正好有 9 张。怎么确认里面没有混进客户刚刚取消的那一张？

[下载 v3.170.0 Python 安装包与源码](https://www.modelscope.cn/models/haozi667788/pixcull/files/master/releases/3.170.0) · [快速开始](#快速开始) · [工作台操作指南](https://github.com/ChrisChen667788/pixcull/blob/main/docs/STUDIO-v3.170.md) · [English](https://github.com/ChrisChen667788/pixcull#try-the-sample-shoot)

![32 张公开样片选出 9 张，比较山路弧线与远山层次，同步放大后预览风景配方](docs/video/studio/shortlist.gif)

### 用 32 张样片跑一遍

动图由 macOS 本机工作台截图串联，已压缩操作间隔。[公开样片](https://github.com/ChrisChen667788/pixcull/tree/main/samples/input) 随 Git 源码仓库提供。

1. **先挑图。** 启动本机服务，进入 [摄影工作台](http://127.0.0.1:8770/studio)，点「打开本机目录」，填入 `samples/input` 的绝对路径。点「开始挑图」，把目标设成 9 张。样片演示无需云端密钥。
2. **再比片。** 按住 Shift 选中第 008、009 张，点「比片」，按 Z 同步放大。左边的弯道引导视线，右边的客车衬出山体的尺度。两张用途不同，也可以都留。
3. **试调色。** 在精修预览选择「清晰风景」，核对原图后应用配方，再输出副本。习惯在 Lightroom 或 Capture One 精修，也可以导出 XMP 星级和色标。
4. **交付前复核。** 从首页进入「独立核对成品」，填入确认清单和取消记录。成品改过名时，补上原片与成品的文件名映射。

### 文件数量对了，也可能交错片

示例客户确认了 `3J0A5516.jpg`，取消了 `3J0A5204.jpg`。第一次核对时，目录里恰好一张，却正是已取消的那一张。

| 首次核对发现漏片和错交风险 | 人工换回正确的副本后，原清单复查通过 |
| --- | --- |
| ![取消后仍在，已确认的文件缺失](docs/video/studio/check.png) | ![同版清单重新核对，文件名待处理项为零](docs/video/studio/recheck.png) |

**0 项待处理只代表文件名核对通过。** 同名文件是否放错内容、精修是否符合要求，仍由摄影师确认。核对不会自动移动或发送照片。[复现实例](https://github.com/ChrisChen667788/pixcull/blob/main/docs/video/studio/README.md)

### 开发预览 · 4.0.0.dev1

**工作台源码预览**修正竖拍回读、未传完的 JPEG 和整批分析失败提示。可使用本机已缓存的语音模型。独立盲评、多机位长场次及原生双工仍待实测。**正式下载仍为 v3.170.0**。

[查看源码与测试](https://github.com/ChrisChen667788/pixcull/tree/main) · [安装和验收说明](https://github.com/ChrisChen667788/pixcull/blob/main/docs/CONTINUOUS-DEVELOPMENT.md)

**如果文件名正确，画面却放错了呢？** 我们把另一张公路照片的副本命名为 `Cover.jpg`。开发版把原片、客户清单和候选成品放到一起。客户选的是远山，封面却是弯道，界面保留「需人工比对」。

![本地开发版三联核对，原片中的远山与右侧封面的弯道不一致](docs/video/studio/proof-preview.png)

| 批量同步先看样片 | 语音助手可切回文字 |
| --- | --- |
| ![同步曝光前并排检查已保存与同步后效果](docs/video/studio/sync-preview.png) | ![语音设置中的个人停止口令录入入口](docs/video/studio/voice-preview.png) |
| 同步前后两侧都显示成功才算已查看。渲染失败时，切换样片也不能绕过重试。 | 支持两遍录入个人停止口令。多人同时讲话仍可能漏听或听错数量，尚未完成真人全双工验收。 |

<details>
<summary>查看更多开发截图 · 双来源预检与个人模型</summary>

**两边都有同名照片，能直接合并吗？** 演示目录 A、B 都有 `3J0A5516.jpg`，实际内容不同。界面还提示两个目录在同一文件系统上，一旦离线，两个目录都可能无法访问。

![同名异片和同一文件系统提醒，目录已遮盖](docs/video/studio/sources-preview.png)

**可选的个人模型。** 选择服务商、核对协议，先检测指令能力，再决定是否启用。图中没有填写密钥，也没有发起请求。实际检测可能产生服务商费用。

![个人模型的服务商、协议、指令上限与四项待测能力](docs/video/studio/profile-preview.png)

</details>

### 《只剩一张相纸》

[![PixCull · 只剩一张相纸](docs/video/one-print/ZH.jpg)](https://www.modelscope.cn/models/haozi667788/pixcull/resolve/master/docs/video/one-print/CN.mp4)

日照金山，等了四小时。家里挂的却是那片湖。给 PixCull 五张舍不得删的照片，让它再选一次。

[播放 60 秒主片](https://www.modelscope.cn/models/haozi667788/pixcull/resolve/master/docs/video/one-print/CN.mp4) · [English subtitles](https://www.modelscope.cn/models/haozi667788/pixcull/resolve/master/docs/video/one-print/EN.mp4) · [中文竖版](https://www.modelscope.cn/models/haozi667788/pixcull/resolve/master/docs/video/one-print/Vertical.mp4) · [中文版 1080p](https://www.modelscope.cn/models/haozi667788/pixcull/resolve/master/docs/video/one-print/CN-1080p.mp4) · [English 1080p](https://www.modelscope.cn/models/haozi667788/pixcull/resolve/master/docs/video/one-print/EN-1080p.mp4) · [海报](https://www.modelscope.cn/models/haozi667788/pixcull/resolve/master/docs/video/one-print/Press/Poster-ZH.jpg) · [宣传物料](https://www.modelscope.cn/models/haozi667788/pixcull/tree/master/docs/video/one-print)

片中用手选参考照演示 PixCull V1 风格匹配。排序由实际算法计算，摄影师的故事为虚构。

<details>
<summary>旧版介绍片 · 30 秒</summary>

<!-- 介绍片。封面图和视频都托管在本仓库的 docs/video/ 下(同步脚本会把
     mp4 一并上传);每句画面文字的出处见 GitHub 上的 docs/video/README.md。 -->
[![PixCull 30 秒介绍片的标题帧:落日下的雪峰套在琥珀色裁切框里,旁边是 Make the frame count.](docs/video/pixcull-30s-poster.jpg)](https://www.modelscope.cn/models/haozi667788/pixcull/resolve/master/docs/video/pixcull-30s.mp4)

▶ [旧版 30 秒介绍片](https://www.modelscope.cn/models/haozi667788/pixcull/resolve/master/docs/video/pixcull-30s.mp4)(有配乐,画面文字为英文)。用仓库 `samples/input` 里的样例照片演示功能,不是软件录屏;每句话的出处见 [docs/video/README.md](https://github.com/ChrisChen667788/pixcull/blob/main/docs/video/README.md)。

</details>

完整源码 + iOS 伴侣 App + Lightroom 插件,均在 GitHub:
**[github.com/ChrisChen667788/pixcull](https://github.com/ChrisChen667788/pixcull)**

## 最近更新
- **v3.170** 在本机打开 `/studio`，组合筛选、按连拍和相似度分组，放大比较 2 至 4 张照片。保存调色配方后可输出副本。交付前用确认和取消清单独立核对成品目录。[操作与实测记录](https://github.com/ChrisChen667788/pixcull/blob/main/docs/STUDIO-v3.170.md)

  需要核对客户选择和摄影师终选时，也可以用 [v3.154 的离线复核报告](https://github.com/ChrisChen667788/pixcull/blob/main/modelscope/CHANGELOG.md)。
- **v3.105** 可选的人脸检测依赖已固定到不含用量上报模块的版本。[实测与升级方法](https://github.com/ChrisChen667788/pixcull/blob/main/docs/MEDIAPIPE-TELEMETRY.md)

<details>
<summary>检查 v3.94.1 之前的评分记录</summary>

旧环境升级 setuptools 后，美学评分轴可能无法加载。若历史 `scores.csv` 中 `laion_aes` 一列为空或缺失，建议安装当前版本后重新评分。

</details>

<details>
<summary>早期界面与说明修正</summary>

- **v3.104** 改进颜色检测，核查实际显示的样式。
- **v3.103** 修正转录截图对视频人脸遮挡的说明。
- **v3.102** 补齐审片工作区周边页面的英文翻译，感谢 [@olitreadwell](https://github.com/ChrisChen667788/pixcull/pull/7)。
- **v3.101** 清理操作指南中已经失效的功能说明。

</details>

更早的版本记录在 [`CHANGELOG.md`](https://github.com/ChrisChen667788/pixcull/blob/main/modelscope/CHANGELOG.md)。

## 摄影工作台实机演示

<details>
<summary>展开 7 张大图，查看图库、精修、比片和交付核对</summary>


下图使用仓库自带的 32 张公开样片。最后一张用示例名单演示漏片和取消后仍在目录的情况，已遮盖本机路径。
本仓库的 [3.170.0 发布目录](https://www.modelscope.cn/models/haozi667788/pixcull/files/master/releases/3.170.0) 提供 Python 安装包、源码包及 SHA256SUMS。

![选片完成后的图库](docs/screenshots/27-studio-gallery.png)

![挑图参数与风险例外](docs/screenshots/28-studio-settings.png)

![组合筛选精选或风险照片](docs/screenshots/29-studio-filters.png)

![两张相邻画面的同步比片](docs/screenshots/30-studio-compare.png)

![风景预设与非破坏调节](docs/screenshots/31-studio-develop.png)

![检查本机助手的曝光调整范围](docs/screenshots/32-studio-assistant.png)

![独立核对中发现缺片与取消后仍在的照片](docs/screenshots/33-studio-delivery.png)

</details>

## 经典审片界面

这组截图来自另一批 200 张佳能样片，涵盖海岸、风光和建筑。该批次保留 104 张，待定 1 张，剔除 95 张，共分为 178 个连拍组。[查看带快捷键的操作指南](https://github.com/ChrisChen667788/pixcull/blob/main/docs/USER-GUIDE.md)。

<details>
<summary>查看经典图库、导出与视频工具</summary>

### 主界面 · 选片网格

![结果网格视图](docs/screenshots/01-results-grid.png)

每张照片显示决策标签(keep / maybe / cull)、综合分、6 维星级、检测到的场景
+ 风格 chips、AI 建议要点。左侧色条表示决策(绿=keep / 黄=maybe / 红=cull)。
"标注" 按钮悬停可见,直接进入 rubric 详细打分。

### 🗣 转录 + 按文字剪(v2.43 – v2.44.2)

![转录面板:一行被划掉、一行按词剪过、撤销/重做/导出 EDL/出片](docs/screenshots/24-transcript-edit.png)

台词排在画面旁边,**点一行跳到那一秒**;点 ✂ 划掉整行,或选中行内几个字
只删这几个字 —— 画面跟着文字一起没,读数实时显示还剩多少。撤销/重做重放
操作日志,文字与时间轴不可能对不上。可导出 CMX-3600 EDL 进 Premiere /
Resolve,或按**出片**直接得到剪好的 mp4。

中文识别带 88 条领域词表(机位 / 曝光 / 备选 / 长焦 / 接亲 / 证婚人 …),
`--hotword` 还能加场地名、新人姓名;`--speakers` 可标注谁在说话。

> 上图取自真实素材及其原声(v3.77)。此前是 ffmpeg 测试图 + 合成语音,在页面上
> 看起来像渲染出错。人脸是**遮**掉而不是**避**开的:人声几乎铺满整段,裁掉正脸
> 那一段就把声音一起裁掉了。

### 大图窗 · V20 建议信封 + 1:1 焦点检查

![大图窗](docs/screenshots/03-lightbox.png)

点任意缩略图打开大图窗。右侧信息面板显示:每维星级 + 自动/模型/VLM/人工 4 路对比、
DeepSeek meta-judge 推理、V5.2 摄影正典引用的优点 / 缺点 / 改进建议、类似照片快速跳转、
sticky 决策工具栏(keep / maybe / cull / 撤销)、cull 原因分类选择器。

### A/B 自选对比 · 同步 1:1 缩放

![A/B 对比窗](docs/screenshots/04-ab-compare.png)

在两张照片上点 ⇆ 按钮(或 Shift+点击 缩略图)进入并排比较;
点任一图同步 1:1 放大,拖动同步平移,滚轮同步细调缩放。
专为 "近似帧二选一" 设计 —— 婚礼连拍、野生动物相邻帧、
风光素材的稳定 vs 动感选择,都是这个场景的高频需求。

### 批量导入与进度

![上传页](docs/screenshots/05-upload-page.png)

拖一个文件夹进来 → 选 vertical(婚礼/野生/风光/...)→ AI 自动跑完 →
verdict + XMP sidecar + 独立 HTML 相册 + iOS 同步可选。

### Cmd+K 命令面板 · 27 actions × fuzzy match(v0.9-P0-4)

![Cmd+K command palette](docs/screenshots/02-cmdk-palette.png)

Linear / Raycast 风格。⌘K 任何地方都能召出;27 个 action,分在筛选、排序、
语言、操作、导出、导航几组里,建过视图预设和桶之后还会多出这两组;fuzzy 匹配
< 50ms;最近使用 chunk 置顶。

### 客户作品集分享(v0.9-P0-5)

![/share/<run>/<token> 客户作品集](docs/screenshots/06-share-portfolio.png)

`/share/<run>/<token>` 不再是"软件交付页",像摄影师的作品集:
brand mark · serif 渐变主标题 · 3 块 keynum(提交/入选/入选率)·
章节式 grid。响应式从 iPhone 竖屏到 iPad 横屏一套布局。

### 历史时间线(v0.7-P2-4)

![/history 时间线](docs/screenshots/07-history.png)

每场拍摄是一张卡。决策分布条 + 最高分 keep 缩略图。点击 →
回到 grid 接着选片。

### Tether 实时(v0.7-P2-2)

![Tether 控制台](docs/screenshots/09-tether.png)

监控 Lr / C1 tether 目录,新 RAW 落盘 → ~2 秒得到 verdict。
婚礼现场 in-camera 工作流。

### 管理面板 perf 数据表(v0.9-P2-2)

![/admin/perf data table](docs/screenshots/10-admin-perf.png)

`/admin/perf` 是 first-class 数据表:点表头排序 · 拖拽重排列 ·
toggle 可见性 · 粘性表头 · zebra rows · 缓存列按大小着色 chip。
布局偏好 localStorage 持久化。

### Light theme V2 · 暖色 sand-cream 调色板(v0.9-P2-1)

![Light theme V2](docs/screenshots/12-light-theme.png)

Sand-cream 调色 + 暖 burnt-sienna 阴影 + display weight 加重
(700 / 600 / 450)。Light 不是"反转暗主题"的副产品,而是
editorial-paper 质感。

### iPad 大图窗 · Apple Photos 手势(v0.9-P1-5)

![iPad lightbox gestures](docs/screenshots/13-lightbox-ipad.png)

Apple Photos 风格全套手势:1 指水平 swipe 切上一张/下一张,1 指
向下 swipe 关闭,2 指 pinch 缩放,tap 切 fit↔1:1。Vanilla
TouchEvent 实现,无第三方手势库。

### 10 个 empty-state SVG(v0.9-P2-3)

![/buckets 空状态](docs/screenshots/11-buckets-empty.png)

横跨 v0.4 + v0.9 + v0.10 所有空界面统一治理。Editorial line
线稿 + 每张唯一一处 brand-gradient 强调。后续 Phase B 将由真人
插画师重画(详见 design-system/briefs/02-illustration-brief.md)。

### 响应式移动端(v0.6,P-UX-17)

![390 px 视宽 mobile grid](docs/screenshots/08-mobile-grid.png)

### Marquee 框选 + 批量工具栏(v0.11-P1-2)

![Marquee 框选 · 6 张已选 · 批量 keep/maybe/cull/入桶](docs/screenshots/14-marquee-select.png)

网格空白处拖矩形 → 框选所有相交的卡;松手底部弹出
Keep/Maybe/Cull/入桶/取消 工具栏。`⌘A` 全选,`Esc` 取消。
Lightroom Library 标杆体验。

### 偏差审计 dashboard(v0.13-P0-4)

![/admin/bias · 偏差审计 · empty-state](docs/screenshots/15-bias-dashboard.png)

`/admin/bias` 汇总所有 run 的标注,按 scene / time-of-day /
aperture 分桶。红色高亮偏离均值 > 1.5σ 的桶,提示
"rescorer 在 *XXX* 上 cull rate 过严"。24h 缓存;
`/admin/bias.md` 导出 markdown 给客户做透明审计交付。
真机 demo run 还没积累标注,故显示 empty-state。

### 置信度弹窗

判决为 `maybe` 的卡,鼠标悬停弹出小 popover:
"62% sure · 同组邻居高 0.04 · 最弱轴 · light 2.5★"。
可"不再显示"per-run 关闭。

它原本触发于写死的 `score_final ∈ [0.45, 0.55]`,而这个区间在 standard
预设下整个落在废弃线以下 —— 出现在已判定的照片上,从不出现在真正未决的
照片上(v3.76 改为直接问判决)。

### 🎬 视频审片 · 时间线 scrubber V2(v2.0-P0-4)

![视频审片 lightbox · score_temporal 山峰时间轴 + reel 候选带 + J/K/L shuttle](docs/screenshots/18-video-review.png)

`pixcull video <片子.mp4>` 抽关键帧 → 跑 6 轴评分 → 加时间维评分
(`score_temporal` = 动作连续性 + 时间稳定性 + 突发峰值)→ 找 reel
候选,然后 `/video/<run_id>` 视频原生审片:时间轴画每帧
`score_temporal` 山峰 + 候选暖色带,拖动播放头实时切帧,`J/K/L`
倒退/暂停/前进(DaVinci 式),右栏候选像照片一样 Keep / Cull。
(上图为真机跑一段实拍雪橇素材、聚焦 lightbox + 时间轴的实页。18 / 19 / 23
这三张从 v3.87 起由 `scripts/brand/capture_video_shots.py` 重拍,落盘前先验
它确实拍到了说明文字里那件事。)
头部 🎨 调色下拉(v2.0-P2-2)一键套用胶片预置(Fuji Eterna / Kodak
Vision3 / Arri 709A / Teal-Orange / B&W),主画面 + 每个候选缩略图实时
参数化预览(仅预览,不改原片)。

![视频审片 · 🎨 调色预览 — 整段套用 Kodak / Arri / Teal-Orange / B&W LUT,主画面和每一张候选缩略图同时改(此处 B&W)](docs/screenshots/19-video-grade.png)
**照片 + 视频同一条时间线(`/timeline/<run_id>`)** —— 一次拍摄里的照片与视频片段
按拍摄时间排在一起,视频卡片显示时长 · 帧数 · 候选数 · 卖点标签,一键跳进审片台。

![照片 + 视频时间线 — 同一条轴上按分钟分组的照片,末尾接着两段视频卡片](docs/screenshots/23-video-timeline.png)


### v2.9 · 智能透明 + 内容优先观看

**🎬 Scenes 时序导航** — 按拍摄时间(median+MAD 自适应间隙)把一次拍摄切成时序
场景,每段显示时间范围 · 张数 · keep;点 chip 跳到那一段。

![Scenes 时序导航条 — 真机博物馆 run 切成多个时序场景, 每段显示时间范围/张数/keep](docs/screenshots/20-scenes-navigator.png)

**🔍 判定 glass box** — lightbox inspector 顶部默认只显「为什么是这个判定」一行,
展开看逐轴评分 + 信号 + AI 判读(渐进披露)。

![判定 glass box — 展开后显示判定 + 一句话理由 + 6 轴评分 + 信号 + AI 判读](docs/screenshots/21-verdict-glassbox.png)

### v2.11 · 透明度的可发现性

**整理 · 折叠 组常显 + 首次 coachmark** —— 近重复折叠 / 时序场景 不再藏在连拍组里,
每个 run 都看得到入口;首次进入一次性引导透明度三件套。

![整理·折叠 组常显 + 透明度首次 coachmark](docs/screenshots/22-transparency-tools.png)

---

</details>

## 为什么是 PixCull

<!-- 主视觉。一次真实拍摄里的六帧,五帧被压到后面,被标记的那一帧套着裁切
     框 —— 就是品牌标识本身,放大到能看清它框住的是什么。它右边那张是几秒后
     的同一把剪刀,而"留哪张"正是这个工具存在的理由。照片和分数都是真的。
     ModelScope 不渲染 <picture>,所以这里固定用深色版。 -->
![PixCull —— 一次拍摄里的六帧,被标记的那一帧](https://raw.githubusercontent.com/ChrisChen667788/pixcull/main/docs/brand/pixcull-hero-dark.svg)


同一段山路，弯道里的车身更醒目，远山里的客车更能衬出山的尺度。哪一张更适合留给客户，取决于这组照片要讲什么。

- **看得清取舍。** 先看对焦、曝光和表情提示，再把同组照片同步放大，自己定哪一张留下。
- **沿用原来的修图流程。** 将星级和色标写入 XMP 侧车，在常用编辑器里继续修图。
- **控制照片去向。** 用 `pixcull run /path/to/shoot --vlm-mode off` 在本机评分。若已配置 MiniMax 密钥且之前同意过云端判图，直接运行 `pixcull run` 可能上传照片。[查看判图设置](#默认跑一次到底发生什么)

## 适合谁

- **婚礼 / 活动摄影师** —— 每场 1,000+ 张明早就要交,而且要能对客户解释
- **体育 / 动作摄影师** —— Tether 模式实时给出 verdict,~2 秒每张快门
- **新闻摄影师** —— NDA / embargo 下根本不能上传到 SaaS
- **摄影工作室** —— 二摄、跨相机、跨卡的覆盖需要合并 + 同步人脸 ID
- **野生 / 风光摄影师** —— 连拍峰值自动选,起跑帧不丢失
- **自学摄影爱好者** —— 想要工具 *解释* 评判,不只是排序

## 能力清单

1. **6 维评分** —— 技术 / 主体 / 构图 / 光线 / 瞬间 / 美感,每维 1-5 星,带理由
2. **10 种细分领域 (verticals)** —— 风光 · 野生动物 · 拍鸟 · 婚纱 · 旅拍写真 · cosplay · 儿童 · 宠物 · 活动 · 运动
3. **V20 建议信封** —— 简短 verdict + 摄影正典引用的优点 + 缺点 + 改进建议
4. **本地人脸聚类** —— InsightFace ArcFace + DBSCAN + 跨 run 人脸库
5. **GPS 位置聚类** —— Haversine DBSCAN,~100 m 半径,"每地点选一张"
6. **连拍峰值排序** —— 亚秒级连拍组自动选峰值帧;**只报告,不据此判决**
   (v3.83 曾降级,v3.85 撤回:149 张盲标里被降级的 100 张,摄影师会留 87 张)
7. **Cull 原因分类** —— 焦点不准 / 闭眼 / 模糊抖动 / 构图差 / 重复 / 曝光 / 其他
8. **类似照片查找** —— 复合特征 (连拍组 + 场景 + 人脸 + GPS + 评分) Top-5
9. **自选 A/B 对比** —— 同步 1:1 缩放跨越两图;专为 "近似帧二选一" 设计
10. **1:1 焦点检查** —— 大图窗点任意处放大,拖动平移,滚轮细调
11. **XMP / IPTC / 相册导出** —— XMP 进 Lr/C1;IPTC 自动合成;独立 HTML 相册打包发客户
12. **iOS 滑动伴侣 App** —— SwiftUI 写,后台跑笔记本上的重活;
    以源码形式提供,要自己在 Xcode 里编译,没上 App Store
13. **Lr / C1 Tether 模式** —— 实时监控 tether 目录,~2 秒 verdict
14. **跨机同步 (INFRA-2)** —— 符号链接镜像,人脸库 + 细分领域跟着你跨工作室
15. **主动学习队列** —— 下一张最值得标的照片,按 rescorer 分歧度排序
16. **多用户 profile** —— 工作室里多个二摄各有自己的 vertical + 人脸库

## 架构速览

三张 editorial-warm 配色的图,**在页面里会动** —— 数据沿连线流动、各阶段依次点亮
(尊重 reduced-motion,静态也清晰好读)。可编辑的 draw.io 源文件见 GitHub 仓库
[docs/diagrams/](https://github.com/ChrisChen667788/pixcull/tree/main/docs/diagrams)。

**系统架构** · input → CLI → run_pipeline → 端侧评分引擎 → 产物 → Web 审片

![PixCull 系统架构](docs/diagrams/architecture.gif)

**视频审片时序** · `pixcull video` → 抽帧 → 评分 → temporal/reel 选帧 → 装配成片 + 打开审片页

![PixCull 视频审片时序](docs/diagrams/sequence.gif)

**数据流程** · 像素 → rubric.jsonl → scores.csv → manifest.json → 审片页(含视频成片分支)

![PixCull 数据流程](docs/diagrams/dataflow.gif)

10 秒版,PixCull 在团队工作流中的位置:

```mermaid
%%{init: {'theme':'base','themeVariables':{'primaryColor':'#241d12','primaryTextColor':'#f3ede1','lineColor':'#c4b9a9','primaryBorderColor':'#3a3122','tertiaryColor':'#161310'}}}%%
flowchart LR
    P[("📷 主摄")]
    S[("📷 二摄")]
    E[("✎ 编辑")]
    C[("👤 客户")]
    PIX{{"<b>PixCull</b><br/>本地优先<br/>AI 选片"}}
    DS["DeepSeek API<br/>(可选)"]

    P -->|"上传 RAW/JPEG"| PIX
    S -->|"加入 LAN event"| PIX
    E -->|"标注 + 推决定"| PIX
    PIX -->|"作品集分享链接"| C
    PIX -.->|"opt-in · 仅文本"| DS

    style PIX fill:#241d12,color:#f3ede1,stroke:#c4b9a9
    style DS  fill:#1b1712,stroke:#6a6052
```

工程承诺:**无 Web 框架** · **无数据库** · **多模型融合**
(8 个 ONNX:U²-Net / ArcFace / 场景 CNN / 婚礼瞬间 CNN /
CLIP ViT-L/14 / GBM 评分 V2 / Llava VLM / DeepSeek meta-judge) ·
**LAN 同步本地优先**(token + 5s HTTP polling + mDNS auto-discovery)

完整架构图(C4 系统上下文 + 容器图 + 拍摄 pipeline 时序 + LAN 同步
时序 + **16 行 ML 模型表** + 存储布局 + 技术决策表)见 GitHub 仓库
[docs/ARCHITECTURE.md](https://github.com/ChrisChen667788/pixcull/blob/main/docs/ARCHITECTURE.md)

> **设计质感坦白:** 工程层已经成熟,但视觉设计层仍是"开发者 + AI",
> 而不是"设计师介入"。这是我们公开承认的差距。设计系统升级路线图
> 见 GitHub
> [docs/DESIGN-SYSTEM-ROADMAP.md](https://github.com/ChrisChen667788/pixcull/blob/main/docs/DESIGN-SYSTEM-ROADMAP.md) ——
> 工具链选型(Figma + Penpot + Tokens Studio + Rive)、自定义插画委
> 托清单、未来 6 个月分三阶段升级。**v1.0 前从"功能 iconic"升级到
> "工艺 iconic"**。

## 客户看片页 · v2.87

中国影楼工作流里,摄影师选完之后还有一步:**客户自己选**。PixCull 以前完全
没有这一步。

```bash
pixcull proof-sheet <run>/output --out ~/proof --title "张先生婚礼" \
        --contact "微信 photographer"
```

写出一个文件夹:降到 1024px 的**加水印**派生图,加一个 `index.html`。
没有服务器、没有数据库、没有账号、没有托管。摄影师用现有的任何方式把文件夹
发出去,客户打开 HTML、点选、拿到一份可以直接回传的清单。

实测:300 张 11.3 秒、8.7 MB,页面**零外部请求** —— 客户在火车上用 U 盘也能打开。

![客户看片页](docs/screenshots/25-client-proof-sheet.png)

**刻意不做的**:小程序、支付、改片轮次追踪。那是影楼管理 SaaS,对手在那条
路上已经跑了很多年。已经在用第三方交付平台的摄影师不会搬家,也不该搬。这个
功能是给还没有的人。

原图永远不会进产物 —— 测试会逐位比对派生图与原图,并断言宽度恰好是 1024。

## 盲标 · v2.94

```bash
pixcull m3 label --folder <photos> --limit 150
```

卡片上只有照片、一个编号、两个按钮。**没有任何系统的判决、理由或评分** ——
看到答案的人就不再是独立的答案来源。

![盲标页](docs/screenshots/26-blind-label-sheet.png)

这不是可有可无的洁癖。本项目产生过的每一份循环标注集,都来自一个人看着判决
点了"同意",**四次,四种伪装**,每次都是被为上一次写的守卫事后抓到的。

存下来的 JSON 带 `source: "human"`,`pixcull/scoring/ground_truth.py` 只接受
有溯源的标注 —— 拿模型自己的输出当真值,算出来的一致率是 100%,而那个数字
本身就是循环的证据。

## 快速开始

**只用自己的照片**，可以从本站下载 [Python 安装包](https://www.modelscope.cn/models/haozi667788/pixcull/resolve/master/releases/3.170.0/pixcull-3.170.0-py3-none-any.whl) 和 [校验清单](https://www.modelscope.cn/models/haozi667788/pixcull/resolve/master/releases/3.170.0/SHA256SUMS)。在下载目录打开终端，激活 Python 3.11–3.13 虚拟环境，运行 `python -m pip install "./pixcull-3.170.0-py3-none-any.whl[face]"`，再运行 `python -m pixcull serve --no-open`。

**要跟着动图试选 32 张样片**，请改用下面的 Git 仓库。安装包和源码压缩包均不含样片。示例使用 macOS 或 Linux 上的 Python 3.12。

```bash
git clone --depth 1 --branch v3.170.0 https://github.com/ChrisChen667788/pixcull.git
cd pixcull
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install ".[face]"
python -m pixcull serve --no-open
```

在终端显示的地址后加 `/studio`，或在默认端口下[打开摄影工作台](http://127.0.0.1:8770/studio)。经典上传页使用 `/?classic=1`。

在没有桌面环境的 Linux(服务器、容器)上,OpenCV 还需要两个系统库,否则第一次运行
就会报找不到 `libGL.so.1`:`sudo apt-get install libgl1 libglib2.0-0`。水印或联系表标题用中文、
日文、韩文的话,还要装一个有这些字的字体:`sudo apt-get install fonts-wqy-microhei`。
这三个包 Docker 镜像里都已经装好了。

使用经典上传页时，可先拖入一个只含几张 JPEG、RAW 或 HEIC 的文件夹。首次运行可能需要下载模型。

**断网使用。** 模型在第一次用到时下载一次。之后,没有配置 MiniMax key(或加了
`--vlm-mode off`)的 `pixcull run` 不会打开任何网络连接:从 v3.89 起,已缓存的
模型先从本地读取,不再先去问 Hub。把 Python 的 socket 连同本机回环一起堵上跑
32 张照片,联网尝试从 48 次降到 0 次。这种堵法看不见原生代码发出的请求:人脸检测
用的 MediaPipe 从 0.10.35 起,启动一分钟后会向 Google 上报任务名、调用次数和耗时
(不带图片)。`[face]` 现在限制在没有这个上报模块的 0.10.33,另有一道测试在一联网
就杀进程的沙箱里把检测器跑过这一分钟;v3.105 之前装的环境用
`pip install "mediapipe<0.10.34"` 换掉它。细节见
[`docs/MEDIAPIPE-TELEMETRY.md`](https://github.com/ChrisChen667788/pixcull/blob/main/docs/MEDIAPIPE-TELEMETRY.md)。
唯一的例外是付费 license,每天最多联网核对
一次,只带 token。要给一台从一开始就离线的机器做准备,先在有网的地方跑一次,
或者把 `~/.cache/huggingface/hub` 拷过去。

## 先看效果

[打开选片动图](docs/video/studio/shortlist.gif) · [查看第一次核对](docs/video/studio/check.png) · [用相同清单复查](docs/video/studio/recheck.png)

上面的演示在本机运行。只想看界面时，直接打开动图和截图即可，无需上传自己的照片。

## 协议

[MIT](https://github.com/ChrisChen667788/pixcull/blob/main/LICENSE)。可商用、自由 fork、欢迎 PR。

## 作者

PixCull 始于一个简单想法:不要再花一个晚上在 Lightroom catalog 里挑片。
MIT 开源,让下一个摄影师不用再从头造一遍。

- GitHub: [@ChrisChen667788](https://github.com/ChrisChen667788)
- ModelScope: [@haozi667788](https://www.modelscope.cn/models/haozi667788/pixcull)
- 联系: hello@pixcull.dev

---

> *如果 PixCull 帮到你,在 GitHub 点个 ⭐ —— 它是单人项目持续打磨下去的最大动力*

## 分歧复核 —— 怎么知道模型到底对不对

模型和你的规则不一致时,它要么比规则聪明,要么比规则差,**测试套件永远
分辨不了是哪一种。** 只有你看图才能。

`pixcull m3 review` 把「这个问题还悬着」的那些帧单独做成一页。它之所以
存在,是因为另一条路失败了:这个项目有一份 608 行标注集,审阅过、认可过
—— 因此**和规则栈自己的输出逐字相同**。规则拿自己的答案给自己打分得了
满分 1.000,任何与它不同的模型必然更差,整个对比毫无意义。**在 18 张
照片上花十分钟**,才产生了第一批能分辨两个系统的标注。

```bash
# 建页并起在 http://127.0.0.1:8731/,逐张判,点「保存结果」→ review.json
pixcull m3 review --labels labels.csv --scores run/scores.csv --out ~/review.html
pixcull m3 open ~/review.html          # 重开之前建好的页
# --review 可重复,一轮复核给一个,自动合并
pixcull m3 eval --labels labels.csv --scores run/scores.csv \
                --review ~/pass-1.json --review ~/pass-2.json
```

这页是**起在本地回环上、而不是双击打开文件**的。在 `file://` 源下,浏览器
会拦掉保存按钮用的 blob 下载、并限制 `localStorage` —— 两者都不报错,页面
看着能用,实际什么都没存下。端口固定是因为 `localStorage` 按源隔离:临时
端口会让判到一半的复核者下次打开看到一张空表。

每张卡片给出原图、两边各自的判决、**被推翻的是哪个硬性剔除标记**、模型
自己的理由,以及六轴星级。两个按钮,没有需要校准的量表 —— 一个在琢磨
1–5 分怎么打的复核者,已经不在看照片了。

三条不是顺带的性质:

- **照片不出本机。** 缩略图内嵌在本地 HTML 里。复核你自己的客户作品,
  不该要求你把它上传到任何地方,包括我们。
- **判断落盘**,且每次点击都写入 `localStorage`。关掉标签页不会让你
  白判一遍。
- **生成这一页永远不花钱** —— 只读缓存判决,没判过的帧跳过而不是计费。

![分歧复核页 —— 三张 M3 与规则栈判决不同的照片,各自带模型自己写的理由和
六轴评分,两张已判、一张待判](docs/screenshots/24-review-sheet.png)

**三轮复核,只有第三轮的数字可信。**

**第一、二轮(51 帧)抽的是「两个系统有分歧」的行。** 那等于只在规则栈
已经在争论的地方考它,指向哪边就偏袒哪边。它确实按方向确立了一件事:
M3 把规则判死的救上来,7 张对 7 张;想把规则想留的砍掉,19 张只对 8 张
—— **救片可靠,砍片不可靠**。

**第三轮是盲标。** 从一张没碰过的卡里取 150 帧,屏幕上只有照片、一个序号
和两个按钮,判完再评分 —— 顺序如此,标注就不可能回声任何系统。摄影师标了
10 张该删:

| 你想删的那 10 张,找到了几张 | |
|---|---|
| 规则栈 | **2** |
| `vlm_authority=primary` | 1 |
| `vlm_authority=rescue` | 0 |

两个模式的 macro-F1 差值,95% 置信区间都跨零。规则栈同时**判了 53 张 cull
而摄影师只删 10 张 —— 过删 5.3 倍**。

**更新(v2.64,394 张盲标)。** 这一节的 150 张版本说"谁都没解决"。样本
翻到 2.6 倍、并且**把 `maybe` 的含义真正测出来**之后,结论变了:

| 493 张盲标 | 毁掉留片 | 找到你的 cull |
|---|---|---|
| 规则栈 | **157 / 450** | 7 / 43 |
| `rescue` | 26 / 450 | 3 / 43 |
| `primary` | **20 / 450** | **11 / 43** |

`primary` **毁片少 87%,同时多找到 57% 该删的照片**。在前 394 张上它还是个
权衡(少找 1 张换少毁 111 张);加上 100 张分层样本后,**两个轴都赢**。

macro-F1 +28.9,95% CI [+14.7, +41.9]。

第二批是 **100 张而不是 1000 张**。按本地 `score_final` 分层(低分段的删除率
是基线的 2.4 倍),再按 `层总数/层抽样数` 加权还原,每张标注的信息量约为
均匀抽样的两倍,评分成本只有五分之一。400 次模拟确认加权正确还原了真实
删除率。

规则栈自动删 131 张,其中 126 张是留片 —— **在唯一不可撤销的动作上错误率
96%**。`primary` 把它降到 15 张,少找到 1 张该删的,代价是 195 张进"再看"。
macro-F1 +14.6,95% CI [+6.8, +23.1]。

**`vlm_authority` 出厂值改为 `primary`。** 判官跑不跑,由你机器上的情况决定
(见下文「默认跑一次到底发生什么」);这里说的是它跑起来之后被允许做什么。

`maybe` 的含义是靠两次盲标测出来的,不是猜的:在摄影师判「留」的照片上,
58/60 的 `maybe` 是"裁剪后值得再看"(97%);在判「删」的照片上,13/16 是
真正的漏删(81%)。旧口径把每一个 `maybe` 都算作失分 —— 在这 394 张上,
那等于因为 179 个**正确答案**去惩罚 `primary`,足以把它从第一压到最后。

**这个权衡是真实的,而且该由你接受**:少毁 111 张照片、漏掉 1 张该删的、
多看 164 张。如果你宁可让工具删得果断、代价是丢片,`--vlm-mode off` 可以
退回纯规则栈。

**更新(v2.67):那个证据块到底值多少。** 判官看照片之前,会先拿到一块本地
检测器算出来的数字。这个设计从 v2.48 就在跑,从没被测过。四条臂,同一批
493 张盲标,除了送进去的证据以外完全一致:

| 随图片送出的证据 | macro-F1 | 毁掉留片 | 找到 cull |
|---|---|---|---|
| 技术项 —— 清晰度、高光溢出、人脸、连拍(出厂) | **0.695** | **21** | **28** |
| 构图项 —— 三分点、留白、图底分离、平衡…… | 0.666 | 40 | 29 |
| 两者都送 | 0.525 | 34 | 7 |
| 什么都不送 —— 从没人跑过的对照组 | 0.544 | 12 | 7 |

对出厂臂做配对自助:两者都送 −17.0 [−30.8, −1.5]、什么都不送 −15.1
[−28.9, −0.4],**显著更差**;构图项 −2.9 [−9.3, +3.3] 在 macro-F1 上分不
出来 —— 但依然被否,因为它**多毁 19 张留片(40 对 21)只换来多找到 1 张
cull**。macro-F1 是对称的,摄影师不是。

由此三点。**证据块值这个位置** —— 什么都不送要输 15.1 分且区间不跨零,这是
v2.48 那个设计管用的第一份证据。**证据不是越多越好** —— 两者都送比任何一半
都差,也比什么都不送更差,而且不是变胆小:它照样 cull 5.5% 的帧、和出厂臂
有 69% 的判决一致,但 cull 精确率从 0.58 塌到 0.17。十二个数字喂出来的不是
更懂行的评委,是更自信的错判。以及 **群体层面的判别力不等于逐帧可用的信号**
—— 构图指标把这位摄影师的 cull 分开了 −0.82σ,可把同样的数字交给判官,每一
次单帧判断反而更差。

结果是什么都没改。改掉的是"出厂值不再是猜的",以及一个新测试:出厂臂和
记录在案的胜出臂一旦对不上,测试就红。


---

**原结论(150 张):** 头号任务没有解决,规则没解决,模型也没有。

### 默认跑一次到底发生什么

这里写精确一点,因为这段话前两个版本都写错了,而且错在要紧的那一侧。
`pixcull run` 是**按你机器的状态**决定判官开不开,不是一个固定默认值:

| 你的机器 | 直接 `pixcull run` |
|---|---|
| 没有 MiniMax key | **纯本机,什么都不发送** |
| 有 key、从未同意 | 询问一次;拒绝或非交互运行都留在本机 |
| 有 key **且已记录同意** | **会上传** —— 运行时会打印一行说明 |

> **清掉 `MINIMAX_API_KEY` 环境变量并不足以强制本机运行。** 在 macOS 上,
> key 还会从钥匙串里查一次 —— 应用把它存在那里,好让没有 shell 环境的
> GUI 启动也能找到。只要钥匙串里有条目、而且之前同意过一次,
> `env -u MINIMAX_API_KEY pixcull run …` 照样会走云端。
> **`--vlm-mode off` 才是握得住的那个开关**,v3.69 起 `PIXCULL_VLM_MODE=off`
> 是同一个开关,方便脚本和 CI 使用。 运行开始前打印的那一行
> ——「Judging with MiniMax M3 — photos are uploaded」—— 是该读的东西。

也就是说:**一个 key 加一次同意,之后每次运行照片都会离开本机。**
`pixcull m3 consent --revoke` 撤销,`--vlm-mode off` 单次覆盖。

**权限是另一个开关,出厂为 `primary`:** 判官跑起来之后,两个方向都可以推翻
规则栈。另外两档给它的权限更小:

```bash
pixcull run shoot/ --vlm-mode minimax --vlm-authority rescue   # 只许推翻硬性剔除
pixcull run shoot/ --vlm-mode minimax --vlm-authority off      # 只打分和解释,决策归规则栈
```

v2.58 到 v2.64 之间它是 `off`,起因是一次 150 张的盲标:摄影师删的 10 张里判官
只找到 1 张,置信区间跨零。上文那 394 张盲标,是它重新回到 `primary` 的原因:
规则栈在那里删掉了 126 张留片,`primary` 只删 15 张。

那 150 张的盲标还带出两件不好听的事:

- **检测器 flag 不预测这位摄影师的删除。** 基线 6.7% 之下:
  `no_clear_subject` 命中 6.0%(0.9×,不如瞎猜)、`severely_underexposed`
  0%、`severely_blurry` 0%。而**完全没有 flag** 的那组删除率最高,8.3%。
- **被删的不是废片。** 它们比平均更锐、技术检查通过率更高、没有一张在连拍
  组里。唯一的判别量是构图。**这位摄影师删的是编辑上弱的照片** —— 检测器
  看不见,而模型本该补上这一块。

### 把边界拟合到你的眼睛 —— `pixcull calibrate`

规则栈给所有人发同一个 keep/cull 阈值。盲标那一卷里,它判了 53 张 cull,
而摄影师只删 10 张。

```bash
pixcull m3 label --folder shoot/ --limit 150        # 盲标,不花钱
pixcull run shoot/ --output run/ --vlm-mode off
pixcull calibrate --labels ~/Downloads/blind-review.json \
                  --scores run/scores.csv            # 只报告;--write 才写入
```

**先报告,后写入** —— 档案会改变之后每一次运行。第一次真实标定的结论是
**负面且有用的**:-0.080 的偏移移动了 26 个判决,却既没少砍也没多找到,
因为那 53 张 cull **全部由硬性 flag 触发**,而分数偏移碰不到 flag。

所以它不停在"没用",而是指出杠杆:

```
The threshold cannot help here. All 53 of the rule's culls fire on hard flags.
flags that fire often and predict your culls poorly (baseline 6.7%):
    no_clear_subject   fired 84, of those you culled 5  (6.0%, 0.9x)
```

证据够的时候,它会提出**按场景**的豁免 —— 单位是 `(flag, 场景)`,因为
`no_clear_subject` 对风光毫无意义、对人像却是关键。提案要求该场景至少触发
8 次:**一卷素材只是关于这一卷的事实**。采纳的豁免写进你的个人档案,不动
出厂默认,而且**只能放宽、不能收紧** —— 一份错档案最坏是留下一张该删的,
永远不会毁掉一张该留的。

标注是键盘驱动的:<kbd>K</kbd> 留、<kbd>X</kbd> 删、<kbd>U</kbd> 撤销上一张、
<kbd>S</kbd> 保存,断点续标 —— 因为一次有效的测量大约需要 1250 张。

### 数据集来源分层

owner 自己图库里的 **1102 张**照片进入过这套测量。它们的价值并不相等,
而这个差别正是整个仓库的故事:

| 来源 | 张数 | 可否作真值 |
|---|---|---|
| **盲标** —— 判决先于任何评分 | **494** | **可以** |
| 复核 —— 看着系统判决做的判断 | 103 | 只能做方向性结论(有选择偏倚) |
| 循环 —— 标注**就是**规则栈的判决 | 305 | 不可 |
| 循环 —— 标注**就是**管线的输出 | 200 | 不可 |

**一半不可用**,而那 505 张在被人核查之前,每一张看起来都像数据集。
盲标是唯一能给两个系统排名的一层;其中 150 张摄影师重判过第二遍,
**0 处不一致**,标签噪声接近于零。

机器侧:MiniMax M3 评分 408 张,本地管线跑过 1002 张(每张 72 个检测器列)。

### 在你自己的库上复现

```bash
pixcull m3 label --folder /path/to/shoot --limit 150   # 盲标,不花钱
pixcull run /path/to/shoot --output run/ --vlm-mode off
pixcull m3 eval --labels ~/Downloads/blind-review.json --scores run/scores.csv
```

支撑不了排名的样本,eval 会拒绝排名:标注抄自规则栈、样本里没有 `cull`
正例、某个模式一次都没触发、置信区间跨零 —— 每一种都给出一个具名的拒绝,
而不是一个数字。

## 致谢

**[MiniMax M3](https://www.minimaxi.com/)** 是本仓库全部云端测量背后的
视觉判官。这里的评估结果对它常常并不好看 —— 那正是评估的意义 —— 但有
必要明确说一句:**没有它,这些测量根本做不成**。800+ 帧评分、一个会先
输出 `<think>` 的推理模型(正因如此六轴评分才是可核查
的而不是只能相信),以及整个过程中一次都没有返回过格式错误的判定。

数字说规则栈赢的地方,说的是**一位在海岸与纪实题材上删除率约 7% 的摄影师**
身上的事实,不是对这个模型的普遍判决。下一次盲标说什么,这份 README 就
改成什么。

同样心存感激地用到:OpenAI CLIP、U²-Net(rembg)、InsightFace、
MediaPipe、pyiqa、FunASR/Paraformer、PySceneDetect。
