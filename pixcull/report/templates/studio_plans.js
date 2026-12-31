// Assistant plans bind to the current workspace. No model supplies indices, group
// membership, filenames, or the function that applies a plan.
// Only views, review settings and a manually confirmed local reminder delay
// may opt in. No file or photo writes are allowed on this path.
// The check travels with the local plan, independent of the ASR wording.
function fieldReview(labels, apply, targets = null) {
  return Object.assign([labels, apply, targets], { fieldReview: true });
}

function validFrame(index) {
  return Number.isInteger(index) && index >= 0 && index < job.rows.length;
}

function frameTargets(indices, captions) {
  if (!indices.length || !indices.every(validFrame) || new Set(indices).size !== indices.length)
    throw Error('照片范围已变，请重新选择。');
  return { indices, captions };
}

function drawPairTargets(root, targets, lang) {
  const sideNames = [
    ['左图', '右图'],
    ['Left', 'Right'],
    ['左', '右'],
  ][lang];
  const strip = node('div', null, 'pairTargets');
  for (const [side, i] of targets.indices.entries()) {
    const card = node('figure');
    const selected = targets.side === side || targets.side === null;
    card.dataset.target = String(selected);
    const image = img(i);
    image.alt = image.title = job.rows[i].name;
    const caption = node('figcaption');
    const title = node('span', image.alt);
    title.dir = 'auto';
    title.title = image.alt;
    caption.append(
      node('b', sideNames[side] + (selected ? ' · ' + ['目标', 'Target', '対象'][lang] : '')),
      title,
    );
    card.append(image, caption);
    strip.append(card);
  }
  const clear = button(['撤去标注', 'Clear marks', '印を消す'][lang], () => {
    interrupt();
    text(
      'answer',
      [
        '已撤去标注，未改变照片。',
        'Marks cleared. Photos unchanged.',
        '印を消しました。写真の変更はありません。',
      ][lang],
    );
    $('promptText').focus();
  });
  clear.id = 'clearPairMarks';
  const row = node('div', null, 'row split');
  row.append(node('small', targets.captions[lang]), clear);
  root.replaceChildren(row, strip);
}
function drawPlanTargets(targets, lang) {
  const root = $('planTargets');
  root.hidden = !targets;
  if (!targets) return;
  if (targets.pair) return drawPairTargets(root, targets, lang);
  const caption = targets.captions[lang];
  if (root.childElementCount) {
    root.firstElementChild.textContent = caption;
    return;
  }
  const strip = node('div', null, 'targetStrip');
  for (const i of targets.indices.slice(0, 5)) {
    const image = img(i);
    image.alt = image.title = job.rows[i].name;
    strip.append(image);
  }
  if (targets.indices.length > 5) strip.append(node('span', '+' + (targets.indices.length - 5)));
  root.replaceChildren(node('small', caption), strip);
}

