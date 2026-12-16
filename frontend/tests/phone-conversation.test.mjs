import test from 'node:test';
import assert from 'node:assert/strict';
import vm from 'node:vm';
import fs from 'node:fs';

const src = name => fs.readFileSync(new URL('../surfaces/'+name,import.meta.url),'utf8');
const code = src('shared/chat-voice.js').split('/* --- ESM export')[0] + src('phone/phone_setsurface_js.js');
const tick = () => new Promise(resolve => setImmediate(resolve));

function setup(intents = []) {
  let time = 0, serial = 0, attach, channel, completed = false, opened = 0, turns = 0, histories = 0;
  const timers = new Map(), commands = [], requests = [], packets = [], tracks = [], elements = {};
  const session = {id:'selected',loaded:true,items:[{id:'selected',title:'대화'}]};
  const element = id => elements[id] ||= {textContent:'',className:'',disabled:false,listeners:{},
    addEventListener(event,fn){this.listeners[event]=fn;},setAttribute(){},classList:{toggle(){}}};
  const document = {documentElement:{classList:{contains:()=>true}}, getElementById:element,
    body:{append(){}},createElement:()=>({pause(){},remove(){}}),addEventListener(){},removeEventListener(){}};
  class Peer {
    iceGatheringState = 'complete';
    createDataChannel() {
      channel = {readyState:'open',send:value=>packets.push(JSON.parse(value))};
      return channel;
    }
    async createOffer() { return {sdp:'offer'}; }
    async setLocalDescription(offer) { this.localDescription = offer; }
    async setRemoteDescription(answer) { assert.equal(answer.sdp,'answer'); }
    async getStats() { return new Map(); }
    addTrack() {}
    close() {}
  }
  const page = {RTCPeerConnection:Peer,addEventListener:(event,fn)=>{if(event==='message')attach=fn;},removeEventListener(){}};
  const port = {postMessage:value=>commands.push(JSON.parse(value))};
  vm.runInNewContext(code,{window:page, document, RTCPeerConnection:Peer, crypto,
    navigator:{mediaDevices:{getUserMedia:async()=>{
      const track={stopped:false,stop(){this.stopped=true;}};tracks.push(track);return {getTracks:()=>[track]};
    }}}, apSessionLive:(s,id)=>s===session && (!id || id===s.id), apSessionContext:session,
    apOpenSessionHistory:()=>{histories++;},
    // '새 대화'·모드 열기만 폰 '대화' 프로젝트의 새 세션을 연다(여기서는 같은 화면 문맥을 돌려준다).
    apOpenVoiceSession:async()=>{opened++;return session;},
    apSessionRequest:async(s,path,method,body)=>{
      assert.equal(s,session);assert.ok(path.startsWith('/selected/'));
      requests.push({path,method,body});
      if(path.endsWith('/voice'))return {sdp:'answer'};
      if(path.endsWith('/voice-intent'))return {kind:intents.shift()||'new',message:body.utterance};
      if(path.endsWith('/messages')){turns++;return {turn_id:turns===1?'clock':'turn'+turns};}
      if(path.endsWith('/voice-state'))return body.turn_id?{state:completed?'completed':'running',detail:'오후 세 시'}
        :(turns && !completed?{state:'running',turn_id:'clock'}:{state:'idle'});
      return {};
    },Date:{now:()=>time},setTimeout:(fn,ms)=>{timers.set(++serial,{fn,at:time+ms});return serial;},clearTimeout:id=>timers.delete(id)
  });
  async function advance(ms) {
    const end=time+ms;
    while(true) {
      const entry=[...timers].sort((a,b)=>a[1].at-b[1].at)[0];
      if(!entry || entry[1].at>end)break;
      time=entry[1].at;timers.delete(entry[0]);entry[1].fn();await tick();
    }
    time=end;await tick();
  }
  attach({data:'indiebiz-phone-voice',source:null,ports:[port]});
  const native=event=>port.onmessage({data:JSON.stringify({event,token:commands.at(-1)?.token})});
  const server=(type,extra={})=>channel.onmessage({data:JSON.stringify({type,...extra})});
  const speech=(role,text,start)=>server('session.'+role+'_transcript.delta',{delta:text,start_ms:start,end_ms:start+100});
  native('resume');page.phoneConversation.snapshot(session);
  const click = async id => { elements[id].listeners.click(); await tick(); await tick(); };
  return {commands,requests,packets,tracks,native,server,speech,advance,finish:()=>{completed=true;},opened:()=>opened,
    click,element,session,page,histories:()=>histories};
}

