// Read-only tools for card checks, camera clocks and clip lookup.
function createCardCheck() {
  const run = $('cardRun'), pause = $('cardPause'), clear = $('cardClear');
  const open = $('local').querySelector('.primary');
  const save = $('cardSave'), restore = $('cardRestore'), forget = $('cardForget');
  const ingestDesk = $('ingestDesk'),
    targets = $('ingestTargets');
  let plan = null,
    copyTurn = 0,
    stopped = false,
    inProgress = false;
  const ingestNote = (msg) => text('ingestStatus', msg);
  function bytes(n) {
    const unit = n < 1024 ? 0 : n < 1048576 ? 1 : n < 1073741824 ? 2 : 3;
    return (
      (n / 1024 ** unit).toLocaleString('zh-CN', { maximumFractionDigits: 2 }) +
      [' 字节', ' KiB', ' MiB', ' GiB'][unit]
    );
  }
  let queueTurn = 0;
  const queue = $('copyQueue'), rows = $('queueRows'), add = $('queueAdd');
  function clearQueue() {
    ++queueTurn;
    queue.hidden = true;
    queue.open = false;
    rows.replaceChildren();
    add.onclick = null;
    text('queueStatus', '');
  }
  async function syncQueue(operation = 'list', key, version) {
    if (inProgress || !plan || !queue.open || !progress) return;
    const turn = ++queueTurn;
    const args = { ticket: progress.ticket, folder: $('path').value.trim(), stamp: plan.stamp };
    const live = () => turn === queueTurn && plan?.stamp === args.stamp && !inProgress && queue.open;
    const call = (op, value, v) => api('ingestQueue', { ...args, operation: op, key: value, version: v, confirm: true });
    rows.replaceChildren();
    add.disabled = true;
    $('queueRefresh').disabled = true;
    text('queueStatus', '正在核对本机任务列…');
    try {
      const data = await call(operation, key, version);
      if (!live()) return;
      const next = data.entries.find(row => row.key === data.next);
      if (operation !== 'list' && ['queue', 'priority'].includes(plan.pausedBy)) {
        delete plan.pausedBy;
        ingestNote('已更新任务顺序，请前往优先目标确认。已复制文件保留。');
      }
      const pending = Object.keys(data.current).filter(k => !data.entries.some(r => r.key === k));
      text('queueStatus', data.entries.length + ' 项 · ' + (next
        ? '优先处理 ' + next.batch + (next.role === 'main' ? ' 主存' : ' 备份')
        : '暂无待处理任务'));
      add.disabled = !pending.length;
      add.onclick = () => syncQueue('append', pending, data.version);
      data.entries.forEach((item, i) => {
        const block = node('section', null, 'ingestCard'), role = data.current[item.key];
        const title = node('strong', (i + 1) + ' · ' + (item.role === 'main' ? '主存' : '备份'));
        const target = plan.targets.find(t => t.role === role);
        title.append(node('span', target?.verified ? '回读通过' : item.paused ? '已暂缓' : item === next ? '优先' : '待处理'));
        block.append(title, node('small', item.batch));
        if (target) {
          const summary = target.issue || (target.done === plan.count
            ? (target.verified ? '本次已完成，可移出任务列' : '复制完成，待逐文件回读')
            : '已复制 ' + target.done + ' / ' + plan.count + ' 份 · 剩余 ' + bytes(target.remaining));
          block.append(node('small', summary));
        }
        const controls = node('div', null, 'pcRow');
        const change = op => syncQueue(op, item.key, data.version);
        if (i) controls.append(button('置顶', () => change('first')));
        controls.append(button(item.paused ? '恢复排队' : '暂缓', () => change(item.paused ? 'resume' : 'pause')));
        if (item === next && role) controls.append(button('前往确认', () => {
          const trigger = targets.querySelector('[data-storage="' + role + '"]');
          if (trigger) {
            trigger.focus();
            trigger.scrollIntoView({block: 'center'});
          } else text('queueStatus', '目标暂不可用，请检查卷状态。');
        }));
        controls.append(button('移出', () => {
          if (confirm('仅从任务列移出？已有副本和断点不受影响。')) return change('remove');
        }));
        if (!role) block.append(node('small', '请重新选择原卡和目标目录进行预演。'));
        block.append(controls);
        rows.append(block);
      });
      if (operation !== 'list') $('queueStatus').focus({ preventScroll: true });
    } catch (err) {
      if (live()) text('queueStatus', err.message + '。请刷新核对，副本不受影响。');
    } finally {
      if (live()) $('queueRefresh').disabled = false;
    }
  }
  $('queueStatus').tabIndex = -1;
  $('queueRefresh').onclick = () => syncQueue();
  queue.ontoggle = () => queue.open ? syncQueue() : ++queueTurn;
  const events = $('ingestEvents'), sourceLine = $('ingestOrigin');
  let eventPage = null, paging = false;
  function showEvents(page) {
    eventPage = page;
    const { start, total } = page;
    text('ingestLabel', '核对 ' + total + ' 个拍摄组');
    const blocks = page.events.map((members, index) => {
      const group = node('section');
      group.append(node('strong', '第 ' + (start + index + 1) + ' 组'));
      if (members.length === 1) group.classList.add('ingestSingle');
      for (const item of members) {
        const label = node('span', item.file);
        if (item.related.length) {
          label.append(node('small', '关联 ' + item.related.map((f) => f.split('/').pop()).join('、')));
        }
        group.append(label);
      }
      return group;
    });
    $('ingestMembers').replaceChildren(...blocks);
    const end = start + page.events.length;
    text('ingestRange', (start + 1) + '–' + end + ' / ' + total + ' 组');
    $('ingestPrev').disabled = start === 0;
    $('ingestNext').disabled = end === total;
  }
  async function turnEvents(step) {
    if (!plan || !eventPage || paging || inProgress) return;
    const token = copyTurn;
    const live = () => token === copyTurn && $('folder').open;
    paging = true;
    $('ingestPrev').disabled = $('ingestNext').disabled = true;
    text('ingestRange', '正在读取分组…');
    try {
      const page = await api('ingestGroups', {
        ticket: progress.ticket, folder: $('path').value.trim(),
        stamp: plan.stamp, start: eventPage.start + step,
      });
      if (live()) showEvents(page);
    } catch (err) {
      if (live()) {
        showEvents(eventPage);
        text('ingestRange', err.message + '。请重新预演。');
      }
    } finally {
      if (live()) {
        paging = false;
        if (events.open) {
          $('ingestRange').focus();
          $('ingestRange').scrollIntoView({block: 'start'});
        }
      }
    }
  }
  $('ingestPrev').onclick = () => turnEvents(-8);
  $('ingestNext').onclick = () => turnEvents(8);
  function resetCopy() {
    paging = events.open = false;
    events.hidden = sourceLine.hidden = true;
    eventPage = null;
    sourceLine.textContent = '';
    $('ingestMembers').replaceChildren();
    clearQueue();
    ++copyTurn;
    stopped = true;
    plan = null;
    inProgress = false;
    targets.replaceChildren();
    ingestNote('');
    $('ingestRefresh').hidden = $('ingestPause').hidden = true;
    $('ingestParams').disabled = $('ingestPlan').disabled = $('ingestRefresh').disabled = false;
  }
  function copyUI() {
    $('ingestRefresh').hidden = !plan;
    $('ingestParams').disabled = $('ingestRefresh').disabled = $('ingestPlan').disabled = inProgress;
    $('ingestPause').hidden = true;
    if (!plan) return;
    queue.hidden = events.hidden = inProgress;
    sourceLine.hidden = false;
    const src = plan.origin;
    sourceLine.replaceChildren(
      node('strong', '卡 ' + src.roll + ' · 机位 ' + src.camera),
      node('span', src.code ? '卷 ' + src.label + ' · ' + src.code : '目录 ' + src.label + ' · 未核实卷标'),
    );
    if (!inProgress && eventPage) showEvents(eventPage);
    if (inProgress) ++queueTurn;
    else if (queue.open) syncQueue();
    const cards = plan.targets.map((t) => {
      const block = node('section', null, 'ingestCard');
      const headline = node('strong', t.role === 'main' ? '主存' : '备份');
      const state = !t.ready
        ? '已阻止'
        : t.verified
          ? '回读通过'
          : t.done === plan.count
            ? '待回读'
            : t.done
              ? '已暂停'
              : '未复制';
      headline.append(node('span', state));
      block.append(headline);
      if (t.directory) {
        const loc = node('details');
        loc.append(node('summary', '查看入库目录'), node('small', t.directory));
        block.append(loc);
        const meter = node('progress');
        meter.max = plan.count;
        meter.value = t.done;
        meter.setAttribute('aria-label', headline.textContent + '进度');
        block.append(
          meter,
          node(
            'small',
            t.done +
              ' / ' +
              plan.count +
              ' 份 · 可用 ' +
              bytes(t.free) +
              ' · 剩余 ' +
              bytes(t.remaining) +
              ' · 预留 ' +
              bytes(t.reserve),
          ),
          node('small', '最大暂存 ' + bytes(t.largest) + '，已计入剩余量'),
        );
        if (t.done < plan.count) {
          const estimate = node('details');
          estimate.append(
            node('summary', '预计需 ' + bytes(t.required) + (t.deficit ? ' · 还差 ' + bytes(t.deficit) : ' · 容量足够')),
            node('small', '按 ' + bytes(t.unit) + ' 分配单位估算。预留含文件对齐 ' +
              bytes(t.padding) + ' 与目录、凭据等开销。每次复制前复查可用空间。'),
          );
          if (t.deficit) estimate.className = 'ingestShort';
          block.append(estimate);
        }
      }
      if (t.issue) block.append(node('p', t.issue));
      if (t.ready) {
        const copy = t.done < plan.count;
        const start = button(
          copy ? (t.done ? '继续复制' : '开始复制') : t.verified ? '重新回读' : '逐文件回读',
          () => {
            if (
              copy &&
              !confirm('确认将照片与同名伴随文件复制到以下本机目录？已有文件不会被覆盖。\n' + t.directory)
            )
              return;
            return executeCopy(copy ? 'ingestStep' : 'ingestVerify', t.role);
          },
        );
        start.disabled = inProgress;
        start.dataset.storage = t.role;
        block.append(start);
      }
      return block;
    });
    targets.replaceChildren(...cards);
    const both = plan.targets.length === 2;
    ingestNote(
      ({
        pressure: '系统资源紧张，复制已暂停。已完成的副本保留，稍后可手动继续。 ',
        queue: '此目标已暂缓。请在跨卡任务列恢复排队，再确认继续。 ',
        priority: '有更优先的入库任务。可置顶本项或暂缓前项，再确认继续。 ',
      }[plan.pausedBy] || '') +
      '共 ' +
        plan.count +
        ' 份，含 ' +
        plan.companions +
        ' 份伴随文件 · ' +
        bytes(plan.bytes) +
        (plan.dual
          ? ' · 两个设备均已回读'
          : both && !plan.separate
            ? ' · 未确认独立设备，不计双备份'
            : ''),
    );
  }
  async function executeCopy(action, role) {
    if (inProgress || !progress?.report || ingestDesk.hidden) return;
    if (action === 'ingestPlan') resetCopy();
    const params = {
      ticket: progress.ticket,
      folder: $('path').value.trim(),
      stamp: plan?.stamp,
      roll: $('ingestRoll').value.trim(),
      camera: $('ingestCamera').value.trim(),
      main: $('ingestMain').value.trim(),
      backup: $('ingestBackup').value.trim(),
      role,
      confirm: !!role,
    };
    paging = false;
    const ticket = ++copyTurn;
    const valid = () =>
      ticket === copyTurn &&
      $('folder').open &&
      progress?.ticket === params.ticket &&
      $('path').value.trim() === params.folder;
    stopped = false;
    inProgress = true;
    open.disabled = run.disabled = true;
    copyUI();
    const copying = action === 'ingestStep';
    $('ingestPause').hidden = !copying;
    const part = () => plan?.targets.find((t) => t.role === role);
    try {
      do {
        ingestNote(
          copying
            ? '正在复制 ' + (part().done + 1) + ' / ' + plan.count + ' 份…'
            : action === 'ingestVerify'
              ? '正在逐文件核对源卡与副本…'
              : '正在核对容量及已有文件…',
        );
        const next = await api(action, { ...params, done: part()?.done });
        if (!valid()) return;
        plan = next;
        if (next.page) eventPage = next.page;
        if (plan.pausedBy) break;
        if (copying) {
          const meter = targets
            .querySelector('[data-storage="' + role + '"]')
            ?.parentElement.querySelector('progress');
          if (meter) meter.value = part().done;
          if (!stopped && next.restMs && part().ready) {
            await new Promise((resolve) => setTimeout(resolve, next.restMs));
            if (!valid()) return;
          }
        }
      } while (copying && !stopped && part()?.ready && part().done < plan.count);
    } catch (err) {
      if (!valid()) return;
      resetCopy();
      open.disabled = run.disabled = false;
      ingestNote(
        (role === 'main' ? '主存 · ' : role === 'backup' ? '备份 · ' : '') +
          err.message +
          ' · 请重新预演，已复制文件保留。',
      );
    } finally {
      if (valid()) {
        inProgress = false;
        open.disabled = run.disabled = false;
        copyUI();
        if (['queue', 'priority'].includes(plan?.pausedBy)) {
          queue.open = true;
          $('queueStatus').focus();
        } else if (role) targets.querySelector('[data-storage="' + role + '"]')?.focus({ preventScroll: true });
      }
    }
  }
  $('ingestParams').oninput = resetCopy;
  $('ingestPlan').onclick = () => executeCopy('ingestPlan');
  $('ingestRefresh').onclick = () => executeCopy('ingestStatus');
  $('ingestPause').onclick = () => {
    stopped = true;
    ingestNote('正在完成当前文件，随后暂停。');
  };
  function controls() {
    save.disabled = pending || !paused || !progress || progress.next < (progress.savedCount || 0) ||
      progress.medium?.kind === 'unknown';
    restore.disabled = pending || !!progress;
    forget.disabled = pending;
  }
  let generation = 0, progress = null, pending = false, paused = false;
  const compare = $('cardCompare'), other = $('cardOtherPath'), check = $('cardCompareRun');
  const remove = $('cardCompareClear'), results = $('cardCompareRows');
  let comparison = 0;
  function discardComparison() {
    comparison++;
    check.disabled = false;
    check.textContent = '开始对照';
    remove.textContent = '清除对照';
    remove.hidden = true;
    text('cardCompareNote', '');
    results.replaceChildren();
    results.removeAttribute('aria-busy');
  }
  const pairReasons={
    unknownBody:'机身代号缺失或无效',body:'机身不同',time:'拍摄时刻不同',
    invalidZone:'时区偏移无效',invalidFraction:'秒以下时间格式无效',
    precision:'仅一侧记录了秒以下时间，无法确认同一帧',
    zone:'仅一侧有时区',fileTime:'仅有文件时间，无法证明拍摄时刻',
    unknownTime:'没有可用拍摄时刻',ambiguous:'候选不唯一或份数不同'
  };
  function cardTime(f) {
    const clock = f.clock ? f.clock + (f.fraction ? '.' + f.fraction : '') : '时间未知';
    const zone = f.clockIssue === 'invalidZone' ? pairReasons.invalidZone : f.zone || '时区未知';
    return [f.clockSource==='file'?'文件时间':f.clockSource==='capture'?'拍摄时间':'',
      clock, zone, f.clockIssue==='invalidFraction' && pairReasons.invalidFraction].filter(Boolean).join(' · ');
  }
  // Limit rows within a group too. A mirrored card can have thousands of identical
  // frames, and retaining every previous page defeats the gallery's memory budget.
  function cardList(host,title,rows,render){
    if(!rows?.length)return;
    const block=node('details'),summary=node('summary',title+'　'+rows.length);
    const page=node('div'),nav=node('div',null,'cardPager');
    const info=node('small');
    const getIds=row=>Array.isArray(row)?row:row.ids||[row];
    const limit=16,total=rows.reduce((n,row)=>n+getIds(row).length,0);
    let cursor={index:0,offset:0,shown:0},past=[];
    const previous=button('上一页',()=>{cursor=past.pop();draw(true);});
    const next=button('下一页',()=>{past.push(cursor);cursor=cursor.end;draw(true);});
    info.setAttribute('role','status');
    nav.setAttribute('role','group');
    nav.setAttribute('aria-label',title+' 分页');
    nav.append(previous,info,next);
    nav.hidden=total<=limit;
    function draw(move){
      let {index,offset,shown}=cursor;
      const batch=document.createDocumentFragment();
      while(index<rows.length && shown-cursor.shown<limit){
        const row=rows[index], ids=getIds(row);
        const count=Math.min(limit-shown+cursor.shown,ids.length-offset);
        const part=node('p');
        if(row.reason)part.append(node('span',pairReasons[row.reason]||'需要人工核对','cardIssue'));
        if(ids.length>count)part.append(node('small','第 '+(index+1)+' 组 · '+(offset+1)+'–'+(offset+count)+' / '+ids.length));
        render(part,ids.slice(offset,offset+count),row);
        batch.append(part);
        shown+=count;
        offset+=count;
        if(offset===ids.length){index++;offset=0;}
      }
      cursor.end={index,offset,shown};
      page.replaceChildren(batch);
      info.textContent=(cursor.shown+1)+'–'+shown+' / '+total;
      previous.disabled=!past.length;
      next.disabled=index>=rows.length;
      if(move){
        if(!nav.contains(document.activeElement)||document.activeElement.disabled)
          (next.disabled?previous:next).focus({preventScroll:true});
        summary.scrollIntoView({block:'start'});
      }
    }
    block.append(summary,nav,page);
    block.ontoggle=()=>{
      if(block.open)draw(false);
      else page.replaceChildren();
    };
    host.append(block);
  }
  function sideReport(data) {
    const { files, identical, common, onlyA, onlyB, conflicts, copies, unassigned, unmatched } = data;
    const reviews = data.copyReview || [];
    const uncertain = new Set(reviews.filter(row => row.ambiguous).map(row => files[row.ids[0]].group));
    text('cardCompareNote', (reviews.length ? '副本待核 ' + reviews.length + ' 组 · ' : '') + (identical ? '文件内容与份数一致' : '两侧文件有差异') +
      ' · 同名异片 ' + conflicts.length + ' 组' +
      (data.renamed?.length ? ' · 同片异名 ' + data.renamed.length + ' 对' : '') +
      ' · 机身未知 ' + unassigned.length + ' 份');
    const notes = {
      sameFilesystem: ['同一文件系统', '一旦离线，两个目录都可能无法访问。请另存一份到独立设备。'],
      samePhysicalDevice: ['同一物理盘的不同分区', '两个卷共用同一设备。请把另一份备份放到独立设备。'],
      sameCode: ['两侧卷代号相同', '可能是克隆卷。请核对实体卡和读卡器，再判断副本是否独立。'],
      differentCodes: ['两侧卷代号不同', '同一块盘也能分成多个卷。请核对实体设备。'],
      unknown: ['无法确定存储来源', '请核对卡号与设备，文件一致也无法证明副本独立。'],
    };
    const [heading, hint] = notes[data.storage] || notes.unknown;
    const source = node('div', null, 'cardStorageHint');
    source.setAttribute('role', 'note');
    source.setAttribute('aria-label', '存储来源');
    source.append(studioSymbol('folder'), node('strong', heading), node('small', hint));
    results.append(source);
    const stats = node('div', null, 'cardCounts');
    for (const [n, label] of [[common,'两侧配对'], [onlyA,'A 未配对'], [onlyB,'B 未配对']]) {
      const cell = node('div');
      cell.append(node('b', n), node('small', label));
      stats.append(cell);
    }
    results.append(stats);
    // Both the roll-up and the file list are paged. Camera counts are based
    // on exact contents and multiplicity, never on matching file names.
    if (data.byCamera?.length) {
      const bodies = node('div', null, 'cardBodies');
      bodies.append(node('small', '按机身查看两侧份数。未配对多的排在前面，机身未知的文件单列。'));
      cardList(bodies, '按机身核对', data.byCamera, (part, [body]) => {
        const line = node('span', null, 'sourceRecord');
        const info = node('span');
        info.append(node('b', body.camera ? '机身 ' + body.camera : '机身未知'),
          node('small', '来源 A　' + body.A + ' 份 · 未配对 ' + body.onlyA + ' 份'),
          node('small', '来源 B　' + body.B + ' 份 · 未配对 ' + body.onlyB + ' 份'));
        line.append(node('strong', body.onlyA || body.onlyB ? '核对' : '齐全'), info);
        part.append(line);
      });
      results.append(bodies);
    }
    const file = (i) => {
      const f = files[i];
      const row = node('span', null, 'sourceRecord');
      const info = node('span');
      info.append(node('b', f.name),
        node('small', ['内容组 ' + f.group, f.camera || '机身未知',
          f.sequence && '帧 ' + f.sequence].filter(Boolean).join(' · ')),
        node('small',cardTime(f)));
      row.append(node('strong', f.side), info);
      return row;
    };
    function section(title,rows){
      cardList(results,title,rows,(part,ids)=>{for(const i of ids)part.append(file(i));});
    }
    if (reviews.length) {
      cardList(results,'副本待核',reviews,(part,ids,group)=>{
        const label = ['A ' + group.A + ' 份 · B ' + group.B + ' 份'];
        if (group.formats) label.push('内容相同但扩展名不同，请确认实际格式');
        if (group.ambiguous) label.push('配对不唯一，无法确定各副本的对应关系');
        part.append(node('span',label.join(' · '),'cardIssue'));
        for (const i of ids) part.append(file(i));
      });
      results.append(node('small','已计入上方份数。配对不唯一时只在本组列出候选，请逐份核对。'));
    }
    section('同名异片', conflicts);
    if (data.renamed?.length) {
      section('同片异名', data.renamed);
      results.append(node('small', '按内容先对齐同路径、再对齐同名，余下副本按清单顺序计数。配对不代表改名来源，移除副本前请核对两侧文件。'));
    }
    section('跨来源 RAW 与 JPEG 候选', data.crossPairs || []);
    section('机身、时间或份数待核', data.crossIssues || data.crossUncertain || []);
    if(data.crossPairs?.length || data.crossUncertain?.length)
      results.append(node('small','同名 RAW 和 JPEG 仅在机身与拍摄时刻一致、两侧各一份时列为候选。两种格式不能互作备份。'));
    for (const side of ['A','B']) {
      const certain = unmatched[side].filter(i => !uncertain.has(files[i].group));
      const pending = unmatched[side].length - certain.length;
      section(side + ' 未配对', certain);
      if (pending) results.append(node('small',side + ' 另有 ' + pending + ' 份未配对，请展开「副本待核」确认。'));
    }
    section('两侧都有的内容', copies);
    section('机身未知', unassigned);
    results.append(node('small', '按内容和份数核对，结果仅代表本次检查。相同内容无法证明备份设备彼此独立。'));
  }
  async function compareCards() {
    if (!progress?.report || pending || check.disabled) return;
    discardComparison();
    const folder = $('path').value.trim(), otherFolder = other.value.trim();
    const id = comparison, ticket = progress.ticket;
    if (!otherFolder) {
      text('cardCompareNote', '请填写来源 B 的绝对目录。');
      other.focus();
      return;
    }
    if (folder === otherFolder) {
      text('cardCompareNote', '请选择两个互不包含的来源目录。');
      other.focus();
      return;
    }
    const valid = () => comparison === id && $('folder').open && ticket === progress?.ticket &&
      $('path').value.trim() === folder && other.value.trim() === otherFolder;
    check.disabled = true;
    remove.hidden = false;
    remove.textContent = '取消对照';
    results.setAttribute('aria-busy', 'true');
    text('cardCompareNote', '正在只读预检来源 B…');
    let second;
    try {
      do {
        second = await api('cardPreflight', { folder: otherFolder,
          ticket: second?.ticket, start: second?.next || 0, anchor: folder, anchorTicket: ticket });
        if (!valid()) return;
        text('cardCompareNote', '已核查 B · ' + second.next + ' / ' + second.total);
      } while (!second.report);
      if (second.report.pending.length)
        throw Error('来源 B 有 ' + second.report.pending.length + ' 份文件待核，请待传输完成后重试。');
      text('cardCompareNote', '正在复核两个来源…');
      const data = await api('cardPreflight', { operation: 'compare', folder, ticket,
        otherFolder, otherTicket: second.ticket });
      if (valid()) sideReport(data);
    } catch (error) {
      if (valid()) text('cardCompareNote', error.message || '无法对照，请重新核对两个来源。');
    } finally {
      if (valid()) {
        results.removeAttribute('aria-busy');
        check.disabled = false;
        check.textContent = '重新对照';
        remove.textContent = '清除对照';
      }
    }
  }
  other.oninput = discardComparison;
  other.onkeydown = (e) => {
    if (e.key !== 'Enter' || e.isComposing) return;
    e.preventDefault();
    if (!e.repeat) check.click();
  };
  check.onclick = () => safe(compareCards);
  remove.onclick = () => { discardComparison(); other.focus(); };
  function reset() {
    ++generation;
    discardComparison();
    compare.hidden = true;
    compare.open = false;
    other.value = '';
    resetCopy();
    ingestDesk.open=false;
    ingestDesk.hidden=true;
    for (const input of $('ingestParams').querySelectorAll('input')) input.value='';
    progress = null;
    pending = paused = false;
    run.textContent = '预检存储卡';
    run.disabled = open.disabled = clear.disabled = $('fresh').disabled = false;
    clear.hidden = pause.hidden = true;
    $('cardReport').replaceChildren();
    origin(null);
    $('cardResume').open = false;
    text('cardStorage', '');
    controls();
    $('cardCheck').hidden = mode === 'audit';
    text('cardNote', '可选 · 按一级子目录区分来源，核对机身和重复文件。只读，不建项目。');
  }
  function origin(medium) {
    const panel = $('cardOrigin');
    panel.hidden = !medium;
    panel.replaceChildren();
    if (!medium) return;
    const label = { sd: 'SD 存储卷', volume: '已挂载存储卷',
      unknown: '存储卷身份未知', directory: '本机目录核查' }[medium.kind];
    panel.append(node('strong', label));
    if (medium.code) panel.append(node('code', medium.code));
    const detail = medium.code ? '本机卷代号仅用来核对换盘，不能证明实体卡号。' :
      medium.kind === 'unknown' ? '可在当前窗口继续。无法核实来源时不保存跨重启进度。' :
      '按文件与目录核对，无法推断原始卡号。';
    panel.append(node('small', detail));
  }
  function show(report) {
    const panel = $('cardReport');
    const { files, cards, twins, conflicts, copies, pairs, pending, unassigned } = report;
    panel.replaceChildren();
    const zones = new Set(files.map((f) => f.zone).filter(Boolean));
    const bodies = new Set(files.map((f) => f.camera).filter(Boolean));
    const count = Object.keys(cards).length;
    text('cardNote', [files.length + ' 份文件', count ? count + ' 个来源子目录' : '当前目录',
      bodies.size ? bodies.size + ' 台已知机身' : '机身未知',
      zones.size ? zones.size + ' 个已知时区' : '时区未知'].join(' · ') +
      (pending.length ? '。还有 ' + pending.length + ' 份待核，暂不能对照或入库。' : ''));
    if (!pending.length) panel.append(node('small', '当前目录 A · 来源子目录统计'));
    const flags = node('div', null, 'cardCounts');
    for (const [n, label] of [[twins.length, '同内容目录组'], [conflicts.length, '同名异片'], [copies.length, '重复内容']]) {
      const cell = node('div');
      cell.append(node('b', n), node('small', label));
      if (n) cell.dataset.warn = '';
      flags.append(cell);
    }
    panel.append(flags);
    const reasons = { offline: '离线或已变', pending: '写入中', unverified: '未核全', unreadable: '不可读' };
    function group(label,rows){
      cardList(panel,label,rows,(part,ids)=>{
        for(const i of ids){
          const f=files[i],row=node('span',null,'cardLocalFile');
          row.append(node('b',f.name),node('small',[f.contentGroup && '内容组 '+f.contentGroup,
            f.camera?.slice(0,6)||'机身未知',f.sequence && '帧 '+f.sequence,reasons[f.state]].filter(Boolean).join(' · ')),
            node('small',cardTime(f)));
          part.append(row);
        }
      });
    }
    if (pending.length) {
      const writing = pending.filter(i => files[i].state === 'pending').length;
      panel.append(node('small', writing
        ? writing + ' 份可能仍在写入。传输结束后至少等 1 秒再重新预检。若仍未就绪，请核对空文件、拍摄设备时间和读卡器连接。'
        : '展开待核文件，检查离线、不可读或内容有变化的文件，重新连接后再次预检。'));
    }
    group('待核文件', pending);
    cardList(panel,'子目录内容与份数相同',twins,(part,names)=>part.append(names.join('　/　')));
    if (conflicts.length || copies.length)
      panel.append(node('small', '内容组只在本次预检内有效。组号相同表示内容摘要一致，仍保留每个卡位的文件。'));
    group('同名异片', conflicts);
    group('重复内容', copies);
    group('同目录 RAW 与 JPEG', report.capturePairs || pairs);
    group('同目录配对待核', report.pairIssues);
    group('来源或机身未知', unassigned);
    group('全部原片', files.map((_, i) => i));
    panel.append(node('small', pending.length
      ? '待传输完成后重新预检，或清除结果后按原方式打开。'
      : '按一级子目录统计文件内容与份数。子目录无法证明实体卡号，重复照片仍会保留。'));
  }
  async function scan(resuming = false) {
    const folder = $('path').value.trim();
    if (!folder || pending) return text('cardNote', '请先填写原片目录。');
    if (!paused && !resuming) reset();
    if (resuming && progress) return;
    const id = ++generation;
    const valid = () => id === generation && $('folder').open && $('path').value.trim() === folder;
    pending = true;
    paused = false;
    controls();
    text('cardStorage', '');
    open.disabled = run.disabled = true;
    pause.disabled = pause.hidden = clear.hidden = false;
    text('cardNote', resuming ? '正在重核清单和已保存进度…' : '正在核查原片，最多每批 16 份…');
    const waiting = setTimeout(() => {
      if (valid() && !paused && !progress)
        text('cardNote', '正在核对来源与文件清单，请保持连接。可暂停或清除本次预检。');
    }, 1500);
    try {
      do {
        const result = await api('cardPreflight', {
          folder, ticket: progress?.ticket, start: progress?.next || 0,
          operation: resuming && !progress ? 'restore' : 'scan',
        });
        if (!valid()) return;
        if (!progress) origin(result.medium);
        progress = result;
        text('cardNote', '已核查 ' + result.next + ' / ' + result.total);
      } while (!paused && !progress.report);
      if (progress.report) {
        paused = false;
        show(progress.report);
        compare.hidden = ingestDesk.hidden = !!progress.report.pending.length;
        open.disabled = !!progress.report.pending.length;
        if (progress.reused) {
          text('cardNote', $('cardNote').textContent + ' · 已重核并复用 ' + progress.reused + ' 份摘要');
          if (!progress.cleanupPending && !progress.report.pending.length) {
            $('cardResume').open = false;
            text('cardStorage', '此目录预检完成，已清理本次保存的进度。');
          }
        }
        if (progress.cleanupPending) {
          $('cardResume').open = true;
          text('cardStorage', '预检完成，本地进度未移除，请稍后手动删除。');
        }
      } else {
        text('cardNote', '已暂停 · ' + progress.next + ' / ' + progress.total + ' · 当前窗口内可继续 20 分钟');
        $('cardResume').open = true;
        if (progress.next < (progress.savedCount || 0)) {
          text('cardStorage', '已保存到第 ' + progress.savedCount + ' 份。请继续重核，原进度仍然保留。');
        }
      }
      run.textContent = paused ? '继续预检' : '重新预检';
    } catch (err) {
      if (!valid()) return;
      progress = null;
      paused = false;
      origin(null);
      text('cardNote', err.message + '。重试或清除预检后再打开。');
      run.textContent = '重试预检';
    } finally {
      clearTimeout(waiting);
      if (valid()) {
        pending = false;
        pause.hidden = true;
        run.disabled = false;
        controls();
      }
    }
  }
  async function checkpoint(operation) {
    const folder = $('path').value.trim(), id = generation;
    if (pending) return;
    if (!folder) return text('cardStorage', '请先填写原片目录。');
    if (operation === 'forget' && !confirm('删除此目录已保存的预检进度？原片和当前窗口中的核查不受影响。')) return;
    const valid = () => id === generation && $('folder').open && $('path').value.trim() === folder;
    pending = run.disabled = clear.disabled = true;
    const wasDisabled = open.disabled;
    open.disabled = true;
    controls();
    text('cardStorage', operation === 'save' ? '正在保存…' : '正在移除…');
    try {
      const result = await api('cardPreflight', {
        folder, operation, ticket: progress?.ticket, start: progress?.next,
      });
      if (!valid()) return;
      text('cardStorage', operation === 'save'
        ? '已在本机保存 ' + result.saved + ' / ' + result.total + '。关闭窗口后，24 小时内可从同一目录恢复。'
        : result.deleted ? '本机进度已移除。' : '此目录没有已保存的进度。');
    } catch (err) {
      if (valid()) text('cardStorage', err.message);
    } finally {
      if (valid()) {
        pending = run.disabled = clear.disabled = false;
        open.disabled = wasDisabled;
        controls();
      }
    }
  }
  save.onclick = () => safe(() => checkpoint('save'));
  restore.onclick = () => safe(() => scan(true));
  forget.onclick = () => safe(() => checkpoint('forget'));
  run.onclick = () => safe(() => scan());
  pause.onclick = () => {
    paused = true;
    pause.disabled = true;
    text('cardNote', '当前批次读完后暂停…');
  };
  clear.onclick = reset;
  $('folder').addEventListener('close', reset);
  function failed(ticket, err) {
    if (!ticket || ticket !== progress?.ticket) return false;
    if (err.code === 'card_project') {
      text('cardNote', err.message);
      $('fresh').focus();
      return true;
    }
    reset();
    open.disabled = true;
    clear.hidden = false;
    text('cardNote', err.message + (err.message.includes('重新预检') ? '。' : '。请重新预检或清除。'));
    run.focus();
    return true;
  }
  function beginOpen() {
    discardComparison();
    const id = ++generation, folder = $('path').value.trim();
    const note = $('cardNote').textContent;
    pending = run.disabled = open.disabled = clear.disabled = $('fresh').disabled = true;
    if (progress) text('cardNote', '正在复核来源与原片，请保持存储设备连接…');
    controls();
    return {
      release() {
        if (id !== generation || !$('folder').open || $('path').value.trim() !== folder) return false;
        pending = run.disabled = open.disabled = clear.disabled = $('fresh').disabled = false;
        text('cardNote', note);
        controls();
        return true;
      },
    };
  }
  return { reset, failed, beginOpen, ticket: () => progress?.report ? progress.ticket : undefined };
}

