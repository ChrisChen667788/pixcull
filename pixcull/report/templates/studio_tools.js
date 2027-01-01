const facets = {
  selected: '精选',
  manual: '人工判决',
  issues: '风险',
  ...names,
  unknown: '未测',
  untagged: '无标签',
  star: '星级',
  flag: '旗标',
  color: '色标',
  edited: '已精修',
  duplicate: '相同文件',
  burst: '同机连拍',
  similar: '画面相似',
};
const colors = { Red: '红', Yellow: '黄', Green: '绿', Blue: '蓝', Purple: '紫' };
const marks = ['★', '★★', '★★★', '★★★★', '★★★★★', ...Object.keys(colors), '⚑', '拒绝'];
for (const [key, title] of Object.entries({
  ...facets,
  ...Object.fromEntries(marks.map((tag) => ['tag:' + tag, colors[tag] || tag])),
})) {
  if (![...$('filter').options].some((o) => o.value === key) && !key.startsWith('tag:'))
    $('filter').add(new Option(title, key));
  const label = node('label'),
    ctl = node('input');
  ctl.type = 'checkbox';
  ctl.value = key;
  if (key.startsWith('tag:★')) {
    label.append(ctl, document.createTextNode(' ' + title.length + ' 星'));
  } else label.append(ctl, document.createTextNode(' ' + (title === '⚑' ? '旗标' : title)));
  $('criteria').append(label);
}
$('multi').onclick = () => {
  const [op, keys] = filter.split(':');
  const values = ['or', 'and'].includes(op) ? keys.split(',').map(decodeURIComponent) : [filter];
  $('logic').value = op === 'and' ? 'and' : 'or';
  all('#criteria input').forEach((el) => (el.checked = values.includes(el.value)));
  updateFilterPreview();
  $('filters').showModal();
};
$('filterReset').onclick = () => {
  $('filters').close();
  changeFilter('all');
};
$('filterRun').onclick = () => {
  const keys = all('#criteria input:checked').map((e) => e.value);
  $('filters').close();
  changeFilter(keys.length ? $('logic').value + ':' + keys.map(encodeURIComponent).join(',') : 'all');
};
$('applyTag').onclick = () => {
  text('tagScope', '已选 ' + chosen.size + ' 张');
  for (const b of all('#tags [data-mark]'))
    press(b, !!chosen.size && [...chosen].every((i) => match(job.rows[i], 'tag:' + b.dataset.mark)));
  $('tagDialog').showModal();
};
for (const label of [...marks, null]) {
  const b = button(colors[label] || label || '恢复原有标记', async () => {
    await mutate('label', { indices: [...chosen], value: label });
    $('tagDialog').close();
  });
  b.dataset.mark = label || '';
  if (label?.startsWith('★')) {
    const rating = String(label.length);
    b.replaceChildren(studioSymbol('star'), node('span', rating));
    b.setAttribute('aria-label', rating + ' 星');
  } else if (label === '⚑') {
    b.textContent = '旗标';
  } else if (colors[label]) {
    b.setAttribute('aria-label', colors[label] + '色色标');
  }
  $('tags').append(b);
}
function mountSets() {
  job.rows.forEach((r) => {
    delete r.sets;
    delete r.memberships;
  });
  (job.groups || []).forEach((group, n) =>
    group.indices.forEach((i) => {
      (job.rows[i].sets ??= []).push(n);
      (job.rows[i].memberships ??= []).push(group.kind);
    }),
  );
  if (filter.startsWith('group:') && !job.groups?.[+filter.slice(6)]) filter = 'all';
}
function showSets() {
  const root = $('setList');
  root.replaceChildren();
  const groups = job.groups || [];
  root.append(
    node(
      'p',
      job.group_level
        ? '共 ' + groups.length + ' 组 · 锁片在前，其余按得分排列'
        : '未分组。首次扫描会读取原片，耗时取决于文件大小。',
    ),
  );
  groups.forEach((group, n) => {
    const b = button(
      facets[group.kind] +
        ' ' +
        (n + 1) +
        ' · ' +
        group.indices.length +
        ' 张 · ' +
        job.rows[group.indices[0]].name,
      () => {
        $('cluster').close();
        changeFilter('group:' + n);
        select(group.indices[0]);
      },
    );
    root.append(b);
  });
}
$('sets').onclick = () => {
  $('sensitivity').value = job.group_level || 2;
  showSets();
  $('cluster').showModal();
};
$('scanSet').onclick = () =>
  safe(async () => {
    text('setList', '正在读取照片和核对内容…');
    try {
      await mutate('organize', { level: +$('sensitivity').value });
      if (filter.startsWith('group:')) changeFilter('all');
    } finally {
      showSets();
    }
  });
$('splitSet').onclick = () =>
  safe(async () => {
    const indices = [...chosen];
    await mutate('split', { indices });
    changeFilter('all');
    select(indices[0]);
    showSets();
  });

for (const [key, name] of Object.entries(names)) $('signal').add(new Option(name, key));
$('truthExport').onclick = () =>
  safe(async () => download(await api('truthTemplate'), 'pixcull-labels'));
$('truthScore').onclick = () => download(job.calibration, 'pixcull-validation');
$('truthImport').onchange = () =>
  safe(async () => {
    const file = $('truthImport').files[0];
    $('truthImport').value = '';
    if (!file || file.size > 7500000) throw Error('请选择小于 7.5 MB 的标注文件');
    const { samples } = JSON.parse(await file.text());
    await mutate('truthImport', { samples });
    showCalibration();
  });
function showCalibration() {
  const panel = $('evidenceTable');
  panel.replaceChildren();
  for (const [key, c] of Object.entries(job.calibration)) {
    const mark = job.annotations[active]?.[key];
    panel.append(
      node(
        'p',
        names[key] +
          ' · ' +
          c.positive +
          ' 风险 / ' +
          (c.n - c.positive) +
          ' 正常 · ' +
          c.shoots +
          ' 场' +
          (c.holdouts != null ? ' · 留出 ' + c.holdouts + ' 场' : '') +
          (c.balanced_gain != null
            ? ' · 平衡准确率增益 ' + (100 * c.balanced_gain).toFixed(1) + ' 个百分点'
            : '') +
          (c.adopted ? ' · 建议 ' + c.levels.join(' / ') : ' · 未达到校准条件') +
          (mark ? ' · 当前已标 ' + (mark.risk ? '风险' : '正常') : ''),
      ),
    );
  }
}
$('teach').onclick = () =>
  safe(() => {
    if (!visible.length || !job.applied) throw Error('请先完成检测并选择照片');
    showCalibration();
    $('calibration').showModal();
  });
for (const b of all('[data-truth]'))
  b.onclick = () =>
    safe(async () => {
      await mutate('annotation', {
        indices: [active],
        shoot: $('shoot').value,
        key: $('signal').value,
        risk: b.dataset.truth === 'clear' ? null : b.dataset.truth === 'yes',
      });
      showCalibration();
    });
for (const key of ['fitRules', 'resetRules'])
  $(key).onclick = () =>
    safe(async () => {
      await mutate('calibrate', { reset: key === 'resetRules' });
      $('calibration').close();
    });

let pairIndices = [],
  pairZoom = false;
function syncPair(indices) {
  if (
    $('compare').open &&
    $('copilot').open &&
    (pairIndices.length !== indices.length || indices.some((id, k) => pairIndices[k] !== id))
  ) {
    interrupt();
    voiceSession?.reset?.();
    if (voiceSession && !voiceSession.paused) text('listening', readyToListen(voiceSession));
    text('answer', '比片已切换。请核对左右图后重新预览。');
  }
  pairIndices = [...indices];
  const list = $('peers');
  list.replaceChildren();
  $('compare').classList.toggle('many', indices.length > 2);
  for (const i of indices) {
    const r = job.rows[i],
      box = node('figure'),
      pane = node('div', null, 'pane'),
      photo = img(i, true);
    const progress = node('span', '正在加载预览…', 'pairProgress');
    progress.setAttribute('role', 'status');
    photo.addEventListener('load', () => {
      progress.hidden = true;
      delete photo.dataset.failed;
    });
    photo.addEventListener('error', () => {
      if (photo.dataset.failed) {
        progress.hidden = false;
        progress.textContent = '预览不可用，请检查原片';
      }
    });
    pane.append(photo, progress);
    const b = button('优先这张', () => pairDecision('preferred', i));
    const caption = node('figcaption');
    const label = node('span', r.name);
    label.title = r.name;
    caption.append(node('b', String.fromCharCode(65 + indices.indexOf(i))), label);
    caption.append(b);
    box.append(pane, caption);
    for (const p of r.persons || []) {
      const face = button(
        '人 ' + (p.person + 1) + ' · ' + states[p.eyes] + ' / ' + states[p.blur],
        () => {
          if (!pairZoom) setPairZoom(true);
          if (p.box) panPairs((p.box[0] + p.box[2]) / 2, (p.box[1] + p.box[3]) / 2);
        },
      );
      box.append(face);
    }
    list.append(box);
    let drag;
    pane.onpointerdown = (e) => {
      if (!pairZoom || e.button !== 0 || !e.isPrimary || drag) return;
      pane.setPointerCapture(e.pointerId);
      drag = [e.clientX, e.clientY, pane.scrollLeft, pane.scrollTop, e.pointerId];
      pane.classList.add('panning');
    };
    pane.onpointermove = (e) => {
      if (!drag || e.pointerId !== drag[4]) return;
      panPairs(
        (drag[2] + drag[0] - e.clientX + pane.clientWidth / 2) / pane.scrollWidth,
        (drag[3] + drag[1] - e.clientY + pane.clientHeight / 2) / pane.scrollHeight,
      );
    };
    pane.onlostpointercapture =
      pane.onpointerup =
      pane.onpointercancel =
        (e) => {
          if (drag?.[4] !== e.pointerId) return;
          drag = null;
          pane.classList.remove('panning');
        };
    pane.onwheel = (e) => {
      if (!pairZoom) return;
      e.preventDefault();
      panPairs(
        (pane.scrollLeft + e.deltaX + pane.clientWidth / 2) / pane.scrollWidth,
        (pane.scrollTop + e.deltaY + pane.clientHeight / 2) / pane.scrollHeight,
      );
    };
  }
  if (!$('compare').open) $('compare').showModal();
  if (pairZoom) setPairZoom(true);
}
let focal = [0.5, 0.5];
function panPairs(x, y) {
  focal = [x, y];
  for (const pane of all('#peers .pane')) {
    pane.scrollLeft = x * pane.scrollWidth - pane.clientWidth / 2;
    pane.scrollTop = y * pane.scrollHeight - pane.clientHeight / 2;
  }
}
function setPairZoom(value) {
  pairZoom = value;
  $('peers').classList.toggle('actual', value);
  text('pairZoom', value ? '适合窗口' : '同步 1:1');
  all('#peers img').forEach((photo, j) => {
    const progress = photo.nextElementSibling;
    progress.hidden = false;
    progress.textContent = value ? '正在载入 1:1 细节…' : '正在加载预览…';
    photo.onload = () => {
      if (value) panPairs(...focal);
    };
    photo.src = '/studio/' + (value ? 'full' : 'large') + '/' + job.id + '/' + pairIndices[j];
  });
}
$('pairZoom').onclick = () => setPairZoom(!pairZoom);
$('compare').onclose = () => {
  pairZoom = false;
  focal = [0.5, 0.5];
  $('peers').replaceChildren();
  $('peers').classList.remove('actual');
  text('pairZoom', '同步 1:1');
};
function stepPair(direction) {
  const start = Math.max(
    0,
    Math.min(
      visible.length - pairIndices.length,
      visible.indexOf(pairIndices[0]) + direction * pairIndices.length,
    ),
  );
  syncPair(visible.slice(start, start + pairIndices.length));
}
$('prevSet').onclick = () => stepPair(-1);
$('nextSet').onclick = () => stepPair(1);
$('compare').onkeydown = (e) => {
  const k = e.key.toLowerCase();
  if (k === 'j' || k === 'k') stepPair(k === 'j' ? 1 : -1);
  else if (k === 'z') setPairZoom(!pairZoom);
  else if (+k > 0 && +k <= pairIndices.length)
    safe(() => pairDecision('preferred', pairIndices[+k - 1]));
  else return;
  e.preventDefault();
};
async function pairDecision(value, winner) {
  await mutate('pair', { indices: pairIndices, value, winner, origin: 'human', shown: [] });
  $('compare').close();
}
for (const b of all('[data-choice]')) b.onclick = () => safe(() => pairDecision(b.dataset.choice));

const editNames = {
  exposure: '曝光 EV',
  temperature: '冷暖',
  tint: '色调',
  contrast: '对比度',
  highlights: '高光',
  shadows: '阴影',
  saturation: '饱和度',
  sharpness: '锐度',
  straighten: '水平 °',
  x: '裁切水平',
  y: '裁切垂直',
};
const presets = {
  原始: {},
  自然通透: { exposure: 0.15, shadows: 23, highlights: -22, contrast: 8 },
  暖调人像: { temperature: 15, shadows: 20, contrast: -7 },
  冷调纪实: { temperature: -14, saturation: -20, contrast: 14 },
  黑白胶片: { saturation: -100, contrast: 20, sharpness: 16 },
  柔和高光: { highlights: -43, contrast: -10 },
  清晰风景: { saturation: 18, contrast: 11, sharpness: 30 },
};
// Drafts stay with their photograph during navigation. Never apply a draft to a changed base recipe.
const editDrafts = new Map();
function draftKey(i) {
  return JSON.stringify([job.id, job.rows[i]?.name]);
}
let recipe = {},
  previewURL,
  previewTimer,
  comparisonPreview,
  previewEpoch = 0;
const curveDefaults=[0,16384,32768,49152,65535];
let curveEpoch=0;
function drawCurve() {
  ++curveEpoch;
  $('curveRead').disabled=false;
  const points=recipe.curve||curveDefaults;
  const graph=$('curveView'), ctx=graph.getContext('2d');
  ctx.clearRect(0,0,420,216);
  ctx.strokeStyle='#868686';ctx.lineWidth=1;
  ctx.beginPath();ctx.moveTo(4,212);ctx.lineTo(416,4);ctx.stroke();
  ctx.strokeStyle=getComputedStyle(graph).color;ctx.lineWidth=3;
  ctx.beginPath();
  points.forEach((v,n)=>{
    $('curveValue'+n).value=v;
    $('curveValue'+n).min=points[n-1]??0;
    $('curveValue'+n).max=points[n+1]??65535;
    const x=4+103*n,y=212-v*208/65535;
    ctx.lineTo(x,y);
  });
  ctx.stroke();
  text('curveNote','输入 '+curveDefaults.join(' / ')+' · 输出 '+points.join(' / '));
}
curveDefaults.forEach((v,n)=>{
  const label=node('label',v+' → '), field=node('input');
  field.type='number';field.id='curveValue'+n;field.step=1;
  field.onchange=()=>{
    if (!field.value || !field.checkValidity()) {
      drawCurve();text('curveNote','请填写相邻点之间的整数，已保留上次曲线。');return;
    }
    recipe.curve=[...(recipe.curve||curveDefaults)];
    recipe.curve[n]=field.valueAsNumber;
    previewEdit();
  };
  label.append(field);$('curveKnots').append(label);
});
$('curveClear').onclick=()=>{delete recipe.curve;previewEdit();};
$('curveRead').onclick=()=>safe(async()=>{
  const token=++curveEpoch;
  $('curveRead').disabled=true;
  text('curveNote','正在回读原尺寸通道…');
  try {
    const result=await api('curveProof',{indices:[active],itemOrder:job.itemOrder,value:recipe});
    if (token!==curveEpoch) return;
    text('curveNote','sRGB · '+result.count.toLocaleString()+' 像素 · RGB 达上限 '+
      result.high.join(' / ')+' · 达下限 '+result.low.join(' / '));
  } catch(e) {
    if (token===curveEpoch) text('curveNote',e.message || '检查失败，请重试。');
  } finally { if (token===curveEpoch) $('curveRead').disabled=false; }
});
function drawRecipe() {
  drawCurve();
  text('maskCount', recipe.masks?.length || 0);
  drawMaskLayers();
  for (const k in editNames) {
    $('edit-' + k).value = recipe[k] || 0;
    setRangeTrack($('edit-' + k));
    text('val-' + k, $('edit-' + k).value);
  }
  all('#styles button').forEach((b) =>
    press(b, JSON.stringify(recipe) === JSON.stringify(presets[b.textContent])),
  );
  $('aspect').value = recipe.aspect || 'original';
  press($('flip'), recipe.mirror);
  text('turn', '旋转 ' + (recipe.rotate || 0) * 90 + '°');
}
function loadRecipe() {
  brushMotion = pendingNudge = null;
  comparisonPreview = null;
  ++previewEpoch;
  clearTimeout(previewTimer);
  if (previewURL) {
    URL.revokeObjectURL(previewURL);
    previewURL = null;
  }
  recipe = structuredClone(job.rows[active]?.recipe || {});
  drawRecipe();
  displayResult(Object.keys(recipe).length ? '当前已保存配方' : '原图 · 调节后预览');
  press($('before'), false);
  text('before', '查看原图');
  const draft = editDrafts.get(draftKey(active));
  if (draft && draft.base === JSON.stringify(recipe) && visible.includes(active)) {
    recipe = structuredClone(draft.value);
    drawRecipe();
    previewEdit();
  } else if (draft && draft.base !== JSON.stringify(recipe)) editDrafts.delete(draftKey(active));
}
const previewClient = Array.from(crypto.getRandomValues(new Uint8Array(16)),
  b=>b.toString(16).padStart(2,'0')).join('');
function previewEdit() {
  if (!sameBrush(pendingNudge)) pendingNudge = null;
  if (!sameBrush(brushMotion)) brushMotion = null;
  drawCurve();
  refreshLayerEntry();
  editDrafts.set(draftKey(active), {
    base: JSON.stringify(job.rows[active]?.recipe || {}),
    value: structuredClone(recipe),
  });
  comparisonPreview = null;
  const epoch = ++previewEpoch;
  clearTimeout(previewTimer);
  displayResult('未保存 · 渲染中');
  press($('before'), false);
  text('before', '查看原图');
  previewTimer = setTimeout(
    () =>
      safe(async () => {
        if (!job || !detail || !visible.length) return;
        const response = await fetch('/studio/preview', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json', 'X-PixCull-Studio': '1' },
          body: JSON.stringify({ id: job.id, indices: [active], value: recipe, previewClient, previewEpoch: epoch }),
        });
        if (epoch !== previewEpoch || !detail) return;
        if (!response.ok) {
          if (pendingNudge) text('maskKeys', '预览失败，未移动选区。请重新预览。');
          pendingNudge = brushMotion = null;
          displayResult('预览失败 · 尚未保存');
          throw Error((await response.json()).error);
        }
        const blob = await response.blob();
        if (epoch !== previewEpoch || !detail) return;
        if (previewURL) URL.revokeObjectURL(previewURL);
        previewURL = URL.createObjectURL(blob);
        $('big').src = previewURL;
        const frame = readBrushMotion(response.headers.get('X-PixCull-Brush'));
        brushMotion = frame;
        const step = pendingNudge;
        pendingNudge = null;
        displayResult('调整预览 · 尚未保存');
        if (sameBrush(step)) {
          if (frame) nudgeBrush(step.mask, step.dx, step.dy, frame.matrix);
          else text('maskKeys', '未能核对裁切坐标，未移动选区。请重新预览。');
        }
      }),
    150,
  );
}
function pinMaskCoordinates() {
  const geometry = {};
  for (const name of ['rotate','mirror','aspect','x','y','straighten'])
    if (recipe[name]!=null) geometry[name]=recipe[name];
  for (const mask of recipe.masks||[]) {
    for (const shape of [mask,...(mask.parts||[])]) shape.anchor ??= {...geometry};
  }
}
for (const [k, title] of Object.entries(editNames)) {
  const line = node('label'),
    ctl = node('input'),
    v = node('output');
  ctl.type = 'range';
  ctl.max = k === 'exposure' ? 3 : k === 'straighten' ? 15 : 100;
  ctl.min = -ctl.max;
  ctl.step = ['exposure', 'straighten'].includes(k) ? 0.05 : 1;
  ctl.value = 0;
  ctl.id = 'edit-' + k;
  v.id = 'val-' + k;
  line.append(node('span', title), ctl, v);
  $('sliders').append(line);
  ctl.oninput = () => {
    if (['x','y','straighten'].includes(k)) pinMaskCoordinates();
    recipe[k] = +ctl.value;
    all('#styles button').forEach((b) => press(b, false));
    v.value = ctl.value;
    previewEdit();
  };
  ctl.ondblclick = () => {
    ctl.value = '0';
    setRangeTrack(ctl);
    ctl.oninput();
  };
}
for (const [title, value] of Object.entries(presets))
  $('styles').append(
    button(title, () => {
      recipe = { ...value };
      drawRecipe();
      previewEdit();
    }),
  );
for (const ratio of ['original', '1:1', '4:5', '3:2', '2:3', '16:9', '9:16'])
  $('aspect').add(new Option(ratio === 'original' ? '原比例' : ratio, ratio));
$('aspect').onchange = () => {
  pinMaskCoordinates();
  recipe.aspect = $('aspect').value;
  previewEdit();
};
$('turn').onclick = () => {
  pinMaskCoordinates();
  recipe.rotate = ((recipe.rotate || 0) + 1) % 4;
  drawRecipe();
  previewEdit();
};
$('flip').onclick = () => {
  pinMaskCoordinates();
  recipe.mirror = !recipe.mirror;
  drawRecipe();
  previewEdit();
};
$('restoreEdit').onclick = () => {
  recipe = {};
  drawRecipe();
  previewEdit();
};
$('before').onclick = () => {
  const on = $('before').getAttribute('aria-pressed') !== 'true';
  if (on) {
    ++previewEpoch;
    clearTimeout(previewTimer);
    comparisonPreview = { image: $('big'), src: $('big').src, label: $('editStatus').textContent };
    $('big').src = '/studio/original/' + job.id + '/' + active;
    displayResult('正在查看原图');
  } else if (comparisonPreview?.image === $('big') && comparisonPreview.label !== '未保存 · 渲染中') {
    $('big').src = comparisonPreview.src;
    displayResult(comparisonPreview.label);
    comparisonPreview = null;
  } else previewEdit();
  press($('before'), on);
  text('before', on ? '返回调整' : '查看原图');
};
$('saveEdit').onclick = () => safe(() => mutate('edit', { indices: [active], value: recipe }));
$('syncEdit').onclick = () => safe(openSync);
let privacyEpoch = 0,
  outputReview,
  writingOutput = false;
