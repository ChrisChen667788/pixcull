// Capture visible recommendation badges at the time of the gesture, before queued edits land.
function visibleRecommendations(indices) {
  if (!job.taste?.enabled || detail || !job.applied) return [];
  const selected = new Set(indices),
    shown = [];
  const region = viewport.getBoundingClientRect();
  for (const badge of all('#viewport .tag[data-status="pick"]')) {
    const i = +badge.closest('.frame').dataset.index;
    if (!selected.has(i)) continue;
    const box = badge.getBoundingClientRect();
    if (
      box.top >= region.top &&
      box.bottom <= region.bottom &&
      box.left >= region.left &&
      box.right <= region.right
    )
      shown.push(i);
  }
  return shown;
}

function tastePairs(candidates, groups, prior, limit = 3) {
  const available = new Set(candidates);
  // Resolve the whole duplicate set even when filters hide the original.
  // The visible representative can change between a clarification and a trial.
  const representatives = new Map();
  for (const group of groups) {
    if (group.kind !== 'duplicate') continue;
    const first = group.indices.find(i => available.has(i));
    for (const i of group.indices) {
      representatives.set(i, group.indices[0]);
      if (i !== first) available.delete(i);
    }
  }
  const canonical = i => representatives.get(i) ?? i;
  const done = new Set();
  for (const { indices } of prior) {
    const photos = indices.map(canonical).sort((a, b) => a - b);
    for (let i = 0; i < photos.length - 1; i++)
      for (let j = i + 1; j < photos.length; j++) done.add([photos[i], photos[j]].join(','));
  }
  const grouped = groups.filter((g) => g.kind === 'burst' || g.kind === 'similar');
  function alreadySeen(a, b) {
    const x = canonical(a), y = canonical(b);
    return x === y || done.has([Math.min(x, y), Math.max(x, y)].join(','));
  }
  const pairs = [];
  function take(indices, kind, one) {
    let last;
    for (const i of indices) {
      if (pairs.length >= limit) return;
      if (!available.has(i)) continue;
      if (
        last !== undefined &&
        last !== i &&
        !alreadySeen(last, i)
      ) {
        pairs.push({ kind, indices: pairs.length % 2 ? [i, last] : [last, i] });
        available.delete(i);
        available.delete(last);
        if (one) return;
        last = undefined;
      } else last = i;
    }
  }
  if (groups.length) {
    for (const one of [true, false])
      for (const g of grouped) {
        take(g.indices, g.kind, one);
        if (pairs.length >= limit) return pairs;
      }
  } else take(candidates, 'adjacent', false);
  return pairs;
}

// This reader has its own role and page. Looking at a client's opinions must
// never change whose decisions will be recorded back in the gallery.
let reviewTicket = 0,
  reviewPage = 0;
const browseRole = $('tasteBrowseRole');
for (const option of $('tasteRole').options) browseRole.add(option.cloneNode(true));

function resetReview() {
  reviewTicket++;
  $('tasteTimeline').replaceChildren();
  for (const id of [
    'tasteExplanation',
    'tastePage',
    'tasteKept',
    'tasteRejected',
    'tasteCompared',
    'tasteRevoked',
  ])
    text(id, '');
  $('tasteRecordBody').hidden = $('tasteRetry').hidden = true;
  $('tasteReview').removeAttribute('aria-busy');
  text('tasteReviewStatus', '');
}

function tasteEntry(item) {
  const row = node('li');
  const frames = node('div', null, 'tasteThumbs');
  const copy = node('div', null, 'tasteEvent');
  const choices = {
    keep: '保留',
    cull: '淘汰',
    maybe: '待定',
    both: '全部保留',
    neither: '全部淘汰',
    preferred: '优先',
    different: '不同场景',
    null: '取消判决',
  };
  const actions = { manual: '判片', pair: '比片', tasteTrial: '试选' };
  const title =
    item.choice === 'preferred'
      ? '优先 ' + job.rows[item.winner].name
      : choices[item.choice] +
        ' · ' +
        (item.size === 1 ? job.rows[item.indices[0]].name : item.size + ' 张');
  for (const i of item.indices.slice(0, 2)) {
    const image = img(i);
    image.alt = image.title = job.rows[i].name;
    if (item.winner === i) image.classList.add('tasteWinner');
    frames.append(image);
  }
  const note = [actions[item.action], '操作 ' + item.seq];
  if (item.intent === 'composition') note.push('审美偏好');
  if (item.shown) note.push('显示过 ' + item.shown + ' 个精选标记');
  copy.append(node('b', title), node('small', note.join(' · ')));
  const effects = {
    active: '当前有效',
    partial: '仍有 ' + item.current + ' / ' + item.size + ' 张生效',
    superseded: '已被后续判决替代',
    technical: '技术纠错 · 不计入审美',
    comparison: '只记相对偏好 · 未选中的照片不计淘汰',
    different: '场景不同 · 不参与排序',
    cleared: '本次取消了明确的保留或淘汰意见',
  };
  if (effects[item.effect]) {
    const effect = node('small', effects[item.effect], 'tasteEffect');
    effect.dataset.effect = item.effect;
    copy.append(effect);
  }
  row.append(frames, copy);
  if (!item.undone && browseRole.value==='photographer' && job.taste.role==='photographer') {
    const group=node('div',null,'pcRow');
    const revise=async mode=>{
      if(mode==='forget'&&!confirm('忘记这条个人记录？保留照片判决和团队记录。'))return;
      await updateRecorder('tasteChange',{mode,seq:item.seq,confirm:true});
      $('tasteReview').open=true;
    };
    const correction=item.intent==='technical';
    group.append(button(correction?'计入审美':'仅作技术纠错',()=>revise(correction?'composition':'technical')),
      button('忘记此条',()=>revise('forget')));
    copy.append(group);
  }
  if (item.undone) {
    row.classList.add('revoked');
    row.append(node('small', '已撤销', 'tasteRevoked'));
  }
  return row;
}

