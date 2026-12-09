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
  let port, foreground = false, token = 0, session, selected, active, waking = false, opening = false;
  function label(text) { document.getElementById('phoneVoiceStatus').textContent = text; }
  function command(op) { port?.postMessage(JSON.stringify({op, token: ++token})); }
  function wake(note) {
    if (!foreground || !session?.loaded || !apSessionLive(session, selected) || active || waking || opening) return;
    waking = true;
    label(note || '“바둑아”라고 불러 주세요');
    command('wake');
  }
  async function start() {
    if (!waking || active || opening) return;
    waking = false;
    // 부를 때마다 폰 '대화' 프로젝트의 새 세션에서 연다 — 끊겼다 이어도 실행 문맥이 쌓이지 않는다.
    opening = true;
    label('대화를 여는 중입니다');
    let s;
    try { s = await apOpenVoiceSession(); }
    catch (e) { opening = false; wake('대화를 열지 못했습니다 · ' + e.message); return; }
    opening = false;
    if (!foreground || active) return;
    session = s; selected = s.id;
    const id = selected;
    const request = (path, method, body) => {
      if (!apSessionLive(s,id)) throw Error('대화가 변경되었습니다.');
      // 폰 실행자는 진행 중 수정을 받지 않는다 — 고친 요청은 지금 작업이 끝나면 이어서 맡긴다.
      if (path === '/steer') return Promise.resolve({accepted:false, after_turn:true});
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
  // 대화 모드는 폰 '대화' 프로젝트를 연다(빈 세션은 다시 쓰므로 열기만 해서는 쌓이지 않는다).
  async function open() {
    setSurface('autopilot');
    opening = true;
    try { await apOpenVoiceSession(); }
    catch (e) { label('대화를 열지 못했습니다 · ' + e.message); }
    finally { opening = false; wake(); }
  }
  return {enabled, open, snapshot};
})();
