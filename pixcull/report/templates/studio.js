'use strict';
const $ = (id) => document.getElementById(id),
  all = (q) => Array.from(document.querySelectorAll(q));
const names = { eyes: '闭眼', blur: '人脸模糊', over: '过曝', under: '欠曝' };
const states = {
  unknown: '未测',
  off: '关闭',
  clear: '正常',
  excepted: '例外',
  risk: '风险',
  no_face: '无人脸',
};
const verdict = { keep: '保留', maybe: '待定', cull: '淘汰' };
const scenes = {
  general: '通用',
  portrait: '人像',
  id: '证件照',
  event: '活动',
  wedding: '婚礼',
  family: '家庭',
  child: '儿童',
  school: '学校',
  maternity: '孕妇',
  private: '私房',
};
const defaultsCopy = () => ({ ...defaults });
const dialog = () => all('dialog[open]').at(-1);
let mode = 'personal',
  job,
  active = 0,
  anchor = 0,
  visible = [],
  chosen = new Set(),
  detail = false,
  filter = 'all',
  columns = 1,
  pitch = 200,
  running = false,
  saving = false,
  uploadTarget,
  scrollRAF,
  noticeTimer;
const viewport = $('viewport'),
  space = $('space');
const storage = (key, val) => {
  try {
    if (val === undefined) return localStorage.getItem(key);
    localStorage.setItem(key, val);
  } catch {}
};
function text(id, value) {
  $(id).textContent = value;
}
function press(el, yes) {
  el.setAttribute('aria-pressed', String(!!yes));
}
function node(tag, label, cls) {
  const e = document.createElement(tag);
  if (label != null) e.textContent = label;
  if (cls) e.className = cls;
  return e;
}
function button(label, action) {
  const e = node('button', label);
  e.type = 'button';
  e.onclick = () => safe(action);
  return e;
}
function showError(err) {
  const n = $('notice');
  (dialog() || document.body).append(n);
  n.textContent = err.message || String(err);
  n.hidden = false;
  clearTimeout(noticeTimer);
  noticeTimer = setTimeout(() => (n.hidden = true), 6500);
}
async function safe(fn) {
  try {
    return await fn();
  } catch (err) {
    showError(err);
  }
}
async function send(url, body, type = 'application/json', signal) {
  const res = await fetch(url, {
    method: 'POST',
    priority: 'high',
    signal,
    headers: { 'Content-Type': type, 'X-PixCull-Studio': '1' },
    body,
  });
  const data = await res.json();
  if (!res.ok) throw Object.assign(Error(data.error || '操作失败'), { code: data.code, retryAfter: data.retryAfter, index: data.index });
  return data;
}
let audioSuspended=false;
try { audioSuspended=sessionStorage.getItem('pc.audioPaused')==='1'; } catch {}
function api(action, extra = {}, signal) {
  if ((action==='hear' && audioSuspended) || (action!=='hear' && extra?.pcm!==undefined))
    return Promise.reject(Error('音频发送已暂停或请求不支持音频'));
  return send('/studio/api', JSON.stringify({ action, id: job?.id, revision: job?.revision, ...extra }),
    'application/json', signal);
}
const thumbnailStops = new Map(), constrainedGallery = new Set();
const previewRetries = new WeakMap();
function failedPreviews(id) {
  return all('img[data-failed]').map((image) => previewRetries.get(image)).filter((task) => task?.id === id);
}
function img(i, large = false, id = job.id) {
  let current = thumbnailStops.get(id);
  const e = node('img');
  e.alt = '';
  e.decoding = 'async';
  e.fetchPriority = large ? 'high' : 'low';
  e.draggable = false;
  let retry = 0;
  function markFailed() {
    const url = e.src, originalAlt = e.alt;
    e.alt = thumbnailStops.get(id) === current ? '预览不可用' : '预览已停止';
    e.dataset.failed = 'true';
    previewRetries.set(e, {id, run() {
      if (!e.isConnected || e.src !== url || job?.id !== id) return;
      current = thumbnailStops.get(id);
      retry = 0;
      delete e.dataset.failed;
      e.alt = originalAlt;
      e.src = url;
    }});
  }
  e.addEventListener('load', () => {
    if (previewRetries.delete(e)) delete e.dataset.failed;
  });
  e.onerror = () => {
    if (!e.isConnected) return;
    if (thumbnailStops.get(id) !== current || constrainedGallery.has(id) || retry++ >= 2) {
      markFailed();
      return;
    }
    const failed = e.src;
    setTimeout(() => {
      if (!e.isConnected || e.src !== failed) return;
      if (thumbnailStops.get(id) !== current) return markFailed();
      e.src = failed;
    }, 90 + Math.random() * 160);
  };
  e.src = '/studio/' + (large === 'original' ? 'original' : large ? 'large' : 'thumb') + '/' + id + '/' + i;
  return e;
}
function download(obj, file) {
  const a = node('a');
  a.href = URL.createObjectURL(new Blob([JSON.stringify(obj, null, 2)], { type: 'application/json' }));
  a.download = file + '.json';
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 2500);
}
function perf(name, start) {
  requestAnimationFrame(() =>
    requestAnimationFrame(() => {
      performance.measure('studio.' + name, { start, end: performance.now() });
      const entries = performance.getEntriesByName('studio.' + name);
      if (entries.length > 1000) performance.clearMeasures('studio.' + name);
    }),
  );
}
function setMode(next) {
  mode = next;
  text(
    'workflowHelp',
    {
      personal: '按画质和题材筛选，随时调整自己的选择。',
      commission: '标出客户必选片，再按约定数量筛选。',
      audit: '打开已完成的项目，核对选片清单与交付文件。',
    }[mode],
  );
  text(
    'privacy',
    mode === 'audit'
      ? '仅读取本机复核目录，不会修改成品。'
      : '拖入或选择照片会保存本机副本。打开目录仅读取原片。',
  );
  uploadTarget = null;
  all('[data-mode]').forEach((b) => press(b, b.dataset.mode === mode));
  $('choose').hidden = mode === 'audit';
  text('openFolder', mode === 'audit' ? '选择复核目录' : '打开本机目录');
  text('dropTitle', mode === 'audit' ? '核对交付清单' : '拖入照片或文件夹');
  text(
    'dropNote',
    mode === 'audit'
      ? '从 scores.csv 所在目录读取已批准委托或保留清单'
      : mode === 'commission'
        ? '先锁定必交照片，再按约定数量精选'
        : 'JPEG · PNG · HEIC · TIFF · RAW',
  );
}
all('[data-mode]').forEach((b) => (b.onclick = () => setMode(b.dataset.mode)));
let recentEpoch = 0;
async function home() {
  if (running || saving) throw Error('请先暂停任务或等候保存');
  remember();
  if (job) {
    fieldMonitor.leave();
    $('fieldLinks').checked = false;
    stopVoice();
    resetStopExamples();
    clearProvider();
    $('secret').value = '';
  }
  job = null;
  showSourceCheck();
  uploadTarget = null;
  $('exif').hidden = true;
  $('home').hidden = false;
  $('views').hidden = $('work').hidden = true;
  text('project', 'STUDIO');
  space.replaceChildren();
  $('strip').replaceChildren();
  $('big').removeAttribute('src');
  // Retire the previous project's resume handler before waiting for disk.
  const turn = ++recentEpoch;
  const list = $('recent');
  const retry = $('recentRetry');
  const focusOnReturn = document.activeElement === retry;
  list.replaceChildren();
  list.classList.remove('isEmpty');
  list.setAttribute('aria-busy', 'true');
  $('resume').hidden = retry.hidden = true;
  $('resume').onclick = null;
  text('projectTotal', '正在读取…');
  let projects;
  try {
    projects = await api('recent');
  } catch {
    if (turn !== recentEpoch || job) return;
    text('projectTotal', '未能读取。请重试或直接打开文件夹。');
    retry.hidden = false;
    if (!dialog() && focusOnReturn) retry.focus();
    return;
  } finally {
    if (turn === recentEpoch) list.removeAttribute('aria-busy');
  }
  if (turn !== recentEpoch || job) return;
  $('resume').hidden = !projects.length;
  text('projectTotal', projects.length ? projects.length + ' 个项目' : '');
  list.classList.toggle('isEmpty', !projects.length);
  if (!projects.length) {
    const empty = node('div', null, 'emptyProjects');
    empty.append(
      studioSymbol('folder'),
      node('b', '还没有项目'),
      node('p', '导入照片后，可以从这里恢复选片进度。'),
    );
    list.append(empty);
  }
  for (const p of projects) {
    const b = button('', () => openProject(p.id));
    b.append(
      img(0, false, p.id),
      node('b', p.title),
      node(
        'small',
        (p.mode === 'personal' ? '个人' : '委托') +
          ' · ' +
          p.total +
          ' 张 · ' +
          (p.task || p.paused ? '继续检测 ' + p.done : p.applied ? '已挑图' : '待挑图'),
      ),
    );
    b.title = p.title;
    list.append(b);
  }
  const last = storage('pixcull.studio.last');
  if (projects.length) $('resume').onclick = () =>
    safe(() => openProject(projects.find((p) => p.id === last)?.id || projects[0].id));
  if (focusOnReturn && document.activeElement === document.body && !dialog())
    (projects.length ? $('resume') : $('openFolder')).focus();
}
$('recentRetry').onclick = () => safe(home);
$('back').onclick = () => safe(home);
const cardCheck = createCardCheck();
$('openFolder').onclick = () => {
  cardCheck.reset();
  $('newProject').hidden = mode === 'audit';
  $('fresh').checked = false;
  text('folderTitle', mode === 'audit' ? '交付核对' : '从原目录打开');
  text(
    'folderHelp',
    mode === 'audit'
      ? '输入 scores.csv 所在文件夹的绝对路径，已登记项目将使用批准版本。'
      : '输入绝对路径，包含子文件夹。原片保留在此目录，之后可继续扫描。',
  );
  $('folder').showModal();
  $('path').focus();
};
let browseSequence = 0;
async function browse(path) {
  const seq = ++browseSequence;
  const data = await send('/browse', JSON.stringify({ path }));
  if (seq !== browseSequence || !$('folder').open) return;
  cardCheck.reset();
  $('path').value = data.path;
  const list = $('paths');
  list.replaceChildren();
  if (data.parent) list.append(button('↰ 上一级', () => browse(data.parent)));
  for (const entry of data.entries) {
    const next =
      data.path + (data.path.endsWith('/') || data.path.endsWith('\\') ? '' : '/') + entry.name;
    list.append(
      button('↳ ' + entry.name + (entry.n_images ? '　' + entry.n_images + ' 张' : ''), () =>
        browse(next),
      ),
    );
  }
}
$('browse').onclick = () => safe(() => browse($('path').value));
$('folder').addEventListener('close', () => ++browseSequence);
$('path').oninput = () => {
  ++browseSequence;
  cardCheck.reset();
  $('paths').replaceChildren();
};
$('local').onsubmit = (e) => {
  e.preventDefault();
  safe(async () => {
    const folder = $('path').value.trim();
    if (!folder) throw Error('请输入路径');
    const t = performance.now();
    if (mode === 'audit') {
      const report = await api('audit', { folder });
      $('folder').close();
      showAudit(report);
      return;
    }
    if ($('local').querySelector('.primary').disabled) return;
    const preflight = cardCheck.ticket();
    const open = cardCheck.beginOpen();
    let result;
    try {
      result = await api('create', { mode, folder, fresh: $('fresh').checked, preflight });
    } catch (err) {
      if (!open.release() || cardCheck.failed(preflight, err)) return;
      throw err;
    }
    if (!open.release()) return;
    $('folder').close();
    await openProject(result.id, t);
  });
};
function showAudit(report) {
  text(
    'auditStatus',
    (report.commission ? '委托第 ' + report.commission.revision + ' 版' : '基础核对 · 未验证委托') +
      ' · ' +
      report.selected +
      ' 张 · ' +
      (report.blockers.join('、') || '未发现阻断'),
  );
  const rows = $('auditRows');
  rows.replaceChildren();
  for (const c of report.commission?.checks || [])
    rows.append(node('p', c.id + ' · ' + c.status + ' ' + c.count + '/' + c.minimum));
  for (const r of report.rows.filter((r) => r.issues.some((i) => i !== 'unreviewed')).slice(0, 100))
    rows.append(node('p', r.name + ' · ' + r.issues.join(' / ')));
  $('auditSave').onclick = () => download(report, 'pixcull-review');
  $('audit').showModal();
}
$('auditNow').onclick = () => safe(async () => showAudit(await api('audit', { folder: job.output })));
async function unpack(entry) {
  if (entry.isFile)
    return [{ file: await new Promise((ok, no) => entry.file(ok, no)), name: entry.fullPath.slice(1) }];
  const reader = entry.createReader(),
    children = [];
  while (true) {
    const batch = await new Promise((ok, no) => reader.readEntries(ok, no));
    if (!batch.length) break;
    children.push(...batch);
  }
  const files = [];
  for (const sub of children) files.push(...(await unpack(sub)));
  return files;
}
const extensions = /\.(jpe?g|heic|tiff?|png|cr[23]|nef|arw|raf|orf|dng|rw2)$/i;
async function ingest(records) {
  if (mode === 'audit') throw Error('请打开复核目录');
  const start = performance.now();
  records = records.filter(
    (r) => extensions.test(r.name) && !r.name.split('/').some((t) => t.startsWith('.')),
  );
  if (!records.length) throw Error('未找到支持的照片');
  const uploads = records.map(({ name, file }) => ({ name, size: file.size, time: file.lastModified }));
  const id = uploadTarget || (await api('create', { mode, uploads })).id;
  uploadTarget = id;
  const pending = await api('open', { id });
  const index = new Map(records.map((r) => [r.name, r.file]));
  const queue = pending.missing.map((i) => [i, index.get(pending.rows[i].name)]);
  if (
    queue.some(
      ([i, file]) =>
        !file ||
        file.size !== pending.pending_files[i].size ||
        String(file.lastModified) !== pending.pending_files[i].time,
    )
  )
    throw Error('请重新拖入同一批次，文件名须匹配');
  let n = 0;
  for (let i = 0; i < queue.length; i += 4) {
    await Promise.all(
      queue.slice(i, i + 4).map(async ([k, file]) => {
        await send('/studio/upload/' + id + '/' + k, file, 'application/octet-stream');
        text('dropTitle', '本机导入 ' + ++n + ' / ' + queue.length);
      }),
    );
  }
  uploadTarget = null;
  setMode(mode);
  await openProject(id, start);
}
$('choose').onclick = () => $('files').click();
$('files').onchange = (e) => {
  const files = [...e.target.files];
  e.target.value = '';
  safe(() => ingest(files.map((file) => ({ name: file.name, file }))));
};
for (const name of ['dragenter', 'dragover', 'dragleave', 'drop'])
  $('drop').addEventListener(name, (e) => {
    e.preventDefault();
    $('drop').classList.toggle('drag', name === 'dragover' || name === 'dragenter');
    if (name !== 'drop') return;
    const entries = [...e.dataTransfer.items].map((i) => i.webkitGetAsEntry?.()).filter(Boolean);
    const files = [...e.dataTransfer.files];
    safe(async () =>
      ingest(
        entries.length
          ? (await Promise.all(entries.map(unpack))).flat()
          : files.map((file) => ({ name: file.name, file })),
      ),
    );
  });
