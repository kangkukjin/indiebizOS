import {useEffect, useRef, useState} from 'react';
import {createChatVoice, prepareChatVoice, chatTasks, inspectTask} from '../../../surfaces/shared/chat-voice.js';
import {sessionCall, type SessionTarget} from './useConversationSession';

/* 음성대화는 이 몸의 '대화' 프로젝트에서 한다(2026-12-09). 시작 버튼은 그 프로젝트의 새 세션을 열게 하고
   (onStart), 화면이 그 세션으로 옮겨 오면 그 세션의 음성대화가 스스로 시작한다(autostart). */
let autostart = '';
export function startVoiceIn(sid: string) { autostart = sid; }

export function VoiceConversation({sid, target, onStart}: {sid: string; target: SessionTarget; onStart: () => Promise<void>}) {
  const current = useRef<ReturnType<typeof createChatVoice> | null>(null);
  const [phase,setPhase] = useState('off');
  const [notice,setNotice] = useState('');
  const [opening,setOpening] = useState(false);
  useEffect(() => {
    // StrictMode가 곧바로 정리하는 첫 effect에서 일회성 시작 요청을 소비하지 않는다.
    const start = window.setTimeout(() => {
      if (autostart === sid) { autostart = ''; begin(); }
      else if (sid) void prepareChatVoice(request);
    }, 0);
    return () => {
      window.clearTimeout(start);
      const voice = current.current;
      current.current = null;
      voice?.stop();
    };
  }, [sid, target]);
  const request = chatTasks.bind(sid,(dest:string,path:string,method:string,body:Record<string,string>) =>
    sessionCall('/' + encodeURIComponent(dest) + path,
      method === 'GET' ? {...target,...body} : target, method,
      path === '/messages' && body.request_id?.startsWith('voice-') ? {...body, desktop_voice:true} : body));
  function begin() {
    const call = createChatVoice(request,
      (next: string, message: string) => {
        if (current.current !== call) return;
        if (next === 'off') current.current = null;
        setPhase(next); setNotice(message);
      }, {inspect:(text:string)=>inspectTask(request,text,chatTasks.get(sid)), notice:setNotice});
    current.current = call;
    void call.start();
  }
  async function toggle() {
    if (current.current) { current.current.stop(); return; }
    if (opening) return;
    setOpening(true); setNotice('');
    try { await onStart(); }
    catch (error) { setNotice((error as Error).message); }
    finally { setOpening(false); }
  }
  return <div className="flex flex-wrap items-center gap-2 px-3 py-1">
    <button type="button" aria-pressed={phase !== 'off'} disabled={opening} onClick={() => void toggle()}
      className="rounded-lg border border-stone-300 px-3 py-1 text-sm hover:bg-amber-50 disabled:opacity-50">
      {phase === 'off' ? '음성대화 시작' : phase === 'starting' ? '연결 취소' : '음성대화 종료'}
    </button>
    {notice && <span role="status" className="text-sm text-red-700">{notice}</span>}
  </div>;
}