function showClips(data, records, current, verifySource, discardScan, sourceRequest, fieldControls) {
  const panel = $('fieldMatches');
  panel.replaceChildren();
  const { video, cues } = data;
  if (!video) return;
  const status = node('small');
  status.setAttribute('role', 'status');
  const search = node('input');
  search.type = 'search';
  search.id = 'clipSearch';
  search.placeholder = '检索对白或场记';
  search.setAttribute('aria-label', '检索对白或场记');
  const back = button('上一段', () => display(index - 1));
  const next = button('下一段', () => display(index + 1));
  const bar = node('div', null, 'clipBar');
  bar.append(search, back, next);
  const title = node('b');
  const caption = node('p');
  const photos = node('div', null, 'clipPhotos');
  const notice = node('small');
  notice.setAttribute('role', 'status');
  const drift = video.segmentsPpm.length > 1
    ? '分段漂移（ppm） ' + video.segmentsPpm.map(v => v.toFixed(2)).join(' / ')
    : video.ppm === null ? '单点同步' : '视频漂移 ' + video.ppm.toFixed(2) + ' ppm';
  const subs = cues.filter((c) => c.source === 'srt');
  const stamp = (t) => {
    const ms = Math.round(t * 1000),
      pad = (v, n = 2) => String(v).padStart(n, '0');
    return (
      pad(Math.floor(ms / 3600000)) +
      ':' +
      pad(Math.floor(ms / 60000) % 60) +
      ':' +
      pad(Math.floor(ms / 1000) % 60) +
      ',' +
      pad(ms % 1000, 3)
    );
  };
  function copyFile(body, name, type) {
    if (current() === null || !bar.isConnected || panel.hasAttribute('data-draft')) throw Error('对齐条件已变化，请重新预览。');
    const a = node('a');
    a.download = name;
    a.href = URL.createObjectURL(new Blob(['\uFEFF', body], { type }));
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 30000);
  }
  const sheets = button('下载镜头表', () => {
    const lines = [
      '序号,来源,入点毫秒,出点毫秒,帧率,起帧,终帧不含,字幕偏移毫秒,重叠毫秒,间隙毫秒,候选数量,前12张图库序号,原字幕序号,原始入点毫秒,原始出点毫秒,帧定位依据,外推,已编辑,索引起行,索引末行',
    ];
    cues.forEach((c, n) =>
      lines.push(
        [
          n + 1,
          c.source,
          Math.round(c.start * 1000),
          Math.round(c.end * 1000),
          video.fps || '',
          c.startFrame ?? '',
          c.endFrame ?? '',
          c.source === 'srt' ? video.audioOffsetMs : 0,
          c.overlapMs,
          c.gapMs,
          c.count,
          c.photos.map((i) => i + 1).join(' '),
          c.sourceIndex ?? '', ...c.originalMs, c.frameSource, +c.extrapolated, +c.edited,
          c.count ? c.first + 1 : '', c.count ? c.first + c.count : '',
        ].join(','),
      ),
    );
    copyFile(lines.join('\r\n') + '\r\n', 'PixCull-Shot-List.csv', 'text/csv;charset=utf-8');
  });
  sheets.id = 'clipSheet';
  const lookup = button('下载完整候选索引', () => {
    // Overlapping cues share one ordered list. Do not expand their Cartesian product.
    const used = new Int32Array(video.order.length + 1);
    for (const c of cues) {
      used[c.first]++;
      used[c.first + c.count]--;
    }
    const rows = ['索引行,图库序号'];
    let active = 0;
    video.order.forEach((i, j) => {
      active += used[j];
      if (active) rows.push((j + 1) + ',' + (i + 1));
    });
    copyFile(rows.join('\r\n') + '\r\n', 'PixCull-Candidates.csv', 'text/csv;charset=utf-8');
  });
  lookup.id = 'clipIndex';
  const subtitles = button('下载字幕副本', () => {
    if (!subs.length || !confirm('副本含完整对白及调整后的时间码。仅下载到本机？')) return;
    copyFile(
      subs
        .map(
          (c, n) =>
            (c.sourceIndex ?? n + 1) +
            '\r\n' +
            stamp(c.start) +
            ' --> ' +
            stamp(c.end) +
            '\r\n' +
            c.text.replaceAll('\n', '\r\n'),
        )
        .join('\r\n\r\n') + '\r\n',
      'PixCull-Subtitles.srt',
      'application/x-subrip;charset=utf-8',
    );
  });
  subtitles.id = 'clipSrt';
  subtitles.disabled = !subs.length;
  const downloads = node('div', null, 'pcRow');
  downloads.append(sheets, lookup, subtitles);
  const trim = node('details', null, 'clipEditor');
  trim.id = 'clipEditor';
  trim.append(node('summary', '调整入点与出点'));
  const source = node('small');
  const fields = node('div', null, 'clipControls');
  function point(id, name) {
    const label = node('label', name);
    const input = node('input');
    Object.assign(input, {type: 'number', min: '0', max: '359999.999', step: '0.001', id, required: true});
    label.append(input);
    fields.append(label);
    return input;
  }
  const start = point('clipIn', '入点 · 秒');
  const end = point('clipOut', '出点 · 秒');
  const actions = node('div', null, 'pcRow');
  const commit = button('更新候选', () => saveTrim(false));
  commit.id = 'clipApply';
  const undo = button('还原本段', () => saveTrim(true));
  undo.id = 'clipRestore';
  const cancel = button('放弃输入', () => {
    loadTrim(results[index]);
    feedback.textContent = '已放弃未应用的输入。';
    start.focus();
  });
  const feedback = node('small');
  feedback.setAttribute('role', 'status');
  actions.append(commit, undo, cancel);
  trim.append(source, fields, actions, feedback,
    node('small', '按视频时间调整，出点不含在内。仅影响本次预览和导出的副本。重新对齐将清除编辑。'));
  const edits = new Map();
  let saving = false;
  const ms = (t) => Math.round(t * 1000);
  const numberOf = (cue) => cues.indexOf(cue);
  function lock(dirty) {
    const busy = dirty || saving;
    panel.toggleAttribute('data-draft', busy);
    search.disabled = sheets.disabled = lookup.disabled = busy;
    photos.inert = busy;
    subtitles.disabled = busy || !subs.length;
    start.disabled = end.disabled = saving;
    back.disabled = busy || index <= 0;
    next.disabled = busy || index + 1 >= results.length;
    commit.disabled = !dirty || saving;
    undo.disabled = busy || !results[index]?.edited;
    cancel.disabled = !dirty || saving;
    fieldControls();
  }
  function loadTrim(c) {
    trim.hidden = !c;
    if (c) {
      start.value = c.start.toFixed(3);
      end.value = c.end.toFixed(3);
      source.textContent = '原始时间 ' + c.originalMs.map(t => stamp(t / 1000)).join(' – ');
    }
    feedback.textContent = '';
    lock(false);
  }
  start.oninput = end.oninput = () => {
    ++request;
    const c = results[index];
    const dirty = start.valueAsNumber !== c.start || end.valueAsNumber !== c.end;
    lock(dirty);
    feedback.textContent = dirty ? '更新候选或放弃输入后可切换片段和导出。' : '';
  };
  trim.ontoggle = () => {
    if (!trim.open && panel.hasAttribute('data-draft') && trim.isConnected) trim.open = true;
  };
  async function saveTrim(restore) {
    const snapshot = current();
    if (saving || snapshot === null || !bar.isConnected) return;
    const c = results[index];
    const id = numberOf(c);
    const after = [ms(start.valueAsNumber), ms(end.valueAsNumber)];
    if (!restore && (!start.validity.valid || !end.validity.valid || after[0] >= after[1])) {
      feedback.textContent = '出点须晚于入点，秒数最多三位小数，范围为 0 至 100 小时以内。';
      (!start.validity.valid ? start : end).focus();
      return;
    }
    const draft = new Map(edits);
    const offset = c.source === 'srt' ? video.audioOffsetMs : 0;
    if (restore || c.originalMs.every((v, n) => v + offset === after[n])) draft.delete(id);
    else draft.set(id, after);
    const turn = ++request;
    const valid = () => turn === request && current() === snapshot && bar.isConnected;
    saving = true;
    lock(true);
    feedback.textContent = '正在重新匹配照片…';
    try {
      const recalculated = await api('fieldReview', {
        ...sourceRequest, cueEdits: Array.from(draft, ([i, range]) => [i, ...range]),
      });
      if (!valid()) return;
      // The field report, SRT and shot list all read this same applied revision.
      recalculated.cues.forEach((row, i) => {
        delete cues[i].startFrame;
        delete cues[i].endFrame;
        Object.assign(cues[i], row);
      });
      edits.clear();
      draft.forEach((range, i) => edits.set(i, range));
      saving = false;
      display(index);
      feedback.textContent = (c.edited ? '已更新' : '已还原') + ' · ' + c.count + ' 张候选';
      start.focus();
    } catch (err) {
      if (!valid()) return;
      saving = false;
      lock(!restore);
      feedback.textContent = '未应用，保留上次结果。' + err.message;
    } finally {
      if (saving && bar.isConnected) {
        saving = false;
        loadTrim(c);
        feedback.textContent = '对齐已中断，未应用本次修改。';
      }
    }
  }
  const format =
    video.fps === 'vfr'
      ? (video.frameCount ? '可变帧率 · 已读取 ' + video.frameCount + ' 帧显示时间' : '可变帧率 · 按时间定位，不推算帧号')
      : video.rate
        ? video.fps + ' fps · 从第 0 帧计，终帧不含'
        : '未指定帧率 · 仅按时间定位';
  const detail = node('small');
  panel.append(
    node(
      'small',
      drift + ' · ' + video.skipped + ' 张无法对时 · 仅供查找，不计入交付。现场报告不含对白。',
    ),
    node('small', format + ' · 字幕偏移 ' + video.audioOffsetMs + ' ms'),
    bar,
    status,
    title,
    detail,
    caption,
    trim,
    photos,
    notice,
    downloads,
    node('small', '镜头表含所有片段及前 12 张候选。按起行和末行查完整候选索引，两端均含。字幕副本含对白，不含手选片段。'),
  );
  const norm = (s) => s.normalize('NFKC').toLowerCase();
  const words = cues.map((cue) => norm(cue.text));
  let results, index, request = 0;
  function display(n) {
    ++request;
    index = n;
    const cue = results[n];
    back.disabled = index <= 0;
    next.disabled = index + 1 >= results.length;
    photos.replaceChildren();
    detail.textContent = title.textContent = caption.textContent = notice.textContent = '';
    status.textContent = cue
      ? '片段 ' + (index + 1) + ' / ' + results.length + '　·　' + cue.count + ' 张候选'
      : '没有匹配片段，请更换关键词。';
    loadTrim(cue);
    if (!cue) return;
    title.textContent = cue.start.toFixed(3) + ' – ' + cue.end.toFixed(3) + ' 秒';
    detail.textContent=[cue.source==='clip'?'手选片段':'SRT 字幕 #'+cue.sourceIndex,
      cue.edited ? '已编辑' : '', cue.extrapolated ? '同步区间外推，请复核' : '',
      cue.frameSource === 'outside' ? '超出逐帧时间表，仅按时间' : '',
      cue.startFrame != null ? (cue.frameSource === 'pts' ? '显示时间 · ' : '') +
        (cue.startFrame === cue.endFrame ? '没有帧起点落入此段' : '帧 '+cue.startFrame+' – '+cue.endFrame+'（不含）') : '',
      cue.gapMs?'前段间隔 '+cue.gapMs+' ms':'',cue.overlapMs?'重叠 '+cue.overlapMs+' ms':''].filter(Boolean).join(' · ');
    caption.textContent = cue.text;
    if (!cue.count) notice.textContent = '此时段没有已定位照片，请核对同步点及机身时区。';
    let cursor = 0;
    const more = button('更多候选', draw);
    function draw() {
      more.remove();
      const end = Math.min(cue.count, cursor + 12);
      const first = cursor;
      while (cursor < end) {
        const i = video.order[cue.first + cursor++];
        const row = records[i];
        const label = '#' + (i + 1) + ' · ' + (row.camera?.slice(0, 6) || '机身未知');
        const tile = button('', async () => {
          const snapshot = current();
          if (snapshot === null || !tile.isConnected) return;
          const turn = ++request;
          const valid = () => turn === request && current() === snapshot && tile.isConnected;
          if (!visible.includes(i)) {
            notice.textContent = '当前图库筛选隐藏了这张照片。请先调整筛选。';
            return;
          }
          notice.textContent = '核对原片…';
          try {
            await verifySource(i);
          } catch (err) {
            if (!valid()) return;
            discardScan();
            text('fieldMessage', err.message + '，请重新扫描项目原片。');
            text('fieldClockNote', '原片核对失败，请重新扫描。');
            return;
          }
          if (!valid()) return;
          notice.textContent = '';
          $('fieldSheet').close();
          select(i);
        });
        tile.setAttribute('aria-label', '在图库定位 ' + label + ' ' + row.name);
        tile.append(img(i), node('span', label), node('small', row.name));
        photos.append(tile);
      }
      if (cursor < cue.count) photos.append(more);
      if (first) photos.children[first]?.focus();
    }
    draw();
  }
  search.oninput = () => {
    const q = norm(search.value.trim());
    results = q ? cues.filter((_, i) => words[i].includes(q)) : cues;
    display(0);
  };
  search.oninput();
}

