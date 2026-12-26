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
  label.append(ctl, document.createTextNode(' ' + title));
  $('criteria').append(label);
}
$('multi').onclick = () => {
  const [op, keys] = filter.split(':');
  const values = ['or', 'and'].includes(op) ? keys.split(',').map(decodeURIComponent) : [filter];
  $('logic').value = op === 'and' ? 'and' : 'or';
  all('#criteria input').forEach((el) => (el.checked = values.includes(el.value)));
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
$('applyTag').onclick = () => $('tagDialog').showModal();
for (const label of [...marks, null]) {
  const b = button(colors[label] || label || '恢复原有标记', async () => {
    await mutate('label', { indices: [...chosen], value: label });
    $('tagDialog').close();
  });
  b.dataset.mark = label || '';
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
  pairIndices = indices;
  const list = $('peers');
  list.replaceChildren();
  $('compare').classList.toggle('many', indices.length > 2);
  for (const i of indices) {
    const r = job.rows[i],
      box = node('figure'),
      pane = node('div', null, 'pane'),
      photo = img(i, true);
    pane.append(photo);
    const b = button('优先这张', () => pairDecision('preferred', i));
    const caption = node('figcaption', r.name);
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
      if (!pairZoom) return;
      pane.setPointerCapture(e.pointerId);
      drag = [e.clientX, e.clientY, pane.scrollLeft, pane.scrollTop];
    };
    pane.onpointermove = (e) => {
      if (!drag) return;
      panPairs(
        (drag[2] + drag[0] - e.clientX + pane.clientWidth / 2) / pane.scrollWidth,
        (drag[3] + drag[1] - e.clientY + pane.clientHeight / 2) / pane.scrollHeight,
      );
    };
    pane.onlostpointercapture = () => (drag = null);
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
  await mutate('pair', { indices: pairIndices, value, winner });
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
let recipe = {},
  previewURL,
  previewTimer,
  previewEpoch = 0;
function drawRecipe() {
  for (const k in editNames) {
    $('edit-' + k).value = recipe[k] || 0;
    text('val-' + k, $('edit-' + k).value);
  }
  $('aspect').value = recipe.aspect || 'original';
  press($('flip'), recipe.mirror);
  text('turn', '旋转 ' + (recipe.rotate || 0) * 90 + '°');
}
function loadRecipe() {
  ++previewEpoch;
  clearTimeout(previewTimer);
  if (previewURL) {
    URL.revokeObjectURL(previewURL);
    previewURL = null;
  }
  recipe = { ...job.rows[active]?.recipe };
  drawRecipe();
  text('editStatus', Object.keys(recipe).length ? '当前已保存配方' : '原图 · 调节后预览');
  press($('before'), false);
  text('before', '查看原图');
}
function previewEdit() {
  const epoch = ++previewEpoch;
  clearTimeout(previewTimer);
  text('editStatus', '未保存 · 渲染中');
  press($('before'), false);
  text('before', '查看原图');
  previewTimer = setTimeout(
    () =>
      safe(async () => {
        if (!job || !detail || !visible.length) return;
        const response = await fetch('/studio/preview', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json', 'X-PixCull-Studio': '1' },
          body: JSON.stringify({ id: job.id, indices: [active], value: recipe }),
        });
        if (!response.ok) throw Error((await response.json()).error);
        const blob = await response.blob();
        if (epoch !== previewEpoch || !detail) return;
        if (previewURL) URL.revokeObjectURL(previewURL);
        previewURL = URL.createObjectURL(blob);
        $('big').src = previewURL;
        text('editStatus', '调整预览 · 尚未保存');
      }),
    150,
  );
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
    recipe[k] = +ctl.value;
    v.value = ctl.value;
    previewEdit();
  };
  ctl.ondblclick = () => {
    ctl.value = '0';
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
  recipe.aspect = $('aspect').value;
  previewEdit();
};
$('turn').onclick = () => {
  recipe.rotate = ((recipe.rotate || 0) + 1) % 4;
  drawRecipe();
  previewEdit();
};
$('flip').onclick = () => {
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
    $('big').src = '/studio/original/' + job.id + '/' + active;
  } else previewEdit();
  press($('before'), on);
  text('before', on ? '返回调整' : '查看原图');
};
$('saveEdit').onclick = () => safe(() => mutate('edit', { indices: [active], value: recipe }));
$('syncEdit').onclick = () => safe(() => mutate('edit', { indices: [...chosen], value: recipe }));
$('exportEdit').onclick = () => {
  text('destination', '将输出 ' + chosen.size + ' 张');
  $('renderOut').showModal();
};
$('writeOut').onclick = () =>
  safe(async () => {
    const b = $('writeOut');
    b.disabled = true;
    try {
      const res = await api('export', {
        indices: [...chosen],
        kind: $('format').value,
        side: +$('side').value,
      });
      text('destination', '已输出 ' + Object.keys(res.mapping).length + ' 张 · ' + res.directory);
      if (['confirmed', 'cancelled', 'mapping', 'deliveryPath'].some((id) => $(id).value.trim())) {
        text(
          'destination',
          $('destination').textContent + ' · 已保留原核对清单和路径，请手动切换成品目录',
        );
        return;
      }
      $('deliveryPath').value = res.directory;
      $('confirmed').value = Object.keys(res.mapping).join('\n');
      $('mapping').value = Object.entries(res.mapping)
        .map((a) => a.join('\t'))
        .join('\n');
      $('deliveryForm').oninput();
      text('checkSummary', '已预填输出清单，请以客户实际确认和取消记录为准。');
    } finally {
      b.disabled = false;
    }
  });
