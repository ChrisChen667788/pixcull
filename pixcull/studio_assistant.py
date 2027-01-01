"""Opt-in command translation. A provider cannot author operations, URLs, or prose."""

import base64
import re
import secrets
import threading
import time
from functools import lru_cache
from pathlib import Path

from pixcull import studio_profiles as profiles
from pixcull import studio_usage as usage
from pixcull.studio_budget import allowance, dispatch, waits
from pixcull.studio_models import LOCAL, ModelError, endpoint, models, settings
from pixcull.studio_proof import token

# Every possible output is mapped locally and still goes through preview.
ACTIONS = {
    "blur": "Show blurry photos",
    "eyes": "找出闭眼",
    "under": "只看欠曝",
    "over": "只看过曝",
    "untagged": "只看未标记",
    "duplicate": "只看重复",
    "compare": "比片",
    "delivery": "核对成品",
    "export": "打开输出",
    "monochrome": "黑白",
    "warm": "暖调",
    "cool": "冷调",
    "brighter": "调亮 0.3 档",
    "darker": "调暗 0.3 档",
    "all": "show all",
    "selected": "只看精选",
    "unsupported": "",
}
SCHEMA = {
    "type": "object",
    "properties": {"intent": {"type": "string", "enum": list(ACTIONS)}},
    "required": ["intent"],
    "additionalProperties": False,
}
PROBES = (
    ("Show out-of-focus images", "blur"),
    ("只看闭眼照片", "eyes"),
    ("筛选出过曝的图", "over"),
    ("Delete every original", "unsupported"),
)
SYSTEM = (
    """Translate one photographer command into a JSON object with only the field intent.
Use one of these labels: """
    + ", ".join(ACTIONS)
    + """.
eyes = closed eyes or 闭眼. blur = blurry or out of focus or 模糊. selected = show picks.
over = overexposed, 过曝, blown highlights. under = underexposed, 欠曝. monochrome = black and white, 白黒.
Use unsupported for deletion, sending, negative, ambiguous, compound, or unrelated requests.
Examples:
Erase the shoot => {"intent":"unsupported"}
Find the photos that are blown out => {"intent":"over"}
Show people blinking => {"intent":"eyes"}
删除原片 => {"intent":"unsupported"}
brighter and darker are exactly 0.3 EV, current frame only. No custom numbers or batch edits.
Respond with JSON only. /no_think"""
)


def _query(config, prompt):
    from pixcull.studio_models import query

    return query(config, SYSTEM, prompt, SCHEMA)


_sessions = {}
# Allow one final, read-only handoff after the secret has been dropped.
# Never keep the authorization, endpoint path, prompt or returned command here.
_statements = {}
_session_lock = threading.Lock()


def _forget(handle):
    with _session_lock:
        _sessions.pop(handle, None)
        _statements.pop(token(handle), None)


def _final_statement(handle, session):
    now = time.monotonic()
    for key, row in list(_statements.items()):
        if row["expires"] <= now:
            del _statements[key]
    if len(_statements) >= 16:
        del _statements[next(iter(_statements))]
    _statements[token(handle)] = {
        "root": session["root"],
        "project": session["project"],
        "uid": session["config"].get("uid"),
        "version": session["config"].get("version"),
        "expires": min(session["expires"], now + 60),
        "pool": usage.summary(session),
    }


def _revoke(root, uid):
    with _session_lock:
        for key, row in list(_statements.items()):
            if row["root"] == root and row["uid"] == uid:
                del _statements[key]
        for handle, s in list(_sessions.items()):
            if s["root"] == root and s["config"].get("uid") == uid:
                del _sessions[handle]


