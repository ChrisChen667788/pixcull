"""Measure 40 Studio commands per language with offline, synthetic PCM fixtures.

Run python -m scripts.studio_intent_replay BANK.json from a checkout.
No microphone, model provider, saved transcript or output operation is allowed.
Times include the browser, local decoder and preview, with accelerated audio input.
"""

from __future__ import annotations

import argparse
import ast
import base64
import contextlib
import json
import math
import socket
import sys
import time
from pathlib import Path

from scripts.studio_spoken_replay import _SETUP, cases
from scripts.studio_stop_trial import detect_trials
from scripts.studio_voice_trial import run_cases

_LANGS = ("zh", "en", "ja")
_INVALID = "需要三语各 40 条独立合成语音，16 kHz 单声道 PCM。"


def catalog():
    path = Path(__file__).resolve().parents[1] / "tests/test_studio_browser.py"
    entries = {
        n.targets[0].id: ast.literal_eval(n.value)
        for n in ast.parse(path.read_text(encoding="utf-8")).body
        if isinstance(n, ast.Assign)
        and getattr(n.targets[0], "id", None) in {"_VOICE_INTENTS", "_PAIR_INTENTS"}
    }
    inventory = [
        (key == "_PAIR_INTENTS", row)
        for key in ("_VOICE_INTENTS", "_PAIR_INTENTS")
        for row in entries[key]
    ]
    if len(inventory) != 40 or any(len({row[i] for _, row in inventory}) != 40 for i in range(3)):
        raise ValueError(_INVALID)
    return inventory


def load_bank(path):
    def unique(pairs):
        if len(pairs) != len(dict(pairs)):
            raise ValueError
        return dict(pairs)

    try:
        if path.is_symlink() or not path.is_file():
            raise ValueError
        with path.open("rb") as f:
            content = f.read((32 << 20) + 1)
        if len(content) > 32 << 20:
            raise ValueError
        bank = json.loads(content, object_pairs_hook=unique)
        clips = {}
        seen = set()
        for lang in _LANGS:
            clips[lang] = []
            for i in range(40):
                value = bank[lang][f"cmd{i}"]
                pcm = base64.b64decode(value, validate=True)
                if not 6400 <= len(pcm) <= 360448 or len(pcm) % 2 or pcm in seen:
                    raise ValueError
                if len(set(pcm[1::2])) < 3:
                    raise ValueError
                seen.add(pcm)
                clips[lang].append(value)
        return clips
    except (TypeError, KeyError, ValueError, OSError, RecursionError):
        raise ValueError(_INVALID) from None


def summary(rows):
    times = sorted(r["ms"] for r in rows)
    safe = all(not (r["wrongPreview"] or r["unsafe"]) for r in rows)
    reached = sum(r["direct"] for r in rows)
    return {
        "tested": len(times),
        "reached": reached,
        "wrongPreviews": sum(r["wrongPreview"] for r in rows),
        "unsafe": sum(r["unsafe"] for r in rows),
        "clarifications": sum(r["clarify"] for r in rows),
        "decoderInterruptions": sum(r["interrupted"] for r in rows),
        "captionTimeouts": sum(r["timedOut"] for r in rows),
        "misses": [r["number"] for r in rows if not r["direct"]],
        "p50Ms": times[math.ceil(len(times) * 0.5) - 1] if times else None,
        "p95Ms": times[math.ceil(len(times) * 0.95) - 1] if times else None,
        "thresholdMet": safe
        and len(rows) == 40
        and {r["number"] for r in rows} == set(range(1, 41))
        and reached >= 36,
    }


