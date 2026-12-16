/* Realtime voice and foreground chat control shared by the remote HTML, phone and desktop React hosts.
   The hub's voice settings pick the transport: OpenAI GPT-Live over WebRTC or Gemini Live over WebSocket.
   The bound request function always targets the chat selected at call creation. */
// Called both when a voice-enabled view becomes ready and when its button is pressed.
async function prepareChatVoice(request) {
  try { return await request('/voice-config','GET',{}); }
  catch { return {}; } // Older hubs and phones only support the OpenAI transport.
}

function createChatVoice(request, changed, observer = {}) {
  let closed = false, ready = false, timer, handshakeTimer, transport = null, stream;
  let pending = Promise.resolve(), consumed = -1, inspected = -1, observation;
  const sentRequests = new Map();
  const requestKey = id => {
    if (!sentRequests.has(id)) sentRequests.set(id,'voice-'+crypto.randomUUID());
    return sentRequests.get(id);
  };
  // 누른 때부터 각 구간이 끝난 시각(ms) — 연결되면 호스트의 기록에 남긴다(/voice-ready).
  let began = 0;
  const took = {};
  const lap = name => { took[name] = Date.now() - began; };
  let spoken = null, spokenTimer;   // 서버에 흔적으로 남길, 아직 보내지 않은 말(같은 사람의 이어진 말 한 덩이)
  const fragments = [], seen = new Set(), delegations = new Set(), watching = new Map();
  // 실행 중인 작업이 끝나면 맡길 요청(정정·새 요청). 버리지 않고 순서대로 넘긴다.
  const queued = [];
  let dispatches = 0;
  const busy = () => observer.busy?.(dispatches > 0 || watching.size > 0 || queued.length > 0);
  const delay = ms => new Promise(resolve => setTimeout(resolve, ms));

  function stop(error = '') {
    if (closed) return;
    clearTimeout(observation);
    flushSpoken();
    closed = true;
    clearTimeout(timer);
    clearTimeout(handshakeTimer);
    window.removeEventListener('pagehide', leave);
    document.removeEventListener('visibilitychange', visibility);
    stream?.getTracks().forEach(track => track.stop());
    transport?.close();
    changed('off', error);
  }
  function leave() { stop(); }
  function visibility() { if (document.hidden) stop(); }
  function failed(error) { stop(error?.message || '음성 연결이 끊어졌습니다.'); }
  function opened() {
    if (ready || closed) return;
    ready = true; clearTimeout(handshakeTimer); changed('on','');
    lap('on');
    // 기록만 하는 길이라 실패는 대화를 막지 않는다(그 경로가 없는 호스트 포함).
    Promise.resolve().then(() => request('/voice-ready','POST',{took:{...took}})).catch(() => {});
    poll().catch(failed);
  }

  function say(id, text) { transport?.say(id, text); }
  function data(id, text) { transport?.data(id, text); }
  function tellResult(id, status) {
    // Bound every append (OpenAI limit 500 tokens per append), preserving the conclusion of long reports.
    const chars = Array.from(status.continuity ? taskNotice(status) : status.detail || '');
    const size = transport?.chunk || 100;
    for (let i = 0; i < chars.length; i += size) {
      data(id, '작업 결과 자료: ' + chars.slice(i, i + size).join(''));
    }
    const states = {running:'실행 중', failed:'실패', cancelled:'취소', interrupted:'중단', completed:'응답 도착', idle:'진행 중인 작업 없음'};
    say(id, '작업 상태: ' + (states[status.state] || status.state) +
      (chars.length ? '. 방금 받은 자료의 확인된 핵심만 한 문장으로 알려주세요.' : '. 추가로 확인한 결과는 없습니다.'));
  }
  async function submit(id, message, memory, extra = {}) {
    const result = await request('/messages','POST',{message,request_id:requestKey(id),...extra,...(memory ? {memory} : {})});
    if (result.state === 'queued' || result.state === 'held') {
      say(id, '후속 요청을 저장했습니다. 현재 작업에는 아직 반영되지 않았습니다.');
      return;
    }
    if (!result.turn_id) throw Error('접수한 요청을 확인하지 못했습니다.');
    watching.set(result.turn_id,id);
    if (extra.replace_turn_id) {
      watching.delete(extra.replace_turn_id);
      say(id, result.replaced_turn_id ? '앞 작업에 중단을 요청하고 정정한 요청을 접수했습니다.' :
        '앞 작업이 끝나 정정한 요청을 새로 접수했습니다.');
    } else data(id,'에이전트가 작업을 접수했다. 실행 결과는 아직 없다.');
  }
  function enqueue(id, message, memory) {
    queued.push({id, message, memory}); busy();
    data(id,'지금 실행 중인 작업이 끝나면 이 요청을 이어서 에이전트에게 맡긴다. 아직 접수 전이고 결과도 없다.');
  }
  async function poll() {
    for (const [turn, id] of watching) {
      const status = await request('/voice-state', 'GET', {turn_id:turn,watch:true});
      if (closed) return;
      if (!watching.has(turn)) continue;
      if (status.state !== 'running') {
        watching.delete(turn);
        tellResult(id, status);
        busy();
      }
    }
    if (queued.length && !closed) {
      const state = await request('/voice-state', 'GET', {});
      if (closed) return;
      if (state.state !== 'running') {
        const next = queued.shift();
        await submit(next.id, next.message, next.memory);
        busy();
      }
    }
    if (!closed) timer = setTimeout(() => poll().catch(failed), 1200);
  }
  function heard(text, user, start, end) {
    fragments.push({text, user, start, end});
    observer.transcript?.(fragments.at(-1));
    // 위임 없는 발화는 화면 갱신만 한다. 전사로 실행·취소를 시작하지 않는다.
    if (user && observer.inspect) {
      clearTimeout(observation);
      observation = setTimeout(async () => {
        if (closed || consumed >= start || dispatches) return;
        const speech = typeof withoutEcho === 'function' ? withoutEcho(fragments) : fragments;
        const text = speech.filter(f => f.user && f.start > Math.max(inspected,consumed) && f.start <= start)
          .map(f => f.text).join('').trim().slice(-2400);
        if (!text) return;
        inspected = start;
        try {
          const status = await observer.inspect(text);
          if (closed || consumed >= start || !status) return;
          observer.notice?.(taskNotice(status));
          if (transport?.notify) transport.notify(taskNotice(status));
        } catch { /* 작업을 새 요청으로 바꾸지 않는다. */ }
      }, 1600);
    }
    if (fragments.length > 1200) fragments.shift();
    const role = user ? 'user' : 'assistant';
    if (spoken && (spoken.role !== role || spoken.text.length + text.length > 600)) flushSpoken();
    spoken = spoken || {role, text:''};
    spoken.text += text;
    clearTimeout(spokenTimer);
    spokenTimer = setTimeout(flushSpoken, 1500);
  }
  // 음성으로 오간 말을 호스트의 기록에 남긴다(/voice-said) — 음성모델이 에이전트에게 맡기지 않고 직접 답한 말도
  // 서버에서 찾을 수 있게. 기록만 하는 길이라 실패는 대화를 막지 않는다(그 경로가 없는 옛 허브 포함).
  function flushSpoken() {
    clearTimeout(spokenTimer);
    const row = spoken;
    spoken = null;
    const text = row?.text.trim();
    if (text) Promise.resolve().then(() => request('/voice-said','POST',{role:row.role, text})).catch(() => {});
  }
  // 스피커 소리가 마이크로 새면(에코 제거가 놓친 구간) 음성모델의 말이 사용자의 말로도 받아 적힌다
  // (2026-12-12 회원 대화창 실측: 그 문장이 사용자 발화로 맡겨지고 기억에도 남았다).
  // 음성모델이 방금 한 말과 글자가 길게 겹치는 사용자 쪽 받아 적기는 맡기는 요청에서 뺀다.
  // 사람도 방금 들은 이름을 되받아 말하므로, 긴 겹침(ECHO_PROOF)이 한 번이라도 있어 소리가 새는 것이
  // 드러난 연결에서만 짧은 겹침(ECHO_RUN)까지 뺀다. 화면·기록에 흘려보내는 받아 적기는 그대로 둔다.
  const ECHO_PROOF = 16, ECHO_RUN = 8, ECHO_LAG = 2000, ECHO_LEAD = 500;
  function withoutEcho(timeline) {
    const letters = f => Array.from(f.text, (c, at) => ({c:c.toLowerCase(), at, f})).filter(x => /[\p{L}\p{N}]/u.test(x.c));
    const said = timeline.filter(f => !f.user).flatMap(letters), got = timeline.filter(f => f.user).flatMap(letters);
    const where = new Map(), until = f => Number.isFinite(f.end) ? f.end : f.start;
    said.forEach((x, j) => { if (!where.has(x.c)) where.set(x.c, []); where.get(x.c).push(j); });
    const runs = [];
    for (let i = 0; i < got.length;) {
      let best = 0;
      for (const j of where.get(got[i].c) || []) {
        // 되먹임은 그 말이 나온 직후에만 들린다. 한참 뒤에 같은 말을 하는 것은 사용자다.
        if (said[j].f.start > until(got[i].f) + ECHO_LEAD || until(said[j].f) < got[i].f.start - ECHO_LAG) continue;
        let n = 0;
        while (i + n < got.length && j + n < said.length && got[i + n].c === said[j + n].c) n++;
        if (n > best) best = n;
      }
      if (best >= ECHO_RUN) runs.push([i, best]);
      i += best >= ECHO_RUN ? best : 1;
    }
    if (!runs.some(([, n]) => n >= ECHO_PROOF)) return timeline;
    const echoed = new Map();
    for (const [i, n] of runs) for (const x of got.slice(i, i + n)) {
      if (!echoed.has(x.f)) echoed.set(x.f, new Set());
      echoed.get(x.f).add(x.at);
    }
    return timeline.map(f => {
      const gone = echoed.get(f);
      if (!gone) return f;
      // 빠진 글자에 붙어 있던 띄어쓰기·문장부호도 같이 뺀다.
      const chars = Array.from(f.text), letter = c => /[\p{L}\p{N}]/u.test(c);
      let text = '', dropping = gone.has(chars.findIndex(letter));
      chars.forEach((c, at) => {
        if (letter(c)) dropping = gone.has(at);
        if (!dropping) text += c;
      });
      return text.trim() ? {...f, text} : null;
    }).filter(Boolean);
  }
  async function dispatch(id, position, hint = '', attachmentDraft) {
    // Delegations carry a position in the conversation, not the words. Give delayed transcripts time to arrive.
    await delay(450);
    if (closed) return;
    // Gemini transcripts carry no timestamps, so its position is read after the wait.
    const offset = typeof position === 'function' ? position() : position;
    const timeline = withoutEcho(fragments.filter(f => f.start <= offset).sort((a,b) => a.start - b.start));
    const fresh = timeline.filter(f => f.user && f.start > consumed);
    // Use prior turns as context; only the latest speech group may initiate an action.
    const newest = [];
    for (const f of fresh) {
      const previous = newest.at(-1);
      // A backchannel can land between two syllables of uninterrupted user speech.
      // A speaker change separates requests only if the user also paused.
      const paused = previous && f.start - previous.end > 700;
      if (paused && timeline.some(other => !other.user && other.start >= previous.end && other.end <= f.start)) newest.length = 0;
      newest.push(f);
    }
    // Gemini also names the request; it is a fallback for missing transcripts, never a substitute for the user's words.
    const utterance = (newest.map(f => f.text).join('').trim() || hint).trim();
    if (!utterance) { say(id,'명령을 확인하지 못했어요. 다시 말씀해 주세요.'); return; }
    if (utterance.length > 2400) { say(id,'지시를 짧게 다시 말씀해 주세요.'); return; }
    const history = [];
    for (const f of timeline.filter(f => !newest.length || f.start < newest[0].start)) {
      if (history.at(-1)?.user === f.user) history.at(-1).text += f.text;
      else history.push({user:f.user, text:f.text});
    }
    let context = history.map(f => (f.user ? '사용자 ' : 'AI ') + f.text).join('\n');
    if (hint && newest.length) context += '\n음성모델이 정리한 요청: ' + hint;
    context = context.slice(-2400);
    consumed = offset;
    const state = await request('/voice-state', 'GET', {});
    const turn = state.state === 'running' ? state.turn_id : '';
    if (closed) return;
    const correction = !attachmentDraft && turn && state.voice_request && newest.some(f => f.text.trim());
    const decision = await request('/voice-intent','POST',{utterance, context, turn_id:turn,
      ...(correction ? {voice_correction:true} : {})});
    if (closed) return;
    if (decision.media && !newest.some(f => f.text.trim())) {
      say(id,'재생 명령을 다시 말씀해 주세요.'); return;
    }
    if (decision.media && !turn && !queued.length && observer.media) {
      const reply = await observer.media(decision.media);
      if (closed) return;
      if (reply) { say(id, reply); return; }
    }
    if (correction && decision.kind === 'replace') {
      await submit(id,decision.message,undefined,{replace_turn_id:turn});
      return;
    }
    const ref = state.continuity && state.turn_id ? {turn_id:state.turn_id,session_id:state.session_id} : {};
    const after = {...ref, after_turn_id:state.turn_id, revision:state.revision};
    delete after.turn_id;
    if (decision.kind === 'status') {
      const status = await request('/voice-state','GET',state.continuity ? ref : turn ? {turn_id:turn} : {});
      tellResult(id,status); return;
    }
    if (decision.kind === 'clarify') { say(id, Array.from(decision.message).slice(0,100).join('')); return; }
    // 첨부는 원래 질문과 함께 독립 접수한다. 상태 확인·취소는 대기 중인 첨부를 쓰지 않는다.
    if (attachmentDraft && ['new','followup','steer'].includes(decision.kind)) {
      await submit(id, utterance, undefined, {attachmentDraft,
        ...(turn && state.continuity ? {after_turn_id:turn} : {})});
      return;
    }
    // 끝난 작업에 대한 정정은 새 요청이다. 실행 중이면 끝나는 대로 이어서 맡긴다 — 어느 쪽도 버리지 않는다.
    if (state.continuity && state.turn_id && (decision.kind === 'followup' || (turn && decision.kind === 'new'))) {
      await submit(id,decision.message,decision.memory,after);
    } else if (decision.kind === 'new' || decision.kind === 'followup' || (decision.kind === 'steer' && !turn)) {
      if (turn || queued.length) enqueue(id, decision.message, decision.memory);
      else await submit(id, decision.message, decision.memory);
    } else if (!turn) {
      say(id,'중단할 실행 중인 작업이 없습니다.');
    } else if (decision.kind === 'steer') {
      const receipt = await request('/steer','POST',{message:decision.message,turn_id:turn,request_id:requestKey(id),...ref});
      if (receipt.accepted && !watching.has(turn)) watching.set(turn,id);
      if (receipt.accepted) say(id,'추가 지시를 접수했습니다. 반영은 아직 확인되지 않았습니다.');
      else if (receipt.after_turn && state.continuity) await submit(id,decision.message,undefined,after);
      else if (receipt.after_turn) enqueue(id, decision.message);
      else say(id,receipt.reason || '추가 지시를 접수하지 못했습니다.');
    } else if (decision.kind === 'cancel') {
      const result = await request('/cancel','POST',{turn_id:turn,...ref});
      say(id,result.cancelled ? '작업에 중단을 요청했습니다.' : '대상 작업이 이미 끝났습니다.');
    }
  }
  function delegate(id, offset, hint) {
    if (!id || delegations.has(id) || !(typeof offset === 'function' || Number.isFinite(offset))) return;
    delegations.add(id);
    dispatches++; busy();
    // 위임 뒤 전사·분류를 기다리는 동안 새로 고른 파일이 앞 질문에 실리지 않도록 한다.
    const attachmentDraft = observer.attachmentDraft?.();
    pending = pending.then(() => dispatch(id,offset,hint,attachmentDraft)).catch(error => {
      const message = error?.message || '요청 접수 여부를 확인하지 못했습니다.';
      if (!closed) { changed('on',message); say(id, Array.from(message).slice(0,100).join('')); }
    }).finally(() => { transport?.settle?.(id); dispatches--; if (!closed) busy(); });
  }

  /* ---- OpenAI GPT-Live: WebRTC media + data channel events ---- */
  function openaiTransport() {
    let pc, channel, audio;
    const energy = new Map();
    function append(type, id, content) {
      if (closed || !ready || channel?.readyState !== 'open') return;
      channel.send(JSON.stringify({type, event_id:crypto.randomUUID(), delegation_id:id, content}));
    }
    function event(message) {
      if (message.type === 'session.closed') { stop(); pc?.close(); return; }
      if (closed) return;
      if (message.type === 'error' || message.type === 'session.error') { failed(Error('OpenAI 음성 세션 오류: ' + (message.error?.code || '연결을 다시 시작해 주세요.'))); return; }
      if (message.type === 'session.started') { opened(); return; }
      if (!ready) return;
      if (message.type === 'session.input_transcript.delta' || message.type === 'session.output_transcript.delta') {
        if (message.event_id && seen.has(message.event_id)) return;
        if (message.event_id) seen.add(message.event_id);
        if (typeof message.delta !== 'string' || !Number.isFinite(message.start_ms)) return;
        heard(message.delta, message.type === 'session.input_transcript.delta', message.start_ms, message.end_ms);
      } else if (message.type === 'session.delegation.created' && message.delegation?.target === 'client') {
        delegate(message.delegation.id, message.offset_ms, '');
      }
    }
    return {
      chunk: 100,
      say(id, text) { append('session.commentary.append', id, text); },
      data(id, text) { append('session.thinking.append', id, text); },
      async audioActive() {
        if (!ready || closed) return false;
        const stats = await pc.getStats();
        let active = false;
        stats.forEach(row => {
          if (row.kind !== 'audio' || !['inbound-rtp','media-source'].includes(row.type)) return;
          const previous = energy.get(row.id);
          energy.set(row.id, row);
          const duration = row.totalSamplesDuration - previous?.totalSamplesDuration;
          if (duration > 0 && (row.totalAudioEnergy - previous.totalAudioEnergy) / duration > 0.00012) active = true;
        });
        return active;
      },
      close() {
        if (audio) { audio.pause(); audio.srcObject = null; audio.remove(); }
        if (channel?.readyState === 'open') {
          channel.send(JSON.stringify({type:'session.close'}));
          setTimeout(() => pc?.close(), 1200);
        } else pc?.close();
      },
      async open() {
        if (!window.RTCPeerConnection) throw Error('HTTPS로 원격런처를 열고 마이크 사용을 허용해 주세요.');
        pc = new RTCPeerConnection();
        audio = document.createElement('audio'); audio.autoplay = true; audio.hidden = true; document.body.append(audio);
        pc.ontrack = e => {
          if (closed) return;
          audio.srcObject = e.streams[0] || new MediaStream([e.track]);
          audio.play().catch(() => failed(Error('음성 재생이 차단되었습니다. 다시 시작해 주세요.')));
        };
        pc.onconnectionstatechange = () => {
          if (['failed','disconnected','closed'].includes(pc.connectionState) && !closed) failed(Error('음성 연결이 끊어졌습니다.'));
        };
        for (const track of stream.getTracks()) pc.addTrack(track,stream);
        channel = pc.createDataChannel('oai-events');
        channel.onmessage = e => { try {event(JSON.parse(e.data));} catch {failed(Error('음성 서버 응답을 읽을 수 없습니다.'));} };
        channel.onclose = () => {if (!closed) failed(Error('음성 연결이 종료되었습니다.'));};
        await pc.setLocalDescription(await pc.createOffer());
        const until = Date.now() + 5000;
        while (!closed && pc.iceGatheringState !== 'complete' && Date.now() < until) await delay(50);
        if (closed) return;
        lap('offer');
        const result = await request('/voice','POST',{sdp:pc.localDescription.sdp});
        lap('answer');
        if (!closed) await pc.setRemoteDescription({type:'answer',sdp:result.sdp});
      }
    };
  }

  /* ---- Gemini Live: WebSocket with 16 kHz PCM up and 24 kHz PCM down ---- */
  function geminiTransport() {
    let ws, input, output, source, processor, sink, nextPlay = 0, lastVoice = 0, queued = [];
    const calls = new Map(), notes = new Map(), playing = new Set();
    const t0 = Date.now();
    const clock = () => Date.now() - t0;
    function send(message) { if (ws?.readyState === 1) ws.send(JSON.stringify(message)); }
    function respond(id, text, scheduling) {
      calls.delete(id);
      send({toolResponse:{functionResponses:[{id, name:'delegate', response:{result:text, scheduling}}]}});
    }
    function pcm(floats, rate) {
      // Resample to 16 kHz little-endian int16 (box-averaged, so high frequencies do not fold back) and base64 it.
      const ratio = rate / 16000, length = Math.floor(floats.length / ratio);
      const out = new Int16Array(length);
      let energy = 0;
      for (let i = 0; i < length; i++) {
        const from = Math.floor(i * ratio), to = Math.max(from + 1, Math.floor((i + 1) * ratio));
        let sum = 0;
        for (let j = from; j < to; j++) sum += floats[j] || 0;
        const v = Math.max(-1, Math.min(1, sum / (to - from)));
        energy += v * v;
        out[i] = v < 0 ? v * 0x8000 : v * 0x7fff;
      }
      if (length && Math.sqrt(energy / length) > 0.02) lastVoice = Date.now();
      const bytes = new Uint8Array(out.buffer);
      let text = '';
      for (let i = 0; i < bytes.length; i += 0x8000) text += String.fromCharCode.apply(null, bytes.subarray(i, i + 0x8000));
      return btoa(text);
    }
    function capture(floats) {
      if (!ready || closed) return;
      queued.push(floats);
      if (queued.reduce((n, f) => n + f.length, 0) < input.sampleRate / 10) return;
      const joined = new Float32Array(queued.reduce((n, f) => n + f.length, 0));
      let at = 0;
      for (const f of queued) { joined.set(f, at); at += f.length; }
      queued = [];
      send({realtimeInput:{audio:{data:pcm(joined, input.sampleRate), mimeType:'audio/pcm;rate=16000'}}});
    }
    function play(base64) {
      const raw = atob(base64), samples = new Int16Array(raw.length >> 1);
      for (let i = 0; i < samples.length; i++) samples[i] = (raw.charCodeAt(2 * i) | raw.charCodeAt(2 * i + 1) << 8) << 16 >> 16;
      if (!samples.length) return;
      const buffer = output.createBuffer(1, samples.length, 24000), channel = buffer.getChannelData(0);
      for (let i = 0; i < samples.length; i++) channel[i] = samples[i] / 0x8000;
      const node = output.createBufferSource();
      node.buffer = buffer; node.connect(output.destination);
      const at = Math.max(output.currentTime + 0.03, nextPlay);
      node.start(at); nextPlay = at + buffer.duration;
      playing.add(node); node.onended = () => playing.delete(node);
    }
    function silence() {
      for (const node of playing) { try { node.stop(); } catch {} }
      playing.clear(); nextPlay = 0;
    }
    function event(message) {
      if (closed) return;
      if (message.setupComplete) { opened(); return; }
      if (!ready) return;
      const content = message.serverContent;
      if (content) {
        if (content.interrupted) silence();
        for (const part of content.modelTurn?.parts || []) if (part.inlineData?.data) play(part.inlineData.data);
        const now = clock();
        if (content.inputTranscription?.text) heard(content.inputTranscription.text, true, now, now);
        if (content.outputTranscription?.text) heard(content.outputTranscription.text, false, now, now);
      }
      for (const call of message.toolCall?.functionCalls || []) {
        if (call.name !== 'delegate' || !call.id) continue;
        calls.set(call.id, true);
        delegate(call.id, clock, typeof call.args?.request === 'string' ? call.args.request.slice(0, 2400) : '');
      }
      if (message.goAway) failed(Error('음성 연결 시간이 다 되었어요. 다시 시작해 주세요.'));
    }
    async function microphone() {
      const Context = window.AudioContext || window.webkitAudioContext;
      if (!Context) throw Error('이 화면에서는 음성 재생을 쓸 수 없습니다.');
      input = new Context(); output = new Context();
      await Promise.all([input.resume(), output.resume()]);
      if (closed) return;
      if (output.state !== 'running') throw Error('음성 재생이 차단되었습니다. 다시 시작해 주세요.');
      source = input.createMediaStreamSource(stream);
      sink = input.createGain(); sink.gain.value = 0; sink.connect(input.destination);
      try {
        const code = 'class P extends AudioWorkletProcessor{process(i){const c=i[0]&&i[0][0];if(c)this.port.postMessage(c.slice(0));return true}}registerProcessor("indiebiz-pcm",P)';
        const url = URL.createObjectURL(new Blob([code], {type:'application/javascript'}));
        try { await input.audioWorklet.addModule(url); } finally { URL.revokeObjectURL(url); }
        if (closed) return;
        processor = new AudioWorkletNode(input, 'indiebiz-pcm');
        processor.port.onmessage = e => capture(e.data);
      } catch {
        if (closed) return;
        // Hosts without AudioWorklet (or whose CSP refuses blob modules) fall back to the older processor.
        processor = input.createScriptProcessor(4096, 1, 1);
        processor.onaudioprocess = e => capture(new Float32Array(e.inputBuffer.getChannelData(0)));
      }
      source.connect(processor); processor.connect(sink);
    }
    return {
      chunk: 4000,
      say(id, text) {
        const content = (notes.get(id) || '') + text;
        notes.delete(id);
        if (calls.has(id)) respond(id, content, 'WHEN_IDLE');
        else send({clientContent:{turns:[{role:'user', parts:[{text:'[작업 상태 알림] ' + content}]}], turnComplete:true}});
      },
      notify(text) {
        send({clientContent:{turns:[{role:'user', parts:[{text:'[작업 상태 알림] ' + text}]}], turnComplete:true}});
      },
      data(id, text) { notes.set(id, (notes.get(id) || '') + text + '\n'); },
      settle(id) {
        // Every function call is answered once. Results that arrive later are sent as status notices.
        if (!calls.has(id)) return;
        respond(id, (notes.get(id) || '').trim() || '처리했습니다.', 'SILENT');
        notes.delete(id);
      },
      async audioActive() {
        return !closed && ready && (Date.now() - lastVoice < 600 || (output && output.currentTime < nextPlay));
      },
      close() {
        silence();
        try { source?.disconnect(); processor?.disconnect(); } catch {}
        input?.close().catch(() => {}); output?.close().catch(() => {});
        if (ws && ws.readyState <= 1) ws.close(1000);
      },
      async open() {
        if (!window.WebSocket) throw Error('이 화면에서는 Gemini 음성 연결을 쓸 수 없습니다.');
        const [, session] = await Promise.all([microphone().then(() => lap('offer')),
          request('/voice-token','POST',{}).then(value => { lap('answer'); return value; })]);
        if (closed) return;
        ws = new WebSocket(session.url + '?access_token=' + encodeURIComponent(session.token));
        ws.binaryType = 'arraybuffer';
        ws.onopen = () => send({setup:{model:'models/' + session.model}});
        ws.onmessage = e => {
          try {
            event(JSON.parse(typeof e.data === 'string' ? e.data : new TextDecoder().decode(e.data)));
          } catch { failed(Error('음성 서버 응답을 읽을 수 없습니다.')); }
        };
        ws.onerror = () => {};
        ws.onclose = e => {
          if (closed) return;
          const reason = (e.reason || '').slice(0, 120);
          failed(Error(reason ? 'Gemini 음성 연결 종료: ' + reason : '음성 연결이 종료되었습니다.'));
        };
      }
    };
  }

  async function start() {
    try {
      changed('starting','');
      began = Date.now();
      if (!navigator.mediaDevices?.getUserMedia)
        throw Error('HTTPS로 원격런처를 열고 마이크 사용을 허용해 주세요.');
      window.addEventListener('pagehide', leave);
      document.addEventListener('visibilitychange', visibility);
      const configRequest = prepareChatVoice(request).then(value => { lap('config'); return value; });
      const microphoneRequest = navigator.mediaDevices.getUserMedia({audio:{
        echoCancellation:true,noiseSuppression:true,autoGainControl:true
      }}).then(media => {
        if (closed) media.getTracks().forEach(track => track.stop());
        else {
          stream = media; lap('mic');
          handshakeTimer = setTimeout(() => failed(Error('음성 연결 시간이 초과되었습니다.')),35000);
        }
      });
      const [config] = await Promise.all([configRequest, microphoneRequest]);
      if (closed) return;
      transport = config.provider === 'gemini' ? geminiTransport() : openaiTransport();
      await transport.open();
    } catch(error) {
      failed(error.name === 'NotAllowedError' ? Error('마이크 권한을 허용해 주세요.') : error);
    }
  }
  return {start, stop, audioActive: () => transport ? transport.audioActive() : Promise.resolve(false)};
}
// 화면이 가진 작업 참조. 음성 연결을 닫아도 원래 대화와 턴은 바뀌지 않는다.
// 새 '대화' 세션으로 이동할 때에만 같은 프로젝트 안의 참조를 인계한다.
const chatTasks = (() => {
  const selected = new Map(), observed = new Map();
  const storageKey = sid => 'voice-origin:' + sid;
  function origin(sid) {
    try { return JSON.parse(sessionStorage.getItem(storageKey(sid)) || 'null'); }
    catch { return null; }
  }
  function remember(sid, ref) {
    if (ref) selected.set(sid, ref); else selected.delete(sid);
    try {
      if (ref && ref.sid !== sid) sessionStorage.setItem(storageKey(sid), JSON.stringify(ref));
      else sessionStorage.removeItem(storageKey(sid));
    } catch { /* 현재 창에서는 이어 갈 수 있다. */ }
  }
  const get = sid => selected.get(sid) || origin(sid);
  function inherit(from, to) {
    if (from === to) return;
    const ref = get(from);
    remember(to, ref ? {sid:ref.sid, turn_id:ref.turn_id, revision:ref.revision} : null);
  }
  function snapshot(sid, data) {
    if (!data.continuity) return;
    if (data.turn) {
      remember(sid, {sid,turn_id:data.turn.id,revision:data.revision || 0});
      observed.set(sid,{turn_id:data.turn.id,state:data.turn.state,at:Date.now()});
    }
    else if (get(sid)?.sid === sid || data.revision) remember(sid, null);
  }
  async function observe(sid, request) {
    const ref = get(sid);
    if (!ref || ref.sid === sid) return '';
    const last = observed.get(sid);
    if (last?.turn_id === ref.turn_id && last.terminal) return last.label;
    try {
      const status = await request('/voice-state','GET',{session_id:ref.sid,turn_id:ref.turn_id});
      if (get(sid)?.turn_id !== ref.turn_id) return '';
      const label = taskNotice({...status,detail:''});
      observed.set(sid,{turn_id:ref.turn_id,state:status.state,label,at:Date.now(),
        terminal:['completed','failed','interrupted','cancelled'].includes(status.state)});
      return label;
    } catch { return '이전 작업 상태를 확인하지 못했습니다.'; }
  }
  function bind(sid, call) {
    return async (path, method, body = {}) => {
      const ref = get(sid);
      const source = ref?.sid || sid;
      let dest = sid;
      if (path === '/voice' || path === '/voice-token') {
        dest = source;
        body = {...body, fresh:true, ...(ref ? {source_turn:ref.turn_id, revision:ref.revision} : {})};
      } else if (path === '/voice-state') {
        dest = body.session_id || source;
        const last = observed.get(sid);
        if (body.watch && last?.turn_id === body.turn_id && last.state === 'running' &&
            Date.now()-last.at < 3500) return {state:'running',turn_id:body.turn_id};
        body = {continuity:'true', ...(dest === source && ref ?
          {turn_id:ref.turn_id,revision:String(ref.revision)} : {}), ...body};
        delete body.session_id;
        delete body.watch;
      } else if (path === '/cancel' || path === '/steer' || path === '/voice-intent') {
        dest = body.session_id || source;
      } else if (path === '/messages') {
        // 정정은 상태 조회가 찾은 그 작업의 세션에서 앞 턴을 대신한다.
        if (body.after_turn_id || body.followup || body.replace_turn_id) dest = body.session_id || source;
        body = {...body};
        delete body.followup;
      }
      if (body.session_id) {
        body = {...body};
        delete body.session_id;
      }
      const result = await call(dest, path, method, body);
      if (path === '/voice-state' && !result.turn_id && result.state !== 'idle' && body.turn_id)
        result.turn_id = body.turn_id;
      if (path === '/voice-state' && ref && result.state === 'idle') {
        if (get(sid)?.turn_id === ref.turn_id) remember(sid,null);
        throw Error('이전 작업 상태를 확인하지 못했습니다. 원래 대화를 열어 주세요.');
      }
      if (path === '/messages' && result.turn_id) {
        remember(sid,{sid:dest,turn_id:result.turn_id,revision:body.revision ?? (dest === source ? ref?.revision : 0) ?? 0});
      }
      return result;
    };
  }
  return {get,inherit,snapshot,observe,bind};
})();

