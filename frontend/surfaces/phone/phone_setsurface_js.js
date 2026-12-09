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
  let port, foreground = false, token = 0, session, selected, active, waking = false;
  function label(text) { document.getElementById('phoneVoiceStatus').textContent = text; }
  function command(op) { port?.postMessage(JSON.stringify({op, token: ++token})); }
  function wake(note) {
    if (!foreground || !session?.loaded || !apSessionLive(session, selected) || active || waking) return;
    waking = true;
    label(note || '“바둑아”라고 불러 주세요');
    command('wake');
  }
  function start() {
    if (!waking || active) return;
    waking = false;
    const s = session, id = selected;
    const request = (path, method, body) => {
      if (!apSessionLive(s,id)) throw Error('대화가 변경되었습니다.');
      if (path === '/steer') return Promise.resolve({accepted:false, reason:'폰에서는 실행 중인 작업을 수정할 수 없어요.'});
      return apSessionRequest(s,'/'+encodeURIComponent(id)+path,method,
        path === '/messages' ? {...body,voice:true} : body);
    };
    let lastActive = Date.now(), working = false, idleTimer, flushTimer, segment;
    let writes = Promise.resolve();
    function flush() {
      clearTimeout(flushTimer);
      if (!segment) return;
      const row = segment;
      segment = null;
      // Save to the original session even if the screen has since selected another one.
      if (row.text.trim()) writes = writes.then(() =>
        apSessionRequest(s,'/'+encodeURIComponent(id)+'/voice-transcript','POST',row)
      ).catch(e => {
        if (foreground && apSessionLive(s,id)) label('음성 기록 저장 실패 · '+e.message);
      });
    }
    const observer = {
      busy(value) {
        working = value;
        lastActive = Date.now();
        if (value) flush();
      },
      transcript(fragment) {
        lastActive = Date.now();
        const role = fragment.user ? 'user' : 'assistant';
        if (segment && (segment.role !== role || segment.text.length + fragment.text.length > 15000)) flush();
        if (!segment) segment = {role, text:'', segment:crypto.randomUUID()};
        segment.text += fragment.text;
        clearTimeout(flushTimer);
        flushTimer = setTimeout(flush, 1400);
      }
    };
    async function checkIdle() {
      if (active !== call) return;
      try {
        if (await call.audioActive() || working) lastActive = Date.now();
      } catch { /* transcript activity still counts if WebRTC stats are unavailable */ }
      if (active !== call) return;
      if (!working && Date.now() - lastActive >= idleMs) { call.stop(); return; }
      idleTimer = setTimeout(checkIdle, 400);
    }
    const call = createChatVoice(request, (phase, message) => {
      if (active !== call) return;
      if (phase === 'off') {
        active = null;
        clearTimeout(idleTimer);
        flush();
        wake(message ? message+' · 다시 부르려면 “바둑아”' : '');
      } else if (phase === 'starting') label('음성모델에 연결하고 있습니다');
      else if (message) label(message);
      else {
        command('chime');
        label('듣고 있습니다');
        lastActive = Date.now();
        idleTimer = setTimeout(checkIdle,400);
      }
    }, observer);
    active = call;
    void call.start();
  }
  function snapshot(s) {
    if (!enabled || !s.loaded || !apSessionLive(s)) return;
    if (selected !== s.id || session !== s) {
      session = s; selected = s.id; waking = false;
      active?.stop();
    }
    wake();
  }
  function receive(message) {
    if (message.event === 'pause') {
      foreground = false; waking = false; ++token; active?.stop(); return;
    }
    if (message.event === 'resume') { foreground = true; wake(); return; }
    if (message.event === 'unavailable') { label(message.message); return; }
    if (!foreground || message.token !== token) return;
    if (message.event === 'detected') start();
    if (message.event === 'error') label(message.message);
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