$('renderOut').addEventListener('close', () => {
  if ($('renderOut').open) return;
  if (outputReview?.restoreSizes) {
    [$('customSide').value, $('secondSide').value] = outputReview.restoreSizes;
  }
  outputReview = null;
  ++privacyEpoch;
  $('locationSheet').open = false;
  $('wildPolicy').value = 'off';
  $('keepGPS').checked = false;
  $('locationRows').replaceChildren();
  text('locationNote', '');
});
let locationTurn = 0, locationOrigin;
function clearLocationValues() {
  const box = $('locationValues');
  for (const image of box.querySelectorAll('img')) image.removeAttribute('src');
  box.replaceChildren();
}
function hideLocation() {
  ++locationTurn;
  clearLocationValues();
  locationOrigin = null;
  $('locationDetail').hidden = true;
}
$('locationHide').onclick = () => {
  const origin = locationOrigin;
  hideLocation();
  if (origin?.isConnected) origin.focus();
};
window.addEventListener('pagehide', hideLocation);
$('locationSheet').addEventListener('toggle', () => {
  if (!$('locationSheet').open) {
    ++privacyEpoch;
    hideLocation();
  }
});
document.addEventListener('visibilitychange', () => {
  if (document.hidden) hideLocation();
});
$('renderOut').addEventListener('close', hideLocation);
async function revealLocation(i, origin) {
  if (!validOutputReview() || !outputReview.indices.includes(i)) return;
  hideLocation();
  locationOrigin = origin;
  const ticket = locationTurn;
  const current = () => ticket === locationTurn && $('renderOut').open && $('locationSheet').open &&
    !document.hidden && sameOutputScope(outputReview);
  const values = $('locationValues');
  $('locationDetail').hidden = false;
  text('locationValues','正在本机读取…');
  try {
    const result = await api('locationDetail', {
      confirm:true, indices:[i], itemOrder:job.itemOrder,
    });
    if (!current()) return;
    values.replaceChildren(node('strong',job.rows[i].name));
    values.append(node('p', result.coordinates ? '纬度 ' + result.coordinates[0] +
      ' · 经度 ' + result.coordinates[1] : '未读到有效坐标'));
    for (const place of result.places) values.append(node('p', place));
    if (result.thumbnail) {
      const image = node('img');
      image.alt = 'EXIF 内嵌缩略图';
      image.src = 'data:image/jpeg;base64,' + result.thumbnail;
      values.append(image);
    } else values.append(node('small','未读到可展示的内嵌缩略图'));
    // Never move focus back to a private result after the user moved on.
    if (document.activeElement === origin) $('locationHide').focus();
  } catch (e) {
    if (current()) values.textContent = '未能读取这张照片。请核对原片是否可用后重试。';
  }
}
$('locationStrip').onclick = () => {
  hideLocation();
  $('keepGPS').checked = false;
  updateOutput();
  text('locationNote', '本次将移除定位，并在生成后回读检查。');
};
$('locationCheck').onclick = () =>
  safe(async () => {
    const t = ++privacyEpoch,
      project = job.id;
    if (!validOutputReview()) return;
    hideLocation();
    const result = await api('locationReview', { indices: outputReview.indices });
    if (t !== privacyEpoch || job?.id !== project || !$('renderOut').open ||
        !$('locationSheet').open || document.hidden || !sameOutputScope(outputReview)) return;
    const box = $('locationRows');
    box.replaceChildren();
    const terms = {
      gps: 'GPS 定位',
      xmp: 'XMP',
      iptc: 'IPTC',
      text: '文本',
      description: '图片描述',
      comment: '备注',
      thumbnail: '内嵌缩图',
      photoshop: 'Photoshop 字段',
    };
    let uncertain = 0,
      sensitive = 0;
    for (const row of result.rows) {
      if (row.unknown) ++uncertain;
      else if (row.hints.length) ++sensitive;
      else continue;
      const hint = row.unknown
        ? row.reason === 'raw'
          ? 'RAW 元数据未核实'
          : '暂时无法读取'
        : row.hints.map((k) => terms[k]).join('、');
      const line = node('div', null, 'pcRow');
      line.append(node('span',job.rows[row.i].name + ' · ' + hint));
      if (!row.unknown) {
        const reveal = button('本机显示详情', () => revealLocation(row.i, reveal));
        reveal.setAttribute('aria-label', '本机显示第 ' + (row.i+1) + ' 张的位置和描述');
        line.append(reveal);
      }
      box.append(line);
    }
    text(
      'locationNote',
      result.rows.length + ' 张 · 含需复核字段 ' + sensitive + ' 张 · 未核实 ' + uncertain + ' 张',
    );
  });
// The consent, the location check and the writer must refer to one ordered batch.
function sameOutputScope(review) {
  const selected = [...chosen];
  if (
    review &&
    review.id === job?.id &&
    review.revision === job.revision &&
    review.order === job.itemOrder &&
    review.indices.length === selected.length &&
    review.indices.every((i, k) => selected[k] === i)
  )
    return true;
  return false;
}
function validOutputReview() {
  if (sameOutputScope(outputReview)) return true;
  $('retouchGo').hidden=true;
  text('destination', '项目或选区已变。请关闭并重新打开输出设置，核对照片后再试。');
  $('writeOut').disabled = true;
  return false;
}
// Only retain the last two-step handoff in this page. No transcript, file paths or GPS consent.
let lastHandoff = null;
function showHandoff(step) {
  const el = $(step ? 'outputReceipt' : 'stepReceipt');
  const item = step || lastHandoff;
  el.hidden = !item || !sameOutputScope(item);
  if (el.hidden) return;
  const first = item.changed ? '已应用调色' : '调色未变';
  const next = {
    ready: '未输出',
    pending: '正在输出 · 请等待写入完成',
    uncertain: '输出结果待确认 · 请先检查输出目录',
    both: '已输出两套 · 待核对成品',
    single: '已输出一套 · 待核对成品',
  };
  text(
    step ? 'outputReceipt' : 'stepSummary',
    item.indices.length + ' 张 · ' + first + '  /  ' + next[item.status],
  );
  if (!step) $('resumeOutput').hidden = item.status !== 'ready';
}
$('resumeOutput').onclick = () => {
  const item = lastHandoff;
  if (!item || item.status !== 'ready' || running || saving || writingOutput || !sameOutputScope(item)) {
    $('stepReceipt').hidden = true;
    text('answer', '当前项目或选区已变，请重新预览。');
    return;
  }
  stopVoice();
  $('copilot').close();
  openOutput(item.sizes, item);
};
$('renderOut').addEventListener('cancel', (event) => {
  if (writingOutput) event.preventDefault();
});
function outputKey(review) {
  return 'pixcull.unconfirmed.' + review.id + '.' + review.revision;
}
function retryOutputLabel() {
  const uncertain = !!outputReview?.attempt;
  $('outputRetry').hidden = !uncertain;
  text('writeOut', uncertain ? '核对并重试' : '输出副本');
}
$('outputAgain').onclick = () => {
  if (writingOutput || !outputReview?.attempt ||
      !confirm('将保留所有已有成品，下一次输出会另存一份。确定继续？')) return;
  storage(outputKey(outputReview), '');
  outputReview.attempt = null;
  retryOutputLabel();
  $('writeOut').focus();
};
function openOutput(sizes = null, handoff = null) {
  $('outputReceipt').hidden = true;
  if (handoff) showHandoff(handoff);
  outputReview = {
    id: job.id,
    revision: job.revision,
    order: job.itemOrder,
    indices: [...chosen],
    handoff,
    restoreSizes: sizes ? [$('customSide').value, $('secondSide').value] : null,
  };
  outputReview.attempt = storage(outputKey(outputReview));
  retryOutputLabel();
  if (sizes) {
    $('customSide').value = sizes[0];
    $('secondSide').value = sizes[1] || '';
  }
  $('writeOut').disabled = writingOutput;
  $('variantPaths').hidden = true;
  updateOutput();
  $('retouchGo').hidden=true;
  text('destination', '将输出 ' + chosen.size + ' 张');
  $('lastBatch').hidden = !activeBatch();
  $('renderOut').showModal();
}
$('exportEdit').onclick = () => openOutput();
$('writeOut').onclick = () =>
  safe(async () => {
    if (writingOutput || !validOutputReview()) return;
    const review = outputReview;
    if (
      $('format').value === 'JPEG' &&
      $('keepGPS').checked &&
      !confirm('本次 JPEG 将保留原片中可读取的 GPS 信息。确认用于允许查看位置的场景？')
    )
      return;
    const b = $('writeOut');
    b.disabled = writingOutput = true;
    const controls = all('#renderOut input, #renderOut select, #renderOut [data-close], #lastBatch, #retouchGo, #outputAgain');
    try {
      const second = $('secondSide');
      const side = +($('customSide').value || $('side').value);
      if (![second, $('customSide'), $('jpegQuality')].every((el) => el.reportValidity())) return;
      if (second.value && +second.value === side) throw Error('两套长边上限需不同');
      if ([...chosen].some((i) => editDrafts.has(draftKey(i))))
        throw Error('选区有未应用的预览，请先应用配方或同步，再输出副本');
      const project = job.id,
        revision = job.revision;
      if (review.handoff) {
        review.handoff.status = 'pending';
        showHandoff(review.handoff);
      } else if (sameOutputScope(lastHandoff)) lastHandoff = null;
      // Keep only an opaque attempt number, never filenames, parameters or photos.
      review.attempt ||= Array.from(crypto.getRandomValues(new Uint8Array(16)),
        v => v.toString(16).padStart(2, '0')).join('');
      storage(outputKey(review), review.attempt);
      const pending = api('export', {
        outputAttempt: review.attempt,
        indices: review.indices,
        kind: $('format').value,
        side,
        ...(second.value ? { secondSide: +second.value } : {}),
        output: {
          space: $('spaceOut').value,
          quality: +$('jpegQuality').value,
          ...($('wildPolicy').value === 'off' ? {} : {wildlife: $('wildPolicy').value}),
          watermark: $('wildPolicy').value === 'off' ? $('credit').value : '',
          location: $('format').value === 'JPEG' && $('keepGPS').checked ? 'gps' : 'strip',
        },
      });
      controls.forEach((el) => (el.disabled = true));
      text('writeOut', '正在输出…');
      const total = review.indices.length * (second.value ? 2 : 1);
      if (total >= 8) {
        text('destination', '正在逐张处理 ' + total + ' 份副本。资源紧张时会减速，全部完成后再交付。');
      }
      const res = await pending;
      if (!res.warning) {
        if (storage(outputKey(review)) === review.attempt) storage(outputKey(review), '');
        review.attempt = null;
      }
      if (review.handoff) {
        review.handoff.status = res.variants?.length === 2 ? 'both' : 'single';
        showHandoff(review.handoff);
      }
      if (job?.id !== project || revision !== job.revision) return;
      job.recentExport = res.recentExport;
      if (outputReview !== review) return;
      review.restoreSizes = null;
      $('lastBatch').hidden = !activeBatch();
      if (!$('renderOut').open) return;
      lastStudioOutput = {
        id: job.id,
        revision: job.revision,
        batch: res.recentExport?.batch,
        variant: 0,
        originals: res.originals,
        directory: res.directory,
        names: new Set(Object.keys(res.mapping)),
      };
      checkedStudioOutput = null;
      text('destination', '已输出 ' + Object.keys(res.mapping).length + ' 张 · ' + res.directory);
      const paths = $('variantPaths');
      paths.hidden = !res.variants;
      if (res.variants) {
        text('destination', '已输出两套 · 每套 ' + Object.keys(res.mapping).length + ' 张');
        paths.replaceChildren(...res.variants.map((v) => node('p', v.side + ' px · ' + v.directory)));
        paths.append(node('small', '核对清单默认对应第一套。请逐套选择目录进行独立核对。'));
      }
      $('retouchGo').hidden=!activeBatch() || activeBatch().count>100;
      if (res.recovered) text('destination', '已恢复上次输出，未重复写入 · ' + $('destination').textContent);
      if (res.warning) text('destination', $('destination').textContent + ' · ' + res.warning);
      if (
        ['confirmed', 'cancelled', 'mapping', 'deliveryPath', 'originalPath'].some((id) =>
          $(id).value.trim(),
        )
      ) {
        text(
          'destination',
          $('destination').textContent + ' · 已保留原核对清单和路径，请手动切换成品目录',
        );
        return;
      }
      $('deliveryPath').value = res.directory;
      $('originalPath').value = res.originals;
      $('confirmed').value = Object.keys(res.mapping).join('\n');
      $('mapping').value = Object.entries(res.mapping)
        .map((a) => a.join('\t'))
        .join('\n');
      $('deliveryForm').oninput();
      text('checkSummary', '已预填输出清单，请以客户实际确认和取消记录为准。');
    } catch (error) {
      if (outputReview === review) text('destination', error.message || '请核对输出状态后重试。');
      throw error;
    } finally {
      if (review.handoff?.status === 'pending') {
        review.handoff.status = 'uncertain';
        showHandoff(review.handoff);
      }
      retryOutputLabel();
      controls.forEach((el) => (el.disabled = false));
      updateOutput();
      b.disabled = writingOutput = false;
    }
  });
$('startWork').onclick = () => $('drop').scrollIntoView({ behavior: 'smooth' });
function activeBatch() {
  return job && job.recentExport?.revision === job.revision ? job.recentExport : null;
}
function openProof() {
  const batch = activeBatch(),
    sizes = $('batchSizes');
  $('batchPicker').hidden = !batch;
  sizes.replaceChildren();
  if (batch) {
    text('batchTitle', '最近输出 · ' + batch.count + ' 张 · ' + batch.kind);
    text('batchHint', '选择要核对的尺寸。每套成品均需重新读取文件。');
    batch.sides.forEach((side, variant) => {
      const label = side === 65535 ? '原始尺寸' : side.toLocaleString('zh-CN') + ' px';
      const item = button(label, () => restoreBatch(item, batch, variant));
      item.setAttribute('aria-pressed', 'false');
      sizes.append(item);
    });
  }
  $('finished').showModal();
  $('deliveryBody').scrollTop = $('deliveryForm').scrollTop = 0;
}
async function restoreBatch(item, batch, variant) {
  const revision = checkRevision,
    project = job.id,
    buttons = all('#batchSizes button');
  buttons.forEach((b) => (b.disabled = true));
  try {
    const data = await api('restoreExport', { batch: batch.batch, variant });
    if (
      !$('finished').open ||
      !item.isConnected ||
      job?.id !== project ||
      revision !== checkRevision ||
      activeBatch()?.batch !== batch.batch
    )
      return;
    const folder = $('deliveryPath'),
      originals = $('originalPath');
    const same = folder.value === data.directory && originals.value === data.originals;
    if (
      !same &&
      (folder.value || originals.value) &&
      !confirm('切换到所选尺寸的原片与成品目录？已填写的名单、取消记录和映射会保留，需重新核对。')
    )
      return;
    const empty = ['confirmed', 'cancelled', 'mapping'].every((id) => !$(id).value.trim());
    if (empty) {
      $('confirmed').value = Object.keys(data.mapping).join('\n');
      $('mapping').value = Object.entries(data.mapping)
        .map((pair) => pair.join('\t'))
        .join('\n');
    }
    if (!$('deliveryName').value.trim())
      $('deliveryName').value = job.title + ' · ' + batch.batch.slice(0, 8);
    folder.value = data.directory;
    originals.value = data.originals;
    lastStudioOutput = {
      id: project,
      revision: batch.revision,
      batch: batch.batch,
      variant,
      originals: data.originals,
      directory: data.directory,
      names: new Set(Object.keys(data.mapping)),
    };
    checkedStudioOutput = null;
    $('deliveryForm').oninput();
    buttons.forEach((b) => b.setAttribute('aria-pressed', String(item === b)));
    text(
      'batchHint',
      empty
        ? '已载入输出清单。请按客户确认和取消记录调整后核对。'
        : '已保留现有名单和映射。请检查与本批次是否一致。',
    );
  } catch (err) {
    if (item.isConnected) text('batchHint', err.message || '无法恢复，请手动核对。');
  } finally {
    buttons.forEach((b) => (b.disabled = false));
  }
}
$('lastBatch').onclick = () => {
  $('renderOut').close();
  openProof();
};
$('verifyDelivery').onclick = $('openDelivery').onclick = openProof;
for (const [id, title] of Object.entries({
  confirmed: '确认名单',
  cancelled: '取消记录',
  mapping: '原片与成品映射',
})) {
  const label = node('div', null, 'listField'),
    file = node('input'),
    area = node('textarea');
  area.id = id;
  area.placeholder = id === 'mapping' ? '相机A/001.CR3 → 成品/001.jpg' : '每行一个文件名';
  file.type = 'file';
  file.accept = '.txt,.csv,.tsv';
  file.setAttribute('aria-label', '导入' + title);
  file.onchange = () =>
    safe(async () => {
      const f = file.files[0];
      if (!f) return;
      if (f.size > 4 * 1024 ** 2) throw Error('名单过大');
      area.value = await f.text();
      $('deliveryForm').oninput();
      $('saveCheck').disabled = true;
    });
  const caption = node('label', title);
  caption.htmlFor = id;
  const trigger = button('导入文件', () => file.click());
  file.hidden = true;
  label.append(caption, trigger, file, area);
  $('lists').append(label);
}
function lines(id) {
  return $(id)
    .value.split(/\r?\n/)
    .map((v) => v.trim())
    .filter(Boolean);
}
let checkRevision = 0,
  lastStudioOutput = null,
  checkedStudioOutput = null;
$('deliveryForm').oninput = (event) => {
  if (['originalPath', 'deliveryPath'].includes(event?.target?.id)) {
    all('#batchSizes button').forEach((b) => b.setAttribute('aria-pressed', 'false'));
    text('batchHint', '目录已编辑，请确认核对范围。');
  }
  ++checkRevision;
  $('saveCheck').disabled = true;
  text('checkSummary', '');
  $('proofBlank').hidden = false;
  $('matches').replaceChildren();
  $('riskTabs').replaceChildren();
};
$('deliveryForm').onsubmit = (e) => {
  e.preventDefault();
  runProof();
};
function runProof(approve) {
  safe(async () => {
    $('saveCheck').disabled = true;
    checkedStudioOutput = null;
    $('proofBlank').hidden = true;
    $('matches').replaceChildren();
    $('riskTabs').replaceChildren();
    text('checkSummary', '正在读取原片和成品，请稍候…');
    const revision = ++checkRevision;
    const outputAtStart = lastStudioOutput;
    const report = await api('delivery', {
      version: +$('releaseNumber').value,
      project: $('deliveryName').value,
      folder: $('deliveryPath').value,
      originals: $('originalPath').value,
      approve,
      confirmed: lines('confirmed'),
      cancelled: lines('cancelled'),
      mapping: lines('mapping').map((s) => s.split(/\s*(?:→|=>|\t|,)\s*/)),
    }).catch((err) => {
      if (revision === checkRevision) text('checkSummary', '核对未完成 · ' + err.message);
      throw err;
    });
    if (revision !== checkRevision) return;
    if (
      outputAtStart &&
      outputAtStart === lastStudioOutput &&
      outputAtStart.directory === $('deliveryPath').value &&
      outputAtStart.originals === $('originalPath').value
    ) {
      checkedStudioOutput = {
        revision,
        output: outputAtStart,
        results: new Map(report.rows.map((row) => [row.original, row.status])),
      };
    }
    const labels = {
      identical: '原样副本',
      rendered: '输出记录一致',
      reviewed: '人工已核',
      review: '需人工比对',
      wrong: '错片',
      stale: '版本或内容已变',
      source_missing: '原片缺失',
      suspect_cancelled: '疑似取消片',
      missing: '缺片',
      cancelled: '已取消',
      cancelled_present: '取消后仍在',
      unreadable: '成品无法打开',
      ambiguous: '映射冲突',
      extra: '清单外',
      matched: '文件名匹配',
    };
    text(
      'checkSummary',
      (report.imported ? '已登记' : '重复核对') +
        ' · 第 ' +
        report.version +
        ' 版 · ' +
        report.issues +
        ' 项待处理。' +
        (report.content
          ? report.ready
            ? '本次核对通过 · 不自动发送'
            : '请处理风险并重新核对'
          : '仅核对文件名，内容需人工确认。'),
    );
    const panel = $('matches'),
      tabs = $('riskTabs');
    const risk = (r) =>
      !['matched', 'rendered', 'identical', 'cancelled', 'reviewed'].includes(r.status);
    function show(test) {
      panel.replaceChildren();
      const rows = report.rows.filter(test);
      let offset = 0;
      function more() {
        const part = rows.slice(offset, offset + 80);
        offset += part.length;
        for (const r of part) {
          const box = node('section');
          box.dataset.risk = String(risk(r));
          const line = node('div', null, 'reviewLine');
          const badge = node('p', labels[r.status]);
          line.replaceChildren(
            badge,
            node(
              'span',
              (r.changed ? '变更 · ' : '') +
                (r.original || '未登记') +
                ' → ' +
                (r.found.join(' / ') || r.expected),
            ),
          );
          box.append(line);
          if (r.suggestions?.length)
            box.append(node('small', '候选关联（请核实） ' + r.suggestions.join(' / ')));
          if (report.content && (r.sourceDigest || r.outputDigest)) {
            const btn = button('查看三联', async () => {
              if (revision !== checkRevision || btn.disabled) return;
              if (btn.getAttribute('aria-expanded') === 'true') {
                box.querySelector('.proofDetail')?.remove();
                btn.setAttribute('aria-expanded', 'false');
                btn.textContent = '查看三联';
                return;
              }
              const detail = node('div', null, 'proofDetail');
              const compare = node('div', null, 'proofGrid');
              async function picture(folder, name, digest, label = '疑似关联') {
                const side = node('div', label + ' · ' + (name || '缺失'));
                if (digest) {
                  side.title = 'SHA-256 ' + digest;
                  side.append(node('small', ' · ' + digest.slice(0, 10)));
                }
                if (!digest) return side;
                const response = await fetch('/studio/proof', {
                  method: 'POST',
                  headers: { 'Content-Type': 'application/json', 'X-PixCull-Studio': '1' },
                  body: JSON.stringify({ folder, name, digest }),
                });
                if (!response.ok) throw Error((await response.json()).error);
                const im = node('img'),
                  url = URL.createObjectURL(await response.blob());
                try {
                  im.src = url;
                  im.alt = name;
                  await im.decode();
                  side.prepend(im);
                } catch {
                  throw Error('比对图无法显示，请重新核对文件');
                } finally {
                  URL.revokeObjectURL(url);
                }
                return side;
              }
              btn.disabled = true;
              btn.textContent = '读取中…';
              try {
                compare.append(
                  await picture($('originalPath').value, r.original, r.sourceDigest, '原片'),
                  node('b', '客户清单 · 第 ' + report.version + ' 版 · ' + r.decision),
                  await picture($('deliveryPath').value, r.found[0], r.outputDigest, '成品'),
                );
                if (revision !== checkRevision) return;
                if (r.candidateDigests)
                  for (const [n, d] of Object.entries(r.candidateDigests)) {
                    compare.append(await picture($('deliveryPath').value, n, d));
                  }
                if (revision !== checkRevision || !btn.isConnected) return;
                detail.append(compare);
                btn.setAttribute('aria-expanded', 'true');
                if (r.status === 'suspect_cancelled')
                  detail.append(
                    button('已核实候选均非取消片', () => {
                      if (revision === checkRevision) runProof(r.reviewId);
                    }),
                  );
                if (r.status === 'review')
                  detail.append(
                    button('我已比对，确认对应', () => {
                      if (revision === checkRevision) runProof(r.reviewId);
                    }),
                  );
                box.append(detail);
              } finally {
                btn.disabled = false;
                btn.textContent = btn.getAttribute('aria-expanded') === 'true' ? '收起三联' : '查看三联';
              }
            });
            btn.setAttribute('aria-expanded', 'false');
            line.append(btn);
          }
          panel.append(box);
        }
        if (offset < rows.length) {
          const next = button('继续显示', () => {
            next.remove();
            more();
          });
          panel.append(next);
        }
      }
      more();
    }
    tabs.replaceChildren();
    function tab(title, test) {
      const b = button(title, () => {
        for (const other of tabs.children) press(other, other === b);
        show(test);
        if (!panel.childElementCount) panel.append(node('p', '没有符合条件的文件。'));
      });
      tabs.append(b);
      return b;
    }
    const allFiles = tab('全部 ' + report.rows.length, () => true);
    const risks = report.rows.filter(risk);
    const review = risks.length ? tab('待处理 ' + risks.length, risk) : allFiles;
    if (report.rows.some((r) => r.changed)) tab('有变更', (r) => r.changed);
    for (const key of new Set(risks.map((r) => r.status)))
      tab(labels[key] + ' ' + risks.filter((r) => r.status === key).length, (r) => r.status === key);
    review.click();
    if ($('finished').open) {
      $('proofResults').scrollTop = 0;
      $('proofResults').focus({ preventScroll: true });
      if (getComputedStyle($('deliveryBody')).display === 'block') {
        $('proofResults').scrollIntoView({ block: 'start' });
      } else if (activeBatch()) {
        $('deliveryForm').scrollTop = 0;
      }
    }
    $('saveCheck').disabled = false;
    $('saveCheck').onclick = () => download(report, 'pixcull-delivery');
  });
}