// Each rail shares an axis only within its declared clock domain. Local
// positions are wall readings for visual pairing, never an inferred UTC match.
function showCameraTracks(data, records) {
  const parent = $('cameraTracks');
  parent.replaceChildren();
  const groups = new Map();
  for (const point of data.timeline) {
    const row = records[point.i];
    if (!row.camera || point.at == null) continue;
    const key = point.basis + '/' + row.camera;
    if (!groups.has(key)) groups.set(key, { camera: row.camera, basis: point.basis, points: [] });
    groups.get(key).points.push(point);
  }
  const tracks = [...groups.values()].sort((a, b) => a.basis.localeCompare(b.basis));
  if (tracks.length < 2) return;
  const box = node('div', null, 'clockTracks');
  const bars = node('div'), note = node('small'), tiles = node('div', null, 'clipPhotos');
  const controls = node('div', null, 'clockTools');
  note.setAttribute('role', 'status');
  const input = $('fieldAnchors');
  let activeTrack = null, start = 0, pending = null, applied = !!data.clock;
  const undo = button('撤回上一对', () => {
    const rows = input.value.trim().split(/\r?\n/);
    rows.pop();
    input.value = rows.join('\n');
    input.dispatchEvent(new Event('input'));
  });
  const cancel = button('取消选点', () => reset());
  const prev = button('前一组', () => page(start - 6));
  const next = button('后一组', () => page(start + 6));
  controls.append(prev, next, undo, cancel);
  box.append(bars, note, controls, tiles);
  parent.append(box);
  const reading = (p) => applied ? p.at : records[p.i][p.basis];
  const stamp = (v) => new Date(v * 1000).toISOString().slice(5, 19).replace('T', ' ');
  function render() {
    bars.replaceChildren();
    for (const basis of ['utc', 'local']) {
      const rows = tracks.filter((r) => r.basis === basis);
      if (!rows.length) continue;
      let min = Infinity, max = -Infinity;
      for (const row of rows) {
        row.points.sort((a, b) => reading(a) - reading(b) || a.i - b.i);
        min = Math.min(min, reading(row.points[0]));
        max = Math.max(max, reading(row.points[row.points.length - 1]));
      }
      const title = basis === 'utc' ? 'UTC' : '本地钟面 · 不推断时区';
      const corrected = applied && data.clockBasis === basis;
      const outside = corrected && rows.some((row) => row.points.some((point) => point.extrapolated));
      bars.append(node('small', title + (corrected ? ' · 已校准' : ' · 原始') + (outside ? '（含外推）' : '') +
        '　' + stamp(min) + ' – ' + stamp(max)));
      for (const row of rows) {
        const cells = Array(24).fill(0);
        for (const point of row.points) {
          const offset = (reading(point) - min) / (max - min || 1);
          cells[Math.min(23, Math.floor(offset * 24))]++;
        }
        const rail = node('span', null, 'clockBars');
        rail.setAttribute('aria-hidden', 'true');
        const peak = Math.max(...cells);
        for (const n of cells) {
          const mark = node('i');
          mark.style.height = n ? Math.ceil(4 + 20 * Math.sqrt(n / peak)) + 'px' : '1px';
          if (n) mark.dataset.has = '';
          rail.append(mark);
        }
        row.button = button('', () => choose(row));
        row.button.className = 'clockTrack';
        row.button.append(node('span', row.camera.slice(0, 6)), rail, node('span', row.points.length + ' 张'));
        row.button.setAttribute('aria-label', title + ' · 机身 ' + row.camera.slice(0, 6) +
          ' · ' + row.points.length + ' 张，查看同步照片');
        row.button.disabled = !tracks.some((r) => r.camera !== row.camera && r.basis === row.basis);
        press(row.button, false);
        bars.append(row.button);
      }
    }
  }
  function reset() {
    pending = activeTrack = null;
    tiles.replaceChildren();
    for (const row of tracks) press(row.button, false);
    cancel.hidden = prev.hidden = next.hidden = true;
    undo.hidden = !input.value.trim();
    note.textContent = tracks.every((row) => row.button.disabled)
      ? '未找到时钟类型一致的两台机身。请先检查时区。'
      : '点选机身，再选两台相机拍下的同一瞬间。建议在拍摄开头和结尾各配一对。';
  }
  function choose(track) {
    activeTrack = track;
    for (const row of tracks) press(row.button, row === track);
    cancel.hidden = false;
    page(0);
  }
  function pair(point) {
    const row = records[point.i];
    if (!pending) {
      pending = point;
      const options = tracks.filter((r) => r.camera !== row.camera && r.basis === point.basis);
      if (options.length === 1) choose(options[0]);
      else page(start);
      return;
    }
    if (point.basis !== pending.basis || row.camera === records[pending.i].camera) {
      note.textContent = '请换到另一台时钟类型相同的机身，或取消选点。';
      return;
    }
    const pair = (pending.i + 1) + ' ' + (point.i + 1);
    input.value = [input.value.trim(), pair].filter(Boolean).join('\n');
    input.dispatchEvent(new Event('input'));
    note.textContent = '已添加 #' + pair.replace(' ', ' 与 #') + '。至少两对后点「预览对齐」。';
    undo.focus({ preventScroll: true });
  }
  function page(offset) {
    start = offset;
    const points = activeTrack.points;
    prev.hidden = next.hidden = points.length <= 6;
    prev.disabled = start === 0;
    next.disabled = start + 6 >= points.length;
    note.textContent = (pending ? '已选 #' + (pending.i + 1) + ' · 请选择参考机身的对应照片' : '请选择待校准照片') +
      '　' + (start + 1) + '–' + Math.min(points.length, start + 6) + ' / ' + points.length;
    tiles.replaceChildren();
    for (const point of points.slice(start, start + 6)) {
      const row = records[point.i];
      const b = button('', () => pair(point));
      b.append(img(point.i), node('span', '#' + (point.i + 1) + ' · ' + row.clock.slice(-8)),
        node('small', row.name));
      b.title = row.name + ' · ' + row.clock + (row.zone || '');
      tiles.append(b);
    }
  }
  box.addEventListener('reset-preview', () => {
    if (applied) {
      applied = false;
      render();
    }
    reset();
  });
  render();
  reset();
}

function sourceRelink(batch, afterApply) {
  const panel = node('details', null, 'sourceRelink');
  const label = node('label', '移动后的原片目录');
  const path = node('input');
  path.type = 'text';
  path.placeholder = '/Volumes/… 或 ~/Pictures';
  path.autocomplete = 'off';
  label.append(path);
  const status = node('small');
  status.setAttribute('role', 'status');
  const rows = node('div');
  let seq = 0;
  const reasons = {
    recipe: '调色配方已改变', changed: '内容已改变', missing: '缺失或路径不符',
    unavailable: '读取失败', unstable: '文件正在变化', match: '内容与配方一致', linked: '已重联',
  };
  function reset() {
    ++seq;
    rows.replaceChildren();
    status.textContent = '';
    preview.disabled = !path.value.trim();
    path.disabled = false;
  }
  const preview = button('检查原片', async () => {
    reset();
    const turn = seq, rev = job.revision, id = job.id;
    const folder = path.value.trim();
    const visible = () => panel.isConnected && panel.open && turn === seq && job?.id === id;
    const current = () => visible() && job.revision === rev;
    preview.disabled = true;
    status.textContent = '正在逐张核对内容和配方…';
    try {
      const result = await api('relinkPreview', { batch, folder });
      if (!current()) return;
      const options = [], entries = [];
      const differences = result.rows.filter((r) => !['match', 'linked'].includes(r.status));
      const sameSize = differences.filter((r) =>
        r.status === 'changed' && r.candidateBytes === r.originalBytes).length;
      const matches = result.rows.filter((r) => r.status === 'match');
      const sample = new Set([0, Math.floor(matches.length / 2), matches.length - 1]
        .map((i) => matches[i]?.ref).filter(Boolean));
      const sampleRefs = new Set([...sample, ...differences.map((r) => r.ref)]);
      const filters = node('div', null, 'relinkFilters');
      filters.setAttribute('role', 'group');
      filters.setAttribute('aria-label', '重联核对范围');
      const overview = node('p', '已逐张核对 ' + result.rows.length + ' 张 · ' +
        differences.length + ' 张需处理' + (sameSize ? ' · 其中 ' + sameSize + ' 张同大小异片' : ''));
      rows.append(overview, filters);
      const tabs = [];
      let scope = 'all';
      for (const [key, label, n] of [
        ['all', '全部', result.rows.length], ['issues', '只看差异', differences.length],
        ['sample', '差异与抽样', sampleRefs.size], ['ready', '可重联', matches.length],
      ]) {
        if (!n || (key === 'sample' && (n >= result.rows.length || !sample.size))) continue;
        const tab = button(label + ' ' + n, () => {
          scope = key;
          count();
        });
        tab.dataset.range = key;
        filters.append(tab);
        tabs.push(tab);
      }
      const apply = button('重联勾选原片', async () => {
        if (!current() || apply.disabled) return;
        const accept = options.filter((b) => b.checked).map((b) => b.value);
        apply.disabled = path.disabled = preview.disabled = true;
        for (const b of [...options, ...tabs]) b.disabled = true;
        status.textContent = '正在复核本批次…';
        try {
          await mutate('relinkApply', { batch, folder, token: result.token, accept, confirm: true });
        } catch (err) {
          if (visible()) {
            reset();
            status.textContent = err.message + '。请重新核对，未自动重试。';
          }
          return;
        }
        if (visible()) await afterApply();
      });
      function count() {
        const n = options.filter((c) => c.checked).length;
        for (const tab of tabs) tab.setAttribute('aria-pressed', String(tab.dataset.range === scope));
        let hidden = 0;
        for (const {row, line, pick} of entries) {
          line.hidden = scope === 'issues' ? ['match','linked'].includes(row.status) :
            scope === 'ready' ? row.status !== 'match' :
            scope === 'sample' ? !sampleRefs.has(row.ref) : false;
          if (line.hidden && pick.checked) hidden++;
        }
        apply.disabled = !n || !!hidden;
        status.textContent = '可重联 ' + options.length + ' / ' + result.rows.length + ' 张 · 已勾选 ' + n + ' 张' +
          (hidden ? ' · 有 ' + hidden + ' 张已选照片未显示，请切回全部再确认。' : '') +
          (scope === 'sample' ? ' · 显示全部差异及可重联的首、中、末张。' : '');
      }
      for (const row of result.rows) {
        const line = node('label', null, 'pcCheck');
        const pick = node('input');
        pick.type = 'checkbox';
        pick.value = row.ref;
        pick.disabled = row.status !== 'match';
        if (!pick.disabled) options.push(pick);
        pick.onchange = count;
        const equal = row.status === 'changed' && row.originalBytes === row.candidateBytes;
        const entry = node('span', job.rows[row.i].name + ' · ' +
          (equal ? '大小相同，内容已改变' : reasons[row.status]));
        if (equal) line.classList.add('sameLengthConflict');
        entries.push({row, line, pick});
        const candidate = row.candidateBytes == null ? '无法读取' : row.candidateBytes.toLocaleString() + ' 字节';
        const oldSize = row.originalBytes == null ? '大小未知' : row.originalBytes.toLocaleString() + ' 字节';
        entry.append(node('small', '原清单 ' + oldSize + ' · 新目录 ' +
          candidate + (row.recipeChanged ? ' · 配方已改动' : '')));
        line.append(pick, entry);
        rows.append(line);
      }
      rows.append(apply);
      count();
    } catch (err) {
      if (current()) status.textContent = err.message;
    } finally {
      if (visible()) {
        if (!current()) {
          reset();
          status.textContent = '项目已变化，请重新检查。';
        } else preview.disabled = false;
      }
    }
  });
  panel.append(node('summary', '重联本批原片'), label,
    node('small', '与交接时的原片和配方逐张比对。保持原文件名和子目录结构，仅更新所选引用，可撤销。'),
    preview, status, rows);
  path.oninput = reset;
  panel.ontoggle = () => {
    if (!panel.open) {
      path.value = '';
      reset();
    }
  };
  reset();
  return panel;
}

