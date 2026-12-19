/* Instrument-scoped selects stay mounted above tabs; actions still declare the input. */
function instrumentSelects(inst){
  if(!inst) return [];
  const found=new Map();
  (inst.modes||[inst]).forEach(m=>(m.inputs||[]).forEach(inp=>{
    if(inp.scope==='instrument' && inp.type==='select' && !found.has(inp.key)) found.set(inp.key,inp);
  }));
  return [...found.values()];
}
function refreshInstrumentSelects(){
  for(const inp of instrumentSelects(CUR.inst)){
    const el=document.getElementById('in_'+inp.key); if(el) delete el.dataset.scopeState;
    CUR.optCache={}; void fillOptions(inp);
  }
}
function lockInstrumentSelection(){
  const owner=CUR;
  if(!instrumentSelects(owner.inst).length) return ()=>{};
  owner.scopeBusy=true;
  const fields=[...document.querySelectorAll('#appInst select, #appInst .tabs button, #appInst #modeBody button, #appInst .scope-refresh')];
  const previous=fields.map(el=>el.disabled); fields.forEach(el=>el.disabled=true);
  let released=false;
  return ()=>{ if(released) return; released=true; owner.scopeBusy=false; fields.forEach((el,i)=>el.disabled=previous[i]); };
}
function appBackHome(){
  document.getElementById('appInst').style.display='none';
  document.getElementById('appHome').style.display='block';
}
function openInstrument(ix,presentationOnly=false){
  const rawInst=INSTRUMENTS[ix]; if(!rawInst) return;
  const inst=window.__ui ? window.__ui.instrument(rawInst) : rawInst;
  CUR={inst:inst, mode:null, optCache:{}}; VIEW_CTX=null;
  // 홈에서 계기로 들어갈 때만 history 항목 push(뒤로가기로 그리드 복귀). 중복 push 방지.
  const _fromHome=document.getElementById('appHome').style.display!=='none';
  document.getElementById('appHome').style.display='none';
  const box=document.getElementById('appInst'); box.style.display='block';
  if(_fromHome){ try{ history.pushState({inst:1}, ''); }catch(e){} }
  let h='<div class="inst-head"><button class="back" onclick="history.back()">←</button><h2>'+esc(inst.icon||'')+' '+esc(inst.name)+'</h2></div>';
  if(inst.web_app && new RegExp('^/[a-z][a-z0-9/_-]*$').test(inst.web_app)){
    box.innerHTML=h;
    const frame=document.createElement('iframe'); frame.title=inst.name;
    frame.src=API+inst.web_app; frame.style.cssText='width:100%;height:85vh;border:0';
    box.appendChild(frame); return;
  }
  if(inst.renderer&&inst.renderer.indexOf('custom:')===0){
    box.innerHTML=h+'<div id="modeBody"></div>';
    const fn=CUSTOM_RENDERERS[inst.renderer.slice(7)];
    if(fn) fn(inst,document.getElementById('modeBody'));
    else document.getElementById('modeBody').innerHTML='<p class="muted">렌더러 없음: '+esc(inst.renderer)+'</p>';
    return;
  }
  const shared=instrumentSelects(inst);
  if(shared.length) h+='<div class="row" style="margin:12px 0;flex-wrap:wrap">'+shared.map(inp=>
    '<label>'+esc(inp.label||inp.key)+' <select class="field" id="in_'+esc(inp.key)+'" onchange="selChanged(\''+esc(inp.key)+'\')"><option value="">'+esc(inp.label||'선택')+'</option></select></label>').join('')
    +'<button class="btn2 scope-refresh" onclick="refreshInstrumentSelects()">목록 새로고침</button></div>';
  // 탭 + 최상단 고정 버튼(소개발행 등)을 같은 줄에 — 버튼은 오른쪽 끝(margin-left:auto)
  const _tabsHtml=(inst.modes && inst.modes.length>1)?inst.modes.map((m,i)=>'<button class="tab" id="modeTab'+i+'" onclick="setMode('+i+')">'+esc(m.name)+'</button>').join(''):'';
  const _topHtml=(inst.top_buttons||[]).map((b,i)=>'<button class="btn2" style="'+(i===0?'margin-left:auto':'')+'" onclick="fireTop('+i+')">'+esc(b.label)+'</button>').join('');
  if(_tabsHtml||_topHtml){ h+='<div class="tabs" style="align-items:center">'+_tabsHtml+_topHtml+'</div>'; }
  h+='<div id="modeBody"></div>';
  box.innerHTML=h;
  setMode(0,presentationOnly);
}
function setMode(i,presentationOnly=false){
  if(CUR.scopeBusy) return;
  const inst=CUR.inst; const modes=inst.modes||[inst]; const mode=modes[i];
  CUR.mode=mode; VIEW_CTX=null; SPLIT=false; LIST=null;
  if(inst.modes) modes.forEach((m,j)=>{ const t=document.getElementById('modeTab'+j); if(t)t.classList.toggle('on',j===i); });
  CUR.optCache={};
  CUR.catFilter=null;  // 동적 필터(from_field) 선택값 — 모드 진입 시 초기화
  CUR.filterVal=(mode.filter&&mode.filter.items)?((mode.filter.items.find(x=>x.default)||mode.filter.items[0]||{}).value):null;
  let h='';
  if(mode.note) h+='<div class="note">'+esc(mode.note)+'</div>';
  const inputs=(mode.inputs||[]).filter(inp=>inp.scope!=='instrument' &&
    (inp.type!=='file'||!window.__PORTAL||window.__PORTAL.upload));
  if(inputs.length || mode.action){
    h+='<div class="row" style="flex-wrap:wrap">'+inputs.map(inp=>{
      if(inp.type==='select')
        return '<select class="field" id="in_'+esc(inp.key)+'" style="flex:0 1 130px" onchange="selChanged(\''+esc(inp.key)+'\')"><option value="">'+esc(inp.label||'전체')+'</option></select>';
      if(inp.type==='file')
        /* file 프리미티브 — 선택 즉시 /launcher/upload, 값(서버 절대경로)은 hidden in_KEY 에 */
        return '<input type="hidden" id="in_'+esc(inp.key)+'">'
          +'<input type="file" id="inf_'+esc(inp.key)+'" style="display:none"'+(inp.accept?' accept="'+esc(inp.accept)+'"':'')+' onchange="upFile(\''+esc(inp.key)+'\',this)">'
          +'<button class="btn2" type="button" id="infb_'+esc(inp.key)+'" data-label="\ud83d\udcce '+esc(inp.label||'파일')+'" onclick="document.getElementById(\'inf_'+esc(inp.key)+'\').click()">\ud83d\udcce '+esc(inp.label||'파일')+'</button>'
          +'<span class="muted" id="infl_'+esc(inp.key)+'" style="font-size:0.75rem;max-width:150px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;align-self:center"></span>';
      return '<input class="field" style="min-width:0" id="in_'+esc(inp.key)+'" value="'+esc(loadInpVal(inst.id,mode.id,inp.key,inp.default))+'" placeholder="'+esc(inp.placeholder||'')+'" onchange="saveInpVals()" onkeydown="if(event.key===\'Enter\')runMode()">';
    }).join('')+'<button class="go" onclick="runMode()">'+esc(mode.run_label||'조회')+'</button></div>';
  }
  inputs.forEach(inp=>{
    if(inp.chips&&inp.chips.length)
      h+='<div class="chips" style="margin-top:10px">'+inp.chips.map(c=>
        '<span class="chip" onclick="chipRun(\''+esc(inp.key)+'\',\''+esc(c)+'\')">'+esc(c)+'</span>').join('')+'</div>';
  });
  // 기간 토글(차트 범위) — 클릭 즉시 그 기간으로 재조회
  if(mode.filter&&mode.filter.items){
    h+='<div class="filters" style="margin-top:10px">'+mode.filter.items.map(x=>
      '<button class="fchip'+(String(x.value)===String(CUR.filterVal)?' on':'')+'" data-v="'+esc(String(x.value))+'" onclick="setFilter(\''+esc(String(x.value))+'\')">'+esc(x.label)+'</button>').join('')+'</div>';
  }
  const btns=mode.buttons||[];
  if(btns.length)
    h+='<div class="btnrow" style="margin-top:10px">'+btns.map((b,bi)=>
      '<button class="btn2" onclick="fireButton('+bi+',this)">'+esc(b.label)+'</button>').join('')+'</div>';
  h+='<div id="instOut"></div>';
  document.getElementById('modeBody').innerHTML=h;
  // select 채우기는 선언 순서대로 — 정적 옵션(동기)이 먼저 값을 잡아야 종속 옵션이 그 값을 읽는다
  if(presentationOnly) return;  // Language changes never run IBL or reset input values.
  (async()=>{ for(const inp of mode.inputs||[]){ if(inp.type==='select') await fillOptions(inp); } if(mode.auto_run) runMode(); })();
}
/* 대입·람다의 지역 변수는 제외하고 실제 외부 입력만 기다린다. */
function resolveOptionsAction(template){
  const missing=templateNames(template).some(k=>{ const el=document.getElementById('in_'+k); return !el || !String(el.value); });
  return {code:String(template), missing};
}
/* 배열은 option_value/option_label로, 딕셔너리({이름:코드})는 entries로 정규화 → [{value,label}] */
function normalizeOptions(raw,inp){
  if(Array.isArray(raw)) return raw.map(o=>({value:o[inp.option_value||'value'], label:o[inp.option_label||'label']}));
  if(raw&&typeof raw==='object') return Object.entries(raw).map(([k,v])=>({value:v, label:k}));
  return [];
}
function setOptions(sel,opts,def){
  while(sel.options.length>1) sel.remove(1);  /* placeholder 1개 유지 */
  opts.forEach(o=>{ const el=document.createElement('option'); el.value=o.value; el.textContent=o.label; sel.appendChild(el); });
  if(def!=null && opts.some(o=>String(o.value)===String(def))) sel.value=def;
}
async function fillOptions(inp){
  const sel=document.getElementById('in_'+inp.key); if(!sel) return;
  if(inp.scope==='instrument' && ['ready','loading'].includes(sel.dataset.scopeState)) return;
  if(Array.isArray(inp.options)){ setOptions(sel, inp.options.map(o=>({value:o.value,label:o.label})), sel.value || inp.default); if(inp.scope==='instrument') sel.dataset.scopeState='ready'; return; }
  if(!inp.options_action) return;
  const {code,missing}=resolveOptionsAction(inp.options_action);
  if(missing){ setOptions(sel, [], null); return; }   /* 종속 부모 미선택 — 비워두고 대기 */
  /* 판본 2 모드면 치환 없이 원문+inputs(형제 입력값)로 — 캐시 키는 봉투 직렬화 */
  const req=(CUR.mode&&CUR.mode.edition===2)?actionRequest(CUR.mode,inp.options_action,gatherInputs()):code;
  const ck=typeof req==='string'?req:JSON.stringify(req);
  if(inp.scope==='instrument') sel.dataset.scopeState='loading';
  let opts=CUR.optCache[ck];
  if(!opts){ try{ const d=await ibl(req); opts=normalizeOptions(jget(d,inp.options_from),inp); CUR.optCache[ck]=opts; }catch(e){ opts=[]; } }
  if(document.getElementById('in_'+inp.key)!==sel) return;
  const selected=inp.scope==='instrument'?sel.value:inp.default;
  setOptions(sel, opts, selected);
  if(inp.scope==='instrument'){ sel.dataset.scopeState='ready'; if(selected && sel.value!==selected) selChanged(inp.key); }
}
/* select 변경 시, 그 키에 의존하는 종속 select 들을 비우고 다시 채운다 (cascade) */
function selChanged(key){
  const mode=CUR.mode; if(!mode) return;
  if((mode.inputs||[]).some(inp=>inp.key===key && inp.scope==='instrument')){
    VIEW_CTX=null; LIST=null; VIEW_VARS={};
    const out=document.getElementById('instOut'); if(out) out.innerHTML='';
  }
  (mode.inputs||[]).forEach(inp=>{
    if(inp.type==='select' && inp.options_action && new RegExp('\\$'+key+'\\b').test(inp.options_action)) fillOptions(inp);
  });
}
function chipRun(key,val){ const el=document.getElementById('in_'+key); if(el) el.value=val; runMode(); }
/* file 프리미티브 업로드 — 성공 시 hidden in_KEY 에 서버 절대경로(핸들러가 그대로 연다) */
async function _upFileObj(key,f,el){
  if(!f || (window.__PORTAL && !window.__PORTAL.upload)) return;
  const btn=document.getElementById('infb_'+key), lab=document.getElementById('infl_'+key), hid=document.getElementById('in_'+key);
  if(btn){ btn.disabled=true; btn.textContent='올리는 중…'; }
  if(hid) hid.dataset.busy='1';
  try{
    const r=await fetch(window.__PORTAL ? window.__PORTAL.upload : '/launcher/upload?name='+encodeURIComponent(f.name),{method:'POST',body:f});
    const d=await r.json();
    if(d&&d.success&&d.path){ if(hid) hid.value=d.path; if(lab) lab.textContent=f.name;
      if(window.__PORTAL && hid){
        const ready=Date.now()+1000*Number(window.__PORTAL.interval||0);
        hid.dataset.ready=String(ready);
        const show=()=>{
          if(!lab || !lab.isConnected || hid.dataset.ready!==String(ready)) return;
          const seconds=Math.ceil((ready-Date.now())/1000);
          lab.textContent=seconds>0 ? seconds+'초 후 등록 가능' : f.name;
          if(seconds>0) setTimeout(show,500);
        };
        show();
      } }
    else{ if(hid) hid.value=''; if(lab) lab.textContent=''; if(el) el.value=''; alert((d&&d.error)||'업로드 실패'); }
  }catch(e){ if(hid) hid.value=''; if(lab) lab.textContent=''; if(el) el.value=''; alert('업로드 실패 (네트워크)'); }
  if(hid) delete hid.dataset.busy;
  if(btn){ btn.disabled=false; btn.textContent=btn.getAttribute('data-label')||'파일'; }
}
function upFile(key,el){ _upFileObj(key, el.files&&el.files[0], el); }
/* 드래그&드롭 — 현재 모드에 file 입력이 있으면 화면 어디에나 끌어다 놓으면 그 입력으로 업로드 */
function _dropFileKey(){ if(window.__PORTAL&&!window.__PORTAL.upload) return null; const m=(typeof CUR!=='undefined')&&CUR&&CUR.mode; if(!m) return null; const inp=(m.inputs||[]).find(i=>i.type==='file'); return inp?inp.key:null; }
let _dragDepth=0;
function _dropOverlay(show){
  let o=document.getElementById('dropOverlay');
  if(!o&&show){
    o=document.createElement('div'); o.id='dropOverlay';
    o.style.cssText='position:fixed;inset:0;z-index:9999;display:flex;align-items:center;justify-content:center;background:rgba(74,64,53,.28);pointer-events:none';
    o.innerHTML='<div style="padding:16px 26px;border-radius:16px;background:var(--bg2,#fff);border:2px dashed var(--line,#bbb);color:var(--txt,#333);font-size:1.0625rem">\ud83d\udcce 여기에 파일을 놓으세요</div>';
    document.body.appendChild(o);
  }
  if(o) o.style.display=show?'flex':'none';
}
function _dragHasFiles(e){ return e.dataTransfer&&Array.prototype.slice.call(e.dataTransfer.types||[]).indexOf('Files')>=0; }
document.addEventListener('dragover',e=>{ if(_dropFileKey()&&_dragHasFiles(e)) e.preventDefault(); });
document.addEventListener('dragenter',e=>{ if(_dropFileKey()&&_dragHasFiles(e)){ _dragDepth++; _dropOverlay(true); } });
document.addEventListener('dragleave',e=>{ if(_dragDepth>0){ _dragDepth--; if(!_dragDepth) _dropOverlay(false); } });
document.addEventListener('drop',e=>{
  const key=_dropFileKey(); _dragDepth=0; _dropOverlay(false);
  if(!key) return;
  if(e.dataTransfer&&e.dataTransfer.files&&e.dataTransfer.files.length){ e.preventDefault(); _upFileObj(key, e.dataTransfer.files[0], null); }
});
/* 폰 라디오: 백엔드가 play_in_client+stream_url 반환 → WebView 가 직접 재생(소리=폰 스피커).
   한국 방송=HLS(.m3u8)라 hls.js, ICY/mp3 등은 네이티브 <audio>. */
