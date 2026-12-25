import test from 'node:test';
import assert from 'node:assert/strict';
import vm from 'node:vm';
import fs from 'node:fs';

const code = fs.readFileSync(new URL('../surfaces/shared/chat-voice.js', import.meta.url), 'utf8')
  .split('/* --- ESM export')[0] + '\nthis.createChatVoice = createChatVoice;';
const tick = () => new Promise(resolve => setImmediate(resolve));

function setup({config, mic, media, intent = utterance => ({kind:'new', message:utterance}), running = false} = {}) {
  let time = 0, serial = 0, socket, completed = false, rejectModule = true;
  let traceFails = false;
  const timers = new Map(), requests = [], sent = [], phases = [], played = [], tracks = [];
  class Socket {
    constructor(url) { this.url = url; this.readyState = 1; socket = this; }
    send(value) { sent.push(JSON.parse(value)); }
    close() { this.readyState = 3; }
  }
  class Context {
    sampleRate = 48000; state = 'running'; currentTime = 0; destination = {};
    audioWorklet = {addModule: async () => { if (rejectModule) throw Error('csp'); }};
    async resume() {}
    async close() {}
    createMediaStreamSource() { return {connect() {}, disconnect() {}}; }
    createGain() { return {gain:{}, connect() {}}; }
    createScriptProcessor() { const node = {connect() {}, disconnect() {}}; this.processor = node; return node; }
    createBuffer(_, length, rate) { const data = new Float32Array(length); return {duration:length / rate, getChannelData:() => data}; }
    createBufferSource() { return {connect() {}, start(at) { played.push(at); }, stop() {}}; }
  }
  const contexts = [];
  const window = {WebSocket:Socket, addEventListener() {}, removeEventListener() {},
    AudioContext: function () { const c = new Context(); contexts.push(c); return c; }};
  const context = {window, WebSocket:Socket, crypto, TextDecoder, Blob, URL, btoa, atob, Date:{now:() => time},
    document:{hidden:false, addEventListener() {}, removeEventListener() {}},
    navigator:{mediaDevices:{getUserMedia:async () => {
      if (mic) await mic;
      const track = {stopped:false, stop() { this.stopped = true; }}; tracks.push(track); return {getTracks:() => [track]};
    }}},
    setTimeout:(fn, ms) => { timers.set(++serial, {fn, at:time + ms}); return serial; }, clearTimeout:id => timers.delete(id)};
  vm.runInNewContext(code, context);
  const request = async (path, method, body) => {
    requests.push({path, method, body});
    if (path === '/voice-said' && traceFails) throw Error('HTTP 404');
    if (path === '/voice-config') return config || {provider:'gemini'};
    if (path === '/voice-token') return {provider:'gemini', url:'wss://live.example/ws', token:'auth_tokens/one', model:'gemini-4-live'};
    if (path === '/voice-intent') return intent(body.utterance);
    if (path === '/messages') return {turn_id:'clock'};
    if (path === '/cancel') { running = false; return {cancelled:true}; }
    if (path === '/voice-state') return body.turn_id ? {state:completed ? 'completed' : 'running', detail:'오후 세 시'} : running ? {state:'running', turn_id:'busy'} : {state:'idle'};
    return {};
  };
  const call = context.createChatVoice(request, (phase, message) => phases.push([phase, message]), {media});
  async function advance(ms) {
    const end = time + ms;
    while (true) {
      const entry = [...timers].sort((a, b) => a[1].at - b[1].at)[0];
      if (!entry || entry[1].at > end) break;
      time = entry[1].at; timers.delete(entry[0]); entry[1].fn(); await tick();
    }
    time = end; await tick();
  }
  const server = message => socket.onmessage({data:new TextEncoder().encode(JSON.stringify(message)).buffer});
  return {call, requests, sent, phases, played, tracks, contexts, advance, server,
    socket:() => socket, finish:() => { completed = true; }, failTrace:() => { traceFails = true; }};
}

async function connected(env) {
  void env.call.start();
  for (let i = 0; i < 10; i++) await env.advance(0);
  env.socket().onopen();
  env.server({setupComplete:{}});
  await env.advance(0);
}

test('gemini setting opens a WebSocket with the hub token, not WebRTC, and streams 16 kHz PCM', async () => {
  const env = setup();
  await connected(env);
  assert.deepEqual(env.requests.slice(0, 2).map(r => r.path), ['/voice-config', '/voice-token']);
  assert.equal(env.socket().url, 'wss://live.example/ws?access_token=auth_tokens%2Fone');
  assert.deepEqual(env.sent[0], {setup:{model:'models/gemini-4-live'}});
  assert.deepEqual(env.phases.at(-1), ['on', '']);
  // 0.1 s of 48 kHz input becomes 1600 int16 samples = 3200 bytes.
  env.contexts[0].processor.onaudioprocess({inputBuffer:{getChannelData:() => new Float32Array(4800).fill(0.5)}});
  const audio = env.sent.at(-1).realtimeInput.audio;
  assert.equal(audio.mimeType, 'audio/pcm;rate=16000');
  assert.equal(Buffer.from(audio.data, 'base64').length, 3200);
  env.server({serverContent:{modelTurn:{parts:[{inlineData:{data:Buffer.alloc(4800).toString('base64')}}]}}});
  assert.equal(env.played.length, 1);
});