// Deliberately scoped to a single validated worksheet. Never persist identities,
// notes, file names or the reviewer's private self-assessment in the project.
function eventTimeStudy(host, report, valid) {
  const groups = new Map(), people = new Set(), photos = new Set();
  for (const task of report.tasks) {
    if (!groups.has(task.stage)) groups.set(task.stage, {
      name: task.stage, people: new Set(), photos: new Map(), gap: 0, seen: new Set(),
      ms: 0, revisits: 0, fatigue: null, marks: new Map(), position: 0,
    });
    const part = groups.get(task.stage);
    part.gap += task.short;
    for (const id of task.members?.map(m => m.id) ?? [task.identity]) {
      part.people.add(id);
      people.add(id);
    }
    for (const row of task.candidates) {
      part.photos.set(row.i, true);
      photos.add(row.i);
    }
  }
  const stages = [...groups.values()];
  for (const group of stages) group.photos = [...group.photos.keys()].sort((a,b) => a-b);
  const panel = node('details', null, 'eventStudy');
  panel.id = 'eventStudy';
  const title = node('summary', '分环节计时 · ' + stages.length + (report.wedding ? ' 个环节' : ' 个场次'));
  const select = node('select'), label = node('label', report.wedding ? '婚礼环节' : '赛事场次');
  select.id = 'studyStage';
  for (const [i, part] of stages.entries()) select.add(new Option(part.name, i));
  label.append(select);
  const overview = node('p', '本表共 ' + people.size + ' 个人物代号 · ' + photos.size + ' 张不同候选。' +
    '仅记录本次复盘，切换窗口自动暂停。改表或关闭现场面板将清空。');
  const summary = node('div',null,'studyStats'), frame = node('div',null,'studyFrame');
  const note = node('p');
  note.id = 'studyNote';
  note.setAttribute('role','status');
  const clock = node('strong','00:00');
  clock.id = 'studyClock';
  clock.setAttribute('role','timer');
  const toggle = button('开始计时', () => running ? pause() : start());
  toggle.id = 'studyToggle';
  const back = button('上一张', () => move(-1)), next = button('下一张', () => move(1));
  const marks = new Map();
  const actions = node('div',null,'studyActions');
  for (const [key,name] of [['miss','标记漏选'],['redo','标记返工']]) {
    const mark = button(name, () => {
      if (!live() || !loaded) return;
      const i = current.photos[current.position], entry = current.marks.get(i) || new Set();
      if (entry.has(key)) entry.delete(key);
      else entry.add(key);
      current.marks.set(i,entry);
      render();
    });
    mark.id = key === 'miss' ? 'studyMiss' : 'studyRedo';
    marks.set(key,mark);
    actions.append(mark);
  }
  const rating = node('select'), question = node('label','本环节疲劳感 · 自评');
  rating.id = 'studyFatigue';
  for (const [n,option] of ['未填写','1 · 轻松','2 · 略累','3 · 一般','4 · 较累','5 · 需休息'].entries())
    rating.add(new Option(option,n));
  rating.onchange = () => {
    if (live()) current.fatigue = Number(rating.value) || null;
  };
  question.append(rating);
  const output = button('导出匿名统计', () => {
    if (!live()) return;
    pause();
    download({
      schema:'pixcull.study.v1', kind:report.wedding ? 'wedding' : 'sport',
      identities:people.size, candidates:photos.size,
      stages:stages.map((part,i)=>({number:i+1, ...metrics(part)})),
    }, 'PixCull-Review-' + (report.wedding ? 'Wedding' : 'Sport'));
    note.textContent = '已生成本表统计。环节按菜单次序编号，不含照片、人物代号或自定义名称。';
  });
  output.id = 'studyExport';
  const controls = node('div',null,'studyActions');
  controls.append(toggle,clock);
  const navigation = node('div',null,'studyActions');
  navigation.append(back,next);
  panel.append(title,overview,label,controls,summary,frame,navigation,actions,note,question,
    node('small','重看指再次打开同一环节的候选。漏选和返工由你标记，再按一次可撤回。数字不改变判片或交付权限。'),output);
  host.append(panel);
  let current = stages[0], running = false, since = 0, timer, token = 0, loaded = false, disposed = false;
  const sheet = $('fieldSheet'), desk = $('eventDesk');
  function live() {
    return !disposed && valid() && panel.isConnected && sheet.open && desk.open && panel.open && !document.hidden;
  }
  function elapsed(part) {
    return part.ms + (part === current && running ? Math.max(0,performance.now()-since) : 0);
  }
  function metrics(part) {
    const counts = [...part.marks.values()];
    return {
      identities:part.people.size, candidates:part.photos.length, gap:part.gap,
      viewed:part.seen.size, revisits:part.revisits,
      missed:counts.filter(x=>x.has('miss')).length, rework:counts.filter(x=>x.has('redo')).length,
      fatigue:part.fatigue, elapsedMs:Math.round(elapsed(part)),
    };
  }
  function tick() {
    if (running && !live()) return pause();
    const sec = Math.floor(elapsed(current)/1000);
    clock.textContent = [Math.floor(sec/60),sec%60].map(x=>String(x).padStart(2,'0')).join(':');
  }
  function pause() {
    if (!running) return;
    current.ms = elapsed(current);
    running = false;
    clearInterval(timer);
    toggle.textContent = '继续计时';
    press(toggle,false);
    tick();
  }
  function start() {
    if (!live() || running) return;
    since = performance.now();
    running = true;
    toggle.textContent = '暂停计时';
    press(toggle,true);
    timer = setInterval(tick,500);
  }
  function render() {
    const s = metrics(current);
    summary.replaceChildren();
    for (const [key,text] of [
      ['人物',s.identities],['已看',s.viewed+' / '+s.candidates],['清单缺口',s.gap],
      ['重看',s.revisits],['漏选标记',s.missed],['返工标记',s.rework],
    ]) {
      const box = node('div');
      box.append(node('small',key),node('strong',text));
      summary.append(box);
    }
    back.disabled = current.position === 0;
    next.disabled = current.position + 1 >= current.photos.length;
    const entry = current.marks.get(current.photos[current.position]);
    for (const [key,mark] of marks) {
      mark.disabled = !loaded;
      press(mark,entry?.has(key));
    }
    rating.value = current.fatigue || 0;
    tick();
  }
  function load() {
    const turn = ++token, i = current.photos[current.position];
    loaded = false;
    render();
    frame.replaceChildren();
    if (i == null) {
      note.textContent = '本环节还没有候选。可记录核对时长和疲劳感。';
      return;
    }
    note.textContent = '正在打开候选…';
    const picture = img(i,true);
    picture.alt = '候选原片 ' + (i+1);
    picture.onload = () => {
      if (turn !== token || !live()) return;
      if (current.seen.has(i)) current.revisits++;
      current.seen.add(i);
      loaded = true;
      note.textContent = '第 ' + (i+1) + ' 张原片 · 本环节 ' + (current.position+1) + ' / ' + current.photos.length;
      render();
    };
    picture.onerror = () => {
      if (turn !== token || !live()) return;
      pause();
      note.textContent = '预览不可用，未计入已看。请检查原片。';
      const retry = button('重新加载', load);
      frame.replaceChildren(retry);
      retry.focus({preventScroll:true});
    };
    frame.append(picture);
  }
  function move(delta) {
    const target = current.position + delta;
    if (!live() || target<0 || target>=current.photos.length) return;
    current.position=target;
    load();
  }
  select.onchange = () => {
    if (!live()) return;
    pause();
    current = stages[select.selectedIndex];
    toggle.textContent = current.ms ? '继续计时' : '开始计时';
    load();
  };
  function onVisibility() {
    if (!live()) pause();
    else if (!loaded) load();
  }
  const events = new AbortController(), options = {signal:events.signal};
  panel.addEventListener('toggle',onVisibility,options);
  desk.addEventListener('toggle',onVisibility,options);
  document.addEventListener('visibilitychange',onVisibility,options);
  window.addEventListener('blur',pause,options);
  panel.addEventListener('keydown', e => {
    if (e.target.tagName === 'SELECT' || e.metaKey || e.ctrlKey || e.altKey) return;
    if (e.key === 'ArrowRight' || e.key === 'ArrowLeft') {
      e.preventDefault();
      move(e.key==='ArrowRight'?1:-1);
    }
  },options);
  return () => {
    disposed = true;
    ++token;
    pause();
    events.abort();
    panel.remove();
  };
}

