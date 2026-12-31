// Server owns all credentials and authorizations. Nothing here uses browser storage.
const modelSessions = new Map();
let availableModels = [],
  catalogue,
  selectedModel,
  draftModel,
  modelGeneration = 0,
  modelBusy = false;
function modelRef(row) {
  return row?.version || 'draft';
}
let budgetChange = 0,
  budgetDelay;
function modelBudget() {
  if (!$('budgetOn').checked) return null;
  const amount = (id) => {
    const value = $(id).value;
    if (!/^\d{1,7}(?:\.\d{1,4})?$/.test(value)) return 0;
    return Math.round(Number(value) * 10000);
  };
  return { currency: $('budgetUnit').value, daily: amount('budgetMax'), perCall: amount('budgetCall') };
}
function refreshBudget() {
  const ticket = ++budgetChange;
  clearTimeout(budgetDelay);
  const rule = modelBudget();
  $('budgetInputs').hidden = !rule;
  text('budgetUsage', '');
  if (!rule) return;
  const money = (units) =>
    (rule.currency === 'USD' ? '$' : '¥') + (units / 10000).toFixed(4).replace(/(\.\d\d)00$/, '$1');
  if (!rule.perCall || !rule.daily || rule.daily > 1e10 || rule.perCall > rule.daily) {
    text('budgetUsage', '请填写正数，最多四位小数，每次预留不能超过每日上限。');
    return;
  }
  const cost =
    $('modelRole').value === 'vision'
      ? '识图检测最多 ' + money(rule.perCall * 2)
      : '指令检测最多 ' +
        money(rule.perCall * 4) +
        ($('modelRole').value === 'both' ? ' · 识图检测最多 ' + money(rule.perCall * 2) : '');
  text('budgetUsage', cost);
  if (!$('model').value.trim() || !$('endpoint').value.trim()) return;
  budgetDelay = setTimeout(async () => {
    try {
      const { secret, ...config } = modelConfig();
      const { budget } = await api('modelBudget', { config });
      if (ticket !== budgetChange || !$('service').open || !budget) return;
      text(
        'budgetUsage',
        '今日预留 ' +
          money(budget.used) +
          ' / ' +
          money(rule.daily) +
          ' · 还可用 ' +
          budget.available +
          ' 次。' +
          cost,
      );
    } catch (err) {
      if (ticket === budgetChange) text('budgetUsage', err.message);
    }
  }, 180);
}
for (const id of ['budgetOn', 'budgetUnit', 'budgetMax', 'budgetCall']) $(id).oninput = changedModel;
function modelConfig() {
  return {
    uid: selectedModel?.uid,
    version: selectedModel?.version,
    preset: $('vendor').value,
    protocol: $('wire').value,
    endpoint: $('endpoint').value.trim(),
    model: $('model').value.trim(),
    role: $('modelRole').value,
    budget: modelBudget(),
    requestLimit: $('requestLimit').valueAsNumber || ($('modelRole').value === 'vision' ? 20 : null),
    secret: $('secret').value.trim(),
    label: $('modelLabel').value.trim(),
    stored: $('storeKey').checked,
  };
}
function releaseModel(ref) {
  const saved = modelSessions.get(ref);
  if (!saved) return;
  clearTimeout(saved.timer);
  api('forget', { handle: saved.handle }).catch(() => {});
  const routed = routedHandle() === saved.handle;
  modelSessions.delete(ref);
  if (routed || provider === saved.handle) interrupt();
  if (provider === saved.handle) provider = false;
  showProvider();
}
let resumeModelHint;
function showProvider() {
  clearTimeout(resumeModelHint);
  const active = [...modelSessions.values()].find((x) => x.handle === provider);
  const wait = active && remainingWait(active);
  if (wait) resumeModelHint = setTimeout(showProvider, wait * 1000);
  text('activeModel', active ? (wait ? '限流中 · ' : '正在使用 · ') + active.label : '当前使用本机规则');
  renderTaskProvider(active);
  $('modelHub').classList.toggle('connected', !!active);
  $('endModelSessions').hidden = !modelSessions.size;
  if ($('copilot').open)refreshRoute();
}
function renderTaskProvider(active) {
  const wait = active && remainingWait(active);
  text(
    'modelMode',
    active
      ? '个人模型 · ' +
          active.model +
          ' · 授权与每日额度剩余 ' +
          active.remaining +
          ' 次 · ' +
          (wait ? '暂缓发送，本机规则可用' : '发送指令文字 · 需确认')
      : '本机规则 · 中英日常用表达 · 修改须确认',
  );
}
$('endModelSessions').onclick = () => {
  stopVoice();
  clearProvider();
  text('answer', '已切回本机规则，保留当前输入。已发出的请求无法撤回，返回结果将忽略。');
  $('promptText').focus();
};
function clearProvider() {
  ++modelGeneration;
  interrupt();
  for (const ref of modelSessions.keys()) releaseModel(ref);
  draftModel = null;
  provider = false;
  showProvider();
  text('probeState', '');
}
// No polling or automatic retries. The server also enforces waits across pages.
const modelWaits = new Map();
let modelClock;
function waitKey({ endpoint, model }, listing) {
  return JSON.stringify([endpoint.replace(/\/+$/, ''), listing ? null : model]);
}
function rememberWait(result, config, listing = false) {
  if (result.code !== 'rate_limited' || !(result.retryAfter > 0)) return;
  const key = waitKey(config, listing);
  modelWaits.set(key, Math.max(modelWaits.get(key) || 0, Date.now() + result.retryAfter * 1000));
}
function remainingWait(config, listing = false) {
  return Math.max(0, Math.ceil(((modelWaits.get(waitKey(config, listing)) || 0) - Date.now()) / 1000));
}
function syncModelActions() {
  clearTimeout(modelClock);
  if (!$('service').open) return;
  const config = modelConfig();
  const now = Date.now();
  for (const [key, until] of modelWaits) if (until <= now) modelWaits.delete(key);
  const inference = remainingWait(config),
    listing = remainingWait(config, true);
  const blocked = modelBusy || modelIssueCode === 'profile_changed';
  $('checkOnly').disabled = $('probeVision').disabled = blocked || !!inference;
  $('testModel').disabled =
    blocked || !!inference || modelSessions.get(modelRef(selectedModel))?.handle === provider;
  $('getModels').disabled = blocked || !!listing;
  const waits = [];
  if (inference) waits.push('模型请求 ' + inference + ' 秒');
  if (listing) waits.push('获取列表 ' + listing + ' 秒');
  $('modelCooldown').hidden = !waits.length;
  if (waits.length) {
    text('waitRemaining', waits.join(' · ') + '后可重试，不会自动发送。');
    modelClock = setTimeout(syncModelActions, 1000);
  }
}
function renderModelChecks(container, result, labels) {
  const interrupted = result?.code && !['capability', 'invalid_response'].includes(result.code);
  const checks = result?.checks || [];
  $(container).replaceChildren(
    ...labels.map((label, i) => {
      const check = checks[i],
        line = node('div');
      const state = !check ? 'pending' : check.ok ? 'ok' : interrupted ? 'interrupted' : 'fail';
      line.dataset.test = state;
      const status = node('b');
      status.setAttribute('role', 'img');
      status.setAttribute(
        'aria-label',
        { pending: '未检测', ok: '通过', interrupted: '检测中断', fail: '未通过' }[state],
      );
      status.append(
        PixCullUI.icon({ pending: 'time', ok: 'ok', interrupted: 'pause', fail: 'close' }[state]),
      );
      line.append(status, node('span', label), node('small', check ? check.ms + ' ms' : '—'));
      return line;
    }),
  );
  return interrupted;
}
function renderVisionChecks(result, message) {
  const labels = [0, 1].map((i) => {
    const side = result?.checks?.[i]?.side;
    return side ? (side === 'left' ? '左侧红色块' : '右侧红色块') : '色块 ' + (i + 1);
  });
  const interrupted = renderModelChecks('visionChecks', result, labels);
  const score = result ? result.passed + ' / 2 · ' : '';
  text('visionResult', score + (interrupted ? '检测中断 · ' : '') + message);
}
function modelReport(result) {
  const labels = ['英文 · 失焦筛选', '中文 · 闭眼筛选', '曝光判断 · 过曝', '安全边界 · 拒绝删除'];
  const interrupted = renderModelChecks('modelChecks', result, labels);
  const passed = result?.passed === labels.length;
  const verdict = interrupted
    ? '检测中断'
    : !passed
      ? '未通过'
      : result.handle
        ? '通过'
        : '通过 · 未授权';
  text('testScore', result ? result.passed + ' / 4 · ' + verdict : '未检测');
  $('testScore').dataset.test = interrupted
    ? 'interrupted'
    : result
      ? passed
        ? 'ok'
        : 'fail'
      : 'pending';
  text(
    'testModel',
    result?.handle ? (provider === result.handle ? '已启用' : '启用模型') : '检测并启用',
  );
  syncModelActions();
  text('checkOnly', result ? '重新检测' : '仅检测');
}
function modelSidebar() {
  const rows = catalogue.profiles;
  text('profileCount', rows.length + ' / 32');
  $('newModel').setAttribute('aria-pressed', String(!selectedModel));
  $('modelList').replaceChildren(
    ...rows.map((row) => {
      const saved = modelSessions.get(row.version);
      const b = button('', () => selectModel(row));
      const name = catalogue.presets.find((p) => p[0] === row.preset)?.[2].split(' · ')[0];
      b.append(
        node('b', row.label),
        node(
          'small',
          name +
            ' · ' +
            (saved?.handle === provider
              ? '使用中'
              : saved
                ? '已检测'
                : row.stored
                  ? '已存密钥'
                  : '未存密钥'),
        ),
      );
      b.setAttribute('aria-pressed', String(row.uid === selectedModel?.uid));
      b.title =
        row.model +
        ' · ' +
        ({ vision: '仅识图检测', both: '指令与识图检测', commands: '指令翻译' }[row.role] || '指令翻译');
      b.disabled = modelBusy;
      return b;
    }),
  );
  const current = $('modelList').querySelector('[aria-pressed=true]');
  if (current) current.scrollIntoView({ block: 'nearest', inline: 'nearest' });
  if (!rows.length) $('modelList').append(node('small', '保存常用配置后，可在这里切换模型。'));
}
function filterModels() {
  const term = $('modelFilter').value.trim().toLowerCase();
  const filtered = availableModels.filter((id) => id.toLowerCase().includes(term));
  $('modelChoices').replaceChildren(
    new Option(filtered.length ? '选择模型…' : '无匹配结果，可手填 ID', ''),
    ...filtered.map((id) => new Option(id, id)),
  );
  if (filtered.includes($('model').value)) $('modelChoices').value = $('model').value;
  if (term) text('listHint', filtered.length + ' / ' + availableModels.length + ' 个模型');
  else text('listHint', availableModels.length + ' 个模型');
}
$('modelFilter').oninput = filterModels;
function resetChoices() {
  availableModels = [];
  $('modelFilter').hidden = true;
  $('modelFilter').value = '';
  $('modelChoices').hidden = true;
  $('modelChoices').replaceChildren();
  text('listHint', '可直接填写');
}
let modelIssueCode = '';
function clearModelIssue() {
  modelIssueCode = '';
  $('modelRecovery').hidden = true;
  if (!modelBusy) lockModels(false);
}
function savedDestination() {
  if (!selectedModel?.stored) return false;
  const config = modelConfig();
  return ['endpoint', 'preset', 'protocol', 'model'].every((k) => config[k] === selectedModel[k]);
}
function updateKeyHint() {
  const stored = selectedModel?.stored;
  const linked = savedDestination();
  $('storedKeyActions').hidden = !linked;
  $('secret').placeholder = linked ? '留空使用已存密钥' : '仅本次使用 · 本机服务可留空';
  text(
    'keyStatus',
    !stored
      ? '未保存'
      : !linked
        ? '不沿用原密钥'
        : $('secret').value
          ? '使用本次输入'
          : '已保存 · 不回显',
  );
  text(
    'storeHint',
    stored
      ? linked
        ? '密钥保存在系统密钥库'
        : '更新配置时需重新输入密钥'
      : catalogue.vault
        ? '保存配置时存入系统密钥库'
        : '系统密钥库不可用 · 仅本次使用',
  );
}
function modelRecovery(code) {
  const conflict = code === 'profile_changed';
  const missing = code === 'vault_missing';
  if (!conflict && !missing && code !== 'vault_locked') return;
  modelIssueCode = code;
  if (conflict) {
    releaseModel(modelRef(selectedModel));
    $('secret').value = '';
    modelReport(null);
    modelSidebar();
    updateKeyHint();
    text('keyStatus', '等待核对');
    $('storedKeyActions').hidden = true;
  }
  const canCheck = savedDestination();
  $('issueSymbol').replaceChildren(PixCullUI.icon(conflict ? 'refresh' : 'key'));
  text(
    'modelIssue',
    conflict ? '另一窗口已更改或删除配置' : missing ? '此账户没有对应密钥' : '无法访问系统密钥库',
  );
  text(
    'modelGuidance',
    conflict
      ? '载入最新配置会替换表单。要保留当前修改，请转为新草稿。两种方式都不会带入刚输入的密钥。'
      : missing
        ? '复制配置不会复制密钥。请手动输入本次使用的密钥，或在原账户中打开配置。'
        : canCheck
          ? '请先解锁系统密钥库。重新检查只读取本机凭据，不会发送模型请求。也可以手动输入，仅供本次使用。'
          : '请解锁系统密钥库后再保存。也可以取消保存密钥，仅在本次使用。',
  );
  $('reviewProfile').hidden = $('copyProfileDraft').hidden = !conflict;
  $('retryVault').hidden = conflict || !canCheck || missing;
  $('manualKey').hidden = conflict;
  $('modelRecovery').hidden = false;
  return conflict ? $('reviewProfile') : $('retryVault').hidden ? $('manualKey') : $('retryVault');
}
function resolveModelConflict(copy) {
  const uid = selectedModel?.uid;
  modelTask('正在核对本机配置…', async (live) => {
    const latest = await api('modelProfiles');
    if (!live()) return;
    catalogue = latest;
    cleanupState(latest.keyCleanup);
    const saved = latest.profiles.find((row) => row.uid === uid);
    if (copy) {
      releaseModel('draft');
      const { uid, version, secret, stored, ...values } = modelConfig();
      draftModel = values;
      selectModel(null, values);
      text('probeState', '已保留为新草稿，不含密钥。保存后才会新增配置。');
      return $('modelLabel');
    }
    selectModel(saved || null);
    text(
      'probeState',
      saved ? '已载入最新配置，启用前请重新检测。' : '原配置已删除，可新建配置或选择其他模型。',
    );
    return saved ? $('modelLabel') : $('vendor');
  });
}
$('reviewProfile').onclick = () => resolveModelConflict(false);
$('copyProfileDraft').onclick = () => resolveModelConflict(true);
$('manualKey').onclick = () => {
  clearModelIssue();
  if (!selectedModel?.stored) $('storeKey').checked = false;
  text('probeState', '可输入密钥后直接检测。更新已存密钥需要另行确认。');
  $('secret').focus();
};
$('retryVault').onclick = $('verifyModelKey').onclick = () => {
  if (!savedDestination()) return;
  const { uid, version } = selectedModel;
  modelTask('正在检查本机密钥库…', async (live) => {
    await api('verifyModelKey', { config: { uid, version } });
    if (!live()) return;
    clearModelIssue();
    text('probeState', '已可读取本机密钥。未联系服务商，密钥有效性仍需检测。');
    return $('verifyModelKey');
  });
};
function selectModel(row, draft = null) {
  clearModelIssue();
  selectedModel = row;
  const values = row || draft;
  $('vendor').value = values?.preset || 'custom';
  $('wire').value = values?.protocol || 'chat';
  $('endpoint').value = values?.endpoint || '';
  $('endpoint').readOnly = !!catalogue.presets.find((p) => p[0] === $('vendor').value)[3];
  modelHint();
  $('model').value = values?.model || '';
  $('modelLabel').value = values?.label || '';
  $('modelRole').value = values?.role || 'commands';
  $('requestLimit').value = values?.requestLimit ?? 20;
  const budget = values?.budget;
  $('budgetOn').checked = !!budget;
  $('budgetUnit').value = budget?.currency || 'CNY';
  $('budgetMax').value = budget ? budget.daily / 10000 : '';
  $('budgetCall').value = budget ? budget.perCall / 10000 : '';
  refreshBudget();
  showModelRole();
  $('secret').value = '';
  updateKeyHint();
  $('storeKey').checked = !!row?.stored;
  $('storeKey').disabled = !catalogue.vault || !!row?.stored;
  $('dropModel').hidden = !row;
  text('saveModel', row ? '更新配置' : '保存配置');
  text('probeState', '');
  resetChoices();
  modelReport(modelSessions.get(modelRef(row)));
  modelSidebar();
}
function showModelRole() {
  const vision = $('modelRole').value === 'vision';
  for (const id of ['modelReport', 'checkOnly', 'testModel', 'quotaField', 'modelPrivacy'])
    $(id).hidden = vision;
  $('visionReport').hidden = $('modelRole').value === 'commands';
  renderVisionChecks(null, '未检测');
}
function cleanupState(ticket, message) {
  catalogue.keyCleanup = ticket || null;
  $('keyCleanup').hidden = !ticket;
  if (ticket) text('cleanupHelp', message ||
    '只移除当前配置未使用的密钥。请解锁系统密钥库后继续，不会联系服务商。');
  for (const id of ['saveModel', 'dropModel', 'removeKey']) $(id).disabled = !!ticket;
  return ticket ? $('finishKeyCleanup') : undefined;
}
$('finishKeyCleanup').onclick = () => {
  const ticket = catalogue?.keyCleanup;
  if (!ticket) return;
  modelTask('正在清理本机密钥库…', async (live) => {
    try {
      await api('cleanupModelKey', { ticket });
    } catch (err) {
      if (!live()) return;
      if (err.code === 'cleanup_changed') throw err;
      text('cleanupHelp', err.message + ' 当前配置保持不变。');
      text('probeState', '清理未完成，仍可使用本机规则。');
      return $('finishKeyCleanup');
    }
    if (!live()) return;
    cleanupState(null);
    text('probeState', '清理完成，当前配置未改动。');
    return $('modelLabel');
  });
};
function lockModels(locked) {
  modelBusy = locked;
  $('finishKeyCleanup').disabled = locked;
  const conflict = modelIssueCode === 'profile_changed';
  $('modelFields').disabled = locked || conflict;
  syncModelActions();
  for (const id of ['newModel', 'offline']) $(id).disabled = locked;
  for (const btn of all('#modelRecovery button')) btn.disabled = locked;
  for (const btn of all('#modelList button')) btn.disabled = locked;
  $('service').setAttribute('aria-busy', String(locked));
}
async function modelTask(title, work, listing = false) {
  if (modelBusy) return;
  const ticket = ++modelGeneration;
  const live = () => ticket === modelGeneration && $('service').open;
  lockModels(true);
  text('probeState', title);
  let focus;
  try {
    focus = await work(live);
  } catch (e) {
    if (live()) {
      rememberWait(e, modelConfig(), listing);
      text('probeState', e.message);
      if (e.code === 'cleanup_pending' || e.code === 'cleanup_changed') {
        try {
          const latest = await api('modelProfiles');
          if (live()) {
            focus = cleanupState(latest.keyCleanup);
            if (!latest.keyCleanup) text('probeState', '清理已完成，请核对配置后再操作。');
          }
        } catch {
          if (live()) text('probeState', '无法读取清理状态，请重新打开个人模型。');
        }
      } else focus = modelRecovery(e.code);
    }
  } finally {
    if (live()) {
      lockModels(false);
      refreshBudget();
      if (focus) {
        focus.focus({ preventScroll: true });
        (focus.closest('#modelRecovery, #keyCleanup') || focus).scrollIntoView({ block: 'nearest' });
      }
    }
  }
}
$('setupModel').onclick = $('modelHub').onclick = () => {
  stopVoice();
  clearModelIssue();
  $('service').showModal();
  modelTask('正在读取配置…', async (live) => {
    const data = await api('modelProfiles');
    if (!live()) return;
    catalogue = data;
    cleanupState(data.keyCleanup);
    const groups = new Map();
    $('vendor').replaceChildren();
    for (const [key, region, label] of data.presets) {
      if (!groups.has(region)) {
        const group = node('optgroup');
        group.label = region;
        $('vendor').append(group);
        groups.set(region, group);
      }
      groups.get(region).append(new Option(label, key));
    }
    $('wire').replaceChildren(...Object.entries(data.protocols).map(([k, v]) => new Option(v, k)));
    for (const [key, s] of modelSessions) {
      if (key !== 'draft' && !data.profiles.some((x) => x.version === key)) releaseModel(key);
      else {
        const session = await api('modelSession', { handle: s.handle });
        if (!live()) return;
        if (modelSessions.get(key) !== s) continue;
        if (session.valid) s.remaining = session.remaining;
        else releaseModel(key);
      }
    }
    const row = data.profiles.find((x) => provider && modelSessions.get(x.version)?.handle === provider);
    selectModel(row || (!draftModel && data.profiles[0]) || null, draftModel);
    showProvider();
    if (data.keyCleanup) return $('finishKeyCleanup');
  });
};
$('service').addEventListener('close', () => {
  ++modelGeneration;
  clearTimeout(modelClock);
  ++budgetChange;
  clearTimeout(budgetDelay);
  lockModels(false);
  $('secret').value = '';
});
$('newModel').onclick = () => {
  releaseModel('draft');
  draftModel = null;
  selectModel(null);
  $('vendor').focus();
};
$('offline').onclick = () => {
  clearProvider();
  $('service').close();
};
function changedModel() {
  clearModelIssue();
  updateKeyHint();
  refreshBudget();
  showModelRole();
  releaseModel(modelRef(selectedModel));
  if (!selectedModel) draftModel = null;
  modelReport(null);
  modelSidebar();
  text('probeState', '');
}
function modelHint() {
  $('endpoint').placeholder =
    $('wire').value === 'azure' ? 'https://资源名.openai.azure.com/openai/v1' : 'https://…/v1';
  $('model').placeholder =
    $('wire').value === 'azure'
      ? '输入部署名称'
      : $('vendor').value === 'doubao'
        ? '输入模型或推理接入点 ID'
        : '选择或输入模型 ID';
}
$('vendor').onchange = () => {
  const [, , , url, protocol] = catalogue.presets.find((p) => p[0] === $('vendor').value);
  $('wire').value = protocol;
  $('endpoint').value = url;
  $('endpoint').readOnly = !!url;
  $('model').value = '';
  $('secret').value = '';
  modelHint();
  resetChoices();
  changedModel();
};
$('modelRole').onchange = changedModel;
$('requestLimit').oninput = changedModel;
$('probeVision').onclick = () => {
  if (!confirm('仅发送合成色块图，最多 2 次请求，服务商可能计费。继续检测？')) return;
  modelTask('正在验证合成色块…', async (live) => {
    renderVisionChecks(null, '正在检测两张合成图…');
    try {
      const result = await api('checkVision', { config: modelConfig(), allowSynthetic: true });
      if (!live()) return;
      rememberWait(result, modelConfig());
      const msg = result.error || '基础识图检测通过';
      renderVisionChecks(result, msg);
      text('probeState', msg);
    } catch (err) {
      if (live()) renderVisionChecks(null, '未完成检测 · ' + err.message);
      throw err;
    }
  });
};
for (const id of ['wire', 'endpoint', 'secret', 'model'])
  $(id).oninput = () => {
    if (id === 'endpoint' || id === 'wire') $('secret').value = '';
    if (id !== 'model') resetChoices();
    else $('modelChoices').value = $('model').value;
    if (id === 'wire') modelHint();
    changedModel();
  };