const samples = [
  '找出闭眼或过曝的照片',
  '婚礼精选 9 张',
  '暖一点、导出两套尺寸',
  '把选中照片调亮 0.3 档',
  '只看未标记',
  'Show blurry photos',
  '白黒にする',
];
function assistant() {
  interrupt();
  $('voiceNotice').hidden = true;
  const comparing = $('compare').open;
  const hints = comparing
    ? ['左边这张', '右边这张', '两张都留', '一起放大看眼睛', '换成右边的会漏什么']
    : samples;
  $('examples').replaceChildren(
    ...hints.map((s) =>
      button(s, () => {
        if (voiceSession?.processor && !voiceSession.paused) pauseInput(voiceSession, true);
        voiceDraft = false;
        $('promptText').value = s;
        routeScope();
        return interpret();
      }),
    ),
  );
  text(
    'actionScope',
    comparing
      ? '正在比片 · ' + pairIndices.length + ' 张'
      : job
        ? '当前选中 ' + chosen.size + ' 张'
        : '尚未打开项目',
  );
  $('promptText').value = '';
  voiceDraft = false;
  text('answer', '');
  text('listening', '');
  $('execute').disabled = true;
  // Lay out the pending job before the dialog chooses its initial scroll and focus.
  refreshAssistantProgress('', true);
  if (comparing) $('stepReceipt').hidden = true;
  else showHandoff();
  $('compoundDesk').hidden=!job||comparing;
  $('compoundDesk').open=false;
  $('copilot').showModal();
  refreshRoute();
  if ($('audioOptions').open) checkSpeechLanguages();
  $('promptText').focus();
}
$('openCopilot').onclick = $('askPhoto').onclick = $('pairAsk').onclick = assistant;
$('promptText').oninput = () => {
  $('voiceNotice').hidden = true;
  if (voiceSession?.processor && !voiceSession.paused) pauseInput(voiceSession, true);
  if (!$('promptText').value) voiceDraft = false;
  routeScope();
  interrupt();
  $('execute').disabled = true;
  text('answer', '');
};
const assistantFilters = {
  eyes: [/闭眼|closed eyes|blink|目を閉じ|目つぶり/, 'closed eyes', '目つぶり'],
  blur: [/模糊|失焦|blur|out.of.focus|ピンぼけ|ピンボケ/, 'blur', 'ピンぼけ'],
  over: [/过曝|overexpos|白飛び/, 'overexposure', '白飛び'],
  under: [/欠曝|underexpos|黒つぶれ/, 'underexposure', '黒つぶれ'],
  untagged: [/无标签|未标记|untagged|未設定/, 'untagged', '未設定'],
  edited: [/已精修|\bedited\b|編集済み/, 'edited', '編集済み'],
  duplicate: [/重复|duplicate|重複/, 'duplicates', '重複'],
  selected: [/精选|\bpicks\b|厳選/, 'picks', '厳選'],
  all: [/全部|show all|すべて/, 'all', 'すべて'],
};
function assistantText(raw) {
  const s = raw.normalize('NFKC').trim().toLowerCase();
  if (
    !s ||
    s.length > 360 ||
    /[/\\@#<>_\x00-\x1f]|https?:|sk-|[.][a-z][a-z0-9]{1,8}\b|\bid\b|编号|文件名|上一批|刚才|那张|他们|那几|それ|あれ|\b(?:those|them|that one|it)\b|删除|移除|发送|上传|外发|发给|覆盖|delete|erase|send|upload|remove|overwrite|削除|送信/.test(
      s,
    )
  )
    throw Error('请明确选择当前照片或选区。不能按文件名、外部编号或不明确的指代执行。');
  return normalizePhotoCounts(s);
}
function intent(input) {
  const quick = studioPhrase(input);
  if (quick) return quick;
  const s = assistantText(input);
  const grouped = job && groupShortlist(s.replace(/[。.!！?？]$/, '').trim());
  if (grouped) return grouped;
  if (
    /上一组|下一组|当前组|本组|这组|那组|上组|下组|\b(?:previous|next|this|current|last|that) group\b|グループ/.test(
      s,
    )
  )
    throw Error('请明确分组和筛选条件，例如“只选上一组里没有闭眼的三张”。');
  if (
    /上一张|下一张|上1张|下1张|前一张|前1张|第\d+张|左边|右边|上张|下张|未选中|(?:前|次|左|右)の写真|\b(?:previous|next|last|left|right|first|second|third|unselected)\b|参考图|参考照片|\breference\b|参照写真|基準写真/.test(
      s,
    )
  )
    throw Error('请明确使用当前照片还是选中照片，不能自动推断参考图。');
  const refuse = () => {
    throw Error('请拆成单步，明确筛选条件、数量或目标照片后再预览。');
  };
  const negative =
    /不要|不准|不能|不许|勿|不再|不需要|不应该|不导出|不调亮|不调暗|不显示|不过曝|不闭眼|不模糊|没有|无闭眼|无过曝|无欠曝|无模糊|无失焦|排除|除了|不是|不选|别|不含|不想|无需|不用|取消|without|exclude|except|\bnot\b|n't\b|\bno\b|以外|しない|除く|除外|ない/.test(
      s,
    );
  const keys = Object.keys(assistantFilters).filter((k) => assistantFilters[k][0].test(s));
  if (keys.length > 1 && keys.includes('all')) keys.splice(keys.indexOf('all'), 1);
  const quantities = s.match(/\d+(?:\.\d+)?/g) || [];
  const qty =
    /(?:挑|选|pick\b|select\b|選)/.test(s) &&
    (s.match(/(\d+)\s*(?:张|枚|photos?)/) || s.match(/(?:pick|select|精选|挑选?|选出)\s*(\d+)/));
  const brighten = /调亮|提亮|brighten|明るく/.test(s),
    darken = /调暗|压暗|darken|暗く/.test(s);
  const warm = /暖|warmer|warm up|暖かく/.test(s),
    cool = /冷|cooler|寒色/.test(s);
  const mono = /黑白|白黒|monochrome|black and white/.test(s);
  const edit = brighten || darken || warm || cool || mono;
  const output = /输出|导出|export|書き出/.test(s);
  const compare = /并排|比片|\bcompare\b|比較/.test(s);
  const verify = /核对成品|成品核对|verify delivery|納品確認/.test(s);
  const undo = /撤销|undo|元に戻す/.test(s);
  if (
    /下午|上午|昨天|明天|晚上|相机|\bcamera\b|\b(?:morning|afternoon|yesterday|tomorrow|before|after)\b|\d+点|\d+時|午前|午後|昨日|カメラ|\d+号机|\d+号機/.test(
      s,
    )
  )
    refuse();
  if (job && edit && output) {
    const plan = twoSizePlan(s.replace(/[。.!！?？]$/, '').trim());
    if (plan) return plan;
  }
  if ([!!qty, edit, output, compare, verify, undo].filter(Boolean).length > 1 || /[-+]\s*\d/.test(s))
    refuse();
  if (
    (qty || edit || output || compare || verify || undo) &&
    (negative || keys.some((k) => !(qty && k === 'selected')))
  )
    refuse();
  if (verify && !quantities.length) {
    // A delivery keyword can survive when another speaker masks the rest of
    // a sentence. Never discard a qualifier or a second operation in speech.
    if (voiceDraft &&
        !/^(?:请)?(?:帮我)?(?:打开)?(?:核对成品|(?:独立)?成品核对)(?:界面)?$/.test(s) &&
        !/^(?:please )?verify delivery(?:,? please)?$/.test(s) &&
        !/^納品確認(?:を?(?:して(?:ください)?|お願いします|開いて(?:ください)?))?$/.test(s))
      refuse();
    return [['打开独立成品核对', 'Open delivery verification', '納品確認を開く'], openProof];
  }
  if (!job && !keys.length && !qty && !edit && !output && !compare && !undo && !verify) {
    if (negative || quantities.length) refuse();
    return null;
  }
  if (!job)
    return [
      ['请先导入照片或恢复项目，然后再下达指令。打开目录', 'Open a project first', 'プロジェクトを開く'],
      () => $('openFolder').click(),
    ];
  if (/^(撤销|undo|元に戻す)$/.test(s))
    return [['撤销上一步', 'Undo last action', '直前の操作を元に戻す'], () => mutate('undo')];
  if (compare) {
    if (quantities.length || visible.length < 2 || chosen.size > 4)
      throw Error('请选择 2–4 张照片或保留一张与相邻照片比对');
    const ids = pairSelection(),
      n = ids.length;
    return fieldReview(
      [n + ' 张并排查看', 'Compare ' + n + ' frames', n + ' 枚を比較'],
      () => syncPair(ids),
      frameTargets(ids, [
        '按此顺序比片 · 不改判片结果',
        'Compare in this order · No verdict changes',
        'この順で比較 · 判定は変更しません',
      ]),
    );
  }
  if (output) {
    if (/書き出(?:さず|さない|しない|すな|し禁止)|禁止|别再|别导出|不许|禁止输出/.test(s)) refuse();
    if (voiceDraft) verifySpokenOutput(s);
    if (!chosen.size) throw Error('请选择照片');
    const n = chosen.size;
    const pairSize = /两套|两种|two sizes|2サイズ|2\s*(?:套|种|sizes)|二種類/.test(s);
    const sizes = (s.replace(/2\s*(?:套|种|sizes|サイズ)/, '').match(/\d+/g) || []).map(Number);
    if (
      /\d\.\d|[×x]\s*\d|三套|三种|three sizes|水印|watermark|位置|gps|jpeg|png|tiff|p3|原图|原始尺寸/.test(
        s,
      ) ||
      sizes.length > 2 ||
      (pairSize && sizes.length === 1) ||
      sizes.some((n) => n < 64 || n > 65535) ||
      (sizes[0] && sizes[0] === sizes[1])
    )
      refuse();
    if (pairSize && !sizes.length) sizes.push(2048, 4096);
    const caps = sizes.length ? ' · ' + sizes.join(' + ') + ' px' : '';
    return [
      [
        '打开输出设置 · ' + n + ' 张' + caps + ' · 仅已应用配方',
        'Review export · ' + n + ' saved edits' + caps,
        '書き出し設定 · ' + n + ' 枚 · 適用済みのみ' + caps,
      ],
      () => openOutput(sizes.length ? sizes : null),
      { ...outputTargets(), settingsOnly: true },
    ];
  }
  if (qty) {
    // Complete revisions were parsed by studioPhrase. A broken-off correction
    // must not become a new plain shortlist of the number being rejected.
    if (voiceDraft && /不对|改[成为]|じゃなく|違う|instead|actually|\bno\b/.test(s)) refuse();
    const count = +qty[1];
    if (quantities.length !== 1 || quantities[0] !== qty[1] || count < 1 || count > job.total)
      throw Error('本项目共 ' + job.total + ' 张，请填写 1 到 ' + job.total + ' 之间的整数。');
    const scene =
      Object.keys(scenes).find((k) => s.includes(scenes[k]) || new RegExp('\\b' + k + '\\b').test(s)) ||
      (/結婚式/.test(s) ? 'wedding' : job.settings.scene);
    const review = fieldReview(
      [
        '打开' + scenes[scene] + '精选设置 · ' + count + ' 张，确认后再检测',
        'Review ' + scene + ' selection · ' + count + ' photos',
        '選定設定 · ' + scene + ' · ' + count + ' 枚',
      ],
      () => {
        if (job.task) throw Error('已有任务，先完成检测');
        settings();
        fill({ ...job.settings, scene, count, select: true });
      },
    );
    if (/^(?:(?:挑选?|选出?|精选)\s*\d+\s*张(?:照片)?|(?:pick|select)\s+\d+(?: photos?)?|\d+枚を選(?:んで|ぶ))[。.!！]?$/.test(s))
      review.plainCount = count;
    return review;
  }
  if (edit) {
    if (
      /如果|只要|当且|仅当|のみ|なら|\b(?:if|unless|when|only if)\b|所有|全选|全部|\ball\b|すべて/.test(
        s,
      )
    )
      refuse();
    if (
      (brighten && darken) ||
      (warm && cool) ||
      quantities.length > Number(brighten || darken) ||
      /\d\s*(?:张|枚|photos?)|[.]\d+\./.test(s)
    )
      refuse();
    const changes = {};
    if (brighten || darken) {
      if (voiceDraft) verifySpokenExposure(s);
      const amount = Number(quantities[0] ?? 0.3);
      if (
        !amount ||
        amount > 3 ||
        Math.abs(amount * 20 - Math.round(amount * 20)) > 1e-7 ||
        /(?:^|[^\d])\.\d/.test(s)
      )
        throw Error('曝光为 0.05 到 3 EV，步长 0.05');
      changes.exposure = darken ? -amount : amount;
    }
    if (warm || cool) changes.temperature = warm ? 15 : -15;
    if (mono) changes.saturation = -100;
    const batch = /选中|选区|\bselected\b|選択/.test(s),
      n = batch ? chosen.size : 1;
    if (batch && /当前|这张|\bcurrent\b|この写真|現在の写真/.test(s)) refuse();
    if (!visible.length || !n || !visible.includes(active) || (batch && !chosen.has(active)))
      throw Error('请明确选择照片和预览基准');
    const values = Object.entries(changes);
    const describe = (lang) =>
      values
        .map(
          ([k, v]) =>
            [editNames[k], k, { temperature: '色温度', exposure: '露光量', saturation: '彩度' }[k]][
              lang
            ] +
            ' ' +
            v,
        )
        .join(' / ');
    return [
      [
        '预览 ' + n + ' 张 · ' + describe(0) + (n > 1 ? ' · 当前图预览，批量请同步' : ' · 需应用'),
        'Preview ' + n + ' · ' + describe(1) + (n > 1 ? ' · Sync to apply' : ' · Apply to save'),
        'プレビュー ' + n + ' 枚 · ' + describe(2) + (n > 1 ? ' · 同期して反映' : ' · 要適用'),
      ],
      () => {
        if (!detail) switchView(true);
        recipe = { ...recipe, ...changes };
        drawRecipe();
        previewEdit();
        if (matchMedia('(max-width:960px)').matches) $('work').classList.add('show');
      },
      frameTargets(
        batch ? [active, ...[...chosen].filter((i) => i !== active)] : [active],
        n > 1
          ? [
              '首张为当前预览图 · 同步前可逐张核对',
              'First frame is the reference · Review before sync',
              '先頭が基準写真 · 同期前に確認',
            ]
          : [
              '当前照片 · ' + job.rows[active].name,
              'Current photo · ' + job.rows[active].name,
              '現在の写真 · ' + job.rows[active].name,
            ],
      ),
    ];
  }
  if (quantities.length || undo || verify) refuse();
  if (keys.length) {
    if (
      voiceDraft &&
      keys.length === 1 &&
      keys.includes('selected') &&
      s.includes('精选') &&
      !/^(?:(?:只看|显示|查看)已?)?精选(?:照片)?$/.test(s)
    )
      throw Error('请确认是查看“精选”还是“已精修”。');
    if (/仅选中|只在选中|within selected|from selected|選択中のみ/.test(s)) refuse();
    if (voiceDraft && /目つぶり|ピンぼけ|ピンボケ/.test(s) && /覗|のぞ/.test(s))
      throw Error('除外するか確認してください。「目つぶりを除く」のように指定できます。');
    const and = /同时|并且|且| and |かつ/.test(s),
      or = /或| or |または/.test(s);
    if ((and && or) || (keys.length > 1 && !and && !or)) refuse();
    if (
      negative &&
      (keys.length !== 1 ||
        !names[keys[0]] ||
        !/^(?:(?:只看|只显示|显示|请)?(?:不要|排除|不含|没有|无)(?:闭眼|模糊|失焦|过曝|欠曝)(?:的)?(?:照片)?|(?:show (?:photos )?)?(?:without|exclude) (?:closed eyes|blur|blurry photos|overexposure|underexposure)|(?:目つぶり|ピンぼけ|ピンボケ|白飛び|黒つぶれ)(?:(?:を除く|を除外|以外)(?:の写真)?|のない写真))[。.!！]?$/.test(
          s,
        ))
    )
      refuse();
    const key = negative
      ? 'clear:' + keys[0]
      : keys.length === 1
        ? keys[0]
        : (and ? 'and:' : 'or:') + keys.join(',');
    const ids = [];
    job.rows.forEach((row, i) => {
      if (match(row, key)) ids.push(i);
    });
    const n = ids.length;
    const label = (lang) =>
      keys
        .map((k) => (lang ? assistantFilters[k][lang] : facets[k] || '全部'))
        .join((and ? [' 且 ', ' and ', ' かつ '] : [' 或 ', ' or ', ' または '])[lang]);
    return fieldReview(
      [
        (negative ? '仅检测正常 · ' : '筛选 ') +
          label(0) +
          ' · ' +
          n +
          ' 张' +
          (negative ? ' · 不含未测或例外' : ''),
        (negative ? 'Tested clear only · ' : 'Filter · ') + label(1) + ' · ' + n,
        (negative ? '検査で正常のみ · ' : '絞り込み · ') + label(2) + ' · ' + n + ' 枚',
      ],
      () => changeFilter(key),
      n
        ? frameTargets(ids, [
            '匹配照片 · 仅切换筛选',
            'Matches · Changes the filter only',
            '該当写真 · 絞り込みのみ変更',
          ])
        : null,
    );
  }
  if (negative) refuse();
  return null;
}
let epoch = 0,
  provider = false,
  voiceSession;
