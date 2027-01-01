# PixCull 新手操作流程指南

> **20 分钟从 0 到选完 200 张照片** —— 不需要 ML 背景,跟着步骤走就好。
> 截图全部来自真机 demo run(`/Volumes/<drive>/100CANON/` 真实 Canon
> 卡数据 200 张照片),不是 mockup。

---

使用 v3.170.0 源码或安装包时，可在本机服务打开 [专业摄影工作台](STUDIO-v3.170.md)。本机中文首页进入工作台，原有上传页保留在 `/?classic=1`。以下安装命令针对已发布版本。

## 1. 安装(一次性)

PixCull 从 PyPI 安装,Python 3.11–3.13,macOS(Apple 芯片)、Windows、Linux 都可以。
Intel 芯片的 Mac 装不上:torch 在 2.2.2 之后不再出 x86_64 的 macOS 安装包。

```bash
pip install pixcull
pip install 'pixcull[face]'   # 可选:人脸、闭眼、脸部模糊检查(MediaPipe)
pixcull serve                 # 打开浏览器,默认 http://127.0.0.1:8770
```

没有桌面的 Linux(服务器、容器)还要装两个系统库,否则第一次运行会停在
`libGL.so.1`:`sudo apt-get install libgl1 libglib2.0-0`。

目前没有 Homebrew、`.dmg`、`.msi` 或 AppImage 安装包,
[release 页面](https://github.com/ChrisChen667788/pixcull/releases) 上只有
wheel 和源码包。

### 从源码运行(给开发者)

```bash
git clone https://github.com/ChrisChen667788/pixcull
cd pixcull
python3 -m venv .venv
source .venv/bin/activate
pip install -e .
python scripts/serve_demo.py     # 默认在 http://127.0.0.1:8770
```

---

## 2. 上传第一批照片

打开 PixCull,第一眼看到上传页:

![upload page](screenshots/05-upload-page.png)

**三种上传方式,任选其一:**

1. **拖文件夹** —— 把整个 `100CANON/` 文件夹拖到中间的虚线框
2. **本地浏览** —— 点 **"📁 浏览本地文件夹"**,选择 SD 卡 / 移动硬盘上的目录
3. **直接路径** —— 命令行 `pixcull run /path/to/photos`

支持格式:JPEG / PNG / TIFF / HEIC / DNG / RAW(CR2/CR3/NEF/ARW/RAF/ORF/RW2)。

**配额:** 默认不限张数,上传页状态栏会标出 `⚡ DEV`。代码里留着
一道配额闸门(Free 每月 100 张,Pro / Studio / Lifetime 不限量),只有设
`PIXCULL_DISABLE_QUOTA=0` 才会启用。

---

## 3. 等分析跑完(时间取决于照片数和机器)

后台依次跑:

| 阶段 | 做什么 | 单图耗时 |
|---|---|---:|
| 1️⃣ EXIF | 读机型、拍摄时间、GPS | ~10ms |
| 2️⃣ 人脸 + 锐度 | MediaPipe 人脸检测(需 `pixcull[face]`)+ Laplacian | ~80ms |
| 3️⃣ 美学评分 | CLIP-IQA + LAION aesthetic | ~120ms |
| 4️⃣ 规则栈 | 决策"keep / maybe / cull" | ~5ms |
| 5️⃣ Rescorer(默认关闭) | sklearn HistGradientBoosting 复核边缘案例,`--rescorer-mode adjudicate` 才会改判决 | ~3ms |
| 6️⃣ Burst 聚类 | DINOv2 向量的余弦相似度 + 拍摄时间间隔 | ~2ms |

200 张照片 ≈ 5-8 分钟(取决于机器)。每张照片都会完整分析一遍;连拍组里会按总分、清晰度、
有没有闭眼、眼睛睁开的程度综合挑一张标成代表帧,结果页可以把连拍折叠成一堆,但这不会少分析任何一张。

---

## 4. 主网格 —— 你的"选片工作台"

跑完后自动跳到 `/results/<run_id>`:

![results grid](screenshots/01-results-grid.png)

**左上角 stats:** keep / maybe / cull 计数 + 用时
**左侧 Library 侧栏:** 按 decision / scene / style / faces / location /
burst / cull reason / Active Learning 过滤
**中间网格:** 每张照片一张卡,角标小圆点表示决策
**右上角工具栏:** 视图密度 S/M/L · 主题 · 命令面板 ⌘K

### 命令面板(⌘K / Ctrl+K)

需要找某个动作?按 ⌘K 弹出:

![cmd-k palette](screenshots/02-cmdk-palette.png)

模糊搜索功能名,Enter 直接触发 —— 比鼠标找按钮快 3 倍。

---

## 5. Lightbox —— 单张审查

点任意卡(或聚焦后回车):

![lightbox](screenshots/03-lightbox.png)

**核心控制:**
| 键 | 动作 |
|---|---|
| `←` 或 `k` | 上一张 |
| `→` 或 `j` | 下一张 |
| `1` `2` `3` | 标 keep / maybe / cull |
| `z` | 切换 1:1 焦点检查(查锐度) |
| `\` | 一键对比同 burst 组(v0.12-P1-2) |
| `H` | 切换 EXIF + 直方图 overlay(v0.12-P1-3) |
| `Esc` | 关闭 |

注意:连拍对比视图(按 `\` 打开)里 `j`/`k` 与网格一致,`j` 是下一张、`k` 是上一张;
方向键在两处一致。

**底部时间线(4px,鼠标移上去变粗):** 按住拖动可以在所有可见照片间无缝 scrub —— 婚礼连拍 200 张的快速预览利器(v0.11-P1-1)。

**Inspector(右侧面板):** 6 轴评分 · DeepSeek 二审 · 视觉相似度 chip 点开查看 V1/V2/blend 细分(v0.13-P1-2)。

### iPad / 平板模式

同 lightbox 在 iPad 宽度上的样子:

![lightbox ipad](screenshots/13-lightbox-ipad.png)

支持双指捏合缩放、单指拖动平移、上下滑关闭。震动反馈(v0.12-P1-4)只在 iOS Companion
原生应用里有,网页版 lightbox 没有。

---

## 6. 批量选片 —— Marquee Select

在网格空白处按住鼠标拖一个矩形,松开后所有框选的卡进入"已选"状态:

![marquee select](screenshots/14-marquee-select.png)

底部弹出工具栏:**Keep · Maybe · Cull · 入桶 · 取消**

`⌘A` 全选当前可见,`Esc` 取消。Lightroom Library 模块的标杆体验(v0.11-P1-2)。

---

## 7. AI 判断为什么 —— Confidence Modal

### 鼠标悬停 maybe 边缘卡

判决为 `maybe` 的卡(流水线没拿定主意的那些),悬停弹出小 popover,显示**置信度** + **top reasons**(同 burst 组对比、最弱轴等)—— 帮你 1 秒判断"信 model 还是自己再看"。可"不再显示"per-run 关闭(v0.13-P0-3)。

这里原有一张截图,拍的是 v3.76 之前的触发条件(总分落在 0.45–0.55),那个状态现在不会再出现,所以撤下了。

六轴星级和逐张读解在 lightbox 的信息栏里。v0.13 的六轴归因热力图(lightbox 里按 `A`)在 v3.78 删除:六张图一模一样,而且轴评分器读的是表格指标、不看像素,热力图解释的是另一个模型。

---

## 8. 输出 —— Buckets + Share + 导出

### 交付桶(Delivery Buckets)

点右上角浮动的 **交付桶** 按钮(可拖动位置)打开桶面板。每个桶可以:
- 拖 keep 卡进来分组(婚礼前 / 仪式 / 接待 / 出场)
- 一键导出 ZIP
- 复制文件名(给后期发指令)
- 拖动重排顺序(v0.12-P1-1)

![buckets empty state](screenshots/11-buckets-empty.png)

### 客户分享链接

在 **📥 导出** 菜单里点 **🔗 客户分享链接**,生成只读 URL + QR:

![share portfolio](screenshots/06-share-portfolio.png)

客户用任何设备打开,只看到你 keep 的部分,可点开看大图、留言;无法看到 maybe / cull —— v0.7-P1-4。

### 导出工程文件

工具栏 **📥 导出** 下拉:
- **下载 XMP**(zip 包,解压到原图旁边,Lightroom / Capture One 直接读)
- **写到原图旁边** / **内嵌到原图(单文件)**:只有直接分析本机文件夹、原图留在原地的
  run 才有这两项(上传进来的只是副本,写不回原图);内嵌需要 exiftool,会修改原图
- **下载 CSV** / **结构化 CSV** / **下载 JSON**(全字段 + 你的标注,做后续分析)
- **📔 导出相册**(独立 HTML 相册,不需要 PixCull 运行;默认只含 keep,Shift-点含 keep + maybe)

---

## 9. 历史 + 偏差审计

### /history 时间线

所有跑过的 run 按时间排序:

![history timeline](screenshots/07-history.png)

每个 run 卡显示决策分布 + 缩略图 + 跳回 grid 链接(v0.7-P2-4 + v0.11-P1-5 reveal 动效)。

### /admin/bias 偏差审计(v0.13-P0-4)

`/admin/bias` 聚合所有 run 的标注,按 scene / time-of-day / aperture 分桶,红色高亮 > 1.5σ 的异常
(某个维度至少要有 3 个够数据的分桶,才会在这个维度上找异常):

![bias dashboard](screenshots/15-bias-dashboard.png)

例如发现 "rescorer 在 *夜景人像* 上 cull rate 38% (全局 22%) — 模型可能过严"。可点 **↻ 刷新** 强制重建缓存,也可 `/admin/bias.md` 导出 markdown 给客户看(v0.13-P2-2)。

---

## 10. 高级 —— 协作 + Tethered Live

### LAN 协作会话

**📥 导出** 菜单里点 **📡 协作会话** → 生成会话 URL + QR → 第二摄 / 编辑扫码加入。

链接用的是你此刻打开页面的地址。`pixcull serve` 默认只监听本机(127.0.0.1),别的设备连不上;
要协作,主摄用 `pixcull serve --host 0.0.0.0` 启动(只在信得过的局域网里这么做,没有登录验证),
再用本机的局域网 IP 打开结果页,然后生成链接。

工作流:
1. 主摄 PixCull 跑分(host 角色)
2. 编辑师扫码或粘贴 URL → 浏览器自动 join(guest 角色)
3. 两边任意一方改决策 → 对方页面每 5 秒拉取一次改动
4. 冲突时弹出解析 UI,可选 "保持我的" / "接受对方"

只在同一个局域网里能用。代码里有一个 WebRTC 直连模块(v0.11-P0-3),但目前没有任何地方调用它,
跨网络协作做不到。

### Tethered Live

![tether panel](screenshots/09-tether.png)

`/tether` 启动后,选一个文件夹监听(通常是 Canon EOS Utility 的实时下载目录)。新照片落地秒级被分析,grid 实时刷新 —— 婚礼仪式现场盯片用(v0.7-P2-2)。

### /admin/perf 性能仪表板

![admin perf](screenshots/10-admin-perf.png)

`/admin/perf` 显示服务进程占用的内存、每个 run 占的磁盘和剩余磁盘空间(v0.9-P2-2),
大批量跑完后看存储够不够用。各阶段耗时、缓存命中率、GPU 利用率这里没有。

---

## 11. 移动 + 主题

### iOS Companion(`mobile/PixCullCompanion/`)

iPhone / iPad 端独立 SwiftUI 应用,在 App 的设置页手动填主机地址(例如 `http://192.168.1.42:8770`,
主机同样要用 `--host 0.0.0.0` 启动):
- 实时浏览主摄的当前 run
- 滑动 / 点按 keep/cull(带 haptic 反馈)
- 同步标注回主端