function remember() {
  if (!job) return;
  storage(
    'pixcull.studio.' + job.id,
    JSON.stringify({ active, filter, density: $('density').value, top: viewport.scrollTop, detail }),
  );
}
window.addEventListener('pagehide', remember);
let openingProject;
const openingDialog = $('projectOpening');
function cancelOpening() {
  const pending = openingProject;
  if (!pending) return;
  openingProject = null;
  pending.controller.abort();
  openingDialog.close();
  if (!$('home').hidden) {
    // Creation may have succeeded. Refresh recents without recreating the project.
    $('openFolder').focus();
    safe(home);
  }
}
$('openingCancel').onclick = cancelOpening;
openingDialog.oncancel = (e) => { e.preventDefault(); cancelOpening(); };
$('openingRetry').onclick = () => {
  if (openingProject?.failed) safe(() => openProject(openingProject.id));
};
async function openProject(id, start = performance.now()) {
  if (openingProject?.id === id && !openingProject.failed) return;
  openingProject?.controller.abort();
  const pending = { id, controller: new AbortController() };
  openingProject = pending;
  if (job?.id !== id) {stopVoice();resetStopExamples();}
  text('openingTitle', '正在打开项目');
  text('openingDetail', '正在读取照片清单和选片进度…');
  text('openingCancel', '取消打开');
  $('openingRetry').hidden = true;
  if (!openingDialog.open) openingDialog.showModal();
  $('openingCancel').focus();
  const timer = setTimeout(() => {
    if (openingProject === pending)
      text('openingDetail', '仍在读取项目。可以取消等待，稍后从最近项目继续。');
  }, 3500);
  let next;
  try {
    next = await api('open', { id }, pending.controller.signal);
  } catch (err) {
    if (openingProject !== pending) return;
    pending.failed = true;
    text('openingTitle', '暂时无法打开项目');
    text('openingDetail', err.message || '请检查目录是否仍可访问。');
    text('openingCancel', '返回');
    $('openingRetry').hidden = false;
    $('openingRetry').focus();
    return;
  } finally {
    clearTimeout(timer);
  }
  if (openingProject !== pending) return;
  openingProject = null;
  openingDialog.close();
  if (next.missing?.length) {
    setMode(next.mode);
    uploadTarget = id;
    text('dropTitle', '继续导入 · 还缺 ' + next.missing.length + ' 张');
    text('dropNote', '请重新拖入原批次，只补齐缺失的照片');
    return;
  }
  actionHistory = [];
  pendingView = null;
  if (job?.id !== id) {
    stopVoice();
    clearProvider();
    $('secret').value = '';
  }
  job = next;
  storage('pixcull.studio.last', id);
  let state = {};
  try {
    state = JSON.parse(storage('pixcull.studio.' + id)) || {};
  } catch {}
  active = anchor = Math.min(state.active || 0, job.rows.length - 1);
  chosen = new Set([active]);
  filter = state.filter || 'all';
  $('density').value = state.density || 3;
  detail = !!state.detail;
  $('home').hidden = true;
  $('views').hidden = $('work').hidden = false;
  text('project', (job.mode === 'commission' ? '委托 · ' : '') + job.title);
  $('work').classList.remove('show', 'solo');
  if (job.statePending) saveFeedback('发现未提交的暂存文件 · 已载入上次保存的版本，请核对后继续', 'pending');
  else saveFeedback('', '');
  update();
  viewport.scrollTop = state.top || 0;
  paint();
  remember();
  const first = all('.frame img').slice(0, 12);
  if (first.length === 12)
    Promise.all(first.map((e) => e.decode()))
      .then(() => perf('first12', start))
      .catch(() => performance.mark('studio.first12_failed'));
  if (job.prompt && !job.task) {
    text('batch', '本批共 ' + job.total + ' 张。可按场景、数量和质量要求进行本机筛选。');
    $('ask').showModal();
  } else if (!dialog()) {
    // The modal opener lives on the now-hidden home screen. Restore a real
    // keyboard target without scrolling away from the remembered position.
    (detail ? $('detailView') : viewport).focus({ preventScroll: true });
  }
}
async function dismiss(open) {
  await api('dismiss');
  job.prompt = false;
  $('ask').close();
  if (open) settings();
  else if (job && !dialog()) {
    // The launcher can be hidden once a large folder opens.
    (detail ? $('detailView') : viewport).focus({ preventScroll: true });
  }
}
$('later').onclick = () => safe(() => dismiss(false));
$('now').onclick = () => safe(() => dismiss(true));
$('ask').oncancel = (e) => {
  e.preventDefault();
  safe(() => dismiss(false));
};
function match(r, k) {
  if (k.startsWith('and:') || k.startsWith('or:')) {
    const [op, keys] = k.split(':');
    return keys
      .split(',')
      .map(decodeURIComponent)
      [op === 'or' ? 'some' : 'every']((key) => match(r, key));
  }
  if (k.startsWith('clear:')) return r.checks?.[k.slice(6)] === 'clear';
  if (k.startsWith('group:')) return r.sets?.includes(+k.slice(6));
  if (k.startsWith('tag:')) return (r.label || '').split(' ').includes(k.slice(4));
  switch (k) {
    case 'all':
      return true;
    case 'selected':
      return !!r.selected;
    case 'issues':
      return !!r.issues?.length;
    case 'untagged':
      return !r.label;
    case 'star':
      return /★|[1-5]/.test(r.label || '');
    case 'color':
      return /Red|Yellow|Green|Blue|Purple/.test(r.label || '');
    case 'flag':
      return /⚑|拒绝/.test(r.label || '');
    case 'edited':
      return !!Object.keys(r.recipe || {}).length;
    case 'duplicate':
    case 'burst':
    case 'similar':
      return r.memberships?.includes(k);
    case 'manual':
      return !!r.manual;
    case 'unknown':
      return !r.checks || Object.values(r.checks).includes('unknown');
    default:
      return r.issues?.includes(k);
  }
}
function changeFilter(k) {
  const t = performance.now();
  filter = k;
  viewport.scrollTop = 0;
  update();
  chosen = new Set(visible.length ? [active] : []);
  anchor = active;
  paint();
  perf('filter', t);
  remember();
}
for (const [k, label] of Object.entries(names)) $('filter').add(new Option(label, k));
$('filter').onchange = (e) => changeFilter(e.target.value);
$('clear').onclick = () => changeFilter('all');
function update(manual = false) {
  if (!job) return;
  fieldMonitor.reconcile();
  const oldVisible = visible,
    oldActive = active;
  mountSets();
  visible = [];
  const counts = {
    all: 0,
    selected: 0,
    issues: 0,
    manual: 0,
    untagged: 0,
    star: 0,
    color: 0,
    flag: 0,
    duplicate: 0,
    similar: 0,
    burst: 0,
    edited: 0,
    unknown: 0,
    eyes: 0,
    blur: 0,
    over: 0,
    under: 0,
  };
  job.rows.forEach((r, i) => {
    for (const key of Object.keys(counts)) if (match(r, key)) counts[key]++;
    if (match(r, filter)) visible.push(i);
  });
  const recordingAs = [...$('tasteRole').options].find((o) => o.value === job.taste?.role)?.text;
  text('tasteHub', job.taste?.enabled ? '选片偏好 · ' + recordingAs + '记录中' : '选片偏好');
  if (filter.startsWith('group:')) visible = job.groups[+filter.slice(6)].indices.slice();
  if (!visible.includes(active)) {
    active = visible.find((i) => i >= active) ?? visible.at(-1) ?? 0;
    anchor = active;
  }
  chosen = new Set([...chosen].filter((i) => match(job.rows[i], filter)));
  if (!chosen.size && visible.length) chosen.add(active);
  $('filter').querySelector('[data-custom]')?.remove();
  if (![...$('filter').options].some((o) => o.value === filter)) {
    const option = new Option(
      filter.startsWith('clear:')
        ? names[filter.slice(6)] + ' · 仅正常'
        : filter.startsWith('group:')
          ? '当前分组'
          : '组合筛选',
      filter,
    );
    option.dataset.custom = '1';
    $('filter').add(option);
  }
  $('filter').value = filter;
  $('empty').hidden = !!visible.length;
  text('counts', '共 ' + job.total + ' 张 · 精选 ' + counts.selected + ' · 风险 ' + counts.issues);
  const list = $('groups');
  list.replaceChildren();
  for (const [k, label] of Object.entries({
    all: '全部照片',
    selected: '精选',
    manual: job.mode === 'commission' ? '人工判决 / 锁片' : '人工判决',
    issues: '风险照片',
    ...names,
    unknown: '有未测项',
    untagged: '无标签',
    ...Object.fromEntries(
      ['duplicate', 'burst', 'similar', 'edited'].filter((k) => counts[k]).map((k) => [k, facets[k]]),
    ),
  })) {
    const b = button(label, () => changeFilter(k));
    b.dataset.group = k;
    b.append(node('span', counts[k]));
    press(b, k === filter);
    list.append(b);
  }
  $('rescan').hidden = !job.directory;
  $('undo').disabled = !job.canUndo || !!job.task;
  press($('mediaGuard'), !!job.mediaGuard);
  text('mediaGuard', job.mediaGuard ? '关闭保护' : '开启保护');
  text('mediaGuardNote', job.mediaGuard
    ? '已开启 · 本项目仅允许媒体席交接。不会收回已有文件，也不限制其他项目或原盘访问。'
    : '未开启 · 普通输出不受临时名册限制。开启后阻止常规输出、图层、商品、侧车、普通交接与快照迁移。');
  $('handoff').hidden = !job.output;
  text('location', job.output || '');
  $('download').disabled = !job.applied;
  text('phase', job.draft ? '已暂停' : job.task ? '未完成' : job.scoresOffline ? '原片离线 · 复核表暂停' : job.applied ? '已完成' : '待处理');
  pickControls(job.task || job.draft ? 'resume' : 'idle');
  showSourceCheck();
  const pausedForResources = !!(job.draft && !job.task && job.pauseReason && job.pauseReason !== 'source');
  $('pauseResources').hidden = !pausedForResources;
  $('progress').hidden = !job.task && !job.draft;
  $('progress').max = job.total;
  $('progress').value = job.done;
  text(
    'status',
    job.task || job.draft
      ? '测量进度 ' + job.done + ' / ' + job.total + '。' +
        (job.pauseReason === 'background' ? '转入后台后已自动暂停。点击「继续检测」恢复。'
          : job.pauseReason === 'source' ? '原片读取中断，已保留检测设置和进度。'
          : job.pauseReason === 'queue' ? '等待解码超时，已保留进度。稍后可继续检测。'
          : pausedForResources ? (job.pauseReason === 'disk'
          ? '上次因项目盘空间不足暂停。腾出空间后可继续。'
          : '上次因系统负载或内存压力暂停。草稿已保留。') : '可继续上次任务。')
      : job.applied
        ? '已测 ' +
          job.done +
          ' 张 · 无法读取 ' +
          job.summary.unreadable +
          ' 张\n' +
          (job.settings.select
            ? '精选 ' + job.summary.selected + ' 张，目标 ' + job.summary.target + ' 张'
            : '仅检测') +
          ' · ' +
          scenes[job.summary.profile] +
          '规则'
        : job.mode === 'commission'
          ? '先按 1 锁定必交照片，再设置精选上限。'
          : '仅在本机测量画面和人脸质量。',
  );
  if (
    manual &&
    oldActive === active &&
    oldVisible.length === visible.length &&
    visible.every((i, n) => oldVisible[n] === i)
  ) {
    // Reuse decoded pixels and preserve zoom, edits and scroll during a verdict.
    for (const card of space.children) refreshVerdict(card, job.rows[+card.dataset.index]);
    inspect();
    paint();
  } else switchView(detail, false);
  remember();
}
let layoutWidth = 0;
function layout() {
  if (!job || detail) return;
  const w = viewport.clientWidth;
  layoutWidth = w;
  columns = Math.max(1, Math.floor(w / [380, 310, 256, 192, 144][+$('density').value - 1]));
  if (w < 550) columns = Math.max(2, columns);
  pitch = Math.floor(w / columns);
  space.style.height = Math.ceil(visible.length / columns) * pitch + 'px';
  space.replaceChildren();
  paint();
}
function refreshVerdict(card, r) {
  card.setAttribute(
    'aria-label',
    [
      r.name,
      r.manual ? verdict[r.manual] : r.selected ? '精选' : '',
      r.label,
      r.issues?.length ? '有风险' : '',
    ]
      .filter(Boolean)
      .join('，'),
  );
  card.querySelector('.tag[data-status]')?.remove();
  if (r.darkFrame) {
    const badge = node('span', '暗场 · 不交付', 'tag');
    badge.dataset.status = 'dark';
    card.append(badge);
  } else if (r.manual || r.selected) {
    const t = node('span', r.manual ? verdict[r.manual] : '精选', 'tag');
    t.dataset.status = r.manual || 'pick';
    card.append(t);
  }
}
let earlyJpeg = storage('pixcull.studio.earlyJpeg') === 'on';
function toggleEarlyJpeg() {
  earlyJpeg = !earlyJpeg;
  storage('pixcull.studio.earlyJpeg', earlyJpeg ? 'on' : 'off');
  saveFeedback(earlyJpeg ? '下次载入图库时优先预取大 JPEG 缩略图' : '已恢复默认加载顺序', 'ok');
}
function paint() {
  if (!job) return;
  text(
    'position',
    (visible.length ? visible.indexOf(active) + 1 : 0) +
      ' / ' +
      visible.length +
      '　已选 ' +
      chosen.size,
  );
  if (detail || !pitch) return;
  const first = Math.max(0, Math.floor(viewport.scrollTop / pitch) - 2) * columns;
  const end = Math.min(
    visible.length,
    (Math.ceil((viewport.scrollTop + viewport.clientHeight) / pitch) + 2) * columns,
  );
  const old = new Map([...space.children].map((e) => [+e.dataset.index, e]));
  const frag = document.createDocumentFragment();
  // Reorder only requests already needed for this paint. Keep DOM and keyboard order intact.
  const ahead = new Map();
  if (earlyJpeg && !old.size && end - first > 6) {
    const top = visible
      .slice(first + 1, Math.min(first + 12, end))
      .filter((i) => job.rows[i].largeJpegBytes)
      .sort((a, b) => job.rows[b].largeJpegBytes - job.rows[a].largeJpegBytes)[0];
    if (top !== undefined) {
      ahead.set(visible[first], img(visible[first]));
      ahead.set(top, img(top));
    }
  }
  for (let j = first; j < end; j++) {
    const i = visible[j],
      r = job.rows[i];
    let card = old.get(i);
    if (!card) {
      card = node('div', null, 'frame');
      card.id = 'frame' + i;
      card.dataset.index = i;
      card.setAttribute('role', 'option');
      card.setAttribute('aria-posinset', j + 1);
      card.setAttribute('aria-setsize', visible.length);
      card.title = r.name;
      card.style.cssText =
        'width:calc(' +
        100 / columns +
        '% - 2px);height:' +
        (pitch - 2) +
        'px;top:' +
        Math.floor(j / columns) * pitch +
        'px;left:' +
        ((j % columns) * 100) / columns +
        '%';
      card.append(
        ahead.get(i) || img(i),
        node('span', String(i + 1).padStart(3, '0'), 'indexLabel'),
        node('small', r.name),
        node('span', r.label || '', 'mark'),
      );
      refreshVerdict(card, r);
      if (r.issues?.length || r.metrics?.error)
        card.append(node('span', r.metrics?.error ? '不可读' : '! ' + r.issues.length, 'tag warn'));
      if (r.sets?.length) card.append(node('span', facets[r.memberships[0]], 'groupBadge'));
      card.onclick = (e) => select(i, e);
      card.ondblclick = () => switchView(true);
      frag.append(card);
    }
    old.delete(i);
    card.classList.toggle('current', i === active);
    card.setAttribute('aria-selected', String(chosen.has(i)));
  }
  for (const e of old.values()) e.remove();
  space.append(frag);
  if ($('frame' + active)) viewport.setAttribute('aria-activedescendant', 'frame' + active);
  else viewport.removeAttribute('aria-activedescendant');
}
viewport.onscroll = () => {
  if (!scrollRAF)
    scrollRAF = requestAnimationFrame(() => {
      scrollRAF = 0;
      paint();
    });
};
// The first observer notification also fires after showing the grid.
// Rebuilding unchanged rows aborts the first batch of image decodes.
new ResizeObserver(() => {
  if (!job || detail) return;
  if (viewport.clientWidth !== layoutWidth) layout();
  else paint();
}).observe(viewport);
function reveal() {
  const top = Math.floor(visible.indexOf(active) / columns) * pitch;
  if (top < viewport.scrollTop) viewport.scrollTop = top;
  else if (top + pitch > viewport.scrollTop + viewport.clientHeight)
    viewport.scrollTop = top + pitch - viewport.clientHeight;
}
$('density').oninput = () => {
  layout();
  reveal();
  remember();
};
function selectVisible() {
  if (!visible.length) return;
  chosen = new Set(visible);
  anchor = active;
  if (detail) {
    for (const b of $('strip').children) b.classList.add('syncSelected');
  }
  paint();
  saveFeedback('已选中当前范围 ' + chosen.size + ' 张', 'ok');
}