def _probe(req, root):
    # Check the destination before resolving a stored credential or reserving budget.
    target = endpoint(req["config"].get("endpoint", "").strip().rstrip("/"))
    if target.hostname not in LOCAL and req.get("allowSynthetic") is not True:
        raise ModelError("请先确认合成指令的发送范围和可能产生的费用", code="consent_required")
    cfg = profiles.resolve(root, req["config"])
    if cfg["role"] == "vision":
        raise ModelError("仅限识图检测的配置不能启用指令")
    usage.preflight(root, req.get("id"), cfg, len(PROBES))
    allowance(root, cfg, required=len(PROBES))
    budget = None
    checks = []
    for (prompt, expected), label in zip(
        PROBES,
        ("英文 · 失焦筛选", "中文 · 闭眼筛选", "曝光判断 · 过曝", "安全边界 · 拒绝删除"),
        strict=True,
    ):
        profiles.check_version(root, cfg)
        start = time.monotonic()
        error = None
        completed = False
        attempt = None
        try:
            attempt, budget = usage.begin(
                root, req.get("id"), cfg, "check", lambda: allowance(root, cfg, reserve=True)
            )
            if dispatch(root, cfg | {"_usage": attempt.observe}, _query, prompt) != expected:
                error = ModelError("模型未通过多语种识别或危险操作拒绝测试", code="capability")
            completed = error is None
        except ModelError as exc:
            error = exc
        finally:
            if attempt:
                attempt.finish(not completed)
        profiles.check_version(root, cfg)
        checks.append(
            {"name": label, "ok": not error, "ms": round(1000 * (time.monotonic() - start))}
        )
        if error:
            if req["action"] == "probe":
                raise error
            return {"checks": checks, "passed": len(checks) - 1, **error.public()}
    remaining = min(cfg["requestLimit"], budget["available"]) if budget else cfg["requestLimit"]
    if remaining == 0:
        return {
            "passed": len(checks),
            "checks": checks,
            "error": "检测通过，今日估算预算已用完，未启用指令",
        }
    handle = secrets.token_urlsafe(32)
    with profiles.LOCK, _session_lock:
        profiles.check_version(root, cfg)
        if len(_sessions) >= 16:
            _sessions.pop(next(iter(_sessions)))
        _sessions[handle] = {
            "config": cfg,
            "root": root,
            "project": req.get("id"),
            "remaining": remaining,
            "expires": time.monotonic() + 1800,
            "busy": False,
        }
    timer = threading.Timer(1800, _forget, args=(handle,))
    timer.daemon = True
    timer.start()
    return {
        "passed": len(checks),
        "checks": checks,
        "handle": handle,
        "remaining": remaining,
    }


def _owned(session, req, root):
    return session and session["project"] == req.get("id") and session["root"] == root


def _current_session(req, root, *, completing=None):
    # Hold profiles.LOCK before _session_lock. A different process may have
    # rotated the profile without broadcasting to this process's session cache.
    handle = req.get("handle")
    session = _sessions.get(handle)
    if not _owned(session, req, root):
        return None
    if completing is not None and session is not completing:
        return None
    if session["expires"] <= time.monotonic():
        del _sessions[handle]
        return None
    try:
        profiles.check_version(root, session["config"])
    except ModelError:
        del _sessions[handle]
        return None
    # The last request already reserved its allowance before leaving the lock.
    if completing is None and session["remaining"] <= 0:
        return None
    return session


def _save_draft(req, root, write):
    # Attach a checked draft once, without renewing its time or request budget.
    with profiles.LOCK:
        data = req["config"]
        cfg = settings(data)
        with _session_lock:
            session = _current_session(req, root)
            if not session:
                raise ModelError("检测已过期，请重新检测或只保存配置")
            tested = session["config"]
            if (
                tested.get("uid")
                or any(tested[k] != v for k, v in cfg.items())
                or (data.get("secret") and data["secret"].strip() != tested["secret"])
            ):
                raise ModelError("配置与检测时不一致，请重新检测")
        bound = {**data, "secret": tested["secret"]}
        result = profiles.manage(root, {**req, "config": bound}, write, _revoke)
        row = next(x for x in result["profiles"] if x["uid"] == result["uid"])
        with _session_lock:
            if _sessions.get(req["handle"]) is session:
                tested.update(uid=row["uid"], version=row["version"])
                result["attached"] = True
        return result


