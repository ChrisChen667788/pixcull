// Independent stop-phrase spotter. Works exclusively on 16 kHz frames already
// available to Studio. The example and the moving window never leave this tab.
class StopVariationError extends Error {}
const stopSignal = (() => {
  const size = 400,
    hop = 160,
    bands = 110;
  const taper = Float32Array.from(
    { length: size },
    (_, i) => 0.5 - 0.5 * Math.cos((2 * Math.PI * i) / (size - 1)),
  );
  const poles = Float32Array.from({ length: bands * 2 }, (_, i) => {
    const hz = 70 + 32 * i;
    return 2 * Math.cos((2 * Math.PI * hz) / 16000);
  });

  // Goertzel pairs on a 32 Hz grid. Compare spectral shape,
  // not microphone gain. Ignore silent frames instead of matching their noise.
  function describe(input) {
    const win = new Float32Array(size);
    const frames = [];
    for (let at = 0; at + size <= input.length; at += hop) {
      let energy = 0;
      for (let i = 0; i < size; i++) {
        const v = input[at + i] / 32768;
        energy += v * v;
        win[i] = v * taper[i];
      }
      const unit = new Float32Array(bands);
      const rms = Math.sqrt(energy / size);
      frames.push({ rms, unit });
      if (rms < 0.002) continue;
      let sum = 0;
      for (let i = 0; i < poles.length; i++) {
        const c = poles[i];
        let a = 0,
          b = 0;
        for (let j = 0; j < size; j++) {
          const u = win[j] + c * a - b;
          b = a;
          a = u;
        }
        const power = a * a + b * b - c * a * b;
        unit[i >> 1] += power;
        sum += power;
      }
      let mean = 0;
      for (let i = 0; i < bands; i++) {
        unit[i] = Math.pow(unit[i] / (sum + 1e-12), 0.12);
        mean += unit[i] / bands;
      }
      const ref = unit.slice();
      let norm = 1e-9;
      for (let i = 0; i < bands; i++) {
        let around = 0,
          num = 0;
        for (let j = Math.max(0, i - 6); j <= Math.min(i + 6, bands - 1); j++) {
          around += ref[j];
          num++;
        }
        unit[i] -= (0.75 * around) / num + 0.25 * mean;
        unit[i] = Math.max(0, unit[i]);
        norm += unit[i] * unit[i];
      }
      norm = Math.sqrt(norm);
      for (let i = 0; i < bands; i++) unit[i] /= norm;
    }
    return frames;
  }
  function template(input) {
    const frames = describe(input);
    const peak = frames.reduce((m, f) => Math.max(m, f.rms), 0);
    const gate = Math.max(0.0025, 0.025 * peak);
    const first = frames.findIndex((f) => f.rms >= gate);
    let end = frames.length;
    while (end > 0 && frames[end - 1].rms < gate) --end;
    return frames.slice(first, end);
  }
  function dot(x, y) {
    let sum = 0;
    for (let k = 0; k < bands; k++) sum += x[k] * y[k];
    return sum;
  }
  // Repeated vowels, hum and stationary noise are poor stop words. Calibrate
  // the floor against the example's own average spectral similarity.
  function example(input) {
    const frames = template(input);
    const active = frames.filter((f) => f.rms >= 0.003);
    if (
      frames.length < 24 ||
      frames.length > 145 ||
      active.length < 20 ||
      active.length < frames.length * 0.45 ||
      !active.some((f) => f.rms > 0.025)
    )
      throw Error('请在安静处清晰说一次短口令，约 0.3 至 1.4 秒。');
    const mean = new Float32Array(bands);
    for (const frame of active) for (let i = 0; i < bands; i++) mean[i] += frame.unit[i] / active.length;
    const baseline = dot(mean, mean);
    if (baseline > 0.58 || baseline < 0.04)
      throw new StopVariationError('声音缺少变化，请换一个清晰的短口令。');
    // Short, repetitive examples have a higher chance of coincidental matches.
    const floor = Math.max(0.75, 0.55 + baseline / 2) + Math.max(0, 40 - active.length) * 0.002;
    return { frames, floor };
  }

  // Estimate how much of the expected spectrum is present. An unrelated
  // louder voice may add peaks but cannot substitute for missing target bands.
  // Cap every contribution at its template weight and allow 4x attenuation.
  function coverage(expected, observed, gain = 4) {
    let sum = 0;
    for (let i = 0; i < bands; i++) sum += expected[i] * Math.min(expected[i], gain * observed[i]);
    return sum;
  }

  // Keep one column per recent time step. Every possible alignment ending
  // now reuses the same dot products, irrespective of the length of the take.
  function align(word, similarity, emphasis = 'uniform', focus = 0) {
    const rows = [];
    word.frames.forEach((f, i) => {
      if (f.rms >= 0.003) rows.push(i);
    });
    // Short utterances often share the final vowel or plosive. Require
    // more of the onset, keeping the mean frame weight at one.
    const weights = rows.map((_, i) => (emphasis === 'onset' ? 1.5 - i / (rows.length - 1) : 1));
    if (emphasis === 'energy') {
      // Brief unvoiced gaps in long phrases are easily masked by a second
      // speaker. Keep all frames, but cap their gain around the enrolment
      // level and normalize to preserve the same decision threshold.
      const mean = rows.reduce((s, i) => s + word.frames[i].rms, 0) / rows.length;
      const energy = rows.map((i) => {
        const relative = word.frames[i].rms / mean;
        const steady = Math.min(1.5, Math.max(0.5, Math.sqrt(relative)));
        const accented = Math.min(2, Math.max(0.25, relative ** 1.5));
        return steady + focus * (accented - steady);
      });
      const scale = rows.length / energy.reduce((s, v) => s + v, 0);
      for (let i = 0; i < weights.length; i++) weights[i] = energy[i] * scale;
    }
    const m = word.frames.length;
    const min = Math.round(0.72 * m),
      max = Math.ceil(1.32 * m);
    const columns = [];
    const paths = [];
    for (let n = min; n <= max; n++) paths.push(rows.map((i) => n - 1 - Math.floor((i * n) / m)));
    return (frame) => {
      const col = columns.length === max ? columns.pop() : new Float32Array(rows.length);
      for (let i = 0; i < rows.length; i++)
        col[i] = similarity(word.frames[rows[i]].unit, frame.unit) * weights[i];
      columns.unshift(col);
      let best = 0;
      for (let n = min; n <= columns.length; n++) {
        const path = paths[n - min];
        let total = 0;
        for (let i = 0; i < rows.length; i++) total += columns[path[i]][i];
        best = Math.max(best, total / rows.length);
      }
      return best;
    };
  }
  function matches(reference, take) {
    const verify = align(reference, dot);
    return take.frames.some((frame) => verify(frame) >= 0.7);
  }
  function repetitive(left, right) {
    const regions = right.map((f) => regional(f.unit, false));
    let sum = 0;
    for (const a of left) {
      const ref = regional(a.unit, true);
      for (let j = 0; j < right.length; j++)
        sum += (coverage(a.unit, right[j].unit) + localCoverage(ref, regions[j])) / 2;
    }
    return sum / (left.length * right.length) > 0.52;
  }
  function pair(first, second) {
    // Alignment windows and frequency caps are directional. Swapping two
    // takes must not enable a rejected phrase or weaken its false-stop guard.
    if (!matches(first, second) || !matches(second, first))
      throw Error('两次口令差异较大，请以相同语速重录第二次。');
    if (first.frames.length >= 55 && second.frames.length >= 55) {
      const left = first.frames.filter((f) => f.rms >= 0.003);
      const right = second.frames.filter((f) => f.rms >= 0.003);
      if (repetitive(left, right) || repetitive(right, left))
        return [{ ...first, strict: true }, { ...second, strict: true }];
    }
    return [first, second];
  }
  // A neighbouring voice may dominate one part of the spectrum. Match
  // shape inside each 704 Hz region while preserving the reference weights.
  // The second half of a reference stores the cap for each contribution.
  function regional(unit, reference) {
    const result = new Float32Array(reference ? bands * 2 : bands);
    for (let start = 0; start < bands; start += 11) {
      let energy = 1e-6;
      for (let i = start; i < start + 11; i++) energy += unit[i] * unit[i];
      const scale = Math.sqrt(energy);
      for (let i = start; i < start + 11; i++) {
        result[i] = reference ? unit[i] * scale : unit[i] / scale;
        if (reference) result[i + bands] = unit[i] / scale;
      }
    }
    return result;
  }
  function localCoverage(expected, observed) {
    let sum = 0;
    for (let i = 0; i < bands; i++) sum += expected[i] * Math.min(expected[i + bands], observed[i]);
    return sum;
  }
  // A short-lived coincidence near the threshold can survive a full alignment
  // when another voice covers the quieter syllables. Keep decisive matches
  // immediate. Marginal long phrases need support across adjacent 10 ms hops.
  function confirmation(short) {
    let run = 0;
    return (a, b) => {
      const margin = a + b;
      if (margin < 0 || Math.min(a, b) <= -0.045 || !Number.isFinite(margin)) {
        run = 0;
        return false;
      }
      return short || margin >= 0.02 || ++run >= 8;
    };
  }
  function detector(words) {
    const short = words.some((w) => w.frames.length < 55);
    const confirmed = confirmation(short);
    // Estimate syllable contrast separately from gain. If both recordings
    // contain strong accents, rely more on the peaks that survive masking.
    // Steadier phrases need additional spectral evidence to reject near misses.
    const focus = short ? 0 : Math.min(...words.map((word) => {
      const r = word.frames.filter((f) => f.rms >= 0.003).map((f) => f.rms);
      const mean = r.reduce((s, x) => s + x, 0) / r.length;
      const cv = Math.sqrt(r.reduce((s, x) => s + (x / mean - 1) ** 2, 0) / r.length);
      return Math.max(0, Math.min(1, (cv - 0.5) * 10));
    }));
    // Local coverage has a different scale. Retain the penalty for brief
    // or repetitive examples instead of lowering the global threshold.
    const floors = words.map((w) => {
      const local = 0.6 + (w.floor - 0.75) * 0.65;
      return short ? local : (local + w.floor) / 2 + 0.0125 * (1 - focus);
    });
    // Long phrases can also use whole-frame evidence. Combine both scores
    // on the same time path, so two unrelated speakers cannot each satisfy
    // a different alignment of the phrase.
    const feature = (unit, reference) => ({ unit, region: regional(unit, reference) });
    const gain = words.every((w) => w.strict) ? 1 : 4;
    const match = (a, b) => {
      const local = localCoverage(a.region, b.region);
      return short ? local : (local + coverage(a.unit, b.unit, gain)) / 2;
    };
    const paths = words.map((word) => {
      const frames = word.frames.map(({ rms, unit }) => ({ rms, unit: feature(unit, true) }));
      return align({ frames }, match, short ? 'onset' : 'energy', focus);
    });
    let tail = new Int16Array();
    return (block) => {
      const input = new Int16Array(tail.length + block.length);
      input.set(tail);
      input.set(block, tail.length);
      const windows = describe(input);
      tail = input.slice(windows.length * hop);
      for (const frame of windows) {
        const observation = { unit: feature(frame.unit, false) };
        const a = paths[0](observation) - floors[0];
        const b = paths[1](observation) - floors[1];
        if (confirmed(a, b)) return true;
      }
      return false;
    };
  }
  return { example, pair, detector };
})();

