'use strict';
// Keep chat input, settings, scrolling and the native bridge intact when the whole mode changes.
window.DeskSeminar=function({$,qs,qa,ic,esc,btn,api,sync,run,nonce,fmt,day,toast,dialog,modal,field,bindHistory,readHistory,
    setHTML,setPanel,writeClipboard,level,quotaPanel,sumUsage,storageLabel,number,duration,models,active}){
 const frame=$('meeting'),stream=$('m-stream'),input=$('m-input'),aside=$('m-aside');
 const titles={me:'你',chair:'主持人',a:'讨论者 A',b:'讨论者 B',scribe:'记录员',system:'同桌'};
 const handles={chair:'主持人',a:'A',b:'B'};
 const states={planning:'筹备中',ready:'待确认',live:'研讨中',stopped:'已停止',finished:'已结束'};
 const work={draft:'独立调研',speak:'交叉讨论',experiment:'实验验证',verify:'复核结果',read:'核对原文',followup:'处理补充'};
 const people=['chair','a','b','scribe'];
 const tabs=['minutes','stats','private','plan'];
 const md=window.DeskMarkdown;
 const body=text=>`<div class="msg-body">${md.render(text||'')}</div>`;
 const action=(id,icon,title,cls='btn',extra='')=>btn('m-'+id,icon,title,cls,extra);
 const icon=(id,key,label,extra='')=>action(id,key,'','icon-btn',`title="${label}" aria-label="${label}" ${extra}`);
 const avatar=role=>`<span class="m-avatar m-${role}" aria-hidden="true">${({a:'A',b:'B'})[role]||ic(({chair:'people',scribe:'notebook',system:'info',me:'user'})[role])}</span>`;
 const drafts=new Map(),views=new Map();
 let mode=false,rooms=[],id='',prefs=null,data=null,turns=[],messages=[],version=0,tab='minutes';
 let side='chair',quote=null,sideQuote=null,archived=false,files=null,lastSend=null,queues={},match=0;
 let byPost=new Map(),taskMap=new Map(),roomChanged=false;
 let connection=null,preview=false;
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
 function select(target){
   remember();id=target;data=null;turns=[];messages=[];version=0;files=null;roomChanged=true;
   side='chair';restore();match=0;
   $('m-find').hidden=true;$('m-search').value='';$('m-menu').hidden=true;
   md.clear();close();for(const panel of ['m-plan','m-minutes','m-stats','m-aside-stream'])$(panel).scrollTop=0;
 }
 function resize(){
   const size=small()?'phone':overlay()?'medium':'wide';
   if(frame.dataset.size!==size){
     frame.dataset.size=size;
     frame.classList.toggle('rail-hidden',small());
     frame.classList.toggle('details-hidden',overlay());
   }
   sizeInput(input);sizeInput(aside);scroll();
 }
 function close(){
   if(small())frame.classList.add('rail-hidden');
   if(overlay())frame.classList.add('details-hidden');
   $('m-menu').hidden=true;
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
   $('m-update').title=response.preview?'检查 GitHub 试用版更新，不影响正式安装':'检查 GitHub 和本机更新';
   connection=response.geminiCheck||null;
   if($('m-check-status'))setHTML('m-check-status',connectionControl());
 }
 function connectionControl(){
   const state=connection?.state;
   const label={checking:'正在检查登录连接…',network:'连接中断，登录状态未确认。请检查网络或代理。',login:'请先在 Antigravity 登录。',ready:'登录验证通过',unavailable:'找不到可用的 Antigravity CLI。',unknown:'暂时无法确认登录状态。'}[state];
   const result=label?'<span>Gemini · '+esc(label)+(connection?.at?' · '+fmt(connection.at):'')+'</span>':'';
   return result+action('connection','plug',state?'重新检查':'检查 Gemini 连接','btn subtle',state==='checking'?'disabled':'');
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
   if(roomChanged){if(data?.state==='ready')reviewPlan();else bottom();roomChanged=false}
   return true;
 }
 function reset(){
   switchMode(false);drafts.clear();views.clear();id='';data=prefs=null;
   rooms=[];messages=[];turns=[];quote=sideQuote=null;lastSend=null;input.value=aside.value='';
   byPost.clear();taskMap.clear();$('m-posts').replaceChildren();
   for(const key of ['m-list','m-posts','m-title','m-status','m-approval','m-activity','m-minutes','m-stats','m-plan','m-intro',
                      'm-aside-stream','m-aside-quote','m-quote'])setHTML(key,'');
 }
 function list(){
   const q=$('m-q').value.trim().toLowerCase();
   const shown=rooms.filter(r=>!!r.archived===archived&&r.title.toLowerCase().includes(q));
   $('m-list-label').textContent=archived?'已归档':'我的研讨';
   setHTML('m-archive-list',ic(archived?'leftPanel':'archive')+(archived?'返回研讨':'已归档'));
   setHTML('m-list',shown.map(r=>action('select',null,`<span class="m-state-dot ${r.seminar_state}"></span><span class="m-room-name"><b>${r.pinned?ic('pin'):''}${esc(r.title)}</b><small>${states[r.seminar_state]}${r.seq?' · '+r.seq+' 条公开发言':r.working?' · 主持人正在拟定计划':' · 与主持人对话'}</small></span><time>${day(r.updated)==='今天'?fmt(r.updated):day(r.updated)}</time>`,'m-room',
     `data-rid="${r.id}" title="${esc(r.title)}" aria-current="${r.id===id}"`)).join('')||
     `<p class="m-empty-line">${q?'没有匹配的研讨':archived?'还没有归档':'还没有研讨记录'}</p>`);
 }
 function header(){
   const r=room(),state=data?.state;
   document.title=(r?.title||'新研讨')+' · 同桌';
   $('m-title').textContent=r?.title||'新研讨';$('m-title').disabled=!id;
   $('m-state').dataset.state=state||'planning';
   $('m-state').textContent=r?.archived?'已归档':states[state]||'';
   $('m-more').disabled=!id;
   frame.dataset.live=String(live());
   const p=data?.plan,started=data?.started;
   const topic=started?`<span class="m-topic" title="${esc(p.agenda[p.index-1])}"><b>议题 ${p.index} / ${p.agenda.length}</b>${esc(p.agenda[p.index-1])}</span>`:'';
   const filters=started?`<div class="m-view" role="group" aria-label="发言范围">${['chair','all'].map(k=>action('view',null,k==='chair'?'只看主持人':'全部讨论','',`data-view="${k}" aria-pressed="${k==='all'?showAll():!showAll()}"`)).join('')}</div>`:'';
   const stop=r?.archived?action('archive','archive','恢复','btn subtle'):state==='stopped'?action('resume','play','继续研讨','btn primary'):
     live()||turns.some(t=>active(t))?action('stop','pause','停止','btn subtle'):state==='finished'?action('report','notebook','完整报告','btn subtle'):'';
   const html=topic+filters+stop;
   $('m-status').hidden=!html;setHTML('m-status',html);
 }
 function intro(){
   if(messages.length)return '';
   return `<div class="m-welcome">
     <div class="m-roundtable" aria-hidden="true"><i></i>${avatar('a')}${avatar('chair')}${avatar('b')}${ic('spark')}</div>
     <h1>今天想研究什么？</h1>
     <p>先把问题交给主持人，商量议程与分工。<br>等你确认后，两位讨论者会各自调研，再交叉核验。</p>
     <div class="m-examples">
       ${action('example','hour','限定用时','btn subtle','data-text="希望至少讨论 1 小时，最晚 2 小时后给我报告。"')}
       ${action('example','arrows','安排分工','btn subtle','data-text="请 A 提出方案，B 寻找反例，最后交换核验。"')}
       ${action('example','people','两位都用 Codex','btn subtle','data-text="本场请让讨论者 A、B 都用 Codex，保留各自的专长。"')}
     </div></div>`;
 }
 function postBody(m){
   const html=md.render(m.body||'').replace(/^<p>((?:[@＠](?:主持人|chair|(?:讨论者\s*)?[ab])(?![a-z0-9_])\s*)+)/i,
     (_,tags)=>'<p>'+tags.replace(/[@＠](主持人|chair|(?:讨论者\s*)?[ab])/gi,match=>'<span class="m-address">'+match+'</span>'));
   return '<div class="msg-body">'+html+'</div>';
 }
 function line(m,receipts){
   const meta=byPost.get(m.id),pub=m.status==='sent',mine=m.sender==='me';
   const ref=meta?.refs.map(s=>action('jump',null,'#'+s,'m-link',`data-seq="${s}"`)).join(' ')||'';
   const tools=icon('copy','copy','复制',`data-mid="${m.id}"`)+(pub?icon('ask','quote','侧边提问',`data-mid="${m.id}"`)+
     icon('cite','link','在群里引用',`data-mid="${m.id}"`):'');
   const detail=meta?.decision?`<div class="m-reason">调整原因　${esc(meta.decision)}</div>`:'';
   const receipt=(receipts.get(m.id)||[]).map(x=>`<span>${esc(x)}</span>`).join('');
   return `<article class="m-post ${mine?'mine':''} ${m.sender==='system'?'notice-post':''}" id="m-post-${m.id}">
     ${avatar(m.sender)}<div class="m-post-inner"><div class="m-by"><b>${titles[m.sender]}</b>
     <time>${day(m.created)==='今天'?'':day(m.created)+' '}${fmt(m.created)}</time><small>${pub?'#'+m.seq:'筹备'}</small>
     <span class="m-post-tools">${tools}</span></div>${ref?'<div class="m-references">引用 '+ref+'</div>':''}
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
     const stamp=[m.id,m.status,day(m.created),...(receipts.get(m.id)||[])].join('|');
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
     html+=`<span class="m-busy">${avatar(w)}${titles[w]} · ${esc(stage)}<i></i></span>`;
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
   input.placeholder=live()?'直接发给主持人，或输入 @A、@B 点名…':'告诉主持人你的研究问题和要求…';
   $('m-send').disabled=!on||!input.value.trim();
   const text=input.value.replace(/```[\s\S]*?(?:```|$)|`[^`\n]*`|^[ \t]*>.*$/gm,'');
   const names=[...text.matchAll(/(?:^|[^a-z0-9_@.])[@＠](主持人|chair|(?:讨论者\s*)?[ab])(?![a-z0-9_])/gi)]
     .map(r=>/主持人|chair/i.test(r[1])?'主持人':r[1].slice(-1).toUpperCase());
   $('m-route').textContent=!on?'保留的草稿，可复制或编辑':live()?'发给 '+([...new Set(names)].join('、')||'主持人'):'与主持人对话';
   setHTML('m-targets',live()?Object.entries(handles).map(([role,h])=>action('mention',null,'@'+h,'m-target',`data-who="${role}"`)).join(''):ic('lock'));
   setHTML('m-quote',quoteTag(quote,false));$('m-quote').hidden=!quote;
   $('m-footnote').textContent=on?(live()?'公开发言 · 未点名的讨论者会在下次发言前补读':'筹备对话仅主持人可见，开会前可以随时调整计划'):'';
 }
 function find(delta=0,jump=true){
   const term=$('m-search').value.trim();
   md.highlight($('m-posts'),term);
   const hits=qa('#m-posts mark');
   match=hits.length?(match+delta+hits.length)%hits.length:0;
   $('m-hits').textContent=term?(hits.length?(match+1)+' / '+hits.length:'无结果'):'';
   if(jump&&hits.length)hits[match].scrollIntoView({block:'center'});
 }
 function jump(seq){
   const m=messages.find(x=>x.seq===seq);
   if(!m)return;
   close();if(!showAll()){views.set(id,'all');header();timeline()}
   const el=$('m-post-'+m.id);
   el?.scrollIntoView({block:'center'});
   if(el){el.classList.add('selected-post');setTimeout(()=>el.classList.remove('selected-post'),1500)}
 }

 function section(label,text){
   return text?`<section class="m-block"><h4>${esc(label)}</h4>${text}</section>`:'';
 }
 function historyLabel(member){
   const h=member.history||{},client=member.provider==='codex'?'Codex':'Antigravity';
   const label=(value,source,unit)=>value==='all'?source+' 全部':Array.isArray(value)?
     source+' '+(value.length?value.length+' '+unit:'待选择'):'';
   return [label(h.client,client,client==='Codex'?'个项目':'个对话'),label(h.desk,'同桌','场')].filter(Boolean).join(' · ');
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
     return `<div class="m-member">${avatar(k)}<div><b>${titles[k]}</b> <span>${esc(w.name)} · ${level(w.effort)}</span>
        <p>${esc(w.specialty)}</p><small>${k==='scribe'?'仅公开群聊':caps.length?caps.join(' · '):'仅本场记忆，无外部工具'}</small>
        ${p?.assignments?.[k]?'<p class="m-assignment">'+esc(p.assignments[k])+'</p>':''}</div></div>`;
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
   return section('研究目标',esc(p?.goal))+section('开题材料',p?.materials?body(p.materials):'')+
     section('研讨议程',agenda)+section('成员与分工','<div class="m-roster">'+roster+'</div>')+section('资源与停止条件',
     `<p>${resources}</p><p>${limits.join('<br>')||'由主持人根据研究进展判断收尾时机'}</p>`)+
     (!compact?section('阶段认识',esc(p?.findings))+section('未决问题',esc(p?.open))+section('调整记录',decisions):'');
 }
 function renderPlan(){
   const waiting=!data?.plan?.agenda;
   const text=waiting?'在主对话里说明研究目标，主持人会在这里列出计划。':
     live()?'直接 @主持人 调整议题与分工。本场成员固定，变更权限前需要你确认。':
     data.state==='ready'?'在主对话里确认，或直接告诉主持人需要调整的内容。':'';
   const controls=live()?action('adjust','edit','联系主持人','btn subtle'):'';
   const history=data&&!room()?.archived?action('history','search','本场历史权限','btn subtle m-open-history'):'';
   setPanel($('m-plan'),`<div class="m-panel-title"><h3>本场安排</h3>${controls}</div>${text?'<p class="m-muted">'+text+'</p>':''}${history}${planDetails()}`);
 }
 function chapters(){
   const topics=new Map(messages.filter(m=>m.seq).map(m=>[m.seq,byPost.get(m.id)?.topic]));
   const groups=[];
   const sorted=[...(data?.minutes||[])].sort((a,b)=>a.about-b.about);
   for(const item of sorted){
     const topic=topics.get(item.about)||'会议记录';
     if(groups.at(-1)?.topic!==topic)groups.push({topic,items:[]});
     groups.at(-1).items.push(item);
   }
   return groups;
 }
 function renderMinutes(){
   const scribe=turns.findLast(t=>t.role==='scribe');
   const total=room()?.seq||0,recorded=data?.recorded||0,count=data?.minutes.length||0;
   const status=scribe?.state==='failed'?'补记暂停':data?.state==='stopped'?'已停止':total===recorded?(total?'已同步':'等待开会'):'记录中';
   let html=`<div class="m-panel-title"><h3>会议纪要</h3>${count?action('export','download','导出','btn subtle','data-kind="notes"'):''}</div>
     <div class="m-record-status"><span class="m-state-dot ${active(scribe||{})?'live':''}"></span>${status}${total?`<span class="push">已处理 ${recorded} / ${total} 条</span>`:''}</div>`;
   if(scribe?.state==='failed')html+=failure(scribe);
   if(data?.report)html+=action('report','notebook','查看完整报告','btn m-report-link');
   if(!count){
     const roster=!total?people.map(w=>{
       const person=config().people[w];
       return `<div class="m-seat">${avatar(w)}<div><b>${titles[w]}</b><span>${esc(person.name)} · ${level(person.effort)}</span></div></div>`;
     }).join(''):'';
     html+=`<div class="m-note-empty">${ic('notebook')}<h4>${!total?'开会后在这里看进展':recorded===total?'暂无需要记录的内容':'正在等待第一条纪要'}</h4><p>记录员会按议题整理观点、证据与分歧。点击序号可回到发言原文。</p></div>
       ${roster?`<section class="m-seats"><h4>参会成员${data&&!room()?.archived?action('history','search','历史权限','btn subtle'):''}</h4>${roster}</section>`:''}`;
   }
   for(const chapter of chapters()){
     html+=`<section class="m-chapter"><h4>${esc(chapter.topic)}</h4>${chapter.items.map(x=>`<div class="m-note">
       ${action('jump',null,'#'+x.about,'m-link',`data-seq="${x.about}" title="查看发言原文"`)}
       <div>${x.seq!==x.about?action('jump',null,'#'+x.seq+' 更正','m-link correction',`data-seq="${x.seq}"`):''}${body(x.note)}</div></div>`).join('')}</section>`;
   }
   const panel=$('m-minutes'),follow=!!count&&near(panel);
   if(setHTML('m-minutes',html)&&follow&&panel.scrollHeight>panel.clientHeight)panel.scrollTop=panel.scrollHeight;
 }
 function stats(){
   const html=people.map(role=>{
     const attempts=turns.filter(t=>t.role===role).flatMap(t=>t.attempts);
     const reads=attempts.reduce((n,a)=>n+Object.values(a.metrics?.historyReads||{}).reduce((x,y)=>x+y,0),0);
     const usage=sumUsage(attempts),reported=attempts.filter(a=>a.metrics?.usage?.total!=null).length;
     return `<div class="m-member">${avatar(role)}<div><b>${titles[role]}</b> · ${attempts.length} 次调用
        <p>${number(usage.total)} tokens · 已回报 ${reported} 次</p>
        <small>输入 ${number(usage.input)}　输出 ${number(usage.output)}　缓存 ${number(usage.cached)}</small>${reads?`<p>历史正文已读取 ${reads} 页</p>`:""}</div></div>`;
   }).join('');
   let accounts=[...new Set(Object.values(config().people).map(x=>x.provider))].map(quotaPanel).join('');
   const elapsed=data?.started?duration((live()?Date.now():room().updated)-data.started):'尚未开始';
   setPanel($('m-stats'),`<div class="m-panel-title"><h3>本场统计</h3>${action('refresh','reset','刷新','btn subtle')}</div>
       <div class="m-metrics"><span>用时<b>${elapsed}</b></span><span>群聊<b>${room()?.seq||0} 条</b></span>
       <span>工作目录<b>${files==null?'—':storageLabel(files)}</b></span></div>${html}
       ${section('账户剩余额度',accounts)}<p class="m-muted">额度由同一账户的所有客户端共用。未回报的用量不计入统计。</p>`);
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
 function panel(){
   for(const k of tabs){
     const chosen=k===tab;
     $('m-'+k).hidden=!chosen;
     qs(`#m-inspector [data-tab="${k}"]`).setAttribute('aria-selected',String(chosen));
   }
   if(tab==='minutes')renderMinutes();
   if(tab==='stats')stats();
   if(tab==='private'){renderSide();sizeInput(aside)}
   if(tab==='plan')renderPlan();
 }
 function render(full){
   list();header();compose();
   if(full)timeline();
   activity();panel();scroll();
 }
 function tabTo(next){
   tab=next;frame.classList.remove('details-hidden');
   if(small())frame.classList.add('rail-hidden');
   panel();
 }
 function choose(who,ref){
   remember();side=who;restore();
   if(ref!==undefined)sideQuote=ref;
   remember();tabTo('private');aside.focus();
 }
 function report(){
   if(!data?.report)return;
   dialog({title:'完整研讨报告',icon:'notebook',content:`<div class="m-report">${body(data.report)}</div>`,
      wide:true,cancel:'关闭',ok:'导出 Markdown',run:async()=>{await download('report');return false}});
   modal.classList.add('m-report-modal');modal.scrollTop=0;
   const nodes=[],root=qs('.m-report .msg-body',modal);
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
       button.addEventListener('click',()=>{modal.close();jump(Number(match[1]))});
       fragment.append(node.data.slice(end,match.index),button);
       end=match.index+match[0].length;
     }
     if(end){fragment.append(node.data.slice(end));node.replaceWith(fragment)}
   }
 }
 async function download(kind){
   const parts=['# '+(data.plan.goal||'研讨记录'),''];
   if(kind==='report')parts.push(data.report);
   else if(kind==='notes'){
     for(const chapter of chapters()){
       parts.push('## '+chapter.topic,'',...chapter.items.map(x=>`- [#${x.about}] ${x.note}${x.seq!==x.about?'（#'+x.seq+' 更正）':''}`),'');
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
     ['desk','desk','同桌公开历史','讨论']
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
   holder.innerHTML=`<div class="m-history-line"><label class="m-check"><input type="checkbox" id="m-read-${w}" aria-label="${titles[w]}读取历史对话">读取历史对话</label><span></span></div>
     <details><summary>设置范围</summary>
     <p class="m-muted">${codex?'含项目内的主对话和侧边对话。':'仅限桌面问答索引，部分内容可能尚未收录。'}同桌仅提供其他讨论的公开记录。</p>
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
     enabled.checked=!!text;
     tag.textContent=text||'关闭';
     tag.classList.toggle('on',!!text);
   }
   let savedModes=null;
   enabled.onchange=()=>{
     const modes=fields.map(([k])=>$(key(k)+'-history'));
     if(!enabled.checked)savedModes=modes.map(c=>c.value);
     const on=enabled.checked;
     modes.forEach((c,i)=>{c.value=on?savedModes?.[i]||'all':'off';c.onchange()});
     badge();
   };
   details.addEventListener('change',badge);badge();
   holder.readScope=()=>read(true);
 }
 function editHistory(){
   const rid=id,revision=data.revision,members=config().people,roles=people.slice(0,3);
   const form=roles.map(w=>`<section class="m-config-group"><h3>${avatar(w)}${titles[w]} · ${esc(members[w].name)}</h3>
     <div class="m-history" id="m-history-${w}"></div></section>`).join('');
   dialog({title:'本场历史权限',icon:'search',cancel:'取消',ok:'保存范围',
     content:`<div class="m-form-scroll m-history-form"><p class="m-muted">${historyHint()} 只影响本场。关闭后会阻止新的查询，已发送的内容无法撤回。</p>${form}</div>`,
     run:async()=>{
       const choices={};
       for(const w of roles)choices[w]={provider:members[w].provider,history:$('m-history-'+w).readScope()};
       await call('set_history',{room:rid,revision,people:choices});
       await sync(true);toast('已保存本场历史权限');
     }});
   modal.classList.add('m-config','m-history-dialog');
   for(const w of roles)historyEditor(w,members[w],rid);
 }
 const historyHint=()=>'勾选「读取历史对话」后，成员可按需查阅本客户端的历史和同桌公开记录'+
   (preview?'（含正式版）':'')+'，查到的内容会发给对应模型。可在「设置范围」中缩小授权。';
 function editDefaults(){
   const cfg=JSON.parse(JSON.stringify(prefs.config));
   const opts=(list,value)=>list.map(([v,label])=>`<option value="${esc(v)}" ${v===value?'selected':''}>${esc(label)}</option>`).join('');
   function selectors(w){
     const person=cfg.people[w];
     const choices=models()[person.provider];
     const selected=choices.find(x=>x.model===person.model)||choices[0];
     if(!selected.levels.includes(person.effort))person.effort=selected.default;
     person.model=selected.model;
     return `<label>客户端<select aria-label="${titles[w]}的客户端" id="m-provider-${w}">${opts([['codex','Codex'],['gemini','Gemini']],person.provider)}</select></label>
       <label>模型<select aria-label="${titles[w]}的模型" id="m-model-${w}">${opts(choices.map(m=>[m.model,m.name]),person.model)}</select></label>
       <label>思考强度<select aria-label="${titles[w]}的思考强度" id="m-effort-${w}">${opts(selected.levels.map(v=>[v,level(v)]),person.effort)}</select></label>`;
   }
   const toggle=(id,label,enabled)=>`<label class="m-check"><input id="${id}" type="checkbox" ${enabled?'checked':''}>${label}</label>`;
   const form=['chair','scribe','a','b'].map(w=>{
     const p=cfg.people[w],writer=['a','b'].includes(w);
     const powers=w==='scribe'?'<p class="m-muted">仅整理公开发言，不读个人记忆或历史对话，不使用工具。</p>':
       `<div class="m-grants">${toggle('m-memory-'+w,'本客户端记忆',p.memory)}${toggle('m-web-'+w,'联网搜索',p.search)}${writer?toggle('m-command-'+w,'实验时执行命令',p.commands):''}</div>`;
     return `<section class="m-config-group">
       <h3>${avatar(w)}${titles[w]}</h3><div id="m-select-${w}" class="m-selectors">${selectors(w)}</div>
       ${writer?`<input class="m-expertise" maxlength="240" id="m-skill-${w}" value="${esc(p.specialty)}" placeholder="擅长的方向" aria-label="${titles[w]}的专长">`:''}
       ${powers}${w==='scribe'?'':`<div class="m-history" id="m-history-${w}"></div>`}</section>`;
   }).join('');
   dialog({title:'研讨全局设置',icon:'settings',wide:true,cancel:'取消',ok:'保存设置',
     content:`<div class="m-form-scroll">
       <div class="m-form-caption"><p>仅用于新建研讨。记忆与历史分别授权，Codex 和 Gemini 不能互查历史。</p>
       <div id="m-check-status" aria-live="polite">${connectionControl()}</div></div>
       <p class="m-muted m-history-hint">${historyHint()}</p>
       <div id="m-form">${form}<section class="m-config-group m-resources">
         ${toggle('m-experiments','允许主持人派发实验',cfg.experiments)}
         ${field('m-gpu','显卡与资源范围','留空表示未授权显卡',cfg.gpu)}
         <p class="m-muted">主持人只能派给已授权执行命令的讨论者。每场确认后生效，执行仍受客户端沙箱和本机权限限制。</p>
       </section></div></div>`,
     run:async()=>{
       for(const w of people){
         const p=cfg.people[w];
         p.effort=$('m-effort-'+w).value;
         if(w!=='scribe'){p.memory=$('m-memory-'+w).checked;p.search=$('m-web-'+w).checked;p.history=$('m-history-'+w).readScope()}
         if($('m-command-'+w)){p.commands=$('m-command-'+w).checked;p.specialty=$('m-skill-'+w).value.trim()}
       }
       cfg.experiments=$('m-experiments').checked;cfg.gpu=cfg.experiments?$('m-gpu').value.trim():'';
       await call('defaults',{config:cfg});await sync(true);toast('已保存新研讨的默认设置');
     }});
   modal.classList.add('m-config');modal.scrollTop=0;qs('.m-form-scroll',modal).scrollTop=0;
   $('m-gpu').maxLength=300;
   $('m-gpu').disabled=!cfg.experiments;
   $('m-experiments').onchange=()=>{$('m-gpu').disabled=!$('m-experiments').checked};
   for(const w of people){
     const row=$('m-select-'+w);
     if(w!=='scribe')historyEditor(w,cfg.people[w]);
     row.onchange=event=>{
       const p=cfg.people[w];
       const previous=p.provider;
       p.provider=$('m-provider-'+w).value;p.model=$('m-model-'+w).value;p.effort=$('m-effort-'+w).value;
       if(w!=='scribe'&&previous!==p.provider){p.history={};historyEditor(w,p)}
       if(!event.target.id.startsWith('m-effort-'))row.innerHTML=selectors(w);
     };
   }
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
     input.value=aside.value='';quote=sideQuote=null;views.delete(id);archived=false;
     if(result.cleanupFailed)toast('研讨已删除，部分工作文件或客户端记录未清理。',true);
     select(rooms.find(r=>r.id!==id&&!r.archived)?.id||'');
   }
   await sync(true);
 }
 function insert(text){
   input.setRangeText(text,input.selectionStart,input.selectionEnd,'end');
   input.focus();remember();sizeInput(input);compose();
 }
 async function act(op,el){
   const ds=el?.dataset||{},mid=Number(ds.mid);
   if(op!=='more')$('m-menu').hidden=true;
   switch(op){
    case 'enter':
      activate();await call('select',{mode:'seminar'});await sync(true);input.focus();return;
    case 'new':return create();
    case 'select':
      if(ds.rid!==id){select(ds.rid);await call('select',{mode:'seminar'});await sync(true)}
      close();return;
    case 'settings':return editDefaults();
    case 'history':if(data&&!room()?.archived)return editHistory();return;
    case 'connection':await call('check_gemini');await sync();return;
    case 'filter':
      $('m-filter').hidden=!$('m-filter').hidden;$('m-q').value='';list();
      if(!$('m-filter').hidden)$('m-q').focus();return;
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
      $('m-find').hidden=!$('m-find').hidden;$('m-search').value='';find();
      if(!$('m-find').hidden){$('m-search').focus()}return;
    case 'prev':return find(-1);
    case 'next':return find(1);
    case 'bottom':return bottom();
    case 'jump':return jump(Number(ds.seq));
    case 'rail':
      if(small())frame.classList.add('details-hidden');
      frame.classList.toggle('rail-hidden');return;
    case 'panel':
      if(small())frame.classList.add('rail-hidden');
      frame.classList.toggle('details-hidden');panel();return;
    case 'close':return close();
    case 'tab':tabTo(ds.tab);if(tab==='stats')await sync(false,'',true);return;
    case 'refresh':return sync(false,'',true);
    case 'view':views.set(id,ds.view);header();timeline(true);return;
    case 'example':return insert((input.value&&!/\s$/.test(input.value)?'\n':'')+ds.text);
    case 'adjust':close();if(live()&&!input.value)insert('@主持人 ');input.focus();return;
    case 'mention':return insert('@'+handles[ds.who]+' ');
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
      await call('start',{revision:Number(ds.revision)});tab='minutes';await sync(true);bottom();return;
    case 'stop':await call('stop');await sync(true);toast('本场已停止');return;
    case 'resume':case 'retry':{
      const tid=Number(ds.tid);
      const risky=op==='retry'?taskMap.get(tid)?.kind==='experiment':turns.some(t=>t.state==='paused'&&taskMap.get(t.id)?.kind==='experiment');
      const go=async()=>{await call(op,{id:tid});await sync(true)};
      if(risky)return dialog({title:'重新执行实验任务？',icon:'demo',content:'<p>中断前的命令可能已经执行。请核对进度，避免重复操作。</p>',ok:'继续',cancel:'取消',run:go});
      return go();
    }
    case 'report':return report();
    case 'export':return download(ds.kind);
   }
 }
 function keydown(e,mod){
   if(mod&&['n','k',',','f'].includes(e.key.toLowerCase())){
     e.preventDefault();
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
 input.addEventListener('input',()=>{remember();sizeInput(input);compose()});
 aside.addEventListener('input',()=>{remember();sizeInput(aside);renderSide()});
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
