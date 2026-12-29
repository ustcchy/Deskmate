'use strict';
// Keep chat input, settings, scrolling and the native bridge intact when the whole mode changes.
window.DeskSeminar=function({windows,$,qs,qa,ic,esc,btn,api,sync,run,nonce,fmt,day,toast,dialog,modal,field,bindHistory,readHistory,
    setHTML,setPanel,writeClipboard,level,quotaPanel,sumUsage,storageLabel,number,duration,progressLog,liveUsage,models,active}){
 const frame=$('meeting'),stream=$('m-stream'),input=$('m-input'),aside=$('m-aside');
 const providers={codex:'Codex',gemini:'Gemini',deepseek:'DeepSeek',custom:'自定义 API'};
 const isNative=p=>p==='codex'||p==='gemini';
 const titles={me:'你',chair:'主持人',scribe:'记录员',system:'Trio'};
 const handles={chair:'主持人'};
 function names(cfg){
   const label=w=>cfg.agents?.[cfg.people[w].provider]?.label||providers[cfg.people[w].provider];
   const a=label('a'),b=label('b');
   return {a:a+(a===b?' A':''),b:b+(a===b?' B':'')};
 }
 const states={planning:'筹备中',ready:'待确认',live:'研讨中',stopped:'已停止',finished:'已结束'};
 const work={draft:'独立调研',speak:'交叉讨论',experiment:'实验验证',verify:'复核结果',read:'核对原文',followup:'处理补充'};
 const people=['chair','a','b','scribe'];
 const tabs=['stats','minutes','thoughts','private','plan'];
 const byAnswer=new Map(),localNotes=new Map();
 let thoughtRole=null,thoughtTurn=0;
 const md=window.DeskMarkdown;
 const body=text=>`<div class="msg-body">${md.render(text||'')}</div>`;
 const action=(id,icon,title,cls='btn',extra='')=>btn('m-'+id,icon,title,cls,extra);
 const icon=(id,key,label,extra='')=>action(id,key,'','icon-btn',`title="${label}" aria-label="${label}" ${extra}`);
 const avatar=(role,labels=titles)=>{
   const letter=['a','b'].includes(role)?labels[role].includes(' ')?labels[role].slice(-1):labels[role][0]:'';
   return `<span class="m-avatar m-${role}" aria-hidden="true">${esc(letter)||ic(({chair:'people',scribe:'notebook',system:'info',me:'user'})[role])}</span>`;
 };
 const drafts=new Map(),views=new Map(),reportPositions=new Map(),readingPositions=new Map();
 const reader=$('m-reader'),reportScroll=$('m-report-scroll');
 let beforeReading=null;
 let mode=false,rooms=[],id='',prefs=null,data=null,turns=[],messages=[],version=0,tab='stats';
 let side='chair',quote=null,sideQuote=null,archived=false,files=null,lastSend=null,queues={},match=0;
 let byPost=new Map(),taskMap=new Map(),roomChanged=false;
 let checks={},preview=false;
 const room=()=>rooms.find(x=>x.id===id);
 const config=()=>data?.started?data.config:data?.proposed||data?.config||prefs?.config;
 const live=()=>data?.state==='live';
 const available=()=>!room()?.archived&&data?.state!=='stopped'&&data?.state!=='finished';
 const showAll=()=>views.get(id)!=='chair';
 const small=()=>innerWidth<=860,overlay=()=>innerWidth<1280;
 const bottom=()=>{stream.scrollTop=stream.scrollHeight;scroll()};
 const near=el=>el.scrollHeight-el.scrollTop-el.clientHeight<76;
 function scroll(){$('m-end').hidden=near(stream)}
 function call(op,fields={}){return api('seminar',{op,room:id,...fields})}
 function remember(){
   for(const [k,v,ref] of [[id,input.value,quote],[id+'/'+side,aside.value,sideQuote]]){
     if(v||ref)drafts.set(k,{v,ref});else drafts.delete(k);
   }
 }
 function restore(){
   const a=drafts.get(id),b=drafts.get(id+'/'+side);
   input.value=a?.v||'';quote=a?.ref||null;
   aside.value=b?.v||'';sideQuote=b?.ref||null;
   sizeInput(input);sizeInput(aside);
 }
 function sizeInput(el){
   if(!el.offsetWidth)return;
   el.style.height='auto';
   el.style.height=el.scrollHeight+'px';
 }
 // Save only the reading position, never another copy of the message body.
 function readingAnchor(){
   if(!reader.hidden||!stream.clientHeight||near(stream))return null;
   const top=stream.getBoundingClientRect().top;
   const posts=$('m-posts').children;
   let lo=0,hi=posts.length;
   while(lo<hi){
     const mid=(lo+hi)>>1;
     if(posts[mid].getBoundingClientRect().bottom<=top)lo=mid+1;else hi=mid;
   }
   const node=posts[lo];
   return {post:node?.id,dy:node?node.getBoundingClientRect().top-top:0,scroll:stream.scrollTop};
 }
 function restoreAnchor(anchor){
   if(!anchor)return bottom();
   const node=anchor.post&&$(anchor.post);
   if(node)stream.scrollTop+=node.getBoundingClientRect().top-stream.getBoundingClientRect().top-anchor.dy;
   else stream.scrollTop=anchor.scroll;
   scroll();
 }
 function select(target){
   if(id&&room())readingPositions.set(id,reader.hidden?readingAnchor():beforeReading.anchor);
   leaveReport(false);
   remember();id=target;data=null;turns=[];messages=[];version=0;files=null;roomChanged=true;
   side='chair';restore();match=0;clearThoughts();
   $('m-find').hidden=true;$('m-search').value='';$('m-menu').hidden=true;
   for(const b of qa('[aria-controls=m-find]',frame))b.setAttribute('aria-expanded','false');
   md.clear();close();for(const panel of ['m-plan','m-minutes','m-stats','m-aside-stream'])$(panel).scrollTop=0;
 }
 // The inspector is a drawer on small windows. Resizing only changes this window.
 const split=$('m-split'),inspector=$('m-inspector');
 const splitMin=342,maxSplit=()=>Math.min(580,Math.floor(innerWidth*.38));
 const defaultWidth=()=>Math.max(362,Math.round(innerWidth*.25));
 let preferredWidth=null,drag=null;
 function adjustWidth(w){
   if(overlay())return;
   const anchor=reader.hidden?readingAnchor():null;
   const width=Math.max(splitMin,Math.min(maxSplit(),Math.round(w)));
   const current=inspector.offsetWidth;
   if(current&&width===current)return;
   preferredWidth=width;applyWidth();
   sizeInput(input);sizeInput(aside);
   if(reader.hidden)restoreAnchor(anchor);else reportProgress();
 }
 function applyWidth(){
   if(overlay())return;
   const width=Math.min(preferredWidth||defaultWidth(),maxSplit());
   frame.style.setProperty('--inspector-width',width+'px');
   split.setAttribute('aria-valuemin',splitMin);
   split.setAttribute('aria-valuemax',maxSplit());
   split.setAttribute('aria-valuenow',width);
 }
 split.addEventListener('pointerdown',e=>{
   if(e.button!==0||overlay())return;
   e.preventDefault();split.setPointerCapture(e.pointerId);
   drag={id:e.pointerId,x:e.clientX,width:inspector.offsetWidth};
   frame.classList.add('m-dragging');
 });
 split.addEventListener('pointermove',e=>{
   if(drag?.id===e.pointerId)adjustWidth(drag.width+drag.x-e.clientX);
 });
 split.addEventListener('lostpointercapture',()=>{drag=null;frame.classList.remove('m-dragging')});
 function resetWidth(){
   adjustWidth(defaultWidth());
   preferredWidth=null;
 }
 split.addEventListener('dblclick',resetWidth);
 split.addEventListener('keydown',e=>{
   if(!['ArrowLeft','ArrowRight','Home','End','Enter'].includes(e.key))return;
   e.preventDefault();
   if(e.key==='Enter')return resetWidth();
   adjustWidth(({Home:splitMin,End:maxSplit()})[e.key]??inspector.offsetWidth+(e.key==='ArrowLeft'?16:-16));
 });
 function drawerState(){
   for(const b of qa('[data-action=m-panel]',frame))b.setAttribute('aria-expanded',String(!frame.classList.contains('details-hidden')));
   for(const b of qa('[data-action=m-rail]',frame))b.setAttribute('aria-expanded',String(!frame.classList.contains('rail-hidden')));
 }
 function resize(){
   const size=small()?'phone':overlay()?'medium':'wide';
   if(frame.dataset.size!==size){
     frame.dataset.size=size;
     frame.classList.toggle('rail-hidden',small());
     frame.classList.toggle('details-hidden',overlay());
     if(tab==='thoughts')panel();
   }
   applyWidth();drawerState();sizeInput(input);sizeInput(aside);scroll();
   if(!reader.hidden)reportProgress();
 }
 function close(){
   if(small())frame.classList.add('rail-hidden');
   if(overlay()){
     frame.classList.add('details-hidden');
     if(tab==='thoughts')panel();
   }
   $('m-menu').hidden=true;drawerState();
 }
 function switchMode(value){
   if(mode===value)return;
   if(!value)remember();
   mode=value;frame.hidden=!value;$('shell').hidden=value;
   if(value){resize();close();restore()}
   md.clear();
 }
 function updateList(response){
   prefs=response.seminarPreferences||prefs;preview=!!response.preview;
   rooms=response.rooms.filter(r=>r.seminar_state);
   $('m-version').textContent=response.appVersion;
   $('m-version').title='安装包 '+(response.packageVersion||response.appVersion);
   $('m-update').title=windows?'查看 Windows 版更新方式':'检查更新';
   checks=response.agentChecks||{};
   refreshChecks();
 }
 // The native sheet owns the API key. Only its presence crosses into the page.
 function keyTarget(provider){
   return {provider,base:provider==='custom'?$('m-api-url').value.trim():''};
 }
 function paintKey(provider,state){
   const el=$('m-key-'+provider);
   if(!el)return;
   el.dataset.state=state;
   el.textContent=({saved:'密钥已保存',missing:provider==='deepseek'?'未设置密钥':'密钥可选',
     failed:'配置读取失败',invalid:'请检查地址'})[state]||'';
   const button=qs('[data-action=m-api-key]',$('m-agent-'+provider));
   const label=state==='saved'?'更换 API Key':'设置 API Key';
   button.innerHTML=ic('lock')+label;
   button.setAttribute('aria-label',providers[provider]+' · '+label);
 }
 async function checkKey(provider){
   const el=$('m-key-'+provider);
   if(!el)return;
   const target=keyTarget(provider),request=Symbol();
   el.request=request;
   if(provider==='custom'&&!target.base)return paintKey(provider,'missing');
   let state;
   try{state=(await api('agent-key-status',target)).status}catch{state='failed'}
   if(el.request===request&&el===$('m-key-'+provider)&&keyTarget(provider).base===target.base)paintKey(provider,state);
 }
 const resetChecks={};
 function refreshChecks(){
   for(const k in providers){
     const el=$('m-status-'+k);
     if(!el)continue;
     const result=checks[k];
     const state=result?.state;
     const reset=resetChecks[k];
     if(reset&&state!=='checking'&&reset.at===(result?.at||0)){
       el.dataset.state='';el.textContent=reset.label;continue;
     }
     delete resetChecks[k];
     el.dataset.state=state||'';
     el.textContent=({checking:'正在检查…',pending:'等待浏览器登录…',network:'连接中断，请检查网络或代理',
       ready:isNative(k)?'登录验证通过':'连接正常，已找到模型',login:isNative(k)?'需要重新登录':'请检查 API Key 与权限',
       key:'请设置 API Key',config:windows?'无法读取本机密钥，请检查当前 Windows 账户':'本机配置无法读取，请检查 config.json',model:'请核对模型名和 API 地址',balance:'账户余额不足',busy:'请求频繁，请稍后再试',
       redirect:'已拒绝重定向，请填写最终地址',unavailable:k==='gemini'?'未找到 agy，请选择本机 CLI':'未找到客户端',unknown:'验证未完成，请检查服务或网络'})[state]||(isNative(k)?'尚未检查':'连接待检查');
     for(const b of qa('button[data-provider="'+k+'"]',modal))b.disabled=['checking','pending'].includes(state);
   }
 }
 function activate(target){
   switchMode(true);
   const choice=rooms.find(r=>r.id===(target||id||prefs?.seminar))||rooms.find(r=>!r.archived);
   if(id!==(choice?.id||''))select(choice?.id||'');
   archived=!!choice?.archived;
 }
 function consume(r,requested,force){
   queues=r.queues||{};
   if(id&&!room())select(rooms.find(x=>!x.archived)?.id||'');
   if(id&&id!==requested)return false;
   if(r.workBytes!=null)files=r.workBytes;
   if(r.seminar){
     data=r.seminar;turns=r.turns;messages=r.messages;
     byPost=new Map(data.posts.map(p=>[p.message,p]));
     taskMap=new Map(data.tasks.map(t=>[t.turn,t]));
     byAnswer.clear();
     for(const t of turns)if(t.question==null&&t.answer)byAnswer.set(t.answer,t);
     version=room().version;
   }else if(r.progress){
     for(const delta of r.progress){
       const t=turns.find(v=>v.id===delta.id),a=t?.attempts.at(-1);
       if(!a||a.id!==delta.attempt)return false;
       Object.assign(t,{stage:delta.stage,updated:delta.updated});a.metrics=delta.metrics;
     }
     version=room().version;
   }
   if(id&&!data)return false;
   render(force||!!r.seminar||roomChanged);
   if(roomChanged){
     if(data?.state==='ready')reviewPlan();else restoreAnchor(readingPositions.get(id));
     roomChanged=false;
   }
   return true;
 }
 function reset(){
   leaveReport(false);reportPositions.clear();readingPositions.clear();switchMode(false);drafts.clear();views.clear();id='';data=prefs=null;
   rooms=[];messages=[];turns=[];quote=sideQuote=null;lastSend=null;input.value=aside.value='';
   clearThoughts();byPost.clear();taskMap.clear();$('m-posts').replaceChildren();
   for(const key of ['m-list','m-posts','m-title','m-status','m-approval','m-activity','m-minutes','m-stats','m-plan','m-intro',
                      'm-aside-stream','m-aside-quote','m-quote'])setHTML(key,'');
 }
 function list(){
   const q=$('m-q').value.trim().toLowerCase();
   const shown=rooms.filter(r=>!!r.archived===archived&&r.title.toLowerCase().includes(q));
   $('m-list-label').textContent=archived?'已归档':'我的研讨';
   qs('[data-action=m-filter]').setAttribute('aria-expanded',String(!$('m-filter').hidden));
   const count=rooms.filter(r=>r.archived).length;
   setHTML('m-archive-list',ic(archived?'leftPanel':'archive')+(archived?'返回研讨':'已归档')+
     (!archived&&count?' <span class="push">'+count+'</span>':''));
   setHTML('m-list',shown.map(r=>action('select',null,`<span class="m-state-dot ${r.seminar_state}"></span><span class="m-room-name"><b>${r.pinned?ic('pin'):''}${esc(r.title)}</b><small>${states[r.seminar_state]}${r.seq?' · '+r.seq+' 条发言':r.working?' · 主持人拟定中':''}</small></span><time>${day(r.updated)==='今天'?fmt(r.updated):day(r.updated)}</time>`,'m-room',
     `data-rid="${r.id}" title="${esc(r.title)}" aria-current="${r.id===id}"`)).join('')||
     `<p class="m-empty-line">${q?'没有匹配的研讨':archived?'还没有归档':'新建的研讨会显示在这里'}</p>`);
 }
 function header(){
   const r=room(),state=data?.state;
   document.title=(r?.title||'新研讨')+' · Trio';
   $('m-title').textContent=r?.title||'新研讨';$('m-title').disabled=!id;
   $('m-state').dataset.state=state||'planning';
   $('m-state').textContent=r?.archived?'已归档':states[state]||'';
   $('m-more').disabled=!id;
   $('m-read-report').disabled=!data?.report;
   $('m-read-report').title=data?.report?'在对话区阅读报告':'报告生成后可阅读';
   frame.classList.toggle('m-preparing',!messages.length&&available()&&!turns.length);
   frame.dataset.live=String(live());
   const p=data?.plan,started=data?.started;
   const topic=started?action('tab',null,`<b>${data.phased?'阶段':'议题'} ${p.index} / ${p.agenda.length}</b><span>${esc(p.agenda[p.index-1])}</span>${ic('angle')}`,
     'm-topic',`data-tab="plan" title="查看议程 · ${esc(p.agenda[p.index-1])}"`):'';
   const filters=started?`<div class="m-view" role="group" aria-label="发言范围">${['chair','all'].map(k=>action('view',null,k==='chair'?'只看主持人':'全部讨论','',`data-view="${k}" aria-pressed="${k==='all'?showAll():!showAll()}"`)).join('')}</div>`:'';
   const stop=r?.archived?action('archive','archive','恢复','btn subtle'):state==='stopped'?action('resume','play','继续研讨','btn primary'):
     live()||turns.some(t=>active(t))?action('stop','pause','停止','btn subtle'):'';
   const html=topic+filters+stop;
   $('m-status').hidden=!html;setHTML('m-status',html);
 }
 function intro(){
   if(messages.length)return '';
   return `<div class="m-welcome">
     <div class="m-roundtable" aria-hidden="true">${avatar('a')}<i></i>${avatar('chair')}<i></i>${avatar('b')}</div>
     <h1>今天想研究什么？</h1>
     <p>与主持人商定议程，确认后由 <strong>${esc(titles.a)} 和 ${esc(titles.b)}</strong> 独立调研、交叉核验。</p>
     <div class="m-examples">
       ${action('example','hour','限定用时','btn subtle','data-text="希望至少讨论 1 小时，最晚 2 小时后给我报告。"')}
       ${action('example','arrows','分工示例','btn subtle',`data-text="请 ${titles.a} 提出方案，${titles.b} 寻找反例，最后交换核验。"`)}
       ${action('members','people','选择成员与分工','btn subtle')}
     </div></div>`;
 }
 function postBody(m){
   const tags=new RegExp('^<p>((?:[@＠](?:主持人|chair|'+titles.a+'|'+titles.b+'|(?:讨论者\\s*)?[ab])(?![a-z0-9_-])\\s*)+)','i');
   const html=md.render(m.body||'').replace(tags,(_,start)=>'<p><span class="m-address">'+start.replace(/[@＠](?:讨论者\s*)?([ab])(?![a-z0-9_-])/gi,(_,k)=>'@'+titles[k.toLowerCase()])+'</span>');
   return '<div class="msg-body">'+html+'</div>';
 }
 function line(m,receipts){
   const meta=byPost.get(m.id),pub=m.status==='sent',mine=m.sender==='me';
   const ref=meta?.refs.map(s=>action('jump',null,'#'+s,'m-link',`data-seq="${s}"`)).join(' ')||'';
   const tools=icon('copy','copy','复制',`data-mid="${m.id}"`)+(pub?icon('ask','quote','侧边提问',`data-mid="${m.id}"`)+
     icon('cite','link','在群里引用',`data-mid="${m.id}"`):'')+
     (byAnswer.get(m.id)?.role===m.sender?icon('thought','spark','查看这条发言的思考过程',`data-mid="${m.id}"`):'');
   const detail=meta?.decision?`<div class="m-reason">调整原因　${esc(meta.decision)}</div>`:'';
   const receipt=(receipts.get(m.id)||[]).map(x=>`<span>${esc(x)}</span>`).join('');
   return `<article class="m-post ${mine?'mine':''} ${m.sender==='system'?'notice-post':''}" id="m-post-${m.id}">
     ${avatar(m.sender)}<div class="m-post-inner"><div class="m-by"><b>${titles[m.sender]}</b>
     <time>${day(m.created)==='今天'?'':day(m.created)+' '}${fmt(m.created)}</time><small>${pub?'#'+m.seq:'筹备'}</small>
     <span class="m-post-tools" role="group" aria-label="发言操作">${tools}</span></div>${ref?'<div class="m-references">引用 '+ref+'</div>':''}
     ${postBody(m)}${detail}${receipt?'<div class="m-receipts">'+receipt+'</div>':''}</div></article>`;
 }
 function timeline(stick=false){
   const follow=stick||near(stream),pos=stream.scrollTop;
   setHTML('m-intro',intro());
   const receipts=new Map();
   for(const t of turns)for(const x of t.mentions||[]){
     const info=t.state==='failed'?'未完成':t.state==='paused'?'已停止':x.delivery==='steer'?'已插入当前任务':
       ['waiting','pending'].includes(x.delivery)?'待送达':x.delivery==='next'?(active(t)?'优先补送中':'已补送'):
       t.state==='queued'?'排队中':'已合并';
     const existing=receipts.get(x.id)||[];
     receipts.set(x.id,[...existing,titles[t.role]+' · '+info]);
   }
   const allowed=messages.filter(m=>showAll()||['me','chair'].includes(m.sender));
   // Preserve the selection, scroll anchor and already rendered math on older posts.
   const posts=$('m-posts');
   let changed=false;
   for(const [i,m] of allowed.entries()){
     const stamp=[m.id,m.status,day(m.created),byAnswer.get(m.id)?.id,...(receipts.get(m.id)||[])].join('|');
     const current=posts.children[i];
     if(current?.dataset.stamp===stamp)continue;
     if(current)current.outerHTML=line(m,receipts);
     else posts.insertAdjacentHTML('beforeend',line(m,receipts));
     posts.children[i].dataset.stamp=stamp;changed=true;
   }
   while(posts.children.length>allowed.length){posts.lastChild.remove();changed=true}
   if(changed&&$('m-search').value)find(0,false);
   let approval='';
   if(data?.state==='ready'&&!room()?.archived){
     approval=`<section class="m-confirm m-proposal"><h3>${ic('notebook')}核对开会安排</h3>${planDetails(true)}
       <p class="m-disclosure">${ic('lock')}确认后将共享开题材料、议程和任务。筹备对话和侧边对话保持私密。</p>
       <div class="m-confirm-foot">${action('adjust','edit','继续调整','btn subtle')}${action('start','play','确认并开始','btn primary',`data-revision="${data.revision}"`)}</div></section>`;
   }else if(live()&&data.proposed){
     const v='data-revision="'+data.revision+'"';
     approval='<section class="m-confirm"><h3>'+ic('shield')+'主持人提议调整授权</h3>'+
       permissions()+ '<p class="m-disclosure">批准前仍沿用当前授权。已执行的操作不会撤销。</p><div class="m-confirm-foot">'+
       action('decline',null,'保留原授权','btn subtle',v)+action('approve','check','批准变更','btn primary',v)+'</div></section>';
   }else if(data?.report){
     approval=`<section class="m-finished">${ic('notebook')}<b>研讨报告已生成</b>${action('report',null,'阅读全文','btn primary')}${action('export','download','导出','btn subtle','data-kind="report"')}</section>`;
   }else if(data?.state==='stopped'){
     approval='<p class="m-paused">研讨已停止，记录和未完成的任务保留在本机。</p>';
   }
   const newPlan=setHTML('m-approval',approval)&&data?.state==='ready';
   if(follow&&!$('m-search').value){
     if(newPlan)reviewPlan();else bottom();
   }else stream.scrollTop=pos;
 }
 function reviewPlan(){
   const el=$('m-approval');
   const top=el.getBoundingClientRect().top-stream.getBoundingClientRect().top;
   stream.scrollTop+=top-18;
   scroll();
 }
 function failure(t){
   const last=turns.findLast(x=>x.role===t.role&&!!x.question===!!t.question);
   const retry=last?.id===t.id&&!room()?.archived&&(available()||data?.state==='finished'&&(t.question||t.role==='scribe'));
   return `<div class="m-error">${ic('info')}<span>${titles[t.role]} · ${esc(t.error)}</span>${retry?action('retry',null,'重试','btn subtle',`data-tid="${t.id}"`):''}</div>`;
 }
 function activity(){
   let html='';
   for(const w of people){
     const t=turns.findLast(x=>!x.question&&x.role===w);
     if(!t)continue;
     if(t.state==='failed'){html+=failure(t);continue}
     if(!active(t)||w==='scribe'||!showAll()&&w!=='chair')continue;
     const stage=queues[w]||t.stage||work[taskMap.get(t.id)?.kind]||(t.state==='queued'?'等待处理':'正在处理');
     html+=action('thought',null,`${avatar(w)}${titles[w]} · ${esc(stage)}<i></i>`,'m-busy',
       `data-tid="${t.id}" title="查看当前任务的思考过程"`);
   }
   const follow=near(stream);
   if(setHTML('m-activity',html)&&follow&&data?.state!=='ready')bottom();
 }
 function quoteTag(mid,side){
   const m=messages.find(x=>x.id===mid);
   return m?`<span>引用 #${m.seq}　${esc(m.body.slice(0,84))}</span>${icon(side?'unquote-side':'unquote','x','移除引用')}`:'';
 }
 function compose(){
   const on=available(),hidden=$('m-compose').hidden;
   $('m-compose').hidden=!on&&!input.value&&!quote;
   qs('.send-hint',$('m-compose')).hidden=!on;
   if(hidden&&!$('m-compose').hidden)sizeInput(input);
   $('m-send').hidden=!on;
   input.placeholder=live()?`直接发给主持人，或输入 @${titles.a}、@${titles.b} 点名…`:'告诉主持人你的研究问题和要求…';
   $('m-send').disabled=!on||!input.value.trim();
   const text=input.value.replace(/```[\s\S]*?(?:```|$)|`[^`\n]*`|^[ \t]*>.*$/gm,'');
   const names=Object.keys(handles).filter(k=>{
     const pattern=handles[k]+'|'+(k==='chair'?'chair':'(?:讨论者\\s*)?'+k);
     return new RegExp('(?:^|[^a-z0-9_@.])[@＠](?:'+pattern+')(?![a-z0-9_-])','i').test(text);
   }).map(k=>handles[k]);
   $('m-route').textContent=!on?'保留的草稿，可复制或编辑':live()?'发给 '+([...new Set(names)].join('、')||'主持人'):'仅主持人可见';
   setHTML('m-targets',live()?Object.entries(handles).map(([role,h])=>action('mention',null,'@'+esc(h),'m-target',`data-who="${role}" aria-pressed="${names.includes(h)}" title="点名 ${esc(h)}"`)).join(''):ic('lock'));
   setHTML('m-quote',quoteTag(quote,false));$('m-quote').hidden=!quote;
   $('m-footnote').textContent=on?(live()?'公开发言 · 未点名的成员会在下次发言前补读':'确认计划后才会开始研讨'):'';
 }
 function searchView(open){
   const field=$('m-search'),bar=$('m-find'),label=reader.hidden?'搜索本场发言':'搜索报告正文';
   bar.hidden=!open;field.value='';field.placeholder=label;field.setAttribute('aria-label',label);match=0;
   for(const button of qa('[aria-controls=m-find]',frame))button.setAttribute('aria-expanded',String(open));
   if(!reader.hidden)reader.insertBefore(bar,$('m-read-progress'));
   else $('m-status').before(bar);
   find(0,false);
   if(open){close();field.focus()}
 }
 function find(delta=0,jump=true){
   const term=$('m-search').value.trim();
   const scope=reader.hidden?$('m-posts'):reportScroll;
   md.highlight(scope,term);
   const hits=qa('.msg-body mark',scope);
   match=hits.length?(match+delta+hits.length)%hits.length:0;
   $('m-hits').textContent=term?(hits.length?(match+1)+' / '+hits.length:'无结果'):'';
   for(const key of ['prev','next'])qs('[data-action=m-'+key+']',$('m-find')).disabled=hits.length<2;
   if(hits.length){
     hits[match].classList.add('m-current-hit');
     if(jump)hits[match].scrollIntoView({block:'center'});
   }
 }
 function jump(seq){
   const m=messages.find(x=>x.seq===seq);
   if(!m)return;
   close();if(!showAll()){views.set(id,'all');header();timeline()}
   const el=$('m-post-'+m.id);
   // Align the message header with the reading area, even for a multi-screen reply.
   if(el){
     stream.scrollTop+=el.getBoundingClientRect().top-stream.getBoundingClientRect().top-12;
     scroll();
   }
   if(el){el.classList.add('selected-post');setTimeout(()=>el.classList.remove('selected-post'),1500)}
 }

 function section(label,text){
   return text?`<section class="m-block"><h4>${esc(label)}</h4>${text}</section>`:'';
 }
 function historyLabel(member){
   const h=member.history||{},client=member.provider==='codex'?'Codex':'Antigravity';
   const label=(value,source,unit)=>value==='all'?source+' 全部':Array.isArray(value)?
     source+' '+(value.length?value.length+' '+unit:'待选择'):'';
   return [label(h.client,client,client==='Codex'?'个项目':'个对话'),label(h.desk,'Trio','场')].filter(Boolean).join(' · ');
 }
 function permissions(){
   const changes=[];
   const add=(label,old,next)=>{
     const value=x=>typeof x==='boolean'?(x?'允许':'关闭'):esc(x||'未授权');
     if(old!==next)changes.push('<p>'+esc(label)+'　'+value(old)+' → <b>'+value(next)+'</b></p>');
   };
   const before=data.config,after=data.proposed;
   for(const k of people){
     for(const [field,label] of Object.entries({memory:'跨会话记忆',search:'联网搜索',commands:'执行实验命令',specialty:'专长'}))
       add(titles[k]+' · '+label,before.people[k][field],after.people[k][field]);
   }
   add('执行实验',before.experiments,after.experiments);add('显卡范围',before.gpu,after.gpu);
   return section('待确认的变化',changes.join('')||'权限与原设置相同。');
 }
 function planDetails(compact=false){
   const p=data?.plan,c=config(),members=c.people;
   const agenda=p?.agenda?`<ol class="m-agenda">${p.agenda.map((item,i)=>`<li class="${i+1===p.index?'current':''}"><span>${String(i+1).padStart(2,'0')}</span>${esc(item)}</li>`).join('')}</ol>`:'';
   const roster=people.map(k=>{
     const w=members[k],caps=[w.memory?'跨会话记忆开':'',w.search?'联网':'',w.commands?'实验命令':'',historyLabel(w)].filter(Boolean);
     return `<div class="m-member">${avatar(k)}<div><b>${titles[k]}</b> <span>${esc(w.name)} · ${w.effort==='default'?'默认':level(w.effort)}</span>
        <p>${esc(w.specialty)}</p><small>${k==='scribe'?'仅公开群聊':caps.length?caps.join(' · '):'仅本场记忆，无外部工具'}</small>
        ${compact&&p?.assignments?.[k]?'<p class="m-assignment">'+esc(p.assignments[k])+'</p>':''}</div></div>`;
   }).join('');
   const resources=c.experiments?'允许已授权成员执行实验 · '+(c.gpu?'显卡范围为 '+esc(c.gpu):'未授权显卡'):'未授权实验和显卡';
   let limits=[];
   if(p?.min_minutes)limits.push('至少 '+p.min_minutes+' 分钟');
   if(p?.max_minutes)limits.push('目标 '+p.max_minutes+' 分钟内完成');
   for(const [k,value] of Object.entries(p?.quota||{})){
     const [model,period]=k.split(':');
     limits.push((model==='codex'?'Codex':'Gemini')+' '+({any:'任一窗口',300:'5 小时',1440:'每日',10080:'每周'})[period]+' 剩余 '+[].concat(value).join('% 和 ')+'% 时提醒');
   }
   if(p?.limits)limits.push(esc(p.limits));
   const decisions=data?.posts.filter(v=>v.decision).map(v=>`<p>${esc(v.decision)}</p>`).join('')||'';
   const limitsText=`<p>${resources}</p><p>${limits.join('<br>')||'由主持人根据研究进展判断收尾时机'}</p>`;
   if(compact)return section('研究目标',esc(p?.goal))+section('开题材料',p?.materials?body(p.materials):'')+
     section('研讨议程',agenda)+section('成员与分工','<div class="m-roster">'+roster+'</div>')+section('资源与停止条件',limitsText);
   const fold=(key,title,content)=>content?`<details class="m-plan-fold" data-key="${id}-${key}"><summary>${title}</summary><div>${content}</div></details>`:'';
   const unit=data?.phased?'阶段':'议题';
   const phase=(data?.state==='finished'?'最后':data?.started?'当前':'首个')+unit;
   const focus=agenda?`<section class="m-focus"><small>${phase}　${p.index} / ${p.agenda.length}</small>
     <h4>${esc(p.agenda[p.index-1])}</h4>${['a','b'].map(k=>{
       const task=p.assignments?.[k]||'';
       return `<div class="m-task"><b>${esc(titles[k])}</b>${task.length>90?`<details data-key="${id}-${k}-${p.index}"><summary>${esc(task.slice(0,70))}…</summary>${esc(task)}</details>`:esc(task)}</div>`
     }).join('')}</section>`:'<p class="m-muted">告诉主持人你的目标，议程和分工会显示在这里。</p>';
   return focus+fold('agenda','全部'+unit,p?.agenda?.length>1?agenda:'')+
     fold('goal','目标与材料',section('研究目标',esc(p?.goal))+section('开题材料',p?.materials?body(p.materials):''))+
     fold('findings','阶段结论与待办',section('阶段认识',esc(p?.findings))+section('未决问题',esc(p?.open)))+
     fold('members','成员与权限','<div class="m-roster">'+roster+'</div>')+
     fold('limits','时间与资源',limitsText)+fold('changes','调整记录',decisions);
 }
 function renderPlan(){
   const controls=live()?action('adjust','edit','联系主持人','btn subtle'):!messages.length&&available()?action('members','people','选择成员','btn subtle'):'';
   setPanel($('m-plan'),`<div class="m-panel-title"><h3>议程</h3>${controls}</div>${planDetails()}`);
 }
 const folded=new Map();
 function shortNote(note,topic){
   let text=note.trim();
   // Older recorders sometimes copied a heading in front of every sentence.
   text=text.replace(/^(?:\*\*)?[\[【]?(?:议题|专题|Topic|[TQ])\s*[0-9一二三四五六七八九十]+(?:[.\-]\d+)?(?:[\]】]\s*|(?:\*\*)?\s*[：:·|—\-、]\s*)(?:\*\*)?/i,'');
   for(const prefix of [topic,'【'+topic+'】','['+topic+']']){
     if(text.startsWith(prefix)&&/^[：:·|—\-\s]/.test(text.slice(prefix.length)))
       text=text.slice(prefix.length).replace(/^[：:·|—\-\s]+/,'');
   }
   return text||note;
 }
 function chapters(){
   const posts=new Map(messages.filter(m=>m.seq).map(m=>[m.seq,m]));
   const groups=new Map();
   for(const item of [...(data?.minutes||[])].sort((a,b)=>a.about-b.about)){
     const m=posts.get(item.about),topic=byPost.get(m?.id)?.topic||'会议记录';
     if(!groups.has(topic))groups.set(topic,{topic,items:[],seen:new Map()});
     const chapter=groups.get(topic),author=titles[m?.sender]||'记录员',note=shortNote(item.note,topic);
     const key=JSON.stringify([author,note]),previous=chapter.seen.get(key);
     // Consolidate repeated points, retaining every source link and all corrections.
     if(previous&&item.seq===item.about){previous.more.push(item.about);continue}
     const entry={...item,author,note,more:[]};
     if(item.seq===item.about)chapter.seen.set(key,entry);
     chapter.items.push(entry);
   }
   return [...groups.values()];
 }
 $('m-minutes').addEventListener('click',e=>{
    const el=e.target.closest('.m-chapter>summary')?.parentElement;
    if(el)folded.set(el.dataset.key,!el.open);
 });
 function renderMinutes(){
   const scribe=turns.findLast(t=>t.role==='scribe');
   const total=room()?.seq||0,recorded=data?.recorded||0,count=data?.minutes.length||0;
   const status=scribe?.state==='failed'?'补记暂停':data?.state==='stopped'?'已停止':total===recorded?(total?'已同步':'等待开会'):'记录中';
   let html=`<div class="m-panel-title"><h3>会议纪要</h3>${count?action('export','download','导出','btn subtle','data-kind="notes"'):''}</div>
     <div class="m-record-status"><span class="m-state-dot ${active(scribe||{})?'live':''}"></span>${status}${total?`<span class="push">已处理 ${recorded} / ${total} 条</span>`:''}</div>`;
   if(scribe?.state==='failed')html+=failure(scribe);
   if(data?.report)html+=reader.hidden?action('report','notebook','查看完整报告','btn m-report-link'):
     action('conversation','bubble','返回对话','btn m-report-link');
   if(!count){
     const roster=!total?people.map(w=>{
       const person=config().people[w];
       return `<div class="m-seat">${avatar(w)}<div><b>${titles[w]}</b><span>${esc(person.name)} · ${person.effort==='default'?'默认':level(person.effort)}</span></div></div>`;
     }).join(''):'';
     html+=`<div class="m-note-empty">${ic('notebook')}<h4>${!total?'开会后在这里看进展':recorded===total?'暂无需要记录的内容':'正在等待第一条纪要'}</h4><p>记录员会按议题整理观点、证据与分歧。点击序号可回到发言原文。</p></div>
       ${roster?`<section class="m-seats"><h4>参会成员</h4>${roster}</section>`:''}`;
   }
   const groups=chapters();
   for(const chapter of groups){
     const key=id+'-'+chapter.items[0].about,open=folded.get(key)??(chapter===groups.at(-1));
     html+=`<details class="m-chapter" data-key="${esc(key)}" ${open?'open':''}><summary>${esc(chapter.topic)}<small>${chapter.items.length} 条</small></summary>
       ${chapter.items.map(x=>`<div class="m-note">
       ${action('jump',null,'#'+x.about,'m-link',`data-seq="${x.about}" title="查看发言原文"`)}
       <div><b>${esc(x.author)}</b> ${x.more.map(n=>action('jump',null,'#'+n,'m-link',`data-seq="${n}" title="查看同一观点的发言"`)).join(' ')}${x.seq!==x.about?action('jump',null,'#'+x.seq+' 更正','m-link correction',`data-seq="${x.seq}"`):''}
       ${x.note.length>105?`<details class="m-long-note"><summary>${esc(x.note.slice(0,88))}…</summary>${body(x.note)}</details>`:body(x.note)}</div></div>`).join('')}</details>`;
   }
   const panel=$('m-minutes'),follow=!!count&&near(panel);
   if(setHTML('m-minutes',html)&&follow&&panel.scrollHeight>panel.clientHeight)panel.scrollTop=panel.scrollHeight;
 }
 function stats(){
   const rows=people.map(role=>{
     const mine=turns.filter(t=>t.role===role);
     const tasks=mine.filter(active),thinking=tasks.some(t=>t.state==='running');
     const status=thinking?'<span class="m-thinking" role="status"><i></i>'+(role==='scribe'?'记录中':'思考中')+'</span>':tasks.length?'<small>排队中</small>':'';
     const attempts=mine.flatMap(t=>t.attempts);
     const usage=sumUsage(attempts);
     const total=usage.total==null?'':`<span class="m-total">${number(usage.total)} <small>tokens</small></span>`;
     const heading=`${avatar(role)}<span class="m-identity"><b>${esc(titles[role])}</b>
       <small>${esc(config().people[role].name)}</small></span>${status||total}`;
     if(!attempts.length)return `<div class="m-person-row"><div>${heading}</div></div>`;
     const reads=attempts.reduce((n,a)=>n+Object.values(a.metrics?.historyReads||{}).reduce((x,y)=>x+y,0),0);
     const reported=attempts.filter(a=>a.metrics?.usage?.total!=null).length;
     const latest=mine.findLast(t=>!t.question);
     const jump=latest?action('thought','spark','思考过程','m-stat-link',`data-tid="${latest.id}" title="查看${esc(titles[role])}最近一轮的公开进度"`):'';
     return `<details class="m-person-row" data-key="${id}-${role}"><summary>${heading}${ic('angle')}</summary>
       <div class="m-breakdown"><div>${attempts.length} 次调用 · 已回报 ${reported} 次${jump}</div>
       ${reported?`<dl>${[['输入',usage.input],['输出',usage.output],['缓存',usage.cached],['合计',usage.total]].map(([k,v])=>
        `<div><dt>${k}</dt><dd>${number(v)}</dd></div>`).join('')}</dl>`:'<small>暂无用量数据</small>'}
       ${reads?`<p>历史正文已读取 ${reads} 页</p>`:''}</div></details>`;
   }).join('');
   const clients=[...new Set(Object.values(config().people).map(x=>x.provider))].filter(isNative);
   const accounts=clients.map(quotaPanel).join('');
   const needsLogin=clients.filter(k=>checks[k]?.state==='login').map(k=>
     action('account','user',providers[k]+' 需要重新登录','btn subtle m-login-hint',`data-provider="${k}"`)).join('');
   const elapsed=data?.started?duration((live()?Date.now():room().updated)-data.started):'未开始';
   const metrics=data?.started||turns.length||room()?.seq?
     `<div class="m-metrics"><span>用时<b id="m-elapsed"></b></span><span>群聊<b>${room()?.seq||0} 条</b></span>
     <span>工作目录<b>${files==null?'—':storageLabel(files)}</b></span></div>`:'';
   setPanel($('m-stats'),`<div class="m-panel-title"><h3>${metrics?'本场统计':'研讨成员'}</h3>${action('refresh','reset','刷新','btn subtle')}</div>
     ${needsLogin}${metrics}<div class="m-people">${rows}</div>
     ${accounts?section('账户剩余额度',accounts)+'<p class="m-muted">同一账户登录的客户端共享额度。</p>':''}`);
   if($('m-elapsed'))$('m-elapsed').textContent=elapsed;
 }
 function renderSide(){
   const allowed=data?.started?people.slice(0,3):['chair'];
   setHTML('m-aside-roles',allowed.map(w=>action('who',null,titles[w],'',`data-who="${w}" aria-pressed="${w===side}"`)).join(''));
   const mine=turns.filter(t=>t.question&&t.role===side);
   const off=!id||data?.state==='stopped'||!!room()?.archived;
   aside.disabled=off&&!aside.value;
   aside.placeholder='私下询问'+titles[side]+'…';
   $('m-aside-send').disabled=off||!aside.value.trim()||mine.some(active);
   $('m-aside-quote').hidden=!sideQuote;
   setHTML('m-aside-quote',quoteTag(sideQuote,true));
   const posts=mine.map(t=>`<div class="m-aside-entry">${t.reference?'<small>引用 #'+messages.find(x=>x.id===t.reference)?.seq+'</small>':''}
     <div class="m-prompt">${body(t.question)}</div>
     ${active(t)?'<p class="m-muted">正在回复…</p>':t.state==='failed'?failure(t):t.reply?body(t.reply):'<p class="m-muted">已停止</p>'}</div>`).join('');
   const panel=$('m-aside-stream'),follow=near(panel);
   if(setHTML('m-aside-stream',posts||`<div class="m-note-empty">${ic('bubble')}<h4>单独问${titles[side]}</h4><p>这段对话不会发到群里，也不会进入会议纪要。可在发言旁选择引用原文。</p></div>`)&&follow)panel.scrollTop=panel.scrollHeight;
 }
 function clearThoughts(){
   thoughtRole=null;thoughtTurn=0;byAnswer.clear();localNotes.clear();
   for(const k of ['m-thought-roles','m-thought-turn','m-thought-log'])setHTML(k,'');
   $('m-thought-log').scrollTop=0;
 }
 // Hydrate only the visible turn from its CLI. Never merge local notes into messages or exports.
 function indexedNotes(a,events){
   const markers=events.filter(e=>(e.kind==='summary'||e.kind==='note')&&!e.text);
   if(!markers.length)return null;
   const stamp=markers.length+'-'+markers.at(-1).at+'-'+(a.metrics.omitted||0)+'-'+(a.ended||0);
   const old=localNotes.get(a.id);
   if(old?.stamp===stamp&&(old.loading||old.retryAt>Date.now()))return old;
   const item={stamp,loading:true,entries:old?.entries||new Map(),retryAt:Infinity};
   localNotes.set(a.id,item);
   call('progress_text',{attempt:a.id}).then(({entries})=>{
     item.entries=new Map(entries.map(e=>[e.index,e]));
   }).catch(()=>{item.unavailable=true}).finally(()=>{
     if(localNotes.get(a.id)!==item)return;
     item.loading=false;
     if(!a.ended&&item.entries.size<markers.length)item.retryAt=Date.now()+3000;
     if(tab==='thoughts'&&mode)renderThoughts();
   });
   return item;
 }
 function attemptLog(a,provider){
   const metrics=a.metrics||{},original=metrics.events||[];
   const local=provider==='codex'?indexedNotes(a,original):null;
   const events=[],gap=local?[...local.entries.values()].filter(e=>e.index<0):[];
   let hasText=false;
   for(const [index,e] of original.entries()){
     if(index===4)for(const entry of gap){
       const label=entry.kind==='summary'?'思考摘要':'进度更新';
       events.push({kind:entry.kind,label,at:entry.at,text:entry.text});hasText=true;
     }
     const shown={kind:e.kind,at:e.at,label:e.label};
     if(e.kind==='summary'||e.kind==='note'){
       const saved=local?.entries.get(index);
       const text=e.text||(saved?.kind===e.kind&&saved.at===e.at?saved.text:'');
       if(!text)continue;
       shown.text=text;hasText=true;
     }
     events.push(shown);
   }
   const omitted=Math.max(0,(metrics.omitted||0)-gap.length);
   const log=progressLog({...a,metrics:{...metrics,events,omitted}},provider);
   const parts=[];
   if(local?.entries.size){
     const summaries=events.filter(e=>e.kind==='summary').length,notes=events.filter(e=>e.kind==='note').length;
     if(summaries)parts.push(summaries+' 段摘要');
     if(notes)parts.push(notes+' 条进度');
   }
   const origin=parts.length?'<div class="reason-meta">本机 Codex · '+parts.join(' · ')+'</div>':'';
   const hint=hasText?'':local?.loading?'正在读取本机 Codex 摘要…':!a.ended?'':
     local?.unavailable?'本机 Codex 记录暂不可用，已保留任务步骤。':
     local?'本机 Codex 暂无可匹配的摘要，已保留任务步骤。':
     (provider==='gemini'?'Gemini ':'')+'本轮没有可显示的思考摘要。';
   return origin+log+(hint?`<p class="m-no-summary">${hint}</p>`:'');
 }
 function renderThoughts(){
   const log=$('m-thought-log'),picker=$('m-thought-turn');
   const group=turns.filter(t=>t.question==null);
   const last=group.findLast(t=>active(t)&&t.role!=='scribe')||group.findLast(t=>t.role!=='scribe');
   const who=thoughtRole||last?.role||'chair';
   const list=group.filter(t=>t.role===who).reverse();
   const t=thoughtTurn?list.find(row=>row.id===thoughtTurn):list[0];
   setHTML('m-thought-roles',people.map(w=>{
     const busy=group.some(x=>x.role===w&&active(x));
     return action('thought-role',null,avatar(w)+'<span>'+esc(titles[w])+'</span>'+
       (busy?'<i class="m-state-dot live" aria-label="进行中"></i>':''),'m-thought-role',
       `data-who="${w}" aria-pressed="${who===w}"`);
   }).join(''));
   const ids=new Map(messages.map(m=>[m.id,m]));
   const taskLabel=row=>{
     const post=ids.get(row.answer);
     const kind=taskMap.get(row.id)?.kind;
     if(row.role==='scribe')return '记录 #'+row.upto;
     if(post?.status==='brief'||!row.upto&&!post?.seq)return '筹备';
     const job=work[kind]||(row.role==='chair'?'主持研讨':'回应提问');
     return (post?.seq&&post.sender===row.role?'#'+post.seq+' · ':'')+job;
   };
   picker.hidden=!list.length;
   setHTML(picker.id,'<option value="0">跟随最新</option>'+list.map(row=>
     `<option value="${row.id}">${esc(taskLabel(row))}　${fmt(row.created)}</option>`).join(''));
   picker.value=String(thoughtTurn);
   for(const key of localNotes.keys())if(!t?.attempts.some(a=>a.id===key))localNotes.delete(key);
   if(!t){
     setPanel(log,`<div class="m-note-empty">${ic('spark')}<h4>${esc(titles[who])} 暂无记录</h4><p>开始工作后，可在这里查看公开的思考摘要和任务进度。</p></div>`);
     return;
   }
   const a=t.state==='queued'?null:t.attempts.at(-1),post=ids.get(t.answer);
   const state=active(t)?queues[who]||t.stage||(t.state==='queued'?'排队中':'正在处理'):
     ({done:'已完成',failed:'未完成',paused:'已停止',cancelled:'已取消'})[t.state]||'已结束';
   const started=a?.queued||(t.state==='queued'?t.updated:t.created);
   const clock=active(t)?`<time data-clock="${started}"></time>`:duration((a?.ended||t.updated)-started);
   const earlier=t.attempts.filter(row=>row!==a).map((row,i)=>
     `<details data-key="attempt-${row.id}"><summary>第 ${i+1} 次尝试 · ${duration((row.ended||t.updated)-row.queued)}</summary>
     ${attemptLog(row,row.profile.provider)}</details>`).join('');
   const link=post?.seq&&post.sender===who?action('jump',null,'查看原文','m-link',`data-seq="${post.seq}"`):'';
   const content=`<div class="m-panel-title"><h3>${esc(t.profile.name||t.profile.model)}</h3>${link}</div>
     <div class="reason-meta">${esc(taskLabel(t))} · ${day(t.created)} ${fmt(t.created)}</div>
     <div class="reason-status ${t.state}"><span>${esc(state)}</span><span class="push">${clock}</span></div>
     ${t.error?'<p class="danger">'+esc(t.error)+'</p>':''}
     ${a?attemptLog(a,t.profile.provider):''}
     ${a?'<div class="turn-usage">'+esc(liveUsage(t))+'</div>':''}${earlier}`;
   const changed=log.dataset.turn!==String(t.id);
   setPanel(log,content);log.dataset.turn=String(t.id);
   for(const clock of qa('[data-clock]',log))clock.textContent=duration(Date.now()-Number(clock.dataset.clock));
   if(changed)log.scrollTop=0;
 }
 $('m-thought-turn').addEventListener('change',e=>{
   const row=turns.find(t=>t.id===Number(e.target.value)&&t.question==null);
   if(row)thoughtRole=row.role;
   thoughtTurn=row?.id||0;renderThoughts();$('m-thought-log').scrollTop=0;
 });
 function panel(){
   for(const k of tabs){
     const chosen=k===tab;
     $('m-'+k).hidden=!chosen;
     const button=qs(`#m-inspector [data-tab="${k}"]`);
     button.setAttribute('aria-selected',String(chosen));button.tabIndex=chosen?0:-1;
   }
   if(tab==='minutes')renderMinutes();
   if(tab==='thoughts'&&!frame.classList.contains('details-hidden'))renderThoughts();
   else if(localNotes.size){localNotes.clear();setHTML('m-thought-log','')}
   if(tab==='stats')stats();
   if(tab==='private'){renderSide();sizeInput(aside)}
   if(tab==='plan')renderPlan();
 }
 function render(full){
   if(!reader.hidden&&data?.report){
     list();panel();$('m-reader-title').textContent=room()?.title||'完整研讨报告';
     return;
   }
   leaveReport(false);
   Object.assign(handles,names(config()));Object.assign(titles,handles);
   list();header();compose();
   if(full)timeline();
   activity();panel();scroll();
 }
 function tabTo(next){
   tab=next;frame.classList.remove('details-hidden');
   if(small())frame.classList.add('rail-hidden');
   drawerState();panel();
 }
 function choose(who,ref){
   remember();side=who;restore();
   if(ref!==undefined)sideQuote=ref;
   remember();tabTo('private');aside.focus();
 }
 function leaveReport(restoreView=true){
   if(reader.hidden)return;
   reportPositions.set(id,reportScroll.scrollTop);
   reader.hidden=true;frame.classList.remove('reading');
   searchView(false);
   $('m-chapters').onchange=null;$('m-chapters').replaceChildren();$('m-outline').hidden=true;
   qs('.m-report',reader).replaceChildren();$('m-reader-title').textContent='';
   if(restoreView){
     render(true);resize();
     if(stream.clientWidth===beforeReading.width)stream.scrollTop=beforeReading.scroll;
     else restoreAnchor(beforeReading.anchor);
     beforeReading.focus?.focus({preventScroll:true});scroll();
   }
   beforeReading=null;
 }
 function reportProgress(){
   if(reader.hidden)return;
   const bar=$('m-read-progress'),range=reportScroll.scrollHeight-reportScroll.clientHeight;
   bar.hidden=range<=1;
   bar.value=range>0?Math.min(1,Math.max(0,reportScroll.scrollTop/range)):0;
 }
 function reportOutline(){
   const picker=$('m-chapters'),sections=qa('.msg-body :is(h1,h2,h3)',reader);
   $('m-outline').hidden=sections.length<2;
   picker.replaceChildren(new Option('回到开头','top'));
   sections.forEach((node,i)=>{
     const title=node.textContent.trim();
     picker.add(new Option(title.length>60?title.slice(0,60)+'…':title,String(i)));
   });
   picker.selectedIndex=-1;
   picker.onchange=()=>{
     const node=sections[Number(picker.value)];
     reportScroll.scrollTop=node?reportScroll.scrollTop+node.getBoundingClientRect().top-reportScroll.getBoundingClientRect().top-24:0;
     picker.selectedIndex=-1;reportScroll.focus({preventScroll:true});
     reportProgress();
   };
 }
 reportScroll.addEventListener('scroll',reportProgress);
 new ResizeObserver(reportProgress).observe(reportScroll);
 function report(){
   if(!data?.report)return;
   if(overlay())close();
   if(!reader.hidden)return;
   if(!$('m-find').hidden)searchView(false);
   beforeReading={scroll:stream.scrollTop,anchor:readingAnchor(),width:stream.clientWidth,focus:document.activeElement};
   reader.hidden=false;frame.classList.add('reading');
   document.getElementById('m-reader-title').textContent=room()?.title||'完整研讨报告';
   const reportTitle=room()?.title||'研讨报告';
   const paper=qs('.m-report',reader);
   paper.innerHTML=body(data.report);
   const first=qs('.msg-body',paper).firstElementChild;
   const heading=first?.tagName==='H1'?'':`<h1>${esc(reportTitle)}</h1>`;
   paper.insertAdjacentHTML('afterbegin',`<div class="m-report-head"><div>${ic('notebook')}研讨报告
      <span>${esc(day(room().updated))} · ${room().seq} 条发言</span></div>${heading}</div>`);
   const nodes=[],root=qs('.msg-body',reader);
   const walker=document.createTreeWalker(root,NodeFilter.SHOW_TEXT);
   while(walker.nextNode()){
     const node=walker.currentNode;
     if(!node.parentElement.closest('a,code,pre,.katex,.katex-display')&&/\[#\d+\]/.test(node.data))nodes.push(node);
   }
   const valid=new Set(messages.filter(m=>m.seq).map(m=>m.seq));
   for(const node of nodes){
     const fragment=document.createDocumentFragment();let end=0;
     for(const match of node.data.matchAll(/\[#([1-9]\d{0,8})\]/g)){
       if(!valid.has(Number(match[1])))continue;
       const button=document.createElement('button');
       button.className='m-link';button.textContent='#'+match[1];button.title='查看发言原文';
       button.addEventListener('click',()=>{leaveReport();jump(Number(match[1]))});
       fragment.append(node.data.slice(end,match.index),button);
       end=match.index+match[0].length;
     }
     if(end){fragment.append(node.data.slice(end));node.replaceWith(fragment)}
   }
   if(tab==='minutes')renderMinutes();
   reportOutline();
   reportScroll.scrollTop=reportPositions.get(id)||0;
   reportProgress();
   reportScroll.focus({preventScroll:true});
 }
 async function download(kind){
   const parts=['# '+(data.plan.goal||'研讨记录'),''];
   if(kind==='report')parts.push(data.report);
   else if(kind==='notes'){
     for(const chapter of chapters()){
       parts.push('## '+chapter.topic,'',...chapter.items.map(x=>`- ${[x.about,...x.more].map(n=>'[#'+n+']').join(' ')} **${x.author}**　${x.note}${x.seq!==x.about?'（#'+x.seq+' 更正）':''}`),'');
     }
   }else{
     for(const m of messages.filter(x=>x.seq))parts.push(`## #${m.seq}　${titles[m.sender]}　${fmt(m.created)}`,'',m.body,'');
   }
   const result=await api('export',{format:'markdown',text:parts.join('\n')});
   if(result.saved)toast('已导出 Markdown');
 }
 function historyEditor(w,person,roomId=''){
   const holder=$('m-history-'+w),codex=person.provider==='codex';
   const fields=[
     ['client',person.provider,codex?'Codex 项目':'Antigravity 对话',codex?'项目':'对话'],
     ['desk','desk','Trio 公开历史','讨论']
   ];
   const key=k=>'m-'+w+'-'+k;
   const current=person.history||{};
   const rows=fields.map(([k,,label,unit])=>{
     const scope=current[k],mode=Array.isArray(scope)?'selected':scope||'off';
     const options=[['off','关闭'],['selected','指定'+unit+'…'],['all','全部'+unit]];
     return `<div class="m-history-source"><label for="${key(k)}-history">${label}</label>
       <select id="${key(k)}-history" aria-label="${titles[w]}的${label}">${options.map(([v,t])=>
         `<option value="${v}" ${v===mode?'selected':''}>${t}</option>`).join('')}</select></div>
       <div class="history-picker" id="${key(k)}-projects" hidden></div>`;
   });
   holder.innerHTML=`<div class="m-history-line"><label class="m-check"><input type="checkbox" id="m-read-${w}" aria-label="${titles[w]}记忆与历史">记忆与历史</label><span></span></div>
     <details><summary>设置范围</summary>
     <p class="m-muted">${codex?'含项目内的主对话和侧边对话。':'仅限桌面问答索引，部分内容可能尚未收录。'}Trio 仅提供其他讨论的公开记录。</p>
     ${rows.join('')}<p class="m-muted">选「全部」也包含未来新增的内容。查阅结果会发送给 ${codex?'OpenAI':'Google'}。</p></details>`;
   const details=qs('details',holder),enabled=$('m-read-'+w);
   for(const [k,source,label,unit] of fields){
     const required=titles[w]+'的'+label+'尚未选择，请至少选一项或改为关闭。';
     bindHistory(key(k),current[k],{unit,label,required,details,
       load:async()=>(await call('history_choices',{source,room:roomId})).choices});
     $(key(k)+'-history').dataset.required=required;
   }
   function read(strict){
     const result={};
     for(const [k] of fields){
       const control=$(key(k)+'-history');
       try{result[k]=readHistory(key(k),control.dataset.required)}
       catch(e){
         if(strict){details.open=true;control.focus();control.scrollIntoView({block:'center'});throw e}
         result[k]=[];
       }
     }
     return result;
   }
   function badge(){
     const text=historyLabel({...person,history:read(false)}),tag=qs('.m-history-line span',holder);
     enabled.checked=!!text||!!person.memory;
     tag.textContent=text?(person.memory?'':'仅历史 · ')+text:person.memory?'仅记忆':'关闭';
     tag.classList.toggle('on',!!text);
   }
   let savedModes=null;
   enabled.onchange=()=>{
     const modes=fields.map(([k])=>$(key(k)+'-history'));
     if(!enabled.checked)savedModes=modes.map(c=>c.value);
     const on=enabled.checked;
     person.memory=on;
     modes.forEach((c,i)=>{c.value=on?savedModes?.[i]||'all':'off';c.onchange()});
     badge();
   };
   details.addEventListener('change',()=>{person.memory=!!historyLabel({...person,history:read(false)});badge()});badge();
   holder.readScope=()=>read(true);
 }
 function editDefaults(local=false){
   const cfg=JSON.parse(JSON.stringify(local?data.config:prefs.config));
   const agents=local&&!Object.values(cfg.people).some(p=>p.provider==='custom')?prefs.config.agents:cfg.agents||prefs.config.agents;
   cfg.agents=agents;
   const rid=id,revision=data?.revision;
   const order=['chair','scribe','a','b'];
   const opts=(list,value)=>list.map(([v,label])=>`<option value="${esc(v)}" ${v===value?'selected':''}>${esc(label)}</option>`).join('');
   const toggle=(id,label,value)=>`<label class="m-check"><input id="${id}" type="checkbox" ${value?'checked':''}>${label}</label>`;
   function selectors(w){
     const p=cfg.people[w],native=isNative(p.provider);
     const list=native?models()[p.provider]:(p.provider==='custom'?[agents.custom.model]:['deepseek-flash','deepseek-v4-pro']).map(model=>({model,name:model,levels:['default'],default:'default'}));
     const selected=list.find(x=>x.model===p.model)||list[0];
     if(!selected.levels.includes(p.effort))p.effort=selected.default;
     p.model=selected.model;p.name=selected.name;
     const labels={...titles,...names(cfg)};
     const choices=Object.entries(providers).map(([k,title])=>[k,k==='custom'&&agents.custom.model?agents.custom.label:title]);
     return `<label>Agent<select aria-label="${esc(labels[w])} 的 Agent" id="m-provider-${w}">${opts(choices,p.provider)}</select></label>
       <label>模型<select aria-label="${esc(labels[w])} 的模型" id="m-model-${w}" ${p.provider==='custom'?'disabled':''}>${opts(list.map(m=>[m.model,m.name||'请配置 API']),p.model)}</select></label>
       <label>思考强度<select aria-label="${esc(labels[w])} 的思考强度" id="m-effort-${w}" ${native?'':'disabled'}>${opts(selected.levels.map(v=>[v,v==='default'?'默认':level(v)]),p.effort)}</select></label>`;
   }
   function powers(w){
     const p=cfg.people[w];
     if(w==='scribe')return '<p class="m-muted">仅整理公开发言，不读取历史或使用工具。</p>';
     if(!isNative(p.provider))return '<p class="m-muted">使用 API 对话。无本机记忆、历史、搜索或命令权限。</p>';
     return `<div class="m-grants">${toggle('m-web-'+w,'联网搜索',p.search)}${['a','b'].includes(w)?toggle('m-command-'+w,'实验时执行命令',p.commands):''}</div>
       <div class="m-history" id="m-history-${w}"></div>`;
   }
   const form=order.map(w=>{
     const p=cfg.people[w],writer=['a','b'].includes(w);
     return `<section class="m-config-group">
       <h3 id="m-person-${w}"></h3><div id="m-select-${w}" class="m-selectors">${selectors(w)}</div>
       ${writer?local?`<label class="m-own">本场能力<input class="m-expertise" maxlength="240" id="m-skill-${w}" value="${esc(p.specialty)}"></label>`:`<p class="m-muted m-default-skill" id="m-default-${w}"></p>`:''}
       <div id="m-powers-${w}">${powers(w)}</div></section>`;
   }).join('');
   function providerPanel(k){
     const custom=k==='custom',native=isNative(k),p=agents[k];
     const hint={codex:windows?'使用本机 codex.exe，登录与其他应用分开。':'使用 ChatGPT 自带的 Codex，检查时读取账户额度。',gemini:'使用本机的 Antigravity CLI（agy）。',
       deepseek:'保存一次，重启和更新后自动沿用。',custom:'兼容 OpenAI 的接口，密钥按地址单独保存。'}[k];
     const control=(op,key,label)=>action(op,key,label,'btn subtle',`data-provider="${k}" aria-label="${providers[k]} · ${label}"`);
     return `<section id="m-agent-${k}" class="m-agent-card">
       <h3><b><i class="m-service" aria-hidden="true">${k==='custom'?ic('plug'):providers[k][0]}</i>${providers[k]}${native?'':`<small class="m-key-status" id="m-key-${k}" aria-live="polite"></small>`}</b>
         <span id="m-status-${k}" aria-live="polite"></span></h3><p class="m-muted">${hint}</p>
       <div class="m-account">${native?control('login','user','登录'):custom?'':control('console','user','登录开放平台')}
       ${k==='gemini'?control('choose-agy','settings',windows?'选择 agy.exe':'选择 agy'):windows&&k==='codex'?control('choose-codex','settings','选择 codex.exe'):''}${native?'':control('api-key','lock','设置 API Key')}${control('check','plug','检查连接')}</div>
       ${field('m-cap-'+k,'默认能力',custom?'':'适合承担的任务',p.specialty,true)}
       ${custom?`<div class="m-connection-fields">${field('m-api-label','名称','例如 Qwen',p.label)+field('m-api-model','模型','模型 ID',p.model)+field('m-api-url','基础地址','https://example.com/v1',p.url)}</div>`:''}
       </section>`;
   }
   const nav=local?'':`<nav class="m-config-nav" aria-label="设置"><button type="button" data-page-link="general" aria-pressed="true">${ic('settings')}通用</button><button type="button" data-page-link="agents" aria-pressed="false">${ic('plug')}模型与连接</button></nav>`;
   const devices=local?'':`<section data-page="agents" hidden>
     <div class="m-card-step" hidden>模型与连接
       <button type="button" class="icon-btn push" title="向左查看" aria-label="向左查看模型">${ic('angle')}</button>
       <button type="button" class="icon-btn" title="向右查看" aria-label="向右查看模型">${ic('angle')}</button>
     </div>
     <div class="m-agent-grid" tabindex="0" role="region" aria-label="模型与连接，可左右滚动">${Object.keys(providers).map(providerPanel).join('')}</div>
     <p class="m-muted m-privacy">${ic('lock')}${windows?'密钥由当前 Windows 账户加密保存在本机':'密钥以明文保存在本机 config.json'}，更新后沿用。API 连接检查仅查询 /models，研讨时会发送相关内容，可能产生费用。</p></section>`;
   dialog({title:local?'本场成员与分工':'设置',icon:local?'people':'settings',wide:true,cancel:'取消',ok:local?'应用到本场':'保存设置',
     content:`<div class="m-config-shell">${nav}<div class="m-form-scroll">
       <section data-page="general"><p class="m-muted m-config-tip">${local?'仅在本场生效。首次发言后成员固定。':'选择新研讨的默认成员。登录和默认能力在「模型与连接」中调整。'}</p>
       <div id="m-form">${form}${local?'':`<section class="m-config-group m-resources">
         ${toggle('m-experiments','允许主持人派发实验',cfg.experiments)}
         ${field('m-gpu','显卡与资源范围','留空表示未授权显卡',cfg.gpu)}
         <p class="m-muted">仅能派给已授权执行命令的成员，每场确认后生效。</p>
       </section>`}</div>
       <p class="m-muted m-privacy">打开「记忆与历史」后，可按需查阅本客户端的记忆、历史和 Trio 公开记录${preview?'（含原安装库）':''}，查阅结果会发送给对应模型。可在「设置范围」里缩小授权。</p></section>
       ${devices}</div></div>`,
     run:async()=>{
       collect();
       for(const w of people){
         const p=cfg.people[w];
         p.effort=$('m-effort-'+w).value;
         if(w!=='scribe'&&isNative(p.provider)){
           p.search=$('m-web-'+w).checked;p.history=$('m-history-'+w).readScope();
           if(w!=='chair')p.commands=$('m-command-'+w).checked;
         }
         if(w==='a'||w==='b')p.specialty=local?$('m-skill-'+w).value.trim():agents[p.provider].specialty;
         if(p.provider==='custom')p.model=agents.custom.model;
       }
       if(local)await call('members',{room:rid,revision,people:cfg.people});
       else{
         cfg.experiments=$('m-experiments').checked;cfg.gpu=cfg.experiments?$('m-gpu').value.trim():'';
         await call('defaults',{config:cfg});
       }
       await sync(true);if(!messages.length)timeline();toast(local?'已更新本场成员':'已保存新研讨的默认设置');
     }});
   modal.classList.add('m-config');modal.classList.toggle('m-global',!local);modal.scrollTop=0;
   const area=qs('.m-form-scroll',modal);
   function collect(){
     if(local)return;
     for(const k in agents)agents[k].specialty=$('m-cap-'+k).value.trim();
     for(const k of ['label','url','model'])agents.custom[k]=$('m-api-'+k).value.trim();
   }
   function headings(){
     const labels={...titles,...names(cfg)};
     for(const w of order){
       const p=cfg.people[w];
       $('m-person-'+w).innerHTML=avatar(w,labels)+'<span>'+esc(labels[w])+'</span>';
       if($('m-default-'+w))$('m-default-'+w).textContent=agents[p.provider].specialty;
     }
   }
   if(!local){
     $('m-gpu').maxLength=300;
     $('m-gpu').disabled=!cfg.experiments;
     $('m-experiments').onchange=()=>{$('m-gpu').disabled=!$('m-experiments').checked};
     for(const k of Object.keys(agents))$('m-cap-'+k).maxLength=240;
     for(const [k,len] of Object.entries({url:512,model:160,label:24}))$('m-api-'+k).maxLength=len;
     let addressTimer;
     for(const k of ['url','model'])$('m-api-'+k).oninput=()=>{
       resetChecks.custom={at:checks.custom?.at||0,label:'配置已更改，请检查连接'};
       refreshChecks();
       if(k==='url'){
         clearTimeout(addressTimer);
         const el=$('m-key-custom');
         el.request=null;paintKey('custom','');
         addressTimer=setTimeout(()=>{if(el.isConnected)checkKey('custom')},300);
       }
     };
     const grid=qs('.m-agent-grid',modal),step=qs('.m-card-step',modal);
     const [prev,next]=qa('button',step);
     const measure=()=>{
       if(!grid.clientWidth)return;
       step.hidden=grid.scrollWidth<=grid.clientWidth+1;
       prev.disabled=grid.scrollLeft<1;
       next.disabled=grid.scrollLeft+grid.clientWidth>=grid.scrollWidth-1;
     };
     const observer=new ResizeObserver(measure);
     observer.observe(grid);grid.addEventListener('scroll',measure);
     modal.addEventListener('close',()=>observer.disconnect(),{once:true});
     const shiftCard=dir=>grid.scrollBy({left:dir*(grid.children[1].offsetLeft-grid.children[0].offsetLeft)});
     prev.onclick=()=>shiftCard(-1);next.onclick=()=>shiftCard(1);
     const offsets={general:0,agents:0};
     for(const button of qa('[data-page-link]',modal))button.onclick=()=>{
       offsets[qs('[data-page]:not([hidden])',modal).dataset.page]=area.scrollTop;
       collect();headings();
       for(const w of order)$('m-select-'+w).innerHTML=selectors(w);
       for(const link of qa('[data-page-link]',modal))link.setAttribute('aria-pressed',String(link===button));
       for(const s of qa('[data-page]',modal))s.hidden=s.dataset.page!==button.dataset.pageLink;
       measure();area.scrollTop=offsets[button.dataset.pageLink];$('modal-error').hidden=true;
       if(button.dataset.pageLink==='agents'){checkKey('deepseek');checkKey('custom')}
     };
     refreshChecks();
   }
   for(const w of order){
     const row=$('m-select-'+w),p=cfg.people[w];
     if($('m-history-'+w))historyEditor(w,p);
     row.onchange=event=>{
       const old=p.provider;
       p.provider=$('m-provider-'+w).value;p.model=$('m-model-'+w).value;p.effort=$('m-effort-'+w).value;
       if(old!==p.provider){
         p.history={client:'off',desk:'off'};p.memory=false;p.commands=false;p.search=false;
         if(['a','b'].includes(w)){
           p.specialty=agents[p.provider].specialty;
           if(local)$('m-skill-'+w).value=p.specialty;
         }
         $('m-powers-'+w).innerHTML=powers(w);
         if($('m-history-'+w))historyEditor(w,p);
       }
       if(!event.target.id.startsWith('m-effort-')){
         const target=event.target.id;
         row.innerHTML=selectors(w);
         $(target).focus({preventScroll:true});
       }
       headings();
     };
   }
   headings();area.scrollTop=0;
   qs('.m-config-nav [aria-pressed=true]',modal)?.focus({preventScroll:true});
 }
 async function create(){
   const empty=room()&&!messages.length&&data?.state==='planning'&&!room().archived&&!input.value
     &&JSON.stringify(data.config)===JSON.stringify(prefs.config);
   if(!empty){
     const first=!id;
     const result=await call('create');
     select(result.room);archived=false;
     if(first&&drafts.has('')){drafts.set(id,drafts.get(''));drafts.delete('');restore()}
     $('m-q').value='';$('m-filter').hidden=true;
     await sync(true);
   }
   close();input.focus();
 }
 async function send(privateQuestion){
   const el=privateQuestion?aside:input;
   const text=el.value;
   if(!text.trim()||el.disabled||(!privateQuestion&&!available())||privateQuestion&&$('m-aside-send').disabled)return;
   if(!id){
     const result=await call('create');
     select(result.room);archived=false;drafts.delete('');
     el.value=text;remember();sizeInput(el);
     await sync(true);
   }
   const dest=id;
   if(privateQuestion){
     await call('aside',{who:side,reference:sideQuote,body:text});
     sideQuote=null;
   }else{
     if(lastSend?.id!==id||lastSend?.text!==text||lastSend?.quote!==quote)lastSend={id,text,quote,nonce:nonce()};
     const refs=quote?[messages.find(x=>x.id===quote).seq]:undefined;
     await call('send',{body:text,nonce:lastSend.nonce,refs});lastSend=null;quote=null;
   }
   if(dest!==id)return;
   if(el.value===text){el.value='';sizeInput(el)}
   remember();await sync(true);
   if(!privateQuestion)bottom();
   else $('m-aside-stream').scrollTop=$('m-aside-stream').scrollHeight;
   el.focus();
 }
 function menu(){
   const m=$('m-menu'),r=room();
   if(!m.hidden){m.hidden=true;return}
   setHTML('m-menu',action('rename','edit','重命名','')+action('pin','pin',r.pinned?'取消置顶':'置顶','')+
     action('archive','archive',r.archived?'恢复研讨':'归档研讨','')+
     (r.seq?action('export','download','导出公开发言','','data-kind="posts"'):'')+
     (data.report?action('export','notebook','导出完整报告','','data-kind="report"'):'')+
     action('delete','trash','删除研讨','danger'));
   m.hidden=false;
 }
 async function control(action,value){
   const result=await api(action,{room:id,value});
   if(action==='archive')archived=value;
   if(action==='delete'){
     for(const key of drafts.keys())if(key===id||key.startsWith(id+'/'))drafts.delete(key);
     input.value=aside.value='';quote=sideQuote=null;views.delete(id);reportPositions.delete(id);archived=false;
     if(result.cleanupFailed)toast('研讨已删除，部分工作文件或客户端记录未清理。',true);
     const removed=id;select(rooms.find(r=>r.id!==id&&!r.archived)?.id||'');readingPositions.delete(removed);
   }
   await sync(true);
 }
 function insert(text){
   input.setRangeText(text,input.selectionStart,input.selectionEnd,'end');
   input.focus();remember();sizeInput(input);compose();
 }
 async function act(op,el){
   const ds=el?.dataset||{},mid=Number(ds.mid);
   if(!reader.hidden&&['jump','new','exit','adjust','view','members'].includes(op))leaveReport();
   if(op!=='more')$('m-menu').hidden=true;
   switch(op){
    case 'enter':
      activate();await call('select',{mode:'seminar'});await sync(true);input.focus();return;
    case 'new':return create();
    case 'select':
      if(ds.rid!==id){select(ds.rid);await call('select',{mode:'seminar'});await sync(true)}
      close();return;
    case 'settings':return editDefaults();
    case 'account':editDefaults();qs('[data-page-link=agents]',modal).click();$('m-agent-'+ds.provider).scrollIntoView({block:'nearest'});return;
    case 'choose-codex':case 'choose-agy':{
      const result=await api(op);
      if(!result.cancelled){await call('check_agent',{provider:op==='choose-agy'?'gemini':'codex'});await sync()}
      return;
    }
    case 'console':return api('agent-console');
    case 'api-key':{
      const provider=ds.provider,el=$('m-key-'+provider);
      el.request=null;$('modal-error').hidden=true;
      const result=await api('agent-key',keyTarget(provider));
      if(!el.isConnected)return;
      if(result.status==='invalid')throw Error('请输入完整的 API Key，不要包含空格或换行。');
      if(result.status==='failed')throw Error(windows?'无法保存密钥，请检查 Windows 账户、目录权限和可用空间。':'无法保存。请检查本机 config.json 的格式、文件权限和可用磁盘空间。');
      if(['saved','removed'].includes(result.status)){
        const saved=result.status==='saved';
        resetChecks[provider]={at:checks[provider]?.at||0,label:saved?'连接待检查':'已移除密钥'};
        paintKey(provider,saved?'saved':'missing');
        refreshChecks();
      }else await checkKey(provider);
      return;
    }
    case 'login':case 'check':{
      const provider=ds.provider;
      delete resetChecks[provider];
      if(!isNative(provider))checkKey(provider);
      await call(op==='login'?'login_agent':'check_agent',{provider,base:provider==='custom'?$('m-api-url').value.trim():'',
        model:provider==='custom'?$('m-api-model').value.trim():'deepseek-flash'});
      await sync();return;
    }
    case 'members':if(!id)await create();return editDefaults(true);
    case 'filter':
      $('m-filter').hidden=!$('m-filter').hidden;$('m-q').value='';list();
      if(!$('m-filter').hidden){
        if(overlay())close();
        frame.classList.remove('rail-hidden');drawerState();$('m-q').focus();
     }else qs('[data-action=m-filter]').focus();
     return;
    case 'archives':archived=!archived;$('m-q').value='';list();return;
    case 'more':return menu();
    case 'rename':
      if(!room())return;
      return dialog({title:'重命名研讨',icon:'edit',content:field('m-name','名称','研讨名称',room().title),ok:'保存',cancel:'取消',
        run:()=>control('rename',$('m-name').value.trim())});
    case 'pin':return control('pin',!room().pinned);
    case 'archive':
      if(!room().archived&&(live()||turns.some(active)))return dialog({title:'停止并归档本场？',content:'<p>归档会停止正在运行的任务。恢复归档后仍需手动继续研讨。</p>',
        ok:'停止并归档',cancel:'取消',run:()=>control('archive',true)});
      return control('archive',!room().archived);
    case 'delete':
      if(turns.some(active)||live())throw Error('请先停止本场研讨。');
      return dialog({title:'永久删除研讨？',icon:'trash',danger:true,cancel:'取消',ok:'永久删除',
         content:'<p>将删除本场原文、纪要、报告、侧边对话和独立工作目录。此操作无法撤销。</p>'+field('m-check','输入完整名称确认',room().title),
         run:()=>control('delete',$('m-check').value)});
    case 'search':
      searchView($('m-find').hidden);
      if($('m-find').hidden)(reader.hidden?stream:reportScroll).focus({preventScroll:true});
      return;
    case 'prev':return find(-1);
    case 'next':return find(1);
    case 'bottom':return bottom();
    case 'jump':return jump(Number(ds.seq));
    case 'rail':
      if(small())close();
      frame.classList.toggle('rail-hidden');drawerState();sizeInput(input);return;
    case 'panel':
      if(small())frame.classList.add('rail-hidden');
      frame.classList.toggle('details-hidden');drawerState();panel();sizeInput(input);return;
    case 'close':return close();
    case 'tab':tabTo(ds.tab);if(tab==='stats')await sync(false,'',true);return;
    case 'thought':{
      const t=mid?byAnswer.get(mid):turns.find(v=>v.id===Number(ds.tid));
      if(!t||t.question!=null)return;
      thoughtRole=t.role;thoughtTurn=t.id;tabTo('thoughts');$('m-thought-log').scrollTop=0;
      return;
    }
    case 'thought-role':
      if(!people.includes(ds.who))return;
      thoughtRole=ds.who;thoughtTurn=0;renderThoughts();$('m-thought-log').scrollTop=0;return;
    case 'refresh':return sync(false,'',true);
    case 'view':views.set(id,ds.view);header();timeline(true);return;
    case 'example':return insert((input.value&&!/\s$/.test(input.value)?'\n':'')+ds.text);
    case 'adjust':close();if(live()&&!input.value)insert('@主持人 ');input.focus();return;
    case 'mention':return insert((input.selectionStart&&!/\s/.test(input.value[input.selectionStart-1])?' ':'')+'@'+handles[ds.who]+' ');
    case 'copy':await writeClipboard(messages.find(m=>m.id===mid).body);toast('已复制发言');return;
    case 'ask':{
      const w=messages.find(m=>m.id===mid)?.sender;
      return choose(handles[w]?w:'chair',mid);
    }
    case 'cite':if(!live())return;quote=mid;remember();compose();input.focus();return;
    case 'unquote':quote=null;remember();compose();return;
    case 'unquote-side':sideQuote=null;remember();renderSide();return;
    case 'who':return choose(ds.who);
    case 'send':return send(false);
    case 'aside-send':return send(true);
    case 'approve':case 'decline':
      await call('decide',{revision:Number(ds.revision),allow:op==='approve'});await sync(true);return;
    case 'start':
      await call('start',{revision:Number(ds.revision)});tab='stats';await sync(true);bottom();return;
    case 'stop':await call('stop');await sync(true);toast('本场已停止');return;
    case 'resume':case 'retry':{
      const tid=Number(ds.tid);
      const risky=op==='retry'?taskMap.get(tid)?.kind==='experiment':turns.some(t=>t.state==='paused'&&taskMap.get(t.id)?.kind==='experiment');
      const go=async()=>{await call(op,{id:tid});await sync(true)};
      if(risky)return dialog({title:'重新执行实验任务？',icon:'demo',content:'<p>中断前的命令可能已经执行。请核对进度，避免重复操作。</p>',ok:'继续',cancel:'取消',run:go});
      return go();
    }
    case 'report':return report();
    case 'conversation':return leaveReport();
    case 'export':return download(ds.kind);
   }
 }
 function keydown(e,mod){
   if(!reader.hidden&&e.key==='Escape'){
     e.preventDefault();
     if((small()&&!frame.classList.contains('rail-hidden'))||(overlay()&&!frame.classList.contains('details-hidden')))return close();
     if(!$('m-find').hidden)return run('m-search');
     return leaveReport();
   }
   if(!mod&&!e.altKey&&e.target.matches('.m-tabs [role=tab]')&&['ArrowLeft','ArrowRight','Home','End'].includes(e.key)){
     e.preventDefault();
     const next=({Home:tabs[0],End:tabs.at(-1)})[e.key]||tabs[(tabs.indexOf(tab)+(e.key==='ArrowLeft'?-1:1)+tabs.length)%tabs.length];
     qs('[data-tab="'+next+'"]',inspector).focus();
     return run('m-tab',qs('[data-tab="'+next+'"]',inspector));
   }
   if(mod&&['n','k',',','f'].includes(e.key.toLowerCase())){
     e.preventDefault();
     if(e.key.toLowerCase()==='f'&&!e.shiftKey&&!$('m-find').hidden)return $('m-search').select();
     return run('m-'+({n:'new',k:'new',',':'settings',f:e.shiftKey?'filter':'search'})[e.key.toLowerCase()]);
   }
   if(e.key==='Escape'){
     if(!$('m-menu').hidden)return $('m-menu').hidden=true;
     if(!$('m-find').hidden)return run('m-search');
     if(!$('m-filter').hidden&&e.target===$('m-q'))return run('m-filter');
     return close();
   }
   if(e.key==='Enter'&&!mod&&!e.altKey){
     if(e.target===$('m-search')){e.preventDefault();return find(e.shiftKey?-1:1)}
     if(!e.shiftKey&&(e.target===input||e.target===aside)){
       e.preventDefault();return run(e.target===input?'m-send':'m-aside-send');
     }
   }
 }
 function inputChanged(el,area,draw){
   const follow=near(area),position=area.scrollTop;
   remember();sizeInput(el);draw();
   area.scrollTop=follow?area.scrollHeight:position;
   scroll();
 }
 input.addEventListener('input',()=>inputChanged(input,stream,compose));
 aside.addEventListener('input',()=>inputChanged(aside,$('m-aside-stream'),renderSide));
 $('m-q').addEventListener('input',list);
 $('m-search').addEventListener('input',()=>{match=0;find()});
 stream.addEventListener('scroll',scroll);
 frame.addEventListener('click',e=>{if(!e.target.closest('#m-more,#m-menu'))$('m-menu').hidden=true});
 window.addEventListener('resize',()=>{if(mode)resize()});
 return {get active(){return mode},get id(){return id},get version(){return version},
   get running(){return turns.some(active)},get stats(){return tab==='stats'&&!frame.classList.contains('details-hidden')},
   get drafts(){remember();return !!drafts.size},get measuring(){return files==null},
   updateList,activate,consume,act,keydown,reset,exit:()=>switchMode(false)};
};