async function readTaste(page = 0, paging = false) {
  resetReview();
  if (!$('tasteReview').open || !$('tasteSheet').open) return;
  const ticket = reviewTicket,
    role = browseRole.value,
    id = job.id,
    revision = job.revision;
  const current = () =>
    ticket === reviewTicket &&
    $('tasteSheet').open &&
    $('tasteReview').open &&
    role === browseRole.value &&
    job?.id === id &&
    job.revision === revision;
  reviewPage = page;
  $('tasteReview').setAttribute('aria-busy', 'true');
  text('tasteReviewStatus', '正在读取本项目的记录…');
  try {
    const result = await api('tasteReview', { role, page });
    if (!current()) return;
    if (
      result.project !== id ||
      result.revision !== revision ||
      role !== result.role ||
      result.page !== page
    )
      throw Error('记录已变化，请重新读取。');
    const name = browseRole.selectedOptions[0].text;
    if (!result.total) {
      text('tasteReviewStatus', name + '还没有记录。开启记录后，人工判片和比片会显示在这里。');
      return;
    }
    text('tasteReviewStatus', name + ' · ' + result.total + ' 次操作，按最近操作排列');
    text('tasteKept', String(result.keep));
    text('tasteRejected', String(result.cull));
    text('tasteCompared', String(result.comparisons));
    text('tasteRevoked', String(result.undone));
    text(
      'tasteExplanation',
      '按当前来源的最后有效判决统计。比片未选中的照片不会计入淘汰。除撤销和技术纠错外，共展示 ' +
        result.shown +
        ' 次精选标记。',
    );
    $('tasteTimeline').replaceChildren(...result.items.map(tasteEntry));
    $('tastePager').hidden = result.pages <= 1;
    text('tastePage', page + 1 + ' / ' + result.pages);
    $('tasteNewer').disabled = page === 0;
    $('tasteOlder').disabled = page + 1 === result.pages;
    $('tasteRecordBody').hidden = false;
    if (paging) {
      const next = $('tasteOlder').disabled ? $('tasteNewer') : $('tasteOlder');
      next.focus({ preventScroll: true });
      $('tasteTimeline').scrollIntoView({ block: 'nearest' });
    }
  } catch (error) {
    if (!current()) return;
    text('tasteReviewStatus', '无法读取这组记录。' + error.message);
    $('tasteRetry').hidden = false;
  } finally {
    if (ticket === reviewTicket) $('tasteReview').removeAttribute('aria-busy');
  }
}
$('tasteReview').ontoggle = () => {
  if ($('tasteReview').open) {
    browseRole.value = job.taste.role;
    readTaste();
  } else resetReview();
};
browseRole.onchange = () => readTaste();
$('tasteNewer').onclick = () => readTaste(reviewPage - 1, true);
$('tasteOlder').onclick = () => readTaste(reviewPage + 1, true);
$('tasteRetry').onclick = () => readTaste();

let tasteRound = null,
  practiceTicket = 0;
function stopTraining() {
  practiceTicket++;
  $('tasteLimit').disabled = false;
  tasteRound = null;
  $('tasteTraining').hidden = true;
  $('tastePractice').hidden = false;
  $('tasteCards').replaceChildren();
}
function refreshForget() {
  const { events, enabled, hasRules } = job.taste;
  $('tasteForget').disabled = !events && !enabled && !hasRules;
}