function select(i, e = {}) {
  const t = performance.now();
  if (e.shiftKey && visible.includes(anchor)) {
    const a = visible.indexOf(anchor),
      b = visible.indexOf(i);
    chosen = new Set(visible.slice(Math.min(a, b), Math.max(a, b) + 1));
  } else if (e.metaKey || e.ctrlKey) {
    if (chosen.has(i)) chosen.delete(i);
    else chosen.add(i);
    anchor = i;
  } else {
    chosen = new Set([i]);
    anchor = i;
  }
  active = i;
  if (detail) drawDetail();
  else {
    reveal();
    viewport.focus({ preventScroll: true });
  }
  paint();
  inspect();
  perf('selection', t);
  remember();
}

async function showInfo() {
  if (!visible.length) return;
  const i = active,
    id = job.id;
  const data = await api('info', { index: i });
  if (job?.id !== id || i !== active) return;
  text(
    'meta',
    [job.rows[i].name, data.camera, data.time, data.size?.join(' × '), '明度分布 · 预览']
      .filter(Boolean)
      .join('\n'),
  );
  const canvas = $('exif').querySelector('canvas'),
    ctx = canvas.getContext('2d');
  ctx.clearRect(0, 0, canvas.width, canvas.height);
  ctx.fillStyle = getComputedStyle($('meta')).color;
  const peak = Math.max(1, ...data.histogram);
  data.histogram.forEach((n, j) =>
    ctx.fillRect((j * canvas.width) / 256, 64, 1, -64 * Math.sqrt(n / peak)),
  );
  $('exif').hidden = false;
}
function info() {
  if ($('exif').hidden) safe(showInfo);
  else $('exif').hidden = true;
}
$('metadata').onclick = info;
function pairSelection() {
  if (visible.length < 2) throw Error('至少需要两张可见照片');
  let indices = [...chosen];
  if (indices.length < 2) {
    const pos = visible.indexOf(active);
    indices = [active, visible[pos + 1] ?? visible[pos - 1]];
  }
  if (indices.length > 4) throw Error('请用 Shift 或 ⌘ 选择 2–4 张照片');
  if (indices.some((i) => !visible.includes(i))) throw Error('请选择可见的比片对象');
  return indices;
}
function pair() {
  syncPair(pairSelection());
}
$('pickPair').onclick = $('pair').onclick = () => safe(pair);
function inspect() {
  if (!visible.length) $('exif').hidden = true;
  else if (!$('exif').hidden) safe(showInfo);
  const r = visible.length ? job.rows[active] : null;
  text('name', r?.name || '没有照片');
  text('frameName', r?.name || '');
  text(
    'evidence',
    r?.metrics?.error ||
      (!r?.checks
        ? '尚未检测'
        : Object.keys(names)
            .map(
              (k) =>
                names[k] +
                ' · ' +
                states[r.checks[k]] +
                (['over', 'under'].includes(k) && r.metrics[k] != null
                  ? '  ' + r.metrics[k].toFixed(1) + '%'
                  : ''),
            )
            .join('\n')),
  );
  if (r?.metrics?.face_error && r.checks && [r.checks.eyes, r.checks.blur].includes('unknown'))
    $('evidence').append(node('small', '人脸检测未完成。请手动复核闭眼和人脸清晰度。'));
  if (r?.checks) $('evidence').append(node('small', '曝光仅指预览图高光和暗部截断，请另查主体亮度。'));
  const levels = job.summary?.thresholds;
  $('evidence').title = levels
    ? Object.entries(levels)
        .map(
          ([k, v]) =>
            names[k] +
            (v == null
              ? ' 已关闭'
              : (k === 'blur' ? ' 低于 ' : ' 达到 ') + v + (['over', 'under'].includes(k) ? '%' : '')),
        )
        .join('\n')
    : '';
  const faces = $('faces');
  faces.replaceChildren();
  if (r?.persons?.length) {
    faces.append(node('small', '点选主角，再次点击取消'));
    r.persons.forEach((person, i) => {
      const b = button(
        '人物 ' + (i + 1) + ' · ' + states[person.eyes] + ' / ' + states[person.blur],
        () => mutate('subject', { indices: [active], value: r.subject === i ? null : i }),
      );
      if (person.box && person.meaningful) {
        const crop = node('canvas');
        crop.width = crop.height = 112;
        const source = img(active),
          [x, y, right, bottom] = person.box;
        source.onload = () => {
          const w = source.naturalWidth,
            h = source.naturalHeight,
            side = Math.max(w * (right - x), h * (bottom - y)) * 1.4;
          crop
            .getContext('2d')
            .drawImage(
              source,
              (w * (right + x)) / 2 - side / 2,
              (h * (bottom + y)) / 2 - side / 2,
              side,
              side,
              0,
              0,
              112,
              112,
            );
        };
        b.prepend(crop);
      }
      b.title =
        '闭眼信号 ' +
        (person.blink?.toFixed(2) ?? '未测') +
        ' · 清晰度 ' +
        (person.sharpness?.toFixed(1) ?? '未测') +
        (person.laugh ? ' · 大笑' : '') +
        (person.frontal ? ' · 正脸' : '');
      press(b, r.subject === i);
      b.onfocus = b.onmouseenter = () => outline(person);
      b.onblur = b.onmouseleave = () => $('boxes').replaceChildren();
      faces.append(b);
    });
  }
  for (const b of all('[data-v]')) {
    press(b, r?.manual === b.dataset.v);
    b.disabled = !r || !!job.task;
  }
  $('unlock').disabled = !r || !!job.task;
}
function outline(p) {
  if (!detail || !p.box || $('stage').classList.contains('zoom')) return;
  const box = $('big').getBoundingClientRect(),
    parent = $('stage').getBoundingClientRect(),
    [x, y, x2, y2] = p.box;
  const marker = node('div');
  marker.style.cssText =
    'position:absolute;pointer-events:none;border:2px solid var(--accent);left:' +
    (box.x - parent.x + box.width * x) +
    'px;top:' +
    (box.y - parent.y + box.height * y) +
    'px;width:' +
    box.width * (x2 - x) +
    'px;height:' +
    box.height * (y2 - y) +
    'px';
  $('boxes').replaceChildren(marker);
}
function drawDetail() {
  loadRecipe();
  const pos = visible.indexOf(active);
  endPan();
  previewAnimation?.cancel();
  $('stage').classList.remove('zoom');
  $('boxes').replaceChildren();
  $('strip').replaceChildren();
  if (pos < 0) {
    $('big').removeAttribute('src');
    $('big').alt = '';
    return;
  }
  const current = img(active, true);
  current.id = 'big';
  current.alt = job.rows[active].name;
  current.draggable = false;
  current.onclick = (event) => {
    if (!$('maskTool').value && !suppressTap) zoom(event);
  };
  $('big').replaceWith(current);
  const width = Math.min(13, Math.max(3, Math.floor($('canvas').clientWidth / 80)));
  const first = Math.max(0, Math.min(pos - Math.floor(width / 2), visible.length - width));
  for (const i of visible.slice(first, first + width)) {
    const b = node('button');
    b.type = 'button';
    b.onclick = (event) => safe(() => select(i, event));
    b.classList.toggle('syncSelected', chosen.has(i));
    b.append(img(i));
    b.title = job.rows[i].name;
    b.setAttribute('aria-label', b.title);
    press(b, i === active);
    $('strip').append(b);
  }
}
function switchView(value, save = true) {
  detail = !!value;
  $('develop').hidden = !detail;
  $('inspector').scrollTop = 0;
  $('detail').hidden = !detail;
  viewport.hidden = detail;
  press($('detailView'), detail);
  press($('gridView'), !detail);
  if (detail) drawDetail();
  else {
    layout();
    if (save) reveal();
  }
  inspect();
  paint();
  if (save) remember();
}
const stage = $('stage');
let previewAnimation,
  panGesture,
  suppressTap = false;
