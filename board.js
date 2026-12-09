/* Kanban board view. Loaded by terminal.html; uses its globals:
   tabs, sw(), ntAttach(), esc(), _resizeActive(). */
(function(){
var COLS=[['backlog','Backlog'],['working','Working'],['waiting','Waiting'],['done','Done today']];
var SRC_ICON={issue:'#',email:'✉',session:'✦'};
var prefs={sort:'priority',sources:{issue:true,email:true,session:true},label:''};
var cards=[],timer=null,openIds={},boardOn=false;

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
      '<span class="bd-lbl">Sort</span><select id="bd-sort">'+
        '<option value="priority">Priority</option><option value="newest">Newest</option>'+
        '<option value="oldest">Oldest</option><option value="updated">Recently updated</option>'+
        '<option value="team">Team</option></select>'+
      '<span class="bd-lbl">Show</span>'+
      '<button class="bd-chip" data-src="issue">Issues</button>'+
      '<button class="bd-chip" data-src="email">Email</button>'+
      '<button class="bd-chip" data-src="session">Sessions</button>'+
      '<span class="bd-lbl">Label</span><select id="bd-label"><option value="">All</option></select>'+
      '<button id="bd-refresh" title="Refresh issues from GitHub">↻</button>'+
      '<span id="bd-status"></span>'+
    '</div><div id="bd-cols"></div>';
  el('terms').appendChild(b);
  var cols=el('bd-cols');
  COLS.forEach(function(c){
    var d=document.createElement('div');d.className='bd-col';
    d.innerHTML='<div class="bd-colh">'+c[1]+'<span class="n" id="bd-n-'+c[0]+'">0</span></div><div class="bd-list" id="bd-l-'+c[0]+'"></div>';
    cols.appendChild(d);
  });
  el('bd-sort').onchange=function(){prefs.sort=this.value;savePrefs();render();};
  el('bd-label').onchange=function(){prefs.label=this.value;savePrefs();render();};
  Array.prototype.forEach.call(b.querySelectorAll('.bd-chip'),function(ch){
    ch.onclick=function(){var s=ch.dataset.src;prefs.sources[s]=!prefs.sources[s];savePrefs();syncTools();render();};
  });
  el('bd-refresh').onclick=function(){load(true);};
  b.addEventListener('click',onClick);
}

function syncTools(){
  el('bd-sort').value=prefs.sort;
  Array.prototype.forEach.call(document.querySelectorAll('.bd-chip'),function(ch){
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

function cardHtml(c){
  var meta=[];
  if(c.number)meta.push('#'+c.number);
  if(c.priority)meta.push('<span class="bd-pri '+esc(c.priority)+'">'+esc(c.priority)+'</span>');
  if(c.team)meta.push('<span class="bd-team">'+esc(c.team)+'</span>');
  if(c.source==='session'&&c.cwd)meta.push(esc(c.cwd.replace(/^\/Users\/[^/]+/,'~').split('/.claude/')[0]));
  if(c.tab)meta.push((c.tabAlive?'▶ ':'⏹ ')+esc(c.tab));
  if(c.updated)meta.push(ago(c.updated));
  var btns=[];
  if(c.tab&&c.tabAlive)btns.push('<button class="bd-btn go" data-act="open">Open tab</button>');
  else if(c.source==='issue'||c.source==='email')btns.push('<button class="bd-btn go" data-act="start">Start Work</button>');
  if(c.url)btns.push('<button class="bd-btn" data-act="url">GitHub</button>');
  return '<div class="bd-card'+(c.tab&&c.tabAlive?' linked':'')+(openIds[c.id]?' open':'')+'" data-id="'+esc(c.id)+'">'+
    '<div class="bd-title"><span class="bd-src">'+SRC_ICON[c.source]+'</span>'+esc(c.title)+'</div>'+
    '<div class="bd-meta">'+meta.join(' · ')+'</div>'+
    (c.body?'<div class="bd-body">'+esc(c.body.slice(0,2000))+'</div>':'')+
    (btns.length?'<div class="bd-btns">'+btns.join('')+'</div>':'')+
  '</div>';
}

function render(){
  if(!el('board'))return;
  var labels={};cards.forEach(function(c){c.labels.forEach(function(l){labels[l]=1;});});
  var ls=el('bd-label'),keys=Object.keys(labels).sort();
  if(prefs.label&&!labels[prefs.label])keys.unshift(prefs.label);
  ls.innerHTML='<option value="">All</option>'+keys.map(function(l){return '<option>'+esc(l)+'</option>';}).join('');
  ls.value=prefs.label||'';
  var shown=cards.filter(function(c){
    return prefs.sources[c.source]&&(!prefs.label||c.labels.indexOf(prefs.label)>=0);
  }).sort(SORTS[prefs.sort]||byPriority);
  COLS.forEach(function(col){
    var list=shown.filter(function(c){return c.column===col[0];});
    el('bd-n-'+col[0]).textContent=list.length;
    el('bd-l-'+col[0]).innerHTML=list.length?list.map(cardHtml).join(''):'<div class="bd-empty">—</div>';
  });
}

function load(force){
  var st=el('bd-status');
  if(force||!cards.length){st.className='';st.textContent=force?'refreshing…':'loading…';}
  return api('/api/board'+(force?'?refresh=1':'')).then(function(d){
    cards=d.cards||[];
    st.className=d.error?'err':'';
    st.textContent=d.error?('GitHub: '+d.error):(d.issuesAt?'issues '+ago(d.issuesAt)+' ago':'');
    render();
  }).catch(function(e){st.className='err';st.textContent='board load failed';});
}

function openTab(name){
  var t=tabs.find(function(t){return t.name===name;});
  showBoard(false);
  if(t)sw(t.id);else ntAttach(name);
}

function onClick(e){
  var cardEl=e.target.closest('.bd-card');if(!cardEl)return;
  var c=cards.find(function(x){return x.id===cardEl.dataset.id;});if(!c)return;
  var act=e.target.dataset&&e.target.dataset.act;
  if(act==='open'){openTab(c.tab);return;}
  if(act==='url'){try{window.webkit.messageHandlers.openUrl.postMessage(c.url);}catch(ex){window.open(c.url);}return;}
  if(act==='start'){
    e.target.disabled=true;e.target.textContent='Starting…';
    api('/api/board/start',{id:c.id}).then(function(r){
      if(r.tab){openTab(r.tab);load();}
      else{e.target.disabled=false;e.target.textContent='Start Work';el('bd-status').className='err';el('bd-status').textContent=r.error||'start failed';}
    });
    return;
  }
  openIds[c.id]=!openIds[c.id];cardEl.classList.toggle('open',!!openIds[c.id]);
}

function showBoard(on){
  boardOn=on===undefined?!boardOn:on;
  el('board').classList.toggle('on',boardOn);
  el('board-btn').classList.toggle('active',boardOn);
  clearInterval(timer);timer=null;
  if(boardOn){try{document.activeElement.blur();}catch(ex){}load();timer=setInterval(load,5000);}
  else if(typeof _resizeActive==='function')_resizeActive();
}
window.toggleBoard=function(){showBoard();};
window.boardIsOn=function(){return boardOn;};

build();
api('/api/board/prefs').then(function(p){
  if(p&&p.sort)prefs.sort=p.sort;
  if(p&&p.sources)for(var k in prefs.sources)if(k in p.sources)prefs.sources[k]=!!p.sources[k];
  if(p&&typeof p.label==='string')prefs.label=p.label;
  syncTools();
});
})();
