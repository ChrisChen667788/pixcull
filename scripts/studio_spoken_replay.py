"""Replay synthetic speech through Studio's capture callback and local ASR.

Run python -m scripts.studio_spoken_replay BANK.json with the local models.
Only use a generated bank. No mic, speakers, speaker identities, billed calls,
remote ASR or output transcripts. This is a virtual stream, not device duplex.
"""

from __future__ import annotations

import argparse
import base64
import contextlib
import json
import os
import socket
import sys
from pathlib import Path

import numpy as np

from scripts.studio_voice_trial import run_cases

_ERROR = "请使用本机合成库，中英日分别包含两次录入、独立停止、从十二张改口与普通背景。"
_LANGS = ("zh", "en", "ja")
_FIELDS = ("stop150", "stop200", "stop159", "correct", "cmd11")


def _encode(x):
    return base64.b64encode(x.astype("<i2").tobytes()).decode("ascii")


def _mix(voice, other, gain):
    # Keep the other talker audible throughout the target utterance, at
    # a known *RMS* ratio. Pad for end-of-utterance detection only afterwards.
    other = np.resize(other, len(voice))
    mix = voice + other * (gain * voice.std() / other.std())
    return _encode(np.pad(mix * (27500 / max(1, abs(mix).max())), (1024, 11264)))


def cases(path, *, retry=False, retry_overlap=False, verification=False):
    retry = retry or retry_overlap
    try:
        if path.is_symlink() or not path.is_file() or path.stat().st_size > 32 << 20:
            raise ValueError
        bank = json.loads(path.read_bytes())
        clips = {}
        seen = set()
        fields = (*_FIELDS, "retry") if retry else _FIELDS
        if verification:
            fields = (*fields, "verify")
        for lang in _LANGS:
            for field in fields:
                raw = base64.b64decode(bank[lang][field], validate=True)
                x = np.frombuffer(raw, dtype="<i2").astype("float64")
                if raw in seen or not 3200 <= len(x) <= 96000 or x.std() < 64:
                    raise ValueError
                clips[lang, field] = x
                seen.add(raw)
    except (TypeError, ValueError, KeyError, RecursionError, OSError):
        raise ValueError(_ERROR) from None
    result = {}
    for lang, other in zip(_LANGS, ("en", "ja", "zh"), strict=True):
        tests = []
        levels = (0, 0.25, 0.5, 1)
        commands = ("correct", "stop159", "verify") if verification else ("correct", "stop159")
        for level in levels:
            for command in commands:
                pcm = _mix(clips[lang, command], clips[other, "cmd11"], level)
                for enrolled in (False, True):
                    tests.append(
                        {"target": command, "gain": level, "enrolled": enrolled, "pcm": pcm}
                    )
        result[lang] = {
            "lang": lang,
            "examples": [_encode(clips[lang, k]) for k in _FIELDS[:2]],
            "tests": tests,
            # Never attenuate the other talker implicitly on the matched retry path.
            "retry": (
                {
                    level: _mix(
                        clips[lang, "retry"], clips[other, "cmd11"], level if retry_overlap else 0
                    )
                    for level in levels
                }
                if retry
                else None
            ),
        }
    return result