test('the start button continues the shown conversation; casual speech stays with the voice model; a delegated turn returns',async()=>{
  const {commands,requests,packets,tracks,server,speech,advance,finish,opened,click,element}=setup();
  assert.equal(commands.length,0);  // 호출어 대기는 없다
  await click('phoneVoice');server('session.started');
  assert.equal(opened(),0);  // 보고 있는 대화에서 이어 간다
  assert.equal(commands.at(-1).op,'chime');
  assert.equal(element('phoneVoice').textContent,'대화 끝내기');
  speech('input','안녕',0);speech('output','반가워요',400);await advance(2000);
  assert.deepEqual(requests.filter(r=>r.path.endsWith('/voice-transcript')).map(r=>r.body.text),['안녕','반가워요']);
  assert.equal(requests.filter(r=>r.path.endsWith('/messages')).length,0);
  speech('input','폰 시각을 확인해 줘',3000);
  const event={delegation:{id:'d1',target:'client'},offset_ms:3120};
  server('session.delegation.created',event);server('session.delegation.created',event);
  await tick();await advance(62000);
  assert.equal(tracks[0].stopped,false);
  assert.deepEqual(requests.filter(r=>r.path.endsWith('/messages')).map(r=>r.body.message),['폰 시각을 확인해 줘']);
  assert.ok(requests.filter(r=>r.path.endsWith('/messages')).every(r=>r.body.voice===true));
  finish();await advance(1500);
  assert.ok(packets.some(p=>p.delegation_id==='d1' && p.content.includes('오후 세 시')));
  speech('output','오후 세 시예요',66500);await advance(29700);
  assert.equal(tracks[0].stopped,false);
  await advance(800);assert.equal(tracks[0].stopped,true);
  assert.equal(element('phoneVoice').textContent,'대화 시작');
  assert.match(element('phoneVoiceStatus').textContent,/대기 모드/);
  await click('phoneVoice');assert.equal(tracks.length,2);
  assert.equal(opened(),0);  // 다시 눌러도 같은 대화로 이어진다
  assert.ok(commands.every(c=>c.op==='chime'));
});

test('pause releases WebRTC capture; the button works again after resume',async()=>{
  const {tracks,native,server,click,element}=setup();
  await click('phoneVoice');server('session.started');native('pause');
  assert.equal(tracks[0].stopped,true);
  assert.match(element('phoneVoiceStatus').textContent,/화면을 떠나/);
  await click('phoneVoice');assert.equal(tracks.length,1);  // 화면 밖에서는 열지 않는다
  native('resume');await click('phoneVoice');assert.equal(tracks.length,2);
});

test('new conversation opens a fresh session, past conversations open the list, switching stops the voice',async()=>{
  const {tracks,server,click,opened,histories,session,page}=setup();
  await click('phoneTalkNew');assert.equal(opened(),1);
  await click('phoneTalkPast');assert.equal(histories(),1);
  await click('phoneVoice');server('session.started');
  session.id='other';page.phoneConversation.snapshot(session);
  assert.equal(tracks[0].stopped,true);
});