let _radioHls=null;
function _radioAudioEl(){ let a=document.getElementById('radioAudio'); if(!a){ a=document.createElement('audio'); a.id='radioAudio'; a.autoplay=true; a.addEventListener('ended',_npHide); document.body.appendChild(a); } return a; }
/* 전역 미니플레이어: 클라이언트 오디오(라디오·유튜브뮤직)는 #radioAudio 전역 엘리먼트라
   계기를 벗어나도 계속 재생된다. 재생 중이면 어디서든 보이는 정지 바를 띄워(클라이언트 관심사=
   IBL 왕복 없이 stopRadioStream 직접) "멈출 방법 없음" 해소. 곡이 끝나면(ended) 자동 숨김. */
function _npBar(){
  let b=document.getElementById('nowPlaying');
  if(!b){
    b=document.createElement('div'); b.id='nowPlaying';
    b.style.cssText='position:fixed;left:0;right:0;bottom:0;z-index:9998;display:none;align-items:stretch;gap:10px;padding:10px 14px;background:var(--bg2);border-top:1px solid var(--line);box-shadow:0 -2px 10px rgba(74,64,53,.12)';
    // 컬럼: (1) 제목+정지 (2) 진행바 — 유한 길이(유튜브뮤직)일 때만 timeupdate 가 표시, 라이브(라디오)엔 숨김
    b.innerHTML='<div style="flex:1;display:flex;flex-direction:column;gap:6px;min-width:0">'
      +'<div style="display:flex;align-items:center;gap:10px">'
      +'<span style="font-size:1.125rem">\u266a</span>'
      +'<span id="npTitle" style="flex:1;color:var(--txt);font-size:0.875rem;overflow:hidden;text-overflow:ellipsis;white-space:nowrap"></span>'
      +'<button onclick="stopRadioStream()" style="background:var(--acc);color:#fff;border:none;border-radius:18px;padding:8px 18px;font-size:0.9375rem;font-weight:bold">\u25a0 \uc815\uc9c0</button>'
      +'</div>'
      +'<div id="npSeekRow" style="display:none;align-items:center;gap:8px">'
      +'<span id="npCur" style="color:var(--dim);font-size:0.6875rem;font-variant-numeric:tabular-nums;min-width:34px;text-align:right">0:00</span>'
      +'<input id="npSeek" type="range" min="0" max="100" value="0" step="1" style="flex:1;accent-color:var(--acc);cursor:pointer">'
      +'<span id="npDur" style="color:var(--dim);font-size:0.6875rem;font-variant-numeric:tabular-nums;min-width:34px">0:00</span>'
      +'</div>'
      +'</div>';
    document.body.appendChild(b);
  }
  return b;
}
function _npShow(label){ _npLabel=label||''; const b=_npBar(); const t=document.getElementById('npTitle'); if(t) t.textContent=label||'\uc7ac\uc0dd \uc911'; b.style.display=_npInApp()?'flex':'none'; }
function _npHide(){ _npLabel=null; const b=document.getElementById('nowPlaying'); if(b) b.style.display='none'; }
/* 미니플레이어는 앱모드 전용이다 — 자율주행·조종실의 화면 하단은 채팅 입력창의 자리라,
   재생 중이라고 그 위를 덮으면 대화 자체가 막힌다(실사고 2026-09-02). 표면 판별은
   setSurface 가 갱신하는 전역 surface 를 그대로 재사용하고, 검색브라우저(forage)는
   setSurface 자신이 앱 탭으로 매핑하는 앱모드의 앱이라 같이 센다.
   숨김은 표시만 끄는 것이고 재생은 전역 audio 라 계속된다 — 앱 탭으로 돌아오면
   _npSync 가 같은 곡의 바를 그대로 되살린다. */