function groupShortlist(s) {
  const zh = s.match(
    /^(?:只)?(?:选出?|挑选?)(上一组|当前组|本组|下一组)(?:里|中)?(?:没有|无)闭眼的\s*(\d+)\s*张(?:照片)?$/,
  );
  const en = s.match(
    /^(?:pick|select) ([a-z0-9 -]+) photos? without closed eyes (?:from|in) (?:the )?(previous|next|current|this) group$/,
  );
  const ja = s.match(/^(前|次|現在|こ)のグループから目つぶりのない写真を(\d+)枚選(?:ぶ|んで)$/);
  if (!zh && !en && !ja) return null;
  const group = zh?.[1] || en?.[2] || ja[1];
  const count = en ? englishCount(en[1]) : Number((zh || ja)[2]);
  if (!Number.isSafeInteger(count) || count < 1) throw Error('请给出一个明确的正整数。');
  const base = /^group:(\d+)$/.exec(filter);
  if (!base || !job.groups?.[Number(base[1])])
    throw Error('请从分组面板打开一个分组，再按组内顺序选片。');
  const direction = ['上一组', 'previous', '前'].includes(group)
    ? -1
    : ['下一组', 'next', '次'].includes(group)
      ? 1
      : 0;
  const index = Number(base[1]) + direction;
  const source = job.groups[index];
  if (!source) throw Error(direction < 0 ? '已在第一组，没有上一组。' : '已在最后一组，没有下一组。');
  if (!source.indices.every(validFrame) || new Set(source.indices).size !== source.indices.length)
    throw Error('分组已变，请重新打开项目。');
  // Preserve the group panel's ordering (locks first, then rank). Disabled, unknown,
  // excepted and no-face results never constitute evidence that eyes are open.
  const candidates = source.indices.filter((i) => {
    const row = job.rows[i];
    return row.checks?.eyes === 'clear' && row.manual !== 'cull';
  });
  if (candidates.length < count)
    throw Error(
      '第 ' +
        (index + 1) +
        ' 组仅有 ' +
        candidates.length +
        ' 张闭眼检测正常且未淘汰，不能选足 ' +
        count +
        ' 张。请调整数量或重新检测。',
    );
  const ids = candidates.slice(0, count);
  const targets = frameTargets(ids, [
    '按分组顺序 · 闭眼检测正常 ' + candidates.length + ' 张可选 · 不改判片结果',
    candidates.length + ' eligible in group order · No verdict changes',
    'グループ順 · 対象 ' + candidates.length + ' 枚 · 判定は変更しません',
  ]);
  return [
    [
      '第 ' + (index + 1) + ' 组 · 选中闭眼检测正常的 ' + count + ' 张',
      'Group ' + (index + 1) + ' · Select ' + count + ' checked for open eyes',
      'グループ ' + (index + 1) + ' · 目つぶり検査で正常な ' + count + ' 枚を選択',
    ],
    () => {
      if (detail) switchView(false);
      changeFilter('group:' + index);
      chosen = new Set(ids);
      active = anchor = ids[0];
      reveal();
      inspect();
      paint();
      remember();
      saveFeedback('第 ' + (index + 1) + ' 组 · 已选中 ' + count + ' 张，判片结果未改动', 'ok');
    },
    targets,
  ];
}

function planScopeSnapshot() {
  if (!job) return null;
  return [
    job.itemOrder,
    job.rows.map((r) => r.name),
    visible,
    anchor,
    job.groups,
    detail ? recipe : null,
    editDrafts.get(draftKey(active))?.value,
    job.groups?.map((g) => g.indices.map((i) => [job.rows[i]?.checks?.eyes, job.rows[i]?.manual])),
  ];
}

function invalidatePlan(message, reload = false) {
  interrupt();
  text('answer', message);
  $('reloadPlan').hidden = !reload;
  (reload ? $('reloadPlan') : $('interpret')).focus();
}