function refreshTaste() {
  const { enabled, role, events } = job.taste;
  $('tasteRole').value = role;
  $('styleLab').hidden=role!=='photographer';
  $('styleLab').open=false;
  $('styleEditor').dispatchEvent(new Event('scope-reset'));
  $('styleEditor').open = false;
  $('tasteReview').open = false;
  resetReview();
  text('tasteToggle', enabled ? '暂停记录' : '开启记录');
  $('tasteToggle').classList.toggle('primary', !enabled);
  $('tasteSummary').dataset.enabled = String(enabled);
  text('tasteSummary', (enabled ? '记录中' : '记录已关闭') + ' · 本项目 ' + events + ' 条记录，含撤销');
  refreshForget();
  $('tasteExport').disabled = !events;
  $('tasteStart').disabled = !enabled || !!tasteRound || visible.length < 6;
  $('tastePractice').hidden = !!tasteRound;
  $('tastePracticeHint').hidden = !!tasteRound;
  text(
    'tastePracticeHint',
    !enabled
      ? '开启记录后可试选，随时可跳过或结束。'
      : visible.length < 6
        ? '当前范围不足 6 张，请放宽筛选后试选。'
        : '优先从连拍和相似组中取样。只记相对偏好，不改选片结果。',
  );
}
$('tasteHub').onclick = () => {
  stopTraining();
  refreshTaste();
  $('tasteSheet').showModal();
};
$('tasteSheet').addEventListener('close', () => {
  stopTraining();
  $('tasteReview').open = false;
  resetReview();
});
async function updateRecorder(action, fields) {
  stopTraining();
  const controls = [
    $('tasteToggle'),
    $('tasteRole'),
    $('tasteStart'),
    $('tasteForget'),
    $('tasteExport'),
  ];
  controls.forEach((el) => (el.disabled = true));
  try {
    await mutate(action, fields);
  } finally {
    controls.forEach((el) => (el.disabled = false));
    refreshTaste();
  }
}
function setTaste(enabled) {
  return safe(() => updateRecorder('setTaste', { enabled, role: $('tasteRole').value }));
}
$('tasteToggle').onclick = () => setTaste(!job.taste.enabled);
$('tasteRole').onchange = () => setTaste(job.taste.enabled);
$('tasteForget').onclick = () =>
  safe(async () => {
    if (
      !confirm(
        '清除本项目所有来源的偏好记录、导入副本、项目与组内规则？跨项目模板、选片判决、人工标注和已导出文件会保留。',
      )
    )
      return;
    await updateRecorder('forgetTaste', { confirm: true });
  });
$('tasteExport').onclick = () =>
  safe(async () => {
    const id = job.id,
      revision = job.revision,
      ticket = practiceTicket;
    const data = await api('tasteReport');
    if (
      ticket !== practiceTicket ||
      !$('tasteSheet').open ||
      id !== job?.id ||
      revision !== job.revision ||
      data.project !== id ||
      data.revision !== revision
    )
      return;
    download(data, 'pixcull-preferences');
  });

// Only successfully saved choices advance the count. A skip or a failed image
// never creates an event, and a late load cannot reactivate a previous pair.
function finishTraining() {
  const session = tasteRound;
  if (!session || saving) return;
  const saved = session.saved || 0,
    skipped = session.skipped || 0;
  stopTraining();
  refreshTaste();
  text('tastePracticeHint', '本轮已记录 ' + saved + ' 组，跳过 ' + skipped + ' 组。选片结果未改动。');
  $('tasteStart').focus();
}
$('tasteFinish').onclick = finishTraining;

