"""Small, non-streaming text and synthetic vision adapters for Studio. No redirects, SDK logs or retries."""

import http.client
import json
import math
import re
import ssl
import time
from email.utils import parsedate_to_datetime
from urllib.parse import urlencode, urlsplit

# (stable id, group, display name, base URL, wire format)
PRESETS = (
    ("custom", "自定义", "自定义服务", "", "chat"),
    ("minimax", "国内", "MiniMax", "https://api.minimax.cn/v1", "plain"),
    ("minimaxi", "国内", "MiniMax · minimaxi.com", "https://api.minimaxi.com/v1", "plain"),
    ("deepseek", "国内", "DeepSeek", "https://api.deepseek.com/v1", "json"),
    (
        "qwen",
        "国内",
        "阿里云百炼 · 通义千问",
        "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "json",
    ),
    ("kimi", "国内", "Kimi · 月之暗面", "https://api.moonshot.cn/v1", "json"),
    ("glm", "国内", "智谱 GLM", "https://open.bigmodel.cn/api/paas/v4", "json"),
    ("doubao", "国内", "火山方舟 · 豆包", "https://ark.cn-beijing.volces.com/api/v3", "plain"),
    ("silicon", "国内", "硅基流动", "https://api.siliconflow.cn/v1", "json"),
    ("hunyuan", "国内", "腾讯混元", "https://api.hunyuan.cloud.tencent.com/v1", "plain"),
    ("openai", "国际", "OpenAI", "https://api.openai.com/v1", "responses"),
    ("claude", "国际", "Anthropic · Claude", "https://api.anthropic.com/v1", "anthropic"),
    (
        "gemini",
        "国际",
        "Google · Gemini",
        "https://generativelanguage.googleapis.com/v1beta",
        "gemini",
    ),
    ("azure", "国际", "Azure OpenAI", "", "azure"),
    ("global", "国际", "MiniMax Global", "https://api.minimax.io/v1", "plain"),
    ("router", "国际", "OpenRouter", "https://openrouter.ai/api/v1", "plain"),
    ("groq", "国际", "Groq", "https://api.groq.com/openai/v1", "json"),
    ("mistral", "国际", "Mistral", "https://api.mistral.ai/v1", "json"),
    ("ollama", "本机", "Ollama", "http://127.0.0.1:11434/api", "ollama"),
    ("lmstudio", "本机", "LM Studio", "http://127.0.0.1:1234/v1", "chat"),
)
PROTOCOLS = {
    "chat": "Chat Completions · JSON Schema",
    "json": "Chat Completions · JSON 对象",
    "plain": "Chat Completions · 提示词约束",
    "responses": "OpenAI Responses",
    "anthropic": "Anthropic Messages",
    "gemini": "Gemini generateContent",
    "azure": "Azure OpenAI v1 · Chat",
    "ollama": "Ollama 原生",
}
LOCAL = {"127.0.0.1", "::1", "localhost"}


class ModelError(ValueError):
    """Only safe, fixed messages may cross the Studio boundary."""

    def __init__(self, message, *, code="model_error", retry_after=0):
        super().__init__(message)
        self.code = code
        self.retry_after = retry_after

    def public(self):
        result = {"error": str(self), "code": self.code}
        if self.retry_after:
            result["retryAfter"] = self.retry_after
        return result


def _retry_after(value, *, now=None):
    """Bound an untrusted HTTP delay. Never schedule a retry."""
    value = (value or "").strip()
    if re.fullmatch(r"[0-9]+", value):
        seconds = int(value.lstrip("0")[:10] or "0")
    else:
        try:
            date = parsedate_to_datetime(value[:100])
            if date.tzinfo is None:
                return 30
            seconds = math.ceil(date.timestamp() - (time.time() if now is None else now))
        except (TypeError, ValueError, OverflowError, OSError):
            return 30
    return max(1, min(seconds, 86400))


def endpoint(url):
    try:
        parts = urlsplit(url)
        host = parts.hostname
        if (
            host
            and (parts.scheme == "https" or (host in LOCAL and parts.scheme == "http"))
            and parts.port != 0
            and len(url) <= 512
            and re.fullmatch(
                r"https?://(?:[a-zA-Z0-9.-]+|\[::1\])(?::\d+)?(?:/[\w.~-]*)*", url, re.ASCII
            )
            and not set(parts.path.split("/")) & {".", ".."}
        ):
            return parts
    except ValueError:
        pass
    raise ModelError("请输入 HTTPS 根地址，不含凭据、参数或片段。本机可用 HTTP")