### 浅色主题

右上角的主题按钮在 深色 → 浅色 → 跟随系统 之间循环切换(默认跟随系统),选择记在浏览器里:

![light theme](screenshots/12-light-theme.png)

浅色主题是 v0.9-P2-1 加的。

### 手机网格

任何 ≤ 640px 视口自动切换到 2 列布局:

![mobile grid](screenshots/08-mobile-grid.png)

底部弹出式 Inspector 抽屉(LR Mobile Library 风),拇指可触 keep/cull(v0.7-P1-2)。

---

## 12. 语言

结果页(选片工作区)有下面 13 种语言;上传、历史、管理、联机拍摄、垂类等其他页面
目前只有中文和英文(v3.102 起),选了别的语言时这些页面显示中文。

页面语言按这个顺序决定:

1. URL 里的 `?lang=`,例如 `/results/<id>?lang=en_US`,选过之后会记住
2. 之前记下的选择(`pixcull_lang` cookie)
3. 环境变量 `PIXCULL_LANG`
4. 浏览器语言

结果页顶部的语言按钮在 13 种语言之间循环切换,其他页面也会跟着换:

```
zh_CN  en_US  ja_JP  ko_KR  es_ES        ← v0.10
de_DE  fr_FR  it_IT                       ← v0.11
pt_BR  nl_NL  tr_TR  ru_RU  ar_SA        ← v0.12
```

