// Contract scope is local to one order. No delivery transport exists in this desk.
const openDispatch = (() => {
  const desk=$('dispatchDesk'), list=$('dispatchOrders'), pick=$('dispatchPick'),
    mode=$('dispatchMode'), to=$('dispatchTo'), pair=$('dispatchPair');
  const channels={client:'客户版',social:'社交版',print:'打印版'};
  const dim={client:3000,social:1440,print:6000};
  const flags={private:'私人',public:'公开',ads:'广告'};
  const actions={generated:'已生成',handoff:'已交接',received:'客户确认收件',rework:'客户提出返工',
    revoke:'收回本单授权',hold:'法律保留',complaint:'未结投诉',quarantine:'隔离本机副本'};
  const risks={person:'人像',plate:'车牌',address:'地址'};
  const inputs={}, status=s=>text('dispatchStatus',s);
  let binding, generation=0, rows=[], proofs={}, inspected=null, pending=null;
  const addOptions=(el,labels)=>el.replaceChildren(...Object.entries(labels).map(([key,v])=>new Option(v,key)));
  for(const [key,v] of Object.entries(flags)) {
    const label=node('label',v+'授权'), select=node('select');
    select.id='dispatch-'+key;
    addOptions(select,{unknown:'待核',allow:'允许',deny:'不允许'});
    label.append(select);
    $('dispatchScopes').append(label);
  }
  for(const [key,v] of Object.entries(channels)) {
    const label=node('label',null,'pcCheck'), input=node('input');
    input.type='checkbox';input.id='output-'+key;
    label.append(input,node('span',v+' · '+dim[key]+' px'));
    $('dispatchChannels').append(label);
  }
  const board=$('dispatchCanvas'), sketch=$('dispatchSketch'), kind=$('dispatchKind');
  let draft={}, edits=[], guide=null, drag=null, impact=null, bus=null, expiryTimer=0;
  const busy=()=>desk.getAttribute('aria-busy')==='true';
  let maskTouch=null;
  const sketches=new Map();
  const pointOf=e=>{
    const rect=board.getBoundingClientRect();
    return [Math.min(1,Math.max(0,(e.clientX-rect.left)/rect.width)),
      Math.min(1,Math.max(0,(e.clientY-rect.top)/rect.height))];
  };
  const bounds=(a,b)=>[Math.min(a[0],b[0]),Math.min(a[1],b[1]),
    Math.max(a[0],b[0]),Math.max(a[1],b[1])].map(x=>Math.round(x*1000)/1000);
  const valid=box=>box.every(n=>typeof n==='number'&&Number.isFinite(n)&&n>=0&&n<=1) &&
    box[0]<box[2]&&box[1]<box[3];
  function remember() {
    if(edits.length===64) edits.shift();
    edits.push(structuredClone(draft));
    $('dispatchUndoBox').disabled=false;
  }
  function hideGuide() {
    maskTouch=null;
    drag=guide=null;
    board.width=board.height=0;
    sketch.hidden=true;
    $('dispatchGuide').hidden=false;
  }
  function paint() {
    if(!guide) return;
    const ctx=board.getContext('2d'), w=board.width, h=board.height;
    ctx.drawImage(guide,0,0,w,h);
    const unit=w/Math.max(180,board.clientWidth);
    function mark(box,label,active) {
      if(!valid(box)) return;
      const [x,y,r,b]=box;
      const rect=[x*w,y*h,(r-x)*w,(b-y)*h];
      const ink=active?'#ffd66e':'#93e5d2';
      ctx.fillStyle='rgba(9,15,21,.62)';ctx.fillRect(...rect);
      ctx.lineWidth=4*unit;ctx.strokeStyle='#11181f';ctx.strokeRect(...rect);
      ctx.lineWidth=2*unit;ctx.strokeStyle=ink;ctx.strokeRect(...rect);
      ctx.font='600 '+12*unit+'px system-ui';
      const width=ctx.measureText(label).width+12*unit;
      const left=Math.max(0,Math.min(x*w,w-width)), top=Math.max(0,y*h-24*unit);
      ctx.fillStyle=ink;ctx.fillRect(left,top,width,22*unit);
      ctx.fillStyle='#10191f';ctx.fillText(label,left+6*unit,top+16*unit);
    }
    for(const [key,item] of Object.entries(draft)) if(item.mode==='cover')
      item.boxes.forEach((box,i)=>mark(box,risks[key]+' '+(i+1),key===kind.value&&item.index===i));
    if(drag) mark(bounds(drag.start,drag.end),'新增'+risks[kind.value],true);
  }
  function fillRegion(key) {
    const {select,rect,tools,list,add}=inputs[key], d=draft[key];
    select.value=d.mode;
    tools.hidden=d.mode!=='cover';
    list.replaceChildren(...d.boxes.map((_,i)=>new Option(risks[key]+' '+(i+1)+' / '+d.boxes.length,i)));
    list.value=d.index;
    add.disabled=d.boxes.length>=32;
    rect.forEach((field,i)=>{
      field.parentNode.hidden=tools.hidden;
      const n=d.boxes[d.index]?.[i];
      field.value=typeof n==='number'?String(Math.round(n*1000)/10):'';
    });
  }
  function refreshMask(key) {
    kind.value=key;
    fillRegion(key);invalidate();paint();
  }
  function append(key,box) {
    const d=draft[key];
    const empty=d.mode==='cover'?d.boxes.findIndex(b=>b.every(n=>n===null)):-1;
    if(empty===-1 && d.boxes.length>=32) return status('本类已标记 32 处，请核对现有区域。');
    remember();
    d.mode='cover';d.index=empty===-1?d.boxes.length:empty;
    d.boxes[d.index]=box;
    refreshMask(key);
    status('已添加'+risks[key]+' '+(d.index+1)+'。请核对所有区域。');
  }
  $('dispatchHide').onclick=()=>{hideGuide();$('dispatchGuide').focus();};
  const undoBox=$('dispatchUndoBox');
  function undoMask(){
    if(busy() || !edits.length || undoBox.disabled) return;
    draft=edits.pop();
    undoBox.disabled=!edits.length;
    for(const k of Object.keys(inputs))fillRegion(k);
    invalidate();paint();status('已撤销标记，请重新核对副本。');
  }
  undoBox.onclick=undoMask;
  // A canvas drag may suppress the next compatibility click. Bind a touch
  // to its original channel and draft, and never also apply a synthetic click.
  // Only local mask editing and preview buttons use this path.
  function maskButton(button) {
    const activate=button.onclick;
    let handled=false;
    button.onpointerdown=e=>{
      handled=false;
      maskTouch=e.pointerType==='touch' && e.isPrimary && e.button===0 && !busy()
        ? {button,id:e.pointerId,x:e.clientX,y:e.clientY,history:edits,count:edits.length} : null;
    };
    button.onpointercancel=()=>{maskTouch=null;};
    button.onpointerup=e=>{
      const down=maskTouch;
      if(!down || down.button!==button || down.id!==e.pointerId) return;
      maskTouch=null;
      handled=true;
      const bounds=button.getBoundingClientRect();
      if(busy() || button.disabled || edits!==down.history || edits.length!==down.count ||
         Math.hypot(e.clientX-down.x,e.clientY-down.y)>12 ||
         e.clientX<bounds.left || e.clientX>bounds.right ||
         e.clientY<bounds.top || e.clientY>bounds.bottom) return;
      activate();
    };
    button.addEventListener('touchend',e=>{
      if(handled && e.cancelable) e.preventDefault();
    },{passive:false});
    button.onclick=e=>{
      if(handled && e.detail>0){handled=false;return;}
      activate();
    };
  }
  maskButton(undoBox);
  const resizeBoard=new ResizeObserver(()=>{if(guide)paint();});
  resizeBoard.observe(board);
  board.onpointerdown=e=>{
    if(!guide || busy() || drag || e.button!==0 || !e.isPrimary) return;
    drag={id:e.pointerId,start:pointOf(e),end:pointOf(e)};
    e.preventDefault();
    board.setPointerCapture(e.pointerId);
  };
  board.onpointermove=e=>{
    if(drag?.id!==e.pointerId) return;
    drag.end=pointOf(e);
    if (!drag.frame) drag.frame=requestAnimationFrame(()=>{if(drag)drag.frame=0;paint();});
  };
  board.onlostpointercapture=board.onpointercancel=e=>{
    if(drag?.id===e.pointerId) {drag=null;paint();}
  };
  board.onpointerup=e=>{
    if(drag?.id!==e.pointerId) return;
    const box=bounds(drag.start,pointOf(e));
    drag=null;
    if(busy()||!guide) return paint();
    if(!valid(box)) {paint();return status('请拖动标记一个有宽度和高度的区域。');}
    append(kind.value,box);
  };
  // Firefox touch emulation and some trackpads may emit only mouse events.
  // A pointer gesture owns the drag until release, including compatibility clicks.
  board.onmousedown=e=>{
    if(!guide || busy() || drag || e.button!==0 || e.sourceCapabilities?.firesTouchEvents) return;
    e.preventDefault();
    drag={id:'mouse',start:pointOf(e),end:pointOf(e)};
  };
  window.addEventListener('mousemove',e=>{
    if(drag?.id==='mouse')board.onpointermove({pointerId:'mouse',clientX:e.clientX,clientY:e.clientY});
  });
  window.addEventListener('mouseup',e=>{
    if(drag?.id==='mouse')board.onpointerup({pointerId:'mouse',clientX:e.clientX,clientY:e.clientY});
  });
  window.addEventListener('blur',()=>{if(drag){drag=null;paint();}});
  kind.onchange=paint;
  for(const [key,v] of Object.entries(risks)) {
    const group=node('div',null,'pcRow'), field=node('label',v), select=node('select');
    select.id='risk-'+key;
    addOptions(select,{'':'待核',absent:'未出现',cover:'遮挡'});
    field.append(select);
    const tools=node('div',null,'dispatchTools'), list=node('select');
    tools.hidden=true;
    list.setAttribute('aria-label',v+'区域');
    list.onchange=()=>{draft[key].index=+list.value;kind.value=key;fillRegion(key);paint();};
    const add=button('添加',()=>{append(key,Array(4).fill(null));inputs[key].rect[0].focus();});
    const remove=button('移除',()=>{
      remember();
      const d=draft[key];
      d.boxes.splice(d.index,1);
      d.index=Math.max(0,d.index-1);
      if(!d.boxes.length)d.mode='';
      refreshMask(key);
      if(tools.hidden)select.focus();else list.focus();
    });
    add.setAttribute('aria-label','添加'+v+'区域');
    remove.setAttribute('aria-label','移除当前'+v+'区域');
    maskButton(add);
    maskButton(remove);
    tools.append(list,add,remove);
    group.append(field,tools);
    const rect=['左','上','右','下'].map((side,i)=>{
      const label=node('label',side+' %'), input=node('input');
      label.hidden=true;input.type='number';input.min='0';input.max='100';input.step='0.1';
      input.setAttribute('aria-label',v+' '+side+'边界百分比');
      input.oninput=()=>{
        remember();
        const d=draft[key];
        d.boxes[d.index][i]=input.value && input.checkValidity()?input.valueAsNumber/100:null;
        kind.value=key;invalidate();paint();
      };
      label.append(input);group.append(label);return input;
    });
    $('dispatchRisks').append(group);
    inputs[key]={select,rect,tools,list,add};
    select.onchange=()=>{
      remember();
      const d=draft[key];
      d.mode=select.value;
      if(d.mode==='cover'&&!d.boxes.length)d.boxes.push(Array(4).fill(null));
      refreshMask(key);
    };
  }
  const current=()=>rows.find(row=>row.order===list.value);
  const task=()=>({order:current().order,ticket:current().ticket});
  function cancel() {
    pending=null;
    $('dispatchConfirm').hidden=true;
  }
  function invalidate(reset=true) {
    cancel(); status(''); pair.replaceChildren();
    inspected=null;
    $('dispatchAccept').disabled=true;
    if (reset) {
      delete proofs[pick.value];
      if(pick.value)sketches.set(pick.value,draft);
    }
    const total=pick.options.length,n=Object.keys(proofs).length;
    text('dispatchCount',n+' / '+total+' 已确认');
    $('dispatchGenerate').disabled=!total||total!==n;
    for (const option of pick.options)
      option.textContent=(proofs[option.value]?'已核 · ':sketches.has(option.value)?'草稿 · ':'')+option.dataset.label;
  }
  function loadRisk() {
    hideGuide();invalidate(false);
    edits=[];draft={};kind.value='person';
    $('dispatchUndoBox').disabled=true;
    for (const key of Object.keys(inputs)) {
      const value=proofs[pick.value]?.boxes[key];
      const boxes=Array.isArray(value)?structuredClone(Array.isArray(value[0])?value:[value]):[];
      draft[key]=sketches.get(pick.value)?.[key]||{mode:boxes.length?'cover':value||'',boxes,index:0};
      fillRegion(key);
    }
  }
  function readBoxes() {
    const boxes={};
    for(const [key,{select,rect}] of Object.entries(inputs)) {
      const d=draft[key];
      if(!d.mode) { select.focus();throw Error('请核对'+risks[key]+'暴露情况。'); }
      if(d.mode==='absent') {boxes[key]='absent';continue;}
      const invalid=d.boxes.findIndex(box=>!valid(box));
      if(invalid!==-1 || !d.boxes.length) {
        d.index=Math.max(0,invalid);fillRegion(key);
        rect[0].focus();
        throw Error('请检查'+risks[key]+' '+(d.index+1)+' 的四条边界。左、上应分别小于右、下。');
      }
      boxes[key]=structuredClone(d.boxes);
    }
    return boxes;
  }
  function clearReports() {
    impact=null;
    for(const id of ['dispatchImpact','dispatchAudit']) {
      $(id+'Panel').hidden=true;
      $(id+'Rows').replaceChildren();
    }
    text('dispatchHeld','');
  }
  const stale = new Set();
  function loseAccess(reason) {
    if(!desk.open)return;
    if(current()) stale.add(current().ticket);
    ++generation;
    clearTimeout(expiryTimer);hideGuide();clearReports();cancel();
    inspected=null;proofs={};draft={};edits=[];sketches.clear();
    pair.replaceChildren();
    $('dispatchEvents').replaceChildren();
    $('dispatchEvidence').value='';
    $('dispatchReview').hidden=true;
    $('dispatchAccept').disabled=$('dispatchGenerate').disabled=true;
    $('dispatchHistory').hidden=true;
    text('dispatchSummary','请刷新订单。');
    status(reason);
  }
  function watchExpiry() {
    clearTimeout(expiryTimer);
    const r=current();
    if(!r || r.blocked || !desk.open) return;
    const ms=Math.min(Date.parse(r.expiry),Date.parse(r.retention))-Date.now();
    if(ms<=0) {
      if(!r.batch) return loseAccess('授权或保留期已到，已移除本页预览。');
      // Preserve access to withdrawal and audits of existing deliveries.
      r.blocked='授权或保留期已到期';
      render();
      status('授权或保留期已到，已取消待确认操作。请刷新核对保留期限。');
      return;
    }
    expiryTimer=setTimeout(watchExpiry,Math.min(ms,2147483647));
  }
  document.addEventListener('visibilitychange',()=>{
    if(desk.open&&document.hidden&&current()&&!current().batch)
      loseAccess('页面已离开，预览已清除。请刷新并重新核对授权。');
  });
  function panelRow(parent,label,detail) {
    const line=node('div',null,'dispatchMeasure');
    line.append(node('strong',label),node('span',detail));
    parent.append(line);
  }
  function size(bytes) {
    return bytes>=1048576?(bytes/1048576).toFixed(1)+' MiB':Math.ceil(bytes/1024)+' KiB';
  }
  function showImpact(data) {
    impact=data;
    const panel=$('dispatchImpactRows');
    panel.replaceChildren();
    for(const [key,counts] of Object.entries(data.channels)) {
      panelRow(panel,channels[key],counts.images+' 份成品 · '+counts.thumbs+' 张预览 · '+counts.archives+' 个 ZIP · '+size(counts.bytes));
    }
    const reason=data.held.map(k=>actions[k]).join('、');
    text('dispatchHeld','共 '+size(data.total.bytes)+' · '+(data.isolated?'已隔离':reason?'暂停隔离 · '+reason:data.eligible?'已到期，可二次确认':'保留期内，不可隔离'));
    $('dispatchImpactPanel').hidden=false;
    $('dispatchImpactTitle').focus();
    status('已检查隔离范围，文件未移动。');
  }
  function showAudit(data) {
    const panel=$('dispatchAuditRows');
    panel.replaceChildren();
    const kind={image:'成品',thumb:'预览'}, source={folder:'目录',zip:'压缩包'};
    const types={inventory:'文件清单不符',bytes:'压缩包字节变化',changed:'文件变化',changedOrMissing:'变化或缺失',
      missing:'缺少文件',unreadable:'无法读取',unavailable:'目录不可用',format:'格式不符'};
    for(const [key,{matches:m,issues}] of Object.entries(data.results||{})) {
      panelRow(panel,channels[key],(issues.length?'需复核':'一致')+' · 成品 '+m.image+' / '+m.expectedPairs+
        ' · 预览 '+m.thumb+' / '+m.expectedPairs+' · ZIP 内 '+m.zipMembers+' / '+(m.expectedPairs*2));
      for(const problem of issues) {
        const parts=problem.split('.');
        panel.append(node('p',source[parts[0]]+(parts.length===4?' · 第 '+parts[1]+' 张'+kind[parts[2]]:'')+
          ' · '+types[parts.at(-1)]));
      }
    }
    if(!data.batch)panelRow(panel,'尚未生成','本单只有授权记录，没有可复算的文件。');
    if(data.differences.includes('missing'))panelRow(panel,'目录不可用','请检查交付副本所在磁盘。');
    if(data.differences.includes('inventory'))panelRow(panel,'顶层清单不符','请检查目录是否有缺失或额外文件。');
    $('dispatchAuditPanel').hidden=false;
    $('dispatchAuditTitle').focus();
  }
  function permittedChannels(r, action) {
    if(!r.batch) return [];
    const last=new Map();
    for(const e of r.events) for(const c of e.channels||[]) last.set(c,e.type);
    return r.channels.filter(c=>{
      const prior=last.get(c);
      if(action==='handoff') return !r.blocked && !prior;
      if(action==='received') return prior==='handoff';
      if(action==='rework') return prior==='handoff'||prior==='received';
      return false;
    });
  }
  function changeMode() {
    cancel();
    const proof=['handoff','received','rework'].includes(mode.value);
    $('dispatchTarget').hidden=$('dispatchRef').hidden=!proof;
    to.replaceChildren(...permittedChannels(current(),mode.value).map(c=>new Option(channels[c],c)));
    $('dispatchEvidence').value='';
  }
  function render() {
    const r=current();
    proofs={};sketches.clear();clearReports();cancel();
    $('dispatchImpact').hidden=$('dispatchImpactHint').hidden=!r?.batch;
    pick.replaceChildren();
    $('dispatchNew').hidden=!!r;
    if(r && stale.has(r.ticket)) return loseAccess('本单记录已变化，请刷新后继续。');
    $('dispatchReview').hidden=!r||!!r.blocked||!!r.batch;
    $('dispatchHistory').hidden=!r;
    text('dispatchSummary',r? (r.blocked||'授权已登记')+' · '+r.channels.map(c=>channels[c]).join(' / ')+
      ' · '+new Date(r.expiry).toLocaleString('zh-CN')+' 到期':'');
    if (r) {
      for (const c of r.channels) for(const i of binding.indices) {
        const option=new Option('',c+'-'+i);
        option.dataset.label=channels[c]+' · '+job.rows[i].name;
        pick.add(option);
      }
      text('dispatchRetention',r.count+' 份成品及配套预览 · '+(r.remaining<=0?'保留期已到':'距到期 '+r.remaining+' 天')+
        (r.hold?' · 法律保留':'')+(r.complaint?' · 有未结投诉':'')+(r.batch?.quarantined?' · 已隔离':''));
      $('dispatchEvents').replaceChildren(...r.events.map(e=>node('li',new Date(e.time).toLocaleString('zh-CN')+
        ' · '+actions[e.type]+(e.channels?' · '+e.channels.map(c=>channels[c]).join('、'):'')+
        ('enabled' in e?(e.enabled?' · 生效':' · 解除'):'')+(e.evidence?' · '+e.evidence:''))));
      const labels={};
      for(const k of ['handoff','received','rework'])
        if(permittedChannels(r,k).length) labels[k]=actions[k];
      if(!r.revoked) labels.revoke=actions.revoke;
      for(const k of ['hold','complaint']) labels[k]=(r[k]?'解除':'登记')+actions[k];
      if(r.quarantine) labels.quarantine=actions.quarantine;
      addOptions(mode,labels);
      changeMode();
    }
    loadRisk();
    watchExpiry();
  }
  function refresh(selected) {
    list.replaceChildren(new Option('新建订单',''),...rows.map(r=>new Option(r.order,r.order)));
    list.value=selected||'';
    render();
  }
  async function run(fn) {
    if (desk.getAttribute('aria-busy')==='true') return;
    const turn=generation;
    const enabled=[...desk.querySelectorAll('button, input, select')].filter(x=>!x.disabled);
    desk.setAttribute('aria-busy','true');
    enabled.forEach(x=>x.disabled=true);
    status('正在本机核对…');
    const unlock=()=>{
      enabled.forEach(x=>x.disabled=false);desk.removeAttribute('aria-busy');
      if(turn!==generation)$('dispatchAccept').disabled=$('dispatchGenerate').disabled=true;
    };
    try {
      const finish=await fn();
      unlock();
      if(turn===generation&&desk.open&&job?.id===binding.id&&job.revision===binding.revision) finish();
      else if(desk.open) status('项目已变化，请重新打开。');
    } catch(e) {
      unlock();
      if(turn===generation) {
        if(current() && /交付记录已变化|已收回|订单授权已变化|授权或原片|已到期|范围或画幅|原片发生变化/.test(e.message))
          loseAccess(e.message);
        else status(e.message);
      }
    }
  }
  function confirmAction(label,verb,params) {
    pending={verb,params:{...binding,...params,confirm:true},opener:document.activeElement};
    status(label);
    $('dispatchConfirm').hidden=false;
    $('dispatchBack').focus();
  }
  function reload() {
    const name=list.value, acknowledged=new Set(stale);
    return run(async()=>{
      const data=await api('dispatchList',binding);
      return ()=>{
        rows=data.orders;
        // A notification can arrive after this particular read started.
        for(const id of acknowledged) stale.delete(id);
        refresh(name);
        if(!stale.has(current()?.ticket)) status('已读取本机订单。');
      };
    });
  }
  list.onchange=render;
  pick.onchange=loadRisk;
  mode.onchange=changeMode;
  to.onchange=()=>{cancel();$('dispatchEvidence').value='';};
  desk.oninput=()=>{ if (pending) {cancel();status('内容已修改，请重新确认。');} };
  $('dispatchReload').onclick=reload;
  $('dispatchBack').onclick=()=>{
    const origin=pending?.opener;
    cancel();status('已取消。');origin?.focus();
  };
  $('dispatchYes').onclick=()=>{
    if(!pending)return;
    const {verb,params}=pending;
    cancel();
    run(async()=>{
      const r=await api('dispatch'+verb,params);
      if (params.ticket) bus?.postMessage({ticket:params.ticket});
      return ()=>{
        rows=[r,...rows.filter(x=>x.order!==r.order)];
        refresh(r.order);
        status(r.directory?'已核验并保存到 '+r.directory:r.blocked||'本机记录已更新。');
      };
    });
  };
  function deadline(id, label) {
    const input=$(id), raw=input.value, value=new Date(raw);
    const fail=reason=>{input.focus();throw Error(label+reason);};
    if(!raw||!Number.isFinite(value.getTime())) fail('时间不完整。');
    const wall=d=>new Date(d.getTime()-d.getTimezoneOffset()*60000).toISOString().slice(0,16);
    if(wall(value)!==raw) fail('时间在本机时区不存在，请选择有效时间。');
    // Local Date chooses the earlier instant during a repeated wall-clock hour.
    const later=new Date(value.getTime()+86400000);
    const delta=later.getTimezoneOffset()-value.getTimezoneOffset();
    if(delta>0 && wall(new Date(value.getTime()+delta*60000))===raw)
      fail('时间在本机时区出现两次，请选择不重复的时间。');
    const offset=-value.getTimezoneOffset(), digits=n=>String(n).padStart(2,'0');
    return {iso:value.toISOString(),label:raw.replace('T',' ')+' UTC'+(offset<0?'-':'+')+
      digits(Math.floor(Math.abs(offset)/60))+':'+digits(Math.abs(offset)%60)};
  }
  $('dispatchCreate').onclick=()=>{
    let expiry,retention;
    try {
      expiry=deadline('dispatchExpiry','授权到期');
      retention=deadline('dispatchUntil','保留截止');
    } catch(e) {cancel();status(e.message);return;}
    const order=$('dispatchName').value.trim();
    confirmAction('登记 '+order+' · 授权至 '+expiry.label+' · 保留至 '+retention.label,'Create',{
      order,expiry:expiry.iso,retention:retention.iso,advertising:$('dispatchAd').checked,
      scopes:Object.fromEntries(Object.keys(flags).map(k=>[k,$('dispatch-'+k).value])),
      channels:Object.keys(channels).filter(k=>$('output-'+k).checked)
    });
  };
  $('dispatchGuide').onclick=()=>run(async()=>{
    const key=pick.value,[channel,i]=key.split('-'), ticket=current().ticket;
    const data=await api('dispatchGuide',{...binding,...task(),channel,index:Number(i)});
    const img=new Image();
    img.src='data:image/jpeg;base64,'+data.before;
    await img.decode();
    return ()=>{
      if(pick.value!==key||current()?.ticket!==ticket)return;
      guide=img;board.width=img.naturalWidth;board.height=img.naturalHeight;
      board.style.width='min(100%, '+(46*board.width/board.height)+'vh)';
      sketch.hidden=false;$('dispatchGuide').hidden=true;
      paint();kind.focus();board.scrollIntoView({block:'center'});
      status('原始显影尺寸 '+data.size.join(' × ')+' 像素。拖动添加'+risks[kind.value]+'区域。');
    };
  });
  $('dispatchProof').onclick=()=>run(async()=>{
    const [channel,i]=pick.value.split('-'), boxes=readBoxes();
    const data=await api('dispatchProof',{...binding,...task(),channel,index:Number(i),boxes});
    const pairImages=await Promise.all(['before','after'].map(async k=>{
      const fig=node('figure'), img=node('img');
      img.src='data:image/jpeg;base64,'+data[k];
      img.alt=k==='before'?'遮挡前的显影预览':'本渠道交付副本';
      await img.decode();
      fig.append(img,node('figcaption',img.alt));
      return fig;
    }));
    return ()=>{
      hideGuide();
      pair.replaceChildren(...pairImages);
      inspected={stamp:data.stamp,boxes};
      $('dispatchAccept').disabled=false;
      pair.scrollIntoView({block:'center'});
      status(channels[channel]+' · 共 '+Object.values(boxes).reduce((n,v)=>n+(Array.isArray(v)?v.length:0),0)+
        ' 处遮挡。请检查敏感内容是否完整覆盖。');
    };
  });
  $('dispatchAccept').onclick=()=>{
    if(!inspected)return;
    sketches.delete(pick.value);proofs[pick.value]=inspected;
    const next=[...pick.options].find(o=>!proofs[o.value]);
    if(next)pick.value=next.value;
    loadRisk();
    if(!next)status('本单各渠道已核对，生成前将重新验证。');
  };
  maskButton($('dispatchProof'));
  maskButton($('dispatchAccept'));
  $('dispatchGenerate').onclick=()=>confirmAction('确认写入本机交付副本？不发送给客户。','Generate',{...task(),checks:proofs});
  $('dispatchImpact').onclick=()=>run(async()=>{
    cancel();clearReports();
    const data=await api('dispatchImpact',{...binding,...task()});
    return ()=>showImpact(data);
  });
  $('dispatchRecord').onclick=()=>{
    const action=mode.value;
    if(action==='quarantine') {
      if(!impact?.eligible){
        $('dispatchImpact').focus();status('请先检查隔离影响，核对每个渠道的副本数量。');return;
      }
      const t=impact.total;
      return confirmAction('确认隔离 '+t.images+' 份成品、'+t.thumbs+' 张预览和 '+t.archives+' 个 ZIP？原片与外发文件不变。','Record',{
        ...task(),mode:action,impact:impact.confirmation});
    }
    const evidence=$('dispatchEvidence').value.trim();
    if(to.value&&!evidence){
      cancel();$('dispatchEvidence').focus();
      return status('请填写'+channels[to.value]+'的本次凭据编号。');
    }
    const target=to.value?' · '+channels[to.value]:'';
    confirmAction('请核实「'+mode.selectedOptions[0].textContent+'」'+target+' · '+current().order,'Record',{
      ...task(),mode:action,channels:[to.value],evidence,enabled:!current()[action]
    });
  };
  $('dispatchAudit').onclick=()=>run(async()=>{
    cancel();
    $('dispatchAuditPanel').hidden=true;
    const report=await api('dispatchAudit',{...binding,...task()});
    return ()=>{
      showAudit(report);
      download(report,'PixCull-Delivery-'+(report.batch?.slice(0,8)||'pending'));
      status((report.differences.length?'发现差异，请查看逐项核验结果。':'已核对本机记录与可用副本。')+
        (report.withdrawalDraft?' 已附撤单通知草稿，未发送。':''));
    };
  });
  desk.oncancel=e=>{if(desk.getAttribute('aria-busy')==='true')e.preventDefault();};
  desk.onclose=()=>{
    ++generation;
    clearTimeout(expiryTimer);bus?.close();bus=null;
    hideGuide();clearReports();draft={};edits=[];sketches.clear();
    stale.clear();rows=[];binding=inspected=null;proofs={};
    for(const id of ['dispatchSummary','dispatchSelection','dispatchStatus','dispatchRetention'])text(id,'');
    cancel();pair.replaceChildren();list.replaceChildren();pick.replaceChildren();
    $('dispatchEvents').replaceChildren();
    for(const x of desk.querySelectorAll('input')) {x.checked=false;x.value='';}
    for(const k of Object.keys(flags))$('dispatch-'+k).value='unknown';
  };
  return ()=>{
    if (!job || job.task || !chosen.size || chosen.size>24) throw Error('请选择 1–24 张照片。');
    ++generation;
    binding={id:job.id,revision:job.revision,itemOrder:job.itemOrder,indices:[...chosen].sort((a,b)=>a-b)};
    text('dispatchZone','以上时间按本机时区登记 · '+Intl.DateTimeFormat().resolvedOptions().timeZone);
    if(typeof BroadcastChannel==='function'){
      bus=new BroadcastChannel('pixcull-local-dispatch');
      bus.onmessage=e=>{
        if(!rows.some(row=>row.ticket===e.data?.ticket))return;
        stale.add(e.data.ticket);
        if(current()?.ticket===e.data.ticket)
          loseAccess('另一窗口更新了本单，已清除预览。请刷新授权。');
      };
    }
    text('dispatchSelection','当前选区 '+binding.indices.length+' 张 · 重新打开订单时需选择原有照片');
    desk.showModal();
    reload();
  };
})();