// Keep the worksheet transient. It is not a release or an identification service.
(() => {
  const sheet = $('fieldSheet'), desk = $('eventDesk'), kind = $('eventKind'),
    roster = $('eventRoster'), picks = $('eventChoices'), flashes = $('eventFlashes'),
    cap = $('eventLimit'), run = $('eventReview'), results = $('eventResults'),
    summary = $('eventSummary'), status = $('eventStatus');
  const file = $('eventFile'), fileNote = $('eventFileNote');
  const importHelp = fileNote.textContent, rosterChecks = new Map(), activeCrops = new Set();
  let generation = 0, importTurn = 0, proofTurn = 0, previous = kind.value, clearStudy;
  $('mediaGuard').onclick = async () => {
    const enabled = !job.mediaGuard, id = job.id, control = $('mediaGuard');
    const message = enabled ? '开启后，本项目的常规输出、图层、商品、侧车、普通交接和迁移将被阻止。'
      : '关闭后，普通输出不再受赛事名册限制。';
    if (!confirm(message + '已批准的清单和待核对方案需要重新确认。继续？')) return;
    control.disabled = true;
    reset();
    text('mediaGuardStatus', '正在保存…');
    try {
      await mutate('mediaGuard', { enabled, confirm: true, itemOrder: job.itemOrder });
      if (sheet.open && job?.id === id) {
        reset();
        text('mediaGuardStatus', '已保存到本项目。请重新核对候选。');
      }
    } catch (error) {
      if (sheet.open && job?.id === id) text('mediaGuardStatus', error.message + ' 请重开项目核对。');
    } finally { control.disabled = false; }
  };
  const wedding = () => kind.value === 'wedding';
  function reset(message = '') {
    ++generation;
    ++importTurn;
    file.disabled = false;
    if (fileNote.textContent === '正在本机读取…') fileNote.textContent = importHelp;
    clearStudy?.();
    for (const detach of activeCrops) detach();
    clearStudy = null;
    results.replaceChildren();
    summary.replaceChildren();
    status.textContent = message;
    run.disabled = picks.readOnly;
    desk.removeAttribute('aria-busy');
  }
  function describe() {
    $('eventFamily').hidden = !wedding();
    $('eventWindowLabel').hidden = $('eventReduction').hidden = wedding();
    text('eventFormat', wedding()
      ? '任务,环节,主机,副机,亲属代号,称谓,最低,优先级。可选不可重拍、重要或普通。'
      : '任务,场次,组别,道次,号码,选手代号,最低,权限。可选已授权、待确认、未成年或禁发。可选末两列为棒次、原号码。重赛请另编任务。');
    text('eventStates', '意见为入选、备选、撤回或驳回。驳回需备注。' + (wedding()
      ? '状态为在场、缺席、闭眼、遮挡、背影或未知。'
      : '号码由人工核对。状态为已核号、待核号、遮挡、未识别、逆光、侧身、多人同框或同框待核。动作可选起跑、途中、腾空、交接、冲线或其他。'));
  }
  function clear() {
    rosterChecks.clear();
    roster.value = picks.value = flashes.value = $('eventReductions').value = file.value = '';
    fileNote.textContent = importHelp;
    $('eventFamily').open = $('eventFlashDesk').open = false;
    $('eventReduction').open = false;
    picks.readOnly = false;
    $('eventResetChoices').hidden = true;
    cap.value = '0';
    $('eventWindow').value = '3';
    reset();
    describe();
  }
  sheet.addEventListener('close', () => {
    desk.open = false;
    kind.value = previous = 'wedding';
    text('mediaGuardStatus', '');
    clear();
  });
  kind.onchange = () => {
    if ((roster.value || picks.value || flashes.value) && !confirm('切换类型会清空本场临时表格，继续？')) {
      kind.value = previous;
      return;
    }
    previous = kind.value;
    clear();
  };
  for (const el of [picks, flashes, cap, $('eventWindow'), $('eventReductions')]) el.oninput = () => reset();
  roster.oninput = () => {
    rosterChecks.clear();
    fileNote.textContent = importHelp;
    $('eventReductions').value = '';
    reset();
    if (picks.value) {
      picks.readOnly = true;
      run.disabled = true;
      $('eventResetChoices').hidden = false;
      status.textContent = '名册已变。旧意见仍可复制，请先清除，再按新场次填入。';
    }
  };
  file.onchange = async () => {
    const item = file.files?.[0];
    file.value = '';
    if (!item) return;
    const id = job.id, turn = ++importTurn, revision = job.revision;
    const current = () => sheet.open && job?.id === id && job.revision === revision &&
      importTurn === turn;
    file.disabled = true;
    fileNote.textContent = '正在本机读取…';
    try {
      if (!/\.csv$/i.test(item.name) || item.size > 1500000)
        throw Error('请选用不超过 1.5 MB 的 CSV。');
      const bytes = await item.arrayBuffer();
      if (!current()) return;
      let data;
      try { data = new TextDecoder('utf-8', {fatal:true}).decode(bytes).trim(); }
      catch (_) { throw Error('请将表格另存为 UTF-8 CSV 后重试。'); }
      if (!data || data.length > 500000 || data.includes('\0'))
        throw Error('文件为空、过长或含无效字符。');
      if (roster.value && !confirm('替换当前任务表？旧意见仍可复制，需清除后重新核对。')) {
        fileNote.textContent = '已保留原任务表。';
        return;
      }
      roster.value = data;
      roster.oninput();
      fileNote.textContent = '已填入本机表格。请检查列顺序，再核对候选。';
      roster.focus();
    } catch (err) {
      if (current()) fileNote.textContent = err.name === 'Error' ? err.message : '读取失败，请重选或粘贴 CSV。';
    } finally {
      if (turn === importTurn) {
        file.disabled = false;
        if (fileNote.textContent === '正在本机读取…') fileNote.textContent = importHelp;
      }
    }
  };
  $('eventResetChoices').onclick = () => {
    if (!confirm('清除旧名册的候选意见？清除后请按新任务代号重新填入。')) return;
    picks.value = '';
    picks.readOnly = false;
    $('eventResetChoices').hidden = true;
    reset();
    picks.focus();
  };
  $('eventExample').onclick = () => {
    if ((roster.value || picks.value || flashes.value) && !confirm('用示例替换本场临时输入？')) return;
    clear();
    roster.value = wedding()
      ? 'W1,合影,A,B,F1,母亲,1,重要\nW2,誓言,A,B,P1,新人,1,不可重拍\nW3,合影,A,B,F2,母亲,1,重要'
      : 'S1,预赛,甲组,3,007,P1,2,已授权\nS2,重赛,甲组,3,007,P2,1,未成年';
    picks.value = wedding()
      ? 'W1,1,A,LEAD,入选,闭眼,,,待补\nW1,2,B,SIDE,入选,在场,,,\nW2,3,B,SIDE,备选,在场,,,'
      : 'S1,1,A,LEAD,入选,已核号,起跑,P1,\nS1,2,B,SIDE,入选,已核号,冲线,P2,\nS2,3,A,LEAD,备选,待核号,腾空,P2,';
    status.textContent = '示例借用项目第 1–3 张演示核查流程，不代表实际照片内容。';
    roster.focus();
  };
  describe();
  function inspectBib(task, row, valid) {
    const holder=node('details',null,'eventCrop');
    const area=node('div',null,'bibSource'), picture=node('img'), marker=node('span',null,'bibBounds');
    picture.alt='第 '+(row.i+1)+' 张原片预览';
    marker.setAttribute('aria-hidden','true');
    area.append(picture,marker);
    const controls=node('div',null,'bibControls'), canvas=node('canvas');
    canvas.setAttribute('aria-label','核号区域与候选位置');
    const feedback=node('small'), matches=node('div',null,'bibMatches');
    feedback.setAttribute('role','status');
    const input=node('input'), label=node('label','人工读号 · 保留前导零');
    input.autocomplete='off';
    input.maxLength=40;
    label.append(input);
    const sliders=[];
    let request, rect, ready=false, suggested=false;
    input.addEventListener('input',()=>{ suggested=false; });
    const live=()=>valid() && holder.isConnected && holder.open;
    function discard() {
      request?.abort();
      request=null;
      matches.replaceChildren();
      if (suggested) input.value='';
      suggested=false;
      feedback.textContent='';
    }
    function draw(findings=[]) {
      const [x,y,w,h]=rect.map(n=>n/10000);
      const iw=picture.naturalWidth, ih=picture.naturalHeight;
      const scale=Math.min(1,960/Math.max(iw*w,ih*h));
      canvas.width=Math.max(1,Math.round(iw*w*scale));
      canvas.height=Math.max(1,Math.round(ih*h*scale));
      const ctx=canvas.getContext('2d');
      ctx.drawImage(picture,iw*x,ih*y,iw*w,ih*h,0,0,canvas.width,canvas.height);
      for (const match of findings) {
        const [a,b,c,d]=match.rect, box=[a*canvas.width,b*canvas.height,c*canvas.width,d*canvas.height];
        ctx.strokeStyle='#211505';
        ctx.lineWidth=5;
        ctx.strokeRect(...box);
        ctx.strokeStyle='#ffcb69';
        ctx.lineWidth=3;
        ctx.strokeRect(...box);
      }
    }
    const scan=button('本机读取号码',async()=>{
      if (!ready || !live() || request) return;
      discard();
      draw();
      const pending=new AbortController();
      request=pending;
      scan.disabled=true;
      feedback.textContent='只读取当前选区，不改变名册或收件人…';
      const current=()=>live() && request===pending;
      try {
        const data=await api('eventBib',{index:row.i, evidence:row.evidence, itemOrder:job.itemOrder,rect},
          pending.signal);
        if (!current()) return;
        draw(data.candidates);
        const concern=['逆光','侧身','遮挡','多人同框','同框待核'].includes(row.state) ? row.state : '';
        const uncertain=[concern,data.caution].filter(Boolean).join(' · ');
        feedback.textContent=uncertain ? '未识别 · '+uncertain+'。请对照原图手动核号。' :
          data.candidates.length ? '候选仅供核对。先选择或修改，再写入本场。' : '未识别 · 请调整区域或手动核号。';
        for (const match of data.candidates) {
          if (uncertain || match.text!==task.scope[2] || task.similar?.length ||
            task.warnings?.length || data.candidates.length>1) {
            matches.append(node('small',match.text + ' · 请核对完整号码与前导零后手动输入','eventIssue'));
            continue;
          }
          const use=button(match.text+' · 与名册一致',()=>{
            if (!live() || !use.isConnected) return;
            input.value=match.text;
            suggested=true;
            input.focus();
          });
          matches.append(use);
        }
      } catch (err) {
        if (current()) feedback.textContent=err.message;
      } finally {
        if (current()) {
          request=null;
          scan.disabled=!ready;
        }
      }
    });
    scan.className='bibRead';
    scan.disabled=true;
    function position() {
      discard();
      const size=+sliders[2].value;
      const offsets=sliders.slice(0,2).map(el=>(100-size)*Number(el.value));
      rect=[...offsets,size*100,size*100];
      const [x,y]=offsets;
      Object.assign(marker.style,{left:x/100+'%',top:y/100+'%',width:size+'%',height:size+'%'});
      scan.disabled=!ready;
      if (ready) draw();
    }
    for (const axis of ['水平位置','垂直位置','区域大小']) {
      const field=node('label',axis), slider=node('input');
      slider.type='range';
      slider.min=axis==='区域大小'?'10':'0';
      slider.value=axis==='区域大小'?'100':'50';
      slider.oninput=position;
      sliders.push(slider);
      field.append(slider);
      controls.append(field);
    }
    picture.onload=()=>{
      if (!live()) return;
      ready=true;
      position();
    };
    picture.onerror=()=>{
      if (!live()) return;
      ready=false;
      scan.disabled=true;
      canvas.width=1;
      feedback.textContent='原片预览不可用，请检查连接后重新展开。';
    };
    const detach=()=>{
      discard();
      ready=false;
      picture.removeAttribute('src');
      canvas.width=canvas.height=1;
      scan.disabled=true;
      activeCrops.delete(detach);
    };
    holder.ontoggle=()=>{
      if (!live()) return detach();
      activeCrops.add(detach);
      position();
      picture.src='/studio/original/'+job.id+'/'+row.i;
    };
    holder.append(node('summary','放大核号'),area,controls,canvas);
    if (!row.worksheet) {
      holder.append(node('small','多位摄影师提交了意见，请先核对各自记录。'));
      return holder;
    }
    const save=button('写入本场候选表',()=>{
      if (!live() || picks.readOnly) return;
      const value=input.value.trim();
      if (!/^[A-Za-z0-9_-]{1,40}$/.test(value)) {
        feedback.textContent='请使用英数、下划线或连字符。';
        return;
      }
      const [by,camera,vote,prior,phase,recipient,note]=row.worksheet;
      const same=value===task.scope[2], shared=['多人同框','同框待核'].includes(prior);
      const state=shared?prior:same?'已核号':'待核号';
      if (!confirm(task.stage+' / '+task.scope[1]+' · '+task.key+' 第 '+(row.i+1)+' 张，确认读号 '+value+'？'+
        (same?'号码一致。':'与名册不同，不自动改派。')+(shared?'保留同框限制。':''))) return;
      appendOpinion([task.key,row.i+1,camera,by,vote,state,phase,recipient,
        ('人工读号 '+value+' '+note).slice(0,100)],'已追加本场意见，重新核对后生效。');
    });
    // The visible action keeps manual entry available without an OCR runtime.
    holder.append(label,save,scan,feedback,matches);
    return holder;
  }
  function appendOpinion(fields,message) {
    const line=fields.map(v=>'"'+String(v).replaceAll('"','""')+'"').join(',');
    picks.value=(picks.value.trimEnd()+'\n'+line).trimStart();
    reset(message);
    run.focus();
  }
  const worksheet = () => ({
    kind: kind.value, roster: roster.value, choices: picks.value, flashes: flashes.value,
    rosterChecks: [...rosterChecks.values()],
    reductions: $('eventReductions').value, window: Number($('eventWindow').value),
    cap: cap.value === '' ? null : Number(cap.value), itemOrder: job.itemOrder,
  });
  function raceTrack(task,valid,locate) {
    const desk=node('details',null,'sportTrack');
    const timeline=new Map();
    const rows=task.candidates;
    for (const row of rows) {
      const key=row.burst?.group ?? 0;
      if (!timeline.has(key)) timeline.set(key,[]);
      timeline.get(key).push(row);
    }
    const groups=[...timeline.keys()].sort((a,b)=>a && b ? a-b : b-a);
    desk.append(node('summary','连拍轨迹与补帧 · '+(groups.filter(Boolean).length)+' 个时间窗'));
    const list=node('div',null,'raceFrames'), choose=node('select');
    choose.setAttribute('aria-label','选择连拍时间窗');
    function renderWindow() {
      if (!valid()) return;
      list.replaceChildren();
      const batch=timeline.get(+choose.value) || [];
      for (const row of batch) {
        const label=(row.burst ? '+'+row.burst.seconds+' 秒' : '未归组')+' · '+row.camera+
          ' · 第 '+(row.i+1)+' 张 · '+row.phase+' · '+row.state;
        list.append(button(label,()=>{if(valid()) locate(row.i);}));
      }
    }
    for (const group of groups) {
      const batch=timeline.get(group);
      batch.sort((a,b)=>(a.burst?.seconds??0)-(b.burst?.seconds??0)||a.i-b.i);
      choose.add(new Option((group?'时间窗 '+group+' · '+batch[0].timeBase:'缺少统一时钟')+
        ' · '+batch.length+' 张', group));
    }
    choose.onchange=renderWindow;
    if (groups.length) desk.append(choose,list);
    const fields=node('div',null,'raceFields');
    const i=node('input'), camera=node('input'), by=node('input'), phase=node('select');
    const stage=node('div',null,'raceProof'), hint=node('small');
    hint.setAttribute('role','status');
    i.type='number'; i.min=1; i.max=job.rows.length; i.step=1;
    camera.maxLength=40;by.maxLength=24;
    for (const name of ['起跑','途中','腾空','交接','冲线','其他']) phase.add(new Option(name,name));
    for (const [input,title] of [[i,'补入原片序号'],[camera,'机位'],[by,'摄影师代号'],[phase,'动作相位']]) {
      const label=node('label',title);
      input.autocomplete='off';
      label.append(input);
      fields.append(label);
    }
    let loaded=null;
    const clearFrame=()=>{
      stage.replaceChildren();
      loaded=null;
      add.disabled=true;
    };
    const check=button('查看漏帧',()=>{
      if (!valid() || !desk.open) return;
      clearFrame();
      const frame=Number(i.value)-1;
      if (!i.validity.valid || frame<0 || frame>=job.rows.length || !Number.isInteger(frame)) {
        hint.textContent='输入 1 至 '+job.rows.length+' 的项目原片序号。';
        return;
      }
      if (rows.some(row=>row.i===frame)) {
        hint.textContent='此任务已有这张照片，不能重复补入。';
        return;
      }
      const photo=img(frame);
      photo.alt='待补第 '+(frame+1)+' 张';
      photo.addEventListener('load',()=>{
        if (!valid() || !photo.isConnected || !desk.open) return;
        loaded=frame;
        add.disabled=false;
        hint.textContent='核实第 '+(frame+1)+' 张，只会加入本场待核备选。';
      });
      photo.addEventListener('error',()=>{
        if (valid() && photo.isConnected) hint.textContent='漏帧不可读，请检查原片后重试。';
      });
      stage.append(photo);
      hint.textContent='正在读取第 '+(frame+1)+' 张…';
    });
    const add=button('补为待核备选',()=>{
      if (!valid() || !desk.open || loaded===null || loaded!==Number(i.value)-1 || picks.readOnly) return;
      if (!/^[a-zA-Z0-9_-]{1,24}$/.test(by.value.trim()) || !camera.value.trim() ||
        /[\x00-\x1f\x7f]/.test(camera.value)) {
        hint.textContent='请填写机位和摄影师代号，代号限英数、下划线和连字符。';
        return;
      }
      if (!confirm(task.stage+' / '+task.scope[1]+' · '+task.identity+'，补入第 '+(loaded+1)+' 张？不会直接入选。')) return;
      appendOpinion([task.key,loaded+1,camera.value.trim(),by.value.trim(),'备选','待核号',phase.value,
        task.identity,'手工补帧'],'已补入待核备选，请核对号码与机位。');
      run.click();
    });
    i.oninput=()=>{clearFrame();hint.textContent='';};
    add.disabled=true;
    desk.append(fields,check,stage,hint,add);
    desk.ontoggle=()=>{
      if (desk.open) renderWindow();
      else {clearFrame(); hint.textContent='';}
    };
    return desk;
  }

  function raceDetail(photo) {
    // Bounded central patch; compare within a composition, never rank by motion.
    const pad=node('canvas'), w=photo.naturalWidth,h=photo.naturalHeight;
    const size=Math.min(w,h);
    const n=pad.width=pad.height=Math.min(160,size);
    if(n<16) return '区域太小';
    const ctx=pad.getContext('2d',{willReadFrequently:true});
    ctx.drawImage(photo,(w-size)/2,(h-size)/2,size,size,0,0,n,n);
    const rgb=ctx.getImageData(0,0,n,n).data, luma=new Uint8Array(n*n);
    for(let j=0;j<luma.length;j++)
      luma[j]=(77*rgb[j*4]+150*rgb[j*4+1]+29*rgb[j*4+2])>>8;
    let total=0;
    for(let y=1;y<n-1;y++) for(let x=1;x<n-1;x++) {
      const j=y*n+x;
      total+=Math.abs(4*luma[j]-luma[j-1]-luma[j+1]-luma[j-n]-luma[j+n]);
    }
    return '中心边缘强度 '+(total/(n-2)**2).toFixed(1);
  }
  function racePhase(task,valid) {
    const desk=node('details',null,'sportPhase');
    const group=node('select'),grid=node('div',null,'angleColumns');
    const note=node('small');
    note.setAttribute('role','status');
    group.setAttribute('aria-label','对照动作相位');
    const phases=[...new Set(task.candidates.map(row=>row.phase))];
    for (const phase of phases) group.add(new Option(phase,phase));
    group.value=phases.find(phase=>task.candidates.filter(r=>r.phase===phase).length>1) || phases[0];
    const lanes=['动作峰值候选','清晰度备选'].map((title,k)=>{
      const lane=node('div'),label=node('label',title),select=node('select');
      const canvas=node('div',null,'anglePreview'), details=node('small'), strength=node('small');
      label.append(select);
      lane.append(label,canvas,details,strength);
      grid.append(lane);
      select.onchange=()=>show(k);
      return {select,canvas,details,strength,title};
    });
    const caption=r=>'第 '+(r.i+1)+' 张 · '+r.camera+' · '+r.vote;
    function show(k) {
      if (!desk.open || !valid()) return;
      const lane=lanes[k], index=lane.select.selectedIndex;
      const row=task.candidates[+lane.select.value];
      lane.canvas.replaceChildren();
      lane.strength.textContent='';
      if (index<0 || !row || !lane.select.value) {
        lane.canvas.append(node('span','尚无第二帧'));
        lane.details.textContent='可从连拍轨迹补入。';
        return;
      }
      const picture=node('img');
      picture.alt=lane.title+' · '+caption(row);
      lane.details.textContent=row.phase+' · '+row.state+' · '+(row.voices.map(v=>v.note).filter(Boolean).join(' / ') || row.vote);
      picture.onload=()=>{
        if (valid() && picture.isConnected) lane.strength.textContent=raceDetail(picture);
      };
      picture.onerror=()=>{
        if (valid() && picture.isConnected) lane.strength.textContent='预览不可用，重开对照可重试。';
      };
      lane.canvas.append(picture);
      picture.src='/studio/original/'+job.id+'/'+row.i;
      note.textContent=lanes[0].select.value===lanes[1].select.value?'正在查看同一帧，请换一张对照。':
        '相位与峰值由你判定。中心边缘强度仅供相近构图参考，不依速度或数值淘汰。';
    }
    function load() {
      if(!desk.open || !valid()) return;
      const candidates=task.candidates.map((r,i)=>({r,i})).filter(v=>v.r.phase===group.value);
      const prime=candidates.find(v=>v.r.vote==='入选') || candidates[0];
      const other=candidates.find(v=>v!==prime && v.r.vote==='备选') || candidates.find(v=>v!==prime);
      for (const [k,lane] of lanes.entries()) {
        lane.select.replaceChildren();
        if (k && !other) lane.select.add(new Option('无备选',''));
        for (const {r,i} of candidates) lane.select.add(new Option(caption(r),String(i)));
        lane.select.value=k ? (other?String(other.i):'') : String(prime.i);
        lane.select.disabled=k===1&&!other;
      }
      note.textContent='';
      show(0);
      show(1);
    }
    group.onchange=load;
    desk.ontoggle=()=>{
      if (desk.open) load();
      else for(const lane of lanes) lane.canvas.replaceChildren();
    };
    desk.append(node('summary','动作相位对照 · '+phases.join(' / ')),group,grid,note);
    return desk;
  }
  function rosterGate(task, valid) {
    const section = node('div',null,'sportCheck');
    section.append(node('strong','名册复核 · ' + task.warnings.join(' / ')));
    if (task.similar.length) section.append(node('small','本组另有 '+task.similar.join('、')+' 号，请分别核实。'));
    if (task.confirmed) {
      section.append(node('small','已确认 ' + task.identity + ' · ' + task.confirmed),
        button('撤销本项复核',()=>{
          if (!valid()) return;
          rosterChecks.delete(task.key);
          run.click();
        }));
      return section;
    }
    const code = node('input'), reason = node('input'), hint = node('small');
    for (const [field,name,limit] of [[code,'核实后输入本棒或本场选手代号',24],[reason,'核实依据，不填姓名',100]]) {
      const label=node('label',name);
      field.autocomplete='off';
      field.maxLength=limit;
      label.append(field);
      section.append(label);
    }
    hint.setAttribute('role','status');
    section.append(button('只确认本项归属',()=>{
      if (!valid()) return;
      if (code.value.trim()!==task.identity || !reason.value.trim()) {
        hint.textContent='请核对代号并写明核实依据。';
        (code.value.trim()!==task.identity ? code : reason).focus();
        return;
      }
      if (/[^\S ]|[\p{C}\p{Zl}\p{Zp}]/u.test(reason.value.trim())) {
        hint.textContent='核实依据含不可见字符，请删去或改用普通空格。';
        reason.focus();
        return;
      }
      rosterChecks.set(task.key,{key:task.key, identity:code.value.trim(),ticket:task.check,
        reason:reason.value.trim()});
      run.click();
    }),hint,node('small','归属确认不会解除禁发、未成年或同框限制。'));
    return section;
  }
  function sportManifest(tasks, valid, locate) {
    const report = node('details',null,'sportManifest');
    const hold = tasks.filter(t=>t.held || t.issues.length);
    const allowed = tasks.filter(t=>!t.media.blocked);
    const repeat = tasks.filter(t=>t.bibRounds > 1);
    report.append(node('summary','分发清单 · ' + allowed.length + ' 项待逐张核实 / ' +
      (tasks.length-allowed.length) + ' 项暂缓'));
    const filter = node('select'), body = node('div');
    filter.setAttribute('aria-label','筛选分发清单');
    for (const [name,rows] of [['所有任务',tasks],['冲突或归属待核',hold],['待逐张核实',allowed],['跨场复用号码',repeat]])
      filter.add(new Option(name + ' · ' + rows.length,filter.length));
    const renderRows = () => {
      body.replaceChildren();
      const group = [tasks,hold,allowed,repeat][filter.selectedIndex];
      for (const t of group) {
        const line=node('div'),who=button(t.key+' · '+t.stage+' / '+t.scope[1]+' · '+t.identity,()=>{
          if (valid()) locate(t.key);
        });
        const blocked=t.candidates.filter(r=>r.attempt && (r.issues.length || t.issues.length));
        if (t.bibRounds > 1)
          line.append(node('small', t.scope[2] + ' 号 · ' + t.bibRounds + ' 场复用，请按场次核对', 'bibRounds'));
        line.append(who,node('small', t.count + ' 张合格 · ' + t.held + ' 张待核 · ' +
          (t.media.blocked || '须逐张核对同框和收件代号')));
        for (const r of blocked.slice(0,3)) {
          line.append(node('small','第 '+(r.i+1)+' 张 · '+(r.issues.join(' / ') || '名册待核'),'eventIssue'));
        }
        if (blocked.length > 3) line.append(node('small','其余 '+(blocked.length-3)+' 张请进入任务查看。'));
        body.append(line);
      }
      if (!group.length) body.append(node('small','此范围没有任务。'));
    };
    filter.onchange=renderRows;
    report.ontoggle=()=>{ if(report.open && valid()) renderRows(); };
    report.append(filter,body);
    return report;
  }
  function mediaPanel(task, result) {
    const panel = node('div', null, 'mediaProof'), access = task.media;
    if (task.bibRounds > 1)
      panel.append(node('small', task.scope[2] + ' 号跨场复用 · 仅限 ' + task.stage +
        ' / ' + task.scope[1] + ' → ' + task.identity, 'bibRounds'));
    if (access.blocked) {
      panel.append(node('small', '媒体席 · ' + access.blocked));
      return panel;
    }
    const turn = generation, revision = job.revision, id = job.id;
    const current = () => sheet.open && generation === turn && id === job?.id && revision === job.revision;
    const indices = task.candidates.filter(r => !r.issues.length && r.vote === '入选').map(r => r.i);
    const choose = node('select'), hint = node('small');
    hint.setAttribute('role', 'status');
    choose.setAttribute('aria-label', task.key + ' 媒体席接收端');
    choose.add(new Option('请选择本场接收端', ''));
    for (const device of access.devices)
      choose.add(new Option(device.name + ' · ' + device.id.slice(0, 12), device.id));
    const make = button('生成单人加密评片包', async () => {
      const device = choose.value;
      if (!device || !current() || make.disabled || decisions.size!==access.audit.length) return;
      const checked=access.audit.map((_,k)=>decisions.get(k));
      const title = [task.stage, task.label, choose.selectedOptions[0].text].join(' · ');
      if (!confirm(title + '\n仅交接第 ' + indices.map(i => i + 1).join('、') +
          ' 张预览。请确认已人工排除同框未授权人员，且收件人和用途正确。')) return;
      choose.disabled = serial.disabled = flag.disabled = make.disabled = true;
      hint.textContent = '正在重新核对原片、名册和权限…';
      try {
        const pack = await api('eventIssue', {
          ...worksheet(), task: task.key, device, stamp: result.stamp, indices, checked, confirm: true,
        });
        if (!current()) return;
        if (pack?.schema !== 'pixcull.device-pack.v1' || pack.device !== device)
          throw Error('没有收到指定媒体席的加密包，未下载。');
        download(pack, 'PixCull-Sealed-' + pack.batch.slice(0, 8));
        hint.textContent = '已生成批次 ' + pack.batch.slice(0, 8) + '。可在离线交接停用，不会自动发送。';
      } catch (err) {
        if (current()) hint.textContent = err.message + ' 请重新核对候选。';
      }
    });
    make.disabled = true;
    const audit = node('div',null,'sportAudit'), frame = node('div',null,'sportFrame');
    const target = node('strong'), progress = node('small'), decisions = new Map();
    const flag = node('input'), proof = node('label'), serial = node('select');
    const retry = button('重新载入这张预览', () => review());
    retry.hidden = true;
    serial.setAttribute('aria-label','待核照片');
    flag.type='checkbox';
    proof.append(flag,node('span','已逐张核实选手与收件人，并排除同框未授权人员'));
    progress.setAttribute('role','status');
    const update = () => {
      progress.textContent='已核 ' + decisions.size + ' / ' + access.audit.length +
        ' 张 · 任何一张无法确认，请先移出入选范围。';
      make.disabled=!choose.value || decisions.size!==access.audit.length || choose.disabled || flag.disabled;
    };
    const review = () => {
      const k=serial.selectedIndex, entry=access.audit[k];
      retry.hidden = true;
      frame.replaceChildren();
      flag.checked=decisions.has(k);
      flag.disabled=true;
      if (!entry || !choose.value || !current()) return;
      target.textContent=task.stage+' · '+task.scope[1]+' · '+task.scope[2]+' 号 → '+
        task.identity+' / '+choose.selectedOptions[0].text;
      const image=node('img');
      image.alt='交接预览 · 第 '+(entry.i+1)+' 张';
      image.addEventListener('load',()=>{
        if (!current() || !image.isConnected || choose.disabled) return;
        flag.disabled=false;
        update();
      });
      image.addEventListener('error',()=>{
        if (!current() || !image.isConnected) return;
        decisions.delete(k);
        serial.options[k].text='第 '+(entry.i+1)+' 张';
        flag.checked=false;
        flag.disabled=true;
        retry.hidden=false;
        frame.replaceChildren(node('small','这张预览未载入，已取消本张确认。请检查照片连接后重试。'));
        update();
      });
      frame.append(image);
      update();
      // Some engines reuse a decoded image within the document despite no-store.
      image.src='/studio/proof/'+id+'/'+entry.i+'?view='+(++proofTurn);
    };
    access.audit.forEach((entry,k)=>serial.add(new Option('第 '+(entry.i+1)+' 张',k)));
    serial.onchange=review;
    flag.onchange=()=>{
      if (!current() || flag.disabled || choose.disabled) return;
      const k=serial.selectedIndex, entry=access.audit[k];
      if (flag.checked) decisions.set(k,entry.ticket);
      else decisions.delete(k);
      serial.options[k].text='第 '+(entry.i+1)+' 张'+(flag.checked?' · 已核':'');
      update();
    };
    audit.hidden=true;
    audit.append(target,serial,frame,retry,proof,progress);
    choose.className='sportReceiver';
    choose.onchange=()=>{
      decisions.clear();
      audit.hidden=!choose.value;
      access.audit.forEach((entry,k)=>{serial.options[k].text='第 '+(entry.i+1)+' 张';});
      serial.selectedIndex=0;
      review();
      update();
    };
    panel.append(choose,audit,make,hint);
    return panel;
  }
  const clockLabel = ms => new Date(ms).toISOString().slice(11,23);
  function weddingPair(task, valid) {
    const pair = node('details', null, 'weddingPair');
    const head = node('summary','主副机位对照');
    const grid = node('div',null,'angleColumns');
    const delta = node('p');
    delta.setAttribute('role','status');
    pair.append(head,grid,delta);
    const lanes = task.scope.map((camera, index) => {
      const rows = task.candidates.filter(r => !r.disputed && r.camera === camera);
      const tag = (index ? '副机 ' : '主机 ') + camera;
      const lane = node('div'), label = node('label',tag), select = node('select');
      const preview = node('div',null,'anglePreview');
      const info = node('small');
      label.append(select);
      lane.append(label, preview, info);
      grid.append(lane);
      for (const [k,r] of rows.entries())
        select.add(new Option('第 ' + (r.i+1) + ' 张 · ' +
          (r.onlyAngle ? '副机独有' : r.issues.length ? '待核' : r.vote),k));
      const priority = rows.findIndex(r => index ? r.onlyAngle : r.vote==='入选' && !r.issues.length);
      select.selectedIndex = Math.max(0, priority);
      select.disabled = !rows.length;
      if (!rows.length) {
        select.add(new Option('尚无候选',''));
        select.selectedIndex = 0;
      }
      select.onchange = () => show(index);
      return { tag, rows, select, preview, info, get row() { return rows[select.selectedIndex]; } };
    });
    function show(changed) {
      if (!pair.open || !valid() || !pair.isConnected) return;
      for (const [i,lane] of lanes.entries()) {
        if (changed != null && changed !== i) continue;
        const row = lane.row;
        lane.preview.replaceChildren();
        if (!row) {
          lane.preview.append(node('span','暂无可比画面'));
          lane.info.textContent = '检查机位分工及归属冲突';
          continue;
        }
        const pic = img(row.i);
        pic.alt = lane.tag + ' · 第 ' + (row.i + 1) + ' 张';
        lane.preview.append(pic);
        lane.info.textContent = (row.clock ? row.clock.segment + ' · ' + clockLabel(row.clock.ms) +
          '　' : '') + (row.onlyAngle ? '副机独有 · ' : '') + (row.issues.join(' · ') || row.vote);
      }
      const [main, side] = lanes.map(lane => lane.row?.clock);
      if (main && side && main.segment===side.segment) {
        const ms = side.ms-main.ms;
        delta.textContent = '按参考机校时 · 副机' +
          (!ms ? '与主机同时' : (ms>0 ? '晚 ' : '早 ') + Math.abs(ms) + ' 毫秒');
      } else {
        delta.textContent = '分别选图。缺少同一时段的校时证据，不推断先后。';
      }
    }
    pair.ontoggle = () => {
      if (pair.open) show();
      else for (const lane of lanes) lane.preview.replaceChildren();
    };
    return pair;
  }
  function voiceEditor(task, row, valid) {
    const panel = node('details',null,'eventVoice');
    panel.append(node('summary','更正或撤回意见'));
    const author = node('select');
    author.setAttribute('aria-label','摄影师与机位');
    row.sources.forEach((source,i) =>
      author.add(new Option(source.by + ' · ' + source.camera, i)));
    const note = node('input');
    note.placeholder = '驳回原因';
    note.maxLength = 100;
    note.setAttribute('aria-label','驳回原因');
    const message = node('small');
    message.setAttribute('role','status');
    author.onchange = () => { note.value = message.textContent = ''; };
    function change(vote) {
      if (!valid() || !panel.isConnected || picks.readOnly) return;
      const src = row.sources[author.selectedIndex], reason = vote==='驳回' ? note.value.trim() : '';
      if (vote==='驳回' && !reason) {
        message.textContent = '请先填写驳回原因。';
        note.focus();
        return;
      }
      const target = task.key+' · 第 '+(row.i+1)+' 张 · '+src.by;
      if (!confirm(vote+' '+target+' 的意见？仅更新临时表，其他摄影师的意见将保留。')) return;
      const line = [task.key,row.i+1,src.camera,src.by,vote,src.state,src.phase,src.recipient,reason]
        .map(v => '"' + String(v).replaceAll('"','""') + '"').join(',');
      picks.value = picks.value.trimEnd() + '\n' + line;
      reset('已追加'+target+' 的'+vote+'记录，请重新核对。');
      run.focus();
    }
    panel.append(author, note, button('驳回并备注',()=>change('驳回')),
      button('撤回此人意见',()=>change('撤回')), message);
    return panel;
  }
  function render(result, valid) {
    const order = result.tasks;
    status.textContent = order.length + ' 项 · 按任务共需 ' + result.minimum + ' 张 · 缺 ' + result.gap +
      ' 张' + (result.over ? ' · 最低需求超过上限 ' + result.over + ' 张' : '') + '。未改变项目。';
    summary.append(node('p', (result.wedding ? '按任务累计入选 ' : '符合条件的入选共 ') +
      result.selected + ' 张' + (result.excess ? ' · 超出上限 ' + result.excess +
      (result.wedding ? ' 张，保留不可重拍候选' : ' 张，需精简入选') : '')));
    for (const [index,s] of result.segments.entries()) {
      const fit = result.timeline[index], group = node('div',null,'eventFit');
      group.append(node('strong', s.segment + ' · ' + clockLabel(fit.startMs) + ' – ' + clockLabel(fit.endMs)),
        node('small', s.pairs + ' 对闪光 · 中心时差 ' + s.offset + ' 秒 · 漂移 ' + fit.ppm +
        ' ppm · 最大残差 ' + s.residual + ' 毫秒'));
      if (fit.fitOnly) group.append(node('small','两点仅能拟合，增加第三对可检查误差。'));
      if (s.midnight) group.append(node('small','跨午夜 · 请检查两台相机的日期。','eventIssue'));
      if (fit.reset) group.append(node('small','疑似机身重置或次序有误，重叠时段不自动校正。','eventIssue'));
      summary.append(group);
    }
    let index = 0;
    const more = button('继续查看', addTasks);
    const displayed = new Map();
    if (!result.wedding) summary.append(sportManifest(order,valid,key=>{
      while (!displayed.has(key) && index<order.length) addTasks();
      displayed.get(key)?.focus();
    }));
    function addTasks() {
      more.remove();
      const end = Math.min(index + 12, order.length);
      for (; index < end; ++index) {
        const task = order[index], section = node('section', null, 'eventTask');
        const heading = node('strong', task.key + ' · ' + task.stage + ' · ' + task.label);
        const stats = node('small',task.policy + ' · ' + task.count + ' / ' + task.minimum +
          (task.short ? ' · 缺 ' + task.short + ' 张' : ' · 数量满足，仍需终审'));
        heading.tabIndex=-1;
        displayed.set(task.key,heading);
        section.append(heading,stats);
        if (task.warnings?.length) section.append(rosterGate(task,valid));
        if (task.originalMinimum) section.append(node('small', '最低 ' + task.originalMinimum +
          ' → ' + task.minimum + ' 张 · ' + task.reason));
        const issues = [...task.issues];
        if (task.unique) issues.push('不可重拍的唯一候选，保留复核');
        if (task.missingCameras?.length) issues.push('尚缺机位 ' + task.missingCameras.join('、'));
        if (issues.length) section.append(node('p',issues.join(' · '),'eventIssue'));
        if (result.wedding && task.candidates.length) section.append(weddingPair(task,valid));
        const grid = node('div',null,'eventGrid');
        let offset = 0;
        const cards=new Map();
        const next = button('更多候选',addFrames);
        if (!result.wedding) {
          section.append(raceTrack(task,valid,i=>{
            while (!cards.has(i) && offset<task.candidates.length) addFrames();
            cards.get(i)?.focus();
          }));
          if (task.candidates.length) section.append(racePhase(task,valid));
        }
        function addFrames() {
          next.remove();
          const stop = Math.min(offset + 8, task.candidates.length);
          for (; offset < stop; ++offset) {
            const row = task.candidates[offset], box = node('article');
            if (!result.wedding) {
              box.tabIndex=-1;
              cards.set(row.i,box);
              box.dataset.index=String(row.i);
            }
            const photo = img(row.i);
            photo.loading = 'lazy';
            photo.alt = '原片 ' + (row.i + 1);
            box.append(photo, node('strong', '第 ' + (row.i + 1) + ' 张 · ' + (row.disputed ?
              '机位待确认' : row.camera + (task.missingCameras ?
                (row.camera === task.scope[0] ? ' 主机' : ' 副机') : ' · ' + row.phase))));
            const score = job.rows[row.i]?.score;
            if (task.unique && Number.isFinite(score))
              box.append(node('small','参考分 ' + score.toFixed(3) + ' · 不按分数移除'));
            if (row.onlyAngle) box.append(node('small','副机独有 · 主机无同内容文件','eventIssue'));
            if (row.issues.length) box.append(node('small',row.issues.join(' · '),'eventIssue'));
            else box.append(node('small',row.state));
            for (const [k, voice] of row.voices.entries()) {
              const src = row.sources?.[k];
              const detail = src ? ' · ' + src.camera + ' · ' + src.state + (src.recipient ? ' → '+src.recipient : '') : '';
              box.append(node('small',voice.by + detail + ' · ' + voice.vote +
                (voice.note ? ' · ' + voice.note : '')));
            }
            if (result.wedding) box.append(voiceEditor(task,row,valid));
            if (!result.wedding) {
              box.append(node('small', row.burst ? '时间窗 ' + row.burst.group + ' · +' +
                row.burst.seconds + ' 秒 · '+row.timeBase : '无统一时钟 · 不分组'), inspectBib(task,row,valid));
              if (row.worksheet) {
                const [by,camera,vote,state,phase,recipient,note]=row.worksheet;
                const promote=vote==='备选' && !row.issues.length && !task.issues.length;
                if (promote || vote==='入选') box.append(button(promote?'标为入选':'改为备选',()=>{
                  if (!valid() || picks.readOnly || !box.isConnected) return;
                  const target=promote?'入选':'备选';
                  if(!confirm(task.stage+' · '+task.identity+' 第 '+(row.i+1)+' 张，改为'+target+'？')) return;
                  appendOpinion([task.key,row.i+1,camera,by,target,state,phase,recipient,note],
                    '仅更新本场候选，请重新核对。');
                  run.click();
                }));
              }
              box.append(voiceEditor(task,row,valid));
            }
            grid.append(box);
          }
          if (offset < task.candidates.length) grid.append(next);
        }
        addFrames();
        section.append(grid);
        if (task.media) section.append(mediaPanel(task, result));
        results.append(section);
      }
      if (index < order.length) results.append(more);
    }
    addTasks();
  }
  run.onclick = async () => {
    reset('核对中，仅按表格所列序号读取本机原片…');
    const turn = generation, id = job.id, revision = job.revision;
    const live = () => sheet.open && job?.id === id && generation === turn;
    run.disabled = true;
    desk.setAttribute('aria-busy','true');
    try {
      const data = await api('eventReview', worksheet());
      if (!live()) return;
      if (job.revision !== revision) return reset('项目已变更，请重新核对。');
      render(data, () => live() && job.revision === revision);
      clearStudy = eventTimeStudy(summary, data, () => live() && job.revision === revision);
      status.focus();
    } catch (err) {
      if (live()) reset(err.message);
    } finally {
      if (live()) {
        run.disabled = false;
        desk.removeAttribute('aria-busy');
      }
    }
  };
})();