def valid_id(name):
    return (
        isinstance(name, str)
        and re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_./:@+-]{0,159}", name)
        and not name.startswith("sk-")
    )


def settings(data, listing=False):
    from pixcull.studio_budget import parse

    preset = data.get("preset", "custom")
    protocol = data.get("protocol", "chat")
    url = data.get("endpoint", "").strip().rstrip("/")
    model = data.get("model", "").strip()
    endpoint(url)
    if protocol not in PROTOCOLS or preset not in {item[0] for item in PRESETS}:
        raise ModelError("请选择有效的服务商与协议")
    expected = next(item[3] for item in PRESETS if item[0] == preset)
    if expected and url != expected:
        raise ModelError("预设地址已更改，请改用自定义服务并重新输入密钥")
    if not listing and (
        not valid_id(model) or (protocol == "gemini" and not re.fullmatch(r"[\w.-]+", model))
    ):
        raise ModelError("请输入模型 ID，不要填写地址或密钥")
    limit = data.get("requestLimit", 20)
    role = data.get("role", "commands")
    if type(limit) is not int or not 1 <= limit <= 20 or role not in ("commands", "vision", "both"):
        raise ModelError("请指定模型分工与每次授权的请求上限（1 至 20 次）")
    return {
        "endpoint": url,
        "protocol": protocol,
        "preset": preset,
        "model": model,
        "role": role,
        "requestLimit": limit,
        "budget": parse(data.get("budget")),
    }


def _response_object(pairs):
    # Reject ambiguity in the provider envelope as well as the inner intent.
    # Otherwise json.loads silently discards earlier errors, choices or usage.
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError
    return result


def _invalid_constant(_):
    raise ValueError


def _request(cfg, route, body=None):
    target = endpoint(cfg["endpoint"])
    key = cfg.get("secret", "")
    protocol = cfg.get("protocol", "chat")
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    if (not key and target.hostname not in LOCAL) or (
        key and not re.fullmatch(r"[!-~]{1,4096}", key)
    ):
        raise ModelError("请填写有效的 API Key，只有本机服务可以留空", code="authentication")
    if protocol == "anthropic":
        headers["anthropic-version"] = "2023-06-01"
    if key:
        header = {"anthropic": "x-api-key", "gemini": "x-goog-api-key", "azure": "api-key"}.get(
            protocol, "Authorization"
        )
        headers[header] = ("Bearer " if header == "Authorization" else "") + key
    transport = (
        http.client.HTTPSConnection if target.scheme == "https" else http.client.HTTPConnection
    )
    conn = transport(target.hostname, target.port, timeout=22)
    try:
        payload = json.dumps(body).encode() if body is not None else None
        conn.request(
            "POST" if payload else "GET", target.path.rstrip("/") + route, payload, headers
        )
        response = conn.getresponse()
        if response.status != 200:
            reason = {
                400: "参数或协议不兼容",
                401: "密钥无效或已过期",
                402: "余额不足",
                403: "没有权限或服务限制访问",
                404: "请检查根地址、模型 ID 或接口支持",
                422: "参数或模型不兼容",
                429: "请求受限，请检查额度或稍后再试",
            }.get(
                response.status, "重定向被拒绝" if 300 <= response.status < 400 else "服务暂不可用"
            )
            code = {
                400: "protocol",
                401: "authentication",
                402: "billing",
                403: "permission",
                404: "not_found",
                422: "protocol",
                429: "rate_limited",
            }.get(response.status, "redirect" if 300 <= response.status < 400 else "unavailable")
            delay = 0
            if response.status in (429, 503):
                header = response.getheader("Retry-After") if hasattr(response, "getheader") else None
                if response.status == 429 or header:
                    delay = _retry_after(header)
            raise ModelError(
                f"模型请求失败 · HTTP {response.status} · {reason}", code=code, retry_after=delay
            )
        limit = 131072 if payload else 4194304
        raw = response.read(limit + 1)
        if len(raw) > limit:
            raise ModelError("模型响应超过大小限制", code="invalid_response")
        packet = json.loads(raw, object_pairs_hook=_response_object, parse_constant=_invalid_constant)
        if (
            not isinstance(packet, dict)
            or packet.get("error")
            or (packet.get("base_resp") or {}).get("status_code", 0)
        ):
            raise ModelError("服务返回错误，请检查授权、额度和模型 ID", code="provider_error")
        return packet
    except ModelError:
        raise
    except TimeoutError:
        raise ModelError("请求超时，请检查网络或模型加载状态", code="timeout") from None
    except ssl.SSLError:
        raise ModelError("TLS 连接失败，请检查证书与服务地址", code="tls") from None
    except (OSError, http.client.HTTPException):
        raise ModelError("连接失败，请检查网络、本机服务和端口", code="connection") from None
    except Exception:
        raise ModelError("模型请求失败，服务未返回有效 JSON", code="invalid_response") from None
    finally:
        conn.close()


