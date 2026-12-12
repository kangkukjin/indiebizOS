import test from 'node:test';
import assert from 'node:assert/strict';
import {chatTasks,routeTaskText,inspectTask} from '../surfaces/shared/chat-voice.js';

test('new voice session keeps the original lookup, confirmation opens no new turn',async()=>{
  chatTasks.snapshot('A',{turn:{id:'taskA'},continuity:1,revision:4});
  chatTasks.inherit('A','B');
  chatTasks.snapshot('B',{turn:null,continuity:1,revision:0});
  const calls=[];
  let completed=false;
  const request=chatTasks.bind('B',async(sid,path,method,body)=>{
    calls.push([sid,path,body]);
    if(path==='/voice-intent'){completed=true;return {kind:'status'};}
    if(path==='/voice-state')return {session_id:sid,turn_id:'taskA',continuity:1,state:completed?'completed':'running',detail:completed?'저장한 답':'조회 중'};
    if(path==='/voice')return {sdp:'fixture'};
    assert.fail(path);
  });
  await request('/voice','POST',{sdp:'fixture'});
  let notice;
  assert.ok((await routeTaskText(request,'하고 있어?',false,'key',true,text=>{notice=text;})).handled);
  assert.match(notice,/저장한 답/);
  assert.ok(calls.every(([sid])=>sid==='A'));
  assert.equal(calls[0][2].source_turn,'taskA');
  assert.equal(calls.at(-1)[2].revision,'4');
  assert.equal(calls.at(-1)[2].turn_id,'taskA');
  chatTasks.snapshot('B',{turn:{id:'own'},continuity:1,revision:0});
  assert.equal(chatTasks.get('B').sid,'B');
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
