// Scope-bound preferences. Opening this editor never changes a selection or enables learning.
(() => {
  const controls = { detail: '纹理细节', frontal: '正面角度', laugh: '笑容', area: '人物占比' };
  let loaded = null,
    ticket = 0;
  const values = () => Object.fromEntries(Object.keys(controls).map((k) => [k, +$('style-' + k).value]));
  let run = null,
    generation = 0;
  function waiting(active) {
    const prior = document.activeElement === $(active ? 'stylePreview' : 'styleCancel');
    $('styleCancel').hidden = !active;
    $('stylePreview').hidden = active;
    $('styleResults').setAttribute('aria-busy', String(active));
    if (prior) $(active ? 'styleCancel' : 'stylePreview').focus({ preventScroll: true });
  }
  function resetResults() {
    generation++;
    if (run) {
      const { id, previewId } = run;
      run = null;
      // Even if the HTTP response was already in flight it cannot repaint this editor.
      void api('tasteCancel', { id, previewId }).catch(() => {});
      waiting(false);
    }
    $('styleModel').hidden = true;
    for (const name of ['styleBase', 'styleProposed', 'styleLoss', 'styleMeaning']) text(name, '');
    $('stylePrompt').hidden = true;
    $('styleClarify').disabled = false;
    $('styleResults').replaceChildren();
    $('styleClarify').hidden = true;
    $('styleClarify').onclick = null;
  }
  $('styleCancel').onclick = () => {
    resetResults();
    text('styleStatus', '已停止预览，手动调整已保留。');
    $('stylePreview').focus();
  };
  function showValidation(model, learn) {
    const stats = model.validation;
    if (!stats) return;
    const panel = $('styleModel');
    panel.dataset.result = model.reason;
    text('styleBase', stats.baseWins + ' / ' + stats.checked);
    text('styleProposed', stats.candidateWins + ' / ' + stats.checked);
    text('styleLoss', String(stats.regressions));
    const delta = Object.entries(model.weights)
      .filter(([, v]) => v)
      .map(([key, v]) => controls[key] + ' ' + (v > 0 ? '+' : '') + Number(v.toFixed(3)))
      .join('、');
    text(
      'styleMeaning',
      '用未参与训练的 ' +
        stats.checked +
        ' 组比片，核对首选是否与您一致。' +
        (learn ? '本次叠加 ' + delta + '。' : '本次仅使用手动规则。'),
    );
    $('styleReturn').hidden = !learn;
    panel.hidden = false;
  }
  $('styleReturn').onclick = () => {
    $('styleLearn').checked = false;
    $('stylePreview').focus();
    $('stylePreview').click();
  };
  function paintWeight(input) {
    const n = Number(input.value);
    const position = ((n + 3) / 6) * 100;
    input.style.setProperty('--from', Math.min(position, 50) + '%');
    input.style.setProperty('--to', Math.max(position, 50) + '%');
    input.nextElementSibling.value = n > 0 ? '+' + n : String(n);
    input.setAttribute(
      'aria-valuetext',
      !n ? '不调整' : (n > 0 ? '提高 ' : '降低 ') + Math.abs(n) + ' 级',
    );
  }
  function enableReady(record) {
    loaded = record;
    for (const id of ['styleSave', 'stylePreview']) $(id).disabled = !record;
    $('styleExport').disabled = !record?.version;
    $('styleRestore').disabled = !record?.canUndo;
    $('styleClear').disabled = !record?.version;
    for (const key in controls) {
      const input = $('style-' + key);
      input.disabled = !record;
      input.value = record?.weights[key] ?? 0;
      paintWeight(input);
    }
    $('styleLearn').checked = false;
    $('styleLearn').disabled = !record || !job?.taste?.enabled;
    resetResults();
  }
  for (const [key, title] of Object.entries(controls)) {
    const row = node('label'),
      control = node('input'),
      output = node('output', '0');
    control.type = 'range';
    control.min = -3;
    control.max = 3;
    control.step = 1;
    control.value = 0;
    control.id = 'style-' + key;
    control.setAttribute('aria-label', title);
    control.oninput = () => {
      paintWeight(control);
      resetResults();
      text('styleStatus', '调整尚未保存');
    };
    control.ondblclick = () => {
      if (!control.disabled) {
        control.value = 0;
        control.oninput();
      }
    };
    row.append(node('span', title), control, output);
    $('styleAxes').append(row);
  }
  function payload() {
    const scope = $('styleScope').value;
    return {
      scope,
      context: $('styleContext').value.trim(),
      indices: scope === 'group' ? [...chosen] : visible.slice(),
    };
  }
  function styleIdentity(data = payload()) {
    return JSON.stringify([
      job.id,
      job.revision,
      job.taste.role,
      data.scope,
      data.context,
      data.indices,
    ]);
  }
  function stillBound(identity) {
    if (identity === styleIdentity()) return true;
    ++ticket;
    enableReady(null);
    text('styleStatus', '项目、来源或选区已变。请核对范围并重新读取规则。');
    $('styleRead').focus();
    return false;
  }
  const namedScopes = ['purpose', 'team'];
  function fillTemplates(names, active = '') {
    const pick = $('styleTemplate');
    pick.replaceChildren(new Option('新建模板', ''), ...names.map((name) => new Option(name, name)));
    pick.value = names.includes(active) ? active : '';
    $('styleLibrary').hidden = !names.length;
  }
  async function listTemplates(turn) {
    const data = payload(),
      role = job.taste.role;
    if (!namedScopes.includes(data.scope) || !data.indices.length) return;
    try {
      const result = await api('tasteRules', { ...data, op: 'list' });
      if (
        turn !== ticket ||
        !$('styleEditor').open ||
        result.scope !== $('styleScope').value ||
        result.role !== role ||
        job.taste.role !== role
      )
        return;
      fillTemplates(result.names, data.context);
    } catch (error) {
      if (turn === ticket) text('styleStatus', '未能读取模板列表。' + error.message);
    }
  }
  function scopeChanged() {
    ++ticket;
    enableReady(null);
    $('styleContext').value = '';
    fillTemplates([]);
    const { scope } = payload(),
      named = namedScopes.includes(scope);
    $('styleContextField').hidden = !named;
    const hint = {
      project: '仅此项目，同组内排序。',
      group: '只匹配当前选区的 ' + chosen.size + ' 张照片。',
      purpose: '相同用途名可跨项目读取。',
      personal: '此账号的项目可手动读取。',
      team: '同名团队模板仅在本机此账号内使用，不会发送给他人。',
    };
    text(
      'styleHelp',
      $('tasteRole').selectedOptions[0].text + ' · ' + hint[scope] + '　−3 降低优先级，+3 提高优先级。',
    );
    text('styleStatus', named ? '填写名称后读取规则。' : '');
    if (!named) safe(() => persist('read'));
    else listTemplates(ticket);
  }
  // A <details> toggle is asynchronous and can be coalesced on quick reopen.
  // Invalidate the old binding before drawing another role or selection.
  function clearEditor() {
    ++ticket;
    enableReady(null);
    text('styleStatus', '');
  }
  clearEditor();
  $('styleEditor').addEventListener('scope-reset', clearEditor);
  $('styleEditor').ontoggle = () => {
    if ($('styleEditor').open) scopeChanged();
    else clearEditor();
  };
  $('styleScope').onchange = scopeChanged;
  $('styleContext').oninput = () => {
    ++ticket;
    enableReady(null);
    $('styleTemplate').value = '';
    text('styleStatus', '点“读取规则”检查该名称是否已有模板。');
  };
  $('styleTemplate').onchange = () => {
    ++ticket;
    enableReady(null);
    $('styleContext').value = $('styleTemplate').value;
    if ($('styleContext').value) safe(() => persist('read'));
    else {
      text('styleStatus', '填写名称后读取规则。');
      $('styleContext').focus();
    }
  };
  $('styleLearn').onchange = () => {
    resetResults();
    text('styleStatus', '点击对照排序，查看当前调整的效果。');
  };
  $('tasteSheet').addEventListener('close', () => {
    clearEditor();
    $('styleContext').value = '';
    fillTemplates([]);
    $('styleEditor').open = false;
  });
  async function persist(op) {
    const data = payload(),
      reusable = !['group', 'project'].includes(data.scope);
    if (!data.indices.length) throw Error('请先选取照片。');
    if (op !== 'read') {
      if (!loaded) throw Error('请先读取规则。');
      if (!stillBound(loaded.identity)) return;
      if (
        (op === 'clear' || reusable) &&
        !confirm(
          $('tasteRole').selectedOptions[0].text +
            ' · ' +
            $('styleScope').selectedOptions[0].text +
            ' ' +
            (reusable ? data.context : '') +
            ' · ' +
            {
              save: '保存供以后跨项目使用',
              clear: '永久清除这一范围的规则和撤销记录',
              undo: '恢复上一版规则',
            }[op] +
            '？',
        )
      )
        return;
    }
    resetResults();
    const turn = ++ticket,
      identity = styleIdentity(data);
    const previous = loaded,
      submitted = values();
    for (const id of ['styleSave', 'styleRestore', 'styleClear', 'stylePreview', 'styleExport'])
      $(id).disabled = true;
    text('styleStatus', op === 'read' ? '正在读取…' : '正在保存…');
    let result;
    try {
      result = await api('tasteRules', {
        ...data,
        op,
        version: loaded?.version,
        weights: submitted,
        confirm: op === 'clear',
        confirmFuture: reusable,
      });
    } catch (error) {
      if (turn !== ticket || !$('tasteSheet').open || !$('styleEditor').open) return;
      if (op === 'read' || !previous) enableReady(null);
      else {
        $('styleSave').disabled = $('stylePreview').disabled = false;
        $('styleRestore').disabled = !previous.canUndo;
        $('styleClear').disabled = $('styleExport').disabled = !previous.version;
      }
      text('styleStatus', error.message + ' 请核对来源与范围后重新读取。');
      return;
    }
    if (ticket !== turn || !$('tasteSheet').open || !$('styleEditor').open || !stillBound(identity))
      return;
    job.taste.hasRules = result.hasRules;
    refreshForget();
    const edited = values();
    const changedWhileSaving = previous && JSON.stringify(edited) !== JSON.stringify(submitted);
    enableReady({ ...result, identity });
    if (namedScopes.includes(data.scope)) listTemplates(turn);
    if (changedWhileSaving) {
      for (const [key, val] of Object.entries(edited)) {
        const input = $('style-' + key);
        input.value = val;
        paintWeight(input);
      }
      text('styleStatus', '已保留读取期间的调整，最新参数尚未保存。');
      return;
    }
    const message = {
      save: '已保存规则',
      undo: '已恢复上一版规则',
      clear: '已清除所选范围',
      read: result.version ? '已读取保存的规则' : '当前使用基础排序',
    };
    text('styleStatus', message[op] + ' · 仅影响对照预览');
  }
  for (const [id, op] of Object.entries({
    styleRead: 'read',
    styleSave: 'save',
    styleClear: 'clear',
    styleRestore: 'undo',
  }))
    $(id).onclick = () => safe(() => persist(op));
  $('styleExport').onclick = () => {
    if (!loaded?.version || !stillBound(loaded.identity)) return;
    download(
      { schema: 1, scope: loaded.scope, role: job.taste.role, weights: loaded.weights },
      'pixcull-ranking-rule',
    );
  };

  $('stylePreview').onclick = () =>
    safe(async () => {
      if (!loaded || !stillBound(loaded.identity) || run) return;
      resetResults();
      const turn = generation,
        identity = loaded.identity,
        weights = values(),
        learn = $('styleLearn').checked,
        request = { ...payload(), weights, learn, version: loaded.version },
        active = () => turn === generation && $('tasteSheet').open && $('styleEditor').open;
      const previewId = Array.from(crypto.getRandomValues(new Uint8Array(16)), (b) =>
        b.toString(16).padStart(2, '0'),
      ).join('');
      run = { id: job.id, previewId };
      waiting(true);
      text('styleStatus', learn ? '正在本机复核近期比片并计算排序…' : '正在本机计算组内排序…');
      let response;
      try {
        response = await api('tastePreview', { ...request, previewId });
      } catch (error) {
        if (active()) text('styleStatus', error.message + ' 请核对项目和规则后重试。');
        return;
      } finally {
        if (run?.previewId === previewId) {
          run = null;
          waiting(false);
        }
      }
      if (
        !active() ||
        !stillBound(identity) ||
        JSON.stringify(weights) !== JSON.stringify(values()) ||
        learn !== $('styleLearn').checked
      )
        return;
      const { groups, model } = response;
      showValidation(model, response.learn);
      const reason = {
        insufficient: '有效比较不足，至少需要 8 组独立选择',
        overlap: '独立样本不足。多选一只计一组，训练 5 组、复核 3 组，照片和副本不重复',
        unscored: '近期比片缺少评分，完成检测后再试',
        drift: '近期选择与过去偏好不一致，已暂停叠加',
        regression: '叠加后出现新增失误，沿用手动规则',
        noGain: '命中没有增加，沿用手动规则',
        candidate: '复核命中增加，仅在预览中叠加',
        off: '记录已暂停，沿用手动规则',
      }[model.reason];
      text(
        'styleStatus',
        (learn ? model.n + ' 条有效比较 · ' + (model.independent ?? 0) + ' 个独立组 · ' + reason + '。' : '') +
          (groups.length
            ? groups.length +
              ' 组 · ' +
              groups.reduce((n, g) => n + g.changes, 0) +
              ' 个位置变化。只预览组内排序，保留原判决。'
            : '请先查找连拍与相似组，或在「仅此组」中选至少两张。'),
      );
      const list = $('styleResults');
      let n = 0;
      const more = button('显示下一批', draw);
      function draw() {
        more.remove();
        for (const [offset, g] of groups.slice(n, n + 4).entries()) {
          const panel = node('section', null, 'tasteOrder');
          const same = g.base[0] === g.ranked[0];
          const heading = '第 ' + (n + offset + 1) + ' 组 · ' + g.ranked.length + ' 张';
          panel.setAttribute('aria-label', heading);
          const top = node('div', null, 'row split');
          top.append(node('b', heading), node('small', same ? '首选未变' : '首选有变化'));
          const line = node('div', null, 'pcCompare');
          for (const [column, i] of [g.base[0], g.ranked[0]].entries()) {
            const figure = node('figure'),
              photo = img(i);
            photo.alt = job.rows[i].name;
            const label = column ? (response.learn ? '规则与学习偏好' : '规则预览') : '基础排序';
            figure.append(node('small', label), photo, node('figcaption', job.rows[i].name));
            line.append(figure);
          }
          const order = node('details', null, 'tastePositions');
          order.append(node('summary', '查看组内顺序 · ' + g.changes + ' 个位置变化'));
          order.ontoggle = () => {
            if (!order.open || order.childElementCount > 1 || !order.isConnected) return;
            const prior = new Map(g.base.map((i, pos) => [i, pos + 1]));
            const rows = node('ol');
            const next = button('显示更多照片', appendRows);
            order.append(rows);
            function appendRows() {
              next.remove();
              const start = rows.childElementCount;
              for (const [index, id] of g.ranked.slice(start, start + 24).entries()) {
                const position = start + index + 1,
                  before = prior.get(id),
                  picture = job.rows[id];
                const item = node('li');
                const badge = picture.manual ? ' · ' + verdict[picture.manual] : '';
                item.append(
                  node('span', picture.name + badge),
                  node('span', '第 ' + before + ' 名'),
                  node('b', '第 ' + position + ' 名'),
                );
                if (position !== before) item.dataset.change = position < before ? 'rise' : 'fall';
                rows.append(item);
              }
              if (rows.childElementCount < g.ranked.length) order.append(next);
            }
            const head = node('div', null, 'tastePositionsHead');
            head.append(node('span', '照片'), node('span', '基础'), node('span', '预览'));
            order.insertBefore(head, rows);
            appendRows();
          };
          panel.append(top, line, order);
          if(g.factors?.length) panel.append(styleFactors(g.factors,g.ranked));
          list.append(panel);
        }
        n += 4;
        if (n < groups.length) list.append(more);
      }
      draw();
      if (job.taste.enabled && response.clarify.length) {
        text('styleClarify', '比较分歧照片 · ' + response.clarify.length + ' 组');
        $('stylePrompt').hidden = false;
        $('styleClarify').hidden = false;
        $('styleClarify').onclick = () =>
          safe(async () => {
            if (!active() || !loaded || !stillBound(identity)) return;
            $('styleClarify').disabled = true;
            let reply;
            try {
              reply = await api('tasteAsked', { ...request, pairs: response.clarify });
            } catch (error) {
              if (active()) {
                resetResults();
                text('styleStatus', error.message + ' 请重新对照排序。');
              }
              return;
            }
            if (!active() || !stillBound(identity)) return;
            $('styleClarify').hidden = true;
            job.taste.hasRules = true;
            tasteRound = {
              step: 0,
              project: job.id,
              pairs: reply.pairs.map((indices) => ({ indices, kind: 'similar' })),
            };
            refreshTaste();
            advanceTraining();
          });
      }
    });
})();

// A brief is a draft until the photographer confirms a concrete, revision-bound plan.
(() => {
  const sheet = $('briefSheet');
  const templates = {
    blank: '',
    client: '必交 主视觉 1张\n必交 产品细节 2张\n备选 制作花絮\n禁发 客户证件',
    wedding: '接亲 1张\n敬茶 1张\n交换戒指 1张\n双方父母合影 1张',
    conference: '08:30–09:00 签到 1张\n09:00 开场致辞 1张\n11:30–12:00 嘉宾合影 1张',
    travel: '出发 1张\n目的地 1张\n同行合影 1张\n想拍 日落',
  };
  let rules = [],
    links = [],
    pins = [],
    current = -1,
    matches = [],
    recallState = '',
    plan,
    epoch = 0,
    searchTicket = 0,
    base = null;
  const status = (s) => text('briefStatus', s);
  const fresh = () => sheet.open && base === job.id + ':' + job.revision;
  const desk = $('orderDesk');
  const productGuide = $('orderGuide').textContent;
  let spatial = false;
  const scope = () =>
    spatial
      ? {
          purpose: $('orderPurpose').value,
          audience: $('orderAudience').value,
          sequence: $('orderSequence').value,
        }
      : {};
  const spaceCategories = {mirror:'镜中人物',number:'门牌',screen:'屏幕',private:'其他隐私'};
  const spaceSequences = {sheet:'清单顺序',room:'楼层与房间',period:'时段'};
  const orderAreas = new Map();
  const loupe = $('orderLoupe'), surface=$('orderLoupeCanvas');
  let orderPeek=0, openView=null, historyTicket=0;
  const unresolved = z=>!['clear','covered'].includes(z.decision);
  function closeView() {
    ++orderPeek;
    openView=null;
    loupe.hidden=$('orderLoupeBody').hidden=true;
    surface.width=surface.height=1;
    $('orderHints').replaceChildren();
    $('orderZoneList').replaceChildren();
  }
  $('orderLoupeClose').onclick=()=>{
    const caller=openView?.caller;
    closeView();
    caller?.focus();
  };
  function resetOrderReview(data) {
    closeView();
    historyTicket++;
    $('orderHistory').hidden=!spatial || !data?.ready;
    $('orderHistory').disabled=false;
    $('orderDiff').hidden=true;
    $('orderEditions').onchange=null;
    $('orderDelta').replaceChildren();
    $('orderEditions').replaceChildren();
    text('orderHistoryInfo','');
    text('orderEditionId','');
    if (!data?.audit || data.audit!==output?.audit || data.approved) orderAreas.clear();
    if (data?.approved) data.regions?.forEach((r,n)=>orderAreas.set(n,r.zones));
  }
  function paintView() {
    const v=openView;
    if (!v?.image) return;
    const w=surface.width,h=surface.height;
    const ctx=surface.getContext('2d');
    ctx.drawImage(v.image,0,0,w,h);
    const scale=Math.max(1,w/Math.max(1,surface.clientWidth));
    const line=Math.max(1.5*scale,Math.max(w,h)/280);
    ctx.lineWidth=line;
    ctx.font='bold '+Math.max(11,Math.round(line*6))+'px sans-serif';
    if (!output.approved && $('orderGuides').checked) {
      ctx.save();
      v.hints.forEach(({rect:[x,y,x2,y2]},i)=>{
        ctx.setLineDash([3*line,2*line]);
        ctx.lineWidth=v.hot===i?line*1.6:line*.75;
        ctx.strokeStyle=v.hot===i?'#ffdf8a':'#ecf5ff';
        ctx.strokeRect(x*w,y*h,(x2-x)*w,(y2-y)*h);
        ctx.fillStyle='#18232d';
        ctx.fillRect(x*w,y*h,9*line+4,7*line+4);
        ctx.fillStyle='#fff';
        ctx.fillText(String(i+1),x*w+2,y*h+6*line);
      });
      ctx.restore();
    }
    orderAreas.get(v.n).forEach(({rect:[x,y,x2,y2],decision},i)=>{
      ctx.strokeStyle=ctx.fillStyle=unresolved({decision})?'#ffbd66':'#6ae2cf';
      ctx.strokeRect(x*w,y*h,(x2-x)*w,(y2-y)*h);
      ctx.fillRect(x*w,y*h,6*line+6,6*line+6);
      ctx.fillStyle='#14161a';
      ctx.fillText(String(i+1),x*w+1,y*h+6*line);
    });
    if (!output.approved) {
      for (const color of ['#121516','#fff']) {
        ctx.lineWidth=color==='#fff'?line:3*line;
        ctx.strokeStyle=color;
        const [x,y]=[v.x*w,v.y*h];
        ctx.beginPath();
        ctx.moveTo(x-5*line,y);ctx.lineTo(x+5*line,y);
        ctx.moveTo(x,y-5*line);ctx.lineTo(x,y+5*line);
        ctx.stroke();
      }
    }
  }
  function showAreas() {
    const v=openView, zones=orderAreas.get(v.n);
    const pending=zones.filter(unresolved).length;
    v.caller.textContent='检查成品'+(pending?' · 待核 '+pending:zones.length?' · 已核 '+zones.length:'');
    text('orderLoupeNote',pending?'还有 '+pending+' 处需核对，当前不能批准。':v.notice);
    const rows=zones.map((zone,i)=>{
      const item=node('article',null,'pcRow');
      item.dataset.pending=String(unresolved(zone));
      const label=node('label',(i+1)+' · '+spaceCategories[zone.category]);
      const picker=node('select');
      for (const [code,name] of Object.entries({pending:'待核对',hold:'需遮挡，禁止交付',clear:'无敏感内容',covered:'成品已遮挡'})) {
        picker.add(new Option(name,code));
      }
      picker.value=zone.decision;
      picker.disabled=output.approved;
      picker.onchange=()=>{
        if (busy || !fresh() || output.approved) {picker.value=zone.decision;return;}
        zone.decision=picker.value;
        $('orderReview').checked=false;
        showAreas();
        $('orderZoneList').children[i].querySelector('select').focus({preventScroll:true});
      };
      label.append(picker); item.append(label);
      if (!output.approved) item.append(button('删除标记',()=>{
        if (busy || !fresh()) return;
        zones.splice(i,1);$('orderReview').checked=false;
        showAreas();
        surface.focus({preventScroll:true});
      }));
      return item;
    });
    $('orderZoneList').replaceChildren(...rows);
    paintView();syncControls();
  }
  function addArea(rect,category) {
    if (!openView?.image || !fresh() || busy || output.approved) return;
    const zones=orderAreas.get(openView.n);
    if (zones.length>=16) return text('orderLoupeNote','每张最多标记 16 处。请先核对已有位置。');
    if (zones.some(z=>z.category===category && z.rect.every((x,i)=>Math.abs(x-rect[i])<.001)))
      return text('orderLoupeNote','此处已标记。');
    zones.push({rect,category,decision:'pending'});
    $('orderReview').checked=false;
    all('#orderRows .roomReview')[openView.n].querySelector('[name="'+category+'"]').checked=false;
    showAreas();
  }
  function markCenter() {
    const {x,y}=openView, half=Number($('orderZoneSize').value)/2;
    addArea([Math.max(0,x-half),Math.max(0,y-half),Math.min(1,x+half),Math.min(1,y+half)],$('orderCategory').value);
  }
  if (typeof ResizeObserver==='function') new ResizeObserver(()=>{
    if (openView?.image && surface.clientWidth) paintView();
  }).observe(surface);
  $('orderGuides').onchange=paintView;
  surface.onclick=e=>{
    if (!openView?.image || output.approved) return;
    const box=surface.getBoundingClientRect();
    openView.x=(e.clientX-box.left)/box.width;
    openView.y=(e.clientY-box.top)/box.height;
    markCenter();
  };
  surface.onkeydown=e=>{
    if (!openView?.image || output.approved) return;
    const step={ArrowLeft:[-1,0],ArrowRight:[1,0],ArrowUp:[0,-1],ArrowDown:[0,1],Enter:[0,0]}[e.key];
    if (!step) return;
    e.preventDefault();e.stopPropagation();
    if (e.key==='Enter') return markCenter();
    openView.x=Math.max(0,Math.min(1,openView.x+step[0]*.025));
    openView.y=Math.max(0,Math.min(1,openView.y+step[1]*.025));
    paintView();
  };
  const orderRequest=()=>({itemOrder:job.itemOrder,channels:specs(),stamp:output.stamp,...scope()});
  async function peekView(n,caller) {
    if (!fresh() || !output?.clean || busy) return;
    closeView();
    const ticket=orderPeek, batch=output,row=batch.rows[n];
    const valid=()=>orderPeek===ticket && fresh() && output===batch;
    loupe.hidden=false;
    openView={n,caller,x:.5,y:.5};
    text('orderLoupeTitle',row.file+' · 待审成品');
    text('orderLoupeNote','正在读取这一张成品…');
    try {
      const info=await api('orderLoupe',{...orderRequest(),position:n,digest:row.digest});
      if (!valid()) return;
      if (info.digest!==row.digest) throw Error('成品记录已变化。');
      const image=new Image();
      image.src='data:image/jpeg;base64,'+info.preview;
      await image.decode();
      if (!valid()) return;
      openView.image=image;
      openView.hints=info.hints;
      $('orderGuideToggle').hidden=!info.hints.length;
      $('orderGuides').checked=true;
      openView.notice=info.pressure?'系统繁忙，跳过自动提示，请逐项人工核对。':
        (info.faceAvailable?'':'人脸提示不可用。')+'候选仅提示人脸或矩形位置，不能证明已脱敏。';
      surface.width=image.naturalWidth;surface.height=image.naturalHeight;
      $('orderLoupeBody').hidden=false;
      $('orderLoupeEdit').hidden=batch.approved;
      if (!orderAreas.has(n)) orderAreas.set(n,[]);
      info.hints.forEach(({rect,kind},i)=>{
        const face=kind==='face';
        const add=button((face?'人脸':'矩形')+' '+(i+1)+' · 加入复核',()=>{
          const cat=face?'mirror':$('orderCategory').value;
          if (!face && cat==='mirror') return text('orderLoupeNote','请为矩形选择门牌、屏幕或其他隐私类型。');
          addArea(rect,cat);
        });
        add.onpointerenter=add.onfocus=()=>{openView.hot=i;paintView();};
        add.onpointerleave=add.onblur=()=>{if (openView) {openView.hot=null;paintView();}};
        $('orderHints').append(add);
      });
      showAreas();
      surface.focus({preventScroll:true});
      surface.scrollIntoView({block:'center'});
    } catch(err) {
      if (!valid()) return;
      if (err.message.includes('成品较大')) {
        text('orderLoupeNote',err.message);
        return;
      }
      clearOutput();
      note('成品未能验证，请重新预演并回读。'+err.message);
    }
  }
  $('orderHistory').onclick=async()=>{
    if (busy || !output || !fresh()) return;
    const ticket=++historyTicket;
    const valid=()=>ticket===historyTicket && fresh();
    $('orderHistory').disabled=true;
    text('orderHistoryInfo','正在读取本地修订…');
    try {
      const {history,skipped}=await api('orderHistory',orderRequest());
      if (!valid()) return;
      const options=$('orderEditions');
      options.replaceChildren();
      $('orderDiff').hidden=!history.length;
      text('orderHistoryInfo',(history.length?'最近 '+history.length+' 批 · 不含本批':'未找到同客户、同用途的其他已批准批次')+
        (skipped?' · 有历史记录无法读取':''));
      if (!history.length) return;
      history.forEach((item,i)=>options.add(new Option('修订 '+item.revision+' · '+spaceSequences[item.sequence]+' · '+item.count+' 张',i)));
      options.onchange=()=>{
        const choice=history[+options.value];
        text('orderEditionId','批次 '+choice.edition);
        const events=choice.changes;
        $('orderDelta').replaceChildren(...events.map(r=>node('article','清单行 '+r.line+' · '+
          (r.former && r.file && r.former!==r.file?r.former+' → ':'')+(r.file || r.former)+' · '+r.changes.join('、'))));
        if (!events.length) text('orderDelta','机位、顺序与源文件记录一致。');
      };
      options.onchange();
    } catch(e) {
      if (valid()) {$('orderDiff').hidden=true;text('orderHistoryInfo',e.message);}
    } finally {if (valid()) $('orderHistory').disabled=false;}
  };
  const reviewItems = () =>
    all('#orderRows .roomReview').map((group, n) => {
      const { file, digest } = output.rows[n];
      return {
        file,
        digest,
        zones:orderAreas.get(n)||[],
        ...Object.fromEntries([...group.querySelectorAll('input')].map((el) => [el.name, el.checked])),
      };
    });
  function purposeChanged() {
    clearOutput();
    for (const row of all('#orderChannels .pcRow'))
      row.hidden = spatial && row.dataset.channel !== $('orderPurpose').value;
    if (spatial && !$('orderAudience').value) note('请填写客户代号并选择用途，再预演输出。');
  }
  $('siteScope').oninput = purposeChanged;
  $('orderRows').onchange = syncControls;
  let turnId = 0,
    busy = false,
    paused = false,
    output,
    approvedDraft;
  const note = (msg) => text('orderNote', msg);
  function syncControls() {
    const canRun = output?.ready && output.done < output.rows.length;
    $('siteScope').disabled = $('orderChannels').disabled = busy;
    $('orderPreview').disabled = busy;
    $('orderPause').hidden = !busy || !canRun;
    $('orderRun').hidden = !canRun;
    $('orderRun').disabled = busy || !$('orderConsent').checked;
    $('orderConsentBox').hidden = !canRun;
    text('orderRun', output?.started ? '继续输出' : '开始输出');
    $('orderCheck').hidden = !output?.started || output.done !== output.rows.length;
    $('orderCheck').disabled = busy;
    $('orderApproveBox').hidden = $('orderApprove').hidden = !output?.clean || output.approved;
    $('orderApprove').disabled =
      busy ||
      !$('orderReview').checked ||
      (spatial &&
        (!output?.rows.length ||
          reviewItems().length !== output.rows.length ||
          [...orderAreas.values()].some(zones=>zones.some(unresolved)) ||
          !!$('orderRows').querySelector('.roomReview input:not(:checked)')));
    $('orderDownload').hidden = !output?.audit;
    $('orderDownload').disabled = busy;
  }
  function clearOutput() {
    ++turnId;
    busy = paused = false;
    resetOrderReview();
    output = null;
    $('orderConsent').checked = $('orderReview').checked = false;
    $('orderRows').replaceChildren();
    $('orderProgress').hidden = true;
    $('orderPath').hidden = true;
    $('orderPath').open = false;
    text('orderLocation', '');
    syncControls();
    note('先预演文件名与原片关联。预演不会写出照片。');
  }
  function invalidateDesk() {
    desk.hidden = true;
    desk.open = false;
    approvedDraft = null;
    spatial = false;
    $('orderAudience').value = '';
    $('orderSequence').value = 'sheet';
    $('orderPurpose').replaceChildren();
    clearOutput();
    $('orderChannels').replaceChildren();
  }
  function showOrder(saved) {
    if (!fresh() || saved.revision !== job.revision) return;
    const required = saved.brief.items.filter((r) => r.minimum);
    spatial = required.length > 0 && required.every((r) => r.kind === 'space');
    if (!required.length || (!spatial && required.some((r) => r.kind !== 'product'))) return;
    text('orderTitle', spatial ? '空间交付与隐私复核' : '商品输出与交付核对');
    text(
      'orderGuide',
      spatial
        ? '按用途独立编号，文件名不含地址。保留原比例，只缩小，输出 sRGB 并移除定位。'
        : productGuide,
    );
    text(
      'orderReviewText',
      spatial
        ? '已打开实际成品，逐张确认当前客户可以接收此批照片'
        : '已逐张核对实际成品的商品、色号、规格与角度',
    );
    $('siteScope').hidden = !spatial;
    $('orderWhiteNote').hidden = spatial;
    approvedDraft = JSON.stringify(payload());
    for (const channel of new Set(required.map((r) => r.fields.at(-1)))) {
      if (spatial) $('orderPurpose').add(new Option(channel, channel));
      const row = node('div', null, 'pcRow');
      row.dataset.channel = channel;
      const side = node('input'),
        format = node('select'),
        white = node('input');
      Object.assign(side, { type: 'number', min: 64, max: 65535, step: 1, value: 2400 });
      white.type = 'checkbox';
      for (const key of ['JPEG', 'PNG', 'TIFF16']) format.add(new Option(key, key));
      for (const [control, title] of [
        [side, '最长边 · 像素'],
        [format, '文件格式'],
        [white, '核对白底'],
      ]) {
        const label = node('label', control === white ? null : title);
        label.append(control);
        if (control === white) {
          label.className = 'pcCheck';
          label.hidden = spatial;
          label.append(title);
        }
        row.append(label);
      }
      row.prepend(node('strong', channel));
      $('orderChannels').append(row);
    }
    desk.hidden = false;
    if (spatial) purposeChanged();
    else runOrder('orderStatus');
  }
  function specs(restored) {
    return all('#orderChannels .pcRow')
      .filter((row) => !row.hidden)
      .map((row) => {
        const channel = row.dataset.channel;
        const [side, kind, white] = row.querySelectorAll('input,select');
        const preset = restored?.find((c) => c.channel === channel);
        if (preset) {
          side.value = preset.side;
          kind.value = preset.kind;
          white.checked = preset.white;
        }
        return { channel, side: side.valueAsNumber, kind: kind.value, white: white.checked };
      });
  }
  function displayOrder(data) {
    resetOrderReview(data);
    output = data;
    const list = $('orderRows');
    const progress = $('orderProgress');
    progress.hidden = !data.started;
    progress.max = data.rows.length;
    progress.value = data.done;
    $('orderPath').hidden = !data.directory;
    text(
      'orderPathLabel',
      spatial ? (data.reviewedDirectory ? '查看已复核副本目录' : '查看本地待审目录') : '查看成品目录',
    );
    text('orderLocation', data.reviewedDirectory || data.directory || '');
    const cards = data.rows.map((r, index) => {
      const card = node('div', null, 'orderPair');
      const photo = img(r.i);
      photo.loading = 'lazy';
      const body = node('div');
      const size = r.size ? r.size.join(' × ') + ' px · ' + r.space : '长边 ≤ ' + r.side + ' px';
      body.append(
        node('b', r.file),
        node('small', job.rows[r.i].name + ' · ' + size + ' · 路径 ' + r.length + ' 字节'),
      );
      if (r.cornerMin != null) body.append(node('small', '四角最低均值 ' + r.cornerMin));
      const badge = node(
        'span',
        r.issues.join('、') ||
          (data.audit ? '已核对' : index < data.done ? '已输出' : '第 ' + r.line + ' 行'),
      );
      card.dataset.warning = String(!!r.issues.length);
      card.append(photo, body, badge);
      if (spatial) {
        body.prepend(node('small', r.fields.join(' · ')));
        if (data.clean) {
          const zones=orderAreas.get(index) || [],pending=zones.filter(unresolved).length;
          const open=button('检查成品'+(pending?' · 待核 '+pending:zones.length?' · 已核 '+zones.length:''),()=>peekView(index,open));
          open.className='orderView';
          open.setAttribute('aria-label',r.file+' 检查成品');
          card.append(open);
        }
        if (data.clean && !data.approved) {
          const group = node('fieldset', null, 'roomReview');
          group.append(node('legend', '已确认该项可以交付'));
          for (const [id, title] of [
            ['mirror', '镜中人物'],
            ['number', '门牌'],
            ['screen', '屏幕'],
            ['private', '其他隐私'],
          ]) {
            const label = node('label', null, 'pcCheck'),
              check = node('input');
            check.type = 'checkbox';
            check.name = id;
            label.append(check, title);
            group.append(label);
          }
          card.append(group);
        }
      }
      return card;
    });
    for (const name of data.extras || []) cards.push(node('div', '多交 · ' + name, 'orderExtra'));
    list.replaceChildren(...cards);
    const n = data.rows.filter((r) => r.issues.length).length + (data.extras?.length || 0);
    note(
      n
        ? n + ' 项例外 · 请修正后重新核对'
        : data.approved
          ? '已人工批准此批成品 · ' + data.audit.slice(0, 10)
          : data.reviewChanged
            ? '已复核副本有变化 · 已撤销批准，请检查待审文件。'
            : data.clean
              ? spatial
                ? '待审文件一致 · 点击「检查成品」逐张核对隐私。'
                : '文件核对通过 · 请打开成品目录，逐张核对实物与角度。'
              : data.started
                ? '已输出 ' +
                  data.done +
                  ' / ' +
                  data.rows.length +
                  (data.done === data.rows.length ? ' · 请回读成品' : ' · 可以续做')
                : '待输出 ' + data.rows.length + ' 张 · 请逐项核对名称与照片',
    );
    syncControls();
  }
  async function runOrder(action) {
    if (busy || desk.hidden || !fresh()) return;
    const ticket = ++turnId;
    const valid = () =>
      ticket === turnId && fresh() && !desk.hidden && approvedDraft === JSON.stringify(payload());
    try {
      if (!valid()) return invalidateDesk();
      closeView();
      const params = { itemOrder: job.itemOrder, channels: specs(), stamp: output?.stamp, ...scope() };
      if (spatial && action === 'orderApprove') {
        if ([...orderAreas.values()].some(zones=>zones.some(unresolved))) return note('请先处理仍需遮挡或待核的区域。');
        params.checks = reviewItems();
      }
      const go = action === 'orderStart';
      const agree = go ? $('orderConsent').checked : $('orderReview').checked;
      if ((go || action === 'orderApprove') && !agree) return;
      busy = true;
      paused = false;
      $('orderConsent').checked = $('orderReview').checked = false;
      syncControls();
      note(go ? '正在准备输出…' : '正在核对清单与文件…');
      let data = await api(action, { ...params, confirm: agree, audit: output?.audit });
      if (!valid()) return;
      if (action === 'orderStatus') {
        if (!data.found) return clearOutput();
        specs(data.channels);
      }
      if (go) {
        output = data;
        const meter = $('orderProgress');
        meter.max = data.rows.length;
        meter.hidden = false;
        while (!paused && data.done < data.rows.length) {
          meter.value = data.done;
          note('正在输出 ' + (data.done + 1) + ' / ' + data.rows.length);
          data = await api('orderStep', { ...params, done: data.done, allowPause:true });
          if (!valid()) return;
          output = data;
          if (data.pressurePaused) paused=true;
        }
      }
      displayOrder(data);
      if (data.pressurePaused) note('系统持续繁忙，已暂停输出 · 完成 '+data.done+' / '+data.rows.length+
        '。已写出的文件会保留，负载下降后请核对并继续。');
    } catch (err) {
      if (ticket !== turnId) return;
      clearOutput();
      note(err.message + ' · 已保留写出的文件，请重新预演。');
    } finally {
      if (ticket === turnId) {
        busy = false;
        syncControls();
      }
    }
  }
  $('orderChannels').oninput = clearOutput;
  $('orderConsent').onchange = $('orderReview').onchange = syncControls;
  $('orderPreview').onclick = () => runOrder('orderPreview');
  $('orderRun').onclick = () => runOrder('orderStart');
  $('orderPause').onclick = () => {
    paused = true;
    note('写完当前照片后暂停…');
  };
  $('orderCheck').onclick = () => runOrder('orderVerify');
  $('orderApprove').onclick = () => runOrder('orderApprove');
  $('orderDownload').onclick = () => {
    if (!output?.audit || busy || !fresh()) return;
    const { rows, extras, audit, approved, clean, channels } = output;
    if (spatial) {
      const manifest = rows.map(({ file, digest, line, i, side, size, kind, issues }) => ({
        file,
        digest,
        line,
        i,
        side,
        size,
        kind,
        issues,
      }));
      return download(
        {
          schema: 'pixcull.space-audit.v1',
          audit,
          approved,
          clean,
          revision: job.revision,
          sequence: $('orderSequence').value,
          manifest,
          extraCount: extras.length,
        },
        '空间交付核对',
      );
    }
    download(
      { schema: 'pixcull.product-audit.v1', audit, approved, clean, channels, rows, extras },
      '商品交付核对',
    );
  };
  function resetPlan() {
    invalidateDesk();
    ++epoch;
    plan = null;
    refreshReceipt = null;
    $('briefResume').hidden = true;
    $('briefApply').disabled = true;
    $('briefResult').hidden = true;
    $('briefConflict').hidden = true;
    $('briefFixes').replaceChildren();
    const required = rules.filter((r) => !r.optional).length;
    const assigned = rules.filter((r, i) => !r.optional && links[i].size).length;
    const uncertain = rules.filter((r) => r.unclear).length;
    $('briefPlan').disabled = !rules.length || !!uncertain || assigned < required;
    status(
      !rules.length
        ? '拆分要求后逐项关联照片。'
        : uncertain
          ? uncertain + ' 项需澄清，请定位原文并修改。'
          : required
            ? assigned + ' / ' + required + ' 项必交或禁发已关联'
            : '本清单未设必交或禁发要求。',
    );
  }
  const when = (r) => {
    if (!r.window) return '';
    const minute = (t) =>
      String(Math.floor(t / 60)).padStart(2, '0') + ':' + String(t % 60).padStart(2, '0');
    const [start, end] = r.window;
    return minute(start) + (start === end ? '' : '–' + minute(end) + (end < start ? ' 次日' : ''));
  };
  const rowLabel = (r) => (r.unclear ? '需澄清' : r.state || (r.forbidden ? '禁发' : '必交'));
  const wall = $('productGrid'), angle = $('productAngle'), color = $('productColor');
  const code = $('productCode'), first = $('productFirst'), last = $('productLast');
  const productNote = (message)=>text('productStatus',message);
  let segmentTurn=0, segmentProof=null, dragged=null;
  const isShot = (r) => r?.kind==='product' && r.state==='必拍';
  const slateInput = $('slateInput'),
    slateRows = $('slateRows');
  const slateStatus = (message) => text('slateState', message);
  const slateCodes = () => [...new Set(rules.filter(isShot).map((r) => r.fields[0]))];
  let slatePlan = null,
    slateIndex = null,
    slateEpoch = 0;
  function releaseSlate() {
    slateIndex = null;
    text('slateSelection', '');
    for (const row of slateRows.querySelectorAll('section[aria-current]'))
      row.removeAttribute('aria-current');
    for (const input of [code, first, last]) input.readOnly = !!slateInput.value.trim();
  }
  function invalidateSlate(clearText = false) {
    ++slateEpoch;
    slatePlan = null;
    if (clearText) {
      slateInput.value = '';
      $('slatePanel').open = false;
    }
    slateRows.replaceChildren();
    slateStatus('');
    resetSegment();
    releaseSlate();
    code.value = '';
    $('slateCheck').disabled = false;
    if (slateInput.value.trim()) slateStatus('请先核对全部记录。清空连续记录后可单独录入拍摄段。');
  }
  slateInput.oninput = () => invalidateSlate();
  $('slateClear').onclick = () => {
    if (slateInput.value.trim() && !confirm('清空本次连续记录？已经手动关联的候选将保留。')) return;
    invalidateSlate(true);
    code.focus();
  };
  function chooseSlate(plan, n, section) {
    if (!fresh() || slatePlan !== plan || plan.source !== slateInput.value) return;
    const part = plan.rows[n];
    if (part.skip) return;
    if (!isShot(rules[current]) || rules[current].fields[0] !== part.code || $('productPreview').disabled) {
      slateStatus('请在商品矩阵中选择货号 ' + part.code + ' 对应的色号和角度，再选此段。');
      return;
    }
    resetSegment();
    releaseSlate();
    slateIndex = n;
    section.setAttribute('aria-current', 'true');
    first.value = String(part.first + 1);
    last.value = String(part.last + 1);
    code.value = part.code;
    text('slateSelection', '第 ' + (n + 1) + ' 段 · 已锁定边界。修改连续记录后需要重新核对。');
    slateStatus('已选第 ' + (n + 1) + ' 段，尚未关联。');
    $('productPreview').focus();
    $('productPreview').click();
  }
  function renderSlate(plan, restore) {
    const keep = slateRows.scrollTop;
    slateRows.replaceChildren();
    plan.rows.forEach((part, n) => {
      const section = node('section'),
        next = plan.rows[n + 1];
      const label =
        '第 ' + (n + 1) + ' 段 · #' + (part.first + 1) + '–' + (part.last + 1) + ' · ' + part.code;
      if (part.skip) section.append(node('strong', label + ' · 不关联'));
      else section.append(button(label + ' · 查看边界', () => chooseSlate(plan, n, section)));
      if (next) {
        const actions = node('div', null, 'slateEdge');
        actions.append(node('span', '下一段从 #' + (next.first + 1) + ' 开始'));
        for (const delta of [-1, 1]) {
          const shift = button(delta === -1 ? '提前一帧' : '推后一帧', () => {
            if (slatePlan !== plan || !fresh()) return;
            // Change both sides of the cut in one edit, leaving no gap or overlap.
            slateInput.value = plan.rows
              .map((r, j) =>
                [r.first + 1 + (j === n + 1 ? delta : 0), r.last + 1 + (j === n ? delta : 0), r.code].join(
                  ' '
                )
              )
              .join('\n');
            void checkSlate({ n, delta, keep: slateRows.scrollTop });
          });
          shift.disabled = delta < 0 ? part.first === part.last : next.first === next.last;
          shift.setAttribute('aria-label', '第 ' + (n + 2) + ' 段起点' + shift.textContent);
          shift.dataset.delta = String(delta);
          actions.append(shift);
        }
        section.append(actions);
      }
      section.tabIndex = -1;
      slateRows.append(section);
    });
    slateRows.scrollTop = restore?.keep ?? keep;
    if (restore) {
      const row = slateRows.children[restore.n];
      const control = row.querySelector('[data-delta="' + restore.delta + '"]');
      (control.disabled ? row : control).focus({ preventScroll: true });
      row.scrollIntoView({ block: 'nearest' });
    }
  }
  async function checkSlate(restore = null) {
    if (!fresh()) return;
    invalidateSlate();
    const turn = slateEpoch,
      source = slateInput.value;
    const live = () => turn === slateEpoch && fresh() && source === slateInput.value;
    $('slateCheck').disabled = true;
    slateStatus('正在检查连续性和货号…');
    try {
      const data = await api('shotSlate', { itemOrder: job.itemOrder, slate: source, codes: slateCodes() });
      if (!live()) return;
      slatePlan = { source, rows: data.rows };
      renderSlate(slatePlan, restore);
      slateStatus(
        (restore ? '已调整边界。' : '') +
          data.rows.filter((r) => !r.skip).length +
          ' 段待逐一核对 · ' +
          data.rows.filter((r) => r.skip).length +
          ' 段跳过。请先在商品矩阵选中对应角度。'
      );
    } catch (error) {
      if (live()) slateStatus(error.message);
    } finally {
      if (live()) $('slateCheck').disabled = false;
    }
  }
  $('slateCheck').onclick = () => checkSlate();
  function resetSegment() {
    ++segmentTurn;
    segmentProof=null;
    $('productConfirm').checked=false;
    $('productDecision').hidden=true;
    $('productBind').disabled=true;
    $('productRange').replaceChildren();
    productNote('');
  }
  function selectProduct(n) {
    if (current!==n) inspect(n);
    $('productGrid').querySelector('[data-target="'+n+'"]')?.focus();
  }
  function allowProductReuse(n, additions) {
    if (!isShot(rules[n])) return true;
    const shared = additions.filter(i => rules.some((r,k) => n!==k && isShot(r) && links[k].has(i)));
    return !shared.length || confirm('另一个商品行已关联第 '+shared.map(i=>i+1).join('、')+
      ' 帧。确认复用为候选？不会重复计入必交张数。');
  }
  function joinProduct(n, indices) {
    if (!fresh() || !isShot(rules[n])) return;
    const blocked = limitations();
    const invalid = indices.find(i=>!Number.isInteger(i) || i<0 || i>=job.rows.length ||
      blocked.has(i) || job.rows[i].darkFrame);
    if (invalid!==undefined) return productNote('帧号无效或含受限照片，未改变关联。');
    const additions=indices.filter(i=>!links[n].has(i));
    if (!additions.length) return productNote('候选已在当前行。');
    if (!allowProductReuse(n, additions)) return;
    if (current!==n) inspect(n);
    rememberChange();
    for (const i of additions) links[n].add(i);
    drawPhotos();
    refreshRules();
    resetPlan();
    resetSegment();
    releaseSlate();
    productNote('已加入 '+additions.length+' 张候选，原片与文件名未改动。');
    code.value='';
  }
  const resetProductCompare = (() => {
    const ref = $('skuRef'), frame = $('skuFrame'), light = $('skuLight');
    const material = $('skuMaterial'), target = $('skuTarget'), radius = $('skuRadius');
    const run = $('skuRun'), pin = $('skuPin'), verdict = $('skuOpinion'), save = $('skuSave');
    const views = $('skuViews'), measure = $('skuMeasure'), note = s => text('skuStatus', s);
    const display = $('skuDisplay'),
      displayBar = $('skuDisplayBar');
    const displayNote = (value) => text('skuDisplayState', value);
    let displayTurn = 0,
      switching = false;
    function resetDisplay() {
      ++displayTurn;
      switching = false;
      display.value = 'srgb';
      displayBar.hidden = true;
      displayNote('');
      views.querySelectorAll('.skuImage canvas').forEach((layer) => layer.remove());
    }
    display.onchange = async () => {
      if (!result || !fresh()) return;
      const current = ++displayTurn;
      verdict.value = '';
      views.querySelectorAll('.skuImage canvas').forEach((layer) => layer.remove());
      if (display.value === 'srgb') {
        switching = false;
        displayNote('已切回 sRGB 预览。取样值未变。');
        controls();
        return;
      }
      switching = true;
      controls();
      displayNote('正在检查显示支持…');
      try {
        const photos = [...views.querySelectorAll('.skuImage img')];
        if (photos.length !== 2) throw Error();
        await Promise.all(photos.map((image) => image.decode()));
        if (current !== displayTurn || !fresh()) return;
        const layers = photos.map((image) => {
          const layer = node('canvas');
          layer.width = image.naturalWidth;
          layer.height = image.naturalHeight;
          layer.setAttribute('aria-hidden', 'true');
          const context = layer.getContext('2d', { colorSpace: 'display-p3' });
          if (context?.getContextAttributes?.().colorSpace !== 'display-p3') throw Error();
          context.drawImage(image, 0, 0);
          return layer;
        });
        photos.forEach((image, i) => image.after(layers[i]));
        displayNote(
          matchMedia('(color-gamut: p3)').matches
            ? '已使用 Display P3 画布。显示器校准需另行确认。'
            : '已使用 Display P3 画布。设备未报告 P3 显示能力，仍需在广色域屏复核。'
        );
      } catch {
        if (current !== displayTurn) return;
        display.value = 'srgb';
        displayNote('此环境无法确认 P3 画布，已保留 sRGB 预览。');
      } finally {
        if (current === displayTurn) {
          switching = false;
          controls();
        }
      }
    };
    const cardFile = $('skuCardFile'),
      cardChoose = $('skuCardChoose'),
      cardSave = $('skuCardSave');
    const cardApply = $('skuCardApply'),
      cardPreview = $('skuCardPreview');
    const cardNote = (s) => text('skuCardStatus', s);
    let cardTurn = 0,
      pendingCard = null,
      activeProof = null;
    const fieldsFor = (entry) => rules[entry.n].fields;
    function clearCard(message = '') {
      ++cardTurn;
      pendingCard = null;
      cardFile.value = '';
      cardPreview.hidden = true;
      text('skuCardSettings', '');
      cardNote(message);
    }
    function readReference(raw) {
      const card = JSON.parse(raw),
        a = chosen(ref);
      if (
        card?.schema !== 'pixcull.reference.v1' ||
        typeof card.key !== 'string' ||
        !/^[0-9a-f]{64}$/.test(card.key) ||
        !a ||
        JSON.stringify(card.fields) !== JSON.stringify(fieldsFor(a))
      )
        throw Error('请选择参考卡对应的商品行与原角度。');
      const options = [light, material, target, radius],
        values = [card.light, card.material, card.target, card.radius];
      const labels = options.map(
        (select, i) => [...select.options].find((o) => o.value === values[i])?.textContent
      );
      if (
        !labels.every(Boolean) ||
        !Array.isArray(card.point) ||
        card.point.length !== 2 ||
        !card.point.every((v) => Number.isFinite(v) && v >= 0 && v <= 1)
      )
        throw Error('参考卡的取样条件不完整。');
      text(
        'skuCardSettings',
        [
          ...fieldsFor(a),
          ...labels,
          '取样中心 ' + card.point.map((n) => (n * 100).toFixed(1) + '%').join(' / '),
        ].join(' · ')
      );
      pendingCard = card;
      cardPreview.hidden = false;
      cardNote('条件尚未应用。复核时将重新读取当前两张照片，清空本次目测结论。');
      cardApply.focus();
    }
    cardChoose.onclick = () => cardFile.click();
    cardFile.onchange = async () => {
      const file = cardFile.files[0];
      if (!file) return;
      clearCard();
      const serial = cardTurn,
        t = turn;
      if (file.size > 8192 || !file.size) return cardNote('请选择 8 KB 以内的参考卡文件。');
      try {
        const raw = await file.text();
        if (serial !== cardTurn || t !== turn || !fresh() || reference || !chosen(frame)) return;
        readReference(raw);
      } catch (e) {
        if (serial === cardTurn && t === turn && fresh())
          cardNote(e instanceof SyntaxError ? '参考卡格式有误。' : e.message);
      }
    };
    $('skuCardCancel').onclick = () => {
      clearCard();
      cardChoose.focus();
    };
    $('skuCard').ontoggle = () => {
      if (!$('skuCard').open) clearCard();
    };
    cardApply.onclick = () => {
      if (!pendingCard || reference || !fresh()) return;
      const card = pendingCard;
      clearResult('正在核对参考卡…');
      void compare(false, -1, false, card);
    };
    cardSave.onclick = () => compare(false, -1, false, null, true);
    const center = () => [0.5, 0.5];
    let entries = [], points = [center(), center()], turn = 0, result, reference, timer;
    const chosen = select => select.value ? entries[Number(select.value)] : null;
    // Limits belong to the photographer's channel in this dialog. A
    // level is a manually aligned guide, never an inferred straight edge.
    const specs = new Map(), guidesByPhoto = new Map(), framing = $('skuComposition');
    const limits = [
      ['min', '最小占比 %', 100], ['max', '最大占比 %', 100],
      ['space', '最小边距 %', 50], ['corner', '四角最低亮度', 255],
      ['tilt', '最大倾斜 °', 90],
    ];
    let geometry = [];
    const limitFile = $('skuLimitsFile'),
      restoreLimits = $('skuLimitsRestore'),
      undoLimits = $('skuLimitsUndo');
    const limitNote = (textValue) => text('skuLimitsStatus', textValue);
    let ruleDraft = null,
      priorRules = null,
      limitSerial = 0;
    function resetLimits() {
      ++limitSerial;
      ruleDraft = priorRules = null;
      restoreLimits.hidden = undoLimits.hidden = true;
      limitFile.value = '';
      limitNote('');
    }
    const currentRules = () => [
      ...new Map(geometry.map(({ channel, limits }) => [channel, { channel, limits }])).values(),
    ];
    function readRules(raw) {
      const doc = JSON.parse(raw),
        allowed = new Set(result.rows.map((row) => row.channel));
      if (
        doc?.schema !== 'pixcull.composition.v1' ||
        !Array.isArray(doc.channels) ||
        doc.channels.length < 1 ||
        doc.channels.length > 2
      )
        throw Error('请选择由构图面板保存的范围文件。');
      const next = [],
        labels = [];
      for (const line of doc.channels) {
        if (!line || !allowed.delete(line.channel)) throw Error('含重复或不属于当前视角的渠道，未应用。');
        const spec = line.limits;
        if (!spec || typeof spec !== 'object' || Object.keys(spec).length !== limits.length)
          throw Error('范围字段不完整。');
        const changes = [];
        for (const [key, title, max] of limits) {
          const v = spec[key];
          if (v !== null && (!Number.isFinite(v) || v < 0 || v > max)) throw Error('范围数值无效，未应用。');
          if (v !== null) changes.push(title + ' ' + v);
        }
        if (spec.min != null && spec.max != null && spec.min > spec.max)
          throw Error('占比上下限颠倒，未应用。');
        labels.push(line.channel + ' · ' + (changes.join('，') || '清空本渠道限制'));
        next.push({ channel: line.channel, limits: spec });
      }
      ruleDraft = next;
      limitNote('请核对即将替换的范围。' + labels.join('。'));
      restoreLimits.hidden = false;
      restoreLimits.focus();
    }
    function applyRules(items) {
      for (const row of items)
        specs.set(
          row.channel,
          Object.fromEntries(limits.map(([k]) => [k, row.limits[k] == null ? '' : String(row.limits[k])]))
        );
      buildFraming(result);
      editFraming();
    }
    $('skuLimitsSave').onclick = () => {
      if (!fresh() || !result || !validateFraming()) return;
      download({ schema: 'pixcull.composition.v1', channels: currentRules() }, 'PixCull-Composition');
      limitNote('已保存当前渠道的构图范围，不含照片或目测意见。');
    };
    $('skuLimitsLoad').onclick = () => limitFile.click();
    limitFile.onchange = async () => {
      const file = limitFile.files[0];
      if (!file) return;
      resetLimits();
      const serial = limitSerial,
        t = turn;
      if (!file.size || file.size > 8192) return limitNote('请选择 8 KB 以内的范围文件。');
      try {
        const raw = await file.text();
        if (serial === limitSerial && t === turn && fresh() && result) readRules(raw);
      } catch (e) {
        if (serial === limitSerial && t === turn && fresh())
          limitNote(e instanceof SyntaxError ? '范围文件格式错误。' : e.message);
      }
    };
    restoreLimits.onclick = () => {
      if (!ruleDraft || !fresh() || !result || !validateFraming()) return;
      const previous = currentRules();
      applyRules(ruleDraft);
      resetLimits();
      priorRules = previous;
      undoLimits.hidden = false;
      limitNote('已更新范围。未指定渠道保持原设置，请重新目测。');
      undoLimits.focus();
    };
    undoLimits.onclick = () => {
      if (!priorRules || !fresh() || !result) return;
      applyRules(priorRules);
      resetLimits();
      limitNote('已撤销导入，原范围已恢复。');
      $('skuLimitsLoad').focus();
    };
    function validateFraming() {
      let valid = true;
      geometry = [];
      if (!result) return true;
      const thresholds = new Map();
      for (const field of $('skuThresholds').children) {
        const item = {};
        for (const control of field.querySelectorAll('input')) {
          const ok = control.validity.valid;
          control.setAttribute('aria-invalid', String(!ok));
          if (!ok) valid = false;
          item[control.dataset.limit] = control.value === '' ? null : control.valueAsNumber;
        }
        if (item.min !== null && item.max !== null && item.min > item.max) {
          field.querySelector('[data-limit="max"]').setAttribute('aria-invalid', 'true');
          valid = false;
        }
        thresholds.set(field.dataset.channel, item);
      }
      text('skuValidation', valid ? '' : '请核对范围。最小占比不能大于最大占比，边距不超过 50%，亮度为 0 至 255。');
      for (const [k, row] of result.rows.entries()) {
        const box = views.children[k], form = box.querySelector('.skuGuide');
        const spec = thresholds.get(row.channel);
        const report = {channel:row.channel, limits:spec, warnings:[], margins:null, level:null};
        const notes = report.warnings, line = box.querySelector('.skuLevel');
        const [confirm, draw, left, right] = form.querySelectorAll('input');
        line.hidden = !draw.checked;
        left.parentElement.hidden = right.parentElement.hidden = !draw.checked;
        if (draw.checked) {
          const [w,h] = row.previewSize;
          const a = +left.value, b = +right.value;
          const degrees = Math.atan2((b-a)*h/100, w) * 180 / Math.PI;
          report.level = {left:a, right:b, degrees};
          line.style.top = a + '%';
          line.style.transform = 'rotate(' + degrees + 'deg)';
          line.style.width = (100 / Math.cos(degrees*Math.PI/180)) + '%';
          if (spec.tilt !== null && Math.abs(degrees) > spec.tilt) notes.push('水平超限');
        } else if (spec.tilt !== null) notes.push('请先对齐水平线');
        const {edge} = row;
        if (edge.corners && spec.corner !== null && Math.min(...edge.corners) < spec.corner)
          notes.push('角落偏暗');
        report.manual = !edge.box || !confirm.checked;
        if (report.manual) notes.push(edge.reason || '主体与阴影需人工核对');
        else {
          const [x,y,r,b] = edge.box;
          report.margins = [x,y,1-r,1-b].map(n => n*100);
          if (edge.touches) notes.push('可能切边');
          if (spec.space !== null && Math.min(...report.margins)+1e-6 < spec.space) notes.push('边距不足');
          if (spec.min !== null && edge.area < spec.min) notes.push('主体偏小');
          if (spec.max !== null && edge.area > spec.max) notes.push('主体偏大');
        }
        const summary = [report.margins && '左上右下 % · '+report.margins.map(v=>v.toFixed(1)).join(' / '),
          report.level && '手动水平线 '+report.level.degrees.toFixed(2)+'°',
          valid && (notes.join(' · ') || (Object.values(spec).every(v=>v===null) ?
            '未设渠道限制' : '已测项目未超限，仍需目测'))];
        form.querySelector('output').textContent = summary.filter(Boolean).join('　');
        geometry.push(report);
      }
      $('skuLimitsSave').disabled=restoreLimits.disabled=!valid;
      return valid;
    }
    function editFraming() {
      verdict.value = '';
      controls();
    }
    function buildFraming(data) {
      const root = $('skuThresholds');
      root.replaceChildren();
      framing.hidden = false;
      for (const channel of new Set(data.rows.map(r => r.channel))) {
        const field = node('fieldset');
        field.dataset.channel = channel;
        field.append(node('legend', channel));
        const values = specs.get(channel) || {};
        for (const [key,title,max] of limits) {
          const label = node('label',title), input = node('input');
          Object.assign(input,{type:'number', min:'0', max:String(max), step:'any',
            placeholder:'不限',value:values[key] || ''});
          input.dataset.limit = key;
          input.oninput = () => {
            resetLimits();
            values[key] = input.value;
            specs.set(channel, values);
            editFraming();
          };
          label.append(input);
          field.append(label);
        }
        root.append(field);
      }
    }
    function guides(row) {
      const group = node('div',null,'skuGuide');
      const cacheKey = JSON.stringify([row.version,material.value]);
      const positions = guidesByPhoto.get(cacheKey) || [false,false,'50','50'];
      for (const [k,title] of ['纯白底深色主体，无明显阴影','手动对齐水平线','左端高度','右端高度'].entries()) {
        const label = node('label'), input = node('input');
        input.type = k < 2 ? 'checkbox' : 'range';
        if (!k) input.disabled = !row.edge.box;
        if (k < 2) input.checked = positions[k];
        if (k > 1) {
          input.min = 0;
          input.max = 100;
          input.step = 0.1;
          input.value = positions[k];
          label.hidden = true;
        }
        input.oninput = () => {
          positions[k] = k < 2 ? input.checked : input.value;
          guidesByPhoto.set(cacheKey,positions);
          editFraming();
        };
        label.append(input, node('span', title));
        group.append(label);
      }
      group.append(node('output'));
      return group;
    }
    const detailTools = $('skuDetailTools'), patches = $('skuPatches');
    const batch = $('skuBatch'),
      chosenReason = $('skuBatchReason'),
      issueList = $('skuBatchRows');
    const exportMarks = $('skuBatchExport');
    chosenReason.replaceChildren(
      new Option('请先选择处理意见', ''),
      ...[...$('skuReason').options].map((o) => o.cloneNode(true))
    );
    const marksMessage = (s) => text('skuBatchStatus', s);
    let stagedMarks = [],
      markTurn = 0;
    function stageList() {
      ++markTurn;
      issueList.replaceChildren();
      marksMessage('');
      batch.hidden = !stagedMarks.length;
      if (batch.hidden) batch.open = false;
      chosenReason.value = '';
      exportMarks.disabled = true;
      text('skuBatchCount', stagedMarks.length ? ' · ' + stagedMarks.length + ' 处' : '');
      stagedMarks.forEach((entry, n) => {
        const li = node('li');
        const spec =
          entry.fields.join(' · ') +
          ' · #' +
          (entry.index + 1) +
          ' · 原片 ' +
          entry.source.slice(0, 2).join(', ');
        const remove = button('移除', () => {
          stagedMarks.splice(n, 1);
          stageList();
          (
            issueList.children[Math.min(n, stagedMarks.length - 1)]?.querySelector('button') ||
            $('skuStageMark')
          ).focus();
        });
        remove.setAttribute('aria-label', '移除 ' + spec);
        li.append(node('span', spec), remove);
        issueList.append(li);
      });
    }
    $('skuStageMark').onclick = () => {
      if (!result || !details || !fresh()) return;
      const scope = $('skuWhich').value,
        added = [];
      for (const [k, item] of details.entries()) {
        if (scope !== 'both' && scope !== String(k)) continue;
        const entry = chosen(k ? frame : ref);
        if (!entry || fieldsFor(entry).slice(0, 3).includes('—')) return note('请先补全商品货号、色号和规格。');
        if (stagedMarks.length && stagedMarks[0].group !== entry.group) {
          batch.open = true;
          return marksMessage('暂存中还有另一款商品。请先保存或清空，再核对新的商品。');
        }
        const { edited, source } = pixelPosition(item),
          version = result.rows[k].version;
        if (
          stagedMarks.some(
            (v) => v.version === version && v.edited[0] === edited[0] && v.edited[1] === edited[1]
          )
        )
          continue;
        added.push({
          index: entry.i,
          version,
          edited,
          source,
          group: entry.group,
          fields: fieldsFor(entry),
          line: rules[entry.n].raw,
        });
      }
      if (stagedMarks.length + added.length > 24) return note('本清单最多 24 处，请先保存当前清单。');
      if (added.length) {
        stagedMarks.push(...added);
        stageList();
      }
      batch.open = true;
      marksMessage(added.length ? '新增 ' + added.length + ' 处。请核对统一处理意见。' : '已暂存相同位置。');
    };
    $('skuBatchClear').onclick = () => {
      if (!confirm('清空本次跨角度检查点？当前两张照片的单独标记仍然保留。')) return;
      stagedMarks = [];
      stageList();
    };
    chosenReason.onchange = () => {
      ++markTurn;
      marksMessage('');
      exportMarks.disabled = !chosenReason.value;
    };
    exportMarks.onclick = async () => {
      if (!fresh() || !stagedMarks.length || !chosenReason.value) return;
      const serial = ++markTurn,
        reason = chosenReason.value;
      const live = () => fresh() && markTurn === serial && chosenReason.value === reason;
      const proofs = [
        ...new Map(stagedMarks.map(({ version, index, line }) => [version, { version, index, line }])).values(),
      ];
      const valid = () => {
        const excluded = limitations();
        return proofs.every(
          (p) => !excluded.has(p.index) && entries.some((e) => e.i === p.index && rules[e.n].raw === p.line)
        );
      };
      if (!valid()) return marksMessage('关联或限制已变化。移除失效的检查点后再试。');
      exportMarks.disabled = true;
      marksMessage('正在逐张复核原片和配方…');
      try {
        const data = await api('productMarks', { proofs, itemOrder: job.itemOrder });
        if (!live()) return;
        if (!valid() || !proofs.every((p) => data.versions.includes(p.version)))
          throw Error('照片发生变化，请重新核对。');
        download(
          {
            schema: 'pixcull.inspection.v1',
            reason,
            revision: job.revision,
            coordinates: 'pixel centers, 0-based [x,y,width,height], EXIF-oriented',
            points: stagedMarks.map(({ index, version, fields, edited, source }) => ({
              index,
              version,
              fields,
              edited,
              source,
            })),
          },
          'PixCull-Inspection'
        );
        marksMessage('已复核 ' + data.verified + ' 张原片，清单包含 ' + stagedMarks.length + ' 处检查点。');
      } catch (e) {
        if (live()) marksMessage(e.message + '。没有生成清单。');
      } finally {
        if (live()) exportMarks.disabled = false;
      }
    };
    batch.ontoggle = () => {
      if (!batch.open) {
        ++markTurn;
        exportMarks.disabled = !chosenReason.value;
        marksMessage('');
      }
    };
    const annotations = new Map();
    let details = null;
    function resetDetails() {
      details = null;
      patches.replaceChildren();
      $('skuAnnotations').replaceChildren();
      detailTools.hidden = $('skuMarkTools').hidden = true;
    }
    function listNotes() {
      const notes = $('skuAnnotations');
      notes.replaceChildren();
      const records = [];
      if (!result) return records;
      for (const photo of result.rows) {
        const rows = annotations.get(photo.version) || [];
        for (const [index, entry] of rows.entries()) {
          const li = node('li');
          const title = '第 '+(photo.index+1)+' 帧 · '+entry.reason+
            ' · 原片坐标 (' + entry.source.slice(0,2).join(', ') + ')';
          const erase = button('移除', () => {
            rows.splice(index,1);
            listNotes();
            editFraming();
          });
          erase.setAttribute('aria-label','移除 '+title);
          li.append(node('span',title),erase);
          notes.append(li);
          records.push({index:photo.index, version:photo.version, ...entry});
        }
      }
      return records;
    }
    function pixelPosition(item) {
      const [x, y] = item.cursor || item.mark;
      const [base, dx, dy] = item.axes;
      const source = base.map((p, k) => Number((p + dx[k] * x + dy[k] * y).toFixed(3)));
      const edited = [x, y].map((v, k) => item.edited[k] - item.mark[k] + v);
      return { edited: [...edited, ...item.edited.slice(2)], source: [...source, ...item.source.slice(2)] };
    }
    function showDetails() {
      if (!details || !result) return;
      const zoom = +$('skuScale').value;
      patches.replaceChildren();
      for (const [k, item] of details.entries()) {
        const frame = node('figure'),
          scroll = node('div', null, 'skuZoom');
        const wrap = node('div'),
          image = node('img'),
          marker = node('i'),
          coordinates = node('output');
        const [w, h] = item.size;
        const title = (k ? '对照' : '参考') + ' · 第 ' + (result.rows[k].index + 1) + ' 帧';
        image.alt = title + '的原尺寸细节';
        image.draggable = false;
        image.src = 'data:image/png;base64,' + item.image;
        wrap.style.width = w * zoom + 'px';
        wrap.style.height = h * zoom + 'px';
        scroll.tabIndex = 0;
        scroll.setAttribute('aria-label', title + '，方向键平移细节');
        scroll.setAttribute('aria-describedby', 'skuPatchHelp');
        wrap.append(image, marker);
        scroll.append(wrap);
        frame.append(node('figcaption', title + ' · ' + zoom * 100 + '%'), scroll, coordinates);
        patches.append(frame);
        function place(x, y, center = false) {
          x = Math.min(w - 1, Math.max(0, x));
          y = Math.min(h - 1, Math.max(0, y));
          item.cursor = [x, y];
          const u = (x + 0.5) * zoom,
            v = (y + 0.5) * zoom;
          marker.style.left = u + 'px';
          marker.style.top = v + 'px';
          const { source, edited } = pixelPosition(item);
          coordinates.textContent =
            '检查点 ' + edited.slice(0, 2).join(', ') + ' · 原片 ' + source.slice(0, 2).join(', ');
          if (center || u < scroll.scrollLeft + 14 || u > scroll.scrollLeft + scroll.clientWidth - 14)
            scroll.scrollLeft = u - scroll.clientWidth / 2;
          if (center || v < scroll.scrollTop + 14 || v > scroll.scrollTop + scroll.clientHeight - 14)
            scroll.scrollTop = v - scroll.clientHeight / 2;
          if (!center && $('skuWhich').value !== 'both') $('skuWhich').value = String(k);
        }
        image.onclick = (e) => {
          const box = image.getBoundingClientRect();
          if (!box.width || !box.height) return;
          // Browser click coordinates in the viewport are integer-rounded even
          // when the patch starts on a fractional CSS pixel. Use local offsets.
          place(Math.floor((e.offsetX * w) / box.width), Math.floor((e.offsetY * h) / box.height));
          scroll.focus({ preventScroll: true });
        };
        scroll.onkeydown = (e) => {
          if (e.metaKey || e.altKey || e.ctrlKey) return;
          if (e.key === 'Home') {
            e.preventDefault();
            place(...item.mark);
            return;
          }
          const delta = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] }[e.key];
          if (!e.shiftKey || !delta) return;
          e.preventDefault();
          place(item.cursor[0] + delta[0], item.cursor[1] + delta[1]);
        };
        place(...(item.cursor || item.mark), true);
      }
      $('skuMarkTools').hidden = false;
    }
    $('skuScale').onchange = showDetails;
    $('skuDetail').onclick = () => compare(false,-1,true);
    $('skuMark').onclick = () => {
      if (!result || !details || !fresh()) return clearResult('项目已变更，请重新对照。');
      const scope = $('skuWhich').value;
      const reason = $('skuReason').value;
      let changed = 0;
      for (const [k,item] of details.entries()) {
        if (scope !== 'both' && String(k)!==scope) continue;
        const key = result.rows[k].version;
        const rows = annotations.get(key) || [];
        const {edited,source}=pixelPosition(item);
        if (rows.some(entry => entry.reason === reason &&
          entry.edited[0] === edited[0] && entry.edited[1] === edited[1])) continue;
        rows.push({edited,source,reason});
        annotations.set(key,rows);
        changed++;
      }
      if (changed) editFraming();
      listNotes();
      note(changed ? '已新增 '+changed+' 处标记，请复核目测结论。' : '相同位置的同类意见已记录。');
    };
    function controls(busy = false) {
      busy=busy || switching;
      display.disabled=busy || !result;
      detailTools.inert = busy;
      const limitsValid = validateFraming();
      framing.inert = busy;
      for (const tool of views.querySelectorAll('.skuGuide')) tool.inert = busy || !result;
      for (const control of [ref, light, material, target, radius]) control.disabled = !!reference;
      pin.disabled = busy || (!reference && !result);
      cardChoose.disabled = busy || !!reference || !chosen(frame);
      cardSave.disabled = busy || !reference || !result?.restoreKey;
      cardApply.disabled = busy || !!reference || !chosen(frame);
      press(pin, reference);
      pin.textContent = reference ? '解除固定' : '固定参考';
      verdict.disabled = busy || !result;
      save.disabled = busy || !limitsValid || !result || !reference || !verdict.value;
      run.disabled = busy || !chosen(frame);
    }
    function clearResult(message, keepViews = false) {
      resetLimits();
      resetDisplay();
      clearCard();
      clearTimeout(timer);
      ++turn;
      result = null;
      verdict.value = '';
      if (!keepViews) views.replaceChildren();
      framing.hidden = true;
      $('skuThresholds').replaceChildren();
      for (const tool of views.querySelectorAll('.skuGuide,.skuLevel')) tool.hidden = true;
      geometry = [];
      resetDetails();
      measure.replaceChildren();
      controls();
      note(message);
    }
    function selectFrame() {
      const a = chosen(ref);
      const options = entries.flatMap((e, i) => a && e.group === a.group &&
        e.i !== a.i && e.angle !== a.angle ? [new Option(e.label, String(i))] : []);
      frame.replaceChildren(...options);
      points = [center(), center()];
      clearResult(options.length ? '选择相同的光源和材质后开始对照。' : '还需关联同款另一角度的独立照片。');
    }
    function rebuild() {
      const next = [];
      const blocked = rules.some(isShot) ? limitations() : new Map();
      rules.forEach((r, n) => {
        if (r.forbidden) for (const i of links[n]) blocked.set(i, '禁发');
      });
      rules.forEach((r, n) => {
        if (!isShot(r)) return;
        for (const i of links[n]) if (!blocked.has(i)) next.push({
          i, n, group: JSON.stringify(r.fields.slice(0, 3)), angle: r.fields[3],
          label: r.fields.slice(0, 4).join(' · ') + ' / 第 ' + (i + 1) + ' 帧',
        });
      });
      if (next.length && JSON.stringify(entries) === JSON.stringify(next)) return;
      entries = next;
      if(!next.length || !rules.some(isShot))stagedMarks=[];
      stageList();
      reference = null;
      ref.replaceChildren(...entries.map((e, i) => new Option(e.label, String(i))));
      if (!rules.some(isShot)) {
        $('productCompare').open = framing.open = $('skuCard').open = false;
        specs.clear();
        guidesByPhoto.clear();
        annotations.clear();
        $('skuWhich').selectedIndex = $('skuReason').selectedIndex = $('skuScale').selectedIndex = 0;
        light.selectedIndex = material.selectedIndex = target.selectedIndex = 0;
        radius.value = '0.08';
      }
      selectFrame();
    }
    function rectangle(el, rect) {
      const [x, y, u, v] = rect;
      Object.assign(el.style, {left:x*100+'%', top:y*100+'%', width:(u-x)*100+'%', height:(v-y)*100+'%'});
    }
    function view(row, k) {
      const box = node('figure'), area = node('button', null, 'skuImage'), photo = node('img');
      const name = (k ? '对照' : '参考') + ' · ' + row.angle + ' · 第 ' + (row.index + 1) + ' 帧';
      const patch = node('i'), {edge, sample} = row;
      area.type = 'button';
      area.setAttribute('aria-label', name + '，使用方向键移动取样框');
      area.disabled = !k && !!reference;
      photo.alt = '';
      photo.draggable = false;
      photo.src = 'data:image/png;base64,' + row.image;
      area.append(photo, patch);
      rectangle(patch, sample.rect);
      if (edge.box) {
        const outline = node('i', null, 'skuBoundary');
        rectangle(outline, edge.box);
        area.append(outline);
      }
      const clamp = x => Math.max(0, Math.min(x, 1));
      function move(x, y) {
        if (!k && reference) return;
        points[k] = [clamp(x), clamp(y)];
        const b = area.getBoundingClientRect(), r = +radius.value * Math.min(b.width, b.height);
        rectangle(patch, [clamp(x-r/b.width), clamp(y-r/b.height), clamp(x+r/b.width), clamp(y+r/b.height)]);
        for (const c of views.querySelectorAll('figcaption')) c.hidden = true;
        clearResult('正在更新取样…', true);
        timer = setTimeout(() => compare(false, area === document.activeElement ? k : -1), 170);
      }
      area.onclick = e => {
        if (!e.detail) return;
        const b = area.getBoundingClientRect();
        move((e.clientX - b.left)/b.width, (e.clientY - b.top)/b.height);
      };
      area.onkeydown = e => {
        const step = e.shiftKey ? 0.05 : 0.01;
        const delta = {ArrowLeft:[-step,0], ArrowRight:[step,0], ArrowDown:[0,step], ArrowUp:[0,-step]}[e.key];
        if (!delta) return;
        e.preventDefault();
        move(points[k][0]+delta[0], points[k][1]+delta[1]);
      };
      const caption = node('figcaption');
      caption.append(node('div', row.profile + ' · RGB ' + sample.rgb.join(' / ')),
        node('div', edge.box ? '估计占比 ' + edge.area + '%' + (edge.touches ? ' · 可能切边' : ' · 未触边') :
          edge.reason || '未找到清晰白底边界，请目测'));
      if (edge.corners) caption.append(node('div', '四角亮度 ' + edge.corners.join(' / ')));
      if (sample.flags.length) caption.append(node('strong', sample.flags.join(' · ')));
      const level = node('b', null, 'skuLevel');
      level.hidden = true;
      area.append(level);
      box.append(node('strong', name), area, caption, guides(row));
      return box;
    }
    function render(data, focusAt) {
      resetLimits();
      resetDisplay();
      views.replaceChildren(...data.rows.map(view));
      displayBar.hidden=false;
      displayNote('取样与测量基于 sRGB 预览。');
      buildFraming(data);
      resetDetails();
      detailTools.hidden = false;
      listNotes();
      if (focusAt >= 0) views.querySelectorAll('button')[focusAt].focus({preventScroll:true});
      const diff = data.difference;
      measure.replaceChildren();
      if (diff) {
        const grid = node('div', null, 'skuHeat');
        for (const value of diff.cells.flat()) {
          const cell = node('span', value.toFixed(1));
          cell.style.setProperty('--intensity', Math.min(38, value * 3)+'%');
          grid.append(cell);
        }
        measure.append(grid, node('div', '取样均值 ΔE76 ' + diff.mean.toFixed(1) +
          ' · 对照框分成 4 × 4 格，各格与参考均值比较。数字越大，偏差越大。仅供预览。'));
      } else measure.append(node('div', light.value === 'mixed' ?
        '光源不一致或未知，仅供目测。' : '取样条件不足，仅供目测。'));
    }
    async function compare(saving, focusAt = -1, inspecting = false, restore = null, savingCard = false) {
      clearTimeout(timer);
      if (!fresh()) return clearResult('项目已变更，请重新打开清单。');
      const a = chosen(ref),
        b = chosen(frame);
      if (
        !a ||
        !b ||
        (inspecting && !result) ||
        (savingCard && (!result || !reference)) ||
        (saving && (!result || !reference || !verdict.value || !validateFraming()))
      )
        return;
      clearCard();
      const t = ++turn,
        cardRequest = cardTurn;
      const stale = () => t !== turn || ((restore || savingCard) && cardTurn !== cardRequest);
      const settings = restore
        ? {
            light: restore.light,
            material: restore.material,
            target: restore.target,
            radius: Number(restore.radius),
            points: [restore.point, [...points[1]]],
          }
        : {
            light: light.value,
            material: material.value,
            target: target.value,
            radius: +radius.value,
            points: points.map((p) => [...p]),
          };
      controls(true);
      note(inspecting ? '正在读取原尺寸细节…' : saving ? '正在复核原片与参考…' : '正在读取已保存的画面…');
      try {
        // One decode at a time. All but the latest queued pointer/keyboard edit expire.
        if (activeProof) {
          note('正在等待上一轮显影，只会读取最后选定的位置。');
          await activeProof.catch(() => {});
          if (stale()) return;
          if (!fresh()) return clearResult('项目已变更，请重新打开清单。');
        }
        const task = (activeProof = api('productProof', {
          ...settings,
          indices: [a.i, b.i],
          itemOrder: job.itemOrder,
          lines: [rules[a.n].raw, rules[b.n].raw],
          ...(reference ? { reference } : {}),
          ...(restore ? { restoreKey: restore.key } : {}),
          ...(saving || inspecting || savingCard ? { stamp: result.stamp } : {}),
          ...(inspecting ? { detail: true } : {}),
        }));
        const data = await task.finally(() => {
          if (activeProof === task) activeProof = null;
        });
        if (stale()) return;
        if (!fresh()) return clearResult('项目已变更，请重新打开清单。');
        if (savingCard) {
          download(
            {
              schema: 'pixcull.reference.v1',
              key: data.restoreKey,
              fields: fieldsFor(a),
              light: settings.light,
              material: settings.material,
              target: settings.target,
              radius: String(settings.radius),
              point: settings.points[0],
            },
            'PixCull-Reference'
          );
          cardNote('已重新核对并保存本地参考卡。');
        } else if (restore) {
          if (data.restoreKey !== restore.key) throw Error('参考卡已失效，未固定。');
          light.value = settings.light;
          material.value = settings.material;
          target.value = settings.target;
          radius.value = String(settings.radius);
          points = settings.points;
          reference = data.reference;
          result = data;
          verdict.value = '';
          render(data, -1);
          cardNote('已重新核对原片与取样条件。参考已固定，请重新目测。');
          note(data.difference ? '已按当前两张照片重新计算色差。' : '本组条件仅供目测。');
        } else if (inspecting) {
          details = data.details;
          showDetails();
          note('已读取原尺寸细节。放大不会改变标记位置。');
        } else if (saving) {
          download(
            {
              schema: 'pixcull.product-proof.v1',
              product: JSON.parse(a.group),
              settings,
              reference: data.reference,
              stamp: data.stamp,
              revision: job.revision,
              space: 'sRGB preview',
              display: {
                space: display.value,
                source: 'srgb',
                screenReportsP3: matchMedia('(color-gamut: p3)').matches,
              },
              views: data.rows.map(({ image, ...row }) => row),
              deltaE76: data.difference,
              composition: geometry,
              annotations: listNotes(),
              coordinates: 'pixel centers, 0-based [x,y,width,height], EXIF-oriented',
              visual: verdict.value,
            },
            'pixcull-product-proof'
          );
          note('核查记录已生成，不含图片、文件名或路径。');
        } else {
          result = data;
          verdict.value = '';
          render(data, focusAt);
          note(reference ? '参考已固定，切换对照角度可继续核查。' : '点按取样。核实参考角度后可固定。');
        }
      } catch (error) {
        if (!stale()) {
          clearResult(error.message);
          if (restore || savingCard) cardNote(error.message);
        }
      } finally {
        if (t === turn) controls();
      }
    }
    ref.onchange = selectFrame;
    frame.onchange = () => { points[1] = center(); clearResult('请重新对照。'); };
    for (const el of [light, material, target, radius]) el.onchange = () => clearResult('条件已变更，请重新对照。');
    run.onclick = () => compare(false);
    pin.onclick = () => {
      clearCard();
      reference = reference ? null : result.reference;
      controls();
      const left = views.querySelector('button');
      if (left) left.disabled = !!reference;
      note(reference ? '已固定当前参考与取样条件。' : '参考已解除固定。');
    };
    $('skuReset').onclick = () => {
      if (!reference) points[0] = center();
      points[1] = center();
      if (chosen(frame)) {
        clearResult('取样已回中。');
        compare(false);
      }
    };
    verdict.onchange = () => controls();
    save.onclick = () => compare(true);
    return rebuild;
  })();
  const seriesPanel = $('seriesPanel'), seriesPick = $('seriesPick'), seriesType = $('seriesType');
  const seriesLabels = {
    brightLeft:'左侧亮边', brightRight:'右侧亮边', darkLeft:'左侧暗边', darkRight:'右侧暗边',
    base:'摆盘前', garnish:'装饰完成', served:'上桌成品', cut:'切开或试吃',
  };
  const seriesNote = value => text('seriesStatus', value);
  const seriesByRule = new WeakMap();
  let seriesEpoch = 0, seriesData, seriesProof;
  function seriesRoles() {
    const food = seriesType.value === 'food';
    $('seriesFood').hidden = !food;
    const roles = food ? ['base','garnish','served','cut'] :
      ['brightLeft','brightRight','darkLeft','darkRight'];
    $('seriesRole').replaceChildren(...roles.map(role => new Option(seriesLabels[role],role)));
  }
  const menuByRule = new WeakMap();
  const menuFile = $('menuFile'), version = $('menuVersion'), table = $('menuMatches');
  const menuStatus = message => text('menuStatus',message);
  let menuTurn=0, sourceHistory, proposal, undoMenu;
  function resetMenu(message='', wipe=false) {
    ++menuTurn;
    proposal=null;
    table.replaceChildren();
    $('menuApply').disabled=true;
    text('menuApply','确认接续');
    table.removeAttribute('tabindex');
    if (wipe) {
      sourceHistory=undoMenu=null;
      menuFile.value='';
      version.replaceChildren();
    }
    version.disabled=$('menuPreview').disabled=!sourceHistory;
    $('menuUndo').disabled=!undoMenu;
    const count=menuByRule.get(rules[current])?.versions.length || 0;
    $('menuForget').disabled=!count;
    menuStatus(message || (count?'本行已关联 '+count+' 次记录。':'先选文件，再选择要比对的记录。'));
  }
  function menuIndices() {
    const blocked=limitations();
    return [...links[current]].filter(i=>!blocked.has(i));
  }
  const menuActive=turn=>turn===menuTurn && fresh() && seriesData && !seriesPanel.hidden;
  $('menuChoose').onclick=()=>menuFile.click();
  menuFile.onchange=async()=>{
    const file=menuFile.files[0];
    if (!file || !fresh() || !seriesData) return;
    resetMenu('正在读取记录…',true);
    const turn=menuTurn;
    try {
      if (!file.size || file.size>1024*1024) throw Error('请选择不超过 1 MB 的非空 JSON 文件。');
      const raw=await file.arrayBuffer();
      if (!menuActive(turn)) return;
      const data=JSON.parse(new TextDecoder('utf-8',{fatal:true}).decode(raw));
      const history=data?.schema==='pixcull.menu-history.v1' ? data : data?.menuHistory;
      if (!history && data?.schema==='pixcull.product-series.v1')
        throw Error('旧记录没有原片摘要，不能按帧号接续。请在原项目中重新下载。');
      if (history?.schema!=='pixcull.menu-history.v1' || !Array.isArray(history.versions)
          || !history.versions.length || history.versions.length>48)
        throw Error('找不到可用的菜单历史，请选择下载的序列文件。');
      for (const [i,v] of history.versions.entries()) {
        const row=v?.rows?.[0];
        if (typeof row?.menu!=='string' || !Array.isArray(v.rows))
          throw Error('记录缺少菜单版本。');
        version.add(new Option('第 '+(i+1)+' 次 · '+row.menu.slice(0,64)+' · '+v.rows.length+' 帧',i));
      }
      version.selectedIndex=version.length-1;
      sourceHistory=history;
      resetMenu('已读取 '+version.length+' 次记录。比对只读，确认后才会接续。');
    } catch (err) {
      if (menuActive(turn)) resetMenu(err instanceof SyntaxError || err instanceof TypeError ?
        '无法读取文件，请选择 UTF-8 编码的 JSON。':err.message,true);
    }
  };
  version.onchange=()=>resetMenu('已切换记录，请重新比对。');
  const menuStates={available:'可接续',occupied:'已有其他标记',same:'标记相同',ambiguous:'多份相同原片',missing:'未找到原片'};
  async function compareMenu(apply=false) {
    if (!fresh() || !seriesData || !sourceHistory || (apply && !proposal)) return;
    const prior=proposal, history=sourceHistory, pick=version.selectedIndex;
    const indices=menuIndices(), assignments=[...seriesData.values()];
    clearSeries();
    resetMenu(apply?'正在复查原片…':'正在按文件内容逐张比对…');
    if (!indices.length || indices.length>24) return menuStatus('请保留 1 至 24 张可用候选再比对。');
    const turn=menuTurn;
    $('menuPreview').disabled=true;
    try {
      const result=await api('menuReconcile',{history,version:pick,indices,assignments,
        itemOrder:job.itemOrder,...(apply?{stamp:prior.stamp}:{})});
      if (!menuActive(turn)) return;
      if (pick!==version.selectedIndex || history!==sourceHistory ||
          JSON.stringify(indices)!==JSON.stringify(menuIndices()) ||
          (apply && JSON.stringify(prior)!==JSON.stringify(result)))
        return resetMenu('本行或原片已变化，请重新比对。');
      const ready=result.matches.filter(m=>m.status==='available');
      if (!apply) {
        for (const {entry,status,frame} of result.matches) {
          const line=node('div');
          if (frame!=null) line.append(img(frame));
          line.append(node('span',entry.dish+' · '+entry.menu+' · '+seriesLabels[entry.role]),
            node('strong',(frame!=null?'帧 '+(frame+1)+' · ':'')+menuStates[status]));
          table.append(line);
        }
        if (table.scrollHeight>table.clientHeight) table.tabIndex=0;
        proposal=result;
        $('menuApply').disabled=false;
        text('menuApply',ready.length?'接续 '+ready.length+' 帧':'仅接续历史');
        menuStatus('第 '+(pick+1)+' 次 · 可接续 '+ready.length+' 帧。其余保留原状。确认后将'+
          (menuByRule.has(rules[current])?'替换本行历史，':'')+'保留文件内全部 '+history.versions.length+' 次记录。');
        return;
      }
      undoMenu={rows:new Map(seriesData),previous:menuByRule.get(rules[current]),pick:seriesPick.value,
        type:seriesType.value,role:$('seriesRole').value,dish:$('seriesDish').value,menu:$('seriesMenu').value};
      menuByRule.set(rules[current],history);
      for (const {frame,entry} of ready)
        seriesData.set(frame,{frame,role:entry.role,dish:entry.dish,menu:entry.menu});
      if (ready.length) seriesPick.value=String(ready[0].frame);
      resetMenu('已关联 '+history.versions.length+' 次记录，新增 '+ready.length+' 帧。下载本行序列可保存变更。');
      refreshSeries();
    } catch(err) {
      if (menuActive(turn)) resetMenu(err.message || '未能比对，请稍后重试。');
    } finally {
      if (menuActive(turn)) $('menuPreview').disabled=false;
    }
  }
  function refreshSeries() {
    selectSeries();
    $('seriesCheck').disabled=!seriesData.size;
    if (seriesData.size) void checkSeries();
    else seriesNote('尚未标记位置。');
  }
  $('menuPreview').onclick=()=>compareMenu();
  $('menuApply').onclick=()=>compareMenu(true);
  $('menuUndo').onclick=()=>{
    if (!fresh() || !undoMenu || !seriesData) return;
    seriesData.clear();
    for (const [i,row] of undoMenu.rows) seriesData.set(i,row);
    seriesPick.value=undoMenu.pick;
    seriesType.value=undoMenu.type;
    seriesRoles();
    $('seriesRole').value=undoMenu.role;
    $('seriesDish').value=undoMenu.dish;
    $('seriesMenu').value=undoMenu.menu;
    if (undoMenu.previous) menuByRule.set(rules[current],undoMenu.previous);
    else menuByRule.delete(rules[current]);
    clearSeries();
    resetMenu('已撤销接续，恢复原来的标记与历史。',true);
    refreshSeries();
  };
  $('menuForget').onclick=()=>{
    if (!fresh() || !menuByRule.has(rules[current])) return;
    menuByRule.delete(rules[current]);
    clearSeries();
    resetMenu('已解除历史关联。本行标记和下载的文件不变。',true);
    refreshSeries();
  };
  sheet.addEventListener('close',()=>{ clearSeries(); resetMenu('',true); });
  function clearSeries() {
    ++seriesEpoch;
    seriesProof = null;
    $('seriesSave').disabled = true;
    $('seriesProof').replaceChildren();
  }
  function selectSeries() {
    const row = seriesData?.get(Number(seriesPick.value));
    $('seriesRemove').disabled = !row || !seriesPick.value;
    if (row) {
      seriesType.value = row.dish ? 'food' : 'light';
      $('seriesDish').value = row.dish || '';
      $('seriesMenu').value = row.menu || '';
      seriesRoles();
      $('seriesRole').value = row.role;
    }
  }
  function rebuildSeries(enabled) {
    clearSeries();
    resetMenu('',true);
    seriesPanel.hidden = !enabled;
    seriesPick.replaceChildren();
    seriesData = null;
    $('seriesDish').value = $('seriesMenu').value = '';
    seriesType.value = 'light';
    seriesRoles();
    if (!enabled) return;
    const row = rules[current];
    if (!seriesByRule.has(row)) seriesByRule.set(row,new Map());
    seriesData = seriesByRule.get(row);
    const blocked = limitations(), allowed = [...links[current]].filter(i => !blocked.has(i));
    for (const i of seriesData.keys()) if (!allowed.includes(i)) seriesData.delete(i);
    for (const i of allowed) seriesPick.add(new Option('帧 '+(i+1),i));
    $('seriesAssign').disabled = seriesPick.disabled = !allowed.length;
    $('seriesCheck').disabled = !seriesData.size;
    selectSeries();
    seriesNote(!allowed.length ? '请先加入可用的候选帧。' :
      seriesData.size ? '已保留本行标记，复查后可下载。' : '选择帧号和拍摄位置。');
  }
  function drawSeries(groups) {
    const lines = [];
    $('seriesProof').replaceChildren(...groups.map(group => {
      const card = node('div');
      const title = group.kind==='light' ? '边缘布光' : group.dish+' · '+group.menu;
      const gaps = group.missing.map(k => seriesLabels[k]);
      const message = gaps.length ? (group.kind==='light' ? '补拍 ' : '未记录 ')+gaps.join('、') :
        '位置已齐，待人工核对';
      lines.push(title+' · '+message);
      card.append(node('strong', title));
      for (const slot of group.slots) {
        const ids = [slot.first,...slot.alternates].filter(i=>i!=null);
        const line = node('div');
        line.append(node('span',seriesLabels[slot.role]));
        for (const [n,id] of ids.entries()) {
          const pick = button('',() => {
            seriesPick.value = id; selectSeries(); seriesPick.focus();
          });
          const thumb = img(id);
          thumb.alt = '';
          pick.append(thumb, node('span',(n ? '替代 ' : '帧 ')+(id+1)));
          line.append(pick);
        }
        if (!ids.length) line.append(node('small',group.kind==='light'?'待补拍':'未记录'));
        card.append(line);
      }
      return card;
    }));
    seriesNote(lines.join('。'));
  }
  async function checkSeries(save=false) {
    if (!fresh() || !seriesData?.size || (save && !seriesProof)) return;
    const list = [...seriesData.values()], indices = list.map(a => a.frame);
    const prior = seriesProof;
    if (save || !undoMenu) resetMenu('',save);
    else if (proposal) resetMenu();
    clearSeries();
    const ticket = seriesEpoch;
    const valid = () => fresh() && ticket===seriesEpoch && !seriesPanel.hidden;
    const allowed = () => {
      const blocked = limitations();
      return indices.every(i => links[current].has(i) && !blocked.has(i));
    };
    if (!allowed()) return seriesNote('候选有变更或限制，请重新核对。');
    seriesNote('正在核对选区与原片…');
    try {
      const menu=save && list.some(a=>a.dish) ? {
        includeMenu:true,itemOrder:job.itemOrder,history:menuByRule.get(rules[current])??null
      } : {};
      const data = await api('productSeries',{indices,assignments:list,...menu,...(save?{stamp:prior.stamp}:{})});
      if (!valid()) return;
      if (!allowed() || (save && prior.stamp!==data.stamp))
        return seriesNote('原片或限制已变化，已停止下载。');
      if (data.menuHistory) {
        menuByRule.set(rules[current],data.menuHistory);
        resetMenu('本次下载含 '+data.menuHistory.versions.length+' 次菜单记录。',true);
      }
      seriesProof = data;
      drawSeries(data.series);
      $('seriesSave').disabled = false;
      if (save) download({schema:'pixcull.product-series.v1', fields:rules[current].fields,
        row:current+1, frameNumberBase:1, ...data, series:data.series.map(g=>({...g,
          slots:g.slots.map(s=>({...s,first:s.first==null ? null : s.first+1,
            alternates:s.alternates.map(i=>i+1)}))}))},'PixCull-Product-Series');
    } catch (error) {
      if (valid()) seriesNote(error.message || '未能核对原片，请重试。');
    }
  }
  seriesType.onchange = seriesRoles;
  seriesPick.onchange = selectSeries;
  $('seriesAssign').onclick = () => {
    if (!fresh() || !seriesData || !seriesPick.value) return;
    const frame = Number(seriesPick.value), record = {frame, role:$('seriesRole').value};
    if (seriesType.value==='food') {
      record.dish = $('seriesDish').value.trim();
      record.menu = $('seriesMenu').value.trim();
      if (!record.dish || !record.menu) return seriesNote('请填写菜名和菜单版本。');
    }
    if (seriesData.has(frame) && JSON.stringify(seriesData.get(frame))!==JSON.stringify(record)
        && !confirm('将这张照片移到新位置？旧位置将重新核对。')) return;
    if (!seriesData.has(frame) && seriesData.size>=24) return seriesNote('每行最多 24 张序列候选。');
    undoMenu=null;
    seriesData.set(frame,record);
    $('seriesCheck').disabled = $('seriesRemove').disabled = false;
    void checkSeries();
  };
  $('seriesRemove').onclick = () => {
    if (!seriesData || !seriesPick.value) return;
    undoMenu=null;
    resetMenu();
    seriesData.delete(Number(seriesPick.value));
    clearSeries();
    $('seriesRemove').disabled = true;
    $('seriesCheck').disabled = !seriesData.size;
    if (seriesData.size) void checkSeries();
    else seriesNote('已移除本帧，候选关联不变。');
  };
  $('seriesCheck').onclick = () => checkSeries();
  $('seriesSave').onclick = () => checkSeries(true);
  const transfer = $('productTransfer'),
    fromFrame = $('transferFrame'),
    destination = $('transferTarget');
  const method = $('transferMethod'),
    approval = $('transferConsent'),
    acceptMove = $('transferApply');
  const transferNote = (s) => text('transferStatus', s);
  let transferRequest = null;
  function resetTransfer() {
    transferRequest = null;
    approval.checked = false;
    approval.disabled = acceptMove.disabled = true;
    $('transferViews').replaceChildren();
    $('transferResult').hidden = true;
    wall.querySelector('.transferTarget')?.classList.remove('transferTarget');
    transferNote('');
  }
  const identicalProduct = (a, b) =>
    a !== b &&
    isShot(rules[a]) &&
    isShot(rules[b]) &&
    rules[a].fields.slice(0, 3).every((v, k) => v !== '—' && rules[b].fields[k] === v);
  function transferChoices(enabled) {
    resetTransfer();
    const prior = destination.value,
      selected = fromFrame.value;
    destination.replaceChildren();
    fromFrame.replaceChildren();
    if (enabled) {
      for (const i of links[current])
        fromFrame.add(new Option('#' + (i + 1) + (pins[current].has(i) ? ' · 已指定' : ''), i));
      for (let n = 0; n < rules.length; n++) {
        if (identicalProduct(current, n)) {
          const deficit = Math.max(0, rules[n].minimum - links[n].size);
          destination.add(
            new Option(
              '行 ' +
                (n + 1) +
                ' · ' +
                rules[n].fields.slice(3).join(' · ') +
                (deficit ? ' · 缺 ' + deficit : ' · 已齐'),
              n
            )
          );
        }
      }
      for (const [control, old] of [
        [destination, prior],
        [fromFrame, selected],
      ]) {
        if ([...control.options].some((o) => o.value === old)) control.value = old;
      }
    }
    const reason = !enabled
      ? '请先选中可见的必拍商品行。'
      : !fromFrame.value
        ? '先给当前行加入候选。'
        : !destination.value
          ? '没有其他同货号、同色号、同规格的必拍行。'
          : '';
    $('transferPreview').disabled = method.disabled = destination.disabled = fromFrame.disabled = !!reason;
    transferNote(reason);
  }
  function inspectMove() {
    if (!fresh() || !fromFrame.value || !destination.value || $('transferPreview').disabled) return null;
    const i = Number(fromFrame.value),
      to = Number(destination.value),
      move = method.value === 'move';
    if (!identicalProduct(current, to) || !links[current].has(i)) return null;
    if (limitations().has(i)) return '此帧已受限或不可用。请重新核对清单。';
    if (links[to].has(i)) return '目标已关联该帧，无需重复加入。';
    if (move && pins[current].has(i)) return '这是客户指定帧，请先核对并解除指定。';
    return { from: current, i, to, move };
  }
  function showTransfer() {
    resetTransfer();
    const request = inspectMove();
    if (!request || typeof request === 'string') return transferNote(request || '请重新选择原行和目标。');
    const { from, i, to, move } = request;
    const images = [];
    transferRequest = request;
    const views = $('transferViews');
    for (const k of [from, to]) {
      const section = node('section'),
        target = k === to;
      const after = links[k].size + (target ? 1 : move ? -1 : 0);
      const shortage = Math.max(0, rules[k].minimum - after);
      section.append(
        node('strong', (target ? '目标' : '原行') + ' · ' + rules[k].fields.join(' · ')),
        node(
          'small',
          links[k].size + ' → ' + after + ' 张 · ' + (shortage ? '仍缺 ' + shortage + ' 张' : '候选已齐')
        )
      );
      const existing = [...links[k]].filter((v) => v !== i);
      const displayed = existing.slice(0, 6);
      const sequence = [i, ...displayed];
      for (const id of sequence) {
        const thumb = img(id);
        thumb.alt = '#' + (id + 1) + (id === i ? ' 本次核对' : ' 已有');
        thumb.classList.toggle('incoming', id === i);
        images.push(thumb);
        section.append(thumb);
      }
      section.append(
        node(
          'small',
          '#' +
            (i + 1) +
            (target ? ' 将加入' : move ? ' 将移出' : ' 将保留') +
            (existing.length
              ? ' · 其他候选 #' +
                displayed.map((v) => v + 1).join('、') +
                (existing.length > displayed.length ? ' 等 ' + existing.length + ' 张' : '')
              : ' · 没有其他候选')
        )
      );
      views.append(section);
    }
    wall.querySelector('[data-target="' + to + '"]')?.classList.add('transferTarget');
    $('transferResult').hidden = false;
    text('transferApply', move ? '确认移动' : '批准两行复用');
    transferNote('正在读取原行和目标预览…');
    Promise.all(images.map((image) => image.decode()))
      .then(() => {
        if (transferRequest !== request || !fresh()) return;
        approval.disabled = false;
        transferNote(
          move ? '选中边框标记的照片将换行。其他候选不变。' : '同一张照片只计一份交付。请分别核对两个角度。'
        );
      })
      .catch(() => {
        if (transferRequest !== request || !fresh()) return;
        resetTransfer();
        transferNote('预览无法读取，候选保持原状。');
      });
  }
  $('transferPreview').onclick = showTransfer;
  for (const input of [method, fromFrame, destination]) input.onchange = resetTransfer;
  $('transferReset').onclick = () => {
    resetTransfer();
    fromFrame.focus();
  };
  transfer.ontoggle = () => {
    if (!transfer.open) resetTransfer();
  };
  approval.onchange = () => {
    acceptMove.disabled = !transferRequest || !approval.checked || approval.disabled;
  };
  acceptMove.onclick = () => {
    const request = transferRequest;
    if (!request || approval.disabled || !approval.checked) return;
    const activeRequest = inspectMove();
    if (JSON.stringify(activeRequest) !== JSON.stringify(request)) {
      resetTransfer();
      return transferNote('目标、限制或候选已变化，请重新预览。');
    }
    const { from, to, i, move } = request;
    const extra = [i].filter((id) =>
      rules.some((r, k) => isShot(r) && k !== from && k !== to && links[k].has(id))
    );
    if (extra.length && !allowProductReuse(to, extra)) return;
    rememberChange();
    previousLinks.also = { row: to, links: new Set(links[to]), pins: new Set(pins[to]) };
    if (move) links[from].delete(i);
    links[to].add(i);
    resetSegment();
    drawPhotos();
    refreshRules();
    resetPlan();
    transferNote(
      '#' + (i + 1) + (move ? ' 已移到' : ' 已获准复用于') + '第 ' + (to + 1) + ' 行。可同时撤销两行变化。'
    );
    $('productUndo').focus();
  };
  function productWall() {
    resetProductCompare();
    const targets=rules.map((r,n)=>n).filter(n=>isShot(rules[n]));
    const panel=$('productBoard');
    wall.replaceChildren();
    panel.hidden=!targets.length;
    if (!targets.length) {
      rebuildSeries(false);
      transferChoices(false);
      transfer.open=false;
      method.value='move';
      resetSegment();
      angle.replaceChildren();
      color.replaceChildren();
      code.value='';
      $('productMissing').checked=false;
      panel.open=false;
      return;
    }
    for (const [filter,field] of [[angle,3],[color,1]]) {
      const old=filter.value;
      const values=[...new Set(targets.map(n=>rules[n].fields[field]))];
      filter.replaceChildren(new Option('全部',''), ...values.map(v=>new Option(v,v)));
      if (values.includes(old)) filter.value=old;
    }
    const missing=n=>Math.max(0,rules[n].minimum-links[n].size);
    const visible=targets.filter(n=>(!angle.value || rules[n].fields[3]===angle.value) &&
      (!color.value || rules[n].fields[1]===color.value) && (!$('productMissing').checked || missing(n)));
    const total=targets.reduce((s,n)=>s+missing(n),0);
    text('productCount',targets.length+' 项必拍 · 还缺 '+total+' 张候选 · 当前显示 '+visible.length+' 项');
    const enabled=visible.includes(current);
    transferChoices(enabled);
    rebuildSeries(enabled);
    $('productAdd').disabled=$('productPreview').disabled=!enabled;
    $('productUndo').disabled=!previousLinks || !isShot(rules[current]);
    text('productLabel', enabled ? '当前目标 · '+rules[current].label : '请在上方选择可见的必拍项。');
    for (const n of visible) {
      const r=rules[n], target=button('',()=>selectProduct(n));
      target.dataset.target=String(n);
      press(target,n===current);
      target.append(node('strong',r.fields.slice(0,3).join(' · ')),
        node('span',r.fields.slice(3).join(' · ')),
        node('small',missing(n)?'缺 '+missing(n)+' 张':'候选已齐'));
      for (const i of [...links[n]].slice(0,3)) {
        const thumb=img(i);
        thumb.alt='已有候选 #'+(i+1);
        target.append(thumb);
      }
      target.ondragover=e=>{
        if (dragged==null) return;
        e.preventDefault();
        target.classList.add('dropTarget');
      };
      target.ondragleave=e=>{if(!target.contains(e.relatedTarget))target.classList.remove('dropTarget');};
      target.ondrop=e=>{
        e.preventDefault();
        target.classList.remove('dropTarget');
        if (dragged!==null) joinProduct(n,[dragged]);
        dragged=null;
      };
      wall.append(target);
    }
  }
  for (const filter of [angle,color,$('productMissing')]) filter.onchange=()=>{
    resetSegment();
    productWall();
  };
  $('productAdd').onclick=()=>joinProduct(current,[$('productPhoto').valueAsNumber-1]);
  $('productUndo').onclick=()=>{
    if (!previousLinks) return;
    $('briefLinkUndo').click();
    resetSegment();
    productWall();
    productNote('已撤销上次关联。');
    $('productPhoto').focus();
  };
  for (const ctl of [code,first,last]) ctl.oninput=resetSegment;
  function segmentReq() {
    const selection = slateInput.value.trim()
      ? { slate: slateInput.value, slateRow: slateIndex, codes: slateCodes() }
      : {};
    return {
      ...selection,
      line: rules[current].raw,
      code: code.value,
      first: first.valueAsNumber - 1,
      last: last.valueAsNumber - 1,
      itemOrder: job.itemOrder,
    };
  }
  for (const pane of [$('productBoard'), $('productSegment')]) {
    pane.addEventListener('toggle', () => {
      if (!pane.open) resetSegment();
      if (!pane.open && pane === $('productBoard')) resetTransfer();
    });
  }
  $('productPreview').onclick = async () => {
    resetSegment();
    if (!fresh() || !isShot(rules[current])) return;
    if (slateInput.value.trim() && (slateIndex === null || slatePlan?.source !== slateInput.value)) {
      $('slatePanel').open = true;
      slateInput.focus();
      return productNote('请先核对连续记录并选择一段。');
    }
    const ticket = segmentTurn,
      row = current,
      request = segmentReq();
    productNote('正在检查机身、时间和目录边界…');
    try {
      const res = await api('shotSegment', request);
      if (ticket !== segmentTurn || !fresh() || row !== current) return;
      const box = $('productRange');
      const start = Math.max(0, request.first - 1),
        end = Math.min(job.rows.length - 1, request.last + 1);
      const cards = [];
      let cursor = 0,
        loaded = 0;
      for (let i = start; i <= end; i++) {
        const edge = i < request.first || i > request.last;
        const card = node('figure');
        card.classList.toggle('outside', edge);
        cards.push(card);
        card.append(
          node(
            'figcaption',
            '#' +
              (i + 1) +
              (edge ? ' · 段外' : i === request.first ? ' · 起点' : i === request.last ? ' · 终点' : '')
          )
        );
        box.append(card);
      }
      // Keep the preview queue bounded. An edit or a closed sheet stops new requests.
      function fill() {
        if (ticket !== segmentTurn || !fresh() || row !== current || cursor >= cards.length) return;
        const i = start + cursor,
          card = cards[cursor++];
        const preview = img(i);
        preview.alt = '第 ' + (i + 1) + ' 帧';
        preview.addEventListener(
          'error',
          () => {
            if (ticket !== segmentTurn || !card.isConnected || !fresh()) return;
            resetSegment();
            productNote('第 ' + (i + 1) + ' 帧预览不可用，请重新核对边界。');
          },
          { once: true }
        );
        preview.addEventListener(
          'load',
          () => {
            if (ticket !== segmentTurn || !card.isConnected || !fresh() || row !== current) return;
            if (++loaded < cards.length) {
              productNote('正在读取边界预览 ' + loaded + ' / ' + cards.length);
              fill();
              return;
            }
            segmentProof = res.stamp;
            $('productDecision').hidden = false;
            productNote(
              [
                ...res.warnings,
                '本段 ' + (request.last - request.first + 1) + ' 张，段外照片不会加入。',
              ].join(' · ')
            );
          },
          { once: true }
        );
        card.prepend(preview);
      }
      fill();
      fill();
    } catch (e) {
      if (ticket === segmentTurn && fresh()) productNote(e.message);
    }
  };
  $('productConfirm').onchange = () => {
    $('productBind').disabled = !segmentProof || !$('productConfirm').checked;
  };
  $('productBind').onclick = async () => {
    if (!fresh() || !segmentProof || !$('productConfirm').checked) return;
    const ticket = segmentTurn,
      row = current,
      request = segmentReq();
    $('productBind').disabled = true;
    try {
      await api('shotSegment', { ...request, stamp: segmentProof, confirm: true });
      if (ticket !== segmentTurn || !fresh() || row !== current || !$('productConfirm').checked) return;
      resetSegment();
      joinProduct(
        row,
        Array.from({ length: request.last - request.first + 1 }, (_, i) => request.first + i)
      );
    } catch (e) {
      if (ticket === segmentTurn && fresh()) {
        resetSegment();
        productNote(e.message);
      }
    }
  };
  const siteBoard = $('siteBoard'),
    floor = $('siteFloor'),
    useCase = $('siteUse');
  const blueprint = $('siteCanvas'),
    heading = $('siteHeading');
  const maps = new Map(),
    anchors = new Map(),
    anchorHistory = [];
  let siteTicket = 0,
    siteRows = [],
    activeSite = -1,
    moving = false,
    cursor = [0.5, 0.5];
  const siteNote = (msg) => text('siteHint', msg);
  const siteKey = (n) => JSON.stringify(rules[n].fields.slice(0, 4));
  const siteRoom=$('siteRoom'), period=$('sitePeriod'), siteState=$('siteState');
  let availableBySite = new Map();
  const siteAvailable=n=>availableBySite.get(n) || [];
  const siteGap = n => Math.max(0, rules[n].minimum - siteAvailable(n).length);
  function countSiteCandidates() {
    const blocked=limitations();
    for (const n of siteRows) if (rules[n].forbidden) {
      for (const id of links[n]) blocked.set(id,'清单禁发');
    }
    availableBySite = new Map(siteRows.map(n => [n,
      ['必拍','备选'].includes(rules[n].state)?[...links[n]].filter(i=>!blocked.has(i)) : []]));
  }
  const sitePolicy=n=>rules[n].minimum ? (siteGap(n)?'gap':'ready') :
    ({暂缓:'held',豁免:'waived',禁发:'ban'}[rules[n].state] || 'optional');
  const matchSite = n => where(n)[0]===floor.value &&
    (!useCase.value || where(n)[5]===useCase.value) &&
    (!siteRoom.value || where(n)[1]===siteRoom.value) &&
    (!period.value || where(n)[4]===period.value) &&
    (!siteState.value || sitePolicy(n)===siteState.value);
  function revealSite(n) {
    if (!siteRows.includes(n)) return;
    floor.value=where(n)[0];
    for (const [control,value] of [[useCase,where(n)[5]],[siteRoom,where(n)[1]],
      [period,where(n)[4]],[siteState,sitePolicy(n)]]) {
      if (control.value && control.value!==value) control.value='';
    }
    if (activeSite!==n) {
      activeSite=n;
      siteGuide();
    }
  }
  const where = (n) => rules[n].fields;
  const layerRoles = { room: '室内', window: '窗外', flash: '闪光', ambient: '环境光' };
  const roomDrafts = new Map();
  let roomKey = '',
    roomTicket = 0,
    roomData = null,
    roomPoint = [0.5, 0.5];
  const visitPanel = $('revisit'), visitBox = $('visitImages');
  const visitNote = message => text('visitStatus',message);
  let visitKey = '', visitTicket = 0, visitEntries = [], visitProof, visitSides = [], marks = [];
  const controls = () => marks.filter(m=>!m.window).map(m=>m.xy);
  const corners = () => marks.filter(m=>m.window).map(m=>m.xy);
  function renderVisit() {
    visitSides.forEach(({canvas,image,xy},side) => {
      if (!image.naturalWidth) return;
      const scale=Math.max(1,Math.min(640/image.naturalWidth,640/image.naturalHeight));
      const w=canvas.width=Math.round(image.naturalWidth*scale);
      const h=canvas.height=Math.round(image.naturalHeight*scale);
      const ctx = canvas.getContext('2d');
      ctx.drawImage(image,0,0);
      ctx.lineWidth = Math.max(1, w/320);
      const outline = visitProof?.outline;
      if (!side && outline?.length) {
        ctx.beginPath();
        for (const [x,y] of outline) ctx.lineTo(x*w,y*h);
        ctx.closePath();
        ctx.fillStyle='rgba(108,237,207,0.14)';
        ctx.fill();
        ctx.strokeStyle='#76fcd6';
        ctx.stroke();
      }
      if (!side && corners().length===2) {
        const [[a,b],[c,d]] = corners();
        ctx.strokeStyle='#ffbd53';
        ctx.strokeRect(a*w,b*h,(c-a)*w,(d-b)*h);
      }
      for (const m of marks) if (m.side===side) {
        const [x,y] = m.xy;
        ctx.beginPath();
        ctx.arc(x*w,y*h,Math.max(2,w/90),0,Math.PI*2);
        ctx.fillStyle = m.window ? '#ffbd53' : '#7affed';
        ctx.fill();ctx.strokeStyle='#172328';ctx.stroke();
      }
      if (document.activeElement===canvas) {
        ctx.strokeStyle='#fff';
        ctx.strokeRect(xy[0]*w-w/50,xy[1]*h-h/50,w/25,h/25);
      }
    });
  }
  function invalidateVisit(message='') {
    ++visitTicket;
    visitProof = null;
    $('visitSave').disabled = $('visitVerdict').disabled = true;
    $('visitVerdict').value = 'pending';
    $('visitUndo').disabled = $('visitReset').disabled = !marks.length;
    $('visitRun').disabled = visitEntries.length<2 || visitSides.some(s=>!s.image.naturalWidth);
    visitNote(message);
    renderVisit();
  }
  const viewName=$('viewName'), viewPhoto=$('viewPhoto'), viewLight=$('viewLight'), viewHistory=$('viewHistory');
  const viewLights={unknown:'灯光待核',day:'日间',dusk:'暮色',night:'夜景',flash:'闪光',ambient:'环境光'};
  for (const [v,t] of Object.entries(viewLights)) viewLight.add(new Option(t,v));
  const viewNote=message=>text('viewNote',message);
  let localViews=[], viewTurn=0, viewRef=null, viewBusy=false;
  function describeView() {
    text('viewDetail',viewHistory.selectedOptions[0]?.title||'');
  }
  function viewButtons() {
    describeView();
    const empty=!localViews.length;
    viewPhoto.disabled=viewLight.disabled=empty||viewBusy;
    $('viewSave').disabled=empty||viewBusy;
    $('viewFind').disabled=viewBusy;
    viewName.disabled=viewBusy;
    viewHistory.disabled=$('viewForget').disabled=!viewHistory.length||viewBusy;
    $('viewUse').disabled=viewHistory.disabled||empty;
  }
  function resetViews(message='',full=false) {
    ++viewTurn;
    viewBusy=false;
    if (full) {
      viewPhoto.replaceChildren();
      viewName.value='';
      viewLight.value='unknown';
      localViews=[];
    }
    viewHistory.replaceChildren();
    viewButtons();
    viewNote(message);
  }
  function closeReference() {
    if (viewRef) drawVisitPair(localViews);
    viewNote('');
  }
  viewName.oninput=()=>{closeReference();resetViews();};
  viewHistory.onchange=()=>{closeReference();describeView();};
  viewPhoto.onchange=viewLight.onchange=closeReference;
  $('viewBack').onclick=closeReference;
  async function useView(action) {
    const site=activeSite;
    if (!fresh() || !visitPanel.open || site<0 || viewBusy) return;
    const entry=localViews[viewPhoto.selectedIndex];
    const location=viewName.value.trim();
    if (location.length<2) return viewNote('请填写 2 至 32 字的场地代号。');
    const using=action==='viewOpen', saving=action==='viewSave', removing=action==='viewForget';
    const eligible=()=>entry && links[entry.n]?.has(entry.id) && !limitations().has(entry.id);
    if ((using||saving) && !eligible()) return viewNote('请先关联本机位可用的候选照片。');
    if ((using||removing) && !viewHistory.value) return viewNote('请先选择历史记录。');
    if (saving && !confirm('将本次候选登记为本机参考？同一用户的其他项目可用场地代号和相同机位查找。')) return;
    if (removing && !confirm('从来源项目撤回这条引用？其他项目将不能再使用它，原片和已下载记录不变。')) return;
    closeReference();
    const turn=++viewTurn;
    const current=()=>turn===viewTurn && fresh() && site===activeSite && visitPanel.open;
    const query={location,view:rules[site].raw,itemOrder:job.itemOrder};
    const params={...query,frame:entry?.id,ref:viewHistory.value,light:viewLight.value};
    viewBusy=true;
    viewButtons();
    viewNote(using?'正在核对历史原片…':'正在核对机位记录…');
    let done='';
    try {
      if (using) {
        const result=await api(action,params);
        if (!current()) return;
        if (!eligible()) return viewNote('候选已变化，请重新核对。');
        const caption=viewHistory.selectedOptions[0].title;
        drawVisitPair([{n:site,id:null,image:'data:image/jpeg;base64,'+result.preview},entry],
          {params:{...params,stamp:result.stamp},light:result.light,caption});
        viewNote('已使用历史参考。切换场地、候选或记录会清空控制点和对齐结果。');
        return;
      }
      if (saving||removing) {
        await api(action,{...params,confirm:true});
        if (!current()) return;
        done=saving?'已登记。':'已撤回。';
      }
      const list=await api('viewList',query);
      if (!current()) return;
      viewHistory.replaceChildren();
      for (const row of list.entries) {
        const stamp=row.saved.slice(0,19).replace('T',' ');
        const label=stamp+' · '+(row.here?'本项目':'其他项目')+' · 帧 '+row.number+' · '+viewLights[row.light];
        const option=new Option(stamp.slice(0,16)+' · '+(viewHistory.length+1),row.ref);
        option.title=label;
        viewHistory.add(option);
      }
      viewNote(done+(list.entries.length?'同机位共 '+list.entries.length+' 条，请核对登记时间和画面。':
        '没有匹配记录，请检查场地代号和机位。')+(list.unreadable?' 有 '+list.unreadable+' 份机位索引不可读。':''));
    } catch(err) {
      if (current()) viewNote(done+(err.message || '无法核对引用，请重试。'));
    } finally {
      if (current()) {viewBusy=false;viewButtons();}
    }
  }
  $('viewFind').onclick=()=>useView('viewList');
  $('viewUse').onclick=()=>useView('viewOpen');
  $('viewSave').onclick=()=>useView('viewSave');
  $('viewForget').onclick=()=>useView('viewForget');
  function clearVisit() {
    resetViews('',true);
    viewRef=null;
    $('viewBar').hidden=true;
    text('viewCaption','');
    visitKey = '';
    visitSides = []; visitEntries = []; marks = [];
    visitBox.replaceChildren();
    invalidateVisit();
  }
  function markVisit(side,xy) {
    const windowMode = $('visitMode').value==='window';
    const n = controls().length;
    if (windowMode && (side!==0 || corners().length>=2))
      return visitNote('请在历史图上标记两个对角，或先撤销已有窗口。');
    if (!windowMode && (side!==n%2 || n>=6))
      return visitNote(n>=6 ? '已有三对控制点。' : n%2 ? '请在复拍图标记同一点。' : '请先在历史图标记。');
    marks.push({window:windowMode,side,xy:xy.slice()});
    invalidateVisit('控制点 '+controls().length+' / 6 · 窗景角点 '+corners().length+' / 2');
  }
  function loadVisit() {
    marks = [];
    for (const s of visitSides) {
      const entry = visitEntries[Number(s.select.value)];
      s.image = new Image();
      s.canvas.width = s.canvas.height = 0;
      const original = s.image;
      original.onload=()=>{
        if (!visitSides.includes(s) || original!==s.image) return;
        renderVisit();
        $('visitRun').disabled = visitEntries.length<2 || visitSides.some(v=>!v.image.naturalWidth);
      };
      original.onerror=()=>{
        if (visitSides.includes(s) && original===s.image) invalidateVisit('预览不可用，请检查原片。');
      };
      original.src = entry.image || '/studio/inspection/'+job.id+'/'+entry.id;
    }
    invalidateVisit('不指定控制点时，先尝试自动对齐。');
  }
  function showVisit() {
    const site = activeSite;
    visitPanel.hidden = site<0 || !['必拍','备选'].includes(rules[site].state);
    if (visitPanel.hidden || !visitPanel.open) return clearVisit();
    const entries = siteRows.filter(n=>siteKey(n)===siteKey(site) &&
      ['必拍','备选'].includes(rules[n].state)).flatMap(n=>siteAvailable(n).map(id=>({id,n})));
    const key = JSON.stringify([site,entries]);
    if (visitKey===key) return;
    clearVisit(); visitKey=key;
    localViews=entries;
    for (const [n,e] of entries.entries())
      viewPhoto.add(new Option(where(e.n)[4]+' · 帧 '+(e.id+1),n));
    viewButtons();
    drawVisitPair(entries);
  }
  function drawVisitPair(entries,ref=null) {
    visitSides=[]; marks=[]; visitBox.replaceChildren();
    visitEntries=entries;
    viewRef=ref;
    $('viewBar').hidden=!ref;
    text('viewCaption',ref?.caption||'');
    invalidateVisit();
    if (new Set(entries.map(e=>e.id)).size<2)
      return visitNote('可关联两张候选，或用本次候选载入本机历史机位。');
    const titles = ['历史','复拍'];
    for (let side=0;side<2;side++) {
      const card = node('div'), select=node('select'), light=node('select'), canvas=node('canvas');
      for (const [index,e] of entries.entries()) {
        if (ref && side!==index) continue;
        select.add(new Option(e.image?'本机历史参考':where(e.n)[4]+' · 帧 '+(e.id+1),index));
      }
      if (side) select.value = String(entries.findIndex(e=>e.id!==entries[0].id));
      for (const [v,t] of Object.entries(viewLights)) light.add(new Option(t,v));
      if (ref) {
        select.disabled=true;
        light.value=side ? ref.params.light : ref.light;
        light.disabled=!side;
      }
      const item = {select,light,canvas,xy:[0.5,0.5]};
      visitSides.push(item);
      const title = titles[side];
      select.setAttribute('aria-label',title+'照片'); light.setAttribute('aria-label',title+'灯光');
      canvas.setAttribute('aria-label',title+'控制点'); canvas.tabIndex=0;
      canvas.onclick=e=>{
        const box = canvas.getBoundingClientRect();
        if (!box.width || !box.height) return;
        item.xy=[(e.clientX-box.left)/box.width,(e.clientY-box.top)/box.height];
        markVisit(side,item.xy);
      };
      canvas.onfocus=canvas.onblur=renderVisit;
      canvas.onkeydown=e=>{
        const move={ArrowLeft:[-1,0],ArrowRight:[1,0],ArrowUp:[0,-1],ArrowDown:[0,1]}[e.key];
        if (!move && e.key!=='Enter') return;
        e.preventDefault(); e.stopPropagation();
        if (!move) return markVisit(side,item.xy);
        item.xy=item.xy.map((v,i)=>Math.min(1,Math.max(0,v+move[i]*(e.shiftKey?0.1:0.01))));
        renderVisit();
      };
      select.onchange=loadVisit;
      light.onchange=()=>invalidateVisit('灯光已调整，请重新核对。');
      card.append(node('strong',title),select,light,canvas);visitBox.append(card);
    }
    loadVisit();
  }
  visitPanel.ontoggle=showVisit;
  $('visitUndo').onclick=()=>{marks.pop();invalidateVisit('已撤销最后一点。');};
  $('visitReset').onclick=()=>{marks=[];invalidateVisit('已清除标记。');};
  async function compareVisit(save) {
    if (!fresh() || visitSides.length!==2 || (save && !visitProof)) return;
    const entries = visitSides.map(s=>visitEntries[Number(s.select.value)]);
    const ref=viewRef;
    const indices = entries.map(e=>e.id), lights = visitSides.map(s=>s.light.value);
    if (indices[0]===indices[1]) return invalidateVisit('请选择两张不同照片。');
    if (![0,6].includes(controls().length) || corners().length===1)
      return invalidateVisit('请补齐三对控制点或窗景两角，或清除标记。');
    const allowed = () => {
      const blocked = limitations();
      return (ref?entries.slice(1):entries).every(e=>links[e.n].has(e.id) && !blocked.has(e.id));
    };
    if (!allowed()) return invalidateVisit('候选或限制已更改。');
    const ticket=++visitTicket;
    const valid=()=>ticket===visitTicket && fresh() && visitPanel.open;
    $('visitRun').disabled=$('visitSave').disabled=true;
    try {
      if (save) {
        const stamp = visitProof.stamp;
        const proof=ref ? await api('viewVerify',{...ref.params,stamp}) : await api('sceneVerify',{indices,stamp});
        if (!valid()) return;
        if (proof.stamp!==stamp || !allowed()) throw Error('原片或候选已更改');
        if (ref) return download({schema:'pixcull.revisit.v2',history:'local-reference',
          currentIndex:indices[1],currentViewLine:rules[entries[1].n].sourceLine,
          review:$('visitVerdict').value,...visitProof},'PixCull-Revisit');
        return download({schema:'pixcull.revisit.v1',indices,viewLines:entries.map(e=>rules[e.n].sourceLine),
          review:$('visitVerdict').value,...visitProof},'PixCull-Revisit');
      }
      visitNote('正在对齐复拍视角…');
      const result=ref ? await api('viewCompare',{...ref.params,lights,window:corners(),controls:controls()}) :
        await api('sceneRevisit',{indices,lights,views:entries.map(e=>rules[e.n].raw),
        window:corners(),controls:controls()});
      if (!valid()) return;
      if (!allowed() || result.overlap==null)
        return invalidateVisit('对齐不足，已停用差异比例。请改用三对分散的控制点。');
      visitProof=result;
      $('visitVerdict').disabled = false;
      renderVisit();
      visitNote((result.method==='manual'?'手动':'自动')+'对齐 · 重合 '+result.overlap+
        '% · 亮度变化 '+result.changed+'%'+(result.window.length ?
        (result.windowChange==null?' · 窗景重合不足':' · 窗景变化 '+result.windowChange+'%'):'')+
        '。青色为重合范围，需人工判断光照和内容变化。');
    } catch(e) {
      if (valid()) {
        if (ref) closeReference();
        invalidateVisit(e.message || '请检查候选。');
      }
    }
    finally {
      if (valid()) {
        $('visitRun').disabled=false;
        $('visitSave').disabled=!visitProof;
      }
    }
  }
  $('visitRun').onclick=()=>compareVisit(false);
  $('visitSave').onclick=()=>compareVisit(true);
  // Keep a reference only in this sheet and this light, client and room.
  const wallRefs = new Map();
  const roomBinding = (i, ids) => ({
    itemOrder: job.itemOrder, row: rules[i].raw,
    siteLinks: siteRows.map(n=>({raw: rules[n].raw, indices: ids.filter(j=>links[n].has(j))})),
  });
  const wallKey = () => {
    const [floor, room,,,, purpose] = where(activeSite);
    const light = $('roomLight').value;
    if (!['warm','natural','neutral'].includes(light) || $('roomSurface').value !== 'matte') return null;
    return JSON.stringify([floor,room,purpose,light]);
  };
  const roomBase = () => roomData.report.layers.find(r=>r.role === 'room');
  const verifyRoom = async ({origin,indices,stamp}) => {
    if (!indices.every(i=>siteAvailable(origin).includes(i))) throw Error('参考照片已移除，请重新检查。');
    const proof = await api('sceneVerify', {indices,stamp,...roomBinding(origin,indices)});
    if (proof.stamp !== stamp) throw Error('照片或选片顺序已变化，请重新分析。');
  };
  function renderWall() {
    const key=wallKey(), ref=wallRefs.get(key), sample=roomBase().rgb;
    const canPin=!!(key && sample);
    $('roomPinWall').disabled=!canPin || !!ref;
    $('roomUnpinWall').hidden=!ref;
    roomData.wall=null;
    if (!canPin) return text('roomWallHint', key ?
      '取样过暗、过曝或接近边界，请换一处哑光墙面。' :
      '请选择哑光墙面和单一光线意图。玻璃、镜面和混合光不作墙面参考。');
    if (!ref) return text('roomWallHint','在同层、同一房间、相同用途与光线意图下比较。关闭清单后清除。');
    const change = [0,2].map(c=>+(100*(sample[c]*ref.rgb[1]/(sample[1]*ref.rgb[c])-1)).toFixed(1));
    const signed = value => (value>0?'+':'')+value+'%';
    roomData.wall={line:ref.line,point:ref.point,rgb:ref.rgb,redGreenPct:change[0],blueGreenPct:change[1]};
    text('roomWallHint','参考行 '+ref.line+' · '+$('roomLight').selectedOptions[0].textContent+
      ' · R/G '+signed(change[0])+' · B/G '+signed(change[1])+'。仅比较预览色比，不自动调色。');
  }
  $('roomPinWall').onclick=async()=>{
    const key=wallKey(), current=roomData;
    if (!current || !fresh() || !key || !roomBase().rgb || wallRefs.has(key)) return;
    $('roomPinWall').disabled=$('roomSave').disabled=true;
    try {
      await verifyRoom(current);
      if (roomData!==current || !fresh()) return;
      wallRefs.set(key,{origin:activeSite,line:rules[activeSite].sourceLine,
        indices:current.indices,stamp:current.stamp,rgb:roomBase().rgb,point:roomBase().point,
        binding:JSON.stringify(roomBinding(activeSite,current.indices))});
      renderWall();
      $('roomSave').disabled=false;
    } catch(e) {
      if (roomData===current) {roomClear();text('roomStatus',e.message);}
    }
  };
  $('roomUnpinWall').onclick=()=>{
    if (!roomData || !fresh() || $('roomSave').disabled) return;
    wallRefs.delete(wallKey());
    renderWall();
  };
  function hideRoomDetails() {
    $('roomWall').hidden=$('roomChanges').hidden=$('roomSpot').hidden=true;
    $('roomCrops').replaceChildren();
    $('roomFindings').replaceChildren();
    $('roomSave').disabled=true;
    text('roomSpotHint','');
  }
  function renderFindings() {
    const controls=$('roomFindings'), current=roomData;
    const {spots,notes}=current;
    const refresh=()=>{
      text('roomCount', spots.length ? '已复核 '+notes.size+' / '+spots.length+
        ' 处。选择位置对照两层预览，亮度差异也可能来自反射或错位。' :
        '暂无可配对的差异区域，请结合对齐提示检查原片。');
      for (const [n,item] of [...controls.children].entries()) {
        item.textContent=spots[n].title+(notes.has(n)?' · 已记':'');
        item.setAttribute('aria-pressed', String(n===current.active));
      }
    };
    const show = async n=>{
      if (roomData!==current || !fresh()) return;
      current.active=n;
      refresh();
      const {role,mark,title}=spots[n];
      const serial=++current.serial;
      $('roomSpot').hidden=true;
      const pair=$('roomCrops');
      pair.replaceChildren();
      text('roomSpotHint','正在读取对照预览…');
      const images=['room',role].map(r=>$('roomPairs').querySelector('[data-layer="'+r+'"] img'));
      try {
        await Promise.all(images.map(img=>img.decode()));
        if (roomData!==current || current.serial!==serial || !fresh()) return;
        const side=Math.min(196,...images.flatMap(img=>[img.naturalWidth,img.naturalHeight]));
        images.forEach((img,k)=>{
          const [x,y]=k?mark.target:mark.base;
          const canvas=node('canvas'), label=node('div',k?layerRoles[role]:'室内');
          canvas.width=canvas.height=side;
          canvas.setAttribute('aria-label',img.alt+' · '+title);
          const ctx=canvas.getContext('2d');
          const tx=Math.round(side/2-x*(img.naturalWidth-1)),ty=Math.round(side/2-y*(img.naturalHeight-1));
          ctx.fillStyle='#303238';ctx.fillRect(0,0,side,side);
          ctx.drawImage(img,tx,ty);
          label.append(canvas);pair.append(label);
        });
        $('roomSpot').hidden=false;
        $('roomObservation').value=notes.get(n)?.review || '';
        $('roomExplain').value=notes.get(n)?.reason || '';
        $('roomRemove').disabled=!notes.has(n);
        text('roomSpotHint',title+' · 两层分别居中，灰边表示超出画面。');
      } catch {
        if (roomData===current && current.serial===serial) text('roomSpotHint','对照图读取失败，请重新检查照片。');
      }
    };
    for (const {role,marks} of current.report.layers) for (const mark of marks) {
      const n=spots.length;
      spots.push({role,mark,title:layerRoles[role]+' · '+(mark.kind==='edge'?'边缘':'变化区')+' '+(n+1)});
      controls.append(button('',()=>show(n)));
    }
    refresh();
    $('roomRecord').onclick=()=>{
      if (current!==roomData || !fresh()) return;
      const n=current.active, review=$('roomObservation').value,reason=$('roomExplain').value;
      if (!review || (review==='dismiss' && !reason))
        return text('roomSpotHint',review?'排除误报时请选择判断依据。':'请先选择对这处差异的判断。');
      notes.set(n,{role:spots[n].role,mark:spots[n].mark,review,reason});
      $('roomRemove').disabled=false;
      refresh();
      text('roomSpotHint','判断已更新，下载复核记录时一并保存。');
    };
    $('roomRemove').onclick=()=>{
      if (current!==roomData || !fresh()) return;
      notes.delete(current.active);
      $('roomObservation').value=$('roomExplain').value='';
      $('roomRemove').disabled=true;
      refresh();text('roomSpotHint','已撤回复核。');
    };
  }
  function roomClear() {
    roomTicket++;
    roomData = null;
    $('roomStatus').textContent = '';
    $('roomProof').hidden = true;
    $('roomPairs').replaceChildren();
    $('roomJudgment').value = 'pending';
    $('roomRun').disabled = false;
    delete $('roomPairs').dataset.stale;
    hideRoomDetails();
    $('roomRecord').onclick=$('roomRemove').onclick=null;
  }
  const roomChoices = () =>
    Object.fromEntries(
      all('#roomRoles select')
        .filter((s) => s.value !== '')
        .map((s) => [s.dataset.role, +s.value]),
    );
  function roomRemember() {
    if (activeSite < 0) return;
    roomDrafts.set(activeSite, {
      roles: roomChoices(),
      light: $('roomLight').value,
      surface: $('roomSurface').value,
      skip: $('roomSkip').checked,
      roomPoint: roomPoint.slice(),
    });
    roomClear();
  }
  function showRoom() {
    const i = activeSite,
      choices = i >= 0 ? siteAvailable(i) : [];
    for (const [key,ref] of wallRefs) {
      if (ref.indices.some(j=>!siteAvailable(ref.origin).includes(j)) ||
          ref.binding!==JSON.stringify(roomBinding(ref.origin,ref.indices))) wallRefs.delete(key);
    }
    const key = JSON.stringify([i, choices, i>=0 && roomBinding(i, choices),
      [...wallRefs].map(([group,ref])=>[group,ref.stamp])]);
    if (roomKey === key) return;
    roomKey = key;
    roomClear();
    $('roomRoles').replaceChildren();
    $('roomLayers').hidden = i < 0 || rules[i].forbidden || ['豁免', '暂缓'].includes(rules[i].state);
    if ($('roomLayers').hidden) return;
    const saved = roomDrafts.get(i);
    roomPoint = saved?.roomPoint || [0.5, 0.5];
    $('roomLight').value = saved?.light || 'unset';
    $('roomSurface').value = saved?.surface || 'unknown';
    $('roomSkip').checked = saved?.skip || false;
    text(
      'roomGuide',
      rules[i].label + ' · 仅从本行 ' + choices.length + ' 张已关联候选中选择，不跨机位补层。',
    );
    for (const [role, title] of Object.entries(layerRoles)) {
      const label = node('label', title),
        select = node('select');
      select.add(new Option('未指定', ''));
      for (const j of choices) select.add(new Option(job.rows[j].name, j));
      select.dataset.role = role;
      if (choices.includes(saved?.roles[role])) select.value = saved.roles[role];
      select.onchange = () => {
        if (role === 'window' && select.value !== '') $('roomSkip').checked = false;
        roomRemember();
      };
      label.append(select);
      $('roomRoles').append(label);
    }
  }
  $('roomSkip').onchange = () => {
    if ($('roomSkip').checked) $('roomRoles').querySelector('[data-role="window"]').value = '';
    roomRemember();
  };
  $('roomLight').onchange = $('roomSurface').onchange = roomRemember;
  async function roomReview(restoreFocus = false) {
    if (!fresh() || activeSite < 0) return;
    const i = activeSite,
      layers = roomChoices(),
      indices = Object.values(layers);
    roomRemember();
    if (
      layers.room == null ||
      indices.length < 2 ||
      new Set(indices).size < indices.length ||
      indices.some((j) => !siteAvailable(i).includes(j))
    )
      return text('roomStatus', '请选择室内层与至少一张不同的对照层。');
    const ticket = roomTicket;
    $('roomRun').disabled = true;
    text('roomStatus', '正在对齐各层并核对观察区…');
    try {
      const key=wallKey(), ref=wallRefs.get(key);
      if (ref) {
        try {await verifyRoom(ref);}
        catch(e) {
          if (wallRefs.get(key)===ref) wallRefs.delete(key);
          throw Error('墙面参考已失效，已移除。'+e.message);
        }
        if (ticket!==roomTicket || !fresh()) return;
      }
      const report = await api('sceneInterior', {
        ...roomBinding(i,indices),
        layers,
        indices,
        point: roomPoint,
        surface: $('roomSurface').value,
        skipWindow: $('roomSkip').checked,
      });
      if (ticket !== roomTicket || !fresh()) return;
      roomData = { report, indices, origin:i, stamp:report.stamp, spots:[], serial:0, notes:new Map() };
      const base = report.layers.find((r) => r.role === 'room').rgb;
      for (const layer of report.layers) {
        const card = node('article'),
          target = node(layer.role === 'room' ? 'button' : 'div', null, 'roomSample');
        const image = node('img');
        card.dataset.layer=layer.role;
        image.src = '/studio/inspection/' + job.id + '/' + layer.i;
        image.alt = layerRoles[layer.role] + '预览';
        target.append(image);
        if (layer.point) {
          const pin = node('i');
          pin.style.left = layer.point[0] * 100 + '%';
          pin.style.top = layer.point[1] * 100 + '%';
          target.append(pin);
        }
        if (layer.role === 'room') {
          target.type = 'button';
          target.setAttribute('aria-label', '室内层墙面取样');
          target.onclick = (e) => {
            if (!e.detail) return roomReview(true);
            const box = image.getBoundingClientRect();
            roomPoint = [(e.clientX - box.left) / box.width, (e.clientY - box.top) / box.height].map(
              (v) => Math.max(0, Math.min(1, v)),
            );
            roomReview(true);
          };
          target.onkeydown = (e) => {
            const move = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] }[
              e.key
            ];
            if (!move) return;
            e.preventDefault();
            e.stopPropagation();
            roomPoint = roomPoint.map((v, n) => Math.min(1, Math.max(0, v + 0.025 * move[n])));
            const pin=target.querySelector('i') || target.appendChild(node('i'));
            pin.style.left=roomPoint[0]*100+'%';
            pin.style.top=roomPoint[1]*100+'%';
            if (roomData) {
              roomData=null;
              ++roomTicket;
              $('roomPairs').dataset.stale='';
              hideRoomDetails();
              $('roomJudgment').value='pending';
            }
            text('roomStatus','观察点已移动，按回车重新取样。');
          };
        }
        const title = layerRoles[layer.role] + ' · ' + (layer.ev == null ? 'EV 未知' : layer.ev + ' EV');
        card.append(node('b', title), target);
        if (layer.rgb) card.append(node('small', 'RGB ' + layer.rgb.join(' / ')));
        if (base && layer.rgb && layer.role !== 'room') {
          card.append(
            node('small', '相对室内 ' + layer.rgb.map((v, k) => (v - base[k]).toFixed(1)).join(' / ')),
          );
        }
        if (layer.offset != null) card.append(node('small', '中心偏移 ' + layer.offset + '%'));
        if (layer.edge) {
          card.append(node('small', '边缘明暗差异 ' + layer.edge.percent + '%'));
          if (layer.edge.point)
            card.append(
              button('定位边缘差异', () => {
                roomPoint = layer.edge.point.slice();
                return roomReview(true);
              }),
            );
        }
        if (layer.role !== 'room') card.append(node('small',({
          unknown:'无法判断 · 未可靠对齐',limited:'低置信度 · 请核对反射和错位',relative:'已配准 · 仅比较相对差异'
        })[layer.confidence]));
        if (layer.warnings.length) card.append(node('small', layer.warnings.join(' · ')));
        $('roomPairs').append(card);
      }
      renderWall();
      renderFindings();
      $('roomWall').hidden=$('roomChanges').hidden=$('roomSave').disabled=false;
      $('roomProof').hidden = false;
      text(
        'roomStatus',
        (report.windowSkipped ? '已确认不需窗景 · ' : '') +
          (report.limited ? '材质未明或高反光，低置信度。' : '边缘差异仅作定位，需手动判断反射和运动。'),
      );
      if (restoreFocus) $('roomPairs').querySelector('.roomSample').focus({ preventScroll: true });
    } catch (err) {
      if (ticket === roomTicket) text('roomStatus', err.message);
    } finally {
      if (ticket === roomTicket) $('roomRun').disabled = false;
    }
  }
  $('roomRun').onclick = () => roomReview();
  $('roomSave').onclick = async () => {
    if (!roomData || !fresh()) return;
    const current=roomData, {report}=current, ticket=roomTicket, key=wallKey(), ref=wallRefs.get(key);
    $('roomSave').disabled = $('roomPinWall').disabled = true;
    try {
      if (ref) {
        try {await verifyRoom(ref);}
        catch (e) {
          if (wallRefs.get(key)===ref) wallRefs.delete(key);
          throw Error('墙面参考已失效，已移除。'+e.message);
        }
      }
      if (ticket !== roomTicket || !fresh()) return;
      await verifyRoom(current);
      if (ticket !== roomTicket || !fresh()) return;
      download(
        {
          schema: 'pixcull.interior.v1',
          line: rules[activeSite].sourceLine,
          light: $('roomLight').value,
          review: $('roomJudgment').value,
          layers: report.layers,
          surface: report.surface,
          limited: report.limited,
          windowSkipped: report.windowSkipped,
          findings:[...current.notes.values()],
          wall:current.wall,
        },
        'PixCull-Interior',
      );
    } catch (err) {
      if (ticket === roomTicket) {
        roomClear();
        text('roomStatus', err.message);
      }
    } finally {
      if (ticket === roomTicket) {
        $('roomSave').disabled = false;
        renderWall();
      }
    }
  };
  function siteClear() {
    clearVisit();visitPanel.open=false;$('visitLibrary').open=false;
    roomDrafts.clear();
    wallRefs.clear();
    roomClear();
    roomKey = '';
    $('roomLayers').open = false;
    $('roomRoles').replaceChildren();
    ++siteTicket;
    siteBoard.hidden = true;
    siteBoard.open = false;
    maps.forEach((view) => view.close());
    maps.clear();
    anchors.clear();
    anchorHistory.length = 0;
    activeSite = -1;
    siteRows = [];
    availableBySite.clear();
    siteState.value='';
    $('siteSchedule').open=false;
    $('siteScheduleRows').replaceChildren();
    siteRoom.replaceChildren();
    period.replaceChildren();
    floor.replaceChildren();
    useCase.replaceChildren();
    $('sitePlan').value = '';
    $('siteViews').replaceChildren();
    $('siteNearby').replaceChildren();
    $('sitePins').replaceChildren();
    blueprint.width = 840;
    siteNote('');
  }
  function siteSetup() {
    siteRows = rules.map((_, n) => n).filter((n) => rules[n].kind === 'space');
    if (!siteRows.length) return;
    siteBoard.hidden = false;
    const unique = (k) => [...new Set(siteRows.map((n) => where(n)[k]))].map((s) => new Option(s, s));
    floor.replaceChildren(...unique(0));
    useCase.replaceChildren(new Option('全部用途', ''), ...unique(5));
    siteRoom.replaceChildren(new Option('全部房间',''),...unique(1));
    period.replaceChildren(new Option('全部时段',''),...unique(4));
  }
  const onFloor = () => siteRows.filter(matchSite);
  function siteGuide() {
    if (activeSite < 0) return;
    const saved = anchors.get(siteKey(activeSite));
    cursor = saved ? [saved.x, saved.y] : [0.5, 0.5];
    const angles = { 北: 0, 东北: 45, 东: 90, 东南: 135, 南: 180, 西南: 225, 西: 270, 西北: 315 };
    heading.value = saved?.bearing ?? angles[where(activeSite)[3]] ?? '';
    moving = false;
    siteNote(saved ? '已定位 · 点按空白处可移动此机位。' : '点按地图放置，或用方向键定位后按回车。');
  }
  function drawSite() {
    const plan = maps.get(floor.value),
      ctx = blueprint.getContext('2d');
    blueprint.width = 840;
    blueprint.height = plan ? Math.round((840 * plan.height) / plan.width) : 540;
    if (plan) ctx.drawImage(plan, 0, 0, 840, blueprint.height);
    else {
      ctx.fillStyle = '#192128';
      ctx.fillRect(0, 0, 840, 540);
      ctx.strokeStyle = '#37424c';
      ctx.beginPath();
      for (let a = 0; a <= 840; a += 60) {
        ctx.moveTo(a, 0);
        ctx.lineTo(a, 540);
      }
      for (let b = 0; b <= 540; b += 60) {
        ctx.moveTo(0, b);
        ctx.lineTo(840, b);
      }
      ctx.stroke();
    }
    if (moving && activeSite >= 0) {
      const x = cursor[0] * 840,
        y = cursor[1] * blueprint.height;
      ctx.strokeStyle = '#141616';
      ctx.lineWidth = 10;
      ctx.beginPath();
      ctx.moveTo(x - 24, y);
      ctx.lineTo(x + 24, y);
      ctx.moveTo(x, y - 24);
      ctx.lineTo(x, y + 24);
      ctx.stroke();
      ctx.strokeStyle = '#fff59e';
      ctx.lineWidth = 5;
      ctx.stroke();
    }
    const pins = $('sitePins');
    pins.replaceChildren();
    const stations = new Map();
    for (const n of onFloor()) {
      const key = siteKey(n);
      if (!stations.has(key)) stations.set(key,[]);
      stations.get(key).push(n);
    }
    for (const [key,related] of stations) {
      const n=related[0], pos=anchors.get(key);
      if (!pos) continue;
      const i = related.includes(activeSite) ? activeSite : n;
      const missing = related.reduce((sum, j) => sum + siteGap(j), 0);
      const pin = button(String(n + 1), () => goToSite(i, 'map'));
      pin.dataset.site = n;
      pin.dataset.missing = String(!!missing);
      pin.setAttribute('aria-label', rules[i].label + '，缺 ' + missing + ' 张');
      pin.style.left = 'clamp(23px, ' + pos.x * 100 + '%, 100% - 23px)';
      pin.style.top = 'clamp(23px, ' + pos.y * 100 + '%, 100% - 23px)';
      pin.style.setProperty('--heading', pos.bearing + 'deg');
      press(pin, i === activeSite);
      pins.append(pin);
    }
  }
  function siteSchedule(list) {
    const tableBox=$('siteScheduleRows');
    tableBox.replaceChildren();
    if (!$('siteSchedule').open) return;
    if (!list.length) return text('siteScheduleRows','当前范围没有机位。');
    const periods = [...new Set(list.map(n=>where(n)[4]))];
    const groups = new Map();
    for (const n of list) {
      const [level,room,station,angle,time,use]=where(n);
      const key=JSON.stringify([level,room,station,angle,use]);
      if (!groups.has(key)) groups.set(key,{label:[room,station,angle,use].join(' · '),slots:new Map()});
      const {slots}=groups.get(key);
      if (!slots.has(time)) slots.set(time,[]);
      slots.get(time).push(n);
    }
    const table=node('table'), header=table.createTHead().insertRow(), body=table.createTBody();
    for (const title of ['房间 · 机位 · 朝向 · 用途',...periods]) {
      const th=node('th',title);
      th.scope='col';
      header.append(th);
    }
    for(const {label,slots} of groups.values()) {
      const row=body.insertRow(), th=node('th',label);
      th.scope='row';
      row.append(th);
      for (const time of periods) {
        const cell=row.insertCell();
        if (!slots.has(time)) {
          cell.textContent='—';
          cell.setAttribute('aria-label','未要求');
          continue;
        }
        for (const n of slots.get(time)) {
          const msg=rules[n].minimum ? (siteGap(n)?'缺 '+siteGap(n)+' 张':'候选已齐') : rules[n].state;
          const go=button(msg,()=>{
            goToSite(n,'list');
            $('siteViews').querySelector('[aria-pressed=true]')?.scrollIntoView({block:'nearest'});
          });
          go.dataset.site=n;
          go.dataset.policy=sitePolicy(n);
          go.setAttribute('aria-label',[floor.value,label,time,msg,rules[n].note].filter(Boolean).join('，'));
          press(go,n===activeSite);
          cell.append(go);
        }
      }
    }
    tableBox.append(table);
  }
  $('siteSchedule').ontoggle=()=>siteSchedule(onFloor());
  function siteRender() {
    if (!siteRows.length) return;
    countSiteCandidates();
    const list = onFloor(),
      valid = list.includes(activeSite);
    if (!valid) activeSite = -1;
    showRoom();
    showVisit();
    siteSchedule(list);
    $('sitePlace').disabled = heading.disabled = !valid;
    $('siteAssign').disabled = !valid || ['held','waived'].includes(sitePolicy(activeSite));
    $('siteNextGap').disabled = !list.some(n=>siteGap(n)>0);
    $('siteUndo').disabled = !anchorHistory.length;
    $('siteShare').disabled = !list.length;
    const gaps = list.reduce((n, i) => n + siteGap(i), 0);
    const required=list.filter(n=>rules[n].minimum), ready=required.filter(n=>!siteGap(n));
    const counts=['暂缓','豁免','禁发'].map(state=>state+' '+list.filter(n=>rules[n].state===state).length);
    $('siteCoverage').max=Math.max(1,required.length);
    $('siteCoverage').value=ready.length;
    $('siteCoverage').hidden=!required.length;
    text('siteCoverageText','必拍候选已齐 '+ready.length+' / '+required.length+' · '+counts.join(' · '));
    text(
      'siteTotal',
      list.length ? list.length + ' 个视角 · 缺 ' + gaps + ' 张候选' : '本层没有符合筛选条件的视角',
    );
    const views = $('siteViews');
    views.replaceChildren(
      ...list.map((n) => {
        const [, room, station, angle, time, use] = where(n);
        const b = button('', () => goToSite(n, 'list'));
        b.dataset.site = n;
        b.dataset.policy = sitePolicy(n);
        const status = siteGap(n)
          ? '缺 ' + siteGap(n) + ' 张'
          : rules[n].minimum
            ? '候选已齐'
            : rules[n].state;
        b.dataset.missing = String(!!siteGap(n));
        const content = node('div');
        content.append(
          node('b', n + 1 + '　' + room + ' · ' + station + ' · ' + angle),
          node(
            'small',
            time + ' · ' + use + ' · ' + status + (anchors.has(siteKey(n)) ? '' : ' · 未定位'),
          ),
        );
        if (rules[n].note) content.append(node('strong',rules[n].note));
        const candidates=siteAvailable(n);
        if (rules[n].minimum && candidates.length!==links[n].size)
          content.append(node('small','已排除受限候选 '+(links[n].size-candidates.length)+' 张'));
        b.append(content);
        if (candidates.length) {
          const thumb=img(candidates[0]);
          thumb.loading='lazy';
          b.append(thumb);
        }
        press(b, activeSite === n);
        return b;
      }),
    );
    drawSite();
    const near = $('siteNearby');
    near.replaceChildren();
    if (!valid) return;
    const loc = anchors.get(siteKey(activeSite));
    if (loc) {
      const distance = (n) => {
        const pt = anchors.get(siteKey(n));
        return Math.hypot((loc.x - pt.x) * blueprint.width, (loc.y - pt.y) * blueprint.height);
      };
      const neighbors = list
        .filter((n) => n !== activeSite && anchors.has(siteKey(n)))
        .sort((a, b) => distance(a) - distance(b))
        .slice(0, 4);
      if (neighbors.length) near.append(node('small', '相邻视角'));
      for (const n of neighbors)
        near.append(
          button(n + 1 + ' · ' + where(n)[1] + ' · ' + where(n)[3] + ' · ' + where(n)[4], () =>
            goToSite(n, 'list'),
          ),
        );
    }
  }
  function goToSite(n, origin) {
    if (!fresh() || !siteRows.includes(n)) return;
    if (current !== n) inspect(n);
    else {
      activeSite = n;
      siteGuide();
      siteRender();
    }
    const list = $('siteViews').querySelector('[aria-pressed=true]');
    const marker = $('sitePins').querySelector('[aria-pressed=true]');
    (origin === 'map' && marker ? marker : list)?.focus({ preventScroll: true });
    if (list) $('siteViews').scrollTop = list.offsetTop - 6;
  }
  $('siteViews').onkeydown=e=>{
    const list=onFloor(), at=list.indexOf(Number(e.target.closest('button')?.dataset.site));
    if(at<0)return;
    const next={ArrowUp:at-1,ArrowDown:at+1,Home:0,End:list.length-1}[e.key];
    if (next==null) return;
    e.preventDefault();
    e.stopPropagation();
    if(list[next]!=null) goToSite(list[next],'list');
  };
  $('siteNextGap').onclick=()=>{
    const list=onFloor(), start=list.indexOf(activeSite)+1;
    const next=[...list.slice(start),...list.slice(0,start)].find(n=>siteGap(n)>0);
    if(next!=null) goToSite(next,'list');
  };
  $('siteReset').onclick=()=>{
    siteState.value=siteRoom.value=period.value=useCase.value='';
    floor.onchange();
  };
  floor.onchange = useCase.onchange = siteRoom.onchange = period.onchange = siteState.onchange = () => {
    ++siteTicket;
    $('sitePlan').value = '';
    const n = onFloor()[0];
    if (n == null) {
      activeSite = current = -1;
      ++searchTicket;
      moving=false;
      heading.value='';
      $('briefChoose').hidden=true;
      $('briefPhotos').replaceChildren();
      refreshRules();
      siteNote('保留当前楼层。清除本层筛选可查看其他视角。');
    } else goToSite(n, 'list');
  };
  $('siteLoadPlan').onclick = () => $('sitePlan').click();
  $('sitePlan').onchange = async (e) => {
    const file = e.target.files[0],
      ticket = ++siteTicket,
      level = floor.value;
    e.target.value = '';
    if (!file) return;
    if (file.size > 12 * 1024 * 1024 || !['image/jpeg', 'image/png', 'image/webp'].includes(file.type))
      return siteNote('请选择 12 MB 以内的 PNG、JPEG 或 WebP。');
    let plan;
    try {
      plan = await createImageBitmap(file);
      if (ticket !== siteTicket || !fresh() || floor.value !== level) return;
      if (
        plan.width * plan.height > 32000000 ||
        Math.max(plan.width / plan.height, plan.height / plan.width) > 5
      )
        return siteNote('图片过大或过窄，保留原布局。');
      const keys = siteRows.filter((n) => where(n)[0] === level).map(siteKey);
      if (
        keys.some((k) => anchors.has(k)) &&
        !confirm('更换平面图将清除此楼层的机位坐标，保留清单与照片关联。确认更换？')
      )
        return siteNote('已保留原平面图与机位。');
      for (const k of keys) anchors.delete(k);
      anchorHistory.length = 0;
      maps.get(level)?.close();
      maps.set(level, plan);
      plan = null;
      siteGuide();
      siteRender();
      siteNote('已载入本层平面图，请确认图纸上方对应的方向。');
    } catch {
      if (ticket === siteTicket) siteNote('无法读取平面图，保留原布局。');
    } finally {
      plan?.close();
    }
  };
  function saveSite() {
    if (!fresh() || activeSite < 0) return;
    if (!heading.checkValidity() || !heading.value) {
      siteNote('请输入 0–359° 的整数朝向，再放置机位。');
      heading.focus();
      return;
    }
    const key = siteKey(activeSite);
    anchorHistory.push({ key, n: activeSite, previous: anchors.get(key) });
    if (anchorHistory.length > 128) anchorHistory.shift();
    anchors.set(key, { x: cursor[0], y: cursor[1], bearing: heading.valueAsNumber });
    moving = false;
    siteRender();
    siteNote(
      '已定位第 ' +
        (activeSite + 1) +
        ' 行 · 朝向 ' +
        heading.value +
        '°。相同机位与朝向的其他时段共用坐标。',
    );
  }
  blueprint.onclick = (e) => {
    const rect = blueprint.getBoundingClientRect();
    cursor = [(e.clientX - rect.left) / rect.width, (e.clientY - rect.top) / rect.height];
    saveSite();
  };
  blueprint.onkeydown = (e) => {
    if (activeSite < 0) return;
    const delta = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] }[e.key];
    if (!delta && e.key !== 'Enter') return;
    e.preventDefault();
    e.stopPropagation();
    if (!delta) return saveSite();
    moving = true;
    cursor = cursor.map((x, k) => Math.max(0, Math.min(1, x + delta[k] * (e.shiftKey ? 0.05 : 0.01))));
    drawSite();
    siteNote('待放置 · ' + cursor.map((x) => Math.round(x * 100) + '%').join(' / ') + ' · 回车确认');
  };
  $('sitePlace').onclick = saveSite;
  $('siteUndo').onclick = () => {
    const last = anchorHistory.pop();
    if (!last) return;
    if (last.previous) anchors.set(last.key, last.previous);
    else anchors.delete(last.key);
    revealSite(last.n);
    goToSite(last.n, 'list');
    siteNote('已撤销上一次机位调整。');
  };
  $('siteAssign').onclick = () => {
    if (activeSite < 0) return;
    inspect(activeSite);
    $('briefChoose').scrollIntoView({ block: 'start' });
    $('briefQuery').focus({ preventScroll: true });
  };
  $('siteShare').onclick = () => {
    if (!fresh() || !onFloor().length) return;
    download(
      {
        schema: 'pixcull.space-counts.v1',
        rows: onFloor().map((n) => ({
          line: rules[n].sourceLine,
          state: rules[n].state,
          minimum: rules[n].minimum,
          linked: links[n].size,
          eligible:siteAvailable(n).length,
          missing: siteGap(n),
        })),
      },
      'PixCull-Space-Counts',
    );
  };
  // Check each line independently. Shared photos and the requested total are
  // reconciled only by the server preview, never by this navigation aid.
  function reviewGaps() {
    const panel = $('briefReview'), next = $('briefNextGap');
    panel.hidden = !rules.length;
    const clarify = $('briefClarify');
    clarify.hidden = !rules.some(rule => rule.unclear);
    const cards = $('briefRows').children;
    if (!rules.length) {
      next.disabled = true;
      text('briefReviewCount', '');
      text('briefReviewHint', '');
      return [];
    }
    const linked = new Set();
    for (const ids of links) for (const id of ids) linked.add(id);
    const restricted = limitations(-1, linked);
    const gaps = [], counts = new Map();
    rules.forEach((rule, i) => {
      const ids = links[i];
      let reason = '', detail = '', available = null;
      if (rule.unclear) reason = '需澄清';
      else if (rule.forbidden && !ids.size) reason = '禁发未关联';
      else if (!rule.optional && !rule.forbidden) {
        available = 0;
        for (const id of ids) if (!restricted.has(id)) available++;
        if ([...pins[i]].some((id) => restricted.has(id))) reason = '指定片受限';
        else if (available < rule.minimum) {
          reason = '必交不足';
          detail = '缺 ' + (rule.minimum - available) + ' 张';
        }
      }
      const card = cards[i];
      if (card) {
        if (reason) card.dataset.gap = detail || reason;
        else delete card.dataset.gap;
        const progress = rule.unclear ? '请改写' : available === null
          ? '关联 ' + ids.size + ' 张'
          : '可用 ' + available + ' / ' + rule.minimum + ' 张';
        const held = available !== null ? ids.size - available : 0;
        const pinsLabel = pins[i]?.size ? '指定 ' + pins[i].size + ' 张' : '';
        const line = card.lastElementChild;
        line.textContent = [when(rule), progress, held ? held + ' 张受限' : '', pinsLabel]
          .filter(Boolean).join(' · ');
        if (detail || reason === '指定片受限')
          line.append(node('strong', detail || reason, 'briefGap'));
      }
      if (reason) {
        gaps.push(i);
        counts.set(reason, (counts.get(reason) || 0) + 1);
      }
    });
    text('briefReviewCount', gaps.length ? gaps.length + ' / ' + rules.length + ' 项待核对' : '逐行检查未发现缺口');
    text('briefReviewHint', gaps.length
      ? [...counts].map(([reason, n]) => reason + ' ' + n).join(' · ')
      : '单项数量已满足。请预览方案，检查照片复用与总张数。');
    const count = counts.get('需澄清') || 0;
    clarify.textContent = count > 1 ? '下一条待澄清原文 · ' + count : '定位待澄清原文';
    next.disabled = !gaps.length;
    return gaps;
  }
  $('briefClarify').onclick = () => {
    if (!fresh() || !rules.length) return;
    const after = rules.findIndex((rule, i) => rule.unclear && i > current);
    const i = after < 0 ? rules.findIndex(rule => rule.unclear) : after;
    if (i < 0) return;
    inspect(i);
    locate(i);
    status('第 ' + (rules[i].sourceLine || i + 1) + ' 行 · ' + rules[i].issue);
  };
  $('briefNextGap').onclick = () => {
    const gaps = reviewGaps();
    if (!gaps.length) return;
    const i = gaps.find((index) => index > current) ?? gaps[0];
    inspect(i);
    const card = $('briefRows').children[i];
    card.focus({ preventScroll: true });
    card.scrollIntoView({ block: 'nearest' });
  };
  function refreshRules() {
    productWall();
    siteRender();
    const root = $('briefRows');
    while (root.childElementCount > rules.length) root.lastElementChild.remove();
    rules.forEach((r, i) => {
      let b = root.children[i];
      if (!b) {
        b = button('', () => inspect(i));
        b.setAttribute('aria-controls', 'briefChoose');
        root.append(b);
      }
      const info = node('span', null, 'briefMeta');
      info.append(node('small', rowLabel(r)), node('small', '第 ' + (r.sourceLine || i + 1) + ' 行'));
      b.replaceChildren(
        info,
        node('b', r.unclear ? r.raw.trim() : r.label),
        node('span'),
      );
      b.dataset.kind = r.unclear ? 'issue' : r.forbidden ? 'ban' : r.optional ? 'optional' : 'required';
      b.title = r.issue || r.note || r.raw;
      press(b, i === current);
    });
    reviewGaps();
  }
  let priorLinks = new Map(),
    template = 'blank';
  function rememberLinks() {
    if (!rules.length) return;
    priorLinks = new Map();
    rules.forEach((r, i) => {
      priorLinks.set(
        r.raw,
        priorLinks.has(r.raw) ? null : { indices: [...links[i]], pins: [...pins[i]] },
      );
    });
  }
  function clear(keepLinks = false) {
    siteClear();
    invalidateSlate(true);
    if (keepLinks) rememberLinks();
    else priorLinks.clear();
    ++searchTicket;
    $('briefText').hidden = false;
    $('briefShow').hidden = true;
    rules = [];
    links = [];
    pins = [];
    matches = [];
    current = -1;
    previousLinks = null;
    hitMap.clear();
    blocked.clear();
    $('briefChoose').hidden = true;
    $('briefPhotos').replaceChildren();
    refreshRules();
    resetPlan();
  }
  const facetLabels = {
    all: '全部',
    full: '全词',
    part: '部分',
    clock: '仅时间',
    chosen: '已关联',
    blocked: '受限',
  };
  let facet = 'all',
    hitMap = new Map(),
    previousLinks = null,
    blocked = new Map();
  const normalizeText = (s) => s.normalize('NFKC').toLowerCase();
  const category = (why) => (!why ? 'other' : why.allTerms ? 'full' : why.matched ? 'part' : 'clock');
  const filters = $('briefFacets');
  for (const [key, label] of Object.entries(facetLabels)) {
    const option = button('', () => {
      facet = key;
      drawPhotos();
    });
    option.dataset.filter = key;
    option.setAttribute('aria-controls', 'briefPhotos');
    option.append(node('span', label), node('b', '0'));
    filters.append(option);
  }
  function limitations(except = current, subset = null) {
    const issues = new Map();
    const excluded = new Set(lines('clientDrop'));
    for (const i of job.missing || []) issues.set(i, '原片缺失');
    for (const i of subset || job.rows.keys()) {
      const r = job.rows[i];
      if (!r) {
        issues.set(i, '原片缺失');
        continue;
      }
      if (r.darkFrame) issues.set(i, '暗场校准帧');
      else if (r.metrics?.error) issues.set(i, '检测不可读');
      else if (r.manual === 'cull') issues.set(i, '人工淘汰');
      if (excluded.has(r.name)) issues.set(i, '客户取消');
    }
    rules.forEach((rule, j) => {
      if (rule.forbidden && j !== except) for (const i of links[j]) issues.set(i, '清单禁发');
    });
    return issues;
  }
  function recallHint() {
    const n = $('briefPhotos').dataset.count || 0;
    const hint =
      recallState === 'pending'
        ? '正在查找线索，可先手动选片'
        : recallState === 'failed'
          ? '暂时无法加载线索，可手动关联或重试'
          : matches.length
            ? matches.length + ' 条文字、关联或时间线索，人物需看图确认'
            : '没有匹配线索，可查看全部原片并手动关联';
    text('briefHint', n + ' 张符合筛选 · ' + hint + '。');
    $('briefRecallAction').hidden = !['failed', 'deferred'].includes(recallState);
    text('briefRecallAction', recallState === 'failed' ? '重试线索' : '按线索排序');
  }
  function refreshPinChoice() {
    const id = Number($('briefPinChoice').value),
      fixed = pins[current];
    const selected = fixed.has(id);
    const other = pins.findIndex((group, index) => index !== current && group.has(id));
    const message = selected
      ? '已指定给本项。取消指定后仍保留原有关联。'
      : !links[current].size
        ? '先在下方关联照片，再指定必须用于这一项的原片。'
        : other !== -1
          ? '已指定给第 ' + rules[other].sourceLine + ' 行，请先在那里取消指定。'
          : blocked.get(id)
            ? '此片' + blocked.get(id) + '，暂不能指定。'
            : fixed.size >= rules[current].minimum
              ? '本项已指定足够的照片，请先取消一张。'
              : '指定的原片必须交付，且只能计入本项。';
    text('briefPinHelp', message);
    text('briefPin', selected ? '取消指定' : '指定此片');
    $('briefPin').disabled =
      !selected &&
      (!links[current].size || other !== -1 || blocked.has(id) || fixed.size >= rules[current].minimum);
  }
  function renderPins() {
    const panel = $('briefPins'),
      ids = links[current],
      fixed = pins[current];
    panel.hidden = rules[current].minimum === 0;
    if (panel.hidden) return;
    text('briefPinCount', fixed.size + ' / ' + rules[current].minimum);
    if (!panel.open) return;
    const select = $('briefPinChoice'),
      old = select.value;
    const options = [...ids].map(
      (i) => new Option((fixed.has(i) ? '已指定 · ' : '') + job.rows[i].name, String(i)),
    );
    select.replaceChildren(...(options.length ? options : [new Option('尚未关联照片', '')]));
    select.disabled = !ids.size;
    if (old !== '' && ids.has(+old)) select.value = old;
    refreshPinChoice();
  }
  $('briefPins').ontoggle = () => {
    if (current >= 0 && $('briefPins').open) renderPins();
  };
  $('briefPinChoice').onchange = refreshPinChoice;
  $('briefPin').onclick = () => {
    const id = +$('briefPinChoice').value;
    if (!links[current].has(id) || $('briefPin').disabled) return;
    rememberChange();
    const fixed = pins[current];
    if (fixed.has(id)) fixed.delete(id);
    else fixed.add(id);
    refreshRules();
    updateLinkState();
    const b = $('briefPhotos').querySelector('[data-photo="' + id + '"]');
    if (b) describe(b, id);
    resetPlan();
  };
  function updateLinkState() {
    const ids = links[current];
    if (!ids) return;
    $('briefReset').disabled = ids.size === pins[current].size;
    $('briefLinkUndo').disabled = !previousLinks;
    renderPins();
    const count = [...ids].filter((i) => blocked.has(i)).length;
    const message = $('briefBlocked');
    message.hidden = !count || rules[current].forbidden;
    message.textContent = message.hidden
      ? ''
      : count + ' 张已关联照片受限，不能计入交付。请选择「受限」查看原因。';
  }
  function counts() {
    const tally = { all: 0, full: 0, part: 0, clock: 0, chosen: 0, blocked: 0 };
    const query = normalizeText($('briefQuery').value.trim());
    const ids = links[current],
      out = [];
    for (const [i, r] of job.rows.entries()) {
      if (query && !normalizeText([r.name, r.tag, r.label].join(' ')).includes(query)) continue;
      const kind = category(hitMap.get(i));
      tally.all++;
      if (kind !== 'other') tally[kind]++;
      if (ids.has(i)) tally.chosen++;
      if (blocked.has(i)) tally.blocked++;
      if (
        facet === 'all' ||
        facet === kind ||
        (facet === 'chosen' && ids.has(i)) ||
        (facet === 'blocked' && blocked.has(i))
      )
        out.push(i);
    }
    for (const b of filters.children) {
      const key = b.dataset.filter;
      press(b, key === facet);
      b.lastElementChild.textContent = String(tally[key]);
      b.disabled =
        ['full', 'part', 'clock'].includes(key) && ['failed', 'pending'].includes(recallState);
    }
    $('briefPhotos').dataset.count = out.length;
    updateLinkState();
    recallHint();
    return out;
  }
  function describe(b, i) {
    const why = hitMap.get(i),
      warning = blocked.get(i),
      kind = category(why);
    const evidence = [];
    if (why) {
      if (why.text.length) evidence.push('文字 ' + why.text.join('、'));
      if (why.linked.length) evidence.push('来自关联 ' + why.linked.join('、'));
      if (rules[current].window)
        evidence.push(!why.clock ? '缺少时间' : why.clock + (why.time ? ' 时段内' : ' 时段外'));
    }
    const status =
      warning || { full: '全词匹配', part: '部分匹配', clock: '仅时间匹配', other: '手动核对' }[kind];
    const caption = b.querySelector('.briefSignal');
    caption.textContent =
      (pins[current].has(i) ? '已指定 · ' : links[current].has(i) ? '已关联 · ' : '') + status;
    caption.dataset.kind = warning ? 'blocked' : kind;
    const note = b.querySelector('.briefReason');
    note.textContent = evidence.join('\n');
    note.hidden = !evidence.length;
    b.title = [job.rows[i].name, status, ...evidence].join('\n');
    press(b, links[current].has(i));
  }
  function rememberChange() {
    previousLinks = { links: new Set(links[current]), pins: new Set(pins[current]) };
  }
  function drawPhotos() {
    const root = $('briefPhotos'),
      ids = links[current];
    if (!ids) return;
    blocked = limitations();
    if (recallState === 'deferred') recallState = '';
    const visible = new Set(counts());
    const order = [...new Set([...ids, ...hitMap.keys(), ...visible])].filter((i) => visible.has(i));
    root.replaceChildren();
    root.scrollTop = 0;
    $('briefEmpty').hidden = !!order.length;
    if (!order.length)
      text(
        'briefEmptyHint',
        facet === 'chosen' ? '此项还没有符合筛选的关联照片。' : '当前筛选没有照片。',
      );
    let offset = 0;
    const more = button('显示更多原片', next);
    function next() {
      more.remove();
      for (const i of order.slice(offset, offset + 24)) {
        const b = button('', () => {
          if (pins[current].has(i)) {
            $('briefPins').open = true;
            renderPins();
            $('briefPinChoice').value = String(i);
            refreshPinChoice();
            $('briefPin').focus();
            return status('请先取消指定，再移除关联。');
          }
          if (!ids.has(i) && !allowProductReuse(current,[i])) return;
          rememberChange();
          if (ids.has(i)) ids.delete(i);
          else ids.add(i);
          refreshRules();
          resetPlan();
          if (facet === 'chosen') {
            const pos = [...root.children].indexOf(b);
            drawPhotos();
            (root.children[Math.min(pos, root.childElementCount - 1)] || $('briefShowAll')).focus();
          } else {
            describe(b, i);
            counts();
          }
        });
        b.dataset.photo = i;
        if (rules.some(isShot)) {
          b.draggable=true;
          b.ondragstart=e=>{
            dragged=i;
            e.dataTransfer.setData('text/plain', 'PixCull #' + (i+1));
            e.dataTransfer.effectAllowed='copy';
          };
          b.ondragend=()=>{
            dragged=null;
            for(const target of wall.querySelectorAll('.dropTarget')) target.classList.remove('dropTarget');
          };
        }
        b.append(
          img(i),
          node('span', job.rows[i].name),
          node('small', null, 'briefSignal'),
          node('small', null, 'briefReason'),
        );
        describe(b, i);
        root.append(b);
      }
      offset += 24;
      if (offset < order.length) root.append(more);
    }
    next();
  }
  $('briefShowAll').onclick = () => {
    facet = 'all';
    $('briefQuery').value = '';
    drawPhotos();
    $('briefQuery').focus();
  };
  async function lookup(i) {
    const turn = ++searchTicket;
    const start = performance.now();
    recallState = 'pending';
    counts();
    try {
      const result = await api('briefRecall', {
        text: $('briefText').value,
        item: i,
        links: links.map((group) => [...group]),
      });
      if (turn !== searchTicket || !fresh() || i !== current) return;
      matches = result.hits;
      hitMap = new Map(matches.map((h) => [h.i, h]));
      const panel = $('briefPhotos');
      // A late lookup may annotate existing cards but must not move the pointer target.
      const engaged =
        performance.now() - start > 180 ||
        panel.matches(':hover,:focus-within') ||
        panel.scrollTop ||
        $('briefQuery').value ||
        links[i].size ||
        facet !== 'all';
      recallState = matches.length && engaged ? 'deferred' : '';
      if (matches.length && !engaged) drawPhotos();
      else {
        for (const b of panel.querySelectorAll('button[data-photo]')) describe(b, +b.dataset.photo);
        counts();
      }
    } catch {
      if (turn !== searchTicket || !fresh()) return;
      recallState = 'failed';
      counts();
    }
  }
  $('briefRecallAction').onclick = () => {
    if (!fresh() || current < 0) return;
    if (recallState === 'failed') return lookup(current);
    if (recallState === 'deferred') {
      drawPhotos();
      $('briefPhotos').scrollTop = 0;
      ($('briefPhotos').querySelector('button') || $('briefQuery')).focus();
    }
  };
  function locate(i) {
    const box = $('briefText');
    box.hidden = false;
    $('briefShow').hidden = true;
    const row = (rules[i].sourceLine || i + 1) - 1;
    const lines = box.value.split('\n');
    const start = lines.slice(0, row).reduce((sum, line) => sum + line.length + 1, 0);
    box.focus();
    box.setSelectionRange(start, start + (lines[row]?.length || 0));
    box.scrollIntoView({ block: 'center' });
  }
  $('briefJump').onclick = () => locate(current);
  function inspect(i) {
    resetSegment();
    releaseSlate();
    code.value='';
    dragged=null;
    current = i;
    revealSite(i);
    first.value=last.value=$('productPhoto').value=String(active+1);
    $('briefPins').open = false;
    $('briefPinChoice').replaceChildren();
    previousLinks = null;
    hitMap.clear();
    facet = 'all';
    matches = [];
    refreshRules();
    $('briefChoose').hidden = false;
    const rule = rules[i];
    text(
      'briefLine',
      ['第 ' + (rule.sourceLine || i + 1) + ' 行原文', rowLabel(rule), when(rule)]
        .filter(Boolean)
        .join(' · '),
    );
    text(
      'briefSource',
      rule.kind ? [rule.state, rule.label, rule.note].filter(Boolean).join(' · ') : rule.raw,
    );
    $('briefAssign').hidden = rule.unclear;
    $('briefIssue').hidden = !rule.unclear;
    text('briefIssue', rule.issue || '');
    if (rule.unclear) {
      ++searchTicket;
      $('briefPhotos').replaceChildren();
      return;
    }
    $('briefQuery').value = '';
    // Manual assignment must still work while recall is unavailable or slow.
    recallState = 'pending';
    drawPhotos();
    $('briefPhotos').scrollTop = 0;
    void lookup(i);
  }
  function load(items) {
    $('briefText').hidden = items.some((i) => i.kind);
    $('briefShow').hidden = !$('briefText').hidden;
    siteClear();
    rules = items;
    siteSetup();
    links = items.map((r) => new Set(r.indices || []));
    if (siteRows.length) countSiteCandidates();
    pins = items.map((r) => new Set(r.pins || []));
    resetPlan();
    priorLinks.clear();
    return inspect(
      Math.max(
        0,
        items.findIndex((r) => r.unclear),
      ),
    );
  }
  $('openBrief').onclick = () =>
    safe(async () => {
      if (!job || saving || job.task) throw Error('请先打开项目并等待当前任务完成');
      base = job.id + ':' + job.revision;
      clear();
      const saved = job.brief;
      $('briefType').value = template = 'blank';
      const source = [];
      saved?.brief.items.forEach((r, i) => {
        source[(r.sourceLine || i + 1) - 1] = r.raw;
      });
      $('briefText').value = source.join('\n');
      $('clientKeep').value = (saved?.brief.confirmed || []).map((i) => job.rows[i].name).join('\n');
      $('clientDrop').value = (saved?.brief.cancelled || []).map((i) => job.rows[i].name).join('\n');
      $('briefLimit').max = job.total;
      $('briefLimit').value = saved?.brief.limit || Math.min(9, job.total);
      $('briefRemove').hidden = !saved;
      $('briefResume').hidden = !saved || saved.revision !== job.revision;
      sheet.showModal();
      if (saved) {
        await load(saved.brief.items);
        showOrder(saved);
        $('briefResume').hidden = saved.revision !== job.revision;
        if (fresh())
          status(
            saved.revision === job.revision ? '已有确认方案，可重新预览。' : '项目有变化，请重新核对。',
          );
      }
    });
  sheet.addEventListener('close', () => {
    base = null;
    clear();
    $('briefFile').value = '';
    $('shotFile').value = '';
    $('shotData').value = '';
    $('shotImport').open = false;
    resetImport();
  });
  $('briefType').onchange = () => {
    const type = $('briefType').value;
    if ($('briefText').value && !confirm('用模板替换当前草稿？已保存的清单会保留。')) {
      $('briefType').value = template;
      return;
    }
    template = type;
    $('briefText').value = templates[type];
    clear();
  };
  $('briefText').oninput = () => {
    $('briefType').value = template = 'blank';
    clear(true);
    if (priorLinks.size) status('请重新拆分。仅原文未变且不重复的行保留关联与指定。');
  };
  $('clientKeep').oninput = $('briefLimit').oninput = resetPlan;
  $('clientDrop').oninput = () => {
    resetPlan();
    siteRender();
    reviewGaps();
    if (current >= 0 && !rules[current]?.unclear) drawPhotos();
  };
  $('briefFile').onchange = () =>
    safe(async () => {
      const file = $('briefFile').files[0];
      if (!file) return;
      $('briefFile').value = '';
      const turn = ++epoch;
      if (file.size > 64000) return status('请使用 64 KB 以内的 UTF-8 纯文本，原稿已保留。');
      let data;
      try {
        data = new TextDecoder('utf-8', { fatal: true }).decode(await file.arrayBuffer());
      } catch {
        if (fresh() && turn === epoch) status('无法读取文件。请另存为 UTF-8 纯文本，原稿已保留。');
        return;
      }
      if (!fresh() || turn !== epoch) return;
      if (!data.trim() || /[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]/.test(data) || data.length > 16000)
        return status('清单为空、含控制字符或超过 16000 字，原稿已保留。');
      if ($('briefText').value && !confirm('用文件内容替换草稿和当前关联？已确认的方案仍会保留。'))
        return;
      $('briefType').value = template = 'blank';
      $('briefText').value = data;
      clear();
      status('已读取文件。请核对原文，再拆分要求。');
    });
  $('briefParse').onclick = () =>
    safe(async () => {
      const turn = ++epoch;
      rememberLinks();
      try {
        const result = await api('briefParse', { text: $('briefText').value });
        if (!fresh() || epoch !== turn) return;
        const counts = new Map();
        for (const r of result.items) counts.set(r.raw, (counts.get(r.raw) || 0) + 1);
        await load(
          result.items.map((r) => ({
            ...r,
            ...(!r.unclear && counts.get(r.raw) === 1 ? priorLinks.get(r.raw) : {}),
          })),
        );
        $('briefRows').scrollIntoView({ block: 'nearest' });
      } catch (error) {
        if (fresh() && turn === epoch) status(error.message);
      }
    });
  const shotSamples = {
    portrait:
      '角色,服装,景别,组合,用途,状态,张数,说明\n新娘,主纱,近景,单人,相册,必拍,1,\n双方父母,正装,全景,同框,家庭,备选,1,',
    product:
      'SKU,色号,规格,角度,渠道,状态,张数,说明\n001,03,M,正面,详情页,必拍,1,\n001,03,M,侧面,详情页,必拍,1,\n001,07,M,背面,详情页,暂缓,,缺样',
    space:
      '楼层,房间,机位,朝向,时段,用途,状态,张数,说明\n1F,会议室,01,东,白天,作品集,必拍,1,\n2F,会议室,01,东,日落,作品集,豁免,,暂未开放',
  };
  const data = $('shotData'),
    kind = $('shotKind'),
    use = $('shotUse'),
    result = $('shotResult'),
    mapping = $('shotMap');
  let importEpoch = 0;
  function resetImport() {
    ++importEpoch;
    use.disabled = true;
    use.onclick = null;
    result.replaceChildren();
    mapping.replaceChildren();
    $('shotPeople').replaceChildren();
    $('shotPeopleHint').hidden = kind.value !== 'portrait';
  }
  $('briefShow').onclick = () => {
    $('briefText').hidden = false;
    $('briefShow').hidden = true;
    $('briefText').focus();
  };
  data.oninput = kind.onchange = resetImport;
  $('shotExample').onclick = () => {
    if (data.value && !confirm('替换导入框中的内容？')) return;
    data.value = shotSamples[kind.value];
    resetImport();
  };
  $('shotEncoding').onchange = () => {
    resetImport();
    if ($('shotFile').files.length) $('shotFile').onchange();
  };
  $('shotFile').onchange = () =>
    safe(async () => {
      const file = $('shotFile').files[0];
      if (!file) return;
      resetImport();
      const turn = importEpoch;
      data.value = '';
      if (file.size > 256000) throw Error('表格太大，请按项目拆分');
      try {
        const bytes = await file.arrayBuffer();
        if (turn !== importEpoch) return;
        const decoded = new TextDecoder($('shotEncoding').value, { fatal: true }).decode(bytes);
        if (decoded.includes('\0')) throw Error();
        data.value = decoded;
      } catch {
        if (turn === importEpoch) result.textContent = '读取失败。请核对文件编码并重新检查。';
      }
    });
  $('shotPreview').onclick = () =>
    safe(async () => {
      const turn = ++importEpoch;
      use.disabled = true;
      result.replaceChildren();
      const map = Object.fromEntries(
        [...mapping.querySelectorAll('select')].map((s) => [s.dataset.target, s.value]),
      );
      const replacements = [...$('shotPeople').querySelectorAll('input')]
        .filter((entry) => !entry.disabled && entry.value.trim())
        .map((entry) => [entry.dataset.person, entry.value.trim()]);
      const res = await api('shotsPreview', { kind: kind.value, text: data.value, mapping: map, replacements });
      if (!fresh() || turn !== importEpoch) return;
      if (res.headers) {
        mapping.replaceChildren();
        res.targets.forEach((name, i) => {
          const lab = node('label', name + (i < res.required ? ' · 必填' : '')),
            sel = node('select');
          sel.append(new Option('不导入', ''), ...res.headers.map((h) => new Option(h, h)));
          sel.value = res.mapping[name];
          sel.dataset.target = name;
          sel.onchange = () => {
            ++importEpoch;
            use.disabled = true;
            $('shotPeople').replaceChildren();
            result.replaceChildren();
          };
          lab.append(sel);
          mapping.append(lab);
        });
        result.append(node('p', '请指定字段后再检查。未匹配的列不会导入。'));
        return;
      }
      const people = $('shotPeople');
      people.replaceChildren();
      if (res.people?.length) {
        people.append(node('b', res.people.length + ' 位 · 本次导入前核对'));
        for (const person of res.people) {
          const row = node('label', person.id + ' · 表格第 ' + person.lines.join('、') + ' 行');
          if (person.restricted) row.append(node('small', '含禁发要求，保留原任务。请另建替补任务。'));
          else {
            const entry = node('input');
            entry.placeholder = '替补代号（不换人留空）';
            entry.maxLength = 40;
            entry.dataset.person = person.id;
            entry.value = person.replacement || '';
            entry.oninput = () => {
              ++importEpoch;
              use.disabled = true;
              use.onclick = null;
              result.replaceChildren(node('p', '名单有变化，请重新检查字段与行号。'));
            };
            row.append(entry);
          }
          people.append(row);
        }
      }
      const minimum = res.items.reduce((n, r) => n + r.minimum, 0);
      result.append(
        node('p', res.items.length + ' 项 · 至少需要 ' + minimum + ' 张不同照片'),
        node(
          'small',
          Object.entries(res.mapping)
            .filter(([, v]) => v)
            .map(([k, v]) => (k === v ? k : v + ' → ' + k))
            .join('　'),
        ),
      );
      for (const item of res.items)
        result.append(
          node(
            'p',
            [item.state, item.label, item.minimum ? item.minimum + ' 张' : '', item.note]
              .filter(Boolean)
              .join('　'),
          ),
        );
      use.disabled = false;
      use.onclick = () =>
        safe(async () => {
          if (!fresh() || turn !== importEpoch) return;
          const old = $('briefText').value.trim();
          if (old && !rules.length) throw Error('请先拆分现有要求再追加，或清空下方文本');
          if (
            res.items.some((item) => rules.some((r) => r.kind === item.kind && r.label === item.label))
          )
            throw Error('当前清单已有相同镜头，请检查用途');
          const value = [old, ...res.items.map((r) => r.raw)].filter(Boolean).join('\n');
          const before = epoch,
            validated = await api('briefParse', { text: value });
          if (!fresh() || turn !== importEpoch || before !== epoch) return;
          const next = validated.items.map((r, i) => ({
            ...r,
            indices: [...(links[i] || [])],
            pins: [...(pins[i] || [])],
          }));
          $('briefText').value = value;
          $('shotImport').open = false;
          resetImport();
          data.value = '';
          await load(next);
          $('briefRows').scrollIntoView({ block: 'nearest' });
        });
    });
  $('briefQuery').oninput = drawPhotos;
  $('briefUse').onclick = () => {
    if (![...chosen].some((i) => !links[current].has(i))) return status('图库选区中没有新的照片。');
    if (!allowProductReuse(current,[...chosen].filter(i=>!links[current].has(i)))) return;
    rememberChange();
    for (const i of chosen) links[current].add(i);
    drawPhotos();
    refreshRules();
    resetPlan();
  };
  $('briefLinkUndo').onclick = () => {
    if (!previousLinks) return;
    links[current] = previousLinks.links;
    pins[current] = previousLinks.pins;
    if(previousLinks.also){
      const other=previousLinks.also;
      links[other.row]=other.links;
      pins[other.row]=other.pins;
    }
    previousLinks = null;
    drawPhotos();
    refreshRules();
    resetPlan();
    $('briefQuery').focus();
  };
  $('briefReset').onclick = () => {
    rememberChange();
    links[current] = new Set(pins[current]);
    drawPhotos();
    refreshRules();
    resetPlan();
  };
  function payload() {
    return {
      text: $('briefText').value,
      limit: $('briefLimit').valueAsNumber,
      links: links.map((s) => [...s]),
      pins: pins.map((group) => [...group]),
      confirmed: clientIndices('clientKeep'),
      cancelled: clientIndices('clientDrop'),
    };
  }
  function clientIndices(field) {
    const index = new Map(job.rows.map((r, i) => [r.name, i]));
    return lines(field).map((name) => {
      if (!index.has(name)) throw Error('项目中没有原片 ' + name);
      return index.get(name);
    });
  }
  function explainDraft(result) {
    const issue = result.conflict;
    if (!issue) return status(result.reason);
    status(
      issue.code === 'shortage'
        ? '尚缺可用照片，请调整关联。'
        : issue.code === 'timeout'
          ? '预览超时，可重试。'
          : issue.lines.length
            ? '请复核 ' + issue.lines.length + ' 项要求后重新预览。'
            : '请调整清单并重新预览。',
    );
    const panel = $('briefConflict'),
      actions = $('briefFixes');
    panel.dataset.reason = issue.code;
    text('briefConflictTitle', issue.code === 'timeout' ? '草稿已保留在当前窗口' : '需要调整清单');
    text('briefConflictReason', result.reason);
    text(
      'briefConflictFiles',
      issue.photos.length
        ? '相关照片（最多显示 12 张）　' + issue.photos.map((i) => job.rows[i].name).join('、')
        : '',
    );
    for (const line of issue.lines) {
      const i = rules.findIndex((r, j) => (r.sourceLine || j + 1) === line);
      if (i === -1) continue;
      actions.append(
        button('第 ' + line + ' 行 · ' + rules[i].label, () => {
          inspect(i);
          const card = $('briefRows').children[i];
          card.focus();
          card.scrollIntoView({ block: 'center' });
        }),
      );
    }
    if (['quota', 'locks', 'capacity', 'availability'].includes(issue.code)) {
      actions.append(
        button('检查目标张数', () => {
          $('briefLimit').focus();
          $('briefLimit').select();
        }),
      );
    }
    if (['locks', 'capacity', 'blocked'].includes(issue.code)) {
      actions.append(
        button('查看客户改选', () => {
          $('clientKeep').closest('details').open = true;
          $('clientKeep').focus();
        }),
      );
    }
    if (issue.code === 'timeout' || issue.code === 'solver') {
      actions.append(button('重试整组预览', () => propose()));
    }
    panel.hidden = false;
    panel.focus({ preventScroll: true });
    panel.scrollIntoView({ block: 'center' });
  }
  function totals(result) {
    const { required, pinned, tightLines, repeatedGroups } = result.summary;
    $('briefTotals').replaceChildren(
      ...[
        ['独立覆盖', required],
        ['指定必交', pinned.length],
        ['禁发', result.forbidden.length],
        ['同组多选', repeatedGroups],
      ].map(([name, n]) => {
        const item = node('div');
        item.append(node('small', name), node('b', String(n)));
        return item;
      }),
    );
    text(
      'briefTight',
      [
        tightLines.length ? '第 ' + tightLines.join('、') + ' 行没有多余候选。' : '',
        repeatedGroups ? '已有 ' + repeatedGroups + ' 组入选多张，请核对构图。' : '',
        ...pinned.map((i) => '指定交付 · ' + job.rows[i].name),
      ]
        .filter(Boolean)
        .join(' '),
    );
  }
  // A persisted render receipt recovers the output list, never the success of a past file check.
  let refreshReceipt = null;
  $('briefVerify').onclick = () => {
    if (fresh() && plan) openProof();
  };
  $('finished').addEventListener('close', () => {
    if (fresh() && plan) void refreshReceipt?.();
  });
  function proofTable(result, picked, blocked) {
    const table = $('briefTable'),
      confirmed = new Set(result.brief.confirmed),
      cancelled = new Set(result.brief.cancelled);
    function row(header, ...columns) {
      const line = node('div');
      line.setAttribute('role', 'row');
      for (const label of columns) {
        const cell = node('span', label);
        cell.setAttribute('role', header ? 'columnheader' : 'cell');
        line.append(cell);
      }
      return line;
    }
    table.replaceChildren(row(true, '原片', '入选', '客户确认', '成品'));
    const scope = [...new Set([...result.indices, ...result.previous, ...result.forbidden])];
    let cursor = 0,
      serial = 0,
      output = new Set(),
      proof = null;
    function evidence(name) {
      const record = proof?.get(name);
      if (record === 'cancelled') return '已取消';
      if (record) return ['rendered', 'identical', 'reviewed'].includes(record) ? '上次已核' : '需复核';
      return output.has(name) ? '曾输出 · 待核' : '未关联';
    }
    const more = button('显示更多核对项', showRows);
    function showRows() {
      more.remove();
      for (const i of scope.slice(cursor, cursor + 40)) {
        const name = job.rows[i].name;
        const line = row(
          false,
          name,
          blocked.has(i) ? '禁发' : picked.has(i) ? '保留' : '换出',
          confirmed.has(i) ? '已确认' : cancelled.has(i) ? '已取消' : '未记录',
          evidence(name),
        );
        line.dataset.frame = i;
        line.dataset.difference = String(!picked.has(i) && output.has(name));
        table.append(line);
      }
      cursor = Math.min(cursor + 40, scope.length);
      if (cursor < scope.length) table.append(more);
    }
    showRows();
    const refresh = async () => {
      const active = activeBatch(),
        stamp = ++serial;
      $('briefReceipt').hidden = !active;
      if (!active) return;
      const current = () =>
        fresh() && stamp === serial && plan === result && activeBatch()?.batch === active.batch;
      const latest =
        lastStudioOutput?.id === job.id &&
        lastStudioOutput.revision === job.revision &&
        lastStudioOutput.batch === active.batch
          ? lastStudioOutput
          : null;
      const variant = latest?.variant ?? 0;
      const side = active.sides[variant];
      const label = side === 65535 ? '原始尺寸' : side + ' px';
      output = new Set();
      proof = null;
      const updateCells = () => {
        const prior = new Set(scope);
        for (const [i, r] of job.rows.entries()) if (output.has(r.name) && !prior.has(i)) scope.push(i);
        if (cursor < scope.length && !more.isConnected) showRows();
        for (const line of table.querySelectorAll('[data-frame]')) {
          const i = +line.dataset.frame,
            name = job.rows[i].name;
          line.dataset.difference = String(!picked.has(i) && output.has(name));
          line.lastElementChild.textContent = evidence(name);
        }
      };
      updateCells();
      text('briefReceiptNote', '正在检查最近一批的输出记录…');
      try {
        const saved = await api('restoreExport', { batch: active.batch, variant });
        if (!current()) return;
        output = new Set(Object.keys(saved.mapping));
        if (
          latest &&
          checkedStudioOutput?.output === latest &&
          checkedStudioOutput.revision === checkRevision &&
          saved.directory === latest.directory &&
          saved.originals === latest.originals
        )
          proof = checkedStudioOutput.results;
        updateCells();
        const different =
          output.size !== picked.size || result.indices.some((i) => !output.has(job.rows[i].name));
        text(
          'briefReceiptNote',
          '最近输出 · ' +
            label +
            ' · ' +
            (different
              ? '与本次入选不同，请复核差异。'
              : proof
                ? '显示上次核对记录，交付前请重新检查。'
                : '只恢复输出清单，请重新核对文件。'),
        );
      } catch (error) {
        if (current()) text('briefReceiptNote', '无法恢复输出记录。' + error.message);
      }
    };
    refreshReceipt = refresh;
    void refresh();
  }
  function display(result) {
    plan = result;
    totals(result);
    const picked = new Set(result.indices),
      blocked = new Set(result.forbidden);
    $('briefLedger').replaceChildren();
    let n = 0;
    for (const [i, r] of result.brief.items.entries()) {
      const ids = r.optional
        ? r.indices.filter((i) => picked.has(i))
        : r.forbidden
          ? r.indices
          : result.coverage[n++];
      const line = node('div', null, 'briefProof');
      line.append(
        button('第 ' + (r.sourceLine || i + 1) + ' 行', () => locate(i)),
        node(
          'p',
          (r.optional ? r.state : r.forbidden ? '不交付' : '已覆盖') +
            ' · ' +
            (r.kind ? [r.label, r.note].filter(Boolean).join(' · ') : r.raw) +
            '　' +
            ids.map((i) => job.rows[i].name).join('、'),
        ),
      );
      $('briefLedger').append(line);
    }
    proofTable(result, picked, blocked);
    const confirmed = new Set(result.brief.confirmed);
    const options = (target, ids) =>
      $(target).replaceChildren(...ids.map((i) => new Option(job.rows[i].name, String(i))));
    options(
      'briefOut',
      (result.swap ? [result.swap[0]] : result.indices).filter(
        (i) => !confirmed.has(i) && !result.summary.pinned.includes(i) && job.rows[i].manual !== 'keep',
      ),
    );
    options(
      'briefIn',
      result.swap
        ? [result.swap[1]]
        : [...job.rows.keys()].filter(
            (i) =>
              !picked.has(i) &&
              !blocked.has(i) &&
              job.rows[i].manual !== 'cull' &&
              !job.rows[i].metrics?.error &&
              !job.missing?.includes(i),
          ),
    );
    $('briefSwap').disabled = !$('briefOut').value || !$('briefIn').value;
    const photo = (i, title) => {
      const fig = node('figure'),
        caption = node('figcaption'),
        name = job.rows[i].name;
      fig.title = name;
      caption.setAttribute('aria-label', title + ' · ' + name);
      if (title === '移出' || title === '换入') caption.textContent = title + ' · ' + name;
      else {
        const short = name
          .split('/')
          .at(-1)
          .replace(/\.[^.]+$/, '');
        caption.append(node('small', title), node('span', short || name));
      }
      fig.append(img(i), caption);
      return fig;
    };
    $('briefCompare').replaceChildren(
      ...(result.swap || []).map((i, n) => photo(i, n ? '换入' : '移出')),
    );
    const delta = result.delta;
    const difference = (n) => (n > 0 ? '+' + n : String(n));
    $('briefDelta').hidden = !delta;
    $('briefSwapUndo').hidden = !delta;
    $('briefSwap').hidden = !!delta;
    $('briefOut').disabled = $('briefIn').disabled = !!delta;
    if (delta) {
      text(
        'briefDelta',
        [
          delta.lines.length ? '第 ' + delta.lines.join('、') + ' 行改用其他照片' : '各项关联照片未变',
          '独立覆盖 ' + result.summary.required + ' 张',
          '同组多选 ' + difference(delta.repeatedGroups) + ' 组',
          delta.score === null ? '未检测评分' : '换入片评分变化 ' + difference(delta.score),
        ].join(' · '),
      );
    }
    const cards = $('briefCards'),
      pages = Math.ceil(result.indices.length / 9);
    let page = 0;
    function draw() {
      cards.replaceChildren();
      for (const i of result.indices.slice(page * 9, page * 9 + 9))
        cards.append(
          photo(
            i,
            result.summary.pinned.includes(i)
              ? '指定'
              : job.rows[i].manual === 'keep'
                ? '已锁定'
                : '入选',
          ),
        );
      $('briefPages').hidden = pages <= 1;
      text('briefPage', page + 1 + ' / ' + pages);
      $('briefPrev').disabled = page === 0;
      $('briefNext').disabled = page === pages - 1;
    }
    const flip = (offset) => {
      page += offset;
      draw();
      const forward = $('briefNext'),
        back = $('briefPrev');
      if (forward.disabled) back.focus({ preventScroll: true });
      if (back.disabled) forward.focus({ preventScroll: true });
      cards.scrollIntoView({ block: 'nearest' });
    };
    $('briefPrev').onclick = () => flip(-1);
    $('briefNext').onclick = () => flip(1);
    const grid = $('briefGridView');
    grid.hidden = job.mode !== 'personal';
    const switchGrid = (on) => {
      $('briefDetails').hidden = on;
      press(grid, on);
      grid.textContent = on ? '返回逐项核对' : '九宫格简览';
    };
    switchGrid(false);
    grid.onclick = () => switchGrid(!$('briefDetails').hidden);
    draw();
    $('briefResult').hidden = false;
    $('briefApply').disabled = false;
    $('briefResume').hidden = !result.restored || !!result.swap;
    status(
      (result.restored && !result.swap ? '已复核原方案 · ' : '') +
        result.indices.length +
        ' 张入选 · ' +
        result.forbidden.length +
        ' 张禁发 · 待确认',
    );
    (result.swap ? $('briefCompare') : $('briefResult')).scrollIntoView({
      block: result.swap ? 'center' : 'start',
    });
  }
  async function propose(swap = null) {
    if (!fresh()) throw Error('项目已变化，请重新打开清单');
    resetPlan();
    const turn = epoch;
    status('正在复核独立覆盖和锁片…');
    try {
      const result = await api('briefPlan', { ...payload(), swap });
      if (turn !== epoch || !fresh()) return;
      if (!result.ready) return explainDraft(result);
      display(result);
    } catch (err) {
      if (turn === epoch) status(err.message);
    }
  }
  $('briefSwapUndo').onclick = () => safe(() => propose());
  $('briefPlan').onclick = () => safe(() => propose());
  $('briefSwap').onclick = () => safe(() => propose([+$('briefOut').value, +$('briefIn').value]));
  $('briefRemove').onclick = () =>
    safe(async () => {
      if (!confirm('移除已确认清单及禁发限制？可撤销。')) return;
      await mutate('briefRemove', { confirm: true });
      sheet.close();
    });
  $('briefApply').onclick = () =>
    safe(async () => {
      if (!fresh() || !plan) throw Error('请重新预览清单');
      if (
        !confirm('确认各项关联、禁发范围和 ' + plan.indices.length + ' 张入选照片？这一步不写出照片。')
      )
        return;
      await mutate('briefApply', { ...payload(), swap: plan.swap, token: plan.token, confirm: true });
      sheet.close();
      saveFeedback(job.brief?.brief.items.some(r => ['product','space'].includes(r.kind)) ? '已确认 · 重新打开清单可按用途输出' : '已确认拍摄清单 · 可撤销', 'ok');
    });
  $('briefResume').onclick = () =>
    safe(() => {
      if (!fresh() || job.brief?.revision !== job.revision) throw Error('清单已过期，请重新预览');
      if (spatial && !desk.hidden) {
        desk.open=true;
        $('orderAudience').focus();
        return;
      }
      sheet.close();
      if (detail) switchView(false);
      changeFilter('all');
      chosen = new Set(job.brief.indices);
      active = anchor = job.brief.indices[0];
      paint();
      reveal();
      inspectSelection();
      $('exportEdit').click();
    });
  function inspectSelection() {
    text('position', '交付选区 · ' + chosen.size + ' 张');
  }
})();

// Interpret bounded gestures independently of provider configuration. No audio result can click Confirm.
function studioPhrase(input) {
  const s = input
    .normalize('NFKC')
    .trim()
    .toLowerCase()
    .replace(/[。.!！?？]$/, '')
    .trim();
  if (!s || s.length > 360 || /[/\\@#<>_\x00-\x1f]|https?:|sk-|\.[a-z]{2,5}\b/.test(s)) return null;
  if (
    /^(?:先?别导出[, ]*检查漏片|do not export(?: yet)?[. ,]+check for missing photos|まだ書き出さずに不足を確認して)$/.test(
      s,
    )
  )
    return [
      ['不输出，打开成品核对', 'Check delivery without exporting', '書き出さずに納品確認'],
      () => $('finished').showModal(),
    ];
  if (/(?:暖|warmer|暖かく).*(?:肤色|skin tones)|肌の色.*暖かく/.test(s))
    throw Error('当前没有可靠的肤色保护蒙版，不能保证仅调整背景。请先建立局部蒙版。');
  if (!job) return null;
  if (/^(?:延后补拍提醒|补拍提醒延后(?:五|5)分钟|snooze (?:the )?reshoot reminder|再撮影の通知を5分後にして)$/.test(s))
    return fieldMonitor.deferPlan();
  const count = assistantCount(s);
  if (count !== null) return intent('挑 ' + count + ' 张');
  const frame = active,
    selection = [...chosen],
    current = job.rows[frame];
  const selectedPair = () => {
    if (selection.length !== 2 || selection.some((i) => !visible.includes(i)))
      throw Error('请明确选择两张可见照片。');
    return selection.slice().sort((a, b) => visible.indexOf(a) - visible.indexOf(b));
  };
  const ensure = () => {
    if (!current || !visible.includes(frame)) throw Error('请先定位一张可见照片。');
  };
  const preview = (patch) => {
    if (!detail) switchView(true);
    recipe = { ...recipe, ...patch };
    drawRecipe();
    previewEdit();
    if (matchMedia('(max-width:960px)').matches) $('work').classList.add('show');
  };
  if (/^(?:(?:看|请看)?下一张|next(?: photo| image| frame)?|次の写真(?:を見せて)?)$/.test(s)) {
    ensure();
    if (visible.indexOf(frame) === visible.length - 1) throw Error('已经是最后一张。');
    return fieldReview(['下一张', 'Next photo', '次の写真'], () => move(1));
  }
  if (/^(?:看?上一张|previous(?: photo| image| frame)?|前の写真(?:を見せて)?)$/.test(s)) {
    ensure();
    if (!visible.indexOf(frame)) throw Error('已经是第一张。');
    return fieldReview(['上一张', 'Previous photo', '前の写真'], () => move(-1));
  }
  if (/^(?:放大到原尺寸|原尺寸|zoom to (?:one to one|1 to 1|1:1)|等倍で見せて)$/.test(s)) {
    ensure();
    return fieldReview(['按原尺寸查看 · 1:1', 'Zoom to 1:1', '等倍表示'], () => {
      if (!detail) switchView(true);
      if (!stage.classList.contains('zoom')) zoom();
    });
  }
  if (/^(?:回到网格|网格视图|back to (?:the )?grid|一覧に戻って)$/.test(s))
    return fieldReview(['回到图库', 'Back to grid', '一覧に戻る'], () => switchView(false));
  if (/^(?:把这张改成待定|标记待定|mark this(?: one)? as may ?be|この写真を保留にして)$/.test(s)) {
    ensure();
    return [
      ['仅标待定 · ', 'Mark as maybe · ', '保留 · '].map((t) => t + current.name),
      () => mutate('manual', { indices: [frame], value: 'maybe', origin: 'human' }),
    ];
  }
  if (/待定|as maybe|保留に/.test(s)) throw Error('待定指令不明确，请手动确认当前照片。');
  if (
    /^(?:看看?这张的相似片|相似照片|show similar (?:shots|photos)(?: for this one)?|これに似た写真を見せて)$/.test(
      s,
    )
  ) {
    ensure();
    const g = job.groups?.findIndex((x) => x.kind === 'similar' && x.indices.includes(frame));
    if (g == null || g < 0)
      return [
        ['当前没有相似组 · 打开分组', 'No match · Review groups', 'グループを確認'],
        () => $('sets').click(),
      ];
    return [
      ['查看同组照片', 'Review similar photos', '類似写真を表示'],
      () => changeFilter('group:' + g),
    ];
  }
  if (
    /^(?:左右对比这两张|对比这两张|compare these two(?: side by side)?|この2枚を並べて比べて)$/.test(s)
  ) {
    const ids = selectedPair();
    return fieldReview(['并排比片 · 2 张', 'Compare 2 photos', '2枚を比較'], () => syncPair(ids));
  }
  if (/^(?:两张都留|keep both|両方とも残して)$/.test(s)) {
    const ids = selectedPair();
    return [
      ['保留两张 · 可撤销', 'Keep both · Undo available', '両方とも残す'],
      () => mutate('pair', { indices: ids, value: 'both', origin: 'human' }),
    ];
  }
  if (/^(?:锁定右边那张|lock the one on the right|右の写真を固定して)$/.test(s)) {
    if (!$('compare').open || pairIndices.length !== 2)
      throw Error('没有可确认的左右比片位置，请先打开两张比片。');
    const i = pairIndices[1];
    return [
      ['锁定右图 · ', 'Keep right · ', '右を固定 · '].map((t) => t + job.rows[i].name),
      () => mutate('manual', { indices: [i], value: 'keep', origin: 'human' }),
    ];
  }
  if (
    /^(?:(?:这张)?提亮半档(?:看看)?|preview half a stop brighter|この写真を半段明るくして見せて)$/.test(
      s,
    )
  ) {
    ensure();
    const base = (editDrafts.get(draftKey(frame))?.value || current.recipe)?.exposure || 0;
    if (base + 0.5 > 3) throw Error('增加半档将超过曝光范围。');
    return [
      ['预览 · 提亮半档', 'Preview +0.5 EV', '露光量 +0.5 EV'],
      () => preview({ exposure: base + 0.5 }),
    ];
  }
  if (
    /^(?:预览竖版(?:四比五|4:5)|preview a portrait (?:four by five|4\s*[:x×]\s*5) crop|縦の4対5でプレビューして)$/.test(
      s,
    )
  ) {
    ensure();
    if ((editDrafts.get(draftKey(frame))?.value || current.recipe)?.masks?.length)
      throw Error('已有蒙版，请手动确认裁切位置。');
    return [
      ['预览竖版裁切 · 4:5', 'Preview portrait crop · 4:5', '縦に切り抜く · 4:5'],
      () => preview({ aspect: '4:5' }),
    ];
  }
  if (
    /^(?:只同步白平衡到选中项|sync only white balance to the selection|選択中の写真にホワイトバランスだけ同期して)$/.test(
      s,
    )
  ) {
    ensure();
    if (!selection.includes(frame) || selection.length < 2)
      throw Error('先选定参考图和至少一张目标照片。');
    if (!detail || !['temperature', 'tint'].some((k) => k in recipe))
      throw Error('先在精修预览调整白平衡。');
    if (
      Object.keys({ ...current.recipe, ...recipe }).some(
        (k) =>
          !['temperature', 'tint'].includes(k) &&
          JSON.stringify(current.recipe?.[k]) !== JSON.stringify(recipe[k]),
      )
    )
      throw Error('参考图另有未应用的调整，请先保存。');
    return [
      ['仅同步白平衡 · 检查选区', 'Review white balance sync', 'ホワイトバランスのみ同期'],
      () => openSync(null, true),
    ];
  }
  if (
    /^(?:用\s*jpe?g\s*导出选中项|export selected photos as jpe?g|選択した写真をjpegで書き出して)$/.test(
      s,
    )
  ) {
    if (!selection.length) throw Error('请选择照片。');
    return [
      ['预览输出 · JPEG', 'Review JPEG export', 'JPEG 書き出し設定'],
      () => {
        $('format').value = 'JPEG';
        $('exportEdit').click();
      },
    ];
  }
  const edge = s.match(
    /^(?:长边(?:改成|设为)?|set (?:the )?long edge to |長辺を)(\d+|两千|two thousand)\s*(?:像素|pixels?|ピクセルにして|px)$/,
  );
  if (edge) return intent('导出 ' + (/^\d+$/.test(edge[1]) ? Number(edge[1]) : 2000) + ' px');
  if (/^(?:给预览版加水印|watermark the proofs|確認用の写真だけに透かしを入れて)$/.test(s)) {
    if (!selection.length) throw Error('请先选取样片。');
    return [
      ['打开样片水印设置 · 尚未写入', 'Review proof watermark', '確認用の透かしを設定'],
      () => {
        $('exportEdit').click();
        $('credit').focus();
      },
    ];
  }
  if (
    /^(?:你记住了哪些选片习惯|查看选片偏好|what selection preferences have you saved|私の選び方をどう記憶している)$/.test(
      s,
    )
  )
    return [['查看本项目偏好', 'Inspect preferences', '選択設定を確認'], () => $('tasteHub').click()];
  if (/^(?:打开拍摄清单|客户清单|open (?:the )?(?:brief|shot list)|撮影リストを開く)$/.test(s))
    return [['打开拍摄清单', 'Open shot list', '撮影リストを開く'], () => $('openBrief').click()];
  return null;
}
// Parse the complete token. Matching a tens or units suffix of a long number
// would silently turn "一百零二张" into a two-photo shortlist.
function normalizePhotoCounts(s) {
  if (
    /[0-9零〇一二三四五六七八九十百千万億亿两]\s+[0-9零〇一二三四五六七八九十百千万億亿两]+\s*[张枚]/.test(
      s,
    )
  )
    throw Error('数量中不能插入空格，请用完整数字，例如 120 张。');
  return s.replace(
    /([0-9零〇一二三四五六七八九十百千万億亿两]+)(?=\s*([张枚]))/g,
    (raw, token, unit) => {
      if (/^\d+$/.test(token)) return token;
      const invalid = () => {
        throw Error('无法确定照片数量，请改用完整数字，例如 120 张。');
      };
      const digits = '零一二三四五六七八九';
      const groups = token
        .replace(/两/g, '二')
        .replace(/〇/g, '零')
        .match(
          /^([一二三四五六七八九]?千)?(零?[一二三四五六七八九]?百)?(零?[一二三四五六七八九]?十)?(零?[一二三四五六七八九])?$/,
        );
      if (!groups) invalid();
      let value = 0,
        last = null;
      for (let i = 1; i <= 4; i++) {
        if (!groups[i]) continue;
        const place = 4 - i;
        const gap = last !== null && last - place > 1;
        const zero = groups[i].startsWith('零');
        if ((zero && !gap) || (unit === '张' && zero !== gap)) invalid();
        let digit = digits.indexOf(groups[i].replace(/^零/, '')[0]);
        if (digit < 0) {
          if (unit === '张' && !(place === 1 && last === null)) invalid();
          digit = 1;
        }
        value += digit * 10 ** place;
        last = place;
      }
      return String(value);
    },
  );
}
const smallCounts =
  'zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen'.split(
    ' ',
  );
const tensCounts = 'twenty thirty forty fifty sixty seventy eighty ninety'.split(' ');
function englishCount(raw) {
  if (/^\d+$/.test(raw)) return Number(raw);
  if (/^\d{1,3}(?:,\d{3})+$/.test(raw)) return Number(raw.replaceAll(',', ''));
  const words = raw.split(/[ -]/);
  let total = 0;
  for (const [unit, scale] of [
    ['thousand', 1000],
    ['hundred', 100],
  ]) {
    if (words[1] !== unit) continue;
    const coefficient = smallCounts.indexOf(words[0]);
    if (coefficient < 1 || coefficient > 9) return null;
    total += coefficient * scale;
    words.splice(0, 2);
  }
  if (!words.length) return total;
  if (total && words[0] === 'and') words.shift();
  const [a, b] = words;
  const digit = smallCounts.indexOf(a);
  if (words.length === 1 && digit >= 0 && (!total || digit)) return total + digit;
  const tens = tensCounts.indexOf(a);
  const ones = words.length === 1 ? 0 : smallCounts.indexOf(b);
  if (tens < 0 || words.length > 2 || ones < 0 || ones > 9 || (b && !ones)) return null;
  return total + (tens + 2) * 10 + ones;
}
// Preserve both sides. In a conversation the rejected number must match
// the preview that was actually interrupted, including after a failed retry.
function countRevision(s) {
  const en = s.match(/^([a-z0-9 ,\-]+?)[,.]?\s+not\s+([a-z0-9 ,\-]+)$/);
  if (en) {
    const from = englishCount(en[2]), to = englishCount(en[1]);
    if (from !== null && to !== null) return { from, to };
  }
  const normal = normalizePhotoCounts(s);
  const pair =
    normal.match(/^不是(\d+)\s*张[, ]*是(\d+)\s*张$/) ||
    normal.match(/^(?:挑选?|选出?|精选)\s*(\d+)\s*张[, ]*不对[, ]*改[成为]\s*(\d+)\s*张$/) ||
    normal.match(/^(\d+)\s*枚じゃなくて[、, ]*(\d+)\s*枚にして$/);
  return pair && { from: Number(pair[1]), to: Number(pair[2]) };
}

function assistantCount(s) {
  const correction = countRevision(s);
  if (correction) return correction.to;
  const english = s.match(/^(?:show me a shortlist of |pick |select )(.+?)(?: photos?)?$/);
  if (english) {
    const count = englishCount(english[1]);
    if (count !== null) return count;
    if (/\d\s*,\s*\d|\b(?:hundred|thousand|million)\b/.test(english[1]))
      throw Error('请给出一个明确的照片数量，例如 pick 120 photos。');
  }
  const normal = normalizePhotoCounts(s);
  const match = normal.match(/^(?:pick|select)[, ]*(\d+)\s*[张枚]$/);
  return match ? Number(match[1]) : null;
}

function countQuestion(raw) {
  if (!job || raw.length > 360 || $('compare').open) return null;
  const s = normalizePhotoCounts(
    raw
      .normalize('NFKC')
      .trim()
      .toLowerCase()
      .replace(/[。.!！?？]$/, '')
      .trim(),
  );
  const zh = s.match(/^(?:挑选?|选出?|精选)\s*(\d+)\s*张?\s*(?:或(?:者)?|还是)\s*(\d+)\s*张$/);
  const ja = s.match(/^(\d+)枚か(\d+)枚を選(?:ぶ|んで)$/);
  const en = s.match(/^(?:pick|select) ([a-z0-9 -]+) or ([a-z0-9 -]+?)(?: photos?)?$/);
  const pair = zh || ja || en;
  if (!pair) return null;
  const values = pair.slice(1).map(englishCount);
  if (values.some((v) => !Number.isInteger(v) || v < 1 || v > job.total) || values[0] === values[1])
    throw Error('请给出两个不同的数量，每个数量在 1 到 ' + job.total + ' 之间。');
  return {
    question: en
      ? 'How many photos should be shortlisted?'
      : ja
        ? '何枚選びますか？'
        : '这次希望精选多少张？',
    options: values.map((n) => ({
      label: en ? n + (n === 1 ? ' photo' : ' photos') : ja ? n + ' 枚' : n + ' 张',
      command: en ? 'pick ' + n + ' photos' : ja ? n + '枚を選ぶ' : '挑 ' + n + ' 张',
    })),
  };
}

function comparePhrase(input) {
  const s = input
    .normalize('NFKC')
    .trim()
    .toLowerCase()
    .replace(/[。.!！?？]$/, '');
  if (pairIndices.length !== 2) throw Error('请先用左右两张比片，再按位置下达指令。');
  const [left, right] = pairIndices;
  const paired = (side, readOnly = false) => ({
    ...frameTargets(
      [left, right],
      ['当前比片 · 按画面位置', 'Current comparison · By position', '比較中 · 表示位置'],
    ),
    pair: true,
    side,
    readOnly,
  });
  if (/^(?:两张都留|keep both|両方とも残して)$/.test(s))
    return [
      ['保留当前比片的两张 · 可撤销', 'Keep both visible frames', '両方とも残す'],
      () => pairDecision('both'),
      paired(null),
    ];
  const zh = s.match(/^(锁定|保留)?(左|右)(?:边|侧)?(?:这|那)?(?:一?张|图)$/);
  const en = s.match(/^(?:(lock|keep) )?(?:the one on the |the )?(left|right)(?: (?:photo|one))?$/);
  const ja = s.match(/^(左|右)の写真(を固定して|を残して)?$/);
  if (zh || en || ja) {
    const write = !!(zh?.[1] || en?.[1] || ja?.[2]);
    const side = ['左', 'left'].includes(zh?.[2] || en?.[2] || ja?.[1]) ? 0 : 1;
    const i = side ? right : left;
    const labels = side ? ['右图', 'Right', '右の写真'] : ['左图', 'Left', '左の写真'];
    const name = job.rows[i].name;
    return [
      labels.map(
        (label, lang) =>
          label + ' · ' + name + (write ? [' · 标为保留', ' · Mark as keep', ' · 残す'][lang] : ''),
      ),
      async () => {
        if (!write) return;
        await mutate('manual', { indices: [i], value: 'keep', origin: 'human' });
        $('compare').close();
      },
      paired(side, !write),
    ];
  }
  if (/^(?:一起放大看眼睛|zoom in on the eyes in both|両方の目元を拡大して)$/.test(s)) {
    const faces = pairIndices.map((i) => {
      const r = job.rows[i];
      return r.persons?.[r.subject ?? 0]?.box;
    });
    const available = faces.every((b) => b?.length === 4);
    return fieldReview(
      available
        ? ['各自对准参考人脸 · 1:1', 'Zoom to each face', '顔をそれぞれ拡大']
        : ['缺少可靠人脸框 · 手动对焦', 'No face anchor · Zoom manually', '顔未検出 · 手動で拡大'],
      () => {
        setPairZoom(true);
        if (!available) return;
        const anchor = JSON.stringify(pairIndices);
        all('#peers .pane').forEach((pane, n) => {
          const photo = pane.querySelector('img');
          photo
            .decode()
            .then(() => {
              if (!pairZoom || !$('compare').open || anchor !== JSON.stringify(pairIndices)) return;
              const [x1, y1, x2, y2] = faces[n];
              pane.scrollLeft = ((x1 + x2) / 2) * pane.scrollWidth - pane.clientWidth / 2;
              pane.scrollTop = (y1 + (y2 - y1) * 0.4) * pane.scrollHeight - pane.clientHeight / 2;
            })
            .catch(() => {});
        });
      },
      paired(null),
    );
  }
  if (/^(?:为什么推荐左边这张|why do you prefer the left one|左の写真を勧める理由は何)$/.test(s)) {
    const a = job.rows[left],
      b = job.rows[right];
    const scores = [a, b].map((r) => (r.score == null ? '—' : r.score.toFixed(3))).join(' / ');
    const labels = [a, b]
      .map((r) =>
        r.manual
          ? verdict[r.manual]
          : r.issues?.map((k) => names[k]).join('、') || (r.checks ? '未见已标风险' : '未测'),
      )
      .join(' / ');
    return [
      [
        '左右评分 ' + scores + ' · ' + labels + '。左图位置不代表优先。',
        'Left / right score ' + scores + ' · ' + labels,
        '左 / 右の評価 ' + scores + ' · ' + labels,
      ],
      () => {},
      paired(null, true),
    ];
  }
  if (
    /^(?:换成右边的会漏什么|what would we miss if we used the right one|右に替えたら何が抜ける)$/.test(s)
  ) {
    const approval = job.brief;
    if (
      !approval ||
      approval.revision !== job.revision ||
      !approval.indices.includes(left) ||
      approval.indices.includes(right)
    )
      throw Error('当前没有匹配的确认方案，请先关联原片和要求。');
    const proposed = new Set(approval.indices);
    proposed.delete(left);
    proposed.add(right);
    const missing = approval.brief.items
      .filter(
        (rule) => !rule.forbidden && rule.indices.filter((i) => proposed.has(i)).length < rule.minimum,
      )
      .map((rule) => rule.label);
    const risk =
      approval.forbidden.includes(right) ||
      job.rows[right].manual === 'cull' ||
      approval.brief.confirmed?.includes(left) ||
      job.rows[left].manual === 'keep';
    const note = risk
      ? '锁片或禁发冲突'
      : missing.length
        ? '可能漏交 ' + missing.join('、')
        : '未见单项缺口，仍要复核重复占用';
    return [
      [note + ' · 打开清单复核', 'Review constraints · ' + note, '要件を確認 · ' + note],
      () => {
        $('compare').close();
        $('openBrief').click();
      },
      paired(1),
    ];
  }
  return null;
}

// No folder watcher is started here. The operator decides when a mounted card is complete.
const fieldMonitor = (() => {
  const sheet = $('fieldSheet');
  const names = {
    waiting: '等待传输',
    unknown: '未检测',
    review: '候选待确认',
    met: '已满足',
    gap: '待补拍',
    waived: '已豁免',
  };
  let stamp = '',
    epoch = 0,
    statusTurn = 0,
    records = [],
    feedback = {},
    reviewed = null,
    checked = false,
    report = null,
    stages = [],
    inventory = null,
    timer = null,
    srt = '',
    scanning = false,
    complete = false,
    loadingSrt = false,
    aligning = false,
    reused = 0;
  const key = () => job?.id + ':' + job?.revision;
  const fresh = (t) => t === epoch && sheet.open && stamp === key();
  // The workbench strip only represents this tab's last explicit check. Do
  // not launch devices, alter selection or switch focus when a deadline fires.
  let dockTimer,
    jumpTo = null;
  function leave() {
    clearTimeout(dockTimer);
    $('fieldPin').checked = false;
    $('fieldDock').hidden = true;
    $('fieldPicks').replaceChildren();
    text('fieldState', '');
    text('fieldLead', '');
    $('fieldJump').title = '打开现场核查';
    jumpTo = null;
  }
  function currentGap() {
    if (stamp !== key() || sheet.open || !checked || !$('fieldPin').checked) return null;
    const now = Date.now() / 1000;
    return (
      stages.find((stage) => {
        const info = feedback[stage.index];
        return (
          stage.state === 'gap' &&
          !stage.expired &&
          !info.closed &&
          (!info.until || info.until > now) &&
          !(info.snooze > now)
        );
      }) || null
    );
  }
  function renderDock() {
    clearTimeout(dockTimer);
    const dock = $('fieldDock');
    dock.hidden = !$('fieldPin').checked || !job || stamp !== key() || sheet.open;
    if (dock.hidden) return;
    const now = Date.now() / 1000;
    const gap = currentGap();
    let wake = Infinity;
    let delayed = false;
    if (checked)
      for (const stage of stages) {
        const info = feedback[stage.index];
        if (stage.state !== 'gap' || stage.expired || info.closed || (info.until && info.until <= now))
          continue;
        if (info.until) wake = Math.min(wake, info.until);
        if (info.snooze > now) {
          delayed = true;
          wake = Math.min(wake, info.snooze);
        }
      }
    if (wake < Infinity)
      dockTimer = setTimeout(renderDock, Math.min(2147483647, (wake - now) * 1000 + 50));
    const review = checked && stages.find((stage) => stage.state === 'review');
    const waiting = checked && stages.some((stage) => stage.state === 'waiting' ||
      (stage.state === 'met' && stage.transferPending));
    const lead = gap || review;
    dock.dataset.state = waiting ? 'waiting' : lead?.state || 'quiet';
    let state = '现场核查',
      note = '当前没有补拍提醒';
    if (!checked) note = '点击重新核查清单';
    else if (waiting) note = '等待传输 · 请核对机位与存储卡';
    else if (gap) {
      state = '待补拍 · 还需 ' + gap.remaining + ' 张';
      note = gap.label;
    } else if (review) {
      state = '候选待确认';
      note = review.label;
    } else if (delayed) note = '补拍提醒已延后';
    else if (stages.some((s) => s.state === 'unknown')) note = '有阶段尚未检测';
    else if (stages.length && stages.every((s) => s.state === 'met')) note = '已确认所有必拍阶段';
    text('fieldState', state);
    text('fieldLead', note);
    $('fieldJump').title = state + ' · ' + note + ' · 打开现场核查';
    $('fieldLater').hidden = $('fieldMute').hidden = !gap || waiting;
    $('fieldLater').onclick = () => safe(() => actOnGap(gap, false));
    $('fieldMute').onclick = () => safe(() => actOnGap(gap, true));
    const picks = !waiting && !gap && review ? review.evidence.slice(0, 3) : [];
    $('fieldPicks').hidden = !picks.length;
    $('fieldPicks').replaceChildren(...picks.map((i) => img(i)));
  }
  function actOnGap(stage, mute) {
    if (!stage || currentGap() !== stage) {
      renderDock();
      throw Error('补拍阶段已变化，请重新核查。');
    }
    const info = feedback[stage.index];
    if (mute) info.closed = true;
    else info.snooze = Date.now() / 1000 + 300;
    renderDock();
  }
  function deferPlan() {
    const stage = currentGap();
    if (voiceDraft && voiceSession?.gap !== stage)
      throw Error('补拍阶段在收音期间已变化，请重新核查。');
    if (!stage) throw Error('静默条当前没有可延后的补拍提醒。');
    return Object.assign(
      fieldReview(
        [
          '仅将「' + stage.label + '」的补拍提醒延后 5 分钟',
          'Snooze this reminder for 5 minutes · ' + stage.label,
          '再撮影の通知を5分後に延期 · ' + stage.label,
        ],
        () => actOnGap(stage, false),
      ),
      { quiet: true },
    );
  }
  $('fieldHide').onclick = leave;
  $('fieldPicks').onclick = $('fieldJump').onclick = () => {
    jumpTo = (currentGap() || stages.find((s) => s.state === 'review'))?.index ?? null;
    $('fieldOpen').click();
  };
  function reconcile() {
    if (stamp && stamp !== key()) {
      leave();
      $('fieldLinks').checked = false;
    }
  }
  function message(t) {
    text('fieldMessage', t);
  }
  function stop() {
    clearHandoff();
    ++epoch;
    ++statusTurn;
    clearTimeout(timer);
    if (scanning) message('已停止 · 本次结果不完整，请重新核查。');
    scanning = false;
    if (aligning) {
      aligning = false;
      text('fieldClockNote', '已取消对齐，请重新预览。');
    }
    if (loadingSrt) {
      loadingSrt = false;
      $('fieldSrt').value = '';
      $('fieldSrt').dispatchEvent(new Event('pcfileclear'));
      text('fieldClockNote', '已取消读取字幕，请重新选择。');
    }
    fieldControls();
  }
  // Indexing by row number alone lets a reordered line inherit somebody
  // else's approval. Match complete, unique instructions between valid checks.
  function rebind(notes) {
    if (reviewed === null || notes === reviewed) return { items: feedback, kept: 0, reset: 0 };
    const split = (s) =>
      s
        .split(/\r\n?|\n/)
        .map((line) => line.trim())
        .filter(Boolean);
    const before = split(reviewed);
    const after = split(notes);
    const items = {};
    let kept = 0,
      reset = 0;
    for (const [index, info] of Object.entries(feedback)) {
      if (
        !info.confirmed.length &&
        !info.dismissed.length &&
        !info.waiver &&
        !info.inspected &&
        !info.closed &&
        !info.snooze &&
        !info.until
      )
        continue;
      const raw = before[Number(index)];
      const dest = after.indexOf(raw);
      if (
        dest >= 0 &&
        before.indexOf(raw) === before.lastIndexOf(raw) &&
        dest === after.lastIndexOf(raw)
      ) {
        items[dest] = info;
        kept++;
      } else reset++;
    }
    return { items, kept, reset };
  }
  function edited() {
    return reviewed !== null && reviewed !== $('fieldNotes').value;
  }
  function linkNote() {
    const box = $('fieldLinks');
    text(
      'fieldLinkNote',
      box.disabled
        ? '只查文件名和拍摄时段。请先在“拍摄清单”确认关联，再启用此项。'
        : box.checked
          ? '只使用已手动关联的同一清单行。候选需看图确认，不识别人脸。'
          : '只查文件名和拍摄时段。禁发与撤回仍生效，不识别人脸。',
    );
  }
  function invalidate() {
    clearHandoff();
    ++statusTurn;
    checked = false;
    clearTimeout(timer);
    stages = [];
    $('fieldReminder').hidden = true;
    $('fieldRestore').hidden = !edited();
    $('fieldStages').replaceChildren();
    fieldControls();
  }
  const clockInputs = ['fieldFps', 'fieldPts', 'fieldVideoPoints', 'fieldOffset', 'fieldAnchors', 'fieldStart', 'fieldAt', 'fieldEnd', 'fieldUntil', 'fieldFrom', 'fieldTo'];
  function clearClock() {
    for (const id of [...clockInputs, 'fieldSrt']) $(id).value = '';
    $('fieldSrt').dispatchEvent(new Event('pcfileclear'));
    $('fieldRange').open = $('fieldFrames').open = false;
    $('fieldFrames').hidden = true;
    srt = '';
  }
  function fieldControls() {
    const canRetry = records.length > 0 && records.some((row) => row.state !== 'ready');
    $('fieldRetry').hidden = !canRetry;
    $('fieldScan').disabled = $('fieldRetry').disabled = scanning || loadingSrt;
    $('fieldCancel').disabled = !scanning;
    $('fieldRefresh').disabled = scanning;
    $('fieldPreview').disabled = scanning || !complete || loadingSrt || aligning;
    $('fieldReset').disabled = scanning;
    const conflict = checked && stages.some(s => s.held.length || s.heldDismissals.length);
    const canShare = complete && !canRetry && !conflict && checked && stages.length > 0 && !scanning;
    text('fieldShareHelp', conflict ? '请先核对暂缓的确认或排除记录，再交接。'
      : '请先完成原片扫描，并检查至少一项必拍要求。');
    $('fieldShare').disabled = $('fieldChoose').disabled = !canShare || comparing;
    $('fieldShareHelp').hidden = canShare;
    for (const id of [...clockInputs, 'fieldSrt']) $(id).disabled = scanning;
    $('fieldSave').disabled =
      $('fieldMatches').hasAttribute('data-draft') || !report ||
      !complete ||
      scanning ||
      loadingSrt ||
      (!checked && (reviewed !== null || !!$('fieldNotes').value.trim()));
  }
  const timeIssues = {
    fileTime: '仅有文件修改时间',
    unknownTime: '缺少拍摄时间',
    invalidZone: '时区格式异常',
    invalidFraction: '亚秒值异常',
  };
  function hasCapture(row) {
    return row.state === 'ready' && !row.clockIssue &&
      (row.clockSource === undefined || row.clockSource === 'capture') &&
      (row.local != null || row.utc != null);
  }
  function showSources(summary) {
    const issues = $('fieldProblems'),
      bodies = $('fieldBodies');
    issues.replaceChildren();
    bodies.replaceChildren();
    const line = (label, value) => {
      const row = node('div', null, 'sourceLine');
      row.append(node('span', label), node('small', value));
      return row;
    };
    const unresolved = Object.entries(summary.unresolved);
    issues.hidden = !unresolved.length;
    if (unresolved.length) {
      issues.append(node('b', '待核原片 · 先检查存储卡和传输进度'));
      issues.append(
        node(
          'small',
          job.directory
            ? '断线请重连后重试。若原片在导入后补写或替换，请回首页打开目录并勾选“另建项目”，保留原记录。'
            : '请检查导入批次。若原片已损坏，请从完整副本重新导入。',
        ),
      );
      const reason = {
        offline: '离线或已更改',
        pending: '等待写入完成',
        unverified: 'CR3 数据未核全 · 请核对原卡文件大小',
        unreadable: '文件不可读',
      };
      let start = 0;
      const more = button('查看更多待核原片', next);
      function next() {
        more.remove();
        for (const [i, state] of unresolved.slice(start, start + 20))
          issues.append(line('#' + (Number(i) + 1) + '　' + records[i].name, reason[state] || '待核查'));
        start += 20;
        if (start < unresolved.length) issues.append(more);
      }
      next();
    }
    for (const [camera, ids] of Object.entries(summary.cameras)) {
      const sample = records[ids[0]];
      const utc = ids.filter((i) => hasCapture(records[i]) && records[i].utc != null).length;
      const missing = ids.filter((i) => !hasCapture(records[i])).length;
      const local = ids.length - utc - missing;
      const clocks = [
        utc && utc + ' 张 UTC',
        local && local + ' 张本地时钟',
        missing && missing + ' 张时间待核',
      ];
      bodies.append(
        line((sample.model || '机身') + ' · ' + camera.slice(0, 6), clocks.filter(Boolean).join(' · ')),
      );
    }
    $('fieldSources').hidden = !unresolved.length && !bodies.childElementCount;
  }
  // Pin camera identities, not models or the number of mounted cards. A
  // dropped body remains missing even if another photographer joins the job.
  let pinnedBodies = null;
  function checkRoster() {
    const raw = $('fieldExpected').value.normalize('NFKC').trim();
    const expected = raw ? Number(raw) : null;
    const invalid = !!raw && !/^[1-9]\d{0,2}$/.test(raw);
    const observed = Object.keys(inventory?.cameras || {}).sort();
    const known = observed.length;
    const required = pinnedBodies?.project === job?.id ? pinnedBodies.ids : null;
    const missing = required?.filter((id) => !inventory?.cameras[id]) || [];
    const short = !!inventory && expected && known < expected;
    const blocked = !!(invalid || short || missing.length);
    const ready = complete && inventory && !Object.keys(inventory.unresolved).length;
    $('fieldBaseline').hidden = !known && !required;
    $('fieldLock').disabled = !required && (!ready || !known || blocked);
    $('fieldLock').setAttribute('aria-pressed', String(!!required));
    text('fieldLock', required ? '解除机身锁定' : '锁定本批机身');
    $('fieldIdentity').toggleAttribute('data-blocked', !!inventory && !!missing.length);
    text(
      'fieldIdentity',
      !required
        ? '锁定后按机身编号核对。同型号或同数量的替换机身无法补位。'
        : !inventory
          ? '已锁定 ' + required.length + ' 台，等待重新扫描。'
          : missing.length
            ? '缺少 ' +
              missing.length +
              ' 台已锁定机身 · ' +
              missing
                .slice(0, 3)
                .map((id) => id.slice(0, 6))
                .join('、') +
              (missing.length > 3 ? ' 等' : '') +
              '。请核对存储卡。'
            : '已锁定的 ' + required.length + ' 台机身全部在场。仍需逐卡确认传输。',
    );
    $('fieldExpected').setAttribute('aria-invalid', String(invalid));
    $('fieldCount').toggleAttribute('data-blocked', blocked);
    const summary = invalid
      ? '请输入 1 至 999 之间的整数，或留空。'
      : !inventory
        ? '按机身编号计数，同一机身的多张卡只算一台。'
        : short
          ? '已识别 ' +
            known +
            ' / ' +
            expected +
            ' 台。请核对未到的卡和缺少编号的照片，补传后续扫目录。'
          : '已识别 ' +
            known +
            (expected ? ' / ' + expected : '') +
            ' 台。仍需核对机身与每张卡的传输进度。';
    text('fieldCount', summary);
    $('fieldDone').disabled =
      blocked || !complete || !inventory || Object.keys(inventory.unresolved).length > 0;
    if ($('fieldDone').disabled) $('fieldDone').checked = false;
    const counts = { expected: invalid ? null : expected, known, blocked };
    return required ? { ...counts, required, observed } : counts;
  }
  $('fieldLock').onclick = () => {
    if (stamp !== key() || $('fieldLock').disabled) return;
    pinnedBodies = pinnedBodies ? null : { project: job.id, ids: Object.keys(inventory.cameras).sort() };
    $('fieldExpected').oninput();
  };
  $('fieldExpected').oninput = () => {
    $('fieldDone').checked = false;
    checkRoster();
    invalidate();
    if (!edited() && $('fieldNotes').value.trim()) safe(refresh);
  };
  function resetTimeline(keepTracks = false) {
    if (!keepTracks) $('cameraTracks').replaceChildren();
    else $('cameraTracks').firstElementChild?.dispatchEvent(new Event('reset-preview'));
    $('fieldMatches').removeAttribute('data-draft');
    $('fieldMatches').replaceChildren();
    $('fieldTimeReview').hidden = true;
    $('fieldTimeReview').replaceChildren();
    $('fieldTimes').replaceChildren();
  }
  function discardScan() {
    complete = false;
    report = null;
    inventory = null;
    checkRoster();
    invalidate();
    $('fieldReport').replaceChildren();
    resetTimeline();
    $('fieldSources').hidden = true;
  }
  async function verifySource(i) {
    const digest = records[i].digest;
    const batch = await api('fieldScan', { start: i, count: 1 });
    const file = batch.records[0];
    if (file?.i !== i || file.state !== 'ready' || !file.digest || file.digest !== digest)
      throw Error('原片离线或内容已变');
    return file;
  }
  function addInfo(data, videoRequest = null) {
    const summary = data.summary;
    showSources(summary);
    const n = Object.keys(summary.unresolved).length;
    inventory = summary;
    checkRoster();
    const panel = $('fieldReport');
    panel.replaceChildren();
    for (const [label, value] of Object.entries({
      已知机身: Object.keys(summary.cameras).length,
      机身未知: summary.unknown.length,
      待核原片: n,
      重复内容组: summary.duplicates.length,
      同名异片: summary.nameConflicts.length,
      'RAW 与 JPEG 候选': summary.variants.length,
    })) {
      const block = node('div');
      if (label === '待核原片' && value) block.dataset.pending = '';
      block.append(node('b', value), node('small', label));
      panel.append(block);
    }
    if (summary.nameGroups?.length) {
      const details = node('details', null, 'fieldNameIssues');
      const list = node('ol');
      const more = button('继续查看', () => drawNames(true));
      const entries = [];
      for (const [group, versions] of summary.nameGroups.entries())
        for (const [version, copies] of versions.entries())
          for (const i of copies) entries.push({ group, version, copies: copies.length, i });
      const heading = '同名异片 · ' + summary.nameGroups.length + ' 组 · ' + entries.length + ' 份';
      details.append(node('summary', heading), node('small',
        '同名组内按实际文件内容区分。重复副本仍保留，文件名不会用来认定同一张。'), list);
      let offset = 0;
      function drawNames(focus) {
        more.remove();
        const first = offset;
        for (const { group, version, copies, i } of entries.slice(offset, offset + 12)) {
          const entry = node('li');
          entry.tabIndex = -1;
          const row = records[i];
          const body = row.camera ? '机身 ' + row.camera.slice(0, 8) : '机身未知';
          entry.append(
            node('strong', '第 ' + (group + 1) + ' 组 · 内容 ' + (version + 1) +
              (copies > 1 ? ' · 同内容 ' + copies + ' 份' : '')),
            node('span', '#' + (i + 1) + ' · ' + row.name),
            node('small', body + ' · ' + (row.clock || '拍摄时间未知') + (row.zone || '')),
          );
          list.append(entry);
          offset++;
        }
        if (offset < entries.length) {
          more.textContent = '继续查看 · 还有 ' + (entries.length - offset) + ' 份';
          details.append(more);
        }
        if (focus) list.children[first]?.focus();
      }
      details.ontoggle = () => { if (details.open && !offset) drawNames(false); };
      panel.append(details);
    }
    const conflicts = summary.variantConflicts || [];
    if (conflicts.length) {
      const review = node('details', null, 'fieldPairIssues');
      const title = node('summary', '同名 RAW 与 JPEG 待核 · ' + conflicts.length + ' 组');
      const list = node('ol');
      const reasons = {
        ...timeIssues,
        zone: '仅一张有时区，无法对齐',
        ambiguous: '同一文件名有多份原片或成片',
        body: '机身不同',
        unknownBody: '缺少机身代号，无法确认同一机位',
        precision: '仅一张记录了秒以下时间，无法确认同一帧',
        utc: '拍摄时间不同 · UTC',
        local: '拍摄时间不同 · 本地时钟',
      };
      review.append(title, node('small', '以下文件分别保留，未计入配对候选。请核对来源和相机时钟。'), list);
      const more = button('继续查看', () => drawVariants(true));
      let offset = 0;
      function drawVariants(focus) {
        more.remove();
        const first = offset;
        for (const group of conflicts.slice(offset, offset + 10)) {
          const item = node('li');
          item.tabIndex = -1;
          item.append(node('strong', reasons[group.reason]));
          for (const i of [...group.raw, ...group.jpeg]) {
            const row = records[i];
            const body = row.camera ? '机身 ' + row.camera.slice(0, 8) : '机身未知';
            item.append(node('span', '#' + (i + 1) + ' · ' + row.name),
              node('small', body + ' · ' + (row.clock || '拍摄时间未知') + (row.zone || '')));
          }
          list.append(item);
          offset++;
        }
        if (offset < conflicts.length) {
          more.textContent = '继续查看 · 还有 ' + (conflicts.length - offset) + ' 组';
          review.append(more);
        }
        if (focus) list.children[first]?.focus();
      }
      review.ontoggle = () => { if (review.open && !offset) drawVariants(false); };
      panel.append(review);
    }
    const times = $('fieldTimes');
    times.replaceChildren();
    if (data.clock)
      times.append(
        node(
          'p',
          data.camera.slice(0, 6) +
            ' 对齐至 ' +
            data.referenceCamera.slice(0, 6) +
            ' · ' +
            (data.clockBasis === 'utc' ? 'UTC' : '本地时钟') +
            ' · 参考时刻偏移 ' +
            data.clock.offset.toFixed(3) +
            ' 秒 · 漂移 ' +
            data.clock.ppm.toFixed(2) +
            ' ppm · 最大残差 ' +
            data.clock.error.toFixed(3) +
            ' 秒',
        ),
      );
    showClips(
      data, records, () => (fresh(epoch) && report === data && complete ? epoch : null),
      verifySource, discardScan, videoRequest, fieldControls,
    );
    showCameraTracks(data, records);
    const ordered = data.timeline
      .slice()
      .sort((a, b) => a.basis.localeCompare(b.basis) || (a.at ?? Infinity) - (b.at ?? Infinity));
    const review = $('fieldTimeReview');
    review.replaceChildren();
    const missing = ordered.filter((point) => point.issue);
    const outside = ordered.filter((point) => point.extrapolated);
    const attention = [...missing, ...outside];
    review.hidden = !attention.length;
    let visible = ordered, at = 0;
    const more = button('继续查看时间线', draw);
    if (attention.length) {
      const copy = node('div'), count = node('strong', '时间待核 · ' + attention.length + ' 张');
      copy.append(count);
      if (missing.length) copy.append(node('small', missing.length + ' 张缺少可信时间，已排除在校时和视频匹配之外。'));
      if (outside.length) copy.append(node('small', outside.length + ' 张位于锚点范围外，时间为推算值。'));
      review.append(copy);
      if (attention.length < ordered.length) {
        const filter = button('只看待核', () => {
          const active = visible === ordered;
          visible = active ? attention : ordered;
          filter.setAttribute('aria-pressed', String(active));
          count.textContent = (active ? '仅显示待核' : '时间待核') + ' · ' + attention.length + ' 张';
          times.querySelectorAll('.fieldTimeRow').forEach((row) => row.remove());
          at = 0;
          draw();
          times.scrollTop = 0;
        });
        filter.setAttribute('aria-pressed', 'false');
        filter.setAttribute('aria-controls', 'fieldTimes');
        review.append(filter);
      }
    }
    function draw() {
      const moveFocus = document.activeElement === more;
      const batch = document.createDocumentFragment();
      more.remove();
      for (const point of visible.slice(at, at + 60)) {
        const rec = records[point.i];
        const date =
          point.at === null
            ? '拍摄时间未知'
            : new Date(1000 * point.at).toISOString().replace('T', ' ').slice(0, 23) +
              (point.basis === 'utc' ? ' UTC' : ' 本机时钟');
        const row = node('div', null, 'fieldTimeRow');
        row.tabIndex = -1;
        const photo = node('div'), clock = node('div');
        photo.append(node('strong', '#' + (point.i + 1) + ' · ' + rec.name),
          node('small', rec.camera ? '机身 ' + rec.camera.slice(0, 6) : '机身未知'));
        const issue = {
          pending: '写入中',
          offline: '离线或已更改',
          unverified: 'CR3 数据未核全',
          unreadable: '不可读',
        }[rec.state] || timeIssues[point.issue] || (point.extrapolated && '锚点外推');
        if (issue) photo.append(node('strong', issue, 'fieldTimeIssue'));
        clock.append(node('span', date));
        if (point.adjusted)
          clock.append(node('small', (point.extrapolated ? '推算' : '已校准') + ' · 原始 ' + rec.clock + (rec.zone || '')));
        row.append(photo, clock);
        batch.append(row);
      }
      const first = batch.firstElementChild;
      times.append(batch);
      at += 60;
      if (at < visible.length) {
        more.textContent = '继续查看时间线 · 还有 ' + (visible.length - at) + ' 张';
        times.append(more);
      }
      if (moveFocus) first?.focus();
    }
    draw();
    message(
      '已核查 ' +
        records.length +
        ' 张' +
        (reused ? ' · ' + reused + ' 张文件状态未变，沿用上次摘要' : '') +
        (n
          ? ' · ' + n + ' 张待核查。重试会复查所有文件状态。'
          : '。请核实是否还有未传入的机位或存储卡。'),
    );
  }
  function clockChanged() {
    ++epoch;
    aligning = false;
    report = null;
    resetTimeline(true);
    text('fieldClockNote', complete ? '对齐条件有变化，请重新预览后再导出。' : '请先完成扫描。');
    fieldControls();
  }
  async function review() {
    if (!complete || scanning || loadingSrt || aligning || stamp !== key()) return;
    clockChanged();
    const turn = epoch;
    try {
      const pairs = lines('fieldAnchors').map((line) => {
        const pair = line.match(/^([1-9]\d*)(?:\s+|\s*[,，]\s*)([1-9]\d*)$/);
        if (!pair) throw Error('每行请填写两个照片序号，例如 1 2。');
        return pair.slice(1).map((n) => Number(n) - 1);
      });
      const number = (id) => {
        const input = $(id);
        if (!input.validity.valid) throw Error('请检查同步原片序号和视频位置，秒数最多保留三位小数。');
        return input.value ? input.valueAsNumber : null;
      };
      const clip = [number('fieldFrom'), number('fieldTo')];
      const end = number('fieldEnd');
      const until = number('fieldUntil');
      const at = number('fieldAt');
      const first = number('fieldStart');
      const audioOffsetMs=number('fieldOffset')??0;
      if (!srt && audioOffsetMs) throw Error('音频偏移仅用于字幕，请先导入 SRT。');
      const manual = clip.some((n) => n !== null);
      if (!srt && !manual && [first, at, end, until].some((n) => n !== null))
        throw Error('请导入 SRT 字幕，或在「手选片段」填写起止位置。');
      aligning = true;
      fieldControls();
      text('fieldClockNote', '正在核对机位时钟…');
      const videoAnchors = lines('fieldVideoPoints').map((line) => {
        const point = line.match(/^([1-9]\d{0,8})(?:\s+|\s*[,，]\s*)(\d{1,6}(?:\.\d{1,3})?)$/);
        if (!point) throw Error('每行请填原片序号和视频秒数，例如 421 3600.125。');
        return [Number(point[1]) - 1, Number(point[2])];
      });
      if (videoAnchors.length && (end === null || until === null))
        throw Error('请先填写第二张同步原片及对应的视频位置。');
      const videoRequest = {
        records, pairs, srt, videoAnchors,
        frameTable: $('fieldFps').value === 'vfr' ? $('fieldPts').value : '',
        fps:$('fieldFps').value, audioOffsetMs,
        videoStart: first === null ? null : first - 1,
        videoAt: at ?? 0,
        videoEnd: end === null ? null : end - 1,
        videoUntil: until,
        clip: manual ? clip : null,
      };
      const result = await api('fieldReview', videoRequest);
      if (!fresh(turn)) return;
      addInfo(result, videoRequest);
      report = result;
      text('fieldClockNote', '仅调整时间线预览，未写回原片。');
    } catch (err) {
      if (fresh(turn)) text('fieldClockNote', err.message);
    } finally {
      if (fresh(turn)) {
        aligning = false;
        fieldControls();
      }
    }
  }
  $('fieldOpen').onclick = () => {
    if (stamp !== key()) {
      stop();
      stamp = key();
      complete = false;
      records = [];
      inventory = null;
      if (pinnedBodies?.project !== job.id) pinnedBodies = null;
      $('fieldExpected').value = '';
      checkRoster();
      feedback = {};
      reviewed = null;
      leave();
      $('fieldLinks').checked = false;
      $('fieldLinks').disabled = !job.brief || job.brief.revision !== job.revision;
      text('fieldReviewNote', '');
      report = null;
      srt = '';
      invalidate();
      $('fieldReport').replaceChildren();
      resetTimeline();
      $('fieldSources').hidden = true;
      $('fieldProblems').replaceChildren();
      $('fieldBodies').replaceChildren();
      text('fieldClockNote', '');
      $('fieldNotes').value = job.brief?.brief.items.map((r) => r.raw).join('\n') || '';
      $('fieldDone').checked = false;
      $('fieldDone').disabled = true;
      $('fieldSave').disabled = true;
      clearClock();
      $('fieldProgress').value = 0;
      message('当前项目 ' + job.total + ' 张 · 扫描时逐份读取文件，原片只读。');
    }
    linkNote();
    fieldControls();
    sheet.showModal();
    renderDock();
    if (reviewed !== null && !edited()) {
      invalidate();
      safe(refresh);
    }
  };
  sheet.addEventListener('close', () => {
    stop();
    renderDock();
  });
  $('fieldCancel').onclick = stop;
  async function scan(retry) {
    if (scanning || loadingSrt || stamp !== key()) return;
    stop();
    const turn = epoch;
    const previous = retry ? records : [];
    const next = [];
    scanning = true;
    complete = false;
    inventory = null;
    checkRoster();
    reused = 0;
    report = null;
    invalidate();
    $('fieldReport').replaceChildren();
    resetTimeline();
    $('fieldSources').hidden = true;
    $('fieldDone').checked = false;
    $('fieldDone').disabled = true;
    $('fieldProgress').value = 0;
    text('fieldClockNote', '');
    fieldControls();
    try {
      while (fresh(turn) && next.length < job.total) {
        const start = next.length;
        message((retry ? '复查文件状态' : '核对内容与拍摄时钟') + ' · ' + start + ' / ' + job.total);
        const request = { start };
        if (retry)
          request.previous = previous
            .slice(start, start + 16)
            .map((r) => (r.state === 'ready' ? r.signature : null));
        const chunk = await api('fieldScan', request);
        if (!fresh(turn)) return;
        if (
          chunk.total !== job.total ||
          !Array.isArray(chunk.records) ||
          !chunk.records.length ||
          chunk.next !== start + chunk.records.length ||
          chunk.next > chunk.total
        )
          throw Error('扫描进度异常，请重新检查项目。');
        for (const row of chunk.records) {
          if (row.i !== next.length || row.name !== job.rows[row.i].name)
            throw Error('素材顺序有变化，请重新扫描。');
          if (row.state !== 'unchanged') {
            next.push(row);
            continue;
          }
          const old = previous[row.i];
          if (old?.state !== 'ready' || !old.signature || row.signature !== old.signature)
            throw Error('无法核实原片状态，请重新扫描。');
          next.push(old);
          reused++;
        }
        $('fieldProgress').value = next.length / chunk.total;
      }
      if (!fresh(turn)) return;
      // Publish a single complete snapshot. A stopped retry never replaces
      // part of an earlier batch or carries forward transfer confirmation.
      const result = await api('fieldReview', { records: next });
      if (!fresh(turn)) return;
      records = next;
      complete = true;
      addInfo(result);
      if (srt || clockInputs.some((id) => $(id).value.trim() || $(id).validity.badInput)) {
        text('fieldClockNote', '已保留对齐条件，请重新预览后导出。');
        message($('fieldMessage').textContent + ' 请重新预览机位对齐。');
      } else report = result;
    } catch (err) {
      if (fresh(turn)) message('未完成核查。' + err.message);
    } finally {
      if (turn === epoch) {
        scanning = false;
        fieldControls();
        if (complete && !edited() && $('fieldNotes').value.trim()) safe(refresh);
      }
    }
  }
  $('fieldScan').onclick = () => safe(() => scan(false));
  $('fieldRetry').onclick = () => safe(() => scan(true));
  for (const id of clockInputs) $(id).oninput = () => {
    $('fieldFrames').hidden = $('fieldFps').value !== 'vfr';
    clockChanged();
  };
  $('fieldPreview').onclick = () => safe(review);
  $('fieldReset').onclick = () => {
    clearClock();
    loadingSrt = false;
    clockChanged();
    if (complete) safe(review);
  };
  $('fieldSrt').onchange = async () => {
    const file = $('fieldSrt').files[0];
    srt = '';
    loadingSrt = !!file;
    clockChanged();
    if (!file) return;
    const current = () => sheet.open && stamp === key() && $('fieldSrt').files[0] === file;
    try {
      if (file.size > 500000 || !file.size) throw Error('请提供不超过 500 KB 的非空字幕。');
      let body;
      try {body=new TextDecoder('utf-8',{fatal:true}).decode(await file.arrayBuffer());}
      catch {throw Error('请使用 UTF-8 字幕，原文件未修改。');}
      if (!body.trim()) throw Error('字幕为空，请重新选择。');
      if (current()) srt = body;
    } catch (err) {
      if (!current()) return;
      text('fieldClockNote', err.message);
      $('fieldSrt').value = '';
      $('fieldSrt').dispatchEvent(new Event('pcfileclear'));
    } finally {
      if (current() || !$('fieldSrt').files.length) {
        loadingSrt = false;
        fieldControls();
      }
    }
  };
  let handoffTurn = 0;
  let comparing = false;
  function clearHandoff() {
    ++handoffTurn;
    comparing = false;
    $('fieldPeer').value = '';
    $('fieldDifferences').replaceChildren();
    text('fieldComparison', '');
  }
  function statusArgs(notes, items) {
    const changed = new Set();
    for (const item of Object.values(items)) {
      for (const i of [...item.confirmed, ...item.dismissed]) {
        if (!complete || !item.digests?.[i] || records[i]?.digest !== item.digests[i]) changed.add(i);
      }
    }
    return {
      text: notes,
      feedback: items,
      includeLinks: $('fieldLinks').checked,
      captureTimes: complete ? records.map((r) => (hasCapture(r) ? r.local : null)) : undefined,
      roster: checkRoster(),
      duplicates: inventory?.duplicates || [],
      unavailable: records.filter((r) => r.state !== 'ready' || changed.has(r.i)).map((r) => r.i),
      transferred: $('fieldDone').checked && !$('fieldDone').disabled,
    };
  }
  // A peer contributes no instructions or filenames. Display discrepancies
  // against the latest local check without changing a single review decision.
  async function handoff(file) {
    if (!sheet.open || stamp !== key() || $('fieldShare').disabled) return;
    clearHandoff();
    const turn = handoffTurn,
      status = statusTurn;
    const valid = () => turn === handoffTurn && status === statusTurn && sheet.open && stamp === key();
    comparing = true;
    fieldControls();
    text('fieldComparison', '正在复核原片状态…');
    try {
      const packet = { files: records.map((r) => [r.digest, r.signature]) };
      if (file) {
        if (!file.size || file.size > 65536) throw Error('请选择 64 KB 以内的交接摘要。');
        packet.peer = await file.text();
        if (!valid()) return;
        if (!packet.peer.includes('pixcull.field.v1'))
          throw Error('请选择交接摘要。完整核查记录包含更多私人信息，不能用来对账。');
      }
      const result = await api('fieldStatus', {
        ...statusArgs(reviewed, feedback),
        handoff: packet,
      });
      if (!valid()) return;
      if (!file) {
        download(result.handoff.snapshot, 'pixcull-field-handoff');
        text('fieldComparison', '已生成 ' + stages.length + ' 项阶段摘要。仅在同版项目中核对。');
        return;
      }
      const { differences, conditionsChanged } = result.handoff;
      const note = conditionsChanged ? '机身、传输或核查条件有差异。' : '';
      text(
        'fieldComparison',
        note +
          (differences.length
            ? differences.length + ' 项阶段有差异，已保留本机记录。'
            : stages.length + ' 项阶段记录一致。') +
          '仅核对快照，不代表交付验收。',
      );
      for (const diff of differences) {
        const position = stages.findIndex((item) => item.index === diff.index);
        if (position < 0) continue;
        const stage = stages[position];
        const row = node('div', null, 'fieldDiff');
        const summary = node('div');
        const fields = diff.fields.map(
          (key) => ({ state: '进度', evidence: '核查依据', reminder: '提醒' })[key],
        );
        const cueNames = {
          active: '提醒中',
          muted: '已静音',
          deferred: '已延后',
          expired: '已到期',
        };
        const describe = (who, state, cue, count) => {
          const detail = cueNames[cue] || (count ? '已确认 ' + count + ' 张' : '');
          return node('small', who + ' ' + names[state] + (detail ? ' · ' + detail : ''));
        };
        summary.append(
          node('b', stage.label + ' · ' + fields.join('、')),
          describe('本机', diff.local, diff.localCue, diff.localCount),
          describe('对方', diff.peer, diff.peerCue, diff.peerCount),
        );
        const jump = button('查看阶段', () => {
          if (!valid()) return;
          const panel = $('fieldStages').children[position];
          panel.tabIndex = -1;
          panel.focus({ preventScroll: true });
          panel.scrollIntoView({ block: 'center' });
        });
        jump.setAttribute('aria-label', '查看阶段 · ' + stage.label);
        row.append(summary, jump);
        $('fieldDifferences').append(row);
      }
    } catch (err) {
      if (valid()) text('fieldComparison', err.message.replace(/。$/, '') + '。本机记录未变。');
    } finally {
      if (turn === handoffTurn) {
        comparing = false;
        fieldControls();
      }
    }
  }
  $('fieldShare').onclick = () => safe(() => handoff(null));
  $('fieldChoose').onclick = () => $('fieldPeer').click();
  $('fieldPeer').onchange = () => {
    const file = $('fieldPeer').files[0];
    if (file) safe(() => handoff(file));
  };
  $('fieldSave').onclick = () => {
    if (report && stamp === key() && !$('fieldSave').disabled)
      download(
        {
          schema: 1,
          project: job.id,
          revision: job.revision,
          records: records.map(({ signature, ...row }) => row),
          report: { ...report, cues: report.cues.map(({ text, ...cue }) => cue) },
          roster: checkRoster(),
          includeLinks: $('fieldLinks').checked,
          transferConfirmed: $('fieldDone').checked && !$('fieldDone').disabled,
          stages,
          feedback,
          notes: $('fieldNotes').value,
        },
        'pixcull-field-report',
      );
  };
  async function refresh() {
    if (!sheet.open || stamp !== key() || scanning) return;
    const turn = ++statusTurn;
    clearHandoff();
    const notes = $('fieldNotes').value;
    const draft = rebind(notes);
    checked = false;
    fieldControls();
    text('fieldReviewNote', '正在检查阶段…');
    let result;
    try {
      result = await api('fieldStatus', statusArgs(notes, draft.items));
    } catch (err) {
      if (turn !== statusTurn || !sheet.open || stamp !== key()) return;
      invalidate();
      text('fieldReviewNote', err.message + '。请修改后重新检查。');
      return;
    }
    if (turn !== statusTurn || !sheet.open || stamp !== key()) return;
    reviewed = notes;
    feedback = draft.items;
    checked = true;
    stages = result.stages;
    $('fieldRestore').hidden = true;
    fieldControls();
    const remarks = [];
    if (draft.kept) remarks.push('已保留 ' + draft.kept + ' 项核查记录');
    if (draft.reset) remarks.push(draft.reset + ' 项已修改、删除或重名，未沿用原记录');
    const restricted = new Set(result.restricted);
    if (restricted.size)
      remarks.push('已排除 ' + restricted.size + ' 张禁发、已撤回或内容相同的照片');
    if (result.excluded) remarks.push(result.excluded + ' 项非必拍要求不参与补拍提醒');
    text('fieldReviewNote', remarks.join('。'));
    const root = $('fieldStages');
    root.replaceChildren();
    const alerts = stages.filter((item) => item.alert);
    $('fieldReminder').hidden = alerts.length === 0;
    text(
      'fieldReminder',
      alerts.length
        ? alerts.length +
            ' 项待补拍 · ' +
            alerts
              .slice(0, 3)
              .map((item) => item.label)
              .join('、') +
            (alerts.length > 3 ? ' 等' : '')
        : '',
    );
    clearTimeout(timer);
    let wake = Infinity;
    for (const stage of stages) {
      const info = (feedback[stage.index] ??= { confirmed: [], dismissed: [] });
      const panel = node('section', null, 'pcStage');
      const label = stage.expired && stage.state === 'gap' ? '补拍窗口已结束'
        : stage.state === 'met' && stage.transferPending ? '已满足张数 · 传输待确认' : names[stage.state];
      const title = node('b', stage.label + '　·　' + label);
      if (stage.alert) title.classList.add('fieldGap');
      panel.append(title);
      const list = node('div', null, 'pcPhotos');
      const change = (fn) => async () => {
        if (turn !== statusTurn || !sheet.open || stamp !== key()) return;
        fn();
        invalidate();
        await refresh();
      };
      if (stage.repeated)
        panel.append(
          node('small', stage.repeated + ' 份内容相同的副本已合并，不重复计数。', 'fieldWindow'),
        );
      if (stage.evidence.length && !complete)
        panel.append(node('small', '请先扫描项目原片，再确认候选。', 'fieldWindow'));
      const confirmFrame = (i, label, dismiss = false) => {
        const check = button(label, async () => {
          const valid = () => turn === statusTurn && sheet.open && stamp === key() && complete;
          if (!valid() || check.disabled) return;
          check.disabled = true;
          check.textContent = '核对原片…';
          try {
            const file = await verifySource(i);
            if (!valid()) return;
            (dismiss ? info.dismissed : info.confirmed).push(i);
            (info.digests ??= {})[i] = file.digest;
          } catch (error) {
            if (!valid()) return;
            discardScan();
            const reason = (dismiss ? '本次未排除。' : '本次未确认。') + error.message + '，请重新扫描项目原片。';
            text('fieldReviewNote', reason);
            message(reason);
            return;
          }
          invalidate();
          await refresh();
        });
        return check;
      };
      for (const [position, i] of stage.evidence.entries()) {
        const f = node('figure');
        const cues = stage.reasons[position].map(
          (k) => ({ name: '文件名', time: '拍摄时段', link: '手动关联' })[k],
        );
        f.append(
          img(i),
          node('span', job.rows[i].name),
          node('small', cues.join(' · '), 'fieldClue'),
          confirmFrame(i, '确认已拍'),
          confirmFrame(i, '排除此候选', true),
        );
        if (!complete) f.querySelectorAll('button').forEach((b) => (b.disabled = true));
        list.append(f);
      }
      if (stage.evidence.length) panel.append(list);
      if (
        stage.state === 'gap' &&
        complete &&
        visible.includes(active) &&
        records[active]?.state === 'ready'
      ) {
        const frame = active,
          digest = records[frame].digest;
        const rejected = [...info.confirmed, ...info.dismissed].some(
          (i) => records[i].digest === digest,
        );
        if (restricted.has(frame)) {
          panel.append(node('small', '当前照片受清单限制。请在图库中另选照片补记。', 'fieldWindow'));
        } else if (!rejected) {
          const manual = node('details', null, 'fieldManual');
          const preview = node('figure');
          preview.append(
            img(frame),
            node('figcaption', job.rows[frame].name),
            confirmFrame(frame, '确认补拍'),
          );
          manual.append(node('summary', '用图库当前照片补记'), preview);
          panel.append(manual);
        }
      }
      const describe = (indices) => indices.map((i) => '#' + (i + 1)).join('、');
      if (stage.withheld)
        panel.append(node('p', stage.withheld + ' 张已确认照片受清单限制，未计入本阶段。', 'fieldHeld'));
      const held = new Set(stage.held);
      const ready = stage.counted;
      if (ready.length)
        panel.append(
          node(
            'p',
            '确认 ' + describe(ready) + (stage.remaining ? ' · 还需 ' + stage.remaining + ' 张' : ''),
          ),
        );
      if (held.size)
        panel.append(
          node(
            'p',
            '暂不计入 ' + describe(stage.held) + '。请重试传输。若内容有变，请重新检查本阶段。',
            'fieldHeld',
          ),
        );
      if (stage.heldDismissals.length)
        panel.append(node('p', '排除已暂停 ' + describe(stage.heldDismissals) +
          '。原片离线或已更换，请重试传输或撤回旧排除。', 'fieldHeld'));
      if (info.confirmed.length || info.dismissed.length) {
        const undo = node('div', null, 'fieldCorrection');
        const select = node('select');
        select.setAttribute('aria-label', stage.label + ' · 选择要撤回的记录');
        const suspended = new Set([...stage.held, ...stage.heldDismissals]);
        const entries = [
          ...info.confirmed.map(i => ({i, key: 'confirmed', title: '确认'})),
          ...info.dismissed.map(i => ({i, key: 'dismissed', title: '排除'})),
        ];
        entries.sort((a, b) => Number(suspended.has(b.i)) - Number(suspended.has(a.i)));
        for (const {i, title} of entries) {
          const flag = suspended.has(i) ? '暂缓 · ' : '';
          select.append(node('option', flag + title + ' #' + (i + 1)));
        }
        const revoke = button('撤回这条', async () => {
          if (turn !== statusTurn || !sheet.open || stamp !== key() || !checked) return;
          const entry = entries[select.selectedIndex];
          if (!entry) return;
          info[entry.key] = info[entry.key].filter(i => i !== entry.i);
          delete info.digests[entry.i];
          info.inspected = false;
          invalidate();
          const expected = statusTurn + 1;
          await refresh();
          if (expected !== statusTurn || !sheet.open || stamp !== key()) return;
          const next = $('fieldStages').children[stages.findIndex(s => s.index === stage.index)];
          if (next) {
            next.tabIndex = -1;
            (next.querySelector('.fieldCorrection select') || next).focus();
            text('fieldReviewNote', '已撤回' + entry.title + ' #' + (entry.i + 1) +
              '。其余记录保留，请重新核查本阶段。');
          } else $('fieldRefresh').focus();
        });
        undo.append(select, revoke);
        panel.append(undo);
      }
      const actions = node('div', null, 'pcRow');
      actions.append(
        button(
          '标记已核查',
          change(() => (info.inspected = true)),
        ),
        button(
          '豁免',
          change(() => {
            const note = prompt('仅豁免此现场提醒。请填写原因。');
            if (note?.trim()) info.waiver = note.trim();
          }),
        ),
        button(
          '重新检查',
          change(() => delete feedback[stage.index]),
        ),
      );
      if (!['waived', 'met'].includes(stage.state)) {
        if (info.until) {
          const until = new Date(info.until * 1000).toLocaleTimeString([], {
            hour: '2-digit',
            minute: '2-digit',
            second: '2-digit',
          });
          panel.append(
            node(
              'small',
              stage.expired
                ? '补拍提醒已于 ' + until + ' 结束。仍保留缺口供交付核查。'
                : '可补拍至 ' + until + ' · 到时自动停止提醒',
              'fieldWindow',
            ),
          );
          if (!stage.expired) wake = Math.min(wake, info.until * 1000);
        }
        actions.append(
          button(
            !info.until ? '限时补拍 15 分钟' : stage.expired ? '重新开启 15 分钟' : '取消时限',
            change(() => {
              if (info.until && !stage.expired) delete info.until;
              else {
                info.until = Date.now() / 1000 + 900;
                info.snooze = 0;
              }
            }),
          ),
        );
      }
      if (stage.state === 'gap' && !stage.expired) {
        if (info.snooze > Date.now() / 1000) wake = Math.min(wake, info.snooze * 1000);
        actions.append(
          button(
            info.snooze > Date.now() / 1000 ? '已延后 · 恢复提醒' : '延后 5 分钟',
            change(() => (info.snooze = info.snooze > Date.now() / 1000 ? 0 : Date.now() / 1000 + 300)),
          ),
          button(
            info.closed ? '恢复提示' : '静音此阶段',
            change(() => (info.closed = !info.closed)),
          ),
        );
      }
      panel.append(actions);
      root.append(panel);
      if (jumpTo === stage.index) panel.scrollIntoView({ block: 'nearest' });
    }
    jumpTo = null;
    if (wake < Infinity)
      timer = setTimeout(
        () => {
          if (turn !== statusTurn || !sheet.open || stamp !== key()) return;
          invalidate();
          safe(refresh);
        },
        Math.max(10, wake - Date.now() + 50),
      );
  }
  document.addEventListener('visibilitychange', () => {
    if (!document.hidden && !sheet.open) renderDock();
    if (!document.hidden && sheet.open && stages.length && stamp === key()) {
      invalidate();
      safe(refresh);
    }
  });
  $('fieldRefresh').onclick = () => safe(refresh);
  $('fieldNotes').oninput = () => {
    invalidate();
    text(
      'fieldReviewNote',
      edited() ? '检查后仅沿用内容未变且唯一的阶段记录。' : '请检查清单后再导出。',
    );
  };
  $('fieldRestore').onclick = () => {
    if (reviewed === null) return;
    $('fieldNotes').value = reviewed;
    invalidate();
    $('fieldNotes').focus({ preventScroll: true });
    safe(refresh);
  };
  $('fieldLinks').onchange = () => {
    linkNote();
    invalidate();
    if (!edited() && $('fieldNotes').value.trim()) safe(refresh);
  };
  $('fieldDone').onchange = () => {
    invalidate();
    if (!edited() && $('fieldNotes').value.trim()) safe(refresh);
  };
  return { leave, reconcile, deferPlan, currentGap };
})();

(() => {
  const roles = { client: '客户', agency:'客户代理', second: '二摄', assistant: '选片助理', editor: '修图师', cutter: '剪辑师', media: '赛事媒体席' };
  const permission = {
    agency:'代理可选中、候补及提出修改。仅含本次选中照片的显影预览，不含原片、定位元数据或本机备注。',
    client: '客户可选中、不选或待定。导入的客户备注不会随下一批预览发出。',
    second: '二摄可建议保留、待定或补拍。只记录意见，不改主摄判片。',
    assistant: '选片助理可建议判片、星级和旗标。仅主摄可确认修改。',
    editor: '修图师可标记需修改或完成，也可建议裁切比例。由主摄逐项确认。',
    cutter: '剪辑师可建议入片、备选或不用。不会更改照片判片、裁切或交付授权。',
    media: '仅在此处登记接收端。请从现场保障的赛事名册中逐人核对并生成加密评片包。',
  };
  const recipient = $('exchangeRole');
  const audience = $('exchangeAudience'), note = $('audienceNote');
  let previousBatches = [], issuedScopes = {};
  const deviceMode = $('deviceMode'), target = $('deviceTarget');
  let devices = [], pairingTurn = 0;
  const scopeInputs = ['deviceRound', 'deviceGroup', 'deviceReceiver'].map($);
  function refreshDevices(selected = target.value) {
    const sport = recipient.value === 'media';
    $('quotaRow').hidden = !['client','agency'].includes(recipient.value);
    $('contractTerms').hidden = $('quotaRow').hidden;
    $('compactRow').hidden = !['client','agency','editor'].includes(recipient.value) || deviceMode.checked;
    $('reviewTerms').hidden = $('quotaRow').hidden && $('compactRow').hidden;
    if (sport) deviceMode.checked = true;
    deviceMode.disabled = sport || recipient.disabled;
    $('deviceEvent').hidden = !sport;
    $('exchangeCreate').hidden = sport;
    target.hidden = document.querySelector('label[for=deviceTarget]').hidden = sport;
    const allowed = devices.filter(d => d.active && d.role === recipient.value);
    target.replaceChildren(new Option(allowed.length ? '请选择已核对的接收端' : '此角色尚无配对', ''));
    for (const item of allowed) target.add(new Option(item.name + ' · ' + item.id.slice(0, 12), item.id));
    target.value = allowed.some(d => d.id === selected) ? selected : '';
    $('deviceGate').hidden = !deviceMode.checked;
    $('exchangePlain').hidden = deviceMode.checked;
    text('exchangeCreate', deviceMode.checked ? '生成加密评片包' : '生成离线评片页');
    const box = $('deviceList');
    box.replaceChildren();
    const session = opening;
    for (const d of devices) {
      const line = node('div', null, 'pcRow');
      line.append(node('span', roles[d.role] + ' · ' + d.name + ' · ' + d.id.slice(0, 12)));
      if (!d.active) line.append(node('small', '已停用'));
      else {
        const revoke = button('停用', async () => {
          if (!confirm('停用“' + d.name + '”并拒收该浏览器的所有后续意见？已发副本无法收回。')) return;
          await api('deviceRevoke', { device: d.id, confirm: true });
          if (!sheet.open || session !== opening) return;
          clear();
          text('deviceHint', '已停用。已采纳的记录仍保留。');
          await history();
        });
        revoke.setAttribute('aria-label', '停用 ' + d.name);
        line.append(revoke);
      }
      box.append(line);
    }
  }
  deviceMode.onchange = () => {
    ++pairingTurn;
    text('deviceHint', '');
    refreshDevices('');
    audienceReset();
  };
  target.onchange = () => { text('deviceHint', ''); scope(); };
  $('deviceReader').onclick = () => issue(null);
  $('deviceFile').onchange = async () => {
    const file = $('deviceFile').files[0];
    $('deviceFile').value = '';
    if (!file) return;
    const turn = ++pairingTurn, session = opening, role = recipient.value;
    const live = () => sheet.open && turn === pairingTurn && session === opening &&
      role === recipient.value && deviceMode.checked;
    const name = $('deviceName').value.trim();
    if (!name) return text('deviceHint', '请先填写本机备注名，再选择文件。');
    let pairing, device;
    try {
      if (file.size < 1 || file.size > 2048) throw Error();
      pairing = JSON.parse(await file.text());
      if (pairing.schema !== 'pixcull.pair.v1' || typeof pairing.publicKey !== 'string' ||
          Object.keys(pairing).length !== 2) throw Error();
      const digest = await crypto.subtle.digest('SHA-256', Uint8Array.from(atob(pairing.publicKey), c => c.charCodeAt(0)));
      device = Array.from(new Uint8Array(digest), n => n.toString(16).padStart(2, '0')).join('');
    } catch {
      if (live()) text('deviceHint', '配对文件无效。请使用接收人从配对页下载的文件。');
      return;
    }
    const code = device.slice(0, 24).match(/.{4}/g).join(' ');
    const scopeFields = role === 'media' ? scopeInputs.map(el => el.value.trim()) : undefined;
    if (scopeFields?.some(v => !v)) return text('deviceHint', '请填全场次、组别和收件代号。');
    const scopeLabel = scopeFields ? ' · ' + scopeFields.join(' / ') : '';
    if (!live() || !confirm('核对指纹 ' + code + '\n确认登记为' + roles[role] + ' · ' + name + scopeLabel + '？')) return;
    try {
      await api('deviceEnroll', { role, device, pairing, name, scope: scopeFields, confirm: true });
      if (!live()) return;
      $('deviceName').value = '';
      await history();
      if (!live()) return;
      refreshDevices(device);
      scope();
      text('deviceHint', scopeFields ? '已登记。请在现场保障中核对该收件人的赛事候选。' :
        '已登记。请将加密包交给对方，在原配对页打开。');
    } catch (error) { if (live()) text('deviceHint', error.message); }
  };
  function audienceReset() {
    $('rushDesk').hidden = deviceMode.checked || recipient.value !== 'editor';
    resetRush(true);
    $('audienceSettings').hidden = recipient.value !== 'client';
    if (recipient.value !== 'client') audience.value = '';
    note.value = '';
    const picks = $('audiencePicks');
    picks.replaceChildren();
    $('audienceReview').hidden = !audience.value;
    if (audience.value && job.brief?.revision === job.revision) {
      const permitted = new Set(job.brief.indices);
      for (const i of job.brief.forbidden || []) permitted.delete(i);
      for (const i of chosen) {
        if (!permitted.has(i)) continue;
        const b = button('', () => {
          press(b, b.getAttribute('aria-pressed') !== 'true');
          scope();
        });
        b.dataset.index = i;
        press(b, false);
        b.append(img(i), node('small', job.rows[i].name));
        b.setAttribute('aria-label', '允许查看 ' + job.rows[i].name);
        picks.append(b);
      }
    }
    scope();
  }
  $('compactPack').onchange = () => scope();
  audience.onchange = audienceReset;
  note.oninput = () => scope();
  recipient.onchange = () => {
    ++pairingTurn;
    for (const el of scopeInputs) el.value = '';
    refreshDevices('');
    if (recipient.value === 'media') $('deviceSetup').open = true;
    text('deviceHint', '');
    text('exchangePermission', permission[recipient.value]);
    audienceReset();
  };
  const votes = {
    keep: '保留',
    no: '不选',
    reshoot: '建议补拍',
    maybe: '待定',
    cull: '淘汰',
    revise: '需修改',
    done: '完成',
    include: '建议入片',
    alternate: '剪辑备选',
    omit: '剪辑不用',
  };
  const states = {
    review: '待核对',
    duplicate: '已采纳',
    stale: '原片或配方已变化',
    conflict: '存在冲突',
  };
  const sheet = $('exchangeSheet'),
    accept = $('exchangeAccept'),
    file = $('exchangeFile');
  let generation = 0;
  let opening = 0, historyRequest = 0;
  // This function travels in the HTML. No Studio state or remote resources.
  // This self-contained reader never receives Studio project state or opens a network connection.
  async function reader(show) {
    const el = id => document.getElementById(id);
    const note = value => { el('readerStatus').textContent = value; };
    const decode = value => Uint8Array.from(atob(value), c => c.charCodeAt(0));
    function encode(value) {
      const bytes = new Uint8Array(value);
      let binary = '';
      for (let i = 0; i < bytes.length; i += 8192)
        binary += String.fromCharCode(...bytes.subarray(i, i + 8192));
      return btoa(binary);
    }
    const bytes = value => new TextEncoder().encode(value);
    const parse = value => JSON.parse(new TextDecoder('utf-8', { fatal: true }).decode(value));
    const subtle = window.crypto?.subtle;
    const operation = { name: 'RSA-OAEP', hash: 'SHA-256' };
    const fingerprint = async key => Array.from(new Uint8Array(await subtle.digest('SHA-256', key)),
      b => b.toString(16).padStart(2, '0')).join('');
    async function store(next) {
      const db = await new Promise((resolve, reject) => {
        const req = indexedDB.open('pixcull.offline.reviewer.v1', 1);
        req.onupgradeneeded = () => req.result.createObjectStore('keys');
        req.onsuccess = () => resolve(req.result);
        req.onblocked = req.onerror = () => reject(Error());
      });
      try {
        return await new Promise((resolve, reject) => {
          const tx = db.transaction('keys', next ? 'readwrite' : 'readonly');
          const table = tx.objectStore('keys');
          const req = next ? table.add(next, 'reviewer') : table.get('reviewer');
          tx.oncomplete = () => resolve(req.result);
          tx.onabort = tx.onerror = () => reject(Error());
        });
      } finally { db.close(); }
    }
    const fail = '无法使用本机密钥存储。请在非隐私窗口重新打开原配对页，勿清除浏览器数据。';
    let pair;
    function enable() {
      const code = pair.fingerprint.slice(0, 24).match(/.{4}/g).join(' ');
      note('本机指纹 ' + code + '。请与摄影师逐组核对。');
      el('getPair').textContent = '下载配对文件';
      el('encryptedInput').disabled = false;
    }
    try {
      if (!subtle || !window.indexedDB) throw Error();
      pair = await store();
      if (pair) enable();
      else note('首次使用请在这台浏览器创建配对文件。');
      el('getPair').disabled = false;
    } catch { note(fail); return; }
    el('getPair').onclick = async () => {
      el('getPair').disabled = true;
      try {
        if (!pair) {
          note('正在生成本机密钥…');
          const keys = await subtle.generateKey({
            ...operation, modulusLength: 3072, publicExponent: new Uint8Array([1, 0, 1]),
          }, false, ['encrypt', 'decrypt']);
          const pub = await subtle.exportKey('spki', keys.publicKey);
          await store({ privateKey: keys.privateKey, publicKey: encode(pub), fingerprint: await fingerprint(pub) });
          pair = await store();
          if (!pair || pair.privateKey.extractable) throw Error();
        }
        enable();
        const link = document.createElement('a');
        const data = { schema: 'pixcull.pair.v1', publicKey: pair.publicKey };
        link.href = URL.createObjectURL(new Blob([JSON.stringify(data)], { type: 'application/json' }));
        link.download = 'Pair-' + pair.fingerprint.slice(0, 8) + '.json';
        link.click();
        setTimeout(() => URL.revokeObjectURL(link.href), 30000);
      } catch { note(fail); }
      finally { el('getPair').disabled = false; }
    };
    const input = el('encryptedInput');
    input.onchange = async () => {
      const file = input.files[0];
      input.value = '';
      if (!file || !pair) return;
      input.disabled = true;
      note('正在本机解密预览…');
      try {
        if (file.size > 64 * 1024 ** 2) throw Error();
        const packet = JSON.parse(await file.text());
        if (packet.schema !== 'pixcull.device-pack.v1' || packet.device !== pair.fingerprint ||
            !/^[0-9a-f]{32}$/.test(packet.batch)) throw Error();
        const raw = await subtle.decrypt(operation, pair.privateKey, decode(packet.key));
        const key = await subtle.importKey('raw', raw, 'AES-GCM', false, ['decrypt']);
        const bind = iv => ({ name: 'AES-GCM', iv, additionalData: bytes(packet.batch) });
        const pack = parse(await subtle.decrypt(bind(decode(packet.nonce)), key, decode(packet.payload)));
        if (pack.batch !== packet.batch || !Array.isArray(pack.frames) || !pack.frames.length ||
            pack.frames.length > 60 || !['assistant', 'client', 'agency', 'editor', 'second', 'cutter', 'media'].includes(pack.role)) throw Error();
        const reply = await subtle.importKey('raw', decode(pack.reply), 'AES-GCM', false, ['encrypt', 'decrypt']);
        delete pack.reply;
        const channel = {
          async save(data) {
            const nonce = crypto.getRandomValues(new Uint8Array(12));
            const payload = await subtle.encrypt(bind(nonce), reply, bytes(JSON.stringify(data)));
            return { schema: 'pixcull.device-reply.v1', batch: packet.batch, nonce: encode(nonce), payload: encode(payload) };
          },
          async load(data) {
            if (data.schema !== 'pixcull.device-reply.v1' || data.batch !== packet.batch) throw Error();
            return parse(await subtle.decrypt(bind(decode(data.nonce)), reply, decode(data.payload)));
          },
        };
        show(pack, channel);
        el('readerGate').hidden = true;
        el('reviewControls').hidden = false;
        document.querySelector('header strong').focus();
      } catch {
        note('无法打开。请使用原配对浏览器，选择摄影师发来的完整加密包。');
        input.disabled = false;
      }
    };
  }
  function offline(pack, channel) {
    const add = (parent, tag, value) => {
      const el = document.createElement(tag);
      el.textContent = value || '';
      parent.append(el);
      return el;
    };
    const options = {
      client: { keep: '选中', no: '不选', maybe: pack.quota?'候补':'待定' },
      agency: { keep:'选中',no:'不选',maybe:pack.quota?'候补':'待定' },
      second: { keep: '保留', maybe: '待定', reshoot: '建议补拍' },
      assistant: { keep: '保留', maybe: '待定', cull: '淘汰' },
      editor: { revise: '需修改', done: '完成' },
      cutter: { include: '建议入片', alternate: '剪辑备选', omit: '剪辑不用' },
      media: { include: '媒体选用', alternate: '备选', omit: '不用' },
    };
    // Some offline file providers deny read access even to selected files.
    // Text is entered explicitly, never pulled from the clipboard or persisted.
    function textFallback(parent, name, limit, load) {
      const box = add(parent, 'div');
      box.className = 'localText';
      const input = add(box, 'textarea');
      input.setAttribute('aria-label', '粘贴' + name + ' JSON');
      input.placeholder = '粘贴' + name + '文件的完整 JSON';
      input.maxLength = limit;
      input.spellcheck = false;
      input.autocomplete = 'off';
      input.oninput = (ev) => ev.stopPropagation();
      const submit = add(box, 'button', '核对' + name + '文本');
      submit.type = 'button';
      submit.onclick = () => {
        const text = input.value;
        if (!text.trim()) return input.focus();
        reset();
        load({size:new TextEncoder().encode(text).length, text:async()=>text});
      };
      function reset() { box.hidden = true; input.value = ''; }
      reset();
      return { reset, open: () => { box.hidden = false; } };
    }
    const header = document.querySelector('header'),
      list = document.querySelector('main');
    const title = { client: '客户选片', agency:'代理选片', second: '二摄复核', assistant: '助理选片', editor: '后期复核', cutter: '剪辑复核', media: '媒体席复核' };
    add(header, 'strong', 'PixCull · ' + title[pack.role] + '　' + pack.batch.slice(0, 8)).tabIndex = -1;
    const save = add(header, 'button', '下载意见');
    const state = add(header, 'span');
    state.setAttribute('role', 'status');
    save.setAttribute('aria-keyshortcuts','Alt+Enter');
    const proposals = pack.role === 'assistant' ? {
      mark: ['星级', '★', '★★', '★★★', '★★★★', '★★★★★', 'clear'],
      flag: ['旗标', '⚑', '拒绝', 'clear'],
    } : pack.role === 'editor' ? {
      aspect: ['裁切比例', 'original', '1:1', '4:5', '3:2', '2:3', '16:9', '9:16'],
    } : {};
    const describe = (key) => ({ clear: '清除标记', original: '原始比例', '⚑': '留用旗' }[key] || key);
    const inputs = pack.frames.map(({ ref, photo, preview, frame }, idx) => {
      const card = add(list, 'article');
      const caption=add(card,'h2');
      caption.id='photo-'+idx;
      const stage=add(card,'div'), pane=add(stage,'div');
      stage.className='photo';
      const picture = add(pane, 'img'), marker=add(pane,'b');
      marker.hidden=true;
      picture.alt = '预览 ' + (idx + 1);
      picture.src = 'data:image/jpeg;base64,' + photo;
      const label = add(card, 'label', '第 ' + (idx + 1) + ' 张　');
      const choice = add(label, 'select');
      for (const [key, text] of Object.entries({ '': '未判定', ...options[pack.role] }))
        add(choice, 'option', text).value = key;
      const note = add(card, 'input');
      note.placeholder = '备注（可选）';
      note.maxLength = 300;
      note.setAttribute('aria-label', '第 ' + (idx + 1) + ' 张备注');
      const changes = {};
      if (Object.keys(proposals).length) {
        const area = add(card, 'details');
        add(area, 'summary', '补充建议（可选）');
        for (const [key, [name, ...values]] of Object.entries(proposals)) {
          const field = add(area, 'label', name + '　');
          const control = add(field, 'select');
          control.dataset.change = key;
          add(control, 'option', '不建议修改').value = '';
          for (const val of values) add(control, 'option', describe(val)).value = val;
          changes[key] = control;
        }
      }
      const detail = add(card, 'details');
      detail.className = 'previewInfo';
      const labelInfo = add(detail, 'summary'), description = add(detail, 'small');
      function provenance(current = preview, fine = false) {
        const source = current?.source === 'recipe' ? '精修配方预览' :
          current?.source === 'original-render' ? '原片显影预览' : '来源待核';
        const size = current?.size ? ' · ' + current.size.join(' × ') + ' px' : '';
        labelInfo.textContent = (fine ? '细节 · ' : '') + source + size;
        const stamp = Date.parse(current?.generated);
        description.textContent = (Number.isFinite(stamp)
          ? '生成于 ' + new Date(stamp).toLocaleString('zh-CN') : '此文件未提供生成时间') +
          '。离线副本只供判片，不可作为原片输出。';
      }
      provenance();
      return {ref, choice,note,changes,card,caption,marker,stage,picture,idx,frame,src:picture.src,
        preview,provenance,rank:null,region:null};
    });
    const edits = (entry) => Object.fromEntries(Object.entries(entry.changes)
      .filter(([, control]) => control.value)
      .map(([name, control]) => [name, control.value]));
    const edited = (entry) => !!(entry.choice.value || entry.note.value || entry.region || Object.keys(edits(entry)).length);
    const desk = add(list.parentElement, 'nav');
    desk.setAttribute('aria-label','逐张审片');
    list.before(desk);
    const make = (parent,label,fn) => {
      const b=add(parent,'button',label);
      b.type='button';
      b.onclick=fn;
      return b;
    };
    let at=0, one=false, undo=[], last, waiting=null, swipe=null;
    const position=add(desk,'output');
    position.setAttribute('aria-live','polite');
    position.hidden=true;
    const before = make(desk,'上一张',()=>jump(at-1));
    const mode = make(desk,'逐张看',()=>{one=!one;jump(at,false);});
    const after = make(desk,'下一张',()=>jump(at+1));
    const back = make(desk,'撤销',()=>{
      if (!undo.length || waiting) return;
      const {row, index}=undo.pop();
      invalidateRound();
      inputs.forEach((e,i)=>{
        const r=row[i];
        e.note.value=r.note;
        e.choice.value=r.vote;
        e.region=r.region;
        e.rank=r.rank;
        e.first=null;
        for (const [k,c] of Object.entries(e.changes)) c.value=r.changes[k]||'';
      });
      resetResume();
      last=snapshot();
      update();
      if (one) {
        jump(index);
        position.textContent+=' · 已撤销';
      }
    });
    function jump(n,focus=true) {
      if (waiting) return;
      swipe=null;
      at=Math.max(0,Math.min(inputs.length-1,n));
      one=focus||one;
      list.classList.toggle('singleReview',one);
      inputs.forEach((e,i)=>{
        e.card.hidden=one && i!==at;
        if (e.card.hidden) e.resetZoom?.();
      });
      position.hidden=!one;
      position.textContent=one?'第 '+(at+1)+' / '+inputs.length+' 张':'';
      mode.setAttribute('aria-pressed',String(one));
      mode.textContent=one?'显示全部':'逐张看';
      before.disabled=at===0; after.disabled=at===inputs.length-1;
      if (one) {
        inputs[at].card.scrollIntoView({block:'center'});
        inputs[at].choice.focus({preventScroll:true});
      }
    }
    // Keep vertical scrolling and browser pinch zoom native. Once another
    // finger joins, do not resume a swipe when it lifts, even off the photo.
    const fingers=new Set();
    const fit=()=>Math.abs((window.visualViewport?.scale??1)-1)<0.02;
    function clearSwipe(){swipe=null;fingers.clear();}
    window.addEventListener('blur',clearSwipe);
    document.addEventListener('visibilitychange',clearSwipe);
    document.addEventListener('pointerdown',ev=>{
      swipe=null;
      if (ev.pointerType!=='touch') return;
      fingers.add(ev.pointerId);
      const current=inputs[at];
      if (fingers.size!==1 || !ev.isPrimary || !one || waiting || !fit() ||
          !current.stage.contains(ev.target) || current.stage.matches('.zoom,.marking')) return;
      swipe={id:ev.pointerId, x:ev.clientX, y:ev.clientY, current,
        distance:Math.max(44,Math.min(96,current.stage.clientWidth*0.19))};
    },true);
    document.addEventListener('pointermove',ev=>{
      if (ev.pointerId===swipe?.id && Math.abs(ev.clientY-swipe.y)>32) swipe=null;
    },true);
    document.addEventListener('pointercancel',ev=>{
      fingers.delete(ev.pointerId);
      swipe=null;
    },true);
    document.addEventListener('pointerup',ev=>{
      fingers.delete(ev.pointerId);
      const start=swipe;
      swipe=null;
      if (!start || ev.pointerId!==start.id || fingers.size || !one || waiting || !fit() ||
          start.current!==inputs[at] || start.current.stage.matches('.zoom,.marking')) return;
      const dx=ev.clientX-start.x, dy=ev.clientY-start.y;
      if (Math.abs(dx)<start.distance || Math.abs(dy)>32 || Math.abs(dx)<2*Math.abs(dy)) return;
      const next=at+(dx<0?1:-1);
      if (next>=0 && next<inputs.length) jump(next);
    },true);
    const tray=add(desk,'section');
    tray.hidden=true;
    const info=add(tray,'p');
    info.id='quotaIssue';
    tray.setAttribute('aria-labelledby',info.id);
    const drop=add(tray,'select');
    drop.setAttribute('aria-label','选择换出的照片');
    const swap=add(tray,'div');
    swap.className='swapPreview';
    swap.id='swapPreview';
    swap.setAttribute('aria-live','polite');
    drop.setAttribute('aria-describedby',swap.id);
    function nextRank(item) {
      return item.rank||Math.max(0,...inputs.map(x=>x.rank||0))+1;
    }
    function previewSwap() {
      swap.replaceChildren();
      if (!waiting) return;
      const prior=inputs[Number(drop.value)];
      const pair=[[prior,'转候补 '+nextRank(waiting)], [waiting,'转入选']];
      for (const [item,action] of pair) {
        const cell=add(swap,'figure');
        const image=add(cell,'img');
        image.alt='';
        image.src=item.src;
        add(cell,'figcaption','第 '+(item.idx+1)+' 张 · '+action);
      }
    }
    drop.onchange=previewSwap;
    tray.addEventListener('keydown',ev=>{
      if (ev.key!=='Escape'||!waiting) return;
      ev.preventDefault();
      keepOriginal();
    });
    function dismiss() {
      waiting=null;
      tray.hidden=true;
      swap.replaceChildren();
      list.inert=false;
    }
    make(tray,'放入候补',()=>{
      const item=waiting; dismiss();
      item.choice.value='maybe'; commit(item); item.choice.focus({preventScroll:true});
    });
    const confirmSwap=make(tray,'确认换片',()=>{
      const item=waiting,prior=inputs[Number(drop.value)];
      dismiss();
      prior.choice.value='maybe';
      prior.rank=nextRank(item);
      item.choice.value='keep';
      commit(item);
      item.choice.focus({preventScroll:true});
    });
    confirmSwap.className='confirmSwap';
    function keepOriginal() {
      const item=waiting; dismiss(); update(); item.choice.focus({preventScroll:true});
    }
    make(tray,'保留原选',keepOriginal);
    function snapshot() {
      return inputs.map(e=>({vote:e.choice.value,note:e.note.value,rank:e.rank,region:e.region,changes:edits(e)}));
    }
    function commit(e) {
      resetResume();
      const kept=inputs.filter(x=>x.choice.value==='keep');
      if (e && pack.quota && kept.length>pack.quota) {
        e.choice.value=last[e.idx].vote;
        waiting=e;
        tray.hidden=false;
        info.textContent='限选 '+pack.quota+' 张。第 '+(e.idx+1)+' 张将超额，请确认换出或放入候补。';
        drop.replaceChildren(...kept.filter(x=>x!==e).map(x=>new Option('换出第 '+(x.idx+1)+' 张',x.idx)));
        previewSwap();
        list.inert=true;
        drop.focus();
        update();
        return;
      }
      if (pack.quota) {
        const queue=inputs.filter(x=>x.choice.value==='maybe').sort((a,b)=>(a.rank||999)-(b.rank||999));
        inputs.forEach(x=>x.rank=null);
        queue.forEach((x,i)=>x.rank=i+1);
      }
      if (last && JSON.stringify(last)!==JSON.stringify(snapshot())) {
        invalidateRound();
        undo.push({row:last, index:e?.idx??at});
        if (undo.length>64) undo.shift();
      }
      last=snapshot();
      update();
    }
    function paint(e) {
      const box=e.region?.box;
      e.marker.hidden=!box;
      if (box) {
        const [x,y,r,b]=box;
        Object.assign(e.marker.style,{left:x*100+'%',top:y*100+'%',width:(r-x)*100+'%',height:(b-y)*100+'%'});
      }
      e.caption.textContent='第 '+(e.idx+1)+' 张 · '+(e.frame?'画幅 '+e.frame.slice(0,6):'批次 '+pack.batch.slice(0,6))+
        (e.rank?' · 候补 '+e.rank:'')+(box?' · 已标区域':'');
      if (e.clear) e.clear.hidden=!box&&!e.first;
    }
    function setBox(e,x,y) {
      if (!e.first) {
        e.first=[x,y];
        e.hint.textContent='再选对角，或按清除取消。';
        paint(e);
        return;
      }
      const [a,b]=e.first;
      if (Math.abs(a-x)<.005 || Math.abs(b-y)<.005) {
        e.hint.textContent='区域过小，请重新选择对角。';
        return;
      }
      e.region={frame:e.frame,box:[Math.min(a,x),Math.min(b,y),Math.max(a,x),Math.max(b,y)]};
      e.first=null;
      e.hint.textContent='已标出修改范围。';
      commit(e);
    }
    for (const e of inputs) {
      const {card,picture,idx,frame,stage}=e;
      card.setAttribute('aria-labelledby',e.caption.id);
      e.choice.setAttribute('aria-label','第 '+(idx+1)+' 张意见');
      e.note.setAttribute('aria-describedby',e.caption.id);
      if (!frame) continue;
      const tools=add(card,'div');
      tools.className='tools';
      const edit=make(tools,'标注区域',()=>{
        e.first=null;
        if (!panel.children.length) buildCoordinates();
        panel.hidden=!panel.hidden;
        stage.classList.toggle('marking',!panel.hidden);
        edit.setAttribute('aria-expanded',String(!panel.hidden));
        e.hint.textContent=panel.hidden?'':'在照片上选择两个对角，或用键盘在下方填写百分比。';
        paint(e);
      });
      edit.setAttribute('aria-expanded','false');
      e.clear=make(tools,'清除区域',()=>{e.first=e.region=null;e.hint.textContent='已清除区域。';commit(e);});
      const panel=add(card,'div');
      panel.className='tools';
      panel.hidden=true;
      function buildCoordinates() {
      const coords=['左','上','右','下'].map((name,i)=>{
        const input=add(add(panel,'label',name+' %'),'input');
        input.type='number';input.min='0';input.max='100';input.step='0.1';
        input.value=i<2?'25':'75';
        input.oninput=ev=>ev.stopPropagation();
        return input;
      });
      make(panel,'应用选区',()=>{
        const [x,y,r,b]=coords.map(n=>n.valueAsNumber/100);
        if (coords.some(n=>!n.value||!n.checkValidity())||x>=r||y>=b) {
          e.hint.textContent='请输入 0 至 100，右侧和下侧必须更大。';
          return;
        }
        e.first=[x,y];setBox(e,r,b);
      });
      }
      e.hint=add(card,'small');
      e.hint.setAttribute('role','status');
      picture.onclick=ev=>{
        if (panel.hidden) return;
        const bounds=picture.getBoundingClientRect();
        setBox(e, Math.max(0,Math.min(1,(ev.clientX-bounds.left)/bounds.width)),
                 Math.max(0,Math.min(1,(ev.clientY-bounds.top)/bounds.height)));
      };
      let serial=0;
      const zoom=make(tools,'放大',()=>{
        stage.classList.toggle('zoom');
        const show=stage.classList.contains('zoom');
        zoom.textContent=show?'适合窗口':'放大';
        if (pack.compact) picker.hidden=!show;
        zoom.setAttribute('aria-pressed', String(show));
        if (!show && pack.compact) {
          ++serial;
          manualFile.reset();
          picture.src=e.src;
          level.textContent='轻量预览 · 本机';
          e.provenance();
        }
      });
      const level=add(card,'small',pack.compact?'轻量预览 · 本机':'显影预览 · 本机');
      zoom.setAttribute('aria-pressed','false');
      level.setAttribute('role','status');
      e.resetZoom=()=>{
        if (stage.classList.contains('zoom')) zoom.click();
        stage.scrollLeft=stage.scrollTop=0;
      };
      if (!pack.compact) continue;
      const picker=add(card,'label','载入本张细节');
      picker.className='resumeFile detailFile';
      picker.hidden=true;
      const file=add(picker,'input');
      file.type='file';file.accept='.json';
      file.oninput=ev=>ev.stopPropagation();
      const manualFile=textFallback(card,'细节',12*1024*1024,loadDetail);
      file.onchange=()=>loadDetail(file.files[0]);
      async function loadDetail(source) {
        if (picker.hidden || card.hidden || !stage.classList.contains('zoom')) {
          file.value='';
          manualFile.reset();
          return;
        }
        if (!source) return;
        const turn=++serial;
        file.value='';
        manualFile.reset();
        level.textContent='正在核对本张细节…';
        let raw;
        try {
          if (source.size>12*1024*1024) throw Error();
          raw=await source.text();
          if (turn!==serial || picker.hidden) return;
          const data=JSON.parse(raw);
          if (data.schema!=='pixcull.detail.1'||data.batch!==pack.batch||data.ref!==e.ref||
              data.frame!==frame||typeof data.photo!=='string'||!/^\/9j\/[A-Za-z0-9+/=]+$/.test(data.photo)) throw Error();
          const image=new Image();
          image.src='data:image/jpeg;base64,'+data.photo;
          await image.decode();
          if (turn!==serial||picker.hidden) return;
          const size = [image.naturalWidth, image.naturalHeight];
          const meta = data.preview;
          if (Math.max(...size)>1600 || (meta !== undefined && (
            !meta || !Array.isArray(meta.size) || meta.size.length!==2 ||
            meta.size.some((n,i)=>n!==size[i]) || !['original-render','recipe'].includes(meta.source) ||
            (e.preview && meta.source!==e.preview.source) ||
            typeof meta.generated!=='string' || !Number.isFinite(Date.parse(meta.generated))
          ))) throw Error();
          e.provenance(meta || {size}, true);
          picture.src=image.src;
          level.textContent='细节已载入 · '+image.naturalWidth+' × '+image.naturalHeight+' · 仅本次放大';
        } catch {
          if (turn===serial&&!picker.hidden) {
            picture.src=e.src;
            e.provenance();
            if (raw===undefined && source.size<=12*1024*1024) {
              level.textContent='浏览器无法读取本机文件。可重选，或在下方粘贴细节 JSON。';
              manualFile.open();
            } else {
              level.textContent=source.size>12*1024*1024 ? '细节文件超过 12 MiB，请重新选择。' :
                '细节文件不匹配，保留轻量预览与意见。请重试。';
            }
          }
        }
      };
    }
    // Keep navigation local to this file. Hidden cards in single-photo mode
    // remain searchable. Never print source names, contact details or paths.
    const root=list.parentElement;
    const find=add(root,'details');
    find.id='reviewFind';
    desk.before(find);
    add(find,'summary','定位照片、画幅或备注');
    const search=add(add(find,'label','搜索'),'input');
    search.id='reviewSearch';
    search.type='search';
    search.placeholder='序号、版本或备注';
    search.autocomplete='off';
    const help=add(find,'p','逐张看时，在适合窗口的照片上左右滑动翻片。双指缩放和区域标注不翻片。在表单外按 / 搜索，按 Esc 返回照片。按 Alt + 左右键翻片，Alt + Enter 定位下载。');
    help.id='reviewKeys';
    const found=add(find,'p');
    found.setAttribute('role','status');
    const hits=add(find,'div');
    hits.className='reviewHits';
    function focusFrame(e,destination) {
      if (waiting) return;
      jump(e.idx,false);
      if (find.open) find.open=false;
      destination.focus({preventScroll:true});
      destination.scrollIntoView({block:'center'});
    }
    function locate() {
      if (!find.open) return;
      const query=search.value.trim().toLocaleLowerCase();
      const matches=inputs.filter(e=>{
        const version=e.frame||pack.batch;
        if (/^\d+$/.test(query) && query.length<=2) return e.idx+1===Number(query);
        return [version,e.caption.textContent,e.note.value,options[pack.role][e.choice.value]||'']
          .some(v=>v.toLocaleLowerCase().includes(query));
      });
      found.textContent=matches.length?'找到 '+matches.length+' 张。可定位意见、版本或备注。':'没有匹配。可按照片序号或备注中的词查找。';
      hits.replaceChildren();
      for (const e of matches) {
        const row=add(hits,'div'), number='第 '+(e.idx+1)+' 张';
        add(row,'strong',e.caption.textContent);
        add(row,'small',(options[pack.role][e.choice.value]||'未判定')+' · '+(e.note.value||'暂无备注'));
        for (const [text,target] of [['意见',e.choice],['版本',e.caption],['备注',e.note]]) {
          const btn=make(row,text,()=>focusFrame(e,target));
          btn.setAttribute('aria-label',number+'，定位'+text);
        }
      }
    }
    search.oninput=locate;
    // Opening via "/" already populated the list. A deferred toggle may
    // arrive after Tab has focused a hit. Rebuilding it would discard focus.
    find.ontoggle=()=>{if(!hits.contains(document.activeElement)) locate();};
    document.addEventListener('keydown',ev=>{
      if (ev.defaultPrevented || ev.isComposing || ev.ctrlKey || ev.metaKey) return;
      if (waiting) {
        if (ev.key==='Escape') {
          ev.preventDefault();
          const item=waiting;
          dismiss();update();item.choice.focus();
        }
        return;
      }
      if (ev.altKey && ev.key==='Enter') {
        ev.preventDefault();
        if (!save.disabled) save.focus();
        else {
          const incomplete=inputs.find(e=>edited(e) && !e.choice.value) || inputs[at];
          focusFrame(incomplete,incomplete.choice);
        }
        return;
      }
      if (ev.key==='/' && !ev.altKey && !ev.target.closest('select,input,textarea,[contenteditable]')) {
        ev.preventDefault();find.open=true;locate();search.focus();
      } else if (ev.key==='Escape' && find.contains(ev.target)) {
        ev.preventDefault();find.open=false;focusFrame(inputs[at],inputs[at].choice);
      } else if (ev.altKey && ['ArrowLeft','ArrowRight'].includes(ev.key) && !ev.target.closest('input,textarea')) {
        ev.preventDefault();jump(at+(ev.key==='ArrowRight'?1:-1));
      }
    });
    list.addEventListener('focusin',ev=>{
      const item=inputs.find(e=>e.card.contains(ev.target));
      if (item && at!==item.idx) {
        at=item.idx;
        before.disabled=at===0;
        after.disabled=at===inputs.length-1;
      }
    });
    for (const e of inputs) {
      e.caption.tabIndex=-1;
      const keys=add(e.card,'small',Array.from(e.choice.options,(o,i)=>i+' '+o.text).join(' · '));
      keys.id='choice-keys-'+e.idx;
      e.choice.closest('label').after(keys);
      e.choice.setAttribute('aria-describedby',e.caption.id+' '+keys.id+' reviewKeys');
      e.choice.setAttribute('aria-keyshortcuts',Array.from(e.choice.options,(_,i)=>i).join(' '));
      e.choice.onkeydown=ev=>{
        if (waiting || ev.metaKey || ev.altKey || ev.ctrlKey || ev.isComposing ||
            !/^[0-9]$/.test(ev.key) || Number(ev.key)>=e.choice.options.length) return;
        ev.preventDefault();
        e.choice.selectedIndex=Number(ev.key);
        e.choice.dispatchEvent(new Event('input',{bubbles:true}));
      };
      e.card.setAttribute('aria-posinset',e.idx+1);
      e.card.setAttribute('aria-setsize',inputs.length);
    }
    const canRound=['client','agency'].includes(pack.role);
    let baseRound=null, candidate=null, savedRound=null, busy=false;
    const rounds=add(root,'details');
    rounds.id='reviewRounds';rounds.hidden=!canRound;
    find.before(rounds);
    const heading=add(rounds,'summary','分轮收藏与换片');
    add(rounds,'p','先下载首轮完整意见，再开始下一轮。完整意见可在同一批次恢复，改动文件仅交给摄影师合并。');
    const rowName=add(rounds,'label','轮次名称');
    const name=add(rowName,'input');
    name.id='roundName';name.maxLength=32;
    name.placeholder='例如 初选、家人复核';
    name.autocomplete='off';
    name.setAttribute('aria-label','轮次名称，必填后可下载分轮意见');
    const stats=add(rounds,'p');
    stats.setAttribute('role','status');stats.id='roundStats';
    const differences=add(rounds,'div');
    differences.id='roundChanges';
    const actions=add(rounds,'div');
    actions.className='reviewActions';
    const full=make(actions,'下载完整意见',()=>submitRound('snapshot'));
    full.id='roundSnapshot';
    const delta=make(actions,'只下载改动',()=>submitRound('delta'));
    delta.id='roundDelta';
    const advance=make(actions,'开始下一轮',()=>{
      if (advance.disabled || !savedRound) return;
      startRound(savedRound);
      update();
      name.focus();
    });
    advance.id='roundAdvance';
    const hint=add(rounds,'p');
    hint.id='roundHint';hint.setAttribute('role','status');
    function startRound(data) {
      baseRound={number:data.round.number,name:data.round.name,items:new Map(data.answers.map(r=>[r.ref,r]))};
      name.value='';
      savedRound=candidate=null;
      undo=[];last=snapshot();
      hint.textContent='以第 '+baseRound.number+' 轮「'+baseRound.name+'」为基准。要取消收藏请选择“不选”。';
    }
    const answerFor=x=>{
      const changes=edits(x);
      return {ref:x.ref,vote:x.choice.value,note:x.note.value.trim(),
        ...(x.rank?{rank:x.rank}:{}),...(x.region?{region:x.region}:{}),
        ...(Object.keys(changes).length?{changes}:{})};
    };
    const meaning=x=>JSON.stringify([x.vote,x.note,x.rank||0,x.region?.frame,x.region?.box]);
    function compareRound() {
      const changed=[],answers=[];
      let cleared=false;
      for (const e of inputs) {
        const old=baseRound?.items.get(e.ref), row=answerFor(e);
        if (old && !row.vote) cleared=true;
        const different=old ? meaning(old)!==meaning(row) : !!row.vote;
        if (different) changed.push({e,old,row});
        if (row.vote) answers.push(different ? row : old);
      }
      return {changed,answers,cleared};
    }
    function updateRounds() {
      if (!canRound) return;
      const {changed,answers,cleared}=compareRound();
      const number=(baseRound?.number||0)+1;
      const ready=!!name.value.trim() && !save.disabled && !busy && !cleared && number<=999;
      heading.textContent='分轮收藏与换片 · 第 '+number+' 轮';
      stats.textContent=cleared?'已有意见不能改回未判定，请明确选择“不选”。':
        (baseRound?'对比「'+baseRound.name+'」 · ':'')+'已选 '+answers.filter(r=>r.vote==='keep').length+' 张 · '+changed.length+' 张改动';
      full.disabled=!ready || !changed.length;
      delta.disabled=full.disabled || !baseRound;
      advance.disabled=!savedRound || !ready || number>=999;
      save.textContent=baseRound||name.value.trim()?'下载本轮完整意见':'下载意见';
      differences.replaceChildren();
      if (!rounds.open) return;
      for (const {e,old,row} of changed) {
        const describe=a=>a?.vote?options[pack.role][a.vote]+(a.rank?' '+a.rank:''):'未判定';
        const label=['第 '+(e.idx+1)+' 张', describe(old)+' → '+describe(row)];
        if ((old?.note||'')!==row.note) label.push('备注变更');
        if (JSON.stringify(old?.region)!==JSON.stringify(row.region)) label.push('区域变更');
        make(differences,label.join(' · '),()=>focusFrame(e,e.choice));
      }
    }
    function invalidateRound() {
      candidate=savedRound=null;
      hint.textContent='';
    }
    name.oninput=()=>{invalidateRound();update();};
    rounds.ontoggle=updateRounds;
    const newVersion=()=>Array.from(crypto.getRandomValues(new Uint8Array(12)),x=>x.toString(16).padStart(2,'0')).join('');
    async function submitRound(kind) {
      if (busy || waiting || !canRound) return;
      if (!name.value.trim() || /[\p{C}\p{Zl}\p{Zp}]/u.test(name.value)) {
        rounds.open=true;
        hint.textContent='请为这一轮填写 1 至 32 个可见字符。';
        name.focus();return;
      }
      const {answers,changed}=compareRound();
      if (kind==='delta'?delta.disabled:full.disabled) {
        rounds.open=true;stats.tabIndex=-1;stats.focus();return;
      }
      if (!candidate) {
        const versions=answers.map(row=>row.version?row:{...row,version:newVersion(),
          parent:baseRound?.items.get(row.ref)?.version||null});
        candidate={schema:'pixcull.review.v2',batch:pack.batch,role:pack.role,
          round:{kind:'snapshot',name:name.value.trim(),number:(baseRound?.number||0)+1},answers:versions};
      }
      const original=candidate;
      const ids=new Set(changed.map(x=>x.e.ref));
      const doc=kind==='snapshot'?original:{...original,round:{...original.round,kind},
        answers:original.answers.filter(r=>ids.has(r.ref))};
      if (await writeReview(doc,'-R'+original.round.number+'-'+kind) && original===candidate) {
        if (kind==='snapshot') savedRound=original;
        hint.textContent=kind==='delta'?'已导出 '+doc.answers.length+' 张改动。请另存完整意见用于恢复。':
          '已导出第 '+original.round.number+' 轮完整意见。可再下载改动或开始下一轮。';
        updateRounds();
      }
    }
    last=snapshot();
    jump(0,false);
    function update() {
      const n = inputs.filter((x) => x.choice.value).length;
      const missing = inputs.some((x) => edited(x) && !x.choice.value);
      save.disabled = !n || missing || !!waiting || busy;
      find.inert=rounds.inert=!!waiting;
      back.disabled=!undo.length||!!waiting;
      before.disabled=!!waiting||at===0;
      after.disabled=!!waiting||at===inputs.length-1;
      mode.disabled=!!waiting;
      resume.disabled=!!waiting;
      inputs.forEach(paint);
      locate();
      updateRounds();
      state.textContent = missing ? '请为有备注或建议的照片选择意见' : n + ' / ' + inputs.length + ' 已判定';
      if (pack.quota) state.textContent+=' · 选中 '+inputs.filter(x=>x.choice.value==='keep').length+' / '+pack.quota;
    }
    // Only the recipient's own downloaded JSON can resume this exact batch.
    // Keep the file in memory until confirmation. Never replace a live choice.
    const resume = document.getElementById('resume');
    const apply = document.getElementById('restore');
    const message = document.getElementById('resumeStatus');
    const indexed = new Map(inputs.map((entry) => [entry.ref, entry]));
    let serial = 0;
    function resetResume(note = '') {
      ++serial;
      delete message.dataset.loading;
      apply.hidden = true;
      apply.onclick = null;
      message.textContent = note;
    }
    list.oninput = event => {
      if (!apply.hidden || message.dataset.loading)
        resetResume('本页意见已变化。需要继续时请重新选择文件。');
      delete message.dataset.loading;
      const prior=message.textContent;
      commit(inputs.find(e=>e.choice===event.target));
      if(prior.includes('本页意见已变化'))message.textContent=prior;
    };
    const manualVotes = textFallback(message.parentElement, '意见', 256*1024, loadVotes);
    resume.onchange = () => loadVotes(resume.files[0]);
    async function loadVotes(file) {
      if (resume.disabled) return;
      manualVotes.reset();
      resume.value = '';
      resetResume();
      if (!file) return;
      const turn = serial;
      message.textContent = '正在核对批次和角色…';
      message.dataset.loading = 'true';
      let content;
      try {
        if (!file.size || file.size > 256 * 1024) throw Error();
        content = await file.text();
        if (serial !== turn) return;
        const raw = JSON.parse(content);
        const data = channel ? await channel.load(raw) : raw;
        if (serial !== turn) return;
        const multi=data?.schema==='pixcull.review.v2';
        if (!data || (multi?!canRound:data.schema!=='pixcull.review.v1') ||
            data.batch !== pack.batch || data.role !== pack.role) {
          resetResume('请选择本批次、同一角色下载的意见。本页未变。');
          return;
        }
        if (multi && data.round?.kind==='delta')
          return resetResume('这是改动文件，请用同一轮的完整意见继续评片。');
        if (multi && (!data.round || Object.keys(data.round).length!==3 ||
            data.round.kind!=='snapshot' || !Number.isInteger(data.round.number) ||
            data.round.number<1 || data.round.number>=999 ||
            typeof data.round.name!=='string' || !data.round.name || data.round.name.length>32 ||
            data.round.name!==data.round.name.trim() || /[\p{C}\p{Zl}\p{Zp}]/u.test(data.round.name))) throw Error();
        if (Object.keys(data).length !== (multi?5:4) || !Array.isArray(data.answers) ||
            !data.answers.length || data.answers.length > inputs.length) throw Error();
        const seen = new Set(), pending = [];
        let different = 0;
        for (const row of data.answers) {
          const allowed=['ref','vote','note','rank','region',...(multi?['version','parent']:['changes'])];
          const valid=value=>typeof value==='string' && /^[a-f0-9]{24}$/.test(value);
          if (!row || Object.keys(row).some(k=>!allowed.includes(k)) ||
              (multi && (!valid(row.version) || (row.parent!==null && (!valid(row.parent) ||
                row.parent===row.version || data.round.number===1)))) ||
              !indexed.has(row.ref) ||
              seen.has(row.ref) || typeof row.vote !== 'string' ||
              !Object.prototype.hasOwnProperty.call(options[pack.role], row.vote) ||
              typeof row.note !== 'string' || row.note.length > 300 ||
              /[\u0000-\u001f\u007f-\u009f\u2028\u2029]/u.test(row.note)) throw Error();
          seen.add(row.ref);
          const local = indexed.get(row.ref);
          if ('rank' in row && (!pack.quota || row.vote!=='maybe'||!Number.isInteger(row.rank)||row.rank<1||row.rank>60)) throw Error();
          if ('region' in row) {
            const q=row.region?.box;
            if(!local.frame || row.region?.frame!==local.frame || Object.keys(row.region).length!==2 ||
               !Array.isArray(q)||q.length!==4||q.some(v=>!Number.isFinite(v)||v<0||v>1)||q[0]>=q[2]||q[1]>=q[3]) throw Error();
          }
          if ('changes' in row && (!row.changes || typeof row.changes !== 'object' ||
              Array.isArray(row.changes) || !Object.keys(row.changes).length ||
              Object.entries(row.changes).some(([key, val]) =>
                !Object.prototype.hasOwnProperty.call(proposals, key) || !proposals[key].slice(1).includes(val))))
            throw Error();
          if (!edited(local)) pending.push({ local, row });
          else if (local.choice.value !== row.vote || local.note.value.trim() !== row.note ||
              JSON.stringify(local.region)!==JSON.stringify(row.region||null) || local.rank!==(row.rank||null) ||
              Object.entries(local.changes).some(([k, control]) => control.value !== (row.changes?.[k] || '')))
            ++different;
        }
        if (multi && (baseRound || inputs.some(edited)))
          return resetResume('本页已有意见。请在新打开的同批次评片页恢复完整轮次，本页未变。');
        if (multi && pack.quota) {
          const ranks=data.answers.filter(a=>a.vote==='maybe').map(a=>a.rank).sort((a,b)=>a-b);
          if (ranks.some((v,i)=>v!==i+1)) throw Error();
        }
        if (pack.quota && inputs.filter(e=>e.choice.value==='keep').length+pending.filter(r=>r.row.vote==='keep').length>pack.quota) {
          resetResume('合并后将超过限选额度。请先换出照片。');
          return;
        }
        const conflicts = different ? ' · ' + different + ' 处分歧保留本页意见' : '';
        message.textContent = (pending.length ? '可补入 ' + pending.length + ' 张' : '没有可补入的空项') + conflicts;
        if (!pending.length) return;
        if (multi) message.textContent='第 '+data.round.number+' 轮「'+data.round.name+'」 · 可恢复 '+pending.length+' 张，恢复后开始下一轮。';
        apply.hidden = false;
        apply.onclick = () => {
          if (turn !== serial) return;
          if (pending.some(({ local }) => edited(local))) {
            resetResume('出现新意见，请重新选择文件。');
            return;
          }
          for (const {local, row} of pending) {
            local.choice.value = row.vote;
            local.note.value = row.note;
            local.rank=row.rank||null;local.region=row.region||null;
            for (const [key, val] of Object.entries(row.changes || {})) {
              local.changes[key].value = val;
              local.changes[key].closest('details').open = true;
            }
          }
          commit();
          if (multi) {startRound(data);rounds.open=true;}
          resetResume('已补入 ' + pending.length + ' 张' + conflicts + '。关闭前请下载最新意见。');
          update();
          if (multi) name.focus();
          else focusFrame(pending[0].local,pending[0].local.choice);
        };
      } catch {
        if (serial === turn) {
          if (content === undefined && file.size && file.size <= 256*1024) {
            resetResume('浏览器无法读取本机文件。可重选，或在下方粘贴意见 JSON。');
            manualVotes.open();
          } else resetResume('意见文件无效，请选择本页下载的 JSON 文件。本页未变。');
        }
      } finally {
        if (serial === turn) delete message.dataset.loading;
      }
    };
    update();
    save.onclick = () => {
      if (canRound && (baseRound || name.value.trim())) return submitRound('snapshot');
      const answers=inputs.filter(x=>x.choice.value).map(answerFor);
      return writeReview({schema:'pixcull.review.v1',batch:pack.batch,role:pack.role,answers},'');
    };
    async function writeReview(data,suffix) {
      if (busy || save.disabled) return false;
      busy=true;
      update();
      try {
        if (channel) data=await channel.save(data);
        const link=document.createElement('a');
        link.href=URL.createObjectURL(new Blob([JSON.stringify(data)],{type:'application/json'}));
        link.download='Review-'+pack.batch.slice(0,8)+suffix+'.json';
        link.click();
        setTimeout(()=>URL.revokeObjectURL(link.href),30000);
        return true;
      } catch {
        hint.textContent='未保存，请重试。';
        return false;
      } finally {
        busy=false;
        update();
      }
    }
  }
  function issue(pack) {
    if (pack?.schema === 'pixcull.device-pack.v1') {
      download(pack, 'PixCull-Sealed-' + pack.batch.slice(0, 8));
      return;
    }
    const html =
      `<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
    <meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src data:; style-src 'unsafe-inline'; script-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
    <title>PixCull · 离线评片</title><style>
    *{box-sizing:border-box}body{background:#101113;color:#e7e9ec;font:15px system-ui;margin:0 auto;max-width:1200px;padding:0 16px 36px;color-scheme:dark}
    header{display:flex;align-items:center;flex-wrap:wrap;gap:12px;padding:18px 0;position:sticky;top:0;background:#101113}strong{margin-right:auto}span,p{color:#b0b5bf}
    main{display:grid;gap:16px;grid-template-columns:repeat(auto-fit,minmax(min(100%,380px),1fr))}
    article{background:#1a1c20;border:1px solid #33373d;border-radius:12px;overflow:hidden;padding-bottom:12px}
    img{display:block;width:100%;height:min(52vh,500px);object-fit:contain;background:#0b0c0e}
    @media(max-width:520px){img{height:auto;max-height:52vh}header{padding:12px 0;gap:8px}p{line-height:1.5}}
    input,select,button{font:inherit;color:inherit;background:#24272e;border:1px solid #41454b;border-radius:7px;padding:10px;min-height:44px}
    select{flex:1;min-width:0}button:disabled{opacity:.6}button:focus-visible,input:focus-visible,select:focus-visible{outline:2px solid #b1e6d5;outline-offset:2px}
    label{display:flex;align-items:center;margin:12px}input{margin:0 12px;width:calc(100% - 24px)}button:enabled{background:#b1e6d5;color:#14261f;cursor:pointer}
    details{margin:0 0 16px;border:1px solid #393d44;border-radius:10px;padding:0 12px;background:#191b20}
    summary{cursor:pointer;padding:13px 0;font-weight:600}summary:focus-visible{outline:2px solid #b1e6d5}
    .resumeFile{position:relative;justify-content:center;min-height:44px;border:1px solid #777e89;border-radius:7px;margin:0;cursor:pointer}
    .resumeFile input{position:absolute;inset:0;margin:0;width:100%;height:100%;opacity:0;cursor:pointer}
    .resumeFile:focus-within{outline:2px solid currentColor;outline-offset:2px}
    details p{margin:10px 0;line-height:1.5}
    article details{margin:10px 0 0}article details label{display:flex;align-items:center;justify-content:space-between;gap:4px;margin:8px 0}article details select{min-width:0;max-width:70%}
    details button{margin-bottom:12px}article select{scroll-margin-top:120px}header{z-index:1}
    @media(prefers-color-scheme:light){body,header{background:#f4f5f7;color:#20242a;color-scheme:light}
    article,details{background:white;border-color:#cfd4d8}input,select,button{background:#fff;border-color:#adb6bc}
    span,p{color:#49535a}button:enabled{background:#155946;color:white}input:focus-visible,select:focus-visible,
    summary:focus-visible,button:focus-visible{outline-color:#155946}}
    [hidden]{display:none!important}article{min-width:0;scroll-margin-top:140px}
    nav,.tools{display:flex;flex-wrap:wrap;gap:8px;margin:12px 0;align-items:center}
    nav{position:sticky;bottom:0;z-index:2}nav section{flex-basis:100%;border:1px solid #858b94;border-radius:10px;padding:10px;display:flex;gap:6px;flex-wrap:wrap}
    nav section p{width:100%;margin:0 0 5px}nav section select{min-width:138px}
    h2{font-size:14px;letter-spacing:.02em;margin:12px}article small{display:block;margin:6px 12px}
    .localText:not([hidden]){display:grid;margin:12px;gap:8px;min-width:0}
    .localText textarea{font:13px system-ui;min-width:0;width:100%;border-radius:8px;background:#14161a;border:1px solid #697482;padding:10px;color:#ebedf1;resize:vertical}
    .localText textarea:focus-visible{outline:2px solid #b1e6d5}
    .previewInfo{margin:12px;font-variant-numeric:tabular-nums;overflow-wrap:anywhere}
    .previewInfo summary{font-size:13px;line-height:1.5;min-height:44px;padding:12px 0;color:#d5dfed;cursor:pointer}
    .previewInfo small{margin:0 0 12px;line-height:1.6;color:#bcc4cf}
    .resumeFile.detailFile{margin:12px}
    summary:focus-visible{outline:2px solid #b1e6d5;outline-offset:2px}
    @media(prefers-color-scheme:light){
      .previewInfo summary{color:#263541}
      .previewInfo small{color:#475764}
      .localText textarea{background:#f6f8fa;border-color:#8c99a2;color:#20242a}
      summary:focus-visible,.localText textarea:focus-visible{outline-color:#155946}
    }
    #reviewControls nav section button:not(.confirmSwap),#reviewControls nav>button:not([aria-pressed=true]){
      background:transparent;color:inherit;border-color:#818b96
    }
    #reviewControls nav button{cursor:pointer}
    #reviewControls nav button:disabled{cursor:default;opacity:.55}
    #reviewControls nav section button{flex:1 1 auto;font-size:14px}
    #reviewControls nav section{gap:10px 6px}
    @media(min-width:621px){
      #reviewControls nav section:not([hidden]):has(.swapPreview){display:grid;align-items:center;
        grid-template-columns:repeat(3,minmax(0,1fr));gap:12px;padding:16px}
      #reviewControls nav section p{grid-column:1 / 3;margin:0}
      #reviewControls nav section .swapPreview{grid-column:1 / -1;gap:12px}
      #reviewControls .swapPreview img{height:clamp(100px,20vh,220px)}
    }
    .swapPreview{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:8px;flex-basis:100%;font-size:13px}
    .swapPreview figure{margin:0;display:grid;gap:5px;text-align:center}
    .swapPreview img{width:100%;height:clamp(56px,11vh,112px);border-radius:6px;object-fit:contain}
    nav section:has(.swapPreview){max-height:60vh;overflow:auto;overscroll-behavior:contain}
    @media(max-width:620px){nav section:has(.swapPreview){max-height:calc(100dvh - 126px)}}
    .photo{overflow:auto;background:#0b0c0e;display:flex;align-items:center;max-height:55vh}
    .singleReview .photo:not(.zoom):not(.marking){touch-action:pan-y pinch-zoom;user-select:none}
    nav output{font-size:13px;font-variant-numeric:tabular-nums;white-space:nowrap}
    .photo>div{position:relative;flex:none;margin:auto;max-width:100%;line-height:0}
    .photo img{height:auto;max-height:52vh;width:auto;max-width:100%}
    .photo.zoom{display:block}.photo.zoom>div{width:190%;max-width:none}.photo.zoom img{max-height:none;width:100%}
    .photo b{position:absolute;pointer-events:none;outline:2px solid #fff;box-shadow:0 0 0 3px #163528;background:#b1e6d533}
    .tools{padding-inline:12px}.tools label{margin:0;width:calc(50% - 5px);display:grid;gap:4px}
    .tools input{width:100%;margin:0}article input[type=file]{min-width:0}
    @media(max-width:620px){body{padding:0 10px calc(110px + env(safe-area-inset-bottom))}nav{position:fixed;left:0;right:0;background:Canvas;color:CanvasText;margin:0;padding:10px;gap:5px;box-shadow:0 -1px #82868b}
      nav{padding-bottom:max(10px,env(safe-area-inset-bottom))}
      nav output{flex-basis:100%;text-align:center}
      nav>button{flex:1;font-size:14px;padding-inline:4px}header{position:static}nav section{max-height:45vh;overflow:auto}}
    #reviewControls select{
      appearance:none;-webkit-appearance:none;height:44px;min-height:44px;
      padding-inline-end:32px;cursor:pointer;
      background-image:linear-gradient(45deg,transparent 50%,currentColor 50%),
        linear-gradient(135deg,currentColor 50%,transparent 50%);
      background-position:calc(100% - 17px) 51%,calc(100% - 12px) 51%;
      background-size:5px 5px;background-repeat:no-repeat
    }
    #reviewControls summary{min-height:44px}
    #reviewControls :is(input,select,textarea){font-size:16px}
    @media(forced-colors:active){#reviewControls select{appearance:auto;background-image:none}}
    #reviewFind,#reviewRounds{padding:0 14px;overflow-wrap:anywhere}
    #reviewFind label,#reviewRounds label{display:grid;gap:6px;margin:12px 0;font-size:14px}
    #reviewFind input,#reviewRounds input{width:100%;min-width:0;margin:0;font-size:16px}
    #roundChanges,.reviewHits{max-height:34vh;overflow:auto;overscroll-behavior:contain;scroll-padding:6px;display:grid;gap:8px}
    #roundChanges:not(:empty),.reviewHits:not(:empty){padding:4px;margin:10px -4px 16px}
    .reviewHits>div{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:8px;padding:12px;border-radius:8px;background:#23262c}
    .reviewHits strong,.reviewHits small{grid-column:1/-1;line-height:1.5}
    .reviewHits button,#roundChanges button,.reviewActions button:not(:first-child){color:inherit;background:transparent;border-color:#737d8b;font-size:14px}
    #roundChanges button{text-align:left;font-variant-numeric:tabular-nums}
    .reviewActions{display:flex;gap:8px;flex-wrap:wrap}
    .reviewActions button{flex:1 1 max-content;font-size:14px;min-width:0}
    #roundHint:empty{display:none}
    #roundHint{line-height:1.6}
    #reviewRounds[open]{padding-bottom:12px}
    #reviewControls :focus-visible{outline:2px solid #b1e6d5;outline-offset:2px}
    #reviewControls :is(input,select,button,summary,h2){scroll-margin-block:130px 100px}
    #reviewControls article:focus-within{border-color:#b1e6d5}
    header{z-index:3}
    @media(prefers-color-scheme:light){
      .reviewHits>div{background:#edf1f4}
      #reviewControls :focus-visible{outline-color:#155946}
      #reviewControls article:focus-within{border-color:#155946}
    }
    @media(max-width:620px){
      #reviewFind,#reviewRounds{padding-inline:10px}
      #reviewControls :is(input,select,button,summary,h2){scroll-margin-block:16px calc(110px + env(safe-area-inset-bottom))}
    }
    @media(forced-colors:active){#reviewControls :focus-visible{outline-color:Highlight}}
    #readerGate {max-width:540px;margin:9vh auto;line-height:1.7;overflow-wrap:anywhere}
    #readerGate button{width:100%}#readerStatus{font-variant-numeric:tabular-nums}
    </style>${pack ? '' : `<section id="readerGate"><small>PixCull　/　离线交接</small>
    <h1>在这台浏览器评片</h1>
    <p>只打开摄影师提供的可信配对页。请保留这个文件，用同一浏览器和用户配置重新打开。</p>
    <button id="getPair" disabled>创建并下载配对文件</button>
    <p>只把配对文件交给摄影师。私钥留在本浏览器，清除网站数据后将无法打开原加密包。</p>
    <p id="readerStatus" role="status"></p>
    <label class="resumeFile">打开加密评片包<input id="encryptedInput" type="file" accept=".json" disabled></label></section>`}
    <div id="reviewControls" ${pack ? '' : 'hidden'}><header></header><p>关闭前请下载意见，不会联网或自动保存。可将下载的 JSON 文件交给摄影师。</p>
    <details><summary>继续上次评片</summary><p id="resumeHelp">选择同批次的意见，只补入空项，保留本页选择和备注。</p>
    <label class="resumeFile">选择上次下载的意见
    <input type="file" id="resume" accept=".json,application/json" aria-describedby="resumeHelp"></label>
    <p role="status" id="resumeStatus"></p><button type="button" hidden id="restore">补入空项</button></details><main></main></div>
    <script>${pack ? `(${offline.toString()})(${JSON.stringify(pack).replaceAll('<', '\\u003c')})` : `(${reader.toString()})(${offline.toString()})`}<` +
      '/script></html>';
    const link = node('a');
    link.href = URL.createObjectURL(new Blob([html], { type: 'text/html;charset=utf-8' }));
    link.download = pack ? 'PixCull-' + pack.batch.slice(0, 8) + '.html' : 'PixCull-Reader.html';
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 30000);
  }
  const feedbackMic = $('feedbackSpeak'), cue = $('feedbackListening');
  const keyboardHint = cue.textContent;
  let cancelLookup = null;
  function cancelDictation(note = '') {
    cancelLookup?.(note);
  }
  sheet.addEventListener('cancel', (e) => {
    if (cancelLookup) {
      e.preventDefault();
      cancelDictation('已取消收音。');
    }
  });
  document.addEventListener('visibilitychange', () => {
    if (document.hidden) cancelDictation('已停止收音，请重新说或输入序号。');
  });
  document.addEventListener('pc-audio-suspended',()=>cancelDictation('音频发送已暂停，请输入序号。'));
  async function dictateFeedback(applicable, find) {
    if(audioSuspended){
      cue.textContent='音频发送已暂停。可输入序号或在助手中解除暂停。';
      return;
    }
    if (cancelLookup) return cancelDictation('已取消，这句未使用。');
    if (!applicable() || voiceSession || playback) {
      cue.textContent = '请先停止其他语音并重新核对本批次。';
      return;
    }
    $('feedbackDiff').replaceChildren();
    let stream, ctx, processor, source, timer, turn;
    const controller = new AbortController(), blocks = [];
    const current = () => !audioSuspended && cancelLookup === finish && applicable();
    const unwatch=watchMicrophone(()=>finish('麦克风权限已撤回。请改用键盘。'));
    function release() {
      clearTimeout(timer);
      for (const track of stream?.getTracks() || []) {
        track.onended = track.onmute = null;
        track.stop();
      }
      stream = null;
      processor?.disconnect();
      source?.disconnect?.();
      ctx?.close()?.catch?.(() => {});
      ctx = processor = source = null;
      blocks.length = 0;
    }
    function finish(message = keyboardHint) {
      if (cancelLookup !== finish) return;
      cancelLookup = null;
      unwatch();
      controller.abort();
      if (turn) api('voiceCancel', {voiceTurn: turn}).catch(() => {});
      release();
      press(feedbackMic, false);
      feedbackMic.textContent = '说出序号';
      cue.textContent = message || keyboardHint;
    }
    cancelLookup = finish;
    press(feedbackMic, true);
    feedbackMic.textContent = '取消收音';
    cue.textContent = '等待麦克风授权。可随时取消。';
    timer = setTimeout(() => finish('授权等待超时。可重新点击或用键盘。'), 20000);
    try {
      const granted = await navigator.mediaDevices.getUserMedia({
        audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true },
      });
      if (!current()) {
        for (const t of granted.getTracks()) t.stop();
        return finish();
      }
      stream = granted;
      const track = stream.getAudioTracks()[0];
      track.onended = track.onmute = () => finish('输入中断，这句未使用。');
      ctx = new AudioContext();
      const frames = voiceFrames(ctx.sampleRate);
      await ctx.resume();
      if (!current()) return finish();
      clearTimeout(timer);
      timer = setTimeout(() => finish('未听到完整序号，请重说或用键盘。'), 6500);
      cue.textContent = '正在听 · 请说“第一条”或“第一处冲突”，说完稍停。';
      processor = ctx.createScriptProcessor(ctx.sampleRate > 32000 ? 2048 : 1024, 1, 1);
      let voiced = 0, quiet = 0;
      processor.onaudioprocess = async (e) => {
        if (turn || !current()) return;
        const slices = frames.push(e.inputBuffer.getChannelData(0), e.playbackTime);
        if (!slices) return finish('收音间断，这句未使用。');
        for (const audio of slices) {
          if (blocks.length >= 93) return finish('超过 6 秒，请缩短指令。');
          const pcm = Int16Array.from(audio, x => Math.max(-32768, Math.min(32767, x * 32768)));
          blocks.push(pcm);
          if (pcm.some(x => Math.abs(x) > 500)) { voiced++; quiet = 0; }
          else if (voiced) ++quiet;
          if (quiet < 8) continue;
          if (voiced < 3) return finish('声音太短，请再说一次。');
          const packet = encodeVoice(blocks);
          release();
          cue.textContent = '已停止收音，正在本机识别…';
          feedbackMic.textContent = '取消识别';
          timer = setTimeout(() => finish('识别超时，请输入序号。'), 15000);
          try {
            turn = Array.from(crypto.getRandomValues(new Uint8Array(16)), n =>
              n.toString(16).padStart(2,'0')).join('');
            const reply = await api('hear', {pcm: packet, voiceTurn: turn,
              speechLanguage: 'zh'}, controller.signal);
            if (!current()) return finish();
            turn = null;
            if (reply.cancelled || !reply.text || spokenStop(reply.text))
              return finish('没有定位意见，仍可使用键盘。');
            finish('仅查看匹配项，不改变勾选。');
            find(reply.text);
          } catch { finish('本机识别不可用，请输入序号。'); }
          return;
        }
      };
      source = ctx.createMediaStreamSource(stream);
      source.connect(processor);
      processor.connect(ctx.destination);
    } catch { finish('无法使用麦克风，仍可输入序号。'); }
  }
  const retry = $('exchangeRetry'), recovery = $('exchangeRecovery');
  function clear() {
    generation++;
    retry.onclick = null;
    retry.disabled = false;
    recovery.hidden = true;
    file.disabled = false;
    $('feedbackLookup').hidden = true;
    cancelDictation();
    feedbackMic.onclick = null;
    cue.textContent = keyboardHint;
    $('feedbackQuery').value = '';
    $('feedbackQuery').onkeydown = $('feedbackQuery').oninput = $('feedbackFind').onclick = null;
    $('feedbackDiff').replaceChildren();
    $('exchangeRows').removeAttribute('aria-busy');
    $('exchangeRows').replaceChildren();
    accept.disabled = true;
    accept.onclick = null;
    text('exchangeHint', '');
    text('exchangeCount', '');
  }
  $('feedbackClear').onclick = $('exchangeDiscard').onclick = () => {
    clear();
    file.value = '';
    const caption = file.nextElementSibling;
    caption.title = caption.textContent = file.dataset.caption;
    text('exchangeHint', '已清除本页待核对意见，项目和原文件未变。');
    file.focus();
  };
  function audienceChoice() {
    const indices = audience.value
      ? all('#audiencePicks [aria-pressed="true"]').map((b) => Number(b.dataset.index)) : [...chosen];
    const prior = audience.value && previousBatches.find((b) => b.audience === audience.value && b.active);
    return { indices, prior };
  }
  function renderScopes(indices, prior) {
    const body = $('audienceGrid');
    body.replaceChildren();
    text('audienceDelta', '');
    const selected = audience.value;
    if (!selected || job.brief?.revision !== job.revision) return;
    const current = new Set(issuedScopes[selected] || []), pending = new Set(indices);
    if (prior?.outdated) text('audienceDelta', '旧批准已失效，请重新逐张确认。');
    else if (prior) {
      const same = indices.filter((i) => current.has(i)).length;
      const outside = [...current].filter((i) => !chosen.has(i)).length;
      text('audienceDelta', '新版保留 ' + same + ' 张 · 增加 ' + (indices.length - same) +
        ' 张 · 移除 ' + (current.size - same) + ' 张' +
        (outside ? '（含选区外 ' + outside + ' 张）' : ''));
    }
    for (const b of all('#audiencePicks button')) {
      const i = Number(b.dataset.index), tr = node('tr');
      const title = node('th', job.rows[i].name);
      title.scope = 'row';
      tr.append(title);
      for (const col of ['family', 'brand', 'private']) {
        const exists = issuedScopes[col]?.includes(i);
        const td = node('td', exists ? '已生成' : '未含');
        if (col === selected) {
          td.className = 'scopePreview';
          td.textContent = pending.has(i) ? (exists ? '保留' : '新增') : (exists ? '移除' : '未选');
          td.setAttribute('aria-label', '预演 · ' + td.textContent);
        }
        tr.append(td);
      }
      body.append(tr);
    }
  }
  function scope() {
    const { indices, prior } = audienceChoice();
    renderScopes(indices, prior);
    $('audienceReason').hidden = !prior;
    text('audienceStatus', !audience.value ? '' :
      job.brief?.revision !== job.revision ? '请先确认最新拍摄清单与禁发项。' :
      !$('audiencePicks').childElementCount ? '当前选区没有已批准照片。' :
      prior ? '将替换批次 ' + prior.batch.slice(0, 8) + '，旧版将停止接收意见。' : '本次未勾选的照片不会进入离线包。');
    const compact = !$('compactRow').hidden && $('compactPack').checked;
    text('exchangeScope', (recipient.value === 'editor' ? '普通交接 · 图库选区 ' : '当前选择 ') + indices.length + ' 张 · 每批最多 60 张 · 长边 ' + (compact ? '360' : '960') + ' 像素以内');
    $('exchangeCreate').disabled = !indices.length || indices.length > 60 || recipient.disabled ||
      (deviceMode.checked && !target.value) || (!!prior && !note.value.trim());
  }
  let lastTriage=null;
  function drawInbox(inbox) {
    const rows=$('inboxRows');
    rows.replaceChildren();
    $('feedbackInbox').hidden=!inbox?.entries?.length;
    if ($('feedbackInbox').hidden) return;
    const {entries,open}=inbox;
    text('inboxHeading','意见待办 · '+open+' 条未解决 / '+entries.length+' 条');
    text('inboxStatus','');
    $('inboxUndo').hidden=lastTriage!==job.id+':'+job.revision;
    const groups=new Map();
    const states={resolved:'已解决',pending:'待处理',reopened:'重新打开'};
    const render=(parent,entry)=>{
      const label=node('label',null,'pcCheck'), check=node('input');
      check.type='checkbox';check.value=entry.id;
      const who=roles[entry.role]+' · '+entry.source;
      const info=node('div');
      info.append(node('strong',job.rows[entry.i].name+' · '+states[entry.status]+' · '+votes[entry.vote]),
        node('small',who),node('span',entry.note||'无备注'));
      if (entry.priorNote) info.append(node('small','此前 · '+entry.priorNote));
      label.append(check,info);
      parent.append(label);
    };
    for(const e of entries) {
      if(!e.group) {render(rows,e);continue;}
      if(!groups.has(e.group)) groups.set(e.group,[]);
      groups.get(e.group).push(e);
    }
    for (const group of groups.values()) {
      const section=node('details',null,'pcPanel'), choices=[...new Set(group.map(e=>votes[e.vote]))];
      const differs=new Set(group.map(e=>e.instruction)).size>1;
      const detail=choices.length>1?'有分歧 · ':differs?'备注或调整不同 · ':'';
      section.append(node('summary',job.rows[group[0].i].name+' · '+group.length+' 条 · '+
        detail+choices.join(' / ')));
      for(const e of group)render(section,e);
      section.open=differs;
      rows.append(section);
    }
    const buttons=all('#inboxActions button[data-mode]');
    const checked=()=>[...rows.querySelectorAll('input:checked')].map(c=>c.value);
    rows.onchange=()=>{
      const ids=new Set(checked()), n=ids.size;
      const selected=entries.filter(e=>ids.has(e.id)), byFrame=new Map();
      const differs=selected.some(e=>{
        if(!byFrame.has(e.i)) byFrame.set(e.i,e.instruction);
        return byFrame.get(e.i)!==e.instruction || e.vote!==selected[0].vote;
      });
      const groupsChosen=new Set(selected.map(e=>e.group));
      for(const b of buttons) {
        const op=b.dataset.mode;
        b.disabled=!n ||
          (op==='group'&&(n<2||selected.some(e=>e.group||e.i!==selected[0].i))) ||
          (op==='split'&&(groupsChosen.size!==1||groupsChosen.has(null))) ||
          (op==='resolve'&&(differs||selected.some(e=>e.status==='resolved'))) ||
          (op==='reopen'&&selected.some(e=>e.status!=='resolved'));
      }
      text('inboxStatus',n?'已勾选 '+n+' 条'+(differs?' · 意见、标注或调整不同，请分别处理。':''):'');
    };
    rows.onchange();
    const uid=job.id,rev=job.revision;
    const perform=async mode=>{
      if(job?.id!==uid||job.revision!==rev) {text('inboxStatus','项目已变化，请重新打开。');return;}
      const undo=mode==='undo';
      try {
        await mutate(undo?'undo':'exchangeTriage',undo?{}:{mode,targets:checked()});
        lastTriage=undo?null:job.id+':'+job.revision;
        clear();
        await history();
        if (sheet.open) $('inboxHeading').focus();
      } catch(error) {text('inboxStatus',error.message);}
    };
    for (const b of buttons) b.onclick=()=>perform(b.dataset.mode);
    $('inboxUndo').onclick=()=>perform('undo');
  }
  async function history() {
    const id = job.id, request = ++historyRequest,
      data = await api('exchangeList');
    if (job?.id !== id || !sheet.open || request !== historyRequest) return;
    devices = data.devices || [];
    refreshDevices();
    previousBatches = data.batches;
    refreshRush(data.rushPlans || []);
    drawInbox(data.inbox);
    issuedScopes = data.scopes || {};
    scope();
    const box = $('exchangeHistory');
    box.replaceChildren();
    if (!data.batches.length) box.append(node('small', '尚无交接记录'));
    for (const item of data.batches) {
      const line = node('div', null, 'pcPanel'),
        head = node('div', null, 'pcRow');
      head.append(
        node('strong', ({ family: '家属', brand: '品牌', private: '私人' }[item.audience] ||
          (item.urgent ? '快修 · 修图师' : roles[item.role])) + ' · ' + item.batch.slice(0, 8)),
        node(
          'small',
          '项目版本 ' +
            item.issued +
            ' · ' +
            (item.device ? '已加密 · ' + item.device.slice(0, 8) + ' · ' : '') +
            (item.blocked ? '接收端停用' : item.retired ? '已替换' : !item.active ? '已停用' :
              item.outdated ? '旧批准版本' : item.count + ' 张') +
            ' · 已采纳 ' +
            item.votes.length +
            (item.contract?' · 合同 '+item.contract.code+' · 共限 '+item.contract.limit+' 张':''),
        ),
      );
      if (item.active)
        head.append(
          button('停用批次', async () => {
            if (!confirm('以后将拒收该批次的意见。已采纳的记录仍会保留。')) return;
            const session = opening, previous = generation;
            const reason = item.audience ? prompt('撤回说明（仅留本机，可留空）', '') : '';
            if (reason === null) return;
            await api('exchangeRevoke', { batch: item.batch, confirm: true, reason });
            if (session !== opening || !sheet.open || job?.id !== id) return;
            if (previous === generation) clear();
            if (item.urgent) resetRush();
            await history();
          }),
        );
      line.append(head);
      if (item.urgent) line.append(node('small', item.purpose + ' · 截止 ' +
        item.due.replace('T',' ') + (item.outdated ? ' · 已失效，不再接受意见' : '')));
      if (item.details && item.active && item.issued === job.revision) {
        const range = node('select');
        range.setAttribute('aria-label','选择要补发细节的照片');
        for (const r of item.details) range.add(new Option(job.rows[r.i].name,r.ref));
        const get = button('保存细节文件', async () => {
          const ref=range.value, uid=job.id, turn=opening;
          get.disabled=true;
          try {
            const data=await api('exchangeDetail',{batch:item.batch,ref});
            if (uid===job?.id && turn===opening && sheet.open && range.value===ref)
              download(data,'PixCull-Detail-'+item.batch.slice(0,8)+'-'+ref.slice(0,6));
          } finally {get.disabled=false;}
        });
        const extra=node('div',null,'pcRow');
        extra.append(range,get);
        line.append(extra);
      }
      if (item.reason) line.append(node('p', '替换说明 · ' + item.reason));
      if (item.withdrawal) line.append(node('p', '撤回说明 · ' + item.withdrawal));
      if (item.active && !item.outdated && job.directory) {
        const panel = sourceRelink(item.batch, async () => {
          clear();
          text('exchangeHint', '已重联所选原片，可在工作台撤销。请重新导入待核意见。' +
            (job.scoresOffline ? ' 其余原片仍离线，暂不生成复核表。' : ''));
          await history();
        });
        line.append(panel);
      }
      for (const v of item.votes)
        line.append(node('p', job.rows[v.i].name + ' · ' + votes[v.vote] +
          (v.role === 'assistant' && v.adopted === false ? ' · 仅记录，未改判' : '') +
          Object.entries(v.changes || {}).map(([key, val]) =>
            ' · ' + ({ mark: '星级', flag: '旗标', aspect: '裁切' })[key] + ' ' +
            ({ clear: '清空', original: '原始比例', '⚑': '留用' }[val] || val) +
            (v.decisions[key] === 'incoming' ? '（已采用）' : '（保留本机）')).join('') +
          (v.round?' · 第 '+v.round.number+' 轮「'+v.round.name+'」':'')+
          (v.rank ? ' · 候补 '+v.rank : '') + (v.region?' · 已标区域':'') + '　' + v.note));
      box.append(line);
    }
  }
  $('exchangeOpen').onclick = () =>
    safe(async () => {
      ++opening;
      clear();
      deviceMode.disabled = target.disabled = $('deviceFile').disabled = false;
      recipient.disabled = audience.disabled = note.disabled = false;
      audience.value = '';
      $('compactPack').checked = false;
      $('pickQuota').value = '';
      $('reviewContract').value=$('reviewLimit').value='';
      $('contractTerms').open=false;
      previousBatches = [];
      $('feedbackInbox').hidden=true;
      issuedScopes = {};
      $('audienceMap').open = false;
      recipient.onchange();
      file.value = '';
      scope();
      $('exchangeHistory').replaceChildren();
      sheet.showModal();
      await history();
    });
  sheet.addEventListener('close', () => {
    ++opening;
    ++historyRequest;
    ++pairingTurn;
    devices = [];
    for (const el of scopeInputs) el.value = '';
    target.replaceChildren();
    $('deviceName').value = $('deviceFile').value = '';
    $('deviceList').replaceChildren();
    $('deviceSetup').open = false;
    clear();
    resetRush(true);
    refreshRush([]);
    previousBatches = [];
    $('audiencePicks').replaceChildren();
    note.value = audience.value = '';
    $('exchangeHistory').replaceChildren();
  });
  let rushTurn = 0;
  const savedRush = $('rushSaved');
  let schedules = [], rushRecovery = null;
  function refreshRush(plans) {
    schedules = plans;
    savedRush.replaceChildren(new Option('使用图库选区',''));
    for (const entry of schedules) {
      const plan = entry.schedule;
      savedRush.add(new Option(plan.due.replace('T',' ') + ' · ' + plan.indices.length +
        ' 张 · ' + entry.stamp.slice(0,6),entry.stamp));
    }
    $('rushSavedLabel').hidden = !plans.length;
    if (rushRecovery && !plans.some(row => row.stamp === rushRecovery.stamp)) {
      resetRush(true);
      text('rushStatus','此计划已停用或批准发生变化，请重新核对。');
    }
    savedRush.value = rushRecovery?.stamp || '';
  }
  function rushRange() {
    text('rushScope',rushRecovery ? '恢复计划 · 原片 ' + rushRecovery.schedule.indices.map(i=>i+1).join('、') +
      '。仅适用于快修分包，图库选区保持不变。' : '使用当前图库选区 · ' + chosen.size + ' 张');
  }
  savedRush.onchange = () => {
    const selected = schedules.find(row => row.stamp === savedRush.value);
    resetRush(true);
    $('rushDesk').open = true;
    if (selected) {
      rushRecovery = selected;
      savedRush.value = selected.stamp;
      const plan = selected.schedule;
      $('rushDue').value = plan.due;
      $('rushSize').value = String(plan.size);
      $('rushFast').value = plan.fast.map(i => i+1).join(' ');
      $('rushDeadlines').value = plan.deadlines.map(([i,date]) => (i+1)+','+date).join('\n');
      $('rushEarlier').open = plan.deadlines.length > 0;
    }
    rushRange();
    if (selected) $('rushPlan').click();
  };
  function resetRush(full = false) {
    ++rushTurn;
    $('rushParts').replaceChildren();
    text('rushStatus', '');
    $('rushPlan').disabled = false;
    if (full) {
      rushRecovery = null;
      savedRush.value = '';
      $('rushDesk').open = $('rushEarlier').open = false;
      $('rushFast').value = $('rushDue').value = $('rushDeadlines').value = '';
      rushRange();
      $('rushSize').value = '1';
    }
  }
  for (const key of ['rushDue', 'rushSize', 'rushFast','rushDeadlines']) $(key).oninput = () => {
    resetRush();
    if (rushRecovery) text('rushStatus','修改参数将创建独立计划。原计划仍可从列表恢复。');
  };
  $('rushPlan').onclick = async () => {
    resetRush();
    const turn = rushTurn, id = job.id, revision = job.revision;
    const live = () => turn === rushTurn && sheet.open && job?.id === id && recipient.value === 'editor';
    const lines = $('rushDeadlines').value.trim().split(/\r?\n/).filter(row=>row.trim());
    const deadlines = lines.map(line => {
      const match = line.trim().match(/^([1-9]\d*)\s*[,，]\s*(\d{4}-\d\d-\d\d[T ]\d\d:\d\d)$/);
      return match ? [Number(match[1])-1, match[2].replace(' ','T')] : null;
    });
    if (deadlines.includes(null)) return text('rushStatus','第 '+(deadlines.indexOf(null)+1)+
      ' 条独立截止时间格式有误，例 2,2028-05-04T13:30。');
    const params = { indices: rushRecovery?.schedule.indices || [...chosen], deadlines,
      due: $('rushDue').value, size: Number($('rushSize').value),
      fast: $('rushFast').value.trim().split(/\s+/).filter(Boolean).map(n => /^[1-9]\d*$/.test(n) ? Number(n) - 1 : -1) };
    if (!params.due) return text('rushStatus', '请选择本地截止时间。');
    $('rushPlan').disabled = true;
    text('rushStatus', '核对批准范围…');
    try {
      const data = await api('rushPreview', params);
      if (!live()) return;
      const pending = data.parts.filter(part => part.state === 'pending').length;
      text('rushStatus', (rushRecovery && data.stamp === rushRecovery.stamp ? '已恢复 · ' : '') +
        (new Date(data.due) < new Date() ? '已过截止时间 · ' : '') +
        data.parts.length + ' 包 · ' + pending + ' 包待生成。生成记录不代表已收到文件。');
      data.parts.forEach((part, index) => {
        const row = node('div', null, 'pcRow');
        const label = (part.priority === 'urgent' ? '急件' : '普通') + ' · 第 ' + (index + 1) + ' 包';
        const date = part.due.replace('T',' ');
        row.dataset.priority = part.priority;
        row.dataset.state = part.state;
        const details = node('div');
        details.append(node('strong',label),node('small',date +
          (new Date(part.due)<new Date() ? ' · 已过期' : ' 前') + ' · 原片 ' +
          part.indices.map(i => i + 1).join('、')));
        row.append(details);
        if (part.state === 'revoked') row.append(node('small', '已停用'));
        else row.append(button(part.state === 'ready' ? '再次下载' : '生成预览', async () => {
          if (!live() || job.revision !== revision || !confirm(label + ' · ' + date + ' · 原片 ' +
            part.indices.map(i=>i+1).join('、') + '。确认仅生成已批准的快修预览？')) return;
          for (const el of all('#rushParts button')) el.disabled = true;
          try {
            const pack = await api('rushIssue', { ...params, part: index, stamp: data.stamp, confirm: true });
            if (!live() || job.revision !== revision) return;
            issue(pack);
            await history();
            if (live()) $('rushPlan').click();
          } catch (err) {
            if (live()) text('rushStatus', err.message + '。请重新核对快修计划。');
          }
        }));
        $('rushParts').append(row);
      });
    } catch (err) {
      if (live()) text('rushStatus', err.message);
    } finally {
      if (live()) $('rushPlan').disabled = false;
    }
  };
  $('exchangeCreate').onclick = () =>
    safe(async () => {
      const el = $('exchangeCreate'), session = opening, id = job.id, revision = job.revision;
      const current = () => sheet.open && session === opening && job?.id === id;
      const { indices, prior } = audienceChoice();
      if (prior && !confirm($('audienceDelta').textContent + '\n生成新版并停用旧批次的意见回传？已发出的预览无法收回。')) return;
      const device = deviceMode.checked ? target.value : undefined;
      if (deviceMode.checked && !device) return;
      deviceMode.disabled = target.disabled = $('deviceFile').disabled = true;
      el.disabled = recipient.disabled = audience.disabled = note.disabled = true;
      for (const btn of all('#audiencePicks button')) btn.disabled = true;
      try {
        const quota = $('pickQuota');
        if (!$('quotaRow').hidden && (!quota.checkValidity() || Number(quota.value)>indices.length)) {
          quota.focus();
          throw Error('请填写 1 至本批照片数之间的整数，或留空取消限选。');
        }
        const code=$('reviewContract'),limit=$('reviewLimit');
        const linked=!$('quotaRow').hidden && !!(code.value || limit.value || limit.validity.badInput);
        if (linked && (!code.value || !code.checkValidity() || !limit.value || !limit.checkValidity())) {
          $('contractTerms').open=true;
          (!code.value || !code.checkValidity()?code:limit).focus();
          throw Error('请填入 1–24 位字母、数字、下划线或短横线的代号和 1–9999 张合同总数。');
        }
        text('exchangeHint', '正在逐张生成 ' + indices.length + ' 张离线预览…');
        const pack = await api('exchangeIssue', { indices, role: recipient.value, device,
          ...(linked?{contract:{code:code.value,limit:Number(limit.value)}}:{}),
          ...(!$('quotaRow').hidden && quota.value ? {quota: Number(quota.value)} : {}),
          ...(!$('compactRow').hidden && $('compactPack').checked ? {compact:true} : {}),
          audience: audience.value || undefined, replaces: prior?.batch, reason: prior ? note.value.trim() : '' });
        if (!current()) return;
        if (device && (pack?.schema !== 'pixcull.device-pack.v1' || pack.device !== device))
          throw Error('未收到指定接收端的加密包，未下载。');
        if (job.revision === revision) {
          issue(pack);
          text('exchangeHint', '已生成 ' + indices.length + ' 张离线预览，请确认文件已保存。');
          if (audience.value) audienceReset();
        }
        else text('exchangeHint', '项目已变化，未下载旧预览。请重新选择照片。');
        await history();
      } catch (err) {
        if (current()) {
          text('exchangeHint', err.message || '未能确认离线包状态，请先检查历史批次。');
          throw err;
        }
      } finally {
        if (current()) {
          deviceMode.disabled = target.disabled = $('deviceFile').disabled = false;
          recipient.disabled = audience.disabled = note.disabled = false;
          for (const btn of all('#audiencePicks button')) btn.disabled = false;
          scope();
        }
      }
    });
  file.onchange = () =>
    safe(async () => {
      clear();
      const g = generation,
        f = file.files[0];
      file.value = '';
      if (!f) return;
      if (!f.size || f.size > 256 * 1024) {
        text('exchangeHint', '请选择非空且不超过 256 KB 的意见文件。');
        return;
      }
      const id = job.id;
      const fresh = () => g === generation && sheet.open && job?.id === id;
      let feedback;
      try {
        const raw = await f.text();
        if (!fresh()) return;
        feedback = JSON.parse(raw);
        if (feedback?.schema !== 'pixcull.device-reply.v1' &&
            (!['pixcull.review.v1','pixcull.review.v2'].includes(feedback?.schema) || !Array.isArray(feedback.answers)))
          throw Error();
      } catch {
        if (fresh()) text('exchangeHint', '意见文件格式无效，请选择下载的 JSON 文件。');
        return;
      }
      await preview(feedback);
    });
  const fieldNames = { mark: '星级或色标', flag: '旗标', aspect: '裁切比例' };
  const displayField = (v) => ({ clear: '清空', original: '原始比例', '⚑': '留用旗' })[v] || v;
  function otherProposals(field) {
    return field.opposing?.map(({ role, value }) => roles[role] + ' · ' + displayField(value)).join('、');
  }
  function bindFeedbackLookup(data, batch, choices, fresh) {
    const query = $('feedbackQuery'), diff = $('feedbackDiff'), revision = job.revision;
    const role = roles[data.role], applicable = () => fresh() && job.revision === revision && !file.disabled;
    const reset = () => { cancelDictation(); diff.replaceChildren(); };
    const find = (speech) => {
      reset();
      if (!applicable()) {
        diff.textContent = '项目已变化，请重新导入并核对意见。';
        return;
      }
      const raw = (typeof speech === 'string' ? speech : query.value).normalize('NFKC').trim();
      const match = /^(?:定位|查看|查找)?(客户|二摄|修图师|剪辑师|赛事媒体席|选片助理)?第([1-9][0-9]?|[一二三四五六七八九]?十[一二三四五六七八九]?|[一二三四五六七八九])(条意见|条|处冲突)[。.]?$/.exec(
        /[0-9一二三四五六七八九十]\s+[0-9一二三四五六七八九十]/.test(raw) ? '' : raw.replace(/\s/g, ''),
      );
      if (!match || (match[1] && match[1] !== role)) {
        diff.textContent = '请明确本批次的角色与序号，例如“' + role + '第 1 条”。';
        return;
      }
      const pool = match[3] === '处冲突' ? choices.filter(c => c.row.status === 'conflict') : choices;
      const serial = parseInt(normalizePhotoCounts(match[2] + '张'), 10);
      const choice = pool[serial - 1];
      if (!choice) {
        diff.textContent = '本批次没有对应意见，请核对编号。';
        return;
      }
      const { row, pick } = choice, index = choices.indexOf(choice) + 1;
      const title = node('strong', role + ' · 第 ' + index + ' 条 · ' + states[row.status]);
      const purposes = {family:'家属版', brand:'品牌版', private:'私人版', event:'赛事评片', rush:'快修', review:'普通评片'};
      const who = node('small', (purposes[data.purpose] || '普通评片') + ' · 批次 ' +
        batch.slice(0, 8) + ' · 交接版 ' + data.issued + ' → 当前版 ' + revision);
      const impact = pick.disabled ? '无法再次采纳' : data.role === 'assistant'
        ? '可影响本机判片，需另行确认' : '只记录意见，不改本机判片';
      const decisions = node('div', null, 'feedbackVerdict');
      decisions.append(node('span', '本机 · ' + (votes[row.current] || '未判定')),
        node('span', role + ' · ' + votes[row.vote]));
      diff.append(title, who, node('b', job.rows[row.i].name), decisions, node('span', impact));
      for (const [key, field] of Object.entries(row.fields || {})) {
        diff.append(node('span', fieldNames[key] + ' · ' + displayField(field.local) + ' → ' +
          displayField(field.incoming) + (field.parallel ? ' · 双方均有改动' : ' · 待选')));
        if (field.opposing) diff.append(node('span', '其他批次另有建议 · ' + otherProposals(field)));
      }
      if (row.variants?.length) diff.append(node('span', '导入时另需复核的交付范围 · ' +
        row.variants.map(key => purposes[key]).join('、') + '。不会同步修改已发版本。'));
      if (row.opposing.length) diff.append(node('span', '其他批次有 ' + row.opposing.length + ' 种不同意见'));
      diff.append(button('前往第 ' + index + ' 条', () => {
        if (!applicable()) return reset();
        const panel = pick.closest('.feedbackPanel');
        panel.scrollIntoView({ block: 'center' });
        (pick.disabled ? panel : pick).focus({ preventScroll: true });
      }));
    };
    $('feedbackLookup').hidden = false;
    feedbackMic.onclick = () => safe(() => dictateFeedback(applicable, find));
    query.oninput = reset;
    query.onkeydown = (event) => {
      if (event.key === 'Enter' && !event.isComposing) {
        event.preventDefault();
        find();
      }
    };
    $('feedbackFind').onclick = find;
  }
  // A lost reply can mean the write succeeded. Reconnect through read-only
  // operations, rebuild every row and require a new decision for any changes.
  async function preview(feedback, reconnect = false) {
    clear();
    const g = generation, id = job.id, version = job.revision;
    const fresh = () => g === generation && sheet.open && job?.id === id;
    function recover(message) {
      if (!fresh()) return;
      clear();
      const after = generation;
      text('exchangeHint', message);
      recovery.hidden = false;
      retry.onclick = () => {
        if (after === generation && sheet.open && job?.id === id)
          safe(() => preview(feedback, true));
      };
      $('exchangeHint').focus();
    }
    text('exchangeHint', reconnect ? '正在核对本机版本与已采纳记录…' : '正在核对意见…');
    $('exchangeRows').setAttribute('aria-busy', 'true');
    let data;
    try {
      const current = reconnect ? await api('open') : job;
      if (!fresh()) return;
      if (current.id !== id || current.itemOrder !== job.itemOrder || current.missing?.length) {
        clear();
        text('exchangeHint', '照片清单已变化，请重新打开项目后核对原批次。');
        return;
      }
      if (running || saving || current.task) throw Error('请等当前任务结束后重试。');
      data = await api('exchangePreview', { feedback, revision: current.revision });
      if (!fresh()) return;
      if (job.revision !== version || running || saving)
        throw Error('项目刚刚更新，请重新核对。');
      if (current.revision !== version) {
        job = current;
        actionHistory = [];
        pendingView = null;
        update();
        scope();
      }
    } catch (err) {
      recover(err instanceof TypeError ? '暂时无法连接本机项目，意见已保留在本窗口。' : err.message);
      return;
    } finally {
      if (fresh()) $('exchangeRows').removeAttribute('aria-busy');
    }
    if (reconnect) safe(history);
    const choices = [];
    const updateChoice = () => {
      const list = choices.filter((c) => c.pick.checked);
      const menus = list.flatMap((c) => Object.values(c.fields));
      const waiting = list.filter((c) => c.resolution && !c.resolution.value).length +
        menus.filter((el) => !el.value).length;
      const incoming = list.flatMap(({ row, fields }) => Object.entries(fields)
        .filter(([, el]) => el.value === 'incoming')
        .map(([key]) => row.fields[key]));
      const changed = incoming.filter((field) => field.incoming !== field.local);
      const removals = changed.filter((field) => ['clear', 'original'].includes(field.incoming)).length;
      const unchanged = incoming.length - changed.length;
      const contract=data.contract;
      const total=contract?contract.used+list.reduce((sum,c)=>sum+c.row.quotaDelta,0):0;
      const over=contract && total>contract.limit;
      accept.disabled = !list.length || !!waiting || !!over;
      const changes = list.filter((c) => data.role === 'assistant' &&
        (!c.resolution || c.resolution.value === 'apply') && c.row.current !== c.row.vote).length;
      text('exchangeCount', list.length ? '已选 ' + list.length + ' 条 · ' +
        (waiting ? '还有 ' + waiting + ' 处分歧待处理' : changes ? '将更新 ' + changes + ' 张判片'
          : changed.length ? '不改判片' : '仅记录意见，不改判片') +
        (changed.length ? ' · 另改 ' + changed.length + ' 个字段' : '') +
        (removals ? '（含清空或复原 ' + removals + ' 项）' : '') +
        (unchanged ? ' · ' + unchanged + ' 项与本机一致' : '') +
        (contract?' · 合同合计 '+total+' / '+contract.limit+' 张':'')+
        (over?' · 请先换出 '+(total-contract.limit)+' 张':'') : '');
    };
    text(
      'exchangeHint',
      roles[data.role] +
        ' · ' +
        feedback.batch.slice(0, 8) +
        (data.contract?' · 合同 '+data.contract.code+' 已选 '+data.contract.used+' / '+data.contract.limit+' 张':'')+
        (data.round?' · 第 '+data.round.number+' 轮「'+data.round.name+'」 · '+
          (data.round.kind==='delta'?'仅改动':'完整意见'):'') +
        ' · ' +
        (data.role === 'assistant' ? '无分歧时采纳即更新判片，有分歧时逐张选择' : '只保存意见，保留本机判决'),
    );
    for (const row of data.rows) {
      const block = node('div', null, 'pcPanel feedbackPanel'),
        box = node('div'),
        pick = node('input');
      pick.type = 'checkbox';
      pick.disabled = ['stale', 'duplicate'].includes(row.status);
      const label = node('label', null, 'pcCheck');
      block.tabIndex = -1;
      label.append(pick, node('strong', (choices.length + 1) + ' · ' + states[row.status] + ' · ' + job.rows[row.i].name));
      const comparison = node('dl', null, 'reviewCompare');
      for (const [who, vote] of [
        ['交接前', row.base],
        ['本机', row.current],
        [roles[data.role], row.vote],
      ]) {
        const cell = node('div');
        cell.append(node('dt', who), node('dd', votes[vote] || '未判定'));
        comparison.append(cell);
      }
      box.append(label, comparison);
      if (row.lineage) {
        const lineage={new:'首次提交',replay:'已收到此版本',next:'延续此前意见',
          parallel:'另一端已修改或版本不连续，请核对',missing:'缺少上一版意见，请先核对来源'};
        box.append(node('strong','第 '+data.round.number+' 轮 · '+lineage[row.lineage],'reviewLineage'));
      }
      if (row.previous)
        box.append(node('small', '此前意见 · ' +
          (row.previous.round?'第 '+row.previous.round.number+' 轮「'+row.previous.round.name+'」 · ':'')+
          votes[row.previous.vote] + ' ' + row.previous.note,'reviewPrevious'));
      if (row.note) box.append(node('p', row.note));
      if (row.rank) box.append(node('small','候补顺序 · '+row.rank));
      if (row.region) {
        if (row.status==='stale') box.append(node('p','画幅或内容已变，请重新定位标注。'));
        else {
          const overlay = node('figure',null,'reviewRegion'), image=img(row.i,true);
          const [x,y,r,b]=row.region.box, mark=node('span');
          image.alt='客户修图区域 · '+job.rows[row.i].name;
          Object.assign(mark.style,{left:x*100+'%',top:y*100+'%',width:(r-x)*100+'%',height:(b-y)*100+'%'});
          overlay.append(image,mark);
          box.append(overlay,node('small','原画幅区域 · '+row.region.box.map(v=>Math.round(v*100)+'%').join(' / ')));
        }
      }
      let resolution = null;
      if (row.status === 'conflict' ||
          (row.status === 'review' && data.role === 'assistant' && Object.keys(row.fields || {}).length)) {
        if (row.status === 'conflict') block.dataset.conflict = '';
        if (row.opposing.length)
          box.append(node('p', '其他批次 · ' +
            row.opposing.map((v) => roles[v.role] + ' ' + votes[v.vote]).join('、')));
        const decision = node('label', row.status === 'conflict' ? '处理分歧' : '判片意见', 'reviewChoice');
        resolution = node('select');
        resolution.disabled = true;
        resolution.setAttribute('aria-label', job.rows[row.i].name + ' 的分歧处理方式');
        resolution.add(new Option('请先勾选这张照片', ''));
        resolution.add(new Option('仅记录意见，保留本机判片', 'record'));
        if (data.role === 'assistant')
          resolution.add(new Option('将判片改为「' + votes[row.vote] + '」', 'apply'));
        resolution.onchange = updateChoice;
        decision.append(resolution);
        box.append(decision);
      }
      const fields = {};
      for (const [key, field] of Object.entries(row.fields || {})) {
        const same = field.local === field.incoming;
        const note = field.parallel && same && ['clear', 'original'].includes(field.incoming)
          ? '双方均已清除' : field.parallel ? '双方均有改动' : same ? '与本机一致' : '';
        const label = node('label', null, 'reviewChoice');
        const heading = node('strong', fieldNames[key] + (note ? ' · ' + note : ''));
        const values = node('span', null, 'reviewFieldValues');
        values.id = 'reviewField-' + row.i + '-' + key;
        for (const [title, source] of [['交接前', 'base'], ['本机', 'local'], ['本批建议', 'incoming']]) {
          const cell = node('span');
          const current = source !== 'incoming' && field[source] === 'clear' ? '未设置' : displayField(field[source]);
          cell.append(node('small', title), node('b', current));
          values.append(cell);
        }
        label.append(heading, values);
        if (field.opposing) {
          const other = node('small', '其他批次另有建议 · ' + otherProposals(field), 'reviewOther');
          other.id = values.id + '-other';
          label.append(other);
        }
        if (!pick.disabled) {
          const sel = node('select');
          sel.disabled = true;
          sel.dataset.field = key;
          sel.setAttribute('aria-label', job.rows[row.i].name + ' 的' + fieldNames[key]);
          sel.setAttribute('aria-describedby', values.id + (field.opposing ? ' ' + values.id + '-other' : ''));
          sel.add(new Option('请选择处理方式', ''));
          sel.add(new Option('保留本机 · ' + (field.local === 'clear' ? '未设置' : displayField(field.local)), 'local'));
          sel.add(new Option('采用建议 · ' + displayField(field.incoming), 'incoming'));
          sel.onchange = () => {
            values.dataset.picked = sel.value;
            updateChoice();
          };
          fields[key] = sel;
          label.append(sel);
        }
        box.append(label);
      }
      if (row.status !== 'stale') block.append(img(row.i, true));
      block.append(box);
      $('exchangeRows').append(block);
      choices.push({ row, pick, resolution, fields });
      pick.onchange = () => {
        for (const el of Object.values(fields)) {
          el.disabled = !pick.checked;
          if (!pick.checked) {
            el.value = '';
            el.closest('label').querySelector('.reviewFieldValues').removeAttribute('data-picked');
          }
        }
        if (resolution) {
          resolution.disabled = !pick.checked;
          resolution.options[0].text = pick.checked ? '请选择处理方式' : '请先勾选这张照片';
          if (!pick.checked) resolution.value = '';
        }
        updateChoice();
      };
    }
    bindFeedbackLookup(data, feedback.batch, choices, fresh);
    if (reconnect) {
      const received = data.rows.filter((r) => r.status === 'duplicate').length;
      const available = choices.filter((c) => !c.pick.disabled);
      const stale = data.rows.length - received - available.length;
      text('exchangeHint', '已重新核对 · 已采纳 ' + received + ' / ' + data.rows.length +
        ' 条。未重复写入。' + (stale ? '另有 ' + stale + ' 条已过期。' : '') +
        roles[data.role] + ' · ' + feedback.batch.slice(0, 8) +
        (available.length && data.role === 'assistant' ? ' · 采纳前请确认改判范围。' : ''));
      if (available.length && available.length < choices.length) {
        const jump = button('定位待核对意见 · ' + available.length, () => {
          const pendingField = (c) => Object.values(c.fields).find((el) => !el.value);
          const next = available.find((c) => !c.pick.checked || (c.resolution && !c.resolution.value) || pendingField(c));
          if (!next) return accept.focus();
          const target = next.pick.checked
            ? (next.resolution && !next.resolution.value ? next.resolution : pendingField(next)) : next.pick;
          target.focus({ preventScroll: true });
          target.closest('.feedbackPanel').scrollIntoView({ block: 'center' });
        });
        jump.id = 'exchangeNext';
        $('exchangeRows').prepend(jump);
      }
      $('exchangeHint').focus();
    }
    accept.onclick = () =>
      safe(async () => {
        const list = choices.filter((c) => c.pick.checked);
        if (!fresh() || accept.disabled || !confirm($('exchangeCount').textContent + '。确认采纳？')) return;
        cancelDictation();
        accept.disabled = file.disabled = true;
        for (const {pick, resolution, fields} of choices) {
          for (const field of Object.values(fields)) field.disabled = true;
          pick.disabled = true;
          if (resolution) resolution.disabled = true;
        }
        $('feedbackLookup').hidden = true;
        $('feedbackDiff').replaceChildren();
        text('exchangeHint', '正在保存，请稍候…');
        try {
          await mutate('exchangeApply', {
            feedback,
            token: data.token,
            accept: list.map((c) => c.row.ref),
            fields: Object.fromEntries(list.filter((c) => Object.keys(c.fields).length).map((c) => [
              c.row.ref, Object.fromEntries(Object.entries(c.fields).map(([k, el]) => [k, el.value])),
            ])),
            resolve: list.filter((c) => c.row.status === 'conflict' && c.resolution?.value).map((c) => c.row.ref),
            retain: list.filter((c) => data.role === 'assistant' && c.resolution?.value === 'record').map((c) => c.row.ref),
            confirm: true,
          });
        } catch (err) {
          recover(err instanceof TypeError ? '未收到保存回执，请先核对已采纳记录。' : err.message);
          return;
        }
        if (!fresh()) return;
        clear();
        text('exchangeHint', '已采纳 ' + list.length + ' 条意见，可在工作台撤销');
        await history();
      });
  }
})();

(() => {
  const panel = $('sidecars'),
    holder = $('sidecarRows'),
    save = $('sidecarDownload'),
    target=$('sidecarProcess'), scope=$('sidecarScope'), next=$('sidecarNext'), undo=$('sidecarUndo'),
    manage=$('sidecarManage'), start=$('sidecarCheck');
  let epoch = 0;
  function reset() {
    ++epoch;
    start.disabled=false;
    manage.hidden=true;
    scope.disabled=false;
    next.onclick=undo.onclick=scope.onchange=null;
    scope.value='all';
    save.disabled = true;
    save.onclick = null;
    holder.replaceChildren();
    text('sidecarStatus', '');
  }
  $('exchangeSheet').addEventListener('close', () => {
    reset();
    panel.open = false;
  });
  target.oninput=()=>{
    const dirty=!manage.hidden || start.disabled;
    reset();
    if (dirty) text('sidecarStatus','目标已变更，请重新预览。');
  };
  start.onclick = () =>
    safe(async () => {
      reset();
      const t = epoch, indices = [...chosen], targetProcess=target.value.trim();
      const context=JSON.stringify([job.id,job.revision,job.itemOrder,indices]);
      const current=()=>t===epoch && $('exchangeSheet').open && job &&
        context===JSON.stringify([job.id,job.revision,job.itemOrder,[...chosen]]);
      function invalidate(error) {
        if (t!==epoch) return;
        reset();
        text('sidecarStatus',(error?.message || '项目或选区发生变化')+' · 请重新预览。');
      }
      start.disabled=true;
      text('sidecarStatus','正在读取 '+indices.length+' 张照片的本地侧车…');
      let preview;
      try {preview=await api('sidecarPreview', {indices,targetProcess});}
      catch(e) {return invalidate(e);}
      if (!current()) return invalidate();
      start.disabled=false;
      manage.hidden=false;
      const checks = [],history=[],cards=[];
      let cursor=-1;
      function refresh() {
        let shown=0;
        for (const {block,row,hasConflict,isRecipe,describe} of cards) {
          if (hasConflict) describe(block.querySelector('.xmpDecision select').value);
          block.hidden=!({all:true,conflict:hasConflict,recipe:isRecipe,flag:!!row.flag})[scope.value];
          if(!block.hidden) shown++;
        }
        const pending=checks.filter(([,el])=>!el.value).length;
        next.disabled=!pending;
        save.disabled=!!pending;
        undo.disabled=!history.length;
        text('sidecarStatus',(shown?'显示 '+shown+' / '+cards.length+' 张':'本范围无匹配照片')+
          ' · 待确认 '+pending+' / '+checks.length+' 项 · 下载包含全部 '+cards.length+' 张的报告');
      }
      function focusCheck(el) {
        const panel=el.closest('section');
        if (panel.hidden) {scope.value='conflict';refresh();}
        el.focus({preventScroll:true});
        el.scrollIntoView({block:'center'});
      }
      scope.onchange=refresh;
      next.onclick=()=>{
        for (let step=1;step<=checks.length;step++) {
          const n=(cursor+step)%checks.length;
          if (!checks[n][1].value) {
            cursor=n;
            focusCheck(checks[n][1]);
            break;
          }
        }
      };
      undo.onclick=()=>{
        if (!history.length) return;
        const {el,value}=history.pop();
        el.value=el.dataset.previous=value;
        el.closest('section').dataset.pending=String(!value);
        refresh();
        focusCheck(el);
      };
      for (const row of preview.rows) {
        const block = node('section', null, 'pcPanel');
        const format = (v) => (v === null ? '未设置' : v === '' ? '空值' : v);
        const hasConflict=Object.values(row.fields).some(f=>f.conflict);
        const heading=node('strong'), rating=node('p'), labelValue=node('p');
        block.append(heading,rating,labelValue);
        const describe=decision=>{
          const keep=decision==='preserve',pending=hasConflict && !decision;
          const status=pending?'冲突待确认':keep?'副本保留原值':
            row.changed?(row.exists?'更新副本':'新建副本'):row.exists?'保留原样':'仅报告';
          heading.textContent=row.name+' · '+status;
          for (const [key,el] of [['Rating',rating],['Label',labelValue]]) {
            const f=row.fields[key];
            el.textContent=(key==='Rating'?'星级':'色标')+'　'+format(f.before)+
              (f.before===f.after?' · 保持':keep?' · 保留，图库为 '+format(f.after):
                (pending?' · 拟改为 ':' → ')+format(f.after));
          }
        };
        describe('');
        if (row.flag)
          block.append(node('p', '旗标不写入侧车 · ' + (row.flag === '⚑' ? '选用' : row.flag)));
        if (row.camera.length)
          block.append(node('p', '保留原有 Camera Raw 字段 · ' + row.camera.join('、')));
        const c = row.comparison;
        if (c.opaqueNamespaces)
          block.append(node('p','另有 '+c.opaqueNamespaces+' 个外部命名空间 · 原样保留，未解释其编辑效果'));
        const isRecipe=!!(row.camera.length || c.parameters.length || c.local || c.lens || c.nested);
        cards.push({block,row,isRecipe,hasConflict,describe});
        block.dataset.pending=String(hasConflict);
        if (isRecipe) {
          if (c.targetStatus!=='unset') {
            const notes={unknown:'无唯一处理版本，需在原软件核对',different:'处理版本不同，仅保留原配方',same:'处理版本标识一致，渲染效果待核'};
            block.append(node('p',notes[c.targetStatus]+' · 目标 '+c.targetProcess,'xmpChange'));
          }
          const review = node('details', null, 'xmpRecipe');
          review.append(node('summary', 'Camera Raw 配方对照 · 仅供参考'));
          review.append(
            node(
              'small',
              '版本 ' +
                (c.version || '未知') +
                ' · 处理版本 ' +
                (c.process || '未知') +
                ' · 兼容性未确认，保留原始设置。',
            ),
          );
          if (c.nested) review.append(node('small','已隔离 '+c.nested+' 个嵌套字段，不用作全局参数。'));
          if (c.uncertain.length)
            review.append(node('small', '值重复或无法读取 · ' + c.uncertain.join('、')));
          if (c.local) review.append(node('small', '含局部蒙版或笔刷 · 仅保留原侧车，不转译。'));
          if (c.lens) review.append(node('small', '含镜头或透视修正 · 请在原软件复核。'));
          if (c.parameters.length) {
            const title = {
              exposure: '曝光',
              contrast: '对比度',
              saturation: '饱和度',
              highlights: '高光',
              shadows: '阴影',
              temperature: '色温',
              tint: '色调',
              sharpness: '锐化',
            };
            review.append(node('small', '仅可人工近似 · 两套参数刻度可能不同，不写入调色数值。'));
            for (const param of c.parameters) {
              const pair = node('div');
              pair.append(
                node('span', title[param.key] + '　' + param.proposed),
                node('span', param.rawField + '　' + (param.existing ?? '无唯一值')),
              );
              review.append(pair);
            }
          }
          block.append(review);
        }
        if (row.unsupported.length)
          block.append(node('p', '仅保留在项目中 · ' + row.unsupported.join('、')));
        if (hasConflict) {
          const label = node('label', '冲突处理', 'xmpDecision'),
            check = node('select');
          for (const [key, title] of [
            ['', '请逐张选择'],
            ['preserve', '保留原侧车值'],
            ['replace', '副本采用图库值'],
          ])
            check.add(new Option(title, key));
          checks.push([row.i, check]);
          check.dataset.previous='';
          check.setAttribute('aria-label',row.name+' 冲突处理');
          check.onchange = () => {
            history.push({el:check,value:check.dataset.previous});
            check.dataset.previous=check.value;
            block.dataset.pending=String(!check.value);
            refresh();
          };
          label.append(check);
          block.append(label);
        }
        holder.append(block);
      }
      refresh();
      save.onclick = () =>
        safe(async () => {
          if(!current()) return invalidate();
          if (!confirm('下载全部 '+cards.length+' 张的本地交接包？副本可能保留位置、身份和其他元数据。')) return;
          start.disabled=save.disabled=next.disabled=undo.disabled=scope.disabled=true;
          checks.forEach(([,el])=>el.disabled=true);
          text('sidecarStatus','正在重新核对原侧车…');
          let result;
          try {result=await api('sidecarCopies', {
            indices,targetProcess,
            token: preview.token,
            confirm: true,
            resolve: checks.filter(([, el]) => el.value === 'replace').map(([i]) => i),
            preserve: checks.filter(([, el]) => el.value === 'preserve').map(([i]) => i),
          });} catch(e) {return invalidate(e);}
          if (!current()) return invalidate();
          start.disabled=scope.disabled=false;
          checks.forEach(([,el])=>el.disabled=false);
          refresh();
          const raw = atob(result.archive),
            bytes = new Uint8Array(raw.length);
          for (let i = 0; i < raw.length; i++) bytes[i] = raw.charCodeAt(i);
          const a = node('a');
          a.download = 'PixCull-Sidecars.zip';
          a.href = URL.createObjectURL(new Blob([bytes], { type: 'application/zip' }));
          a.click();
          setTimeout(() => URL.revokeObjectURL(a.href), 30000);
        });
    });
})();
// Keep the native picker and its keyboard interaction, with localized visible captions.
for (const [id, caption] of Object.entries({
  briefFile: '选择清单文件',
  shotFile: '选择 CSV 或 TSV',
  exchangeFile: '选择意见文件',
  fieldSrt: '选择字幕文件',
  holdoutFile: '选择匿名评估快照',
  studyFile: '选择交叉盲评表',
  pairedFile: '选择匿名记录 · JSON',
})) {
  const input = $(id),
    wrapper = node('span', null, 'pcFile'),
    name = node('span', caption);
  input.before(wrapper);
  wrapper.append(input, name);
  input.addEventListener(
    'change',
    () => {
      name.textContent = input.files[0]?.name || caption;
      name.title = name.textContent;
    },
    true,
  );
  input.dataset.caption = caption;
  input.addEventListener('pcfileclear', () => { name.title = name.textContent = caption; });
  input.closest('dialog').addEventListener('close', () => {
    name.textContent = input.files[0]?.name || caption;
    name.title = name.textContent;
  });
}

(() => {
  const desk=$('retouchDesk'), size=$('retouchSize'), pick=$('retouchPick'), source=$('retouchSource');
  const note=message=>text('retouchStatus',message);
  let epoch=0, batch=null, group=null, report=null, busy=false;
  const selected=()=>report?.files[Number(pick.value)];
  function hidePair() {
    $('retouchProof').hidden=true;
    $('retouchPair').replaceChildren();
    text('retouchReveal','');
    $('retouchVotes').onclick=null;
  }
  function sync() {
    const valid=!!batch && batch.count<=100;
    size.disabled=busy || !valid;
    $('retouchOpen').disabled=busy || !valid;
    $('retouchScan').disabled=busy || !group;
    $('retouchCompare').disabled=busy || !selected()?.compare || source.value==='';
    $('retouchRegister').disabled=busy || !report?.changed || !report.files.length || report.files.some(f=>!f.readable);
    pick.disabled=source.disabled=busy;
  }
  function resetReport() {
    hidePair();
    report=null;
    pick.replaceChildren();
    $('retouchFiles').replaceChildren();
    $('retouchActions').hidden=true;
    text('retouchLink','');
  }
  function clear() {
    ++epoch;
    busy=false;
    group=null;
    resetReport();
    source.replaceChildren();
    $('retouchPaths').open=false;
    $('retouchWork').hidden=true;
    text('retouchFrom','');
    text('retouchTo','');
    sync();
  }
  function init() {
    batch=activeBatch();
    clear();
    size.replaceChildren();
    if (!batch) return note('先在精修预览中输出副本，再回来选择批次。');
    batch.sides.forEach((side,n)=>size.add(new Option(batch.kind+' · '+side+' px · '+batch.count+' 张',n)));
    note(batch.count>100?'本批超过 100 张，请分批输出。':'请检查输出尺寸，准备独立的回片目录。');
  }
  $('retouchGo').onclick=()=>{
    if (!activeBatch() || !validOutputReview()) return;
    $('renderOut').close();
    $('exchangeOpen').click();
    if (!$('exchangeSheet').open) return;
    desk.open=true;
    desk.querySelector('summary').focus();
    desk.scrollIntoView({block:'start'});
  };
  desk.ontoggle=()=>desk.open?init():clear();
  $('exchangeSheet').addEventListener('close',()=>{desk.open=false;clear();batch=null;});
  size.onchange=()=>{clear();note('尺寸已切换，请重新准备对应目录。');};
  function match() {
    hidePair();
    const file=selected();
    if (!file) return sync();
    source.value=file.suggested==null?'':String(file.suggested);
    text('retouchLink',!file.compare?'此格式不能可靠盲比，请在原编辑器核对。':
      file.suggested==null?'未找到唯一同名成品，请手动指定。':'已按同名建议成品，请核对内容。');
    sync();
  }
  pick.onchange=match;
  source.onchange=()=>{hidePair();sync();text('retouchLink','仅用于这次对照，不更改回片归属。');};
  function display(data) {
    resetReport();
    report=data;
    let warnings=0;
    for(const [n,item] of data.files.entries()) {
      const card=node('article'), detail=[item.format || '格式未知',item.size?.join(' × '),
        item.profile || '配置文件未知'].filter(Boolean).join(' · ');
      card.append(node('b',item.name),node('small',detail));
      if(item.warnings.length) {
        warnings++;
        card.dataset.warning='true';
        card.append(node('small',item.warnings.join(' · ')));
      }
      $('retouchFiles').append(card);
      pick.add(new Option(item.name,n));
    }
    for(const file of data.missing) $('retouchFiles').append(node('article','缺少 · '+file));
    $('retouchActions').hidden=!data.files.length;
    note('已登记 '+data.version+' 版 · 回片 '+data.files.length+' 份 · '+warnings+' 份有提示'+
      (data.priorIncomplete?' · 部分旧记录不可读取':'')+
      (!data.files.length?' · 请将回片另存到本批目录。':''));
    match();
  }
  async function compare(result,valid) {
    const swap=Math.random()<.5;
    const pair=swap?[result.returned,result.source]:[result.source,result.returned];
    const cards=await Promise.all(pair.map(async (r,n)=>{
      const el=node('figure'),img=node('img');
      img.alt='盲比 '+(n?'B':'A');
      img.src='data:image/jpeg;base64,'+r.jpeg;
      await img.decode();
      el.append(node('figcaption',n?'B':'A'),img);
      return el;
    }));
    if(!valid()) return;
    $('retouchPair').replaceChildren(...cards);
    text('retouchColor',pair.every(r=>r.profile)?'两侧预览按内嵌配置转换为 sRGB。':'有图片缺少配置文件，颜色需在原编辑器核对。');
    $('retouchProof').hidden=$('retouchVotes').hidden=false;
    $('retouchVotes').onclick=e=>{
      const answer=e.target.closest('button')?.dataset.pick;
      if(!answer || !valid()) return;
      const first=swap?'A':'B';
      text('retouchReveal',(answer==='tie'?'难以区分':answer===first?'偏好回片':'偏好原输出')+
        ' · '+first+' 为回片。仅本次查看，不记录偏好。');
      $('retouchVotes').hidden=true;
    };
    $('retouchPair').scrollIntoView({block:'center'});
    note('左右顺序已随机安排。请先选出偏好再揭晓。');
  }
  async function run(action) {
    if (busy || !desk.open || !batch) return;
    if (activeBatch()?.batch!==batch.batch) return init();
    if (action==='Register' && !confirm('已逐张核对来源和版本？将为整批回片另存一份本机副本。')) return;
    const ticket=++epoch;
    const valid=()=>ticket===epoch && desk.open && $('exchangeSheet').open && activeBatch()?.batch===batch?.batch;
    const row=selected();
    const request={itemOrder:job.itemOrder,batch:batch.batch,variant:Number(size.value),
      group:group?.group,confirm:action==='Open'||action==='Register',
      ticket:report?.ticket,watch:report?.watch,
      ...(action==='Compare'?{index:Number(source.value),selection:{name:row.name,digest:row.digest}}:{})};
    busy=true;
    hidePair();
    sync();
    note(action==='Compare'?'正在核对两张图片…':'正在核对本机批次…');
    try {
      const data=await api('retouch'+action,request);
      if(!valid()) return;
      if(action==='Open') {
        resetReport();
        group=data;
        $('retouchWork').hidden=false;
        $('retouchPaths').open=true;
        text('retouchFrom',data.directory);
        text('retouchTo',data.folder);
        source.replaceChildren(new Option('请选择成品',''));
        data.exports.forEach((r,i)=>source.add(new Option(r.file+' · '+r.space,i)));
        note('已准备 '+data.exports.length+' 张成品 · 回片另存后再扫描。');
      } else if(action==='Compare') await compare(data,valid);
      else display(data);
    } catch(e) {
      if(!valid()) return;
      if(action==='Open') clear();
      else resetReport();
      note(e.message+' · 请重新核对批次。');
    } finally {
      if(ticket===epoch) {
        busy=false;
        if(activeBatch()?.batch!==batch?.batch) init();
        else sync();
      }
    }
  }
  for(const action of ['Open','Scan','Compare','Register']) $('retouch'+action).onclick=()=>run(action);
})();