let voiceDraft = false;
// Carry only the scope of a plain shortlist, never an old action, a number
// from a provisional caption, a scene override or the text of a failed turn.
let countContext = null;
function activeCount() {
  return countContext && countContext.anchor === snapshot(countContext.manualEntry)
    ? countContext : null;
}
function resetCountRecovery() {
  countContext = null;
  $('countRecovery').hidden = true;
  $('recoveryCount').onfocus = null;
  $('recoveryCount').value = '';
  $('recoveryCount').removeAttribute('aria-invalid');
  $('previewCount').onclick = null;
  $('leaveCount').onclick = null;
  $('interpret').disabled = false;
  text('recoveryError', '');
}
function recoverCount(prior, conflict = false) {
  const input = $('recoveryCount');
  $('promptText').value = '';
  text('answer', '');
  const lang = prior.language === 'ja' ? 2 : prior.language === 'en' ? 1 : 0;
  const n = prior.count, range = '1–' + job.total;
  // A numeric draft has no positional target. Resizing for the on-screen
  // keyboard must not clear it. A successful preview takes a fresh full snapshot.
  countContext = { ...prior, anchor: snapshot(true), recovering: true, manualEntry: true };
  const request = epoch;
  const live = voiceSession && !voiceSession.paused;
  text('recoveryTitle', (conflict
    ? ['数量有冲突', 'Conflicting counts', '枚数が一致しません']
    : ['未能确认新数量', 'New count unclear', '新しい枚数を確認できません'])[lang]);
  const hint = (live) => [
    '已取消 ' + n + ' 张的预览。' + (live ? '请说“挑选…张照片”，或' : '请') + '输入新数量',
    'Preview for ' + n + ' cancelled. ' + (live ? 'Say “Make it … photos” or enter' : 'Enter') + ' a new count',
    n + ' 枚のプレビューを取り消しました。' + (live ? '「…枚にして」と話すか、' : '') + '新しい枚数を入力',
  ][lang] + ' (' + range + ')';
  // Do not keep prompting the same utterance over an unchanged background.
  const retryHint = [
    '数量仍未确认，已取消 ' + n + ' 张预览。点输入框暂停收音，直接输入新数量',
    'Still unclear. The ' + n + '-photo preview is cancelled. Tap the field to pause and type a new count',
    '枚数を確認できません。' + n + ' 枚のプレビューは取り消しました。入力欄を押して音声を一時停止し、枚数を入力',
  ][lang] + ' (' + range + ')';
  text('recoveryHint', live && prior.recovering ? retryHint : hint(live));
  input.onfocus = () => {
    const session = voiceSession;
    if (!session || session.paused || request !== epoch) return;
    session.reset();
    setInputPaused(session, true);
    text('listening', [
      '收音已暂停 · 手动输入不会启动检测',
      'Listening paused. Typing a count does not start analysis.',
      '音声入力を一時停止しました。枚数を入力しても解析は始まりません。',
    ][lang]);
    text('recoveryHint', hint(false));
  };
  text('previewCount', ['预览新数量', 'Preview count', '枚数を確認'][lang]);
  text('leaveCount', ['输入其他指令', 'Type another command', '別の指示を入力'][lang]);
  $('leaveCount').onclick = () => {
    if (request !== epoch || !activeCount()) return;
    // Retire the microphone and the old preview before restoring keyboard input.
    voiceToKeyboard([
      '已停止收音并取消预览。请输入新指令。',
      'Listening stopped. Preview cancelled. Type a new command.',
      '音声入力を停止し、プレビューを取り消しました。別の指示を入力してください。',
    ][lang]);
    $('promptText').select();
    $('promptText').scrollIntoView({ block: 'nearest' });
  };
  input.placeholder = range;
  $('interpret').disabled = true;
  $('countRecovery').hidden = false;
  $('previewCount').onclick = async () => {
    if (request !== epoch) return;
    if (!activeCount()) return invalidatePlan('项目或选区已变，请重新预览。');
    const raw = input.value.replace(/[０-９]/g, (c) => String(c.charCodeAt(0) - 65296)).trim();
    const count = Number(raw);
    if (!/^[1-9]\d*$/.test(raw) || !Number.isSafeInteger(count) || count > job.total) {
      input.setAttribute('aria-invalid', 'true');
      text('recoveryError', ['请输入整数', 'Enter a whole number', '整数で入力してください'][lang] + ' · ' + range);
      input.focus();
      $('countRecovery').scrollIntoView({ block: 'nearest' });
      return;
    }
    $('promptText').value = '挑 ' + count + ' 张';
    await interpret();
    if (!$('execute').disabled) $('interpret').focus();
  };
  if (!live) input.focus({ preventScroll: true });
  $('countRecovery').scrollIntoView({ block: 'nearest' });
}
$('recoveryCount').oninput = () => {
  $('recoveryCount').removeAttribute('aria-invalid');
  text('recoveryError', '');
};
$('recoveryCount').onkeydown = (e) => {
  if (e.key === 'Enter' && !e.isComposing) {
    e.preventDefault();
    $('previewCount').click();
  }
};
function retryCount(reason, nativeFailure = false) {
  const prior = activeCount();
  if (nativeFailure) failedRecognizer(reason);
  else voiceToKeyboard(reason);
  // A keyboard note predating the first spoken shortlist takes priority.
  if (prior && (!prior.keepDraft || !$('promptText').value)) recoverCount(prior);
}

function interrupt(keepPlayback = false, receipt = false) {
  resetSteps();
  ++epoch;
  resetCountRecovery();
  endPlanCheck(planCheck, true);
  endSpeechRequest(voiceSession, true, receipt);
  $('planCard').hidden = true;
  $('countChoices').hidden = true;
  $('countChoices').replaceChildren();
  $('planTargets').hidden = true;
  $('planTargets').replaceChildren();
  $('reloadPlan').hidden = true;
  $('planLanguage').onchange = null;
  $('execute').onclick = null;
  text('interpret', '预览操作');
  text('execute', '确认执行');
  $('execute').disabled = true;
  $('readPlan').disabled = true;
  text('partialSpeech', '');
  if (!keepPlayback) stopPlayback();
}
function snapshot(numericDraft = false) {
  return JSON.stringify([
    job?.id,
    job?.revision,
    active,
    [...chosen],
    filter,
    detail,
    job?.task,
    planScopeSnapshot(),
    job ? [viewport.scrollTop, viewport.scrollLeft, stage.scrollTop, stage.scrollLeft,
      stage.classList.contains('zoom'),
      ...(numericDraft ? [] : [viewport.clientWidth, viewport.clientHeight])] : null,
    $('compare').open ? pairIndices : null,
    $('promptText').value,
  ]);
}
async function interpret(prior = null) {
  interrupt();
  $('voiceNotice').hidden = true;
  const field = voiceDraft && voiceSession?.field;
  const request = epoch;
  let state = snapshot();
  let prompt = voiceDraft ? spokenPrompt($('promptText').value) : $('promptText').value;
  text('answer', '解析中…');
  try {
    if (prior) {
      const s = prompt.toLowerCase();
      if (s.length > 360) return recoverCount(prior);
      const pair = countRevision(s);
      if (pair && (pair.from !== prior.count || pair.from === pair.to))
        return recoverCount(prior, true);
      const normalized = normalizePhotoCounts(s);
      const revised = normalized.match(/^改[成为]\s*(\d+)\s*张$/) || normalized.match(/^(\d+)枚にして$/);
      const english = s.match(/^make it ([a-z0-9 -]+?)(?: photos?)?$/);
      const n = revised ? Number(revised[1]) : english ? englishCount(english[1]) : null;
      if (n !== null) {
        prompt = $('promptText').value = '挑 ' + n + ' 张';
        state = snapshot();
      }
    }
    // Route multi-step photo commands locally before any single-intent or provider match.
    if (!prior && !field && !$('compare').open &&
        /[;；\n]|然后|再把|次に|その後|\bthen\b/i.test(prompt) &&
        /保留|待定|改动|修改|调亮|调暗|残す|残して|明るく|暗く|変更|\b(?:keep|maybe|brighten|darken|leave)\b/i.test(prompt)) {
      $('compoundDesk').open=true;
      $('splitCommand').click();
      $('compoundDesk').scrollIntoView({block:'start'});
      text('answer','');
      return;
    }
    const clarification = speechRepair(prompt) || countQuestion(prompt) || editScopeQuestion(prompt);
    if (clarification && field) return fieldHandoff();
    if (clarification) return showClarification(clarification, request, state);
    let translatedQuestion;
    let plan = $('compare').open ? comparePhrase(prompt) : intent(prompt),
      remote = false;
    if (field && !plan?.fieldReview && !plan?.[2]?.readOnly) return fieldHandoff();
    if (!plan && $('compare').open) throw Error('比片中可问左右图的依据、换片风险，或同时查看眼睛。');
    if (!plan && voiceDraft)
      throw Error('语音仅在本机解析。未识别此指令，请使用示例或清空后键入新指令。');
    if (!plan && routedHandle()) {
      const handle = routedHandle(), statementScope = routeKey();
      const session = [...modelSessions.values()].find((s) => s.handle === handle);
      const wait = session && remainingWait(session);
      if (wait)
        throw Error('本次未发送。个人模型限流中，' + wait + ' 秒后可重试。也可直接使用本机示例。');
      try {
        const { command, usage } = await api('translate', routeRequest(handle,prompt));
        if(usage && handle===routedHandle() && request===epoch)showMeter(usage);
        translatedQuestion = editScopeQuestion(command);
        if (!translatedQuestion) plan = intent(command);
        remote = true;
      } catch (err) {
        if (session) rememberWait(err, session);
        throw Error(err.message + ' · 本机规则仍可用，请试用下方示例。');
      } finally {
        const entry = [...modelSessions].find(([, s]) => s.handle === handle);
        if (entry) {
          const status = await api('modelSession', { handle, statement: true }).catch(() => null);
          if (modelSessions.get(entry[0]) === entry[1]) {
            if (status?.remaining) entry[1].remaining = status.remaining;
            else {
              clearTimeout(entry[1].timer);
              modelSessions.delete(entry[0]);
              if(status?.statement && request===epoch && $('copilot').open &&
                statementScope===routeKey() && !status.valid) {
                lastStatement={scope:statementScope, pool:status.statement};
                // An explicit route keeps its expired handle (local only).
                // The default provider, when exhausted, is cleared below.
              }
              api('forget', { handle }).catch(() => {});
              if (provider===handle)provider = false;
            }
            showProvider();
          }
        }
      }
    }
    if (request !== epoch) return;
    if (state !== snapshot()) return invalidatePlan('项目或选区已变，请重新预览。');
    if (translatedQuestion) return showClarification(translatedQuestion, request, state);
    if (!plan) throw Error('没有识别到可执行指令。请从示例开始。');
    const [translations, apply, targets] = plan;
    const render = () => {
      const lang = $('planLanguage').selectedIndex;
      drawPlanTargets(targets, lang);
      text('answer', translations[lang]);
      text(
        'planScope',
        (remote ? ['个人模型', 'Personal model', '個人モデル'] : ['本机解析', 'On device', 'ローカル'])[
          lang
        ] +
          ' · ' +
          (targets?.readOnly
            ? ['仅定位', 'View only', '位置確認のみ']
            : voiceDraft
              ? ['需手动确认', 'Manual confirmation', '手動確認が必要']
              : ['等待确认', 'Review first', '要確認'])[lang],
      );
      text('interpret', ['重新预览', 'Preview', '再確認'][lang]);
      text(
        'execute',
        (targets?.readOnly
          ? ['返回比片', 'Back to compare', '比較に戻る']
          : targets?.settingsOnly && voiceDraft
            ? ['核对输出设置', 'Review export', '書き出し設定']
            : ['确认执行', 'Confirm', '確認'])[lang],
      );
    };
    if (plan.plainCount && !remote && !field && !$('compare').open)
      countContext = { count: plan.plainCount, anchor: state, keepDraft: prior?.keepDraft };
    $('planCard').hidden = false;
    $('planLanguage').onchange = () => {
      if (planCheck) renderPlanCheck();
      stopPlayback();
      render();
      if (running) {
        const lang = $('planLanguage').selectedIndex;
        text(
          'planScope',
          [
            '仅预览 · 等待本次检测结束',
            'Preview only · Analysis in progress',
            'プレビューのみ · 解析中',
          ][lang],
        );
        text('execute', ['等待检测', 'Analyzing…', '解析中'][lang]);
        return;
      }
      if ($('execute').disabled)
        text('execute', ['核对中…', 'Checking…', '確認中…'][$('planLanguage').selectedIndex]);
    };
    render();
    $('readPlan').disabled = false;
    if (voiceSession && $('readVoice').checked && !plan.quiet) readLocalPlan();
    if (running) {
      $('execute').disabled = true;
      $('planLanguage').onchange();
      return;
    }
    $('execute').disabled = false;
    $('execute').onclick = () => safe(() => confirmPlan(request, state, apply, targets));
    $('execute').scrollIntoView({ block: 'nearest' });
  } catch (e) {
    if (request === epoch && field) return fieldHandoff();
    if (request === epoch && prior && snapshot() === state) return recoverCount(prior);
    if (request === epoch) text('answer', e.message);
  }
}
let preparingVoice = null,
  lastPreparation = null;
const preparedVoices = new Map();
function voiceLoadInfo(stats) {
  const panel = $('voiceLoadInfo'), parts = $('voiceLoadParts');
  panel.hidden = true;
  panel.open = false;
  parts.replaceChildren();
  text('voiceLoadTotal', '');
  if (!stats || !Number.isSafeInteger(stats.totalMs) || stats.totalMs < 0) return;
  const seconds = ms => ms < 10 ? '不到 0.01 秒' : (ms / 1000).toFixed(2) + ' 秒';
  text('voiceLoadTotal', (stats.cold ? '首次加载' : '复用已加载模型') + ' · ' + seconds(stats.totalMs));
  let rest = stats.totalMs;
  for (const [key, label] of [['startupMs','进程启动'], ['importsMs','载入识别库'], ['weightsMs','模型准备']]) {
    const ms = stats[key];
    if (!Number.isSafeInteger(ms) || ms < 0 || ms > rest || (!ms && key === 'startupMs')) continue;
    parts.append(node('dt', label), node('dd', seconds(ms)));
    rest -= ms;
  }
  if (rest > 0 || !parts.childElementCount)
    parts.append(node('dt', '其他准备时间'), node('dd', seconds(rest)));
  panel.hidden = false;
}
function prepareLabel() {
  if (preparingVoice) return;
  const loaded = preparedVoices.get($('speechLanguage').value);
  voiceLoadInfo(loaded?.timing);
  text('prepareVoice', loaded ? '重新检查' : '预加载模型');
  text(
    'prepareStatus',
    loaded
      ? loaded.streaming
        ? '已就绪 · 增量字幕，整句复核'
        : loaded.cpu
          ? '已就绪 · 本机 CPU 识别，响应可能较慢'
          : '已就绪 · 本机整句识别'
      : '首次使用可能较慢。可提前加载，不开启麦克风。',
  );
}
$('speechLanguage').onchange = () => {
  lastPreparation = null;
  prepareLabel();
  if (whisperAvailable) describeSpeechEngine();
  if (stopExamples.length !== 1) renderStopSetup();
};
function voiceTurnId() {
  return Array.from(crypto.getRandomValues(new Uint8Array(16)), (v) =>
    v.toString(16).padStart(2, '0'),
  ).join('');
}

function finishPreparation(request, status = '') {
  if (preparingVoice !== request) return;
  clearInterval(request.timer);
  clearTimeout(request.deadline);
  preparingVoice = null;
  $('prepareElapsed').hidden = true;
  $('prepareVoice').removeAttribute('aria-keyshortcuts');
  $('voicePreparation').removeAttribute('data-loading');
  updateAudioDesk();
  prepareLabel();
  if (status) {
    text('prepareVoice', '重试加载');
    text('prepareStatus', status);
  }
}
function cancelPreparation(expired = false) {
  const request = preparingVoice;
  if (!request) return;
  forgetNativePreparation(request.lang);
  finishPreparation(request, expired
    ? '本机加载超时，已停止等待。可以重试或改用文字。'
    : '已取消本次加载，仍可用文字操作。');
  request.controller.abort();
  api('voiceCancel', { voiceTurn: request.key }).catch(() => {
    if (preparingVoice || voiceSession || request !== lastPreparation || !$('copilot').open) return;
    text('prepareStatus', '已忽略本次结果。本机未确认停止，请稍后重试。');
  });
}
$('prepareVoice').onclick = async () => {
  if (preparingVoice) return cancelPreparation();
  if (voiceSession) return;
  const lang = $('speechLanguage').value;
  const request = { lang, key: voiceTurnId(), controller: new AbortController() };
  lastPreparation = preparingVoice = request;
  const started = performance.now();
  updateAudioDesk();
  voiceLoadInfo(null);
  $('voicePreparation').dataset.loading = 'true';
  $('prepareVoice').setAttribute('aria-keyshortcuts', 'Escape');
  text('prepareVoice', '取消加载');
  text('prepareStatus', '本机加载中，按 Esc 可取消。麦克风未开启。');
  $('prepareElapsed').hidden = false;
  text('prepareElapsed', '0 秒');
  request.timer = setInterval(
    () => text('prepareElapsed', Math.floor((performance.now() - started) / 1000) + ' 秒'),
    1000,
  );
  // Leave room above the native cold-load limit (50s), even when the
  // service never returns a response. Do not seal a newer preparation.
  const maxLoadMs = 55000;
  request.deadline = setTimeout(() => {
    if (request === preparingVoice) cancelPreparation(true);
  }, maxLoadMs);
  try {
    const response = await api('voicePrepare',
      { speechLanguage: lang, voiceTurn: request.key }, request.controller.signal);
    if (request !== preparingVoice) return;
    if (performance.now() - started >= maxLoadMs) return cancelPreparation(true);
    if (response.ready !== true) throw Error('模型尚未就绪');
    preparedVoices.set(lang, response);
    finishPreparation(request);
  } catch (err) {
    if (request !== preparingVoice) return;
    forgetNativePreparation(lang);
    const reason = String(err?.message);
    finishPreparation(request, reason.includes('CPU')
      ? '本机语音进程中断，重试将使用 CPU。仍可输入文字。'
      : reason.includes('使用中')
        ? '本机识别正在使用中，请稍后重试。'
        : '加载失败，请检查本机模型文件。仍可输入文字。');
  }
};
// A receipt covers the recognizer turn only. A decoder already in native
// code can still finish; neither a late result nor a retry may run a tool.
let cancelAttempt = 0;
function clearVoiceReceipt() {
  ++cancelAttempt;
  $('voiceRetryCancel').onclick = null;
  $('voiceRetryCancel').hidden = $('voiceReceipt').hidden = true;
  text('voiceReceiptLabel', '');
}
async function cancelRecognition(key) {
  clearVoiceReceipt();
  const ticket = cancelAttempt;
  const retry = $('voiceRetryCancel');
  $('voiceReceipt').hidden = false;
  text('voiceReceiptLabel', '已停止收音，正在确认本机识别状态…');
  const timeout = setTimeout(() => failed(), 1800);
  function failed() {
    if (ticket !== cancelAttempt) return;
    text('voiceReceiptLabel', '未收到本机识别回执。已忽略迟到的结果，可重试取消。');
    retry.hidden = false;
    retry.onclick = () => cancelRecognition(key);
  }
  try {
    const reply = await api('voiceCancel', {voiceTurn:key});
    if (ticket !== cancelAttempt) return;
    if (!reply?.cancelled || !['interrupted','sealed','closed'].includes(reply.disposition)) return failed();
    retry.hidden = true;
    retry.onclick = null;
    text('voiceReceiptLabel', reply.disposition === 'interrupted'
      ? '本机识别已取消，迟到的结果会被忽略。'
      : '本轮识别已关闭，不再接收结果。');
  } catch {
    failed();
  } finally {
    clearTimeout(timeout);
  }
}
function endSpeechRequest(session, cancel = true, receipt = false) {
  if (!session) return;
  const key = session.turnId;
  session.turnId = null;
  session.stopCue = null;
  clearTimeout(session.speechDeadline);
  session.speechDeadline = null;
  // Close both HTTP readers. The separate cancellation request must
  // still reach the recognizer even if the audio connection went away.
  session.transport?.abort();
  session.transport = null;
  clearInterval(session.waitTimer);
  session.waitTimer = null;
  session.waiting = null;
  session.releaseCheck?.(false);
  session.releaseCheck = null;
  $('voiceWait').hidden = true;
  if (key && cancel) {
    if (session.partial != null || key === session.submittedTurn)
      forgetNativePreparation(session.language);
    if (receipt && key === session.submittedTurn && $('copilot').open) void cancelRecognition(key);
    else api('voiceCancel', { voiceTurn: key }).catch(() => {});
  }
  session.submittedTurn = null;
}
// The two local requests may finish out of order, even after decoding
// completed in sequence. Only a live caption for this turn may release it.
function verifyLastCaption(session) {
  text('voiceWaitLabel', '正在核对停止指令');
  return new Promise((resolve) => {
    const release = (verified) => {
      clearTimeout(timer);
      if (session.releaseCheck === release) session.releaseCheck = null;
      resolve(verified);
    };
    const timer = setTimeout(() => release(false), 1500);
    session.releaseCheck = release;
  });
}
// Leave time for the 30s native decoder before the 60s turn lease ends.
const maxRecognitionMs = 45000;
function showSpeechWait(session) {
  const start = performance.now();
  const key = session.turnId;
  const expire = () => {
    if (voiceSession === session && session.turnId === key)
      retryCount(session.language === 'zh' && !preparedVoices.has('zh')
        ? '本机识别超时，已停止收音。这句话没有执行。可先在语音设置中加载本机模型，或改用文字。'
        : '本机识别超时，已停止收音。这句话没有执行，请重新说或改用文字。');
  };
  session.speechDeadline = setTimeout(expire, maxRecognitionMs);
  text('voiceWaitLabel', session.language === 'zh-fast' ? '中文快速识别中' : '本机识别中');
  $('voiceWait').hidden = false;
  $('voiceWait').scrollIntoView({ block: 'nearest' });
  text('voiceElapsed', '0 秒');
  session.waitTimer = setInterval(() => {
    const seconds = Math.floor((performance.now() - start) / 1000);
    text('voiceElapsed', seconds + ' 秒');
    if (seconds >= 30 && !session.releaseCheck) text('voiceWaitLabel', '等待本机响应 · 最长 45 秒');
    if (seconds === 3 && !session.field) text('listening', '说出新指令即可打断，上一句不会执行。');
  }, 1000);
  // A buffered response can beat a throttled timer after system sleep.
  return () => {
    if (performance.now() - start < maxRecognitionMs) return false;
    expire();
    return true;
  };
}
$('voiceKeyboard').onclick = () => {
  stopVoice('已停止收音，原来的文字仍可编辑。');
  $('promptText').focus();
};
function refreshAssistantProgress(result = '', opening = false) {
  const shown = opening || $('copilot').open;
  $('assistantProgress').hidden = !shown || !running || !job;
  if (!shown || !job) return;
  if (running) {
    const done = job.done || 0;
    const label = stopRequested ? '正在暂停' : preparingAnalysis ? '准备检测器' : '检测中';
    if ($('analysisState').textContent !== label) text('analysisState', label);
    text('analysisCount', done + ' / ' + job.total + ' 张');
    $('analysisMeter').max = job.total;
    $('analysisMeter').value = done;
    $('pauseFromAssistant').disabled = stopRequested;
    text('pauseFromAssistant', stopRequested ? '等待暂停' : '暂停检测');
    const hint = stopRequested ? '保留已测结果，未开始的照片会留到下次。'
      : preparingAnalysis ? '正在加载本机组件。可继续输入，暂停后会保留检测设置。'
        : '可以继续改口，检测结束后再确认。';
    if ($('analysisHint').textContent !== hint) text('analysisHint', hint);
  } else if (result) {
    const pending = $('promptText').value || !$('planCard').hidden || voiceSession?.turnId;
    interrupt();
    voiceSession?.reset?.();
    if (voiceSession && !voiceSession.paused) text('listening', readyToListen(voiceSession));
    if (pending || result !== '检测已结束')
      text('answer', result + (pending ? '，请按当前照片重新预览。' : '，可在图库中继续检测。'));
    if (stopRequested && document.activeElement === document.body)
      $('promptText').focus({ preventScroll: true });
  }
}
let playback = null,
  readCursor = null;