function advanceTraining() {
  const session = tasteRound;
  if (!session || session.project !== job?.id || !$('tasteSheet').open) return stopTraining();
  if (session.step >= session.pairs.length) return finishTraining();
  const step = session.step++,
    { indices, kind } = session.pairs[step];
  text(
    'tasteStep',
    (facets[kind] || '相邻照片 · 未确认相似') + ' · ' + (step + 1) + ' / ' + session.pairs.length,
  );
  $('tasteTraining').hidden = false;
  $('tasteReload').hidden = true;
  text('tasteLoad', '正在读取两张照片…');
  const current = () => tasteRound === session && session.step === step + 1 && $('tasteSheet').open;
  const buttons = indices.map((i, n) => {
    const card = button('', async () => {
      if (!current() || saving || card.disabled) return;
      const controls = [
        ...buttons,
        $('tasteSkip'),
        $('tasteFinish'),
        $('tasteRole'),
        $('tasteToggle'),
        $('tasteForget'),
      ];
      controls.forEach((el) => (el.disabled = true));
      try {
        await mutate('tasteTrial', { origin: 'human', indices, value: 'preferred', winner: i });
      } catch (error) {
        if (current()) text('tasteLoad', '本次偏好未确认，请核对后再试。');
        throw error;
      } finally {
        controls.forEach((el) => (el.disabled = false));
        if (job) refreshForget();
      }
      if (!current()) return;
      session.saved = (session.saved || 0) + 1;
      refreshTaste();
      advanceTraining();
    });
    card.disabled = true;
    const image = img(i, true);
    image.alt = job.rows[i].name;
    image.onload = async () => {
      try {
        await image.decode();
      } catch {
        if (current() && card.isConnected) {
          text('tasteLoad', '这张照片无法解码。请重新加载，或跳过这组。');
          $('tasteReload').hidden = false;
        }
        return;
      }
      image.dataset.ready = 'true';
      if (!current() || !card.isConnected || !buttons.every((b) => b.querySelector('img').dataset.ready))
        return;
      buttons.forEach((b) => (b.disabled = false));
      text('tasteLoad', '选择更喜欢的一张。未选中的照片不会被淘汰。');
      if (document.activeElement === $('tasteFinish')) buttons[0].focus({ preventScroll: true });
    };
    image.addEventListener('error', () => {
      if (!current() || !card.isConnected || !image.dataset.failed) return;
      text('tasteLoad', '照片预览不可用。检查原片后重新加载，或跳过这组。');
      $('tasteReload').hidden = false;
    });
    card.onkeydown = (e) => {
      if (!['ArrowRight', 'ArrowLeft'].includes(e.key)) return;
      e.preventDefault();
      e.stopPropagation();
      buttons[e.key === 'ArrowRight' ? 1 : 0].focus();
    };
    card.append(image, node('span', n ? '偏好右图' : '偏好左图'));
    return card;
  });
  $('tasteCards').replaceChildren(...buttons);
  $('tasteFinish').focus({ preventScroll: true });
  $('tasteTraining').scrollIntoView({ block: 'nearest' });
}
$('tasteReload').onclick = () => {
  if (saving || !tasteRound) return;
  --tasteRound.step;
  advanceTraining();
};
$('tasteSkip').onclick = () => {
  if (saving || !tasteRound) return;
  tasteRound.skipped = (tasteRound.skipped || 0) + 1;
  advanceTraining();
};
$('tasteStart').onclick = () =>
  safe(async () => {
    if (!job.taste.enabled || visible.length < 6 || tasteRound || saving) return;
    const ticket = ++practiceTicket,
      limit = Number($('tasteLimit').value);
    const role = job.taste.role,
      id = job.id,
      revision = job.revision;
    $('tasteStart').disabled = $('tasteLimit').disabled = true;
    try {
      const previous = await api('tastePrior');
      if (
        ticket !== practiceTicket ||
        !$('tasteSheet').open ||
        id !== job?.id ||
        role !== job.taste.role ||
        job.revision !== revision ||
        previous.project !== id ||
        previous.revision !== revision ||
        tasteRound
      )
        return;
      const prior = previous.comparisons.concat((previous.avoid || []).map((indices) => ({ indices })));
      const pairs = tastePairs(visible, job.groups || [], prior, limit);
      if (!pairs.length)
        return text('tastePracticeHint', '没有新的可比照片。请切换筛选范围或更换分组。');
      tasteRound = { step: 0, project: id, pairs };
      refreshTaste();
      advanceTraining();
    } finally {
      if (ticket === practiceTicket) {
        $('tasteLimit').disabled = false;
        $('tasteStart').disabled = !!tasteRound || !job.taste.enabled || visible.length < 6;
      }
    }
  });