阿拉伯文 RTL 布局支持(v0.12-P2-2)。

---

## 13. 故障排查

| 症状 | 检查 | 修复 |
|---|---|---|
| 上传后页面卡在"正在分析…" | `ps aux \| grep pixcull` | kill 旧进程,重启服务 |
| Lightbox 图模糊 | 还在看预览尺寸 | 点图片或按 `z` 进入 1:1,会换成 3600px 的版本(打开 lightbox 后已在后台预加载) |
| 协作会话连不上 | 服务只监听本机,或链接里是 127.0.0.1 | 用 `pixcull serve --host 0.0.0.0` 启动,用局域网 IP 打开页面后重新生成链接;仍不通再查防火墙 |
| 标注没保存 | 磁盘满或权限 | `df -h ~` + `ls -la ~/.pixcull/runs/`(源码运行时是 `/tmp/pixcull_demo/`) |
| 模型加载慢 | 第一次运行要下载 CLIP、DINOv2、U²-Net、美学评分和 InsightFace 人脸模型 | 时间看网速;下载完以后直接读本机缓存 |

---

## 14. 下一步

* **进阶**: 风格 V2 训练 —— **📥 导出** 菜单里的 `🎨 训练风格模型` 把这次 run 里所有 keep 当参考,
  给同一次 run 的每张照片算一个风格距离。它只作用于这次 run,下次扫照片不会用它打分;
  想让你的修正影响以后的判决,用 `pixcull personalize learn`。