function animateView(el, start) {
  if (!el.animate || matchMedia('(prefers-reduced-motion: reduce)').matches) return;
  return el.animate([start, { transform: 'none', opacity: 1 }], {
    duration: 155,
    easing: 'cubic-bezier(.2,0,0,1)',
  });
}
// Preserve a point in image coordinates when the viewport or the scale changes.
function reframe(change, pointer) {
  const photo = $('big');
  previewAnimation?.cancel();
  if (!detail || !photo.naturalWidth) {
    change();
    return;
  }
  const from = photo.getBoundingClientRect(),
    pane = stage.getBoundingClientRect();
  if (!from.width || !from.height) {
    change();
    return;
  }
  const x = ((pointer?.clientX ?? pane.left + pane.width / 2) - from.left) / from.width;
  const y = ((pointer?.clientY ?? pane.top + pane.height / 2) - from.top) / from.height;
  change();
  if (stage.classList.contains('zoom')) {
    const resized = photo.getBoundingClientRect(),
      next = stage.getBoundingClientRect();
    stage.scrollLeft +=
      resized.left + x * resized.width - (pointer?.clientX ?? next.left + next.width / 2);
    stage.scrollTop +=
      resized.top + y * resized.height - (pointer?.clientY ?? next.top + next.height / 2);
  } else stage.scrollTo(0, 0);
  const to = photo.getBoundingClientRect();
  if (
    !to.width ||
    !to.height ||
    (to.x === from.x && to.y === from.y && to.width === from.width && to.height === from.height)
  )
    return;
  previewAnimation = animateView(photo, {
    transform:
      'translate(' +
      (from.x - to.x) +
      'px,' +
      (from.y - to.y) +
      'px) scale(' +
      from.width / to.width +
      ',' +
      from.height / to.height +
      ')',
  });
}
function zoom(pointer) {
  if (!visible.length) return;
  if (!detail) switchView(true);
  $('boxes').replaceChildren();
  reframe(() => stage.classList.toggle('zoom'), pointer);
}
stage.addEventListener('pointerdown', (e) => {
  if (!e.isPrimary || e.button !== 0 || e.target !== $('big')) return;
  suppressTap = false;
  previewAnimation?.cancel();
  if ($('maskTool').value || !stage.classList.contains('zoom')) return;
  e.target.setPointerCapture(e.pointerId);
  panGesture = {
    id: e.pointerId,
    x: e.clientX,
    y: e.clientY,
    left: stage.scrollLeft,
    top: stage.scrollTop,
  };
});
stage.addEventListener('pointermove', (e) => {
  if (!panGesture || e.pointerId !== panGesture.id) return;
  const dx = panGesture.x - e.clientX,
    dy = panGesture.y - e.clientY;
  if (!suppressTap && Math.hypot(dx, dy) < 4) return;
  suppressTap = true;
  stage.classList.add('panning');
  stage.scrollTo(panGesture.left + dx, panGesture.top + dy);
});
function endPan(e) {
  if (!panGesture || (e && e.pointerId !== panGesture.id)) return;
  stage.classList.remove('panning');
  panGesture = null;
}
for (const type of ['pointerup', 'pointercancel', 'lostpointercapture'])
  stage.addEventListener(type, endPan);
