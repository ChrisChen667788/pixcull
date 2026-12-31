"""Real-time Web Audio stop rehearsal with a local *synthetic* PCM16 bank.

Run python -m scripts.studio_audio_loopback BANK.json --engine chromium.
Per zh/en/ja, supply base64 mono 16 kHz stop150, stop200 (enrollment),
stop159 (held out), cmd11 (control) and cmd14 (concurrent output).
Virtual input and output tracks only. This exercises browser audio clocks,
not a native duplex model, a real microphone, speech synthesis or ASR.
"""

from __future__ import annotations

import argparse
import base64
import json
from pathlib import Path

import numpy as np

from scripts.studio_voice_trial import run_cases

_INVALID = "请提供本地合成测试库，含中英日各两次录入、独立停止样本与两种对照。"
_KEYS = ("stop150", "stop200", "stop159", "cmd11", "cmd14")


def cases(path):
    try:
        if path.is_symlink() or not path.is_file() or path.stat().st_size > 32 << 20:
            raise ValueError
        source = json.loads(path.read_bytes())
        result = {}
        for lang, other in (("zh", "ja"), ("en", "zh"), ("ja", "en")):
            row = {key: source[lang][key] for key in _KEYS}
            row["other"] = source[other]["cmd11"]
            takes = []
            for value in row.values():
                pcm = base64.b64decode(value, validate=True)
                if not 6400 <= len(pcm) <= 192000 or np.frombuffer(pcm, dtype="<i2").std() < 64:
                    raise ValueError
                takes.append(pcm)
            if len(set(takes)) != len(takes):
                raise ValueError
            result[lang] = {"clips": row}
        return result
    except (OSError, TypeError, ValueError, KeyError, RecursionError):
        raise ValueError(_INVALID) from None


_SETUP = """clips => {
  // Never fall through to a physical microphone. The signal counted as
  // output terminates in its own virtual track, never in the speakers.
  let virtualInput;
  Object.defineProperty(navigator, 'mediaDevices', {value:{
    virtual:true, enumerateDevices:async()=>[],
    getUserMedia:async()=>virtualInput.stream
  }});
  const ctx = new AudioContext();
  virtualInput = ctx.createMediaStreamDestination();
  const sink = ctx.createMediaStreamDestination(), level = ctx.createAnalyser();
  level.fftSize = 1024;
  level.connect(sink);
  const pcm = key => new Int16Array(Uint8Array.from(atob(clips[key]), x=>x.charCodeAt(0)).buffer);
  stopExamples = stopSignal.pair(...['stop150','stop200'].map(key=>stopSignal.example(pcm(key))));
  renderStopSetup();
  const metrics = window.probe = {overlapBlocks:0,stopOverlapBlocks:0, reads:0,cuts:0, asr:0, blocked:0};
  let player = null, origin, input, phase = '';
  function sound(key, outlet, repeat=false, gain=1) {
    const samples=pcm(key), data=ctx.createBuffer(1,samples.length,16000);
    const channel=data.getChannelData(0);
    let power=0, count=0;
    for (const x of samples) if(Math.abs(x)>128){power+=x*x;count++}
    const scale=gain*0.08/Math.sqrt(power/count);
    for (let i=0;i<samples.length;i++) channel[i]=samples[i]*scale;
    const track=ctx.createBufferSource();
    track.buffer=data;
    track.loop=repeat;
    track.connect(outlet);
    track.start();
    return track;
  }
  Object.defineProperty(window, 'speechSynthesis', {value:{
    getVoices:()=>[{localService:true,lang:'zh-CN'}],
    speak(item) {
      player=sound('cmd14',level,true);
      metrics.reads++;
      item.onstart();
    },
    cancel() {
      if (player) {
        player.stop();
        player=null;
        metrics.cuts++;
        metrics.cutMs=Math.round(1000*(ctx.currentTime-origin));
      }
    }
  }});
  window.SpeechSynthesisUtterance=class {};
  const dispatch=api;
  api=(op,args)=>{
    if(op==='hear')metrics.asr++;
    if(op==='verifyPlan'||op==='voiceCancel')return dispatch(op,args);
    if(op==='voiceLanguages')return Promise.resolve({whisper:false});
    metrics.blocked++;
    return Promise.reject(Error('非试验操作'));
  };
  window.watchInput=async()=>{
    await ctx.resume();
    const session=voiceSession;
    if (!session?.stopOnly || !session.processor) throw Error('未进入仅检查停止口令的通道');
    input=session.stream.getAudioTracks()[0];
    const processor=session.processor, process=processor.onaudioprocess;
    metrics.inputHz=session.context.sampleRate;
    metrics.virtualHz=ctx.sampleRate;
    const wave=new Float32Array(level.fftSize);
    processor.onaudioprocess = e=>{
      level.getFloatTimeDomainData(wave);
      if(player && wave.some(x=>Math.abs(x)>.005) &&
         e.inputBuffer.getChannelData(0).some(x=>Math.abs(x)>.005)){
        metrics.overlapBlocks++;
        if(phase==='stop')metrics.stopOverlapBlocks++;
      }
      return process(e);
    };
  };
  window.challenge=async()=>{
    const control=sound('cmd11',virtualInput);
    await new Promise(resolve=>{control.onended=resolve});
    await new Promise(resolve=>setTimeout(resolve,350));
    metrics.controlPassed=!!voiceSession && !!playback && metrics.overlapBlocks>0;
    if (!metrics.controlPassed) return;
    phase='stop';
    origin=ctx.currentTime;
    sound('stop159',virtualInput);
    sound('other',virtualInput);
  };
  window.finishProbe=async()=>{
    metrics.released=input?.readyState==='ended' && !voiceSession && !playback;
    for(const track of [...virtualInput.stream.getTracks(),...sink.stream.getTracks()])track.stop();
    await ctx.close();
    return metrics;
  };
}"""