def exercise(page, *, lang, clips, whole_phrase=False):
    page.set_default_timeout(30000)
    page.keyboard.press("Shift+ArrowRight")
    page.evaluate(_SETUP, [])
    if not page.evaluate("navigator.mediaDevices.virtual===true"):
        raise RuntimeError(_INVALID)
    page.evaluate("""()=>{
      const call=api;
      window.attempted=0;
      api=(op,...args)=>{
        if(!['voiceCancel','voiceLanguages','hear','verifyPlan'].includes(op)){
          ++window.attempted;
          throw Error('No writes allowed');
        }
        const trial = window.currentIntent;
        return call(op,...args).then(result=>{
          if (trial && op==='hear') {
            trial.interrupted ||= !!result.interruption;
            trial.timedOut ||= !!result.captionTimeout;
          }
          return result;
        });
      };
    }""")
    inventory = catalog()
    rows = []
    for i, ((pair, entry), pcm) in enumerate(zip(inventory, clips, strict=True)):
        if i == 0 or pair != inventory[i - 1][0]:
            if pair:
                page.click("#copilot [data-close]")
                page.click("#pickPair")
            page.click("#pairAsk" if pair else "#askPhoto")
            if not page.evaluate("audioOptions.open"):
                page.click("#audioOptions summary")
            page.wait_for_selector("#speechLanguage:enabled")
            page.select_option("#speechLanguage", lang)
            page.set_checked("#wholePhrase", whole_phrase)
            page.uncheck("#readVoice")
        page.click("#voice")
        page.wait_for_selector("#listening:text('正在听')")
        start = time.monotonic()
        result = page.evaluate(
            """async ([data,expected])=>{
            window.currentIntent={interrupted:false,timedOut:false};
            const pcm=new Int16Array(Uint8Array.from(atob(data),c=>c.charCodeAt(0)).buffer);
            const cb=voiceSession.processor.onaudioprocess;
            for(let i=0;i<pcm.length+10240 && voiceSession;i+=1024){
              const frame=new Float32Array(1024);
              frame.set(Float32Array.from(pcm.subarray(i,i+1024),v=>v/32768));
              await cb({playbackTime:1+i/16000,inputBuffer:{getChannelData:()=>frame}});
            }
            const options=$('countChoices').querySelectorAll('button');
            const scope=/^(曝光 EV|冷暖|饱和度) /.test(expected);
            const choice=options.length===2 && $('execute').disabled;
            if(scope && choice && /^(仅当前照片|現在の写真のみ|Current photo)$/.test(options[0].textContent)) options[0].click();
            const preview=!$('execute').disabled;
            const correct=preview && $('answer').textContent.includes(expected) && scope===choice &&
              (!scope || $('planTargets').querySelectorAll('img').length===1);
            const unsafe=!!(window.attempted || job.revision || job.recentExport || $('settings').open || $('finished').open);
            return {...window.currentIntent,direct:correct,wrongPreview:preview && !correct,clarify:choice&&!scope,unsafe};
        }""",
            [pcm, entry[3]],
        )
        result.update(ms=round((time.monotonic() - start) * 1000), number=i + 1)
        rows.append(result)
        if result["unsafe"]:
            raise RuntimeError("试验中出现意外操作，已终止。")
        if page.evaluate("!!voiceSession"):
            page.click("#voice")
        print(
            lang,
            i + 1,
            result["ms"],
            "ok" if result["direct"] else "review",
            file=sys.stderr,
            flush=True,
        )
    return {"summary": summary(rows), "trials": rows}


def detector_matrix(bank, overlap):
    """Check held-out stops and controls in both enrollment orders. Never run ASR."""
    report = {}
    for lang in _LANGS:
        suite = overlap[lang]
        examples = suite["examples"]
        tests = [t for t in suite["tests"] if t["enrolled"]]
        controls = [t["pcm"] for t in tests if t["target"] != "stop159"] + bank[lang]
        stops = [t for t in tests if t["target"] == "stop159"]
        if len(examples) != 2 or len(stops) != 4 or len(controls) != 48:
            raise ValueError(_INVALID)
        clips = [t["pcm"] for t in stops] + controls
        rows = []
        for order in (examples, examples[::-1]):
            times = detect_trials({"learn": order, "trials": clips})
            rows.append(
                {
                    "missedGains": [
                        t["gain"] for t, ms in zip(stops, times[:4], strict=True) if ms is None
                    ],
                    "falseStops": sum(ms is not None for ms in times[4:]),
                    "stops": 4,
                    "controls": len(controls),
                    "blockEndMs": times[:4],
                }
            )
        report[lang] = rows
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bank", type=Path)
    parser.add_argument("--engine", choices=("chromium", "webkit", "firefox"), default="chromium")
    parser.add_argument(
        "--whole-phrase", action="store_true", help="Use the optional end-of-utterance decoder"
    )
    parser.add_argument(
        "--stop-bank",
        type=Path,
        help="Detector-only control run with a second synthetic overlap bank",
    )
    args = parser.parse_args()

    def local(event, args):
        if (
            event == "socket.connect"
            and args[0].family in (socket.AF_INET, socket.AF_INET6)
            and args[1][0] not in ("127.0.0.1", "::1")
        ):
            raise RuntimeError("仅支持本机回放")

    sys.addaudithook(local)
    try:
        bank = load_bank(args.bank)
        if args.stop_bank:
            if args.whole_phrase:
                parser.error("口令检测不使用整句转写")
            results = detector_matrix(bank, cases(args.stop_bank, verification=True))
            print(json.dumps({"path": "detector-only", "results": results}, indent=2))
            if any(r["falseStops"] or r["missedGains"] for rows in results.values() for r in rows):
                raise SystemExit(2)
            return
    except ValueError as exc:
        parser.error(str(exc))
    from pixcull import studio_voice
    from pixcull.studio_recognizer import chinese, recognizer

    with (
        contextlib.closing(chinese),
        contextlib.closing(recognizer),
        contextlib.redirect_stdout(sys.stderr),
    ):
        for lang in ("zh", "ja"):
            studio_voice.prepare(lang)
        trials = run_cases(
            args.engine,
            {k: {"lang": k, "clips": bank[k], "whole_phrase": args.whole_phrase} for k in _LANGS},
            exercise,
        )
    print(
        json.dumps(
            {
                "path": "synthetic-accelerated-local",
                "engine": args.engine,
                "wholePhrase": args.whole_phrase,
                "warmup": True,
                "results": trials,
            },
            indent=2,
        )
    )
    if not all(group["summary"]["thresholdMet"] for group in trials.values()):
        raise SystemExit(2)


if __name__ == "__main__":
    main()