const openPairedTrial=(()=>{
  const desk=$('pairedDesk'),scene=$('pairedScene'), order=$('pairedOrder'),container=$('pairedScores');
  const status=s=>text('pairedStatus',s);
  const metrics={seconds:'复查用时（秒）',misses:'漏交（张）',fatigue:'疲劳（1–10）',falseRejects:'误剔（张）'};
  const units={seconds:' 秒',misses:' 张漏交',fatigue:' 级',falseRejects:' 张误剔'};
  const groups={};
  let rows=[], report, busy=false, serial=0;
  for (const arm of 'AB') {
    const block=node('fieldset',null,'pcPanel'), line=node('div',null,'pcRow');
    block.append(node('legend','任务 '+arm),line);
    const label=node('label','结果'), select=node('select');
    select.id='pair'+arm;
    for(const [value,txt] of Object.entries({'':'完成',crash:'崩溃',cancelled:'取消',timeout:'超时',incomplete:'未完成'}))
      select.add(new Option(txt,value));
    label.append(select);line.append(label);
    const fields={};
    for (const [key,title] of Object.entries(metrics)) {
      const cell=node('label',title), input=node('input');
      input.type='number';input.id='pair'+arm+'-'+key;
      input.min=key==='seconds'?'0.01':key==='fatigue'?'1':'0';
      if (key==='falseRejects') {
        input.placeholder='未测留空';
        input.setAttribute('aria-describedby','pairedMiscount');
      }
      if (key==='misses'||key==='falseRejects') input.max='100000';
      input.step=key==='seconds'?'0.01':'1';
      if (key==='fatigue') input.max='10';
      fields[key]=input;
      cell.append(input);line.append(cell);
    }
    select.onchange=()=>Object.values(fields).forEach(field=>field.disabled=!!select.value||busy);
    groups[arm]={block,select,fields};
  }
  order.onchange=()=>container.replaceChildren(...[...order.value].map(key=>groups[key].block));
  function clearInput() {
    $('pairedFile').value='';
    $('pairedFile').dispatchEvent(new Event('pcfileclear'));
  }
  function clean() {
    for(const group of Object.values(groups)){
      group.select.value='';
      group.select.onchange();
      Object.values(group.fields).forEach(field=>field.value='');
    }
    clearInput();
    nextPair();
  }
  function nextPair(){
    const taken=new Set(rows.filter(r=>r.scene===scene.value).map(r=>r.pair));
    let next=1;
    while(taken.has(next))++next;
    $('pairedNumber').value=next;
    const counts=report?.scenes[scene.value].orders;
    const balance=(counts?.AB.attempts||0)-(counts?.BA.attempts||0);
    order.value=balance>0?'BA':balance<0?'AB':(crypto.getRandomValues(new Uint8Array(1))[0]&1?'AB':'BA');
    order.onchange();
  }
  const hasDraft=()=>Object.values(groups).some(g=>
    g.select.value||Object.values(g.fields).some(f=>f.value || f.validity.badInput));
  scene.onchange=()=>{
    if(!hasDraft())nextPair();
    else status('题材已切换。保留未登记的数值，请确认编号和顺序。');
  };
  function paint() {
    const list=$('pairedResult');
    list.replaceChildren();
    for (const opt of scene.options) {
      const result=report?.scenes[opt.value];
      if (!result?.attempts) continue;
      const box=node('section',null,'pcPanel');
      box.append(node('strong',opt.text+' · 有效 '+result.count+' / '+result.attempts+' 组 · 失败 '+result.failures.length+' 次'));
      box.append(node('p','下方为 B 减 A 的中位差。正值表示 B 用时更长、漏交或误剔更多，或更疲劳。'));
      const signed=x=>x==null?'暂无':x>0?'+'+x:String(x);
      const metricLabel={seconds:'用时',misses:'漏交',falseRejects:'误剔',fatigue:'疲劳'};
      const totals=node('div',null,'pairTotals');
      for (const [k,x] of Object.entries(result.differences)){
        const cell=node('div');
        const scope=k==='falseRejects' && result.falseRejectPairs<result.count
          ? ' · '+result.falseRejectPairs+' 组' : '';
        cell.append(node('small',metrics[k]+scope),node('strong',signed(x.median)));
        const spread=result.middle50[k];
        if(spread)cell.append(node('small','P25–P75　'+spread.map(signed).join(' 至 ')));
        if(x.interval95)cell.append(node('small','95% 区间 '+x.interval95.map(signed).join(' 至 ')));
        const counts=result.directions[k];
        if(result.count && counts){
          const line=node('small',null,'pairDirections');
          for(const [caption,key] of [['A 较低','lowerA'],['持平','equal'],['B 较低','lowerB']]){
            const value=node('span',caption+' ');
            value.append(node('b',String(counts[key])));
            line.append(value);
          }
          cell.append(line);
        }
        totals.append(cell);
      }
      box.append(totals);
      if(result.count)box.append(node('small','逐对比较仅统计两侧均有记录的组数。较低指该项数值较小，不能据此判定整体领先。'));
      if(result.count)box.append(node('small','记录误剔 '+result.falseRejectPairs+' / '+result.count+' 组'+
        (result.falseRejectPairs<result.count?' · 缺失不补零，不估算误剔区间。':'')));
      for(const [key,group] of Object.entries(result.orders)){
        const line=node('div',null,'pairOrder');
        line.append(node('strong',(key==='AB'?'先 A 后 B':'先 B 后 A')+'　'+group.count+' / '+group.attempts+' 组有效'));
        if(group.count)line.append(node('small',Object.entries(group.median)
          .filter(([,x])=>x!=null).map(([name,x])=>metricLabel[name]+' '+signed(x)+(name==='fatigue'?' 级':name==='seconds'?' 秒':' 张')+
            (name==='falseRejects'&&group.falseRejectPairs<group.count?'（'+group.falseRejectPairs+' 组）':'')).join(' · ')));
        box.append(line);
      }
      if(result.intervalStatus!=='available')box.append(node('p',result.intervalStatus==='tooFew'?
        '有效配对不足 6 组，暂不估算区间。':'有效配对的两种顺序数量不同，暂不估算区间。'));
      if(result.oppositeDirections.length)box.append(node('p',
        result.oppositeDirections.map(k=>metrics[k]).join('、')+'在两种顺序下方向相反，请分别复查。','pairWarning'));
      function examples(items, title, style, describe) {
        if (!items?.length) return;
        const log = node('details',null,style);
        const summary = node('summary',title);
        log.append(summary);
        let start = 0;
        const more = button('继续查看',()=>draw(true));
        function draw(move) {
          more.remove();
          const slice = items.slice(start,start+12);
          const batch = document.createDocumentFragment();
          for (const item of slice) {
            const row = node('p',describe(item));
            row.tabIndex = -1;
            batch.append(row);
          }
          const first = batch.firstChild;
          start += slice.length;
          log.append(batch);
          if (start < items.length) {
            more.textContent = '继续查看 · 还剩 ' + (items.length - start) + ' 条';
            log.append(more);
          }
          if (move) first?.focus();
        }
        log.ontoggle = () => {
          if (!log.open) {
            start = 0;
            log.replaceChildren(summary);
          } else if (!start) draw(false);
        };
        box.append(log);
      }
      if(result.failures.length){
        const {onlyA,onlyB,neither}=result.incomplete;
        box.append(node('p','未纳入配对统计 · 仅 A 完成 '+onlyA+' 组 · 仅 B 完成 '+onlyB+
          ' 组 · 两侧均未完成 '+neither+' 组。请一并核对失败原因。','pairWarning'));
        const orders=new Map(result.pairs);
        const reasons={crash:'崩溃',cancelled:'取消',timeout:'超时',incomplete:'未完成'};
        examples(result.failures,'查看失败记录 · '+result.failures.length+' 次','pairFailures',
          item=>'第 '+item.pair+' 组 · '+orders.get(item.pair)+' · 任务 '+item.arm+' · '+reasons[item.reason]);
      }
      const timeSaved = item => '第 '+item.pair+' 组 · '+item.order+' · '+item.faster+' 少用 '+
        (item.secondsSaved || '不到 0.0001')+' 秒';
      examples(result.tradeoffs,'用时更短但漏交或误剔增加 · '+result.tradeoffs.length+' 组',
        'pairTradeoffs',item=>timeSaved(item)+'，多出 '+
          Object.entries(item.extra).map(([key,value])=>value+units[key]).join('、'));
      const effort = result.fatigueTradeoffs || [];
      if (effort.length) {
        const second = effort.filter(item=>item.order[1]===item.faster).length;
        examples(effort,'用时更短但更疲劳 · '+effort.length+' 组','pairEffort',
          item=>timeSaved(item)+'，疲劳增加 '+item.extra.fatigue+' 级 · '+
            (item.order[1]===item.faster?'第二次操作':'第一次操作'));
        box.append(node('small','其中 '+second+' 组出现在第二次操作。请结合顺序复查，同一组也可能出现漏交或误剔。'));
      }
      list.append(box);
    }
    for (const id of ['pairedDownload','pairedExport','pairedUndo']) $(id).disabled=!rows.length;
  }
  async function submit(proposed, mode='add', importJson) {
    if(busy)return;
    const keep=mode!=='add' && hasDraft();
    const turn=++serial;
    busy=true;
    const enabled=[...desk.querySelectorAll('button,input,select')].filter(x=>!x.disabled && !x.closest('#studyDesk'));
    enabled.forEach(x=>x.disabled=true);
    try {
      const result=await api('pairedTrial',{pairs:proposed,importJson});
      if(turn!==serial)return;
      report=mode==='import'?result.report:result;
      rows=mode==='import'?result.pairs:proposed;
      const duplicate=keep && rows.some(r=>r.scene===scene.value && r.pair===$('pairedNumber').valueAsNumber);
      status('已登记 '+rows.length+' 组。'+(keep?'已保留未登记的草稿。':'')+
        (duplicate?'当前编号已占用，请为草稿更换编号。':'')+'关闭前请保存匿名记录。');
    } catch(error) {if(turn===serial)status(error.message);return;}
    finally {busy=false;enabled.forEach(x=>x.disabled=false);}
    paint();
    if(!keep)clean();
  }
  $('pairedAdd').onclick=()=>{
    const row={scene:scene.value,pair:$('pairedNumber').valueAsNumber,order:order.value};
    for (const [arm,g] of Object.entries(groups)){
      const error=g.fields.falseRejects;
      if(!g.select.value && !error.validity.valid){
        status('任务 '+arm+' 的误剔请填 0–100000 的整数，未测时留空。');
        error.focus();
        return;
      }
      row[arm]=g.select.value?{failure:g.select.value}:Object.fromEntries(Object.entries(g.fields)
        .filter(([k,f])=>k!=='falseRejects'||f.value!=='').map(([k,f])=>[k,f.valueAsNumber]));
    }
    return submit([...rows,row]);
  };
  $('pairedUndo').onclick=()=>submit(rows.slice(0,-1),'undo');
  $('pairedDownload').onclick=()=>download(rows,'PixCull-Pairs');
  $('pairedExport').onclick=()=>download(report,'PixCull-Trial');
  $('pairedFile').onchange=async()=>{
    const file=$('pairedFile').files[0], turn=++serial;
    if(!file)return;
    try{
      if(file.size>512*1024)throw Error();
      const raw=new TextDecoder('utf-8',{fatal:true}).decode(await file.arrayBuffer());
      if(desk.open&&turn===serial)await submit(rows,'import',raw);
    }catch{if(desk.open&&turn===serial)status('请使用本页保存的匿名记录，最多 512 KiB。');}
    finally{if(turn===serial||$('pairedFile').files[0]===file)clearInput();}
  };
  desk.oncancel=e=>{if(busy)e.preventDefault();};
  desk.onclose=()=>{++serial;rows=[];report=null;paint();clean();status('');};
  return ()=>{clean();paint();desk.showModal();};
})();