def models(cfg):
    protocol = cfg["protocol"]
    route = {
        "ollama": "/tags",
        "gemini": "/models?pageSize=1000",
        "anthropic": "/models?limit=1000",
    }.get(protocol, "/models")
    names = set()
    more = False
    visited = set()
    for _ in range(4):
        if verify := cfg.get("_check_page"):
            verify()
        visited.add(route)
        packet = _request(cfg, route)
        rows = packet.get("models" if protocol in ("ollama", "gemini") else "data")
        if not isinstance(rows, list):
            raise ModelError("服务没有返回可用的列表，请手填模型 ID", code="invalid_response")
        for row in rows:
            if not isinstance(row, dict):
                continue
            name = row.get("id")
            if protocol == "gemini":
                methods = row.get("supportedGenerationMethods")
                if not isinstance(methods, list) or "generateContent" not in methods:
                    continue
                if not isinstance(row.get("name"), str):
                    continue
                name = row["name"].removeprefix("models/")
            elif protocol == "ollama":
                name = row.get("name")
            if valid_id(name) and not (cfg.get("secret") and cfg["secret"] in name):
                names.add(name)
        if protocol == "gemini" and packet.get("nextPageToken") not in (None, ""):
            cursor = packet["nextPageToken"]
        elif protocol == "anthropic" and packet.get("has_more"):
            cursor = packet.get("last_id")
        else:
            break
        # Keep usable rows, but do not echo credentials or repeat a cursor.
        if (
            not isinstance(cursor, str)
            or not re.fullmatch(r"[!-~]{1,2048}", cursor)
            or (cfg.get("secret") and cfg["secret"] in cursor)
            or (protocol == "anthropic" and not valid_id(cursor))
        ):
            more = True
            break
        params = (
            {"pageSize": 1000, "pageToken": cursor}
            if protocol == "gemini"
            else {"limit": 1000, "after_id": cursor}
        )
        route = "/models?" + urlencode(params)
        if route in visited:
            more = True
            break
    else:
        more = True
    return {"models": sorted(names, key=str.lower)[:2000], "partial": more or len(names) > 2000}


def _body(cfg, system, prompt, schema):
    protocol = cfg.get("protocol", "chat")
    model = cfg["model"]
    host = endpoint(cfg["endpoint"]).hostname
    fmt = {"name": "command", "strict": True, "schema": schema}
    user = {"role": "user", "content": prompt}
    messages = [{"role": "system", "content": system}, user]
    local_ollama = host in LOCAL and endpoint(cfg["endpoint"]).port == 11434
    if protocol == "responses":
        return "/responses", {
            **({"temperature": 0, "reasoning": {"effort": "none"}} if local_ollama else {}),
            "model": model,
            "instructions": system,
            "input": prompt,
            "store": False,
            "max_output_tokens": 768,
            "text": {"format": {"type": "json_schema", **fmt}},
        }
    if protocol == "gemini":
        return f"/models/{model}:generateContent", {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {
                "maxOutputTokens": 768,
                "responseMimeType": "application/json",
                "responseSchema": {k: v for k, v in schema.items() if k != "additionalProperties"},
            },
        }
    if protocol == "anthropic":
        return "/messages", {
            **({"temperature": 0, "thinking": {"type": "disabled"}} if local_ollama else {}),
            "model": model,
            "system": system,
            "messages": [user],
            "max_tokens": 512,
        }
    if protocol == "ollama":
        return "/chat", {
            "model": model,
            "messages": messages,
            "format": schema,
            "stream": False,
            "think": False,
            "options": {"temperature": 0, "num_predict": 256},
        }
    body = {"model": model, "messages": messages}
    if protocol in ("chat", "azure"):
        body["response_format"] = {"type": "json_schema", "json_schema": fmt}
    elif protocol == "json":
        body["response_format"] = {"type": "json_object"}
    if (
        host == "api.openai.com"
        or protocol == "azure"
        or model.lower().startswith(("gpt-5", "o1-", "o3-", "o4-"))
    ):
        body["max_completion_tokens"] = 768
    else:
        body["max_tokens"] = 768
    if host == "api.deepseek.com":
        body["thinking"] = {"type": "disabled"}
    if host == "dashscope.aliyuncs.com" and model.startswith("qwen3"):
        body["enable_thinking"] = False
    if host in LOCAL:
        body.update(temperature=0, max_tokens=256)
        body.pop("max_completion_tokens", None)
        if local_ollama:
            body["reasoning_effort"] = "none"
    return "/chat/completions", body


