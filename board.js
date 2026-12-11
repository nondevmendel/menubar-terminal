/* Kanban board view. Loaded by terminal.html; uses its globals:
   tabs, sw(), ntAttach(), esc(), _resizeActive(). */
(function(){
var COLS=[['backlog','Todo'],['active','In progress'],['done','Done']];
/* Working and Waiting share the In progress column; the card's colour tells them apart
   (green = Claude working, orange = waiting on you — same as the tab dots). */
function colOf(c){return (c.column==='working'||c.column==='waiting')?'active':c.column;}
var ICO={work:'<svg class="ico" width="12" height="12" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round"><path d="M3 14V3.5L9 2v12M9 6h4v8M1.5 14h13M5 5.5h1.5M5 8h1.5M5 10.5h1.5M11 8.5h.5M11 11h.5"/></svg>',person:'<svg class="ico" width="12" height="12" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round"><circle cx="8" cy="5.5" r="2.5"/><path d="M3 14c.6-2.8 2.6-4.2 5-4.2s4.4 1.4 5 4.2"/></svg>',cal:'<svg class="ico" width="12" height="12" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round"><rect x="2.5" y="3.5" width="11" height="10" rx="1.5"/><path d="M2.5 6.5h11M5.5 2v3M10.5 2v3"/></svg>'};
ICO.mail='<svg class="ico" width="12" height="12" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round"><rect x="1.5" y="3.5" width="13" height="9" rx="1.5"/><path d="M2 4.5l6 4.5 6-4.5"/></svg>';ICO.spark='<svg class="ico" width="12" height="12" viewBox="0 0 16 16" fill="currentColor"><path d="M8 1.5l1.6 4.9 4.9 1.6-4.9 1.6L8 14.5l-1.6-4.9L1.5 8l4.9-1.6z"/></svg>';
var SRC_ICON={issue:ICO.work,personal:ICO.person,email:ICO.mail,session:ICO.spark};
function srcKey(c){return c.scope==='personal'?'personal':c.source;}   /* personal issues get their own toggle + icon */
/* leaving an empty date box puts the ##/##/#### placeholder back */
document.addEventListener('focusout',function(e){
  if(e.target.classList&&e.target.classList.contains('bd-duein')&&!e.target.value){e.target.type='text';e.target.readOnly=true;}
});
/* a date picked in a card's due box saves straight to GitHub */
document.addEventListener('change',function(e){
  if(!e.target.classList||!e.target.classList.contains('bd-duein'))return;
  var c=cards.find(function(x){return x.id===e.target.dataset.id;});
  if(c&&(e.target.value||'')!==(c.due||''))saveDue(c,e.target.value||'');
});
var prefs={fields:{},group:'status',sort:'priority',sources:{issue:true,personal:true,email:true,session:true},filters:{}};
var GROUP_ORDER=['team','priority','project','stakeholder','status','other'];
var repoLabels=[],setGroups={},filterGroups={},filterNames=[],fmenuGroup=null,fmenuMode='filter',selected={};
var lastSel=null;
function selIds(){return Object.keys(selected);}
var cards=[],timer=null,openIds={},editingId=null,renderWaiting=false;

function el(id){return document.getElementById(id);}
function api(path,body){
  return fetch(path,body===undefined?{}:{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)})
    .then(function(r){return r.json().catch(function(){return {};});});
}
function savePrefs(){api('/api/board/prefs',prefs);}

function build(){
  var b=document.createElement('div');b.id='board';
  b.innerHTML=
    '<div id="bd-tools">'+
      '<span id="bd-filters"><button id="bd-fbtn">Filter ▾</button><span id="bd-fchips"></span></span>'+
      '<span class="bd-sortw" title="What the columns show"><svg width="14" height="14" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5"><rect x="2" y="3" width="3" height="10" rx="1"/><rect x="6.5" y="3" width="3" height="7" rx="1"/><rect x="11" y="3" width="3" height="5" rx="1"/></svg><select id="bd-group">'+
        '<option value="status">Status</option>'+
        '<option value="due">Due date</option><option value="priority">Priority</option>'+
        '<option value="team">Team</option></select></span>'+
      '<span class="bd-sortw" title="Sort"><svg width="14" height="14" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><path d="M5 13V3M2.5 5.5L5 3l2.5 2.5"/><path d="M11 3v10M8.5 10.5L11 13l2.5-2.5"/></svg><select id="bd-sort">'+
        '<option value="priority">Priority</option><option value="newest">Newest</option>'+
        '<option value="oldest">Oldest</option><option value="updated">Updated</option>'+
        '<option value="team">Team</option></select></span>'+
      '<button class="bd-chip" data-src="issue" title="Work tasks (gs-tasks)">'+ICO.work+'</button>'+
      '<button class="bd-chip" data-src="personal" title="Personal tasks (mr-personal)">'+ICO.person+'</button>'+
      '<button class="bd-chip" data-src="email" title="Starred emails">'+ICO.mail+'</button>'+
      '<button class="bd-chip" data-src="session" title="Claude app sessions">'+ICO.spark+'</button>'+
      '<span class="bd-sep"></span><button id="bd-eye" title="Show or hide card fields"><svg class="ico" width="14" height="14" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round"><path d="M1.5 8s2.4-4.5 6.5-4.5S14.5 8 14.5 8 12.1 12.5 8 12.5 1.5 8 1.5 8z"/><circle cx="8" cy="8" r="2"/></svg></button>'+
      '<button id="bd-refresh" title="Refresh issues from GitHub">↻</button>'+
    '</div><div id="bd-bulk"><span id="bd-bulk-n"></span><button id="bd-bulk-set">Set ▾</button>'+
    '<button id="bd-bulk-clear">Clear selection</button><span id="bd-bulk-msg"></span></div>'+
    '<div id="bd-fmenu"></div><div id="bd-fieldmenu"></div><div id="bd-cols"></div>';
  el('left').appendChild(b);
  /* board status (issues age, start messages, GitHub errors) lives in the bottom stats bar */
  var st=document.createElement('span');st.id='bd-status';st.title='When the GitHub task list was last read';
  var sep=document.createElement('span');sep.className='stat-sep';sep.textContent='│';
  var up=el('s-uptime');up.parentNode.insertBefore(sep,up.nextSibling);sep.parentNode.insertBefore(st,sep.nextSibling);
  el('bd-eye').onclick=function(e){e.stopPropagation();var m=el('bd-fieldmenu');if(m.classList.contains('on')){m.classList.remove('on');return;}
    var r=this.getBoundingClientRect(),br=el('board').getBoundingClientRect();
    m.style.top=(r.bottom-br.top+4)+'px';m.style.left=Math.max(4,Math.min(r.left-br.left,br.width-200))+'px';
    m.innerHTML='<div class="fm-head">Show on cards</div>'+FIELDS.map(function(f){
      return '<label class="fm-check"><input type="checkbox" data-field="'+f[0]+'"'+(fieldOn(f[0])?' checked':'')+'> '+f[1]+'</label>';}).join('');
    m.classList.add('on');};
  el('bd-fieldmenu').addEventListener('mousedown',function(e){e.stopPropagation();});
  el('bd-fieldmenu').addEventListener('change',function(e){
    var k=e.target.dataset.field;if(!k)return;prefs.fields[k]=e.target.checked;savePrefs();syncTools();render(true);});
  document.addEventListener('mousedown',function(){el('bd-fieldmenu').classList.remove('on');});
  el('bd-group').onchange=function(){prefs.group=this.value;savePrefs();render(true);};
  el('bd-sort').onchange=function(){prefs.sort=this.value;savePrefs();render();};
  el('bd-fbtn').onclick=function(e){e.stopPropagation();if(el('bd-fmenu').classList.contains('on')&&fmenuMode==='filter')closeFmenu();else openFmenu(null,'filter');};
  el('bd-bulk-set').onclick=function(e){e.stopPropagation();if(el('bd-fmenu').classList.contains('on')&&fmenuMode==='bulk')closeFmenu();else openFmenu(null,'bulk');};
  el('bd-bulk-clear').onclick=function(){selected={};render(true);};
  el('bd-fchips').addEventListener('click',function(e){
    var g=e.target.closest('[data-clear]');if(!g)return;
    delete prefs.filters[g.dataset.clear];savePrefs();render();
  });
  el('bd-fmenu').addEventListener('click',function(e){
    e.stopPropagation();
    var it=e.target.closest('.fm-item');if(!it)return;
    if(it.dataset.back!==undefined){openFmenu(null,fmenuMode);return;}
    if(it.dataset.group!==undefined){openFmenu(it.dataset.group,fmenuMode);return;}
    if(it.dataset.val!==undefined&&fmenuMode==='bulk'){bulkSet(fmenuGroup,it.dataset.val);closeFmenu();return;}
    if(it.dataset.val!==undefined){
      if(it.dataset.val)prefs.filters[fmenuGroup]=it.dataset.val;else delete prefs.filters[fmenuGroup];
      savePrefs();closeFmenu();render();
    }
  });
  document.addEventListener('mousedown',function(e){
    if(el('bd-fmenu').classList.contains('on')&&!e.target.closest('#bd-fmenu,#bd-fbtn,#bd-bulk-set'))closeFmenu();
  });
  document.addEventListener('keydown',function(e){if(e.key==='Escape')closeFmenu();});
  Array.prototype.forEach.call(b.querySelectorAll('.bd-chip[data-src]'),function(ch){
    ch.onclick=function(){var s=ch.dataset.src;prefs.sources[s]=!prefs.sources[s];savePrefs();syncTools();render();};
  });
  el('bd-refresh').onclick=function(){load(true);};
  b.addEventListener('click',onClick);
  /* shift/cmd-click on a card selects it; stop the browser from also selecting text */
  b.addEventListener('mousedown',function(e){
    if((e.shiftKey||e.metaKey)&&e.target.closest('.bd-card')&&!e.target.closest('textarea,input'))e.preventDefault();
  });
  wireNotes(b);
}

function syncTools(){
  if(el('bd-eye'))el('bd-eye').classList.toggle('set',FIELDS.some(function(f){return !fieldOn(f[0]);})||fieldOn('due'));
  el('bd-sort').value=prefs.sort;el('bd-group').value=prefs.group;
  Array.prototype.forEach.call(document.querySelectorAll('.bd-chip[data-src]'),function(ch){
    ch.classList.toggle('on',!!prefs.sources[ch.dataset.src]);
  });
}

function priRank(c){var m=/^P(\d)$/.exec(c.priority||'');return m?+m[1]:9;}
function byPriority(a,b){
  return priRank(a)-priRank(b)||((a.number||1e9)-(b.number||1e9))||(b.updated-a.updated);
}
var SORTS={
  priority:byPriority,
  newest:function(a,b){return b.created-a.created||b.updated-a.updated;},
  oldest:function(a,b){return (a.created||9e15)-(b.created||9e15);},
  updated:function(a,b){return b.updated-a.updated;},
  team:function(a,b){
    var ta=a.team||'~',tb=b.team||'~';
    return ta<tb?-1:ta>tb?1:byPriority(a,b);
  }
};

function ago(ms){
  if(!ms)return '';
  var s=(Date.now()-ms)/1000;
  if(s<3600)return Math.max(1,Math.round(s/60))+'m';
  if(s<86400)return Math.round(s/3600)+'h';
  return Math.round(s/86400)+'d';
}

/* card fields the eye menu can show or hide (due date is off until turned on) */
var FIELDS=[['due','Due date'],['number','Issue number'],['priority','Priority'],['team','Team'],
  ['state','Working / waiting'],['folder','Folder & tab'],['age','Last updated'],['note','Notes'],['buttons','Buttons']];
function fieldOn(k){return k in prefs.fields?!!prefs.fields[k]:k!=='due';}
function cardHtml(c){
  var meta=[];
  if(editingId!==c.id&&!c.note&&fieldOn('note'))meta.push('<span class="bd-pen" data-act="note" title="Add a note">✎</span>');
  if(c.number&&fieldOn('number'))meta.push('#'+c.number);
  if(c.priority&&fieldOn('priority'))meta.push('<span class="bd-pri '+esc(c.priority)+'">'+esc(c.priority)+'</span>');
  if(c.team&&fieldOn('team'))meta.push('<span class="bd-team">'+esc(c.team)+'</span>');
  if(c.source==='session'&&c.cwd&&fieldOn('folder'))meta.push(esc(c.cwd.replace(/^\/Users\/[^/]+/,'~').split('/.claude/')[0]));
  if(c.tab&&fieldOn('folder'))meta.push((c.tabAlive?'▶ ':'⏹ ')+esc(c.tab));
  if(c.updated&&fieldOn('age'))meta.push(ago(c.updated));
    var noteHtml='',dueHtml='';
    /* due-date row, shown for every task while the toolbar's due toggle is on; empty = click to set */
    if(fieldOn('due')&&c.source==='issue'&&c.column!=='done'){var db=dueBucket(c);
      dueHtml='<div class="bd-duerow'+(db==='overdue'?' over':db==='today'?' today':'')+'">'+
        '<input type="'+(c.due?'date':'text')+'" placeholder="##/##/####" readonly class="bd-duein'+(c.due?'':' empty')+'" data-id="'+esc(c.id)+'" value="'+esc(c.due||'')+'" title="Due date — saved to GitHub">'+
        (c.due?'<b class="bd-dueclr" data-act="due-clear" title="Remove due date">✕</b>':'')+'</div>';}
  if(editingId===c.id){
    noteHtml='<div class="bd-noteedit"><textarea id="bd-note-ta" rows="3" placeholder="Reassigned to Andrea">'+esc(c.note||'')+'</textarea>'+
      '<div class="bd-btns"><button class="bd-btn go" data-act="note-save">Save</button><button class="bd-btn" data-act="note-cancel">Cancel</button>'+'</div></div>';
  }else if(c.note&&fieldOn('note')){
    noteHtml='<div class="bd-note" data-act="note" title="Edit note">✎ '+esc(c.note)+'</div>';
  }
  var btns=[];
  if(c.tab&&c.tabAlive)btns.push('<button class="bd-btn go" data-act="open" title="Open its terminal tab">Open</button>');
  else if(c.source==='session')btns.push('<button class="bd-btn go" data-act="import" title="Continue this chat in a terminal tab here (full history)">Import</button>');
  else if(c.source==='issue'||c.source==='email')btns.push('<button class="bd-btn go" data-act="start" title="Start a Claude session on this card">Start</button>');
  if(c.url)btns.push('<button class="bd-btn ic" data-act="url" title="Open on GitHub"><svg class="ico" width="13" height="13" viewBox="0 0 16 16" fill="currentColor"><path d="M8 0C3.58 0 0 3.58 0 8c0 3.54 2.29 6.53 5.47 7.59.4.07.55-.17.55-.38 0-.19-.01-.82-.01-1.49-2.01.37-2.53-.49-2.69-.94-.09-.23-.48-.94-.82-1.13-.28-.15-.68-.52-.01-.53.63-.01 1.08.58 1.23.82.72 1.21 1.87.87 2.33.66.07-.52.28-.87.51-1.07-1.78-.2-3.64-.89-3.64-3.95 0-.87.31-1.59.82-2.15-.08-.2-.36-1.02.08-2.12 0 0 .67-.21 2.2.82.64-.18 1.32-.27 2-.27.68 0 1.36.09 2 .27 1.53-1.04 2.2-.82 2.2-.82.44 1.1.16 1.92.08 2.12.51.56.82 1.27.82 2.15 0 3.07-1.87 3.75-3.65 3.95.29.25.54.73.54 1.48 0 1.07-.01 1.93-.01 2.2 0 .21.15.46.55.38A8.013 8.013 0 0016 8c0-4.42-3.58-8-8-8z"/></svg></button>');
  var st=c.column==='working'?' st-working':c.column==='waiting'?' st-waiting':'';
  return '<div class="bd-card'+st+(selected[c.id]?' sel':'')+(c.tab&&c.tabAlive?' linked':'')+(openIds[c.id]?' open':'')+'" data-id="'+esc(c.id)+'"'+(c.source==='issue'?' draggable="true"':'')+
    ''+'>'+
    /* type icon starts the title's first line; on task cards hovering it swaps in the select box */
    '<div class="bd-title"><span class="bd-scope'+(c.source==='issue'?' selable':'')+'"'+(c.source==='issue'?' data-act="sel"':'')+' title="'+
      ({work:'Work',personal:'Personal',email:'Starred email',session:'Claude session'}[c.source==='issue'?c.scope:c.source]||'')+
      (c.source==='issue'?' — click to select':'')+'"><span class="bd-ico">'+SRC_ICON[srcKey(c)]+'</span>'+
      (c.source==='issue'?'<span class="bd-sel"></span>':'')+'</span>'+
      ''+esc(String(c.title||'').replace(/^[✉✦📧]\s*/,''))+'</div>'+noteHtml+
    (st&&fieldOn('state')?'<div class="bd-state"><span class="bd-sdot"></span>'+(c.column==='working'?'Working':'Waiting on you')+'</div>':'')+
    '<div class="bd-meta">'+meta.map(function(m){return '<span class="bd-mi">'+m+'</span>';}).join('')+'</div>'+dueHtml+
    (c.body?'<div class="bd-body">'+esc(c.body.slice(0,2000))+'</div>':'')+
    (btns.length&&fieldOn('buttons')?'<div class="bd-btns">'+btns.join('')+'</div>':'')+
  '</div>';
}

/* ── what the columns show ── */
var STATUS_ORDER=['idea-someday','up-next','in-progress','needs-review','paused'];   /* then Done; not-started is retired (shows as No status) */
function lbl(c,g){
  if(g==='status'&&c.source!=='issue')   /* emails and Claude chats: in use = in progress, else not started */
    return c.source==='session'||c.column==='working'||c.column==='waiting'?'in-progress':'';
  for(var i=0;i<c.labels.length;i++)if(c.labels[i].indexOf(g+':')===0)return c.labels[i].slice(g.length+1);return '';}
function dueBucket(c){
  if(!c.due)return 'nodue';
  var d=new Date(c.due+'T00:00:00'),t=new Date();t.setHours(0,0,0,0);
  var days=Math.round((d-t)/864e5);
  return days<0?'overdue':days===0?'today':days<=7?'week':'later';
}
var colVal={};   /* column id -> the label value a card dropped there gets */
function groupCols(shown){
  var g=prefs.group;
  var done=function(c){return c.column==='done';};
  if(g==='due')return {cols:[['overdue','Overdue','due-over'],['today','Today','due-today'],['week','Next 7 days'],
      ['later','Later'],['nodue','No due date'],['done','Done']],
    of:function(c){return done(c)?'done':dueBucket(c);}};
  var vals={},order=g==='status'?STATUS_ORDER:g==='priority'?['P0','P1','P2','P3']:[];
  order.forEach(function(v){vals[v]=1;});
  if(g!=='status'){
    (setGroups[g]?Object.keys(setGroups[g]):[]).forEach(function(v){vals[v]=1;});
    shown.forEach(function(c){var v=lbl(c,g);if(v)vals[v]=1;});
  }
  var inCol=function(c){var v=lbl(c,g);return v&&vals[v]?v:'';};
  var list=Object.keys(vals).sort(function(a,b){
    var ia=order.indexOf(a),ib=order.indexOf(b);ia=ia<0?99:ia;ib=ib<0?99:ib;return ia-ib||(a<b?-1:1);});
  var cols=list.map(function(v){colVal['v-'+v.replace(/[^a-z0-9]/gi,'_')]=v;return ['v-'+v.replace(/[^a-z0-9]/gi,'_'),g==='status'?v.replace(/-/g,' '):v];});
  colVal.none='';colVal.done='done';
  if(g==='status')cols.unshift(['none','No status']);else cols.push(['none','No '+g]);
  cols.push(['done','Done']);
  return {cols:cols,of:function(c){if(done(c))return 'done';var v=inCol(c);return v?'v-'+v.replace(/[^a-z0-9]/gi,'_'):'none';}};
}

function render(force){
  if(!el('board'))return;
  if(!force&&(editingId||(document.activeElement&&document.activeElement.classList.contains('bd-duein')))){renderWaiting=true;return;}  /* don't wipe a note being typed */
  renderWaiting=false;
  /* one dropdown per label type: team:, priority:, project:, stakeholder:, status:, other */
  var groups={};
  function addTo(g,v){(groups[g]=groups[g]||{})[v]=1;}
  cards.forEach(function(c){c.labels.forEach(function(l){var i=l.indexOf(':');if(i>0)addTo(l.slice(0,i),l.slice(i+1));else addTo('other',l);});});
  for(var g in prefs.filters)addTo(g,prefs.filters[g]);
  /* Set ▾ offers every label defined in the repo; Filter ▾ only values some card has */
  var inUse=groups;groups={};
  repoLabels.forEach(function(l){var i=l.indexOf(':');if(i>0)addTo(l.slice(0,i),l.slice(i+1));else addTo('other',l);});
  setGroups=groups;groups=inUse;
  var names=Object.keys(groups).sort(function(a,b){
    var ia=GROUP_ORDER.indexOf(a),ib=GROUP_ORDER.indexOf(b);ia=ia<0?99:ia;ib=ib<0?99:ib;return ia-ib||(a<b?-1:1);});
  filterGroups=groups;filterNames=names;
  el('bd-fchips').innerHTML=Object.keys(prefs.filters).map(function(g){
    return '<span class="bd-fchip">'+esc(cap(g))+': '+esc(prefs.filters[g])+' <b data-clear="'+esc(g)+'" title="Remove filter">✕</b></span>';
  }).join('');
  el('bd-fbtn').classList.toggle('set',Object.keys(prefs.filters).length>0);
  function passes(c){
    for(var g in prefs.filters){
      var want=prefs.filters[g];
      if(c.labels.indexOf(g==='other'?want:g+':'+want)<0)return false;
    }
    return true;
  }
  for(var sid in selected)if(!cards.some(function(c){return c.id===sid;}))delete selected[sid];
  syncBulk();
  var shown=cards.filter(function(c){
    return prefs.sources[srcKey(c)]!==false&&passes(c);
  }).sort(SORTS[prefs.sort]||byPriority);
  var G=groupCols(shown),cols=G.cols;
  var key=cols.map(function(c){return c[0];}).join('|');
  if(el('bd-cols').dataset.key!==key){   /* rebuild the column frames only when they change */
    var sc={};[].forEach.call(document.querySelectorAll('.bd-list'),function(l){sc[l.id]=l.scrollTop;});
    el('bd-cols').innerHTML=cols.map(function(c){
      return '<div class="bd-col'+(c[2]?' '+c[2]:'')+'" id="bd-col-'+c[0]+'"><div class="bd-colh">'+esc(c[1])+
        '<span class="n" id="bd-n-'+c[0]+'">0</span></div><div class="bd-list" id="bd-l-'+c[0]+'"></div></div>';
    }).join('');
    el('bd-cols').dataset.key=key;
    for(var lid in sc)if(el(lid))el(lid).scrollTop=sc[lid];
  }
  cols.forEach(function(col){
    var list=shown.filter(function(c){return G.of(c)===col[0];});
    if(col[0]==='active')list.sort(function(a,b){return (a.column==='working'?0:1)-(b.column==='working'?0:1);});  /* stable: keeps chosen sort within each */
    var nw=list.filter(function(c){return c.column==='working';}).length;
    el('bd-n-'+col[0]).innerHTML=col[0]==='active'&&list.length
      ?'<span class="bd-cw">'+nw+'</span> · <span class="bd-cq">'+(list.length-nw)+'</span>':list.length;
    el('bd-l-'+col[0]).innerHTML=list.length?list.map(cardHtml).join(''):
      '<div class="bd-empty">—</div>';
  });
}

function load(force){
  var st=el('bd-status');
  if(force||!cards.length){st.className='';st.textContent=force?'refreshing…':'loading…';}
  return api('/api/board'+(force?'?refresh=1':'')).then(function(d){
    cards=d.cards||[];repoLabels=d.repoLabels||repoLabels;
    cards.forEach(function(c){var p=pending[c.id];if(p)applyLocal(c,p.group,p.value);});
    st.className=d.error?'err':'';
    st.textContent=d.error?('GitHub: '+d.error):(d.issuesAt?'issues '+ago(d.issuesAt)+' ago':'');
    render();
  }).catch(function(e){st.className='err';st.textContent='board load failed';});
}

function openTab(name){
  if(window.boardTabs)boardTabs[name]=1;   /* card tabs stay off the tab bar */
  var t=tabs.find(function(t){return t.name===name;});
  if(t)sw(t.id);else ntAttach(name);
}

/* ── two-level filter menu: level 1 = filter types, level 2 = that type's values ── */
function cap(n){return n.charAt(0).toUpperCase()+n.slice(1);}
function groupNames(g){
  return Object.keys(g).sort(function(a,b){
    var ia=GROUP_ORDER.indexOf(a),ib=GROUP_ORDER.indexOf(b);ia=ia<0?99:ia;ib=ib<0?99:ib;return ia-ib||(a<b?-1:1);});
}
function openFmenu(group,mode){
  var m=el('bd-fmenu');fmenuGroup=group;fmenuMode=mode||'filter';
  var bulk=fmenuMode==='bulk';
  if(!group){
    m.innerHTML='<div class="fm-head">'+(bulk?'Set on '+selIds().length+' selected':'Filter by')+'</div>'+(bulk?groupNames(setGroups):filterNames).map(function(n){
      var cur=bulk?'':prefs.filters[n];
      return '<div class="fm-item" data-group="'+esc(n)+'"><span>'+esc(cap(n))+'</span>'+
        '<span class="fm-cur">'+(cur?esc(cur):'')+' ›</span></div>';
    }).join('');
  }else{
    var cur=bulk?null:(prefs.filters[group]||'');
    m.innerHTML='<div class="fm-item fm-back" data-back>‹ '+esc(cap(group))+'</div>'+
      (bulk?(group==='other'?'':'<div class="fm-item" data-val=""><span>None (remove)</span></div>')
           :'<div class="fm-item" data-val=""><span>'+(cur?'':'✓ ')+'All</span></div>')+
      Object.keys((bulk?setGroups:filterGroups)[group]||{}).filter(function(v){return !(bulk&&group==='status'&&v==='not-started');})
        .sort(group==='status'?function(a,b){var ia=STATUS_ORDER.indexOf(a),ib=STATUS_ORDER.indexOf(b);return (ia<0?99:ia)-(ib<0?99:ib)||(a<b?-1:1);}:undefined).map(function(v){
        return '<div class="fm-item" data-val="'+esc(v)+'"><span>'+(cur===v?'✓ ':'')+esc(v)+'</span></div>';
      }).join('');
  }
  var b=el(bulk?'bd-bulk-set':'bd-fbtn').getBoundingClientRect(),bd=el('board').getBoundingClientRect();
  m.style.left=(b.left-bd.left)+'px';m.style.top=(b.bottom-bd.top+4)+'px';
  m.classList.add('on');
}
function closeFmenu(){var m=el('bd-fmenu');if(m)m.classList.remove('on');fmenuGroup=null;}

/* ── multi-select + bulk label edit (gs-tasks issues only) ── */
function syncBulk(){
  var n=selIds().length;
  el('bd-bulk').classList.toggle('on',n>0);
  el('board').classList.toggle('selecting',n>0);
  el('bd-bulk-n').textContent=n+' selected';
  /* sits over the sort/filter row instead of pushing the columns down */
  if(n)el('bd-bulk').style.height=el('bd-tools').offsetHeight+'px';
}
/* ── changes show on the board at once; GitHub catches up in the background ── */
var pending={};   /* card id -> {group,value} still being written; re-applied over each reload */
function applyLocal(c,group,value){
  if(value==='done'){c.column='done';return;}
  if(c.column==='done')c.column='backlog';
  c.labels=c.labels.filter(function(l){return group==='other'?l!==value:l.indexOf(group+':')!==0;});
  if(value)c.labels.push(group==='other'?value:group+':'+value);
}
function changeCards(ids,group,value,moving){
  ids=ids.filter(function(id){return id.indexOf('issue:')===0;});
  if(!ids.length)return;
  ids.forEach(function(id){
    pending[id]={group:group,value:value};
    var c=cards.find(function(x){return x.id===id;});if(c)applyLocal(c,group,value);
  });
  render(true);
  var msg=el('bd-bulk-msg'),st=el('bd-status'),out=selIds().length?msg:st;
  out.className='';out.textContent='Saving '+ids.length+' to GitHub…';
  var calls=moving?ids.map(function(id){return api('/api/board/move',{id:id,group:group,value:value});})
                  :[api('/api/board/labels',{numbers:ids,group:group,value:value})];
  Promise.all(calls).then(function(rs){
    var ok=0,errs=[];rs.forEach(function(r){ok+=r.ok||0;errs=errs.concat(r.errors||[]);});
    ids.forEach(function(id){delete pending[id];});
    out.className=errs.length?'err':'';
    out.textContent=errs.length?('Saved '+ok+', failed '+errs.length+': '+errs[0]):('Saved · '+cap(group)+' → '+(value||'none'));
    load();
  }).catch(function(){ids.forEach(function(id){delete pending[id];});out.className='err';out.textContent='save failed';load();});
}
function bulkSet(group,value){changeCards(selIds(),group,value,false);}

/* ── drag a task card to another column ── */
var dragIds=null;
document.addEventListener('dragstart',function(e){
  var card=e.target.closest&&e.target.closest('.bd-card[draggable]');if(!card)return;
  var id=card.dataset.id;
  dragIds=selected[id]?selIds():[id];   /* dragging a selected card moves the whole selection */
  e.dataTransfer.effectAllowed='move';e.dataTransfer.setData('text/plain',id);
  card.classList.add('dragging');
});
document.addEventListener('dragend',function(e){
  dragIds=null;[].forEach.call(document.querySelectorAll('.dragging,.drop-on'),function(x){x.classList.remove('dragging','drop-on');});
});
document.addEventListener('dragover',function(e){
  var col=dragIds&&prefs.group!=='due'&&e.target.closest&&e.target.closest('.bd-col');if(!col)return;
  e.preventDefault();e.dataTransfer.dropEffect='move';
  [].forEach.call(document.querySelectorAll('.drop-on'),function(x){if(x!==col)x.classList.remove('drop-on');});
  col.classList.add('drop-on');
});
document.addEventListener('drop',function(e){
  var col=dragIds&&e.target.closest&&e.target.closest('.bd-col');if(!col)return;
  e.preventDefault();
  var cid=col.id.replace(/^bd-col-/,''),value=colVal[cid],ids=dragIds;dragIds=null;
  col.classList.remove('drop-on');
  if(value===undefined)return;
  var grp=prefs.group;
  ids=ids.filter(function(id){   /* skip cards already in that column */
    var c=cards.find(function(x){return x.id===id;});
    return c&&groupCols([c]).of(c)!==cid;
  });
  if(ids.length)changeCards(ids,grp==='team'||grp==='priority'||grp==='status'?grp:'status',value,true);
});

function importCard(c,btn){
  if(btn){btn.disabled=true;btn.textContent='Importing…';}
  var st=el('bd-status');st.className='';st.textContent='importing "'+c.title+'"…';
  api('/api/board/import',{id:c.id}).then(function(r){
    if(r&&r.tab){c.tab=r.tab;c.tabAlive=true;openTab(r.tab);
      st.textContent='Imported. Archive the old copy of "'+c.title+'" in the Claude app; the live one shows there via Remote Control.';load();}
    else{if(btn){btn.disabled=false;btn.textContent='Import';}st.className='err';st.textContent=(r&&r.error)||'import failed';}
  }).catch(function(){if(btn){btn.disabled=false;btn.textContent='Import';}st.className='err';st.textContent='import failed';});
}
function startCard(c,btn){
  if(btn){btn.disabled=true;btn.textContent='Starting…';}
  el('bd-status').className='';el('bd-status').textContent='starting '+(c.number?'#'+c.number:'card')+'…';
  return api('/api/board/start',{id:c.id}).then(function(r){
    if(r.tab){el('bd-status').textContent='';openTab(r.tab);load();}
    else{if(btn){btn.disabled=false;btn.textContent="Start";}el('bd-status').className='err';el('bd-status').textContent=r.error||'start failed';}
  });
}

/* ── notes ── */
function endDue(){render(true);}
function saveDue(c,date){
  var st=el('bd-status');st.className='';st.textContent='saving due date…';
  var old=c.due;c.due=date;endDue();
  api('/api/board/due',{id:c.id,date:date}).then(function(r){
    if(r&&r.error){c.due=old;render(true);st.className='err';st.textContent='due date: '+r.error;}
    else st.textContent=date?'due '+date+' saved to GitHub':'due date cleared';
  }).catch(function(){c.due=old;render(true);st.className='err';st.textContent='due date failed';});
}
function editNote(c){
  editingId=c.id;render(true);   /* draw the editor once; timed refreshes then wait */
  var ta=el('bd-note-ta');if(ta){ta.focus();ta.setSelectionRange(ta.value.length,ta.value.length);}
}
function finishNote(save){
  var c=cards.find(function(x){return x.id===editingId;});
  var ta=el('bd-note-ta');
  editingId=null;
  if(save&&c&&ta){c.note=ta.value.trim();api('/api/board/note',{id:c.id,note:c.note});}
  render();
}

function onClick(e){
  var cardEl=e.target.closest('.bd-card');if(!cardEl)return;
  var c=cards.find(function(x){return x.id===cardEl.dataset.id;});if(!c)return;
  var actEl=e.target.closest('[data-act]');
  var act=actEl&&actEl.dataset.act;
  if(c.source==='issue'&&e.shiftKey&&lastSel&&lastSel!==c.id&&act!=='start'){
    /* shift-click: select every issue card between the last one picked and this one */
    var all=[].slice.call(document.querySelectorAll('.bd-card')).filter(function(x){
      var cc=cards.find(function(y){return y.id===x.dataset.id;});return cc&&cc.source==='issue';});
    var ids=all.map(function(x){return x.dataset.id;}),a=ids.indexOf(lastSel),z=ids.indexOf(c.id);
    if(a<0)a=z;
    for(var i=Math.min(a,z);i<=Math.max(a,z);i++){selected[ids[i]]=1;all[i].classList.add('sel');}
    try{window.getSelection().removeAllRanges();}catch(ex){}
    lastSel=c.id;syncBulk();return;
  }
  if(act==='sel'||(c.source==='issue'&&!act&&(e.metaKey||e.shiftKey||selIds().length&&e.target.closest('.bd-sel')))){
    if(selected[c.id])delete selected[c.id];else selected[c.id]=1;
    lastSel=selected[c.id]?c.id:null;
    try{window.getSelection().removeAllRanges();}catch(ex){}
    cardEl.classList.toggle('sel',!!selected[c.id]);syncBulk();return;
  }
  if(e.target.closest('.bd-noteedit')&&!act)return;
  if(act==='note'){if(editingId&&editingId!==c.id)finishNote(true);editNote(c);return;}
  if(act==='note-save'){finishNote(true);return;}
  if(act==='due-clear'){saveDue(c,'');return;}
  if(e.target.classList.contains('bd-duein')){var di=e.target;
    /* empty boxes are plain text showing ##/##/####; clicking turns them into a date picker */
    if(di.type!=='date'){di.type='date';di.readOnly=false;}
    di.readOnly=false;di.focus();try{di.showPicker();}catch(ex){}return;}
  if(e.target.closest('.bd-duerow'))return;
  if(act==='note-cancel'){finishNote(false);return;}
  if(act==='open'){openTab(c.tab);return;}
  if(act==='url'){try{window.webkit.messageHandlers.openUrl.postMessage(c.url);}catch(ex){window.open(c.url);}return;}
  if(act==='start'){startCard(c,actEl);return;}
  if(act==='import'){importCard(c,actEl);return;}
  if(String(window.getSelection()||''))return;   /* finishing a text selection, not a click */
  openIds[c.id]=!openIds[c.id];cardEl.classList.toggle('open',!!openIds[c.id]);
}

function wireNotes(b){
  b.addEventListener('keydown',function(e){
    if(e.target.classList.contains('bd-duein')){e.stopPropagation();if(e.key==='Enter')e.target.blur();return;}
    if(e.target.id!=='bd-note-ta')return;
    e.stopPropagation();
    if(e.key==='Enter'&&!e.shiftKey){e.preventDefault();finishNote(true);}
    else if(e.key==='Escape'){e.preventDefault();finishNote(false);}
  });
}

/* The board is always shown in the left pane. */
build();
el('board').classList.add('on');
load();timer=setInterval(load,5000);
api('/api/board/prefs').then(function(p){
  if(p&&p.sort)prefs.sort=p.sort;
  if(p&&p.group)prefs.group=p.group==='progress'?'status':p.group;
  if(p&&p.fields&&typeof p.fields==='object')prefs.fields=p.fields;
  else if(p&&'showDue' in p)prefs.fields.due=!!p.showDue;   /* older prefs */
  if(p&&p.sources)for(var k in prefs.sources)if(k in p.sources)prefs.sources[k]=!!p.sources[k];
  if(p&&p.filters&&typeof p.filters==='object')prefs.filters=p.filters;
  render();
  syncTools();
});
})();
