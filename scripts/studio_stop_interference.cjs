// Offline-only replay. The bank supplies *synthetic* commands, never a speaker ID.
// node scripts/studio_stop_interference.cjs BANK.json DIRECTORY [dev|holdout|all|alternate|paired]
// Raw backgrounds are decoded via a pipe and never persisted. Only print counts.
'use strict';
const fs = require('node:fs');
const path = require('node:path');
const { spawnSync } = require('node:child_process');
const source = fs.readFileSync(path.join(__dirname, '../pixcull/report/templates/studio_stop.js'), 'utf8');
const { example, pair, detector } = new Function(
  source.slice(0, source.indexOf('let stopExamples')) + ';return stopSignal;',
)();

function decode(file, fraction) {
  const opts = { stdio: ['ignore', 'pipe', 'ignore'], timeout: 15000, maxBuffer: 512000 };
  const safe = ['-v', 'error', '-protocol_whitelist', 'file,pipe', '-f', 'mov'];
  const meta = spawnSync('ffprobe', [...safe, '-show_entries', 'format=duration', '-of', 'csv=p=0', file], opts);
  const duration = Number(meta.stdout);
  if (meta.status !== 0 || !Number.isFinite(duration) || duration < 4) return null;
  const output = spawnSync('ffmpeg', ['-nostdin', ...safe, '-ss', String((duration - 4) * fraction),
    '-i', file, '-map', '0:a:0', '-t', '4', '-ac', '1', '-ar', '16000', '-f', 's16le', 'pipe:1'], opts);
  if (output.status !== 0 || output.stdout.length !== 128000) return null;
  return pcm(output.stdout);
}

function pcm(buf) {
  return new Int16Array(buf.buffer, buf.byteOffset, buf.length / 2);
}

function rms(x) {
  let sum = 0, count = 0;
  for (const s of x) if (Math.abs(s) > 128) { sum += s * s; count++; }
  return count ? Math.sqrt(sum / count) : 0;
}

function mix(background, command, offset, gain) {
  const a = 2000 * gain / rms(background), b = command ? 2000 / rms(command) : 0;
  return Int16Array.from(background, (v, i) => Math.min(32767, Math.max(-32768,
    Math.round(a * v + b * (command?.[i - offset] || 0)))));
}

function fitOffset(length, command, preferred) {
  const offset = Math.min(preferred, length - command.length - 2048);
  if (offset < 0) throw Error();
  return offset;
}

function trigger(templates, data) {
  const step = detector(templates);
  for (let t = 0; t < data.length; t += 1024)
    if (step(data.subarray(t, t + 1024))) return t + 1024;
  return Infinity;
}

function replay(bank, folder, split) {
  if (!['all', 'dev', 'holdout', 'alternate', 'paired'].includes(split)) throw Error();
  const alternate = split === 'alternate', paired = split === 'paired';
  let pending = null;
  const files = fs.readdirSync(folder, { withFileTypes: true })
    .filter(f => f.isFile() && !f.name.startsWith('.') && /\.m4a$/i.test(f.name))
    .map(f => f.name).sort();
  const summary = { split, total: files.length, candidates: 0, used: 0, unreadable: 0, quiet: 0, changed: 0, results: {} };
  const words = ['zh','en','ja'].map(lang => {
    const read = key => {
      const buffer = Buffer.from(bank[lang][key], 'base64');
      if (buffer.length < 6400 || buffer.length > 128000 || buffer.length % 2) throw Error();
      const samples = pcm(buffer);
      if (!rms(samples)) throw Error();
      return samples;
    };
    const templates = pair(example(read('stop150')), example(read('stop200')));
    const row = summary.results[lang] = { backgroundTriggers: 0, levels: {} };
    return { read, templates, row };
  });
  for (const [index, name] of files.entries()) {
    if (!paired && !alternate && split !== 'all' && (index % 3 === 2) !== (split === 'holdout')) continue;
    summary.candidates++;
    const file = path.resolve(folder, name);
    const before = fs.lstatSync(file);
    if (!before.isFile()) throw Error();
    let data, readable = false;
    for (const fraction of (paired ? [0.24, 0.73, 0.47] : alternate ? [0.82, 0.55, 0.08] : [0.37, 0.68, 0.18])) {
      const x = decode(file, fraction);
      if (!x) continue;
      readable = true;
      // Demand activity throughout the insertion window, including the first syllable.
      if ([0,1,2,3,4,5].filter(i => rms(x.subarray(12800+i*4000,16800+i*4000)) > 260).length >= 5) {
        data = x; break;
      }
    }
    const after = fs.lstatSync(file);
    if (after.size !== before.size || after.mtimeMs !== before.mtimeMs || after.ino !== before.ino) {
      summary.changed++; continue;
    }
    if (!data) { summary[readable ? 'quiet' : 'unreadable']++; continue; }
    summary.used++;
    if (paired) {
      if (!pending) { pending = data; continue; }
      data = mix(pending, data, 0, 1);
      pending = null;
    }
    for (const { read, templates, row } of words) {
      if (Number.isFinite(trigger(templates, mix(data, null, 0, 1)))) row.backgroundTriggers++;
      const offset = 12800 + (paired ? 550 : 400) * (index % 9);
      const cmd = paired ? read(index % 3 ? 'stop185' : 'stop159') : alternate ? read(index % 2 ? 'stop175' : 'stop185') : read(index % 2 ? 'stop159' : 'stop197');
      const other = read('cmd' + ((index + (paired ? 5 : alternate ? 11 : 0)) % 23 + 1));
      // Some spoken controls last >3s. Move the onset, never truncate the
      // last syllables. Reserve two detector blocks after both utterances.
      if (fitOffset(data.length, cmd, offset) !== offset) throw Error();
      const controlOffset = fitOffset(data.length, other, offset);
      if (controlOffset !== offset) row.shiftedControls = (row.shiftedControls || 0) + 1;
      for (const gain of [0.7, 1, 1.4]) {
        const stat = row.levels[gain] ??= { trials: 0, hits: 0, early: 0, late: 0, controlTriggers: 0 };
        stat.trials++;
        const t = trigger(templates, mix(data, cmd, offset, gain));
        if (t <= offset) stat.early++;
        else if (t <= offset + cmd.length + 2048) stat.hits++;
        else if (Number.isFinite(t)) stat.late++;
        if (Number.isFinite(trigger(templates, mix(data, other, controlOffset, gain)))) stat.controlTriggers++;
      }
    }
  }
  if (paired) summary.unpaired = Number(!!pending);
  return summary;
}
if (require.main === module) {
  try {
    const result = replay(JSON.parse(fs.readFileSync(process.argv[2], 'utf8')), process.argv[3], process.argv[4] || 'dev');
    console.log(JSON.stringify(result, null, 2));
    if (!result.used || result.changed || (result.split === 'paired' && result.used < 2))
      process.exitCode = 1;
  } catch {
    console.error('Cannot run offline replay. Check synthetic bank, local directory and split.');
    process.exitCode = 2;
  }
}
module.exports = { mix, fitOffset, trigger, replay };
