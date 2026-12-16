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


// 대화 모드 = 회원 대화창과 같은 구성. 폰 '대화' 프로젝트의 세션을 대화창으로 보이고,
// '대화 시작' 버튼으로 음성대화를 켜고 끈다(호출어 없음). 글은 아래 입력창으로 같은 세션에 보낸다.
// 로컬 APK 는 앞에 떠 있는 런처 문서에만 메시지 포트를 넘긴다(일시정지·마이크 권한·시작음).
window.phoneConversation = (() => {
  const enabled = document.documentElement.classList.contains('phone-conversation');
  const idleMs = 30000;
  const $ = id => document.getElementById(id);
  let port, paused = false, blocked = false, active = null, opening = false, standby = '', voiceSession = null;
  function label(text) { $('phoneVoiceStatus').textContent = text || ''; }
  function command(op) { port?.postMessage(JSON.stringify({op})); }
  function shown(phase, message) {
    const button = $('phoneVoice');
    button.className = phase === 'off' ? '' : phase;
    button.textContent = phase === 'off' ? '대화 시작' : phase === 'starting' ? '연결 취소' : '대화 끝내기';
    button.setAttribute('aria-pressed', String(phase !== 'off'));
    label(message || (phase === 'starting' ? '음성모델에 연결하고 있습니다' : phase === 'on' ? '듣고 있습니다' : ''));
  }
  function stop() { active?.stop(); }
  // 대화 시작은 보고 있는 대화에서 이어 간다(회원 대화창과 같다). 새로 하려면 '새 대화'.
  async function current() {
    const s = apSessionContext;
    if (s && apSessionLive(s) && s.id && s.loaded) return s;
    return apOpenVoiceSession();
  }
  async function toggle() {
    if (active) { stop(); return; }
    if (opening || paused) return;
    opening = true; standby = '';
    shown('starting', '대화를 여는 중입니다');
    let s;
    try { s = await current(); }
    catch (e) { opening = false; shown('off', '대화를 열지 못했습니다 · ' + e.message); return; }
    opening = false;
    if (paused) { shown('off', standby); return; }
    if (!active) start(s);
  }
  function start(s) {
    const id = s.id;
    voiceSession = {s, id};
    const request = chatTasks.bind(id,(sid, path, method, body) => {
      if (!apSessionLive(s,id)) throw Error('대화가 변경되었습니다.');
      // 폰 실행자는 진행 중 수정을 받지 않는다 — 고친 요청은 지금 작업이 끝나면 이어서 맡긴다.
      if (path === '/steer') return Promise.resolve({accepted:false, after_turn:true});
      // 폰은 음성으로 오간 말을 그 대화에 직접 저장한다(/voice-transcript) — 흔적을 따로 보내지 않는다.
      if (path === '/voice-said' || path === '/voice-ready') return Promise.resolve({});
      return apSessionRequest(s,'/'+encodeURIComponent(sid)+path,method,
        path === '/messages' ? {...body,voice:true} : body);
    });
    let lastActive = Date.now(), working = false, idleTimer = null, flushTimer, segment, chimed = false;
    let writes = Promise.resolve();
    function flush() {
      clearTimeout(flushTimer);
      if (!segment) return;
      const row = segment;
      segment = null;
      // 화면이 다른 대화로 옮겨 갔어도 말한 그 대화에 남긴다.
      if (row.text.trim()) writes = writes.then(() =>
        apSessionRequest(s,'/'+encodeURIComponent(id)+'/voice-transcript','POST',row)
      ).catch(e => { if (apSessionLive(s,id)) label('음성 기록 저장 실패 · '+e.message); });
    }
    const observer = {
      media:control=>voicePlayerControl(control),
      inspect:text=>inspectTask(request,text,chatTasks.get(id)),
      notice:text=>{if(active===call) label(text);},
      busy(value) {
        working = value;
        lastActive = Date.now();
        if (value) flush();
        else if (active === call) shown('on', '');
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
      } catch { /* 통계를 못 읽어도 받아쓰기 활동은 센다 */ }
      if (active !== call) return;
      if (!working && Date.now() - lastActive >= idleMs) {
        // 30초 동안 말이 없으면 연결을 닫는다. 대화는 화면에 남고, 다시 누르면 이어진다.
        standby = '대기 모드입니다. 대화 시작을 누르면 이어집니다.';
        call.stop();
        return;
      }
      idleTimer = setTimeout(checkIdle, 400);
    }
    const call = createChatVoice(request, (phase, message) => {
      if (active !== call) return;
      if (phase === 'off') {
        active = null; voiceSession = null;
        clearTimeout(idleTimer);
        flush();
        shown('off', message || standby);
      } else if (phase === 'starting') shown('starting', '');
      else {
        if (!chimed) { chimed = true; command('chime'); }
        shown('on', message);
        if (!idleTimer) { lastActive = Date.now(); idleTimer = setTimeout(checkIdle,400); }
      }
    }, observer);
    active = call;
    void call.start();
  }
  // 세션 목록을 다시 읽을 때마다 불린다 — 제목을 고치고, 다른 대화를 고르면 음성을 끊는다.
  function snapshot(s) {
    if (!enabled || !apSessionLive(s)) return;
    const item = s.items.find(x => x.id === s.id);
    $('phoneTalkTitle').textContent = item?.title || '';
    if (active && voiceSession && (voiceSession.s !== s || voiceSession.id !== s.id)) stop();
  }
  function receive(message) {
    if (message.event === 'pause') {
      paused = true;
      if (active) { standby = '화면을 떠나 대화를 멈췄습니다. 대화 시작을 누르면 이어집니다.'; stop(); }
      return;
    }
    // 마이크를 허용하지 않았다는 알림은 허용되어 다시 앞에 오면 지운다.
    if (message.event === 'resume') { paused = false; if (!active && !opening && blocked) label(''); blocked = false; return; }
    if (message.event === 'unavailable') { blocked = true; label(message.message); }
  }
  if (enabled) {
    window.addEventListener('message', event => {
      if (event.source != null || event.data !== 'indiebiz-phone-voice' || !event.ports[0] || port) return;
      port = event.ports[0];
      port.onmessage = e => receive(JSON.parse(e.data));
    });
    $('phoneVoice').addEventListener('click', () => void toggle());
    $('phoneTalkPast').addEventListener('click', () => apOpenSessionHistory());
    $('phoneTalkNew').addEventListener('click', () => void fresh());
  }
  // 새 대화 = 폰 '대화' 프로젝트의 새 세션(말 없이 끝난 빈 세션은 다시 쓰므로 눌러도 쌓이지 않는다).
  async function open(resumeQuestion = true) {
    setSurface('autopilot');
    if (opening) return false;
    opening = true;
    try { await apOpenVoiceSession(resumeQuestion); return true; }
    catch (e) { label('대화를 열지 못했습니다 · ' + e.message); return false; }
    finally { opening = false; }
  }
  async function fresh() {
    stop();
    standby = '';
    $('phoneTalkNew').disabled = true;
    if (await open(false) && !active) shown('off', '');
    $('phoneTalkNew').disabled = false;
  }
  return {enabled, open, snapshot, stop};
})();