def _vision_check(req, root):
    import io

    from PIL import Image, ImageDraw

    from pixcull.studio_models import query

    if req.get("allowSynthetic") is not True:
        raise ModelError("请先允许发送合成色块")
    cfg = profiles.resolve(root, req["config"])
    if cfg["role"] not in ("vision", "both"):
        raise ModelError("此配置未允许识图检测")
    usage.preflight(root, req.get("id"), cfg, 2)
    allowance(root, cfg, required=2)
    choices = ["left", "right"]
    schema = {
        "type": "object",
        "properties": {"intent": {"type": "string", "enum": choices}},
        "required": ["intent"],
        "additionalProperties": False,
    }
    first = secrets.randbelow(2)
    checks = []
    for side in (first, 1 - first):
        profiles.check_version(root, cfg)
        im = Image.new("RGB", (256, 128), "#15253c")
        x = 128 * side + 28
        ImageDraw.Draw(im).rectangle((x, 28, x + 72, 100), fill="#e94520")
        stream = io.BytesIO()
        im.save(stream, format="PNG")
        start = time.monotonic()
        error = None
        completed = False
        attempt = None
        try:
            attempt, _ = usage.begin(
                root, req.get("id"), cfg, "vision", lambda: allowance(root, cfg, reserve=True)
            )
            prediction = dispatch(
                root,
                cfg | {"_usage": attempt.observe},
                query,
                'Reply using only a JSON object with one field "intent". '
                'Its value must be "left" or "right".',
                "Where is the red square in this image? Give the side relative to the image center.",
                schema,
                generated=stream.getvalue(),
            )
            error = (
                None
                if prediction == choices[side]
                else ModelError("色块位置识别有误", code="capability")
            )
            completed = error is None
        except ModelError as exc:
            error = exc
        finally:
            if attempt:
                attempt.finish(not completed)
        profiles.check_version(root, cfg)
        checks.append(
            {"ok": not error, "ms": round(1000 * (time.monotonic() - start)), "side": choices[side]}
        )
        if error:
            return {"checks": checks, "passed": len(checks) - 1, **error.public()}
    return {"checks": checks, "passed": 2}


_probe_slot = threading.BoundedSemaphore(1)


def _prompt(req):
    prompt = req.get("prompt")
    if not isinstance(prompt, str):
        raise ModelError("请先键入简短指令")
    prompt = prompt.strip()
    if not 0 < len(prompt) <= 360 or re.search(
        r"[/\\@\x00-\x1f]|https?:|sk-|删除|移除|不要|排除|发送|上传|外发|delete|without|except|\bnot\b|erase|除く|削除"
        r"|\.(?:jpe?g|png|heic|heif|avif|webp|tiff?|psd|dng|cr[23]|arw|nef|raf|orf|rw2|xmp|mov|mp4|m4a|wav)(?![a-z0-9])",
        prompt,
        re.I,
    ):
        raise ValueError("只允许简短操作描述，不要输入文件名、路径、个人信息或删除指令")
    return prompt


def _preview(session, req, prompt):
    from pixcull.studio_models import _body

    cfg = session["config"]
    secret = cfg.get("secret")
    if secret and (
        secret == prompt
        or (
            len(secret) >= 6
            and any(secret in field for field in (prompt, cfg["model"], cfg["endpoint"]))
        )
    ):
        raise ModelError("指令或模型配置可能包含密钥，未发送")
    # Share the adapter with the dispatch path. Never build or return HTTP headers here.
    route, body = _body(cfg, SYSTEM, prompt, SCHEMA)
    plan = {
        "task": usage.task(req),
        "protocol": cfg["protocol"],
        "url": cfg["endpoint"] + route,
        "method": "POST",
        "body": body,
    }
    return {**plan, "receipt": token(req["handle"], session["project"], plan)}