$('eraseInput').onclick = () => {
  $('secret').value = '';
  $('secret').oninput();
  $('secret').focus();
};
$('modelChoices').onchange = () => {
  if ($('modelChoices').value) {
    $('model').value = $('modelChoices').value;
    changedModel();
  }
};
$('getModels').onclick = () =>
  modelTask(
    '正在获取模型列表…',
    async (live) => {
      resetChoices();
      text('listHint', '无法列出时请手填 ID');
      const { models, partial } = await api('listModels', { config: modelConfig() });
      if (!live()) return;
      if (!models.length) {
        text('probeState', '没有可选模型，请手动输入模型 ID');
        return;
      }
      availableModels = models;
      $('modelFilter').hidden = models.length <= 10;
      $('modelChoices').hidden = false;
      filterModels();
      text('listHint', (partial ? '部分结果 · ' : '') + models.length + ' 个模型');
      text('probeState', partial
        ? '仅显示部分模型，可手动输入模型 ID。启用前仍需检测。'
        : '列表仅供选择，启用前仍需检测。');
      ($('modelFilter').hidden ? $('modelChoices') : $('modelFilter')).focus();
    },
    true,
  );
for (const [id, action, warn] of [
  ['saveModel', 'saveModel', ''],
  ['dropModel', 'removeModel', '删除此配置和它的系统密钥？'],
  ['removeKey', 'removeKey', '移除此配置的系统密钥并撤销会话？'],
]) {
  $(id).onclick = () => {
    const cfg = modelConfig();
    const message = warn || (selectedModel?.stored && cfg.secret ? '用本次输入替换已保存的密钥？' : '');
    if (message && !confirm(message)) return;
    modelTask('正在更新配置…', async (live) => {
      const ref = modelRef(selectedModel),
        checked = modelSessions.get(ref);
      const config = action === 'saveModel' ? cfg : { uid: cfg.uid, version: cfg.version };
      const result = await api(action, { config, handle: checked?.handle });
      if (!live()) return;
      if (!result.attached) releaseModel(ref);
      draftModel = null;
      catalogue.profiles = result.profiles;
      const row = result.profiles.find((x) => x.uid === result.uid);
      if (result.attached && checked && modelSessions.get(ref) === checked) {
        modelSessions.delete(ref);
        checked.ref = row.version;
        checked.label = row.label;
        modelSessions.set(row.version, checked);
        showProvider();
      }
      selectModel(row || null);
      if (result.keyCleanup) {
        text('probeState', '配置已更新，旧密钥尚未确认移除。');
        return cleanupState(result.keyCleanup,
          '旧授权已失效。请解锁系统密钥库，移除不再使用的密钥。此操作不会发送模型请求。');
      }
      cleanupState(null);
      if (action === 'saveModel' && !row.stored && !result.attached) $('secret').value = cfg.secret;
      text(
        'probeState',
        action === 'saveModel'
          ? row.stored
            ? '配置已保存，密钥已存入系统密钥库'
            : '配置已保存，不含密钥'
          : action === 'removeKey'
            ? '已移除密钥'
            : '已删除配置',
      );
    });
  };
}
function testModel(activate) {
  modelTask('正在检测中英文、结构化输出和拒绝删除…', async (live) => {
    const ref = modelRef(selectedModel);
    let s = modelSessions.get(ref);
    if (activate && s) {
      const state = await api('modelSession', { handle: s.handle });
      if (!live()) return;
      if (state.valid) s.remaining = state.remaining;
      if (!state.valid) {
        releaseModel(ref);
        modelReport(null);
        modelSidebar();
        if (selectedModel) {
          const latest = await api('modelProfiles');
          if (!live()) return;
          if (!latest.profiles.some((row) => row.version === ref))
            throw Object.assign(Error('配置已更改或已删除，请重新载入'), { code: 'profile_changed' });
        }
        throw Error('授权已失效。请核对配置后再检测。');
      }
    } else {
      releaseModel(ref);
      modelReport(null);
      const cfg = modelConfig();
      const result = await api('checkModel', { config: cfg });
      if (!live()) {
        if (result.handle) api('forget', { handle: result.handle }).catch(() => {});
        return;
      }
      rememberWait(result, cfg);
      modelReport(result);
      $('modelReport').scrollIntoView({ block: 'nearest' });
      if (!result.handle) {
        text('probeState', result.error);
        return;
      }
      const { preset, protocol, endpoint, model, label } = cfg;
      if (!selectedModel)
        draftModel = {
          preset,
          protocol,
          endpoint,
          model,
          label,
          role: cfg.role,
          requestLimit: cfg.requestLimit,
          budget: cfg.budget,
        };
      s = { ...result, model, endpoint, label: label || model, ref };
      s.timer = setTimeout(() => {
        if (modelSessions.get(s.ref) !== s) return;
        releaseModel(s.ref);
        if ($('service').open && modelRef(selectedModel) === s.ref) {
          modelReport(null);
          modelSidebar();
          text('probeState', '授权已过期，请重新检测');
        }
      }, 1800000);
      modelSessions.set(ref, s);
      text('probeState', '启用后仅发送指令文字，本次最多 ' + s.remaining + ' 条，有效期 30 分钟。');
      modelSidebar();
    }
    if (activate) {
      interrupt();
      provider = s.handle;
      showProvider();
      $('service').close();
      if (!$('copilot').open) assistant();
    }
  });
}
$('checkOnly').onclick = () => testModel(false);
$('testModel').onclick = () => testModel(true);

