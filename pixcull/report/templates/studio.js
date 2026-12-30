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
const dialog = () => document.querySelector('dialog[open]');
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
async function send(url, body, type = 'application/json') {
  const res = await fetch(url, {
    method: 'POST',
    headers: { 'Content-Type': type, 'X-PixCull-Studio': '1' },
    body,
  });
  const data = await res.json();
  if (!res.ok) throw Error(data.error || '操作失败');
  return data;
}
function api(action, extra = {}) {
  return send('/studio/api', JSON.stringify({ action, id: job?.id, revision: job?.revision, ...extra }));
}
function img(i, large = false, id = job.id) {
  const e = node('img');
  e.alt = '';
  e.decoding = 'async';
  e.draggable = false;
  let retry = 0;
  e.onerror = () => {
    if (!e.isConnected) return;
    if (retry++ < 2) {
      setTimeout(
        () => {
          if (e.isConnected) e.src = e.src;
        },
        90 + Math.random() * 160,
      );
      return;
    }
    e.alt = '预览不可用';
    e.dataset.failed = 'true';
  };
  e.src = '/studio/' + (large ? 'large' : 'thumb') + '/' + id + '/' + i;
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
async function home() {
  if (running || saving) throw Error('请先暂停任务或等候保存');
  remember();
  job = null;
  uploadTarget = null;
  $('exif').hidden = true;
  $('home').hidden = false;
  $('views').hidden = $('work').hidden = true;
  text('project', 'STUDIO');
  space.replaceChildren();
  $('strip').replaceChildren();
  $('big').removeAttribute('src');
  const projects = await api('recent');
  const list = $('recent');
  list.replaceChildren();
  $('resume').hidden = !projects.length;
  if (!projects.length) list.append(node('p', '首次导入后，可在这里继续选片。', 'full'));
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
    list.append(b);
  }
  const last = storage('pixcull.studio.last');
  $('resume').onclick = () =>
    safe(() => openProject(projects.find((p) => p.id === last)?.id || projects[0].id));
}
$('back').onclick = () => safe(home);
$('openFolder').onclick = () => {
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
async function browse(path) {
  const data = await send('/browse', JSON.stringify({ path }));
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
$('path').oninput = () => $('paths').replaceChildren();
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
    const result = await api('create', { mode, folder, fresh: $('fresh').checked });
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
async function openProject(id, start = performance.now()) {
  const next = await api('open', { id });
  if (next.missing?.length) {
    setMode(next.mode);
    uploadTarget = id;
    text('dropTitle', '继续导入 · 还缺 ' + next.missing.length + ' 张');
    text('dropNote', '请重新拖入原批次，只补齐缺失的照片');
    return;
  }
  actionHistory = [];
  pendingView = null;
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
  }
}
async function dismiss(open) {
  await api('dismiss');
  job.prompt = false;
  $('ask').close();
  if (open) settings();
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
function update() {
  if (!job) return;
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
  if (filter.startsWith('group:')) visible = job.groups[+filter.slice(6)].indices.slice();
  if (!visible.includes(active)) {
    active = visible.find((i) => i >= active) ?? visible.at(-1) ?? 0;
    anchor = active;
  }
  chosen = new Set([...chosen].filter((i) => match(job.rows[i], filter)));
  if (!chosen.size && visible.length) chosen.add(active);
  $('filter').querySelector('[data-custom]')?.remove();
  if (![...$('filter').options].some((o) => o.value === filter)) {
    const option = new Option(filter.startsWith('group:') ? '当前分组' : '组合筛选', filter);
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
    b.append(node('span', counts[k]));
    press(b, k === filter);
    list.append(b);
  }
  $('rescan').hidden = !job.directory;
  $('undo').disabled = !job.canUndo || !!job.task;
  $('handoff').hidden = !job.output;
  text('location', job.output || '');
  $('download').disabled = !job.applied;
  text('phase', job.task || job.draft ? '未完成' : job.applied ? '已完成' : '待处理');
  text('mainPick', job.task || job.draft ? '继续检测' : job.applied ? '重新设置' : '开始挑图');
  $('progress').hidden = !job.task;
  $('progress').max = job.total;
  $('progress').value = job.done;
  text(
    'status',
    job.task || job.draft
      ? '测量进度 ' + job.done + ' / ' + job.total + '。可继续上次任务。'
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
  switchView(detail, false);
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
  for (let j = first; j < end; j++) {
    const i = visible[j],
      r = job.rows[i];
    let card = old.get(i);
    if (!card) {
      card = node('div', null, 'frame');
      card.id = 'frame' + i;
      card.dataset.index = i;
      card.setAttribute('role', 'option');
      card.setAttribute('aria-label', r.name);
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
        img(i),
        node('small', String(i + 1).padStart(3, '0') + ' · ' + r.name),
        node('span', r.label || '', 'mark'),
      );
      if (r.manual || r.selected)
        card.append(node('span', r.manual ? '◆ ' + verdict[r.manual] : '精选', 'tag'));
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
function pair() {
  if (visible.length < 2) throw Error('至少需要两张可见照片');
  let indices = [...chosen];
  if (indices.length < 2) {
    const pos = visible.indexOf(active);
    indices = [active, visible[pos + 1] ?? visible[pos - 1]];
  }
  if (indices.length > 4) throw Error('请用 Shift 或 ⌘ 选择 2–4 张照片');
  syncPair(indices);
}
$('pickPair').onclick = $('pair').onclick = () => safe(pair);
function inspect() {
  if (!visible.length) $('exif').hidden = true;
  else if (!$('exif').hidden) safe(showInfo);
  const r = visible.length ? job.rows[active] : null;
  text('name', r?.name || '没有照片');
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
      b.onmouseenter = () => outline(person);
      b.onmouseleave = () => $('boxes').replaceChildren();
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
  current.onclick = () => zoom();
  $('big').replaceWith(current);
  const width = Math.min(13, Math.max(3, Math.floor($('canvas').clientWidth / 80)));
  const first = Math.max(0, Math.min(pos - Math.floor(width / 2), visible.length - width));
  for (const i of visible.slice(first, first + width)) {
    const b = button('', () => select(i));
    b.append(img(i));
    b.title = job.rows[i].name;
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
function zoom() {
  if (!visible.length) return;
  if (!detail) switchView(true);
  $('stage').classList.toggle('zoom');
}
$('gridView').onclick = () => {
  switchView(false);
  viewport.focus({ preventScroll: true });
};
$('detailView').onclick = () => switchView(true);
$('focus').onclick = () => switchView(!detail);
function togglePanel() {
  $('work').classList.toggle(matchMedia('(max-width:960px)').matches ? 'show' : 'solo');
}
$('panelToggle').onclick = $('closePanel').onclick = $('info').onclick = togglePanel;
let actionHistory = [];
async function mutate(action, extra = {}) {
  if (saving || running || job.task) throw Error('请先完成当前操作');
  saving = true;
  try {
    const snapshot = {
      active,
      anchor,
      filter,
      chosen: new Set(chosen),
      top: viewport.scrollTop,
      detail,
    };
    job = await api(action, extra);
    const previous = action === 'undo' ? actionHistory.pop() : null;
    if (previous) ({ active, anchor, filter, chosen, detail } = previous);
    if (action === 'rescan') {
      actionHistory = [];
      if (job.prompt) {
        text('batch', '有至少 150 张新照片，是否按上次规则挑图？');
        $('ask').showModal();
      }
    } else if (action !== 'undo') actionHistory.push(snapshot);
    update();
    if (!previous && !detail) {
      reveal();
      paint();
    }
    if (previous) {
      viewport.scrollTop = previous.top;
      paint();
    }
    if (action === 'rescan') showError('目录已核对 · 共 ' + job.total + ' 张');
  } finally {
    saving = false;
  }
}
function decide(value) {
  if (!chosen.size) return;
  return safe(() => mutate('manual', { indices: [...chosen], value }));
}
all('[data-v]').forEach((b) => (b.onclick = () => decide(b.dataset.v)));
$('unlock').onclick = () => decide(null);
$('undo').onclick = () => safe(() => mutate('undo'));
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
  for (const [k, value] of Object.entries(cfg)) {
    if (names[k]) {
      $(k + 'On').checked = !!value;
      $(k).value = value || 2;
      $(k).disabled = !value;
    } else if (typeof value === 'boolean') $(k).checked = value;
    else $(k).value = value ?? '';
  }
  $('count').max = job.total;
  describe();
}
function settings() {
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
let stopRequested = false,
  pendingView;
async function run() {
  if (running) return;
  running = true;
  stopRequested = false;
  text('mainPick', '暂停检测');
  $('progress').hidden = false;
  const start = performance.now();
  try {
    while (job.task) {
      const res = await api(stopRequested ? 'pause' : 'step', { task: job.task });
      if (res.rows) {
        if (!res.draft && pendingView) actionHistory.push(pendingView);
        pendingView = null;
        job = res;
        update();
        break;
      }
      job.done = res.done;
      $('progress').value = res.done;
      text('status', '已测 ' + res.done + ' / ' + job.total + ' 张');
    }
    perf('analysis', start);
  } catch (err) {
    pendingView = null;
    job = await api('open');
    update();
    throw err;
  } finally {
    running = false;
  }
}
all('.pick').forEach(
  (b) =>
    (b.onclick = () => {
      if (running) {
        stopRequested = true;
        text('status', '完成当前小批后暂停…');
        return;
      }
      if (!job?.task) settings();
      else safe(run);
    }),
);
for (const b of all('[data-close]')) b.onclick = () => b.closest('dialog').close();
function theme() {
  const v = document.documentElement.dataset.theme === 'light' ? 'dark' : 'light';
  document.documentElement.dataset.theme = v;
  storage('pixcull_theme', v);
}
$('theme').onclick = theme;
function commands() {
  $('command').value = '';
  const items = [
    ['切换明暗主题', '', theme],
    ['返回主页', '', home],
  ];
  if (job)
    items.push(
      ['挑图设置', '', settings],
      ['图库 / 精修预览', 'Enter', () => switchView(!detail)],
      ['放大预览', 'Z', zoom],
      ['照片信息', 'H', info],
      ['并排查看', '\\', pair],
      ['保留', '1', () => decide('keep')],
      ['待定', '2', () => decide('maybe')],
      ['淘汰', '3', () => decide('cull')],
      ['撤销', '⌘ Z', () => mutate('undo')],
      ['上一张', 'K', () => move(-1)],
      ['下一张', 'J', () => move(1)],
    );
  function refresh() {
    const list = $('cmdList');
    list.replaceChildren();
    for (const [label, key, fn] of items) {
      if (!(label + key).toLowerCase().includes($('command').value.trim().toLowerCase())) continue;
      const b = button(label, () => {
        $('commands').close();
        return fn();
      });
      b.append(node('kbd', key));
      list.append(b);
    }
  }
  $('command').oninput = refresh;
  $('command').onkeydown = (e) => {
    if (e.key === 'Enter') $('cmdList').querySelector('button')?.click();
  };
  refresh();
  $('commands').showModal();
  $('command').focus();
}
$('cmd').onclick = $('actions').onclick = commands;
function move(offset, e = {}) {
  const i = visible[Math.max(0, Math.min(visible.length - 1, visible.indexOf(active) + offset))];
  if (i != null) select(i, e);
}
document.addEventListener('keydown', (e) => {
  if (dialog() || e.isComposing || e.target.closest('input,textarea,select,[contenteditable=true]'))
    return;
  const k = e.key.toLowerCase(),
    cmd = e.metaKey || e.ctrlKey;
  if (cmd && k === 'k') {
    e.preventDefault();
    commands();
    return;
  }
  if (!job || e.altKey) return;
  if (cmd && k === 'z') {
    e.preventDefault();
    if (job.canUndo) safe(() => mutate('undo'));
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
    if (!$('exif').hidden) $('exif').hidden = true;
    else if ($('stage').classList.contains('zoom')) zoom();
    else if (detail) switchView(false);
    else if (filter !== 'all') changeFilter('all');
    else $('work').classList.remove('show');
  } else return;
  e.preventDefault();
});
