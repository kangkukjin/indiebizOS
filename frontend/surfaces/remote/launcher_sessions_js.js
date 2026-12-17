
let apSessionContext=null;
async function apResearchHistory(){
 const d=document.getElementById('apSessionHistory'),box=document.getElementById('apSessionList');
 box.replaceChildren();
 for(const [i,t] of apThreads.entries()){
  const button=document.createElement('button');button.className='ap-session-row';button.textContent=t.title+' · '+(t.updated_label||'');
  button.onclick=()=>{d.close();apPickThread(i)};box.append(button);
 }d.showModal();
}
function apSessionsEnabled(){return ['system','agent'].includes(apChat.type)}
function apOpenSessionHistory(){if(apChat.type==='research'){apResearchHistory();return}const d=document.getElementById('apSessionHistory');d.showModal()}
function apCloseSessionHistory(){document.getElementById('apSessionHistory').close()}
function apStopSessions(){
 getConversation().questionPanel(document.getElementById('apQuestions'),null);
 document.getElementById('apTaskPanel')?.remove();
 apStopVoice();document.getElementById("apVoiceControls").hidden=true;apCloseSessionHistory();
 if(apSessionContext)clearTimeout(apSessionContext.timer);
 apSessionContext=null;document.getElementById('apContextSize').textContent='';
}
function apSessionLive(s,id){return apSessionContext===s&&(id===undefined||s.id===id)}

async function apSessionRequest(s,path='',method='GET',body={}){
 const query=new URLSearchParams({...s.target,...(method==='GET'?body:{})});
 const r=await jfetch('/chat-sessions'+path+(method==='GET'?'?'+query:''),{method,...(method==='GET'?{}:{body:JSON.stringify({...s.target,...body})})});
 const d=await r.json();if(!r.ok)throw Error(d.detail||d.error||('HTTP '+r.status));return d;
}
function apSessionError(s,source,error,generation){
 if(!apSessionLive(s)||s.generation!==generation)return;
 if(error)s.errors.set(source,error.message);else s.errors.delete(source);
 const box=document.getElementById('apSessionError');
 const message=s.errors.values().next().value||'';
 if(box.textContent!==message)box.textContent=message;
}

async function apSessionList(s){
 const generation=s.generation;
 try{
  const data=await apSessionRequest(s);
  if(!apSessionLive(s)||s.generation!==generation)return false;
  s.items=data.sessions||[];apRenderSessionList();
  apSessionError(s,'list',null,generation);
  return true;
 }catch(e){apSessionError(s,'list',e,generation);return false}
}