def _answer(protocol, packet):
    if protocol == "responses":
        if packet.get("status") != "completed":
            raise ValueError
        [item] = [r for r in packet["output"] if r["type"] != "reasoning"]
        if item["type"] != "message" or item.get("status") not in (None, "completed"):
            raise ValueError
        [part] = item["content"]
        if part["type"] != "output_text":
            raise ValueError
        return part["text"]
    if protocol == "gemini":
        [candidate] = packet["candidates"]
        if candidate.get("finishReason") != "STOP":
            raise ValueError
        parts = candidate["content"]["parts"]
        if any("functionCall" in v or "functionResponse" in v for v in parts):
            raise ValueError
        [part] = [v for v in parts if not v.get("thought")]
        return part["text"]
    if protocol == "anthropic":
        if packet.get("stop_reason") != "end_turn":
            raise ValueError
        [part] = [
            v for v in packet["content"] if v["type"] not in ("thinking", "redacted_thinking")
        ]
        if part["type"] != "text":
            raise ValueError
        return part["text"]
    if protocol == "ollama":
        if not packet.get("done") or packet.get("done_reason") not in (None, "stop"):
            raise ValueError
        message = packet["message"]
    else:
        [choice] = packet["choices"]
        if choice.get("finish_reason") not in (None, "stop"):
            raise ValueError
        message = choice["message"]
    if message.get("refusal") or message.get("tool_calls") or message.get("function_call"):
        raise ValueError
    return message["content"]


def _only_intent(pairs):
    if len(pairs) != 1 or pairs[0][0] != "intent":
        raise ValueError
    return dict(pairs)


def _vision_payload(body, protocol, png):
    """Only called by the local generator. Never accepts a client data URI or path."""
    import base64

    encoded = base64.b64encode(png).decode("ascii")
    uri = "data:image/png;base64," + encoded
    if protocol == "gemini":
        body["contents"][0]["parts"].append(
            {"inlineData": {"mimeType": "image/png", "data": encoded}}
        )
    elif protocol == "responses":
        body["input"] = [
            {
                "role": "user",
                "content": [
                    {"type": "input_text", "text": body["input"]},
                    {"type": "input_image", "image_url": uri},
                ],
            }
        ]
    else:
        user = body["messages"][-1]
        if protocol == "ollama":
            user["images"] = [encoded]
        else:
            image = (
                {
                    "type": "image",
                    "source": {"type": "base64", "media_type": "image/png", "data": encoded},
                }
                if protocol == "anthropic"
                else {"type": "image_url", "image_url": {"url": uri}}
            )
            user["content"] = [{"type": "text", "text": user["content"]}, image]


def query(cfg, system, prompt, schema, *, generated=None):
    route, body = _body(cfg, system, prompt, schema)
    if generated is not None:
        _vision_payload(body, cfg["protocol"], generated)
    packet = _request(cfg, route, body)
    if observer := cfg.get("_usage"):
        from pixcull.studio_budget import reported

        observer(reported(packet))
    try:
        answer = _answer(cfg.get("protocol", "chat"), packet).strip()
        if answer.startswith("<think>") and "</think>" in answer:
            answer = answer.split("</think>", 1)[1].strip()
        plan = json.loads(answer, object_pairs_hook=_only_intent)
        if plan["intent"] not in schema["properties"]["intent"]["enum"]:
            raise ValueError
        return plan["intent"]
    except Exception:
        raise ModelError(
            "模型请求失败，未返回完整、唯一且符合规则的 JSON 指令", code="invalid_response"
        ) from None