var _npLabel=null;
function _npInApp(){ return typeof surface==='undefined' || surface==='app' || surface==='forage'; }
function _npSync(){
  if(!_npLabel){ const b0=document.getElementById('nowPlaying'); if(b0) b0.style.display='none'; return; }
  const b=_npBar(); b.style.display=_npInApp()?'flex':'none';
}
/* 진행바(중간 점프): #radioAudio 는 실제 브라우저 <audio> 라 native seek 가 공짜.
   유한 길이(유튜브뮤직)면 스크러버를 띄우고, 라이브 스트림(라디오, duration=Infinity)이면 숨긴다. */
function _npFmtT(s){ if(!isFinite(s)||s<0) return '0:00'; s=Math.floor(s); var m=Math.floor(s/60), x=s%60, h=Math.floor(m/60); if(h>0){ m=m%60; return h+':'+String(m).padStart(2,'0')+':'+String(x).padStart(2,'0'); } return m+':'+String(x).padStart(2,'0'); }
var _npSeeking=false;
function npSeekTo(v){ var a=document.getElementById('radioAudio'); if(a && isFinite(a.duration)){ try{ a.currentTime=Number(v); }catch(e){} } }
function _npWireSeek(a){
  if(a._npWired) return; a._npWired=true;
  a.addEventListener('timeupdate',function(){
    if(_npSeeking) return;
    var row=document.getElementById('npSeekRow'), sk=document.getElementById('npSeek');
    var cur=document.getElementById('npCur'), du=document.getElementById('npDur');
    if(isFinite(a.duration) && a.duration>0){
      if(row) row.style.display='flex';
      if(sk){ sk.max=Math.floor(a.duration); sk.value=Math.floor(a.currentTime); }
      if(cur) cur.textContent=_npFmtT(a.currentTime);
      if(du) du.textContent=_npFmtT(a.duration);
    } else if(row){ row.style.display='none'; }  // 라이브(라디오)=무한 → 숨김
  });
  var sk=document.getElementById('npSeek');
  if(sk){
    sk.addEventListener('input',function(){ _npSeeking=true; var cur=document.getElementById('npCur'); if(cur) cur.textContent=_npFmtT(Number(sk.value)); });
    sk.addEventListener('change',function(){ npSeekTo(sk.value); _npSeeking=false; });
  }
}
function playRadioStream(url,vol,label){
  const a=_radioAudioEl();
  if(_radioHls){ try{_radioHls.destroy();}catch(e){} _radioHls=null; }
  if(typeof vol==='number') a.volume=Math.max(0,Math.min(1,vol/100));
  if(/\.m3u8/i.test(url) && window.Hls && Hls.isSupported()){
    _radioHls=new Hls(); _radioHls.loadSource(url); _radioHls.attachMedia(a);
    _radioHls.on(Hls.Events.MANIFEST_PARSED,()=>a.play().catch(()=>{}));
  } else { a.src=url; a.play().catch(()=>{}); }
  _npShow(label);
  _npSeeking=false;
  var row=document.getElementById('npSeekRow'); if(row) row.style.display='none';  // 새 곡=일단 숨김(메타 로드되면 timeupdate가 판단)
  var sk=document.getElementById('npSeek'); if(sk) sk.value=0;
  _npWireSeek(a);
}
// 음성 연결의 오디오와 섞지 않는다. 재생 대상이 모호하면 기존 대화로 넘긴다.
async function voicePlayerControl({action,volume}) {
  const radio = document.getElementById('radioAudio');
  const players = [...document.querySelectorAll('audio')].filter(a => a.currentSrc && !a.ended &&
    (a === radio || new URL(a.currentSrc,location.href).pathname === '/music/stream') &&
    (action === 'resume' ? a.paused && (a === radio || a.currentTime > 0) : !a.paused));
  if (players.length !== 1) return;
  const a = players[0], src = a.currentSrc;
  try {
    if (action === 'stop') {
      if (a === radio) stopRadioStream(true);
      else { a.pause(); a.currentTime = 0; }
      if (a.paused) return '음악을 멈췄어요.';
    } else if (action === 'pause') {
      a.pause();
      if (a.paused) return '음악을 일시정지했어요.';
    } else if (action === 'resume') {
      await a.play();
      if (a.currentSrc === src && !a.paused) return '이어서 재생했어요.';
    } else if (action === 'volume' && Number.isInteger(volume) && volume >= 0 && volume <= 100) {
      a.volume = volume / 100;
      if (Math.abs(a.volume - volume / 100) < 0.01) return '음량을 조절했어요.';
    }
  } catch { return '이 기기에서 재생을 제어하지 못했어요.'; }
  return '기기에서 재생 상태를 확인하지 못했어요.';
}
function stopRadioStream(onlyPlayer = false){
  if(_radioHls){ try{_radioHls.destroy();}catch(e){} _radioHls=null; }
  const a=document.getElementById('radioAudio'); if(a){ a.pause(); a.removeAttribute('src'); a.load(); }
  var row=document.getElementById('npSeekRow'); if(row) row.style.display='none';
  _npHide();
  if (onlyPlayer) return;
  /* 라디오 말고도 표면이 내는 소리는 다 멈춘다 — media_player 로 그려진 곡들(음악앱은 한 폴더가
     수백 곡이라 재생 중인 <audio> 를 찾아 누를 수가 없다). stop_in_client 규약의 뜻 그대로. */
  document.querySelectorAll('audio').forEach(function(el){ if(!el.paused) el.pause(); });
}
/* CCTV 영상(item2): 지도 마커 클릭 → 전체화면 <video> 오버레이로 HLS 재생.
   onclick 은 URL 대신 _streamUrls 정수 인덱스를 넘겨 따옴표 이스케이프 함정을 원천 회피. */