function showDuration(id, seconds) {
  const whole = Math.floor(seconds);
  const value =
    String(Math.floor(whole / 60)).padStart(2, '0') + ':' + String(whole % 60).padStart(2, '0');
  if ($(id).textContent !== value) {
    text(id, value);
    $(id).dateTime = 'PT' + whole + 'S';
  }
}
function updateTalkNote() {
  const active = !!voiceSession;
  $('talkMode').disabled = active;
  $('wholePhrase').disabled = active;
  text('talkLabel', $('talkMode').selectedOptions[0].textContent);
  text(
    'talkNote',
    $('talkMode').value === 'brake'
      ? '朗读中听到连续声音，立即停听并取消预览。无需说出特定口令，旁人讲话也会触发。设备未开启回声消除时，改为轮流说话。'
      : $('talkMode').value === 'field'
      ? '每句后暂停。可浏览、筛选、比片和设置精选数量。标记、修图和输出请用文字。'
      : active
        ? '停止语音后可更改对话方式。'
        : $('talkMode').value === 'turns'
          ? '朗读时暂停收音。等朗读结束，或先点“停止朗读”再说。'
          : '设备开启回声消除时，可说话打断朗读。有回声时建议轮流说话。',
  );
}
$('talkMode').onchange = () => {
  updateTalkNote();
  renderStopSetup();
};
// PermissionStatus is optional. Keep track.onended/onmute as the hardware fallback.
function watchMicrophone(revoke) {
  let closed=false, permission;
  function changed(){
    if(!closed && permission.state!=='granted') revoke();
  }
  (async()=>{
    try {
      const result=await navigator.permissions?.query?.({name:'microphone'});
      if(closed||!result)return;
      permission=result;
      permission.addEventListener('change',changed);
      if(permission.state==='denied')changed();
    }catch{} // Some engines expose only device events.
  })();
  return ()=>{closed=true;permission?.removeEventListener?.('change',changed);};
}
function renderAudioFence(){
  press($('audioFence'),audioSuspended);
  text('audioFence',audioSuspended?'解除发送暂停':'暂停音频发送');
  text('audioScope',audioSuspended?'本页助手和反馈收音均已锁定。解除后仍需手动开启。':
    '暂停后，本页助手和反馈查找都将停止收音与识别。');
}
$('audioFence').onclick=()=>{
  audioSuspended=!audioSuspended;
  try {
    if(audioSuspended)sessionStorage.setItem('pc.audioPaused','1');
    else sessionStorage.removeItem('pc.audioPaused');
  } catch {}
  if(audioSuspended){
    document.dispatchEvent(new Event('pc-audio-suspended'));
    stopVoice('音频发送已暂停。仍可输入文字。');
  }else{
    text('listening','已解除暂停。点击“开启语音”后才会收音。');
    updateAudioDesk();
  }
};
renderAudioFence();
function updateAudioDesk() {
  renderAudioFence();
  updateTalkNote();
  const capture=voiceSession;
  text('captureState',(audioSuspended?'收音已关闭 · 发送已暂停':capture?.muted?'输入设备静音':
    capture?.rearming?'正在恢复本机收音':capture?.paused?'本机收音已暂停':
    capture?.processor?'本机收音中':capture?'等待本机麦克风授权':'本机收音已关闭')+
    (audioSuspended?'\n':' · ')+'云端音频未启用');
  const session = voiceSession;
  $('audioActivity').hidden = !session && !playback;
  renderStopSetup();
  $('listenPause').hidden = !session || !!session.training;
  $('audioActivity').dataset.field = String(!!session?.field);
  if (session) $('voice').setAttribute('aria-keyshortcuts', 'Escape');
  else $('voice').removeAttribute('aria-keyshortcuts');
  $('listenPause').disabled = !session?.processor || !!session.muted || !!session.clockChange;
  $('inputDevice').disabled = $('listDevices').disabled =
    !!session && (!session.processor || session.training);
  $('voice').disabled = !!preparingVoice || audioSuspended;
  $('prepareVoice').disabled = !!session;
  $('speechLanguage').disabled = !!session || !whisperAvailable || !!preparingVoice;
  updateSwitch();
  $('stopRead').disabled = !playback;
  $('audioActivity').dataset.state = session?.paused ? 'paused' : session?.processor ? 'live' : 'idle';
  text(
    'echoState',
    !session?.processor
      ? playback
        ? '正在朗读'
        : '等待麦克风授权'
      : session.training
        ? session.training === 'control'
          ? '仅检查误停 · 不转写'
          : session.training === 'practice'
            ? '仅试说口令 · 不转写'
            : '仅录入口令 · 不转写'
        : session.rearming
          ? '正在恢复音频处理 · 麦克风仍静音'
        : session.muted
          ? '设备已静音 · 等待输入恢复'
          : session.field
            ? session.paused
              ? '现场单句 · 已暂停收音'
              : '现场单句 · 每次只听一句'
            : session.paused
              ? '收音已暂停 · 恢复需手动确认'
              : session.brake && session.echo
                ? '插话即停 · 朗读中只检测声音，不转写'
                : session.turnsOnly
                ? '轮流说话 · 朗读时暂停收音'
                : session.echo
                  ? '设备回声消除已开启 · 可说话打断'
                  : session.stopOnly
                    ? '朗读时只匹配停止口令 · 不转写'
                    : '设备未确认回声消除 · 朗读时暂停收音',
  );
}
function stopPlayback(finished = null, pause = false) {
  if (finished && playback !== finished) return;
  const current = playback;
  readCursor = pause && current ? { position: current.position, request: current.request } : null;
  text('readPlan', readCursor ? (readCursor.position ? '继续朗读' : '从头朗读') : '朗读');
  playback = null;
  if (current) {
    clearInterval(current.timer);
    if (!finished) window.speechSynthesis?.cancel();
    if (voiceSession && (!voiceSession.echo || voiceSession.brake)) {
      // Clear resampler history at the boundary. A tail of speaker audio
      // must never become the first samples of an instruction.
      if (voiceSession.brake) {
        voiceSession.reset?.();
        voiceSession.tailSilence = 0;
      }
      voiceSession.quietUntil = performance.now() + 250;
      if (!voiceSession.paused)
        text('listening', voiceSession.brake ? '等声音停下后继续收音' : readyToListen(voiceSession));
    }
  }
  updateAudioDesk();
}
function readLocalPlan() {
  const synthesis = window.speechSynthesis;
  const voice = synthesis
    ?.getVoices()
    .find((v) => v.localService && v.lang.startsWith($('planLanguage').value));
  if (!voice) {
    text('audioNote', '当前预览语言没有可用的本机声音，可继续阅读字幕。');
    $('audioOptions').open = true;
    return;
  }
  const startAt = readCursor?.request === epoch ? readCursor.position : 0;
  stopPlayback();
  const full = $('answer').textContent;
  const speech = new SpeechSynthesisUtterance(full.slice(startAt));
  speech.voice = voice;
  speech.lang = voice.lang;
  const current = (playback = { position: startAt, request: epoch });
  // Only a reported word boundary can be replayed reliably. Never guess from elapsed time.
  speech.onboundary = ({ charIndex }) => {
    const position = startAt + charIndex;
    if (
      playback === current &&
      Number.isInteger(charIndex) &&
      position > current.position &&
      position < full.length &&
      !/[\uDC00-\uDFFF]/.test(full[position])
    )
      current.position = position;
  };
  if (voiceSession?.brake && voiceSession.echo && !voiceSession.paused) {
    voiceSession.reset?.();
    text('listening', '正在朗读 · 插话仅停止，不执行指令');
  } else if (voiceSession && !voiceSession.paused && !voiceSession.echo) {
    voiceSession.reset?.();
    text('listening', voiceSession.stopOnly ? '正在朗读 · 仅听停止口令' : '正在朗读 · 收音暂时关闭');
  }
  showDuration('speechClock', 0);
  text('audioNote', '');
  updateAudioDesk();
  speech.onstart = () => {
    if (playback !== current || current.request!==epoch || current.timer) return;
    const start = performance.now();
    current.timer = setInterval(
      () => {if(playback===current)showDuration('speechClock', (performance.now() - start) / 1000);},
      250,
    );
  };
  speech.onend = speech.onerror = () => stopPlayback(current);
  try {
    synthesis.speak(speech);
  } catch {
    stopPlayback(current);
    text('audioNote', '本机声音不可用，请继续阅读字幕。');
  }
}
$('readPlan').onclick = readLocalPlan;
$('stopRead').onclick = () => stopPlayback(null, true);
$('readVoice').onchange = () => {
  if (!$('readVoice').checked) $('stopRead').click();
};
let whisperAvailable = false,
  languageRequest = 0;
function describeSpeechEngine() {
  const language = $('speechLanguage').value;
  text('speechNote', language === 'zh-fast'
    ? '本机 Whisper · 适合短指令。请核对张数和筛选条件，识别不准时切回中文。'
    : language === 'zh'
      ? '中文使用 Paraformer。想缩短启动等待可选「中文 · 快速」。'
      : '使用本机 Whisper。停止收音后可更改。');
}
async function checkSpeechLanguages() {
  const serial = ++languageRequest;
  const capabilities = await api('voiceLanguages').catch(() => null);
  if (serial !== languageRequest || !$('copilot').open || voiceSession) return;
  whisperAvailable = capabilities?.whisper === true;
  const select = $('speechLanguage');
  for (const entry of select.options) entry.disabled = entry.value !== 'zh' && !whisperAvailable;
  if (!whisperAvailable) select.value = 'zh';
  select.disabled = !whisperAvailable || !!preparingVoice;
  prepareLabel();
  if (whisperAvailable) describeSpeechEngine();
  else text('speechNote', capabilities
    ? '当前仅中文。快速与多语种识别需配置本机 MLX Whisper，仍可直接输入文字。'
    : '暂时无法检查多语种模型。重新展开此区域可重试。');
}
$('audioOptions').addEventListener('toggle', () => {
  if ($('audioOptions').open && !voiceSession) checkSpeechLanguages();
});
let deviceRequest = 0;
function updateSwitch() {
  const session = voiceSession;
  const pending = session?.processor && session.device !== $('inputDevice').value;
  $('switchOffer').hidden = !pending;
  if (!pending) return;
  text('switchInput', session.paused ? '停止并换设备' : '切换收音');
  text(
    'switchHint',
    session.paused
      ? '切换后保持关闭，需手动重新开启。'
      : '当前使用“' + session.label + '”。切换将丢弃这一句和预览。',
  );
}
$('inputDevice').onchange = updateSwitch;
$('switchInput').onclick = () => {
  const session = voiceSession;
  if (!session?.processor || session.device === $('inputDevice').value) return;
  const paused = session.paused;
  stopVoice(paused ? '已更换输入设备。请手动重新开启语音。' : '');
  if (!paused) $('voice').click();
  $('voice').focus({ preventScroll: true });
};
async function refreshVoiceDevices(automatic = false) {
  const request = ++deviceRequest;
  const session = voiceSession;
  let devices;
  try {
    devices = await navigator.mediaDevices.enumerateDevices();
  } catch {
    if (request === deviceRequest && $('copilot').open && !automatic)
      text('audioNote', '无法读取设备列表，请检查浏览器设置或改用文字。');
    return;
  }
  if (request !== deviceRequest || session !== voiceSession || !$('copilot').open) return;
  const inputs = devices.filter((m) => m.kind === 'audioinput' && m.deviceId);
  const select = $('inputDevice'),
    selected = select.value;
  const exists = (id) => inputs.some((m) => m.deviceId === id);
  if (session?.device && !exists(session.device)) {
    stopVoice('所选麦克风已断开。请选择设备后重新开启语音。');
  }
  select.replaceChildren(
    new Option('系统默认麦克风', ''),
    ...inputs.map((m, i) => new Option(m.label || '麦克风 ' + (i + 1), m.deviceId)),
  );
  if (exists(selected)) select.value = selected;
  else if (voiceSession && exists(voiceSession.device)) select.value = voiceSession.device;
  updateSwitch();
  if (!automatic)
    text(
      'audioNote',
      inputs.length
        ? '设备名称可能需要麦克风授权后才显示。'
        : '未读取到可选设备，仍可尝试系统默认麦克风。',
    );
}
$('listDevices').onclick = () => safe(() => refreshVoiceDevices());
navigator.mediaDevices?.addEventListener?.('devicechange', () => {
  if ($('copilot').open && voiceSession?.processor) safe(() => refreshVoiceDevices(true));
});
function setInputPaused(session, paused) {
  const ctx = session.context;
  const standby = session.field ? '再说一句' : '恢复收音';
  const tracks = session.stream.getAudioTracks();
  // Silence the input before touching the render clock. Never arm a track
  // until the current session's resume has actually completed.
  const transition = typeof ctx?.suspend === 'function' ? Symbol() : null;
  session.paused = paused || !!transition;
  session.rearming = !paused && !!transition;
  session.clockChange = transition;
  clearTimeout(session.clockTimer);
  for (const track of tracks) track.enabled = !session.paused;
  text('listenPause', session.rearming ? '正在恢复…' : paused ? standby : '暂停收音');
  updateAudioDesk();
  if (!transition) return;

  const current = () => voiceSession === session && session.clockChange === transition;
  const fail = () => {
    if (!current()) return;
    stopVoice((paused ? '无法暂停音频处理' : '无法恢复音频处理') + '，已关闭收音。可重新开启或使用文字。');
  };
  session.clockTimer = setTimeout(fail, 5000);
  // Call resume in the click handler to keep browser user activation.
  let change;
  try {
    change = paused ? ctx.suspend() : ctx.resume();
  } catch {
    queueMicrotask(fail);
    return;
  }
  Promise.resolve(change).then(() => {
    if (!current()) return;
    if ((ctx.state && ctx.state !== (paused ? 'suspended' : 'running')) ||
        (!paused && (document.hidden || audioSuspended ||
        session.muted || tracks.some(track => track.muted || track.readyState === 'ended'))))
      return fail();
    clearTimeout(session.clockTimer);
    session.rearming = false;
    if (!paused) {
      session.reset?.();
      for (const track of tracks) track.enabled = true;
      session.paused = false;
      text('listenPause', '暂停收音');
      text('listening', readyToListen(session));
    }
    session.clockChange = null;
    updateAudioDesk();
  }).catch(fail);
}
function pauseInput(session, paused, muted = false) {
  if (voiceSession !== session) return;
  if (session.training) return stopVoice('录入已中断。请在安静处重新录入。');
  interrupt(!session.field);
  if (!paused && session.field) restoreKeyboard(session);
  text('answer', '');
  session.muted = muted;
  reportVoiceIssue();
  session.reset?.();
  setInputPaused(session, paused);
  text(
    'listening',
    muted ? '输入设备已静音 · 等待设备恢复' : paused ? '收音暂停 · 未继续识别'
      : session.rearming ? '正在恢复收音…' : readyToListen(session),
  );
}
$('listenPause').onclick = () => {
  const session = voiceSession;
  if (session?.processor && !session.muted && !session.clockChange) pauseInput(session, !session.paused);
};
// ASR accepts exactly 16 kHz mono. Carry fractional weights across callbacks,
// so a 44.1 kHz device never loses samples at block boundaries.
function voiceFrames(rate) {
  if (!Number.isInteger(rate) || rate < 16000 || rate > 192000)
    throw new RangeError('无法处理此设备的采样率，请切换麦克风。');
  let block, used, weight, sum, expected;
  function reset() {
    block = new Float32Array(1024);
    used = weight = sum = 0;
    expected = null;
  }
  reset();
  return {
    reset,
    push(samples, at) {
      if (Number.isFinite(at) && at > 0) {
        // Some engines omit the audio timestamp. Never substitute UI wall time.
        const broken =
          expected !== null && Math.abs(at - expected) > Math.max(0.005, samples.length / rate / 2);
        if (broken) {
          reset();
          return null;
        }
        expected = at + samples.length / rate;
      } else expected = null;
      if (rate === 16000 && !used && samples.length === 1024) return [samples];
      const frames = [];
      for (let i = 0; i < samples.length; i++) {
        let width = 16000;
        while (width > 0) {
          const take = Math.min(width, rate - weight);
          sum += samples[i] * take;
          weight += take;
          width -= take;
          if (weight === rate) {
            block[used++] = sum / rate;
            weight = sum = 0;
            if (used === block.length) {
              frames.push(block);
              block = new Float32Array(1024);
              used = 0;
            }
          }
        }
      }
      return frames;
    },
  };
}
function startCaptureClock() {
  try {
    return new AudioContext({ sampleRate: 16000 });
  } catch (e) {
    if (e.name !== 'NotSupportedError') throw e;
    return new AudioContext();
  }
}
function reportVoiceIssue(message = '') {
  text('voiceIssue', message);
  $('voiceIssue').hidden = !message;
}
// A stable count can hint at the scope, but never build or queue a plan.
function captionPreview(session, phrase) {
  let n = 0;
  if (job && !$('compare').open && session.anchor === snapshot()) {
    try {
      const match = assistantText(phrase).match(
        /^(?:(?:挑选?|选出?|精选)\s*(\d+)\s*张|(?:select|pick)\s+(\d+)\s+photos?|(\d+)枚を選んで)[。.!！]?$/,
      );
      if (match) n = Number(match[1] || match[2] || match[3]);
    } catch {
      // Truncated numerals are expected while the user is speaking.
    }
  }
  const stable = n > 0 && n <= job?.total && n === session.proposedCount;
  session.proposedCount = n;
  text(
    'partialSpeech',
    '临时字幕 · ' + phrase + (stable ? '　预估 ' + n + ' / ' + job.total + ' 张 · 等待整句' : ''),
  );
}
function encodeVoice(blocks) {
  const data = new Uint8Array(blocks.length * 2048);
  blocks.forEach((c, i) => data.set(new Uint8Array(c.buffer), i * 2048));
  let raw = '';
  for (let i = 0; i < data.length; i += 8192) raw += String.fromCharCode(...data.subarray(i, i + 8192));
  return btoa(raw);
}
function restoreKeyboard(session) {
  if (!voiceDraft) return;
  $('promptText').value = session?.typed || '';
  voiceDraft = false;
  routeScope();
  text('answer', '');
}
function forgetNativePreparation(language = voiceSession?.language) {
  for (const lang of preparedVoices.keys())
    if ((lang === 'zh') === (language === 'zh')) preparedVoices.delete(lang);
  prepareLabel();
}
function failedRecognizer(message) {
  forgetNativePreparation();
  voiceToKeyboard(message);
}