* **批量回写**: 用 `pixcull export <run> --target alongside` 把决策写回原图 XMP sidecar,Lightroom / Capture One 直接读(`--format xmp` 本来就是默认值)。
* **CI 集成**: 先用 `scripts/eval_rescorer.py ... --json-out artifacts/rescorer_eval.json` 出评测结果,
  再跑 `scripts/ci_rescorer_regression.py artifacts/rescorer_eval.json` —— 每次模型重训自动对照 baseline,
  recall@5 掉超过 1% 就返回非零。

---

## 15. 环境变量

PixCull 读取下面这些环境变量,**只有这些**。设了别的名字,程序不会用,
从 v3.69 起 `pixcull run` 会提醒你,并给出最接近的真名。

标 ⚠ 的几条决定「照片会不会离开这台机器」。这一条是 v3.69 补的:
`--vlm-mode off` 原本只是命令行参数,而 `PIXCULL_VLM_MODEL`、
`PIXCULL_VLM_API_KEY`、`PIXCULL_VLM_WORKERS` 都存在 —— 于是
`PIXCULL_VLM_MODE` 既是最自然的猜法,又和一个真名只差一个字母,
而设了它没有任何效果、也没有任何提示。现在它是真的了。

| 变量 | 作用 |
|---|---|
| `PIXCULL_ADVISE_CULL` | include culled frames in the advice pass |
| `PIXCULL_API_CORS_ORIGINS` | allowed CORS origins for the review server |
| `PIXCULL_API_KEY` | API key for the containerised server |
| `PIXCULL_APPCAST_URL` | Sparkle appcast URL for the desktop app |
| `PIXCULL_ASPECT_GUARD` | aspect-ratio guard in near-duplicate matching |
| `PIXCULL_AUDIO_MODEL` | path to an audio event model (.onnx) for `pixcull video` |
| `PIXCULL_AUDIO_SYNC` | enable audio-to-moment sync |
| `PIXCULL_AXIS_GROUPS` | axis grouping strategy |
| `PIXCULL_BURST_MULTI_IMAGE` | send a whole burst to the judge in one call |
| `PIXCULL_CONSISTENCY_DRAWS` | repeat draws for the consistency measurement |
| `PIXCULL_CRITIQUE_EXEMPLARS` | exemplar bank for the critique pass |
| `PIXCULL_DEBUG` | verbose server logging |
| `PIXCULL_DEMO_ROOT` | root the demo server serves from |
| `PIXCULL_DETECTOR_CACHE` | detector cache on/off |
| `PIXCULL_DETECTOR_CACHE_DIR` | detector cache location |
| `PIXCULL_DISABLE_QUOTA` | bypass the licence quota (development) |
| `PIXCULL_ENV` | environment name reported in telemetry |
| `PIXCULL_FACE_IDENTITY` | Set to `off` before starting the pipeline or server to disable face identity embeddings, clustering and centroid matching. Existing files are retained. |
| `PIXCULL_INLINE_ROWS` | how many rows the first paint inlines |
| `PIXCULL_LIBRARY_DIR` | cross-run library index location |
| `PIXCULL_LOCAL_ASSETS` | Optional model directory for the lightweight build. Keep the expected relative paths. Bundled files take precedence. |
| `PIXCULL_LANG` | page language for the server-rendered pages (`en_US`, `zh_CN`, or another supported locale) |
| `PIXCULL_LICENSE_API` | licence server base URL |
| `PIXCULL_LLM_BUDGET_YUAN` | daily cloud-judging spend ceiling |
| `PIXCULL_LUTS_DIR` | folder of .cube LUTs for the video grade menu (default ~/.pixcull/luts) |
| `PIXCULL_LOG_LEVEL` | logging level |
| `PIXCULL_MEASURE_STRIP` | measure the film-strip effect |
| `PIXCULL_MLX_DEVICE` | Set to `cpu` to run Studio MLX speech recognition on the CPU. Unset uses the device selected by Studio. |
| `PIXCULL_MLX_WHISPER_MODEL` | MLX Whisper model id for transcription |
| `PIXCULL_NL_EXPLAIN` | natural-language explanations on/off |
| `PIXCULL_NL_MODEL_PATH` | local GGUF model for explanations |
| `PIXCULL_NOTARY_PROFILE` | notarytool keychain profile (release only) |
| `PIXCULL_NO_AUTO_INDEX` | skip adding the run to the library index |
| `PIXCULL_PLUGINS_AUTOLOAD` | autoload plugins on start |
| `PIXCULL_PORT` | port for the screenshot capture server |
| `PIXCULL_RAW_TRANSCODER` | RAW transcoder backend |
| `PIXCULL_REEL_CAPTION` | reel captioning on/off |
| `PIXCULL_REEL_VLM` | on/off (default off): caption a reel's best frame with a local BLIP model |
| `PIXCULL_REQUIRE_MODELS` | tests: missing model weights fail instead of skipping (CI real-model lane) |
| `PIXCULL_RESOLUTION_ROUTER` | resolution routing strategy |
| `PIXCULL_SENTRY_DSN` ⚠ | Sentry DSN for error reporting |
| `PIXCULL_SIGN_IDENTITY` | codesign identity (release only) |
| `PIXCULL_SMOKE_RUN` | run directory for the visual smoke test |
| `PIXCULL_STRIPE_WEBHOOK_SECRET` | Stripe webhook secret (licence issuing) |
| `PIXCULL_SYNC_DIR` | multi-machine sync directory |
| `PIXCULL_TELEMETRY` ⚠ | telemetry on/off |
| `PIXCULL_TEST_DEMO_ROOT` | demo root for fixture generation |
| `PIXCULL_TEST_RUN` | run id for fixture generation |
| `PIXCULL_TETHER_XMP` | write XMP sidecars in tether mode |
| `PIXCULL_UNSPLASH_PING` ⚠ | allow the Unsplash reachability ping |
| `PIXCULL_USER` | current user for multi-user runs |
| `PIXCULL_VERTICAL_AXIS_PRIOR` | per-vertical axis prior on/off |
| `PIXCULL_VLM_API_KEY` ⚠ | API key for the cloud judge |
| `PIXCULL_VLM_MODE` ⚠ | off | minimax | local — WHETHER PHOTOGRAPHS ARE UPLOADED |
| `PIXCULL_VLM_MODEL` | captioning model id |
| `PIXCULL_VLM_WORKERS` | concurrent cloud-judge workers |
| `PIXCULL_WECHAT_APIV3_KEY` | WeChat Pay APIv3 key (licence issuing) |
| `PIXCULL_WORKERS` | worker processes for analysis |