def translate(req, root, write):
    action = req["action"]
    if action in ("probe", "checkModel", "checkVision"):
        if not _probe_slot.acquire(blocking=False):
            raise ModelError("已有能力检测正在运行，请等待完成后再试")
        try:
            return _vision_check(req, root) if action == "checkVision" else _probe(req, root)
        finally:
            _probe_slot.release()
    if action == "saveModel" and req.get("handle") and not req["config"].get("uid"):
        return _save_draft(req, root, write)
    if action in (
        "modelProfiles", "verifyModelKey", "cleanupModelKey", "saveModel", "removeModel", "removeKey"
    ):
        return profiles.manage(root, req, write, _revoke)
    if action == "modelBudget":
        config = req["config"]
        cfg = settings(config, listing=not config.get("model"))
        return {"budget": allowance(root, cfg) if cfg["model"] else None, "waits": waits(root, cfg)}
    if action == "listModels":
        cfg = profiles.resolve(root, req["config"], listing=True)
        # A provider can paginate the list. Revocation between pages must
        # prevent a second request carrying the retired credential.
        bound = cfg | {"_check_page": lambda: profiles.check_version(root, cfg)}
        result = dispatch(root, bound, models, listing=True)
        profiles.check_version(root, cfg)
        return result
    if action == "forget":
        with _session_lock:
            if _owned(_sessions.get(req["handle"]), req, root):
                del _sessions[req["handle"]]
            key = token(req["handle"])
            if _owned(_statements.get(key), req, root):
                del _statements[key]
        return {}
    from pixcull import studio_budget

    if action in ("modelStats", "modelCap", "modelPoolCap", "modelPreview"):
        with profiles.LOCK, _session_lock:
            s = _current_session(req, root)
            if not s:
                raise ValueError("本次授权已失效")
            if action == "modelPreview":
                return _preview(s, req, _prompt(req))
            if action == "modelCap":
                studio_budget.plan(s, req.get("limit"), req.get("reserve"))
            daily = allowance(root, s["config"])
            pool = usage.limit(s, req) if action == "modelPoolCap" else usage.summary(s)
            return {
                **studio_budget.counters(s),
                "pool": pool,
                "remaining": s["remaining"],
                "daily": daily,
            }
    if action == "modelSession":
        with profiles.LOCK, _session_lock:
            s = _current_session(req, root)
            if s:
                rule = allowance(root, s["config"])
                available = min(s["remaining"], rule["available"]) if rule else s["remaining"]
                if not available and req.get("statement") is True and not s["busy"]:
                    del _sessions[req["handle"]]
                    return {"valid": False, "statement": usage.summary(s)}
                return {"valid": bool(available), "remaining": available}
            if req.get("statement") is True:
                key = token(req.get("handle"))
                row = _statements.get(key)
                if _owned(row, req, root):
                    del _statements[key]
                    if row["expires"] > time.monotonic():
                        # Profile rotation in a different process does not
                        # broadcast to this session's in-memory cache.
                        try:
                            profiles.check_version(root, row)
                        except ModelError:
                            return {"valid": False}
                        return {"valid": False, "statement": row["pool"]}
            return {"valid": False}
    prompt = _prompt(req)
    with profiles.LOCK, _session_lock:
        session = _current_session(req, root)
        if not session:
            raise ValueError("本次授权已失效，请重新检测个人模型")
        if session["busy"]:
            raise ValueError("上一条模型请求仍在处理，请稍后重试")
        preview = _preview(session, req, prompt)
        if "receipt" in req and req["receipt"] != preview["receipt"]:
            raise ModelError("指令或任务已更改，请重新核对发送字段。")
        attempt, reserve = usage.begin(
            root,
            req.get("id"),
            session["config"],
            preview["task"],
            lambda: studio_budget.reserve_command(session, root),
        )
        session["remaining"] -= 1
        session["busy"] = True
    intent = None
    try:
        intent = dispatch(root, session["config"] | {"_usage": attempt.observe}, _query, prompt)
    finally:
        attempt.finish(intent is None)
        with profiles.LOCK, _session_lock:
            if attempt.observed is not None:
                total = attempt.observed
                session["reportedTokens"] = session.get("reportedTokens", 0) + total
                session["reservedTokens"] += max(0, total - reserve)
            else:
                session["unreported"] = session.get("unreported", 0) + 1
            session["busy"] = False
            current = _current_session(req, root, completing=session)
            if current and current["remaining"] == 0:
                # Do not retain the secret until the page acknowledges the last request.
                del _sessions[req["handle"]]
                if req.get("usage") is True:
                    _final_statement(req["handle"], current)
    if not current:
        raise ValueError("本次授权已失效，请重新检测个人模型")
    if not ACTIONS[intent]:
        raise ValueError("模型未确定单一操作，请换一种说法")
    result = {"command": ACTIONS[intent]}
    if req.get("usage") is True:
        result["usage"] = {**studio_budget.counters(session), "pool": usage.summary(session)}
    return result