$('gridView').onclick = () => {
  switchView(false);
  viewport.focus({ preventScroll: true });
};
$('detailView').onclick = () => switchView(true);
$('focus').onclick = () => switchView(!detail);
function togglePanel() {
  reframe(() => $('work').classList.toggle(matchMedia('(max-width:960px)').matches ? 'show' : 'solo'));
  const panel = $('inspector');
  if (panel.getClientRects().length) animateView(panel, { transform: 'translateX(10px)', opacity: 0.4 });
}
$('panelToggle').onclick = $('closePanel').onclick = $('info').onclick = togglePanel;
let actionHistory = [];
function viewSnapshot() {
  return { active, anchor, filter, chosen: new Set(chosen), top: viewport.scrollTop, detail };
}
async function commitMutation(action, extra, snapshot) {
  const currentId = job.id;
  const result = await api(action, action === 'undo' ? {...extra, owner: stepOwner} : extra);
  if (job?.id !== currentId) throw Error('项目已切换，请核对原项目');
  if (action === 'manual' && result.decisions) {
    if (result.id !== job.id || result.revision !== job.revision + 1)
      throw Error('项目版本已更改，请重新打开');
    for (const [i, value] of Object.entries(result.decisions)) {
      job.rows[i].manual = value;
      job.rows[i].selected = value === 'keep';
    }
    job.revision = result.revision;
    job.canUndo = result.canUndo;
    if (result.taste) job.taste = result.taste;
  } else job = result;
  if (action === 'syncApply') editDrafts.delete(draftKey(extra.anchor));
  if (action === 'edit') for (const i of extra.indices) editDrafts.delete(draftKey(i));
  const previous = action === 'undo' ? actionHistory.pop() : null;
  if (previous) ({ active, anchor, filter, chosen, detail } = previous);
  if (action === 'rescan') {
    actionHistory = [];
    if (job.prompt) {
      text('batch', '有至少 150 张新照片，是否按上次规则挑图？');
      $('ask').showModal();
    }
  } else if (!['undo', 'setTaste', 'forgetTaste', 'tasteChange', 'mediaGuard'].includes(action)) {
    actionHistory.push(snapshot);
    if (actionHistory.length > 32) actionHistory.shift();
  }
  update(action === 'manual');
  if (!previous && !detail) {
    reveal();
    paint();
  }
  if (previous) {
    viewport.scrollTop = previous.top;
    paint();
  }
  if (action === 'rescan') showError('目录已核对 · 共 ' + job.total + ' 张');
}
async function mutate(action, extra = {}) {
  if (saving || running || job.task) throw Error('请先完成当前操作');
  saving = true;
  try {
    await commitMutation(action, extra, viewSnapshot());
  } finally {
    saving = false;
  }
}
// Keep navigation immediate. Freeze the target on keydown, but read the latest
// committed revision only when its turn to write arrives.
const decisions = [];
let feedbackTimer;
function saveFeedback(message, state, problem = null) {
  clearTimeout(feedbackTimer);
  $('saveIssue').hidden = !problem;
  if (problem) {
    text('saveIssueSource', problem.source);
    text('saveIssueCount', problem.labels.length + ' 项未确认 · 不会自动重试');
    $('saveIssueList').replaceChildren(...problem.labels.map(label => node('li', label)));
  } else if ($('saveIssueList').childElementCount) {
    text('saveIssueSource', '');
    text('saveIssueCount', '');
    $('saveIssueList').replaceChildren();
  }
  const el = $('saveFeedback');
  el.dataset.state = state;
  el.textContent = message;
  el.title = message;
  if (state === 'ok') feedbackTimer = setTimeout(() => saveFeedback('', ''), 1800);
}
$('saveIssue').onclick = () => {
  clearTimeout(noticeTimer);
  $('notice').hidden = true;
  $('saveIssueDialog').showModal();
};
function guardExit(event) {
  event.preventDefault();
  event.returnValue = true;
}
async function drainDecisions() {
  saving = true;
  $('work').setAttribute('aria-busy', 'true');
  window.addEventListener('beforeunload', guardExit);
  try {
    while (decisions.length) {
      const { id, action, extra, view, label } = decisions[0];
      if (job?.id !== id) throw Error('项目已切换，请核对原项目');
      await commitMutation(action, extra, view);
      decisions.shift();
      if (decisions.length) saveFeedback('正在保存 · ' + decisions.length, 'pending');
      else saveFeedback(label + ' · 已保存', 'ok');
    }
  } catch (err) {
    const message = decisions.length + ' 项未确认 · ' + decisions[0].label;
    if (err.code === 'analysis_source') {
      saveFeedback(decisions.length + ' 项未确认 · ' + err.message, 'error', {
        source: Number.isInteger(err.index) && job.rows[err.index]
          ? '第 ' + (err.index + 1) + ' 张 · ' + job.rows[err.index].name : err.message,
        labels: decisions.map(d => d.label),
      });
      throw Error('未保存本次判片。' + err.message);
    }
    saveFeedback(message, 'error');
    throw Error(message + '。请核对后重试。' + err.message);
  } finally {
    decisions.length = 0;
    saving = false;
    $('work').removeAttribute('aria-busy');
    window.removeEventListener('beforeunload', guardExit);
  }
}
function enqueueDecision(action, extra, label) {
  if (running || job.task || (saving && !decisions.length)) return showError('请先完成当前操作');
  decisions.push({ id: job.id, action, extra, label, view: viewSnapshot() });
  saveFeedback('正在保存 · ' + decisions.length, 'pending');
  if (decisions.length === 1) return safe(drainDecisions);
}
function decide(value) {
  if (!chosen.size) return;
  const indices = [...chosen];
  const scope = indices.length === 1 ? '第 ' + (indices[0] + 1) + ' 张' : indices.length + ' 张';
  return enqueueDecision(
    'manual',
    { indices, value, incremental: true, origin: 'human', shown: visibleRecommendations(indices) },
    scope + ' · ' + (verdict[value] || '取消标记'),
  );
}
function undoDecision() {
  if (decisions.length) return enqueueDecision('undo', {}, '撤销');
  if (job.canUndo) return safe(() => mutate('undo'));
}
all('[data-v]').forEach((b) => (b.onclick = () => decide(b.dataset.v)));
$('unlock').onclick = () => decide(null);
$('undo').onclick = undoDecision;
$('rescan').onclick = () => safe(() => mutate('rescan'));
$('download').onclick = () => download(job, 'pixcull-studio');
for (const [k, label] of Object.entries(scenes)) $('scene').add(new Option(label, k));
function addRule(k, label) {
  const group = node('div', null, 'row split'),
    control = node('label'),
    toggle = node('input'),
    level = node('select');
  toggle.type = 'checkbox';
  toggle.setAttribute('role', 'switch');
  toggle.id = k + 'On';
  level.id = k;
  level.setAttribute('aria-label', label + '灵敏度');
  toggle.onchange = () => (level.disabled = !toggle.checked);
  ['弱', '标准', '强'].forEach((name, i) => level.add(new Option(name, String(i + 1))));
  control.append(toggle, document.createTextNode(label + '检测'));
  group.append(control, level);
  $('rules').append(group);
  if (k === 'eyes')
    $('rules').insertAdjacentHTML(
      'beforeend',
      '<label><input type="checkbox" id="laugh"> 跳过大笑的人脸</label><label class="split">合照超过此人数跳过闭眼 <input id="group" type="number" min="0" max="999" placeholder="0 关闭"></label>',
    );
  if (k === 'blur')
    $('rules').insertAdjacentHTML(
      'beforeend',
      '<label><input type="checkbox" id="sharp"> 至少一张脸清晰时豁免，指定主角后以主角为准</label>',
    );
}
for (const [k, label] of Object.entries(names)) addRule(k, label);
function readPrefs() {
  const cfg = defaultsCopy();
  for (const k of Object.keys(cfg)) {
    if (names[k]) cfg[k] = $(k + 'On').checked ? +$(k).value : 0;
    else if (typeof cfg[k] === 'boolean') cfg[k] = $(k).checked;
    else
      cfg[k] =
        k === 'count'
          ? $(k).value === ''
            ? null
            : +$(k).value
          : k === 'group'
            ? +$(k).value
            : $(k).value;
  }
  return cfg;
}
function describe() {
  const cfg = readPrefs(),
    locks = job.rows.filter((r) => r.manual === 'keep').length;
  $('pickFields').disabled = !cfg.select;
  const profile = {
    general: '通用 · 按细节和检测风险排序',
    portrait: '人像 · 增加主角清晰度权重',
    id: '证件照 · 单人正脸、居中和睁眼',
    family: '家庭 · 多人清晰、睁眼覆盖率',
    child: '儿童 · 主角清晰和大笑瞬间',
    school: '学校 · 多人正脸和睁眼比例',
    maternity: '孕妇 · 留出环境和半身构图空间',
    private: '私房 · 单人近景和眼神',
    event: '活动 · 兼顾多人睁眼',
    wedding: '婚礼 · 兼顾大笑瞬间',
  };
  text('sceneHelp', profile[cfg.scene] || '本题材尚无专属校准，沿用通用规则');
  text(
    'estimate',
    (cfg.select ? '上限 ' + (cfg.count ?? Math.max(locks, Math.ceil(job.total * 0.3))) : '仅检测') +
      ' · 已锁 ' +
      locks,
  );
  $('count').setCustomValidity(
    cfg.select && cfg.count != null && cfg.count < locks ? '数量不能少于人工保留的照片' : '',
  );
}
function fill(cfg) {
  const missingFaces = job?.faceAssets === false;
  $('faceAssetNote').hidden = !missingFaces;
  for (const key of ['front', 'eyesOn', 'blurOn', 'laugh', 'sharp', 'group']) {
    $(key).disabled = missingFaces;
    if (missingFaces) $(key).setAttribute('aria-describedby', 'faceAssetNote');
    else $(key).removeAttribute('aria-describedby');
  }
  for (const [k, value] of Object.entries(cfg)) {
    if (names[k]) {
      $(k + 'On').checked = !!value;
      $(k).value = value || 2;
      $(k).disabled = !value || $(k + 'On').disabled;
    } else if (typeof value === 'boolean') $(k).checked = value;
    else $(k).value = value ?? '';
  }
  $('count').max = job.total;
  describe();
}
function settings() {
  if (!$('sourceCheck').hidden && $('sourceCheck').dataset.state === 'checking') {
    text('sourceFeedback', '仍在核对原片，完成后可继续检测。');
    return;
  }
  if (job.task) {
    safe(run);
    return;
  }
  fill(job.draft || job.settings);
  $('settings').showModal();
  $('settingsBody').scrollTop = 0;
}
$('prefs').oninput = describe;
$('reset').onclick = () => fill(defaultsCopy());
$('prefs').onsubmit = (e) => {
  e.preventDefault();
  safe(async () => {
    if (saving || running) return;
    if (job.applied) {
      const proposal = readPrefs();
      const diff = await api('preview', { settings: proposal });
      const ui = $('runChanges');
      ui.replaceChildren();
      for (const [key, label] of Object.entries({
        added: '新增精选',
        removed: '移出精选',
        changed: '判定或标记变化',
      })) {
        ui.append(
          node('p', label + ' · ' + diff[key].length),
          node('small', diff[key].slice(0, 15).join('　') + (diff[key].length > 15 ? ' …' : '')),
        );
      }
      $('acceptRun').onclick = () => {
        $('confirmRun').close();
        safe(() => launch(proposal));
      };
      $('confirmRun').showModal();
      return;
    }
    await launch(readPrefs());
  });
};
async function launch(proposal) {
  if (saving || running) return;
  saving = true;
  try {
    const result = await api('start', { settings: proposal });
    pendingView = { active, anchor, filter, chosen: new Set(chosen), top: viewport.scrollTop, detail };
    Object.assign(job, result);
    $('settings').close();
  } finally {
    saving = false;
  }
  await run();
}
const resourceReason = { load: '系统繁忙', memory: '内存紧张', quiet: '低占用' };
let endRest;
function restBetweenBatches(ms) {
  return new Promise((resolve) => {
    const timer = setTimeout(finish, ms);
    function finish() {
      clearTimeout(timer);
      endRest = null;
      resolve();
    }
    endRest = finish;
  });
}
let sourceAttempt = null;
function showSourceCheck() {
  const panel = $('sourceCheck');
  panel.hidden = !job?.draft || !!job.task || job.pauseReason !== 'source';
  const previous = sourceAttempt;
  if (panel.hidden || previous?.id !== job.id || previous?.revision !== job.revision) {
    previous?.controller.abort();
    sourceAttempt = null;
  } else if (previous) return;
  if (panel.hidden) {
    panel.removeAttribute('data-state');
    panel.removeAttribute('aria-busy');
    text('sourceFeedback', '');
    text('sourceName', '');
    return;
  }
  panel.dataset.state = 'paused';
  panel.removeAttribute('aria-busy');
  text('sourceTitle', '第 ' + (job.pauseIndex + 1) + ' 张 · 待核对');
  text('sourceName', job.rows[job.pauseIndex]?.name || '');
  text('sourceFeedback', '接回原盘并恢复原目录。核对只检查这张照片，不会启动检测。');
  $('retrySource').disabled = false;
  text('retrySource', '重新核对原片');
}
$('retrySource').onclick = async () => {
  if (running || saving || !job?.draft || job.pauseReason !== 'source' || $('retrySource').disabled) return;
  const panel = $('sourceCheck');
  const attempt = sourceAttempt = { id: job.id, revision: job.revision, controller: new AbortController() };
  const current = () => sourceAttempt === attempt && !panel.hidden &&
    job?.id === attempt.id && job.revision === attempt.revision;
  $('retrySource').disabled = true;
  panel.dataset.state = 'checking';
  panel.setAttribute('aria-busy', 'true');
  text('sourceTitle', '正在核对第 ' + (job.pauseIndex + 1) + ' 张');
  text('sourceFeedback', '检查目录和文件信息，不会改动原片。');
  const timer = setTimeout(() => attempt.controller.abort(), 8000);
  try {
    const check = await api('analysisCheck', {}, attempt.controller.signal);
    if (!current()) return;
    if (check.index !== job.pauseIndex) throw Error('项目已变更，请重新打开。');
    panel.dataset.state = check.available ? 'ready' : 'unavailable';
    text('sourceTitle', check.available ? '原片信息已核对' : '原片离线或信息已变');
    text('sourceFeedback', check.available
      ? '点击「继续检测」确认设置。应用前会再次核对原片。'
      : '请检查连接和原目录。如果照片已被替换，请另建项目，保留这次判片。');
    if (check.available && (document.activeElement === document.body ||
        document.activeElement === $('retrySource'))) $('mainPick').focus({ preventScroll: true });
  } catch (err) {
    if (!current()) return;
    panel.dataset.state = 'unavailable';
    text('sourceTitle', '核对未完成');
    text('sourceFeedback', attempt.controller.signal.aborted
      ? '等待原片超时，进度已保留。请检查连接后重试。' : err.message);
  } finally {
    clearTimeout(timer);
    if (current()) {
      panel.removeAttribute('aria-busy');
      $('retrySource').disabled = false;
      if (document.activeElement === document.body && panel.dataset.state !== 'ready')
        $('retrySource').focus({ preventScroll: true });
    }
  }
};
function pickControls(mode) {
  const paused = mode === 'stopping', busy = mode === 'running' || paused;
  const resume = mode === 'resume';
  const verb = paused ? '正在暂停…' : busy ? '暂停检测' : resume ? '继续检测' : '挑图设置';
  text('mainPick', mode === 'idle' ? (job.applied ? '重新设置' : '开始挑图') : verb);
  for (const id of ['configure', 'pickRail']) {
    const icon = studioSymbol(busy ? 'pause' : resume ? 'play' : 'sliders');
    icon.classList.add('studioIcon');
    const short = paused ? '稍候' : busy ? '暂停' : resume ? '继续' : '挑图';
    $(id).replaceChildren(icon, id === 'pickRail' ? short : verb);
    $(id).setAttribute('aria-label', verb);
  }
  for (const control of all('.pick')) control.setAttribute('aria-disabled', String(paused));
}
let stopRequested = false,
  preparingAnalysis = false,
  backgroundPause = false,
  stepPending = false,
  pendingView;