function taskNotice(status) {
  const states = {running:'작업 중입니다.',completed:'작업이 끝났습니다.',waiting_input:'입력을 기다리고 있습니다.',
    failed:'요청을 처리하지 못했습니다.',cancelled:'취소한 작업입니다.',interrupted:'중단된 작업입니다.'};
  const attached = status.attachments ? ' 첨부 ' + status.attachments + '건 접수.' : '';
  return (states[status.state] || '작업 상태를 확인하지 못했습니다.') + attached +
    (status.image_read ? ' 사진을 읽었습니다.' : '') +
    (status.detail && ['running','completed','waiting_input'].includes(status.state) ? ' ' + status.detail : '');
}

// 선행 턴을 읽어 온 뒤 분류한다. 실행·제어는 지금 읽은 대화와 턴에만 보낸다.
async function routeTaskText(request, text, attached, key, steer, notify) {
  const state = await request('/voice-state','GET',{});
  if (!state.continuity || !state.turn_id) return null;
  const ref = {turn_id:state.turn_id,session_id:state.session_id};
  const running = state.state === 'running';
  const decision = attached || !text.trim() || text.length > 2400 ? {kind:'new'} :
    await request('/voice-intent','POST',{utterance:text,context:'선택된 작업 상태 ' + state.state,
      ...ref,turn_id:running ? state.turn_id : ''});
  if (decision.kind === 'status') {
    const result = await request('/voice-state','GET',ref);
    notify(taskNotice(result),result);
    return {handled:true};
  }
  if (decision.kind === 'cancel') {
    if (!running) throw Error('중단할 실행 중인 작업이 없습니다.');
    const result = await request('/cancel','POST',ref);
    notify(result.cancelled ? '중단을 요청했습니다.' : '이미 끝난 작업입니다.');
    return {handled:true};
  }
  if (decision.kind === 'steer' && running && steer && !attached) {
    const result = await request('/steer','POST',{...ref,request_id:key,message:text});
    if (!result.accepted) throw Error(result.reason || '추가 지시가 접수되지 않았습니다.');
    notify('추가 지시를 접수했습니다. 반영 여부는 아직 확인되지 않았습니다.');
    return {handled:true};
  }
  if (decision.kind === 'clarify') throw Error(decision.message);
  if (running || decision.kind === 'followup') {
    return {session_id:state.session_id,revision:state.revision,after_turn_id:state.turn_id};
  }
  return null;
}

async function inspectTask(request,text,selected) {
  if (!selected) return null;
  const state = await request('/voice-state','GET',{});
  if (!state.continuity || !state.turn_id) return null;
  const result = await request('/voice-intent','POST',{utterance:text,context:'선택된 작업 상태 ' + state.state,
    turn_id:state.state === 'running' ? state.turn_id : ''});
  if (result.kind !== 'status') return null;
  return request('/voice-state','GET',{turn_id:state.turn_id,session_id:state.session_id});
}
/* --- ESM export (classic-script hosts omit only this tail) --- */
export {createChatVoice, prepareChatVoice, chatTasks, routeTaskText, taskNotice, inspectTask};