function apTaskRequest(s,id) {
 const generation=s.generation;
 return chatTasks.bind(id,(sid,path,method,body)=>{
  if(!apSessionLive(s,id)||s.generation!==generation)throw Error('대화가 변경되었습니다.');
  return apSessionRequest(s,'/'+encodeURIComponent(sid)+path,method,body);
 });
}
function apTaskPanel(s,id,d){
 const box=document.getElementById('apSessionError');
 if(!box)return;
 let panel=document.getElementById('apTaskPanel');
 if(!panel){panel=document.createElement('div');panel.id='apTaskPanel';box.after(panel)}
 const ref=chatTasks.get(id);
 panel.replaceChildren();
 if(ref&&ref.sid!==id){
  const open=document.createElement('button');
  open.textContent='이전 작업과 답변 열기';
  open.onclick=()=>apSelectSession(ref.sid);
  panel.append(open);
  void chatTasks.observe(id,apTaskRequest(s,id)).then(label=>{
   if(open.isConnected&&label)open.textContent=label+' · 이전 작업과 답변 열기';
  });
 }
 for(const item of d.pending||[]){
  const button=document.createElement('button');button.type='button';
  button.textContent=(item.state==='held'?'보류 ':'대기 ')+item.position+' · 취소';
  button.onclick=async()=>{
   try{await apSessionRequest(s,'/'+encodeURIComponent(id)+'/cancel','POST',{pending_id:item.request_id});
    if(apSessionLive(s,id))await apSessionSnapshot(s,id);
   }catch(e){apSessionError(s,'cancel',e,s.generation)}
  };
  panel.append(button);
 }
}
async function apAnswerQuestion(s,id,generation,message,created){
 if(!apSessionLive(s,id)||s.generation!==generation||s.pending.has(id))return;
 // 패널 응답은 별도 초안이다. 작성 중인 일반 메시지와 첨부, 음성 작업을 끌고 가지 않는다.
 const panel=getConversation().sessionQuestion(s.snapshot);
 if(panel?.status!=='pending'||panel.created_at!==created||(s.running&&!panel.turnId))return;
 s.pending.add(id);apSessionControls(s);
 try{
  const {path,body}=getConversation().questionRequest(panel,s.running,s.snapshot.revision,message);
  const result=await apTaskRequest(s,id)(path,'POST',{...body,session_id:id});
  if(path==='/steer'&&!result.accepted)throw Error(result.reason||'추가 지시가 접수되지 않았습니다.');
  if(!apSessionLive(s,id)||s.generation!==generation)return;
  apSessionError(s,'answer',null,generation);
  await apSessionSnapshot(s,id);
 }catch(e){apSessionError(s,'answer',e,generation)}
 finally{s.pending.delete(id);apSessionControls(s)}
}
async function apSessionSnapshot(s,id,before){
 const seq=before?0:(s.seq=(s.seq||0)+1);
 const generation=s.generation,source=before?'older':'messages';
 let d;
 try{d=await apSessionRequest(s,'/'+encodeURIComponent(id),'GET',before?{before}:{})}
 catch(e){apSessionError(s,source,e,generation);return}
 if(!apSessionLive(s,id)||s.generation!==generation||(!before&&seq!==s.seq))return;
 apSessionError(s,source,null,generation);
 const rows=new Map(s.messages.map(m=>[m.id,m]));for(const row of d.messages||[])rows.set(row.id,row);
 s.messages=[...rows.values()].sort((a,b)=>Number(a.id)-Number(b.id));
 if(before||!s.loaded)s.older=Boolean(d.has_older);
 if(!before){
  s.snapshot=d;s.running=d.turn?.state==='running';
  chatTasks.snapshot(id,d);
  apTaskPanel(s,id,d);
 }
 // Prepare the hub's model list once when the voice button first becomes available.
 // The click still checks the current config in its own new voice session.
 if(!s.loaded&&!apVoiceOpening&&(!IS_PHONE||window.phoneConversation?.enabled)){
  void prepareChatVoice((path,method,body)=>apSessionRequest(s,'/'+encodeURIComponent(id)+path,method,body));
 }
 s.loaded=true;apSessionControls(s);apRenderSessionMessages(s,Boolean(before));
}
async function apSelectSession(id,preserveDraft=false){
 const s=apSessionContext;if(!s)return;
 getConversation().questionPanel(document.getElementById('apQuestions'),null);
 apStopVoice();apCloseSessionHistory();s.generation=(s.generation||0)+1;s.id=id;s.messages=[];s.loaded=false;s.running=false;s.older=false;s.reading=false;s.snapshot=null;s.signature='';s.rendered=false;
 try{localStorage.setItem(s.key,id)}catch(e){}
 if(!preserveDraft){s.initialMessage=null;document.getElementById('apInput').value='';apImages=[];apDocuments=[];apRenderChips();}document.getElementById('apMsgs').replaceChildren();
 s.errors.clear();document.getElementById('apSessionError').textContent='';
 apRenderSessionList();apSessionControls(s);
 await apSessionSnapshot(s,id);
}
async function apNewSession(){
 if(apChat.type==='research'){await apThreadCreate();return}
 const s=apSessionContext;if(!s||s.creating)return;s.initialMessage=null;s.creating=true;apSessionControls(s);
 const previous=s.id,generation=s.generation;
 try{const row=await apSessionRequest(s,'','POST');if(!apSessionLive(s))return;s.items.unshift(row);apRenderSessionList();if(s.id===previous&&s.generation===generation)await apSelectSession(row.id)}
 catch(e){apSessionError(s,'create',e,generation)}finally{s.creating=false;apSessionControls(s)}
}
async function apSessionOlder(){
 const s=apSessionContext;if(!s||s.reading||!s.messages.length)return;
 const id=s.id,generation=s.generation;s.reading=true;apSessionControls(s);
 try{await apSessionSnapshot(s,id,s.messages[0].id)}
 finally{if(apSessionLive(s,id)&&s.generation===generation){s.reading=false;apSessionControls(s)}}
}
async function apUploadDocument(doc){
 if(!doc.attachment){
  const response=await fetch('/launcher/upload?name='+encodeURIComponent(doc.file.name),{method:'POST',body:doc.file});
  const result=await response.json().catch(()=>({}));
  if(!response.ok||!result.success||!result.path)throw Error(doc.file.name+' — '+(result.error||'업로드 실패 ('+response.status+')'));
  doc.attachment={filePath:result.path,fileName:doc.file.name};
 }
 return doc.attachment;
}
async function apSessionSend(){
 const s=apSessionContext;if(!s||!s.id||!s.loaded||(s.running&&!s.snapshot?.continuity)||s.pending.has(s.id))return;
 const generation=s.generation,id=s.id,input=document.getElementById('apInput'),text=input.value;
 const photos=apImages.slice(),docs=apDocuments.slice(),attachments=[...photos,...docs];
 if(!text.trim()&&!attachments.length)return;
 s.initialMessage=null;
 s.pending.add(id);apSessionControls(s);
 try{
  // 응답을 잃고 다시 누른 전송이 새 턴(과 전화 같은 외부 효과)을 만들지 않게, 같은 글에는 같은 요청 키를 쓴다.
  const documents=[];
  for(const doc of docs){
   documents.push(await apUploadDocument(doc));
   if(!apSessionLive(s,id)||s.generation!==generation)return;
  }
  const previous=s.sendKey;
  if(!previous||previous.id!==id||previous.text!==text||previous.attachments.length!==attachments.length||
     attachments.some((item,i)=>item!==previous.attachments[i])){
   // LAN HTTP에서도 쓸 수 있는 난수 키로 동일 요청의 재전송을 식별한다.
   const key=crypto.getRandomValues(new Uint32Array(4)).join('-');
   s.sendKey={id,text,attachments,key};
  }
  const message=text.trim()||(documents.length?'첨부 자료를 확인해주세요.':'첨부한 사진을 봐줘.');
  const request=apTaskRequest(s,id),key=s.sendKey;
  if(s.snapshot?.continuity&&chatTasks.get(id)&&!key.route){
   key.route=await routeTaskText(request,text,attachments.length,key.key,!IS_PHONE,
    value=>{document.getElementById('apVoiceNotice').textContent=value;
     if(IS_PHONE)document.getElementById('phoneVoiceStatus').textContent=value;})||{};
  }
  if(!key.route?.handled)await request('/messages','POST',{
   message,images:photos.map(im=>({base64:im.b64,media_type:im.media_type})),
   ...(documents.length?{documents}:{}),request_id:key.key,...key.route
  });
  if(!apSessionLive(s,id)||s.generation!==generation)return;
  apSessionError(s,'send',null,generation);s.sendKey=null;
  if(input.value===text)input.value='';
  apImages=apImages.filter(im=>!photos.includes(im));
  apDocuments=apDocuments.filter(doc=>!docs.includes(doc));apRenderChips();
  await apSessionSnapshot(s,id);if(apSessionLive(s,id)&&s.generation===generation)await apSessionList(s);
 }catch(e){apSessionError(s,'send',e,generation)}finally{s.pending.delete(id);apSessionControls(s)}
}
async function apSessionCancel(){
 const s=apSessionContext;if(!s||!s.running)return;const id=s.id,generation=s.generation;
 try{
  await apSessionRequest(s,'/'+encodeURIComponent(id)+'/cancel','POST',{turn_id:s.snapshot.turn.id});
  if(!apSessionLive(s,id)||s.generation!==generation)return;
  apSessionError(s,'cancel',null,generation);await apSessionSnapshot(s,id);
 }catch(e){apSessionError(s,'cancel',e,generation)}
}
async function apStartSessions(){
 getConversation().arrange(document.getElementById('apSessions'),{older:'apSessionOlder',history:'apHistory',new:'apSessionNew',dictionary:'apDictionary'});
 apStopSessions();
 const target=apChat.type==='agent'?{target:'agent',project_id:apChat.projectId,agent_id:String(apChat.agentId)}:{target:'system_ai'};
 const s={target,key:'remote-conversation:'+JSON.stringify(target),id:'',items:[],messages:[],pending:new Set(),errors:new Map(),generation:0,loaded:false,running:false,older:false};apSessionContext=s;
 apSessionControls(s);apRenderSessionList();
 const poll=async()=>{
  if(!apSessionLive(s))return;
  if(await apSessionList(s)){
   if(s.id)await apSessionSnapshot(s,s.id);
   else if(s.items.length&&!s.creating){
    let saved='';try{saved=localStorage.getItem(s.key)||''}catch(e){}
    const row=s.items.find(x=>x.id===saved)||s.items[0];
    await apSelectSession(row.id,true);
   }
   if(!s.id && !s.items.length && !s.creating && window.phoneConversation?.enabled) await apNewSession();
   window.phoneConversation?.snapshot(s);
   // 선택한 대화가 준비된 뒤 원래 분석 요청만 보낸다. 수정된 초안·첨부는 사용자가 전송한다.
   if(apSessionLive(s)&&s.initialMessage&&s.loaded&&!s.running&&!s.creating){
    const unchanged=document.getElementById('apInput').value===s.initialMessage&&!apImages.length&&!apDocuments.length;
    s.initialMessage=null;
    if(unchanged)await apSessionSend();
   }
  }
  if(apSessionLive(s))s.timer=setTimeout(poll,1500);
 };
 await poll();
}