// A track describes one photographer-selected subject. Unknown frames are
// gaps. They do not start events or silently turn into positive sightings.
function wildlifeTrack(marks) {
  const events = [];
  let open = null;
  for (let i = 0; i < marks.length; ++i) {
    const { state, boundary } = marks[i];
    if (!state && !boundary) continue;
    if (boundary === 'join' && events.length) open = events.at(-1);
    else if (boundary === 'split' || state === 'enter') open = null;
    if (!open && (state === 'enter' || state === 'seen' || boundary === 'split')) {
      open = { start: i, end: i, seen: 0, covered: 0 };
      events.push(open);
    }
    if (!open) continue;
    open.end = i;
    if (state === 'covered') ++open.covered;
    if (state === 'enter' || state === 'seen') ++open.seen;
    if (state === 'exit') open = null;
  }
  return events;
}

(() => {
  const desk = $('wildDesk'), sheet = $('fieldSheet'), detail = $('wildDetail');
  const view = $('wildView'), strip = $('wildStrip'), work = $('wildWork');
  const actions = [...$('wildActions').children], verdicts = [...$('wildVerdicts').children];
  const names = ['起点', '终点', '眼部', '翼尖', '背景'];
  const nativeCard=$('wildNativeCard'), nativeCrops=$('wildNativeCrops');
  const read=$('wildNativeRead'), back=$('wildNativeBack'), attest=$('wildNativeConfirm');
  let pending, native, raf=0;
  function clearNative(message='') {
    pending?.abort();
    pending=native=null;
    if (raf) cancelAnimationFrame(raf);
    raf=0;
    nativeCrops.replaceChildren();
    attest.checked=false;
    nativeCard.hidden=back.hidden=true;
    text('wildNativeHint',message);
  }
  function resetProof() {
    clearNative();
    draw();
  }
  back.onclick=resetProof;
  attest.onchange=draw;
  read.onclick=async()=>{
    if (read.disabled || !live() || pending || !picture || !detail.open) return;
    const frame=list[index], sample=marks[index].points, turn=generation;
    const request=new AbortController();
    pending=request;
    back.hidden=false;
    text('wildNativeHint','正在读取这一帧的三个局部…');
    draw();
    const valid=()=>pending===request && turn===generation && live() && detail.open &&
      marks[index].points===sample && marks[index].state!=='covered';
    try {
      const data=await api('wildLoupe',{indices:[frame],itemOrder:job.itemOrder,
        points:sample,preview:[canvas.width,canvas.height]},request.signal);
      if (!valid()) return;
      if (data.index!==frame || data.crops?.length!==3) throw Error('原尺寸对照不完整，请重试。');
      const images=data.crops.map((crop,k)=>{
        const image=node('img');
        image.alt=names[k+2]+'原尺寸局部';
        image.src='data:image/png;base64,'+crop.data;
        return image;
      });
      await Promise.all(images.map(image=>image.decode()));
      if (!valid()) return;
      for (const [k,crop] of data.crops.entries()) {
        if (images[k].naturalWidth!==96 || images[k].naturalHeight!==96)
          throw Error('原尺寸局部尺寸异常，请重试。');
        const box=node('figure'), label=node('figcaption');
        label.append(node('strong',names[k+2]+(crop.edge?' · 靠边':'')),
          node('span','X '+crop.x),node('span','Y '+crop.y));
        box.append(images[k],label);
        nativeCrops.append(box);
      }
      native=data;
      nativeCard.hidden=false;
      attest.disabled=data.span<96 || !data.distinct;
      text('wildNativeHint',data.basis+' '+data.size.join(' × ')+' · 每格取 96 × 96 像素。'+
        '请核实眼部、翼尖与背景的位置。条纹为画面之外。');
    } catch (err) {
      if (valid()) clearNative('取点已保留。'+err.message);
    } finally {
      if (pending===request) pending=null;
      if (turn===generation && live()) draw();
    }
  };
  const points = names.map((name, n) => {
    const control = button(name, () => {
      if (!live() || !picture) return;
      point = n;
      cursor = marks[index].points[n] || [.5, .5];
      draw();
      canvas.focus({preventScroll: true});
    });
    $('wildPoints').append(control);
    return control;
  });
  const canvas = node('canvas');
  canvas.tabIndex = 0;
  canvas.setAttribute('aria-label', '连拍预览，左右键翻帧。在局部对照中用方向键取点。');
  let stamp, list, marks, index, history, picture, cursor, point, generation = 0, failed;
  const key = () => job && job.id + '/' + job.revision;
  const neighbors = neighborReview($('motionCompare'), () => live() ? {
    index, list, generation, mark:marks[index], marks, ready:!!picture,
  } : null, record, go);
  function clear(message) {
    clearNative();
    neighbors.clear();
    $('motionCompare').open = false;
    generation++;
    stamp = picture = null;
    marks = history = list = [];
    for (const id of ['wildStrip','wildView','wildSegments','wildCrops']) $(id).replaceChildren();
    canvas.width = canvas.height = 1;
    work.hidden = true;
    detail.open = false;
    text('wildIntro', message || '');
  }
  function live() {
    if (!stamp || !sheet.open || !desk.open) return false;
    if (key() === stamp) return true;
    clear('项目已变化。请收起后重新打开生态连拍。');
    return false;
  }
  function guard() {
    if (!picture || !live()) return;
    const cur = marks[index];
    const [a,b] = cur.points;
    if (!a || !b) return;
    const pixel=(v,n)=>Math.min(n-1,Math.floor(v*n));
    return Math.floor(Math.hypot(pixel(a[0],canvas.width)-pixel(b[0],canvas.width),
      pixel(a[1],canvas.height)-pixel(b[1],canvas.height)));
  }
  function allowed() {
    if (!picture || !live()) return false;
    const cur = marks[index];
    if (pending || cur.state==='covered') return false;
    if (native) return native.span>=96 && native.distinct && attest.checked;
    return guard() >= 96 &&
      cur.points.every(p => p) && cur.points.slice(2).every(([x,y], j, all) =>
        all.slice(0,j).every(([u,v]) => Math.hypot((u-x)*canvas.width,(v-y)*canvas.height) >= 8));
  }
  function draw() {
    if (!live()) return;
    const cur = marks[index];
    const crops = $('wildCrops');
    crops.replaceChildren();
    read.textContent=pending?'正在读取…':native?'原尺寸已载入':'读取原尺寸局部';
    back.textContent=pending?'取消读取':'返回预览';
    read.disabled=!picture || !!pending || !!native || cur.state==='covered' || !cur.points.every(Boolean);
    const canLabel = allowed();
    verdicts.forEach((control,n) => {
      control.disabled = !canLabel;
      press(control, canLabel && cur.labels.includes(n));
    });
    points.forEach((control,n) => {
      control.disabled = !picture;
      control.textContent = names[n] + (cur.points[n] ? ' · 已取' : '');
      press(control, point === n);
    });
    if (!picture) return text('wildMeasure','等待可用预览');
    const ctx = canvas.getContext('2d');
    const w = canvas.width, h = canvas.height;
    ctx.drawImage(picture,0,0,w,h);
    if (!detail.open) return;
    const scale = Math.max(1,w / (canvas.getBoundingClientRect().width || 600));
    function ring([x,y],selected) {
      ctx.beginPath();
      ctx.arc(x*w,y*h,scale*(selected ? 8 : 5),0,2*Math.PI);
      ctx.lineWidth = 4 * scale;
      ctx.strokeStyle = '#131925';
      ctx.stroke();
      ctx.lineWidth = 2 * scale;
      ctx.strokeStyle = selected ? '#ffd375' : '#fff';
      ctx.stroke();
    }
    const [a,b] = cur.points;
    if (a && b) {
      ctx.beginPath();
      ctx.moveTo(a[0]*w,a[1]*h);
      ctx.lineTo(b[0]*w,b[1]*h);
      ctx.lineWidth = scale;
      ctx.strokeStyle = '#fff';
      ctx.stroke();
    }
    cur.points.forEach(p => { if (p) ring(p,false); });
    ring(cursor,true);
    for (let n = 2; n < 5; n++) {
      const box = node('figure');
      const patch = node('canvas');
      patch.width = patch.height = 96;
      patch.setAttribute('aria-label',names[n] + '局部');
      const pos = cur.points[n];
      if (pos) {
        // Keep the same image scale at an edge. Leave out-of-bounds pixels blank.
        const pen = patch.getContext('2d');
        pen.drawImage(picture,48-Math.round(pos[0]*w),48-Math.round(pos[1]*h));
      }
      box.append(patch,node('figcaption',names[n] + (pos ? '' : ' · 待取')));
      crops.append(box);
    }
    const span = guard();
    text('wildMeasure', cur.state === 'covered' ? '主体被遮挡，暂不判断。' :
      pending ? '原尺寸读取中，暂停判断。' :
      native ? '主体约 '+native.span+' 个原尺寸像素。'+
        (native.span<96 ? '小于 96 像素，暂不判断。' :
         !native.distinct ? '局部中心不足 8 像素，请重新取点。' :
         !attest.checked ? '请先核对三个位置。' : '已核对三个局部，仅记录本帧观察。') :
      span == null ? '先标出主体长边的两个端点。' :
      '主体约 ' + span + ' 个预览像素。' +
        (span < 96 ? '小于 96 像素，暂不判断。取满五点后可查看原尺寸。' : canLabel ? '请按同一比例对照三个局部。' :
          '请分别点取三个局部，中心至少相隔 8 像素。'));
  }
  function render() {
    if (!live()) return;
    const cur = marks[index], groups = wildlifeTrack(marks);
    const group = groups.findIndex(g=> g.start <= index && index <= g.end);
    text('wildIndex',(index+1) + ' / ' + list.length);
    $('wildPrev').disabled = index === 0;
    $('wildNext').disabled = index === list.length-1;
    $('wildUndo').disabled = !history.length;
    $('wildDivide').disabled = !picture || group < 0 || groups[group].start === index ||
      cur.state === 'covered' || cur.state === 'exit';
    $('wildJoin').disabled = !picture || group <= 0 || groups[group].start !== index;
    actions.forEach(control=>{
      press(control, cur.state === control.dataset.track);
      control.disabled = !picture;
    });
    text('wildStatus', failed ? '预览不可用。可重试或切换到下一帧。' : !picture ? '正在加载预览…' :
      '图库第 ' + (list[index]+1) + ' 张 · ' +
      (actions.find(c=>c.dataset.track === cur.state)?.textContent || '待观察') + ' · ' +
      (group<0 ? '尚未归组' : '事件 ' + (group+1)) + ' · 共 ' + groups.length + ' 段');
    const segments = $('wildSegments');
    segments.replaceChildren();
    const first = Math.max(0, group-2);
    groups.slice(first,first+5).forEach(({start,end,seen,covered},n)=>{
      const jump = button('事件 '+(first+n+1)+' · '+(start+1)+'–'+(end+1)+' 帧',()=>go(start));
      jump.title = '在场 '+seen+' 帧，遮挡 '+covered+' 帧';
      press(jump,group===first+n);
      segments.append(jump);
    });
    for (const el of strip.children) {
      const i = +el.dataset.at;
      press(el,i===index);
      el.querySelector('small').textContent = (i+1) + ' ' +
        (actions.find(c=>c.dataset.track===marks[i].state)?.textContent || '');
    }
    draw();
    neighbors.render();
  }
  function record(delta) {
    if (!live() || !picture) return;
    if (delta.points || delta.state==='covered') clearNative();
    if (history.length >= 500) history.shift();
    history.push([index,marks[index]]);
    marks[index] = {...marks[index],...delta};
    render();
  }
  function go(i) {
    if (!live() || i < 0 || i >= list.length) return;
    clearNative();
    index = i;
    const turn = ++generation;
    picture = null;
    failed = false;
    point = 0;
    cursor = marks[index].points[0] || [.5,.5];
    const focus = view.contains(document.activeElement) || strip.contains(document.activeElement) ||
      $('wildSegments').contains(document.activeElement);
    strip.replaceChildren();
    const first = Math.max(0, Math.min(i-3,list.length-7));
    list.slice(first,first+7).forEach((id,n)=>{
      const frame = button('',()=>go(first+n));
      frame.dataset.at = first+n;
      frame.append(img(id),node('small'));
      strip.append(frame);
    });
    const image = img(list[i],true);
    image.alt = '连拍第 ' + (i+1) + ' 帧';
    view.replaceChildren(image);
    render();
    image.onload = () => {
      if (generation !== turn || !live()) return;
      picture = image;
      canvas.width = image.naturalWidth;
      canvas.height = image.naturalHeight;
      view.replaceChildren(canvas);
      render();
      if (focus) canvas.focus({preventScroll:true});
    };
    const retry = image.onerror;
    image.onerror = () => {
      if (generation !== turn || !live()) return;
      retry();
      if (!image.dataset.failed) return;
      failed = true;
      view.replaceChildren(button('重新加载此帧',()=>go(i)));
      render();
    };
  }
  function place(pos) {
    if (!live() || !picture || !detail.open) return;
    const copy = marks[index].points.slice();
    copy[point] = pos;
    point = (point+1)%names.length;
    cursor = copy[point] || pos;
    record({points:copy,labels:[]});
  }
  function clamp(x) { return Math.min(1,Math.max(0,x)); }
  canvas.onclick = e=>{
    const r = canvas.getBoundingClientRect();
    place([clamp((e.clientX-r.left)/r.width),clamp((e.clientY-r.top)/r.height)]);
  };
  canvas.onkeydown = e=>{
    if (!live() || !picture || !detail.open) return;
    if (e.key==='Enter' || e.key===' ') {
      e.preventDefault();
      return place(cursor);
    }
    const d = {ArrowLeft:[-1,0],ArrowRight:[1,0],ArrowUp:[0,-1],ArrowDown:[0,1]}[e.key];
    if (!d) return;
    e.preventDefault();
    e.stopPropagation();
    cursor = cursor.map((v,n)=>clamp(v+d[n]*(e.shiftKey?10:1)/(n?canvas.height:canvas.width)));
    if (!raf) raf=requestAnimationFrame(()=>{ raf=0; draw(); });
  };
  desk.addEventListener('keydown',e=>{
    if (e.defaultPrevented || e.altKey || e.ctrlKey || e.metaKey || !live() ||
      e.target.closest('select,input,textarea')) return;
    if (e.key==='ArrowRight' || e.key==='ArrowLeft') {
      e.preventDefault();
      e.stopPropagation();
      go(index+(e.key==='ArrowLeft'?-1:1));
    }
  });
  actions.forEach(control=>control.onclick=()=>{
    if (!live()) return;
    const state = marks[index].state === control.dataset.track ? '' : control.dataset.track;
    record({state,boundary:'',labels:state==='covered' ? [] : marks[index].labels});
  });
  $('wildPrev').onclick = ()=>go(index-1);
  $('wildNext').onclick = ()=>go(index+1);
  $('wildDivide').onclick = ()=>record({state:'seen',boundary:'split'});
  $('wildJoin').onclick = ()=>record({boundary:'join'});
  $('wildUndo').onclick = ()=>{
    if (!live() || !history.length) return;
    const [i,prior] = history.pop();
    if (i!==index || prior.points!==marks[i].points || prior.state==='covered') clearNative();
    marks[i] = prior;
    if (i!==index || !picture) go(i);
    else render();
  };
  verdicts.forEach((control,n)=>control.onclick=()=>{
    if (!allowed()) return;
    const labels = marks[index].labels;
    record({labels:labels.includes(n)?labels.filter(k=>k!==n):[...labels,n]});
  });
  detail.ontoggle = () => {
    if (!detail.open) clearNative();
    draw();
  };
  desk.ontoggle = () => {
    if (!desk.open || !sheet.open) {
      clearNative();
      return neighbors.clear();
    }
    if (stamp && stamp===key()) return go(index);
    clear();
    list = [...chosen].sort((a,b)=>a-b);
    if (list.length<2 || list.length>2000)
      return text('wildIntro','请回图库选中同一主体或同场表演的 2 至 2000 张连拍，再打开现场。');
    text('wildIntro','按图库序号复核同一主体。进入开启新段，遮挡后点在场可延续上一段。再次点击撤回。关闭现场后清除记录，不改判片。');
    stamp = key();
    history = [];
    marks = list.map(()=>({state:'',boundary:'',points:Array(5).fill(null),labels:[],notes:[],against:null}));
    work.hidden = false;
    go(0);
  };
  sheet.addEventListener('close',()=>{ desk.open=false; clear(); });
})();


