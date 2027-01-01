'use strict';

// Manual correspondence only. A detection index in one frame carries no
// identity in another. Nothing here is included in a project, export or log.
(() => {
  const sheet = $('peopleSheet'), stage = $('peoplePhoto'), board = $('peopleBoard');
  const failure = $('peopleFailure');
  const crop = $('peopleCrop'), focus = $('peopleFocus'), target = $('peopleTarget');
  const zoom = $('peopleZoom'), intent = $('peopleIntent');
  const light = $('peopleLight'), sample = $('peopleMeasure'), report = $('peopleToneResult');
  const edge = $('peopleEdge'), reason = $('peopleReason');
  const develop = $('peopleDevelop'), tonePin = $('peopleTonePin'), tonePins = $('peopleTonePins');
  const audit = $('peopleAudit'), auditScope = $('peopleAuditScope'), topic = $('peopleTopic');
  const ratings = { eyes: $('peopleEyes'), blur: $('peopleBlur') };
  const compare = $('peopleCompare'), matrix = $('peopleMatrix'), options = $('peopleOptions');
  const viewport = matrix.parentElement;
  const capacity = () => Math.min(6, Math.max(1, Math.floor((viewport.clientWidth - 76) / 126)));
  let columns = 6, pageSize = 5;
  const match = $('peopleMatch'), link = $('peopleLink'), pair = $('peoplePair');
  const anchorCrop = $('peopleAnchor'), candidateCrop = $('peopleCandidate');
  let pageStart = 0, proposed = null;
  const matches = $('peopleMatches'), tiles = $('peopleMatchTiles');
  const auditCrop = $('peopleAuditCrop');
  let matchPage = 0;
  let reviewTurn = 0, toneTurn = 0;
  let frames = [], position = 0, state = null, history = [], picture, start, identity;
  const current = () => state.groups.find((g) => g.id === state.id);
  const index = () => frames[position];
  const activeBox = () => current().boxes[index()];
  const status = (value) => text('peopleStatus', value);
  const name = (g) => '人物 ' + g.id;
  const group = (id) => ({ id, boxes: {}, gaps: {}, reference: null });
  const valid = () => state && sheet.open && identity === job?.id + ':' + job?.revision;
  // Detached canvases and pending image callbacks can outlive the dialog.
  const pendingTiles = new Set();
  function releaseImage(image) {
    if (!image) return;
    image.onload = image.onerror = null;
    image.removeAttribute('src');
  }
  function releaseStrip() {
    for (const image of pendingTiles) releaseImage(image);
    pendingTiles.clear();
    const rail = $('peopleStrip');
    for (const canvas of rail.querySelectorAll('canvas')) canvas.width = canvas.height = 0;
    rail.replaceChildren();
  }
  function clear() {
    ++reviewTurn;
    ++toneTurn;
    releaseImage(picture);
    releaseStrip();
    state = start = picture = identity = null;
    closeMatches();
    dismiss();
    $('peopleAssist').hidden = true;
    movePanel.hidden = true;
    movePanel.open = false;
    $('peopleRevoke').hidden = true;
    text('peopleMode', '');
    text('peopleGapCount', '');
    $('peopleGap').value = '';
    $('peopleGap').options[0].text = '尚未核对';
    $('peopleGapNext').disabled = true;
    $('peopleQueue').hidden = true;
    $('peopleQueueScope').value = 'all';
    $('peopleQueueNext').disabled = true;
    text('peopleQueueCount', '');
    edge.checked = false;
    reason.value = '';
    text('peopleCheck', '');
    resetAudit();
    compare.open = false;
    matrix.replaceChildren();
    options.replaceChildren();
    pageStart = 0;
    text('peopleCompareLabel', '');
    text('peopleRange', '');
    press($('peopleLead'), false);
    text('peopleLead', '设为临时主角');
    stage.style.width = '';
    stage.hidden = false;
    failure.hidden = true;
    frames = [];
    history = [];
    board.hidden = true;
    $('peopleConsent').hidden = false;
    for (const id of ['peoplePhoto', 'peopleFocus', 'peopleTarget',
      'peopleEvidence', 'peopleCoverage', 'peopleDetected', 'peopleFrame', 'peopleScope']) {
      $(id).replaceChildren();
    }
    zoom.value = 1;
    intent.selectedIndex = light.selectedIndex = 0;
    report.replaceChildren();
    series.open=false;
    clearSeries();
    press(filterSeries, false);
    stageChoice.value='delivered';
    $('personDelta').value='16';
    $('personLimit').value='1';
    tonePins.replaceChildren();
    $('peopleOutput').hidden = true;
    $('peopleOutputSize').replaceChildren();
    text('peopleToneBasis', '');
    press(tonePin, false);
    text('peopleTonePin', '固定此光源参考');
    $('peopleTone').open = false;
    crop.getContext('2d').clearRect(0, 0, crop.width, crop.height);
    status('');
  }
  $('peopleOpen').onclick = () => safe(() => {
    if (!chosen.size || chosen.size > 60) throw Error('请选择 1–60 张相邻照片核查。');
    clear();
    $('peopleManual').disabled = $('peopleStart').disabled = false;
    text('peopleScope', '已选 ' + chosen.size + ' 张 · 只读对照');
    sheet.showModal();
  });
  sheet.addEventListener('close', clear);
  window.addEventListener('pagehide', () => {
    if (sheet.open) sheet.close();
    clear();
  });
  $('peopleClear').onclick = () => {
    if (!confirm('清除本次分组、框选、复核意见、临时主角和参考帧？清除后无法撤销。')) return;
    clear();
    status('已清除本次核查。临时裁片和取样已移除。');
    text('peopleScope', '已选 ' + chosen.size + ' 张 · 只读对照');
    $('peopleManual').focus();
  };
  function begin(useDetections) {
    if (state || !sheet.open || !chosen.size || chosen.size > 60) return;
    identity = job.id + ':' + job.revision;
    frames = [...chosen].sort((a, b) => a - b);
    position = Math.max(0, frames.indexOf(active));
    state = { groups: [group(1)], id: 1, last: 1, lead: null, useDetections, topics: {} };
    $('peopleRevoke').hidden = !useDetections;
    text('peopleMode', useDetections ? '本次核查 · 已允许使用检测框' : '本次核查 · 只手动圈选');
    $('peopleConsent').hidden = true;
    board.hidden = false;
    draw();
    focus.focus({ preventScroll: true });
  }
  $('peopleStart').onclick = () => begin(true);
  $('peopleManual').onclick = () => begin(false);
  $('peopleRevoke').onclick = () => {
    if (!valid() || !state.useDetections) return;
    if (!confirm('切换为只手动圈选？本次全部分组、手动框、复核意见和撤销记录都会清除。原项目不受影响。')) return;
    clear();
    begin(false);
    status('检测框已停用，之前的核查内容已清除。');
  };
  function change(fn, refresh = draw) {
    if (!valid()) return clear();
    history.push({ state: structuredClone(state), position });
    $('peopleUndo').disabled = false;
    if (history.length > 24) history.shift();
    fn();
    refresh();
  }
  function unique(g, i, box) {
    if (box.person == null) return true;
    return !state.groups.some((other) => other !== g && other.boxes[i]?.person === box.person);
  }
  function assign(rect, person = null) {
    if (!valid() || !picture?.naturalWidth) return;
    if (person != null && !state.useDetections) return;
    if (!unique(current(), index(), { person })) return status('此人脸框已分配，请先拆出或移除。');
    change(() => {
      const old = activeBox();
      delete current().gaps[index()];
      current().boxes[index()] = {
        rect, person, zoom: old?.zoom || 1, intent: old?.intent || '常规合影',
        light: old?.light || '',
      };
      if (current().reference === index()) current().reference = null;
    });
  }
  $('peopleUndo').onclick = () => {
    if (!history.length || !valid()) return;
    ({ state, position } = history.pop());
    draw();
  };
  function add(move) {
    if (state.groups.length >= 20) return status('本次可对照 20 人，请分组核查。');
    change(() => {
      const other = group(++state.last);
      if (move) {
        other.boxes[index()] = activeBox();
        delete current().boxes[index()];
        if (current().reference === index()) current().reference = null;
      }
      state.groups.push(other);
      state.id = other.id;
    });
  }
  $('peopleAdd').onclick = () => add(false);
  $('peopleSplit').onclick = () => add(true);
  $('peopleMerge').onclick = () => {
    const destination = state.groups.find((g) => g.id === Number(target.value));
    if (!destination || destination === current()) return;
    const source = current();
    if (Object.keys(source.boxes).some((i) => destination.boxes[i]))
      return status('两组在同一张照片都有框，请先核实，不会覆盖。');
    if (source.reference !== null && destination.reference !== null)
      return status('两组都已有参考帧，请先取消其中一张。');
    for (const i of frames) {
      const a = source.gaps[i], b = destination.gaps[i];
      if ((a && destination.boxes[i]) || (b && source.boxes[i]) || (a && b && a !== b))
        return status('第 ' + (i + 1) + ' 张的未关联原因有冲突，请先核实再合并。');
    }
    const duplicate = Object.values(source.boxes).find((box) => box.pinned && pinned(destination, box.light) != null);
    if (duplicate) return status('两组都有' + duplicate.light + '参考，请先取消其中一张。');
    change(() => {
      Object.assign(destination.boxes, source.boxes);
      Object.assign(destination.gaps, source.gaps);
      destination.reference ??= source.reference;
      if (source.id === state.lead) state.lead = destination.id;
      state.groups = state.groups.filter((g) => g !== source);
      state.id = destination.id;
    });
  };
  $('peopleLead').onclick = () => change(() => {
    state.lead = state.lead === state.id ? null : state.id;
  });
  $('peopleRef').onclick = () => change(() => {
    current().reference = current().reference === index() ? null : index();
  });
  $('peopleRemove').onclick = () => change(() => {
    delete current().boxes[index()];
    if (current().reference === index()) current().reference = null;
  });
  focus.onchange = () => {
    state.id = Number(focus.value);
    draw();
  };
  const gap = $('peopleGap'), nextGap = $('peopleGapNext');
  const gapLabels = { absent: '本人未入镜', blocked: '遮挡无法判断', missed: '疑似漏检，待圈选' };
  const needsBox = (g, i) => !g.boxes[i] && (!g.gaps[i] || g.gaps[i] === 'missed');
  // Rebuild from the current manual groups on every change, including undo.
  // Keep no copies of boxes or references to groups after consent is withdrawn.
  function outstanding() {
    const missed = [], unknown = [];
    for (const g of state.groups)
      for (const [pos, frame] of frames.entries()) {
        if (!needsBox(g, frame)) continue;
        (g.gaps[frame] === 'missed' ? missed : unknown).push({ id: g.id, pos });
      }
    const scope = $('peopleQueueScope').value;
    const queue = scope === 'missed' ? missed : scope === 'unknown' ? unknown : missed.concat(unknown);
    const here = queue.findIndex(item => item.id === state.id && item.pos === position);
    const next = here < 0 ? queue[0] : queue.length > 1 && queue[(here + 1) % queue.length];
    return { scope, count: queue.length, missed: missed.length, target: next };
  }
  $('peopleQueueScope').onchange = () => {
    if (!valid()) return clear();
    renderGaps(current(),index());
  };
  $('peopleQueueNext').onclick = () => {
    if (!valid()) return clear();
    const { target } = outstanding();
    if (!target) return;
    state.id = target.id;
    position = target.pos;
    draw();
    if (!failure.hidden) $('peopleRetry').focus();
    else {
      stage.focus({ preventScroll: true });
      revealFrame();
    }
    status(name(current()) + ' · 第 ' + (position + 1) + ' 张 · ' +
      (gapLabels[current().gaps[index()]] || '尚未核对'));
  };
  function renderGaps(g, i) {
    gap.disabled = !!g.boxes[i];
    gap.value = g.gaps[i] || '';
    gap.options[0].text = gap.disabled ? '已关联' : '尚未核对';
    const pending = frames.filter(f => needsBox(g, f));
    const noted = frames.length - pending.length - Object.keys(g.boxes).length;
    nextGap.disabled = !pending.some(f => f !== i);
    text('peopleGapCount', name(g) + ' · 待核 ' + pending.length + ' 张 · 未入镜或遮挡 ' +
      noted + ' 张。未关联不计入覆盖。');
    const multi = state.groups.length > 1;
    $('peopleQueue').hidden = !multi;
    if (!multi) $('peopleQueueScope').value = 'all';
    const queue = multi ? outstanding() : {};
    $('peopleQueueNext').disabled = !queue.target;
    const subject = { all: '待核', missed: '疑似漏检', unknown: '尚未核对' }[queue.scope];
    const detail = queue.scope === 'all' && queue.missed ? ' · 含疑似漏检 ' + queue.missed + ' 处' : '';
    const hint = !queue.count ? ' · 此范围已查完' : !queue.target ? ' · 仅剩当前这处' : '';
    text('peopleQueueCount', multi ? '全部 ' + state.groups.length + ' 人 · ' + subject + ' ' +
      queue.count + ' 处' + detail + hint : '');
  }
  gap.onchange = () => {
    if (!valid()) return clear();
    if (activeBox()) return;
    change(() => {
      if (gap.value) current().gaps[index()] = gap.value;
      else delete current().gaps[index()];
    });
  };
  nextGap.onclick = () => {
    if (!valid()) return clear();
    for (let step = 1; step < frames.length; step++) {
      const next = (position + step) % frames.length;
      if (!needsBox(current(), frames[next])) continue;
      position = next;
      draw();
      stage.focus({preventScroll: true});
      revealFrame();
      return;
    }
  };
  function revealFrame() {
    // The controls may have scrolled the top of the portrait out of view.
    // Wait for its aspect ratio and keep keyboard focus on the navigation.
    const source = picture, started = performance.now();
    const reveal = () => {
      if (valid() && picture === source && source.naturalWidth && performance.now() - started < 1500) {
        stage.scrollIntoView({ block: 'nearest', behavior: 'instant' });
      }
    };
    if (source.complete) reveal();
    else source.addEventListener('load', reveal, { once: true });
  }
  $('peoplePrev').onclick = () => { position--; draw(); if (valid()) revealFrame(); };
  $('peopleNext').onclick = () => { position++; draw(); if (valid()) revealFrame(); };
  intent.onchange = () => change(() => {
    activeBox().intent = intent.value;
    delete activeBox().ratings;
  });
  const clamp = (n, max = 1) => Math.min(max, Math.max(0, n));
  function centered(x, y, width, height) {
    const left = clamp(x - width / 2, 1 - width), top = clamp(y - height / 2, 1 - height);
    return [left, top, left + width, top + height];
  }
  function pointer(e) {
    const r = picture.getBoundingClientRect();
    return [clamp((e.clientX - r.left) / r.width), clamp((e.clientY - r.top) / r.height)];
  }
  function bounds(rect) {
    const el = stage.querySelector('i');
    if (!el) return;
    el.hidden = !rect;
    if (!rect) return;
    const [x, y, r, b] = rect;
    Object.assign(el.style, { left: x * 100 + '%', top: y * 100 + '%',
      width: (r - x) * 100 + '%', height: (b - y) * 100 + '%' });
  }
  function selection(e) {
    const [x, y] = pointer(e);
    const dx = Math.abs(x - start.x), dy = Math.abs(y - start.y);
    return dx < 0.015 || dy < 0.015 ? centered(x, y, 0.22, 0.22)
      : [Math.min(x, start.x), Math.min(y, start.y), Math.max(x, start.x), Math.max(y, start.y)];
  }
  stage.onpointerdown = (e) => {
    if (!e.isPrimary || e.button || !picture?.naturalWidth || !valid()) return;
    const [x, y] = pointer(e);
    start = { x, y, id: e.pointerId };
    stage.setPointerCapture(e.pointerId);
  };
  stage.onpointermove = (e) => {
    if (start?.id === e.pointerId) bounds(selection(e));
  };
  stage.onpointercancel = stage.onlostpointercapture = (e) => {
    if (start?.id !== e.pointerId) return;
    start = null;
    if (valid()) bounds(activeBox()?.rect);
  };
  stage.onpointerup = (e) => {
    if (start?.id !== e.pointerId) return;
    const rect = selection(e);
    start = null;
    assign(rect);
  };
  stage.onkeydown = (e) => {
    if (!valid() || e.metaKey || e.ctrlKey || e.altKey) return;
    if (e.key === 'PageUp' || e.key === 'PageDown') {
      e.preventDefault();
      const step = e.key === 'PageUp' ? -1 : 1;
      if (e.shiftKey) {
        const person = state.groups[state.groups.indexOf(current()) + step];
        if (!person) return;
        state.id = person.id;
      } else {
        if (frames[position + step] == null) return;
        position += step;
      }
      draw();
      if (valid()) revealFrame();
      status(name(current()) + ' · ' + $('peopleFrame').textContent + ' · ' + proof(index(), activeBox()));
      return;
    }
    const direction = { ArrowLeft: [-1,0], ArrowRight: [1,0], ArrowUp: [0,-1], ArrowDown: [0,1],
      '+': [0,0], '=': [0,0], '-': [0,0], Enter: [0,0] }[e.key];
    if (!direction) return;
    e.preventDefault();
    const [x, y, r, b] = activeBox()?.rect || centered(0.5, 0.5, 0.22, 0.22);
    const delta = e.key === '-' ? -0.025 : ['+', '='].includes(e.key) ? 0.025 : 0;
    assign(centered((r + x) / 2 + direction[0] * 0.02, (b + y) / 2 + direction[1] * 0.02,
      Math.max(0.03, clamp(r - x + delta)), Math.max(0.03, clamp(b - y + delta))));
  };
  function paintCrop(canvas, source, box) {
    const ctx = canvas.getContext('2d');
    ctx.clearRect(0, 0, canvas.width, canvas.height);
    if (!box || !source?.naturalWidth) return;
    const [x, y, r, b] = box.rect;
    const w = source.naturalWidth, h = source.naturalHeight;
    const side = Math.max(1, Math.max(w * (r - x), h * (b - y)) / box.zoom);
    ctx.drawImage(source, w * (r + x) / 2 - side / 2, h * (b + y) / 2 - side / 2,
      side, side, 0, 0, canvas.width, canvas.height);
  }
  zoom.oninput = () => {
    if (!valid() || !activeBox()) return;
    activeBox().zoom = Number(zoom.value);
    paintCrop(crop, picture, activeBox());
    syncRatings();
  };
  zoom.onchange = () => { if (valid()) strip(); };
  function detection(i, box) {
    if (!state?.useDetections || box?.person == null) return null;
    return job.rows[i].persons?.[box.person];
  }
  function proof(i, box) {
    if (!box) return '未关联';
    if (box.intent !== '常规合影') return box.intent + ' · 需人工确认';
    const person = detection(i, box);
    if (!person) return '手动框 · 未评分';
    const eyes = person.eyes === 'risk' ? '闭眼风险' : '眼部' + (states[person.eyes] || '未测');
    const detail = person.blur === 'risk' ? '模糊风险' : '清晰度' + (states[person.blur] || '未测');
    return eyes + ' · ' + detail;
  }
  light.onchange = () => change(() => {
    const box = activeBox();
    box.light = light.value;
    delete box.pinned;
    delete box.measurement;
    delete box.proof;
    delete box.delivered;
  });
  function pinned(g, source) {
    if (!source) return null;
    return frames.find((i) => g.boxes[i]?.pinned && g.boxes[i].light === source) ?? null;
  }
  function toneBase(g, box) {
    return pinned(g, box?.light) ?? g.reference;
  }
  tonePin.onclick = () => {
    if (!valid()) return clear();
    const g = current(), box = activeBox();
    if (!box?.measurement || !picture?.naturalWidth) return;
    const previous = pinned(g, box.light);
    change(() => {
      if (previous != null) delete g.boxes[previous].pinned;
      if (previous !== index()) box.pinned = true;
    });
  };
  function showPins(g, box) {
    tonePins.replaceChildren();
    for (const i of frames) {
      const entry = g.boxes[i];
      if (!entry?.pinned) continue;
      const locate = button(entry.light + ' · #' + (i + 1), () => inspect(g, i));
      press(locate, i === index());
      tonePins.append(locate);
    }
    const ref = pinned(g, box?.light);
    tonePin.disabled = !box?.measurement || !picture?.naturalWidth;
    press(tonePin, ref === index());
    tonePin.textContent = ref === index() ? '取消此光源参考' :
      ref != null ? '替换此光源参考 #' + (ref + 1) : '固定此光源参考';
    text('peopleToneBasis', ref != null ? '仅用于' + name(g) + '的' + box.light + '照片。' :
      '未固定时仅比较同光源的人物参考帧。重画框或更换光源后需重新取样。');
  }
  // Only retain aggregate preview measurements in this temporary board.
  // Never sample nearby frames automatically, even for the same person.
  sample.onclick = () => {
    if (!valid() || !activeBox()?.light || !picture?.naturalWidth) return;
    const [x, y, right, bottom] = activeBox().rect;
    const w = picture.naturalWidth, h = picture.naturalHeight;
    const width = Math.floor(w * (right - x)), height = Math.floor(h * (bottom - y));
    if (Math.min(width, height) < 6) {
      report.textContent = '区域不足 6 像素，请扩大取样框。';
      return;
    }
    const patch = node('canvas');
    // Inspect actual preview pixels, striding large patches to bound work.
    const step = Math.max(1, Math.ceil(Math.max(width, height) / 128));
    patch.width = Math.floor(width / step);
    patch.height = Math.floor(height / step);
    const sums = [0, 0, 0], count = patch.width * patch.height;
    let data, clipped = 0;
    try {
      const ctx = patch.getContext('2d');
      ctx.imageSmoothingEnabled = false;
      ctx.drawImage(picture, Math.floor(w * x), Math.floor(h * y), width, height,
        0, 0, patch.width, patch.height);
      data = ctx.getImageData(0, 0, patch.width, patch.height).data;
      for (let n = 0; n < data.length; n += 4) {
        for (let c = 0; c < 3; c++) sums[c] += data[n + c];
        if (Math.max(data[n], data[n + 1], data[n + 2]) === 255) clipped++;
      }
    } catch {
      status('未能读取当前框的颜色。原有取样未变，请重试。');
      return;
    } finally {
      data?.fill(0);
      patch.width = patch.height = 0;
    }
    const rgb = sums.map((n) => n / count);
    const luma = rgb[0] * 0.2126 + rgb[1] * 0.7152 + rgb[2] * 0.0722;
    change(() => {
      activeBox().measurement = { rgb, luma, clipped: 100 * clipped / count, count };
      delete activeBox().proof;
      delete activeBox().delivered;
    });
    status('本次取样已更新，临时像素已清除。');
  };
  const fileCheck = $('peopleOutputCheck'), sizeChoice = $('peopleOutputSize');
  function setupReadback(box) {
    const batch = activeBatch();
    $('peopleOutput').hidden = !batch;
    sizeChoice.replaceChildren();
    for (const [i, side] of (batch?.sides || []).entries())
      sizeChoice.add(new Option('长边上限 ' + side + ' px', String(i)));
    const preferred = box?.delivered?.variant ?? box?.requestedVariant ?? 0;
    sizeChoice.value = String(preferred < sizeChoice.length ? preferred : 0);
    fileCheck.disabled = !batch || !box?.measurement || !picture?.naturalWidth || !failure.hidden;
    sizeChoice.disabled = fileCheck.disabled || batch?.sides.length === 1;
  }
  // Never put a delivered crop in the correspondence state or its undo stack.
  // A new point always rechecks the two files and the selected export variant.
  function edgeLoupe(box, output) {
    const loupe = node('details', null, 'edgeLoupe');
    const caption = node('summary', '查看成品边缘');
    const select = node('select'), tools = node('section'), frame = node('section');
    const view = node('span'), details = node('small'), message = node('small');
    const points = edgeNames;
    select.setAttribute('aria-label', '原图框取样点');
    points.forEach((label, i) => select.add(new Option('原框 · ' + label, String(i))));
    select.value = '1';
    message.setAttribute('role', 'status');
    let scale = 1, color = false, seq = 0, crop;
    const zoomIn = button('200%', () => {
      scale = scale === 1 ? 2 : 1;
      zoomIn.textContent = scale === 1 ? '200%' : '100%';
      render();
    });
    const mark = button('标出剪切', () => {
      color = !color;
      press(mark, color);
      render();
    });
    press(mark, false);
    const opened = new Set();
    const navigator = node('nav', null, 'edgeGrid');
    navigator.setAttribute('aria-label', '原框九点剪切像素');
    const note = node('small');
    const toggle = button('九点分布', () => {
      navigator.hidden = !navigator.hidden;
      toggle.setAttribute('aria-expanded', String(!navigator.hidden));
    });
    toggle.setAttribute('aria-expanded', 'false');
    navigator.hidden = true;
    const cells = points.map((name, i) => {
      const cell = button(name, () => {
        if (i === Number(select.value)) return;
        select.value = String(i);
        return load();
      });
      cell.onkeydown = (event) => {
        const delta = { ArrowLeft: -1, ArrowRight: 1, ArrowUp: -3, ArrowDown: 3 }[event.key];
        if (!delta || event.altKey || event.metaKey || event.ctrlKey) return;
        event.preventDefault();
        const next = i + delta;
        if (Math.abs(delta) === 1 && Math.floor(next / 3) !== Math.floor(i / 3)) return;
        cells[next]?.focus();
      };
      return cell;
    });
    navigator.append(...cells, note);
    function showSamples(patch) {
      const samples = patch.samples;
      if (!Array.isArray(samples) || samples.length !== points.length || samples.some((sample) =>
        !Number.isInteger(sample?.pixels) || sample.pixels < 1 || sample.pixels > 33 * 33 ||
        !Number.isInteger(sample.limited) || sample.limited < 0 || sample.limited > sample.pixels
      )) throw Error('取样读数不完整，请重新回读。');
      const position = samples[patch.point].focus;
      if (!Array.isArray(position) || position[0] !== patch.focus[0] || position[1] !== patch.focus[1])
        throw Error('取样点已变化，请重新回读。');
      opened.add(patch.point);
      cells.forEach((cell, i) => {
        const { limited, pixels } = samples[i];
        const value = limited + '/' + pixels;
        cell.dataset.limited = String(limited > 0);
        cell.dataset.visited = String(opened.has(i));
        cell.setAttribute('aria-current', String(i === patch.point));
        const seen = opened.has(i) ? '已打开' : '未打开';
        cell.setAttribute('aria-label', points[i] + '，剪切像素 ' + value + '，' + seen);
        cell.replaceChildren(node('b', points[i]), node('span', value));
      });
      note.textContent = '已打开 ' + opened.size + ' / 9 · 按原框方位排列。每点最多 33 × 33 像素，' +
        '显示触顶或触底的像素数 / 取样数。相邻区域可能重叠。';
    }
    function render() {
      if (!crop) return;
      const [w, h] = crop.size;
      const x = crop.focus[0] - crop.origin[0] + 0.5;
      const y = crop.focus[1] - crop.origin[1] + 0.5;
      view.style.width = w * scale + 'px';
      view.style.height = h * scale + 'px';
      view.style.setProperty('--aim-x', (x / w) * 100 + '%');
      view.style.setProperty('--aim-y', (y / h) * 100 + '%');
      view.lastElementChild.hidden = !color;
      frame.scrollLeft = x * scale - frame.clientWidth / 2;
      frame.scrollTop = y * scale - frame.clientHeight / 2;
      details.textContent = w + ' × ' + h + ' px · ' + scale * 100 + '% · ' +
        '触顶 ' + crop.high + ' · 触底 ' + crop.low + ' · 两者 ' + crop.both;
      message.textContent = color ? '橙红为触顶，蓝为触底，紫为两者。按成品原生通道统计。' :
        '查看框内外交界处的发丝、眼镜和光晕。计数含框外像素，预览为 8 位。';
    }
    async function load() {
      const serial = ++seq, turn = toneTurn, point = Number(select.value);
      crop = null;
      view.replaceChildren();
      details.textContent = message.textContent = '';
      zoomIn.disabled = mark.disabled = frame.hidden = true;
      navigator.setAttribute('aria-busy', 'true');
      for (const [i, cell] of cells.entries()) {
        cell.removeAttribute('aria-current');
        cell.removeAttribute('data-limited');
        cell.removeAttribute('data-visited');
        cell.removeAttribute('aria-label');
        cell.replaceChildren(node('b', points[i]), node('span', '…'));
      }
      note.textContent = '';
      if (!loupe.open || !valid() || box !== activeBox() || output !== box.delivered) return;
      const pending = () => valid() && turn === toneTurn && seq === serial && loupe.open &&
        loupe.isConnected && box === activeBox() && output === box.delivered;
      message.textContent = '正在核对成品与原片…';
      try {
        const result = await readback(index(), box, output.batch, output.variant, point);
        if (!pending()) return;
        const patch = result.detail;
        if (patch?.point !== point || result.variant !== output.variant || result.batch !== output.batch)
          throw Error('成品或位置已变化，请重新回读。');
        const image = new Image(), overlay = new Image();
        image.alt = '成品局部 · 原图框' + points[point];
        overlay.alt = '';
        image.src = 'data:image/png;base64,' + patch.image;
        overlay.src = 'data:image/png;base64,' + patch.limits;
        await Promise.all([image.decode(), overlay.decode()]);
        if (!pending()) return;
        showSamples(patch);
        navigator.removeAttribute('aria-busy');
        crop = patch;
        view.replaceChildren(image, overlay);
        frame.hidden = mark.disabled = zoomIn.disabled = false;
        render();
      } catch (error) {
        if (pending()) invalidateOutput(box, error.message || '局部预览失败，请重新回读成品。');
      }
    }
    loupe.ontoggle = select.onchange = load;
    tools.append(select, zoomIn, mark, toggle);
    frame.tabIndex = 0;
    frame.hidden = true;
    frame.setAttribute('aria-label', '成品像素，可用方向键平移');
    frame.append(view);
    loupe.append(caption, tools, navigator, frame, details, message);
    return loupe;
  }
  function readback(i, box, batch, variant, edgePoint) {
    return api('outputTone', { indices:[i], itemOrder:job.itemOrder, rect:box.rect, batch, variant, edgePoint,
      basis:'oriented-original' });
  }
  function invalidateOutput(box, message) {
    // A modified file can invalidate an older review in the undo stack too.
    box.outputIssue = message;
    delete box.delivered;
    delete box.review;
    // Preserve unrelated manual associations and their undo history.
    for (const snapshot of history) {
      for (const group of snapshot.state.groups) {
        for (const previous of Object.values(group.boxes)) {
          if (previous.delivered) {
            previous.outputIssue = '成品需要重新回读。';
            delete previous.delivered;
            delete previous.review;
          }
        }
      }
    }
    showTone(current(), activeBox());
    refreshReview();
    status(message);
  }
  sizeChoice.onchange = () => {
    if (!valid()) return clear();
    const box = activeBox(), value = sizeChoice.value;
    if (!box) return;
    box.requestedVariant = Number(value);
    if (box.delivered) box.outputIssue = '已更换规格，请回读对应成品。';
    delete box.delivered;
    delete box.review;
    showTone(current(), box);
    refreshReview();
  };
  fileCheck.onclick = async () => {
    const batch = activeBatch();
    if (!valid() || !activeBox()?.measurement || !picture?.naturalWidth || !batch) return;
    const box = activeBox(), turn = ++toneTurn;
    fileCheck.disabled = sizeChoice.disabled = develop.disabled = true;
    const pending = () => valid() && turn === toneTurn && box === activeBox();
    status('正在核对原片和成品摘要…');
    try {
      const result = await readback(index(), box, batch.batch, Number(sizeChoice.value));
      if (!pending()) return;
      change(() => { box.delivered = result; delete box.outputIssue; });
      status('已读取本机成品，未修改照片。');
    } catch (error) {
      if (pending()) invalidateOutput(box, error.message);
    }
  };
  develop.onclick = async () => {
    if (!valid() || !activeBox()?.measurement || !picture?.naturalWidth) return;
    const box = activeBox(), turn = ++toneTurn;
    develop.disabled = true;
    status('正在使用已存配方核对同一位置…');
    const pending = () => valid() && turn === toneTurn && activeBox() === box;
    try {
      const proof = await api('toneProof', {
        indices: [index()], rect: [...box.rect], itemOrder: job.itemOrder, basis:'oriented-original',
      });
      if (!pending()) return;
      change(() => { box.proof = proof; delete box.proofIssue; });
    } catch (err) {
      if (!pending()) return;
      delete box.proof;
      box.proofIssue = err.message;
      delete box.review;
      showTone(current(), box);
      refreshReview();
      status(err.message);
    }
  };
  function toneChip(m) {
    const chip = node('i');
    chip.setAttribute('aria-hidden', 'true');
    chip.style.background = 'rgb(' + m.rgb.map(Math.round).join(',') + ')';
    if (m.space === 'P3') {
      if (CSS.supports('color', 'color(display-p3 1 0 0)'))
        chip.style.background = 'color(display-p3 ' + m.rgb.map(v => v / 255).join(' ') + ')';
      else chip.hidden = true;
    }
    return chip;
  }
  function showTone(g, box) {
    ++toneTurn;
    setupReadback(box);
    showPins(g, box);
    develop.disabled = !box?.measurement || !picture?.naturalWidth;
    light.disabled = !box;
    light.value = box?.light || '';
    sample.disabled = !box?.light || !picture?.naturalWidth;
    const measurement = box?.measurement;
    report.replaceChildren();
    if (!measurement) {
      report.textContent = !box ? '先框选需要核查的区域。' : box.light
        ? '当前区域尚未取样。移动框或更换光源后，请重新取样。' : '请选择光源后取样。';
      return;
    }
    for (const issue of [box.proofIssue, box.outputIssue]) {
      if (issue) report.append(node('small', issue, 'toneAlert'));
    }
    const projected = box.delivered?.polygon ? box.delivered : box.proof;
    if (projected?.polygon) {
      const figure = node('figure', null, 'toneMap'), grid = node('span'), patch = node('b');
      const [w,h] = projected.size;
      grid.style.aspectRatio = w+' / '+h;
      grid.style.width = Math.min(110,100*w/h)+'px';
      patch.style.clipPath = 'polygon('+projected.polygon.map(([x,y]) =>
        (x*100).toFixed(4)+'% '+(y*100).toFixed(4)+'%').join(',')+')';
      grid.append(patch);
      grid.setAttribute('aria-hidden','true');
      const [x,y] = projected.polygon.reduce(([a,b],[u,v]) => [a+25*u,b+25*v],[0,0]);
      const caption = node('figcaption');
      caption.append(node('strong', (projected === box.delivered ? '成品' : '调色后')+'取样位置'),
        node('small', '中心距左 '+x.toFixed(1)+'% · 距顶 '+y.toFixed(1)+'%'),
        node('small', '仅统计色块内的像素，已按构图换算。'));
      figure.append(grid,caption);
      report.append(figure);
    }
    const basis = toneBase(g, box), base = g.boxes[basis];
    const readout = (label, m) => {
      const line = node('div');
      line.append(toneChip(m), node('strong', label), node('span', '亮度 ' + m.luma.toFixed(1) +
        ' · 单通道触顶 ' + m.clipped.toFixed(1) + '%'), node('small',
        'RGB ' + m.rgb.map((v) => v.toFixed(1)).join(' / ') + ' · ' + m.count + ' 点'));
      report.append(line);
    };
    const signed = (n) => (n > 0 ? '+' : '') + n.toFixed(1);
    readout('当前 #' + (index() + 1) + ' · ' + box.light, measurement);
    if (box.proof) {
      const { before, after, side } = box.proof;
      readout('调色前', before);
      readout('调色后', after);
      report.append(node('p', '已存调色 · 长边 ' + side + ' 像素 · 亮度变化 ' +
        signed(after.luma - before.luma) + ' · RGB 变化 ' +
        after.rgb.map((v, i) => signed(v - before.rgb[i])).join(' / ') +
        ' · 触顶变化 ' + signed(after.clipped - before.clipped) + ' 个百分点'));
    }
    const output = box.delivered;
    if (output) {
      report.append(edgeLoupe(box, output));
      readout('成品 · ' + output.size.join(' × '), output);
      const space = output.space === 'P3' ? 'Display P3' : 'sRGB';
      report.append(node('small', '原尺寸 '+space+' · 任一通道触底 ' + output.black.toFixed(1) + '%'));
      if (output.space === 'P3') report.append(node('small','读数来自原生 P3 通道。亮度为通道加权值，屏幕显示可能有色差。'));
      const ref = base?.delivered;
      if (base !== box && base?.light === box.light) {
        if (ref && ref.batch === output.batch && ref.variant === output.variant && ref.space === output.space) {
          report.append(node('p', '成品与同光源参考亮度差 ' + signed(output.luma - ref.luma) +
            ' · RGB 差 ' + output.rgb.map((v, i) => signed(v - ref.rgb[i])).join(' / ') +
            ' · 触顶变化 ' + signed(output.clipped - ref.clipped) + ' 个百分点'));
        } else report.append(node('small', '请在参考帧回读同一批次、同一尺寸的成品。'));
      }
    }
    if (box === base) {
      report.append(node('small', '此框已用作参考。切换到同一人物的另一张照片后取样。'));
    } else if (!base?.measurement) {
      report.append(node('small', '请固定此光源参考，或为此人设置并取样一张参考帧。'));
    } else if (base.light !== box.light) {
      report.append(node('small', '光源或造型不同，已跳过比较。'));
    } else {
      readout('参考 #' + (basis + 1) + ' · ' + base.light, base.measurement);
      if (box.proof && base.proof) {
        const a = box.proof.after, b = base.proof.after;
        report.append(node('p', '调色后与参考帧亮度差 ' + signed(a.luma - b.luma) +
          ' · RGB 差 ' + a.rgb.map((v, i) => signed(v - b.rgb[i])).join(' / ')));
      }
      report.append(node('p', '原图亮度差 ' + signed(measurement.luma - base.measurement.luma) +
        ' · RGB 差 ' + measurement.rgb.map((v, i) => signed(v - base.measurement.rgb[i])).join(' / ')));
    }
  }
  // These judgements belong to temporary boxes, independently of the gallery's
  // annotations. Do not infer ground truth from an exception or a scene setting.
  const axes = Object.keys(ratings);
  const topics = { '': '未指定', ...scenes };
  for (const [key, label] of Object.entries(topics)) topic.add(new Option(label, key));
  for (const field of Object.values(ratings)) {
    for (const [key, label] of Object.entries({ '': '待核对', ok: '符合意图，可用', bad: '有问题', skip: '无法判断' }))
      field.add(new Option(label, key));
  }
  function clearAuditCrop() {
    auditCrop.hidden = true;
    auditCrop.getContext('2d').clearRect(0, 0, auditCrop.width, auditCrop.height);
  }
  function resetAudit() {
    clearAuditCrop();
    audit.open = $('peopleAuditHelp').open = false;
    audit.hidden = true;
    for (const field of [topic, auditScope, ...Object.values(ratings)]) field.selectedIndex = 0;
    for (const id of ['peopleAuditTarget', 'peopleAuditHint', 'peopleAuditCount', 'peopleAuditBadge', 'peopleAuditReport'])
      $(id).replaceChildren();
  }
  function topicAt(i) {
    const key = state.topics[i] ?? job.summary?.profile ?? job.settings?.scene;
    return Object.hasOwn(topics, key) ? key : '';
  }
  function syncRatings() {
    if (!valid() || !state.useDetections || !audit.open) return;
    const box = activeBox();
    topic.value = topicAt(index());
    auditCrop.hidden = !box || !picture?.naturalWidth || !failure.hidden;
    paintCrop(auditCrop, picture, box);
    for (const key of axes) {
      ratings[key].disabled = !box || !picture?.naturalWidth || !failure.hidden;
      ratings[key].value = box?.ratings?.[key] || '';
    }
    const face = detection(index(), box);
    const hint = !box ? '请先关联或圈选当前人物。' : !failure.hidden ? '请重试预览后再核对。' :
      !picture?.naturalWidth ? '正在载入局部预览…' : !face ? '手动框无检测值，仅计入未判。' :
      '原始提示 · 眼部' + (states[face.eyes] || '未测') + '，清晰度' + (states[face.blur] || '未测');
    text('peopleAuditHint', hint);
    text('peopleAuditTarget', name(current()) + ' · #' + (index() + 1) + (box ? ' · ' + box.intent : ''));
  }
  function emptyAxis() {
    return { unknown: [], falseAlarm: [], missed: [], ok: 0, bad: 0 };
  }
  function auditTotals() {
    const groups = state.groups.filter((g) => auditScope.value === 'all' ||
      (auditScope.value === 'lead' ? state.lead === g.id : g === current()));
    const byScene = new Map(), pending = [];
    let count = 0;
    for (const i of frames) {
      for (const g of groups) {
        const box = g.boxes[i];
        if (!box) continue;
        const scene = topicAt(i), person = detection(i, box), point = { g, i };
        if (!byScene.has(scene)) byScene.set(scene, { total: 0, eyes: emptyAxis(), blur: emptyAxis() });
        const row = byScene.get(scene);
        row.total++;
        count++;
        if (axes.some((key) => !box.ratings?.[key])) pending.push(point);
        for (const key of axes) {
          const observed = person?.[key], actual = box.ratings?.[key], score = row[key];
          if (observed !== 'clear' && observed !== 'risk') score.unknown.push(point);
          else if (actual === 'ok') {
            score.ok++;
            if (observed === 'risk') score.falseAlarm.push(point);
          } else if (actual === 'bad') {
            score.bad++;
            if (observed === 'clear') score.missed.push(point);
          }
        }
      }
    }
    return { count, byScene, pending };
  }
  function visitIssue(list) {
    if (!valid()) return clear();
    const here = list.findIndex(({ g, i }) => g === current() && i === index());
    const next = list[(here + 1) % list.length];
    if (next) inspect(next.g, next.i);
  }
  function metric(title, items, n, context) {
    const part = items.length + ' / ' + n;
    const value = n ? (100 * items.length / n).toLocaleString('zh-CN', { maximumFractionDigits: 1 }) + '%' : '—';
    const cell = items.length ? button('', () => visitIssue(items)) : node('div');
    cell.className = 'peopleMetric';
    cell.append(node('span', title), node('strong', value), node('small', part));
    if (items.length) {
      cell.title = '逐张查看' + title + '的局部';
      cell.setAttribute('aria-label', [context, title, part, value, cell.title].join(' · '));
    }
    return cell;
  }
  function renderAudit() {
    audit.hidden = !state.useDetections;
    if (audit.hidden) return;
    text('peopleAuditBadge', name(current()) + ' · #' + (index() + 1));
    if (!audit.open) return;
    syncRatings();
    const { count, byScene, pending } = auditTotals();
    const report = $('peopleAuditReport');
    report.replaceChildren();
    $('peopleAuditNext').disabled = !pending.length;
    const noLead = auditScope.value === 'lead' && state.lead == null;
    text('peopleAuditCount', noLead ? '请先指定临时主角。' : !count ? '没有可汇总的关联框。' :
      '已关联 ' + count + ' 人次 · 待核 ' + pending.length);
    for (const [key, row] of byScene) {
      const group = node('section', null, 'peopleTopicGroup');
      group.append(node('strong', topics[key] + ' · ' + row.total + ' 人次'));
      for (const axis of axes) {
        const data = row[axis], label = axis === 'eyes' ? '眼部' : '清晰度';
        const context = topics[key] + ' · ' + label;
        const line = node('div', null, 'peopleAxis');
        line.append(node('span', label), metric('误伤', data.falseAlarm, data.ok, context),
          metric('漏报', data.missed, data.bad, context), metric('未判', data.unknown, row.total, context));
        group.append(line);
      }
      report.append(group);
    }
    if (report.querySelector('button')) report.append(node('small', '点选有记录的比例，逐一定位对应的照片与人物。'));
  }
  audit.ontoggle = () => {
    if (!audit.open) {
      clearAuditCrop();
      $('peopleAuditReport').replaceChildren();
      return;
    }
    if (valid()) renderAudit();
    else clear();
  };
  topic.onchange = () => change(() => { state.topics[index()] = topic.value; }, renderAudit);
  for (const key of axes) {
    ratings[key].onchange = () => {
      if (!valid()) return clear();
      if (!activeBox() || !picture?.naturalWidth || !state.useDetections) return syncRatings();
      change(() => {
        const box = activeBox();
        box.ratings ??= {};
        box.ratings[key] = ratings[key].value;
      }, () => {
        renderAudit();
        if (compare.open) renderComparison();
      });
    };
  }
  auditScope.onchange = () => valid() ? renderAudit() : clear();
  $('peopleAuditNext').onclick = () => {
    if (!valid()) return clear();
    visitIssue(auditTotals().pending);
  };
  function evidence(g, i) {
    const evidenceAt = (key) => {
      const box = g.boxes[key];
      return box && [key, box.rect, box.intent, box.light, box.measurement, box.proof, box.delivered,
        box.proofIssue, box.outputIssue];
    };
    return JSON.stringify([identity, g.id, evidenceAt(i), evidenceAt(toneBase(g, g.boxes[i]))]);
  }
  function checked(g, i) {
    const saved = g.boxes[i]?.review;
    return saved?.evidence === evidence(g, i) ? saved : null;
  }
  const series = $('personSeries'),
    stageChoice = $('personStage'),
    groupRows = $('personSeriesRows');
  const checkSeries = $('personSeriesVerify'),
    stopSeries = $('personSeriesCancel');
  const edgeNames = ['左上角', '上边', '右上角', '左边', '中心', '右边', '左下角', '下边', '右下角'];
  const filterSeries = $('personSeriesFilter');
  filterSeries.onclick = () => {
    press(filterSeries, filterSeries.getAttribute('aria-pressed') !== 'true');
    drawSeries();
  };
  let sequenceCheck = 0;
  function clearSeries() {
    ++sequenceCheck;
    filterSeries.disabled = false;
    checkSeries.hidden = false;
    stopSeries.hidden = true;
    groupRows.replaceChildren();
    text('personSeriesMessage', '');
    text('personSeriesCount', '');
  }
  function measured(g, i, source) {
    const box = g.boxes[i];
    if (!box?.light || !box.measurement) return null;
    if (source === 'measurement') return box.measurement;
    if (source === 'proof') return !box.proofIssue && box.proof?.after;
    return !box.outputIssue && box.delivered && box.delivered.batch === activeBatch()?.batch && box.delivered;
  }
  function median(values) {
    const ordered = values.slice().sort((a, b) => a - b),
      n = ordered.length;
    return (ordered[n >> 1] + ordered[(n - 1) >> 1]) / 2;
  }
  function jumpTone(g, i, point) {
    if (!valid() || g !== current()) return;
    inspect(g, i);
    const source = picture,
      box = activeBox();
    const ready = () => {
      if (!valid() || picture !== source || activeBox() !== box || !source.naturalWidth) return;
      $('peopleTone').open = true;
      const loupe = report.querySelector('.edgeLoupe');
      if (point != null && loupe) {
        const choose = loupe.querySelector('select');
        if (loupe.open) loupe.open = false;
        choose.value = String(point);
        loupe.open = true;
        choose.focus();
      } else {
        report.tabIndex = -1;
        report.focus();
      }
    };
    if (source.complete) ready();
    else source.addEventListener('load', ready, { once: true });
  }
  function drawSeries() {
    clearSeries();
    if (!valid() || !series.open) return;
    const source = stageChoice.value,
      g = current(),
      groups = new Map();
    const drift = $('personDelta'),
      limit = $('personLimit');
    checkSeries.hidden = source !== 'delivered';
    checkSeries.disabled = true;
    if (![drift, limit].every((input) => input.value !== '' && input.checkValidity())) {
      text('personSeriesCount', '请填写 1–255 的整数差值和 0.1–100 的剪切百分比。');
      return;
    }
    const alertsOnly = filterSeries.getAttribute('aria-pressed') === 'true';
    let n = 0,
      alerts = 0;
    for (const i of frames) {
      const box = g.boxes[i],
        reading = measured(g, i, source);
      if (!reading) continue;
      const key = JSON.stringify([box.light, reading.batch, reading.variant, reading.space]);
      if (!groups.has(key)) groups.set(key, []);
      groups.get(key).push({ i, box, reading });
      ++n;
    }
    for (const entries of groups.values()) {
      const initial = entries[0],
        m = initial.reading;
      const fixed = entries.find((row) => row.i === toneBase(g, initial.box));
      const base =
        fixed?.reading ||
        (entries.length >= 3
          ? {
              luma: median(entries.map((r) => r.reading.luma)),
              rgb: [0, 1, 2].map((k) => median(entries.map((r) => r.reading.rgb[k]))),
            }
          : null);
      const label =
        initial.box.light + (source === 'delivered' ? ' · ' + m.space + ' · 规格 ' + (m.variant + 1) : '');
      const heading = node(
        'h4',
        label +
          ' · ' +
          entries.length +
          ' 帧 · ' +
          (fixed ? '参考 #' + (fixed.i + 1) : base ? '组内中位数' : '请固定参考，或补至三帧')
      );
      for (const { i, reading: r } of entries) {
        const card = node('article');
        const flags = [];
        const max = Math.max(r.clipped, r.black || 0);
        if (max >= limit.valueAsNumber) flags.push('框内剪切');
        const note = ['触顶 ' + r.clipped.toFixed(1) + '%'];
        if (r.black != null) note.push('触底 ' + r.black.toFixed(1) + '%');
        if (base && fixed?.i !== i) {
          const dy = r.luma - base.luma;
          const rgb = r.rgb.map((v, k) => v - base.rgb[k]);
          const distance = Math.max(...rgb.map(Math.abs));
          note.push('亮度差 ' + (dy > 0 ? '+' : '') + dy.toFixed(1), '最大通道差 ' + distance.toFixed(1));
          if (Math.max(Math.abs(dy), distance) >= drift.valueAsNumber) flags.push('色调跳变');
        }
        let worst = null,
          peak = 0;
        for (const [k, [limited, pixels]] of (r.edgeCounts || []).entries()) {
          if (k === 4 || !pixels) continue;
          const ratio = (limited * 100) / pixels;
          if (ratio > peak) {
            worst = k;
            peak = ratio;
          }
        }
        if (peak >= limit.valueAsNumber) flags.push('边缘待查');
        if (flags.length) {
          card.dataset.attention = '';
          ++alerts;
        }
        if (alertsOnly && !flags.length) continue;
        if (!heading.parentNode) groupRows.append(heading);
        const saved = checked(g, i);
        const visit = button(
          '#' + (i + 1) + ' · ' + (flags.join(' / ') || '查看取样') + (saved ? ' · ' + saved.kind : ''),
          () => jumpTone(g, i, worst)
        );
        visit.prepend(toneChip(r));
        card.append(visit);
        card.append(node('small', note.join(' · ')));
        if (worst != null)
          card.append(node('small', '原框' + edgeNames[worst] + '窗口剪切 ' + peak.toFixed(1) + '%'));
        if (saved?.reason) card.append(node('small', '豁免理由 · ' + saved.reason));
        groupRows.append(card);
      }
    }
    text(
      'personSeriesCount',
      name(g) +
        ' · ' +
        n +
        ' / ' +
        frames.length +
        ' 帧有本阶段取样 · ' +
        alerts +
        ' 帧有提示。' +
        (n === 0 ? '请先逐张取样或切换阶段。' : '点按帧号复查。未取样帧不参与比较。')
    );
    if (n && alertsOnly && !alerts)
      groupRows.append(node('small', '本次取样没有超出阈值的帧。取消筛选可查看全部。'));
    checkSeries.disabled = !n;
  }
  series.ontoggle = stageChoice.onchange = $('personDelta').oninput = $('personLimit').oninput = drawSeries;
  stopSeries.onclick = () => {
    drawSeries();
    text('personSeriesMessage', '已停止核对，未核对的成品仍需复查。');
    checkSeries.focus();
  };
  checkSeries.onclick = async () => {
    if (!valid() || !series.open || stageChoice.value !== 'delivered') return;
    const g = current(),
      seq = ++sequenceCheck;
    const selected = frames.filter((i) => measured(g, i, 'delivered'));
    const live = () => {
      if (seq !== sequenceCheck) return false;
      if (!valid()) {
        clear();
        return false;
      }
      return g === current() && series.open;
    };
    checkSeries.hidden = true;
    filterSeries.disabled = true;
    stopSeries.hidden = false;
    stopSeries.focus();
    for (const [k, i] of selected.entries()) {
      const box = g.boxes[i],
        output = box.delivered;
      text('personSeriesMessage', '正在核对 ' + (k + 1) + ' / ' + selected.length + ' · #' + (i + 1));
      try {
        const reply = await readback(i, box, output.batch, output.variant);
        if (!live()) return;
        if (JSON.stringify(reply) !== JSON.stringify(output)) throw Error('成品读数已变化。');
      } catch (e) {
        if (!live()) return;
        // Never carry a waiver across a failed recheck, even via Undo.
        invalidateOutput(box, e.message);
        text('personSeriesMessage', '#' + (i + 1) + ' 回读失败。已移除旧读数与复核结论，其余帧未全部核对。');
        return;
      }
      if (k + 1 < selected.length) {
        await new Promise((resolve) => setTimeout(resolve, 160));
        if (!live()) return;
      }
    }
    if (!live()) return;
    drawSeries();
    text('personSeriesMessage', selected.length + ' 张成品已逐张复核来源和取样。视觉判断仍由你确认。');
    checkSeries.focus();
  };
  function refreshReview() {
    ++reviewTurn;
    drawSeries();
    const g = current(), box = activeBox(), base = g.boxes[toneBase(g, box)];
    const saved = checked(g, index());
    const incomplete = [box, base].some(item => item?.proofIssue || item?.outputIssue);
    const comparable = !incomplete && !!box?.measurement && !!base?.measurement && base.light === box.light &&
      (!box.delivered || (base.delivered?.batch === box.delivered.batch &&
        base.delivered?.variant === box.delivered.variant && base.delivered?.space === box.delivered.space));
    edge.checked = saved?.kind === '已复核';
    reason.value = saved?.reason || '';
    const readable = !!picture?.naturalWidth && failure.hidden;
    reason.disabled = !box || !readable || incomplete;
    edge.disabled = !comparable || !readable;
    $('peopleAccept').disabled = edge.disabled || !edge.checked;
    $('peopleWaive').disabled = reason.disabled || !reason.value.trim();
    const pending = frames.filter((i) => !checked(g, i)).length;
    $('peoplePending').disabled = !pending;
    const hint = !failure.hidden ? '预览不可用，请重试后核查' :
      !readable ? '正在读取预览' : incomplete ? '请重新核对当前帧和参考帧的取样' :
      saved?.kind || (!box ? '尚未关联' : !comparable ? '缺少同光源对照' : '待放大核查');
    text('peopleCheck', hint +
      ' · 此人还有 ' + pending + ' 张待核 · 仅本次有效，不批准交付');
  }
  edge.onchange = () => { $('peopleAccept').disabled = !edge.checked; };
  reason.oninput = () => { $('peopleWaive').disabled = !reason.value.trim(); };
  function record(waive) {
    return () => safe(async () => {
      if (!valid() || !activeBox() || !picture?.naturalWidth) return;
      const box = activeBox(), g = current(), base = g.boxes[toneBase(g, box)];
      if ([box, base].some(item => item?.proofIssue || item?.outputIssue)) return;
      const note = waive ? reason.value.trim() : '';
      if (waive ? !note : (!edge.checked || !box.measurement || !base?.measurement || box.light !== base.light)) return;
      const turn = ++reviewTurn;
      const proof = evidence(g, index());
      const stillHere = () => valid() && turn === reviewTurn &&
        !(waive ? note !== reason.value.trim() : !edge.checked);
      if (box.delivered) {
        const pair = [[index(), box]];
        if (base && box !== base && base.light === box.light && base.delivered)
          pair.push([toneBase(g, box), base]);
        for (const [i, subject] of pair) {
          const saved = subject.delivered;
          try {
            await readback(i, subject, saved.batch, saved.variant);
          } catch (error) {
            if (stillHere()) {
              if (base && base !== box) {
                base.outputIssue = '成品需要重新回读。';
                delete base.delivered;
                delete base.review;
              }
              invalidateOutput(box, error.message);
            }
            return;
          }
          if (!stillHere()) return;
        }
      }

      const result = await api('verifyPlan', { itemOrder: job.itemOrder, task: job.task, indices: frames });
      if (!valid() || turn !== reviewTurn || (waive ? note !== reason.value.trim() : !edge.checked)) return;
      if (!result.current) {
        clear();
        status('项目已换版，本次核查已清除。请重新打开项目。');
        $('peopleManual').disabled = $('peopleStart').disabled = true;
        return;
      }
      change(() => {
        box.review = { kind: waive ? '已豁免' : '已复核', reason: note, evidence: proof };
      });
    });
  }
  $('peopleAccept').onclick = record(false);
  $('peopleWaive').onclick = record(true);
  $('peoplePending').onclick = () => {
    for (let step = 1; step <= frames.length; step++) {
      const next = (position + step) % frames.length;
      if (!checked(current(), frames[next])) {
        position = next;
        draw();
        stage.focus();
        return;
      }
    }
  };
  // Compare existing observations only after the photographer links the boxes.
  // A spatial warning is a reason to recheck, never evidence of identity.
  function observation(g, i) {
    const box = g.boxes[i];
    if (!box) return { label: missing(i, g) };
    const anchor = g.boxes[g.reference];
    const face = detection(i, box);
    const label = proof(i, box);
    if (anchor && box !== anchor) {
      const a = anchor.rect, b = box.rect;
      const moved = [0, 1].some((k) => {
        const delta = Math.abs(a[k] + a[k + 2] - b[k] - b[k + 2]) / 2;
        return delta > Math.max(a[k + 2] - a[k], b[k + 2] - b[k]);
      });
      if (moved) return { label, note: '位置偏移' };
      if (anchor.light && box.light && anchor.light !== box.light) return { label, note: '光源不同' };
    }
    if (box.intent !== '常规合影' || !face?.meaningful) return { label };
    if (axes.some((key) => box.ratings?.[key] === 'bad')) return { label, note: '人工发现问题' };
    if (axes.some((key) => box.ratings?.[key] === 'skip')) return { label, note: '人工未判' };
    if (face.frontal !== true) return { label, note: face.frontal === false ? '侧脸' : '朝向未知' };
    if (![face.eyes, face.blur].every((key) => key === 'clear' || key === 'risk')) return { label };
    const risks = [];
    if (face.eyes === 'risk') risks.push('眼部');
    if (face.blur === 'risk') risks.push('清晰度');
    return { label, risks };
  }
  function inspect(g, i) {
    if (!valid()) return clear();
    state.id = g.id;
    position = frames.indexOf(i);
    draw();
    stage.focus();
    stage.scrollIntoView({ block: 'center' });
  }
  function alternatives(g) {
    options.replaceChildren();
    if (!state.useDetections) {
      options.append(node('small', '手动圈选模式只显示圈选与参考帧，不读取检测结果。'));
      return;
    }
    options.append(node('strong', name(g) + (g.id === state.lead ? ' · 主角' : '') + ' 的备选帧'));
    if (g.reference === null) {
      options.append(node('small', '先为此人设置参考帧，再对照其他已关联照片。'));
      return;
    }
    const base = observation(g, g.reference);
    const jump = (title, i) => button(title + ' #' + (i + 1), () => inspect(g, i));
    options.append(jump('参考', g.reference));
    if (!base.risks) {
      options.append(node('small', base.note?.startsWith('人工')
        ? '参考帧' + base.note + '，请先核对人工意见。'
        : '参考帧缺少可比的正脸、眼部或清晰度信息，请手动核对。'));
      return;
    }
    const ref = frames.indexOf(g.reference);
    const candidates = frames.filter((i) => i !== g.reference && observation(g, i).risks?.length === 0);
    const distance = (i) => Math.abs(frames.indexOf(i) - ref);
    candidates.sort((a, b) => distance(a) - distance(b) || a - b);
    if (!candidates.length) {
      options.append(node('small', '没有同时满足条件的其他正脸，请逐张核对拍摄意图与缺失信息。'));
      return;
    }
    options.append(jump('优先核对', candidates[0]));
    if (candidates.length > 1) options.append(jump('次选', candidates[1]));
    const reason = base.risks.length ? '参考帧有' + base.risks.join('、') + '风险。' : '参考帧两项也正常。';
    options.append(node('small', reason + '备选正脸眼部和清晰度均正常，按与参考帧的选区间隔排列，同距先看前一张。'));
  }
  function renderComparison() {
    if (!valid()) return clear();
    const lead = state.groups.find((g) => g.id === state.lead);
    const subject = lead || current();
    alternatives(subject);
    if (columns !== capacity()) {
      columns = capacity();
      pageSize = Math.min(columns, 5);
      pageStart = position - position % pageSize;
    }
    const end = Math.min(pageStart + pageSize, frames.length);
    const visible = frames.slice(pageStart, end);
    if (columns > visible.length && subject.reference !== null && !visible.includes(subject.reference))
      visible.unshift(subject.reference);
    const range = pageSize === 1 ? String(end) : (pageStart + 1) + '–' + end;
    text('peopleRange', range + ' / ' + frames.length);
    text('peopleEarlier', pageSize === 1 ? '前一列' : '上一组');
    text('peopleLater', pageSize === 1 ? '后一列' : '下一组');
    $('peopleRange').parentElement.hidden = frames.length <= pageSize;
    $('peopleEarlier').disabled = pageStart === 0;
    $('peopleLater').disabled = end === frames.length;
    matrix.replaceChildren();
    const header = matrix.createTHead().insertRow();
    header.append(node('th', '人物'));
    for (const i of visible) {
      const col = node('th', '#' + (i + 1) + (i === index() ? ' · 当前' : ''));
      col.scope = 'col';
      header.append(col);
    }
    const body = matrix.createTBody();
    const ordered = lead ? [lead, ...state.groups.filter((g) => g !== lead)] : state.groups;
    for (const g of ordered) {
      const row = body.insertRow();
      const title = name(g) + (g === lead ? ' · 主角' : '');
      const heading = node('th', name(g));
      if (g === lead) heading.append(node('span', '主角', 'peopleBadge'));
      heading.scope = 'row';
      row.append(heading);
      const base = g.reference === null ? null : observation(g, g.reference);
      for (const i of visible) {
        const cell = row.insertCell();
        const item = observation(g, i);
        const pick = button('', () => inspect(g, i));
        press(pick, g === current() && i === index());
        const better = base?.risks?.length && item.risks?.length === 0;
        const note = i === g.reference ? '参考' : better ? '风险减少' : '';
        if (note) pick.append(node('strong', note, better ? 'peopleBetter' : ''));
        if (item.note) pick.append(node('strong', item.note, 'peopleCaution'));
        const details = node('small');
        item.label.split(' · ').forEach((part) => details.append(node('span', part)));
        pick.append(details);
        pick.setAttribute('aria-label', [title, '#' + (i + 1), note, item.note, item.label].filter(Boolean).join(' · '));
        cell.append(pick);
      }
    }
    viewport.scrollLeft = viewport.scrollTop = 0;
    const selected = matrix.querySelector('[aria-pressed=true]');
    if (selected) {
      const rect = selected.getBoundingClientRect(), frame = viewport.getBoundingClientRect();
      viewport.scrollLeft = Math.max(0, rect.right - frame.right + 6);
      viewport.scrollTop = Math.max(0, rect.bottom - frame.bottom + 6);
    }
  }
  new ResizeObserver(() => {
    if (compare.open && valid() && columns !== capacity()) renderComparison();
  }).observe(viewport);
  compare.ontoggle = () => {
    if (compare.open) renderComparison();
    else {
      matrix.replaceChildren();
      options.replaceChildren();
    }
  };
  function turnPage(step) {
    if (!valid()) return clear();
    const next = pageStart + step * pageSize;
    if (next < 0 || next >= frames.length) return;
    pageStart = next;
    renderComparison();
    if (document.activeElement?.disabled) matrix.parentElement.focus();
  }
  $('peopleEarlier').onclick = () => turnPage(-1);
  $('peopleLater').onclick = () => turnPage(1);
  function strip() {
    releaseStrip();
    const rail = $('peopleStrip');
    const g = current();
    const offset = Math.max(0, Math.min(position - 2, frames.length - 5));
    const nearby = frames.slice(offset, offset + 5);
    if (g.reference !== null && !nearby.includes(g.reference)) nearby.unshift(g.reference);
    for (const i of nearby) {
      const box = g.boxes[i];
      const card = button('', () => { position = frames.indexOf(i); draw(); });
      press(card, i === index());
      if (box) {
        const canvas = node('canvas');
        canvas.width = canvas.height = 132;
        const image = img(i);
        pendingTiles.add(image);
        image.onload = () => {
          pendingTiles.delete(image);
          if (canvas.isConnected && valid()) paintCrop(canvas, image, box);
        };
        image.onerror = () => {
          pendingTiles.delete(image);
          if (card.isConnected) card.append(node('small', '预览不可用'));
        };
        card.append(canvas);
      }
      card.append(node('strong', '#' + (i + 1) + (g.reference === i ? ' · 参考' : '')),
        node('small', box ? proof(i, box) : missing(i)));
      if (checked(g, i)) card.append(node('small', checked(g, i).kind));
      rail.append(card);
    }
    const framesSeen = new Set(state.groups.flatMap((g) => Object.keys(g.boxes)));
    text('peopleCoverage', name(g) + ' 已关联 ' + Object.keys(g.boxes).length + ' / ' + frames.length +
      ' · 共有 ' + state.groups.length + ' 人，覆盖 ' + framesSeen.size + ' 张 · 参考仅用于对照');
  }
  function detections(row, protect = false) {
    if (!state?.useDetections) return [];
    const found = [];
    for (const [n, person] of (row.persons || []).entries()) {
      if (!person || (!protect && !person.meaningful) || !Array.isArray(person.box) || person.box.length !== 4 ||
          !person.box.every(Number.isFinite)) continue;
      const rect = person.box.map((v) => clamp(v));
      if (rect[0] < rect[2] && rect[1] < rect[3]) found.push({ n, rect, frontal: person.frontal, meaningful: !!person.meaningful });
    }
    return found;
  }
  function missing(i, g = current()) {
    if (g.gaps[i]) return '未关联 · ' + gapLabels[g.gaps[i]];
    if (!state.useDetections) return '未关联 · 可手动圈选';
    const faces = detections(job.rows[i]);
    if (!faces.length) return '未关联 · 无可用检测框';
    return faces.some(({ n }) => !state.groups.some((g) => g.boxes[i]?.person === n))
      ? '未关联 · 有待核对的框' : '未关联 · 检测框已分配';
  }
  function overlap(a, b) {
    const area = (r) => (r[2] - r[0]) * (r[3] - r[1]);
    const common = Math.max(0, Math.min(a[2], b[2]) - Math.max(a[0], b[0])) *
      Math.max(0, Math.min(a[3], b[3]) - Math.max(a[1], b[1]));
    return common / (area(a) + area(b) - common);
  }
  // Separate one-shot consent. No pixel buffer or appearance signature is
  // attached to the person, project, undo stack, network request or storage.
  const movePanel = $('peopleMove'),
    moveFind = $('peopleMoveFind');
  const progress = $('peopleMoveProgress');
  const obstruction = $('peopleObstruction'), skipped = $('peopleSkipped');
  let scan = null;
  function occupied(g, i, rect) {
    return state.groups.some(
      (other) => other !== g && other.boxes[i] && overlap(other.boxes[i].rect, rect) >= 0.2
    );
  }
  // Even weak detections are protected regions, never extra candidates.
  // A narrow gap at the boundary keeps interpolated pixels off other faces.
  function garmentLayout(i) {
    const faces = detections(job.rows[i], true);
    const regions = faces.map(({ rect }) => rect);
    for (const g of state.groups) {
      if (g.boxes[i]) regions.push(g.boxes[i].rect);
    }
    return {
      regions,
      choices: faces.filter((face) => face.meaningful),
      signature: JSON.stringify([regions, faces.map((f) => [f.n, f.meaningful, f.frontal === true])]),
    };
  }
  function sampleArea(image, rect, regions) {
    const [x, y, right, bottom] = rect;
    const w = right - x, h = bottom - y;
    const left = x - 0.24 * w, top = bottom + 0.33 * h;
    const width = w * 1.48, height = h * 0.68;
    const W = image.naturalWidth, H = image.naturalHeight;
    if (left < 0 || left + width > 1 || top + height > 1 || w * W < 8 || h * H < 8)
      return null;
    const padded = [left - 1 / W, top - 1 / H, left + width + 1 / W, top + height + 1 / H];
    if (regions.some((face) => overlap(face, padded) > 0)) return { blocked: true };
    return { left, top, width, height, W, H };
  }
  function garment(image, area, scratch) {
    if (!area || area.blocked) return null;
    const { left, top, width, height, W, H } = area;
    const ctx = scratch.getContext('2d', { willReadFrequently: true });
    let bytes;
    try {
      ctx.drawImage(image, left * W, top * H, width * W, height * H, 0, 0, 18, 12);
      bytes = ctx.getImageData(0, 0, 18, 12).data;
      const colors = new Uint16Array(64);
      let used = 0;
      for (let i = 0; i < bytes.length; i += 4) {
        const r = bytes[i],
          g = bytes[i + 1],
          b = bytes[i + 2],
          light = r + g + b;
        if (light < 75 || light > 720 || bytes[i + 3] < 250 || Math.max(r, g, b) - Math.min(r, g, b) < 22)
          continue;
        const band = (v) => Math.min(7, Math.floor((8 * v) / light));
        colors[band(r) * 8 + band(g)]++;
        used++;
      }
      if (used < 108) {
        colors.fill(0);
        return null;
      }
      return { colors, used };
    } finally {
      bytes?.fill(0);
      ctx.clearRect(0, 0, 18, 12);
    }
  }
  function similarity(a, b) {
    let sum = 0;
    for (let k = 0; k < a.colors.length; k++) sum += Math.min(a.colors[k] / a.used, b.colors[k] / b.used);
    return sum;
  }
  function endScan() {
    const work = scan;
    scan = null;
    if (work) {
      work.anchor?.colors.fill(0);
      work.anchor = null;
      work.cancel?.();
      work.hits.length = 0;
      work.skipped.length = 0;
    }
    skipped.replaceChildren();
    obstruction.hidden = true;
    progress.hidden = true;
    progress.value = 0;
    moveFind.setAttribute('aria-expanded', 'false');
    moveFind.textContent = '允许本次衣着对照';
    text('peopleFindClose', '收起候选');
    text('peopleMatchesTitle', '相近位置候选');
  }
  function stillCurrent(work) {
    return (
      scan === work &&
      valid() &&
      state.useDetections &&
      current() === work.g &&
      index() === work.from &&
      activeBox() === work.box &&
      frames.length === chosen.size &&
      frames.every((i) => chosen.has(i))
    );
  }
  function nextPreview(work, i) {
    return new Promise((resolve) => {
      const photo = img(i);
      const finish = (ok) => {
        clearTimeout(timeout);
        photo.onload = photo.onerror = null;
        work.cancel = null;
        if (!ok) photo.removeAttribute('src');
        resolve(ok ? photo : null);
      };
      const timeout = setTimeout(() => finish(false), 12000);
      photo.onload = () => finish(true);
      photo.onerror = work.cancel = () => finish(false);
    });
  }
  function rankMove(work, i, image, scratch) {
    const { regions, choices, signature } = garmentLayout(i);
    const areas = choices.map(({ rect }) => sampleArea(image, rect, regions));
    // Do not promote another person by removing a competing, obstructed face.
    if (areas.some((area) => area?.blocked)) return 'occluded';
    let best = null,
      high = 0,
      other = 0;
    for (const [j, face] of choices.entries()) {
      const sample = garment(image, areas[j], scratch);
      if (!sample) continue;
      let score;
      try {
        score = similarity(work.anchor, sample);
      } finally {
        sample.colors.fill(0);
      }
      if (score > high) {
        other = high;
        high = score;
        best = face;
      } else other = Math.max(other, score);
    }
    if (!best || high < 0.72) return 'missing';
    // Include already occupied boxes when testing ambiguity. A similar
    // uniform cannot become a unique hit just because one person was linked.
    if (high - other < 0.18 || occupied(work.g, i, best.rect) || !unique(work.g, i, { person: best.n }))
      return 'conflict';
    work.hits.push({ i, candidate: { ...best, reference: work.reference, signature } });
    return 'found';
  }
  document.addEventListener('visibilitychange', () => {
    if (!document.hidden || (!scan && !proposed?.signature)) return;
    const restore = matches.contains(document.activeElement) || match.contains(document.activeElement);
    closeMatches();
    dismiss();
    status('已停止并清除衣着对照。已确认的关联仍保留。');
    if (restore) (movePanel.open && !movePanel.hidden ? moveFind : stage).focus({ preventScroll: true });
  });
  $('peopleCheckSkipped').onclick = () => {
    if (!valid()) return clear();
    if (!scan || !stillCurrent(scan) || document.hidden || obstruction.hidden) return closeMatches();
    const i = scan.skipped[skipped.selectedIndex];
    if (i == null || !frames.includes(i) || current().boxes[i]) return closeMatches();
    position = frames.indexOf(i);
    draw();
    stage.focus({ preventScroll: true });
    revealFrame();
    status('取样区与人物框重叠。请手动圈选或保留未关联。');
  };
  movePanel.ontoggle = () => {
    if (!movePanel.open && scan) closeMatches();
  };
  moveFind.onclick = async () => {
    if (scan) {
      closeMatches();
      moveFind.focus();
      return;
    }
    if (
      !valid() ||
      !state.useDetections ||
      document.hidden ||
      movePanel.hidden ||
      !movePanel.open ||
      !activeBox() ||
      !picture?.naturalWidth
    )
      return;
    closeMatches();
    const work = (scan = {
      g: current(),
      from: index(),
      box: activeBox(),
      hits: [],
      skipped: [],
      anchor: null,
      cancel: null,
    });
    const scratch = node('canvas');
    scratch.width = 18;
    scratch.height = 12;
    const targets = frames.filter((i) => needsBox(work.g, i));
    const count = { missing: 0, conflict: 0, occluded: 0, offline: 0, found: 0 };
    matches.hidden = false;
    moveFind.setAttribute('aria-expanded', 'true');
    moveFind.textContent = '停止并清除';
    text('peopleFindClose', '停止并清除');
    text('peopleMatchesTitle', '换位与侧脸候选');
    $('peoplePage').parentElement.hidden = true;
    progress.max = targets.length || 1;
    progress.hidden = false;
    matches.focus({ preventScroll: true });
    matches.scrollIntoView({ block: 'nearest' });
    const summary = (value) => text('peopleMatchHint', value);
    try {
      if (!stillCurrent(work)) return;
      const layout = garmentLayout(work.from);
      work.reference = layout.signature;
      const area = sampleArea(picture, work.box.rect, layout.regions);
      if (area?.blocked || occupied(work.g, work.from, work.box.rect)) {
        summary('参考帧的取样区与其他人物框重叠，未读取颜色。请换一张参考帧或手动圈选。');
        return;
      }
      work.anchor = garment(picture, area, scratch);
      if (!work.anchor) {
        summary('参考框下方可用区域不足或与其他人物重叠。请换一张参考帧。');
        return;
      }
      summary('仅在本机逐张读取预览，可随时停止。');
      for (const i of targets) {
        if (!stillCurrent(work)) return;
        const choices = detections(job.rows[i]);
        if (!choices.length) count.missing++;
        else {
          const photo = await nextPreview(work, i);
          try {
            if (!stillCurrent(work)) return;
            if (!photo) count.offline++;
            else {
              const result = rankMove(work, i, photo, scratch);
              if (result === 'occluded') work.skipped.push(i);
              count[result]++;
            }
          } finally {
            // The review tiles load their own previews. Drop this detached
            // sampling image even on a stale revision or a failed pixel read.
            releaseImage(photo);
          }
        }
        progress.value++;
      }
      const reasons = [
        count.found + ' 张待确认',
        count.occluded && count.occluded + ' 张取样区重叠已跳过',
        count.conflict && count.conflict + ' 张相似或已占用',
        count.missing && count.missing + ' 张证据不足',
        count.offline && count.offline + ' 张无法读取',
      ].filter(Boolean);
      summary(name(work.g) + ' · 参考 #' + (work.from + 1) + ' · ' + reasons.join('，') +
        '。仅按衣着颜色提示，未自动关联。');
      renderTiles(work.hits, work.g, work.from, work);
      for (const i of work.skipped) skipped.add(new Option('照片 #' + (i + 1), String(i)));
      obstruction.hidden = !work.skipped.length;
    } catch {
      if (stillCurrent(work)) {
        work.hits.length = 0;
        wipeTiles();
        summary('无法完成衣着对照。请手动确认，或收起后重试。');
      }
    } finally {
      work.anchor?.colors.fill(0);
      work.anchor = null;
      scratch.width = scratch.height = 0;
      if (scan === work) {
        if (!stillCurrent(work)) {
          if (!valid()) clear();
          else closeMatches();
        } else {
          progress.hidden = true;
          text('peopleFindClose', '收起候选');
          moveFind.textContent = '清除本次对照';
        }
      }
    }
  };
  function wipeTiles() {
    for (const canvas of tiles.querySelectorAll('canvas')) canvas.width = canvas.height = 0;
    tiles.replaceChildren();
  }
  function closeMatches() {
    endScan();
    matches.hidden = true;
    $('peopleFind').setAttribute('aria-expanded', 'false');
    matchPage = 0;
    wipeTiles();
    text('peoplePage', '');
    text('peopleMatchHint', '');
  }
  function renderMatches() {
    if (!valid()) return clear();
    if ($('peopleAssist').hidden || !state.useDetections || !picture?.naturalWidth) return;
    const g = current(), from = index(), viable = [];
    let uncertain = 0, missing = 0;
    for (const i of frames) {
      if (!needsBox(g, i)) continue;
      const { candidate, usable, ambiguous } = proximity(i);
      if (usable) viable.push({ i, candidate });
      else if (ambiguous) uncertain++;
      else missing++;
    }
    matches.hidden = false;
    $('peopleFind').setAttribute('aria-expanded', 'true');
    text('peopleMatchHint', name(g) + ' · 以 #' + (from + 1) + ' 为准，' + viable.length +
      ' 张位置相近，' + uncertain + ' 张有多个框，' + missing + ' 张未找到可用框。请逐张确认身份。');
    renderTiles(viable,g,from);
  }
  function renderTiles(viable,g,from,work=null) {
    wipeTiles();
    const start = matchPage * 4, batch = viable.slice(start, start + 4);
    $('peoplePage').parentElement.hidden = viable.length <= 4;
    $('peoplePageBack').disabled = start === 0;
    $('peoplePageNext').disabled = start + 4 >= viable.length;
    text('peoplePage', viable.length ? (start + 1) + '–' + (start + batch.length) + ' / ' + viable.length : '');
    for (const { i, candidate } of batch) {
      const card = button('', () => {
        if (!card.isConnected || !valid() || current()!==g || index()!==from) return;
        if (work && !stillCurrent(work)) return closeMatches();
        propose(i,work ? candidate : null);
      });
      if (work) card.disabled=true;
      const canvas = node('canvas');
      canvas.width = canvas.height = 160;
      const label = node('small', '正在载入');
      card.append(canvas, node('strong', '#' + (i + 1)), label);
      tiles.append(card);
      const image = img(i);
      image.onload = () => {
        if (!card.isConnected || !valid()) return;
        paintCrop(canvas, image, { rect: candidate.rect, zoom: 1 });
        label.textContent = work && candidate.frontal===false ? '侧脸 · 查看并确认' : '查看并确认';
        card.disabled=false;
      };
      image.onerror = () => {
        if (!card.isConnected || !valid()) return;
        canvas.hidden = true;
        label.textContent = work ? '无法读取，请重新对照' : '打开原图核对';
      };
    }
  }
  $('peopleFind').onclick = () => {
    if (!matches.hidden) return closeMatches();
    closeMatches();
    renderMatches();
    if (!matches.hidden) {
      matches.focus({ preventScroll: true });
      matches.scrollIntoView({ block: 'nearest' });
    }
  };
  $('peopleFindClose').onclick = () => {
    const trigger=scan?moveFind:$('peopleFind');
    closeMatches();
    trigger.focus();
  };
  function matchStep(step) {
    if (matches.hidden || !valid()) return;
    matchPage+=step;
    if (!scan) return renderMatches();
    if (!stillCurrent(scan)) return closeMatches();
    renderTiles(scan.hits,scan.g,scan.from,scan);
  }
  $('peoplePageBack').onclick = () => matchStep(-1);
  $('peoplePageNext').onclick = () => matchStep(1);
  function showCandidate() {
    if (!proposed || !picture.naturalWidth) return;
    paintCrop(candidateCrop, picture, { rect: proposed.rect, zoom: 1 });
    link.disabled = false;
  }
  function dismiss() {
    match.hidden = pair.hidden = true;
    if (proposed) {
      for (const canvas of [anchorCrop, candidateCrop])
        canvas.getContext('2d').clearRect(0, 0, canvas.width, canvas.height);
    }
    link.disabled = true;
    link.onclick = null;
    proposed = null;
    text('peopleProposal', '');
    stage.classList.remove('peopleProposed');
  }
  $('peopleDismiss').onclick = () => {
    draw();
    stage.focus();
  };
  function proximity(next) {
    const from = index(), g = current(), box = activeBox();
    const close = detections(job.rows[next]).filter((d) => overlap(box.rect, d.rect) >= 0.2);
    const candidate = close[0];
    // A unique, strongly overlapping box is only a cue to inspect the next
    // frame. Exclude weaker competing overlaps and manually occupied regions.
    const usable = close.length === 1 && candidate.frontal === true &&
      overlap(box.rect, candidate.rect) >= 0.5 && !occupied(g, from, box.rect) &&
      !occupied(g, next, candidate.rect) && unique(g, next, { person: candidate.n });
    return { usable, candidate, ambiguous: close.length > 1 };
  }
  function propose(next, move=null) {
    if (!valid()) return clear();
    if ((!move && $('peopleAssist').hidden) || !picture?.naturalWidth ||
        !frames.includes(next) || current().boxes[next]) return;
    const from = index(), g = current(), box = activeBox();
    const fresh = candidate => (!move || (!document.hidden &&
      garmentLayout(from).signature === move.reference && garmentLayout(next).signature === move.signature)) &&
      detections(job.rows[next]).some(d=>d.n===candidate.n &&
      d.frontal===candidate.frontal &&
      d.rect.every((n,k)=>n===candidate.rect[k])) && !occupied(g,next,candidate.rect);
    if (move && (!scan || !stillCurrent(scan) || !fresh(move))) {
      closeMatches();
      return status('选区或检测框已变化，请重新核对。');
    }
    const { usable, candidate, ambiguous } = move ? {usable:true,candidate:move} : proximity(next);
    // Copy just the reference crop before draw releases the previous original.
    if (usable) {
      dismiss();
      paintCrop(anchorCrop, picture, { rect: box.rect, zoom: 1 });
    }
    position = frames.indexOf(next);
    draw();
    match.hidden = false;
    link.hidden = !usable;
    if (usable) {
      pair.hidden = false;
      proposed = candidate;
      stage.classList.add('peopleProposed');
      bounds(candidate.rect);
      text('peopleProposal', '虚线框与 #' + (from + 1) + ' 的' + name(g) +
        (move ? ' 衣着颜色相近。请核对换位、侧脸和遮挡，尚未关联。' : ' 位置相近。请对照面部确认，尚未关联。'));
      if (picture.naturalWidth) showCandidate();
      link.onclick = () => {
        if (!valid()) return clear();
        if (proposed!==candidate || current() !== g || index() !== next || activeBox() ||
            !picture.naturalWidth || link.disabled) return;
        if (!fresh(candidate) || g.boxes[from]!==box ||
            frames.length!==chosen.size || !frames.every(i=>chosen.has(i))) {
          dismiss();
          return status('选区或检测框已变化，请重新核对。');
        }
        assign(candidate.rect, candidate.n);
        stage.focus();
      };
    } else {
      text('peopleProposal', ambiguous ? '有多个位置相近的框，请手动核对。' :
        '没有可单独确认的相近正脸。请检查是否换位、遮挡或已分配。');
    }
    match.focus({ preventScroll: true });
    match.scrollIntoView({ block: 'end' });
  }
  $('peopleSuggest').onclick = () => propose(frames[position + 1]);
  function showFailure() {
    const refocus = match.contains(document.activeElement) || stage === document.activeElement;
    closeMatches();
    dismiss();
    stage.hidden = crop.hidden = true;
    failure.hidden = false;
    syncRatings();
    refreshReview();
    fileCheck.disabled = sizeChoice.disabled = true;
    tonePin.disabled = sample.disabled = develop.disabled = true;
    report.textContent = '预览不可用，暂不展示先前的取样结果。请重试。';
    $('peopleAssist').hidden = movePanel.hidden = true;
    $('peopleDetected').replaceChildren();
    status('预览不可用，请重新连接原片。');
    if (refocus) $('peopleRetry').focus();
  }
  $('peopleRetry').onclick = () => {
    if (!valid()) return clear();
    releaseImage(picture);
    picture = null;
    draw();
    stage.focus();
  };
  function draw() {
    if (!valid()) return clear();
    closeMatches();
    dismiss();
    start = null;
    const g = current(), i = index(), box = activeBox(), row = job.rows[i];
    focus.replaceChildren();
    target.replaceChildren();
    for (const item of state.groups) {
      const title = name(item) + (item.id === state.lead ? ' · 主角' : '') + ' · ' + Object.keys(item.boxes).length + ' 张' +
        (item.reference !== null ? ' · 参考 #' + (item.reference + 1) : '');
      focus.add(new Option(title, item.id));
      if (item !== g) target.add(new Option(name(item), item.id));
    }
    focus.value = g.id;
    $('peopleUndo').disabled = !history.length;
    const lead = state.groups.find((item) => item.id === state.lead);
    press($('peopleLead'), g === lead);
    text('peopleLead', g === lead ? '取消临时主角' : '设为临时主角');
    text('peopleCompareLabel', lead ? name(lead) + ' 为主角' : '按人查看备选帧');
    pageStart = position - position % pageSize;
    if (compare.open) renderComparison();
    $('peopleSplit').disabled = $('peopleRemove').disabled = $('peopleRef').disabled =
      zoom.disabled = intent.disabled = !box;
    $('peopleMerge').disabled = target.disabled = state.groups.length < 2;
    $('peoplePrev').disabled = !position;
    $('peopleNext').disabled = position === frames.length - 1;
    text('peopleFrame', (position + 1) + ' / ' + frames.length + ' · ' + row.name);
    text('peopleRef', g.reference === i ? '取消此人参考帧' : '设为此人参考帧');
    press($('peopleRef'), g.reference === i);
    text('peopleEvidence', proof(i, box));
    intent.value = box?.intent || '常规合影';
    zoom.value = box?.zoom || 1;
    if (picture?.dataset.index !== String(i)) {
      failure.hidden = true;
      stage.hidden = false;
      const next = node('img');
      next.dataset.index = i;
      next.alt = row.name;
      next.draggable = false;
      next.onload = () => {
        if (picture !== next || !valid()) return;
        stage.style.width = (46 * next.naturalWidth / next.naturalHeight) + 'vh';
        paintCrop(crop, picture, activeBox());
        syncRatings();
        if (match.hidden) bounds(activeBox()?.rect);
        else if (!pair.hidden) showCandidate();
        showTone(current(), activeBox());
        refreshReview();
      };
      next.onerror = () => {
        if (picture !== next || !valid()) return;
        showFailure();
      };
      releaseImage(picture);
      picture = next;
      stage.replaceChildren(next, node('i'));
      next.src = '/studio/original/' + job.id + '/' + i;
    }
    paintCrop(crop, picture, box);
    crop.hidden = !box;
    bounds(box?.rect);
    const faces = $('peopleDetected');
    faces.replaceChildren();
    const detected = detections(row);
    const nextFrame = frames[position + 1];
    $('peopleAssist').hidden = box?.intent !== '常规合影' || !frames.some((f) => needsBox(g, f)) ||
      !detected.some((d) => d.n === box.person && d.frontal === true);
    movePanel.hidden = !state.useDetections || !box || !frames.some(f=>needsBox(g, f));
    if (movePanel.hidden) movePanel.open=false;
    $('peopleSuggest').hidden = nextFrame == null || !needsBox(g, nextFrame);
    renderGaps(g, i);
    for (const { n, rect, frontal } of detected) {
      const pick = button('使用检测框 ' + (n + 1) + (frontal === false ? ' · 侧脸' : ''),
        () => assign(rect, n));
      press(pick, box?.person === n);
      faces.append(pick);
    }
    if (!faces.childElementCount) faces.append(node('small', state.useDetections
      ? '无可用人脸框，可手动圈选或保留未关联。' : '点击或拖动照片，圈选要对比的人物。'));
    strip();
    renderAudit();
    showTone(g, box);
    refreshReview();
    if (!failure.hidden) return showFailure();
    status('本次核查不改动图库或交付。关闭将清除。');
  }
})();