// This gate owns only the read-only preflight. Once apply starts there is no
// cancel button or promise that writes already issued could be undone.
let planCheck = null;
function endPlanCheck(check, abort = false) {
  if (!check || planCheck !== check) return;
  planCheck = null;
  clearTimeout(check.timeout);
  $('planChecking').hidden = true;
  if (abort) check.controller.abort();
}
function cancelPlanCheck(expired = false) {
  if (!planCheck) return;
  const lang = $('planLanguage').selectedIndex;
  stopVoice();
  text('answer', (expired
    ? ['核对超时，未执行。请重新预览。', 'Check timed out. No action ran. Preview again.', '確認がタイムアウトしました。未実行です。']
    : ['已取消核对，未执行操作。', 'Check cancelled. No action ran.', '確認をキャンセルしました。未実行です。'])[lang]);
  $('promptText').focus();
}
function renderPlanCheck() {
  const lang = $('planLanguage').selectedIndex;
  text('planCheckingLabel', ['正在核对照片，尚未执行', 'Checking photos before applying', '写真を確認中・未実行'][lang]);
  text('cancelPlanCheck', ['取消核对', 'Cancel check', '確認を中止'][lang]);
}
$('cancelPlanCheck').onclick = () => cancelPlanCheck();
async function confirmPlan(request, state, apply, targets) {
  if (request !== epoch || running || $('execute').disabled) return;
  if (state !== snapshot()) return invalidatePlan('选区或指令已变，请重新预览。');
  if (job) {
    const indices = [
      ...new Set([
        ...(visible.length ? [active] : []),
        ...chosen,
        ...($('compare').open ? pairIndices : []),
        ...(targets?.indices || []),
      ]),
    ];
    if (!indices.every(validFrame)) return invalidatePlan('照片范围已变，请重新选择。');
    $('execute').disabled = true;
    text('execute', ['核对中…', 'Checking…', '確認中…'][$('planLanguage').selectedIndex]);
    const check = { controller: new AbortController() };
    planCheck = check;
    check.timeout = setTimeout(() => {
      if (planCheck === check) cancelPlanCheck(true);
    }, 15000);
    renderPlanCheck();
    $('planChecking').hidden = false;
    let verified;
    try {
      verified = await api('verifyPlan', { indices, itemOrder: job.itemOrder, task: job.task }, check.controller.signal);
      if (planCheck !== check) return;
    } catch {
      if (request === epoch) invalidatePlan('未能核对项目。没有执行操作，请重新预览。');
      return;
    } finally {
      endPlanCheck(check);
    }
    if (request !== epoch || !$('copilot').open) return;
    if (running) return invalidatePlan('检测已开始，请等检测结束后重新预览。');
    if (state !== snapshot()) return invalidatePlan('选区或指令已变，请重新预览。');
    if (verified?.current !== true)
      return invalidatePlan('项目已在其他窗口更改。刷新项目后，请核对选区并重新预览。', true);
  }
  $('copilot').close();
  stopVoice();
  await apply();
}

$('reloadPlan').onclick = () =>
  safe(async () => {
    if (!job || saving || running || $('reloadPlan').disabled) return;
    if ($('compare').open || job.rows.some((r, i) => editDrafts.has(draftKey(i)))) {
      text('answer', '请先退出比片并处理未应用的调整，再从项目列表重新打开。');
      return;
    }
    const id = job.id,
      ticket = epoch;
    $('reloadPlan').disabled = true;
    try {
      const next = await api('open', { id });
      if (ticket !== epoch || job?.id !== id || !$('copilot').open) return;
      if (next.missing?.length || next.itemOrder !== job.itemOrder) {
        text('answer', '原片清单已变，请从项目列表重新打开并核对照片。');
        return;
      }
      const group = /^group:(\d+)$/.exec(filter);
      if (group && !next.groups?.[Number(group[1])]) filter = 'all';
      job = next;
      actionHistory = [];
      update();
      text('actionScope', '当前选中 ' + chosen.size + ' 张');
      invalidatePlan('已刷新项目。请核对选区，再预览原指令。');
    } finally {
      $('reloadPlan').disabled = false;
    }
  });

