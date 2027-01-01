# PixCull Studio 个人模型

打开本机工作台的「个人模型」，也可以从「助手」进入。默认使用本机规则，不读取其他项目的配置。可启用助手指令翻译，或单独验证模型能否接收合成图像。照片评分、修图和语音识别服务仍使用原有链路。

## 配置与切换

1. 点「新建配置」，选择服务商。预设会填入地址和建议协议。如需修改服务地址，改用「自定义服务」。核对你的密钥发行方、区域和域名，尤其注意 MiniMax 的不同域名。Azure 请填包含 `/openai/v1` 的资源根地址。
2. 输入 API Key。本机回环服务可以留空。点「获取模型」拉取当前服务实际返回的模型。结果超过 10 个时可搜索。服务商可能只提供部分列表，也可能列出不支持对话或未授权的模型。若查询失败，可手填 ID。Azure 要填部署名称，部分方舟账号要填推理接入点 ID。
3. 选择「指令翻译」「指令翻译与识图检测」或「仅识图检测」。指令授权上限可设为 1–20 条。填入便于识别的名称并「保存配置」。最多保存 32 份，可为同一服务商设置多个模型。建议先保存再检测。更换模型、服务或密钥后要重新检测。
4. 「仅检测」显示四项结果和每条耗时。通过后可直接启用，不会重复发送四条请求。「检测并启用」适合一次设置。检测失败即停止，后续项目保持未测。模型服务可能收取费用，程序不自动重试或切换到另一家服务。
5. 同一项目中，选择另一份已经检测通过的配置并点「启用模型」即可切换。只启用一个模型。「返回本机规则」撤销当前页面的全部临时授权，保留配置。「移除密钥」单独清除系统密钥。「删除」移除该配置及其系统密钥。移除本机副本不会在发行方吊销密钥。

## 识图兼容性

选择支持识图检测的分工，点「检测识图」并确认费用提示。程序随机变换红色方块的位置，最多发两张本机生成的 PNG。只检查协议、图像输入和左右判断。失败立即停止，显示已完成次数和用时。通过两题仍可能来自猜测，不能作为人像、审美或 RAW 分析的合格证明。检测不授予发送照片的权限，也不会启用对话。

## 数据边界

- 「保存配置」默认保存名称、模型、协议、地址、分工、上限及版本信息。密钥输入框遮挡显示，关闭时清空。只有主动勾选并保存，才将密钥存入受支持的系统密钥库。不可用时不降级到文件。请勿将密钥或客户资料写到名称、地址、模型 ID 或指令中。
- 配置和临时授权按本机用户隔离。系统密钥条目与配置版本、协议、地址和模型绑定。修改地址或协议会清空新输入的密钥。旧密钥不回填、不随新地址发送。远端必须用 HTTPS，禁止重定向。不要将本机服务转发给不可信用户。
- 合成检测分别考查英文失焦、中文闭眼、过曝和拒绝删除原片。每条必须返回唯一合法的 JSON 意图。通过只代表这组用例满足最低要求，不证明模型会识图、修片、语音对话或理解所有语言。
- 启用后，只向个人模型发送键入的指令和协议所需字段。语音草稿仅在本机解析，不附带照片、路径、项目内容或录音。能按本机规则解析的常用指令先在本机生成确认卡。启用个人模型后，其他合规描述才可能发给该服务。模型输出先映射到本机允许的操作，再生成预览。每次授权限当前项目 30 分钟，默认最多 20 条远端指令，失败请求也占用次数。四项文字探测、两项合成图探测和模型列表查询单独计算。次数限制不能保证费用金额。切换项目、刷新或过期后需重新检测。可先打开项目再启用。
- 超时先检查网络和本机模型加载。401 检查密钥，402 检查余额，403 检查服务区域或权限，404 检查地址、模型和接口，429 检查限流。503 返回等待时间时也会暂停发送。重新打开配置可在本机读取剩余秒数，倒计时结束后须手动重试。域名大小写、末尾点和默认端口的差异不会为同一模型新增每日额度。结构化输出不兼容时可换用 JSON 对象或提示词约束模式，客户端仍按同一规则严格校验。

## 接口与验证

| 模式 | 相对根地址的接口 | 适用场景 |
| --- | --- | --- |
| Chat Completions | `/chat/completions`、`/models` | JSON Schema、JSON 对象、提示词约束三种可选。MiniMax、DeepSeek、通义、Kimi、智谱、豆包、硅基流动、混元、OpenRouter 等按预设选择 |
| OpenAI Responses | `/responses`、`/models` | 使用 text.format 和 store=false |
| Anthropic Messages | `/messages`、`/models` | 使用 x-api-key 与 anthropic-version |
| Gemini generateContent | `/models/{id}:generateContent`、`/models` | 使用 x-goog-api-key，过滤不支持 generateContent 的模型 |
| Azure OpenAI v1 | `/chat/completions`、`/models` | 使用 api-key 与部署名称 |
| Ollama 原生 | `/chat`、`/tags` | 根地址 `http://127.0.0.1:11434/api`。兼容接口则使用 `http://127.0.0.1:11434/v1` |

本机候选版本验证中，MiniMax M3、M4 直连，OpenRouter 上的 DeepSeek V3.1（Chat、Responses、Messages）和本机 Ollama Qwen 3.5 0.8B 的四项指令检测通过。OpenRouter 对另一些模型拒绝访问。DeepSeek 直连可列出模型，推理返回 402。Gemini、Azure 等尚未通过原厂付费推理验收。

可重复执行离线协议测试，不需要密钥或外部网络。第二条需要安装 Playwright 和 Chromium。

```sh
python -m pytest -q tests/test_studio_models.py
python -m pytest -q tests/test_studio_browser.py -k 'model or provider'
```

参考各接口的请求定义见 [MiniMax](https://platform.minimax.cn/docs/api-reference/text-openai-api)、[DeepSeek](https://api-docs.deepseek.com/guides/json_mode)、[OpenAI](https://developers.openai.com/api/docs/guides/structured-outputs/)、[Anthropic](https://platform.claude.com/docs/en/api/messages/create)、[Gemini](https://ai.google.dev/api/generate-content)、[Azure](https://learn.microsoft.com/en-us/rest/api/aifoundry/azureopenai/chat) 和 [Ollama](https://docs.ollama.com/api/chat)。