// Clock alignment is scoped to this selection. Inspect one alternate view at a time.
function stageReview(get,go,sample,labels,keys) {
  const panel=$('stageClock'), match=$('stageMatch'), align=$('stageAlign');
  const pairs=$('stagePairs'), windowMs=$('stageWindow');
  const tell=message=>text('stageStatus',message);
  let pending, data, view, reading;
  function invalidate(message='') {
    pending?.abort();
    pending=data=view=reading=null;
    align.disabled=false;
    match.replaceChildren();
    tell(message);
  }
  function clear() {
    invalidate();
    panel.open=false;
    pairs.value='';
    windowMs.value='80';
    $('stageZone').value='full';
  }
  function render(state) {
    if (!data || !panel.open) return;
    const base=data.rows[state.index];
    if (!base || state.list[state.index]!==base.i) return invalidate('选区变化，请重新核对。');
    if (view===state.generation) {
      for (const tag of match.querySelectorAll('[data-stage-note]')) {
        tag.textContent=state.marks[+tag.dataset.stageNote].notes.map(x=>labels[keys.indexOf(x)]).join(' · ')||'未标记';
      }
      return;
    }
    view=state.generation;
    reading=null;
    match.replaceChildren();
    const missing=data.rows.filter(r=>r.reason).length;
    const title='选区 '+data.rows.length+' 张 · '+missing+' 张时间不可比。';
    if (base.reason) return tell(title+'当前帧'+base.reason+'。');
    const seg=data.segments.find(s=>s.segment===base.segment);
    const basis=seg ? '段 '+base.segment+' · '+seg.pairs+' 对 · '+
      (seg.fitOnly?'仅两点拟合':'最大残差 '+seg.residual+' ms') : 'EXIF 时区换算，未校正机身偏差';
    const peers=[];
    data.rows.forEach((r,at)=>{
      if (r.reason || r.camera===base.camera || r.segment!==base.segment) return;
      const diff=r.ms-base.ms;
      if (Math.abs(diff)<=data.windowMs) peers.push({...r,at,diff});
    });
    peers.sort((a,b)=>Math.abs(a.diff)-Math.abs(b.diff)||a.at-b.at);
    const same=peers.length>1 && Math.abs(peers[0].diff)===Math.abs(peers[1].diff);
    tell(title+'机位 '+base.camera+' · '+basis+'。'+(!peers.length?'窗内无其他机位。':
      (same?'最近帧等距，请手选。':'请手选其他机位，时间接近不代表动作相同。')));
    if (!peers.length) return;
    const choose=node('select'), proof=node('div',null,'stageProof');
    choose.setAttribute('aria-label','窗内其他机位');
    choose.add(new Option('选择对照帧 · '+peers.length+' 张',''));
    for (const r of peers) choose.add(new Option('机位 '+r.camera+' · 第 '+(r.i+1)+' 张 · '+
      (r.diff>0?'+':'')+r.diff+' ms',String(r.at)));
    match.append(choose,proof);
    choose.onchange=()=>{
      const now=get();
      if (!now || !panel.open || !choose.isConnected || view!==now.generation) return;
      proof.replaceChildren();
      reading=null;
      if (!choose.value) return;
      const other=peers.find(r=>r.at===Number(choose.value));
      const slots=[];
      const readout=node('small');
      readout.setAttribute('role','status');
      readout.textContent='正在核对两张预览…';
      const valid=()=>panel.open && readout.isConnected && get()?.generation===view;
      reading=()=>{
        if (!valid() || slots.length!==2 || slots.some(slot=>!slot.loaded)) return;
        const [a,b]=slots.map(slot=>sample(slot.image));
        slots.forEach((slot,n)=>{
          const v=n?b:a;
          slot.value.textContent='亮度 '+v.y+' · RGB '+v.rgb.join('/');
        });
        readout.textContent='相隔 '+Math.abs(other.diff)+' ms · 预览亮度差 '+Math.abs(a.y-b.y)+
          ' / 255。取样位置按各自构图。请目视核对动作，光色差异不会判为肤色问题。';
      };
      for (const at of [state.index,other.at]) {
        const cell=node('div'), image=img(state.list[at],true), value=node('small');
        const slot={image,value,loaded:false};
        slots.push(slot);
        image.alt='机位 '+data.rows[at].camera+' · 图库第 '+(state.list[at]+1)+' 张';
        const notes=state.marks[at].notes.map(x=>labels[keys.indexOf(x)]).join(' · ');
        const tag=node('small',notes||'未标记');
        tag.dataset.stageNote=String(at);
        cell.append(node('strong',image.alt),image,value,tag);
        proof.append(cell);
        image.onload=()=>{ if (valid()) { slot.loaded=true; reading?.(); } };
        const retry=image.onerror;
        image.onerror=()=>{
          if (!valid()) return;
          retry();
          if (image.dataset.failed) readout.textContent='预览不可用，暂不比较。请重新选择对照帧。';
        };
      }
      proof.append(readout,button('切换到对照帧',()=>{ if(valid()) go(other.at); }));
    };
  }
  pairs.oninput=windowMs.oninput=()=>invalidate('参数已修改，请重新核对。');
  panel.ontoggle=()=>{ if (!panel.open) invalidate(); };
  align.onclick=async()=>{
    const state=get();
    if (!state || !panel.open || pending) return;
    invalidate();
    const size=windowMs.valueAsNumber;
    if (!Number.isInteger(size) || size<1 || size>1000) return tell('时间窗请输入 1 至 1000 的整数。');
    const req=pending=new AbortController();
    align.disabled=true;
    tell('正在核对所选照片的时钟…');
    try {
      const result=await api('stageSync',{indices:state.list,flashes:pairs.value,
        windowMs:size,itemOrder:job.itemOrder},req.signal);
      const live=get();
      if (!live || pending!==req || live.list!==state.list || !panel.open) return;
      data=result;
      render(live);
    } catch (err) {
      if (pending===req) invalidate(err.message);
    } finally {
      if (pending===req) { pending=null; align.disabled=false; }
    }
  };
  return {clear,render,resample:()=>reading?.()};
}

// A reference is evidence for one frame only, never an automatic rejection.
function neighborReview(panel, get, record, go) {
  const gallery = $('motionNeighbors'), hints = $('motionNotes');
  const light = $('motionLight'), note = $('motionStatus');
  const labels = ['空气扰动疑点','手震疑点','难判断','追光','疑似频闪','动作峰值','保留创作光色'];
  const keys = ['air','shake','unsure','spot','pulse','peak','intent'];
  let serial = 0, stamp, evidence = [];
  const sync=stageReview(get,go,sample,labels,keys);
  const flags = labels.map((label,n)=>{
    const flag = button(label,()=>{
      const state = get();
      if (!state || !state.ready || !panel.open) return;
      const key = keys[n], cur = state.mark;
      let notes = cur.notes.filter(x=>x!==key);
      if (key==='unsure') notes = notes.filter(x=>x!=='air' && x!=='shake');
      if (key==='air' || key==='shake') notes = notes.filter(x=>x!=='unsure');
      if (!cur.notes.includes(key)) notes.push(key);
      const keep = notes.includes('air') || notes.includes('shake');
      record({notes,against:keep ? cur.against : null});
    });
    hints.append(flag);
    return flag;
  });
  function reset() {
    ++serial;
    stamp = null;
    evidence = [];
    gallery.replaceChildren();
    note.textContent = light.textContent = '';
  }
  function sample(image) {
    // Display-space samples from an oriented local preview. No raw EV, skin
    // score or inference about physical flicker frequency is implied.
    const patch = node('canvas');
    patch.width = patch.height = 48;
    const ctx = patch.getContext('2d');
    const zone=$('stageZone').value;
    const w=image.naturalWidth/3, h=image.naturalHeight/3;
    if (zone==='full') ctx.drawImage(image,0,0,48,48);
    else ctx.drawImage(image,(+zone%3)*w,Math.floor(+zone/3)*h,w,h,0,0,48,48);
    const rgb = ctx.getImageData(0,0,48,48).data, sum = [0,0,0];
    for (let i=0;i<rgb.length;i+=4) for (let j=0;j<3;j++) sum[j]+=rgb[i+j];
    const [r,g,b] = sum.map(x=>Math.round(x/2304));
    return {rgb:[r,g,b],y:Math.round(.2126*r+.7152*g+.0722*b)};
  }
  function status(state) {
    const cur = state.mark;
    const issue = cur.notes.includes('air') || cur.notes.includes('shake');
    sync.render(state);
    for (const item of evidence) {
      if (!item.bind) continue;
      item.bind.disabled = !state.ready || !item.value || !issue;
      const pinned = cur.against === item.at;
      press(item.bind,pinned);
      item.bind.textContent = pinned ? '撤下反例' : '设为反例';
    }
    const values = evidence.filter(x=>x.value).map(x=>x.value.y);
    light.textContent = values.length===evidence.length && values.length>1
      ? '预览平均亮度差 ' + (Math.max(...values)-Math.min(...values)) + ' / 255。只比较画面，不能据此判定频闪或肤色异常。'
      : '缺少相邻帧证据，暂不计算亮度差。';
    flags.forEach((flag,n)=>{
      flag.disabled = !state.ready;
      press(flag,cur.notes.includes(keys[n]));
    });
    const ref = evidence.find(x=>x.at===cur.against);
    note.textContent = (ref ? '反例为第 '+(ref.at+1)+' 帧'+(ref.value?'。':'，预览待核。') :
      issue ? '可将邻帧设为反例，帮助区分整体抖动和局部波动。' : '') +
      (cur.notes.map(x=>labels[keys.indexOf(x)]).join(' · ') || '当前帧尚未标记')+'。不改变判片。';
  }
  function render() {
    const state = get();
    if (!panel.open || !state) return reset();
    if (stamp===state.generation) return status(state);
    reset();
    stamp = state.generation;
    const token = serial;
    for (let at=state.index-1;at<=state.index+1;at++) {
      if (at<0 || at>=state.list.length) continue;
      const center = at===state.index, box = node('div','', 'motionFrame');
      const title = node('strong',(center ? '当前' : at<state.index?'上一帧':'下一帧')+' · '+(at+1));
      const load = button('',()=>go(at));
      load.setAttribute('aria-label','查看第 '+(at+1)+' 帧');
      const image = img(state.list[at],true);
      load.append(image);
      const readout = node('small','正在读取');
      const item = {at,image,readout};
      evidence.push(item);
      box.append(title,load,readout);
      if (!center) {
        const bind = item.bind = button('设为反例',()=>{
          const live = get();
          if (live?.generation!==stamp || !live.ready || !item.value || token!==serial) return;
          record({against:live.mark.against===at ? null : at});
        });
        box.append(bind);
      }
      gallery.append(box);
      const update = ok=>{
        const live = get();
        if (!live || live.generation!==stamp || token!==serial || !panel.open) return;
        try { item.value = ok ? sample(image) : null; } catch { item.value = null; }
        const v = item.value;
        readout.textContent = v ? '亮度 '+v.y+' · RGB '+v.rgb.join('/') : '预览不可用';
        status(live);
      };
      image.onload = ()=>update(true);
      const retry = image.onerror;
      image.onerror = ()=>{
        if (token!==serial) return;
        retry();
        if (image.dataset.failed) update(false);
      };
    }
    status(state);
  }
  panel.ontoggle=()=>{ if (!panel.open) sync.clear(); render(); };
  $('stageZone').onchange=()=>{
    const state=get();
    if (!state || !panel.open) return;
    for (const item of evidence) {
      if (!item.value) continue;
      const v=item.value=sample(item.image);
      item.readout.textContent='亮度 '+v.y+' · RGB '+v.rgb.join('/');
    }
    status(state);
    sync.resample();
  };
  $('motionRetry').onclick = ()=>{ reset(); render(); };
  return {render,clear(){ reset(); sync.clear(); }};

}



// One local observation per frame in a task. Never infer a group by pooling
// roles from different frames, even if they share a scene and cue.
// Anonymous family roles are scoped to a single session, never inferred from photos.
const generations=['曾祖辈','祖辈','父母','子女','孙辈','曾孙辈','亲属'];
const familySuffix='甲乙丙丁戊己庚辛壬癸';
function familyTag(group,n) {
  return group+(familySuffix[n-1]||String(n));
}
function roleCode(value,family) {
  if (!family) {
    if (!/^[\p{L}\p{N}_·-]{1,20}$/u.test(value)) throw Error('请使用 1 至 20 字的节目角色代号');
    return value;
  }
  for (const group of generations) {
    if (!value.startsWith(group)) continue;
    const code=value.slice(group.length);
    if (/^[1-9]\d?$/.test(code)) return familyTag(group,+code);
    if (code.length===1 && familySuffix.includes(code)) return value;
  }
  throw Error('请只使用代际和编号，例如祖辈1、子女3。请勿填写姓名');
}
function cueName(show,act,action,family) {
  return '场次 '+show+(family?'':' · 第 '+act+' 幕 · '+action);
}
function needKey(row) {
  return JSON.stringify([row.cue,[...row.roles].sort()]);
}
function readCastPlan(raw,family,existing) {
  if (!raw.trim() || raw.length>48000) throw Error('请填写 1 至 120 组必拍，最多 48000 字。');
  const seen=new Set(existing.map(needKey)), rows=[];
  const header=family?'场次,角色,最低':'场次,幕次,动作,角色,最低';
  for (const [n,record] of raw.replace(/^\uFEFF/,'').split(/\r\n?|\n/).entries()) {
    if (!record.trim()) continue;
    try {
      const cols=record.split(/[,，]/).map(s=>s.trim());
      if (!rows.length && cols.join(',')===header) continue;
      if (cols.length!==(family?3:5)) throw Error('列数不正确，请对照上方示例');
      const [show,act,action,cast,minimum]=family?[cols[0],'1','',...cols.slice(1)]:cols;
      if (![show,act].every(v=>/^[1-9]\d{0,2}$/.test(v))) throw Error('场次和幕次须为 1 至 999');
      if (!family && !/^[\p{L}\p{N}·_-]{1,20}$/u.test(action)) throw Error('请填不超过 20 字的动作代号');
      if (!/^[1-9]\d{0,2}$/.test(minimum) || +minimum>500) throw Error('最低张数须为 1 至 500');
      const roles=cast.split(/[+＋]/).map(s=>roleCode(s.trim(),family));
      if (roles.length>64 || new Set(roles).size!==roles.length) throw Error('角色重复或超过同框人数上限');
      const row={show:+show,act:+act,action,roles,minimum:+minimum,cue:cueName(+show,+act,action,family)};
      if (seen.has(needKey(row))) throw Error('此组合已列入必拍，请移除重复行');
      seen.add(needKey(row));
      if (seen.size>120) throw Error('本轮最多 120 组，请分场核对');
      rows.push(row);
    } catch (err) { throw Error('第 '+(n+1)+' 行 · '+err.message+'。'); }
  }
  if (!rows.length) throw Error('未找到必拍内容。');
  return rows;
}

function castCoverage(needs, observations) {
  const byCue = new Map();
  for (const [i, row] of observations) {
    if (!byCue.has(row.cue)) byCue.set(row.cue,[]);
    byCue.get(row.cue).push([i,new Set(row.roles)]);
  }
  return needs.map(need=>{
    const matches=[];
    let closest=null;
    for (const [at,roles] of byCue.get(need.cue)||[]) {
      const absent=need.roles.filter(r=>!roles.has(r));
      if (!absent.length) matches.push(at);
      else if (absent.length<need.roles.length && (!closest || absent.length<closest.absent.length))
        closest={at,absent};
    }
    matches.sort((a,b)=>a-b);
    return {...need,matches,closest,short:Math.max(0,need.minimum-matches.length)};
  });
}