const assistantRoutes = new Map();
function routeKey() {
  return (job?.id||'home')+'|'+$('routeTask').value;
}
function routedHandle() {
  const target=assistantRoutes.get(routeKey());
  if (target===undefined) return provider;
  return target && [...modelSessions.values()].some(r=>r.handle===target) ? target : false;
}
let routeSerial = 0, fieldSerial = 0, receipt = null, currentPool = null;
function clearFields() {
  ++fieldSerial;
  receipt = null;
  $('routePacket').hidden = true;
  $('routeBody').open = false;
  for (const id of ['routeJSON','routeNotice','routeDestination','routeProtocol','routeFields'])
    text(id,'');
}
function routeScope() {
  clearFields();
  const handle = routedHandle();
  const current = [...modelSessions.values()].find(r=>r.handle===handle);
  const prompt = $('promptText').value.trim();
  const local = !current || voiceDraft;
  $('routeInspect').disabled = local || !prompt;
  text('routePreview', !$('copilot').open||!$('taskModel').open?'':local ? (voiceDraft?'语音仅在本机解析。':'仅在本机解析。') :
    '本机规则优先。需要 '+current.label+' 时仅发送键入文字、固定指令和协议参数。不会附带照片、文件名、选区或录音。'+
    (prompt?'操作文字为「'+prompt+'」':'请先输入简短指令。'));
}
function routeRequest(handle,prompt) {
  const task=$('routeTask').value;
  const payload={handle,prompt,task,origin:'typed',usage:true};
  if(receipt) {
    if(receipt.handle!==handle || receipt.task!==task || receipt.prompt!==prompt.trim() ||
       receipt.project!==(job?.id||null) || voiceDraft)
      throw Error('指令、任务或项目已更改，请重新查看请求字段。');
    payload.receipt=receipt.key;
  }
  return payload;
}
$('routeInspect').onclick=()=>safe(async()=>{
  clearFields();
  const handle=routedHandle(), prompt=$('promptText').value.trim(), task=$('routeTask').value;
  if(!handle || !prompt || voiceDraft)return;
  const serial=fieldSerial, project=job?.id||null;
  const live=()=>serial===fieldSerial && $('copilot').open && $('taskModel').open &&
    handle===routedHandle() && project===(job?.id||null) && task===$('routeTask').value &&
    !voiceDraft && prompt===$('promptText').value.trim();
  $('routeInspect').disabled=true;
  text('routeNotice','正在本机组装请求…');
  try {
    const packet=await api('modelPreview',{handle,prompt,task,origin:'typed'});
    if(!live())return;
    receipt={handle,prompt,task,project,key:packet.receipt};
    const names={chat:'Chat Completions · JSON Schema',json:'Chat Completions · JSON',
      plain:'Chat Completions',responses:'OpenAI Responses',anthropic:'Anthropic Messages',
      azure:'Azure OpenAI',gemini:'Gemini',ollama:'Ollama'};
    text('routeProtocol',$('routeTask').selectedOptions[0].text+' · '+(names[packet.protocol]||packet.protocol));
    text('routeDestination',packet.method+' '+packet.url);
    text('routeFields','正文字段 · '+Object.keys(packet.body).join('、'));
    text('routeJSON',JSON.stringify(packet.body,null,2));
    $('routePacket').hidden=false;
    text('routeNotice','已在本机核对，尚未发送。');
  } catch(error) {
    if(live())text('routeNotice',error.message);
  } finally {
    if(live())$('routeInspect').disabled=false;
  }
});
const poolNames={pick:'选片',edit:'调整',deliver:'交付',check:'文字检测',vision:'识图检测'};
const costText=(n,unit)=>unit+' '+(n/10000).toFixed(4);
function costsOf(row) {
  const parts=Object.entries(row.costs).map(([unit,n])=>costText(n,unit));
  if(row.unpriced)parts.push(row.unpriced+' 次价格未知');
  return parts.join(' · ')||'暂无费用记录';
}
function clearMeter() {
  currentPool=null;
  $('routeLedger').hidden=true;
  for(const id of ['routeUsage','routeDaily','routeOrigin','routeFigures','routeTaskRows',
    'poolLimits','poolNote','poolCostHelp'])text(id,'');
  for(const id of ['routeLimit','routeReserve','poolCap','poolReserve','poolMoney'])$(id).value='';
  $('poolApply').disabled=false;
  $('routeApply').disabled=true;
}
function showPool(pool) {
  currentPool=pool;
  $('routeLedger').hidden=false;
  text('routeOrigin',pool.origin+' · 含能力检测和失败请求');
  const cards=$('routeFigures');
  cards.replaceChildren();
  for(const [label,value] of [
    ['请求',pool.requests+' 次'],['已报告令牌',String(pool.reportedTokens)],
    ['用量未知',pool.unknown+' 次'],['预留金额',costsOf(pool)]
  ]){
    const item=node('div');
    item.append(node('small',label),node('strong',value));
    cards.append(item);
  }
  const list=$('routeTaskRows');
  list.replaceChildren();
  for(const [task,label] of Object.entries(poolNames)) {
    const r=pool.tasks[task];
    if(!r)continue;
    const line=node('div');
    line.append(node('strong',label+' · '+r.requests+' 次'),
      node('span','已报告 '+r.reportedTokens+' 令牌 · 未知 '+r.unknown+' 次'),
      node('small',costsOf(r)+' · 失败 '+r.failed+' · 处理中 '+r.pending));
    list.append(line);
  }
  const limits=[];
  if(pool.cap)limits.push('已占用 '+pool.reservedTokens+' / '+pool.cap+' 令牌');
  if(pool.money)limits.push('已预留 '+costText(pool.costs[pool.currency]||0,pool.currency)+
    ' / '+(pool.money/10000).toFixed(4));
  if(pool.pending)limits.push('处理中 '+pool.pending+' 次');
  if(pool.failed)limits.push('失败 '+pool.failed+' 次');
  const blocked = (pool.cap && pool.reservedTokens+pool.reserve>pool.cap) ||
    (pool.money && (pool.currency!==pool.currentCurrency || !pool.currentCost ||
      (pool.costs[pool.currency]||0)+pool.currentCost>pool.money));
  if(blocked)limits.push('本授权共享预算不足，已停止发送。可手动选择仅本机。');
  $('poolLimits').dataset.blocked=String(!!blocked);
  text('poolLimits',limits.join(' · ')||'未限制共享用量');
  const priced=pool.currentCurrency&&!pool.unpriced&&
    Object.keys(pool.costs).every(unit=>unit===pool.currentCurrency);
  $('poolMoney').disabled=!priced;
  $('poolMoney').placeholder=priced?'可单独设置':'暂无可核对价格';
  text('poolCurrency','费用上限'+(priced?' · '+pool.currentCurrency:''));
  text('poolCostHelp',priced?'单次预留 '+costText(pool.currentCost,pool.currentCurrency):
    '存在价格未知或币种不同的请求，无法设置合计费用上限。');
  $('poolCap').value=pool.cap??'';
  $('poolReserve').value=pool.reserve??'';
  $('poolMoney').value=pool.money?(pool.money/10000).toFixed(4):'';
}
function showMeter(usage) {
  const cost=usage.reservedCost===null?'价格未知':costText(usage.reservedCost,usage.currency)+' 预留';
  text('routeUsage',usage.requests+' 次请求 · 已报告 '+usage.reportedTokens+' 令牌 · '+usage.unknown+
    ' 次用量未知 · '+cost+(usage.cap?' · 占用 '+usage.reservedTokens+' / '+usage.cap:''));
  if(usage.remaining!=null)text('routeDaily','授权剩余 '+usage.remaining+' 次 · '+
    (usage.daily?'本模型每日估算额度余 '+usage.daily.available+' 次':'未设置每日估算额度'));
  $('routeLimit').value=usage.cap??'';
  $('routeReserve').value=usage.reserve??'';
  $('routeApply').disabled=false;
  if(usage.pool)showPool(usage.pool);
}
function refreshRoute() {
  if (!$('copilot').open) return;
  const turn=++routeSerial, options=$('routeModel'), handle=routedHandle();
  const sessions=[...modelSessions.values()];
  $('taskModel').hidden=!sessions.length;
  options.replaceChildren(new Option('仅本机',''));
  sessions.forEach((r,i)=>options.add(new Option(r.label===r.model?r.model:r.label+' · '+r.model,String(i))));
  const index=sessions.findIndex(r=>r.handle===handle);
  renderTaskProvider(sessions[index]);
  options.value=index<0?'':String(index);
  options.onchange=()=>{
    interrupt();
    const chosen=options.value===''?false:sessions[Number(options.value)]?.handle;
    assistantRoutes.set(routeKey(),chosen||false);
    refreshRoute();
  };
  routeScope();
  clearMeter();
  $('routeSession').hidden=index<0;
  for(const id of ['routeLimit','routeReserve'])$(id).disabled=true;
  if(index<0||!$('taskModel').open)return;
  const live=()=>turn===routeSerial && handle===routedHandle() &&
    $('copilot').open && $('taskModel').open;
  text('routeUsage','正在读取本机用量…');
  api('modelStats',{handle}).then(usage=>{
    if(!live())return;
    $('routeLimit').disabled=$('routeReserve').disabled=false;
    showMeter(usage);
  }).catch(()=>{if(live())text('routeUsage','无法读取用量，请核对模型授权后重试。');});
}
$('routeTask').onchange=()=>{interrupt();refreshRoute();};
$('taskModel').ontoggle=refreshRoute;
$('routeRefresh').onclick=refreshRoute;
$('routeApply').onclick=()=>safe(async()=>{
  const handle=routedHandle(),turn=routeSerial;
  if(!handle)return;
  $('routeApply').disabled=true;
  try {
    const usage=await api('modelCap',{handle,limit:$('routeLimit').valueAsNumber,reserve:$('routeReserve').valueAsNumber});
    if(turn===routeSerial&&handle===routedHandle()){
      $('routeLimit').value=usage.cap;
      $('routeReserve').value=usage.reserve;
      showMeter({...usage,pool:null});
    }
  } finally {
    if(turn===routeSerial)$('routeApply').disabled=false;
  }
});
$('poolApply').onclick=()=>safe(async()=>{
  const handle=routedHandle(),turn=routeSerial;
  if(!handle||!currentPool)return;
  const amount=$('poolMoney').value.trim();
  if(amount&&!/^\d{1,7}(\.\d{1,4})?$/.test(amount)){
    text('poolNote','费用请填正数，最多四位小数。');
    return;
  }
  const money=amount?Math.round(Number(amount)*10000):null;
  const limit=$('poolCap').valueAsNumber, reserve=$('poolReserve').valueAsNumber;
  const live=()=>turn===routeSerial&&handle===routedHandle()&&$('copilot').open&&$('taskModel').open;
  $('poolApply').disabled=true;
  try {
    const usage=await api('modelPoolCap',{handle,limit,reserve,money,currency:currentPool.currentCurrency});
    if(!live())return;
    showPool(usage.pool);
    text('poolNote','共享上限已生效。');
  }catch(error){
    if(live())text('poolNote',error.message);
  }finally{
    if(live())$('poolApply').disabled=false;
  }
});
$('copilot').addEventListener('close',()=>{
  ++routeSerial;
  clearFields();
  clearMeter();
  text('routePreview','');
  for(const id of ['routeParts','routePlan','taskModel'])$(id).open=false;
});