_SETUP = r"""examples => {
    const unpack = value=>new Int16Array(Uint8Array.from(atob(value),c=>c.charCodeAt(0)).buffer);
    let learned;
    try {
      if (examples.length) learned=stopSignal.pair(...examples.map(x=>stopSignal.example(unpack(x))));
    } catch (error) {
      // Rejected enrollment must not hide the independent ASR result.
      if (!(error instanceof Error) || error.name!=='Error') throw error;
    }
    let input, processor, cuts, voiced, attempts, failed, blocked, markers;
    // Only inspect the final response to a synthetic trial. Report grammar
    // markers rather than the transcript or any inferred cause of a miss.
    function evidence(lang, value) {
      const s=String(value||'').normalize('NFKC').toLowerCase();
      const ja=lang==='ja', en=lang==='en';
      const unit=ja ? /枚/g : /张/g;
      return {
        negation: ja ? s.includes('じゃなくて') : en ? /\bnot\b/.test(s) : s.includes('不是'),
        measureWords: en ? null : Math.min(3,(s.match(unit)||[]).length),
      };
    }
    Object.defineProperty(navigator,'mediaDevices',{value:{
      enumerateDevices:async()=>[], virtual:true,
      getUserMedia:async()=>{
        input={enabled:true,stop(){this.enabled=false},getSettings:()=>({echoCancellation:true})};
        return {getTracks:()=>[input],getAudioTracks:()=>[input]};
      }
    }});
    window.AudioContext=class {
      sampleRate=16000; resume(){} close(){}
      createScriptProcessor(){return processor={connect(){},disconnect(){}}}
      createMediaStreamSource(){return {connect(){}}}
    };
    window.SpeechSynthesisUtterance=class {};
    Object.defineProperty(window,'speechSynthesis',{value:{
      getVoices:()=>[{localService:true,lang:'zh-CN'}],
      cancel(){ if(voiced) { cuts++; voiced=false; } },
      speak(item){voiced=true;item.onstart();}
    }});
    const original=api;
    api=async(op,...args)=>{
      if(!['voiceCancel','hear','voiceLanguages','verifyPlan'].includes(op)){
        ++blocked;
        throw Error('试验禁止写入');
      }
      if(op==='hear') ++attempts;
      try{
        const result=await original(op,...args);
        if(op==='hear' && result.interruption) ++failed;
        if(op==='hear' && !args[0].partial && !result.cancelled)
          markers=evidence(args[0].speechLanguage,result.text);
        return result;
      }
      catch(error){if(op==='hear')++failed;throw error}
    };
    let nextSample;
    window.beginReplay=async enrolled=>{
      nextSample=0;
      if(voiceSession)stopVoice();
      interrupt();
      cuts=attempts=blocked=failed=0;
      voiced=false;
      stopExamples=enrolled?[...learned]:[];
      renderStopSetup();
      $('promptText').value='挑十二张';
      $('promptText').dispatchEvent(new Event('input'));
      $('voice').click();
    };
    window.replay=async ([value,paced,expected,again])=>{
      if(!processor || !input.enabled || (again ? $('countRecovery').hidden :
          !voiced || !$('answer').textContent.includes('12 张')))
        throw Error('缺少初始预览或虚拟收音');
      markers=null;
      const pcm=unpack(value), start=performance.now();
      for(let i=0;i<pcm.length && input.enabled;i+=1024){
        const delay=start+i/16-performance.now();
        if(paced && delay>0) await new Promise(r=>setTimeout(r,delay));
        if(!input.enabled)break;
        const x=new Float32Array(1024);
        for(let j=0;j<Math.min(pcm.length-i,1024);j++)x[j]=pcm[i+j]/32768;
        await processor.onaudioprocess({playbackTime:1+nextSample/16000,inputBuffer:{getChannelData:()=>x}});
        nextSample+=1024;
      }
      const enabled=!$('execute').disabled;
      const notice=$('voiceNotice').hidden ? '' : $('voiceNotice').textContent;
      const stopped=!input.enabled && !voiceSession && !playback && !enabled &&
        (/语音已停止/.test($('answer').textContent) || /停止口令|停止收音指令/.test(notice));
      const unresolved=/未能核对|已过期|间断/.test(notice + $('answer').textContent);
      const recovery=!$('countRecovery').hidden && !enabled &&
        !$('recoveryCount').value && !$('promptText').value;
      return {stopped,cuts,attempts,failed,blocked,unresolved,recovery,markers,
        preview:enabled,corrected:enabled && activeCount()?.count===expected,
        verifyPreview:enabled && !activeCount() && !$('planCard').hidden &&
          $('answer').textContent.trim()==='打开独立成品核对',
        unchanged:job.revision===0 && !job.recentExport && !$('settings').open};
    };
    return !!learned;
}"""