function styleFactors(factors,ranking) {
  const legend={detail:'细节',frontal:'正脸程度',laugh:'笑容',area:'人脸占比'};
  const panel=node('details');
  panel.append(node('summary','前两张的排序依据 · '+factors.length+' 项'));
  panel.append(node('p',job.rows[ranking[0]].name+' 与 '+job.rows[ranking[1]].name+' · 归一化观测值和偏好分差'));
  for(const item of factors)panel.append(node('p',legend[item.field]+' · '+
    item.values.map(x=>x.toFixed(3)).join(' / ')+' · '+(item.effect>0?'+':'')+item.effect.toFixed(5)));
  return panel;
}
(() => {
  const desk=$('styleLab'), a=$('styleA'), b=$('styleB'), match=$('styleMatch');
  const note=s=>text('styleLabNote',s);
  const clock=n=>[Math.floor(n/60),n%60].map(x=>String(x).padStart(2,'0')).join(':');
  let turn=0;
  function reset() {++turn;match.replaceChildren();note('');invalidate();}
  async function read() {
    reset();
    if (!desk.open) return;
    const seq=turn, uid=job.id, revision=job.revision;
    const info=await api('tasteVersions');
    if(!desk.open||turn!==seq||uid!==job.id||revision!==job.revision)return;
    for(const sel of [a,b])sel.replaceChildren(new Option('基础排序','base'),
      ...info.versions.map((v,i)=>new Option('版本 '+(i+1)+' · '+v.slice(-6),v)));
    b.value=info.versions.at(-1)||'base';
    $('askCap').value=String(info.quiet.cap);
    $('askBegin').value=clock(info.quiet.from);
    $('askEnd').value=clock(info.quiet.until);
    $('askMute').checked=info.quiet.quiet;
    note('已存 '+info.versions.length+' 个个人版本。');
    fillHistory(info);
  }
  desk.ontoggle=()=>{if(!desk.open)invalidate(true);return safe(read);};
  a.onchange=b.onchange=reset;
  async function change(mode,fields) {
    const id=job.id;
    await updateRecorder('tasteChange',{mode,confirm:true,...fields});
    if(id===job?.id&&$('tasteSheet').open)desk.open=true;
  }
  $('styleSnapshot').onclick=()=>safe(()=>{
    const keys=['detail','frontal','laugh','area'];
    if ($('styleScope').value!=='project'||$('style-detail').disabled)
      throw Error('请在下方展开排序偏好，先读取此项目规则。');
    const weights=Object.fromEntries(keys.map(k=>[k,Number($('style-'+k).value)]));
    return change('save',{packet:{schema:'pixcull.personal.weights.1',weights}});
  });
  $('styleAB').onclick=()=>safe(async()=>{
    reset();
    const indices=[...chosen],seq=turn,id=job.id,revision=job.revision;
    const result=await api('tasteReplay',{indices,base:a.value,trial:b.value});
    if(seq!==turn||id!==job?.id||revision!==job.revision||!desk.open)return;
    const line=node('div',null,'pcCompare');
    for(const [label,ranking] of [['基线',result.base],['试用',result.trial]]) {
      const figure=node('figure'), photo=img(ranking[0]);
      photo.alt=label+'首选 · '+job.rows[ranking[0]].name;
      const names=ranking.map(i=>job.rows[i].name).join('、');
      figure.append(node('strong',label),photo,node('figcaption',names));
      line.append(figure);
    }
    match.append(line,node('p','本题材最近 '+result.recent+' 组独立比片 · 命中 '+result.wins.join(' / ')));
    if(result.factors.length)match.append(styleFactors(result.factors,result.trial));
  });
  $('styleBaseline').onclick=()=>{reset();b.value=a.value;note('已切回基线。');};
  $('styleRemove').onclick=()=>safe(()=>{
    if(b.value!=='base'&&confirm('移除此项目的试用版本？'))return change('remove',{version:b.value});
  });
  $('stylePortable').onclick=()=>safe(async()=>{
    const seq=turn, data=await api('tastePortable',{version:b.value});
    if(seq===turn&&desk.open)download(data,'PixCull-Style');
  });
  $('styleImport').onchange=()=>safe(async()=>{
    const file=$('styleImport').files[0],id=job.id,revision=job.revision,seq=turn;
    $('styleImport').value='';
    if (!file)return;
    if(file.size>2048)throw Error('只接收 2 KiB 以内的个人规则文件。');
    let packet;
    try {packet=JSON.parse(await file.text());}catch{throw Error('规则文件无法读取。');}
    if(seq===turn&&id===job?.id&&revision===job.revision&&desk.open&&confirm('保存为独立试用版，保留已有规则？'))
      return change('import',{packet});
  });
  const historyDesk=$('styleHistory'), picker=$('historySource'), file=$('historyFile');
  const report=s=>text('historyStatus',s);
  let task=null, reviewed=null, decision=null, resume=null, sources=[];
  function controls() {
    const source=sources.find(s=>s.id===picker.value);
    const locked=!!task||!!decision;
    const missing=!source&&!file.files.length;
    $('historyFileRow').hidden=!!source;
    text('historyFileName',file.files[0]?.name||'选择比片文件');
    $('historyForget').hidden=!source;
    $('historySave').hidden=!reviewed||reviewed.result.saved;
    $('historyStop').hidden=!task;
    $('historyConfirm').hidden=!decision;
    $('historyRun').disabled=locked||missing;
    $('historyRank').disabled=locked||missing||chosen.size<2||chosen.size>60;
    for(const el of [picker,file,$('historyForget'),$('historySave'),$('historyExport')])
      el.disabled=locked;
    $('historyOrigin').setAttribute('aria-busy',String(!!task));
    text('historyHint', (source?'已保存 '+source.groups+' 组。':'选择文件后先回放，确认后才会保存。')+
      (chosen.size>=2&&chosen.size<=60?'当前选区 '+chosen.size+' 张。':'试排需在图库选中同组 2–60 张。'));
  }
  function invalidate(clearFile=false) {
    if(task?.sent) void api('tasteCancel',{id:task.id,previewId:task.previewId}).catch(()=>{});
    task=reviewed=decision=null;
    if(clearFile)file.value='';
    for(const id of ['historyWindows','historyDecision','historyOrder'])$(id).replaceChildren();
    $('historyReview').hidden=true;
    report('');
    controls();
  }
  function fillHistory(info) {
    sources=info.sources;
    picker.replaceChildren(new Option('选择旧项目文件',''),...sources.map(s=>
      new Option('来源 '+s.id.slice(-6)+' · '+s.groups+' 组'+(s.scene===info.scene?'':' · 其他题材'),s.id)));
    if(resume?.id===job.id){
      picker.value=resume.source;
      historyDesk.open=true;
      report(resume.message);
      picker.focus({preventScroll:true});
      resume=null;
    }
    controls();
  }
  function showReview(result) {
    for(const [label,key] of [['早期独立组','earlier'],['近期独立组','latest']]){
      const {positions,hits,regressions}=result[key], card=node('section');
      card.append(node('strong',label),
        node('small',positions.length?'第 '+positions.join('、')+' 组':'无独立样本'));
      if(positions.length)card.append(
        node('b','基线 '+hits[0]+' / '+positions.length+'　试用 '+hits[1]+' / '+positions.length),
        node('small','试用后失去首选 '+regressions+' 组'));
      $('historyWindows').append(card);
    }
    const reasons={insufficient:'独立选择不足 8 组',overlap:'训练与留出照片重叠或独立组不足',
      drift:'近期待选偏好与早期不同',regression:'新排序丢失原本命中的首选',
      noGain:'新排序没有增加命中',unscored:'评分缺失'};
    const model=result.model, stats=model.validation, summary=$('historyDecision');
    summary.append(node('strong',model.reason==='candidate'?'可在本次试排中加入个人偏好':
      '沿用试用规则 · '+(reasons[model.reason]||'证据不足')));
    summary.append(node('small',(a.value===b.value?'基线和试用选中了相同规则。':'')+
      '两段互不共用照片。命中指排序首张与旧项目个人首选相同。'));
    if(stats)summary.append(node('p','独立留出 '+stats.checked+' 组 · 试用规则命中 '+stats.baseWins+
      ' 组，加入学习后命中 '+stats.candidateWins+' 组，退步 '+stats.regressions+' 组。'));
    if(result.before){
      for(const [name,order] of [['试用规则',result.before],['本次试排',result.after]]){
        const f=node('figure'), photo=img(order[0]);
        photo.alt=name+'首张 · '+job.rows[order[0]].name;
        f.append(node('strong',name),photo,node('figcaption',job.rows[order[0]].name));
        $('historyOrder').append(f);
      }
      summary.append(node('small','当前选区 '+result.before.length+' 张，'+
        result.before.filter((v,i)=>v!==result.after[i]).length+' 张位置变化。保留手动判片优先级。'));
    }
    $('historyReview').hidden=false;
    report('来源 '+result.source.slice(-6)+' · '+result.groups+' 组 · '+result.photos+' 张。'+
      (result.saved?'已保存此来源。':'只读预览，尚未保存。'));
  }
  async function runHistory(mode,rank=false) {
    invalidate();
    const indices=rank?[...chosen]:[];
    const previewId=Array.from(crypto.getRandomValues(new Uint8Array(16)),x=>x.toString(16).padStart(2,'0')).join('');
    const active=task={id:job.id,revision:job.revision,previewId};
    const current=()=>task===active&&job?.id===active.id&&job.revision===active.revision&&
      historyDesk.open&&desk.open&&$('tasteSheet').open&&(!rank||String(indices)===String([...chosen]));
    report(mode==='export'?'正在整理本项目个人比片…':'正在本机回放历史比片…');
    controls();
    try {
      const extra={};
      if(mode==='inspect'){
        if(picker.value)extra.source=picker.value;
        else{
          const f=file.files[0];
          if(!f||f.size>524288)throw Error('请选择 512 KiB 以内的个人比片副本。');
          extra.snapshot=await f.text();
        }
      }
      if(!current())return;
      active.sent=true;
      const result=await api('tasteHistory',{mode,indices,base:a.value,trial:b.value,
        previewId:active.previewId,...extra});
      if(!current())return;
      if(mode==='export'){
        download(result.packet,'PixCull-History-'+result.packet.source.slice(-6));
        report('已导出 '+result.packet.groups.length+' 组，跳过评分不完整的 '+result.skipped+' 组。');
      }else{
        reviewed={result,snapshot:extra.snapshot,id:active.id,revision:active.revision};
        showReview(result);
      }
    }catch(error){
      if(current())report(error.message);
    }finally{
      if(task===active){task=null;controls();}
    }
  }
  function ask(mode,impact){
    decision={mode,id:job.id,revision:job.revision,source:picker.value};
    const anchor=mode==='export'?$('historyShare'):mode==='migrate'?$('historyReview'):$('historyForget').parentElement;
    anchor.after($('historyConfirm'));
    text('historyImpact',impact);
    text('historyYes',({migrate:'确认保存',removeSource:'确认忘记',export:'确认导出'})[mode]);
    controls();
    $('historyConfirm').scrollIntoView({block:'nearest'});
    $('historyNo').focus({preventScroll:true});
  }
  $('historyNo').onclick=()=>{decision=null;controls();picker.focus();};
  $('historyYes').onclick=()=>safe(async()=>{
    const c=decision;
    if(!c||c.id!==job?.id||c.revision!==job.revision||!historyDesk.open||!desk.open||
       !$('tasteSheet').open||c.source!==picker.value)return invalidate(true);
    decision=null;
    if(c.mode==='export')return runHistory('export');
    const save=c.mode==='migrate';
    if(save&&(!reviewed||reviewed.id!==c.id||reviewed.revision!==c.revision))return invalidate(true);
    const fields=save?{snapshot:reviewed.snapshot,source:reviewed.result.source,
      review:reviewed.result.review}:{source:c.source};
    invalidate(true);
    resume={id:c.id,source:save?fields.source:'',message:save?
      '来源已保存。每次试排独立计算，不会自动套用。':'来源已忘记，先前试排已清空。'};
    try{await change(c.mode,fields);}catch(error){resume=null;throw error;}
  });
  $('historyExport').onclick=()=>ask('export','导出当前题材个人首选与评分，不含团队意见。请仅用于自己的项目。');
  $('historyRun').onclick=()=>safe(()=>runHistory('inspect'));
  $('historyRank').onclick=()=>safe(()=>runHistory('inspect',true));
  $('historyStop').onclick=()=>{invalidate();report('已停止回放。');};
  $('historySave').onclick=()=>ask('migrate','将这份个人比片保存在当前项目？不合并进本项目记录，不改写选片或已交付文件。');
  $('historyForget').onclick=()=>ask('removeSource','从本项目移除来源 '+picker.value.slice(-6)+
    ' 的全部比片并丢弃试排结果？保留原项目和已导出的文件。');
  $('historyClear').onclick=()=>invalidate(true);
  $('tasteSheet').addEventListener('close',()=>{
    resume=null; historyDesk.open=desk.open=false;invalidate(true);
  });
  picker.onchange=()=>invalidate(true);
  file.onchange=()=>invalidate();
  historyDesk.ontoggle=()=>{if(!historyDesk.open)invalidate(true);else controls();};
  $('askSave').onclick=()=>safe(()=>change('quiet',{settings:{
    cap:Number($('askCap').value),quiet:$('askMute').checked,
    from:$('askBegin').valueAsNumber/60000,until:$('askEnd').valueAsNumber/60000}}));
})();