// Ask for scope only on complete local commands. Filling in the missing subject
// must not discard a condition, negation, filename, or another operation.
// Keep what the recognizer heard in the text field. Normalize only complete,
// bounded expressions; never infer an unknown unit or file format from a keyword.
function spokenPrompt(raw) {
  const cmd = raw
    .normalize('NFKC')
    .trim()
    .replace(/[。.!！?？]$/, '')
    .trim();
  // Convert counters only inside a complete correction. A missing unit,
  // another clause or a conflicting previous count still needs a human.
  if (/^不是[零一二三四五六七八九十两兩\d]+[张張章][,， ]*是[零一二三四五六七八九十两兩\d]+[张張章]$/.test(cmd))
    return cmd.replace(/[張章]/g, '张').replace(/兩/g, '两');
  if (/^[一二三四五六七八九十\d]+枚[、, ]*じゃなくて[、, ]*[一二三四五六七八九十\d]+枚[、, ]*にして$/.test(cmd))
    return cmd.replace(/[、, ]/g, '');
  const amount = cmd.match(
    /^((?:把(?:当前|选中)照片)?(?:调亮|提亮|调暗|压暗))([零一二三])点([零一二三四五六七八九]{1,2})档$/,
  );
  if (amount) {
    const number = (token) => [...token].map((c) => '零一二三四五六七八九'.indexOf(c)).join('');
    return amount[1] + number(amount[2]) + '.' + number(amount[3]) + '档';
  }
  if (/^(?:この写真を|選択した写真を)?温かく(?:して)?$/.test(cmd))
    return cmd.replace('温かく', '暖かく');
  if (/^show (?:over|under)[ -]exposure$/i.test(cmd)) return cmd.replace(/[ -]exposure$/i, 'exposure');
  if (/^まだ書き出さずに[、,]\s*不足を確認して$/.test(cmd)) return 'まだ書き出さずに不足を確認して';
  if (/^縦の4対5で[、,]\s*プレビューして$/.test(cmd)) return '縦の4対5でプレビューして';
  if (/^私の選び方を[、,]\s*どう記憶している$/.test(cmd)) return '私の選び方をどう記憶している';
  if (/^この写真を[、,]?\s*半段[、,]?\s*明るくして(?:見|み)せて$/.test(cmd))
    return 'この写真を半段明るくして見せて';
  if (/^左の写真を(?:進める|勧める)理由は何$/.test(cmd)) return '左の写真を勧める理由は何';
  if (/^0?\.\d{1,2}\s+(?:暗く|明るく)(?:して)?$/.test(cmd)) return cmd.replace(/\s+/, '');
  if (/^確認用の写真だけに[、,]?\s*(?:透かし|スカシ|すかし)を入れて$/.test(cmd))
    return '確認用の写真だけに透かしを入れて';
  if (/^再撮影の通知を[、,]?\s*(?:5|五)分後にして$/.test(cmd)) return '再撮影の通知を5分後にして';
  if (cmd === '预览数版四比五') return '预览竖版四比五';
  if (cmd === '给预览板加水印') return '给预览版加水印';
  if (/^用\s*jpe?g\s*导出选中项$/i.test(cmd)) return '用JPEG导出选中项';
  return cmd;
}

// An acoustic near-match must never choose an output format, crop dimension,
// edit scope or filter on its own. Keep the transcript until the operator chooses.
function speechRepair(raw) {
  if (!job || !voiceDraft || $('compare').open || raw.length > 360) return null;
  const s = raw.replace(/[、,]$/, '').trim();
  const offer = (question, command, cancel) => ({
    question,
    options: [
      { label: command, command },
      { label: cancel, command: null },
    ],
  });
  if (
    /^用\s*[a-z]{2,12}\s*导出选中项$/i.test(s) &&
    !/jpe?g|png|tiff?|heic|dng|raw|avif|webp|bmp|psd|pdf/i.test(s)
  )
    return offer('格式未听清。请选择要预览的操作，尚未导出。', '用 JPEG 导出选中项', '放弃本句');
  if (/^選択した写真を[ァ-ヶー]{1,5}ペッ?[クグ]で書き出して$/.test(s))
    return offer(
      '形式を確認してください。まだ書き出していません。',
      '選択した写真をJPEGで書き出して',
      '取り消す',
    );
  const side = s.match(/^上辺を([1-9]\d{2,4})ピクセルにして$/);
  if (side) return offer('長辺の指定ですか？', '長辺を' + side[1] + 'ピクセルにして', '取り消す');
  if (/^(?:完職|間食|感触)に(?:して)?$/.test(s))
    return offer('色温度を変更しますか？', '寒色に', '取り消す');
  if (/^知看(?:已)?精选$/.test(s)) return offer('要打开精选筛选吗？', '只看精选', '放弃本句');
  if (/^只看国曝$/.test(s)) return offer('要查看过曝照片吗？', '只看过曝', '放弃本句');
  // A clear command followed by an ambiguous substitution is never
  // auto-trimmed. The previous plan stays disabled until a new choice.
  if (/^verify delivery instead$/i.test(s))
    return offer('Open the delivery check instead? Nothing will be sent.', 'Verify delivery', 'Discard');
  if (/^show pics$/i.test(s)) return offer('Filter by picks?', 'Show picks', 'Discard');
  if (/^show on tagged$/i.test(s)) return offer('Show untagged photos?', 'Show untagged', 'Discard');
  return null;
}