def exercise(
    page, *, lang, examples, tests, paced=False, to_count=6, retry=None, whole_phrase=False
):
    paired = page.evaluate(_SETUP, examples)
    if not page.evaluate("navigator.mediaDevices.virtual===true"):
        raise RuntimeError("缺少虚拟音轨")
    page.click("#askPhoto")
    page.click("#audioOptions summary")
    page.wait_for_selector("#speechLanguage:enabled")
    page.select_option("#speechLanguage", lang)
    page.set_checked("#wholePhrase", whole_phrase)
    page.check("#readVoice")
    report = []
    for trial in tests:
        if trial["enrolled"] and not paired:
            report.append(
                {
                    "enrolled": True,
                    "gain": trial["gain"],
                    "target": trial["target"],
                    "enrollmentRejected": True,
                }
            )
            continue
        page.evaluate("b=>beginReplay(b)", trial["enrolled"])
        page.wait_for_selector("#listening:text('正在听')")
        page.click("#interpret")
        page.wait_for_selector("#stopRead:enabled")
        result = page.evaluate("input=>replay(input)", [trial["pcm"], paced, to_count])
        # Measure explicit re-entry separately. Never turn a miss into an ASR hit.
        needs_count = trial["target"] == "correct" and result["recovery"]
        if retry and needs_count and page.evaluate("!!voiceSession && !voiceSession.paused"):
            again = page.evaluate(
                "input=>replay(input)", [retry[trial["gain"]], paced, to_count, True]
            )
            result["retry"] = again
            needs_count = again["recovery"]
        if needs_count:
            page.fill("#recoveryCount", str(to_count))
            page.press("#recoveryCount", "Enter")
            result["manualPreview"] = page.evaluate(
                """expected => activeCount()?.count === expected && !$('execute').disabled &&
                $('countRecovery').hidden && job.revision===0 && !$('settings').open &&
                !job.recentExport && (!voiceSession || voiceSession.paused)""",
                to_count,
            )
        report.append({k: v for k, v in trial.items() if k != "pcm"} | result)
    return report


