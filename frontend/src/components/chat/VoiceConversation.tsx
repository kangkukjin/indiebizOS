import {useEffect, useRef, useState} from 'react';
import {createChatVoice, prepareChatVoice, chatTasks, inspectTask} from '../../../surfaces/shared/chat-voice.js';
import {sessionCall, type SessionTarget} from './useConversationSession';

/* 음성대화는 보고 있는 대화 세션에서 그대로 이어진다(2026-12-23). 새로 시작하려면 '새 대화'를 쓴다. */
export function VoiceConversation({sid, target}: {sid: string; target: SessionTarget}) {
  const current = useRef<ReturnType<typeof createChatVoice> | null>(null);
  const [phase,setPhase] = useState('off');
  const [notice,setNotice] = useState('');
  const request = chatTasks.bind(sid,(dest:string,path:string,method:string,body:Record<string,string>) =>
    sessionCall('/' + encodeURIComponent(dest) + path,
      method === 'GET' ? {...target,...body} : target, method,
      path === '/messages' && body.request_id?.startsWith('voice-') ? {...body, desktop_voice:true} : body));
  useEffect(() => {
    // StrictMode가 곧바로 정리하는 첫 effect에서 모델 목록을 두 번 준비하지 않는다.
    const prepare = window.setTimeout(() => { void prepareChatVoice(request); }, 0);
    return () => {
      window.clearTimeout(prepare);
      const voice = current.current;
      current.current = null;
      voice?.stop();
    };
  }, [sid, target]);
  function toggle() {
    if (current.current) { current.current.stop(); return; }
    const call = createChatVoice(request,
      (next: string, message: string) => {
        if (current.current !== call) return;
        if (next === 'off') current.current = null;
        setPhase(next); setNotice(message);
      }, {inspect:(text:string)=>inspectTask(request,text,chatTasks.get(sid)), notice:setNotice});
    current.current = call;
    void call.start();
  }
  return <div className="flex flex-wrap items-center gap-2 px-3 py-1">
    <button type="button" aria-pressed={phase !== 'off'} onClick={toggle}
      className="rounded-lg border border-stone-300 px-3 py-1 text-sm hover:bg-amber-50">
      {phase === 'off' ? '음성대화 시작' : phase === 'starting' ? '연결 취소' : '음성대화 종료'}
    </button>
    {notice && <span role="status" className="text-sm text-red-700">{notice}</span>}
  </div>;
}