function voiceToKeyboard(message) {
  stopVoice();
  text('answer', '');
  text('voiceNotice', message);
  $('voiceNotice').hidden = false;
  $('promptText').focus({ preventScroll: true });
  $('voiceNotice').scrollIntoView({ block: 'center' });
}
function fieldHandoff() {
  voiceToKeyboard('已停止收音，这句未执行。请用文字说明要对哪些照片做什么。');
}
// Give an explicit stop priority even if another instruction shares the final
// transcript. An exposure measurement such as "half a stop" is not a command.
function spokenStop(raw, partial = false) {
  const s = raw.normalize('NFKC').toLowerCase().trim().replace(/\s+/g, ' ');
  // A final transcript may lose the stop word under another speaker. A
  // specific microphone command may only cancel, never create a preview.
  const words = s.replace(
    /(?<=[\p{Script=Han}\p{Script=Katakana}\p{Script=Hiragana}]) (?=[\p{Script=Han}\p{Script=Katakana}\p{Script=Hiragana}])/gu,
    '',
  );
  if (
    /(?:停止|[关關](?:掉|闭|閉)|[结結]束)[,、 ]*(?:[语語]音(?:[识識][别別]|[输輸]入)?|[录錄]音|收音|[麦麥]克[风風])/.test(words) ||
    /(?:[麦麥]克[风風]|收音|[语語]音[识識][别別])(?:[,、 ]*(?:先|[请請])?)(?:停一下|[关關](?:掉|闭|閉)|[别別][听聽]了)/.test(words) ||
    /(?:[请請]|^)(?:先|马上|立即)?[关關][麦麥](?:吧|了|一下)?(?=$|[\s,。.!?、])/.test(words) ||
    /(?:音声(?:認識|入力)?|録音|ろくおん|マイク)(?:を|は)?[,、 ]*(?:止めて|止める|とめて|切って|きって|終了|停止(?!線)|ストップ(?!モーション|ウォッチ)|ミュート|オフに|止めよう)/.test(words) ||
    /(?:停止|止めて|とめて)[,、 ]*(?:マイク|録音|音声入力)/.test(words) ||
    /停止(?:收音|[录錄]音|[录錄]制|监听|監聽|[语語]音)|[关關](?:掉|闭|閉)[麦麥]克[风風]|(?:[语語]音|[麦麥]克[风風])(?:静音|靜音|[关關]掉)/.test(words) ||
    /(?:停止|[结結]束|[关關](?:闭|閉|掉))(?:收音|[录錄]音|[语語]音(?:[识識][别別])?|[听聽][写寫])|(?:收音|[录錄]音)[关關]掉/.test(words) ||
    /(?:^|[，,。.!?、]|[请請])[关關][麦麥](?=$|[，,。.!?、])/.test(words) ||
    /(?:音声(?:認識|入力)?|録音|ろくおん|マイク)を?やめて|マイクを?オフ(?=$|[\s,。.!?、])/.test(words) ||
    /\b(?:stop[, ]+|mute |turn off )(?:the )?(?:mic(?:rophone)?|listening|recording)\b/.test(s) ||
    /\bmic(?:rophone)? off\b/.test(s)
  )
    return true;
  // The first syllable can be masked by a second speaker. Only a
  // complete mic noun with a stop verb fragment can cancel in this lane.
  if (
    /(?:^|[ ,，。.!])(?:闭|閉)[麦麥]克[风風](?=$|[ ,，。.!])/.test(words) ||
    /[关關](?:闭|閉|掉)[麦麥] [a-z]{1,5} [风風](?=$|[ ,，。.!])/.test(words) ||
    /(?:おんせい|音声|マイク|録音)(?:を|は)?(?:ていし|とめてください|きってください)(?!線|せん)/.test(words) ||
    /\b(?:switch|turn) (?:the )?mic(?:rophone)? off\b/.test(s)
  ) return true;
  if (partial) return false;
  return (
    /停止(?!線|线)|停一下|停一停|停{2,}|[暂暫]停|取消|ストップ(?!モーション|ウォッチ)|中止|止めて|とめてください|やめて|(?:^|[\s,、。.!?])停(?=$|[\s,、。.!?])/.test(words) ||
    /\b(?:stop|cancel)\b/.test(
      s.replace(
        /\b(?:brighten|darken) (?:it|this photo|photo [1-9]\d{0,4}|(?:the )?(?:first|second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth|[1-9]\d{0,4}(?:st|nd|rd|th)) photo)(?: by)? (?:[12][⁄/]3|1[⁄/]2|\d(?:\.\d{1,2})?) stop\b(?=$|[;,.!。]| then\b)/g,
        '',
      ).replace(
        /\b(?:stop[- ]motion|stop[- ]watch|stop[- ]down|(?:one|two|three|\d+) (?:third|quarter|half)s?(?: of a)?[- ]stop|(?:half a|(?:brighten|darken|exposure|expose|overexpose|underexpose)(?: by)? (?:one|a|[+-]?\d+(?:\.\d+)?))[- ]stop\b|\bf[- ]stop\b|\b(?:one|\d+(?:\.\d+)?)[- ]stop\b(?= (?:brighter|darker|increase|decrease)\b))/g,
        '',
      ),
    )
  );
}
// A recognizer can replace the start of a command in its final hypothesis.
// Carry just one cue category over the next boundary, never the transcript.
function stopFragment(session, raw, partial = false) {
  const prior = session.stopCue;
  session.stopCue = null;
  const s = raw.normalize('NFKC').trim().toLowerCase().replace(/\s+/g, ' ');
  const words = s.replace(/[\s，,、。.!?]+/g, '');
  // Only combine adjacent captions of this turn. Keep noun boundaries:
  // '麦克风降噪' and 'mic stand' are not instructions to end input.
  const zh = s.replace(/(?<=\p{Script=Han}) (?=\p{Script=Han})/gu, '')
    .replace(/^(?:嗯|呃|啊)[,、。 ]*/, '');
  if (prior === 'off-zh' &&
      /^(?:[麦麥]克[风風]|[录錄]音|收音|[语語]音[输輸]入)(?:吧|了)?(?=$|[\s,。.!?、])/.test(zh)) return true;
  if (prior === 'input-ja' && /^入力(?:を|は)?(?:いったん|一旦|すぐ)?(?:切って|きって|とめて|止めて|ミュートして|オフにして)/.test(words)) return true;
  if (prior === 'verb-en' &&
      /^(?:(?:the|my) )?mic(?:rophone)?(?=$|[,.!?]| (?:please|now|and|then)\b)/.test(s)) return true;
  if (prior === 'mic-zh' &&
      /^(?:请|請|麻烦|麻煩|帮我|幫我)?(?:先|立即)?(?:[关關](?:一下|了|掉|闭|閉)|静音|靜音|停一下)(?:吧|了)?(?:$|[\s,，。.!?、])/.test(zh)) return true;
  if (prior === 'mic-ja' && /^(?:を|は)?(?:いったん|一旦|すぐ)?(?:切って|きって|とめて|止めて|ミュートして|オフにして)/.test(words)) return true;
  if (prior === 'mic-en' && /^(?:mic(?:rophone)?|listening|recording)\b/.test(s)) return true;
  if (partial) {
    if (/(?:[麦麥]克[风風]|[录錄]音|收音|[语語]音[输輸]入)$/.test(words)) session.stopCue = 'mic-zh';
    else if (/(?:マイク(?:の入力)?|音声入力|音声認識|録音)(?:を|は)?$/.test(words)) session.stopCue = 'mic-ja';
    else if (/\b(?:mute|turn off|switch off) (?:the|my)$/.test(s)) session.stopCue = 'mic-en';
    else if (/^(?:[请請]|帮我|幫我|麻烦|麻煩)?(?:先|立即)?[关關](?:掉|闭|閉)$/.test(words)) session.stopCue = 'off-zh';
    else if (/マイクの$/.test(words)) session.stopCue = 'input-ja';
    else if (/^(?:please )?(?:mute|turn off|switch off)[,.!?]?$/.test(s)) session.stopCue = 'verb-en';
  }
  return false;
}
function stopVoice(message = '') {
  cancelPreparation();
  ++deviceRequest;
  lastPreparation = null;
  interrupt(false, true);
  reportVoiceIssue();
  text('inputRate', '');
  const session = voiceSession;
  voiceSession = null;
  if (session) {
    clearTimeout(session.trainingTimer);
    clearTimeout(session.clockTimer);
    session.clockChange = null;
    session.unwatch?.();
    session.reset?.();
    if (session.processor) session.processor.onaudioprocess = null;
    session.stream?.getTracks().forEach((t) => {
      t.onended = t.onmute = t.onunmute = null;
      t.stop();
    });
    session.processor?.disconnect();
    if (session.context && session.context.state !== 'closed')
      Promise.resolve(session.context.close()).catch(() => {});
  }
  restoreKeyboard(session);
  showDuration('captureClock', 0);
  showDuration('speechClock', 0);
  updateAudioDesk();
  $('inputDevice').disabled = $('listDevices').disabled = false;
  text('listenPause', '暂停收音');
  text('voice', '开启语音');
  press($('voice'), false);
  text('listening', message);
  if (session?.training && message) text('stopHelp', message);
}
function micMessage(error) {
  const explanation =
    {
      NotAllowedError: '未获麦克风权限，可在浏览器的站点设置中允许访问。',
      NotFoundError: '没有找到麦克风，请连接设备后刷新。',
      OverconstrainedError: '所选麦克风不可用，请刷新设备后重选。',
      NotReadableError: '无法读取麦克风，请检查设备是否被其他应用占用。',
      SecurityError: '此页面无法访问麦克风。',
    }[error.name] || '无法开启本机收音，请检查浏览器和音频设备。';
  return explanation + ' 仍可输入文字。';
}
function readyToListen(session) {
  if (session.training === 'control') return '正在听 · 请说一句普通指令';
  if (session.training) return '正在听 · 请说一次停止口令';
  if (session.field)
    return session.paused ? '点“再说一句”会取消本次识别和预览。' : '正在听 · 试试“下一张”或“精选六张”';
  if (session.brake && session.echo) return '正在听 · 朗读中插话会停听并取消预览';
  if (session.wholePhrase) return '正在听 · 整句识别，按 Esc 立即停听';
  if (session.stopOnly) return '正在听 · 朗读时可用个人口令停止';
  return session.echo ? '正在听 · 说话可打断播报' : '正在听 · 朗读结束后可继续说话';
}
$('copilot').addEventListener('cancel', (event) => {
  if (preparingVoice) {
    event.preventDefault();
    return cancelPreparation();
  }
  if (planCheck) {
    event.preventDefault();
    return cancelPlanCheck();
  }
  if (!voiceSession && !playback) return;
  event.preventDefault();
  voiceToKeyboard('语音已停止，待确认的操作已取消。');
});
$('copilot').addEventListener('close', () => {
  stopVoice();
  clearVoiceReceipt();
  resetStopExamples();
});
window.addEventListener('pagehide', () => {
  stopVoice();
  clearVoiceReceipt();
  resetStopExamples();
  clearProvider();
  $('secret').value = '';
});
document.addEventListener('visibilitychange', () => {
  if (document.hidden && (voiceSession || playback || preparingVoice)) stopVoice();
});
$('voice').onclick = () => beginCapture(false);
function beginCapture(training) {
  if (audioSuspended) {
    text(training?'stopHelp':'listening','音频发送已暂停。请先解除暂停。');
    return;
  }
  if (preparingVoice) return;
  return safe(async () => {
    if (voiceSession) return stopVoice();
    clearVoiceReceipt();
    $('voiceNotice').hidden = true;
    text('voiceNotice', '');
    const prior = activeCount();
    interrupt();
    countContext = prior;
    text('answer', '');
    ++deviceRequest;
    const session = {
      training,
      paused: false,
      partial: null,
      samples: 0,
      turnsOnly: ['turns', 'field'].includes($('talkMode').value),
      wholePhrase: !training && $('wholePhrase').checked,
      brake: !training && $('talkMode').value === 'brake',
      field: $('talkMode').value === 'field',
      device: $('inputDevice').value,
      language: $('speechLanguage').value,
      label: $('inputDevice').selectedOptions[0].textContent,
    };
    voiceSession = session;
    session.unwatch=watchMicrophone(()=>{
      if(voiceSession===session)stopVoice('麦克风权限已撤回。已关闭收音，请使用文字。');
    });
    $('inputDevice').disabled = $('listDevices').disabled = true;
    const control = training === 'control';
    const practice = training === 'practice' || control;
    text('voice', practice ? '取消试说' : training ? '取消录入' : '停止语音');
    press($('voice'), true);
    text('audioNote', '');
    text('listening', '等待麦克风授权 · 可随时停止');
    updateAudioDesk();
    try {
      const stream = await navigator.mediaDevices.getUserMedia({
        audio: {
          echoCancellation: true,
          noiseSuppression: true,
          channelCount: 1,
          ...(session.device ? { deviceId: { exact: session.device } } : {}),
        },
      });
      if (voiceSession !== session) {
        stream.getTracks().forEach((t) => t.stop());
        return;
      }
      session.stream = stream;
      const input = stream.getAudioTracks()[0];
      session.echo = !session.turnsOnly && input.getSettings?.().echoCancellation === true;
      session.stopOnly =
        !training && !session.turnsOnly && !session.brake && !session.echo &&
        stopExamples.length === 2 && $('stopThrough').checked;
      input.onended = () => {
        if (voiceSession === session) stopVoice('麦克风已断开。可刷新设备或继续输入文字。');
      };
      const ctx = (session.context = startCaptureClock());
      const frames = voiceFrames(ctx.sampleRate);
      // Never carry a fractional sample of speaker output into the ASR path.
      const guardFrames = session.stopOnly ? voiceFrames(ctx.sampleRate) : null;
      await ctx.resume();
      if (voiceSession !== session) return;
      const processor = (session.processor = ctx.createScriptProcessor(
        ctx.sampleRate > 32000 ? 2048 : 1024,
        1,
        1,
      ));
      let chunks = [],
        trailing = 0,
        pre = [],
        listening = false,
        recovering = 0,
        brakeFrames = [],
        turn;
      text('listening', readyToListen(session));
      if (training)
        session.trainingTimer = setTimeout(() => {
          if (session === voiceSession)
            stopVoice(practice ? '试说超时，未得出结果。请重新试说。' : '录入超时，请检查麦克风后重试。');
        }, 7000);
      let detect;
      function resetDetector() {
        detect =
          (!training || practice) && stopExamples.length === 2 && voiceSession === session
            ? stopSignal.detector(stopExamples)
            : null;
      }
      resetDetector();
      session.reset = () => {
        resetDetector();
        frames.reset();
        guardFrames?.reset();
        brakeFrames.length = 0;
        recovering = 0;
        session.partial = null;
        session.waiting = null;
        chunks = [];
        pre = [];
        listening = false;
        trailing = 0;
      };
      updateAudioDesk();
      input.onmute = () => pauseInput(session, true, true);
      input.onunmute = () => {
        if (voiceSession === session && session.muted) {
          pauseInput(session, true);
          text('listening', session.field ? readyToListen(session) : '设备已恢复 · 点“恢复收音”继续');
        }
      };
      if (input.muted) input.onmute();
      if (voiceSession !== session) return;
      text('inputRate', Number((ctx.sampleRate / 1000).toFixed(2)) + ' kHz');
      const rejectSegment = (reason) => {
        if (training) return stopVoice('收音间断，请重新录入口令。');
        session.reset();
        interrupt();
        recovering = 8;
        text('answer', '');
        reportVoiceIssue(reason);
        text('listening', '等待重新收音');
      };
      const toPCM = (audio) => Int16Array.from(audio, (x) => Math.min(32767, Math.max(-32768, x * 32768)));
      const consume = async (audio) => {
        if (voiceSession !== session || session.paused) return;
        const pcm = toPCM(audio);
        if (!guardFrames && detect?.(pcm)) {
          if (control)
            return stopVoice('这句话触发了停止。如果你说的是普通指令，建议清除口令并换一句重录。');
          if (practice)
            return stopVoice('已识别口令。点“开启语音”后生效。嘈杂时请用 Esc 或“停止语音”。');
          return voiceToKeyboard('已听到个人停止口令。语音和待确认的操作已取消。');
        }
        const loud = audio.reduce((n, x) => n + x * x, 0) / audio.length > 0.00058;
        if (recovering) {
          recovering = loud ? 8 : recovering - 1;
          if (!recovering) text('listening', readyToListen(session));
          return;
        }
        if (!listening) {
          if (!loud) {
            pre.push(pcm);
            if (pre.length > 3) pre.shift();
            return;
          }
          const prior = !training && !session.field && activeCount();
          interrupt();
          if (prior) {
            const keepDraft = prior.keepDraft ?? (voiceDraft && !!session.typed);
            if (!voiceDraft) session.typed = $('promptText').value;
            voiceDraft = true;
            $('promptText').value = '';
            routeScope();
            text('answer', '');
            countContext = {
              count: prior.count, language: session.language, anchor: snapshot(),
              recovering: prior.recovering, keepDraft,
            };
          }
          reportVoiceIssue();
          turn = epoch;
          if (!training) {
            session.turnId = voiceTurnId();
            session.transport = new AbortController();
          }
          session.incremental = preparedVoices.get(session.language)?.streaming === true;
          session.sentFrames = 0;
          session.captionFailed = false;
          session.stopCue = null;
          session.proposedCount = 0;
          session.anchor = snapshot();
          session.acceptedTurn=null;
          session.gap = fieldMonitor.currentGap();
          listening = true;
          chunks = pre;
          pre = [];
          text('listening', '聆听中…');
        }
        // A negative rehearsal can be longer than an enrollment phrase.
        // Run the detector only. Never retain or submit an utterance for ASR.
        if (control) {
          trailing = loud ? 0 : trailing + 1;
          if (trailing >= 8)
            return stopVoice('这句话没有触发停止。可换一句常用指令再试。嘈杂时仍建议按 Esc。');
          return;
        }
        chunks.push(pcm);
        trailing = loud ? 0 : trailing + 1;
        if (training) {
          if (trailing >= 8) {
            if (practice) {
              const retry = { en: 'Stop listening', ja: '音声停止' }[session.language] || '停止收音';
              return stopVoice(
                '本次没有匹配。请靠近麦克风重试，或清除后改录“' + retry + '”。随时可按 Esc 停止。',
              );
            }
            return acceptStopExample(chunks);
          }
          if (chunks.length >= 38) return stopVoice('口令过长，请缩短至 1.4 秒以内。');
          return;
        }
        if (trailing < 8 && chunks.length >= 180) {
          rejectSegment('这句话过长，已整句丢弃。请分成几条短指令。');
          return;
        }
        if (trailing < 8) {
          const incremental = session.incremental;
          const enough = incremental
            ? chunks.length - session.sentFrames >= 10
            : chunks.length % 32 === 0;
          if (!session.wholePhrase && session.partial !== turn && !trailing && enough) {
            const seq = turn,
              through = chunks.length;
            const from = incremental ? session.sentFrames : 0;
            session.partial = seq;
            let verified = false;
            session.submittedTurn = session.turnId;
            api('hear', {
              pcm: encodeVoice(chunks.slice(from)),
              speechLanguage: session.language,
              partial: true,
              voiceTurn: session.turnId,
              ...(incremental ? { streamOffset: from * 1024 } : {}),
            }, session.transport.signal)
              .then((result) => {
                if (voiceSession !== session || seq !== epoch) return;
                if (result.interruption) return retryCount(result.interruption, true);
                if (result.retry || result.skipped || result.cancelled || typeof result.text !== 'string') return;
                // A partial may arrive just after the final request was sent.
                // Only a result from this same live turn may cancel it.
                const pendingFinal = session.waiting === seq;
                if (!pendingFinal && (!listening || session.paused)) return;
                // Even an out-of-sequence decoder reply may only stop the
                // current turn. It must never advance the caption cursor.
                if (spokenStop(result.text, true) || stopFragment(session, result.text, true))
                  return voiceToKeyboard('已听到停止收音指令。语音和待确认的操作已取消。');
                if (incremental) {
                  if (result.nextOffset !== through * 1024) throw Error('字幕顺序已变');
                  session.sentFrames = through;
                }
                verified = true;
                if (!result.text || session.captionFailed) return;
                if (!pendingFinal && session.anchor===snapshot()) captionPreview(session, result.text);
              })
              .catch(() => {
                if (incremental && voiceSession === session && seq === epoch && listening) {
                  session.incremental = false;
                }
              })
              .finally(() => {
                if (session.partial === seq) {
                  session.partial = null;
                  // The missing fragment might contain the only stop cue.
                  // A later ordinary caption must not erase this gap.
                  if (!verified && voiceSession === session && seq === epoch) {
                    session.captionFailed = true;
                    session.stopCue = null;
                    if (listening) {
                      text('partialSpeech', '');
                      text('listening', '字幕中断 · 本句只响应停止口令');
                    }
                  }
                  session.releaseCheck?.(verified);
                }
              });
          }
          return;
        }
        const pending = turn;
        const packet = encodeVoice(chunks);
        chunks = [];
        listening = false;
        trailing = 0;
        if (pending !== epoch) return;
        text('partialSpeech', '');
        text('listening', '');
        try {
          session.waiting = pending;
          if (session.field) {
            // Latch before the async request, including any remaining blocks
            // from this same audio callback. Only an explicit tap can rearm it.
            setInputPaused(session, true);
            text('listening', readyToListen(session));
          }
          const expired = showSpeechWait(session);
          session.submittedTurn = session.turnId;
          const result = await api('hear', {
            pcm: packet,
            speechLanguage: session.language,
            ...(session.gap && session.language === 'ja' ? { fieldCue: true } : {}),
            ...(session.language === 'ja' && activeCount() ? { countCue: true } : {}),
            voiceTurn: session.turnId,
          }, session.transport.signal);
          if (voiceSession !== session || pending !== epoch || session.acceptedTurn === session.turnId || expired()) return;
          session.acceptedTurn=session.turnId;
          if (result.interruption) return retryCount(result.interruption, true);
          const stop = !result.cancelled && spokenStop(result.text);
          const unresolved = result.captionTimeout || session.captionFailed;
          if (!stop && (unresolved || (!result.cancelled && session.partial === pending))) {
            const verified = !unresolved && await verifyLastCaption(session);
            if (voiceSession !== session || pending !== epoch || expired()) return;
            if (!verified)
              return retryCount('未能核对停止指令，已停止收音。这句没有执行，请重新说或改用文字。');
          }
          // A verified late caption can complete the final stop cue. Do this
          // only after the same-turn check, before releasing the microphone.
          if (!stop && !result.cancelled && stopFragment(session, result.text))
            return voiceToKeyboard('已听到停止收音指令。语音和待确认的操作已取消。');
          endSpeechRequest(session, false);
          if (result.cancelled) {
            text('listening', readyToListen(session));
            if (activeCount()) return recoverCount(countContext);
            text('answer', '这句已过期，请重新说一次。');
            return;
          }
          if (stop) {
            stopVoice();
            text('answer', '语音已停止，未执行操作。');
            return;
          }
          if (session.anchor !== snapshot()) {
            interrupt();
            text('listening', readyToListen(session));
            text('answer', '识别期间选区有变化，请重新说一次。');
            return;
          }
          if (!result.text.trim()) {
            if (session.field)
              return voiceToKeyboard('没有听清，已停止收音。请重新开启语音或输入文字。');
            if (activeCount()) {
              text('listening', readyToListen(session));
              return recoverCount(countContext);
            }
            text('answer', '没有听清，请重说或改用文字。');
            text('listening', readyToListen(session));
            return;
          }
          if (!voiceDraft) session.typed = $('promptText').value;
          voiceDraft = true;
          const prior = activeCount();
          $('promptText').value = result.text;
          routeScope();
          text('listening', readyToListen(session));
          interpret(prior);
        } catch (err) {
          if (pending === epoch) {
            if (activeCount()) return retryCount(err.message);
            stopVoice();
            text('answer', err.message);
          }
        }
      };
      processor.onaudioprocess = (e) => {
        if (voiceSession !== session || session.paused || audioSuspended) return;
        if (session.brake && session.echo && playback) {
          // A separate non-verbal emergency brake. A single 64 ms impact
          // is not sustained speech. Never hand this lane to a command parser.
          const audio = e.inputBuffer.getChannelData(0);
          const blocks = frames.push(audio, e.playbackTime);
          if (!blocks) {
            brakeFrames.length = 0;
            return voiceToKeyboard('收音间断，已停止朗读和收音，取消本次预览。');
          }
          session.samples += audio.length;
          showDuration('captureClock', session.samples / ctx.sampleRate);
          for (const block of blocks) {
            // Count active 8 ms slices over 128 ms, independent of input chunk boundaries.
            for (let offset = 0; offset < block.length; offset += 128) {
              let sum = 0;
              for (let i = offset; i < offset + 128; ++i) sum += block[i] * block[i];
              brakeFrames.push(sum > 128 * 0.00058 ? 1 : 0);
              if (brakeFrames.length > 16) brakeFrames.shift();
              if (brakeFrames.reduce((total, n) => total + n, 0) >= 10)
                return voiceToKeyboard('朗读中检测到连续声音。已停止朗读和收音，取消预览。没有识别或执行插话。');
            }
          }
          return;
        }
        // Speech already in progress when the speaker stops cannot safely be
        // treated as a fresh instruction. Wait for a contiguous quiet interval.
        if (session.brake && !playback && session.tailSilence != null) {
          const audio = e.inputBuffer.getChannelData(0);
          const blocks = frames.push(audio, e.playbackTime);
          if (!blocks) session.tailSilence = 0;
          for (const block of blocks || []) {
            const quiet = block.every(x => Math.abs(x) < 0.024);
            session.tailSilence = quiet ? session.tailSilence + block.length : 0;
          }
          if (session.tailSilence >= 4096 && performance.now() >= session.quietUntil) {
            session.reset();
            session.tailSilence = null;
            text('listening', readyToListen(session));
          }
          session.samples += audio.length;
          showDuration('captureClock', session.samples / ctx.sampleRate);
          return;
        }
        const isolated = (!session.echo || session.brake) && (playback || performance.now() < session.quietUntil);
        if (isolated && !guardFrames) return;
        if (listening && turn !== epoch) session.reset();
        const audio = e.inputBuffer.getChannelData(0);
        if (guardFrames) {
          // Keep a single clock for the whole stop phrase, including the
          // transition out of playback. Never splice across a dropped block.
          const guarded = guardFrames.push(audio, e.playbackTime);
          if (!guarded) resetDetector();
          else if (guarded.some((block) => detect?.(toPCM(block))))
            return voiceToKeyboard(
              isolated
                ? '已听到个人停止口令。朗读和收音已停止，未执行操作。'
                : '已听到个人停止口令。语音和待确认的操作已取消。',
            );
          if (isolated) {
            session.samples += audio.length;
            showDuration('captureClock', session.samples / ctx.sampleRate);
            return;
          }
        }
        const blocks = frames.push(audio, e.playbackTime);
        if (!blocks) {
          const lost = listening || session.waiting === epoch;
          if (lost) rejectSegment('收音间断，已丢弃这一句。稍停半秒后请重说。');
          else if (recovering) recovering = 8;
          else session.reset();
          return;
        }
        session.samples += audio.length;
        showDuration('captureClock', session.samples / ctx.sampleRate);
        return Promise.all(blocks.map(consume));
      };
      let source = ctx.createMediaStreamSource(stream);
      if (ctx.sampleRate > 16000 && ctx.createBiquadFilter) {
        const filter = ctx.createBiquadFilter();
        filter.type = 'lowpass';
        filter.frequency.value = 7200;
        source.connect(filter);
        source = filter;
      }
      source.connect(processor);
      processor.connect(ctx.destination);
    } catch (e) {
      if (voiceSession === session) stopVoice(micMessage(e));
    }
  });
}
$('interpret').onclick = () => interpret();
$('promptText').onkeydown = (e) => {
  if (e.key === 'Enter' && !e.isComposing && !e.shiftKey) {
    e.preventDefault();
    interpret();
  }
};
safe(home);

