/* ===== 표면 토글 (폰: 3탭 — 창고·포식 없음, launcher_surface_phone 조립) ===== */
function setSurface(s){
  surface=s;
  ['autopilot','manual','app'].forEach(k=>{
    const t=document.getElementById('t-'+k); if(t) t.classList.toggle('on',k===s);
    document.getElementById('p-'+k).classList.toggle('on',k===s);
  });
  if(s==='app' && !appHomeRendered) renderAppHome();
  if(typeof _npSync==='function') _npSync();  /* 미니플레이어=앱모드 전용 — 표면이 바뀌면 다시 판단 */
}


// The local APK transfers one private message port to its foreground launcher document.
window.phoneConversation = (() => {
  const enabled = document.documentElement.classList.contains('phone-conversation');
  const idleMs = 30000;
  let port, foreground = false, phase = 'opening', token = 0, session, pending;
  let idleTimer, retryTimer, deadline = 0, needsChime = true;

  function label(text) { document.getElementById('phoneVoiceStatus').textContent = text; }
  function command(op, extra = {}) { port?.postMessage(JSON.stringify({op, token: ++token, ...extra})); }
  function clearTimers() { clearTimeout(idleTimer); clearTimeout(retryTimer); }
  function waitForWake(note = '') {
    clearTimers();
    phase = 'waiting';
    if (!foreground || !session?.loaded || session.running || pending) return;
    phase = 'waking';
    label(note || '“바둑아”라고 불러 주세요');
    command('wake');
  }
  function armDeadline() {
    clearTimeout(idleTimer);
    idleTimer = setTimeout(() => {
      if (phase === 'listening') waitForWake();
    }, Math.max(0, deadline - Date.now()));
  }
  function listen(first = false) {
    if (!foreground) return;
    phase = 'listening';
    if (first) { deadline = 0; needsChime = true; }
    command('listen', {chime: needsChime});
    if (deadline) armDeadline();
  }
  function error(message) {
    clearTimers();
    phase = 'error';
    command('stop');
    label(message);
  }
  async function submit(text) {
    clearTimers();
    const s = session, id = s?.id;
    if (!s || !apSessionLive(s,id) || !text.trim() || pending || s.running) {
      waitForWake(); return;
    }
    const job = {id, turn: null, previous: s.snapshot?.turn?.id};
    pending = job; phase = 'working'; label('명령을 처리하고 있습니다');
    try {
      const receipt = await apSessionRequest(s,'/'+encodeURIComponent(id)+'/messages','POST',{message:text,voice:true});
      if (pending !== job || !apSessionLive(s,id)) return;
      if (receipt.session_id !== id || !receipt.turn_id) throw Error('명령 접수 결과를 확인할 수 없습니다.');
      job.turn = receipt.turn_id;
      await apSessionSnapshot(s,id);
      snapshot(s);
    } catch (e) {
      if (pending !== job) return;
      pending = null;
      waitForWake('접수 확인 실패 · '+e.message+' · 기록을 확인한 뒤 다시 불러 주세요');
    }
  }
  function spoken(text) {
    const paragraphs = text.trim().split(/\n\s*\n/);
    const lead = paragraphs.find(p => !/^\s*(?:#{1,6} |```|\|)/.test(p)) || text;
    const plain = lead.replace(/```[\s\S]*?(?:```|$)/g,' ').replace(/!?(?:\[([^\]]+)\])\([^)]+\)/g,'$1')
      .replace(/https?:\/\/\S+/g,'').replace(/^[\s#>*|\-]+/gm,'').replace(/[*_`|]/g,'')
      .replace(/\s+/g,' ').trim();
    if (!plain) return '결과를 화면에서 확인해 주세요.';
    if (plain.length <= 240) return plain;
    const first = plain.slice(0,220), end = Math.max(first.lastIndexOf('. '),first.lastIndexOf('? '),first.lastIndexOf('! '));
    return (end > 15 ? first.slice(0,end+1) : first.slice(0,first.lastIndexOf(' ') > 0 ? first.lastIndexOf(' ') : 220))+' 자세한 내용은 화면에 있습니다.';
  }
  function snapshot(s) {
    if (!enabled || !s.loaded || !apSessionLive(s)) return;
    session = s;
    if (!foreground) return;
    if (pending?.turn) {
      const turn = s.snapshot?.turn;
      if (!turn || turn.id === pending.previous || (turn.id === pending.turn && turn.state === 'running')) return;
      const row = s.messages.filter(r => r.role === 'assistant' && r.turn_id === pending.turn).pop();
      if (turn.id !== pending.turn) {
        pending = null;
        waitForWake('다른 작업이 시작됐습니다. 이전 명령 결과는 대화 기록에서 확인해 주세요.');
        return;
      }
      // history and turn state are read in sequence. If completion landed between the two reads,
      // allow the next snapshot to bring in the saved assistant message.
      if (turn.state === 'completed' && !row && !pending.checkedEmpty) {
        pending.checkedEmpty = true;
        return;
      }
      pending = null;
      const reply = turn.state === 'completed' ? row?.content : (turn.error || '작업이 중단됐습니다.');
      phase = 'speaking'; label('답변을 읽고 있습니다');
      command('speak',{text:spoken(reply || '저장된 답변이 없습니다. 대화 기록을 확인해 주세요.')});
    } else if (!pending && ['opening','waiting'].includes(phase)) waitForWake();
  }
  function receive(message) {
    if (message.event === 'pause') {
      foreground = false; clearTimers(); ++token;
      phase = pending ? 'working' : 'waiting'; return;
    }
    if (message.event === 'resume') {
      foreground = true;
      if (pending && session) snapshot(session); else waitForWake();
      return;
    }
    if (message.event === 'unavailable') { error(message.message); return; }
    if (!foreground || message.token !== token) return;
    switch (message.event) {
      case 'detected':
        if (phase === 'waking') { label('마이크를 준비하고 있습니다'); listen(true); }
        break;
      case 'ready':
        if (phase !== 'listening') break;
        needsChime = false;
        if (!deadline) deadline = Date.now()+idleMs;
        label('듣고 있습니다'); armDeadline(); break;
      case 'speech':
        if (phase === 'listening') { deadline = Date.now()+idleMs; armDeadline(); }
        break;
      case 'speechEnd': clearTimeout(idleTimer); break;
      case 'empty':
        if (!deadline) deadline = Date.now()+idleMs;
        if (Date.now() >= deadline) waitForWake();
        else retryTimer = setTimeout(() => listen(),300);
        break;
      case 'result':
        if (phase === 'listening') { ++token; void submit(message.text); }
        break;
      case 'done': if (phase === 'speaking') listen(true); break;
      case 'error':
        if (phase === 'listening' || phase === 'speaking') waitForWake(message.message+' · 다시 부르려면 “바둑아”');
        else error(message.message);
        break;
    }
  }
  if (enabled) window.addEventListener('message', event => {
    if (event.source != null || event.data !== 'indiebiz-phone-voice' || !event.ports[0] || port) return;
    port = event.ports[0];
    port.onmessage = e => receive(JSON.parse(e.data));
  });
  const lastTargetKey = 'phone-conversation-target';
  function remember(target) {
    try { localStorage.setItem(lastTargetKey,JSON.stringify(target)); } catch {}
  }
  async function open() {
    setSurface('autopilot');
    let last;
    try { last = JSON.parse(localStorage.getItem(lastTargetKey)); } catch {}
    if (last?.target === 'agent' && last.project_id && last.agent_id) {
      try {
        const response = await jfetch('/chat-sessions?'+new URLSearchParams(last));
        if (response.ok) {
          apChat = {type:'agent',projectId:last.project_id,agentId:last.agent_id,agentName:null};
          apOpenChat('프로젝트 대화','');
          return;
        }
        if (response.status !== 404) throw Error('HTTP '+response.status);
      } catch (e) {
        label('이전 대화를 열 수 없습니다 · '+e.message);
        return;
      }
    }
    apPickSystem();
  }
  return {enabled, open, remember, snapshot};
})();