var _streamUrls=[], _cctvHls=null;
function playStream(idx){
  const url=_streamUrls[idx]; if(!url) return;
  let ov=document.getElementById('streamOverlay');
  if(!ov){
    ov=document.createElement('div'); ov.id='streamOverlay';
    ov.style.cssText='position:fixed;inset:0;background:#000;z-index:9999;display:flex';
    ov.innerHTML='<button onclick="closeStream()" style="position:absolute;top:12px;right:12px;z-index:2;background:rgba(0,0,0,.6);color:#fff;border:none;border-radius:20px;padding:8px 16px;font-size:1rem">✕ 닫기</button><video id="streamVideo" controls autoplay playsinline muted style="width:100%;height:100%;object-fit:contain"></video>';
    document.body.appendChild(ov);
  }
  ov.style.display='flex';
  const v=document.getElementById('streamVideo');
  if(_cctvHls){ try{_cctvHls.destroy();}catch(e){} _cctvHls=null; }
  if(/\.m3u8/i.test(url) && window.Hls && Hls.isSupported()){
    _cctvHls=new Hls(); _cctvHls.loadSource(url); _cctvHls.attachMedia(v);
    _cctvHls.on(Hls.Events.MANIFEST_PARSED,()=>v.play().catch(()=>{}));
  } else { v.src=url; v.play().catch(()=>{}); }
}
function closeStream(){
  if(_cctvHls){ try{_cctvHls.destroy();}catch(e){} _cctvHls=null; }
  const v=document.getElementById('streamVideo'); if(v){ v.pause(); v.removeAttribute('src'); v.load(); }
  const ov=document.getElementById('streamOverlay'); if(ov) ov.style.display='none';
}
/* 사진 라이트박스(image_grid): 썸네일 클릭 → 원본 이미지/동영상을 전체화면 오버레이로.
   full URL 은 클릭된 엘리먼트의 <img src>(이미 URL 인코딩됨)에서 파생 — 썸네일→원본 엔드포인트
   치환(thumbnail→image, video-thumbnail→video)+size 파라미터 제거. 따옴표 이스케이프 무필요. */