function wardrobeSegments(observations,story) {
  const parts=[], seen=new Map();
  const rows=[...observations].map(([at,row])=>({...row,at,seq:story?row.order:at+1}));
  rows.sort((x,y)=>x.seq-y.seq);
  for (const row of rows) {
    const last=parts.at(-1), key=row.outfit+'/'+row.makeup;
    const cut=story?row.storyCut:row.cut;
    const gap=last && last.end+1!==row.seq;
    if (!last || gap || cut || key!==last.key) {
      const part={...row,cut,gap,key,start:row.seq,end:row.seq,firstFrame:row.at,lastFrame:row.at,
        sets:new Set([row.set]),again:last?.key!==key?seen.get(key):null};
      parts.push(part);
      seen.set(key,{at:row.at,n:parts.length});
    } else {
      last.end=row.seq;
      last.lastFrame=row.at;
      last.sets.add(row.set);
    }
  }
  return parts;
}

(() => {
  const desk=$('castDesk'), sheet=$('fieldSheet'), mode=$('castMode'), photo=$('castPhoto');
  const report=$('castReport'), picture=$('castPicture'), roles=$('castRoles');
  const person=$('lookPerson'), pair=$('lookPair'), form=$('castText'), filter=$('castFilter');
  const check=$('castCheckInfo'), apply=$('castApply'), file=$('castFile');
  const defaultActions=['亮相','对戏','群舞','谢幕'];
  for(let i=1;i<=99;i++) person.add(new Option('人物 '+i,String(i)));
  let sessions, ids, stamp, ticket=0, loaded=false, fileTurn=0, draft;
  const key=()=>job && job.id+'/'+job.revision;
  const note=message=>text('castNote',message);
  const task=()=>({rows:new Map(),needs:[],undo:[],at:0,extra:[],scope:null});
  const look=()=>mode.value==='look', family=()=>mode.value==='family';
  const story=()=>$('lookView').value==='story';
  function activeTask() {
    if (!sessions) return;
    if (!look()) return sessions[mode.value];
    if (!sessions.look.has(person.value)) sessions.look.set(person.value,task());
    return sessions.look.get(person.value);
  }
  function cancelImport(message='',wipe=false) {
    ++fileTurn;
    draft=null;
    check.textContent=message;
    apply.disabled=true;
    $('castPreview').replaceChildren();
    if (wipe) {
      form.value=file.value='';
      $('castBatch').open=false;
    }
  }
  function closePair() {
    pair.replaceChildren();
    pair.hidden=true;
  }
  function clear(message='') {
    ++ticket;
    sessions=stamp=ids=null;
    loaded=false;
    cancelImport('',true);
    closePair();
    $('castWork').hidden=true;
    for (const el of [photo,roles,report,picture,$('castNow'),$('castNote'),$('castCue')])
      el.replaceChildren();
    for (const input of desk.querySelectorAll('input[type=number]')) input.value='1';
    for (const el of [person,$('lookView'),filter,$('castGeneration')]) el.selectedIndex=0;
    text('castIntro',message);
  }
  function valid() {
    if (!stamp || !sheet.open || !desk.open) return false;
    if (stamp===key()) return true;
    clear('项目已变化，请收起后重新打开。');
    return false;
  }
  function store(what) {
    const action=activeTask();
    if (action.undo.length>=500) action.undo.shift();
    action.undo.push({at:action.at,...what});
  }
  function replace(row) {
    const {rows,at}=activeTask();
    store({old:rows.get(at)});
    if (row) rows.set(at,row);
    else rows.delete(at);
    render();
  }
  function line(title,at) {
    const group=node('div',null,'castLine');
    group.append(node('span',title));
    if (at!=null) group.append(button('查看第 '+(ids[at]+1)+' 张',()=>go(at)));
    report.append(group);
    return group;
  }
  const display=row=>row.cue+' · '+row.roles.join('、');
  function number(id,limit=999) {
    const raw=$(id).value;
    return /^[1-9]\d{0,3}$/.test(raw) && +raw<=limit ? +raw:0;
  }
  function toggleRoles(checked=[]) {
    for (const b of roles.children) press(b,checked.includes(b.textContent));
  }
  const selected=()=>[...roles.querySelectorAll('[aria-pressed=true]')].map(b=>b.textContent);
  function options(row=null,retain=false) {
    const t=activeTask();
    const chosen=retain?selected():row?.roles||[];
    const defaults=family()?['祖辈甲','祖辈乙','父母甲','父母乙','子女甲','子女乙','子女丙']:
      ['主角甲','主角乙','配角甲','配角乙','群演甲','群演乙'];
    const all=[...t.needs,...t.rows.values()];
    const show=row?.show||number('castShow')||1;
    const action=row?.action||$('castCue').value;
    const scoped=all.filter(r=>r.show===show);
    const available=[...new Set([...defaults,...t.extra,...scoped.flatMap(r=>r.roles)])];
    if (family()) {
      const rank=label=>{
        const i=generations.findIndex(g=>label.startsWith(g));
        const suffix=label.slice(generations[i].length);
        return i*100+(Number(suffix)||familySuffix.indexOf(suffix)+1);
      };
      available.sort((a,b)=>rank(a)-rank(b));
    }
    roles.replaceChildren();
    for (const tag of available) {
      const control=button(tag,()=>press(control,control.getAttribute('aria-pressed')!=='true'));
      roles.append(control);
    }
    toggleRoles(chosen);
    $('castCue').replaceChildren();
    const actions=new Set([...defaultActions,...scoped.map(r=>r.action).filter(Boolean)]);
    for (const label of actions) $('castCue').add(new Option(label,label));
    if (actions.has(action)) $('castCue').value=action;
  }
  function readBatch() {
    if (!valid() || look()) return;
    cancelImport();
    const t=activeTask();
    try {
      const added=readCastPlan(form.value,family(),t.needs);
      const all=[...t.needs,...added,...t.rows.values()];
      for (const show of new Set(added.map(row=>row.show))) {
        const group=all.filter(row=>row.show===show);
        if (new Set([...t.extra,...group.flatMap(row=>row.roles)]).size>64)
          throw Error('每场最多 64 种自定义角色，请分场核对。');
      }
      draft={t,added,needs:t.needs,raw:form.value};
      for (const row of added) $('castPreview').append(node('div',display(row)+' · 至少 '+row.minimum+' 张'));
      check.textContent='待加入 '+added.length+' 组，共需 '+added.reduce((n,r)=>n+r.minimum,0)+' 张次。未改动逐帧记录。';
      apply.disabled=false;
    } catch(err) { check.textContent=err.message; }
  }
  form.oninput=()=>cancelImport();
  $('castChoose').onclick=()=>file.click();
  file.onchange=async()=>{
    if (!valid() || look()) return;
    const source=file.files[0], t=activeTask();
    if (!source) return;
    cancelImport('正在本机读取…');
    const turn=fileTurn;
    file.value=form.value='';
    const current=()=>turn===fileTurn && valid() && t===activeTask() && $('castBatch').open;
    try {
      if (source.size>192000) throw Error('文件过大，请按场次拆分后再试。');
      const content=new TextDecoder('utf-8',{fatal:true}).decode(await source.arrayBuffer());
      if (!current()) return;
      form.value=content;
      readBatch();
    } catch(err) {
      if (current()) check.textContent=err instanceof TypeError?'请保存为 UTF-8 CSV 后重试。':err.message;
    }
  };
  $('castBatch').ontoggle=()=>{ if (!$('castBatch').open) cancelImport(); };
  $('castCheck').onclick=readBatch;
  apply.onclick=()=>{
    if (!valid() || look()) return;
    const t=activeTask();
    if (draft?.t!==t || draft.needs!==t.needs || draft.raw!==form.value)
      return cancelImport('清单已变化，请重新预览。');
    store({needs:t.needs});
    t.needs=[...t.needs,...draft.added];
    const count=draft.added.length;
    cancelImport('',true);
    filter.value='all';
    options(null,true);
    render();
    note('已加入 '+count+' 组必拍。点击下方「核对这组」定位，按画面逐张记录。');
  };
  $('castShow').onchange=()=>{if (valid() && !look()) options(null,true);};
  $('castAddRelative').onclick=()=>{
    if (!valid() || !family()) return;
    const t=activeTask(), group=$('castGeneration').value;
    const used=new Set([...roles.children].map(b=>b.textContent));
    if (used.size>=64) return note('本场角色过多，请分组核对。');
    let n=1;
    while (used.has(familyTag(group,n))) n++;
    const code=familyTag(group,n);
    t.extra.push(code);
    options(null,true);
    [...roles.children].find(b=>b.textContent===code)?.focus();
    note('已增加 '+code+'。请按画面确认是否同框。');
  };
  function coverageReport(t) {
    const coverage=castCoverage(t.needs,t.rows);
    const gaps=coverage.filter(r=>r.short);
    report.append(node('strong','必拍 '+coverage.length+' 组 · 缺少 '+gaps.length+' 组 · 已记录 '+t.rows.size+' 帧'));
    if (gaps.length) report.append(node('small','按组合还差 '+gaps.reduce((n,r)=>n+r.short,0)+' 张次。同一帧可满足不同组合。'));
    const needs=t.needs;
    coverage.forEach((item,i)=>{
      if (filter.value==='met' && item.short || filter.value==='gap' && !item.short) return;
      const group=line(display(item)+' · '+(item.matches.length ? item.matches.length+' 张同框' : '缺少同框')+
        (item.short?' · 还差 '+item.short+' 张':' · 数量已足'),item.matches[0]);
      group.dataset.gap=String(!!item.short);
      const live=()=>valid() && t===activeTask() && t.needs===needs;
      group.append(button('核对这组',()=>{
        if (!live()) return;
        $('castShow').value=item.show;
        $('castAct').value=item.act;
        $('castMinimum').value=item.minimum;
        options(item);
        toggleRoles();
        $('castShow').focus();
        note('目标为 '+display(item)+'。请仅勾选照片中实际出现的角色。');
      }));
      if (item.short && item.closest) {
        const {at,absent}=item.closest;
        group.append(button('第 '+(ids[at]+1)+' 张缺 '+absent.join('、'),()=>go(at)));
      }
      if (item.matches.length>1) {
        const expand=button('查看全部 '+item.matches.length+' 张',()=>{
          if (!live() || !expand.isConnected) return;
          const view=node('select');
          view.setAttribute('aria-label','查看同框照片 · '+display(item));
          view.add(new Option('查看全部 '+item.matches.length+' 张',''));
          for (const at of item.matches) view.add(new Option('图库第 '+(ids[at]+1)+' 张',String(at)));
          view.onchange=()=>{if(live() && view.value) go(+view.value);};
          expand.replaceWith(view);
          view.focus();
        });
        group.append(expand);
      }
      group.append(button('移除必拍',()=>{
        if (!live()) return;
        store({needs});
        t.needs=needs.filter((_,n)=>n!==i);
        cancelImport();
        options(null,true);
        note('已移除一组必拍。');
        render();
      }));
    });
  }
  function compareLook(t,a,b) {
    if (!valid() || t!==activeTask()) return;
    closePair();
    pair.hidden=false;
    const anchor=t.at;
    for (const at of [a,b]) {
      const row=t.rows.get(at), cell=node('div'), image=img(ids[at],true);
      image.alt='图库第 '+(ids[at]+1)+' 张';
      const retry=image.onerror;
      image.onerror=()=>{
        if (!image.isConnected || !valid() || t!==activeTask() || t.at!==anchor) return;
        retry();
        if (image.dataset.failed) image.replaceWith(node('small','预览不可用，请检查连接并重新对照。'));
      };
      cell.append(image,node('small','服装 '+row.outfit+' · 妆面 '+row.makeup+' · 背景 '+row.set),
        button('查看第 '+(ids[at]+1)+' 张',()=>go(at)));
      pair.append(cell);
    }
    const dismiss=button('收起造型对照',closePair);
    pair.append(dismiss);
    dismiss.focus({preventScroll:true});
    pair.scrollIntoView({block:'nearest'});
  }
  const position=(row,at)=>story()?row.order:at+1;
  const earlier=t=>{
    const now=t.rows.get(t.at);
    if (!now) return false;
    return [...t.rows].some(([i,r])=>position(r,i)+1===position(now,t.at));
  };
  function lookReport(t) {
    const parts=wardrobeSegments(t.rows,story());
    const order=story()?'剧情':'选区';
    report.append(node('strong','人物 '+person.value+' · 共 '+parts.length+' 段 · 未记录 '+(ids.length-t.rows.size)+' 帧'));
    const here=[...sessions.look].filter(([,track])=>track.rows.has(t.at)).map(([name])=>name);
    if (here.length) report.append(node('small','本帧已记录人物 '+here.join('、')));
    parts.forEach((part,n)=>{
      const group=line(order+' '+part.start+'–'+part.end+' 帧 · 服装 '+part.outfit+' · 妆面 '+
        part.makeup+' · '+part.sets.size+' 种背景'+(part.cut?' · 手动分段':'')+
        (part.gap?' · 中间缺记录':'')+(part.again?' · 回到第 '+part.again.n+' 段造型':''),part.firstFrame);
      if (n) group.append(button('对照段间变化',()=>compareLook(t,parts[n-1].lastFrame,part.firstFrame)));
      if (part.again) group.append(button('对照上次造型',()=>compareLook(t,part.again.at,part.firstFrame)));
    });
  }
  function render() {
    if (!valid()) return;
    closePair();
    const t=activeTask(), {at,rows}=t, row=rows.get(at);
    $('castPrev').disabled=at===0;
    $('castNext').disabled=at===ids.length-1;
    $('castUndo').disabled=!t.undo.length;
    $('castRemove').disabled=!row;
    $('lookSave').disabled=$('castMatch').disabled=!loaded;
    $('lookCut').disabled=!look() || !loaded || !earlier(t);
    text('lookCut',(story()?row?.storyCut:row?.cut)?'撤下分段':'从此分段');
    text('castMatch',row?'更新本帧角色':'记录当前帧');
    text('castNow',!loaded?($('castRetry').hidden?'正在读取预览…':'预览不可用，请重试。'):
      !row?'此帧尚未记录':look()?'人物 '+person.value+' · 服装 '+row.outfit+' · 妆面 '+row.makeup+
        ' · 背景 '+row.set+' · 剧情 '+row.order:display(row));
    report.replaceChildren();
    if (look()) lookReport(t);
    else coverageReport(t);
  }
  function go(at) {
    if (!valid() || at<0 || at>=ids.length) return;
    const token=++ticket, t=activeTask();
    t.at=photo.selectedIndex=at;
    loaded=false;
    $('castRetry').hidden=true;
    const row=t.rows.get(at);
    if (look()) {
      $('lookOrder').value=row?.order||at+1;
      for(const [id,key] of [['lookOutfit','outfit'],['lookMakeup','makeup'],['lookSet','set']])
        $(id).value=row?.[key]||t.last?.[key]||1;
    } else {
      if (row) {
        $('castShow').value=row.show;
        $('castAct').value=row.act;
      }
      options(row);
    }
    const image=img(ids[at],true);
    image.alt='图库第 '+(ids[at]+1)+' 张';
    const retry=image.onerror;
    image.onload=()=>{
      if (token!==ticket || !valid() || t!==activeTask()) return;
      loaded=true;
      render();
    };
    image.onerror=()=>{
      if (token!==ticket || !valid()) return;
      retry();
      if (image.dataset.failed) {
        $('castRetry').hidden=false;
        render();
      }
    };
    picture.replaceChildren(image);
    note('');
    render();
  }
  function switchTask() {
    if (!valid()) return;
    cancelImport('',true);
    $('castPlan').hidden=$('castScope').hidden=look();
    $('castLook').hidden=!look();
    $('castActRow').hidden=$('castCueRow').hidden=family();
    $('castGenerationRow').hidden=$('castAddRelative').hidden=!family();
    text('castHint',family()?'仅使用本场角色，不录姓名。选择需同框的亲属，再逐张记录实际在场角色。':
      '按场次、幕次和动作核对。导入节目单可增补角色和动作。');
    text('castImportTitle',family()?'导入家庭合影组合':'导入节目单');
    text('castFormat',family()?'每行填场次、角色和最低张数。仅用代际代号。数字 1 至 10 对应甲至癸。':
      '每行填场次、幕次、动作、角色和最低张数。角色之间用 + 连接。仅填节目角色代号。');
    form.placeholder=family()?'场次,角色,最低\n1,祖辈1+父母1+子女4,2':'场次,幕次,动作,角色,最低\n1,2,返场,舞者A+舞者B,2';
    filter.value='all';
    roles.replaceChildren();
    $('castShow').value=$('castAct').value=$('castMinimum').value='1';
    $('castCue').selectedIndex=0;
    go(activeTask().at);
  }
  function save(plan) {
    if (!valid() || look() || (!plan && !loaded)) return;
    const picked=selected();
    const show=number('castShow'), act=family()?1:number('castAct');
    const action=family()?'':$('castCue').value;
    if (!show || !act) return note('请使用 1 至 999 的整数编号。');
    if (!picked.length) return note('请先选择本场角色。');
    const cue=cueName(show,act,action,family());
    const row={show,act,action,cue,roles:picked};
    const t=activeTask();
    if (plan) {
      row.minimum=number('castMinimum',500);
      if (!row.minimum) return note('最低同框张数应为 1 至 500。');
      if (t.needs.some(r=>needKey(r)===needKey(row))) return note('已列入必拍，无需重复添加。');
      if (t.needs.length>=120) return note('本轮已有 120 组，请分场核对。');
      store({needs:t.needs});
      t.needs=[...t.needs,row];
      cancelImport();
      toggleRoles();
      render();
      return note('已加入必拍，尚未记录照片。请按实际画面勾选角色。');
    }
    if (t.rows.has(t.at) && t.rows.get(t.at).cue!==cue)
      return note('本帧属于不同场次或动作。如需改归属，请先移除本帧记录。');
    replace(row);
    note('已记录当前帧。');
  }
  $('castNeed').onclick=()=>save(true);
  $('castMatch').onclick=()=>save(false);
  $('lookSave').onclick=()=>{
    if (!valid() || !look() || !loaded) return;
    const t=activeTask(), old=t.rows.get(t.at);
    const [outfit,makeup,set]=['lookOutfit','lookMakeup','lookSet'].map(id=>number(id));
    const order=number('lookOrder',9999);
    if (!outfit || !makeup || !set) return note('请使用 1 至 999 的造型编号。');
    if (!order) return note('剧情序号应为 1 至 9999。');
    for (const [at,row] of t.rows)
      if (at!==t.at && row.order===order) return note('剧情序号已用于第 '+(ids[at]+1)+' 张，请核对。');
    t.last={outfit,makeup,set};
    replace({outfit,makeup,set,order,cut:!!old?.cut,storyCut:old?.order===order && !!old?.storyCut});
    note('已记录本帧人物 '+person.value+' 的造型。');
  };
  $('lookCut').onclick=()=>{
    if (!valid() || !loaded || !look()) return;
    const t=activeTask(), row=t.rows.get(t.at), key=story()?'storyCut':'cut';
    if (!earlier(t)) return;
    replace({...row,[key]:!row[key]});
    note(row[key]?'已撤下手动分段。':'已从当前帧开始新段。');
  };
  person.onchange=()=>{ if (valid() && look()) go(photo.selectedIndex); };
  $('lookView').onchange=filter.onchange=render;
  $('castRemove').onclick=()=>{
    if (!valid()) return;
    replace(null);
    go(activeTask().at);
  };
  $('castUndo').onclick=()=>{
    if (!valid()) return;
    const t=activeTask(), change=t.undo.pop();
    if (!change) return;
    if (change.needs) {
      t.needs=change.needs;
      cancelImport();
    } else if (change.old) t.rows.set(change.at,change.old);
    else t.rows.delete(change.at);
    if (look()) t.last=t.rows.get(change.at);
    go(change.at);
    note('已撤销上一步。');
  };
  $('castPrev').onclick=()=>{ if(valid()) go(activeTask().at-1); };
  $('castNext').onclick=()=>{ if(valid()) go(activeTask().at+1); };
  $('castRetry').onclick=()=>{ if(valid()) go(activeTask().at); };
  photo.onchange=()=>go(photo.selectedIndex);
  mode.onchange=switchTask;
  desk.ontoggle=()=>{
    if (!desk.open || !sheet.open) return cancelImport();
    if (stamp && stamp===key()) return go(activeTask().at);
    clear();
    if (!chosen.size || chosen.size>500) return text('castIntro','请在图库选择 1 至 500 张候选。');
    ids=[...chosen].sort((a,b)=>a-b);
    ids.forEach((id,n)=>photo.add(new Option((n+1)+' / '+ids.length+' · 图库第 '+(id+1)+' 张',String(n))));
    sessions={stage:task(),family:task(),look:new Map()};
    stamp=key();
    text('castIntro','逐帧人工核对。仅本窗口保留，关闭现场后清除，不写入人物资料或判片。');
    $('castWork').hidden=false;
    switchTask();
  };
  sheet.addEventListener('close',()=>{desk.open=false;clear();});
})();