// The crop is the coordinate space shared by preview and exported masks.
$('brush').ontoggle = () => {
  if (!$('brush').open) {
    $('maskTool').value = '';
    $('maskCenter').disabled = true;
    $('power').min = '-100';
    setRangeTrack($('power'));
  }
};
const maskTree = new Map();
const maskTreeKey = () => job && JSON.stringify([draftKey(active),job.itemOrder]);
function drawVersions() {
  const tree = maskTree.get(maskTreeKey());
  const nodes = tree?.nodes || [];
  $('maskNode').replaceChildren(...nodes.map(({parent,recipe},i)=>
    new Option('v'+(i+1)+(parent ? ' ← v'+parent : ' · 初始')+' · '+(recipe.masks?.length||0)+' 层',i+1)));
  if (tree) $('maskNode').value=tree.current;
  $('maskNode').disabled=$('maskRevert').disabled=!nodes.length;
  $('maskFork').disabled=nodes.length>=16;
  text('maskHint',tree ? '当前基于 v'+tree.current+' · 恢复不会覆盖原片' : '还没有记录');
}
$('maskFork').onclick=()=>{
  if (!detail || !visible.length) return;
  const key=maskTreeKey(), tree=maskTree.get(key)||{nodes:[],current:0};
  if (tree.nodes.length>=16) return;
  if (tree.nodes.some(n=>JSON.stringify(n.recipe)===JSON.stringify(recipe)))
    return text('maskHint','已有相同版本，请选择已有节点。');
  tree.nodes.push({parent:tree.current,recipe:structuredClone(recipe)});
  tree.current=tree.nodes.length;
  maskTree.delete(key);
  maskTree.set(key,tree);
  if (maskTree.size>8) maskTree.delete(maskTree.keys().next().value);
  drawVersions();
};
$('maskRevert').onclick=()=>{
  const tree=maskTree.get(maskTreeKey()), n=Number($('maskNode').value);
  if (!tree?.nodes[n-1]) return;
  if (!tree.nodes.some(node=>JSON.stringify(node.recipe)===JSON.stringify(recipe)) &&
      !confirm('当前草稿未记录，恢复将替换本次草稿。继续？')) return;
  tree.current=n;
  recipe=structuredClone(tree.nodes[n-1].recipe);
  drawRecipe();previewEdit();
};
function appendShape(mask) {
  const op=$('maskOp').value;
  if (op==='new') {
    if (recipe.masks?.length>=24) return showError(Error('最多 24 个蒙版'));
    const region=$('maskRegion').value;
    if (region==='hair' && ['skin','spot'].includes(mask.tool))
      return showError(Error('发丝区域请使用保护或细节工具'));
    if (region!=='general') mask.region=region;
    recipe.masks=[...(recipe.masks||[]),mask];
  } else {
    const parent=recipe.masks?.at(-1);
    if (!parent) return showError(Error('先新建一个图层，再组合选区。'));
    if (parent.parts?.length>=12) return showError(Error('单层最多组合 12 个选区'));
    const {x,y,rx,ry,feather}=mask;
    parent.parts=[...(parent.parts||[]),{op,x,y,rx,ry,feather}];
  }
  drawRecipe();previewEdit();
}
function drawMaskLayers() {
  drawVersions();
  refreshLayerEntry();
  const root = $('maskLayers');
  root.replaceChildren();
  $('maskUndo').disabled = !recipe.masks?.length;
  for (const [i, mask] of (recipe.masks || []).entries()) {
    const row = node('div');
    const label = (i + 1) + ' · ' + $('maskTool').querySelector('option[value="' + mask.tool + '"]').textContent;
    const toggle = node('label');
    const check = node('input');
    check.type = 'checkbox';
    check.checked = mask.enabled !== false;
    const area = {skin:'皮肤',hair:'发丝',background:'背景边缘'}[mask.region];
    const title = label+(area ? ' · '+area : '')+(mask.parts?.length ? ' · '+(mask.parts.length+1)+' 区' : '');
    toggle.append(check, node('span', title));
    toggle.title = title;
    const strength = node('input');
    strength.type = 'range';
    strength.min = ['spot', 'protect'].includes(mask.tool) ? '0' : '-100';
    strength.max = '100';
    strength.value = mask.amount;
    strength.setAttribute('aria-label', label + '强度');
    const meter = node('output', mask.amount + '%');
    const change = () => {
      strength.disabled = !check.checked;
      meter.textContent = strength.value + '%';
      setRangeTrack(strength);
    };
    change();
    check.onchange = () => {
      if (check.checked) delete mask.enabled;
      else mask.enabled = false;
      change();
      previewEdit();
    };
    strength.oninput = () => {
      mask.amount = Number(strength.value);
      change();
      previewEdit();
    };
    row.append(toggle, strength, meter);
    root.append(row);
  }
}
$('maskTool').onchange = () => {
  const tool = $('maskTool').value;
  $('maskCenter').disabled = !tool;
  $('power').min = ['spot', 'protect'].includes(tool) ? '0' : '-100';
  if (tool === 'protect') $('power').value = '100';
  else if (tool === 'spot') $('power').value = '55';
  setRangeTrack($('power'));
};
$('maskCenter').onclick = () => {
  const tool = $('maskTool').value;
  if (!detail || !tool || !visible.length) return;
  const radius = tool === 'protect' || tool === 'spot' ? 0.025 : 0.12;
  appendShape({
    tool, x: 0.5, y: 0.5, rx: radius, ry: radius,
    feather: +$('feather').value / 100, amount: +$('power').value,
  });
};
let brushMotion = null, pendingNudge = null;
function lastBrush() {
  const layer = recipe.masks?.at(-1);
  return layer?.parts?.at(-1) || layer;
}
function brushKey(mask) {
  return JSON.stringify([job.id, job.revision, active, mask.anchor,
    recipe.rotate, recipe.mirror, recipe.aspect, recipe.x, recipe.y, recipe.straighten]);
}
function sameBrush(item) {
  return !!item && !!job && item.mask === lastBrush() && item.key === brushKey(item.mask);
}
function readBrushMotion(raw) {
  const mask = lastBrush();
  if (!raw || !mask?.anchor) return null;
  try {
    const matrix = JSON.parse(raw);
    if (!Array.isArray(matrix) || matrix.length !== 6 || !matrix.every(Number.isFinite)) return null;
    if (Math.abs(matrix[0] * matrix[4] - matrix[1] * matrix[3]) < 1e-12) return null;
    return {mask, key: brushKey(mask), matrix};
  } catch { return null; }
}
function nudgeBrush(mask, dx, dy, [a,b,c,d,e,f]) {
  const det = a * e - d * b;
  const x = (e * (mask.x - c) - b * (mask.y - f)) / det;
  const y = (a * (mask.y - f) - d * (mask.x - c)) / det;
  const clamp = n => Math.max(0, Math.min(1, n));
  // A centre previously outside a crop must not snap onto a new subject.
  const travel = (n, step) => step < 0 ? Math.max(step, -Math.max(0, n))
    : Math.min(step, Math.max(0, 1 - n));
  dx = travel(x, dx);
  dy = travel(y, dy);
  const nextX = mask.x + a * dx + b * dy, nextY = mask.y + d * dx + e * dy;
  if (nextX < -1e-8 || nextX > 1+1e-8 || nextY < -1e-8 || nextY > 1+1e-8 || (!dx && !dy)) {
    text('maskKeys', '已到选区边界。可还原裁切后再调整。');
    return;
  }
  mask.x = clamp(nextX);
  mask.y = clamp(nextY);
  text('maskKeys', '上一笔中心 ' + (100 * (x + dx)).toFixed(1) + '% × ' +
    (100 * (y + dy)).toFixed(1) + '% · 方向键移动，Shift 加快');
  previewEdit();
}
$('maskCenter').onkeydown = (event) => {
  const dir = { ArrowLeft:[-1,0], ArrowRight:[1,0], ArrowUp:[0,-1], ArrowDown:[0,1] }[event.key];
  if (!dir) return;
  event.preventDefault();
  event.stopPropagation();
  const mask = lastBrush();
  if (!mask || !detail) return;
  if ($('before').getAttribute('aria-pressed') === 'true') {
    text('maskKeys', '正在查看原图。请返回调整后再移动选区。');
    return;
  }
  const step = event.shiftKey ? 0.05 : 0.005;
  const dx = dir[0] * step, dy = dir[1] * step;
  if (!mask.anchor) return nudgeBrush(mask, dx, dy, [1,0,0,0,1,0]);
  if (sameBrush(brushMotion)) return nudgeBrush(mask, dx, dy, brushMotion.matrix);
  if (sameBrush(pendingNudge)) {
    pendingNudge.dx += dx;
    pendingNudge.dy += dy;
    return;
  }
  pendingNudge = {mask, key: brushKey(mask), dx, dy};
  text('maskKeys', '正在核对旋转和裁切后的选区位置…');
  previewEdit();
};
$('maskUndo').onclick = () => {
  const parent=recipe.masks?.at(-1);
  if (parent?.parts?.length) {
    parent.parts.pop();
    if (!parent.parts.length) delete parent.parts;
  } else recipe.masks = (recipe.masks || []).slice(0, -1);
  drawRecipe();
  previewEdit();
};
$('stage').addEventListener('pointerdown', (e) => {
  const tool = $('maskTool').value,
    im = $('big');
  if (!tool || e.target !== im || e.button !== 0 || $('before').getAttribute('aria-pressed') === 'true')
    return;
  e.preventDefault();
  im.setPointerCapture(e.pointerId);
  const b = im.getBoundingClientRect(),
    s = $('stage').getBoundingClientRect(),
    start = active;
  const ring = node('div', null, 'ring');
  $('boxes').replaceChildren(ring);
  let mask;
  const move = (p) => {
    const x = Math.max(b.left, Math.min(b.right, p.clientX)),
      y = Math.max(b.top, Math.min(b.bottom, p.clientY));
    const w = Math.abs(x - e.clientX),
      h = Math.abs(y - e.clientY);
    Object.assign(ring.style, {
      left: Math.min(x, e.clientX) - s.left + stage.scrollLeft + 'px',
      top: Math.min(y, e.clientY) - s.top + stage.scrollTop + 'px',
      width: w + 'px',
      height: h + 'px',
    });
    mask = {
      tool,
      x: ((x + e.clientX) / 2 - b.left) / b.width,
      y: ((y + e.clientY) / 2 - b.top) / b.height,
      rx: w / 2 / b.width,
      ry: h / 2 / b.height,
      feather: +$('feather').value / 100,
      amount: +$('power').value,
    };
  };
  im.onpointermove = move;
  im.onpointerup = im.onpointercancel = (p) => {
    im.onpointermove = im.onpointerup = im.onpointercancel = null;
    ring.remove();
    if (p.type === 'pointercancel' || start !== active || !mask || Math.min(mask.rx, mask.ry) < 0.005)
      return;
    appendShape(mask);
  };
});

// Freeze the batch and the draft while the sheet is open. A late decode must never
// restore the confirm button for a different sample or an older field selection.
const syncSheet = $('recipeSync'),
  defaultSyncHelp = $('syncHelp').textContent;
const syncPreviewClient = Array.from(crypto.getRandomValues(new Uint8Array(16)),
  b => b.toString(16).padStart(2, '0')).join('');
let syncBatch,
  syncTicket = 0,
  syncController,
  syncURLs = [];
function syncReady(batch) {
  if (
    !batch ||
    batch !== syncBatch ||
    !syncSheet.open ||
    batch.committing ||
    !batch.plan ||
    !batch.previewReady ||
    batch.failed.size ||
    job?.id !== batch.id ||
    job.revision !== batch.request.revision
  )
    return false;
  if (batch.sizes) return batch.plan.skipped.length === 0;
  return batch.plan.changing.length > 0 && (!batch.plan.skipped.length || $('acceptSkips').checked);
}
function syncRecovery(batch, problem = '', suspended = false) {
  $('syncFailed').hidden = $('syncReview').hidden = true;
  const box = $('syncUnavailable');
  box.hidden = !problem && !suspended;
  if (!box.hidden) {
    box.replaceChildren(
      studioSymbol(suspended ? 'pause' : 'folder'),
      node('strong', suspended === 'manual' ? '已暂停读取照片信息'
        : suspended ? '切到后台，预览已暂停' : '样片比对已暂停'),
      node('small', suspended === 'manual'
        ? '调整和锁定帧已保留。重新预检会核对全组照片。'
        : suspended ? '调整和锁定帧已保留。重新预检后，可继续核对这张照片。'
        : '已保留本次调整。解决下方问题后，请重新预检。'),
    );
  }
  $('syncPair').hidden = !box.hidden || !batch.plan;
  const skipped = batch.plan?.skipped || [];
  const recovery = !!(problem || skipped.length);
  const partial = skipped.length && !batch.sizes && !problem && batch.plan.changing.length;
  $('syncRecovery').hidden = !recovery;
  $('retrySync').hidden = !recovery && !suspended;
  $('acceptSkips').checked = false;
  $('syncPartial').hidden = !partial;
  if (partial)
    text(
      'skipConsent',
      '确认跳过 ' + skipped.length + ' 张，仅修改 ' + batch.plan.changing.length + ' 张',
    );
  text(
    'syncProblem',
    problem ||
      (skipped.length
        ? batch.sizes
          ? '整批输出需全部照片可用。请检查跳过项，处理后重新预检。'
          : '部分照片无法同步。可重新连接原片，或调整参数后再检查。'
        : ''),
  );
}
$('acceptSkips').onchange = () => {
  $('applySync').disabled = !syncReady(syncBatch);
};
$('retrySync').onclick = () =>
  safe(async () => {
    const batch = syncBatch;
    if (!batch || batch.committing) return;
    batch.scan = null;
    batch.preferredSample = batch.failed.values().next().value ?? batch.sample;
    await refreshSync();
    if (batch === syncBatch && syncSheet.open) {
      const destination = batch.failed.size && batch.plan
        ? $('syncRetrySample')
        : !$('syncPartial').hidden
          ? $('acceptSkips')
          : !$('applySync').disabled
            ? $('applySync')
            : $('retrySync');
      if (!destination.hidden) destination.focus();
    }
  });
