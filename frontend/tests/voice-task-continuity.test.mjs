import test from 'node:test';
import assert from 'node:assert/strict';
import {chatTasks,routeTaskText,inspectTask} from '../surfaces/shared/chat-voice.js';

test('typed questions go to normal delivery without intent classification unless a task is running',async()=>{
  for (const state of ['completed','waiting_input','failed','cancelled','interrupted']) {
    const paths=[];
    const request=async path=>{
      paths.push(path);
      if(path==='/voice-state')return {continuity:1,session_id:'A',turn_id:'T',state};
      return {kind:'status'};
    };
    const route=await routeTaskText(request,'천오프 거리는 어때?',0,'key',true,()=>assert.fail(state));
    assert.equal(route,null,state);
    assert.deepEqual(paths,['/voice-state'],state);
  }
});
test('running tasks still receive typed steering and queue independent requests',async()=>{
  const calls=[];
  const request=async(path,method,body)=>{
    calls.push([path,body]);
    if(path==='/voice-state')return {continuity:1,session_id:'A',turn_id:'T',revision:2,state:'running'};
    if(path==='/voice-intent')return {kind:body.utterance==='조건 추가'?'steer':'new'};
    if(path==='/steer')return {accepted:true};
    assert.fail(path);
  };
  assert.ok((await routeTaskText(request,'조건 추가',0,'key',true,()=>{})).handled);
  assert.deepEqual(calls.at(-1),['/steer',{turn_id:'T',session_id:'A',request_id:'key',message:'조건 추가'}]);
  assert.deepEqual(await routeTaskText(request,'새 질문',0,'next',true,()=>{}),
    {session_id:'A',revision:2,after_turn_id:'T'});
});

test('voice stays in the conversation on screen with its last typed task',async()=>{
  chatTasks.snapshot('A',{turn:{id:'taskA'},continuity:1,revision:4});
  chatTasks.snapshot('B',{turn:{id:'taskB'},continuity:1,revision:0});
  const calls=[];
  let completed=false;
  const request=chatTasks.bind('A',async(sid,path,method,body)=>{
    calls.push([sid,path,body]);
    if(path==='/voice-intent'){completed=true;return {kind:'status'};}
    if(path==='/voice-state')return {session_id:sid,turn_id:'taskA',continuity:1,state:completed?'completed':'running',detail:completed?'저장한 답':'조회 중'};
    if(path==='/voice')return {sdp:'fixture'};
    if(path==='/messages')return {turn_id:'spoken'};
    assert.fail(path);
  });
  await request('/voice','POST',{sdp:'fixture'});
  assert.equal(calls[0][2].source_turn,'taskA');
  let notice;
  assert.ok((await routeTaskText(request,'하고 있어?',false,'key',true,text=>{notice=text;})).handled);
  assert.match(notice,/저장한 답/);
  assert.equal(calls.at(-1)[2].revision,'4');
  assert.equal(calls.at(-1)[2].turn_id,'taskA');
  await request('/messages','POST',{message:'이어서 해 줘',session_id:'A',after_turn_id:'taskA'});
  assert.equal(chatTasks.get('A').turn_id,'spoken');
  assert.equal(chatTasks.get('B').turn_id,'taskB');
  assert.ok(calls.every(([sid,,body])=>sid==='A'&&!('session_id' in body)));
});
test('a conversation without a task opens voice with no task reference',async()=>{
  chatTasks.snapshot('D',{turn:null,continuity:1,revision:0});
  let sent;
  await chatTasks.bind('D',async(sid,path,method,body)=>{sent=[sid,path,body];return {};})('/voice-token','POST',{});
  assert.deepEqual(sent,['D','/voice-token',{fresh:true}]);
});
test('passive transcripts can only query, never perform an action',async()=>{
  for (const kind of ['steer','new','cancel','followup']) {
    const paths=[];
    const result=await inspectTask(async path=>{
      paths.push(path);
      return path==='/voice-state'?{continuity:1,turn_id:'T',state:'running'}:{kind};
    },'배경 소리','T');
    assert.equal(result,null);
    assert.deepEqual(paths,['/voice-state','/voice-intent']);
  }
});
test('an unavailable reference is not silently substituted by a new execution',async()=>{
  chatTasks.snapshot('C',{turn:{id:'T'},continuity:1,revision:0});
  const request=chatTasks.bind('C',async()=>({state:'idle'}));
  await assert.rejects(routeTaskText(request,'어떻게 됐어?',false,'key',true,()=>{}),/확인하지 못/);
});
test('typed words are always for the agent, and a stop with a next job is sent after the old task stops',async()=>{
  const flow=async decision=>{
    const paths=[];let left=2;
    const request=async path=>{
      paths.push(path);
      if(path==='/voice-state')return {continuity:1,session_id:'A',turn_id:'T',revision:3,
        state:paths.includes('/cancel')&&!--left?'cancelled':'running'};
      if(path==='/voice-intent')return decision;
      if(path==='/cancel')return {cancelled:true};
      assert.fail(path);
    };
    return [await routeTaskText(request,'글',0,'key',true,()=>{}),paths];
  };
  assert.deepEqual((await flow({kind:'ignore'}))[0],{session_id:'A',revision:3,after_turn_id:'T'});
  assert.deepEqual((await flow({kind:'cancel'}))[0],{handled:true});
  const [route,paths]=await flow({kind:'cancel',next:true});
  assert.deepEqual(route,{session_id:'A',revision:3});   // 앞 작업 뒤에 세우지 않는다
  assert.deepEqual(paths.slice(-3),['/cancel','/voice-state','/voice-state']);
});