function pauseAnalysis(background = false) {
  if (!running || !job?.task || stopRequested) return;
  stopRequested = true;
  backgroundPause = background;
  endRest?.();
  const task = job.task;
  if (stepPending) {
    // Best effort. If the signal is lost, the regular pause below still
    // saves a draft at the next boundary without launching another step.
    api('pauseRequest', { task, background }).catch(() => {
      if (running && job?.task === task && stopRequested)
        text('status', '暂停请求未送达，将在本批结束后重试。');
    });
  }
  text('status', stepPending ? '正在暂停，已开始的照片会先测完。' : '正在保存进度…');
  text('phase', '正在暂停');
  pickControls('stopping');
  refreshAssistantProgress();
}
$('pauseFromAssistant').onclick = () => pauseAnalysis();
function checkQuietBackground() {
  if (document.hidden && job?.resourceMode === 'quiet') pauseAnalysis(true);
}
document.addEventListener('visibilitychange', checkQuietBackground);
async function run() {
  if (running) return;
  stopRequested = false;
  backgroundPause = false;
  running = true;
  preparingAnalysis = false;
  let analysisEnded = '检测已结束';
  refreshAssistantProgress();
  text('phase', '检测中');
  pickControls('running');
  showSourceCheck();
  $('pauseResources').hidden = true;
  $('progress').hidden = false;
  text('status', job.done ? '正在继续检测 · 已测 ' + job.done + ' / ' + job.total + ' 张'
    : '正在准备本机检测 · 共 ' + job.total + ' 张');
  const start = performance.now();
  try {
    while (job.task) {
      checkQuietBackground();
      stepPending = !stopRequested;
      const waitHint = stepPending ? setTimeout(() => {
        if (!stopRequested && !document.hidden)
          text('status', '已测 ' + (job.done || 0) + ' / ' + job.total +
            ' 张。正在等待本机处理，可随时请求暂停。');
      }, 2400) : null;
      let res;
      try {
        res = await api(stopRequested ? 'pause' : 'step', {
          task: job.task, adaptive: true, prepare: true, background: backgroundPause,
        });
      } finally {
        clearTimeout(waitHint);
        stepPending = false;
      }
      if (res.rows) {
        if (res.draft) analysisEnded = '检测已暂停';
        if (!res.draft && pendingView) actionHistory.push(pendingView);
        pendingView = null;
        job = res;
        update();
        if (res.pauseReason === 'background') {
          analysisEnded = '页面转入后台，低占用模式已暂停检测';
        } else if (res.pauseReason === 'source') {
          analysisEnded = '原片读取中断，请在图库核对原片';
        } else if (res.pauseReason === 'queue') {
          analysisEnded = '等待解码超时，检测已暂停';
        } else if (res.pauseReason === 'disk') {
          analysisEnded = '项目盘可用空间不足 512 MiB，检测已暂停。腾出空间后可继续。';
          text('status', '已测 ' + res.done + ' / ' + res.total + ' 张。' + analysisEnded);
        } else if (res.pauseReason === 'pressure') {
          analysisEnded = '系统负载持续过高或内存紧张，已保留进度。负载恢复后可继续检测。';
          text('status', '已测 ' + res.done + ' / ' + res.total + ' 张。' + analysisEnded);
        }
        break;
      }
      job.done = res.done;
      preparingAnalysis = res.preparing === true;
      job.resourceMode = res.reason === 'quiet' ? 'quiet' : 'auto';
      checkQuietBackground();
      refreshAssistantProgress();
      $('progress').value = res.done;
      if (!stopRequested) {
        const mode = resourceReason[res.reason];
        text('phase', res.preparing ? '准备中' : '检测中');
        text('status', res.preparing
          ? '正在加载本机检测组件，首次启动可能较慢。可暂停并保留设置。'
          : '已测 ' + res.done + ' / ' + job.total + ' 张' + (mode ? ' · ' + mode + '，间歇检测' : ''));
        if (res.restMs) await restBetweenBatches(res.restMs);
      }
    }
    perf('analysis', start);
  } catch (err) {
    analysisEnded='检测中断';
    pendingView = null;
    job = await api('open');
    update();
    throw err;
  } finally {
    running = false;
    preparingAnalysis = false;
    stepPending = false;
    refreshAssistantProgress(analysisEnded);
  }
}
all('.pick').forEach(
  (b) =>
    (b.onclick = () => {
      if (running) return pauseAnalysis();
      if (!job?.task) settings();
      else safe(run);
    }),
);
// Touch activation and WebKit clicks do not always focus the opener.
for (const [sheet, opener] of Object.entries({
  sceneSheet: 'sceneOpen',
  journeyDesk: 'journeyOpen',
  nightSheet: 'nightOpen',
  peopleSheet: 'peopleOpen',
  briefSheet: 'openBrief',
  fieldSheet: 'fieldOpen',
  exchangeSheet: 'exchangeOpen',
})) {
  $(sheet).addEventListener('close', () => {
    const target = $(opener);
    if (!dialog() && target.getClientRects().length && !target.closest('[inert]'))
      target.focus({ preventScroll: true });
  });
}
for (const b of all('[data-close]')) b.onclick = () => b.closest('dialog').close();
function theme() {
  const v = document.documentElement.dataset.theme === 'light' ? 'dark' : 'light';
  document.documentElement.dataset.theme = v;
  storage('pixcull_theme', v);
}
$('theme').onclick = theme;
let thumbSession = 0;
$('pauseResources').onclick = () => openThumbDesk(true);
function openThumbDesk(fromPause = false) {
  const desk = $('thumbDesk'), id = job.id, session = ++thumbSession;
  const live = () => desk.open && session === thumbSession && job?.id === id;
  const controls = all('#thumbDesk button:not([data-close]), #thumbDesk select');
  const toggle = (busy) => controls.forEach((el) => { el.disabled = busy; });
  async function updateThumb(action, hint = '') {
    if (!live()) return;
    if (action === 'thumbClear' && !confirm('清空本项目的缩略图和大图预览缓存？原片与未应用的调整会保留。')) return;
    if (action !== 'thumbStatus') thumbnailStops.set(id, Symbol());
    toggle(true);
    text('thumbResult', '正在读取本机用量…');
    try {
      const state = await api(action, {
        id,
        checkPause: true,
        confirm: action === 'thumbClear',
        mib: Number($('thumbLimit').value),
        parallel: Number($('thumbParallel').value),
        mode: $('resourceMode').value,
        order: $('thumbOrder').value,
      });
      if (!live()) return;
      const policy = state.resources;
      job.resourceMode = policy.mode;
      checkQuietBackground();
      const advice = $('resourceAdvice');
      advice.hidden = !state.analysisPause && !job.pauseReason;
      advice.textContent = state.analysisPause === 'disk'
        ? '项目盘可用空间低于 512 MiB。请先腾出空间，再刷新用量。'
        : state.analysisPause === 'pressure'
          ? '当前仍有资源压力，检测会在读取下一张前暂停。低占用模式也保留这项保护。'
          : job.pauseReason === 'background' ? '进度已保存。返回图库后点击「继续检测」，或切换为自动模式以允许后台检测。'
          : job.pauseReason === 'queue' ? '上次等待解码超时。请等其他预览或输出结束，再返回图库继续检测。'
          : job.pauseReason ? '当前未触发暂停条件。关闭后可继续上次检测，启动时会再次核对。' : '';
      if (state.parallel === 1) constrainedGallery.add(id);
      else constrainedGallery.delete(id);
      const lanes = Math.min(policy.limit, state.parallel);
      text('resourceLive', (resourceReason[policy.reason] || '自动') +
        ' · 预览读取最多 ' + lanes + ' 路 · 每批 ' + policy.batch + ' 张');
      const usage = (n, b) => n + ' 张 · ' + b.toLocaleString('zh-CN') + ' 字节';
      text('thumbUsage', usage(state.count, state.bytes) + ' · ' +
        (state.mib ? '上限 ' + state.mib + ' MiB' : '已关闭缓存'));
      text('cachedTiles', usage(state.count - state.largeCount, state.bytes - state.largeBytes));
      text('cachedViews', usage(state.largeCount, state.largeBytes));
      const missing = failedPreviews(id).length;
      $('thumbRetry').hidden = !missing;
      text('thumbRetry', '重试未加载的预览 · ' + missing + ' 张');
      $('thumbGauge').max = Math.max(1, state.mib * 1024 * 1024);
      $('thumbGauge').value = state.bytes;
      if (action === 'thumbPolicy' || !desk.dataset.loaded) {
        $('resourceMode').value = policy.mode;
        $('thumbLimit').value = String(state.mib);
        $('thumbOrder').value = state.order;
        $('thumbParallel').value = String(state.parallel);
        desk.dataset.loaded = '1';
      }
      text('thumbResult', hint + '处理中 ' + state.active + ' 项 · 排队 ' + state.waiting + ' 项' +
        (state.parallel === 1 ? ' · 低带宽模式下，连接恢复后请手动重试。' : ''));
    } catch {
      if (live()) text('thumbResult', '未能确认缓存状态，请刷新用量。');
    } finally {
      if (live()) {
        toggle(false);
        if (!desk.dataset.loaded) {
          toggle(true);
          $('thumbRefresh').disabled = false;
        }
      }
    }
  }
  delete desk.dataset.loaded;
  $('resourceAdvice').hidden = true;
  text('resourceAdvice', '');
  text('resourceLive', '');
  text('thumbUsage', '');
  text('cachedTiles', '—');
  text('cachedViews', '—');
  $('thumbRetry').hidden = true;
  $('thumbRetry').onclick = () => {
    if (!live()) return;
    for (const task of failedPreviews(id)) task.run();
    $('thumbRetry').hidden = true;
    $('thumbRefresh').focus();
    text('thumbResult', '已重新请求当前页面中未加载的预览，稍后可刷新用量。');
  };
  $('thumbGauge').value = 0;
  $('thumbApply').onclick = () => updateThumb('thumbPolicy', '已应用 · ');
  $('thumbCancel').onclick = () => updateThumb('thumbCancel', '已停止排队 · ');
  $('thumbClear').onclick = () => updateThumb('thumbClear', '已清空 · ');
  $('thumbRefresh').onclick = () => updateThumb('thumbStatus');
  desk.onclose = () => {
    if (session === thumbSession && !desk.open && !dialog()) {
      if (fromPause === true && $('pauseResources').getClientRects().length) return $('pauseResources').focus();
      const trigger = $('cmd').getClientRects().length ? $('cmd') : $('compactCommands');
      trigger.focus();
    }
  };
  desk.showModal();
  return updateThumb('thumbStatus');
}