function verifySpokenExposure(s) {
  if (/^(?:把(?:选中|当前)照片|这张)?(?:调亮|提亮|调暗|压暗)(?:\s*\d+(?:\.\d+)?\s*(?:档|ev)?)?$/.test(s))
    return;
  if (
    /^(?:brighten|darken)(?: the (?:current photo|selected photos))?(?: (?:by )?\d+(?:\.\d+)?(?: ev)?)?$/.test(
      s,
    )
  )
    return;
  if (/^(?:この写真を|選択した写真を)?(?:\d+(?:\.\d+)?段?)?(?:明るく|暗く)(?:して)?$/.test(s)) return;
  if (/明るく|暗く/.test(s)) throw Error('露光量を確認してください。例「0.5段明るくして」');
  if (/brighten|darken/.test(s))
    throw Error('Please specify the exposure, for example “brighten by 0.5 EV”.');
  throw Error('曝光量未听清。请重说或输入具体数值，例如“调亮 0.5 档”。');
}

function verifySpokenOutput(s) {
  if (
    /^(?:导出|输出)\s*(?:选中(?:项|照片)|两套尺寸|两种尺寸|2套尺寸|\d+\s*(?:px)?(?:\s*(?:和|、|,)\s*\d+\s*(?:px)?)?)?$/.test(
      s,
    )
  )
    return;
  if (/^export(?: (?:selected photos|two sizes|\d+(?: ?px)?(?: and \d+(?: ?px)?)?))?$/.test(s)) return;
  if (/^(?:2サイズで|選択した写真を)?書き出(?:し|して|す)$/.test(s)) return;
  if (s.includes('書き出'))
    throw Error('形式またはサイズを確認してください。書き出しは行っていません。');
  if (s.includes('export'))
    throw Error('Check the format or size and try again. No files were exported.');
  throw Error('输出格式或尺寸未听清。请重说，例如“用 JPEG 导出选中项”。');
}

function editScopeQuestion(raw) {
  if (!job || chosen.size < 2 || !chosen.has(active) || $('compare').open || raw.length > 360)
    return null;
  const s = raw
    .normalize('NFKC')
    .trim()
    .toLowerCase()
    .replace(/[。.!！?？]$/, '')
    .trim();
  const zh =
    /^(?:(?:调亮|提亮|调暗|压暗)(?:\s*\d+(?:\.\d+)?\s*(?:档|ev)?)?|暖一点|冷一点|暖调|冷调|转?黑白)$/.test(
      s,
    );
  const en = s.match(
    /^(?:(brighten|darken|warm up)( (?:by )?\d+(?:\.\d+)?(?: ev)?)?|(?:make )?(monochrome|warmer|cooler|black and white))$/,
  );
  const ja =
    /^(?:(?:\d+(?:\.\d+)?段?)?(?:明るく|暗く)(?:して)?|(?:暖かく|寒色に)(?:して)?|白黒(?:にする)?)$/.test(
      s,
    );
  if (!zh && !en && !ja) return null;
  const subjects = zh
    ? ['把当前照片', '把选中照片']
    : ja
      ? ['この写真を', '選択した写真を']
      : ['the current photo', 'the selected photos'];
  const n = chosen.size;
  const labels = zh
    ? ['仅当前照片', '选中的 ' + n + ' 张']
    : ja
      ? ['現在の写真のみ', '選択した ' + n + ' 枚']
      : ['Current photo', 'All ' + n + ' selected'];
  return {
    question: zh
      ? '要调整哪几张照片？'
      : ja
        ? 'どの写真を調整しますか？'
        : 'Which photos should be adjusted?',
    options: subjects.map((subject, i) => ({
      label: labels[i],
      command: en
        ? en[3]
          ? 'make ' + subject + ' ' + en[3]
          : en[1] + ' ' + subject + (en[2] || '')
        : subject + s,
    })),
  };
}

function outputTargets() {
  if (!chosen.size || !chosen.has(active) || !visible.includes(active))
    throw Error('请先选择参考照片。');
  return frameTargets(
    [...chosen],
    [
      '输出范围 · 仅选中照片，保留原片',
      'Export selection only · Originals preserved',
      '選択した写真のみを書き出し · 元画像は保持',
    ],
  );
}

