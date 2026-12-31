// Proofs stay local. Only normalized points and numeric slots enter the review file.
const openColorDesk = (() => {
  const desk = $('colorDesk'), canvas = $('colorPhoto'), select = $('colorPick');
  const fields={role:'colorSource',use:'colorUse',camera:'colorCamera',segment:'colorSegment',
    subject:'colorSubject',covered:'colorOcclusion',area:'colorArea',width:'colorWidth'};
  const sourceNames={raw:'RAW',source:'原片',proxy:'代理',output:'成品'};
  const useNames={check:'仅检查',grey:'灰卡',face:'面部',intent:'保留意图色'};
  const profileTypes={container:'容器',current:'当前',capture:'拍摄时',sensor:'传感器主图'};
  const empty={unknown:'未知 · 未确认嵌入 ICC',invalid:'ICC 无法解析',incompatible:'ICC 不兼容'};
  const why={container:'未识别此 RAW 容器的原始配置',previewOnly:'仅预览带配置，原始配置未知',
    structure:'目录异常或过多，未采用配置',conflict:'同类配置冲突，需人工核对',rawOnly:'RAW 仅核对配置，请用已显影照片校样',
    absent:'未找到嵌入配置',invalid:'嵌入配置损坏',mode:'像素模式与 RGB 校样不相容',
    dimensions:'图像过大，未生成校样',transform:'无法建立色彩转换'};
  const issues={edge:'取样框超出画面',clip:'取样区域有通道截断',unavailable:'取样不可用',body:'未指定机身',
    covered:'取样有遮挡',range:'灰卡过亮或过暗',uneven:'取样色偏或区域反差过大',
    subject:'未指定人物',prior:'上一帧没有面部取样',scene:'已换拍摄段',person:'人物不同',
    region:'取样部位或范围不同',priorBlocked:'上一帧取样不可用'};
  const cuts={limit:'超过 8 台机身',noBody:'无可靠机身编号',noTime:'无原始拍摄时间',start:'新段起点',
    zone:'时区信息不一致',reverse:'拍摄时间倒退',gap:'超过设定间隔'};
  const views=['screen','simulation','overlay','drift'];
  const layers=[...$('colorModes').querySelectorAll('button')];
  const status=s=>text('colorStatus',s);
  const current=()=>samples[ids.indexOf(frame)];
  const raw=()=>/\.(cr2|cr3|nef|arw|raf|dng|orf|rw2)$/i.test(job.rows[frame].name);
  const percent=p=>Math.round(p*1000)/10+'%';
  const pointText=pt=>pt.map(percent).join(' / ');
  let ids,samples,frame,session,proof,image,bound,sampleImage,proposal,request,delay,log=[];
  let ticket=0,mode='screen',activeViews={},appliedStamp=null;
  function cancel() {
    ++ticket;
    clearTimeout(delay);
    request?.abort();
    request=null;
    $('colorRun').disabled=false;
    $('colorSave').disabled=!proof;
    $('colorPropose').disabled=false;
    $('colorAccept').disabled=!proposal;
  }
  function launch() {
    cancel();
    const t=ticket,jobAt=session,revision=job.revision;
    request=new AbortController();
    return {signal:request.signal,live:()=>desk.open && job===jobAt && session===jobAt &&
      job.revision===revision && t===ticket};
  }
  function remember() {
    if (log.length===80) log.shift();
    log.push({frame,values:samples.map(r=>({...r,point:r.point.slice()})),stamp:appliedStamp});
    $('colorUndo').disabled=false;
  }
  function coverage() {
    const {mask,covered}=current();
    const n=mask.toString(2).split('1').length-1;
    text('colorCoverage',n+' / 9 格 · '+Math.max(covered||0,Math.round(n*1000/9)/10)+'%');
    $('colorResetMask').disabled=!mask;
    for (const [i,b] of [...$('colorMask').children].entries()) press(b,mask&(1<<i));
  }
  function draw() {
    if (!image) return;
    const w=canvas.width=image.naturalWidth,h=canvas.height=image.naturalHeight;
    const ctx=canvas.getContext('2d'),s=current();
    ctx.drawImage(image,0,0);
    const x=Math.round(s.point[0]*(w-1)),y=Math.round(s.point[1]*(h-1));
    const radius=Math.max(2,Math.round(Math.min(w,h)*s.width/200));
    const left=x-radius,top=y-radius,side=2*radius+1;
    if (sampleImage && $('colorBlock').open && !$('colorCover').hidden) {
      for (const [n,b] of [...$('colorMask').children].entries()) {
        const tile=b.firstChild.getContext('2d');
        tile.clearRect(0,0,72,72);
        tile.imageSmoothingEnabled=false;
        tile.drawImage(sampleImage,left+(n%3)*side/3,top+Math.floor(n/3)*side/3,side/3,side/3,0,0,72,72);
      }
    }
    if (!['face','grey'].includes(s.use) && document.activeElement!==canvas) return;
    for (const [width,color] of [[3,'#141414'],[1.5,'#f7fffc']]) {
      ctx.lineWidth=width;ctx.strokeStyle=color;ctx.strokeRect(left,top,side,side);
    }
  }
  function clearImage() {
    image=bound=sampleImage=null;
    canvas.width=canvas.height=0;
    for (const cell of $('colorMask').querySelectorAll('canvas')) cell.getContext('2d').clearRect(0,0,72,72);
  }
  function preview(src) {
    clearImage();
    const ready=bound=new Image(),id=frame,start=session;
    const valid=()=>desk.open && frame===id && session===start && bound===ready;
    // Warning layers must never tint the occlusion sample.
    const separate=activeViews[mode]!==activeViews.screen && activeViews.screen;
    if (separate) {
      const clean=new Image();
      clean.onload=()=>{if (valid()) {sampleImage=clean;draw();}};
      clean.src='data:image/png;base64,'+separate;
    }
    ready.onload=()=>{
      if (!valid()) return;
      image=ready;
      if (!separate) sampleImage=ready;
      draw();
    };
    ready.onerror=()=>{ if (valid()) status('预览暂不可用，请检查原片。'); };
    ready.src=src || '/studio/inspection/'+session.id+'/'+id;
  }
  function choose(key) {
    mode=activeViews[key]?key:'screen';
    for (const b of layers) {
      b.disabled=!activeViews[b.dataset.color] && b.dataset.color!=='screen';
      press(b,b.dataset.color===mode);
    }
    const row=proof?.rows.find(r=>r.i===frame);
    const legends={
      screen:activeViews.screen?'按嵌入配置显示为 sRGB。':'仅供定位，未进行目标转换。',
      simulation:'目标设备的 sRGB 模拟。实际显示仍受屏幕色域限制。',
      overlay:'粉色标记 ICC 色域警告区域 · '+row?.gamut+'%',
      drift:'琥珀色标记往返后通道偏差超过 5 级的区域 · '+row?.risk+'%'};
    text('colorLegend',legends[mode]);
    preview(activeViews[mode]?'data:image/png;base64,'+activeViews[mode]:null);
  }
  for (const b of layers) b.onclick=()=>choose(b.dataset.color);
  let softTicket = 0;
  const iccInput = $('softICC');
  function clearProof() {
    ++softTicket;
    $('softImages').replaceChildren();
    const candidate = iccInput.files[0];
    $('softRun').disabled=!candidate || candidate.size>4194304 || !candidate.size;
    text('softStatus',!candidate ? '尚无打印配置，无法打样。' :
      $('softRun').disabled ? '请选择大小在 4 MiB 以内的非空 ICC。' : '请确认所选相纸与打印机。');
  }
  iccInput.onchange=clearProof;
  $('softRun').onclick=async()=>{
    const file=iccInput.files[0];
    if (!file || file.size>4194304 || !file.size) return clearProof();
    clearProof();
    const token=softTicket, valid=()=>token===softTicket && desk.open && job===session;
    $('softRun').disabled=true;
    text('softStatus','正在生成相纸与网络对照…');
    try {
      const paper=await new Promise((resolve,reject)=>{
        const reader=new FileReader();
        reader.onerror=()=>reject(Error('打印配置读取失败，请重新选择。'));
        reader.onload=()=>resolve(reader.result.split(',')[1]);
        reader.readAsDataURL(file);
      });
      if (!valid()) return;
      const result=await api('softProof',{indices:[frame],paper});
      if (!valid()) return;
      const views=await Promise.all([['web','网络 · sRGB'],['print','打印模拟 · '+result.paper.name]].map(
        async ([key,title])=>{
          const card=node('figure'), img=new Image();
          img.src='data:image/png;base64,'+result[key];img.alt=title;
          await img.decode();
          card.append(img,node('figcaption',title));
          return card;
        }));
      if (!valid()) return;
      $('softImages').replaceChildren(...views);
      text('softStatus','已生成预览 · 模拟纸白，请用实物复核。');
    } catch (e) {
      if (valid()) text('softStatus',e.message||'校样失败，请检查文件。');
    } finally { if (valid()) $('softRun').disabled=false; }
  };
  function clearProposal(message='') {
    proposal=null;
    $('colorGroups').replaceChildren();
    $('colorGroups').removeAttribute('tabindex');
    $('colorAccept').disabled=true;
    text('colorProposal',message);
  }
  function switches() {
    const s=current();
    $('colorPerson').hidden=s.use!=='face';
    $('colorCover').hidden=!['face','grey'].includes(s.use);
    $('colorSource').disabled=raw();
    if (raw()) $('colorSource').value='raw';
    $('colorPrev').disabled=frame===ids[0];
    $('colorNext').disabled=frame===ids.at(-1);
    text('colorPosition',(ids.indexOf(frame)+1)+' / '+ids.length);
    coverage();
  }
  function fill() {
    select.value=frame;
    for (const [k,id] of Object.entries(fields)) $(id).value=current()[k];
    switches();
  }
  function plain() {
    text('colorDetail','当前帧 · '+job.rows[frame].name);
    text('colorDevice','预览仅作提示。未确认嵌入 ICC 时不模拟，不代表显示器已校准。');
    $('colorEvidence').replaceChildren();
  }
  function dirty(refresh=false) {
    clearProof();clearProposal();
    const hadViews=!!proof||!!request;
    proof=null;
    cancel();
    activeViews={};
    $('colorReport').replaceChildren();
    plain();
    status('已选 '+ids.length+' 张 · 请检查选区，原片与配方不会改变。');
    if (refresh || hadViews || !image) choose('screen');
    else draw();
  }
  function move(n) {
    if (!ids.includes(n)) return;
    frame=n;
    fill();
    if (!proof) return dirty(true);
    clearProof();clearProposal();cancel();clearImage();plain();
    activeViews={};
    for (const b of layers) b.disabled=true;
    for (const card of $('colorReport').children)
      card.setAttribute('aria-current',String(Number(card.dataset.frame)===n));
    status('正在读取第 '+(frame+1)+' 帧…');
    $('colorSave').disabled=$('colorPropose').disabled=true;
    delay=setTimeout(()=>check('colorView'),100);
  }
  select.onchange=()=>move(Number(select.value));
  $('colorPrev').onclick=()=>move(ids[ids.indexOf(frame)-1]);
  $('colorNext').onclick=()=>move(ids[ids.indexOf(frame)+1]);
  $('colorUndo').onclick=()=>{
    const change=log.pop();
    if (!change) return;
    frame=change.frame;samples=change.values;appliedStamp=change.stamp;
    $('colorUndo').disabled=!log.length;
    fill();dirty(true);status('已撤销上一步。重新检查可更新校样记录。');
  };
  function mark(mask) {
    remember();current().mask=mask;
    coverage();dirty();
  }
  for (let i=0;i<9;i++) {
    const control=button('',()=>mark(current().mask^(1<<i)));
    control.setAttribute('aria-label','第 '+(Math.floor(i/3)+1)+' 行第 '+(i%3+1)+' 列有遮挡');
    const cell=node('canvas');
    cell.width=cell.height=72;
    control.append(cell);
    $('colorMask').append(control);
  }
  $('colorBlock').ontoggle=draw;
  $('colorResetMask').onclick=()=>mark(0);
  function setPoint(point) {
    if (!image) return;
    remember();
    current().point=point.map(v=>Math.max(0,Math.min(1,v)));
    current().mask=0;
    coverage();dirty();
    status('取样位置 '+pointText(current().point)+' · 请重新检查遮挡与颜色。');
  }
  canvas.onfocus=canvas.onblur=draw;
  canvas.onclick=e=>{
    const box=canvas.getBoundingClientRect();
    if (box.width && box.height) setPoint([(e.clientX-box.left)/box.width,(e.clientY-box.top)/box.height]);
  };
  canvas.onkeydown=e=>{
    const step={ArrowLeft:[-1,0],ArrowRight:[1,0],ArrowUp:[0,-1],ArrowDown:[0,1]}[e.key];
    if (!step) return;
    e.preventDefault();e.stopPropagation();
    setPoint(current().point.map((x,n)=>x+step[n]*(e.shiftKey?0.1:0.01)));
  };
  for (const [k,id] of Object.entries(fields)) {
    const control=$(id);
    control.oninput=()=>{
      remember();
      current()[k]=k==='width'?+control.value:control.type==='number'?control.valueAsNumber:control.value;
      if (k==='use') {
        if (control.value!=='face') current().subject=0;
        current().covered=0;
        $('colorSubject').value=current().subject;
        $('colorOcclusion').value=0;
      }
      if (['use','area','width','subject'].includes(k)) current().mask=0;
      switches();dirty();
    };
  }
  $('colorDest').onchange=()=>dirty();
  $('colorGap').oninput=()=>clearProposal();
  $('colorPropose').onclick=async()=>{
    const minutes=$('colorGap').valueAsNumber;
    if (!$('colorGap').checkValidity() || !Number.isInteger(minutes))
      return clearProposal('分段间隔应为 1 至 180 分钟。');
    clearProposal('正在读取原始拍摄信息…');
    const {live,signal}=launch();
    $('colorPropose').disabled=true;
    try {
      const result=await api('colorSuggest',{indices:ids,minutes},signal);
      if (!live()) return;
      if (minutes!==$('colorGap').valueAsNumber) return clearProposal('间隔已变化，请重新预览。');
      const list=$('colorGroups');
      for (const row of result.groups) {
        list.append(node('div','帧 '+(row.i+1)+' · '+(row.camera?'机身 '+row.camera:'未知机身')+
          ' · 段 '+row.segment+(row.reason?' · '+cuts[row.reason]:'')+(row.clock==='local'?' · 本机时钟':'')));
      }
      if (list.scrollHeight>list.clientHeight) list.tabIndex=0;
      const known=result.groups.filter(r=>r.camera && r.clock);
      const count=new Set(known.map(r=>r.camera)).size;
      proposal=known.length?result:null;
      $('colorAccept').disabled=!proposal;
      text('colorProposal',proposal?'识别 '+count+' 台机身。采用后替换选区内全部机身编号和段号，可撤销。':
        '缺少可配对的机身和拍摄时间，请手动编号。');
    } catch(err) {if (live()) clearProposal(err.message);}
    finally {if (live()) {request=null;$('colorPropose').disabled=false;}}
  };
  $('colorAccept').onclick=async()=>{
    if (!proposal) return;
    const draft=proposal;
    const {live,signal}=launch();
    $('colorAccept').disabled=true;
    try {
      await api('sceneVerify',{indices:ids,stamp:draft.stamp},signal);
      if (!live()) return;
      request=null;
      if (draft!==proposal) return;
      if (draft.minutes!==$('colorGap').valueAsNumber) return clearProposal('间隔已变化，请重新预览。');
      remember();
      draft.groups.forEach(({camera,segment},i)=>Object.assign(samples[i],{camera,segment}));
      appliedStamp=draft.stamp;
      fill();dirty();
      text('colorProposal','已采用分段。请核实切场位置，必要时手动调整。');
    } catch(err) {
      if (live()) {dirty(true);clearProposal(err.message);}
    }
  };
  function identify(row) {
    return '帧 '+(row.i+1)+' · '+sourceNames[row.role]+' · '+(empty[row.state]||row.name);
  }
  function sampleText(row) {
    const s=row.spec;
    return '取样中心 '+pointText(s.point)+' · 短边 '+s.width+'% · 遮挡 '+row.coverage+'%'+
      (s.mask?'（含格子标记）':'（手填）');
  }
  function profileText(row) {
    return row.role==='raw'?'RAW 容器 · 按文件识别':
      (row.container||'图片')+' · 文件用途由本次选区指定';
  }
  function greyText(row) {
    if (row.greyIssue) return '灰卡不可用 · '+issues[row.greyIssue];
    return row.reference==null?'无灰卡参考':'灰卡帧 '+(row.reference+1);
  }
  const faceText=row=>row.faceDelta?
    (row.faceDelta.flag?'跳变待复核':'相邻帧差值')+' · RGB '+row.faceDelta.rgb.join(' / '):
    '未比较 · '+(issues[row.faceIssue]||'缺少相邻取样');
  function showSample(row) {
    const block=$('colorEvidence'),s=row.spec;
    block.replaceChildren();
    if (row.reason) block.append(node('span',why[row.reason]));
    if (row.gamut!=null) block.append(node('span','色域警告 '+row.gamut+'% · 往返偏差 '+row.risk+
      '% · '+row.previewSize.join(' × ')+' 像素'));
    if (['face','grey'].includes(s.use)) block.append(node('span',sampleText(row)));
    if (row.grey) block.append(node('small',greyText(row)+' · 线性 sRGB 相对增益 '+
      row.grey.relative.join(' / ')+'，仅供对照，不作为相机参数。'));
    if (row.greyIssue) block.append(node('small',greyText(row)));
    if (s.use==='face') {
      block.append(node('strong',faceText(row)));
      if (row.facePair?.differentBody) block.append(node('small','两帧来自不同机身，需同时核对灯光与显影。'));
    }
    if (!row.sample || !['face','grey'].includes(s.use)) return;
    const pair=node('div',null,'colorPair');
    const swatch=(n,sample)=>{
      const cell=node('div');
      const patch=node('span',null,'colorSwatch');
      patch.style.backgroundColor='rgb('+sample.rgb.join(',')+')';
      cell.append(node('span','帧 '+(n+1)),patch,node('small','sRGB '+sample.rgb.join(' / ')));
      pair.append(cell);
    };
    if (row.facePair) swatch(row.faceDelta.from,row.facePair.previous);
    swatch(row.i,row.sample);
    block.append(pair);
  }
  function drawReport(report) {
    const cards=[];
    for (const row of report.rows) {
      const line=node('article');
      line.dataset.frame=row.i;
      line.setAttribute('aria-current',String(row.i===frame));
      const title=button(identify(row),()=>{
        if (frame!==row.i) move(row.i);
        $('colorModes').scrollIntoView({block:'start'});
        canvas.focus({preventScroll:true});
      });
      const s=row.spec;
      line.append(title,node('small',profileText(row)));
      for (const tag of row.profiles||[]) line.append(node('small',tag.directory+' · '+profileTypes[tag.kind]+
        ' ICC '+tag.tag+' · '+(empty[tag.state]||tag.name)));
      if (row.sha256) line.append(node('small','ICC 摘要 '+row.sha256.slice(0,12)));
      line.append(node('span',row.gamut==null?(why[row.reason]||'未估算色域风险'):
        '色域警告 '+row.gamut+'% · 往返偏差 '+row.risk+'%'));
      line.append(node('small','段 '+s.segment+' · '+(s.camera?'机身 '+s.camera:'未知机身')+
        ' · '+useNames[s.use]+' · '+greyText(row)));
      if (['face','grey'].includes(s.use)) line.append(node('small',sampleText(row)));
      if (s.use==='face') {
        const area=$('colorArea').querySelector('[value="'+s.area+'"]').textContent;
        line.append(node('small','人物 '+s.subject+' · '+area+' · '+faceText(row)));
      }
      cards.push(line);
    }
    $('colorReport').replaceChildren(...cards);
  }
  function showProof(result,full) {
    const page=result.rows.find(r=>r.i===frame);
    activeViews={};
    for (const k of views) {
      if (page[k]) activeViews[k]=page[k];
      delete page[k];
    }
    for (const k of page.sameAsScreen||[]) if (views.includes(k)) activeViews[k]=activeViews.screen;
    delete page.sameAsScreen;
    if (full) proof=result;
    const row=proof.rows.find(r=>r.i===frame);
    const d=proof.device;
    text('colorDevice','目标 '+d.name+' · '+(d.source==='builtin'?'内置配置':'系统配置')+
      ' · 相对比色。未测量设备校准状态。');
    text('colorDetail',identify(row));
    showSample(row);
    if (result===proof) drawReport(proof);
    choose(mode);
    status('已检查 '+ids.length+' 张 · '+proof.rows.filter(r=>r.gamut==null).length+' 张未估算。');
  }
  async function check(action) {
    const full=action==='colorProof',save=action==='colorVerify';
    if (!full && !proof) return;
    const previous=proof;
    clearProposal();
    const {live,signal}=launch();
    $('colorRun').disabled=$('colorSave').disabled=$('colorPropose').disabled=true;
    status(save?'正在复核记录…':full?'正在核对原片与嵌入配置…':'正在读取第 '+(frame+1)+' 帧…');
    const reminder=setTimeout(()=>{
      if (!live() || signal.aborted) return;
      const step=save?'仍在复核记录':full?'仍在校样 '+ids.length+' 张照片':'仍在读取第 '+(frame+1)+' 帧';
      status(step+' · 按 Esc 可关闭面板，关闭后不保留本次取样。');
    },2400);
    try {
      const args={indices:ids,frame,target:$('colorDest').value,samples,shareLayers:true};
      if (!full) Object.assign(args,{stamp:previous.stamp,binding:previous.binding});
      else if (appliedStamp) args.stamp=appliedStamp;
      const data=await api(action,args,signal);
      if (!live()) return;
      if (!full && (data.stamp!==previous.stamp || data.binding!==previous.binding))
        throw Error('校样条件已变化，请重新检查。');
      if (save) {
        download({schema:'pixcull.color-check.v1',...proof},'PixCull-Color');
        status('已下载校样记录，不含照片、机身序列号或路径。');
      } else showProof(data,full);
    } catch(err) {
      if (live()) {
        dirty(true);
        status(err.message || '无法完成校样，请重新检查。');
      }
    } finally {
      clearTimeout(reminder);
      if (live()) {
        request=null;
        $('colorRun').disabled=$('colorPropose').disabled=false;
        $('colorSave').disabled=!proof;
      }
    }
  }
  $('colorRun').onclick=()=>check('colorProof');
  $('colorSave').onclick=()=>check('colorVerify');
  desk.onclose=()=>{
    cancel();clearProposal();clearImage();
    iccInput.value='';
    for (const id of ['softDesk','colorSegments','colorBlock']) $(id).open=false;
    clearProof();
    ids=samples=proof=session=appliedStamp=null;
    log=[];activeViews={};
    select.replaceChildren();
    $('colorReport').replaceChildren();
    $('colorEvidence').replaceChildren();
    for (const id of ['colorDetail','colorStatus','colorLegend','colorDevice','colorPosition','colorCoverage'])
      text(id,'');
    for (const b of $('colorMask').children) press(b,false);
    if (!dialog()) ($('cmd').getClientRects().length?$('cmd'):$('compactCommands')).focus();
  };
  return ()=>safe(()=>{
    if (!job || job.task || !chosen.size || chosen.size>24)
      throw Error('完成检测后请选择 1–24 张照片。');
    ids=[...chosen].sort((a,b)=>a-b);
    session=job;
    samples=ids.map(()=>({role:'source',use:'check',camera:0,segment:1,subject:0,covered:0,
      point:[0.5,0.5],mask:0,area:'manual',width:7}));
    select.replaceChildren(...ids.map(i=>new Option((i+1)+' · '+job.rows[i].name,i)));
    $('colorUndo').disabled=true;
    desk.showModal();
    move(ids[0]);
  });
})();