syncSheet.addEventListener('cancel', (event) => {
  if (syncBatch?.committing) event.preventDefault();
});
function resetSyncSample() {
  if (syncBatch) syncBatch.previewReady = false;
  ++syncTicket;
  $('syncPair').removeAttribute('aria-busy');
  syncController?.abort();
  for (const id of ['syncBefore', 'syncAfter']) $(id).removeAttribute('src');
  syncURLs.forEach((url) => URL.revokeObjectURL(url));
  syncURLs = [];
  $('applySync').disabled = true;
}
function cancelSyncRead(batch, key) {
  const pass = batch?.[key];
  if (!pass) return;
  batch[key] = null;
  pass.endRest?.();
  // Abort the browser wait and notify the worker, which may be queued
  // behind an unrelated decoder or reading a slow volume.
  pass.controller.abort();
  api('syncCancel', { id: batch.id, readId: pass.readId }).catch(() => {});
}
function syncReadPass() {
  return { readId: crypto.randomUUID().replaceAll('-', ''), controller: new AbortController() };
}
syncSheet.addEventListener('close', () => {
  if (syncSheet.open) return;
  cancelSyncRead(syncBatch, 'scanRun');
  cancelSyncRead(syncBatch, 'planRun');
  resetSyncSample();
  syncBatch = null;
  $('syncScan').hidden = true;
});
if (typeof ResizeObserver === 'function') new ResizeObserver(() => {
  const strip = $('syncStrip');
  const current = strip.querySelector('[aria-pressed="true"]');
  if (!syncSheet.open || !current || !strip.clientWidth) return;
  const bounds = strip.getBoundingClientRect(), item = current.getBoundingClientRect();
  if (item.left < bounds.left || item.right > bounds.right)
    strip.scrollLeft += (item.left + item.right - bounds.left - bounds.right) / 2;
}).observe($('syncStrip'));
$('syncStrip').onkeydown = (e) => {
  if (!['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(e.key)) return;
  const list = all('#syncStrip button'),
    current = list.indexOf(e.target);
  if (current < 0) return;
  e.preventDefault();
  e.stopPropagation();
  const pos =
    e.key === 'Home'
      ? 0
      : e.key === 'End'
        ? list.length - 1
        : current + (e.key === 'ArrowRight' ? 1 : -1);
  if (!list[pos] || pos === current) return;
  list[pos].focus();
  const batch = syncBatch;
  if (batch?.plan) inspectSync(batch.plan.samples[pos], batch, true);
};
$('pauseSyncRead').onclick = () => pauseSync(syncBatch, 'manual');
function pauseSync(batch, reason = true) {
  if (!batch || !syncSheet.open || batch.committing) return;
  cancelSyncRead(batch, 'scanRun');
  cancelSyncRead(batch, 'planRun');
  resetSyncSample();
  batch.scan = batch.plan = null;
  batch.preferredSample = batch.sample;
  $('syncScan').hidden = true;
  $('syncStrip').replaceChildren();
  $('syncSkipped').hidden = true;
  text('syncCaption', '');
  text('syncStats', '');
  text('applySync', '等待预览');
  syncRecovery(batch, '', reason);
  if (reason === 'manual' || document.activeElement === document.body || document.activeElement === syncSheet)
    $('retrySync').focus({ preventScroll: true });
}
document.addEventListener('visibilitychange', () => {
  if (document.hidden && syncBatch && !syncBatch.previewReady && $('syncUnavailable').hidden)
    pauseSync(syncBatch);
});
async function scanSync(batch) {
  const run = batch.scanRun = syncReadPass();
  const { indices, revision } = batch.request;
  const bar = $('syncProgress');
  const current = () => syncBatch === batch && batch.scanRun === run && syncSheet.open;
  $('syncScan').hidden = false;
  bar.max = indices.length;
  bar.value = 0;
  text('scanStage', '读取照片信息');
  text('scanCount', '0 / ' + indices.length);
  text('scanHint', '预检只读，可继续调整参数。');
  try {
    while (bar.value < indices.length && current() && !document.hidden) {
      const chunk = indices.slice(bar.value, bar.value + 24);
      const res = await api('syncScan', {
        id: batch.id, revision, indices: chunk, adaptive: true, readId: run.readId,
      }, run.controller.signal);
      if (!current()) return;
      if (!Number.isInteger(res.checked) || res.checked < 1 || res.checked > chunk.length)
        throw Error('预检进度异常，请重新预检。');
      bar.value += res.checked;
      text('scanCount', bar.value + ' / ' + indices.length);
      const hint = resourceReason[res.reason];
      text('scanHint', hint ? hint + ' · 分批读取照片信息' : '预检只读，可继续调整参数。');
      if (res.restMs && bar.value < indices.length) {
        await new Promise(resolve => {
          const finish = () => { clearTimeout(timer); run.endRest = null; resolve(); };
          const timer = setTimeout(finish, res.restMs);
          run.endRest = finish;
        });
      }
    }
  } finally {
    if (batch.scanRun === run) {
      batch.scanRun = null;
      if (syncBatch === batch) $('syncScan').hidden = true;
    }
  }
}
function updateSyncReview(batch) {
  const failed = batch.failed.values().next().value;
  $('syncFailed').hidden = failed == null;
  $('syncReview').hidden = false;
  text('syncViewed', '已查看 ' + batch.viewed.size + ' / ' + batch.plan.samples.length);
  text('applySync', failed == null ? batch.applyLabel : '请先重试样片');
  text('syncFailedReason', failed == null ? '' :
    batch.failed.size + ' 张样片未能显示。请重试“' + job.rows[failed].name + '”或重新预检。');
  for (const b of $('syncStrip').children) {
    const i = +b.dataset.index;
    const status = batch.failed.has(i) ? '重试' : batch.viewed.has(i) ? '已看' : '';
    b.dataset.review = status;
    b.setAttribute('aria-label', b.title + (status ? ' · ' + status : ''));
  }
  $('retrySync').hidden = !batch.failed.size && !batch.plan.skipped.length;
  $('syncRetrySample').disabled = false;
  $('applySync').disabled = !syncReady(batch);
}
$('syncRetrySample').onclick = () => safe(async () => {
  const batch = syncBatch;
  if (!batch?.plan || batch.committing || !batch.failed.size) return;
  const i = batch.failed.values().next().value;
  const button = $('syncStrip').querySelector('[data-index="' + i + '"]');
  if (button) {
    button.focus();
    button.click();
  } else {
    batch.preferredSample = i;
    await refreshSync();
    if (batch === syncBatch && syncSheet.open)
      $('syncStrip').querySelector('[aria-pressed="true"]')?.focus();
  }
});
async function inspectSync(row, batch, keyboard = false) {
  if (!row || batch !== syncBatch || !batch.plan || batch.committing || !syncSheet.open) return;
  if (document.hidden) return pauseSync(batch);
  batch.sample = row.i;
  resetSyncSample();
  $('syncRetrySample').disabled = true;
  text('applySync', '等待预览');
  $('syncPair').setAttribute('aria-busy', 'true');
  const ticket = syncTicket;
  syncController = new AbortController();
  const { signal } = syncController;
  const caption =
    (row.i === batch.request.anchor ? '参考 · ' : '') +
    job.rows[row.i].name + ' · ' + row.shape +
    (row.changed ? ' · 将修改' : ' · 无变化') +
    (row.raw ? ' · RAW' : row.embedded ? ' · JPEG 主图' : '') +
    (row.cropped ? ' · 已裁切' : '') +
    (row.masked ? ' · 有蒙版' : '');
  text('syncCaption', caption + ' · 正在预览');
  const waiting = setTimeout(() => {
    if (!signal.aborted && ticket === syncTicket && batch === syncBatch && syncSheet.open)
      text('syncCaption', caption + ' · 正在生成前后对照，可切换样片或按 Esc 取消');
  }, 2400);
  for (const b of $('syncStrip').children) {
    const current = +b.dataset.index === row.i;
    press(b, current);
    b.tabIndex = current ? 0 : -1;
    if (current) b.scrollIntoView({ block: 'nearest', inline: 'nearest' });
  }
  try {
    // Holding an arrow moves focus immediately. Only decode once it settles.
    if (keyboard) {
      await new Promise(resolve => setTimeout(resolve, 110));
      if (signal.aborted) return;
    }
    const res = await fetch('/studio/preview', {
      method: 'POST',
      signal,
      headers: { 'Content-Type': 'application/json', 'X-PixCull-Studio': '1' },
      body: JSON.stringify({
        id: batch.id, indices: [row.i], revision: batch.request.revision, value: row.after,
        syncStamp: row.syncStamp, previewClient: syncPreviewClient, previewEpoch: ticket,
      }),
    });
    if (!res.ok || res.headers.get('Content-Type') !== 'application/octet-stream')
      throw Error('当前样片无法预览');
    const pair = await res.blob();
    if (signal.aborted) return;
    const header = new DataView(await pair.slice(0, 8).arrayBuffer());
    if (signal.aborted) return;
    const left = header.getUint32(0), right = header.getUint32(4);
    if (!left || !right || pair.size !== 8 + left + right)
      throw Error('同步对照不完整');
    const loaded = [];
    for (const [id, start, end] of [
      ['syncBefore', 8, 8 + left],
      ['syncAfter', 8 + left, pair.size],
    ]) {
      const url = URL.createObjectURL(pair.slice(start, end, 'image/jpeg'));
      syncURLs.push(url);
      $(id).src = url;
      loaded.push($(id).decode());
    }
    await Promise.all(loaded);
    if (ticket !== syncTicket || batch !== syncBatch || !syncSheet.open) return;
    text('syncCaption', caption);
    $('syncPair').removeAttribute('aria-busy');
    batch.previewReady = true;
    batch.failed.delete(row.i);
    batch.viewed.add(row.i);
    updateSyncReview(batch);
  } catch (e) {
    if (signal.aborted || ticket !== syncTicket || batch !== syncBatch) return;
    resetSyncSample();
    batch.failed.add(row.i);
    batch.viewed.delete(row.i);
    $('acceptSkips').checked = false;
    text('syncCaption', caption + ' · 渲染失败');
    updateSyncReview(batch);
  } finally {
    clearTimeout(waiting);
  }
}
async function refreshSync() {
  const batch = syncBatch;
  if (document.hidden) return pauseSync(batch);
  cancelSyncRead(batch, 'planRun');
  resetSyncSample();
  const ticket = syncTicket;
  text('applySync', '等待预览');
  batch.plan = null;
  syncRecovery(batch);
  $('syncStrip').replaceChildren();
  $('syncSkipped').hidden = true;
  $('syncSkipped').open = false;
  text('syncCaption', '');
  const fields = all('#syncFields input:checked').map((e) => e.value);
  batch.request.copyMasks = !$('syncMaskLabel').hidden && $('syncMaskCopy').checked;
  if (!fields.length && !batch.request.copyMasks) {
    cancelSyncRead(batch, 'scanRun');
    batch.scan = null;
    $('syncScan').hidden = true;
    return text('syncStats', '至少勾选一个参数');
  }
  text('syncStats', '正在检查照片方向和配方…');
  let plan;
  try {
    if (batch.request.indices.length > 64 && batch.request.indices.length <= 16384) {
      batch.scan ??= scanSync(batch);
      await batch.scan;
      if (ticket !== syncTicket || !syncSheet.open || syncBatch !== batch) return;
    }
    if (batch.request.indices.length > 64) {
      $('syncScan').hidden = false;
      text('scanStage', '核对同步范围');
      text('scanCount', batch.request.indices.length + ' 张');
      $('syncProgress').removeAttribute('value');
      text('scanHint', '正在复核原片和调整参数，尚未写入。');
    }
    const pass = batch.planRun = syncReadPass();
    try {
      plan = await api('syncPlan', {
        id: batch.id, ...batch.request, fields, recheck: batch.failed.values().next().value,
        adaptive: true, readId: pass.readId,
      }, pass.controller.signal);
    } finally {
      if (batch.planRun === pass) {
        batch.planRun = null;
        $('syncScan').hidden = true;
      }
    }
  } catch (err) {
    if (ticket !== syncTicket || !syncSheet.open || syncBatch !== batch) return;
    batch.scan = null;
    text('syncStats', '预检未完成');
    syncRecovery(batch, err.message);
    return;
  }
  if (ticket !== syncTicket || !syncSheet.open) return;
  batch.request.fields = fields;
  batch.plan = plan;
  batch.viewed.clear();
  for (const row of plan.skipped) batch.failed.delete(row.i);
  syncRecovery(batch);
  const skipped = $('syncSkipped');
  skipped.hidden = !plan.skipped.length;
  skipped.querySelector('summary').textContent = '跳过 ' + plan.skipped.length + ' 张 · 查看原因';
  skipped
    .querySelector('ul')
    .replaceChildren(...plan.skipped.map((x) => node('li', job.rows[x.i].name + ' · ' + x.reason)));
  text(
    'syncStats',
    plan.orientations.map((shape) => shape + ' ' + plan.counts[shape]).join(' / ') +
      (plan.embedded ? ' · 已识别内嵌缩略图 ' + plan.embedded + ' 张，仅处理主图' : '') +
      ' · 已裁切 ' +
      plan.cropped +
      ' · 有蒙版 ' +
      plan.masked +
      (plan.locked?.length ? ' · 已锁定 '+plan.locked.length+' 张' : '') +
      ' · 预计修改 ' +
      plan.changing.length +
      ' 张',
  );
  batch.applyLabel = batch.sizes
    ? plan.skipped.length
      ? '请先处理跳过项'
      : plan.changing.length
        ? '应用并检查输出'
        : '检查输出设置'
    : plan.changing.length
      ? '确认同步 ' + plan.changing.length + ' 张'
      : '无变化';
  for (const row of plan.samples) {
    const b = button('', () => inspectSync(row, batch));
    b.dataset.index = row.i;
    b.title = job.rows[row.i].name + ' · ' + row.shape +
      (row.i === batch.request.anchor ? ' · 参考' : '') +
      (row.changed ? ' · 将修改' : ' · 无变化');
    b.append(img(row.i));
    $('syncStrip').append(b);
  }
  updateSyncReview(batch);
  await inspectSync(
    plan.samples.find((row) => batch.failed.has(row.i)) ||
      plan.samples.find((row) => row.i === batch.preferredSample) ||
      plan.samples.find((row) => row.i !== active && row.changed) ||
      plan.samples[0],
    batch,
  );
}
function openSync(sizes = null, whiteOnly = false, temperature = 15) {
  if (!chosen.has(active) || (!sizes && chosen.size < 2))
    throw Error('请在胶片条按住 Shift 或 ⌘ / Ctrl 多选照片，包含当前参考照片');
  const indices = [...chosen];
  if (indices.some((i) => (sizes || i !== active) && editDrafts.has(draftKey(i))))
    throw Error('选中照片中还有其他未保存的调整，请先应用或移出选择');
  const fields = $('syncFields');
  const value = sizes ? { ...job.rows[active].recipe, temperature } : structuredClone(recipe);
  syncSheet.classList.toggle('pairedOutput', !!sizes);
  text('syncTitle', sizes ? '1 / 2　预览调色' : '同步调整');
  text(
    'syncHelp',
    sizes
      ? '只调整冷暖，保留各张的其他设置。应用后再确认输出，取消这一步不会改动配方。'
      : defaultSyncHelp,
  );
  fields.replaceChildren(node('legend', sizes ? '应用到选中照片' : '同步到其他照片'));
  $('syncProtection').hidden=!!sizes;
  $('syncMaskLabel').hidden=!!sizes || whiteOnly || !value.masks?.length;
  $('syncMaskCopy').checked=false;
  $('syncLockNumber').value='';
  $('syncLockNumber').max=job.rows.length;
  $('syncLocked').replaceChildren();
  text('syncLockHint','锁定帧保留原配方，取消不会应用任何变更。');
  for (const [k, label] of Object.entries({ ...editNames, curve:'16 位曲线', crop: '裁切、翻转与旋转' })) {
    if (sizes && k !== 'temperature') continue;
    if (whiteOnly && !['temperature', 'tint'].includes(k)) continue;
    if (['x', 'y', 'straighten'].includes(k) || (!(k in value) && k !== 'crop')) continue;
    const row = node('label'),
      ctl = node('input');
    ctl.type = 'checkbox';
    ctl.value = k;
    ctl.checked = k !== 'crop';
    ctl.disabled = !!sizes || whiteOnly;
    row.append(
      ctl,
      node('span', label),
      node('small', k === 'crop' ? value.aspect || '原比例' : String(value[k])),
    );
    fields.append(row);
  }
  syncBatch = {
    failed: new Set(),
    viewed: new Set(),
    id: job.id,
    sizes,
    request: { indices, anchor: active, value, revision: job.revision, locked: [] },
  };
  text(
    'syncSource',
    '参考 · ' +
      job.rows[active].name +
      '　/　已选 ' +
      indices.length +
      ' 张' +
      (sizes ? ' · 长边 ' + sizes.join(' + ') + ' px' : ''),
  );
  syncSheet.showModal();
  return refreshSync();
}
function changeSyncLock(index, protect) {
  if (!syncBatch || syncBatch.committing || !syncSheet.open) return;
  const batch=syncBatch, req=batch.request;
  if (!req.indices.includes(index) || req.anchor===index)
    return text('syncLockHint','请输入选区中的非参考帧号。');
  const set=new Set(req.locked);
  if (protect) set.add(index);
  else set.delete(index);
  req.locked=[...set].sort((a,b)=>a-b);
  batch.failed.delete(index);
  $('syncLockNumber').value='';
  text('syncLockHint','已锁定 '+set.size+' 帧 · 仅限本次同步');
  $('syncLocked').replaceChildren(...req.locked.map(i=>
    button('解锁帧 '+(i+1),()=>changeSyncLock(i,false))));
  safe(refreshSync);
}
$('syncLock').onclick=()=>changeSyncLock($('syncLockNumber').valueAsNumber-1,true);
$('syncMaskCopy').onchange=$('syncFields').onchange = () => safe(refreshSync);
$('applySync').onclick = () =>
  safe(async () => {
    const batch = syncBatch;
    if (!batch?.plan || batch.id !== job.id || batch.request.revision !== job.revision)
      throw Error('项目已改变，请重新预览');
    if (
      batch.sizes &&
      (batch.request.indices.length !== chosen.size ||
        !batch.request.indices.every((i) => chosen.has(i)))
    )
      throw Error('选区已变，请关闭并重新预览。');
    if (!syncReady(batch)) return;
    const controls = all(
      '#recipeSync [data-close],#syncFields,#syncProtection,#syncStrip button,#acceptSkips,#retrySync,#syncRetrySample',
    );
    batch.committing = true;
    controls.forEach((el) => (el.disabled = true));
    $('applySync').disabled = true;
    text('applySync', '正在应用…');
    try {
      if (batch.plan.changing.length) {
        const acknowledgedSkips = batch.plan.skipped.map((row) => row.i);
        try {
          await mutate('syncApply', { ...batch.request, token: batch.plan.token, acknowledgedSkips });
        } catch (err) {
          if (syncBatch !== batch || !syncSheet.open) return;
          resetSyncSample();
          batch.plan = null;
          batch.scan = null;
          $('syncStrip').replaceChildren();
          $('syncSkipped').hidden = true;
          text('syncStats', '请重新核对同步范围');
          text('syncCaption', '');
          text('applySync', '等待预览');
          syncRecovery(batch, err.message);
          return;
        }
        saveFeedback(
          '已同步 ' +
            batch.plan.changing.length +
            ' 张' +
            (acknowledgedSkips.length ? ' · 跳过 ' + acknowledgedSkips.length + ' 张' : '') +
            ' · 可撤销',
          'ok',
        );
      }
      if (syncBatch !== batch || !syncSheet.open) return;
      syncSheet.close();
      if (batch.sizes) {
        if (
          batch.plan.skipped.length ||
          batch.request.indices.length !== chosen.size ||
          !batch.request.indices.every((i) => chosen.has(i))
        )
          throw Error('选区有变化，请重新确认输出范围');
        lastHandoff = {
          id: job.id,
          revision: job.revision,
          order: job.itemOrder,
          indices: [...chosen],
          changed: batch.plan.changing.length > 0,
          sizes: batch.sizes,
          status: 'ready',
        };
        openOutput(batch.sizes, lastHandoff);
        text(
          'destination',
          '2 / 2　' +
            chosen.size +
            ' 张。' +
            (batch.plan.changing.length
              ? '已应用配方，关闭只取消输出，调色可撤销。'
              : '配方未变，关闭可取消输出。'),
        );
      }
    } finally {
      batch.committing = false;
      controls.forEach((el) => (el.disabled = false));
      if (syncBatch === batch && syncSheet.open && !batch.plan && !$('retrySync').hidden)
        $('retrySync').focus();
    }
  });

function activeMasks() {
  return (recipe.masks || []).filter((m) => m.enabled !== false && m.amount);
}
function refreshLayerEntry() {
  if ($('layerSheet').open) $('layerSheet').close();
  $('layerOpen').disabled = !activeMasks().length;
}

// Draft-only A/B. Fetch the overview and 1:1 patch in one request and only
// publish a pair after both states have decoded, even across rapid changes.
(() => {
  const sheet = $('layerSheet'), group = $('layerGroup'), point = $('layerPoint');
  const nav = $('layerNav'), figures = $('layerFigures');
  const groups = {
    texture: ['纹理', 'skin', 'detail'],
    blemish: ['瑕疵', 'spot'],
    light: ['光影', 'dodge', 'warm'],
    protect: ['痣与雀斑保护', 'protect'],
    skinArea: ['皮肤区域'], hairArea: ['发丝区域'], backgroundArea: ['背景边缘'],
  };
  let result, center, turn = 0, after = true, timer, snapshot;
  const key = () => JSON.stringify([job?.id, job?.revision, active, recipe]);
  const live = (id) => sheet.open && id === turn && key() === snapshot;
  function clear() {
    ++turn;
    clearTimeout(timer);
    result = null;
    figures.hidden = true;
    $('layerRetry').hidden = true;
    $('layerPatch').removeAttribute('src');
    $('layerOverview').removeAttribute('src');
  }
  function show(current) {
    if (!result || !live(turn)) return;
    after = current;
    const state = current ? result.after : result.before;
    const [x,y,w,h] = state.bounds, [width,height] = state.size;
    press($('layerAfter'), current);
    press($('layerBefore'), !current);
    const title = groups[group.value][0];
    const mode = current ? '当前效果' : '已关闭' + title;
    $('layerOverview').src = 'data:image/jpeg;base64,' + state.overview;
    $('layerPatch').src = 'data:image/png;base64,' + state.patch;
    $('layerOverview').alt = mode + ' · 全图';
    $('layerPatch').alt = mode + ' · 100% 局部';
    Object.assign(nav.querySelector('i').style, {
      left: x / width * 100 + '%', top: y / height * 100 + '%',
      width: w / width * 100 + '%', height: h / height * 100 + '%',
    });
    text('layerNote', mode + ' · ' + result.count + ' 笔 · 取景 ' + w + ' × ' + h +
      ' · ' + (result.changed ? result.changed.toLocaleString() + ' 个像素有变化' : '此处无变化'));
    if (result.texture)
      $('layerNote').append(' · 纹理高频均值 '+result.texture.join('% → ')+'%');
    figures.hidden = false;
  }
  async function load() {
    const id = ++turn;
    $('layerRetry').hidden = true;
    text('layerNote', '正在核对原尺寸细节…');
    try {
      const data = await api('layerProof', {
        itemOrder: job.itemOrder, indices: [active], value: recipe, layer: group.value, center,
      });
      if (!live(id)) return;
      await Promise.all([data.before, data.after].flatMap((s) =>
        ['data:image/jpeg;base64,' + s.overview, 'data:image/png;base64,' + s.patch].map((src) => {
          const image = new Image();
          image.src = src;
          return image.decode();
        })));
      if (!live(id)) return;
      result = data;
      show(after);
    } catch (err) {
      if (!live(id)) return;
      clear();
      text('layerNote', err.message);
      $('layerRetry').hidden = false;
    }
  }
  const locate = () => {
    const mask = recipe.masks[Number(point.value)];
    center = [mask.x, mask.y];
    clear();
    load();
  };
  function move(x, y) {
    if (!result || !live(turn)) return;
    center = [x, y].map((v) => Math.max(0, Math.min(1, v)));
    point.value = 'custom';
    ++turn;
    clearTimeout(timer);
    text('layerNote', '正在移动取景框…');
    timer = setTimeout(load, 160);
  }
  nav.onclick = (event) => {
    const box = nav.getBoundingClientRect();
    move((event.clientX - box.x) / box.width, (event.clientY - box.y) / box.height);
  };
  nav.onkeydown = (event) => {
    const d = { ArrowLeft:[-1,0], ArrowRight:[1,0], ArrowUp:[0,-1], ArrowDown:[0,1] }[event.key];
    if (!d || !result) return;
    event.preventDefault();
    const step = event.shiftKey ? 96 : 16;
    const [w,h] = result.after.size;
    move(center[0] + d[0] * step / w, center[1] + d[1] * step / h);
  };
  group.onchange = () => {
    const selected = recipe.masks.findIndex((m) =>
      m.enabled !== false && m.amount && (group.value.endsWith('Area') ? group.value===m.region+'Area' : groups[group.value].includes(m.tool)));
    point.value = String(selected);
    after = true;
    locate();
  };
  point.onchange = locate;
  $('layerBefore').onclick = () => show(false);
  $('layerAfter').onclick = () => show(true);
  $('layerRetry').onclick = load;
  sheet.addEventListener('close', () => {
    if (sheet.open) return;
    clear();
    snapshot = null;
    text('layerNote', '');
  });
  $('layerOpen').onclick = () => {
    if (!activeMasks().length || !detail) return;
    snapshot = key();
    group.replaceChildren();
    point.replaceChildren();
    for (const [id, [label, ...tools]] of Object.entries(groups)) {
      const n = activeMasks().filter((m) => id.endsWith('Area') ? id===m.region+'Area' : tools.includes(m.tool)).length;
      if (n) group.add(new Option(label + ' · ' + n + ' 笔', id));
    }
    for (const [i, m] of recipe.masks.entries()) {
      const name = $('maskTool').querySelector('option[value="' + m.tool + '"]').textContent;
      point.add(new Option((i+1) + ' · ' + name, String(i)));
    }
    const custom = new Option('自选位置', 'custom');
    custom.disabled = true;
    point.add(custom);
    sheet.showModal();
    group.onchange();
  };
})();
