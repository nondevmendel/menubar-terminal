/* Docs browser + editor for gs-docs. Docs ▾ (top bar) opens a search + tree
   dropdown over the left pane; opening a doc shows it in the left pane in place
   of the board (← Board returns). Backend: docs.py, /api/docs/*. */
(function(){
var shownQ=null,docs=[],cur=-1,treeData=null,expanded={},searchT=null,pendingConfirm=null,st={};
function el(id){return document.getElementById(id);}
function h(s){return String(s==null?'':s).replace(/[&<>"']/g,function(c){return {'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c];});}
function getJ(u){return fetch(u,{cache:'no-store'}).then(function(r){return r.json().then(function(j){if(!r.ok)throw new Error(j.error||r.status);return j;});});}
function postJ(u,b){return fetch(u,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(b)})
  .then(function(r){return r.json().then(function(j){if(!r.ok)throw new Error(j.error||r.status);return j;});});}
function ls(k,v){try{if(v===undefined)return JSON.parse(localStorage.getItem(k)||'null');
  if(v===null)localStorage.removeItem(k);else localStorage.setItem(k,JSON.stringify(v));}catch(e){return null;}}
function openUrl(u){try{window.webkit.messageHandlers.openUrl.postMessage(u);}catch(e){window.open(u,'_blank');}}
function toClipboard(t){try{window.webkit.messageHandlers.copy.postMessage(t);}catch(e){try{navigator.clipboard.writeText(t).catch(function(){});}catch(e2){}}}

/* ── DOM ── */
function build(){
  var btn=document.createElement('button');btn.className='bar-btn drop-btn';btn.id='docs-btn';btn.title='Docs (gs-docs)';
  btn.textContent='Docs ▾';var pb=el('proj-btn');pb.parentNode.insertBefore(btn,pb.nextSibling);
  btn.onclick=function(e){e.stopPropagation();toggleDrop();};
  var dp=document.createElement('div');dp.id='dp';
  dp.innerHTML='<div id="dp-head">Docs</div><input id="dp-q" type="text" placeholder="Search titles and text…" spellcheck="false">'+
    '<div id="dp-list"></div>';
  el('left').appendChild(dp);
  var v=document.createElement('div');v.id='docs';
  v.innerHTML='<div id="dv-bar"><button id="dv-back" title="Back to the board">← Board</button><div id="dv-tabs"></div>'+
    '<button id="dv-edit-btn">Edit</button><button id="dv-save" class="pri">Save</button>'+
    '<button id="dv-cancel">Cancel</button><button id="dv-push" title="git push gs-docs">Push</button></div>'+
    '<div id="dv-msg"></div><div id="dv-confirm"><span id="dv-ctext"></span><button id="dv-cyes"></button><button id="dv-cno"></button></div>'+
    '<div id="dv-body"><article id="dv-render"></article><textarea id="dv-ta" spellcheck="false"></textarea></div>';
  el('left').appendChild(v);
  el('dp-q').addEventListener('input',function(){clearTimeout(searchT);searchT=setTimeout(runSearch,200);});
  el('dp-q').addEventListener('keydown',function(e){
    if(e.key!=='Enter')return;clearTimeout(searchT);
    var first=function(){var f=el('dp-list').querySelector('[data-open]');if(f)openDoc(f.dataset.open,+f.dataset.line||0);};
    if(shownQ===el('dp-q').value.trim())first();else runSearch().then(first);});
  el('dp-list').addEventListener('click',function(e){
    var c=e.target.closest('[data-toggle]');
    if(c&&(e.target.closest('.dt-car')||!c.dataset.open)){expanded[c.dataset.toggle]=!expanded[c.dataset.toggle];renderTree();return;}
    var o=e.target.closest('[data-open]');if(o)openDoc(o.dataset.open,+o.dataset.line||0);
  });
  el('dv-back').onclick=function(){showView(false);};
  el('dv-tabs').addEventListener('click',function(e){
    var x=e.target.closest('[data-close]');if(x){e.stopPropagation();closeDoc(+x.dataset.close);return;}
    var t=e.target.closest('[data-i]');if(t){cur=+t.dataset.i;persistTabs();showDoc();}
  });
  el('dv-edit-btn').onclick=function(){var d=docs[cur];if(!d)return;d.editing=true;if(d.draft==null)d.draft=d.text;showDoc();el('dv-ta').focus();};
  el('dv-save').onclick=save;
  el('dv-cancel').onclick=function(){var d=docs[cur];if(!d)return;
    if(dirty(d))ask('Discard your unsaved changes to this doc?','Discard',function(){discard(d);});else{d.editing=false;d.draft=null;showDoc();}};
  el('dv-push').onclick=push;
  el('dv-cyes').onclick=function(){var f=pendingConfirm;hideConfirm();if(f)f();};
  el('dv-cno').onclick=hideConfirm;
  var ta=el('dv-ta');
  ta.addEventListener('input',function(){var d=docs[cur];if(!d)return;d.draft=ta.value;markDirty();saveDraft(d);});
  ta.addEventListener('keydown',editorKeys);
  el('dv-render').addEventListener('click',onRenderClick);
  document.addEventListener('mousedown',function(e){
    if(el('dp').classList.contains('open')&&!e.target.closest('#dp,#docs-btn'))toggleDrop(false);},true);
  document.addEventListener('keydown',function(e){if(e.key==='Escape'&&el('dp').classList.contains('open'))toggleDrop(false);});
}

/* ── dropdown: tree + search ── */
function toggleDrop(on){
  var dp=el('dp');on=on===undefined?!dp.classList.contains('open'):on;
  if(on&&window.closeDrops)window.closeDrops();
  dp.classList.toggle('open',on);el('docs-btn').classList.toggle('active',on);
  if(on){el('dp-q').focus();el('dp-q').select();if(el('dp-q').value.trim().length>=2)runSearch();else loadTree();}
}
function loadTree(){
  getJ('/api/docs/tree').then(function(t){treeData=t;if(el('dp-q').value.trim().length<2)renderTree();})
    .catch(function(e){el('dp-list').innerHTML='<div class="dp-empty">Could not read docs: '+h(e.message)+'</div>';});
}
function nodeHtml(n,key,depth){
  var kids=n.children&&n.children.length,open=!!expanded[key],pad=(8+depth*14)+'px';
  var car=kids?'<span class="dt-car">'+(open?'▾':'▸')+'</span>':'<span class="dt-car"></span>';
  var s='<div class="dt-row'+(n.folder?' dt-folder':'')+'" style="padding-left:'+pad+'"'+(kids?' data-toggle="'+h(key)+'"':'')+
    (n.path?' data-open="'+h(n.path)+'" title="'+h(n.path)+'"':'')+'>'+car+'<span class="dt-t">'+h(n.title)+'</span></div>';
  if(kids&&open)n.children.forEach(function(c,i){s+=nodeHtml(c,key+'/'+i,depth+1);});
  return s;
}
function renderTree(){
  if(!treeData)return;shownQ=null;var s='';
  if(docs.length){s+='<div class="dt-sec">Open</div>'+docs.map(function(d){
    return '<div class="dt-row" style="padding-left:8px" data-open="'+h(d.path)+'" title="'+h(d.path)+'"><span class="dt-car">'+
      (dirty(d)?'<b class="dv-dot">●</b>':'')+'</span><span class="dt-t">'+h(d.title)+'</span></div>';}).join('');}
  treeData.sections.forEach(function(sec,si){
    var key='s'+si;if(expanded[key]===undefined)expanded[key]=!sec.extra;
    if(sec.title)s+='<div class="dt-sec" data-toggle="'+key+'">'+(expanded[key]?'▾ ':'▸ ')+h(sec.title)+'</div>';
    if(expanded[key]||!sec.title)sec.children.forEach(function(n,i){s+=nodeHtml(n,key+'/'+i,0);});
  });
  el('dp-list').innerHTML=s||'<div class="dp-empty">No docs found in '+h(treeData.root)+'</div>';
}
function runSearch(){
  var q=el('dp-q').value.trim();
  if(q.length<2){shownQ=null;if(treeData)renderTree();else loadTree();return Promise.resolve();}
  return getJ('/api/docs/search?q='+encodeURIComponent(q)).then(function(hits){
    if(el('dp-q').value.trim()!==q)return;shownQ=q;
    var re=new RegExp('('+q.replace(/[.*+?^${}()|[\]\\]/g,'\\$&')+')','ig');
    el('dp-list').innerHTML=hits.length?hits.map(function(x){
      return '<div class="ds-hit" data-open="'+h(x.path)+'" data-line="'+x.line+'"><div class="ds-t">'+h(x.title).replace(re,'<mark>$1</mark>')+
        '</div><div class="ds-p">'+h(x.path)+'</div>'+(x.snippet?'<div class="ds-s">'+h(x.snippet).replace(re,'<mark>$1</mark>')+'</div>':'')+'</div>';
    }).join(''):'<div class="dp-empty">No matches</div>';
  }).catch(function(e){el('dp-list').innerHTML='<div class="dp-empty">'+h(e.message)+'</div>';});
}

/* ── open docs (tabs) ── */
function dirty(d){return d.draft!=null&&d.draft!==d.text;}
function persistTabs(){ls('docsTabs',docs.map(function(d){return d.path;}));ls('docsCur',cur);}
function saveDraft(d){clearTimeout(d._t);d._t=setTimeout(function(){ls('docsDraft:'+d.path,dirty(d)?{draft:d.draft,hash:d.hash}:null);},300);}
function openDoc(path,line,quiet){
  toggleDrop(false);
  var i=docs.findIndex(function(d){return d.path===path;});
  if(i<0){docs.push({path:path,title:path.split('/').pop(),text:null,hash:null,draft:null,editing:false});i=docs.length-1;}
  cur=i;if(!quiet)showView(true);
  var d=docs[i];d.line=line||0;persistTabs();
  if(d.text==null)return load(d).then(showDoc);
  showDoc();return Promise.resolve();
}
function load(d){
  return getJ('/api/docs/read?path='+encodeURIComponent(d.path)).then(function(r){
    d.text=r.text;d.hash=r.hash;d.title=r.title;d.err=null;
    var saved=ls('docsDraft:'+d.path);
    if(saved&&saved.draft!==r.text){d.draft=saved.draft;d.editing=true;
      if(saved.hash!==r.hash){d.hash=saved.hash;d.stale=true;}}
  }).catch(function(e){d.err=e.message;d.text='';});
}
function closeDoc(i){
  var d=docs[i];
  var go=function(){ls('docsDraft:'+d.path,null);docs.splice(i,1);if(cur>=docs.length)cur=docs.length-1;else if(cur>i)cur--;
    persistTabs();if(!docs.length)showView(false);else showDoc();};
  if(dirty(d)){cur=i;showDoc();ask('Close "'+d.title+'" and lose your unsaved changes?','Discard and close',go);}else go();
}
function discard(d){d.draft=null;d.editing=false;d.stale=false;ls('docsDraft:'+d.path,null);showDoc();}
function showView(on){
  el('docs').classList.toggle('on',on);
  if(on){refreshStatus();if(!docs.length)toggleDrop(true);}
}
function renderTabs(){
  el('dv-tabs').innerHTML=docs.map(function(d,i){
    return '<span class="dv-tab'+(i===cur?' on':'')+'" data-i="'+i+'" title="'+h(d.path)+'">'+(dirty(d)?'<b class="dv-dot">●</b>':'')+
      '<span class="dv-tt">'+h(d.title)+'</span><span class="dv-x" data-close="'+i+'">×</span></span>';
  }).join('');
  el('docs-btn').classList.toggle('dirty',docs.some(dirty));
}
function markDirty(){renderTabs();var d=docs[cur];el('dv-save').disabled=!(d&&dirty(d));}
function msg(t,cls){var m=el('dv-msg');m.textContent=t||'';m.className=cls||'';m.title=t||'';}

/* ── view / edit ── */
function splitFm(t){var m=/^---\n([\s\S]*?)\n---\n?/.exec(t||'');return m?{fm:m[1],body:t.slice(m[0].length)}:{fm:'',body:t||''};}
function resolve(base,href){
  if(/^\//.test(href))return href.slice(1);
  var parts=base.split('/');parts.pop();
  href.split('/').forEach(function(p){if(p==='..')parts.pop();else if(p&&p!=='.')parts.push(p);});
  return parts.join('/');
}
function showDoc(){
  var d=docs[cur];renderTabs();hideConfirm();
  if(!d){el('dv-render').innerHTML='';return;}
  var ed=!!d.editing;
  el('docs').classList.toggle('editing',ed);
  el('dv-save').disabled=!dirty(d);
  msg(d.err?'Error: '+d.err:d.stale?'This file changed on disk since your draft was made — Save will be refused.':'',d.err||d.stale?'err':'');
  if(ed){var ta=el('dv-ta');if(ta.value!==d.draft)ta.value=d.draft==null?d.text:d.draft;return;}
  var p=splitFm(d.text),head='';
  if(p.fm){var meta={};p.fm.split('\n').forEach(function(l){var m=/^(\w+):\s*(.+)$/.exec(l);if(m)meta[m[1]]=m[2];});
    head='<div class="dv-meta"><span class="dv-path">'+h(d.path)+'</span>'+['type','owner','team','priority','verified'].filter(function(k){return meta[k];})
      .map(function(k){return '<span class="dv-chip">'+k+': '+h(meta[k])+'</span>';}).join('')+'</div>';}
  else head='<div class="dv-meta"><span class="dv-path">'+h(d.path)+'</span></div>';
  var html;
  if(window.marked&&window.DOMPurify)html=DOMPurify.sanitize(marked.parse(p.body,{gfm:true}));
  else html='<pre>'+h(p.body)+'</pre>';
  var r=el('dv-render');r.innerHTML=head+html;
  r.querySelectorAll('img[src]').forEach(function(img){var s=img.getAttribute('src');
    if(!/^(https?:|data:)/.test(s))img.src='/api/docs/raw?path='+encodeURIComponent(resolve(d.path,s.split('#')[0]));});
  r.scrollTop=0;
  if(d.line){var q=p.body.split('\n')[Math.max(0,d.line-1-(d.text.split('\n').length-p.body.split('\n').length))]||'';
    d.line=0;q=q.replace(/[#*`>\-\[\]]/g,'').trim().slice(0,40);
    if(q){var w=document.createTreeWalker(r,NodeFilter.SHOW_TEXT),n;
      while((n=w.nextNode()))if(n.nodeValue.indexOf(q)>=0){n.parentElement.scrollIntoView({block:'center'});n.parentElement.classList.add('dv-hl');break;}}}
}
function onRenderClick(e){
  var a=e.target.closest('a[href]');if(!a)return;
  var href=a.getAttribute('href');e.preventDefault();
  if(/^(https?:|mailto:)/.test(href)){openUrl(href);return;}
  if(href[0]==='#'){var t=document.getElementById(href.slice(1));if(t)t.scrollIntoView();return;}
  var path=resolve(docs[cur].path,href.split('#')[0]);
  if(/\.md$/i.test(path))openDoc(path);
}
function editorKeys(e){
  var ta=e.target;if(!e.metaKey){if(e.key==='Tab'){e.preventDefault();document.execCommand('insertText',false,'  ');}return;}
  var k=e.key.toLowerCase();
  if(k==='s'){e.preventDefault();e.stopPropagation();save();}
  else if(k==='a'){e.preventDefault();ta.select();}
  else if(k==='z'){e.preventDefault();document.execCommand(e.shiftKey?'redo':'undo');}
  else if(k==='x'){e.preventDefault();var s=ta.value.substring(ta.selectionStart,ta.selectionEnd);
    if(s){toClipboard(s);document.execCommand('delete');}}
}
function save(){
  var d=docs[cur];if(!d||!dirty(d))return;
  msg('Saving…');el('dv-save').disabled=true;
  postJ('/api/docs/save',{path:d.path,text:d.draft,hash:d.hash}).then(function(r){
    ls('docsDraft:'+d.path,null);d.draft=null;d.editing=false;d.stale=false;d.text=null;
    st=r;updatePush();
    return load(d).then(function(){showDoc();msg(r.error||r.message,r.error?'err':'ok');});
  }).catch(function(e){
    el('dv-save').disabled=false;msg(e.message,'err');
    if(/changed on disk/.test(e.message))ask('Not saved: the file changed on disk. Copy your text to the clipboard?','Copy my text',function(){
      toClipboard(d.draft);ask('Your text is on the clipboard. Reload the doc from disk (drops your draft here)?','Reload',function(){
        ls('docsDraft:'+d.path,null);d.draft=null;d.editing=false;d.stale=false;d.text=null;load(d).then(showDoc);});});
  });
}
function refreshStatus(){getJ('/api/docs/status').then(function(r){st=r;updatePush();}).catch(function(){});}
function updatePush(){
  var b=el('dv-push'),n=st.ahead;
  b.textContent=n?'Push ↑'+n:'Push';b.title='git push gs-docs ('+(st.branch||'?')+')'+(st.upstream?'':' — no upstream branch');
  b.classList.toggle('pri',!!n);
}
function push(){
  msg('Pushing '+(st.branch||'')+'…');el('dv-push').disabled=true;
  postJ('/api/docs/push',{}).then(function(r){st=r;updatePush();
    msg(r.ok?'Pushed '+r.branch:'Push failed: '+r.output,r.ok?'ok':'err');
  }).catch(function(e){msg(e.message,'err');}).then(function(){el('dv-push').disabled=false;});
}
function ask(text,yes,fn){pendingConfirm=fn;el('dv-ctext').textContent=text;el('dv-cyes').textContent=yes;
  el('dv-cno').textContent='Cancel';el('dv-confirm').classList.add('on');}
function hideConfirm(){pendingConfirm=null;el('dv-confirm').classList.remove('on');}

build();
/* restore the tabs open last time (not the view itself: the board stays in front) */
(ls('docsTabs')||[]).forEach(function(p){docs.push({path:p,title:p.split('/').pop(),text:null,hash:null,draft:null,editing:false});});
cur=Math.min(+ls('docsCur')||0,docs.length-1);
Promise.all(docs.map(load)).then(function(){renderTabs();if(cur>=0)showDoc();});
window.docsOpen=openDoc;
})();