function commands() {
  $('command').value = '';
  const items = [
    ['选片助手', '', assistant],
    ['个人模型', '', () => $('modelHub').click()],
    ['独立成品核对', '', () => $('verifyDelivery').click()],
    ['切换明暗主题', '', theme],
    ['返回主页', '', home],
  ];
  if (job)
    items.push(
      ['全选当前筛选范围', '⌘ / Ctrl A', selectVisible],
      [earlyJpeg ? '关闭大 JPEG 优先预取' : '开启大 JPEG 优先预取', '试验', toggleEarlyJpeg],
      ['拍摄清单与客户改选', '', () => $('openBrief').click()],
      ['题材检查与焦点序列', '', () => $('sceneOpen').click()],
      ['旅行合集 · 地点、时区与曝光组封面', '', () => $('journeyOpen').click()],
      ['色彩校样 · ICC、灰卡与肤色、软打样', '', () => openColorDesk()],
      ['摄影任务盲测 · 时间、漏交和疲劳', '', () => openPairedTrial()],
      ['渠道交付 · 合同授权、遮挡、签收和撤单', '', () => openDispatch()],
      ['归档与还原 · 抽检和介质迁移', '', () => openArchiveDesk(true)],
      ['相册跨页 · 装订、出血与安全边距', '', () => openAlbumDesk()],
      ['星野序列与暗场校准', '', () => $('nightOpen').click()],
      ['合影逐人核查', '', () => $('peopleOpen').click()],
      ['离线交接与客户反馈', '', () => $('exchangeOpen').click()],
      ['修图师快修分包 · 继续本机计划', '', () => {
        $('exchangeOpen').click();
        if (!$('exchangeSheet').open) return;
        $('exchangeRole').value = 'editor';
        $('exchangeRole').onchange();
        if ($('deviceMode').checked) {
          text('deviceHint','仅配对模式保持开启。普通快修分包不可用。');
          $('deviceMode').focus();
          return;
        }
        $('rushDesk').open = true;
        $('rushDesk').querySelector('summary').focus();
      }],
      ['现场核查 · 婚礼与赛事候选、机位对照', '', () => {
        $('fieldOpen').click();
        if (!$('fieldSheet').open) return;
        $('eventDesk').open = true;
        $('eventDesk').querySelector('summary').focus();
      }],
      ['性能与低占用 · 项目缩略图缓存与低带宽模式', '', openThumbDesk],
      ['项目快照与迁移核对', '', openCatalogDesk],
      ['选片偏好与试选', '', () => $('tasteHub').click()],
      [$('configure').textContent.trim(), '', () => $('configure').click()],
      ['组合筛选', '', () => $('multi').click()],
      ['项目标记', '', () => $('applyTag').click()],
      ['相似分组', '', () => $('sets').click()],
      ['图库 / 精修预览', 'Enter', () => switchView(!detail)],
      ['放大预览', 'Z', zoom],
      ['照片信息', 'H', info],
      ['并排查看', '\\', pair],
      ['保留', '1', () => decide('keep')],
      ['待定', '2', () => decide('maybe')],
      ['淘汰', '3', () => decide('cull')],
      ['撤销', '⌘ Z', undoDecision],
      ['上一张', 'K', () => move(-1)],
      ['下一张', 'J', () => move(1)],
    );
  let cursor = 0;
  function highlight(target) {
    const list = all('#cmdList button');
    $('cmdEmpty').hidden = !!list.length;
    if (!list.length) {
      $('command').removeAttribute('aria-activedescendant');
      return;
    }
    cursor = (target + list.length) % list.length;
    list.forEach((b, i) => b.setAttribute('aria-selected', String(i === cursor)));
    $('command').setAttribute('aria-activedescendant', list[cursor].id);
    list[cursor].scrollIntoView({ block: 'nearest' });
  }
  function refresh() {
    const list = $('cmdList');
    list.replaceChildren();
    for (const [label, key, fn] of items) {
      if (!(label + key).toLowerCase().includes($('command').value.trim().toLowerCase())) continue;
      const b = button(label, () => {
        $('commands').close();
        return fn();
      });
      if (key) b.append(node('kbd', key));
      b.id = 'commandOption' + list.childElementCount;
      b.setAttribute('role', 'option');
      b.tabIndex = -1;
      list.append(b);
    }
    highlight(0);
  }
  $('command').oninput = refresh;
  $('command').onkeydown = (e) => {
    if (e.isComposing) return;
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      e.preventDefault();
      highlight(cursor + (e.key === 'ArrowDown' ? 1 : -1));
    }
    if (e.key === 'Enter') {
      e.preventDefault();
      $('cmdList').children[cursor]?.click();
    }
  };
  refresh();
  $('commands').showModal();
  $('command').focus();
}
$('cmd').onclick = $('actions').onclick = $('compactCommands').onclick = commands;
function move(offset, e = {}) {
  const i = visible[Math.max(0, Math.min(visible.length - 1, visible.indexOf(active) + offset))];
  if (i != null) select(i, e);
}
document.addEventListener('keydown', (e) => {
  if (dialog() || e.isComposing) return;
  const k = e.key.toLowerCase(),
    cmd = e.metaKey || e.ctrlKey;
  if (e.target.closest('input,textarea,select,[contenteditable=true]') &&
      !(cmd && k === 'k' && e.target.matches('input[type=range]'))) return;
  if (cmd && k === 'k') {
    e.preventDefault();
    commands();
    return;
  }
  if (!job || e.altKey) return;
  if (cmd && !e.shiftKey && k === 'a') {
    e.preventDefault();
    selectVisible();
    return;
  }
  if (cmd && k === 'z') {
    e.preventDefault();
    undoDecision();
    return;
  }
  if (cmd) return;
  const delta = {
    j: 1,
    k: -1,
    arrowright: 1,
    arrowleft: -1,
    arrowdown: columns,
    arrowup: -columns,
    home: -visible.length,
    end: visible.length,
  };
  if (Object.hasOwn(delta, k)) move(delta[k], e);
  else if (['1', '2', '3'].includes(k)) decide(['keep', 'maybe', 'cull'][+k - 1]);
  else if (k === 'z') zoom();
  else if (k === 'h') info();
  else if (k === '\\') safe(pair);
  else if (k === 'enter' && !e.target.closest('button,a')) switchView(!detail);
  else if (k === 'escape') {
    if (panelOverlay) $('closePanel').click();
    else if (!$('exif').hidden) $('exif').hidden = true;
    else if ($('stage').classList.contains('zoom')) zoom();
    else if (detail) switchView(false);
    else if (filter !== 'all') changeFilter('all');
    else $('work').classList.remove('show');
  } else return;
  e.preventDefault();
});

