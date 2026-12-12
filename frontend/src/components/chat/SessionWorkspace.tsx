import { chatTasks } from '../../../surfaces/shared/chat-voice.js';
import { ConversationActions, conversationLabel } from './ConversationHeader';
import { useEffect, useMemo, useRef, useState } from 'react';
import { Plus, X, History } from 'lucide-react';
import { ChatPane, type ChatViewProps } from './ChatView';
import { sessionCall, sessionQuery, useConversationSession, type SavedSession, type SessionTarget } from './useConversationSession';
import { SessionHistory } from './SessionHistory';
import { RewindDialog } from './RewindDialog';
import { VoiceConversation, startVoiceIn } from './VoiceConversation';
import type { Agent } from '../../types';
import { ProcessSessionsPanel } from './ProcessSessionsPanel';
function SessionPane({ item,target,active,initialMessage,select,...props }: ChatViewProps & {item:SavedSession;target:SessionTarget;select:(id:string)=>void}) {
 const session = useConversationSession(item.id,target,active !== false); const sent = useRef<string | undefined>(undefined);
 useEffect(() => {
  if (!active || !initialMessage || sent.current === initialMessage) return;
  const timer = setTimeout(() => { sent.current = initialMessage; void session.send(initialMessage,[],null).then(ok => {if (!ok) sent.current = undefined;}); },500);
  return () => clearTimeout(timer);
 },[active,initialMessage]);
 return <>
  {session.origin && <button className="text-sm underline" onClick={()=>select(session.origin!)}>이전 작업과 답변 열기</button>}
  {session.statusNote && <p role="status" className="px-3 text-sm whitespace-pre-wrap">{session.statusNote}</p>}
  {session.waiting?.map(row=><button key={row.request_id} onClick={()=>void session.dropPending?.(row.request_id)}>
    {row.state==='held'?'보류':'대기'} {row.position} · 취소</button>)}
  <ChatPane {...props} layout="fullpage" active={active} session={{...session,title:item.title}} chatTarget={props.chatTarget} /></>;
}
export function SessionWorkspace(props:ChatViewProps) {
 const c = props.chatTarget;
 const target:SessionTarget = c.type === 'agent' ? {target:'agent',project_id:c.projectId,agent_id:String(c.agent.id)} : {target:c.type === 'appmaker' ? 'appmaker' : 'system_ai'};
 const query = sessionQuery(target), stableTarget = useMemo(() => target,[query]);
 const [items,setItems] = useState<SavedSession[]>([]), [selected,setSelected] = useState(''), [visited,setVisited] = useState<string[]>([]);
 const [showHistory,setShowHistory] = useState(false);
 const [rewind,setRewind] = useState(false), [processes,setProcesses] = useState(false);
 const [error,setError] = useState(''), [busy,setBusy] = useState(false);
 const [voiceRoom,setVoiceRoom] = useState<{projectId:string;agentId:string;sid:string}|null>(null);
 const initialRecipient = useRef<{message?:string;id:string}>({id:''});
 if (props.initialMessage !== initialRecipient.current.message) initialRecipient.current = {message:props.initialMessage,id:''};
 if (selected && !initialRecipient.current.id) initialRecipient.current.id = selected;
 const select = (id:string) => { setSelected(id);setVisited(prev => prev.includes(id) ? prev : [...prev,id]);localStorage.setItem(`conversation-selection:${query}`,id); };
 useEffect(() => {
  let disposed = false;
  const refresh = async () => {
   try { const data = await sessionCall<{sessions:SavedSession[]}>('',stableTarget); if (disposed) return;
    setItems(data.sessions);setError('');setSelected(prev => {
     if (prev) return prev;
     const saved = localStorage.getItem(`conversation-selection:${query}`);
     const id = data.sessions.find(s => s.id === saved)?.id || data.sessions[0]?.id || '';
     if (id) setVisited(old => old.includes(id) ? old : [...old,id]);return id;
    });
   } catch(e) {if (!disposed) setError((e as Error).message);}
  };
  void refresh();const timer = setInterval(refresh,2500);return () => {disposed = true;clearInterval(timer);};
 },[query]);
 const create = async () => {if (busy) return;setBusy(true);
  try { const row = await sessionCall<SavedSession>('',target,'POST',{});setItems(prev => [row,...prev.filter(item => item.id !== row.id)]);select(row.id);setShowHistory(false);setError(''); }
  catch(e) {setError((e as Error).message);} finally {setBusy(false);}
 };
 // 음성대화 = 이 몸의 '대화' 프로젝트 새 세션. 이 창이 그 프로젝트면 여기서 세션을 옮기고, 아니면 그 창을 띄운다.
 const startVoice = async () => {
  const room = await sessionCall<{project_id:string;agent_id:string;session:SavedSession}>('/voice-start',target,'POST',{});
  const roomTarget:SessionTarget = {target:'agent',project_id:room.project_id,agent_id:String(room.agent_id)};
  localStorage.setItem(`conversation-selection:${sessionQuery(roomTarget)}`,room.session.id);
  if (sessionQuery(roomTarget) === query) chatTasks.inherit(selected,room.session.id);
  startVoiceIn(room.session.id);
  if (sessionQuery(roomTarget) === query) {
   setItems(prev => [room.session,...prev.filter(item => item.id !== room.session.id)]);select(room.session.id);setShowHistory(false);
  } else setVoiceRoom({projectId:room.project_id,agentId:String(room.agent_id),sid:room.session.id});
 };
 if (props.layout === 'dialog' && props.show === false) return null;
 const sessionItems = {
  history: <button type="button" onClick={() => setShowHistory(true)} className="flex items-center gap-1 rounded-lg px-2 py-1.5 text-xs hover:bg-[#EAE4DA]"><History size={14} className="hidden sm:block"/>{conversationLabel('history')}</button>,
  new: <button type="button" disabled={busy} onClick={create} className="flex items-center gap-1 rounded-lg px-2 py-1.5 text-xs hover:bg-[#EAE4DA] disabled:opacity-50"><Plus size={14} className="hidden sm:block"/>{conversationLabel('new')}</button>
 };
 const sessionMenu = <div className="flex items-center gap-1 shrink-0 whitespace-nowrap" aria-label="대화 세션 메뉴">
   <ConversationActions items={sessionItems}/>
   <button disabled={!selected} onClick={()=>setRewind(true)} className="text-xs px-2 py-1.5">되돌리기</button>
   <button disabled={!selected} onClick={()=>setProcesses(true)} className="text-xs px-2 py-1.5">프로세스</button>
  </div>;
 const content = <div className="flex flex-col flex-1 min-w-0 min-h-0 h-full overflow-hidden">

  {!selected && <div className="flex justify-end p-2">{sessionMenu}</div>}
  {selected && <VoiceConversation key={selected} sid={selected} target={stableTarget} onStart={startVoice}/>}
  <div className="flex flex-col flex-1 min-w-0 min-h-0">{error && <p role="alert" className="p-3 text-sm text-red-600">{error}</p>}
   {visited.map(id => {const item = items.find(s => s.id === id);return item && <div key={id} className={id === selected ? 'flex flex-1 min-h-0' : 'hidden'}><SessionPane {...props} select={select} headerActions={<>{props.headerActions}<button onClick={()=>setRewind(true)} className="text-xs px-2 py-1.5">되돌리기</button><button onClick={()=>setProcesses(true)} className="text-xs px-2 py-1.5">프로세스</button></>} headerItems={sessionItems} datedHistory item={item} target={stableTarget} active={id === selected && props.show !== false} initialMessage={id === initialRecipient.current.id ? props.initialMessage : undefined}/></div>;})}
   {!selected && <div className="m-auto text-[#8B7355]">새 세션을 시작하거나 히스토리에서 대화를 선택하세요.</div>}
  </div>
  {rewind && selected && <RewindDialog sid={selected} target={stableTarget} onClose={()=>setRewind(false)}/>}
  {processes && selected && <ProcessSessionsPanel sid={selected} target={stableTarget} onClose={()=>setProcesses(false)}/>}
  {voiceRoom && <SessionWorkspace key={voiceRoom.sid} layout="dialog" show onClose={() => setVoiceRoom(null)}
    chatTarget={{type:'agent',projectId:voiceRoom.projectId,agent:{id:voiceRoom.agentId,name:voiceRoom.projectId,type:'internal',active:true,ai:{provider:'anthropic',model:''}} as Agent}}/>}
  {showHistory && <SessionHistory items={items} selected={selected} onClose={() => setShowHistory(false)} onSelect={item => {select(item.id);setShowHistory(false);}}/>}
 </div>;
 return props.layout === 'dialog' ? <div className="fixed inset-0 z-50 bg-black/30 flex items-center justify-center"><div className="w-[1000px] max-w-[95vw] h-[85vh] bg-[#F5F1EB] shadow-xl rounded-xl overflow-hidden flex flex-col"><div className="flex justify-end p-2"><button onClick={props.onClose} aria-label="닫기"><X size={20}/></button></div>{content}</div></div> : content;
}