function twoSizePlan(s) {
  const zh = s.match(
    /^(暖|冷)一点[、, ]*(?:再)?导出\s*(?:两套尺寸|(\d+)\s*(?:px)?\s*(?:和|、|,)\s*(\d+)\s*(?:px)?)$/,
  );
  const en = s.match(
    /^(?:make (?:the )?selected (?:photos )?)?(warmer|cooler)[ ,]+(?:and )?export (?:two sizes|(\d+)(?: ?px)? and (\d+)(?: ?px)?)$/,
  );
  const ja = s.match(/^(暖かく|寒色に)して[、, ]?(?:2サイズ|(\d+)(?:px)?と(\d+)(?:px)?)で書き出す$/);
  const pair = zh || en || ja;
  if (!pair) return null;
  const temperature = ['暖', 'warmer', '暖かく'].includes(pair[1]) ? 15 : -15;
  const sizes = pair[2] ? pair.slice(2).map(Number) : [2048, 4096];
  if (sizes[0] === sizes[1] || sizes.some((n) => n < 64 || n > 65535))
    throw Error('请给出两个不同的长边尺寸，每个尺寸在 64 到 65535 px 之间。');
  const targets = outputTargets(),
    n = targets.indices.length;
  const values = (temperature > 0 ? '+' : '') + temperature + ' → ' + sizes.join(' + ') + ' px';
  return [
    [
      n + ' 张 · 冷暖设为 ' + values + ' · 分两步确认',
      n + (n === 1 ? ' photo' : ' photos') + ' · Temperature ' + values + ' · Confirm each step',
      n + ' 枚 · 色温度 ' + values + ' · 各段階で確認',
    ],
    () => openSync(sizes, false, temperature),
    targets,
  ];
}

function showClarification(clarification, request, state) {
  text('answer', clarification.question);
  const choices = $('countChoices');
  for (const option of clarification.options) {
    choices.append(
      button(option.label, async () => {
        if (request !== epoch || state !== snapshot()) {
          interrupt();
          text('answer', '项目或选区已变，请重新预览。');
          return;
        }
        if (option.command === null)
          return voiceToKeyboard('已放弃这句语音，原来的文字仍可编辑。');
        $('promptText').value = option.command;
        await interpret();
        if (!$('execute').disabled) $('interpret').focus();
      }),
    );
  }
  choices.hidden = false;
  choices.firstElementChild.focus();
  choices.scrollIntoView({ block: 'nearest' });
}