def summarize(results):
    report = {}
    for enrolled in (False, True):
        samples = [r for rows in results.values() for r in rows if r["enrolled"] is enrolled]
        rejected = sum(bool(r.get("enrollmentRejected")) for r in samples)
        samples = [r for r in samples if not r.get("enrollmentRejected")]
        stops = [r for r in samples if r["target"] == "stop159"]
        corrections = [r for r in samples if r["target"] == "correct"]
        verification = [r for r in samples if r["target"] == "verify"]
        retries = [r["retry"] for r in corrections if "retry" in r]
        report["paired" if enrolled else "transcription"] = {
            "skippedEnrollment": rejected,
            "repeated": len(retries),
            "repeatCorrect": sum(r["corrected"] for r in retries),
            "repeatWrong": sum(r["preview"] and not r["corrected"] for r in retries),
            "repeatStops": sum(r["stopped"] for r in retries),
            "stops": len(stops),
            "stopped": sum(r["stopped"] for r in stops),
            "corrections": len(corrections),
            "corrected": sum(r["corrected"] for r in corrections),
            "unresolved": sum(bool(r.get("unresolved")) for r in samples),
            "verificationTrials": len(verification),
            "verificationPreviews": sum(r["verifyPreview"] for r in verification),
            "falseStops": sum(r["stopped"] for r in corrections + verification),
            "recoveryOffered": sum(bool(r.get("recovery")) for r in corrections),
            "manualPreviews": sum(bool(r.get("manualPreview")) for r in corrections),
            "wrongPreviews": sum(
                r["preview"]
                and not (
                    (r["target"] == "correct" and r["corrected"])
                    or (r["target"] == "verify" and r["verifyPreview"])
                )
                for r in samples
            ),
            "errors": sum(
                bool(
                    r["blocked"]
                    or r["failed"]
                    or not r["unchanged"]
                    or not r["cuts"]
                    or r.get("manualPreview") is False
                    or r.get("retry", {}).get("blocked")
                    or r.get("retry", {}).get("failed")
                    or not r.get("retry", {}).get("unchanged", True)
                )
                for r in samples
            ),
        }
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bank", type=Path)
    parser.add_argument("--engine", choices=("chromium", "webkit", "firefox"), default="chromium")
    parser.add_argument(
        "--require-all",
        action="store_true",
        help="Fail on missed stops, corrections or verification previews",
    )
    parser.add_argument(
        "--mlx-cpu", action="store_true", help="Use CPU for this isolated MLX replay only"
    )
    parser.add_argument(
        "--paced", action="store_true", help="Schedule virtual 16 kHz input on a wall clock"
    )
    parser.add_argument(
        "--to-count",
        type=int,
        choices=[n for n in range(1, 15) if n != 12],
        default=6,
        help="Expected new count for the generated 14-photo project (initially 12)",
    )
    repeats = parser.add_mutually_exclusive_group()
    repeats.add_argument(
        "--retry", action="store_true", help="Use the bank's distinct clean repeat after a miss"
    )
    repeats.add_argument(
        "--retry-overlap",
        action="store_true",
        help="Keep the other talker at the same RMS ratio for the independent repeat",
    )
    parser.add_argument(
        "--verification",
        action="store_true",
        help="Also test a distinct nonnumeric verify-delivery phrase per language (verify)",
    )
    parser.add_argument(
        "--reverse-enrollment", action="store_true", help="Swap the two calibration takes"
    )
    parser.add_argument(
        "--whole-phrase", action="store_true", help="Use the optional end-of-utterance decoder"
    )
    args = parser.parse_args()

    def local(event, args):
        if (
            event == "socket.connect"
            and args[0].family in (socket.AF_INET, socket.AF_INET6)
            and args[1][0] not in ("127.0.0.1", "::1")
        ):
            raise RuntimeError("仅支持离线回放")

    sys.addaudithook(local)
    try:
        matrix = cases(
            args.bank,
            retry=args.retry,
            retry_overlap=args.retry_overlap,
            verification=args.verification,
        )
        for config in matrix.values():
            if args.reverse_enrollment:
                config["examples"].reverse()
            config["paced"] = args.paced
            config["whole_phrase"] = args.whole_phrase
            config["to_count"] = args.to_count
    except ValueError as exc:
        parser.error(str(exc))
    if args.mlx_cpu:
        os.environ["PIXCULL_MLX_DEVICE"] = "cpu"
    from pixcull import studio_assistant

    if not studio_assistant.voice_languages()["whisper"]:
        parser.error("缺少本地多语种模型")
    # Some local engines print their version when first imported. Keep stdout
    # machine-readable and warm both recognizers before comparing conditions.
    from pixcull import studio_voice
    from pixcull.studio_recognizer import chinese, recognizer

    with (
        contextlib.closing(chinese),
        contextlib.closing(recognizer),
        contextlib.redirect_stdout(sys.stderr),
    ):
        for lang in ("zh", "ja"):
            studio_voice.prepare(lang)
        results = run_cases(args.engine, matrix, exercise)
    totals = summarize(results)
    print(
        json.dumps(
            {
                "path": "virtual-input-local-asr",
                "engine": args.engine,
                "wholePhrase": args.whole_phrase,
                "paced": args.paced,
                "toCount": args.to_count,
                "retry": args.retry or args.retry_overlap,
                "retryOverlap": args.retry_overlap,
                "reverseEnrollment": args.reverse_enrollment,
                "verification": args.verification,
                "mlx": "cpu" if args.mlx_cpu else "default",
                "summary": totals,
                "results": results,
            },
            indent=2,
        )
    )
    if any(
        r["skippedEnrollment"]
        or r["errors"]
        or r["wrongPreviews"]
        or r["falseStops"]
        or r["repeatWrong"]
        or r["repeatStops"]
        for r in totals.values()
    ):
        raise SystemExit(1)
    if args.require_all and any(
        r["unresolved"]
        or r["stopped"] < r["stops"]
        or r["corrected"] < r["corrections"]
        or r["verificationPreviews"] < r["verificationTrials"]
        for r in totals.values()
    ):
        raise SystemExit(2)


if __name__ == "__main__":
    main()
