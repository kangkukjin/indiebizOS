import test from 'node:test';
import assert from 'node:assert/strict';
import vm from 'node:vm';
import fs from 'node:fs';

const code = fs.readFileSync(new URL('../surfaces/phone/phone_setsurface_js.js',import.meta.url),'utf8');

function setup() {
  const s = {id:'selected', loaded:true, messages:[], snapshot:{}};
  const commands = [], requests = [], status = {}, timers = new Map();
  let clock = 0, timerId = 0, connect;
  const page = {addEventListener: (_,fn) => { connect = fn; }};
  const port = {postMessage: text => commands.push(JSON.parse(text))};
  vm.runInNewContext(code,{
    window:page, document:{documentElement:{classList:{contains:()=>true}},getElementById:()=>status},
    Date:{now:()=>clock}, setTimeout:(fn,ms)=>{timers.set(++timerId,{fn,at:clock+ms});return timerId;},
    clearTimeout:id=>timers.delete(id), apSessionLive:ctx=>ctx===s,
    apSessionRequest:async (ctx,path,method,body)=>{
      assert.equal(ctx,s); assert.equal(path,'/selected/messages'); assert.equal(method,'POST'); assert.equal(body.voice,true);
      requests.push(body.message);return {session_id:s.id,turn_id:'turn'+requests.length};
    },apSessionSnapshot:async()=>{}
  });
  connect({data:'indiebiz-phone-voice',source:null,ports:[port]});
  const event = (name,fields={}) => port.onmessage({data:JSON.stringify({event:name,token:commands.at(-1)?.token,...fields})});
  event('resume');
  const snapshot = ()=>page.phoneConversation.snapshot(s);
  snapshot();
  const advance = ms => {
    const end=clock+ms;
    while (true) {
      const first=[...timers.entries()].sort((a,b)=>a[1].at-b[1].at)[0];
      if (!first || first[1].at>end) break;
      clock=first[1].at;timers.delete(first[0]);first[1].fn();
    }
    clock=end;
  };
  return {s,commands,requests,event,snapshot,advance};
}

test('selected phone session owns each result; silence runs only on the user’s turn',async()=>{
  const {s,commands,requests,event,snapshot,advance}=setup();
  assert.equal(commands.at(-1).op,'wake');
  event('detected');
  for (const [i,request] of ['몇 시야','배터리 잔량은'].entries()) {
    assert.equal(commands.at(-1).op,'listen'); assert.equal(commands.at(-1).chime,true);
    event('ready'); event('speech');
    event('result',{text:request});
    event('result',{text:request});  // a provider repeats its final callback
    await new Promise(resolve=>setImmediate(resolve));
    assert.equal(requests.length,i+1);
    s.snapshot={turn:{state:'running',id:'turn'+(i+1)}};
    snapshot();const count=commands.length;
    advance(90000);assert.equal(commands.length,count);
    s.messages.push({role:'assistant',turn_id:'unrelated',content:'다른 답'},
      {role:'assistant',turn_id:s.snapshot.turn.id,content:'저장된 결과 '+i});
    s.snapshot.turn.state='completed';snapshot();
    assert.equal(commands.at(-1).op,'speak');assert.equal(commands.at(-1).text,'저장된 결과 '+i);
    advance(60000);snapshot();assert.equal(commands.length,count+1);
    event('done');
  }
  event('ready');advance(5000);event('empty');advance(300);
  assert.equal(commands.at(-1).chime,false);event('ready');
  advance(24700);assert.equal(commands.at(-1).op,'wake');
  event('detected');assert.equal(commands.at(-1).op,'listen');
  assert.deepEqual(requests,['몇 시야','배터리 잔량은']);
});

test('background invalidates previous recognizer callbacks and timers',()=>{
  const {event,commands,advance,requests}=setup();
  event('detected');event('ready');
  const token=commands.at(-1).token;
  event('pause');advance(90000);event('result',{token,text:'늦은 결과'});
  event('resume');assert.equal(commands.at(-1).op,'wake');
  event('result',{token,text:'늦은 결과'});
  assert.equal(requests.length,0);
});