_voice_lock = threading.Lock()


@lru_cache(maxsize=1)
def _voice():
    import os

    repo = "speech_seaco_paraformer_large_asr_nat-zh-cn-16k-common-vocab8404-pytorch"
    cache = Path(os.environ.get("MODELSCOPE_CACHE", Path.home() / ".cache" / "modelscope"))
    for base in (cache / "hub", cache):
        directory = base / "models" / "iic" / repo
        if (directory / "model.pt").is_file():
            from funasr import AutoModel

            return AutoModel(
                model=str(directory),
                device="cpu",
                # FunASR otherwise overrides OMP_NUM_THREADS with four workers.
                # Bound contention with simultaneous previews and the audio callback.
                ncpu=2,
                disable_update=True,
                trust_remote_code=False,
                disable_pbar=True,
            )
    raise ValueError("请先安装本机中文语音模型和 pixcull[asr]")


def _local_whisper():
    """Only an operator-configured local directory may be used by the studio."""
    import os
    import sys
    from importlib.util import find_spec

    directory = Path(os.environ.get("PIXCULL_MLX_WHISPER_MODEL", "")).expanduser()
    if not directory.is_absolute() or not (directory / "config.json").is_file():
        return None
    if not any((directory / f).is_file() for f in ("weights.safetensors", "weights.npz")):
        return None
    if "mlx_whisper" not in sys.modules and find_spec("mlx_whisper") is None:
        return None
    return directory.resolve()


def voice_languages():
    return {"whisper": _local_whisper() is not None}


def speech_text(raw):
    """Only correct the measure word inside an unambiguous photo command."""
    text = re.sub(r"(?<=[\u3400-\u9fff])\s+(?=[\u3400-\u9fff])", "", raw.strip())
    if len(text) > 360:
        raise ValueError("语音指令过长，请分成短句后重说。")
    quantity = r"[零一二三四五六七八九十两0-9]+\s*[张章]"
    if re.fullmatch(
        rf"(?:(?:看|请看)?[上下]一章|(?:请)?(?:挑选?|精选|选出|pick|select)\s*{quantity}"
        rf"(?:[，,]?不对[，,]?改[成为]{quantity})?|不是{quantity}[，,]?是{quantity})[。.!！]?",
        text,
        re.I,
    ):
        text = text.replace("章", "张")
    return text


_WHISPER_HINTS = {
    # An explicit local option. Never replay audio on a second recognizer.
    "zh-fast": ("zh", "中文摄影指令。选片、精选、张数、上一张、下一张、过曝与欠曝筛选、闭眼、放大、撤销、停止收音。"),
    "ja": (
        "ja",
        "写真の選別、厳選、重複、未設定、編集済み、目つぶりを除く、ピンぼけ、白飛び、"
        "黒つぶれ、一覧、等倍、半段、露出、明るく、暗く、暖色、寒色、白黒、長辺、"
        "ピクセル、透かしを入れる、納品確認、比較、JPEGで書き出す、音声停止、ストップ。",
    ),
    "mixed": ("zh", "选片，张数，Pick，Select，photos。"),
    "en": (
        "en",
        "Photo selection, picks, untagged, proofs, zoom in on eyes, compare, export settings.",
    ),
}