// One complete two-page spread per exported image, never an in-app crop.
const openAlbumDesk=(()=>{
  const desk=$('albumDesk'), pick=$('albumPick'), actual=$('albumActual'), canvas=$('albumPage');
  const note=s=>text('albumStatus',s);
  const fields={width:['跨页宽',420],height:['跨页高',297],bleed:['所需出血',3],
    gutter:['中缝单侧',6],safe:['外侧安全边距',5],ppi:['最低 PPI',300]};
  const labels={bleed:'出血不足',pixels:'像素不足',ratio:'比例不符',gutter:'人脸靠中缝',margin:'人脸靠裁边'};
  let ids,entries,start,position,photo,report,serial=0,revision,aim;
  const dimensions=()=>Object.fromEntries(Object.keys(fields).map(k=>[k,$('album-'+k).valueAsNumber]));
  function draw() {
    const row=report?.spreads[position];
    if (!photo?.naturalWidth) return;
    const w=canvas.width=photo.naturalWidth,h=canvas.height=photo.naturalHeight;
    const ctx=canvas.getContext('2d');
    ctx.drawImage(photo,0,0);
    ctx.lineWidth=Math.max(1.5,w/380);
    if (row) {
      ctx.fillStyle='rgba(239,58,77,.45)';
      ctx.fillRect((0.5-row.gutter)*w,0,row.gutter*w*2,h);
      ctx.strokeStyle='#72f8dd';
      const [x,y]=row.safe;
      ctx.strokeRect(x*w,y*h,(1-2*x)*w,(1-2*y)*h);
    }
    for (const [n,[x,y,r,b]] of entries[position].faces.entries()) {
      ctx.strokeStyle=row?.faces[n].risks.length?'#ff6245':'#ffc450';
      ctx.strokeRect(x*w,y*h,(r-x)*w,(b-y)*h);
    }
    ctx.strokeStyle='#fff';
    for (const point of [start,document.activeElement===canvas?aim:null])
      if (point) ctx.strokeRect(point[0]*w-4,point[1]*h-4,8,8);
  }
  function clear(message='内容已变化，请重新检查。') {
    ++serial; report=null;
    $('albumSave').disabled=true;
    $('albumRun').disabled=false;
    $('albumReview').replaceChildren();
    note(message);draw();
  }
  for (const [k,[title,initial]] of Object.entries(fields)) {
    const label=node('label',title),input=node('input');
    input.type='number';input.step='0.1';input.value=initial;input.id='album-'+k;
    input.oninput=()=>clear();
    label.append(input);$('albumFields').append(label);
  }
  function move() {
    start=null;aim=[0.5,0.5];
    position=Number(pick.value);
    actual.value=entries[position].actual;
    const src=photo=new Image();
    canvas.width=canvas.height=0;
    src.onload=()=>{if (src===photo) draw();};
    src.onerror=()=>{if (src===photo) clear('当前页预览不可读。');};
    src.src='/studio/inspection/'+job.id+'/'+ids[position];
    if (report) note('仅供复核，未检测到人脸不等于没有人脸。');
  }
  pick.onchange=move;
  actual.oninput=()=>{entries[position].actual=actual.valueAsNumber;clear();};
  function mark(point) {
    if (!photo?.naturalWidth) return;
    if (!start) {
      start=point;clear('请标记人脸框的对角。');return;
    }
    const [x,y]=start,[r,b]=point;
    if (Math.min(Math.abs(r-x),Math.abs(b-y))<0.005) return note('框选范围太小，请重新标记第二点。');
    entries[position].faces.push([Math.min(x,r),Math.min(y,b),Math.max(x,r),Math.max(y,b)]);
    start=null;clear();
  }
  canvas.onclick=e=>{
    const box=canvas.getBoundingClientRect();
    if (box.width && box.height) mark([(e.clientX-box.left)/box.width,(e.clientY-box.top)/box.height]);
  };
  canvas.onkeydown=e=>{
    const delta={ArrowLeft:[-1,0],ArrowRight:[1,0],ArrowUp:[0,-1],ArrowDown:[0,1]}[e.key];
    if (!delta && e.key!=='Enter') return;
    e.preventDefault();e.stopPropagation();
    if (!delta) return mark(aim);
    aim=aim.map((v,i)=>Math.max(0,Math.min(1,v+delta[i]*(e.shiftKey?0.1:0.01))));draw();
  };
  canvas.onfocus=canvas.onblur=draw;
  $('albumUndo').onclick=()=>{
    if (start) start=null;
    else if (entries[position].faces.length>entries[position].detected) entries[position].faces.pop();
    else return note('没有可撤销的手动画框。');
    clear();
  };
  async function run(save) {
    if (save&&!report) return;
    if (start) return note('请补齐框选或撤销最后一点。');
    const id=++serial;
    const current=()=>desk.open && id===serial && revision===job.id+':'+job.revision;
    $('albumRun').disabled=$('albumSave').disabled=true;
    try {
      if (save) {
        const result=await api('sceneVerify',{indices:ids,stamp:report.stamp});
        if (current() && report.stamp===result.stamp)
          download({schema:'pixcull.album.v1',...report},'PixCull-Album');
        return;
      }
      const data=await api('albumProof',{indices:ids,spreads:entries,sheet:dimensions()});
      if (!current()) return;
      report=data;
      $('albumReview').replaceChildren(...data.spreads.map((row,n)=>{
        const issues=[...new Set([...row.issues,...row.faces.flatMap(f=>f.risks)])].map(k=>labels[k]);
        if (!row.faces.length) issues.push('人脸待核');
        const control=button('',()=>{pick.value=n;move();canvas.focus();});
        control.append(node('strong','第 '+row.pages.join('–')+' 页 · '+row.ppi+' PPI'),
          node('small',issues.join(' · ')||'未发现已知风险，需人工复核'));
        return control;
      }));
      note('共 '+ids.length+' 个跨页。请逐页复核装订和出血。');draw();
    } catch(e) {
      if (current()) clear(e.message||'跨页检查失败。');
    } finally {
      if (current()) { $('albumRun').disabled=false;$('albumSave').disabled=!report; }
    }
  }
  $('albumRun').onclick=()=>run(false);
  $('albumSave').onclick=()=>run(true);
  desk.onclose=()=>{
    ++serial;photo=report=start=entries=ids=null;canvas.width=canvas.height=0;
    pick.replaceChildren();$('albumReview').replaceChildren();
  };
  return ()=>safe(()=>{
    if (!job || job.task || !chosen.size || chosen.size>24) throw Error('请选择 1–24 张跨页文件。');
    ids=[...chosen].sort((a,b)=>a-b);
    revision=job.id+':'+job.revision;
    entries=ids.map(i=>{
      const faces=(job.rows[i].persons||[]).filter(p=>p.meaningful && Array.isArray(p.box))
        .map(p=>p.box.map(v=>Math.max(0,Math.min(1,v))));
      return {actual:0,faces,detected:faces.length};
    });
    pick.replaceChildren(...ids.map((i,n)=>new Option((n*2+1)+'–'+(n*2+2)+' · '+job.rows[i].name,n)));
    desk.showModal();move();clear('请核实每个跨页实际预留的出血。');
  });
})();