function openMediaFromEl(el){
  const im=el.querySelector('img'); if(!im) return;
  const src=im.getAttribute('src')||''; if(!src) return;
  const isVid=src.indexOf('video-thumbnail')>=0;
  const full=src.replace('/photo/video-thumbnail','/photo/video').replace('/photo/thumbnail','/photo/image').replace(/[?&]size=\d+/,'');
  let ov=document.getElementById('mediaOverlay');
  if(!ov){
    ov=document.createElement('div'); ov.id='mediaOverlay';
    ov.style.cssText='position:fixed;inset:0;background:rgba(0,0,0,.93);z-index:9999;display:flex;align-items:center;justify-content:center';
    ov.onclick=function(e){ if(e.target===ov||e.target.id==='mediaClose') closeMedia(); };
    ov.innerHTML='<button id="mediaClose" style="position:absolute;top:12px;right:12px;background:rgba(0,0,0,.6);color:#fff;border:none;border-radius:20px;padding:8px 16px;font-size:1rem">✕ 닫기</button><div id="mediaBody" style="max-width:100%;max-height:100%;display:flex;align-items:center;justify-content:center"></div>';
    document.body.appendChild(ov);
  }
  document.getElementById('mediaBody').innerHTML = isVid
    ? '<video src="'+full+'" controls autoplay playsinline style="max-width:100%;max-height:92vh"></video>'
    : '<img src="'+full+'" style="max-width:100%;max-height:92vh;object-fit:contain">';
  ov.style.display='flex';
}
function closeMedia(){
  const b=document.getElementById('mediaBody'); if(b) b.innerHTML='';
  const ov=document.getElementById('mediaOverlay'); if(ov) ov.style.display='none';
}
async function fireButton(bi,btn){
  const mode=CUR.mode, owner=CUR, out=document.getElementById('instOut');
  const b=(mode.buttons||[])[bi]; if(!b || CUR.scopeBusy) return;
  const vals=Object.assign({},gatherInputs(),VIEW_VARS||{});
  const missing=requiredInputMessage(mode,b.action,vals);
  if(missing){ if(out) out.innerHTML='<p role="status" class="muted">'+esc(missing)+'</p>'; return; }
  const unlock=lockInstrumentSelection();
  btn.disabled=true;
  /* $key=모드 입력값 치환(팔로우 $npub·보드 만들기 $name/$tag 등) — 데스크탑 fireButton 과 동일 의미 */
  try{ let d=unwrapFinalResult(await ibl(actionRequest(CUR.mode,b.action,vals)));
    if(b.phone_script && d && !d.error && d.success!==false){
      const response=await jfetch('/launcher/phone-app-script/'+encodeURIComponent(b.phone_script),
        {method:'POST',body:JSON.stringify(d)});
      d=await response.json();
      if(!response.ok || !d.success) throw new Error(d.error || '폰 앱 스크립트 실행 실패');
    }
    if(d&&d.stop_in_client){ stopRadioStream(); }
    else if(d&&(d.error||d.success===false)){ alert(d.error||d.message||'실패'); }
    else if(d&&d.url){ try{await navigator.clipboard.writeText(d.url);}catch(e){} alert((d.message||'발행 완료')+'\n\n링크가 복사되었습니다 — 친구에게 붙여넣으세요:\n'+d.url); }  // 발행 등 링크 반환 액션
    else if(b.render_result && CUR===owner && CUR.mode===mode && document.getElementById('instOut')===out){
      VIEW_CTX={view:mode.view,data:d,compose:mode.compose,refresh:'mode'};
      out.innerHTML=renderModeBody(mode,d); initMaps();
    }
    else if(b.refresh){ unlock(); runMode(); }  // 실행 후 현재 모드 재조회(토글/재생성 즉시 반영)
  }
  catch(e){ alert('실행 실패: '+e.message); }
  finally{ unlock(); btn.disabled=false; }
}
/* 최상단 고정 버튼(소개발행 등) — 탭 무관, CUR.inst.top_buttons 에서 실행 */
async function fireTop(i){
  const b=(CUR.inst.top_buttons||[])[i]; if(!b||!b.action) return;
  if(b.confirm && !confirm(b.confirm)) return;
  try{ const d=unwrapFinalResult(await ibl(actionRequest(CUR.inst,b.action,{})));
    if(d&&(d.error||d.success===false)){ alert(d.error||d.message||'실패'); } else{ alert((d&&d.message)||'완료'); }
  }
  catch(e){ alert('실행 실패: '+e.message); }
}