// Deliberately separate from the recorder and from project preference storage.
(function holdoutDesk() {
  const desk = $('holdoutDesk'), file = $('holdoutFile'), omit = $('holdoutOmit');
  const run = $('holdoutRun'), stop = $('holdoutStop'), clear = $('holdoutClear');
  const status = $('holdoutStatus'), report = $('holdoutReport'), genre = $('holdoutGenre');
  const genres = {portrait:'人像', landscape:'风光', product:'静物', macro:'微距', architecture:'建筑'};
  const origins = {blind:'盲评', photographer:'摄影师', reviewed:'复核', synthetic:'合成'};
  const labels = {inspect:'可人工复核', keepBaseline:'保留基础排序', insufficient:'证据不足'};
  const rate = n => n == null ? '无记录' : (n * 100).toFixed(1) + '%';
  let task, result, identity;
  function controls() {
    stop.hidden = !task;
    file.disabled = omit.disabled = !!task;
    run.disabled = !!task || !file.files.length;
    clear.disabled = !task && !file.files.length && !omit.value;
    run.textContent = task ? '正在核对…' : result ? '重新计算' : '在本机验证';
  }
  function invalidate() {
    if (task?.sent) {
      void api('tasteCancel', {id: task.id, previewId: task.previewId}).catch(() => {});
    }
    task = result = identity = null;
    report.hidden = true;
    genre.replaceChildren();
    $('holdoutAxes').replaceChildren();
    text('holdoutSources', '');
    text('holdoutExcluded', '');
    controls();
    status.textContent = file.files.length ? '准备就绪。将在本机重新计算。' : '请选择单独导出的评估副本。';
  }
  function reset() {
    file.value = omit.value = '';
    file.dispatchEvent(new Event('pcfileclear'));
    invalidate();
  }
  function render() {
    const axes = $('holdoutAxes');
    axes.replaceChildren();
    if (!result) return;
    const row = result.genres[genre.value];
    if (!row.sessions) {
      axes.append(node('p','这个题材暂时没有可用于验证的场次。'));
      return;
    }
    for (const [key, title] of [['photographer','按摄影师留出'], ['shoot','按整场留出']]) {
      const info = row[key];
      const card = node('section');
      const verdict = node('strong', labels[info.status]);
      const pair = (field, format) => format(info['base_' + field]) + ' → ' + format(info['candidate_' + field]);
      card.append(node('b', title));
      if (result.sources.synthetic) card.append(node('small', '合成样本 · 仅验证流程'));
      card.append(verdict,
        node('small', '有候选规则 ' + info.candidate + ' / ' + info.tested + ' 场'),
        node('span', 'F1　' + pair('f1', rate)),
        node('span', '比片胜率　' + pair('winRate', rate)),
        node('span', '关键漏选　' + pair('criticalMisses', String)),
        node('small', '新增漏选 ' + info.newCriticalMisses + ' 张'));
      if (info.regressed) card.append(node('strong',
        info.regressed + ' 场 F1 或胜率下降，沿用基础排序。'));
      const details = node('details');
      const summary = node('summary', '逐场核对 · ' + info.folds.length + ' 场');
      const list = node('ol');
      summary.setAttribute('aria-label', title + ' · 逐场核对');
      for (const fold of info.folds) {
        const item = node('li');
        const { base, candidate } = fold;
        const change = field => rate(base[field]) + ' → ' + rate(candidate[field]);
        const missed = candidate.newCriticalMisses;
        const fallback = {insufficient:'有效比较不足', overlap:'独立组不足或照片重复',
          drift:'近期选择与以往不一致'}[fold.fit];
        const regression = candidate.f1 < base.f1 || candidate.winRate < base.winRate;
        item.append(
          node('b', '第 ' + fold.fold + ' 场 · ' + (fold.fit === 'candidate' ? '候选规则' : '回退基础排序')),
          node('small', '拟合样本 ' + fold.evidence + ' 对 · ' + fold.independent + ' 个独立组'),
          ...(fallback ? [node('small', fallback)] : []),
          ...(regression ? [node('strong', '本场有指标下降')] : []),
          node('span', 'F1　' + change('f1')),
          node('span', '胜率　' + change('winRate')),
          node('small', '比片 ' + base.pairs + ' 组 · 名次变化 ' + candidate.movedFrames + ' 张'),
          node(missed ? 'strong' : 'small', '新增关键漏选 ' + missed + ' 张'),
        );
        list.append(item);
      }
      details.append(summary, list);
      card.append(details);
      axes.append(card);
    }
  }
  file.onchange = () => { omit.value = ''; invalidate(); };
  omit.oninput = invalidate;
  clear.onclick = () => { reset(); file.focus(); };
  stop.onclick = () => {
    invalidate();
    status.textContent = '已停止验证，未更换规则。';
    run.focus();
  };
  genre.onchange = render;
  $('tasteSheet').addEventListener('close', () => { desk.open = false; reset(); });
  $('holdoutSave').onclick = () => {
    if (result && identity === job.id + ':' + job.revision) download(result, 'PixCull-Holdout');
    else invalidate();
  };
  run.onclick = async () => {
    const input = file.files[0];
    if (!input || task) return;
    invalidate();
    if (!input.size || input.size > 2000000) {
      status.textContent = '请选择不超过 2 MB 的非空 JSON 快照。';
      return;
    }
    const previewId = Array.from(crypto.getRandomValues(new Uint8Array(16)),
      b => b.toString(16).padStart(2,'0')).join('');
    const active = task = {id: job.id, revision: job.revision, previewId};
    const valid = () => task === active && $('tasteSheet').open && job?.id === active.id &&
      job.revision === active.revision && file.files[0] === input;
    controls();
    status.textContent = '正在排除撤回和重复记录，并分题材验证…';
    try {
      let snapshot;
      try { snapshot = new TextDecoder('utf-8', {fatal:true}).decode(await input.arrayBuffer()); }
      catch { throw Error('无法读取快照，请使用 UTF-8 编码的 JSON 文件。'); }
      if (!valid()) return;
      active.sent = true;
      const data = await api('tasteHoldout', {snapshot, omit: lines('holdoutOmit'), previewId});
      if (!valid()) return;
      const e = data.excluded, why = data.reasons;
      const sources = Object.entries(data.sources);
      const included = sources.reduce((sum, [, n]) => sum + n, 0);
      const excluded = Object.values(e).reduce((sum, n) => sum + n, 0);
      status.textContent = '纳入 ' + included + ' 场 · 隔离 ' + excluded + ' 条记录 · 未启用候选规则';
      text('holdoutSources', sources.map(([k,n]) => origins[k] + ' ' + n + ' 场').join(' · ') +
        (data.sources.synthetic ? '，仅用于流程验证' : ''));
      text('holdoutExcluded', '撤回或排除 ' + (e.withdrawn || 0) + ' · 跨场重复 ' +
        (e.sharedAssets || 0) + ' · 未通过复核 ' + (e.notCleared || 0) +
        '（争议 ' + (why.disputed || 0) + '，未完成 ' + (why.unfinished || 0) +
        '，未授权 ' + (why.noConsent || 0) + '，比片来源或状态冲突 ' +
        (why.comparison || 0) + '，原因可能重叠）');
      for (const [k, label] of Object.entries(genres)) {
        const block = data.genres[k];
        genre.add(new Option(label + ' · ' + block.sessions + ' 场 / ' + block.photographers + ' 人', k));
      }
      genre.value = Object.keys(genres).find(k => data.genres[k].sessions) || 'portrait';
      result = data;
      identity = job.id + ':' + job.revision;
      render();
      report.hidden = false;
      genre.focus();
    } catch (err) {
      if (valid()) status.textContent = err.message;
    } finally {
      if (task === active) {
        if (!valid()) invalidate();
        task = null;
        controls();
      }
    }
  };
})();
