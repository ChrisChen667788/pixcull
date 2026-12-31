// Original-preview scene review. Exclusion only affects the downloaded sequence.
(() => {
  const sheet = $('sceneSheet'),
    canvas = $('sceneCanvas'),
    cx = canvas.getContext('2d'),
    mode = $('sceneMode');
  const pointStep = 0.02;
  let rows, sceneStamp,
    pos,
    ids,
    point,
    ref,
    picture,
    epoch = 0,
    paintTicket = 0,
    zoom = false;
  const motion = new Map();
  const focusBreaks = new Set(),
    causes = new Map(),
    notes = new Map();
  const names = {
    single: '单帧',
    focus: '焦点包围候选',
    burst: '同距连拍候选',
    exposure: '曝光包围候选',
    mixed: '焦距与曝光混合变化',
    unknown: '类型待核',
  };
  const reasons = {
    start: '首帧',
    split: '手动拆分',
    camera: '机位变化',
    model: '机型变化',
    focal: '焦距变化',
    zone: '时区变化',
    gap: '间隔超限',
    rewind: '时间回退',
    restart: '重复起步',
    reverse: '推进反向',
  };
  const risks = {
    start: '检查起点之前',
    end: '检查终点之后',
    step: '中段距离跳变',
    excluded: '排除后出现缺口',
  };
  const segment = () => rows.sequences.find((g) => g.indices.includes(current().i));
  const series = (g) => g.indices.map((i) => rows.rows[ids.indexOf(i)]);
  const sequenceParams = () => ({
    focusGap: $('focusGap').valueAsNumber,
    focusSplit: [...focusBreaks],
    focusExcluded: [...exclude],
  });
  const pendingPoint = () => point.some((v, n) => v !== rows.measuredPoint[n]);
  const frameNumber = (i) => ids.indexOf(i) + 1;
  const coords = (xy) => xy.map((v) => Math.round(v * 100) + '%').join(' / ');
  let focusTicket = 0,
    checking = false;
  function jumpFocus(i) {
    return safe(async () => {
      await show(ids.indexOf(i));
      if (sheet.open && rows) canvas.focus({ preventScroll: true });
    });
  }
  let stackToken = 0,
    stackPending = false,
    stackGroup = '',
    stackFrame = null,
    stackProof = null;
  const stackStatus = (message) => text('stackStatus', message);
  const layerOrder = () => {
    const order = segment().indices.filter((i) => !exclude.has(i));
    const direction = $('stackDirection').value;
    if (['nearFirst','farFirst'].includes(direction)) {
      const group=segment();
      const depths=order.map(i=>rows.rows[ids.indexOf(i)].focus);
      if (group.kind!=='focus' || group.unverified || new Set(depths).size!==order.length) return [];
      if ((group.direction===1) === (direction==='nearFirst')) return order;
      return order.reverse();
    }
    return direction==='reverse'?order.reverse():order;
  };
  let returnSet = null,
    revealPair = null;
  const choice = $('returnChoice');
  const selectedFile = () => (choice.value === '' ? null : returnSet?.files[Number(choice.value)]);
  function resetReturns() {
    returnSet = null;
    $('returnTools').hidden=true;
    $('returnFilter').value='all';
    text('returnSummary','');
    text('returnNotice','');
    $('returnList').replaceChildren();
    $('returnParent').replaceChildren();
    $('returnPicked').replaceChildren(new Option('未选定',''));
    $('returnHistory').replaceChildren();
    choice.replaceChildren(new Option('组目录的 result 文件', ''));
  }
  function renderReturns(report, manifest) {
    resetReturns();
    returnSet = report;
    $('returnTools').hidden=false;
    const here = $('returnList'),
      labels = { same: '与上版相同', new: '新增', changed: '已替换' };
    here.append(
      node('strong', '已登记 ' + report.version + ' 版 · 本次 ' + report.files.length + ' 份'),
      node(
        'small',
        '源组 ' +
          manifest.group.slice(0, 10) +
          ' · ' +
          manifest.space +
          ' · ' +
          (manifest.reference == null ? '参考层待核' : '参考帧 ' + frameNumber(manifest.reference)),
      ),
    );
    for (const [index, row] of report.files.entries()) {
      const file = node('div');
      const kind = row.readable ? row.format : '格式待核';
      file.append(
        node('b', (index+1)+' · '+row.name + ' · ' + labels[row.state]),
        node(
          'small',
          [
            kind,
            row.size?.join(' × '),
            row.profile || '色域未知',
            row.layers === false ? '平面成品' : '图层未知',
          ]
            .filter(Boolean)
            .join(' · '),
        ),
      );
      if (row.warnings.length) file.append(node('span', row.warnings.join(' · ')));
      file.dataset.entry=String(index);
      file.dataset.warning=String(!!row.warnings.length);
      if (row.compare) {
        choice.add(new Option(row.name, String(index)));
        file.append(button('选作对照',()=>{
          if(stackPending || returnSet!==report) return;
          choice.value=String(index);
          choice.onchange();
          choice.focus();
        }));
      }
      here.append(file);
    }
    for (const item of report.files) $('returnPicked').add(new Option(item.name,item.name));
    const lineage=$('returnHistory');
    const selected=report.lastPick;
    if (selected) lineage.append(node('strong','最后确认稿 · v'+selected.version+' · '+selected.file));
    if (!report.version) $('returnParent').add(new Option('首版','0'));
    for (const v of report.versions) {
      $('returnParent').add(new Option('v'+v.version,v.version));
      const card=node('details');
      card.append(node('summary','v'+v.version+(v.parent?' ← v'+v.parent:' · 首版')+
        ' · 新增 '+v.new.length+' · 修改 '+v.changed.length+' · 移除 '+v.removed.length));
      for (const [label,names] of [['新增',v.new],['修改',v.changed],['移除',v.removed]])
        if (names.length) card.append(node('div',label+' · '+names.join('、')));
      card.append(node('small',v.archive?'本组目录 / '+v.archive:'旧版仅留记录，无存档副本'));
      lineage.append(card);
    }
    $('returnParent').value=String(report.version);
    for (const name of report.missing) here.append(node('div', '缺少 · ' + name));
    if (report.files.some(f=>f.compare)) choice.selectedIndex = 1;
    filterReturns();
    stackStatus(
      report.changed ? '请核对本组来源与修订，再登记。登记不等于批准。' : '未发现新的内容变化。',
    );
  }
  function filterReturns() {
    if (!returnSet) return;
    let shown=0;
    const filter=$('returnFilter').value;
    for(const card of $('returnList').querySelectorAll('[data-entry]')) {
      const r=returnSet.files[+card.dataset.entry];
      card.hidden=!({all:true,warning:r.warnings.length,changed:r.state!=='same',proof:r.compare,
        flat:['PNG','JPEG'].includes(r.format),masters:['PSD','PSB','TIFF'].includes(r.format)})[filter];
      if(!card.hidden) shown++;
    }
    text('returnSummary',(shown?'显示 '+shown+' / '+returnSet.files.length+' 份':'当前筛选下没有回片')+
      ' · '+returnSet.files.filter(r=>r.warnings.length).length+' 份有提示 · 缺少 '+returnSet.missing.length+' 份');
  }
  $('returnFilter').onchange=filterReturns;
  $('returnHandoff').onclick=()=>stackRequest('stackScan',false,true);
  $('returnWatch').onclick=()=>verifyReturningLayers(true);
  $('returnScan').onclick = () => stackRequest('stackScan');
  $('returnRegister').onclick = () => {
    if (returnSet && confirm('已核对本批回流文件确实来自当前源组？将校验并复制本批文件至独立版本目录，保留旧稿。'))
      return stackRequest('stackRegister');
  };
  choice.onchange = $('returnBlind').onchange = () => {
    dismissPair();
    stackButtons();
    stackStatus('请重新对照所选成品。');
  };
  for (const [id, pick] of [
    ['returnA', 'A'],
    ['returnB', 'B'],
    ['returnTie', '难以区分'],
  ])
    $(id).onclick = () => revealPair?.(pick);
  function dismissPair() {
    revealPair = null;
    $('returnGuess').hidden = true;
    stackProof = null;
    clearOverview();
    $('stackPair').replaceChildren();
    $('stackProof').hidden = true;
    text('stackConfidence', '');
  }
  let verifiedLayers = false, auditEpoch = 0;
  function invalidateLayers(reason) {
    resetStack();
    text('stackAudit','成品待复核 · ' + reason);
  }
  function expireReturns() {
    resetReturns();
    dismissPair();
    stackButtons();
    text('returnNotice','回流目录或版本记录已变化，请重新检查回流目录。');
  }
  async function verifyReturningLayers(explicit=false) {
    if (!verifiedLayers || !rows || !sheet.open || document.hidden || stackPending) return;
    const token = ++auditEpoch, snapshot = rows, stamp = sceneStamp;
    const live = () => token === auditEpoch && snapshot === rows && sheet.open && !stackPending;
    try {
      const batch=returnSet;
      const proof = batch ? await api('stackWatch',{indices:ids,stamp,frame:current().i,
        itemOrder:job.itemOrder,order:layerOrder()}) : await api('sceneVerify',{indices:ids,stamp});
      if (!live()) return;
      if (proof.stamp !== stamp) throw Error('原片有变化');
      if (batch && batch===returnSet) {
        if (proof.watch!==batch.watch) return expireReturns();
        if (explicit===true) text('returnNotice','未发现目录变化。登记前仍将核对文件内容。');
      }
    } catch {
      if (!live()) return;
      invalidateLayers('原片已替换、移除或暂时无法读取，请重新分析。');
      stackButtons();
    }
  }
  let resumeTimer;
  function returning() {
    clearTimeout(resumeTimer);
    if (verifiedLayers && !document.hidden && sheet.open) resumeTimer=setTimeout(verifyReturningLayers,90);
  }
  window.addEventListener('focus',returning);
  document.addEventListener('visibilitychange',returning);
  function resetStack() {
    ++auditEpoch;
    if (verifiedLayers) text('stackAudit','成品待复核 · 序列或参考范围已调整，请回读对应图层。');
    verifiedLayers = false;
    stackToken++;
    resetReturns();
    $('returnDesk').open = false;
    stackFrame = null;
    stackPending = false;
    stackGroup = '';
    $('stackReturn').hidden = true;
    $('stackConsent').checked = false;
    $('stackDesk').querySelector('details').open = false;
    text('stackLocation', '');
    dismissPair();
    stackStatus('');
  }
  function stackButtons() {
    const order = layerOrder(),
      frame = current().i;
    const idle = stackPending || checking || pendingPoint();
    const disabled =
      idle || !order.includes(frame) || !order.includes(ref) || order.length < 2 ||
      order.some((i) => job.rows[i].darkFrame);
    $('stackConsent').disabled = disabled;
    $('stackWrite').disabled = disabled || !$('stackConsent').checked;
    $('stackRead').disabled = disabled;
    $('stackCheck').disabled = disabled;
    $('stackRepair').disabled = disabled || !stackProof?.result || !!revealPair;
    $('returnRegister').disabled =
      disabled ||
      !returnSet?.changed ||
      !returnSet.files.length ||
      returnSet.files.some((r) => !r.readable);
    $('returnScan').disabled = disabled;
    $('returnWatch').disabled=disabled || !returnSet;
    $('returnHandoff').disabled=disabled || !returnSet || !!revealPair;
    $('returnFilter').disabled=stackPending;
    choice.disabled = $('returnBlind').disabled = stackPending;
    $('returnParent').disabled = $('returnPicked').disabled = stackPending || !returnSet?.changed;
    $('stackPeak').disabled =
      idle || segment().coverage.best == null || segment().coverage.best === frame;
    $('stackDirection').disabled = $('stackZoom').disabled = $('stackAnchor').disabled = stackPending;
    $('stackLocate').disabled = disabled || !stackProof?.result || !!revealPair;
  }
  function stackView() {
    const order = layerOrder(),
      frame = current().i;
    const group = JSON.stringify([sceneStamp, order, $('stackDirection').value, ref, segment().indices]);
    if (group !== stackGroup || mode.value !== 'focus') {
      resetStack();
      stackGroup = group;
    } else if (stackFrame !== frame) {
      stackToken++;
      stackPending = false;
      dismissPair();
      stackStatus($('stackReturn').hidden ? '' : '已切换源层 · 请重新回读成品。');
    }
    stackFrame = frame;
    const blocked = order.some((i) => job.rows[i].darkFrame);
    text(
      'stackOrder',
      blocked
        ? '请先排除暗场帧'
        : !order.length && ['nearFirst','farFirst'].includes($('stackDirection').value)
          ? '景深信息不全或距离重复，请手动选择拍摄顺序。'
        : !order.includes(ref)
          ? '请先在本段设置参考帧。'
        : order.length < 2
          ? '本段至少需要两张保留帧'
          : !order.includes(frame)
            ? '请切换到保留帧'
            : '参考帧 '+frameNumber(ref)+' · 图层顺序　' + order.map(frameNumber).join(' → '),
    );
    stackButtons();
  }
  async function stackRequest(action, repair = false, handoff=false) {
    if (!rows || checking || stackPending || pendingPoint()) return;
    const ticket = ++stackToken,
      frame = current().i,
      expected = stackProof;
    const reason = $('stackReason').value;
    const ok = $('stackConsent').checked;
    $('stackConsent').checked = false;
    stackPending = true;
    dismissPair();
    stackButtons();
    stackStatus(action === 'stackExport' ? '正在生成并回读图层…' : '正在核对源层与文件内容…');
    try {
      const data = await api(action, {
        indices: ids,
        itemOrder: job.itemOrder,
        stamp: sceneStamp,
        reference: ref,
        point: rows.measuredPoint,
        radius: Number($('sceneRadius').value),
        frame,
        focusAlign:true,
        ...sequenceParams(),
        direction: $('stackDirection').value,
        order: layerOrder(),
        cropSide: Number($('stackZoom').value),
        anchor:$('stackAnchor').value,
        confirm: action === 'stackRegister' || ok,
        ticket: returnSet?.ticket,
        ...(action==='stackRegister' ? {parent:Number($('returnParent').value),
          picked:$('returnPicked').value || null} : {}),
        ...(action === 'stackCompare' && selectedFile()
          ? { selectedReturn: { name: selectedFile().name, digest: selectedFile().digest } }
          : {}),
      });
      if (ticket !== stackToken || !rows || !sheet.open) return;
      ++auditEpoch;
      verifiedLayers = true;
      const recorded = data.manifest.reference;
      const depth = {nearFirst:'近到远',farFirst:'远到近'}[data.manifest.depthOrder] || '景深方向待核';
      text('stackAudit','源层已核对 · 清单参考帧 '+frameNumber(recorded)+' · '+depth+
        (recorded!==ref?' · 当前参考帧不同，请核对已有清单':'')+' · 成品仍需人工复核');
      text('stackLocation', data.directory);
      $('stackReturn').hidden = false;
      if (handoff) {
        const batch=data.returns, doc=data.manifest;
        if(!returnSet || batch.ticket!==returnSet.ticket || batch.watch!==returnSet.watch) {
          expireReturns();
          return stackStatus('回片变化，未下载过期交接单。');
        }
        const layers=doc.layers.map((layer,index)=>({
          index:index+1,frame:frameNumber(layer.i),file:layer.output,size:layer.size,
          digest:layer.digest,reference:layer.i===doc.reference
        }));
        download({schema:'pixcull.retouch-handoff.v1',group:doc.group,space:doc.space,
          bits:doc.bits,layers,depthOrder:doc.depthOrder,registeredVersions:batch.version,
          draftChanged:batch.changed,missing:batch.missing.length,
          files:batch.files.map((f,i)=>({index:i+1,format:f.format,size:f.size,
            state:f.state,readable:f.readable,editableLayers:f.layers,
            profileKnown:!!f.profile,digest:f.digest,warnings:f.warnings,
            lastPick:batch.lastPick?.digest===f.digest && batch.lastPick.file===f.name})),
          history:batch.versions.map(v=>({version:v.version,parent:v.parent,
            added:v.new.length,changed:v.changed.length,removed:v.removed.length}))},
          'PixCull-Retouch');
        return stackStatus('已下载组内交接单。未知图层及配置文件仍需在原软件复核。');
      }
      if (data.returns) return renderReturns(data.returns, data.manifest);
      const pair = data.pair;
      if (!pair)
        return stackStatus(
          data.manifest.layers.length + ' 层已核对 · ' + data.manifest.group.slice(0, 10),
        );
      if (!pair.result) return stackStatus('成品未能可靠对齐 · 无法联动放大，请核对构图。');
      if (repair && pair.fingerprint !== expected?.fingerprint)
        throw Error('成品已变化，请重新对照后再标记');
      if (repair && (!expected || pair.anchor!==expected.anchor || pair.reference!==expected.reference ||
          pair.side!==expected.side || pair.frame!==expected.frame ||
          JSON.stringify(pair.source.box)!==JSON.stringify(expected.source.box) ||
          JSON.stringify(pair.result.box)!==JSON.stringify(expected.result.box)))
        throw Error('返修位置已变化，请重新核对源层与成品');
      const blind = $('returnBlind').checked && !repair;
      const sides = [
        [pair.source, '源层 ' + frameNumber(frame)],
        [pair.result, '合成成品'],
      ];
      if (blind && Math.random() < 0.5) sides.reverse();
      const labels = [];
      for (const [photo, title] of sides) {
        const figure = node('figure'),
          view = node('img');
        view.src = 'data:image/png;base64,' + photo.preview;
        const hidden = labels.length ? 'B' : 'A',
          label = node('figcaption', blind ? hidden : title + ' · ' + photo.pixel.join(' / '));
        view.alt = (blind ? hidden : title) + '局部';
        labels.push([label, view, title]);
        figure.append(view, label);
        $('stackPair').append(figure);
      }
      stackProof = pair;
      $('stackProof').hidden = false;
      if (blind) {
        $('returnGuess').hidden = false;
        revealPair = (pick) => {
          for (const [k, [label, view, title]] of labels.entries()) {
            label.textContent = (k ? 'B' : 'A') + ' · ' + title;
            view.alt = title + '局部';
          }
          stackStatus((pick === '难以区分' ? pick : '偏好 ' + pick) + ' · 仅用于本次对照，未更改判片。');
          $('returnGuess').hidden = true;
          revealPair = null;
          stackButtons();
        };
      }
      text(
        'stackConfidence',
        '预览重合 ' +
          pair.mapping.overlap +
          '% · 估计偏差 ' +
          pair.mapping.error +
          ' px · 按原生像素取样，边缘处裁短。',
      );
      stackStatus('请人工检查边缘和纹理，未自动判优。');
      if (repair) {
        const describe = ({ box, pixel, size }) => ({ box, pixel, size });
        download(
          {
            schema: 'pixcull.stack-repair.v1',
            reason,
            anchor:pair.anchor,reference:pair.reference,
            manifest: data.manifest,
            frame,
            source: describe(pair.source),
            result: describe(pair.result),
            fingerprint: pair.fingerprint,
            mapping: pair.mapping,
          },
          'PixCull-Stack-Repair',
        );
      }
    } catch (err) {
      if (ticket === stackToken) {
        if (action === 'stackCompare' && !repair) {
          text('stackAudit', '成品待复核 · 本次未通过回读');
          resetReturns();
          text('stackLocation','');
        } else if (repair || action === 'stackScan' || action === 'stackRegister') {
          text('stackAudit','成品待复核 · 请重新检查回片。');
          resetReturns();
        } else {
          invalidateLayers('请重新分析并回读图层。');
          stackButtons();
        }
        stackStatus(err.message);
      }
    } finally {
      if (ticket === stackToken && rows) {
        stackPending = false;
        stackButtons();
      }
    }
  }
  $('stackConsent').onchange = stackButtons;
  $('stackDirection').onchange = stackView;
  $('stackPeak').onclick = () => jumpFocus(segment().coverage.best);
  $('stackWrite').onclick = () => stackRequest('stackExport');
  $('stackRead').onclick = () => stackRequest('stackRead');
  $('stackCheck').onclick = () => stackRequest('stackCompare');
  $('stackRepair').onclick = () => stackRequest('stackCompare', true);
  $('stackZoom').onchange = $('stackAnchor').onchange = () => stackRequest('stackCompare');
  function clearOverview() {
    const canvas=$('stackOverview');
    canvas.hidden=true;
    canvas.width=canvas.height=1;
    $('stackLocate').setAttribute('aria-expanded','false');
    text('stackLocate','在源层定位');
    text('stackSpot','');
  }
  $('stackLocate').onclick = async () => {
    const proof=stackProof, view=$('stackOverview'), ticket=stackToken;
    if (!proof?.source || revealPair || checking || stackPending) return;
    if (!view.hidden) return clearOverview();
    const live=()=>sheet.open && rows && proof===stackProof && ticket===stackToken;
    $('stackLocate').disabled=true;
    try {
      const photo=new Image();
      photo.src='/studio/inspection/'+job.id+'/'+proof.frame;
      await photo.decode();
      if (!live()) return;
      const stamp=await api('sceneVerify',{indices:ids,stamp:sceneStamp});
      if (!live()) return;
      if (stamp.stamp!==sceneStamp) throw Error();
      const {size:[width,height],box:[l,t,r,b],pixel}=proof.source;
      const c=view.getContext('2d');
      view.width=photo.naturalWidth;
      view.height=photo.naturalHeight;
      c.drawImage(photo,0,0);
      const x=view.width/width, y=view.height/height;
      c.save();
      c.beginPath();
      c.rect(0,0,view.width,view.height);
      c.rect(l*x,t*y,(r-l)*x,(b-t)*y);
      c.fillStyle='rgba(8,10,13,.64)';
      c.fill('evenodd');
      const widthUnit=Math.max(1,view.width/250);
      for (const [color,stroke] of [['#11151a',3],['#ffdf92',1.5]]) {
        c.lineWidth=stroke*widthUnit;
        c.strokeStyle=color;
        c.strokeRect(l*x,t*y,(r-l)*x,(b-t)*y);
        c.beginPath();
        c.arc(pixel[0]*x,pixel[1]*y,4*widthUnit,0,Math.PI*2);
        c.stroke();
      }
      c.restore();
      view.hidden=false;
      $('stackLocate').setAttribute('aria-expanded','true');
      text('stackLocate','收起源层');
      text('stackSpot','源层 '+frameNumber(proof.frame)+' · 像素 '+pixel.join(' / ')+
        ' · 实取 '+(r-l)+' × '+(b-t));
      view.scrollIntoView({block:'nearest'});
    } catch {
      if (live()) {
        dismissPair();
        stackStatus('源层定位失败，已撤回返修位置，请重新回读。');
      }
    } finally {
      if (ticket===stackToken && rows) stackButtons();
    }
  };
  const railCalibration = new Map(), railFlags = new Set();
  function railPlan() {
    const segments = [];
    for (const group of rows.sequences) {
      let part;
      for (const frame of group.indices) {
        if (!part || railCalibration.has(frame)) {
          part = {start:frame, frames:[], ...(railCalibration.get(frame) ||
            {scale:null, stepUm:null}), intervals:[]};
          segments.push(part);
        }
        part.frames.push(frame);
      }
      const alerts = new Map();
      for (const frame of group.indices) {
        if (railFlags.has(frame)) alerts.set(frame, 'manual');
      }
      for (const [a] of group.gaps) if (!alerts.has(a)) alerts.set(a,'step');
      for (const gap of group.coverage.gaps) {
        if (gap.refs.length !== 2) continue;
        const [a,b] = gap.refs;
        for (let n=ids.indexOf(a); n<ids.indexOf(b); n++)
          if (!alerts.has(ids[n])) alerts.set(ids[n],gap.kind);
      }
      for (const [a,cause] of alerts) {
        const seg = segments.find(s => s.frames.includes(a));
        const index = seg.frames.indexOf(a), b = seg.frames[index+1];
        if (b == null) continue;
        seg.intervals.push({frames:[a,b], cause, estimateUm:seg.stepUm == null ?
          null : [index*seg.stepUm,(index+1)*seg.stepUm]});
      }
    }
    return segments;
  }
  function renderRail() {
    const plan = railPlan(), frame = current().i;
    const now = plan.find(s => s.frames.includes(frame));
    const last = now.frames.at(-1) === frame;
    $('railRemove').disabled = !railCalibration.has(frame);
    $('railFlag').disabled = last;
    text('railFlag',railFlags.has(frame) && !last ? '撤销区间标记' : '标记到下一帧');
    $('railScale').value = now.scale ?? '';
    $('railStep').value = now.stepUm ?? '';
    text('railStatus','当前帧 ' + frameNumber(frame) + (last ? ' · 段末，不跨段估算' :
      now.stepUm ? ' · 从本段起点估算' : ' · 步长未知，只列相邻帧'));
    $('railSummary').replaceChildren(...plan.map(s => {
      const group = node('div');
      group.append(node('strong', '帧 ' + frameNumber(s.start) + '–' + frameNumber(s.frames.at(-1)) +
        ' · ' + (s.scale ? s.scale+'×' : '倍率未知') + ' · ' +
        (s.stepUm ? s.stepUm+' μm / 帧' : '步长未知')));
      for (const gap of s.intervals) {
        const [a,b] = gap.frames;
        const label = (gap.cause==='manual' ? '手动标记' : risks[gap.cause]) +
          ' · 帧 ' + frameNumber(a) + '–' + frameNumber(b) +
          (gap.estimateUm ? ' · 约 ' + gap.estimateUm.join('–') + ' μm' : '');
        group.append(button(label,() => jumpFocus(a)));
      }
      if (!s.intervals.length) group.append(node('small','暂无区间标记'));
      return group;
    }));
  }
  $('railSet').onclick = () => {
    const scale = $('railScale'), step = $('railStep');
    if (!scale.value || !scale.checkValidity() || !step.checkValidity())
      return text('railStatus','请输入 0.01–100 倍和 1–100000 μm 整数步长，步长可留空。');
    railCalibration.set(current().i,{scale:scale.valueAsNumber,stepUm:step.value ? step.valueAsNumber : null});
    renderRail();
  };
  $('railRemove').onclick = () => {
    railCalibration.delete(current().i);
    renderRail();
  };
  $('railFlag').onclick = () => {
    const frame = current().i;
    if (railFlags.has(frame)) railFlags.delete(frame);
    else railFlags.add(frame);
    renderRail();
  };
  const focusReason = {
    reference: '参考帧',
    unregistered: '整帧失配',
    ambiguous: '纹理重复，无法定位',
    edge: '观察区超出重叠范围',
    flat: '参考区纹理不足',
    mismatch: '局部纹理不匹配',
    drift: '位移到达搜索边界',
  };
  let nativeView = false;
  const focusPins = [], focusThumbs = new Map();
  const pinKey = area => JSON.stringify([area.point,area.radius]);
  const areaParams = () => ({
    focusAlign: true,
    focusAreas: focusPins.filter(a => a.ref === ref).map(({point,radius}) => ({point, radius})),
  });
  const focusSignal = v => v.focusProbe || v;
  const focusValue = v => {
    const s = focusSignal(v).sample;
    return v.mapping && !s?.partial && s?.sharp || 0;
  };
  const visibleProbe = v => {
    if (mode.value !== 'focus') return v;
    if (nativeView) return {point:rows.measuredPoint};
    return {...focusSignal(v), point:focusSignal(v).point || rows.measuredPoint};
  };
  function clearFocusPins() {
    focusPins.length = 0;
    $('focusAreas').replaceChildren();
    $('focusBoard').hidden = true;
  }
  function areaHere() {
    return {point:rows.measuredPoint.slice(),radius:Number($('sceneRadius').value)};
  }
  function syncAreaControls() {
    const busy = checking || pendingPoint() || nativeView;
    const at = rows.focusAreas.findIndex(v=>pinKey(v)===pinKey(areaHere()));
    $('focusSaveArea').disabled = busy || at >= 0 || rows.focusAreas.length >= 6;
    text('focusSaveArea',at >= 0 ? '已加入区域 ' + (at+1) :
      rows.focusAreas.length >= 6 ? '已记录 6 个区域' : '加入补拍卡');
    $('focusFlag').disabled = busy || !current().mapping || !focusSignal(current()).sample ||
      exclude.has(current().i);
    $('focusRaw').disabled = checking || pendingPoint();
    $('focusAreas').inert = checking || pendingPoint();
    trialControls();
  }
  $('focusRaw').onclick = () => {
    if (!rows || checking || pendingPoint()) return;
    nativeView = !nativeView;
    draw();
    stats();
    canvas.scrollIntoView({block:'nearest'});
  };
  $('focusSaveArea').onclick = () => {
    if (!rows || $('focusSaveArea').disabled) return;
    const area = areaHere();
    focusPins.push({...area,ref,flags: new Set()});
    rows.focusAreas.push({...area,segments:rows.sequences.map(({indices,coverage,baseline}) =>
      ({indices,coverage,baseline}))});
    renderFocus();
    $('focusAreas').lastElementChild?.querySelector('button')?.focus();
  };
  async function revisitArea(area, frame) {
    if (!rows || pendingPoint() || checking) return;
    nativeView = false;
    pos = ids.indexOf(frame);
    if (pinKey(area) === pinKey(areaHere())) return jumpFocus(frame);
    point = area.point.slice();
    $('sceneRadius').value = String(area.radius);
    await run();
    if (rows && sheet.open) canvas.focus();
  }
  let trial = null, trialWork = null;
  const field = $('focusCandidate');
  const trialState = () => JSON.stringify([
    job.id, job.revision, job.itemOrder, sceneStamp, segment().indices,
    ref, areaParams(), sequenceParams(),field.value,
  ]);
  function trialControls() {
    if (!rows) return;
    const candidate = field.valueAsNumber - 1;
    field.max = job.rows.length;
    const reason = ids.length>=24 ? '请为补拍帧预留一个位置，原序列最多 23 张。' :
      field.value === '' ? '选择当前段以外、尚未入列的照片。' :
      !Number.isInteger(candidate) || !job.rows[candidate] ? '请输入 1–'+job.rows.length+' 的整数。' :
      ids.includes(candidate) ? '此照片已在序列中，请选择组外照片。' :
      job.rows[candidate].darkFrame || job.rows[candidate].manual === 'cull' ? '请排除暗场帧和已淘汰的照片。' : '';
    text('focusTryName',reason || '图库 '+(candidate+1)+' · '+label(candidate));
    $('focusTryRun').disabled = !!reason || checking || pendingPoint() || !!trialWork ||
       !rows.focusAreas.length;
    $('focusTryReset').disabled = !trial && !trialWork;
    text('focusTryReset',trialWork ? '取消试插' : '撤销试插');
  }
  function discardTrial(message='') {
    trialWork?.abort();
    trialWork = null;
    trial = null;
    $('focusTryResults').replaceChildren();
    text('focusTryStatus',message);
    trialControls();
  }
  field.oninput = () => discardTrial();
  $('focusTryReset').onclick = () => {
    discardTrial('已撤销，保留原段。');
    field.focus();
  };
  const trialParams = () => ({
    indices:ids, reference:ref, start:segment().indices[0],
    stamp:sceneStamp, candidate:field.valueAsNumber-1,
    itemOrder:job.itemOrder, ...areaParams(), ...sequenceParams(),
  });
  $('focusTryRun').onclick = async () => {
    if (!rows || $('focusTryRun').disabled) return;
    discardTrial('正在核对补拍帧…');
    const key = trialState(), task = new AbortController();
    trialWork = task;
    trialControls();
    const live = () => trialWork === task && rows && sheet.open && trialState()===key;
    try {
      const result = await api('focusTrial',trialParams(),task.signal);
      if (!live()) return;
      if (!result.trialStamp || result.stamp!==sceneStamp) throw Error('原片变化，请重新测量。');
      const offset = result.order.indexOf(result.candidate);
      const left = result.order[offset-1], right = result.order[offset+1];
      const where = left==null ? '帧 '+frameNumber(right)+' 前' :
        right==null ? '帧 '+frameNumber(left)+' 后' :
        '帧 '+frameNumber(left)+' 与 '+frameNumber(right)+' 之间';
      const summary = value => value.state==='unknown' ? '无法判断' :
        value.state==='interior' ? '峰值在段内' : value.gaps.map(g=>
          g.kind==='weaker' ? '清晰度仍低于原峰值' : risks[g.kind]).join('、');
      $('focusTryResults').replaceChildren(...result.regions.map((area,n)=>
        node('p','区域 '+(n+1)+'　'+summary(area.before)+' → '+summary(area.after))));
      text('focusTryStatus','试插在'+where+' · 仅供复核，未改变图层顺序。');
      trial = {key,result};
    } catch (err) {
      if (live()) text('focusTryStatus','未试插 · '+err.message);
    } finally {
      if (trialWork === task) {
        trialWork = null;
        trialControls();
      }
    }
  };
  async function verifyTrial() {
    if (!trial) return null;
    const snap = trial;
    const result = await api('focusTrial',{...trialParams(),trialStamp:snap.result.trialStamp});
    if (!rows || trial!==snap || snap.key!==trialState() || result.stamp!==sceneStamp ||
        result.trialStamp!==snap.result.trialStamp ||
        JSON.stringify(result.regions)!==JSON.stringify(snap.result.regions))
      throw Error('试插或原片已变化，请重新核对。');
    return {candidate:result.candidate, start:result.start,order:result.order,regions:result.regions};
  }
  function renderAreas() {
    const board = $('focusBoard'), grid = $('focusAreas');
    const saved = rows.focusAreas, frame = current().i;
    if (trial && trial.key!==trialState()) discardTrial('本段或观察区已变化，请重新试插。');
    trialControls();
    board.hidden = !saved.length;
    grid.replaceChildren();
    if (board.hidden) return;
    if (checking) return text('focusAreaCount','正在核对分区…');
    const pins = focusPins.filter(a => a.ref === ref);
    let attention = 0, unknown = 0;
    for (const [n,area] of saved.entries()) {
      const pin = pins[n], group = area.segments.find(s=>s.indices.includes(frame));
      if (!group || !pin || pinKey(pin)!==pinKey(area)) continue;
      const result = group.coverage, start = group.indices[0];
      const card = node('article'), refs = node('div', null, 'pcRow');
      const title = '区域 ' + (n+1);
      card.dataset.state = result.state;
      const jump = (i,label) => {
        const go = button(label,()=>revisitArea(area,i));
        go.setAttribute('aria-label',title+'，'+label);
        refs.append(go);
      };
      if (result.state === 'check') attention++;
      if (result.state === 'unknown') unknown++;
      const summary = result.state==='interior' ? '峰值在段内' :
        result.state==='unknown' ? '覆盖未证实' :
        [...new Set(result.gaps.map(g=>risks[g.kind]))].join('、');
      card.append(node('strong',title+' · '+summary),
        node('small',coords(area.point)+' · 半径 '+Math.round(area.radius*100)+'%'),
        node('small','可比 '+result.comparable+' / '+result.retained.length+' 帧 · '+
          (result.confidence==='relative'?'相对可信':result.confidence==='limited'?'可信度有限':'证据不足')));
      if (group.baseline.retained.length!==result.retained.length) {
        const base=group.baseline;
        card.append(node('small','保留 '+base.retained.length+' → '+result.retained.length+' 帧 · '+
          (result.loss==null?'峰值待核':result.loss?'峰值下降 '+result.loss+'%':'峰值无下降')));
      }
      const sides = [...new Set(result.gaps.flatMap(g=>g.refs))];
      for (const i of sides) jump(i, '参考帧 '+frameNumber(i));
      if (result.best!=null && !sides.includes(result.best)) jump(result.best,'峰值帧 '+frameNumber(result.best));
      if (!refs.childElementCount) jump(frame,'回看观察点');
      const tools = node('div',null,'pcRow');
      const toggle = button('',()=>{
        if (pin.flags.has(start)) pin.flags.delete(start);
        else pin.flags.add(start);
        update();
      });
      const update = () => {
        const on = pin.flags.has(start);
        press(toggle,on);
        toggle.textContent = on ? '撤销补拍标记' : '标记补拍';
        toggle.setAttribute('aria-label', title+'，'+toggle.textContent);
      };
      update();
      const remove = button('移除',()=>{
        focusPins.splice(focusPins.indexOf(pin),1);
        saved.splice(n,1);
        renderFocus();
        $('focusSaveArea').focus();
      });
      remove.setAttribute('aria-label',title+'，移出补拍卡');
      tools.append(toggle,remove);
      card.append(refs,tools);
      grid.append(card);
    }
    text('focusAreaCount',saved.length+' 区 · '+attention+' 待复核 · '+unknown+' 未证实');
  }
  const motionNames = {shift:'局部位移',glint:'光斑偏移',steady:'未见可靠位移',uncertain:'对齐偏差较大'};
  let localTurn = 0;
  function clearLocalPair() {
    localTurn++;
    $('focusLocalPair').replaceChildren();
    text('focusPairState','');
  }
  function stillFrame() {
    const frame = current();
    return series(segment()).filter(v => v.i!==frame.i && !exclude.has(v.i) &&
      causes.get(v.i)==='still').sort((a,b)=>
      Math.abs(frameNumber(a.i)-pos-1)-Math.abs(frameNumber(b.i)-pos-1))[0];
  }
  function renderLocalPair() {
    clearLocalPair();
    const r = current(), still = stillFrame();
    const chosen = causes.get(r.i);
    const change = focusSignal(r).change;
    const alerts = series(segment()).filter(v=>['shift','glint'].includes(focusSignal(v).change));
    text('focusMotionTitle','局部变化与静止对照 · '+alerts.length+' 处提示');
    $('focusSuspects').replaceChildren(...alerts.map(v=>
      button('帧 '+frameNumber(v.i)+' · '+motionNames[focusSignal(v).change],()=>jumpFocus(v.i))));
    text('focusStill',chosen==='still'?'撤销静止对照':'设为静止对照');
    text('focusRepeated',chosen==='repeat'?'撤销重复标记':'标记重复层');
    press($('focusStill'),chosen==='still');
    press($('focusRepeated'),chosen==='repeat');
    $('focusStill').disabled = exclude.has(r.i);
    const ok = v => v && v.mapping && v.sample && !v.sample.partial;
    $('focusCompare').disabled = !ok(still) || !ok(r) || checking || pendingPoint();
    const reason = change ? motionNames[change] : r.i===ref ? '当前参考帧' : '局部未能定位';
    text('focusPairState','帧 '+frameNumber(r.i)+' · '+reason+'。'+
      (!still?'请先在同段另一帧标记静止对照。':
        !ok(r)||!ok(still)?'重叠区不足，无法并排检查。':'静止对照为帧 '+frameNumber(still.i)+'。'));
  }
  function flipCause(kind) {
    const previous = causes.get(current().i);
    if (previous && previous !== kind && !confirm('替换这一帧的已有复核标记？')) return;
    $('focusCause').value = previous===kind?'':kind;
    $('focusCause').onchange();
  }
  $('focusStill').onclick = () => flipCause('still');
  $('focusRepeated').onclick = () => flipCause('repeat');
  $('focusMotion').ontoggle = () => {
    if (!$('focusMotion').open && rows) renderLocalPair();
  };
  $('focusCompare').onclick = async () => {
    if (!rows || checking || pendingPoint() || $('focusCompare').disabled) return;
    clearLocalPair();
    const ticket=localTurn, set=rows, still=stillFrame(), selected=current();
    const live=()=>ticket===localTurn && set===rows && sheet.open && $('focusMotion').open;
    $('focusCompare').disabled=true;
    text('focusPairState','正在复核静止帧与当前层…');
    try {
      const views=[];
      for (const v of [still,selected]) {
        if (!live()) return;
        const image=new Image();
        image.src='/studio/inspection/'+job.id+'/'+v.i;
        await image.decode();
        if (!live()) return;
        const figure=node('figure'), crop=node('canvas');
        const [w,h]=v.size;
        const extent=Math.max(4,Math.round(Math.min(w,h)*Number($('sceneRadius').value)));
        crop.width=crop.height=extent*2+1;
        crop.getContext('2d').drawImage(image,
          extent-Math.round(v.point[0]*(w-1)),extent-Math.round(v.point[1]*(h-1)));
        figure.append(node('figcaption',(v===still?'静止对照':'当前层')+' · '+frameNumber(v.i)),crop);
        views.push(figure);
      }
      const proof=await api('sceneVerify',{indices:ids,stamp:sceneStamp});
      if (!live() || proof.stamp!==sceneStamp) throw Error('原片已变化');
      $('focusLocalPair').replaceChildren(...views);
      text('focusPairState','按整帧对齐定位，保留预览原像素。局部位移和光斑仅作提示。');
    } catch {
      if (live()) text('focusPairState','未通过回读，请核对原片后重新分析。');
    } finally {
      if (live()) $('focusCompare').disabled=false;
    }
  };
  function renderFocus() {
    stackView();
    const panel = $('focusReview');
    panel.hidden = mode.value !== 'focus';
    $('sceneStrip').hidden = !panel.hidden;
    if (panel.hidden) {
      for (const [i,thumb] of focusThumbs) {
        const holder = $('sceneStrip').children[ids.indexOf(i)];
        if (holder && thumb.parentElement!==holder) holder.prepend(thumb);
      }
      clearLocalPair();
      return;
    }
    renderLocalPair();
    const r = current(),
      group = segment();
    const result = group.coverage,
      baseline = group.baseline;
    renderRail();
    $('focusCause').value = causes.get(r.i) || '';
    $('focusSplit').disabled = pos === 0;
    text('focusSplit', focusBreaks.has(r.i) ? '合并手动分段' : '从本帧拆分');
    const probe = focusSignal(r);
    syncAreaControls();
    renderAreas();
    press($('focusRaw'),nativeView);
    text('focusRaw',nativeView?'跟随观察点':'查看原坐标');
    text('focusAnchor','锚点 '+coords(rows.measuredPoint)+' · '+(zoom?'2.5×':'适应画面'));
    const detail = probe.status==='aligned' ?
      '局部校正 '+probe.offset.join(' / ')+' px · 相关度 '+probe.correlation.toFixed(2) :
      focusReason[probe.status] || '未定位';
    text('focusMatch',(nativeView?'原坐标预览 · 曲线仍按跟随结果计算。':'')+detail+
      (!probe.sample?' · 保留原坐标，不参与比较':
        !probe.sample.sharp?' · 纹理不足':probe.sample.partial?' · 边缘不参与比较':'')+
      (r.commonArea?.length?' · 虚线为整帧重叠边界':''));

    const direction =
      group.direction === 1 ? '近到远' : group.direction === -1 ? '远到近' : '推进方向待核';
    text('focusQuality', direction + ' · ' + (group.unverified ? '拍摄信息不全' : '拍摄信息齐全'));
    $('focusGroups').replaceChildren(
      ...rows.sequences.map((g, n) => {
        const from = frameNumber(g.indices[0]),
          to = frameNumber(g.indices.at(-1));
        const b = button(
          n + 1 + ' · ' + names[g.kind] + '　' + from + (to === from ? '' : '–' + to),
          () => jumpFocus(g.indices[0]),
        );
        b.append(node('small', reasons[g.boundary]));
        press(b, g === group);
        return b;
      }),
    );
    const frames = series(group);
    const value = focusValue;
    const peak = Math.max(1, ...frames.map(value));
    $('focusTrace').replaceChildren(
      ...frames.map((v) => {
        const n = frameNumber(v.i);
        const b = button('', () => jumpFocus(v.i));
        b.onkeydown = (e) => {
          const k = frames.indexOf(v);
          const target = {ArrowLeft:k-1,ArrowRight:k+1,Home:0,End:frames.length-1}[e.key];
          if (target === undefined) return;
          e.stopPropagation();
          e.preventDefault();
          if (!frames[target] || pendingPoint() || checking) return;
          safe(async () => {
            const at = ids.indexOf(frames[target].i);
            const painted = show(at, true);
            if (rows && pos===at && sheet.open) $('focusTrace').children[target]?.focus();
            await painted;
          });
        };
        const mark = node('i');
        mark.style.height = value(v) ? Math.max(2, Math.round((50 * value(v)) / peak)) + 'px' : '0px';
        const state = exclude.has(v.i) ? '已排除' : value(v) ? String(value(v)) : '无法比较';
        b.classList.toggle('excluded', exclude.has(v.i));
        const isPeak = !checking && result.best===v.i;
        if (isPeak) b.dataset.peak='true';
        b.append(focusThumbs.get(v.i),
          mark,node('small',String(n).padStart(2, '0')+(isPeak?' 峰值':value(v)?'':' —')));
        b.title = state;
        b.setAttribute('aria-label', '第 ' + n + ' 帧，' + state + (isPeak?'，候选峰值':''));
        press(b, v.i === r.i);
        return b;
      }),
    );
    const key = JSON.stringify([ref, r.i, rows.measuredPoint, $('sceneRadius').value]);
    text('focusFlag', notes.has(key) ? '撤销此处标记' : '标记补拍位置');
    $('focusNotes').replaceChildren(
      ...[...notes].map(([k, a]) => {
        const item = node('div', null, 'pcRow');
        item.append(
          node(
            'span',
            '补拍 · 帧 ' +
              frameNumber(a.frame) +
              ' · 参考帧 ' +
              frameNumber(a.ref) +
              ' · ' +
              coords(a.point),
          ),
          button('回到观察点', async () => {
            if (!rows) return;
            if (exclude.has(a.ref)) throw Error('请先恢复这张参考帧');
            if (ref !== a.ref) {
              comments.clear();
              regionHistory.length = 0;
            }
            pos = ids.indexOf(a.frame);
            $('sceneReference').value = ref = a.ref;
            point = a.point.slice();
            $('sceneRadius').value = a.radius;
            await run();
          }),
          button('移除标记', () => {
            notes.delete(k);
            renderFocus();
          }),
        );
        return item;
      }),
    );
    const riskBox = $('focusRisks');
    riskBox.replaceChildren();
    if (checking) return text('focusSummary', '正在核对排除后的覆盖范围…');
    const loss = !result.loss ? '' : ' · 峰值下降 ' + result.loss + '%';
    const counts =
      '保留 ' +
      result.retained.length +
      ' / ' +
      frames.length +
      ' 帧 · 可比 ' +
      result.comparable +
      ' 帧';
    const verdict =
      result.state === 'unknown'
        ? '覆盖未证实'
        : result.state === 'check'
          ? '建议补拍复核'
          : '观察点峰值在段内';
    const prior =
      baseline.best != null && exclude.has(baseline.best)
        ? ' · 已排除原峰值帧 ' + frameNumber(baseline.best)
        : '';
    text(
      'focusSummary',
      counts + ' · ' + verdict + loss + prior + (result.confidence === 'limited' ?
        ' · 可信度有限' : result.confidence === 'relative' ? ' · 相对可信' : ' · 证据不足'),
    );
    for (const issue of result.gaps) {
      const row = node('div', null, 'pcRow');
      row.append(node('b', risks[issue.kind]));
      for (const i of issue.refs) row.append(button('参考帧 ' + frameNumber(i), () => jumpFocus(i)));
      riskBox.append(row);
    }
  }
  $('focusFlag').onclick = () => {
    if (!rows || $('focusFlag').disabled) return;
    const frame = current().i,
      radius = $('sceneRadius').value;
    const key = JSON.stringify([ref, frame, rows.measuredPoint, radius]);
    if (notes.has(key)) notes.delete(key);
    else
      notes.set(key, {
        ref,
        frame,
        radius,
        point: rows.measuredPoint.slice(),
        atMark: segment().coverage,
      });
    renderFocus();
  };
  $('focusCause').onchange = () => {
    if (!rows) return;
    const kind = $('focusCause').value;
    if (kind) causes.set(current().i, kind);
    else causes.delete(current().i);
    renderLocalPair();
  };
  $('focusGap').onchange = () => {
    if (!$('focusGap').checkValidity() || !$('focusGap').value) {
      $('focusGap').value = String(rows?.focusGap || 6);
      status('最大间隔应为 1–600 秒，保留上次设置。');
    } else if (rows) safe(run);
  };
  $('focusSplit').onclick = () => {
    if (!rows || pos === 0) return;
    const i = current().i;
    if (focusBreaks.has(i)) focusBreaks.delete(i);
    else focusBreaks.add(i);
    safe(run);
  };
  async function updateCoverage() {
    discardTrial();
    if (verifiedLayers || stackPending) invalidateLayers('保留帧变化，请重新回读成品。');
    const ticket = ++focusTicket,
      data = rows;
    checking = true;
    stats();
    try {
      const next = await api('inspectScene', {
        indices: ids,
        reference: ref,
        point: rows.measuredPoint,
        radius: Number($('sceneRadius').value),
        stamp: sceneStamp,
        ...areaParams(),
        ...sequenceParams(),
      });
      if (ticket !== focusTicket || data !== rows) return;
      if (sceneStamp !== next.stamp) throw Error('项目已变化');
      rows.sequences = next.sequences;
      rows.focusAreas = next.focusAreas;
      checking = false;
      stats();
    } catch {
      if (ticket === focusTicket && data === rows) {
        invalidate();
        status('覆盖检查未完成，请重新分析。');
      }
    }
  }
  const split = new Set(),
    exclude = new Set();
  const label = (i) => job.rows[i].name;
  const status = (s) => text('sceneStatus', s);
  const current = () => rows.rows[pos];
  const clamp = (x) => Math.max(0, Math.min(1, x));
  const facades = new Map();
  let facadeTicket = 0,
    placing = false,
    cross = [0.5, 0.5];
  function clearFacade() {
    ++facadeTicket;
    placing = false;
    $('facadeResult').hidden = true;
    $('facadeImage').removeAttribute('src');
    text('facadeNote', '');
  }
  const guardKinds = {facade:'立面', furniture:'家具', sign:'招牌', window:'窗框', other:'其他'};
  const skipReasons = {fisheye:'鱼眼',slope:'斜面',intent:'刻意倾斜',manual:'手动判断'};
  function facadeChecks(entry) {
    const hints = current().directions || {};
    const summary={sparse:'独立线段不足',parallel:'近似平行，不估算交点',mixed:'方向不一致，需手动标记'};
    $('facadeGuides').replaceChildren(...['vertical','horizontal'].map(axis=>{
      const hint=hints[axis];
      const row=node('div');
      row.append(node('b',axis==='vertical'?'垂直方向':'水平方向'));
      if (hint?.state==='estimate') {
        const [x,y]=hint.point;
        const where = x>=0 && x<=1 && y>=0 && y<=1?'画内':'画外';
        row.append(node('small',where+'消失点 · '+coords([x,y])+' · '+hint.support.length+
          ' 条线支持 · 角度残差 '+hint.residual+'°'));
      } else row.append(node('small',summary[hint?.state] || '未估计'));
      return row;
    }));
    $('facadeRays').disabled=!Object.values(hints).some(g=>g.state==='estimate');
    const boxes=$('facadeZones');
    boxes.replaceChildren();
    const count=Math.max(0,Math.floor(((entry?.points.length||0)-4)/2));
    text('facadeCount',count+' / 6 个保护区');
    for (let k=0;k<count;k++) {
      const result=entry.result?.zones[k];
      const row=node('article'), content=node('div');
      const title=(k+1)+' · '+guardKinds[entry.kinds[k]];
      const edited=!result || !('edited' in result) ? '精修范围待核' :
        result.edited?'精修保留':'精修会裁切';
      const state=!result?'待预览':(result.intact?'修正保留':'修正会裁切')+' · '+edited;
      row.dataset.cut=String(!!result && (!result.intact || result.edited===null));
      content.append(node('b',title),node('small',state));
      const remove=button('移除',()=>{
        clearFacade();
        entry.points.splice(4+2*k,2);
        entry.kinds.splice(k,1);
        delete entry.result;
        showFacade();
        draw();
        $('facadeBox').focus();
      });
      remove.disabled = placing;
      remove.setAttribute('aria-label','移除保护区 '+title);
      row.append(content,remove);
      boxes.append(row);
    }
  }
  $('facadeRays').onchange=draw;
  function showFacade() {
    $('facade').hidden = mode.value !== 'lines';
    if ($('facade').hidden) return;
    const entry = facades.get(current().i);
    const n = entry?.points.length || 0;
    $('facadeUndo').disabled = !n;
    facadeChecks(entry);
    $('facadeRun').disabled = n < 4 || n%2!==0 || placing;
    $('facadeBox').disabled = n < 4 || n>=16 || placing;
    $('facadeSubject').disabled = placing && n>=4;
    $('facadeRestore').hidden = !entry?.skipped;
    $('facadeSkip').disabled = !!entry?.skipped;
    $('facadeReason').disabled = !!entry?.skipped;
    $('facadeReason').value = entry?.reason || 'manual';
    text('facadeDraw', n ? '重新标记立面' : '标记立面');
    text(
      'facadeNote',
      entry?.skipped
        ? '本帧保留原构图 · '+skipReasons[entry.reason]+'。'
        : placing
          ? '请标记' +
            (n<4?['左上角', '右上角', '右下角', '左下角'][n]:
              guardKinds[$('facadeSubject').value]+(n%2?'右下角':'左上角')) +
            ' · 可用方向键与回车。'
          : n >= 4
            ? '可预览修正，原图与精修设置保持不变。'
            : '',
    );
    if (entry?.result) {
      const data = entry.result,
        zone = data.zones.find(z=>!z.intact) || data.protected;
      const degree = (v) => (v === null ? '待核' : v + '°');
      $('facadeResult').hidden = false;
      $('facadeImage').src = 'data:image/jpeg;base64,' + data.preview;
      text('facadeLoss', '预计裁去 ' + data.loss + '% 画面 · ' + data.size.join(' × ') + ' px 预览');
      text(
        'facadeResidual',
        '线段倾角中位数 · 垂直 ' +
          degree(data.before.vertical) +
          ' → ' +
          degree(data.after.vertical) +
          ' · 水平 ' +
          degree(data.before.horizontal) +
          ' → ' +
          degree(data.after.horizontal),
      );
      text(
        'facadeGuard',
        zone
          ? (zone.intact ? '立面修正保留保护区' : '立面修正会裁掉部分保护区') +
              ('edited' in zone
                ? zone.edited
                  ? ' · 现有精修构图保留'
                  : ' · 现有精修构图可能裁切'
                : ' · RAW 显影范围待核')
          : '未设置保护区',
      );
    } else $('facadeResult').hidden = true;
  }
  function facadePlot(w, h, factor) {
    const marked = facades.get(current().i)?.points || [];
    const path = marked.slice(0, 4);
    cx.save();
    cx.shadowColor = '#000';
    cx.shadowBlur = 3;
    cx.strokeStyle = '#ffdc82';
    cx.lineWidth = Math.max(1, w / 300) / factor;
    cx.beginPath();
    path.forEach(([a, b], k) => (k ? cx.lineTo(a * w, b * h) : cx.moveTo(a * w, b * h)));
    if (path.length === 4) cx.closePath();
    cx.stroke();
    if ($('facadeRays').checked) {
      cx.save();
      cx.setLineDash([6/factor,4/factor]);
      cx.lineWidth=Math.max(1,w/530)/factor;
      for (const [axis,hint] of Object.entries(current().directions || {})) {
        if (hint.state!=='estimate') continue;
        const [x,y]=hint.point;
        cx.strokeStyle=axis==='vertical'?'#adfbed':'#ffe0aa';
        cx.beginPath();
        for (const i of hint.support) {
          const edge=current().edges[i];
          cx.moveTo(edge.x*w,edge.y*h);
          cx.lineTo(x*w,y*h);
        }
        cx.stroke();
      }
      cx.restore();
    }
    for (let k=4;k+1<marked.length;k+=2) {
      const [[a,b],[c,d]]=marked.slice(k,k+2);
      const n=(k-4)/2, zone=facades.get(current().i).result?.zones[n];
      cx.strokeStyle=zone && (!zone.intact || zone.edited===null)?'#ff995d':'#79f3dd';
      cx.strokeRect(a*w,b*h,(c-a)*w,(d-b)*h);
      cx.fillStyle=cx.strokeStyle;
      cx.font='600 '+Math.max(11,w/42)/factor+'px system-ui';
      cx.fillText(String(n+1),a*w+5/factor,b*h+Math.max(13,w/39)/factor);
    }
    for (const [n, [a, b]] of marked.entries()) {
      cx.fillStyle = n < 4 ? '#ffdc82' : '#79f3dd';
      cx.beginPath();
      cx.arc(a * w, b * h, Math.max(1.2, w / 110) / factor, 0, Math.PI * 2);
      cx.fill();
    }
    if (placing) {
      const size = Math.max(2, w / 50) / factor;
      cx.strokeStyle = '#fff';
      cx.strokeRect(cross[0] * w - size / 2, cross[1] * h - size / 2, size, size);
    }
    cx.restore();
  }
  function markFacade(pt) {
    if (!rows || !placing) return;
    const entry = facades.get(current().i);
    if (pt) {
      if (entry.points.length>=4 && entry.points.length%2===0) entry.kinds.push($('facadeSubject').value);
      entry.points.push(pt);
    } else {
      entry.points.pop();
      entry.kinds.length=Math.max(0,Math.ceil((entry.points.length-4)/2));
    }
    delete entry.result;
    clearFacade();
    placing = entry.points.length<4 || entry.points.length%2!==0;
    showFacade();
    draw();
  }
  function startFacade(fresh) {
    if (!rows) return;
    clearFacade();
    if (fresh) facades.set(current().i, {points:[],kinds:[]});
    else delete facades.get(current().i).result;
    placing = true;
    cross = [0.5, 0.5];
    zoom = false;
    showFacade();
    stats();
    draw();
    canvas.focus({ preventScroll: true });
  }
  $('facadeDraw').onclick = () => startFacade(true);
  $('facadeBox').onclick = () => startFacade(false);
  $('facadeUndo').onclick = () => {
    placing = true;
    markFacade(null);
  };
  $('facadeSkip').onclick = () => {
    clearFacade();
    facades.set(current().i, {points:[],kinds:[],skipped:true,reason:$('facadeReason').value,
      prior:facades.get(current().i)});
    showFacade();
    draw();
  };
  $('facadeRestore').onclick=()=>{
    const frame=current().i, prior=facades.get(frame)?.prior;
    clearFacade();
    if(prior) facades.set(frame,prior);
    else facades.delete(frame);
    showFacade();
    draw();
  };
  $('facadeRun').onclick = async () => {
    const ticket = ++facadeTicket,
      frame = current().i,
      entry = facades.get(frame);
    $('facadeRun').disabled = true;
    text('facadeNote', '正在核对构图…');
    try {
      const data = await api('sceneRectify', {
        indices: ids,
        stamp: sceneStamp,
        frame,
        quad: entry.points.slice(0, 4),
        zones:entry.kinds.map((kind,n)=>({kind,box:entry.points.slice(4+2*n,6+2*n)})),
      });
      if (ticket !== facadeTicket || !rows || !sheet.open) return;
      if (data.stamp !== sceneStamp) throw Error('原片已变化，请重新分析');
      delete data.stamp;
      entry.result = data;
      showFacade();
      draw();
    } catch (err) {
      if (ticket !== facadeTicket) return;
      delete entry.result;
      showFacade();
      text('facadeNote', err.message);
    }
  };
  function facadeClick(e) {
    if (!placing) return status('请先点击“标记立面”或“圈出保护区”。');
    const rect = canvas.getBoundingClientRect();
    const factor = zoom ? 2.5 : 1;
    cross = [(e.clientX - rect.left) / rect.width, (e.clientY - rect.top) / rect.height].map((v, n) =>
      clamp(Math.max(0, Math.min(1 - 1 / factor, current().point[n] - 0.5 / factor)) + v / factor),
    );
    markFacade(cross);
  }
  function facadeKeys(e) {
    if (!placing) return;
    const delta = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] }[e.key];
    if (!delta && e.key !== 'Enter') return;
    e.preventDefault();
    e.stopPropagation();
    if (!delta) return markFacade(cross);
    cross = cross.map((v, n) => clamp(v + delta[n] * (e.shiftKey ? 0.1 : 0.005)));
    draw();
    text('facadeNote', '位置 ' + coords(cross) + ' · 回车标记');
  }
  function facadeNotes() {
    return [...facades].map(([frame, entry]) => {
      const { preview, ...metrics } = entry.result || {};
      return {frame,skipped:!!entry.skipped,reason:entry.reason,points:entry.points,kinds:entry.kinds,metrics};
    });
  }
  function invalidate() {
    clearLocalPair();
    discardTrial();
    clearMotion();
    clearFacade();
    facades.clear();
    resetStack();
    ++focusTicket;
    checking=false;
    for (const k of ['focusNotes','focusRisks','focusGroups','focusTrace']) $(k).replaceChildren();
    if (!sheet.open) {
      clearFocusPins();
      field.value = '';
      $('focusTry').open = $('focusMotion').open = false;
      nativeView = false;
      focusThumbs.clear();
      focusBreaks.clear(); notes.clear(); causes.clear();
      railCalibration.clear(); railFlags.clear(); annotationStamp = null;
      text('stackAudit','');
      $('motionDesk').open = $('railDesk').open = false;
      $('stackDesk').open=false;
      $('stackDirection').value='forward';
      $('stackAnchor').value='point';
      $('focusGap').value='6';
    }
    clearRoute();
    hideRegions();
    resetPano();
    if (!sheet.open) {
      comments.clear();
      regionHistory.length=0;
    }
    ++epoch;
    ++paintTicket;
    rows = sceneStamp = null;
    $('sceneGroups').replaceChildren();
    $('sceneDownload').disabled = $('sceneHorizon').disabled = false;
    picture = null;
    $('sceneBody').hidden = true;
    $('sceneRun').disabled = false;
    for (const id of ['sceneRadius', 'sceneReference']) $(id).disabled = false;
    $('sceneStrip').replaceChildren();
    cx.clearRect(0, 0, canvas.width, canvas.height);
  }
  sheet.addEventListener('close', () => { if(!trip && !sheet.open)invalidate(); });
  $('sceneOpen').onclick = () =>
    safe(() => {
      if (!job || job.task || !chosen.size || chosen.size > 24)
        throw Error('完成检测后请选择 1–24 张照片');
      invalidate();
      ids = [...chosen].sort((a, b) => a - b);
      motion.clear();
      $('sceneDelta').checked = true;
      $('sceneHorizon').value = '50';
      split.clear();
      exclude.clear();
      ref = ids.includes(active) ? active : ids[0];
      pos = ids.indexOf(ref);
      point = [0.5, 0.5];
      zoom = false;
      $('sceneReference').replaceChildren(...ids.map((i) => new Option(label(i), i)));
      $('sceneReference').value = ref;
      status('已选择 ' + ids.length + ' 张 · 分析只在本机进行。');
      sheet.showModal();
    });
  function draw() {
    if (!picture || !rows) return;
    const r = current(),
      [w, h] = r.size;
    const probe = visibleProbe(r);
    const [x, y] = probe.point;
    canvas.width = w;
    canvas.height = h;
    cx.save();
    const factor = zoom ? 2.5 : 1;
    const sx = Math.max(0, Math.min(1 - 1 / factor, x - 0.5 / factor)),
      sy = Math.max(0, Math.min(1 - 1 / factor, y - 0.5 / factor));
    cx.scale(factor, factor);
    cx.translate(-sx * w, -sy * h);
    cx.drawImage(picture, 0, 0, w, h);
    cx.lineWidth = Math.max(1, w / 440) / factor;
    function box(rect, color) {
      if (!rect) return;
      const [a, b, c, d] = rect;
      cx.strokeStyle = color;
      cx.strokeRect(a * w, b * h, (c - a) * w, (d - b) * h);
    }
    if (mode.value === 'lines') {
      for (const l of r.edges) {
        cx.strokeStyle = l.vertical ? '#66edca' : '#ffc276';
        cx.beginPath();
        cx.moveTo(w * l.x, h * l.y);
        cx.lineTo(w * l.endX, h * l.endY);
        cx.stroke();
      }
      facadePlot(w,h,factor);
    } else if (mode.value === 'margin') box(r.border.box, '#02a284');
    else if (mode.value === 'exposure') {
      if ($('sceneDelta').checked && r.change && r.mapping?.matrix) {
        const [[a, b, c], [d, e, f]] = r.mapping.matrix,
          [rw, rh] = rows.rows[ids.indexOf(ref)].size;
        cx.save();
        const inv = new DOMMatrix([a, d, b, e, c, f]).inverse();
        cx.transform(inv.a, inv.b, inv.c, inv.d, inv.e, inv.f);
        r.change.forEach((amount, i) => {
          if (amount < 0.12) return;
          cx.fillStyle = 'rgba(255,139,59,' + Math.min(0.68, amount) + ')';
          cx.fillRect(((i % 12) * rw) / 12, (Math.floor(i / 12) * rh) / 8, rw / 12, rh / 8);
        });
        if (regionsAt === r && regionIndex.value !== '') {
          const [x0,y0,x1,y1] = r.regions[+regionIndex.value].rect;
          cx.strokeStyle = comments.get(regionKey())?.kind === 'long' ? '#7cddc0' : '#ffdf91';
          cx.strokeRect(x0*rw,y0*rh,(x1-x0)*rw,(y1-y0)*rh);
        }
        cx.restore();
      }
      cx.strokeStyle = '#fffc';
      cx.setLineDash([7, 6]);
      cx.beginPath();
      cx.moveTo(0, r.boundaryY);
      cx.lineTo(w, r.boundaryY);
      cx.stroke();
    } else {
      cx.shadowColor = 'black';
      cx.shadowBlur = 4;
      if (mode.value === 'focus' && r.commonArea?.length) {
        cx.save();
        cx.setLineDash([5/factor,5/factor]);
        cx.strokeStyle = '#ffdc8f';
        cx.beginPath();
        for (const [a,b] of r.commonArea) cx.lineTo(a*w,b*h);
        cx.closePath();
        cx.stroke();
        cx.restore();
      }
      if (probe.sample) box(probe.sample.rect, r.mapping ? '#84ffe4' : '#f6b366');
      else if (mode.value === 'focus') {
        cx.strokeStyle = '#ffdc8f';
        cx.beginPath();
        cx.arc(x*w,y*h,7/factor,0,Math.PI*2);
        cx.stroke();
      }
    }
    cx.restore();
  }
  function stats() {
    const r = current(),
      s = visibleProbe(r).sample,
      box = $('sceneStats'),
      m = r.mapping;
    const write = (v) => box.append(node('p', v));
    box.replaceChildren();
    text('sceneName', pos + 1 + ' / ' + ids.length + '　' + label(r.i));
    text(
      'sceneQuality',
      r.i === ref
        ? '当前参考帧'
        : m
          ? '重叠 ' + m.overlap + '% · 残差 ' + m.error + ' px · 缩放 ' + m.scale
          : '未能可靠对齐 · 仅显示相同坐标，不参与峰值比较',
    );
    $('motionDesk').hidden = $('landscapeControls').hidden = mode.value !== 'exposure';
    renderMotion();
    if (mode.value === 'exposure') {
      $('sceneMotion').value = motion.get(r.i) || '';
      const delta = r.delta?.seconds;
      text('sceneTiming',r.i===ref ? '时间基准' : delta == null ? '拍摄时差未知' :
        '相对参考帧 ' + (delta>0?'+':'') + delta + ' 秒 · ' +
        (r.delta.basis === 'offset' ? '按时区换算' : '同机时钟'));
      $('sceneDelta').disabled = !r.change;
      const source = { image: '图像文件预览', embedded: 'RAW 内嵌预览',
        developed: 'RAW 解码预览', unknown: 'RAW 预览来源待核' };
      write(source[r.previewOrigin] + ' · 8 位亮度，不能据此判断传感器剪切');
      if (r.change) {
        const peak = Math.max(...r.change);
        const which = r.change.indexOf(peak);
        write(peak < 0.12 ? '未见集中变化，请对照静止区域。' :
          '变化最明显处在参考帧第 ' + (Math.floor(which / 12) + 1) + ' 行第 ' +
          (which % 12 + 1) + ' 列 · 该格变化 ' + Math.round(peak * 100) + '%');
      }
      for (const [name, z] of [
        ['天空侧', r.top],
        ['地景侧', r.bottom],
      ]) {
        write(name + ' · 亮端 ' + z.white + '% · 暗端 ' + z.black + '% · 通道近上限 ' + z.clipped + '%');
        const graph = node('div', null, 'sceneHist');
        graph.setAttribute('role', 'img');
        graph.setAttribute('aria-label', name + '亮度直方图，各档像素数 ' + z.hist.join('、'));
        for (const n of z.hist) {
          const bar = node('i');
          bar.style.height = (n / Math.max(...z.hist)) * 100 + '%';
          graph.append(bar);
        }
        box.append(graph);
      }
      write('曝光补偿 ' + (r.ev ?? '未知') + ' EV · 焦距 ' + (r.focal ?? '未知') + ' mm');
      box.append(
        node('small', '按水平线分区。橙色为对齐后的亮度变化，可能来自光照或运动。运动说明只记录到本次检查，不改变判片。'),
      );
    } else if (mode.value === 'margin') {
      const b = r.border;
      write('四角亮度 · ' + b.corners.join(' / '));
      if (b.box) {
        const [l, t, a, d] = b.box;
        write('深色区域占比 ' + b.area + '%');
        write(
          '左 / 上 / 右 / 下边距　' +
            [l, t, 1 - a, 1 - d].map((v) => (v * 100).toFixed(1) + '%').join('　'),
        );
        write(b.touches ? '检测区域触边，请检查裁切' : '未发现深色区域触边');
      } else write('未能分离背景与主体，请人工复核。');
      box.append(node('small', '仅对白底深色物体估算。玻璃、白色物体、阴影与反光需人工核对。'));
    } else if (mode.value === 'lines') {
      for (const [name, v] of [
        ['垂线', true],
        ['水平线', false],
      ]) {
        const subset = r.edges.filter((l) => l.vertical === v);
        write(
          name +
            ' · ' +
            (subset.length
              ? subset
                  .slice(0, 4)
                  .map((l) => l.angle + '°')
                  .join('　')
              : '未找到可靠线段'),
        );
      }
      box.append(node('small', '按最长线段显示偏离角度。斜面、透视与刻意倾斜请按构图判断。'));
    } else {
      if (!s) write(mode.value==='focus' ? (nativeView ? '正在查看原始坐标，曲线仍按跟随结果计算。' :
        '局部未能可靠定位，保留原始坐标供目测。') : '观察点超出范围，请重新选择。');
      else {
        const base = rows.rows[ids.indexOf(ref)].sample;
        write('平均 RGB　' + s.rgb.join(' / '));
        if (mode.value === 'sample' && m && base) {
          write('相对参考帧　' + s.rgb.map((v, i) => (v - base.rgb[i]).toFixed(1)).join(' / '));
          write('任一通道接近亮端 ' + s.clipped + '%');
          write('取样只反映该位置的预览颜色。请手动确认同一人物和光源。');
        } else {
          const coverage = segment().coverage;
          write('局部清晰度　' + (s.sharp ?? '纹理不足'));
          if (s.partial) write('取样区触及边缘，暂不参与比较。');
          write(checking ? '正在重算覆盖…' : coverage.best == null ? '暂无可靠的同段峰值'
            : '本段候选峰值 · 第 ' + frameNumber(coverage.best) + ' 帧');
        }
      }
      box.append(
        node('small', '在参考帧点击取样，或聚焦图像后用方向键移动并按回车。倍率在切换时保留。'),
      );
    }
    showFacade();
    renderFocus();
    $('sceneExposure').hidden = mode.value !== 'exposure';
    text('sceneZoom', zoom ? '适应画面' : '放大局部');
    text('sceneExclude', exclude.has(r.i) ? '恢复本帧' : '从序列排除');
    $('sceneExclude').disabled = r.i === ref || checking || pendingPoint();
    $('sceneRestore').disabled = checking || pendingPoint();
    $('scenePrev').disabled = pos === 0;
    $('sceneNext').disabled = pos === ids.length - 1;
    $('scenePin').disabled = r.i === ref || exclude.has(r.i);
    text('sceneSplit', split.has(r.i) ? '取消手动拆分' : '从本帧拆分');
    $('sceneSplit').disabled = pos === 0;
    for (const el of $('sceneGroups').querySelectorAll('[data-frame]')) {
      press(el, Number(el.dataset.frame) === r.i);
    }
    for (const [k, el] of [...$('sceneStrip').children].entries()) {
      press(el, k === pos);
      el.classList.toggle('excluded', exclude.has(ids[k]));
      el.setAttribute(
        'aria-label',
        '第 ' +
          (k + 1) +
          ' 帧' +
          (exclude.has(ids[k]) ? '，已排除' : '') +
          (ids[k] === ref ? '，参考帧' : ''),
      );
    }
  }
  const regionIndex = $('regionIndex'), regionType = $('regionType');
  for (const o of $('sceneMotion').options) regionType.add(new Option(o.textContent,o.value));
  let regionTurn = 0, regionsAt = null;
  const comments = new Map(), regionHistory = [];
  const regionKey = () => [ref,current().i,regionIndex.value].join('/');
  // A return is only a visual comparison against an immutable, source-bound scope.
  let proofEpoch = 0, returnProof = null, annotationStamp = null;
  const motionKinds = new Set(['leaves', 'water', 'clouds', 'people', 'long']);
  function clearMotion(message = '') {
    ++proofEpoch;
    returnProof = null;
    $('motionProof').hidden = true;
    $('motionProof').width = $('motionProof').height = 0;
    $('motionImage').value = $('motionRestore').value = '';
    text('motionRegionStatus', message);
  }
  function motionScope() {
    const areas = [...comments.values()].filter(a => a.send && a.reference === ref &&
      !exclude.has(a.frame) && motionKinds.has(a.kind) &&
      rows.rows.find(r => r.i === a.frame)?.regions?.some(region =>
        region.pixels && JSON.stringify(region.rect) === JSON.stringify(a.rect)));
    return { stamp: sceneStamp, reference: ref, areas };
  }
  function renderMotion() {
    const scope = motionScope(), k = regionKey();
    const canSend = regionsAt === current() && !regionType.disabled &&
      !exclude.has(current().i) && !!current().regions?.[+regionIndex.value]?.pixels &&
      motionKinds.has(comments.get(k)?.kind);
    $('regionSend').disabled = !canSend;
    $('regionSend').checked = canSend && !!comments.get(k)?.send;
    $('motionImage').disabled = !scope.areas.length;
    text('motionCount', scope.areas.length + ' 处');
    $('motionList').replaceChildren(...scope.areas.map((a,i) => {
      const kind = [...regionType.options].find(o => o.value === a.kind).text;
      return node('small', (i+1) + ' · 帧 ' + frameNumber(a.frame) + ' · ' + kind +
        ' · ' + coords(a.rect.slice(0,2)) + ' → ' + coords(a.rect.slice(2)));
    }));
    if (returnProof && JSON.stringify(returnProof.scope) !== JSON.stringify(scope))
      clearMotion('外修范围已变更，请重新核对回片。');
  }
  $('regionSend').onchange = () => {
    const key = regionKey(), prior = comments.get(key);
    if (!prior || $('regionSend').disabled) return;
    regionHistory.push([key, prior]);
    if (regionHistory.length > 64) regionHistory.shift();
    comments.set(key, {...prior, send:$('regionSend').checked});
    $('regionUndo').disabled = false;
    renderMotion();
  };
  $('motionRestore').onchange = async (event) => {
    const file = event.target.files[0], snapshot = rows;
    event.target.value = '';
    if (!snapshot || !file) return;
    const ticket = ++proofEpoch;
    try {
      if (file.size > 2 * 1024 * 1024) throw Error();
      const doc = JSON.parse(await file.text());
      if (ticket !== proofEpoch || rows !== snapshot) return;
      const plan = doc.motionScope;
      if (doc.schema !== 'pixcull.preview-check.v1' || plan?.stamp !== sceneStamp ||
        plan.reference !== ref || !Array.isArray(plan.areas) || !plan.areas.length ||
        plan.areas.length > 144) throw Error();
      const next = new Map();
      for (const a of plan.areas) {
        const r = rows.rows.find(row => row.i === a.frame);
        const n = r?.regions?.findIndex(piece => piece.pixels &&
          JSON.stringify(piece.rect) === JSON.stringify(a.rect));
        if (!(n >= 0) || !motionKinds.has(a.kind) || a.reference !== ref ||
          exclude.has(a.frame) || a.send !== true) throw Error();
        next.set([ref,a.frame,n].join('/'), {frame:a.frame, reference:ref,
          rect:r.regions[n].rect, kind:a.kind, send:true});
      }
      if (next.size !== plan.areas.length) throw Error();
      if (motionScope().areas.length && !confirm('替换当前外修范围？')) return;
      const verify = await api('sceneVerify', {indices:ids,stamp:sceneStamp});
      if (ticket !== proofEpoch || rows !== snapshot) return;
      if (verify.stamp !== sceneStamp || plan.areas.some(a => exclude.has(a.frame))) throw Error();
      for (const [k,v] of comments) if (v.send) comments.set(k,{...v,send:false});
      for (const [k,v] of next) comments.set(k,v);
      regionHistory.length = 0;
      clearMotion('已按原参考帧恢复 ' + next.size + ' 处范围。请选择回片。');
      renderMotion();
      void compareRegions();
    } catch {
      if (ticket === proofEpoch && rows === snapshot)
        text('motionRegionStatus','记录与当前选区、原片或参考帧不符，已保留当前范围。');
    }
  };
  $('motionImage').onchange = async (event) => {
    const file = event.target.files[0], snapshot = rows;
    if (!file || !snapshot) return;
    clearMotion('正在核对原片和回片…');
    const ticket = proofEpoch, scope = motionScope();
    const live = () => ticket === proofEpoch && snapshot === rows && sheet.open;
    let url;
    try {
      if (!scope.areas.length || file.size > 24*1024*1024 ||
          !['image/jpeg','image/png','image/webp'].includes(file.type))
        throw Error('请选择 24 MiB 以内的 JPEG、PNG 或 WebP 回片。');
      const check = await api('sceneVerify', {indices:ids,stamp:sceneStamp});
      if (!live()) return;
      if (check.stamp !== scope.stamp) throw Error('请重新核对原片。');
      url = URL.createObjectURL(file);
      const img = new Image();
      img.src = url;
      await img.decode();
      if (!live()) return;
      const [w,h] = snapshot.rows[ids.indexOf(ref)].size;
      if (Math.abs((img.naturalWidth/img.naturalHeight)/(w/h)-1) > 0.01)
        throw Error('回片与参考帧比例不同，无法套用原范围。');
      if (JSON.stringify(scope) !== JSON.stringify(motionScope()))
        throw Error('外修范围已变更，请重新选择回片。');
      const proof = $('motionProof');
      proof.width = w; proof.height = h;
      const ctx = proof.getContext('2d');
      ctx.drawImage(img,0,0,w,h);
      ctx.lineWidth = 3; ctx.strokeStyle = ctx.fillStyle = '#63ffe2';
      ctx.font = 'bold 16px system-ui';
      scope.areas.forEach(({rect:[x,y,r,b]},n) => {
        ctx.strokeRect(x*w,y*h,(r-x)*w,(b-y)*h);
        ctx.fillText(n+1,x*w+4,Math.max(17,y*h-4));
      });
      proof.hidden = false;
      returnProof = {scope, width:img.naturalWidth, height:img.naturalHeight, status:'manual-review'};
      text('motionRegionStatus','已套用原 ' + scope.areas.length + ' 处范围。请核对构图和细节，未自动通过。');
    } catch (err) {
      if (live()) clearMotion(err.name === 'Error' ? err.message : '回片无法解码，请换一张。');
    } finally {
      if (url) URL.revokeObjectURL(url);
    }
  };
  function hideRegions() {
    ++regionTurn;
    regionsAt = null;
    $('sceneRegions').hidden = true;
    regionIndex.replaceChildren();
    for (const id of ['regionBase','regionNow']) $(id).width = 0;
  }
  async function compareRegions() {
    if (!rows || mode.value !== 'exposure' || !picture || !current().regions?.length) {
      hideRegions();
      return;
    }
    const r = current(), ticket = ++regionTurn;
    if (regionsAt !== r) {
      regionIndex.replaceChildren();
      r.regions.forEach((part,n) => {
        regionIndex.add(new Option(part.pixels ? '变化区 '+(n+1)+' · '+part.pixels+' px' : '静止对照',n));
      });
      regionsAt = r;
    }
    $('sceneRegions').hidden = false;
    $('regionUndo').disabled = !regionHistory.length;
    regionType.value = comments.get(regionKey())?.kind || '';
    regionType.disabled = true;
    $('regionSend').disabled = true;
    for (const id of ['regionBase','regionNow']) $(id).width = 0;
    text('regionHint','正在对齐局部…');
    const anchor = new Image();
    anchor.src = '/studio/inspection/' + job.id + '/' + ref;
    try { await anchor.decode(); }
    catch {
      if (ticket===regionTurn) text('regionHint','参考帧不可用，请重新分析。');
      return;
    }
    if (ticket!==regionTurn || !sheet.open || !picture) return;
    const [rw,rh] = rows.rows[ids.indexOf(ref)].size;
    const [x,y,x1,y1] = r.regions[Number(regionIndex.value)].rect;
    const size=Math.min(Math.max((x1-x)*rw,(y1-y)*rh,36)*1.25,Math.min(rw,rh));
    const left=Math.max(0,Math.min(rw-size,(x+x1)*rw/2-size/2));
    const top=Math.max(0,Math.min(rh-size,(y+y1)*rh/2-size/2));
    for (const [panel,image] of [[$('regionBase'),anchor],[$('regionNow'),picture]]) {
      panel.width=panel.height=240;
      const context=panel.getContext('2d');
      context.scale(240/size,240/size);
      context.translate(-left,-top);
      if (image===picture) {
        const [[a,b,c],[d,e,f]]=r.mapping.matrix;
        context.transform(a,d,b,e,c,f);
        context.drawImage(image,0,0,...r.size);
      } else context.drawImage(image,0,0,rw,rh);
    }
    regionType.disabled = false;
    renderMotion();
    text('regionHint','按参考帧对齐的预览。差异可能来自曝光或视差，请手动注明。');
  }
  regionIndex.onchange=()=>{ draw(); void compareRegions(); };
  regionType.onchange=()=>{
    if (!rows || regionsAt!==current() || regionType.disabled) return;
    const key=regionKey();
    regionHistory.push([key,comments.get(key)]);
    if (regionHistory.length>64) regionHistory.shift();
    if (regionType.value) comments.set(key,{frame:current().i,reference:ref,
      rect:current().regions[+regionIndex.value].rect, kind:regionType.value});
    else comments.delete(key);
    $('regionUndo').disabled=false;
    renderMotion();
    draw();
  };
  $('regionUndo').onclick=()=>{
    if (!regionHistory.length) return;
    const [key,entry]=regionHistory.pop();
    if (entry) comments.set(key,entry);
    else comments.delete(key);
    regionType.value=comments.get(regionKey())?.kind || '';
    $('regionUndo').disabled=!regionHistory.length;
    renderMotion();
    draw();
  };
  let activePaint;
  async function show(k, stayOnTrace = false) {
    if (!rows || k < 0 || k >= ids.length) return;
    if (pendingPoint()) point=rows.measuredPoint.slice();
    if (trialWork && !segment().indices.includes(ids[k])) discardTrial('已切换焦点段。');
    const t = ++paintTicket;
    clearFacade();
    pos = k;
    hideRegions();
    picture = null;
    cx.clearRect(0, 0, canvas.width, canvas.height);
    stats();
    // Move keyboard focus immediately. During a burst of navigation keep one
    // in-flight preview and only start the most recent outstanding request.
    if (activePaint) await activePaint;
    if (t !== paintTicket || !sheet.open) return;
    const next = new Image();
    next.src = '/studio/inspection/' + job.id + '/' + ids[pos];
    const paint = next.decode().then(()=>true,()=>false);
    activePaint = paint;
    const ok = await paint;
    if (activePaint === paint) activePaint = null;
    if (t !== paintTicket || !sheet.open) return;
    if (!ok) {
      status('预览不可用，请检查原片。');
      return;
    }
    picture = next;
    void compareRegions();
    draw();
    if (stayOnTrace) return;
    const strip = $('sceneStrip'), selected = strip.children[pos];
    if (selected) {
      const item = selected.getBoundingClientRect(), bounds = strip.getBoundingClientRect();
      strip.scrollLeft += Math.min(0,item.left-bounds.left)+Math.max(0,item.right-bounds.right);
    }
    if (mode.value === 'focus' && document.activeElement === canvas) canvas.scrollIntoView({block:'nearest'});
  }
  async function run() {
    invalidate();
    const t = epoch;
    const project = job.id,
      version = job.revision;
    $('sceneRun').disabled = true;
    for (const id of ['sceneRadius', 'sceneReference']) $(id).disabled = true;
    status('正在核对 ' + ids.length + ' 帧，可随时关闭窗口。');
    try {
      const data = await api('inspectScene', {
        indices: ids,
        reference: ref,
        point,
        radius: Number($('sceneRadius').value),
        horizon: Number($('sceneHorizon').value),
        gap: $('sceneGap').valueAsNumber,
        levels: $('sceneLevels').value.split(',').map(Number),
        split: [...split],
        ...areaParams(),
        ...sequenceParams(),
      });
      if (t !== epoch || !sheet.open) return;
      if (job.id !== project || job.revision !== version) throw Error('项目已变化，请重新分析');
      if (annotationStamp && annotationStamp !== data.stamp) {
        comments.clear(); regionHistory.length = 0; motion.clear();
        railCalibration.clear(); railFlags.clear(); notes.clear(); causes.clear();
        clearFocusPins();
        focusThumbs.clear();
        data.focusAreas = [];
      }
      annotationStamp = sceneStamp = data.stamp;
      delete data.stamp;
      rows = data;
      rows.focusGap=$('focusGap').valueAsNumber;
      $('sceneBody').hidden = false;
      const peak = Math.max(1, ...rows.rows.map(focusValue));
      rows.rows.forEach((r, i) => {
        const b = button('', () => show(i)),
          measure = node('progress');
        measure.max = peak;
        measure.value = focusValue(r);
        measure.title = String(focusValue(r) || (focusSignal(r).sample ? '当前区域无法比较' : '未对齐'));
        if (!focusThumbs.has(r.i)) focusThumbs.set(r.i,img(r.i));
        b.append(
          focusThumbs.get(r.i),
          node('small', (r.i === ref ? '参考 · ' : '') + String(i + 1).padStart(2, '0')),
          measure,
        );
        $('sceneStrip').append(b);
      });
      const groups = $('sceneGroups');
      groups.replaceChildren();
      for (const [n, g] of rows.groups.entries()) {
        const msg = [
          g.missing.length
            ? (g.unknown.length ? '未证实 ' : '缺少 ') + g.missing.join('/') + ' EV'
            : '档位齐全',
          g.repeat.length ? '重复 ' + g.repeat.join('/') + ' EV' : '',
          g.unknown.length ? g.unknown.length + ' 帧档位不明' : '',
          g.unverified ? '机位、时间或焦距未核实' : '',
        ].filter(Boolean);
        const reasons = { start: '首帧', split: '手动拆分', cycle: '上一组已齐',
          camera: '机位改变', model: '机型改变', focal: '焦距改变', zone: '时区改变',
          gap: '拍摄间隔超限', rewind: '时间回退' };
        const card = node('section', null, 'evCycle');
        const title = '第 ' + (n + 1) + ' 组 · ' + reasons[g.boundary];
        card.append(node('strong', title), node('small', msg.join(' · ')));
        const slots = node('div', null, 'evSlots');
        for (const slot of [...g.evFrames, ...(g.unknown.length ? [{ev:null, indices:g.unknown}] : [])]) {
          const label = slot.ev === null ? '未匹配' : (slot.ev > 0 ? '+' : '') + slot.ev + ' EV';
          const cell = node('div');
          cell.append(node('strong', label));
          if (!slot.indices.length) {
            cell.classList.add('evMissing');
            cell.append(node('small', g.unknown.length ? '未证实' : '缺档'));
          }
          for (const i of slot.indices) {
            const number = ids.indexOf(i) + 1;
            const jump = button('帧 ' + number, () => safe(async () => {
              await show(number - 1);
              if (sheet.open && rows) canvas.focus();
            }));
            jump.dataset.frame = i;
            jump.setAttribute('aria-label', title + '，' + label + '，查看第 ' + number + ' 帧');
            if (slot.indices.length > 1 && slot.ev !== null) cell.classList.add('evRepeat');
            cell.append(jump);
          }
          slots.append(cell);
        }
        card.append(slots);
        groups.append(card);
      }
      status(
        '仅供复核 · 未可靠对齐 ' +
          rows.rows.filter((r) => !r.mapping).length +
          ' 帧 · 排除只影响导出的序列顺序。',
      );
      await show(pos);
    } catch (e) {
      if (t === epoch) {
        status('检查未完成，请核对原片与参数。');
        throw e;
      }
    } finally {
      if (t === epoch) {
        $('sceneRun').disabled = false;
        for (const id of ['sceneRadius', 'sceneReference']) $(id).disabled = false;
      }
    }
  }
  $('sceneRun').onclick = () => safe(run);
  $('scenePrev').onclick = () => safe(() => show(pos - 1));
  $('sceneNext').onclick = () => safe(() => show(pos + 1));
  $('sceneZoom').onclick = () => {
    zoom = !zoom;
    stats();
    draw();
  };
  mode.onchange = () => {
    clearFacade();
    if (rows) {
      void compareRegions();
      stats();
      draw();
    }
  };
  function pin() {
    comments.clear();
    regionHistory.length = 0;
    nativeView = false;
    ref = Number($('sceneReference').value);
    exclude.delete(ref);
    pos = ids.indexOf(ref);
    point = [0.5, 0.5];
    if (rows) safe(run);
    else invalidate();
  }
  $('sceneReference').onchange = pin;
  $('scenePin').onclick = () => {
    $('sceneReference').value = current().i;
    pin();
  };
  $('sceneDelta').onchange = draw;
  $('sceneMotion').onchange = () => {
    if (!rows) return;
    const note = $('sceneMotion').value;
    if (note) motion.set(current().i, note);
    else motion.delete(current().i);
  };
  $('sceneHorizon').onchange = () => safe(async () => {
    // Updating the horizon must not discard manual panorama edits or EV splits.
    if (!rows) return;
    const t = epoch, horizon = Number($('sceneHorizon').value);
    $('sceneDownload').disabled = $('sceneHorizon').disabled = true;
    try {
      const data = await api('inspectScene', {
        indices: ids, reference: ref, point, radius: Number($('sceneRadius').value),
        levels: rows.levels, gap: $('sceneGap').valueAsNumber, split: [...split],
        stamp: sceneStamp, horizon,
      });
      if (epoch !== t || !sheet.open) return;
      if (data.stamp !== sceneStamp) throw Error('原片已变化，请重新分析');
      for (const [k, { top, bottom, boundaryY }] of data.rows.entries()) {
        Object.assign(rows.rows[k], { top, bottom, boundaryY });
      }
      rows.horizon = horizon;
      stats();
      draw();
    } catch (e) {
      if (epoch !== t) return;
      $('sceneHorizon').value = String(rows.horizon);
      status(e.message + '，保留上次分区。');
    } finally {
      if (epoch === t) $('sceneDownload').disabled = $('sceneHorizon').disabled = false;
    }
  });
  for (const id of ['sceneLevels', 'sceneGap', 'sceneRadius'])
    $(id).onchange = () => {
      if (rows) safe(run);
      else invalidate();
    };
  $('sceneSplit').onclick = () => {
    const i = current().i;
    if (split.has(i)) split.delete(i);
    else split.add(i);
    safe(run);
  };
  $('sceneExclude').onclick = () => {
    const r = current();
    if (checking || pendingPoint() || r.i===ref) return;
    if (exclude.has(r.i)) exclude.delete(r.i);
    else {
      const peak = focusValue(r) && !series(segment()).some(
        v=>v.i!==r.i && !exclude.has(v.i) && focusValue(v)>=focusValue(r));
      const atRisk = rows.focusAreas.flatMap((area,n)=>
        area.segments.some(s=>s.coverage.best===r.i)?[n+1]:[]);
      const warning = [peak?'当前观察区的唯一清晰峰值':'',
        atRisk.length?'补拍卡区域 '+atRisk.join('、')+' 的候选峰值':''].filter(Boolean);
      if (warning.length && !confirm('当前帧是'+warning.join('，也是')+'。仍要从序列排除？')) return;
      exclude.add(r.i);
    }
    void updateCoverage();
    renderRoute();
  };
  $('sceneRestore').onclick = () => {
    exclude.clear();
    void updateCoverage();
    renderRoute();
  };
  let route = [], routeHistory = [], routeTurn = 0;
  const routeDrafts = new Map();
  const routeBox = $('routeRows'), routeStart = $('routeStart'), routeSave = $('routeSave');
  const routeState = (s) => text('routeState',s);
  // The long-sheet entry shares the cover editor, but never requests
  // full image comparisons for the whole selection.
  const journey = $('journeyDesk'),
    reader = $('journeyRead'),
    tourStop = $('journeyStop');
  const tourProgress = $('journeyProgress'),
    journeyPreview = $('journeyPreview');
  const pageLength = 8;
  let trip = null,
    tripPage = 0,
    routeVersion = 0;
  const tripStatus = (s) => text('journeyStatus', s);
  const zone = $('journeyZone'),
    gap = $('journeyGap'),
    steps = $('journeyLevels');
  steps.replaceChildren(...[...$('sceneLevels').options].map((o) => o.cloneNode(true)));
  for (let n = -720; n <= 840; n += 15) {
    const pad = (value) => String(value).padStart(2, '0');
    const label =
      'UTC' + (n < 0 ? '−' : '+') + pad(Math.floor(Math.abs(n) / 60)) + ':' + pad(Math.abs(n) % 60);
    zone.add(new Option(label, String(n)));
  }
  function tripValid(t) {
    return (
      !!t &&
      trip === t &&
      journey.open &&
      job?.id === t.id &&
      job.revision === t.revision &&
      job.itemOrder === t.itemOrder &&
      !job.task &&
      chosen.size === t.indices.length &&
      t.indices.every((i) => chosen.has(i))
    );
  }
  function tripParams(t) {
    return { id: t.id, revision: t.revision, itemOrder: t.itemOrder };
  }
  function dropTicket(t) {
    if (!t?.ticket) return;
    const ticket = t.ticket;
    t.ticket = null;
    api('journeyCancel', { ...tripParams(t), ticket }).catch(() => {});
  }
  function tripBusy(working) {
    reader.disabled = working;
    $('journeyControls').inert = working;
    tourProgress.hidden = !working;
    tourStop.hidden = !working;
    journey.setAttribute('aria-busy', String(working));
  }
  function stopTrip(t) {
    if (!t) return;
    ++t.serial;
    t.wake?.();
    dropTicket(t);
    t.paused = false;
    reader.textContent = '允许本次读取地点与时间';
    tripBusy(false);
  }
  function resetTrip() {
    if (!trip) return;
    stopTrip(trip);
    trip = null;
    if (journeyPreview.open) journeyPreview.close();
    clearRoute();
    $('sceneRoute').append($('routeEditor'));
    routeStart.hidden = $('routeShortHint').hidden = false;
    $('journeyResults').hidden = true;
    $('routeEditor').inert = false;
    ids = [];
    exclude.clear();
    tripStatus('');
    text('journeySelection', '');
    text('journeyRange', '');
  }
  journey.addEventListener('close', () => {
    if (!journey.open) resetTrip();
  });
  $('journeyOpen').onclick = () =>
    safe(() => {
      if (sheet.open || journey.open) return;
      if (!job || job.task || !chosen.size || chosen.size > 1200)
        throw Error('请结束检测，选择 1–1200 张照片。');
      if ([...chosen].some((i) => job.rows[i].darkFrame)) throw Error('请移出暗场帧后再编排旅行合集。');
      resetTrip();
      clearRoute();
      exclude.clear();
      ids = [...chosen].sort((a, b) => a - b);
      trip = {
        id: job.id,
        revision: job.revision,
        itemOrder: job.itemOrder,
        indices: ids,
        serial: 0,
        done: 0,
      };
      routeStart.hidden = $('routeShortHint').hidden = true;
      $('journeyEditor').append($('routeEditor'));
      $('journeyResults').hidden = true;
      text('journeySelection', ids.length + ' 张 · 按图库顺序读取 · 每组保留一张封面');
      tripStatus('只在本机解析。清单不含坐标和文件名，请勿在别名中填写敏感信息。');
      zone.value = '';
      steps.selectedIndex = 0;
      gap.value = '6';
      tripBusy(false);
      journey.showModal();
    });
  tourStop.onclick = () => {
    stopTrip(trip);
    tripStatus('已停止读取并清除临时记录。');
    reader.focus();
  };
  for (const input of [zone, gap, steps])
    input.oninput = () => {
      if (!trip || (!trip.paused && !route.length)) return;
      if (trip.paused) stopTrip(trip);
      routeSave.disabled = true;
      trip.changed = true;
      ++routeVersion;
      tripStatus('条件已改，当前编排仍按原条件显示。请重新读取后保存。');
    };
  reader.onclick = async () => {
    const t = trip;
    if (!tripValid(t)) return tripStatus('选区或项目已变，请重新打开旅行合集。');
    if (!gap.value || !gap.checkValidity()) return gap.reportValidity();
    if (route.length && !confirm('重新读取将清除手填别名、封面及未应用的编排，继续吗？')) return;
    const serial = ++t.serial;
    const live = () => t === trip && serial === t.serial && journey.open;
    const check = () => {
      if (!tripValid(t)) throw Error('选区或项目已变，请重新打开旅行合集。');
    };
    clearRoute();
    $('journeyResults').hidden = true;
    tripBusy(true);
    tourProgress.max = ids.length;
    tripStatus('正在核对本机拍摄信息…');
    try {
      if (!t.paused) {
        t.done = tourProgress.value = 0;
        const start = await api('journeyBegin', {
          ...tripParams(t),
          indices: t.indices,
          confirm: true,
          levels: steps.value.split(',').map(Number),
          gap: gap.valueAsNumber,
          zone: zone.value === '' ? null : Number(zone.value),
        });
        if (!live()) {
          dropTicket({ ...t, ticket: start.ticket });
          return;
        }
        t.ticket = start.ticket;
      }
      t.paused = t.changed = false;
      while (live()) {
        check();
        const reply = await api('journeyNext', { ...tripParams(t), ticket: t.ticket, start: t.done });
        if (!live()) return;
        check();
        if (!reply.paused && !(reply.done > t.done && reply.done <= ids.length))
          throw Error('读取中断，请重新核对。');
        t.done = tourProgress.value = reply.done;
        if (reply.paused) {
          t.paused = true;
          reader.textContent = '继续读取';
          tripStatus(
            '设备负载较高，已在 RAW 解码前暂停。已读 ' + t.done + ' / ' + ids.length + '，请在 5 分钟内继续。'
          );
          return;
        }
        tripStatus('已读 ' + t.done + ' / ' + ids.length + ' 张');
        if (reply.groups) {
          t.ticket = null;
          t.stamp = reply.stamp;
          route = reply.groups;
          tripPage = 0;
          $('journeyResults').hidden = false;
          renderRoute();
          tripStatus(
            '已读取 ' +
              t.done +
              ' 张 · ' +
              reply.zoneCount +
              ' 个已知时区 · ' +
              reply.unknownZone +
              ' 张缺时区。' +
              (zone.value !== '' ? '缺时区的帧请手动填写拍摄日。' : '按各相机本地时间编排。')
          );
          reader.textContent = '重新读取';
          return;
        }
        if (reply.restMs)
          await new Promise((resolve) => {
            const timer = setTimeout(resolve, reply.restMs);
            t.wake = () => {
              clearTimeout(timer);
              resolve();
            };
          });
        t.wake = null;
      }
    } catch (e) {
      if (live()) {
        dropTicket(t);
        t.paused = false;
        reader.textContent = '重新读取';
        tripStatus(e.message);
      }
    } finally {
      if (live()) {
        tripBusy(false);
        if (t.paused) tourStop.hidden = false;
      }
    }
  };
  function goPage(delta) {
    if (!trip || !tripValid(trip)) return;
    tripPage += delta;
    renderRoute();
    $('journeyRange').focus();
  }
  $('journeyBack').onclick = () => goPage(-1);
  $('journeyForward').onclick = () => goPage(1);
  function inspectGroup(group) {
    const t = trip;
    if (!tripValid(t)) return tripStatus('选区或项目已变，请重新读取。');
    let at = group.members.indexOf(group.cover);
    const pick = $('journeyPick');
    const showFrame = () => {
      const i = group.members[at],
        photo = img(i, true);
      photo.id = 'journeyImage';
      photo.alt = '组内照片 #' + (i + 1);
      text('journeyMember', '#' + (i + 1) + ' · ' + (at + 1) + ' / ' + group.members.length);
      $('journeyPrev').disabled = at === 0;
      $('journeyNext').disabled = at === group.members.length - 1;
      pick.disabled = true;
      text('journeyIssue', '正在读取…');
      const ready = () => tripValid(t) && photo.isConnected && journeyPreview.open;
      photo.onload = () => {
        if (!ready()) return;
        pick.disabled = group.cover === i || routeDrafts.has(group.n);
        text(
          'journeyIssue',
          routeDrafts.has(group.n) ? '请先应用当前编排。' : group.cover === i ? '当前封面' : ''
        );
      };
      photo.onerror = () => {
        if (ready()) text('journeyIssue', '预览不可用，暂不能设为封面。');
      };
      $('journeyImage').replaceWith(photo);
    };
    $('journeyPrev').onclick = () => {
      if (at > 0) {
        at--;
        showFrame();
      }
    };
    $('journeyNext').onclick = () => {
      if (at + 1 < group.members.length) {
        at++;
        showFrame();
      }
    };
    pick.onclick = () => {
      if (pick.disabled || !tripValid(t)) return;
      routeEdit(group.n, { cover: group.members[at] });
      journeyPreview.close();
      routeBox.querySelector('[data-route="' + group.n + '"]')?.focus();
    };
    journeyPreview.showModal();
    showFrame();
  }
  journeyPreview.addEventListener('close', () => {
    const photo = $('journeyImage');
    photo.onload = photo.onerror = null;
    photo.removeAttribute('src');
    $('journeyNext').onclick = $('journeyPrev').onclick = $('journeyPick').onclick = null;
  });
  function clearRoute() {
    ++routeTurn;
    ++routeVersion;
    route = [];
    routeHistory = [];
    routeDrafts.clear();
    routeBox.replaceChildren();
    routeStart.disabled = false;
    $('routeUndo').disabled = routeSave.disabled = true;
    routeState('');
  }
  function routeList() {
    const days = ['清晨','日间','傍晚','日落至深夜','夜间','未确定'];
    const list = route.map((r,n)=>({...r,n, members:r.members.filter(i => !exclude.has(i) && !job.rows[i].darkFrame)}))
      .filter(r=>r.members.length);
    for (const r of list) if (!r.members.includes(r.cover)) r.cover = r.members[0];
    return list.sort((a,b) => a.place.localeCompare(b.place,'zh-CN',{numeric:true}) ||
      a.day.localeCompare(b.day) || days.indexOf(a.period)-days.indexOf(b.period) || a.n-b.n);
  }
  function routeEdit(n, fields) {
    if (!route[n]) return;
    routeDrafts.delete(n);
    if (Object.keys(fields).every(k=>route[n][k]===fields[k])) return renderRoute();
    routeHistory.push(structuredClone(route));
    if (routeHistory.length>32) routeHistory.shift();
    Object.assign(route[n],fields);
    if(trip)tripPage=Math.floor(routeList().findIndex(r=>r.n===n)/pageLength);
    renderRoute();
  }
  function renderRoute() {
    ++routeVersion;
    const list = routeList();
    routeBox.replaceChildren();
    routeSave.disabled = !list.length || !!routeDrafts.size || !!trip?.changed;
    $('routeUndo').disabled = !routeHistory.length;
    if (!route.length) return;
    const count = list.reduce((s,r)=>s+r.members.length,0);
    routeState(list.length+' 张封面 · 保留 '+count+' 帧 · 已排除或暗场 '+(ids.length-count)+' 帧');
    if (routeDrafts.size) routeState('尚有 '+routeDrafts.size+' 处未应用的编排，恢复被排除的帧后也可继续编辑。');
    let shown=list;
    if(trip){
      const pages=Math.max(1,Math.ceil(list.length/pageLength));
      tripPage=Math.max(0,Math.min(pages-1,tripPage));
      shown=list.slice(tripPage*pageLength,(tripPage+1)*pageLength);
      text('journeyRange','第 '+(tripPage+1)+' / '+pages+' 页');
      $('journeyBack').disabled=!tripPage;
      $('journeyForward').disabled=tripPage+1>=pages;
    }
    for (const r of shown) {
      const values = routeDrafts.get(r.n) || r;
      const card = node('section');
      const cover = button('',()=>trip?inspectGroup(r):show(ids.indexOf(r.cover)));
      cover.setAttribute('aria-label', (trip?'查看组内照片 · 封面 #':'在主画面查看封面 #') + (r.cover+1));
      cover.append(img(r.cover),node('span','#'+(r.cover+1)+' · '+r.members.length+' 帧'));
      const panel = node('div');
      const place = node('input'), day = node('input'), period = node('select'), choose = node('select');
      place.value = values.place;
      place.maxLength = 40;
      place.placeholder = '未定位 · 可填别名';
      place.autocomplete = 'off';
      day.type = 'date';
      day.value = values.day;
      for (const item of ['未确定','清晨','日间','傍晚','夜间','日落至深夜']) period.add(new Option(item,item));
      period.value = values.period;
      for (const i of r.members) choose.add(new Option('#'+(i+1)+' · '+label(i),String(i)));
      choose.value = String(r.members.includes(values.cover) ? values.cover : r.cover);
      for (const control of [place,day,period,choose]) control.oninput = () => {
        ++routeVersion;
        routeDrafts.set(r.n, {place:place.value,day:day.value,period:period.value,cover:+choose.value});
        routeSave.disabled = true;
        routeState('请先应用当前编排，再保存清单。');
      };
      const apply = button('应用编排', () => {
        routeEdit(r.n, { place:place.value.trim(), day:day.value, period:period.value, cover:+choose.value });
        routeBox.querySelector('[data-route="'+r.n+'"]')?.focus();
      });
      apply.dataset.route = r.n;
      for (const [title,control] of [['地点别名',place],['拍摄日',day],['时段',period],['组内封面',choose]]) {
        const caption = node('label',title);
        caption.append(control);
        panel.append(caption);
      }
      panel.append(apply);
      card.append(cover,panel);
      routeBox.append(card);
    }
  }
  routeStart.onclick = () => safe(async ()=>{
    if (!rows || !sheet.open || routeStart.disabled) return;
    if (route.length && !confirm('重新读取会清除本次手填别名和封面选择，继续吗？')) return;
    const ticket = ++routeTurn;
    routeStart.disabled = true;
    routeState('正在本机核对拍摄地点与时间…');
    try {
      const result = await api('sceneItinerary',{indices:ids,stamp:sceneStamp,confirm:true});
      if (ticket!==routeTurn || !sheet.open || result.stamp!==sceneStamp) return;
      const facts = new Map(result.stops.map(s=>[s.i,s]));
      const groups = [];
      for (const g of rows.groups) {
        const first = facts.get(g.indices[0]);
        const consistent = g.indices.every(i=>{
          const fact = facts.get(i);
          return first.place===fact.place && first.day===fact.day;
        });
        const certain = !g.unknown.length && !g.repeat.length && !g.missing.length &&
          !g.unverified && consistent;
        for (const members of certain ? [g.indices] : g.indices.map(i=>[i])) {
          const s = facts.get(members[0]);
          const neutral = g.evFrames.find(e=>e.ev===0)?.indices[0];
          groups.push({members:[...members],cover:members.includes(neutral)?neutral:members[0],
            place:s.place?'地点 '+s.place:'',day:s.day||'',period:s.period||'未确定'});
        }
      }
      routeHistory=[];
      routeDrafts.clear();
      route=groups;
      renderRoute();
    } catch (e) {
      if (ticket===routeTurn) {
        clearRoute();
        routeState(e.message);
      }
    } finally { if (ticket===routeTurn) routeStart.disabled=false; }
  });
  $('routeUndo').onclick=()=>{
    if (!routeHistory.length) return;
    route=routeHistory.pop();
    renderRoute();
  };
  routeSave.onclick = () => safe(async()=>{
    if(routeSave.disabled || routeDrafts.size || trip?.changed)return;
    const snapshot=routeVersion;
    const groups=routeList().map(({n,...group})=>group);
    if(!groups.length)throw Error('没有可保存的帧。');
    const write=()=>{
      if(snapshot!==routeVersion || routeDrafts.size)return;
      download({schema:'pixcull.itinerary.v1', groups},'PixCull-Itinerary');
    };
    if(!trip)return verifiedDownload(routeSave,write);
    const t=trip;
    if(!tripValid(t))return tripStatus('选区或项目已变，未保存。');
    t.saving=true;
    $('routeEditor').inert=true;
    routeSave.disabled=reader.disabled=true;
    tripStatus('核对全部原片与编排…');
    try{
      const proof=await api('journeyVerify',{...tripParams(t),indices:t.indices,stamp:t.stamp});
      if(t!==trip || !journey.open)return;
      if(!tripValid(t)||!proof.stamp||proof.stamp!==t.stamp)throw Error('照片或选区已变');
      if(snapshot!==routeVersion || routeDrafts.size || t.changed)return tripStatus('编排已变化，未保存。');
      write();
      tripStatus('已生成 '+groups.length+' 组清单。请另行保管原片。');
    } catch(e) {
      if(trip===t && journey.open){
        t.changed=true;
        tripStatus(e.message+'。已停止保存，请重新读取。');
      }
    } finally {
      if(trip===t){
        $('routeEditor').inert=false;
        t.saving=false;
        reader.disabled=false;
        routeSave.disabled=!!routeDrafts.size||!!t.changed;
      }
    }
  });
  async function verifiedDownload(control, write) {
    const current = rows, token = requestNo, snap = pano;
    if (!current || control.disabled) return;
    const pending = () => sheet.open && rows === current &&
      (control.id !== 'panoSave' || (requestNo === token && pano === snap));
    control.disabled = true;
    if (control.id==='panoSave') altPanel.inert = true;
    try {
      const proof = await api('sceneVerify', { indices: ids, stamp: sceneStamp });
      if (!pending()) return;
      if (!proof.stamp || proof.stamp !== sceneStamp) throw Error('原片待重新核对');
      const insertion = control.id==='sceneDownload' ? await verifyTrial() : null;
      if (!pending()) return;
      write(insertion);
    } catch (e) {
      if (!pending()) return;
      invalidate();
      status((e.message || '原片暂时不可用') + '。已停止下载，请重新分析。');
      $('sceneRun').focus();
    } finally {
      if (pending()) {
        control.disabled = control.id==='panoSave' && first!==null ||
          control===routeSave && (!!routeDrafts.size || !routeList().length);
        if (control.id==='panoSave') altPanel.inert = first!==null;
      }
    }
  }
  $('sceneDownload').onclick = () => safe(async () => {
    if (trialWork || checking || pendingPoint()) throw Error('请先完成当前观察点的测量或试插。');
    return verifiedDownload($('sceneDownload'), (insertion) => {
    if (checking || trialWork || pendingPoint()) throw Error('请先完成当前观察点的测量。');
    return download(
      {
        schema: 'pixcull.preview-check.v1',
        point,
        radius: Number($('sceneRadius').value),
        mode: mode.value,
        order: ids.filter((i) => !exclude.has(i)),
        excluded: [...exclude],
        facadeReview:facadeNotes(),
        focusReview:{insertion,causes:Object.fromEntries(causes),reshoots:[...notes.values()],...sequenceParams(),
          regions:rows.focusAreas.map((area,i)=>({...area,reference:ref,
            markedSegments:area.segments.filter(s=>focusPins.filter(p=>p.ref===ref)[i].flags.has(s.indices[0]))
              .map(s=>s.indices)}))},
        rail: railPlan(),
        motionScope: motionScope(),
        motionReturn: returnProof,
        motionNotes: Object.fromEntries(motion),
        regionNotes: [...comments.values()].filter(n=>rows.rows.find(r=>r.i===n.frame)?.regions?.some(p=>
          JSON.stringify(p.rect)===JSON.stringify(n.rect))),
        analysis: rows,
      },
      'PixCull-Preview-Check',
    );
    });
  });
  let pano = null,
    first = null,
    requestNo = 0;
  const history = [];
  const confirmations = new Map();
  const edgeKey = (edge) => {
    const a = pano.cells[edge.a], b = pano.cells[edge.b];
    return [edge.a, edge.b, a.group, b.group].join('/');
  };
  const hint = (s) => text('panoHint', s);
  const alternatives = new Map(), altPanel = $('panoAlt'), destination = $('panoAltCell');
  const altFrames = $('panoAltFrames');
  const signed = n => n == null ? '未知' : (n > 0 ? '+' : '') + Number(n.toFixed(3)) + ' EV';
  function clearAlternatives() {
    alternatives.clear();
    destination.replaceChildren();
    altFrames.replaceChildren();
    altPanel.hidden = true;
    altPanel.open = altPanel.inert = false;
    text('panoAltStatus','');
  }
  function alternativeReport(cell, picked) {
    const frames = [];
    for (const c of pano.cells) for (const f of c.frames || []) {
      if (!picked.includes(f.index)) continue;
      const distances = cell.frames.filter(v=>v.ev!=null).map(v=>({
        original:v.index, deltaEV:f.ev==null?null:Number((f.ev-v.ev).toFixed(3)),
      }));
      frames.push({...f,sourceGroup:c.group,distances});
    }
    const missing = pano.levels.filter(ev=>!frames.some(f=>f.ev!=null && Math.abs(f.ev-ev)<.12));
    const shared = frames.filter(f=>f.sourceGroup!==cell.group).map(f=>f.index);
    return {group:cell.group,row:cell.row,column:cell.column,original:cell.frames,
      originalMissing:cell.missing,frames,missing,shared,coverage:'recheck',
      originalEdges:pano.edges.filter(e=>[pano.slots[e.a],pano.slots[e.b]].includes(cell.group))};
  }
  function alternativeControls() {
    const cell = pano?.cells.find(c=>c.group===+destination.value);
    if (!cell || altPanel.hidden) return;
    const picked = [...altFrames.querySelectorAll('input:checked')].map(c=>+c.value);
    const plan = alternativeReport(cell,picked);
    const inUse = picked.some(i=>[...alternatives].some(([group,selection])=>
      group!==cell.group && selection.includes(i)));
    const identical = picked.length===cell.frames.length && cell.frames.every(f=>picked.includes(f.index));
    const known = plan.frames.map(f=>f.ev).filter(n=>n!=null);
    const usable = known.length>=2 && Math.max(...known)-Math.min(...known)>=.12;
    const saved = alternatives.get(cell.group);
    const changed = !!saved && saved.length===picked.length && saved.every(i=>picked.includes(i));
    $('panoAltUse').disabled = !usable || identical || inUse || changed;
    $('panoAltReset').disabled = !saved;
    const differences = plan.frames.map(f=>{
      const nearest = f.distances.filter(d=>d.deltaEV!=null)
        .sort((a,b)=>Math.abs(a.deltaEV)-Math.abs(b.deltaEV))[0];
      return '#'+(f.index+1)+' '+(nearest ? '较原帧 #'+(nearest.original+1)+' '+signed(nearest.deltaEV) : '曝光差未知');
    });
    text('panoAltStatus',[
      inUse ? '已有帧用于另一格的替代方案。' : identical ? '所选与原组一致。' :
      !usable ? '请选至少两个不同的已知曝光档。' : changed ? '已记入清单。' :
        saved ? '预览中，记入后才会替换旧方案。' : '预览中，尚未记入清单。',
      '原组 '+cell.frames.map(f=>signed(f.ev)).join(' / '),
      ...differences,
      cell.missing.length ? '原组缺 '+cell.missing.map(signed).join(' / ') : '',
      plan.missing.length ? '替代仍缺 '+plan.missing.map(signed).join(' / ') : '',
      plan.shared.length ? '跨组借用不移动原帧，须检查机位和重用。' : '',
      '原重叠结论仅适用于原组。替代后覆盖范围待复核。',
    ].filter(Boolean).join(' · '));
  }
  function chooseAlternative() {
    altFrames.replaceChildren();
    const saved = alternatives.get(+destination.value) || [];
    for (const c of pano.cells) for (const f of c.frames || []) {
      const line = node('label'), check = node('input');
      check.type = 'checkbox';
      check.value = f.index;
      check.checked = saved.includes(f.index);
      check.onchange = alternativeControls;
      line.append(check,img(f.index),node('span', c.row+'排'+c.column+'列 · #'+(f.index+1)+' · '+signed(f.ev)));
      altFrames.append(line);
    }
    alternativeControls();
  }
  destination.onchange = chooseAlternative;
  function renderAlternatives() {
    const current = destination.value;
    destination.replaceChildren();
    altFrames.replaceChildren();
    altPanel.hidden = !pano.levels?.length || !pano.cells.some(c=>c.frames?.length);
    if (altPanel.hidden) return;
    for (const c of pano.cells) if (c.frames) {
      const marked = alternatives.has(c.group) ? ' · 已记入' : '';
      destination.add(new Option(c.row+' 排 '+c.column+' 列'+marked,String(c.group)));
    }
    if (current && pano.slots.includes(+current)) destination.value = current;
    chooseAlternative();
  }
  $('panoAltUse').onclick = ()=>{
    if (!pano || first!==null || altPanel.inert || $('panoAltUse').disabled) return;
    const ids = [...altFrames.querySelectorAll('input:checked')].map(c=>+c.value);
    alternatives.set(+destination.value,ids);
    renderGrid();
    $('panoAltReset').focus({preventScroll:true});
  };
  $('panoAltReset').onclick = ()=>{
    if (!pano || first!==null || altPanel.inert) return;
    alternatives.delete(+destination.value);
    renderGrid();
    destination.focus({preventScroll:true});
  };

  function resetPano() {
    clearAlternatives();
    ++requestNo;
    pano = first = null;
    history.length = 0;
    confirmations.clear();
    $('panoBuild').disabled = false;
    $('panoGrid').replaceChildren();
    $('panoEdges').replaceChildren();
    $('panoSave').disabled = $('panoUndo').disabled = true;
    hint('');
  }
  for (const key of ['panoWidth', 'panoHeight', 'panoSweep', 'panoBracket']) $(key).oninput = resetPano;
  function renderGrid() {
    const grid = $('panoGrid'),
      links = $('panoEdges');
    grid.replaceChildren();
    links.replaceChildren();
    const minimum = pano.columns <= 2 ? '0' : '108px';
    grid.style.gridTemplateColumns = 'repeat(' + pano.columns + ', minmax(' + minimum + ',1fr))';
    renderAlternatives();
    const gaps = pano.cells.filter((c) => c.state === 'gap').length;
    const ev = pano.cells.filter((c) => c.state === 'missingEV').length;
    hint('空位 ' + gaps + ' 格 · 缺曝光档 ' + ev + ' 格 · 仅估算相邻重叠，请目视复核');
    for (const [index, c] of pano.cells.entries()) {
      const card = button('', async () => {
        if (first === null) {
          first = index;
          altPanel.inert = true;
          press(card, true);
          $('panoSave').disabled = true;
          hint('已选第 ' + c.row + ' 排第 ' + c.column + ' 列。再选一格互换，点原格取消。');
        } else if (first === index) {
          first = null;
          altPanel.inert = false;
          press(card, false);
          $('panoSave').disabled = false;
          hint('已取消换位');
        } else {
          const slots = [...pano.slots];
          [slots[index], slots[first]] = [slots[first], slots[index]];
          await buildGrid(slots, 'swap');
          grid.children[index]?.focus();
        }
      });
      const label = c.row + ' 排 ' + c.column + ' 列';
      const info =
        c.state === 'gap'
          ? '缺机位'
          : c.state === 'missingEV'
            ? '缺 ' + c.missing.join('/') + ' EV'
            : c.state === 'review'
              ? '待核对'
              : '第 ' + (c.group + 1) + ' 组';
      if (c.state !== 'gap') card.append(img(c.representative));
      else card.classList.add('panoGap');
      card.append(node('strong', label), node('small', info));
      if (c.frames)
        card.append(node('small', '帧 ' + c.frames.map((f) => ids.indexOf(f.index) + 1).join('、')));
      if (alternatives.has(c.group)) card.append(node('small','替代待核 · '+alternatives.get(c.group).length+' 张'));
      press(card, false);
      grid.append(card);
    }
    const coord = (i) => pano.cells[i].row + '排' + pano.cells[i].column + '列';
    for (const edge of pano.edges) {
      const m = edge.measurement;
      const message = m
        ? '重叠约 ' +
          m.overlap +
          '% · 残差 ' +
          m.error +
          ' px' +
          (edge.state === 'checkDirection' ? ' · 复核方向' : '')
        : '未能估算重叠，请人工检查';
      const line = node('label', null, 'panoCheck');
      const key = edgeKey(edge);
      const select = node('select');
      select.add(new Option('待人工复核', ''));
      select.add(new Option('目视有重叠', 'overlap'));
      select.add(new Option('重叠不足，需补拍', 'insufficient'));
      select.add(new Option('无法判断', 'uncertain'));
      select.value = confirmations.get(key) || '';
      select.onchange = () => confirmations.set(key, select.value);
      line.append(node('span', coord(edge.a) + ' → ' + coord(edge.b) + '　' + message), select);
      links.append(line);
    }
  }
  async function buildGrid(slots, op) {
    if (!rows) return;
    const t = ++requestNo;
    altPanel.inert = true;
    const allControls = [$('panoBuild'), $('panoSave'), $('panoUndo'), ...$('panoGrid').children];
    for (const el of allControls) el.disabled = true;
    hint('正在估算相邻重叠…');
    try {
      const next = await api('panorama', {
        indices: ids, stamp: sceneStamp,
        levels: rows.levels,
        gap: $('sceneGap').valueAsNumber,
        split: [...split],
        width: $('panoWidth').valueAsNumber,
        height: $('panoHeight').valueAsNumber,
        sweep: $('panoSweep').value,
        bracket: $('panoBracket').checked,
        slots,
      });
      if (t !== requestNo) return;
      if (!sceneStamp || next.stamp !== sceneStamp) throw Error('项目已变化，请重新分析');
      delete next.stamp;
      if (op === 'swap') {
        history.push(pano.slots);
        if (history.length > 24) history.shift();
      }
      if (op === 'undo') history.pop();
      first = null;
      pano = next;
      renderGrid();
    } catch (error) {
      if (t === requestNo) hint(error.message || '无法排布，请检查设置。');
    } finally {
      if (t === requestNo) {
        $('panoBuild').disabled = false;
        for (const el of $('panoGrid').children) el.disabled = false;
        $('panoUndo').disabled = !history.length;
        $('panoSave').disabled = !pano || first !== null;
        altPanel.inert = first !== null;
      }
    }
  }
  $('panoBuild').onclick = () => {
    resetPano();
    safe(() => buildGrid(undefined, 'start'));
  };
  $('panoUndo').onclick = () => safe(() => buildGrid(history.at(-1), 'undo'));
  $('panoSave').onclick = () => verifiedDownload($('panoSave'), () => {
    if (!pano || first !== null) return;
    const replacements = pano.cells.filter(c=>alternatives.has(c.group))
      .map(c=>alternativeReport(c,alternatives.get(c.group)));
    const edges = pano.edges.map((edge) => ({
      ...edge, manual: confirmations.get(edgeKey(edge)) || null,
    }));
    download(
      { ...pano, edges, ...(replacements.length ? {replacements} : {}), sourceNames: Object.fromEntries(ids.map((i) => [i, label(i)])) },
      'PixCull-Panorama-Local',
    );
  });
  canvas.onclick = (e) => {
    if (!rows || !picture) return;
    if (mode.value==='lines') return facadeClick(e);
    if (ref !== current().i) {
      status('请回到参考帧取样，或将当前帧设为参考。');
      return;
    }
    const rect = canvas.getBoundingClientRect(),
      factor = zoom ? 2.5 : 1;
    point = rows.measuredPoint.slice();
    point = [(e.clientX - rect.left) / rect.width, (e.clientY - rect.top) / rect.height].map((v, i) =>
      clamp(Math.max(0, Math.min(1 - 1 / factor, point[i] - 0.5 / factor)) + v / factor),
    );
    safe(run);
  };
  canvas.onkeydown = (e) => {
    if (!rows) return;
    if (e.key==='PageUp'||e.key==='PageDown') {
      e.preventDefault(); e.stopPropagation();
      if (pendingPoint()) return status('请先按回车测量移动后的观察点。');
      return safe(()=>show(pos+(e.key==='PageUp'?-1:1)));
    }
    if (mode.value==='lines') return facadeKeys(e);
    if (ref !== current().i) return;
    if (e.key === 'Enter') {
      e.preventDefault();
      safe(run);
      return;
    }
    const move = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] }[e.key];
    if (!move) return;
    e.preventDefault();
    e.stopPropagation();
    point = point.map((v, i) => clamp(v + pointStep * move[i]));
    draw();
    cx.strokeStyle = '#ffd46d';
    const factor=zoom?2.5:1;
    const [x,y]=point.map((v,i)=>(v-Math.max(0,Math.min(1-1/factor,
      rows.measuredPoint[i]-.5/factor)))*factor);
    cx.strokeRect(x * canvas.width - 4, y * canvas.height - 4, 8, 8);
    syncAreaControls();
    renderLocalPair();
    $('sceneExclude').disabled = pendingPoint() || current().i===ref || checking;
    $('sceneRestore').disabled = pendingPoint() || checking;
    stackButtons();
    status('观察点 ' + point.map((v) => Math.round(v * 100) + '%').join(' / ') + ' · 按回车测量');
  };
})();

