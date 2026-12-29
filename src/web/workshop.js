'use strict';
// The room is the boundary for notes, sources and agendas. Only released posts are indexed.
window.DeskWorkshop=({$,qs,qa,btn,ic,esc,room,rows,withModels,isDemo,name,roles,avatar,handle,
 api,sync,toast,dialog,modal,dialogError,writeClipboard,fmt,day,closeDrawers,bottom,composerSize,
 saveDraft,peerLimit,quotaRules,turns,defaults})=>{
 let summaries=[],summarizing='',studies=[],byTurn=new Map(),byMessage=new Map(),marks=new Map(),page='agenda',studyID=0;
 let draft=null;
 modal.addEventListener('close',()=>{if(!modal.open)draft=null});
 const active=r=>r&&['active','paused'].includes(r.state);
 const published=()=>rows().filter(m=>m.status==='sent').sort((a,b)=>a.seq-b.seq);
 const current=()=>studies.find(s=>s.id===studyID)||studies[0];
 const last=r=>r?.steps.at(-1);
 const validStep=s=>s?.status==='sent'&&!s.need;
 const inFlight=s=>['queued','running'].includes(s?.state);
 const marked=mid=>marks.has(mid);
 const msg=mid=>rows().find(m=>m.id===mid&&m.status==='sent');
 const total=r=>(r.agenda.length||3)*r.depth+1+Number(r.steps[0]?.phase==='plan');
 const count=r=>r.steps.filter(validStep).length;
 const stateName=r=>({complete:'已完成',stopped:'已结束',paused:inFlight(last(r))?'本轮后暂停':last(r)?.need?'待补充':'已暂停',
    active:last(r)?.status==='pending'?'待确认':r.wrap?'正在收尾':'研讨中'})[r.state];
 const step=t=>byTurn.get(t.id);
 const owns=mid=>byMessage.has(mid);
 const shortcut=(id,label,cls='inline-action',icon='')=>btn('study-jump',icon,label,cls,'data-id="'+id+'"');
 const summary=m=>m.body.replace(/^[#>*_~\s]+/,'').replace(/\[([^\]]*)\]\([^)]+\)/g,'$1').replace(/[*`_#]/g,'').replace(/\s+/g,' ').trim();
 function update(data){
   studies=data.studies||[];summaries=data.summaries||[];
   marks=new Map((data.bookmarks||[]).map(m=>[m.message,m]));
   byTurn=new Map();byMessage=new Map();
   for(const s of studies)for(const t of s.steps){
     byTurn.set(t.turn,t);
     if(t.answer)byMessage.set(t.answer,t);
   }
 }
 function reset(){
   update({});studyID=0;page='agenda';draft=null;
   $('study-strip').hidden=true;$('study-strip').replaceChildren();$('study-open').hidden=true;
 }
 function badge(m){
   const s=byMessage.get(m.id);
   if(!s)return '';
   const text=['plan','report'].includes(s.phase)?s.label:'问题 '+(s.idx+1)+' · '+s.label;
   return '<span class="phase-tag">'+esc(text)+(m.seq?' · #'+m.seq:'')+'</span>';
 }
 function tools(m){
   if(m.status!=='sent'||isDemo())return '';
   const id='data-id="'+m.id+'" ',saved=marked(m.id);
   return btn('study-quote','quote','','icon-btn copy',id+'title="引用到群聊" aria-label="引用到群聊"')+
    btn('study-mark','bookmark','','icon-btn copy'+(saved?' saved':''),id+'title="摘记" aria-label="摘记" aria-pressed="'+saved+'"');
 }
 function controls(r,full=false){
   const s=last(r),disabled=room().paused||room().archived,blocked=inFlight(s)||s?.status==='pending';
   const ctl=(op,icon,title,cls='btn subtle',off=false)=>btn('study-control',icon,title,cls,'data-op="'+op+'" data-id="'+r.id+'" '+(off?'disabled':''));
   if(!active(r))return full?'':s?.phase==='report'&&validStep(s)?shortcut(s.answer,'查看报告','btn subtle','notebook'):'';
   let html='';
   if(s?.status==='pending')html+=shortcut(s.answer,'审核发言','btn subtle','check');
   else if(r.state==='paused'){
     if(!blocked&&!disabled)html+=ctl('resume','play',s?.need?'补充后继续':'继续','btn primary');
   }else if(!r.wrap)html+=ctl('hold','pause',full?'本轮后暂停':'暂缓');
   if(full){
     if(!r.wrap&&s?.phase!=='report'&&!disabled)html+=ctl('wrap','checks','提前汇总');
     html+=ctl('end','','结束研讨','btn flat end-study');
   }
   return html;
 }
 function render(){
   const r=studies[0],enabled=!isDemo()&&withModels();
   $('study-open').hidden=isDemo();
   const strip=$('study-strip');
   strip.hidden=!enabled||!r||r.state==='stopped';
   if(!strip.hidden){
     const s=last(r),focus=s&&r.agenda[s.idx]&&!['plan','report'].includes(s.phase)?r.agenda[s.idx]:r.topic;
     const label=active(r)&&s?name[s.role]+' · '+s.label:r.state==='complete'?'综合报告':'成果';
     const text=`<button class="study-peek" data-action="study-open" title="查看研讨手册">
        <span class="study-meter">${count(r)}<i>/</i>${active(r)?total(r):count(r)}</span>
        <span class="peek-title"><b>${stateName(r)}<i>·</i>${esc(label)}${active(r)&&r.auto_epoch===room().epoch?' · 研讨直发':''}</b>
        <small>${esc(r.note||focus)}</small></span>${ic('angle')}</button>${controls(r)}`;
     if(strip._last!==text||!strip.firstChild){strip.innerHTML=text;strip._last=text}
   }
   if(modal.open&&$('study-desk')&&page==='agenda'&&!$('study-topic'))refreshDesk();
 }
 function jump(mid){
   const el=qs('#timeline [data-mid="'+mid+'"]');
   if(!el)throw Error('消息已不存在。');
   if(modal.open)modal.close();
   closeDrawers();
   el.scrollIntoView({block:'center'});
   for(const previous of qa('#timeline .located'))previous.classList.remove('located');
   clearTimeout(el._located);void el.offsetWidth;el.classList.add('located');
   el._located=setTimeout(()=>el.classList.remove('located'),2000);
 }
 // Resolve literal [#seq] only in rendered public study text. Never scan links, code or formulas.
 function references(root){
   if(!studies.length)return;
   const all=published(),sources=new Map(all.map(m=>[m.seq,m]));
   for(const m of all){
     if(!owns(m.id)||!m.body.includes('[#'))continue;
     const article=qs('[data-mid="'+m.id+'"] .msg-body',root);if(!article)continue;
     const walker=document.createTreeWalker(article,NodeFilter.SHOW_TEXT),nodes=[];
     for(let n;n=walker.nextNode();)if(n.data.includes('[#')&&!n.parentElement.closest('button,a,pre,code,.md-math'))nodes.push(n);
     for(const node of nodes){
       const parts=document.createDocumentFragment();
       let start=0;
       for(const match of node.data.matchAll(/\[#([1-9]\d{0,8})\]/g)){
         const source=sources.get(+match[1]);if(!source||source.seq>=m.seq)continue;
         const link=document.createElement('button');
         link.type='button';link.className='study-ref';link.textContent=match[0];
         link.dataset.action='study-jump';link.dataset.id=source.id;
         link.title=name[source.sender]+' · '+source.body.slice(0,120);
         parts.append(node.data.slice(start,match.index),link);start=match.index+match[0].length;
       }
       if(start){parts.append(node.data.slice(start));node.replaceWith(parts)}
     }
   }
 }
 function quote(mid){
   const m=msg(mid);if(!m||room().paused)return;
   const selection=window.getSelection();
   const article=qs('#timeline [data-mid="'+mid+'"] .msg-body');
   const portion=selection?.toString().trim();
   const text=portion&&article?.contains(selection.anchorNode)&&article.contains(selection.focusNode)?portion:m.body;
   const input=$('input'),body='> '+name[m.sender]+' · '+fmt(m.created)+'\n> '+text.slice(0,1800).replace(/\r?\n/g,'\n> ')+(text.length>1800?'…':'')+'\n\n';
   if(input.value.length+body.length>input.maxLength)throw Error('输入框剩余空间不够，请先缩短草稿。');
   input.value=body+input.value;input.focus();input.setSelectionRange(input.value.length,input.value.length);
   composerSize();saveDraft();
 }
 function extraOptions(){
   const material=published().reverse().sort((a,b)=>Number(marked(b.id))-Number(marked(a.id)));
   return `<details class="study-extra"><summary>选择分工与固定资料 <small>可选</small></summary>
     <label>调研者与另一位助手的侧重<select id="study-perspective">
       <option value="balanced">均衡协作 · 轮流调研与复核</option>
       <option value="evidence">前者核验证据，后者找反例</option>
       <option value="design">前者设计方案，后者评估成本与风险</option></select></label>
       ${material.length?`<p>固定群聊原文，每步都带上。最多 5 条，共 20,000 字。本机备注不会带入。</p>
       <div id="study-materials">${material.map(m=>`<label>
       <input type="checkbox" value="${m.id}"><span>${marked(m.id)?ic('bookmark'):''}#${m.seq} ${esc(name[m.sender])} · ${esc(summary(m).slice(0,110))}</span></label>`).join('')}</div>`:''}</details>`;
 }
 function setup(){
   const depths=[[2,'快速核对','调研 · 复核'],[3,'深入讨论','增加分歧小结'],[5,'充分论证','回应质疑 · 检验反例']];
   const direct=room().free_posts>100000&&room().free_until>Date.now()+86400000;
   return `<section class="study-form">
     ${draft?.follow?'<div class="study-estimate"><b>沿用上次主题，接着追问</b>请核对从公开发言提取的未决问题，可修改或删除。'+(draft.materials.length?'已固定上一份报告，可在下方取消。':'')+'确认开始后才会调用模型。</div>':''}
     <label>研究主题<textarea id="study-topic" rows="2" maxlength="1000" placeholder="想把哪个问题讨论透？例如，如何判断一个改进能否稳定复现？"></textarea></label>
     <label>要解决的问题 <small>可选，每行一个，至多 8 个</small>
       <textarea id="study-questions" rows="3" maxlength="2000" placeholder="留空时，第一位助手会先拆解出 3 个问题"></textarea></label>
     <fieldset class="study-depth"><legend>每题讨论深度</legend>${depths.map(([n,title,details])=>`<label>
       <input type="radio" name="depth" value="${n}" ${n===3?'checked':''}>
       <b>${title}<span>${n} 次</span></b><small>${details}</small></label>`).join('')}</fieldset>
     <div class="study-options"><label>先由谁调研<select id="study-lead">${roles.map(w=>`<option value="${w}">${name[w]}</option>`).join('')}</select></label>
      <label>用时上限<select id="study-minutes"><option value="0">按议程完成</option>${[30,60,120,240,480].map(n=>`<option value="${n}">${n<60?n+' 分钟':n/60+' 小时'}</option>`).join('')}</select></label></div>
     ${extraOptions()}
     ${direct?'<div class="study-release">'+ic('shield')+' 本讨论已允许持续直发。</div>':
       '<label class="study-release"><input type="checkbox" id="study-direct">仅本次研讨免逐条确认，疑似敏感内容仍需查看</label>'}
     <label class="study-release"><input type="checkbox" id="study-retry">连接中断时每步补试一次，可能额外计费。本次研讨将禁用命令。</label>
     <div id="study-estimate" class="study-estimate" aria-live="polite"></div>
     <div class="study-footer"><span>按议程轮流发言，独立于日常接话设置。</span>${btn('study-start','play','开始研讨','btn primary',room().paused||room().archived?'disabled':'')}</div>
    </section>`;
 }
 function setupValues(){
   const agenda=[...new Set($('study-questions').value.split('\n').map(q=>q.trim()).filter(Boolean))];
   return {topic:$('study-topic').value.trim(),agenda,depth:+qs('input[name=depth]:checked',modal).value,
     perspective:$('study-perspective').value,materials:qa('#study-materials input:checked').map(x=>+x.value),
     lead:$('study-lead').value,minutes:+$('study-minutes').value,direct:!!$('study-direct')?.checked,retry:$('study-retry').checked};
 }
 function estimate(){
   const v=setupValues(),n=(v.agenda.length||3)*v.depth+1+Number(!v.agenda.length),limit=peerLimit(room());
   const pinned=v.materials.reduce((a,id)=>a+Array.from(msg(id)?.body||'').length,0);
   const warn=v.materials.length>5||pinned>20000?'固定资料最多 5 条，共 20,000 字。':v.agenda.length>8?'最多 8 个问题。':v.agenda.some(s=>s.length>240)?'每个问题最多 240 字。':'';
   const details=[v.agenda.length?'':'含 1 次拆题','含 1 次综合报告'].filter(Boolean);
   if(!(room().search??defaults().search))details.push('联网搜索已关闭，按已有资料研讨');
   if(!v.retry&&(room().commands??defaults().commands))details.push('已允许执行命令');
   if(v.materials.length)details.push('每步附 '+v.materials.length+' 条固定资料');
   if(limit&&n-1>limit)details.push('接话达到 '+limit+' 次会暂停，可手动继续');
   if(Object.keys(quotaRules(room())).length)details.push('沿用账户额度保护');
   if(v.minutes)details.push('到时完成当前回复后暂停');
   if(!(v.direct||room().free_posts>0&&room().free_until>Date.now()))details.push('发布后才会继续下一步');
   $('study-estimate').innerHTML=warn?'<b class="danger">'+warn+'</b>':'<b>预计 '+n+' 次模型调用</b><span>'+details.join(' · ')+'</span>';
   qs('[data-action=study-start]',modal).disabled=!!warn||!v.topic||room().paused||room().archived;
 }
 function revise(r){
   const s=last(r),locked=s.phase==='plan'?0:s.idx+1;
   const upcoming=r.agenda.slice(locked).join('\n');
   dialog({title:'调整后续问题',icon:'edit',wide:true,content:`<div class="study-form">
    <p>保留已开始的 ${locked} 个问题，修改从下一题起生效。每行一个问题，还可安排 ${8-locked} 个。</p>
    <label>接下来的问题<textarea id="future-questions" rows="6" maxlength="2000" placeholder="完成当前问题后直接出综合报告">${esc(upcoming)}</textarea></label>
    <small>调整会改变后续的模型调用次数，已设置的额度和用时上限仍然有效。</small></div>`,ok:'保存议程',cancel:'取消',run:async()=>{
      const agenda=$('future-questions').value.split('\n').map(x=>x.trim()).filter(Boolean);
      await api('study',{op:'revise',id:r.id,room:r.room,last:s.turn,agenda});
      await sync(true);open('agenda');toast('已更新后续议程');return false;
    }});
 }
 function timeline(r){
   const steps=r.steps,groups=[];
   const make=(title,list,n)=>{
     const finished=list.filter(validStep).length;
     const here=list.includes(last(r))&&active(r),past=finished>=n;
     return `<div class="study-step ${here?'current':past?'past':''}"><span class="step-index">${past?ic('check'):groups.length+1}</span>
       <div><h4>${esc(title)}</h4><div class="step-links">${list.map(t=>{
         const caption=name[t.role]+' · '+t.label;
         if(t.need)return shortcut(t.answer,'材料请求','step-link waiting','hour')+
           (t.supply?shortcut(t.supply,'你的补充','step-link','quote'):'');
         if(validStep(t))return shortcut(t.answer,esc(caption),'step-link','check');
         if(t.status==='pending')return shortcut(t.answer,'审核 '+esc(caption),'step-link waiting','hour');
         if(!inFlight(t))return '';
         return '<span class="step-link live">'+ic('hour')+esc(caption)+'</span>';
       }).join('')||'<small>尚未开始</small>'}</div></div></div>`;
   };
   if(steps.some(t=>t.phase==='plan'))groups.push(make('拆解问题',steps.filter(t=>t.phase==='plan'),1));
   r.agenda.forEach((q,i)=>groups.push(make(q,steps.filter(t=>t.idx===i&&!['plan','report'].includes(t.phase)),r.depth)));
   groups.push(make('综合报告',steps.filter(t=>t.phase==='report'),1));
   return groups.join('');
 }
 function agenda(r){
   if(!r&&!withModels())return empty('notebook','已收录公开的群聊记录','可以查资料、做摘记和整理纪要。若要让助手按议程接力，请先在右侧设置里接入模型。');
   if(!r)return setup();
   const focus={evidence:'证据与反例',design:'方案与风险'}[r.perspective];
   const deadlines=[focus||'',r.network_retry?'断线补试 · 禁用命令':'',r.deadline?'用时至 '+fmt(r.deadline):'',r.auto_epoch===room().epoch?'仅研讨直发':'',r.wrap?'提前收尾':''].filter(Boolean);
   const report=msg(r.steps.find(s=>s.phase==='report'&&validStep(s))?.answer);
   return `<div class="study-hero"><div class="study-kicker">${stateName(r)} · ${day(r.created)} ${fmt(r.created)}<span>${count(r)} 步已完成</span></div>
     <h3>${esc(r.topic)}</h3><progress max="${total(r)}" value="${r.state==='complete'?total(r):count(r)}"></progress>
     <div class="study-detail">${esc(r.note||[name[r.lead]+' 先调研','每题 '+r.depth+' 次',...deadlines].join(' · '))}</div>
     ${active(r)?'<div class="study-cta">'+controls(r,true)+'</div>':''}</div>
     ${report?`<div class="study-result">${ic('notebook')}<div><b>综合报告</b><p>${esc(summary(report).slice(0,150))}</p></div>${shortcut(report.id,'读报告','btn primary')}</div>`:''}
     ${r.materials.length?`<div class="fixed-materials">固定资料 ${r.materials.map(id=>msg(id)?shortcut(id,'#'+msg(id).seq,'step-link','link'):'').join('')}</div>`:''}
     <div class="study-track">${timeline(r)}</div>
     ${!active(studies[0])&&r.steps.some(validStep)?btn('study-follow','arrows','沿用主题，接着追问','inline-action'):''}
     <div class="study-footer">${studies.length>1?`<select id="study-previous" aria-label="历史研讨">${studies.map(s=>`<option value="${s.id}" ${s.id===r.id?'selected':''}>${esc(s.topic.slice(0,30))}</option>`).join('')}</select>`:'<span>点击已完成的步骤，回看群聊原文。</span>'}
       ${active(r)&&r.agenda.length&&!r.wrap&&last(r)?.phase!=='report'&&!room().paused&&!room().archived&&(last(r)?.idx<7||last(r)?.phase==='plan')?
         btn('study-revise','edit','调整后续问题','inline-action'):''}
       ${!active(studies[0])?btn('study-new','plus','新一轮研讨','btn subtle'):''}</div>`;
 }

 function follow(){
   const r=current(),done=r.steps.filter(validStep),report=msg(done.find(s=>s.phase==='report')?.answer);
   const pending=m=>(m?.body||'').split('\n').map(line=>{
     const match=line.match(/^[\s#>*+-]*(?:未决(?:问题)?|待核实|尚未解决)[\s*]*[:：][\s*]*(.+)/);
     return match?match[1].replace(/[*\s]+$/g,''):'';
   }).filter(q=>q&&q.length<=240&&!/^(无|暂无|没有|无遗留问题)[。.!！]?$/.test(q));
   let questions=pending(report);
   if(!questions.length)questions=r.agenda.flatMap((q,i)=>{
     const steps=done.filter(s=>s.idx===i&&!['plan','report'].includes(s.phase));
     return steps.length?pending(msg(steps.at(-1).answer)):[q];
   });
   draft={room:room().id,follow:true,topic:r.topic,questions:[...new Set(questions)].slice(0,8).join('\n'),
     lead:r.lead,depth:r.depth,perspective:r.perspective,minutes:0,extra:false,direct:false,retry:false,
     materials:report&&Array.from(report.body).length<=20000?[report.id]:[]};
   open('new');
 }
 function markDialog(mid,fromDesk){
   const m=msg(mid),old=marks.get(mid);
   if(!m)return;
   const options=['结论','分歧','待核实','资料','行动'].map(c=>`<option ${c===old?.category?'selected':''}>${c}</option>`).join('');
   dialog({title:old?'编辑摘记':'摘记到研讨手册',icon:'bookmark',wide:true,
     content:`<div class="study-snippet">${esc(summary(m).slice(0,190))}</div>
      <div class="study-form"><label>分类<select id="mark-tag">${options}</select></label>
      <label>我的备注 <small>仅保存在本机，不发给助手</small><textarea id="mark-note" rows="4" maxlength="1200" placeholder="可以留空，只收藏原文">${esc(old?.note||'')}</textarea></label></div>
      ${old?btn('study-unmark','x','取消摘记','inline-action end-study','data-id="'+mid+'"'):''}`,
     ok:'保存摘记',cancel:'取消',run:async()=>{
       await api('bookmark',{room:room().id,id:mid,category:$('mark-tag').value,note:$('mark-note').value});
       await sync(true);toast('已保存到本机摘记');
       if(fromDesk){open('marks');return false}
     }});
 }
 function markedList(){
   const entries=[...marks.values()].filter(b=>msg(b.message));
   if(!entries.length)return empty('bookmark','把关键结论和分歧留下来','点击消息旁的书签，可分类收藏原文、加备注。只有你能看到这些摘记。');
   return '<div class="study-section-head"><b>'+entries.length+' 条本机摘记</b><small>不进入助手上下文</small></div>'+
    entries.map(b=>{
      const m=msg(b.message);
      return `<div class="notecard"><div class="note-meta"><span class="phase-tag">${esc(b.category)}</span> ${name[m.sender]} · #${m.seq}
       ${btn('study-mark','edit','编辑','inline-action push','data-desk="yes" data-id="'+m.id+'"')}</div>
       ${b.note?'<p>'+esc(b.note)+'</p>':''}
       ${shortcut(m.id,esc(summary(m).slice(0,260)),'study-snippet')}</div>`;
    }).join('');
 }
 function sources(){
   const links=new Map();
   // Index only validated anchors already rendered by the offline Markdown renderer.
   for(const m of published()){
     if(!m.body.includes('://'))continue;
     const article=qs('#timeline [data-mid="'+m.id+'"] .msg-body');if(!article)continue;
     for(const a of qa('a[href]',article)){
       const url=new URL(a.href);if(!/^https?:$/.test(url.protocol)||url.username||url.password)continue;
       const key=url.href;
       const entry=links.get(key)||{url:key,host:url.hostname,title:a.textContent.trim()||url.hostname,refs:new Map()};
       entry.refs.set(m.id,m);links.set(key,entry);
     }
   }
   return [...links.values()];
 }
 function empty(icon,title,note){
   return `<div class="study-empty">${ic(icon)}<b>${title}</b><p>${note}</p></div>`;
 }
 function sourceList(){
   const links=sources();
   if(!links.length)return empty('web','这里会收集引用的资料','只收录已发布群聊中的网页链接。不会在后台访问这些网站。');
   return `<div class="study-section-head"><b>${links.length} 个来源</b><small>已按网址去重 · 未自动核验</small></div>`+
     links.map(x=>`<div class="sourcecard"><div>${ic('web')}${esc(x.host)}</div>
       <a rel="noreferrer noopener" title="${esc(x.url)}" href="${esc(x.url)}">${esc(x.title)}</a>
       <div class="step-links">${[...x.refs.values()].map(m=>shortcut(m.id,name[m.sender]+' · #'+m.seq,'step-link','link')).join('')}</div>
     </div>`).join('');
 }
 function digest(includeMarks=false,full=false){
   const r=current(),out=['# '+room().title,'','> Trio · 本机整理 · '+published().length+' 条已发布消息',''];
   if(r){
     out.push('## '+r.topic,'',stateName(r)+' · '+name[r.lead]+' 先调研 · 每题 '+r.depth+' 次发言','');
     if(r.materials.length)out.push('固定资料 · '+r.materials.map(id=>'#'+msg(id)?.seq).join('、'),'');
     for(const [i,q] of r.agenda.entries()){
       const steps=r.steps.filter(t=>t.idx===i&&!['report','plan'].includes(t.phase)&&validStep(t));
       out.push('### '+(i+1)+'. '+q,'');
       if(!steps.length)out.push('尚未完成。','');
       for(const s of steps){
         const m=msg(s.answer);if(!m)continue;
         const notes=m.body.split('\n').filter(x=>/^[#>*\-\s]*(小结|结论|未决|分歧|待核实|证据)[*：: ]/.test(x.trim()));
         out.push('- **'+s.label+' · '+name[s.role]+' · #'+m.seq+'** '+(notes.length?notes.join(' '):summary(m).slice(0,225)));
       }
       out.push('');
     }
     const report=msg(r.steps.filter(s=>s.phase==='report'&&validStep(s)).at(-1)?.answer);
     if(report)out.push('## 综合报告 · #'+report.seq,'',report.body,'');
     else if(r.note)out.push('## 尚待处理','',r.note,'');
     for(const s of r.steps.filter(t=>t.need)){
       const m=msg(s.supply);
       out.push('- 材料请求 #'+s.seq+'　'+s.need);
       if(m)out.push('- 用户补充 #'+m.seq+'　'+m.body);
       out.push('');
     }
   }else{
     out.push('## 最近讨论摘录','');
     for(const m of published().slice(-10))out.push('- **'+name[m.sender]+' · #'+m.seq+'** '+summary(m).slice(0,200));
     out.push('');
   }
   if(includeMarks&&marks.size){
     out.push('## 我的本机摘记','');
     for(const b of marks.values()){
       const m=msg(b.message);if(!m)continue;
       out.push('- **'+b.category+' · #'+m.seq+'** '+(b.note||summary(m).slice(0,240)));
     }
     out.push('');
   }
   const refs=sources();
   if(refs.length){
     out.push('## 群聊中的链接','');
     for(const x of refs)out.push('- <'+x.url+'>（'+[...x.refs.values()].map(m=>'#'+m.seq).join('、')+'）');
     out.push('');
   }
   if(full){
     out.push('## 群聊原文','');
     for(const m of published())out.push('### #'+m.seq+' · '+name[m.sender]+' · '+day(m.created)+' '+fmt(m.created),'',m.body,'');
   }
   return out.join('\n');
 }
 function summaryCards(){
   return summaries.map((s,i)=>`<details class="digest-card" ${i===0?'open':''}>
       <summary>${day(s.created)} ${fmt(s.created)} · ${s.source.length} 条 · 至 #${s.source.at(-1)}</summary>
       <div class="msg-body">${window.DeskMarkdown.render(s.body)}</div>
       <div class="digest-buttons">${btn('study-copy-summary','copy','复制摘要','inline-action','data-id="'+s.id+'"')}
       ${btn('study-save-summary','download','导出摘要','inline-action','data-id="'+s.id+'"')}</div></details>`).join('');
 }
 function deepPanel(){
   const working=summarizing===room().id;
   return `<div class="digest-box"><div class="digest-header"><div><b>DeepSeek 整理</b>
     <small>${working?'正在整理所选消息，可关闭手册继续讨论…':'手动选择已发布的发言 · 需自己的 API Key'}</small></div>
     ${working?btn('study-cancel-request','x','取消请求','btn subtle'):
        btn('study-preview','spark','选择消息','btn subtle',summarizing?'disabled':'')}</div>
     ${summaryCards()}
     <div class="digest-buttons">${btn('study-forget','','移除已保存的密钥','inline-action',summarizing?'disabled':'')}</div></div>`;
 }
 function preview(){
   const all=published();
   dialog({title:'选择要交给 DeepSeek 的消息',icon:'spark',wide:true,ok:'下一步',cancel:'取消',
     content:`<p>只会发送勾选的群聊正文、发言人和序号。下一步在系统弹窗中确认发送，费用由你的 DeepSeek 账户承担。</p>
       <div class="digest-picker"><select id="digest-scope" aria-label="整理范围"><option value="10">最近 10 条</option>
       <option value="30">最近 30 条</option><option value="100">最近 100 条</option>
       ${studies.length?'<option value="study">本轮研讨</option>':''}<option value="all">从全部群聊中勾选</option></select>
       <span id="digest-size"></span></div>
       <div id="digest-choices"></div> <div class="digest-hint">最多 100 条、60,000 字。不会发送本机摘记、侧边对话、未发布草稿和工具进度。请先检查正文中是否有敏感内容。</div>`,
     run:()=>{
       const ids=qa('#digest-choices input:checked').map(n=>+n.value);
       if(!ids.length||summarizing)return false;
       const rid=room().id;summarizing=rid;
       // Keep the ordinary chat queue responsive while the native HTTP request runs.
       api('deepseek',{room:rid,ids}).then(async result=>{
         if(result.cancelled){toast('已取消整理');return}
         if(room()?.id===rid)await sync(true);
         toast(result.warning||'摘要已保存到研讨手册的“整理与导出”');
       }).catch(e=>toast(e.message,true)).finally(()=>{
         summarizing='';
         if(modal.open&&page==='organize'&&$('study-desk'))refreshDesk();
       });
     }});
   function recalc(){
     const checked=qa('#digest-choices input:checked');
     const length=checked.reduce((n,c)=>n+Array.from(msg(+c.value)?.body||'').length,0);
     const bad=!checked.length||checked.length>100||length>60000;
     $('digest-size').textContent=checked.length+' 条 · '+length.toLocaleString()+' 字';
     $('digest-size').classList.toggle('danger',bad);
     qs('[data-action=confirm]',modal).disabled=bad;
   }
   function show(){
     const mode=$('digest-scope').value,r=current();
     const ids=new Set(r?[r.origin,...r.steps.flatMap(s=>[s.answer,s.supply])]:[]);
     const list=mode==='study'?all.filter(m=>ids.has(m.id)):mode==='all'?all:all.slice(-Number(mode));
     $('digest-choices').innerHTML=list.map(m=>`<div><input type="checkbox" value="${m.id}" aria-label="选择消息 ${m.seq}" ${mode==='all'?'':'checked'}>
      <details><summary>${esc(name[m.sender])} · #${m.seq}　${esc(summary(m).slice(0,90))}</summary><p>${esc(m.body)}</p></details></div>`).join('');
     recalc();
   }
   $('digest-scope').onchange=show;$('digest-choices').onchange=recalc;show();
 }
 function organize(){
   if(!published().length)return empty('notebook','等待第一条公开消息','可在这里生成本机纪要、整理来源和导出 Markdown。');
   return `${deepPanel()}<div class="study-section-head"><b>本机纪要</b><small>摘录原文 · 不调用模型</small></div>
    <div class="record-options">${marks.size?'<label><input type="checkbox" id="include-marks"> 附上本机摘记</label>':''}
     <label><input type="checkbox" id="include-full"> 附上全部群聊原文</label></div>
    <div class="record-preview msg-body" id="record-preview">${window.DeskMarkdown.render(digest())}</div>
    <div class="study-footer">${btn('study-copy','copy','复制纪要','btn subtle')}${btn('study-export','download','导出 Markdown','btn primary')}</div>`;
 }
 function renderedDigest(){return digest(!!$('include-marks')?.checked,!!$('include-full')?.checked)}
 function refreshDesk(){
   const el=$('study-desk');if(!el)return;
   const html=page==='marks'?markedList():page==='sources'?sourceList():page==='organize'?organize():page==='new'?setup():agenda(current());
   if(el._html===html)return;
   const scroll=el.scrollTop;el.innerHTML=html;el._html=html;
   if($('study-topic')){
     if(draft&&draft.room===room().id){
       for(const key of ['topic','questions','lead','minutes','perspective'])$('study-'+key).value=draft[key];
       qs('input[name=depth][value="'+draft.depth+'"]',el).checked=true;
       for(const box of qa('#study-materials input',el))box.checked=draft.materials.includes(+box.value);
       if($('study-direct'))$('study-direct').checked=draft.direct;
       $('study-retry').checked=draft.retry;
       qs('.study-extra',el).open=draft.extra;
     }
     el.oninput=estimate;
     estimate();
   }else el.oninput=null;
   if($('study-previous'))$('study-previous').onchange=e=>{studyID=+e.target.value;refreshDesk()};
   if(page==='organize'){
     el.onchange=()=>{$('record-preview').innerHTML=window.DeskMarkdown.render(renderedDigest())};
   }else el.onchange=null;
   el.scrollTop=scroll;
 }
 function open(tab='agenda'){
   if($('study-topic')){
     draft={...setupValues(),follow:draft?.follow,room:room().id,topic:$('study-topic').value,questions:$('study-questions').value,
            extra:qs('.study-extra',modal).open};
   }
   page=tab==='agenda'&&draft&&!active(studies[0])?'new':tab;
   dialog({title:'研讨手册',icon:'notebook',wide:true,ok:'',
     content:`<nav class="study-tabs" aria-label="研讨手册">${[['agenda','联合研讨'],['marks','摘记'+(marks.size?' '+marks.size:'')],['sources','资料来源'],['organize','整理与导出']].map(([id,title])=>
       btn('study-tab','',title,'','data-tab="'+id+'" aria-current="'+String((page==='new'?'agenda':page)===id)+'"')).join('')}</nav>
       <section id="study-desk" tabindex="-1"></section>`});
   modal.classList.add('workshop');refreshDesk();
   if($('study-topic'))$('study-topic').focus();else $('study-desk').focus({preventScroll:true});
 }
 async function control(id,op,minutes,answer){
   const r=studies.find(x=>x.id===id);
   if(!active(r))throw Error('这次研讨已结束。');
   const due=r.deadline&&Date.now()>=r.deadline&&!minutes;
   const request=last(r);
   if(op==='resume'&&request?.need&&!answer){
     return dialog({title:'继续本步研讨',icon:'notebook',wide:true,
       content:`<div class="study-form"><div class="study-snippet">${esc(request.need)}</div>
       <label>补充材料或决定 <small>会发布到当前群聊，两位助手都能看见</small>
         <textarea id="study-supply" rows="4" maxlength="2000" placeholder="填写可访问的资料链接或说明。已在群里补充可留空。"></textarea></label>
       <small>由 ${name[request.role]} 接着完成「${request.label}」，将使用一次新的模型调用。最近三次补充会随之后的研讨请求发送。</small></div>`,
       ok:due?'下一步，选择时长':'继续当前步骤',cancel:'返回',run:()=>control(id,op,minutes,
         {last:request.turn,supplement:$('study-supply').value.trim()||undefined})});
   }
   if((op==='resume'||op==='wrap')&&due){
     return dialog({title:'延长研讨时间',icon:'hour',content:'<p>已到上次设定的用时上限。继续后仍遵守接话次数和额度限制。</p><select id="extend-study"><option value="30">再用 30 分钟</option><option value="60">再用 1 小时</option><option value="120">再用 2 小时</option></select>',
       ok:'确认继续',cancel:'取消',run:()=>control(id,op,+$('extend-study').value,answer)});
   }
   await api('study',{room:room().id,id,op,minutes,...answer});await sync(true);
   if(modal.open)modal.close();
   toast(({resume:'已继续研讨',hold:'已暂缓，正在生成的回复会保留',wrap:'下一步将生成综合报告',end:'已结束本次研讨'})[op]);
 }
 async function action(op,el){
   const id=Number(el?.dataset.id);
   switch(op){
    case 'jump':return jump(id);
    case 'open':studyID=0;draft=null;return open();
    case 'new':draft=null;return open('new');
    case 'follow':return follow();
    case 'revise':return revise(current());
    case 'tab':return open(el.dataset.tab);
    case 'quote':return quote(id);
    case 'mark':return markDialog(id,!!el.dataset.desk);
    case 'unmark':await api('bookmark',{room:room().id,id,category:null});await sync(true);modal.close();return toast('已取消摘记');
    case 'preview':return preview();
    case 'cancel-request':await api('cancel_summary');return;
    case 'forget':{
      const result=await api('forget_deepseek');
      if(result.removed)toast('已移除保存的 DeepSeek 密钥');return;
    }
    case 'copy-summary':case 'save-summary':{
      const item=summaries.find(s=>s.id===id);if(!item)return;
      if(op==='copy-summary'){await writeClipboard(item.body);toast('已复制摘要')}
      else await api('export',{text:'# DeepSeek 研讨摘要\n\n'+item.body,format:'markdown'});
      return;
    }
    case 'copy':await writeClipboard(renderedDigest());return toast('已复制本机纪要');
    case 'export':{
      const res=await api('export',{text:renderedDigest(),format:'markdown'});
      if(res.saved)toast('已保存 Markdown 纪要');return;
    }
    case 'start':{
      const payload=setupValues();
      await api('study',{room:room().id,op:'start',...payload});
      modal.close();await sync(true);bottom();return;
    }
    case 'control':{
      if(el.dataset.op==='end')return dialog({title:'结束本次研讨？',icon:'pause',
        content:'<p>会停止本次研讨中正在生成或排队的回复。已发布内容和摘记保留，群聊和侧边对话可以继续使用。</p>',
        ok:'结束研讨',cancel:'返回',danger:true,run:()=>control(id,'end')});
      return control(id,el.dataset.op);
    }
   }
 }
 return {reset,update,render,step,owns,badge,tools,action,jump,references};
};