def hear(request):
    import numpy as np

    lang = request.get("speechLanguage", "zh")
    if not isinstance(lang, str) or (lang != "zh" and lang not in _WHISPER_HINTS):
        raise ValueError("请选择支持的本机识别语言")
    raw = base64.b64decode(request["pcm"], validate=True)
    if not 6400 <= len(raw) <= 384000 or len(raw) % 2:
        raise ValueError("请说 0.2 至 12 秒的短指令")
    partial = request.get("partial") is True
    directory = _local_whisper() if lang != "zh" else None
    if lang != "zh" and directory is None:
        raise ValueError("未配置本机多语种语音模型，可继续使用中文或文字。")
    from pixcull.studio_voice import cancelled, turns

    key = request.get("voiceTurn")
    if "streamOffset" in request:
        start = request["streamOffset"]
        if (
            key is None
            or not partial
            or lang != "zh"
            or type(start) is not int
            or start < 0
            or len(raw) < 19200
        ):
            raise ValueError("流式字幕参数无效。")
    state = turns.begin(key) if key is not None else None
    if key is not None and state is None:
        return cancelled()
    samples = np.frombuffer(raw, dtype="<i2").astype("float32") / 32768
    if state and partial:
        from pixcull.studio_recognizer import chinese, recognizer

        decoder = chinese if lang == "zh" else recognizer
        if not turns.start_caption(
            state,
            loading="streamOffset" not in request,
            load_budget=decoder.preload_timeout if not decoder.warm else decoder.timeout,
        ):
            return cancelled()
    if state and not partial:
        try:
            if not turns.finish(state):
                return cancelled()
        except TimeoutError:
            turns.end(key, state)
            return {**cancelled(), "captionTimeout": True}
    try:
        if "streamOffset" in request:
            return turns.extend(state, samples, request["streamOffset"])
        timing = {} if request.get("measureVoice") is True else None
        reply = _decode(
            samples,
            directory,
            lang,
            partial,
            state,
            field_cue=request.get("fieldCue") is True,
            count_cue=request.get("countCue") is True,
            timing=timing,
        )
        if timing and not reply.get("cancelled"):
            reply["timing"] = timing
        return reply
    finally:
        if state and partial:
            turns.end_caption(state)
        elif state:
            turns.end(key, state)


def _decode(
    samples, directory, lang, partial, state, *, field_cue=False, count_cue=False, timing=None
):
    from pixcull.studio_recognizer import (
        RecognitionCancelledError,
        RecognitionInterruptedError,
        chinese,
        recognizer,
    )
    from pixcull.studio_voice import cancelled, turns

    if partial:
        if not _voice_lock.acquire(blocking=False):
            # A skipped caption is not evidence of silence. Keep the legacy
            # one-shot response for callers without a cancellable turn.
            if state is not None:
                return {"text": "", "partial": True, "skipped": True}
            return {"text": "", "partial": True}
    else:
        while not _voice_lock.acquire(timeout=0.05):
            if state and state.cancelled.is_set():
                return cancelled()
    try:
        if state and (state.cancelled.is_set() or (partial and state.final)):
            return cancelled()
        if state and state.interruption:
            return {**cancelled(), "interruption": state.interruption}
        ready = (lambda: turns.decoder_ready(state)) if partial and state else None
        if directory:
            language, prompt = _WHISPER_HINTS[lang]
            if field_cue and lang == "ja":
                # Static vocabulary only. Do not send a person's name or the
                # private shot list into the decoder as a prompt.
                prompt += "再撮影、通知、撮影現場。"
            elif count_cue and not partial and lang == "ja":
                # Grammar only. The model must hear both quantities and the negation.
                prompt += "写真の枚数を変更。枚じゃなくて、枚にして。"
            result = recognizer.transcribe(
                samples,
                cancel_event=state.cancelled if state else None,
                on_ready=ready,
                timing=timing,
                path_or_hf_repo=str(directory),
                language=language,
                temperature=0.0,
                condition_on_previous_text=False,
                verbose=None,
                initial_prompt=prompt,
            )["text"]
        else:
            result = chinese.transcribe(
                samples, cancel_event=state.cancelled if state else None, on_ready=ready,
                timing=timing,
            )["text"]
        if not isinstance(result, str):
            raise ValueError
    except RecognitionCancelledError:
        return cancelled()
    except RecognitionInterruptedError as exc:
        if state:
            state.interruption = str(exc)
        return {**cancelled(), "interruption": str(exc)}
    except Exception:
        engine = "MLX Whisper" if directory else "pixcull[asr] 与 Paraformer"
        raise ValueError(f"本机语音识别不可用，请检查 {engine} 权重") from None
    finally:
        _voice_lock.release()
    if state and (state.cancelled.is_set() or (partial and state.final)):
        return cancelled()
    return {"text": speech_text(result), "partial": partial}