function wireCatalogComparison(id, revision, live) {
  const section = $('catalogCompare'), prior = $('catalogPrior'), rows = $('catalogRows');
  const tell = (message) => text('catalogCompareStatus', message);
  let count = 0;
  function clear() {
    ++count;
    rows.replaceChildren();
    $('catalogDiff').hidden = true;
    $('catalogPrevious').onclick = $('catalogNext').onclick = null;
    tell('');
  }
  section.open = false;
  prior.replaceChildren();
  clear();
  section.ontoggle = async () => {
    if (!live()) return;
    clear();
    prior.replaceChildren();
    if (!section.open) return;
    const token = count;
    prior.disabled = true;
    tell('正在读取最近项目…');
    try {
      const list = await api('recent');
      if (!live() || token !== count) return;
      prior.add(new Option('请选择要对照的项目', ''));
      for (const item of list) {
        if (item.id === id || item.task) continue;
        const option = new Option(
          prior.length + ' · ' + item.title + ' · ' + item.total + ' 张 · 修订 ' + item.revision,
          item.id,
        );
        option.dataset.revision = item.revision;
        prior.add(option);
      }
      prior.disabled = prior.length === 1;
      tell(prior.disabled ? '最近项目中暂无其他已停止检测的记录。' : '选择后只读对照，无需连接原盘。');
    } catch (error) {
      if (live() && token === count) tell(error.message);
    }
  };
  prior.onchange = async () => {
    clear();
    if (!prior.value) return;
    const token = count;
    tell('正在逐项比较…');
    try {
      const data = await api('catalogCompare', {
        id, revision, prior: prior.value, priorRevision: Number(prior.selectedOptions[0].dataset.revision),
      });
      if (!live() || token !== count || !section.open) return;
      if (job.revision !== revision) return tell('项目已变化，请重新打开。');
      tell('旧项目 ' + data.priorFiles + ' 张 → 当前 ' + data.currentFiles +
        ' 张 · ' + data.differences.length + ' 张有差异 · ' + data.issues.length + ' 处记录异常');
      const total = data.issues.length + data.differences.length;
      if (!total) return;
      const size = 16;
      function render(start) {
        rows.replaceChildren();
        for (let i = start; i < Math.min(total, start + size); ++i) {
          const row = node('div');
          row.setAttribute('role', 'listitem');
          if (i < data.issues.length) {
            row.className = 'invalid';
            row.append(node('b', data.issues[i]));
          } else {
            const d = data.differences[i - data.issues.length];
            row.append(node('b', '旧 ' + (d.old || '—') + ' → 当前 ' + (d.current || '—')));
            for (const change of d.changes) row.append(node('span', change));
          }
          rows.append(row);
        }
        rows.scrollTop = 0;
        text('catalogPage', start / size + 1 + ' / ' + Math.ceil(total / size));
        $('catalogPages').hidden = total <= size;
        for (const [key, offset] of [['catalogPrevious', -size], ['catalogNext', size]]) {
          $(key).disabled = start + offset < 0 || start + offset >= total;
          $(key).onclick = () => { render(start + offset); rows.focus(); };
        }
      }
      $('catalogDiff').hidden = false;
      render(0);
    } catch (error) {
      if (live() && token === count) tell(error.message);
    }
  };
  return () => {
    clear();
    section.ontoggle = prior.onchange = null;
    prior.replaceChildren();
    section.open = false;
  };
}
let catalogSession = 0;
function openCatalogDesk() {
  const desk = $('catalogDesk'), file = $('catalogFile'), apply = $('catalogApply'),
    problems = $('catalogProblems'), save = $('catalogExport'), id = job.id, revision = job.revision;
  const session = ++catalogSession;
  const live = () => desk.open && session === catalogSession && job?.id === id;
  const clearComparison = wireCatalogComparison(id, revision, live);
  const tell = (message) => text('catalogStatus', message);
  const lock = (busy) => { file.disabled = save.disabled = busy; };
  const summary = (data) => data.files + ' 张 · 判片 ' + data.decisions + ' · 标记 ' + data.marks + ' · 配方 ' + data.edits;
  function reset() {
    apply.disabled = true;
    apply.onclick = null;
    problems.replaceChildren();
    problems.hidden = true;
    tell('');
  }
  file.value = '';
  reset();
  lock(false);
  save.onclick = async () => {
    reset();
    lock(true);
    tell('正在逐张计算原片摘要…');
    try {
      const data = await api('catalogExport', { id, revision });
      if (!live() || job.revision !== revision) return;
      const a = node('a');
      a.download = 'PixCull-Catalog-v1.json';
      a.href = URL.createObjectURL(new Blob([data.snapshot], { type: 'application/json' }));
      a.click();
      setTimeout(() => URL.revokeObjectURL(a.href), 2500);
      tell('已生成快照 · ' + summary(data));
    } catch (err) {
      if (live()) tell(err.message);
    } finally {
      if (live()) lock(false);
    }
  };
  file.onchange = async () => {
    reset();
    const selected = file.files[0];
    file.value = '';
    if (!selected || !selected.size || selected.size > 6 * 1024 ** 2)
      return tell('请选择非空且不超过 6 MiB 的快照。');
    lock(true);
    tell('正在核对照片和配方，尚未写入…');
    try {
      const snapshot = await selected.text();
      if (!live()) return;
      const data = await api('catalogReview', { id, revision, snapshot });
      if (!live()) return;
      if (job.revision !== revision) return tell('项目已变化，请重新打开。');
      tell(summary(data) + (data.issues.length ? ' · ' + data.issues.length + ' 处差异，暂不恢复' : ' · 可恢复'));
      if (data.issues.length) {
        problems.hidden = false;
        for (const issue of data.issues) problems.append(node('p', issue));
        return;
      }
      apply.disabled = false;
      apply.onclick = async () => {
        if (!live() || job.revision !== revision || !confirm('在当前空白项目恢复判片和精修配方？可撤销。')) return;
        reset();
        lock(true);
        tell('正在再次核对原片并恢复…');
        try {
          await mutate('catalogApply', { id, revision, stamp: data.stamp, snapshot, confirm: true });
          if (live()) desk.close();
        } catch (err) {
          if (live()) {
            tell(err.message + '。请重新打开项目核对结果。');
            lock(false);
          }
        }
      };
    } catch (err) {
      if (live()) tell(err.message);
    } finally {
      if (live()) lock(false);
    }
  };
  desk.onclose = () => {
    if (session !== catalogSession || desk.open) return;
    clearComparison();
    reset();
    file.value = '';
    file.onchange = save.onclick = null;
    if (!dialog()) ($('cmd').getClientRects().length ? $('cmd') : $('compactCommands')).focus();
  };
  desk.showModal();
}

const openArchiveDesk = (() => {
  const desk = $('archiveDesk'), select = $('archiveList'), status = $('archiveStatus'),
    target = $('archivePath'), rights = $('archiveRights'), controls = $('archiveActions');
  let busy = false, rows = [], pending = null;
  const date = at => new Date(at * 1000).toLocaleString('zh-CN', {hour12: false});
  const current = () => rows.find(x => x.key === select.value);
  function cancel() {
    controls.hidden = true;
    pending = null;
    status.textContent = '';
  }
  function render() {
    const row = current();
    $('archiveInfo').hidden = !row;
    $('archiveReference').value = row?.content || '';
    $('archiveKey').hidden = !row || row.status === 'isolated';
    if (!row) return;
    const bad = row.status === 'isolated';
    $('archiveRestore').disabled = $('archiveMove').disabled = bad;
    text('archiveLocation', row.path);
    text('archiveHealth', (bad ? '已隔离 · 修复后需完整校验' : row.due ? '已到 30 天抽检期' : '上次完整校验通过') +
      ' · ' + row.count + ' 个文件 · ' + (row.size / 1048576).toFixed(2) + ' MiB');
    text('archiveDate', '完整校验 ' + date(row.full) + (row.from ? ' · 迁移自 ' + row.from.slice(-8) : ''));
    const history = $('archiveHistory');
    history.replaceChildren(...row.history.slice().reverse().map(h => node('li',
      date(h.time) + (h.spot ? ' 抽检 ' : ' 完整检查 ') + h.checked + ' 项 · ' +
      (h.failed ? h.failed + ' 项异常 ' + h.issues.join('、') : '所查项目一致'))));
    if (!history.children.length) history.append(node('li', '写入时已逐份回读。'));
  }
  async function reload(key) {
    rows = (await api('archiveList')).copies;
    select.replaceChildren(...rows.map(r => new Option(
      (r.status === 'isolated' ? '已隔离 · ' : r.due ? '待抽检 · ' : '') + r.title + ' · ' + date(r.created) + ' · ' + r.key.slice(-8),r.key)));
    if (rows.some(r => r.key === key)) select.value = key;
    if (!rows.length) select.append(new Option('还没有登记的副本',''));
    render();
  }
  async function run(verb, payload = {}) {
    if (busy) return;
    busy = true;
    cancel();
    const key = select.value;
    desk.setAttribute('aria-busy','true');
    const enabled = [...desk.querySelectorAll('button, input, select')].filter(b => !b.disabled);
    enabled.forEach(b => b.disabled = true);
    status.textContent = verb === 'List' ? '读取本机记录…' : '正在逐份核对，请保持磁盘连接…';
    try {
      let result;
      if (verb !== 'List') result = await api('archive' + verb, payload);
      await reload(result?.key || key);
      if (result?.id) {
        await openProject(result.id);
        desk.close();
        showError((result.reused ? '已打开上次还原的项目，保留后续修改' : '已还原到独立项目') +
          (result.dependencies.length ? ' · ' + result.dependencies.join('，') : ''));
        return;
      }
      const row = current(), check = row?.history.at(-1);
      if (verb === 'Register') {
        $('archiveCode').value = $('archiveMedia').value = '';
        $('archiveImport').open = false;
      }
      status.textContent = (verb === 'List' ? '只检查本机登记的副本。到期提醒在打开本页时更新。' :
        row?.status === 'isolated' ? '已隔离这份副本，未修改文件。请核对检查记录或选择另一份副本。' :
        verb === 'Register' ? '已完整核验并登记，确认无误后可还原为独立项目。' :
        verb === 'Move' ? '目标已回读校验，来源副本仍保留。' :
        verb === 'Save' ? '独立副本已保存并回读校验。' :
        verb === 'Spot' ? '本次抽检 ' + check.checked + ' 项一致，未检查其余文件。' :
        '完整校验通过。') + (row?.dependencies?.join('，') || '');
    } catch (error) {
      status.textContent = error.message;
    } finally {
      enabled.forEach(b => b.disabled = false);
      busy = false;
      desk.removeAttribute('aria-busy');
      render();
      if (verb === 'Register' && !$('archiveImport').open) select.focus();
    }
  }
  function prepare(verb, label) {
    cancel();
    const registering = verb === 'Register';
    const reference = $('archiveCode').value.trim();
    const destination = registering ? $('archiveMedia') : target;
    if (verb !== 'Restore' && !destination.value.trim()) {
      if (registering) {
        destination.focus();
        status.textContent = '请填写要读取的副本目录。';
        return;
      }
      target.focus();
      status.textContent = '请填写归档目标目录。';
      return;
    }
    if (verb === 'Save' && !rights.value.trim()) {
      rights.focus();
      status.textContent = '请先说明授权范围。';
      return;
    }
    if (registering && !/^[a-f0-9]{64}$/i.test(reference)) {
      $('archiveCode').focus();
      status.textContent = '请从原工作台单独保存的记录中填写完整的 64 位校验码。';
      return;
    }
    pending = {verb, payload:registering ? {confirm:true, destination:destination.value, reference} :
      {key:select.value, confirm:true, rights:rights.value,
      id:job?.id, revision:job?.revision, destination:target.value}};
    status.textContent = verb === 'Restore' ? '先完整核验。重复还原会打开原先的还原项目，保留已有修改。' :
      registering ? '将只读核对 ' + destination.value + '。校验通过后仅在本机登记，请确认校验码来自可信记录。' :
      '将在 ' + target.value + ' 写入包含私人照片的未加密副本。';
    text('archiveConfirm', label);
    controls.hidden = false;
    $('archiveCancel').focus();
  }
  $('archiveConfirm').onclick = () => pending && run(pending.verb,pending.payload);
  $('archiveCancel').onclick = cancel;
  $('archiveSelect').onclick = () => {
    $('archiveReference').focus();
    $('archiveReference').select();
  };
  $('archiveRegister').onclick = () => prepare('Register','确认核验并登记');
  $('archiveRefresh').onclick = () => run('List');
  $('archiveSave').onclick = () => prepare('Save','确认创建');
  $('archiveMove').onclick = () => prepare('Move','确认迁移');
  $('archiveRestore').onclick = () => prepare('Restore','核验并打开');
  for (const verb of ['Spot','Check']) $('archive'+verb).onclick = () => run(verb,{key:select.value,confirm:true});
  target.oninput = rights.oninput = $('archiveCode').oninput = $('archiveMedia').oninput = cancel;
  $('archiveImport').ontoggle = () => {
    if (!$('archiveImport').open && pending?.verb === 'Register') cancel();
  };
  select.onchange = () => {cancel();render();};
  desk.oncancel = e => { if (busy) e.preventDefault(); };
  desk.onclose = () => {
    cancel();
    rights.value = target.value = $('archiveCode').value = $('archiveMedia').value = '';
    $('archiveKey').open = $('archiveImport').open = false;
  };
  return (inProject = false) => {
    $('archiveSource').hidden = $('archiveSave').hidden = !inProject;
    text('archiveCurrent', inProject ? job.title + ' · ' + job.total + ' 张原片' : '');
    desk.showModal();
    run('List');
  };
})();
$('archiveHome').onclick = () => openArchiveDesk();