// Night calibration is an explicit project edit. Local checks do not alter
// the source metadata, and a loupe never creates a selection or a verdict.
(() => {
  const sheet = $('nightSheet'), body = $('nightBody'), frame = $('nightFrame');
  const select = $('nightSelect'), base = $('nightBase'), role = $('nightRole');
  const tracker = $('nightTracker'), temp = $('nightTemp'), interval = $('nightInterval');
  const idle = $('nightIdle'), variable = $('nightVariable');
  const save = $('nightSave'), discard = $('nightDiscard'), run = $('nightRun');
  const patches = $('nightPatches'), inspect = $('nightInspect');
  let ids, key, data, draft, points, turn = 0, detailTurn = 0, index;
  const state = (s) => text('nightState',s);
  const identity = () => JSON.stringify([job?.id,job?.revision,job?.itemOrder]);
  const valid = () => sheet.open && key === identity();
  const query = () => ({ indices:ids, itemOrder:job.itemOrder, settings:draft,
    interval:variable.checked ? null : interval.valueAsNumber, mode:$('nightMode').value,
    variable:variable.checked, ...(idle.value ? {idleLimit:idle.valueAsNumber} : {}) });
  const problem = (r) => r.timing || r.longIdle || r.role === 'unknown' || (r.role === 'light' && !r.matches.length);
  const row = () => data.rows[index];
  const current = () => draft[row().i] || row();
  const settings = ({role, tracker, temperature}) => ({role, tracker, temperature});
  const tracking = {on:'跟踪开', off:'跟踪关', unknown:'跟踪未知'};
  const unit = (v, suffix) => v > 0 ? v + suffix : '未知';
  const trace=$('nightTrace'), tiles=$('nightTiles'), forget=$('nightClearTrace');
  let activeTrace;
  function clearTrace() {
    activeTrace?.abort();
    activeTrace=null;
    tiles.replaceChildren();
    trace.disabled=false;
    forget.hidden=true;
    text('nightVerdict','');
  }
  forget.onclick=clearTrace;
  $('nightTrack').ontoggle=()=>{ if (!$('nightTrack').open) clearTrace(); };
  $('nightDetail').ontoggle=()=>{ if (!$('nightDetail').open) resetLoupe(); };
  trace.onclick=async()=>{
    if (activeTrace || !valid() || !data) return;
    clearTrace();
    const explain=msg=>text('nightVerdict',msg);
    if (!data.stamp) return explain('有未核对的更改，请先点击「重新核对」。');
    const at=ids.indexOf(+base.value);
    const span=data.rows.slice(Math.min(index,at),Math.max(index,at)+1);
    if (span.length<3 || span.length>12) return explain('请选择相隔合适的对照帧和当前帧，共 3 至 12 帧。');
    if (span.some(r=>r.role==='unknown') || span.filter(r=>r.role==='light').length<3)
      return explain('至少需要 3 张亮场，区间内不可有待定帧。请设置类型后重新核对。');
    const req=activeTrace=new AbortController();
    trace.disabled=true;
    forget.hidden=false;
    forget.textContent='取消等待';
    explain('正按选区顺序核查 '+span.length+' 帧…');
    const live=()=>activeTrace===req && valid() && $('nightDetail').open && $('nightTrack').open;
    try {
      const result=await api('nightTrace',{indices:span.map(r=>r.i),itemOrder:job.itemOrder,point:points[0],
        records:span.map(r=>({check:r.traceCheck,settings:settings(r)}))},req.signal);
      if (!live()) return;
      const cards=[];
      for (const r of result.rows) {
        const cell=node('div',null,'nightTile'), area=node('div',null,'nightTileArea'), image=node('img');
        image.alt='图库第 '+(r.i+1)+' 张 · 亮点取样';
        image.src='data:image/png;base64,'+r.tile;
        area.append(image);
        if (r.peak) {
          const marker=node('span');
          marker.setAttribute('aria-hidden','true');
          marker.style.left=100*(r.peak[0]-r.origin[0]+.5)/64+'%';
          marker.style.top=100*(r.peak[1]-r.origin[1]+.5)/64+'%';
          area.append(marker);
        }
        const kind=r.role==='dark'?(r.compatible?'匹配暗场':'暗场不匹配'):'亮场';
        cell.append(node('strong','#'+(r.i+1)+' · '+kind),area,
          node('small',r.peak?'X '+r.peak[0]+' · Y '+r.peak[1]:'无唯一亮点'));
        if (r.offset) cell.append(node('small','相对首张亮场 '+r.offset.join(' / ')+' px'));
        const jump=button('定位原图',()=>{ if (valid() && cell.isConnected) {
          display(ids.indexOf(r.i));
          frame.focus();
        }});
        cell.append(jump);
        cards.push({image,cell});
      }
      await Promise.all(cards.map(c=>c.image.decode()));
      if (!live()) return;
      tiles.replaceChildren(...cards.map(c=>c.cell));
      const verdict={fixed:'固定亮点候选',moving:'移动光点候选，机位移动也可能产生相同现象',
        uncertain:'轨迹不明确，请检查重叠、往返或缺失亮点'};
      const message=[verdict[result.verdict],result.sensor?'DNG 感光点':'原图像素'];
      if (result.spread!=null) message.push('最大间距 '+result.spread+' px');
      if (result.verdict==='fixed')
        message.push(result.darkMatches?'匹配暗场同位置重现 '+result.darkHits+' / '+result.darkMatches:
          '缺少匹配暗场');
      explain(message.join(' · ')+'。仅供排查，不据此认定热像素或拒片。');
    } catch(err) {
      if (live()) explain(err.message+' 本次没有写入判片。');
    } finally {
      if (activeTrace===req) {
        activeTrace=null;
        forget.textContent='清除轨迹';
        trace.disabled=false;
      }
    }
  };
  function resetLoupe() {
    clearTrace();
    ++detailTurn;
    patches.replaceChildren();
    text('nightMessage','');
    inspect.disabled = false;
  }
  function reset() {
    ++turn;
    resetLoupe();
    key = data = null;
    ids = [];
    draft = {};
    select.replaceChildren();
    base.replaceChildren();
    frame.querySelector('img').removeAttribute('src');
    body.hidden = save.disabled = discard.disabled = true;
    body.inert = interval.disabled = $('nightMode').disabled = false;
    temp.value = '';
    resetLog(true);
    darkReasons(null);
    idle.disabled = variable.disabled = variable.checked = idle.required = false;
    idle.value = ''; idle.placeholder = '可选';
    text('nightTiming','');
    text('nightMeta','');
    text('nightMatch','');
    state('');
  }
  const readings=$('nightReadings'), useLog=$('nightUseLog');
  let changes=null;
  function resetLog(clear=false) {
    changes=null;
    useLog.disabled=true;
    $('nightChanges').replaceChildren();
    text('nightLogStatus','');
    if(clear) {
      readings.value='';
      $('nightLog').open=false;
    }
  }
  readings.oninput=()=>resetLog();
  $('nightCheckLog').onclick=()=>{
    resetLog();
    if(!valid()||!data)return;
    const byName=new Map(ids.map(i=>[job.rows[i].name,i]));
    const seen=new Set(), proposed=[];
    const lines=readings.value.split(/\r\n?|\n/);
    const report=message=>text('nightLogStatus',message);
    if(byName.size!==ids.length)return report('有同名照片，请分开核对。');
    for(const [lineNo,line] of lines.entries()){
      if(!line.trim())continue;
      const fields=line.split('\t');
      const i=byName.get(fields[0]);
      const fail=why=>report('第 '+(lineNo+1)+' 行'+why+'。没有更改草稿。');
      if(fields.length!==2)return fail('需为两列');
      if(i==null)return fail('未匹配当前选区的完整文件名');
      if(seen.has(i))return fail('与前面的文件名重复');
      seen.add(i);
      const value=fields[1].trim().replace(/^−/,'-');
      if(!value)continue;
      const next=Number(value), before=draft[i].temperature;
      if(!/^[+-]?\d+(?:\.\d+)?$/.test(value)||Math.abs(next)>100)return fail('需填写 −100 至 100 的温度');
      if(next!==before)proposed.push({i,next,before});
    }
    if(!proposed.length)return report('没有新读数。空值不会清除已有温度。');
    const fmt=t=>t==null?'未知':t+' °C';
    $('nightChanges').replaceChildren(...proposed.map(({i,next,before})=>
      node('li',job.rows[i].name+' · '+fmt(before)+' → '+fmt(next))));
    report('将更新 '+proposed.length+' 帧，另有 '+(ids.length-proposed.length)+' 帧保持原值。');
    changes={turn,proposed};
    useLog.disabled=false;
  };
  useLog.onclick=()=>{
    if(!valid()||!changes||turn!==changes.turn)return resetLog();
    for(const {i,next} of changes.proposed)draft[i]={...draft[i],temperature:next};
    resetLog(true);
    dirty();
    display(index);
    run.focus();
  };
  function darkReasons(list) {
    const labels={camera:'机身',iso:'ISO',seconds:'曝光时间',focal:'焦距',temperature:'传感器温度'};
    const container=$('nightReasonsList'), panel=$('nightReasons');
    panel.hidden=!list?.length;
    container.replaceChildren();
    if(panel.hidden) return;
    text('nightReasonTitle','暗场对照 · '+list.length+' 帧');
    for(const {i,different,missing} of list){
      const lines=[];
      const names=fields=>fields.map(k=>labels[k]).join('、');
      if(different.length)lines.push(names(different)+'不符');
      if(missing.length)lines.push('缺少'+names(missing));
      const value=draft[i].temperature;
      const tempLabel=value==null?'温度未知':value+' °C';
      container.append(button('#'+(i+1)+' · '+tempLabel+' · '+(lines.join('，')||'候选暗场'),()=>{
        if(!valid() || !data?.stamp)return;
        display(ids.indexOf(i));
        select.focus();
      }));
    }
  }
  function renderPoint() {
    for (const [i, marker] of [...frame.querySelectorAll('i')].entries()) {
      marker.style.left = points[i][0]*100 + '%';
      marker.style.top = points[i][1]*100 + '%';
      marker.classList.toggle('active', i === +$('nightTarget').value);
    }
    const [x,y] = points[+$('nightTarget').value];
    frame.setAttribute('aria-label', $('nightTarget').selectedOptions[0].textContent +
      '位置，水平 ' + (x*100).toFixed(1) + '%，垂直 ' + (y*100).toFixed(1) + '%');
  }
  function display(k) {
    resetLoupe();
    if (k!==index && (row().coordinateGroup == null || row().coordinateGroup!==data.rows[k].coordinateGroup)) {
      points = [[.5,.3],[.5,.75]];
      text('nightMessage','机位或方向改变或无法确认，请重新定位星点和前景。');
    }
    index = k;
    const r = row(), values = current();
    select.value = String(r.i);
    role.value = values.role;
    tracker.value = values.tracker;
    temp.value = values.temperature ?? '';
    const photo = img(r.i, 'original');
    photo.alt = '原图定位预览';
    frame.querySelector('img').replaceWith(photo);
    renderPoint();
    text('nightMeta', [r.model || '机身未知',r.clock || '时间未知','曝光 '+unit(r.seconds,' s'),
      '焦距 '+unit(r.focal,' mm'),r.iso ? 'ISO ' + r.iso : 'ISO 未知'].join(' · '));
    const timing = {clock:'时钟倒序或时区改变',unknown:'机身或时间不全，跳过断帧判断',
      exposure:'曝光缺失或重叠，无法推算空档',idle:'超过空档上限',
      break:'星轨可能中断，约缺 ' + r.gap + ' 帧',gap:'起拍间隔异常，约缺 ' + r.gap + ' 帧'};
    const match = r.role === 'unknown' ? '请核对帧类型。' : r.role === 'dark' ?
      '暗场校准帧 · 保存后不交付' : r.matches.length ?
      '候选暗场 ' + r.matches.map(i => '#' + (i+1)).join('、') :
      r.unknown ? '参数不全，未确认配套暗场。' : '没有匹配的暗场。';
    darkReasons(data.stamp ? r.darkReview : null);
    text('nightMatch',data.stamp ? [match,timing[r.timing]].filter(Boolean).join(' · ') : '修改后请重新核对。');
    text('nightTiming', data.stamp && r.elapsed != null ?
      '相对第 '+(r.previous+1)+' 帧 · 起拍相隔 '+r.elapsed+' 秒 · '+
      (r.idle == null ? '空档未知' : '曝光空档 '+r.idle+' 秒')+
      (r.longIdle ? ($('nightMode').value==='trail'?' · 星轨有中断风险':' · 超过上限') : '') : '');
    $('nightPrev').disabled = index === 0;
    $('nightNext').disabled = index === ids.length-1;
    $('nightIssue').disabled = !data.stamp || !data.rows.some(problem);
  }
  function dirty() {
    ++turn;
    resetLog();
    resetLoupe();
    save.disabled = true;
    run.disabled = false;
    discard.disabled = false;
    if (data) {
      data.stamp = null;
      darkReasons(null);
      text('nightMatch','修改后请重新核对。');
      text('nightTiming','');
      $('nightIssue').disabled = true;
    }
    state('尚未保存 · 重新核对后才能保存帧设置。');
  }
  function edit() {
    if (!data || !valid()) return;
    let temperature = temp.value === '' && !temp.validity.badInput ? null : temp.valueAsNumber;
    draft[row().i] = {role:role.value, tracker:tracker.value, temperature};
    dirty();
  }
  async function analyze() {
    if (!valid()) return;
    if (!variable.checked && (!interval.value || !interval.checkValidity())) return interval.reportValidity();
    if (!idle.checkValidity()) return idle.reportValidity();
    if (Object.values(draft).some(v => v.temperature !== null &&
      (!Number.isFinite(v.temperature) || Math.abs(v.temperature) > 100))) {
      state('温度需在 −100 到 100 °C 之间，未知时请留空。');
      return;
    }
    resetLog();
    const ticket = ++turn;
    run.disabled = save.disabled = true;
    state('正在读取本机拍摄参数…');
    try {
      const next = await api('nightPreview',query());
      if (!valid() || ticket !== turn) return;
      data = next;
      draft = {};
      for (const r of data.rows) draft[r.i] = settings(r);
      state(ids.length + ' 帧 · 暗场 ' + data.rows.filter(r=>r.role==='dark').length + ' 帧' +
        (variable.checked ? ' · 非固定间隔' : ' · 疑似断帧 ' + data.rows.filter(r=>r.gap).length + ' 处') +
        ' · 超限空档 '+data.rows.filter(r=>r.longIdle).length+' 处 · 待核 ' +
        data.rows.filter(problem).length + (data.changed ? ' · 尚未保存' : ''));
      body.hidden = false;
      save.disabled = discard.disabled = !data.changed;
      display(index);
    } catch (e) {
      if (valid() && turn === ticket) state(e.message);
    } finally {
      if (valid() && turn === ticket) run.disabled = false;
    }
  }
  $('nightOpen').onclick = () => safe(async () => {
    if (!job || job.task || !chosen.size || chosen.size > 240)
      throw Error('完成检测后请选择 1–240 张照片。');
    reset();
    key = identity();
    ids = [...chosen].sort((a,b)=>a-b);
    index = Math.max(0, ids.indexOf(active));
    points = [[.5,.3],[.5,.75]];
    frame.tabIndex = 0;
    $('nightDetail').open = $('nightReasons').open = $('nightTrack').open = false;
    $('nightTarget').value = '0';
    for (const list of [base,select])
      list.replaceChildren(...ids.map(i => new Option('#' + (i+1) + ' · ' + job.rows[i].name,i)));
    sheet.showModal();
    await analyze();
  });
  sheet.addEventListener('close', () => { if (!sheet.open) reset(); });
  run.onclick = analyze;
  discard.onclick = () => { resetLog(true); draft={}; data=null; body.hidden=true; analyze(); };
  role.onchange = tracker.onchange = temp.oninput = edit;
  variable.onchange = ()=>{
    interval.disabled = idle.required = variable.checked;
    idle.placeholder = variable.checked ? '必填' : '可选';
    dirty();
  };
  idle.oninput = interval.oninput = $('nightMode').onchange = dirty;
  select.onchange = () => display(ids.indexOf(+select.value));
  $('nightPrev').onclick = () => display(index-1);
  $('nightNext').onclick = () => display(index+1);
  $('nightIssue').onclick = () => {
    for (let i=1;i<=ids.length;i++) {
      const k=(index+i)%ids.length;
      if (problem(data.rows[k])) return display(k);
    }
  };
  save.onclick = async () => {
    if (!valid() || !data?.stamp) return;
    const ticket = ++turn;
    save.disabled = true;
    body.inert = idle.disabled = variable.disabled = interval.disabled = $('nightMode').disabled = true;
    run.disabled = discard.disabled = true;
    try {
      await mutate('nightApply',{...query(),stamp:data.stamp,confirm:true});
      if (turn === ticket) sheet.close();
    } catch (e) {
      if (ticket === turn) {
        run.disabled = discard.disabled = false;
        state(e.message);
      }
    } finally {
      if (turn === ticket) {
        body.inert = idle.disabled = variable.disabled = $('nightMode').disabled = false;
        interval.disabled = variable.checked;
      }
    }
  };
  function locate(x,y) {
    if (!$('nightDetail').open) $('nightDetail').open = true;
    resetLoupe();
    points[+$('nightTarget').value] = [x,y].map(v=>Math.max(0,Math.min(1,v)));
    renderPoint();
  }
  frame.onclick = e => {
    const box = frame.getBoundingClientRect();
    locate((e.clientX-box.x)/box.width,(e.clientY-box.y)/box.height);
  };
  frame.onkeydown = e => {
    const dir = {ArrowLeft:[-1,0],ArrowRight:[1,0],ArrowUp:[0,-1],ArrowDown:[0,1]}[e.key];
    if (!dir) return;
    e.preventDefault();
    const [x,y]=points[+$('nightTarget').value], step=e.shiftKey ? .02 : .001;
    locate(x+dir[0]*step,y+dir[1]*step);
  };
  $('nightTarget').onchange = renderPoint;
  base.onchange = resetLoupe;
  inspect.onclick = async () => {
    if (!valid() || !data) return;
    resetLoupe();
    const ticket = detailTurn;
    inspect.disabled = true;
    text('nightMessage','正在读取原尺寸细节…');
    try {
      const result=await api('nightLoupe',{indices:[...new Set([+base.value,row().i])],
        points,itemOrder:job.itemOrder});
      if (!valid() || detailTurn!==ticket) return;
      for (const [k,r] of result.rows.entries()) {
        const group=node('section');
        const title='#'+(r.i+1)+' · '+unit(r.focal,' mm')+' · '+tracking[draft[r.i].tracker];
        group.append(node('strong',title),node('p',r.star ?
          '亮斑延伸约 '+r.star.length+' px · 宽 '+r.star.width+' px' : '未能分辨单一星点'));
        const strip=node('div',null,'nightSamples');
        const labels=['星点','前景','左上','右上','左下','右下'];
        [...r.crops,...r.corners].forEach((src,i)=>{
          const figure=node('figure'), photo=node('img');
          photo.src='data:image/png;base64,'+src;
          photo.alt=labels[i];
          const offset=r.cornerShift?.[i-2];
          figure.append(photo,node('figcaption',labels[i]+(offset?' · '+offset.distance+' px':'')));
          strip.append(figure);
        });
        group.append(strip);
        if (r.peak) group.append(node('small','当前孤立亮点坐标（像素） '+r.peak.join(' × ')));
        if (k) {
          const verdict = {fixed:'固定亮点候选，需对照暗场确认是否为热像素',
            moving:'移动光点候选，不排除机位变化', uncertain:'亮点证据不足',
            different:'机身、方向、尺寸或焦距不符或未知，不沿用亮点坐标'};
          group.append(node('p', (verdict[r.pointEvidence] || verdict.uncertain) +
            (r.peakDistance == null ? '' : ' · 相距 '+r.peakDistance+' px')));
          for (const [name,shift] of [['星区',r.skyShift],['前景',r.groundShift]])
            group.append(node('small',name+(shift?'位移 '+shift.distance+' px（横 '+shift.dx+'，纵 '+shift.dy+'）':'无法可靠对齐')));
          if(r.relativeShift) group.append(node('p','星区相对前景移动 '+r.relativeShift.distance+' px。'));
          const a=draft[result.rows[0].i].tracker, b=draft[r.i].tracker;
          if(a!=='unknown' && b!=='unknown' && a!==b)
            group.append(node('small','跟踪器状态已切换，不能仅凭位移判定手抖。'));
        }
        patches.append(group);
      }
      text('nightMessage',result.rows.length===1?'请选择另一帧查看位移。':'只对同尺寸、同已知焦距的画面估算位移。');
    } catch(e) {
      if (valid() && detailTurn===ticket) text('nightMessage',e.message);
    } finally { if (detailTurn===ticket) inspect.disabled=false; }
  };
})();