/* ----- 액션 템플릿·표시 템플릿 -----
   jget/actionRequest/viewList/applyFilter/statusGlyph 의 정본은 공용 렌더 코어
   (backend/static/app_render_core.js — 데스크탑과 단일 소스). 여기 남는 건 표면 차이 하나뿐:
   원격은 HTML 문자열을 만들므로 치환된 값을 esc() 해야 한다(데스크탑은 React 가 한다). */
function tpl(t,data){ return tplWith(t,data,esc); }
// blocks — 문서 IR 렌더. 블록 구조는 IR이 정본, 여기선 인라인 마크다운(**·`·[링크](url))만 얇게 해석.
function mdInline(t){
  return esc(t==null?'':String(t))
    .replace(/\*\*([^*]+)\*\*/g,'<strong>$1</strong>')
    .replace(/`([^`]+)`/g,'<code>$1</code>')
    // 기울임은 낱말 경계의 _짝_ 만(snake_case·URL 의 밑줄은 건드리지 않는다).
    .replace(/(^|[\s(])_([^_\n]+)_(?=$|[\s).,])/g,'$1<em>$2</em>')
    // 라벨 안의 대괄호 한 겹([속보] 같은 말머리)을 허용 — 기사 제목 링크가 통째로 원문 노출되던 자리(2026-10-06).
    .replace(/\[((?:[^\[\]]|\[[^\[\]]*\])+)\]\((https?:[^)\s]+)\)/g,'<a href="$2" target="_blank" rel="noopener">$1</a>');
}
function docBlockHtml(b){
  if(!b||typeof b!=='object') return '';
  const t=String(b.type||'paragraph');
  if(t==='heading'){ const l=Math.min(6,Math.max(1,parseInt(b.level)||2)); return '<div class="dh dh'+l+'">'+mdInline(b.text)+'</div>'; }
  if(t==='list'){
    const tag=b.ordered?'ol':'ul';
    return '<'+tag+'>'+(b.items||[]).map(it=>{
      const o=(it&&typeof it==='object')?it:null;
      const tx=o?String(o.text==null?'':o.text):String(it==null?'':it);
      const u=o&&o.url?String(o.url):'';
      return '<li>'+(u?'<a href="'+esc(u)+'" target="_blank" rel="noopener">'+esc(tx)+'</a>':mdInline(tx))+'</li>';
    }).join('')+'</'+tag+'>';
  }
  if(t==='table'){
    const cols=b.columns||[], rows=(b.rows||[]).filter(r=>Array.isArray(r));
    return '<div style="overflow-x:auto"><table class="dtab">'
      +(cols.length?'<thead><tr>'+cols.map(c=>'<th>'+esc(c==null?'':String(c))+'</th>').join('')+'</tr></thead>':'')
      +'<tbody>'+rows.map(r=>'<tr>'+r.map(c=>'<td>'+esc(c==null?'':String(c))+'</td>').join('')+'</tr>').join('')+'</tbody></table></div>';
  }
  if(t==='quote') return '<blockquote class="dq">'+mdInline(b.text)+(b.cite?'<cite>— '+esc(String(b.cite))+'</cite>':'')+'</blockquote>';
  if(t==='code') return '<pre class="dcode"><code>'+esc(b.text==null?'':String(b.text))+'</code></pre>';
  if(t==='divider') return '<hr class="dhr">';
  if(t==='image'){
    const s=String(b.src||b.path||'');
    return s?'<figure class="dfig"><img src="'+esc(s)+'" loading="lazy">'+(b.caption?'<figcaption>'+esc(String(b.caption))+'</figcaption>':'')+'</figure>':'';
  }
  return '<p class="dp">'+mdInline(b.text)+'</p>';
}

// recurrence 옵션(RECURRENCE_OPTS)·dateInputType 은 공용 렌더 코어가 정본 — 여기선 마크업만.
function _recurSelect(id,val){ const v=val||'none'; return '<select class="field" id="'+id+'">'+RECURRENCE_OPTS.map(o=>'<option value="'+o[0]+'"'+(o[0]===v?' selected':'')+'>'+o[1]+'</option>').join('')+'</select>'; }