def exercise(page, *, clips):
    page.evaluate(_SETUP, clips)
    assert page.evaluate("navigator.mediaDevices.virtual===true")
    page.click("#askPhoto")
    page.fill("#promptText", "挑十二张")
    page.click("#audioOptions summary")
    page.check("#stopThrough")
    page.check("#readVoice")
    page.click("#voice")
    page.wait_for_selector("#listening:text('正在听')")
    page.evaluate("()=>watchInput()")
    page.click("#interpret")
    page.wait_for_selector("#stopRead:enabled")
    assert page.evaluate("!!playback && probe.reads===1")
    assert page.is_enabled("#execute") and "12 张" in page.inner_text("#answer")
    page.evaluate("()=>challenge()")
    page.evaluate("""async()=>{
        const end = performance.now()+5500;
        while (voiceSession && probe.controlPassed && performance.now()<end)
            await new Promise(resolve=>setTimeout(resolve,50));
    }""")
    result = page.evaluate("()=>finishProbe()")
    result["previewCleared"] = page.is_disabled("#execute") and page.is_hidden("#planCard")
    result["unchanged"] = page.evaluate("job.revision===0 && !job.recentExport")
    result["recognized"] = "个人停止口令" in page.inner_text("#voiceNotice")
    result["passed"] = passed(result)
    return result


def passed(result):
    return (
        all(
            result.get(k) is True
            for k in ("controlPassed", "released", "previewCleared", "unchanged", "recognized")
        )
        and result.get("stopOverlapBlocks", 0) > 0
        and result.get("cutMs", 0) > 0
        and result.get("cuts") == result.get("reads") == 1
        and result.get("asr") == result.get("blocked") == 0
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bank", type=Path)
    parser.add_argument("--engine", choices=["chromium", "webkit", "firefox"], default="chromium")
    opts = parser.parse_args()
    try:
        inputs = cases(opts.bank)
    except ValueError:
        parser.error(_INVALID)
    results = run_cases(opts.engine, inputs, exercise)
    print(
        json.dumps({"engine": opts.engine, "path": "browser-virtual", "results": results}, indent=2)
    )
    if not all(item["passed"] for item in results.values()):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