$('startWork').onclick = () => $('drop').scrollIntoView({ behavior: 'smooth' });
$('verifyDelivery').onclick = $('openDelivery').onclick = () => $('finished').showModal();
for (const [id, title] of Object.entries({
  confirmed: '确认名单',
  cancelled: '取消记录',
  mapping: '原片与成品映射',
})) {
  const label = node('label', title),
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
      $('saveCheck').disabled = true;
    });
  label.append(file, area);
  $('lists').append(label);
}
function lines(id) {
  return $(id)
    .value.split(/\r?\n/)
    .map((v) => v.trim())
    .filter(Boolean);
}
let checkRevision = 0;
$('deliveryForm').oninput = () => {
  ++checkRevision;
  $('saveCheck').disabled = true;
  text('checkSummary', '');
  $('matches').replaceChildren();
};
$('deliveryForm').onsubmit = (e) => {
  e.preventDefault();
  safe(async () => {
    $('saveCheck').disabled = true;
    const revision = ++checkRevision;
    const report = await api('delivery', {
      version: +$('releaseNumber').value,
      project: $('deliveryName').value,
      folder: $('deliveryPath').value,
      confirmed: lines('confirmed'),
      cancelled: lines('cancelled'),
      mapping: lines('mapping').map((s) => s.split(/\s*(?:→|=>|\t|,)\s*/)),
    });
    if (revision !== checkRevision) return;
    const labels = {
      missing: '缺片',
      cancelled: '已取消',
      cancelled_present: '取消后仍在',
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
        ' 项待处理。仅核对文件名，内容需人工确认。',
    );
    const panel = $('matches');
    panel.replaceChildren();
    for (const r of report.rows)
      panel.append(
        node(
          'p',
          labels[r.status] + '　' + (r.original || '') + ' → ' + (r.found.join(' / ') || r.expected),
        ),
      );
    $('saveCheck').disabled = false;
    $('saveCheck').onclick = () => download(report, 'pixcull-delivery');
  });
};

const samples = [
  '找出闭眼或过曝的照片',
  '婚礼精选 9 张',
  '把选中照片调亮 0.3 档',
  '只看未标记',
  'Show blurry photos',
  '白黒にする',
];
function assistant() {
  $('promptText').value = '';
  text('answer', '');
  $('execute').disabled = true;
  $('copilot').showModal();
  $('promptText').focus();
}
$('openCopilot').onclick = $('askPhoto').onclick = assistant;
$('promptText').oninput = () => {
  $('execute').disabled = true;
  text('answer', '');
};
for (const s of samples)
  $('examples').append(
    button(s, () => {
      $('promptText').value = s;
      interpret();
    }),
  );