// Neither calibration pass is submitted for transcription. Retain only the
// spectral template while the assistant is open, never a recording or a label.
let stopExamples = [];
function resetStopExamples() {
  stopExamples = [];
  renderStopSetup();
}
function renderStopSetup() {
  const recording = voiceSession?.training;
  const negative = recording === 'control';
  const testing = recording === 'practice' || negative;
  const n = stopExamples.length;
  $('stopSetup').dataset.ready = String(n === 2);
  if (n !== 2) $('stopThrough').checked = false;
  $('stopFallback').hidden = n !== 2 || $('talkMode').value !== 'auto';
  $('stopThrough').disabled = !!voiceSession;
  const brief = n === 2 && stopExamples.some((word) => word.frames.length < 55);
  $('stopShort').hidden = !brief;
  if (brief) {
    const phrase = { en: 'Stop listening', ja: '音声停止' }[$('speechLanguage').value] || '停止收音';
    text('stopShort', '口令偏短，重叠说话时可能漏听。建议改录“' + phrase + '”，或按 Esc 停止。');
  }
  text(
    'stopState',
    testing
      ? '正在试说'
      : recording
        ? '正在录入'
        : n === 2
          ? '本次已启用'
          : n === 1
            ? '已录 1 / 2'
            : '未录入',
  );
  text(
    'stopHelp',
    testing
      ? negative
        ? '请说一句常用指令，例如“显示相似照片”。不要说停止口令。仅在本页检查误停，不转写、不执行。'
        : '说一次口令。只测试声音匹配，不转写、不执行操作。'
      : recording
        ? '现在说一次口令，停顿后自动结束。这段声音不会转写。'
        : n === 2
          ? stopExamples[0].strict
            ? '口令的音节较相似。请先试说，再检查误停。可按 Esc 停止，关闭助手即清除。'
            : '请试说口令，再用常用指令检查误停。嘈杂时可按 Esc 或点“停止语音”。关闭助手即清除。'
          : n === 1
            ? '请再说一次相同口令。两遍匹配后才能启用。'
            : '建议说两遍“' +
              ({ en: 'Stop listening', ja: '音声停止' }[$('speechLanguage').value] || '停止收音') +
              '”。单字或常用词容易误停。仅在本页匹配，关闭助手即清除。',
  );
  text('learnStop', recording ? '取消录入' : n ? '录入第二遍' : '录入第一遍');
  $('learnStop').hidden = n === 2;
  $('learnStop').disabled = audioSuspended || !!preparingVoice || (!!voiceSession && !recording);
  text('tryStop', recording === 'practice' ? '取消试说' : '试说口令');
  $('tryStop').hidden = n !== 2;
  $('tryStop').disabled = audioSuspended || !!preparingVoice || (!!voiceSession && recording !== 'practice');
  text('checkFalseStop', negative ? '取消检查' : '检查误停');
  $('checkFalseStop').hidden = n !== 2;
  $('checkFalseStop').disabled = audioSuspended || !!preparingVoice || (!!voiceSession && !negative);
  text('forgetStop', n === 1 ? '清除第一遍' : '清除口令');
  $('forgetStop').hidden = !n || !!recording;
  $('forgetStop').disabled = !!voiceSession;
}
function acceptStopExample(blocks) {
  const input = new Int16Array(1024 * blocks.length);
  blocks.forEach((block, i) => input.set(block, i * 1024));
  try {
    const next = stopSignal.example(input);
    stopExamples = stopExamples.length ? stopSignal.pair(stopExamples[0], next) : [next];
    stopVoice(
      stopExamples.length < 2
        ? '第一遍已完成。请再录一次。'
        : stopExamples.some((sample) => sample.frames.length < 55)
          ? '口令较短，可能误停或漏听。请先试说，也可以清除后改用更长的短语。'
          : stopExamples[0].strict
            ? '口令已录入，音节较相似。请先试说，再点“检查误停”说一条常用指令。'
            : '口令已就绪。请先试说，点“开启语音”后生效。',
    );
    $(stopExamples.length === 2 ? 'tryStop' : 'learnStop').focus({ preventScroll: true });
  } catch (err) {
    const retained = stopExamples.length === 1;
    const phrase = { en: 'Microphone off', ja: 'マイクを切って' }[$('speechLanguage').value] || '关闭麦克风';
    const reason = err instanceof StopVariationError
      ? '声音变化太少。' + (retained ? '请按第一遍的语速再说一次。' : '请自然连读“' + phrase + '”，不要拖长单音。')
      : err.message;
    stopVoice(reason + (retained
      ? '已保留第一遍。换口令请先点“清除第一遍”。'
      : '未启用个人口令，仍可按 Esc 或点“停止语音”。'));
    $('learnStop').focus({ preventScroll: true });
  } finally {
    input.fill(0);
  }
}
$('learnStop').onclick = () => (voiceSession?.training ? stopVoice('已取消录入。') : beginCapture(true));
$('tryStop').onclick = () =>
  voiceSession?.training === 'practice' ? stopVoice('已取消试说。') : beginCapture('practice');
$('checkFalseStop').onclick = () =>
  voiceSession?.training === 'control' ? stopVoice('已取消检查。') : beginCapture('control');
$('forgetStop').onclick = () => {
  resetStopExamples();
  text('listening', '个人停止口令已清除。');
  $('learnStop').focus({ preventScroll: true });
};