let apVoiceCall = null, apVoiceOpening = false;
function apStopVoice() {
  window.phoneConversation?.stop();  // 폰 대화 모드의 음성도 — 다른 대화를 고르면 끊는다
  apVoiceCall?.stop();
  apVoiceCall = null;
  document.getElementById('apVoiceNotice').textContent = '';
}
/* 음성대화는 이 몸의 '대화' 프로젝트에서 한다. 음성 연결마다 새 세션을 열고 화면도 그 세션으로 옮긴다
   (끊겼다 이어도 실행 문맥이 쌓이지 않게 — 이어지는 것은 기억과 직전 말 4개). 열린 세션 문맥을 돌려준다. */
async function apOpenVoiceSession(resumeQuestion=false) {
  const prior = apSessionContext;
  const r = await jfetch('/chat-sessions/voice-start', {method:'POST', body:'{}'});
  const d = await r.json().catch(() => ({}));
  if (!r.ok) throw Error(d.detail || ('HTTP ' + r.status));
  const target = {target:'agent', project_id:d.project_id, agent_id:String(d.agent_id)};
  if(!IS_PHONE && prior?.target?.project_id===target.project_id && prior.target.agent_id===target.agent_id)
    chatTasks.inherit(prior.id,d.session.id);
  else if (IS_PHONE) chatTasks.inherit('',d.session.id);
  const key='remote-conversation:' + JSON.stringify(target);
  let selected=d.session.id;
  // 폰 대화 모드를 다시 열었을 때만 마지막으로 보던 대화의 미답 질문을 복원한다.
  if(resumeQuestion && IS_PHONE){
    try{
      const saved=localStorage.getItem(key);
      if(saved && saved!==selected){
        const previous=await apSessionRequest({target},'/'+encodeURIComponent(saved));
        if(previous.panels?.question?.status==='pending')selected=saved;
      }
    }catch(e){} // 삭제된 대화라면 기본 세션으로 연다.
  }
  try { localStorage.setItem(key, selected); } catch (e) {}
  apChat = {type:'agent', projectId:d.project_id, agentId:String(d.agent_id), agentName:d.project_id};
  apOpenChat(d.project_id + ' · 음성대화', '');
  for (let i = 0; i < 150; i++) {
    const s = apSessionContext;
    if (s && s.id === selected && s.loaded) return s;
    await new Promise(resolve => setTimeout(resolve, 100));
  }
  throw Error('대화 세션을 열지 못했습니다.');
}
async function apToggleVoice() {
  if (apVoiceCall) {apStopVoice(); return;}
  if (apVoiceOpening) return;
  apVoiceOpening = true;
  let s;
  try { s = await apOpenVoiceSession(); }
  catch (e) { document.getElementById('apVoiceNotice').textContent = e.message; return; }
  finally { apVoiceOpening = false; }
  if (apVoiceCall) return;
  const id = s.id;
  const request=apTaskRequest(s,id);
  const call = createChatVoice(request, (phase, message) => {
    if (apVoiceCall !== call) return;
    const button = document.getElementById('apVoice');
    button.textContent = phase === 'off' ? '음성대화 시작' : phase === 'starting' ? '연결 취소' : '음성대화 종료';
    button.setAttribute('aria-pressed', String(phase !== 'off'));
    document.getElementById('apVoiceNotice').textContent = message;
    if (phase === 'off') apVoiceCall = null;
  }, {media:control=>voicePlayerControl(control), inspect:text=>inspectTask(request,text,chatTasks.get(id)),
      notice:text=>{if(apSessionLive(s,id))document.getElementById('apVoiceNotice').textContent=text;}});
  apVoiceCall = call;
  void call.start();
}