function intent(input) {
  const s = input.trim().toLowerCase();
  if (
    !s ||
    /删除|移除|发给|不要|排除|除了|不是|不选|别|删除|delete|without|except|\bnot\b|以外|しない|除く/.test(
      s,
    )
  )
    throw Error('这条指令有歧义或不受支持，请换一种说法。');
  if (/核对成品|成品核对|verify delivery|納品確認/.test(s))
    return ['打开独立成品核对', () => $('finished').showModal()];
  if (!job) return ['请先导入照片或恢复项目，然后再下达指令。打开目录', () => $('openFolder').click()];
  if (/^(撤销|undo|元に戻す)$/.test(s)) return ['撤销上一步', () => mutate('undo')];
  if (/^(并排|比片|compare|比較)/.test(s)) return ['并排查看', pair];
  if (/输出|导出|export|書き出し/.test(s))
    return ['打开输出设置 · ' + chosen.size + ' 张', () => $('exportEdit').click()];
  const qty = s.match(/(\d+)\s*(?:张|枚|photos?)/) || s.match(/(?:pick|select|精选|选出)\s*(\d+)/);
  if (qty && /选|pick|select|選/.test(s)) {
    const count = +qty[1];
    if (count < 1 || count > job.total) throw Error('数量须在本项目照片总数内');
    const scene =
      Object.keys(scenes).find((k) => s.includes(scenes[k]) || s.includes(k)) || job.settings.scene;
    return [
      '打开' + scenes[scene] + '精选设置 · ' + count + ' 张，确认设置后再检测',
      () => {
        if (job.task) throw Error('已有任务，先完成检测');
        settings();
        fill({ ...job.settings, scene, count, select: true });
      },
    ];
  }
  const changes = {};
  const amount = Number(s.match(/\d+(?:\.\d+)?/)?.[0] || 0.3);
  if (/调亮|提亮|brighten|明るく|调暗|压暗|darken|暗く/.test(s))
    changes.exposure = (/调暗|压暗|darken|暗く/.test(s) ? -1 : 1) * amount;
  if (/暖|warmer|暖かく/.test(s)) changes.temperature = 15;
  if (/冷|cooler/.test(s)) changes.temperature = -15;
  if (/黑白|白黒|monochrome|black and white/.test(s)) changes.saturation = -100;
  if (Object.keys(changes).length) {
    if (!visible.length) throw Error('请选择照片');
    if (Math.abs(changes.exposure || 0) > 3) throw Error('曝光范围为 ±3 EV');
    const indices = /选中|selected|選択/.test(s) ? [...chosen] : [active];
    if (!indices.length) throw Error('请选择照片');
    return [
      '预览 ' +
        indices.length +
        ' 张 · ' +
        Object.entries(changes)
          .map(([k, v]) => editNames[k] + ' ' + v)
          .join(' / ') +
        '。请检查后点应用或同步。',
      () => {
        if (!detail) switchView(true);
        recipe = { ...recipe, ...changes };
        drawRecipe();
        previewEdit();
        if (matchMedia('(max-width:960px)').matches) $('work').classList.add('show');
      },
    ];
  }
  const filters = {
    eyes: /闭眼|closed eyes|blink|目を閉じ/,
    blur: /模糊|失焦|blur|ピンぼけ/,
    over: /过曝|overexpos|白飛び/,
    under: /欠曝|underexpos|黒つぶれ/,
    untagged: /无标签|未标记|untagged|未設定/,
    edited: /已精修|edited/,
    duplicate: /重复|duplicate|重複/,
    selected: /精选|picks|厳選/,
    all: /全部|show all|すべて/,
  };
  const keys = Object.keys(filters).filter((k) => filters[k].test(s));
  if (keys.length > 1 && keys.includes('all')) keys.splice(keys.indexOf('all'), 1);
  if (keys.length) {
    const logic = /同时|并且|且| and |かつ/.test(s) ? 'and' : 'or',
      key = keys.length === 1 ? keys[0] : logic + ':' + keys.join(',');
    return [
      '筛选 ' +
        keys.map((k) => facets[k] || '全部').join(logic === 'or' ? ' 或 ' : ' 且 ') +
        ' · ' +
        job.rows.filter((r) => match(r, key)).length +
        ' 张',
      () => changeFilter(key),
    ];
  }
  throw Error('没有识别到可执行指令。请从示例开始。');
}
function interpret() {
  $('execute').disabled = true;
  try {
    const [summary, apply] = intent($('promptText').value);
    text('answer', summary);
    $('execute').disabled = false;
    $('execute').onclick = () =>
      safe(async () => {
        $('copilot').close();
        await apply();
      });
  } catch (e) {
    text('answer', e.message);
  }
}
$('interpret').onclick = interpret;
$('promptText').onkeydown = (e) => {
  if (e.key === 'Enter' && !e.isComposing && !e.shiftKey) {
    e.preventDefault();
    interpret();
  }
};
safe(home);