test('a correction is never dropped: queued while the phone runs a task, sent as new once it ends',async()=>{
  const {requests,server,speech,advance,finish,click}=setup(['new','steer','steer']);
  await click('phoneVoice');server('session.started');
  speech('input','부산 중국집 알려줘',0);
  server('session.delegation.created',{delegation:{id:'d1',target:'client'},offset_ms:120});
  await advance(1500);
  speech('input','아니 부산이 아니라 오송',2000);
  server('session.delegation.created',{delegation:{id:'d2',target:'client'},offset_ms:2120});
  await advance(3000);
  const sent=()=>requests.filter(r=>r.path.endsWith('/messages')).map(r=>r.body.message);
  assert.deepEqual(sent(),['부산 중국집 알려줘']);  // 폰은 진행 중 수정을 못 받는다 — 기다린다
  assert.equal(requests.filter(r=>r.path.endsWith('/steer')).length,0);
  finish();await advance(3000);
  assert.deepEqual(sent(),['부산 중국집 알려줘','아니 부산이 아니라 오송']);
  // 앞 작업이 끝난 뒤의 정정은 곧바로 새 요청
  speech('input','오송 제2산단 근처로',9000);
  server('session.delegation.created',{delegation:{id:'d3',target:'client'},offset_ms:9120});
  await advance(1500);
  assert.deepEqual(sent().at(-1),'오송 제2산단 근처로');
});

test('a brief spoken backchannel keeps the end of the user sentence in the delegated request', async () => {
  const {requests, server, speech, advance, click} = setup();
  await click('phoneVoice'); server('session.started');
  speech('input', '모임 날짜는 삼월 이십 일이야.', 0);
  speech('output', '그렇군요.', 400);
  speech('input', '다음에도 알려 줬으면 좋겠', 3000);
  speech('output', '네', 3120);
  speech('input', '어', 3250);
  server('session.delegation.created', {delegation:{id:'one', target:'client'}, offset_ms:3400});
  await advance(1500);
  const intents = requests.filter(r => r.path.endsWith('/voice-intent'));
  assert.equal(intents.length, 1);
  assert.equal(intents[0].body.utterance, '다음에도 알려 줬으면 좋겠어');
  assert.match(intents[0].body.context, /삼월 이십 일/);
});

test('speaker sound transcribed as the user is left out of the delegated request', async () => {
  const {requests, server, speech, advance, click} = setup();
  await click('phoneVoice'); server('session.started');
  speech('input', '생일 정보랑 같이 합쳐서 잘 정리해 둬.', 0);
  server('session.delegation.created', {delegation:{id:'one', target:'client'}, offset_ms:300});
  await advance(1500);
  // 2026-12-12 회원 대화창 기록의 모양: 음성모델의 말이 조금 늦게, 다르게 끊겨 사용자 쪽에도 받아 적힌다.
  speech('output', '네, 정리해뒀습니다. ', 5000);
  speech('input', '네 정', 5300);
  speech('output', '아내 김희정 님 11월 18일, ', 5600);
  speech('input', '리해뒀습니다. 아내 김희정님 ', 5700);
  speech('output', '큰딸 예나 10월 27일이에요.', 6200);
  speech('input', '11월18일, 큰딸 예나', 6300);
  speech('input', ' 10월 27일이에요. 내 생일은 6월 29일이야.', 6600);
  server('session.delegation.created', {delegation:{id:'two', target:'client'}, offset_ms:9000});
  await advance(1500);
  const intents = requests.filter(r => r.path.endsWith('/voice-intent'));
  assert.equal(intents.length, 2);
  assert.equal(intents[1].body.utterance, '내 생일은 6월 29일이야.');
  assert.equal(intents[1].body.context,
    '사용자 생일 정보랑 같이 합쳐서 잘 정리해 둬.\nAI 네, 정리해뒀습니다. 아내 김희정 님 11월 18일, 큰딸 예나 10월 27일이에요.');
});

test('a name the user repeats right after hearing it stays in the request', async () => {
  const {requests, server, speech, advance, click} = setup();
  await click('phoneVoice'); server('session.started');
  speech('output', '오늘 빵 터지는 수목원 축제가 있어요.', 1000);
  speech('input', '빵 터지는 수목원 축제는 어디야', 1900);
  server('session.delegation.created', {delegation:{id:'one', target:'client'}, offset_ms:2500});
  await advance(1500);
  const intents = requests.filter(r => r.path.endsWith('/voice-intent'));
  assert.equal(intents[0].body.utterance, '빵 터지는 수목원 축제는 어디야');
});