// The seven-point CSV and the ten-point task logger are separate instruments.
(function crossover() {
  const desk = $('studyDesk'), file = $('studyFile'), scale = $('studyScale');
  const size = $('studySize'), run = $('studyRun'), group = $('studyGroup');
  const names = {portrait:'人像',landscape:'风光',product:'静物',macro:'微距',
    architecture:'建筑',wedding:'婚礼',sport:'赛事'};
  const metrics = {wrongRejectRate:'误淘汰率',missRate:'漏交率',seconds:'耗时',fatigue:'疲劳'};
  for (const [key, name] of Object.entries(names)) $('studyGenre').add(new Option(name,key));
  let epoch = 0, data = null;
  function invalidate() {
    ++epoch;
    data = null;
    $('studySave').disabled = true;
    $('studyView').hidden = true;
    group.replaceChildren();
    $('studyMetrics').replaceChildren();
    text('studyCount','');
    text('studyPairStage','');
    text('studyNext','');
    $('studyProgress').value = 0;
    text('studyStatus','');
    run.disabled = !(file.files.length && scale.checked && size.value && size.validity.valid);
  }
  function reset() {
    file.value = size.value = '';
    file.dispatchEvent(new Event('pcfileclear'));
    scale.checked = false;
    invalidate();
  }
  $('pairedDesk').addEventListener('close', () => { desk.open = false; reset(); });
  $('studyClear').onclick = () => { reset(); size.focus(); };
  file.onchange = () => { scale.checked = false; invalidate(); };
  size.oninput = scale.onchange = invalidate;
  $('studyBlank').onclick = () => {
    if (!size.value || !size.validity.valid) {
      text('studyStatus', '请先确定每题材 2 至 200 位参与者，人数为偶数。');
      size.focus();
      return;
    }
    const n = size.valueAsNumber;
    const arms = Array.from({length:n}, (_,i) => i < n/2 ? 'AB' : 'BA');
    for (let i = n-1; i > 0; i--) {
      const j = Math.floor(Math.random()*(i+1));
      [arms[i], arms[j]] = [arms[j], arms[i]];
    }
    const rows = ['genre,person,order,arm,scenes,wrong_rejects,promises,missed,seconds,fatigue,consent'];
    for (const order of arms) for (const arm of order)
      rows.push([$('studyGenre').value, '', order, arm, '', '', '', '', '', '', ''].join(','));
    const a=node('a');
    a.download='PixCull-Crossover-7-'+$('studyGenre').value+'.csv';
    a.href=URL.createObjectURL(new Blob(['\ufeff'+rows.join('\r\n')+'\r\n'], {type:'text/csv;charset=utf-8'}));
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 5000);
  };
  function draw() {
    const row = data?.byGenre[group.value];
    if (!row) return;
    const missing = Math.max(0, data.plannedPerGenre - row.complete);
    text('studyCount', '完整 ' + row.complete + ' 对 · 未配齐 ' + row.incomplete +
      ' · AB ' + row.AB + ' / BA ' + row.BA +
      (missing ? ' · 距计划还差 ' + missing + ' 人' : '') +
      (row.AB !== row.BA ? ' · 顺序不平衡' : ''));
    const plan = data.plannedPerGenre;
    const progress = $('studyProgress');
    progress.max = plan;
    progress.value = Math.min(row.complete, plan);
    const check = [];
    if (row.incomplete)
      check.push('待补记录　A ' + row.missingArm.A + ' 份，B ' + row.missingArm.B + ' 份');
    if (row.openSlots.AB || row.openSlots.BA)
      check.push('计划空位　AB ' + row.openSlots.AB + ' 人，BA ' + row.openSlots.BA + ' 人');
    if (row.overPlan) check.push('有顺序组已超出计划，请复核原始分配');
    const reversal = Object.values(row.metrics).some(metric => metric.directionReversed);
    if (reversal) check.push('两种顺序方向相反，请分别查看下方指标');
    text('studyPairStage', check.length ? '配对进度 · ' + row.complete + ' / ' + plan + ' 人'
      : '已配齐 · ' + row.complete + ' 人');
    text('studyNext', check.join('。') || '两种顺序人数相同。请结合反例和区间解读结果。');
    const cards = $('studyMetrics');
    cards.replaceChildren();
    for (const [k, obj] of Object.entries(row.metrics)) {
      const card = node('section', null, 'pcPanel');
      const format = (v, delta = false) => k.endsWith('Rate')
        ? (100*v).toFixed(1) + (delta ? ' 个百分点' : '%')
        : Number(v.toFixed(2)) + (k === 'seconds' ? ' 秒' : ' 分');
      const interval = obj.interval95;
      card.append(node('strong', metrics[k]),
        ...['A','B'].map(a => node('span', a + '　中位 ' + format(obj[a].p50) + ' · P95 ' + format(obj[a].p95))),
        node('span', '配对中位差 ' + format(obj.medianBminusA, true)),
        node('small', interval ? '95% 区间 ' + interval.map(v => format(v,true)).join(' 至 ') : '区间暂不估算'),
        node('small', 'B 较差 ' + obj.worseB + ' 对' +
          (obj.worseB ? ' · 最大退步 ' + format(obj.worstBminusA,true) : '')));
      if (obj.byOrder) {
        card.append(node('small', '按顺序看配对中位差 · AB ' + format(obj.byOrder.AB, true)
          + ' / BA ' + format(obj.byOrder.BA, true)));
        if (obj.directionReversed) card.append(node('strong', '两种顺序结果相反，需分开复核。'));
      }
      cards.append(card);
    }
  }
  group.onchange = draw;
  $('studySave').onclick = () => { if (data) download(data,'PixCull-Crossover-7'); };
  run.onclick = async () => {
    if (run.disabled) return;
    invalidate();
    const turn = epoch, input = file.files[0], minimum = size.valueAsNumber;
    const active = () => turn === epoch && $('pairedDesk').open && file.files[0] === input;
    run.disabled = true;
    text('studyStatus', '正在核对同意、撤回和配对顺序…');
    try {
      if (!input.size || input.size > 512000) throw Error('请选择 512 KB 以内的非空 CSV。');
      let csv;
      try { csv = new TextDecoder('utf-8',{fatal:true}).decode(await input.arrayBuffer()); }
      catch { throw Error('无法读取，请使用 UTF-8 格式的 CSV。'); }
      if (!active()) return;
      const report = await api('reviewCrossover',{csv, minimum, scale:'crossover-7'});
      if (!active()) return;
      data = report;
      for (const key of Object.keys(data.byGenre)) group.add(new Option(names[key], key));
      text('studyStatus', '已复核 ' + group.length + ' 个题材 · 跨题材撤回 ' + data.withdrawn + ' 人');
      $('studySave').disabled = false;
      $('studyView').hidden = !group.length;
      if (group.length) { draw(); group.focus(); }
      else text('studyStatus', '全部记录已撤回，没有可统计的配对。');
    } catch (err) {
      if (active()) text('studyStatus', err.message);
    } finally {
      if (active()) run.disabled = false;
    }
  };
})();
