'use strict';
// Messages are untrusted. No raw HTML, automatic image loads or external renderer.
window.DeskMarkdown=(()=>{
 const md=window.markdownit({html:false,breaks:true});
 const esc=md.utils.escapeHtml, rules=md.renderer.rules;
 md.validateLink=href=>{
   if(!/^https?:\/\//i.test(href))return false;
   try{
     const url=new URL(href);
     return ['https:','http:'].includes(url.protocol)&&!url.username&&!url.password;
   }catch{return false}
 };
 function link(href,named){
   const url=new URL(href),host=named?url.hostname:'';
   return '<a href="'+esc(url.href)+'" title="'+esc(url.href)+'" rel="noreferrer noopener"'+
      (host?' data-host="'+esc(host)+'"':'')+'>';
 }
 rules.link_open=(tokens,i,options,env)=>{
   env.inLink=true;
   return link(tokens[i].attrGet('href'),tokens[i].markup!=='autolink');
 };
 rules.link_close=(tokens,i,options,env)=>{env.inLink=false;return '</a>'};
 // Match the complete address before validation. Partial matches can otherwise
 // turn the username of a rejected URL into a clickable hostname.
 rules.text=(tokens,i,options,env)=>{
   const text=tokens[i].content;
   if(env.inLink||!text.includes('://'))return esc(text);
   let at=0,html='';
   for(const m of text.matchAll(/https?:\/\/[^\s<>"'，。；！？、）】)\]]+/gi)){
     if(/[\w"'=]/.test(text[m.index-1]||''))continue;
     const address=m[0].replace(/[.,;!?]+$/,'');
     if(!md.validateLink(address))continue;
     html+=esc(text.slice(at,m.index))+link(address,false)+esc(address)+'</a>';
     at=m.index+address.length;
   }
   return html+esc(text.slice(at));
 };
 rules.image=(tokens,i)=>esc(tokens[i].content||'图片');

 // Treat a Chinese character beside a pair of stars as a valid boundary even
 // when the bold phrase starts or ends in punctuation, e.g. 选**「保存」**即可.
 const cjk=/[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]/;
 md.inline.State=class extends md.inline.State{
   scanDelims(start,split){
     const d=super.scanDelims(start,split);
     if(this.src[start]==='*'&&d.length===2){
       const prev=this.src[start-1]||'',next=this.src[start+2]||'';
       if(cjk.test(prev)&&/\p{P}/u.test(next))d.can_open=true;
       if(cjk.test(next)&&/\p{P}/u.test(prev))d.can_close=true;
     }
     return d;
   }
 };

 // Parse TeX as tokens before Markdown consumes backslashes, emphasis or line
 // breaks. Fenced code and code spans already consume their own contents.
 const delimiters={'$$':'$$','\\[':'\\]','\\(':'\\)'};
 function formula(source,opener,display){
   const tex=source.trim(),end=delimiters[opener]||'$';
   try{
     const html=window.katex.renderToString(tex,{output:'mathml',displayMode:display,
        trust:false,throwOnError:true,strict:'ignore',maxExpand:600,maxSize:24});
     return '<span class="md-math'+(display?' md-display':'')+'" title="'+esc(tex)+'">'+html+'</span>';
   }catch{
     return '<code class="md-tex-source">'+esc(opener+source+end)+'</code>';
   }
 }
 md.inline.ruler.before('escape','tex',(s,silent)=>{
   const {src,pos,posMax}=s;
   if(src[pos]!=='$'&&src[pos]!=='\\')return false;
   const pair=src.slice(pos,pos+2);
   const open=delimiters[pair]?pair:src[pos]==='$'?'$':'';
   if(!open)return false;
   const close=delimiters[open]||'$',start=pos+open.length;
   if(open==='$'&&/\s/.test(src[start]))return false;
   for(let n=start;n<posMax;n++){
     if(open==='$'&&src[n]==='\n')break;
     if(src.startsWith(close,n)&&n+close.length<=posMax){
       if(n===start || open==='$'&&(/\s/.test(src[n-1])||/\d/.test(src[n+1])))return false;
       if(!silent){
         const token=s.push('tex','',0);
         token.markup=open;
         token.content=src.slice(start,n);
       }
       s.pos=n+close.length;
       return true;
     }
     if(src[n]==='\\')n++;
   }
   return false;
 });
 md.block.ruler.before('fence','tex_block',(s,line,end,silent)=>{
   if(s.sCount[line]-s.blkIndent>=4)return false;
   const first=s.bMarks[line]+s.tShift[line],open=s.src.slice(first,first+2);
   if(open!=='$$'&&open!=='\\[')return false;
   const close=delimiters[open];
   for(let n=line;n<end;n++){
     if(s.isEmpty(n)||s.sCount[n]<s.blkIndent)break;
     const part=s.src.slice(n===line?first+2:s.bMarks[n]+s.tShift[n],s.eMarks[n]).trimEnd();
     if(!part.includes(close))continue;
     if(part.indexOf(close)!==part.length-2)return false;
     if(silent)return true;
     const token=s.push('tex','',0);
     token.block=true;
     token.markup=open;
     token.map=[line,n+1];
     token.content=s.getLines(line,n+1,s.blkIndent,false).trim().slice(2,-2);
     s.line=n+1;
     return true;
   }
   return false;
 },{alt:['paragraph','blockquote','list']});
 rules.tex=(tokens,i)=>{
   const t=tokens[i];
   return formula(t.content,t.markup,t.markup!=='$'&&t.markup!=='\\(');
 };

 // Keep tables and long code inside the message. Cell alignment uses local
 // classes so that the window's strict style policy stays intact.
 rules.table_open=()=>'<div class="md-table" tabindex="0" role="region" aria-label="表格"><table>';
 rules.table_close=()=>'</table></div>\n';
 rules.th_open=rules.td_open=(tokens,i)=>{
   const t=tokens[i],align=/^text-align:(center|right|left)$/.exec(t.attrGet('style'));
   return '<'+t.tag+(align?' class="md-'+align[1]+'"':'')+'>';
 };
 rules.fence=rules.code_block=(tokens,i)=>{
   const t=tokens[i],lang=(t.info||'').trim().split(/\s+/)[0];
   const label=/^[a-zA-Z0-9_+#.-]{1,32}$/.test(lang)?'<div class="md-lang">'+esc(lang)+'</div>':'';
   return '<div class="md-code">'+label+'<pre tabindex="0"><code>'+esc(t.content)+'</code></pre></div>\n';
 };

 // Polling updates progress frequently, but almost all message bodies stay
 // the same. Bound the in-memory cache and discard it on switch or lock.
 const cache=new Map();
 let size=0;
 function clear(){cache.clear();size=0}
 function render(text){
   if(cache.has(text))return cache.get(text);
   let html;
   try{html=md.render(text).trimEnd()}
   catch{return '<div class="md-plain">'+esc(text)+'</div>'}
   const cost=text.length+html.length;
   if(cost<=2000000){
     while(size+cost>2000000||cache.size>=256){
       const key=cache.keys().next().value;
       size-=key.length+cache.get(key).length;
       cache.delete(key);
     }
     cache.set(text,html);size+=cost;
   }
   return html;
 }
 function inline(text){
   try{return md.renderInline(text).replaceAll('<br>\n','<br>')}
   catch{return esc(text)}
 }

 // Search rendered text, never markup or link attributes. A TeX source hit
 // selects its whole formula without splitting the MathML tree.
 function highlight(root,query){
   for(const mark of root.querySelectorAll('.msg-body mark')){
     const parent=mark.parentNode;
     mark.replaceWith(...mark.childNodes);
     parent.normalize();
   }
   if(!query)return;
   const pattern=new RegExp(query.replace(/[.*+?^${}()|[\]\\]/g,'\\$&'),'gi');
   for(const body of root.querySelectorAll('.msg-body')){
     const walker=document.createTreeWalker(body,NodeFilter.SHOW_TEXT);
     const matches=[];
     for(let node;node=walker.nextNode();){
       if(!node.parentElement.closest('.md-math')&&node.data.search(pattern)>=0)matches.push(node);
     }
     for(const node of matches){
       const parts=document.createDocumentFragment();
       let start=0;
       for(const m of node.data.matchAll(pattern)){
         const mark=document.createElement('mark');
         mark.textContent=m[0];
         parts.append(node.data.slice(start,m.index),mark);
         start=m.index+m[0].length;
       }
       parts.append(node.data.slice(start));
       node.replaceWith(parts);
     }
     for(const math of body.querySelectorAll('.md-math')){
       if(math.title.search(pattern)<0)continue;
       const mark=document.createElement('mark');
       mark.append(...math.childNodes);
       math.append(mark);
     }
   }
 }
 return {render,inline,highlight,clear};
})();
