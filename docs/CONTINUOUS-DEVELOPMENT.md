# PixCull 4.0.0.dev1 开发预览

[200 项路线图](ROADMAP-200.md) · [操作指南](STUDIO-v3.175.md) · [模型配置](STUDIO-MODELS.md) · [正式下载 v3.170.0](https://github.com/ChrisChen667788/pixcull/releases/tag/v3.170.0)

## Studio · 4.0.0.dev1

[实机操作图集](video/studio/field-notes/README.md) · [31 秒工作台实录](video/studio/field-notes/studio.mp4) · [逐次耗时](video/studio/field-notes/voice.json)

| 从哪里开始 | 这次可以核对什么 | 回归入口 |
| --- | --- | --- |
| 选片助手 → 语音设置 → 中文快速 | 准备详情分开显示进程、识别库和权重耗时。重试清空旧记录。首次启动按需载入逐词对时依赖 | [本地识别](../pixcull/studio_recognizer.py) · [语音测试](../tests/test_studio_speech.py) |
| 拍摄与交付清单 → 拆分要求 | 中日英发布限制保留原文，条件尚未确认时，即使关联照片也不能提交 | [清单](../tests/test_studio_brief.py) |
| 预检存储卡 → 对照第二个来源 | 先核对同名和同路径。存在多种对应的副本只列份数，介质是否独立仍需人工判断 | [副本](../tests/test_studio_cards.py) |
| 合影逐人核查 → 跨人补查 | 可分别检查疑似漏检与未核对的人，拆分和合并后更新计数 | [界面](../tests/test_studio_browser.py) |
| 选片助手 → 个人模型 → 按任务核对 | 额度耗尽后可在原项目 60 秒内领取一次汇总，配置变更或过期后拒绝 | [模型](../tests/test_studio_models.py) |

在 Apple M1 Max 上交错启动修改前、后的识别进程，每次依次送入相同的合成中文改口、中文停止、日文与英文指令。本地 MLX Whisper small 中文快速模式首句解码中位耗时由 3.503 秒降到 1.539 秒，6 组共 48 次转写结果对应一致。系统缓存未清空。另测 3 次未预载操作，采集到预览中位耗时 5.276 秒，最长 8.858 秒。实录已剪辑，计时以独立记录为准。

轻量源码预览不含模型权重。可用 `PIXCULL_LOCAL_ASSETS` 指向自己获授权的兼容文件目录，详见[环境变量](USER-GUIDE.md)。完整安装包与正式版下载维持原状。

## 2026-12-31 · 历史回归

这份预览可从源码运行。建议在单独的 Python 3.12 环境中使用公开样片，保留现有稳定版和项目备份。需要联网或下载权重的可选功能请按相应设置单独启用。

```bash
python -m venv .venv-preview
source .venv-preview/bin/activate
python -m pip install .
pixcull serve --no-open
```

使用终端显示的本机地址进入工作台。首次试用可从 [公开样片](../samples/input) 导入，选择两个候选进行比片，检查交付预览，取消操作后复核原片。素材、服务和权限就绪之后再测试语音和个人模型。

| 场景 | 本次处理 | 回归入口 |
| --- | --- | --- |
| 选片与交付 | 保持交接页检索时的键盘焦点，统一待定复核、交付桶和剪贴板提示，补齐浏览器工作流 | [界面](../tests/test_interface.py) · [重放](../tests/test_studio_replay.py) |
| 多机位入库 | 对 JPEG 主图扫描数据核对结束标记，避免解码器容错掩盖传输中断 | [传输测试](../tests/test_studio_field.py) |
| 竖拍与镜像 | 核对八种 EXIF 方向，按正确方向展示成品并拦截未归一的交接预览 | [方向测试](../tests/test_studio_orientation.py) |
| 自动化 | 全部分析失败时，命令行返回非零状态。旧评分表不会充当本次成果 | [失败路径](../tests/test_dead_run_is_legible.py) |
| 语音 | 优先使用本机已缓存的 Paraformer、语音活动检测和标点模型 | [引擎测试](../tests/test_transcribe_real_engine.py) |
| 建筑与全景 | 支持 OpenCV 4 和 5 的两种直线检测返回格式 | [几何测试](../tests/test_studio_inspect.py) |
| Lightroom 边车 | 保留曝光、曲线、原有标题和说明。遇到不兼容的布局或检测到同期修改时停止写入 | [回写测试](../tests/test_xmp_catalogue.py) |
| 导出与回读 | 保留主线 darktable 历史保护，明确合成记录与校验文件编码 | [XMP](../tests/test_xmp_naming.py) · [编码](../tests/test_text_io_names_its_encoding.py) |

本次核对的 200 个目标中有 51 项已验收、141 项待专项验收、8 项局部实现。独立摄影师盲评、实体多机位长场次、真人重叠语音与原生双工仍需专门实测。受限客户人像夹具未随项目公开。公开样片和离线合成测试只验证对应路径。

## 历史下载注意事项

本次已逐一核对 47 个历史标签和 91 个下载附件的大小、摘要与包元数据，并在隔离目录中安装 46 个 wheel，调用它们声明的控制台入口。19 个可显示帮助，27 个缺少 Python 模块。入口可用只代表能够启动命令行。

### 恢复 v2.23.0 至 v2.43.3

这一区间有 27 个历史发布包缺少 `pixcull.cli`。旧的构建清单漏掉 Python 文件，直接从缺失文件的源码包再构建仍会失败。该清单已在 v2.43.4 修复。需要核对历史行为时，在独立目录中从对应 Git 标签直接生成 wheel。下面以 v2.43.3 为例。

```bash
git clone --depth 1 --branch v2.43.3 https://github.com/ChrisChen667788/pixcull.git pixcull-legacy-2433
cd pixcull-legacy-2433
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install build
python -m build --wheel
python -m pip install dist/pixcull-2.43.3-py3-none-any.whl
pixcull --help
```

已从 27 个原始标签对应的提交重建，并逐个验证控制台帮助入口。验证环境为 macOS、Python 3.12 和本机已有的兼容依赖。没有重新发布旧附件，也没有逐版本复测全部功能。日常使用建议选择上方的稳定版。

### 其他版本差异

- v2.46.0 与 v2.47.0 目前都指向 `f856bfc`，两个下载页的包版本均为 2.47.0。追溯 v2.46 源码请查看 [2e2b466](https://github.com/ChrisChen667788/pixcull/commit/2e2b466)，不要把 v2.46.0 标签当成一个独立的已构建版本。
- v2.22.0 只有 wheel 附件。v0.7.0 未附安装包，该标签的项目元数据仍写作 0.1.0。
- 历史标签与附件保持原样。新构建在生成发行物前核对源码、包元数据、版本通道与标签。

## 按开发主题查看

下列记录指向仓库内的实现或测试入口，便于复查早期阶段。当前验收结论以路线图为准。

<a id="studio-400-dev1"></a>
### Studio 4.0.0.dev1 · 工作台、个人模型与输出恢复

[test_interface.py](../tests/test_interface.py) · [test_version.py](../tests/test_version.py) · [test_release_rail.py](../tests/test_release_rail.py) · [test_build_appcast.py](../tests/test_build_appcast.py)

<a id="studio-400-review"></a>
### 同步预检与模型授权复测 · 4.0.0.dev1

[release_plan.py](../scripts/release_plan.py) · [studio_matrix.py](../scripts/studio_matrix.py)

<a id="studio-410-profiles"></a>
### 个人模型配置和能力检测 · 4.0.0.dev1

[test_studio_model_http.py](../tests/test_studio_model_http.py)

<a id="studio-430-plans"></a>
### 选片助手的操作对象与双尺寸输出 · 4.0.0.dev1

[release_plan.py](../scripts/release_plan.py)

<a id="studio-450-taste"></a>
### 偏好记录、分层规则与组内排序 · 4.0.0.dev1

[test_studio_browser.py](../tests/test_studio_browser.py) · [test_studio.py](../tests/test_studio.py)

<a id="studio-480-learning"></a>
### 4.8–4.9 本机偏好复核与拍摄清单原文

[test_studio_browser.py](../tests/test_studio_browser.py) · [test_studio.py](../tests/test_studio.py)

<a id="studio-4100-recall"></a>
### 拍摄清单、整组选片、换片与本机语音 · 4.10–4.12、5.0

[test_studio_browser.py](../tests/test_studio_browser.py) · [test_studio.py](../tests/test_studio.py)

<a id="studio-500-audio"></a>
### 5.0 本机语音与授权

[release_plan.py](../scripts/release_plan.py)

<a id="studio-500-signal"></a>
### 5.0 设备切换、收音间断与 5.1 多语种短指令

[test_studio_browser.py](../tests/test_studio_browser.py) · [test_studio.py](../tests/test_studio.py)

<a id="studio-510-streaming"></a>
### 本机增量字幕、中断续接与比片定位 · 5.1–5.5.1

[test_studio_browser.py](../tests/test_studio_browser.py)

<a id="studio-551-stop"></a>
### 多人现场的语音保护、补传与时钟核查 · 5.4.0–5.7.0

[test_studio_field.py](../tests/test_studio_field.py)

<a id="studio-552-acoustic"></a>
### 个人停止口令、三语复测和多机位现场核查

[release_plan.py](../scripts/release_plan.py) · [serve_app.py](../pixcull/report/serve_app.py)

<a id="studio-570-stages"></a>
### 现场阶段复核与主摄静默条 · 5.4.0、5.6.0–5.8.0

[test_studio_browser.py](../tests/test_studio_browser.py) · [test_studio.py](../tests/test_studio.py)

<a id="studio-580-field"></a>
### 语音打断、机身锁定与离线对账 · 5.4.0、5.5.1、5.6.0、5.8.0

[test_studio_browser.py](../tests/test_studio_browser.py) · [test_studio.py](../tests/test_studio.py)

<a id="studio-590-review"></a>
### 跨朗读的停止口令与二摄离线交接 · 5.4.0、5.5.1、5.9.0

[test_studio_browser.py](../tests/test_studio_browser.py) · [test_studio.py](../tests/test_studio.py)

<a id="studio-590-reconnect"></a>
### 语音时钟与断线续评 · 5.4.0、5.9.0

[test_studio_browser.py](../tests/test_studio_browser.py) · [test_studio.py](../tests/test_studio.py)

<a id="studio-next-100"></a>
### 从 5.4.0 到 11.14.1 的 100 项开发批次

[studio_replay.py](../scripts/studio_replay.py)

<a id="studio-card-restart"></a>
### 6.0.0 · 存储卡预检跨重启恢复

[test_studio_browser.py](../tests/test_studio_browser.py) · [test_studio.py](../tests/test_studio.py)

<a id="studio-card-media"></a>
### 6.0.0 · 预检后换盘与旧项目隔离

[test_studio_browser.py](../tests/test_studio_browser.py) · [test_studio.py](../tests/test_studio.py)

<a id="studio-people-matrix"></a>
### 2026-12-27 · 相邻帧确认、合影对照板与读卡等待

[test_studio_browser.py](../tests/test_studio_browser.py) · [test_studio.py](../tests/test_studio.py)

<a id="studio-voice-audit"></a>
### 2026-12-27 · 重叠停止、分题材复核与分光源参考

[test_studio_browser.py](../tests/test_studio_browser.py) · [test_studio.py](../tests/test_studio.py)

<a id="studio-overlap-night"></a>
### 实录背景干扰与工作台复核 · 本机开发记录

[release_plan.py](../scripts/release_plan.py)

<a id="studio-tone-map"></a>
### 6.13.0 · 旋转、镜像、拉直与裁切后的取样位置

[test_studio_browser.py](../tests/test_studio_browser.py) · [test_studio.py](../tests/test_studio.py)

<a id="studio-order-focus"></a>
### 商品交付、焦点包围、空间摄影与外修回流

[test_studio_browser.py](../tests/test_studio_browser.py) · [test_studio.py](../tests/test_studio.py)

<a id="studio-ingest-migrate"></a>
### 精修回流、片段与反馈

[test_studio_browser.py](../tests/test_studio_browser.py) · [test_studio.py](../tests/test_studio.py)

<a id="studio-event-audit"></a>
### 婚礼与赛事现场试用

[test_studio_field.py](../tests/test_studio_field.py) · [test_studio_exchange.py](../tests/test_studio_exchange.py) · [test_studio_browser.py](../tests/test_studio_browser.py) · [test_interface.py](../tests/test_interface.py)

<a id="studio-paired-track"></a>
### 2026-12-28 · 双卡对照、可取消的语音、配对交接与赛事评片

[studio_spoken_replay.py](../scripts/studio_spoken_replay.py)

<a id="studio-voice-recovery"></a>
### 语音改口恢复、多机位同名文件和成品边缘复核

[test_studio_field.py](../tests/test_studio_field.py) · [test_interface.py](../tests/test_interface.py) · [test_release_plan.py](../tests/test_release_plan.py) · [studio_spoken_replay.py](../scripts/studio_spoken_replay.py)

<a id="studio-zh-turns"></a>
### 2026-12-28 · 中文语音中止、改口与成品九点复核

[studio_spoken_replay.py](../scripts/studio_spoken_replay.py)

<a id="studio-sync-voice-audit"></a>
### 2026-12-29 · 同步样片重试、三语停止与双来源预检

[studio_spoken_replay.py](../scripts/studio_spoken_replay.py)

<a id="studio-stage-wildlife"></a>
### 2026-12-29 · 分环节计时、连拍复核与生态输出

[test_studio_privacy.py](../tests/test_studio_privacy.py)

<a id="studio-load-revisit"></a>
### 下一开发包的持续负载控制与 12.11.0–12.16.1 本机工作流

[test_studio_browser.py](../tests/test_studio_browser.py) · [test_studio.py](../tests/test_studio.py)

<a id="studio-color-masks"></a>
### 13.0.0–13.8.0 色彩、蒙版和同步例外

[test_studio_browser.py](../tests/test_studio_browser.py) · [test_studio.py](../tests/test_studio.py)

<a id="studio-album-archive"></a>
### 13.9.0–13.13.1 相册、回片和本机归档

[test_studio_browser.py](../tests/test_studio_browser.py) · [test_studio.py](../tests/test_studio.py)

<a id="studio-offline-client"></a>
### 14.0.0–14.8.0 离线审片与意见处理

[test_studio_browser.py](../tests/test_studio_browser.py) · [test_studio.py](../tests/test_studio.py)

<a id="studio-channel-dispatch"></a>
### 14.9.0–14.15.0 订单授权和渠道交付

[test_studio_browser.py](../tests/test_studio_browser.py) · [test_studio.py](../tests/test_studio.py)

<a id="studio-style-trials"></a>
### 15.0.0–15.5.0 个人规则对照与纠错

[test_studio_browser.py](../tests/test_studio_browser.py) · [test_studio.py](../tests/test_studio.py)

<a id="studio-assistant-gates"></a>
### 15.6.0–15.14.0 任务模型、分步确认与验收工具

[test_studio_browser.py](../tests/test_studio_browser.py) · [test_studio.py](../tests/test_studio.py)

<a id="studio-run-1229"></a>
### 本机组合回归、星野校准和独立归档

[test_release_plan.py](../tests/test_release_plan.py)

<a id="studio-round2-1229"></a>
### 人像、旅行与商品检查的资源优化和验证

[test_release_plan.py](../tests/test_release_plan.py) · [release_plan.py](../scripts/release_plan.py)

<a id="studio-macro-1229"></a>
### 焦点序列、补拍卡与降载回归

[test_studio_browser.py](../tests/test_studio_browser.py) · [test_studio.py](../tests/test_studio.py)

<a id="studio-layers-1229"></a>
### 合成图层、参考帧与边界定位

[test_studio_browser.py](../tests/test_studio_browser.py) · [test_studio.py](../tests/test_studio.py)

<a id="studio-spaces-1229"></a>
### 建筑机位、分层复核与交付修订

[test_studio_browser.py](../tests/test_studio_browser.py) · [test_studio.py](../tests/test_studio.py)

<a id="studio-xmp-1229"></a>
### 侧车预览、版本差异与本机资源对照

[test_studio_browser.py](../tests/test_studio_browser.py) · [test_studio.py](../tests/test_studio.py)

<a id="studio-retouch-1229"></a>
### 精修回片、分层交接与大批登记

[test_studio_browser.py](../tests/test_studio_browser.py) · [test_studio.py](../tests/test_studio.py)

<a id="studio-timecodes-1229"></a>
### 剪辑交接与完整候选

[test_studio_browser.py](../tests/test_studio_browser.py) · [test_studio.py](../tests/test_studio.py)

<a id="studio-holdout-1229"></a>
### 五题材独立快照与撤回重算

[test_studio_browser.py](../tests/test_studio_browser.py) · [test_studio.py](../tests/test_studio.py)

<a id="studio-focus-1229"></a>
### 工作台弹窗、文字扩展和键盘

[test_studio_browser.py](../tests/test_studio_browser.py) · [test_studio.py](../tests/test_studio.py)

<a id="studio-retry-1229"></a>
### 同步与导出异常恢复

[test_studio_browser.py](../tests/test_studio_browser.py) · [test_studio.py](../tests/test_studio.py)

<a id="studio-batch-1229"></a>
### 盲测、安装回退与批量输出降载

[test_studio_browser.py](../tests/test_studio_browser.py) · [test_studio.py](../tests/test_studio.py)

<a id="studio-intake-1229"></a>
### 同名卡、容量预演与拍摄组关联

[test_studio_browser.py](../tests/test_studio_browser.py) · [test_studio.py](../tests/test_studio.py)

<a id="studio-offline-1229"></a>
### 离线评片、换盘、低带宽与跨卡调度

[release_plan.py](../scripts/release_plan.py)

<a id="studio-wedding-1229"></a>
### 婚礼流程、机位比片与快修续做

[test_studio_browser.py](../tests/test_studio_browser.py) · [test_studio.py](../tests/test_studio.py)

<a id="studio-sport-1229"></a>
### 赛事核号、补帧和单人交接（本机开发）

[test_studio_browser.py](../tests/test_studio_browser.py) · [test_studio.py](../tests/test_studio.py)

<a id="studio-bird-1229"></a>
### 135 · 飞鸟原尺寸三处对照（本机开发）

[test_studio_browser.py](../tests/test_studio_browser.py) · [test_studio.py](../tests/test_studio.py)

<a id="studio-theatre-1229"></a>
### 舞台跨机位、剧场节目单、造型、合影、夜景与菜单历史

[test_studio_browser.py](../tests/test_studio_browser.py) · [test_studio.py](../tests/test_studio.py)

<a id="studio-facade-1229"></a>
### 建筑复拍 · 本机历史机位库与输出入口稳定性

[test_studio_browser.py](../tests/test_studio_browser.py) · [test_studio.py](../tests/test_studio.py)

<a id="studio-prism-1229"></a>
### 2026-12-29　色彩校样与客户多轮审片

[test_studio_browser.py](../tests/test_studio_browser.py) · [test_studio.py](../tests/test_studio.py)

<a id="studio-parcel-1229"></a>
### 2026-12-29　按渠道遮挡、撤权、隔离与独立交付核验

[test_studio_browser.py](../tests/test_studio_browser.py) · [test_studio.py](../tests/test_studio.py)

<a id="studio-history-1229"></a>
### 2026-12-29　个人比片回放、来源迁移与重算

[test_studio_browser.py](../tests/test_studio_browser.py) · [test_studio.py](../tests/test_studio.py)

<a id="studio-meter-1229"></a>
### 2026-12-29　按任务预览请求与项目共享额度

[test_studio_browser.py](../tests/test_studio_browser.py) · [test_studio.py](../tests/test_studio.py)

<a id="studio-steps-1229"></a>
### 多语种分步指令、收音暂停、分组撤销和五题材盲测

[test_studio_browser.py](../tests/test_studio_browser.py) · [test_studio.py](../tests/test_studio.py)

<a id="studio-pairfix-1229"></a>
### 双卡对照、语音试验、合影重叠与独立安装

[test_studio_voice_trial.py](../tests/test_studio_voice_trial.py) · [studio_readiness.py](../scripts/studio_readiness.py) · [studio_preview.py](../pixcull/io/studio_preview.py)

<a id="studio-decode-1229"></a>
### 首页启动和 RAW 同步预览的实测

[test_studio_browser.py](../tests/test_studio_browser.py) · [test_studio.py](../tests/test_studio.py)

<a id="studio-interrupt-1229"></a>
### 逐张暂停、预检取消与收音挂起

[studio_resource_trial.py](../scripts/studio_resource_trial.py)

<a id="studio-reconnect-1230"></a>
### 检测断连、重试与原片核对

[test_studio_browser.py](../tests/test_studio_browser.py) · [test_studio.py](../tests/test_studio.py)

<a id="studio-verdict-1230"></a>
### 判片未保存、移盘与交付前复核

[studio.css](../pixcull/report/templates/studio.css)

<a id="studio-ipc-1230"></a>
### 首段语音传输与命令停止

[studio_worker_fakes.py](../tests/studio_worker_fakes.py)

<a id="studio-accept-1230"></a>
### 2026-12-30 · 192 项离线专项复核

[test_studio_browser.py](../tests/test_studio_browser.py) · [test_studio.py](../tests/test_studio.py)

<a id="studio-credentials-1230"></a>
### 2026-12-30 · 个人模型凭据恢复、偏好回看、收音中断与双卡时间

[release_plan.py](../scripts/release_plan.py) · [roles.py](../pixcull/team/roles.py)

<a id="studio-batch-1231"></a>
### 2026-12-31 · 固定百项离线复核与项目冲突中心验收

[test_studio_browser.py](../tests/test_studio_browser.py) · [test_studio.py](../tests/test_studio.py)

<a id="acceptance-0101-0355"></a>
<a id="review-150-0101-0323"></a>
<a id="studio-150-1231"></a>
<a id="studio-history-1231"></a>
<a id="workbench-150-0101"></a>

[200 项核查范围](ROADMAP-200.md)