想让一次运行完全不出网,两种写法等价:

```bash
pixcull run <folder> --vlm-mode off
PIXCULL_VLM_MODE=off pixcull run <folder>
```

---

## 设计思想

PixCull 不是"AI 替你选片",而是 "AI 把不重要的 60% 卡过滤掉,让你把人类时间花在剩下 40% 真正需要判断的临界案例上"。

每张照片的 AI 分数都解释自己 —— 六轴星级 / 逐张读解 —— 你永远知道它为什么这么判。

**云端判官是否开启,取决于你这台机器上有没有 MiniMax key,不是一个固定的默认值**:

| 你的机器 | 一条裸 `pixcull run` |
|---|---|
| 没有 MiniMax key | **全程本机,什么都不外发** |
| 有 key、从没授权过 | 先问一次;拒绝、或任何非交互式运行,都留在本机 |
| 有 key **且**授权已记录 | **会上传** —— 运行时会打印出来 |

`--vlm-mode off` 不会把照片发出去。规则栈判决不联网(v2.72 起由测试守住);已经下载到本机的
模型,加载时也不联网(v3.89 起由测试守住)。第一次运行要下载模型,这一步需要联网。
标注永远归你。

> **注意:清掉 `MINIMAX_API_KEY` 环境变量并不足以强制本地运行。**
> macOS 上 `api_key_from_env()` 在环境变量为空时会回落到钥匙串
> (`security find-generic-password -s MINIMAX_API_KEY`),因为 App 把 key 存在
> 那里,好让从图形界面启动、没有 shell 环境的进程也能找到。所以
> `env -u MINIMAX_API_KEY pixcull run ...` 照样会走云端 —— 只要钥匙串里有
> key、而且你之前同意过一次。
>
> **可靠的开关是 `--vlm-mode off`。** 运行前那一行
> "Judging with MiniMax M3 — photos are uploaded" 会如实告诉你走的是哪条路,
> 值得在按回车之后扫一眼。
> (v3.56 补 —— 我自己在验证发布产物时就踩了这个坑,上传了 6 张样例图。)


> 这一行原来写的是"云端判官默认开启",少了 key 这个前提,是错的。
> `cli.py` 里写得很清楚:`vlm_mode = "minimax" if api_key_from_env() else "off"`。
> 一个刚 `pip install` 的人没有 key,跑的是全本地。v3.55 更正。

— *陈浩睿 · 2026-2027*
