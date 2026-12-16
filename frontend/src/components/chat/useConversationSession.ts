import { useCallback, useEffect, useRef, useState } from 'react';
import {chatTasks, routeTaskText} from '../../../surfaces/shared/chat-voice.js';
import { api } from '../../lib/api';
import { BACKEND_ORIGIN } from '../../lib/backend-origin';
import type { ChatSession } from './ChatSession';
import type { ChatMessage, ToolActivity, ToolProgress, TodoItem, QuestionItem, PlanModeState } from './types';
import { fileToBase64, isTextFile } from './chatUtils';
export interface SessionTarget { target: string; project_id?: string; agent_id?: string; before?: string }
export interface SavedSession { id: string; title: string; running?: boolean; created_at?: string; updated_at?: string }
interface Event { type: string; id?: string; name?: string; input?: Record<string, unknown>; result?: string;
 content?: string; message?: string; is_error?: boolean; todos?: TodoItem[]; questions?: QuestionItem[] }
interface Steering { id: string; instruction: string; timestamp: string; request_id: string; turn_id: string }
interface SteeringRequest { message: string; turn_id: string; request_id: string }
interface Snapshot {
 continuity?: number;
 pending?: ChatSession['waiting'];
 revision?: number;
 /** 실행자 CLI 세션의 크기(마지막 라운드의 문맥 토큰). CLI 세션이 없으면 null */
 context?: { tokens: number; provider?: string } | null;
 steering?: Steering[];
 messages: { id: string; role: string; content: string; timestamp: string; images: string[]; evaluation?: ChatMessage['evaluation'] }[];
 panels?: { todo?: {todos?: TodoItem[]; session_id?: string; turn_id?: string; revision?: number}; question?: {status?:string;created_at?:string;questions?:QuestionItem[]}; plan_mode?: PlanModeState };
 has_older: boolean; turn: { id: string; state: string; stream_content?: string; progress?: TurnProgress | null } | null; events: Event[];
}
/** 턴의 현재 진행(백엔드 conversation_turns.progress) — age_s 는 서버 시계 기준 마지막 움직임 경과 */
interface TurnProgress { action?: string; step?: number; of?: number; reused?: boolean; detail?: Record<string, unknown>; age_s?: number }
export const sessionQuery = (t: SessionTarget) => new URLSearchParams(Object.entries(t).filter(([,v]) => v !== undefined) as [string,string][]).toString();
export const sessionCall = <T,>(path: string, target: SessionTarget, method = 'GET', body?: object) => api.request<T>(
 `/chat-sessions${path}${method === 'GET' ? `?${sessionQuery(target)}` : ''}`,
 { method, ...(method !== 'GET' ? { body: JSON.stringify({ ...target, ...body }) } : {}) });