test('a gemini delegation sends the user words to the agent, answers the call once, and reports the result later', async () => {
  const env = setup();
  await connected(env);
  env.server({serverContent:{inputTranscription:{text:'안녕'}}});
  env.server({serverContent:{outputTranscription:{text:'안녕하세요'}}});
  await env.advance(2000);
  env.server({serverContent:{inputTranscription:{text:'폰 시각을 '}}});
  env.server({toolCall:{functionCalls:[{id:'c1', name:'delegate', args:{request:'폰의 현재 시각 확인'}}]}});
  env.server({serverContent:{inputTranscription:{text:'확인해 줘'}}});  // arrives after the call
  await env.advance(0); await env.advance(1000);
  const messages = env.requests.filter(r => r.path === '/messages');
  assert.deepEqual(messages.map(r => r.body.message), ['폰 시각을 확인해 줘']);
  const intent = env.requests.find(r => r.path === '/voice-intent');
  assert.match(intent.body.context, /음성모델이 정리한 요청: 폰의 현재 시각 확인/);
  const answers = env.sent.filter(m => m.toolResponse);
  assert.equal(answers.length, 1);
  assert.deepEqual(answers[0].toolResponse.functionResponses[0].id, 'c1');
  assert.equal(answers[0].toolResponse.functionResponses[0].response.scheduling, 'SILENT');
  env.finish(); await env.advance(1500);
  const notice = env.sent.filter(m => m.clientContent).at(-1);
  assert.ok(notice.clientContent.turnComplete);
  assert.match(notice.clientContent.turns[0].parts[0].text, /오후 세 시/);
  assert.equal(env.sent.filter(m => m.toolResponse).length, 1);
});

test('an immediate spoken reply answers the pending call instead of starting a new turn', async () => {
  const env = setup({intent:() => ({kind:'clarify', message:'어느 폰을 말씀하시나요?'})});
  await connected(env);
  env.server({serverContent:{inputTranscription:{text:'그거 확인해 줘'}}});
  env.server({toolCall:{functionCalls:[{id:'c2', name:'delegate', args:{request:'확인'}}]}});
  await env.advance(0); await env.advance(1000);
  const answer = env.sent.find(m => m.toolResponse).toolResponse.functionResponses[0];
  assert.equal(answer.response.scheduling, 'WHEN_IDLE');
  assert.match(answer.response.result, /어느 폰/);
  assert.equal(env.sent.filter(m => m.clientContent).length, 0);
});

test('server close reasons reach the user and release the microphone', async () => {
  const env = setup();
  await connected(env);
  env.socket().onclose({reason:'No matching speaker voice found for name: x'});
  assert.match(env.phases.at(-1)[1], /No matching speaker voice/);
  assert.equal(env.tracks[0].stopped, true);
});

test('spoken words reach the host as a trace even when the voice model answers by itself', async () => {
  // 2026-12-10: 기록해 둔 것을 물었는데 음성모델이 에이전트에게 맡기지 않고 직접 답했고, 서버에는 흔적이 없었다.
  const env = setup();
  await connected(env);
  env.server({serverContent:{inputTranscription:{text:'아버지 제삿날이 '}}});
  env.server({serverContent:{inputTranscription:{text:'언제지?'}}});
  env.server({serverContent:{outputTranscription:{text:'제가 알 수 없어요.'}}});
  await env.advance(0);
  const said = () => env.requests.filter(r => r.path === '/voice-said').map(r => r.body);
  assert.deepEqual(JSON.parse(JSON.stringify(said())), [{role:'user', text:'아버지 제삿날이 언제지?'}]);   // 말하는 사람이 바뀌면 앞의 말을 보낸다
  await env.advance(1500);
  assert.equal(said().at(-1).text, '제가 알 수 없어요.');                       // 말이 멎으면 보낸다
  env.server({serverContent:{inputTranscription:{text:'그래'}}});
  env.call.stop();                                                             // 끊을 때 남은 말을 보낸다
  await env.advance(0);
  assert.deepEqual(said().map(row => row.role), ['user', 'assistant', 'user']);
  assert.equal(env.requests.filter(r => r.path === '/messages').length, 0);    // 흔적일 뿐 — 아무것도 맡기지 않는다
});

test('a host without the trace route does not disturb the conversation', async () => {
  const env = setup();
  const original = env.call;
  await connected(env);
  env.failTrace();
  env.server({serverContent:{inputTranscription:{text:'안녕'}}});
  await env.advance(2000);
  assert.deepEqual(env.phases.at(-1), ['on', '']);
  assert.equal(original, env.call);
});