const stepOwner=Array.from(crypto.getRandomValues(new Uint8Array(16)),x=>x.toString(16).padStart(2,'0')).join('');
function resetSteps() {
  $('stepAccept').hidden=true;
  $('stepChoices').replaceChildren();
  $('stepAccept').disabled=true;
  $('stepAccept').onclick=null;
  text('stepStatus','');
}
(() => {
  const area=$('stepChoices'),accept=$('stepAccept'),desk=$('compoundDesk');
  const describe=s=>{
    if(s.field==='exposure')return '曝光 '+(s.before??0)+' → '+s.after+' EV';
    const names={keep:'保留',maybe:'待定',cull:'淘汰'};
    return (names[s.before]||'未标记')+' → '+names[s.after];
  };
  function identity(s){
    return (s.position?'第 '+s.position+' 张 · ':'')+job.rows[s.i].name;
  }
  const status=s=>text('stepStatus',s);
  const activeNow=(request,bound)=>request===epoch && desk.open && $('copilot').open && snapshot()===bound;
  const blocked=()=>{resetSteps();status('视口、指令或项目已变化，请重新预览。');};
  function prepare() {
    if(!job||job.task||saving||running||$('compare').open||!visible.length)
      throw Error('请先结束当前操作，在图库选择照片。');
    if (voiceSession?.processor&&!voiceSession.paused) pauseInput(voiceSession,true);
    else interrupt();
    text('answer','');
    return {owner:stepOwner,itemOrder:job.itemOrder};
  }
  async function perform(verb,data,steps,request,bound) {
    if(!activeNow(request,bound))return blocked();
    if (steps.some(s=>s.field==='exposure' && editDrafts.has(draftKey(s.i)))) {
      status('目标有未保存调色，请先处理草稿。');return;
    }
    if(saving||running)return;
    resetSteps();
    status('正在核对照片和项目版本…');
    try {
      await mutate(verb,{...data,confirm:true});
      if(!$('copilot').open||request!==epoch)return;
      $('execute').disabled=true;
      status(verb==='stepsUndo'?'本组已撤销，保留后续独立修改。':'已应用 '+steps.length+' 步。可在本窗口记录中撤销。');
    } catch(e) {
      if(request===epoch)status(e.message);
    }
  }
  $('splitCommand').onclick=()=>safe(async()=>{
    const origin=voiceDraft?'localVoice':'keyboard',prompt=$('promptText').value;
    const data={...prepare(),prompt,visible:[...visible],active,origin};
    const request=epoch,bound=snapshot();
    status('正在本机逐步核对…');
    let result;
    try{ result=await api('stepsPreview',data); }
    catch(error){if(request===epoch) status(error.message);return;}
    if(request!==epoch)return;
    if(!activeNow(request,bound))return blocked();
    const picks=new Set();
    const count=result.steps.filter(s=>s.field!=='guard'&&s.before!==s.after).length;
    const refresh=()=>{
      accept.disabled=picks.size===0;
      accept.hidden=!count;
      status(!count?'当前照片已符合要求，无需改动。':
        (origin==='localVoice'?'语音':'键盘')+' · 已选 '+picks.size+' / '+count+' 步 · 仅应用勾选项');
    };
    result.steps.forEach((s,k)=>{
      if(s.field==='guard') {
        area.append(node('p',(k+1)+' · '+(s.i!=null?identity(s)+' · ':'')+s.label,'stepGuard'));
        return;
      }
      const line=node('label',null,'pcCheck'), check=node('input');
      check.type='checkbox';
      check.disabled=s.before===s.after;
      check.onchange=()=>{
        if(check.checked)picks.add(k);else picks.delete(k);
        refresh();
      };
      const title=node('span',identity(s));
      title.append(node('strong',describe(s)+(check.disabled?' · 无变化':'')));
      line.append(node('span',String(k+1),'stepNumber'),title,check);
      area.append(line);
    });
    refresh();
    accept.onclick=()=>safe(()=>perform('stepsApply',{...data,stamp:result.stamp,accept:[...picks]},
      [...picks].map(k=>result.steps[k]),request,bound));
  });
  $('stepHistory').onclick=()=>safe(async()=>{
    const data=prepare(), request=epoch,bound=snapshot();
    const result=await api('stepsHistory',data);
    if(!activeNow(request,bound))return;
    for(const log of result.entries) {
      const row=node('div',null,'pcPanel'), from=log.origin==='localVoice'?'语音':'键盘';
      row.append(node('strong',from+' · 修订 '+log.revision+(log.undone?' · 已撤销':'')));
      log.changes.forEach(s=>row.append(node('p',identity(s)+' · '+describe(s))));
      if(log.blocked && !log.undone){
        const conflict=log.blocked;
        const source={manual:'后续判片',edit:'后续编辑',keyboard:'键盘操作',localVoice:'语音操作',dark:'暗场保护'};
        row.append(node('p',source[conflict.origin]+(conflict.revision?' · 修订 '+conflict.revision:'')+
          ' · '+job.rows[conflict.i].name+' 的'+(conflict.field==='manual'?'判片':'曝光')+'已受保护。整组不可撤销。','stepGuard'));
      }else if(!log.undone)row.append(button('仅撤销这组',()=>perform('stepsUndo',
        {...data,receipt:log.id},log.changes,request,bound)));
      area.append(row);
    }
    status(result.entries.length?'仅显示本窗口提交的分步记录。':'本窗口没有可用记录。');
  });
  desk.addEventListener('toggle',()=>{if(!desk.open)resetSteps();});
})();