export function useConversationSession(id: string, target: SessionTarget, active: boolean): ChatSession {
 const [messages, setMessages] = useState<ChatMessage[]>([]), [snapshot, setSnapshot] = useState<Snapshot>();
 const [error, setError] = useState(''), [sending, setSending] = useState(false), [hasOlder, setHasOlder] = useState(false);
 const pending = useRef(false), mounted = useRef(true), loaded = useRef(false);
 const [sendError, setSendError] = useState('');
 const [statusNote, setStatusNote] = useState('');
 const [originNote, setOriginNote] = useState('');
 const draft = useRef<{text:string;files:File[];key:string;route?:Record<string,unknown>} | null>(null);
 const retrySteer = useRef<SteeringRequest | null>(null);
 const revision = useRef(0);
 const snapshotRequest = useRef(0);
 const targetRef = useRef(target); targetRef.current = target;
 const query = sessionQuery(target);
 const load = useCallback(async (before?: string) => {
  const request = before ? 0 : ++snapshotRequest.current;
  const result = await sessionCall<Snapshot>(`/${id}`, { ...targetRef.current, ...(before ? { before } : {}) });
  // 새 요청 접수 뒤의 조회보다 늦게 도착한 이전 폴링은 현재 턴을 되돌릴 수 없다.
  if (!mounted.current || (!before && request !== snapshotRequest.current)) return;
  const rows: ChatMessage[] = result.messages.map(m => ({ ...m, role: m.role === 'user' ? 'user' : 'assistant',
   timestamp: new Date(m.timestamp.endsWith('Z') || /[+-]\d\d:\d\d$/.test(m.timestamp) ? m.timestamp : `${m.timestamp.replace(' ', 'T')}Z`),
   images: m.images.map(path => targetRef.current.target === 'agent'
    ? `${BACKEND_ORIGIN}/conversations/${encodeURIComponent(targetRef.current.project_id!)}/image?path=${encodeURIComponent(path)}`
    : `${BACKEND_ORIGIN}/system-ai/image?path=${encodeURIComponent(path)}`) }));
  const changed = revision.current !== (result.revision || 0); revision.current = result.revision || 0;
  if (changed) {retrySteer.current=null;setHasOlder(result.has_older);}
  setMessages(prev => { const map = new Map((changed ? [] : prev).map(m => [m.id,m])); rows.forEach(m => map.set(m.id,m)); return [...map.values()].sort((a,b) => Number(a.id)-Number(b.id)); });
  if (before || !loaded.current) setHasOlder(result.has_older);
  loaded.current = true;
  if (!before) {
   chatTasks.snapshot(id,result);setSnapshot(result);
   const read = chatTasks.bind(id,(dest:string,path:string,method:string,body:Record<string,string>)=>
    sessionCall('/'+encodeURIComponent(dest)+path,{...targetRef.current,...body},method));
   const note = await chatTasks.observe(id,read);
   if (!mounted.current || request !== snapshotRequest.current) return;
   setOriginNote(note);
  }
  setError('');
 }, [id, query]);
 const loadRef = useRef(load); loadRef.current = load;
 useEffect(() => { mounted.current = true; return () => { mounted.current = false; }; }, []);
 useEffect(() => {
  if (!active) return;
  let disposed = false; let timer: ReturnType<typeof setTimeout>;
  const poll = async () => { try { await loadRef.current(); } catch(e) { if (!disposed) setError((e as Error).message); }
   if (!disposed) timer = setTimeout(poll, 1200); };
  void poll(); return () => { disposed = true; clearTimeout(timer); };
 }, [id,query,active]);
 const tools: ToolActivity[] = []; let thinking = '', todos: TodoItem[] = [], questions: QuestionItem[] = [];
 const interim: ChatMessage[] = [];   // 도구 호출 앞의 중간 서술(interim_text) — 최종 응답이 와도 남긴다
 for (const e of snapshot?.events || []) {
  if (e.type === 'tool_start') tools.push({ id:e.id, name:e.name || '도구', input:e.input, status:'running' });
  if (e.type === 'tool_result') { const tool = [...tools].reverse().find(t => e.id ? t.id === e.id : t.name === e.name && t.status === 'running');
   if (tool) Object.assign(tool, { result:e.result, isError:e.is_error, status:'done', progress:undefined }); if (e.todos) todos = e.todos; }
  if (e.type === 'thinking') thinking = e.content || '';
  if (e.type === 'interim_text' && e.content && snapshot?.turn) interim.push({ id:`${snapshot.turn.id}-interim-${interim.length}`, role:'assistant', content:e.content, timestamp:new Date() });
  if (e.questions) questions = e.questions;
 }
 const todoPanel = snapshot?.panels?.todo;
 if (todoPanel?.session_id === id && todoPanel.turn_id === snapshot?.turn?.id
     && todoPanel.revision === (snapshot?.revision || 0) && todoPanel.todos) todos = todoPanel.todos;
 if (snapshot?.panels?.question) questions = snapshot.panels.question.status === 'pending' ? snapshot.panels.question.questions || [] : [];
 const running = snapshot?.turn?.state === 'running';
 // 진행 좌표는 실행 중인 마지막 도구(보통 execute_ibl)에 단다. 시각은 서버의 경과(age_s)를 클라이언트 시계로 옮긴다.
 const prog = snapshot?.turn?.progress;
 if (running && prog) { const t = [...tools].reverse().find(t => t.status === 'running');
  if (t) t.progress = { action:prog.action, step:prog.step, of:prog.of, reused:prog.reused, detail:prog.detail, at:Date.now() - Math.round((prog.age_s ?? 0) * 1000) } as ToolProgress; }
 const finalEvent = [...(snapshot?.events || [])].reverse().find(e => e.type === 'error' || e.type === 'response');
 const failure = finalEvent?.type === 'error' ? finalEvent : undefined;
 // 영속 접수 기록을 먼저 합친 뒤 중간 서술을 배치해 최종 답 앞의 순서를 보존한다.
 const steering: ChatMessage[] = (snapshot?.steering || []).map(row => ({
  id:`steer-${row.id}`, role:'user', content:row.instruction,
  timestamp:new Date(row.timestamp.endsWith('Z') || /[+-]\d\d:\d\d$/.test(row.timestamp)
   ? row.timestamp : `${row.timestamp.replace(' ', 'T')}Z`)
 }));
 const history = [...messages, ...steering.filter(m => !messages.length || m.timestamp >= messages[0].timestamp)]
  .sort((a,b) => a.timestamp.getTime() - b.timestamp.getTime());
 const lastAssistant = history.map(m => m.role).lastIndexOf('assistant');
 const shown = history.map((m,i) => i === lastAssistant && snapshot?.turn?.state === 'completed' && tools.length ? {...m,toolActivities:tools} : m);
 if (interim.length) {
  // 실행 중이면 끝에, 끝났으면 마지막 답 앞에 — 최종 본문이 초안을 그대로 품으면(누적 텍스트가 최종이 된 경우) 그 초안은 거둔다.
  const final = lastAssistant >= 0 && !running ? shown[lastAssistant] : undefined;
  const kept = interim.filter(m => !(final?.content && final.content.includes(m.content)));
  if (running || lastAssistant < 0) shown.push(...kept); else shown.splice(lastAssistant, 0, ...kept);
 }
 const ref = chatTasks.get(id);
 return { messages:shown, contextTokens:snapshot?.context?.tokens,
  origin:ref && ref.sid!==id ? ref.sid : undefined, statusNote:statusNote || originNote, waiting:snapshot?.pending,
  dropPending:async requestId=>{
   try {await sessionCall(`/${id}/cancel`,targetRef.current,'POST',{pending_id:requestId});await load();}
   catch(e){ setError((e as Error).message); }
  },
  loading:sending || running, canSteer:running && !sending, streamingContent:running ? snapshot?.turn?.stream_content : '',
  // 새 요청 접수/첨부 처리 중에는 아직 이전 턴의 snapshot이 남아 있다.
  toolHistory:running ? tools : [], thinkingText:running ? thinking : '', todos:sending && !running ? [] : todos, questions, planMode:snapshot?.panels?.plan_mode,
  error:sendError || error || failure?.message || failure?.content || (snapshot?.turn?.state === 'interrupted' ? '앱 재시작으로 실행이 중단됐습니다. 기록을 확인하고 이어서 요청하세요.' : undefined),
  hasOlder, loadOlder:async () => {
   try { if (messages[0]) await load(messages[0].id); }
   catch(e) { setError((e as Error).message); }
  },
  send:async (text,files,actionHint) => {
   if (pending.current) return false;
   pending.current = true; setSending(true); setError(''); setSendError('');
   try {
    // 응답 유실 시 같은 턴·요청으로 확인한다. 폴링에서 종료됐다고 새 작업으로 바꾸지 않는다.
    const retry = retrySteer.current;
    if (!draft.current || draft.current.text!==text || draft.current.files.length!==files.length ||
        files.some((file,i)=>draft.current!.files[i]!==file)) draft.current={text,files:[...files],key:crypto.randomUUID()};
    const attempt = draft.current;
    const request = chatTasks.bind(id,(sid:string,path:string,method:string,body:Record<string,string>)=>
      sessionCall('/'+encodeURIComponent(sid)+path,method==='GET'?{...targetRef.current,...body}:targetRef.current,method,body));
    setStatusNote('');
    if (!retry && snapshot?.continuity && ref && !attempt.route && !actionHint) {
     attempt.route=await routeTaskText(request,text,files.length,attempt.key,true,setStatusNote) || {};
     if (attempt.route?.handled) {draft.current=null;await load();return true;}
    }
    if (retry || (running && !attempt.route)) {
     if (files.length || actionHint) throw Error('작업 중에는 텍스트 지시만 보낼 수 있습니다. 첨부와 도구 선택은 작업이 끝난 뒤 보내주세요.');
     if (retry && retry.message !== text) throw Error('앞선 지시의 접수 여부가 확인되지 않았습니다. 이전 내용을 다시 보내 접수를 확인해주세요.');
     if (!text.trim() || text.length > 2000) throw Error('추가 지시는 1~2000자로 입력해주세요.');
     const request = retry || {message:text, turn_id:snapshot!.turn!.id, request_id:crypto.randomUUID()};
     retrySteer.current = request;
     const receipt = await sessionCall<{accepted:boolean;reason?:string}>(`/${id}/steer`,targetRef.current,'POST',request);
     retrySteer.current = null;
     if (!receipt.accepted) {
      await load().catch(() => undefined);
      throw Error(receipt.reason || '추가 지시가 접수되지 않았습니다.');
     }
     await load().catch(e => setError((e as Error).message));
     return true;
    }
    const images = [], documents = []; let message = text;
    for (const file of files) {
     if (file.type.startsWith('image/')) images.push({ base64:await fileToBase64(file), media_type:file.type });
     else if (isTextFile(file)) message += `\n\n--- ${file.name} ---\n${await file.text()}`;
     else { const path = window.electron?.getPathForFile?.(file); if (!path) throw Error('이 문서는 데스크톱에서 첨부하거나 텍스트로 변환해주세요.'); documents.push({filePath:path,fileName:file.name}); }
    }
    await request('/messages','POST',{message:message || '첨부 자료를 확인해주세요.',images,documents,
      action_hint:actionHint,request_id:attempt.key,...attempt.route});
    draft.current=null;
    await load().catch(e => setError((e as Error).message)); return true;
   } catch(e) { setSendError((e as Error).message); return false; } finally { pending.current = false; setSending(false); }
  },
  respondToPanel:async (action,message) => {
   if (pending.current || running) return false;
   pending.current = true;setSending(true);
   const created = action==='answer' && snapshot?.panels?.question?.created_at;
   const identity = created ? {question_created_at:created,request_id:'question-'+created,revision:snapshot?.revision} : {};
   try {await sessionCall(`/${id}/messages`,targetRef.current,'POST',{message,panel_action:action,...identity});await load().catch(e => setError((e as Error).message));return true;}
   catch(e) {setError((e as Error).message);return false;} finally {pending.current=false;setSending(false);}
  },
  cancel:async () => { try { await sessionCall(`/${id}/cancel`,targetRef.current,'POST',{turn_id:snapshot?.turn?.id}); await load(); } catch(e) { setError((e as Error).message); } }
 };
}