test('microphone permission and provider lookup overlap; cancelling releases an early track', async () => {
  let resolve;
  const env = setup({config:new Promise(r => {resolve = r;})});
  const start = env.call.start();
  await tick();
  assert.equal(env.tracks.length, 1);
  assert.deepEqual(env.requests.map(r => r.path), ['/voice-config']);
  env.call.stop();
  assert.equal(env.tracks[0].stopped, true);
  resolve({provider:'gemini'});
  await start;
  assert.equal(env.socket(), undefined);
});

test('a permission grant after cancellation releases the late track without requesting a token', async () => {
  let grant;
  const env = setup({mic:new Promise(r => {grant = r;})});
  const start = env.call.start();
  await tick();
  env.call.stop();
  grant();
  await start;
  assert.equal(env.tracks[0].stopped, true);
  assert.deepEqual(env.requests.map(r => r.path), ['/voice-config']);
});

test('a verified player answers the current transcript once without starting an agent turn', async () => {
  const actions = [];
  const env = setup({intent:message => ({kind:'new', message, media:{action:'stop'}}),
    media:control => { actions.push(control.action); return '음악을 멈췄어요.'; }});
  await connected(env);
  env.server({serverContent:{inputTranscription:{text:'음악을 멈춰줘'}}});
  env.server({toolCall:{functionCalls:[{id:'music', name:'delegate', args:{request:'음악 정지'}}]}});
  await env.advance(0); await env.advance(1000);
  assert.deepEqual(actions,['stop']);
  assert.equal(env.requests.some(r => r.path === '/messages'),false);
  assert.match(env.sent.find(m => m.toolResponse).toolResponse.functionResponses[0].response.result,/멈췄/);
});

test('remote music control leaves the voice channel and ambiguous players alone', async () => {
  const source = fs.readFileSync(new URL('../surfaces/remote/launcher_appmode_rest_js.js',import.meta.url),'utf8');
  const radio = {currentSrc:'blob:https://example.com/1',paused:false,pause(){this.paused=true;},
                 play(){this.paused=false;},removeAttribute(){this.currentSrc='';},load(){}};
  const voice = {currentSrc:'',paused:false,pause(){this.paused=true;}};
  const players = [voice, radio];
  const context = vm.createContext({URL,location:{href:'https://example.com/'},document:{
    getElementById:id=>id==='radioAudio'?radio:null,querySelectorAll:()=>players}});
  vm.runInContext(source.slice(source.indexOf('async function voicePlayerControl'),source.indexOf('/* CCTV 영상')) +
    'let _radioHls=null; function _npHide(){}',context);
  const invoke = action => context.voicePlayerControl({action,volume:34});
  await invoke('volume'); assert.equal(radio.volume,0.34);
  await invoke('pause'); assert.equal(radio.paused,true);
  await invoke('resume'); assert.equal(radio.paused,false);
  players.push({currentSrc:'https://example.com/music/stream',paused:false});
  assert.equal(await invoke('stop'),undefined);
  assert.equal(radio.paused,false);
  players.pop();
  assert.match(await invoke('stop'),/멈췄/);
  assert.equal(voice.paused,false);
});

async function whileRunning(decision) {
  const env = setup({intent:() => decision, running:true});
  await connected(env);
  env.server({serverContent:{inputTranscription:{text:'뭘 쳐다보고 있어'}}});
  env.server({toolCall:{functionCalls:[{id:'call-1', name:'delegate', args:{request:'작업 중단'}}]}});
  for (let i = 0; i < 12; i++) await env.advance(100);
  return env;
}

test('words meant for someone else neither submit, steer nor stop the running task', async () => {
  const env = await whileRunning({kind:'ignore', message:'뭘 쳐다보고 있어'});
  assert.ok(env.requests.some(r => r.path === '/voice-intent'));
  assert.ok(!env.requests.some(r => ['/messages', '/steer', '/cancel'].includes(r.path)));
  const answers = env.sent.filter(m => m.toolResponse);
  assert.equal(answers.length, 1);
  assert.equal(answers[0].toolResponse.functionResponses[0].scheduling ??
    answers[0].toolResponse.functionResponses[0].response.scheduling, 'SILENT');
});

test('a stop is sent at once and its next job follows when the task has stopped', async () => {
  const stop = await whileRunning({kind:'cancel', message:'그만해'});
  assert.deepEqual(stop.requests.filter(r => ['/messages', '/cancel'].includes(r.path)).map(r => r.path), ['/cancel']);
  const env = await whileRunning({kind:'cancel', message:'그만하고 날씨 알려줘', next:true});
  for (let i = 0; i < 40; i++) await env.advance(100);
  const sent = env.requests.filter(r => ['/messages', '/cancel'].includes(r.path));
  assert.deepEqual(sent.map(r => r.path), ['/cancel', '/messages']);
  assert.equal(sent[1].body.message, '그만하고 날씨 알려줘');
  assert.ok(!sent[1].body.after_turn_id);
});
